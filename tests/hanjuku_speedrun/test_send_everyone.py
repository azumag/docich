"""Owner 2026-12-24: everyone who can leave is sent before the bot waits (v2236)."""
import pytest

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku.strategy import orders, replan, rta_chart


@pytest.fixture(autouse=True)
def _chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _order(general, purpose='attack'):
    return {'general': general, 'source': 'アルマムーン', 'target': 'クロチェット', 'purpose': purpose}


def test_two_generals_to_one_castle_are_two_orders():
    # Chapter 5: the second general got the first one's "launched" id.
    mem = {'chapter': 5, 'tick': 100}
    first = replan._mechanical_step(_order('ヘスティア'), set(), mem)
    mem['world'] = {'sorties': {first: {**_order('ヘスティア'), 'status': 'en_route', 'tick': 90}}}
    second = replan._mechanical_step(_order('シェーブル'), set(), mem)
    assert first != second
    assert replan._mechanical_step(_order('シェーブル'), set(), mem) == second


@pytest.mark.parametrize('chapter,limit', [(5, orders.WAVE_CONCURRENT_MAX), (12, orders.RETAKE_WAVE_CONCURRENT_LIMIT)])
def test_the_gate_and_the_planner_share_the_limit(chapter, limit):
    def held(count):
        mem = {'chapter': chapter, 'tick': 100, 'world': {'sorties': {
            f'I:{n}': {'general': f'G{n}', 'target': 'クロチェット', 'status': 'en_route', 'tick': 90}
            for n in range(count)}}}
        return orders._retake_reserved({**_order('シェーブル', 'retake'), 'step': 'I:new'}, mem)
    assert not held(limit - 1)
    assert held(limit)


@pytest.mark.parametrize('outcome', ['win', 'loss'])      # v2560: the fallen do not march either
def test_a_general_who_fought_a_defence_is_off_the_road(outcome):
    castle = chart.home_castle(5)
    mem = {'chapter': 5, 'tick': 100, 'captured': [castle], 'world': {
        'sorties': {'I:1': {'general': 'ヘルメス', 'target': 'クロチェット', 'source': castle,
                            'status': 'en_route', 'tick': 50},
                    'I:2': {'general': 'ゼウス', 'target': 'クロチェット', 'source': castle,
                            'status': 'en_route', 'tick': 50}},
        'launched_orders': {'I:1': {'target': 'クロチェット'}}}}
    row = {'decision': 'battle_result', 'side': 'defense', 'ally': 'ヘルメス', 'castle': castle}
    rta_chart.observe(mem, [{**row, 'outcome': 'unclassified'}])
    assert set(mem['world']['sorties']) == {'I:1', 'I:2'}
    rta_chart.observe(mem, [{**row, 'outcome': outcome}])
    assert set(mem['world']['sorties']) == {'I:2'}
    assert mem['world']['launched_orders'] == {}


def test_a_route_already_walked_is_offered_under_a_fresh_id():
    # g1841 2026-12-24 23:26: both relays of the plan carried finished ids.
    mem = {'chapter': 6, 'tick': 100}
    first = replan._mechanical_step(_order('ポワソン', 'move'), set(), mem)
    mem['plan'] = {'orders': {f'A:bf8c3dee:{first}': 'done'}}
    assert replan._mechanical_step(_order('ブリオッシュ', 'move'), set(), mem) != first
    again = replan._mechanical_step(_order('ポワソン', 'move'), set(), mem)
    assert again != first
    assert replan._mechanical_step(_order('ポワソン', 'move'), set(), mem) == again
