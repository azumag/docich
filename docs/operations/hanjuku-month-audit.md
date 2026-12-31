# 半熟英雄: 月内出撃ゼロ・ボスフェーズ無戦闘監査（v1410）

## 目的

ゲーム内の1ヶ月が終わった時点で、敵城向けの出撃が1件も成立しなかった月を
記録し、前後の計画・在城・行軍・画面遷移・決定を残す。記録はランタイム内に
JSONLで保存し、必要なときに `gh` で修正用 issue を発行する。ゲーム入力・
方策・月次処理は変更しない。

関連: #4642（月内出撃頻度）、#4626（出撃記録と実体の乖離）、
#4448（野営帰還の月次中断）、#4632（未読画面の保留）。

## 判定

`month_sorties`（docich#4642）を主指標にする。

| 指標 | 意味 |
| --- | --- |
| `confirmed` | 閉じた月の `month_sorties.launches`（敵城向け・確定） |
| `departures` | 月内の `order_launched` / `sortie_departed_observed` / `sortie_launch_confirmed` の step 重複除去 |
| `moves` | `purpose=move` の自城移動。判定には含めない |
| `house_dispatches` | 修理派遣。判定には含めない |

- `zero_sortie`: `confirmed == 0` かつ `departures == 0` で、月を最初から観測できた。
- `unconfirmed_launches`: `departures > 0` だが `confirmed == 0`。出撃はしたが
  成立確認が取れなかった月で、zeroとは別に記録する（既定ではissue化しない）。
- `zero_unverified`: 出撃0だが、月の観測が不完全・ledger不明・ログ被覆不足などで
  「0」と断定できない月。記録はするが既定ではissue化しない。
- `skipped`: ラン開始後の最初の月、章替わり、月の逆行、短すぎる月など。
- `ok`: 出撃あり。記録しない。

### 出撃元なしが確定している月は起票しない（v2040・docich#7107/#7116）

通常月の `zero_sortie` でも、国ステータスの将軍総数と配置済み将軍数が一致し、
確認済みの各城が1名以下しかいない場合は、名簿キャッシュ漏れや出撃ディスパッチ不良ではなく
「守備を残せる出撃元が実際に無い」 resource constraint である。この月は
`garrison_confirmed_singletons` を理由に confidence `medium` の `zero_unverified` へ格下げし、
自動起票しない。総数不一致・未観測の月は従来どおり `zero_sortie` high のまま残し、
`garrison_stale_possible` 側を調査する。

## 完全観測の条件

- 監査状態が前月から継続している（ラン開始後の最初の月は partial）。
- 同じ章で、月が `YYYY-MM` の次月になっている（章替わり・月ジャンプは除外）。
- 観測回数 20 以上、月の実測時間 120 秒以上。
- 観測間隔（境界の直前を含む）が 60 秒以下。
- `month_sorties.scope` が閉じた月と一致する。
- 決定ログの被覆率が 0.9 以上。

`confidence` は `high / medium / low`。`observation_gap` と
`decision_log_coverage` だけのときは `medium`、それ以外の理由が付くと `low`。
issue化の既定は `high` のみ。

## ボスフェーズ無戦闘（v1410）

通常城をすべて確保し、ボスの城（第4話は四季王サイト）だけが残った状態を
**ボスフェーズ**とする。第9話の移動ボスは街道の全城が自軍になった時点。
ボスフェーズが600秒以上連続して観測され、その間にボス戦闘の証拠が一度も
出なかった場合に `boss_phase_no_battle` を1回記録する。ただし、ボスサイトを対象とする
`en_route` / `launched` / `launched_unconfirmed` の出撃が残っている間は判定を延期する。
年齢が不明な出撃も保守的に延期し、3000 tickを超えた行軍は既存のstuck-march境界に
従って再評価する。出撃が到着・終了した後、次の観測で判定を再開する。

ボス戦闘の証拠（いずれか1つ）:

- `battle_start` の `enemy` が章ボス名 / `BOSS_GENERALS` / `BOSS_MONSTERS`
- `boss_hp_seen` または `boss_hp_history`（ボスHPパネルを読めた）
- `boss_victories` または `boss_defeated`

ボスサイトを対象にした `attack_observed`（または
`plan.attack.entry_evidence=measured_boss_entry`）は、戦闘成立の証拠には数えない。
ただし突入メッセージから戦闘パネルが描画されるまでの遷移を考慮し、実測時刻から
120秒だけ無戦闘Issueの判定を延期する。120秒後も `battle_start` / ボスHPの証拠が
なければ記録し、突入将軍・サイト・step・経過秒をincidentへ残す。
これにより、突入直後の誤報を避けながら、戦闘パネルが出ないまま停止したケースは
引き続き検出する。

600秒はボス城への行軍・突入を待つ猶予。phaseが途切れた場合（通常城を失った、
章が変わった、ボスを撃破した）はリセットし、同じphaseで一度だけ記録する。
記録は `world` / `plan` / `flow` とフェーズ中の決定を含み、既定でissue対象
（confidence high）。issue題名は
`[半熟英雄] ボスフェーズでボス戦闘ゼロ: ch<章> <ボス名>`。

## キャンプ帰還の失敗・キャンセル（v1410 / v1434）

キャンプ（野営）からの帰還が terminal に失敗/取消/未確認になった観測で、
`camp_*` のrecordを1件保存する。対象decision:

| decision | kind | 意味 |
| --- | --- | --- |
| `camp_recall_aborted` | `camp_recall_failed` | 操作上限・野営メニュー未開放・カーソル未確認で断念 |
| `camp_boss_redirect_aborted` | `camp_recall_failed` | ボス再出撃の帰還失敗 |
| `camp_recall_skipped` | `camp_recall_cancelled` | 自軍城の屋根が見えず帰還先を選べず取消 |
| `camp_group_screen`（`unclassified_screen_closed`） | `camp_recall_cancelled` | 未分類画面で帰還を閉じる |
| `camp_recall_unconfirmed` | `camp_recall_unconfirmed` | `dispatch_unconfirmed`（A送信receipt未確認）と `arrival_unconfirmed`（A送信済み・受理/到着未確認）を区別 |
| `camp_escape_move_requested` / `camp_escape_move_dispatched` | camp recall incident対象外 | 崖離脱のフィールドカーソル移動の要求/受理。帰還先の到着証拠には使わない |
| `camp_escape_move_unconfirmed` | `camp_escape_move_unconfirmed` | 崖離脱のフィールド移動を確認できない専用incident。キャンプ帰還とは分けて記録 |

- 将軍・野営位置・帰還先・崖離脱target_cell・stage/steps・status・
  input_receipt_confirmed/picker_closed/escape_move/interrupted・理由・直前120秒の決定・計画/在城/flowを1件に保存する。
- 旧 `input_sent` はreceipt確認フラグとして後方互換で保持するが、Issue本文では
  物理入力の送信有無と断定せず `input_receipt_confirmed` として表示する。
- `resulting_event` を理由文より優先して分類する。`dispatch_unconfirmed` は
  送信段階、`arrival_unconfirmed` は送信後の受理/到着段階であり、共通の
  日本語理由文に「到着」が含まれるかどうかでは分類しない。
- `escape_move=true` は帰還Aではなく崖離脱のフィールド移動A。`camp_escape_move_requested/dispatched`
  は通常記録、`camp_escape_move_unconfirmed` は専用incidentとし、帰還先の拒否回数・
  到着確認・camp recall issueへ混入させない。
- 同じ `(chapter, kind, reason_code, camp, general, castle)` は900秒cooldown。
  連続する同一事象でissueを乱発しない。
- issue題名は `[半熟英雄] キャンプ帰還失敗/キャンセル/未確認: ch<章> <将軍または城>`。
  fingerprintは章＋kindで、既存issueにはコメントする。
- `hero_recall_skipped`（城内の主人公）や `retreat_recheck_invalidated`（加入で名簿変更）
  は通常経路なので対象外。
- 保存後のissue発行はbotのseal時callback（v1257以降）と同じ。

## 出撃失敗・キャンセル（v1410）

terminal な出撃失敗/取消のdecisionを、`sortie_*` のrecordとして保存する。

| decision | kind | 意味 |
| --- | --- | --- |
| `sortie_launch_failed` | `sortie_failed` | 出撃確定後も部隊▲が現れず、再試行上限で指示失敗 |
| `order_failed` | `sortie_failed` | 出撃元メニュー・将軍不在・切り札・携行札などで指示失敗 |
| `situation_held`（`attack_retry_exhausted` / `boss_retry_exhausted`） | `sortie_failed` | 戦闘再試行の上限で指示失敗 |
| `sortie_cancelled_observed` | `sortie_cancelled` | 出撃元の将軍一覧に将軍が残り、出撃取消を観測 |

- 将軍・出撃元・対象・目的・step・misses・理由・直前120秒の決定・
  計画/在城/flow/statsを1件32KB以内で保存する。
- `order_failed` の終端recordには、実行stepから解決した `purpose`・`general`・`source`・`target` を補完する。
  暫定注文（`chart_adjust.interim_order`）も対象に含め、`chart_plan` に注文が無くても
  `move` / `house` / `repair` / `recall` / `defend` の失敗を出撃失敗Issueから除外できる。
- 同じ `(chapter, kind, reason_code, step_local, general, target)` は900秒cooldown。
- issue題名は `[半熟英雄] 出撃失敗/キャンセル: ch<章> <将軍またはstep>`。
- `sortie_launch_unverified`（再試行中）、`target_not_under_marker`（位置再測定）、
  `order_retry`（戦闘再試行）はterminalでないため対象外。
- issue発行はbotのseal時callback（v1257以降）と同じ。
- **v1402**: `order_failed` のうち、理由文が明示的に「出撃要求が送信・受理されない」を示すものだけ `sortie_order_unaccepted` と分類する。`month_sorties.scope` が現在の章・月と一致し、同月の確定発射が1件以上ある場合は confidence を `medium` にして台帳へ残し、既定の high-confidence filer では起票しない。scope不明・不一致は `high` のまま。発射後の未確認、戦闘retry上限、出撃元メニュー不成立、未知理由は従来どおり `high`。

## 卵・切り札を残した退却/敗北（v1410 / v1625 / v1627）

戦闘結果が退却または敗北なのに、本人の卵を使える証拠があり未使用のまま
終わった、または切り札が未使用で残っている場合に
`battle_retreat_with_resources` / `battle_loss_with_resources`
を保存する。

| decision | 条件 | 意味 |
| --- | --- | --- |
| `battle_hero_retreat_select`（choice=たいきゃく） | 卵の実測残存または切り札が未使用 | 卵/切り札を残して退却 |
| `battle_retreat_preempted_card` | 切替待ちの切り札が未確認 | 切り札を残して退却 |
| `battle_result`（outcome=loss） | 卵の実測残存または `cards_selected` に未使用札 | 卵/切り札を残して敗北 |
| `battle_result`（outcome=unclassified、ally_hp=0、enemy_hp 欠落） | 上と同じ資源条件 | 敵HPを読めない敗北 |

- 将軍・敵・城・side・HP・卵残数・切り札の選択/使用/残り/pending・
  退却選択・理由・直前120秒の決定・計画/在城/flow/statsを1件32KB以内で保存する。
- 卵は「この戦闘で使える白行を見た」（`egg_white_seen`）を実測として扱う。
  台帳から立つ `egg_available_unused` だけでは戦闘時点の残数の実測にならない。
  選択（`egg_selected`）は
  使用の実測として扱い、選択後は再度白行を見た場合だけ残存とする。1回の
  選択が実使用とは限らず、その場合は残存なし＝抑止側に倒れる。`melee_only`
  の召喚戦（ゾンビ・ウゴカザル）は対象外。卵戦に入った戦闘では台帳の正数
  だけを残存の証拠にしない。
