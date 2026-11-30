# VERIFY-6012 — [半熟英雄] 月内出撃ゼロ: ch8 出撃開始後に発射されない

- 対象: docich#6012 / kind `zero_sortie` / fingerprint `2a53671cf459ccc5` / occurrence(incident_id) `cba32385afcea71777e4` / key `2a53671cf459ccc5/22-7/198987`
- ラン: `g1373-b4c4126f` / generation `1373` / `hanjuku-chart-v1684-menu-lag-speedup`（issue 記載。PR #6007 の版文字列で main 未マージ）/ 月 ch8 `22-7`
- 検証は read-only。実装・git 書き込み・フォーク再生成・Slack 投稿・SSH・テスト・ハッシュ再計算なし。
- 証拠: `audit-6012.jsonl`（本番 `hanjuku_month_audit.jsonl` の当該レコード 1 行の写し）と `decisions-6012.jsonl`（同ランの決定行 1482 行の写し、at=1796065728–1796067582 の superset）。いずれも参照用の写しで commit 対象外。
- `handoff.md` 正本は `DOCICH_HANDOFF_PATH` 未設定のため未読（AGENTS.md §1）。issue 要約・現行コード・証拠写しを根拠に検証した。
- 環境制約: python3 / jq / awk / rg / sha256sum / リダイレクトは承認拒否（VERIFY-6006/5998 と同系）。grep / sed -n / cut / head / tail / wc / sort / uniq は使用可。ハッシュ再計算は未実施で、式と入力値の照合に留める（検品ゲートが再計算する）。

## 結論: **(d) 判定不能**

直接観測できる事実では「検知は正確（確認済み出撃 0・departures 0・launch_events 0）」「発射意図の order_start は 2 件あったが、1 件目（アポロン move）は敵出撃の戦闘割り込み後に切り札一覧不可読で設計どおり取消、2 件目（カペリーニ retake）は sortie_confirm 承認予定と目標城への y_jump 途中で防衛戦闘に割り込まれ、月末までに再開されなかった」「月を占めたのは月次メニュー約 362 秒・post-month ステータス処理約 827 秒・5 件の戦闘・失陥が確認される前の城 いちじょうだにへの castle_jump 失敗 5 回と読み取りプローブ群」であり、各メカニズムはコード上の設計経路と一致する。しかし「残り時間に開始可能な出撃があったのに発射要求が一度も出なかった」ことが設計上の正当な待機・検証か、プランナー側の欠陥かは決定行だけでは確定できない。特にカペリーニ出撃が戦闘後に再開されなかった理由（別の戦闘が直後に始ったため時間切れか、出撃フロー側の中断処理の問題か）は決定行からは判別できない。

## 1. fingerprint / incident_id の式照合

`src/docich/hanjuku/month_audit.py` の `_build_incident`（呼出 L4319-、`primary`/`signature`/`fingerprint`/`incident_id` 代入 L4390-4393）・`_incident_id`（L4206-4208）・`_fingerprint`（L4211-4213）・`_primary_signal`/`PRIMARY_SIGNALS`（L334-368, L4199-4203）・`_decision_counts`（L4040-4051）・`_signals`（L4083-4097）・`_close_month` の kind 判定（L5406-5422）で確認。

- `incident_id` = `sha256(f"{runtime_id}|{generation}|{chapter}|{month}")[:20]`（L4207-4208）
  - raw: **`g1373-b4c4126f|1373|8|22-7`**
    - `runtime_id`/`generation` は `evidence.identity` の値（`g1373-b4c4126f` / `1373`）、`chapter=8`（int → f-string で `8`）、`month="22-7"`。
  - 期待値: issue の occurrence `cba32385afcea71777e4` と式・入力は一意に対応。
