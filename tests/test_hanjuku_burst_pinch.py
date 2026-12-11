"""バースト被ダメ早期ピンチ検知・開放B確認待ち・戦闘250msの回帰テスト。"""
import importlib.util
import sys
import time
from pathlib import Path

import pytest

from docich import hanjuku_policy as p
from docich.hanjuku.os_layer.commands import pad
from docich.hanjuku_screen import Screen

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('burst_pinch_entry', ROOT / 'brains' / 'hanjuku' / 'bot.py')
entry = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = entry
spec.loader.exec_module(entry)


def duel(hp=30, enemy_hp=28, start=42, enemy_start=40, drop=None):
    # ヘパイストス vs ゼウス 互角〜やや有利の形: 静的閾値 (12以下, 開始比40%,
    # 敵比70%, 戦闘力ビハインド) のどれにも届かない基線を作れる組合せ。
    cur = {'ally': 'ヘパイストス', 'enemy': 'ゼウス', 'ally_hp': hp, 'enemy_hp': enemy_hp,
           'start_ally_hp': start, 'start_enemy_hp': enemy_start,
           'side': 'attack', 'planned_cards': [], 'card_soldiers_current': True,
           'ally_soldiers': 4, 'enemy_soldiers': 2,
           'cards_used': [], 'card_evidence_version': 1}
    if drop is not None:
        cur['last_ally_hp_drop'] = drop
        cur['max_ally_hp_drop'] = drop
    return cur


def test_burst_drop_triggers_survival_before_static_thresholds():
    # 互角の立ち上がりから1観測で15削られた。HP30は危機閾値12より上で、
    # 開始比40%・敵比70%のどの静的ルールにもまだ届かない。
    base = duel()
    assert base['ally_hp'] > 12
    assert p._survival_needed(dict(base)) is False
    burst = duel(drop=15)
    assert p._survival_needed(burst) is True
    assert burst['survival_needed_observed'] is True


def test_burst_does_not_fire_when_enemy_is_one_hit_from_defeat():
    cur = duel(hp=18, enemy_hp=1, drop=12)
    cur['enemy_soldiers'] = 0
    assert p._one_hit_lethal(cur) is True
    assert p._survival_needed(cur) is False


def test_burst_does_not_fire_at_enemy_hp1_resource_hold():
    cur = duel(hp=18, enemy_hp=1, drop=12)
    cur['enemy_soldiers'] = 3          # soldiers stand: hp1 hold, not one-hit lethal
    assert p._hp1_resource_hold(cur) is True
    assert p._survival_needed(cur) is False


def test_small_drops_and_comfortable_hp_do_not_fire():
    assert p._survival_needed(duel(drop=5)) is False       # too small
    # hp 30 > drop*2=12: the pace is not yet lethal
    assert p._survival_needed(duel(drop=6)) is False


def test_event_duel_never_fires_on_burst():
    cur = duel(drop=12)
    cur['event_duel'] = True
    assert p._survival_needed(cur) is False


def _wait_mem():
    return {'_records': [], 'chapter': 1}


def test_command_open_wait_holds_when_hp_drops_during_the_opening_slide():
    cur = {'ally': 'カシュー', 'enemy': 'チコリ', 'ally_hp': 14, 'enemy_hp': 25,
           'command_open_pending': {'owner': 'survival', 'waits': 0, 'issued_at': time.monotonic(),
                                    'ally_hp': 20, 'enemy_hp': 25}}
    mem = _wait_mem()
    assert p._command_open_wait(mem, cur) == [{'type': 'wait', 'ms': 50}]
    assert cur['command_open_pending']


def test_command_open_wait_holds_while_hp_is_unchanged():
    cur = {'ally': 'カシュー', 'enemy': 'チコリ', 'ally_hp': 20, 'enemy_hp': 25,
           'command_open_pending': {'owner': 'survival', 'waits': 0, 'ally_hp': 20, 'enemy_hp': 25}}
    mem = _wait_mem()
    assert p._command_open_wait(mem, cur) == [{'type': 'wait', 'ms': 50}]
    assert cur['command_open_pending']['waits'] == 1


def test_command_open_wait_keeps_waiting_under_burst_danger():
    cur = {'ally': 'カシュー', 'enemy': 'チコリ', 'ally_hp': 14, 'enemy_hp': 25,
           'last_ally_hp_drop': 12,
           'command_open_pending': {'owner': 'survival', 'waits': 1, 'issued_at': time.monotonic(),
                                    'ally_hp': 14, 'enemy_hp': 25}}
    mem = _wait_mem()
    assert p._command_open_wait(mem, cur) == [{'type': 'wait', 'ms': 50}]
    assert cur['command_open_pending']


