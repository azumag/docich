# VERIFY-5951 — [半熟英雄] 築城可能なまま月一終了: ch7 18-8

## 結論

**(c) 誤検知 — 少なくとも当時の native 築城一覧では、マンシーは増築可能な行として存在しなかった**

資金条件だけなら増築可能だった。所持金 9853、必要残し 30 に対し、実装コメント上の築城費は `20 - 将軍の内政` で最大 20G なので、上限で見ても 9853 - 20 = 9833 >= 30 である。しかし、19 scroll の往復走査ではマンシー行が一度も現れず、カーソル遷移・4行窓の内容・deterministic tile reader の性質を併せると、**マンシー行が実際に表示されていたのに読み落とした説は構造的にほぼ説明できない**。したがって、通常 UI で選択・増築できる状態ではなかったと判断する。

直接の diag frame は残っていないため、ピクセルを目視で再確認したわけではない。また下端での3連続 stalled を入力抜けと見なす反証可能性は論理上は残る。それでも、1行ずつずれる4行窓・reverse probe・frame hash を併せた決定ログ側の構造的証拠は誤検知を強く支持するため、判定不能とはしなかった。native 一覧順が固定 canonical 順かどうかは scanner の end 判定設計には関係するが、後述のとおり本件の行不在推論は観測された窓遷移自体から立つ。失陥・所有状態の stale・その他のゲーム側理由のどれで行が無かったかまでは確定しない。

また、scan の打ち切り自体は実装どおりの fail-closed であり、19 は任意の回数上限ではない。本件の直接問題は scanner が設計を外れたことではなく、**行未確認の候補を内部状態だけで buildable とみなし、high confidence の `chikujou_available_at_end` にした監査側の証拠評価**である。ただし end 判定が hard-code された端行に依存する設計上の弱点は別途残る。

## 検証範囲と制約

- 対象ラン: `g1373-b4c4126f` / generation 1373 / `hanjuku-chart-v1651-sortie-lifecycle-enum`
- 対象月: ch7 `18-8`
- 対象キー: fingerprint `a8f7e626304eab2a` / occurrence `887aea688fdb7166fd43` / month key `a8f7e626304eab2a/18-8/160999`
- 証拠ファイル:
  - `/home/hatch/work/evidence-5951/month_audit.jsonl`
  - `/home/hatch/work/evidence-5951/decisions-5951.jsonl`
- 本検証は read-only。git の fetch / rebase / commit / push / gh は実行していない。
- Python 実行および一部 shell コマンドは環境側で拒否されたため、ハッシュ再計算・テスト実行・jq 等による長い JSON 行の追加抽出は行えなかった。以下は read tool / 検索 tool で読めた証拠行と現行ソースの照合である。
- `DOCICH_HANDOFF_PATH` は未設定で、正本 handoff は読めなかった。AGENTS.md に従い未読と明記する。
- 外部攻略ページの fetch は拒否された。費用判定は実装コメントにある上限 20G で行い、外部ページ本文には依存しない。最終的な行不在判断にも外部情報は使っていない。

## fingerprint / occurrence の照合

現行 `src/docich/hanjuku/month_audit.py` の実装は次のとおり。

### fingerprint

`_fingerprint(chapter, kind, signals)` は次の文字列を UTF-8 で SHA-256 に入れ、hex digest の先頭16文字を返す（`month_audit.py` L4100-L4102）。

```text
{chapter}|{kind}|{'+'.join(signals)}
```

chikujou incident builder は `_fingerprint(mem.get('chapter'), kind, [kind])` を呼ぶ（`month_audit.py` L2831）。したがって本件の入力は次の1文字列だけになる。

```text
7|chikujou_available_at_end|chikujou_available_at_end
```

期待 fingerprint は `a8f7e626304eab2a`。Python 実行が拒否されたため SHA-256 の再計算そのものは**未実施**だが、実装上の入力式・入力値・出力長16の形式は一致する。

### occurrence / incident id

incident id は次の文字列の SHA-256 hex digest 先頭20文字である（`month_audit.py` L2827-L2829）。

```text
{runtime_id}|{generation}|{kind}|{event.month}|{chapter}
```

本件では次の入力になる。

```text
g1373-b4c4126f|1373|chikujou_available_at_end|18-8|7
```

期待 occurrence は `887aea688fdb7166fd43`。こちらも再計算は**未実施**だが、式・入力・出力長20の形式は一致する。

