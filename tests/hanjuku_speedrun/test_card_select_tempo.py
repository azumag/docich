"""The sortie card list is left in as few looks as possible (g1906 2026-12-28 02:11:48-02:12:07, v2439).

ゼウス stood 19 s on it: one row per look for three cards the army did not hold,
then five looks at the last page for each of them. The others took their three
ミックミー one look at a time.
"""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun import hanjuku_policy as policy
from docich.hanjuku_speedrun.hanjuku.flows import deploy
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import parse
from docich.hanjuku_speedrun.hanjuku.strategy.kit import _deploy_cards
from .test_hanjuku_sortie_evidence import measured_card_select
from .test_rta_unread_stock import RULE, _order

FIXTURES = Path(__file__).resolve().parent.parent / 'fixtures' / 'hanjuku'
HELD = [('イッテツーン', 8), ('ダイチスイム', 1), ('ブラッキー', 20), ('グリンボー', 21), ('ノリウツール', 1),
        ('クースカン', 4), ('ミックミー', 19), ('ころぼぐんだん', 2), ('バグストーム', 4)]
A, DOWN, UP, B = (policy.pad(name) for name in ('a', 'down', 'up', 'b'))
GAP = {'type': 'wait', 'ms': deploy.CARD_PICK_RELEASE_MS}
THREE = ('グリンボー',) * 3       # ID 5 each: the enemy-egg limit (47) does not cut the kit


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _memory(monkeypatch, cards, **extra):
    order = _order(cards=cards)
    monkeypatch.setattr(deploy, '_order', lambda mem: order)
    return order, {'chapter': 4, 'tick': 1, 'variant': 'chart_adjusted', 'captured': [], '_records': [],
                   'orders': {order['step']: 'pending'}, 'active': order['step'],
                   'sortie_general': {order['step']: 'ゼウス'}, **extra}


class Panel:
    """The four-row window as the game moves it; no wrap at either end."""

    def __init__(self, held=HELD, *, lost=0):
        self.held, self.top, self.cursor, self.left, self.lost = list(held), 0, 0, 3, lost
        self.taken, self.closed = [], False

    def screen(self):
        rows = self.held[self.top:self.top + 4]
        return measured_card_select([c for c, _ in rows], stocks=[n for _, n in rows], remaining=str(self.left),
                                    selected=self.cursor - self.top, more_above=self.top > 0,
                                    more_below=self.top + 4 < len(self.held))

    def press(self, actions):
        for action in actions:
            if action == B:
                self.closed = True
            elif action == A and self.lost and self.taken:
                self.lost -= 1
            elif action == A:
                assert self.left, 'an A past the last slot approves the departure'
                card, stock = self.held[self.cursor]
                self.held[self.cursor], self.left = (card, stock - 1), self.left - 1
                self.taken.append(card)
            elif action in (DOWN, UP):
                self.cursor = max(0, min(len(self.held) - 1, self.cursor + (1 if action == DOWN else -1)))
                self.top = min(max(self.top, self.cursor - 3), self.cursor)
        return self.closed or not self.left


def _looks(panel, mem, limit=40):
    for look in range(1, limit):
        if panel.press(policy.deploy_step(panel.screen(), mem)):
            return look
    raise AssertionError('the card list was never left')


def test_three_cards_the_army_does_not_hold_are_replaced_after_they_drop(monkeypatch):
    """The long list drops the written kit together, then carries measured stock."""
    order, mem = _memory(monkeypatch, RULE)
    panel = Panel()
    assert _looks(panel, mem) <= 8              # 27 in production
    assert not panel.closed
    assert panel.taken == ['クースカン', 'ミックミー', 'ミックミー']
    dropped = [r['card'] for r in mem['_records'] if r['decision'] == 'card_dropped']
    assert dropped == list(RULE)
    assert all(mem['card_stock'][card] == 0 for card in RULE)
    assert 'card_kit_rewritten' in [r['decision'] for r in mem['_records']]
    assert _deploy_cards(order, mem) == ['クースカン', 'ミックミー', 'ミックミー']


def test_every_listed_card_is_seen_on_the_way_to_an_unread_one(monkeypatch):
    _, mem = _memory(monkeypatch, RULE)
    _looks(Panel(), mem)
    left = dict(HELD)
    left['クースカン'] -= 1
    left['ミックミー'] -= 2
    assert {card: mem['card_stock'][card] for card, _ in HELD} == left


