"""自城への移動では、切り札を探さず画面にある多い札をまとめて持つ。

g1841 2026-12-25 21:52:48-21:53:05: マカデミア searched the list for 17 seconds to walk to ヘリオポリス.
"""
import pytest

from docich.hanjuku_speedrun import hanjuku_policy as policy
from docich.hanjuku_speedrun.hanjuku.flows import deploy
from docich.hanjuku_speedrun.hanjuku.state.regions import plan as _plan_region

from .test_hanjuku_chapter9_cursor_order_cards import _card_memory, _step
from .test_hanjuku_sortie_evidence import measured_card_select

ROWS = ('イッテツーン', 'ダイチスイム', 'ブラッキー', 'フットバース')


@pytest.fixture
def mem(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    memory = _card_memory(chapter=12)
    memory['chart_adjust']['interim_order']['purpose'] = 'move'
    return memory


def test_the_cursor_goes_to_the_nearest_plentiful_card(mem):
    screen = measured_card_select(ROWS, selected=0, stocks=['4', '2', '70', '69'])
    assert _step(mem, screen) == [policy.pad('down')] * 2
    assert mem['picked'] == []


def test_every_slot_is_filled_in_one_run(mem):
    screen = measured_card_select(ROWS, selected=2, stocks=['4', '2', '70', '69'], remaining='3')
    actions = _step(mem, screen)
    assert [a for a in actions if a.get('type') != 'wait'] == [policy.pad('a')] * 3
    assert mem['picked'] == ['ブラッキー'] * 3


def test_with_only_scarce_cards_the_largest_stock_goes(mem):
    screen = measured_card_select(ROWS, selected=0, stocks=['4', '2', '3', '9'], remaining='3')
    assert _step(mem, screen) == [policy.pad('down')] * 3


def test_a_full_kit_or_an_unusable_page_closes_the_list(mem):
    mem['picked'] = ['ブラッキー'] * 3
    assert _step(mem, measured_card_select(ROWS, selected=2, remaining='0')) == [policy.pad('b')]
    mem['picked'] = []
    unusable = measured_card_select(('デッドガン',), selected=0, stocks=['50'], remaining='3')
    assert _step(mem, unusable) == [policy.pad('b')]


def test_only_a_move_takes_any_card(mem):
    order = {'step': 'x', 'source': 'アルマムーン', 'target': 'ヘリオポリス'}
    assert deploy._move_takes_any_cards({**order, 'purpose': 'move'}, mem) is True
    assert deploy._move_takes_any_cards({**order, 'purpose': 'attack'}, mem) is False


def test_a_chart_move_with_no_planned_cards_still_takes_screen_cards(mem):
    """g1874 2026-12-27 ch8: タピオカ moved to おだわら with an empty chart kit.

    The card list was closed with B because the move had no planned cards, so
    the general later attacked ミント after おだわら fell with nothing carried.
    """
    mem['chart_adjust']['interim_order'].update(
        purpose='move', cards=[], general='タピオカ', source='ながはま',
        target='おだわら', note='チャート8-stage: タピオカでおだわらへ')
    rows = ('ダイチスイム', 'フットバース', 'ノリウツール', 'ハリケーン')
    stocks = ['1', '21', '10', '10']
    assert _step(mem, measured_card_select(rows, selected=0, stocks=stocks)) == [policy.pad('down')]
    actions = _step(mem, measured_card_select(rows, selected=1, stocks=stocks))
    assert [a for a in actions if a.get('type') != 'wait'] == [policy.pad('a')] * 3
    assert mem['picked'] == ['フットバース'] * 3
    assert _plan_region(mem)['card_override'][mem['_test_step']] == ['フットバース'] * 3
