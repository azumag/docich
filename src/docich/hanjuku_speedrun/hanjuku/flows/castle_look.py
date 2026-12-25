"""A look into the castle an army was just sent to (owner 2026-12-25).

After the launch the field cursor is still on the target, so one A opens its
information panel and B closes it. Four generals fit; ↓ scrolls one row. The
next army's cards and general are chosen from that list. A bounded errand: any
screen it does not expect ends it and goes to its real owner.
"""
from __future__ import annotations

import re

from docich.hanjuku_speedrun import hanjuku_chart as chart, hanjuku_reference as reference
from docich.hanjuku_speedrun.hanjuku_egg_reference import HARMLESS_EGG_HOLDERS
from docich.hanjuku_speedrun.hanjuku.decision_log import _record
from docich.hanjuku_speedrun.hanjuku.os_layer.commands import pad
from docich.hanjuku_speedrun.hanjuku.os_layer.readers import CASTLE_STATUS, STATUS_NAMES
from docich.hanjuku_speedrun.hanjuku.os_layer.font import UNKNOWN
from docich.hanjuku_speedrun.hanjuku.state.regions import flow as _flow, plan as _plan
from docich.hanjuku_speedrun.hanjuku.strategy import castle_roster

ROWS = (95, 111, 127, 143)
FRESH_TICKS = 40        # observations a list is trusted before the next army looks again
UNREAD_LIMIT = 4        # observations without the panel (fade included)
PAGE_LIMIT = 6


def arm(mem, order):
    """Book the look when an army leaves for an enemy castle."""
    from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart
    target, chapter = order.get('target'), mem.get('chapter')
    if (not rta_chart.enabled() or not chapter or chapter in rta_chart.FIGHTS
            or order.get('purpose') == 'move' or chart.is_boss_castle(target)
            or target not in chart.castles(chapter) or target in (mem.get('captured') or ())):
        return
    seen = castle_roster.record(mem, target)
    if seen and seen.get('complete') and 0 <= int(mem.get('tick') or 0) - seen['tick'] < FRESH_TICKS:
        return
    _flow(mem)['castle_look'] = {'castle': target, 'stage': 'open', 'unread': 0, 'pages': 0,
                                 'names': [], 'eggs': []}


def _plain(text):
    return text.replace(UNKNOWN, '').replace(' ', '')


# The panel's cells are joined without blanks; ラ ターシュ is written with one.
_SPELLED = {name.replace(' ', ''): name for name in reference.GENERAL_STATS}


def _castle(row, mem, target):
    """The panel's castle; map pixels can hide the end of its name."""
    label = row.span(120, 180).replace(' ', '')
    for name in chart.castles(mem['chapter']):
        shown = STATUS_NAMES.get(name, name).replace(' ', '')
        if label == shown:
            return name
    head = label.split(UNKNOWN)[0]
    return target if len(head) >= 2 and STATUS_NAMES.get(target, target).startswith(head) else None


def read_page(screen, mem, target):
    """(castle, how many generals, the names shown, those with an egg icon) or None."""
    if screen.kind != 'castle_info' or CASTLE_STATUS.search(screen.text):
        return None
    rows = {line.y: line for line in screen.lines}
    if 31 not in rows or 79 not in rows:
        return None
    count = re.fullmatch(r'しょうぐん(\d+)めい', _plain(rows[79].span(120, 216)))
    castle = _castle(rows[31], mem, target)
    if count is None or castle is None:
        return None
    names, eggs = [], []
    for y in ROWS[:int(count[1])]:
        text = rows[y].span(136, 220) if y in rows else ''
        name = _plain(text)
        name = _SPELLED.get(name, name)
        if reference.general_strength(name) is None:
            return None
        names.append(name)
        if UNKNOWN in text and name not in HARMLESS_EGG_HOLDERS:
            eggs.append(name)
    return castle, int(count[1]), names, eggs


def _done(mem, state, castle=None, count=None):
    _flow(mem).pop('castle_look', None)
    if castle is None:
        _record(mem, 'castle_look_missed', target=state['castle'],
                observed_metric={'stage': state['stage'], 'pages': state['pages']},
                reason='出撃先の城の情報を開けない、または読めないため見送る')
        return
    names = state['names']
    castle_roster.store(mem, castle, names, state['eggs'], complete=len(names) == count)
    _record(mem, 'castle_look', target=castle,
            observed_metric={'generals': names, 'eggs': state['eggs'], 'count': count},
            reason='出撃先に合ったままのカーソルで城の情報を開き、守備将軍と卵の有無を読んだ')
    _replan(mem, castle)


def _replan(mem, castle):
    """Orders still waiting for this castle were written before the look: write them anew."""
    region = _plan(mem)
    chart_plan, status = region.get('chart_plan') or {}, region.get('orders') or {}
    if chart_plan.get('source') != 'mechanical':
        return
    waiting = [o['step'] for o in chart_plan.get('orders') or ()
               if o.get('target') == castle and o.get('purpose') != 'move'
               and status.get(o.get('step')) in (None, 'pending')]
    if not waiting:
        return
    region['chart_plan'] = None
    region['active'] = None             # nothing was pressed for it yet
    mem.pop('chart_plan_tick', None)
    _record(mem, 'castle_look_replan', target=castle, observed_metric={'orders': waiting[:8]},
            reason='読んだ守備将軍に合わせて、この城への残りの出撃の将軍と切り札を選び直す')


def step(screen, mem):
    """The errand's inputs, [] while its panel settles, None when it is not its turn."""
    state = _flow(mem).get('castle_look')
    if not isinstance(state, dict):
        return None
    if screen.kind == 'map':
        if state['stage'] == 'open' and not state.get('asked'):
            state['asked'] = True
            return [pad('a')]
        if state['stage'] == 'close':
            _flow(mem).pop('castle_look', None)
            return None
    elif screen.kind == 'castle_info':
        return _panel(screen, mem, state)
    elif screen.kind != 'unknown':
        if state['stage'] == 'open':
            _done(mem, state)
        else:
            _flow(mem).pop('castle_look', None)
        return None
    state['unread'] += 1
    if state['unread'] >= UNREAD_LIMIT:
        if state['stage'] == 'open':
            _done(mem, state)
        else:
            _flow(mem).pop('castle_look', None)
        return None
    return []


def _panel(screen, mem, state):
    if state['stage'] == 'close':
        state['unread'] += 1
        if state['unread'] >= UNREAD_LIMIT:
            _flow(mem).pop('castle_look', None)
            return None                 # the generic stray-panel rule presses B
        return [pad('b')]
    page = read_page(screen, mem, state['castle'])
    if page is None:
        state['unread'] += 1
        if state['unread'] < UNREAD_LIMIT:
            return []                   # the panel is still being drawn
        _done(mem, state)
        return [pad('b')]
    castle, count, names, eggs = page
    state['pages'] += 1
    state['unread'] = 0
    new = [name for name in names if name not in state['names']]
    state['names'] += new
    state['eggs'] += [name for name in eggs if name not in state['eggs']]
    left = count - len(state['names'])
    if left > 0 and state['pages'] < PAGE_LIMIT and (new or state['pages'] < 3):
        return [pad('down') for _ in range(min(left, len(ROWS)))]
    _done(mem, state, castle, count)
    _flow(mem)['castle_look'] = {**state, 'stage': 'close', 'unread': 0}
    return [pad('b')]