- 台帳値しかなく、この戦闘で卵戦にも選択にも入っていない場合は
  `egg_ledger_only=true` として「使わなかった可能性」を残す。台帳値は
  `egg_uses_ledger`、選択回数は `egg_selected` に分けて保存する。
- `battle_result` が `unclassified` でも、味方HPだけが int の 0 で敵HPが
  未読なら敗北として扱い、`outcome_source=ally_zero_enemy_unread` を残す。
  通常の敗北は `outcome_source=battle_end`。両方0・味方HP未読は従来どおり
  記録しない。
- 卵を含む敗北/退却の fingerprint は種別＋`_with_egg` で作り、札だけの
  記録とは分ける。卵同士は同じ fingerprint、札だけは従来の fingerprint のまま。
- 残り札が卵落とし型または使用告知未校正の札だけの場合、札だけの記録は
  `medium`（`cards_unconfirmed_signature`）に留め、既定の high では起票しない。
  同じ記録に白行の実測（`egg_white_seen`）が含まれる場合は `high` のまま
  `cards_unconfirmed_signature_card_only` を confidence_reasons に残す。
  台帳由来の `egg_available_unused` だけの場合は `medium` に留める。
- 自動起票の対象は既存の high-confidence filer に従う。`high` の卵/切り札
  インシデントは起票し、`medium` の札だけ記録は保存に留める。
- `battle_egg_before_retreat` は「退却より先に卵を確認する」 proactiveな記録なので
  単独ではissue化しない。実際の退却選択または敗北だけを対象にする。
- `battle_result` の `egg_uses` は本人の最終観測台帳値であり、召喚選択だけでは減算されない。卵だけが残る敗北は当該戦闘で使用可能だった証拠ではないため、イベントは保存するが `confidence=medium` (`egg_count_not_current_battle_proof`) とする。独立して確認できる通常切り札が残る場合は、従来どおりカード証拠を優先する。
- 同じ `(chapter, kind, resources, general, step)` は900秒cooldown。
- 題名は `[半熟英雄] 卵/切り札を残して退却/敗北: ch<章> <将軍またはstep>`。
- 既存issueへのコメントcooldownは、本文に
  `hanjuku-month-audit occurrence=` を含むbot自身のコメントだけを基準にする。
  人のコメントではcooldownを開始しない。同じ occurrence の重複判定は従来どおり。
- 卵・切り札の残数はbattle結果/退却metricへ追加し、実測値だけを使う。
- 切り札の残数は出撃時の確定携行キットと戦闘内の使用記録から評価する。卵は最終観測台帳値のため、卵のみの敗北を high-confidence の「資源を残した敗北」とは扱わない（この戦闘で卵の白行・選択を実測できた場合は、上記の実測条件に従う）。

## ボス突入で卵を使わず終了（v1615）

ボス戦は `mem['battle']` が作られず、`battle_start` / `battle_result` が一件も出ないまま
終わることがある（g1373 第5話・完熟大魔王戦のアテナ: スーパーエッグ4個を持って突入したが、
戦闘パネルも卵メニューも読めず、events は `battle_started=False` →
`battle_ended=True, outcome=unclassified`）。上の `battle_*_with_resources` はこの戦闘を
見ない。そこで **ボス城の `attack_observed` を起点**に `boss_entry_eggs_unused` を保存する。

- 起点: `attack_observed` の城がボス城（`chart.is_boss_castle`）で、突入将軍の卵残数が正。
  卵残数は突入時に `mem['egg_uses']` 台帳→`general_statuses`→`post_month_status_last` の順で
  読み、どれを使ったかを `egg_source` に残す（台帳は不安定なため。台帳のみは
  `egg_ledger_only=true`）。測れない将軍・卵なし/灰色行の将軍（ピスタチオ・マンゴスチン）は
  起点にしない。
- 終了: `egg_choice_select` / `monster_menu_choice` / `monster_menu_wait` /
  `summon_dialogue_paced`（召喚の決定）が出たら卵を使ったとみなして終わり。
  記録された将軍・stepが矛盾しない `battle_result` が出たら、戦闘自体は終わった証拠として
  blind-A 用の boss window は終わる。ただし資源使用の観測窓は閉じず、使用決定がないまま
  600秒へ達した場合は従来どおり `boss_entry_eggs_unused` を保存する。
  `victory_menu_advance` / `chapter_end_save_accept` / `password_entry_seen` /
  `chapter_scope_cleared`、章の変化、が出たらボス撃破として終わり（起票しない）。
- 切り札: 出撃確定の `departure_binding` だけを使い、同じstepの `kit_spent` にある
  確定使用済みカードは残り札へ数えない。ボス突入前の通常戦闘で使い切った札を
  「ボス戦で未使用」と扱わない。
- 起票: 召喚の決定が出ないまま 600 秒（`BOSS_ENTRY_EGG_WINDOW_SECONDS`）経つか、次のボス
  突入が来たとき。同じ `(chapter, kind, general, step)` は900秒cooldown。
- **勝敗は測れない**ので題名に「敗北」を使わない。HP0は観測していないと本文に書く。
  題名は `[半熟英雄] ボス戦で卵を使わず終了: ch<章> <将軍>`。

## 読めない画面でAを連打（v1615）

`screen_kind` が `unknown` / `text`（文字・カーソルを読めない）の観測に、既定のAだけを
送り続ける状態を `blind_a_streak` として保存する。`brains/hanjuku/bot.py` が
`month_audit.observe(..., actions=actions)` でその観測の入力を渡す（`actions=None` の
呼び出しは評価しない）。

- **会話・イベント系 phase は対象外**: `dialogue` / `event` / `concert` / `title_or_intro` /
  `title` / `transition` / `shop` / `month_menu`。g1373 の約2.5時間では、unknown/text で
  Aを送った約1,060件のほぼ全てがこれらの phase の文字送りで、それ以外の phase で3回以上
  続いたのは field_menu の3件だけだった。
