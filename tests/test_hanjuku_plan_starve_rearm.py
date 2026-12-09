"""A plan that cannot rebuild during a siege is re-armed (#4584).

g1190 2026-11-18 65-10..66-10: battles and month screens owned every
observation for an hour, next_order never ran on a map frame, and order_start
stayed 0 while the back-half castles stayed enemy.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich import hanjuku_chart as chart
from docich.hanjuku import orchestrator as O
from docich.hanjuku.strategy import replan


@pytest.fixture()
def armed(monkeypatch):
    calls = []
    monkeypatch.setattr(replan, '_off_chart', lambda mem: calls.append(mem))
    return calls


def memory(**extra):
    mem = {'chapter': 11, 'tick': 100000, 'chart_plan_tick': 45221,
           'world': {'sorties': {}}, 'plan': {'chart_plan': {'orders': []}},
           '_records': []}
    mem.update(extra)
    return mem


def test_a_stale_plan_is_rebuilt_during_a_battle(armed):
    mem = memory()
    assert O.plan_starved_rearm(mem, 'battle', 'battle') is True
    assert armed and mem['chart_plan_tick'] == 100000
    assert any(r['decision'] == 'plan_starved_rearm' for r in mem['_records'])


def test_a_map_frame_is_left_to_the_normal_flow(armed):
    assert O.plan_starved_rearm(memory(), 'field', 'map') is False
    assert not armed


def test_a_fresh_plan_is_not_rebuilt(armed):
    mem = memory(chart_plan_tick=99900)
    assert O.plan_starved_rearm(mem, 'battle', 'battle') is False
    assert not armed


def test_a_march_in_flight_is_not_disturbed(armed):
    mem = memory(world={'sorties': {'S1': {'status': 'en_route'}}})
    assert O.plan_starved_rearm(mem, 'battle', 'battle') is False
    assert not armed


def test_a_settled_record_does_not_block_the_rearm(armed):
    mem = memory(world={'sorties': {'S1': {'status': 'overdue'}}})
    assert O.plan_starved_rearm(mem, 'battle', 'battle') is True
    assert armed


def test_boss_only_without_candidates_rearms_immediately_off_map(armed, monkeypatch):
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    normal = [c for c in chart.castles(10) if not chart.is_boss_castle(c)]
    captured = [c for c in normal if c != chart.home_castle(10)]
    mem = memory(chapter=10, tick=716, chart_plan_tick=None,
                 captured=captured, lost=[],
                 world={'sorties': {}, 'garrison': {'コッカーニュ': ['シュガー', 'ジキタリス']}},
                 plan={'chart_plan': {'orders': []}, 'orders': {}})
    assert O.plan_starved_rearm(mem, 'event', 'month_menu') is True
    assert armed == [mem]


def test_covered_boss_order_keeps_the_generic_rearm_window(armed, monkeypatch):
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    normal = [c for c in chart.castles(10) if not chart.is_boss_castle(c)]
    captured = [c for c in normal if c != chart.home_castle(10)]
    step = 'A:p:Mboss'
    order = {'step': step, 'general': 'シュガー', 'source': 'トルストリア', 'target': 'ボス',
             'cards': [], 'after': None, 'purpose': 'attack'}
    mem = memory(chapter=10, tick=716, chart_plan_tick=700,
                 captured=captured, lost=[],
                 world={'sorties': {}, 'garrison': {'トルストリア': ['どうし', 'シュガー']}},
                 plan={'chart_plan': {'orders': [order]}, 'orders': {step: 'pending'}})
    assert O.plan_starved_rearm(mem, 'event', 'month_menu') is False
    assert not armed
