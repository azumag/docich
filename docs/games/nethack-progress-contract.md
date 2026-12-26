# NetHack 本番の行動・待機契約 (#490)

この変更は `ec3fce3`（#758）を基点とする実装で、本番適用・実戦での停止解消は未検証です。
実装中に `761c3b9`（#760）の submodule 参照同期を取り込みました。NetHack 本体の並行差分はありませんでした。
添付された停止例（HP 4/16、player=(40,14)、隣接 `:` と `f`、南東だけ `#`）を再構成した
回帰テストでは、brain が南東 `n` を1個返します。添付には実フレーム全文がないため、これは局面の再構成です。

## 安全性と進行性の範囲

ターン制なので「判断保留＝無入力」を続けても局面は変わりません。安全性を確認できる通常の完全な
gameplay frame で行動を選べない場合は、NetHack の明示コマンド `.` を1回送り、1ターン進めて再観測します。
状態異常（`Sick/FoodPois/Ill/Slime/Strngl/Stone/TermIll`）・空腹の全tier（`Hungry` 含む `Starved` まで）・
隣接creature でも、**完全なframeなら `.` 1ターンを送れます**（オーナー決定 2026-09-23: `.` はどんな時でも可）。
ターン制で入力なしが永久凍結になるためで、栄養は行動時にしか減らない以上、待機を禁じても死病は止まりません。
移動・接触だけは `gameplay_ready` で従来どおり止め、creature の隣では**退避→通常接触→それでも無理なら `.`** の順です。
fail-closed に残るのは **`.` が質問への回答になり得る局面だけ**: 質問・未知画面・player不明・死亡HP。
全局面の無停止・生存・昇天は保証しません。

ここで「安全」は入力の種類と観測条件の契約です。可視床にも未知の罠があり、通常戦闘でも死亡します。
旧 P3b の「creature には一切踏み込まない」を、**可視退避先がない場合の通常方向キー1個**に限って緩めます。
強制攻撃 `F`、攻撃承認 `y`、複数キーやマクロ、推測したアイテム操作は追加しません。
階段操作は、`>` を**同じ階の過去の観測で実際に目視した座標**に hero が立っている場合だけ `>` 1個を送る
reviewed action として追加しました（#2666）。hero glyph が足元の地形を隠すため、現在の1 frame から
階段を推測することはせず、exploration memory に記録済みのタイルだけを根拠にします。
祈り `#pray` だけは、次節の観測条件を満たす場合に限り reviewed 回復actionとして追加しました（#759）。
この変更では、同じ1エピソード1回の祈りを severe status に加えて、初期祈りtimeout経過後の
`Weak/Fainting/Starved` と、次の一打で死亡し得る低HP緊急時にも限定的に適用します。
閉じた扉は、探索・食料探索・低HP/食料危険状態でも、隣接creatureがなく方向入力が信頼できる隣接扉なら `o` と確認済み方向を別々の観測で1回試します。HP 50%以下や `Hungry` はそれだけでは開扉を止めません。`Fainted`・移動障害状態・重篤な病状では止めます。
ロック解除・蹴破り・別promptへの回答は行わず、開かなかった扉は同じruntimeで再試行せず探索frontierから外します。
開いた扉は、直後の観測で同じ座標が開扉glyphへ変わった場合だけ通行可能として記憶します。

## severe status・生存危機の reviewed 回復（#759）

severe status（`Sick/FoodPois/Ill/Slime/Strngl/Stone/TermIll`）はターン経過では回復せず、
治療なしでは時間切れで死亡します。`Weak` 以上の空腹は NetHack の major trouble であり、
成功した祈りは栄養を回復します。HP 3以下または最大HPの10%以下では、次の接触で死亡し得ます。
そこで `.` の待機だけに頼らず、観測条件を満たす場合だけ reviewed な祈り回復を実行します。

本番 surface へ追加した回復actionは **拡張コマンド `#pray` のみ**です。実機 NetHack 5.0.0
（canary と同じ source と nethackrc）で確認した実際のキー列:

1. `#` — 拡張コマンドの getlin。最上段は `#`（`#` に続けて語を打つ）
2. `pray` + Enter — 「Are you sure you want to pray? [yn] (n)」と確認される
3. `y` — 「You begin praying …--More--」となり、`nomul(-3)` の3ターン凍結

`p` 単独キーは `#pay`（支払い）であり祈りではないため、拡張コマンドを使います。
NetHack 5.0.0 は `paranoid_confirmation` の既定が `pray swim trap`（`options.c`）で、
`dopray()` は必ず確認を求めます（`pray.c`）。