def test_command_open_wait_on_a_full_battle_panel_never_toggles_the_opening_menu():
    """docich#6648: the full battle panel can remain visible while the
    command box slides in. An early second B toggles that box shut again."""
    cur = {'ally': 'カシュー', 'enemy': 'チコリ', 'ally_hp': 20, 'enemy_hp': 25,
           'command_open_pending': {'owner': 'survival', 'waits': 0, 'issued_at': time.monotonic(),
                                    'ally_hp': 20, 'enemy_hp': 25}}
    mem = _wait_mem()
    for _ in range(p.COMMAND_OPEN_WAITS):
        assert p._command_open_wait(mem, cur, 'battle') == [{'type': 'wait', 'ms': 50}]
    assert cur['command_open_pending']


def test_command_open_wait_retries_after_the_measured_draw_latency_then_expires():
    # docich#6690: the first menu-open B can be dropped while the battle is
    # classified unknown. Expiry is no longer immediate surrender: the same
    # open attempt gets bounded, spaced transport retries before melee resumes.
    cur = {'ally': 'カシュー', 'enemy': 'チコリ', 'ally_hp': 20, 'enemy_hp': 25,
           'command_open_pending': {'owner': 'survival', 'waits': 0,
                                    'issued_at': time.monotonic() - p.COMMAND_OPEN_CONFIRM_SECONDS,
                                    'ally_hp': 20, 'enemy_hp': 25}}
    mem = _wait_mem()
    for retry in range(1, p.COMMAND_OPEN_RETRIES + 1):
        assert p._command_open_wait(mem, cur, 'battle') == p.COMMAND_OPEN_RETRY
        pending = cur['command_open_pending']
        assert pending['open_retries'] == retry
        assert pending['waits'] == 0
        pending['issued_at'] = time.monotonic() - p.COMMAND_OPEN_CONFIRM_SECONDS
    assert p._command_open_wait(mem, cur, 'battle') is None
    assert 'command_open_pending' not in cur
    retries = [r for r in mem['_records'] if r['decision'] == 'battle_command_open_retry']
    assert len(retries) == p.COMMAND_OPEN_RETRIES
    assert retries[0]['observed_metric']['owner'] == 'survival'
    assert retries[0]['observed_metric']['screen_kind'] == 'battle'


def test_unknown_transition_resends_a_dropped_survival_open():
    cur = {'ally': 'カシュー', 'enemy': 'チコリ', 'ally_hp': 20, 'enemy_hp': 25}
    mem = _wait_mem()
    mem['battle'] = cur
    assert p._human_menu_open(cur, 'survival', mem) == [pad('b')]
    cur['command_open_pending']['issued_at'] -= p.COMMAND_OPEN_CONFIRM_SECONDS
    assert p.command_open_pending_step(Screen([], None, '', kind='unknown'), mem) == [pad('b')]
    assert cur['command_open_pending']['open_retries'] == 1


def test_command_open_wait_keeps_the_full_budget_while_the_menu_may_be_opening():
    """docich#6034: unknown/text frames can be the command box sliding in;
    a second B there would close it, so the full wait budget is retained."""
    cur = {'ally': 'カシュー', 'enemy': 'チコリ', 'ally_hp': 20, 'enemy_hp': 25,
           'command_open_pending': {'owner': 'survival', 'waits': 0, 'ally_hp': 20, 'enemy_hp': 25}}
    mem = _wait_mem()
    for _ in range(p.COMMAND_OPEN_WAITS):
        assert p._command_open_wait(mem, cur, 'unknown') == [{'type': 'wait', 'ms': 50}]
    assert p._command_open_wait(mem, cur, 'unknown') == p.COMMAND_OPEN_RETRY
    assert cur['command_open_pending']['open_retries'] == 1


def test_human_menu_open_records_issue_hp():
    cur = {'ally': 'カシュー', 'enemy': 'チコリ', 'ally_hp': 20, 'enemy_hp': 25}
    mem = _wait_mem()
    actions = p._human_menu_open(cur, 'survival', mem)
    assert actions == [pad('b')]
    assert cur['command_open_pending']['ally_hp'] == 20
    assert cur['command_open_pending']['enemy_hp'] == 25
    assert type(cur['command_open_pending']['issued_at']) is float


def melee_state(**changes):
    state = {'screen_kind': 'battle',
             'policy': {'battle': {'ally_hp': 90, 'enemy_hp': 90}}}
    state['policy']['battle'].update(changes)
    return state


def test_battle_observation_interval_is_250():
    assert entry.observation_interval_ms(melee_state()) == 250
    # 開幕の2連続パネル確認待ち
    opening = {'screen_kind': 'battle', 'policy': {'battle_seen': True}}
    assert entry.observation_interval_ms(opening) == 250
    # command_open_pending のbattle_menu遷移待ち
    pending = melee_state()
    pending['screen_kind'] = 'battle_menu'
    pending['policy']['battle']['command_open_pending'] = {'owner': 'survival', 'waits': 0}
    assert entry.observation_interval_ms(pending) == 250
    # 非戦闘は従来どおり
    assert entry.observation_interval_ms({'policy': {}}, []) == 1500
