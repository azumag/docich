# VERIFY-5858 — [半熟英雄] 月内出撃ゼロ: ch6 出撃開始後に発射されない

## 対象と検証範囲

| 項目 | 値 |
|---|---|
| Issue | azumag/docich#5858 |
| 判定 | `zero_sortie` (confidence `high`) / signature `departure_failure` |
| fingerprint | `986141b2fd81018d` |
| occurrence / incident_id | `9e24480179e77a728cfc` |
| month key | `986141b2fd81018d/12-10/93229` |
| run | `g1373-b4c4126f` / generation `1373` / `hanjuku-chart-v1616-fort-deferral-requeue` |
| 章 / 月 | ch6 / 12-10（観測 683回 / 1054.2秒 / max gap 4.5秒） |
| 出撃 | 確定 0 / 発射 0 / `order_start` 3 / `order_launched` 0 |

検証は read-only。公開 GitHub ページの issue 本文・関連 Issue/PR と、worktree の現行 main 相当 HEAD `b29177f11`（`origin/main` と一致）のコードだけを使った。本番 decision log はローテーション済みのため参照していない。`gh` コマンド、git の書き込み操作、コード修正、PR 化は行っていない。

`python3` の実行は承認却下されたため、今回の独立したハッシュ再計算は未実施である。計算式と入力値を下記へ明示する。

## 結論: **(b) 設計どおり**

`zero_sortie` の検出自体は事実と一致する（発射 0）。ただし、直接の非発射経路は、owner 承認済みの「切り札一覧が読めない場合はいったん出撃確認へ進む fallback」に続く、資源保護の empty-kit guard による bounded cancellation であり、現行設計どおりの fail-closed 動作である。#5812 型の「月次床の譲渡後も housekeeping が dispatch を奪う」実欠陥、#5818 型の strict 将軍一覧失敗、v1611 以前の unreadable-card block 自己ロックのいずれでもない。

月次処理と戦闘は時間を消費した副次要因として残るが、issue の証拠だけでは、これらが `order_start` 済みの 3 件を物理的に発射不可へ追い込んだ主経路とは読めない。少なくとも 2 件分の終端は empty-kit guard で説明でき、残り 1 件分も `sortie_hold_abandoned` による bounded な pending 戻しで説明可能である。

## ハッシュ計算式と入力値

現行 main の `src/docich/hanjuku/month_audit.py` で確認した zero_sortie 系の計算式:

1. `_incident_id(identity, chapter, month)` は
   `sha256(f"{runtime_id}|{generation}|{chapter}|{month}".encode('utf-8')).hexdigest()[:20]`。
   - 入力: `g1373-b4c4126f|1373|6|12-10`
   - 期待値: `9e24480179e77a728cfc`
2. `_fingerprint(chapter, kind, signals)` は
   `sha256(f"{chapter}|{kind}|{'+'.join(signals)}".encode('utf-8')).hexdigest()[:16]`。
   `_build_incident` は primary signal だけを 1 要素リストで渡す。
   - 本件の signals は `order_start_without_launch` / `monthly_scan_hold` / `battle_grind`
   - `PRIMARY_SIGNALS` の順序では `departure_failure` が先に選ばれる
   - 入力: `6|zero_sortie|departure_failure`
   - 期待値: `986141b2fd81018d`

今回は `python3` 実行が却下されたため、上記の SHA-256 を新たに計算していない。なおリポジトリ内の `VERIFY-5527.md` には、同一 fingerprint 入力 `6|zero_sortie|departure_failure` の過去の再計算結果 `986141b2fd81018d` が記録されている。これは本件 fingerprint と整合する参考証拠だが、今回の独立再計算ではない。occurrence 側は検品ゲートでの再計算が必要である。

## 経路の照合

### 1. `order_start` は発射ではない

