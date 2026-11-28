# VERIFY-5854

対象: azumag/docich#5854「[半熟英雄] ボス戦に戦闘記録(mem['battle'])が作られず、卵・切り札の判断補助と会話ペース保留が効かない(構造)」

検証種別: read-only。コード修正・git 書き込み・gh コマンド・実フレーム再測定は行っていない。

## 結論

**(a) 実欠陥**

issue の中核主張は現行コードと整合する。ボス突入文の処理は `_plan_region(mem)['attack']` を書くだけで `mem['battle']` を作らず、`mem['battle']` を前提にする会話ペース保留・切り札補助・戦闘終了/監査の証拠がボス戦の開始直後には効かない。卵の選択判断そのものは `_plan_region` と `egg_rows` からボス戦を検出できるため、主な欠落は「コマンド欄へ到達するまでの競合対策」と「戦闘記録前提の補助」にあるという issue の整理は妥当である。

実フレーム PNG と本番 decision log は検証範囲外なので、実測値そのものの再計測はしていない。ただし、issue 本文の実測表は件数・順序の面で内部整合し、現行コードの必要条件とも矛盾しない。

## 検証基準点と行番号

worktree の `verify/5854` は issue 基準 commit `456faa6fc1` にある。公開 GitHub の commit 履歴では、この後に `58f8438` (#5851)、`8451e53` (#5852, v1616)、`b29177f` (#5853) が main に入っている。公開 commit ページの file tree では、

- #5851 は第5話ボスセル座標・`hanjuku_chart.py`・speedrun fork 再生成・関連テスト
- #5852 は `flows/post_month_status.py` / `flows/recall.py` / `state/regions.py` / `version.py` 等
- #5853 は 15分実況 (`hanjuku_periodic*`)

であり、本 issue が引用する `hanjuku/flows/battle.py`、`hanjuku/flows/battle_menus.py`、`hanjuku/os_layer/phase.py`、`hanjuku/os_layer/screen.py`、`hanjuku/orchestrator.py`、`hanjuku/month_audit.py`、`hanjuku/judgment/battle.py` は後続 commit で変更されていない。したがって、issue の行番号は現行 main でもずれていない。以下の行番号は現行 main にそのまま対応する。

## 根本原因 A〜E の確認

### A. ボス突入は `mem['battle']` を作らない — 確認

確認した現行行:

- `src/docich/hanjuku/flows/battle.py` L2457-L2510
  - ボス突入文 `...しょうぐんがボスじょうにせめこんだ!!` の処理は、ambiguous / hold-release / matched の各経路で `_plan_region(mem)['attack'] = {... 'entry_evidence': 'measured_boss_entry'}` を設定し、`[A]` を返す。`mem['battle']` は作らない。
- 同ファイル内で `mem['battle'] =` を検索すると 2 箇所だけだった。
  - 四季王パネル: L138-L150 (`observe_season_king_panel`、L94 開始)。`battle_start` を記録する。
  - 通常戦闘パネル: L789-L850 (`battle_step`、L715 開始)。L770-L780 で 2 回連続の同じ両名読みを要求し、L789 で記録を作り、L840-L847 で `battle_start` を記録する。
- `battle_step` は L715-L729 で `screen.battle` が無ければ記録を作らず返る。
- `src/docich/hanjuku/os_layer/screen.py` L835-L844 の `_battle` は、同じ行の左半分と右半分に名前+数字がある通常戦闘パネルだけを `Battle` として返す。ボス戦で見える縦積み HP 行は、この形式に合わない。
- 一方 `_egg_rows` は L1020-L1048 で縦積み行を読む設計であり、通常の左右並び戦闘パネルは L1032-L1033 で除外する。issue の「ボス戦では `screen.battle=None`、`egg_rows` だけ読める」という構造説明と一致する。
- `observe_entry_return` は L59-L76 で、`mem.get('battle')` が無く、管理画面系 kind (`ENTRY_RETURN_KINDS`) へ戻った突入を `battle_entry_expired` で閉じる。したがって、実際には卵戦メニューが出ていても `mem['battle']` 未作成なら「戦闘未開始」として閉じうる。

補足: `observe_entry_return` / `observe_season_king_panel` は `orchestrator.py` L2259-L2260 で毎観測に呼ばれる。`battle_step` は `kind == 'battle'` のときだけ L2532-L2533 で呼ばれる。

### B. 競合対策が `mem['battle']` 前提 — 確認

確認した現行行:

- `src/docich/hanjuku/flows/battle_menus.py` L1111-L1114
  - `_summon_scene` は `mem['battle']` が dict のときだけ `summon_scene=True` を立てる。記録が無ければ no-op。
- 同 L1122-L1160
  - `summon_dialogue_pace` は L1140-L1146 で、`phase == 'dialogue'`、`kind in ('text','unknown')`、actions が `[A]`、`battle` が dict、かつ `battle.get('summon_scene')` を要求する。`mem['battle']` が無いと必ず素通りする。
- `src/docich/hanjuku/orchestrator.py` L2712-L2722
  - `summon_scene = bool(battle.get('summon_scene') or mem.get('summon_scene'))`。
  - `mem['summon_scene']` への代入は hanjuku 以下に見つからず、実効的には `battle.get('summon_scene')` 依存である。

したがって「`summon_dialogue_paced` が `battle_start` の後にしか出ない」という実測主張は、コード上の必要条件と一致する。

### C. `phase.classify()` はボス戦コマンド欄を `battle` と判定しない — コード上確認、実測は範囲外

確認した現行行:

- `src/docich/hanjuku/os_layer/phase.py` L92-L105
  - `battle` の条件は、左 `(16,174,113,191)` の紙色率 > .65、右 `(146,174,234,191)` の紙色率 > .55、かつ `_battle_panel_border`。
  - issue 本文の「ボス戦コマンド欄は右が緑の黒板なので右側条件を満たさない」という説明は、この条件構造と一致する。

実フレーム再測定は指示どおり行っていない。したがって「10枚すべて battle 0件」という測定値自体は再確認していないが、少なくとも右側が紙色でない画面を `battle` から外す条件は現行コードに存在する。

重要なスコープ: `phase` が `battle` にならないこと自体は、完全に出た卵戦メニューの owner 到達を直接は塞がない。owner 分岐は `kind == 'egg_battle_menu'` を見ている (`orchestrator.py` L2540-L2541)。`phase` の影響は、issue の挙げる `orchestrator.py` L1906、`month_audit.py` L73 の `BLIND_A_BATTLE_PHASES`、`summon_dialogue_pace` の `phase != 'dialogue'` 条件などに限られる。この意味で、C は構造欠陥の一部だが、「メニューを読めない直接原因」と混同しない方がよい。

### D. 完全に出たコマンド欄は `screen.py` が phase に関係なく読める — コード上確認、実測は範囲外

確認した現行行:

- `src/docich/hanjuku/os_layer/screen.py` L1215-L1224
  - `parse` は最初に `lines` / `text` / `battle` を組み立てる。`text` の構築自体は `phase` に依存しない。
- 同 L1271-L1281
  - `menu_rows` 等があれば `egg_rows = _egg_rows(frame)` を読む。`phase` による直接の除外はない。
- 同 L1522-L1557
  - `classify_text` は、スクロール済み卵戦箱、mixed box、または `こうげき` / `もうこうげき` / `たまごをつかう` の文字列から `egg_battle_menu` を返す。ここにも `phase` 条件はない。
- 同 L1128-L1147
  - `_partial_monster_menu` は表示途中の断片を読もうとするが、`screen.egg_rows` または再計算した `_egg_rows(frame)` を必要とする。issue の「スライド途中 063/065 では縦積み HP が見えていても `egg_rows` が空なので pending に落ちない」という説明と構造的に一致する。

したがって、完全に出たメニューが読めないことが主因ではなく、読めないのはスライド途中という issue の整理はコードと矛盾しない。個別 PNG での再測定はしていない。

### E. 卵の選択ロジックは記録なしでも動く — 確認

確認した現行行:

- `src/docich/hanjuku/flows/battle_menus.py` L3131-L3164
  - `battle = mem.get('battle') or {}` としつつ、`attack = _plan_region(mem).get('attack') or {}` と `screen.egg_rows` を読む。
  - `boss_fight` は `_boss_battle(battle)` だけでなく、`chart.is_boss_castle(attack.get('castle'))` または敵行のボス名でも真になる。したがって `mem['battle']` が無くても、突入先城か敵行からボス戦を判定できる。
- 同 L3188-L3190
  - `boss_fight` かつ `wants_egg` でなければ卵使用側へ倒す。
- 同 L3216-L3219
  - `boss_fight` なら learned attack ではなく `use_egg` を選ぶ。
- `tests/test_hanjuku_boss_egg_use.py` L51-L89
  - #5848 で入った回帰テストが、ボス戦で attack 経験や stale latch より卵使用を優先することを確認している。

issue に未検証とあった「#5848 で分岐が変わったか」は、コード上は変わっている。#5848 の diff でも `boss_fight` 追加と `use_egg` 強制が入っている。ただし、本番でのラズベリー/バーミセリ相当ケースが v1615 以後にどう動くかは未実測のままである。

## 切り札関連 (issue F) の補助確認

issue の検証対象は A〜E だが、方針案評価に必要なので F もコードだけ確認した。

- `src/docich/hanjuku/flows/battle_menus.py` L1288-L1315
  - `_remaining_carried_cards` はまず `cur.get('planned_cards')` を見て、無ければ `_confirmed_carried_kit(mem, cur)` を見る。
- `src/docich/hanjuku/judgment/battle.py` L1403-L1415
  - `_confirmed_carried_kit` は `cur.get('step')` から order を引く。`cur` が空 `{}` や `step` 無しなら `None` で、携行札は分からない。
- 同 L85-L113
  - `_boss_tactics_allowed` は `cur.get('entry_evidence') == 'measured_boss_entry'` を主要な許可証拠にする。`mem['battle']` が無ければこの証拠は戦闘側へ引き継がれない。
- `battle_menus.py` L3418-L3423
  - 召喚戦で切り札行を下スクロールする許可の一部は `chart.is_boss_castle(battle.get('castle'))` を見る。空の battle では成立しない。
- `battle_menus.py` L3695 および `flows/battle.py` L2153-L2163
  - `battle_boss_card_missed` は戦闘記録 `battle/cur` の内容を前提に記録される。`month_audit.py` L4162-L4180 の `_track_card_miss` はこの decision だけを拾う。
- `month_audit.py` L1761-L1770
  - `boss_entry_eggs_unused` は `resources=['egg']` 固定で、切り札を見ていない。

したがって「切り札側も戦闘記録なしでは見えにくい/動きにくい」という構造指摘は妥当。ただし `_card_usable_in_battle` 自体は非 boss-only card を常に許すため、単体では全切り札を禁止するわけではない。主な断絶は `planned_cards` / `step` / `castle` / `entry_evidence` が入った戦闘記録が無いことにある。

## 実測表の内部整合

issue 本文の表だけで再計算できる範囲では、主張は一致する。

- `battle_start` なし: マンゴスチン、タピオカ、フェットチーネ 03:10、ユイートルの 4 件。
- `battle_start` ありのオフセット: +90, +91, +109, +109, +135, +165, +166 秒。範囲は +90〜+166 秒で一致する。
- 最初の `egg_battle_menu` 時点で `battle_start` 未発生なのは 8 件である。アテナ (+90 → +118) とライム (+109 → +139) は順序が逆で、issue 自身が「別戦闘の可能性」と注記している。この慎重な扱いは妥当。
- `battle_entry_expired` は 7 件。そのうちブカティーニ以外の 6 件は `egg_battle_menu` を読んでいる。表の数えと一致する。
- `summon_dialogue_paced` 3 件がすべて `battle_start` 後という主張は、B のコード必要条件と整合する。
- ブカティーニで `egg_battle` / `battle_egg_*` が 0 件なら、卵判断ロジック以前にコマンド欄 owner へ到達していないという整理は自然である。ただし、「A がコマンド欄に届いた」という競合仮説は、issue 自身も未実証としている。今回は実フレーム再測定をしないため、この点は未確認のままである。

## 方針案の評価

### 1. ボス突入時に `mem['battle']` をシードする — 方向は妥当だが、本文どおりの単純実装は不足

方向性は妥当である。会話ペース、切り札許可、携行札、battle 監査、誤った `battle_entry_expired` の抑制は、いずれも `mem['battle']` の有無に強く依存しており、ボス突入時に何らかの pre-combat battle record を用意するのは根本対応として最も近い。

ただし、実装には少なくとも次の修正・設計確認が必要である。

1. **通常パネル到着時に start HP が補完されない**
   - `_card_battle_reading` は `flows/battle.py` L405 で現在 HP を更新するが、`start_enemy_hp` / `start_ally_hp` を未設定時に埋めない。
   - 「後で通常戦の読み取りが来たら既存の更新に任せる」だけでは、開始 HP 依存の判断が未補完のまま残る。最初の完全パネルで start HP を埋めるか、seed であることを明示して扱う必要がある。

2. **第4話の四季王経路を壊しうる**
   - `observe_season_king_panel` は既に `mem['battle']` があり、かつ `panel == 'season_king_stack'` でない場合、L126-L129 で新規四季王記録を作らない。
   - 全ボス突入で一律に `enemy='四季王'` などを seed すると、既存の四季王専用救済が起動しなくなる危険がある。第4話は除外するか、四季王パネルで seed を正しい王へ置き換える経路が必要である。

3. **敵名は突入文から測れない**
   - ボス突入文には将軍名と「ボスじょう」しか無い。通常章なら `chart.BOSSES[chapter]` から推定できるが、第4話は個別の四季王、後半章は形態・boss general の扱いがある。
   - evidence 規律に従うなら、seed の敵名は measured ではなく expected/derived と区別するか、最初の HP/卵行で確定する必要がある。

4. **誤った `battle_result` / card miss を生む危険**
   - seed 後に管理画面へ戻ると、`observe_entry_return` ではなく `battle_end` 側へ進み、HP 未読のまま `battle_result outcome='unclassified'` が出る。
   - さらに `_boss_card_left_unused` (`flows/battle.py` L1837-L1870) は HP や交戦開始の証拠を要求しない。seed に `planned_cards` を入れると、実際には戦闘へ入らなかった突入でも `battle_boss_card_missed` が出る恐れがある。
   - seed は `panel='boss_entry_seed'` や `precombat=True` などで区別し、交戦証拠が無い終了では card miss / battle_result / battles_started を通常戦と同じ扱いにしない必要がある。

5. **`battle_start` / `battles_started` をいつ記録するか**
   - 現行の `battle_start` は HP パネルまたは四季王パネルの実測を意味する。seed 作成時に即記録すると実績カウントと監査入力が歪む。
   - issue の注意どおり、seed 作成と `battle_start` 記録は分けるべきである。

6. **`summon_scene=True` の無条件付与は影響が広い**
   - これにより boss entry 直後の会話 A が pace 対象になる。競合防止には必要だが、召喚場面でない通常のボス会話にも効く。
   - `summon_dialogue_pace` は条件を外れると `summon_dialogue` を pop するため、phase が dialogue/field を往復する画面では looks がリセットされうる。上限なしに保留が続く経路がないか、実装時に bounded escape を明示する必要がある。オーナー条件「保留は上限付きで進行を止めない」への適合確認が必須。

総合すると、seed 方針は正しいが、「ただ `mem['battle']` を作る」ではなく、pre-combat seed・初回 HP 確定・四季王・未交戦終了・監査抑制を一体設計する必要がある。

### 2. スライド途中のボス戦コマンド欄を pending 扱いにする — 妥当。phase を直接変えない方針も妥当

この手当ては必要である。seed しても OCR がスライド途中を読めなければ、最初のコマンド欄へ安全に到達できない。`phase.classify()` の `battle` 条件を広げると、title episode 終了・blind-A 監査・dialogue pace など `phase` 消費者へ波及するため、狭い kind を足す方が影響を限定できる。

一方で注意点がある。

- 現行 `_partial_monster_menu` は `egg_rows` を必要とする。issue の 063/065 は HP 欄が見えても `egg_rows` が空なので、この条件だけを緩めると誤検知が増える。縦積み HP 欄の位置・敵メッセージ・右端のコマンド断片など、複数の形状証拠を要求する必要がある。
- 上限到達後に B を送る既存 `battle_menu_pending_step` をそのまま使うかは要検討。卵戦コマンド欄で B がキャンセル/無効/別遷移のどれになるかを実測なしに決めない方がよい。`monster_menu_pending_step` のように上限後は owner を手放して通常経路へ戻す方が安全な可能性がある。
- 代替の「フレームが変わる間は保留」は、戦闘アニメーションや点滅でフレームが常に変わる画面を長く保留しうる。固定回数・秒数の硬い上限が必須で、第一案の狭い pending kind を優先すべきである。

### 3. 切り札監査と遷移 — 妥当だが false positive 防止が前提

`boss_entry_eggs_unused` が `resources=['egg']` 固定なのは現行コードどおりなので、切り札を持って突入して使わず終わるケースを別 resource で見る方向は妥当である。

ただし、携行していなかった将軍まで起票しないよう、少なくとも `planned_cards` か `departure_binding` の確定携行を要求すべきである。また、上記の seed 設計と連動して、「交戦証拠のない突入」まで card miss にしない条件が必要である。

### 4. 実 PNG 回帰テスト — 妥当だが現時点では欠損

完了条件として必要である。特に C/D と pending kind はピクセル形状の問題であり、合成テキストだけでは誤検知・見落としを検証できない。

ただし issue 本文のとおり、対象 PNG は現在手元に無い。今回の検証でも再測定していない。したがって、この acceptance を満たす修正は、今後回収できる診断フレームまたは同等フレームのフィクスチャ化を前提にする必要がある。回収できるまでは「完全な完了条件を満たした」とは言えない。

## 未決・未確認の点

- 実フレーム PNG の再測定、本番 decision log の再検索: 指示どおり未実施。
- 「text と判定したフレームで決めた A がコマンド欄に届いた」競合仮説: 未実証のまま。
- 突入 +90〜+166 秒の `battle_start` がボス戦の続きか別戦闘か: 未確認。
- アテナ/ブカティーニが HP0 まで戦ったか: 未確認。
- ボス突入時に各将軍が切り札を実際に携行していたか: 未確認。
- `hanjuku_speedrun/` 側複製への同種対応が必要か: 今回は修正しないため未判断。公開 #5851 で fork 再生成が行われているため、修正時には core と fork の freeze/sync 方針を確認する必要がある。
- v1615 以後の本番で、ラズベリー/バーミセリ型の `battle_egg_general_attack` が再発するか: 未実測。

## 最終判定

**(a) 実欠陥。**

issue の根本原因 A〜E は現行コードで裏付けられる。実測値そのものは再計測できないが、表の件数・順序は内部整合し、コードの必要条件とも一致する。方針案の方向（pre-combat seed + 狭い pending kind + 切り札監査拡張 + PNG 回帰）は妥当だが、seed 実装は start HP 補完・四季王・未交戦終了・card miss 抑制・battle_start 記録タイミングを別途設計しないと、新しい false positive や第4話回帰を生む。
