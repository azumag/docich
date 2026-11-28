# VERIFY-5865 — [半熟英雄] 野営放置: ch6 キッシュ (3ヶ月)

検証日: 2026-11-28
対象: azumag/docich#5865（read-only 検証。コード修正・PR 化なし）

## 結論

**(d) 判定不能**

監査が `camp_abandoned` を発火したこと自体は、現行 main の監査契約どおりである。キッシュの城候補 `バビラリー` は ch6 のボス城ではないため、ボス包囲として意図的に放置する設計には当たらない。したがって、実際にキッシュが3ヶ月間キャンプのままだったなら通常 recall が働くべきであり、設計どおりの放置とは言えない。

一方で、issue 本文だけでは (1) キッシュが本当に13-8時点でもキャンプだったこと、(2) 通常 recall が開始・送信・受理のどの段階で失敗したこと、を証明できない。特に `first_tick == last_tick == 99872` であり、監査レコードが参照する2本の時計のどちらにも初回以降の本人ステータス再観測が反映されていない。`flow.recall_verification` は `arrival_unconfirmed` だが、月次監査の flow 投影が general / goal / target を落とすため、キッシュ本人の recall なのか別将軍の recall なのかを帰属できない。よって実欠陥・誤検知のどちらにも確定できず、(d) とする。

## ハッシュ再計算

現行 main の `src/docich/hanjuku/month_audit.py` で確認した式:

- fingerprint は `_fingerprint(chapter, kind, signals)` で、
  `raw = f"{chapter}|{kind}|{'+'.join(signals)}"` を UTF-8 で sha256 し、先頭16 hex を使う
  （`src/docich/hanjuku/month_audit.py:3951-3953`）。
- camp-abandon builder では kind/signals とも `camp_abandoned` 1件なので、本章では入力文字列は次のとおり:
  - fingerprint input: `6|camp_abandoned|camp_abandoned`
  - 期待値（issue本文）: `33dd0a166cda78be`
- incident / occurrence は builder で
  `raw = f"{identity.get('runtime_id')}|{identity.get('generation')}|camp_abandoned|{stay.get('general')}|{stay.get('first_tick')}"`
  を UTF-8 で sha256 し、先頭20 hex を使う
  （`src/docich/hanjuku/month_audit.py:2264-2269`）。
  - incident input: `g1373-b4c4126f|1373|camp_abandoned|キッシュ|99872`
  - 期待値（issue本文）: `18885524e1cbaeba5f2e`

`python3` の実行承認が却下されたため、ここでは sha256 を再計算していない。式と入力値は上記のとおり確定できたので、最終的な数値一致は検品ゲート側の再計算に委ねる。

補足: `src/docich/hanjuku_speedrun/hanjuku/month_audit.py` にも同型の builder があるが、issue の bot version `hanjuku-chart-v1620-boss-entry-seed-review` は `src/docich/hanjuku/version.py` 側の現行値と一致する。本検証は `src/docich/hanjuku/month_audit.py` を現行 main の対象コードとして読んだ。

## 判定経路の確認

### (a) months=3 の閾値

- `CAMP_ABANDON_MONTHS = 3`（`src/docich/hanjuku/month_audit.py:103`）。
- `_track_camp_abandon` は `entry['months'] < CAMP_ABANDON_MONTHS` なら skip し、逆に `months >= 3` で incident を作る（同:3363-3375）。したがって **ちょうど3ヶ月で発火するのは仕様どおり**。
- `months` は実経過時間ではなく、`_camp_age_months` が `camp_status_seen` の初回 tick 以後に通過した月開始 tick の数 +1 を返す（同:2170-2179）。テストにも `test_camp_age_counts_month_boundaries` があり、月境界を数える挙動が明示されている（`tests/test_hanjuku_month_audit.py:1619-1623`）。3ヶ月目で発火するテストもある（同:1642-1653）。
- したがって `months=3` は「満3ヶ月分の時間が経過した」ことではなく、「初回観測を含めて3個目の月ラベル/月境界に達した」ことを意味する。この点だけでは監査の off-by-one 欠陥とは言えない。
- 別系統の boss-camp 免除は `BOSS_CAMP_EXEMPT_MONTHS = 3` で、boss site に限り `months <= 3` の間は recall せず boss_move / 包囲維持側に入る（`src/docich/hanjuku/flows/post_month_status.py:72-77`, 同:254-283）。この「監査は3で発火、boss包囲免除は3まで残る」境界は boss site の事例に関係するが、後述のとおりキッシュの `バビラリー` には適用されない。

### (b) first_tick = last_tick = 99872 の観測の薄さ

