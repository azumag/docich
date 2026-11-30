# VERIFY-6020 — issue #6020 「[半熟英雄] 野営放置: ch8 カペリーニ (3ヶ月)」read-only 検証

対象レコード: `audit-6020.jsonl`（hanjuku_month_audit.jsonl の写し 1 行）
決定行写し: `decisions-6020.jsonl`（同ラン g1373-b4c4126f、2550 行）
コード: `src/docich/hanjuku/month_audit.py`

## 結論

**(a) 実欠陥** — 「野営放置」の検知は事実として正しい（誤検知ではない）。カペリーニは tick 201783 で初めて野営（tent）が確認され、少なくとも tick 202798 まで継続して `location=camp`・HP 63/63・卵なし・破損なし・状態「キャンプしています」で観測されている。一方でボットは各月の月末処理で一貫して帰還（recall）タスクを立てており、設計どおりの待機（b）ではない。帰還が完了しなかった直接の観測事実は、帰還途中での戦闘による中断（`camp_recall_interrupted` ×2、`move_mode_lost`）、月末またぎでの延期（`recall_deferred_month_end`）、再試行上限管理（`post_month_recall_requeued` attempt 1/limit 2）であり、検知時点では直前に `camp_recall_dispatched`（accepted_awaiting_arrival、到達未確認）が出ている。約3ゲーム月にわたり帰還が完了しなかった点は実際の運用上の欠陥として扱うのが妥当。

残る不確実性（結論の根拠にはしない）: 帰還 dispatch（tick 202868/202869）後の到達・野営解除は証拠窓（〜tick 203044）の外であり未確認。`months=3` の数え方に `first_month` ラベル（22-11）と `first_tick`（201783、おそらく 22-10 内）のずれがあるが、`months` は `_camp_age_months`／`camp_watch` の月境界カウントに基づき、初回野営確認から数えて3に達する計算と整合する（後述）。

## 1. fingerprint / incident_id / kind の式と入力値の照合

### camp_abandoned の生成経路

- `_track_camp_abandon`（month_audit.py:3549-3626）: `after.policy.general_statuses.statuses` から `location=='camp'`・`location_observed!=False`・`hp>0` の将軍を抽出（`_camp_generals`, 2317-2331）。`camp_watch` で月ごとの継続を数え、`entry['months'] >= CAMP_ABANDON_MONTHS (=3, line 105)` で `_build_camp_abandon_incident` を1回だけ発行（`reported` フラグで重複抑止）。
- `_build_camp_abandon_incident`（2363-2452）: `kind='camp_abandoned'`、`event='camp_abandoned'`、`confidence='high'`・`confidence_reasons=[]` 固定、`signature='camp_abandoned'`。
- `incident_id`（2445-2447）: `sha256(f"{runtime_id}|{generation}|camp_abandoned|{general}|{first_tick}")[:20]`。
  - 入力値: `g1373-b4c4126f | 1373 | camp_abandoned | カペリーニ | 201783`（evidence.identity・camp_stay と一致）→ 期待値 `a3f809b96c2b53e3a094`。レコードの `incident_id` と一致。
- `fingerprint`（2449-2450 → `_fingerprint` 4211-4213）: `sha256(f"{chapter}|{kind}|{'+' .join(signals)}")[:16]`、signals 引数は `['camp_abandoned']` のみ。
  - 入力値: `8 | camp_abandoned | camp_abandoned` → 期待値 `00584e00f6e80938`。レコードの `fingerprint` と一致。
- `_primary_signal`/`PRIMARY_SIGNALS`（334-, 4199-4203）: `('camp_abandoned', ('camp_abandoned',))` が PRIMARY_SIGNALS に存在し、signals 先頭が `camp_abandoned` のため primary=camp_abandoned。レコードの `signals` = `["camp_abandoned","camp_abandon_3months","order_start_without_launch"]`、`signature`/`kind` と整合。
- `_decision_counts`（4040-4051）: `decision` 名の Counter + `order_start` の派生キー（`order_start_roster_probe`/`order_start_departure`）。`_signals`（4083-4145）で `order_start_without_launch` が付く条件（order_starts あり・departures なし）と一致: sorties.order_start=1, departures=0。
- `_close_month` の kind 判定（5406-5422）: camp_abandoned は `_close_month` ではなく `_track_camp_abandon` 経路であり、月締め kind（zero_sortie 等）とは独立。month_summary は `state['observed']` の `_month_summary(observed, now)`（4176-4196）で、閉じた月ではなく「現在観測中の月」の要約が入る。
- month key（`_month_key` 4216-4229 / `_month_key_marker` 4232-4240）: `(fingerprint, month, first_tick)` = `00584e00f6e80938/22-12/203029`。issue 記載の key と一致（month_summary.month=22-12, first_tick=203029）。

