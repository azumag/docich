"""Cheap cards are bought first and the slots still empty at the card list take them (g2059, v2605)."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun import hanjuku_policy as policy
from docich.hanjuku_speedrun.hanjuku.flows import battle, deploy
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import parse
from docich.hanjuku_speedrun.hanjuku.strategy import bargains, orders, rta_chart
from docich.hanjuku_speedrun.hanjuku.strategy.kit import _deploy_cards

# One row: グリンボー, three in stock, three slots open.
FRAME = Path(__file__).resolve().parent.parent / 'fixtures' / 'hanjuku' / 'g2059-card-list-restocked.png'
SIDE = {'step': 'A:1:M1', 'general': 'コリアンダー', 'source': 'グリン', 'target': 'リグア', 'cards': ['グリンボー'],
        'after': None, 'purpose': 'retake', 'note': '暫定: コリアンダーで奪われたリグアを奪還'}
WAITING = {**SIDE, 'step': 'A:1:M2', 'general': 'セミヨン', 'source': 'コラダイン', 'target': 'イーピヨル'}
A, B = policy.pad('a'), policy.pad('b')


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _memory(order, *, chapter=3, stock=None, others=(), picked=('グリンボー',), **plan):
    plans = [order, *others]
    return {'chapter': chapter, 'tick': 1, 'variant': 'chart_adjusted', '_records': [],
            'captured': ['グリン', 'コラダイン', 'アバロン'], 'picked': list(picked), 'active': order['step'],
            'orders': {o['step']: 'pending' for o in plans}, 'card_stock': dict(stock or {'グリンボー': 12}),
            'sortie_general': {order['step']: order['general']},
            'plan': {'chart_plan': {'orders': plans}, **plan}}


def _fill(mem, order=SIDE):
    return rta_chart.slots_to_fill(mem, order, mem['picked'])


def test_a_side_order_leaves_with_three_cards_when_the_list_has_them(monkeypatch):
    # キッシュ and ヘスティア left with one of 13 and 12.
    monkeypatch.setattr(deploy, '_order', lambda mem: SIDE)
    mem = _memory(SIDE, picked=(), stock={'グリンボー': 3})
    frame = read_png(FRAME)
    assert policy.deploy_step(parse(frame), mem, frame=frame) == [A]
    assert mem['picked'] == ['グリンボー']
    assert policy.deploy_step(parse(frame), mem, frame=frame) == []       # B before v2605
    assert _deploy_cards(SIDE, mem) == ['グリンボー'] * 3
    filled = [r['observed_metric'] for r in mem['_records'] if r['decision'] == 'card_slots_filled']
    assert [(m['picked'], m['added']) for m in filled] == [(['グリンボー'], ['グリンボー'] * 2)]


@pytest.mark.parametrize('picked, stock, added', [
    (('グリンボー',), {'グリンボー': 1, 'ブラッキー': 4}, ['グリンボー', 'ブラッキー']),
    (('ミックミー',), {'ミックミー': 9, 'クースカン': 20, 'グリンボー': 5}, ['グリンボー'] * 2),      # the boss's stay
    (('ころぼぐんだん', 'ミックミー'), {'グリンボー': 5}, ['グリンボー']),                          # 23+17+5
    (('グリンボー',) * 3, {'グリンボー': 5}, []),
    ((), {'グリンボー': 5}, []),                                                                  # written without cards
])
def test_only_cheap_cards_are_added(picked, stock, added):
    assert _fill(_memory(SIDE, picked=picked, stock=stock)) == added


@pytest.mark.parametrize('eggless, added', [(False, []), (True, ['グリンボー'])])
def test_the_id_sum_counts_only_where_an_egg_may_be(monkeypatch, eggless, added):
    monkeypatch.setattr(rta_chart, 'eggless_castle', lambda mem, target: eggless)
    assert _fill(_memory(SIDE, picked=('ころぼぐんだん',) * 2)) == added          # 23+23+5 is over 47


@pytest.mark.parametrize('order, chapter', [
    (SIDE, 1), (SIDE, 2), ({**SIDE, 'purpose': 'move'}, 3), ({**SIDE, 'roster_probe': True}, 3),
    ({**SIDE, 'target': 'ボス'}, 3)])
def test_the_charted_chapters_moves_and_the_boss_stay_as_written(order, chapter):
    assert _fill(_memory(order, chapter=chapter), order) == []


def test_the_cards_of_waiting_orders_are_left():
    def added(stock, *others):
        return _fill(_memory(SIDE, stock={'グリンボー': stock}, others=others))
    assert added(4, {**WAITING, 'cards': ['グリンボー'] * 3}) == ['グリンボー']
    assert added(2, {**WAITING, 'cards': []}) == ['グリンボー']                    # one for who has none yet
    assert added(2, {**WAITING, 'cards': [], 'purpose': 'move'}) == ['グリンボー'] * 2


def test_the_kings_of_chapter_four_keep_two_each(monkeypatch):
    order = {**SIDE, 'source': 'ビクトリア', 'target': 'フヌイヌム', 'purpose': 'attack'}
    assert _fill(_memory(order, chapter=4, stock={'グリンボー': 8}), order) == []
    assert _fill(_memory(order, chapter=4, stock={'グリンボー': 12}), order) == ['グリンボー'] * 2
    assert _fill(_memory(order, chapter=4, stock={'グリンボー': 8, 'ブラッキー': 6}), order) == ['ブラッキー'] * 2
    monkeypatch.setattr(orders, '_site_king_down', lambda mem, site: True)
    assert _fill(_memory(order, chapter=4, stock={'グリンボー': 8}), order) == ['グリンボー'] * 2


def test_a_dropped_card_is_not_asked_for_again():
    mem = _memory(SIDE)
    mem['card_drop'] = {SIDE['step']: ['グリンボー']}
    assert _fill(mem) == []


def test_the_filled_kit_is_the_planned_one_to_the_fight_and_the_confirmation():
    # Written into ``card_override`` it opened the fight ahead of ミックミー, and a
    # dropped copy was counted as carried.
    order = {**SIDE, 'cards': ['グリンボー', 'グリンボー']}
    mem = _memory(order, chapter=5, picked=['グリンボー', 'ミックミー'], stock={'ブラッキー': 4},
                  card_override={})
    mem.update(strong_card_kit={order['step']: 'ミックミー'}, card_drop={order['step']: ['グリンボー']})
    assert deploy._fill_card_slots(mem, order, {'remaining': 1})
    assert _deploy_cards(order, mem) == ['グリンボー', 'ミックミー', 'ブラッキー']
    assert battle._retry_override_tactics(mem, {'step': order['step']}, 'ヘスティア') == []
    mem['card_drop'][order['step']].append('ブラッキー')
    assert _deploy_cards(order, mem) == ['グリンボー', 'ミックミー']
    assert _deploy_cards({**order, 'step': 'A:1:M9'}, mem) == ['グリンボー', 'グリンボー']


def test_a_rare_kit_is_left_alone():
    mem = _memory(SIDE)
    mem['rare_card_kit'] = {SIDE['step']: ['ファバード']}
    assert not deploy._fill_card_slots(mem, SIDE, {'remaining': 2})


CHAPTER_4 = {'ころぼぐんだん': 5, 'クースカン': 24, 'グリンボー': 6, 'デッドガン': 16, 'ピッグローラー': 10,
             'フットバース': 4, 'ブラッキー': 3, 'ブレイコウ': 20}


def _bought(gold, stock):
    mem = {'chapter': 4, 'captured': [], 'lost': [], 'month': '4-5', 'card_stock': {**dict.fromkeys(CHAPTER_4, 0), **stock}}
    shop = {'key': '4-5', 'items': [], 'bought': [], 'gold_start': gold, 'egg': 'done', 'recruit': 'done',
            'soldiers': 0, 'soldiers_done': True, 'chikujou': 'done'}
    header = {'year': 4, 'month': 5, 'gold': gold}
    bargains.plan_bargains(mem, shop, header)
    bargains.plan_bargains(mem, shop, header, listed=CHAPTER_4)
    return dict(shop['items'])


def test_a_poor_month_buys_cards_for_four_armies_not_for_one():
    # 48G bought two クースカン, 54G two and one グリンボー.
    bought = _bought(78, {})
    assert bought['グリンボー'] == 6 and bought['ブラッキー'] == 6
    assert sum(bought.values()) >= 12


def test_a_stocked_shelf_leaves_the_money_for_the_strong_cards():
    assert next(iter(_bought(78, {'グリンボー': 6, 'ブラッキー': 6}))) == 'クースカン'