自動実行の観測条件（`nethack_policy.py` の `severe_status_recovery_action` と
`PRAY_RECOVERY_STEPS` が唯一の正本。resolver の提供と `assert_production_safe` の
最終境界が同じ述語を使います）:

- 完全な gameplay frame（prompt無し・player一意・HP>0・Dlvl既知）であること
- `Dlvl <= 20` であること。Gehennom では祈りは助けにならず神を怒らせる
  （`pray.c` `prayer_done()` の `Inhell` 分岐）。Dlvl不明・21以上は fail-closed
- 隣接creatureの有無では**変えない**（issue #759: severe 状態自体が時間切れで致死。
  脅威回避は別判断）
- 空腹による祈りは `turn` が読める場合 `T > 300` のときだけ行う。NetHack 3.6.7 の初期
  prayer timeout は300で1ターンごとに減る（`u_init.c` / `allmain.c`）ため、それより早い
  人工・部分的な空腹frameでは確定的に無駄な祈りを消費しない。`turn` が読めない環境では
  緊急回避として従来どおり許可するが、本番は `time` option で `T:` を必須観測にする
- 低HPによる祈りは、最大HPの10%以下またはHP3以下の緊急時だけに限る。NetHackの
  `critically_low_hp` 自体は XL1-5 では HP5以下や最大HPの20%程度を major trouble と
  みなすが、HP4/16程度で直ちに祈ると、勝てる戦闘・退避・治癒薬より先に不可視の
  prayer timeoutを消費する。携帯している非呪いの治癒薬が使える局面では薬を先に使う
- **1エピソード1回**: severe status、空腹大問題、低HP緊急のいずれかが継続している間は
  2度目の祈りを生成しない。再許可は **完全な** trouble-free frame（`turn_ready`、つまり
  prompt 無し・player 一意・HP/HP最大値/階層が読める）を観測したときだけ行う。status 2行が
  欠落した不完全な frame（pager・部分キャプチャ）は condition が空に見えるが改善の証拠ではない。
  神の立場（`ublesscnt`/`Luck`/`ugangr`）は TTY から観測できず、早すぎる祈りは
  `gods_upset`/`angrygods` を引くため
- 祈りの途中で期待した prompt が消えた/変わった場合は、打ちかけの入力を破棄して
  fail-closed（推測でキーを足さない）。送信が ack されなかった継続キーは保持し、
  再計画で同じキーを送り直す。map の差分（遠方1マス、却下された fresh capture）だけでは
  継続状態も予算も失わない — 破棄は「期待した prompt が消えた」ときだけ

採用しなかった回復手段: ユニコーンの角・ユーカリ・cure sickness 呪文・polyself・
`R` での首輪取り外しは、確定した inventory 観測か選択 prompt 契約が必要なため surface に
入れません（item key の推測は issue 要件に反する）。非呪いで視覚的に治癒系と分かる薬だけは、
次節の inventory probe 契約を満たす場合に限り低HP時の祈りより先に使います。

## inventory probe と限定的なアイテム使用

空腹・低HP・投げられる敵への対応では、まず `i` で表示中 inventory を読みます。inventoryを
見る操作自体はターンを消費せず読み取り専用です。解析するのは画面に inventory letter と
説明が両方見える行だけで、menu本文・BUC・個数・装備中・unpaidを推測で補いません。
tty表示でmapが左側に残り、inventoryが右側windowへ出る場合も、entry列がcategoryまたは
`(end)` と揃うときはその右側windowのletterを可視inventoryとして扱います。
一覧は Escape で閉じ、以後の使用キーは必ず完全な gameplay frame に戻ってから送ります。

アイテム使用は有限状態の1 flow だけです。選択promptでは probe 済みの同一letterが提示される
場合だけその1キーを送ります。NetHackが `[b-gp]` のように連番を hyphen 圧縮するため、
範囲は実際のletter集合へ展開して照合します。letterが消えた・画面が変わった・期待するpromptが
来ない場合は Escape で中断し、同じframeへ推測キーを足しません。変更のないcaptureが続いた
場合も flow を破棄し、menuを毎capture開き直さないようprobe間隔を置きます。

許可する利用は次だけです。

