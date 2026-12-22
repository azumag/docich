"""戦略層: off-chart replanning (interim orders and adjusted charts).

Builds interim candidates when the chart has no ready order, starts the first
of them without waiting for a model, adopts a validated adjusted chart when
one answers, and records every deviation.
"""
from __future__ import annotations
from ..state import egg_memory
from ..state.regions import world as _world, sorties as _sorties, plan as _plan_region

from collections import Counter
import hashlib
import time

from ... import (hanjuku_chart as chart, hanjuku_chart_adjust as chart_adjust,
                 hanjuku_reference as reference)
from ..decision_log import _record, _tally
from ..os_layer.world import NAME, SORTIE_BUSY_TICKS, _en_route, _owned
from . import final_boss
from . import routes
from . import unreadable_card_block
from .orders import (RETIRED_ORDER_STATES, BOSS_SOLE_CONSOLIDATION_LIMIT,
                               HERO_ATTACK_ALLOWED_CHAPTERS,
                               ORDER_DISPATCH_STARVE_TICKS,
                               _arrival_castle, _boss_companion_source, _boss_consolidation_book,
                               _boss_egg_depleted, boss_only_phase, boss_sole_consolidation_used,
                               note_boss_sole_starved, order_start_blocker,
                               _order_hero_alternatives, _strength,
                               _boss_companion_unfit, _sortie_key, _sortie_ordered,
                               _spawned_boss_open,
                               drop_retired_step_context,
                               _distance, _enemy_distance, _hero_egg_broken, _hero_station, _holds_egg,
                               _hero_source_alternative, _orders, _plan_pending, _ready, _reserved_targets,
                               _reserved_target_counts, _sortie_reserved_target,
                               RETAKE_WAVE_CONCURRENT_LIMIT,
                               _site_king_down, _source, site_companion_reserve,
                               _defense_move_pick, _defense_priority_castles, _defense_score,
                               GARRISON_FRONT_TARGET, _garrison_plan, _post_conquest_wait,
                               _source_list_open, _source_location_recheck, _source_location_recheck_due,
                               _unplaced_castle_generals, _staffed_sortie_sources, roster_probe_blocked)


def _note_chart_plan_adoption(mem):
    """Remember both the observation tick and wall time of this plan.

    Observation ticks are no longer a stable wall-clock unit: active battle
    and menu frames are sampled much faster than idle map frames.  The siege
    re-arm deadline therefore uses the wall-clock marker, while the tick
    remains for legacy state and tick-based ordering logic.
    """
    mem['chart_plan_tick'] = int(mem.get('tick') or 0)
    _plan_region(mem)['chart_plan_adopted_at'] = time.time()


def _march_blocked(chapter, source, target, owned):
    # Chapter 3 marches follow the road table (``routes``), not the straight
    # line — an own castle off the road is no blocker even when it sits on
    # the segment.
    return not routes.is_road(chapter) and chart.march_blocked(chapter, source, target, owned)


def _march_blocker(chapter, source, target, owned):
    return chart.march_blocker(chapter, source, target, owned) if not routes.is_road(chapter) else None


def _too_hurt_to_attack(mem, general):
    """A measured general this close to 0 HP loses before any card lands.

    g1190 2026-11-17 20:4x (chapter 11): three of nine battles opened at ally
    HP 4/13/5 against 87/45/87 — the general was effectively dead on arrival
    and the sortie cost a month. Unread HP is not evidence either way.

    An unread maximum HP cannot justify a low absolute HP: the 1-HP floor
    let 7 HP attackers through (docich#4668).
    """
    hp = _current_hp(mem, general)
    if type(hp) is not int:
        return False
    row = ((mem.get('general_statuses') or {}).get('statuses') or {}).get(general)
    maximum = row.get('max_hp') if isinstance(row, dict) else None
    if type(maximum) is not int or maximum <= 0:
        # docich#4668: an unmeasured max HP left the floor at 1 HP, so
        # 7-HP generals were sent and died on arrival (ch1 3-11:
        # クランベリー 7 vs 37, コリアンダー 0 vs 24). Use an absolute
        # floor until a full status panel names the general's maximum.
        return hp < ATTACK_MIN_HP_ABS
    return hp < max(1, int(maximum * ATTACK_MIN_HP_RATIO))


# Chapter 10 terrain/gather constants live in routes so every commit gate
# (interim planning, chart-adjusted explicit orders and transfers) uses the
# same measured direct-march truth.  Keep the established replan aliases for
# the gather code and regression tests.
CH10_APPROACH = {**routes.CHAPTER10_APPROACH,
                 'ボス': routes.CHAPTER10_BOSS_SOURCES}
CH10_GATHER_LEGS = routes.CHAPTER10_GATHER_LEGS


def _drop_depleted_sources(mem, owned):
    """Skip castles that already failed to keep a defender this month.

    Owner 2026-11-27: a chart attack from a one-general castle is cancelled by
    the defender rule every time, and the month ends with zero launches. Drop
    such a source while another castle can still send one; if every castle is
    depleted the set is left as-is (never starve the planner completely).
    """
    raw = mem.get('sortie_source_depleted')
    if not isinstance(raw, dict):
        return set(owned)
    blocked = {castle for castle, month in raw.items() if month == mem.get('month')}
    remaining = {castle for castle in owned if castle not in blocked}
    return remaining or set(owned)


HERO_SEQUENCE_MOVE_RETRY_LIMIT = routes.HERO_SEQUENCE_MOVE_RETRY_LIMIT


def _hero_guard_sequence_move(mem, move):
    """第11・12話の本城→ハブ護衛シーケンスに属する移動か。"""
    chapter = mem.get('chapter') or 0
    if chapter not in routes.HERO_GUARD_CHAPTERS or not isinstance(move, dict):
        return False
    if move.get('hero_escort_move') is not True and move.get('hero_hub_move') is not True:
        return False
    return (move.get('purpose') in (None, 'move')
            and move.get('source') == chart.home_castle(chapter)
            and move.get('target') == chart.hero_hub(chapter))


def _move_leg_failure_count(row):
    if isinstance(row, dict) and type(row.get('count')) is int:
        return max(1, row['count'])
    return 1


def _filter_failed_move_legs(mem, moves):
    """Drop move legs that already failed this month (owner 2026-11-27).

    The same 移動 (アルマムーン>スペンソニア) used to be re-planned under a fresh
    step name after every cancel, so a month could spend its whole budget on one
    impossible transfer. A failed leg is remembered per month. 第11・12話の
    本城→ハブ護衛シーケンスだけは、状況が変わった後の立て直しを許すため
    無条件には落とさず、月内の再試行上限まで残す。
    """
    raw = mem.get('move_leg_failed')
    if not isinstance(raw, dict):
        return list(moves)
    failed = {leg for leg, row in raw.items() if _move_leg_still_failed(mem, leg, row)}
    if not failed:
        return list(moves)
    out = []
    for move in moves:
        leg = f"{move.get('source')}>{move.get('target')}"
        if leg not in failed:
            out.append(move)
            continue
        row = raw.get(leg)
        if (_hero_guard_sequence_move(mem, move)
                and _move_leg_failure_count(row) < HERO_SEQUENCE_MOVE_RETRY_LIMIT):
            out.append(move)
    return out


def _move_leg_still_failed(mem, leg, row):
    """Whether this month's failure of ``leg`` still stands.

    Older records hold only the month. On the chapter-9 corridor, evidence
    recorded after the failure that somebody is at the donor again reopens the leg.
    """
    if not isinstance(row, dict):
        return row == mem.get('month')
    if row.get('month') != mem.get('month'):
        return False
    since = row.get('tick')
    if type(since) is not int or not chart.corridor_march(mem.get('chapter')):
        return True
    donor = str(leg).split('>')[0]
    world = _world(mem)

    def later(tick):
        return type(tick) is int and tick > since

    for names, ticks in (('garrison', 'garrison_tick'),
                         ('garrison_partial', 'garrison_partial_tick')):
        if later((world.get(ticks) or {}).get(donor)) and (world.get(names) or {}).get(donor):
            return False
    if later(routes.roster_read_due(mem).get(donor)):
        return False
    return not any(later(sortie.get('tick'))
                   for _, sortie in routes._moves_into(mem, donor))


def _status_resident_unlisted(mem, castle):
    """A status row newer than ``castle``'s last full list puts someone there."""
    read = (_world(mem).get('garrison_tick') or {}).get(castle)
    rows = (mem.get('general_statuses') or {}).get('statuses')
    return any(isinstance(row, dict) and row.get('location') == 'castle'
               and row.get('location_observed') is True and row.get('castle') == castle
               and type(row.get('tick')) is int
               and (type(read) is not int or row['tick'] > read)
               for row in (rows.values() if isinstance(rows, dict) else ()))


def _hero_sequence_count_credit(mem, castle, reserved):
    """Reserved sequence members still standing at ``castle``.

    第11・12話の本城では、護衛2・主人公1・待機1の核を通常注文から外しつつ、
    その核が在城している間は城の人数判定へ数える。これにより核を超える
    余剰は従来どおり攻撃・中継へ出せる一方、核そのものは使われない。
    """
    if not reserved or (mem.get('chapter') or 0) not in routes.HERO_GUARD_CHAPTERS:
        return 0
    if castle != chart.home_castle(mem.get('chapter') or 0):
        return 0
    residents = _sender_residents(mem, _world(mem).get('garrison') or {}, castle) or ()
    return len(set(reserved) & {g for g in residents if isinstance(g, str)})


def _interim_source(mem, target, chart_order, owned, busy, allow_sole=False,
                    sequence_reserved=()):
    """(source, general) for an interim sortie to ``target``, or None.

    A castle whose general list we last read is used as measured: an empty one
    is never a source (g401: the chart general had already left キカンドン and
    the bot pressed A there for 14 minutes). Without a reading, fall back to
    the chart's source, then the home castle, as before.

    ``allow_sole`` is the monthly fallback of the defence wait: a castle with a
    single general may send it, except a castle already lost or blocked after
    an earlier break (g401: an emptied castle fell).
    """
    chapter = mem.get('chapter') or 0
    home = chart.home_castle(chapter)
    garrison = _world(mem).get('garrison') or {}
    approach = CH10_APPROACH.get(target) if chapter == 10 else None
    if approach:
        # Only the measured approaches are reachable; any other source walks
        # into the cliffs (owner 2026-11-25: アルマムーン→ジュアム で障害物).
        owned = {c for c in owned if c in approach}
    if chapter in routes.BOSS_BLOCKED_SOURCES and chart.is_boss_castle(target):
        # The boss-source gate is shared with routes/orders/replan: chapters
        # with measured impassable boss legs never fall back to those castles.
        owned = {c for c in owned if routes.allowed(mem, c, target)}
    gate = chart.gateway(chapter)
    if gate and target in gate['back']:
        # The map's halves are joined only through the hub (owner 2026-11-17,
        # chapter 11): a back-half sortie from a front castle marches out and
        # back. Only the hub or an already-owned back castle may send it.
        owned = {c for c in owned if c == gate['hub'] or c in gate['back']}
    busy = busy | set(_world(mem).get('general_location_unknown') or ())
    unavailable_for_attack = {NAME} if _hero_egg_broken(mem) else set()
    sole = len(owned) == 1          # owner: a single castle may leave the hero alone
    # Owner 2026-11-15: with the whole road taken, only a march from the last
    # corridor castle reaches the moving boss; any other source marches into
    # the cliffs and camps (g1190 15-x: カラ→ボス re-issued every ~85 steps
    # without ever entering). The gather moves walk the army to イデ！ first.
    road = chart.corridor(chapter) or ()
    boss_gather = bool(chart.is_boss_castle(target) and road
                       and chart.corridor_next(chapter, owned) is None)
    if boss_gather:
        owned = {c for c in owned if c == road[-1]}
    # owner 2026-11-27: その月に守備を残せず出撃を取り消した城は、別の城が
    # 使えるなら出撃元から外す（同じ城で毎回キャンセルすると出撃0で月が終わる）。
    owned = _drop_depleted_sources(mem, owned)
    free = {c: [g for g in _sender_residents(mem, garrison, c) or () if g not in busy]
            for c in owned}
    if routes.legs_constrained(chapter):
        # owner 2026-11-30: 第8話も「直行できない組」を出撃元から外す。
        # owner 2026-12-11: 第12話も同じ。塞ぐ組は本城からの4組に加え、城どうしの
        # 障害物・一直線の組（routes.CHAPTER12_BLOCKED_LEGS）。
        owned = {c for c in owned if routes.allowed(mem, c, target)}
    # Emptying a castle is how the undefended ジョンリギ fell (g401), so a
    # castle that keeps somebody behind is required. Owner 2026-11-02: an
    # own castle lying on the march stops the army inside (アルマムーン →
    # クロチェット enters オトラント; every measured アルマムーン-launch
    # stalled while the only arrival was オトラント-launched 5-Z2), so a
    # source whose path crosses another own castle ranks behind a clear one.
    need = chart.sender_min(chapter)    # never empty a castle (owner 2026-11-06); 1 on chapter 9
    # The game refuses a sortie from a castle that keeps only one general. A
    # boss wave planned from the one-general last castle therefore never
    # launches and only starves the gather moves (g1190 16-x: イデ！ stayed at
    # one general while the boss attack order was re-issued every month).
    if boss_gather:
        need = 2
    excluded = set()
    # Owner 2026-11-03 (g1097): generals moved into a castle recorded empty
    # stood there unseen while アルマムーン kept sending the sorties. The
    # castle's own list, opened once by a probe, is the arrival receipt; the
    # read then lets them sortie from it like any staffed castle.
    arrivals = sorted((c for c in owned if routes.arrival_probe_due(mem, c, cooldown=True)),
                      key=lambda c: (_distance(chapter, c, target), c))
    if arrivals:
        return arrivals[0], MOVE_ANY_GENERAL
    def _hub_ready(c):
        # The shared hub must keep two defenders while it sends: g1190
        # 2026-11-17 lost タタール four times right after a sortie from it, and
        # each loss cut the far half off until the next retake. A back-half
        # target is exempt: the hub is the only castle that can send it.
        if not gate or c != gate['hub'] or target in gate['back']:
            return True
        return len(set(free[c])) >= GATEWAY_HUB_GUARD

    def _sendable_count(c):
        return (len(set(free[c]))
                + _hero_sequence_count_credit(mem, c, sequence_reserved))

    staffed = sorted((c for c in owned if _sendable_count(c) > routes.source_keep(mem, c)
                      and (not boss_gather or len(set(free[c])) >= 2)
                      and _hub_ready(c)
                      and _spares(free[c], unavailable_for_attack, sole) and c not in excluded),
                     key=lambda c: (_march_blocked(chapter, c, target, owned),
                                    _distance(chapter, c, target)))
    if staffed:
        best = staffed[0]
        if _march_blocked(chapter, best, target, owned):
            # A march from the only staffed source just stops inside the
            # blocking own castle — sortie from it instead (owner 2026-11-02:
            # オトラントから出ないとかいけつにならない). Its spare leaves even
            # when the list is thin: the march would only deliver the general
            # there anyway. An unread list is opened as a probe.
            blocker = _march_blocker(chapter, best, target, owned)
            if blocker:
                # A blocking own castle is a real departure source, not merely
                # a waypoint. With one measured defender it cannot sortie,
                # even when the distant castle has many available generals.
                blocker_free = [g for g in free.get(blocker) or ()
                                if g not in unavailable_for_attack]
                blocker_count = (len(set(blocker_free))
                                 + _hero_sequence_count_credit(mem, blocker, sequence_reserved))
                if (blocker_count >= need
                        and blocker_count > routes.source_keep(mem, blocker)):
                    spares = _strongest_first(mem, _spares(blocker_free, unavailable_for_attack, sole))
                    if spares:
                        return blocker, spares[0]
                if garrison.get(blocker) is None:
                    return blocker, MOVE_ANY_GENERAL
                return None  # reinforce the blocker before trying this target
        spares = _strongest_first(mem, _spares(free[best], unavailable_for_attack, sole))
        if not spares:
            return None
        if _too_hurt_to_attack(mem, spares[0]):
            from ..decision_log import _record
            _record(mem, 'interim_attack_deferred_low_hp', chart_step=None, general=spares[0],
                    observed_metric={'source': best, 'target': target,
                                     'hp': _current_hp(mem, spares[0])},
                    reason='計測HPが最大の2割未満の将軍しか残っていないため、この目標への出撃を今月は見送る')
            return None
        return best, spares[0]
    probes = sorted(c for c in owned if routes.probe_due(mem, c))
    if probes:
        return probes[0], MOVE_ANY_GENERAL
    recheck = sorted((c for c in owned if _source_location_recheck_due(mem, c)),
                     key=lambda c: (_distance(chapter, c, target), c))
    if recheck:
        return recheck[0], MOVE_ANY_GENERAL
    unplaced = [g for g in _unplaced_castle_generals(mem)
                if g not in busy and g not in unavailable_for_attack]
    arrival = _arrival_castle(mem, owned)
    if (unplaced and not boss_gather and arrival in owned
            and _source_location_recheck(mem, arrival) is None
            and not chart_adjust.hero_guard_short([*(garrison.get(arrival) or ()), *unplaced],
                                                  unplaced[0], busy, sole_castle=sole)):
        # A boss wave needs two measured generals at the last castle; an
        # unplaced joiner is not one (g1190 16-x: ブレッツェル re-issued from
        # the one-general イデ！ every ~85 steps and never launched).
        # A joiner has no verified source-list membership yet. Open the
        # list as a probe, rather than naming a possibly absent actor.
        return arrival, MOVE_ANY_GENERAL
    general = chart_order['general'] if chart_order else NAME
    if general == NAME:
        # Owner 2026-11-08: 主人公はアルマムーンから動かさない。A chart order that
        # names the hero still runs, because deploy answers it with a live
        # companion, but an interim copy of it must not stand as a hero sortie
        # plan. Send a spare measured at the chart source, else let the live
        # list choose the actor.
        source = (chart_order or {}).get('source')
        spare_pool = [g for g in (garrison.get(source) or ()) if g not in busy]
        if source in owned and len(set(spare_pool)) >= need:
            spares = _spares(spare_pool, unavailable_for_attack, sole)
            if spares:
                return source, spares[0]
        general = MOVE_ANY_GENERAL
    if general in unavailable_for_attack:
        return None
    if general in busy:
        # A marching or unlocated general is waited for. One missing from this
        # month's complete roster has left the army: g1075 02:34-02:43, 4-C1's
        # ココット kept the retake of アルカ off the unread hero castle and a
        # sole defender left マラコビア instead. The read list picks a spare.
        roster = mem.get('recruit_roster') or {}
        if not (roster.get('complete') is True and roster.get('chapter') == chapter
                and roster.get('month') == mem.get('month')
                and general not in (roster.get('names') or ())):
            return None
        general = MOVE_ANY_GENERAL
    for source in ((chart_order or {}).get('source'), home):
        if source in owned and garrison.get(source) is None:
            # The chart name is not evidence that its actor occupies this
            # unread castle. Identify the actor only from the opened list.
            return source, MOVE_ANY_GENERAL
    # Refuting home does not refute every other owned castle. g684 4-2:
    # four known lists each held one defender, while ジョンリギ's list was
    # never opened and several current castle-status generals were unplaced.
    # Inspect the nearest unread source through the existing verified
    # castle/list route; only its real list may permit a spare to leave.
    refuted = mem.get('unplaced_refuted_castles') or {}
    unplaced_names = _unplaced_castle_generals(mem)
    def probe_due(c):
        if _source_location_recheck(mem, c) is not None:
            return _source_location_recheck_due(mem, c)
        if garrison.get(c) is None:
            return True
        if garrison.get(c) == []:
            return False
        old = refuted.get(c) or (mem.get('unplaced_refuted') or {})
        disproved = (old.get('castle') == c and old.get('month') == mem.get('month')
                      and old.get('names') == unplaced_names)
        # A defender/arrival updates garrison with one known name, which
        # does not prove that the castle's complete list contains only one.
        return bool(unplaced_names) and not disproved and len(set(free[c])) < 2
    unread = sorted((c for c in owned if probe_due(c)),
                    key=lambda c: (_distance(chapter, c, target), c))
    if unread:
        return unread[0], MOVE_ANY_GENERAL
    return None


def _hub_reinforce_pending(mem):
    """A promoted hub reinforcement is already queued or marching.

    Mirrors ``_hero_hub_move_pending``: the stored plan (or the live interim
    order) still carries a non-hero order flagged ``hub_first`` whose step has
    not reached a terminal status. The hero's monthly relocation uses the same
    priority flag without spending the reinforcement promotion. A launched or
    failed step frees the month's promotion for the next thin-hub plan.
    """
    status = _plan_region(mem).get('orders') or {}
    for order in (_plan_region(mem).get('chart_plan') or {}).get('orders') or ():
        if (isinstance(order, dict) and order.get('hub_first') is True
                and order.get('hero_hub_move') is not True
                and status.get(order.get('step')) not in ('launched', 'failed')):
            return True
    interim = (mem.get('chart_adjust') or {}).get('interim_order')
    return (isinstance(interim, dict) and interim.get('hub_first') is True
            and interim.get('hero_hub_move') is not True)


def _note_hub_reinforce(mem):
    """The month's promoted hub reinforcement is now planned (docich#4547).

    Only the issuance paths (an adopted/interim order, or a stored row that
    regained the flag) mark this; ``interim_candidates`` is also evaluated
    just to test whether any candidate exists, and that read must not spend
    the month's promotion before a real plan can carry it.
    """
    book = mem.get('hub_reinforce_eval')
    if not isinstance(book, dict):
        book = mem['hub_reinforce_eval'] = {}
    if book.get('month') != mem.get('month'):
        book.clear()
        book.update({'month': mem.get('month'), 'planned': False})
    book['planned'] = True


def _hub_reinforce_available(mem):
    """True while this month's promoted reinforcement has not been spent."""
    book = mem.get('hub_reinforce_eval')
    return (not isinstance(book, dict)
            or book.get('month') != mem.get('month')
            or not book.get('planned'))


MOVE_ANY_GENERAL = chart_adjust.PROBE_GENERAL   # move from an unread list: the spare is picked there
# Extra sorties to the first target when spares allow. A castle with several
# defenders needs more than four (g1163 2026-11-10 08:00-10:00: しまばら kept
# producing successor defenders while ながはま held eight spares).
INTERIM_WAVE_LIMIT = 6
# Owner 2026-12-14: 第12話の本城滞留（10名以上）対策。実測で在城が確認できる
# 中継宛先へは、見込み人数（実測+未確認転送+今計画の予約）が上限未満の間だけ
# 複数名まとめて押し出す。1計画の押し出し件数にも上限を置き、攻撃・波状を
# 計画サイズ16件の中で圧迫しない。未読/空の宛先には従来どおり送らない（#3037）。
CH12_RELAY_TARGET_CAP = 5
CH12_RELAY_PER_PLAN_LIMIT = 6
GATEWAY_HUB_GUARD = 3        # the shared hub keeps two defenders while it sends
STAGE_LOST_HUB_PER_PLAN = 4  # spares moved forward while the hub is the enemy's
HUB_GATHER_PER_PLAN = 2      # spare generals moved into a chapter's hub per plan
HUB_GATHER_ALL_PER_PLAN = 8  # owner 2026-11-18: gather the whole army at the hub
HUB_REINFORCE_MAX = 2        # a hub holding this few is undermanned (#4495/#4547)
ATTACK_MIN_HP_RATIO = 0.20   # measured HP/max below this is a wasted attack sortie
ATTACK_MIN_HP_ABS = 20       # docich#4668: floor when max HP is unread
# Owner 2026-11-05: the boss dies to volume, not strength. Half-ripe eggs are
# so weak that a strong general and a weak one remove about the same HP, so
# every spare goes at the boss, from as many castles as possible (each keeps
# one defender), with no per-plan wave bound. Owner 2026-11-05 (later the same
# day): BOSS_WAVE_LIMIT is unnecessary — keep sending. The loop still ends
# when no castle can send and every unread list has been opened once.
# Owner 2026-11-04: a boss step that failed its launch-marker retries must not
# end the chapter's sorties. The mechanical plan is rebuilt every observation
# under the same request id and offers the same step, and next_order skips a
# 'failed' step forever, so the boss was never attacked again (g1133). Re-arm
# it with a small per-month budget and a cooldown; the ordinary readiness,
# source and kit checks still gate every launch.
BOSS_STEP_REARM_LIMIT = 3            # failed boss steps re-armed per game month
BOSS_STEP_REARM_COOLDOWN = 100       # observations between re-arms (~2.5 min at 1.5 s)
# Owner 2026-11-04 (g1133): the mechanical boss wave waits until every other
# castle is owned, so one lost castle whose retake never launches (クロチェット:
# the march from アルマムーン is absorbed by オトラント, the only オトラント
# general must stay) held the whole army at home for an hour while the boss
# got no sortie. After this many failed retake launches for a castle the
# retake stops gating the boss; it stays in the plan as an ordinary candidate.
RETAKE_STALL_FAILS = 3
RETAKE_FAILURE_KEEP = 8              # failed step ids remembered per lost castle


def _failed_retakes(mem, record=False):
    """{lost castle: failed retake step ids} from the book and the stored plan.

    The mechanical plan is rebuilt (and its failed steps may drop out) every
    time it is exhausted, so failures are copied into ``retake_failures``
    when ``record`` is set — the rebuild calls it just before clearing the
    plan. Readers pass ``record=False`` and merge the live plan on top, so a
    caller that never rebuilds still sees the failures the plan holds.
    """
    chapter = mem.get('chapter') or 0
    lost = {c for c in mem.get('lost') or () if not chart.is_boss_castle(c)}
    book = mem.get('retake_failures')
    stored = book.get('castles') if isinstance(book, dict) and book.get('chapter') == chapter else {}
    # A castle retaken (or a chapter change) clears its failures.
    found = {c: list(steps) for c, steps in (stored or {}).items()
             if c in lost and isinstance(steps, list)}
    plan = _plan_region(mem).get('chart_plan') or {}
    status = _plan_region(mem).get('orders') or {}
    if plan.get('chapter') in (None, chapter):
        for order in plan.get('orders') or ():
            target, step = order.get('target'), order.get('step')
            if target in lost and status.get(step) == 'failed':
                steps = found.setdefault(target, [])
                if step not in steps:
                    steps.append(step)
    found = {c: steps[-RETAKE_FAILURE_KEEP:] for c, steps in found.items()}
    if record:
        mem['retake_failures'] = {'chapter': chapter, 'castles': found}
    return found


def _retakes_stalled(mem, blocking):
    """True when every castle blocking the boss wave is lost and keeps failing."""
    if not blocking:
        return False
    lost = set(mem.get('lost') or ())
    failed = _failed_retakes(mem)
    return all(c in lost and len(failed.get(c) or ()) >= RETAKE_STALL_FAILS
               for c in blocking)


def _boss_wave_in_flight(mem, boss):
    """Recent sorties already heading for the boss castle.

    Counts the sortie records that still reserve a target plus a launched
    plan order whose sortie record has not been written yet, so the bound
    cannot be passed by the gap between the launch and its receipt.
    """
    now = int(mem.get('tick') or 0)
    sorties = _world(mem).get('sorties') or {}
    steps = set()
    for step, sortie in sorties.items():
        if (not isinstance(sortie, dict)
                or (sortie.get('target') or sortie.get('planned_target')) != boss
                or sortie.get('status') not in ('en_route', 'launched_unconfirmed')
                or type(sortie.get('tick')) is not int
                or not 0 <= now - sortie['tick'] < SORTIE_BUSY_TICKS):
            continue
        steps.add(step)
    status = _plan_region(mem).get('orders') or {}
    for order in (_plan_region(mem).get('chart_plan') or {}).get('orders') or ():
        if (isinstance(order, dict) and order.get('target') == boss
                and status.get(order.get('step')) == 'launched'
                and order.get('step') not in sorties):
            steps.add(order.get('step'))
    return len(steps)


def _boss_wave_open(mem, target):
    """The boss keeps taking waves while sorties to it are still marching.

    Owner 2026-11-05: no in-flight budget. Every spare goes at the boss, and
    the plan bounds itself by the generators and castles it can still send.
    """
    return chart.is_boss_castle(target)


# Owner 2026-11-11 (chapter 9): 早く倒さないと敵城のレベルがどんどん上がる
# ステージなので、ひとりずつ出撃していたら間に合わない. The one-expedition rule
# kept exactly one general marching at the road's next castle: every launch was
# followed by ``chart_interim_hold`` until that battle ended (g1163 09:40-10:14,
# seven launches, seven holds). The road's next castle now keeps taking waves
# until this many sorties to it are in flight. v660 capped the wave at 3;
# v671 (owner 2026-11-11 17:55, 「攻撃中の先発隊は最大6人」) supersedes it, so
# the wave shares the planner's ``SQUAD`` budget (#3944: separate caps 6 vs 3
# minted retakes the gate then held every observation).
def _corridor_wave_open(mem, target) -> bool:
    """A single-road chapter keeps several sorties marching at its next castle."""
    from . import corridor
    chapter = mem.get('chapter') or 0
    if not chart.corridor(chapter):
        return False
    owned = _owned(mem) & set(chart.castles(chapter))
    if target != chart.corridor_next(chapter, owned):
        return False
    return corridor._attackers_marching(mem, target) < corridor.SQUAD


def _partial_residents(mem, castle):
    """Names a full page proved stand in ``castle``, as a lower bound.

    A full page of the general list is never the roster, so deploy's
    ``_observe_garrison`` keeps its names in ``garrison_partial`` and leaves
    ``garrison`` untouched (docich#3996). The names on the page are still
    confirmed residents: candidate selection may name them instead of
    treating the castle as unread. A name a complete read has since placed
    in another castle is stale evidence and is dropped; nobody else's
    absence is inferred, and no completeness stamp is implied (docich#3997).
    """
    world = _world(mem)
    partial = (world.get('garrison_partial') or {}).get(castle)
    if not isinstance(partial, list) or not partial:
        return None
    elsewhere = {name for other, members in (world.get('garrison') or {}).items()
                 if other != castle and isinstance(members, list)
                 for name in members}
    names = [g for g in partial if g not in elsewhere]
    return names or None


def _known_residents(mem, garrison, castle):
    """Residents candidate selection may name for ``castle``.

    The measured roster when a complete read is recorded; otherwise the
    full page's lower bound (``_partial_residents``); None only when the
    castle's list was never read at all.
    """
    names = garrison.get(castle)
    if names is not None:
        return names
    return _partial_residents(mem, castle)


def _sender_residents(mem, garrison, castle):
    """送出判定用の名簿解決。第11・12話は実行ゲート(orders._ready)と同じ解決を使う。

    第11・12話は ``routes.sender_roster``（完全読みに、それより新しい1ページ読みを
    足した名簿）で、計画層とゲートが同じ人数で判定する（2026-12-14 レビュー
    必須2）。1ページ読みは下限なので、完全読みを置き換えて人数を減らさない
    （2026-12-15 本番 g1639: 本城18名を3名と判定して本城発の注文が止まった）。
    他章は従来どおり。
    """
    if (mem.get('chapter') or 0) in routes.HERO_GUARD_CHAPTERS:
        return routes.sender_roster(mem, castle, garrison)
    return _known_residents(mem, garrison, castle)


def _freshest_residents(mem, garrison, castle):
    """Latest measured residents at ``castle`` (newer partial beats stale full)."""
    full = garrison.get(castle) if isinstance(garrison, dict) else None
    partial = _partial_residents(mem, castle)
    if partial:
        if full is None:
            return partial
        world = _world(mem)
        ftick = (world.get('garrison_tick') or {}).get(castle)
        ptick = (world.get('garrison_partial_tick') or {}).get(castle)
        if type(ptick) is int and (type(ftick) is not int or ptick > ftick):
            return partial
    return full if full is not None else partial


# Owner 2026-11-11: 三人づつとかじゃなくて全員移動するようにしないとだし、主人公も
# 移動しないと新しく雇った将軍は後方からしか出れない. Chapter 9 sorties only
# leave the road castle beside the target and recruits join at the hero's
# castle, so every general behind the front walks one hop toward it each plan,
# the hero included. Superseded v661's four-general front.
def _corridor_forward_moves(mem, owned, garrison, busy, road_next, nearest_first=False):
    """(lead, rest) moves that walk every rear general one hop toward the front.

    The first move keeps the lead slot the staging move always had; the rest
    queue behind the front's attacks. The hero moves right after the first
    general of his castle, while others are still there to be listed with
    him; he is never an attacker (``_spares``/``_wave_pick`` keep excluding him).

    ``nearest_first`` puts the donors closest to the front first (the boss
    gather: two generals at the last castle unlock the first wave, so the
    nearest castle's troops must arrive before the far rear ones).
    """
    chapter = mem.get('chapter') or 0
    unknown = set(_world(mem).get('general_location_unknown') or ())
    lead, rest = [], []
    staged = set()
    donors = sorted(owned, key=(lambda c: (routes_len(mem, c, road_next, owned), c))
                    if nearest_first else
                    (lambda c: (-routes_len(mem, c, road_next, owned), c)))
    for donor in donors:
        route = routes.path(mem, donor, road_next, owned)
        if not route or (len(route) <= 2 and not nearest_first):
            # The front itself, or no road to it. The gather (nearest_first)
            # keeps the adjacent donor: its one hop IS the last castle
            # (g1190 22-x: イソ kept 17 generals while イデ！ stood empty
            # because the front-adjacent move was skipped).
            continue
        names = _freshest_residents(mem, garrison, donor)
        if names is None:
            # An unread rear list: open it with one probe move, as before.
            (rest if lead else lead).append({
                'general': MOVE_ANY_GENERAL, 'source': donor, 'target': route[1], 'cards': [],
                'after': None, 'purpose': 'move', 'source_probe': True,
                'note': f'暫定: {road_next}への中継として{route[1]}へ移動'})
            continue
        if not names:
            # Recorded empty, yet somebody was sent or recalled there: only a
            # read-only look at its list can notice him.
            if ((donor in routes.roster_read_due(mem)
                    or _status_resident_unlisted(mem, donor)
                    or routes.probe_due(mem, donor))
                    and not roster_probe_blocked(mem, donor)):
                (rest if lead else lead).append({
                    'general': MOVE_ANY_GENERAL, 'source': donor, 'target': route[1],
                    'cards': [], 'after': None, 'purpose': 'move',
                    'source_probe': True, 'roster_probe': True,
                    'note': f'暫定: {donor}の将軍一覧を読んで到着を確認する'})
            continue
        free = [g for g in names if g not in busy and g not in unknown and g not in staged]
        others = _strongest_first(mem, [g for g in free if g != NAME])
        if nearest_first and NAME in free and len(free) >= 2:
            order = [NAME] + others
        else:
            order = others[:1] + ([NAME] if NAME in free else []) + others[1:]
        for general in order:
            staged.add(general)
            label = '主人公' if general == NAME else general
            entry = {
                'general': general, 'source': donor, 'target': route[1], 'cards': [],
                'after': None, 'purpose': 'move',
                'note': f'暫定: {road_next}への中継として{route[1]}へ{label}を移動',
            }
            if general == NAME and (nearest_first or len(route) > 3):
                entry['corridor_hero'] = True
            (rest if lead else lead).append(entry)
    return lead, rest, staged


def _staged_army(mem, garrison):
    """Generals standing on the staging relay (every path castle but the home)."""
    spec = chart.boss_staging(mem.get('chapter') or 0)
    if spec is None or routes.staging_phase(mem) not in routes.STAGING_PHASES:
        return set()
    return {g for castle in spec['path'][1:]
            for g in (_sender_residents(mem, garrison, castle) or ())
            if isinstance(g, str)}


# 主人公が別の城へ移る際、先に移動先へ送り込む追従将軍の数:
# 奪取直後で駐留が少ない城へ主人公が単独先行しないようにする。
HERO_MOVE_ESCORT_COUNT = 2


def _hero_move_source_keep(mem, source):
    """Residents kept around the hero's relocation, independent of guard-free chapters.

    Guard-free chapters lift the ordinary defender floor for generals, but the
    owner's hero-hub safety rule still keeps one non-hero resident behind (the
    chapter-12 home keeps its stronger floor through ``routes.source_keep``).
    """
    return max(1, routes.source_keep(mem, source))


