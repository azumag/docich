"""Offline analysis and comparison report for hanjuku-speedrun attempts.

This CLI is strictly offline.  It never uploads or downloads anything and
never reads the R2 credentials: objects archived in R2 must first be fetched
manually (for example through the Cloudflare dashboard or ``rclone``) and then
passed as a bundle directory.  The report only reads the local attempt data;
it never writes into either attempt directory.
"""
from __future__ import annotations

import argparse
from collections import Counter
import heapq
import os
from pathlib import Path
import sys

from . import archive, report_segments, spool

GAP_MS_DEFAULT = 30_000
TOP_DEFAULT = 10
MISSING = '—（未計測）'
ENDED_FINISHED = 'finished'
#: Fixed text per ``measurement.logs`` code; the stored value is never echoed.
UNMEASURED_REASONS = {
    'absent': 'decisions / events ログ、または試走の開始情報がそろっていない',
    'dropped': 'ログが容量上限で削除されたか、取りこぼしで欠けている',
    'local_clock': 'local 環境の試走はログと区間タイムの時計が違う',
    'read_error': 'ログを読み取れない',
    'budget': 'ログの読み取りが時間または行数の上限を超えた',
}
OLD_SEGMENTS_REASON = '旧形式の segments.json で、ログからの計測がない'
UNKNOWN_REASON = '計測状態が不明'


class ReportError(Exception):
    """A fixed-code report failure with its process exit status."""

    def __init__(self, code, status=2):
        self.code = str(code)
        self.status = int(status)
        super().__init__(self.code)


class _Parser(argparse.ArgumentParser):
    def error(self, _message):
        raise ReportError('invalid_arguments', 2)


def _int(value):
    return value if type(value) is int else None


def _text(value):
    return value if isinstance(value, str) and value else None


def _escape(value):
    text = str(value)
    return text.replace('|', '\\|').replace('\n', ' ')


def format_ms(value):
    """Format milliseconds as ``h:mm:ss.mmm`` (hours are not capped)."""
    if type(value) is not int:
        return MISSING
    sign = '-' if value < 0 else ''
    value = abs(value)
    hours = value // 3_600_000
    value %= 3_600_000
    minutes = value // 60_000
    value %= 60_000
    seconds = value // 1_000
    millis = value % 1_000
    return f'{sign}{hours}:{minutes:02d}:{seconds:02d}.{millis:03d}'


def format_diff_ms(value):
    if type(value) is not int:
        return MISSING
    sign = '+' if value >= 0 else '-'
    return sign + format_ms(abs(value))


def _list_text(values):
    if not isinstance(values, list):
        return MISSING
    clean = [value for value in values if isinstance(value, str) and value]
    return ', '.join(clean) if clean else '—'


def _bool_text(value):
    if value is True:
        return 'yes'
    if value is False:
        return 'no'
    return MISSING


def _valid_attempt_id(value):
    try:
        return spool._component(value, 'attempt_id')
    except spool.SpoolError:
        raise ReportError('invalid_attempt_id', 2) from None


def _read_json(path):
    return spool.read_json(Path(path))


def _read_attempt_document(root, name):
    path = Path(root) / name
    if path.is_symlink():
        return None
    return _read_json(path)


def _document_attempt_id(document):
    if isinstance(document, dict) and isinstance(document.get('attempt_id'), str):
        return document['attempt_id']
    return None


def _check_document_id(document, attempt_id):
    actual = _document_attempt_id(document)
    if actual is not None and actual != attempt_id:
        raise ReportError('attempt_id_mismatch', 2)


def _trace_present(spool_dir):
    if not spool_dir.is_dir() or spool_dir.is_symlink():
        return False
    return any(report_segments._trace_files(spool_dir))


def _merge_values(primary, secondary):
    return primary if primary is not None else secondary


def _unique_strings(*sequences):
    result = []
    for sequence in sequences:
        if not isinstance(sequence, list):
            sequence = [sequence]
        for value in sequence:
            if isinstance(value, str) and value and value not in result:
                result.append(value)
    return result


class AttemptInput:
    """Read-only view of one attempt directory plus its trace statistics."""

    def __init__(self, attempt_id, root, *, data_dir=None):
        self.attempt_id = attempt_id
        self.root = Path(root)
        self.data_dir = Path(data_dir) if data_dir is not None else None
        self.manifest = None
        self.segments_document = None
        self.segments_computed = False
        self.spool_dir = self.root / spool.SPOOL_DIR
        self.scan = None
        self.overview = {}
        self.segments = []
        self.measurement = None
        self.dropped = None
        self.source = {}

    @property
    def result(self):
        return _text(self.overview.get('result')) or _text(self.overview.get('status'))


