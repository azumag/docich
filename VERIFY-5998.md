# VERIFY-5998 — [半熟英雄] 切り札を残して敗北: ch8 ブレッツェル

- 対象: docich#5998 / fingerprint `c0fd484eed6de483` / occurrence(incident_id) `11944730689d244d33b3`
- ラン: `g1373-b4c4126f` / generation `1373` / `hanjuku-chart-v1682-chapter8-relay-staging`（worktree は main HEAD `f625404e5`、#5981 の v1682 と一致）/ 月 ch8 `22-4`
- 検証は read-only。実装・git 書き込み・Slack 投稿・SSH なし。フォーク再生成なし。
- 証拠: `evidence-5998.jsonl`（本番 `hanjuku_month_audit.jsonl` の当該レコード 1 行の写し）と `decisions-5998.jsonl`（同ラン 2026-11-30 17:52:00Z〜17:55:00Z の決定・action_plan 行 142 件＋件数行の写し）。いずれも参照用の写しで commit 対象外。
- `handoff.md` 正本は `DOCICH_HANDOFF_PATH` 未設定のため未読（AGENTS.md §1）。GitHub 操作はせず、issue 要約・現行コード・証拠写しを根拠に検証した。

## 結論: **(d) 判定不能**

直接観測できる事実だけでは「キャトルミューを使う機会があったか」「実際に使おうとしたか」を確定できない。#5987（同ラン ch8 シフォン、同じく城・side 不明の「出撃注文を特定できない突入」で約9秒・メニュー決定0件の敗北、結論 (d)）と同じ証拠上の限界がある。さらに本件では、記録された戦闘の開始時点における味方HPの実測値が証拠に含まれず、#5959 の開幕資源メニュー発火条件（最大HPの7割以下）や生存経路の発火条件を満たしたか評価できない。

## 1. fingerprint / incident_id の式照合

`src/docich/hanjuku/month_audit.py` の `_build_battle_resource_incident`（L1709-1829）で確認。

- `incident_id`（L1800-1803）: `sha256(f"{runtime_id}|{generation}|{kind}|{','.join(resources)}|{general}|{step}|{int(now)}")[:20]`
  - 入力（すべて evidence/決定行の値から一意に確定）: **`g1373-b4c4126f|1373|battle_loss_with_resources|card|ブレッツェル|A:500e6e8a:M498cfd|1796061255`**
    - `resources=['card']` → `card`。`general` は battle_result 行の `ally='ブレッツェル'`（`record.get('general')` は無く `ally` へ fallback）。`step` は `chart_step='A:500e6e8a:M498cfd'`。`now` は `created_at=1796061255.6144273` と同一の観測時刻で `int()` → `1796061255`。
  - 期待値: issue の occurrence `11944730689d244d33b3` と式・入力は一意に対応。
- `fingerprint`（L1805-1813 → `_fingerprint` L4123-4125）: `'egg' in event['resources']` が偽（resources は `['card']` のみ）のため `fingerprint_signals=[event['kind']]`。
  - raw: **`8|battle_loss_with_resources|battle_loss_with_resources`**（`chapter` は `mem.get('chapter')=8`）
  - 注意: レコードの `signals` フィールド（`['battle_loss_with_resources','battle_loss_with_resources_with_card','monthly_scan_hold']`、3件）は表示用の別リストで、fingerprint には使われない。fingerprint に渡るのは `fingerprint_signals` のみ。
  - `sha256(raw)[:16]` の期待値: issue の fingerprint `c0fd484eed6de483` と式・入力は一意に対応。
- **再計算は未実施**: 本環境では python3 / openssl / sha256sum / b2sum / node / perl / gcc 等の実行がすべて承認拒否された（VERIFY-5737・VERIFY-5987 と同じ環境制約）。式と入力値はコードの呼び出し箇所から特定済みで、issue 値との照合は検品ゲートが行う形で残す（VERIFY-5987 ではゲートが raw 文字列から一致を確認済み）。

## 2. decisions.before の照合（18 件、全件一致）

