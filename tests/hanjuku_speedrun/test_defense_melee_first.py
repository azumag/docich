"""Owner 2026-12-24: a defence is fought before our egg is spent (v2245)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle as flow
from docich.hanjuku_speedrun.hanjuku.judgment import battle
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Battle


@pytest.fixture(autouse=True)
def _chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _fight(**now):
    return {'ally': 'レモン', 'enemy': 'エシャロット', 'side': 'defense', 'start_ally_hp': 27,
            'start_enemy_hp': 46, 'ally_hp': 27, 'enemy_hp': 46, **now}


@pytest.mark.parametrize('now', [
    {}, {'enemy': 'キャンディー', 'start_enemy_hp': 26, 'enemy_hp': 26}, {'ally_hp': 20, 'enemy_hp': 30}])
def test_the_defence_starts_with_melee(now):
    assert not battle._survival_needed(_fight(**now))
    assert battle._hold_melee_egg({}, _fight(**now), {'たまごをつかう'})


@pytest.mark.parametrize('now', [
    {'side': 'attack'}, {'side': None}, {'ally_hp': 16}, {'ally_hp': 12},
    {'last_ally_hp_drop': 11, 'max_ally_hp_drop': 11, 'ally_hp': 20},
    {'enemy': 'カシス', 'start_enemy_hp': 73, 'enemy_hp': 73},
    {'enemy_summon_observed': True}, {'melee_front': 160}])
def test_our_egg_is_judged_as_before_otherwise(now):
    assert not battle._defense_clash_only_melee(_fight(**now))
    assert battle._survival_needed(_fight(**now)) or now.get('side', '') != 'defense' and 'side' in now


def test_the_box_is_not_opened_ahead_of_that_melee():
    panel = Battle('エシャロット', 46, 'レモン', 27)
    mem = {'chapter': 5, 'plan': {'attack': {'side': 'defense', 'castle': 'バスカビル'}}}
    assert flow._battle_context(mem, 'レモン').get('side') == 'defense'
    assert not flow._opening_b_preempt_wanted(mem, panel)
    assert flow._opening_b_preempt_wanted({'chapter': 5}, panel)
