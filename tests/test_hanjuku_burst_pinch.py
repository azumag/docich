"""バースト被ダメ早期ピンチ検知・開放B確認待ち・戦闘250msの回帰テスト。"""
import importlib.util
import sys
import time
from pathlib import Path

import pytest

from docich import hanjuku_policy as p
from docich.hanjuku.os_layer.commands import pad
from docich.hanjuku_screen import Battle, Screen
from test_hanjuku_survival import menu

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


def test_battle_worst_drop_rearms_burst_danger_without_a_safe_margin():
    # docich#6857/g1639 ジェラート: 49 -> 35 -> 26 vs an enemy whose general
    # combat was stronger (10 vs 6). The latest 9-hit alone did not satisfy
    # hp <= drop*2, but the battle-worst 14-hit still meant two same-size hits
    # were lethal. The defender died on the next exchange and the continuous
    # castle battle opened the next defender at 8 HP, where the egg menu was
    # too late. The measured worst hit may arm the same danger latch once HP
    # enters its two-hit band; a clearly safe melee margin is the exception.
    cur = {'ally': 'ジェラート', 'enemy': 'ラクレット', 'ally_hp': 26, 'enemy_hp': 3,
           'start_ally_hp': 49, 'start_enemy_hp': 36, 'side': 'attack',
           'planned_cards': ['ころぼぐんだん'], 'cards_used': ['ゼンマイン'],
           'cards_selected': ['ころぼぐんだん'],
           'cards_unclassified': ['ころぼぐんだん'],
           'card_consumption_complete': False, 'card_evidence_version': 1,
           'ally_soldiers': 0, 'enemy_soldiers': 1, 'card_soldiers_current': True,
           'last_ally_hp_drop': 9, 'max_ally_hp_drop': 14}
    assert p._melee_balance(cur)['ally_melee_score'] == 156
    assert p._melee_balance(cur)['enemy_melee_score'] == 130
    assert p._survival_needed(cur) is True
    assert cur['ally_burst_danger_observed'] is True

    mem = {'chapter': 11, 'tick': 1, 'battle': cur,
           'egg_uses': {'ジェラート': 4},
           'attack': {'general': 'ジェラート', 'side': 'attack',
                      'castle': 'アエンタール', 'step': None}}
    screen = Screen([], None, '', kind='battle', battle=Battle('ラクレット', 3, 'ジェラート', 26))
    assert p.battle_step(screen, mem) == [p.pad('b')]
    assert cur['survival']['egg_priority'] is True
    assert any(r['decision'] == 'battle_egg_before_retreat' for r in mem['_records'])
    assert p.battle_menu_step(menu(selected=0), mem) == [p.pad('a')]
    assert cur['survival']['egg_attempted'] is True
    assert cur['survival']['egg_attempt_hp'] == 26


def test_battle_worst_drop_does_not_fire_through_a_clear_melee_margin():
    # The persistent worst-hit latch is not a resource-waste license: when the
    # combat-weighted current melee is more than twice as strong, melee remains
    # the safer finish and the old hit does not reopen survival by itself.
    cur = {'ally': 'ジェラート', 'enemy': 'ヘラ', 'ally_hp': 40, 'enemy_hp': 10,
           'start_ally_hp': 49, 'start_enemy_hp': 36, 'side': 'attack',
           'planned_cards': [], 'cards_used': [], 'card_evidence_version': 1,
           'ally_soldiers': 0, 'enemy_soldiers': 0, 'card_soldiers_current': True,
           'last_ally_hp_drop': 2, 'max_ally_hp_drop': 20}
    balance = p._melee_balance(cur)
    assert balance['ally_melee_score'] > 2 * balance['enemy_melee_score']
    assert p._survival_needed(cur) is False
    assert cur.get('ally_burst_danger_observed') is not True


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