- `fingerprint` = `sha256(f"{chapter}|{kind}|{'+'.join(signals)}")[:16]`（L4212-4213）。`_build_incident` は `_fingerprint(chapter, kind, [primary])`（L4393）で呼ぶため実効 raw は `f"{chapter}|{kind}|{primary}"`。
  - `primary = _primary_signal(signals)`。レコードの `signals` は `["order_start_without_launch","monthly_scan_after_done","monthly_scan_yield","battle_grind"]`。
    - `PRIMARY_SIGNALS` を先頭から走査: `departure_failure`（members: `order_start_without_launch`,`launch_confirmation_missing`,`departure_cancelled`、L355-356）が `order_start_without_launch` にヒット。`monthly_scan`（L361-362）・`battle`（L364）より前にあるため **`primary="departure_failure"`**。`signature="departure_failure"`（L4392）と一致。
    - ※ VERIFY-6006（22-6）では signals に `order_start_without_launch` が無く `monthly_scan` が primary だった。今回は departure_failure が優先される点が異なる。
  - raw: **`8|zero_sortie|departure_failure`**
  - 期待値: issue の fingerprint `2a53671cf459ccc5` と式・入力は一意に対応。
- kind 判定の整合: `_close_month`（L5415-5416）は `departures == 0 and confirmed == 0 and confidence == 'high'` で `zero_sortie`。`started_clean=true`・`chapter_changed=false`・`irregular_month=false`・`boss_month={}` で skipped/boss 経路にも該当しない。レコードは `sorties.confirmed=0`・`departures=0`・`launch_events=0`・`confidence="high"`・`confidence_reasons=[]` で一致。
- `order_start_without_launch` signal（L4089-4093）: `order_starts = counts['order_start_departure'] = 2` で `departures=0` のため発火。設計どおり。
- **再計算は未実施**: python3 / sha256sum は環境拒否。式と入力値はコードの呼び出し箇所から特定済みで、issue 値との照合は検品ゲートが行う形で残す。

## 2. decisions.before の照合（30 件、全件一致）

`_close_month` は月窓 `[first_at, last_at]` の決定行を `_read_decisions`（L3945-）で取り、`_decision_rows(rows, 30)`（L4054-4068、`rows[-30:]` を投影）を `decisions.before` に入れる。

- 月窓: `month_summary.first_at=1796065828.5582728` 〜 `last_at=1796067481.99914`（`closed_at=1796067483.22444`、first_tick=198987 / last_tick=199826）。
- 証拠写し 1482 行のうち窓内は **467 の decision 行**（`decisions.total=467` と一致）:
  - ファイル行範囲: 行 76（at=1796065833.5137668）〜 行 1381（at=1796067481.9870465）。
  - 除外: 行 1-75（前月末尾。行 68 at=1796065822.37、行 69-75 at=1796065828.264583 < first_at=…828.558）、行 1382 以降（at ≥ 1796067483.197 > last_at）。
  - 窓内 1306 行のうち `event="decision"` が 467 行（`event="action_plan"` は 839 行の計画ペア）。窓内に窓外の `at` を持つ行が無いことも確認（at<5828.5 / at>7482.0 のパターンで 0 件）。
- `decisions.before` = 窓内最終 30 の決定行 = 抽出行 **438〜467**。先頭 at=1796067261.5453737（`monster_menu_choice`）・末尾 at=1796067450.4752338（`y_jump_unknown_hold`、target=しらかわ）がレコードと一致。同時刻の `battle_enemy_transform_observed`（抽出行 437、同 at）は `rows[-30:]` の対象外で設計どおり。
- 30 件全てについて `at`/`decision`/`chart_step`/`screen_kind`/`reason`（および `general`/`source`/`target`/`purpose` がある行）を生行と突合し、**完全一致**。内訳: `monster_menu_choice`×7, `enemy_general_menu_wait`×3, `monster_skill_stall`×2, `monster_menu_choice`（ひとなつのこい）×3, `house_deferred_sortie`×2, `battle_draw_hold`×2, `y_jump_unknown_hold`×2（target=しらかわ）, `situation_held`, `experience_result`, `battle_result`（win）, `battle_start`/`battle_egg_plan`/`battle_survival`/`battle_command_open_requested`/`battle_command_open_wait` 各1, `battle_retreat_banned`（general=チキータ）, `battle_egg_conserve`, `battle_melee`×4。
- なお証拠写しは after 窓（`window_start_at=1796067483.22444` 〜 `window_end_at=1796067783.22444`、after.decisions=99）の全行を含む（写しは at≈1796067582 まで）。`after` の照合は本検証の対象外とし、窓の決定的な検査は `before` に限定した。after.rows には月末後の新規出撃フロー（後述 §3）が写っている。

