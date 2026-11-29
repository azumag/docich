# VERIFY-5936 — fingerprint 027badaeab36deeb 7件の read-only 検証

対象: azumag/docich #5936 #5937 #5938 #5939 #5940 #5941 #5942
判定: `soren_deadline_misplacement` / fingerprint `027badaeab36deeb`

## 実施範囲と制約

- git の fetch / rebase / push / commit / gh は実行していない。変更はこのファイルだけ。
- 入力は `/home/hatch/work/evidence-5936/monitor-inappropriate.jsonl`（283行）と `issue-5936.json` 〜 `issue-5942.json`。
- `games/soviet_now` はこの worktree では submodule 参照なので、実行系コードは同一マシン上の read-only 参照として `/home/hatch/work/soviet_now/`・`/home/hatch/work/soviet_now-939/`・`/home/hatch/work/soviet_now-943/` を読んだ。本番 VM にはアクセスしていない。
- shell / Python 実行は環境側で拒否された。したがって SHA-256 の実再計算、pytest、JSON の機械的パースは未実施。以下の数値照合は evidence ファイルの可読部分と monitor JSONL 該当行の目視照合である。
- handoff 正本参照も shell 実行拒否により確認できず、未読扱いとする。

## 1. monitor 行と issue 本文の数値照合

`monitor-inappropriate.jsonl` では、7件とも `created_at` と同じ `ts` を持つ行が1件ずつ存在した。issue 本文の主要数値（turn / score / decision_x / piece type / 実着地 top / deadline / independent estimate / candidates / lower / 安全代替）は、すべて monitor 行と一致した。`decision_reason` は issue 側が `_bounded_text` により途中までの表示だが、数値照合の対象としての矛盾はない。

| issue | monitor行 | ts | turn→next | score | decision_x | type | 実着地 top | chosen estimate top | candidates/lower | 安全代替（monitor/issue一致） |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| #5936 | 60 | 1794721691 | 66→67 | 787 | -0.77 | 3 | 3.517 | 3.991 | 195/125 | lower x=3.0 top=3.04 support=88; merge x=-0.55 top=3.333 target=90 gap=0.309 |
| #5937 | 57 | 1794719477 | 87→88 | 1547 | -3.0 | 6 | 3.614 | 4.062 | 197/143 | lower x=0.1 top=2.754 support=131; merge x=0.16 top=2.762 target=126 gap=0.0 |
| #5938 | 52 | 1794711302 | 91→92 | 1570 | 1.7 | 11 | 3.423 | 5.205 | 184/5 | lower x=-3.0 top=3.316 support=135 |
| #5939 | 50 | 1794710467 | 100→101 | 2131 | -2.55 | 4 | 3.412 | 4.206 | 198/5 | lower x=3.0 top=3.254 support=158 |
| #5940 | 59 | 1794720276 | 75→76 | 1463 | 3.0 | 9 | 4.19 | 5.058 | 193/85 | lower x=-3.0 top=3.353 support=78 |
| #5941 | 56 | 1794715556 | 76→77 | 1001 | -2.15 | 7 | 3.473 | 4.137 | 218/11 | lower x=3.0 top=3.306 support=107 |
| #5942 | 51 | 1794710799 | 101→102 | 2314 | 2.55 | 6 | 3.439 | 4.18 | 174/3 | lower x=0.25 top=3.349 support=160 |

補助情報:

- `history_decision_crosses_deadline` は #5937/#5938/#5940/#5941 で `true`、#5936/#5939/#5942 で `false`。
- この値は `record_turn` が enforced 後の `decision` と `analysis` を記録し、その後に `write_drop_command(drop_x)` する流れから来る（`/home/hatch/work/soviet_now/strategy_runner.py` 2923-2963）。したがって `true` は「元の strategy だけ」ではなく、最終的に送信した候補が analyzer 上でも crossing だったことを示す。
- analyzer の `crosses_deadline` は monitor の raw 円 top ではなく、`risk_top_after_drop` ベースで算出される（`analyze_board.py` 854-886、946-967）。#5937/#5938/#5940/#5941 の最終 grade は reason suffix 上 `NO` であり、merge 成功でピースが消える DIRECT/NEAR の特例ではない。このため、これら4件では「実行系自身の実形状寄りモデルが crossing と見なした NO 配置を最終送信した」という意味で、raw-radius monitor 単独より強い証拠になる。

## 2. fingerprint / occurrence の算出式照合

