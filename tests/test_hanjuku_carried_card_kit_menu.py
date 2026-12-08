"""#4431: 出撃確定の携行札と確定使用の差分で、使える切り札が無いと分かる時は
携行確認のためだけの実メニュー開放を省く。確定できない出撃は従来通り開く。"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tests'))

import pytest

from docich import hanjuku_policy as p
from docich.hanjuku.state.regions import flow as _flow, world as _world, plan as _plan_region
from docich.hanjuku.strategy.execution import confirm_departure_order
from test_hanjuku_survival import menu


def bound_execution(cards, step='I:x:1', general='ココット'):
    """A confirmed departure binding: the measured carried kit is the authority."""
    mem = {'chapter': 1, 'tick': 20,
           '_run_identity': {'game': 'hanjuku-hero', 'runtime_id': 'test-runtime',
                             'generation': 741, 'lease_id': 'test-lease'},
           'active': step, 'orders': {step: 'pending'}, 'order_context': {},
           'garrison': {'カストーラ': [general, 'ヴィーナス']}}
    order = {'step': step, 'general': general, 'source': 'カストーラ',
             'target': 'ゴーメン', 'cards': list(cards), 'after': None}
    frozen = confirm_departure_order(order, mem, general, 'カストーラ', list(cards))
    assert frozen is not None
    _plan_region(mem)['order_context'][step] = {'actual_general': general,
                                  'departure_order': frozen,
                                  'observed_metric': {'general': general,
                                                      'cards': list(cards)}}
    _flow(mem)['sortie_attempt'] = {'step': step, 'target_seen': True,
                                    'confirmation_tick': 20}
    return mem, step


def survival_battle(mem, step, ally='ココット', enemy='ガルバンゾー',
                    ally_hp=14, enemy_hp=85, egg_attempted=True):
    cur = mem['battle'] = {'ally': ally, 'enemy': enemy, 'ally_hp': ally_hp,
                           'enemy_hp': enemy_hp, 'start_ally_hp': 24,
                           'start_enemy_hp': enemy_hp, 'side': 'attack',
                           'step': step, 'castle': 'ゴーメン',
                           'cards_used': [], 'cards_selected': [],
                           'cards_unclassified': [], 'planned_cards': []}
    p._survival_state(mem, cur)
    cur['survival']['egg_attempted'] = egg_attempted   # きりふだへ進める
    return cur


def decisions(mem, name):
    return [r for r in (mem.get('_records') or []) if r.get('decision') == name]


def test_confirmed_empty_kit_skips_the_card_menu():
    """確定携行が全て確定使用済み (残り0) なら、きりふだメニューを開かない。"""
    mem, step = bound_execution(['イッテツーン'])
    mem['kit_spent'] = {step: ['イッテツーン']}   # 唯一の携行札を確定使用
    cur = survival_battle(mem, step)
    p.battle_menu_step(menu(), mem)
    assert 'きりふだ' not in (cur.get('card_flow') or {}).get('card', '') or cur.get('card_flow') is None
    assert cur.get('card_flow') is None            # メニューを開いていない
    assert cur['survival']['cards_exhausted'] is True
    assert decisions(mem, 'battle_card_menu_skipped_confirmed_kit')


def test_confirmed_kit_without_bound_opens_the_menu():
    """出撃が未確定 (bound 無し) なら携行が読めないので従来通りメニューを開く。"""
    step = 'I:y:2'
    mem = {'chapter': 1, 'tick': 20, '_records': [],
           'orders': {step: 'launched'},
           '_run_identity': {'game': 'hanjuku-hero', 'runtime_id': 'r',
                             'generation': 1, 'lease_id': 'l'}}
    _world(mem)['launched_orders'] = {step: {
        'step': step, 'general': 'ココット', 'source': 'カストーラ',
        'target': 'ゴーメン', 'cards': ['イッテツーン'], 'after': None}}
    cur = survival_battle(mem, step)
    p.battle_menu_step(menu(selected=1), mem)   # カーソルは既に きりふだ 上
    assert (cur.get('card_flow') or {}).get('stage') == 'list'   # 開いて一覧を確認する
    assert cur['survival']['cards_checked'] == 1
    assert not decisions(mem, 'battle_card_menu_skipped_confirmed_kit')


def test_confirmed_kit_with_a_usable_card_still_opens_the_menu():
    """確定携行に使える札が残っていれば、その使用のためメニューを開く。"""
    mem, step = bound_execution(['エンジェリン'])
    cur = survival_battle(mem, step, ally_hp=14)   # サバイバルが開くHP
    p.battle_menu_step(menu(selected=1), mem)
    assert (cur.get('card_flow') or {}).get('stage') == 'list'
    assert not decisions(mem, 'battle_card_menu_skipped_confirmed_kit')


def test_confirmed_kit_retired_refusal_still_opens_in_losing_normal_general_battle():
    """#5802: 敗北へ向かう通常将軍戦では、damage-gate拒否を携行確認 skip の根拠にしない。"""
    mem, step = bound_execution(['ノリウツール'], general='ピスタチオ')
    cur = survival_battle(mem, step, ally='ピスタチオ', enemy='ブカティーニ',
                          ally_hp=18, enemy_hp=37)
    cur['start_ally_hp'] = 49
    p.battle_menu_step(menu(selected=1), mem)
    assert (cur.get('card_flow') or {}).get('stage') == 'list'
    assert not decisions(mem, 'battle_card_menu_skipped_confirmed_kit')