`_read_decisions(runtime, now-120, now)` = `[1796061135.61, 1796061255.61]`、`event=='decision'` の行を `_decision_rows(rows, 30)` で投影。証拠写しの生行と突き合わせ、レコードの `decisions.before` 18 件・`counts`・`total=18` は**完全に一致**した。窓内の decision イベントはこの18件のみで、窓外（`now` 以降）の 8 件（`y_jump_target_settle_hold` 17:54:17、`sortie_departure_requested`/`order_launched`/`card_census_wait` 17:54:19-21、`post_month_*`/`house_egg_seen` 17:54:38-41）は正しく除外されている。

| at (epoch) | UTC | decision | screen_kind | chart_step | 備考 |
|---|---|---|---|---|---|
| 1796061141.66 | 17:52:21 | monster_menu_wait | monster_menu | A:cacb31e5:M498cfd | 敵AI側のため入力保留 |
| 1796061154.70 | 17:52:34 | monster_menu_wait | monster_menu | 同上 | 保留 |
| 1796061186.57 | 17:53:06 | monster_menu_wait | monster_menu | 同上 | 保留 |
| 1796061196.07 | 17:53:16 | confirm_overtaken | unknown | null | 送信前に画面変化、決め直し |
| 1796061198.98 | 17:53:19 | monster_menu_wait | monster_menu | A:cacb31e5:M498cfd | 保留 |
| 1796061210.35 | 17:53:30 | monster_menu_wait | monster_menu | 同上 | 保留 |
| 1796061219.65 | 17:53:39 | monster_menu_wait | monster_menu | 同上 | 保留 |
| 1796061246.79 | 17:54:06 | battle_step_resolved | battle | **A:500e6e8a:M498cfd** | 「出撃注文を特定できない突入のため、同じ将軍の進軍中出撃の携行札だけを結び付け」 |
| 1796061246.79 | 17:54:06 | battle_start | battle | 同上 | 「戦闘パネルの将軍名とHPを確認」 |
| 1796061246.79 | 17:54:06 | battle_egg_plan | battle | 同上 | 卵ディニアル方針を決定 |
| 1796061249.45 | 17:54:09 | situation_held | unknown | A:cacb31e5:M498cfd | 読めない画面で保留 |
| 1796061250.93 | 17:54:10 | y_jump_failed | map_target | 同上 | target=まつやま |
| 1796061250.93 | 17:54:10 | sortie_target_rejump | map_target | 同上 | 「戦闘割り込みで出撃先マーカーが復元されたため、割り込み前の到達記録を捨ててYジャンプをやり直す」 |
| 1796061250.93 | 17:54:10 | y_jump_open | map_target | 同上 | 「全体マップ（Y）で目的の城を直接選ぶ」 |
| 1796061252.23 | 17:54:12 | y_jump_unknown_hold | unknown | 同上 | 読めない画面のため保留 |
| 1796061255.60 | 17:54:15 | battle_result | world_map | **A:500e6e8a:M498cfd** | 「戦闘終了時のHP表示から判定」 |
| 1796061255.60 | 17:54:15 | post_month_battle_resume | world_map | A:cacb31e5:M498cfd | 「戦闘で中断した月次ステータス処理を優先」 |
| 1796061255.60 | 17:54:15 | y_jump_confirm | world_map | 同上 | まつやまへ決定 |

`battles.decisions=4` は `battle_` 前置の4件（step_resolved/start/egg_plan/result）と一致。`monster_menu_wait` は集計対象外。

## 3. 戦闘の事実確認（生行の observed_metric 含む）