## 3. 月 22-7 で何が起きたか（決定行の時系列、epoch `at`）

月窓は 1796065828.56（初観測）〜 1796067481.99（最終観測）、1653.4 秒・840 観測・max_gap 14.08 秒。章 8、`started_clean=true`。証拠写しの decision 行は抽出上 467 行。

### 月次処理フェーズ（〜1796066190、約 362 秒）

- 1796065833 `battle_result` win（前月末尾の戦闘決着、phase=month_menu）→ `house_scan_started`（国ステータス: 将軍数・兵士数・半熟レベル）→ `recruit_batch_planned`/`recruit_priority_plan`（資金余裕・将軍不足で募集優先）→ `month_sub_open`（たまごかいふく）→ `egg_recover_select`/`egg_recover_confirm`/`egg_recover`。
- 1796065919 `order_dispatch_starved`（phase=concert。「通常フェーズで pending 指示が order_start に届かないまま上限を超えた」— 月次メニュー作業が前景を占めた記録。6006 と同じ設計上の譲歩）。
- `month_sub_open`（しょうぐんぼしゅう）→ `month_sub_step` 連打で募集（`recruit_candidates_seen` ショコラ → `recruit_join_announced` → `recruit_batch_continue`/`recruit_batch_end`）→ `soldier_refill`/`soldier_refill_receipt` → 築城関連（`chikujou`×1, `chikujou_scroll`×39, `chikujou_held`, `chikujou_leftover_refusal`, `chikujou_max_level_seen`, `chikujou_skip_after_hold`「築城の保留後に skipped のまま月を終えた」）→ `month_merchant_skipped`, `bargain_plan`, `merchant_cards_unbought`。
- **1796066190.12 `month_done`「月一の購入を終了」**。月次メニューは月全体（1653 秒）の約 22% で完了。

### post-month フェーズ開始と即時の床譲歩（1796066191〜）

- 1796066191.9 `post_month_status_armed` + `month_confirm`（「うむッ!」）。
- **1796066195.4 `post_month_sortie_floor`**「当月に成立した出撃がまだ無く開始可能な指示があるため、月次確認を延期してマップを出撃計画へ明け渡す」+ `card_census_wait` + `chart_adjust_applied`（12 件の注文を再キュー: いちじょうだに→ボス系プローブ、アポロン move、ピオーネ/ガルバンゾー/ヴィーナス/ギー/ドリアン/デーメーテール/ブカティーニ/セミヨン → おだわら等）。6006 では床譲歩まで約 260 秒かかったが、今回は arm 直後の最初のフィールド観測で即座に発火した。

### 出撃試行 1（アポロン move）— 戦闘割り込み + 切り札不可読で取消

- 1796066195-6226 `castle_jump_open`（target=いちじょうだに、理由「出撃元の城へ」）→ `castle_jump_scroll`×16 → **1796066226.97 `castle_jump_failed` #1** → `castle_jump_abandoned`「この出撃元の注文を諦めて別の城から組み直す」。
- **1796066231.30 `order_start` #1（departure）**: chart_step `A:18d77309:Mb6dcaf`、general=アポロン、purpose=move、source=ながはま、target=あるまむーん、reason「暫定: しまばらへの中継としてあるまむーんへ移動」。`castle_jump_open`→ながはま → `castle_jump_confirm`@6243.5。
- **割り込み**: 1796066244.86 `sortie_arrival_confirmed` + `attack_observed`（general=リースリング、chart `A:18d77309:M1cee0c`、screen=attack_started「のりこんだ表示」）。これは前月に発射済みの移動出撃（world.sorties で status=arrived）の到着確認で、敵地での攻撃に発展。**1796066250.44 `battle_start`**（リースリング）→ 戦闘メニュー・召喚獣戦（egg_battle、battle_summon_card_*）→ **1796066331.12 `battle_result` unclassified**（「最終HPが0/非0で確定しないため未分類」）→ `post_month_battle_resume`。
- 戦闘後に同一注文（Mb6dcaf）を再開: `castle_jump_confirm`→ながはま@6342 → `general_list_scanned`/`garrison_partial_seen`/`move_general_picked`（アポロン）@6345 → `egg_uses_seen`/`cards_autocarried` → `card_select` で `situation_held`×2 → **1796066348.67 `card_list_unreadable_depart`**「切り札一覧を読み取れないため、計画の切り札無しで出撃を続行する」→ `sortie_confirm` で `situation_held`×7（「携行切り札の読取が不確実または計画と不一致のため出撃承認を保留」@6349-6356）→ **1796066357.80 `unreadable_card_loop_blocked` + `sortie_kit_empty_cancel` + `order_failed`**「携行札なしの出撃を避けるため取り消して次の指示へ進む」。
- 結果: `sortie_departure_requested` には到達せず、設計どおりの「読めない切り札一覧 → 空携行を避けて取消」経路で終了（plan.orders でも `A:18d77309:Mb6dcaf`="failed"）。