- 食料: visible identity が安全な comestible だけ。腐敗判定が要る通常 corpse・egg・tinは除き、
  腐らない lichen corpse / lizard corpse は例外として許可します。選択は栄養価の高い既知食料を優先し、
  unpaid品は使いません。食事は occupation なので、開始後は hunger が見えても移動や接触で中断せず、
  明示 `.` で食事の終了または再probe時期を待ちます
- 治癒薬: `potion of healing/extra healing/full healing` とvisible identityで分かり、
  cursedでもunpaidでもないものだけ。使用後は旧letterを信じず再probeします
- 投射物: dart/arrow/bolt/spear/javelin/shuriken/flint/rockのうち weaponカテゴリで、
  cursed・unpaid・装備中ではないものだけ。隣接した敵性glyphが同一方向に見える間だけ方向を送り、
  pet/平和的な確認を回避する強制攻撃や `y` 回答は使いません

## canary の severe recovery 証拠と acceptance（#2650）

canary の candidate arm は本番と同じ `NethackProgressResolver` 経路（observe → decide → resolve → act → sent）を通ります。
これにより `#pray` の複数キー継続が canary でも駆動されます。baseline arm（`CanaryTacticalPolicy` の catalog）は変更しません。

- worker 結果の `severe_recovery` は次の形です: `acceptance_scenario`（nullまたは scenario 名）、`severe_episodes`、
  `recovery_started`、`recovery_resolved`、`outcome`。`severe_episodes` は severe status の立ち上がり回数です。
  `recovery_started` は祈りの `#` を送った回数です。`recovery_resolved` は、祈り開始後に完全な severe-free frame（`turn_ready`）を
  観測した回数です。#2526 の予算再武装と同じ基準です。
- `outcome` の意味:
  - `not_observed`: severe status を一度も観測していない。
  - `observed_unattempted`: severe status を観測したが祈りを送っていない（fail-closed hold、Gehennom 等）。
  - `recovery_unresolved`: 祈りを送ったが、終了まで完全な severe-free frame を観測していない。
  - `resolved`: 祈り後に完全な severe-free frame を観測した。
- 親 `nethack_canary.py` は `severe_recovery` の形と `outcome` の値を検証し、不正な場合は episode を受理しません。

acceptance episode（#2650 Plan 2）は canary worker の内部だけで使う枠組みです。
- `acceptance` を要求できるのは candidate arm だけです。scenario 名は `ACCEPTANCE_SCENARIOS` のレビュー済み固定表にある名前だけです。
- 固定表は現時点で空です。表に scenario が無いため、すべての acceptance 要求は fail-closed で拒否されます。
- `wizard_mode=False` / `explore_mode=False` / `production_state_must_remain_untouched=True` の要求は緩めません。
- 本番 brain（`agent/brains.py`、`nethack_progress.py`、`nethack_policy.py`）は canary や acceptance を import しません。
  テストでこの非接触を検証しています。
- 通常の canary・smoke の paired 比較からの除外と、acceptance 要求の正規経路（親からの要求生成）は未実装です。
  scenario の確定と合わせて別途決めます。


## 優先順位

