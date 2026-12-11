"""g1635 2026-12-12: the hero was sent alone to the last boss and the game ended.

Production log: ``boss_companion_timeout`` (waited 217 ticks) was followed by
``boss_companion_hero_fallback`` selecting どうし although シェーブル / ラズベリー /
アクアビット stood in the source list. A defeat is game over and a restart.
Owner 2026-12-12: the hero never sorties alone against a boss, whatever the
wait and whatever else the source list holds.
"""
from docich import hanjuku_chart as chart, hanjuku_policy as p
from docich.hanjuku.flows import deploy as D
from docich.hanjuku.state.regions import plan as _plan_region
from docich.hanjuku.strategy import orders
from test_hanjuku_hero_guard import boss_memory
from test_hanjuku_sortie_evidence import selected_list


def _expired_hold(names, house_eggs=None):
    order, mem = boss_memory()
    step = order['step']
    _plan_region(mem)['orders'][step] = 'pending'
    if house_eggs:
        mem['house_eggs'] = house_eggs
    assert p.deploy_step(selected_list(names), mem) == [p.pad('b'), p.pad('b')]
    mem['tick'] += orders.BOSS_COMPANION_WAIT_TICKS
    _plan_region(mem)['active'] = step
    actions = p.deploy_step(selected_list(names), mem)
    return step, mem, actions


def test_expired_wait_does_not_send_the_hero_while_another_general_is_listed():
    # The only other general cannot sortie (broken egg), so there is no
    # candidate; the hero used to be chosen once the wait expired.
    step, mem, actions = _expired_hold([p.NAME, 'シェーブル'],
                                       {'シェーブル': {'broken': True}})
    assert actions == [p.pad('b'), p.pad('b')]
    assert not _plan_region(mem).get('sortie_general')
    assert p.NAME not in (_plan_region(mem).get('general_override') or {}).values()
    decisions = [r['decision'] for r in mem['_records']]
    assert 'boss_companion_timeout' in decisions
    assert 'boss_companion_hero_fallback' not in decisions
    assert decisions[-1] == 'boss_companion_required'


def test_expired_wait_does_not_send_the_hero_when_he_is_the_only_one_listed():
    step, mem, actions = _expired_hold([p.NAME])
    assert actions == [p.pad('b'), p.pad('b')]
    assert not _plan_region(mem).get('sortie_general')
    assert 'boss_companion_hero_fallback' not in [r['decision'] for r in mem['_records']]
    assert mem['_records'][-1]['decision'] == 'boss_companion_required'
    assert mem['_records'][-1]['observed_metric']['hero_forbidden'] is True


def test_hero_constant_is_the_player_character():
    assert D.NAME == chart.HERO
