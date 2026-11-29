# VERIFY-5878 — [半熟英雄] ボスフェーズで月内ボス出撃ゼロ: ch6 ハードマン

- 対象: azumag/docich#5878 / fingerprint `0bd50ce03ecfdb13` / occurrence(incident_id) `9006da18f2d183464742` / key `0bd50ce03ecfdb13/15-4/119103`
- ラン: `g1373-b4c4126f` / generation 1373 / `hanjuku-chart-v1622-recall-dispatch-owner` / 月 ch6 `15-4`
- 検証範囲: read-only。実装・テスト実行・git/GitHub 操作・本番 SSH なし。証拠は issue 本文に転載された sealed record / decision rows と worktree 内の現行コード。`handoff.md` 正本は `DOCICH_HANDOFF_PATH` を確認する shell 実行が拒否されたため未読。

## 結論: **(d) 判定不能 — ただし「月内に新規発射が無かった」事実自体は成立し、長期行軍・既存ボス波・卵/HP/所在の適格性による設計どおりの説明と、dispatch starvation 型の実欠陥の双方を排除できない**

少なくとも次は確定できる。

1. **誤検知(c)ではない。** ボスフェーズ開始は `1795913130.3792784` で、月内ボスフェーズ coverage は 1345.3 秒 / 914 observations と月全体を覆う。月末直前開始型ではない。月内 rows を直接走査した departures / launch events / `order_start` / `order_launched` はすべて 0 で、監査値どおり「当月内の新規ボス出撃ゼロ」は事実として読める。
2. **しかし実欠陥(a)とも断定できない。** ch6 のボス行軍は長く、`march_arrival_limit` はボス目標で `MARCH_ARRIVAL_CAP`（`6 * SORTIE_BUSY_TICKS` = 2400 observations）まで許容される。当月は 914 observations / 1343.8 秒だけであり、1ヶ月より長いボス行軍が月境界をまたぐことは普通にあり得る。issue の world には月 close 時点でボス目的の `en_route` / `overdue` sorties が残っており、少なくとも既存波が行軍中または未到着扱いだったことは分かる。
3. **設計どおり(b)とも断定できない。** オーナー方針は「ボスは物量」「余剰はボスへ」だが、現行コードは measured eggless や HP 0、所在不明、城を空にする出撃を除外する。sealed JSON には残存留守居（例: アルマムーンのクミン/ブリオッシュ/デーメーテール/コリアンダー）が見える一方、各将軍の measured egg/HP/location-unknown 状態と、月内のどの時点で募集・回復・修復されたかが欠けている。したがって「合法な卵持ち余剰がいなかった」ことも、「いたのに出なかった」ことも証明できない。

したがって本件は、現時点の issue 証拠だけでは (a)/(b) を一意に決められない。**検出器が捉えた事実は真だが、その事実がゲーム進行上の異常かどうかは判定不能**と記録する。

## 1. fingerprint / occurrence の式照合

現行 main の `src/docich/hanjuku/month_audit.py` では、boss 月ゼロ件は `_build_incident` が `boss_month_zero_sortie` を signals 先頭へ pin し、generic helper で ID を作る。

- `_incident_id(runtime_id, generation, chapter, month)`: `sha256(f"{runtime_id}|{generation}|{chapter}|{month}")[:20]`
- `_fingerprint(chapter, kind, signals)`: `sha256(f"{chapter}|{kind}|{'+'.join(signals)}")[:16]`
- boss zero-sortie incident の kind / normalized signal はともに `boss_month_zero_sortie`

本件の理論入力:

| 項目 | raw input | issue 記載値 | 照合結果 |
|---|---|---|---|
| fingerprint | `6\|boss_month_zero_sortie\|boss_month_zero_sortie` | `0bd50ce03ecfdb13` | **一致を確認**。同一 raw input を検証した VERIFY-5529 に記録された full digest `0bd50ce03ecfdb1372abe8bd5a3cf3e4877092c5d5f1248a2b0fcf45a04c44de` の先頭16桁と一致する |
| occurrence(incident_id) | `g1373-b4c4126f\|1373\|6\|15-4` | `9006da18f2d183464742` | **独立再計算は未実施**。本環境では python/openssl/sha256sum 等の計算コマンドと外部 hash API 取得が拒否された。式と入力値は現行コードから一意に特定でき、issue 内の marker/record 間では同じ値が使われている |

