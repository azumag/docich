"""Offline PB-progress / run-history trend report for hanjuku-speedrun.

Reads only the shared data directory (``attempts.jsonl`` history rows plus
``records.json`` when present) and renders how the record evolved: the PB
progression over finished attempts, recent results, and the per-segment
gold table.  It never writes to the data directory and never repairs it --
a directory fetched with ``archive download-history`` (or a downloaded
attempt bundle's history) is enough input.

PB and gold derivation mirrors :func:`timer.rebuild_records`: the PB comes
from the fastest finished attempt not marked ``pb_eligible: false``, and a
segment gold comes from the fastest confirmed (non-merged) segment time.
When ``records.json`` exists it stays authoritative for the displayed PB
and gold table (it also survives the history file's newest-rows bound);
the progression itself is always recomputed from the history rows.

Output formats: Markdown (default), CSV (one row per attempt, spreadsheet
friendly), and a self-contained HTML page with an inline SVG chart
(finished totals, PB step line, DNF markers).  No external assets.
"""
from __future__ import annotations

import argparse
import csv
import html
import io
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import archive, report_segments, spool, store, timer as timer_mod

SEGMENT_COUNT = timer_mod.SEGMENT_COUNT
RECENT_LIMIT = 10
CHART_WIDTH = 960
CHART_HEIGHT = 360


class TrendError(Exception):
    """A fixed-code trend failure (never contains file contents)."""

    def __init__(self, code, status):
        super().__init__(code)
        self.code = code
        self.status = status


def _int(value, *, minimum=0):
    return value if type(value) is int and value >= minimum else None


def _text(value, limit=160):
    return value[:limit] if isinstance(value, str) and value else None


