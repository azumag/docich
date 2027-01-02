"""A fight whose panel does not read is still fought (g2059 2027-01-02 13:18:59-13:19:20, v2598)."""
from dataclasses import replace
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku import orchestrator
from docich.hanjuku_speedrun.hanjuku.flows import battle
from docich.hanjuku_speedrun.hanjuku.os_layer import screen as screen_reader
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Battle, Screen, parse
from docich.hanjuku_speedrun.hanjuku_font import UNKNOWN

MELEE = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku/g2059-bugstorm-general-melee.png'
UNREAD = Battle(UNKNOWN, None, UNKNOWN, None)


@pytest.fixture(autouse=True)
def chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _fight(**extra):
    """ヘパイストス has just closed his command box to win by melee."""
    return {'chapter': 7, 'tick': 100, 'battle': {
        'enemy': 'ドリアン', 'ally': 'ヘパイストス', 'start_enemy_hp': 51, 'start_ally_hp': 49,
        'enemy_hp': 51, 'ally_hp': 49, 'side': 'attack', 'castle': 'ベンゴディ', 'step': None,
        'cards_used': ['ミックミー', 'グリンボー'], 'card_evidence_version': 1,
        'survival': {'opens': 1, 'pending_opens': 0, 'menu_ticks': 2, 'conserving_melee': True}, **extra}}


def _watch(mem, frames, panel=UNREAD):
    sent = []
    for _ in range(frames):
        mem['tick'] += 1
        sent.append(bool(battle.battle_frame(Screen([], None, '', kind='battle', battle=panel), mem)))
    return sent


def test_an_unread_melee_is_pushed_after_three_silent_frames():
    mem = _fight()
    assert _watch(mem, 6) == [False] * 3 + [True] * 3
    row = next(r for r in mem['_records'] if r['decision'] == 'battle_melee')
    assert row['melee_control_mode'] == 'silent_power_mash' and row['observed_metric']['silent_frames'] == 4


def test_the_whole_policy_sends_the_burst(monkeypatch):
    frame = read_png(MELEE).resized()
    real = parse(frame)
    assert real.kind == 'battle'
    monkeypatch.setattr(screen_reader, 'parse', lambda *_a, **_k: replace(real, battle=UNREAD))
    state, sent = {'policy': _fight()}, []
    for _ in range(5):
        actions, state = orchestrator.decide(frame, state)
        sent.append([a for a in actions if a.get('buttons') == ['a']])
    assert sent[:3] == [[], [], []] and len(sent[3]) == len(sent[4]) == battle.POWER_TAPS


def test_a_fight_whose_opening_never_read_is_pushed_too():
    assert _watch({'chapter': 7, 'tick': 100}, 5) == [False] * 3 + [True] * 2


def test_a_panel_that_reads_as_another_fight_is_not_sat_through():
    mem = _fight()
    assert _watch(mem, 5, Battle('ドリア', None, 'ヘパイストス', 49))[-1]


def test_an_enemy_who_keeps_his_egg_until_he_is_pushed_gets_longer():
    mem = _fight(enemy='オレガノ')
    assert _watch(mem, 10) == [False] * 8 + [True] * 2


@pytest.mark.parametrize('extra', [
    {'egg_battle': True}, {'enemy': None, 'enemy_hp': None}, {'enemy_hp': 0},
    {'card_flow': {'card': 'ブラッキー', 'stage': 'list', 'list_open_battle_waits': -99}}])
def test_a_summon_a_finished_fight_or_an_opening_list_is_left_to_its_owner(extra):
    assert not any(_watch(_fight(**extra), 8))


def test_a_frame_that_was_decided_starts_the_count_again():
    mem = _fight()
    _watch(mem, 3)
    mem['tick'] += 5                    # another screen came between
    assert _watch(mem, 4) == [False] * 3 + [True]