`flows/map.py` では、出撃元へ向かう dispatch を開始した時点で `arm_sortie_launch_priority` を立て、`order_start` を記録する。発射系の記録は別であり、`order_launched` / `sortie_departure_requested` / `sortie_launch_confirmed` 等は本件ではすべて 0 である。したがって `order_start` 3 は「3 回 dispatch を開始した」ことだけを意味し、発射直前まで到達したことを示さない。

### 2. 2件分の終端は #5856 と同型の fallback + empty-kit guard

現行コードの順序:

1. `flows/deploy.py` は通常出撃で card_select の構造読みが `NORMAL_CARD_UNREADABLE_LIMIT` 回失敗すると、`card_list_unreadable_depart` を記録し、計画札なしで確認画面へ進む owner 承認済み fallback を取る。
2. sortie_confirm で携行札が読め、計画 `want` が非空なのに `carried == []` なら、`_empty_kit_blocks_departure` が発火する。
3. unreadable fallback 経由なら `unreadable_card_block.mark` と card census 予約を行い、`unreadable_card_loop_blocked` を記録する。
4. 続けて `sortie_kit_empty_cancel` を記録し、`_finish_order(..., 'failed', deviation_reason='carried_kit_empty')` へ進む。`_finish_order` が `order_failed` を記録する。

issue の counts は `card_list_unreadable_depart` 3 / `unreadable_card_loop_blocked` 2 / `sortie_kit_empty_cancel` 2 / `order_failed` 2 であり、この対応と一致する。同じ run の前月 issue #5856 でも、`card_list_unreadable_depart` → `unreadable_card_loop_blocked` → `sortie_kit_empty_cancel` → `order_failed(carried_kit_empty)` が検証済みで、(b) 設計どおりと結論付けられている。本件の主要な失敗終端は同型である。

この guard は #5353 系の「切り札在庫を残して空携行で発射する」実欠陥を防ぐための資源保護である。空のまま発射しないことで月内出撃 0 にはなりうるが、現行 owner 方針では発射して資源を失う側を欠陥として防ぐ。

### 3. 残り 1 件分の行き先

本文の決定表は末尾 30 件だけなので、3 件の `order_start` と step を 1 対 1 で確定的には結べない。それでも、counts には `sortie_hold_abandoned` 1 があり、これは分類できない出撃画面が保留上限を超えたときの bounded cancellation である。`_hold_guarded_sortie` は interim 以外の step を `failed` ではなく `pending` へ戻し、`order_failed` を記録しない。

月末の plan では `A:cd6fa651:Maed199` だけが `pending` で、他 4 件は `failed` である。したがって、3 件目の非発射は `sortie_hold_abandoned` による pending 戻しで説明可能である。ただし、同じ step が abandoned 後に再 start した可能性も排除できず、「3 件目がどの step か」は issue 本文だけでは未確定である。この点は未決事項として残す。

### 4. 月次処理のマップ占有は副次要因であり、#5812 型ではない

`monthly_scan_hold` は、月次処理の証拠が counts または flow に存在するだけで付くシグナルであり、因果関係の証明ではない。本件では `post_month_status_close_probe` などがあり、`post_month_status_complete` 1 / `post_month_sequence_finished` 1 も記録されている。つまり月次処理は bounded に完了している。

#5812 の実欠陥は `order_start` 0 の月で、`post_month_sortie_floor` がマップを出撃へ譲った後も housekeeping が先に走る優先順位欠陥だった。本件は `order_start` 3 であり、counts に `post_month_sortie_floor` がない。さらに `house_deferred_sortie` 2 は、house scan が出撃を止めた記録ではなく、`active_sortie_launch_priority` を持つ出撃へ家来・状態スキャンを譲った記録である。現行 main でも、`post_month_sortie_floor` が譲った同一 map frame は orchestrator で boss_pursuit / house より先に `map_step` へ渡される。

したがって月次処理は時間を消費したが、本件で発射 0 を直接作った主経路とは確認できない。

