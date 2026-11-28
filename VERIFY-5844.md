# VERIFY-5844

対象: azumag/docich#5844「[半熟英雄] ボスフェーズで月内ボス出撃ゼロ: ch5 だいまおう」

## 結論

**(b) 設計どおり**

月内にボス出撃が成立しなかった事実自体は issue の記録どおりだが、現行 main のコード上は、守備を残す owner ルール・未確定出撃の fail-closed 検証・切り札未読時の明示的な続行ルール・Yジャンプ未読画面の盲目入力禁止・月初イベント/月境界による中断を推測で出撃扱いしない、という意図された安全側の連鎖で説明できる。#5812 のような dispatch 前段の優先順位欠陥や、#5834 のような unreadable-card block の恒久ロックとは異なり、現行コードに直すべき単一の実欠陥は確認できなかった。

## fingerprint / occurrence の再計算

`python3` の実行はこの環境で2回とも承認却下されたため、本検証ではハッシュ値そのものをローカル再計算していない。検品ゲートで再計算するため、現行 main の式と入力値を残す。

- `src/docich/hanjuku/month_audit.py` の `_incident_id` は
  `raw = f"{identity.get('runtime_id')}|{identity.get('generation')}|{chapter}|{month}"` を UTF-8 で SHA-256 し、先頭20 hex を使う。
  - 入力: `g1373-b4c4126f|1373|5|12-2`
  - issue の occurrence / incident_id: `bee57a3edbff2f58716d`
- 同ファイルの `_fingerprint` は
  `raw = f"{chapter}|{kind}|{'+'.join(signals)}"` を UTF-8 で SHA-256 し、先頭16 hex を使う。
  - `_build_incident` では boss 月次 zero 系で signals の先頭を `boss_month_zero_sortie` に揃え、primary signal も `boss_month_zero_sortie` になる。
  - 入力: `5|boss_month_zero_sortie|boss_month_zero_sortie`
  - issue の fingerprint: `232eb03db6ba3f86`
- issue 登録コメントには Hermes 登録時予備計算で両方一致した旨と同じ raw 値が記録されているが、こちらでは実行未了のため独立確認ではない。

## 現行 main で確認した経路

### 1. ボスフェーズの大半は「出撃しない」判断であって、 planner の沈黙ではない

issue の ch5 12-2 は、boss phase が月内 359.0 秒・215 観測あり、`phase_sufficient=true` なので、監視時間不足による低証拠ではない。ただし同じ証拠には `boss_candidate_gap` 4件、`boss_no_start_replan` 3件、`boss_order_no_start` 3件がある。

現行 main では:

- `strategy/orders.py` の `order_start_blocker` は、pending/retry であること、目標が未奪取であること、ready、出撃元所有、source list が開けること、最終城保持、奪還予約、出撃元に守備が残ること、将軍が行軍中でないこと、を順に要求する。
- `strategy/replan.py` は「ボスへ送っても守備を残せる城が測定上ない」場合を `no_sendable_source` として `boss_candidate_gap` に分類し、「移動・集約・月次回復を待ち出撃は強行しない」と記録する。コメントにも owner 2026-11-06 の「no castle is ever emptied」が残っている。
- したがって、ボスフェーズ開始から最終盤までの待ちは、城を空にしてでもボスへ出すことを禁じた設計の範囲内である。16:09:55 にヘパイストスの中継城到着を確認し、カルーンにヘパイストス/チコリが居る状態になってから、初めて現実的なボス波を組めた、という issue の世界状態と整合する。

### 2. 直前の未確定ボス step は fail-closed で処理されている

issue の最後の証拠列では、先に `I:231787:21beac99` の出撃検証があり、`sortie_verification_held`（「一覧で在城・不在を確定できないため出撃未確定を維持して別の指示へ進む」）になっている。

現行 main では、`flows/deploy.py` の `_verify_sortie_source` は将軍名や出撃記録が欠損している、または一覧で在城/不在を確定できない場合に `sortie_verification_held` を記録し、在城・不在を推定しない。また `flows/map.py` は全城マップにユニットが見えず行軍記録も無いままの出撃を bounded に pending へ戻す。これは未確認を「出撃した」とも「いない」とも決めつけない設計であり、本件の `order_launched_unconfirmed` / `sortie_unverified_rearmed` と一致する。

### 3. 最後のボス注文は start から target Yジャンプまで到達している

`A:a4980e1c:M43fb8c` の経路は issue 本文どおり:

1. 16:10:20 `order_start`（チコリ→ボス、カルーン発）。
2. 16:10:22 `house_deferred_sortie`。現行 main では `order_start` で `arm_sortie_launch_priority` が立ち、house scan などの housekeeping は `active_sortie_launch_priority` が生きている間 deferred になる。これは #5812 で問題になった「floor yield 後に housekeeping が map frame を取る」状態ではないことを示す。
3. 16:10:28 `hero_priority_selected`（ヘパイストス）。ボス出撃では主人公を避け、実在する待機将軍を選ぶ経路。
4. 16:10:33 `card_list_unreadable_depart`。現行 main の `flows/deploy.py` には owner 2026-11-10 の明示的な fallback があり、切り札一覧を読めない場合は出撃をキャンセルせず、いったん計画切り札無しで confirmation へ進む。これは #5834 の恒久 block ではない。
5. 16:10:36 `sortie_confirm`。confirmation では読み取った携行札と計画を照合し、actor/source/cards の departure binding を作ってから A を送る設計。
6. 16:10:39 `y_jump_open`、16:10:40 と 16:10:50 `y_jump_unknown_hold` ×2。現行 main の `orchestrator.py` では、Yジャンプ中の unknown 画面で generic A を押すと現在地を出撃先に決定してしまうため、`Y_JUMP_UNKNOWN_HOLD_MAX=6` までは入力を保留し、上限後は jump を中断する。本件は2回だけで上限未到達。
7. 16:10:57 ゴニンジャーの月イチ yes/no prompt。`flows/prompts.py` は所持金300G以上なら owner ルールで「うむッ!」を選ぶ。16:11:14 頃に月が閉じ、target picker / Yジャンプを完了する時間が残らなかった。

ここで `sortie_departure_requested` 0、`order_launched` 0、`launch_events` 0 なのは、target picker 上で目的地を決める A を送っていないためである。現行 main の `flows/map.py` は、目的地決定前に picker を離れた場合を「出撃の成否と行先を未確定」として扱い、推測で出撃済みにしない。これは fail-closed の意図された動作である。

### 4. 月次処理・戦闘・#5843 との切り分け

- 最終ボス注文が始まった後は `house_deferred_sortie` が出ており、house scan が発射確認前の画面を奪っていない。#5812 の欠陥パターンではない。
- 最終注文の `order_start` から月境界までの証拠列に battle は挟まっていない。`battle_grind` signal は月全体の副次情報であって、この最終 order を直接止めた原因ではない。
- #5843 の camp recall は 16:08 頃に `camp_recall_unconfirmed` となっており、最終 boss order の 16:10:20 より前である。未解決の recall 状態は背景の時間圧力になりうるが、16:10:39 以降の Yジャンプを直接奪った証拠はない。直接の終端は、Goninja の月初 yes/no と月境界である。
- 月次処理が広い意味で時間を使ったことは counts どおりだが、最終的な発射失敗は「月次 scan が map を占有し続けた」型ではなく、「startability が整ったのが月終盤で、target 選択中にゲームの月初イベント/月境界を迎えた」型である。

## 翌5分で再開したことの意味

issue の after 窓は `order_launched` 1件、`sortie_departure_requested` 1件、`y_jump_confirm` 1件、初出撃まで126.2秒、回復 yes である。これは当月内の zero を消すものではないが、少なくとも target/Yジャンプ/発射機構が恒久に壊れていたわけではないことを示す。#5812 のような統合優先順位バグや #5834 のような自己ロックなら、月またぎ後も同じ候補が塞がれる可能性が高いが、本件では次月に実際に発射へ到達している。

126.2秒かかった理由までは残存証拠だけでは完全には分からないが、翌月の post-month 状態確認と dispatch floor を経て発射している counts と矛盾しない。再開自体が本件の分類を「実欠陥」に変えるものではなく、むしろ一時的な月境界中断であったことを補強する。

## #5812 / #5818 / #5834 との異同

- #5812: **(a) 実欠陥**。`order_start` 0 で、month scan が明け渡した map frame を housekeeping が先に取っていた。PR #5836 で修正済み。本件は `order_start` 後に `house_deferred_sortie` が出ており、launch-priority latch が機能しているため同型ではない。
- #5818: **(b) 設計どおり**。将軍一覧の strict 確認に通らず bounded cancellation/pending 戻しになった型。本件はその先まで進み、card fallback・confirmation・target Yジャンプへ到達したが、月初イベント/月境界で中断された。停止位置は違うが、どちらも推測で発射しない fail-closed 設計である。
- #5834: **(a) 実欠陥だが現行修正済み**。unreadable-card block が月をまたいで出撃元を塞いだ。本件の `card_list_unreadable_depart` は owner 承認済みの有限 fallback で、confirmation まで進んでおり同型ではない。

## 未決・制限

- `order_start` の月内総数は5だが、issue の evidence には末尾30行だけしか残らず、本番 decision log はローテーション済みである。最初の3件の詳細は再構成できない。ただしこれは月全体の総数であり、ボスフェーズ限定の回数ではない。結論はボスフェーズに記録された `boss_candidate_gap` / `boss_order_no_start` と、最終ボス step の完全な連鎖から出している。
- python3 実行が承認却下されたため、fingerprint / occurrence は式と入力値の確認までで、ローカル再計算は未実施。検品ゲートでの再計算が必要。
- 監査が boss phase の wall-clock 長だけでなく「startable candidate が存在した時間」をどこまで分離すべきかは改善余地として残るが、現行コードでは `boss_candidate_gap` / `boss_order_no_start` が evidence に残る設計であり、本件を実欠陥と断定する材料にはならなかった。
