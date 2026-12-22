"""戦略層: chart orders, sortie sources and garrison bookkeeping.

Which charted order is ready next, which general goes from which castle, the
hero-egg and boss-companion substitutions, reserved/retake targets and the
last-castle guard. Returns plans and records; never pad input.
"""
from __future__ import annotations

import math
from collections import Counter
from copy import deepcopy

from ... import hanjuku_chart as chart, hanjuku_chart_adjust as chart_adjust, hanjuku_reference as reference
from ...hanjuku_egg_reference import general_max_hp
from ..decision_log import _record, _tally
from ..os_layer.world import (NAME, SORTIE_BUSY_TICKS, _en_route, _owned,
                              BOSS_ARRIVAL_LIMIT, MARCH_TICKS_PER_CELL,
                              LONG_MARCH_TICKS, MARCH_ARRIVAL_CAP,
                              march_arrival_limit, sortie_leg)
from .kit import _deploy_cards, _is_boss_order, strong_card_kit_cards
from . import edition
from . import final_boss
from . import routes
from . import unreadable_card_block
from .execution import bound_fields, execution_claimed, execution_order
from ..state import egg_memory
from ..state.lifecycle import (LIVE_ORDER_STATES, RETIRED_ORDER_STATES, SortieStatus,
                                   transition_sortie_status)
from ..state.regions import world as _world, flow as _flow, journal as _journal, sorties as _sorties, plan as _plan_region


# ---------------------------------------------------------------- orders
HERO_ATTACK_ALLOWED_CHAPTERS = frozenset({1, 2})


def hero_attack_sortie_allowed(order, mem) -> bool:
    """Whether the owner permits the hero to attack (never against a boss)."""
    if order.get('purpose') == 'move':
        return True
    if _is_boss_order(order, mem):
        return False
    return mem.get('chapter') in HERO_ATTACK_ALLOWED_CHAPTERS


def _sortie_general(order, mem):
    """Keep a confirmed departure's actor even if a plan/override changes."""
    step = order.get('step')
    bound = bound_fields(order, mem)
    if order.get('_execution_bound') is True:
        return bound['general'] if bound is not None else None
    context = (_plan_region(mem).get('order_context') or {}).get(step) or {}
    if _plan_region(mem).get('active') == step and 'departure_order' not in context:
        selected = context.get('actual_general') or (_plan_region(mem).get('sortie_general') or {}).get(step)
        if selected:
            return selected
    return (_plan_region(mem).get('general_override') or {}).get(step, order.get('general'))


def _hero_alternatives(mem, names):
    """Recognized idle companions; actual list selection must confirm each name.

    Garrison memory only permits opening the list, never a selection receipt.
    List order is retained; this is no prediction that a companion will win.
    """
    if not names or len(names) != len(set(names)):
        return []
    unavailable = _en_route(mem)[0] | set(_world(mem).get('general_location_unknown') or ())
    return [g for g in names if g != NAME and general_max_hp(g) is not None and g not in unavailable]


def _sortie_key(mem, name, *, weakest_first=False, index=0):
    """The shared sortie ordering key with this memory's live HP/egg state."""
    row = ((mem.get('general_statuses') or {}).get('statuses') or {}).get(name)
    hp = row.get('hp') if isinstance(row, dict) else None
    house = (mem.get('house_eggs') or {}).get(name) or {}
    if type(hp) is not int or hp < 0:
        hp = house.get('hp')
    if type(hp) is not int or hp < 0:
        hp = None
    usable_egg = _holds_egg(mem, name)
    if isinstance(row, dict):
        if (row.get('broken') is True or row.get('uses') == 0
                or ('egg' in row and not row.get('egg'))):
            usable_egg = False
        elif row.get('egg') and row.get('uses') != 0:
            usable_egg = True
    if (house.get('broken') is True or house.get('uses') == 0
            or ('egg' in house and not house.get('egg'))):
        usable_egg = False
    key = reference.general_sortie_key(
        name, current_hp=hp, has_egg=usable_egg,
        weakest_first=weakest_first, index=index)
    if weakest_first and final_boss.egg_first(mem):
        # Owner 2026-12-23: ボイルドには卵を使える将軍を弱い順に送る。Without
        # one left, the ordinary weak-first order follows.
        # An egg broken or spent in battle is written to egg_memory only, so an
        # older status row must not put that general at the front.
        usable = (usable_egg and hp != 0
                  and egg_memory.egg_rank(mem, name, row if isinstance(row, dict) else None) != 2)
        return (0 if usable else 1, *key)
    return key


def _sortie_ordered(mem, names, *, weakest_first=False):
    return [name for index, name in sorted(
        enumerate(names),
        key=lambda item: _sortie_key(mem, item[1], weakest_first=weakest_first,
                                     index=item[0]))]


def _order_hero_alternatives(order, mem, names, relaxed=True):
    # Duplicate names are ambiguous for a selection receipt, so reject here.
    if not names or len(names) != len(set(names)):
        return []
    candidates = _hero_alternatives(mem, names)
    if not _is_boss_order(order, mem):
        return _sortie_ordered(mem, candidates)
    site = order.get('target') in chart.boss_sites(4)
    if site:
        # The 四季王 sortie still keeps the hero-castle guard and never leaves
        # a non-hero castle empty. Egglessness is no longer a disqualification:
        # the shared boss key only ranks eggless/broken eggs on the weak side.
        unavailable = _en_route(mem)[0] | set(_world(mem).get('general_location_unknown') or ())
        present = set(names or ()) - unavailable
        candidates = [g for g in candidates
                      if not chart_adjust.hero_guard_short(names, g, unavailable)
                      and (NAME in present or len(present - {g}) >= 1)]
        if relaxed and not candidates and NAME in present:
            candidates = [g for g in _hero_alternatives(mem, names) if g in present]
    if _boss_stats(mem) is None:
        return []
    fit = [name for name in candidates
           if reference.general_strength(name) is not None and not _boss_companion_unfit(mem, name)]
    # Owner 2026-12-17: ボス弱い順は消耗順だけでなく将軍整理でもある。
    # 時間に余裕のあるボスフェーズで弱い将軍をボスへ充てて消化し、後続で
    # 強い将軍を引き当てやすくする。
    weak = _sortie_ordered(mem, fit, weakest_first=True)
    unavailable = _en_route(mem)[0] | set(_world(mem).get('general_location_unknown') or ())
    present = set(names or ()) - unavailable
    unknown = [g for g in names or ()
               if g not in weak and g != NAME and g not in unavailable
               and not _boss_companion_unfit(mem, g)
               and (not site or (not chart_adjust.hero_guard_short(names, g, unavailable)
                                 and (NAME in present or len(present - {g}) >= 1)))]
    return weak + _sortie_ordered(mem, unknown, weakest_first=True)


def _strength(name):
    return (reference.general_strength(name) or (0, 0))[:2]


def _boss_stats(mem):
    return (reference.general_strength(chart.BOSSES.get(mem.get('chapter')))
            or reference.general_strength('しゅじんこう'))


def _boss_comparable(mem, name):
    boss, stats = _boss_stats(mem), reference.general_strength(name)
    return (boss is not None and stats is not None
            and boss[0] - stats[0] < reference.STRONG_GENERAL_HP_GAP
            and boss[1] - stats[1] < reference.STRONG_GENERAL_COMBAT_GAP)


def _holds_egg(mem, name):
    """A usable egg from the newest observation (fallback: sortie/roster read)."""
    return egg_memory.holds_egg(mem, name)


def _boss_companion_unfit(mem, name):
    status = (mem.get('house_eggs') or {}).get(name) or {}
    measured = ((mem.get('general_statuses') or {}).get('statuses') or {}).get(name) or {}
    # Owner 2026-12-12: only a measured spent egg is unfit. Eggless, broken
    # and low-HP generals remain boss-wave candidates; the weak-first key
    # decides their order instead of excluding them.
    return (status.get('uses') == 0 or measured.get('uses') == 0
            or egg_memory.current_uses(mem, name) == 0)


def _known_roster(mem, garrison, castle):
    """Complete roster when known, else the partial page minus confirmed moves."""
    names = garrison.get(castle)
    if names is not None:
        return names
    partial = (_world(mem).get('garrison_partial') or {}).get(castle)
    if not isinstance(partial, list) or not partial:
        return None
    elsewhere = {name for other, members in garrison.items()
                 if other != castle and isinstance(members, list)
                 for name in members}
    remaining = [g for g in partial if g not in elsewhere]
    return remaining or None


def _boss_companion_source(order, mem):
    """Recorded garrisons permit opening a list, never prove a departure."""
    garrison = _world(mem).get('garrison') or {}
    source = _source(order, mem)
    chapter = mem.get('chapter') or 0
    owned = _owned(mem) & set(chart.castles(chapter))
    if order.get('target') in chart.boss_sites(4):
        # g1342 2026-11-24 paid cross-map marches: ポセイドン from アルカ to
        # 南東 (1159 cells) while ネクスドリア (343) held a fit egg-holder, and
        # ブカティーニ from フヌイヌム to 北西 (793) while アルカ (377) was
        # closer. Pick a source inside the near-distance band; the shared
        # boss weak-first key ranks within that band and a source outside it
        # never wins on the companion key alone.
        # owner 2026-11-28: 第4話でアルマムーンから各ボスへは直接行けない。
        # owner 2026-12-16: 対角の城から反対側の四季王城へも直接行けない。
        # 到達可否は routes.allowed に一元化し、home fallback で迂回しない。
        owned = {c for c in owned if routes.allowed(mem, c, order['target'])}
        best = {c: names[0] for c in owned
                if (names := _order_hero_alternatives(order, mem, garrison.get(c), relaxed=False))}
        if not best:
            # Strict guards that leave no sortie-able general anywhere relax
            # to keeping one present defender (owner 2026-10-30: 定常的に
            # ボス城へ進行). Still never an empty castle.
            best = {c: names[0] for c in owned
                    if (names := _order_hero_alternatives(order, mem, garrison.get(c)))}
        home = chart.home_castle(chapter)
        if (not best and home in owned and garrison.get(home) is None
                and routes.allowed(mem, home, order['target'])):
            return home     # no measured companion anywhere: read a reachable home roster
        if not best:
            return None
        distances = {c: _distance(chapter, c, order['target']) for c in best}
        nearest = min(distances.values())
        pool = [c for c, distance in distances.items()
                if distance <= nearest * SEASON_SOURCE_NEAR_RATIO]
        return min(pool, key=lambda c: (_sortie_key(mem, best[c], weakest_first=True),
                                        distances[c], c))
    castles = [source] + sorted(owned - {source})
    need = chart.sender_min(chapter)
    sole = len(owned) <= 1
    for castle in castles:
        if castle not in owned:
            continue
        if (chapter in routes.BOSS_BLOCKED_SOURCES
                and not routes.allowed(mem, castle, order.get('target'))):
            continue
        names = _known_roster(mem, garrison, castle)
        if not _order_hero_alternatives(order, mem, names):
            continue
        if castle == source or sole or len(set(names or ())) >= need:
            return castle
    return None


def _hero_source_alternative(order, mem):
    garrison = _world(mem).get('garrison') or {}
    return (order.get('general') == NAME
            and bool(_order_hero_alternatives(order, mem, _known_roster(mem, garrison, _source(order, mem)))))


def _gate_dicts(mem, *keys):
    for key in keys:
        value = mem.get(key)
        if isinstance(value, dict):
            return value, key
    return None, keys[0]


def _hero_broken_sortie_suppressed(order, mem) -> bool:
    step = order.get('step')
    gates, _ = _gate_dicts(mem, 'hero_broken_sortie_gates', 'broken_hero_sortie_gates',
                           'hero_broken_egg_sortie_gates')
    if not isinstance(gates, dict):
        gates = {}
    gate = gates.get(step) if isinstance(gates, dict) else None
    if not isinstance(gate, dict):
        return False
    if not _hero_egg_broken(mem):
        gates.pop(step, None)
        if (_plan_region(mem).get('orders') or {}).get(step) == 'failed':
            _plan_region(mem).setdefault('orders', {})[step] = None
        return False
    current_alternative = _hero_source_alternative(order, mem)
    if gate.get('alternative') != current_alternative:
        gates.pop(step, None)
        if (_plan_region(mem).get('orders') or {}).get(step) == 'failed':
            _plan_region(mem).setdefault('orders', {})[step] = None
        return False
    if gate.get('month') != mem.get('month'):
        gates.pop(step, None)
        if (_plan_region(mem).get('orders') or {}).get(step) == 'failed':
            _plan_region(mem).setdefault('orders', {})[step] = None
        return False
    count = gate.get('count', 0)
    if count >= HERO_BROKEN_SORTIE_CANCEL_LIMIT:
        gates.pop(step, None)
        _mark_order_failed(mem, step)
        return True
    return True


def _sortie_cancelled_observed_suppressed(order, mem) -> bool:
    step = order.get('step')
    gates, _ = _gate_dicts(mem, 'sortie_cancelled_observed_gates', 'sortie_cancelled_gates',
                           'sortie_cancel_gates', 'sortie_cancel_observed_gates', 'cancelled_sortie_gates')
    if not isinstance(gates, dict):
        gates = {}
    gate = gates.get(step) if isinstance(gates, dict) else None
    if not isinstance(gate, dict):
        return False
    general = gate.get('general')
    source = gate.get('source')
    if gate.get('month') != mem.get('month'):
        gates.pop(step, None)
        if (_plan_region(mem).get('orders') or {}).get(step) == 'failed':
            _plan_region(mem).setdefault('orders', {})[step] = None
        return False
    garrison = (_world(mem).get('garrison') or {}).get(source)
    general_present = isinstance(garrison, list) and general in garrison
    if not general_present:
        gates.pop(step, None)
        if (_plan_region(mem).get('orders') or {}).get(step) == 'failed':
            _plan_region(mem).setdefault('orders', {})[step] = None
        return False
    sortie = _sorties(mem).get(step)
    if not (isinstance(sortie, dict) and sortie.get('status') == 'cancelled'):
        gates.pop(step, None)
        if (_plan_region(mem).get('orders') or {}).get(step) == 'failed':
            _plan_region(mem).setdefault('orders', {})[step] = None
        return False
    # docich#5107: suppression must expire. While the general is still at
    # home the gate keeps _ready() False, and that retry is the only thing
    # that increments the cancellation count which fails the order at
    # SORTIE_CANCELLED_OBSERVED_LIMIT. A gate that never expires therefore
    # held the order 'pending' for the rest of the month after a single
    # cancelled departure (observed: order_start 0 / launched 0 / stalled
    # march). Release it after a bounded window so the retry — and its own
    # limit — can proceed.
    tick = mem.get('tick')
    gate_tick = gate.get('tick')
    if isinstance(tick, int) and isinstance(gate_tick, int):
        if tick - gate_tick >= SORTIE_CANCELLED_RETRY_TICKS:
            gates.pop(step, None)
            return False
    else:
        # Older/hotloaded state has no gate tick: count holds instead.
        holds = int(gate.get('holds') or 0) + 1
        gate['holds'] = holds
        if holds >= SORTIE_CANCELLED_RETRY_HOLDS:
            gates.pop(step, None)
            return False
    count = gate.get('count', 0)
    if count >= SORTIE_CANCELLED_OBSERVED_LIMIT:
        gates.pop(step, None)
        _mark_order_failed(mem, step)
        return True
    return True


def _gate_names(names):
    # The policy is JSON between observations, so a stored tuple comes back
    # as a list (g1075 01:20-01:29: A:6d0149e9:J1 was re-issued 11 times).
    return tuple(names) if isinstance(names, list) else names


def _source_defender_suppressed(order, mem) -> bool:
    step = order.get('step')
    gates, _ = _gate_dicts(mem, 'sortie_held_source_defender_gates', 'source_defender_cancel_gates',
                           'sortie_held_source_defender_cancel_gates', 'sortie_source_defender_cancel_gates')
    if not isinstance(gates, dict):
        gates = {}
    gate = gates.get(step) if isinstance(gates, dict) else None
    if not isinstance(gate, dict):
        return False
    source = gate.get('source') or _source(order, mem)
    if gate.get('month') != mem.get('month'):
        gates.pop(step, None)
        if (_plan_region(mem).get('orders') or {}).get(step) == 'failed':
            _plan_region(mem).setdefault('orders', {})[step] = None
        return False
    if source != _source(order, mem):
        gates.pop(step, None)
        if (_plan_region(mem).get('orders') or {}).get(step) == 'failed':
            _plan_region(mem).setdefault('orders', {})[step] = None
        return False
    current_present = (_world(mem).get('garrison') or {}).get(source)
    current_present_tuple = tuple(sorted(current_present)) if isinstance(current_present, list) else None
    if current_present_tuple != _gate_names(gate.get('present')):
        gates.pop(step, None)
        if (_plan_region(mem).get('orders') or {}).get(step) == 'failed':
            _plan_region(mem).setdefault('orders', {})[step] = None
        return False
    busy, _ = _en_route(mem)
    unknown = set(_world(mem).get('general_location_unknown') or ())
    unavailable = busy | unknown
    current_available = None
    if isinstance(current_present, list):
        current_available = tuple(sorted(set(current_present) - unavailable))
    if current_available != _gate_names(gate.get('available')):
        gates.pop(step, None)
        if (_plan_region(mem).get('orders') or {}).get(step) == 'failed':
            _plan_region(mem).setdefault('orders', {})[step] = None
        return False
    count = gate.get('count', 0)
    if count >= SOURCE_DEFENDER_CANCEL_LIMIT:
        gates.pop(step, None)
        _mark_order_failed(mem, step)
        return True
    return True


def _record_source_defender_cancel(mem, order, present=None, available=None, gate=True):
    step = order.get('step')
    if not step:
        return
    source = _source(order, mem)
    month = mem.get('month')
    present_tuple = None
    if isinstance(present, list):
        present_tuple = tuple(sorted(present))
    elif isinstance(present, (tuple, set, frozenset)):
        present_tuple = tuple(sorted(present))
    busy, _ = _en_route(mem)
    unknown = set(_world(mem).get('general_location_unknown') or ())
    unavailable = busy | unknown
    if available is None and isinstance(present, list):
        available = tuple(sorted(set(present) - unavailable))
    elif isinstance(available, (list, tuple, set, frozenset)):
        available = tuple(sorted(available))
    counts = mem.setdefault('sortie_held_source_defender_counts', {})
    for key in ('source_defender_cancel_counts', 'sortie_held_source_defender_cancel_counts',
                'sortie_source_defender_cancel_counts'):
        mem[key] = counts
    counts[step] = counts.get(step, 0) + 1
    count = counts[step]
    gates = mem.setdefault('sortie_held_source_defender_gates', {})
    for key in ('source_defender_cancel_gates', 'sortie_held_source_defender_cancel_gates',
                'sortie_source_defender_cancel_gates'):
        mem[key] = gates
    limit = SOURCE_DEFENDER_CANCEL_LIMIT
    if count >= limit:
        gates.pop(step, None)
        _mark_order_failed(mem, step)
    elif not gate:
        gates.pop(step, None)     # a location recheck reopens the same list at once
    else:
        gates[step] = {'source': source, 'month': month, 'present': present_tuple,
                       'available': available, 'count': count}


def _record_sortie_cancelled_observed(mem, order, sortie):
    step = order.get('step')
    if not step or not isinstance(sortie, dict):
        return
    general = sortie.get('general')
    source = sortie.get('source')
    month = mem.get('month')
    counts = mem.setdefault('sortie_cancelled_observed_counts', {})
    for key in ('sortie_cancelled_counts', 'sortie_cancel_counts', 'sortie_cancel_observed_counts',
                'cancelled_sortie_counts', 'sortie_cancel'):
        mem[key] = counts
    counts[step] = counts.get(step, 0) + 1
    count = counts[step]
    gates = mem.setdefault('sortie_cancelled_observed_gates', {})
    for key in ('sortie_cancelled_gates', 'sortie_cancel_gates', 'sortie_cancel_observed_gates',
                'cancelled_sortie_gates'):
        mem[key] = gates
    limit = SORTIE_CANCELLED_OBSERVED_LIMIT
    if count >= limit:
        gates.pop(step, None)
        _mark_order_failed(mem, step)
    else:
        gates[step] = {'general': general, 'source': source, 'month': month,
                       'count': count, 'target': sortie.get('target'),
                       'tick': mem.get('tick')}



def _boss_egg_depleted(order, mem) -> bool:
    # g486: どうし left with 3 uses and lost to the Queen's Hydra after
    # the second card missed its input window. Chapter 1's source recommends
    # a fully recovered egg as the backup; do not invent a missing count.
    # #4439: read through the egg_memory port, so a dated record and the live
    # ledger agree instead of a stale flat mirror deciding alone.
    uses = egg_memory.current_uses(mem, NAME)
    return (mem.get('chapter') == 1 and _sortie_general(order, mem) == NAME
            and _is_boss_order(order, mem) and type(uses) is int and 0 <= uses < 4)


def _hero_egg_broken(mem):
    # Only a read status is authoritative. A house dispatch/timeout is not
    # repair; only a later real non-broken status releases this guard.
    return (mem.get('house_eggs') or {}).get(NAME, {}).get('broken') is True


def _broken_hero_order(order, mem):
    general = _sortie_general(order, mem)
    return (general == NAME and _hero_egg_broken(mem)
            and order.get('purpose') != 'move'
            and order.get('target') in chart.castles(mem.get('chapter') or 0))


def _all_normal_captured(mem):
    """Boss unlock covers the chapter's full names, including unmeasured ones."""
    return _normal_missing(mem) == 0


def _normal_missing(mem):
    chapter = mem.get('chapter')
    chapter_names = chart.CASTLE_NAMES.get(chapter) if type(chapter) is int else None
    captured = mem.get('captured', [])
    if not chapter_names or not isinstance(captured, (list, tuple, set, frozenset)):
        return len(chart.CASTLE_NAMES.get(chapter) or ()) + 1
    chapter_castles = set(chapter_names) - {chart.home_castle(chapter), chart.boss_castle(chapter)}
    return len(chapter_castles - set(captured))


# Owner 2026-10-30 (全城条件は厳しいため緩和): a 四季王 site may start while
# one normal castle is missing or lost; two or more still waits for retakes.
SEASON_SITE_MISSING_LIMIT = 1

# Among 四季王 sources within this ratio of the nearest eligible march,
# strength still ranks first; beyond it the shorter march wins. Owner
# 2026-11-05: an egg, not strength, decides the boss fight. A 16-cell
# difference (アルカ 739 vs アルマムーン 755 to 南西) stays strength-ranked,
# while 343 vs 1159 to 南東 no longer pays the cross-map march.
SEASON_SOURCE_NEAR_RATIO = 1.25


def _season_site_ready(order, mem):
    if ((mem.get('chapter') or 0) != 4 or order.get('target') not in chart.boss_sites(4)
            or chart.home_castle(4) in (mem.get('lost') or ())):
        return False
    return _normal_missing(mem) <= SEASON_SITE_MISSING_LIMIT


def _spawned_boss_open(mem):
    """A spawned late-chapter boss castle stays attackable after a side loss.

    Chapters 10-12 spawn the boss castle only once every normal castle is
    held (#4915). Chapter 10's live run proved that a later recapture does
    not un-spawn it (#4922); docich#6698 measured chapter 12's skull and
    then lost アファニア while the staging army gathered, after which the
    planner dropped every boss wave for an hour. Latch the first complete
    ownership (or an already measured boss cell in a hot-loaded pre-fix
    state) for the rest of the chapter. The pre-spawn guard is unchanged:
    neither condition has held, so the latch does not open early.
    """
    chapter = mem.get('chapter') or 0
    if chapter not in (10, 11, 12):
        return False
    latched = mem.get('boss_spawned')
    if latched is True or latched == chapter:
        return True
    reading = mem.get('boss_cell')
    measured = (isinstance(reading, dict) and reading.get('chapter') == chapter
                and isinstance(reading.get('cell'), (list, tuple))
                and len(reading['cell']) == 2)
    if not measured and not _all_normal_captured(mem):
        return False
    mem['boss_spawned'] = chapter
    _record(mem, 'boss_spawn_latched', chart_step=None,
            observed_metric={'measured': measured,
                             'boss_cell': reading.get('cell') if isinstance(reading, dict) else None},
            reason='ボス城の出現条件が一度成立したので、側面城を奪われてもボス攻撃を継続する')
    return True


def _whitehouse_open(mem):
    """Chapter 10's White House has spawned and stays attackable (#4922)."""
    return (mem.get('chapter') or 0) == 10 and _spawned_boss_open(mem)


def _boss_path_captured(mem):
    """Every castle on the order chain toward the boss is held.

    Owner 2026-11-02 (クロシェット取り返し中でも同時にボス城に攻め込める):
    ``all_captured`` gated the boss order behind side castles that have
    nothing to do with the boss route — the assault may run in parallel
    with their retakes once every castle the chain marches through is held.
    """
    chapter = mem.get('chapter') or 0
    # #4915: Chapters 10-12 only open/spawn the boss castle once EVERY normal
    # castle is captured; holding the boss order's immediate source chain while
    # other enemy castles remain must not unlock the boss assault early.
    # #4922/#6698: once a late-chapter boss castle has actually spawned
    # (all castles captured, or its cell measured), a recapture does not close
    # it again.
    if chapter in (10, 11, 12):
        return _spawned_boss_open(mem)
    all_orders = chart.all_orders(chapter)
    path = {o.get('target') for o in all_orders
            if chart.is_boss_castle(o.get('target'))}
    boss_targets = set(path)
    while True:
        grow = {o.get('source') for o in all_orders
                if o.get('target') in path and o.get('source') not in path}
        if not grow:
            break
        path |= grow
    captured = set(mem.get('captured') or ()) | {chart.home_castle(chapter)}
    chain = path - boss_targets
    return bool(chain) and all(c in captured for c in chain)


def _post_conquest_wait(mem):
    """All normal castles held while the boss fight is still ahead (#2985).

    Chapter 4's 四季王 sites open while one normal castle is still missing
    (owner 2026-10-30, SEASON_SITE_MISSING_LIMIT), so the same wait window
    starts at that readiness too.
    """
    chapter = mem.get('chapter')
    if type(chapter) is not int or chapter not in chart.CASTLE_NAMES:
        return False
    if _all_normal_captured(mem):
        return True
    return chapter == 4 and _normal_missing(mem) <= SEASON_SITE_MISSING_LIMIT


def _defense_priority_castles(mem):
    """Castles whose garrison must stay strong while the boss is awaited:
    the owned home castle plus the owned castle(s) nearest the boss castle
    (the frontier a boss sortie reaches first)."""
    chapter = mem.get('chapter') or 0
    cells = chart.castles(chapter)
    boss = chart.boss_castle(chapter)
    owned = _owned(mem) & set(cells)
    if not owned:
        return set()
    home = chart.home_castle(chapter)
    if boss not in cells:
        return {home} if home in owned else set()
    nearest = min(_distance(chapter, c, boss) for c in owned)
    return {c for c in owned
            if c == home or _distance(chapter, c, boss) == nearest}


GARRISON_FRONT_TARGET = 3   # 敵城に最も近い城の目標人数
GARRISON_NEAR_TARGET = 2    # その次の輪の目標人数
GARRISON_REAR_TARGET = 1    # 敵城から遠い城の目標人数
GARRISON_REAR_FLOOR = 0     # 遠い城は0人まで送り出してよい (owner 2026-11-04)
GARRISON_REAR_SPAN = 0.5    # 最前線の1.5倍以上遠い城だけを「遠い城」とする


def _enemy_distance(mem, castle):
    """Manhattan distance from ``castle`` to the nearest castle we do not own.

    The enemy side is every castle on the map outside ``_owned`` — uncaptured
    towns and the boss castle/sites alike. ``None`` for a castle the chapter
    map does not place.
    """
    chapter = mem.get('chapter') or 0
    cells = chart.castles(chapter)
    if castle not in cells:
        return None
    owned = _owned(mem) & set(cells)
    enemies = [c for c in cells if c not in owned]
    if not enemies:
        return 0
    return min(_distance(chapter, castle, e) for e in enemies)


def _garrison_plan(mem):
    """Owner 2026-11-04: staff owned castles by distance to an enemy castle.

    A castle with few generals falls easily — its defenders step in one at a
    time — so generals are rotated toward the front instead of sitting in the
    rear. The owned castle(s) nearest an enemy castle aim for
    ``GARRISON_FRONT_TARGET`` generals, the next ring for
    ``GARRISON_NEAR_TARGET``, and everything farther holds one. Only a castle
    at least ``GARRISON_REAR_SPAN`` farther than the front ring is treated as
    the rear (``GARRISON_REAR_FLOOR``): it is the least likely to be attacked
    and may be left empty. The home castle and a castle we already lost once
    always keep one general.

    Returns ``{castle: (enemy_distance, target, floor)}`` for the owned
    castles the chapter map places; ``floor`` is the fewest generals the
    rotation leaves behind when its spare moves forward.
    """
    chapter = mem.get('chapter') or 0
    cells = chart.castles(chapter)
    owned = _owned(mem) & set(cells)
    if not owned:
        return {}
    home = chart.home_castle(chapter)
    lost = set(mem.get('lost') or ()) | set(mem.get('defense_break_blocked') or ())
    distance = {c: _enemy_distance(mem, c) for c in owned}
    rings = sorted(set(distance.values()))
    plan = {}
    for castle in owned:
        ring = rings.index(distance[castle])
        target = (GARRISON_FRONT_TARGET if ring == 0
                  else GARRISON_NEAR_TARGET if ring == 1
                  else GARRISON_REAR_TARGET)
        floor = GARRISON_REAR_TARGET
        front = rings[0]
        if (ring >= 2 and castle != home and castle not in lost
                and distance[castle] >= front * (1 + GARRISON_REAR_SPAN)):
            floor = GARRISON_REAR_FLOOR
        plan[castle] = (distance[castle], target, floor)
    return plan


