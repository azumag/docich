"""Owner rule: hero attacks are limited to chapters 1-2 and never bosses."""
import pytest

from docich import hanjuku_chart as chart, hanjuku_policy as p
from docich.hanjuku.flows import sortie_retry_guard
from docich.hanjuku.state.regions import flow as _flow, plan as _plan_region, world as _world
from docich.hanjuku.strategy import orders as strategy_orders
from docich.hanjuku_screen import Screen
from test_hanjuku_sortie_evidence import (actor_panel, measured_card_select,
                                          measured_loaded_sortie, selected_list)


def attack_order(chapter, target, *, source='アルマムーン', step=None, purpose='sortie'):
    return {'step': step or f'{chapter}-A1', 'general': p.NAME, 'source': source,
            'target': target, 'cards': (), 'purpose': purpose}


def memory(order, chapter, *, captured=()):
    return {'chapter': chapter, 'active': order['step'], 'tick': 10,
            'orders': {order['step']: 'pending'}, 'picked': [],
            'chart_plan': {'orders': [order]}, 'captured': list(captured)}


def decisions(mem, kind):
    return [r for r in mem.get('_records') or () if r['decision'] == kind]


@pytest.mark.parametrize('chapter,target,other', [
    (1, 'キカンドン', 'ナキューメラ'),
    (2, 'アウスパジア', 'スペランザ'),
])
def test_chapters_one_and_two_allow_a_hero_normal_castle_attack(chapter, target, other):
    order = attack_order(chapter, target)
    mem = memory(order, chapter, captured=[other])
    _world(mem)['garrison'] = {'アルマムーン': [p.NAME], other: ['ゼウス']}

    assert p.deploy_step(selected_list([p.NAME]), mem) == [p.pad('a')]
    assert _plan_region(mem)['sortie_general'][order['step']] == p.NAME
    assert not decisions(mem, 'hero_sortie_forbidden')

    mem = memory(order, chapter, captured=[other])
    _plan_region(mem)['sortie_general'] = {order['step']: p.NAME}
    actions = p.deploy_step(actor_panel(measured_card_select(), p.NAME), mem)
    assert actions != [p.pad('b'), p.pad('b')]
    assert not decisions(mem, 'hero_sortie_forbidden')

    mem = memory(order, chapter, captured=[other])
    _plan_region(mem)['sortie_general'] = {order['step']: p.NAME}
    _flow(mem)['sortie_attempt'] = {'step': order['step']}
    p.target_step(Screen([], None, '', kind='map_target'), mem, None)
    assert _flow(mem).get('sortie_attempt')
    assert not decisions(mem, 'hero_sortie_forbidden')


@pytest.mark.parametrize('chapter,source', [(1, 'スペンソニア'), (2, 'アルマムーン')])
def test_chapters_one_and_two_still_forbid_a_hero_boss_sortie(chapter, source):
    order = attack_order(chapter, chart.boss_castle(chapter), source=source,
                         step=f'{chapter}-B1')
    mem = memory(order, chapter, captured=list(chart.castles(chapter)))
    assert p.deploy_step(selected_list([p.NAME]), mem) == [p.pad('b'), p.pad('b')]
    assert decisions(mem, 'boss_companion_required')

    mem = memory(order, chapter, captured=list(chart.castles(chapter)))
    _plan_region(mem)['sortie_general'] = {order['step']: p.NAME}
    assert p.deploy_step(actor_panel(measured_card_select(), p.NAME), mem) == [p.pad('b'), p.pad('b')]
    assert decisions(mem, 'boss_companion_required')

    mem = memory(order, chapter, captured=list(chart.castles(chapter)))
    _plan_region(mem)['sortie_general'] = {order['step']: p.NAME}
    _plan_region(mem)['order_context'] = {order['step']: {
        'actual_general': p.NAME, 'observed_metric': {'cards': []}}}
    _flow(mem)['sortie_attempt'] = {'step': order['step']}
    assert p.target_step(Screen([], None, '', kind='map_target'), mem, None) == [p.pad('b'), p.pad('b')]
    assert decisions(mem, 'boss_companion_required')
    assert not _flow(mem).get('sortie_attempt')