def _escort_qualified(mem, general):
    """先行将軍の資格: 使える卵を持つ、戦える状態の将軍だけ（owner 指示）。

    先に送る将軍は卵持ちで強い将軍でなければならない。卵なし・卵を使い
    切った（``_boss_companion_unfit``）・実測HP 0 の将軍は先行させない。
    強さそのものは選出時の強い順（``_strongest_first``）で担保する。
    """
    if not isinstance(general, str) or general in (None, NAME, MOVE_ANY_GENERAL):
        return False
    if not _holds_egg(mem, general):
        return False
    if _boss_companion_unfit(mem, general):
        return False
    return _current_hp(mem, general) != 0


def _escort_backup_qualified(mem, general):
    """第11・12話の護衛補充枠: 卵を持たなくても戦える健全な非主人公将軍。"""
    if not isinstance(general, str) or general in (None, NAME, MOVE_ANY_GENERAL):
        return False
    if _boss_companion_unfit(mem, general):
        return False
    return _current_hp(mem, general) != 0


def _sequence_escort_ordered(mem, generals):
    """護衛候補を卵持ち優先・強い順に並べ、不足時だけ非卵持ちを後ろへ足す。"""
    eggs = _strongest_first(mem, [g for g in generals if _escort_qualified(mem, g)])
    egg_names = set(eggs)
    backups = _strongest_first(
        mem, [g for g in generals if g not in egg_names
              and _escort_backup_qualified(mem, g)])
    return [*eggs, *backups]


def _hero_home_hub_sequence_move(mem, move):
    """第11・12話で本城からハブへ直接向かう主人公移動か。"""
    chapter = mem.get('chapter') or 0
    if chapter not in routes.HERO_GUARD_CHAPTERS or not isinstance(move, dict):
        return False
    return (move.get('source') == chart.home_castle(chapter)
            and move.get('target') == chart.hero_hub(chapter))


def _qualified_heading_count(mem, dest):
    """移動先へ行軍中で、先行資格を持つ非主人公将軍の数。

    ``routes.unconfirmed_move_count`` と同じ未確認転送を数えるが、先行
    資格のない行軍は先行2名に充てない（既に送った分は止められないため、
    資格のある分だけを満たしとして不足分を強い卵持ちで補う）。
    """
    steps = set()
    for step, sortie in routes.unread_dispatches(mem, dest):
        general = sortie.get('general') if isinstance(sortie, dict) else None
        if _escort_qualified(mem, general):
            steps.add(step)
    now = int(mem.get('tick') or 0)
    for step, sortie in _sorties(mem).items():
        if not isinstance(sortie, dict) or step in steps:
            continue
        if sortie.get('status') != 'launched_unconfirmed':
            continue
        if routes._reserved_move_target(mem, step, sortie) != dest:
            continue
        order = (_world(mem).get('launched_orders') or {}).get(step) or {}
        if (order.get('purpose') or sortie.get('purpose')) != 'move':
            continue
        tick = sortie.get('tick')
        if type(tick) is not int or not 0 <= now - tick < SORTIE_BUSY_TICKS:
            continue
        if _escort_qualified(mem, sortie.get('general')):
            steps.add(step)
    return len(steps)


def _sequence_failed_blocked(sequence_state):
    """護衛失敗のうち、当月の再試行上限へ達して再利用できない将軍。"""
    if 'failed_blocked' in sequence_state:
        return set(sequence_state.get('failed_blocked') or ())
    return set(sequence_state.get('failed') or ())


def _sequence_escort_supply(mem, generals, sequence_state):
    """(不足数, 使用可能な護衛候補) for the strict chapters-11/12 sequence.

    発進確認済み・未発進の護衛は既存枠として数え、残りを本城の候補から
    卵持ち優先で組む。候補数が不足数に届かなければシーケンスは成立しない。
    """
    names = (set(sequence_state.get('confirmed') or ())
             | set(sequence_state.get('pending') or ()))
    failed = _sequence_failed_blocked(sequence_state)
    need = max(0, HERO_MOVE_ESCORT_COUNT - len(names))
    pool = _sequence_escort_ordered(
        mem, [g for g in generals
              if g != NAME and g not in names and g not in failed])
    return need, pool


def _hero_sequence_attack_reservation(mem, owned, busy):
    """Generals reserved from ordinary attacks for a viable home→hub sequence.

    第11・12話の本城→ハブでは、護衛2名・主人公・待機1名を通常出撃へ使わない。
    発進確認済み護衛は既に本城を離れているため予約しないが、未発進護衛は
    まだ本城に居るので護衛枠として保持する。シーケンスを組めないときは
    何も予約しない（通常計画へフォールバックする）。
    """
    chapter = mem.get('chapter') or 0
    if chapter not in routes.HERO_GUARD_CHAPTERS:
        return set()
    home = chart.home_castle(chapter)
    hub = chart.hero_hub(chapter)
    if home not in owned or hub not in owned:
        return set()
    if routes.hero_confirmed_castle(mem, owned) != home:
        return set()
    garrison = _world(mem).get('garrison') or {}
    roster = _sender_residents(mem, garrison, home)
    if not isinstance(roster, (list, tuple)) or NAME not in roster:
        return set()
    unknown = set(_world(mem).get('general_location_unknown') or ())
    unavailable = set(busy or ()) | unknown
    state = routes.hero_hub_sequence(mem, owned)
    confirmed = set(state.get('confirmed') or ())
    pending = set(state.get('pending') or ())
    available = {g for g in roster if isinstance(g, str) and g not in unavailable}
    if len(available) + len(confirmed) < routes.HERO_SORTIE_MIN:
        return set()
    need = max(0, HERO_MOVE_ESCORT_COUNT - len(confirmed | pending))
    failed = _sequence_failed_blocked(state)
    pool = _sequence_escort_ordered(
        mem, [g for g in roster if g != NAME and g not in unavailable
              and g not in confirmed and g not in pending and g not in failed])
    if len(pool) < need:
        return set()
    fresh = set(pool[:need])
    remaining = [g for g in roster if isinstance(g, str) and g != NAME
                 and g not in unavailable and g not in confirmed
                 and g not in pending and g not in fresh]
    if not remaining:
        return set()
    return {NAME, *pending, *fresh, remaining[0]}


def _prepend_strict_home_hub_sequence(mem, owned, garrison, busy, hero_move, existing_moves):
    """第11・12話の本城→ハブだけ、護衛2名と主人公を不可分の並びで作る。"""
    existing = [o for o in (existing_moves or ()) if isinstance(o, dict)]
    dest = hero_move.get('target')
    source = hero_move.get('source')

    def _duplicate_hero(order):
        return (order is not hero_move and order.get('general') == NAME
                and order.get('hero_hub_move') is True
                and order.get('target') == dest)

    state = routes.hero_hub_sequence(mem, owned)
    confirmed = set(state.get('confirmed') or ())
    pending = list(dict.fromkeys(state.get('pending') or ()))
    failed = _sequence_failed_blocked(state)
    covered = confirmed | set(pending)
    rows = []
    for order in existing:
        if order is hero_move or _duplicate_hero(order):
            continue
        general = order.get('general')
        if (order.get('target') == dest and order.get('source') == source
                and isinstance(general, str) and general != NAME
                and order.get('purpose') in (None, 'move')):
            rows.append(order)
    row_by_general = {}
    for order in rows:
        row_by_general.setdefault(order.get('general'), order)

    if not isinstance(garrison, dict):
        garrison = _world(mem).get('garrison') or {}
    names = _sender_residents(mem, garrison, source) or ()
    residents = []
    for general in names:
        if isinstance(general, str) and general not in residents:
            residents.append(general)
    unknown = set(_world(mem).get('general_location_unknown') or ())
    existing_names = {o.get('general') for o in existing
                      if isinstance(o.get('general'), str)}
    committed = ({g for g in residents if g in busy or g in unknown}
                 | (set(residents) & existing_names))
    fresh_room = 0
    if NAME in residents and NAME not in committed:
        fresh_room = max(0, len(residents) - len(committed) - 2)

    sequence_rows = []
    used_ids = set()
    viable = True

    def _fresh_escort(general):
        return {'general': general, 'source': source, 'target': dest, 'cards': [],
                'after': None, 'purpose': 'move', 'hero_escort_move': True,
                **({'stage_first': True} if hero_move.get('stage_first') is True else {}),
                'note': f'暫定: 主人公を{dest}へ移す前に{_general_label(general)}を'
                        f'{source}から{dest}へ先行移動'}

    for general in pending:
        order = row_by_general.get(general)
        if order is not None and id(order) not in used_ids:
            sequence_rows.append(order)
            used_ids.add(id(order))
            continue
        if (general not in residents or general in busy or general in unknown
                or (general in existing_names and general not in row_by_general)
                or fresh_room <= 0):
            viable = False
            break
        order = _fresh_escort(general)
        sequence_rows.append(order)
        existing_names.add(general)
        fresh_room -= 1

    need = max(0, HERO_MOVE_ESCORT_COUNT - len(covered))
    if viable and need:
        candidates = _sequence_escort_ordered(
            mem, [g for g in residents
                  if g != NAME and g not in covered and g not in failed
                  and g not in busy and g not in unknown])
        for general in candidates:
            if need <= 0:
                break
            order = row_by_general.get(general)
            if order is not None and id(order) not in used_ids:
                sequence_rows.append(order)
                used_ids.add(id(order))
                need -= 1
                continue
            if general in existing_names or fresh_room <= 0:
                continue
            sequence_rows.append(_fresh_escort(general))
            existing_names.add(general)
            fresh_room -= 1
            need -= 1

    if not viable or need > 0:
        return [o for o in existing if o is not hero_move and not _duplicate_hero(o)]

    for order in sequence_rows:
        order['hero_escort_move'] = True
        if hero_move.get('stage_first') is True:
            order['stage_first'] = True
    rest = [o for o in existing if o is not hero_move and not _duplicate_hero(o)
            and id(o) not in used_ids]
    return [*sequence_rows, hero_move, *rest]

def _prepend_hero_escort_moves(mem, owned, garrison, busy, hero_move, existing_moves):
    """主人公移動より前に、移動先へ向かう追従将軍の移動を並べる。

    通常章では従来どおり、確保できた護衛だけ先行させて主人公移動は止めない。
    第11・12話の本城→ハブ移動だけは護衛2名と主人公を一つのシーケンスとして
    扱い、発進確認済み護衛と本城からの新規護衛を合わせて2名に満たないときは
    主人公注文ごと不成立にする。その場合、護衛だけを残してシーケンスを
    中途半端に開始しない。新規護衛は必ず本城から選び、卵持ちを優先し、
    2名に満たない場合だけ健全な非卵持ちを補充する。
    """
    existing = [o for o in (existing_moves or ()) if isinstance(o, dict)]
    if not isinstance(hero_move, dict):
        return existing
    dest = hero_move.get('target')
    source = hero_move.get('source')
    if (hero_move.get('purpose') not in (None, 'move')
            or hero_move.get('hero_hub_move') is not True
            or not isinstance(dest, str)):
        rest = [o for o in existing if o is not hero_move
                and not (o.get('general') == NAME
                         and o.get('hero_hub_move') is True
                         and o.get('target') == dest)]
        return [hero_move, *rest]

    def _duplicate_hero(order):
        return (order is not hero_move and order.get('general') == NAME
                and order.get('hero_hub_move') is True
                and order.get('target') == dest)

    for order in existing:
        if _duplicate_hero(order):
            # 同一の主人公移動は hero_move 側で1件だけ戻す。昇格フラグは
            # 統合先へ引き継ぐ（第12話のステージング主人公移動との重複排除）。
            for flag in ('stage_first', 'hub_first'):
                if order.get(flag) is True:
                    hero_move[flag] = True

    sequence = _hero_home_hub_sequence_move(mem, hero_move)
    if sequence:
        return _prepend_strict_home_hub_sequence(
            mem, owned, garrison, busy, hero_move, existing)
    qualified = _escort_qualified
    same_target = []
    for order in existing:
        if order is hero_move or _duplicate_hero(order):
            continue
        if (order.get('target') == dest
                and qualified(mem, order.get('general'))
                and order.get('purpose') in (None, 'move')):
            same_target.append(order)

    try:
        heading = _qualified_heading_count(mem, dest)
    except Exception:
        heading = routes.unconfirmed_move_count(mem, dest, exclude_hero=True)
    # 既存の同宛先移動で不足分だけを先行2名に充てる（残りは通常の移動として
    # 主人公の後ろに残し、先行枠を際限なく広げない）。
    escorts = same_target[:max(0, HERO_MOVE_ESCORT_COUNT - heading)]
    need = max(0, HERO_MOVE_ESCORT_COUNT - heading - len(escorts))

    escort_ids = {id(o) for o in escorts}
    rest = [o for o in existing if o is not hero_move and id(o) not in escort_ids
            and not _duplicate_hero(o)]
    fresh = []
    stolen = set()
    if need:
        if not isinstance(garrison, dict):
            garrison = _world(mem).get('garrison') or {}
        unknown = set(_world(mem).get('general_location_unknown') or ())
        # 通常の中継押し出し（interim_relay）に予約された資格者は、先行枠へ
        # 振り替えてよい（攻撃等の予約は奪わない）。振り替え分の中継移動は
        # 返却時に取り除くため、同一将軍が二重に計画されることはない。
        stealable = {o.get('general') for o in existing
                     if o.get('interim_relay') is True
                     and qualified(mem, o.get('general'))}
        unavailable = ((set(busy or ()) | unknown
                        | {o.get('general') for o in existing
                           if o.get('general') not in (None, MOVE_ANY_GENERAL)})
                       - stealable)
        chapter = mem.get('chapter') or 0

        def _donor_key(castle):
            if castle == source:
                return (0, 0, castle)
            try:
                reach = _distance(chapter, castle, dest)
            except Exception:
                reach = 10 ** 9
            return (1, reach, castle)

        donors = sorted({c for c in (owned or ())
                         if isinstance(c, str) and c != dest}, key=_donor_key)
        for donor in donors:
            if need <= 0:
                break
            try:
                if routes.transfer_hop(mem, donor, dest, owned) != dest:
                    continue
            except Exception:
                continue
            names = _sender_residents(mem, garrison, donor)
            if not names:
                continue
            residents = []
            for general in names:
                if isinstance(general, str) and general not in residents:
                    residents.append(general)
            committed = set(residents) & unavailable
            room = len(residents) - _hero_move_source_keep(mem, donor) - len(committed)
            if donor == source and NAME not in committed:
                room -= 1       # 主人公自身の出発分を残留枠から差し引く
            if room <= 0:
                continue
            spares = _strongest_first(
                mem, [g for g in residents
                      if g not in unavailable and _escort_qualified(mem, g)])
            for general in spares[:min(room, need)]:
                fresh.append({
                    'general': general, 'source': donor, 'target': dest, 'cards': [],
                    'after': None, 'purpose': 'move', 'hero_escort_move': True,
                    **({'stage_first': True} if hero_move.get('stage_first') is True else {}),
                    'note': f'暫定: 主人公を{dest}へ移す前に{_general_label(general)}を'
                            f'{donor}から{dest}へ先行移動'})
                unavailable.add(general)
                need -= 1
        stolen = {o['general'] for o in fresh if o['general'] in stealable}
        if stolen:
            rest = [o for o in rest
                    if not (o.get('interim_relay') is True
                            and o.get('general') in stolen)]

    for order in escorts:
        order['hero_escort_move'] = True
        if hero_move.get('stage_first') is True:
            order['stage_first'] = True
    return [*escorts, *fresh, hero_move, *rest]

def _staging_moves(mem, owned, garrison, busy, has_boss_wave=True):
    """Moves that walk the hero and then the other generals to the staging castle.

    Owner 2026-11-24 (chapter 12): まずボス近くの城に主人公を移動した上で、他の
    将軍も追従する. The relay is the chart's own hero chain (home -> ... ->
    staging castle), one hop per move, because a march aimed past a castle is
    absorbed by it. The game never lets a castle send its last general, so the
    hero leaves a relay castle only while somebody else stays with him, and
    followers leave only while the castle (and a waiting hero's companion)
    keeps its people. The hero's move is preceded by up to
    ``HERO_MOVE_ESCORT_COUNT`` escort moves into the same castle.
    """
    chapter = mem.get('chapter') or 0
    spec = chart.boss_staging(chapter)
    if spec is None or routes.staging_phase(mem) not in routes.STAGING_PHASES:
        return []
    stage, path = spec['castle'], spec['path']
    unknown = set(_world(mem).get('general_location_unknown') or ())
    here = routes.hero_castle(mem, path)
    moves = []
    sent = set()
    hero_leaving = False
    if (here is not None and here != stage and NAME not in busy and NAME not in unknown
            and here in owned):
        nxt = path[path.index(here) + 1]
        roster = [g for g in (_sender_residents(mem, garrison, here) or ())
                  if g not in busy and g not in unknown]
        # 主人公の移動後も source_keep 名が残る場合だけ進める（実行ゲートと一致）。
        # 第11・12話の本城→ハブでは、発進確認済み護衛が空けた人数を足して
        # 継続判定する（護衛1名発進後も本城有効+確認護衛が4なら続行）。
        sequence_leg = (chapter in routes.HERO_GUARD_CHAPTERS
                        and here == chart.home_castle(chapter)
                        and nxt == chart.hero_hub(chapter))
        sequence_state = (routes.hero_hub_sequence(mem, owned)
                          if sequence_leg else {'confirmed_count': 0})
        confirmed_escorts = sequence_state.get('confirmed_count', 0)
        effective = len(set(roster)) + confirmed_escorts
        escorts_ready = True
        if sequence_leg:
            need, pool = _sequence_escort_supply(mem, roster, sequence_state)
            escorts_ready = len(pool) >= need
        if (nxt in owned and effective > _hero_move_source_keep(mem, here)
                and NAME in roster and escorts_ready):
            moves.append({
                'general': NAME, 'source': here, 'target': nxt, 'cards': [], 'after': None,
                'purpose': 'move', 'hero_hub_move': True, 'stage_first': True,
                'note': f'暫定: ボス出撃の拠点{stage}へ主人公を{here}から{nxt}へ進める'})
            sent.add(NAME)
            hero_leaving = True
    # Followers: everything already standing at or marching to the chain counts.
    # at_stage から busy（呼び出し側で今計画のボス波予約と合流済み）・所在不明を
    # 除外することで、ready 後にボス波を出した同じ計画で補充の追従を即座に
    # 生成できる（従来は拠点が空になるまで補充が始まらない直列待ちだった）。
    # inbound は未確認転送（overdue 含む）を数え、名簿未読のまま枠を超えて
    # 拠点へ送り込まない。
    at_stage = [g for g in (_sender_residents(mem, garrison, stage) or ())
                if g != NAME and g not in busy and g not in unknown]
    # path[1:] の各城への未確認転送を inbound に数える（現行の1区間では stage のみ）。
    inbound = sum(routes.unconfirmed_move_count(mem, c, exclude_hero=True)
                  for c in dict.fromkeys(path[1:]))
    want = routes.STAGING_FOLLOWERS - len(set(at_stage)) - inbound
    for idx in range(len(path) - 2, -1, -1):          # nearest to the staging castle first
        if want <= 0:
            break
        donor, nxt = path[idx], path[idx + 1]
        if donor not in owned or nxt not in owned:
            continue
        names = _sender_residents(mem, garrison, donor)
        if not names:
            continue
        roster = [g for g in names if g not in busy and g not in unknown and g not in sent
                  and not (g == NAME and hero_leaving)]
        # 残留数は routes.source_keep（第12話の本城は3、それ以外は1）。
        # 主人公が donor に残る場合は主人公+同伴者の2名を確保する（従来のkeep=2相当）。
        keep = _hero_move_source_keep(mem, donor)
        if NAME in roster and not hero_leaving:
            keep = max(keep, 2)
        spares = [g for g in roster if g != NAME and not _boss_companion_unfit(mem, g)]
        spares = _sortie_ordered(mem, spares, weakest_first=True)
        room = len(set(roster)) - keep
        for general in spares[:max(0, min(room, want))]:
            moves.append({'general': general, 'source': donor, 'target': nxt, 'cards': [],
                          'after': None, 'purpose': 'move', 'staging_follower': True,
                          'note': f'暫定: ボス出撃の拠点{stage}へ{_general_label(general)}を'
                                  f'{donor}から{nxt}へ追従させる'})
            sent.add(general)
            want -= 1
    if want > 0:
        # path（本城）だけでは追従枠が埋まらない場合、集結城へ直接 leg で行ける
        # 城の余剰も集める。迂回（transfer_hop）は本城へ後戻りさせるため使わない
        # （例: ワフェルダ→ヘリオポリス は禁止され、経路はアルマムーンへ戻る）。
        stage_legs = routes.legs(chapter)

        def _extra_live(castle):
            return [g for g in (_sender_residents(mem, garrison, castle) or ())
                    if g not in busy and g not in unknown and g not in sent]

        extra_donors = [c for c in owned if c not in path and c != stage
                        and (c, stage) in stage_legs
                        and routes.transfer_allowed(mem, c, stage)]
        for donor in sorted(extra_donors, key=lambda c: (-len(_extra_live(c)), c)):
            if want <= 0:
                break
            live = _extra_live(donor)
            keep = _hero_move_source_keep(mem, donor)
            if NAME in live:
                keep = max(keep, 2)
            if chapter == 12 and routes.staging_phase(mem) == 'ready':
                keep = max(keep, _garrison_want(mem, donor))   # do not undo its reinforcement
            spares = [g for g in live if g != NAME and not _boss_companion_unfit(mem, g)]
            spares = _sortie_ordered(mem, spares, weakest_first=True)
            for general in spares[:max(0, min(len(set(live)) - keep, want))]:
                moves.append({'general': general, 'source': donor, 'target': stage,
                              'cards': [], 'after': None, 'purpose': 'move',
                              'staging_follower': True,
                              'note': f'暫定: ボス出撃の拠点{stage}へ{_general_label(general)}を'
                                      f'{donor}から{stage}へ追従させる'})
                sent.add(general)
                want -= 1
    if (moves and not any(o.get('stage_first') for o in moves)
            and (routes.staging_phase(mem) == 'gathering' or not has_boss_wave)):
        moves[0]['stage_first'] = True
    hero_move = next((o for o in moves
                      if o.get('hero_hub_move') is True and o.get('general') == NAME), None)
    if hero_move is not None:
        # 主人公より先に追従2名を移動させる（既存の同宛先追従は先行へ寄せる）。
        moves = _prepend_hero_escort_moves(
            mem, owned, garrison, busy, hero_move,
            [o for o in moves if o is not hero_move])
    return moves


def _ch12_home_hub_gather(mem, owned, busy, heading=()):
    """第12話: 主人公がハブに居る間、本城の余剰を全員ハブへ移す移動と、本城の予約。

    オーナー 2026-12-15: 主人公がハブのヘリオポリスへ移った後も、本城
    アルマムーンからの出撃計画がほとんど立たず、将軍が本城に滞留していた。
    本城の将軍は source_keep（主人公ハブ在城後は1名、それ以外は3名）を残して
    全員ハブへ移動させることを最優先にし、各城への出撃・分散はその後ハブから行う。

    返り値は ``(moves, reserved)``。``moves`` は本城→ハブの移動（余剰全員、
    強い順）。ただしハブから直接送れない自城（第12話はワフェルダ）が空なら、
    余剰のうち1名はその城へ送る（``ch12_hub_gather_fill``）。
    ``reserved`` は本城の名簿全員で、呼び出し側はこれを計画内の
    予約に加え、本城から他の注文（攻撃・ボス波・中継）を出さない。主人公の
    居場所が分からないとき（``_hero_station`` は本城を返す）や、本城が
    3名以下のときは ``([], set())`` で、従来どおりに計画する。
    """
    if (mem.get('chapter') or 0) != 12:
        return [], set()
    home, hub = chart.home_castle(12), chart.hero_hub(12)
    if not hub or hub == home or home not in owned or hub not in owned:
        return [], set()
    if not routes.transfer_allowed(mem, home, hub):
        return [], set()
    if _hero_station(mem, owned) != hub:
        return [], set()
    names = routes.sender_roster(mem, home) or ()
    unknown = set(_world(mem).get('general_location_unknown') or ())
    roster = [g for g in dict.fromkeys(names)
              if isinstance(g, str) and g != NAME and g not in busy and g not in unknown]
    room = len(roster) - routes.source_keep(mem, home)
    if room <= 0:
        return [], set()
    # ハブから直接送れない自城（第12話はワフェルダ: 地形でヘリオポリスと
    # 結べない）が空なら、その城だけは本城の余剰から1名ずつ埋める。ハブからの
    # 分散では届かず、集結中は本城も予約されるので、ここで埋めないと誰も
    # 送られない。本城が3名以下のときは ``_ch12_relay_via_home`` がハブから
    # 本城へ1名送り、着いて4名になったところでこの補充が出る。
    fill = _ch12_unreachable_empty(mem, owned, heading, home, hub)[:room]
    keep = routes.source_keep(mem, home)
    spare = _sortie_ordered(mem, roster)[:room]          # 強い順
    to_hub, to_fill = spare[:room - len(fill)], spare[room - len(fill):]
    # 空城の補充を先に出す（守りの穴を先に塞ぐ）。送るのは余剰のうち弱い側で、
    # 強い将軍はハブへ集めて出撃に回す。
    moves = [{'general': general, 'source': home, 'target': target, 'cards': [],
              'after': None, 'purpose': 'move', 'ch12_hub_gather_fill': True,
              'note': f'暫定: ハブから直接送れない空の{target}へ、'
                      f'{_general_label(general)}を{home}から移動'}
             for general, target in zip(to_fill, fill)]
    moves += [{'general': general, 'source': home, 'target': hub, 'cards': [],
               'after': None, 'purpose': 'move', 'ch12_hub_gather': True,
               'note': f'暫定: 本城を{keep}名にするため'
                       f'{_general_label(general)}を{home}からハブの{hub}へ集める'}
              for general in to_hub]
    moves = _filter_failed_move_legs(mem, moves)
    if not moves:
        return [], set()
    return moves, set(roster)


# Owner 2026-12-22: 「問題はボス出撃ではなく、他の城をすぐ取り返されること。
# 取り返しに時間がかかること」. While the boss is open every hub spare was booked
# for a boss wave, so the captured castles stood on one general each (g1754: 22
# at ヘリオポリス, one in each of the other four) and fell to one lost defence.
THIN_GARRISON_WANT = 2       # defenders a captured castle should hold
THIN_GARRISON_LIMIT = 2      # reinforcements per plan
THIN_GARRISON_SPARES = 4     # the hub keeps at least this many for its sorties
# Owner 2026-12-22: ファンゴルがすぐ取り返される、守りの人数が足りない. g1754 held it
# with one general (lost 15:56), then with two against five attacks in half an hour
# (lost 17:13); two counted as enough, so nobody else was ever sent.
# Owner 2026-12-22: 第12話は守備3人が最低必要、とくにファンゴル・アファニア。
# アルマムーン・ラグナグ・アトランテなど、ボスから遠く狙われにくい城は2人でよい。
CH12_GARRISON_WANT = 3
CH12_FRONT_CASTLES = ('ファンゴル', 'アファニア')
CH12_REAR_CASTLES = ('アルマムーン', 'ラグナグ', 'アトランテ', 'ユーフォニア')
CONTESTED_TICKS = 3600       # about two months: the enemy returns to the castle it wants
CONTESTED_WANT = 4           # defenders a recently attacked castle should hold
CONTESTED_FIRST = 3          # up to this many are sent before the next boss wave
RETAKE_LEAD_WAVE = 2         # retakes of one castle sent before the next boss wave
CONTESTED_LIMIT = 4          # reinforcements per plan while a castle is contested
CONTESTED_MARCH_TICKS = 1800  # an unread march older than this no longer counts as help
WAVE_TURN = 3                # retakes and transfers launched before a boss wave gets its turn


def _contested(mem, castle):
    """The enemy attacked this castle within the last ``CONTESTED_TICKS``."""
    tick = (mem.get('defense_seen') or {}).get(castle)
    return type(tick) is int and 0 <= int(mem.get('tick') or 0) - tick <= CONTESTED_TICKS


def _garrison_want(mem, castle):
    """Defenders this castle should hold while the hub has generals to spare."""
    base = (CH12_GARRISON_WANT
            if mem.get('chapter') == 12 and castle not in CH12_REAR_CASTLES
            else THIN_GARRISON_WANT)
    if not _contested(mem, castle):
        return base
    return CONTESTED_WANT if base >= CH12_GARRISON_WANT or mem.get('chapter') != 12 else base + 1


def _inbound_defenders(mem, castle, heading=()):
    """(marching, arrived) into ``castle`` that its list does not show yet.

    A transfer or a retake counts once, from launch until the list is read
    again, also after it went overdue or was reported as arrived, but never
    longer than ``CONTESTED_MARCH_TICKS``: a march that old was lost.
    """
    world = _world(mem)
    now = int(mem.get('tick') or 0)
    read = (world.get('garrison_tick') or {}).get(castle)
    names = (world.get('garrison') or {}).get(castle)
    names = names if isinstance(names, list) else ()
    marching = arrived = 0
    for step, sortie in (world.get('sorties') or {}).items():
        if not isinstance(sortie, dict) or type(sortie.get('tick')) is not int:
            continue
        order = (world.get('launched_orders') or {}).get(step) or {}
        target = sortie.get('target') or sortie.get('planned_target') or order.get('target')
        if (target != castle or sortie.get('general') in names
                or type(read) is int and sortie['tick'] <= read
                or not 0 <= now - sortie['tick'] < CONTESTED_MARCH_TICKS):
            continue
        if sortie.get('status') in ('en_route', 'launched_unconfirmed', 'overdue'):
            marching += 1
        elif sortie.get('status') == 'arrived':
            arrived += 1
    return max(marching, 1 if castle in heading else 0), arrived


def _boss_wave_turn(mem):
    """``WAVE_TURN`` other launches have gone out since the last boss wave.

    Reinforcing one attacked castle after another must not hold the boss wave
    back for ever.
    """
    rows = [s for s in (_world(mem).get('sorties') or {}).values()
            if isinstance(s, dict) and type(s.get('tick')) is int
            and s.get('status') != 'cancelled']
    last = max((s['tick'] for s in rows
                if chart.is_boss_castle(s.get('target') or s.get('planned_target'))), default=-1)
    return sum(s.get('purpose') in ('retake', 'move') and s['tick'] > last
               for s in rows) >= WAVE_TURN


def _thin_garrison_moves(mem, owned, busy, heading=()):
    """第11・12話のボス攻略中、守備の薄い城へハブから将軍を先に送る移動。

    目標人数は ``_garrison_want``（第12話は3名、後方は2名、最近攻められた城は上乗せ）。行軍中・到着未確認の
    将軍も守備として数え、足りている城には送らない。
    根拠は完全に読めた名簿だが、最近攻められた城だけは名簿が未読でも1名とみなす。
    送るのは主人公が居るハブの余剰からで、残留数と出撃用の余剰を残す。
    卵持ちを優先する（敵の開幕召喚に、卵なしの守備将軍は打つ手がない）。
    """
    chapter = mem.get('chapter') or 0
    hub = chart.hero_hub(chapter)
    if chapter not in routes.HERO_GUARD_CHAPTERS or not hub or hub not in owned:
        return []
    if _hero_station(mem, owned) != hub or routes.hero_hub_sequence_in_progress(mem):
        return []
    garrison = _world(mem).get('garrison') or {}
    home = chart.home_castle(chapter)
    thin, needs = [], {}
    lost_track = set(_world(mem).get('general_location_unknown') or ())
    for castle in owned:
        names = garrison.get(castle)
        want = _garrison_want(mem, castle)
        if _contested(mem, castle):
            if not isinstance(names, list):
                names = ['?']       # just retaken, list unread: the winner stands there
            elif names:
                # A defender who lost his battle stays on the list until it is
                # read; the castle is still ours, so somebody stands there.
                names = [n for n in names if n not in lost_track] or ['?']
        if (castle in (hub, home) or chart.is_boss_castle(castle)
                or not isinstance(names, list) or (not names and not _contested(mem, castle))
                or routes.source_unlisted(mem, castle)      # the plan drops moves into it
                or not routes.allowed(mem, hub, castle)
                or not routes.transfer_allowed(mem, hub, castle)):
            continue
        marching, arrived = _inbound_defenders(mem, castle, heading)
        # The unnamed defender is one of those who arrived, if anybody did.
        standing = (max(1, arrived) if names == ['?']
                    else len({n for n in names if isinstance(n, str)}) + arrived)
        held = standing + marching
        if held >= want:
            continue
        needs[castle] = (held, want)
        # A leg that failed this month must not use up another castle's slot.
        if _filter_failed_move_legs(mem, [{'source': hub, 'target': castle}]):
            thin.append(castle)
    if not thin:
        return []
    away = set(busy) | set(_world(mem).get('general_location_unknown') or ())
    present = [g for g in dict.fromkeys(routes.sender_roster(mem, hub) or ())
               if isinstance(g, str) and g not in away]
    room = len(present) - routes.source_keep(mem, hub) - THIN_GARRISON_SPARES
    spares = sorted((g for g in present if g != NAME),
                    key=lambda g: _defense_score(mem, g), reverse=True)
    # A lost castle behind one of ours can only be retaken from that castle, and
    # one defender may not leave it (``_interim_source``): staff those first.
    gates = {_march_blocker(chapter, hub, c, owned) for c in mem.get('lost') or ()
             if c in chart.castles(chapter) and c not in owned}
    thin.sort(key=lambda c: (c not in gates, not _contested(mem, c),
                             _enemy_distance(mem, c), c))
    front = CH12_FRONT_CASTLES if chapter == 12 else ()
    pressed = {c for c in thin if c in front or _contested(mem, c)}

    # The castles the enemy goes for are filled to three first, then every
    # castle's next defender before anyone's second one.
    slots = [(castle, extra) for castle in thin
             for extra in range(needs[castle][1] - needs[castle][0])]
    slots.sort(key=lambda s: (not (s[0] in pressed or s[0] in gates)
                              or needs[s[0]][0] + s[1] >= CONTESTED_FIRST,
                              needs[s[0]][0] + s[1], thin.index(s[0])))
    limit = CONTESTED_LIMIT if pressed else THIN_GARRISON_LIMIT
    out = []
    for general, (castle, extra) in zip(spares[:max(0, min(room, limit))], slots):
        held = needs[castle][0] + extra
        out.append({
            'general': general, 'source': hub, 'target': castle, 'cards': [],
            'after': None, 'purpose': 'move', 'thin_garrison': True,
            **({'retake_gate': True} if castle in gates and not extra else {}),
            **({'contested': True} if castle in pressed and held < CONTESTED_FIRST else {}),
            'note': (f'暫定: 攻められている{castle}を守り切るため、{_general_label(general)}を{hub}から送る'
                     if _contested(mem, castle) else
                     f'暫定: 守備{held}名の{castle}が落ちないよう、'
                     f'{_general_label(general)}を{hub}から送る')})
    return out


def _boss_wave_marching(mem):
    """True while a recently launched boss sortie is still recorded on the road.

    This only takes turns between boss waves and the other work, so the window
    is the short ``SORTIE_BUSY_TICKS`` (about ten minutes), not the distance
    limit of up to 2400 ticks: a lost or camped wave must not hold the next one
    back for an hour. A record without a tick is no evidence of a march.
    """
    now = int(mem.get('tick') or 0)
    return any(isinstance(s, dict) and s.get('status') in ('en_route', 'launched_unconfirmed')
               and chart.is_boss_castle(s.get('target') or s.get('planned_target'))
               and type(s.get('tick')) is int
               and 0 <= now - s['tick'] < SORTIE_BUSY_TICKS
               for s in (_world(mem).get('sorties') or {}).values())


def _ch12_unreachable_empty(mem, owned, heading, home, hub):
    """第12話: ハブから直接送れず、本城からは送れる、空の自城（ワフェルダ）。

    ヘリオポリスとワフェルダは地形で結べないので、ハブからの分散では届かない。
    記録が空のリスト（読んで空）で、向かっている将軍も未読の到着も無い城だけ。
    ボスだけが残った局面は空城移動をしない（オーナー 2026-11-05）。
    """
    if not any(c not in owned for c in chart.castles(12) if not chart.is_boss_castle(c)):
        return []
    world_garrison = _world(mem).get('garrison') or {}
    return [c for c in sorted(owned, key=lambda c: _distance(12, home, c))
            if c not in (home, hub) and not chart.is_boss_castle(c)
            and not routes.transfer_allowed(mem, hub, c)
            and routes.transfer_allowed(mem, home, c)
            and isinstance(world_garrison.get(c), list) and not world_garrison.get(c)
            and c not in heading and not routes.unread_dispatches(mem, c)]