def _defense_score(mem, name):
    """(has a usable egg, HP, combat); unmeasured stats fall back to (0, 0)."""
    hp, combat = (reference.general_strength(name) or (0, 0))[:2]
    return (1 if _holds_egg(mem, name) else 0, hp, combat)


def _defense_move_pick(mem, source, target, sendable):
    """Which sendable general a move order takes.

    Boss wait only (#2985): a priority castle parts with its weakest general
    so the strongest stays, and a weak priority castle is reinforced with the
    donor's strongest spare. Outside the wait the list head goes, as before.
    The sort is stable, so tied scores keep the observed order — a roster
    whose strength is unmeasured never sends someone the head pick would
    have kept. The hero is sendable only when alone.
    """
    if not sendable:
        return None
    if not _post_conquest_wait(mem):
        return sendable[0]
    priority = _defense_priority_castles(mem)
    pool = [g for g in sendable if g != NAME] or sendable
    ranked = sorted(pool, key=lambda g: _defense_score(mem, g), reverse=True)
    if source in priority:
        return ranked[-1]
    if target in priority:
        return ranked[0]
    return sendable[0]


def _boss_target_unlocked(order, mem):
    # An adjusted after=None (including normalized self-capture conditions),
    # a retry or a hotloaded active order cannot remove the game prerequisite.
    if not chart.is_boss_castle(order.get('target')):
        return True
    if order.get('roster_probe') is True or order.get('source_probe') is True:
        # A read-only roster probe targets the nearest enemy/boss castle only
        # as a destination; deploy reads the source list and backs out (B,B).
        # The boss lock applies to attacks, not to that read (chapter 1: the
        # probe was held as boss_target_locked every observation).
        return True
    chapter = mem.get('chapter')
    if chapter == 9:
        # The moving boss may only be attacked at a cell measured on this
        # month's Y view; the orchestrator clears the registry when the
        # reading expires, so a stale position never unlocks the order.
        # The march tile-aims and camps on the empty cell: that road camp is
        # the foothold ``boss_redirect_goal`` re-sends at the fresh boss cell.
        return order.get('target') == chart.boss_castle(9) and bool(chart.moving_boss_cell(9))
    if chapter == 4 and (order.get('target') not in chart.boss_sites(4)
                         or _season_site_held(order, mem)):
        return False
    if chapter == 4 and _season_site_waits_for_visible_skull(order, mem):
        return False
    if _season_site_ready(order, mem):
        return True
    # Parallel assault while side castles are retaken: the boss target is
    # unlocked once every castle on its own chain is held (owner 2026-11-02).
    return _is_boss_order(order, mem) and (_all_normal_captured(mem)
                                         or _boss_path_captured(mem))


def _season_site_held(order, mem):
    """A 四季王 site waits for every retake and is not attacked again once won.

    Owner 2026-10-30: 奪還を先 - a lost castle is taken back before the next
    site sortie starts; one already marching goes on. The same owner relaxed
    it later that day: a single lost castle no longer holds the sites (全城
    条件は厳しい), two or more still waits for retakes.
    """
    lost = mem.get('lost') or ()
    return (chart.home_castle(mem.get('chapter') or 0) in lost
            or len(lost) > SEASON_SITE_MISSING_LIMIT or _site_king_down(mem, order.get('target')))


def _season_site_row(mem, target):
    """The stored Y-view row for a chapter-4 site, or None."""
    row = (mem.get('season_sites') or {}).get(target)
    if (mem.get('chapter') or 0) != 4 or not isinstance(row, dict):
        return None
    return row if row.get('chapter') == 4 else None


SEASON_SITE_STALE_TICKS = 1500     # about eight world-map surveys without a clean read


def _season_site_marker_fresh(mem, row):
    """The skull was read recently (a cursor/camp on the box stops fresh reads)."""
    read = row.get('last_read_tick')
    return type(read) is not int or int(mem.get('tick') or 0) - read <= SEASON_SITE_STALE_TICKS


def _season_site_skull_visible(mem, target):
    """The latest Y-view reading for this site still shows the king's skull."""
    row = _season_site_row(mem, target)
    return (bool(row) and row.get('marker') == 'skull' and row.get('state') != 'closed'
            and _season_site_marker_fresh(mem, row))


def _season_site_waits_for_visible_skull(order, mem):
    """A hidden/partial site waits while another site still shows a skull.

    g1342 2026-11-24 (owner): the defeated 北東 site stopped drawing its skull
    while our camp stood on it. That makes a skull-less site a candidate only
    after every visible skull is gone; the reading itself is bounded and
    reversible (a skull reopens the site), so this is a priority, never a
    permanent skip. A site whose state is already closed is handled by
    ``_season_site_held`` and never reaches this gate.
    """
    target = order.get('target')
    if (mem.get('chapter') or 0) != 4 or target not in chart.boss_sites(4):
        return False
    row = _season_site_row(mem, target)
    if not row or row.get('state') == 'closed':
        return False
    if row.get('marker') is None or (row.get('marker') == 'skull'
                                     and _season_site_marker_fresh(mem, row)):
        return False
    return any(_season_site_skull_visible(mem, other)
               for other in chart.boss_sites(4) if other != target)


BOSS_COMPANION_WAIT_TICKS = 200   # bounded wait before a safe hero-only boss attempt


def _boss_companion_wait_expired(mem, order):
    """Share one per-step deadline across planner, deploy and target gates.

    A timeout must survive the general-list backout: otherwise the target
    picker starts a fresh timer and the same boss order waits forever in stages.
    The hero is only selected by deploy.py after a fresh readable roster proves
    he is present and the existing egg/broken-hero guards still pass.
    """
    flow_state = _flow(mem)
    step = order.get('step')
    if not isinstance(step, str) or not step:
        return False
    expired = flow_state.setdefault('boss_companion_wait_expired', {})
    if expired.get(step) is True:
        return True
    wait = flow_state.setdefault('boss_companion_wait', {})
    started = wait.get(step)
    now = int(mem.get('tick') or 0)
    if type(started) is not int:
        wait[step] = now
        return False
    elapsed = now - started
    if elapsed < BOSS_COMPANION_WAIT_TICKS:
        return False
    wait.pop(step, None)
    expired[step] = True
    _record(mem, 'boss_companion_timeout', chart_step=step,
            target=order.get('target'),
            observed_metric={'waited_ticks': elapsed},
            reason='十分な代役を待つ上限に達したため、実一覧で主人公の在席と安全条件を再確認する')
    return True


BOSS_COMPANION_SOURCE_WAIT_TICKS = 200   # ~5 min: then continue to the bounded deploy flow


def _boss_companion_source_wait_expired(mem, order):
    """Bound the planner's wait for an eligible boss companion at the source.

    Keep an expiry receipt so repeated readiness checks cannot restart the
    same step's deadline before the order reaches the deploy flow.
    """
    step = order.get('step')
    if not isinstance(step, str) or not step:
        return False
    expired = mem.setdefault('boss_companion_source_wait_expired', {})
    if expired.get(step) is True:
        return True
    wait = mem.setdefault('boss_companion_source_wait', {})
    started = wait.get(step)
    now = int(mem.get('tick') or 0)
    if type(started) is not int:
        wait[step] = now
        _record(mem, 'boss_companion_source_wait', chart_step=step,
                target=order.get('target'),
                observed_metric={'waited_ticks': 0},
                reason='出撃元に適格な代役が来るまで、上限付きの待機を開始する')
        return False
    elapsed = now - started
    if elapsed < BOSS_COMPANION_SOURCE_WAIT_TICKS:
        return False
    wait.pop(step, None)
    expired[step] = True
    _record(mem, 'boss_companion_source_timeout', chart_step=step,
            target=order.get('target'),
            observed_metric={'waited_ticks': elapsed},
            reason='出撃元に適格な代役が来ないため待機上限で出撃手順へ進み、主人公単独の可否を実一覧で判断する')
    return True


def _hero_escort_pending(order, mem, *, status=None) -> bool:
    """同一計画に未発進の ``hero_escort_move`` が残る主人公移動か。

    主人公は移動先への先行2名より先に発進しない。先行注文が発進済み
    （``launched``）・終了・失敗になれば解除され、主人公移動が恒久的に
    止まることはない。
    """
    if (not isinstance(order, dict) or order.get('hero_hub_move') is not True
            or order.get('purpose') != 'move'):
        return False
    target = order.get('target')
    if not isinstance(target, str) or not target:
        return False
    plan = _plan_region(mem)
    if status is None:
        status = plan.get('orders') or {}
    orders = [o for o in ((plan.get('chart_plan') or {}).get('orders') or ())
              if isinstance(o, dict)]
    interim = (mem.get('chart_adjust') or {}).get('interim_order')
    if isinstance(interim, dict):
        orders.append(interim)
    for other in orders:
        if other is order:
            continue
        if other.get('hero_escort_move') is not True or other.get('target') != target:
            continue
        step = other.get('step')
        if step is not None and step == order.get('step'):
            continue
        if status.get(step) in (None, 'pending'):
            return True
    return False


def _hero_home_hub_order(order, mem):
    """第11・12話で本城からハブへ直接向かう主人公移動か。"""
    chapter = mem.get('chapter') or 0
    return (isinstance(order, dict)
            and chapter in routes.HERO_GUARD_CHAPTERS
            and order.get('hero_hub_move') is True
            and order.get('purpose') == 'move'
            and order.get('source') == chart.home_castle(chapter)
            and order.get('target') == chart.hero_hub(chapter))


def _hero_sequence_residents(mem, castle):
    """護衛シーケンス判定に使う、在城が有効な名前一意集合。

    一覧に残ったまま行軍中の将軍を二重に数えない（発進確認済み護衛は
    confirmed 側で数える）。所在不明も有効人数に含めない。
    """
    names = routes.sender_roster(mem, castle)
    if not isinstance(names, list):
        return None
    en_route, _targets = _en_route(mem)
    unknown = set(_world(mem).get('general_location_unknown') or ())
    confirmed = set(routes.hero_hub_sequence(mem).get('confirmed') or ())
    return {n for n in names if isinstance(n, str)
            and n not in set(en_route or ()) and n not in unknown
            and n not in confirmed}


def _hero_hub_sequence_gate(order, mem) -> bool:
    """第11・12話の本城→ハブ主人公移動を護衛シーケンス完了まで保留する。

    発進確認済み護衛が2名そろい、未発進護衛が無く、主人公の後にも本城へ
    非主人公1名が残る場合だけ解除する。失敗した護衛は発進確認済みから
    外れるため、ここでは failed を解除理由にしない。
    """
    if not _hero_home_hub_order(order, mem):
        return False
    chapter = mem.get('chapter') or 0
    home = chart.home_castle(chapter)
    state = routes.hero_hub_sequence(mem)
    if len(set(state.get('confirmed') or ())) < 2:
        return True
    if state.get('pending'):
        return True
    residents = _hero_sequence_residents(mem, home)
    if isinstance(residents, set):
        nonhero = {n for n in residents if n != NAME}
        if not nonhero:
            return True
    return False


def _hero_keep_hold(order, mem):
    """第11・12話の keep>=3 城からの送出が残留数を割るならその観測を返す。

    ``roster_probe`` は読み取り専用なので対象外。一方、読み取りを兼ねない
    ``source_probe`` も送出し得るため keep をすり抜けさせない。本城→ハブの
    護衛・主人公移動だけ、シーケンスを構成するための条件付き免除がある。
    """
    chapter = mem.get('chapter') or 0
    if chapter not in (11, 12) or order.get('roster_probe') is True:
        return None
    source = _source(order, mem)
    keep = routes.source_keep(mem, source)
    if keep < 3:
        return None
    names = routes.sender_roster(mem, source)
    if not isinstance(names, list):
        return None
    uniq = {n for n in names if isinstance(n, str)}
    if len(uniq) > keep:
        return None

    home = chart.home_castle(chapter)
    hub = chart.hero_hub(chapter)
    if source == home and order.get('purpose') == 'move' and order.get('target') == hub:
        state = routes.hero_hub_sequence(mem)
        confirmed = set(state.get('confirmed') or ())
        hero_home = routes.hero_confirmed_castle(mem) == home
        residents = _hero_sequence_residents(mem, source)
        effective = len(residents) if isinstance(residents, set) else len(uniq)
        if order.get('hero_escort_move') is True:
            general = order.get('general')
            valid = isinstance(general, str) and general not in (NAME, chart_adjust.PROBE_GENERAL)
            if (hero_home and valid and effective + len(confirmed) >= 4
                    and len(confirmed) < 2):
                return None
        if order.get('hero_hub_move') is True:
            nonhero = ({n for n in residents if n != NAME}
                       if isinstance(residents, set) else {n for n in uniq if n != NAME})
            if (hero_home and len(confirmed) >= 2 and not state.get('pending')
                    and len(nonhero) >= 1):
                return None
    return {'castle': source, 'names': sorted(uniq), 'keep': keep}


def _ready(order, mem) -> bool:
    # docich#4690: a source-list probe carries no named general, so every
    # later readiness check (the corridor road gate included) answers for a
    # general it has not read yet and the probe never starts (ch3 13-x: the
    # plan held one probe at アルマームーン with active None for hours and the
    # sortie count stayed at 10). The deploy flow resolves the actual general
    # from the source list; only the endpoints must be real castles.
    if (order.get('source_probe') is True
            and order.get('general') == chart_adjust.PROBE_GENERAL):
        if _hero_keep_hold(order, mem) is not None:
            return False
        cells = chart.castles(mem.get('chapter') or 0)
        return _source(order, mem) in cells and order.get('target') in cells
    if _hero_hub_sequence_gate(order, mem):
        return False    # 第11・12話は護衛2名の発進確認まで主人公を出さない
    if not _hero_home_hub_order(order, mem) and _hero_escort_pending(order, mem):
        return False    # 先行2名の移動指示が計画に残る間は主人公を先に出さない
    boss_source_gate = ((mem.get('chapter') or 0) in routes.BOSS_BLOCKED_SOURCES
                        and chart.is_boss_castle(order.get('target')))
    if ((routes.legs_constrained(mem.get('chapter')) or boss_source_gate)
            and not (order.get('roster_probe') is True
                     and chart.is_boss_castle(order.get('target')))
            and not routes.order_allowed(mem, order,
                                         _source(order, mem) if 'step' in order else order.get('source'))):
        return False
    # Owner 2026-11-24 (chapter 12): no boss march leaves the home castle
    # (it is absorbed or camps on the way); the hero goes to the staging castle
    # first and only that castle sends.
    if (routes.staging_phase(mem) is not None and chart.is_boss_castle(order.get('target'))
            and routes.staging_blocks(mem, order,
                                      _source(order, mem) if 'step' in order else order.get('source'))):
        return False
    # Owner 2026-11-27: in chapter 12 the hero's castle must keep three
    # people (the hero included). An order that would empty it out waits
    # until the garrison grows again. 残留数は routes.source_keep が正本で、
    # 計画層（replan）と同じ値を判定に使う。本城が10名以上滞留する局面では
    # ここは通るため律速にならず、3名以下でだけ効く。主人公の集結移動も対象に
    # 含める（本城3名で主人公が出ると2名に減り、残留3名の指示を実質緩和するため。
    # 2026-12-14 レビュー必須2）。読み取り専用プローブだけは送出ではないため対象外。
    # 名簿は計画層（replan._sender_residents）と同じ routes.sender_roster で解決する。
    # 1ページ読み（garrison_partial）は下限なので、完全読みより新しくても完全読みを
    # 置き換えず足し合わせる。完全読みが無いときだけ1ページ分の人数で判定する。
    # 2026-12-15 本番 g1639: 名指しで止まった4名のページが18名の完全読みを置き換え、
    # 1名出発しただけで本城3名と判定し、本城発の注文を全て保留していた。
    hold = _hero_keep_hold(order, mem)
    if hold is not None:
        _step = str(order.get('step'))
        _marks = mem.setdefault('ch12_home_keep_three', {})
        if isinstance(_marks, dict) and _marks.get(_step) != len(hold['names']):
            _marks[_step] = len(hold['names'])
            _record(mem, 'ch12_home_keep_three', chart_step=order.get('step'),
                    observed_metric={'castle': hold['castle'], 'names': hold['names'],
                                     'keep': hold['keep']},
                    reason='第11・12話では主人公/護衛シーケンスの城に必要な人数を残すため、この注文を保留する')
        return False
    if '_run_identity' in mem:
        # An adopted/hotloaded plan may outlive its native map receipt. The
        # runtime must never navigate either endpoint from that old plan.
        # decide() always supplies this key: None must not opt out of checks.
        cells = chart.castles(mem.get('chapter') or 0)
        if _source(order, mem) not in cells or order.get('target') not in cells:
            return False
    if unreadable_card_block.order_blocked(mem, order):
        return False
    if _sortie_cancelled_observed_suppressed(order, mem):
        return False
    if _source_defender_suppressed(order, mem):
        return False
    if _hero_broken_sortie_suppressed(order, mem):
        return False
    if not _boss_target_unlocked(order, mem):
        return False
    companion_source = None
    if ('step' in order and _is_boss_order(order, mem) and order.get('purpose') != 'move'
            and order.get('roster_probe') is not True):
        companion_source = _boss_companion_source(order, mem)
        # The corridor chapter's moving boss: the game refuses a sortie from a
        # castle that keeps only one general, so the chart's boss order from the
        # one-general last castle was started every ~85 steps and never
        # launched (g1190 17-x). Other boss charts use the bounded source wait
        # below instead of this one-general guard.
        # docich#5082: the bounded boss_last_general order is exactly the
        # one-general sortie this gate rejects; its own episode guards bound it.
        if (chart.corridor(mem.get('chapter') or 0)
                and order.get('boss_last_general') is not True):
            source_names = (_world(mem).get('garrison') or {}).get(_source(order, mem))
            if source_names is not None and len(set(source_names)) < 2:
                return False
        if (companion_source is None
                and (_world(mem).get('garrison') or {}).get(_source(order, mem)) is not None):
            # Every boss order gets the same bounded source wait before it
            # reaches deploy. Chapter-4 summon sites used to short-circuit
            # here without arming the timer, so an order whose source held no
            # eligible egg-holding companion waited forever and never reached
            # deploy's bounded fallback (docich#5397).
            if not _boss_companion_source_wait_expired(mem, order):
                return False
    if ((_broken_hero_order(order, mem) or _boss_egg_depleted(order, mem))
            and not (companion_source if _is_boss_order(order, mem)
                     else _hero_source_alternative(order, mem))):
        # After the same bounded wait, deploy_step either selects a freshly
        # observed, safe hero or fails the order. Do not keep _ready blocked
        # forever on an injured companion or a broken/depleted hero.
        if not (_is_boss_order(order, mem)
                and _boss_companion_wait_expired(mem, order)):
            return False
    after = order['after']
    captured = set(mem.get('captured', []))
    if after is None:
        return True
    if after[0] == 'captured':
        return after[1] in captured
    if after[0] == 'all_captured':
        if _season_site_ready(order, mem):
            return True
        # The boss assault may run while side castles are still being
        # retaken — only the castles on its own chain must be held
        # (owner 2026-11-02: クロシェット取り返し中でも並行で攻め込める).
        if chart.is_boss_castle(order.get('target')) and _boss_path_captured(mem):
            return True
        return _all_normal_captured(mem)
    return False


def _mark_order_failed(mem, step):
    """Mark an order settled and prune now-unreachable per-step context.

    #4054: the gate-suppression and relaunch paths below settle an order
    directly (``orders[step] = 'failed'``) without going through
    ``_finish_order``, so the same per-step context that ``_finish_order``
    drops via ``drop_retired_step_context`` stayed behind and rebuilt the
    growth the ``compact_state`` backstop had to remove once already.
    ``drop_retired_step_context`` keeps a step a live march can still read,
    so it is safe to call even when the order's sortie is still in flight.
    """
    _plan_region(mem).setdefault('orders', {})[step] = 'failed'
    drop_retired_step_context(mem)


CAVALRY_PREFIX = '騎馬'


def _ch9_strip_cavalry(orders, mem):
    """Owner 2026-11-27: chapter 9 has no cavalry condition.

    The chart's ch9 orders name 騎馬A/騎馬B, which the live roster does not
    always contain; any general standing at the source may take the order.
    Applied to every ch9 order, not just the boss one.
    """
    if (mem.get('chapter') or 0) != 9:
        return orders
    garrison = (mem.get('world') or {}).get('garrison') or {}
    out = []
    for order in orders:
        if isinstance(order, dict):
            general = order.get('general')
            if isinstance(general, str) and general.startswith(CAVALRY_PREFIX):
                source = order.get('source')
                names = garrison.get(source) if isinstance(source, str) else None
                pick = next((n for n in (names or ())
                             if isinstance(n, str) and n != NAME), None)
                if pick:
                    order = {**order, 'general': pick}
        out.append(order)
    return out


def _orders(mem):
    """The order list in force: an adopted adjusted plan, else the base chart.

    The adopted plan (``chart_plan``) is separate from the request state
    (``chart_adjust``): a new off-chart request never discards a plan that is
    still waiting on a capture; only adopting a newer validated plan does.
    While no plan is waiting, one JEV-chosen interim order may run.
    """
    from . import corridor
    if corridor.mechanical(mem):
        return tuple(corridor.orders(mem))   # chapter 9: nothing but the march
    plan = _plan_region(mem).get('chart_plan') or {}
    interim = (mem.get('chart_adjust') or {}).get('interim_order')
    # An interim order only exists when no plan order is waiting (see
    # ``_off_chart``), so it may follow an exhausted plan as well as the base.
    base = plan['orders'] if plan.get('orders') else chart.orders(mem.get('chapter') or 0)
    base = _ch9_strip_cavalry(base, mem)
    return (*base, *((interim,) if interim else ()))


def _order_for_step(mem, step):
    """The order behind an execution id, even after its plan was replaced.

    A launched order's snapshot (``launched_orders``) keeps its general, cards,
    target and tactics until its battle and retries are done.
    """
    if not step:
        return None
    frozen = execution_order(mem, step)
    if frozen is not None:
        return _with_hero_hub_permission(mem, frozen)
    if execution_claimed(mem, step):
        return None  # foreign/stale execution is not a fresh plan or actor
    order = (next((o for o in (*_orders(mem), *chart.orders(mem.get('chapter') or 0))
                   if o['step'] == step), None)
             or (_world(mem).get('launched_orders') or {}).get(step))
    return _with_hero_hub_permission(mem, order)


def _with_hero_hub_permission(mem, order):
    """A plan that names the hero for the gateway hub may move him there.

    The plan row is adopted before the permission was understood and a pending
    plan is never rebuilt, so the deploy flow read it without the flag and
    refused the hero every time (g1190 2026-11-18 15:28: ハバティー and
    デーメーテール departed while どうし stayed home — #4546).
    """
    if (not isinstance(order, dict) or order.get('hero_hub_move') is True
            or order.get('general') != NAME or order.get('purpose') != 'move'):
        return order
    hub = chart.hero_hub(mem.get('chapter') or 0)
    owned = _owned(mem)
    if not hub or hub not in owned:
        return order
    target = order.get('target')
    if target != hub:
        hop = routes.transfer_hop(mem, order.get('source'), hub, owned)
        if target != hop:
            return order
    return {**order, 'hero_hub_move': True}


LAUNCH_PRIORITY_PURPOSES = frozenset({'attack', 'retake', 'boss', 'invade'})
LAUNCH_PRIORITY_TERMINAL = frozenset({'done', 'failed', 'launched', 'launched_unconfirmed'})
# Owner 2026-11-28: 人数に余裕があるときは一つの城へ波状出撃. Outside
# chapter 9's corridor (which keeps its own SQUAD budget) and the boss
# waves, a retake target takes at most this many sorties at once; further
# planned waves wait for an arrival instead of being held forever.
RETAKE_WAVE_CONCURRENT_LIMIT = 3

# docich#6053: the launch latch only outranks housekeeping while the run is
# still on a screen the launch can advance. g1373 sat on month_menu for the
# whole 300 s stall terminal with house returning deferred_sortie every
# observation: the latch outlived every screen the launch owns. A bounded run
# of observations on a screen no launch step can advance (the month/shop/
# castle-info family; sortie menus like general_list/castle_menu/card_select
# and every battle/dialogue kind stay neutral) releases the hint so a
# month/house owner can take the frame. The sortie itself is untouched: the
# plan step, launch probe and departure state all remain for the real
# launch confirmation.
LAUNCH_LATCH_FOREIGN_LIMIT = 40    # ~60 s at the 1.5 s cadence, inside the 300 s stall
LAUNCH_LATCH_FOREIGN_KINDS = frozenset({
    'month_menu', 'shop_list', 'shop_quantity_prompt', 'shop_quantity',
    'shop_exit_confirm', 'main_menu', 'castle_info', 'sealed_castle',
    'discharge_menu', 'summer_bonus', 'summer_bonus_message', 'gift_request',
    'okunote_menu', 'name_entry', 'password_entry', 'field_card_list'})


def note_sortie_launch_screen(mem, kind):
    """Count consecutive observations on screens the launch cannot advance.

    The orchestrator calls this once per observation before the flows run, so
    ``active_sortie_launch_priority`` sees the current frame's kind. The watch
    only lives while a latch is held: arming clears it and a missing latch
    keeps it empty, so a stale count can never leak into a later launch.
    """
    if not mem.get('sortie_launch_pending'):
        mem.pop('sortie_launch_screen', None)
        return
    if kind in LAUNCH_LATCH_FOREIGN_KINDS:
        watch = mem.get('sortie_launch_screen')
        same = int(watch.get('same') or 0) + 1 if isinstance(watch, dict) else 1
        mem['sortie_launch_screen'] = {'kind': kind, 'same': same}
    else:
        mem.pop('sortie_launch_screen', None)


def _launch_latch_offscreen(mem):
    """Whether foreign screens have held the latch past its bound."""
    watch = mem.get('sortie_launch_screen')
    return (isinstance(watch, dict)
            and int(watch.get('same') or 0) >= LAUNCH_LATCH_FOREIGN_LIMIT)


def _release_sortie_launch_offscreen(mem, step):
    """Hand the launch latch back when it is parked off the launch screens."""
    mem.pop('sortie_launch_pending', None)
    mem.pop('sortie_launch_screen', None)
    _record(mem, 'sortie_launch_offscreen_release',
            observed_metric={'step': step},
            reason='発射確認の優先ラッチが発射画面以外のメニューに留まり続けたため、'
                   '所有権を手放してその画面の所有者へ戻す')


def arm_sortie_floor_dispatch(mem):
    """Mark this observation's month-scan floor yield as dispatch-owned."""
    mem['sortie_floor_dispatch'] = {
        'chapter': mem.get('chapter'), 'month': mem.get('month')}


def clear_sortie_floor_dispatch(mem):
    mem.pop('sortie_floor_dispatch', None)


def active_sortie_floor_dispatch(mem):
    """Whether the current map frame was explicitly yielded to dispatch."""
    state = mem.get('sortie_floor_dispatch')
    if not isinstance(state, dict):
        return False
    if state.get('chapter') != mem.get('chapter') or state.get('month') != mem.get('month'):
        mem.pop('sortie_floor_dispatch', None)
        return False
    return True


def _launch_priority_order(order):
    """Enemy-directed dispatch whose pre-launch screens outrank housekeeping."""
    return (isinstance(order, dict)
            and (order.get('purpose') in LAUNCH_PRIORITY_PURPOSES
                 or order.get('hub_first') is True)
            and order.get('roster_probe') is not True
            and order.get('source_probe') is not True)


def arm_sortie_launch_priority(mem, order):
    """Mark an enemy-directed order as occupying the start-to-launch window."""
    if _launch_priority_order(order) and order.get('step'):
        mem['sortie_launch_pending'] = order['step']
        mem.pop('sortie_launch_screen', None)


def _launch_probe_matches_live_sortie(probe, sortie):
    """Whether a launch probe still describes the live sortie for its step."""
    if (not isinstance(probe, dict) or not isinstance(sortie, dict)
            or sortie.get('status') not in ('en_route', 'launched_unconfirmed')):
        return False
    for key in ('general', 'source'):
        expected, actual = probe.get(key), sortie.get(key)
        if expected and actual and expected != actual:
            return False
    expected_target = probe.get('target')
    actual_target = sortie.get('target') or sortie.get('planned_target')
    if expected_target and actual_target and expected_target != actual_target:
        return False
    probe_tick = probe.get('confirmation_tick')
    sortie_tick = sortie.get('confirmation_tick')
    if (type(probe_tick) is int and type(sortie_tick) is int
            and probe_tick != sortie_tick):
        return False
    return True