def format_ms(value):
    """``h:mm:ss.mmm`` for a millisecond duration, ``—`` when unknown."""
    if type(value) is not int or value < 0:
        return '—'
    hours, rem = divmod(value, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    seconds, millis = divmod(rem, 1000)
    return f'{hours}:{minutes:02d}:{seconds:02d}.{millis:03d}'


def format_diff_ms(value):
    if type(value) is not int:
        return '—'
    sign = '+' if value >= 0 else '−'
    return sign + format_ms(abs(value))


def _date_text(ms):
    if type(ms) is not int or ms <= 0:
        return '—'
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime('%Y-%m-%d')


def _iso_text(ms):
    if type(ms) is not int or ms <= 0:
        return ''
    return datetime.fromtimestamp(
        ms / 1000, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _segment_values(row):
    """The 12 segment times of one history row (``None`` = unmeasured)."""
    segments = row.get('segments_ms')
    if isinstance(segments, list):
        return [_int(segments[i]) if i < len(segments) else None
                for i in range(SEGMENT_COUNT)]
    values = [None] * SEGMENT_COUNT
    splits = row.get('splits')
    for split in splits if isinstance(splits, list) else ():
        if not isinstance(split, dict) or split.get('merged') is True:
            continue
        index = _int(split.get('index'))
        if index is not None and index < SEGMENT_COUNT:
            values[index] = _int(split.get('segment_ms'))
    return values


def _load_records(directory):
    """Normalized ``records.json`` or ``{}``; read-only, never repaired."""
    document = spool.read_json(
        Path(directory) / store.RECORDS_FILE, limit=store.MAX_RECORDS_BYTES)
    if (not isinstance(document, dict)
            or document.get('game') not in (None, store.GAME)):
        return {}
    try:
        return timer_mod.normalize_records(document)
    except Exception:
        return {}


def collect(directory):
    """Build the trend statistics document from a data directory."""
    directory = Path(directory)
    rows = report_segments._load_attempts_readonly(directory)
    entries = []
    for row in rows if isinstance(rows, list) else ():
        if not isinstance(row, dict):
            continue
        status = _text(row.get('status')) or _text(row.get('result'))
        if status not in ('finished', 'dnf'):
            continue
        ended = _int(row.get('ended_at_ms')) or _int(row.get('at_ms')) or 0
        entries.append({
            'attempt_id': _text(row.get('attempt_id')),
            'attempt_no': _int(row.get('attempt_no'), minimum=1),
            'status': status,
            'ended_at_ms': ended or None,
            'total_ms': _int(row.get('total_ms')),
            'pb_eligible': row.get('pb_eligible') is not False,
            'bot_version': _text(row.get('bot_version')),
            'chart_edition': _text(row.get('chart_edition')),
            'dnf_reason': _text(row.get('dnf_reason')),
            'segments_ms': _segment_values(row),
        })
    entries.sort(key=lambda e: (
        e['ended_at_ms'] or 0, e['attempt_no'] or 0, e['attempt_id'] or ''))

    # PB progression in chronological order (rebuild_records semantics).
    best = None
    for entry in entries:
        before = best
        entry['best_before_ms'] = before
        entry['is_pb'] = False
        if (entry['status'] == 'finished' and entry['pb_eligible']
                and entry['attempt_id'] and entry['total_ms'] is not None
                and (before is None or entry['total_ms'] < before)):
            entry['is_pb'] = True
            best = entry['total_ms']
        entry['best_ms'] = best

    derived_pb = None
    for entry in entries:
        if entry['is_pb']:
            derived_pb = entry

    # Gold segments: records.json wins when it names any; else derived.
    records = _load_records(directory)
    gold = [None] * SEGMENT_COUNT
    gold_source = 'history'
    raw_gold = records.get('gold_segments')
    if isinstance(raw_gold, list) and any(
            isinstance(item, dict) and _int(item.get('segment_ms')) is not None
            for item in raw_gold):
        gold_source = 'records'
        for index in range(min(SEGMENT_COUNT, len(raw_gold))):
            item = raw_gold[index]
            if isinstance(item, dict):
                gold[index] = {
                    'segment_ms': _int(item.get('segment_ms')),
                    'attempt_id': _text(item.get('attempt_id')),
                }
    else:
        for entry in entries:
            for index, value in enumerate(entry['segments_ms']):
                if value is None:
                    continue
                current = gold[index]
                if current is None or value < current['segment_ms']:
                    gold[index] = {'segment_ms': value,
                                   'attempt_id': entry['attempt_id']}
    gold_ms = [item['segment_ms'] if item else None for item in gold]
    sum_of_best = (sum(gold_ms) if all(v is not None for v in gold_ms)
                   else None)
    record_sum = _int(records.get('sum_of_best_ms'))
    if record_sum is not None:
        sum_of_best = record_sum

    records_pb = records.get('pb') if isinstance(records.get('pb'), dict) else None
    pb = None
    if records_pb and _int(records_pb.get('total_ms')) is not None:
        pb = {
            'attempt_id': _text(records_pb.get('attempt_id')),
            'attempt_no': _int(records_pb.get('attempt_no'), minimum=1),
            'total_ms': _int(records_pb.get('total_ms')),
            'ended_at_ms': _int(records_pb.get('at_ms')),
            'source': 'records',
        }
    elif derived_pb is not None:
        pb = {
            'attempt_id': derived_pb['attempt_id'],
            'attempt_no': derived_pb['attempt_no'],
            'total_ms': derived_pb['total_ms'],
            'ended_at_ms': derived_pb['ended_at_ms'],
            'source': 'history',
        }

    finished = [e for e in entries if e['status'] == 'finished']
    dnf = [e for e in entries if e['status'] == 'dnf']
    return {
        'entries': entries,
        'finished_count': len(finished),
        'dnf_count': len(dnf),
        'pb': pb,
        'pb_progression': [e for e in entries if e['is_pb']],
        'gold': gold,
        'gold_ms': gold_ms,
        'gold_source': gold_source,
        'sum_of_best_ms': sum_of_best,
    }


def _attempt_label(entry):
    return f"#{entry['attempt_no']}" if entry['attempt_no'] else '—'


def _escape(value):
    return html.escape(str(value), quote=True)


def render_markdown(stats):
    entries = stats['entries']
    lines = ['# 半熟英雄スピードラン 成績トレンド', '']
    if not entries:
        lines.append('試走履歴がありません（`attempts.jsonl` が空、または記録がありません）。')
        lines.append('')
        return '\n'.join(lines)
    finished = stats['finished_count']
    dnf = stats['dnf_count']
    rate = f"{finished * 100 // len(entries)}%" if entries else '—'
    lines.append(f'- 試走数: {len(entries)}（完走 {finished} / DNF {dnf}、完走率 {rate}）')
    pb = stats['pb']
    if pb:
        lines.append(
            f"- 現在のPB: **{format_ms(pb['total_ms'])}**"
            f"（{_attempt_label(pb)} {_date_text(pb['ended_at_ms'])}）")
    else:
        lines.append('- 現在のPB: 記録なし（完走記録がありません）')
    first_pb = stats['pb_progression'][0] if stats['pb_progression'] else None
    if first_pb and pb and len(stats['pb_progression']) > 1:
        improvement = first_pb['total_ms'] - pb['total_ms']
        lines.append(
            f"- 初PBからの短縮: {format_diff_ms(-improvement)}"
            f"（初PB {format_ms(first_pb['total_ms'])} → 現在 {format_ms(pb['total_ms'])}）")
    lines.append(f"- 区間ベストの出所: {stats['gold_source']}"
                 "（`records` は records.json、なければ履歴から再計算）")
    lines.append('')

    lines.append('## PB更新の履歴')
    lines.append('')
    if stats['pb_progression']:
        lines.append('| # | 日付 | 合計 | 前PBからの差分 |')
        lines.append('|---|---|---|---|')
        for entry in stats['pb_progression']:
            before = entry['best_before_ms']
            delta = (entry['total_ms'] - before) if before is not None else None
            lines.append(
                f"| {_attempt_label(entry)} | {_date_text(entry['ended_at_ms'])} "
                f"| {format_ms(entry['total_ms'])} | {format_diff_ms(delta)} |")
    else:
        lines.append('PB更新（完走）はまだありません。')
    lines.append('')

    lines.append('## 最近の試走')
    lines.append('')
    lines.append('| # | 日付 | 結果 | 合計 | PB更新 | BOT |')
    lines.append('|---|---|---|---|---|---|')
    for entry in entries[-RECENT_LIMIT:]:
        result = '完走' if entry['status'] == 'finished' else 'DNF'
        note = entry['dnf_reason'] or '' if entry['status'] != 'finished' else ''
        result_text = f'{result} {note}'.strip()
        lines.append(
            f"| {_attempt_label(entry)} | {_date_text(entry['ended_at_ms'])} "
            f"| {result_text} | {format_ms(entry['total_ms'])} "
            f"| {'●' if entry['is_pb'] else ''} | {entry['bot_version'] or '—'} |")
    lines.append('')

    lines.append('## 区間ベスト（ゴールド）')
    lines.append('')
    lines.append('| 区間 | ベスト | 試走 |')
    lines.append('|---|---|---|')
    for index, item in enumerate(stats['gold']):
        if item and item.get('segment_ms') is not None:
            lines.append(
                f"| 第{index + 1}話 | {format_ms(item['segment_ms'])} "
                f"| {item.get('attempt_id') or '—'} |")
        else:
            lines.append(f'| 第{index + 1}話 | — | — |')
    if stats['sum_of_best_ms'] is not None:
        lines.append('')
        lines.append(f"Sum of Best: **{format_ms(stats['sum_of_best_ms'])}**")
    lines.append('')
    return '\n'.join(lines)


def render_csv(stats):
    output = io.StringIO()
    writer = csv.writer(output, lineterminator='\n')
    header = (['attempt_no', 'attempt_id', 'ended_at', 'status', 'total_ms',
               'total', 'pb_updated', 'best_total_ms', 'delta_to_best_ms',
               'bot_version', 'chart_edition', 'dnf_reason']
              + [f'seg{index + 1}_ms' for index in range(SEGMENT_COUNT)])
    writer.writerow(header)
    for entry in stats['entries']:
        before = entry['best_before_ms']
        delta = ''
        if (entry['status'] == 'finished' and entry['pb_eligible']
                and entry['total_ms'] is not None and before is not None):
            delta = entry['total_ms'] - before
        writer.writerow([
            entry['attempt_no'] if entry['attempt_no'] is not None else '',
            entry['attempt_id'] or '',
            _iso_text(entry['ended_at_ms']),
            entry['status'],
            entry['total_ms'] if entry['total_ms'] is not None else '',
            format_ms(entry['total_ms']) if entry['total_ms'] is not None else '',
            'true' if entry['is_pb'] else 'false',
            entry['best_ms'] if entry['best_ms'] is not None else '',
            delta,
            entry['bot_version'] or '',
            entry['chart_edition'] or '',
            entry['dnf_reason'] or '',
            *[value if value is not None else ''
              for value in entry['segments_ms']],
        ])
    return output.getvalue()


def _chart_svg(stats):
    entries = stats['entries']
    finished = [e for e in entries
                if e['status'] == 'finished' and e['total_ms'] is not None
                and e['attempt_no'] is not None]
    if not finished:
        return '<p>完走記録が無いため、グラフは表示できません。</p>'
    width, height = CHART_WIDTH, CHART_HEIGHT
    left, right, top, bottom = 110, 30, 30, 50
    plot_w = width - left - right
    plot_h = height - top - bottom
    all_nos = [e['attempt_no'] for e in entries if e['attempt_no'] is not None]
    x_min, x_max = min(all_nos), max(all_nos)
    if x_max == x_min:
        x_max = x_min + 1
    totals = [e['total_ms'] for e in finished]
    y_min, y_max = min(totals), max(totals)
    # At least a minute of span so a single finished attempt still gets a
    # non-degenerate axis.
    span = max(y_max - y_min, 60_000)
    y_lo = max(0, y_min - span // 10)
    y_hi = y_max + span // 10

    def x_of(number):
        return left + (number - x_min) * plot_w / (x_max - x_min)

    def y_of(total):
        return top + (y_hi - total) * plot_h / (y_hi - y_lo)

    parts = [
        f'<svg viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
        f'role="img" aria-label="PB推移グラフ">',
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff"/>',
    ]
    for step in range(5):
        value = y_lo + (y_hi - y_lo) * step // 4
        y = y_of(value)
        parts.append(
            f'<line x1="{left}" y1="{y:.1f}" x2="{left + plot_w}" y2="{y:.1f}" '
            f'stroke="#e5e7eb"/>')
        parts.append(
            f'<text x="{left - 8}" y="{y + 4:.1f}" text-anchor="end" '
            f'font-size="12" fill="#374151">{_escape(format_ms(value))}</text>')
    baseline = top + plot_h
    parts.append(
        f'<line x1="{left}" y1="{baseline}" x2="{left + plot_w}" '
        f'y2="{baseline}" stroke="#9ca3af"/>')
    for number in {x_min, x_max}:
        parts.append(
            f'<text x="{x_of(number):.1f}" y="{baseline + 20}" '
            f'text-anchor="middle" font-size="12" fill="#374151">'
            f'#{number}</text>')
    # PB step line: best-so-far at every PB-eligible finished attempt.
    pb_points = [(e['attempt_no'], e['best_ms']) for e in entries
                 if e['status'] == 'finished' and e['pb_eligible']
                 and e['best_ms'] is not None and e['attempt_no'] is not None]
    if pb_points:
        points = ' '.join(f'{x_of(no):.1f},{y_of(total):.1f}'
                          for no, total in pb_points)
        parts.append(
            f'<polyline points="{points}" fill="none" stroke="#b45309" '
            f'stroke-width="2"/>')
    for entry in finished:
        x, y = x_of(entry['attempt_no']), y_of(entry['total_ms'])
        fill = '#f59e0b' if entry['is_pb'] else '#3b82f6'
        title = (f"#{entry['attempt_no']} {format_ms(entry['total_ms'])}"
                 f" {'PB更新' if entry['is_pb'] else ''}")
        parts.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4" fill="{fill}">'
            f'<title>{_escape(title)}</title></circle>')
    for entry in entries:
        if entry['status'] != 'dnf' or entry['attempt_no'] is None:
            continue
        x = x_of(entry['attempt_no'])
        parts.append(
            f'<text x="{x:.1f}" y="{baseline + 38}" text-anchor="middle" '
            f'font-size="12" fill="#b91c1c">✕</text>')
    parts.append(
        f'<text x="{left}" y="18" font-size="13" fill="#111827">'
        f'完走合計タイムとPB推移（赤✕はDNF）</text>')
    parts.append('</svg>')
    return '\n'.join(parts)


def render_html(stats):
    rows = []
    for entry in stats['entries'][-15:]:
        result = '完走' if entry['status'] == 'finished' else 'DNF'
        rows.append(
            f"<tr><td>{_escape(_attempt_label(entry))}</td>"
            f"<td>{_escape(_date_text(entry['ended_at_ms']))}</td>"
            f"<td>{_escape(result)}</td>"
            f"<td>{_escape(format_ms(entry['total_ms']))}</td>"
            f"<td>{'●' if entry['is_pb'] else ''}</td>"
            f"<td>{_escape(entry['bot_version'] or '—')}</td></tr>")
    pb = stats['pb']
    pb_text = (f"{format_ms(pb['total_ms'])}（{_attempt_label(pb)}）" if pb
               else '記録なし')
    body_rows = '\n'.join(rows) if rows else '<tr><td colspan="6">試走履歴がありません</td></tr>'
    return (
        '<!DOCTYPE html>\n'
        '<html lang="ja" translate="no">\n'
        '<head><meta charset="utf-8">'
        '<meta name="google" content="notranslate">'
        '<title>半熟英雄スピードラン 成績トレンド</title>'
        '<style>body{font-family:sans-serif;margin:24px;color:#111827}'
        'table{border-collapse:collapse;margin-top:16px}'
        'th,td{border:1px solid #d1d5db;padding:4px 10px;font-size:13px}'
        'th{background:#f3f4f6}</style></head>\n'
        '<body>\n'
        '<h1>半熟英雄スピードラン 成績トレンド</h1>\n'
        f"<p>試走数: {len(stats['entries'])}（完走 {stats['finished_count']} / "
        f"DNF {stats['dnf_count']}）　現在のPB: {_escape(pb_text)}</p>\n"
        f"{_chart_svg(stats)}\n"
        '<table><thead><tr><th>#</th><th>日付</th><th>結果</th><th>合計</th>'
        '<th>PB更新</th><th>BOT</th></tr></thead>\n'
        f'<tbody>{body_rows}</tbody></table>\n'
        '</body>\n</html>\n')


RENDERERS = {
    'md': render_markdown,
    'csv': render_csv,
    'html': render_html,
}


def _check_output_outside_data(output, directory):
    if output is None:
        return None
    resolved_output = Path(output).expanduser().resolve(strict=False)
    resolved_data = Path(directory).expanduser().resolve(strict=False)
    if (resolved_output == resolved_data
            or resolved_data in resolved_output.parents):
        raise TrendError('output_inside_data_directory', 2)
    return resolved_output


def run(argv=None):
    parser = argparse.ArgumentParser(
        prog='python3 -m docich.hanjuku_speedrun.rta.trend',
        description='Offline hanjuku-speedrun PB/history trend report')
    parser.add_argument('--data-dir',
                        help='speedrun data directory or runtime directory')
    parser.add_argument('--format', choices=('md', 'csv', 'html'),
                        default='md')
    parser.add_argument('--output')
    args = parser.parse_args(argv)
    try:
        directory = archive.data_dir(args.data_dir)
        if not directory.is_dir() or os.path.islink(directory):
            raise TrendError('no_data', 1)
        output = _check_output_outside_data(args.output, directory)
        stats = collect(directory)
        rendered = RENDERERS[args.format](stats)
        if output is None:
            sys.stdout.write(rendered)
            if not rendered.endswith('\n'):
                sys.stdout.write('\n')
        else:
            try:
                output.write_text(rendered, encoding='utf-8')
            except OSError:
                raise TrendError('output_not_writable', 2) from None
        return 0
    except TrendError as exc:
        print(f'error: {exc.code}', file=sys.stderr)
        return exc.status
    except (OSError, ValueError):
        print('error: input_not_readable', file=sys.stderr)
        return 1
    except Exception:
        # Operator CLI: fixed short messages only, never a traceback.
        print('error: internal', file=sys.stderr)
        return 1


def main():
    return run()


if __name__ == '__main__':  # pragma: no cover
    raise SystemExit(main())