### 帰還確認プローブ（roster_probe）と防衛戦闘 ×3

- **1796066362.46 `order_start` #2（roster_probe:true）**: chart `A:06e98e5c:Maf1f55`、general=「—」、purpose=move、source=いちじょうだに、target=ボス、reason「暫定: 帰還の到着確認としていちじょうだにの将軍一覧を読む」。`castle_jump_open`→いちじょうだに → scroll×17 → **1796066420.82 `castle_jump_failed` #2**。
- 1796066473 `source_not_under_cursor`（「出撃元に着いたと推定したがカーソル位置に城の屋根が無いため全体マップで選び直す」）→ **1796066481.62 `defense_observed`**（「せめこまれました表示」、castle=おかざき）→ **1796066495.19 `battle_start` #2**（味方ガルバンゾー vs 敵タピオカ、召喚獣バブルストーム戦）→ **1796066593.95 `battle_result` win**（約 99 秒）→ `post_month_battle_resume`。
- `castle_jump_open`→いちじょうだに（probe 継続）→ scroll×16 → **1796066627.28 `castle_jump_failed` #3** → `approx_map_fallback`×2 → **1796066643.87 `order_start` #3（roster_probe:true、同じ probe の再キュー）** → `situation_held`（マップ位置を屋根アンカーで再特定できない）→ **1796066673.82 `field_encounter_observed`（リースリング）** → **1796066680.03 `battle_start` #3** → `battle_hero_retreat_open`（「主人公の敗北によるゲームオーバーまたは一般将軍の喪失を避けるため退却の可否を確認」）→ **1796066698.24 `battle_result` loss**（約 18 秒）→ `post_month_battle_resume`。
- `castle_jump_open`→いちじょうだに → scroll×16 → **1796066792.22 `castle_jump_failed` #4** → `card_census_wait`/`situation_held`/`approx_map_fallback` → **1796066801.60 `order_start` #4（roster_probe:true、同 probe の再々キュー）**。

### post-month ステータス掃引（1796066801〜7018、約 217 秒）

- probe の合間に post-month フローが前景を占有: `post_month_roster_marker_mapped`/`house_egg_seen`/`post_month_location_confirmed`/`post_month_status_close_probe` を どうし・マカデミア・ガルバンゾー・ロックフォール・カペリーニ・リーキ・ソーピニヨン（`post_month_roster_marker_unverified`→後に confirmed）・マスカット・ビシソワーズ の各将軍について反復。
- 1796066915 `order_dispatch_starved`（phase=shop）。
- **1796066943.90 `post_month_status_complete`**「全将軍の個別卵・所在地を確認したため帰還・修理・所在確定を開始」+ `post_month_general_departed`×6（ヘルメス・トレビス・クランベリー・リースリング・バーミセリ・ユイートル。「将軍名簿を末尾まで実測したが本人がいないため旧状態を除籍」— 名簿不在の記録であり死亡の断定ではない）。
- 1796067010.80 `post_month_location_confirmed`（ソーピニヨン）→ `post_month_task_result`（resulting_event=castle_verified）→ **1796067018.67 `post_month_sequence_finished`**「月次の個別確認と状態別の処理を終えて通常攻略の計画へ制御を返す」。post-month フローは完了し、以後の戦闘では `post_month_battle_resume` は出ない（実際 7226 以降の戦闘では未出）。