なお現行 main には #5872/#5873/#5876 系の変更（`no_source` の優先順位、`monthly_scan_after_done`）が入っているが、`boss_month_zero_sortie` は `PRIMARY_SIGNALS` でも先に評価され、`_build_incident` でも先頭へ固定されるため、これらの変更は本件 fingerprint 入力を変えない。関連テスト `tests/test_hanjuku_month_audit_primary_no_source.py` / `tests/test_hanjuku_month_audit_post_month_cram.py` もこの解釈と整合する。

## 2. 監査上の事実

issue 本文の sealed record / counts から読める範囲では:

- boss phase start `1795913130.3792784`、sealed at `1795931375.7880127`。
- 月 `15-4` は 914 observations / 1343.8 秒 / max gap 3.5 秒。
- 月内 boss departures / launch events / `order_start` / `order_launched` はすべて 0。
- after-window は `complete=true`、130 decisions、`departures=0`、`launch_events=0`、`first_launch_seconds=null`、`recovered=false`。
- after-window counts には `month_done:1`、多数の `month_sub_step`、`post_month_status*`、`chikujou*`、`camp_recall_preempted:1`、`camp_recall_scene_covered:2`、`house_deferred_sortie:3`、`sortie_location_recheck_queued:1`、`sortie_move_overdue_settled:1` がある。
- signals は `boss_month_zero_sortie` / `monthly_scan_after_done` / `camp_recall_loop` / `battle_grind`。
- world にはボス wave として作られた複数の `A:bf8c3dee:*` steps があり、statuses は `launched` / `launched_unconfirmed` / `failed` / `pending` が混在する。少なくとも一部は月開始前に発射済みで、月内 rows だけを数える監査では新規 launch として現れない。

## 3. 設計・コード上の論点

### 3.1 長期行軍と overdue の扱い

- `os_layer/world.py` の `march_arrival_limit` は、ボス目標では `MARCH_ARRIVAL_CAP` を使う。`SORTIE_BUSY_TICKS=400`、`LONG_MARCH_TICKS=6*SORTIE_BUSY_TICKS` なので cap は 2400 observations。
- コメントには ch6 で 603 chart cells が 23–32 分、740 cells が 34 分掛かった測定がある。当月 1343.8 秒（約22分）は、この長期ボス行軍より短い。
- `_relaunch_overdue_boss` は到着上限未満の sortie を skip し、relaunch budget 消化後は `BOSS_STALE_COOLDOWN` まで待つ設計がある。したがって、月内に新規 launch が無くても、既存波が許容行軍時間内なら即時再送しないのは設計と矛盾しない。

### 3.2 「余剰は全てボスへ」と合法源の違い

- `_boss_wave_pick` は source castle に少なくとも2人の free general が必要とし、主人公・所在不明・busy を除く。
- measured eggless は「an eggless wave is a pure loss」として明示的に除外する。HP 0 も最悪順位に落ちる。
- 一方、静的 `GENERAL_EGGS` ではクミンとブリオッシュは卵持ち、デーメーテールとコリアンダーは卵なしだが、実際の選択には measured row が優先される。issue には measured egg/HP/所在不明の個別状態が無い。
- そのため、アルマムーンに4人見えるだけでは合法なボス出撃源が残っていたとは言えない。逆に、クミン/ブリオッシュのどちらかが measured egg あり・HP>0・所在既知だったなら送られるべきだった可能性も残る。

### 3.3 monthly/recall/camp 要因

