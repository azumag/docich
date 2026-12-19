"""docich#7370: battle records whose end detection starved on pure narration.

g1706 ch7 4-12: a battle ended while unknown/dark frames interrupted the
closing confirmation, the game moved on to the year-end present line, and
the leftover record -- with summon_scene latched -- disabled every dialogue
escape (phase_a_escape, scene holds, event text advance) for 300 s until the
corner died screen_stalled. The record must close after a bounded count of
battle-evidence-free text/unknown frames so the escapes recover.
"""
from __future__ import annotations

import sys
import os

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'src'))

from docich.hanjuku.flows.battle import (BATTLE_TEXT_STALE_MAX,
                                         close_stale_text_battle,
                                         note_battle_text_stale)


def _mem_with_battle(**battle_fields):
    battle = {'ally': 'ユイートル', 'enemy': '敵将', 'castle': '城A',
              'side': 'attack', 'panel': 'full'}
    battle.update(battle_fields)
    mem = {'battle': battle, 'plan': {'attack': {'general': 'ユイートル'}}}
    return mem


def _records(mem):
    return [r for r in (mem.get('decision_records') or [])]


def test_count_accumulates_on_plain_text_frames():
    mem = _mem_with_battle()
    for i in range(BATTLE_TEXT_STALE_MAX - 1):
        assert note_battle_text_stale(mem, 'text', False) is False
    assert mem['battle']['text_stale_n'] == BATTLE_TEXT_STALE_MAX - 1


def test_count_reaches_limit_and_closes_without_outcome():
    mem = _mem_with_battle(summon_scene=True, ally_hp=30, enemy_hp=40)
    for _ in range(BATTLE_TEXT_STALE_MAX - 1):
        note_battle_text_stale(mem, 'text', False)
    assert note_battle_text_stale(mem, 'text', False) is True
    assert close_stale_text_battle(mem, 'text') is True
    assert 'battle' not in mem
    # No outcome settlement: the general is not marked defeated and the
    # record carries the diagnostic, not a win/loss.
    assert not (mem.get('world') or {}).get('defeated')


def test_close_drops_attack_plan_and_records_diagnostic():
    mem = _mem_with_battle()
    mem['battle']['text_stale_n'] = BATTLE_TEXT_STALE_MAX
    assert close_stale_text_battle(mem, 'text') is True
    assert mem['plan']['attack'] is None
    assert mem.get('battle_seen') is None


def test_panel_frame_restarts_count():
    mem = _mem_with_battle()
    for _ in range(BATTLE_TEXT_STALE_MAX - 1):
        note_battle_text_stale(mem, 'text', False)
    # A frame whose battle panel is still visible is live evidence.
    assert note_battle_text_stale(mem, 'text', True) is False
    assert 'text_stale_n' not in mem['battle']
    for i in range(BATTLE_TEXT_STALE_MAX - 1):
        assert note_battle_text_stale(mem, 'text', False) is False


def test_battle_kind_restarts_count():
    mem = _mem_with_battle()
    for _ in range(BATTLE_TEXT_STALE_MAX - 1):
        note_battle_text_stale(mem, 'text', False)
    # Any non text/unknown kind (a menu, the map, a battle kind) is evidence.
    assert note_battle_text_stale(mem, 'battle_menu', False) is False
    assert 'text_stale_n' not in mem['battle']


def test_unknown_frames_count_toward_expiry():
    mem = _mem_with_battle()
    for _ in range(BATTLE_TEXT_STALE_MAX - 1):
        note_battle_text_stale(mem, 'unknown', False)
    assert note_battle_text_stale(mem, 'unknown', False) is True


def test_no_record_is_noop():
    mem = {'plan': {}}
    assert note_battle_text_stale(mem, 'text', False) is False
    assert close_stale_text_battle(mem, 'text') is False


def test_boss_entry_seed_closes_via_seed_path():
    mem = _mem_with_battle(panel='boss_entry_seed', precombat=True)
    mem['battle']['text_stale_n'] = BATTLE_TEXT_STALE_MAX
    assert close_stale_text_battle(mem, 'unknown') is True
    assert 'battle' not in mem