def _ch12_relay_via_home(mem, owned, busy, heading=()):
    """第12話: 本城が3名以下の間、ハブから届かない空の自城へは本城を経由して送る。

    オーナー 2026-12-15（選択肢1「アルマムーンを経由して中継で送ることを許す」）:
    本城が3名まで減った後にワフェルダが空になると、ハブからは地形で届かず、
    本城は3名残しで出せないので、誰も補充されなかった。ハブの余剰から1名を
    本城へ送る（1手目）。本城に着くと4名になり、``_ch12_home_hub_gather`` の
    空城補充が本城→ワフェルダを出す。本城へ向かう移動が既にあるときは重ねない。

    返り値は移動のリスト（0件か1件）。
    """
    if (mem.get('chapter') or 0) != 12:
        return []
    home, hub = chart.home_castle(12), chart.hero_hub(12)
    if not hub or hub == home or home not in owned or hub not in owned:
        return []
    if not routes.transfer_allowed(mem, hub, home) or _hero_station(mem, owned) != hub:
        return []
    if home in heading or routes.unread_dispatches(mem, home):
        return []
    targets = _ch12_unreachable_empty(mem, owned, heading, home, hub)
    if not targets:
        return []
    unknown = set(_world(mem).get('general_location_unknown') or ())
    at_home = [g for g in dict.fromkeys(routes.sender_roster(mem, home) or ())
               if isinstance(g, str) and g != NAME and g not in busy and g not in unknown]
    if len(at_home) > routes.source_keep(mem, home):
        return []        # 本城に余剰があれば本城からの補充（集結側）が埋める
    free = [g for g in dict.fromkeys(routes.sender_roster(mem, hub) or ())
            if isinstance(g, str) and g not in busy and g not in unknown]
    if len(free) <= routes.source_keep(mem, hub):
        return []
    general = _defense_move_pick(mem, hub, targets[0], _spares(free))
    if general is None:
        return []
    return _filter_failed_move_legs(mem, [{
        'general': general, 'source': hub, 'target': home, 'cards': [],
        'after': None, 'purpose': 'move', 'ch12_home_relay': True,
        'note': (f'暫定: ハブから直接送れない空の{targets[0]}へ、'
                 f'{_general_label(general)}を{home}経由で送る（{hub}→{home}）')}])


def routes_len(mem, donor, target, owned):
    route = routes.path(mem, donor, target, owned)
    return len(route) if route else 0


def _wave_pick(mem, target, owned, busy, allow_sole, sequence_reserved=()):
    """(source, general) of a measured spare for a same-target wave.

    Unlike ``_interim_source`` this never picks an unread castle: an unread
    list is a probe for the first sortie, not a known spare for a wave.
    Sources still keep one defender; the home castle is preferred.

    A source must also be able to reach the target: chapter 3 keeps only the
    measured castle-to-castle legs (``routes.allowed``), so a wave named from
    any other castle is unstartable. g1153 2026-11-08 (ドンダム the only enemy
    castle) filled the plan with パタゴーヌ→ドンダム and メガパタ→ドンダム
    waves while only イーピヨル→ドンダム is a measured leg; ``orders._ready``
    rejected them every tick and the month advanced with no sortie.
    """
    chapter = mem.get('chapter') or 0
    home = chart.home_castle(chapter)
    garrison = _world(mem).get('garrison') or {}
    gate = chart.gateway(chapter)
    if gate and target in gate['back']:
        # Waves to a back-half castle can only start at the hub (owner
        # 2026-11-17, chapter 11): the halves are joined there alone.
        owned = {c for c in owned if c == gate['hub'] or c in gate['back']}
    unavailable = set(_world(mem).get('general_location_unknown') or ())
    need = chart.sender_min(chapter)    # never empty a castle (owner 2026-11-06); 1 on chapter 9
    # Nearest source first: a wave from あるまむーん to しまばら walks ~753 cells
    # (~40 minutes at the measured rate) while まつやま is 336 cells away
    # (g1163 2026-11-10 07:xx: six sorties, three battles). Home stays the
    # tiebreak so an equal-distance choice still prefers it.
    cells = chart.castles(chapter)
    goal = cells.get(target)
    def _reach(castle):
        cell = cells.get(castle)
        if not goal or not cell:
            return 0.0
        return ((cell[0] - goal[0]) ** 2 + (cell[1] - goal[1]) ** 2) ** 0.5
    for source in sorted(owned, key=lambda c: (round(_reach(c), 1), c != home, c)):
        if not routes.allowed(mem, source, target):
            continue
        names = _sender_residents(mem, garrison, source)
        if not names:
            continue
        free = [g for g in names if g not in busy and g not in unavailable]
        free_count = (len(set(free))
                      + _hero_sequence_count_credit(mem, source, sequence_reserved))
        if free_count <= routes.source_keep(mem, source):
            continue
        spares = [g for g in _spares(free) if g != NAME]
        if spares:
            # Strongest first: a castle with a successor defender kept beating
            # the wave's weakest spare (g1163 2026-11-10 09:38: しまばら's
            # first defender fell at ally 18, the next one at 85 HP).
            pick = _strongest_first(mem, spares)[0]
            if _too_hurt_to_attack(mem, pick):
                continue
            return source, pick
    return None


GENERAL_LABEL = '一覧の余剰'   # how a MOVE_ANY_GENERAL order reads inside a note


def _general_label(general):
    """A human-readable actor for an order note.

    ``しょうぐん`` is the internal sentinel for "pick the spare on the live
    list" (MOVE_ANY_GENERAL), not a general named しょうぐん and not the hero
    (the hero is どうし and never sorties). Notes that printed the sentinel
    read as if a hero-like しょうぐん were attacking (owner report
    2026-11-09 16:24).
    """
    return GENERAL_LABEL if general == MOVE_ANY_GENERAL else general


def _current_hp(mem, general):
    """The general's measured current HP, or None when unread."""
    row = ((mem.get('general_statuses') or {}).get('statuses') or {}).get(general)
    if not isinstance(row, dict):
        return None
    hp = row.get('hp')
    return hp if type(hp) is int and hp >= 0 else None


def _strongest_first(mem, generals):
    """Order normal-sortie spares by the shared strongest-first key."""
    return _sortie_ordered(mem, generals)


def _spares(free, unavailable=(), sole=False):
    """Generals a castle may send; no castle is ever left empty.

    The hero's castle keeps ``HERO_CASTLE_GUARD`` other generals (owner
    2026-10-29). Owner 2026-11-06 dropped the sole-castle exception: an
    emptied castle falls to the next enemy and ends the game, so even our
    only castle keeps one general (the hero included).
    """
    return [g for g in free if g != NAME and g not in unavailable
            and not chart_adjust.hero_guard_short(free, g)]


def _singleton_probe_must_be_read_only(present, chapter, purpose=None, target=None):
    """Whether a measured one-general castle cannot yield a generic sortie.

    Guard-free chapters may send their last ordinary general. A hero-only
    singleton can also yield an early-chapter normal-castle attack/retake
    (the owner's chapter 1-2 exception), but never a generic move, a boss
    attack, or a later-chapter attack. Other hero-only probes are still worth
    opening for arrival evidence while being unable to produce that sortie,
    rather than failing actor selection after the roster read (docich#7325).
    """
    if not isinstance(present, (list, tuple)) or len(set(present)) != 1:
        return False
    sole = next(iter(set(present)))
    if sole != NAME:
        return not chart.guard_free(chapter)
    boss_target = target in (chart.boss_castle(chapter), *chart.boss_sites(chapter))
    return not (purpose in ('attack', 'retake') and chapter in HERO_ATTACK_ALLOWED_CHAPTERS
                and not boss_target)


def _boss_egg_rank(mem, general):
    """How usable the general's egg is as boss-fight damage: 0 best, 2 worst.

    Owner 2026-11-05: the boss fight's damage comes from eggs, not general
    strength. A general already measured with a broken/spent egg adds almost
    nothing and may be lost, so when one castle has several spares the live
    egg goes first. Only same-castle ordering changes; the castle choice and
    every other rule stay as they are.
    """
    row = ((mem.get('general_statuses') or {}).get('statuses') or {}).get(general)
    return egg_memory.egg_rank(mem, general, row)


def _boss_eggless(mem, general):
    """A general whose measured status shows no egg at all.

    The boss fight's damage is the egg's (owner 2026-11-05), so an eggless
    general takes the sortie, meets the boss at ally HP -> 0 and removes
    nothing: ch9 2026-11-17 (local driver, g1190) リースリング, カペリーニ and
    ヘラ, all ``egg: None`` rows, left the boss at HP 500 / 129 unchanged and
    were lost, while the egg carriers シフォン (まねっこ) and エピィ (スロット)
    took 500 -> 129 -> 0. Only a measured row counts (an HP and no egg); an
    unread general stays a candidate. #4415: a stale ``egg_types`` entry alone
    no longer keeps the general — a newer dated observation is required, and
    the same read port serves ``_holds_egg`` and the recovery budget.
    """
    row = ((mem.get('general_statuses') or {}).get('statuses') or {}).get(general)
    return egg_memory.eggless(mem, general, row)


def _ch10_boss_gather_target(mem, donor, owned):
    """The next castle on ``donor``'s walk to a chapter-10 boss source.

    A breadth-first search over ``CH10_GATHER_LEGS`` through owned castles
    only; ties go to (hops, summed Manhattan distance, castle names). None
    when ``donor`` already is a boss source or no owned route exists: a
    straight march would walk into the terrain, so there is no fallback.
    """
    sources = set(CH10_APPROACH.get('ボス') or ())
    if donor in sources:
        return None
    chapter = mem.get('chapter') or 0
    seen = {donor}
    frontier = [(0, (donor,))]
    while frontier:
        reached = {}
        for travelled, route in frontier:
            here = route[-1]
            for a, b in CH10_GATHER_LEGS:
                if here not in (a, b):
                    continue
                step = b if here == a else a
                if step in seen or step not in owned:
                    continue
                walk = (travelled + _distance(chapter, here, step), (*route, step))
                if step not in reached or walk < reached[step]:
                    reached[step] = walk
        arrived = [walk for castle, walk in reached.items() if castle in sources]
        if arrived:
            return min(arrived)[1][1]
        seen.update(reached)
        frontier = list(reached.values())
    return None


def _ch10_boss_gather_moves(mem, owned, garrison, busy):
    """Collect chapter-10's rear spares at the legal boss source.

    Only アルマムーン may march directly at the White House (owner
    2026-12-14: トルストリアも除外). In the boss-only endgame, every
    measured spare left in the other nine castles walks one hop toward
    アルマムーン (relaying through owned castles — e.g. トルストリア
    generals gather via ピランドリア); the move keeps one resident
    behind, and the hero moves only while another resident stays.
    """
    chapter = mem.get('chapter') or 0
    if chapter != 10 or not boss_only_phase(mem):
        return []
    owned = set(owned) & set(chart.castles(chapter))
    permitted = {c for c in CH10_APPROACH.get('ボス') or () if c in owned}
    if not permitted:
        return []
    unknown = set(_world(mem).get('general_location_unknown') or ())
    unavailable = set(busy) | unknown
    moves = []
    hops = {c: _ch10_boss_gather_target(mem, c, owned) for c in owned - permitted}
    donors = sorted((c for c, hop in hops.items() if hop is not None),
                    key=lambda c: (_distance(chapter, c, hops[c]), c))
    for donor in donors:
        names = _freshest_residents(mem, garrison, donor)
        if names is None:
            continue
        free = [g for g in dict.fromkeys(names or ()) if g not in unavailable]
        if len(set(free)) < 2:
            continue
        target = hops[donor]
        if not routes.transfer_allowed(mem, donor, target):
            continue
        if NAME in free:
            general = NAME
        else:
            spares = [g for g in _spares(free) if g not in unavailable]
            if not spares:
                continue
            best_egg = min(_boss_egg_rank(mem, g) for g in spares)
            pool = [g for g in spares if _boss_egg_rank(mem, g) == best_egg]
            general = min(_strongest_first(mem, pool),
                          key=lambda g: (tuple(-v for v in _strength(g)), g))
        label = '主人公' if general == NAME else _general_label(general)
        moves.append({'general': general, 'source': donor, 'target': target,
                      'cards': [], 'after': None, 'purpose': 'move',
                      'boss_gather': True,
                      'note': f'暫定: ボス出撃元へ向けて{donor}から{target}へ{label}を集める'})
        unavailable.add(general)
    return moves


def _defense_rebalance(mem, owned, busy, heading):
    """Boss-wait moves that staff a weak priority castle (#2985).

    Only a measured list can qualify a castle, and only a spare strictly
    stronger than its best defender is sent, so the moves stop once every
    priority castle holds the best available general. A donor's remaining
    best must not drop below the target it relieves, which keeps two weak
    castles from trading generals forever. The hero is not counted as a
    defender: it may sortie at any time, so weak non-hero garrisons still
    qualify for reinforcement.
    """
    chapter = mem.get('chapter') or 0
    garrison = _world(mem).get('garrison') or {}
    home = chart.home_castle(chapter)
    priority = _defense_priority_castles(mem)
    boss_frontier = set(priority) - {home}
    boss_frontier |= {o.get('source') for o in chart.all_orders(chapter)
                      if chart.is_boss_castle(o.get('target')) and o.get('source')}
    unlocated = set(_world(mem).get('general_location_unknown') or ())
    free = {c: [g for g in (garrison.get(c) or ())
                if g not in busy and g not in unlocated] for c in owned}
    out = []
    for target in sorted(priority, key=lambda c: _distance(chapter, home, c)):
        if (target in heading or garrison.get(target) is None
                or routes.unread_dispatches(mem, target)):
            continue
        best = max((_defense_score(mem, g) for g in free[target] if g != NAME),
                   default=None)
        donors = []
        for source in sorted(owned, key=lambda c: _distance(chapter, c, target)):
            # A road chapter only reaches a castle from the one before it
            # (owner 2026-11-16): a donor two hops back marches into the
            # castle between and is absorbed — タオ→オシロガ over サヌト kept
            # settling as move_overdue. The donor must be a road neighbour.
            if (source == target or len(free[source]) < 2
                    or len(set(free[source])) <= routes.source_keep(mem, source)
                    or (target == home and source in boss_frontier)
                    or not routes.allowed(mem, source, target)
                    or not routes.transfer_allowed(mem, source, target)):
                continue
            sendable = [g for g in _spares(free[source]) if g != NAME]
            if not sendable:
                continue
            top = sorted(sendable, key=lambda g: _defense_score(mem, g),
                         reverse=True)[0]
            top_score = _defense_score(mem, top)
            if best is not None and top_score <= best:
                continue
            rest_best = max((_defense_score(mem, g)
                             for g in free[source] if g != top),
                            default=(0, 0, 0))
            if best is not None and rest_best < best:
                continue
            donors.append((top_score, -_distance(chapter, source, target),
                           source, top))
        if not donors:
            continue
        _, _, source, general = max(donors)
        out.append({'general': general, 'target': target, 'cards': [],
                    'source': source, 'after': None, 'purpose': 'move',
                    'defense_rebalance': True,
                    'note': f'暫定: ボス出撃待ちの防衛優先として{_general_label(general)}を{source}から{target}へ移動'})
    return out


GARRISON_ROTATION_LIMIT = 3
# A rear castle holding more than this is stockpiling: recruits join the
# hero's castle every month, and once the front reached its own targets
# nothing moved them again.
GARRISON_SURPLUS_KEEP = GARRISON_FRONT_TARGET
GARRISON_SURPLUS_LIMIT = 3     # surplus moves per plan, on top of the deficit moves


def _surplus_pushes(mem, owned, plan, free, donated, claimed):
    """Forward moves for rear castles holding more than they need.

    Runs after the deficits are filled and ignores the front's target size:
    every castle farther from the enemy than the front ring sends its spares
    beyond ``GARRISON_SURPLUS_KEEP`` to the front ring, the biggest stockpile
    first. A constrained chapter walks the first hop of the measured route.
    One move per destination, and a destination with an unread transfer still
    waits for its list.
    """
    chapter = mem.get('chapter') or 0
    # Corridor and gateway chapters have their own whole-army gathering.
    if chart.corridor(chapter) or chart.gateway(chapter):
        return []
    front_distance = min(distance for distance, _want, _floor in plan.values())
    front = [c for c in plan if plan[c][0] == front_distance]

    def remaining(castle):
        sent = donated.get(castle) or set()
        return [g for g in dict.fromkeys(free[castle]) if g not in sent]

    out = []
    for source in sorted((c for c in plan if c not in front),
                         key=lambda c: (-len(remaining(c)), -plan[c][0], c)):
        for target in sorted(front, key=lambda c: (len(set(free[c])),
                                                   _distance(chapter, source, c), c)):
            if len(out) >= GARRISON_SURPLUS_LIMIT:
                return out
            available = remaining(source)
            if len(available) <= max(GARRISON_SURPLUS_KEEP, routes.source_keep(mem, source)):
                break
            hop = target
            if not (routes.allowed(mem, source, target)
                    and routes.transfer_allowed(mem, source, target)):
                route = (routes.path(mem, source, target, owned)
                         if routes.legs_constrained(chapter) else None)
                if not route or len(route) < 3:
                    continue
                hop = route[1]
                if not routes.transfer_allowed(mem, source, hop):
                    continue
            # Strictly reduce distance to the nearest enemy so relay hops
            # never bounce generals sideways or back into a ping-pong loop.
            if hop not in plan or plan[hop][0] >= plan[source][0]:
                continue
            if hop in claimed or routes.unread_dispatches(mem, hop):
                continue
            spares = [g for g in _spares(available) if g != NAME]
            if not spares:
                break
            general = _defense_move_pick(mem, source, hop, spares) or spares[0]
            out.append({'general': general, 'target': hop, 'cards': [],
                        'source': source, 'after': None, 'purpose': 'move',
                        'garrison_rotate': True,
                        'note': f'暫定: {source}の余剰の{_general_label(general)}を前線の{target}へ向けて移動'})
            donated.setdefault(source, set()).add(general)
            claimed.add(hop)
    return out


def _garrison_rotation(mem, owned, busy, heading, taken=(), surplus_push=True):
    """Owner 2026-11-04: rotate idle generals toward the enemy-facing castles.

    ``_garrison_plan`` sets the roster each owned castle should hold from its
    distance to the nearest enemy castle; this emits the moves that close a
    gap. A castle farther from every enemy sends one spare forward (its own
    floor may be zero in the rear), while the front ring fills to
    ``GARRISON_FRONT_TARGET``. Only a measured list can send or receive, a
    target with an unread transfer waits for its own list (the arrival
    receipt, #3037), and a castle already claimed by another candidate or an
    outgoing march is not targeted twice in one plan.

    ``surplus_push`` then sends what is still stockpiled in the rear forward
    (``_surplus_pushes``); it is off while the boss is open, where spares are
    the next boss waves.
    """
    chapter = mem.get('chapter') or 0
    plan = _garrison_plan(mem)
    if not plan:
        return []
    garrison = _world(mem).get('garrison') or {}
    unavailable = set(busy) | set(_world(mem).get('general_location_unknown') or ())
    # ``_known_residents`` covers a castle whose full-page read aged out of
    # ``garrison`` but still holds partial-resident evidence — the same pool
    # ``_interim_source`` counts. Treating that row as empty froze the only
    # spare castle out of every donation (docich#4642 follow-up: the home
    # roster read at tick ~31892 vanished by ~32951 and no move was minted).
    free = {c: [g for g in _sender_residents(mem, garrison, c) or ()
                if g not in unavailable] for c in plan}
    sole = len(plan) == 1
    claimed = set(taken) | set(heading)
    donated = {}
    out = []
    # The thinnest castle first: a castle holding one defender loses it (and
    # the castle) to the first enemy stack (g1163 chapter 8 2026-11-09 21:33:
    # ながはま held only アテナ when キッシュ attacked). Distance only breaks
    # ties between equal deficits.
    def _deficit(castle):
        return plan[castle][1] - len(set(free.get(castle) or ()))

    for target in sorted(plan, key=lambda c: (-_deficit(c), plan[c][0], c)):
        if len(out) >= GARRISON_ROTATION_LIMIT:
            break
        distance, want, _floor = plan[target]
        if target in claimed or routes.unread_dispatches(mem, target):
            continue
        # An unread garrison (no row at all) still gets a second defender: the
        # castle that fell last (g1163 2026-11-09 19:49 フィロメラ) had a
        # defender fighting while the bookkeeping held no row, so "unread" is
        # exactly the state that loses castles. The arrival also reads the
        # list, so the next pass knows what is really there.
        if len(set(free[target])) >= want:
            continue
        donors = []
        for source in sorted(plan, key=lambda c: (-plan[c][0],
                                                  _distance(chapter, c, target), c)):
            if source == target:
                continue
            source_distance, _source_want, source_floor = plan[source]
            # 送出元の残留数は全城で実行ゲートと同じ source_keep に揃える。
            source_floor = max(source_floor, routes.source_keep(mem, source))
            if source_distance <= distance or not routes.allowed(mem, source, target):
                continue
            # One donor may staff several targets in the same plan (docich#4642:
            # the single-donation rule let one spare castle send at most one
            # general a month, so every frontier castle stayed at one defender
            # and no attack source ever opened). Generals already committed to
            # another target this plan are subtracted before the floor check.
            sent = donated.get(source) or set()
            available = [g for g in free[source] if g not in sent]
            # Even a rear-castle floor of zero cannot override the actual
            # game's minimum two-general requirement for a departure. A
            # castle whose list was never read at all cannot be counted.
            if (_sender_residents(mem, garrison, source) is None
                    or len(set(available)) < 2
                    or len(available) - 1 < source_floor):
                continue
            spares = [g for g in _spares(available) if g != NAME]
            if not spares:
                continue
            general = sorted(spares, key=lambda g: _defense_score(mem, g),
                             reverse=True)[0]
            # A castle already above its own target donates first; rear
            # castles may thin down to one, but never dispatch their last.
            surplus = 1 if len(available) > _source_want else 0
            donors.append((surplus, source_distance,
                           -_distance(chapter, source, target), source, general))
        if not donors:
            continue
        _, _, _, source, general = max(donors)
        out.append({'general': general, 'target': target, 'cards': [],
                    'source': source, 'after': None, 'purpose': 'move',
                    'garrison_rotate': True,
                    'note': f'暫定: 敵城に近い{target}を厚くするため{_general_label(general)}を{source}から移動'})
        donated.setdefault(source, set()).add(general)
        claimed.add(target)
    if surplus_push:
        out.extend(_surplus_pushes(mem, owned, plan, free, donated, claimed))
    return out


INTERIM_CARDS = ('イッテツーン', 'イッテツーン')

def _strong_stock_kit(mem, stock, general=None):
    """docich#4895: spare strong cards for the interim opener, use order first.

    クースカン・ミックミーが潤沢にあるのに暫定攻撃注文が弱い再挑戦用開幕札
    (イッテツーンx2) のまま終盤の敵将軍に押し負けた。実在庫が余裕を持つ
    切り札で開幕札を組み替える: ``CARRY_PRIORITY_CARDS`` の携行優先順に各1枚
    ずつ取り、残り携行枠は同順の逆からID合計48未満に収まる限り重ねる。
    ボス専用札は通常戦へ回さず、卵なし将軍限定の札は ``card_carry_allowed``
    を満たす場合だけ使う。未完了のボス注文が必要とする枚数は残し
    (``boss_kit``、g825)、携行ID合計は敵卵の閾値48未満を守る。
    """
    from .boss_cards import boss_kit
    from .kit import CARRY_SLOTS
    kit = boss_kit(mem)
    need = kit[1] if kit else {}
    priority = tuple(name for name in reference.CARRY_PRIORITY_CARDS
                     if name not in reference.BOSS_ONLY_CARDS
                     and reference.card_carry_allowed(name, general))
    spare = {name: stock[name] - int(need.get(name) or 0)
             for name in priority if type(stock.get(name)) is int}
    ids, limit = reference.ALL_CARD_IDS, reference.ENEMY_EGG_CARD_ID_SUM
    cards, total = [], 0
    for name in priority:
        if (len(cards) < CARRY_SLOTS and spare.get(name, 0) > cards.count(name)
                and total + ids.get(name, limit) < limit):
            cards.append(name)
            total += ids[name]
    for name in reversed(priority):
        while (len(cards) < CARRY_SLOTS and spare.get(name, 0) > cards.count(name)
               and total + ids.get(name, limit) < limit):
            cards.append(name)
            total += ids[name]
    # The opener is replaced only when every weak copy becomes a strong card.
    return cards if len(cards) >= len(INTERIM_CARDS) else None


def _stock_cards(mem, wanted, *, general=None):
    '''docich#4685 + #4895: carry cards the country actually holds; the
    interim opener upgrades to spare strong cards when they are abundant.

    The planned cards were dropped at the list when out of stock, so an
    attack could march with an empty kit: ch2 2026-11-19 sent 37/38 HP
    generals at アウスパジア (enemy HP 85) twice while ノリウツール 21 and
    バグストーム 25 sat in stock, and both waves retreated. Keep the
    wanted cards that are in stock, else carry the best-stocked ones.

    A ``None`` wanted is the generic interim opener (イッテツーンx2, the same
    kit a lost melee's retry carries): #4895 lost to the late enemy generals
    on it while クースカン・ミックミー sat abundant in stock, so it upgrades
    to ``_strong_stock_kit``. A pinned chart card list never upgrades, even
    when it happens to name the identical イッテツーンx2.
    '''
    generic = wanted is None
    wanted = list(INTERIM_CARDS) if generic else list(wanted)
    stock = mem.get('card_stock') or {}
    if not isinstance(stock, dict) or not stock:
        # Unread stock is not evidence of an empty one, but the static
        # eggless-only carry rule is known without a stock read.
        return [card for card in wanted if reference.card_carry_allowed(card, general)]
    if generic:
        strong = _strong_stock_kit(mem, stock, general=general)
        if strong is not None:
            return strong
    # One planned copy per measured copy: planning イッテツーンx2 on a stock
    # of 1 stalled the list on the second, never-held copy before the drop.
    held = []
    for card in wanted:
        if (type(stock.get(card)) is int and stock[card] > held.count(card)
                and reference.card_carry_allowed(card, general)):
            held.append(card)
    if held:
        return held
    # Generic fallback must not consume cards reserved for a pending boss kit.
    # The strong opener above already subtracts those copies; apply the same
    # constraint when no wanted card is held and we rank the remaining stock.
    # Boss-only cards are never ordinary fallback stock, however abundant.
    if generic:
        from .boss_cards import boss_kit
        kit = boss_kit(mem)
        reserved = kit[1] if kit else {}
    else:
        reserved = {}
    from .kit import _fallback_card_key
    ranked = sorted(((n, q) for n, q in stock.items()
                     if type(q) is int and q > int(reserved.get(n) or 0)
                     and isinstance(n, str) and n not in reference.BOSS_ONLY_CARDS
                     and n not in reference.AUTO_CARRY_EXCLUDED_CARDS
                     and reference.card_carry_allowed(n, general)),
                    key=lambda row: _fallback_card_key(mem, row))
    return [n for n, _ in ranked[:2]]
   # same opener as a lost melee's retry


def _boss_stock_cards(mem, wanted=None, *, general=None, reserve=None):
    """Choose stocked boss-carry cards in the unified priority order."""
    from .kit import CARRY_SLOTS

    stock = mem.get('card_stock')
    if not isinstance(stock, dict) or not stock:
        return _stock_cards(mem, wanted, general=general)
    reserved = reserve or {}
    avail = {
        name: count - int(reserved.get(name) or 0)
        for name, count in stock.items()
        if isinstance(name, str) and type(count) is int
        and count - int(reserved.get(name) or 0) > 0
    }
    if not avail:
        return [] if reserved else _stock_cards(mem, wanted, general=general)

    chosen = reference.boss_carry_priority_cards(avail, general, slots=CARRY_SLOTS)
    if chosen:
        return chosen
    return [] if reserved else _stock_cards(mem, wanted, general=general)

# Generals the hub's latest complete roster must show before the hero joins
# it: a confirmed staffed hub, so he is never dropped into an unmeasured one.
HERO_HUB_MOVE_MIN = 1


def _hero_hub_move_pending(mem):
    """A live stored/interim order already carries the hero's hub move.

    Only orders the executor can still run count: a hero order whose step
    already settled (``failed``/``done``) in the stored plan was refused or
    finished without the hero marching, so treating its row as pending
    held the month's move as ``計画競合`` forever (ch12 19-4 production:
    ``planned: true, skipped: [計画競合]`` with no hero sortie). The
    settled row must not spend the month; the planned-mark sync in
    ``_hero_hub_move`` then re-plans the move in the same month.
    """
    live = (None, 'pending', 'launched', 'launched_unconfirmed')
    status = _plan_region(mem).get('orders') or {}
    plan = (_plan_region(mem).get('chart_plan') or {}).get('orders') or ()
    if any(isinstance(o, dict) and o.get('hero_hub_move') is True
           and status.get(o.get('step')) in live for o in plan):
        return True
    chapter = mem.get('chapter') or 0
    hub = chart.hero_hub(chapter)
    if any(isinstance(o, dict) and o.get('general') == NAME
           and o.get('purpose') == 'move' and o.get('target') == hub
           and status.get(o.get('step')) in ('launched', 'launched_unconfirmed')
           for o in chart.orders(chapter)):
        return True
    interim = (mem.get('chart_adjust') or {}).get('interim_order')
    return (isinstance(interim, dict) and interim.get('hero_hub_move') is True
            and status.get(interim.get('step')) in live)


def _hero_hub_move_replan_due(mem):
    """Today's candidates carry the hero's hub move but no live plan does.

    A stored plan built before the move became due (the hub staffed after
    the build, or roster proof only arriving with v1984) keeps
    ``_off_chart_mechanical`` on its pending early return for its whole
    lifetime, and the situation-digest drop never fires while a long
    battle freezes gold/month/order states. The hero move then waits out
    the month inside a plan that never named it (ch12 19-4 production).
    Evaluating the candidates here — the same evaluation the rebuild
    repeats — and dropping the pending plan when they carry the move lets
    the rebuild issue it this month. One forced drop per month bounds the
    thrash if adoption keeps refusing the row.
    """
    if _hero_hub_move_pending(mem):
        return False
    month = mem.get('month')
    if month is not None and mem.get('hero_hub_replan_month') == month:
        return False
    try:
        candidates = interim_candidates(mem)
    except Exception:
        return False
    if not any(isinstance(order, dict) and order.get('hero_hub_move') is True
               and order.get('general') == NAME
               for order in (candidates or {}).values()):
        return False
    if month is not None:
        mem['hero_hub_replan_month'] = month
    return True


def _note_hero_hub_move(mem):
    """The month's hero-hub move is now planned: no second one this month.

    Only the issuance paths (an adopted/interim order, or a stored row that
    regained the flag) mark this; ``interim_candidates`` is also evaluated
    just to test whether any candidate exists, and that read must not spend
    the month's move before a real plan can carry it.
    """
    book = mem.get('hero_hub_move_eval')
    if not isinstance(book, dict):
        book = mem['hero_hub_move_eval'] = {}
    if book.get('month') != mem.get('month'):
        book.clear()
        book.update({'month': mem.get('month'), 'planned': False, 'skipped': []})
    book['planned'] = True
    # The hero's move is monthly bookkeeping only. It must not spend the
    # promoted reinforcement slot: a nearby general can still lead the plan
    # while the hero's own longer move waits behind that launch (#4547).


def _hero_hub_move(mem, owned, garrison, busy, hub, home, existing_moves=()):
    """The once-a-month order that carries the hero to the chapter's hub.

    Owner 2026-11-18 02:4x: recruits join the hero's castle, so the army
    gathers at the hub only once he stands there. docich#4546 (g1190 62-9):
    タタール was retaken and held six generals while どうし stayed home and
    the held decision left no trace — only gather orders ever started.

    Source and hub evidence uses the latest proven residents: a complete
    roster when one is recorded, otherwise the page lower bound
    (``garrison_partial`` via ``_partial_residents``). A crowded home castle
    (ch12 production: 27 generals at アルマムーン) is never read complete
    between monthly scans, so requiring a complete roster held the move for
    whole months while the page already proved the hero stands there and
    enough defenders remain (partial unreadability is still held below as
    ``partial 名簿``). The month's ``planned`` mark is likewise re-synced
    against reality: if the plan that carried the move was dropped before
    it ran, no order or sortie evidences it any more and the month must not
    stay spent on a plan that no longer exists. Every held evaluation is
    recorded once a month as ``hero_hub_move_skipped``: ``partial 名簿``
    when the latest rosters cannot prove the preconditions (the hero's
    source castle or a staffed hub), ``計画競合`` when the month already
    planned the move or the hero is marching.
    """
    if hub not in owned:
        return None
    book = mem.get('hero_hub_move_eval')
    if not isinstance(book, dict):
        book = mem['hero_hub_move_eval'] = {}
    if book.get('month') != mem.get('month'):
        book.clear()
        book.update({'month': mem.get('month'), 'planned': False, 'skipped': []})
    skipped_list = book.setdefault('skipped', [])
    if not isinstance(skipped_list, list):
        skipped_list = book['skipped'] = []

    def hold(skip_reason, detail, **observed):
        if skip_reason not in skipped_list:
            skipped_list.append(skip_reason)
            _record(mem, 'hero_hub_move_skipped', chart_step=None,
                    skip_reason=skip_reason,
                    observed_metric={'month': mem.get('month'), 'hub': hub, **observed},
                    reason=detail)
        return None

    def proven_roster(castle):
        """Residents the latest evidence proves stand in ``castle``.

        The complete roster when recorded; otherwise the page lower bound
        (names a full page proved are there, stale elsewhere-placed names
        dropped). Presence and minimum counts from a page are sound: what
        a page cannot prove is who else stands beyond it, which only makes
        the keep count a lower bound, never an overstatement.
        """
        roster = garrison.get(castle)
        if isinstance(roster, (list, tuple)):
            return roster
        return _partial_residents(mem, castle)

    hub_roster = proven_roster(hub)
    if hub_roster is not None and NAME in hub_roster:
        return None            # the latest evidence already places him at the hub

    source = None
    source_roster = None
    home_roster = proven_roster(home)
    if home_roster is not None and NAME in home_roster:
        source, source_roster = home, home_roster
    else:
        # Chapters 1/2 often send the hero out on the chart itself. Once his
        # hub is ours, any proven roster may prove the transfer source.
        for castle in sorted(owned):
            if castle in (home, hub):
                continue
            roster = proven_roster(castle)
            if roster is not None and NAME in roster:
                source, source_roster = castle, roster
                break
    if source is None:
        unknown = set(_world(mem).get('general_location_unknown') or ())
        unproven = NAME in unknown or any(
            castle != hub and proven_roster(castle) is None for castle in owned)
        if unproven:
            return hold('partial 名簿',
                        '直近の名簿で主人公の在城を確認できないため主人公のハブ移動を保留する',
                        castle=home)
        return None        # every owned castle's proven roster places him outside them

    unavailable = set(busy) | set(_world(mem).get('general_location_unknown') or ())
    if NAME in busy:
        return hold('計画競合', '主人公が他の指示で行軍中のため主人公のハブ移動を保留する')
    available = set(source_roster) - unavailable
    target_hop = routes.transfer_hop(mem, source, hub, owned)
    chapter = mem.get('chapter') or 0
    sequence_move = (chapter in routes.HERO_GUARD_CHAPTERS
                     and source == home and target_hop == hub)
    sequence_state = (routes.hero_hub_sequence(mem, owned)
                      if sequence_move else {'confirmed': [], 'pending': [],
                                             'confirmed_count': 0})
    confirmed_count = len(set(sequence_state.get('confirmed') or ()))
    # 残留数は章ごとの source_keep（主人公在城/不明の本城は3、それ以外は基本1）。
    # 本城→ハブシーケンスでは、発進済み護衛が空けた人数を足し合わせて
    # 「本城有効 + 発進確認済み護衛 >= 4」を継続条件にする。
    effective_available = len(available) + (confirmed_count if sequence_move else 0)
    if effective_available <= _hero_move_source_keep(mem, source):
        return hold('守備不足',
                    '移動元に残すべき将軍を残せないため主人公のハブ移動を保留する',
                    source=source, available=len(available),
                    confirmed_escorts=confirmed_count)

    sequence_escort_possible = False
    if sequence_move:
        sequence_need, escort_pool = _sequence_escort_supply(
            mem, [g for g in source_roster if g not in unavailable], sequence_state)
        sequence_escort_possible = len(escort_pool) >= sequence_need
        if not sequence_escort_possible:
            return hold('護衛不足',
                        '本城からハブへ先行させる護衛2名を構成できないため主人公のハブ移動を保留する',
                        source=source, available=len(available),
                        confirmed_escorts=confirmed_count,
                        escort_pool=len(escort_pool), escort_need=sequence_need)
    guard_free = chart.guard_free(mem.get('chapter'))
    escort_test = _escort_backup_qualified if sequence_move else _escort_qualified
    planned_escort = any(
        isinstance(order, dict) and order.get('target') == hub
        and order.get('purpose') in (None, 'move')
        and escort_test(mem, order.get('general'))
        for order in (existing_moves or ()))
    heading_escort = _qualified_heading_count(mem, hub) > 0
    escort_cover = guard_free or planned_escort or heading_escort or sequence_escort_possible
    if ((hub_roster is None and (sequence_move or not escort_cover))
            or (hub_roster is not None and len(set(hub_roster)) < HERO_HUB_MOVE_MIN
                and not escort_cover)):
        return hold('partial 名簿',
                    f'ハブの駐留将軍を直近の名簿で{HERO_HUB_MOVE_MIN}人以上確認できないため'
                    '主人公のハブ移動を保留する',
                    hub_count=len(set(hub_roster)) if hub_roster is not None else None)
    if target_hop is None:
        return hold('経路不可',
                    '自城の経路でハブへ向かう移動を計画できないため主人公のハブ移動を保留する',
                    source=source)
    pending_move = _hero_hub_move_pending(mem)
    if book.get('planned') and not pending_move:
        # The issuance mark outlived its plan: the stored plan was dropped
        # (stale rebuild / situation change) before the move ran, and no
        # hero sortie evidences it either. A month spent on a plan that no
        # longer exists must not block the move for the rest of the month.
        hero_sortie = any(
            isinstance(s, dict) and s.get('general') == NAME
            and routes._reserved_move_target(mem, step, s) == hub
            for step, s in (_sorties(mem) or {}).items())
        if not hero_sortie:
            book['planned'] = False
    if book.get('planned') or pending_move:
        return hold('計画競合', '当月の主人公ハブ移動が既に計画されているため再計画しない')
    note = f"暫定: 主人公を{hub}へ移して将軍募集の拠点にする"
    if target_hop != hub:
        note = f"暫定: 主人公を{hub}へ向かわせるため{target_hop}へ移す"
    return {'general': NAME, 'target': target_hop, 'cards': [], 'source': source,
            'after': None, 'purpose': 'move', 'hero_hub_move': True, 'hub_first': True,
            'note': note}


