"""One durable Twitch prediction per RTA attempt of the speedrun corner.

The wager asks "will this attempt finish?" until a PB exists, then "will it
set a new PB?".  It is deliberately separate from the original corner's
prediction (``docich.hanjuku_predictions``) and from Soren's: its own ledger,
lock, health record, pause switch and cancel snapshots.

:func:`tick` is the only entry point and takes no runtime identity.  The
canonical ``game_switch.json`` and the RTA ``timer.json`` are the only
authority, so the corner loop and the common rotation timer (which settles
after the corner has retreated) call it the same way.

The RTA files belong to the bot and are read here without any side effect:
``store.load_timer`` / ``store.load_records`` quarantine or rewrite a bad
file and are never used.  All Twitch I/O failures stay inside this module.

Ledger clocks (``now``, ``next_poll_at``, ``last_poll_at``) are seconds; every
``*_ms`` value is epoch milliseconds, like the RTA timer.
"""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import secrets
import stat
import time

from ...game_switch import atomic_write_json
from ...hanjuku_prediction_api import APIError, configured_client
from ...retroarch_boundary import read_record
from . import store
from . import timer as timer_mod

GAME = timer_mod.GAME
#: ``corner`` label in the 予想王 leaderboard.
CORNER = 'hanjuku-speedrun'

FILE = 'hanjuku_speedrun_rta_predictions.json'
HEALTH_FILE = 'hanjuku_speedrun_rta_predictions_health.json'
#: Emergency stop: while this file exists no new wager is opened.  An already
#: open wager is still settled or refunded.
PAUSE_FILE = 'hanjuku_speedrun_rta_predictions.paused'
LOCK = 'locks/hanjuku-speedrun-rta-predictions.lock'
CANCEL_SNAPSHOT_PREFIX = 'hanjuku_speedrun_rta_prediction_cancel_'

HEALTH_SCHEMA = 1
MAX_ERROR_STREAK = 1_000_000
MAX_CANCEL_SNAPSHOT_BYTES = 256 * 1024
MAX_CANONICAL_BYTES = 256 * 1024

POLL_SECONDS = 30
RETRY_SECONDS = 300
#: A wager is opened only while the bot's heartbeat is this fresh.
HEARTBEAT_FRESH_MS = 120_000
#: No wager is opened later than this after the attempt started.
CREATE_CUTOFF_MS = 900_000
#: Voting window (Twitch allows up to 1800 seconds).
WINDOW_SECONDS = 600
#: How long a replaced attempt may take to show its result before a refund.
RESULT_GRACE_MS = 600_000
#: A "finish" before chapter 10 was measured is most likely a misread screen
#: (see ``timer.finish``), so by default it refunds instead of grading.
INELIGIBLE_FINISH_REFUNDS = True

TITLE_FIRST = '半熟RTA：今回完走できる？'
TITLE_PB = '半熟RTA：PB更新できる？'
OUTCOMES_FIRST = ('完走する！', 'DNF（敗北・停滞）')
OUTCOMES_PB = ('PB更新！', '完走（PB届かず）', 'DNF（敗北・停滞）')
#: kind -> (title, outcome titles).  The DNF choice is always the last one.
KINDS = {'first': (TITLE_FIRST, OUTCOMES_FIRST), 'pb': (TITLE_PB, OUTCOMES_PB)}

LIVE = {'ACTIVE', 'LOCKED'}
DONE = {'RESOLVED', 'CANCELED'}
MODES = {'idle', 'disabled', 'explore', 'unconfigured', 'incompatible_soren', 'paused',
         'blocked', 'late', 'pending', 'active', 'settling', 'resolved', 'canceled', 'error'}
ERRORS = {'transport', 'auth', 'rate_limited', 'rejected', 'invalid_response',
          'configuration', 'invalid_state', 'unexpected', 'create_unknown', 'remote_missing',
          'remote_mismatch', 'clock_regressed', 'leaderboard'}
#: Why a wager was refunded.  Only ``no_contest`` is recorded in 予想王.
CANCEL_CAUSES = {'stopped', 'no_start_seen', 'unknown', 'ineligible_finish',
                 'runtime_replaced', 'no_contest'}
