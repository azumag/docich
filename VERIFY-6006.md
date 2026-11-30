# VERIFY-6006 — [半熟英雄] 月内出撃ゼロ: ch8 月次処理がマップを占有

- 対象: docich#6006 / kind `zero_sortie` / fingerprint `6ab2fa34e0cc9f7a` / occurrence(incident_id) `ec2b79dff73bc7642aa5`
- ラン: `g1373-b4c4126f` / generation `1373` / `hanjuku-chart-v1683-menu-lag-speedup`（issue 記載。PR #6007 の版文字列で main 未マージ）/ 月 ch8 `22-6`
- 検証は read-only。実装・git 書き込み・Slack 投稿・SSH・テスト・ハッシュ再計算なし。フォーク再生成なし。
- 証拠: `audit-6006.jsonl`（本番 `hanjuku_month_audit.jsonl` の当該レコード 1 行の写し）と `decisions-6006.jsonl`（同ランの決定行 268 行の写し）。いずれも参照用の写しで commit 対象外。
- `handoff.md` 正本は `DOCICH_HANDOFF_PATH` 未設定のため未読（AGENTS.md §1）。issue 要約・現行コード・証拠写しを根拠に検証した。

## 結論: **(d) 判定不能**

直接観測できる事実では「検知は正確（確認済み出撃 0・departures 0）」「出撃は 1 回要求されたが 2 度の戦闘割り込みで未確定のまま」「月次処理は `month_done` で完了し、その後を占めたのは post-month ステータス処理・6 件の戦闘・城ジャンプ失敗」であり、各メカニズムはコード上の設計経路と一致する。しかし「残り約 430 秒に開始可能な出撃があったのに出撃要求が一度も出なかった」ことが設計上の正当な待機・検証か、プランナー側の欠陥かは決定行だけでは確定できない。`castle_jump_failed` ×3 の原因（一覧に城が無い正当な失敗か、ページング/読取の欠陥か）も決定行からは判別できない。

## 1. fingerprint / incident_id の式照合

`src/docich/hanjuku/month_audit.py` の `_build_incident`（L4267-4344）・`_incident_id`（L4154-4156）・`_fingerprint`（L4159-4161）・`_primary_signal`/`PRIMARY_SIGNALS`（L334-368, L4147-4151）で確認。

- `incident_id` = `sha256(f"{runtime_id}|{generation}|{chapter}|{month}")[:20]`
  - raw: **`g1373-b4c4126f|1373|8|22-6`**
    - `runtime_id`/`generation` は `evidence.identity` の値、`chapter=8`（int → f-string で `8`）、`month="22-6"`。
  - 期待値: issue の occurrence `ec2b79dff73bc7642aa5` と式・入力は一意に対応。
- `fingerprint` = `sha256(f"{chapter}|{kind}|{primary}")[:16]`
  - `primary = _primary_signal(signals)`。レコードの `signals` は `["monthly_scan_after_done","monthly_scan_yield","battle_grind"]`。
    - `PRIMARY_SIGNALS` を先頭から走査: `sortie_without_cards`〜`plan_starved`/`departure_failure`/`no_source` のメンバーは signals に無く、`monthly_scan`（members: `monthly_scan_hold`,`monthly_scan_after_done`,`monthly_scan_yield`）が最初にヒット → `primary="monthly_scan"`。`battle`（`battle_grind`）より前にあるため `signature="monthly_scan"` と一致。
  - raw: **`8|zero_sortie|monthly_scan`**
  - 期待値: issue の fingerprint `6ab2fa34e0cc9f7a` と式・入力は一意に対応。
- kind 判定の整合: `_close_month`（L5363-5364）は `departures == 0 and confirmed == 0 and confidence == 'high'` で `zero_sortie`。レコードは `sorties.confirmed=0`・`departures=0`・`launch_events=0`・`confidence="high"`・`confidence_reasons=[]` で一致。`order_start_without_launch` signal が無いのも `_decision_counts` が `order_start_departure = order_start(3) - roster_probe(3) = 0` と計算するため（L3992-3998）で、設計どおり。
- **再計算は未実施**: 本環境では python3 / jq / awk / sed / sha256sum / date 等が承認拒否された（VERIFY-5998 と同じ環境制約）。式と入力値はコードの呼び出し箇所から特定済みで、issue 値との照合は検品ゲートが行う形で残す。

