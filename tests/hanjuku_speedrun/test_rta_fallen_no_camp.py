"""Nobody looks for the camp of a general who fell on the road (g1874 2026-12-26 15:34, v2358)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle, prompts
from docich.hanjuku_speedrun.hanjuku.flows import map as map_flow
from docich.hanjuku_speedrun.hanjuku_screen import Screen


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _after_the_road_battle(ally_hp, **cur):
    mem = {'chapter': 3, 'tick': 9784, '_records': [],
           'world': {'sorties': {'B2': {'general': 'リースリング', 'source': 'アルマムーン',
                                        'target': 'ボス', 'purpose': 'attack',
                                        'status': 'en_route', 'tick': 9612}}},
           'battle': {'enemy': 'ヘパイストス', 'ally': 'リースリング', 'ally_hp': ally_hp,
                      'enemy_hp': 49, 'castle': None, 'side': None, 'step': 'B2',
                      'cards_used': [], **cur}}
    battle.battle_end(mem, 'map')
    battle.battle_end(mem, 'map')
    prompts._settle_road_defeats(mem)
    assert mem['world']['sorties']['B2']['status'] == 'overdue'
    mem['tick'] = 9612 + map_flow.BOSS_DOOR_AFTER
    return mem


def test_a_fallen_general_is_not_looked_up():
    mem = _after_the_road_battle(0)
    assert map_flow.general_jump_candidate(mem) is None
    assert map_flow.boss_door_candidate(mem) is None


def test_a_general_who_retreated_still_is():
    mem = _after_the_road_battle(12, hero_retreat={'selected': True})
    assert map_flow.boss_door_candidate(dict(mem)) == ('B2', 'リースリング')
    assert map_flow.general_jump_candidate(mem) == ('B2', 'リースリング')


@pytest.mark.parametrize('jump, opens', [(None, True), ({'phase': 'select', 'step': 'x'}, False)])
def test_a_sortie_on_its_way_to_its_castle_is_not_cut_in_on(jump, opens):
    mem = _after_the_road_battle(12, hero_retreat={'selected': True})
    if jump:
        mem['castle_jump'] = jump
    actions = map_flow.general_jump_step(Screen([], None, '', kind='map'), mem, None)
    assert bool(actions) is opens and ('general_jump' in mem) is opens