RESULT_STATUSES = {'finished', 'dnf', 'unknown'}
RESULT_SOURCES = {'timer', 'attempts'}
#: DNF reasons that are a real loss; ``stopped`` is an interruption.
LOSS_REASONS = {'game_over', 'stalled', 'stalemate'}
IN_FLIGHT_KEYS = ('operation', 'request_id', 'deadline_at', 'candidate', 'previous')


def _title(kind, nonce):
    return f'{KINDS[kind][0]} #{nonce}'


# Twitch limits: 45 characters per title, 25 per outcome.
assert all(len(_title(kind, '0' * 12)) <= 45 for kind in KINDS)
assert all(len(choice) <= 25 for _, choices in KINDS.values() for choice in choices)


def _attempt_id(number, runtime_id):
    return f'a{number:04d}-{runtime_id}'


# ---------------------------------------------------------------------------
# side-effect free readers
# ---------------------------------------------------------------------------


def _data_dir(root):
    # ``data_dir`` only looks at the grandparent of a runtime directory (and at
    # the DOCICH_SPEEDRUN_DATA_DIR override), so no real runtime is needed.
    return store.data_dir(Path(root) / 'runtimes' / '_')


def _read_canonical(root):
    return read_record(Path(root) / 'game_switch.json', limit=MAX_CANONICAL_BYTES)


def _read_timer(directory):
    """``timer.json`` as it is, or ``None`` when it cannot be seen right now."""
    try:
        timer = read_record(Path(directory) / store.TIMER_FILE, limit=store.MAX_TIMER_BYTES)
    except Exception:
        return None
    if (timer.get('schema') != timer_mod.SCHEMA or timer.get('game') != GAME
            or not isinstance(timer.get('status'), str)
            or timer['status'] not in timer_mod.STATUSES
            or not isinstance(timer.get('runtime_id'), str)):
        return None
    return timer


def _read_attempt_row(directory, attempt_id):
    """The newest ended history row of ``attempt_id``; never repairs the file.

    Writers replace the file atomically, so no lock is needed and the bot's
    writes are never delayed.  Damaged lines are skipped.
    """
    path = Path(directory) / store.ATTEMPTS_FILE
    try:
        meta = os.lstat(path)
        if not stat.S_ISREG(meta.st_mode) or meta.st_size > store.MAX_ATTEMPTS_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    for line in reversed(data.split(b'\n')):
        if not line.strip() or len(line) > store.MAX_ATTEMPT_LINE_BYTES:
            continue
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if (isinstance(row, dict) and row.get('attempt_id') == attempt_id
                and row.get('status') in ('finished', 'dnf')):
            return row
    return None


# ---------------------------------------------------------------------------
# attempt judgement
# ---------------------------------------------------------------------------


def canonical_ok(cs):
    """The canonical seat is a settled, ready speedrun runtime."""
    if cs.get('phase') != 'ready':
        return False
    if any(cs.get(key) is not None for key in IN_FLIGHT_KEYS) or cs.get('retiring'):
        return False
    active = cs.get('active')
    return isinstance(active, dict) and active.get('game') == GAME


def live_attempt(cs, timer, now_ms):
    """``timer`` when it is the running production attempt on air, else ``None``."""
    if timer is None or not canonical_ok(cs):
        return None
    runtime_id = timer.get('runtime_id')
    number = timer.get('attempt_no')
    heartbeat = timer.get('heartbeat_at_ms')
    if (runtime_id != cs['active'].get('runtime_id') or timer.get('status') != 'running'
            or type(number) is not int or number < 1
            or timer.get('attempt_id') != _attempt_id(number, runtime_id)
            or timer.get('env') == 'local'
            or type(timer.get('started_at_ms')) is not int
            or type(timer.get('current_index')) is not int
            or type(heartbeat) is not int
            or not 0 <= now_ms - heartbeat <= HEARTBEAT_FRESH_MS):
        return None
    return timer


def _accepts_bets(timer, now_ms):
    """Still in chapter 1 and early enough that the result is not visible."""
    return (timer['current_index'] == 0
            and now_ms - timer['started_at_ms'] <= CREATE_CUTOFF_MS)