| 観測・状態 | 本番で許可する次の入力 |
|---|---|
| 最上段に明示 `--More--`、または2行目が文終端（`.`/`!`と閉じ引用）を伴って `--More--` で終わる継続文と分かり、ほかの質問・折り返し疑いを検出しない | Space 1個。同じraw frameには再送せず `progress_blocked` |
| 最上段に完全な未回答 `Really save? [yn] (n)` / `Really attack …? [yn] (n)`（既定表示は省略可） | `n` 1個。全く同じ観測には再送しない。save拒否は下記のcanonical所有権確認が必須 |
| 開扉pendingに一致しない方向prompt、その他の質問、選択・メニュー、曖昧/回答済み/切れた確認 | 無入力。ただし最上段に完全に見える命名/呼称の自由入力prompt（`Call a ...`、`Name an ...`、`What do you want to call/name ...`）だけは、入力を始めない安全側の取消しとして Escape を1回送る。同じraw frameへは再送しない |
| `Sick/FoodPois/Ill/Slime/Strngl/Stone/TermIll` | 移動・接触・開扉は不可。祈り回復の観測条件を満たせば reviewed な `#pray`、満たさなければ `.` 1ターン（次節）。いずれも隣接creatureの有無では変えない |
| `Weak/Fainting/Starved` | まずinventoryと可視食料を優先する。携帯食・可視食がなく、`T>300`またはturn不明なら1エピソード1回の `#pray`。それ以外は `Fainted` でない限り食料探索・扉開き・退避/接触を行う。probe済みの携帯食を食べる途中で床の食べ物へ `eat it/one?` と聞かれた場合は `n` と答え、保守的な床死体回避を保ったままinventory選択へ進める（床offerへ無回答のまま停止しない） |
| `Fainted` | 開扉入力は送らず、回復を待つ |
| player・HP・HP最大値・階層を確認できない、死亡HP | 無入力 |
| 隣接creatureなし、低HP/移動障害の判断、空腹で移動候補なし | `.` 1ターン |
| 隣接creatureあり、移動障害なし | 可視安全マスへの縦横1歩 → 斜め1歩 → creature への通常接触1回 → 全候補拒否後は `.` 1ターン |
| `Blind/Conf/Stun/Hallu` と隣接creature | 退避移動はしない。候補が尽きたら `.` 1ターン |
| `Hungry`（critical HPとの同時発生も含む） | inventory probeと安全な携帯食・可視食料を優先し、無ければ可視探索/退避・隣接扉の1回開扉 → 通常接触。全候補拒否後は `.` 1ターン |
| 探索・食料探索・低HP/食料危険hold中に隣接する未試行の閉扉がある | HP 50%以下や `Hungry` でも `o` を送信し、次のfresh観測が同じ扉への `In what direction?` の場合だけ方向を1キー送信。隣接creature・移動障害・`Fainted`では行わない |
| 通常の探索 | 可視 `.` / `#` / `<` / `>` と、このruntimeで開いたことを観測確認した扉への縦横優先の1歩。縦横候補なしなら斜め |
| 探索判断で可視の通行可能マスが隣接しない（`exploration_blocked`）、隣接creatureなし・移動障害/食料危機/重い状態異常なし | 隣接する可視floor item（`!` `?` `%` `$` `(` `[` `)` `/` `=` `"` `*`）へ1歩だけ進む `unblock_step`。itemは踏んでも危険ではなく、1マス幅の通路を塞ぐitemで停止し続けないため。`+` は閉扉glyphと区別できないため対象外、`` ` `` はboulderで対象外。itemがmimicの場合は通常の接触として扱われる（glyphからmimicとは判定しない） |
| 可視の探索済み pocket だけが残り、未踏の安全地形・未踏floor itemがなく、上下左右にboulder `` ` `` が隣接する | 通常の方向キー1個でboulderを押す `push_boulder`。押せなければターンが進まないbounded失敗としてその方向を再試行しない（squeezeでターンだけ進む失敗も同様に bounded）。boulderをitem扱いで踏むわけではない。押し失敗の証拠（"in vain"）は `--More--` ページャの内側にだけ現れるため、ページャ通過中に採取し、(階, 押した位置, 方向) のレベル永続メモリへ記録する — squeeze でheroがboulderのマスへ移されるとシーン単位の blocked_steps が位置ずれで効かずループした（val7-c で300回）。2回の独立した失敗でその方向はその階では押さない |
| 探索停滞（同上）かつ隣接する縦横に開扉失敗済み（locked判明）の閉扉 `+` がある、隣接creatureなし・移動障害/重い状態異常なし | `#` `k` `i` `c` `k` Enter を1フレーム1キーで打ち、方向promptには検証済みの同じ扉への方向キー1個だけを送る `kick_door`。扉へ向かう途中は可視安全な1歩 `kick_step`。dokick.c は筋力/器用/体力の平均で扉を破壊するため、早期の強いheroなら数回で破れ、1扉あたり10回で打ち切る。shopの扉やMinetownでは蹴らない保証はglyphだけではできないため、停滞時の最終手段に限定する。扉が開いた/砕けた場合は failed 記録を消して通行可能扱いに戻す |
| 同じ階で地形記憶が80ターン以上変化せず、現在地を3回以上再訪している（探索停滞=隠し扉/隠し通路の可能性）、隣接creatureなし・移動障害/重い状態異常なし | `s` 1個で周囲8マスを調べる `search_hidden`、または壁/未踏空白に隣接する未到達の調査位置への可視安全な1歩 `search_step`。探索回数はhero位置ではなく、実際に `s` が走査する周囲8マスの対象壁/岩盤セルごとに数える（2026-12-25検証では位置ごとの上限だけでは隣接位置の走査範囲が重なり、1つの壁区画へ最大84回の探索が集中した）。到達可能な未消化対象が残る間は各対象12回までの first pass を行い、全対象が一度尽きた後だけ各対象20回までの再検を許す。新しい地形が見えた時点で通常探索へ即座に戻る。NetHackの階は必ず連結しており、行き止まり pocket は隠し扉を意味するため。locked扉がある時は `kick_door`/`kick_step` を先に試す。調査位置の順位は、未証明の壁対象を優先しつつ1回の探索で覆える未消化対象数を最大化する。空白岩盤は部屋の床に面しているだけでは探索せず、通路または既知の開いた扉で終わる行き止まりだけを隠し通路の候補にする。NetHack 3.6.7 では浅い階にも secret door/corridor を生成し得るため、階層だけで候補を外さない（val8-a/c で600-850回のsearchが無差別に散り、2026-12-25 baseline r2 では997回に達した）。発動条件は80ターンの地形変化なし（従来）に加えて、**到達可能な探索frontierの枯渇**でも即座に満たす — 未踏空白や未試行の扉に隣接する安全マスがpocket内に1つも無いなら、通常探索は何も発見できないことが構造的に証明されているため。80ターンタイマ単独では、最終訪問巡りが暗いマスを1枚ずつめくり続けて発動が数百ターン遅れた（val9-a）。廊下は隣接する岩盤がTTYでは常に空白表示のため、廊下を含む階ではfrontier枯渇は起きにくいが、出口の無い小部屋（val2-b 型）では正確に発火する |
| 下り階段 `>` を過去の観測で同じ階・同じ座標に記憶しており、hero がその上にいて complete frame | `>` 1個（降下）。hero glyph は地形を隠すため、記憶した階段タイルだけを根拠にする。prompt のある frame では送らない |
| 安全マスなしの探索判断（隣接floor itemもない） | `.` 1ターン |

