# VERIFY-5849

対象: azumag/docich#5849「[半熟英雄] ボス突入直後の画面を読めないまま既定Aを連打し、卵を使わず終わる(ch5 アテナ)」

検証範囲: read-only。公開 GitHub ページとこの worktree の現行コードのみ。本番 decision log はローテーション済みで参照していない。`DOCICH_HANDOFF_PATH` の確認が許可されなかったため非公開 handoff 正本は未読扱いとし、その内容には依存していない。コード修正・commit・push・PR 化・gh 実行はしていない。

## 結論

**(d) 判定不能**

ただし、判定不能なのは「アテナの事案の原因」である。現行コード上は、ボス突入直後で `mem['battle']` がまだ無い間、既存の召喚戦保護が効かず、読めない/表示途中の画面へ generic な既定 A が入りうる経路は確認できる。この経路は観測上の盲点を伴うが、現時点の証拠では、それがアテナの事案で実際にコマンド欄の「こうげき」を確定したとは言えない。実画面が残っておらず、メニューへ到達しなかった原因が (1) 先行 A の確定、(2) reader の分類漏れ、(3) メニュー自体へ進まない早期終了、のどれだったかを切り分けられない。

## ハッシュ再計算

不要。本件は月次監査の自動起票ではなく owner 観測の手動起票で、issue 本文に fingerprint / occurrence が無い。再計算対象の値が存在しないため実施していない。

## 公開 GitHub ページで確認した状態

- issue #5849 本文だけでなく owner コメントも確認した。
  - 最初の「A 連打を止める」提案は owner 自身が一部訂正している。unknown/text での A の大半は会話・イベント送りであり、「読めない画面で A がコマンドを確定した」ことは当時未確認。
  - 後続コメントでは、ボス戦では戦闘メッセージも `dialogue` に分類されるため phase 集計では区別できず、ブカティーニ戦ではコマンド欄が配信に見える時刻にログが `text`/A だったことが確認された。ただし「滑り込むコマンド欄へ A が届いた」仮説は未実証で、完全に出た白い卵行を reader が読めるかも未確認と明記されている。
- PR #5848 は確認時点で **Open**、main 未反映。
  - gameplay 側の変更は `egg_battle_step` に入った後の補強であり、ボス戦では卵使用を優先し、`screen.menu_cursor` があるときは実カーソルを見て「たまごをつかう」へ移動する。
  - audit 側の追加として `boss_entry_eggs_unused`、`blind_a_streak`、ボス窓中の text/unknown フレーム保存がある。
  - PR 本文・レビューにも「`egg_battle_step` に一度も入っていないアテナ型は gameplay 修正では直らない」「本 PR はアテナの負けが直ったとは言えない」とある。
- この worktree の現行 main 相当コードは `BOT_VERSION = hanjuku-chart-v1614-boss-last-general-escape` であり、`boss_entry_eggs_unused` / `blind_a_streak` / v1615 は存在しない。

## 現行 main の経路

### 1. ボス突入文は A で閉じるが `mem['battle']` は作らない

`boss_attack_started` は parser がボス突入文の完全一致で判定する（`src/docich/hanjuku/os_layer/screen.py` 1573-1574）。orchestrator は `attack_started` / `defense_started` / `boss_attack_started` / `field_encounter_started` を `battle_flow.message_step` へ送る（`src/docich/hanjuku/orchestrator.py` 2548-2549）。

`message_step` は一致したボス注文なら `attack_observed` を記録し、plan 側の `attack` に `entry_evidence='measured_boss_entry'` を保存して A を返す（`src/docich/hanjuku/flows/battle.py` 2457-2510）。ここでは `mem['battle']` を作成しない。実際、boss 戦では ally panel が読めず battle record が残らないことは既知として `note_boss_monster_hp` のコメントにもある（`src/docich/hanjuku/flows/battle_menus.py` 2581-2588）。

### 2. `house_deferred_sortie` は A の送信者ではない

house flow は launch-priority 中、家来・状態探索を見送って `house_deferred_sortie` を記録し、`None` を返す（`src/docich/hanjuku/flows/house.py` 1471-1478。`house_` prefix は同ファイル 357-361 の wrapper）。これは housekeeping が画面を所有しないという意思表示であり、A を送る処理ではない。

`active_sortie_launch_priority` は現行コードでは、launch probe が live sortie に対応する間・plan active・sortie attempt・departure reservation のいずれかで実際に発射処理中のときだけ step を返し、terminal や中断済みなら latch を外す（`src/docich/hanjuku/strategy/orders.py` 1152-1198）。#5844 の検証結論でも、この latch は機能しており #5812 型の欠陥ではないとされている。

