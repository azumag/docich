"""A season-king retry reads the list of the castle it opened (g2059 2027-01-02 08:01:17)."""
import pytest

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku.flows import deploy
from docich.hanjuku_speedrun.hanjuku.os_layer.world import NAME
from docich.hanjuku_speedrun.hanjuku.strategy import orders

ROW = next(o for o in chart.orders(4) if o['step'] == '4-B2')


def state(*, status='pending', plan=('アルマムーン', 'ネクスドリア')):
    """ラビオリ left ビクトリア for 南東 and fell; an adopted plan does not list the kings."""
    adopted = {'step': 'A:6be8769f:J3', 'general': 'ラズベリー', 'source': plan[0], 'target': plan[1],
               'cards': [], 'after': None}
    return {'chapter': 4, 'tick': 100, 'captured': ['ビクトリア', 'ネクスドリア', 'ミヒラギアン'],
            'plan': {'chart_plan': {'orders': [adopted]}, 'orders': {'4-B2': status}, 'active': '4-B2'},
            'world': {'garrison': {}, 'launched_orders': {
                '4-B2': {**ROW, 'general': 'ラビオリ', 'source': 'ビクトリア'}}}}


def test_the_retry_keeps_the_castle_it_starts_from():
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


@pytest.mark.parametrize('change', ['failed', 'unsent', 'listed'])
def test_other_orders_keep_the_charts_castle(change):
    mem = state(status='failed' if change == 'failed' else 'pending')
    if change == 'unsent':
        mem['world']['launched_orders'] = {}
    if change == 'listed':
        mem['plan']['chart_plan'] = None
    assert orders._order_for_step(mem, '4-B2')['source'] == 'ネクスドリア'