def test_exhaustion_latch_retires_when_hp_drops():
    """docich#6202: 高HPで確定した cards_exhausted は、危険HPで拒否が撤回されるなら解除する。

    再現: 開幕時の拒否は妥当でも、白兵でHPが落ちた後もラッチが残ると
    きりふだ行が二度と開かず、札を持ったまま敗北する (23:29Z ブレッツェル)。
    """
    mem, step = bound_execution(['イッテツーン'], general='ピスタチオ')
    cur = survival_battle(mem, step, ally='ピスタチオ', enemy='ブカティーニ',
                          ally_hp=22, enemy_hp=40)
    cur['start_ally_hp'] = 66   # 22*3=66 <= 66 で危険域の比率に入れる
    cur['card_context_unclassified'] = True   # 実戦と同じ拒否 role を作る
    # 高HP相当で確定した使い切りラッチを再現する (実際のskipが残す形)。
    cur['survival']['cards_exhausted'] = True
    cur['survival']['cards_exhausted_kit'] = ['イッテツーン']
    p.battle_menu_step(menu(selected=1), mem)
    assert decisions(mem, 'battle_card_exhaustion_retired')
    assert cur['survival']['cards_exhausted'] is False
    assert 'cards_exhausted_kit' not in cur['survival']


def test_exhaustion_latch_holds_while_refusal_stands():
    """HPに余裕があり拒否が生きている間は、使い切りラッチを維持する。"""
    mem, step = bound_execution(['イッテツーン'], general='ピスタチオ')
    cur = survival_battle(mem, step, ally='ピスタチオ', enemy='ブカティーニ',
                          ally_hp=40, enemy_hp=10)
    cur['start_ally_hp'] = 66   # 40*3=120 > 66 で撤回条件に入らない
    cur['card_context_unclassified'] = True
    cur['survival']['cards_exhausted'] = True
    cur['survival']['cards_exhausted_kit'] = ['イッテツーン']
    p.battle_menu_step(menu(selected=1), mem)
    assert not decisions(mem, 'battle_card_exhaustion_retired')
    assert cur['survival']['cards_exhausted'] is True


def test_sacrifice_bug_storm_is_selected_by_a_losing_sacrifice_general():
    """docich#6369: マカデミアは敗色の通常将軍戦でバグストームを残したまま閉じない。

    バグストームは両軍半減の犠牲札なので通常の救済優先表には入れないが、
    携行を許可した弱い卵なし将軍が敗北へ向かう局面では、未使用のまま
    死ぬより選択する。再現は ch3 マカデミア vs デーメーテール。
    """
    mem, step = bound_execution(['バグストーム'], general='マカデミア')
    cur = survival_battle(mem, step, ally='マカデミア', enemy='デーメーテール',
                          ally_hp=10, enemy_hp=49)
    cur['start_ally_hp'] = 34
    cur['side'] = None
    cur['castle'] = None
    p.battle_menu_step(menu(selected=1), mem)
    assert (cur.get('card_flow') or {}).get('stage') == 'list'
    assert p.card_list_step(menu(('バグストーム',), selected=0, kind='text'), mem) == [p.pad('a')]
    assert cur['cards_selected'] == ['バグストーム']
    assert cur['survival'].get('cards_exhausted') is not True