- incident の `camp_stay.first_tick` は audit 側エピソードの初回 tick、`last_tick` は現在の general status row の `tick` から写される（`src/docich/hanjuku/month_audit.py:2218-2232`）。
- `camp_status_seen` は本人の camp ステータスを初回に `{signature, tick}` として記録し、既に actor 登録がある場合は新しい tick に更新せず return する（`src/docich/hanjuku/flows/camp_recheck.py:327-386`）。つまり first_tick は episode 開始証拠であって、最新観測時刻ではない。
- 一方 `last_tick` は status row の更新 tick なので、`first_tick == last_tick` は「初回以降の本人ステータス再取得が監査レコードへ反映されていない」ことを意味する。キャンプ解消を示すものではないが、13-8現在もキャンプであることの直接証拠にもならない。
- post-month 処理は camp row が 600 tick 以上古い場合に再取得対象へ入れる設計で、`CAMP_ROW_STALE_TICKS = 600`、実際の stale 判定は `tick - observed >= 600`（`src/docich/hanjuku/flows/post_month_status.py:99`, 同:482-489）。この issue では月次監査の観測 tick は 101412 で、99872 から 1540 tick 経過しており、post-month の基準では再確認対象になりうる。
- ただし month_audit は月替わりを検出した直後の同じ観測で `_track_camp_abandon` まで実行する（`src/docich/hanjuku/month_audit.py:4763-4781`）。13-8の月次 scan がキッシュを再読する前に、前月から持ち越された cached row で発火しうる。実際に13-7内で再読機会があったか、scan が他の出撃処理へ譲られたか、本人が途中で帰還して再キャンプしたかは、ローテーション済みログなしには分からない。

### (c) キッシュの野営が「放置」か

- ch6 の boss navigation label は `ボス` で、`is_boss_castle` は boss label または ch4 四季王城だけを boss とみなす（`src/docich/hanjuku_chart.py:509-512`, 同:1463-1464）。
- `バビラリー` は ch6 の通常城名の一覧に現れる城で、boss label ではない（`src/docich/hanjuku_chart.py:477-479`）。したがって `_boss_camp_holds_siege` は成立せず、boss包囲免除・boss_move の対象ではない。
- post-month の `_tasks` は、boss免除に入らない `location == 'camp'` の将軍を `{'kind': 'recall'}` へ積む（`src/docich/hanjuku/flows/post_month_status.py:241-283`）。HP 26/26・スーパーエッグ所持・broken false は boss siege の成立条件や boss_move readiness の評価では意味を持つが、`バビラリー` が boss ではないため recall 免除の根拠にならない。
- したがって、キッシュが実際に3ヶ月キャンプのままなら、設計上は通常 recall 対象であり「意図した放置」ではない。
- ただし `flow.recall_verification: stage=await_dispatch / status=arrival_unconfirmed / steps=6` は、recall A が送信された後に受理/到着確認が取れなかった終端を示唆する（status 選択は `src/docich/hanjuku/flows/recall.py:2976-3043`）。一方で month_audit の `_summarize_flow` は `recall_verification` を汎用 dict として stage/status/steps 等だけ投影し、general/goal/target を落とす（`src/docich/hanjuku/month_audit.py:579-619`）。このため、それがキッシュの recall かどうかを issue 本文から証明できない。

### roster_resident_confirmed について

直前決定の `roster_resident_confirmed` は、chart step `A:ebf09258:M5a3f19`、対象 `グルーポフ` の将軍一覧読みに紐づく。コード上も `_remember_residents` は「読んだ城の roster に居た将軍」をその城の在城へ更新する処理であり、キッシュ個人を指す決定ではない（`src/docich/hanjuku/strategy/routes.py:299-327`）。

しかも、もしキッシュがそのグルーポフ roster に居たなら、同処理でキッシュの row は `location='castle'` に更新され、月次監査は camp row を読まなかったはずである。逆に後で再キャンプしたなら row tick は更新され、`last_tick` は 99872 より新しくなる可能性が高い。実際には camp のまま `last_tick=99872` なので、この roster_resident_confirmed はキッシュの帰還/再キャンプを示す証拠ではなく、少なくともキッシュの野営とは別件として扱うべきである。

## #5815 / #5816 との異同

- #5815（ピオーネ）: 同じく `months=3` だが、城候補は ch4 boss site `四季王城(北西)`。現行設計では boss site camp は `months <= 3` の間は包囲免除側なので、ちょうど3ヶ月で recall しないこと自体は設計どおりになりうる。それでも boss_move が実際に開始・送信・受理されたかは flow 投影が general/goal を残さず判定不能、として (d)。キッシュは `バビラリー` で boss site ではないため、この免除根拠は適用できない点が異なる。
- #5816（タピオカ）: `months=3`、城候補は通常城 `ビクトリア` で、キッシュと同じく boss免除に入らない構造。検証結論は、通常 recall のどの段階で失敗したかを本文だけでは確定できないこと、`camp_status_seen` が初回 tick を保持するため継続月数にも過大計数の余地があることから (d)。
- #5865 は #5816 に構造が近いが、`first_tick == last_tick` である分だけ再観測証拠がさらに薄い。#5815/#5816 は first/last が異なっていた（例: タピオカ 56866→58251）のに対し、キッシュは 99872→99872 で、13-8時点の継続キャンプを直接支える再観測が監査レコードにない。

## 未決の点

- sha256 の数値一致は、`python3` 実行却下のため未計算。式と入力値は上記のとおり。
- キッシュが13-7/13-8に実際にキャンプし続けたか、一度帰還して再キャンプしたか、cached row が残っただけかは、ローテーション済み decision log なしでは判定できない。
- `flow.recall_verification` の対象将軍・目的地は投影されていないため、キッシュ本人の recall 失敗かどうかは判定できない。
- 13-7の post-month scan がキッシュを再読する機会を持ったか、sortie 優先や scan yield で未処理だったかは本文だけでは分からない。