### month key

月単位キーは `(fingerprint, month, month_summary.first_tick)` から作り、文字列 marker では `fingerprint/month/first_tick` とする（`month_audit.py` L4105-L4129）。提示された key は `a8f7e626304eab2a/18-8/160999` であり、decision log でも step 160999 が当月の最初の `month_seen` なので、構造上は整合する。`month_audit.jsonl` が1行の巨大 JSON で jq 等が使えなかったため、audit record 内の `month_summary.first_tick` そのものは独立抽出できていない。

## 決定ログから再構築した時系列

時刻は evidence の epoch 秒を併記する。

| step | at | 出来事 |
|---:|---:|---|
| 160999 | 1795992238.884 | `month_seen`: 月 `18-8`、金 9999 |
| 161014 | 1795992262.351 | `month_extras_plan` / `month_plan`。deviation `chart_month_uncovered`。この月の購入計画はなく、兵士補充 37 のみ |
| 161017-161071 | — | 卵・雇用・コンサート系の月次 subflow。文中の金表示は 9999 から 9949、9896 へ下がる |
| 161092 | 1795992433.813 | `month_sub_open` ちくじょう。金 9853、reserve 30、理由は残金を残して未増築の所有城の防衛を上げる |
| 161094 | 1795992436.986 | 初回の築城一覧。visible = アルマムーン/ベンゴディ/レオナール/ロキュータ。4城ともレベル5として `chikujou_max_level_seen`。missing = リデンブロック/マンシー/フィロメラ。scroll 1、down |
| 161095-161097 | 1795992438-2441 | scroll 2-4。同じ4行の中でカーソルがベンゴディ→レオナール→ロキュータへ進む |
| 161098 | 1795992442.973 | scroll 5。visible = ベンゴディ/レオナール/ロキュータ/リデンブロック。リデンブロックを direct にレベル5確認。missing = マンシー/フィロメラ |
| 161099 | 1795992444.385 | scroll 6。visible = レオナール/ロキュータ/リデンブロック/フィロメラ。フィロメラを direct にレベル5確認。missing = マンシーのみ |
| 161100-161102 | 1795992445-2448 | scroll 7-9。visible 不変、selected はフィロメラのまま、stalled 1→3。下方向へ押しているが動かない |
| 161103 | 1795992450.370 | scroll 10。下方向端で reverse probe up を計画。この観測値自体はまだ selected フィロメラ |
| 161104-161107 | 1795992451-2456 | scroll 11-14。probe 後は selected リデンブロックへ移っており、上方向へ リデンブロック→ロキュータ→レオナール→ベンゴディ と戻る |
| 161108-161111 | 1795992458-2462 | scroll 15-18。scroll 15 で selected アルマムーンへ到達し、その後の up は stalled 1→3 |
| 161112 | 1795992463.956 | scroll 19。上方向端で reverse probe down を計画。この観測値自体はまだ selected アルマムーン |
| 161113 | 1795992465.621 | `chikujou_held`: `castle_scan_exhausted`。probe 後の観測では selected ベンゴディ。「築城一覧を端まで往復しても未試行候補行を確認できないため、城を推測して確定せず戻る」 |
| 161115 | 1795992468.597 | `chikujou` declined / `chikujou_skip_after_hold` / `month_done`。金は 9853 のまま、増築支払いなし。月開始金 9999、終了金 9853 |
| 161120 | 1795992475.400 | 次の月確認へ進む |

## 3つの確認項目

### (1) マンシーは実際に増築可能だったか

**資金面: yes。native 一覧行: no と判断。レベル: unknown。総合: 増築可能ではなかったと判断する。**

資金面は明確に足りている。

- 直前の月次処理後の所持金は 9853。
- 必要残しは 30。
- `_chikujou_affordable` 自体は `gold >= reserve + 1` だけを見て、実費用は quote で確認する設計である。ただし同じコメントは費用式 `20 - 将軍の内政` と上限 20G を明示している（`strategy/economy.py` L1651-L1661）。
- したがって上限 20G で見ても 9853 - 20 = 9833 であり、30 を残しても十分すぎるほど余る。
- 外部攻略情報上の個別費用までは使わない。上限 20G でも足りる以上、結論には不要である。

内部状態上もマンシーは候補だった。

