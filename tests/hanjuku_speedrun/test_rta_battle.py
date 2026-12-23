"""Speedrun fights: the chart's cards and melee, and no egg of our own."""
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle_menus, rta_battle, starter
from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart
from docich.hanjuku_speedrun.hanjuku.strategy.rta_charts import FIGHTS


def memory():
    return {'chapter': 1, '_records': []}


def fight(ally, ally_hp, enemy, enemy_hp, **extra):
    return {'ally': ally, 'enemy': enemy, 'start_ally_hp': ally_hp, 'ally_hp': ally_hp,
            'start_enemy_hp': enemy_hp, 'enemy_hp': enemy_hp, **extra}


@pytest.fixture
def carry(monkeypatch):
    def give(*cards):
        monkeypatch.setattr(rta_battle, '_confirmed_carried_kit', lambda mem, cur: list(cards))
    give()
    return give


def presses(actions, button='a'):
    return sum(a.get('count', 1) for a in actions
               if a.get('buttons') == [button] and a.get('type') in (None, 'pad', 'tap_seq'))


@pytest.mark.parametrize('row', [row for rows in FIGHTS.values() for row in rows])
def test_every_fight_has_an_input_without_any_card(row, carry):
    assert row['style'] in ('idle', 'mash')
    # An empty chain once raised here and ココット stood still in all six trials.
    assert rta_battle.step(memory(), fight('ゼウス', 85, row['enemy'], 40), row)


def test_mash_is_batched_into_bounded_tap_sequences():
    actions = rta_battle._taps(50)
    assert [a['count'] for a in actions] == [10, 10, 10, 10, 10]
    assert all(a['type'] == 'tap_seq' and a['buttons'] == ['a'] for a in actions)
    assert all(a['hold_ms'] == 50 and a['gap_ms'] == rta_battle.WAIT_MS for a in actions)
    assert [a['count'] for a in rta_battle._taps(6)] == [6]


def test_the_queen_falls_to_three_cards_in_order(carry):
    carry('クースカン', 'ゼンマイン', 'ブラッキー')
    mem, cur, played = memory(), fight('ヴィーナス', 82, 'クイーン', 70), []
    for _ in range(3):
        assert rta_battle.step(mem, cur, rta_battle.entry(mem, cur))[0]['buttons'] == ['b']
        played.append(cur.pop('card_flow')['card'])
        cur.setdefault('cards_selected', []).append(played[-1])
    assert played == ['ブラッキー', 'クースカン', 'ゼンマイン']
    assert presses(rta_battle.step(mem, cur, rta_battle.entry(mem, cur)))


def test_without_a_light_card_one_clash_opens_the_queens_fight(carry):
    carry('クースカン', 'ゼンマイン')
    mem, cur = memory(), fight('ヴィーナス', 82, 'クイーン', 70)
    row = rta_battle.entry(mem, cur)
    assert presses(rta_battle.step(mem, cur, row)) == rta_battle.OPENING_TAPS
    cur['clashed'] = True
    rta_battle.step(mem, cur, row)
    assert cur['card_flow']['card'] == 'クースカン'


def test_the_stronger_side_waits_and_the_weaker_side_is_left_to_the_usual_flow():
    mem = memory()
    strong = rta_battle.entry(mem, fight('ゼウス', 85, 'カシュー', 40))
    assert strong['style'] == 'idle'
    assert not presses(rta_battle.step(mem, fight('ゼウス', 85, 'カシュー', 40), strong))
    assert rta_battle.entry(mem, fight('ココット', 4, 'カシュー', 40)) is None
    # docich#7773: the production mash is ~30% slower and ココット lost with it,
    # so ラズベリー is melee-only for the stronger side now (owner 2026-12-24).
    # ココット is far weaker and stays with the usual flow instead of a futile mash.
    assert rta_battle.entry(mem, fight('ゼウス', 85, 'ラズベリー', 45))['style'] == 'idle'
    assert rta_battle.entry(mem, fight('ココット', 24, 'ラズベリー', 45)) is None