def _egg_priority_open(hp, opened_hp, drop, elapsed=1.0):
    cur = {'ally': 'デュオニソス', 'enemy': 'マスカット', 'ally_hp': hp, 'enemy_hp': 27,
           'last_ally_hp_drop': drop,
           'survival': {'opens': 1, 'pending_opens': 1, 'menu_ticks': 0,
                        'cards_checked': 0, 'cards_attempted': [],
                        'egg_attempted': False, 'egg_priority': True},
           'command_open_pending': {'owner': 'survival', 'waits': 1,
                                    'issued_at': time.monotonic() - elapsed,
                                    'ally_hp': opened_hp, 'enemy_hp': 27}}
    mem = _wait_mem()
    mem['egg_uses'] = {'デュオニソス': 4}
    return mem, cur


def test_command_open_wait_uses_critical_melee_when_a_single_hit_collapses_hp():
    """docich#6773: lethal burst damage must not leave the battle inputless.

    The full latency guard still applies to the B transport, but an egg-first
    survival open cannot simply wait while one hit removes a fifth of the HP
    pool.  The judgment layer licenses melee without re-pressing B.
    """
    mem, cur = _egg_priority_open(35, 44, 9, elapsed=2.5)
    assert p._command_open_wait(mem, cur, 'battle') == p.COMMAND_OPEN_CRITICAL_MELEE
    pending = cur['command_open_pending']
    assert pending['critical_hp_drop'] == 9
    assert 'open_retries' not in pending
    row = [r for r in mem['_records']
           if r['decision'] == 'battle_command_open_critical_melee'][-1]
    metric = row['observed_metric']
    assert metric['hp_since_open'] == 9
    assert metric['critical_hp_drop'] == 9


def test_command_open_critical_melee_latches_across_unchanged_frames():
    mem, cur = _egg_priority_open(35, 44, 9, elapsed=1.0)
    assert p._command_open_wait(mem, cur, 'battle') == p.COMMAND_OPEN_CRITICAL_MELEE
    cur['last_ally_hp_drop'] = 0
    assert p._command_open_wait(mem, cur, 'battle') == p.COMMAND_OPEN_CRITICAL_MELEE
    assert sum(r['decision'] == 'battle_command_open_critical_melee'
               for r in mem['_records']) == 1


def test_command_open_critical_melee_requires_the_egg_priority_menu():
    mem, cur = _egg_priority_open(35, 44, 9, elapsed=2.5)
    cur['survival']['egg_priority'] = False
    assert p._command_open_wait(mem, cur, 'battle') == [{'type': 'wait', 'ms': 50}]
    assert 'critical_hp_drop' not in cur['command_open_pending']


def test_command_open_critical_melee_at_the_immediate_loss_floor():
    mem, cur = _egg_priority_open(4, 10, 2, elapsed=1.0)
    assert p._command_open_wait(mem, cur, 'battle') == p.COMMAND_OPEN_CRITICAL_MELEE
    row = [r for r in mem['_records']
           if r['decision'] == 'battle_command_open_critical_melee'][-1]
    assert row['observed_metric']['critical_hp_floor'] is True


def test_command_open_critical_melee_on_cumulative_chip_damage():
    # Loss-corpus survey (2026-12-14): egg-priority survival opens waited
    # inputless through repeated sub-8 hits that emptied the pool inside one
    # draw window.  Cumulative >=8 since the open press latches like the
    # retreat owner; a single 4-damage step still waits (see the small-step
    # latency test below).
    mem, cur = _egg_priority_open(40, 44, 4, elapsed=1.0)
    assert p._command_open_wait(mem, cur, 'battle') == [{'type': 'wait', 'ms': 50}]
    assert 'critical_cumulative_drop' not in cur['command_open_pending']
    cur['ally_hp'] = 36
    cur['last_ally_hp_drop'] = 4
    assert p._command_open_wait(mem, cur, 'battle') == p.COMMAND_OPEN_CRITICAL_MELEE
    assert cur['command_open_pending']['critical_cumulative_drop'] is True
    row = [r for r in mem['_records']
           if r['decision'] == 'battle_command_open_critical_melee'][-1]
    assert row['observed_metric']['critical_cumulative_drop'] is True
    assert row['observed_metric']['hp_since_open'] == 8


def test_command_open_wait_keeps_full_latency_for_small_step_hp_loss():
    mem, cur = _egg_priority_open(40, 44, 4, elapsed=2.5)
    assert p._unreadable_battle_frame(Screen([], None, '', kind='battle'), mem, cur) == []
    assert 'open_retries' not in cur['command_open_pending']


