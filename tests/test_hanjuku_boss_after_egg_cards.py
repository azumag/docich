"""Boss carried cards open on the first general panel after the allied egg ends.

g1659 ch2 2-B1 (docich#7124/#7125): ヘパイストス's allied egg ended against
にせヒーロー, the general panel returned at low HP, and the short post-summon
window closed before any card open was planned.  The owner rule already makes
the boss kit due after the egg stage; the melee panel that proves that end is
the moment to open it.
"""

import pytest

from docich.hanjuku.flows import battle as battle_flow
from docich.hanjuku.flows import battle_menus as menu_flow
from docich.hanjuku.os_layer.screen import Battle, Screen
from docich.hanjuku_font import TextLine


@pytest.fixture(autouse=True)
def isolate_boss_after_egg_trigger(monkeypatch):
    """Keep unrelated opening/chart card tactics out of this trigger contract."""
    monkeypatch.setattr(battle_flow, '_tactics', lambda _mem, _step: [])
    monkeypatch.setattr(battle_flow, '_carried_opening_tactics',
                        lambda *_args, **_kwargs: [])


def post_egg_mem(**battle_extra):
    battle = {
        'enemy': 'にせヒーロー', 'ally': 'ヘパイストス',
        'start_enemy_hp': 90, 'start_ally_hp': 40,
        'enemy_hp': 90, 'ally_hp': 9,
        'cards_used': [], 'plan': None, 'cards_selected': [],
        'cards_missing': [], 'cards_unclassified': [],
        'card_consumption_complete': True, 'card_evidence_version': 1,
        'castle': 'ボス', 'side': 'attack', 'step': '2-B1',
        'entry_evidence': 'measured_boss_entry',
        'planned_cards': ['バルムンク', 'イッテツーン'],
        'ally_egg_summoned': True, 'ally_egg_lost': False,
        'enemy_summon_observed': True, 'egg_summon_seen': True,
        'survival': {'egg_priority': True, 'egg_pending': True, 'egg_wait': 0},
    }
    battle.update(battle_extra)
    return {'chapter': 2, 'tick': 100, '_records': [], 'battle': battle}


def panel(mem):
    battle = mem['battle']
    return Screen([], None, '', kind='battle',
                  battle=Battle(battle['enemy'], battle['enemy_hp'],
                                battle['ally'], battle['ally_hp']))


def command_menu(labels=('たまごをつかう', 'たいきゃく'), selected=0):
    lines = [TextLine(175 + 16 * i, tuple((160 + 8 * j, ch) for j, ch in enumerate(label)))
             for i, label in enumerate(labels)]
    hand = None if selected is None else (138, 169 + 16 * selected, 156, 181 + 16 * selected)
    return Screen(lines, hand, ''.join(labels), kind='battle_menu')


def test_first_general_panel_after_boss_egg_opens_the_carried_boss_card():
    mem = post_egg_mem()

    actions = battle_flow.battle_step(panel(mem), mem)

    assert actions == [battle_flow.pad('b')]
    flow = mem['battle']['card_flow']
    assert flow['card'] == 'バルムンク'
    assert flow['stage'] == 'menu'
    assert flow['tactic_id'] == 'boss-after-egg:2-B1:バルムンク'
    assert mem['battle']['ally_egg_lost'] is True
    assert mem['battle']['survival']['egg_pending'] is False
    assert [r['decision'] for r in mem['_records']] == ['battle_ally_egg_ended', 'battle_card']
    card_record = mem['_records'][-1]
    assert card_record['observed_metric']['trigger'] == 'ally_egg_ended'
    assert card_record['observed_metric']['cards_left'] == ['バルムンク', 'イッテツーン']


def test_no_boss_card_open_without_a_carried_card():
    mem = post_egg_mem(planned_cards=[])

    actions = battle_flow.battle_step(panel(mem), mem)

    assert actions == [battle_flow.pad('b')]
    assert 'card_flow' not in mem['battle']
    assert [r['decision'] for r in mem['_records'] if r['decision'] == 'battle_card'] == []
    assert any(r['decision'] == 'battle_command_open_requested' for r in mem['_records'])
    assert any(r['decision'] == 'battle_ally_egg_ended' for r in mem['_records'])


def test_an_ordinary_enemy_summon_does_not_use_the_boss_priority():
    mem = post_egg_mem(enemy='ニンフ', castle='セレーネ', entry_evidence=None)

    actions = battle_flow.battle_step(panel(mem), mem)

    assert actions == [battle_flow.pad('b')]
    assert 'card_flow' not in mem['battle']
    assert not any(r['decision'] == 'battle_card' for r in mem['_records'])
    assert any(r['decision'] == 'battle_command_open_requested' for r in mem['_records'])
    assert any(r['decision'] == 'battle_ally_egg_ended' for r in mem['_records'])