ARMY_FLOOR = 20   # docich#4681: below this the army refills before attacking
# Owner 2026-12-16: the cash-starved opening chapters must keep taking the
# nearby weak castles instead of stopping every attack below twenty soldiers.
EARLY_ARMY_FLOOR = 12


def army_floor(mem):
    """Measured army size below which ordinary attacks stop this chapter."""
    chapter = mem.get('chapter') if isinstance(mem, dict) else None
    return EARLY_ARMY_FLOOR if chapter in (1, 2) else ARMY_FLOOR


def _army_below_floor(mem):
    '''docich#4681: is the country's measured army too thin to attack?

    ch2 famine 2026-11-19: soldiers 2 with gold 0, three early sorties and
    then アルマムーン plus one castle left. An attack spends the army that
    keeps the castles, so below the refill floor (economy.LOW_ARMY, 20) the
    planner offers retakes and moves only.
    '''
    count = mem.get('soldiers_seen')
    if type(count) is not int:
        return False
    return count < army_floor(mem)

def interim_candidates(mem, allow_sole=False) -> dict:
    """Deterministic off-chart sorties while a chart is pending.

    Retake castles we lost, then staff owned castles last seen empty (the home
    castle first) with a spare general from a castle that keeps somebody,
    then attack every other uncaptured non-boss castle (chart targets first).
    Moves come before attacks because the first candidate is also the
    fallback: listed last they never ran (g403-g407), while undefended
    castles fell without a battle and g407 left the home castle empty.
    Sources and generals come from measured general lists when known
    (``garrison``), so an idle general at any castle is used instead of only
    the chart's general. Attacks carry cards (INTERIM_CARDS). Only candidates
    passing ``chart_adjust.startable`` are returned, and the first one is the
    order that runs; no model chooses among them.
    """
    chapter = mem.get('chapter') or 0
    castles = chart.castles(chapter)
    home = chart.home_castle(chapter)
    owned = _owned(mem) & set(castles)
    busy, _ = _en_route(mem)
    heading = _reserved_targets(mem)
    # オーナー 2026-12-15（第12話）: 主人公がハブに居る間は、本城の余剰を全員
    # ハブへ移す移動を計画の先頭に置き、本城の名簿は他の注文に使わない。
    hub_gather, hub_reserved = _ch12_home_hub_gather(mem, owned, busy, heading)
    # 本城が3名以下のときは、ハブから届かない空の自城（ワフェルダ）へ本城経由で
    # 送る（オーナー 2026-12-15 選択肢1）。集結中は集結側の補充が埋める。
    home_relay = [] if hub_gather else _ch12_relay_via_home(mem, owned, busy, heading)
    chart_orders = {}
    for order in chart.orders(chapter):
        chart_orders.setdefault(order['target'], order)
    # A road chapter runs without chart orders, but its encoded chart still
    # says which cards each castle wants (chapter 9's soldiers have HP100).
    card_orders = {}
    if chart.corridor(chapter):
        for order in chart.all_orders(chapter):
            card_orders.setdefault(order['target'], order)
    lost = [c for c in mem.get('lost') or () if c in castles]
    # Owner 2026-11-02: a lost castle that gates the boss path must come back
    # before unrelated retakes — otherwise the bot keeps re-taking minor
    # castles while the boss chain's `after` preconditions can never fire
    # (g1097: 5-C4 バスカビル→プトレマイス対チキータ waited on captured
    # バスカビル while interim orders took アイアイエー/ボッサール/ジュメルズ).
    # The boss order (5-B1 プトレマイス→ボス) is gated out of ``orders()``, so
    # the path is walked on ``all_orders``: seed from its boss targets, then
    # back through each boss-path order's source (ボス ← プトレマイス ←
    # バスカビル ← アイアイエー).
    mechanical = not chart.speedrun_enabled(chapter)
    all_orders = chart.all_orders(chapter)
    boss_path = {o.get('target') for o in all_orders
                 if chart.is_boss_castle(o.get('target'))}
    while True:
        grow = {o.get('source') for o in all_orders
                if o.get('target') in boss_path and o.get('source') not in boss_path}
        if not grow:
            break
        boss_path |= grow
    if mechanical:
        # No chart chain: the boss assault waits for every other castle.
        boss_path = {c for c in castles if not chart.is_boss_castle(c)} | {chart.boss_castle(chapter)}
    boss_gate = {after[1] for order in all_orders
                 if order.get('target') in boss_path
                 for after in (order.get('after'),)
                 if isinstance(after, (list, tuple)) and len(after) == 2
                 and after[0] == 'captured' and after[1] in lost}
    gateway = chart.gateway(chapter)
    hub = gateway['hub'] if gateway else None
    if mechanical:
        # No chart chain to gate on: the home castle first, then nearest an owned castle.
        lost.sort(key=lambda c: (c != home,
                                 c != hub,
                                 min((_distance(chapter, o, c) for o in owned), default=0), c))
    else:
        # home first, then the boss gate, then the chapter's shared hub: while
        # the hub is the enemy's, the far half is unreachable (g1190
        # 2026-11-17: タタール lost and four more castles followed).
        lost.sort(key=lambda c: (c != home, c not in boss_gate, c != hub))
    targets = [c for c in (*lost, *chart_orders, *castles)
               if c in castles and c not in owned and not chart.is_boss_castle(c)]
    targets = list(dict.fromkeys(targets))
    if chapter == 4:
        # owner 2026-11-28: 第4話は最初からボス城が出現しているので、敵城を攻める
        # 必要はない。アルマムーンからボスへ行くための経由城（アルカ/ネクスドリア/
        # フヌイヌム/ミヒラギアン）を確保すればよく、それ以外の敵城は攻めない。
        # owner 2026-12-16: ハブ候補のミヒラギアン/マラコビアも最優先で確保する。
        # 失った城の奪還は残す（経由城やハブを落とされた場合に必要）。
        bridges = set(chart.boss_bridge_sources(4)) | set(chart.hero_hub_candidates(4))
        lost_set = set(lost)
        targets = [c for c in targets if c in bridges or c in lost_set]
    if mechanical:
        # Owner 2026-11-02 (スピードランチャート廃止): lost castles first (home,
        # then the rest), then the others nearest an owned castle first.
        # Owner 2026-12-16: chapters 1-2 first take the chart's initial
        # cardless castles. Their early army is thin, so distant strongholds
        # must not consume it before the close weak castles become tax income.
        priority_orders = chart.orders(chapter) or chart.all_orders(chapter)
        initial_weak = {o.get('target') for o in priority_orders
                        if o.get('after') is None and not o.get('cards')}
        hard_targets = {row.get('target') for row in mem.get('sortie_history') or ()
                        if isinstance(row, dict)
                        and row.get('outcome') in ('lost', 'retreated')}

        def _interim_target_key(c):
            distance = min((_distance(chapter, o, c) for o in owned), default=0)
            if chapter in (1, 2):
                return (c not in initial_weak, distance, c in hard_targets, c)
            return (distance, c)

        rest = sorted((c for c in targets if c not in lost), key=_interim_target_key)
        targets = [*(c for c in targets if c in lost), *rest]
    if chart.corridor(chapter):
        # A single-road chapter (owner 2026-11-09, chapter 9): only the next
        # castle on the road can be attacked; the others are unreachable
        # (impassable terrain) or would be marched at across owned castles.
        # A lost castle in the middle of the road is the next one again.
        road_next = chart.corridor_next(chapter, owned)
        targets = [c for c in targets if c == road_next]
    gate = chart.gateway(chapter)
    if gate and gate['hub'] not in owned:
        # The hub separates two halves of the map (owner 2026-11-17, chapter
        # 11): while it is the enemy's, nothing beyond it can be reached, so a
        # sortie there just walks back. Keep the army on the hub and the front.
        targets = [c for c in targets if c not in gate['back']]
    # Owner 2026-11-02 (ボス城へ余剰兵力を連続投入): while the boss chain is
    # held and the boss unbeaten, send every spare general at it in successive
    # waves — the charted single sortie is not the only assault. The in-flight
    # guard below exempts this target (owner 2026-11-04) so a wave can follow
    # the previous one without waiting out SORTIE_BUSY_TICKS.
    boss = chart.boss_castle(chapter)
    blocking = {c for c in boss_path - {boss} if c not in owned and c != home}
    chain_held = not blocking
    # Owner 2026-11-04: a castle whose retake keeps failing to launch must
    # not hold the boss waves forever (g1133 17:48-18:50, クロチェット).
    retakes_stalled = (not chain_held) and _retakes_stalled(mem, blocking)
    # #4922/#6698: once a late-chapter boss castle has spawned (all castles
    # held, or its cell measured), a recapture must not stop the boss waves
    # again. Evaluate the latch even while the chain is currently held;
    # otherwise the first loss before a short-circuited evaluation would be
    # indistinguishable from a boss that never spawned.
    spawned_open = _spawned_boss_open(mem)
    boss_open = bool(boss in castles and boss_path
                     and (chain_held or retakes_stalled or spawned_open)
                     and not (mem.get('boss_victories') or {}))
    if boss_open:
        routes.staging_arm(mem)
        routes.staging_update(mem)
    if boss_open:
        # Owner 2026-11-21: そもそもボス攻撃を最優先に. The boss used to sit
        # last in the candidate list, so every retake/staffing order ran first
        # and the boss waves only started once the rest was done. Put the boss
        # first so the wave goes out even while other targets remain.
        targets = [boss, *targets]
    # An interim sortie that has already gone out (launched/en route) must not be
    # re-issued while it is still in flight: otherwise the same target would be
    # attacked twice and the candidate list would never advance. Only recent
    # sortie receipts count; a launched order or a lost sortie never observed
    # to arrive must not hold its target forever (launched/launched_orders are
    # never pruned).
    now = int(mem.get('tick') or 0)
    inflight = {}
    for step, sortie in _sorties(mem).items():
        if (isinstance(step, str) and step.startswith(chart_adjust.INTERIM_PREFIX)
                and isinstance(sortie, dict)
                and sortie.get('status') in ('en_route', 'launched_unconfirmed', 'launched', 'pending')
                and sortie.get('target') is not None and sortie.get('tick') is not None
                and 0 <= now - int(sortie['tick']) < SORTIE_BUSY_TICKS):
            inflight[sortie['target']] = inflight.get(sortie['target'], 0) + 1
    # Owner 2026-11-04: the boss is the one target that keeps taking waves
    # while a sortie to it is still in flight (the 2026-11-02 design above).
    # Every other target keeps the one-expedition rule.
    # Chapter 9's road castle likewise (owner 2026-11-11), up to
    # SQUAD sorties at once (#3944).
    # Owner 2026-11-28: a normal target now keeps taking waves too, up to
    # RETAKE_WAVE_CONCURRENT_LIMIT in flight — the same cap orders.py's
    # ``_retake_reserved`` enforces, so the planner and the gate agree and a
    # minted wave is never held by the gate it just passed (#3944 pattern).
    targets = [c for c in targets
               if inflight.get(c, 0) < RETAKE_WAVE_CONCURRENT_LIMIT
               or _boss_wave_open(mem, c) or _corridor_wave_open(mem, c)]
    # One recent expedition per target. Unobserved old arrivals stop reserving
    # after SORTIE_BUSY_TICKS; they must not empty every castle in the meantime.
    heading_counts = _reserved_target_counts(mem)
    targets = [c for c in targets
               if heading_counts.get(c, 0) < RETAKE_WAVE_CONCURRENT_LIMIT
               or _boss_wave_open(mem, c) or _corridor_wave_open(mem, c)]
    sorties = {'retake': [], 'attack': []}
    # #3266: a concrete general chosen for one target is already unavailable
    # to later targets in the same plan; otherwise every retake names the first spare.
    # 第12話でハブ集結中は、本城の名簿全員（集結で残す3名も）を予約済みにする。
    # 第11・12話で主人公の本城→ハブシーケンスを組める間は、護衛・主人公・
    # 待機1名を通常出撃へ使わない（移動候補の生成前の攻撃予約だけを防ぐ）。
    hero_sequence_reserved = _hero_sequence_attack_reservation(mem, owned, busy)
    planned_busy = (set(hub_reserved) | {o['general'] for o in home_relay}
                    | hero_sequence_reserved)
    # Booked before the boss waves take every spare the hub has.
    thin_moves = (_thin_garrison_moves(mem, owned, busy | planned_busy, heading)
                  if boss_open else [])
    planned_busy |= {o['general'] for o in thin_moves}
    planned_probe_sources = set()
    # Sources the stale-roster reread below picked: their order is a
    # read-only roster probe, so the deploy flow reads the list and backs out
    # instead of sending whoever it lists (the planner's eggless/HP filter
    # has not seen the fresh list yet).
    stale_reread_sources = set()

    def _boss_wave_pick(mem, owned, busy, allow_sole, prefer_not=(),
                        allow_probe=True, boss_target=None):
        """(source, general) of the next sendable spare for the boss.

        Owner 2026-11-05: strength does not decide the boss fight (half-ripe
        eggs make a weak general and a strong one remove about the same HP),
        so the pick spreads waves over castles that have not sent one yet
        instead of spending the strongest stack first. prefer_not holds the
        sources this plan already used.

        Within those equal sources the shortest march to the boss goes first.
        The old tie-break was the castle's name, which put アルマムーン (428
        cells) before the far closer オケアナ (203), so g1133 2026-11-06 only
        ever entered the boss castle from オケアナ while the 306-1015-cell
        marches were intercepted and camped on the road.
        """
        chapter = mem.get('chapter') or 0
        home = chart.home_castle(chapter)
        cells = chart.castles(chapter)
        # Owner 2026-11-15: with the whole road taken, only a march from the
        # last corridor castle reaches the moving boss (the cliffs stop every
        # other source), so the boss waves come from there and the rear
        # generals are gathered by the forward moves below instead.
        road = chart.corridor(chapter) or ()
        if road and chart.corridor_next(chapter, owned) is None:
            owned = [c for c in owned if c == road[-1]]
        # Owner 2026-11-24 (chapter 12): a wave from the home castle is absorbed
        # or camped on the way. While the staging gathers nothing leaves for the
        # boss; once the hero stands at the chart's boss source (12-B1, owner
        # 2026-12-11: ヘリオポリス) only it sends.
        stage_phase = routes.staging_phase(mem)
        if stage_phase == 'gathering':
            return None
        if stage_phase == 'ready':
            staging = chart.boss_staging(chapter)['castle']
            owned = [c for c in owned if c == staging]
        gate = chart.gateway(chapter)
        if gate:
            # Chapter 11's boss castle is across the same central divide as the
            # back half. A wave or roster probe from a front castle can open
            # the sortie menu, but the march then turns back at the impassable
            # terrain (#5342), so even evidence gathering must stay on the
            # reachable side.
            owned = [c for c in owned if c == gate['hub'] or c in gate['back']]
        if chapter in routes.BOSS_BLOCKED_SOURCES:
            # owner 2026-12-06: a chapter with measured impassable boss legs
            # never sends even a probe/wave from those sources. Chapter 1 in
            # particular must wait for the relay to スペンソニア instead of
            # falling back to アルマムーン/ナキューメラ/ジョンリギ.
            # Chapter 4 has no home fallback either: the four site legs are
            # judged individually, and unreachable diagonal pairs stay empty
            # until reinforcement reaches a legal outer castle.
            boss_target = boss_target or chart.boss_castle(chapter)
            owned = [c for c in owned if routes.allowed(mem, c, boss_target)]
        boss_xy = (cells.get(boss_target) if isinstance(boss_target, str) else None) or next(
            (xy for name, xy in cells.items() if chart.is_boss_castle(name)), None)
        garrison = _world(mem).get('garrison') or {}
        unknown = set(_world(mem).get('general_location_unknown') or ())
        unavailable = set(busy) | unknown | {NAME}
        if _hero_egg_broken(mem):
            unavailable |= {NAME}
        sole = len(owned) == 1
        # Non-free chapters keep one defender behind; guard-free chapters may
        # commit the measured singleton to the boss wave as well.
        need = chart.sender_min(chapter)
        # docich#3515: a blind/kept boss launch actively asks for one roster
        # read of its source castle. Mint that probe first so the read
        # settles the phantom (still-listed rolls the launch back) instead
        # of waiting for the arrival window. Only on the probe-allowed
        # call: one roster probe per plan, throttled per castle.
        if allow_probe:
            try:
                from ..state.regions import flow as _flow
                probes = _flow(mem).get('launch_probe') or {}
                due = mem.get('roster_read_due') or {}
                now = int(mem.get('tick') or 0)
                for c in sorted(due):
                    if c not in owned or c in prefer_not or routes.roster_fresh(mem, c):
                        continue
                    waiting = any((p.get('source') == c and (p.get('blind') or p.get('kept')))
                                  for p in probes.values())
                    if not waiting:
                        continue
                    asked = (mem.get('arrival_probe_tick') or {}).get(c)
                    if type(asked) is int and 0 <= now - asked < routes.PROBE_INTERVAL:
                        continue
                    return c, MOVE_ANY_GENERAL
            except Exception:
                pass
        choices = []
        for c in owned:
            # ``next_order`` subtracts location-unknown generals before the
            # two-defender pre-flight check. Use the same measured defenders
            # here; otherwise the planner mints a boss wave that is vetoed on
            # every map frame and the identical mechanical rebuild repeats it.
            free = [g for g in _known_residents(mem, garrison, c) or ()
                    if g not in busy and g not in unknown]
            free_count = (len(set(free))
                          + _hero_sequence_count_credit(mem, c, hero_sequence_reserved))
            if free_count <= routes.source_keep(mem, c):
                continue
            spare = _spares(free, {NAME} if _hero_egg_broken(mem) else (), sole)
            for index, g in enumerate(spare):
                if g != MOVE_ANY_GENERAL and g not in unavailable:
                    if _boss_companion_unfit(mem, g):
                        continue          # a measured spent egg cannot fight
                    xy = cells.get(c)
                    distance = (round(((xy[0] - boss_xy[0]) ** 2
                                       + (xy[1] - boss_xy[1]) ** 2) ** 0.5)
                                if boss_xy and xy else 0)
                    dead = 1 if _current_hp(mem, g) == 0 else 0
                    # A general whose boss wave left the monster's HP unchanged
                    # is ranked behind one that has not been tried there.
                    hurtless = 1 if g in (mem.get('boss_no_damage') or ()) else 0
                    weak = _sortie_key(mem, g, weakest_first=True, index=index)
                    # Against ボイルド a usable egg outranks where it stands.
                    eggless = weak[0] if final_boss.egg_first(mem) else 0
                    choices.append((eggless, c in prefer_not, c == home, dead, hurtless,
                                    weak, distance, c, g))
        if choices:
            choices.sort()
            source, general = choices[0][-2:]
            return source, general
        # A roster can look large enough only because some entries are
        # location-unknown. The ordinary interim picker opens that source as
        # a bounded recheck; the boss wave needs the same recovery probe or it
        # either invents an unstartable wave (old behavior) or stops with no
        # evidence-gathering order at all.
        if allow_probe:
            boss = chart.boss_castle(chapter)
            rechecks = sorted(
                (c for c in owned if c not in prefer_not
                 and _source_location_recheck_due(mem, c)),
                key=lambda c: (c == home, _distance(chapter, c, boss), c))
            if rechecks:
                return rechecks[0], MOVE_ANY_GENERAL
        # #4869: when transfers have reached a front castle whose recorded
        # garrison is still stale (e.g., 1 known defender at イデ！ while a
        # whole wave arrived from イソ), choices stays empty (need=2) and the
        # unread-only probe below is skipped because garrison[c] is non-empty.
        # Probe any eligible owned castle with arrival_probe_due like
        # _interim_source does, so the arrived generals become visible and launch.
        if allow_probe:
            boss = chart.boss_castle(chapter)
            arrivals = sorted(
                (c for c in owned if c not in prefer_not
                 and routes.arrival_probe_due(mem, c, cooldown=True)),
                key=lambda c: (c == home, _distance(chapter, c, boss), c),
            )
            if arrivals:
                return arrivals[0], MOVE_ANY_GENERAL
        # docich#5077: every measured castle fails ``need`` while an unread
        # castle may hold the pair — g1190 ch1 9-10 held six one-general
        # fronts and a never-read アルマムーン, so no wave could ever be
        # minted and no probe was armed either (roster_read_due and
        # arrival_probe_due both require their own trigger). When at least
        # one roster is known (the all-unread case is handled below), read
        # one unread castle: the sortie menu opens its list and the next
        # plan sends the wave from it if a pair is there. The last probe's
        # start tick throttles re-issue while a read is still walking.
        if allow_probe and any(_known_residents(mem, garrison, c) for c in owned):
            now = int(mem.get('tick') or 0)
            asked = mem.get('arrival_probe_tick') or {}
            unread = sorted(
                (c for c in owned
                 if _known_residents(mem, garrison, c) is None and c not in prefer_not
                 and (type(asked.get(c)) is not int
                      or now - int(asked[c]) >= routes.PROBE_INTERVAL)),
                key=lambda c: (c == home, c))
            if unread:
                return unread[0], MOVE_ANY_GENERAL
        # A recruit drops the staging castle's list but leaves its last page,
        # which can be as short as the keep (g1754 2026-12-22 15:3x: three names
        # for a castle of ten). That lower bound is not "nobody to spare": read
        # the list. Only a read-only probe passes the hero's keep.
        if (allow_probe and stage_phase == 'ready' and owned and owned[0] not in prefer_not
                and not isinstance(garrison.get(owned[0]), list)):
            asked = (mem.get('arrival_probe_tick') or {}).get(owned[0])
            if (type(asked) is not int
                    or int(mem.get('tick') or 0) - asked >= routes.PROBE_INTERVAL):
                stale_reread_sources.add(owned[0])
                return owned[0], MOVE_ANY_GENERAL
        # A list read once long ago is not evidence that the castle still
        # lacks a pair. g1546 chapter 9 18-x: the corridor restricts boss
        # waves to イデ！, whose recorded list was ['どうし'] from tick 25938
        # (~14000 ticks earlier) while the generals walked there; none of the
        # probes above fires for a known-but-stale roster, so no boss wave was
        # ever minted. Reread the stalest such list, throttled like the
        # unread probe above. Only once the normal castles are all taken:
        # before that the attacks themselves keep the lists fresh.
        if allow_probe and boss_only_phase(mem):
            now = int(mem.get('tick') or 0)
            read_at = _world(mem).get('garrison_tick') or {}
            partial_at = _world(mem).get('garrison_partial_tick') or {}
            asked = mem.get('arrival_probe_tick') or {}
            stale = sorted(
                (c for c in owned
                 if c not in prefer_not
                 and not routes.roster_fresh(mem, c)
                 and _known_residents(mem, garrison, c) is not None
                 and type(read_at.get(c)) is int
                 and now - int(read_at[c]) >= STALE_ROSTER_PROBE_INTERVAL
                 and not (type(partial_at.get(c)) is int
                          and 0 <= now - int(partial_at[c]) < STALE_ROSTER_PROBE_INTERVAL)
                 and not (type(asked.get(c)) is int
                          and 0 <= now - int(asked[c]) < routes.PROBE_INTERVAL)),
                key=lambda c: (int(read_at[c]), c == home, c))
            if stale:
                stale_reread_sources.add(stale[0])
                return stale[0], MOVE_ANY_GENERAL
        # Owner 2026-11-05 (差分管理): when no castle knows a spare, read one
        # castle's list instead of idling. The sortie menu opens the roster
        # (general_list_scanned) and the deploy step then picks a measured
        # general, so this both refreshes the bookkeeping and sends the wave.
        # The oldest unread list goes first and the same castle is not probed
        # twice in one plan.
        # Probe at most one castle per plan, and only when the bookkeeping
        # knows nobody at all: a castle that is merely unread while other
        # generals are known is not worth a blind sortie.
        if allow_probe and not any(_known_residents(mem, garrison, c) for c in owned):
            for c in sorted((c for c in owned
                             if _known_residents(mem, garrison, c) is None and c not in prefer_not),
                            key=lambda c: (c == home, c)):
                return c, MOVE_ANY_GENERAL
        return None
    wave_target = None
    boss_card_reserve = Counter()
    planned_reserve = Counter()   # 通常キット (kit_policy) の計画済み控除 (同一計画内共有)
    for target in targets:
        picked = (_boss_wave_pick(mem, owned, busy | planned_busy, allow_sole,
                                  boss_target=target)
                  if chart.is_boss_castle(target) else
                  _interim_source(mem, target, chart_orders.get(target), owned,
                                  busy | planned_busy, allow_sole,
                                  sequence_reserved=hero_sequence_reserved))
        if picked is None:
            continue
        source, general = picked
        roster_probe = False
        if general == MOVE_ANY_GENERAL:
            # An unread source is evidence gathering; one probe per source is enough.
            if source in planned_probe_sources:
                continue
            planned_probe_sources.add(source)
            # docich#3515: a blind/kept boss launch's source is a read-only
            # roster probe: it opens the list and settles the phantom, then
            # backs out without sending. An unread-castle probe still sends.
            try:
                from ..state.regions import flow as _flow
                _probes = _flow(mem).get('launch_probe') or {}
                roster_probe = (source in (mem.get('roster_read_due') or {})
                                and any(p.get('source') == source and (p.get('blind') or p.get('kept'))
                                        for p in _probes.values()))
            except Exception:
                roster_probe = False
            if chart.is_boss_castle(target) and source in stale_reread_sources:
                roster_probe = True
            if roster_probe and roster_probe_blocked(mem, source):
                continue            # same-month roster_probe failure limit reached
        else:
            # Reserve only an actor measured in this source castle. Unread chart
            # actors are alternative future candidates, not simultaneous commitments.
            # docich#4967: a general picked from a PARTIAL roster
            # (garrison_partial) was not registered in planned_busy here, so
            # every retake in the plan named the same general and the later
            # castles stalled after the first sortie. Use the same resident
            # resolution the actor picker uses.
            present = _known_residents(mem, _world(mem).get('garrison') or {}, source) or ()
            if (general != MOVE_ANY_GENERAL and general != NAME and present
                    and general not in present):
                # docich#4712: the chart names the general that took this castle
                # when the chapter was mapped. By the boss stage that general
                # has often moved or been lost, and the order then waits
                # forever: ch6 20-x held オケアナ→ボス (エシャロット) while
                # オケアナ's list read ビーツ/ポセイドン/ゼウス. Re-pick a
                # measured actor from the same list; the strict boss checks in
                # the deploy flow stay untouched because the plan now names
                # somebody who is really there.
                free = [g for g in present if g not in planned_busy and g != NAME]
                if free:
                    general = _sortie_ordered(
                        mem, free, weakest_first=chart.is_boss_castle(target))[0]
                    present = tuple(present)
            if general in present:
                planned_busy.add(general)
        purpose = 'retake' if target in lost else 'attack'
        note = ((f"暫定: {source}の将軍一覧を読んでボス出撃の成立を確認する" if roster_probe
                 else f"暫定: {_general_label(general)}で奪われた{target}を奪還"
                 if purpose == 'retake'
                 else f"暫定: {_general_label(general)}で{target}を攻撃"))
        # Owner (2026-09-28): 切り札は持たせたほうが良い. The chart's cards for
        # this castle, else the retry opener (two イッテツーン). Cards out of
        # stock are dropped at the card list (card_drop), never waited for.
        base = chart_orders.get(target) or card_orders.get(target)
        wanted = list(base['cards']) if base and base.get('cards') else None
        # Boss waves carry the stock-aware fallback. A source/roster probe
        # is not a committed sortie and remains cardless.
        marker = {}
        if chart.is_boss_castle(target):
            if general == MOVE_ANY_GENERAL:
                cards = []
            else:
                # ボス注文は通常キットより優先する (owner 2026-11-21):
                # 通常注文分の planned_reserve は引かない。通常キット側が
                # boss_card_reserve を控除するため二重計画にはならない。
                cards = _boss_stock_cards(mem, wanted, general=general, reserve=boss_card_reserve)
                boss_card_reserve.update(cards)
        else:
            # 通常キット (owner 2026-12-14): チャート固定札が無く (wanted=None)、
            # 将軍が確定していて、在庫が既読の通常出撃だけ selector で編成し
            # marker を付ける。それ以外は現行 _stock_cards のまま (markerなし)。
            stock_now = mem.get('card_stock')
            if (wanted is None and general != MOVE_ANY_GENERAL and not roster_probe
                    and isinstance(stock_now, dict) and stock_now):
                from .kit import NORMAL_SORTIE_KIT_POLICY, select_normal_sortie_cards
                cards = select_normal_sortie_cards(
                    mem, {'general': general, 'target': target, 'source': source},
                    planned_reserve=planned_reserve + boss_card_reserve)
                planned_reserve.update(cards)
                marker = {'kit_policy': NORMAL_SORTIE_KIT_POLICY}
            else:
                cards = _stock_cards(mem, wanted, general=general)
        sorties[purpose].append({
            'general': general, 'target': target, 'cards': cards, 'source': source,
            'after': None, 'purpose': purpose, 'note': note, **marker,
            **({'stock_wanted_cards': list(wanted)} if wanted is not None and not cards else {}),
            **({'source_probe': True} if general == MOVE_ANY_GENERAL else {}),
            **({'roster_probe': True} if roster_probe else {})})
    # Owner 2026-11-05: keep throwing the known spares at the boss inside one
    # plan, from as many castles as possible. Strength does not matter (a
    # half-ripe egg removes about the same HP whoever carries it), so this
    # only stops when no castle can send; each castle keeps its hero guard.
    # Owner 2026-11-05: this runs before the staging/rotation moves, so a
    # castle with ten generals sends seven (hero + two guards stay), not
    # whoever the moves happen to leave.
    boss_wave_orders = []
    if boss in targets:
        wave_busy = busy | planned_busy
        used_sources = {o['source'] for o in sorties['attack']
                        if chart.is_boss_castle(o.get('target'))}
        extra = 0
        while True:
            more = _boss_wave_pick(
                mem, owned, wave_busy, allow_sole, prefer_not=used_sources,
                allow_probe=(extra == 0
                             and not any(o.get('source_probe') for o in sorties['attack'])),
                boss_target=boss)
            if more is None:
                break
            source2, general2 = more
            probe = general2 == MOVE_ANY_GENERAL
            roster_probe = False
            if probe:
                try:
                    from ..state.regions import flow as _flow
                    _probes = _flow(mem).get('launch_probe') or {}
                    roster_probe = (source2 in (mem.get('roster_read_due') or {})
                                    and any(p.get('source') == source2 and (p.get('blind') or p.get('kept'))
                                            for p in _probes.values()))
                except Exception:
                    roster_probe = False
                roster_probe = roster_probe or source2 in stale_reread_sources
            if probe and roster_probe and roster_probe_blocked(mem, source2):
                used_sources.add(source2)
                continue            # same-month roster_probe failure limit reached
            if probe:
                cards2 = []
            else:
                # ボス波も通常キットより優先する (上記)。フォールバック条件も従来どおり。
                cards2 = _boss_stock_cards(mem, None, general=general2, reserve=boss_card_reserve)
                boss_card_reserve.update(cards2)
            boss_wave_orders.append({
                'general': general2, 'target': boss,
                'cards': cards2, 'source': source2,
                'after': None, 'purpose': 'attack',
                'note': ((f'暫定: {source2}の将軍一覧を読んでボス出撃の成立を確認する' if roster_probe
                          else f'暫定: {source2}の将軍一覧を読んでボスへ送る' if probe
                          else f'暫定: {_general_label(general2)}でボスへ波状攻撃')),
                **({'source_probe': True} if probe else {}),
                **({'roster_probe': True} if roster_probe else {})})
            used_sources.add(source2)
            if not probe:
                wave_busy = wave_busy | {general2}
                planned_busy.add(general2)
            extra += 1
    # A castle that already committed a concrete boss wave must keep its
    # remaining non-hero defender out of optional staging. Read-only source
    # probes do not reserve a general and are deliberately excluded.
    boss_wave_sources = {
        order.get('source')
        for order in (*sorties['attack'], *sorties['retake'], *boss_wave_orders)
        if chart.is_boss_castle(order.get('target'))
        and not order.get('source_probe')
        and isinstance(order.get('source'), str)
    }
    # The hero-hub guard counts generals already on the road, not generals
    # only booked by this unfinished candidate list; deploy revalidates the
    # live roster before any later order can empty the source.
    march_busy = set(busy)
    # #3266: a general already committed to a sortie above is busy for the
    # staging/refill moves below as well — one plan must not book him twice.
    # 第11・12話の本城→ハブシーケンス予約は通常の移動でも使わせない。シーケンス
    # そのものを作る staging/hero 経路にだけ sequence_busy（予約解除側）を渡し、
    # 生成された護衛・主人公移動は実予約として busy へ戻す。
    busy = busy | planned_busy
    sequence_busy = busy - hero_sequence_reserved
    garrison = _world(mem).get('garrison') or {}
    moves = []
    stage_more = []
    gather_rest = []
    ch10_gather = _ch10_boss_gather_moves(mem, owned, garrison, busy)
    moves.extend(ch10_gather)
    busy = busy | {o['general'] for o in ch10_gather if isinstance(o.get('general'), str)}
    # Owner 2026-11-24 (chapter 12): the hero walks to the boss staging castle
    # and the other generals follow before any boss wave leaves.
    staging_moves = _staging_moves(
        mem, owned, garrison, sequence_busy,
        has_boss_wave=bool(boss_wave_orders
                           or any(chart.is_boss_castle(o.get('target'))
                                    for o in sorties['attack'])))
    moves.extend(staging_moves)
    busy = busy | {o['general'] for o in staging_moves if isinstance(o.get('general'), str)}
    # The army standing on the relay is the staged army: no other generator
    # (defence refill, front thickening) may pull it away again (e2e 2026-11-25:
    # ペコリーノ was sent from ディランダ to ファンゴル while the hero walked).
    busy = busy | _staged_army(mem, garrison)
    road_next = chart.corridor_next(chapter, owned) if chart.corridor(chapter) else None
    if road_next is not None:
        lead_moves, stage_more, staged = _corridor_forward_moves(mem, owned, garrison, busy, road_next)
        moves.extend(lead_moves)
        busy = busy | staged
    elif chart.corridor(chapter):
        # Owner 2026-11-15: with the whole road taken and the moving boss
        # present, every general gathers at the last corridor castle; only a
        # march that starts there reaches the boss (the cliffs stop the rest).
        # Reuse the corridor's one-hop forward moves with the last castle as
        # the front (road_next is None once every road castle is ours).
        road = chart.corridor(chapter) or ()
        gather = road[-1] if road else None
        if gather in owned:
            lead_moves, rest, staged = _corridor_forward_moves(
                mem, owned, garrison, busy, gather, nearest_first=True)
            moves.extend(lead_moves)
            if chapter == 9:
                # The rear generals are what the boss waves are waiting for:
                # their moves follow the waves, not the whole plan's tail.
                gather_rest = _filter_failed_move_legs(mem, rest)
            else:
                stage_more = rest
            busy = busy | staged
    elif chapter == 12 and routes.legs_constrained(chapter):
        # Owner 2026-12-14: 本城に10名以上が滞留する局面では「1 leg 1件/計画」では
        # 前線が sender_min=2 を満たせず攻撃が止まる。実測で在城が確認できる宛先に
        # 限り、見込み人数（実測+未確認転送+今計画の予約）が上限未満なら複数名を
        # まとめて押し出す。残る敵城へ allowed で攻撃できる宛先を優先し、同順位なら
        # 見込みの少ない宛先から埋める。未読(None)/空([])の宛先は従来どおり
        # heading・未読転送が無い場合に1件だけ許可する（#3037）。直行禁止 leg は
        # routes.path/allowed が従来どおり塞ぐ。選んだ将軍は busy に即時加え、
        # 同一将軍が複数の中継に重複予約されない（他章の中継も同じ修正を下で行う）。
        # 今計画で既に予約済みの移動（ボス集結の追従など）も見込みに数える。
        # 同じ城へ別生成器から二重に送り込んで上限を超えないため。
        planned_to = {}
        for _booked in moves:
            if isinstance(_booked.get('target'), str):
                planned_to[_booked['target']] = planned_to.get(_booked['target'], 0) + 1
        probe_donors = set()   # プローブは1城1計画1件まで（重複読み取りの浪費を防ぐ）
        relay_unknown = set(_world(mem).get('general_location_unknown') or ())

        def _ch12_projected(hop):
            standing = _sender_residents(mem, garrison, hop)
            if not standing:
                return None
            return (len(set(standing)) + routes.unconfirmed_move_count(mem, hop)
                    + planned_to.get(hop, 0))

        _attackable_cache = {}

        def _ch12_attackable(hop):
            if hop not in _attackable_cache:
                _attackable_cache[hop] = sum(1 for t in targets
                                             if routes.allowed(mem, hop, t))
            return _attackable_cache[hop]

        relay_count = 0
        while relay_count < CH12_RELAY_PER_PLAN_LIMIT:
            options = []
            for t_idx, target in enumerate(targets):
                for donor in sorted(owned):
                    route = routes.path(mem, donor, target, owned)
                    if not route or len(route) <= 2 or routes.allowed(mem, donor, target):
                        continue
                    if hub_gather and donor == home:
                        continue    # 本城の余剰はハブ集結に回す（中継・プローブを出さない）
                    hop = route[1]
                    proj = _ch12_projected(hop)
                    if proj is None:
                        if (hop in heading or routes.unread_dispatches(mem, hop)
                                or planned_to.get(hop, 0)):
                            continue
                    elif proj >= CH12_RELAY_TARGET_CAP:
                        continue
                    # 本城への後戻りは、donor が直接攻撃できる残敵が無いときに限る
                    # （前線の余剰を本城へ引き戻して波状要員を奪わない）。
                    if (hop == chart.home_castle(chapter)
                            and any(routes.allowed(mem, donor, t) for t in targets
                                    if not chart.is_boss_castle(t))):
                        continue
                    live = [g for g in _sender_residents(mem, garrison, donor) or ()
                            if g not in busy and g not in relay_unknown]
                    spares = [g for g in _spares(live) if g != NAME]
                    if boss_open and donor in boss_wave_sources and len(spares) < 2:
                        continue
                    probe = False
                    live_count = (len(set(live))
                                  + _hero_sequence_count_credit(mem, donor, hero_sequence_reserved))
                    if live_count > routes.source_keep(mem, donor) and spares:
                        kind = 0
                    elif (len(live) < chart.sender_min(chapter)
                            and routes.arrival_probe_due(mem, donor, cooldown=True)
                            and donor not in probe_donors):
                        kind = 1
                        probe = True
                    else:
                        continue
                    options.append(((-_ch12_attackable(hop),
                                      proj if proj is not None else CH12_RELAY_TARGET_CAP,
                                      len(route), kind, t_idx, donor, hop),
                                     donor, route, spares, probe, target))
            if not options:
                break
            _, donor, route, spares, probe, target = min(options, key=lambda v: v[0])
            hop = route[1]
            if probe:
                general = MOVE_ANY_GENERAL
                probe_donors.add(donor)
            else:
                general = _defense_move_pick(mem, donor, hop, spares) or spares[0]
                busy = busy | {general}
            planned_to[hop] = planned_to.get(hop, 0) + 1
            relay_count += 1
            moves.append({'general': general, 'source': donor, 'target': hop,
                          'cards': [], 'after': None, 'purpose': 'move',
                          'interim_relay': True,
                          **({'boss_relay': True} if chart.is_boss_castle(target) else {}),
                          'note': f'暫定: {target}への中継として{hop}へ移動',
                          **({'source_probe': True} if probe else {})})
    elif routes.legs_constrained(chapter):
        # Stage spare generals along chart legs rather than aiming a distant
        # enemy straight across a cliff. Every stage ends at an owned castle.
        # legs_constrained adds chapter 8 (#5981): its direct legs to
        # えど/しまばら/ひめじ are refused, so the surplus at あるまむーん
        # must relay through しらかわ/いちじょうだに/ながはま first.
        # Chapter 12 (owner 2026-12-11) likewise relays アルマムーン's spares
        # through ワフェルダ/ブラックランド toward バラタリア/ラグナグ/ファンゴル/ディランダ.
        seen_legs = set()
        for target in targets:
            options = []
            for donor in sorted(owned):
                # A crowded castle's list scrolls, so it may only hold a
                # full-page lower bound: those names still stand there.
                free = [g for g in _known_residents(mem, garrison, donor) or () if g not in busy
                        and g not in (_world(mem).get('general_location_unknown') or ())]
                # A staging move out of a castle with fewer than two generals
                # is only ever an arrival check. Wait until the transfer into
                # it has left the busy window: while it is still marching the
                # list cannot show the second general, and the move would be
                # planned against a one-general castle (g1153 2026-11-08
                # 13:30 moved from メガパタ while ヴィーナス was still walking).
                probe = routes.arrival_probe_due(mem, donor, cooldown=True)
                stage_min = chart.sender_min(chapter)
                spares = [g for g in _spares(free) if g != NAME]
                # Once the boss is open, a source that already sent a
                # concrete boss wave must not spend its last non-hero spare on
                # an optional staging move. Keep one defender at every source.
                if boss_open and donor in boss_wave_sources and len(spares) < 2:
                    continue
                enough = ((len(set(free))
                           + _hero_sequence_count_credit(mem, donor, hero_sequence_reserved))
                          > routes.source_keep(mem, donor))
                if not enough and not probe:
                    continue
                if enough and not spares:
                    continue
                route = routes.path(mem, donor, target, owned)
                # Chapters 1, 8 and 12 constrain only the measured impossible legs,
                # so a donor that can already march straight at the target needs
                # no relay; staging it backwards would steal a wave attacker.
                # Road chapters (3/9) only allow measured legs, so allowed() is
                # False for multi-hop pairs and their relays stay intact.
                # 本城への後戻りは、donor が直接攻撃できる残敵が無いときに限る
                # （第12話の中継と同じガード。g1659 第3話 2026-12-16: コラダインを
                # 取ったゼウスが次の目標への中継として本城へ引き戻され、コラダインは
                # 守備無しで落ちて奪還を繰り返した。コラダインからはイーピヨルへ
                # 直接行けるため、本城へ戻さず前線に留める）。
                if (route and len(route) > 2 and route[1] not in heading
                        and not (route[1] == home
                                 and any(routes.allowed(mem, donor, t) for t in targets
                                         if not chart.is_boss_castle(t)))
                        and not (routes.legs_constrained(chapter)
                                 and routes.allowed(mem, donor, target))):
                    # Keep donor-specific spares paired with the option; the
                    # shortest route may not belong to the last donor visited.
                    # 同距離なら実測の余剰がある donor を、到着確認プローブの donor
                    # より先に選ぶ（1名城の最後の守備将軍を中継に使わない）。
                    options.append((len(route), probe, donor, route, free, spares))
            if not options:
                continue
            _, probe, donor, route, free, spares = min(options, key=lambda v: (v[0], v[1], v[2]))
            leg = (donor, route[1])
            if leg in seen_legs:
                continue
            seen_legs.add(leg)
            free_count = (len(set(free))
                          + _hero_sequence_count_credit(mem, donor, hero_sequence_reserved))
            general = (MOVE_ANY_GENERAL if free_count <= routes.source_keep(mem, donor)
                       else (_defense_move_pick(mem, donor, route[1], spares) or spares[0]))
            moves.append({'general': general, 'source': donor, 'target': route[1],
                          'cards': [], 'after': None, 'purpose': 'move',
                          'interim_relay': True,
                          **({'boss_relay': True} if chart.is_boss_castle(target) else {}),
                          'note': f'暫定: {target}への中継として{route[1]}へ移動',
                          **({'source_probe': True} if general == MOVE_ANY_GENERAL else {})})
            if general != MOVE_ANY_GENERAL:
                # 同一将軍が別目標の中継に重複予約されないようにする（従来は前に予約した
                # 将軍を次の目標でも選んでいた）。以降の目標の free 計算はこの busy を見る。
                busy = busy | {general}
    # A castle that was sent a move after its list was last read is not known
    # to be empty: past the busy window it was picked again and again (#3037).
    # Owner 2026-11-05: while the boss is open the spare generals are the
    # next boss waves, not a garrison for an empty rear castle (armies were
    # seen marching to ユージア/トウトウ/バビラリー while the boss was the only
    # target). Normal chapters keep the fill.
    # Chapters 1/2 and 9 (owner 2026-11-09/2026-12-16): rear castles may stand
    # empty behind the front, so nothing is pulled off the attack plan to fill them.
    empty = [] if boss_open or chart.guard_free(chapter) else [
        c for c in sorted(owned, key=lambda c: _distance(chapter, home, c))
        if garrison.get(c) == [] and c not in heading
        and not routes.unread_dispatches(mem, c)]
    for target in empty:
        # A castle whose list was never read may hold several generals: the
        # bot reads lists only when it sorties, so g407 knew one castle while
        # the stream showed crowded ones. Opening its list for the move is
        # the reading; with fewer than two there the move is cancelled
        # (deploy_step), which records the list and drops the donor.
        known = [c for c in owned if c != target
                 and routes.allowed(mem, c, target)
                 and len(spare := [g for g in garrison.get(c) or () if g not in busy])
                 + _hero_sequence_count_credit(mem, c, hero_sequence_reserved) >= 2
                 and (len(set(spare))
                      + _hero_sequence_count_credit(mem, c, hero_sequence_reserved))
                 > routes.source_keep(mem, c)
                 and [g for g in _spares(spare) if g != NAME]]
        unread = [c for c in owned if c != target and garrison.get(c) is None
                  and routes.allowed(mem, c, target)]
        donors = (sorted(known, key=lambda c: _distance(chapter, c, target))
                  + sorted(unread, key=lambda c: _distance(chapter, c, target)))
        if not donors:
            continue
        spare = [g for g in garrison.get(donors[0]) or () if g not in busy]
        spare_count = (len(spare)
                       + _hero_sequence_count_credit(mem, donors[0], hero_sequence_reserved))
        spare = _spares(spare) if spare_count >= 2 else []
        general = _defense_move_pick(mem, donors[0], target, spare) or MOVE_ANY_GENERAL
        moves.append({
            'general': general, 'target': target, 'cards': [], 'source': donors[0],
            'after': None, 'purpose': 'move',
            'note': f"暫定: {_general_label(general)}を{donors[0]}から空の{target}へ移動"})
        if general != MOVE_ANY_GENERAL:
            busy = busy | {general}   # 空城補充でも同一将軍を二度予約しない
    # Owner 2026-11-17 (chapter 11): once the front is taken the army waits at
    # the hub タタール, because every back-half sortie starts there. Move one
    # spare general per plan from a front castle into the hub so the back-half
    # waves have depth instead of one defender at a time.
    gate = chart.gateway(chapter)
    stage_lost_hub = bool(gate and gate['hub'] not in owned)
    if gate and (gate['hub'] in owned or stage_lost_hub) and (
            stage_lost_hub or boss_open or any(c not in owned for c in gate['back'])):
        hub = gate['hub']
        if stage_lost_hub:
            # The hub is the enemy's, so the army has nowhere to stage: g1190
            # 2026-11-18 kept 17 generals at home while every front castle held
            # one, and each hub retake marched the whole island. Stage the
            # spares at the own castle nearest the hub and START with that move
            # so it is not queued behind the retake waves.
            # Staging at the home castle would only move the army home: pick
            # the own front castle nearest the hub that is not the home one.
            front_owned = [c for c in owned if c in gate['front'] and c != home]
            if front_owned:
                hub = min(front_owned,
                          key=lambda c: (_distance(chapter, c, gate['hub']), c))
        hub_busy = busy | {g for o in moves for g in (o.get('general'),) if isinstance(g, str)}
        gather = []
        gather_unknown = set(_world(mem).get('general_location_unknown') or ())
        for source in (c for c in owned if c in gate['front'] and c != hub):
            if source in heading:
                continue
            free = [g for g in garrison.get(source) or () if g not in hub_busy]
            # Keep the castle defended: only a castle with a spare beyond its
            # chapter/source-specific keep may send. In chapters 11/12 this
            # also protects the home hero-guard floor and the hub floor.
            # ``busy`` here already contains generals committed to attacks in
            # this same candidate list. Their commitments must not consume the
            # reinforcements' keep budget before ordering is decided: the
            # promoted hub move leads the plan, and the later attack is gated
            # again when it reaches the front. Real marchers/unknown generals
            # are already gone, though, so they do not count as standing.
            spares = [g for g in _spares(free) if g != NAME]
            standing = [g for g in garrison.get(source) or ()
                        if g not in march_busy and g not in gather_unknown]
            standing_count = len(set(standing))
            spare_budget = max(0, standing_count - routes.source_keep(mem, source))
            spares = spares[:spare_budget]
            if spares and standing_count > routes.source_keep(mem, source):
                gather.append((source, spares))
        # docich#4547 (1): right after the retake the hub holds a guard or
        # two — the far home stack arrives after the next enemy attack, so
        # the nearest front castles send their spares first (chapter 11 lost
        # タタール again and again before the home march arrived).
        hub_roster = garrison.get(gate['hub'])
        undermanned = (not stage_lost_hub
                       and isinstance(hub_roster, (list, tuple))
                       and 0 < len(set(hub_roster)) <= HUB_REINFORCE_MAX)
        if undermanned:
            gather.sort(key=lambda item: (_distance(chapter, item[0], hub), item[0]))
        else:
            # The deepest stack goes first (g1190 2026-11-17 20:1x: 18 generals sat
            # at the home castle while the hub held one, and the back-half waves
            # could only start at the hub). Two moves per plan keep the month's
            # sortie slots available for the attacks themselves.
            gather.sort(key=lambda item: (-len(item[1]), _distance(chapter, item[0], hub), item[0]))
        # While the hub is lost the army sits at home (19 generals on
        # 2026-11-18) and every retake marches the island; stage more per plan
        # so the front castle can start sending its own sorties sooner. One
        # source may contribute several spares — the home stack is the donor.
        # Owner 2026-11-18 02:4x: the hero moves to the hub so recruiting
        # happens where the army is (new generals join the hub directly).
        # docich#4546 (62-9): the hub was retaken and held six generals while
        # どうし stayed home and only gathers started — the move now waits on
        # the latest complete rosters, fires once a month, and records every
        # hold (``hero_hub_move_skipped``).
        # docich#4547 (2): while the hub is undermanned, one reinforcement
        # move a month is promoted ahead of the front attacks — but only
        # issuance marks the month spent (``_note_hub_reinforce``), never a
        # candidates-only evaluation. The hero's own once-a-month hub move is
        # separate and must not consume this promotion.
        promoted = (undermanned
                    and _hub_reinforce_available(mem)
                    and not _hub_reinforce_pending(mem))
        # Owner 2026-11-18 02:4x: once the hub is ours, gather the WHOLE army
        # there (recruiting at the hub as well), instead of two spares a plan.
        if stage_lost_hub:
            stage_limit, per_source = STAGE_LOST_HUB_PER_PLAN, STAGE_LOST_HUB_PER_PLAN
        else:
            stage_limit, per_source = HUB_GATHER_ALL_PER_PLAN, HUB_GATHER_ALL_PER_PLAN
        staged = 0
        marked = False
        for source, spares in gather:
            for general in spares[:per_source]:
                if staged >= stage_limit:
                    break
                hub_first = promoted and not marked
                moves.append({'general': general, 'target': hub, 'cards': [], 'source': source,
                              'after': None, 'purpose': 'move',
                              **({'stage_first': True} if stage_lost_hub else {}),
                              **({'hub_first': True} if hub_first else {}),
                              'note': f"暫定: 後半へ備えて{_general_label(general)}を{source}から"
                                      f"中央の{hub}へ集める"})
                marked = marked or hub_first
                staged += 1
            if staged >= stage_limit:
                break
    # Chapters 1/2/4/5/8 name their own recruiting hub without chapter 11's
    # front/back gateway rules. Chapter 11 keeps its original evaluation gate:
    # a settled back half with no open boss does not restart the hero move.
    hero_hub = chart.hero_hub(chapter)
    if hero_hub and not stage_lost_hub and (
            not gate or boss_open or any(c not in owned for c in gate['back'])):
        hero_move = _hero_hub_move(mem, owned, garrison, march_busy, hero_hub, home,
                                   existing_moves=moves)
        if hero_move is not None:
            # 主人公が先行しないよう、移動先への追従2名を先に並べる。
            # シーケンス予約将軍はここでだけ使える（通常移動には貸さない）。
            moves = _prepend_hero_escort_moves(
                mem, owned, garrison, sequence_busy, hero_move, moves)
    # A pending 四季王 site order with no companion needs an egg pair at one
    # castle: move a spare general to join a lone egg-holder (or the hero's
    # castle) so one can sortie while an egg-holder stays. g1075 held every
    # site order pending for an hour while a lone egg-holder guarded each
    # castle (owner 2026-10-30: 城に戻って出撃できる人員を探す).
    pending_sites = [o for o in chart.orders(chapter)
                     if o['target'] in chart.boss_sites(4)
                     and not _site_king_down(mem, o['target'])
                     and (_plan_region(mem).get('orders') or {}).get(o['step']) in (None, 'pending')]
    if pending_sites and all(_boss_companion_source(o, mem) is None for o in pending_sites):
        unavailable = busy | set(_world(mem).get('general_location_unknown') or ())
        present = {c: [g for g in garrison.get(c) or () if g not in unavailable]
                   for c in owned}
        paired = False
        for site in sorted(pending_sites, key=lambda o: o['step']):
            if paired:
                break
            sinks = sorted(present, key=lambda c: (
                c != site.get('source'), _distance(chapter, c, site['target'])))
            for sink in sinks:
                if (paired or sink in heading or not present.get(sink)
                        or not routes.allowed(mem, sink, site['target'])):
                    continue
                egg_sink = sink != home and any(_holds_egg(mem, g) for g in present[sink])
                home_sink = (sink == home and NAME in present[sink]
                             and len(present[sink]) - 1 >= chart_adjust.HERO_CASTLE_GUARD)
                if not (egg_sink or home_sink):
                    continue
                for donor in sorted(present, key=lambda c: _distance(chapter, c, sink)):
                    if donor == sink or len(present[donor]) < 2:
                        continue
                    free = [g for g in present[donor] if g != NAME
                            and (home_sink or _holds_egg(mem, g))]
                    if not free:
                        continue
                    general = free[0]
                    moves.append({
                        'general': general, 'target': sink, 'cards': [], 'source': donor,
                        'after': None, 'purpose': 'move',
                        'note': f"暫定: {general}を{donor}から{sink}へ移動しボス出撃の同伴者を揃える"})
                    paired = True
                    break
    # Post-conquest boss wait: reinforce weak priority castles with the
    # strongest sendable spare instead of whoever the list happens to hold
    # (#2985: the home castle waited out a boss sortie with its weakest
    # general while stronger ones sat at border castles). Targets already
    # covered by an ordinary move above are not duplicated.
    if _post_conquest_wait(mem):
        moved = {o['target'] for o in moves}
        moves.extend(o for o in _defense_rebalance(
                         mem, owned, busy | site_companion_reserve(mem), heading)
                     if o['target'] not in moved)
    # Owner 2026-11-04: 人数に余裕があるときは一つの城へ波状攻撃.
    # Generate the first attempt for every target (and the moves that staff
    # empty castles) before spending any surplus, so a wave never steals the
    # general another retake/move needs. The first non-boss target gets the
    # remaining measured spares, each source still keeping one defender.
    wave_orders = []
    wave_committed = set()
    wave_targets = list(dict.fromkeys(
        o['target'] for o in (*sorties['retake'], *sorties['attack'])
        if not chart.is_boss_castle(o['target'])))
    if wave_targets:
        committed = set()
        for order in (*sorties['retake'], *sorties['attack'], *moves):
            general = order.get('general')
            if general and general != MOVE_ANY_GENERAL:
                committed.add(general)
        wave_committed = committed
        wave_busy = busy | planned_busy | committed
        def _wave_order(target, source2, general2):
            purpose = 'retake' if target in lost else 'attack'
            base = chart_orders.get(target) or card_orders.get(target)
            wanted = list(base['cards']) if base and base.get('cards') else None
            marker = {}
            stock_now = mem.get('card_stock')
            if (wanted is None and general2 != MOVE_ANY_GENERAL
                    and not chart.is_boss_castle(target)
                    and isinstance(stock_now, dict) and stock_now):
                # 通常出撃キット選択 (main v1967) を波状攻撃でも共有する。
                from .kit import NORMAL_SORTIE_KIT_POLICY, select_normal_sortie_cards
                cards = select_normal_sortie_cards(
                    mem, {'general': general2, 'target': target, 'source': source2},
                    planned_reserve=planned_reserve + boss_card_reserve)
                planned_reserve.update(cards)
                marker = {'kit_policy': NORMAL_SORTIE_KIT_POLICY}
            else:
                cards = _stock_cards(mem, wanted, general=general2)
            return {
                'general': general2, 'target': target, 'cards': cards,
                'source': source2, 'after': None, 'purpose': purpose, **marker,
                **({'stock_wanted_cards': list(wanted)} if wanted is not None and not cards else {}),
                'note': (f"暫定: {general2}で{target}へ波状攻撃" if purpose == 'attack'
                         else f"暫定: {general2}で奪われた{target}へ波状奪還")}

        if chapter == 12:
            # 第12話: 波状を第1目標に偏らせず全目標へ回す。目標ごとの同時行軍は
            # 行軍中（inflight/heading）と今計画分を合わせて
            # RETAKE_WAVE_CONCURRENT_LIMIT 以下に収め、実行ゲートで保留される
            # 波を作らない。追加波の総数は従来どおり INTERIM_WAVE_LIMIT まで。
            planned_count = {}
            for t in wave_targets:
                first_n = sum(1 for o in (*sorties['retake'], *sorties['attack'])
                              if o.get('target') == t)
                planned_count[t] = (max(inflight.get(t, 0), heading_counts.get(t, 0))
                                    + first_n)
            extra = 0
            while extra < INTERIM_WAVE_LIMIT:
                progressed = False
                for t in wave_targets:
                    if extra >= INTERIM_WAVE_LIMIT:
                        break
                    if planned_count[t] >= RETAKE_WAVE_CONCURRENT_LIMIT:
                        continue
                    more = _wave_pick(mem, t, owned, wave_busy, allow_sole,
                                       sequence_reserved=hero_sequence_reserved)
                    if more is None:
                        continue
                    source2, general2 = more
                    committed.add(general2)
                    wave_busy = wave_busy | {general2}
                    wave_orders.append(_wave_order(t, source2, general2))
                    planned_count[t] += 1
                    extra += 1
                    progressed = True
                if not progressed:
                    break
        else:
            wave_target = wave_targets[0]
            extra = 0
            while extra < INTERIM_WAVE_LIMIT:
                more = _wave_pick(mem, wave_target, owned, wave_busy, allow_sole,
                                   sequence_reserved=hero_sequence_reserved)
                if more is None:
                    break
                source2, general2 = more
                committed.add(general2)
                wave_busy = wave_busy | {general2}
                wave_orders.append(_wave_order(wave_target, source2, general2))
                extra += 1
    # Owner 2026-11-04: 人数の少ない城は陥落しやすいので、敵城に近い城ほど
    # 厚くし、遠い城からは積極的に将軍を回す（遠い城は1人か0人でよい）。
    # 攻撃・奪還・空城の移動・波状を先に確保した余剰だけを使い、候補の
    # 後ろに置く。
    committed = {o['general'] for o in (*moves, *sorties['retake'], *sorties['attack'])}
    rotation = _garrison_rotation(
        mem, owned, busy | planned_busy | wave_committed | site_companion_reserve(mem)
        | (committed - {MOVE_ANY_GENERAL}), heading,
        taken={o['target'] for o in (*sorties['retake'], *sorties['attack'], *moves)},
        surplus_push=not boss_open)
    # An owned castle recorded empty loses itself to the next enemy stack, and
    # the attack generator books every spare before the rotation can run (g1163
    # chapter 8 2026-11-09: しらかわ sat at 0 defenders while attacks kept the
    # front slot). Drop the lowest-priority attack of this cycle and send its
    # general there instead: nothing is duplicated, retakes keep their booked
    # generals (owner 2026-11-05 #3266), and a boss-only endgame is exempt
    # (owner 2026-11-05: ボスだけが残った局面での空城移動は廃止).
    empty_targets = [c for c in sorted(owned)
                     if isinstance((_world(mem).get('garrison') or {}).get(c), list)
                     and not (_world(mem).get('garrison') or {}).get(c)
                     and c not in heading
                     # Someone is already on the way: the arrival receipt is
                     # that castle's own list, not another dispatch.
                     and not routes.unread_dispatches(mem, c)]
    normal_left = [c for c in castles if c != boss and c not in _owned(mem)]
    staffing = []
    if empty_targets and normal_left and not chart.guard_free(chapter):
        covered = {o.get('target') for o in (*moves, *rotation)}
        for castle in empty_targets:
            if castle in covered or not sorties['attack']:
                continue
            donor_idx = next(
                (i for i in range(len(sorties['attack']) - 1, -1, -1)
                 if isinstance(sorties['attack'][i].get('general'), str)
                 and sorties['attack'][i].get('general') != MOVE_ANY_GENERAL
                 and routes.order_allowed(
                     mem, {'purpose': 'move', 'target': castle},
                     sorties['attack'][i].get('source'))),
                None)
            if donor_idx is None:
                continue
            donor = sorties['attack'].pop(donor_idx)
            general = donor.get('general')
            source = donor.get('source')
            staffing.append({'general': general, 'target': castle, 'cards': [],
                             'source': source, 'after': None, 'purpose': 'move',
                             'garrison_rotate': True,
                             'note': f'暫定: 空の{castle}へ{_general_label(general)}を{source}から移動'})
            covered.add(castle)
    # docich#5127: the recall flow registers ``roster_read_due`` in any
    # chapter, but only chapter 9's corridor probe consumed it — and the boss
    # wave only for a blind/kept launch_probe's own source. In every other
    # chapter the due expired unread and the recalled general stayed
    # unaccounted. Mint one read-only roster probe for the least-read due
    # castle: the sortie menu's list read is the arrival receipt. The due is
    # popped by the complete read (deploy._observe_garrison), never by the
    # mint, so a rebuilt plan keeps offering the same step until the roster
    # is actually read.
    # Any order out of the due castle already opens its list, which consumes
    # the due at the read — a second probe for the same source is noise.
    opened = {o.get('source') for o in (*hub_gather, *home_relay, *sorties['retake'], *sorties['attack'],
                                      *moves, *gather_rest, *staffing, *rotation,
                                      *boss_wave_orders, *wave_orders)}
    due_orders = []
    due_sources = sorted((c for c in routes.roster_read_due(mem)
                          if c in owned and c not in opened
                          and not roster_probe_blocked(mem, c)),
                         key=lambda c: ((mem.get('route_probe_read_tick') or {}).get(c, 0), c))
    if due_sources:
        source = due_sources[0]
        # The probe never launches: the boss castle label is legal from every
        # chapter's own castle (``order_allowed``), and 'move' keeps the read
        # out of the thin-army attack gate.
        target = chart.boss_castle(chapter)
        if target == source or target not in castles:
            target = next((c for c in castles if c != source), source)
        due_orders.append({
            'general': MOVE_ANY_GENERAL, 'source': source, 'target': target,
            'cards': [], 'after': None, 'purpose': 'move',
            'source_probe': True, 'roster_probe': True,
            'note': f'暫定: 帰還の到着確認として{source}の将軍一覧を読む'})
    # Every candidate must be startable from the recorded garrisons, so a
    # chart general named in another castle never reaches the castle menu.
    situation = _adjust_situation(mem)
    out = {}
    known_retakes = [o for o in sorties['retake'] if not o.get('source_probe')]
    unread_retakes = [o for o in sorties['retake'] if o.get('source_probe')]
    # Owner 2026-11-02 (余剰兵力をボスへ連続投入): boss waves ride right after
    # the front candidate so the boss is hit in parallel rather than waiting
    # behind the whole retake/move queue — listing attacks last starved it.
    waves = [o for o in sorties['attack'] if chart.is_boss_castle(o.get('target'))]
    attacks = [o for o in sorties['attack'] if not chart.is_boss_castle(o.get('target'))]
    # Staging and staffing can name the same leg in both directions (g1190
    # 2026-11-18 79-9: move ジャンセニア→タプロベイン and move タプロベイン→ジャンセニア
    # in one plan). They cancel out and spend two sortie slots, so keep the
    # first direction only.
    pairs = set()
    unique_moves = []
    thin_targets = {o['target'] for o in thin_moves}
    moves = [m for m in moves if m.get('target') not in thin_targets]
    # owner 2026-11-27: この月に「移動元に残す将軍がいない」で失敗した leg は
    # 再計画しない（毎回新しい step 名で同じ失敗を繰り返していた）。
    moves = _filter_failed_move_legs(mem, moves)
    if hub_gather:
        # 集結中は本城に4名以上いるので、本城へ入る移動は出さない。ハブ→本城は
        # 集結と打ち消し合い（下の逆向き除去は先に登録した側を残すため、ここで
        # 除かないと集結が消える）、他の城から本城へ入った将軍も次の計画で
        # ハブへ戻され、往復になる。
        moves = [m for m in moves if m.get('target') != home]
    for move_order in moves:
        key = (move_order.get('source'), move_order.get('target'))
        if (key[1], key[0]) in pairs:
            continue
        pairs.add(key)
        unique_moves.append(move_order)
    moves = unique_moves
    defense_moves = [o for o in moves if o.get('defense_rebalance') is True]
    boss_relay_moves = [o for o in moves if o.get('boss_relay') is True]
    boss_gather_moves = [o for o in moves if o.get('boss_gather') is True]
    lead_moves = [o for o in moves if o.get('defense_rebalance') is not True
                  and o.get('boss_relay') is not True
                  and o.get('boss_gather') is not True
                  and (o.get('staging_follower') is not True
                       or o.get('hero_escort_move') is True)]
    lead = [*known_retakes, *lead_moves, *unread_retakes]
    # A lost hub leaves the army at home; the staging move leads so the next
    # month's wave starts from a castle near the hub instead of the home
    # castle (g1190 2026-11-18, #4495).
    stage_first = [o for o in moves if o.get('stage_first')]
    # docich#4547 (2): a hub holding only a guard gets one promoted
    # reinforcement a month, ahead of the front attacks. The hero's own
    # relocation also carries hub_first for launch priority, but non-hero
    # reinforcements keep the older lead when both exist.
    hub_promoted = [o for o in moves if o.get('hub_first')]
    # A thin-hub reinforcement keeps the existing #4547 lead over the hero's
    # own monthly relocation; the hero's hub_first row is the fallback lead.
    promoted = stage_first or sorted(hub_promoted,
                                     key=lambda o: o.get('hero_hub_move') is True)
    # A stalled retake no longer gates the boss, so the boss wave leads: the
    # failing retake would otherwise take the front slot every cycle.
    # 主人公移動の先行2名は主人公と一組で扱い、stage_first / hub_first の
    # 昇格で主人公だけが先頭へ抜けないようにする。
    hero_escorts = [o for o in moves if o.get('hero_escort_move') is True]
    hero_order = next((o for o in moves
                       if o.get('hero_hub_move') is True and o.get('general') == NAME), None)
    escort_block = ([*hero_escorts, hero_order]
                    if hero_escorts and hero_order is not None else [])
    if promoted and not retakes_stalled:
        if escort_block and any(o.get('stage_first') or o.get('hub_first')
                                for o in escort_block):
            front = list(escort_block)
            if id(promoted[0]) not in {id(o) for o in front}:
                front = [promoted[0], *front]
            front_ids = {id(o) for o in front}
            tail = [o for o in lead if id(o) not in front_ids]
        else:
            front = promoted[:1]
            tail = [o for o in lead if o is not promoted[0]]
    elif retakes_stalled:
        front, tail = [], lead
    elif escort_block and lead and lead[0] is escort_block[0]:
        front = list(escort_block)
        front_ids = {id(o) for o in front}
        tail = [o for o in lead if id(o) not in front_ids]
    else:
        front, tail = lead[:1], lead[1:]
    # 追従移動はボス波の直後に並べるため lead から分離する（パイプライン化）。
    # front へ昇格した分だけを除く（stage_first付き全件を除くと、retakes_stalled時と
    # 候補から消滅するフォロワーがある。2026-12-14 レビュー必須1）。主人公の
    # 先行移動は主人公と一組のため、ここでは分離せず lead 側に残す。
    front_ids = {id(o) for o in front}
    staging_follower_moves = [o for o in moves if o.get('staging_follower') is True
                              and o.get('hero_escort_move') is not True
                              and id(o) not in front_ids]
    # 第11・12話では波状攻撃を駐留回しより前に置く（16件上限の切り詰めで波が先に
    # 落ちると出撃増にならない。切り詰め側でも第11・12話の攻撃・奪還を保護する）。
    # Owner 2026-12-22: 奪われた城の奪還はボス波より先に、1城1件ずつ出す。以前は
    # 先頭の1件だけが先で、残りは最大15件のボス波の後ろだった (g1742: 奪われた
    # 5城のうち奪還が出たのは2城)。発進に失敗し続ける城は従来どおり後ろに残す。
    urgent_retakes = []
    if chapter in routes.HERO_GUARD_CHAPTERS and boss_open:
        stalled = {c for c, steps in _failed_retakes(mem).items()
                   if len(steps) >= RETAKE_STALL_FAILS}
        seen = {o.get('target') for o in front}
        for order in known_retakes:
            target = order.get('target')
            if target in seen or target in stalled:
                continue
            seen.add(target)
            urgent_retakes.append(order)
        urgent_ids = {id(o) for o in urgent_retakes}
        tail = [o for o in tail if id(o) not in urgent_ids]
    wave_block = ((*wave_orders, *stage_more, *rotation) if chapter in (11, 12)
                  else (*stage_more, *rotation, *wave_orders))
    # 第12話のハブ集結（本城→ハブ）は奪還・ボス波・中継より先に並べる
    # （オーナー 2026-12-15: 集結を優先し、各城への分散はその後ハブから）。
    # 敵の攻撃が続く第12話では、発進できるのは数分に1件だけである。g1754
    # 2026-12-22 15:34-16:19 は発進7件が奪還と一覧の確認で尽き、守備補充の後ろに
    # 並んだ11件のボス波が1件も出なかった。拠点が整っている間は、奪還の直後に
    # ボス波を1件だけ上げ、読むだけの確認は後ろへ回す。
    # ボスへ行軍中の将軍が居る間は元の順（確認・守備補充が先）に戻すので、両者は
    # 交互に出て、確認が期限切れまで置き去りにならない。
    # 奪還の通り道を開ける補充（retake_gate）は常に先に出す。
    boss_queue = [*waves, *boss_wave_orders]
    lead_due, late_due, lead_wave = due_orders, [], []
    lead_thin, late_thin, late_retakes = thin_moves, [], []
    if (routes.staging_phase(mem) == 'ready' and not _boss_wave_marching(mem)
            and not _army_below_floor(mem)):
        # 下のループと同じ条件で、実際に計画へ載る最初の1件を選ぶ。
        wave = next((o for o in boss_queue if o.get('source_probe') is not True
                     and not routes.source_unlisted(mem, o.get('source'))
                     and routes.order_allowed(mem, o, o['source'])
                     and not unreadable_card_block.order_blocked(mem, o)
                     and chart_adjust.startable(o, situation) is None), None)
        if wave is not None:
            lead_wave = [wave]
            boss_queue = [o for o in boss_queue if o is not wave]
            lead_due, late_due = [], due_orders
            # 攻められている城の増援もボス波より先（オーナー 2026-12-22: 守りの人数が足りない）。
            # ただし奪還と補充だけが WAVE_TURN 件続いたら、ボス波を1件先に出す。
            wave_turn = _boss_wave_turn(mem)
            lead_ids = {id(o) for o in thin_moves
                        if o.get('retake_gate') is True
                        or (o.get('contested') is True and not wave_turn)}
            lead_thin = [o for o in thin_moves if id(o) in lead_ids]
            late_thin = [o for o in thin_moves if id(o) not in lead_ids]
            # 奪還は1城につき2人までボス波より先に続けて出す。2人目は、取り返した城の
            # 守りになる（同オーナー指摘）。3人目からはボス波の後（同日 16:19-16:28、
            # ファンゴルへ3人続けて出し、その間ボス波は出なかった）。
            heads = [s.get('target') or s.get('planned_target')
                     for s in (_world(mem).get('sorties') or {}).values()
                     if isinstance(s, dict) and s.get('purpose') == 'retake'
                     and s.get('status') in ('en_route', 'launched_unconfirmed')
                     and type(s.get('tick')) is int
                     and 0 <= int(mem.get('tick') or 0) - s['tick'] < SORTIE_BUSY_TICKS]
            marching = {c for c in heads if heads.count(c) >= (1 if wave_turn else RETAKE_LEAD_WAVE)}
            late_retakes = [o for o in (*front, *urgent_retakes)
                            if o.get('purpose') == 'retake' and o.get('target') in marching]
            late_ids = {id(o) for o in late_retakes}
            front = [o for o in front if id(o) not in late_ids]
            urgent_retakes = [o for o in urgent_retakes if id(o) not in late_ids]
    rotated = {}
    for order in (*lead_due, *hub_gather, *home_relay, *front, *urgent_retakes, *lead_thin,
                  *lead_wave, *late_retakes, *late_due, *late_thin, *staffing, *boss_queue,
                  *staging_follower_moves,
                  *gather_rest, *boss_gather_moves, *boss_relay_moves, *defense_moves,
                  *tail, *attacks, *wave_block):
        if (order.get('source') == order.get('target')
                and order.get('source_probe') is not True
                and order.get('roster_probe') is not True):
            continue        # a self-target order can never move anyone and the game rejects it
        if (chapter == 12 and order.get('garrison_rotate') is True
                and order.get('source') not in (chart.hero_hub(12), chart.home_castle(12))):
            # Evening out the castles must not thin one below its own target.
            source = order['source']
            here = len(set((_world(mem).get('garrison') or {}).get(source) or ()))
            if here - rotated.get(source, 0) <= _garrison_want(mem, source):
                continue
            rotated[source] = rotated.get(source, 0) + 1
        if order.get('purpose') == 'move':
            leg = (order.get('source'), order.get('target'))
            if (leg[1], leg[0]) in pairs:
                # The opposite leg is already planned: the two cancel out.
                continue
            pairs.add(leg)
        # A generic source-list probe at a measured one-general castle is
        # not a feasible sortie. Only an arrival or a new joiner expected at
        # the hero's castle justifies opening that singleton, and even then
        # the order is read-only: the game refuses to dispatch the last
        # defender, so a departure from that castle would contradict the
        # leave-one rule (owner 2026-11-08: 将軍が一人しかいない城からの
        # 出撃計画がたつ).
        # docich#3515: a roster probe for a blind launch must open even a
        # one-general castle: that singleton is exactly the phantom's source.
        # It reads and settles without sending.
        if routes.source_unlisted(mem, order.get('source')):
            continue        # a full list scroll already proved this source has no row
        if (order.get('purpose') == 'move'
                and routes.source_unlisted(mem, order.get('target'))):
            continue        # an unlisted own castle is not a usable transfer destination
        present = (_world(mem).get('garrison') or {}).get(order['source'])
        if (_singleton_probe_must_be_read_only(present, chapter, order.get('purpose'), order.get('target'))
                and order.get('hero_hub_move') is not True   # owner: the hero may leave alone
                and order.get('corridor_hero') is not True   # trusted ch9 gather move
                and order.get('roster_probe') is not True):
            # A new joiner is unconfirmed until the castle's live list is
            # opened. Since #3578's confirmed-source policy names the generic
            # probe actor (しょうぐん), test for that evidence-gathering probe,
            # not a guessed recruit name. Never allow a named singleton sortie.
            fresh_joiner = (order['source'] == _arrival_castle(mem, owned)
                            and bool(_unplaced_castle_generals(mem))
                            and order.get('source_probe') is True
                            and order['general'] == MOVE_ANY_GENERAL)
            arrival_probe = (order.get('source_probe') is True
                             and routes.arrival_probe_due(mem, order['source'],
                                                          cooldown=True))
            if not (fresh_joiner or arrival_probe):
                continue
            if roster_probe_blocked(mem, order['source']):
                continue            # same-month roster_probe failure limit reached
            # The list may now hold the arrival, but the recorded garrison is
            # still one general: open it read-only and replan from the receipt.
            order['roster_probe'] = True
            order['note'] = (f"暫定: {order['source']}の将軍一覧を読んで"
                             "増援の到着を確認する")
        if (routes.legs_constrained(chapter)
                and not (order.get('roster_probe') is True
                         and chart.is_boss_castle(order.get('target')))
                and not routes.order_allowed(mem, order, order['source'])):
            continue        # a road chapter's ``_ready`` would reject it on every tick
        if (_army_below_floor(mem) and order.get('purpose') == 'attack'
                and not order.get('retake')):
            # docich#4681: an attack with the army under the floor loses the
            # castle it marched from; refill first.
            continue
        if unreadable_card_block.order_blocked(mem, order):
            continue            # a fresh interim order must not bypass the source's monthly block
        if chart_adjust.startable(order, situation) is not None:
            continue
        out[f"{order['purpose']}_{len(out) + 1}"] = order
    # docich#4706: chapter 4's four boss sites unlock only when every other
    # castle is captured, and each boss order must be sent from its own castle
    # (ミヒラギアン→南西, ネクスドリア→南東, フヌイヌム→北東, アルカ→北西).
    # With all non-boss castles taken, those four sources held 2, 3, 1 and 1
    # generals: the one-general castles can send nobody and home cannot march
    # to the sites, so no candidate was ever offered and the chapter waited.
    # Move one spare into each starved boss source while the rest is settled.
    if not out and not _army_below_floor(mem) and _boss_source_staffing_needed(mem, chapter, owned):
        garrison_map = _world(mem).get('garrison') or {}
        boss_sources = []
        for order in chart.all_orders(chapter):
            site = order.get('target')
            src = order.get('source')
            if (chart.is_boss_castle(site) and src in owned
                    and not _site_king_down(mem, site)
                    and not routes.source_unlisted(mem, src)
                    and src not in boss_sources):
                boss_sources.append(src)
        settled = all(c in owned for c in castles if not chart.is_boss_castle(c))
        donors = [c for c in sorted(owned, key=lambda c: (-len(set(garrison_map.get(c) or ())), c))
                  if len(set(garrison_map.get(c) or ())) >= 3
                  and not routes.source_unlisted(mem, c)
                  and not chart.march_blocked(chapter, c, home, owned)]
        for src in boss_sources:
            kept = set(garrison_map.get(src) or ())
            if len(kept) >= 2 or not settled:
                continue
            donor_legs = []
            for donor in donors:
                if routes.transfer_allowed(mem, donor, src):
                    donor_legs.append((donor, src, False))
            if not donor_legs:
                for donor in donors:
                    route = routes.path(mem, donor, src, owned)
                    if (route and len(route) > 1
                            and routes.transfer_allowed(mem, donor, route[1])):
                        donor_legs.append((donor, route[1], True))
            for donor, move_target, relayed in donor_legs:
                names = [g for g in (garrison_map.get(donor) or ())
                         if g not in kept and g != NAME]
                if not names:
                    continue
                # docich#4709: _en_route(mem) returns (generals, targets); the
                # two-argument call added in #4706 raised TypeError whenever this
                # branch was reached (no candidate and a settled boss source).
                busy, _ = _en_route(mem)
                free = [g for g in names if g not in busy]
                if not free:
                    continue
                general = _strongest_first(mem, free)[0]
                via = f'へ中継してから{src}' if relayed else ''
                out[f'move_{len(out) + 1}'] = {
                    'general': general, 'source': donor, 'target': move_target,
                    'cards': [], 'after': None, 'purpose': 'move',
                    'note': f'暫定: ボス注文の出撃元{src}が1将軍のため{donor}から{move_target}{via}へ増援を送る'}
                break
    # docich#4689: every castle holding exactly one general can neither donate
    # nor attack, so a stuck army needs one read of a castle list to see the
    # generals it recruited. ch3 month 11-1..12-3 waited ten months with 31
    # generals country-wide and only four located: next_order null, no
    # candidate ever offered, and the recruits never entered a castle list.
    # One read-only probe from the home castle to the nearest enemy castle
    # opens that list; whatever it shows, the next plan is built from it.
    hidden_roster_probe = False
    if not chart.guard_free(chapter) and _staffed_sortie_sources(mem) == 0:
        garrison_now = _world(mem).get('garrison') or {}
        located_now = {
            general
            for names in garrison_now.values()
            if isinstance(names, (list, tuple))
            for general in names
            if isinstance(general, str) and general
        }
        in_flight_now, _ = _en_route(mem)
        located_now.update(general for general in in_flight_now
                           if isinstance(general, str) and general)
        totals_now = mem.get('country_general_count')
        total_now = totals_now.get('count') if isinstance(totals_now, dict) else None
        hidden_roster_probe = type(total_now) is int and total_now > len(located_now)
    if (not out or hidden_roster_probe) and not _army_below_floor(mem):
        home = chart.home_castle(chapter)
        garrison_map = _world(mem).get('garrison') or {}
        # Count each known general once. A general still marching is already
        # accounted for; it is not an unlocated recruit that warrants another
        # roster probe (docich#5153: 72 read-only probes while a single march
        # was still in flight).
        located_names = {
            general
            for names in garrison_map.values()
            if isinstance(names, (list, tuple))
            for general in names
            if isinstance(general, str) and general
        }
        in_flight, _ = _en_route(mem)
        located_names.update(general for general in in_flight
                             if isinstance(general, str) and general)
        located = len(located_names)
        totals = mem.get('country_general_count')
        total = totals.get('count') if isinstance(totals, dict) else None
        enemies = [c for c in castles if c not in owned and not chart.is_boss_castle(c)]
        if not enemies:
            busy_sources = {o.get('source') for o in (*sorties['retake'], *sorties['attack'], *moves)
                            if o.get('source')}
            probe = _stale_boss_roster_probe(mem, chapter, castles, owned, busy_sources)
            if probe is not None:
                out['probe_stuck_1'] = probe
        elif type(total) is int and total > located:
            # A due arrival is stronger evidence than a stale home roster:
            # open the castle whose unread dispatch is waiting to be reconciled.
            # Otherwise probe the stalest eligible roster, but never reread the
            # same castle inside the shared 300-tick cooldown.
            garrison_tick = _world(mem).get('garrison_tick') or {}
            now = int(mem.get('tick') or 0)
            candidates = []
            # Prefer a castle not already used by a planned order, because
            # that order may later be rejected by a source/defender guard.
            # Keep planned sources as a last-resort read-only fallback, though:
            # if every other castle is recent/unreachable, excluding the only
            # source entirely erases the only way to discover its roster
            # (Devin follow-up on #5182, 2026-11-23).
            already_sources = {
                order.get('source')
                for order in (*front, *staffing, *waves, *boss_wave_orders,
                              *gather_rest, *tail, *attacks, *stage_more, *rotation, *wave_orders)
                if isinstance(order.get('source'), str)
            }
            for candidate_source in owned:
                if routes.roster_fresh(mem, candidate_source):
                    continue        # the same complete roster is still fresh; a reopen adds no evidence
                if routes.source_unlisted(mem, candidate_source):
                    continue        # the row is not in the castle list, so its roster cannot open
                if roster_probe_blocked(mem, candidate_source):
                    continue        # same-month roster_probe failure limit reached
                planned_source = candidate_source in already_sources
                reachable = [
                    e for e in enemies
                    if routes.allowed(mem, candidate_source, e)
                    and (not routes.is_road(chapter)
                         or not chart.march_blocked(chapter, candidate_source, e, owned))
                ]
                no_attack_leg = not reachable
                if no_attack_leg:
                    # A read-only roster probe never marches (deploy backs out
                    # after opening the list), so a measured attack leg is not
                    # required to open it. Requiring one skipped the home
                    # castle, whose measured legs all lead to castles we
                    # already own: 2026-11-24 ch3 had 24 generals country-wide
                    # and four located, every castle kept one, the home list
                    # was never reopened, and months passed with no sortie
                    # (#5324, the same deadlock #4689 fixed before the probe
                    # was narrowed to reachable attack sources). Any enemy
                    # castle serves as the nominal target; no march uses it.
                    reachable = [min(enemies,
                                     key=lambda e: (_distance(chapter, candidate_source, e), e))]
                unread = routes.unread_dispatches(mem, candidate_source)
                arrival_due = bool(unread) and routes.arrival_probe_due(
                    mem, candidate_source, cooldown=True)
                # An unread transfer that is still marching, or whose arrival
                # probe cooldown has not elapsed, must not redirect this fallback.
                if unread and not arrival_due:
                    continue
                last_tick = garrison_tick.get(candidate_source)
                recently_read = (type(last_tick) is int
                                 and 0 <= now - last_tick < STALE_ROSTER_PROBE_INTERVAL)
                if recently_read and not arrival_due:
                    continue
                if arrival_due:
                    unread_ticks = [row.get('tick') for _, row in unread
                                    if isinstance(row, dict) and type(row.get('tick')) is int]
                    priority = (0, 1 if planned_source else 0,
                                min(unread_ticks, default=now),
                                candidate_source != home, candidate_source)
                else:
                    # Among castles with no measured attack leg the home
                    # castle comes first: joiners appear where the hero is
                    # (``_arrival_castle``), so its list is the one that
                    # actually hides the generals missing from the count.
                    home_first = 0 if (no_attack_leg and candidate_source == home) else 1
                    priority = (1, 1 if planned_source else 0, home_first,
                                last_tick if type(last_tick) is int else -1,
                                candidate_source != home, candidate_source)
                candidates.append((priority, candidate_source, reachable[0]))
            candidates.sort(key=lambda row: row[0])
            if candidates:
                _, source, target = candidates[0]
                out['probe_stuck_1'] = {
                    'general': MOVE_ANY_GENERAL, 'source': source, 'target': target,
                    'cards': [], 'after': None, 'purpose': 'attack',
                    'source_probe': True,
                    # docich#4696: mark it a read-only roster probe as well, so the
                    # deploy flow reads the source list with _observe_garrison and
                    # backs out (B,B) instead of trying to send a general the bot
                    # has not read. ch3 14-x: the source probe reached the list but
                    # the plain source_probe path kept going to a sortie it could
                    # not resolve, and the garrison stayed at four castles.
                    'roster_probe': True,
                    'note': f'暫定: 膠着のため{source}の将軍一覧を読んでから{target}へ出撃する'}
    if hidden_roster_probe and 'probe_stuck_1' in out:
        probe = out.pop('probe_stuck_1')
        # docich#6267/#6272: when every cached castle is a singleton, the
        # ordinary orders it produced are not legal launch sources. Read the
        # stalest roster first; otherwise monthly scan/rearms can keep the
        # probe behind work that can never dispatch.
        out = {'probe_stuck_1': probe, **out}
    return out