def clear_sortie_launch_priority(mem, step):
    """Drop launch-priority artifacts whose sortie is settled or reopened.

    A retry that has already started owns the latch now; only its stale probe
    is discarded here.
    """
    if not step:
        return
    flow_state = _flow(mem)
    plan = _plan_region(mem)
    attempt = flow_state.get('sortie_attempt') or {}
    departure = flow_state.get('departure_request') or {}
    status = (plan.get('orders') or {}).get(step)
    retry_in_flight = ((plan.get('active') == step and status not in LAUNCH_PRIORITY_TERMINAL)
                       or (attempt.get('step') == step and not attempt.get('interrupted'))
                       or departure.get('step') == step)
    if mem.get('sortie_launch_pending') == step and not retry_in_flight:
        mem.pop('sortie_launch_pending', None)
    (flow_state.get('launch_probe') or {}).pop(step, None)
    if attempt.get('step') == step and attempt.get('interrupted'):
        flow_state.pop('sortie_attempt', None)


def active_sortie_launch_priority(mem):
    """Return the latched step only while its launch is still genuinely in flight.

    The latch is a hint for housekeeping flows, not independent truth.  It is
    armed at ``order_start`` and again when the departure commits; after that
    the world-map/roster launch probe carries the confirmation window.  Before
    the commit the active plan step, target-selection attempt, or departure
    reservation proves the attempt is still in flight.  Anything else (order
    failed/cancelled, launch confirmed, rollback before the next start, or a
    kept portrait march whose map survey cannot help) clears the hint so house
    and monthly scans are not deferred for the rest of the chapter.
    """
    step = mem.get('sortie_launch_pending')
    if not step:
        return None
    # Only the purpose/probe flags are needed here.  Resolve the plan row
    # directly instead of _order_for_step: a receipt-bound execution may be
    # intentionally hidden while it owns the picker, but it is still the
    # in-flight launch this latch describes.
    order = (next((o for o in _orders(mem) if isinstance(o, dict) and o.get('step') == step), None)
             or (_world(mem).get('launched_orders') or {}).get(step))
    if not _launch_priority_order(order):
        mem.pop('sortie_launch_pending', None)
        return None
    flow_state = _flow(mem)
    probe = (flow_state.get('launch_probe') or {}).get(step)
    if isinstance(probe, dict):
        if not _launch_probe_matches_live_sortie(probe, _sorties(mem).get(step)):
            (flow_state.get('launch_probe') or {}).pop(step, None)
        elif probe.get('kept'):
            mem.pop('sortie_launch_pending', None)
            return None
        elif _launch_latch_offscreen(mem):
            _release_sortie_launch_offscreen(mem, step)
            return None
        else:
            return step
    plan = _plan_region(mem)
    status = (plan.get('orders') or {}).get(step)
    if status in LAUNCH_PRIORITY_TERMINAL:
        mem.pop('sortie_launch_pending', None)
        return None
    attempt = flow_state.get('sortie_attempt') or {}
    departure = flow_state.get('departure_request') or {}
    if (plan.get('active') == step
            or (attempt.get('step') == step and not attempt.get('interrupted'))
            or departure.get('step') == step):
        if _launch_latch_offscreen(mem):
            _release_sortie_launch_offscreen(mem, step)
            return None
        return step
    mem.pop('sortie_launch_pending', None)
    return None


def _plan_pending(mem) -> bool:
    """An adopted plan still has an order that can run, or one waiting on a
    capture that a marching unit is making.

    Orders that can never run (source lost, capture nobody is making) kept
    off-chart sorties (retake, staffing) off for an hour in g407.
    """
    status = _plan_region(mem).get('orders') or {}
    owned = _owned(mem)
    sorties = _world(mem).get('sorties') or {}
    plan = (_plan_region(mem).get('chart_plan') or {}).get('orders') or ()
    # A recent sortie, or a launched plan order with no sortie record to age.
    heading = _en_route(mem)[1] | {o['target'] for o in plan
                                   if status.get(o['step']) == 'launched' and o['step'] not in sorties}

    garrison = _world(mem).get('garrison') or {}

    def live(o):
        after = o.get('after') or ()
        if after and after[0] == 'captured' and after[1] not in owned:
            return after[1] in heading          # waits on a capture somebody is making
        # A source read empty cannot start the order (g438: dead ココット's J1).
        # An attack whose target is already ours can never launch either;
        # counting it live kept a stale plan of バスカビル waves pending and
        # starved the rebuild for a whole month (docich#5623).
        return (_ready(o, mem) and _source(o, mem) in owned
                and _source_list_open(o, mem)
                and (o.get('purpose') == 'move' or chart.is_boss_castle(o.get('target'))
                     or o.get('roster_probe') is True or o.get('target') not in owned)
                and not _retake_reserved(o, mem) and not _source_spare_missing(o, mem, allow_probe=True))

    return any(status.get(o['step']) in (None, 'pending') and live(o) for o in plan)


def _source_list_open(order, mem) -> bool:
    """The order's source list may be opened.

    A list last read empty is never opened (g407: the plan's どうし/ヴィーナス
    from an empty home; g438: dead ココット's J1), except by a probe order for
    a castle a transfer was sent into (chapter 3 ``routes.probe_due``): that
    list is the only receipt of the arrival. g1075 2026-10-29 11:38: the
    interim retake of リグア from グリン (recorded empty, two moves just sent
    there) was built as a probe but never started.
    """
    source = _source(order, mem)
    if (_world(mem).get('garrison') or {}).get(source) != []:
        return True
    if order.get('roster_probe') is True and (
            source in (mem.get('roster_read_due') or {})
            or order.get('source_probe') is True):
        return True   # docich#3515: a blind launch or stale-roster probe reads the list
    return order.get('source_probe') is True and routes.probe_due(mem, source)


def _boss_retry_due(order, mem) -> bool:
    """A boss sortie failed only by cancelled targets gets its remaining retries
    (g421 13:48: the tower-roof check cancelled どうし twice before #1251).

    The cancels belong to the boss cell they were counted at. A cell the chart
    no longer holds, or cancels recorded before cells were kept, leave the
    current cell untried (g1075 2026-10-29: four cancels at the cave)."""
    chapter = mem.get('chapter') or 0
    if ((_plan_region(mem).get('orders') or {}).get(order['step']) != 'failed'
            or not chart.is_boss_castle(order.get('target'))):
        return False
    cancels = (mem.get('target_cancel') or {}).get(order['step'], 0)
    cell = list(chart.castles(chapter).get(order['target']) or ())
    if cancels and (mem.get('boss_cancel_cell') or {}).get(order['step']) != cell:
        return True
    return 0 < cancels < BOSS_TARGET_CANCEL_LIMIT


BOSS_RELAUNCH_LIMIT = 2                     # boss sorties sent again per step after a march that never entered
BOSS_STALE_COOLDOWN = 3 * BOSS_ARRIVAL_LIMIT   # an exhausted step re-arms after a long wait
# Issue #4561 (3): a moving boss has no static cell, so elapsed time alone
# cannot say whether an exhausted step's next sortie would aim at a cell the
# boss still holds. The next Y-view measurement is the re-arm event; this bound
# only keeps a view that never measures again from parking the step forever.
BOSS_MEASURE_FALLBACK_TICKS = BOSS_ARRIVAL_LIMIT
# A 四季王 step whose march record expired stays 'launched' with no record, no
# overdue path and nothing that can bind an entry, so the step never runs
# again. g1163 2026-11-09 02:5x: 4-B1/4-B2 sat launched with an empty sorties
# map while 南東 was the only live site and next_order returned None.
SITE_PHANTOM_TICKS = 900                    # observations a site step may look launched without a record
SITE_STEP_REARM_COOLDOWN = 300              # between two re-arms of the same step
# A site march starts from a corner castle and can outlive two relaunch
# cycles. Keep an unentered attempt bindable after its step is sent again, so
# a late 「ボスじょうにせめこんだ!!」 is not orphaned by the overwritten record.
SITE_LATE_ENTRY_TICKS = 8 * SORTIE_BUSY_TICKS
MOVING_BOSS_LATE_ENTRY_TICKS = 21600
RETIRED_SORTIES_PER_STEP = 3


def _retire_unentered_sortie(mem, step, sortie):
    """Archive an unentered boss march before its sortie record is replaced.

    The sorties map holds one record per step. Re-sending an overdue march
    used to overwrite the old general, so his late entry matched nothing and
    the site fight never reached boss_victories (g1075: four 4-B steps cycled
    overdue for hours). Only boss targets are archived; normal castle entries
    are already bounded by the short march window.
    """
    target = sortie.get('target') or sortie.get('planned_target')
    if not chart.is_boss_castle(target) or sortie.get('status') == 'arrived':
        return
    retired = _world(mem).get('retired_sorties')
    if not isinstance(retired, dict):
        retired = _world(mem)['retired_sorties'] = {}
    rows = retired.setdefault(step, [])
    if not isinstance(rows, list):
        rows = retired[step] = []
    rows.append(deepcopy(sortie))
    del rows[:-RETIRED_SORTIES_PER_STEP]


def _site_king_down(mem, target):
    """A 四季王 site whose king's defeat is already measured.

    A measured victory is the strongest proof, but a fight that ends on the
    closing dialogue never leaves a readable 0 HP (g1163 2026-11-09: three
    sites were cleared and still attacked). The Y view's marker is the other
    measurement: the cleared site draws a pennant instead of the skull.
    """
    if (mem.get('chapter') == 4 and mem.get('boss_defeated') == 4
            and target in chart.boss_sites(4)):
        return True
    marker = (mem.get('season_sites') or {}).get(target)
    if (mem.get('chapter') == 4 and isinstance(marker, dict)
            and marker.get('state') == 'closed' and marker.get('chapter') == 4):
        return True
    return any(isinstance(victory, dict) and victory.get('site') == target
               for victory in (mem.get('boss_victories') or {}).values())


def _boss_fight_live(mem, step):
    """The boss order's entry still has an attack or battle record running."""
    return any(isinstance(record, dict) and record.get('step') == step
               for record in (_plan_region(mem).get('attack'), mem.get('battle')))


def parked_boss_steps(mem):
    """Boss steps whose march has been overdue past the stale cooldown.

    A step is parked when its order still says launched, its sortie is
    overdue (or an entered fight left no result), its bounded relaunch budget
    is spent, and the stale cooldown has elapsed. On a moving boss the elapsed
    wait is replaced by a fresh Y-view measurement (issue #4561), so the step
    is only re-armable once a new cell has actually been measured. At that
    point only _relaunch_overdue_boss can restart it, so a caller stuck in a
    menu can prioritize returning to the field map.
    """
    now = int(mem.get('tick') or 0)
    orders_status = _plan_region(mem).get('orders') or {}
    relaunches = mem.get('boss_relaunch') or {}
    reading = boss_cell_measurement(mem)
    out = []
    for step, sortie in _sorties(mem).items():
        if not isinstance(sortie, dict):
            continue
        target = sortie.get('target') or sortie.get('planned_target')
        status = sortie.get('status')
        if (orders_status.get(step) not in ('launched', 'launched_unconfirmed')
                or not chart.is_boss_castle(target)
                or status not in ('overdue', 'arrived')
                or (status == 'arrived' and _boss_fight_live(mem, step))
                or type(sortie.get('tick')) is not int
                or relaunches.get(step, 0) < BOSS_RELAUNCH_LIMIT):
            continue
        # Issue #4561 (3): a moving boss's exhausted step is parked until the
        # Y view measures again, not for a fixed number of ticks. The time
        # bound still applies where there is no measurement clock.
        stale_ready = _boss_stale_wait_ready(mem, step, reading, now)
        if stale_ready is True:
            continue
        if stale_ready is None and now - sortie['tick'] < BOSS_STALE_COOLDOWN:
            continue
        out.append(step)
    return sorted(out)


def _drop_spent_sortie_attempt(mem, step):
    """Clear a departure attempt the overdue march already spent.

    g1097 2026-11-02: チコリ's アイアイエー sortie confirmed departure at tick
    89608, the interrupted attempt was never reconciled, and the march went
    overdue at 90408. The order went back to pending and was re-picked, but
    ``execution_claimed`` still saw the attempt's ``confirmation_tick`` and
    resolved the step to ``None`` — so every castle menu was backed out of
    with a silent B and the same ``order_start`` looped for a whole month
    (launches stuck at 93). An attempt only claims its step while it carries
    a confirmation tick; an overdue sortie can never complete that attempt,
    so drop it with the rest of the launch-time state.
    """
    attempt = _flow(mem).get('sortie_attempt') or {}
    if attempt.get('step') == step and 'confirmation_tick' in attempt:
        _flow(mem).pop('sortie_attempt', None)


def _queue_overdue_location_recheck(mem, sortie):
    """An overdue sortie is not evidence that its general returned home.

    Mark only this general's cached location dirty for the next monthly
    roster-first status pass. Until their own status and castle are observed,
    neither a stale source garrison nor an expired march may make them
    eligible for another sortie.
    """
    general = sortie.get('general')
    if not isinstance(general, str) or not general:
        return
    # A post-departure camp/castle status is already direct evidence; the
    # normal observed-end path handles it instead of reopening a known row.
    if _observed_march_end(mem, sortie, sortie.get('tick')):
        return
    from ..os_layer import roster as receipts
    receipts.dirty_status(mem, [general], fields=('location',))
    unknown = _world(mem).setdefault('general_location_unknown', [])
    new = general not in unknown
    if new:
        from ..os_layer.world import mark_location_unknown
        mark_location_unknown(mem, general)
    for residents in (_world(mem).get('garrison') or {}).values():
        if isinstance(residents, list) and general in residents:
            residents.remove(general)
    if new:
        _record(mem, 'sortie_location_recheck_queued', general=general,
                reason='行軍追跡の期限超過は帰城の証拠でないため、月次の本人ステータスで所在を再確認する')


def boss_cell_measurement(mem):
    """Latest accepted Y-view boss cell for the moving-boss chapter.

    Returns ``(tick, [x, y])`` or ``None``. Only chapter 9's boss keeps moving
    between measurements; every other chapter stays on the time-based paths
    (a static boss cell needs no measurement to be trusted). A memory without
    a fresh ``boss_cell`` reading also returns ``None``, so legacy/older runs
    keep the behaviour they had before the measurement gate existed.
    """
    # A policy-chart stub (tests/hot-load) may not carry the moving-boss
    # constant; without it there is no measurement clock to gate on.
    moving = getattr(chart, 'MOVING_BOSS_CHAPTER', None)
    if moving is None or (mem.get('chapter') or 0) != moving:
        return None
    reading = mem.get('boss_cell')
    if not isinstance(reading, dict) or reading.get('chapter') != (mem.get('chapter') or 0):
        return None
    cell, tick = reading.get('cell'), reading.get('tick')
    if not isinstance(cell, (list, tuple)) or not cell or type(tick) is not int:
        return None
    return (tick, list(cell))


def _boss_reading_refreshed(reading, waited):
    """Did the Y view measure again since ``waited`` was recorded?"""
    tick, cell = reading
    return (tick > waited.get('tick', 0)
            or (waited.get('cell') is not None and cell != waited['cell']))


def _boss_stale_wait_ready(mem, step, reading, now):
    """Read-only: can an exhausted moving-boss step re-arm on a new reading?

    ``None`` means this chapter/step has no measurement clock, so the caller
    keeps its time-based cooldown. ``True``/``False`` are the measurement gate.
    Kept side-effect free because :func:`parked_boss_steps` calls it too.
    """
    if reading is None:
        return None
    waited = (mem.get('boss_stale_wait') or {}).get(step)
    if not isinstance(waited, dict):
        return None
    return (_boss_reading_refreshed(reading, waited)
            or now - waited.get('since', now) >= BOSS_MEASURE_FALLBACK_TICKS)


def _relaunch_overdue_boss(mem):
    """Send a boss order again when its march never entered the boss castle,
    or when its entry ended without a measured result.

    Only an entry ends a launched boss march (``_bind_sortie`` marks it
    arrived). g1075 2026-10-29: the v293 marker landed 6 px outside the boss
    building, アポロン camped beside it at 15:00, and 3-B1 stayed launched and
    en route for over 3000 observations with nothing left to start it. The
    order goes back to pending like a lost boss battle: its unlock, source
    and companion checks run again, and the old march stops counting.

    An arrived sortie is sent again too once its fight is over: g1075
    2026-10-30 had 4-B1 アルテミス enter 四季王城(南西) at 08:27 and 4-B4
    ヴィーナス enter 北西 at 08:41, and both steps stayed 'launched' past
    12:30 — their fights predate the season-king panel record, so no win or
    loss could ever reset them. A live battle for the step or a king already
    measured defeated keeps the sortie out of this rule.
    """
    now = int(mem.get('tick') or 0)
    status = _plan_region(mem).setdefault('orders', {})
    reading = boss_cell_measurement(mem)
    routes.staging_update(mem)
    for step, sortie in _sorties(mem).items():
        # An unconfirmed launch keeps its cell in planned_target only; g1075
        # 4-B2 カペリーニ stayed en route for 3066 ticks (2026-10-30 09:28).
        target = sortie.get('target') or sortie.get('planned_target')
        if sortie.get('status') == 'overdue':
            _drop_spent_sortie_attempt(mem, step)
        if (status.get(step) not in ('launched', 'launched_unconfirmed')
                or not chart.is_boss_castle(target)
                or type(sortie.get('tick')) is not int
                or now - sortie['tick'] < _arrival_limit(mem, sortie)):
            continue
        if routes.staging_blocks(mem, {'target': target}, sortie.get('source')):
            continue        # the staging castle sends the next wave, not this source
        relaunches = mem.setdefault('boss_relaunch', {})
        # Owner 2026-10-30: a spent relaunch budget must not park a site
        # forever. After a very long wait past the normal limit the step
        # re-arms once - the counter still bounds rapid cycles, but a chapter
        # whose kings are unmeasured can never be abandoned mid-attrition.
        stale = (sortie.get('status') == 'overdue'
                 and relaunches.get(step, 0) >= BOSS_RELAUNCH_LIMIT)
        # Issue #4561 (3): a moving boss's exhausted step waits for the next
        # Y-view measurement rather than a fixed number of ticks.
        stale_ready = _boss_stale_wait_ready(mem, step, reading, now)
        stale_ready = (stale and (stale_ready if stale_ready is not None
                                  else now - sortie['tick'] >= BOSS_STALE_COOLDOWN))
        overdue_budgeted = (sortie.get('status') == 'overdue'
                            and relaunches.get(step, 0) < BOSS_RELAUNCH_LIMIT)
        if (sortie.get('status') not in ('en_route', 'launched_unconfirmed')
                and not (sortie.get('status') == 'arrived'
                         and not _site_king_down(mem, target)
                         and not _boss_fight_live(mem, step))
                and not overdue_budgeted
                and not stale_ready):
            continue
        entered = sortie.get('status') == 'arrived'
        transition_sortie_status(sortie, SortieStatus.OVERDUE,
                                  reason='march_overdue', strict=True)
        _queue_overdue_location_recheck(mem, sortie)
        _drop_spent_sortie_attempt(mem, step)
        # The cell and the measured source list go with the record: a boss march
        # that never enters is either a wrong cell or a launch that never left
        # (g1133 2026-11-05: five boss sorties recorded as launched while the
        # world map showed a single marching unit).
        observed = {'general': sortie.get('general'), 'source': sortie.get('source'),
                    'marching': now - sortie['tick'], 'relaunches': relaunches.get(step, 0),
                    'cell': list(chart.castles(mem.get('chapter') or 0).get(target) or ()),
                    'aimed_cell': sortie.get('aimed_cell'),
                    'source_still_has_general': sortie.get('general') in
                    ((_world(mem).get('garrison') or {}).get(sortie.get('source')) or ())}
        # g1133 2026-11-05: an unentered boss march used to re-send the same
        # step at the same tile until the relaunch budget ran out (ブレッツェル
        # 2508, アテナ 2443, ベーグル 2451 observations at cell (818, 184))
        # while the wave that entered at 16:42 (ブリオッシュ) used candidate 2.
        # The parallel rotation only assigns new steps, so advance this step's
        # candidate whenever its march ends without an entry.
        probes = chart.BOSS_CELL_PROBES.get(mem.get('chapter') or 0) or ()
        assigned = mem.setdefault('boss_step_probe', {})
        index = int(assigned.get(step) or 0)
        # A candidate fixed by a measured entry is trusted only while it keeps
        # accepting armies. A wave can enter by crossing the boss building on
        # its way to an off-entry candidate, and the entry text alone cannot
        # distinguish that from an exact hit (#7005). If the pinned cell then
        # misses repeatedly, unpin it before the probe-shift check below so
        # the chapter resumes candidates instead of camping there forever.
        confirmed = chart.confirmed_boss_probe(mem)
        if not entered and probes and confirmed is not None:
            fixed_cell = chart.confirmed_boss_probe_cell(mem)
            aimed = sortie.get('aimed_probe_cell')
            uses_fixed = (type(sortie.get('aimed_probe')) is int
                          and sortie.get('aimed_probe') == confirmed)
            if (not uses_fixed and isinstance(aimed, (list, tuple)) and len(aimed) == 2
                    and fixed_cell is not None):
                uses_fixed = list(aimed) == list(fixed_cell)
            # A parallel wave launched before the pin can still be marching on
            # another candidate. Its failure says nothing about the pinned cell.
            if uses_fixed:
                misses = mem.get('boss_probe_confirmed_misses')
                misses = misses + 1 if type(misses) is int else 1
                mem['boss_probe_confirmed_misses'] = misses
                if misses >= BOSS_PROBE_CONFIRMED_OVERDUE_LIMIT:
                    mem.pop('boss_probe_confirmed', None)
                    mem.pop('boss_probe_confirmed_cell', None)
                    mem.pop('boss_probe_confirmed_misses', None)
                    _record(mem, 'boss_probe_confirmed_unfixed',
                            chart_step=step, general=sortie.get('general'),
                            observed_metric={**observed, 'probe_index': confirmed,
                                             'confirmed_cell': list(fixed_cell or ()),
                                             'overdues': misses},
                            reason='固定したボス候補への行軍が繰り返し入城しないため、固定を外して候補巡回へ戻る')
        # A candidate fixed by a measured entry is not abandoned on its first
        # miss: no shift and no budget reset until the repeated-miss rule above
        # unpins it, so BOSS_RELAUNCH_LIMIT applies as usual meanwhile.
        if (not entered and probes and index + 1 < len(probes)
                and chart.confirmed_boss_probe(mem) is None):
            assigned[step] = index + 1
            relaunches[step] = 0
            _record(mem, 'boss_cell_probe_shift', chart_step=step, general=sortie.get('general'),
                    observed_metric={**observed, 'from': index, 'to': index + 1},
                    reason='入城しないボス行軍の出し直し先を、次の候補セルへ1タイル進める')
        if relaunches.get(step, 0) >= BOSS_RELAUNCH_LIMIT:
            if not stale:
                _record(mem, 'boss_relaunch_exhausted', chart_step=step, observed_metric=observed,
                        reason='ボス出撃の出し直しが上限に達したため保留')
                # Issue #4561 (3): pin the measurement the step was exhausted
                # at. Re-arming now only happens on a newer Y-view reading.
                if reading is not None and step not in (mem.get('boss_stale_wait') or {}):
                    mem.setdefault('boss_stale_wait', {})[step] = {
                        'tick': reading[0], 'cell': reading[1], 'since': now}
                continue
            (mem.get('boss_stale_wait') or {}).pop(step, None)
            relaunches[step] = 0
            _record(mem, 'boss_relaunch_stale_retry', chart_step=step, observed_metric=observed,
                    reason='ボス出撃の出し直しが上限後も長期間進まないため、間隔を置いて出し直す')
        relaunches[step] = relaunches.get(step, 0) + 1
        for key in ('rare_card_kit', 'strong_card_kit',
                    'dropper_card_kit', 'sortie_actor_miss'):
            (mem.get(key) or {}).pop(step, None)
        for key in ('general_override', 'source_override', 'card_override'):
            (_plan_region(mem).get(key) or {}).pop(step, None)
        _plan_region(mem).setdefault('order_context', {}).pop(step, None)
        _plan_region(mem).setdefault('sortie_general', {}).pop(step, None)
        (_world(mem).get('launched_orders') or {}).pop(step, None)
        status[step] = 'pending'
        _record(mem, 'boss_sortie_overdue', chart_step=step, general=sortie.get('general'),
                observed_metric=observed, resulting_event=f'relaunch:{relaunches[step]}',
                reason=('ボス城への突入後に勝敗の実測が残らず上限を超えたため、チャートの指示から出し直す'
                        if entered else
                        'ボス城への出撃が上限の観測内に入城しないため、チャートの指示から出し直す'))


BOSS_PROBE_CONFIRMED_OVERDUE_LIMIT = 2         # pinned probe misses before it is unfixed
MARCH_RELAUNCH_LIMIT = 2                       # non-boss sorties sent again per step


def _redirect_blocked_sources(mem):
    """Re-point a pending order whose baked source lies behind an own castle.

    Owner 2026-11-02 (g1097): orders planned with source アルマムーン keep
    re-launching into オトラント, which absorbs every march toward
    クロチェット — the blocker is the real launch point, exactly the way a
    transit-continue re-issues an order from the castle its general stopped
    in. Interim candidates already prefer a clear source; this fixes orders
    whose source was baked before that preference (or by an older plan).
    Chapter 3 marches follow the road table, not the straight line, so the
    geometric check does not apply there.
    """
    chapter = mem.get('chapter') or 0
    if routes.is_road(chapter):
        return
    owned = _owned(mem) & set(chart.castles(chapter))
    overrides = _plan_region(mem).setdefault('source_override', {})
    status = _plan_region(mem).get('orders') or {}
    seen = set()
    for order in [*_orders(mem), *(_world(mem).get('launched_orders') or {}).values()]:
        step = order.get('step')
        if not step or step in seen or status.get(step) != 'pending':
            continue
        seen.add(step)
        if order.get('roster_probe') is True and order.get('source_probe') is True:
            # A read-only roster probe never marches, so a castle on the way
            # is irrelevant; re-pointing it would read the wrong list (and
            # fight _follow_general, which keeps such a probe on its source).
            continue
        source, target = order.get('source'), order.get('target')
        blocker = (source and target
                   and chart.march_blocker(chapter, source, target, owned))
        if blocker == source:
            # The source itself is not an intermediate blocker.  Treating it as
            # one re-pointed the order to the same castle and re-issued the
            # same cancelled sortie forever (ch5 8-4: カルーン→ジュメルズ,
            # blocker カルーン).
            blocker = None
        if order.get('purpose') == 'move':
            general = order.get('general')
            garrison = _world(mem).get('garrison') or {}
            if (blocker and overrides.get(step) == blocker
                    and (not general or general not in (garrison.get(blocker) or ()))):
                overrides.pop(step, None)
            continue
        if blocker and chart.is_boss_castle(target):
            blocker_names = _known_roster(mem, _world(mem).get('garrison') or {}, blocker)
            if blocker_names is not None and len(set(blocker_names)) < chart.sender_min(chapter):
                # owner 2026-12-06: clearing the override falls back to the
                # baked source, but a measured blocked source (第1話の
                # アルマムーン/ナキューメラ/ジョンリギ) can never march at the
                # boss. Keep the override so the order waits for the blocker
                # to be reinforced instead of reverting to an impossible leg.
                if (overrides.get(step) == blocker
                        and routes.order_allowed(mem, order, source)):
                    overrides.pop(step, None)
                continue
        if step in overrides:
            continue
        if blocker:
            overrides[step] = blocker
            _record(mem, 'sortie_source_march_block', chart_step=step,
                    expected_metric={'source': source, 'target': target},
                    observed_metric={'blocker': blocker},
                    reason='出撃元と目標の間に自城があり行軍がそこに吸収されるため、その城を発射元にする')


