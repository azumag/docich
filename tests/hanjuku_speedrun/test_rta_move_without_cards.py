"""札を1枚も取らずに一覧を閉じた自城への移動は、札なしのまま出撃する。

g2059 2027-01-02 10:23:32-10:23:37 (chapter 5): エピィ was to walk アルマムーン→カルーン
with クースカン x2 and ころぼぐんだん x3 in stock. Neither fills all three slots, so the
move closed the list; the auto-carry then planned クースカン again, the departure panel
read empty and the move was cancelled after seven readings.
"""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun import hanjuku_policy as policy
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import parse
from docich.hanjuku_speedrun.hanjuku.state.regions import plan as _plan_region
from docich.hanjuku_speedrun.hanjuku.strategy.kit import _deploy_cards

from .test_hanjuku_chapter9_cursor_order_cards import _card_memory, _step

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures' / 'hanjuku'


def screen(name):
    return parse(read_png(FIXTURES / name).resized())


@pytest.fixture
def mem(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    memory = _card_memory(chapter=5)
    memory['captured'] = ['カルーン']
    memory['chart_adjust']['interim_order'].update(
        purpose='move', cards=[], general='エピィ', source='アルマムーン', target='カルーン',
        hero_hub_follow=True)
    memory['sortie_general'] = {memory['_test_step']: 'エピィ'}
    memory['card_stock'] = {'クースカン': 2, 'ころぼぐんだん': 3}
    return memory


def test_the_move_departs_with_the_empty_kit_it_chose(mem):
    assert _step(mem, screen('g2059-move-card-list.png')) == [policy.pad('b')]
    assert mem['picked'] == []
    actions = _step(mem, screen('g2059-move-confirm-empty.png'))
    assert [a for a in actions if a.get('type') != 'wait'][:1] == [policy.pad('a')]
    assert not [r for r in mem['_records'] if r.get('decision') in ('sortie_kit_empty_cancel', 'order_failed')]


@pytest.mark.parametrize('purpose,override,cards', [
    ('move', [], []),                       # read and closed with nothing taken
    ('move', None, ['クースカン']),          # the list has not been read yet
    ('attack', [], ['クースカン']),          # an attack still goes with a card
])
def test_only_a_closed_move_stays_without_cards(mem, purpose, override, cards):
    order = {'step': 'x', 'general': 'エピィ', 'source': 'アルマムーン', 'target': 'カルーン',
             'purpose': purpose, 'cards': []}
    if override is not None:
        _plan_region(mem).setdefault('card_override', {})['x'] = override
    assert _deploy_cards(order, mem) == cards