def _load_attempt(attempt_id, root, *, data_dir=None):
    root = Path(root).expanduser()
    if root.is_symlink():
        raise ReportError('unsafe_attempt_directory', 2)

    item = AttemptInput(attempt_id, root, data_dir=data_dir)
    if data_dir is not None:
        item.source = report_segments._attempt_source(
            data_dir, attempt_id, readonly=True)

    root_exists = root.is_dir()
    if not root_exists:
        # In data-dir mode the per-attempt directory is optional: the shared
        # timer/history row can still provide the split skeleton.  Anything
        # else unreadable (including a non-directory at the attempt path) is
        # an input failure, never a write or repair opportunity.
        if (data_dir is None or not item.source
                or os.path.lexists(root)):
            raise ReportError('input_not_readable', 1)

    item.manifest = _read_attempt_document(root, 'manifest.json')
    item.segments_document = _read_attempt_document(root, 'segments.json')
    _check_document_id(item.manifest, attempt_id)
    _check_document_id(item.segments_document, attempt_id)

    if item.spool_dir.is_symlink():
        raise ReportError('unsafe_spool_directory', 2)

    if item.segments_document is None and data_dir is not None:
        if item.source:
            try:
                item.segments_document = report_segments.compute_segments_at(
                    data_dir, attempt_id)
                item.segments_computed = True
                _check_document_id(item.segments_document, attempt_id)
            except spool.SpoolError:
                raise ReportError('invalid_attempt_id', 2) from None

    if (item.manifest is None and item.segments_document is None
            and not _trace_present(item.spool_dir)):
        raise ReportError('input_not_readable', 1)

    manifest = item.manifest if isinstance(item.manifest, dict) else {}
    segments_doc = item.segments_document if isinstance(item.segments_document, dict) else {}
    keys = ('attempt_no', 'runtime_id', 'generation', 'status', 'result',
            'started_at_ms', 'ended_at_ms', 'total_ms', 'dnf_reason', 'reason',
            'env', 'docich_commit', 'pb_updated', 'trace_observations')
    for key in keys:
        value = _merge_values(manifest.get(key), segments_doc.get(key))
        # ``segments.json`` deliberately keeps its PR4 schema and does not
        # duplicate a few timer fields that ``manifest.json`` later added.
        # In data-dir mode those measured fields are still available from the
        # timer/history row, so use them without changing the segments file.
        if value is None and key in {'dnf_reason', 'env', 'pb_updated'}:
            value = item.source.get(key)
        item.overview[key] = value
    item.overview['attempt_id'] = attempt_id
    item.overview['bot_versions'] = _unique_strings(
        manifest.get('bot_versions'), segments_doc.get('bot_versions'),
        manifest.get('bot_version'), segments_doc.get('bot_version'))
    item.overview['chart_editions'] = _unique_strings(
        manifest.get('chart_editions'), segments_doc.get('chart_editions'),
        manifest.get('chart_edition'), segments_doc.get('chart_edition'))

    raw_segments = segments_doc.get('segments')
    item.segments = [dict(segment) for segment in raw_segments
                     if isinstance(segment, dict)] if isinstance(raw_segments, list) else []
    measurement = segments_doc.get('measurement')
    item.measurement = measurement if isinstance(measurement, dict) else None
    direct_dropped = _read_json(item.spool_dir / spool.DROPPED_FILE)
    item.dropped = (direct_dropped if isinstance(direct_dropped, dict)
                    else manifest.get('dropped') if isinstance(manifest.get('dropped'), dict)
                    else segments_doc.get('dropped') if isinstance(segments_doc.get('dropped'), dict)
                    else None)
    return item


def _segment_key(segment):
    index = _int(segment.get('index'))
    end = _int(segment.get('end_index'))
    if index is None:
        return None
    if end is None or end < index:
        end = index
    return (index, end)


def _segment_for_elapsed(segments, elapsed):
    if type(elapsed) is not int:
        return None
    last_confirmed = None
    for segment in segments:
        end = _int(segment.get('cumulative_ms'))
        if end is None:
            continue
        if elapsed <= end:
            return _segment_key(segment)
        last_confirmed = segment
    if last_confirmed is not None:
        key = _segment_key(last_confirmed)
        if key is not None:
            if key[1] + 1 >= 12:
                return ('after_final', key[1] + 1)
            # Time after the last confirmed split belongs to the next,
            # still-unconfirmed chapter range.  It must not be folded into
            # the final confirmed chapter (notably after a DNF).
            return ('unconfirmed', key[1] + 1)
    return None


def _segment_key_label(key):
    if isinstance(key, tuple):
        if len(key) == 2 and key[0] == 'unconfirmed' and type(key[1]) is int:
            return f'未確定区間（{key[1] + 1}話〜）'
        if len(key) == 2 and key[0] == 'after_final':
            return '第12話以降'
        start, end = key
        return f'{start + 1}話' if start == end else f'{start + 1}–{end + 1}話 結合'
    if key == '全体':
        return '全体'
    return '—'


def _push_top(heap, duration, item, limit, sequence):
    """Keep the longest ``limit`` items without comparing item dicts."""
    if type(duration) is not int or duration < 0 or limit < 1:
        return
    entry = (duration, sequence, item)
    if len(heap) < limit:
        heapq.heappush(heap, entry)
    elif entry > heap[0]:
        heapq.heapreplace(heap, entry)


def _close_hold(active, end_elapsed, top_holds, reason_totals, top, *, sequence=0):
    if active is None or type(end_elapsed) is not int:
        return None
    duration = max(0, end_elapsed - active['start_elapsed'])
    item = {
        'start_elapsed': active['start_elapsed'],
        'end_elapsed': end_elapsed,
        'duration_ms': duration,
        'reason': active['reason'],
        'segment': active.get('segment'),
    }
    _push_top(top_holds, duration, item, top, sequence)
    totals = reason_totals.setdefault(active['reason'], {'total_ms': 0, 'count': 0})
    totals['total_ms'] += duration
    totals['count'] += 1
    return None