`n` は確認では拒否、地図上では南東です。`assert_production_safe` は intent・キー形だけでなく、
現在の prompt、状態、player、移動先glyphまたは開扉targetを再検証します。未知プロンプトを `none` と扱わないよう、
未分類の質問・選択肢・メニュー終端も `unknown` とします。文字による推定なので、未対応の表示形式は残ります。

### TTYのメッセージ領域と折り返し

ゲームプレイ用parserの質問・More判定は最上段だけを対象にします。地図・statusの文字列は検索せず、
防具 `[` とcreature `y` / `n` が並ぶ地図をyes/noとして扱いません。地図の座標は従来どおり維持します。
最上段が右端1列以内まで達する場合、または幅を超える結合captureの場合は、
ハード折り返し・欠落の疑いとして `unknown` にします。次行は地図の可能性があるため、
文字列だけでなく単語の幅も折り返し判定に使いません。80列設定で60・73・78文字の通常メッセージに
壁・通路・monster・`[yn`列が続いても `none` と既存の進行アクションを維持します。
折り返したsave/attackを連結して応答可能な確認へ昇格させません。完全な短い最上段の確認だけが従来の拒否候補です。

plain TTYにはメッセージウィンドウ境界・cursor情報がなく、右端より手前で折り返された任意の質問を
通常メッセージ＋地図と完全には区別できません。最上段の `?` / 選択肢 / 末尾 `:` 等、または
`Really`、`Would/Could/Should/Do/Did/Can/Will/Are you` で始まる質問の断片を根拠に入力を止めます。
これらは質問としての安全弁であり、通常 gameplay の判断保留を意味しません。
これらの手掛かりも幅超過もない短い最上段は `none` になり得ます。`none` はprompt不在の証明ではなく、
**そのような未知の折り返し形式での自動入力安全性は保証対象外**です。対応にはmessage/cursor等の追加観測が必要です。
79列以上の通常メッセージを保守的に止める可能性も残ります。別port・手動改行・独自レイアウトの完全解析や、
実TTYでの無停止は保証しません。startup専用gateとcoordinatorのsave処理は今回変更していません。

## 送信直前の再検証とsave境界

NetHack brainに限り、agent loopが `adapter.act` の直前に再観測します。fenceがある場合は、その確認・再観測・
再検証・送信・送信完了通知を同じ `shared_section` 内で行います。sidecar/LLMはこの区間では呼びません。
計画と新しい正規化観測が完全一致することを要求し、prompt/player/map/depth/HP/conditions/targetのほか、
messageやturn、raw frameが変わった場合も古い入力を破棄します。Observationの取得時刻 `ts` は比較対象外です。
起動ゲートの入力にも同じ画面一致を要求し、送信しなかった起動応答は再試行可能に戻します。