def _result_from(record, source):
    """The bounded result of an ended timer or history row."""
    status = record.get('status')
    updated = record.get('pb_updated')
    eligible = record.get('pb_eligible')
    verdict = record.get('total_verdict')
    reason = record.get('dnf_reason')
    result = {'status': status,
              'pb_updated': updated if type(updated) is bool else False,
              'pb_eligible': eligible if type(eligible) is bool else None,
              'total_verdict': verdict[:32] if isinstance(verdict, str) else None,
              'dnf_reason': reason[:32] if isinstance(reason, str) else None,
              'source': source}
    # A truncated row lost pb_updated/dnf_reason; wrong types prove nothing.
    if (record.get('truncated') or status not in ('finished', 'dnf')
            or (status == 'finished' and (type(updated) is not bool
                                          or type(eligible) is not bool))):
        result['status'] = 'unknown'
    return result


def superseded(row, cs, timer):
    """True when the timer can no longer be expected to end this attempt."""
    if timer is None:
        return False  # not visible right now; says nothing about the attempt
    if (timer.get('runtime_id') != row['runtime_id']
            or timer.get('attempt_id') != row['attempt_id']):
        return True
    active = cs.get('active')
    return (timer.get('status') == 'running' and cs.get('phase') == 'ready'
            and isinstance(active, dict)
            and (active.get('game') != GAME or active.get('runtime_id') != row['runtime_id']))


def result_of(row, cs, timer, directory):
    """The ended result of the wagered attempt, or ``None`` when not known."""
    same = (timer is not None and timer.get('runtime_id') == row['runtime_id']
            and timer.get('attempt_id') == row['attempt_id'])
    if same and timer.get('status') == 'running':
        # The common case on every observation: do not read the history file.
        return None
    if same and timer.get('status') in ('finished', 'dnf'):
        return _result_from(timer, 'timer')
    if not superseded(row, cs, timer):
        return None
    ended = _read_attempt_row(directory, row['attempt_id'])
    return None if ended is None else _result_from(ended, 'attempts')


def _resolve(index):
    return {'action': 'resolve', 'index': index}


def _refund(cause):
    return {'action': 'cancel', 'reason': cause}


def decide(row, result):
    """Map one result to the winning outcome, or to a refund."""
    kind = row['kind']
    status = result.get('status')
    if status == 'finished':
        eligible, updated = result.get('pb_eligible'), result.get('pb_updated')
        if type(eligible) is not bool or type(updated) is not bool:
            return _refund('unknown')
        if not eligible:
            if INELIGIBLE_FINISH_REFUNDS:
                return _refund('ineligible_finish')
            return _resolve(1 if kind == 'pb' else 0)
        if kind == 'first':
            return _resolve(0)
        # A re-run of ``timer.finish`` after a partial write finds the PB
        # already naming this attempt: gold with pb_updated=False.
        return _resolve(0 if updated or result.get('total_verdict') == 'gold' else 1)
    if status == 'dnf':
        reason = result.get('dnf_reason')
        if reason in LOSS_REASONS:
            return _resolve(len(KINDS[kind][1]) - 1)
        return _refund('stopped' if reason == 'stopped' else 'unknown')
    return _refund('unknown')


def _missing_cause(row, cs, timer):
    if timer is not None and timer.get('reason') == 'no_start_seen':
        return 'no_start_seen'
    active = cs.get('active') if isinstance(cs.get('active'), dict) else {}
    if ((timer is not None and timer.get('runtime_id') != row['runtime_id'])
            or active.get('runtime_id') != row['runtime_id']):
        return 'runtime_replaced'
    return 'unknown'


def _take_result(row, cs, timer, directory, now_ms):
    """Fix the settlement decision once it is known; True when it just was."""
    if row['decision'] is not None:
        return False
    result = result_of(row, cs, timer, directory)
    if result is not None:
        row['result'] = result
        row['decision'] = decide(row, result)
        return True
    if not superseded(row, cs, timer):
        return False
    # The history row may still arrive: the teardown can be late, and a lock
    # timeout makes the bot retry the append.
    if row['missing_since_ms'] is None:
        row['missing_since_ms'] = now_ms
        return False
    if now_ms - row['missing_since_ms'] < RESULT_GRACE_MS:
        return False
    row['decision'] = _refund(_missing_cause(row, cs, timer))
    return True


# ---------------------------------------------------------------------------
# ledger
# ---------------------------------------------------------------------------


