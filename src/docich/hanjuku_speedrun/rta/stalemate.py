"""End an attempt whose war has stopped moving (owner 2026-12-23).

The screen keeps changing and inputs keep landing while the same castles are
lost and retaken, so neither stall watchdog can end such an attempt. Progress
is only a stage reached for the first time in its chapter: a new chapter, a new
highest number of castles held at once, the barrier falling, the first meeting
with each form of the boss, every quarter of its HP (lost boss HP stays lost),
a season king beaten and the boss's defeat. Retaking a castle, winning a fight,
money, cards and generals never count. The stages are finite, so an endless
tug of war always reaches the limit.

The bot side (``note``) keeps the stages in a small runtime file; the corner
side (``clock``) counts the played seconds since the last new stage.
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path

FILE = 'hanjuku_rta_progress.json'
REASON = 'battle_stalemate'
EVIDENCE = 'no_new_stage_within_limit'
ENV = 'DOCICH_HANJUKU_RTA_STALEMATE'
LIMIT_S = 2 * 3600
LONG_LIMIT_S = 4 * 3600
# Production logs of the original corner (g1532, g1546, g1590, g1659, g1740,
# 2026-12): these chapters were cleared after 2 to 4.8 hours without even a
# castle never held before. Chapter 12 also gathers its whole army first. The
# longest one seen elsewhere was 1.5 hours (chapters 5 and 8).
LONG_CHAPTERS = frozenset({4, 9, 10, 12})
# A misread map flag must not use up a castle stage the run has yet to earn.
CASTLE_CONFIRMATIONS = 10
HP_STEPS = 4
FILE_LIMIT = 16 * 1024
IDENTITY = ('game', 'runtime_id', 'generation', 'lease_id')


def enabled() -> bool:
    return os.environ.get(ENV, '1') != '0'


def limit(chapter) -> int:
    return LONG_LIMIT_S if chapter in LONG_CHAPTERS else LIMIT_S


def _read(runtime, identity):
    """This run's stages; {} when there are none or they are not ours."""
    path = Path(runtime) / FILE
    try:
        if path.is_symlink() or path.stat().st_size > FILE_LIMIT:
            return {}
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or any(data.get(key) != identity.get(key) for key in IDENTITY):
        return {}
    return data if type(data.get('stages')) is int and isinstance(data.get('chapters'), dict) else {}


