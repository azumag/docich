"""No boss hero fallback; measured healthy melee is not resource exhaustion."""
from copy import deepcopy
from pathlib import Path

import pytest
from docich import hanjuku_chart as chart, hanjuku_policy as p
from docich.hanjuku_pixels import read_png
from docich.hanjuku_screen import Screen, parse
from test_hanjuku_sortie_evidence import selected_list, actor_panel, measured_card_select, measured_loaded_sortie
from test_hanjuku_survival import menu
from docich.hanjuku.state.regions import world as _world, flow as _flow, journal as _journal, plan as _plan_region
from docich.hanjuku.strategy import orders as strategy_orders

F = Path(__file__).parent / 'fixtures' / 'hanjuku'


def boss_memory(chapter=2):
    order = next(o for o in chart.orders(chapter) if o['target'] == chart.boss_castle(chapter))
    return order, {'chapter': chapter, 'active': order['step'], 'tick': 100,
                   'orders': {o['step']: 'launched' for o in chart.orders(chapter)},
                   'captured': list(chart.castles(chapter)), 'picked': []}


@pytest.mark.parametrize('names', [[p.NAME]])
def test_readable_boss_list_without_companion_never_uses_the_hero(names):
    """Owner 2026-12-12: no hero-alone boss sortie, even after the bounded wait.

    A defeat is game over and a restart (g1635 ch12 クーモン). The wait still
    records its timeout; the order keeps waiting for a companion.
    """
    order, mem = boss_memory(); step = order['step']
    _plan_region(mem)['orders'][step] = 'pending'
    actions = p.deploy_step(selected_list(names), mem)
    assert actions == [p.pad('b'), p.pad('b')]
    assert _plan_region(mem)['active'] is None and _plan_region(mem)['orders'][step] == 'pending'
    assert not _plan_region(mem).get('sortie_general') and not _plan_region(mem).get('order_context')
    assert mem['_records'][-1]['decision'] == 'boss_companion_required'

    mem['tick'] += strategy_orders.BOSS_COMPANION_WAIT_TICKS
    _plan_region(mem)['active'] = step
    actions = p.deploy_step(selected_list(names), mem)
    assert actions == [p.pad('b'), p.pad('b')]
    assert not _plan_region(mem).get('sortie_general')
    assert _plan_region(mem)['orders'][step] in {'pending', 'failed'}
    assert [r['decision'] for r in mem['_records']].count('boss_companion_timeout') == 1
    assert mem['_records'][-1]['decision'] == 'boss_companion_required'
    assert mem['_records'][-1]['observed_metric']['wait_expired'] is True


def test_non_site_boss_without_companion_reaches_bounded_deploy_wait():
    order, mem = boss_memory(chapter=10)
    _plan_region(mem)['orders'][order['step']] = 'pending'
    _world(mem)['garrison'] = {order['source']: [p.NAME]}
    assert strategy_orders._ready(order, mem) is False
    mem['tick'] += strategy_orders.BOSS_COMPANION_WAIT_TICKS
    assert strategy_orders._ready(order, mem) is True


def test_chapter_four_boss_site_wait_is_bounded_and_recorded():
    order = next(o for o in chart.orders(4) if o['target'] in chart.boss_sites(4))
    mem = {'chapter': 4, 'tick': 100, 'captured': list(chart.castles(4)),
           'orders': {o['step']: 'launched' for o in chart.orders(4)}, 'picked': []}
    _world(mem)['garrison'] = {castle: ([] if castle != order['source'] else [p.NAME])
                               for castle in chart.castles(4)}

    # The source roster is known but has no eligible companion. The old
    # chapter-4 site gate short-circuited before arming the timer, so the
    # order never became ready and never reached deploy's bounded fallback
    # (docich#5397). The first check now arms one visible, finite wait.
    assert strategy_orders._ready(order, mem) is False
    waits = [r for r in mem['_records']
             if r['decision'] == 'boss_companion_source_wait']
    assert len(waits) == 1
    assert waits[0]['observed_metric'] == {'waited_ticks': 0}

    mem['tick'] += strategy_orders.BOSS_COMPANION_SOURCE_WAIT_TICKS - 1
    assert strategy_orders._ready(order, mem) is False
    assert len([r for r in mem['_records']
                if r['decision'] == 'boss_companion_source_wait']) == 1

    mem['tick'] += 1
    assert strategy_orders._ready(order, mem) is True
    timeouts = [r for r in mem['_records']
                if r['decision'] == 'boss_companion_source_timeout']
    assert len(timeouts) == 1
    assert timeouts[0]['observed_metric']['waited_ticks'] == strategy_orders.BOSS_COMPANION_SOURCE_WAIT_TICKS

    # The expiry receipt is reused: a second readiness check neither waits
    # again nor emits a duplicate timeout.
    assert strategy_orders._ready(order, mem) is True
    assert len([r for r in mem['_records']
                if r['decision'] == 'boss_companion_source_timeout']) == 1