def scan_trace(spool_dir, segments, *, top=TOP_DEFAULT, gap_ms=GAP_MS_DEFAULT):
    """One bounded pass over the trace, keeping only bounded aggregates.

    ``segments`` are already split at measured chapter boundaries, but the
    report needs one aggregate in addition to the per-segment skeletons: long
    hold intervals, observation gaps and decision frequencies.  Iterating the
    trace once keeps the input read-only and avoids materializing the log.
    """
    stats = {
        'observations': 0,
        'holds': [],
        'hold_reasons': {},
        'gaps': [],
        'decisions': Counter(),
        'decisions_by_segment': {},
        'decision_ms': Counter(),
        'decision_ms_by_segment': {},
        'phase_ms': Counter(),
        'months': [],
        'battles': None,
        'bot_versions': [],
        'chart_editions': [],
    }
    if not spool_dir.is_dir() or spool_dir.is_symlink():
        return stats

    holds_heap = []
    gaps_heap = []
    reason_totals = {}
    active_hold = None
    previous_valid_elapsed = None
    latest_valid_elapsed = None
    previous_phase_elapsed = None
    previous_phase = None
    previous_decision_elapsed = None
    previous_decision_names = []
    battle_min = None
    battle_max = None
    top_sequence = 0

    for row in report_segments._iter_trace(spool_dir):
        top_sequence += 1
        stats['observations'] += 1
        elapsed = _int(row.get('elapsed_ms'))
        decisions = row.get('decisions')
        names = []
        if isinstance(decisions, list):
            for decision in decisions:
                if isinstance(decision, str) and decision.strip():
                    name = decision.strip()
                    if name not in names:
                        names.append(name)
        reversed_time = (elapsed is not None and previous_valid_elapsed is not None
                         and elapsed < previous_valid_elapsed)

        if reversed_time:
            if (active_hold is not None
                    and previous_valid_elapsed > active_hold['start_elapsed']):
                active_hold = _close_hold(active_hold, previous_valid_elapsed,
                                          holds_heap, reason_totals, top,
                                          sequence=top_sequence)
            else:
                active_hold = None
            # A backwards timestamp ends the monotonic observation chain.  It
            # also becomes the new baseline: without this reset a later row is
            # incorrectly measured from the pre-reversal clock value.
            previous_valid_elapsed = elapsed
            latest_valid_elapsed = elapsed
            # The reversed row itself is the first row of the new monotonic
            # chain.  Keep its phase as the baseline so the next row's phase
            # duration is not silently dropped.
            previous_phase_elapsed = elapsed
            phase = row.get('phase')
            previous_phase = phase if isinstance(phase, str) and phase else None
            previous_decision_elapsed = elapsed
            previous_decision_names = names

        reason = row.get('hold_reason')
        reason = reason.strip() if isinstance(reason, str) and reason.strip() else None
        if active_hold is not None:
            if reason == active_hold['reason'] and not reversed_time:
                if elapsed is not None:
                    active_hold['last_elapsed'] = elapsed
            else:
                if (elapsed is None
                        and active_hold['last_elapsed'] == active_hold['start_elapsed']):
                    # A reason change/clear on an untimed row cannot establish
                    # an end time.  Do not record that unknown end as a false
                    # measured zero-length hold.  If a later timed row already
                    # advanced ``last_elapsed``, that measured endpoint is used.
                    active_hold = None
                else:
                    close_at = elapsed if elapsed is not None else active_hold['last_elapsed']
                    active_hold = _close_hold(active_hold, close_at,
                                              holds_heap, reason_totals, top,
                                              sequence=top_sequence)
        if active_hold is None and reason is not None and elapsed is not None:
            active_hold = {'reason': reason, 'start_elapsed': elapsed,
                           'last_elapsed': elapsed,
                           'segment': _segment_for_elapsed(segments, elapsed)}

        if elapsed is not None and not reversed_time:
            if (previous_valid_elapsed is not None
                    and elapsed >= previous_valid_elapsed):
                gap = elapsed - previous_valid_elapsed
                if gap > gap_ms:
                    item = {'start_elapsed': previous_valid_elapsed,
                            'end_elapsed': elapsed,
                            'duration_ms': gap,
                            'segment': _segment_for_elapsed(
                                segments, previous_valid_elapsed)}
                    _push_top(gaps_heap, gap, item, top, top_sequence)
            previous_valid_elapsed = elapsed
            latest_valid_elapsed = elapsed

            if previous_phase_elapsed is not None and elapsed >= previous_phase_elapsed:
                duration = elapsed - previous_phase_elapsed
                if duration > 0:
                    phase = previous_phase if previous_phase else 'unknown'
                    stats['phase_ms'][phase] += duration
            previous_phase_elapsed = elapsed
            phase = row.get('phase')
            previous_phase = phase if isinstance(phase, str) and phase else None
            if (previous_decision_elapsed is not None
                    and elapsed >= previous_decision_elapsed
                    and previous_decision_names):
                duration = elapsed - previous_decision_elapsed
                if duration > 0:
                    key = (_segment_for_elapsed(
                        segments, previous_decision_elapsed) or '全体')
                    per_segment = stats['decision_ms_by_segment'].setdefault(
                        key, Counter())
                    share, remainder = divmod(
                        duration, len(previous_decision_names))
                    for index, name in enumerate(previous_decision_names):
                        amount = share + (1 if index < remainder else 0)
                        if amount <= 0:
                            continue
                        stats['decision_ms'][name] += amount
                        per_segment[name] += amount
            previous_decision_elapsed = elapsed
            previous_decision_names = names

        if names:
            key = _segment_for_elapsed(segments, elapsed)
            key = key if key is not None else '全体'
            per_segment = stats['decisions_by_segment'].setdefault(key, Counter())
            for name in names:
                stats['decisions'][name] += 1
                per_segment[name] += 1

        month = row.get('month')
        if isinstance(month, str) and month and month not in stats['months']:
            stats['months'].append(month)
        bot = row.get('bot_version')
        if isinstance(bot, str) and bot and bot not in stats['bot_versions']:
            stats['bot_versions'].append(bot)
        chart = row.get('chart_edition')
        if isinstance(chart, str) and chart and chart not in stats['chart_editions']:
            stats['chart_editions'].append(chart)
        battles = _int(row.get('battles_started'))
        if battles is not None:
            battle_min = battles if battle_min is None else min(battle_min, battles)
            battle_max = battles if battle_max is None else max(battle_max, battles)

    if active_hold is not None:
        close_at = latest_valid_elapsed
        if close_at is None:
            close_at = active_hold['last_elapsed']
        if type(close_at) is int and close_at > active_hold['start_elapsed']:
            _close_hold(active_hold, close_at, holds_heap, reason_totals, top,
                        sequence=top_sequence)

    stats['holds'] = sorted((entry[2] for entry in holds_heap),
                            key=lambda item: item['duration_ms'], reverse=True)
    stats['gaps'] = sorted((entry[2] for entry in gaps_heap),
                           key=lambda item: item['duration_ms'], reverse=True)
    stats['hold_reasons'] = reason_totals
    if battle_min is not None and battle_max is not None:
        stats['battles'] = max(0, battle_max - battle_min)
    return stats


def _phase_top(phase_ms, count=3, segment_ms=None):
    if not isinstance(phase_ms, dict):
        return '—'
    items = [(name, value) for name, value in phase_ms.items()
             if isinstance(name, str) and type(value) is int and value > 0]
    if not items:
        return '—'
    measured_total = sum(value for _name, value in items)
    total = segment_ms if type(segment_ms) is int and segment_ms > 0 else measured_total
    items.sort(key=lambda item: (-item[1], item[0]))
    parts = []
    for name, value in items[:count]:
        pct = (value * 100.0 / total) if total else 0.0
        parts.append(f'{name} {format_ms(value)} ({pct:.1f}%)')
    if type(segment_ms) is int and segment_ms > 0 and measured_total > segment_ms:
        parts.append('⚠ 合計超過')
    return '<br>'.join(parts)


