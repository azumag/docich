# VERIFY-5926

対象: azumag/docich#5926「[半熟英雄] 30分間 進捗なし: ch7 progress_stalled_30m:ch7」

検証範囲: read-only。実装変更、git 書き込み操作、GitHub への投稿はしていない。参照した外面は issue #5926 本文（公開HTMLではコメントは見えなかった）、PR #5916/#5918、PR #5920 の記録、および指定証跡である。

## 結論

**(b) 設計どおり・既存修正でカバー済み**。ただし、これは誤検知という意味ではない。観測時版 v1633/v1634 では、owner 定義の進捗が 1801 秒間なかった事実は確認でき、検知器はおおむね設計どおり発火した。停滞の主因は、観測時版に残っていた **月次商人計画の早期 close** で、これは現行 main（`hanjuku-chart-v1639-soldier-wait-plan`）では PR #5918 により修正済みである。

言い換えると、本件は「30分間何もしていない」事象ではなく、

1. 資金が十分あるのに月次の切り札購入が空のまま閉じられ、
2. 以後の出撃が実在庫 `cards=[]` のまま組まれ、
3. 新城への攻撃が途中敗北・攻城敗北し、勝った攻城も既に一度持っていた城の retake だったため、

owner 定義の進捗が発生しなかった、という事象である。

## 証跡上の注意: decisions JSONL は後半20分を欠く

指定された `/home/hatch/work/evidence-5926/decisions-5926.jsonl` は 1659 行だが、先頭は `1795975775.5822072`（2026-11-29 18:09:35 UTC）、末尾は `1795977574.0598147`（18:39:34 UTC）だった。したがって、説明文にある 18:29:34–18:59:35 UTC の全30分ではなく、**停止窓の先頭10分だけ**を直接に読める。

18:39:34–18:59:35 の詳細行はこのファイルからは読めない。ただし issue 本文に埋め込まれた builder 生成の決定内訳（同一窓の集計）と末尾30行は残っており、後述の月次内訳はその集計から確認できる。この制約は残置するが、結論を変えるほどではないと判断した。

## progress_stall の検知器とハッシュ

参照コード: `src/docich/hanjuku/month_audit.py`

- `_fingerprint(chapter, kind, signals)` は `f"{chapter}|{kind}|{'+'.join(signals)}"` の SHA-256 先頭16 hex（4057-4059行）。
- `_progress_stall_incident` は incident_id を `runtime_id|generation|progress_stall|chapter|int(now)` の SHA-256 先頭20 hexで作る（5018-5022行）。
- fingerprint 入力は `7|progress_stall|progress_stall`。この入力と `23966c86eccb7fd7` の一致は、同一 fingerprint の #5903 検証記録 `/home/hatch/work/evidence-5903-fix/VERIFY-5903.md` で再計算済みである。
- occurrence の構成入力は `g1373-b4c4126f|1373|progress_stall|7|1795978775`。builder の式と issue の `created_at=1795978775.570762` / `incident_id=f7ab60df68defdc34b48` は矛盾しない。なおこの環境では shell 実行が拒否されたため、occurrence の独立したローカル再計算は実施できなかった。判定はハッシュではなく、以下の行動・進捗照合に置いた。

進捗判定そのものは `_progress_advance`（4679-4758行）にある。前進になるのは、

1. `policy_cleared` の最大更新または章番号の増加、
2. その章でこれまで持っていなかった城名の新規追加、
3. speedrun 有効章で有効 chart order の初回 `launched`

だけである。月、金、戦闘数、chart step の単なる変化、将軍加入、防衛勝利は進捗ではない。`policy_cleared` は表示章 N から N-1 クリアを読む（`src/docich/hanjuku_progress.py` 38-54行）。

chapter 7 は現行既定では speedrun chart 駆動対象ではない。`CHART_ONLY_CHAPTERS = {4}` で、`DOCICH_HANJUKU_SPEEDRUN_CHART=1` がない限り `orders(chapter)` は空になる（`src/docich/hanjuku_chart.py` 1423-1456行）。したがって本件では出撃や `order_launched` があっても、進捗条件3には基本的に載らない。