- `monthly_scan_after_done` は #5876 系の意味どおり「月次処理が当月内に完了した後の活動」であり、`monthly_scan_hold` のような当月占有とは別扱いになる。これ単体を欠陥原因とは言えない。
- ただし after-window では post-month/status/chikujou/recall/general-jump 系が多く、`house_deferred_sortie` もある。`house_deferred_sortie` は `sortie_launch_pending` latch が有効な間、家来/状態探索を発射確認へ譲る記録で、latch は `order_start` で arm される。月内 `order_start=0` なので、after-window で見えた latch は月前からの既存 launch/probe に由来する可能性が高い。
- `camp_recall_loop` / `general_jump_failed` / `no_input_fallback` は、期限超過ボス行軍や野営回収の障害を示唆するが、issue 転載分だけでは、それがボス出撃ゼロの直接原因か、長期行軍中の正常な回収待ちかを分けられない。

## 4. 既存類似判断との関係

- #5529（同じ ch6 ハードマン fingerprint）は boss phase が月末直前に始まり、after-window に実際の boss-targeted `order_launched` があったため (b)。本件は boss phase が月全体を覆い、after-window recovery も無いので、この先例だけでは (b) にできない。
- #5844（ch5 だいまおう）は `order_start 5` で `boss_candidate_gap` / `boss_no_start_replan` / `boss_order_no_start` の明示証拠があり (b)。本件は `order_start 0` で同じ診断列が無く、構造が違う。
- #5681（ch8 ノブナーガ）は full-month boss phase で monthly/battle 処理が占有し after-window recovery も無いとして (a)。本件も recovery が無い点は似るが、ch6 の長期行軍 cap に対して当月が短く、複数の既存ボス波が残る点が異なる。さらに合法源（egg/HP/location）証拠が無いため、そのまま (a) へ寄せるのは根拠不足である。

## 5. 判定不能にする具体的な欠損証拠

(a)/(b) を分けるには少なくとも次が必要である。

1. 月内各時点の `general_statuses.statuses`（特にクミン・ブリオッシュ・デーメーテール・コリアンダー）: measured egg、current HP、max HP、所在地。
2. `general_location_unknown`、`_en_route` busy set、各 boss sortie の purpose/target/status/age の月内遷移。
3. `A:bf8c3dee:*` のうち、月開始時点で launched/overdue/en_route だった step と、relaunch counter（`boss_relaunch`）の値。
4. `house_deferred_sortie` の observed metric にある step と、それが boss order かどうか、latch がいつ arm されたか。
5. egg recovery / repair 完了時刻と、その後に `_boss_wave_pick` が concrete candidate を生成したか（`boss_candidate_gap` が出なかった理由）。

これらは本番 decision log か sealed memory の追加転載が必要で、現行 issue 本文だけでは読めない。

## 6. 検証メモ

- 実施: issue 本文証拠の読解、現行 main の `month_audit.py` / `strategy/replan.py` / `strategy/orders.py` / `os_layer/world.py` / `flows/house.py` / 関連テストの静的照合、fingerprint の既存検証済み digest との照合。
- 未実施: occurrence の独立 sha256 再計算（計算コマンド/外部 hash API が拒否）、pytest（本環境に無く、かつ実行拒否）、本番 decision log 直接参照、git/GitHub 操作。
- 本ファイルは検品ゲートが扱う worktree 内の記録専用。コード変更なし。

## Slack 完了報告ドラフト

```
<@U0CCCH69XMW> #5878 検証完了: 結論は (d) 判定不能です。月内 `order_start` / launch / departure が全て 0 で、boss phase coverage も月全体なので誤検知ではありません。一方、ch6 boss 行軍は最大2400 observations（実測23–40分級）で月自体は914 observations/約22分にすぎず、既存 boss wave が月をまたいでいた可能性があります。残存将軍の measured egg/HP/所在が issue 証拠に無く、「合法な卵持ち余剰なし」か「いたのに出なかった」かを分けられません。fingerprint は raw input `6|boss_month_zero_sortie|boss_month_zero_sortie` に対応する既知 full digest の先頭16桁と一致。occurrence も式/入力は `g1373-b4c4126f|1373|6|15-4` と特定できましたが、この環境では sha256 実行と外部 hash API が拒否され独立再計算は未実施です。VERIFY-5878.md を worktree root に置きました。
```
