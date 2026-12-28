"""Mechanical-chart boss card purchases stay in the stock ledger."""

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku.strategy import boss_cards, rta_chart
from docich.hanjuku_speedrun.hanjuku.strategy.bargains import note_card_bought
from docich.hanjuku_speedrun.hanjuku.strategy.rta_charts import KIT_1


def mechanical(monkeypatch):
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    monkeypatch.setenv(rta_chart.ENV, '1')


def buy(mem, card, qty):
    # flows.shop._record_quote_purchase runs the ledger update first, then the
    # boss-card purchase note.  Keep the same order here so a known kind cannot
    # be counted in both ledgers.
    note_card_bought(mem, card, qty)
    boss_cards.note_card_purchase(mem, card, qty)


def test_a0004_chapter_one_boss_cards_reach_the_mechanical_boss_kit(monkeypatch):
    # Before the a0004 month visit the ledger knew only these four kinds.  The
    # shop confirmed クースカン x3 and ゼンマイン x2, but production had no active
    # static boss order, so the purchase note never reached card_bought_unseen.
    mechanical(monkeypatch)
    mem = {'chapter': 1, '_records': [],
           'card_stock': {'イッテツーン': 1, 'ダイチスイム': 2, 'フットバース': 1, 'ブラッキー': 2}}

    buy(mem, 'クースカン', 3)
    buy(mem, 'ゼンマイン', 2)

    assert mem['card_bought_unseen'] == {'クースカン': 3, 'ゼンマイン': 2}
    assert rta_chart._boss_kit(mem, ('ブラッキー', *KIT_1), 'ヴィーナス') == [
        'ブラッキー', 'クースカン', 'ゼンマイン']
    assert [r['decision'] for r in mem['_records']] == ['boss_card_bought', 'boss_card_bought']
    assert all(r['chart_step'] == 'rta-1-boss' for r in mem['_records'])


def test_a_known_boss_card_purchase_is_counted_only_in_card_stock(monkeypatch):
    mechanical(monkeypatch)
    mem = {'chapter': 1, '_records': [], 'card_stock': {'クースカン': 0}}

    buy(mem, 'クースカン', 1)

    assert mem['card_stock']['クースカン'] == 1
    assert not mem.get('card_bought_unseen')


def test_an_alternative_mechanical_boss_card_purchase_is_counted(monkeypatch):
    mechanical(monkeypatch)
    mem = {'chapter': 1, 'card_stock': {}, '_records': []}

    buy(mem, 'イッテツーン', 2)

    assert mem['card_bought_unseen'] == {'イッテツーン': 2}


def test_chapter_two_boss_alternatives_are_counted(monkeypatch):
    mechanical(monkeypatch)
    mem = {'chapter': 2, 'card_stock': {}, '_records': []}

    buy(mem, 'ダイチスイム', 2)
    buy(mem, 'ラピニアール', 1)

    assert mem['card_bought_unseen'] == {'ダイチスイム': 2, 'ラピニアール': 1}


def test_a_non_boss_card_purchase_is_not_marked_unseen(monkeypatch):
    mechanical(monkeypatch)
    mem = {'chapter': 1, 'card_stock': {}, '_records': []}

    buy(mem, 'ミックミー', 2)

    assert not mem.get('card_bought_unseen')
    assert not mem['_records']


def test_a0004_chapter_three_attack_card_reaches_the_fixed_castle_kit(monkeypatch):
    # At 1-10 the shop confirmed ミックミー x2 while the ledger knew only the
    # four partially read kinds. ヴィーナス's next fixed orders still omitted
    # ミックミー because it was neither known nor a boss-kit card.
    mechanical(monkeypatch)
    mem = {'chapter': 3, '_records': [],
           'card_stock': {'イッテツーン': 11, 'グリンボー': 10, 'ダイチスイム': 1, 'フットバース': 1}}

    buy(mem, 'ミックミー', 2)

    assert mem['card_bought_unseen'] == {'ミックミー': 2}
    assert rta_chart._castle_kit(mem, ('イッテツーン', 'グリンボー', 'ミックミー'), 'ヴィーナス') == [
        'イッテツーン', 'グリンボー', 'ミックミー']
    assert [r['decision'] for r in mem['_records']] == ['chart_card_bought']
    assert mem['_records'][0]['chart_step'] == 'rta-3-chart'


def test_an_unknown_uncharted_card_purchase_is_not_marked_unseen(monkeypatch):
    mechanical(monkeypatch)
    mem = {'chapter': 3, 'card_stock': {}, '_records': []}

    buy(mem, 'ブラッキー', 1)

    assert not mem.get('card_bought_unseen')
    assert not mem['_records']


def test_an_active_static_boss_order_keeps_its_lifecycle_guard(monkeypatch):
    # With the legacy static chart on, a launched 1-B1 must not be reopened by
    # the mechanical fallback just because both kits use クースカン.
    monkeypatch.setenv(chart.SPEEDRUN_CHART_ENV, '1')
    monkeypatch.setenv(rta_chart.ENV, '1')
    mem = {'chapter': 1, 'card_stock': {}, '_records': [],
           'plan': {'orders': {'1-B1': 'launched'}}}

    buy(mem, 'クースカン', 1)

    assert not mem.get('card_bought_unseen')
    assert not mem['_records']