`decline_save` は同じ共有ロック内でcanonicalを読み、`phase=ready`、active gameがNetHack、
`operation/request_id` が空の場合だけ送ります。`draining`、境界要求処理中、状態不明、
`state_dir`なしではfail-closedで `n` を送りません。state_dirあり・fenceなしの明示CLI実行もこのロックを使います。
state_dirなしのunit/単体利用では他の観測検証は有効ですが、save拒否だけは許可されません。
coordinator adapterが未回答save promptを処理してcancelを確認する既存契約は変更しません。

このロックはcoordinatorとの競合を防ぐもので、ゲーム自身や外部入力を停止する仕組みではありません。
fresh captureから入力到達までの短い区間のTTY変化を原子的に排除する保証はありません。

## 通常接触のリスク

`f` は猫科、`{` は噴水です。色は敵味方の証明にはなりません。
対象は標準の ASCII creature glyph（英字、`& ; : ' @`）で、不可視マーカー `I` は除外します。
複数 `@` は従来どおり player が曖昧なので動きません。

通常方向入力を受けた NetHack が、ペット移動・敵との近接戦闘・peaceful 確認を処理します。
確認は拒否し、強制攻撃しません。ただし、**`confirm` / `safe_pet` が無効、Stormbringer 等の特殊装備、
受動攻撃・石化などには完全な保護を提供できません**。地図だけで装備や生物種の安全性を確定できません。
親担当はこの接触面を独立レビューし、実環境の標準glyph・vi方向キー（number_pad無効）・確認/ペット保護設定を
配備前に確認してください。今回、設定を書き換えたり未知の環境で保護済みと推定したりはしていません。
**number_pad/vi設定・確認設定・glyph設定の実効値はコードでは取得も検証もしていません。**
キーの意味が想定と異なる環境で安全に動くとは主張しません。