def _stamp(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ValueError('invalid prediction clock')
    return value


def _is_id(value):
    return isinstance(value, str) and 1 <= len(value) <= 128


def _check_result(result):
    if result is None:
        return
    if (not isinstance(result, dict) or result.get('status') not in RESULT_STATUSES
            or type(result.get('pb_updated')) is not bool
            or not (result.get('pb_eligible') is None or type(result['pb_eligible']) is bool)
            or not (result.get('total_verdict') is None
                    or isinstance(result['total_verdict'], str))
            or not (result.get('dnf_reason') is None or isinstance(result['dnf_reason'], str))
            or result.get('source') not in RESULT_SOURCES):
        raise ValueError('invalid prediction result')


def _check_decision(decision, kind):
    if decision is None:
        return
    if isinstance(decision, dict):
        if (decision.get('action') == 'resolve' and type(decision.get('index')) is int
                and 0 <= decision['index'] < len(KINDS[kind][1])):
            return
        if decision.get('action') == 'cancel' and decision.get('reason') in CANCEL_CAUSES:
            return
    raise ValueError('invalid prediction decision')


def _check_round(row):
    if not isinstance(row, dict) or row.get('kind') not in KINDS:
        raise ValueError('invalid prediction round')
    kind, nonce = row['kind'], row.get('nonce')
    number, runtime_id = row.get('attempt_no'), row.get('runtime_id')
    pb_id = row.get('pb_attempt_id')
    missing = row.get('missing_since_ms')
    if (not isinstance(nonce, str) or len(nonce) != 12
            or any(c not in '0123456789abcdef' for c in nonce)
            or type(number) is not int or number < 1
            or not _is_id(runtime_id)
            or row.get('attempt_id') != _attempt_id(number, runtime_id)
            or (kind == 'pb') != isinstance(pb_id, str)
            or (kind == 'first' and pb_id is not None)
            or type(row.get('attempted')) is not bool
            or row.get('status') not in LIVE | DONE | {'INTENT'}
            or type(row.get('window')) is not int or not 1 <= row['window'] <= 1800
            or row.get('title') != _title(kind, nonce)
            or row.get('outcome_titles') != list(KINDS[kind][1])
            or not (missing is None or (type(missing) is int and missing >= 0))
            or 'result' not in row or 'decision' not in row
            or 'missing_since_ms' not in row):
        raise ValueError('invalid prediction intent')
    if row.get('id') is not None:
        ids = row.get('outcome_ids')
        expected = len(row['outcome_titles'])
        if (not _is_id(row['id']) or not isinstance(ids, list) or len(ids) != expected
                or not all(_is_id(i) for i in ids) or len(set(ids)) != expected):
            raise ValueError('invalid prediction ownership')
    _check_result(row['result'])
    _check_decision(row['decision'], kind)


def _load(root):
    """The validated ledger.  A ledger that fails here is never rewritten."""
    state = read_record(root / FILE)
    if not state:
        return {'schema': 1, 'mode': 'idle', 'error': None,
                'next_poll_at': 0, 'last_poll_at': 0, 'round': None}
    if (type(state.get('schema')) is not int or state['schema'] != 1
            or state.get('mode') not in MODES or state.get('error') not in ERRORS | {None}
            or 'round' not in state):
        raise ValueError('invalid predictions state')
    for key in ('next_poll_at', 'last_poll_at'):
        _stamp(state.get(key))
    if state['round'] is not None:
        _check_round(state['round'])
    return state


@contextmanager
def locked(root):
    path = Path(root) / LOCK
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | getattr(os, 'O_NOFOLLOW', 0), 0o600)
    with os.fdopen(fd, 'w') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(stream, fcntl.LOCK_UN)


# ---------------------------------------------------------------------------
# remote rows and 予想王
# ---------------------------------------------------------------------------


def _matches(remote, row):
    return (remote.get('title') == row['title']
            and [o.get('title') for o in remote.get('outcomes', [])] == row['outcome_titles']
            and (row.get('id') is None or remote.get('id') == row['id'])
            and (not row.get('outcome_ids')
                 or [o.get('id') for o in remote.get('outcomes', [])] == row['outcome_ids']))


def _has_predictors(remote):
    outcomes = remote.get('outcomes') if isinstance(remote, dict) else None
    if not isinstance(outcomes, list):
        return False
    return any(isinstance(outcome, dict) and isinstance(outcome.get('top_predictors'), list)
               and outcome['top_predictors'] for outcome in outcomes)


