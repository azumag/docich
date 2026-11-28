# VERIFY-5846 — [半熟英雄] キャンプ帰還キャンセル: ch5 将軍不明

対象: azumag/docich#5846（read-only 検証。コード修正・commit・PR 化なし）
ラン `g1373-b4c4126f` / generation `1373` / `hanjuku-chart-v1613-general-loss-card-spend`
月 `ch5 12-4` / fingerprint `e1400c0e8290eefc` / occurrence `6bc264ba94e93d0ae2db`
issue key `e1400c0e8290eefc/12-4/87772`

補足: `DOCICH_HANDOFF_PATH` の照会コマンドが承認されず、handoff 正本は未読。issue 本文は公開 GitHub ページで確認した。`gh`・git 書き込み操作は未実行。

判定: **(a) 実欠陥**

ただし、未分類画面を記録して B で閉じる fallback 自体は設計どおりである。実欠陥と判断したのは、その fallback に入る前段の制御、具体的には **月末猶予不足で「次月へ延期」と記録した砦しゅつげきを、月次 `boss_move` の同月再試行が取り消し、同じ月内に再入させた** と読める点である。

## 1. ハッシュ再計算

`python3` の実行は承認されず、さらに `sha256sum` での代替実行も承認されなかった。したがって再計算は**未実施**。検品ゲートが再計算できるよう、現行 main の算式と入力値を残す。

現行 main `src/docich/hanjuku/month_audit.py` の camp 系 builder:

- fingerprint: `_fingerprint(chapter, kind, signals)`（L3545-3547）
  - 算式: `sha256(f"{chapter}|{kind}|{'+'.join(signals)}").hexdigest()[:16]`
  - `_build_camp_incident` は `_fingerprint(mem.get('chapter'), event['kind'], [event['kind']])`（L1152）
  - 本件入力: `5|camp_recall_cancelled|camp_recall_cancelled`
  - 期待値: `e1400c0e8290eefc`
- occurrence / incident_id: `_build_camp_incident`（L1147-1150）
  - 算式:
    `sha256(f"{runtime_id}|{generation}|{kind}|{reason_code}|{camp}|{general}|{int(float(now))}").hexdigest()[:20]`
  - 本件入力（Python 式の文字列化どおり）:
    `g1373-b4c4126f|1373|camp_recall_cancelled|camp_unclassified_screen|[139, 119]|None|1795884812`
  - 期待値: `6bc264ba94e93d0ae2db`
  - `1795884812` は issue JSON `created_at: 1795884812.4976006` の `int(float(now))`。
- issue key: `_month_key` / `_month_key_marker`（L3550-3574）
  - `(fingerprint, month, first_tick)`。本件は `e1400c0e8290eefc/12-4/87772` で、issue 埋込 JSONの `month_summary.first_tick = 87772` と一致する。

## 2. `camp_group_screen` 2 件は同一決定名だが別経路

現行 main では `camp_group_screen` は少なくとも 2 経路で使われる。

1. 16:52:35Z「月末場面までの猶予が短いため、砦しゅつげきを次月へ延期」
   - `src/docich/hanjuku/flows/recall.py` L2619-2634: `_month_end_soon(mem)` かつ砦しゅつげきの picker 未要求なら `_leave_fort(...)`。
   - `_leave_fort`（L2598-2604）は `_flow(mem).pop('recall')` し、`resulting_event='fort_route_left'` で `camp_group_screen` を記録して B を返す。
   - 監査側は `month_audit.py` L1010-1012 で、`camp_group_screen` は `unclassified_screen_closed` のときだけ camp incident とする。`fort_route_left` は issue 化 terminal ではない。
2. 16:53:32Z「ドーム型の野営で決定した後が実測済みのメニューでないため、画面を記録してBで閉じる」
   - `recall.py` L1937-1950: `stage == 'menu'`・`camp_kind == 'dome'` で、実測済み camp/fort menu でも裸 map でもない画面が `DOME_SCREEN_WAIT = 6` 観測に達すると、recall flow を破棄し、`unclassified_screen_closed` で `camp_group_screen` を記録して B を返す。
   - `month_audit.py` L1003-1024 がこれを `kind='camp_recall_cancelled'` / `outcome='cancelled'` に写し、L975-976 が `reason_code='camp_unclassified_screen'` にする。

したがって、決定内訳の `camp_group_screen: 2` は重複記録ではなく、「月末延期で fort route を離脱」と「未分類画面を bounded close」という別イベントである。