def test_command_open_critical_melee_is_limited_to_readable_battle_panels():
    mem, cur = _egg_priority_open(35, 44, 9, elapsed=1.0)
    assert p._command_open_wait(mem, cur, 'battle') == p.COMMAND_OPEN_CRITICAL_MELEE
    assert cur['command_open_pending']['critical_hp_drop'] == 9
    assert p._command_open_wait(mem, cur, 'unknown') == [{'type': 'wait', 'ms': 50}]


def test_command_open_critical_burst_retries_once_after_the_p90_open_latency():
    # docich#6794: at lethal HP the full max-latency budget outlives the
    # battle.  After the measured p90 open latency, one early transport retry
    # is safer than surrendering the only route to the egg row; later retries
    # return to the full anti-toggle window.
    mem, cur = _egg_priority_open(8, 17, 9, elapsed=p.COMMAND_OPEN_CRITICAL_RETRY_SECONDS + 0.1)
    assert p._unreadable_battle_frame(Screen([], None, '', kind='battle'), mem, cur) == [pad('b')]
    pending = cur['command_open_pending']
    assert pending['open_retries'] == 1
    assert pending['critical_open_retry_used'] is True
    retry = [r for r in mem['_records'] if r['decision'] == 'battle_command_open_retry'][-1]
    assert retry['observed_metric']['evidence'] == 'critical_open_unconfirmed'

    pending['issued_at'] = time.monotonic() - p.COMMAND_OPEN_CRITICAL_RETRY_SECONDS
    assert p._command_open_wait(mem, cur, 'battle') == p.COMMAND_OPEN_CRITICAL_MELEE
    assert pending['open_retries'] == 1
    pending['issued_at'] = time.monotonic() - p.COMMAND_OPEN_CONFIRM_SECONDS
    assert p._command_open_wait(mem, cur, 'battle') == p.COMMAND_OPEN_RETRY
    assert pending['open_retries'] == 2
    retry = [r for r in mem['_records'] if r['decision'] == 'battle_command_open_retry'][-1]
    assert retry['observed_metric']['evidence'] == 'confirm_wait_expired'


def _post_egg_resummon_open(attempts=1, elapsed=None):
    if elapsed is None:
        elapsed = p.COMMAND_OPEN_CRITICAL_RETRY_SECONDS + 0.1
    cur = {'ally': 'ガスパチョ', 'enemy': 'カシス', 'ally_hp': 12, 'enemy_hp': 47,
           'last_ally_hp_drop': 3, 'ally_egg_lost': True,
           'survival': {'opens': 2, 'pending_opens': 1, 'menu_ticks': 0,
                        'cards_checked': 0, 'cards_attempted': [],
                        'egg_attempted': True, 'egg_attempts': attempts,
                        'egg_summon_confirmed': True, 'egg_priority': True},
           'command_open_pending': {'owner': 'survival', 'waits': 1,
                                    'issued_at': time.monotonic() - elapsed,
                                    'ally_hp': 12, 'enemy_hp': 47}}
    mem = _wait_mem()
    mem['egg_uses'] = {'ガスパチョ': 1}
    mem['battle'] = cur
    return mem, cur


def test_command_open_critical_retry_applies_to_a_bounded_post_egg_resummon():
    """docich#7186: the survival reopen after the first egg monster ended is
    still the only route to the remaining egg, so it needs the same early
    transport retry as the first egg attempt."""
    mem, cur = _post_egg_resummon_open()
    assert p._dying_with_egg(mem, cur) is True
    assert p._egg_attempt_spent(cur['survival'], cur['ally_hp']) is False
    assert p._command_open_wait(mem, cur, 'battle') == p.COMMAND_OPEN_RETRY
    pending = cur['command_open_pending']
    assert pending['open_retries'] == 1
    assert pending['critical_open_retry_used'] is True
    retry = [r for r in mem['_records'] if r['decision'] == 'battle_command_open_retry'][-1]
    assert retry['observed_metric']['evidence'] == 'critical_open_unconfirmed'


