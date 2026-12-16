"""Boss carried cards open on the first general panel after the allied egg ends.

g1659 ch2 2-B1 (docich#7124/#7125): ヘパイストス's allied egg ended against
にせヒーロー, the general panel returned at low HP, and the short post-summon
window closed before any card open was planned.  The owner rule already makes
the boss kit due after the egg stage; the melee panel that proves that end is
the moment to open it.
"""

import pytest

from docich.hanjuku.flows import battle as battle_flow
from docich.hanjuku.os_layer.screen import Battle, Screen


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


def test_a_measured_one_hit_boss_finish_still_conserves_the_card():
    mem = post_egg_mem(enemy_hp=1, enemy_soldiers=0)

    actions = battle_flow.battle_step(panel(mem), mem)

    assert actions != [battle_flow.pad('b')]
    assert 'card_flow' not in mem['battle']
    assert not any(r['decision'] == 'battle_card' for r in mem['_records'])
    assert any(r['decision'] == 'battle_ally_egg_ended' for r in mem['_records'])