## 3. `post_month_recall_requeued` との関係 — 再試行は事実上あったと読める

### コード上の連鎖

- `post_month_status.py` L2504-2552: `wait_recall` で recall flow が消え、job が `recall` または `boss_move`、同名将軍の dispatch 証跡がなく、retry budget が残っていれば、job を `state['tasks']` へ再投入する。`battle_interrupt` は budget を消費するかどうかだけを分けるのであって、requeue 条件そのものは「戦闘・イベント割り込み」に限定されていない。
- このため、16:52:35Z の `fort_route_left` は dispatch 前に recall flow を意図的に止めただけでも、上記 requeue 条件を満たす。実際、issue の直前決定では 2 秒後の 16:52:37Z に `post_month_recall_requeued`（ヘパイストス）が出ている。
- v1598 / PR #5814（commit `108524742`）は、この requeue 対象を従来の ordinary `recall` から `boss_move` へ拡張した。PR 説明上の狙いは「戦闘・場面割り込みで recall flow を失った場合」の同月再試行である。

### なぜ再試行が走ったと読めるか

- `fort_route_left` は recall flow を明示的に pop する。後の `unclassified_screen_closed` が別 flow なしに発生する経路はない。
- 同じ時点で `_month_end_soon` は真だった（そうでなければ 16:52:35Z の「次月へ延期」自体が発火しない）。この判定は `month_start_tick` と `month_durations` だけを見る（`recall.py` L548-566）。
- `month_start_tick` は月表示の更新時に `mem['month']` と同じ場所でセットされる（`flows/prompts.py` L943-957）。incident が依然 `month='12-4'` である以上、16:53:32Z までに次月境界で `month_start_tick` がリセットされ `_month_end_soon` が偽へ戻った形は取れない。
- 新規 autonomous recall は `recall.py` L1394-1399 で `_month_end_soon` と boss dispatch starvation の両方に止められる。16:52:40Z には実際に `order_dispatch_starved` も記録されている。
- ordinary `recall` の月次 task は、`post_month_status.py` L2366-2373 で `_month_end_soon` なら flow を作らず `recall_deferred_month_end` で終了する。ところが issue の決定列に対応する `recall_deferred_month_end` / 新たな `post_month_task_result` はない。
- `boss_move` job はこの month-end gate の対象外（条件が `job['kind'] == 'recall'` のみ）なので、同じ requeue でも flow を作って再試行できる。
- 再試行で一度同じ camp に到達した場合、2 回目の `camp_enter` は decision log 側の exact-record dedupe（`brains/hanjuku/bot.py` L141-152, L240-250）で落ちうる。したがって `camp_enter` が 1 件だけであることは、再試行否定の証拠にならない。

これらから、16:53:32Z の未分類画面 close は、`post_month_recall_requeued` へ再投入された `boss_move` job の同月再試行が到達した経路と読むのが最も整合的である。厳密には issue 投影に job kind がないため直接値ではないが、ordinary recall / autonomous recall / 元 flow 継続のいずれも現行コードの gate と矛盾する。

## 4. 実欠陥と判断した点

未分類画面 fallback 単体は設計どおりだが、本件は次の矛盾を示す。

- 16:52:35Z の制御は「月末場面までの猶予が短いため、砦しゅつげきを**次月へ延期**」と明示し、flow を閉じた。
- しかし 16:52:37Z の `wait_recall` は、それを「dispatch されていない失われた recall flow」として同月 task に再投入する。
- `boss_move` は month-end の task 開始 gate を通らないため、延期直後の同じ月内に再入できる。
- 結果として、月末場面に近い不安定な時期に再度 dome を開き、戦闘・イベント文が重なって 16:53:32Z の `unclassified_screen_closed` になった。これは「次月へ延期」という判断の意味を実装上の requeue が打ち消している。

PR #5814 の説明は battle/scene interruption の救済であり、deliberate な month-end deferral を同月再試行することを明示的に承認した設計とは読めない。ordinary recall と異なり `boss_move` にだけ同月再入を許す根拠も、当該箇所のコメント・テストにはない。既存テスト `test_month_end_defers_a_named_recall_task_until_the_next_roster_scan` は ordinary `recall` の延期だけを固定しており、`boss_move` × month-end deferral の相互作用はカバーされていない。

