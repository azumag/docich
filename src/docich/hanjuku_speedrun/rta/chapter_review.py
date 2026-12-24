"""A spoken look back at each cleared chapter (owner 2026-12-24).

"第4話を通過。区間ベスト更新です。" said nothing about the five hours before it.
Once a split is confirmed, a detached process reads the attempt's own spooled
decision and trace logs, works out where the time went, what went well or badly
and what became faster, and speaks it after the short time line, record or not.

Every point is computed here from measured rows; the model only chooses and
phrases, and its text is checked against the points. Without a usable answer
the points themselves are spoken. Nothing here touches the bot's input.
"""
from __future__ import annotations

import collections
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from . import announce, spool, store

FILE = 'chapter_reviews.json'
SCHEMA = 1
KEEP = 60                       # chapter rows over all attempts
MIN_TEXT, MAX_TEXT = 120, 520
MAX_POINTS = 16
QUICK_WIN_S = 30
FIGHT_CAP_S = 1200
ROW_GAP_MS = 30_000
LOG_SLACK_MS = 240_000          # logs must start this soon after the chapter
GENERATE_S = 90
DELIVER_S = 150
_NEEDLES = ('"battle_start"', '"battle_result"', '"castle_lost_observed"', '"order_launched"',
            '"recruit_join_announced"', '"semantic_stall_observed"')
_MONTH_PHASES = {'month_menu', 'shop'}


def _open(path):
    return gzip.open(path, 'rt', encoding='utf-8', errors='replace') if path.suffix == '.gz' \
        else path.open(encoding='utf-8', errors='replace')


def _rows(paths, needles=()):
    for path in paths:
        try:
            with _open(path) as stream:
                for line in stream:
                    if needles and not any(needle in line for needle in needles):
                        continue
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(row, dict):
                        yield row
        except (OSError, EOFError, ValueError):
            continue


def read_logs(runtime, timer):
    """(decision rows, trace rows) of this attempt, both on the attempt's clock."""
    runtime, spooled = Path(runtime), spool.spool_dir(runtime, timer['attempt_id'])
    started = timer['started_at_ms']
    seen, decisions = set(), []
    for row in _rows([*sorted(spooled.glob('decisions-*.jsonl*')),
                      runtime / 'hanjuku_decisions.previous.jsonl', runtime / 'hanjuku_decisions.jsonl'],
                     _NEEDLES):
        key, at = (row.get('decision_id'), row.get('decision'), row.get('castle')), row.get('at')
        if not row.get('decision') or type(at) not in (int, float) or key in seen:
            continue
        seen.add(key)
        decisions.append((int(at * 1000) - started, row))
    trace = [(row['elapsed_ms'], row.get('phase')) for row in _rows(sorted(spooled.glob('trace*.jsonl*')))
             if type(row.get('elapsed_ms')) is int]
    return sorted(decisions, key=lambda item: item[0]), sorted(trace, key=lambda item: item[0])


def _hp(row, key):
    value = (row.get('observed_metric') or {}).get(key) if isinstance(row.get('observed_metric'), dict) else None
    return value if type(value) is int and 0 <= value <= 9999 else None


