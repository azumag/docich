"""A won defense needs no look at the whole island (owner 2026-12-28).

g1906 2026-12-28 01:29:44: アバロン was attacked, ココット won at 01:30:51, and the
view asked for by the attack opened at 01:31:25, four seconds after a sortie.
"""
import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle as B
from docich.hanjuku_speedrun.hanjuku.flows import map as M
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Screen


def attacked(castle='アバロン', mem=None):
    mem = mem if mem is not None else {'chapter': 3, 'tick': 100, 'world_map_tick': 100,
                                       'captured': ['アバロン', 'グリン'], '_records': []}
    B.message_step(Screen([], None, f'{castle}じょうがてきにせめこまれました!', kind='text'), mem)
    return mem


def fought(mem, castle='アバロン', *, ally_hp=24, enemy_hp=0, **kwargs):
    mem['battle'] = {'ally': 'ココット', 'enemy': 'ノブナーガ', 'castle': castle, 'side': 'defense',
                     'step': None, 'started': 100, 'start_ally_hp': 24, 'start_enemy_hp': 33,
                     'ally_hp': ally_hp, 'enemy_hp': enemy_hp, 'ally_hp_positive_seen': True}
    B.battle_end(mem, 'map', panel_changed=True, **kwargs)
    return mem


def test_a_won_defense_takes_its_survey_back():
    mem = attacked()
    assert M._world_map_wanted(mem) is True
    fought(mem)
    assert not mem.get('world_map_due') and M._world_map_wanted(mem) is False


def test_an_unfought_attack_is_still_read_at_once():
    assert M._world_map_wanted(attacked()) is True


@pytest.mark.parametrize('ally_hp,enemy_hp', [(0, 20), (24, 20), (24, None)])
def test_any_other_end_keeps_the_survey(ally_hp, enemy_hp):
    assert fought(attacked(), ally_hp=ally_hp, enemy_hp=enemy_hp)['world_map_due']


def test_the_next_attacker_keeps_the_survey():
    assert fought(attacked(), defense_continues=True)['world_map_due']


def test_a_second_castle_keeps_the_survey_open():
    mem = attacked()
    attacked('グリン', mem)
    assert fought(mem)['world_map_due'] is True


def test_another_reason_outlives_the_won_defense():
    mem = {'chapter': 3, 'tick': 100, 'world_map_tick': 100, 'world_map_due': True,
           'captured': ['アバロン'], '_records': []}
    assert fought(attacked(mem=mem))['world_map_due'] is True


def test_a_castle_not_on_our_books_is_still_read():
    mem = attacked()
    mem['captured'] = ['グリン']
    assert fought(mem)['world_map_due']