def _relaunch_overdue_march(mem):
    """Settle a non-boss march that never arrived, the way the boss rule does.

    Only an enemy-castle entry (a battle) or an own-castle roster sighting
    (transit continue) ends a recorded march. A general who died or stopped
    somewhere never observed leaves the sortie 'en_route' and the order
    'launched' forever — g1097 2026-11-02: 26 stale marches up to 40k ticks
    held a month with launches stuck at 60 while generals sat garrisoned or
    nowhere. The order goes back to pending like the boss relaunch: source,
    companion and readiness checks run again, and a missing general is simply
    not listed at the source so the launch picks somebody else. Sorties with
    no launched order (house/move) are just closed so they stop counting as
    busy marches.
    """
    now = int(mem.get('tick') or 0)
    status = _plan_region(mem).setdefault('orders', {})
    relaunches = mem.setdefault('sortie_relaunch', {})
    for step, sortie in list(_sorties(mem).items()):
        target = sortie.get('target') or sortie.get('planned_target')
        purpose = sortie.get('purpose')
        if purpose not in ('attack', 'retake'):
            purpose = ((_world(mem).get('launched_orders') or {}).get(step) or {}).get('purpose')
        transit = sortie.get('transit_to')
        settle_target = transit or target
        order_state = status.get(step)
        # docich#6483: a transit arrival rewrites ``target`` to the own castle
        # the general walked into — that castle is ours by design and must
        # never settle the attack. Check ``transit_to`` instead: a boss or
        # unowned onward target keeps the continuation alive, while an onward
        # target that has since become ours withdraws the pending continuation.
        # Plain 'arrived' records with ``launched``/``launched_unconfirmed``
        # still settle won normal-castle attacks (v764 / #4067), while a plain
        # 'arrived' residue without ``transit_to`` must never kill a re-armed
        # ``pending`` step reusing the same deterministic step id.
        can_settle = (
            order_state in ('launched', 'launched_unconfirmed')
            or sortie.get('status') in ('en_route', 'launched_unconfirmed', 'overdue')
            or (sortie.get('status') == 'arrived' and bool(transit)
                and order_state in (None, 'pending'))
        )
        if (settle_target in _owned(mem) and purpose in ('attack', 'retake')
                and not chart.is_boss_castle(settle_target)
                and can_settle
                and order_state != 'failed'):
            # A castle captured while a retake/attack was already marching:
            # g1163 2026-11-13 14:24 still settled an "enemy castle" sortie
            # into オオキク, which had been ours since 14:11. The stale order
            # only spent a launch and a destination read.
            _mark_order_failed(mem, step)
            _record(mem, 'sortie_target_owned_settled', chart_step=step,
                    general=sortie.get('general'),
                    observed_metric={'target': settle_target, 'purpose': purpose,
                                     'status': sortie.get('status')},
                    reason='目標の城がすでに自軍のため、敵城への出撃を取り下げる')
            continue
        if sortie.get('status') == 'overdue':
            # Already settled: still drop a spent attempt that claims the
            # step, or a re-picked pending order cancels in the menu forever.
            _drop_spent_sortie_attempt(mem, step)
            if _overdue_retired(mem, step, sortie, now):
                continue
            continue
        # A measured defeat or retreat on the road (battle_end's
        # sortie_road_defeat) ends the march as surely as the deadline does.
        road_defeat = type(sortie.get('road_defeat')) is int
        if (chart.is_boss_castle(target) or type(sortie.get('tick')) is not int
                or sortie.get('status') not in ('en_route', 'launched_unconfirmed')
                or (now - sortie['tick'] < _arrival_limit(mem, sortie) and not road_defeat)):
            continue
        en_route = sortie.get('status') == 'en_route'
        transition_sortie_status(sortie, SortieStatus.OVERDUE,
                                  reason='march_overdue', strict=True)
        _queue_overdue_location_recheck(mem, sortie)
        _drop_spent_sortie_attempt(mem, step)
        observed = {'general': sortie.get('general'), 'source': sortie.get('source'),
                    'target': target, 'marching': now - sortie['tick'],
                    'relaunches': relaunches.get(step, 0),
                    **({'road_defeat': True} if road_defeat else {})}
        if status.get(step) not in ('launched', 'launched_unconfirmed'):
            _record(mem, 'sortie_march_overdue_settled', chart_step=step,
                    observed_metric=observed,
                    reason='出撃が上限の観測内に決着しないため、保留中のままの行軍を済ませたものとして片付ける')
            continue
        order = (_world(mem).get('launched_orders') or {}).get(step) or {}
        if (en_route and target in _owned(mem)
                and (sortie.get('purpose') or order.get('purpose')) == 'move'):
            # g1097 2026-11-02: a move into our own castle has no arrival
            # report and nothing reads the destination's list on a
            # schedule, so every relaunch simply drained the donor —
            # アルマムーン sent ジェラート, チコリ, ピオーネ, ピスタチオ into
            # アイアイエー one after another while the earlier movers were
            # already sitting there. Close the confirmed march's order; the
            # castle stays off the move list via routes.unread_dispatches
            # until its own general list is read. An unconfirmed launch
            # still retries through the normal relaunch budget.
            _mark_order_failed(mem, step)
            _record(mem, 'sortie_move_overdue_settled', chart_step=step,
                    general=sortie.get('general'), observed_metric=observed,
                    reason='自城への移動の入城は行先の一覧でしか観測できず、出し直しても同じ確認漏れになるため、指示を閉じて行先一覧の確認へ委ねる')
            continue
        # A march whose straight path is now covered by our own castle stops
        # inside that castle and can never reach the target: re-issuing it just
        # repeats the same stall (g1163 chapter 7 2026-11-09 15:30/16:32 sent
        # アルマムーン → ロキュータ twice after レオナール had been captured on
        # that line, and アルマムーン → フィロメラ once behind ベンゴディ).
        # Close the order so the planner sorties from the blocking castle.
        source = sortie.get('source') or order.get('source')
        chapter = mem.get('chapter') or 0
        if (isinstance(source, str) and isinstance(target, str)
                and not chart.is_boss_castle(target)
                and target not in _owned(mem)
                and not routes.is_road(chapter)
                and chart.march_blocked(chapter, source, target, set(_owned(mem)))):
            _mark_order_failed(mem, step)
            _record(mem, 'sortie_march_blocked_settled', chart_step=step,
                    general=sortie.get('general'), observed_metric=observed,
                    reason='行路が自城に塞がれて入城できないため指示を閉じ、塞ぐ城からの出撃へ委ねる')
            continue
        if relaunches.get(step, 0) >= MARCH_RELAUNCH_LIMIT:
            _record(mem, 'sortie_march_relaunch_exhausted', chart_step=step,
                    observed_metric=observed,
                    reason='出撃の出し直しが上限に達したため、以後の行軍は行先の喪失確認に委ねる')
            continue
        relaunches[step] = relaunches.get(step, 0) + 1
        for key in ('rare_card_kit',
                    'strong_card_kit', 'dropper_card_kit', 'sortie_actor_miss'):
            (mem.get(key) or {}).pop(step, None)
        for key in ('general_override', 'source_override', 'card_override'):
            (_plan_region(mem).get(key) or {}).pop(step, None)
        _plan_region(mem).setdefault('order_context', {}).pop(step, None)
        _plan_region(mem).setdefault('sortie_general', {}).pop(step, None)
        (_world(mem).get('launched_orders') or {}).pop(step, None)
        status[step] = 'pending'
        _record(mem, 'sortie_march_overdue', chart_step=step, general=sortie.get('general'),
                observed_metric=observed, resulting_event=f'relaunch:{relaunches[step]}',
                reason=('出撃した将軍が目的地に着く前の戦闘で敗北・退却したため、オーダーを未発射に戻す'
                        if road_defeat else
                        '敵城への出撃が上限の観測内に入城も経由も観測されないため、オーダーを未発射に戻す'))


SPENT_SORTIE_TICKS = SITE_LATE_ENTRY_TICKS   # keep an attempt bindable as long as a late site entry
SPENT_SORTIE_EXPIRE_LIMIT = 8                 # records forgotten per observation


OVERDUE_RETENTION_TICKS = 900     # a settled march stays this long for rechecks


def _overdue_retired(mem, step, sortie, now) -> bool:
    """Forget an overdue sortie once nothing can still use its record.

    A settled march kept its entry forever: g1163 2026-11-12 19:0x held eight
    ``オシロガ>ドンドン`` overdue records from a wave that had long since been
    decided, one of them with no target at all. The location recheck and the
    launch audit read the first few minutes only, so the record is dropped
    after ``OVERDUE_RETENTION_TICKS`` unless a recheck still points at it.
    """
    tick = sortie.get('tick')
    if type(tick) is not int or now - tick < OVERDUE_RETENTION_TICKS:
        return False
    if ((_plan_region(mem).get('orders') or {}).get(step) == 'launched'
            or chart.is_boss_castle(sortie.get('target'))):
        return False                       # the order may still settle this step
    if (_flow(mem).get('location_recheck') or {}).get(step):
        return False
    _sorties(mem).pop(step, None)
    _record(mem, 'sortie_overdue_retired', chart_step=step,
            general=sortie.get('general'), observed_metric={'target': sortie.get('target'),
                                                            'marching': now - tick},
            reason='決着済みの行軍記録を保持期限後に片付ける（行先確認の対象でないもの）')
    return True


def _observed_march_end(mem, sortie, tick):
    """Did the general's own status panel, read after departure, end the march?

    A sortie record is normally aged out by tick alone, but g1133 2026-11-06
    showed デュオニソス retreat from a field encounter and camp while his boss
    sortie (tick 106559) stayed 'en_route' until the 3200-tick window: the
    monthly status read キャンプしています at tick 107151 and nothing used it.
    A measured camp or castle residence after the departure tick proves the
    march is over, so the general can rejoin the wave immediately. A reading
    from before the departure, or a 'march' reading, proves nothing.
    """
    if type(tick) is not int:
        return False
    rows = (mem.get('general_statuses') or {}).get('statuses')
    row = rows.get(sortie.get('general')) if isinstance(rows, dict) else None
    if (not isinstance(row, dict) or row.get('location_observed') is not True
            or type(row.get('tick')) is not int or row['tick'] < tick):
        return False
    return row.get('location') in ('camp', 'castle')


def _refresh_live_marches(mem):
    """A status panel that still says しんぐんちゅうです keeps the march alive.

    The fixed windows (LONG_MARCH_TICKS for the bind, SPENT_SORTIE_TICKS for
    expiry) assume a march ends within them, but g1133 2026-11-06 read
    しんぐんちゅうです at ticks 111501-111545 for boss sorties launched at
    109756-110373: ナストリーニ (306 cells), ヘーゼル (428), デーメーテール
    (1015) were all still walking near the 2400-tick relaunch window, which
    would have re-sent them while they were on the road and orphaned their
    late entry. A measured march reading after departure is positive evidence
    that the march is alive, so restart its age anchor at the reading. Only an
    observed camp/castle ends it (_observed_march_end); an old reading cannot
    extend anything.
    """
    rows = (mem.get('general_statuses') or {}).get('statuses')
    if not isinstance(rows, dict):
        return
    refreshed = 0
    for sortie in _sorties(mem).values():
        if (not isinstance(sortie, dict)
                or sortie.get('status') not in ('en_route', 'launched_unconfirmed')):
            continue
        tick = sortie.get('tick')
        row = rows.get(sortie.get('general'))
        if (type(tick) is not int or not isinstance(row, dict)
                or row.get('location_observed') is not True
                or row.get('location') != 'march'
                or type(row.get('tick')) is not int or row['tick'] <= tick):
            continue
        sortie['tick'] = row['tick']
        refreshed += 1
    if refreshed:
        _record(mem, 'sortie_march_refreshed',
                observed_metric={'refreshed': refreshed,
                                 'remaining': len(_sorties(mem))},
                reason='出撃後に行軍中を実測したため行軍記録の期限を更新する')


SITE_END_REARM_LIMIT = 2        # a site step reopened from an observed return per month


def _rearm_site_step_after_return(mem, step, sortie, general):
    """Reopen a 四季王 step whose march ended in a castle other than its target.

    ``_observed_march_end`` already treats a post-departure 在城 reading as the
    end of the march, but a confirmed site launch was only discarded: the order
    stayed 'launched' until ``SITE_PHANTOM_TICKS`` (900 observations) or the
    next Y-view reconciliation re-armed it (live g1342 2026-11-25 02:15:49
    4-B2: エシャロット read 在城 at 02:26:12, re-armed only at 02:31:43). The
    general came back without reaching the site, so the step can be offered
    again at once. A camp/castle *at* the target is the siege itself and is
    left alone; a won king is skipped through ``_site_king_down``. Bounded per
    step per month and spaced by the existing site cooldown.
    """
    if (mem.get('chapter') or 0) != 4:
        return False
    target = sortie.get('target')
    if (target not in chart.boss_sites(4) or _site_king_down(mem, target)
            or _boss_fight_live(mem, step)):
        return False
    status = (_plan_region(mem).get('orders') or {}).get(step)
    if status not in ('launched', 'launched_unconfirmed'):
        return False
    rows = (mem.get('general_statuses') or {}).get('statuses') or {}
    row = rows.get(general) if isinstance(rows, dict) else None
    if (not isinstance(row, dict) or row.get('location_observed') is not True
            or row.get('location') != 'castle'):
        return False
    marker = row.get('marker') if isinstance(row.get('marker'), dict) else {}
    landed = marker.get('castle_candidate')
    # A camp/castle on the target site is the siege the boss flow owns; only a
    # measured return to a different castle re-opens the step.
    if not isinstance(landed, str) or landed == target or landed not in chart.castles(4):
        return False
    now, month = int(mem.get('tick') or 0), mem.get('month')
    rearmed = mem.setdefault('site_step_rearm', {})
    last = rearmed.get(step)
    if type(last) is int and now - last < SITE_STEP_REARM_COOLDOWN:
        return False
    counts = mem.setdefault('site_end_rearm', {})
    entry = counts.get(step)
    if not isinstance(entry, dict) or entry.get('month') != month:
        entry = {'month': month, 'count': 0}
    if entry['count'] >= SITE_END_REARM_LIMIT:
        return False
    entry['count'] += 1
    counts[step] = entry
    rearmed[step] = now
    _plan_region(mem).setdefault('orders', {})[step] = 'pending'
    for key in ('rare_card_kit', 'strong_card_kit', 'dropper_card_kit', 'sortie_actor_miss'):
        (mem.get(key) or {}).pop(step, None)
    for key in ('general_override', 'source_override', 'card_override'):
        (_plan_region(mem).get(key) or {}).pop(step, None)
    (_plan_region(mem).get('order_context') or {}).pop(step, None)
    (_plan_region(mem).get('sortie_general') or {}).pop(step, None)
    (_world(mem).get('launched_orders') or {}).pop(step, None)
    for name, launch in list((_world(mem).get('launched') or {}).items()):
        if isinstance(launch, dict) and launch.get('step') == step:
            _world(mem)['launched'].pop(name, None)
    clear_sortie_launch_priority(mem, step)
    _record(mem, 'site_step_ended_rearmed', chart_step=step, general=general,
            observed_metric={'site': target, 'landed': landed,
                             'count': entry['count'], 'month': month},
            resulting_event=f'rearm:{step}',
            reason='撃破実測のない四季王stepの将軍が別の城へ戻って行軍が終わったため、次の出撃のために開き直す')
    return True


def _expire_spent_sorties(mem):
    """Expire stale march records without fabricating a return to the source.

    An unobserved end makes the general's *location* dirty for the next
    monthly individual-status pass. Keep them unavailable until a real status
    or source roster observation establishes their whereabouts. A measured
    post-departure camp/castle status can still finish the record immediately.

    docich#3515: when that end is observed for a launch that was never
    confirmed (blind/kept boss probe), the order is reopened at once instead
    of stranding it launched with no sortie. A confirmed launch (marker or
    roster-gone) that retreated keeps the #3500 behaviour: discard and return,
    no reopen.
    """
    now = int(mem.get('tick') or 0)
    sorties = _world(mem).get('sorties') or {}
    garrison = _world(mem).get('garrison') or {}
    placed = {g for names in garrison.values() for g in (names or ())}
    # A step the current plan still offers keeps its record: the retry and
    # roster-reprobe paths bind through it (chapter 4 sites).
    planned = {o.get('step') for o in _orders(mem)}
    planned |= set((_world(mem).get('launched_orders') or {}))
    expired = 0
    ended = 0
    for step, sortie in list(sorties.items()):
        if expired + ended >= SPENT_SORTIE_EXPIRE_LIMIT:
            break
        # A march cannot still be running past the bindable window: an
        # en_route/launched_unconfirmed record that old is a zombie left by a
        # lost battle or a re-send (g1133 2026-11-05: グレナデン sat
        # launched_unconfirmed for 5115 observations and held his name out of
        # every wave). Expire it with the overdue ones.
        if (not isinstance(sortie, dict)
                or sortie.get('status') not in ('overdue', 'en_route', 'launched_unconfirmed')):
            continue
        tick = sortie.get('tick')
        # A measured camp/castle reading after departure ends the march now,
        # without waiting for the tick window (see _observed_march_end).
        measured = _observed_march_end(mem, sortie, tick)
        if not measured:
            if type(tick) is not int or now - tick < SPENT_SORTIE_TICKS:
                continue
            # A planned step keeps its record only while a late entry could still
            # bind (the chapter-4 site retry reads it). Past twice the bindable
            # window nothing can bind: g1133 2026-11-05 kept グレナデン
            # launched_unconfirmed for 9689 observations because every plan still
            # listed the step, and the release path only touches 'launched' orders.
            if step in planned and now - tick < 2 * SPENT_SORTIE_TICKS:
                continue
        if not measured:
            _queue_overdue_location_recheck(mem, sortie)
        general, source = sortie.get('general'), sortie.get('source')
        target = sortie.get('target')
        order = (_world(mem).get('launched_orders') or {}).get(step) or {}
        rows = (mem.get('general_statuses') or {}).get('statuses') or {}
        row = rows.get(general) if isinstance(rows, dict) else None
        arrived_move = bool(
            measured and target and target in _owned(mem)
            and (sortie.get('purpose') or order.get('purpose')) == 'move'
            and isinstance(row, dict) and row.get('location') == 'castle'
            and row.get('location_observed') is True and row.get('castle') == target)
        if arrived_move:
            # A move into our own castle draws neither a unit marker nor an
            # entry message; the general's status naming the destination is
            # the successful arrival, not proof that the launch never happened.
            transition_sortie_status(sortie, SortieStatus.ARRIVED,
                                  reason='arrival_observed', strict=True)
            sortie['launch_confirmed'] = True
            (_flow(mem).get('launch_probe') or {}).pop(step, None)
            (_flow(mem).get('launch_miss') or {}).pop(step, None)
            order_state = (_plan_region(mem).get('orders') or {}).get(step)
            if order_state in ('launched', 'launched_unconfirmed'):
                _mark_order_failed(mem, step)
            _record(mem, 'sortie_move_arrival_observed', chart_step=step, general=general,
                    observed_metric={'general': general, 'source': source, 'target': target,
                                     'castle': row.get('castle'), 'status_tick': row.get('tick')},
                    reason='自城への移動で本人のステータスが行先の在城を示したため到着を確認し、未発射として巻き戻さない')
            continue
        sorties.pop(step, None)
        if measured:
            # docich#3515: a camp/castle reading for a kept/blind launch
            # proves the general never left (or never confirmed). Reopen the
            # order at once so the wave re-sends this month instead of
            # waiting for _arrival_limit. No probe means the launch was
            # already confirmed: a retreat discards only.
            probe = (_flow(mem).get('launch_probe') or {}).get(step) or {}
            order_state = (_plan_region(mem).get('orders') or {}).get(step)
            # docich#5626: a 'launched_unconfirmed' order is itself an
            # unconfirmed launch — a measured camp/castle end must reopen it
            # the same way instead of stranding the step with no record
            # (live g1342 ch8 14-5: ポワソン->いちじょうだに stayed
            # launched_unconfirmed; the retry and re-arm paths only cover
            # chapter-4 sites and boss castles).
            unconfirmed = bool(sortie.get('launch_kept') or probe.get('kept') or probe.get('blind')
                               or order_state == 'launched_unconfirmed')
            if unconfirmed and order_state in ('launched', 'launched_unconfirmed'):
                # Mirrors flows.map.LAUNCH_MISS_LIMIT; strategy must not import
                # flows (layers test), so the budget lives here.  A plain
                # launched_unconfirmed order means the destination picker closed
                # before any send was journaled: seeing the general back home is
                # the expected cancellation, not evidence that a confirmed
                # launch failed, so it reopens without spending that budget.
                _MISS_LIMIT = 2
                misses = _flow(mem).setdefault('launch_miss', {})
                sent_unconfirmed = bool(sortie.get('launch_kept') or probe.get('kept') or probe.get('blind'))
                if sent_unconfirmed:
                    misses[step] = int(misses.get(step) or 0) + 1
                for key in ('rare_card_kit',
                            'strong_card_kit', 'dropper_card_kit', 'sortie_actor_miss'):
                    (mem.get(key) or {}).pop(step, None)
                for key in ('general_override', 'source_override', 'card_override'):
                    (_plan_region(mem).get(key) or {}).pop(step, None)
                _plan_region(mem).setdefault('order_context', {}).pop(step, None)
                _plan_region(mem).setdefault('sortie_general', {}).pop(step, None)
                if step in {o.get('step') for o in _orders(mem)}:
                    # An in-plan step re-arms through the plan itself; a
                    # dead-plan step re-enters only via next_order's retry
                    # list, which reads this copy (docich#5626).
                    (_world(mem).get('launched_orders') or {}).pop(step, None)
                for target, entry in list((_world(mem).get('launched') or {}).items()):
                    if isinstance(entry, dict) and entry.get('step') == step:
                        _world(mem)['launched'].pop(target, None)
                clear_sortie_launch_priority(mem, step)
                rows = (mem.get('general_statuses') or {}).get('statuses') or {}
                row = rows.get(general) if isinstance(rows, dict) else None
                observed = {'general': general, 'source': source, 'target': sortie.get('target'),
                            'location': row.get('location') if isinstance(row, dict) else None,
                            'status_tick': row.get('tick') if isinstance(row, dict) else None,
                            'misses': misses.get(step, 0),
                            'sent_unconfirmed': sent_unconfirmed}
                if sent_unconfirmed and misses[step] >= _MISS_LIMIT:
                    _mark_order_failed(mem, step)
                    _record(mem, 'sortie_launch_failed', chart_step=step, general=general,
                            deviation_reason='出撃確定後に部隊が現れない',
                            observed_metric=observed,
                            reason='野営・在城を実測したが出撃が未発射のため再試行の上限に達し指示を失敗にする')
                else:
                    _plan_region(mem).setdefault('orders', {})[step] = 'pending'
                    _record(mem, 'sortie_launch_unverified', chart_step=step, general=general,
                            observed_metric=observed, resulting_event='order_reopened',
                            reason=('出撃先選択が送信前に閉じた取消であり、実測の帰城を発進失敗として数えず出撃を開き直す'
                                    if not sent_unconfirmed else
                                    '出撃後の野営・在城を実測し出撃が成立していないため出撃を未発射に戻す'))
            else:
                # A confirmed site march that came back to another castle is a
                # retreat/lost road fight: the step can run again now instead
                # of waiting for the phantom/ledger reconciliation.
                _rearm_site_step_after_return(mem, step, sortie, general)
        if (general and general != NAME and general not in placed
                and source in chart.castles(mem.get('chapter') or 0)
                and measured):
            # Retain the previously established observed-end behavior; a
            # timeout alone must never manufacture a source resident.
            # A recruit leaves the staging castle's list unread; rebuilt from this
            # one name it would read as a castle the hero has left (g1754
            # 2026-12-22 17:05). The next order reads everyone there.
            staging = chart.boss_staging(mem.get('chapter') or 0)
            if (not isinstance(garrison.get(source), list)
                    and not (staging and staging['castle'] == source)):
                garrison[source] = []
            if isinstance(garrison.get(source), list) and general not in garrison[source]:
                garrison[source].append(general)
            # #4415: this is bookkeeping, not a fresh roster read. Without
            # dropping the page timestamp a write-back after a general was
            # marked lost could be mistaken for his return (boss_pursuit.track).
            (_world(mem).get('garrison_observed_at') or {}).pop(source, None)
            placed.add(general)
        if measured:
            ended += 1
        else:
            expired += 1
    if expired:
        _record(mem, 'sortie_record_expired',
                observed_metric={'expired': expired, 'remaining': len(sorties)},
                reason='期限超過の行軍記録を破棄し、所在未確認の将軍は月次確認の対象に残す')
    if ended:
        _record(mem, 'sortie_record_observed_ended',
                observed_metric={'ended': ended, 'remaining': len(sorties)},
                reason='野営・在城を実測したため行軍の終了とみなし、将軍を出撃元の名簿へ戻す')


def _rearm_phantom_site_steps(mem):
    """Re-open a chapter 4 site step whose march record vanished.

    Clearing only the bookkeeping is safe: a site the Y view measured closed is
    still blocked by ``_site_king_down``, and a live record, live fight or fresh
    step is left alone. The bounded cooldown keeps a step from being re-armed
    on every observation.
    """
    if (mem.get('chapter') or 0) != 4:
        return
    status = _plan_region(mem).get('orders') or {}
    sorties = _world(mem).get('sorties') or {}
    now = int(mem.get('tick') or 0)
    started = mem.get('order_start_tick') or {}
    rearmed = mem.setdefault('site_step_rearm', {})
    for order in chart.orders(4):
        step, target = order.get('step'), order.get('target')
        if (status.get(step) != 'launched' or target not in chart.boss_sites(4)
                or step in sorties or _boss_fight_live(mem, step)
                or _site_king_down(mem, target)):
            continue
        tick = started.get(step)
        if type(tick) is not int or now - tick < SITE_PHANTOM_TICKS:
            continue
        last = rearmed.get(step)
        if type(last) is int and now - last < SITE_STEP_REARM_COOLDOWN:
            continue
        rearmed[step] = now
        status[step] = 'pending'
        _record(mem, 'site_step_rearmed', chart_step=step, general=order.get('general'),
                observed_metric={'site': target, 'launched_for': now - tick,
                                 'sorties': sorted(sorties)},
                resulting_event=f'rearm:{step}',
                reason='撃破実測のない四季王stepの行軍記録が消えていたため、次の出撃のために開き直す')


SITE_FAILED_REARM_COOLDOWN = 600            # ticks between two re-arms of a failed site step
SITE_FAILED_REARM_LIMIT = 3                 # failed site steps re-armed per step per month


def _rearm_failed_site_steps(mem):
    """Re-open a failed chapter 4 site step whose king is still alive.

    g1342 2026-11-25: 4-B1 (南西) read 'failed' in every chart_history entry
    while its skull stayed visible; ``next_order`` skips a failed step and
    nothing re-armed a base site step (the boss-castle re-arm only walks the
    rebuilt plan's orders), so 南西 was reachable only through LLM steps whose
    wait timers restart every replan. Only a site the Y view still shows alive
    (``_boss_target_unlocked``) comes back, bounded per month with a cooldown,
    and the failed attempt's actor/source/wait bookkeeping is not carried over.
    """
    if (mem.get('chapter') or 0) != 4:
        return
    status = _plan_region(mem).get('orders') or {}
    now = int(mem.get('tick') or 0)
    month = mem.get('month')
    book = mem.get('site_failed_rearm')
    if not isinstance(book, dict):
        book = mem['site_failed_rearm'] = {}
    for order in chart.orders(4):
        step, target = order.get('step'), order.get('target')
        if (status.get(step) != 'failed' or target not in chart.boss_sites(4)
                or _site_king_down(mem, target) or not _season_site_skull_visible(mem, target)
                or not _boss_target_unlocked(order, mem)):
            continue
        entry = book.get(step)
        if not isinstance(entry, dict) or entry.get('month') != month:
            entry = {'month': month, 'count': 0, 'tick': now - SITE_FAILED_REARM_COOLDOWN}
        if (entry['count'] >= SITE_FAILED_REARM_LIMIT
                or now - entry['tick'] < SITE_FAILED_REARM_COOLDOWN):
            continue
        entry['count'] += 1
        entry['tick'] = now
        book[step] = entry
        status[step] = 'pending'
        for key in ('general_override', 'source_override', 'card_override'):
            (_plan_region(mem).get(key) or {}).pop(step, None)
        (_plan_region(mem).get('order_context') or {}).pop(step, None)
        (_plan_region(mem).get('sortie_general') or {}).pop(step, None)
        for key in ('boss_companion_source_wait', 'boss_companion_source_wait_expired'):
            (mem.get(key) or {}).pop(step, None)
        _flow(mem).get('boss_companion_wait_expired', {}).pop(step, None)
        _flow(mem).get('boss_companion_wait', {}).pop(step, None)
        _record(mem, 'site_failed_step_rearmed', chart_step=step, general=order.get('general'),
                observed_metric={'site': target, 'count': entry['count'], 'month': month},
                resulting_event=f'rearm:{step}',
                reason='ドクロが見える四季王stepが失敗のまま残り出撃されないため、月内の上限付きで開き直す')
    if len(book) > 32:
        for key in list(book)[:-32]:
            book.pop(key, None)


def site_companion_reserve(mem):
    """Generals a pending 四季王 site sortie needs; interim moves must leave them.

    g1342 2026-11-25 01:12:59: the only eligible companion (ポセイドン) sat at
    アルマムーン while 4-B2 waited out a cancelled-departure gate, and the
    garrison rotation moved him to ネクスドリア. 4-B2 then had no companion
    anywhere and started a fresh wait. The reserve is the first eligible
    companion in the shared weak-first boss order, one per live site.
    """
    if (mem.get('chapter') or 0) != 4:
        return set()
    status = _plan_region(mem).get('orders') or {}
    garrison = _world(mem).get('garrison') or {}
    live = [o for o in chart.orders(4)
            if o.get('target') in chart.boss_sites(4)
            and status.get(o['step']) in (None, 'pending')
            and not _site_king_down(mem, o['target'])
            and _boss_target_unlocked(o, mem)]
    reserved = set()
    for order in live:
        castle = _boss_companion_source(order, mem)
        names = _order_hero_alternatives(order, mem, garrison.get(castle)) if castle else []
        for name in names:
            if name not in reserved:
                reserved.add(name)
                break
    return reserved


BOSS_PHANTOM_TICKS = 2 * BOSS_ARRIVAL_LIMIT   # grace before a launch-less boss step re-arms
BOSS_STEP_REARM_COOLDOWN = 300


