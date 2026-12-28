"""What the chart buys, keeps for the boss, and carries against eggless castles."""
import sys
from collections import Counter
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))

from docich.hanjuku_speedrun.hanjuku.strategy import bargains, rta_chart
from docich.hanjuku_speedrun.hanjuku.strategy.kit import _deploy_cards, capped_ids

# g1841 2026-12-25 02:01, chapter 8.
STOCK = {'クースカン': 47, 'グリンボー': 98, 'ノリウツール': 48, 'フットバース': 82, 'ブラッキー': 98,
         'ミックミー': 72, 'リューキーシ': 10, 'ハリケーン': 0, 'ファバード': 0}
LISTED = {'ダイチスイム': 2, 'ダンスライン': 5, 'ハリケーン': 92, 'フットバース': 4, 'ブンシーン': 28}


def memory(**kw):
    return {'chapter': 8, 'captured': [], 'lost': [], 'month': '7-12', 'card_stock': dict(STOCK), **kw}


def plan(mem, gold, listed):
    shop = {'key': '7-12', 'items': [], 'bought': [], 'gold_start': gold, 'egg': 'done', 'recruit': 'done',
            'soldiers': 0, 'soldiers_done': True, 'chikujou': 'done'}
    header = {'year': 7, 'month': 12, 'gold': gold}
    bargains.plan_bargains(mem, shop, header)
    assert shop['items'], 'the merchant is opened'
    bargains.plan_bargains(mem, shop, header, listed=listed)
    return shop, header


def test_a_poor_month_buys_boss_cards_instead_of_one_copy():
    shop, header = plan(memory(), 440, LISTED)
    assert shop['items'] == [['ハリケーン', 4]]
    assert bargains.merchant_card_spendable(memory(), shop, header, 'ハリケーン', 92) >= 4 * 92


def test_an_unread_stock_does_not_shrink_the_boss_purchase():
    stock = {card: count for card, count in STOCK.items() if card != 'ハリケーン'}
    shop, _ = plan(memory(card_stock=stock), 440, LISTED)
    assert shop['items'] == [['ハリケーン', 4]]


@pytest.mark.parametrize('unseen, buys', [(0, 24), (4, 20), (12, 12)])
def test_copies_bought_but_not_listed_yet_count_toward_the_goal(unseen, buys):
    stock = {card: count for card, count in STOCK.items() if card != 'ハリケーン'}
    mem = memory(card_stock=stock, card_bought_unseen={'ハリケーン': unseen})
    shop, header = plan(mem, 9000, {'ハリケーン': 92})
    assert shop['items'] == [['ハリケーン', buys]]
    assert bargains.merchant_card_spendable(mem, shop, header, 'ハリケーン', 92) == buys * 92


@pytest.mark.parametrize('chapter', range(3, 13))
def test_every_chapter_opens_the_merchant_before_a_listing_is_read(chapter):
    # バルムンク, one of chapter 9's boss cards, is won and never sold.
    mem = memory(chapter=chapter, card_stock={})
    shop, header = plan(mem, 1000, {'クースカン': 12, 'フットバース': 4})
    assert shop['items'] and 'バルムンク' not in dict(shop['items'])
    assert bargains.merchant_card_spendable(mem, shop, header, 'クースカン', 12) > 0


def test_a_rich_month_stops_at_the_goals():
    mem = memory(chapter=10)
    shop, _ = plan(mem, 9000, {'クースカン': 24, 'ファバード': 96, 'フットバース': 4, 'ノリウツール': 18})
    bought = dict(shop['items'])
    assert 'クースカン' not in bought and 'ノリウツール' not in bought
    healing = bought.pop('ファバード') * 96                 # no stock limit, half of the rest
    assert sum(LISTED.get(card, 96) * n for card, n in bought.items()) < 2000
    assert 2000 < healing <= 4500 + 26 * 96


def test_boss_cards_stay_out_of_castle_sorties():
    mem = memory(card_stock={**STOCK, 'ハリケーン': 18})
    order = {'step': 's', 'target': 'ひめじ', 'general': 'ココット', 'purpose': 'attack', 'cards': []}
    from docich.hanjuku_speedrun.hanjuku.strategy.boss_cards import boss_card_reserved
    assert rta_chart.boss_need(mem)['ハリケーン'] == 18
    assert boss_card_reserved(mem, order, 'ハリケーン')
    mem['card_stock']['ハリケーン'] = 19
    assert not boss_card_reserved(mem, order, 'ハリケーン')
    assert rta_chart.boss_need(memory(chapter=7)) == {'ファバード': 4, 'マグネガキン': 8}


@pytest.mark.parametrize('castle, eggless', [('まつやま', True), ('ひめじ', False), ('ボス', False), ('nowhere', False)])
def test_the_id_limit_is_waived_only_without_an_egg_holder(castle, eggless):
    mem = memory()
    assert rta_chart.eggless_castle(mem, castle) is eggless
    cards = ['ファバード', 'ミックミー', 'ミックミー']
    order = {'step': 's', 'target': castle, 'general': 'ココット', 'purpose': 'attack', 'cards': cards}
    if eggless:
        assert not capped_ids(order, mem)
        assert Counter(_deploy_cards(order, mem)) == Counter(cards)
    elif castle == 'ひめじ':
        assert capped_ids(order, mem) and _deploy_cards(order, mem) != cards


def test_an_egg_holder_met_there_restores_the_limit():
    mem = memory(castle_defenders={'まつやま': {'chapter': 8, 'general': 'キャロット'}})
    assert not rta_chart.eggless_castle(mem, 'まつやま')
    assert not rta_chart.eggless_castle(memory(captured=['まつやま']), 'まつやま')


def test_the_strong_kit_goes_to_the_eggless_castle():
    kit = ('ブラッキー', 'クースカン', 'ファバード')
    mem = memory(card_stock={**STOCK, 'ファバード': 2})
    assert rta_chart._castle_kit(mem, kit, 'ココット', 'まつやま') == ['ファバード', 'ミックミー', 'ミックミー']
    assert rta_chart._castle_kit(memory(), kit, 'ココット', 'まつやま') == ['ミックミー'] * 3
    assert rta_chart._castle_kit(mem, kit, 'ココット', 'ひめじ') == list(kit)
