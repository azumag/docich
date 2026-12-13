"""Per-segment summary of a finished hanjuku-speedrun attempt.

Reads the attempt's split timer, observation trace and spooled decision/event
logs and writes ``segments.json`` next to the spool.  The summary answers
"where did the time go": time per phase inside each chapter, battle count and
the in-game months seen, confirmed split verdicts, the bot/chart versions
used, and the sortie/hold/stall measurements below.

Measured from the spooled logs, per segment:

``sorties``
    ``order_launched`` / ``order_launched_unconfirmed`` decisions, counted
    once per ``(generation, chart_step)``.  Orders whose ``order_start`` had
    ``purpose == 'move'`` are not sorties.
``sortie_failures``
    Every ``order_failed`` decision record.  This is a lower bound: the bot
    settles some orders as failed without writing that record
    (``_mark_order_failed``).
``hold_ms``
    Time after an ``action_plan`` with no planned input until the next plan of
    the same generation, at most ``HOLD_GAP_CAP_MS`` per interval.  A longer
    gap is missing observation, not a hold.
``stall_ms``
    The full length of every unchanged-screen episode (``observation`` events)
    that reached ``STALL_MIN_SECONDS``.

The four values are all measured or all ``None``; ``measurement.logs`` says
why (``ok``, ``absent``, ``dropped``, ``local_clock``, ``read_error`` or
``budget``).  ``llm_wait_ms`` is not measured yet (``measurement.llm`` is
``deferred``).  Fields the data cannot support stay ``None`` rather than being
estimated.
"""
from __future__ import annotations

import gzip
import json
import math
import os
from pathlib import Path
import stat
import time
import zlib

from . import spool, store

SCHEMA = 1
#: A week-long attempt at the normal 1.5 s cadence is about 400k lines; the
#: streaming reader keeps memory constant, so this is only a CPU guard.
MAX_TRACE_LINES = 1_000_000

#: Bounds for reading the spooled decision/event logs.  Exceeding any of them
#: leaves the measurements ``None``; a partial count is never reported.
MAX_LOG_LINES = 3_000_000
MAX_LOG_LINE_CHARS = 1024 * 1024
#: Wall-clock budget for the measurement inside the corner teardown.  The
#: offline report and the archive job have no deadline.
MEASURE_DEADLINE_S = 15
#: Same value as the report's default observation-gap threshold.
HOLD_GAP_CAP_MS = 30_000
#: Mirrors ``hanjuku_run.STALL_ALERT_SECONDS`` without importing the bot side.
STALL_MIN_SECONDS = 60
#: The first action plan must appear this soon after the start; otherwise the
#: beginning of the logs was lost.
START_GAP_MS = 120_000
#: The bot stamps its log rows after reading the frame whose time ends the
#: attempt, so rows of the final observation land just past ``ended_at_ms``.
END_SLACK_MS = 2_000

_DEADLINE_CHECK_LINES = 1_000
_LOG_BASES = ('decisions', 'events')
#: Cheap substring filter applied before parsing a line.
_LOG_NEEDLES = {
    'decisions': ('"action_plan"', '"order_'),
    'events': ('"observation"',),
}
_LAUNCHED_DECISIONS = ('order_launched', 'order_launched_unconfirmed')
_MEASURED_FIELDS = ('sorties', 'sortie_failures', 'hold_ms', 'stall_ms')
_clock = time.monotonic


class _Unmeasured(Exception):
    """The logs cannot be measured; ``reason`` is the ``measurement.logs`` code."""

    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)


def segments_path(runtime, attempt_id):
    return spool.attempt_dir(runtime, attempt_id) / 'segments.json'


