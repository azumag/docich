"""Detect 30 minutes of actual play without forward progress (corner-owned).

The corner loop already owns the run record, the bot snapshot, the durable
corner state and the issue-filing precedent (``record_corner_stall``).  This
module adds the wall-clock measurement there instead of in ``hanjuku_run.observe``
(two observers share the input gate) or in the per-observation brain subprocess
(an exception would stop input).

Only actual play advances the clock: ``playing`` and ``gameplay_seen`` must be
true and the run must not already be ending.  Progress is deliberately narrow:
a higher cleared-chapter count, a castle name never held in this chapter, or a
chart order released for the first time in a chapter whose speedrun chart is
still in force.  Month/gold/battle counts/boss HP/``chart_step`` changes and
mechanical step IDs are diagnostics, never progress.  The counter and the
per-chapter baselines live under ``state_dir`` so a resume generation can carry
them; a new game, a game over/clear, or a generation that went backwards resets
them.
"""
from __future__ import annotations

import math
import time
from pathlib import Path

from . import hanjuku_chart, hanjuku_progress
from .adapters.base import AdapterError
from .game_switch import atomic_write_json
from .hanjuku import fault_issue, reporting
from .hanjuku.state.regions import plan as _plan_region
from .hanjuku_family import is_original
from .retroarch_boundary import read_record

GAME = 'hanjuku-hero'
FILE = 'hanjuku_progress_stall.json'
SCHEMA = 1
PROGRESS_STALL_ALERT_SECONDS = 1800
PROGRESS_STALL_REPEAT_SECONDS = 6 * 3600
PROGRESS_STALL_RETRY_SECONDS = 300
MAX_SAMPLE_GAP = 15
STATE_READ_LIMIT = 64 * 1024
MAX_CASTLES = 96
MAX_ORDERS = 96
MAX_GENERATIONS = 32


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _names(value, limit=MAX_CASTLES):
    if not isinstance(value, (list, tuple)):
        return []
    rows = []
    for item in value:
        if isinstance(item, str) and item and item not in rows:
            rows.append(item)
        if len(rows) >= limit:
            break
    return rows


def _state_path(g):
    return Path(g.state_dir) / FILE


def _load(path):
    """Bounded, symlink-refusing state read; refuses to follow a link."""
    if path.is_symlink():
        return None
    try:
        data = read_record(path, limit=STATE_READ_LIMIT)
    except AdapterError:
        return {}
    if not isinstance(data, dict) or data.get('schema') != SCHEMA or data.get('game') != GAME:
        return {}
    return data


def _chapters(value):
    rows = {}
    if not isinstance(value, dict):
        return rows
    for key, entry in list(value.items()):
        if not isinstance(key, str) or not isinstance(entry, dict):
            continue
        rows[key] = {
            'castles': _names(entry.get('castles')),
            'orders': _names(entry.get('orders'), MAX_ORDERS),
        }
    return rows


def _normalize(data, identity, now):
    data = data if isinstance(data, dict) else {}
    cleared = data.get('cleared_max')
    latch = data.get('latch')
    last_progress = data.get('last_progress')
    generations = [value for value in (data.get('generations') or [])
                   if type(value) is int and value >= 1]
    return {
        'schema': SCHEMA,
        'game': GAME,
        'runtime_id': data.get('runtime_id') if isinstance(data.get('runtime_id'), str) else None,
        'generation': data.get('generation') if type(data.get('generation')) is int else None,
        'accumulated_s': (max(0.0, float(data['accumulated_s']))
                          if _finite(data.get('accumulated_s')) else 0.0),
        'last_wall': float(data['last_wall']) if _finite(data.get('last_wall')) else None,
        'cleared_max': cleared if type(cleared) is int and cleared >= 0 else 0,
        'chapters': _chapters(data.get('chapters')),
        'latch': latch if isinstance(latch, dict) else None,
        'last_progress': last_progress if isinstance(last_progress, dict) else None,
        'generations': list(dict.fromkeys(generations))[-MAX_GENERATIONS:],
        'updated_at': now,
    }


def _reset(identity, now):
    return {
        'schema': SCHEMA,
        'game': GAME,
        'runtime_id': identity['runtime_id'],
        'generation': identity['generation'],
        'accumulated_s': 0.0,
        'last_wall': None,
        'cleared_max': 0,
        'chapters': {},
        'latch': None,
        'last_progress': None,
        'generations': [identity['generation']],
        'updated_at': now,
    }


