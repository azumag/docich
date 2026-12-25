"""The spoken look back at one finished speedrun (owner 2026-12-26).

Replaces the long celebration of the clear: the time against earlier runs,
where it went, what cost it and what to shorten next. Every number comes from
the split timer, the attempt history and the per-chapter reviews.
"""
from __future__ import annotations

from . import store, timer as timer_mod
from .chapter_review import _history, _time

SEGMENTS = timer_mod.SEGMENT_COUNT


def _ms(value):
    return value if type(value) is int and value > 0 else None


def _segments(row):
    found = [_ms(v) for v in (row.get('segments_ms') or [])][:SEGMENTS]
    return found + [None] * (SEGMENTS - len(found))


def _best_earlier(runtime, attempt_id):
    rows = [row for row in store.load_attempts(runtime) if row.get('attempt_id') != attempt_id
            and row.get('result') == 'finished' and row.get('pb_eligible') is not False
            and _ms(row.get('total_ms'))]
    return min(rows, key=lambda row: row['total_ms'], default=None)


def _against(total, segments, best):
    if best is None:
        return ['通しで走り切ったのはこれが初めてなので、このタイムが次からの目標になります。']
    gap = total - best['total_ms']
    if abs(gap) < 1000:
        return ['これまでの最速とまったく同じタイムです。']
    out = [f'これまでの最速を{_time(-gap)}縮めました。' if gap < 0
           else f'これまでの最速には{_time(gap)}届きませんでした。']
    diffs = [(mine - old, index + 1) for index, (mine, old) in enumerate(zip(segments, _segments(best)))
             if mine and old]
    if diffs:
        (gain, fast), (loss, slow) = min(diffs), max(diffs)
        if gain <= -60_000:
            out.append(f'いちばん縮まったのは第{fast}話で、{_time(-gain)}早くなりました。')
        if loss >= 60_000:
            out.append(f'反対に第{slow}話は{_time(loss)}遅くなりました。')
    return out


def _spent(rows, total):
    """Where the whole run went; only when every chapter was measured."""
    if len(rows) != SEGMENTS or not all(row.get('complete') for row in rows):
        return []
    fight, month = (sum(row[key] for row in rows) for key in ('fight_ms', 'month_ms'))
    rest = total - fight - month
    if rest <= 0:
        return []
    fights = sum(row['fights'] for row in rows)
    out = [f'時間の使い方は、記録した{fights}戦の戦闘が合わせて{_time(fight)}、'
           f'買い物や募集が{_time(month)}、出撃の指示や行軍、イベントなどが{_time(rest)}でした。']
    fought, held = (sum(row['defence'][i] for row in rows) for i in (0, 1))
    lost = sum(count for row in rows for _castle, count in row['lost'])
    if fought:
        text = f'城を守る戦いは{fought}戦して{held}勝'
        out.append(text + (f'。それでも城を延べ{lost}回失い、取り返す手間がかかりました。' if lost else 'でした。'))
    return out


def _next(rows, longest):
    row = next((r for r in rows if r['chapter'] == longest and r.get('complete')), None)
    if row is None:
        return f'次に縮めたいのは、いちばん長かった第{longest}話です。'
    parts = {'戦闘': row['fight_ms'], '買い物や募集': row['month_ms'],
             '出撃の指示や行軍、イベントなど': row['segment_ms'] - row['fight_ms'] - row['month_ms']}
    name = max(parts, key=parts.get)
    return f'次に縮めたいのは第{longest}話です。この章では{name}に{_time(parts[name])}を使っていました。'


def compose(runtime, *, finisher=None):
    """The review of the run this runtime just finished, or None."""
    timer = store.load_timer(runtime)
    if (not timer or timer.get('status') != 'finished'
            or timer.get('runtime_id') != runtime.resolve().name or not _ms(timer.get('total_ms'))):
        return None
    total, segments = timer['total_ms'], _segments(timer)
    out = [f'半熟英雄スピードラン、全{SEGMENTS}話を完走しました。タイムは{_time(total)}です。']
    out += _against(total, segments, _best_earlier(runtime, timer.get('attempt_id')))
    ranked = sorted(((ms, index + 1) for index, ms in enumerate(segments) if ms), reverse=True)
    if len(ranked) >= 4:
        top = ranked[:3]
        names = '、'.join(f'第{chapter}話の{_time(ms)}' for ms, chapter in top)
        out.append(f'時間がかかったのは{names}で、この3つで全体の{round(sum(ms for ms, _ in top) * 100 / total)}%です。')
    rows = {row['chapter']: row for row in _history(runtime) if row.get('attempt_id') == timer.get('attempt_id')}
    rows = [rows[chapter] for chapter in sorted(rows)]
    out += _spent(rows, total)
    if finisher:
        out.append('最後は{}が{}を倒して決着しました。'.format(*finisher))
    if ranked:
        out.append(_next(rows, ranked[0][1]))
    return ''.join(out) + '見てくださった皆さん、ありがとうございました。'