def _segment_label(segment):
    key = _segment_key(segment)
    if key is None:
        return '不明'
    start, end = key
    if end > start:
        return f'{start + 1}–{end + 1}話 結合'
    return f'{start + 1}話'


def _dropped_positive(dropped):
    if not isinstance(dropped, dict) or not dropped:
        return False
    if dropped.get('over_cap') is True:
        return True
    types = dropped.get('types')
    if isinstance(types, dict):
        for value in types.values():
            if not isinstance(value, dict):
                continue
            files = value.get('files') if type(value.get('files')) is int else 0
            size = value.get('bytes') if type(value.get('bytes')) is int else 0
            if files > 0 or size > 0:
                return True
    return False


def _dropped_lines(dropped):
    lines = ['', '> ⚠ トレースまたはログが欠けている（spool 上限で捨てた量）', '']
    types = dropped.get('types') if isinstance(dropped.get('types'), dict) else {}
    lines.append('| 種別 | ファイル数 | バイト数 |')
    lines.append('|---|---:|---:|')
    any_row = False
    for name in sorted(types):
        value = types[name]
        if not isinstance(value, dict):
            continue
        files = value.get('files') if type(value.get('files')) is int else 0
        size = value.get('bytes') if type(value.get('bytes')) is int else 0
        if files or size:
            any_row = True
            lines.append(f'| {_escape(name)} | {files} | {size} |')
    if not any_row:
        lines.append('| 不明 | — | — |')
    lines.append('')
    return lines


def _effective_bot_versions(item):
    scan_versions = item.scan['bot_versions'] if item.scan else []
    return item.overview.get('bot_versions') or scan_versions


def _effective_chart_editions(item):
    scan_charts = item.scan['chart_editions'] if item.scan else []
    return item.overview.get('chart_editions') or scan_charts


def _overview_lines(item, heading='## 概要'):
    overview = item.overview
    scanned_observations = item.scan['observations'] if item.scan else 0
    documented_observations = _int(overview.get('trace_observations'))
    observations = (documented_observations if documented_observations is not None
                    else scanned_observations)
    lines = [heading, '']
    bot_versions = _effective_bot_versions(item)
    chart_editions = _effective_chart_editions(item)
    rows = [
        ('attempt_no', overview.get('attempt_no')),
        ('attempt_id', overview.get('attempt_id')),
        ('result', item.result),
        ('dnf_reason', overview.get('dnf_reason')),
        ('total_ms', format_ms(_int(overview.get('total_ms')))),
        ('env', _text(overview.get('env')) or MISSING),
        ('bot_versions', _list_text(bot_versions)),
        ('chart_editions', _list_text(chart_editions)),
        ('docich_commit', _text(overview.get('docich_commit')) or MISSING),
        ('pb_updated', _bool_text(overview.get('pb_updated'))),
        ('trace_observations', observations),
    ]
    for key, value in rows:
        if type(value) is int:
            rendered = str(value)
        elif value is None:
            rendered = MISSING
        else:
            rendered = str(value)
        lines.append(f'- `{key}`: {_escape(rendered)}')
    lines.append('')
    if _dropped_positive(item.dropped):
        lines.extend(_dropped_lines(item.dropped))
    return lines


def _unmeasured_reason(measurement):
    """Why the log measurements are missing, or ``None`` when they are there."""
    if not isinstance(measurement, dict):
        return OLD_SEGMENTS_REASON
    status = measurement.get('logs')
    if status == 'ok':
        return None
    if isinstance(status, str):
        return UNMEASURED_REASONS.get(status, UNKNOWN_REASON)
    return UNKNOWN_REASON


def _count_text(value):
    return str(value) if type(value) is int else MISSING


def _segments_table_lines(segments, measurement):
    lines = ['## 区間表', '']
    lines.append('| 区間 | 区間タイム | 累計 | 判定 | 根拠 | 戦闘数 | ゲーム内月数 | 観測数 | phase 別上位3 | 出撃 | 出撃失敗 | 保留 | 停滞 | LLM待ち |')
    lines.append('|---|---:|---:|---|---|---:|---:|---:|---|---:|---:|---:|---:|---:|')
    for segment in segments:
        source = _text(segment.get('source'))
        if source == 'fallback':
            source = 'fallback（フォールバック）'
        elif source is None:
            source = MISSING
        months = segment.get('months')
        month_count = len(months) if isinstance(months, list) and months else None
        battles = _int(segment.get('battles'))
        observations = _int(segment.get('observations'))
        row = [
            _segment_label(segment),
            format_ms(_int(segment.get('segment_ms'))),
            format_ms(_int(segment.get('cumulative_ms'))),
            _text(segment.get('verdict')) or MISSING,
            source,
            str(battles) if battles is not None else MISSING,
            str(month_count) if month_count is not None else MISSING,
            str(observations) if observations is not None else MISSING,
            _phase_top(segment.get('phase_ms'), segment_ms=_int(segment.get('segment_ms'))),
            _count_text(segment.get('sorties')),
            _count_text(segment.get('sortie_failures')),
            format_ms(_int(segment.get('hold_ms'))),
            format_ms(_int(segment.get('stall_ms'))),
            format_ms(_int(segment.get('llm_wait_ms'))),
        ]
        lines.append('| ' + ' | '.join(_escape(value) for value in row) + ' |')
    lines.append('')
    reason = _unmeasured_reason(measurement)
    if reason is not None:
        lines.append(f'出撃・出撃失敗・保留・停滞は未計測: {reason}。')
        lines.append('')
    lines.append('注: 表内の `—（未計測）` は 0 ではなく、トレースや計測データに値がないことを示す。なお `segments.json` 側の仕様上、DNF 後に最後の確定 split より後ろのトレースが最終確定章の phase・戦闘数・月数・観測数へ含まれることがあり、phase 別の合計が区間タイムを超える場合は `⚠ 合計超過` を付ける。')
    lines.append('')
    return lines