def _rearm_phantom_boss_steps(mem):
    """Re-open a boss step whose march record vanished.

    A boss order marked launched with no sortie record can never finish: the
    overdue relaunch and the expiry both work on a sortie, so the step keeps
    the boss target reserved forever (g1163 chapter 6 2026-11-09 12:47:
    A:bf8c3dee:M256898 stayed launched with no sortie while every other boss
    wave waited behind it). Clearing only the bookkeeping is safe: a live
    sortie, a live fight or a fresh step is left alone, and the same bounded
    cooldown keeps a step from re-arming on every observation.
    """
    if (mem.get('chapter') or 0) == 4:
        return          # chapter 4's sites have their own re-arm and king rules
    status = _plan_region(mem).get('orders') or {}
    sorties = _world(mem).get('sorties') or {}
    now = int(mem.get('tick') or 0)
    started = mem.get('order_start_tick') or {}
    rearmed = mem.setdefault('boss_step_rearm', {})
    for order in _orders(mem):
        step, target = order.get('step'), order.get('target')
        # 'launched_unconfirmed' orphans the same way once the spend-expiry
        # drops the sortie record: g1190 2026-11-21 イデ！→ボス stayed
        # launched_unconfirmed ~800 ticks after the record vanished, so no
        # wave could restart (#4832). Treat it like a phantom launch.
        if (status.get(step) not in ('launched', 'launched_unconfirmed')
                or not chart.is_boss_castle(target)
                or step in sorties or _boss_fight_live(mem, step)):
            continue
        tick = started.get(step)
        if type(tick) is not int or now - tick < BOSS_PHANTOM_TICKS:
            continue
        last = rearmed.get(step)
        if type(last) is int and now - last < BOSS_STEP_REARM_COOLDOWN:
            continue
        rearmed[step] = now
        status[step] = 'pending'
        _record(mem, 'boss_step_rearmed', chart_step=step, general=order.get('general'),
                observed_metric={'target': target, 'launched_for': now - tick,
                                 'sorties': sorted(sorties)},
                resulting_event=f'rearm:{step}',
                reason='行軍記録が消えたボスstepは完了できないため、次の出撃のために開き直す')


CAMPAIGN_STEP_REARM_COOLDOWN = 300


def _rearm_phantom_campaign_steps(mem):
    """Re-open a non-boss launched order whose march record vanished.

    The same bookkeeping hole the boss/site rules close exists for generated
    attack/move orders: every completion path reads a sortie record, while a
    launch-less ``launched`` row reserves its target forever. Use the measured
    route estimate, doubled, before treating the missing record as a phantom;
    live records, fresh orders and live fights are left alone.
    """
    status = _plan_region(mem).get('orders') or {}
    sorties = _world(mem).get('sorties') or {}
    now = int(mem.get('tick') or 0)
    started = mem.get('order_start_tick') or {}
    rearmed = mem.setdefault('campaign_step_rearm', {})
    first_seen = mem.setdefault('campaign_step_phantom_seen', {})
    for order in _orders(mem):
        if not isinstance(order, dict):
            continue
        step, target = order.get('step'), order.get('target')
        if (status.get(step) not in ('launched', 'launched_unconfirmed')
                or not isinstance(step, str) or not isinstance(target, str)
                or chart.is_boss_castle(target)
                or (mem.get('chapter') == 4 and target in chart.boss_sites(4))
                or step in sorties or _boss_fight_live(mem, step)):
            continue
        if int((mem.get('sortie_relaunch') or {}).get(step) or 0) >= MARCH_RELAUNCH_LIMIT:
            continue
        tick = started.get(step)
        launch = (_world(mem).get('launched_orders') or {}).get(step) or {}
        if type(tick) is not int and isinstance(launch, dict):
            # Pre-bound states may already have lost order_start_tick. The
            # confirmed launch snapshot carries its own timestamp; failing
            # that, a full start history means this row was evicted rather
            # than never instrumented. Sparse fixture/bookkeeping without
            # either fact is not proof of age.
            binding = launch.get('departure_binding') or {}
            for candidate in (launch.get('tick'), launch.get('confirm_tick'),
                              binding.get('confirm_tick')):
                if type(candidate) is int:
                    tick = candidate
                    break
        limit = 2 * march_arrival_limit(mem, order)
        if type(tick) is not int:
            if len(started) >= 40:
                launched_for = limit
            else:
                # Hot-loaded pre-instrumentation state can have neither a start
                # tick nor a launch snapshot. Do not guess that it is already
                # old; age only the time this version has continuously observed
                # the same launch-less row. Otherwise the sparse bookkeeping
                # guard itself becomes a permanent phantom (#6403).
                seen = first_seen.get(step)
                if type(seen) is not int:
                    first_seen[step] = now
                    continue
                launched_for = now - seen
        else:
            first_seen.pop(step, None)
            launched_for = now - tick
        if launched_for < limit:
            continue
        last = rearmed.get(step)
        if type(last) is int and now - last < CAMPAIGN_STEP_REARM_COOLDOWN:
            continue
        rearmed[step] = now
        first_seen.pop(step, None)
        status[step] = 'pending'
        # Match the overdue-march relaunch cleanup: the next attempt must be
        # free to pick a different general/source/cards, and the stale target
        # reservation must not keep the castle occupied behind the scenes.
        for key in ('rare_card_kit', 'strong_card_kit', 'dropper_card_kit', 'sortie_actor_miss'):
            (mem.get(key) or {}).pop(step, None)
        for key in ('general_override', 'source_override', 'card_override'):
            (_plan_region(mem).get(key) or {}).pop(step, None)
        _plan_region(mem).setdefault('order_context', {}).pop(step, None)
        _plan_region(mem).setdefault('sortie_general', {}).pop(step, None)
        (_world(mem).get('launched_orders') or {}).pop(step, None)
        for target_name, entry in list((_world(mem).get('launched') or {}).items()):
            if isinstance(entry, dict) and entry.get('step') == step:
                _world(mem)['launched'].pop(target_name, None)
        clear_sortie_launch_priority(mem, step)
        _record(mem, 'campaign_step_rearmed', chart_step=step, general=order.get('general'),
                observed_metric={'target': target, 'source': order.get('source'),
                                 'launched_for': launched_for, 'limit': limit,
                                 'start_tick_present': type(started.get(step)) is int,
                                 'sorties': sorted(sorties)},
                resulting_event=f'rearm:{step}',
                reason='行軍記録が消えた出撃stepは完了できないため、経路の倍の猶予後に開き直す')


def _clear_stale_pending_overrides(mem):
    """Drop stale general_override entries on unstarted pending orders (#4849).

    A cancelled/interrupted move or rebuilt mechanical plan can keep an old
    ``general_override[step]`` pointing at a general who has already left the
    source castle (g1190 ch9 34-x..35-12: all 8 イソ->イデ！ orders were
    pinned to シフォン/チキータ even though 8 other generals stood at イソ,
    so ``_source_spare_missing`` rejected every order forever). Only clear
    when the order is unstarted (not active, status None/'pending', no live
    sortie) and the source castle's confirmed garrison does not hold the
    overridden general.
    """
    overrides = _plan_region(mem).get('general_override')
    if not isinstance(overrides, dict) or not overrides:
        return []
    status = _plan_region(mem).get('orders') or {}
    active = _plan_region(mem).get('active')
    sorties = _world(mem).get('sorties') or {}
    garrison = _world(mem).get('garrison') or {}
    unavailable = _en_route(mem)[0] | set(_world(mem).get('general_location_unknown') or ())
    current = list(_orders(mem))
    steps = {o['step'] for o in current if isinstance(o, dict) and o.get('step')}
    retries = [o for step, o in (_world(mem).get('launched_orders') or {}).items()
               if step not in steps and status.get(step) == 'pending']
    cleared = []
    for order in (*current, *retries):
        if not isinstance(order, dict):
            continue
        step = order.get('step')
        override = overrides.get(step)
        if not isinstance(override, str) or not override or step == active:
            continue
        if status.get(step) not in (None, 'pending'):
            continue
        sortie = sorties.get(step)
        if isinstance(sortie, dict) and sortie.get('status') in ('en_route', 'launched_unconfirmed'):
            continue
        source = _source(order, mem)
        present = garrison.get(source)
        if not isinstance(present, (list, tuple)):
            continue
        partial = (_world(mem).get('garrison_partial') or {}).get(source) or ()
        if override in present or override in partial or override in unavailable:
            continue
        overrides.pop(step, None)
        cleared.append(step)
        _record(mem, 'stale_general_override_cleared', chart_step=step,
                general=order.get('general'), target=order.get('target'),
                observed_metric={'stale_override': override, 'source': source,
                                 'present': list(present)[:8]},
                reason='未発射注文に残った不在将軍のgeneral_overrideを解除し、現在の駐留将軍で出撃可能にする')
    return cleared


# docich#5077: a boss-phase order must reach ``order_start`` inside a bounded
# wait. While the phase holds, the map's repeated foreground work (world-map
# survey, SELECT refocus, camp hunts) yields one frame per starvation episode
# so the dispatch block can run ``next_order`` and start it. The wait used to
# be unbounded: g1190 ch1 9-10 sat 600 s / 5,622 observations with two
# startable move orders pending and zero ``order_start``.
# docich#5125: the same wait is now measured in every phase so the audit can
# see starvation in contested months too (g1314 ch10 94-9: ~16 pending orders,
# zero ``order_start``); only the yield stays boss-phase-only.
ORDER_DISPATCH_STARVE_TICKS = 60   # observations (~90 s) a pending order may wait undispatched
# docich#6034: outside the boss phase the same starvation now yields the
# repeated foreground work too, but only for a bounded burst per episode —
# a normal-phase dispatch that still has not started after this many yielded
# observations hands the frames back so recall/repair/survey are never
# parked (#5125 intent kept).
ORDER_DISPATCH_STARVE_YIELD_LIMIT = 40


def _dispatch_hold_active(mem):
    """A deliberate start cooldown is in flight — not starvation evidence.

    ``map_step`` stamps ``order_dispatch_hold`` when it returns an order but
    defers the start on ``_order_start_due``'s backoff or the sortie-retry
    band. While that hold is fresh the pending order is waiting on purpose,
    so the starvation clock must not record or yield for it (docich#6034).
    """
    hold = mem.get('order_dispatch_hold')
    if not isinstance(hold, dict):
        return False
    until = hold.get('until')
    tick = int(mem.get('tick') or 0)
    if type(until) is int and tick <= until:
        return True
    mem.pop('order_dispatch_hold', None)
    return False


def boss_only_phase(mem) -> bool:
    """Every non-boss castle held and a boss site still enemy.

    The engine twin of ``month_audit._boss_phase``: the dispatch guarantee
    below arms on the same phase the audit measures boss-battle gaps on.
    Chapter 9's moving boss is outside the castle table, so its remaining
    site is by construction unowned and the normal-castle check is what
    bounds the phase there.
    """
    chapter = mem.get('chapter') or 0
    if type(chapter) is not int or chapter <= 0 or mem.get('boss_defeated') == chapter:
        return False
    castles = set(chart.castles(chapter) or ())
    bosses = set(chart.boss_sites(chapter) or ())
    if not castles or not bosses:
        return False
    owned = set(_owned(mem)) - set(mem.get('lost') or ())
    normal = castles - bosses
    return bool(normal) and normal <= owned and bool(bosses - owned)


BOSS_SOLE_CONSOLIDATION_LIMIT = 2   # singleton consolidation moves started per chapter


def boss_sole_starved(mem) -> bool:
    """Boss-only endgame with no measured castle able to keep a defender.

    Unknown rosters are not evidence of starvation: their read-only probes
    must run before the bounded one-castle exception below is even considered.
    Chapter 9 is excluded because its owner-approved guard-free rule already
    lets the road send a singleton.
    """
    chapter = mem.get('chapter') or 0
    if not boss_only_phase(mem) or chart.guard_free(chapter):
        return False
    owned = _owned(mem) & set(chart.castles(chapter) or ())
    if not owned:
        return False
    busy = _en_route(mem)[0] | set(_world(mem).get('general_location_unknown') or ())
    garrison = _world(mem).get('garrison') or {}
    counts = []
    for castle in owned:
        names = _known_roster(mem, garrison, castle)
        if names is None:
            # An unread roster is not proof that the castle is singleton, but
            # it must not veto the bounded recovery clock forever either: the
            # BOSS_SOLE_STARVED_TICKS wait is itself the grace period in which
            # roster probes/monthly status can replace the missing evidence.
            # Donor/target selection still requires complete rosters below.
            continue
        counts.append(len(set(names or ()) - busy))
    if not counts:
        return False
    return all(count <= 1 for count in counts) and any(count == 1 for count in counts)


def note_boss_sole_starved(mem):
    """Maintain the continuous starvation clock used by the bounded recovery."""
    key = 'boss_sole_starved'
    chapter = mem.get('chapter') or 0
    if not boss_sole_starved(mem):
        mem.pop(key, None)
        return None
    now = mem.get('tick')
    now = int(now) if type(now) is int else 0
    row = mem.get(key)
    if (not isinstance(row, dict) or row.get('chapter') != chapter
            or type(row.get('since')) is not int):
        row = {'chapter': chapter, 'since': now}
        mem[key] = row
    return row


def _boss_consolidation_book(mem, chapter):
    book = mem.get('boss_sole_consolidation')
    if not isinstance(book, dict) or book.get('chapter') != chapter:
        book = {'chapter': chapter, 'steps': []}
        mem['boss_sole_consolidation'] = book
    if not isinstance(book.get('steps'), list):
        book['steps'] = []
    return book


def boss_sole_consolidation_used(mem, chapter=None):
    """Started/finished singleton consolidations in this chapter."""
    chapter = chapter if chapter is not None else (mem.get('chapter') or 0)
    book = mem.get('boss_sole_consolidation')
    if not isinstance(book, dict) or book.get('chapter') != chapter:
        return 0
    steps = [step for step in book.get('steps') or () if isinstance(step, str)]
    started = mem.get('order_start_tick') or {}
    status = _plan_region(mem).get('orders') or {}
    return len({step for step in steps
                if step in started or status.get(step) in
                ('launched', 'launched_unconfirmed', 'done', 'failed')})


def _boss_sole_consolidation_permitted(order, mem):
    """Revalidate the narrow singleton-transfer exception at execution time.

    The flag is trusted only for the exact mechanically minted step, in the
    boss-only endgame, while the donor is still a singleton and the boss source
    still lacks a two-general list.  It is never a general relaxation of the
    owner rule that a castle keeps one defender.
    """
    if (not isinstance(order, dict) or order.get('boss_sole_consolidation') is not True
            or order.get('purpose') != 'move' or not boss_sole_starved(mem)):
        return False
    chapter = mem.get('chapter') or 0
    book = mem.get('boss_sole_consolidation') or {}
    step = order.get('step')
    if step not in (book.get('steps') or ()):
        return False
    used = boss_sole_consolidation_used(mem, chapter)
    status = (_plan_region(mem).get('orders') or {}).get(step)
    if step in (mem.get('order_start_tick') or {}) or status in (
            'launched', 'launched_unconfirmed', 'done', 'failed'):
        used -= 1       # the order being revalidated is not its own extra attempt
    if used >= BOSS_SOLE_CONSOLIDATION_LIMIT:
        return False
    target = order.get('target')
    boss_sources = {o.get('source') for o in chart.all_orders(chapter)
                    if chart.is_boss_castle(o.get('target'))}
    if target not in boss_sources:
        return False
    source = _source(order, mem)
    if source not in (_owned(mem) & set(chart.castles(chapter) or ())):
        return False
    busy = _en_route(mem)[0] | set(_world(mem).get('general_location_unknown') or ())
    garrison = _world(mem).get('garrison') or {}
    source_names = _known_roster(mem, garrison, source)
    target_names = _known_roster(mem, garrison, target)
    if source_names is None or target_names is None:
        return False
    source_free = set(source_names or ()) - busy
    target_free = set(target_names or ()) - busy
    return len(source_free) == 1 and len(target_free) < 2


def order_start_blocker(order, mem, *, status=None, owned=None):
    """The first gate keeping ``order`` from ``next_order``, or ``None``.

    This is the same predicate chain as ``next_order`` in one place. The
    boss-only recovery path uses it to distinguish a plan that has no boss
    order at all from a boss order that exists but is held by a concrete
    startability gate; diagnostics can therefore name the gate instead of
    only reporting that no order came back.
    """
    if not isinstance(order, dict):
        return 'invalid_order'
    step = order.get('step')
    if not isinstance(step, str) or not step:
        return 'missing_step'
    if status is None:
        status = _plan_region(mem).get('orders') or {}
    if owned is None:
        owned = _owned(mem)
    if not (status.get(step) in (None, 'pending') or _boss_retry_due(order, mem)):
        return 'not_pending'
    if _hero_hub_sequence_gate(order, mem):
        return 'hero_hub_sequence_gate'
    if not _hero_home_hub_order(order, mem) and _hero_escort_pending(order, mem, status=status):
        return 'hero_escort_pending'
    purpose, target = order.get('purpose'), order.get('target')
    if (purpose != 'move' and not chart.is_boss_castle(target)
            and target in owned and order.get('roster_probe') is not True):
        return 'target_already_owned'
    if not _ready(order, mem):
        return 'not_ready'
    source = _source(order, mem)
    if source not in owned:
        return 'source_not_owned'
    if routes.source_unlisted(mem, source):
        return 'source_unlisted'
    if not _source_list_open(order, mem):
        return 'source_list_closed'
    if _last_castle_held(mem, order):
        return 'last_castle_held'
    if _retake_reserved(order, mem):
        return 'retake_reserved'
    if _source_spare_missing(order, mem, allow_probe=True):
        return 'source_spare_missing'
    general = _plan_region(mem).get('general_override', {}).get(step, order.get('general'))
    if (general in _en_route(mem)[0]
            and not _hero_source_alternative(order, mem)):
        return 'general_en_route'
    return None


def _record_boss_order_no_start(mem, blocked):
    """Record why a boss-only map frame produced no startable boss order.

    ``blocked`` is empty when the executable sequence contains no boss order:
    that is a candidate/plan generation failure. Non-empty entries instead
    name the first startability gate for each pending boss order. The record
    is bounded by content signature and time so a held month is diagnosable
    without filling the decision log.
    """
    if not boss_only_phase(mem):
        return
    now = int(mem.get('tick') or 0)
    status = _plan_region(mem).get('orders') or {}
    active = _plan_region(mem).get('active')
    for order in _orders(mem):
        if (isinstance(order, dict) and chart.is_boss_castle(order.get('target'))
                and (order.get('step') == active
                     or status.get(order.get('step')) in ('launched', 'launched_unconfirmed'))):
            return    # a boss attempt is already in flight; no false generation failure
    rows = []
    for step, blocker in sorted(blocked.items()):
        rows.append({'step': step, 'blocker': blocker,
                     'status': status.get(step) or 'pending'})
    staging_phase = routes.staging_phase(mem)
    if staging_phase == 'gathering':
        kind = 'staging_gathering'
    elif rows:
        kind = 'boss_orders_blocked'
    else:
        kind = 'no_boss_order'
    signature = repr({'kind': kind, 'rows': rows})
    key = 'boss_order_no_start_seen'
    seen = mem.get(key) if isinstance(mem.get(key), dict) else {}
    if (seen.get('signature') == signature and type(seen.get('tick')) is int
            and 0 <= now - int(seen.get('tick') or 0) < ORDER_DISPATCH_STARVE_TICKS):
        return
    mem[key] = {'signature': signature, 'tick': now}
    if kind == 'staging_gathering':
        observed = {'kind': kind, 'blocked': rows[:8],
                    'blocked_count': len(rows)}
        reason = 'chapter12のボス拠点へ将軍を集めているため、拠点確立までボス注文を出さない設計どおりの待機である'
    elif rows:
        observed = {'kind': kind, 'blocked': rows[:8],
                    'blocked_count': len(rows)}
        reason = 'ボスフェーズでボス注文は残っているが startability ゲートを通らないため、最初の阻止条件を記録する'
    else:
        observed = {'kind': kind, 'blocked': [], 'blocked_count': 0}
        reason = 'ボスフェーズなのに実行列へボス注文が残っていないため、候補生成失敗として記録する'
    _record(mem, 'boss_order_no_start', chart_step=None,
            observed_metric=observed, reason=reason)


def _record_order_start_blocked(mem, blocked, boss_covered):
    """Record the first startability gate holding each pending order.

    docich#6038: ``order_dispatch_starved`` proved pending orders can sit
    for hours without an ``order_start``, but nothing named which
    ``order_start_blocker`` gate stopped them — the boss-only recorder only
    covers boss-castle targets. This is the same bounded,
    signature-deduped record for the remaining pending orders: one row per
    step with the first gate that refused it, re-emitted only when the
    signature changes or the dedup window (``ORDER_DISPATCH_STARVE_TICKS``)
    expires, so a held month stays diagnosable without flooding the
    decision log. ``boss_covered`` names the boss-castle steps the boss
    recorder already reported while ``boss_only_phase`` holds, so they are
    not double-counted here.
    """
    if boss_only_phase(mem):
        blocked = {step: blocker for step, blocker in blocked.items()
                   if step not in boss_covered}
    if not blocked:
        return
    now = int(mem.get('tick') or 0)
    status = _plan_region(mem).get('orders') or {}
    rows = [{'step': step, 'blocker': blocker,
             'status': status.get(step) or 'pending'}
            for step, blocker in sorted(blocked.items())]
    signature = repr(rows)
    key = 'order_start_blocked_seen'
    seen = mem.get(key) if isinstance(mem.get(key), dict) else {}
    if (seen.get('signature') == signature and type(seen.get('tick')) is int
            and 0 <= now - int(seen.get('tick') or 0) < ORDER_DISPATCH_STARVE_TICKS):
        return
    mem[key] = {'signature': signature, 'tick': now}
    _record(mem, 'order_start_blocked', chart_step=None,
            observed_metric={'blocked': rows[:8], 'blocked_count': len(rows)},
            reason='pending の指示が startability ゲートを通らず order_start に届かないため、'
                   '命令ごとの最初の阻止条件を記録する')


def _pending_dispatch_orders(mem):
    """Pending or boss-retry order dicts the dispatch block could start."""
    status = _plan_region(mem).get('orders') or {}
    current = [o for o in _orders(mem) if isinstance(o, dict)]
    steps = {o.get('step') for o in current}
    waiting = []
    for order in (*current,
                  *(o for step, o in (_world(mem).get('launched_orders') or {}).items()
                    if step not in steps)):
        if not isinstance(order, dict) or not order.get('step'):
            continue
        if status.get(order['step']) in (None, 'pending') or _boss_retry_due(order, mem):
            waiting.append(order)
    return waiting


def _dispatch_pending(mem):
    """Pending or boss-retry order steps the dispatch block could start."""
    return [order['step'] for order in _pending_dispatch_orders(mem)]


def _staffed_sortie_sources(mem):
    """Count owned castles that keep two or more measured generals.

    A castle with a single general cannot sortie (the game refuses it), so
    the count is the "is a legal launch source available" evidence the month
    audit needs next to a starved dispatch (owner 2026-11-29, #5872 指摘2).
    """
    garrison = _world(mem).get('garrison') or {}
    total = 0
    for names in garrison.values():
        if isinstance(names, (list, tuple)) and len(set(names)) >= 2:
            total += 1
    return total


def order_dispatch_starved(mem) -> bool:
    """True once a boss-phase pending order has waited past the bound.

    The counter starts the first observation a pending order is seen waiting
    and is cleared when nothing is pending, when ``next_order`` finds nothing
    startable (map_step pops the key itself), and when ``order_start``
    records the dispatch. docich#5125: the wait is measured in every phase —
    outside the boss phase a starved wait still records
    ``order_dispatch_starved`` once per episode (per ``since``, flagged
    ``boss_phase`` = False) so the month audit can separate "pending orders
    that never reached dispatch" from "no startable order". docich#6034:
    outside the boss phase the True return now also arms — bounded to
    ``ORDER_DISPATCH_STARVE_YIELD_LIMIT`` yielded observations per episode
    and only while a startable pending order exists — so the repeated
    foreground work yields to the dispatch block in contested months too,
    without parking recall/repair/survey forever.  The staffed-source
    count stays in the diagnostic record only: measured garrisons go
    thin/stale exactly in the contested months that need the yield, and
    ``startable`` already accounts for probe orders whose roster read is
    the work the freed frames exist to do (boss-entry corpus 2026-12-14:
    #6837/#6761 sat 600s with every castle measured at one general).
    """
    pending = _dispatch_pending(mem)
    if not pending:
        mem.pop('order_dispatch_since', None)
        return False
    tick = int(mem.get('tick') or 0)
    since = mem.setdefault('order_dispatch_since', tick)
    if type(since) is not int:
        since = mem['order_dispatch_since'] = tick
    wait = tick - int(since)
    if wait < ORDER_DISPATCH_STARVE_TICKS:
        return False
    if not boss_only_phase(mem) and _dispatch_hold_active(mem):
        # docich#6034: a deliberate start cooldown (_order_start_due
        # backoff / sortie-retry band) is not starvation — the pending
        # order is waiting on purpose, so neither record nor yield.
        return False
    # docich#6034: the startability breakdown is computed once for both
    # phases so the record can name which gate keeps each pending order
    # from reaching ``order_start``.
    waiting = _pending_dispatch_orders(mem)
    owned = _owned(mem) & set(chart.castles(mem.get('chapter') or 0))
    status = _plan_region(mem).get('orders') or {}
    blocked, startable, blocker_top = [], 0, {}
    for order in waiting:
        blocker = order_start_blocker(order, mem, status=status, owned=owned)
        if blocker is None:
            startable += 1
            continue
        blocker_top[blocker] = blocker_top.get(blocker, 0) + 1
        if len(blocked) < 8:
            blocked.append({'step': order.get('step'),
                            'purpose': order.get('purpose'),
                            'source': order.get('source'),
                            'target': order.get('target'),
                            'blocker': blocker,
                            'status': status.get(order.get('step')) or 'pending'})
    sources = _staffed_sortie_sources(mem)
    diag = {'wait': wait,
            'pending': [str(s) for s in pending[:6]],
            'staffed_sources': sources,
            'no_source': sources == 0,
            'startable_count': startable,
            'blocked_count': len(waiting) - startable,
            'blocked': blocked,
            'top_blockers': sorted(blocker_top.items(), key=lambda kv: -kv[1])[:4],
            'active': _plan_region(mem).get('active')}
    if boss_only_phase(mem):
        if mem.get('order_dispatch_starved_at') != since:
            mem['order_dispatch_starved_at'] = since
            _record(mem, 'order_dispatch_starved', observed_metric=diag,
                    reason='ボスフェーズで開始可能な指示が order_start に届かないまま上限を超えたため、'
                           '繰り返し前景ワークを一度譲って出撃ブロックを優先する')
        return True
    # docich#6034: a contested month records the same starvation once per
    # episode and — unlike #5125 — now also yields the repeated foreground
    # work, but only while a launch is actually possible (a pending order
    # that passes every start gate; probe orders pass via the roster-read
    # exceptions in _source_spare_missing) and only for a bounded burst per
    # episode, so recall, repair and survey are never parked.  The staffed
    # count no longer gates the yield: it double-gates on the same stale
    # garrison measurement that keeps startable at zero, so a contested
    # month with thin rosters never yielded at all (#6837/#6761).
    if mem.get('order_dispatch_noted_at') != since:
        mem['order_dispatch_noted_at'] = since
        _record(mem, 'order_dispatch_starved',
                observed_metric={**diag, 'boss_phase': False},
                reason='通常フェーズで pending 指示が order_start に届かないまま上限を超えたため、'
                       '開始可能な出撃がある間は前景ワークを有限枠で出撃へ譲る')
    if startable == 0:
        return False
    row = mem.get('order_dispatch_yield')
    if not (isinstance(row, dict) and row.get('since') == since):
        row = {'since': since, 'frames': 0, 'tick': None}
        mem['order_dispatch_yield'] = row
    if row.get('tick') != tick:
        row['tick'] = tick
        row['frames'] = int(row.get('frames') or 0) + 1
    return int(row.get('frames') or 0) <= ORDER_DISPATCH_STARVE_YIELD_LIMIT


def order_dispatch_starved_peek(mem) -> bool:
    """Read-only view of an armed dispatch starvation wait.

    ``order_dispatch_starved`` arms ``order_dispatch_since`` on first sight,
    records the starvation, and manages the bounded yield burst, so flow
    owners that only need to know "is a pending order already starved" must
    not call it (extra calls would double-charge the yield frames). The
    orchestrator already evaluates it every observation, so the counter is
    armed whenever starvation genuinely develops; this peek only reports
    whether that armed wait is past the bound while a dispatch-pending order
    still exists. No recording, no arming, no yield accounting.
    """
    since = mem.get('order_dispatch_since')
    if type(since) is not int:
        return False
    tick = mem.get('tick')
    if type(tick) is not int:
        return False
    if tick - since < ORDER_DISPATCH_STARVE_TICKS:
        return False
    return bool(_dispatch_pending(mem))