## 2. decisions.before の照合（30 件、全件一致）

`_close_month` は `rows = _read_decisions(runtime, since=first_at, until=last_at, identity)`（L5321-5323）で月窓の決定行を取り、`_decision_rows(rows, 30)`（L4002-4016、`rows[-30:]` を投影）を `decisions.before` に入れる。

- 月窓: `month_summary.first_at=1796064829.4386265` 〜 `last_at=1796065822.6712692`。
- 証拠写し 268 行のうち窓内は **243 行**（`decisions.total=243` と一致）:
  - 除外: 行 1-7（前月末尾、at ≤ 1796064808）、行 8-9（`month_seen`/同時刻行、at=1796064829.4137 < first_at）、行 253-268（次月、at ≥ 1796065828.26 > last_at）。
  - 包含: 行 10（at=1796064840.97）〜 行 252（at=1796065804.93）の 243 行。
- `decisions.before` = 窓内最終 30 行 = **写しの行 223〜252**。先頭 at=1796065703.7954788（`situation_held`）・末尾 at=1796065804.9276648（`situation_held`）がレコードと一致。
- 30 件全てについて `at`/`decision`/`chart_step`/`screen_kind`/`reason`（および `source`/`target`/`purpose`/`roster_probe` がある行）を生行と突合し、**完全一致**。内訳: `situation_held`×2, `approx_map_fallback`×1, `castle_jump_open`×1, `castle_jump_scroll`×16, `castle_jump_failed`×1, `card_census_wait`×2, `order_start`×1, `battle_start`/`battle_egg_plan`/`battle_survival`/`battle_command_open_requested` 各1, `battle_power`/`battle_melee` 各1。
- なお写しは after 窓（close_at=1796065828.56 〜 +300s）の全 91 行を含まない（写しは at≈1796065899 で終わる）。`after` の照合は本検証の対象外とし、窓の決定的な検査は `before` に限定した。

## 3. 月 22-6 で何が起きたか（決定行の時系列、epoch `at`）

月窓は 1796064829.44（初観測）〜 1796065822.67（最終観測）、993.2 秒・445 観測・max_gap 9.80 秒。章 8、`started_clean=true`。

### 月次処理フェーズ（〜1796065090）

- 1796064851 `month_plan`/`month_extras_plan`/`recruit_priority_plan` → `month_sub_open`（たまご回復）→ `egg_recover*` → `month_sub_open`（しょうぐんぼしゅう）→ `month_sub_step` 連打で募集（カペリーニ・シェーブル加入）→ `recruit_batch_end` → 兵士補充・商店・`chikujou`（いちじょうだに 17G・まつやま 16G 増築）→ **1796065090 `month_done`「月一の購入を終了」**。
- 1796064877 に `order_dispatch_starved`「通常フェーズで pending 指示が order_start に届かないまま上限を超えたため、dispatch 枯渇を記録する（前景ワークへの譲…」— 月次メニュー作業が前景を占め pending 指示が開始できなかった記録。これは月次処理への設計上の譲歩。
- 月次メニュー処理は最初の観測から約 261 秒で完了しており、月全体（993 秒）を占有はしていない。

### 月次処理後（1796065090 〜 月末）