- 連続回数: 通常 phase は **6回**（`BLIND_A_THRESHOLD`）、戦闘 phase
  （`battle` / `battle_intro`）はコマンド欄の「こうげき」を盲目に確定しうるので **3回**
  （`BLIND_A_BATTLE_THRESHOLD`）。画面が読める種類に変わる、A以外のボタン、phase 変化、
  30秒の空白で連続は切れる。入力なしの保留（`actions=[]`）は連続を保つが数えない。
- 1回の連続につき1件。同じ `(chapter, phase, screen_kind)` は900秒cooldown。
- 記録: phase・画面種別・A回数・継続秒数・直前120秒の決定。**画面の種類は特定しない**。
  題名は `[半熟英雄] 読めない画面でAを連打: ch<章> <phase>`。
- **ボス窓は別扱い**: 卵保有の将軍がボスへ突入して卵の決定がまだ無い間（`boss_entry_eggs`
  が有効）は、phase に関わらず `unknown`/`text` へのA連続を数え、連続は phase ではなく窓
  （`phase=boss_window`）で数える。g1373 ブカティーニでは戦闘メッセージ（「…のこうげき」）が
  `dialogue` と分類され、phase が dialogue / field / transition を行き来したため、phase 単位の
  連続は積み上がらない。突入の会話だけでAが6回ほど要るので閾値は **20回**
  （`BLIND_A_BOSS_THRESHOLD`）。卵の決定が出て窓が閉じれば通常の判定に戻る。
- **Aは止めない**: unknown/text は会話・文字送りでも出るため、判定中にAを止めると
  読めない場面で進行が止まる。検出と診断だけを入れ、入力は変えない。

### 診断フレーム（画面の種類を後から特定するため）

g1373 2026-11-29 のブカティーニでは、ボス戦のコマンド欄が配信に出ている時刻に記録は
`text`/A だった。コマンド欄が完全に出たフレームが保存されておらず、判定の再現ができなかった。

- ボス突入（`boss_entry_eggs`）か `blind_a` 連続の間、`text` / `unknown` /
  `boss_attack_started` の観測のフレームを `hanjuku_frames/diag/<epoch_ms>-<画面種別>-<ボタン>.png`
  に残す（新しい800枚に有界。読める画面は既存の `decision-NNN.png` が担当）。
- 起票時に、ボスは突入以降の先頭60枚、A連打は直近30枚を
  `hanjuku_month_audit_frames/<incident_id>/` へコピーし（新しい5件分に有界）、issue 本文には
  VM上の場所と枚数だけを書く。**画像は issue に載せない**。
- フレームが残っていない場合は本文に「保存なし」と書く。

## 野営放置（3ヶ月以上連続）（v1410）

`general_statuses.statuses` で `location=camp` の将軍を月ごとに追跡し、
同じ将軍が**3ヶ月以上連続**で野営のままなら `camp_abandoned` を1回保存する。

- 現在の月は `general_statuses` のcamp行で判定する。月が変わってもcamp行が
  残っていれば継続月数を+1し、城・行軍・死亡（hp<=0）・一覧から消えた場合は
  その滞在を終了する。
- 初回導入時は `camp_status_seen.actors[name].tick` と
  `month_start_tick` / `month_durations` から通過した月境界数を推定し、
  すでに3ヶ月以上の滞在は即時記録する。それ以外は月境界で数える。
- 一度issue化した滞在は `reported` で再発行しない。城へ戻った後に再び
  野営になった場合は新しい滞在として1ヶ月から数え直す。
- 将軍・継続月数・初回tick/月・HP・卵・壊れ・状態文・城候補・最終観測tick・
  現在のflow/計画/在城/統計を1件32KB以内で保存する。
- 題名は `[半熟英雄] 野営放置: ch<章> <将軍> (<n>ヶ月)`。
- issue発行はbotのseal時callback（v1257以降）と同じ。

## 築城可能なのにキャンセル/月一終了（v1410）

月一メニューの `month_done` / `month_confirm`、または terminal な
`chikujou_declined` / `chikujou_leftover` の時点で、**資金・将軍・未試行の
所有城がそろって築城可能**なら `chikujou_available_at_end` /
`chikujou_cancelled_with_resources` を保存する。

- 判定は `strategy.economy._chikujou_reserve` / `_chikujou_candidates` /
  `_chikujou_affordable` と同じ条件を使う。
- 候補は所有城のうち、`chikujou_tried`・`chikujou_upgrades`・
  `chikujou_max_level_seen`・`chikujou_castle_unavailable` を除外。
- 城に将軍がいることは `world.garrison` または
  `general_statuses.location=castle` で確認する。将軍不明ならissue化しない。
- `month_done` / `month_confirm(うむッ!)` は「月一終了」、
  terminal declined/leftover は「キャンセル」として1回だけ保存。
- docich#6242: `month_confirm` は退出確認専用になり、armed exit
  （`observed_metric.exit_armed`）または同月 `month_done` の証拠がある
  場合だけ月一終了として扱う。商人入口・月一取引の支払い確認・未所有の
  確認など他の yes/no は `month_yes_no_confirm` として記録され、
  この監査の対象決定には含まれない。
- 同じ章・月は1回だけ。所持金・必要残し・候補・試行済み・増築済み・
  flow/計画/在城/統計を1件32KB以内で残す。
- 所持金または必要予約が未読なら、`CHIKUJOU_AFFORDABILITY_WAIT` 回だけ入力せず再観測する。読み直せた場合は通常判定へ戻り、上限後は支出せず `chikujou='unverified'` で月を閉じる。
- 終端の `chikujou_affordability_unverified` がある月は、築城可能条件を後から満たして見えても confidence を `medium` にし、資金確認未完了として表示する。途中の wait 記録だけでは降格しない。
- 題名は `[半熟英雄] 築城可能なまま月一終了: ch<章> <月>` または
  `築城可能なのにキャンセル: ...`。