- 月次計画時の `recruit_batch_planned` / `recruit_priority_plan` は、garrison を `マンシー:[シフォン]` と示す。同じ記録ではフィロメラにもカシスがいる。
- `chikujou_skip_after_hold` の candidates にはアルマムーン、ベンゴディ、レオナール、ロキュータ、リデンブロック、マンシー、フィロメラの7城が入る。
- `_chikujou_candidates` は `captured` に home を足した所有集合を使い、garrison が空なら除外する（`strategy/economy.py` L1745-L1756）。したがってマンシーは少なくとも policy の世界状態では「所有・駐留あり」だった。

しかし direct observation はない。

- 19 scroll 中、マンシーは `visible` に一度も出ない。
- `chikujou_max_level_seen` にもマンシーはない。
- したがってマンシーがレベル5未満だったかは分からない。「maxed に入っていない」ことは、レベル5未満の証拠ではなく、単に未観測である。

レベルが未知でも、後述のとおり native 一覧行自体が無かったと判断できるため、通常 UI で増築可能だったとは言えない。

### (2) 19回 scroll で端まで往復したのにマンシー行を確認できなかったのは、検出失敗か、仕様どおりの探索限界か

**単純な行読み落としではなく、実装どおりの走査・hard boundary 判定・fail-closed だった。19 は任意上限ではない。** ただし実装の end 判定は reverse probe 成功ではなく hard-code された端行に依存するため、「実装が end と見なした」こと自体は native の物理末端の独立証明ではない。

実装上の scan 設計は次のとおり。

- ch7 の通常城順は `CASTLE_NAMES` 上、アルマムーン、ベンゴディ、レオナール、ロキュータ、リデンブロック、マンシー、プルートー、ハシオクラム、フィロメラ（`hanjuku_chart.py` L484-L486）。
- ただし `CASTLE_NAMES` を全章で native 一覧順とみなすことはできない。実物フレーム `tests/fixtures/hanjuku/g684-chikujou-four-rows.png` の ch1 一覧はアルマムーン/ナキューメラ/キカンドン/ジョンリギで、`CASTLE_NAMES[1]` のキカンドン/ナキューメラ順とは違う。テストもこの fixture 順を「canonical ch1 rows」と呼ぶ（`tests/test_hanjuku_chikujou_scroll.py` L13-L15, L122）。したがって、hard-code された端行は検証済みの native 仕様ではなく、別途実測が必要な設計上の前提である。
- 本検証では、この表順を行不在の主証拠には使わない。後述するとおり、観測された4行窓の1行ずつのずれとカーソル停滞から直接判断する。
- 実装の前提では、native の築城一覧は所有城だけを出す4行窓であり、未所有城は行自体がない。
- scanner は missing candidate の catalog 位置を見て上下方向を選ぶが、4行窓が catalog の連続 slice とは限らないため、visible 内側に missing がある場合は catalog 位置だけで方向を確定しない（`flows/month.py` L1446-L1485）。
- 下方向の end は、cursor が最下行かつ hard-code された「最後の通常城フィロメラ」で `MENU_NAV_PRESS_LIMIT` 回 stalled した時点で立つ（`flows/month.py` L1505-L1524, L1717-L1725）。**reverse probe が動いたことを end 確定の条件にはしていない。** probe は逆方向入力まで死んでいるかを見て、必要なら入力回復待ちへ入るためのもので、フィロメラより下に行がないことの独立証明ではない。
- 上方向も同様に、先頭通常城アルマムーンでの stalled を hard boundary として扱う。
- 両端確定後に missing だけが残れば `castle_scan_exhausted` で fail-closed に戻る（`flows/month.py` L1578-L1735）。

本件のログはこの設計どおりに見える。

1. 最初はアルマムーン側から下へ進み、リデンブロック、フィロメラを visible に取り込んだ。
2. フィロメラを最下行にしたまま down が3度動かず、hard boundary に一致したため `end_down` が立ち、up probe を計画した。次の観測ではリデンブロックへ戻っていたので、少なくとも逆方向入力は効いていた。ただし実装上、この probe の成功が `end_down` を事後確認するわけではない。
3. そのまま上へロキュータ、レオナール、ベンゴディ、アルマムーンと戻った。
4. アルマムーンを先頭にしたまま up が3度動かず、`end_up` が立って down probe を計画した。hold 時の観測ではベンゴディへ動いていた。
5. この時点で missing はマンシーだけなので、推測選択せず保留した。