- 1796065097 `post_month_status_armed` + `month_confirm`（「うむッ!」）。post-month ステータス処理フローが arm される（`flows/month.py` L758-759 → `post_month_status.arm`）。
- **出撃要求（1 回のみ）**: 1796065108 `y_jump_confirm`（いちじょうだに）→ 1796065109 `y_jump_target_settle_hold` → **1796065111 `sortie_departure_requested`**（chart_step `A:18d77309:M1cee0c`、general=リースリング、target=いちじょうだに、`resulting_event=planned_not_yet_sent`「送信・受理・出発は未確認のまま在城事実を消さない」）。
- **1 度目の割り込み**: 1796065114 `launch_interrupted_by_battle` + `order_launched_unconfirmed`（screen=defense_started「せめこまれました表示」）+ `defense_observed`。`flows/map.py` L220-239 の経路: 出撃先ピッカーが目標決定前に戦闘で閉じ、`launched_unconfirmed` を記録（**「発射した」のではなく「成否・行先が未確定」の記録**）。
- 戦闘 1（味方ガルバンゾー、敵ヘラ系・召喚戦）: 1796065120 `battle_start` → 1796065239 `battle_result` win（約 119 秒）。途中 1796065231 に `sortie_target_resumed`/`sortie_target_rejump`/`y_jump_open`（マーカー復元で Y ジャンプやり直し）→ 1796065239 `y_jump_confirm` → `post_month_battle_resume`「戦闘で中断した月次ステータス処理を優先し、出撃計画ではなく元の確認手順へ戻る」。
- **2 度目の割り込み**: 1796065254 `launch_interrupted_by_battle` + `order_launched_unconfirmed`（再びリースリング→いちじょうだに、screen=battle）。
- 戦闘 2（味方ユイートル）: 1796065254 `battle_start` → 1796065390 `battle_result` **loss**（約 136 秒）。
- **1796065390 `post_month_sortie_floor`**「当月に成立した出撃がまだ無く開始可能な指示があるため、月次確認を延期してマップを出撃計画へ明け渡す」+ `unreadable_card_block_expired` + `chart_adjust_applied`（12 件の注文を再キュー）+ `order_start`（roster_probe）+ `castle_jump_open`（target=いちじょうだに）。
- その後 ~430 秒: `castle_jump_scroll`×17 → **1796065436 `castle_jump_failed` #1** → `approx_map_fallback`×3 → 戦闘 3（5529-5554 win、クランベリー）→ 戦闘 4（5585-5601 win）→ `castle_jump_open`/`scroll`×17 → **1796065633 `castle_jump_failed` #2** → `order_start`（roster_probe #2、5659）→ 戦闘 5（5673-5693 loss、クランベリー、`battle_hero_retreat_open` あり）→ `approx_map_fallback` → `castle_jump_open`/`scroll`×16 → **1796065746 `castle_jump_failed` #3** → `order_start`（roster_probe #3、5757）→ 戦闘 6 が 1796065790 `battle_start` で始まり、月末 1796065822 時点で未決着（最後の決定は 1796065804 `situation_held`）。
- `flow.post_month_status`（レコード）: `stage="open_menu"`, `floor_yields=48`, `phase_reads=4`。`SORTIE_FLOOR_YIELDS=48`（`post_month_status.py` L64）の上限に到達しており、月末まで post-month ステータス処理は open_menu 段階のまま掃引を完了していない。

### 「3 order_starts が 0 発射」の内訳

- 月内 `order_start` は **3 件とも `roster_probe:true`**（1796065390/5659/5757、いずれも general=「—」・purpose=move・source=いちじょうだに・target=ボス、reason「暫定: 帰還の到着確認としていちじょうだにの将軍一覧を読む」）。`_decision_counts` が `order_start_departure=0`・`order_start_roster_probe=3` と計算する設計どおりの読み取り専用プローブで、**発射を意図した order_start ではない**。
- 実際の発射要求は `sortie_departure_requested` 1 件（リースリング→いちじょうだに、purpose は move＝自城への移動/帰還系で敵出撃ではない）のみで、2 度の戦闘割り込みにより `order_launched_unconfirmed` ×2 で未確定終了。`order_launched`/`sortie_launch_confirmed`/`sortie_departed_observed`/`sortie_launch_unconfirmed_kept`（`LAUNCH_DECISIONS`）の行は月内 0 件。
- `world.sorties` には `A:18d77309:M1cee0c`（リースリング、status=`launched_unconfirmed`、age_ticks=245）と `A:f47a851f:M5ceada`（ヘルメス、同 622）が残るが、`launched_unconfirmed` は「出撃の成否と行先が未確定」の記録であり発進の証明ではない（`flows/map.py` L237-239）。`month_sorties.launches`（敵城への確定出撃台帳、`purpose=='move'` は計数しない L3537-3541）は 0 のまま。