def test_sacrifice_bug_storm_stays_closed_for_a_non_sacrifice_general():
    """犠牲札適格でない将軍には、両軍半減のバグストームを自動使用しない。"""
    mem, step = bound_execution(['バグストーム'], general='ヴィーナス')
    cur = survival_battle(mem, step, ally='ヴィーナス', enemy='デーメーテール',
                          ally_hp=10, enemy_hp=49)
    cur['start_ally_hp'] = 82
    cur['side'] = None
    cur['castle'] = None
    p.battle_menu_step(menu(selected=1), mem)
    assert (cur.get('card_flow') or {}).get('stage') == 'list'
    assert p.card_list_step(menu(('バグストーム',), selected=0, kind='text'), mem) == [p.pad('b')]
    assert cur['cards_selected'] == []
    assert cur['survival']['cards_exhausted'] is True


def test_sacrifice_bug_storm_is_not_spent_from_a_winning_panel():
    """敗色でも危険でもない局面では、犠牲札を救済札へ格上げしない。"""
    mem, step = bound_execution(['バグストーム'], general='マカデミア')
    cur = survival_battle(mem, step, ally='マカデミア', enemy='デーメーテール',
                          ally_hp=30, enemy_hp=10)
    cur['start_ally_hp'] = 34
    cur['side'] = None
    cur['castle'] = None
    p.battle_menu_step(menu(selected=1), mem)
    assert (cur.get('card_flow') or {}).get('stage') == 'list'
    assert p.card_list_step(menu(('バグストーム',), selected=0, kind='text'), mem) == [p.pad('b')]
    assert cur['cards_selected'] == []


def test_menu_hidden_panel_does_not_skip_confirmed_kit_in_losing_normal_battle():
    """docich#6421: メニューでHPパネルが隠れても、測定済みの敗色なら確定携行札を開く。

    再現: ミルフィーユがピスタチオとの路上戦で救済メニューを開いた直後、
    パネル非表示を damage_or_egg_risk_unclassified と混同して実メニューを閉じ、
    クースカン/ノリウツールを残して敗北した。
    """
    mem, step = bound_execution(['クースカン', 'ノリウツール'], general='ミルフィーユ')
    cur = survival_battle(mem, step, ally='ミルフィーユ', enemy='ピスタチオ',
                          ally_hp=39, enemy_hp=49)
    cur['start_ally_hp'] = 39
    cur['side'] = None
    cur['castle'] = None
    cur['context'] = 'unclassified_location'
    cur['card_hp_unread'] = True
    cur['card_context_unclassified'] = True
    cur['card_combatants_changed'] = False
    p.battle_menu_step(menu(selected=1), mem)
    assert (cur.get('card_flow') or {}).get('stage') == 'list'
    assert not decisions(mem, 'battle_card_menu_skipped_confirmed_kit')
    assert p.card_list_step(menu(('クースカン', 'ノリウツール'), selected=0, kind='text'), mem) == [p.pad('a')]
    assert cur['cards_selected'] == ['クースカン']


def test_changed_combatants_keep_the_unread_panel_refusal_closed():
    """戦闘者が入れ替わった未読では、古いHPを切り札使用の根拠にしない安全弁を残す。"""
    mem, step = bound_execution(['クースカン'], general='ミルフィーユ')
    cur = survival_battle(mem, step, ally='ミルフィーユ', enemy='ピスタチオ',
                          ally_hp=39, enemy_hp=49)
    cur['start_ally_hp'] = 39
    cur['card_hp_unread'] = True
    cur['card_context_unclassified'] = True
    cur['card_combatants_changed'] = True
    p.battle_menu_step(menu(selected=1), mem)
    assert cur.get('card_flow') is None
    assert decisions(mem, 'battle_card_menu_skipped_confirmed_kit')
