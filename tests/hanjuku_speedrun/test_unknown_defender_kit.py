"""A castle nobody has identified is not a castle without an egg (v2341)."""

import pytest

from docich.hanjuku_speedrun.hanjuku.strategy import boss_cards, kit, rta_chart

# g1874 2026-12-26 12:49:00, chapter 2: ヴィーナス left for ハドリバーグ with none of these.
STOCK = {'イッテツーン': 24, 'クースカン': 0, 'ゼンマイン': 2, 'ダイチスイム': 2, 'フットバース': 2}


@pytest.fixture(autouse=True)
def _chart_on(monkeypatch):
    monkeypatch.setenv(rta_chart.ENV, '1')
    monkeypatch.setattr(boss_cards, 'reserved_cards', lambda mem: {})     # as in that run


def _mem(**extra):
    return {'chapter': 2, 'card_stock': dict(STOCK), **extra}


def _order(**extra):
    return {'step': 'S1', 'general': 'ヴィーナス', 'source': 'フーリック', 'target': 'ハドリバーグ',
            'purpose': 'attack', 'cards': [], 'kit_policy': kit.NORMAL_SORTIE_KIT_POLICY, **extra}


def test_the_unknown_defender_is_met_with_egg_dropping_cards(monkeypatch):
    monkeypatch.setattr(rta_chart, 'fixed_kit', lambda mem, order: False)   # the chart stood down
    assert kit._deploy_cards(_order(), _mem()) == ['イッテツーン'] * 3


def test_a_card_already_picked_keeps_the_rest_of_the_kit():
    assert kit.select_normal_sortie_cards(_mem(), _order(), fixed=('イッテツーン',)) == ['イッテツーン'] * 3


@pytest.mark.parametrize('stock, kit_cards', [
    ({**STOCK, 'イッテツーン': 1}, ['イッテツーン', 'フットバース', 'フットバース']),
    ({'イッテツーン': 2, 'フットバース': 2, 'リューキーシ': 2}, ['イッテツーン', 'イッテツーン', 'フットバース']),
    # A second リューキーシ (ID 25) breaks the sum of 47: the lighter ones fill up.
    ({'リューキーシ': 2, 'ブラッキー': 1, 'ダイチスイム': 2}, ['リューキーシ', 'ブラッキー', 'ダイチスイム']),
])
def test_the_cheap_card_goes_first_and_the_choice_holds_while_picking(stock, kit_cards):
    left, picked = dict(stock), []
    for _ in range(4):
        chosen = kit.select_normal_sortie_cards(_mem(card_stock=left), _order(), fixed=tuple(picked))
        assert chosen == kit_cards and sum(kit.CARD_IDS[card] for card in chosen) < 48
        if len(picked) < 3:
            picked.append(chosen[len(picked)])
            left[picked[-1]] -= 1


@pytest.mark.parametrize('mem, order', [
    (_mem(), _order(purpose='move')),
    (_mem(captured=['ハドリバーグ']), _order()),
])
def test_a_walk_to_our_own_castle_takes_none(mem, order):
    assert kit.select_normal_sortie_cards(mem, order) == []


def test_the_bosss_copies_stay_at_home(monkeypatch):
    monkeypatch.setattr(boss_cards, 'reserved_cards', lambda mem: {'イッテツーン': 23})
    assert kit.select_normal_sortie_cards(_mem(), _order()) == ['イッテツーン', 'フットバース', 'フットバース']


def test_a_castle_known_to_hold_no_egg_takes_none(monkeypatch):
    monkeypatch.setattr(rta_chart, 'eggless_castle', lambda mem, target: True)
    assert kit.select_normal_sortie_cards(_mem(), _order()) == []


def test_any_other_card_to_carry_leaves_the_choice_as_it_was():
    mem = _mem(card_stock={**STOCK, 'ミックミー': 1})
    assert kit.select_normal_sortie_cards(mem, _order()) == ['ミックミー']