def _reset_for_new_runtime(runtime_dir, identity, saved_runtime_id, saved_generation):
    """Carry over only a resumed checkpoint from the runtime we last saved.

    ``hanjuku_resume.claim`` writes the receipt, and its ``source_boundary``
    is a copy of the boundary record (schema/runtime_id/generation/game/
    lease_id/request_id).  An explicit resume can name an older runtime
    (``resume_from``) or rewind past a newer generation (manual forced stop),
    so the source runtime must match the runtime whose state we carry.

    Everything else resets: a ``fresh`` start (explicit new game, suspended
    without explicit resume, manual forced stop, or no boundary), a missing or
    unreadable receipt, a source runtime that differs from the saved one, or a
    generation that is not ahead.  ``game_clear`` never reaches a receipt;
    ``start_mode`` plus the source identity is what distinguishes a usable
    checkpoint restore from a fresh boot.
    """
    try:
        receipt = read_record(Path(runtime_dir) / 'hanjuku_resume.json', limit=64 * 1024)
    except AdapterError:
        return True
    if not isinstance(receipt, dict) or not receipt:
        return True
    boundary = receipt.get('source_boundary')
    carry = (
        receipt.get('start_mode') == 'resume'
        and receipt.get('new_game') is not True
        and isinstance(saved_runtime_id, str)
        and isinstance(boundary, dict)
        and boundary.get('runtime_id') == saved_runtime_id
        and type(boundary.get('generation')) is int
        and boundary.get('generation') == saved_generation
        and type(saved_generation) is int
        and identity['generation'] > saved_generation
    )
    return not carry


def _captured(policy):
    return _names(policy.get('captured'))


def _home(chapter):
    """The chapter's home castle: owned from the start, so retaking it is no progress.

    ``captured`` normally omits it, but a recapture after losing it appends the
    name (battle.py), which would otherwise look like a first capture.
    """
    try:
        name = hanjuku_chart.home_castle(chapter)
    except Exception:
        return []
    return [name] if isinstance(name, str) and name else []


def _launched(policy, chapter):
    """Chart step IDs ever released, restricted to the chart still in force."""
    if type(chapter) is not int or not 1 <= chapter <= 12:
        return []
    try:
        if not hanjuku_chart.speedrun_enabled(chapter):
            return []
        steps = {row.get('step') for row in hanjuku_chart.orders(chapter)
                 if isinstance(row, dict) and isinstance(row.get('step'), str)}
    except Exception:
        return []
    if not steps:
        return []
    orders = _plan_region(policy).get('orders')
    orders = orders if isinstance(orders, dict) else {}
    return sorted(step for step, status in orders.items()
                  if step in steps and status == 'launched')[:MAX_ORDERS]


def _summary(policy):
    try:
        return reporting.summary(policy)
    except Exception:
        return {}


def _seed(state, policy, chapter, cleared, captured, launched):
    """Learn the current baseline without calling it progress."""
    state['cleared_max'] = max(state['cleared_max'], cleared or 0)
    if type(chapter) is not int or not 1 <= chapter <= 12:
        return
    key = str(chapter)
    entry = state['chapters'].setdefault(key, {'castles': [], 'orders': []})
    entry['castles'] = sorted(set(entry.get('castles') or []) | set(captured)
                              | set(_home(chapter)))[:MAX_CASTLES]
    entry['orders'] = sorted(set(entry.get('orders') or []) | set(launched))[:MAX_ORDERS]


def _advance(state, policy, chapter, now):
    """Return the first progress kind observed, or None."""
    cleared = hanjuku_progress.policy_cleared(policy)
    captured = _captured(policy)
    launched = _launched(policy, chapter)
    kind = None
    if cleared is not None and cleared > state['cleared_max']:
        state['cleared_max'] = cleared
        kind = 'cleared'
    if type(chapter) is not int or not 1 <= chapter <= 12:
        return kind
    key = str(chapter)
    entry = state['chapters'].get(key)
    if entry is None:
        # A chapter reached for the first time has no baseline yet.  Its
        # starting castles/orders are the baseline, not new progress.
        state['chapters'][key] = {
            'castles': sorted(set(captured) | set(_home(chapter)))[:MAX_CASTLES],
            'orders': sorted(set(launched))[:MAX_ORDERS],
        }
        return kind
    old_castles = set(entry.get('castles') or []) | set(_home(chapter))
    old_orders = set(entry.get('orders') or [])
    new_castles = [name for name in captured if name not in old_castles]
    new_orders = [step for step in launched if step not in old_orders]
    entry['castles'] = sorted(old_castles | set(captured))[:MAX_CASTLES]
    entry['orders'] = sorted(old_orders | set(launched))[:MAX_ORDERS]
    if kind is None and new_castles:
        kind = 'castle'
    if kind is None and new_orders:
        kind = 'chart_step'
    return kind