def _rescue_transit_boss_arrivals(mem):
    """One-time hotload migration for boss orders killed by pre-v1822 transit settle (docich#6483).

    Before the transit-aware settle guard, a boss attack that walked into an
    own castle (``status='arrived'``, ``target=<own>``, ``transit_to='ボス'``)
    was marked 'failed' on every tick by ``sortie_target_owned_settled``. On
    hotload/resume into an affected run, clear that stale residue once and put
    the step back to 'pending' without resetting ``boss_step_rearm``, so a
    subsequent legitimate failure still respects the monthly rearm cap.
    """
    if mem.get('transit_residue_rescued_v1822'):
        return []
    mem['transit_residue_rescued_v1822'] = True
    status = _plan_region(mem).setdefault('orders', {})
    sorties = _sorties(mem)
    launched = _world(mem).get('launched_orders') or {}
    rescued = []
    for step, sortie in list(sorties.items()):
        if not isinstance(sortie, dict) or sortie.get('status') != 'arrived':
            continue
        purpose = sortie.get('purpose') or (launched.get(step) or {}).get('purpose')
        if purpose not in ('attack', 'retake'):
            continue
        onward = sortie.get('transit_to') or (launched.get(step) or {}).get('target')
        if not chart.is_boss_castle(onward):
            continue
        if sortie.get('target') not in _owned(mem):
            continue
        if status.get(step) != 'failed':
            continue
        from .replan import RELEASE_KEYS
        for key in RELEASE_KEYS:
            (mem.get(key) or {}).pop(step, None)
        for key in ('general_override', 'source_override', 'card_override'):
            (_plan_region(mem).get(key) or {}).pop(step, None)
        _plan_region(mem).setdefault('order_context', {}).pop(step, None)
        _plan_region(mem).setdefault('sortie_general', {}).pop(step, None)
        (_world(mem).get('launched_orders') or {}).pop(step, None)
        sorties.pop(step, None)
        recent = mem.get('failed_local_step')
        if isinstance(recent, dict):
            recent.pop(step.rsplit(':', 1)[-1], None)
        _drop_spent_sortie_attempt(mem, step)
        clear_sortie_launch_priority(mem, step)
        status[step] = 'pending'
        rescued.append(step)
        _record(mem, 'boss_transit_residue_rescued', chart_step=step,
                general=sortie.get('general'),
                observed_metric={'target': sortie.get('target'), 'onward': onward,
                                 'transit_to': sortie.get('transit_to')},
                reason='経由自城への中継到着の残骸でfailedに殺されていたボス出撃を、一回限り古い記録を掃除して未発射へ復帰させる')
    return rescued

def next_order(mem):
    # Width-split castle keys (イデ! vs イデ！) are folded before any state
    # read, and a boss order killed by stale transit residue is revived
    # before the settle/relaunch maintenance below can re-kill it.
    from .campaign import normalize_castle_names
    normalize_castle_names(mem)
    _rescue_transit_boss_arrivals(mem)
    # A measured しんぐんちゅうです reading restarts the age of a live march
    # before the fixed windows can relaunch it while it is still walking.
    note_boss_sole_starved(mem)
    _refresh_live_marches(mem)
    _rearm_phantom_site_steps(mem)
    _rearm_failed_site_steps(mem)
    _rearm_phantom_boss_steps(mem)
    _rearm_phantom_campaign_steps(mem)
    _relaunch_overdue_boss(mem)
    _relaunch_overdue_march(mem)
    _expire_spent_sorties(mem)
    _redirect_blocked_sources(mem)
    _clear_stale_pending_overrides(mem)
    # The maintenance above settles marches by writing 'failed' directly;
    # drop the settled steps' plan context in the same pass (docich#4054).
    drop_retired_step_context(mem)
    # A stored plan can name a castle we no longer own (the hub fell while a
    # plan kept sorting from it). Replanning only drops it when the builder
    # runs, which a battle/menu loop can defer for hours; drop it here so the
    # next rebuild sees the real ownership (g1190 2026-11-18 05:1x: the plan
    # still said タタール→クラボニア after タタール was lost).
    stored_plan = _plan_region(mem).get('chart_plan') or {}
    chapter_owned = _owned(mem) & set(chart.castles(mem.get('chapter') or 0))
    if stored_plan and any(
            isinstance(o, dict) and o.get('purpose') in ('retake', 'attack', 'move')
            and isinstance(o.get('source'), str) and o['source'] not in chapter_owned
            for o in stored_plan.get('orders') or ()):
        _plan_region(mem)['chart_plan'] = None
        _record(mem, 'chart_plan_dropped_foreign_source',
                observed_metric={'sources': sorted({o.get('source')
                                                    for o in stored_plan.get('orders') or ()
                                                    if isinstance(o, dict)
                                                    and isinstance(o.get('source'), str)
                                                    and o['source'] not in chapter_owned})[:6]},
                reason='保存計画が自軍でない城を出撃元にしているため破棄し、現在の所有状況で組み直す')
    stored_plan = _plan_region(mem).get('chart_plan') or {}
    if stored_plan and any(
            isinstance(o, dict) and routes.source_unlisted(mem, _source(o, mem))
            for o in stored_plan.get('orders') or ()):
        _plan_region(mem)['chart_plan'] = None
        mem.pop('chart_plan_tick', None)
        unlisted_sources = sorted({
            o.get('source')
            for o in stored_plan.get('orders') or ()
            if isinstance(o, dict) and routes.source_unlisted(mem, _source(o, mem))
        })
        _record(mem, 'chart_plan_dropped_unlisted_source',
                observed_metric={'sources': unlisted_sources[:6]},
                reason='保存計画が城一覧に無いと実測された出撃元を使っているため破棄し、別の城で組み直す')
    status = _plan_region(mem).setdefault('orders', {})
    from . import corridor
    if corridor.mechanical(mem):
        # Chapter 9 (owner 2026-11-11): every castle-scoped march order is
        # startable as soon as its castle is ours; no reservation, in-flight
        # cap, garrison or spare check applies.
        owned = _owned(mem) & set(chart.castles(mem.get('chapter') or 0))
        return next((o for o in corridor.orders(mem)
                     if status.get(o['step']) in (None, 'pending') and _source(o, mem) in owned
                     and _ready(o, mem)), None)
    current = list(_orders(mem))
    steps = {o['step'] for o in current}
    _drop_orphan_active(mem, steps, status)
    # A launched order put back to pending by a lost battle keeps its retry
    # even if a newer plan replaced the one it came from.
    retries = [o for step, o in (_world(mem).get('launched_orders') or {}).items()
               if step not in steps and status.get(step) == 'pending']
    owned = _owned(mem) & set(chart.castles(mem.get('chapter') or 0))
    # A lost attack's retry is pending until it runs again; another order may
    # take the castle first. g1075 2026-10-29: レモン took リグア at 13:22, yet
    # ポセイドン's I:b59ab6:3 retry (lost 13:07) sent ジェラート into our own
    # リグア at 13:27, ahead of the boss sortie 3-B1 (started 13:30). Two older
    # retakes of our own ドンダム were still pending. A retry whose target is
    # ours has nothing left to win; moves aim at our own castles by design.
    retired = mem.setdefault('retries_retired', [])
    stale = [o for o in retries if o.get('target') in owned and o.get('purpose') != 'move']
    for order in stale:
        if order['step'] not in retired:
            retired.append(order['step'])
            _record(mem, 'order_retry_retired', chart_step=order['step'],
                    general=order.get('general'), target=order.get('target'),
                    reason='再試行の目標城は既に自軍のため再出撃せず、次の指示へ進む')
    retries = [o for o in retries if o not in stale]
    garrison = _world(mem).get('garrison') or {}
    # The base chart's remaining orders follow an adopted plan that cannot run
    # (g438 03:48: the plan's only order sent the dead ココット from an empty
    # ジョンリギ, so the bot idled with every castle but the boss's taken while
    # the base 1-B1 boss sortie was never looked at).
    base = [o for o in chart.orders(mem.get('chapter') or 0)
            if o['step'] not in steps and o['target'] not in owned] if _plan_region(mem).get('chart_plan') else []
    chart_steps = {o['step'] for o in chart.orders(mem.get('chapter') or 0)}
    order_sequence = (*current, *retries, *base)
    if (mem.get('chapter') or 0) == 4:
        # owner 2026-12-16: once ビクトリア is ours, move the hero into the hub
        # before sending the same hero from アルマムーン to マラコビア. The chart
        # keeps 4-A2 before 4-H1 for readability, but 4-A2 now also starts at
        # home, so without this priority both orders become ready together.
        order_sequence = tuple(sorted(
            order_sequence,
            key=lambda order: 0 if order.get('step') == '4-H1' else 1,
        ))
    # A resumed picker that closed without a verified target leaves an owed
    # same-month retry. Keep that exact step ahead of newer chart work; it
    # still passes every ordinary readiness/source/defender gate below.
    resume_steps = {
        step for step, row in (_flow(mem).get('sortie_resume') or {}).items()
        if isinstance(row, dict) and row.get('owed') is True
        and row.get('month') == mem.get('month')
    }
    if resume_steps:
        order_sequence = (
            *(order for order in order_sequence if order.get('step') in resume_steps),
            *(order for order in order_sequence if order.get('step') not in resume_steps),
        )
    boss_blocked = {}
    blocked = {}
    for order in order_sequence:
        may_run = (status.get(order['step']) in (None, 'pending')
                   or _boss_retry_due(order, mem))
        if ((order['step'] in chart_steps or _is_boss_order(order, mem))
                and may_run):
            if _is_boss_order(order, mem):
                # A stale source_override from an older policy can itself fail
                # the route gate (第4話のアルマムーン直行など). Repair or clear
                # it before readiness so the bad override cannot mask a legal
                # companion source forever.
                _follow_general(mem, order, garrison, owned)
            if _ready(order, mem) and not _is_boss_order(order, mem):
                _follow_general(mem, order, garrison, owned)
        if not may_run:
            continue
        blocker = order_start_blocker(order, mem, status=status, owned=owned)
        if blocker is None:
            return order
        if isinstance(order.get('step'), str):
            blocked[order['step']] = blocker
            if chart.is_boss_castle(order.get('target')):
                boss_blocked[order['step']] = blocker
    _record_boss_order_no_start(mem, boss_blocked)
    _record_order_start_blocked(mem, blocked, boss_blocked)
    return None


def _follow_general(mem, order, garrison, owned):
    """Send the order from the castle its general is recorded in (g438: 1-B1
    assumes どうし at スペンソニア, but he held ゴーメン)."""
    general = order.get('general')
    owned = owned & set(chart.castles(mem.get('chapter') or 0))
    source = _source(order, mem)
    if (source and source == order.get('target')
            and order.get('source_probe') is not True
            and order.get('roster_probe') is not True):
        overrides = _plan_region(mem).setdefault('source_override', {})
        removed = overrides.pop(order['step'], None) is not None
        local = order['step'].rsplit(':', 1)[-1] if isinstance(order.get('step'), str) else None
        if local and overrides.get(local) == order.get('target'):
            removed = overrides.pop(local, None) is not None or removed
        if removed:
            source = _source(order, mem)
            _record(mem, 'order_self_target_source_cleared', chart_step=order.get('step'),
                    observed_metric={'target': order.get('target'), 'source': source},
                    reason='出撃元上書きが出撃先と同じ城を指していたため、自己出撃を避けて除去する')
    if _is_boss_order(order, mem) and order.get('purpose') != 'move':
        base_source = order.get('source')
        if order.get('target') in chart.boss_sites(4):
            # The plan (LLM or mechanical) may pin a far castle because that
            # is where its named general stands. A 四季王 site is not tied to
            # that general: deploy picks the eligible egg-holder at the source.
            # Redirect to the nearest eligible source so the march time is not
            # paid on every wave (g1342 2026-11-24: 1159-cell and 793-cell
            # marches while fit companions stood 343/377 cells away).
            where = _boss_companion_source(order, mem)
            overrides = _plan_region(mem).setdefault('source_override', {})
            if where is None:
                if overrides.pop(order['step'], None) is not None:
                    _record(mem, 'boss_source_override_cleared', chart_step=order['step'],
                            target=order.get('target'),
                            reason='適格な卵持ち代役の記録が無いため、古い出撃元上書きを捨てて待機に戻す')
                return
            if where == base_source:
                overrides.pop(order['step'], None)
                return
            if overrides.get(order['step']) != where:
                overrides[order['step']] = where
                _record(mem, 'boss_companion_source', chart_step=order['step'],
                        observed_metric={'source': source, 'companion_at': where,
                                         'distance': _distance(mem.get('chapter') or 0,
                                                               where, order['target'])},
                        reason='ボスへ最も近い適格な卵持ち代役の城を出撃元にする')
            return
        if (general and general != NAME and base_source in owned
                and general in (_known_roster(mem, garrison, base_source) or ())
                and routes.order_allowed(mem, order, base_source)):
            # owner 2026-12-06: a baked source the general is recorded in only
            # outranks the override when it may actually march at the target —
            # a measured blocked boss source (第1話の3城) never may.
            overrides = _plan_region(mem).get('source_override') or {}
            override_src = overrides.get(order['step'])
            if override_src and general not in (_known_roster(mem, garrison, override_src) or ()):
                overrides.pop(order['step'], None)
            return
        chapter = mem.get('chapter') or 0
        road = chart.corridor(chapter) or ()
        if road and base_source == road[-1] and chart.corridor_next(chapter, owned) is None:
            # Owner 2026-11-15: with the whole road taken only the last
            # corridor castle reaches the moving boss (cliffs stop every other
            # source), so a companion elsewhere can never carry this order.
            # g1546 ch9 19-3: the unread-イデ！ boss probe was re-pointed to
            # オオキク and イデ！ was never opened.
            overrides = _plan_region(mem).get('source_override') or {}
            overrides.pop(order['step'], None)
            return
        if order.get('roster_probe') is True and order.get('source_probe') is True:
            # A read-only roster probe exists to read THIS castle's list; it
            # never sends anyone, so a companion elsewhere is no reason to
            # open a different castle. g1546 ch9 18-9: the stale イデ！ reread
            # (v1826) was redirected to サヌト, read サヌト's list, and イデ！'s
            # 14000-tick-old record stayed unread.
            overrides = _plan_region(mem).get('source_override') or {}
            overrides.pop(order['step'], None)
            return
        where = _boss_companion_source(order, mem)
        if where in owned and where != source:
            _plan_region(mem).setdefault('source_override', {})[order['step']] = where
            _record(mem, 'boss_companion_source', chart_step=order['step'],
                    observed_metric={'source': source, 'companion_at': where},
                    reason='主人公を出撃させず、十分な能力の代役が記録された城の実一覧を確認する')
        return
    if (general == NAME and order.get('purpose') != 'move'
            and not hero_attack_sortie_allowed(order, mem)):
        if _order_hero_alternatives(order, mem, garrison.get(source)):
            return  # inspect the chart source's companion rather than chase the hero
        alternatives = {castle: names for castle in sorted(owned - {source})
                        if (names := _order_hero_alternatives(order, mem, garrison.get(castle)))
                        and routes.order_allowed(mem, order, castle)}
        if alternatives:
            where = next(iter(alternatives))
            overrides = _plan_region(mem).setdefault('source_override', {})
            if overrides.get(order['step']) != where:
                overrides[order['step']] = where
                _record(mem, 'hero_forbidden_source_changed', chart_step=order['step'],
                        observed_metric={'source': source, 'companion_at': where,
                                         'chapter': mem.get('chapter'),
                                         'candidates': alternatives[where][:4]},
                        reason='この章では主人公の攻撃出撃を禁止するため、代役のいる自城から出撃する')
            return
        return  # no companion source: never chase the hero for this attack
    if general == NAME and _order_hero_alternatives(order, mem, garrison.get(source)):
        return  # inspect the chart source's companion rather than chase the hero
    if not general or general in (garrison.get(source) or ()):
        return
    where = next((c for c, names in garrison.items() if general in (names or ()) and c in owned), None)
    overrides = _plan_region(mem).setdefault('source_override', {})
    if where == order.get('target'):
        # A general already standing at the destination must not be sent from
        # that destination to itself.  Drop a stale override instead of making
        # the effective source and target equal.
        if overrides.get(order['step']) == where:
            overrides.pop(order['step'], None)
        return
    if where and where != source and not overrides.get(order['step']):
        overrides[order['step']] = where
        _record(mem, 'order_source_changed', chart_step=order['step'], strategy_variant='follow_general',
                observed_metric={'source': source, 'general_at': where},
                reason=f'{general}は{where}にいると記録されているため、そこから出撃させる')


def _drop_orphan_active(mem, steps, status):
    '''docich#4678: release an active step that no plan order can run.

    A rebuilt plan (new request id) can leave the previous step in
    ``plan.active`` while that step no longer exists in the plan. Nothing
    then starts: ``_order_for_step`` returns None and the month passes with
    no sortie (ch1 4-8..5-5: active A:8d321713:M98bbef, plan rebuilt under
    c8c514fd, gold 242->2 with ten sorties for the whole run). A march that
    is still walking (``en_route``/``launched_unconfirmed``) is not orphaned.
    '''
    active = _plan_region(mem).get('active')
    if active is None or active in steps:
        return False
    live = {s.get('step') for s in (_world(mem).get('sorties') or {}).values()
            if isinstance(s, dict)
            and s.get('status') in ('en_route', 'launched_unconfirmed')}
    if active in live or status.get(active) == 'launched_unconfirmed':
        return False
    _plan_region(mem)['active'] = None
    _plan_region(mem)['attack'] = None
    _record(mem, 'order_active_orphan', chart_step=active,
            observed_metric={'status': status.get(active),
                             'plan_steps': len(steps)},
            reason='計画の組み直しで消失した注文が active のまま残っていたため解放する')
    return True

def _order(mem):
    # A mechanical chart is a stand-in while the LLM answer is pending; once a
    # normal chart order becomes ready, discard it so the base chart resumes.
    if _plan_region(mem).get('active') is None:
        plan = _plan_region(mem).get('chart_plan') or {}
        if plan.get('source') == 'mechanical':
            chapter = mem.get('chapter') or 0
            status = _plan_region(mem).get('orders') or {}
            owned = _owned(mem)
            plan_steps = {o.get('step') for o in (plan.get('orders') or ())
                          if isinstance(o, dict)}
            try:
                if any(status.get(o['step']) in (None, 'pending')
                       and o['step'] not in plan_steps
                       and (o.get('purpose') == 'move'
                            or chart.is_boss_castle(o.get('target'))
                            or o.get('target') not in owned)
                       and _ready(o, mem)
                       for o in chart.orders(chapter)):
                    _plan_region(mem)['chart_plan'] = None
            except Exception:
                pass
    return _order_for_step(mem, _plan_region(mem).get('active'))


def _tactics(mem, step):
    """Battle tactics for a step: the base chart's, plus derived ones for adjusted
    and interim orders (their steps never match a base tactic's step).

    A carried card reuses every verified base tactic for that card (its enemy
    and timing), re-keyed to this step. A card with no verified tactic uses the
    explicit default: once at the battle opening, the same mechanism and
    evidence guards as a retry's opening cards. An added strong-card kit is
    handled only by its strong-only tactic below. Only cards the sortie actually
    carried count (``_deploy_cards``): a card left behind at card select must
    never be planned or announced in battle (g438 04:18: the bot opened the
    card menu for ミックミー after the sortie had dropped it). A boss-castle
    order's unverified card opens only in the measured boss entry, so the boss
    kit never fires in the road/guard fights on the way there.
    """
    base = chart.tactics(mem.get('chapter') or 0)
    order = _order_for_step(mem, step)
    if order is None and execution_claimed(mem, step):
        return ()
    bound = bound_fields(order, mem)
    roles = bound['roles'] if bound is not None else None
    rare_kit = roles['rare'] if roles is not None else (mem.get('rare_card_kit') or {}).get(step)
    strong_kit = strong_card_kit_cards(roles['strong'] if roles is not None else
                  None if rare_kit is not None else (mem.get('strong_card_kit') or {}).get(step))
    rare = ()
    carried = None
    if rare_kit is not None and order:
        carried = (list(order['cards']) if bound_fields(order, mem) is not None else
                   list(((_plan_region(mem).get('order_context') or {}).get(step) or {}).get('observed_metric', {}).get('cards') or []))
        for card in (mem.get('kit_spent') or {}).get(step) or ():
            if card in carried:
                carried.remove(card)
        base = tuple(t for t in base if t.get('step') not in (None, step)
                     or t['card'] in carried)
        if 'キャトルミュー' in carried:
            rare = ({'enemy': None, 'card': 'キャトルミュー', 'open': True, 'step': step,
                     'tactic_id': f'rare:{step}:キャトルミュー',
                     'boss_only': _is_boss_order(order, mem),
                     'note': 'レアイベント札を活用: 通常将軍を一撃、EMへ224と石化、ボスへ90ダメージ'},)
        elif _is_boss_order(order, mem) and 'バルムンク' in carried:
            # owner 2026-11-04: ボスへ効く切り札(バルムンクはボス250)は積極的に使う。
            # 第2話は実測済みの敵名つき戦術、他の章は敵名を問わずボス突入の実測でのみ開く。
            used = ((mem.get('kit_spent') or {}).get(step) or []).count('バルムンク')
            chapter = mem.get('chapter')
            boss_name = chart.BOSSES.get(chapter) if chapter != 4 else None  # 四季王は敵名が季節で変わる
            rare = tuple({'enemy': boss_name, 'card': 'バルムンク',
                          'open': True, 'step': step, 'boss_only': True,
                          'tactic_id': f'rare:{step}:バルムンク:{used + index}',
                          'note': ('実携行を確認したイベント札を実測第2話ボスへ使用' if chapter == 2 else
                                   '実携行を確認したバルムンク(ボス250)をボスへ開幕で使用')}
                         for index in range(carried.count('バルムンク')))
    if order is None or any(o['step'] == step for o in chart.orders(mem.get('chapter') or 0)):
        return (*rare, *base)
    override = (set(roles['override']) if roles is not None else
                set() if rare_kit is not None else set((_plan_region(mem).get('card_override') or {}).get(step) or ()))
    if carried is None:
        carried = _deploy_cards(order, mem)
    carried = [card for card in carried
               if card not in override and card not in strong_kit
               and not (rare and card in ('キャトルミュー', 'バルムンク'))]
    derived, seen = [], set()
    occurrences = {}
    spent = (mem.get('kit_spent') or {}).get(step, [])
    for card in carried:
        verified = [t for t in base if t['card'] == card]
        if verified:
            if card in seen:
                continue
            seen.add(card)
            derived += [{**t, 'step': step, 'note': f"調整: {t['note']}"} for t in verified]
        else:
            ordinal = spent.count(card) + occurrences.get(card, 0)
            occurrences[card] = occurrences.get(card, 0) + 1
            # Removing the first spent card must not renumber the second
            # into an already-done tactic (two carried イッテツーン).
            derived.append({'enemy': None, 'card': card, 'open': True, 'step': step,
                            'tactic_id': f'd:{step}:{card}:{ordinal}',
                            # ボス専用札はボス注文でなくても開かない。通常戦の
                            # 携行分を「未使用の計画札」として予定に数えない。
                            'boss_only': (_is_boss_order(order, mem)
                                          or card in reference.BOSS_ONLY_CARDS),
                            'note': '調整チャート既定: 検証済み戦術のない携行切り札を開幕使用'})
    return (*rare, *base, *derived)


def _distance(chapter, a, b) -> int:
    # A single-road chapter measures in road hops: straight-line closeness
    # means nothing across impassable terrain (ナッテ sits beside アルマムーン
    # in a straight line and is the 7th castle on chapter 9's road).
    hops = chart.corridor_gap(chapter, a, b)
    if hops is not None:
        return hops * chart.CORRIDOR_STEP
    castles = chart.castles(chapter)
    (ax, ay), (bx, by) = castles[a], castles[b]
    return abs(ax - bx) + abs(ay - by)


def _sortie_reserved_target(mem, step, sortie):
    if sortie.get('target'):
        return sortie['target']
    order = ((_world(mem).get('launched_orders') or {}).get(step) or {})
    if sortie.get('status') == 'launched_unconfirmed':
        # Reserve the intended destination without claiming observed arrival.
        # An interrupted target selection must not dispatch reinforcements.
        return order.get('target') or sortie.get('planned_target')
    if (order.get('purpose') or sortie.get('purpose')) == 'move':
        # field evidence can move the production row to en_route/overdue
        # without filling target=None; the launch snapshot or planned cell
        # remains the move's destination (docich#7325/#7342).
        return order.get('target') or sortie.get('planned_target')
    return None


def _reserved_target_counts(mem):
    """In-flight sorties per reserved target (``_reserved_targets`` counted)."""
    now = int(mem.get('tick') or 0)
    counts = {}
    for step, s in _sorties(mem).items():
        if (s.get('status') in ('en_route', 'launched_unconfirmed')
                and s.get('tick') is not None
                and 0 <= now - int(s['tick']) < max(SORTIE_BUSY_TICKS, _arrival_limit(mem, s))):
            target = _sortie_reserved_target(mem, step, s)
            if target is not None:
                counts[target] = counts.get(target, 0) + 1
    return counts


def _reserved_targets(mem):
    return set(_reserved_target_counts(mem))


def _retake_order(order, mem):
    return (not _is_boss_order(order, mem)
            and (order.get('purpose') == 'retake'
                 or order.get('target') in (mem.get('lost') or ())))


def _defense_break_allowed(order, mem):
    """Use the monthly fallback only for the exact mechanically chosen actor/route.

    A chart field alone is not permission. Revalidate the current monthly
    evaluation, loss latch and effective actor/source at the execution gate.
    """
    interim = (mem.get('chart_adjust') or {}).get('interim_order')
    wait = mem.get('defense_wait') or {}
    if (not isinstance(interim, dict)
            or any(order.get(k) != interim.get(k) for k in
                   ('step', 'general', 'source', 'target', 'purpose'))
            or not str(order.get('step', '')).startswith(chart_adjust.INTERIM_PREFIX)
            or type(wait.get('cycles')) is not int or wait['cycles'] < 1
            or not mem.get('month') or wait.get('eval_month') != mem['month']):
        return False
    source = _source(order, mem)
    return (source == interim.get('source') and source in _owned(mem)
            and _sortie_general(order, mem) == interim.get('general')
            and interim.get('general') in ((_world(mem).get('garrison') or {}).get(source) or ())
            and interim.get('general') not in (_en_route(mem)[0]
                                              | set(_world(mem).get('general_location_unknown') or ()))
            and source not in (mem.get('lost') or ())
            and source not in (mem.get('defense_break_blocked') or ())
            and (mem.get('defense_break_sources') or {}).get(source) == interim.get('target'))


def _reserve_source_guard(order, mem):
    if chart.guard_free(mem.get('chapter')):
        return False        # guard-free chapters: a castle may send its last general
    if order.get('boss_last_general') is True:
        return False        # docich#5082: the boss-phase exception empties the source on purpose
    if _defense_break_allowed(order, mem):
        return False
    # Original chart offensives and boss waves retain their sequences. A
    # recapture or an off-chart attack must leave a measured idle defender.
    # Adjusted orders normally omit purpose; only explicit moves are exempt.
    # The steady edition holds base chart advances to the same rule: a
    # captured castle is not left empty to keep the speedrun line moving.
    return (_retake_order(order, mem)
            or (edition.steady(mem) and not _is_boss_order(order, mem)
                and order.get('purpose') != 'move'
                and not order['step'].startswith((chart_adjust.PLAN_PREFIX, chart_adjust.INTERIM_PREFIX)))
            or (not _is_boss_order(order, mem) and order.get('purpose') != 'move'
                and order['step'].startswith(chart_adjust.PLAN_PREFIX))
            or (order.get('purpose') == 'attack' and order['step'].startswith('I:')))


def _retake_reserved(order, mem):
    if (not _retake_order(order, mem)
            or (_plan_region(mem).get('orders') or {}).get(order['step']) == 'launched_unconfirmed'):
        return False
    # Chapter 9's next road castle takes waves (v660, owner 2026-11-11: ひとり
    # づつ出撃していたら間に合わない). The planner already keeps up to
    # SQUAD expeditions at it (#3944: the wave cap is the planner's budget,
    # counted the same way on both sides); this gate held every one of
    # them behind the first marching retake. g1163 14:12:19-14:14:41 sat on
    # the map with seven retakes of タオ planned and none started while
    # シナモン's retake was still walking.
    from .replan import _corridor_wave_open
    # Only corridor-issued orders may bypass the ordinary one-retake gate.
    # A plain retake at the same chapter-9 target must remain serialized.
    if order.get('corridor') is True and _corridor_wave_open(mem, order.get('target')):
        return False
    if order.get('corridor') is True:
        # Chapter 9's mechanical march caps its own vanguard at six marching
        # (corridor.SQUAD, v671). This gate's cap of three held the 4th-6th:
        # g1163 2026-11-11 20:16-20:37, サヌト>オシロガ was started and
        # cancelled every three seconds (167 holds, step ids up to :215).
        return False
    now = int(mem.get('tick') or 0)
    # Owner 2026-11-28: one retake at a time starved the march (each castle
    # fell to the next defender while the wave still walked). Up to
    # RETAKE_WAVE_CONCURRENT_LIMIT sorties may be in flight for the same
    # target; the (limit+1)-th waits for an arrival.
    in_flight = sum(
        1 for step, s in _sorties(mem).items()
        if step != order['step']
        and _sortie_reserved_target(mem, step, s) == order.get('target')
        and s.get('status') in ('en_route', 'launched_unconfirmed')
        and s.get('tick') is not None
        and 0 <= now - int(s['tick']) < max(SORTIE_BUSY_TICKS, _arrival_limit(mem, s)))
    return in_flight >= RETAKE_WAVE_CONCURRENT_LIMIT