根拠は NetHack 3.6.7 の
[通常攻撃・ペット保護](https://github.com/NetHack/NetHack/blob/NetHack-3.6.7_Released/src/uhitm.c) と
[移動制限](https://github.com/NetHack/NetHack/blob/NetHack-3.6.7_Released/src/hack.c) です。
本番の装備/実効設定/入力結果はこのコード調査からは確定できません。

### 交戦glyphと退避の限界（2026-12-25 validation 証拠）

接触時に逃走ではなく通常接触を選ぶ creature glyph は `MELEE_ENGAGE_GLYPHS` で allowlist 管理します。
`c`（cockatrice: 素手接触で石化）・`e`（floating eye: 視線で麻痹）・`S`（毒ヘビ）・`f/d/u`（pet glyphと
区別できない）等は意図的に外します。val4-b では kobold zombie（大文字 `Z`）に47ターンで約20回殴られ、
祈りによる全快が2回入っても一度も反撃せず死亡しました。zombie は低速の近接のみcreatureであり、
`B`（bat、速度が速く逃走不能）・`G`（gnome class）とともに交戦対象へ追加しています。
小文字 `z` は無関係の zruty で元々対象です。逃走は同速度のcreatureを振り切れず、接触回避に使えません。

### ステータス属性行の地図混入（2026-12-25 val5-a 修正）

tty のstatusは2行（名前/属性行 `St:… Dx:…` と `HP`/`Dlvl` 行）です。属性行は HP/Dlvl を持たないため
status検出から漏れ、最下行の地図rowとして残ると、その文字 `S D C I W h n i L` などがcreature glyphに
見えます。heroが地図最下行まで進んだ val5-a は、属性行の文字を phantom creature と誤認して840回
連続で南端へ空振り接触し続けました。属性行（`St:数値` と `Dx:数値` の両方を含む）をHP行の直上として
status blockへ明示的に含め、地図から除外します。

### 探索対象順序と停滞時の振る舞い（2026-12-25 val6 修正）

探索目的地の順序は frontier（未踏地形に隣接し、新しい地図を明かし得るマス）を最優先とし、
訪問回数は同順位内の tie-break に留めます。灯火された部屋の内部を踏み直しても新情報は得られず、
least-visited 優先では val6 の移動の 64-81% が既訪問マスの再踏みで、1階あたり1000ターンを超える
churn になっていました。dead-end の永久 frontier は訪問回数の蓄積で相対的に下がり、
それでも残る停滞は search/kick の既存機構が処理します。

pet（`d`/`f`/`u`）は経路探索で movable 例外として通過を許します。pet は一時的な占有にすぎず、
通常 bump 1回で押しのけられるためです。strict な pet-free 経路が同じ新鮮さならそちらを優先し、
pet 経路は frontier/新鮮さを守る場合だけ選びます。先頭の1歩が pet タイルになる場合は
`explore_step` ではなく reviewed な `bump_creature`（押しのけ/入れ替わり）として発行します。
val6-b では pet を blocker 扱いした探索層と bump する接触層が逆向きに動き、
1本の通路で 85 回の swap ループになりました。

kick 済み・開放済みの扉の phantom 防止: 扉タイルが可視で `+` でなくなった時点で
failed_doors から除去します（結果 frame の喪失で成功が記録されなくても、phantom target への
kick approach を無限に繰り返さない。val6-a は既に砕けた扉の周囲を数百ターン往復した）。
また hero が既に扉に隣接している時は approach step を生成しません（隣接タイル間の ping-pong 防止）。

### 低HP時の rest 原則（2026-12-25 契約行の明確化）

隣接 creature がいない低HP判断（hold_low_hp / survival_emergency）では step-out せず `.` で
1ターン休みます。移動は休息を上回る回復を生まず、4/16 での徘徊は新しい怪物に会うだけです。
ただし空腹（`Hungry`/Weak/Fainting/Starved）が同時にある時は契約行どおり食料探索を優先し、
rest しません（空腹では進行しない探索は餓死を待つだけなので）。

### 拾得不能アイテムの再誘引防止（2026-12-25 val5-b/c 修正）

autopickup 例外で拾わない corpse（cockatrice死体の石化防止）が可視 `%` として残り続けると、
食料誘引が同じ死体へ何度でもheroを戻しました。val5-b は隣接する2つの goblin 死体の間を数百ターン
往復しています。一度踏んだitemタイルは「拾えるものはその一歩で回収済みか、設定が永久に拒否している」
ため、(階,座標)を `unacquirable_items` に記録して item step の対象から外します。後から新しいitemが
落ちる稀な偽陰性は、無限往復に比べて許容します。

## キー送信の空回り防止

- 斜めの到達先が床でも、入口の扉・狭い隙間・変身形態等により移動できないことがあります。
  通常移動を2回試して、同じ地図・位置・階層かつ `T` が進まなければ、その方向を候補から外します。
  最初の1回は観測/送信の遅延を許容します。`T` がないときは完全同一フレームを根拠にし、地形移動だけでなく
  通常接触も同方向2回までに制限します。
- 開扉は隣接する可視 `+` への `o` の後、同じ階層・位置・扉glyphが保たれた完全一致promptでだけ方向を返します。
  成功/失敗は次の観測で判定し、`+` のままならfailed doorとしてfrontierから外します。
  `-` / `|` は壁とも同じglyphなので、直前に開扉入力したその座標に限って通行可能として扱います。
- 通常接触後の攻撃確認は即拒否し、原因となった方向を除外します。別方向の退避/接触があれば次に試します。
  全候補を拒否されたら、完全な gameplay frame では `.` を送り、同じ相手へ接触→拒否を永久に繰り返しません。
- 除外は現在の地図・位置・階層に限定し、これらが変われば解除します。メッセージや `T` の変化だけでは解除しません。
  別brain/runtimeには引き継ぎません。地図が変わると同じpeacefulへ再度接触する可能性はあります。
- 戦闘は位置不変でも `T` が進めば継続可能です。`T` なし・完全同一フレームで候補を有限回試した後も、
  gameplay frame が有効なら `.` を送り、次の観測で変化を確認します。prompt/未知/不完全観測だけが
  `progress_blocked` の無入力対象です。

pending/応答回数はfresh検証後に `adapter.act` が正常終了した入力だけから更新します。
fresh検証の拒否・capture失敗・送信例外・fence lossでは未送信の候補をpending/blockedにしません。
送信例外が実際の部分送信後に起きた場合は判定不能で、成功とは記録しません。正常終了もゲームの受理やターン進行の
証明ではなく、次の観測で確認します。観測遅延による保守的な停止はあり得ます。

## 観測と検証

`brain.last_decision` は従来のpolicy判断、`last_progress_decision` は実行候補の判断です。
intent変更時の `[nethack-progress] planned=...` は計画の記録であり、送信成功やターン進行の証明ではありません。
advisory/narrator/observation shadow は元の判断を受け取り、candidate shadow には解決後の候補Actionsを渡します。
LLMが本番Actionを差し替える経路は追加しません。

`tests/test_nethack_progress.py` を CI の Retro corner contract 明示リストに追加しています。
さらに `test_nethack_canary_tactics.py`、`test_agent_loop.py`、`test_agent_fence.py`、
`test_agent_action_lock.py` も同リストで実行します。`rg --files`で実在する関連lockテストを確認しました。
報告局面・斜め4方向・隣接8方向・混合状態・攻撃拒否連鎖・移動拒否・通常戦闘のターン更新・未知プロンプト・
送信前文脈ガードを検証します。既存 NetHack/operator スイートと、修正を無効化した変異検証も実行します。

本番の長時間プレイ、死亡/xlogfile、終了検知、セーブ再開、実ペット/peaceful/敵、特殊武器、狭い通路の実挙動は
親担当の検証範囲です。自動改善のLLM・課金・実行契機・昇格配線は今回変更しません。
canary は既存の別方策を維持し、production resolver は移植しません。共有parser/explorer/base policyの変更は
canaryにも届くため、既存スイート成功だけで production の進行性や候補評価の同等性を主張しません。
攻撃promptの `decline_attack` はproduction resolverだけが生成し、共有base policyと空catalogのcanaryは従来の
`prompt_decision`（無入力）を維持します。既定canary catalogの `confirm_attack` は従来どおり `y` です。
`unknown` と `Stone/TermIll` はshadow・candidate replayのschemaへ同時に追加し、round-trip/comparisonを検証します。

### 前回のローカル検証結果（c0f1616）

- 指定 Python 3.14 venv、`PYTHONPATH=src`、NetHack/VM actions の `test_nethack_*.py`: 700 passed / 216 subtests passed。
- 同スイートに `test_agent_loop.py` / `test_agent_fence.py` を加えた検証: 727 passed / 220 subtests passed。
- `python3 -m unittest discover -s ops/vm_actions/tests -p 'test_nethack_corner_operator.py'`: 27件 OK。
- `git diff --check`: 成功。
- 別Pythonプロセス内の変異17件を全て検出。斜め・f分類・接触・未知prompt・重篤状態・移動障害・拒否記憶・
  文脈ガード・fresh再検証・送信前ack・Stone/TermIll欠落・More連打・Tなし連打・Hungry欠落・save所有権・
  shadow unknown・canary攻撃prompt混入を壊すと関連テストが失敗することを確認。ファイル自体は変異していない。

### 前回のローカル検証結果（d3997c8、次行幅判定は後続修正で撤去）

- 指定venv、NetHack/VM actions の `test_nethack_*.py`: 741 passed / 216 subtests passed。
- 上記に `test_agent_loop.py` / `test_agent_fence.py` / `test_agent_action_lock.py` を追加: 770 passed / 220 subtests passed。
- operator unittest: 27件 OK。`git diff --check`: 成功。
- 80×24再構成フレームで通常More/save/attack/direction/selection/text、地図内 `[yn`、
  80桁文字/単語折り返し、結合capture、短い分割save、確認後の続行文字、実送信ゼロを検証。
- プロセス内変異3件を検出: 折り返しガード無効化（12 failures）、単語折り返し検出無効化（4 failures）、
  全画面prompt検索へ逆戻り（19 failures）。sourceファイル自体は変異していない。
- CI明示リストの追加4件と既存の観測/進行テストを確認し、同step内の全参照ファイルの実在も確認。
  補助確認でPyYAML未導入だったため標準ライブラリで確認。スイートに環境要因の失敗はなし。

### 次行地図幅による誤保留の修正後

- 指定venvの必須NetHack/VM actionsスイート: 787 passed / 216 subtests passed。
- agent loop/fence/action-lock込み（canaryも含む）: 816 passed / 220 subtests passed。
- operator unittest: 27件 OK。`git diff --check`: 成功。
- 60/73/78文字＋次行の壁/通路/monster/[yn列で `none` と既存の南東退避を確認。
  地図内[yn除外、既存の折り返し確認拒否、質問の断片だけでの保留、未知の語頭のハード折り返しを検証。
- メモリ内の変異3件を検出: 次行幅ヒューリスティック復活（24 failures）、最上段幅ガード無効化（3 failures）、
  質問断片ガード無効化（20 failures）。テスト収集エラーなし、ソースファイルの変異なし。
- 変更したテストは既存のCI明示リストに含まれることを確認。今回CIリスト自体の追加変更はなし。

リモートCI・実ゲーム・本番・この追加修正へのSol再レビューは未実施です。