def _progress_payload(state, policy, chapter, run):
    summary = _summary(policy)
    month = policy.get('month') if isinstance(policy.get('month'), str) else None
    phase = run.get('phase') if isinstance(run.get('phase'), str) else None
    return {
        'accumulated_s': round(float(state['accumulated_s']), 1),
        'threshold_s': PROGRESS_STALL_ALERT_SECONDS,
        'chapter': chapter,
        'month': month,
        'captured': _captured(policy),
        'chart_step': summary.get('chart_step'),
        'orders_launched': summary.get('orders_launched'),
        'phase': phase,
        'wins': summary.get('wins'),
        'losses': summary.get('losses'),
        'unclassified': summary.get('unclassified'),
        'last_progress': state.get('last_progress'),
        'generations': list(state.get('generations') or []),
    }


def _signature(chapter):
    return f"{fault_issue.KIND_PROGRESS_STALL}:ch{chapter if type(chapter) is int else '?'}"


def _notify(state, runtime_dir, identity, bot, policy, chapter, run, now):
    payload = _progress_payload(state, policy, chapter, run)
    month = payload.get('month')
    signature = _signature(chapter)
    seconds = int(round(float(state['accumulated_s'])))
    detail = (f"実プレイ{seconds}秒間、"
              f"章の前進を観測しない（ch{chapter if type(chapter) is int else '?'}"
              f"{' ' + month if month else ''}）")
    reason = (f"実プレイ{seconds}秒間、前進（章・城・チャート）を観測しない")
    latch = state.get('latch') if isinstance(state.get('latch'), dict) else {}
    # The progress module owns the episode boundary.  A newly re-armed episode
    # ignores the previous episode's ``reported_at`` by passing the elapsed
    # time since this episode started as the cooldown; that also suppresses a
    # duplicate if the incident was recorded but our own state save failed.
    # Repeats inside the same episode always keep the six-hour cooldown.
    # GitHub still comments on the one fingerprint issue, and the monthly
    # audit's comment cooldown is the final anti-spam bound.
    new_episode = latch.get('reported') is not True
    if new_episode:
        last_progress = state.get('last_progress')
        started = (last_progress.get('at') if isinstance(last_progress, dict)
                   and _finite(last_progress.get('at')) else None)
        if started is None:
            started = now - float(state['accumulated_s'])
        cooldown = max(0.0, now - float(started))
    else:
        cooldown = fault_issue.PROGRESS_STALL_COOLDOWN_SECONDS
    try:
        result = fault_issue.note_fault(
            runtime_dir,
            kind=fault_issue.KIND_PROGRESS_STALL,
            signature=signature,
            detail=detail,
            reason=reason,
            identity=identity,
            chapter=chapter,
            month=month,
            bot_version=bot.get('bot_version'),
            progress=payload,
            threshold=1,
            cooldown=cooldown,
            now=now,
        )
    except Exception as exc:  # never let filing break the corner observation loop
        result = {'status': 'failed', 'error': type(exc).__name__}
    status = result.get('status') if isinstance(result, dict) else None
    reported = status in {'reported', 'recorded'}
    prior_reported_at = latch.get('reported_at')
    state['latch'] = {
        'signature': signature,
        'chapter': chapter,
        'reported': reported,
        'last_status': status,
        'last_attempt_at': now,
        'reported_at': (now if reported else
                        prior_reported_at if _finite(prior_reported_at) else None),
        'accumulated_s': float(state['accumulated_s']),
        'next_report_at': (float(state['accumulated_s'])
                           + (PROGRESS_STALL_REPEAT_SECONDS if reported
                              else PROGRESS_STALL_RETRY_SECONDS)),
    }
    return result


def _save(g, state):
    atomic_write_json(_state_path(g), state)