def _unplaced_castle_generals(mem):
    """Generals read in a castle this month whom no garrison list holds.

    g684 2-5 13:45-14:18: アマンディーヌ and カシュー had joined (status:
    location castle) but no castle list had been reopened, so every garrison
    read one general, every sortie lacked a spare and nothing launched for
    30 minutes (owner 2026-10-11: しょうぐんがいるのに新規出撃をしてない).
    """
    month = mem.get('month')
    placed = {g for gs in (_world(mem).get('garrison') or {}).values() for g in gs or ()}
    busy = _en_route(mem)[0] | set(_world(mem).get('general_location_unknown') or ())
    names = {name for name, info in (mem.get('house_eggs') or {}).items()
             if isinstance(info, dict) and info.get('location') == 'castle' and info.get('month') == month}
    # g1075 2026-10-30 11:48 (#3077): chapter 4 recorded no house statuses,
    # while this month's roster named six generals no read castle list held.
    # An unread list is opened by its own probe, so the roster counts only
    # once every owned castle's list has been read.
    roster = mem.get('recruit_roster') or {}
    garrison = _world(mem).get('garrison') or {}
    if (roster.get('chapter') == mem.get('chapter') and roster.get('month') == month
            and all(garrison.get(c) is not None for c in _owned(mem))):
        names |= {name for name in roster.get('names') or () if name != NAME}
    return sorted(name for name in names if name not in placed and name not in busy)


def _hero_station(mem, owned):
    """The castle the newest evidence puts the hero in (home when unknown)."""
    return routes.hero_station(mem, owned)

def _arrival_castle(mem, owned):
    """Where joiners appear: the hero's current station (home if unknown).

    Uses ``_hero_station`` (complete list / valid ``hero_post`` / arrived hero
    sortie) rather than requiring a single complete list so newly recruited
    generals are tracked even when the hero's castle scrolls or moved.
    Returns None once that castle's real list refuted the current unplaced set.
    """
    castle = _hero_station(mem, owned)
    refuted = ((mem.get('unplaced_refuted_castles') or {}).get(castle)
               or mem.get('unplaced_refuted') or {})
    if (refuted.get('castle') == castle and refuted.get('month') == mem.get('month')
            and refuted.get('names') == _unplaced_castle_generals(mem)):
        return None
    return castle


SOURCE_LOCATION_RECHECK_LIMIT = 3
SORTIE_CANCELLED_OBSERVED_LIMIT = 3
# docich#5107: observation ticks a presence-cancelled sortie stays suppressed
# before the retry is allowed again (the retry is what advances the count).
SORTIE_CANCELLED_RETRY_TICKS = 200
SORTIE_CANCELLED_RETRY_HOLDS = 200
SOURCE_DEFENDER_CANCEL_LIMIT = 3
HERO_BROKEN_SORTIE_CANCEL_LIMIT = 3


def _source_location_recheck(mem, source):
    """An apparent second idle name needs its own fresh location reading."""
    present = set((_world(mem).get('garrison') or {}).get(source) or ()) - _en_route(mem)[0]
    unknown = present & set(_world(mem).get('general_location_unknown') or ())
    if len(present) < 2 or not unknown or len(present - unknown) >= 2:
        return None
    scope = [mem.get('chapter'), mem.get('month'), sorted(present), sorted(unknown)]
    old = (mem.get('source_location_rechecks') or {}).get(source) or {}
    attempts = old.get('attempts', 0) if old.get('scope') == scope else 0
    if type(attempts) is not int or attempts < 0:
        attempts = SOURCE_LOCATION_RECHECK_LIMIT
    return {'scope': scope, 'attempts': attempts}


def _source_location_recheck_due(mem, source):
    recheck = _source_location_recheck(mem, source)
    return recheck is not None and recheck['attempts'] < SOURCE_LOCATION_RECHECK_LIMIT


def _source_spare_missing(order, mem, *, allow_probe=False):
    if (_plan_region(mem).get('orders') or {}).get(order['step']) == 'launched_unconfirmed':
        return False  # reconcile an issued sortie; do not cancel its carried-kit receipt
    if order.get('roster_probe') is True:
        return False  # read-only: opening the list dispatches nobody
    source = _source(order, mem)
    present = (_world(mem).get('garrison') or {}).get(source)
    # A genuine arrival or newly joined general may have changed the list
    # since it was measured. Preserve those evidence-gathering reads; a
    # recorded singleton elsewhere must not launch a doomed sortie.
    if ((_reserve_source_guard(order, mem) or order.get('source_probe') is True)
            and _source_location_recheck(mem, source) is not None):
        return not (allow_probe and _source_location_recheck_due(mem, source))
    if (allow_probe and order.get('source_probe') is True
            and (present is None or routes.probe_due(mem, source))):
        return False  # an unread/arriving roster needs its own receipt
    unavailable = _en_route(mem)[0] | set(_world(mem).get('general_location_unknown') or ())
    # An order that names a general this castle no longer holds cannot start:
    # the base chart keeps names from its own snapshot (g1190 2026-11-18
    # 65-10: the chapter-11 chart named キャロット for アエンタール long after
    # he died, so next_order kept returning it and no fresh order ran).
    named = (_plan_region(mem).get('general_override', {}).get(order['step'])
             or order.get('general'))
    partial = (_world(mem).get('garrison_partial') or {}).get(source) or ()
    picked_live = (_plan_region(mem).get('active') == order.get('step')
                   and _plan_region(mem).get('sortie_general', {}).get(order['step']) == named)
    if (present is not None and isinstance(named, str)
            and named not in (chart_adjust.PROBE_GENERAL, NAME, 'しょうぐん')
            and order.get('source_probe') is not True
            and order['step'] not in (_plan_region(mem).get('source_override') or {})
            and not chart.is_boss_castle(order.get('target'))
            and not picked_live
            and named not in present and named not in partial and named not in unavailable):
        return True   # a boss retry may still substitute a fit general from the list
    if (present is not None and _unplaced_castle_generals(mem)
            and source == _arrival_castle(mem, _owned(mem))):
        return False   # fresh joiners are checked by _keep_sortie_defender
    if (_plan_region(mem).get('active') != order.get('step')
            and not chart.guard_free(mem.get('chapter'))
            and order.get('boss_last_general') is not True
            and isinstance(present, (list, tuple)) and present
            and len(set(present) - unavailable) < 2
            and not _boss_sole_consolidation_permitted(order, mem)):
        return True  # pre-flight only: never reopen a plan for the last defender
    # The hero's castle must keep HERO_CASTLE_GUARD generals beside the hero.
    # g1163 2026-11-09 04:39: a plan order sent a general from アルマムーン
    # (hero + 2), the real list cancelled it (sortie_held_hero_guard) and the
    # bot idled for the next chart. Decide it before opening the castle menu.
    if (_plan_region(mem).get('active') != order.get('step')
            and len(_owned(mem)) > 1
            and order.get('source_probe') is not True
            and str(order.get('step') or '').startswith(
                (chart_adjust.INTERIM_PREFIX, chart_adjust.PLAN_PREFIX))
            and source == chart.home_castle(mem.get('chapter') or 0)
            and isinstance(present, (list, tuple)) and present
            and chart_adjust.hero_guard_short(set(present) - unavailable,
                                              order.get('general'))):
        return True
    return (_reserve_source_guard(order, mem) and present is not None
            and len(set(present) - unavailable) < 2)


PLAN_STEP_CONTEXT_MAPS = ('order_context', 'card_override', 'general_override',
                          'sortie_general', 'source_override')
# Canonical lifecycle sets live in state.lifecycle; keep the imported names
# here because planner modules historically import them from strategy.orders.


def _referenced_steps(mem):
    """Steps a live part of the state can still resolve.

    Mirrors the keep set of the state budget's retired-step trim
    (state_budget._prune_retired_step_maps): live orders, marches and flow
    state, the active/attack slots, re-arm waits and retry context.
    """
    plan = _plan_region(mem)
    orders = plan.get('orders') if isinstance(plan.get('orders'), dict) else {}
    referenced = {step for step, status in orders.items()
                  if status in LIVE_ORDER_STATES}
    world = _world(mem)
    for key in ('sorties', 'launched_orders'):
        section = world.get(key)
        if isinstance(section, dict):
            referenced.update(section)
    flow = _flow(mem)
    if isinstance(flow, dict):
        referenced.update(key for key in flow if isinstance(key, str))
    for key in ('active', 'attack'):
        step = plan.get(key)
        if isinstance(step, str) and step:
            referenced.add(step)
    rearm = plan.get('plan_step_rearm')
    if isinstance(rearm, dict):
        referenced.update(rearm)
    retry = mem.get('retry_context')
    if isinstance(retry, dict):
        referenced.update(key for key in retry if isinstance(key, str))
    return referenced


def drop_retired_step_context(mem):
    """Drop per-step plan context for steps nothing live can read again.

    The state budget trims the same maps as a last resort (#4053), but only
    once the record is already over the read limit: g1163 chapter 9 reached
    356 274 bytes against the 262 144 limit, 185 KB of it ``order_context``
    for steps whose orders had long settled. Drop the context where orders
    settle instead, so a chapter's record stops growing with its failures.
    Readers (strategy.execution / strategy.orders / flows.deploy) always
    look a step up through a live order or march, so an unreferenced step's
    context is unreachable (docich#4054). The budget trim stays as the
    backstop for state written before this cleanup existed.
    """
    plan = _plan_region(mem)
    referenced = _referenced_steps(mem)
    for key in PLAN_STEP_CONTEXT_MAPS:
        section = plan.get(key)
        if not isinstance(section, dict):
            continue
        for step in list(section):
            if step not in referenced:
                section.pop(step, None)
        if not section:
            plan.pop(key, None)


# docich#5020: a defense/boss battle that closes the destination picker before
# the target commits ends the order as launched_unconfirmed. Within the same
# month the picker may be re-opened by driving the same order again -- the
# general and the carried cards stay as planned and the picker screen is read
# for real -- at most SORTIE_PICKER_RESUME_LIMIT times per step. Once the
# budget is spent the incident returns to the launched_unconfirmed terminal.
SORTIE_PICKER_RESUME_LIMIT = 2    # same-month driven picker re-opens per step
# docich#5965: the game itself can restore the marker after every battle
# interruption. Those returns spend no driven budget, so an order whose
# target the screens never confirm could close the picker forever and hold
# the month. Bound the closes themselves.
SORTIE_RESUME_CLOSE_LIMIT = 4     # same-month picker closes without a verified target


def _sortie_resume_row(mem, step):
    row = (_flow(mem).get('sortie_resume') or {}).get(step)
    return row if isinstance(row, dict) else None


def _sortie_resume_arm(mem, step):
    """Arm this interruption's same-month picker re-open budget.

    Returns ``(armed, used)``: whether a resume drive may run and how many
    driven re-opens this step already spent in the observed month. A month the
    policy never read cannot prove the same-month bound, so it does not arm.
    """
    month = mem.get('month')
    if (_flow(mem).get('sortie_resume_exhausted') or {}).get(step) == month:
        # docich#5965: this step already closed its resume budget this month
        # without a confirmed target. Re-arming it would restart the same
        # interruption cycle and hold the month again.
        return False, int((_sortie_resume_row(mem, step) or {}).get('used') or 0)
    ledger = _flow(mem).setdefault('sortie_resume', {})
    row = ledger.get(step)
    if not isinstance(row, dict) or row.get('month') != month:
        row = {'month': month, 'used': 0}
        ledger[step] = row
    row.pop('owed', None)
    row.pop('picker_active', None)
    used = int(row.get('used') or 0)
    row['armed'] = month is not None and used < SORTIE_PICKER_RESUME_LIMIT
    return row['armed'], used


def _sortie_resume_due(mem, step):
    """A driven re-open is still owed and the month has not moved."""
    row = _sortie_resume_row(mem, step)
    return bool(row and row.get('armed') is True
                and mem.get('month') is not None
                and row.get('month') == mem.get('month')
                and int(row.get('used') or 0) < SORTIE_PICKER_RESUME_LIMIT)


def _sortie_resume_owe(mem, step):
    """The cancelled sortie's re-dispatch owes one picker re-open."""
    row = _sortie_resume_row(mem, step)
    if isinstance(row, dict):
        row.pop('armed', None)
        row.pop('picker_active', None)
        row['owed'] = True


def _sortie_resume_resumed(mem, step, *, driven):
    """The picker re-opened for this interruption: record ``resumed``.

    A driven re-open spends the same-month budget; the game's own marker
    return (``sortie_target_resumed``) does not. Repeated frames of an already
    open picker spend nothing.
    """
    row = _sortie_resume_row(mem, step)
    if not isinstance(row, dict):
        return
    if driven and not row.get('owed'):
        return
    if not driven and not row.get('armed'):
        return
    row.pop('armed', None)
    row.pop('owed', None)
    row['picker_active'] = True
    if driven:
        row['used'] = int(row.get('used') or 0) + 1
    # docich#5020: a resumed interruption made progress, so the cancellation
    # that opened it must not count toward the retry guard's failure budget
    # (``SORTIE_CANCELLED_OBSERVED_LIMIT``). Otherwise the guard would kill
    # the order on the third cancellation even though the resume mechanism
    # already handled the first two, and the exhausted order could never
    # return to the ordinary unconfirmed path.
    counts = mem.get('sortie_cancelled_observed_counts') or {}
    counts.pop(step, None)
    _record(mem, 'launch_interrupted_by_battle', chart_step=step,
            resulting_event='resumed',
            observed_metric={'resume': {'outcome': 'resumed',
                                        'driven': bool(driven),
                                        'used': int(row.get('used') or 0),
                                        'limit': SORTIE_PICKER_RESUME_LIMIT}},
            reason=('再駆動で行き先ピッカーが再オープンしたため再開を記録' if driven
                    else 'ゲーム側が出撃先マーカーを戻したため再開を記録'))


def _sortie_resume_target_unverified(mem, step):
    """Count a resumed picker that closed without a verified target.

    Keep this budget separate from ordinary target-cancel limits: a failed
    resumed picker may be reopened once more, but the second failure returns
    the order to its original launched_unconfirmed terminal state.
    """
    row = _sortie_resume_row(mem, step)
    if not isinstance(row, dict) or row.get('picker_active') is not True:
        return None
    row.pop('picker_active', None)
    used = int(row.get('used') or 0)
    closed = int(row.get('closed') or 0) + 1
    row['closed'] = closed
    result = {'used': used, 'limit': SORTIE_PICKER_RESUME_LIMIT,
              'closed': closed, 'close_limit': SORTIE_RESUME_CLOSE_LIMIT}
    if used >= SORTIE_PICKER_RESUME_LIMIT:
        _sortie_resume_outcome(
            mem, step, 'exhausted',
            reason='再開した出撃先ピッカーで目標を確認できない状態が上限に達したため、通常の取消回数とは分離して再開を終了')
        result['outcome'] = 'exhausted'
    elif closed >= SORTIE_RESUME_CLOSE_LIMIT:
        # docich#5965: the game re-opened the picker every time the battle
        # interrupted, so no driven budget was ever spent. The screens still
        # cannot confirm this target: settle the order instead of letting the
        # interruption cycle hold the month with zero launches.
        _sortie_resume_outcome(
            mem, step, 'exhausted',
            reason='戦闘割り込みのたびに戻る出撃先ピッカーで目標を確認できないまま再開回数の上限に達したため、月を占有せず出撃未確定として閉じる')
        result['outcome'] = 'exhausted'
    else:
        row['owed'] = True
        result['outcome'] = 'retry'
    return result


def _sortie_resume_outcome(mem, step, outcome, *, reason):
    """Close the interruption incident with ``established``/``exhausted``."""
    row = _sortie_resume_row(mem, step)
    if row is None:
        return
    used = int(row.get('used') or 0)
    (_flow(mem).get('sortie_resume') or {}).pop(step, None)
    if outcome == 'exhausted':
        # Bound the whole month, not just this ledger row: arm() refuses
        # an exhausted step so the interruption cycle cannot restart it.
        _flow(mem).setdefault('sortie_resume_exhausted', {})[step] = mem.get('month')
    _record(mem, 'launch_interrupted_by_battle', chart_step=step,
            resulting_event=outcome,
            observed_metric={'resume': {'outcome': outcome,
                                        'used': used,
                                        'limit': SORTIE_PICKER_RESUME_LIMIT}},
            reason=reason)


def _sortie_resume_reconcile(mem):
    """Settle open resume ledgers from the facts this observation holds.

    A ledger whose month passed can never resume again (the bound is
    same-month only) and a step that reached a terminal state no longer owes a
    picker, so both drop their drive flags. A ``launched`` step is the
    interruption incident's ``established`` outcome.
    """
    ledger = _flow(mem).get('sortie_resume') or {}
    if not ledger:
        return
    status = _plan_region(mem).get('orders') or {}
    month = mem.get('month')
    for step, row in list(ledger.items()):
        if not isinstance(row, dict):
            ledger.pop(step, None)
            continue
        if month is not None and row.get('month') != month:
            ledger.pop(step, None)
            continue
        if status.get(step) == 'launched':
            _sortie_resume_outcome(mem, step, 'established',
                reason='割り込まれた出撃の発射が別経路で確定したため再開の帰結を成立として記録')
        elif status.get(step) in ('failed', 'done'):
            row.pop('armed', None)
            row.pop('owed', None)


def note_failed_local_step(mem, step):
    """Record the content-name failure used by the replan suppression window.

    ``_finish_order`` normally writes this marker, but bounded flow failures can
    retire an order directly. Without the same marker the rebuilt plan re-arms
    that order on the very next observation instead of letting later pending
    orders run (docich#7021).
    """
    if not isinstance(step, str) or not step:
        return
    mem.setdefault('failed_local_step', {})[step.rsplit(':', 1)[-1]] = int(mem.get('tick') or 0)


ROSTER_PROBE_MONTH_FAIL_LIMIT = 2   # roster_probe の同一城・当月失敗上限（再発行ループ抑止）


def _roster_probe_month(value):
    """月キーを比較用に正規化する（数値は int、'42-6' 形式の文字列はそのまま）。"""
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return value


def note_roster_probe_failed(mem, step, order=None):
    """Record one same-month roster_probe failure for its source castle.

    Called when a roster_probe order fails (``_finish_order``'s failed
    branch, and the direct ``orders[step] = 'failed'`` retirements in the
    castle-jump flow, always before the interim order is popped so the
    probe identity is still resolvable). Two failures at one castle in
    one month block re-issuing the probe there until the month changes;
    ``roster_read_due`` itself is never popped here.
    """
    if order is None:
        order = _order_for_step(mem, step)
    if not (isinstance(order, dict) and order.get('roster_probe')):
        return
    source = order.get('source')
    if not (isinstance(source, str) and source):
        try:
            source = _source(order, mem)
        except Exception:
            source = None
    if not (isinstance(source, str) and source):
        return
    month = _roster_probe_month(mem.get('month'))
    tick = mem.get('tick')
    tick = tick if type(tick) is int else int(tick or 0)
    failed = mem.setdefault('roster_probe_failed', {})
    if not isinstance(failed, dict):
        failed = mem['roster_probe_failed'] = {}
    previous = failed.get(source)
    if isinstance(previous, dict) and _roster_probe_month(previous.get('month')) == month:
        count = int(previous.get('count') or 0) + 1
    else:
        count = 1
    failed[source] = {'month': month, 'count': count, 'tick': tick, 'step': step}


def roster_probe_blocked(mem, source):
    """True when roster_probe already failed twice at source this month."""
    if not (isinstance(source, str) and source):
        return False
    failed = mem.get('roster_probe_failed') or {}
    if not isinstance(failed, dict):
        return False
    entry = failed.get(source)
    if not isinstance(entry, dict):
        return False
    return (_roster_probe_month(entry.get('month'))
            == _roster_probe_month(mem.get('month'))
            and int(entry.get('count') or 0) >= ROSTER_PROBE_MONTH_FAIL_LIMIT)


def _finish_order(mem, state, **fields):
    terminal_decision = fields.pop('terminal_decision', None)
    step = _plan_region(mem).get('active')
    if step and state in ('failed', 'done', 'launched', 'launched_unconfirmed'):
        flow_state = _flow(mem)
        for key in ('boss_companion_wait', 'boss_companion_wait_expired'):
            section = flow_state.get(key)
            if isinstance(section, dict):
                section.pop(step, None)
        for key in ('boss_companion_source_wait', 'boss_companion_source_wait_expired'):
            section = mem.get(key)
            if isinstance(section, dict):
                section.pop(step, None)
    if step:
        # Keep the resolved order identity on the terminal record. Interim
        # orders live in chart_adjust.interim_order rather than chart_plan, so
        # the audit cannot recover their purpose after the active step retires.
        order = (_order_for_step(mem, step) or {}) if state == 'failed' else {}
        for key in ('purpose', 'general', 'source', 'target'):
            value = order.get(key)
            if not fields.get(key) and isinstance(value, str) and value:
                fields[key] = value[:32 if key == 'purpose' else 48]
        _plan_region(mem).setdefault('orders', {})[step] = state
        if state == 'launched':
            _sortie_resume_outcome(mem, step, 'established',
                reason='出撃の発射が確定したため、割り込み再開の帰結を成立として記録')
            # A new sortie carries a fresh kit: attempted uses from the
            # previous one must not shrink it (``kit_spent`` is per sortie).
            # Move the old multiset onto that sortie first; a re-launched boss
            # step can still belong to the earlier unit when it enters late.
            previous = _sorties(mem).get(step)
            prior_spent = [card for card in ((mem.get('kit_spent') or {}).get(step) or ())
                           if isinstance(card, str)]
            if isinstance(previous, dict) and prior_spent:
                own = previous.setdefault('kit_spent', [])
                if isinstance(own, list):
                    missing = Counter(prior_spent) - Counter(own)
                    own.extend(missing.elements())
            (mem.get('kit_spent') or {}).pop(step, None)
            (mem.get('sortie_confirm_miss') or {}).pop(step, None)
        _record(mem, terminal_decision or 'order_' + state, chart_step=step, **fields)
        if state == 'failed':
            # Remember the content name: a rebuilt plan gives the same content a
            # new execution id, so it would be re-issued at once (g1133
            # 2026-11-05: the boss order failed 96 times in ten minutes because
            # no castle menu opened at either source).
            note_failed_local_step(mem, step)
            # A failed roster_probe counts toward its source castle's
            # same-month re-issue block. This runs before the interim
            # order is popped below (RETIRED_ORDER_STATES), while the
            # probe order is still resolvable via ``order`` above.
            note_roster_probe_failed(mem, step, order if order else None)
            from . import goals
            goal_kind = {'retake': 'retake', 'move': 'move'}.get(order.get('purpose'))
            if goal_kind:
                goals.note_attempt(mem, goal_kind, 'failed', target=order.get('target'))
    _plan_region(mem)['active'] = None
    if state in ('failed', 'pending', 'launched_unconfirmed'):
        # The order ended before a confirmed departure -- failed, abandoned,
        # or the destination picker closed without a recorded send -- so the
        # cards this attempt had taken may be back in the field: make their
        # kinds unknown instead of keeping a count the cancel just invalidated.
        # The next card-panel read or the full-inventory read fills it in
        # again. 'done'/'launched' keep the ledger (the carried copies left
        # the field).
        from .bargains import forget_picked
        forget_picked(mem)
    else:
        mem['picked'] = []
    if state in RETIRED_ORDER_STATES:
        # A finished interim order must leave the interim slot: the state
        # budget prunes its 'done'/'failed' status, after which ``_orders``
        # and ``_mechanical_interim`` both read the absent entry as
        # "not started" and the same interim step re-issues forever (g1190
        # chapter 9: roster probe I:381454:101 looped for hours).
        adjust = mem.get('chart_adjust') or {}
        interim = adjust.get('interim_order')
        if interim and interim.get('step') == step:
            adjust['interim_order'] = None
        # The active slot is clear now, so the settled step is unreferenced
        # unless a live march still resolves it (docich#4054).
        drop_retired_step_context(mem)


SOURCE_MISS_LIMIT = 3         # failed castle menus per order before giving the source up


def _source(order, mem):
    bound = bound_fields(order, mem)
    if order.get('_execution_bound') is True:
        return bound['source'] if bound is not None else None
    override = _plan_region(mem).get('source_override') or {}
    step = order.get('step')
    if step in override:
        return override[step]
    # A rebuilt plan gives the same content a new execution id (“A:<rid>:M1”),
    # so a fallback decided for the content must survive that: g1133 2026-11-05
    # fell back to the home castle 96 times in ten minutes because each rebuild
    # forgot the decision and aimed at the unopenable castle again.
    local = step.rsplit(':', 1)[-1] if isinstance(step, str) else None
    # A synthetic or partial order may carry no source at all; answer None
    # instead of raising so a readiness gate can treat it as unjudgeable.
    return override.get(local, order.get('source'))


def _give_up_source(mem, order):
    """Bound A on a castle that never opens its menu (g401: 900 presses).

    The chart's own source falls back to the home castle once, as for an
    empty general list; after that the order fails with evidence so the next
    order (or an off-chart sortie) runs instead of a permanent loop.
    """
    step = order['step']
    source = _source(order, mem)
    if (_plan_region(mem).get('orders') or {}).get(step) == 'launched_unconfirmed':
        _world(mem).setdefault('sorties', {})[step]['verification_unavailable'] = True
        _plan_region(mem)['active'] = None
        _record(mem, 'sortie_verification_held', chart_step=step,
                reason='出撃元の一覧を開けないため未確定の出撃を維持し再指示を抑止')
        return
    home = chart.home_castle(mem.get('chapter') or 0)
    # Navigation state is left to the nav_reset of this same miss: dropping
    # the cell would freeze the camera on open sea again (g358).
    # Reset by assignment, not by pop: g1133 2026-11-05 kept source_miss at 5
    # for an hour (the pop never reached the persisted state, while plain
    # assignments such as orders[...] did), so the give-up fired on every
    # observation and the order could never even start walking (issue #3417).
    miss_map = mem.setdefault('source_miss', {})
    misses = miss_map.get(step, 0)
    miss_map[step] = 0
    garrison = _world(mem).get('garrison') or {}
    if source != home and home in _owned(mem):
        # The home castle may keep only the hero, so the fallback source cannot
        # send anyone: g1133 2026-11-05 aimed at the home castle on every
        # observation while no sortie could ever leave it. Fail the order so
        # the plan offers another (a castle that still has a spare).
        if _last_castle_held(mem, {**order, 'source': home}):
            _finish_order(mem, 'failed', deviation_reason=f'{source}で決定しても城メニューが{misses}回開かず、本城も出せない',
                          observed_metric={'source': source, 'menu_miss': misses, 'home': home},
                          reason='出撃元の城を選べず、本城も将軍1人のため出撃できないので指示を諦める')
            return
    if (source != home and home in _owned(mem)
            and not _plan_region(mem).get('source_override', {}).get(step)
            and routes.order_allowed(mem, order, home)):
        _plan_region(mem).setdefault('source_override', {})[step] = home
        _plan_region(mem)['source_override'].setdefault(step.rsplit(':', 1)[-1], home)
        garrison.pop(source, None)
        # A counter, not a decision record: the caller that logs this keeps
        # source_miss and the override out of the persisted state (g1133
        # 2026-11-05 probe: override null and source_miss 5 on all 224 calls),
        # so it fired on every observation - 94 records in five minutes.
        _tally(mem, 'source_fallback')
        return
    _finish_order(mem, 'failed', deviation_reason=f'{source}で決定しても城メニューが{misses}回開かない',
                  observed_metric={'source': source, 'menu_miss': misses},
                  reason='出撃元の城を選べないため指示を諦めて次の指示へ進む')


def _near_goal(mem, order, name, mode):
    near = mem.get('near_goal') or {}
    return near.get('step') == order['step'] and near.get('goal') == name and near.get('mode') == mode


