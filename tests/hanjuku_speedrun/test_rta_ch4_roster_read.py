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
    assert rta_chart.hands_off(mem, probe)          # a castle is still the enemy's: as before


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
