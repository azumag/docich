"""Owner 2026-12-25: ローズマリー needed no card against リースリング."""
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle as flow
from docich.hanjuku_speedrun.hanjuku.judgment import battle


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def fight(**over):
    return {'ally': 'ローズマリー', 'enemy': 'リースリング', 'ally_hp': 49, 'enemy_hp': 37,
            'side': 'attack', **over}


@pytest.mark.parametrize('card', ['イッテツーン', 'クースカン', 'ファバード'])
def test_cards_stay_in_hand(card):
    cur = fight()
    assert battle._card_advantage_conservation({}, cur, card)['rule'] == 'crushing_eggless_melee'
    assert battle._even_eggless_melee(cur)


@pytest.mark.parametrize('over', [
    {'enemy': 'ハバティー', 'enemy_hp': 54},        # holds an egg
    {'ally_hp': 30},                                # he is the healthier one now
    {'enemy_transform_observed': True},
    {'enemy_panel_egg_seen': True},
])
def test_other_fights_keep_their_cards(over):
    assert battle._card_advantage_conservation({}, fight(**over), 'イッテツーン') is None


def test_the_box_is_not_opened_early_for_an_enemy_without_an_egg(monkeypatch):
    monkeypatch.setattr(flow, '_resolve_opening_kit', lambda mem, probe: (['イッテツーン'], 'x'))
    panel = SimpleNamespace(ally='ローズマリー', enemy='リースリング', ally_hp=49, enemy_hp=37)
    assert not flow._opening_card_waits({}, panel, 49)
    panel.enemy = 'ハバティー'
    assert flow._opening_card_waits({}, panel, 49)


def test_a_clear_lead_over_an_eggless_defender_needs_no_card():
    """g1841 19:45: バタール 99x13 spent two cards on ペコリーノ 88x9."""
    cur = fight(ally='バタール', enemy='ペコリーノ', ally_hp=99, enemy_hp=88)
    assert battle._card_advantage_conservation({}, cur, 'フットバース')
    assert battle._card_advantage_conservation({}, {**cur, 'ally_hp': 70}, 'フットバース') is None


def venus(hp, enemy_hp=34, **over):
    """g2025 11:12:49: one soldier left against seven."""
    return fight(ally='ヴィーナス', enemy='パプリカ', ally_hp=hp, enemy_hp=enemy_hp,
                 start_ally_hp=82, start_enemy_hp=34, **over)


@pytest.mark.parametrize(('hp', 'enemy_hp', 'held'), [
    (82, 34, True),
    (64, 34, True),         # the first exchanges: still the cheaper way
    (56, 34, False),        # 32% gone and he is untouched
    (36, 34, False),
    (56, 20, True),         # he lost the larger part
])
def test_a_one_sided_loss_opens_the_cards(hp, enemy_hp, held):
    assert battle._crushing_melee(venus(hp, enemy_hp)) is held
    conserved = battle._card_advantage_conservation({}, venus(hp, enemy_hp), 'クースカン')
    assert (conserved is not None) is held


def test_a_fight_without_its_opening_hp_is_read_as_before():
    assert battle._crushing_melee({**venus(36), 'start_ally_hp': None})