## ボスフェーズで月内ボス出撃ゼロ（v1410）

月を閉じた時点で `_boss_phase` が成立している（通常城をすべて確保し、ボス城が
残っている）のに、その月の **ボス向け出撃が0** の場合、
`boss_month_zero_sortie` を保存する。

- ボス向け出撃は `order_launched` / `sortie_departed_observed` /
  `sortie_launch_confirmed` / `sortie_launch_unconfirmed_kept` のうち、
  `target` が `chart.boss_sites(chapter)` に一致するか `purpose='boss'` のもの。
- 月内の全出撃が0でボスフェーズでも、汎用 `zero_sortie` ではなく
  `boss_month_zero_sortie` を優先する。
- ボス向け出撃が1回でもあればこのissueは出さない。
- ボス名・残りボス城・月内ボス出撃数・フェーズ開始tick・観測回数・
  計画/在城/flow/統計・決定を1件32KB以内で保存。
- **遅いフェーズ開始のトリアージ:** `confidence=high` は月全体の観測完全性を示し、
  ボスフェーズに十分な出撃時間があったことまでは示さない。
  `boss_month.started_at` と `month_summary.closed_at` の差、および
  `boss_month.observations` でフェーズの実時間・観測数を確認する。
  月末直前に始まったフェーズは、月内ボス出撃ゼロという事実の記録として扱い、
  出撃失敗の証拠とは断定しない。最低継続時間を設ける場合は、実測した出撃所要時間に
  基づく別の受入条件を決めてから変更する。
- 題名は `[半熟英雄] ボスフェーズで月内ボス出撃ゼロ: ch<章> <ボス名>`。
- 既存の「ボスフェーズでボス戦闘ゼロ（600秒）」とは別シグネチャ。

## 出撃ディスパッチ待ちの計測（v1392）

`order_dispatch_since` は pending 注文が `order_start` に届くまでの待ちを
観測tickで計測する。`map_step` の dispatch ブロックが注文を確定した時点で
シードされ、`order_start` 記録・pending 消滅・`next_order` が開始可能な
注文を見つけられなかった時点で解除される（月の種別によらず動作）。

- ボスフェーズ: 待ちが `ORDER_DISPATCH_STARVE_TICKS`（60観測・約90秒）を
  超えると `order_dispatch_starved` を1エピソード1回記録し、繰り返し前景
  ワーク（全体マップ調査・SELECTリフォーカス・新規野営帰還）を1フレーム
  譲る（#5077）。
- 通常月・争奪月（v1392〜）: 同じ待ち上限を計測し、超過時に
  `order_dispatch_starved` を1エピソード1回記録する。記録の
  `observed_metric.boss_phase` が `false` で、**譲りは発火しない**
  （前景ワークの挙動は不変）。同一エピソードがフェーズ境界をまたぐ場合は
  両側の記録が残る。
- 読み方: 月の `decisions.counts.order_dispatch_starved` が正なら、マップの
  譲り判定へ届く観測があった上で pending 注文が60観測以上 `order_start`
  に届かなかったことを意味する。`boss_phase` フラグと月の `kind` /
  `_boss_phase` 判定で「譲りが発火したボスフェーズの枯渇」と「通常月の
  枯渇」を読み分ける。記録が無くても健全とは限らない — 戦闘等で譲り判定
  自体に届かなかった月、pending 注文が無かった月、または全 pending が
  開始不能で待ちが解除され続けた月では記録は残らない。
- 目的（#5125）: `order_start=0` の月で「pending 注文が dispatch ブロックに
  届かなかった」のか「全注文が開始不能で弾かれ続けた」のかを、次回以降の
  監査レコードで切り分けるための観測点。

### pending 命令の阻止ゲート記録（docich#6038）

`next_order` が開始可能な命令を1件も返せなかった観測では、残っていた
pending 命令ごとに `order_start_blocker` の最初の阻止条件を
`order_start_blocked` として記録する（ボス経路の `boss_order_no_start`
と同じ署名 dedup・時間窓 `ORDER_DISPATCH_STARVE_TICKS` の有界方式）。
ボス城対象の命令はボスフェーズ中は `boss_order_no_start` が担うため
こちらでは重複記録しない。

- 読み方: 月の `decisions.counts.order_start_blocked` が正なら、dispatch
  が空振りした観測があったことを意味する。`decisions.counts` の
  `order_start_blocked:<ゲート名>` キーがゲート別の件数、監査行の
  `blocked` フィールドが命令ごとの step・blocker・status を保持する。
  `order_dispatch_starved` と併せて読むと「届かなかった」のか
  「届いたが全て弾かれた」のか、その弾かれたゲートが分かる。
  v2537以降の `boss_order_no_start` には `start_stage` も残る。
  `initial` は初回のボス注文開始前、`post_order_start` はボス注文開始後で
  突入記録なし、`post_entry` はボス突入後、`post_entry_unmeasured` は
  突入後に勝敗の win/loss を実測しないまま閉じた後の再送停滞を示す。監査行の
  `boss_no_start<kind=...,stage=...>` で同じ値を読める。

### フェーズの月内カバレッジが短い月は出さない（v1551・docich#5120）

ボスフェーズが月の終わり際に始まっただけの月は、ボットにボス出撃を起こす
猶予が無かったので「出撃ゼロ」を停滞の証拠にできない。月を閉じる時点で
`_boss_month_coverage` がフェーズの月内カバレッジを計算し、
`MIN_BOSS_PHASE_SECONDS`（90秒）と `MIN_BOSS_PHASE_OBSERVATIONS`（20観測）の
両方を満たさない月は `boss_month_zero_sortie` を発行せず、
`boss_month_zero_unverified`（confidence `low`・理由 `short_boss_phase`）へ
格下げする。

- カバレッジは `_close_month` の時点の `state['boss']` トラッカー（月内の
  最終観測までの状態。境界観測は月を閉じた後に `_track_boss` で更新される）
  から計算する。