def _load_attempts_readonly(directory):
    """Read ``attempts.jsonl`` without the store module's repair write.

    ``compute_segments_at`` is used by the offline report and must leave the
    attempt tree byte-for-byte untouched, so malformed rows are skipped here
    instead of triggering the normal quarantine-and-rebuild path.
    """
    path = Path(directory) / store.ATTEMPTS_FILE
    try:
        meta = os.lstat(path)
    except (OSError, TypeError, ValueError):
        return []
    if not stat.S_ISREG(meta.st_mode) or os.path.islink(path):
        return []
    if meta.st_size > store.MAX_ATTEMPTS_BYTES:
        return []
    rows = []
    try:
        with path.open('r', encoding='utf-8') as stream:
            for line in stream:
                if not line.strip():
                    continue
                if len(line.encode('utf-8')) > store.MAX_ATTEMPT_LINE_BYTES:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    rows.append(row)
    except (OSError, UnicodeError):
        return rows
    return rows


def _attempt_source(directory, attempt_id, *, readonly=False):
    """The timer document for the attempt, or the JSONL row as a fallback.

    Read-only callers use a non-repairing history load.  Writers keep the
    store module's normal locked load so malformed history is quarantined and
    rebuilt exactly as before.
    """
    timer = spool.read_json(Path(directory) / store.TIMER_FILE,
                            limit=store.MAX_TIMER_BYTES)
    if isinstance(timer, dict) and timer.get('attempt_id') == attempt_id:
        return timer
    rows = (_load_attempts_readonly(directory) if readonly
            else store.load_attempts_in(directory))
    for row in reversed(rows):
        if isinstance(row, dict) and row.get('attempt_id') == attempt_id:
            return row
    return {}


def _trace_files(directory):
    files = []
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                name = entry.name
                if not name.startswith('trace'):
                    continue
                if not name.endswith(('.jsonl', '.jsonl.gz')):
                    continue
                if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                    continue
                files.append(Path(entry.path))
    except OSError:
        return []
    files.sort(key=lambda path: path.name)
    return files


def _iter_trace(directory):
    seen = 0
    for path in _trace_files(directory):
        try:
            opener = gzip.open if path.name.endswith('.gz') else open
            with opener(path, 'rt', encoding='utf-8') as stream:
                for line in stream:
                    seen += 1
                    if seen > MAX_TRACE_LINES:
                        return
                    if not line.strip():
                        continue
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(row, dict):
                        yield row
        except (OSError, EOFError, UnicodeError):
            continue


def _int(value):
    return value if type(value) is int else None


def _splits(source):
    splits = source.get('splits') if isinstance(source, dict) else None
    return [item for item in splits if isinstance(item, dict)] if isinstance(splits, list) else []


def _segment_skeletons(splits):
    skeletons = []
    previous = 0
    for position, split in enumerate(splits):
        start = _int(split.get('index'))
        if start is None:
            continue
        end = _int(split.get('end_index'))
        if end is None or end < start:
            end = start
        segment_ms = _int(split.get('segment_ms'))
        cumulative = _int(split.get('cumulative_ms'))
        if cumulative is None and segment_ms is not None:
            cumulative = previous + segment_ms
        skeletons.append({
            'index': start,
            'end_index': end,
            'merged': bool(end > start or split.get('merged') is True),
            'segment_ms': segment_ms,
            'cumulative_ms': cumulative,
            'start_cumulative_ms': previous,
            'verdict': split.get('verdict') if isinstance(split.get('verdict'), str) else None,
            'source': split.get('source') if isinstance(split.get('source'), str) else None,
            'phase_ms': {},
            'battles': None,
            'sorties': None,
            'sortie_failures': None,
            'months': [],
            'hold_ms': None,
            'stall_ms': None,
            'llm_wait_ms': None,
            'bot_versions': [],
            'observations': 0,
        })
        previous = cumulative if cumulative is not None else previous
    for position, skeleton in enumerate(skeletons):
        if skeleton['cumulative_ms'] is None and position + 1 < len(skeletons):
            skeleton['cumulative_ms'] = skeletons[position + 1]['start_cumulative_ms']
    return skeletons