### 城 いちじょうだに の jump 失敗 #5 と全体マップ確認

- 1796067028-7105 `castle_jump_open`→いちじょうだに → scroll×16 → **1796067105.88 `castle_jump_failed` #5** + `castle_jump_abandoned` → `close_panel`。これが いちじょうだに への jump 試行の最後（失敗は計 5 回、scroll は計 80 件のうち大部分）。
- 1796067112-7117 `world_map_open` → `world_map_owners` → **`castle_lost_observed` resulting_event=`lost:いちじょうだに`**「全体マップで城の旗が敵の色になったため失陥として奪還対象にする」→ `world_anchor_from_yview` → **`sortie_unverified_rearmed`**（chart `A:bde51c11:Mbe1ca1`。「全城マップにユニットが見えず行軍記録も無いままの出撃を指示待ちへ戻し、次月に選び直す」— トレビスの I:bde51c:12ff51d1 おかざき→おだわら retake が対象）→ `world_map_units` → `goal_queued`（いちじょうだに）。
- **注意**: いちじょうだに への castle_jump 失敗 5 回は全て **失陥がマップで確認される（7117）より前**に発生している。それ以前に所有を知らなかった可能性を排除できない（推測は §4 で分離）。

### 出撃試行 2（カペリーニ retake）— sortie_confirm 直前で防衛戦闘に割り込み

- 1796067120 `chart_adjust_applied`（ながはま→しらかわ）→ `sortie_location_recheck_queued`（ヘルメス）→ **`sortie_march_overdue`**（chart `A:f47a851f:M5ceada`、ヘルメス、あるまむーん→しらかわ attack。「敵城への出撃が上限の観測内に入城も経由も観測されないため、オーダーを未発射に戻す」、resulting_event=`relaunch:1`）→ **`sortie_move_arrival_observed`**（マカデミア、あるまむーん→ながはま。「自城への移動で本人のステータスが行先の在城を示したため到着を確認」）。
- **1796067120.29 `order_start` #5（roster_probe:true）**: chart `A:3db46a4a:M2e9050`、purpose=attack、source=ながはま、target=しらかわ、reason「暫定: 膠着のためながはまの将軍一覧を読んでからしらかわへ出撃する」。`castle_jump_confirm`→ながはま@7132 → `general_list_scanned`/`garrison_seen`/`roster_probe_complete`/`order_done`@7156.5（「読取のみの指示を終了」— この probe は完了）。
- 1796067159.86 `sortie_overdue_retired`（ヘルメスの行軍記録を片付け）+ `chart_adjust_applied`（カペリーニ retake あるまむーん→しらかわ、リーキ move）→ **`order_start` #6（departure）**: chart `A:3db46a4a:M5ceada`、general=カペリーニ、purpose=retake、reason「暫定: カペリーニで奪われたしらかわを奪還」。
- `castle_jump_confirm`→あるまむーん@7163.6（「出撃元は将軍一覧で主人公が居ると確認した城なので、Xメニューを経由せずSELECTで主人公の城へ飛ぶ」— 今回は jump 失敗せず到達）→ `house_deferred_sortie` → `general_list_scanned`/`garrison_partial_seen`（カペリーニ）@7186.4 → `sortie_input`×9（card_select の有限探索）+ `ledger_drift`@7192.6 + `card_scroll`×2 + `card_pick`×3 → **1796067208.64 `sortie_confirm`**「出撃確認で読み取った切り札が計画と一致したため承認を予定」→ `situation_held`@7209.8 → **`y_jump_open` target=しらかわ@7212.0** → `y_jump_unknown_hold`@7213.5。
- **割り込み**: **1796067220.66 `defense_observed`**（「せめこまれました表示」、castle=おかざき）→ **1796067226.61 `battle_start` #4**（味方ヘスティア vs 敵アテナ、ally_hp=25）→ 召喚獣戦（敵が卵で変身 `battle_enemy_transform_observed`、monster_menu_choice「ホットないちげき」等）→ **1796067397.68 `battle_result` win**（約 171 秒）→ `experience_result`。
- 直後 **1796067428.61 `battle_start` #5**（味方チキータ、ally_hp=74、context=unclassified）→ `battle_command_open_requested`/`battle_retreat_banned`/`battle_egg_conserve`/`battle_melee`×4（「卵の激突リスクあり・戦線位置未校正のため入力保留」）→ `y_jump_unknown_hold` target=しらかわ@7450.5 → **月末 1796067481.99**。この戦闘に `battle_result` は月内に無く、未決着のまま月が閉じた。
- カペリーニ出撃（M5ceada）は `sortie_confirm` の承認「予定」段階で中断され、`sortie_departure_requested`/取消/失敗のいずれの決定行も月内に無い。plan.orders では `A:3db46a4a:M5ceada`="pending" のまま。