def test_boss_companion_timeout_does_not_send_a_broken_hero():
    order, mem = boss_memory(); step = order['step']
    _plan_region(mem)['orders'][step] = 'pending'
    mem['house_eggs'] = {p.NAME: {'broken': True}}
    assert p.deploy_step(selected_list([p.NAME]), mem) == [p.pad('b'), p.pad('b')]
    mem['tick'] += strategy_orders.BOSS_COMPANION_WAIT_TICKS
    _plan_region(mem)['active'] = step
    assert p.deploy_step(selected_list([p.NAME]), mem) == [p.pad('b'), p.pad('b')]
    assert _plan_region(mem)['orders'][step] in {'pending', 'failed'}
    assert not _plan_region(mem).get('sortie_general') and not mem.get('sorties')


@pytest.mark.parametrize('names', [[p.NAME, 'シェーブル'], ['シェーブル']])
def test_weak_but_fit_companion_is_sent_and_the_hero_never_is(names):
    """Owner (2026-10-14): an unfavourable substitute still attacks the boss.

    Waiting for a comparable general left the boss castle unattacked for a
    whole run. The hero is still never the actor (主人公boss禁止).
    """
    order, mem = boss_memory(); _plan_region(mem)['orders'][order['step']] = 'pending'
    actions = p.deploy_step(selected_list(names), mem)
    assert p.pad('b') not in actions
    assert _plan_region(mem)['general_override'][order['step']] == 'シェーブル'
    assert p.NAME not in _plan_region(mem)['general_override'].values()


@pytest.mark.parametrize('kind', ['card_select', 'sortie_confirm'])
def test_hotloaded_hero_selection_backs_out_before_departure(kind):
    order, mem = boss_memory(); _plan_region(mem)['sortie_general'] = {order['step']: p.NAME}
    _plan_region(mem)['orders'][order['step']] = 'pending'
    screen = measured_card_select() if kind == 'card_select' else measured_loaded_sortie()
    assert p.deploy_step(actor_panel(screen, p.NAME), mem) == [p.pad('b'), p.pad('b')]
    assert not _plan_region(mem).get('order_context') and not mem.get('sorties')


def test_adequate_companion_elsewhere_redirects_source_without_inventing_departure():
    order, mem = boss_memory(); _plan_region(mem)['orders'][order['step']] = 'pending'
    _world(mem)['garrison'] = {order['source']: [p.NAME], chart.home_castle(2): ['ゼウス', p.NAME]}
    mem['house_eggs'] = {p.NAME: {'broken': True}}
    assert p.next_order(mem) == order
    assert _plan_region(mem)['source_override'][order['step']] == chart.home_castle(2)
    assert not _plan_region(mem).get('sortie_general') and not mem.get('sorties')
    assert p.deploy_step(selected_list(['ゼウス', p.NAME]), mem) == [p.pad('a')]
    assert _plan_region(mem)['sortie_general'][order['step']] == 'ゼウス'


def test_companion_preparation_waits_for_zero_remaining_egg_uses():
    order, mem = boss_memory(); _plan_region(mem)['orders'][order['step']] = 'pending'
    _world(mem)['garrison'] = {order['source']: [p.NAME, 'ゼウス']}
    mem['house_eggs'] = {'ゼウス': {'uses': 0}}
    assert p.next_order(mem) is None
    assert not _plan_region(mem).get('sortie_general')
    # The spent egg is respected initially, but it cannot keep a non-chapter-4
    # boss order hidden beyond the shared deadline.
    mem['tick'] += strategy_orders.BOSS_COMPANION_WAIT_TICKS
    assert p.next_order(mem) is not None


@pytest.mark.parametrize('status', [{'broken': True}, {'hp': 10, 'max_hp': 85}])
def test_broken_or_low_hp_companion_is_not_excluded_from_boss_wave(status):
    order, mem = boss_memory(); _plan_region(mem)['orders'][order['step']] = 'pending'
    _world(mem)['garrison'] = {order['source']: [p.NAME, 'ゼウス']}
    mem['house_eggs'] = {'ゼウス': status}
    assert p.next_order(mem) == order
    assert not _plan_region(mem).get('sortie_general')


def test_busy_unknown_location_and_duplicate_names_cannot_license_substitute():
    order, mem = boss_memory()
    _world(mem)['sorties'] = {'old': {'general': 'ゼウス', 'tick': 99, 'status': 'en_route'}}
    assert p._order_hero_alternatives(order, mem, [p.NAME, 'ゼウス']) == []
    _world(mem).pop('sorties'); _world(mem)['general_location_unknown'] = ['ゼウス']
    assert p._order_hero_alternatives(order, mem, ['ゼウス']) == []
    _world(mem).pop('general_location_unknown')
    assert p._order_hero_alternatives(order, mem, ['ゼウス', 'ゼウス']) == []