`src/docich/soren_deadline_audit.py` から読める式は次のとおり。

- `KIND = "soren_deadline_misplacement"`
- `FINGERPRINT = sha256(KIND.encode("utf-8")).hexdigest()[:16]`（同ファイル 68-70行）
- `event_identity(event)` は `ts` だけを除いた event 全体を、`ensure_ascii=False, sort_keys=True, separators=(",", ":")` の canonical JSON にして SHA-256 し、先頭20 hex を取る（373-381行）
- `incident_id = "soren-deadline-" + event_id`（424-467行）
- issue marker は `fingerprint` と `incident_id` をそのまま出す（`src/docich/hanjuku/month_audit.py` 4118-4126行）

7件とも形式は一致する:

- fingerprint は全件 `027badaeab36deeb`（16 hex）
- occurrence / incident_id は `soren-deadline-` + 20 hex

ただし shell / Python 実行が拒否されたため、`sha256("soren_deadline_misplacement")` および7件の canonical event hash を実際に再計算することはできなかった。外部 hash service の使用も拒否されたため、ここで確認できたのは「算出式」「入力に `ts` を含めないこと」「issue に記録された出力形式と長さ」の照合までである。digest 値そのものの独立再計算は未実施。

## 3. 安全代替の有効性

### 3.1 monitor の閾値上は成立している

monitor/audit の円近似ルールでは次が確認できる。

- 7件すべてで `best_lower_alternative.top_y <= 3.38`。
- すべての lower 候補に `support_id` があり、x も実際の decision_x と異なる。
- #5936 の merge は `gap=0.309 <= MERGE_GAP_EPS(0.35)` で、`3.333 + 0.05 < 3.517` なので `merge_alternative_improves_top` の条件を満たす。
- #5937 の merge は `gap=0.0` で、`2.762 + 0.05 < 3.614` なので同じく条件を満たす。

したがって、monitor の内部ルールに限れば「安全な代替があった」の判定は数値上矛盾しない。

### 3.2 ただし legacy event は再検証に必要な証拠を欠く

7件の monitor 行には `prev_pieces` / `curr_pieces` がない。issue 本文も `prev 0 pieces / curr 0 pieces` になっている。これは soviet_now#943 以前の legacy event で、docich audit は独立 geometry ではなく `_declared_safe_alternative()` の `monitor_status` fallback で受理する設計である（`src/docich/soren_deadline_audit.py` 332-370行、tests 148-174行）。

このため以下は後検証できない。

- support id が示すピースに本当に接触できるか
- その x への落下が障害物・転がり・回転で別位置へ流れないか
- merge target との gap が実ポリゴン形状で成立するか

また monitor/audit の geometry は raw `r` を円半径として使う（`soren_deadline_audit.py` 104-153行）。一方 `analyze_board.py` は、piece の `r` が「スプライトBBox外接円相当」で実 PolygonCollider より大きいと明記し、deadline 判定には Unity prefab 由来の `rx/ry` / type別 extents / 回転を使う（`analyze_board.py` 46-71、488-571行）。`record_turn` は `rx` / `ry` / `angle` を履歴へ残すが、legacy monitor event の `actual_new_piece` は `id/type/x/y/r/top_y` だけで、これらを落とす（`strategy_runner.py` 667-729、`soviet_now-939/deadline_misplacement_monitor.py` 159-169）。

つまり、安全代替が「円近似の保守推定では deadline 内」なのは確認できるが、実ポリゴン物理で実行可能だったかはこの evidence だけでは確定できない。

## 4. raw-radius monitor と実コライダー上端のずれ

monitor の `actual_new_piece.top_y` は `y + raw r`。一方、analyzer の deadline 判定は実形状寄りである。回転角が欠けているため厳密値は出せないが、無回転の Unity prefab 名目 top radius を使うと差は大きい。

| issue | type | y / raw r / raw top | 名目 top radius | 名目無回転 top | deadlineとの差 |
|---|---:|---|---:|---:|---:|
| #5936 | 3 | 3.04 / 0.477 / 3.517 | 0.315 | 3.355 | -0.025（下） |
| #5937 | 6 | 2.98 / 0.634 / 3.614 | 0.442 | 3.422 | +0.042（上） |
| #5938 | 11 | 2.42 / 1.003 / 3.423 | 0.981 | 3.401 | +0.021（上） |
| #5939 | 4 | 2.76 / 0.652 / 3.412 | 0.371 | 3.131 | -0.249（下） |
| #5940 | 9 | 3.01 / 1.18 / 4.19 | 0.532 | 3.542 | +0.162（上） |
| #5941 | 7 | 2.87 / 0.603 / 3.473 | 0.560 | 3.430 | +0.050（上） |
| #5942 | 6 | 2.75 / 0.689 / 3.439 | 0.442 | 3.192 | -0.188（下） |