def measure(split, decisions, trace):
    """What one confirmed chapter was made of."""
    from docich.hanjuku_speedrun.hanjuku_scene import name
    from docich.hanjuku_speedrun.hanjuku_scene_flow import _boss, _place
    chapter, high = split['index'] + 1, split['cumulative_ms']
    low = high - split['segment_ms']
    rows = [(at, row) for at, row in decisions if low <= at < high]
    out = {'chapter': chapter, 'segment_ms': split['segment_ms'],
           'complete': any(at <= low + LOG_SLACK_MS for at, _phase in trace if at >= low)
           and bool(decisions) and decisions[0][0] <= low + LOG_SLACK_MS}
    fights, opened = [], None
    for at, row in rows:
        ally, enemy = name(row.get('ally')), name(row.get('enemy'))
        if row['decision'] == 'battle_start':
            opened = (at, ally, enemy, _hp(row, 'enemy_hp'))
        elif row['decision'] == 'battle_result' and opened and ally and enemy and opened[1] == ally:
            seconds = (at - opened[0]) / 1000
            if seconds <= FIGHT_CAP_S:
                fights.append({'at': opened[0] - low, 's': seconds, 'ally': ally, 'enemy': enemy,
                               'outcome': row.get('outcome'), 'side': row.get('side'),
                               'before': opened[3], 'left': _hp(row, 'enemy_hp'),
                               'boss': _boss(enemy, chapter)})
            opened = None
    spans = [(low + f['at'], low + f['at'] + f['s'] * 1000) for f in fights]
    month, previous, index = 0, None, 0
    for at, phase in trace:
        if low <= at < high and previous and previous[1] in _MONTH_PHASES and at - previous[0] <= ROW_GAP_MS:
            while index < len(spans) and spans[index][1] < previous[0]:
                index += 1
            if index >= len(spans) or spans[index][0] > previous[0]:
                month += at - previous[0]
        previous = (at, phase)
    plain = [f for f in fights if not f['boss']]
    wins = collections.Counter(f['ally'] for f in plain if f['outcome'] == 'win')
    defence = [f for f in plain if f['side'] == 'defense' and f['outcome'] in {'win', 'loss'}]
    lost = collections.Counter(castle for _at, row in rows if row['decision'] == 'castle_lost_observed'
                               and (castle := _place(row.get('castle'))))
    out.update(
        fights=len(fights), fight_ms=int(sum(f['s'] for f in fights) * 1000), month_ms=month,
        wins=sum(wins.values()), losses=sum(f['outcome'] == 'loss' for f in plain),
        defence=[len(defence), sum(f['outcome'] == 'win' for f in defence)],
        quick=sum(f['outcome'] == 'win' and f['s'] < QUICK_WIN_S for f in plain),
        top=list(wins.most_common(1)[0]) if wins else None,
        longest=max(([int(f['s']), f['ally'], f['enemy']] for f in fights), default=None),
        lost=lost.most_common(6),
        sorties=sum(row['decision'] == 'order_launched' for _at, row in rows),
        hired=sum(row['decision'] == 'recruit_join_announced' for _at, row in rows),
        stalls=sum(row['decision'] == 'semantic_stall_observed' for _at, row in rows),
        bosses=_bosses([f for f in fights if f['boss']]))
    return out


def _bosses(fights):
    """Per boss: first meeting, challenges, and the HP each one really took."""
    found = {}
    for f in fights:
        row = found.setdefault(f['enemy'], {'name': f['enemy'], 'first_ms': int(f['at']), 'tries': []})
        if row['tries'] and f['before'] and row['tries'][-1][2] and f['before'] < row['tries'][-1][2]:
            row['tries'][-1][2] = f['before']      # damage read only at the next opening
        # One digit left is as likely a half-read number as a real value.
        left = 0 if f['outcome'] == 'win' else f['left'] if (f['left'] or 0) >= 10 else None
        row['tries'].append([f['ally'], f['before'], left])
    for row in found.values():
        row['tries'] = row['tries'][-12:]
    return list(found.values())[:5]