def test_an_ordinary_enemy_resumes_only_the_card_preempted_by_the_allied_egg():
    mem = post_egg_mem(enemy='オレガノ', castle='ネペンテ', entry_evidence=None,
                       planned_cards=['ミックミー', 'ノリウツール'], egg_selected=1,
                       egg_preempted_card={'card': 'ミックミー',
                                           'tactic_id': 'd:0:ミックミー',
                                           'note': '実携行を確認した切り札を開幕に使用'})

    actions = battle_flow.battle_step(panel(mem), mem)

    assert actions == [battle_flow.pad('b')]
    flow = mem['battle']['card_flow']
    assert flow['card'] == 'ミックミー'
    assert flow['stage'] == 'menu'
    assert flow['tactic_id'] == 'd:0:ミックミー'
    assert 'egg_preempted_card' not in mem['battle']
    card_record = next(r for r in mem['_records'] if r['decision'] == 'battle_card')
    assert card_record['observed_metric']['trigger'] == 'ally_egg_ended'
    assert card_record['observed_metric']['resumed_after_egg_preempt'] is True


def test_terminal_general_panel_after_egg_does_not_resume_the_preempted_card():
    # docich#7554: エピィは卵段階の終了パネルで既に ally HP0 だった。
    # 終了パネルで新しい切り札フローを開いてもメニューへ届かず、後続の
    # unknown/text frame までカード開放待ちが残るだけなので、開かない。
    mem = post_egg_mem(enemy='グリッシーニ', castle='ネペンテ', entry_evidence=None,
                       planned_cards=['ノリウツール', 'ミックミー'], egg_selected=1,
                       ally_hp=0,
                       egg_preempted_card={'card': 'ノリウツール',
                                           'tactic_id': 'd:0:ノリウツール',
                                           'note': '実携行を確認した切り札を開幕に使用'})

    actions = battle_flow.battle_step(panel(mem), mem)

    assert actions == []
    assert 'card_flow' not in mem['battle']
    assert not any(r['decision'] == 'battle_card' for r in mem['_records'])
    assert any(r['decision'] == 'battle_ally_egg_ended' for r in mem['_records'])


def test_terminal_enemy_panel_after_egg_does_not_open_the_boss_card():
    mem = post_egg_mem(enemy_hp=0)

    actions = battle_flow.battle_step(panel(mem), mem)

    assert actions == []
    assert 'card_flow' not in mem['battle']
    assert not any(r['decision'] == 'battle_card' for r in mem['_records'])


def test_a_spent_preempted_card_does_not_resume_or_fall_back_to_another_card(monkeypatch):
    monkeypatch.setattr(battle_flow, '_egg_drop_tactics', lambda *_args, **_kwargs: [])
    monkeypatch.setattr(battle_flow, '_egg_denial_lethal_tactics', lambda *_args, **_kwargs: [])
    monkeypatch.setattr(battle_flow, '_opening_capture_tactics', lambda *_args, **_kwargs: [])
    mem = post_egg_mem(enemy='オレガノ', castle='ネペンテ', entry_evidence=None,
                       planned_cards=['ミックミー', 'ノリウツール'], egg_selected=1,
                       cards_selected=['ミックミー'],
                       egg_preempted_card={'card': 'ミックミー', 'tactic_id': 'd:0:ミックミー'})

    battle_flow.battle_step(panel(mem), mem)

    assert not isinstance(mem['battle'].get('card_flow'), dict)
    assert not any(r['decision'] == 'battle_card' for r in mem['_records'])


def test_the_white_egg_preempt_keeps_the_interrupted_card_identity():
    mem = post_egg_mem(enemy='オレガノ', castle='ネペンテ', entry_evidence=None,
                       planned_cards=['ミックミー'], egg_selected=0,
                       ally_egg_summoned=False, enemy_summon_observed=False,
                       egg_summon_seen=False, egg_white_seen=True,
                       survival={})
    mem['egg_uses'] = {'ヘパイストス': 1}
    mem['battle']['card_flow'] = {'card': 'ミックミー', 'stage': 'menu',
                                  'tactic_id': 'd:0:ミックミー', 'note': '開幕使用'}

    menu_flow.battle_menu_step(command_menu(('たまごをつかう', 'きりふだ', 'たいきゃく')), mem)

    pending = mem['battle'].get('egg_preempted_card')
    assert pending == {'card': 'ミックミー', 'tactic_id': 'd:0:ミックミー', 'note': '開幕使用'}