def test_the_last_page_on_the_live_screen_needs_no_more_downs(monkeypatch):
    order, mem = _memory(monkeypatch, RULE)
    frame = read_png(FIXTURES / 'g1906-card-select-bottom-zeus.png')
    inventory = policy._measured_card_select(parse(frame), frame)
    assert [r['card'] for r in inventory['rows']] == ['クースカン', 'ミックミー', 'ころぼぐんだん', 'バグストーム']
    assert inventory['more_below'] is False
    assert policy.deploy_step(parse(frame), mem, frame=frame) == []
    assert policy.deploy_step(parse(frame), mem, frame=frame) == []
    assert 'card_kit_rewritten' in [r['decision'] for r in mem['_records']]
    assert _deploy_cards(order, mem) == ['クースカン', 'ミックミー', 'ミックミー']


def test_three_copies_are_one_input_with_exactly_three_a(monkeypatch):
    _, mem = _memory(monkeypatch, THREE)
    panel = Panel()
    panel.cursor = 3
    actions = policy.deploy_step(panel.screen(), mem)
    assert actions == [A, GAP, A, GAP, A]
    assert panel.press(actions) and panel.taken == list(THREE)
    assert mem['picked'] == list(THREE) and mem['card_stock']['グリンボー'] == 18


@pytest.mark.parametrize('stock, left, count', [(2, 3, 2), (19, 2, 2), (19, 1, 1)])
def test_a_batch_stays_within_the_stock_and_the_free_slots(monkeypatch, stock, left, count):
    _, mem = _memory(monkeypatch, THREE)
    panel = Panel([('グリンボー', stock)])
    panel.left = left
    assert policy.deploy_step(panel.screen(), mem).count(A) == count


def test_a_copy_the_game_did_not_take_is_picked_again(monkeypatch):
    _, mem = _memory(monkeypatch, THREE)
    panel = Panel(lost=1)
    panel.cursor = 3
    assert _looks(panel, mem) == 3              # batch, one more reading, the missing copy
    assert panel.taken == list(THREE) == mem['picked'] and not panel.closed
    assert 'card_pick_short' in [r['decision'] for r in mem['_records']]


def test_a_panel_not_redrawn_after_a_batch_is_not_ledger_drift(monkeypatch):
    _, mem = _memory(monkeypatch, THREE)
    panel = Panel()
    panel.cursor = 3
    before = panel.screen()
    assert policy.deploy_step(before, mem).count(A) == 3
    assert policy.deploy_step(before, mem) == []
    assert mem['card_stock']['グリンボー'] == 18 and mem['picked'] == list(THREE)
    assert 'ledger_drift' not in [r['decision'] for r in mem['_records']]


def test_the_cursor_goes_to_a_visible_row_in_one_input_without_a(monkeypatch):
    _, mem = _memory(monkeypatch, ('グリンボー',))
    assert policy.deploy_step(Panel().screen(), mem) == [DOWN] * 3


def test_a_whole_list_in_id_order_still_rewrites_the_kit(monkeypatch):
    """v2360 acts on the second look; the absence proof must not drop first."""
    order, mem = _memory(monkeypatch, RULE)
    panel = Panel([('ダイチスイム', 2), ('グリンボー', 9), ('ミックミー', 5)])
    for _ in range(2):
        assert policy.deploy_step(panel.screen(), mem) == []
    seen = [r['decision'] for r in mem['_records']]
    assert 'card_kit_rewritten' in seen and 'card_dropped' not in seen
    assert _deploy_cards(order, mem) == ['グリンボー', 'ミックミー']


@pytest.mark.parametrize('arrow', [None, True])
def test_a_card_that_may_be_below_is_not_absent(arrow):
    rows = [{'card': c, 'stock': n, 'y': 55 + 16 * i} for i, (c, n) in enumerate(HELD[-4:])]
    panel = {'rows': rows, 'selected_y': 103, 'remaining': 3, 'more_above': True, 'more_below': arrow}
    assert not deploy._card_proven_absent('ファバード', panel)
    assert deploy._card_proven_absent('ファバード', {**panel, 'more_below': False})