def _contested_outcomes(remote):
    """Number of outcomes that received at least one bet, or None if unreadable."""
    outcomes = remote.get('outcomes') if isinstance(remote, dict) else None
    if not isinstance(outcomes, list) or not outcomes:
        return None
    counted = known = 0
    for outcome in outcomes:
        if not isinstance(outcome, dict):
            return None
        for key in ('users', 'channel_points'):
            value = outcome.get(key)
            if isinstance(value, bool) or not isinstance(value, int):
                continue
            known += 1
            if value > 0:
                counted += 1
                break
    return counted if known else None


def _no_contest(remote):
    """True only while the counts prove that fewer than two outcomes were bet."""
    counted = _contested_outcomes(remote)
    return counted is not None and counted <= 1


def _evidence_rank(remote):
    """How much participation one candidate row proves; richer always wins."""
    if _has_predictors(remote):
        return 2
    return 1 if _contested_outcomes(remote) is not None else 0


def _record_settled(root, remote, now, client):
    """Record one RESOLVED prediction in 予想王; a failed write is retried."""
    from ... import prediction_leaderboard as leaderboard

    candidate = remote
    if not _has_predictors(remote):
        prediction_id = remote.get('id') if isinstance(remote, dict) else None
        if isinstance(prediction_id, str):
            rows = client.list(prediction_id)
            match = next((r for r in rows
                          if isinstance(r, dict) and r.get('id') == prediction_id), None)
            if match is not None and match.get('status') == 'RESOLVED':
                candidate = match
    try:
        leaderboard.extract(candidate)
    except leaderboard.LeaderboardError:
        raise APIError('invalid_response') from None
    try:
        return leaderboard.record_resolved(root, candidate, corner=CORNER, now=int(now))
    except (leaderboard.LeaderboardError, OSError):
        raise APIError('leaderboard') from None


def _canceled_candidate(row):
    """Reuse a verified row as evidence of a refunded no-contest round."""
    if not isinstance(row, dict):
        return None
    if row.get('status') == 'CANCELED':
        return row
    if row.get('status') == 'LOCKED':
        return {**row, 'status': 'CANCELED', 'winning_outcome_id': None}
    return None


def _cancel_snapshot_path(root, row):
    # Never put a remote id into a filesystem path.
    digest = hashlib.sha256(row['id'].encode('utf-8')).hexdigest()
    return root / f'{CANCEL_SNAPSHOT_PREFIX}{digest}.json'


def _check_cancel_snapshot(snapshot, row):
    from ... import prediction_leaderboard as leaderboard

    if (not isinstance(snapshot, dict) or snapshot.get('status') != 'CANCELED'
            or not _matches(snapshot, row)
            or not _no_contest(snapshot)):
        raise ValueError('invalid cancel snapshot ownership')
    leaderboard.extract(snapshot)
    return snapshot


def _load_cancel_snapshot(root, row):
    path = _cancel_snapshot_path(root, row)
    snapshot = read_record(path, limit=MAX_CANCEL_SNAPSHOT_BYTES)
    if not snapshot and not path.exists() and not path.is_symlink():
        return None
    return _check_cancel_snapshot(snapshot, row)


def _save_cancel_snapshot(root, row, remote):
    """Write verified closed-betting evidence BEFORE the irreversible cancel."""
    if remote.get('status') != 'LOCKED':
        raise APIError('invalid_response')
    existing = _load_cancel_snapshot(root, row)
    if existing is not None:
        return existing  # never replace known participation with a poorer row
    try:
        snapshot = _check_cancel_snapshot(_canceled_candidate(remote), row)
        payload = json.dumps(snapshot, ensure_ascii=False, sort_keys=True,
                             separators=(',', ':')) + '\n'
        if len(payload.encode('utf-8')) > MAX_CANCEL_SNAPSHOT_BYTES:
            raise ValueError('cancel snapshot exceeds the byte limit')
    except ValueError:
        raise APIError('invalid_response') from None
    try:
        atomic_write_json(_cancel_snapshot_path(root, row), snapshot)
    except OSError:
        raise APIError('leaderboard') from None
    return snapshot