19という回数は任意の探索上限ではない。実際には往復完了までの観測回数であり、`CHIKUJOU_SUB_LIMIT=64` にも達していない。

#### なぜ「マンシー行を読み落とした」説を取らないか

この点が本検証の核心である。diag frame はないが、次の構造的証拠が強い。

1. **テキスト読みは統計的 OCR ではない。** `font.py` は 8x8 tile を measured glyph bitmap と厳密一致させ、unknown tile は推測せず `UNKNOWN` にすると明記している（`os_layer/font.py` L1-L6）。unknown tile は span を分断する（同 L59-L74）。そのため、マンシーが別の長い既知名「フィロメラ」へ繰り返し誤変換される余地はほぼない。仮にマンシー行が観測済みの4行窓内にあったのに読めなければ、4行とも既知名という不変条件は崩れ、`castle_list_unread` 系に落ちるはずである。実際には各観測で4行とも既知名だった。
2. **観測された窓遷移そのものが、6城の物理的な連続順を示す。** scroll 5 は visible [ベンゴディ,レオナール,ロキュータ,リデンブロック]、selected は最下行リデンブロック。次の scroll 6 は visible [レオナール,ロキュータ,リデンブロック,フィロメラ]、selected は最下行フィロメラである。4行窓が1行ずつずれた以上、少なくともこの区間の行順は ベンゴディ→レオナール→ロキュータ→リデンブロック→フィロメラ であり、マンシーがこの間に挿入されていたならいずれかの窓に見えたはずである。この推論には `CASTLE_NAMES` の順を使っていない。
3. **したがって、マンシーが存在するとすればフィロメラより下にしか入らない。** ところがフィロメラを最下行にした状態で down は3度ともカーソル/窓を動かさなかった。それまでの down は1回1行で効き、後続の up も1行ずつ効いている。行が下にあった説を取るには、ちょうど境界の down だけが3連続で入力抜けしたという特殊仮定が必要になる。
4. **reverse probe と frame hash は、入力系全体が死んでいた説は弱めるが、down だけの入力抜けは排除しない。** フィロメラからの up はリデンブロックへ戻り、その後もロキュータ→レオナール→ベンゴディ→アルマムーンと1行ずつ動いた。top での reverse probe 後、`chikujou_held` は selected ベンゴディで、frame hash は scroll 2 のベンゴディ選択時と同じ `452febe...` である。したがって観測系列全体は、down が物理的な下端で効かなかった場合により自然に説明できる一方、reverse probe は下端そのものの独立証明ではない。
5. **canonical 順の不確かさは end 判定の設計上の弱点だが、本件の行不在推論を覆さない。** 仮に native 一覧が取得順でフィロメラの次にマンシーが来るとしても、(2) の窓遷移からマンシーはフィロメラより下に限定され、(3) の下端停滞が同じ問題に残る。canonical 順が正しければマンシーはリデンブロックとフィロメラの間に来るため、さらに直接矛盾する。

したがって、マンシー行は native 一覧に物理的になかったと判断する。画像を直接見ていない留保は残るが、少なくとも「strict row validation/OCR が既知名を別既知名へ誤読した」という単純な検出失敗ではない。

### (3) 最終画面の4城レベル5表示と、フィロメラ・リデンブロックのレベル5確認は整合するか

**整合する。**

`chikujou_max_level_seen` は3回ある。

1. step 161094: アルマムーン、ベンゴディ、レオナール、ロキュータがレベル5。
2. step 161098: リデンブロックがレベル5。
3. step 161099: フィロメラがレベル5。

最終画面テキストは次のとおり。

```text
ルマムーン5ベンゴディ5レオナール5ロキュータ5これいじょうのぞうちくはできませんぞ!!どのしろをぞうちくなさいますか?
```

`ルマムーン` は先頭の `ア` が欠けた表示/テキスト化上の欠損と読むのが自然で、実質的にはアルマムーン5、ベンゴディ5、レオナール5、ロキュータ5である。これは step 161094 の direct observation と一致する。

リデンブロックとフィロメラは最終的な上端4行には出ていないが、scroll 5/6 で別途レベル5が direct observation されている。さらに `_chikujou_rows_tried` は、当月に選択しなくても direct にレベル5が見えた城を `tried` へ追加する（`flows/month.py` L2095-L2104）。そのため `tried` が6城でも、実際に6城を選んで支払い失敗した意味ではない。最終画面と `tried` の内容に矛盾はない。