- フェーズが月の途中で始まった場合の月内秒数は `close_at − started_at`、
  月内観測数はトラッカーの `observations`。前月から継続するフェーズは
  月全体を覆うので、月内秒数は `close_at − first_at`、観測数は月の全観測数。
- 月内トラッカーが無い（境界で初めてフェーズを観測）・別エピソードの
  トラッカーしか残っていない月はカバレッジを証明できないため、同じく
  unverified に格下げする。
- 90秒は出撃ディスパッチの飢餓猶予（`ORDER_DISPATCH_STARVE_TICKS` 相当）
  であり、これより短い窓では pending 注文が `order_start` にすら届かない
  可能性がある。20観測は月監査の `MIN_OBSERVATIONS` と同じ証拠密度の下限。
  観測数だけの下限（例: 60観測）だと観測周期に依存し、密観測で数秒だけの
  フェーズを「十分」と誤認するため、時間と観測数の両方を要求する。
- このガードは月クローズ時の分類だけに効く。`boss_phase_no_battle` など
  フェーズ継続中に発行されるシグネチャ（#5077/#5082 系）は対象外で、
  トラッカーは翌月へ持ち越される。ボス出撃が1件でもある月は従来どおり。
- カバレッジは record の `boss_month.in_month_s` / `in_month_observations`
  / `phase_sufficient` に残り、render の「ボスフェーズ月次」節にも
  `月内フェーズ: <秒>秒 / 観測 <n>回` として出る（不足時は
  `（出撃猶予不足・docich#5120）` 付き）。格下げでも証拠は消えない。

## 帰還で「きかん」を選択（v1410）

野営からの帰還は owner 指示（2026-11-19）で **きかんを使わず、全体マップ（Y）で
自軍城へ直接戻る**。`camp_recall_cursor` の実カーソルが `choice='きかん'` かつ
`move='here'` になったら、修正対象として `recall_kikan_selected` を保存する。

- いどう・Yジャンプ・可視城移動は対象外。
- 将軍・帰還先goal・野営位置・stage・カーソル位置・choice/move・
  `y_jumps` / `y_jumped`・理由・flow/計画/在城/統計・決定を1件32KB以内で保存。
- 同じ `(chapter, goal, general, camp)` は900秒cooldown。
- 題名は `[半熟英雄] 帰還で「きかん」を選択: ch<章> <将軍または帰還先>`。
- 期待する帰還手段（Yジャンプ）を本文に明記する。

## 画面停滞でコーナー停止（v1410）

`screen_stalled` / `input_stalled` でHanjukuコーナーが終了し、スロットが
ローテーションへ戻る直前に、`corner_stalled` のrecordを1件保存する。

- コーナーownerの `retro_corner` が terminal evidence を検証した後、
  `_finish_locked` の直前に `month_audit.record_corner_stall` を呼ぶ。
- 画面停止の理由・無変化秒・actions_sent・phase・bot_version・章/月・
  runtime/generation・rotation_request_id・terminal evidence（frame/tick）・
  現在のflow/計画/在城/統計・直前120秒の決定を1件32KB以内で保存。
- 題名は `[半熟英雄] 画面停滞でコーナー停止: ch<章> g<generation>`
  （input_stalledは「入力停滞」）。同じruntime/reason/frameは1回だけ。
- 記録・issue発行の失敗はteardownを止めず、stderrへ固定コードを出す。
- 既存の「ボス戦闘ゼロ」「月内出撃ゼロ」などとは別シグネチャ。

## 戦況の膠着で打ち切り（スピードラン, 2026-12-23）

スピードランが前進なし2時間（第4・9・10・12話は4時間）で試走を打ち切った（`terminal_reason=battle_stalemate`、[`hanjuku-speedrun-corner.md`](../features/hanjuku-speedrun-corner.md) の「膠着の打ち切り」）とき、ローテーションへ戻る直前に、`battle_stalemate` のrecordを1件保存してIssueにする。

- コーナーownerの `retro_corner` が terminal evidence を検証した後、`_finish_locked` の直前に `month_audit.record_stalemate` を呼ぶ（スピードラン側のモジュールだけが持つ。通常版は膠着で終わらない）。
- `corner_stalled` の画面・入力停滞とは別のkind・題名・シグネチャ。画面も入力も動いているため、無変化秒は持たない。
- 保存する内容: 前進なしの秒数・上限・到達した段階の数（`hanjuku_rta_progress.json` と終端の時計）・最後の前進の種類と時刻・この章の城の同時保有の最高・封印・四季王・ボスのHP段階・ボス撃破・奪取と失城・runtime/generation/bot_version/phase/actions・terminal evidence（frameのハッシュと観測数）・直近30分の決定（最後の30件と内訳）・flow/計画/在城/統計を1件32KB以内。
- 題名は `[半熟英雄] 戦況の膠着で打ち切り: ch<章> g<generation>`（スピードランは `[半熟英雄スピードラン]`）。同じruntime/generation/frameは1回だけ。fingerprintは章単位なので、同じ章の再発は開いているIssueへのコメントになる。
- 記録・Issue発行の失敗はteardownを止めず、stderrへ `[hanjuku-stalemate-audit] status=failed` を出す。
- 起票の入/切は `corner_issue_setting` の `--game hanjuku-speedrun`（既定は入）。
- 反映: 呼び出し側の `retro_corner` と `month_audit` は hotload の対象外（[`hanjuku-hotload-boundary.md`](hanjuku-hotload-boundary.md)）。deploy は稼働中のコーナーのプロセスを入れ替えないので、deploy 前から動いているコーナーは旧コードのままで、その試走が膠着で終わっても起票されない。deploy 後に始まるコーナーから効く（新しいプロセスが新コードを読む）。

## 戦闘Bメニューの無駄な開閉（v1410）