def tick(g, game, runtime_dir, run, identity, bot, *, now=None):
    """Measure actual play, then file one progress-stall issue per episode."""
    if not is_original(game):
        return {'status': 'not_original'}
    try:
        identity = hanjuku_progress.checked_identity(identity)
    except (TypeError, ValueError):
        return {'status': 'invalid_identity'}
    try:
        now = float(time.time() if now is None else now)
    except (TypeError, ValueError):
        return {'status': 'invalid_time'}
    if not _finite(now):
        return {'status': 'invalid_time'}
    path = _state_path(g)
    data = _load(path)
    if data is None:
        return {'status': 'invalid_state'}
    same_runtime = (isinstance(data, dict)
                    and data.get('runtime_id') == identity['runtime_id'])
    runtime_changed = not same_runtime
    saved_runtime_id = data.get('runtime_id') if isinstance(data, dict) else None
    saved_generation = data.get('generation') if isinstance(data, dict) else None
    fresh = not data
    if runtime_changed and data and _reset_for_new_runtime(
            runtime_dir, identity, saved_runtime_id, saved_generation):
        state = _reset(identity, now)
        fresh = True
    else:
        state = _normalize(data, identity, now)
        if runtime_changed:
            state['runtime_id'] = identity['runtime_id']
            state['generation'] = identity['generation']
            state['generations'] = list(dict.fromkeys(
                [*state.get('generations', []), identity['generation']]))[-MAX_GENERATIONS:]
    if not state.get('generations'):
        state['generations'] = [identity['generation']]
    if runtime_changed:
        # Restart time between the old and new runtime is not actual play.
        state['last_wall'] = None

    # An unreadable snapshot, an identity mismatch and a missing policy all
    # mean the same thing: do not move the clock and do not reset the episode.
    if not isinstance(bot, dict):
        return {'status': 'bot_unavailable'}
    trace = bot.get('decision_trace')
    if (not isinstance(trace, dict)
            or any(trace.get(key) != value for key, value in identity.items())):
        return {'status': 'identity_mismatch'}
    policy = bot.get('policy')
    if not isinstance(policy, dict):
        return {'status': 'policy_unavailable'}

    chapter = policy.get('chapter')
    chapter = chapter if type(chapter) is int and 1 <= chapter <= 12 else None
    cleared = hanjuku_progress.policy_cleared(policy)
    captured = _captured(policy)
    launched = _launched(policy, chapter)

    if fresh:
        # First observation, or a deliberate new-game/game-over reset: learn
        # the baseline from whatever is already on screen instead of calling
        # it progress.  A carried resume keeps its old baseline and compares.
        _seed(state, policy, chapter, cleared, captured, launched)
        kind = None
    else:
        kind = _advance(state, policy, chapter, now)

    playing = (run.get('playing') is True and run.get('gameplay_seen') is True
               and not run.get('terminal_reason')
               and not run.get('terminal_candidate'))
    if playing:
        last = state.get('last_wall')
        if _finite(last) and 0 <= now - float(last) <= MAX_SAMPLE_GAP:
            state['accumulated_s'] = float(state['accumulated_s']) + (now - float(last))
        state['last_wall'] = now
    else:
        # Pauses, unobserved title frames and endings end the sample interval
        # without discarding the episode's accumulated play time.  The next
        # active observation only starts a new interval, so paused time and
        # the pause-to-resume gap are never added.
        state['last_wall'] = None

    state['runtime_id'] = identity['runtime_id']
    state['generation'] = identity['generation']
    if identity['generation'] not in state.get('generations', []):
        state['generations'] = list(dict.fromkeys(
            [*state.get('generations', []), identity['generation']]))[-MAX_GENERATIONS:]

    result = {'status': 'ok', 'progress': kind,
              'accumulated_s': round(float(state['accumulated_s']), 1)}
    if kind:
        state['accumulated_s'] = 0.0
        state['latch'] = None
        state['last_progress'] = {'kind': kind, 'at': now}
        result['accumulated_s'] = 0.0

    accumulated = float(state['accumulated_s'])
    if accumulated >= PROGRESS_STALL_ALERT_SECONDS:
        latch = state.get('latch')
        if not isinstance(latch, dict):
            due = True
        else:
            next_at = latch.get('next_report_at')
            due = not _finite(next_at) or accumulated >= float(next_at)
        if due:
            result['filing'] = _notify(
                state, runtime_dir, identity, bot, policy, chapter, run, now)

    try:
        _save(g, state)
    except OSError as exc:
        result['state_error'] = type(exc).__name__
    return result