## 分類の整理

### (a) 実欠陥ではないと判断する理由

本件の直接原因としての実欠陥とは判断しない。築城 scanner の終了動作は記録上は設計どおりで、マンシー行の読み落としを示す構造的証拠はない。逆に、行が存在した場合に期待される4行窓・カーソル位置とは単純には合わず、境界だけで3連続入力抜けが起きた等の追加仮定が要る。したがって「増築可能な候補を bot が逃した」という issue 本文の主張は、この evidence では成立しない。ただし `CASTLE_NAMES` と native canonical 順の食い違いが別章に残る以上、end 判定の表自体は別途検証すべきである。

### (b) 設計どおりとだけはしない理由

scan の fail-closed 自体は設計どおりだが、監査が high confidence で「増築可能だった」と起票した点までは正当化しない。`castle_scan_exhausted` は行未確認を明示しており、buildable candidate の存在を内部状態だけで high confidence にするのは証拠不足である。

### (c) 誤検知とする理由

native 一覧にマンシー行が無かった以上、当時の通常 UI ではマンシーを選択して増築できなかった。資金があったことと、policy の `captured` / `garrison` が候補を残していたことは事実だが、それは実際の buildable 状態ではなく内部状態の食い違いである。よって本件は監査の誤検知と判断する。

### (d) 判定不能としない理由 / 残る限定

diag frame がなく、ピクセル目視での独立確認はできない。しかし deterministic tile reader、4行窓の連続性、1行ずつのカーソル遷移、reverse probe の frame hash まで併せると、マンシー行が存在したのに見えなかった説には追加の特殊仮定が必要である。構造的証拠は誤検知を支持するのに十分と判断した。

一方、**なぜ内部状態がマンシーを所有・駐留ありと思っていたのか**は未確定である。失陥後の stale state、roster/garrison 更新漏れ、または別の状態遷移バグがあり得るが、今回の evidence だけでは特定できない。

## 実装上の観察 / follow-up 候補

今回の結論は「scanner が設計を外れた」ではなく、「監査が内部状態を過度に信用した」である。follow-up としては次が妥当である。

1. `castle_scan_exhausted` で終わり、対象候補行が一度も direct observation されていない場合は、`chikujou_available_at_end` を high confidence にしない。現行の downgrade 条件は hold・menu unreadable・affordability unverified・reserve skip であり、scan exhausted は明示的に medium へ落とされていない（`month_audit.py` L2749-L2764）。
2. 内部状態の `captured` / `garrison` と、native 築城一覧の行不在が矛盾した場合は、その矛盾自体を別 signal として残す。
3. 可能なら end-to-end scan 後の terminal diagnostic に、最終 frame だけでなく下方向端・上方向端の代表 frame hash / image link を残し、後続検証で「行が本当になかったか」を再判定できるようにする。
4. ownership tracking 側では、築城一覧に出ない所有城を失陥候補として扱うかどうかを別途検証する。今回だけでは失陥が実際に起きた証拠はない。
5. scanner の end 判定に使う城順を、chart 用の `CASTLE_NAMES` ではなく native canonical 順の実測表として分離し、少なくとも ch1 fixture の順不一致を解消する。また end flag を stalled 時点で立てるのではなく、reverse probe で入力生存を確認した後に本来方向へ再試行し、それでも動かない場合だけ確定する形を検討する。本件の結論は窓遷移から直接立てたためこの表問題が原因とは断定しないが、同種の scan exhausted を再発させる設計上の弱点である。

## 最終判定

**(c) 誤検知**

- 資金は十分あった。
- マンシーは内部状態上は staffed candidate だった。
- しかし native 一覧での direct observation はなく、レベルも未確認。
- 4行窓とカーソル遷移は、マンシー行が物理的に存在しない場合と自然に整合する。存在した場合は、境界だけで down が3連続入力抜けした等の追加仮定が必要である。
- 19 scroll の打ち切りは設計どおりの fail-closed であり、任意上限ではない。
- 最終画面のレベル5表示は既存 direct observations と整合する。
- high confidence 起票は根拠不足であり、scan-exhausted 時の confidence downgrade または矛盾 signal の記録を検討すべきである。