def _time(ms):
    minutes, seconds = divmod(max(0, int(ms)) // 1000, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f'{hours}時間{minutes}分' if minutes else f'{hours}時間'
    return f'{minutes}分' if minutes >= 10 else f'{minutes}分{seconds}秒' if minutes else f'{seconds}秒'


def _verdict(row, best_ms):
    head = f"第{row['chapter']}話のタイムは{_time(row['segment_ms'])}"
    if best_ms is None:
        return head + 'で、この章の初めての記録'
    gap = row['segment_ms'] - best_ms
    if abs(gap) < 1000:
        return head + 'で、これまでの最速と同じ'
    return head + (f'で、これまでの最速を{_time(-gap)}縮めた' if gap < 0 else f'で、これまでの最速より{_time(gap)}遅い')


def points(row, *, best_ms=None, before=None, earlier=None):
    """Measured talking points. ``before``: the previous chapter of this run;
    ``earlier``: the fastest earlier review of this same chapter."""
    out = [_verdict(row, best_ms)]
    if not row['complete']:
        return out
    total, fight, month = row['segment_ms'], row['fight_ms'], row['month_ms']
    if row['fights'] and total:
        text = f"時間の内訳: 戦闘が{row['fights']}戦で合計{_time(fight)}"
        if month >= 60_000:
            text += f'、月ごとの買い物や募集が{_time(month)}'
        out.append(text + f'、残りの{_time(total - fight - month)}は出撃の指示や行軍、イベント')
    if row['longest'] and row['longest'][0] >= 90:
        seconds, ally, enemy = row['longest']
        out.append(f'時間のかかった部分: いちばん長い戦いは{ally}対{enemy}で{_time(seconds * 1000)}')
    kings = row['chapter'] == 4
    if row['bosses']:
        first = min(boss['first_ms'] for boss in row['bosses'])
        count = sum(len(boss['tries']) for boss in row['bosses'])
        out.append(f"ボスへの最初の挑戦は章の開始から{_time(first)}後で、記録できた挑戦は{count}回")
    for boss in row['bosses']:
        dealt = [t for t in boss['tries'] if t[1] and t[2] is not None and t[2] < t[1]]
        title = f"{'四季王の' if kings else 'ボスの'}{boss['name']}"
        if dealt:
            best = max(dealt, key=lambda t: t[1] - t[2])
            out.append(f"よかった点: {title}との戦いでは、{best[0]}がHPを{best[1]}から{best[2]}まで削った")
    # The last challenge may have ended it unread, so it never counts as idle.
    idle = sum(bool(t[1]) and t[1] == t[2] for boss in row['bosses'] for t in boss['tries'][:-1])
    if idle >= 2:
        out.append(f'わるかった点: ボスのHPを減らせたと確認できない挑戦が{idle}回あった')
    fought, held = row['defence']
    if fought >= 5:
        label = 'よかった点' if held >= fought * .85 else 'わるかった点'
        out.append(f'{label}: 城を守る戦いは{fought}戦して{held}勝')
    if row['top'] and row['top'][1] >= 4:
        out.append(f"よかった点: いちばん勝ったのは{row['top'][0]}で{row['top'][1]}勝")
    if row['lost']:
        names = '、'.join(castle for castle, _n in row['lost'][:3])
        count = sum(n for _c, n in row['lost'])
        out.append(f"わるかった点: {names}など、城を延べ{count}回失った" if count > 1
                   else f'わるかった点: 城の{names}を1回失った')
    if row['losses'] >= 3:
        out.append(f"わるかった点: ボス戦のほかに{row['losses']}敗した")
    if row['stalls']:
        out.append(f"時間のかかった部分: 同じ画面のまま進まない場面が{row['stalls']}回あった")
    if row['quick'] >= 3:
        out.append(f"短縮できた部分: {QUICK_WIN_S}秒かからずに勝った戦いが{row['quick']}回")
    out += _compared(row, earlier, 'これまでの最速の回', whole=True)
    if before and before['fights'] >= 5 and row['fights'] >= 5:
        mine, last = fight / row['fights'], before['fight_ms'] / before['fights']
        if abs(mine - last) >= 5000:
            label = '短縮できた部分' if mine < last else '時間のかかった部分'
            out.append(f'{label}: 1戦あたりの時間は、前の章の{_time(last)}に対して{_time(mine)}')
    return out[:MAX_POINTS]


def _compared(row, other, label, *, whole):
    if not other or not other.get('complete'):
        return []
    parts = [('戦闘', row['fight_ms'] - other['fight_ms']), ('月ごとの買い物や募集', row['month_ms'] - other['month_ms'])]
    rest = [r['segment_ms'] - r['fight_ms'] - r['month_ms'] for r in (row, other)]
    parts.append(('出撃や行軍、イベント', rest[0] - rest[1]))
    out = []
    faster, slower = min(parts, key=lambda p: p[1]), max(parts, key=lambda p: p[1])
    if faster[1] <= -30_000:
        out.append(f'短縮できた部分: {label}とくらべて、{faster[0]}の時間が{_time(-faster[1])}短い')
    if slower[1] >= 30_000:
        out.append(f'時間のかかった部分: {label}とくらべて、{slower[0]}の時間が{_time(slower[1])}長い')
    return out


def prompt(told):
    return '\n'.join([
        'あなたはSFC「半熟英雄」を自動で攻略するスピードラン配信の解説者です。いまクリアした章を、視聴者と一緒に声で振り返ってください。',
        '## 話し方',
        '- です・ます調の自然な話し言葉で、6〜9文、合わせて250〜420文字。',
        '- タイムの評価から入り、時間の使い方、よかったところ、わるかったところ、短縮できたところを、一つの話としてつなげる。',
        '- 記録が更新できていなくても、何が響いたのかと、次につながる点を話す。',
        '- 数字の読み上げが続かないように、1文の数字は2つまで、全体で10個までに絞る。素材を全部使う必要はない。',
        '- 「よかった点」などの見出しをそのまま読まない。挨拶、前置き、煽りはいらない。',
        '## 守ること',
        '- 素材にない出来事、数字、理由、感想の根拠を作らない。素材にない比較をしない。',
        '- 「死亡」「全滅」「必ず」「確実に」は使わない。',
        '- 「倒した」とは言わず、素材どおり「削った」「勝った」と言う。',
        '- 数字は素材と同じ算用数字と単位で書く。名前は素材どおりに書き、素材にない固有名詞は使わない。',
        'JSONオブジェクトだけを返す: {"text":"振り返り"}',
        '## 素材（すべて記録から計算済み）', *(f'- {text}' for text in told),
    ])


def text_of(output, told):
    """The checked text of one model answer, or None."""
    from docich.hanjuku_speedrun import hanjuku_scene_flow as flow
    raw = output.strip() if isinstance(output, str) else ''
    if raw.startswith('```'):
        raw = raw.strip('`').removeprefix('json').strip()
    try:
        value = json.loads(raw)
    except ValueError:
        return None
    text = value.get('text') if isinstance(value, dict) else None
    if not isinstance(text, str):
        return None
    text = text.replace('\n', '').strip()
    return text if flow.text_valid(text, {'points': told}, low=MIN_TEXT, high=MAX_TEXT) else None


_POLITE = (('削った', '削りました'), ('失った', '失いました'), ('あった', 'ありました'),
           ('した', 'しました'), ('縮めた', '縮めました'), ('遅い', '遅いタイムです'))


def plain(told):
    """The points as they are, when no model answered: still a full review."""
    text = ''
    for point in told:
        line = point.split(': ', 1)[-1]
        for ending, polite in _POLITE:
            if line.endswith(ending):
                line = line[:-len(ending)] + polite + '。'
                break
        else:
            line += 'です。'
        if len(text) + len(line) > 400:
            break
        text += line
    return text


def generate(g, runtime, told):
    from docich.ai_generate import run_prompt
    from docich.hanjuku_speedrun import hanjuku_scene_worker as worker
    agents = worker._direct_agents(g)
    if not agents:
        return None
    result = run_prompt(g, label='CORNER:hanjuku-chapter-review', agents=agents, prompt_text=prompt(told),
                        timeout=GENERATE_S, timeout_sec=float(GENERATE_S), env=worker._scene_env(runtime),
                        validator=lambda output: text_of(output, told) is not None)
    return text_of(result.output, told) if result.returncode == 0 else None


# -- history of reviews, for the comparison ---------------------------------


def _history(runtime):
    value = spool.read_json(store.data_dir(runtime) / FILE)
    rows = value.get('rows') if isinstance(value, dict) else None
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def _best_before(runtime, attempt_id, index, history):
    """The fastest time of this chapter in any other attempt."""
    times = [row['segment_ms'] for row in history
             if row.get('attempt_id') != attempt_id and row.get('chapter') == index + 1]
    for row in store.load_attempts(runtime):
        values = row.get('segments_ms')
        if row.get('attempt_id') != attempt_id and isinstance(values, list) and index < len(values) \
                and type(values[index]) is int and row.get('env') == store.environment():
            times.append(values[index])
    return min(times, default=None)


def build(runtime, timer, index):
    """(points, reviews of every chapter of this attempt) for one split."""
    attempt_id = timer['attempt_id']
    decisions, trace = read_logs(runtime, timer)
    mine = {split['index']: {**measure(split, decisions, trace), 'attempt_id': attempt_id}
            for split in timer['splits'] if split.get('merged') is not True and split['index'] <= index}
    history = _history(runtime)
    same = [row for row in history if row.get('attempt_id') != attempt_id
            and row.get('chapter') == index + 1 and row.get('complete')]
    told = points(mine[index], best_ms=_best_before(runtime, attempt_id, index, history),
                  before=mine.get(index - 1), earlier=min(same, key=lambda r: r['segment_ms'], default=None))
    rows = [row for row in history if row.get('attempt_id') != attempt_id] + list(mine.values())
    return told, rows[-KEEP:]


def review(runtime, index, *, g=None, generate_fn=None, deliver_fn=None, clock=time.time, sleep=time.sleep):
    """Measure, phrase and speak one chapter. Returns a fixed status."""
    runtime = Path(runtime)
    timer = store.load_timer(runtime)
    split = next((s for s in timer.get('splits') or () if s.get('index') == index), None) \
        if isinstance(timer, dict) and timer.get('runtime_id') == runtime.name else None
    if split is None or split.get('merged') is True:
        return 'no_split'
    identity = announce.valid_identity(store.load_run(runtime))
    if identity is None:
        return 'no_identity'
    told, rows = build(runtime, timer, index)
    spool.write_json(store.data_dir(runtime) / FILE, {'schema': SCHEMA, 'rows': rows})
    g = g or announce.config_for_runtime(runtime)
    text = None
    try:
        text = (generate_fn or generate)(g, runtime, told)
    except Exception as exc:
        print(f'rta: chapter review model skipped: {type(exc).__name__}', file=sys.stderr)
    text = text or plain(told)
    item = {'key': f"{timer['attempt_id']}:review:{index}", 'text': text, 'identity': identity}
    status, until = 'delivery_failed', clock() + DELIVER_S
    while clock() < until:
        # The facts do not age; only the hand-over to the audio queue is timed.
        item['at'] = clock()
        try:
            status = (deliver_fn or announce._deliver_item)(runtime, item, g=g, enqueue=None)
        except Exception as exc:
            print(f'rta: chapter review not delivered: {type(exc).__name__}', file=sys.stderr)
            status = 'delivery_failed'
        if status not in {'delivery_failed', 'delivery_timeout', 'skipped:switch_busy'}:
            break
        sleep(10)
    return status


def launch(runtime, timer, split, *, popen=None):
    """Start one detached review per confirmed chapter; never raises."""
    try:
        runtime, index = Path(runtime), split['index']
        if split.get('merged') is True or os.environ.get('DOCICH_HANJUKU_RTA_REVIEW', '1') == '0':
            return False
        marker = runtime / f".rta-review-{timer['attempt_no']}-{index}"
        os.close(os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        source = str(Path(__file__).resolve().parents[3])
        env = {**os.environ, 'DOCICH_ALLOW_REAL_AI': '1',
               'PYTHONPATH': os.pathsep.join(filter(None, [source, os.environ.get('PYTHONPATH')]))}
        with (runtime / 'rta_chapter_review.err').open('wb') as err:
            (popen or subprocess.Popen)(
                [sys.executable, '-m', 'docich.hanjuku_speedrun.rta.chapter_review',
                 '--runtime', str(runtime), '--index', str(index)],
                stdin=subprocess.DEVNULL, stdout=err, stderr=err,
                start_new_session=True, close_fds=True, env=env)
        return True
    except Exception:
        return False


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(prog='rta-chapter-review')
    parser.add_argument('--runtime', type=Path, required=True)
    parser.add_argument('--index', type=int, required=True)
    parser.add_argument('--dry-run', action='store_true', help='print the points and text; speak and write nothing')
    args = parser.parse_args(argv)
    if args.runtime.is_symlink() or args.runtime.parent.name != 'runtimes':
        return 2
    try:
        os.nice(10)              # the bot shares these cores
    except OSError:
        pass
    if args.dry_run:
        told, _rows_ = build(args.runtime, store.load_timer(args.runtime), args.index)
        print('\n'.join(told), plain(told), sep='\n--\n')
        print('--\n', generate(announce.config_for_runtime(args.runtime), args.runtime, told))
        return 0
    print(review(args.runtime, args.index))
    return 0


if __name__ == '__main__':       # pragma: no cover - detached entry point
    raise SystemExit(main())
