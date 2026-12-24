"""Owner 2026-12-24: who is pushing whom decides a melee too (v2239)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.judgment import battle
from docich.hanjuku_speedrun.hanjuku.os_layer import screen
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import Frame


@pytest.fixture(autouse=True)
def _chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _field(enemy_x, ally_x, stray=None):
    rgb = bytearray(bytes((90, 90, 90)) * 256 * 224)

    def body(x, tone, rows=16):
        for y in range(100, 100 + rows):
            rgb[(y * 256 + x) * 3:(y * 256 + x + 8) * 3] = bytes(tone) * 8
    if enemy_x is not None:
        body(enemy_x, screen.SOLDIER_TEAM_COLORS[1][2])
    if ally_x is not None:
        body(ally_x, screen.SOLDIER_TEAM_COLORS[0][0])
    if stray is not None:
        body(stray, screen.SOLDIER_TEAM_COLORS[1][0], rows=1)
    return Frame(256, 224, bytes(rgb))


def test_the_front_is_read_from_the_floor():
    assert abs(screen._melee_front(_field(55, 202)) - 132) <= 2
    assert screen._melee_front(_field(10, 104)) < 70
    assert abs(screen._melee_front(_field(55, 202, stray=230)) - 132) <= 2     # knocked out of the ranks
    assert screen._melee_front(_field(None, 202)) is None


def _fight(**now):
    return {'ally': 'ジェラート', 'enemy': 'キャラウェイ', 'side': 'defense', 'start_ally_hp': 49, 'start_enemy_hp': 40,
            'ally_hp': 24, 'enemy_hp': 36, 'last_ally_hp_drop': 5, 'max_ally_hp_drop': 10, **now}


def test_pushing_him_to_his_wall_keeps_the_egg():
    assert battle._winning_trade(_fight(melee_front=80))
    assert not battle._winning_trade(_fight(melee_front=131))
    assert not battle._winning_trade(_fight(melee_front=None))


def test_standing_at_our_own_wall_is_not_winning():
    ahead = _fight(enemy_hp=12)
    assert battle._winning_trade({**ahead, 'melee_front': 131})
    assert not battle._winning_trade({**ahead, 'melee_front': 170})


@pytest.mark.parametrize('chapter,front,free', [(5, 131, True), (5, 100, False), (5, None, False), (12, 131, False)])
def test_mash_while_the_enemy_is_far_from_his_egg_line(chapter, front, free):
    assert battle._clash_egg_out_of_reach({'chapter': chapter}, {'melee_front': front}) is free