STALE_ROSTER_PROBE_INTERVAL = 300


def _unblocked_boss_source_ready(mem, chapter, owned, boss_targets):
    """True when an open boss target already has a reachable assault source."""
    garrison = _world(mem).get('garrison') or {}
    if chapter == 4:
        for order in chart.orders(chapter):
            if order.get('target') not in boss_targets:
                continue
            src = _boss_companion_source(order, mem)
            if (src in owned and routes.allowed(mem, src, order['target'])
                    and not _march_blocked(chapter, src, order['target'], owned)):
                return True
        return False
    busy, _ = _en_route(mem)
    unavailable = busy | set(_world(mem).get('general_location_unknown') or ()) | {NAME}
    for castle in owned:
        if routes.source_unlisted(mem, castle):
            continue
        names = [g for g in (garrison.get(castle) or ()) if g not in unavailable]
        if len(set(names)) >= 1 and len(set(garrison.get(castle) or ())) >= 2:
            if any(routes.allowed(mem, castle, target)
                   and not _march_blocked(chapter, castle, target, owned)
                   for target in boss_targets):
                return True
    return False


def _stale_boss_roster_probe(mem, chapter, castles, owned, busy_sources):
    """Return a read-only roster probe for the stalest reachable owned castle
    when normal conquests are finished, no boss sortie source is ready, and
    country_general_count exceeds located garrison members.
    """
    totals = mem.get('country_general_count')
    total = totals.get('count') if isinstance(totals, dict) else None
    garrison_map = _world(mem).get('garrison') or {}
    located = sum(len(names) for names in garrison_map.values()
                  if isinstance(names, (list, tuple)))
    if type(total) is not int or total <= located:
        return None
    if chapter == 4:
        boss_targets = [c for c in chart.boss_sites(4)
                        if c in castles and not _site_king_down(mem, c)]
    else:
        boss_targets = [c for c in castles
                        if chart.is_boss_castle(c) and c not in owned
                        and not (mem.get('boss_victories') or {})]
    if not boss_targets or _unblocked_boss_source_ready(mem, chapter, owned, boss_targets):
        return None
    garrison_tick = _world(mem).get('garrison_tick') or {}
    now = int(mem.get('tick') or 0)
    eligible = []
    for castle in owned:
        if (castle in busy_sources or routes.source_unlisted(mem, castle)
                or roster_probe_blocked(mem, castle)
                or routes.roster_fresh(mem, castle)):
            continue
        last_tick = garrison_tick.get(castle)
        if type(last_tick) is int and 0 <= now - last_tick < STALE_ROSTER_PROBE_INTERVAL:
            continue
        reachable = [t for t in boss_targets
                     if routes.allowed(mem, castle, t)
                     and not _march_blocked(chapter, castle, t, owned)]
        if not reachable:
            continue
        eligible.append((last_tick if type(last_tick) is int else -1, castle, reachable[0]))
    if not eligible:
        return None
    eligible.sort()
    _, source, target = eligible[0]
    return {
        'general': MOVE_ANY_GENERAL, 'source': source, 'target': target,
        'cards': [], 'after': None, 'purpose': 'attack',
        'source_probe': True, 'roster_probe': True,
        'note': f'暫定: 膠着のため{source}の将軍一覧を読んでから{target}へ出撃する',
    }