- **戦闘区間**: `battle_start` 17:54:06.79Z → `battle_result` 17:54:15.60Z、**約 8.8 秒**。同一 decision_id `...:196633`（start/egg_plan）→ `...:196638`（result）。
- **その間の menu/attack/card/egg/retreat 決定は 0 件**。代わりに並行する別注文の地図操作があった: `situation_held`(17:54:09) → `y_jump_failed`/`sortie_target_rejump`/`y_jump_open`(17:54:10) → `y_jump_unknown_hold`(17:54:12)。action_plan の screen_kind も battle(17:54:08, planned=[]) → unknown → map_target(y) → unknown → world_map(a) と推移し、**'battle' 画面での計画入力は 17:54:08 の1回だけで空**だった。
- **突入の構図は #5987 と同一**: `battle_step_resolved` の reason は「出撃注文を特定できない突入のため、同じ将軍の進軍中出撃の携行札だけを結び付け」。`_battle_context`（`judgment/battle.py` L29-56）は attack 文脈が無く en_route 出撃が1件のとき `{castle:None, side:None, context:'unclassified_location'}` を返す設計で、本件はその経路。battle_event の `castle=null`/`side=null`、battle_start の `context='unclassified_location'` と一致。**城・side は不明のまま戦闘に入った。**
- **同時進行 y_jump との関係**: y_jump の `chart_step` は `A:cacb31e5:M498cfd`（アクティブな chart_plan 注文: クランベリー あるまむーん→まつやま、plan.orders では pending）で、戦闘の `A:500e6e8a:M498cfd`（ブレッツェル あるまむーん→まつやま、world.sorties では arrived）とは**別注文・別将軍だが同一目的地 まつやま**。戦闘割り込みで出撃先マーカーが復元され `sortie_target_rejump` が到達記録を捨てて Y ジャンプをやり直し、battle_result 直後に `y_jump_confirm` → `post_month_battle_resume` → 17:54:19-21 にクランベリーの `sortie_departure_requested`/`order_launched` へ続く。割り込み→再開の処理は設計どおりの経路。
- **戦闘前の monster_menu_wait 群（17:52:21〜17:53:39、6件）**: `chart_step=A:cacb31e5:M498cfd`・`screen_kind=monster_menu`。本戦闘の step（500e6e8a）とは異なり、#5987 と同様に**この群が本戦闘に帰属するか別戦闘かは証拠から判別できない**（本戦闘に対応する battle_start/result は窓内にこの1組のみ）。
- **HP の観測**: battle_start の `observed_metric` は `ally_hp=0` だが **`ally_hp_unread=true`**（v1677/#5984 の未読扱いが発動。`flows/battle.py` L828-841 `_battle_start_ally_hp` が最後の実測HPへ代替）。実開始HPは証拠の投影に含まれず不明。`ally_soldiers=0` も同パネル由来。enemy は チコリ（`enemy_profile`: max_hp=18, combat=3, has_egg=true/イビル）、`enemy_hp=18`（=max_hp）。battle_result でも `enemy_hp=18`・`ally_hp=0`・`outcome=loss`（`outcome_source=battle_end`）。

## 4. 切り札・卵の事実確認

- **切り札**: `cards_remaining=['キャトルミュー']` は `cards_left_unused`（`_leftover_cards`、`flows/battle.py` L1908-1949 が測定した携行元から未使用札を拾う経路）由来。`cards_used=[]`・`cards_selected=[]`・`cards_attempted=[]`・`cards_spend_retry=[]`・`cards_spend_attempts={}`・`card_consumption_complete=true`・`card_pending=null`。**カードメニューを開いた記録も使用記録も無い。**
- **実測の携行**: battle_egg_plan の observed_metric で `carried=['キャトルミュー']`・`charted=['キャトルミュー']`、カード行は キャトルミュー(id=28, carried=1, available=1, usable=true, egg_drop=0) のみ。他の卵落札（ブラッキー等）は `not_carried`。`planned_cards=['キャトルミュー']`。
- `expected_metric.cards=['キャトルミュー','ミックミー']` は出撃側の期待携行リストで、実測携行には ミックミー が無い（測定された残存札も キャトルミュー のみ）。
- **卵**: ブレッツェルは `has_egg=true`（egg_type=ワンダー）・`egg_state='available'`・`ally_max_hp=71`。ただし `deny_opening_egg=true`（「携行ID47以下による開幕卵の抑止」方針。キャトルミュー id=28 ≤47）。`egg_uses=null`（`egg_uses_source='ledger'`）→ audit 側では `egg=0`・`egg_uses_ledger=null`。`egg_summon_seen=false`・`egg_white_seen=false`・`egg_available_unused=false`・`egg_battle=false`・`egg_menu_unavailable_seen=false`・`egg_broken/absent_known=false`。**卵は「使った」記録も「残っていた」実測も無く、resources に 'egg' は含まれないのが builder の仕様どおり。** #5950 の教訓どおり「1回の使用で使い切った」とも「未使用の実測」とも言えない。
- `battle_event.ally_hp=0` は battle_result 時点の表示値。開始時 HP0 は `ally_hp_unread` の未読扱いであり「機会なし」の証拠にしない（戦闘は必ず HP>0 で始まる、owner 2026-11-30）。

