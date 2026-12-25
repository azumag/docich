"""A fight already at HP 0 ends on the first map frame (2026-12-25 23:56:22)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle


def _mem(**over):
    cur = {'ally': 'ラクレット', 'enemy': 'ヘーゼル', 'ally_hp': 70, 'enemy_hp': 0,
           'ally_hp_positive_seen': True, 'side': 'attack', 'castle': None}
    cur.update(over)
    return {'chapter': 12, 'tick': 100, 'battle': cur}


@pytest.fixture(autouse=True)
def chart(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


@pytest.mark.parametrize('kind', ['map', 'map_target'])
def test_won_road_fight_closes_on_one_map_frame(kind):
    mem = _mem()
    battle.battle_end(mem, kind)
    assert 'battle' not in mem


@pytest.mark.parametrize('kind,over', [
    ('map', {'enemy_hp': 40}),                       # still being fought
    ('map', {'castle': 'タタール'}),                 # closing marks it captured
    ('map', {'ally_hp': 0, 'enemy_hp': 40, 'ally_hp_unread': True,
             'ally_hp_positive_seen': False}),       # the 0 was never verified
    ('main_menu', {}),
])
def test_other_records_still_need_two_frames(kind, over):
    mem = _mem(**over)
    battle.battle_end(mem, kind)
    assert mem['battle']['away'] == 1


def test_without_the_chart_two_frames_are_needed(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    mem = _mem()
    battle.battle_end(mem, 'map')
    assert 'battle' in mem