## 4. 判定の検討

### 直接観測で言えること

1. 確認済み出撃 0・departures 0・launch_events 0 は事実で、`zero_sortie`/`high` の検知条件を満たす。誤検知ではない。
2. 出撃は「試みられて戦闘に阻まれた」: `sortie_departure_requested` 1 件 → `launch_interrupted_by_battle` ×2（いずれも敵の攻撃 `defense_started`/`battle` が出撃先ピッカーを目標決定前に閉じた）→ `order_launched_unconfirmed` ×2。月次処理が直接阻んだ形跡は無く、阻害要因はゲーム側の戦闘。
3. `month_done` は月開始から約 261 秒で完了。issue 標題の「月次処理がマップを占有」は月次メニュー期間（dispatch_starved が記録する設計上の譲歩）については事実だが、月全体を占有したわけではない。完了後を占めたのは post-month ステータス処理（各戦闘後に `post_month_battle_resume` が「月次ステータス処理を優先」と明示する設計経路、`resume_after_battle` L1658-1715）と戦闘 6 件・城ジャンプ失敗である。
4. `post_month_sortie_floor` は設計どおりマップを出撃計画へ明け渡し（`floor_yields` は上限 48 に到達）、`chart_adjust_applied` で 12 件の注文が再キューされた。それでも床明け渡し後の約 430 秒に新たな `sortie_departure_requested` は 0 件で、`order_start` は roster_probe（読み取り専用）3 件と `castle_jump_failed` ×3・`approx_map_fallback`・`card_census_wait`・戦闘のみだった。
5. `order_start_without_launch` signal が無いのは、発射意図の order_start が 0 件（全て roster_probe）だからで、検知ロジックの不整合ではない。

### 判別できない分岐（(d) の根拠）

- **分岐A（設計どおり・外部要因説）**: 唯一の出撃要求は敵の待ち伏せ攻撃 2 連続で阻まれ（ゲーム側のイベント）、床明け渡し後は帰還確認プローブ（recall_verification: マンゴスチン→あるまむーん arrival_unconfirmed）と城への移動・4 件の防衛戦が設計上の優先順位で時間を使い、月が終わった。各メカニズムは全て設計経路と一致し、コード上の誤りは観測されない → (b) 相当。
- **分岐B（実欠陥の余地）**: 床明け渡し後に 12 件の pending 注文があったのに約 430 秒間 `sortie_departure_requested` が 0 件なのは、(i) 注文の出撃元が現在地から開始不能で roster プローブと城ジャンプが正当な前段階だった、(ii) `castle_jump_failed` ×3 が「しろ」一覧のページング/読取欠陥で本来到達できた城へ行けなかった、(iii) post-month ステータス処理が `open_menu` のまま `floor_yields` 上限まで譲り続けて掃引を完了できなかった、のいずれかが欠陥である可能性を排除できない → (a) の余地。

決定行には注文の出撃元の在城状態・「しろ」一覧の内容・プローブがゲートする条件の詳細が無く、(i)(ii)(iii) のいずれが実際かを直接観測で確定できない。

### 各結論候補との照合

- **(a) 実欠陥**: 「出撃を阻んだ直接因は戦闘（外部）」までが観測事実。その先の「残り時間に開始可能な出撃があったか」「城ジャンプ失敗が欠陥か」は未確定。
- **(b) 設計どおり**: 観測された全メカニズム（戦闘後の月次優先・床譲歩の上限・読み取り専用プローブ・フォールバック）は設計経路と一致するが、「月内出撃ゼロ」という結果自体は設計が防ごうとした事象であり、設計どおりの結果とは言い切れない。
- **(c) 誤検知**: `confirmed=0`/`departures=0` は事実と一致し、検知の前提は崩れない。
- **(d) 判定不能を維持**。