## 5. 判定の検討

### 直接観測で言えること

1. 記録上の戦闘（cur）は 17:54:06.79 に始まり 17:54:15.60 に終わる。**約8.8秒間、メニュー開示・攻撃・カード・卵・退却のいずれの決定も0件**。'battle' 画面での計画入力は空だった。
2. 敗北時 enemy_hp=18 はチコリの基礎HP（max_hp=18）と同値。味方HPは開始時・終了時とも 0 表示（開始時は未読扱い）。
3. キャトルミューは測定上「携行・使用可能・未選択・未使用・未試行」で残った。卵は使用・残存のいずれの実測も無い。
4. 戦闘は城・side 不明（unclassified_location）の突入で、出撃注文を特定できず同一将軍の進軍中出撃の携行札のみ結び付いた。#5987 と同じ構図。

### 判別できない分岐（(d) の根拠）

- **分岐A（機会なし説）**: 味方が開幕の応酬で既に追い込まれており（開始HP未読のため不明）、両HP開始値のままの完全パネルが続かず #5959 の開幕資源メニュー条件（敵味方HPが開始値・味方HP≤最大HPの7割=49/71）を満たさなかった、または 'battle' パネルが部分読みで `battle_step` が早期 return し続けた。この場合カード・卵を使う機会自体が無く、敗北は設計上やむを得ない → (b)/(c) 寄り。
- **分岐B（機会あり未使用説）**: 開幕メニューまたは生存経路が発火すべき局面があったが、並行する y_jump/post_month 処理や未読画面に阻まれてメニューが開かれなかった → #5950/#5987 と同型の (a) 実欠陥の余地。

どちらの分岐も 18 件の決定行・battle_event の値と矛盾しない。`battle_start` の実開始HP（`_battle_start_ally_hp` が代替した直近実測値）と `start_ally_hp` は証拠の投影に含まれず、開幕メニューの発火条件を評価できない。診断フレームも今回の戦闘を含まない（§6）。

### 各結論候補との照合

- **(a) 実欠陥**: 「メニューを開く機会があった」は直接観測できない（記録された戦闘内にメニュー系決定が0件なのは事実だが、発火条件を満たしたか不明）。
- **(b) 設計どおり**: `deny_opening_egg` は記録された設計方針だが、カード側の不使用が設計どおりかは未確認。
- **(c) 誤検知**: `cards_left_unused` は測定済み携行の未使用を示し、検知の前提自体は崩れない。
- **(d) 判定不能を維持**。#5987 と同じ証拠上の限界に加え、本件は卵の実測が完全に無い（5987 は `egg_available_unused=true`・`egg_uses_ledger=4` があった）点で、資源残存の確度はカード1枚のみに依る。

### 推測（結論の根拠から分離）

- 推測1: 17:52-17:53 の monster_menu_wait 群は別の先行戦闘（cur を持たず battle_result を残さない戦闘）の可能性がある。帰属を示す記述は証拠に無い。
- 推測2: enemy_hp=18 が開始・終了で不変なのは、敵将軍HPが被弾を反映しない表示か、味方が一度も攻撃行動を取れなかったことを示唆するが、画面帰属なしには断定できない。
- 推測3: 'battle' 画面1回・空計画は部分パネルの早期 return（`battle_step` L753-765）または既に決着済みの表示の可能性がある。

## 6. 診断フレームについて（確認済みの副次的欠陥）

- レコードの `evidence.diag_frames` は `dir=hanjuku_month_audit_frames/11944730689d244d33b3`、`count=30`、`first=1795889576599-text-a.png`、`last=1795890971390-text-hold.png`。フレーム名の epoch ms を換算すると **本件発生（1796061255 epoch ≈ 17:54:15Z）の約47.5時間前**で、今回の戦闘を含まない。#5987 の保持フレームと first/last が**完全に同一**（同じ runtime_dir `g1373-b4c4126f` の `hanjuku_frames/diag` 最古30件を両件が拾った）。
- 原因をコードで確認: `_battle_resource_event` の `event['at']` は `record.get('at')` 由来だが、`observe()` に渡る `records` は `decision_log._record` が作る**インメモリの決定レコードで `at` を持たない**（`at` は `brains/hanjuku/bot.py` L249 が `hanjuku_decisions.jsonl` へ書く payload にのみ付与）。そのため `battle_loss_with_resources` では `entered_at` も `at` も無く `since=None` となり、`_preserve_diag_frames`（L2075-2118）が `names[:30]`＝**最古30件**を選ぶ。コメントの意図（L1817-1819「直近数分のフレーム」）を満たしていない。battle_result 行の `battle_event.at=null` がこの経路を裏付ける。
- 影響は検知ではなくトリアージ証拠の質。VERIFY-5987 でも同じ兆候を指摘済みで、本件で機序を特定できた。incident 判定とは独立の実欠陥（(a) 相当）として follow-up の価値あり。フレームの有無は本検証の結論の前提にしていない（unit からは本番の有無を確認できず、検品ゲートが確認する）。