### 5. 戦闘長引きも直接の発射阻害とは確認できない

`battle_count` は 29 で `_signals` の `battle_grind` 閾値（20 以上）を超える。本文末尾では防衛戦・生存判断・奥の手選択・復帰・`battle_result` が読める。しかし `launch_interrupted_by_battle`、`sortie_departure_requested`、`order_launched`、発射確認系はなく、出撃が発射直前まで進んで戦闘に潰された形跡はない。

戦闘は終盤の再試行時間を削った可能性がある。ただし、少なくとも 2 件分は empty-kit guard が独立に発射を止めているため、zero_sortie の主因を「戦闘が長引いた」とは判定できない。

### 6. #5818 / PR #5835 v1610 との異同

#5818 は strict 将軍一覧の本人・カーソル確認失敗による `general_list_hold_exhausted` 型で、(b) 設計どおりとされ、機構改善は PR #5835 v1610 に入った。本件の counts には `general_list_hold_exhausted` がなく、主要経路は card_select の unreadable fallback と empty-kit guard である。したがって本件は v1610 の将軍一覧改善ではカバーされない別経路だが、その別経路自体は #5856 と同じく現行設計どおりの防衛動作である。

### 7. v1611 以降の unreadable-card block 寿命は効いている

v1607 当時の #5831/#5834 は、unreadable-card block が章末まで残って自己ロックする実欠陥だった。現行 main では block は月替わりまたは `BLOCK_TICKS=900` で失効し、テストでも月境界解除が固定されている。本件の counts に `unreadable_card_block_expired` 1 があるのは、その解除が実際に働いたことを示す。

したがって本件は v1611 前の「永久 block で出撃 0」型ではない。解除後に再度 card list を読めず、新しい試行窓で同じ empty-kit guard に到達した、という構図である。なお `card_census_start` 1 / `card_census_abort` 2 / `card_census_disabled` 1 で全所持読みが完走していないが、これは guard の発火理由そのものではなく、在庫台帳を使った再計画の回復証拠が得られなかったことだけを示す。

## なぜ (a)/(c)/(d) ではないか

- **(c) 誤検知ではない**: `confirmed` / `departures` / `launch_events` / `order_launched` はすべて 0 で、月内に発射がなかったことは監査どおり成立する。
- **(a) 実欠陥とは判定しない**: 主要な終端は owner 承認済み fallback と empty-kit guard の組み合わせで、#5856 と同型。月次処理・戦闘についても、#5812 型の dispatch 優先順位欠陥や発射直前の戦闘中断を示す証拠がない。v1610 対象外ではあるが、だからといって本件が実欠陥ということにはならない。
- **(d) 判定不能ではない**: 3 件の step 対応や unreadable panel の見た目の原因は不明だが、zero_sortie の発生と主要な非発射経路は counts と現行コードから設計どおりと判定できる程度に揃っている。

## 未決の点

1. 3 件の `order_start` の個別 step と時系列は、本文の決定表が末尾 30 件だけで、本番 decision log もローテーション済みのため一意に復元できない。特に `sortie_hold_abandoned` 1 が独立した 3 件目なのか、後に empty-kit cancel へ進んだ step の途中経過なのかは未確定。
2. 2 件の `unreadable_card_loop_blocked` が同一出撃元だったかは本文だけでは確定できない。現行コードでは block は出撃元単位だが、ch6 では複数出撃元があり得るため、複数出撃元の失敗で説明できる。同一出撃元だった場合でも、既に開始済みの試行や携行判定の変化を完全には排除できず、block 回避の実欠陥とは断定できない。
3. card_select が読めなかった画面原因（視覚的な隠蔽、OCR/構造読みの限界、戦闘や月次処理による遷移混入）は frames がないため不明。
4. 今回の独立ハッシュ再計算は `python3` 承認却下により未実施。式と入力値は上記のとおり。
