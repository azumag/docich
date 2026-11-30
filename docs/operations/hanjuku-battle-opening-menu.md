# 半熟英雄: 戦闘開始時の資源メニュー開示（#5959）

## v1668 の変更

issue #5950 の検証で確認された実欠陥への対応。戦闘へ入っても一度も
コマンドメニューを開かず、低HPで卵・切り札を所持する将軍がそれらを
使わないまま敗北する経路があった（味方HP13・卵所持でベーグル戦に敗北）。
戦闘は必ずHP>0で始まる（owner 2026-11-30）ため、「初回観測がHP0」は
観測ギャップであり開始HP0の証拠ではない。

`judgment/battle.py::_opening_resource_menu` が、敵HPと味方HPが共に
開始値のまま（= どちらもまだダメージを受けていない開幕）の完全パネルで、
次を全て満たす戦闘に限り開幕メニュー窓を返す:

- 味方HPが最大HPの7割以下（`OPENING_RESOURCE_MENU_MAX_HP_TENTHS = 7`、
  最大HPは char.csv 基準・主人公は `ref_ally_hp`）
- 卵の観測残数が正数、または `planned_cards` が残っている
- 救済・退却・開幕札・防衛キット読みの各経路が先に処理するため、
  それらが発火しなかった戦闘だけがここへ届く

`flows/battle.py::_opening_resource_menu_open` が窓を
`OPENING_RESOURCE_MENU_LIMIT = 2` 回まで実行し、`_human_menu_open` で
Bを送る。`cur['survival']` を既存の `_survival_state` で用意するため、
観測されたメニューは既存の `_survival_menu`（卵・切り札・温存判定）に
そのまま渡る。選択とその上限は既存経路のまま。

## 対象外の戦闘開始形（区別して記録）

メニュー経路が異なる開始形は対象外とし、従来どおりの扱いを維持する:

- `event_duel`（月イベ一騎打ち: Bメニュー自体が無い）
- `egg_battle` / `mem['egg_battle']`（卵戦闘突入後）
- `card_summon_observed` / `enemy_summon_observed` /
  `enemy_transform_observed`（召喚・変身が観測済み）
- `card_flow` / `command_open_pending` / `cards_selected` /
  `independent` / `okunote_only_observed` / 退却選択済み
- `resource_menu_observed`（実メニューを既に一度でも観測済み）
- 救済が `exhausted` / `egg_pending` / 開幕予算（opens>=12,
  pending_opens>=3）消費済み
- ボス戦・`reference.BOSS_GENERALS`（携行キット予約の既存規則を維持）

防衛戦（`side='defense'`）は同じ窓を使う。敵に卵脅威がなく防衛キット
読み（`_defense_kit_read_open`、#4456）が不要な戦闘では、開幕の低HP
資源所持が救済メニュー開示の対象になる。キット読みが必要な防衛戦では
従来どおりキット読みが優先される。

## 記録

- `battle_opening_resource_menu`: 開示試行ごとに1件。`observed_metric`
  に `held`（egg/cards）・HP・`open_attempt`/`limit` を記録する。
- `battle_survival`: `_survival_state` が初回作成時に記録（既存と同じ）。
- `battle_command_open_requested`: `_human_menu_open` が owner='survival'
  で記録（既存と同じ）。

## 残る受け入れ確認

合成画面テスト（`tests/test_hanjuku_battle_opening_menu.py`）で、
開幕のB試行・卵選択への接続・ダメージ後/高HP/予算消費後の非発火・
防衛戦での同一窓を確認する。実機での「Bが開幕台詞に吸収されてメニューが
開かない」ケースは `command_open_pending` の4待機と
`OPENING_RESOURCE_MENU_LIMIT=2` の再試行で有限に扱う。実戦闘での
メニュー表示と卵・切り札の実使用は本番ログで別途確認する。