### 月末後（after 窓、参考・監査レコード内の直接観測）

- after.rows（1796067753-7783）には `order_start`（departure）を経た新規出撃フローが写る: デュオニソス（chart `A:71b8269f:M34a434`）の `garrison_partial_seen`/`egg_uses_seen`/`sortie_input`×7/`card_scroll`/`card_pick`×3/`sortie_confirm`/`y_jump_open` target=おだわら まで進行（after.counts: order_start=2, order_start_departure=2, sortie_confirm=1）。after 窓 300 秒でも departures=0/launch_events=0 だが、**月を閉じた直後に発射系フローが動いている**ことは直接観測できる。

### 「6 order_starts の内訳」と発射系決定の不在

- 月内 `order_start` は **6 件**: departure 2（アポロン move @6231、カペリーニ retake @7159）+ roster_probe 4（いちじょうだに 帰還確認 @6362/@6643/@6801 の 3 回再キュー + ながはま roster @7120）。`roster_probe:true` フィールドを生行で確認済み（行 555/746/841/1089 が true、行 401/1125 はフィールド無し）。`order_start_departure=2`・`order_start_roster_probe=4` は `_decision_counts`（L4044-4050）の計算と一致。
- `LAUNCH_DECISIONS` 系（`sortie_departure_requested`/`order_launched`/`order_launched_unconfirmed`/`sortie_launch_confirmed`/`sortie_departed_observed`/`sortie_launch_unverified`/`sortie_launch_failed`/`sortie_cancelled_observed`/`launch_interrupted_by_battle`）の決定行は窓内 **0 件**（grep で確認）。`sorties.departure_requested=0`・`launch_events=0` と一致。
- world.sorties の 3 件（リースリング M1cee0c arrived、マカデミア Meb80e1 arrived、トレビス 12ff51d1 overdue）はいずれも**前月以前に発射された行軍**の状態で、月内の発射イベントではない（リースリングの到着・攻撃は月内に観測されたが launch 自体は月前）。`month_sorties.launches`（敵城向かいの確定出撃台帳、purpose=move は計数しない）は 0 のまま。
- flow.recall_verification: マンゴスチン→あるまむーん `arrival_unconfirmed`（requested_tick=180009）— 帰還確認が月末時点で未確定のまま残っている記録。

## 4. 判定の検討

### 直接観測で言えること

