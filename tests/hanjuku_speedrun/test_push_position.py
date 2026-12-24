"""Owner 2026-12-24: who is pushing whom decides a melee too (v2239)."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku_egg_reference import EggTriggers, THOUGHT_TRIGGERS
from docich.hanjuku_speedrun.hanjuku.flows import battle as flow
from docich.hanjuku_speedrun.hanjuku.judgment import battle
from docich.hanjuku_speedrun.hanjuku.os_layer import screen
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import Frame, read_png

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures' / 'hanjuku'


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
    assert screen._melee_fronts(_field(54, 202)) == (48, 200)
    assert screen._melee_fronts(_field(54, 202, stray=230)) == (48, 200)     # knocked out of the ranks
    assert screen._melee_fronts(_field(None, 202)) is None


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


def _risk(thought, fronts, hp, chapter=5):
    cur = {'ally': 'ヘスティア', 'enemy': 'エシャロット', 'enemy_hp': hp, 'melee_fronts': fronts}
    return battle._egg_push_risk({'chapter': chapter}, cur, THOUGHT_TRIGGERS[thought])


def test_the_start_is_free_and_his_line_is_not():
    assert _risk(1, (48, 200), 23)['risk'] is None
    assert _risk(1, (20, 100), 23)['risk'] == 'clash'
    # The line moves with the chapter: 36 in the first, 80 in the last.
    assert _risk(1, (48, 120), 23, chapter=1)['risk'] is None
    assert _risk(1, (48, 120), 23, chapter=12)['risk'] == 'clash'


def test_a_wall_type_minds_the_hp_left_after_the_wall():
    hit = 23 - 4 - _risk(2, (30, 120), 23)['hp_after_wall']
    assert _risk(2, (30, 120), hit + 4 + 10)['risk'] is None         # 9-11 left: neither low nor a multiple of 4
    assert _risk(2, (30, 120), hit + 4 + 13)['risk'] == 'wall'       # 12 is one off: ゼウス 34 -> 24, not 25
    assert _risk(2, (30, 120), hit + 4 + 12)['risk'] == 'wall'       # a multiple of 4
    assert _risk(2, (30, 120), hit + 4 + 7)['risk'] == 'wall'        # under chapter + 3
    assert _risk(2, (30, 120), hit + 4)['risk'] is None              # the wall kills him
    assert _risk(2, (48, 200), hit + 4 + 12)['contact_x'] > 90


def test_unknown_facts_leave_the_blind_rule_in_charge():
    assert _risk(1, None, 23) is None
    assert battle._egg_push_risk({'chapter': 5}, {'ally': 'ヘスティア', 'enemy': 'キャラウェイ', 'enemy_hp': 20,
                                                  'melee_fronts': (48, 200)}, EggTriggers(False)) is None


def test_the_hold_near_his_line_is_bounded():
    mem = {'chapter': 5, 'tick': 1}
    cur = {'ally': 'ヘスティア', 'enemy': 'エシャロット', 'side': 'attack', 'start_ally_hp': 25, 'start_enemy_hp': 46,
           'ally_hp': 25, 'enemy_hp': 23, 'melee_fronts': (20, 100)}
    looks = [bool(flow._melee_step(mem, cur)) for _ in range(flow.EGG_ZONE_HOLD_LIMIT + 1)]
    assert looks == [False] * flow.EGG_ZONE_HOLD_LIMIT + [True]
    cur.update(egg_zone_holds=0, melee_fronts=(48, 200))
    assert flow._melee_step(mem, cur)


@pytest.mark.parametrize('name, enemy_x, hp, risk', [
    ('095', 8, 25, None), ('097', 19, 19, 'wall'), ('098', 4, 12, 'clash')])
def test_a_general_without_soldiers_is_found_at_his_wall(name, enemy_x, hp, risk):
    # g1841 2026-12-24 20:28:54: the hero's own green was read as ヘスティア's army.
    fronts = screen._melee_fronts(read_png(FIXTURES / f'melee-lone-hestia-{name}.png'))
    assert fronts[0] == enemy_x
    cur = {'ally': 'しゅじんこう', 'enemy': 'ヘスティア', 'enemy_hp': hp, 'melee_fronts': fronts}
    assert battle._egg_push_risk({'chapter': 6}, cur, THOUGHT_TRIGGERS[1])['risk'] == risk