def _segment_for(elapsed, skeletons):
    if elapsed is None:
        return None
    for skeleton in skeletons:
        end = skeleton.get('cumulative_ms')
        if end is not None and elapsed <= end:
            return skeleton
    return skeletons[-1] if skeletons else None


def _add_phase(skeleton, phase, duration):
    if skeleton is None or duration <= 0:
        return
    key = phase if isinstance(phase, str) and phase else 'unknown'
    skeleton['phase_ms'][key] = skeleton['phase_ms'].get(key, 0) + duration


def _scan_trace(directory, skeletons):
    observations = 0
    all_bots = []
    all_charts = []
    previous = None
    for row in _iter_trace(directory):
        observations += 1
        bot = row.get('bot_version')
        if isinstance(bot, str) and bot and bot not in all_bots:
            all_bots.append(bot)
        chart = row.get('chart_edition')
        if isinstance(chart, str) and chart and chart not in all_charts:
            all_charts.append(chart)
        elapsed = _int(row.get('elapsed_ms'))
        if elapsed is None:
            continue
        skeleton = _segment_for(elapsed, skeletons)
        if skeleton is None:
            continue
        skeleton['observations'] += 1
        phase = row.get('phase') if isinstance(row.get('phase'), str) else None
        if previous is not None:
            previous_elapsed, previous_skeleton, previous_phase = previous
            if previous_skeleton is not None and elapsed >= previous_elapsed:
                if previous_skeleton is skeleton:
                    _add_phase(skeleton, previous_phase, elapsed - previous_elapsed)
                else:
                    end = previous_skeleton.get('cumulative_ms')
                    if end is not None and end > previous_elapsed:
                        _add_phase(previous_skeleton, previous_phase,
                                   end - previous_elapsed)
        previous = (elapsed, skeleton, phase)
        battles = _int(row.get('battles_started'))
        if battles is not None:
            if '_battle_min' not in skeleton:
                skeleton['_battle_min'] = battles
                skeleton['_battle_max'] = battles
            else:
                skeleton['_battle_min'] = min(skeleton['_battle_min'], battles)
                skeleton['_battle_max'] = max(skeleton['_battle_max'], battles)
        month = row.get('month')
        if isinstance(month, str) and month and month not in skeleton['months']:
            skeleton['months'].append(month)
        if isinstance(bot, str) and bot and bot not in skeleton['bot_versions']:
            skeleton['bot_versions'].append(bot)
    if previous is not None:
        previous_elapsed, previous_skeleton, previous_phase = previous
        end = previous_skeleton.get('cumulative_ms') if previous_skeleton else None
        if end is not None and end > previous_elapsed:
            _add_phase(previous_skeleton, previous_phase, end - previous_elapsed)
    return observations, all_bots, all_charts


def _log_files(directory):
    """``(base, variants)`` per rotated decision/event log, in sequence order.

    ``variants`` maps ``plain`` / ``gz`` to the regular file of that form.
    """
    found = {}
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                match = spool._SEQUENCE_RE.match(entry.name)
                if match is None or match.group('base') not in _LOG_BASES:
                    continue
                if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                    continue
                key = (match.group('base'), int(match.group('seq')))
                form = 'gz' if entry.name.endswith('.gz') else 'plain'
                found.setdefault(key, {})[form] = Path(entry.path)
    except OSError:
        raise _Unmeasured('read_error') from None
    return [(key[0], found[key]) for key in sorted(found)]


def _open_log(variants):
    """Open one log, preferring the uncompressed file.

    While gzip runs, both files exist and only the plain one is complete.  Once
    the plain file is gone the ``.gz`` is complete; a lock left behind by a
    finished gzip is normal and is neither an error nor removed here.
    """
    plain = variants.get('plain')
    if plain is not None:
        try:
            return open(plain, 'rt', encoding='utf-8')
        except FileNotFoundError:
            pass  # compression finished after the directory listing
        source = plain
    else:
        compressed = variants['gz']
        source = compressed.with_name(compressed.name[:-len('.gz')])
    lock = source.with_name(source.name + spool.GZIP_LOCK_SUFFIX)
    if os.path.lexists(lock) and spool._pid_alive(spool._read_lock_pid(lock)):
        raise _Unmeasured('read_error')
    return gzip.open(source.with_name(source.name + '.gz'), 'rt', encoding='utf-8')