1. 確認済み出撃 0・departures 0・launch_events 0 は事実で、`zero_sortie`/`high` の検知条件を満たす。誤検知ではない（(c) ではない）。
2. 発射意図の order_start は 2 件実在した。1 件目（アポロン move）は (i) 途中で前月発射済みリースリングの到着攻撃という戦闘に割り込まれ、(ii) 戦闘後の再開で切り札一覧が読めず `card_list_unreadable_depart`→`sortie_confirm` 保留×7→`sortie_kit_empty_cancel`→`order_failed` と、**「空携行での出撃を避ける」設計の取消経路**で終了。発射要求には未到達。
3. 2 件目（カペリーニ retake）は `sortie_confirm` の承認予定と目標城 しらかわ への `y_jump_open` まで進み、**その直後（order_start から約 49 秒後）に防衛戦闘（ヘスティア vs アテナ、約 171 秒）→ 直後に別戦闘（チキータ、月末まで未決着）**が発生し、月内に出撃フローへ復帰しなかった。`sortie_departure_requested` 未到達のまま plan.orders は pending。
4. 月を占めた内訳: 月次メニュー約 362 秒、post-month ステータス処理 約 662 秒（6191→6843 頃の掃引 + 7018 完了）＋その合間の戦闘 3 件、post-month 完了後の戦闘 2 件（計約 700 秒・重複あり）、castle_jump 失敗 5 回（全て target=いちじょうだに、各 16-17 scroll ≒ 数十秒ずつ）、roster_probe 4 件（完了は ながはま の 1 件のみ）、`card_census_wait`/`situation_held`/`approx_map_fallback` 各種。
5. `order_start_without_launch` signal・`departure_failure` primary・fingerprint/incident_id の式は全てコードと一致。検知ロジックの不整合は観測されない。
6. いちじょうだに は world_map で敵旗（失陥）と確認された（7117）が、それは jump 失敗 5 回（最終 7105）の**後**。失敗自体は「しろ」一覧に敵城が無いために起こり得るが、当時ボットが失陥を認識していたかは決定行からは確定できない（`world.lost` への登録は 7117 の観測による）。

### 判別できない分岐（(d) の根拠）

- **分岐A（設計どおり・外部要因説）**: 出撃試行 1 は切り札不可読という観測限界への設計上の安全取消、試行 2 はゲーム側の待ち伏せ戦闘 2 連続（月末またぎ）による中断。月次メニュー・post-month 掃引・プローブはいずれも設計経路で、コード上の誤りは観測されない。after 窓で即座に出撃フローが再開していることも「パイプライン故障ではなく時間切れ」説を支持する → (b) 相当。
- **分岐B（実欠陥の余地）**: (i) カペリーニ出撃が戦闘後に一切再開されなかったのは、直後の戦闘が月末を超えただけか、出撃フローの中断復帰（post-month 完了後は `post_month_battle_resume` が出ない設計）で pending 出撃が宙に浮いたままになったのか判別できない。(ii) いちじょうだに への roster_probe が jump 不可の敵城に対して計 3 回 order_start・5 回 jump を費やしたのは、失陥未確認の時期の正当な所在確認か、プローブ対象選定の欠陥か不明。(iii) `card_list_unreadable_depart`→`sortie_kit_empty_cancel` の取消が正しい保守動作か、カード一覧読取自体の欠陥かは決定行だけでは確定できない → (a) の余地。

決定行にはカード一覧の実画面内容・「しろ」一覧の収録城・出撃フローの中断状態機械の内部状態が無く、(i)(ii)(iii) のいずれが実際かを直接観測で確定できない。

### 各結論候補との照合

- **(a) 実欠陥**: 「出撃試行 2 が戦闘で阻まれ月内に復帰しなかった」までが観測事実。その先が設計上の時間切れか欠陥かは未確定。
- **(b) 設計どおり**: 観測された全メカニズム（床即時譲歩・戦闘優先・読み取り専用プローブ・jump 失敗→諦め→別城組み直し・不可読時の安全取消・post-month 掃引）は設計経路と一致するが、「月内出撃ゼロ」という結果自体は設計が防ごうとした事象であり、設計どおりの結果とは言い切れない。
- **(c) 誤検知**: `confirmed=0`/`departures=0`/`launch_events=0` は事実と一致し、発射系決定行の不在も確認済み。検知の前提は崩れない。
- **(d) 判定不能を維持**。

### 推測（結論の根拠から分離）

