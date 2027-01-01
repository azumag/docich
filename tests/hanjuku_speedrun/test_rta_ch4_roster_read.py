"""Arrivals nobody read hid every general who could march on the kings (g1874 2026-12-26 16:34-16:39, v2366)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.strategy import orders, replan, rta_chart
from .test_rta_chart import _chapter_four

ALONE = {'アルカ': ['アルテミス'], 'アルマムーン': ['ライム'], 'ネクスドリア': ['レモン'], 'ビクトリア': ['ゼウス'],
         'フヌイヌム': ['ジェラート'], 'マラコビア': ['ポセイドン'], 'ミヒラギアン': ['ヴィーナス']}


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    monkeypatch.setattr(rta_chart, 'marches', lambda mem: {'ピオーネ': {'due': 23, 'target': 'フヌイヌム'}})


def _mem():
    mem = _chapter_four(ALONE, 12)
    mem['tick'] = 12916
    mem['world'].update(
        garrison_tick={castle: 11165 for castle in ALONE}, general_location_unknown=['リースリング'],
        launched_orders={'A:1:M1': {'general': 'リースリング', 'target': 'ミヒラギアン',
                                    'departure_binding': {'confirm_tick': 11000}},
                         'A:1:M2': {'general': 'リースリング', 'target': 'マラコビア',
                                    'departure_binding': {'confirm_tick': 11608}}})
    return mem


def _probe(mem):
    castles = rta_chart.chart.castles(4)
    return replan._stale_boss_roster_probe(mem, 4, castles, replan._owned(mem), set())


def test_the_castle_he_was_last_sent_to_is_read_first():
    mem = _mem()
    assert rta_chart.arrivals_unread(mem, 'マラコビア') == 1 and not rta_chart.arrivals_unread(mem, 'ミヒラギアン')
    assert _probe(mem)['source'] == 'マラコビア'


def test_the_read_does_not_wait_for_armies_on_another_road():
    mem = _mem()
    probe = {**_probe(mem), 'step': 'A:1:M9'}
    assert orders._ready(probe, mem)
    mem['captured'] = [c for c in mem['captured'] if c != 'フヌイヌム']
    # A castle is still the enemy's: it waits while somebody can be sent at it.
    mem['world']['garrison'] = {**ALONE, 'アルカ': ['アルテミス', 'ペコリーノ']}
    assert rta_chart.hands_off(mem, probe)


def test_the_hero_is_looked_for_while_nobody_else_can_be_sent():
    """g2059 2027-01-02 07:39:08: アルテミス could leave ビクトリア once he was seen there."""
    mem = _mem()
    mem['captured'] = [c for c in mem['captured'] if c != 'フヌイヌム']
    world = mem['world']
    world['garrison'] = {c: names for c, names in ALONE.items() if c != 'フヌイヌム'}
    world['general_location_unknown'] = ['どうし']
    world['launched_orders'] = {'A:1:M1': {'general': 'どうし', 'target': 'ビクトリア', 'purpose': 'move',
                                           'departure_binding': {'confirm_tick': 12325}}}
    read = {'step': 'I:1:1', 'general': '—', 'source': 'ビクトリア', 'target': 'フヌイヌム', 'purpose': 'attack',
            'cards': [], 'after': None, 'source_probe': True, 'roster_probe': True, 'note': ''}
    assert not rta_chart.hands_off(mem, read)
    assert rta_chart.hands_off(mem, {**read, 'source': 'アルカ'})        # nobody new was sent there
    world['garrison_tick']['ビクトリア'] = 12900
    assert rta_chart.hands_off(mem, read)                               # read since: nothing to learn


def test_a_list_just_read_is_not_opened_again():
    mem = _mem()
    mem['world']['garrison_tick'] = {castle: 12900 for castle in ALONE}
    assert _probe(mem) is None


def test_the_hero_is_not_sent_again_while_he_walks():
    mem = _mem()
    move = {'step': '4-H1', 'general': 'どうし', 'source': 'アルマムーン', 'target': 'ビクトリア', 'purpose': 'move',
            'cards': [], 'after': None, 'hero_hub_move': True, 'note': ''}
    assert not rta_chart.hands_off(mem, move)
    mem['world']['sorties'] = {'A:1:M3': {'general': 'どうし', 'purpose': 'move', 'source': 'アルマムーン',
                                          'target': 'ビクトリア', 'status': 'en_route', 'tick': 12325}}
    assert rta_chart.hands_off(mem, move)
    assert not rta_chart.hands_off(mem, {**move, 'target': 'ミヒラギアン'})


def test_a_list_that_could_not_be_read_is_left_for_a_while():
    mem = _mem()
    mem['arrival_probe_tick'] = {'マラコビア': 12900}
    assert _probe(mem)['source'] != 'マラコビア'
    mem['tick'] = 12900 + rta_chart.PROBE_RETRY
    assert _probe(mem)['source'] == 'マラコビア'


def test_a_castle_read_since_he_was_sent_is_not_preferred():
    mem = _mem()
    mem['world']['garrison_tick']['マラコビア'] = 12500
    assert rta_chart.arrivals_unread(mem, 'マラコビア') == 0


def test_with_nobody_else_to_send_one_guard_beside_the_hero_is_enough():
    mem = _mem()
    garrison = {**ALONE, 'ビクトリア': ['どうし', 'ゼウス', 'ラズベリー']}
    assert len(rta_chart._king_wave(mem, garrison)) == 1
    assert rta_chart._king_wave(mem, {**garrison, 'ビクトリア': ['どうし', 'ゼウス']}) == []
    mem['world']['general_location_unknown'] = []
    wave = rta_chart._king_wave(mem, {**garrison, 'マラコビア': ['ポセイドン', 'リースリング']})
    assert [order['source'] for order in wave] == ['マラコビア']          # somebody else can: two stay as before


def test_the_read_under_way_is_not_dropped_by_its_own_mark():
    mem = _mem()
    probe = {**_probe(mem), 'step': 'P1'}
    mem.setdefault('plan', {}).update(active='P1', chart_plan={'orders': [probe]})
    mem['arrival_probe_tick'] = {'マラコビア': 12916}
    assert _probe(mem)['source'] == 'マラコビア'


@pytest.mark.parametrize('tick, count', [(12466, 0), (9000, 1)])
def test_a_long_march_on_a_king_keeps_two_guards_beside_the_hero(tick, count):
    mem = _mem()
    mem['world']['sorties'] = {'K1': {'general': 'ピオーネ', 'source': 'アルカ', 'target': '四季王城(北東)',
                                      'status': 'en_route', 'purpose': 'attack', 'tick': tick}}
    garrison = {**ALONE, 'ビクトリア': ['どうし', 'ゼウス', 'ラズベリー']}
    assert replan._boss_wave_in_flight(mem, '四季王城(北東)') == 0
    assert len(rta_chart._king_wave(mem, garrison)) == count


def test_armies_on_the_road_are_no_deadlock(monkeypatch):
    mem = _mem()
    assert orders.boss_only_phase(mem)
    assert not orders.boss_sole_starved(mem)
    monkeypatch.setattr(rta_chart, 'marches', lambda mem: {})
    assert orders.boss_sole_starved(mem)