def _check_deadline(deadline):
    if deadline is not None and _clock() > deadline:
        raise _Unmeasured('budget')


def _iter_log_rows(files, deadline):
    """Yield ``(base, row)`` for the relevant lines; any damage is fatal."""
    lines = 0
    for base, variants in files:
        _check_deadline(deadline)
        needles = _LOG_NEEDLES[base]
        try:
            with _open_log(variants) as stream:
                while True:
                    line = stream.readline(MAX_LOG_LINE_CHARS + 1)
                    if not line:
                        break
                    if len(line) > MAX_LOG_LINE_CHARS:
                        raise _Unmeasured('read_error')
                    lines += 1
                    if lines > MAX_LOG_LINES:
                        raise _Unmeasured('budget')
                    if lines % _DEADLINE_CHECK_LINES == 0:
                        _check_deadline(deadline)
                    if not any(needle in line for needle in needles):
                        continue
                    row = json.loads(line)
                    if isinstance(row, dict):
                        yield base, row
        except (OSError, EOFError, ValueError, zlib.error):
            # ``ValueError`` covers broken JSON and broken UTF-8.
            raise _Unmeasured('read_error') from None


def _logs_dropped(path):
    """True when the spool cap removed a log, or that cannot be ruled out."""
    if not os.path.lexists(path):
        return False
    document = spool.read_json(path)
    types = document.get('types') if isinstance(document, dict) else None
    logs = types.get('logs') if isinstance(types, dict) else None
    files = logs.get('files') if isinstance(logs, dict) else None
    return type(files) is not int or files > 0


def _log_ms(value):
    """Log rows carry host wall-clock seconds; the timer uses milliseconds."""
    if type(value) not in (int, float) or not math.isfinite(value):
        return None
    return int(round(value * 1000))


def _same_attempt(row, runtime_id, generation):
    if row.get('runtime_id') != runtime_id:
        return False
    if generation is not None and row.get('generation') != generation:
        return False
    return row.get('game') in (None, store.GAME)


def _stall_episodes(observations):
    """``(peak_at_ms, peak_seconds)`` of each unchanged-screen episode.

    An episode lasts while the screen is being played and the unchanged time
    does not go down.
    """
    peak = peak_at = previous = None
    for at, playing, seconds in observations:
        ended = not playing or seconds is None
        if peak is not None and (ended or seconds < previous):
            yield peak_at, peak
            peak = peak_at = previous = None
        if ended:
            continue
        if peak is None or seconds > peak:
            peak, peak_at = seconds, at
        previous = seconds
    if peak is not None:
        yield peak_at, peak


def _measure_logs(directory, attempt_id, source, skeletons, deadline):
    """Fill the measured fields of ``skeletons``; return ``measurement.logs``.

    The skeletons are only changed when the result is ``ok``.
    """
    spool_path = spool.spool_dir_in(directory, attempt_id)
    if spool_path.is_symlink() or not spool_path.is_dir():
        return 'absent'
    try:
        files = _log_files(spool_path)
        if not files:
            return 'absent'
        if _logs_dropped(spool.dropped_path_in(directory, attempt_id)):
            return 'dropped'
        env = source.get('env')
        if env not in store.ENVIRONMENTS:
            env = store.environment()
        # A local driver times splits by emulated frames while the logs carry
        # host time, so the two cannot be matched.
        if env != store.DEFAULT_ENVIRONMENT:
            return 'local_clock'
        started = _int(source.get('started_at_ms'))
        runtime_id = source.get('runtime_id')
        if ({base for base, _variants in files} != set(_LOG_BASES)
                or started is None
                or not isinstance(runtime_id, str) or not runtime_id):
            return 'absent'
        return _count_logs(files, source, skeletons, deadline)
    except _Unmeasured as exc:
        return exc.reason