def test_first_general_panel_after_egg_rechecks_a_possible_remaining_egg():
    mem = post_egg_mem(planned_cards=[], egg_selected=1, egg_white_seen=True)
    mem['egg_uses'] = {'ヘパイストス': 2}

    actions = battle_flow.battle_step(panel(mem), mem)

    assert actions == [battle_flow.pad('b')]
    assert 'card_flow' not in mem['battle']
    decisions = [r['decision'] for r in mem['_records']]
    assert decisions.index('battle_post_egg_egg_recheck') < decisions.index('battle_command_open_requested')
    recheck = next(r for r in mem['_records'] if r['decision'] == 'battle_post_egg_egg_recheck')
    assert recheck['observed_metric']['egg_selected'] == 1
    assert recheck['observed_metric']['egg_white_seen'] is True
    assert recheck['observed_metric']['egg_uses'] == 2
    assert recheck['observed_metric']['rechecks'] == 1
    assert mem['battle']['post_egg_egg_recheck_episode'] == 1
    assert mem['battle']['post_egg_egg_rechecks'] == 1
    assert mem['battle']['command_open_pending']['owner'] == 'survival'


def test_the_post_egg_recheck_menu_can_select_a_white_egg_row():
    mem = post_egg_mem(planned_cards=[], egg_selected=1, egg_white_seen=True)
    mem['egg_uses'] = {'ヘパイストス': 2}
    assert battle_flow.battle_step(panel(mem), mem) == [battle_flow.pad('b')]

    actions = menu_flow.battle_menu_step(command_menu(), mem)

    assert actions == [menu_flow.pad('a')]
    assert mem['battle']['egg_selected'] == 2
    assert mem['battle']['resource_menu_after_egg'] is True


def test_post_egg_recheck_does_not_open_after_the_finished_panel():
    mem = post_egg_mem(planned_cards=[], egg_selected=1, egg_white_seen=True, enemy_hp=0)
    mem['egg_uses'] = {'ヘパイストス': 2}

    battle_flow.battle_step(panel(mem), mem)

    assert not any(r['decision'] == 'battle_post_egg_egg_recheck' for r in mem['_records'])


def test_post_egg_recheck_does_not_open_without_any_remaining_egg_evidence():
    mem = post_egg_mem(planned_cards=[], egg_selected=1, egg_white_seen=False)

    battle_flow.battle_step(panel(mem), mem)

    assert not any(r['decision'] == 'battle_post_egg_egg_recheck' for r in mem['_records'])


def test_post_egg_recheck_stops_when_the_measured_count_is_spent():
    mem = post_egg_mem(planned_cards=[], egg_selected=1, egg_white_seen=True)
    mem['egg_uses'] = {'ヘパイストス': 1}
    mem['egg_selection_upper_bounds'] = {'ヘパイストス': 1}

    battle_flow.battle_step(panel(mem), mem)

    assert not any(r['decision'] == 'battle_post_egg_egg_recheck' for r in mem['_records'])


def test_post_egg_recheck_is_once_per_summon_episode():
    mem = post_egg_mem(planned_cards=[], egg_selected=1, egg_white_seen=True)
    mem['egg_uses'] = {'ヘパイストス': 3}
    assert battle_flow.battle_step(panel(mem), mem) == [battle_flow.pad('b')]

    battle = mem['battle']
    battle.pop('command_open_pending', None)
    battle['ally_egg_lost'] = False
    mem['_records'].clear()
    battle_flow.battle_step(panel(mem), mem)
    assert any(r['decision'] == 'battle_ally_egg_ended' for r in mem['_records'])
    assert not any(r['decision'] == 'battle_post_egg_egg_recheck' for r in mem['_records'])

    battle.pop('command_open_pending', None)
    battle['ally_egg_lost'] = False
    battle['egg_selected'] = 2
    mem['_records'].clear()
    assert battle_flow.battle_step(panel(mem), mem) == [battle_flow.pad('b')]
    recheck = next(r for r in mem['_records'] if r['decision'] == 'battle_post_egg_egg_recheck')
    assert recheck['observed_metric']['egg_selected'] == 2
    assert recheck['observed_metric']['rechecks'] == 2


def test_a_measured_one_hit_boss_finish_still_conserves_the_card():
    mem = post_egg_mem(enemy_hp=1, enemy_soldiers=0)

    actions = battle_flow.battle_step(panel(mem), mem)

    assert actions != [battle_flow.pad('b')]
    assert 'card_flow' not in mem['battle']
    assert not any(r['decision'] == 'battle_card' for r in mem['_records'])
    assert any(r['decision'] == 'battle_ally_egg_ended' for r in mem['_records'])
