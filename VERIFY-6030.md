# VERIFY-6030 — [半熟英雄] 30分間 進捗なし: ch8 progress_stalled_30m:ch8

- 対象: docich#6030 / fingerprint `4dad64e78eb656d3` / occurrence(incident_id) `592d9357b7230f1fe207`
- ラン: `g1373-b4c4126f` / generation 1373 / `hanjuku-chart-v1691-card-unclassified-bound`（PR #6028、v1691）/ 月 ch8 21-12 → 24-5
- 証拠: `evidence-6030-audit.jsonl`（month_audit の sealed record 1行）と `evidence-6030-decisions.jsonl`（最終300行、at 1796099032.1–1796099425.2、issue 作成 1796098741.7 の直前〜直後約6.5分分のみ）
- `handoff.md` 正本は `DOCICH_HANDOFF_PATH` 未設定のため未読（AGENTS.md §1）。GitHub・VM・本番へのアクセスなし。現行コード（origin/main c0711e901）と証拠ファイルのみを照合した。

## 結論: **(a) 実欠陥 — ただし #5981 の無入力フリーズ機構ではない。v1691 稼働中に「能動的にプレイしながらキャンペーン進捗が約12.5時間・約29ゲーム月分ゼロ」という持続的失敗状態を確認**

検出自体は正しい: `_progress_stall_observe` は `playing && gameplay_seen` の間だけ `accum` を積算し、進捗キー（`chapter=8 / captured=3 / chart_step=None`）が 45014.1 秒変わらなかった。誤検知でも設計どおりの空転でもない。bot は終始入力を出し続けており（下記）、かつ world 状態は `lost=[わら,おだわら,いちじょうだに,えど,しらかわ]`（5城喪失）・`captured=[ながはま,おかざき,まつやま]`（3城）のまま。窓内カウントに `castle_lost_observed=4`・`sortie_road_defeat=1` があり、進捗ゼロの間に城を失い続けていた。

## fingerprint / occurrence の再計算

builder を `src/docich/hanjuku/month_audit.py` の実 call site で確認した。

- fingerprint: `_progress_stall_incident` L5201 → `_fingerprint(chapter, 'progress_stall', ['progress_stall'])`。`_fingerprint`（L4230-4232）は `sha256(f"{chapter}|{kind}|{'+'.join(signals)}")[:16]`。raw = **`8|progress_stall|progress_stall`**。
- incident_id: 同 L5197-5199。raw = `f"{runtime_id}|{generation}|progress_stall|{chapter}|{int(now)}"` の sha256[:20]。入力値は record から `g1373-b4c4126f | 1373 | progress_stall | 8 | int(1796098741.7150126)=1796098741`。
- 本環境では python3 / sha256sum / openssl / node / perl 等の計算コマンドが全て実行拒否されたため、**ダイジェストの独立再計算は未実施**（VERIFY-5737 と同じ制約）。式と入力値は上記のとおり特定済みで、record 内の `fingerprint=4dad64e78eb656d3` / `incident_id=592d9357b7230f1fe207` が issue 本文と一致すること（同一 sealed record からの発行、`auto_file=true`）は確認した。照合可能な形で残す。

## 停滞は実在か — 実在（フリーズではない）

- audit record の `month_summary`: `observations=1599` 行・`duration_s=45014.1`。窓内 decision counts は多様: `month_sub_step=121`、`recruit=11`、`chikujou_*`、`battle_start=25`、`battle_result=24`、`sortie_input=48`、`y_jump_*`、`world_map_*`、`situation_held=88` 等。単一画面での停止ではなく、月次処理・出撃・戦闘を回し続けた形跡。
- decisions 証拠（末尾約6.5分）: 102 decision + 198 action_plan。`screen_kind` は text/unknown/map_target/battle/world_map/battle_menu/egg_battle_menu/monster_menu/okunote_menu 等に遷移し続け、`planned_actions` に pad 入力が継続して計画されている。action_plan の `dispatch_status` は計画時点の定数 `planned_not_yet_sent` であり、このログ単体では送信確認を直接は読めないが、screen_kind/phase/frame_sha256 が ~1–4 秒間隔で変化し続けていることから、ゲーム状態が実際に進んでいる（= 入力が届いている）と判断できる。
- issue 作成直前（at 1796098670–1796098737）も card_select → sortie_confirm → castle_menu → y_jump → defense_started → battle（敵召喚獣への `battle_okunote_*` 奥の手・last_resort）と能動的に動いていた。
- 月キーは `year-month` 形式（`_month_key` = `f"{year}-{month}"`、economy.py L24-25）で、窓内に `21-12` → `24-5` へ変化。game clock が大きく進んでおり、ゲームが実際に進行していたことと整合する（正確な月数は後述の `_months_advanced` 件を参照）。

## #5981 / v1691 の bound は本件に適用されるか — 適用されない（別機構）