def _boss_source_staffing_needed(mem, chapter, owned):
    if chapter == 4:
        boss_targets = [c for c in chart.boss_sites(4)
                        if c in chart.castles(chapter) and not _site_king_down(mem, c)]
        return bool(boss_targets) and not _unblocked_boss_source_ready(mem, chapter, owned, boss_targets)
    return True


DEFENSE_WAIT_MAX_CYCLES = 2     # absolute cap on monthly evaluations before a break


def _sole_starved(mem):
    """True when no owned castle can spare a general and some castle holds one.

    Only the two-generals-stay rule blocks here: the castle data and the
    targets exist, and every owned castle has at most one free general.
    """
    chapter = mem.get('chapter') or 0
    castles = chart.castles(chapter)
    owned = _owned(mem) & set(castles)
    if not owned or not [c for c in castles if c not in owned and not chart.is_boss_castle(c)]:
        return False
    busy, _ = _en_route(mem)
    busy = busy | set(_world(mem).get('general_location_unknown') or ())
    garrison = _world(mem).get('garrison') or {}
    free = {c: {g for g in garrison.get(c) or () if g not in busy} for c in owned}
    return all(len(free[c]) <= 1 for c in owned) and any(len(free[c]) == 1 for c in owned)


def _joiner_prospects(mem):
    """Generals who may join a castle soon: unplaced at home, or marching."""
    return bool(_unplaced_castle_generals(mem)) or bool(_en_route(mem)[0])


def _defense_gate(mem):
    """'hold', 'break' or None for a sole-general starvation.

    None: the normal path runs (candidates exist, or the starvation is not the
    two-generals rule). 'hold': wait for a second general with no model request
    and no per-tick record. 'break': the monthly fallback lets one general
    leave its castle. Records are written on entry, on each monthly evaluation
    and on release only.

    A read-only roster probe is not a candidate for this decision: it opens a
    castle list and never sends anybody, so it must neither release the wait
    nor stop the probe from running.
    """
    # A break whose source was lost afterwards is never repeated from there.
    sources = mem.get('defense_break_sources') or {}
    for source in [c for c in sources if c in (mem.get('lost') or ())]:
        blocked = list(mem.get('defense_break_blocked') or ())
        mem['defense_break_blocked'] = sorted({*blocked, source})
        _record(mem, 'defense_break_lost', chart_step=None, strategy_variant='chart_defense_break',
                observed_metric={'castle': source, 'target': sources[source]},
                expected_metric={'castle_kept': True},
                reason='1将軍出撃の出撃元が落ちたため、同じ城からの守備崩し出撃を禁止する')
        sources.pop(source)
    candidates = interim_candidates(mem)
    # docich#5324: a probe-only candidate used to count as "a second general
    # became available" and cleared the wait. The wait then never aged: on
    # 2026-11-24 ch3 it was released six times in 35 minutes, each release
    # followed by the same read-only order and the same wait again, while
    # every castle kept one general and no sortie left for over an hour.
    probe_only = bool(candidates) and all(
        isinstance(order, dict) and order.get('roster_probe') is True
        for order in candidates.values())
    if candidates and not probe_only:
        if mem.pop('defense_wait', None):
            _record(mem, 'chart_defense_wait_released', chart_step=None,
                    strategy_variant='chart_defense_wait',
                    reason='2人目の将軍が使えるようになったため参入待ちを解除し通常運行に戻す')
        return None
    if not _sole_starved(mem):
        return None
    month = mem.get('month')
    owned = sorted(_owned(mem))
    garrison = _world(mem).get('garrison') or {}
    observed = {'owned': owned, 'garrison': {c: list(garrison.get(c) or ()) for c in owned},
                'month': month, 'prospects': _joiner_prospects(mem)}
    wait = mem.get('defense_wait')
    if not wait:
        wait = mem['defense_wait'] = {'since': month, 'eval_month': month, 'cycles': 0}
        _record(mem, 'chart_defense_wait', chart_step=None, strategy_variant='chart_defense_wait',
                observed_metric=observed, expected_metric={'generals_per_source': 2},
                reason='出撃元に将軍2人以上を残す制約で候補0件。2人目の参入を待つ（LLM要求なし）')
    elif month != wait['eval_month']:
        wait['eval_month'] = month
        wait['cycles'] += 1
        _record(mem, 'chart_defense_wait_eval', chart_step=None, strategy_variant='chart_defense_wait',
                observed_metric={**observed, 'cycles': wait['cycles']},
                reason='月次評価: 2人目の将軍がまだ使えない')
    cycles, prospects = wait['cycles'], observed['prospects']
    if probe_only:
        # The probe still runs (the caller plans it), but it adds no general:
        # keep the wait so the monthly count keeps ageing towards the break.
        return None
    if cycles >= DEFENSE_WAIT_MAX_CYCLES or (cycles >= 1 and not prospects):
        return 'break'
    return 'hold'


def _stable_interim_step(state, rid, order):
    """The deterministic interim step id for ``order`` (docich#4728 naming).

    An identical (purpose, source, target, general) keeps its step within one
    state so a failure is not re-issued every rebuild, while a changed state
    starts a fresh namespace and a retry is possible after the board moved
    (docich#4729).
    """
    steps = state.setdefault('interim_steps', {})
    identity = '|'.join(str(order.get(k) or '')
                        for k in ('purpose', 'source', 'target', 'general'))
    stable = steps.get(identity)
    if not stable:
        state['interim_count'] = state.get('interim_count', 0) + 1
        digest = hashlib.sha256(identity.encode('utf-8')).hexdigest()[:8]
        stable = f"{chart_adjust.INTERIM_PREFIX}{rid[:6]}:{digest}"
        steps[identity] = stable
    return stable


def _boss_last_general_besieged(mem):
    """Castles under an active siege the exception must not empty (docich#5082).

    A live ``plan.attack`` record means the castle is besieged right now;
    ``defense_seen`` keeps the same recency window the corridor's
    ``_defended_recently`` uses, so a just-defended castle is not drained
    while the enemy may still be at its gate.
    """
    from .corridor import DEFENSE_WINDOW_TICKS
    now = int(mem.get('tick') or 0)
    attack = _plan_region(mem).get('attack') or {}
    out = {attack['castle']} if (attack.get('side') == 'defense'
                                 and isinstance(attack.get('castle'), str)) else set()
    for castle, tick in (mem.get('defense_seen') or {}).items():
        if type(tick) is int and 0 <= now - tick <= DEFENSE_WINDOW_TICKS:
            out.add(castle)
    return out


def _boss_last_general_ready(mem):
    """``(owned, free, reading)`` while the 'last general' pre-conditions hold.

    docich#5082, all required at once: an active boss phase (the audit's
    ``boss_only_phase`` twin) with a confirmed boss cell — two same-cell
    readings, and a still-fresh one for the moving boss — every owned
    castle's roster read (an unread one keeps the probe route, which
    outranks this exception), and no measured castle holding two free
    generals (``need=2`` fails everywhere, so the ordinary source selection
    is empty). Returns None as soon as any condition breaks.
    """
    if not boss_only_phase(mem):
        return None
    chapter = mem.get('chapter') or 0
    reading = mem.get('boss_cell')
    if not (isinstance(reading, dict) and reading.get('chapter') == chapter
            and type(reading.get('readings')) is int and reading['readings'] >= 2
            and isinstance(reading.get('cell'), (list, tuple))
            and len(reading['cell']) == 2):
        return None
    if chapter == chart.MOVING_BOSS_CHAPTER:
        tick, measured = mem.get('tick'), reading.get('tick')
        if not (type(tick) is int and type(measured) is int
                and 0 <= tick - measured <= chart.MOVING_BOSS_TICKS):
            return None
    if chart.boss_castle(chapter) not in chart.castles(chapter):
        return None      # no navigable boss cell: the order could never start
    owned = (_owned(mem) - set(mem.get('lost') or ())) & set(chart.castles(chapter))
    if not owned:
        return None
    garrison = _world(mem).get('garrison') or {}
    if any(garrison.get(c) is None for c in owned):
        return None      # an unread roster keeps the probe route
    busy = (_en_route(mem)[0]
            | set(_world(mem).get('general_location_unknown') or ()))
    free = {c: [g for g in _known_residents(mem, garrison, c) or ()
                if g not in busy] for c in owned}
    if any(len(set(names)) >= 2 for names in free.values()):
        return None      # a measured pair means need=2 works somewhere
    return owned, free, reading


def _boss_last_general_source(mem, owned, free, reading):
    """``(source, general)`` of the exception order, or None (docich#5082).

    Farthest from the threats first — the boss cell plus every enemy castle
    cell — the stronger general on a tie, and the home castle only when
    nothing else can send (its pick is recorded ``source=home``). A castle
    under siege is skipped, and the named general is the one deploy's
    companion picker would take, so the minted order can actually start.
    """
    chapter = mem.get('chapter') or 0
    cells = chart.castles(chapter)
    home = chart.home_castle(chapter)
    threats = []
    if isinstance(reading.get('cell'), (list, tuple)):
        threats.append(tuple(reading['cell']))
    threats += [tuple(xy) for name, xy in cells.items()
                if name not in owned and not chart.is_boss_castle(name)
                and isinstance(xy, (list, tuple))]
    stub = {'target': chart.boss_castle(chapter), 'purpose': 'attack'}
    besieged = _boss_last_general_besieged(mem)
    boss = chart.boss_castle(chapter)
    ranked = []
    for castle in owned:
        if castle in besieged or not free.get(castle):
            continue
        if chapter in routes.BOSS_BLOCKED_SOURCES and not routes.allowed(mem, castle, boss):
            # owner 2026-12-06: the bounded exception is still a boss march;
            # a blocked source would camp on the cliff, so the starvation must
            # break through the relay into a reachable castle instead.
            continue
        alternatives = _order_hero_alternatives(stub, mem, free[castle])
        if not alternatives:
            continue     # nobody deployable: the survival guards stand
        general = alternatives[0]
        xy = cells.get(castle)
        distance = (min(round(((xy[0] - t[0]) ** 2 + (xy[1] - t[1]) ** 2) ** 0.5)
                        for t in threats)
                    if isinstance(xy, (list, tuple)) and threats else 0)
        ranked.append((castle == home, -distance,
                       _sortie_key(mem, general, weakest_first=True), castle, general))
    if not ranked:
        return None
    ranked.sort()
    _, _, _, castle, general = ranked[0]
    return castle, general


def _boss_last_general_order(mem, state, rid):
    """Mint the bounded boss-phase 'last general' order, or None (docich#5082).

    The exception is a fail-open but bounded escape from the
    ``chart_interim_hold`` loop: it fires at most once per continuous
    starvation episode after ``ORDER_DISPATCH_STARVE_TICKS`` (the same
    ~90-second bound #5095's dispatch guarantee uses), and only while
    ``_boss_last_general_ready`` holds. ``boss_last_general_used`` latches
    the episode's order; when its general is no longer in the field (his
    return or loss is the next evaluation) the episode closes and a fresh
    bounded wait re-arms. An order that never launched keeps the episode
    latched — the exception does not spam a sortie the game refused.
    """
    now = int(mem.get('tick') or 0)
    conditions = _boss_last_general_ready(mem)
    if conditions is None:
        mem.pop('boss_last_general_since', None)
        return None
    since = mem.get('boss_last_general_since')
    if type(since) is not int:
        mem['boss_last_general_since'] = now
        return None
    used = mem.get('boss_last_general_used')
    if isinstance(used, dict):
        busy = (_en_route(mem)[0]
                | set(_world(mem).get('general_location_unknown') or ()))
        if used.get('general') in busy:
            return None          # still out: one outstanding exception at a time
        if _sorties(mem).get(used.get('step')):
            # The issued sortie actually left and its general is back or
            # lost: close the episode and re-arm the bounded wait.
            mem.pop('boss_last_general_used', None)
            mem['boss_last_general_since'] = now
            return None
        if used.get('since') == since:
            return None          # fired but never launched in this episode
    if now - since < ORDER_DISPATCH_STARVE_TICKS:
        return None
    owned, free, reading = conditions
    picked = _boss_last_general_source(mem, owned, free, reading)
    if picked is None:
        return None
    source, general = picked
    chapter = mem.get('chapter') or 0
    home, boss = chart.home_castle(chapter), chart.boss_castle(chapter)
    order = {'general': general, 'source': source, 'target': boss, 'cards': [],
             'after': None, 'purpose': 'attack', 'boss_last_general': True,
             'note': (f'暫定: 全城実測済みでneed=2を満たす城が無いため、'
                      f'ボス追跡のために{source}の最後の1将軍{general}を出す')}
    step = _stable_interim_step(state, rid, order)
    status = _plan_region(mem).get('orders') or {}
    if status.get(step) in RETIRED_ORDER_STATES:
        return None     # this exact order already ran its course
    order['step'] = step
    mem['boss_last_general_used'] = {'since': since, 'step': step,
                                   'general': general, 'source': source}
    _record(mem, 'boss_last_general_order', chart_step=step,
            strategy_variant='chart_adjust_pending', request_id=rid,
            choice='boss_last_general', confidence=None,
            general=general, source=source, target=boss, purpose='attack',
            deviation_reason='boss_last_general',
            observed_metric={'since': since, 'wait': now - since,
                             'boss_cell': list(reading.get('cell')),
                             'source_is_home': source == home},
            reason=('全城実測済みで need=2 を満たす城が無いため、ボス追跡のために'
                    + ('本城(source=home)の' if source == home else f'{source}の')
                    + '最後の1将軍を出す（ボスフェーズ限定・1エピソード1件）'))
    return order


def _mechanical_interim(mem, state, rid, digest, allow_sole=False):
    """Start the next deterministic sortie while no adjusted plan is pending.

    No model answers this: the first candidate from ``interim_candidates``
    goes out once the previous interim order is no longer waiting to start.
    An adjusted chart from the worker still replaces it when it is adopted.
    """
    interim = state.get('interim_order')
    status = _plan_region(mem).get('orders') or {}
    if (interim and _plan_region(mem).get('active') != interim['step']
            and status.get(interim['step']) is None
            and interim['step'] in (mem.get('order_start_tick') or {})):
        # A terminal status written outside ``_finish_order`` is pruned the
        # same way: a step that started and whose orders entry vanished has
        # run its course, so the interim slot is free for the next candidate.
        state['interim_order'] = None
        interim = None
    busy = (interim and status.get(interim['step']) in (None, 'pending')
            and _source(interim, mem) in _owned(mem)
            and routes.order_allowed(mem, interim, _source(interim, mem))
            # ``next_order`` never starts an order whose source list is closed
            # (read empty, no probe due); waiting on it held every other
            # candidate (g1075 2026-10-29 11:38-11:47, リグア retake).
            and _source_list_open(interim, mem))
    if (busy and interim.get('boss_last_general') is True
            and status.get(interim['step']) not in ('launched', 'launched_unconfirmed')
            and _boss_last_general_ready(mem) is None):
        # The exception's pre-conditions broke before its sortie launched:
        # release the slot rather than hold it forever (docich#5082).
        state['interim_order'] = None
        busy = None
    if busy:
        return
    candidates = interim_candidates(mem, allow_sole)
    if not candidates:
        order = _boss_last_general_order(mem, state, rid)
        if order is not None:
            state['interim_order'] = order
            return
        # A hold nobody can act on used to be silent (g530: sortie
        # stopped with zero evidence); record the starvation once per
        # request revision so diagnostics can see it.
        if state.get('interim_hold_digest') != digest:
            state['interim_hold_digest'] = digest
            _record(mem, 'chart_interim_hold', chart_step=None,
                    strategy_variant='chart_adjust_pending',
                    request_id=rid, choice=None, confidence=None,
                    jev_status='no_candidates',
                    deviation_reason='interim_no_candidates',
                    reason='奪還・攻撃・移動のいずれも作れないため暫定出撃を持てず調整チャートを待つ')
            from . import goals
            for goal in goals.pending(mem, {'retake', 'move'}):
                goals.note_attempt(mem, goal['kind'], 'unavailable', target=goal.get('target'))
        return
    # docich#4728: the step number used to grow with every rebuild
    # (I:5ae4d9:57 → :61 for the same ユージア→セレーネ retake), so the failed
    # status never carried over and the plan re-issued the same doomed sortie
    # forever. Name the interim step after the order itself: an identical
    # (purpose, source, target, general) keeps its step, and a failed one is
    # skipped instead of re-tried.
    def stable_step(order):
        return _stable_interim_step(state, rid, order)
    # A settled interim step must not be re-issued: the top candidate whose
    # step already read 'failed' was re-picked on every rebuild, so
    # ``chart_interim_order`` looped and the slot never advanced to the next
    # candidate (g1190 ch1v4: ゼウス イソ→イデ！ step I:381454:0115cf0a stayed
    # 'failed' while 16 identical orders were recorded and the month saw no
    # departure). Walk the candidates and take the first whose step is still
    # live; a settled step can only run again once its status is re-armed.
    picked = None
    for label, order in candidates.items():
        step = stable_step(order)
        if status.get(step) in RETIRED_ORDER_STATES:
            continue
        picked = (label, order, step)
        break
    if picked is None:
        # Every candidate's step already settled. Hold like the no-candidate
        # case (once per request revision); the stale-failure windows re-arm
        # the statuses before this slot can retry.
        if state.get('interim_hold_digest') != digest:
            state['interim_hold_digest'] = digest
            _record(mem, 'chart_interim_hold', chart_step=None,
                    strategy_variant='chart_adjust_pending',
                    request_id=rid, choice=None, confidence=None,
                    jev_status='all_settled',
                    deviation_reason='interim_all_settled',
                    reason='暫定候補の全注文が失敗・完了済みのため再発行せず調整チャートを待つ')
        return
    label, order, step = picked
    if interim and interim.get('step') == step:
        # The slot already holds this order: re-setting it would record the
        # same chart_interim_order again without changing anything.
        state['interim_order'] = {**order, 'step': step}
        return
    state['interim_order'] = {**order, 'step': step}
    if order.get('hero_hub_move') is True:
        _note_hero_hub_move(mem)
    if order.get('hub_first') is True and order.get('hero_hub_move') is not True:
        _note_hub_reinforce(mem)
    _record(mem, 'chart_interim_order', chart_step=step, strategy_variant='chart_interim_mechanical',
            request_id=rid, choice=label, confidence=None, general=order['general'],
            source=order['source'], target=order['target'], purpose=order.get('purpose'),
            deviation_reason='mechanical_chart',
            reason='LLM応答を待たず決定的候補の先頭から暫定出撃')