def _holds_lines(scan, top):
    lines = ['### 長い保留', '']
    if not scan['holds']:
        lines.append('該当なし。')
        lines.append('')
    else:
        lines.append('| 区間 | 開始経過 | 長さ | 理由 |')
        lines.append('|---|---:|---:|---|')
        for item in scan['holds'][:top]:
            lines.append('| {} | {} | {} | {} |'.format(
                _escape(_segment_key_label(item.get('segment'))),
                format_ms(item['start_elapsed']), format_ms(item['duration_ms']),
                _escape(item['reason'])))
        lines.append('')
        lines.append('| 理由 | 合計時間 | 回数 |')
        lines.append('|---|---:|---:|')
        reasons = sorted(scan['hold_reasons'].items(),
                         key=lambda pair: (-pair[1]['total_ms'], pair[0]))
        for reason, totals in reasons:
            lines.append('| {} | {} | {} |'.format(
                _escape(reason), format_ms(totals['total_ms']), totals['count']))
        lines.append('')
    return lines


def _months_lines(segments):
    lines = ['### 月数の多い章', '']
    rows = []
    for position, segment in enumerate(segments):
        months = segment.get('months')
        if isinstance(months, list) and months:
            rows.append((len(months), _segment_label(segment), position))
    if not rows:
        lines.append('該当なし。')
        lines.append('')
        return lines
    rows.sort(key=lambda item: (-item[0], item[2]))
    lines.append('| 区間 | ゲーム内月数 |')
    lines.append('|---|---:|')
    for count, label, _position in rows:
        lines.append(f'| {_escape(label)} | {count} |')
    lines.append('')
    return lines


def _gaps_lines(scan, top, gap_ms):
    lines = [f'### 観測の抜け（{gap_ms // 1000}秒超）', '']
    if not scan['gaps']:
        lines.append('該当なし。')
        lines.append('')
        return lines
    lines.append('| 区間 | 開始経過 | 抜け長さ |')
    lines.append('|---|---:|---:|')
    for item in scan['gaps'][:top]:
        lines.append('| {} | {} | {} |'.format(
            _escape(_segment_key_label(item.get('segment'))),
            format_ms(item['start_elapsed']), format_ms(item['duration_ms'])))
    lines.append('')
    return lines


def _decision_lines(scan, top):
    lines = ['### 判断名の頻度', '']
    grouped = [(key, counter) for key, counter in scan['decisions_by_segment'].items()
               if counter]
    if not grouped:
        lines.append('該当なし。')
        lines.append('')
        return lines

    lines.append('| 区間 | 判断名 | 出現観測数 |')
    lines.append('|---|---|---:|')
    for key, counter in sorted(grouped, key=_decision_key_order):
        label = _segment_key_label(key)
        # ``--top`` applies inside each segment: a very frequent decision in
        # an early chapter must not hide the dominant decisions later on.
        for name, count in counter.most_common(top):
            lines.append(f'| {_escape(label)} | {_escape(name)} | {count} |')
    lines.append('')
    lines.append('注: 出現観測数は、その判断名を含む観測行の数。trace は観測ごとに判断名を重複排除し最大6件まで記録するため、実際の判断実行回数ではない。')
    lines.append('')
    return lines


def _decision_key_order(item):
    key = item[0]
    if isinstance(key, tuple):
        if len(key) == 2 and key[0] == 'unconfirmed':
            return (1, key[1], 0)
        if len(key) == 2 and key[0] == 'after_final':
            return (1, 99, 0)
        return (0, key[0], key[1])
    if key == '全体':
        return (2, 0, 0)
    return (3, 0, 0)


def _decision_time_lines(scan, top):
    lines = ['### 判断名別の所要時間', '']
    grouped = [(key, counter) for key, counter in
               scan['decision_ms_by_segment'].items()
               if any(duration > 0 for duration in counter.values())]
    if not grouped:
        lines.append('該当なし。')
        lines.append('')
        return lines
    lines.append('| 区間 | 判断名 | 判断後の経過時間 |')
    lines.append('|---|---|---:|')
    for key, counter in sorted(grouped, key=_decision_key_order):
        label = _segment_key_label(key)
        items = sorted(counter.items(),
                       key=lambda pair: (-pair[1], pair[0]))
        for name, duration in items[:top]:
            lines.append(f'| {_escape(label)} | {_escape(name)} | {format_ms(duration)} |')
    lines.append('')
    lines.append('注: その観測で判断した内容の直後から次の観測までの経過時間を、同じ観測の判断名へ等分して帰属させた推定値。1観測に複数の判断がある場合は等分し、判断名のない観測や最終観測より後の時間は含まない。`--top` は区間ごとに適用する。')
    lines.append('')
    return lines


def _fallback_lines(scan):
    lines = ['### トレース全体の集計（区間情報なし）', '']
    lines.append(f'- 観測数: {scan["observations"]}')
    lines.append(f'- 観測した month: {_escape(_list_text(scan["months"]))}')
    battles = scan['battles']
    lines.append(f'- 戦闘数: {battles if battles is not None else MISSING}')
    lines.append(f'- bot_version: {_escape(_list_text(scan["bot_versions"]))}')
    lines.append(f'- chart_edition: {_escape(_list_text(scan["chart_editions"]))}')
    lines.append('')
    lines.append('| phase | 経過時間 |')
    lines.append('|---|---:|')
    if scan['phase_ms']:
        for phase, duration in scan['phase_ms'].most_common():
            lines.append(f'| {_escape(phase)} | {format_ms(duration)} |')
    else:
        lines.append('| — | —（未計測） |')
    lines.append('')
    return lines