def _count_logs(files, source, skeletons, deadline):
    started = source['started_at_ms']
    ended = _int(source.get('ended_at_ms'))
    latest = None if ended is None else ended + END_SLACK_MS
    runtime_id = source['runtime_id']
    generation = _int(source.get('generation'))

    totals = [dict.fromkeys(_MEASURED_FIELDS, 0) for _skeleton in skeletons]
    positions = {id(skeleton): index for index, skeleton in enumerate(skeletons)}

    def add(at, field, amount):
        skeleton = _segment_for(max(0, at - started), skeletons)
        if skeleton is not None:
            totals[positions[id(skeleton)]][field] += amount

    purposes = {}
    launched = set()
    plan_ids = set()
    plans = []
    observation_ids = set()
    observations = []
    # Rows outside the attempt window are normal: the runtime's logs are
    # shared with earlier attempts and with a driver restarted after the end.
    for base, row in _iter_log_rows(files, deadline):
        at = _log_ms(row.get('at'))
        if at is None or at < started or (latest is not None and at > latest):
            continue
        event = row.get('event')
        if base == 'events':
            if event != 'observation':
                continue
            frame = row.get('frame_sha256')
            key = (row['at'], frame if isinstance(frame, str) else None)
            if key in observation_ids:
                continue
            observation_ids.add(key)
            seconds = row.get('frame_unchanged_seconds')
            if type(seconds) not in (int, float) or not math.isfinite(seconds):
                seconds = None
            observations.append((at, row.get('playing') is True, seconds))
            continue
        if not _same_attempt(row, runtime_id, generation):
            continue
        decision_id = row.get('decision_id')
        if not isinstance(decision_id, str):
            decision_id = None
        row_generation = _int(row.get('generation'))
        if event == 'action_plan':
            if decision_id is not None:
                if decision_id in plan_ids:
                    continue
                plan_ids.add(decision_id)
            plans.append((at, row_generation, row.get('planned_actions') == []))
            continue
        if event != 'decision':
            continue
        decision = row.get('decision')
        step = row.get('chart_step')
        step = step if isinstance(step, str) else None
        if decision == 'order_start':
            purposes[(row_generation, step)] = row.get('purpose')
        elif decision in _LAUNCHED_DECISIONS:
            # An unconfirmed launch that is confirmed later is one sortie.
            key = (row_generation, step,
                   decision_id if step is None else None)
            if key in launched:
                continue
            launched.add(key)
            if purposes.get((row_generation, step)) != 'move':
                add(at, 'sorties', 1)
        elif decision == 'order_failed':
            # A step is retried, so each failure counts.
            add(at, 'sortie_failures', 1)

    plans.sort(key=lambda plan: plan[0])
    if not plans or plans[0][0] > started + START_GAP_MS:
        # The end is not checked: a stalled attempt legitimately ends long
        # after its last plan.
        return 'dropped'
    for (at, current, idle), (following, upcoming, _idle) in zip(plans, plans[1:]):
        if idle and current == upcoming:
            add(at, 'hold_ms', min(following - at, HOLD_GAP_CAP_MS))

    observations.sort(key=lambda item: item[0])
    for at, seconds in _stall_episodes(observations):
        if seconds >= STALL_MIN_SECONDS:
            add(at, 'stall_ms', int(round(seconds * 1000)))

    for skeleton, values in zip(skeletons, totals):
        skeleton.update(values)
    return 'ok'


def _finish(skeletons):
    for skeleton in skeletons:
        low = skeleton.pop('_battle_min', None)
        high = skeleton.pop('_battle_max', None)
        if low is not None and high is not None:
            skeleton['battles'] = max(0, high - low)
        skeleton['phase_ms'] = dict(sorted(skeleton['phase_ms'].items()))
        skeleton['months'] = list(skeleton['months'])
        skeleton['bot_versions'] = list(skeleton['bot_versions'])