def advance(data, mem, records) -> list:
    """Record the stages this observation reached first; return their kinds."""
    from docich.hanjuku_speedrun import hanjuku_chart as chart
    from docich.hanjuku_speedrun import hanjuku_reference as reference
    from docich.hanjuku_speedrun.hanjuku.strategy.orders import _site_king_down
    from docich.hanjuku_speedrun.hanjuku_map_sources import SEASON_KINGS
    chapter = mem.get('chapter')
    if type(chapter) is not int or chapter not in chart.BOSSES:
        return []
    seen = mem.get('boss_hp_seen')
    seen = seen if isinstance(seen, dict) else {}
    reached = []
    row = data['chapters'].get(str(chapter))
    if row is None:
        # A boss reading left from the chapter before is not this chapter's.
        row = data['chapters'][str(chapter)] = {
            'castles': 0, 'held': [0, 0], 'open': False, 'kings': 0, 'beaten': False,
            'bosses': {}, 'boss_tick': seen.get('tick')}
        reached.append('chapter')
    data['chapter'] = chapter

    normal = {name for name in chart.castles(chapter)
              if not chart.is_boss_castle(name) and name != chart.home_castle(chapter)}
    held = len(normal & set(mem.get('captured') or ()))
    if held > row['castles']:
        level, count = row['held']
        row['held'] = [min(level, held) if count else held, count + 1]
        if row['held'][1] >= CASTLE_CONFIRMATIONS:
            row.update(castles=row['held'][0], held=[0, 0])
            reached.append('castles')
    else:
        row['held'] = [0, 0]

    if not row['open'] and any(
            r.get('decision') == 'barrier_removed' or r.get('screen') == 'barrier_removed'
            for r in records if isinstance(r, dict)):
        row['open'] = True
        reached.append('barrier')

    readings = []
    if seen and seen.get('tick') != row['boss_tick']:
        readings.append((seen.get('monster'), seen.get('hp'), seen.get('castle')))
    form = mem.get('final_boss_form')
    if chapter == 12 and isinstance(form, dict):
        # Only the panel of the form's own fight names ボイルド; its fall from
        # 3141 to 650 counted as nothing (g1841 2026-12-25 23:35-23:46).
        readings.append((form.get('form'), form.get('hp'), None))
    battle = mem.get('battle')
    if chapter == 4 and isinstance(battle, dict) and battle.get('panel') == 'season_king_stack':
        # The fight itself: boss_hp_seen only holds what a king opened with.
        readings.append((battle.get('enemy'), battle.get('enemy_hp'), battle.get('castle')))
    for name, hp, castle in readings:
        # A season king is a boss whose damage stays, like any other (g1841
        # 2026-12-24: two kings beaten and two worn down counted as nothing).
        boss = name in chart.BOSSES.values() or reference.is_boss_target(name) or (
            chapter == 12 and name in reference.FINAL_BOSS_FORMS) or (
            chapter == 4 and name in SEASON_KINGS)
        # Anyone met inside the boss castle proves the entry; only the boss's
        # own HP is known to stay lost.
        key = name if boss else 'entry' if chart.is_boss_castle(castle) else None
        if key is not None and type(hp) is int and hp > 0:
            top, step = row['bosses'].get(key, (hp, -1))
            top = max(top, hp)
            now = min(HP_STEPS - 1, (top - hp) * HP_STEPS // top) if boss else 0
            if now > step:
                reached.append('boss' if step < 0 else 'boss_hp')
            row['bosses'][key] = [top, max(step, now)]

    # A king's fall is mostly known from its site's marker, not from a battle
    # result: count what the bot itself treats as beaten.
    kings = max(len(mem.get('boss_victories') or {}),
                sum(_site_king_down(mem, site) for site in chart.boss_sites(4)) if chapter == 4 else 0)
    if kings > row['kings']:
        row['kings'] = kings
        reached.append('season_king')
    if mem.get('boss_defeated') == chapter and not row['beaten']:
        row['beaten'] = True
        reached.append('boss_defeated')
    data['stages'] += len(reached)
    return reached


def note(runtime, identity, mem, records, *, at):
    """Bot side: keep the stages up to date. Never affects an input."""
    from docich.game_switch import atomic_write_json
    if (not enabled() or not isinstance(identity, dict) or not isinstance(mem, dict)
            or any(identity.get(key) is None for key in IDENTITY)):
        return []
    old = _read(runtime, identity)
    data = json.loads(json.dumps(old)) if old else {
        'schema': 1, **{key: identity[key] for key in IDENTITY}, 'stages': 0, 'chapters': {}}
    reached = advance(data, mem, records or ())
    if reached:
        data['last'] = {'kinds': reached, 'at': at}
    if data != old and data['chapters']:
        atomic_write_json(Path(runtime) / FILE, data)
    return reached


def clock(runtime, identity, old, elapsed) -> dict | None:
    """Corner side: played seconds since the last new stage.

    ``elapsed`` is the time since the previous observation, 0 across a pause
    or a gap. An unreadable file keeps the count; it never restarts it.
    """
    if not enabled():
        return None
    old = old if isinstance(old, dict) else {}
    data = _read(runtime, identity)
    stages = data.get('stages', old.get('stages'))
    if type(stages) is not int:
        return None         # no chapter was seen yet
    seconds = old.get('seconds')
    if stages != old.get('stages') or type(seconds) not in (int, float) or not math.isfinite(seconds):
        seconds = 0.
    else:
        seconds += max(0., elapsed)
    chapter = data.get('chapter', old.get('chapter'))
    return {'stages': stages, 'chapter': chapter, 'seconds': round(seconds, 3),
            'limit': limit(chapter)}


def summary(runtime, identity, clock) -> dict:
    """Bounded facts about a stalemate, for the issue filed when it ends an attempt.

    ``clock`` is the corner side's count (what ``due`` proved); the stage file
    adds how far the run got in that chapter. A missing or foreign file only
    leaves those fields out: the issue never depends on it.
    """
    clock = clock if isinstance(clock, dict) else {}
    data = _read(runtime, identity)
    chapter = clock.get('chapter', data.get('chapter'))
    row = data.get('chapters', {}).get(str(chapter)) if type(chapter) is int else None
    row = row if isinstance(row, dict) else {}
    last = data.get('last') if isinstance(data.get('last'), dict) else {}
    kinds = last.get('kinds')
    bosses = row.get('bosses')
    out = {
        'stages': clock.get('stages', data.get('stages')),
        'chapter': chapter,
        'seconds': clock.get('seconds'),
        'limit': clock.get('limit'),
        'castles_best': row.get('castles'),
        'barrier_open': row.get('open'),
        'season_kings': row.get('kings'),
        'boss_defeated': row.get('beaten'),
        # name -> how far its HP stage got (0: met ... 3: three quarters gone)
        'bosses': {str(name)[:48]: step[1] for name, step in list(bosses.items())[:6]
                   if isinstance(step, (list, tuple)) and len(step) == 2
                   and type(step[1]) is int} if isinstance(bosses, dict) else None,
        'last_kinds': [str(kind)[:24] for kind in kinds[:8]] if isinstance(kinds, list) else None,
        'last_at_ms': last.get('at'),
    }
    return {key: value for key, value in out.items() if value is not None}


def due(state) -> bool:
    """Whether this clock proves a stalemate (also re-checked before teardown)."""
    return (isinstance(state, dict) and type(state.get('stages')) is int
            and type(state.get('seconds')) in (int, float) and math.isfinite(state['seconds'])
            and state.get('limit') == limit(state.get('chapter'))
            and state['seconds'] >= state['limit'])