def _record_canceled(root, now, client, *, sources=()):
    """Record a no-contest round's participation in 予想王 once."""
    from ... import prediction_leaderboard as leaderboard

    candidate = None
    for source in sources:
        annotated = _canceled_candidate(source)
        if annotated is None:
            continue
        try:
            leaderboard.extract(annotated)
        except leaderboard.LeaderboardError:
            raise APIError('invalid_response') from None
        if candidate is None or _evidence_rank(annotated) > _evidence_rank(candidate):
            candidate = annotated
    if candidate is None or not _has_predictors(candidate):
        prediction_id = next((s.get('id') for s in sources
                              if isinstance(s, dict) and isinstance(s.get('id'), str)), None)
        if isinstance(prediction_id, str):
            rows = client.list(prediction_id)
            match = next((r for r in rows
                          if isinstance(r, dict) and r.get('id') == prediction_id), None)
            annotated = _canceled_candidate(match)
            if annotated is not None and (candidate is None
                                         or _evidence_rank(annotated) > _evidence_rank(candidate)):
                candidate = annotated
    if candidate is None:
        raise APIError('invalid_response')
    try:
        leaderboard.extract(candidate)
    except leaderboard.LeaderboardError:
        raise APIError('invalid_response') from None
    try:
        return leaderboard.record_settled(root, candidate, corner=CORNER,
                                          now=int(now), cancel_reason='no-contest')
    except (leaderboard.LeaderboardError, OSError):
        raise APIError('leaderboard') from None


# ---------------------------------------------------------------------------
# state machine
# ---------------------------------------------------------------------------


def _checked_patch(response, row, status):
    if len(response) != 1 or not _matches(response[0], row) or response[0]['status'] != status:
        raise APIError('invalid_response')
    return response[0]


def _settle(root, state, row, remote, live, now, client):
    """Advance a round whose remote prediction was found."""
    if row.get('id') is None:
        row.update(id=remote['id'], outcome_ids=[o['id'] for o in remote['outcomes']])
    if remote['status'] == 'RESOLVED':
        # Retry ledger I/O, but not malformed statistics of an owned terminal.
        try:
            _record_settled(root, remote, now, client)
        except APIError as exc:
            if exc.code == 'invalid_response':
                row['status'] = 'RESOLVED'
            raise
    elif remote['status'] == 'CANCELED':
        # Only a saved no-contest snapshot makes a cancel part of 予想王;
        # interruption refunds are not recorded.
        snapshot = _load_cancel_snapshot(root, row)
        if snapshot is not None:
            try:
                _record_canceled(root, now, client, sources=(remote, snapshot))
            except APIError as exc:
                if exc.code == 'invalid_response':
                    row['status'] = 'CANCELED'
                raise
            _cancel_snapshot_path(root, row).unlink(missing_ok=True)
    row['status'] = remote['status']
    # Persist adopted ownership before any PATCH; API retries are idempotent.
    atomic_write_json(root / FILE, state)
    if remote['status'] in DONE:
        state['mode'] = remote['status'].lower()
        return

    decision = row['decision']
    if decision is None:
        # Chapter 1 is cleared: progress is visible, so close betting early.
        if (remote['status'] == 'ACTIVE' and live is not None
                and live['attempt_id'] == row['attempt_id'] and live['current_index'] >= 1):
            _checked_patch(client.end(row['id'], 'LOCKED'), row, 'LOCKED')
            row['status'] = 'LOCKED'
        state['mode'] = 'active'
        return

    state['mode'] = 'settling'
    snapshot = None
    if decision['action'] == 'cancel':
        desired = 'CANCELED'
        response = client.end(row['id'], 'CANCELED')
    else:
        settled_from = remote
        if remote['status'] == 'ACTIVE':
            locked_rows = client.end(row['id'], 'LOCKED')
            # Betting is closed after the lock, so its counts are authoritative.
            if (isinstance(locked_rows, list) and len(locked_rows) == 1
                    and _matches(locked_rows[0], row)
                    and _contested_outcomes(locked_rows[0]) is not None):
                settled_from = locked_rows[0]
        if _no_contest(settled_from):
            snapshot = _save_cancel_snapshot(root, row, settled_from)
            desired = 'CANCELED'
            response = client.end(row['id'], 'CANCELED')
        else:
            desired = 'RESOLVED'
            response = client.end(row['id'], 'RESOLVED', row['outcome_ids'][decision['index']])
    settled = _checked_patch(response, row, desired)
    try:
        if desired == 'RESOLVED':
            _record_settled(root, settled, now, client)
        elif snapshot is not None:
            _record_canceled(root, now, client, sources=(settled, snapshot))
            _cancel_snapshot_path(root, row).unlink(missing_ok=True)
    except APIError as exc:
        # A ledger write failure keeps the round open; the next tick reads the
        # terminal remote row and retries only the record.
        if exc.code == 'invalid_response':
            row['status'] = desired
        raise
    row['status'] = desired
    state['mode'] = desired.lower()