def _recall_owned(mem, chapter, owned, origin=None):
    """Drop recall targets a march cannot reach.

    Owner rule (2026-11-15): on a corridor chapter the black ground is a
    cliff, so a castle that merely looks near on screen can be unreachable —
    a unit sent there marches into the cliff forever. From the origin's
    nearest corridor castle, drop candidates ``march_blocked`` reports
    unreachable. A corridor-less chapter, no valid origin, or nothing left
    keeps the whole owned list.
    """
    road = chart.corridor(chapter) or ()
    cells = chart.castles(chapter) or {}
    measured = (isinstance(origin, (list, tuple)) and len(origin) == 2
                and all(type(v) is int for v in origin))
    gate = chart.gateway(chapter)
    if gate and owned and not measured:
        # The picker's ▲ is usually ambiguous, so the camp cell stays unknown
        # (owner 2026-11-17: the ring was steered at the cliff). The castles the
        # recalled general sortied from say which half he is in: a back-half
        # departure means a back-half camp.
        state = _flow(mem).get('recall') or {}
        sources = [( _sorties(mem).get(step) or {}).get('source')
                   for step in (state.get('sorties') or ())]
        back_only = [s for s in sources if s in gate['back']]
        front_only = [s for s in sources if s in gate['front']]
        if back_only and not front_only:
            back = [c for c in owned if c in gate['back']]
            if back:
                return sorted(back)
    if gate and owned and measured:
        # The halves of a gateway chapter are split by an impassable cliff
        # (owner 2026-11-17, chapter 11): a general who retreated in the back
        # half was sent at the nearest front castle, walked into the chasm and
        # camped on the edge for good. Judge the side from the measured origin
        # and stay on it; the hub is the one castle both halves reach.
        hub = gate['hub']
        if set(owned) <= {hub} and hub in owned:
            # Only the shared hub is allowed this frame; it is the one castle
            # both halves can walk to.
            return [hub]
        # Ownership comes from the run's own captures, not only from this
        # frame's Y map: g1190 2026-11-17 21:1x had タタール/ネペンテ owned but
        # unflagged, so the back-half group looked empty and a back-half camper
        # was sent to ジャンセニア across the chasm.
        universe = sorted(set(c for c in _owned(mem) if c in cells) | set(owned))
        back = [c for c in universe if c in gate['back']]
        front = [c for c in universe if c in gate['front']]
        if back and front:
            # The shared hub cannot identify which side the camp is on:
            # including it in both distances makes a hub-adjacent camp tie.
            def _nearest(group):
                return min(sum((cells[c][a] - origin[a]) ** 2 for a in (0, 1))
                           for c in group)
            side = back if _nearest(back) < _nearest(front) else front
            kept = [c for c in owned if c in set(side)] or side
            return sorted([*kept, *([hub] if hub in universe and hub not in kept else [])])
        if back or front:
            # Only one side has an owned castle; keep the shared hub as a
            # reachable alternative without reintroducing the opposite side.
            side = back or front
            kept = [c for c in owned if c in set(side)] or side
            return sorted([*kept, *([hub] if hub in universe and hub not in kept else [])])
    if (not road or not measured):
        return owned
    if chapter == 9 and not chart.ch9_boss_approachable(origin):
        last = road[-1]
        owned = [c for c in owned if c != last] or owned
        road = [c for c in road if c != last] or road
    entry = min((c for c in road if c in cells),
                key=lambda c: (cells[c][0] - origin[0]) ** 2 + (cells[c][1] - origin[1]) ** 2,
                default=None)
    if entry is None:
        return owned
    road_set = set(owned) | set(road)
    reachable = [c for c in owned
                 if c in road and not chart.march_blocked(chapter, entry, c, road_set)]
    return reachable or owned


def _recall_position(state):
    """The recalled unit's measured world cell as ints, or None.

    The camp's own cell ``camp_world`` wins; otherwise the bound ``origin``.
    ``camp_world`` is the tent itself (field cursor arithmetic from the
    detection-time origin, or the Y view's opening cursor that いどう places
    on the camp), while ``origin`` is only the field cursor's cell when it
    was bound — at fresh detection the cursor can still sit at the hero's
    castle, so ranking castles by ``origin`` sent front camps back to
    アルマムーン even with the tent measured. The destination distance and
    the reachability filter of ``_recall_owned`` must judge from the same
    position: with only ``camp_world`` known the cliff filter used to see
    no position at all.
    """
    if not isinstance(state, dict):
        return None
    for key in ('camp_world', 'origin'):
        value = state.get(key)
        if (isinstance(value, (list, tuple)) and len(value) == 2
                and all(type(axis) in (int, float) and math.isfinite(axis) for axis in value)):
            return [round(axis) for axis in value]
    return None


def _ch9_leg_ends(mem, state, owned):
    """Keep a cliff-west ch9 camper on the road leg it was marching.

    Only when the camper is named and an end of its last march is a candidate
    that has not already refused a camp twice; otherwise ``owned`` is kept.
    """
    if mem.get('chapter') != 9:
        return owned
    spot = state.get('camp_world') or state.get('origin')
    if not (isinstance(spot, (list, tuple)) and len(spot) == 2) \
            or chart.ch9_boss_approachable(spot):
        return owned
    leg = sortie_leg(mem, general=state.get('general') or state.get('fort_actor')) or ()
    road = chart.corridor(9) or ()
    blocked = _flow(mem).get('camp_recall_blocked') or {}
    ends = [c for c in owned if c in leg and c not in road[-1:]
            and int(blocked.get(c) or 0) < 2]
    return ends or owned


def _recall_goal(mem, flags=None):
    """Nearest owned castle to the recalled unit's own position.

    The bound ``origin`` cell wins first; without one, each recalled sortie's
    recorded departure castle serves as the unit's position proxy so the goal
    follows the recalling unit instead of fixing on the hero's garrison
    (#2907). Only when neither is known does the hero's castle apply, then
    the sole owned castle. ``hero_castle`` keeps the distance tie-break.
    """
    chapter = mem.get('chapter') or 0
    cells = chart.castles(chapter)
    state = _flow(mem).get('recall') or {}
    # The cliff filter judges from the camp's measured cell even when only
    # camp_world bound (owner 2026-12-15: 崖や障害物を挟む城は除く).
    owned = _recall_owned(mem, chapter, sorted(c for c in _owned(mem) if c in cells
                                             and (flags is None or flags.get(c) == 'own')),
                          origin=_recall_position(state))
    owned = _ch9_leg_ends(mem, state, owned)
    # Owner 2026-11-18 02:3x: a general who sortied into the back half must
    # come back through the shared hub, always and first. The two-leg plan is
    # dropped: what looked like a cliff problem was mostly the castle sprite
    # being read as a camp (the recall never left the field). Returning to
    # タタール keeps him where the back-half waves start.
    gate_hub = chart.gateway(chapter)
    if gate_hub and gate_hub['hub'] in owned:
        for step in (state.get('sorties') or ()):
            row = _sorties(mem).get(step) or {}
            target = row.get('target') or row.get('planned_target')
            if target in gate_hub['back']:
                return gate_hub['hub']

    hero = [c for c in owned if NAME in ((_world(mem).get('garrison') or {}).get(c) or ())]
    if not hero:
        # The monthly status walk records the hero's own location. Use it only
        # when it was observed and names an owned castle: the picker's goal
        # was null with five own castles while the hero stood in one of them
        # (g1163 2026-11-14 08:59/09:01).
        row = ((mem.get('general_statuses') or {}).get('statuses') or {}).get(NAME) or {}
        located = (row.get('location') if isinstance(row, dict)
                   and row.get('location_observed') is True else None)
        if located in owned:
            hero = [located]
    hero_castle = (hero[0] if len(hero) == 1 and NAME not in _en_route(mem)[0]
                   and NAME not in (_world(mem).get('general_location_unknown') or ()) else None)
    blocked = _flow(mem).get('camp_recall_blocked') or {}

    def _rank(c, distance):
        # A castle that already failed to receive this camp twice (a cliff on
        # the way) ranks behind every unblocked one, so the recall tries
        # another castle instead of camping again at the same wall.
        count = blocked.get(c) if isinstance(blocked, dict) else None
        return (1 if type(count) is int and count >= 2 else 0, distance,
                c != hero_castle, c)

    # camp_world is the camp's own world cell measured through the field
    # cursor; it resolves even when the roof-anchored origin never bound, so
    # the Y-jump goal stops falling back to the きかん picker (docich#4755).
    # A recall queued by the monthly walk may have no origin/camp_world this
    # cycle; the last measured camp world is still the unit's position and
    # keeps the goal on the nearest own castle instead of falling back to the
    # hero's capital (owner 2026-11-22: Y-jump always picked アルマムーン).
    # camp_world (the tent) outranks origin (the cursor cell at bind time):
    # at fresh detection the cursor can still be at the hero's castle while
    # camp_world already names the tent, and ranking by origin alone sent
    # front camps back to アルマムーン.
    last_camp = _flow(mem).get('camp_last_world')
    origin = state.get('camp_world') or state.get('origin') or last_camp
    if (isinstance(origin, (list, tuple)) and len(origin) == 2
            and all(type(value) in (int, float) for value in origin)):
        # camp_world arrives as cursor arithmetic, so it is often float;
        # round once here instead of rejecting the whole position (docich#4755).
        origin = [round(value) for value in origin]
        # Units march directly; axis-summed distance can rank a diagonal
        # nearer castle behind a farther one. Squaring avoids rounding ties.
        return min(owned, key=lambda c: _rank(
            c, sum((cells[c][a] - origin[a]) ** 2 for a in (0, 1)))) if owned else None
    # origin が束縛できない場合は、帰還する本人の出撃元を代理の現在地として
    # 距離判定へ使う（issue #2907 の方向 b）。出撃元が自軍城でなくなって
    # いても座標は有効なので、そこへ最も近い自軍城を選べる。
    # 現在の帰還状態（新規野営・月次タスク）は step 一覧を持たないため、
    # 本人の将軍名から章内の出撃記録を辿って代理位置を復活させる。名前が
    # 無い匿名野営では従来どおり位置なしとして扱う。砦・ボス系は専用経路
    # （_fort_recall_goal / boss redirect）が宛先を決めるため対象外。
    steps = state.get('sorties') or ()
    if (not steps and state.get('general') and not state.get('fort')
            and not state.get('boss') and not state.get('boss_move')):
        steps = [step for step, row in _sorties(mem).items()
                 if isinstance(row, dict)
                 and row.get('general') == state['general']][-3:]
    positions = []
    for step in steps:
        row = _sorties(mem).get(step) or {}
        # The castle he fought at locates a retreating general better than the
        # castle he left: g1190 2026-11-18 marched from アルマムーン to the front,
        # retreated, and the departure-only proxy sent him all the way home
        # every month (staging then had to push him out again).
        cell = cells.get(row.get('target') or row.get('planned_target'))
        if cell is None:
            cell = cells.get(row.get('source'))
        if cell is not None:
            positions.append(cell)
    if positions:
        # 複数の位置を持つ場合は合計距離が最小の城（重心に近い）を選ぶ。
        return min(owned, key=lambda c: _rank(
            c, sum(sum((cells[c][a] - o[a]) ** 2 for a in (0, 1)) for o in positions))) if owned else None
    if hero_castle:
        return hero_castle
    if state.get('task_recall') or state.get('retreat_recheck') or state.get('anonymous_recheck'):
        # A monthly task or retreat/anonymous recheck is an explicit return
        # instruction: never leave the destination unresolved. With no measured
        # position and no unique hero castle the old tail returned None, the
        # picker fallback then confirmed the camp itself and recorded a non-move
        # as dispatched (live g1342 2026-11-25 01:11 and g1639 2026-12-14,
        # キッシュ). Any owned castle is a better destination than staying
        # camped; prefer the chapter's home.
        home = chart.home_castle(chapter)
        if home in owned:
            return home
        return owned[0] if owned else None
    return owned[0] if len(owned) == 1 else None
def _fort_recall_goal(mem, state):
    """The nearest own castle to the 砦, by whichever position is measured.

    Owner rule (2026-11-04): a 砦's general leaves for the nearest own castle,
    not for the hero's castle. _recall_goal ends on the hero's castle when it
    cannot bind a position, so a 砦 must not consult it first — g1097
    2026-11-02 17:25-17:33 (ヘパイストス, HP19/49, in a 砦 with キール) opened the
    picker with no own castle in view and got アルマムーン for that reason.

    Position, in order: the measured camp cell (origin, else camp_world — the
    Y view opens on the 砦's own sortie marker); the latest departure of a
    general seen in this 砦 — the fort holds them together, so a mate's record
    locates it as well as his own; the home castle only when neither exists.
    Any own castle supplies him.
    """
    chapter = mem.get('chapter') or 0
    cells = chart.castles(chapter)
    origin = _recall_position(state)
    owned = _recall_owned(mem, chapter, sorted(c for c in _owned(mem) if c in cells),
                          origin=origin)
    if not owned:
        return None

    def nearest(x, y):
        return min(owned, key=lambda c: ((cells[c][0] - x) ** 2 + (cells[c][1] - y) ** 2, c))

    if origin is not None:
        return nearest(*origin)
    general = state.get('general')
    members = [name for name in (state.get('fort_members') or ()) if isinstance(name, str)]
    if isinstance(general, str) and general not in members:
        members.append(general)
    sorties = [s for s in _sorties(mem).values()
               if isinstance(s, dict) and s.get('general') in members
               and s.get('source') in cells and type(s.get('tick')) is int]
    if sorties:
        return nearest(*cells[max(sorties, key=lambda s: s['tick'])['source']])
    home = chart.home_castle(chapter)
    return home if home in owned else owned[0]


BOSS_TARGET_CANCEL_LIMIT = 4   # the boss sortie is worth more retries


def _garrison_move(mem, general, source=None, target=None):
    """A general left ``source`` and/or now holds ``target`` (known lists only)."""
    from ..os_layer.roster import dirty_status
    dirty_status(mem, [general] if general else None, fields=('hp', 'location'))
    routes.invalidate_roster_freshness(mem, source, target)
    garrison = _world(mem).setdefault('garrison', {})
    # Movement-derived roster changes are not new observations.
    observed = _world(mem).setdefault('garrison_observed_at', {})
    observed.pop(source, None)
    observed.pop(target, None)
    if source and garrison.get(source) is not None:
        garrison[source] = [g for g in garrison[source] if g != general]
    if target and general:
        _world(mem)['general_location_unknown'] = [g for g in _world(mem).get('general_location_unknown') or () if g != general]
        here = [g for g in garrison.get(target) or () if g != general]
        garrison[target] = [*here, general]
    # A page is a snapshot of the roster from when it was read. The move is
    # authoritative for the mover, so update the page instead of dropping it:
    # the other names on the page are still there. Dropping it left the
    # castle looking empty to the reinforcement check (g1163 2026-11-13
    # 20:2x: オシロガ's four-name page vanished after one move, the front
    # saw no reinforcements and marched its last resident out).
    partial = _world(mem).setdefault('garrison_partial', {})
    if source and general and isinstance(partial.get(source), list):
        partial[source] = [g for g in partial[source] if g != general]
    if target and general and isinstance(partial.get(target), list) and general not in partial[target]:
        partial[target] = [*partial[target], general]


LAST_CASTLE_HOLD_TICKS = 300   # observations before the last castle's list is read again


def _staffed_elsewhere(mem, source) -> bool:
    """Another castle of ours is known to hold a general who is not marching.

    A castle whose list was never read (or was cleared by a recruit) is not
    counted: the guard below errs towards keeping someone home.
    """
    busy, _ = _en_route(mem)
    garrison = _world(mem).get('garrison') or {}
    owned = _owned(mem) & set(chart.castles(mem.get('chapter') or 0))
    return any(c != source and any(g not in busy for g in garrison.get(c) or ()) for c in owned)


LAST_CASTLE_GUARD_OWNED = 2   # the guard only matters while so few castles remain


def _few_castles(mem) -> bool:
    """Owner (2026-09-29): with six castles the guard only cancelled the chart's
    hero sortie to スペンソニア on stream; a total loss (game over) is a risk
    only when one or two castles are left (g436 18:57: the last one fell)."""
    owned = _owned(mem) & set(chart.castles(mem.get('chapter') or 0))
    return len(owned) <= LAST_CASTLE_GUARD_OWNED


def _last_castle_held(mem, order) -> bool:
    hold = mem.get('last_castle_hold') or {}
    source = _source(order, mem)
    return (not _is_boss_order(order, mem) and order.get('purpose') != 'move' and hold.get('castle') == source
            and _few_castles(mem) and not _staffed_elsewhere(mem, source)
            and int(mem.get('tick') or 0) - int(hold.get('tick') or 0) < LAST_CASTLE_HOLD_TICKS)


# ---------------------------------------------------------------- battles
def _match_sortie_record(mem, castle, general):
    """The execution id, match state and exact sortie record for an entry.

    ``_match_sortie`` keeps the legacy two-value contract for ordinary attack
    binding. Boss-probe confirmation needs the third value: several retired
    attempts of one general can exist under the same step, and only the record
    selected here may supply the candidate that actually entered.
    """
    sorties = _world(mem).get('sorties') or {}
    retired = _world(mem).get('retired_sorties')
    retired = retired if isinstance(retired, dict) else {}
    now = int(mem.get('tick') or 0)
    candidates = [step for step, sortie in sorties.items()
                  if sortie.get('status') in ('en_route', 'launched_unconfirmed')
                  and sortie.get('target') in (None, castle)
                  and sortie.get('general') == general
                  # A record with no tick predates the bound: it stays a
                  # candidate so two of them are still ambiguous, never guessed.
                  and (sortie.get('tick') is None
                       or 0 <= now - int(sortie['tick']) < SORTIE_BUSY_TICKS)]
    if len(candidates) == 1:
        step = candidates[0]
        return step, 'matched', sorties.get(step)
    if candidates:
        return None, 'ambiguous', None
    launched = (_world(mem).get('launched') or {}).get(castle) or {}
    found = _long_march_record(
        sorties, castle, general, now, retired,
        moving_boss=(mem.get('chapter') == chart.MOVING_BOSS_CHAPTER),
    )
    if found is not None:
        step, sortie = found
        return step, 'matched', sortie
    if launched.get('general') == general and launched.get('step') not in sorties:
        return launched.get('step'), 'legacy', None
    return None, 'none', None


def _match_sortie(mem, castle, general):
    """The execution id of the sortie a measured entry message belongs to.

    Returns ``(step, status)``: exactly one en-route sortie of this general to
    this castle is ``matched``; several are ``ambiguous`` (never guessed);
    none falls back to the legacy per-castle record.

    Only recent sorties count, with the same bound as ``_en_route``. An
    arrival that was never read leaves its ``en_route`` record behind (g749
    2026-10-14: sixty of them, including two ヴィーナス waves to けっかい and a
    キッシュ/ゴーメン pair from an older interim order). Without the bound the
    second record made every later entry message ``ambiguous``, so the arrival
    was never bound, the castle list never recorded the army that had actually
    arrived, and no further sortie could start.
    """
    step, status, _ = _match_sortie_record(mem, castle, general)
    return step, status


def _arrival_limit(mem, sortie):
    """Match the OS-layer busy-general deadline to the strategy's retry bound."""
    return march_arrival_limit(mem, sortie)


def _long_march_record(sorties, castle, general, now, retired=None, *, moving_boss=False):
    """A march longer than SORTIE_BUSY_TICKS: the general's newest sortie.

    g1075 2026-10-29 12:45: ポセイドン took 677 observations from グリン to リグア.
    The entry fell outside the bound, so the battle had no step: it ran as
    side 'enemy' without the carried egg-drop cards, ヴィーナス summoned and
    ポセイドン retreated at 43/85 HP. A general is one unit, so only his newest
    sortie can still be marching; older unread records never compete here.
    A sortie whose target was left unconfirmed counts by its planned target.
    A retired boss attempt stays here for the longer site window, so the
    general who enters after the step was sent again still matches its site.
    """
    mine = [(key, other) for key, other in sorties.items()
            if isinstance(other, dict) and other.get('general') == general]
    for key, rows in (retired or {}).items():
        mine.extend((key, other) for other in rows or ()
                    if isinstance(other, dict) and other.get('general') == general)
    if not mine or any(type(other.get('tick')) is not int for _, other in mine):
        return None
    newest = max(other['tick'] for _, other in mine)
    latest = [(key, other) for key, other in mine if other['tick'] == newest]
    if len(latest) != 1:
        return None
    step, sortie = latest[0]
    target = sortie.get('target')
    boss = chart.is_boss_castle(castle)
    site = castle in chart.boss_sites(4)
    statuses = ('en_route', 'launched_unconfirmed', 'overdue') if boss else ('en_route', 'launched_unconfirmed')
    limit = (SITE_LATE_ENTRY_TICKS if site else
             MOVING_BOSS_LATE_ENTRY_TICKS if (boss and moving_boss) else
             LONG_MARCH_TICKS)
    if (sortie.get('status') not in statuses
            or not (target == castle or (target is None and sortie.get('planned_target') == castle))
            or not 0 <= now - newest < limit):
        return None
    return step, sortie


def _long_march(sorties, castle, general, now, retired=None, *, moving_boss=False):
    """The step of ``_long_march_record`` for legacy callers/tests."""
    found = _long_march_record(sorties, castle, general, now, retired,
                               moving_boss=moving_boss)
    return found[0] if found is not None else None


def _promote_retired_sortie(mem, step, castle, general, preferred=None):
    """Make a retired attempt the step's current record before binding it.

    The newest launch may still be marching while an older shot at the same
    site enters. Promoting the retired record keeps the arriving general, his
    source and his site together; the replaced attempt stays retired so its
    own late entry can still bind.
    """
    retired = _world(mem).get('retired_sorties')
    rows = retired.get(step) if isinstance(retired, dict) else None
    if not isinstance(rows, list):
        return None
    # Rows are appended oldest-first. The matcher has already chosen the
    # newest matching march; scan backwards even without its object so a
    # direct caller cannot silently revive the oldest same-general attempt.
    for index in range(len(rows) - 1, -1, -1):
        old = rows[index]
        if preferred is not None and old is not preferred:
            continue
        if not isinstance(old, dict) or old.get('general') != general:
            continue
        target = old.get('target') or old.get('planned_target')
        if target not in (None, castle):
            continue
        current = (_world(mem).setdefault('sorties', {})).pop(step, None)
        rows.pop(index)
        if isinstance(current, dict):
            rows.append(current)
            del rows[:-RETIRED_SORTIES_PER_STEP]
        _world(mem).setdefault('sorties', {})[step] = old
        return old
    return None


def _bind_sortie(mem, step, castle, general=None, preferred=None):
    sortie = _sorties(mem).get(step)
    if general and (sortie is None or sortie.get('general') != general):
        sortie = _promote_retired_sortie(mem, step, castle, general, preferred) or sortie
    if sortie:
        # A measured entry into the destination castle is stronger launch
        # evidence than the marker/roster probe. Settle that probe here too:
        # otherwise the launch latch survives into the battle, housekeeping
        # keeps yielding text/unknown transition frames to it, and the month
        # audit reads the month as order_start_without_launch even though the
        # attacker is already fighting (#6786).
        probe = (_flow(mem).get('launch_probe') or {}).get(step)
        first_launch_confirmation = sortie.get('launch_confirmed') is not True
        if first_launch_confirmation:
            order = _order_for_step(mem, step) or {}
            purpose = sortie.get('purpose') or (order.get('purpose') if isinstance(order, dict) else None)
            if purpose and sortie.get('purpose') is None:
                sortie['purpose'] = purpose
            sortie['launch_confirmed'] = True
            sortie.pop('launch_kept', None)
            _garrison_move(mem, sortie['general'], source=sortie.get('source'))
            if purpose != 'move':
                month_sorties = mem.setdefault('month_sorties', {})
                scope = [mem.get('chapter'), mem.get('month')]
                if month_sorties.get('scope') != scope:
                    month_sorties['scope'] = scope
                    month_sorties['launches'] = 0
                month_sorties['launches'] = int(month_sorties.get('launches') or 0) + 1
        (_flow(mem).get('launch_probe') or {}).pop(step, None)
        (_flow(mem).get('launch_miss') or {}).pop(step, None)
        for key, row in list((mem.get('equivalent_launch_miss') or {}).items()):
            if isinstance(row, dict) and row.get('step') == step:
                (mem.get('equivalent_launch_miss') or {}).pop(key, None)
        clear_sortie_launch_priority(mem, step)
        orders = _plan_region(mem).setdefault('orders', {})
        if orders.get(step) == 'launched_unconfirmed':
            orders[step] = 'launched'
            _sortie_resume_outcome(mem, step, 'established',
                reason='目的城への入城表示で出撃成立が確認できたため、割り込み再開の帰結を成立として記録')
        if first_launch_confirmation:
            _record(mem, 'sortie_launch_confirmed', chart_step=step, general=sortie.get('general'),
                    observed_metric={'evidence': 'attack_entry_arrival', 'castle': castle,
                                     'general': sortie.get('general'), 'source': sortie.get('source'),
                                     'target': sortie.get('target') or castle,
                                     'purpose': sortie.get('purpose'),
                                     'planned_target': sortie.get('planned_target'),
                                     'probe_blind': bool((probe or {}).get('blind')),
                                     'probe_kept': bool((probe or {}).get('kept')),
                                     'probe_reads': (probe or {}).get('reads')},
                    reason='将軍が目的城への入城表示まで実測されたため、出撃未確定のままにせず発射成立を確認')
        if sortie.get('target') is None:
            _record(mem, 'sortie_arrival_confirmed', chart_step=step, general=sortie['general'],
                    castle=castle, reason='将軍名の一致する入城表示で未確定だった出撃と行先を確定')
            if not first_launch_confirmation:
                _garrison_move(mem, sortie['general'], source=sortie.get('source'))
            orders[step] = 'launched'
            if _plan_region(mem).get('active') == step:
                _plan_region(mem)['active'] = None
            if (_flow(mem).get('sortie_attempt') or {}).get('step') == step:
                _flow(mem).pop('sortie_attempt', None)
        transition_sortie_status(sortie, SortieStatus.ARRIVED,
                              reason='arrival_confirmed', strict=True)
        sortie['target'] = castle
        if chart.is_boss_castle(castle):
            # A measured boss entry re-arms the relaunch budget: the cap
            # counts cycles that never produced an entry, not attempts that
            # actually reached the castle and fought. A stale measurement
            # wait from the abandoned march is obsolete once the fight is on.
            (mem.get('boss_relaunch') or {}).pop(step, None)
            (mem.get('boss_stale_wait') or {}).pop(step, None)


def _transit_sorties(mem, castle, names):
    """In-flight sorties whose general is listed inside ``castle`` right now.

    The game stops a marching general inside any of our own castles on the
    route and announces nothing (owner 2026-10-14: only an enemy entry or an
    enemy attack prints a message), so the general list of that castle is the
    only measurement. A general still recorded as marching to another castle
    while his name is on this list has arrived here instead.
    """
    listed = set(names or ())
    out = []
    # No sortie-age bound (owner 2026-11-02): a roster is only read when this
    # castle is visited, so a sortie older than SORTIE_BUSY_TICKS whose
    # general stopped inside was never continued — g1097 held 26 stale
    # en_route marches (up to 40k ticks) whose generals sat garrisoned at
    # テラビル/バスカビル/オトラント while their targets still needed them.
    for step, sortie in _sorties(mem).items():
        source = sortie.get('source')
        if (sortie.get('status') not in ('en_route', 'launched_unconfirmed')
                or sortie.get('general') not in listed
                # A house dispatch is resolved by its own return flow. A move,
                # by contrast, still has a specific staffing destination: if the
                # march stopped in another own castle, continue it from there.
                or sortie.get('purpose') == 'house'
                or sortie.get('target') in (None, castle)
                # The castle he left is not a transit: a sortie still listed at
                # its own source never departed, and the source verification
                # owns that case. An unrecorded source is not route evidence.
                or not source or source == castle
                or sortie.get('tick') is None):
            continue
        out.append(step)
    return out


def _continue_transit_sorties(mem, castle, names):
    """Re-issue each order from the castle its general actually stopped in.

    Owner (2026-10-14): with the army scattered over several castles there was
    no route that carried an order through an intervening own castle; the
    sortie simply ended there. The same order keeps its general, cards and
    target, and runs again from this castle (``source_override``), so the
    march continues toward the original destination instead of idling.
    """
    changed = []
    listed = sorted(set(names or ()))
    for step in _transit_sorties(mem, castle, names):
        sortie = _sorties(mem).get(step)
        planned = sortie.get('target')
        _garrison_move(mem, sortie['general'], source=sortie.get('source'), target=castle)
        transition_sortie_status(sortie, SortieStatus.ARRIVED,
                              reason='transit_arrival', strict=True)
        sortie.update(target=castle, transit_to=planned)
        _plan_region(mem).setdefault('source_override', {})[step] = castle
        _plan_region(mem).setdefault('orders', {})[step] = 'pending'
        if _plan_region(mem).get('active') == step:
            _plan_region(mem)['active'] = None
        if (_flow(mem).get('sortie_attempt') or {}).get('step') == step:
            _flow(mem).pop('sortie_attempt', None)
        clear_sortie_launch_priority(mem, step)
        _record(mem, 'sortie_transit_continue', chart_step=step, general=sortie['general'],
                castle=castle, expected_metric={'target': planned},
                observed_metric=listed[:8],
                reason='経由した自城の一覧で将軍を確認したため、その城から目的地へ出撃し直す')
        changed.append(step)
    return changed


def _sortie_step_for(mem, general, castle):
    """The newest sortie of this general already bound to this castle.

    An ambiguous boss entry (g460 17:32: the base 1-B1 and the adjusted
    A:bd2304e3:K1 were both still marching on けっかい) must not bind an order
    id that was never read. The battle still has to fight with the kit of the
    sortie that is actually out there: with an unknown step every charted
    tactic is filtered out and the hero swings bare-handed (g460 17:32:
    planned_cards=[] -> ally HP 88..0 -> 17:35 game over)."""
    if not general or not castle:
        return None
    march = [(sortie.get('tick') or 0, step)
             for step, sortie in _sorties(mem).items()
             if sortie.get('general') == general
             and sortie.get('target') == castle
             and sortie.get('status') in ('en_route', 'arrived')]
    return max(march)[1] if march else None