## 7. 実施した検証

- `evidence-5998.jsonl` 全文の読取（cut で分割。python3/jq は環境拒否）。
- `decisions-5998.jsonl` の decision イベント26件の全件抽出（`grep -n '"event": "decision"'` → 行番号 → `sed -n 'Np'`）と、戦闘区間の action_plan の screen_kind/planned_actions 確認。
- `month_audit.py` の `_build_battle_resource_incident`・`_battle_resource_event`・`_battle_resources`・`_remaining_cards`・`_leftover_cards`・`_fingerprint`・`_read_decisions`・`_decision_rows`・`_decision_counts`・`_signals`・`_preserve_diag_frames`・`_save_diag_frame`/`_diag_frame_wanted` の静的確認。
- `judgment/battle.py` の `_battle_context`（unclassified_location 経路）と `flows/battle.py` の `battle_step`（cur 生成・`battle_start`/`battle_step_resolved`/`battle_egg_plan`/`battle_result` 記録・`_battle_start_ally_hp`・`_egg_available_unused`・`_leftover_cards`）、`decision_log._record`・`brains/hanjuku/bot.py` の records→observe 経路の確認。
- `docs/operations/hanjuku-battle-opening-menu.md`（#5959/v1668 の開幕資源メニュー条件）と `VERIFY-5987.md`（同ラン同構図の先例）との照合。
- fingerprint/incident_id の sha256 再計算は §1 のとおり環境が計算コマンドを拒否したため未実施（式・入力の照合のみ。検品ゲートが再計算する）。
- 秘密情報は含まない。git 書き込み・pytest・Slack 投稿は未実施。

## 検品ゲート追補（2026-12-01 04:1x、メイン Muse が直接確認）

- fingerprint 再計算: raw `8|battle_loss_with_resources|battle_loss_with_resources` → `c0fd484eed6de483`（issue 値と一致）。
- incident_id 再計算: raw `g1373-b4c4126f|1373|battle_loss_with_resources|card|ブレッツェル|A:500e6e8a:M498cfd|1796061255` → `11944730689d244d33b3`（issue 値と一致）。
- decisions.before 18 件を確認：窓 [1796061135.61, 1796061255.61] の decision 行は 18 件で、内訳（monster_menu_wait 6、battle_start/result/egg_plan/step_resolved 各1、confirm_overtaken 1、y_jump_* 4、situation_held 1、post_month_battle_resume 1）と一致。battle_start 1796061246.79 → battle_result 1796061255.60（約 8.8 秒）。
- 診断フレーム確認：本番 `hanjuku_month_audit_frames/11944730689d244d33b3/` は 30 件存在するが、first `1795889576599-text-a.png`・last `1795890971390-text-hold.png` で本件（17:54:15Z）の約 47.5 時間前のもの。**今回の戦闘を含まない**。§6 の機序もゲートで確認：audit レコードの `at`・`entered_at` は共に null（`battle_event.at` も null）のため `since=None` となり、`_preserve_diag_frames`（既定 `newest=False`）が `names[:30]`＝最古 30 件を選ぶ。コメントの意図（#5898「直近数分のフレーム」）を満たしていない。follow-up issue として別途起票する。
- 結論 **(d) 判定不能** を維持する。開始時 HP は `ally_hp_unread=true` の未読扱いで「機会なし」の証拠にしない（owner 2026-11-30）。卵は使用・残存の実測が無く、1 回の使用で使い切ったとも言えない。分岐 A/B はいずれも 18 件の決定行と矛盾しないため、直接観測できる事実だけでは確定できない。