したがって本件の `house_deferred_sortie` は「house が入力を抑止した/選んだ」のではなく、「house が手を引いた後、generic fallback まで落ちた」ことを意味するにすぎない。launch-priority latch と卵メニュー未到達の直接の因果は現行コードからは読めない。

### 3. house 等が `None` を返すと generic な既定入力が入る

orchestrator は全 owner が decline した場合に `legacy_actions` を呼ぶ（`src/docich/hanjuku/orchestrator.py` 2621-2622）。`legacy_actions` は scripted scenes / battle prompts / dark cutscenes に対し最後に無条件で A を返し、phase `field` / `field_menu` / `battle` では一旦 no input を返す（同 1672-1679）。その後、no-input streak が上限を超えた場合の `no_input_fallback` でも phase 別既定入力が入る（同 2904-2957）。

このため、`mem['battle']` がまだ作られないボス突入直後の unknown/text が誰にも所有されないと、phase によっては即時に、または有限の待機後に generic A が送信される。アテナのログに `house_deferred_sortie` と `situation_held` しか無かったのは、generic A 自体には専用の戦略レコードが無く、その観測で残った文脈レコードが house deferral だったためと読める。`no_input_fallback` のコメントにも、機械的な追加入力では既存の hold 説明レコードを input context として残すとある（`src/docich/hanjuku/orchestrator.py` 2949-2956）。

### 4. 既存の召喚戦保護はボス突入直後の blind spot をカバーしない

現行コードには類似問題への保護が既にある。

- `summon_dialogue_pace` は、召喚戦の会話が自動で進むため、同じページが複数回続いたときだけ A を送り、最後のページで決めた A が次のコマンド/技欄へ滑り込まないようにする（`src/docich/hanjuku/flows/battle_menus.py` 1122-1160）。
- `monster_menu_pending_step` は表示途中の技・コマンド欄で A を止める（同 1095-1108）。
- `battle_draw_hold_step` は、battle menu 等の直後の unknown で generic A を最大限保留する（`src/docich/hanjuku/orchestrator.py` 1585-1622）。
- `overtaken_confirm` は、text/unknown で決めた単一 A の送信前に最新 capture が `event` phase へ変わっていたら、その A を送らず `confirm_overtaken` を記録する（`brains/hanjuku/bot.py` 533-543, 830-840）。

しかし最初の 3 つは実質 `mem['battle']` または battle/menu 系の screen kind を前提にする。アテナ型では `mem['battle']` が作られないため、`boss_attack_started` 直後の text/unknown ではこれらが効かない。`overtaken_confirm` は存在するが、単一 A かつ最新 capture が読め、decided phase が `event` 以外で fresh phase が `event` の場合だけの best-effort ガードであり、ボス窓でコマンド欄を読むまで待つ状態機械ではない。アテナの観測で発火したかどうかも記録からは判断できない。

### 5. `egg_battle_menu` に到達すれば現行コードでも卵使用経路はあるが、到達前は無い

parser は complete な三行（こうげき/もうこうげき/たまごをつかう）や、卵なしで灰色行が OCR から落ちた variant を `egg_battle_menu` と読む規則を持つ（`src/docich/hanjuku/os_layer/screen.py` 1549-1557）。orchestrator は `egg_battle_menu` または既存 `mem['egg_battle']` 下の text を `egg_battle_step` へ送る（`src/docich/hanjuku/orchestrator.py` 2540-2541）。

現行 `egg_battle_step` は卵使用を選ぶと最終的に「たまごをつかう」へ進むが、hand/cursor が読めない通常卵戦箱では `down × 2 → A` の固定列に fallback する（`src/docich/hanjuku/flows/battle_menus.py` 3723-3746）。PR #5848 が直すのはこの到達後の部分である。アテナ型では `egg_battle_menu` として一度も読めていないので、この差分は原因経路に効かない。

## ピスタチオ・マンゴスチンとの差

ピスタチオとマンゴスチンは `egg_battle_menu` に到達したが、卵行は灰色で `house_egg_seen` は `egg: None` だった。これは少なくとも一部の卵なし/灰色行メニューが現行 parser で `egg_battle_menu` になりうることを示す。

一方、卵保有かどうかはメニューへ入る dispatch 条件ではない。`egg_battle_menu` と読めれば同じ owner に入り、卵が無い場合は `empty_egg` / 灰色行で attack fallback になる。したがって両者の差は「卵を持っていたのでメニューに入れない設計」ではなく、観測タイミング・画面遷移・reader 分類の差である可能性が高い。ただしアテナで完全に出た白い卵行を reader が読めたかは実フレームが無く未確認であり、この点も判定不能要素である。

