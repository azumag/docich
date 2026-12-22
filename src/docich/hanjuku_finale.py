"""Where the run stands around the end of the game: one answer for everyone.

Beating the final chapter's boss is the clear, but the screens that follow
(event, dialogue, fades, the staff roll) carry no chapter and no battle, so a
reader that only knows "chapter 12, last fight: the boss" keeps talking as if
the boss phase were still on. Comment replies, the periodic report and the
terminal verdict all ask here instead.

Stages, strongest first:

- ``cleared``     the run ended as ``game_clear``
- ``ending``      the ending text was read in the final chapter
- ``after_boss``  the last thing fought was the final boss and the game has not
                  returned to a battle, map, menu or shop since. The boss
                  changes form after a defeat, so this is not yet a clear.
"""
from __future__ import annotations

import json
import math
import os
import stat
from pathlib import Path

FINAL_CHAPTER = 12
#: Same set as hanjuku_reference.FINAL_BOSS_FORMS (a test keeps them equal). Not
#: imported: a long-lived observer hot-loads hanjuku_run beside an older cached
#: hanjuku_reference, and a missing name there would block the whole load.
FINAL_BOSS_FORMS = frozenset({
    'クーモン', 'スーモン', 'ボイルド', 'サナギボイルド', 'シリアスボイルド', 'ハイパーボイルド'})
KEYS = ('game', 'runtime_id', 'generation', 'lease_id')
#: Screens the player acts on. The ending never comes back to one of these.
PLAY_PHASES = frozenset({'battle', 'battle_intro', 'field', 'field_menu',
                         'month_menu', 'shop'})
#: One misread frame is not a return to play.
PLAY_STREAK = 3
#: The result row and the battle screen's last frames arrive together.
RESULT_SLACK_S = 10.0
#: Summons and special attacks leave the battle screen for a while; a fight
#: without a recorded result counts as over only after a longer absence.
UNRESOLVED_AWAY_S = 60.0
#: The last form. A stall after an earlier one may be an ordinary stop.
LAST_FORMS = frozenset({'ボイルド', 'シリアスボイルド', 'ハイパーボイルド'})
_LOGS = ('hanjuku_decisions.jsonl', 'hanjuku_decisions.previous.jsonl')
_TAIL_BYTES = 512 * 1024


def _number(value):
    return type(value) in (int, float) and math.isfinite(value)


def track_play(old, phase, wall):
    """The two run-state fields that date the last real play screen."""
    streak = old.get('play_streak')
    streak = streak if type(streak) is int and streak >= 0 else 0
    streak = min(streak + 1, PLAY_STREAK) if phase in PLAY_PHASES else 0
    at = old.get('last_play_at')
    # An old record without the field starts the clock now, never in the past.
    at = at if _number(at) else wall
    return {'play_streak': streak, 'last_play_at': wall if streak >= PLAY_STREAK else at}


def _last_fight(runtime_dir, identity):
    """The newest battle start/result of this run, or None."""
    for name in _LOGS:
        path = Path(runtime_dir) / name
        try:
            if not stat.S_ISREG(os.lstat(path).st_mode):
                continue
            with path.open('rb') as stream:
                size = stream.seek(0, os.SEEK_END)
                stream.seek(max(0, size - _TAIL_BYTES))
                lines = stream.read().split(b'\n')
        except OSError:
            continue
        for raw in reversed(lines):
            if b'"battle_start"' not in raw and b'"battle_result"' not in raw:
                continue
            try:
                row = json.loads(raw)
            except ValueError:
                continue
            if (isinstance(row, dict)
                    and row.get('decision') in {'battle_start', 'battle_result'}
                    and _number(row.get('at'))
                    and all(row.get(key) == identity.get(key) for key in KEYS)):
                return row
    return None


def after_boss(runtime_dir, run, chapter, now):
    """The final boss was fought last and play has not resumed, or None."""
    if chapter != FINAL_CHAPTER or not _number(run.get('last_play_at')):
        return None
    fight = _last_fight(runtime_dir, run)
    if fight is None or fight.get('enemy') not in FINAL_BOSS_FORMS or fight['at'] > now + 5:
        return None
    if fight['decision'] == 'battle_start':
        # A draw or an unread result: only that the fight is off screen.
        if now - max(run['last_play_at'], fight['at']) < UNRESOLVED_AWAY_S:
            return None
        return {'stage': 'after_boss', 'form': fight['enemy'], 'won': None, 'at': fight['at']}
    if fight.get('outcome') != 'win' or run['last_play_at'] > fight['at'] + RESULT_SLACK_S:
        return None
    return {'stage': 'after_boss', 'form': fight['enemy'], 'won': True, 'at': fight['at']}


def proves_clear(runtime_dir, run, chapter, now, *, stalled=False):
    """A won final boss, no play since, and now the title: that is the clear.

    The fallback for an ending whose text could not be read. A game over needs
    another battle or map first, which ``last_play_at`` would show. A stall is
    weaker than a title return, so it also needs the boss's last form.
    """
    found = after_boss(runtime_dir, run, chapter, now)
    if not found or found['won'] is not True:
        return None
    return found if not stalled or found['form'] in LAST_FORMS else None


def stage(runtime_dir, run, chapter, now):
    """The run's finale stage, or None while the game is simply being played."""
    if not isinstance(run, dict):
        return None
    reason = run.get('terminal_reason')
    if reason == 'game_clear':
        return {'stage': 'cleared', 'form': None, 'won': True, 'at': run.get('observed_at')}
    if reason:
        return None
    if run.get('clear_ending_seen') is True:
        return {'stage': 'ending', 'form': None, 'won': True, 'at': run.get('observed_at')}
    return after_boss(runtime_dir, run, chapter, now)


def record_clear(runtime, identity, digest):
    """Write the durable twelfth clear; raises so the caller can retry.

    Lives here, not in hanjuku_progress: a long-lived observer may still hold an
    older hanjuku_progress without it.
    """
    from . import hanjuku_progress as progress
    from .game_switch import atomic_write_json

    identity = progress.checked_identity(identity)
    old = progress.read(Path(runtime), identity)
    if old.get('cleared') != progress.MAX_CHAPTER:
        atomic_write_json(Path(runtime) / progress.FILE, {
            'schema': 1, **identity, 'cleared': progress.MAX_CHAPTER,
            'ambiguous': old.get('ambiguous', False), 'frame_sha256': digest})
        # Owner 2026-12-23: after the clear no new issue is filed until turned on.
        try:
            from .corner_issue_setting import after_clear
            after_clear(runtime, identity['game'])
        except Exception:
            pass        # the clear record must not depend on this setting