def _create(root, state, row, remote_rows, client, now_ms, started_clock):
    """POST a persisted intent exactly once."""
    if any(r['status'] in LIVE for r in remote_rows):
        state['mode'] = 'blocked'
        return
    # Re-read right before accepting bets: the GET took time.  The clock moves
    # with it so a heartbeat written meanwhile is not read as "in the future".
    checked_ms = now_ms + int((time.monotonic() - started_clock) * 1000)
    live = live_attempt(_read_canonical(root), _read_timer(_data_dir(root)), checked_ms)
    if (live is None or live['attempt_id'] != row['attempt_id']
            or not _accepts_bets(live, checked_ms)):
        row['status'] = 'CANCELED'
        state['mode'] = 'canceled'
        return
    row['attempted'] = True
    state['mode'] = 'pending'
    atomic_write_json(root / FILE, state)
    try:
        created = client.create(row['title'], row['outcome_titles'], row['window'])
    except APIError as exc:
        if exc.rejected:  # a definitive 4xx rejection did not create this intent
            row['attempted'] = False
        raise
    if len(created) != 1 or not _matches(created[0], row) or created[0]['status'] not in LIVE:
        raise APIError('invalid_response')
    row.update(id=created[0]['id'], outcome_ids=[o['id'] for o in created[0]['outcomes']],
               status=created[0]['status'])
    state['mode'] = 'active'


def _advance(g, root, state, now, client_factory):
    started_clock = time.monotonic()
    now_ms = int(now * 1000)
    cs = _read_canonical(root)
    directory = _data_dir(root)
    timer = _read_timer(directory)
    live = live_attempt(cs, timer, now_ms)
    row = state['round']
    unsettled = row is not None and row['status'] not in DONE
    # Capture the result BEFORE pauses, auth or API cooldown, so a later run
    # overwriting timer.json cannot lose it.
    new_settlement = unsettled and _take_result(row, cs, timer, directory, now_ms)
    if unsettled:
        atomic_write_json(root / FILE, state)
    if now < state['last_poll_at']:
        raise APIError('clock_regressed')
    if now < state['next_poll_at'] and not new_settlement:
        return
    if not unsettled:
        # Nothing to create: do not read OAuth settings or spend the poll window.
        if live is None:
            state.update(mode='idle', error=None)
            return
        if row is not None and row['attempt_id'] == live['attempt_id']:
            # One wager per attempt, even after a refund.
            state.update(mode=row['status'].lower(), error=None)
            return
    state.update(last_poll_at=now, next_poll_at=now + POLL_SECONDS, error=None)
    client, unavailable = client_factory(g)
    if unavailable:
        state['mode'] = unavailable
        return
    paused = (root / PAUSE_FILE).exists()

    if unsettled:
        remote_rows = client.list(row.get('id'))
        matches = [r for r in remote_rows if _matches(r, row)]
        if len(matches) > 1:
            raise APIError('remote_mismatch')
        if matches:
            _settle(root, state, row, matches[0], live, now, client)
            return
        if row.get('id'):
            raise APIError('remote_missing')
        if row['attempted']:
            # POST may have succeeded despite a timeout. Never POST again.
            raise APIError('create_unknown')
        # Never sent. Retry only while this attempt may still be wagered.
        if (paused or row['decision'] is not None or live is None
                or live['attempt_id'] != row['attempt_id']
                or not _accepts_bets(live, now_ms)):
            row['status'] = 'CANCELED'
            state['mode'] = 'canceled'
            return
        _create(root, state, row, remote_rows, client, now_ms, started_clock)
        return

    if paused:
        state['mode'] = 'paused'
        return
    if not _accepts_bets(live, now_ms):
        state['mode'] = 'late'
        return
    remote_rows = client.list()
    if any(r['status'] in LIVE for r in remote_rows):
        state['mode'] = 'blocked'
        return
    # The PB snapshot the attempt started with, not the current records file.
    pb_id = live.get('pb_attempt_id')
    pb_id = pb_id if isinstance(pb_id, str) and pb_id else None
    kind = 'pb' if pb_id else 'first'
    nonce = secrets.token_hex(6)
    row = {'runtime_id': live['runtime_id'], 'attempt_id': live['attempt_id'],
           'attempt_no': live['attempt_no'], 'kind': kind, 'pb_attempt_id': pb_id,
           'nonce': nonce, 'title': _title(kind, nonce),
           'outcome_titles': list(KINDS[kind][1]), 'window': WINDOW_SECONDS,
           'attempted': False, 'status': 'INTENT', 'id': None, 'outcome_ids': None,
           'result': None, 'decision': None, 'missing_since_ms': None}
    state['round'] = row
    atomic_write_json(root / FILE, state)
    _create(root, state, row, remote_rows, client, now_ms, started_clock)


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------


