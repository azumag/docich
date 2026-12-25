"""Owner 2026-12-25: each egg holder of the castle gets a card of his own."""
import pytest

from docich.hanjuku_speedrun import hanjuku_reference as reference
from docich.hanjuku_speedrun.hanjuku.judgment import battle
from docich.hanjuku_speedrun.hanjuku.state.regions import world
from docich.hanjuku_speedrun.hanjuku.strategy import castle_roster, rta_chart

CASTLE = 'ヘリオポリス'


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def memory(names, eggs, **stock):
    mem = {'chapter': 12, 'tick': 100, 'month': '14-1', '_records': [],
           'card_stock': {'ファバード': 97, 'クースカン': 19, 'フットバース': 75, 'グリンボー': 74,
                          'ブラッキー': 72, 'イッテツーン': 3, **stock}}
    castle_roster.store(mem, CASTLE, names, eggs, complete=True)
    world(mem)['launched_orders'] = {'A:1': {'step': 'A:1', 'general': 'バタール', 'source': 'アルマムーン',
                                             'target': CASTLE, 'purpose': 'attack', 'cards': [], 'after': None}}
    return mem


def fight(**over):
    return {'ally': 'バタール', 'enemy': 'ポセイドン', 'ally_hp': 99, 'enemy_hp': 80, 'side': 'attack',
            'step': 'A:1', **over}


def saved(mem, cur, card):
    row = battle._card_advantage_conservation(mem, cur, card)
    return bool(row) and row['rule'] == 'saved_for_egg_holders'


def test_an_eggless_opponent_does_not_get_the_cards_of_those_behind_him():
    mem = memory(['アルテミス', 'ソーピニヨン', 'ポセイドン'], ['アルテミス', 'ソーピニヨン'])
    cur = fight()
    dropper = rta_chart._drop_card(mem, 'バタール', 'ソーピニヨン', CASTLE)
    assert dropper and saved(mem, cur, dropper) and saved(mem, cur, 'ファバード')
    assert not saved(mem, cur, 'クースカン')            # the melee may still be helped
    assert sum(r['decision'] == 'battle_cards_saved_for_eggs' for r in mem['_records']) == 1


@pytest.mark.parametrize('over', [{'ally_hp': 60}, {'side': 'defense'}, {'enemy': 'アルテミス', 'enemy_hp': 49},
                                  {'step': None}])
def test_otherwise_the_cards_are_free(over):
    mem = memory(['アルテミス', 'ソーピニヨン', 'ポセイドン'], ['アルテミス', 'ソーピニヨン'])
    assert not saved(mem, fight(**over), 'ファバード')


def test_no_egg_holder_left_means_nothing_to_save_for():
    assert not saved(memory(['ポセイドン'], []), fight(), 'ファバード')


def test_the_dropping_card_is_the_one_good_for_most_eggs():
    foes = ['マリボー', 'レオンハルト', 'ソーピニヨン']
    mem = memory(foes, foes)
    covers = lambda g, c: rta_chart._eggs_dropped(mem, g, c, CASTLE)
    better = 0
    for general in reference.GENERAL_STATS:
        card = rta_chart._drop_card(mem, general, 'ソーピニヨン', CASTLE)
        if card is None:
            continue
        plain = rta_chart._drop_card(mem, general, 'ソーピニヨン')
        assert covers(general, card) >= covers(general, plain)
        better += covers(general, card) > covers(general, plain)
        kit = rta_chart._with_drop_card(mem, ['ファバード'], general, 'ソーピニヨン', CASTLE)
        assert kit[0] == card and sum(reference.ALL_CARD_IDS[c] for c in kit) < 48
        assert 'ファバード' in kit or not reference.card_carry_allowed('ファバード', general)
    assert better


def test_the_general_who_disarms_most_is_preferred():
    foes = ['マリボー', 'レオンハルト', 'ソーピニヨン']
    mem = memory(foes, foes)
    names = [n for n in ('ギー', 'アクアビット', 'バタール', 'シュガー', 'プラリネ', 'リディア', 'アポロン')]
    count = lambda n: rta_chart._eggs_dropped(
        mem, n, rta_chart._drop_card(mem, n, 'ソーピニヨン', CASTLE), CASTLE)
    everyone = rta_chart._egg_drop_senders(mem, names, 'ソーピニヨン')
    best = rta_chart._egg_drop_senders(mem, names, 'ソーピニヨン', CASTLE)
    assert best and {count(n) for n in best} == {max(count(n) for n in everyone)}