def _sortie_failure_lines(item, top):
    lines = ['### 出撃の失敗', '']
    reason = _unmeasured_reason(item.measurement)
    if not item.segments and (reason is None or item.measurement is None):
        reason = '区間情報がない'
    if reason is not None:
        lines.append(f'{MISSING}（{reason}）')
        lines.append('')
        return lines
    rows = []
    for position, segment in enumerate(item.segments):
        failures = _int(segment.get('sortie_failures'))
        if failures:
            rows.append((failures, position, segment))
    if not rows:
        lines.append('該当なし。')
        lines.append('')
        return lines
    rows.sort(key=lambda row: (-row[0], row[1]))
    lines.append('| 区間 | 出撃失敗 | 出撃 |')
    lines.append('|---|---:|---:|')
    for failures, _position, segment in rows[:top]:
        lines.append('| {} | {} | {} |'.format(
            _escape(_segment_label(segment)), failures,
            _count_text(segment.get('sorties'))))
    lines.append('')
    lines.append('注: `order_failed` の記録数。記録を残さず打ち切られた出撃計画は含まない。')
    lines.append('')
    return lines


def _improvement_lines(item, *, top, gap_ms):
    scan = item.scan
    lines = ['## 改善の目星', '']
    lines.extend(_holds_lines(scan, top))
    lines.extend(_months_lines(item.segments))
    lines.extend(_gaps_lines(scan, top, gap_ms))
    lines.extend(_decision_lines(scan, top))
    lines.extend(_sortie_failure_lines(item, top))
    lines.extend(_decision_time_lines(scan, top))
    return lines


def render_single(item, *, top=TOP_DEFAULT, gap_ms=GAP_MS_DEFAULT):
    lines = ['# 半熟英雄スピードラン 試走レポート', '']
    if not item.segments:
        lines.append('**区間情報なし**: `segments.json` が無いか区間が空のため、区間ごとの内訳表は省略し、トレース全体の集計のみを示す。')
        lines.append('')
    lines.extend(_overview_lines(item))
    if item.segments:
        lines.extend(_segments_table_lines(item.segments, item.measurement))
    else:
        lines.extend(_fallback_lines(item.scan))
    lines.extend(_improvement_lines(item, top=top, gap_ms=gap_ms))
    return '\n'.join(lines).rstrip() + '\n'


def _version_diff_lines(a, b):
    lines = []
    a_versions = set(_effective_bot_versions(a))
    b_versions = set(_effective_bot_versions(b))
    only_a = sorted(a_versions - b_versions)
    only_b = sorted(b_versions - a_versions)
    if only_a or only_b:
        lines.append('### bot_versions の差分')
        lines.append('')
        lines.append(f'- 対象のみ: {_escape(", ".join(only_a) if only_a else "—")}')
        lines.append(f'- 比較のみ: {_escape(", ".join(only_b) if only_b else "—")}')
        lines.append('')
    return lines


def _phase_measurement_missing(segment):
    phases = segment.get('phase_ms') if isinstance(segment.get('phase_ms'), dict) else {}
    if phases:
        return False
    observations = _int(segment.get('observations'))
    return observations is None or observations == 0


def _phase_diff_top(segment_a, segment_b):
    if _phase_measurement_missing(segment_a) or _phase_measurement_missing(segment_b):
        return MISSING
    phases_a = segment_a.get('phase_ms') if isinstance(segment_a.get('phase_ms'), dict) else {}
    phases_b = segment_b.get('phase_ms') if isinstance(segment_b.get('phase_ms'), dict) else {}
    rows = []
    # A phase present on only one side is a real zero on the other side once
    # both sides were observed.  Using the union prevents a long battle/field
    # difference from disappearing just because the key is absent in one map.
    for phase in sorted(set(phases_a) | set(phases_b)):
        value_a = phases_a.get(phase)
        value_b = phases_b.get(phase)
        value_a = value_a if type(value_a) is int else 0
        value_b = value_b if type(value_b) is int else 0
        diff = value_a - value_b
        if diff:
            rows.append((abs(diff), phase, diff))
    if not rows:
        return '—'
    rows.sort(key=lambda row: (-row[0], row[1]))
    return '<br>'.join(_escape(f'{phase} {format_diff_ms(diff)}')
                       for _abs, phase, diff in rows[:3])


#: ``(segment field, column title, is a duration)`` for the log measurements.
_MEASURED_COLUMNS = (
    ('sorties', '出撃の差', False),
    ('sortie_failures', '出撃失敗の差', False),
    ('hold_ms', '保留の差', True),
    ('stall_ms', '停滞の差', True),
)


def _measured_diffs(segment_a, segment_b):
    diffs = []
    for field, _title, duration in _MEASURED_COLUMNS:
        value_a = _int(segment_a.get(field))
        value_b = _int(segment_b.get(field))
        if value_a is None or value_b is None:
            diffs.append(MISSING)
        elif duration:
            diffs.append(format_diff_ms(value_a - value_b))
        else:
            diffs.append(f'{value_a - value_b:+d}')
    return diffs


def _comparison_segment_rows(a, b):
    map_a = {_segment_key(segment): segment for segment in a.segments
             if _segment_key(segment) is not None}
    map_b = {_segment_key(segment): segment for segment in b.segments
             if _segment_key(segment) is not None}
    starts_a = {key[0]: key for key in map_a}
    starts_b = {key[0]: key for key in map_b}
    rows = []
    for start in sorted(set(starts_a) | set(starts_b)):
        key_a = starts_a.get(start)
        key_b = starts_b.get(start)
        if key_a is None or key_b is None:
            present_key = key_a if key_a is not None else key_b
            present = map_a[present_key] if key_a is not None else map_b[present_key]
            rows.append({
                'label': _segment_label(present),
                'a': format_ms(_int(present.get('segment_ms'))) if key_a is not None else MISSING,
                'b': format_ms(_int(present.get('segment_ms'))) if key_b is not None else MISSING,
                'diff': '片方のみ（比較不能）',
                'phase': '—',
                'battles': MISSING,
                'months': MISSING,
                'measured': [MISSING] * len(_MEASURED_COLUMNS),
            })
            continue
        segment_a = map_a[key_a]
        segment_b = map_b[key_b]
        if key_a != key_b:
            rows.append({
                'label': f'{start + 1}話',
                'a': format_ms(_int(segment_a.get('segment_ms'))),
                'b': format_ms(_int(segment_b.get('segment_ms'))),
                'diff': '比較不能（結合範囲が食い違う）',
                'phase': '—',
                'battles': MISSING,
                'months': MISSING,
                'measured': [MISSING] * len(_MEASURED_COLUMNS),
            })
            continue
        ms_a = _int(segment_a.get('segment_ms'))
        ms_b = _int(segment_b.get('segment_ms'))
        diff = ms_a - ms_b if ms_a is not None and ms_b is not None else None
        battles_a = _int(segment_a.get('battles'))
        battles_b = _int(segment_b.get('battles'))
        battle_diff = battles_a - battles_b if battles_a is not None and battles_b is not None else None
        months_a = segment_a.get('months')
        months_b = segment_b.get('months')
        month_diff = (len(months_a) - len(months_b)
                      if isinstance(months_a, list) and months_a
                      and isinstance(months_b, list) and months_b else None)
        rows.append({
            'label': _segment_label(segment_a),
            'a': format_ms(ms_a),
            'b': format_ms(ms_b),
            'diff': format_diff_ms(diff),
            'phase': _phase_diff_top(segment_a, segment_b),
            'battles': f'{battle_diff:+d}' if battle_diff is not None else MISSING,
            'months': f'{month_diff:+d}' if month_diff is not None else MISSING,
            'measured': _measured_diffs(segment_a, segment_b),
        })
    return rows


