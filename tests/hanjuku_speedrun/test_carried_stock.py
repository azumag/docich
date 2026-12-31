"""g2025 chapter 7, 2027-01-01 02:43: the first sortie looked for a card sold out since chapter 6."""
import pytest

from docich.hanjuku_speedrun.hanjuku.strategy import campaign, card_census, rta_chart
from .test_rta_chart import memory

# The ledger as chapter 6 closed, and the chapter 7 opening's charted kit.
STOCK = {'ころぼぐんだん': 18, 'クースカン': 18, 'グリンボー': 20, 'ゼンマイン': 2, 'ノリウツール': 13,
         'バグストーム': 7, 'ファバード': 0, 'フットバース': 19, 'ブラッキー': 20, 'ミックミー': 8}
KIT = ('ブラッキー', 'クースカン', 'ファバード')


@pytest.fixture(autouse=True)
def chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _next_chapter(chapter=7, **over):
    mem = memory(chapter=6, card_stock=dict(STOCK), **over)
    campaign.finish_chapter(mem)
    campaign._enter_chapter(mem, chapter, reason='test')
    return mem


def test_the_first_kit_of_a_chapter_leaves_out_what_was_sold_out():
    mem = _next_chapter()
    assert 'card_stock' not in mem
    kit = rta_chart._castle_kit(mem, KIT, 'ヴィーナス')
    assert 'ファバード' not in kit and len(kit) == 3
    assert all(STOCK[card] >= kit.count(card) for card in kit)


def test_without_a_carried_ledger_the_kit_stays_as_written():
    assert rta_chart._castle_kit(memory(chapter=7), KIT, 'ヴィーナス') == list(KIT)


def test_a_purchase_before_the_first_read_is_added_to_the_carried_ledger():
    mem = _next_chapter()
    mem['card_bought_unseen'] = {'ファバード': 20}
    assert rta_chart._castle_kit(mem, KIT, 'ヴィーナス') == list(KIT)


def test_the_ledger_read_in_the_new_chapter_wins():
    mem = _next_chapter()
    mem['card_stock'] = {'ファバード': 20, 'ブラッキー': 20, 'クースカン': 20}
    assert rta_chart._castle_kit(mem, KIT, 'ヴィーナス') == list(KIT)


@pytest.mark.parametrize('chapter', [1, 6])
def test_another_run_does_not_inherit_it(chapter):
    assert 'card_stock_carried' not in _next_chapter(chapter)


def test_a_loaded_save_of_the_next_chapter_does_not_inherit_it():
    mem = memory(chapter=6, card_stock=dict(STOCK))
    campaign._enter_chapter(mem, 7, evidence='save_slot', reason='test')
    assert 'card_stock_carried' not in mem


def test_a_game_over_or_a_new_runtime_forgets_it():
    mem = _next_chapter()
    card_census.forget_ledger(mem)
    assert 'card_stock_carried' not in mem