def test_command_open_critical_retry_stops_at_the_post_egg_attempt_hard_cap():
    mem, cur = _post_egg_resummon_open(attempts=p.EGG_ATTEMPT_HARD_LIMIT)
    assert p._egg_attempt_spent(cur['survival'], cur['ally_hp']) is True
    assert p._command_open_wait(mem, cur, 'battle') == [{'type': 'wait', 'ms': 50}]
    assert 'open_retries' not in cur['command_open_pending']


def _retreat_open(hp, opened_hp, drop, elapsed=1.0):
    cur = {'ally': 'リディア', 'enemy': 'カシス', 'ally_hp': hp, 'enemy_hp': 73,
           'last_ally_hp_drop': drop,
           'command_open_pending': {'owner': 'retreat', 'waits': 1,
                                    'issued_at': time.monotonic() - elapsed,
                                    'ally_hp': opened_hp, 'enemy_hp': 73}}
    return _wait_mem(), cur


def test_retreat_open_uses_critical_melee_on_a_single_lethal_hit():
    """docich#6882: a hero-retreat open has no egg-priority gate, so lethal
    damage during the draw window used to leave the general inputless for up
    to three 5.5s windows; she died with the egg unspent."""
    mem, cur = _retreat_open(35, 44, 9, elapsed=2.5)
    assert p._command_open_wait(mem, cur, 'battle') == p.COMMAND_OPEN_CRITICAL_MELEE
    pending = cur['command_open_pending']
    assert pending['critical_hp_drop'] == 9
    assert 'open_retries' not in pending
    row = [r for r in mem['_records']
           if r['decision'] == 'battle_command_open_critical_melee'][-1]
    assert row['observed_metric']['hp_since_open'] == 9
    assert row['observed_metric']['critical_hp_drop'] == 9


def test_retreat_open_uses_critical_melee_on_cumulative_chip_damage():
    mem, cur = _retreat_open(40, 44, 4, elapsed=1.0)
    assert p._command_open_wait(mem, cur, 'battle') == [{'type': 'wait', 'ms': 50}]
    assert 'critical_cumulative_drop' not in cur['command_open_pending']
    cur['ally_hp'] = 36
    cur['last_ally_hp_drop'] = 4
    assert p._command_open_wait(mem, cur, 'battle') == p.COMMAND_OPEN_CRITICAL_MELEE
    assert cur['command_open_pending']['critical_cumulative_drop'] is True
    row = [r for r in mem['_records']
           if r['decision'] == 'battle_command_open_critical_melee'][-1]
    assert row['observed_metric']['critical_cumulative_drop'] is True
    assert row['observed_metric']['hp_since_open'] == 8


def test_retreat_open_uses_critical_melee_at_the_immediate_loss_floor():
    mem, cur = _retreat_open(4, 10, 2, elapsed=1.0)
    assert p._command_open_wait(mem, cur, 'battle') == p.COMMAND_OPEN_CRITICAL_MELEE
    row = [r for r in mem['_records']
           if r['decision'] == 'battle_command_open_critical_melee'][-1]
    assert row['observed_metric']['critical_hp_floor'] is True


def test_retreat_open_keeps_waiting_for_small_damage():
    mem, cur = _retreat_open(41, 44, 3, elapsed=2.5)
    assert p._command_open_wait(mem, cur, 'battle') == [{'type': 'wait', 'ms': 50}]
    assert 'critical_hp_drop' not in cur['command_open_pending']
    assert 'critical_cumulative_drop' not in cur['command_open_pending']


def test_retreat_open_critical_melee_is_limited_to_readable_battle_panels():
    mem, cur = _retreat_open(35, 44, 9, elapsed=1.0)
    assert p._command_open_wait(mem, cur, 'battle') == p.COMMAND_OPEN_CRITICAL_MELEE
    assert cur['command_open_pending']['critical_hp_drop'] == 9
    assert p._command_open_wait(mem, cur, 'unknown') == [{'type': 'wait', 'ms': 50}]


