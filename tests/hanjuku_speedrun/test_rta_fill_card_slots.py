"""Empty card slots of a castle attack are filled below ID sum 48 (owner 2026-12-25, v2268)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart

STOCK = {'グリンボー': 98, 'ブラッキー': 98, 'クースカン': 48, 'ミックミー': 75, 'ころぼぐんだん': 50}


def filled(cards, chapter=8, stock=STOCK, **extra):
    order = {'general': 'バトウラ', 'source': 'あるまむーん', 'target': 'ながはま',
             'purpose': 'attack', 'cards': list(cards), **extra}
    return rta_chart._filled({'chapter': chapter, 'card_stock': dict(stock)}, order)['cards']


@pytest.mark.parametrize('cards, expected', [
    (['ミックミー', 'ころぼぐんだん'], ['ミックミー', 'ころぼぐんだん', 'グリンボー']),
    (['クースカン'], ['クースカン', 'ミックミー', 'ミックミー']),
    ([], []),
    (['グリンボー', 'ブラッキー', 'クースカン'], ['グリンボー', 'ブラッキー', 'クースカン'])])
def test_empty_slots_take_what_the_id_sum_allows(cards, expected):
    assert filled(cards) == expected


def test_moves_early_chapters_and_an_empty_stock_stay_as_written():
    assert filled(['クースカン'], purpose='move') == ['クースカン']
    assert filled(['クースカン'], chapter=2) == ['クースカン']
    assert filled(['クースカン'], stock={'クースカン': 1}) == ['クースカン']
