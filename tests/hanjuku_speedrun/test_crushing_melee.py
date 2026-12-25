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
    {'ally_hp': 30},                                # no longer three times as strong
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