def test_retreat_open_critical_burst_retries_once_after_the_p90_open_latency():
    mem, cur = _retreat_open(8, 17, 9, elapsed=p.COMMAND_OPEN_CRITICAL_RETRY_SECONDS + 0.1)
    assert p._command_open_wait(mem, cur, 'battle') == p.COMMAND_OPEN_RETRY
    pending = cur['command_open_pending']
    assert pending['open_retries'] == 1
    assert pending['critical_open_retry_used'] is True
    retry = [r for r in mem['_records'] if r['decision'] == 'battle_command_open_retry'][-1]
    assert retry['observed_metric']['evidence'] == 'critical_open_unconfirmed'


def test_unreadable_panel_retries_the_open_for_a_dying_egg_holder():
    """docich#6803: a dying egg holder can enter the battle already lethal.

    No post-open HP drop is needed to prove the danger: the opening panel
    itself (9 vs 56) is the lethal reading.  The unreadable slide that follows
    must not wait for the full anti-toggle budget while the only route to the
    egg row expires.
    """
    cur = {'ally': 'デュオニソス', 'enemy': 'マスカット', 'ally_hp': 9, 'enemy_hp': 56,
           'survival': {'opens': 1, 'pending_opens': 1, 'menu_ticks': 0,
                        'cards_checked': 0, 'cards_attempted': [], 'egg_attempted': False},
           'command_open_pending': {'owner': 'survival', 'waits': 2,
                                    'issued_at': time.monotonic() - p.COMMAND_OPEN_CRITICAL_RETRY_SECONDS - 0.1,
                                    'ally_hp': 9, 'enemy_hp': 56}}
    mem = _wait_mem()
    mem['egg_uses'] = {'デュオニソス': 1}
    mem['battle'] = cur
    assert p._dying_with_egg(mem, cur) is True
    assert p._unreadable_battle_frame(Screen([], None, '', kind='battle'), mem, cur) == [pad('b')]
    pending = cur['command_open_pending']
    assert pending['open_retries'] == 1
    assert pending['critical_open_retry_used'] is True
    retry = [r for r in mem['_records'] if r['decision'] == 'battle_command_open_retry'][-1]
    assert retry['observed_metric']['evidence'] == 'critical_open_unconfirmed'


def test_unreadable_panel_keeps_the_full_budget_without_a_dying_egg():
    cur = {'ally': 'カシュー', 'enemy': 'チコリ', 'ally_hp': 20, 'enemy_hp': 25,
           'survival': {'opens': 1, 'pending_opens': 1, 'menu_ticks': 0,
                        'cards_checked': 0, 'cards_attempted': [], 'egg_attempted': False},
           'command_open_pending': {'owner': 'survival', 'waits': 2,
                                    'issued_at': time.monotonic() - p.COMMAND_OPEN_CRITICAL_RETRY_SECONDS - 0.1,
                                    'ally_hp': 20, 'enemy_hp': 25}}
    mem = _wait_mem()
    mem['battle'] = cur
    assert p._unreadable_battle_frame(Screen([], None, '', kind='battle'), mem, cur) == []
    assert 'open_retries' not in cur['command_open_pending']
    assert not [r for r in mem['_records'] if r['decision'] == 'battle_command_open_retry']


def test_command_open_wait_never_retries_after_a_zero_hp_terminal_panel():
    cur = {'ally': 'デュオニソス', 'enemy': 'マスカット', 'ally_hp': 0, 'enemy_hp': 27,
           'command_open_pending': {'owner': 'survival', 'waits': 3,
                                    'issued_at': time.monotonic() - 11.0,
                                    'ally_hp': 3, 'enemy_hp': 27}}
    mem = _wait_mem()
    assert p._command_open_wait(mem, cur, 'battle') is None
    assert 'command_open_pending' not in cur
    assert not [r for r in mem['_records'] if r['decision'] == 'battle_command_open_retry']
    assert mem['_records'][-1]['decision'] == 'battle_command_open_terminal_cancelled'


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


