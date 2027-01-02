"""A general worn by the fight before keeps the egg and the retreat (v2599).

g2059 2027-01-02 02:25:19, chapter 2: ゼウス (21 of 85) beat a defender and met the
next one (82) in the same castle. The quick melee ran to the end with his egg
unused, because the chart's "losing" test only looked at this fight's first HP.
"""
import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle, rta_battle
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Battle, Screen
from tests.hanjuku_speedrun.test_rta_battle import fight, memory
from tests.hanjuku_speedrun.test_rta_cards_back_to_back import state


@pytest.fixture(autouse=True)
def chart(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


@pytest.mark.parametrize('ally,hp,enemy,foe', [
    ('ゼウス', 21, 'ヴィーナス', 82), ('ヴィーナス', 7, 'デーメーテール', 49)])
def test_a_worn_weaker_general_leaves_the_quick_melee(ally, hp, enemy, foe):
    assert rta_battle.entry(memory(chapter=2), fight(ally, hp, enemy, foe)) is None


@pytest.mark.parametrize('ally,hp,enemy,foe', [
    ('ココット', 24, 'エピィ', 57),         # 24 is all of ココット's soldiers
    ('ヴィーナス', 26, 'セミヨン', 36),     # worn, and still the stronger side
    ('ヴィーナス', 62, 'ピオーネ', 46)])
def test_the_measured_fights_stay_quick(ally, hp, enemy, foe):
    assert rta_battle.entry(memory(chapter=2), fight(ally, hp, enemy, foe)) is not None


def test_the_hero_is_measured_against_the_heros_own_soldiers():
    assert rta_battle.entry(memory(chapter=2), fight('どうし', 90, 'シェーブル', 27)) is not None
    assert rta_battle.entry(memory(chapter=2), fight('どうし', 20, 'ヴィーナス', 82)) is None


def test_the_first_look_already_leaves_the_quick_melee():
    panel = Battle('ヴィーナス', 82, 'ゼウス', 21, enemy_egg=True, ally_egg=True)
    assert rta_battle.opening(memory(chapter=2), panel) is None


def test_the_answer_does_not_change_while_a_chart_card_plays():
    """ヴィーナス (26 against 36) opened as the stronger side: her card is proved as before."""
    cur = fight('ヴィーナス', 26, 'セミヨン', 36)
    row = rta_battle.entry(memory(chapter=2), cur)
    assert row and rta_battle.entry(memory(chapter=2), {**cur, 'ally_hp': 14}) is row


def test_the_queens_cards_are_still_played_by_a_worn_general():
    assert rta_battle.entry(memory(), fight('ヴィーナス', 20, 'クイーン', 70)) is not None


def test_the_boss_kit_is_still_played_by_a_worn_general(monkeypatch):
    monkeypatch.setattr(rta_battle, '_full_chain', lambda *_a: True)
    row = rta_battle.entry(memory(chapter=2), fight('ヴィーナス', 30, 'にせヒーロー', 90))
    assert row and row['boss_kit']


def test_the_second_defender_is_met_with_the_command_box_not_the_mash(monkeypatch):
    mem = state(monkeypatch, [], ['イッテツーン'],
                ally='ゼウス', enemy='ヴィーナス', hp=21, foe=82, chapter=2, card_flow=None, cards_selected=[])
    panel = Battle('ヴィーナス', 82, 'ゼウス', 21, enemy_egg=True, ally_egg=True)
    actions = battle.battle_step(Screen([], None, '', kind='battle', battle=panel), mem)
    assert [a['buttons'] for a in actions if a.get('buttons')] == [['b']]
    seen = [r['decision'] for r in mem['_records']]
    assert 'battle_rta_rush' not in seen and 'battle_command_open_requested' in seen