戦闘中に `battle_menu` が開いた後、`卵`・`切り札`・`退却`・`奥の手` を
一度も実行せずにBで閉じた場合、`battle_menu_wasted` を保存する。

- 監査は `screen_kind='battle_menu'` の観測で開を記録し、次に画面が
  battle_menu から離れた観測のclose決定で判定する。
- actionは `battle_egg_*` の実行、`battle_card_selected` 等、
  `battle_hero_retreat_select` / `battle_retreat_preempted_card`、
  `battle_okunote_*` の選択、`battle_survival_select` を数える。
- closeは `battle_egg_conserve`、`battle_survival_unavailable`、
  `battle_menu_rescue_exhausted/reclose`、`battle_card_remaining_unconfirmed`、
  `battle_egg_actor_unconfirmed`、`battle_menu_context_recheck`、
  `battle_command_incomplete`、`battle_card_menu_skipped_confirmed_kit`、
  `battle_okunote_egg_wait`、`battle_disabled_defense_probe` など。
- `battle_menu_close`（攻撃コマンドなし）と `battle_one_hit_menu_close`
  （敵が一撃）は正当なcloseなので対象外。
- 将軍・step・開閉時刻/秒・HP・close決定/理由・flow/計画/在城/統計・
  決定を1件32KB以内で保存。同じ章・将軍・stepは900秒cooldown。
- 題名は `[半熟英雄] 戦闘Bメニューを無駄に開閉: ch<章> <将軍>`。

## 切り札在庫があるのに非携行で出撃（v1410）

フィールド在庫 `card_stock` に正数の切り札があるのに、attack/retake/bossの
出撃が切り札を1枚も携行せずに成立した場合、`sortie_without_cards` を保存する。

- `order_launched` / `sortie_departed_observed` / `sortie_launch_confirmed` /
  `sortie_launch_unconfirmed_kept` を対象。
- move / house / repair / defend / recall は対象外。
- 携行ありは実測kitで判定する。証拠は `rare_card_kit` / `strong_card_kit` /
  `dropper_card_kit` の補助キット、発射recordの `cards` / `card` /
  `cards_selected` に加え、出撃確認が保存した `order_context[step]` の
  `observed_metric.cards`、確定出撃スナップショット
  `world.launched_orders[step]` の `departure_binding.cards`
  （binding付きsnapshotの `cards` も同じ実測値）、および同一stepの
  `sortie_confirm` decision の `cards`（#5118/#5249）。
- 在庫は `card_stock` の正数。計画 `chart_plan.orders[].cards` は
  「計画」であり、実携行の証拠にはしない。`departure_binding` を持たない
  `launched_orders` snapshot の `cards` も計画値の可能性があるため証拠にしない。
  実測kitが空または未読（blind approve等）の出撃を分類する。
- 明示的な実測レシート（`order_context.observed_metric.cards`、
  `departure_binding.cards`、同一stepの `sortie_confirm.cards` 等）が空なら
  `sortie_without_cards` として high confidence / auto-file する。
- レシート自体がない（blind approve、legacy snapshot等）場合は
  `sortie_kit_unconfirmed` として low confidence / auto-file=false で保存し、
  携行を「なし」と断定しない。後続の実測空レシートは別cooldownで検出する。
- 将軍・step・purpose・出撃元/対象・在庫・計画cards・flow/計画/在城/統計を
  1件32KB以内で保存。同じ章・step・将軍は900秒cooldown。
- 題名は `[半熟英雄] 切り札在庫があるのに非携行で出撃: ch<章> <将軍>`。
- 既存の手動issue #2829 と同じ問題領域だが、自動検知用の別シグネチャ。

## 敗北/退却issueの再発コメント間隔（v1410）

`battle_loss_with_resources` / `battle_retreat_with_resources` は、
同一issueへの再発コメントのcooldownを汎用1時間から**15分**へ短縮する。
敗北・退却は同一ランで短時間に繰り返すことがあり、1時間のcooldownでは
直近の敗北がissueに反映されないため。

- 既存のoccurrence重複防止（同じincident_idはコメントしない）は維持。
- 汎用のzero_sortie等は従来どおり1時間。
- 変更は `COMMENT_COOLDOWN_BY_KIND` のkind別設定。

## 保存先

ランタイムディレクトリ（例: `run-local/runtimes/g1190-ch1v4/`）:

| ファイル | 内容 |
| --- | --- |
| `hanjuku_month_audit.json` | 進行中の月・pending incident（1KB程度、毎観測atomic write） |
| `hanjuku_month_audit.jsonl` | sealed incident（1件5〜15KB、4MBでrotate） |

`hanjuku_bot.json` には監査状態を追加しない（256KB制限とstate budgetに影響させない）。
incident は runtime_id / generation / bot_version / chapter / month / tick /
観測数 / max gap / 出撃内訳 / 計画 / 在城 / 行軍 / flow / stats / 決定内訳 /
前後30件 / signals / 証拠ファイル名を持つ。`decisions.counts` は観測窓内の全 decision 種を件数順で保持し、
`decisions.before` と `after.rows` は直近の行だけを別途制限する。リストは20件、文字列は160字、
1件は32KBで打ち切る。生ログ・例外文・環境変数・tokenは保存しない。

旧 top-30 集計で保存済み incident の counts は自動再集計しない。決定内訳の欠落を具体的に確認した記録は [VERIFY-5206](../../VERIFY-5206.md)、[VERIFY-5276](../../VERIFY-5276.md)、[VERIFY-5507](../../VERIFY-5507.md)。同じ欠落の可能性が記録されたものは [VERIFY-5444](../../VERIFY-5444.md)、[VERIFY-5339](../../VERIFY-5339.md)、[VERIFY-5399](../../VERIFY-5399.md)、[VERIFY-5307](../../VERIFY-5307.md)。元の decisions JSONL が残っていない過去分は、この要約だけから正確な件数を復元できない。

月を閉じた直後から300秒を after window として集計し、その間に出撃・奪取・
防衛が起きたかを `after` に残す。次の月境界が先に来た場合は early seal する。