def test_unreadable_panel_retries_for_a_dirty_count_with_bounded_positive_remainder():
    # docich#6882: リディア 9 vs カシス 73。前戦闘での選択上限1を引いても
    # 台帳3の残りが正数なら、未読パネルで退却ではなく卵救済openを再送する。
    cur = {'ally': 'リディア', 'enemy': 'カシス', 'ally_hp': 9, 'enemy_hp': 73,
           'survival': {'opens': 1, 'pending_opens': 1, 'menu_ticks': 0,
                        'cards_checked': 0, 'cards_attempted': [], 'egg_attempted': False},
           'command_open_pending': {'owner': 'survival', 'waits': 2,
                                    'issued_at': time.monotonic() - p.COMMAND_OPEN_CRITICAL_RETRY_SECONDS - 0.1,
                                    'ally_hp': 9, 'enemy_hp': 73}}
    mem = _wait_mem()
    mem['egg_uses'] = {'リディア': 3}
    mem['egg_recheck'] = ['リディア']
    mem['egg_selection_upper_bounds'] = {'リディア': 1}
    mem['battle'] = cur
    assert p._dying_with_egg(mem, cur) is True
    assert p._unreadable_battle_frame(Screen([], None, '', kind='battle'), mem, cur) == [pad('b')]
    pending = cur['command_open_pending']
    assert pending['open_retries'] == 1
    assert pending['critical_open_retry_used'] is True


def test_command_open_wait_treats_an_overmatched_critical_opening_hp_as_lethal():
    mem, cur = _egg_priority_open(9, 9, 0, elapsed=1.0)
    cur['enemy'] = 'カペリーニ'
    cur['enemy_hp'] = 63
    cur['ally'] = 'セミヨン'
    cur['command_open_pending']['enemy_hp'] = 63
    mem['egg_uses'] = {'セミヨン': 4}
    assert p._command_open_wait(mem, cur, 'battle') == p.COMMAND_OPEN_CRITICAL_MELEE
    pending = cur['command_open_pending']
    assert pending['critical_opening_hp'] is True
    row = [r for r in mem['_records']
           if r['decision'] == 'battle_command_open_critical_melee'][-1]
    assert row['observed_metric']['critical_opening_hp'] is True
    assert row['observed_metric']['hp_since_open'] == 0


def test_command_open_wait_does_not_arm_opening_critical_without_the_hp_mismatch():
    mem, cur = _egg_priority_open(9, 9, 0, elapsed=1.0)
    cur['enemy_hp'] = 17
    cur['command_open_pending']['enemy_hp'] = 17
    assert p._command_open_wait(mem, cur, 'battle') == [{'type': 'wait', 'ms': 50}]
    assert 'critical_opening_hp' not in cur['command_open_pending']


def test_overmatched_critical_opening_uses_the_first_complete_panel_for_the_rescue_open():
    identity = {'game': 'hanjuku-hero', 'runtime_id': 'g7150-critical', 'generation': 7150,
                'lease_id': 'lease-7150'}
    mem = {'chapter': 4, 'egg_uses': {'セミヨン': 4}, '_run_identity': dict(identity)}
    screen = Screen([], None, '', kind='battle', battle=Battle('カペリーニ', 63, 'セミヨン', 9))
    assert p.battle_step(screen, mem) == [p.pad('b')]
    cur = mem['battle']
    assert cur['critical_opening_single_panel'] is True
    assert cur['melee_opening_scope'] == [identity, 'セミヨン', 'カペリーニ', 9, 63]
    assert cur['survival']['egg_priority'] is True
    assert cur['command_open_pending']['ally_hp'] == 9
    start = [r for r in mem['_records'] if r['decision'] == 'battle_start'][-1]
    assert start['observed_metric']['critical_opening_single_panel'] is True
    assert any(r['decision'] == 'battle_command_open_requested' for r in mem['_records'])


def test_ordinary_opening_still_requires_the_second_matching_panel():
    mem = {'chapter': 4, 'egg_uses': {'セミヨン': 4}}
    screen = Screen([], None, '', kind='battle', battle=Battle('カペリーニ', 17, 'セミヨン', 9))
    # Frame 1 pre-opens the B menu for low HP without confirming the battle record.
    assert p.battle_step(screen, mem) == [p.pad('b')]
    assert 'battle' not in mem
    # Frame 2 confirms the battle record and reuses the pre-sent B (no double toggle).
    assert p.battle_step(screen, mem) == []
    assert not mem['battle'].get('critical_opening_single_panel')
    assert mem['battle']['command_open_pending']['owner'] == 'survival'