def _suppress_recent_failures(mem, orders):
    """Do not re-issue, at once, an order that just failed with that content.

    A rebuilt plan carries a new execution id for the same (source>target:
    purpose) step, so it looked new and was retried immediately; g1133
    2026-11-05 retried the boss order 96 times in ten minutes while no castle
    menu would open. The content stays failed until PLAN_STALE_TICKS passes.
    """
    now = int(mem.get('tick') or 0)
    recent = mem.get('failed_local_step') or {}
    if not recent:
        return
    status = _plan_region(mem).setdefault('orders', {})
    for order in orders:
        at = recent.get(order.get('step'))
        if type(at) is not int or now - at >= PLAN_STALE_TICKS:
            continue
        status[order['step']] = 'failed'
        _tally(mem, 'retry_suppressed')
    # Suppression settles the step: drop its plan context with it (#4054).
    drop_retired_step_context(mem)


NONBOSS_STEP_REARM_LIMIT = 3     # failed non-boss attempts re-armed per step per month


def _release_stale_failures(mem, orders, rid):
    """A failed non-boss step the rebuilt plan offers again is retried once the
    suppression window has passed.

    ``next_order`` skips a 'failed' step forever, and a rebuilt mechanical plan
    keeps the same execution id while the request id stays the same. Nothing
    ever cleared that status, so a single failed attempt removed the order —
    often the only route to the last enemy castle — for the rest of the
    situation. g1153 2026-11-08 (chapter 3, ドンダム the only enemy castle):
    the relay move that staffs イーピヨル failed once; イーピヨル then kept a
    single general, the only measured leg to ドンダム (イーピヨル→ドンダム)
    could never launch, and months advanced with no sortie at all.

    The retry waits out ``PLAN_STALE_TICKS`` (the window
    ``_suppress_recent_failures`` already uses) and is capped per month and
    step, so a genuinely impossible order cannot drain the army.
    """
    now = int(mem.get('tick') or 0)
    recent = mem.get('failed_local_step') or {}
    month = mem.get('month')
    status = _plan_region(mem).setdefault('orders', {})
    book = _plan_region(mem).setdefault('plan_step_rearm', {})
    for order in orders:
        if chart.is_boss_castle(order.get('target')):
            continue          # the boss keeps its own bounded re-arm below
        if unreadable_card_block.order_blocked(mem, order):
            continue          # a cancelled unreadable-kit attempt stays blocked for its window
        step = chart_adjust.execution_step(rid, order['step'])
        if status.get(step) != 'failed':
            continue
        at = recent.get(order['step'])
        if type(at) is int and 0 <= now - at < PLAN_STALE_TICKS:
            continue          # just failed: the suppression window spaces it
        entry = book.get(step)
        if not isinstance(entry, dict) or entry.get('month') != month:
            entry = {'month': month, 'count': 0}
        if entry['count'] >= NONBOSS_STEP_REARM_LIMIT:
            continue
        entry['count'] += 1
        book[step] = entry
        status[step] = 'pending'
        # The failed attempt's actor/kit/source choices are not receipts for
        # this one: a stale ``general_override`` (e.g. the ココット that was
        # recorded elsewhere) must not steer the retry. Sortie records stay —
        # an overdue move is still the only arrival evidence for its target.
        for key in RELEASE_KEYS:
            (mem.get(key) or {}).pop(step, None)
        for key in ('general_override', 'source_override', 'card_override'):
            (_plan_region(mem).get(key) or {}).pop(step, None)
        _plan_region(mem).setdefault('order_context', {}).pop(step, None)
        _plan_region(mem).setdefault('sortie_general', {}).pop(step, None)
        # ``launched_orders`` lives in the world region, not at the top level.
        (_world(mem).get('launched_orders') or {}).pop(step, None)
        _record(mem, 'plan_step_rearmed', chart_step=step, general=order.get('general'),
                target=order.get('target'),
                observed_metric={'count': entry['count'], 'month': month},
                reason='計画に残った失敗指示が再発射されず、出撃できないまま月が進むため、月内の上限付きで未発射に戻す')
    if len(book) > 32:
        for key in list(book)[:-32]:
            book.pop(key, None)
    return book


def _plan_has_foreign_source(mem, stored):
    """The stored plan still names a castle we no longer own.

    g1190 2026-11-17: the hub タタール fell while the plan's orders still sent
    every sortie from it (retake タタール→ネペンテ, move アルマムーン→タタール). The
    plan stayed adopted for 8,400 ticks while no order could launch.
    """
    chapter = mem.get('chapter') or 0
    owned = {c for c in _owned(mem) if c in (chart.castles(chapter) or {})}
    for order in stored.get('orders') or ():
        if not isinstance(order, dict):
            continue
        purpose = order.get('purpose')
        source = order.get('source')
        target = order.get('target')
        if purpose in ('retake', 'attack', 'move') and isinstance(source, str) and source not in owned:
            return True
        if purpose == 'move' and isinstance(target, str) and target not in owned:
            return True
    return False


def _carry_hero_permission(stored, orders):
    """Give a kept plan the hero-hub permission the rebuild now carries.

    The stored plan's orders are reused while their local steps match, so a
    flag added after they were adopted never reached the deploy flow (g1190
    2026-11-18 15:19: the kept hero order still lacked ``hero_hub_move`` and
    ``_move_general_pick`` refused the hero, sending ロックフォール instead —
    the hub never got its recruiting base, #4546).
    """
    changed = False
    for flag in ('hero_hub_move', 'hero_escort_move', 'corridor_hero'):
        granted = {o.get('local_step') or o.get('step') for o in orders
                   if o.get(flag) is True}
        for row in stored.get('orders') or ():
            if (isinstance(row, dict) and row.get('local_step') in granted
                    and row.get(flag) is not True):
                row[flag] = True
                changed = True
    return changed


def _grant_stored_hero_permission(mem, stored):
    """Restore the hero-hub permission on a plan adopted before it existed.

    A pending plan keeps ``_mechanical_chart`` on its early return all month,
    so a stored order can reach the deploy flow without ``hero_hub_move``;
    ``_move_general_pick`` then refuses the hero (g1190 2026-11-18 15:19-15:25:
    step A:b38abb1c:Ma4237a kept sending ロックフォール/チキータ/タピオカ to
    タタール while どうし stayed home — #4546). The only plan that names the
    hero for a move to the gateway hub is that owner's move.
    """
    hub = chart.hero_hub(mem.get('chapter') or 0)
    owned = _owned(mem)
    if not hub or not isinstance(stored, dict) or hub not in owned:
        return False
    changed = False
    for row in stored.get('orders') or ():
        if not (isinstance(row, dict) and row.get('general') == NAME
                and row.get('purpose') == 'move' and row.get('hero_hub_move') is not True):
            continue
        target = row.get('target')
        if target != hub:
            hop = routes.transfer_hop(mem, row.get('source'), hub, owned)
            if target != hop:
                continue
        row['hero_hub_move'] = True
        changed = True
    return changed


def _grant_stored_corridor_hero_permission(mem, stored):
    """Restore the chapter-9 gather permission on an already adopted plan.

    The boss gather rebuild marks its trusted forward hero move
    ``corridor_hero`` so deploy deliberately picks the hero instead of treating
    him as the general who must never leave. Validation and older adopted plans
    do not carry that internal marker; without this migration the same pending
    order is retried, refused, and reissued while the boss wave never starts
    (docich#6809).
    """
    if not isinstance(stored, dict) or stored.get('source') != 'mechanical':
        return False
    road = tuple(chart.corridor(mem.get('chapter') or 0) or ())
    if not road or any(castle not in _owned(mem) for castle in road):
        return False
    changed = False
    for row in stored.get('orders') or ():
        if not (isinstance(row, dict) and row.get('general') == NAME
                and row.get('purpose') == 'move'
                and row.get('corridor_hero') is not True):
            continue
        try:
            forward = road.index(row.get('target')) > road.index(row.get('source'))
        except ValueError:
            forward = False
        if not forward:
            continue
        row['corridor_hero'] = True
        changed = True
    return changed


def _restore_stored_mechanical_permissions(mem):
    """Migrate internal permissions on an already stored mechanical plan."""
    stored_plan = _plan_region(mem).get('chart_plan') or {}
    if _grant_stored_hero_permission(mem, stored_plan):
        _note_hero_hub_move(mem)    # the month's hero move already lives in the stored plan
    _grant_stored_corridor_hero_permission(mem, stored_plan)


def _mechanical_plan_order(order):
    copied = {**order, 'cards': list(order.get('cards') or ()),
              'after': order.get('after')}
    if (chart.is_boss_castle(copied.get('target'))
            and copied.get('purpose') is None
            and copied.get('roster_probe') is not True
            and copied.get('source_probe') is not True):
        copied['purpose'] = 'attack'
    return copied


BOSS_SOLE_STARVED_TICKS = 300       # observations (~7.5 min) before the bounded exception


def _boss_sole_recovery_due(mem):
    row = mem.get('boss_sole_starved')
    return (isinstance(row, dict) and row.get('chapter') == (mem.get('chapter') or 0)
            and type(row.get('since')) is int
            and int(mem.get('tick') or 0) - row['since'] >= BOSS_SOLE_STARVED_TICKS)


def _boss_source_consolidation(mem, rid, chapter, owned, boss_orders):
    """One bounded transfer that makes a boss source usable again.

    Only when the measured boss-only endgame has stayed sole-starved for
    BOSS_SOLE_STARVED_TICKS may one singleton donor empty its castle; that
    exception is chapter-scoped, starts at most BOSS_SOLE_CONSOLIDATION_LIMIT
    times, and is revalidated at the pre-flight and list gates. The boss source
    is the castle that keeps a defender after the boss wave leaves, so the
    bounded cost is the donor castle alone rather than an unconditional
    relaxation of "never empty a castle" (owner 2026-11-06). A castle with a
    real spare never needs this exception and remains with the ordinary planner.
    """
    if not boss_orders or chart.guard_free(chapter):
        return None
    if note_boss_sole_starved(mem) is None:
        return None   # ordinary boss-phase reinforcement remains with the normal planner
    garrison = _world(mem).get('garrison') or {}
    busy, inbound = _en_route(mem)
    busy = busy | set(_world(mem).get('general_location_unknown') or ())

    def free_at(castle):
        names = _known_residents(mem, garrison, castle)
        if names is None:
            return None
        return [g for g in dict.fromkeys(names or ()) if g not in busy]

    for boss in boss_orders:
        source = boss.get('source')
        if source not in owned or source in inbound:
            continue
        source_free = free_at(source)
        if source_free is None or len(source_free) >= 2:
            continue
        options = []
        for donor in sorted(owned - {source}):
            # Chapter 10 walks only the gather legs: a donor further away than
            # one leg would march straight into the terrain.
            if chapter == 10 and _ch10_boss_gather_target(mem, donor, owned) != source:
                continue
            free = free_at(donor)
            if not free:
                continue
            leg = {'purpose': 'move', 'source': donor, 'target': source}
            if not routes.order_allowed(mem, leg, donor):
                continue
            distance = _distance(chapter, donor, source)
            if len(free) == 1:
                general = free[0]
                # A non-hero donor is preferred; the hero remains the last resort
                # because the mechanical boss plan already expects him at the source.
                options.append((1 if general != NAME else 2, distance, donor, general))
        if not options:
            continue
        options.sort()
        row = mem.get('boss_sole_starved') or {}
        now = int(mem.get('tick') or 0)
        due = (type(row.get('since')) is int
               and now - row['since'] >= BOSS_SOLE_STARVED_TICKS)
        if not due or boss_sole_consolidation_used(mem, chapter) >= BOSS_SOLE_CONSOLIDATION_LIMIT:
            continue
        _, _, donor, general = options[0]
        order = {'step': f"C:{rid}:sole:{donor}>{source}",
                 'general': general, 'source': donor, 'target': source,
                 'cards': [], 'after': None, 'purpose': 'move',
                 'boss_consolidation': True,
                 'note': (f'暫定: ボス出撃元{source}を2将軍にするため'
                          f'{donor}から{_general_label(general)}を集める')}
        probe = dict(order)
        if not routes.order_allowed(mem, probe, donor):
            continue
        order['boss_sole_consolidation'] = True
        book = _boss_consolidation_book(mem, chapter)
        if order['step'] not in book['steps']:
            book['steps'].append(order['step'])
            del book['steps'][:-8]
            row = mem.get('boss_sole_starved') or {}
            _record(mem, 'boss_sole_consolidation', chart_step=order['step'],
                    general=general, source=donor, target=source,
                    observed_metric={'wait': int(mem.get('tick') or 0) - int(row.get('since') or 0),
                                     'used': boss_sole_consolidation_used(mem, chapter),
                                     'limit': BOSS_SOLE_CONSOLIDATION_LIMIT},
                    reason='ボスフェーズで全城が1将軍以下の膠着が上限時間を超えたため、'
                           '章内2回までの集約移動でボス出撃元を2将軍に戻す')
        return order
    return None


def _mechanical_boss_plan(mem, rid):
    """A deterministic boss plan once every non-boss castle is owned.

    The base chart's boss orders are gated on the hero standing at their
    source castles (non-site chapters) or on an unblocked companion source
    (Chapter 4 四季王 sites); when prerequisite moves failed or stale overrides
    pinned an empty home castle, next_order skipped them and interim
    candidates were empty. Build the open base boss orders (plus hero moves only
    on non-site chapters), clear stale conquest/override state, and let
    next_order/launch run them.
    """
    chapter = mem.get('chapter') or 0
    castles = set(chart.castles(chapter))
    if not castles:
        return False
    normal = {c for c in castles if not chart.is_boss_castle(c)}
    owned = _owned(mem)
    if not normal or not normal <= owned:
        return False
    base = list(chart.orders(chapter)) or list(chart.all_orders(chapter))
    boss_orders = [o for o in base if chart.is_boss_castle(o.get('target'))
                   and not _site_king_down(mem, o.get('target'))]
    if not boss_orders:
        return False
    plan_region = _plan_region(mem)
    status = plan_region.setdefault('orders', {})
    live = {step for step, sortie in ((mem.get('world') or {}).get('sorties') or {}).items()
            if isinstance(sortie, dict)
            and sortie.get('status') in ('en_route', 'launched_unconfirmed')}
    # Synthetic hero moves embed the request id in their step names. Reuse the
    # still-pending step for the same actor/leg across rebuilds; otherwise every
    # boss no-start replan adds another copy of the same move to ``plan.orders``.
    reusable_moves = {}
    previous_plan = plan_region.get('chart_plan') or {}
    for row in previous_plan.get('orders') or ():
        if not isinstance(row, dict):
            continue
        step = row.get('step')
        key = (row.get('general'), row.get('source'), row.get('target'))
        if (isinstance(step, str) and step.startswith('M:')
                and step not in live and status.get(step) in (None, 'pending')
                and all(isinstance(part, str) and part for part in key)):
            reusable_moves.setdefault(key, step)
    for order in base:
        step = order.get('step')
        if step in live:
            continue
        if (order.get('purpose') != 'move'
                and not chart.is_boss_castle(order.get('target'))
                and order.get('target') in owned
                and status.get(step) in (None, 'pending', 'launched')):
            # Already-conquered non-move conquest steps (e.g. 4-A1 once
            # ミヒラギアン is owned) must be settled done so neither _order nor
            # next_order re-attacks an owned castle.
            status[step] = 'done'
            continue
        if status.get(step) != 'launched':
            continue
        general = order.get('general')
        garrison = _world(mem).get('garrison') or {}
        at_target = (isinstance(general, str)
                     and general in (garrison.get(order.get('target')) or ()))
        if order.get('target') in owned and at_target:
            status[step] = 'done'
            _record(mem, 'mechanical_boss_step_settled', chart_step=step,
                    observed_metric={'target': order.get('target'), 'general': general},
                    reason='ボス前提移動は行先の在城名簿に本人を確認できたため到着済みとして閉じる')
        else:
            status[step] = 'pending'
    boss_actors = {o.get('general') for o in boss_orders if o.get('general')}
    boss_sources = {o.get('source') for o in boss_orders}
    ch10_gather = []
    if chapter == 10:
        busy_generals, _ = _en_route(mem)
        garrison_now = _world(mem).get('garrison') or {}
        for gather in _ch10_boss_gather_moves(mem, owned, garrison_now, busy_generals):
            source, target, general = gather['source'], gather['target'], gather['general']
            gather['step'] = reusable_moves.get((general, source, target),
                                                f"M:{rid}:{source}>{target}")
            ch10_gather.append(gather)
    consolidation = _boss_source_consolidation(mem, rid, chapter, owned, boss_orders)
    moves = [o for o in base
             if o.get('purpose') == 'move'
             and o.get('target') in boss_sources
             and o.get('general') in boss_actors]
    site_bosses = (chapter == 4 and all(o.get('target') in chart.boss_sites(4)
                                        for o in boss_orders))
    chosen = []
    seen = set()
    hero = next((o.get('general') for o in boss_orders if o.get('general')), None)
    garrison = _world(mem).get('garrison') or {}
    current = next((castle for castle, names in garrison.items()
                    if hero and hero in (names or ())), None)
    if not site_bosses and isinstance(hero, str) and isinstance(current, str):
        for boss in boss_orders:
            source = boss.get('source')
            if not isinstance(source, str):
                continue
            if current and current != source and chapter != 10:
                if routes.transfer_allowed(mem, current, source):
                    hops = ((current, source),)
                else:
                    route = routes.path(mem, current, source, owned)
                    hops = tuple(zip(route, route[1:])) if route else ()
                for hop_src, hop_dst in hops:
                    move_step = reusable_moves.get((hero, hop_src, hop_dst),
                                                   f"M:{rid}:{hop_src}>{hop_dst}")
                    if move_step not in seen:
                        seen.add(move_step)
                        chosen.append({'step': move_step, 'source': hop_src,
                                       'general': hero, 'target': hop_dst,
                                       'purpose': 'move', 'cards': [], 'after': None,
                                       'note': f'機械ボス移動 {hop_src}→{hop_dst}'})
            step = boss.get('step')
            if isinstance(step, str) and step not in seen:
                seen.add(step)
                chosen.append(boss)
            current = source
    else:
        for order in (*(() if site_bosses else moves), *boss_orders):
            step = order.get('step')
            if not isinstance(step, str) or step in seen:
                continue
            seen.add(step)
            chosen.append(order)
    for gather in ch10_gather:
        if gather['step'] not in seen:
            seen.add(gather['step'])
            chosen.append(gather)
    if not any(chart.is_boss_castle(o.get('target')) for o in chosen):
        return False
    if consolidation is not None:
        # The consolidation itself supplies the hero move when the hero is the
        # only singleton left to move; do not queue the same leg twice.
        duplicate = (consolidation.get('general'), consolidation.get('source'),
                     consolidation.get('target'), 'move')
        chosen = [o for o in chosen
                  if (o.get('general'), o.get('source'), o.get('target'), o.get('purpose')) != duplicate]
        chosen.insert(0, consolidation)
    plan_region = _plan_region(mem)
    plan_region['chart_plan'] = {
        'request_id': rid, 'source': 'mechanical',
        'orders': [_mechanical_plan_order(o) for o in chosen],
        'purchases': None, 'recruitment': None,
    }
    status = plan_region.setdefault('orders', {})
    override = plan_region.get('source_override')
    live = {step for step, sortie in ((mem.get('world') or {}).get('sorties') or {}).items()
            if isinstance(sortie, dict)
            and sortie.get('status') in ('en_route', 'launched_unconfirmed')}
    chosen_steps = {order.get('step') for order in chosen}
    for step, state in list(status.items()):
        if (isinstance(step, str) and step.startswith('M:')
                and step not in chosen_steps and step not in live
                and state in (None, 'pending', 'failed')):
            status.pop(step, None)
    for order in chosen:
        step = order['step']
        if status.get(step) in (None, 'failed'):
            status[step] = 'pending'
        elif status.get(step) == 'launched' and step not in live:
            general = order.get('general')
            garrison = _world(mem).get('garrison') or {}
            at_target = (isinstance(general, str)
                         and general in (garrison.get(order.get('target')) or ()))
            if order.get('target') in owned and at_target:
                status[step] = 'done'
                _record(mem, 'mechanical_boss_step_settled', chart_step=step,
                        observed_metric={'target': order.get('target'), 'general': general},
                        reason='ボス前提移動は行先の在城名簿に本人を確認できたため到着済みとして閉じる')
            else:
                status[step] = 'pending'
        if isinstance(override, dict) and chart.is_boss_castle(order.get('target')):
            over = override.get(step)
            if over and (over not in owned or garrison.get(over) == []
                         or _march_blocked(chapter, over, order['target'], owned)):
                override.pop(step, None)
    # Keep a map-activated chosen step; a rebuild must not clear the active
    # step between the activation hook and the launch.
    if plan_region.get('active') not in {o['step'] for o in chosen}:
        plan_region['active'] = None
    plan_region['attack'] = None
    _note_chart_plan_adoption(mem)
    _record(mem, 'mechanical_boss_plan', strategy_variant='mechanical_boss',
            chart_step=None,
            observed_metric={'chapter': chapter,
                             'steps': [o['step'] for o in chosen]},
            reason='通常城を全て確保済みのため、基本チャートのボス注文と将軍移動を機械的に計画する')
    return True


def _note_boss_candidate_gap(mem, candidates):
    """Classify a boss-only candidate list that contains no concrete wave.

    The safe stop (every measured candidate is eggless, or no source can
    keep a defender) must remain distinguishable from a planner/filter bug.
    This record is a bounded classification of the deterministic generator's
    input; it never changes the candidate list itself.
    """
    if not boss_only_phase(mem):
        return
    boss = chart.boss_castle(mem.get('chapter') or 0)
    orders = [o for o in (candidates or {}).values() if isinstance(o, dict)]
    boss_orders = [o for o in orders if o.get('target') == boss]
    concrete = [o for o in boss_orders if o.get('source_probe') is not True]
    key = 'boss_candidate_gap_seen'
    if concrete:
        mem.pop(key, None)
        return
    probes = [o.get('source') for o in boss_orders if o.get('source_probe') is True]
    chapter = mem.get('chapter') or 0
    owned = sorted(_owned(mem) & set(chart.castles(chapter)))
    # Mirror ``_boss_wave_pick``: once a road chapter is fully captured, only
    # the final corridor castle can legally launch at the moving boss.  Pairs
    # measured farther back are consolidation material, not evidence that the
    # wave generator/filter dropped a legal candidate (#6490).
    road = chart.corridor(chapter) or ()
    if road and chart.corridor_next(chapter, set(owned)) is None:
        owned = [c for c in owned if c == road[-1]]
    staging_phase = routes.staging_phase(mem)
    staging_castle = (chart.boss_staging(chapter) or {}).get('castle')
    if staging_phase == 'ready' and staging_castle:
        # ``_boss_wave_pick`` can only use the staging castle in this phase;
        # staffed pairs elsewhere are deliberately not legal boss sources.
        owned = [c for c in owned if c == staging_castle]
    busy = _en_route(mem)[0]
    unknown = set(_world(mem).get('general_location_unknown') or ())
    garrison = _world(mem).get('garrison') or {}
    pair_sources, spent_sources, rechecks = [], [], []
    for castle in owned:
        free = [g for g in _known_residents(mem, garrison, castle) or ()
                if g not in busy and g not in unknown]
        spares = _spares(free, {NAME} if _hero_egg_broken(mem) else (),
                         len(owned) == 1)
        if len(set(free)) >= 2 and spares:
            pair_sources.append(castle)
            if all(_boss_companion_unfit(mem, g) for g in spares):
                spent_sources.append(castle)
        if _source_location_recheck_due(mem, castle):
            rechecks.append(castle)
    if probes:
        kind = 'probe_prioritized'
        reason = 'ボス出撃の合法候補を作る前に、所在地・名簿を測るprobeを優先する'
    elif staging_phase == 'gathering':
        kind = 'staging_gathering'
        reason = 'chapter12のボス拠点へ主人公と追従将軍を集めているため、拠点確立までボス波を出さない設計どおりの待機である'
    elif pair_sources and len(spent_sources) == len(pair_sources):
        kind = 'no_legal_candidate_measured_spent_egg'
        reason = '送出可能な候補は全て卵使用回数ゼロのため、回復・再測定を待って停止する'
    elif pair_sources:
        kind = 'boss_candidate_filtered'
        reason = '2名以上の確認済み守備があるのにボス波候補が残らないため、候補生成または最終filterの失敗として記録する'
    elif staging_phase == 'ready' and staging_castle:
        kind = 'staging_source_unstaffed'
        reason = 'ボス拠点がreadyだが、拠点に守備を残して送れる確認済み将軍がいないため、集結/名簿確認を待つ'
    elif rechecks:
        kind = 'location_recheck_not_generated'
        reason = '所在地不明の将軍を確かめるprobeが必要なのに候補へ出ていないため、候補生成失敗として記録する'
    else:
        kind = 'no_sendable_source'
        reason = 'ボスへ送っても守備を残せる城が測定上ないため、移動・集約・月次回復を待ち出撃は強行しない'
    observed = {'kind': kind, 'probe_sources': probes[:8],
                'staging_phase': staging_phase, 'staging_castle': staging_castle,
                'pair_sources': pair_sources[:8],
                'spent_sources': spent_sources[:8],
                'location_rechecks': rechecks[:8]}
    signature = repr(observed)
    now = int(mem.get('tick') or 0)
    seen = mem.get(key) if isinstance(mem.get(key), dict) else {}
    if (seen.get('signature') == signature and type(seen.get('tick')) is int
            and 0 <= now - int(seen['tick']) < BOSS_NO_START_REPLAN_TICKS):
        return
    mem[key] = {'signature': signature, 'tick': now}
    _record(mem, 'boss_candidate_gap', chart_step=None,
            observed_metric=observed, reason=reason)


def _mechanical_chart(mem, state, rid, digest, *, force_boss_replan=False):
    """Construct and adopt a full chart mechanically (no LLM answer)."""
    _restore_stored_mechanical_permissions(mem)
    if _plan_pending(mem) and not force_boss_replan:
        return
    allow_sole = False   # no castle is ever emptied (owner 2026-11-06)
    stored = _plan_region(mem).get('chart_plan') or {}
    if stored and _plan_has_foreign_source(mem, stored):
        _record(mem, 'chart_plan_invalidated',
                observed_metric={'orders': [o.get('step') for o in stored.get('orders') or ()
                                            if isinstance(o, dict)][:6]},
                reason='計画が自軍でない城を出撃元/移動先にしているため破棄して組み直す')
        _plan_region(mem)['chart_plan'] = None
        stored = {}
    if stored.get('source') == 'mechanical' and stored.get('request_id') != rid:
        # docich#4714: a mechanical plan whose request_id no longer matches the
        # state is stale, and keeping it pins orders the state has outgrown —
        # ch6 20-x held オケアナ→ボス(エシャロット) for many minutes while the
        # castle's list read ビーツ/ポセイドン/ゼウス, so the boss never started.
        # Drop it so the rebuilt plan re-picks a measured actor (v1211).
        _record(mem, 'chart_plan_stale_request',
                observed_metric={'stored': stored.get('request_id'),
                                 'current': rid},
                reason='計画のrequest_idが現在の状態と一致しないため破棄して組み直す')
        _plan_region(mem)['chart_plan'] = None
        stored = {}
    preserved = (stored if force_boss_replan and stored.get('source') == 'mechanical'
                 and stored.get('request_id') == rid else None)
    if stored.get('request_id') == rid and stored.get('source') == 'mechanical':
        # Even within the same month, rebuild an exhausted mechanical chart
        # against the current garrison and in-flight sorties (keep defenders).
        # A forced boss-only rebuild may still be holding useful non-boss
        # housekeeping; restore it below when no valid boss replacement exists.
        _plan_region(mem)['chart_plan'] = None
    # A previously adopted LLM chart with no startable orders must also be
    # replaced by a new full mechanical plan, not just one interim sortie.
    # Keep it until a valid replacement exists; the fallback can still act
    # when candidate generation fails.
    # The same situation rebuilds the same candidate list on every call, and
    # re-adopting it recorded the same plan over and over (g1133 2026-11-05:
    # 487 identical chart_adjust_applied records). Keep the stored plan when
    # the rebuilt content is identical: nothing about it changed. The stored
    # orders carry their execution id, so the comparison uses each order's
    # ``local_step`` — the execution id is derived from the request and never
    # equals the local id the rebuild produces (#3729).
    previous_local = [o.get('local_step') for o in stored.get('orders') or ()]
    if _boss_sole_recovery_due(mem) and _mechanical_boss_plan(mem, rid):
        return   # boss progress outranks rear-castle shuffles once the exception is due
    candidates = interim_candidates(mem, allow_sole=allow_sole)
    _note_boss_candidate_gap(mem, candidates)
    if not candidates:
        if _mechanical_boss_plan(mem, rid):
            return
        if preserved is not None:
            _plan_region(mem)['chart_plan'] = preserved
        _mechanical_interim(mem, state, rid, digest, allow_sole=allow_sole)
        return
    chapter = mem.get('chapter') or 0
    orders = []
    used = set()
    for label, order in candidates.items():
        orders.append({
            'step': _mechanical_step(order, used, mem),
            'general': order['general'],
            'source': order['source'],
            'target': order['target'],
            'cards': list(order.get('cards') or ()),
            'after': order.get('after'),
            'purpose': order.get('purpose'),
            'note': order.get('note') or '',
            **({'source_probe': True} if order.get('source_probe') is True else {}),
            **({'roster_probe': True} if order.get('roster_probe') is True else {}),
            # The plan's order dict only copies known fields; the hero-hub
            # move permission has to survive this rebuild or startable()
            # rejects the move as hero_not_dispatchable (g1190 2026-11-18:
            # the hero stayed at home while the plan named only attacks).
            **({'hero_hub_move': True} if order.get('hero_hub_move') is True else {}),
            **({'hero_escort_move': True} if order.get('hero_escort_move') is True else {}),
            # The promoted hub reinforcement keeps its flag so a later replan
            # does not mint a second promoted move while this one is queued.
            **({'hub_first': True} if order.get('hub_first') is True else {}),
            **({'thin_garrison': True} if order.get('thin_garrison') is True else {}),
            # The chapter-9 boss gather's trusted hero move has to reach deploy
            # as such; otherwise the generic picker refuses the named hero and
            # the same move is reissued without ever starting the boss wave.
            **({'corridor_hero': True} if order.get('corridor_hero') is True else {}),
            # 通常キット marker も known-field のコピーで運ぶ (validate後の復元は下記)。
            **({'kit_policy': 'normal_sortie'} if order.get('kit_policy') == 'normal_sortie' else {}),
        })
    _suppress_recent_failures(mem, orders)
    # Owner 2026-12-09: 計画後にチェックして棄却するのは無駄、停滞の原因になる.
    # A mechanical plan is never refused as a whole. Orders the chart
    # validation cannot accept are left out one by one (and recorded, so the
    # generator gap stays visible), and a list longer than MAX_ORDERS is
    # trimmed by priority: boss waves and the month's hero-hub move first,
    # then the remaining rows in candidate order. (docich#6483: 6 boss waves +
    # 15 gather moves used to be refused whole and the boss never started.)
    accepted, dropped = chart_adjust.acceptable_orders(chapter, orders)
    orders = accepted
    trimmed = []
    if len(orders) > chart_adjust.MAX_ORDERS:
        # The first retake of each lost castle and the thin-garrison moves
        # outrank the boss waves: they stand before them in the plan, and a
        # cut that dropped them would leave only boss orders again.
        # A retake that keeps failing to launch stays behind them, as planned.
        vital_ids = set()
        vital_targets = {c for c, steps in _failed_retakes(mem).items()
                         if len(steps) >= RETAKE_STALL_FAILS}
        for o in orders if mem.get('chapter') in routes.HERO_GUARD_CHAPTERS else ():
            if o.get('thin_garrison') is True:
                vital_ids.add(id(o))
            elif (o.get('purpose') == 'retake' and o.get('source_probe') is not True
                    and o.get('target') not in vital_targets):
                vital_targets.add(o.get('target'))
                vital_ids.add(id(o))

        def _protected(o):
            # 第11・12話の通常攻撃・奪還も保護する（16件超過時に波状攻撃が先に落ちて
            # 「押し出し・出撃増」と逆になるため。2026-12-14 / 2026-12-21）。
            return (chart.is_boss_castle(o.get('target')) or o.get('hero_hub_move') is True
                    or o.get('hero_escort_move') is True
                    or id(o) in vital_ids
                    or (mem.get('chapter') in (11, 12) and o.get('purpose') in ('attack', 'retake')))
        protected = [o for o in orders if _protected(o)]
        rest = [o for o in orders if not _protected(o)]
        keep = protected[:chart_adjust.MAX_ORDERS]
        if mem.get('chapter') in (11, 12) and rest:
            # 保護対象（ボス波・第11・12話の攻撃/奪還）だけで枠が埋まると、追従・中継の
            # 移動が全て落ちて滞留が戻る（2026-12-14 レビュー必須3）。移動系の
            # 確保枠は保護対象の件数によらず単調に reserve 件確保する（従来条件では
            # 保護15件で1件・16件で4件という崖があった。レビュー必須5）。
            reserve = min(4, len(rest))
            if len(protected) > chart_adjust.MAX_ORDERS - reserve:
                hard = [o for o in protected if id(o) in vital_ids]
                hard += [o for o in protected if id(o) not in vital_ids and (
                        chart.is_boss_castle(o.get('target')) or o.get('hero_hub_move') is True
                        or o.get('hero_escort_move') is True)]
                soft = [o for o in protected if id(o) not in vital_ids
                        and not (chart.is_boss_castle(o.get('target'))
                                or o.get('hero_hub_move') is True
                                or o.get('hero_escort_move') is True)]
                soft_room = max(0, chart_adjust.MAX_ORDERS - reserve - len(hard))
                keep = (hard + soft[:soft_room] + rest[:reserve] + soft[soft_room:])
                keep = keep[:chart_adjust.MAX_ORDERS]
        room = chart_adjust.MAX_ORDERS - len(keep)
        if room > 0:
            _kept_ids = {id(o) for o in keep}
            keep += [o for o in rest if id(o) not in _kept_ids][:room]
        allowed_ids = {id(o) for o in keep}
        trimmed = [o.get('step') for o in orders if id(o) not in allowed_ids]
        orders = [o for o in orders if id(o) in allowed_ids]
    if dropped or trimmed:
        # The same situation rebuilds the same plan on every call; record each
        # distinct drop/trim once per window, not on every rebuild (g1133:
        # 487 identical records).
        observed = {'dropped': dropped[:8], 'dropped_count': len(dropped),
                    'trimmed': trimmed[:8], 'trimmed_count': len(trimmed)}
        signature = repr(observed)
        now = int(mem.get('tick') or 0)
        seen = mem.get('mechanical_order_dropped_seen')
        seen = seen if isinstance(seen, dict) else {}
        if not (seen.get('signature') == signature and type(seen.get('tick')) is int
                and 0 <= now - int(seen['tick']) < BOSS_NO_START_REPLAN_TICKS):
            mem['mechanical_order_dropped_seen'] = {'signature': signature, 'tick': now}
            _record(mem, 'mechanical_order_dropped', chart_step=None,
                    observed_metric=observed,
                    reason='検証で受理できない注文と上限超過分だけを外し、残りの計画は採用する')
    if not orders:
        if preserved is not None:
            _plan_region(mem)['chart_plan'] = preserved
        _mechanical_interim(mem, state, rid, digest, allow_sole=allow_sole)
        return
    # Failed steps the plan still offers are retried after their bounded
    # windows. This runs even when the rebuilt plan is identical: that is the
    # stuck case, and the early return below would otherwise skip both re-arms
    # and leave the one failing order (often the only route left) dead for as
    # long as the situation lasts.
    _release_stale_failures(mem, orders, rid)
    _rearm_failed_boss_steps(mem, orders, rid)
    # A kept plan still needs its stale 'launched' steps released: the early
    # return below must not make an in-flight marker permanent (#3729).
    _release_stale_steps(mem, [chart_adjust.execution_step(rid, o['step']) for o in orders])
    from .orders import _clear_stale_pending_overrides
    if (stored.get('source') == 'mechanical' and previous_local
            and None not in previous_local
            and [o['step'] for o in orders] == previous_local):
        _carry_hero_permission(stored, orders)
        _plan_region(mem)['chart_plan'] = stored
        _clear_stale_pending_overrides(mem)
        if any(o.get('hero_hub_move') is True for o in stored.get('orders') or ()):
            _note_hero_hub_move(mem)
        if any(o.get('hub_first') is True and o.get('hero_hub_move') is not True
               for o in stored.get('orders') or ()):
            _note_hub_reinforce(mem)
        mem.setdefault('chart_plan_tick', int(mem.get('tick') or 0))
        _plan_region(mem).setdefault('chart_plan_adopted_at', time.time())
        state.pop('interim_order', None)
        return
    doc = {'schema': chart_adjust.SCHEMA, 'chapter': chapter, 'request_id': rid,
           'source': 'mechanical', 'orders': orders, 'purchases': None,
           'recruitment': None}
    try:
        validated = chart_adjust.validate(doc)
    except ValueError:
        if preserved is not None:
            _plan_region(mem)['chart_plan'] = preserved
        _mechanical_interim(mem, state, rid, digest, allow_sole=allow_sole)
        return
    # Validation deliberately drops internal-only permissions. Restore the
    # trusted mechanical permission by local step, never from external plans.
    hero_steps = {o['step'] for o in orders if o.get('hero_hub_move') is True}
    hero_escort_steps = {o['step'] for o in orders if o.get('hero_escort_move') is True}
    hub_first_steps = {o['step'] for o in orders if o.get('hub_first') is True}
    hub_reinforce_steps = {o['step'] for o in orders
                           if o.get('hub_first') is True and o.get('hero_hub_move') is not True}
    corridor_hero_steps = {o['step'] for o in orders if o.get('corridor_hero') is True}
    normal_sortie_steps = {o['step'] for o in orders if o.get('kit_policy') == 'normal_sortie'}
    validated = dict(validated, request_digest=digest, orders=[
        {**o,
         **({'hero_hub_move': True} if o['step'] in hero_steps else {}),
         **({'hero_escort_move': True} if o['step'] in hero_escort_steps else {}),
         **({'hub_first': True} if o['step'] in hub_first_steps else {}),
         **({'corridor_hero': True} if o['step'] in corridor_hero_steps else {}),
         **({'kit_policy': 'normal_sortie'} if o['step'] in normal_sortie_steps else {})}
        for o in validated['orders']])
    _adopt_plan(mem, validated, rid)
    if hero_steps:
        _note_hero_hub_move(mem)
    if hub_reinforce_steps:
        _note_hub_reinforce(mem)


