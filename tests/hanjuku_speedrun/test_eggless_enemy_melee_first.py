"""Owner 2026-12-25: an enemy without an egg is fought by hand first (v2306)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle as flow
from docich.hanjuku_speedrun.hanjuku.judgment import battle
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Battle


@pytest.fixture(autouse=True)
def _chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _fight(**now):
    return {'ally': 'チキータ', 'enemy': 'キール', 'side': 'attack', 'start_ally_hp': 37,
            'start_enemy_hp': 65, 'ally_hp': 37, 'enemy_hp': 65, **now}


@pytest.mark.parametrize('now', [{}, {'ally_hp': 31, 'enemy_hp': 57}, {'side': 'defense'}])
def test_the_egg_waits_while_the_melee_is_open(now):
    mem = {'egg_uses': {'チキータ': 1}}
    assert not battle._survival_needed(_fight(**now))
    assert not battle._egg_before_retreat(mem, _fight(**now))
    assert battle._hold_melee_egg(mem, _fight(**now), {'たまごをつかう'})


@pytest.mark.parametrize('now', [
    {'ally_hp': 24}, {'ally_hp': 26, 'enemy_hp': 99, 'start_enemy_hp': 99, 'enemy': 'エッジ'},
    {'ally_hp': 27, 'last_ally_hp_drop': 14, 'max_ally_hp_drop': 14}, {'melee_front': 160}])
def test_the_egg_follows_a_losing_melee(now):
    assert battle._survival_needed(_fight(**now))
    assert not battle._hold_melee_egg({}, _fight(**now), {'たまごをつかう'})


@pytest.mark.parametrize('now', [{'own_egg_zero_observed': True}, {'ally': 'マサラ'}])
def test_nobody_without_an_egg_of_his_own_gets_the_longer_trial(now):
    assert not battle._even_eggless_melee(_fight(**now))


def test_the_box_is_not_opened_ahead_of_that_melee():
    assert not flow._opening_b_preempt_wanted({'chapter': 12}, Battle('キール', 65, 'チキータ', 37))
    assert flow._opening_b_preempt_wanted({'chapter': 12}, Battle('キール', 65, 'チキータ', 20))