- #5981 の機構: `card_list_step` で使用証拠（use receipt）が未校正のまま **無入力を返し続ける** 分岐があり、1回の `battle_card_selected` 後に 5403 秒間進捗キーが止まった。v1691（PR #6028、commit c0711e901）は `battle_menus.py` に `CARD_UNCLASSIFIED_LIMIT=20` と `_card_unclassified_stalled()` を追加し、`card_consumption_complete=False` のまま idle 観測が20回を超えたら `pad('b')` で選択画面から戻り `_card_use_unclassified` で未分類記録する、という **単一の card_list フロー内の凍結だけを上限で打ち切る** 修正。
- 本件の状態はその前提条件を満たさない: 凍結した単一フローではなく、1599 行の多様な decision が窓全体に分布し、`battle_result=24` で戦闘は終了・記録されている。`battle_card_selected=9` / `battle_card_unclassified=10` / `battle_card_open_unclassified=1` は未分類経路が**有限に**行使されたことを示し、`unreadable_card_loop_blocked=3`・`unreadable_card_block_expired=4` も bound/ブロック機構が機能している形跡。v1691 の bound が発火したかどうかは証拠からは直接読めないが、少なくとも「bound が効かず card_list で無入力凍結」という #5981 同型の再発ではない。
- よって「#5981 の修正が無効で同じ stall が再発した」ではなく、**進捗を生まない別の持続的失敗**である。

## ただし証拠上の注意点（audit 側の別欠陥を発見）

- issue 本文の「窓の戦闘: 25 開始 / 勝 0 / 敗 0 / 未分類 24」は **正確ではない**。`_battle_counts`（month_audit.py L6089-）の `_outcome` は `row['observed_metric']['outcome']` を読むが、実際の `battle_result` レコードは `outcome` を**トップレベル**に持つ（`flows/battle.py` L2301-2303 の `_record(..., outcome=outcome, observed_metric={...})`、`decision_log._record` は kwargs をトップレベルへ展開）。証拠ファイルの実行でも `"observed_metric": {..."enemy_hp":0...}, "outcome": "win"` と sibling であり observed_metric 内に outcome は無い。テスト `test_battle_counts_come_from_the_window_rows` は `observed_metric: {'outcome': 'win'}` という実レコードと異なる形の fixture を使っているため、この不一致を検出できていない。**結果として窓内の全 battle_result が「未分類」に計上され、勝敗は実際には不明**。ただし `captured` が窓内で 3 のままなので、城を奪取する攻撃勝利が無かったことは別途確実。
- `_months_advanced`（L6119-）は月キーを `chapter-month` と仮定して `rsplit('-',1)` の第1要素を比較するが、実フォーマットは `year-month`。`21-12`→`24-5` は year が変わるため None を返し、record の `months_advanced=null` は実際の月進行を過小表示している（year 境界またぎを「章またぎ」と誤認）。
- これらは stall の**原因**ではなく、issue 本文の戦闘・月進行サマリの品質を損なう audit 側の問題。別途修正対象。

## 判定理由の整理

- (c) 誤検知: 否。進捗キー不変・能動プレイ・城喪失は実測。
- (b) 設計どおり: 否。12.5時間・多数の月を「城を失いながら進捗ゼロ」で過ごすのは正常動作ではない。
- (a) 実欠陥: **採用**。bot は能動的にプレイし続けたが、攻撃・出撃・戦闘が一度もキャンペーン進捗（新規捕獲・cleared 増・章進行・launched chart step）へ結びつかず、城を失い続けた持続的失敗状態。これは #5981 のカード凍結とは別機構の実欠陥。
- 残る不確実性（結論を変えない範囲）: 窓内各戦闘の実際の勝敗は `_battle_counts` のフィールド不一致で読み取れず、12.5時間全体の decision stream も証拠に無いため、「なぜ進捗しないか」のコードレベルの根本原因（一戦闘の戦術不足か、出撃/計画の停滞か、画面認識か）は本証拠だけでは一意に帰属できない。結論 (a) は「停滞が実在し #5981 とは別の実害がある」ことへの判定であり、修正対象の特定は次の調査に委ねる。

## 修正が狙うべき対象（実装はしない）

1. **キャンペーン進捗への変換失敗**: `いちじょうだに` 等の奪還ウェーブ order が `pending` のまま大量に残り（`orders` で launched は2件のみ）、`castle_lost_observed=4`・`sortie_road_defeat=1` と城を失う一方で捕獲ゼロ。攻撃 sortie → 戦闘 → 捕獲のどこで破綻しているか（戦闘が決着 HP に至らず unclassified 終了する頻発、`battle_card_unclassified=10` vs `battle_card_effect_confirmed=5`、`battle_okunote_last_resort=9`・`battle_survival=17` など追い込まれた戦闘の常態化）を、VM 側の `hanjuku_decisions.jsonl` 全期間と `hanjuku_events.jsonl` で特定するのが次の一手。
2. **audit の証拠品質**: `_battle_counts._outcome` をトップレベル `outcome`（必要なら observed_metric も fallback）を読むよう修正し、fixture を実レコード形に合わせる。`_months_advanced` を `year-month` キーに対応させる。これが無いと今後の stall issue も同じ誤集計を繰り返す。

## 検証上の制約

- ハッシュ再計算・pytest 等の実行系コマンドは本環境で全て実行拒否。コード照合と証拠ファイルの読み取りのみで検証した。
- `evidence-6030-decisions.jsonl` は末尾約6.5分のみで、45014 秒の窓全体の逐次ログは含まれない。窓内の集計値（counts・world・plan）は audit record 内の値をそのまま使用した。
- 本ファイル以外のファイルは変更していない。git 操作・外部投稿なし。