### ハッシュ再計算について

`sha256sum`・`python3`・`jq`・`perl` 等の計算コマンドは本環境で承認拒否されたため、**sha256 の再計算は未実施**。上記は式と入力値の照合のみ。再計算は検品ゲートに残す:

- `printf '8|camp_abandoned|camp_abandoned' | sha256sum` → 先頭16hex が `00584e00f6e80938` であること
- `printf 'g1373-b4c4126f|1373|camp_abandoned|カペリーニ|201783' | sha256sum` → 先頭20hex が `a3f809b96c2b53e3a094` であること

## 2. decisions.before 30 件の全件突合

`_build_camp_abandon_incident` は `_read_decisions(runtime, now-120, now, identity)`（2366-2367）で **直近120秒** `[1796073813.011671, 1796073933.011671]` の `event=='decision'` 行を取得し、`decisions.before = rows[-30:]`（`_decision_rows`, 4054-4068）。月窓ではなく120秒窓である点は §4 参照。

写し `decisions-6020.jsonl` から同窓の decision 行を全件抽出し、before 30 件と at / decision / chart_step / screen_kind / general / reason（先頭一致）を全件突合した。**30/30 件一致**。内訳:

- 窓の先頭側30行（before に含まれない側、at 1796073813.19〜1796073866.23）: battle_result, castle_jump_open(×2のうち1件は窓外), card_census_wait×3, castle_jump_confirm×2, general_list_scanned, situation_held×11, egg_uses_seen, card_list_unreadable_depart, house_deferred_sortie×2, unreadable_card_loop_blocked, sortie_kit_empty_cancel, order_failed, world_map_open, world_map_unknown_hold, world_anchor_from_yview, world_map_units, order_start, castle_jump_open — 計30行。at=1796073801.11 の2行（battle_result/castle_jump_open）は since 未満で正しく除外。
- before 30件（at 1796073867.91〜1796073932.69）: sortie_input×10, ledger_drift×3, card_scroll×2, card_pick×3, situation_held×1, sortie_confirm×1, y_jump_open, y_jump_unknown_hold, concert_picker_b_instruction, prompt, month_seen, recruit_roster_unknown, month_extras_plan, month_plan, bargain_plan, army_count_check — `decisions.counts` の集計と整合（total=60、生 decision 名の合計=60、派生キー order_start_departure=1/order_start_roster_probe=0 を含めても rows=60 と矛盾なし）。
- 最終行 army_count_check(at=1796073932.695491, step=203029) は窓内最後の decision 行であり、次の decision 行 soldiers_seen(at=1796073942.91) は until 超過で除外 — `after: null`・before が末尾30件であることと一致。
- 全行 `runtime_id=g1373-b4c4126f`・`generation=1373`・`lease_id=656ca5f7-…` で identity フィルタ通過を確認。

## 3. カペリーニ野営の時系列（decisions-6020.jsonl の直接観測）

写し範囲は step 201347〜203044（at 1796070339〜1796073992）。関連行のみ抜粋（時系列）:

- step 201783 (at=1796071289.26): `camp_status_recall_pending` general=カペリーニ。reason「本人ステータスの在営を確認。位置を推定せず実名簿の本人SELECTから現在tentを探す」、resulting_event=`camp_observed_position_unconfirmed`。これが `camp_status_seen` の first_tick=201783 に対応（この時点の月表示は周辺行から 22-10 系）。
- step 201839: `post_month_status_complete` の tasks に `{"kind":"recall","name":"カペリーニ"}`（他に locate キャンディー/バター）。
- step 201873: `camp_recall_cursor`（choice=いどう, move=here）。
- step 202019-202020: `camp_recall_interrupted`（camp [136,120], goal=あるまうーん, stage=dest。「戦闘が目的地操舵中のいどうモードを切った」→`move_mode_lost`）。`post_month_recall_requeued` general=カペリーニ `attempt:1, limit:2, battle_interrupt:false`、`post_month_task_result` task=recall → `recall_interrupted_requeued`。
- step 202128: `post_month_task_result` task=recall → `recall_deferred_month_end`（月末またぎ延期）。
- step 202490 以降: 月表示が 22-11。
- step 202504: `camp_recall_cursor`。
- step 202735: `camp_recall_interrupted` 再度（camp [72,120], goal=あるまうーん, stage=dest, `move_mode_lost`）。
- step 202826: `post_month_status_complete` tasks=`{"kind":"recall","name":"カペリーニ"}` のみ。
- step 202860: `camp_recall_cursor`。
- step 202868 (= flow.recall_verification.requested_tick): `camp_recall_requested` camp [136,120], castle=いちじょうだに, escape_move=false, target_cell [143,109] → `planned_not_yet_sent`。
- step 202869: `camp_recall_input_sent`（sent_not_yet_accepted）+ `camp_recall_dispatched`（accepted_awaiting_arrival, general=null。「帰還ピッカーが閉じて受理されたため、到達は名簿の実読みで確認する」）。
- step 202870: `post_month_task_result` task=recall → `recall_finished_or_deferred`。
- step 203029 (at=1796073932.695): 月 22-12 の月メニュー決定群（month_seen 等）。同観測で `_track_camp_abandon` が months>=3 を検出し incident 作成（created_at=1796073933.011671）。
- `camp_stay.last_tick=202798` < dispatch 202868/202869: 最後の野営観測は帰還 dispatch より前。`flow.recall_verification.status='dispatched'` で到達未確認のまま。