積算は、前進時に `accum=0` へ戻し、そうでなければ 300秒以内の観測間隔だけを足す（`month_audit.py` 4859-4887行）。issue の `progress.last_progress` は `kind=castle, at=1795976974.5782132`、発火は `1795978775.570762` で差は 1801 秒であり、`stalled_seconds=1801.0` / `fault.window_s=1801.0` と一致する。

なお `month_summary.max_gap_s` は現行 builder で常に `0.0` と書かれる（`month_audit.py` 4960-4967行）。したがって issue の `max gap 0.0秒` は連続観測の独立証拠ではない。これは報告品質上の注意であり、今回の発火判定そのものを否定するものではない。

## owner 定義の進捗がなかったことの照合

### 進捗の基点: リデンブロック獲得

停止窓の先頭 `1795976974.5496254`（18:29:34 UTC）に、ブリオッシュのリデンブロック攻城勝利が `resulting_event="captured:リデンブロック"` で記録されている（decisions-5926.jsonl 1093行）。これは新規城名として扱われ、progress 時計をリセットした `last_progress` と時刻が一致する。したがって「前進があったのに無視した」という意味の誤検知ではない。

### フィロメラ獲得は retake であり、進捗条件2に入らない

`1795977128.4804778`（18:32:08 UTC）には、カシスのフィロメラ攻城勝利と `resulting_event="captured:フィロメラ"` がある（同 1240行）。しかし直後の `goal_resolved` は `kind="retake", target="フィロメラ"` で、延期されていた **retake** 目標が達成済みとして外れている（同 1243行）。

owner 定義では「章ごとの ever-held 城名集合への新規追加」だけが進捗であり、失った城の取り返しは進捗ではない。`_progress_advance` も、初回観測で既存所持城を baseline し、既出の城名では `kind='castle'` を立てない（`month_audit.py` 4717-4746行）。したがってフィロメラ獲得で時計が止まらなかったのは設計どおりである。

### 章進行・speedrun chart launch

窓内に chapter 8 への進行や `policy_cleared` 増加を示す証跡はない。また chapter 7 は speedrun chart 進捗の既定対象外なので、仮に出撃があっても条件3は使えない。issue の決定内訳にも `order_launched` はあるが、これは owner 定義の進捗と同義ではない。

## 30分間 bot が何をしていたか

操作停止ではなかった。直接読める先頭10分だけでも、攻城、防衛、行軍追跡、月次処理、出撃準備が連続している。

主な流れ:

- 18:29:34: ブリオッシュがリデンブロックを獲得（progress の基点）。
- 18:32:08: カシスがフィロメラを獲得するが、上記のとおり retake。
- 18:32:41: デュオニソスのプルートー出撃は、目標決定前に出撃先選択を離れたため `order_launched_unconfirmed`（同 1255行）。
- 18:35:38: エピィのマンシー攻城は敗北（敵HP67、味方HP0、同 1410行）。
- 18:37:32-18:37:33: デュオニソスをプルートーへ再度出撃要求し `order_launched`（同 1515/1518行）。
- 18:38:14: 計画調整 `chart_adjust_applied` の order digest は、リデンブロック読取、ロキュータ、ベンゴディ、マンシー、レオナール等の一連の出撃を組んでいるが、見える範囲の全行が `cards=[]`（同 1573行）。
- 18:38:17: キールのロキュータ攻城は敗北（敵HP34、味方HP0、同 1580行）。同時刻の `order_retry` は「実在庫の切り札なしでチャート装備のまま再攻撃」と明記している（同 1579行）。
- 18:38:31: ポセイドンでロキュータ再攻撃の `order_start`、18:39:06 に `sortie_confirm` まで進む（同 1597/1632行）。
- 18:39:28: 月 17-9 開始。所持金 8726、兵士39で、月次計画は `cards=[] / soldiers=99`、余剰札は `necessities_pending` で延期、兵数確認へ入る（同 1649-1657行）。
- issue 埋め込みの末尾側では、18:58:32 にシャルドネのハシオクラム行軍が途中戦闘敗北で `sortie_march_overdue`、18:58:49 に `sortie_overdue_retired`、18:59:00 に `order_dispatch_starved`、その後は月次後の在城・卵ステータス確認（ガスパチョ、カシス、マスカット）へ移っている。

