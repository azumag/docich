"""Camps left beside a finished 四季王 are fetched (owner 2026-12-24)."""
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku.flows import recall, site_camps
from docich.hanjuku_speedrun.hanjuku.os_layer import navigation, readers
from docich.hanjuku_speedrun.hanjuku.state.regions import flow as _flow
from docich.hanjuku_speedrun.hanjuku.strategy import orders

SITE = '四季王城(南東)'
MAP = SimpleNamespace(kind='map')
FRAME = object()


@pytest.fixture
def field(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    seen = {'camps': [], 'goals': [], 'move': [{'type': 'pad', 'buttons': ['right']}]}
    monkeypatch.setattr(readers, 'own_camps', lambda frame: seen['camps'])

    def nav(screen, mem, frame, goal):
        seen['goals'].append(goal)
        return seen['move']

    def start(screen, mem, frame):
        _flow(mem)['recall'] = {'stage': 'to_camp'}
        return [{'type': 'pad', 'buttons': ['a']}]

    monkeypatch.setattr(orders, 'order_dispatch_starved', lambda mem: False)
    monkeypatch.setattr(navigation, 'nav_step', nav)
    monkeypatch.setattr(recall, 'camp_recall_step', start)
    return seen


def memory(**row):
    return {'chapter': 4, 'tick': 1000, 'season_sites': {
        SITE: {'state': 'closed', 'camp': 18, 'chapter': 4, 'last_read_tick': 990, **row}}}


def test_the_cursor_walks_to_the_camp_and_the_recall_takes_over_for_both(field):
    mem = memory()
    assert site_camps.step(MAP, mem, FRAME) == field['move']
    assert field['goals'] == [list(chart.castles(4)[SITE])]
    field['camps'] = [{'target': (100, 100)}]
    assert site_camps.step(MAP, mem, FRAME)[0]['buttons'] == ['a']
    assert site_camps.step(MAP, mem, FRAME) is None          # the recall owns the field
    _flow(mem).pop('recall')
    field['camps'] = []
    assert site_camps.step(MAP, mem, FRAME) == field['move']  # the second tent
    field['move'] = 'arrived'
    assert site_camps.step(MAP, mem, FRAME) is None
    assert site_camps.step(MAP, mem, FRAME) is None          # nobody left: no new trip
    mem['tick'] += site_camps.RETRY_TICKS
    assert 'trip' not in mem[site_camps.KEY]
    field['move'] = [{'type': 'pad', 'buttons': ['right']}]
    assert site_camps.step(MAP, mem, FRAME) is None          # same old whole-map reading
    mem['season_sites'][SITE]['last_read_tick'] = mem['tick']
    assert site_camps.step(MAP, mem, FRAME) == field['move']


def test_no_trip_without_a_camp_or_while_the_field_is_busy(field, monkeypatch):
    assert site_camps.step(MAP, memory(camp=0), FRAME) is None
    assert site_camps.step(MAP, memory(state='open'), FRAME) is None
    assert site_camps.step(MAP, {**memory(), 'castle_jump': {'step': 'x'}}, FRAME) is None
    assert site_camps.step(MAP, {**memory(), 'chapter': 5}, FRAME) is None
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    assert site_camps.step(MAP, memory(), FRAME) is None


def test_a_trip_that_never_arrives_is_bounded(field):
    mem = memory()
    for _ in range(site_camps.READ_LIMIT):
        assert site_camps.step(MAP, mem, FRAME) == field['move']
    assert site_camps.step(MAP, mem, FRAME) is None
    assert mem[site_camps.KEY]['done'][SITE]['recalled'] is False
