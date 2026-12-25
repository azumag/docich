"""The egg-dropping card no longer pushes the strongest card out of the kit (owner 2026-12-25, v2292)."""
import pytest

from docich.hanjuku_speedrun import hanjuku_reference as reference
from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart

STOCK = {'イッテツーン': 14, 'クースカン': 19, 'グリンボー': 89, 'ファバード': 93, 'フットバース': 76,
         'ブラッキー': 78, 'マグネガキン': 10, 'ミックミー': 42, 'リューキーシ': 6}
KIT = ['ブラッキー', 'クースカン', 'ファバード']


def kit(monkeypatch, general, defender, **stock):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    return rta_chart._with_drop_card({'chapter': 11, 'card_stock': {**STOCK, **stock}}, KIT, general, defender)


@pytest.mark.parametrize('general', ['ポセイドン', 'レモン', 'ヘパイストス', 'シナモン', 'ピオーネ', 'アポロン'])
@pytest.mark.parametrize('defender', ['ココット', 'サムソー', 'ハバティー', 'クミン', 'ショコラ'])
def test_the_dropper_leads_and_the_strong_card_stays(monkeypatch, general, defender):
    cards = kit(monkeypatch, general, defender)
    assert 'ファバード' in cards and len(cards) == 3
    assert sum(reference.ALL_CARD_IDS[card] for card in cards) < reference.ENEMY_EGG_CARD_ID_SUM
    total = reference.egg_drop_prediction(defender, general)['max_hp_sum']
    assert cards == KIT or reference.can_drop_egg(cards[0], total)


def test_the_copies_kept_for_the_boss_are_not_taken(monkeypatch):
    cards = kit(monkeypatch, 'レモン', 'ココット', ファバード=0)
    assert cards[0] == 'グリンボー' and cards[1:] == ['ミックミー', 'ミックミー']
