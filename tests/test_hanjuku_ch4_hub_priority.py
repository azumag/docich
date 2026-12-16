"""owner 2026-12-16: 第4話はビクトリア/マラコビアを先取りし、ハブへ主人公を移す。"""
from docich import hanjuku_chart as chart
from docich.hanjuku.state.regions import world as _world
from docich.hanjuku.strategy import orders


def _memory(captured, garrison, status=None):
    mem = {'chapter': 4, 'tick': 100, 'month': '7-1', 'captured': list(captured),
           'lost': [], 'plan': {'orders': dict(status or {})}, '_records': []}
    _world(mem)['garrison'] = garrison
    return mem


def _order_by_step(step):
    return next(o for o in chart.orders(4) if o['step'] == step)


def test_hub_candidates_are_prioritized_before_other_normal_castles_and_boss():
    rows = list(chart.orders(4))
    index = {row['step']: i for i, row in enumerate(rows)}
    assert [row['target'] for row in rows[:3]] == [
        'ビクトリア', 'マラコビア', 'ビクトリア']
    assert rows[0]['step'] == '4-V1'
    assert rows[1]['step'] == '4-A2'
    assert rows[1]['source'] == 'アルマムーン'
    assert rows[2]['step'] == '4-H1'
    assert index['4-V1'] < index['4-A2'] < index['4-H1'] < index['4-B1']
    for step in ('4-A1', '4-C1', '4-Z1', '4-C2'):
        assert index[step] > index['4-H1']


def test_hero_move_targets_the_hub_as_soon_as_victoria_is_owned():
    move = _order_by_step('4-H1')
    assert (move['general'], move['purpose'], move['target']) == (
        chart.HERO, 'move', chart.hero_hub(4))
    assert chart.hero_hub(4) == 'ビクトリア'
    assert move['after'] == ('captured', 'ビクトリア')
    mem = _memory(['アルマムーン', 'ビクトリア'],
                  {'アルマムーン': [chart.HERO, 'g1'], 'ビクトリア': ['g2']})
    resolved = orders._order_for_step(mem, '4-H1')
    assert resolved['hero_hub_move'] is True


def test_ch4_takes_victoria_then_moves_the_hero_then_strikes_maracobia():
    mem = _memory([], {'アルマムーン': [chart.HERO, 'ヴィーナス', 'ココット', 'ゼウス']})
    with chart.map_context(mem):
        first = orders.next_order(mem)
    assert (first['step'], first['target']) == ('4-V1', 'ビクトリア')

    mem = _memory(['アルマムーン', 'ビクトリア'],
                  {'アルマムーン': [chart.HERO, 'ココット', 'ゼウス'],
                   'ビクトリア': ['ヴィーナス']},
                  {'4-V1': 'launched'})
    with chart.map_context(mem):
        second = orders.next_order(mem)
    assert (second['step'], second['purpose'], second['target']) == (
        '4-H1', 'move', 'ビクトリア')

    mem = _memory(['アルマムーン', 'ビクトリア'],
                  {'アルマムーン': ['ココット', 'ゼウス'],
                   'ビクトリア': [chart.HERO, 'ヴィーナス']},
                  {'4-V1': 'launched', '4-H1': 'launched'})
    with chart.map_context(mem):
        third = orders.next_order(mem)
    assert (third['step'], third['target']) == ('4-A2', 'マラコビア')
