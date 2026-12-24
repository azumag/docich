"""Owner 2026-12-24: no egg when the melee is already won (v2237)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.judgment import battle


@pytest.fixture(autouse=True)
def _chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _fight(**now):
    return {'ally': 'ジェラート', 'enemy': 'コリアンダー', 'side': 'defense', 'start_ally_hp': 49, 'start_enemy_hp': 38,
            'ally_hp': 24, 'enemy_hp': 12, 'last_ally_hp_drop': 5, 'max_ally_hp_drop': 10, **now}


def test_the_won_melee_keeps_the_egg():
    # g1841 18:39: 49-38 had become 24-12 when he summoned.
    assert not battle._survival_needed(_fight())
    assert battle._hold_melee_egg({}, _fight(), {'たまごをつかう'})


@pytest.mark.parametrize('now', [
    {'enemy': 'アンディーブ', 'start_enemy_hp': 36, 'enemy_hp': 36, 'ally_hp': 23,
     'last_ally_hp_drop': 13, 'max_ally_hp_drop': 13},      # 18:44: he was losing
    {'ally_hp': 12, 'enemy_hp': 5},                         # one more hit may end him
    {'last_ally_hp_drop': 16, 'max_ally_hp_drop': 16},      # a hit that large may repeat
    {'ally_hp': 24, 'enemy_hp': 22},
    {'enemy_summon_observed': True},
])
def test_any_other_fight_is_judged_as_before(now):
    assert not battle._winning_trade(_fight(**now))


def _level(**now):
    return {'ally': 'ココット', 'enemy': 'ミルフィーユ', 'side': 'defense', 'start_ally_hp': 24, 'start_enemy_hp': 39,
            'ally_hp': 24, 'enemy_hp': 39, **now}


def test_a_level_defence_against_an_eggless_general_starts_with_melee():
    # g1841 18:41: summoned two seconds in, before one exchange (v2238).
    assert not battle._survival_needed(_level())
    assert battle._hold_melee_egg({}, _level(), {'たまごをつかう'})


@pytest.mark.parametrize('now', [
    {'ally_hp': 16},                                # 30% lost
    {'ally_hp': 12},
    {'enemy': 'ポワソン', 'start_enemy_hp': 80, 'enemy_hp': 80},      # 0.27 of his strength
    {'enemy': 'ピオーネ', 'start_enemy_hp': 46, 'enemy_hp': 46},      # holds an egg
    {'last_ally_hp_drop': 12, 'max_ally_hp_drop': 12},
])
def test_the_egg_stays_available_otherwise(now):
    assert not battle._even_eggless_melee(_level(**now))