- 推測1: いちじょうだに への castle_jump 失敗は、敵城が「しろ」（自城）一覧に載らないため構造的に成功し得なかった可能性が高い。ただし失陥確認（7117）前の試行であり、プローブが「奪還済みか」の確認を意図していたなら失敗は情報になり得る。決定行には一覧内容の証拠が無い。
- 推測2: リースリング（M1cee0c、前月発射の move 出撃）が月内に到着・攻撃し battle_result=unclassified、その後 field_encounter で再戦して loss、さらに post_month_general_departed で名簿不在扱い、という流れは同一個体の経過と推測されるが、決定行の general 名一致以上の同一性証拠は無い。
- 推測3: チキータの battle_start@7428 はヘスティア戦と同一の待ち伏せの別将軍か、y_jump 移動中の別遭遇かは決定行からは判別できない（defense_observed は 7220 の 1 件のみ）。
- 推測4: カペリーニ出撃が戦闘後に再開されなかったのは、post-month フロー完了後は戦闘復帰先が出撃計画であり、直後のチキータ戦闘が月末を超えたため時間切れだった可能性があるが、出撃フローの再開条件の詳細はコード・決定行の範囲では未確認。

## 5. 実施した検証

- `audit-6012.jsonl` 全文の読取（cut で分割。python3/jq/awk/rg/sha256sum は環境拒否）。
- `decisions-6012.jsonl` の月窓同定（ファイル行 76-1381、at 範囲で first_at/last_at と照合、窓内外パターン grep で 0 件確認）と decision 行数 467 = `decisions.total` の一致確認。
- `decisions.before` 30 件（抽出行 438-467）の全件突合（`at`/`decision`/`chart_step`/`screen_kind`/`reason`/`general`/`source`/`target`/`purpose`）。
- `order_start`×6 の `roster_probe` フィールド生行確認（行 555/746/841/1089=true、行 401/1125=フィールド無し）→ departure 2 / probe 4 の一致。
- 発射系決定（`sortie_departure_requested`/`order_launched*`/`launch_interrupted_by_battle`/`sortie_launch_*`/`sortie_cancelled_observed`）が窓内 0 件であることを grep で確認。
- 全 `order_start`/`sortie_*`/`month_done`/`post_month_*`/`castle_jump_*`/`battle_start`/`battle_result`/`defense_observed`/`world_map_*`/`chart_adjust_applied`/`sortie_march_overdue`/`sortie_move_arrival_observed`/`sortie_unverified_rearmed`/`sortie_overdue_retired` の時系列トレース（決定行 467 件を at/decision/reason/target 等で抽出して精読）。
- `month_audit.py` の `_build_incident`・`_incident_id`・`_fingerprint`・`_primary_signal`/`PRIMARY_SIGNALS`・`_decision_counts`・`_decision_rows`・`_signals`・`_departures`・`_read_decisions`・`_close_month`（L5395-5440）の静的確認。
- fingerprint/incident_id の sha256 再計算は §1 のとおり環境が計算コマンドを拒否したため未実施（式・入力の照合のみ。検品ゲートが再計算する）。
- 秘密情報は含まない。git 書き込み・pytest・Slack 投稿・SSH は未実施。

## 検品ゲート追補（2026-12-01 06:02、メイン Muse が直接確認）

- fingerprint 再計算: raw `8|zero_sortie|departure_failure` → `2a53671cf459ccc5`（issue 値と一致）。#6006（22-6）では signals に `order_start_without_launch` が無く primary は `monthly_scan` だったが、今回は同 signal があり `departure_failure` が優先される点が異なり、式の照合も一致した。
- incident_id 再計算: raw `g1373-b4c4126f|1373|8|22-7` → `cba32385afcea71777e4`（issue 値と一致）。
- decisions.before 30 件を確認：窓内の決定行と全件一致（先頭 1796067261.5453737、末尾 1796067450.4752338）。窓内の decision 行 467 件 = decisions.total とも一致。
- 結論 **(d) 判定不能** を維持する。検知自体は正確（確認済み出撃 0）で、発射意図の order_start 2 件の経緯（アポロン move は切り札不可読で安全取消、カペリーニ retake は承認予定・y_jump 直前で防衛戦闘に割り込まれ月末まで未決着）も決定行と一致する。一方、カペリーニ出撃が戦闘後に再開されなかった理由、いちじょうだにへのプローブ・jump 失敗の正当性、カード一覧不可読が保守動作か読取欠陥かは、決定行だけでは確定できない。推測は結論の根拠から分離されている。
