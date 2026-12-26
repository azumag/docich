"""A chapter's first order does not leave with nothing because its stock was unread (g1874 2026-12-26 15:57, v2360)."""
import pytest

from docich.hanjuku_speedrun import hanjuku_policy as policy
from docich.hanjuku_speedrun.hanjuku.flows import deploy
from docich.hanjuku_speedrun.hanjuku.state.regions import plan as _plan_region
from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart
from docich.hanjuku_speedrun.hanjuku.strategy.kit import _deploy_cards
from .test_hanjuku_sortie_evidence import measured_card_select

RULE = ('エンジェリン', 'マグネガキン', 'ファバード')
NAMES, STOCKS = ('ミックミー', 'グリンボー', 'ダイチスイム'), (5, 9, 2)


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _order(target='ビクトリア', note='チャート4-open: ゼウスでビクトリアへ', cards=RULE):
    return {'step': 'A:1:M1', 'general': 'ゼウス', 'source': 'アルマムーン', 'target': target,
            'cards': cards, 'after': None, 'purpose': 'attack', 'note': note}


def _sortie(monkeypatch, order, looks=2, **panel):
    monkeypatch.setattr(deploy, '_order', lambda mem: order)
    mem = {'chapter': 4, 'tick': 1, 'variant': 'chart_adjusted', 'captured': [], '_records': [],
           'orders': {order['step']: 'pending'}, 'active': order['step'],
           'sortie_general': {order['step']: 'ゼウス'}}
    arrows = {'more_above': False, 'more_below': False, **panel}
    actions = None
    for _ in range(looks):
        actions = policy.deploy_step(measured_card_select(NAMES, stocks=STOCKS, **arrows), mem)
    return mem, actions, [r['decision'] for r in mem['_records']]


def test_the_kit_is_written_from_the_list_on_screen(monkeypatch):
    order = _order()
    mem, _, seen = _sortie(monkeypatch, order)
    assert 'card_kit_rewritten' in seen and 'card_dropped' not in seen
    # The same two the plan writes when the stock is known.
    known = rta_chart.kit_from(mem, order, 'ゼウス', dict(zip(NAMES, STOCKS)))
    assert _deploy_cards(order, mem) == known == ['グリンボー', 'ミックミー']
    screen = measured_card_select(NAMES, stocks=STOCKS, selected=1, more_above=False, more_below=False)
    assert policy.deploy_step(screen, mem) == [policy.pad('a')]
    assert mem['picked'] == ['グリンボー']


@pytest.mark.parametrize('order, looks, panel', [
    (_order(), 1, {}),                                    # one reading is not enough
    (_order(), 4, {'more_below': True}),                  # rows are hidden
    (_order(cards=('グリンボー', 'エンジェリン')), 2, {}),    # part of it is there
    (_order(target='ボス'), 4, {}),
    (_order(note='暫定: ゼウスでビクトリアを攻撃'), 4, {}),   # a side order leaves the good cards
])
def test_otherwise_it_stays_as_written(monkeypatch, order, looks, panel):
    mem, _, seen = _sortie(monkeypatch, order, looks, **panel)
    assert 'card_kit_rewritten' not in seen
    assert not (_plan_region(mem).get('card_override') or {})