def summary(state):
    """Fixed codes and counters only; never titles or remote ids."""
    row = state.get('round') or {}
    decision = row.get('decision') or {}
    return {'mode': state.get('mode'), 'error': state.get('error'),
            'status': row.get('status'), 'kind': row.get('kind'),
            'attempt_no': row.get('attempt_no'),
            'winning_index': decision.get('index'),
            'cancel_cause': decision.get('reason'),
            'next_poll_at': state.get('next_poll_at')}


def _bounded_clock(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        return None
    return value


def _update_health(root, outcome, now):
    """Best-effort consecutive-error counter; never changes the prediction."""
    try:
        try:
            prior = read_record(root / HEALTH_FILE, limit=4096)
        except Exception:
            prior = {}
        if prior.get('schema') != HEALTH_SCHEMA:
            prior = {}
        streak = prior.get('consecutive_errors')
        streak = streak if type(streak) is int and 0 <= streak <= MAX_ERROR_STREAK else 0
        failed = outcome.get('mode') == 'error'
        error = outcome.get('error') if failed else None
        error = error if error in ERRORS else ('unexpected' if failed else None)
        atomic_write_json(root / HEALTH_FILE, {
            'schema': HEALTH_SCHEMA,
            'consecutive_errors': min(streak + 1, MAX_ERROR_STREAK) if failed else 0,
            'last_error': error,
            'last_error_at': _bounded_clock(now if failed else prior.get('last_error_at')),
            'last_ok_at': _bounded_clock(prior.get('last_ok_at') if failed else now),
        })
    except Exception:
        pass


def _note_health_after_failure(root, now):
    """Keep an unreadable ledger observable without rewriting it."""
    try:
        if not (root / FILE).exists():
            return
        with locked(root) as acquired:
            if acquired:
                _update_health(root, {'mode': 'error', 'error': 'invalid_state'}, now)
    except Exception:
        pass


def tick(g, *, now=None, client_factory=configured_client):
    """Create, lock, settle or refund the RTA wager.  Never raises."""
    root = None
    try:
        root = Path(g.state_dir)
        now = _stamp(time.time() if now is None else now)
        if not (root / FILE).exists():
            # Every rotation tick of every game comes through here: without an
            # owned round or a live attempt, read nothing else and write nothing.
            cs = _read_canonical(root)
            if not canonical_ok(cs) or live_attempt(
                    cs, _read_timer(_data_dir(root)), int(now * 1000)) is None:
                return {'mode': 'idle', 'error': None}
        with locked(root) as acquired:
            if not acquired:
                return {'mode': 'pending', 'error': None}
            state = _load(root)
            try:
                _advance(g, root, state, now, client_factory)
            except APIError as exc:
                state.update(mode='error', error=exc.code if exc.code in ERRORS else 'unexpected',
                             next_poll_at=now + RETRY_SECONDS)
            except Exception:
                state.update(mode='error', error='invalid_state',
                             next_poll_at=now + RETRY_SECONDS)
            atomic_write_json(root / FILE, state)
            outcome = summary(state)
            _update_health(root, outcome, now)
            return outcome
    except Exception:
        if root is not None:
            _note_health_after_failure(root, now)
        return {'mode': 'error', 'error': 'invalid_state'}