一方、issue 集計では `order_start` 9、`order_launched` 5、`sortie_launch_confirmed` 5、戦闘系の決定が多数ある。したがって入力が止まっていた事象ではない。

## 停滞の直接原因: 商人計画の早期 close → 空キット出撃の連鎖

直接の分岐点は shop/month の切り札購入にある。

17-8（停止窓の直前だが同じ月次機構の完全な例）では、

1. 所持金 8630 で `month_plan` は `cards=[] / soldiers=99`（チャート当月分なし）。
2. 卵回復・募集・兵士補充が先という `bargain_deferred` が立つ（decisions-5926.jsonl 281-286行）。
3. たまご回復は不要と分かる（298行）。
4. その直後、商人は一度も開かれず `month_merchant_skipped`、理由 `no_plan`、`planned=[]` で完了扱いになる（300行）。
5. その後に兵士35人を購入し、支払いと人数 65→100 が受領される（313/315行）。
6. `merchant_cards_unbought` では、`gold_start=8630`、`gold_end=8595`、`merchant_spendable_start=8550`、`planned=[]`、`bought=[]`、`lineup_state=unknown` が記録される（332行）。

つまり、資金も予備費後の利用可能額も十分あるのに、初期の延期状態で作られた空の購入計画を再評価しないまま商人を閉じていた。

本件の停止窓内でも同じパターンが繰り返されたと判断できる。18:39:28 の 17-9 開始時点は、所持金 8726、`cards=[] / soldiers=99`、`bargain_deferred=necessities_pending`、兵士39と同型である（1649-1657行）。また issue 埋め込みの30分集計では、`month_seen` / `month_plan` / `bargain_deferred` / `army_count_check` / `soldier_refill` / `soldier_refill_receipt` / `month_merchant_skipped` / `merchant_cards_unbought` がいずれも2件ずつある。17-8 の `month_merchant_skipped` と `merchant_cards_unbought` は停止窓開始前なので、この2件分は窓内の 17-9 と 17-10 に対応する。

この結果不備は戦闘へ直通している。18:38 の計画調整では今後の出撃行が軒並み `cards=[]` で、ロキュータ敗北後の `order_retry` も「実在庫の切り札なしでチャート装備のまま再攻撃」だった。実戦闘でも、攻城側の `expected_metric` は `cards=[]` で、マンシー・ロキュータへの攻城が敗北している。金はあっても切り札を買えないまま、消耗した軍を空キットで再送し、新城を確実に取り切れない——これが30分無進捗の直接の連鎖である。

なお `order_dispatch_starved` や月次後の在城確認は遅延要因ではありうるが、本件の主因ではない。実際に出撃・攻城は何度も行われており、問題は「全く出撃できない」ことよりも、切り札なしの攻撃が新城獲得に結び付かないことだった。

## 観測時版と現行 main の差分

観測中の証跡は v1633 で始まり、18:32頃から v1634（`hanjuku-chart-v1634-broken-egg-not-loss`）へ hot-load されている。PR #5916 は破損・使用不可卵を残存敗北として起票しない修正であり、本件の商人計画 close や空キット出撃の主機構ではない。

現行 main は `src/docich/hanjuku/version.py` 7行で `hanjuku-chart-v1639-soldier-wait-plan`。PR #5918 の差分と現行コードは、本件の merchant 機構を直接修正している。

現行コードでの対応:

