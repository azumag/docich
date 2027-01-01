"""An order planned empty takes the cards the list shows (g2059 2027-01-02 05:53:50, 05:54:52, v2584)."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun import hanjuku_policy as policy
from docich.hanjuku_speedrun.hanjuku.flows import deploy
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import parse
from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart
from docich.hanjuku_speedrun.hanjuku.strategy.kit import _deploy_cards

FRAME = Path(__file__).resolve().parent.parent / 'fixtures' / 'hanjuku' / 'g2059-card-list-restocked.png'
GENERAL = 'コリアンダー'
SIDE = {'step': 'A:1:M1', 'general': GENERAL, 'source': 'グリン', 'target': 'リグア', 'cards': [], 'after': None,
        'purpose': 'retake', 'kit_policy': 'normal_sortie', 'note': '暫定: コリアンダーで奪われたリグアを奪還'}
RULE = {**SIDE, 'source': 'アバロン', 'target': 'メガパタ', 'note': 'チャート3-retake-6: コリアンダーでメガパタへ'}
WAITING = {**SIDE, 'step': 'A:1:M2', 'general': '—', 'source': 'コラダイン', 'target': 'イーピヨル'}
A, B = policy.pad('a'), policy.pad('b')


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _memory(monkeypatch, order, *, chapter=3, stock=None, others=(), **extra):
    monkeypatch.setattr(deploy, '_order', lambda mem: order)
    orders = [order, *others]
    return {'chapter': chapter, 'tick': 1, 'variant': 'chart_adjusted', 'captured': [], '_records': [],
            'orders': {o['step']: 'pending' for o in orders}, 'active': order['step'],
            'sortie_general': {order['step']: GENERAL}, 'picked': [],
            'card_stock': {'グリンボー': 0} if stock is None else stock,
            'card_zero_at_start': {'step': order['step'], 'cards': ['グリンボー', 'イッテツーン']},
            'plan': {'chart_plan': {'orders': orders}}, **extra}


def _look(mem):
    frame = read_png(FRAME)
    return policy.deploy_step(parse(frame), mem, frame=frame)


def _rewrites(mem):
    return [r['observed_metric'] for r in mem['_records'] if r['decision'] == 'card_kit_rewritten']


@pytest.mark.parametrize('order, stock', [
    (SIDE, {'グリンボー': 0, 'イッテツーン': 0}),          # the three came back after the plan
    (RULE, {'イッテツーン': 0}),                           # the count was unknown when it was planned
])
def test_the_cards_on_the_live_list_are_taken(monkeypatch, order, stock):
    mem = _memory(monkeypatch, order, stock=stock)
    assert _deploy_cards(order, mem) == []
    assert _look(mem) == []                                # B before v2584: she left with nothing
    assert [(m['cards'], m['evidence']) for m in _rewrites(mem)] == [(['グリンボー'], 'stock_seen_after_plan')]
    assert _deploy_cards(order, mem) == ['グリンボー']
    assert _look(mem) == [A]
    assert mem['picked'] == ['グリンボー'] and mem['card_stock']['グリンボー'] == 2
    assert len(_rewrites(mem)) == 1


@pytest.mark.parametrize('order, extra', [
    # The chart sends ゼウス to グリン without cards on purpose.
    ({**RULE, 'target': 'グリン', 'note': 'チャート3-open: ゼウスでグリンへ'}, {}),
    (SIDE, {'chapter': 1}),                                                     # its rules name every card
    (SIDE, {'others': ({**WAITING, 'cards': ['グリンボー'] * 3},)}),             # they are the next order's
    (SIDE, {'card_drop': {SIDE['step']: ['グリンボー']}}),
    (SIDE, {'kit_spent': {SIDE['step']: ['グリンボー']}}),
])
def test_otherwise_the_list_is_left_empty_handed(monkeypatch, order, extra):
    mem = _memory(monkeypatch, order, **extra)
    assert _look(mem) == [B]
    assert not _rewrites(mem) and not mem['picked']


def test_a_waiting_order_keeps_only_its_own_cards(monkeypatch):
    mem = _memory(monkeypatch, SIDE, others=({**WAITING, 'cards': ['グリンボー']},))
    assert _look(mem) == [] and _deploy_cards(SIDE, mem) == ['グリンボー']


@pytest.mark.parametrize('order, stock', [
    ({**SIDE, 'purpose': 'move'}, {'グリンボー': 3}),
    ({**SIDE, 'roster_probe': True}, {'グリンボー': 3}),
    ({**SIDE, 'target': 'ボス'}, {'グリンボー': 3}),
    (SIDE, {'クースカン': 2, 'ゼンマイン': 1}),              # the boss's
])
def test_moves_list_reads_the_boss_and_his_cards_are_not_touched(monkeypatch, order, stock):
    assert rta_chart.kit_now(_memory(monkeypatch, order, stock=stock), order, GENERAL) == []