よって本件は監査の誤検知ではなく、また「想定どおりの boss_move retry」とも言い切れない、**requeue 条件の過広さ / month-end deferral との未整合という実欠陥**と判定する。

## 5. 「きかんを選ぶ」から「実測済みのメニューでない」への遷移

- `camp_enter` の理由文は「きかんを選ぶ」だが、現行コードの説明（`recall.py` L1356-1360）は #5105 以降 `いどう` → whole-map Y route が主経路で、文言は古い。これは別途の表示上の残件で、本件のゲーム挙動判定の根拠にはしない。
- dome camp の場合、A 後に実測済み fort menu へ入ることもあれば、イベント文・未分類画面が出ることもある。`recall.py` L1937-1950 は、それを無入力で放置せず記録して有界 B close する保守 fallback として意図的に存在する。
- PR #5315 系の text 協調は、既知の静止 text への A 進行で wait を一度だけリセットする緩和であり、持続・多ページ・変化する text まで recall を継続させるものではない。現行テスト `tests/test_hanjuku_dome_camp.py` も、最終的には bounded close することを固定している。
- 本件の 2 回目 `camp_group_screen` の payload 上の `screen_kind` は `text` だが、incident の `camp_event.screen` は `null` である。これは VERIFY-5312 でも残件だった投影キー不一致（record 側は `observed_metric.screen` / audit 側は `screen_kind` や `screen_text` を読む）と整合し、未分類内容の同定を issue だけでは難しくする記録上の残件である。

## 6. 過去検証・関連 issue との異同

- VERIFY-5312（camp_unclassified_screen）: 同じ fallback を「設計どおり」とし、PR #5315 の text 協調で緩和済みとした。本件と同じ点は、`camp_group_screen` + `unclassified_screen_closed` の terminal 形。異なる点は、本件では直前に **month-end deferral → post_month requeue → 同月再入** という独立の制御矛盾があること。
- #5843（同ラン・同章、`camp_recall_unconfirmed`、ch5 12-2、camp `[88, 120]`）: terminal、月、camp 位置、判定機構が異なる。帰還系の別 issue で、本件の requeue/month-end 問題を直接証明も否定もしない。
- #5844（同ラン・同章、`boss_month_zero_sortie`、ch5 12-2）: 出撃ゼロ監査で、月も 12-2。boss phase での dispatch 枯渇・戦闘占有という背景は共有するが、incident 種別と責任コードは別。
- したがって #5843/#5844 が (b) でも、本件を自動的に (b) へ寄せる根拠にはならない。

## 7. 他の判定を採らない理由

- **(b) 設計どおりではない**: `unclassified_screen_closed` fallback は設計どおりだが、それに至る `boss_move` 同月再試行は直前の「次月へ延期」を無効化する。PR #5814 の意図は battle/scene interruption の救済で、deliberate deferral の巻き戻しとは読めない。
- **(c) 誤検知ではない**: 実際に `unclassified_screen_closed` terminal が発生し、監査写像も現行コードどおり。incident の存在自体は正しい。
- **(d) 判定不能ではない**: production decision log は残っていないが、issue の決定列と現行コードだけで、2 つの `camp_group_screen` の別経路、requeue 条件、month-end gate の非対称性、再試行が整合する唯一の経路であることまで追える。

## 8. 未決・残件

- issue 投影には requeue された job の `kind`（`recall` / `boss_move`）が出ない。本検証は現行 gate の排他から `boss_move` と推定している。直接確認には production `hanjuku_decisions.jsonl` が必要だが、依頼どおりローテーション済みログは探していない。
- 修正方針の検討は本 read-only 検証の対象外。候補としては、`fort_route_left` / month-end deferral を requeue 対象外にする、`boss_move` にも month-end gate を適用する、または deferral marker を requeue 判定へ引き継ぐことが考えられる。
- `camp_enter` の理由文「きかんを選ぶ」は現行の `いどう` / Y route 設計とずれている。
- `camp_event.screen` / `screen_text` 投影は `text` 画面でも null になりやすく、issue だけでの分類を妨げる。

## 最終結論

**(a) 実欠陥。** 未分類画面 close 機構は設計どおりに発火したが、それを生じさせた同月再入は、月末猶予不足で「次月へ延期」とした fort route を `post_month_recall_requeued` が再試行対象に戻し、`boss_move` の month-end gate 欠落で復活させたためである。ハッシュ再計算は python3 / sha256sum の実行不許可により未実施。算式と入力値は §1 に記録した。