def render_compare(a, b, *, top=TOP_DEFAULT, gap_ms=GAP_MS_DEFAULT):
    lines = ['# 半熟英雄スピードラン 試走比較レポート', '']
    lines.append('差は **差 (対象 - 比較)**。`+` は対象のほうが遅い、`-` は対象のほうが速い。')
    lines.append('')
    env_a = _text(a.overview.get('env'))
    env_b = _text(b.overview.get('env'))
    if env_a and env_b and env_a != env_b:
        lines.append(f'> ⚠ 比較不能（環境が違う: A={_escape(env_a)}, B={_escape(env_b)}）')
        lines.append('')
    elif bool(env_a) != bool(env_b):
        lines.append(f'> ⚠ 片方の環境が未計測（A={_escape(env_a or MISSING)}, B={_escape(env_b or MISSING)}）')
        lines.append('')
    charts_a = set(_effective_chart_editions(a))
    charts_b = set(_effective_chart_editions(b))
    if (charts_a or charts_b) and charts_a != charts_b:
        lines.append('> ⚠ chart_editions が異なるため、区間差はチャート差の影響を受ける。')
        lines.append('')

    lines.append('## 比較概要')
    lines.append('')
    lines.append('| 項目 | 対象 A | 比較 B |')
    lines.append('|---|---|---|')
    for label, getter in [
        ('attempt_id', lambda item: item.attempt_id),
        ('attempt_no', lambda item: item.overview.get('attempt_no')),
        ('result', lambda item: item.result),
        ('env', lambda item: _text(item.overview.get('env')) or MISSING),
        ('bot_versions', lambda item: _list_text(_effective_bot_versions(item))),
        ('chart_editions', lambda item: _list_text(_effective_chart_editions(item))),
        ('docich_commit', lambda item: _text(item.overview.get('docich_commit')) or MISSING),
    ]:
        lines.append(f'| {label} | {_escape(str(getter(a) if getter(a) is not None else MISSING))} | {_escape(str(getter(b) if getter(b) is not None else MISSING))} |')
    lines.append('')
    if _dropped_positive(a.dropped) or _dropped_positive(b.dropped):
        lines.append('> ⚠ 少なくとも一方でトレースまたはログが欠けている（spool 上限で捨てた量）。')
        lines.append('')
    lines.extend(_version_diff_lines(a, b))

    lines.append('## 合計タイムの差')
    lines.append('')
    total_a = _int(a.overview.get('total_ms'))
    total_b = _int(b.overview.get('total_ms'))
    if a.result == ENDED_FINISHED and b.result == ENDED_FINISHED and total_a is not None and total_b is not None:
        total_diff = format_diff_ms(total_a - total_b)
    else:
        total_diff = MISSING
    lines.append('| 対象 A | 比較 B | 差 (対象 - 比較) |')
    lines.append('|---:|---:|---:|')
    lines.append(f'| {format_ms(total_a)} | {format_ms(total_b)} | {total_diff} |')
    lines.append('')

    lines.append('## 区間ごとの差')
    lines.append('')
    rows = _comparison_segment_rows(a, b)
    if not rows:
        lines.append('区間情報がないため比較不能。')
        lines.append('')
    else:
        titles = ' | '.join(title for _field, title, _duration in _MEASURED_COLUMNS)
        lines.append(f'| 区間 | 対象 A | 比較 B | 差 (対象 - 比較) | phase 別差の上位3 | 戦闘数の差 | 月数の差 | {titles} |')
        lines.append('|---|---:|---:|---:|---|---:|---:|' + '---:|' * len(_MEASURED_COLUMNS))
        for row in rows:
            cells = [
                _escape(row['label']), _escape(row['a']), _escape(row['b']),
                _escape(row['diff']), row['phase'], _escape(row['battles']),
                _escape(row['months']),
            ] + [_escape(value) for value in row['measured']]
            lines.append('| ' + ' | '.join(cells) + ' |')
        lines.append('')
        for label, item in (('対象 A', a), ('比較 B', b)):
            reason = _unmeasured_reason(item.measurement)
            if reason is not None:
                lines.append(f'{label} の出撃・出撃失敗・保留・停滞は未計測: {reason}。')
                lines.append('')
        lines.append('注: 差は両方に同じ `(index, end_index)` を持つ区間だけで計算する。片方にしかない区間は `片方のみ（比較不能）`、片方でも未計測なら `—（未計測）`。')
        lines.append('')

    for label, item in (('対象 A', a), ('比較 B', b)):
        lines.append(f'## {label} の概要と改善の目星')
        lines.append('')
        if not item.segments:
            lines.append('**区間情報なし**。')
            lines.append('')
        lines.extend(_overview_lines(item, heading=f'### {label} 概要'))
        lines.extend(_improvement_lines(item, top=top, gap_ms=gap_ms))
    return '\n'.join(lines).rstrip() + '\n'