@pytest.mark.parametrize('chapter,target,other', [
    (3, 'パタゴーヌ', 'コラダイン'),
    (4, 'ミヒラギアン', 'アルカ'),
])
def test_chapter_three_and_later_forbid_a_hero_normal_castle_attack(chapter, target, other):
    order = attack_order(chapter, target)
    mem = memory(order, chapter, captured=[other])
    _world(mem)['garrison'] = {'アルマムーン': [p.NAME], other: ['ゼウス']}

    assert p.deploy_step(selected_list([p.NAME]), mem) == [p.pad('b'), p.pad('b')]
    [record] = decisions(mem, 'hero_sortie_forbidden')
    assert record['observed_metric']['hero_forbidden'] is True
    assert record['observed_metric']['chapter'] == chapter
    assert record['observed_metric']['present'] == [p.NAME]

    mem = memory(order, chapter, captured=[other])
    _plan_region(mem)['sortie_general'] = {order['step']: p.NAME}
    assert p.deploy_step(actor_panel(measured_card_select(), p.NAME), mem) == [p.pad('b'), p.pad('b')]
    assert decisions(mem, 'hero_sortie_forbidden')

    mem = memory(order, chapter, captured=[other])
    _plan_region(mem)['sortie_general'] = {order['step']: p.NAME}
    assert p.deploy_step(actor_panel(measured_loaded_sortie(()), p.NAME), mem) == [p.pad('b'), p.pad('b')]
    assert decisions(mem, 'hero_sortie_forbidden')

    mem = memory(order, chapter, captured=[other])
    _plan_region(mem)['sortie_general'] = {order['step']: p.NAME}
    _flow(mem)['sortie_attempt'] = {'step': order['step']}
    assert p.target_step(Screen([], None, '', kind='map_target'), mem, None) == [p.pad('b'), p.pad('b')]
    assert decisions(mem, 'hero_sortie_forbidden')
    assert not _flow(mem).get('sortie_attempt')


def test_late_chapter_attack_redirects_to_a_castle_with_a_companion():
    order = attack_order(4, 'ミヒラギアン', step='4-A1')
    mem = memory(order, 4, captured=['アルカ'])
    garrison = {'アルマムーン': [p.NAME], 'アルカ': ['ゼウス']}
    _world(mem)['garrison'] = garrison

    strategy_orders._follow_general(mem, order, garrison, p._owned(mem))

    assert _plan_region(mem)['source_override'][order['step']] == 'アルカ'
    assert decisions(mem, 'hero_forbidden_source_changed')


def test_hero_sortie_forbidden_is_carried_across_equivalent_retries():
    assert 'hero_sortie_forbidden' in sortie_retry_guard._CANCEL_DECISIONS


@pytest.mark.parametrize('chapter,target,extra', [
    (9, 'ハヤク', {'corridor': True, 'corridor_hero': True}),
    (11, 'タタール', {'hero_hub_move': True}),
    (12, 'ワフェルダ', {'hero_hub_move': True, 'stage_first': True}),
])
def test_existing_hero_castle_moves_remain_outside_the_attack_guard(chapter, target, extra):
    order = attack_order(chapter, target, step=f'A:test:M{chapter}', purpose='move')
    order.update(extra)
    mem = memory(order, chapter, captured=[target])

    assert p.hero_attack_sortie_allowed(order, mem) is True
    assert p._selected_actor_guard(actor_panel(measured_loaded_sortie(), p.NAME), mem, order) is None


def test_chapter_eleven_hero_hub_move_still_selects_the_hero():
    order = attack_order(11, 'タタール', step='A:test:M11', purpose='move')
    order['hero_hub_move'] = True
    mem = memory(order, 11, captured=['タタール'])
    _world(mem)['garrison'] = {'アルマムーン': [p.NAME, 'ゼウス'], 'タタール': ['h1']}

    assert p.deploy_step(selected_list([p.NAME, 'ゼウス']), mem) == [p.pad('a')]
    assert _plan_region(mem)['general_override'][order['step']] == p.NAME
    assert not decisions(mem, 'hero_sortie_forbidden')
