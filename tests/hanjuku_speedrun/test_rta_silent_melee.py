"""A fight whose panel does not read is still fought (g2059 2027-01-02 13:18:59-13:19:20, v2598)."""
import time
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
    seen = {'battle_opening_panel': {'enemy': 'オレガノ', 'tick': 100}}
    assert _watch({'chapter': 7, 'tick': 100, **seen}, 10) == [False] * 8 + [True] * 2


def test_the_command_box_asked_for_before_the_record_is_not_pressed():
    mem = {'chapter': 7, 'tick': 100, 'opening_menu_b_sent': {'issued_at': time.monotonic()}}
    assert not any(_watch(mem, 6))
    mem['opening_menu_b_sent']['issued_at'] -= battle.COMMAND_OPEN_CONFIRM_SECONDS
    assert _watch(mem, 1) == [True]                 # it never came


def test_a_panel_that_reads_as_another_fight_is_not_sat_through(monkeypatch):
    other = Battle('キッシュ', 26, 'ヴィーナス', 82)
    mem = _fight()
    for name in ('_entered_battle_successor', '_defender_successor', '_attack_defender_successor',
                 '_unlocated_successor', '_finished_record_replaced'):
        monkeypatch.setattr(battle, name, lambda *_a: False)
    assert _watch(mem, 5, other) == [False] * 3 + [True] * 2


def test_a_card_whose_effect_was_never_read_is_settled_before_the_burst():
    mem = _fight(card_flow={'card': 'ブラッキー', 'stage': 'announce'})
    assert _watch(mem, 5) == [False] * 4 + [True]
    assert not mem['battle'].get('card_flow')


def test_an_enemy_who_keeps_his_egg_until_he_is_pushed_gets_longer():
    mem = _fight(enemy='オレガノ')
    assert _watch(mem, 10) == [False] * 8 + [True] * 2


@pytest.mark.parametrize('extra', [
    {'egg_battle': True}, {'enemy': None, 'enemy_hp': None}, {'enemy_hp': 0},
    {'command_open_pending': {'owner': 'survival', 'waits': 0, 'unreadable_waits': -99}}, {'summon_active': True},
    {'card_flow': {'card': 'ブラッキー', 'stage': 'list', 'list_open_battle_waits': -99}}])
def test_a_summon_a_finished_fight_or_an_opening_list_is_left_to_its_owner(extra):
    assert not any(_watch(_fight(**extra), 8))


def test_a_frame_that_was_decided_starts_the_count_again():
    mem = _fight()
    _watch(mem, 3)
    mem['tick'] += 5                    # another screen came between
    assert _watch(mem, 3) == [False] * 3
    _watch(mem, 1, Battle('ドリアン', 51, 'ヘパイストス', 49))       # read and judged
    assert _watch(mem, 3) == [False] * 3


def test_a_menu_that_was_asked_for_gets_longer():
    mem = _fight(survival={'opens': 1, 'pending_opens': 1, 'menu_ticks': 0})
    assert _watch(mem, 10) == [False] * 8 + [True] * 2
