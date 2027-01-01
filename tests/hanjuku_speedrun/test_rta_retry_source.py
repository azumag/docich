"""A season-king retry reads the list of the castle it opened (g2059 2027-01-02 08:01:17)."""
import pytest

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku import orchestrator
from docich.hanjuku_speedrun.hanjuku.flows import deploy, map as map_flow
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Screen
from docich.hanjuku_speedrun.hanjuku.os_layer.world import NAME
from docich.hanjuku_speedrun.hanjuku.strategy import orders

ROW = next(o for o in chart.orders(4) if o['step'] == '4-B2')


def state(source='ビクトリア', *, active='4-B2', step='4-B2'):
    """ラビオリ left ビクトリア for 南東 and fell; an adopted plan does not list the kings."""
    adopted = {'step': 'A:6be8769f:J3', 'general': 'ラズベリー', 'source': 'アルマムーン',
               'target': 'ネクスドリア', 'cards': [], 'after': None}
    return {'chapter': 4, 'tick': 100, 'captured': ['ビクトリア', 'ネクスドリア', 'ミヒラギアン'],
            'plan': {'chart_plan': {'orders': [adopted]}, 'orders': {'4-B2': 'pending'}, 'active': active,
                     'order_origin': {'step': step, 'source': source}},
            'world': {'garrison': {}, 'launched_orders': {
                '4-B2': {**ROW, 'general': 'ラビオリ', 'source': 'ビクトリア'}}}}


def test_the_running_order_keeps_the_castle_it_started_from():
    order = orders._order_for_step(state(), '4-B2')
    assert ROW['source'] == 'ネクスドリア'
    assert order['source'] == 'ビクトリア'
    assert (order['general'], order['cards']) == (ROW['general'], ROW['cards'])    # picked afresh


def test_the_opened_list_is_recorded_for_that_castle(monkeypatch):
    mem = state()
    monkeypatch.setattr(deploy, '_listed_generals', lambda *_: [NAME, 'キール'])
    monkeypatch.setattr(deploy, '_present_generals', lambda *_: [NAME, 'キール'])
    deploy._observe_garrison(None, mem, orders._order_for_step(mem, '4-B2'))
    assert mem['world']['garrison'] == {'ビクトリア': [NAME, 'キール']}


@pytest.mark.parametrize('over', [{'source': 'ネクスドリア'}, {'active': None}, {'step': '4-B1'}, {'source': None}, {'source': ''}])
def test_an_order_the_chart_started_keeps_the_charts_castle(over):
    """The earlier departure alone is no reason: next_order may have passed over the retry."""
    assert orders._order_for_step(state(**over), '4-B2')['source'] == 'ネクスドリア'


@pytest.mark.parametrize('general,castle', [('ラビオリ', 'ビクトリア'), (NAME, 'ネクスドリア')])
def test_the_map_notes_the_castle_next_order_chose(monkeypatch, general, castle):
    """The retry and the chart's own row share a step; whichever starts names the castle."""
    mem = state(active=None)
    mem['plan'].pop('order_origin')
    mem['cursor'] = [520, 880]
    monkeypatch.setattr(map_flow, 'next_order', lambda *_: {**ROW, 'general': general, 'source': castle})
    monkeypatch.setattr(map_flow, '_world_map_wanted', lambda _mem: False)
    monkeypatch.setattr(map_flow, '_off_chart', lambda _mem: None)
    monkeypatch.setattr(map_flow, '_measured_goal', lambda *_: None)
    map_flow.map_step(Screen(lines=[], hand=None, text='', kind='map', cursor=(140, 120)), mem, None)
    assert mem['plan']['active'] == '4-B2'
    assert orders._order_for_step(mem, '4-B2')['source'] == castle


def test_a_plan_started_on_the_field_forgets_the_earlier_retry(monkeypatch):
    """plan_starved_rearm starts the same step from the plan's castle; the plan may then be replaced."""
    mem = state(active=None)
    mem['plan']['chart_plan'] = {'source': 'mechanical', 'orders': [dict(ROW)]}
    for name, answer in (('_ready', True), ('_source_list_open', True), ('_retake_reserved', False),
                         ('_source_spare_missing', False)):
        monkeypatch.setattr(orders, name, lambda *_a, _answer=answer, **_k: _answer)
    monkeypatch.setattr(orders, '_owned', lambda _mem: {c for c in chart.castles(4) if not chart.is_boss_castle(c)})
    assert orchestrator.plan_starved_rearm(mem, 'field', 'map') is True
    assert mem['plan']['active'] == '4-B2'
    mem['plan']['chart_plan'] = state()['plan']['chart_plan']
    assert orders._order_for_step(mem, '4-B2')['source'] == 'ネクスドリア'
