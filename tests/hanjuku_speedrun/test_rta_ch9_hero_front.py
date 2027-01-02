"""Chapter 9: the hero follows the front, and the road's moves never wait.

g1841 2026-12-25 04:26-04:57: タオ and サヌト fell while 主人公 stood at ハヤク.
"""
import pytest

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku import orchestrator  # noqa: F401
from docich.hanjuku_speedrun.hanjuku.strategy import corridor, rta_chart

A, B, C, D = chart.corridor(9)[:4]


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def memory(hero_castle, sorties=None):
    owned = [A, B, C]
    garrison = {c: ['どうし'] if c == hero_castle else ['リーキ', 'レモン', 'シフォン'] for c in owned}
    sorties = sorties or {}
    return {'chapter': 9, 'tick': 5000, 'month': '8-10', 'captured': [B, C], 'lost': [],
            'orders': {}, 'garrison': garrison, 'sorties': dict(sorties),
            'world': {'garrison': garrison, 'garrison_tick': {c: 4990 for c in owned},
                      'sorties': dict(sorties), 'launched_orders': {}},
            '_records': []}


def plan(mem):
    with chart.map_context(mem):
        return corridor.orders(mem)


def march(general, source, target, status):
    return {f'I:c9:{source}>{target}:h0': {
        'general': general, 'source': source, 'target': target, 'purpose': 'move',
        'status': status, 'tick': 4995}}


def test_the_hero_goes_before_the_next_wave():
    out = plan(memory(B))
    assert out[0].get('corridor_hero') is True
    assert (out[0]['source'], out[0]['target']) == (B, C)
    assert any(o['purpose'] == 'attack' and o['target'] == D for o in out[1:])


def test_a_road_move_does_not_wait_for_a_marching_army(monkeypatch):
    monkeypatch.setattr(rta_chart, 'marches', lambda mem: ['x'])
    monkeypatch.setattr(rta_chart, 'param', lambda mem, name, default=None: name.startswith('hold_') or default)
    order = plan(memory(B))[0]
    assert rta_chart.hands_off({'chapter': 9}, order) is False
    assert rta_chart.hands_off({'chapter': 9}, {**order, 'corridor': False, 'corridor_hero': False}) is True


def test_the_hero_walks_on_in_the_same_wave_once_he_arrived():
    first = plan(mem := memory(B, march('どうし', A, B, 'arrived')))
    assert mem and first[0].get('corridor_hero') is True


def test_a_hero_on_the_road_gets_no_second_order():
    assert not [o for o in plan(memory(B, march('どうし', B, C, 'en_route'))) if o.get('corridor_hero')]


def test_a_hero_missing_from_the_list_is_not_ordered_again():
    mem = memory(B)
    plan(mem)
    corridor.hero_absent(mem)
    assert not [o for o in plan(mem) if o.get('corridor_hero')]


def walking(tick, unknown=False):
    mem = memory(None, march('どうし', A, B, 'overdue' if unknown else 'en_route'))
    mem['world']['garrison_tick'] = {c: 4000 for c in (A, B, C)}
    if unknown:
        mem['world']['general_location_unknown'] = ['どうし']
    corridor.note_hero_post(mem, B, tick=tick)
    return mem


def hero(mem):
    return [(o['source'], o['target']) for o in plan(mem) if o.get('corridor_hero')]


@pytest.mark.parametrize('unknown', [False, True])
def test_his_next_order_opens_the_list_he_should_have_reached(unknown):
    assert hero(walking(5000 - corridor.HERO_WALK_TICKS, unknown)) == [(B, C)]
    assert hero(walking(5000 - corridor.HERO_WALK_TICKS + 1, unknown)) == []


def test_a_list_without_him_waits_one_more_hop_and_ends_after_four():
    mem = walking(4000)
    for _ in range(corridor.HERO_WALK_MISSES):
        assert hero(mem) == [(B, C)]
        corridor.hero_absent(mem)
        assert hero(mem) == []
        mem['tick'] += corridor.HERO_WALK_TICKS
    assert hero(mem) == []
    assert corridor.HERO_POST not in mem


def test_an_empty_list_waits_as_well():
    mem = walking(4000)
    corridor.mark_drained(mem, B, 'empty')
    assert hero(mem) == []