解釈:

- この表は回転を考慮しない参考値であり、単独で真偽を確定しない。
- ただし monitor の raw 円 top が deadline を超えただけでは、実 PolygonCollider が deadline に触れたことの証明にならない。
- 特に #5936/#5939/#5942 は名目無回転 top が deadline を下回るため、legacy evidence のままでは「実際に超えた」とも「超えていなかった」とも言えない。
- #5937/#5938/#5941 の名目超過幅は 0.021〜0.050 と小さいが、これらは analyzer 側でも `history_decision_crosses_deadline=true` だった。#5940 は +0.162 で、7件中最も確実に実欠陥寄りである。

## 5. enforce_deadline_safety をすり抜ける経路

現行参照コードには、少なくとも次の経路がある。

### 5.1 analyzer-safe 判定の false negative を拾う geometry guard が pressure 下で事実上届かない

`geometry_underestimate_replacement_for()` は analyzer が `crosses_deadline=false` とした候補を円 geometry で再判定する（`strategy_runner.py` 999-1042）。しかし分岐順では、`deadline_precontact_pressure and safe` のとき chosen が safe に入っていれば即 `return decision` する（2131-2133）。analyzer が non-crossing と判定した chosen は通常 `safe` に入るので、終盤 pressure 下では geometry による再判定へ到達しにくい。geometry fallback は `elif not chosen.crosses_deadline` の後段（2192-2196）にある。

これは #5936/#5939/#5942 のように `history_decision_crosses_deadline=false` なのに monitor が実着地超過を観測した型と一致する。直接の実行証拠ではないが、実行前退避を逃れる実装経路として存在する。

### 5.2 `safe_postcondition` の後に戦略 lane override が再適用される

「non-crossing candidate があるのに crossing NO merge で終わらない」という postcondition は 2320-2352行にある。しかしその後、2644-2654行で `pre_russia_t12_lane` / `pre_russia_t13_pair_lane` / `pre_russia_single_t13_t12_lane` が再度適用される。これらの lane replacement は戦略 lane 維持を優先し、常に non-crossing のみへ限定する絶対条件にはなっていない（特に `pre_russia_t13_pair_replacement_for` 1320-1439）。

実際、#5937/#5938/#5940/#5941 の reason には `safe_postcondition` の後に再び `pre_russia_t13_pair_lane` が付いた形跡がある（例: `..._safe_postcondition_pre_russia_t13_pair_lane`）。これは postcondition で一度安全側へ退避した候補を、後段の戦略 lane 補正が再び戻しうることを示す。少なくとも「最終安全弁の絶対 postcondition」としては実装欠陥である。

### 5.3 DIRECT crossing を意図的に差し戻さない経路

`chosen.merge_grade == "DIRECT"` かつ analyzer 上 crossing で、merge result deadline risk がない場合、`enforce_deadline_safety` は変更せず return する（2066-2075）。これは high-type merge route を守る意図的仕様である。

#5936 の reason は `DEADLINE_GUARD_DIRECT_MERGE` だが、`history_decision_crosses_deadline=false` なので、この意図的 bypass が使われたとは証明できない。#5936 は DIRECT merge 予測が外れて実際には同typeピースが残った可能性を示すが、evidence だけでは crossing 自体が未確定である。

## 6. 起票パイプラインの観察

- legacy event を `monitor_status` で受理するのは明確な設計である。したがって「audit が意図に反して勝手に起票した」わけではない。
- 一方で `confidence: high` は独立 geometry を通過した事件と同じ表示だが、7件は実際には independent re-check 不能な legacy evidence である。少なくとも検証強度は snapshot-backed event より低い。
- fingerprint は kind 固定なので、同 fingerprint の再発は本来 `_find_issue` で既存 issue を探し、occurrence comment になる設計である（`month_audit.py` 6746-6818）。7件が別 issue になっている点は本検証の主対象外だが、issue list の取得漏れ、競合、または別の運用要因を疑う余地がある。ここでは原因を確定していない。

## 7. 件別結論

判定基準: issue が主張する「実着地ピースが deadline を超え、安全代替があったのに送信された」が evidence とコードからどこまで裏付けられるか。