### 判定の根拠

- 検知の正しさ: `_camp_generals` の条件（location=camp, observed, hp>0）を満たす行が `camp_stay` に記録され、`months=3 >= CAMP_ABANDON_MONTHS=3` で発行。トラッカーの計数・重複抑止・fingerprint/incident_id 生成はコードと一致。**誤検知 (c) ではない**。
- 設計どおりの待機 (b) ではない: 月末処理が camp 所属将軍へ recall タスクを立てる設計（`post_month_status_complete` → tasks recall）が観測され、実際に cursor 合わせ・送信・dispatch まで試行されている。「放置」はボットの意図ではなく結果。
- 実欠陥 (a): 帰還試行が戦闘中断×2・月末延期を経て3ゲーム月目まで完了せず、検知時点でも到達未確認。ボットが解決しようとして失敗し続けた期間が実在する。
- 判定不能 (d) にはしない: 少なくとも「約3ヶ月野営が継続し、帰還が完了しなかった」事実と「帰還機構が繰り返し中断・延期された」事実は直接観測できており、検知の正しさと欠陥性の判断に十分。

## 4. 月窓 1観測・0.0秒 と decisions.total=60 の関係

- `month_summary` は `_build_camp_abandon_incident` 内で `_month_summary(state['observed'], now)`（2381-2387）を使う。`observed` は「現在進行中の月」の累積であり、22-12 の初観測（step 203029, at=1796073932.695）と同じ observe 呼び出しで incident が作られたため `first_at == last_at == created_at`、`observations=1`、`duration_s=0.0` となる。**月窓は「閉じた月」ではなく「たった今始まった月」のものであり、camp_abandoned の判定材料ではない**。
- `decisions.total=60`・`before 30件` は `_read_decisions(now-120, now)` の **120秒遡及窓**（2366-2367）による。月窓とは無関係であり、`_close_month`（5373-5375）の `since/until=observed.first_at/last_at` とは別経路。したがって「月窓1観測なのに決定60件」は仕様どおりで矛盾ではない。
- 補足: このため incident の `month`/`month_summary`（22-12, tick 203029）は「発行時点の現在月」を示し、野営継続の実期間（初回 tick 201783〜最終観測 202798）とは別物。issue の `key=00584e00f6e80938/22-12/203029` もこの現在月を指す。

## 実施した検証（コマンド/手段）

- `month_audit.py` の camp 系 builder・`_close_month`・`_read_decisions`・`_decision_counts`・`_signals`・`_primary_signal`・`_incident_id`・`_fingerprint`・`_month_key` を精読。
- `audit-6020.jsonl` をバイト分割（head/tail -c）で全フィールド確認（camp_stay, decisions.counts/total/before, evidence.identity, fingerprint, incident_id, signals, signature, sorties, stats, world, plan, flow.recall_verification, month_summary）。
- `decisions-6020.jsonl` を `at=1796073[89]` + `event=decision` で抽出し、窓内60行を特定。before 30件と全件突合（30/30 一致）。窓外行（at<1796073813.01, at>1796073933.01）の除外も確認。
- カペリーニ関連の決定行を `カペリーニ|recall` で抽出し時系列化（§3）。
- ハッシュ再計算はコマンド承認拒否のため未実施（§1 に再計算式を記載、検品ゲートへ）。

## 残件 / 検品ゲートへの申し送り

- sha256 再計算（fingerprint `8|camp_abandoned|camp_abandoned` → `00584e00f6e80938`、incident_id `g1373-b4c4126f|1373|camp_abandoned|カペリーニ|201783` → `a3f809b96c2b53e3a094`）の実施。
- `first_month=22-11` と `first_tick=201783`（周辺行の月表示から 22-10 内と思われる）のラベルずれは `_track_camp_abandon` の watch エントリ生成タイミング由来の可能性。months=3 の計数自体は `_camp_age_months`/`camp_watch` の仕様内。表示上の齟齬として follow-up 検討余地あり（本検証の結論には影響しない）。
- 帰還 dispatch 後の到達確認は証拠窓外。次回観測で `general_statuses` のカペリーニ location が camp でなくなったかを確認すると (a) の確定度が上がる。