@pytest.mark.parametrize('extra', [{'egg_battle': True}, {'event_duel': True}])
def test_an_egg_battle_or_a_duel_is_not_the_charts(extra):
    assert rta_battle.entry(memory(), fight('ゼウス', 85, 'カシュー', 40, **extra)) is None


def test_the_switch_returns_every_fight(monkeypatch):
    assert presses(rta_battle.finish({})) == rta_battle.END_TAPS
    monkeypatch.setenv(rta_chart.ENV, '0')
    assert rta_battle.entry(memory(), fight('ゼウス', 85, 'カシュー', 40)) is None
    assert rta_battle.finish({}) == []


def test_an_open_menu_is_closed_instead_of_choosing_our_egg():
    # A chart fight (here the stronger side against ラズベリー) never opens an
    # egg of its own: the menu is closed instead.
    mem = {**memory(), 'battle': fight('ゼウス', 85, 'ラズベリー', 45)}
    actions = battle_menus.battle_menu_step(SimpleNamespace(kind='battle_menu'), mem)
    assert [a['buttons'] for a in actions] == [['b']]


def test_two_generals_leave_when_nobody_else_is_listed():
    episode = {'scan_done': True, 'scanned': ['ゼウス', 'ヴィーナス']}
    assert starter._everyone_selected(episode, ['ヴィーナス', 'ゼウス'])
    assert not starter._everyone_selected(episode, ['ゼウス'])
    assert not starter._everyone_selected({**episode, 'scan_done': False}, ['ヴィーナス', 'ゼウス'])
    assert not starter._everyone_selected(episode, [])


def test_a_bare_defender_is_not_rushed_into_an_unmeasured_mash(carry):
    # docich#7841: ココット defended アルマムーン against シェーブル with no
    # cards. The ch2 wildcard mash was measured with グリンボー/イッテツーン
    # spent first; rushing without them lost the defence at HP 0:1.
    carry()
    mem = {**memory(), 'chapter': 2}
    assert rta_battle.entry(mem, fight('ココット', 24, 'シェーブル', 27)) is None


def test_a_carried_chain_card_keeps_the_chart(carry):
    carry('グリンボー')
    mem = {**memory(), 'chapter': 2}
    assert rta_battle.entry(mem, fight('ココット', 24, 'シェーブル', 27)) is not None


def test_a_spent_chain_card_keeps_the_chart_after_it_is_consumed(carry):
    # Consumed cards leave the carried list; the spent damage is the measurement.
    carry()
    mem = {**memory(), 'chapter': 2}
    cur = fight('ココット', 24, 'シェーブル', 27, cards_selected=['グリンボー'])
    assert rta_battle.entry(mem, cur) is not None
    cur = fight('ココット', 24, 'シェーブル', 27, rta_tries={'グリンボー': 1})
    assert rta_battle.entry(mem, cur) is not None


def test_a_cardless_attack_never_starts_the_measured_chain(carry):
    # The stronger side still falls back when the chain cannot fire at all:
    # the measurement weakened the enemy first, so pure mash is unmeasured.
    carry()
    mem = {**memory(), 'chapter': 2}
    assert rta_battle.entry(mem, fight('ゼウス', 85, 'デーメーテール', 60)) is None
    carry('イッテツーン')
    assert rta_battle.entry(mem, fight('ゼウス', 85, 'デーメーテール', 60)) is not None


def test_the_opening_probe_keeps_the_chart_before_the_record_opens(carry):
    # The synthetic opening panel carries no sortie step, so the kit ledger
    # cannot resolve there; the unmeasured-chain check must not fire on it.
    carry()
    mem = {**memory(), 'chapter': 2}
    panel = SimpleNamespace(enemy='シェーブル', ally='ココット', ally_hp=24, enemy_hp=27)
    assert rta_battle.opening(mem, panel) is not None