## 関連 issue / PR との切り分け

- #5844: launch-priority latch は機能しており、`house_deferred_sortie` 自体は設計どおりの譲渡だったと検証済み。本件でも latch は直接 A を送らず、generic fallback の文脈を作るだけなので、#5844 系の latch 欠陥とは切り分ける。
- #5846 / PR #5852: 月末延期の砦しゅつげきを同月 requeue する実欠陥とその修正であり、同ランの時間消費には関係しうるが、ボス戦コマンド欄の読取・A 到達経路とは別。アテナの卵メニュー未到達を説明する直接証拠は無い。
- #5847: 野営放置は (d) 判定不能。リーキの siege camp は同ランの背景だが、本件のボス戦画面遷移とは独立。
- #5843: camp recall unconfirmed は同じ月次環境の割り込み要因だが、アテナ突入後の text/unknown と卵メニュー未到達を直接説明しない。

## issue 提案への評価

### 提案(1): unknown/text で既定 A を連打せず、コマンド欄を読めるまで待つ

**そのまま実装すべきではない。** owner の訂正どおり、unknown/text の A の多くは会話送りで、止めると進行が詰まる。現行コードにも `overtaken_confirm`、pending menu hold、summon dialogue pacing があるが、ボス突入直後の `mem['battle']` なし領域はカバー外という確認済みの gap はある。

実装するなら、owner の後続案にあるような「ボス窓限定で、画面が変化中なら 1 観測だけ保留し、同じ画面が続けば A を送る。上限付き」という形が候補になる。ただし先に実フレームで、完全に出た白い卵行が `egg_battle_menu` として読めるか、滑り込み frame を pending 系として識別できるかを確認すべきである。現時点では因果未実証のまま入力を変える根拠は不足している。

### 提案(2): `boss_entry_eggs_unused` による監査

**方向は適切で、PR #5848 でほぼカバー済み（ただし未マージ）。** 現行 main の `_battle_resource_event` は `battle_result(loss)` または retreat 系 decision を入口にするため（`src/docich/hanjuku/month_audit.py` 1494-1512）、アテナ型のように `battle_start` / `battle_result` が無い戦闘は検出できない。現行 main にも `_boss_entry_evidence` はあるが、それは boss 月次 zero 監査で突入後の戦闘パネル移行を 120 秒だけ待つ用途であり（同 713-762, 799-802）、卵保有や卵未使用を追跡する監査ではない。PR #5848 は boss `attack_observed` を起点に卵保有将軍を追跡し、召喚の決定なしに窓が終わったことを起票する設計で、この盲点を狙っている。

特に有用なのは `blind_a_streak` とボス窓中の text/unknown フレーム保存であり、本件で欠けていた「実画面」「A がどこに届いたか」「reader が白い卵行を読めるか」の一次証拠を次回に残せる。ただしこれは検出・診断であって gameplay の修正ではない。`summon_dialogue_paced` を卵使用の終了条件に含める点は要注意で、敵召喚シーンでも発火しうるため自軍の卵使用と厳密には同義でない可能性がある。終了条件が実際の自軍卵使用を表すかは、マージ後の実ログで確認する必要がある。

## 未決の点

1. アテナ突入後の unknown/text が何の画面だったか。フレームが無いため不明。
2. A がコマンド欄の「こうげき」を確定したのか、単に戦闘メッセージを送っただけか。現時点では実証できない。
3. 完全に出た白い「たまごをつかう」行を現行 parser が `egg_battle_menu` と読めるか。合成上は規則があるが、本件の実画面での確認は無い。
4. アテナが HP0 になったか、別の理由で戦闘が unclassified に終わったか。記録上は不明。
5. 突入約 88 秒後のリーキ対アテナ戦との関係。現行コードと issue 本文だけでは結び付けられない。

## 最終判定の整理

- 確認済み: 現行 main では boss entry 後に `mem['battle']` が無いまま generic A が入りうる。既存の召喚戦保護はこの入口をカバーしていない。監査も `battle_start/result` 前提でアテナ型を拾えない。
- 確認済み: `house_deferred_sortie` は housekeeping の譲渡レコードであり、A 連打の直接の送出処理ではない。#5844 の latch 問題とは別。
- 未確認: その generic A が実際にメニューの「こうげき」を確定し、アテナが卵を使えなかった原因だったか。

したがって事案の原因分類は **(d) 判定不能**。ただし、次回事案を判定可能にする診断強化（PR #5848 の audit / frame 保存）は必要であり、入力挙動の変更は実フレームによる再現確認後に限定して検討すべきである。