### 推測（結論の根拠から分離）

- 推測1: リースリングの `A:18d77309:M1cee0c`（world.sorties では あるまむーん→いちじょうだに、purpose=move）は自城間の移動/帰還系であり、仮に発進しても敵出撃としては計数されない。`sortie_departure_requested` の「出撃」表現はゲーム用語としての出撃で、監査の出撃（敵城向かい）とは別物の可能性がある。
- 推測2: `castle_jump_failed` ×3 は対象城が「しろ」一覧の表示範囲/並びに無かったか、ページング未対応の可能性があるが、一覧内容の証拠が無い。
- 推測3: post-month ステータス処理が `open_menu` に留まったのは、各観測が床譲歩・プローブ・城移動・戦闘に取られ、`phase_reads` が進まなかったためと推測される（floor_yields=48 は譲歩が実際に行われた回数）。

## 5. 実施した検証

- `audit-6006.jsonl` 全文の読取（cut で分割。python3/jq/awk/sed は環境拒否）。
- `decisions-6006.jsonl` の月窩 243 行の同定（`at` 範囲で行 10-252）と `decisions.before` 30 件の全件突合（`at`/`decision`/`reason`/`screen_kind`/`chart_step`/`source`/`target`/`purpose`/`roster_probe`）。
- `order_start`×3 の `roster_probe:true` 確認、`sortie_departure_requested`/`launch_interrupted_by_battle`/`order_launched_unconfirmed`/`post_month_sortie_floor`/`post_month_battle_resume`/`castle_jump_*`/`month_done` の時系列トレース。
- `month_audit.py` の `_build_incident`・`_incident_id`・`_fingerprint`・`_primary_signal`/`PRIMARY_SIGNALS`・`_decision_counts`・`_decision_rows`・`_signals`・`_departures`・`_read_decisions`・`_close_month` の静的確認。
- `flows/map.py`（`launched_unconfirmed` 記録経路 L220-239、`_month_sorties`/`_note_sortie_launch` L3521-3541、`confirm_sortie_launch_from_field` L3544-）、`flows/post_month_status.py`（`resume_after_battle` L1658-1715、床譲歩 L1865-1893、`SORTIE_FLOOR_YIELDS=48`/`SORTIE_FLOOR_IDLE_YIELDS=3` L64/73）、`strategy/orders.py`（`arm_sortie_floor_dispatch`/`active_sortie_floor_dispatch` L1075-1093、`LAUNCH_PRIORITY_*` L1071-1072）の確認。
- fingerprint/incident_id の sha256 再計算は §1 のとおり環境が計算コマンドを拒否したため未実施（式・入力の照合のみ。検品ゲートが再計算する）。
- 秘密情報は含まない。git 書き込み・pytest・Slack 投稿・SSH は未実施。

## 検品ゲート追補（2026-12-01 05:01、メイン Muse が直接確認）

- fingerprint 再計算: raw `8|zero_sortie|monthly_scan` → `6ab2fa34e0cc9f7a`（issue 値と一致）。
- incident_id 再計算: raw `g1373-b4c4126f|1373|8|22-6` → `ec2b79dff73bc7642aa5`（issue 値と一致）。
- decisions.before 30 件を確認：窓内の決定行と全件一致（先頭 1796065703.7954788、末尾 1796065804.9276648）。decisions.total=243、first_at 1796064829.44 / last_at 1796065822.67 とも一致。
- 結論 **(d) 判定不能** を維持する。検知自体は正確（確認済み出撃 0・departures 0）で、唯一の出撃要求が 2 度の戦闘割り込みで未確定となった経緯も決定行と一致する。一方、床明け渡し後の約 430 秒に開始可能な出撃があったか、`castle_jump_failed` ×3 が正当な失敗か読取欠陥かは、決定行だけでは確定できない。推測は結論の根拠から分離されている。