def _mechanical_step(order, used, mem=None):
    """Local step id named by what the order does, not by its list position.

    g1097 2026-11-03: the plan is rebuilt whenever gold, month or an order
    state changes, under the same request id while the captures are unchanged
    (and again hours later when the situation recurs). Positional ids M1..Mn
    then named different orders each time: M3 (クロチェット retake) inherited
    'launched' from an earlier M3 (a move to アイアイエー) and never ran, M1
    (カルーン) stayed 'launched' for 6.5 hours, so only the one order whose id
    was unused went out at a time. The id must identify the order's content.
    """
    key = '%s>%s:%s' % (order.get('source'), order.get('target'), order.get('purpose') or '')
    if order.get('roster_probe') is True:
        # A read-only roster probe verifies an arrival and then finishes
        # 'done'; the sortie it verifies must not share that execution id or
        # it would inherit the finished status and never start. The dispatch
        # tick separates one arrival check from the next, so a later transfer
        # into the same castle is probed again.
        key += ':probe'
        if mem is not None:
            ticks = [s.get('tick') for _, s in routes.unread_dispatches(mem, order.get('source'))
                     if isinstance(s, dict)]
            stamp = max((t for t in ticks if type(t) is int), default=None)
            if stamp is None:
                read_tick = (_world(mem).get('garrison_tick') or {}).get(order.get('source'))
                stamp = read_tick if type(read_tick) is int else 0
            key += ':' + str(stamp)
    if (mem is not None and chart.is_boss_castle(order.get('target'))
            and _boss_wave_in_flight(mem, order.get('target')) >= 1):
        # 章末のボスは行軍中でも次の隊を出す（owner 2026-11-04）。同じ出撃元と
        # 目的のままだと、1隊目の行軍中に作った次の隊が同じstep名になり、
        # launchedのまま再発行されない。2隊目以降だけ将軍まで含めて別の指示に
        # する（1隊目は従来どおり位置に依存しないidを保つ）。
        key += ':' + str(order.get('general') or '')
    elif (mem is not None and mem.get('chapter') == 12
            and order.get('roster_probe') is not True):
        # 第12話は同じ区間へ複数名を連続で押し出すため、行軍中の同区間移動が
        # ある間は将軍名で step を分ける（MOVE_ANY_GENERAL には付けない）。判定窓は
        # _release_stale_steps と同じ _arrival_limit に揃える（従来の800tick固定では
        # 800〜1600tickの間に launched の step と衝突して not_pending で止まる）。
        from .orders import _arrival_limit
        now = int(mem.get('tick') or 0)
        # 宛先は _sortie_reserved_target で解決する（launched_unconfirmed は
        # target=None で書かれ、宛先は launched_orders の snapshot にある）。
        matching = [s for step_id, s in _sorties(mem).items()
                    if isinstance(s, dict)
                    and s.get('status') in ('en_route', 'launched_unconfirmed')
                    and s.get('source') == order.get('source')
                    and _sortie_reserved_target(mem, step_id, s) == order.get('target')
                    and type(s.get('tick')) is int
                    and 0 <= now - s['tick'] < _arrival_limit(mem, s)]
        if matching:
            # MOVE_ANY_GENERAL（プローブ）には suffix を付けない。発射後に tick が
            # 変わると id が不安定になり、二重発射と失敗抑止のすり抜けを招くため
            # （2026-12-14 レビュー必須4）。名前付き将軍だけを分ける。
            general = order.get('general')
            if general and general != MOVE_ANY_GENERAL:
                key += ':' + str(general)
    step = 'M' + hashlib.sha1(key.encode()).hexdigest()[:6]
    while step in used:
        step = 'M' + hashlib.sha1((step + key).encode()).hexdigest()[:6]
    used.add(step)
    return step


RELEASE_KEYS = ('general_override', 'source_override', 'card_override', 'rare_card_kit',
                'strong_card_kit', 'dropper_card_kit',
                'sortie_actor_miss', 'launched_orders', 'target_cancel')


def _release_stale_steps(mem, steps):
    """An order the plan offers again is not in flight: forget its old 'launched'.

    The candidates exclude every target with a recent unit en route, so a step
    marked launched whose sortie is not marching any more (arrived, overdue,
    never recorded) describes an earlier attempt. Keeping it made the order
    unstartable for as long as the situation id stayed the same.

    The wait is the same one the overdue path uses (_arrival_limit). It was
    BOSS_ARRIVAL_LIMIT (800) here while a chapter-6 boss march is allowed
    MARCH_ARRIVAL_CAP (1600), so every plan rebuild released a boss march at
    20 minutes and sent a second general after an army still walking (g1133
    2026-11-05: plan_step_released for ポセイドン's boss march at age 872,
    then ブレッツェル was sent on the same step).
    """
    from .orders import (_arrival_limit, clear_sortie_launch_priority,
                         _drop_spent_sortie_attempt, _queue_overdue_location_recheck)
    now = int(mem.get('tick') or 0)
    status = _plan_region(mem).setdefault('orders', {})
    for step in steps:
        if status.get(step) != 'launched':
            continue
        sortie = _sorties(mem).get(step) or {}
        if (sortie.get('status') in ('en_route', 'launched_unconfirmed')
                and type(sortie.get('tick')) is int
                and 0 <= now - sortie['tick'] < _arrival_limit(mem, sortie)):
            continue
        for key in RELEASE_KEYS:
            (mem.get(key) or {}).pop(step, None)
        for key in ('general_override', 'source_override', 'card_override'):
            (_plan_region(mem).get(key) or {}).pop(step, None)
        _plan_region(mem).setdefault('order_context', {}).pop(step, None)
        _plan_region(mem).setdefault('sortie_general', {}).pop(step, None)
        _drop_spent_sortie_attempt(mem, step)
        clear_sortie_launch_priority(mem, step)
        # Owner 2026-11-05: a released attempt must not leave its march behind.
        # グレナデン stayed launched_unconfirmed for 5971 observations while
        # every plan kept the step, so the expiry's "planned" guard never let
        # it go and his name stayed out of every wave.
        if isinstance(sortie, dict) and sortie.get('status') in (
                'en_route', 'launched_unconfirmed', 'overdue'):
            # A released chart step does not prove that the old actor
            # returned to its source. Recheck the actor's actual location at
            # the next monthly named-status pass instead of adding a phantom
            # garrison member (the newly pending step can choose a real spare).
            _queue_overdue_location_recheck(mem, sortie)
            _sorties(mem).pop(step, None)
            general, source = sortie.get('general'), sortie.get('source')
            _record(mem, 'sortie_record_expired', chart_step=step, general=general,
                    observed_metric={'general': general, 'source': source,
                                     'age': now - sortie['tick']
                                     if type(sortie.get('tick')) is int else None},
                    reason='解放した指示の行軍記録を破棄し、将軍の所在地を月次確認で再取得する')
        elif (isinstance(sortie, dict) and sortie.get('status') == 'arrived'
              and sortie.get('transit_to')):
            # docich#6483: a stale transit-arrival residue at an own castle
            # must not stay bound to the step the plan re-issues. Plain
            # 'arrived' records without ``transit_to`` (e.g. a boss or ch4
            # site entry whose battle is still running) stay intact for
            # ``judgment.battle._battle_context``.
            _sorties(mem).pop(step, None)
            _record(mem, 'sortie_record_expired', chart_step=step,
                    general=sortie.get('general'),
                    observed_metric={'general': sortie.get('general'),
                                     'source': sortie.get('source'),
                                     'status': sortie.get('status'),
                                     'transit_to': sortie.get('transit_to')},
                    reason='解放した指示に中継到着状態の古い出撃記録が残っていたため破棄する')
        status[step] = 'pending'
        _record(mem, 'plan_step_released', chart_step=step,
                observed_metric={'sortie_status': sortie.get('status'), 'general': sortie.get('general'),
                                 'target': sortie.get('target'),
                                 'age': (now - sortie['tick']) if type(sortie.get('tick')) is int else None},
                reason='計画が再び出した指示に、行軍中でない過去の「出撃済み」が残っていたため未発射に戻す')


def _rearm_failed_boss_steps(mem, orders, rid):
    """Re-arm a failed boss step so the chapter end keeps taking sorties.

    g1133 2026-11-04: the departure marker was never observed after アテナ's
    boss sortie (16:18) and the retry hit LAUNCH_MISS_LIMIT at 16:22, so the
    mechanical step stayed 'failed'. The plan is rebuilt every observation
    under the same request id and offers that step again; ``next_order``
    skips a failed step, so no boss sortie was planned for 40+ minutes while
    ten castles sat owned and the army waited at home.

    Only the boss is re-armed, and only within a per-month budget and
    cooldown: a genuinely unreachable target must not drain the army forever.
    """
    status = _plan_region(mem).setdefault('orders', {})
    now = int(mem.get('tick') or 0)
    month = mem.get('month')
    rearmed = mem.get('boss_step_rearm')
    if not isinstance(rearmed, dict):
        rearmed = mem['boss_step_rearm'] = {}
    for order in orders:
        if not chart.is_boss_castle(order.get('target')):
            continue
        step = chart_adjust.execution_step(rid, order['step'])
        if status.get(step) != 'failed':
            continue
        entry = rearmed.get(step)
        if not isinstance(entry, dict) or entry.get('month') != month:
            entry = {'month': month, 'count': 0, 'tick': now - BOSS_STEP_REARM_COOLDOWN}
        if entry['count'] >= BOSS_STEP_REARM_LIMIT:
            continue
        if now - entry['tick'] < BOSS_STEP_REARM_COOLDOWN:
            continue
        entry['count'] += 1
        entry['tick'] = now
        rearmed[step] = entry
        # docich#6483: re-arming must drop terminal residue (e.g. an own-castle
        # transit arrival) and stale picker overrides, while preserving an
        # still-marching ('en_route' / 'launched_unconfirmed') record and its
        # ``world.launched_orders`` kit snapshot in case the unconfirmed march
        # enters the boss castle late (g1133 / g460).
        from .orders import (_drop_spent_sortie_attempt, clear_sortie_launch_priority)
        stale = _sorties(mem).get(step)
        in_flight = (isinstance(stale, dict)
                     and stale.get('status') in ('en_route', 'launched_unconfirmed'))
        (_plan_region(mem).get('general_override') or {}).pop(step, None)
        _drop_spent_sortie_attempt(mem, step)
        clear_sortie_launch_priority(mem, step)
        if not in_flight:
            for key in RELEASE_KEYS:
                (mem.get(key) or {}).pop(step, None)
            for key in ('source_override', 'card_override'):
                (_plan_region(mem).get(key) or {}).pop(step, None)
            _plan_region(mem).setdefault('order_context', {}).pop(step, None)
            _plan_region(mem).setdefault('sortie_general', {}).pop(step, None)
            (_world(mem).get('launched_orders') or {}).pop(step, None)
            if isinstance(stale, dict):
                _sorties(mem).pop(step, None)
        recent = mem.get('failed_local_step')
        if isinstance(recent, dict):
            recent.pop(order['step'], None)
        status[step] = 'pending'
        _record(mem, 'plan_step_rearmed', chart_step=step, general=order.get('general'),
                target=order.get('target'),
                observed_metric={'count': entry['count'], 'month': month},
                reason='ボス指示が発射未確認の上限で失敗のまま再計画され続け、出撃が止まるため、月内の上限付きで未発射に戻す')
    if len(rearmed) > 32:
        for key in list(rearmed)[:-32]:
            rearmed.pop(key, None)
    return rearmed


def _adjust_situation(mem):
    """Where the generals are, for the adjusted-chart request.

    g421 (e7df88f1): the LLM chart sent F2/F3/F5 with generals that were not
    in their source castles (it was never told who stood where) and each
    order failed at the castle menu. The request now carries the recorded
    garrisons, marching generals and lost castles so the worker can prompt
    with them and drop orders that cannot start.
    """
    now = int(mem.get('tick') or 0)
    # Same bound as _en_route: an unread arrival stops counting as marching.
    marching = sorted({(s['general'], s.get('target')) for s in _sorties(mem).values()
                       if s.get('status') in ('en_route', 'launched_unconfirmed') and s.get('general')
                       and s.get('tick') is not None and now - int(s['tick']) < SORTIE_BUSY_TICKS},
                      key=str)
    # An unread castle may be stored as None; the situation digest still has
    # to serialise (owner 2026-11-05: probing unread lists must not crash it).
    # A castle read only as a full page contributes its confirmed lower
    # bound, so ``startable`` can confirm the page's own generals at their
    # castle without the page ever claiming the roster (docich#3997).
    recorded = _world(mem).get('garrison') or {}
    partial = _world(mem).get('garrison_partial') or {}
    situation_garrison = {}
    for castle in sorted(set(recorded) | set(partial)):
        names = _known_residents(mem, recorded, castle)
        if (mem.get('chapter') or 0) == 12:
            # 第12話: 計画層は sender_residents（最新解決）で選ぶため、startable の
            # 確認名簿も完全読みと1ページ読みの和集合にする（どちらか一方への置換では
            # ページ外の将軍を取りこぼす。2026-12-14 レビュー必須2の残り）。
            names = sorted(set(names or ()) | set(_partial_residents(mem, castle) or ()))
        # An unread castle still serialises as [] (see the comment above);
        # only its confirmed lower bound is ever added, never a roster claim.
        situation_garrison[castle] = sorted(names or ())
    return {'garrison': situation_garrison,
            'chapter': mem.get('chapter'),
            'owned': sorted(_owned(mem)),
            'lost': sorted(mem.get('lost') or []), 'home_lost': bool(mem.get('home_lost')),
            'en_route': [{'general': g, 'target': t} for g, t in marching],
            'card_stock': dict(sorted((mem.get('card_stock') or {}).items()))}


def _supersede_unstarted_steps(mem, new_orders):
    """Retire the previous plan's steps that never started.

    A replaced plan must not leave its unstarted steps standing: they would
    keep naming a general who already sortied under the new plan (g1163
    chapter 8 2026-11-09: A:046e819d:M5f4f03 stayed pending while
    A:8e54a3af:M5f4f03 was already launched). Only a step with no sortie of its
    own is superseded; anything launched keeps its own lifecycle.
    """
    previous = (_plan_region(mem).get('chart_plan') or {}).get('orders') or []
    statuses = _plan_region(mem).setdefault('orders', {})
    sorties_now = _sorties(mem)
    keep = {o.get('step') for o in new_orders if isinstance(o, dict)}
    superseded = []
    for old_order in previous:
        step = old_order.get('step') if isinstance(old_order, dict) else None
        if not isinstance(step, str) or step in keep:
            continue
        if statuses.get(step) in (None, 'pending') and step not in sorties_now:
            statuses[step] = 'superseded'
            superseded.append(step)
    if superseded:
        _record(mem, 'plan_steps_superseded', observed_metric={'steps': superseded[:8]},
                expected_metric={'pending_generals': 0},
                reason='計画が差し替わったため、未発射の旧手順を破棄して同じ将軍の二重計画を防ぐ')
    return superseded


def _adopt_plan(mem, doc, rid):
    """Adopt a validated adjusted chart as the plan, with per-generation step ids."""
    orders = []
    for o in doc['orders']:
        cards = list(o['cards'])
        # Adjusted charts validate card names, not the live inventory. Mirror
        # the interim planner's stock fallback before adoption; otherwise all
        # suggested cards can be dropped at the menu and the sortie still
        # launches empty (#5282). Explicitly cardless orders, staging moves,
        # and boss kits retain their dedicated behavior.
        stock_filtered = bool(cards and o.get('purpose') != 'move'
                              and not o.get('source_probe') and not o.get('roster_probe')
                              and o.get('kit_policy') != 'normal_sortie'
                              and not chart.is_boss_castle(o['target']))
        wanted_cards = list(cards) if stock_filtered else None
        if stock_filtered:
            cards = _stock_cards(mem, cards, general=o.get('general'))
        orders.append({**o, 'step': chart_adjust.execution_step(rid, o['step']),
                       'local_step': o['step'], 'cards': cards,
                       **({'stock_wanted_cards': wanted_cards}
                          if wanted_cards is not None and not cards else {}),
                       'after': list(o['after']) if o['after'] else None})
    garrison = _world(mem).get('garrison') or {}
    for order in orders:
        present = garrison.get(order['source'])
        if (order.get('source_probe') is True and order.get('roster_probe') is not True
                and _singleton_probe_must_be_read_only(
                    present, mem.get('chapter'), order.get('purpose'), order.get('target'))):
            # A measured one-general castle that cannot yield a generic actor
            # is inspection-only even if the plan called the probe a sortie.
            order['roster_probe'] = True
    _supersede_unstarted_steps(mem, orders)
    _plan_region(mem)['chart_plan'] = {
        'request_id': rid, 'source': doc.get('source'), 'orders': orders,
        'recruitment': doc.get('recruitment')}
    from .orders import _clear_stale_pending_overrides
    _clear_stale_pending_overrides(mem)
    _note_chart_plan_adoption(mem)
    mem.pop('plan_stale_signature', None)
    # Several boss waves march at once, so each new boss order takes the next
    # probe candidate in rotation instead of every wave aiming at the same
    # tile (v404). Chapters without a probe list are untouched.
    probes = chart.BOSS_CELL_PROBES.get(mem.get('chapter') or 0) or ()
    if probes:
        assigned = mem.setdefault('boss_step_probe', {})
        rotation = mem.setdefault('boss_probe_rotation', {})
        # The policy round-trips through JSON between observations, so dict
        # keys reload as strings. g1133 2026-11-05: chapter arrived as int 6,
        # ``rotation.get(6)`` missed the stored "6" every time, and all sixteen
        # boss steps kept probe index 0 — every wave aimed at the same cell.
        chapter = str(mem.get('chapter') or 0)
        confirmed = chart.confirmed_boss_probe(mem)
        for order in orders:
            if not chart.is_boss_castle(order['target']) or order['step'] in assigned:
                continue
            if confirmed is not None:
                # A measured entry fixed the candidate: no more rotation.
                assigned[order['step']] = confirmed
                continue
            assigned[order['step']] = int(rotation.get(chapter) or 0) % len(probes)
            rotation[chapter] = (int(rotation.get(chapter) or 0) + 1) % len(probes)
        for stale in list(assigned)[:-40]:   # del on the temporary list is a no-op
            assigned.pop(stale, None)

    state = mem.setdefault('chart_adjust', {})
    state.pop('interim_order', None)
    mem['variant'] = 'chart_adjusted'
    # Digest for commentary: grounded order content, not the full plan blob.
    order_digest = [{'general': o['general'], 'source': o['source'],
                     'target': o['target'], 'cards': list(o['cards']),
                     'roster_probe': bool(o.get('roster_probe'))} for o in orders]
    # A mechanical plan is rebuilt whenever its orders stop being runnable;
    # the same rebuild was recorded every observation (g1133 2026-11-05: 17
    # identical records in 30 minutes). Record only a different plan.
    # JSON round trip: the policy is reloaded between observations, so the
    # stored value must be lists; a tuple reloads as a list and never compares
    # equal (measured 2026-11-05: 24 records in 11 minutes, five of them the
    # very same plan).
    signature = [rid, [o['step'] for o in orders]]
    if mem.get('chart_adjust_signature') != signature:
        mem['chart_adjust_signature'] = signature
        _record(mem, 'chart_adjust_applied', chart_step=None, strategy_variant='chart_adjusted',
                request_id=rid, source=doc.get('source'), steps=[o['step'] for o in orders],
                local_steps=[o['local_step'] for o in orders], order_digest=order_digest,
                reason='調整チャートを受信したため独自の指示列で出撃を再開')


PLAN_STALE_TICKS = 600      # ~15 min of observations with no order started


def _drop_stale_plan(mem):
    """Rebuild a plan whose every order stayed pending for a long time.

    The rebuild used to wait for the situation digest to change (gold, month,
    order status). A plan whose orders cannot start changes none of them, so it
    sat pending forever: g1133 2026-11-05 had two staging moves pending for
    over an hour, and the plan was never rebuilt with the purpose field that
    would have let them run (v405). Dropping it here makes the next
    ``_mechanical_chart`` rebuild from the current situation.

    The drop is counted, not recorded: the planner is also run on copies (the
    chart worker) where no state signature survives, so a decision record
    repeated on every call (35 identical records a minute under v411).
    """
    plan = _plan_region(mem).get('chart_plan') or {}
    adopted = mem.get('chart_plan_tick')
    if not plan.get('orders') or type(adopted) is not int:
        return
    now = int(mem.get('tick') or 0)
    recovery_missing = (_boss_sole_recovery_due(mem)
                        and not any(isinstance(o, dict) and o.get('boss_sole_consolidation') is True
                                    for o in plan.get('orders') or ()))
    if not recovery_missing and now - adopted < PLAN_STALE_TICKS:
        return
    status = _plan_region(mem).get('orders') or {}
    # docich#4642: an all-failed (or completed) plan must rebuild the same
    # way an all-pending one does — only a march still in flight keeps it.
    live = {s.get('step') for s in (_world(mem).get('sorties') or {}).values()
            if isinstance(s, dict) and s.get('status') in ('en_route', 'launched_unconfirmed')}
    if any(o.get('step') in live or status.get(o.get('step')) == 'launched_unconfirmed'
           for o in plan['orders']):
        return
    _plan_region(mem)['chart_plan'] = None
    mem.pop('chart_plan_tick', None)
    mem.pop('plan_stale_signature', None)
    _tally(mem, 'plan_stale_rebuild')


BOSS_NO_START_REPLAN_TICKS = 60   # bounded re-check while a boss-only month is held


def _boss_order_covered(mem):
    """A boss order is either startable now or already measurably in flight."""
    status = _plan_region(mem).get('orders') or {}
    owned = _owned(mem)
    sorties = _world(mem).get('sorties') or {}
    now = int(mem.get('tick') or 0)
    active = _plan_region(mem).get('active')
    for order in _orders(mem):
        if not isinstance(order, dict) or not chart.is_boss_castle(order.get('target')):
            continue
        step = order.get('step')
        if step == active or status.get(step) in ('launched', 'launched_unconfirmed'):
            return True
        sortie = sorties.get(step) if isinstance(step, str) else None
        if (isinstance(sortie, dict)
                and sortie.get('status') in ('en_route', 'launched_unconfirmed')
                and type(sortie.get('tick')) is int
                and 0 <= now - int(sortie['tick']) < SORTIE_BUSY_TICKS):
            return True
        if order_start_blocker(order, mem, status=status, owned=owned) is None:
            return True
    return False


def _boss_no_start_replan_due(mem):
    """Whether a boss-only plan without boss progress may be rebuilt now.

    ``_plan_pending`` is deliberately broader than ``next_order``: it treats
    non-boss moves and orders waiting on captures as live. In a boss-only
    month that let housekeeping keep a plan alive while every boss candidate
    was absent or blocked before dispatch. This bounded exception does not
    force a sortie; it only lets deterministic candidate generation run. If
    generation still finds no legal wave, the safe stop remains.
    """
    key = 'boss_no_start_replan'
    if not boss_only_phase(mem):
        mem.pop(key, None)
        return False
    if routes.staging_phase(mem) == 'gathering':
        # Chapter 12 deliberately sends no boss wave while the hero and
        # followers are still moving to the staging castle. Rebuilding the
        # plan cannot produce a legal wave and only rewrites the gathering
        # orders (docich#6698).
        mem.pop(key, None)
        return False
    if _boss_order_covered(mem):
        mem.pop(key, None)
        return False
    now = int(mem.get('tick') or 0)
    row = mem.get(key) if isinstance(mem.get(key), dict) else {}
    if (row.get('chapter') == mem.get('chapter') and type(row.get('tick')) is int
            and 0 <= now - int(row['tick']) < BOSS_NO_START_REPLAN_TICKS):
        return False
    mem[key] = {'chapter': mem.get('chapter'), 'tick': now}
    _record(mem, 'boss_no_start_replan', chart_step=None,
            observed_metric={'boss_only': True},
            reason='ボスフェーズで開始可能または行军中のボス注文がないため、非ボス注文の保留を置いて候補生成をやり直す')
    return True


def _off_chart_mechanical(mem, state, rid, gate, *, force_boss_replan=False):
    """Speedrun chart abolished: take castles mechanically, ask no model.

    The same stand-in the adjusted-chart path uses while an answer is pending,
    but nothing is requested and no model answer is ever adopted, so the next
    sortie is always the first deterministic candidate.
    """
    status = _plan_region(mem).get('orders') or {}
    fields = {'request_id': rid, 'off_chart_reason': 'mechanical',
              'captured': sorted(mem.get('captured') or []), 'orders': dict(status),
              'gold': mem.get('gold'), 'month': mem.get('month'), **_adjust_situation(mem)}
    digest = chart_adjust.request_digest(fields)
    _drop_stale_plan(mem)
    if state.get('request_id') != rid:
        state.clear()
        state['request_id'] = rid
    if state.get('request_digest') != digest:
        state['request_digest'] = digest
        if (_plan_region(mem).get('chart_plan') or {}).get('source') == 'mechanical':
            _plan_region(mem)['chart_plan'] = None     # built for an older situation
    if _plan_pending(mem) and not force_boss_replan:
        # A pending plan that never named the hero's hub move must not hide
        # it for the rest of the month: when today's candidates carry the
        # move, drop the plan so the rebuild below issues it (v1985).
        if _hero_hub_move_replan_due(mem):
            _plan_region(mem)['chart_plan'] = None
        else:
            return
    if gate == 'break':
        _mechanical_interim(mem, state, rid, digest, allow_sole=False)
    else:
        _mechanical_chart(mem, state, rid, digest, force_boss_replan=force_boss_replan)


def _off_chart(mem):
    """No order is ready: request an adjusted chart, or adopt one that answered.

    The base chart is never mutated. A request is recorded once per distinct
    situation (chapter, captures, order states); an adjusted chart is adopted
    only when it answers exactly that request, as a complete order list that
    replaces the previous plan. Until then the previous plan keeps waiting, or,
    with no plan waiting, the first deterministic interim candidate runs. No
    model answer is required for progress.
    """
    from .campaign import normalize_castle_names
    from .orders import _rescue_transit_boss_arrivals
    normalize_castle_names(mem)
    _rescue_transit_boss_arrivals(mem)
    # Monthly/block-window expiry runs here because this entry point is reached
    # exactly when no ready order remains (the blocked chart order included).
    for row in unreadable_card_block.expire(mem):
        _record(mem, 'unreadable_card_block_expired', chart_step=None,
                observed_metric={'source': row.get('source'), 'cards': list(row.get('cards') or ()),
                                 'month': row.get('month'), 'steps': list(row.get('steps') or ())},
                reason='月または停止上限が進んだため、不可読切り札一覧による出撃元停止を解除して再計画する')
    # Before any path below can drop the stored plan, keep its failed retake
    # steps: a castle whose retake keeps failing stops gating the boss wave.
    _failed_retakes(mem, record=True)
    _restore_stored_mechanical_permissions(mem)
    # A deliberate recovery wait is not an exhausted chart. Do not ask the
    # planner to replace the boss order or send an interim sortie while the
    # next normal month advances. Other ready orders were considered first.
    waiting = next((o for o in _orders(mem) if _boss_egg_depleted(o, mem)
                    and not _hero_source_alternative(o, mem)
                    # The depleted-egg gate must not judge the wait itself, so
                    # blank both egg mirrors in the readiness probe (#4439).
                    and _ready(o, {**mem, 'egg_uses': {}, 'egg_memory': {}})
                    and (_plan_region(mem).get('orders') or {}).get(o['step']) in (None, 'pending')), None)
    if waiting:
        key = (waiting['step'], mem.get('month'), egg_memory.current_uses(mem, NAME))
        if mem.get('boss_egg_wait') != list(key):
            mem['boss_egg_wait'] = list(key)
            _record(mem, 'boss_egg_recovery_wait', chart_step=waiting['step'],
                    observed_metric={'general': NAME, 'egg_uses': key[2], 'month': key[1]},
                    expected_metric={'egg_uses': 4},
                    reason='第1話ボス出撃前に主人公の卵が消耗しているため、通常の月次回復を待つ')
        return
    mem.pop('boss_egg_wait', None)
    force_boss_replan = _boss_no_start_replan_due(mem)
    gate = _defense_gate(mem)
    if gate == 'hold' and not _plan_pending(mem):
        return  # wait for a second general: no model request, no per-tick churn
    state = mem.setdefault('chart_adjust', {})
    rid = chart_adjust.request_id(mem)
    if not chart.speedrun_enabled(mem.get('chapter') or 0):
        return _off_chart_mechanical(mem, state, rid, gate,
                                     force_boss_replan=force_boss_replan)
    plan = _plan_region(mem).get('chart_plan') or {}
    # A mechanical chart is only a stand-in while waiting for an adjusted chart,
    # so its orders must not replace the base chart when computing blocked/reason
    # and the request digest (just as INTERIM_PREFIX orders are excluded).
    source_orders = (chart.orders(mem.get('chapter') or 0)
                     if plan.get('source') == 'mechanical' else _orders(mem))
    orders = [o for o in source_orders if not o['step'].startswith(chart_adjust.INTERIM_PREFIX)]
    status = _plan_region(mem).get('orders') or {}
    blocked = [{'step': o['step'], 'after': list(o['after'] or ())} for o in orders
               if status.get(o['step']) in (None, 'pending')]
    reason = ('chart_unavailable' if not orders
              else 'orders_locked' if blocked else 'orders_exhausted')
    fields = {'request_id': rid, 'off_chart_reason': reason, 'blocked': blocked,
              'captured': sorted(mem.get('captured') or []), 'orders': dict(status),
              'gold': mem.get('gold'), 'month': mem.get('month'), **_adjust_situation(mem)}
    digest = chart_adjust.request_digest(fields)
    new_request = state.get('request_id') != rid
    prior_digest = state.get('request_digest')
    if new_request:
        state.clear()
        state['request_id'] = rid
        state['request_digest'] = digest
        _record(mem, 'chart_adjust_request', chart_step=None, strategy_variant='chart_adjust_pending',
                **fields,
                reason='チャート外: 出撃可能な指示がないため調整チャートを非同期に要求し、決定的な暫定出撃を続ける')
    revision_changed = (not new_request) and prior_digest is not None and prior_digest != digest
    if (not new_request) and prior_digest != digest:
        # Same situation, newer payload (stock, gold, lost castles): republish
        # so the worker answers the current revision, then keep going so the
        # interim fallback still progresses this observation.
        state['request_digest'] = digest
        # A mechanical chart was built for the previous revision; discard it so
        # the normal chart / a fresh mechanical chart can take over.
        if (_plan_region(mem).get('chart_plan') or {}).get('source') == 'mechanical':
            _plan_region(mem)['chart_plan'] = None
        _record(mem, 'chart_adjust_request', chart_step=None, strategy_variant='chart_adjust_pending',
                **fields,
                reason='チャート外: 状況が更新されたため同じ要求を最新の在庫・配置で再要求')
    doc = mem.get('_adjusted')
    plan = _plan_region(mem).get('chart_plan') or {}
    doc_digest = doc.get('request_digest') if doc else None
    if (doc and doc.get('request_id') == rid and doc.get('chapter') == mem.get('chapter')
            and (plan.get('request_id') != rid or (_plan_region(mem).get('chart_plan') or {}).get('source') == 'mechanical')
            and ((doc_digest == state.get('request_digest'))
                 # A digestless answer predates the revision field (old worker
                 # during a hot-load): accepted until a revision actually
                 # changed under it, then only a bound answer counts.
                 or (doc_digest is None and not revision_changed))):
        _adopt_plan(mem, doc, rid)
        return
    # An adopted answer may be locked or exhausted without changing its
    # request id (g514: retake Nakyume waited for Nakyume to be captured).
    # Adoption identity prevents replay above; only a live plan may block
    # the interim candidates from being evaluated again.
    if _plan_pending(mem) and not force_boss_replan:
        return
    # Never overwrite an adopted (non-mechanical) chart with a mechanical one:
    # the mechanical chart is only a stand-in while the LLM answer is pending.
    if (_plan_region(mem).get('chart_plan') or {}).get('source') not in (None, 'mechanical'):
        # Fall back to the single interim sortie for exhausted adopted plans.
        _mechanical_interim(mem, state, rid, digest, allow_sole=(gate == 'break'))
        return
    if gate == 'break':
        _mechanical_interim(mem, state, rid, digest, allow_sole=False)
    else:
        _mechanical_chart(mem, state, rid, digest,
                          force_boss_replan=force_boss_replan)