## issue 発行（gh）

bot は GitHub に接続しない。記録がsealedになった後、`gh` が使える環境で
CLIを実行する。

```sh
# 一覧
HANJUKU_RUNTIME=/path/to/runtimes/g1190-ch1v4 \
  PYTHONPATH=src python3 -m docich.hanjuku.month_audit list

# 本文の確認（ネットワーク不要）
HANJUKU_RUNTIME=/path/to/runtimes/g1190-ch1v4 \
  PYTHONPATH=src python3 -m docich.hanjuku.month_audit render

# dry-run（投稿しない）
HANJUKU_RUNTIME=/path/to/runtimes/g1190-ch1v4 \
  PYTHONPATH=src python3 -m docich.hanjuku.month_audit file --dry-run

# 発行（投稿前に agent-guards/secret_scan.py を必ず通す）
HANJUKU_RUNTIME=/path/to/runtimes/g1190-ch1v4 \
  PYTHONPATH=src python3 -m docich.hanjuku.month_audit file --repo azumag/docich

# 変更のあったruntimeだけを定期発行（サービスは起動しない）
PYTHONPATH=src python3 -m docich.hanjuku.month_audit watch \
  --state-dir /path/to/state --interval 60
# cron等で1回だけ
PYTHONPATH=src python3 -m docich.hanjuku.month_audit watch \
  --state-dir /path/to/state --once
```

- `agent-guards/secret_scan.py` が見つからない場合は投稿しない（fail-closed）。
  場所は `AGENT_GUARDS` 環境変数、またはリポジトリの隣の `agent-guards/`。
- `gh auth status` が失敗する場合も投稿しない。
- ラベルは既存の `bug` と `auto-generated` を使う。新しいラベルは作らない。
- 題名は `[半熟英雄] 月内出撃ゼロ: ch<章> <主シグネチャ>`。同じ章・同じ
  主シグネチャの open issue があれば、新しいissueを作らずコメントする。主シグネチャは
  plan_starved / departure_failure / monthly_scan / camp_recall / battle / unread /
  no_source / stuck_march / ledger_unknown の優先順で1つ選ぶ（全signalsは本文に残す）
  （同じ incident の重複コメントはしない。コメントは1時間に1回まで）。
- `stuck_march` は `world.sorties` の status が `en_route` / `launched_unconfirmed` で、
  `age_ticks > 3000` の場合だけ付与する。`arrived` / `overdue` / `cancelled` / `closed` は
  行軍中として扱わない。
- 既知の追跡issueへ寄せたい場合は、本文の `fingerprint` を確認して手動で
  コメントする。自動closeはしない。回復は次の完全な月の `confirmed > 0` で
  確認する。

### 本番VMの記録を発行する場合

production VM のランタイムは読み取り専用で取得する。tracked file の編集や
production checkout 上の `gh` 実行はしない。

1. 対象ランタイムの `hanjuku_month_audit.json` と `hanjuku_month_audit.jsonl`
   を、ローカルの一時ディレクトリ（例: `runtimes/<runtime_id>/`）へコピーする。
2. そのディレクトリを `HANJUKU_RUNTIME` にして `render` / `file --dry-run` で本文を確認する。
3. `secret_scan` の clean を確認して `file` を実行する。

## botからの自動発行（v1410）

月内出撃ゼロ・ボスフェーズ無戦闘のsealed recordを保存した直後、**その観測を
実行しているbotプロセス**が、detachedの子プロセスで

```
python3 -m docich.hanjuku.month_audit --runtime <runtime> file --incident <id>
```

を起動する。子プロセスはbot終了後も継続し、botのマシンの `gh` でissueを発行する。
タイマーやGitHub Actionsは使わないため、コーナーが動いていない時間には何も実行しない。

- 対象は `auto_file=true` のrecord（zero_sortie high / boss_phase_no_battle high）だけ。
- 子プロセスは `start_new_session=True` で切り離し、botは待たない。
  入出力はruntime内の `hanjuku_month_audit_issue.log`（1MBでrotate）。
- 投稿前スキャンは `agent-guards/secret_scan.py` を優先し、無い場合は
  repo内の `ops/vm_actions/secret_scan.py`（vendored copy）を使う。
- `gh` はbotと同じユーザーの認証を使う。tokenはrepo・unit・envへ置かない。
- 同じrecordの重複起動は、sealed/pending状態とissue本文のoccurrence markerで防ぐ。
- 旧5分timerは廃止。`ops/vm_actions/disable_hanjuku_month_audit_timer.sh` が
  production deploy時に残存unitをdisable/removeする。

## 検証

- 合成ログ: `python3 -m pytest -q tests/test_hanjuku_month_audit.py`。
- 実ラン: 次の月境界で `hanjuku_month_audit.jsonl` に1件できること、
  `hanjuku-bot: month_audit_failed` が出ないこと、入力actionsとintervalが
  変わらないこと、`hanjuku_bot.json` のサイズが増えないことを確認する。
- 負の確認: 出撃のある月、partial、章替わり、stale ledger、短い月、gap>60秒で
  issue対象にならないこと。
- 本番: 次の月境界で記録を確認し、`render` の本文をレビューしてから `file`。

## 制限・ロールバック

- 月が2分未満、または観測が60秒以上途切れた月は `zero_unverified` になり、
  既定ではissue化しない。
- ランが月の途中で終了した場合、pending は次回観測または
  `python3 -m docich.hanjuku.month_audit finalize` で seal する。
- 監査ログは世代ディレクトリ内に残る。既存の `hanjuku_log_retention` は
  4ログのみを対象にしているため、監査ログの世代削除は follow-up とする。
- 問題が出た場合は `brains/hanjuku/bot.py` の `month_audit.observe` 呼び出しを
  外すか、`src/docich/hanjuku/month_audit.py` を revert する。ゲーム入力には
  影響しない（effectは `month_audit_failed` として記録されるだけ）。