def _build_parser():
    parser = _Parser(
        prog='python3 -m docich.hanjuku_speedrun.rta.report',
        description='Offline hanjuku-speedrun attempt report')
    parser.add_argument('--attempt', required=True)
    parser.add_argument('--compare')
    parser.add_argument('--data-dir')
    parser.add_argument('--bundle')
    parser.add_argument('--compare-bundle')
    parser.add_argument('--output')
    parser.add_argument('--top', type=int, default=TOP_DEFAULT)
    parser.add_argument('--gap-ms', type=int, default=GAP_MS_DEFAULT)
    return parser


def _validate_args(args):
    if args.data_dir and args.bundle:
        raise ReportError('data_dir_and_bundle_are_mutually_exclusive', 2)
    if args.compare_bundle and not args.compare:
        raise ReportError('compare_bundle_requires_compare', 2)
    if args.compare_bundle and (args.data_dir or not args.bundle):
        raise ReportError('compare_bundle_requires_bundle_mode', 2)
    if args.bundle and args.compare and not args.compare_bundle:
        raise ReportError('compare_bundle_required', 2)
    if type(args.top) is not int or args.top < 1:
        raise ReportError('invalid_top', 2)
    if type(args.gap_ms) is not int or args.gap_ms < 1:
        raise ReportError('invalid_gap_ms', 2)
    args.attempt = _valid_attempt_id(args.attempt)
    if args.compare is not None:
        args.compare = _valid_attempt_id(args.compare)


def _lexical_absolute(path):
    """Absolute, dot-normalized path without resolving symlinks."""
    return Path(os.path.abspath(os.fspath(Path(path).expanduser())))


def _case_insensitive_key(path):
    # ``os.path.normcase`` is identity on POSIX, while APFS is commonly
    # case-insensitive.  Casefold both sides as a conservative filesystem
    # comparison: a false positive only rejects an output location, it never
    # exposes or overwrites attempt data.
    return os.path.normcase(os.fspath(path)).casefold()


def _inside_case_insensitive(path, parent):
    path = os.path.normpath(_case_insensitive_key(path))
    parent = os.path.normpath(_case_insensitive_key(parent))
    if path == parent:
        return True
    if parent == os.sep:
        return path.startswith(os.sep)
    return path.startswith(parent.rstrip(os.sep) + os.sep)


def _check_output_path(value, roots):
    if value is None:
        return None
    lexical_output = _lexical_absolute(value)
    output = Path(value).expanduser().resolve(strict=False)
    for root_spec in roots:
        if isinstance(root_spec, tuple):
            root, code = root_spec
        else:
            root, code = root_spec, 'output_inside_attempt_directory'
        lexical_root = _lexical_absolute(root)
        resolved_root = Path(root).expanduser().resolve(strict=False)
        # Reject both the lexical form (even when it is a symlink pointing
        # away) and the resolved form (when a parent symlink points into the
        # protected tree).  Case-folded comparisons cover case-insensitive
        # filesystems such as the common APFS configuration.
        if (_inside_case_insensitive(lexical_output, lexical_root)
                or _inside_case_insensitive(output, resolved_root)):
            raise ReportError(code, 2)
    return output


def _check_data_dir_safe(data_dir):
    if (Path(data_dir) / spool.ATTEMPTS_DIR).is_symlink():
        raise ReportError('unsafe_attempts_directory', 2)


def _load_inputs(args):
    if args.bundle:
        target_root = Path(args.bundle).expanduser()
        target_data_dir = None
    else:
        data_dir = archive.data_dir(args.data_dir)
        _check_data_dir_safe(data_dir)
        target_root = spool.attempt_dir_in(data_dir, args.attempt)
        target_data_dir = data_dir
    target = _load_attempt(args.attempt, target_root, data_dir=target_data_dir)

    comparison = None
    if args.compare:
        if args.bundle:
            compare_root = Path(args.compare_bundle).expanduser()
            compare_data_dir = None
        else:
            compare_root = spool.attempt_dir_in(data_dir, args.compare)
            compare_data_dir = data_dir
        comparison = _load_attempt(args.compare, compare_root,
                                   data_dir=compare_data_dir)
    return target, comparison


def run(argv=None):
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
        _validate_args(args)
        target, comparison = _load_inputs(args)
        roots = [(target.root, 'output_inside_attempt_directory')]
        if target.root.parent.name == spool.ATTEMPTS_DIR:
            roots.append((target.root.parent.parent, 'output_inside_data_directory'))
        if comparison is not None:
            roots.append((comparison.root, 'output_inside_attempt_directory'))
            if comparison.root.parent.name == spool.ATTEMPTS_DIR:
                roots.append((comparison.root.parent.parent, 'output_inside_data_directory'))
        if target.data_dir is not None:
            # In data-dir mode the shared timer/history and every other
            # attempt are production records.  The report may only write
            # outside that whole data directory, not merely outside the
            # selected attempt directory.
            roots.append((target.data_dir, 'output_inside_data_directory'))
        output = _check_output_path(args.output, roots)

        target.scan = scan_trace(target.spool_dir, target.segments,
                                 top=args.top, gap_ms=args.gap_ms)
        if comparison is not None:
            comparison.scan = scan_trace(comparison.spool_dir, comparison.segments,
                                         top=args.top, gap_ms=args.gap_ms)
        if comparison is None:
            markdown = render_single(target, top=args.top, gap_ms=args.gap_ms)
        else:
            markdown = render_compare(target, comparison,
                                      top=args.top, gap_ms=args.gap_ms)
        if output is None:
            sys.stdout.write(markdown)
        else:
            try:
                output.write_text(markdown, encoding='utf-8')
            except OSError:
                raise ReportError('output_not_writable', 2) from None
        return 0
    except ReportError as exc:
        print(f'error: {exc.code}', file=sys.stderr)
        return exc.status
    except (OSError, ValueError):
        print('error: input_not_readable', file=sys.stderr)
        return 1
    except Exception:
        # The report is an operator-facing CLI: contract failures are fixed
        # short messages, never a traceback with local paths or data contents.
        print('error: internal', file=sys.stderr)
        return 1


def main():
    return run()


if __name__ == '__main__':  # pragma: no cover
    raise SystemExit(main())