def build_segments(runtime, attempt_id):
    """Build and atomically write ``segments.json``; returns the document.

    This runs inside the corner teardown, so the log measurement is bounded by
    ``MEASURE_DEADLINE_S``.
    """
    return build_segments_at(store.data_dir(runtime), attempt_id,
                             deadline_s=MEASURE_DEADLINE_S)


def _compute_segments_at(directory, attempt_id, *, readonly, deadline_s=None):
    directory = Path(directory)
    attempt_id = spool._component(attempt_id, 'attempt_id')
    source = _attempt_source(directory, attempt_id, readonly=readonly)
    skeletons = _segment_skeletons(_splits(source))
    spool_path = spool.spool_dir_in(directory, attempt_id)
    if spool_path.is_dir() and not spool_path.is_symlink():
        observations, trace_bots, trace_charts = _scan_trace(spool_path, skeletons)
    else:
        observations, trace_bots, trace_charts = 0, [], []
    deadline = None if deadline_s is None else _clock() + deadline_s
    logs = _measure_logs(directory, attempt_id, source, skeletons, deadline)
    _finish(skeletons)

    bot_versions = []
    for value in ([source.get('bot_version')] + trace_bots
                  + [bot for skeleton in skeletons
                     for bot in skeleton['bot_versions']]):
        if isinstance(value, str) and value and value not in bot_versions:
            bot_versions.append(value)
    chart_editions = []
    for value in [source.get('chart_edition')] + trace_charts:
        if isinstance(value, str) and value and value not in chart_editions:
            chart_editions.append(value)
    dropped = spool.read_json(spool.dropped_path_in(directory, attempt_id))
    return {
        'schema': SCHEMA,
        'game': store.GAME,
        'attempt_id': attempt_id,
        'attempt_no': _int(source.get('attempt_no')),
        'runtime_id': source.get('runtime_id') if isinstance(source.get('runtime_id'), str) else None,
        'generation': _int(source.get('generation')),
        'status': source.get('status') if isinstance(source.get('status'), str) else None,
        'result': source.get('result') if isinstance(source.get('result'), str) else None,
        'started_at_ms': _int(source.get('started_at_ms')),
        'ended_at_ms': _int(source.get('ended_at_ms')),
        'total_ms': _int(source.get('total_ms')),
        'bot_version': source.get('bot_version') if isinstance(source.get('bot_version'), str) else None,
        'chart_edition': source.get('chart_edition') if isinstance(source.get('chart_edition'), str) else None,
        'bot_versions': bot_versions,
        'chart_editions': chart_editions,
        'trace_observations': observations,
        'segments': skeletons,
        'measurement': {'logs': logs, 'llm': 'deferred'},
        'dropped': dropped if isinstance(dropped, dict) else None,
    }


def compute_segments_at(directory, attempt_id):
    """Compute the segment summary without creating or changing any file.

    The document is exactly what :func:`build_segments_at` writes except for
    the write-time ``built_at_ms`` stamp when the history is already clean.
    Malformed history rows are skipped read-only; the normal quarantine/repair
    behaviour belongs to writers, not to this offline calculation.
    """
    return _compute_segments_at(directory, attempt_id, readonly=True)


def build_segments_at(directory, attempt_id, *, deadline_s=None):
    """Build the segment summary from a speedrun data directory.

    The archive job uses this when the attempt's runtime directory is gone;
    the timer, attempts history and spool are all under ``directory``.  This
    writer deliberately keeps the store's normal history repair/quarantine
    behaviour instead of the offline reader's non-repairing load.
    """
    document = dict(_compute_segments_at(
        directory, attempt_id, readonly=False, deadline_s=deadline_s))
    document['built_at_ms'] = int(time.time() * 1000)
    spool.write_json(
        spool.attempt_dir_in(directory, attempt_id) / 'segments.json', document)
    return document