def test_unconfirmed_existing_departure_keeps_source_reconciliation(monkeypatch):
    order, mem = boss_memory(); step = order['step']
    _plan_region(mem)['orders'][step] = 'launched_unconfirmed'
    _plan_region(mem)['order_context'] = {step: {'actual_general': p.NAME}}
    monkeypatch.setattr(p, '_verify_sortie_source', lambda *args: [])
    before = deepcopy(_plan_region(mem)['order_context'])
    assert p.deploy_step(selected_list([p.NAME]), mem) == []
    assert _plan_region(mem)['order_context'] == before


def test_hotloaded_unsubmitted_hero_target_never_sends_departure(monkeypatch):
    order, mem = boss_memory(); step = order['step']
    _plan_region(mem)['orders'][step] = 'pending'
    _plan_region(mem)['sortie_general'] = {step: p.NAME}
    _plan_region(mem)['order_context'] = {step: {'actual_general': p.NAME,
        'observed_metric': {'cards': sorted(order['cards'])}}}
    _flow(mem)['sortie_attempt'] = {'step': step, 'target_seen': True}
    monkeypatch.setattr(p, 'nav_step', lambda *args, **kwargs: pytest.fail('hero target navigation'))
    assert p.target_step(Screen([], None, '', kind='map_target'), mem, None) == [p.pad('b'), p.pad('b')]
    assert not _flow(mem).get('sortie_attempt') and not mem.get('sorties')
    assert _plan_region(mem)['orders'][step] == 'pending'


def test_explicit_companion_boss_plan_cannot_confirm_an_actual_hero_panel():
    order, mem = boss_memory(); step = order['step']
    _plan_region(mem)['chart_plan'] = {'orders': [{**order, 'general': 'ゼウス'}]}
    _plan_region(mem)['sortie_general'] = {step: 'ゼウス'}
    _plan_region(mem)['orders'][step] = 'pending'
    assert p.deploy_step(actor_panel(measured_loaded_sortie(), p.NAME), mem) == [p.pad('b'), p.pad('b')]
    assert not _plan_region(mem).get('order_context')


@pytest.mark.parametrize('file,digest', [
    ('g713-venus-cashew-healthy.png', '14fdb297d123fdf11d19061edf34eaee0f53a403bab8538bc98a867151bd8cb2'),
    ('g713-zeus-cumin-healthy.png', '0b286956a504901e79bf0eee6e3459104b567d3bb75d82f01c1317b078b2a889'),
])
def test_native_healthy_advantage_does_not_retreat_after_resource_probe(file, digest):
    frame = read_png(F / file); assert frame.digest() == digest
    screen = parse(frame); b = screen.battle
    cur = {'ally': b.ally, 'enemy': b.enemy, 'ally_hp': b.ally_hp, 'enemy_hp': b.enemy_hp,
           'start_ally_hp': b.ally_hp, 'start_enemy_hp': b.enemy_hp, 'side': 'attack',
           'planned_cards': [], 'survival': {'exhausted': True, 'cards_uncertain': False}}
    mem = {'chapter': 1, 'battle': cur}
    p._card_battle_reading(screen, cur, mem)
    assert p._unarmed_clash_risk(cur)  # keep inspecting the enemy egg
    assert p._healthy_melee_advantage(cur)
    assert not p._hero_retreat_needed(cur)
    assert p._hero_retreat_open(mem, cur) is None
    assert p._hero_retreat_menu(menu(selected=2), mem, cur) is None
    assert not cur.get('hero_retreat')


@pytest.mark.parametrize('change,needed', [
    ({'ally_hp': 12}, True), ({'card_soldiers_current': False}, False),
    ({'ally_soldiers': None}, False), ({'enemy_soldiers': None}, False),
    ({'enemy_soldiers': 20}, False), ({'card_hp_unread': True}, True),
    ({'egg_battle': True}, True), ({'card_summon_observed': True}, True), ({'ally': p.NAME}, True),
])
def test_unknown_armies_do_not_erase_hp_lead_but_danger_keeps_retreat_protection(change, needed):
    cur = {'ally': 'ヴィーナス', 'enemy': 'カシュー', 'ally_hp': 82, 'enemy_hp': 19,
           'start_ally_hp': 82, 'start_enemy_hp': 19, 'side': 'attack',
           'planned_cards': [], 'card_soldiers_current': True,
           'ally_soldiers': 2, 'enemy_soldiers': 3,
           'survival': {'exhausted': True, 'cards_uncertain': False}, **change}
    assert not p._healthy_melee_advantage(cur)
    assert p._hero_retreat_needed(cur) is needed