- `plan_bargains()` は `soldier_receipt.status == 'pending'` を `soldier_receipt_pending` として明示的に延期し、終端状態でも `soldiers_done=True` なら現在の所持金で計画を続行する（`src/docich/hanjuku/strategy/bargains.py` 383-393行）。
- 初期の `necessities_pending` / `low_army` は「購入なし」ではなく延期として記録し、条件が解ければ `bargain_deferred` を消して計算へ進む（同 394-411行）。
- 資金が rich merchant 条件なら、実品揃え前でも仮の購入行を作って商人を開き、実 listing で本計画へ置き換える（同 462-489行）。
- `month_step()` は `month_sub` または pending receipt が残る間は空リストで商人を完了扱いにせず、それらが解けたフレームで `plan_bargains()` を一度再実行してから空判定する（`src/docich/hanjuku/flows/month.py` 789-822行）。
- `finish_pending` による意図的見送りは `merchant_cards_unbought` の誤起票対象から外す（同 568行付近、PR #5918 diff）。

この修正は、17-8 で実測した「たまご回復の month_sub が終わった直後に再評価せず close」にも、pending soldier receipt で閉じる形にも効く。PR #5920 の検証記録でも、#5911 が同じく「商人計画の無言 close」による実欠陥であり、修正は PR #5918 に委ねられたと整理されている。

したがって、#5926 で観測された停滞メカニズムの中心部分は、現行コードでは既にカバー済みと判断する。PR #5918 が全ての攻城勝率を保証するものではないが、保証すべきなのは勝率ではなく、資金十分時に購入計画を再評価して商人へ到達することであり、その点は修正されている。

## 残置事項・注意

1. `decisions-5926.jsonl` は停止窓の後半20分を欠く。17-10 の生行は見えないが、issue 埋め込みの同一窓集計が月次2回分の skipped/unbought を示すため、本結論は維持した。完全な生ログがあれば、17-9/17-10 の `month_merchant_skipped` の `deviation_reason` を個別に確認できる。
2. issue の「出撃: 確定 None / 発射 None / order_start None / order_launched None」は、30分集計に `order_start` / `order_launched` があるのと表面的には食い違う。これは発火時点で未完の出撃台帳が空だったための表示と読め、決定が無かったという意味ではない。表現は紛らわしいが、停滞判定には影響しない。
3. `month_summary.max_gap_s` は builder で固定 `0.0` なので、監査の観測連続性証拠としては使えない。必要なら別途改善余地あり。
4. 現行コードでも、実害として同じ無進捗が再発する可能性はある。例えば、修正後の商人で実際に買えない（品揃え・所持上限・在庫未知でも小ロット限界）場合や、既に出撃済みの空キット行軍が長時間残る場合である。それは本件と同じ検知名でも別メカニズムなので、次回は購入行・`bargain_skip_reason`・実 listing・携行キットを個別に見るべきである。

## 最終判定

**(b) 設計どおり・既存修正でカバー済み**。

- 検知は誤検知ではなく、観測時版では owner 定義の無進捗が実在した。
- 直接原因は、月次の切り札購入計画が早期に空で閉じられ、資金十分にもかかわらず出撃が `cards=[]` で続いたことである。
- この merchant close 機構は PR #5918 / 現行 v1639 で修正済みであり、現行コードに同じ実欠陥が残っているとは判断しなかった。

## 検品ゲート追記（メイン Muse、2026-11-30 04:4x JST）

- 証跡の決定ファイルは当初の抽出範囲が 18:09:34–18:39:35 UTC で、停止窓の後半20分を欠いていた。ゲートで正しい窓 18:29:34–18:59:35 UTC を再抽出し、`/home/hatch/work/evidence-5926/decisions-5926-full.jsonl`（1777行）に保存した。
- 全窓で `month_merchant_skipped` / `merchant_cards_unbought` が各2件（17-9: gold 8726、17-10: gold 8722、いずれも planned []・reason no_plan・bought []・merchant_done=true）を直接確認し、本記録の推論（集計からの2件対応）を裏付けた。
- ハッシュはゲートで再計算し、fingerprint `23966c86eccb7fd7`・occurrence `f7ab60df68defdc34b48` ともに実コードの算出式と一致した。
