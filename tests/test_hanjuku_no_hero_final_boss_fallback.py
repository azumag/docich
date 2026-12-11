"""g1635 2026-12-12: the hero was sent alone to the last boss and the game ended.

Production log: ``boss_companion_timeout`` (waited 217 ticks) was followed by
``boss_companion_hero_fallback`` selecting どうし although シェーブル / ラズベリー /
アクアビット stood in the source list. The bounded hero-alone fallback (#5279)
is for a source that lists only the hero; it must never open in the final
chapter, and never while another general is listed.
"""
from docich import hanjuku_chart as chart, hanjuku_policy as p
from docich.hanjuku.flows import deploy as D
from docich.hanjuku.state.regions import plan as _plan_region
from docich.hanjuku.strategy import orders
from test_hanjuku_hero_guard import boss_memory
from test_hanjuku_sortie_evidence import selected_list


def _order():
    return {'step': '12-B1', 'target': 'ボス', 'purpose': 'attack'}


def test_final_chapter_boss_companion_wait_never_expires():
    assert orders.FINAL_CHAPTER == 12
    mem = {'chapter': 12, 'tick': 1000, 'plan': {'orders': {'12-B1': 'pending'}},
           '_records': []}
    order = _order()
    assert orders.hero_boss_fallback_forbidden(mem) is True
    assert orders._boss_companion_wait_expired(mem, order) is False
    mem['tick'] += orders.BOSS_COMPANION_WAIT_TICKS * 10
    assert orders._boss_companion_wait_expired(mem, order) is False
    assert 'boss_companion_timeout' not in [r['decision'] for r in mem['_records']]


def test_final_chapter_ignores_a_stale_expiry_receipt():
    mem = {'chapter': 12, 'tick': 1000, 'plan': {'orders': {'12-B1': 'pending'}},
           '_records': []}
    orders._flow(mem).setdefault('boss_companion_wait_expired', {})['12-B1'] = True
    assert orders._boss_companion_wait_expired(mem, _order()) is False


def test_other_chapters_keep_the_bounded_wait():
    mem = {'chapter': 9, 'tick': 1000, 'plan': {'orders': {'x': 'pending'}}, '_records': []}
    order = {'step': 'x', 'target': 'ボス', 'purpose': 'attack'}
    assert orders.hero_boss_fallback_forbidden(mem) is False
    assert orders._boss_companion_wait_expired(mem, order) is False
    mem['tick'] += orders.BOSS_COMPANION_WAIT_TICKS
    assert orders._boss_companion_wait_expired(mem, order) is True


def test_expired_wait_does_not_send_the_hero_while_another_general_is_listed():
    order, mem = boss_memory()
    step = order['step']
    _plan_region(mem)['orders'][step] = 'pending'
    # The only other general cannot sortie (broken egg), so there is no
    # candidate; the hero used to be chosen once the wait expired.
    mem['house_eggs'] = {'シェーブル': {'broken': True}}
    names = [p.NAME, 'シェーブル']
    assert p.deploy_step(selected_list(names), mem) == [p.pad('b'), p.pad('b')]

    mem['tick'] += orders.BOSS_COMPANION_WAIT_TICKS
    _plan_region(mem)['active'] = step
    assert p.deploy_step(selected_list(names), mem) == [p.pad('b'), p.pad('b')]
    assert not _plan_region(mem).get('sortie_general')
    assert not (_plan_region(mem).get('general_override') or {}).get(step) == p.NAME
    decisions = [r['decision'] for r in mem['_records']]
    assert 'boss_companion_hero_fallback' not in decisions
    assert decisions[-1] == 'boss_companion_required'
    assert mem['_records'][-1]['observed_metric']['non_hero_present'] == ['シェーブル']


def test_expired_wait_still_uses_the_hero_when_he_is_the_only_one_listed():
    # Unchanged #5279 behaviour for a source that lists only the hero.
    order, mem = boss_memory()
    step = order['step']
    _plan_region(mem)['orders'][step] = 'pending'
    assert p.deploy_step(selected_list([p.NAME]), mem) == [p.pad('b'), p.pad('b')]
    mem['tick'] += orders.BOSS_COMPANION_WAIT_TICKS
    _plan_region(mem)['active'] = step
    assert p.pad('b') not in p.deploy_step(selected_list([p.NAME]), mem)
    assert _plan_region(mem)['sortie_general'][step] == p.NAME
    assert D.NAME == chart.HERO