| issue | 結論 | 根拠 |
|---|---|---|
| #5936 | **(d) 判定不能** | 数値は monitor と一致し、merge/lower 代替は円近似上は有効。しかし legacy snapshot がなく、名目無回転コライダー top は 3.355 で deadline をわずかに下回る。raw 円 top だけでは実接触を証明できない。DIRECT merge 予測失敗の可能性はあるが、deadline 超過自体は未確定。 |
| #5937 | **(a) 実欠陥** | monitor/issue 数値は一致。lower と merge は円近似条件を満たす。名目無回転 top も 3.422 で deadline を超え、さらに analyzer 記録上も最終 decision が crossing (`history_decision_crosses_deadline=true`)。`safe_postcondition` 後の lane 再適用という具体的な退避失敗経路がある。legacy snapshot 欠損で厳密再現はできないが、実欠陥と見るのが最も整合的。 |
| #5938 | **(a) 実欠陥** | monitor/issue 数値は一致。lower x=-3.0/top=3.316 は deadline 内。名目無回転 top は 3.401（+0.021）で小さいが、analyzer 自身も crossing と記録している。`safe_postcondition` 後の lane 再適用経路があり、実行前退避に失敗した実欠陥と判断。 |
| #5939 | **(d) 判定不能** | monitor/issue 数値は一致し、lower は円近似上安全。しかし analyzer は non-crossing と記録し、名目無回転コライダー top は 3.131 で大きく deadline を下回る。回転情報がないため実接触を否定も肯定もできない。raw-radius monitor による誤検知寄りだが、確定はできない。 |
| #5940 | **(a) 実欠陥** | monitor/issue 数値は一致。lower は deadline 内。名目無回転コライダー top も 3.542（+0.162）で、7件中最も明確に deadline を超える。analyzer 記録も crossing。`safe_postcondition` 後 lane 再適用の欠陥経路と一致し、実欠陥の確度が高い。 |
| #5941 | **(a) 実欠陥** | monitor/issue 数値は一致。lower x=3.0/top=3.306 は deadline 内。名目無回転 top は 3.430（+0.050）で、analyzer 記録も crossing。lane 再適用による postcondition 突破経路があるため実欠陥と判断。 |
| #5942 | **(d) 判定不能** | monitor/issue 数値は一致し、lower は円近似上安全。しかし analyzer は non-crossing、名目無回転コライダー top は 3.192 で deadline を下回る。回転情報なしでは raw 円 top による超過を実接触と確定できない。誤検知寄りだが確定はできない。 |

## 8. 総合結論

- **monitor 行と issue 本文の数値は7件すべて一致した。転記ミスや別イベントの混在は見つからなかった。**
- **起票パイプラインは legacy event を `monitor_status` で受け入れる設計どおりに動いた。** ただしそれは独立検証ではなく、`confidence: high` の見た目より証拠強度は低い。
- **#5937/#5938/#5940/#5941 は実欠陥と判断する。** 特に #5940 は実形状寄りの名目補正でも超過幅が大きい。これら4件は analyzer 自身が crossing と記録した最終 decision を送信しており、guard の実装欠陥を示す。
- **#5936/#5939/#5942 は判定不能である。** raw 円 top では超過だが、legacy event に `rx/ry/angle` と盤面がなく、名目無回転コライダーでは deadline 内になる。誤検知の可能性が高いものの、回転によっては実際に触れていた可能性を排除できない。
- **監視/実行系には独立した実欠陥がある。** `safe_postcondition` 後に lane override を再適用する順序、および analyzer-safe の false negative を拾う geometry guard が pressure 下で到達しにくい分岐順は、少なくとも「安全候補を実行前に退避できなかった経路」として存在する。これらは個別事件の evidence 不足とは独立に修正検討対象である。

## 9. 未実施・残件

1. SHA-256 digest の実再計算: shell / Python 実行拒否のため未実施。
2. `prev_pieces` / `curr_pieces` を使う独立 geometry replay: legacy event に盤面がないため不可。
3. 実ポリゴン・回転を含む deadline 接触判定: `rx/ry/angle` が legacy event にないため不可。
4. 本番 VM の生ログ・game history の確認: 依頼どおり本番アクセスせず、抽出 evidence のみ使用。
5. 同一 fingerprint が7個の独立 issue になった経路: 主対象外のため原因未特定。
6. 検証用テスト実行: shell 実行拒否のため未実施。
