"""Post-month roster-first status / recovery sequence.

The monthly command finishes before this owner opens the global X menu.  A
complete individual reading precedes any recall, house dispatch or map order.
All commands are bounded; an unverified location is never treated as a castle.
"""
from __future__ import annotations

from .. import decision_log
from ..os_layer import roster as receipts
from ..os_layer import status_return
from ..os_layer.commands import (VISIBLE_LIST_BATCH_MAX, menu_confirm_actions, menu_move,
                                 menu_to, move_actions, pad, roster_list_batch)
from ..os_layer.font import UNKNOWN
from ..os_layer.readers import MAP_PANEL_RIGHT, world_markers, _name_read_cleanly
from ..os_layer.screen import BATTLE_FOREGROUND_KINDS, camp_body_target, castle_roofs, own_camps
from ..os_layer.world import NAME
from ..state.camp_policy import (BOSS_CAMP_EXEMPT_MONTHS,
                                 CH10_WH_RELAY_EXTRA_MONTHS,
                                 _boss_camp_holds_siege, _boss_move_ready,
                                 _ch10_whitehouse_relay_camp)
from ..state.recall_phases import RecallStage, RecallVerificationStatus
from ..state.session_phases import PostMonthStage, coerce_post_month_stage
from ..state.regions import (flow as _flow, world as _world,
                             plan as _plan_region, sorties as _sorties)
from . import house, recall as recall_flow, map_registration
from ..strategy.goals import EGG_REPAIR_DISABLED
from ..judgment.retreat import strong_egg_repair_allowed_general
from copy import deepcopy
from itertools import zip_longest

MAX_STEPS = 900
BOSS_WAVE_SCAN_STEPS = 60   # boss waves in flight: do not let the scan own the field past this
# docich#4653: menu-open retries per stage entry and the read interval between them.
OPEN_RETRY_EVERY = 3
OPEN_MENU_TRIES = 8
OPEN_MENU_RESETS = 4    # docich#4658: per-visit budget resets per stage entry
OPEN_MENU_GIVEUP_READS = 12   # docich#4658/#4680: release the field when the menu never opens
POST_MONTH_FAILURE_SKIP_AFTER = 3   # docich#4677: giveups before skipping arms
# docich#4684: every live arm so far ended in menu_never_opened (ch1 6/6, ch2 the
# same), and each attempt spends the map's X presses and up to 24 reads. Skip
# five arms per three failures (one retry about every eight months) until an
# arm actually reaches the roster.
POST_MONTH_SKIP_ARMS = 5
# docich#4655: ups that reach the main menu's top row from any position.
MAIN_MENU_BLIND_UPS = 6
MAX_SCAN = receipts.MAX_GENERALS
MENU_RETRIES = 4
STATUS_RETRIES = 6
STATUS_OPEN_GRACE = 4  # roster frames (~5s) to wait for an A-opened panel before skipping that general
ROSTER_OPEN_GRACE = 4  # main-menu frames (~5s) allowed for the roster fade before reopening it
MARKER_RETRIES = 2  # bounded roster frames before status A; avoids transient sprite misses
NO_MARKER_RETRIES = 2  # a wholly absent selection triangle cannot resolve carry waiters
# Chapter-start carry seeding is valid only before the new chapter's first
# sortie or battle. Later absences can be deaths, camps or movements instead.
CHAPTER_HOSTILITY_DECISIONS = frozenset({
    'attack_observed', 'defense_observed', 'field_encounter_observed',
    'battle_start', 'battle_result', 'egg_battle', 'order_launched',
    'sortie_departed_observed', 'sortie_launch_confirmed', 'sortie_outcome'})
HOUSE_READ_FRESH_TICKS = 300  # a same-month house status read newer than this needs no re-open
LOCATE_RETRIES = 2  # retry the named SELECT -> actual castle status, never infer a castle
# g1147 2026-11-07 1-8: an 8-name roster fills the visible page, so the
# short-page end proof never applies. The pixel end proof needs a 256x224
# frame, but live frames are 299x224, and this list does not wrap: down on
# the last row is a no-op (13 identical frames then roster_end_unconfirmed).
# After this many consecutive already-visited observations stalled on the
# visible last row of a full walk, a passing _complete_scan is the end proof.
END_STALL_READS = 3
# Menus this owner never opens while it waits for the X menu or the map. A
# castle menu left over from a swallowed A used to answer [] forever (live
# 2026-11-06 g1139 48-10: しゅつげき/ステータス open, overlay 「task_menu」, no
# input), and the generic no-input fallback never fired because the animated
# map changes the frame digest on every observation.
STRAY_MENU_KINDS = frozenset({'castle_menu', 'castle_info', 'general_list'})
STRAY_MENU_BACKOUTS = 12
# docich#4642: the monthly scan held the map and its stray-menu backout
# cancelled sortie menus, so months passed with zero sorties. While the
# month has no confirmed enemy-bound launch and a charted order can start,
# the scan yields these map observations to the sortie plan; the cap keeps
# the deferral finite when a picked order can never launch.
SORTIE_FLOOR_YIELDS = 48
# docich#5000: yielding is only useful while a launch is actually being
# attempted. When every source general is camped or lost, the planner has
# nothing to send, and the scan handed the whole month's map back to an order
# that could not start: the roster walk never ran, so no recall task was ever
# queued and the camped general stayed camped (g1288 ch10 93-2 zero_sortie,
# 93-1..93-4 camp_abandoned 3 months). After this many yields without any
# sortie attempt, launch probe or deploy hold on the flow, the scan takes the
# map back so its recall/repair tasks can unblock the source.
SORTIE_FLOOR_IDLE_YIELDS = 3
# One sortie turn between two monthly tasks (chapter 12 boss staging). A launch
# that is never counted (a transfer, an unconfirmed departure) must hand the map
# back to the repairs well before the monthly cap.
SORTIE_TURN_YIELDS = 16
# Task results that really used the map. A task dropped before any input opens
# no turn: the next repair starts at once. A recall put back by a battle counts:
# it held the map until then. Battle retries have no limit of their own, so what
# bounds their turns is the monthly SORTIE_FLOOR_YIELDS.
SORTIE_TURN_RESULTS = frozenset({
    'recall_arrival_unconfirmed', 'recall_arrival_observed', 'recall_dispatch_unconfirmed',
    'recall_retries_exhausted', 'recall_finished_or_deferred', 'recall_interrupted_requeued',
    'house_flow_finished', 'castle_verified'})
MARCH = frozenset({'いまこちらにむかっています', 'しんぐんちゅうです',
                   'いどうしています'})
# Chapter carry-over queue: after a chapter change only three generals per
# month may follow from the previous chapter, so the rest stay in a known
# waiting state (live g1153 2026-11-08: 24 generals).  This is not a field
# march; it is a queue whose arrivals are confirmed from the hero's castle
# resident list, not by opening every general every month.
CARRY = frozenset({'いまこちらにむかっております'})
CAMP = frozenset({'キャンプしています', 'キャンプのなかにいます'})
CASTLE = frozenset({'しろのなかにいます'})
# Without a manifest the queue is sampled three names per month (the game's
# measured carry rate); the manifest normally replaces this entirely.
CARRY_RECHECK_BUDGET = 3
CARRY_OVERDUE_MONTHS = 2
# A battle/event can take the foreground while the recall/boss_move
# destination picker is open.  ``camp_recheck._defer`` then drops the recall
# flow without sending the destination A, and the task used to be marked
# finished, so the general waited for the next month's scan (live g1153
# 2026-11-08: ポワソン and リースリング were interrupted at 17:00/17:05 and
# stayed camped). Retry the same task a bounded number of times within this
# month; a dispatched recall is never repeated.
CAMP_ROW_STALE_TICKS = 600   # a camp measured longer ago than this is re-read
RECALL_TASK_RETRIES = 2
# A battle that took the foreground from an in-progress recall/boss_move is
# not the flow's own attempt; it is retried without spending the month's
# budget for this many ticks after `flow.recall_interrupted` (set by recall.py).
RECALL_INTERRUPT_GRACE = 240
# docich#6022: a dispatched recall whose roster-read arrival proof never
# landed used to complete the task as 'recall_finished_or_deferred' while the
# general stayed camped for months. WAIT_RECALL now keeps the task and lets
# camp_recheck's bounded arrival_check_only read confirm the return; the
# state's month scope still bounds the wait at the rollover.
RECALL_ARRIVAL_WAIT_TICKS = 480


def _log(mem, event, **details):
    decision_log._record(mem, event, **details)


def _camp_stays(mem):
    from .recall import camp_stays
    return camp_stays(mem)


def _boss_move_site_down(mem, info, chapter):
    """The camper's measured 四季王 site is already defeated.

    A closed site is a cleared one: marching the camper onto it again wastes
    the month and pins the general to a dead site (live g1342 2026-11-25
    01:12: ヴィーナス/ブカティーニ/キッシュ aimed a boss_move at the killed
    北西). The Y-view reading is reversible (a skull re-opens the site), so
    this only skips the current measurement.
    """
    if mem is None or (chapter or 0) != 4:
        return False
    from ... import hanjuku_chart as chart
    from ..strategy.orders import _site_king_down
    marker = info.get('marker')
    candidate = marker.get('castle_candidate') if isinstance(marker, dict) else None
    return (isinstance(candidate, str) and candidate in chart.boss_sites(4)
            and _site_king_down(mem, candidate))


def _boss_move_goal(info, chapter, mem=None):
    """The measured boss site a boss_move job aims at, or None.

    ``chart.boss_castle(4)`` is the shared label 'ボス' and chapter 4 has no
    such cell: its boss is spread over four 四季王 sites. The roster marker
    already measured which site this general is camped at/next to, so carry
    that name instead of the label. Live g1342 2026-11-24 22:14 aimed a
    chapter-4 boss_move Y jump at 'ボス' and the brain raised on every
    observation (docich#5421).

    A site whose king is already down is never a goal: the monthly caller
    turns that camper into a plain recall home instead (see ``_tasks``).
    """
    from ... import hanjuku_chart as chart
    marker = info.get('marker')
    candidate = marker.get('castle_candidate') if isinstance(marker, dict) else None
    if isinstance(candidate, str) and chart.castles(chapter or 0).get(candidate):
        if _boss_move_site_down(mem, info, chapter):
            return None
        return candidate
    # v1946: a chapter-10 relay camp binds to no castle, so there is no
    # candidate to carry; the single boss castle is the goal and the
    # navigation layer walks it around the wall one leg at a time.
    if _ch10_whitehouse_relay_camp(info, chapter):
        return chart.boss_castle(10)
    return None


def _road_skips_checks(mem):
    """Chapter 9 before its boss phase: no monthly locate or camp recall.

    Owner 2026-11-11: 月次の位置チェックも必要がないので省略できる。キャンプに
    なった将軍は仕方ないのでこの章は放置。ただし、ボスフェーズになったときは、
    規定の動き、ボスを追いかけるためにチェックが必要. g1163 spent ~9 minutes
    a month on ~11 locates (13:04-13:13) while no sortie was planned; v665
    sends whoever the list cursor is on, so a general's castle is not needed.
    """
    from ... import hanjuku_chart as chart
    from .recall import boss_phase
    chapter = mem.get('chapter')
    return chart.guard_free(chapter) and bool(chart.corridor(chapter)) and not boss_phase(mem)


def _boss_unlocked(mem):
    """True once the chapter's boss castle is actually reachable/open (#4912).

    Chapters 10-12 spawn the boss castle only after every normal castle is
    captured (``all_captured``); before that, a general camped near ch10's
    central boss enclosure must be recalled home instead of ordered to
    ``boss_move`` into an empty site or exempted from recall.
    Chapter 6 の 完熟秘密基地 も全ての通常城を確保すると出現する (owner 2026-11-29 /    #5878/#5865: 12 城中 11 城の時点で 5 人が存在しないボスに野営したまま数か月、
    ボス出撃もゼロだった)。
    #4922/#6698: once a chapter-10/11/12 boss castle has spawned — all
    castles held, or its boss cell measured — a recapture does not lock it again.
    """
    from ..strategy.orders import _all_normal_captured, _spawned_boss_open, _whitehouse_open
    chapter = mem.get('chapter')
    if chapter == 10:
        return _whitehouse_open(mem)
    if chapter in (11, 12):
        return _spawned_boss_open(mem)
    if chapter == 6:
        return _all_normal_captured(mem)
    return True


def _boss_wave_camp_stays(name, info, mem):
    """Whether a chapter-9 camper belongs to a live boss wave.

    #7281: ``camp_stays`` was applied as a blanket monthly-scan skip, so six
    campers — none of them a live wave entry — were never queued for the
    SELECT-anchored recall even though the wave list was empty. Keep only a
    healthy or unmeasured member of a currently active wave camped; a missing or
    stale wave, an unlisted camper, a broken egg, or a measured half-HP camper
    goes back to a nearby own castle and rejoins the castle-to-castle gather.
    ``mem=None`` is the historical pure-fixture shape and keeps the old
    conservative skip.
    """
    if mem is None:
        return True
    if info.get('broken') is True:
        return False
    hp, maximum = info.get('hp'), info.get('max_hp')
    if type(hp) is int and type(maximum) is int and maximum > 0 and hp <= maximum // 2:
        return False
    from .boss_pursuit import LIST_KEY, wave_active
    return name in (mem.get(LIST_KEY) or {}) and wave_active(mem)


def _boss_wave_rescue_due(mem):
    """A cached chapter-9 camp that the active-wave scan skip must not hide."""
    rows = (mem.get('general_statuses') or {}).get('statuses')
    if not isinstance(rows, dict):
        return False
    return any(isinstance(row, dict) and row.get('location') == 'camp'
               and not _boss_wave_camp_stays(name, row, mem)
               for name, row in rows.items())


def _tasks(statuses, names, boss_camp_months=None, camp_stays=False, road=False,
           boss_unlocked=True, chapter=None, mem=None):
    """``camp_stays``: in a moving-boss chapter only a live boss-wave camper
    stays in the field; other camps are recalled to a nearby own castle (not
    the home capital) so castle-to-castle moves can gather them. ``road``:
    chapter 9 before the boss phase keeps only repairs."""
    months = boss_camp_months or {}
    queue = []
    for name in names:
        info = statuses[name]
        if road:
            if (info.get('location') == 'castle' and info.get('broken')
                    and not EGG_REPAIR_DISABLED and strong_egg_repair_allowed_general(name)):
                queue.append({'kind': 'repair', 'name': name})
            continue
        if info.get('location') == 'camp' and camp_stays:
            if _boss_wave_camp_stays(name, info, mem):
                continue
            queue.append({'kind': 'recall', 'name': name})
            continue
        if info.get('location') == 'camp':
            # #3505: a camp whose roster triangle maps onto the boss castle is a
            # siege in progress, not a straggler. ``marker_castle`` already binds
            # castle_candidate only within MAP_CASTLE_TOLERANCE, so "boss-adjacent"
            # reuses that measured tolerance instead of a new arbitrary threshold
            # (g1133: a general camped at field [824,176] against the boss at
            # (818,184) and the monthly recall dragged him back, cancelling the
            # boss fight). The exemption expires after BOSS_CAMP_EXEMPT_MONTHS
            # consecutive observed months (docich#3659): a siege that never
            # resolves must not pin him to the camp forever. A broken general
            # never holds the siege (docich#3659 follow-up: ヴィーナス).
            # #4912: only apply siege exemption / boss_move once the chapter's
            # boss castle is actually unlocked.
            # v1946 relay budget: this branch is entered only for a boss-bound
            # camp or a chapter-10 relay camp, and the relay can need four
            # monthly legs, so chapter 10 gets CH10_WH_RELAY_EXTRA_MONTHS more
            # (5 total). Still finite: past the limit it recalls home through
            # the non-boss leg as before. The extension is only for a general
            # who will actually march (``_boss_move_ready``): an injured or
            # unmeasured camper stays put either way, so his plain exemption
            # keeps the ordinary three months instead of being stretched.
            holds_siege = _boss_camp_holds_siege(info, chapter)
            exempt_limit = BOSS_CAMP_EXEMPT_MONTHS
            if chapter == 10 and _boss_move_ready(info, chapter):
                exempt_limit += CH10_WH_RELAY_EXTRA_MONTHS
            if (boss_unlocked and holds_siege
                    and int(months.get(name) or 0) <= exempt_limit):
                # g1342 2026-11-25 01:12: the 北西 king was already down, but
                # the camp site still mapped onto 北西, so the exemption fed a
                # boss_move Y jump to a cleared site and kept three egg-holders
                # camping instead of coming home. A closed site is not a siege:
                # recall the camper and let the next month re-measure.
                if _boss_move_site_down(mem, info, chapter):
                    queue.append({'kind': 'recall', 'name': name})
                    continue
                # #3505: an intact siege camper marches on to the boss by the
                # camp menu's いどう instead of idling the exempt months away.
                if _boss_move_ready(info, chapter):
                    # ``chapter=None`` keeps the historical shape for callers
                    # that did not measure a chapter (unit fixtures); the live
                    # arm path always passes it, so a chapter-4 site name is
                    # carried instead of the label 'ボス'.
                    goal = (_boss_move_goal(info, chapter, mem)
                            if chapter is not None else None)
                    if goal:
                        queue.append({'kind': 'boss_move', 'name': name,
                                      'goal': goal})
                    elif chapter is None:
                        queue.append({'kind': 'boss_move', 'name': name})
                    # No measured single site (chapter 4 without a roster
                    # marker): keep the siege exemption. A boss_move aimed at
                    # the label 'ボス' has no cell and froze the Y jump.
                continue
            queue.append({'kind': 'recall', 'name': name})
        elif info.get('location') == 'castle':
            # A castle name measured from the roster triangle or the native
            # status panel is already known; only its ownership is pending.
            # Re-running the expensive SELECT->ステータス locate for it would
            # repeat the same failure every month (2026-11-07 g1139 ポワソン).
            if not info.get('castle') and not info.get('castle_pending'):
                queue.append({'kind': 'locate', 'name': name})
            if (info.get('broken') and not EGG_REPAIR_DISABLED
                    and strong_egg_repair_allowed_general(name)):
                queue.append({'kind': 'repair', 'name': name})
    # Owner 2026-11-11 (間違った座標にむかったしょうぐんがずっと崖でキャンプしてる):
    # a camped general is an army out of play, and a camp recall is short. In
    # name order g1163 queued ジェラート's repair ahead of シュゼット's recall;
    # the repair ran ~3 minutes, the month rolled over and the recall never
    # started (12:32, 12:38, 12:44 — three months). Recalls go first.
    def _hp_rank(job):
        info = statuses.get(job['name']) or {}
        hp, maximum = info.get('hp'), info.get('max_hp')
        if type(hp) is int and type(maximum) is int and maximum > 0:
            return (0, hp / maximum)
        return (1,)                       # unmeasured: after the measured
    # docich#3008: among the recall jobs the most injured goes first — a
    # camper left waiting (ヘラ HP 20→10→2 in g1075) can be met and killed.
    first = [job for job in queue if job['kind'] in ('recall', 'boss_move')]
    first.sort(key=_hp_rank)              # stable: keeps queue order on ties
    rest = [job for job in queue if job['kind'] not in ('recall', 'boss_move')]
    if not _boss_staged(mem):
        return first + rest
    # g1754 2026-12-22 16:40-16:52: battles kept cutting three recalls until the
    # month ended, so no strong general's egg repair ever started. A recall still
    # opens the list; repairs and recalls then take turns.
    repairs = [job for job in rest if job['kind'] == 'repair']
    turns = [job for pair in zip_longest(first, repairs) for job in pair if job]
    return turns + [job for job in rest if job['kind'] != 'repair']


def _boss_staged(mem):
    from ..strategy import routes
    return isinstance(mem, dict) and routes.staging_phase(mem) == 'ready'


def _camp_row_stale(row, mem):
    """A measured camp row old enough that the general may already have moved."""
    if not isinstance(row, dict) or row.get('location') != 'camp':
        return False
    observed = row.get('observed_tick')
    if type(observed) is not int:
        observed = row.get('tick')
    now = mem.get('tick') if isinstance(mem, dict) else None
    return (type(observed) is int and type(now) is int
            and 0 <= now - observed >= CAMP_ROW_STALE_TICKS)


def _pre_scan_tasks(tasks, statuses, mem, stale=()):
    urgent = []
    # docich#7493: boss_only_phase is not chapter-9-only. In ch10 the full
    # 32-general roster scan plus boss battles can consume the short month, so
    # an intact cached camp reaches its recall task only inside the month-end
    # margin and is cut by the next scene for months. ``_tasks`` has already
    # excluded siege-holding/boss-move camps; any remaining recall is an army
    # out of play and must run before the bookkeeping rescan in this phase.
    from ..strategy.orders import boss_only_phase
    boss_phase_rescue = _camp_stays(mem) or boss_only_phase(mem)
    for job in tasks:
        name = job.get('name') if isinstance(job, dict) else None
        row = statuses.get(name) if isinstance(name, str) else None
        if (job.get('kind') == 'recall' and isinstance(row, dict)
                and row.get('location') == 'camp'
                and (row.get('broken') is True or _camp_row_stale(row, mem)
                     or boss_phase_rescue)):
            # In chapter 9's boss phase the roster walk itself can occupy the
            # whole short month (#7281-7286). A recall that is queued only
            # after that walk may defer at the month boundary forever, so a
            # non-wave camper selected by ``_tasks`` runs before the rescan.
            urgent.append({**job, 'pre_scan': True})
        elif (job.get('kind') == 'repair' and _boss_staged(mem)
                and isinstance(row, dict) and name not in stale
                and row.get('location') == 'castle' and row.get('castle')
                and not row.get('castle_pending')):
            # The repair the last month did not reach. Its own flow verifies the
            # castle and the resident before any dispatch.
            urgent.append({**job, 'pre_scan': True})
    return urgent


def _house_freshly_read(mem):
    """Generals whose individual status a same-month house scan already read.

    A house pass reads the same status panel this walk would open. Reusing a
    read that is seconds old saves a panel visit per general (g1163
    2026-11-09: the house pass read at 09:55 and this walk at 09:58).
    """
    now = mem.get('tick')
    dirty = ((mem.get('general_statuses') or {}).get('dirty') or {})
    dirty = dirty if isinstance(dirty, dict) else {}
    fresh = set()
    for name, info in (mem.get('house_eggs') or {}).items():
        if not isinstance(info, dict) or info.get('month') != mem.get('month'):
            continue
        if (info.get('location') not in ('castle', 'carry', 'march', 'camp', 'field', 'unknown')
                or info.get('location_observed') is False):
            continue
        tick = info.get('observed_tick')
        if type(tick) is int and type(now) is int and 0 <= now - tick <= HOUSE_READ_FRESH_TICKS:
            fresh.add(name)
            continue
        # A general read inside a castle this month keeps that reading until a
        # battle marks him dirty (``battle_end`` does): the monthly walk
        # re-read all 27 generals even though only a handful had taken damage
        # (g1163 2026-11-09 18:21-18:26: five minutes of panel visits a month).
        # A marching/field reading stays on the tick window alone, because an
        # arrival can change it with no battle to mark.
        if (info.get('location') == 'castle' and name not in dirty
                and type(tick) is int):
            fresh.add(name)
    return fresh


def _count_boss_camps(mem, statuses, scope, boss_unlocked, *, fresh):
    """Count consecutive months each general is observed camped at a boss site.

    ``arm`` runs before the roster scan and may read a stale or cold row: a
    battle can leave the cached location as ``field`` while the general is
    still camped, and the old scope-gated count then dropped every month of
    the siege (live g1342 2026-11-24/25: boss_camp_exempt 6 at 8-5 became
    missing at 8-6, so キッシュ was re-ordered at the boss every month instead
    of being recalled home). Counting is now idempotent per (general, month);
    only a fresh complete scan may remove a resolved camp. A stale read adds
    evidence but never erases it.
    """
    if not boss_unlocked:
        mem.pop('boss_camp_exempt', None)
        mem.pop('boss_camp_counted', None)
        return
    camping = {name for name, row in (statuses or {}).items()
               if isinstance(row, dict) and row.get('location') == 'camp'
               and _boss_camp_holds_siege(row, mem.get('chapter'))}
    previous = {name: int(value) for name, value in
                (mem.get('boss_camp_exempt') or {}).items()
                if isinstance(name, str) and type(value) is int}
    counted = mem.get('boss_camp_counted') or {}
    if not isinstance(counted, dict) or counted.get('scope') != list(scope):
        counted = {'scope': list(scope), 'names': {}}
    names = counted.get('names') if isinstance(counted.get('names'), dict) else {}
    if fresh:
        for name in list(previous):
            if name not in camping:
                previous.pop(name, None)
        for name in list(names):
            if name not in camping:
                names.pop(name, None)
    def _long_camp_months(name):
        """Months a measured camp has stayed unresolved since its recheck."""
        queue = _flow(mem).get('retreat_rechecks')
        row = queue.get(name) if isinstance(queue, dict) else None
        if not isinstance(row, dict):
            return 0
        tick, now = row.get('tick'), mem.get('tick')
        if (type(tick) is not int
                or type(now) is not int or now <= tick
                or row.get('chapter') != mem.get('chapter')
                or receipts.run_identity(row.get('identity'))
                != receipts.run_identity(mem.get('_run_identity'))):
            return 0
        usable = [int(value) for value in (mem.get('month_durations') or [])[-3:]
                  if type(value) is int]
        average = (sum(usable) // len(usable)) if usable else 1000
        return max(0, (now - tick) // max(1, average))

    hint = mem.get('camp_watch_hint') or {}
    hint_months = (hint.get('generals') if isinstance(hint, dict) else None)
    hint_months = hint_months if isinstance(hint_months, dict) else {}
    month = scope[1] if len(scope) > 1 else None
    for name in camping:
        if names.get(name) != month:
            # A lost counter cannot pin a general forever. The scoped recheck
            # row and the monthly audit's complete-list count are measured
            # "this camp is still unresolved" receipts; when either is older
            # than the exemption window, seed the count so the task becomes a
            # plain recall home instead of another boss_move (live g1342
            # 2026-11-25: キッシュ had been camped since 7-11 and had already
            # accumulated 8 audited months).
            observed = _long_camp_months(name) if not previous.get(name) else 0
            audit_months = hint_months.get(name)
            if type(audit_months) is int and audit_months > observed:
                observed = audit_months
            if observed > BOSS_CAMP_EXEMPT_MONTHS:
                previous[name] = observed
            else:
                previous[name] = int(previous.get(name) or 0) + 1
            names[name] = month
    if not camping and fresh:
        mem.pop('boss_camp_exempt', None)
        mem.pop('boss_camp_counted', None)
        return
    if previous:
        mem['boss_camp_exempt'] = previous
    else:
        mem.pop('boss_camp_exempt', None)
    mem['boss_camp_counted'] = {'scope': list(scope), 'names': names}


def _initial_carry_seed_castle(mem, cache, owned):
    """Home castle whose resident manifest may seed a cold chapter-start scan.

    At a chapter boundary every not-yet-arrived carry-over general is in the
    queue by construction. That inference stops being valid after the new
    chapter's first sortie or battle, so any such evidence disables seeding.
    """
    chapter = mem.get('chapter')
    if (cache is not None or type(chapter) is not int or chapter < 2
            or len(owned) != 1):
        return None
    castle = next(iter(owned))
    if not isinstance(castle, str) or not castle:
        return None
    if (_sorties(mem) or (_world(mem).get('retired_sorties') or {})
            or mem.get('sortie_history') or mem.get('battle')
            or mem.get('battle_seen')):
        return None
    month_sorties = mem.get('month_sorties')
    launches = month_sorties.get('launches') if isinstance(month_sorties, dict) else None
    if type(launches) is int and launches > 0:
        return None
    for row in mem.get('_records') or ():
        if not isinstance(row, dict) or row.get('chapter') != chapter:
            continue
        decision = row.get('decision')
        if (decision in CHAPTER_HOSTILITY_DECISIONS
                or (isinstance(decision, str)
                    and (decision.startswith('battle') or decision.startswith('sortie_')))):
            return None
    return castle


def arm(mem):
    """The month alone never invalidates a verified per-general reading."""
    scope = [mem.get('chapter'), mem.get('month')]
    if not scope[0] or not scope[1]:
        return
    from ..strategy import corridor
    if corridor.mechanical(mem):
        # Owner 2026-11-11: chapter 9 before its boss phase does nothing but
        # march; no monthly status reads, repairs, recalls or locates.
        _flow(mem).pop('post_month_status', None)
        return
    from .boss_pursuit import wave_active
    if (mem.get('chapter') == 9 and wave_active(mem)
            and isinstance(mem.get('boss_cell'), dict)
            and not _boss_wave_rescue_due(mem)):
        # Boss waves are in flight with a measured cell: the field belongs to
        # map_step/boss_pursuit. The roster scan is bookkeeping the existing
        # waves do not need (the companion/source probes read on demand), and
        # it held the map for minutes every month while the waves camped
        # (live g1288 2026-11-20 08:25-08:50). A stale or starved wave no
        # longer outranks the monthly rescue path even while its entries remain,
        # and a cached unfit/non-wave camper arms the scan for a pre-scan recall.
        _flow(mem).pop('post_month_status', None)
        return
    # docich#4677: three consecutive months where the X menu never opened
    # mean the roster scan cannot run in this state; skip the next arm
    # instead of spending map ownership on the same failure again.
    skip = int(mem.get('post_month_skip_arms') or 0)
    if skip > 0:
        mem['post_month_skip_arms'] = skip - 1
        _flow(mem).pop('post_month_status', None)
        return
    old = _flow(mem).get('post_month_status') or {}
    if old.get('scope') == scope:
        return
    _flow(mem).pop('post_month_status', None)  # discard an obsolete previous-month owner
    identity = receipts.run_identity(mem.get('_run_identity'))
    # A walk that read every listed name but disagreed with the headcount proves
    # no membership, yet its readings stay valid: reuse them and walk again.
    cache = receipts._persistent_status(mem, partial=True)
    verified = receipts._persistent_status(mem) is not None
    unlisted = set((cache or {}).get('unlisted') or ())
    statuses = ({name: deepcopy(row) for name, row in cache['statuses'].items()
                 if name not in unlisted} if cache is not None else {})
    stale = set((cache or {}).get('dirty') or {}) - unlisted
    # A moving general can reach a castle, camp or battle without an explicit
    # status callback. Stationary castle residents need no periodic re-open.
    # Chapter carry-over waiters are a known queue, not unknown movement: their
    # arrivals are read from the hero's castle resident manifest, never by
    # opening every general every month.
    from ..os_layer.world import _owned
    owned = _owned(mem)
    # A house scan of this same month has already read the individual status
    # panel for these generals (egg, HP, location). Re-opening every one of
    # them here spent minutes per month re-reading data that was seconds old
    # (g1163 2026-11-09: the house pass ran at 09:55 and this walk at 09:58).
    freshly_read = _house_freshly_read(mem)
    for name, row in statuses.items():
        if name in freshly_read:
            continue
        location = row.get('location')
        # A camp row never turns dirty on its own, yet the general may have
        # walked home at any time: g1190 2026-11-17 kept マフィン camped in the
        # cache for ~29,500 ticks while the recall flow re-requested the same
        # camp every month. Re-read a camp that was last measured long ago.
        camp_stale = _camp_row_stale(row, mem)
        if (location in ('march', 'unknown') or camp_stale
                or location == 'castle'
                   and (not row.get('castle') or row['castle'] not in owned)):
            stale.add(name)
    carry = [name for name, row in statuses.items()
             if row.get('location') == 'carry']
    pending = list((cache or {}).get('pending_joins') or [])
    pending.extend(name for name in mem.get(receipts.PENDING_JOINS_KEY) or []
                   if name not in statuses and name not in pending)
    count = mem.get('country_general_count') or {}
    count_mismatch = (isinstance(count, dict)
                      and count.get('scope') == scope and count.get('identity') == identity
                      and type(count.get('count')) is int
                      and count['count'] != len(statuses))
    # ``general_location_unknown`` is itself the request for the next
    # individual status confirmation (an expired march, or a general who lost
    # a battle). Schedule it from that list instead of trusting only the
    # cached field flags: a request recorded while a monthly pass was running
    # is dropped when that pass commits its snapshot, and a cached row that
    # still names an owned castle never turns dirty on its own — the general
    # was then never re-read (2026-11-07: a lost march stayed unavailable
    # while every month reused the cache).
    world = _world(mem)
    unknown = [name for name in (world.get('general_location_unknown') or ())
               if isinstance(name, str) and name]
    members = set(statuses) | set(pending)
    if verified and unknown:
        # A verified roster is the membership proof: a name it does not hold
        # cannot be an employed general whose whereabouts are unknown.
        dropped = [name for name in unknown if name not in members]
        if dropped:
            world['general_location_unknown'] = [
                name for name in unknown if name in members]
            unknown = [name for name in unknown if name in members]
            _log(mem, 'post_month_unknown_location_pruned',
                 observed_metric={'generals': dropped, 'members': len(members)},
                 reason='確定済みの名簿にいない将軍は雇用中の所在不明ではないため再確認対象から外す')
    for name in unknown:
        if name in statuses:
            stale.add(name)
    # Carry-over queue policy.  The queue drains at three generals per month;
    # the destination is the hero's castle, and its resident list names the
    # arrivals, so the queue order never has to be known or displayed.
    tracking = mem.get('carry_tracking')
    if (carry and isinstance(tracking, dict)
            and tracking.get('chapter') == mem.get('chapter')):
        if tracking.get('last_scope') != scope:
            tracking['months'] = int(tracking.get('months') or 0) + 1
            tracking['last_scope'] = list(scope)
        expected = max(1, (int(tracking.get('initial') or len(carry)) + 2) // 3)
        if (int(tracking.get('months') or 0) > expected + CARRY_OVERDUE_MONTHS
                and not tracking.get('overdue_done')):
            stale.update(carry)
            tracking['overdue_done'] = True
            _log(mem, 'carry_overdue_recheck',
                 observed_metric={'carry': carry,
                                  'months': tracking['months'],
                                  'expected': expected},
                 reason='章またぎ待ちが想定月数を超えたため一度だけ本人状態を再確認する')
    initial_seed_castle = _initial_carry_seed_castle(mem, cache, owned)
    hero_castle = (initial_seed_castle if isinstance(initial_seed_castle, str)
                   else _carry_destination(mem, statuses) if carry else None)
    manifest_due = ((bool(carry) or isinstance(initial_seed_castle, str))
                    and isinstance(hero_castle, str)
                    and mem.get('carry_manifest_scope') != scope
                    and mem.get('carry_manifest_failed_scope') != scope)
    if (carry and not manifest_due
            and mem.get('carry_manifest_failed_scope') == scope
            and mem.get('carry_fallback_scope') != scope):
        # The resident list could not be read this month.  Sample the queue
        # once instead of reopening all of it; the next month retries the
        # manifest.
        _fallback_carry(stale, mem, carry)
        mem['carry_fallback_scope'] = list(scope)
    scan = not verified or bool(stale or pending or count_mismatch)
    # A castle recorded while its ownership was stale is now usable the moment
    # the Y map shows our flag; do not wait for another roster SELECT.
    promoted = _promote_pending(mem, statuses)
    # Count each general observed camping on the boss castle once per month.
    # The count is idempotent per (general, month), so re-entering ``arm`` after
    # ``_finish`` cannot double-count. A scan is due whenever this cached view is
    # stale; that read may add a camp but must not erase months of evidence.
    boss_unlocked = _boss_unlocked(mem)
    if mem.get('boss_camp_exempt_scope') != scope:
        mem['boss_camp_exempt_scope'] = list(scope)
    _count_boss_camps(mem, statuses, scope, boss_unlocked,
                      fresh=not scan and cache is not None)
    tasks = _tasks(statuses, list(statuses), mem.get('boss_camp_exempt'),
                   camp_stays=_camp_stays(mem), road=_road_skips_checks(mem),
                   boss_unlocked=boss_unlocked, chapter=mem.get('chapter'), mem=mem)
    pre_scan_tasks = (_pre_scan_tasks(tasks, statuses, mem, stale)
                        if scan and not manifest_due else [])
    if not scan and not manifest_due and not tasks:
        # Common case: zero input and zero roster navigation this month.
        _flow(mem)['post_month_status_last'] = {
            'scope': scope, 'statuses': statuses, 'complete': True,
            'result': 'unchanged_cached', 'carry': carry,
            'tick': int(mem.get('tick') or 0)}
        _log(mem, 'post_month_status_reused',
             observed_metric={'generals': len(statuses), 'reopened': 0,
                              'carry': carry},
             reason='月替わりだけでは将軍の確定済み状態を無効化しない')
        return
    _flow(mem)['post_month_status'] = {
        'scope': scope, 'identity': identity,
        'stage': (PostMonthStage.MANIFEST if manifest_due
                  else PostMonthStage.PROCESS if pre_scan_tasks
                  else PostMonthStage.AWAIT_MAP if scan else PostMonthStage.PROCESS),
        'statuses': statuses,
        'dirty': sorted(stale), 'names': [] if (scan or manifest_due) else list(statuses),
        # A fresh walk starts with nothing skipped; after a manifest the scan
        # clears both ledgers through _reset_for_scan.
        'skipped': [], 'walked': [],
        'tasks': pre_scan_tasks if pre_scan_tasks else ([] if scan else tasks),
        'scan_after_tasks': bool(pre_scan_tasks),
        'manifest': ({'castle': hero_castle, 'name': NAME,
                      'scope': list(scope), 'waiting': carry,
                      'initial_seed': isinstance(initial_seed_castle, str),
                      'then_scan': bool(scan), 'then_process': bool(tasks)}
                     if manifest_due else None),
        'steps': 0, 'phase_reads': 0,
        'complete': not scan and not manifest_due,
        'map_anchor': _map_anchor(mem),
        'started_tick': int(mem.get('tick') or 0)}
    _log(mem, 'post_month_status_armed',
         observed_metric={'scope': scope, 'cached': len(statuses),
                          'reopen': sorted(stale), 'joins': pending,
                          'unknown_location': list(unknown),
                          'promoted': promoted,
                          'carry': carry, 'manifest': bool(manifest_due),
                          'initial_carry_seed': isinstance(initial_seed_castle, str),
                          'pre_scan_tasks': [job.get('name') for job in pre_scan_tasks],
                          'count_mismatch': count_mismatch},
         reason=('章またぎ待ちは主人公の城の在籍名簿で確認し、変更があり得る将軍だけ個別ステータスを再取得する'
                 if scan else
                 '章またぎ待ちの在籍名簿を確認する'
                 if manifest_due else
                 '既知の帰還・修理タスクのみ実行する'))


def _open_retry_due(state, kind=None):
    '''docich#4653: should this read (re)send the menu-open key?

    The monthly scan used to open its menu only on map reads 3 and 6. A
    sortie-floor deferral (#4642) or a transition frame could consume both,
    after which the scan returned [] forever (g1190 ch1 4-x: stage stayed
    open_menu past phase_reads 19 with the field idling). Retry every third
    read, bounded per stage entry; _stage resets the budget.
    '''
    # docich#4658: a different screen means a new visit to the field, not the
    # same one. Without this the eight attempts could all land inside one
    # busy stretch (battle fade, menu hand-off) and the scan had none left
    # for the rest of the month.
    if kind is not None:
        last = state.get('open_last_kind')
        resets = state.get('open_resets')
        resets = resets if type(resets) is int and resets >= 0 else 0
        if (last is not None and last != kind
                and resets < OPEN_MENU_RESETS):
            state['open_tries'] = 0
            state['open_resets'] = resets + 1
        state['open_last_kind'] = kind
    reads = state.get('phase_reads')
    if type(reads) is not int or reads < 3 or reads % OPEN_RETRY_EVERY:
        return False
    tries = state.get('open_tries')
    tries = tries if type(tries) is int and tries >= 0 else 0
    if tries >= OPEN_MENU_TRIES:
        return False
    state['open_tries'] = tries + 1
    return True


def _stage(state, name, **fields):
    name = coerce_post_month_stage(name)
    if name != PostMonthStage.ROSTER_NEXT:
        state.pop('close_probe_pending', None)
    if name not in {PostMonthStage.STATUS, PostMonthStage.ROSTER_NEXT}:
        state.pop('status_return', None)
    state.pop('open_tries', None)
    state.update(stage=name, phase_reads=0, **fields)


def _main_menu_to_roster_step(screen, state):
    """Walk the open X menu to しょうぐん and arm one roster read.

    docich#4658/#4683: a blinking hand or a partially unread row label used
    to leave the scan idle (open_menu never reached roster in the live runs).
    The hand is not always visible on this menu. In that case the measured
    deterministic walk is up x6 (top row), down once (しょうぐん), then A.
    """
    direction = menu_move(screen, 'しょうぐん', exact=False) if screen.hand else None
    if direction == 'here':
        state.pop('menu_blind', None)
        _stage(state, 'roster')
        return [pad('a')]
    if direction:
        state.pop('menu_blind', None)
        return move_actions(direction)
    blind = state.get('menu_blind')
    blind = blind if type(blind) is int and blind >= 0 else 0
    state['menu_blind'] = blind + 1
    if blind < MAIN_MENU_BLIND_UPS:
        return [pad('up')]
    if blind == MAIN_MENU_BLIND_UPS:
        return [pad('down')]
    state.pop('menu_blind', None)
    _stage(state, 'roster')
    return [pad('a')]


def _queue_read_tasks(mem, state):
    """Run the repairs and recalls of the generals this walk did read.

    The queue used to be built only at the end of a finished walk, so a walk
    that broke off dropped a broken strong egg read minutes earlier
    (フリオニール, g1754 2026-12-22 15:31:57: queued, never attempted). The scan
    stays incomplete: no eviction and no membership receipt.
    """
    started = state.get('started_tick')
    read = [name for name, row in (state.get('statuses') or {}).items()
            if isinstance(row, dict) and type(row.get('tick')) is int
            and type(started) is int and row['tick'] >= started
            and name not in (state.get('dirty') or ())]  # a later battle may have changed him
    if not read:
        return False
    tasks = _tasks(state['statuses'], read, mem.get('boss_camp_exempt'),
                   camp_stays=_camp_stays(mem), road=_road_skips_checks(mem),
                   boss_unlocked=_boss_unlocked(mem), chapter=mem.get('chapter'), mem=mem)
    if not tasks:
        return False
    state.update(complete=False, steps=0, tasks=tasks)
    _stage(state, 'process')
    _log(mem, 'post_month_partial_tasks',
         observed_metric={'read': read, 'tasks': list(tasks)},
         reason='名簿の巡回は途中で終わったが、当月に本人を確認できた将軍の修理と帰還は実行する')
    return True


def _reopen_overclosed_roster(mem, state, screen):
    reopens = int(state.get('roster_reopens') or 0)
    if reopens >= MENU_RETRIES:
        state['failure'] = 'roster_reopen_failed'
        _log(mem, 'post_month_status_unverified',
             observed_metric={'reopens': reopens,
                              'names': len(state.get('names') or ()),
                              'cached_statuses': len(state.get('statuses') or {})},
             reason='個別状態を閉じた後の将軍一覧の開き直しが上限に達したため、未確認情報を城の所在地として扱わない')
        if _queue_read_tasks(mem, state):
            return [pad('b')]
        _stage(state, 'blocked')
        return [pad('b')]
    reopens += 1
    state['roster_reopens'] = reopens
    cached_statuses = len(state.get('statuses') or {})
    walked = len(state.get('walked') or ())
    _log(mem, 'post_month_roster_reopen',
         observed_metric={'reopens': reopens, 'limit': MENU_RETRIES,
                          'cached_statuses': cached_statuses,
                          'walked_before_reset': walked,
                          'previous_stage': state.get('stage')},
         reason='個別状態を閉じた後に将軍一覧ではなく親メニューへ戻ったため、確認済み状態を残して一覧を開き直す')
    _reset_for_scan(state)
    _stage(state, 'open_menu')
    if screen.kind == 'main_menu':
        return _main_menu_to_roster_step(screen, state)
    return []


def _open_status(screen, state, frame):
    state['selected'] = screen.selected
    # Every attempt (read or later skipped) belongs to the walk order; the
    # roster end proof compares against walked[0], not names[0], once a
    # general has been skipped.
    walked = state.setdefault('walked', [])
    if screen.selected not in walked:
        walked.append(screen.selected)
    proof = status_return.capture(screen, frame)
    if proof:
        state['status_return'] = proof
    else:
        state.pop('status_return', None)
    _stage(state, 'status')
    return [pad('a')]


def _skip_status(mem, state, *, reason, visible=None, close=True):
    """Leave one unverifiable status page and keep the monthly walk going.

    A single readable-but-foreign name, or one page that stayed unreadable for
    STATUS_RETRIES, used to set ``stage='blocked'``; the next observation then
    called ``_finish`` and failed the whole month (``status_unreadable``),
    throwing away every already-read general.  Record the skip, press B once
    and let ``roster_next`` step to the next row.  The ``skipped`` ledger keeps
    the walk from retrying the same general and keeps ``_complete_scan`` from
    publishing a membership proof or evicting anyone this walk did not read.
    """
    target = state.get('selected')
    if isinstance(target, str) and target:
        skipped = state.setdefault('skipped', [])
        if target not in skipped:
            skipped.append(target)
        walked = state.setdefault('walked', [])
        if target not in walked:
            walked.append(target)
    state.pop('failure', None)
    _log(mem, 'post_month_status_unverified', general=target,
         observed_metric={'visible_general': visible,
                          'phase_reads': state.get('phase_reads'),
                          'skipped': True, 'reason': reason},
         reason='確認できない将軍のステータス画面だけを飛ばし、月次確認の残りを続行する')
    if not close:
        # The panel is already gone (the orphan guard closed a foreign page
        # before this flow ran, or the A never opened one) and the roster is
        # visible: step to the next row instead of pressing B on the roster.
        _stage(state, 'roster')
        state['list_moves'] = int(state.get('list_moves') or 0) + 1
        return [pad('down')]
    _stage(state, 'roster_next')
    return [pad('b')]


def _is_status_panel(screen):
    """The measured status-page text, used only to bound an unreadable read.

    A real panel whose name/egg rows are temporarily unreadable is retried
    STATUS_RETRIES times and then skipped like a mismatch.  Any other text
    frame is not evidence that a status page exists at all, so the flow keeps
    its older fail-fast release for it.
    """
    from .battle_menus import _is_general_status_panel_text
    return _is_general_status_panel_text(screen.text or '')


def _location(screen):
    text = house.location_row(screen)
    if text in CAMP:
        return 'camp'
    if text in CASTLE:
        return 'castle'
    if text in CARRY:
        return 'carry'
    if text in MARCH:
        return 'march'
    return 'unknown'


def _carry_destination(mem, statuses):
    """The hero's castle, preferring his own verified status row."""
    row = statuses.get(NAME) if isinstance(statuses, dict) else None
    if isinstance(row, dict) and row.get('location') == 'castle':
        castle = row.get('castle')
        if isinstance(castle, str) and castle:
            return castle
    from ..os_layer.world import _hero_castle
    castle = _hero_castle(mem)
    if isinstance(castle, str) and castle:
        return castle
    return None


def _fallback_carry(stale, mem, carry):
    """Sample the queue three names per month when no manifest is possible."""
    ordered = [name for name in carry if isinstance(name, str) and name]
    if not ordered:
        return
    window = mem.get('carry_fallback_window')
    window = window if type(window) is int and window >= 0 else 0
    picks = [ordered[(window + index) % len(ordered)]
             for index in range(min(CARRY_RECHECK_BUDGET, len(ordered)))]
    stale.update(picks)
    mem['carry_fallback_window'] = (window + len(picks)) % max(1, len(ordered))


def _clear_dirty_field(mem, state, name, field):
    """A manifest proves location; never re-open only for that field."""
    cache = receipts._persistent_status(mem, partial=True)
    fields = set((cache or {}).get('dirty', {}).get(name) or ())
    fields.discard(field)
    if cache is not None:
        if fields:
            cache['dirty'][name] = sorted(fields)
        else:
            cache['dirty'].pop(name, None)
    if not fields and isinstance(state.get('dirty'), list) and name in state['dirty']:
        state['dirty'].remove(name)


def _apply_manifest(mem, state, names, *, complete, evidence):
    """Bind the hero-castle resident list to every resident at once.

    A listed general is positively in the hero's castle; one who is absent
    while the list is complete is still waiting in the carry queue.  Only
    presence/absence of the *residents* is evidence; a name outside the list
    is never marked as departed here.
    """
    manifest = state.get('manifest') or {}
    castle = manifest.get('castle')
    scope = list(state.get('scope') or [mem.get('chapter'), mem.get('month')])
    now = int(mem.get('tick') or 0)
    statuses = state['statuses']
    raw = [name for name in dict.fromkeys(names)
           if isinstance(name, str) and name]
    # Only names already in the verified roster are used.  A partial OCR name
    # or a brand-new recruit is not a carry arrival and must not create a row
    # from the list alone; the normal roster proof handles new membership.
    listed = [name for name in raw if isinstance(statuses.get(name), dict)]
    initial_residents = []
    if manifest.get('initial_seed') and complete:
        known = receipts.known_generals(raw)
        if len(known) == len(raw) and known:
            initial_residents = list(dict.fromkeys(known))
            if NAME not in initial_residents:
                initial_residents.append(NAME)
    resident_names = list(dict.fromkeys([*listed, *initial_residents]))
    ignored = [name for name in raw if name not in resident_names]
    cache = receipts._persistent_status(mem, partial=True)
    world = _world(mem)
    garrison = world.setdefault('garrison', {})
    if isinstance(castle, str):
        from ..strategy.campaign import canonical_castle_name
        castle = canonical_castle_name(mem, castle)
    if isinstance(castle, str) and resident_names:
        # A complete sortie list is the resident manifest, but keep the hero
        # entry if the list omitted him (a non-sortie display is not proof he
        # left).  An incomplete walk only adds positive evidence.
        if complete and NAME in resident_names:
            # Keep known residents the sortie list omitted (non-sortie display
            # is not evidence they left).  A later full scan still corrects it.
            keep = [name for name, row in statuses.items()
                    if name not in resident_names
                    and row.get('location') == 'castle'
                    and row.get('castle') == castle]
            garrison[castle] = list(dict.fromkeys([*resident_names, *keep]))
        else:
            members = garrison.setdefault(castle, [])
            for name in resident_names:
                if name not in members:
                    members.append(name)
    for other, members in list(garrison.items()):
        if other == castle or not isinstance(members, list):
            continue
        for name in resident_names:
            if name in members:
                members.remove(name)
    eggs = mem.setdefault('house_eggs', {})
    arrived, satisfied = [], []
    for name in listed:
        row = statuses[name]
        if row.get('location') == 'carry':
            arrived.append(name)
        row.update(location='castle', castle=castle,
                   location_observed=True,
                   castle_evidence='hero_castle_manifest',
                   manifest_tick=now)
        _clear_dirty_field(mem, state, name, 'location')
        satisfied.append(name)
        egg = eggs.get(name)
        if isinstance(egg, dict):
            egg.update(location='castle', castle=castle,
                       location_observed=True, month=mem.get('month'),
                       observed_chapter=mem.get('chapter'),
                       observed_tick=now, carry_waiting=False,
                       manifest_tick=now)
    waiting = [name for name, row in statuses.items()
               if row.get('location') == 'carry' and name not in resident_names]
    if complete:
        for name in waiting:
            _clear_dirty_field(mem, state, name, 'location')
            egg = eggs.get(name)
            if isinstance(egg, dict):
                egg.update(location='field', location_observed=True,
                           month=mem.get('month'),
                           observed_chapter=mem.get('chapter'),
                           observed_tick=now, carry_waiting=True,
                           carry_manifest_scope=scope, manifest_tick=now)
    manifest.update(done=True, residents=list(resident_names),
                    complete=bool(complete), arrived=list(arrived),
                    waiting=list(waiting), evidence=evidence)
    state['manifest_done'] = True
    # A list, not a set: this flow state is part of the bot's policy memory and
    # `brains/hanjuku/bot.py` persists that memory as JSON. A `set` here raised
    # TypeError on every write, which the bot reported as an invalid
    # observation (exit 2) and the agent therefore dropped the decided input
    # (g1153 2026-11-08 19:26: the carry manifest stalled to input_stalled).
    state['manifest_satisfied'] = list(resident_names)
    if initial_residents:
        state['initial_home_residents'] = list(initial_residents)
    mem['carry_manifest_scope'] = list(scope)
    mem.pop('carry_manifest_failed_scope', None)
    tracking = mem.get('carry_tracking')
    if (isinstance(tracking, dict)
            and tracking.get('chapter') == mem.get('chapter')):
        tracking['remaining'] = len(waiting)
        tracking['last_manifest_scope'] = list(scope)
        if not waiting:
            tracking['overdue_done'] = False
    _log(mem, 'carry_manifest_read',
         observed_metric={'castle': castle, 'residents': len(resident_names),
                          'ignored': ignored,
                          'arrived': list(arrived), 'waiting': list(waiting),
                          'complete': bool(complete), 'evidence': evidence,
                          'initial_carry_seed': bool(initial_residents)},
         reason='主人公の城の在籍名簿で章またぎ待ち将軍の到着を一括確認')
    if manifest.get('initial_seed') and not initial_residents:
        _log(mem, 'initial_carry_seed_unverified',
             observed_metric={'castle': castle, 'names': len(raw),
                              'complete': bool(complete), 'evidence': evidence},
             reason='章初めの在籍名簿が不完全なため通常の全員確認へフォールバックする')
    for name in arrived:
        _log(mem, 'carry_arrived', general=name, castle=castle,
             reason='章またぎ待ちだった将軍が主人公の城の在籍名簿に現れたため到着とした')
    # A manifest-only month does not run a full roster walk; persist the
    # location/survey update here so the next flow does not repeat it. An
    # initial seed is only a precursor to its cold full walk: persisting that
    # empty snapshot as complete would let a restart skip the walk entirely.
    if not manifest.get('initial_seed'):
        mem['general_statuses'] = {
            'scope': list(scope), 'identity': state.get('identity'),
            'statuses': statuses,
            'dirty': deepcopy((cache or {}).get('dirty') or {}),
            'pending_joins': list((cache or {}).get('pending_joins') or []),
            'suspected_departures': list((cache or {}).get('suspected_departures') or []),
            # A partial ledger stays partial: this list proves one castle only.
            'complete': (cache or {}).get('partial') is not True,
            'partial': (cache or {}).get('partial') is True,
            'unlisted': list((cache or {}).get('unlisted') or []), 'tick': now}


def _merge_persistent_dirty(mem, state):
    cache = receipts._persistent_status(mem, partial=True)
    state['dirty'] = sorted(set(state.get('dirty') or ())
                            | set((cache or {}).get('dirty') or ()))


def _reset_for_scan(state):
    """Start the normal roster walk after the manifest closed the menu."""
    state['names'] = []
    state['complete'] = False
    for key in ('top_confirmed', 'top_seeks', 'list_moves', 'highlight',
                'selected', 'marker_reads', 'markers', 'end_stall',
                'end_stall_selected', 'stray_backouts', 'manifest_scan',
                'skipped', 'walked'):
        state.pop(key, None)
    state['steps'] = 0
    state['phase_reads'] = 0


def _manifest_fail(mem, state, reason):
    state['manifest_failed'] = reason
    mem['carry_manifest_failed_scope'] = list(state.get('scope') or [])
    _log(mem, 'carry_manifest_unverified',
         observed_metric={'reason': reason, 'stage': state.get('stage'),
                          'castle': (state.get('manifest') or {}).get('castle')},
         reason='主人公の城の在籍名簿を読めないため、待ち将軍の一括確認を翌月へ延期する')
    state.pop('job', None)
    state.pop('manifest_scan', None)
    _stage(state, PostMonthStage.MANIFEST_CLOSE)
    return []


def _manifest_step(screen, mem, state):
    stage = state.get('stage')
    if stage == PostMonthStage.MANIFEST:
        if screen.kind == 'map':
            manifest = state.get('manifest') or {}
            state['job'] = {'kind': 'manifest',
                            'name': manifest.get('name') or NAME}
            state['seeks'] = 0
            _stage(state, 'task_menu')
            return [pad('x')]
        if screen.kind in STRAY_MENU_KINDS or house.roster(screen):
            return [pad('b')]
        # Waiting for the field map, like 'await_map': any other foreground
        # (a merchant visit, an event, a target picker) belongs to its own
        # handler. g1163 2026-11-11 09:20: a 行商人 quantity prompt was held
        # here with no input for 150 s until the frozen-screen fallback B,
        # then its quantity screen the same way (manifest at 275 steps).
        return None
    if stage == PostMonthStage.MANIFEST_LIST:
        return _manifest_list_step(screen, mem, state)
    if stage == PostMonthStage.MANIFEST_CLOSE:
        return _manifest_close_step(screen, mem, state)
    return []


def _manifest_list_step(screen, mem, state):
    """Walk the castle's しゅつげき general list and read every resident.

    The castle status panel only exposes five rows in the current reader and
    has no scroll handling (live hero castle 2026-11-08 already held six), so
    the sortie list is the reliable resident manifest.  Only Down and B are
    sent; no general is ever selected.
    """
    from ..os_layer.readers import _current, _present_generals
    if screen.kind == 'castle_menu':
        # Open as soon as the castle menu is readable; the old (3, 6) gate
        # spent two whole observations idle before the first input.  Resend
        # only on alternating early frames when the menu did not transition.
        if state.get('phase_reads') in (1, 3, 5):
            move = menu_to(screen, 'しゅつげき')
            actions = menu_confirm_actions(screen, 'しゅつげき', mem, move=move)
            if actions is not None:
                return actions
        if state.get('phase_reads') >= STATUS_RETRIES:
            return _manifest_fail(mem, state, 'general_list_not_opened')
        return []
    if screen.kind != 'general_list':
        if screen.kind == 'map':
            return _manifest_fail(mem, state, 'general_list_closed')
        if screen.kind in ('castle_info', 'main_menu') or house.roster(screen):
            return [pad('b')]
        return []
    present = _present_generals(screen)
    if present is None:
        if state.get('phase_reads') >= STATUS_RETRIES:
            return _manifest_fail(mem, state, 'general_list_unreadable')
        return []
    if not present:
        return _manifest_fail(mem, state, 'general_list_empty')
    cur = _current(screen)
    if not cur or cur[2] not in present:
        if state.get('phase_reads') >= STATUS_RETRIES:
            return _manifest_fail(mem, state, 'general_list_cursor_unreadable')
        return []
    scan = state.get('manifest_scan')
    if not isinstance(scan, dict):
        scan = state['manifest_scan'] = {
            'anchor': cur[2], 'last': cur[2], 'names': [], 'presses': 0,
            'stalls': 0, 'end': None}
    scan['names'] += [name for name in present if name not in scan['names']]
    if cur[2] != scan['last']:
        scan['last'] = cur[2]
        scan['stalls'] = 0
        if cur[2] == scan['anchor']:
            scan['end'] = 'wrapped'
    elif scan['presses']:
        scan['stalls'] += 1
        if scan['stalls'] >= 3:
            scan['end'] = 'stalled'
    if not scan['end'] and scan['presses'] >= 16:
        scan['end'] = 'limit'
    if scan['end']:
        _apply_manifest(mem, state, scan['names'],
                        complete=scan['end'] in ('wrapped', 'stalled'),
                        evidence=scan['end'])
        _stage(state, PostMonthStage.MANIFEST_CLOSE)
        return [pad('b')]
    scan['presses'] += 1
    return [pad('down')]


def _manifest_close_step(screen, mem, state):
    if screen.kind in ('general_list', 'castle_menu', 'castle_info', 'main_menu'):
        return [pad('b')]
    if screen.kind != 'map':
        if house.roster(screen):
            return [pad('b')]
        return []
    manifest = state.get('manifest') or {}
    if state.get('manifest_failed'):
        mem['carry_manifest_failed_scope'] = list(state['scope'])
    if manifest.get('then_scan'):
        _reset_for_scan(state)
        _stage(state, 'await_map')
        return []
    if manifest.get('then_process') or state.get('tasks'):
        _stage(state, 'process')
        return []
    _finish(mem, state)
    return []


def _note_roster_walked(state, name):
    if name not in state['names']:
        state['names'].append(name)
    walked = state.setdefault('walked', [])
    if name not in walked:
        walked.append(name)


def _record_initial_carry(mem, state, name):
    """Record a chapter-start nonresident as waiting in the carry queue."""
    now = int(mem.get('tick') or 0)
    state['statuses'][name] = {
        'general': name, 'location': 'carry', 'carry_waiting': True,
        'castle': None, 'location_observed': True,
        'location_source': 'initial_home_manifest_absence',
        'month': mem.get('month'), 'observed_chapter': mem.get('chapter'),
        'observed_tick': now, 'tick': now}
    if name in state.get('dirty', ()):
        state['dirty'].remove(name)
    _note_roster_walked(state, name)
    carry_seen = state.setdefault('carry_seen', [])
    if name not in carry_seen:
        carry_seen.append(name)
    _log(mem, 'post_month_initial_carry_waiting', general=name,
         observed_metric={'castle': (state.get('manifest') or {}).get('castle')},
         reason='章初め本城在城名簿にないため、出撃・戦闘前の引き継ぎ待ちとして確定する')


def _initial_home_residents(state):
    residents = state.get('initial_home_residents')
    if not isinstance(residents, list) or not residents:
        return None
    clean = [name for name in residents if isinstance(name, str) and name]
    return clean or None


def _roster_skip_kind(state, name):
    """Why this visible row may advance without opening its status page."""
    if name in state['statuses'] and name not in state.get('dirty', ()):
        return 'cached'
    residents = _initial_home_residents(state)
    if residents is not None and name not in residents:
        return 'initial_carry'
    return None


def _record_roster_skip(mem, state, name, kind):
    if kind == 'initial_carry':
        _record_initial_carry(mem, state, name)
    else:
        _note_roster_walked(state, name)


def _visible_skip_batch(mem, state, screen, names):
    """Batch down inputs across visible rows whose skip evidence is already known."""
    selected = screen.selected
    if selected not in names:
        return None
    current = names.index(selected)
    first_need = None
    for index in range(current + 1, len(names)):
        if _roster_skip_kind(state, names[index]) is None:
            first_need = index
            break
    if first_need is not None and first_need - current <= VISIBLE_LIST_BATCH_MAX:
        landing, process_through = first_need, first_need - 1
    else:
        landing = min(len(names) - 2, current + VISIBLE_LIST_BATCH_MAX)
        if landing <= current:
            return None
        process_through = landing
    if landing - current < 2:
        return None
    planned = []
    for index in range(current + 1, process_through + 1):
        kind = _roster_skip_kind(state, names[index])
        if kind is None:
            return None
        planned.append((names[index], kind))
    actions = roster_list_batch(screen, names[landing])
    if actions is None:
        return None
    for name, kind in planned:
        _record_roster_skip(mem, state, name, kind)
    return actions


def _advance_after_roster_skip(mem, state, screen, names):
    actions = _visible_skip_batch(mem, state, screen, names)
    if actions is None:
        state['list_moves'] = state.get('list_moves', 0) + 1
        return [pad('down')]
    presses = sum(1 for action in actions
                  if isinstance(action, dict) and action.get('type') == 'pad'
                  and action.get('buttons') == ['down'])
    state['list_moves'] = state.get('list_moves', 0) + max(1, presses)
    return actions


def _static_marker(state, marker):
    """True when this marker box already failed to resolve for another general.

    A box that never produced a castle candidate is a static decoration, not a
    transient sprite miss: re-reading it costs one observation per read and
    cannot give any general a castle (g1163 2026-11-09 09:58-10:02: box
    [59,120,64,125] repeated for twenty generals, four reads each).

    The roster list's own scroll arrow (outside ``MAP_PANEL_RIGHT`` / reason
    ``scroll_arrow``) is NOT a map decoration: ``selection_marker`` falls back
    to it whenever the real in-map triangle is blinked off for a frame, so
    memorising it would skip the blink retry loop and force an expensive
    per-general SELECT locate (#4910).
    """
    if not isinstance(marker, dict):
        return False
    if marker.get('marker_reason') == 'scroll_arrow':
        return False
    box = tuple(marker.get('box') or ())
    if not box:
        return False
    if len(box) >= 3 and box[2] >= MAP_PANEL_RIGHT:
        return False
    if marker.get('castle_candidate'):
        state.pop('static_marker', None)   # this box can resolve; remember nothing
        return False
    static = box == tuple(state.get('static_marker') or ())
    if not static:
        state['static_marker'] = list(box)
    return static


def _map_anchor(mem):
    """Map camera snapshot taken when the post-month sequence starts.

    A roster walk runs far longer than the 30-tick ``nav_last`` freshness the
    army-marker fallback demands, so the per-sequence camera is pinned here:
    the camera cannot move while menus are open over the field.
    """
    last = mem.get('nav_last') or {}
    cell = mem.get('cursor')
    if (not mem.get('uncertain') and last.get('kind') == 'map'
            and isinstance(cell, (list, tuple)) and len(cell) == 2
            and isinstance(last.get('screen'), list) and len(last['screen']) == 2
            and type(mem.get('tick')) is int):
        return {'cell': list(cell), 'screen': list(last['screen']),
                'tick': mem['tick']}
    return None


def _marker(mem, frame, general=None):
    """Record the roster selection triangle and bind its castle from the map.

    The roster draws a white/gray inverted triangle over the selected general.
    The red army marker of the Y view is a different sprite and sits on the
    hero, so it cannot answer "which castle is this general in". The measured
    roster marker is therefore read first; the older red-triangle/camera
    heuristic stays only as a fallback for frames where that sprite is absent.
    """
    if frame is None:
        return None
    from ..os_layer.readers import marker_castle, selection_marker
    marker = selection_marker(frame) if hasattr(frame, 'pixel') else None
    if marker is not None:
        result = {'box': list(marker['box']), 'source': 'selection_marker'}
        _why = {}
        mapped = marker_castle(frame, mem.get('chapter') or 0,
                               hint=_recorded_castle(mem, general), evidence=_why)
        result['marker_reason'] = _why.get('reason')
        # Near-miss geometry (docich#4745): a systematic chapter-cell offset
        # looks different from a single bad marker once distance/nearest land
        # in the log.
        for key in ('field', 'distance', 'nearest', 'hint', 'hint_distance'):
            if key in _why:
                result['marker_' + key] = _why[key]
        # A triangle without any castle flag on the same map is not enough to
        # name a castle; leave it to the SELECT/status confirmation task.
        if isinstance(mapped, dict) and int(mapped.get('icons') or 0) >= 1:
            result['castle_candidate'] = mapped['castle']
            result['mapping'] = mapped
            result['icons_seen'] = mapped['icons']
        else:
            # Distinguish a missing flag sprite from a visible flag with an
            # uncalibrated or ambiguous chart match in live diagnostics.
            from ..os_layer.readers import _map_icon_centres
            result['icons_seen'] = len(_map_icon_centres(frame))
        return result
    boxes = [b for b in world_markers(frame)
             if b[2] < 164 and b[3] < 150]
    if len(boxes) != 1:
        # No white selection triangle and no single army marker either: the
        # monthly walk pays a status panel for this, so name the cause
        # (g1163 2026-11-09 23:35-23:37: 20 of 25 markers were unbound with no
        # recorded reason).
        return {'box': None, 'source': 'none',
                'marker_reason': 'no_selection_marker' if not boxes else 'many_markers',
                'candidate_boxes': [list(b) for b in boxes[:4]]}
    box = boxes[0]
    result = {'box': list(box), 'source': 'roster_triangle_candidate',
              'marker_reason': 'army_marker_fallback'}
    last = mem.get('nav_last') or {}
    cell = mem.get('cursor')
    fresh = (not mem.get('uncertain') and last.get('kind') == 'map'
             and isinstance(cell, (list, tuple)) and len(cell) == 2
             and isinstance(last.get('screen'), list) and len(last['screen']) == 2
             and type(mem.get('tick')) is int and type(last.get('tick')) is int
             and 0 <= mem['tick'] - last['tick'] <= 30)
    if not fresh:
        # The sequence's own camera snapshot still describes the frame: the
        # field camera cannot move while the roster is open over it.
        anchor = (_flow(mem).get('post_month_status') or {}).get('map_anchor')
        if (mem.get('uncertain') or not isinstance(anchor, dict)
                or not isinstance(anchor.get('cell'), list)
                or len(anchor['cell']) != 2
                or not isinstance(anchor.get('screen'), list)
                or len(anchor['screen']) != 2):
            return result
        cell = anchor['cell']
        last = {'screen': anchor['screen']}
    # Main-menu roster draws on top of the last field camera. The camera did
    # not move while the roster is open; retain only a unique near-castle hit.
    from ... import hanjuku_chart as chart
    mx = (box[0] + box[2]) / 2
    my = (box[1] + box[3]) / 2
    camera = [cell[a] - last['screen'][a] for a in (0, 1)]
    near = [name for name, xy in chart.castles(mem.get('chapter') or 0).items()
            if abs(xy[0] - mx - camera[0]) <= 8
            and abs(xy[1] - my - camera[1]) <= 8
            and not chart.is_boss_castle(name)]
    if len(near) == 1:
        result['castle_candidate'] = near[0]
    return result


def _castle_status_residents(screen, state):
    """Cleanly readable resident names on the visible castle-status page.

    Unlike the full-roster reader used by ``house.castle_check``, a bad row is
    skipped rather than discarding the other clean rows: the unread resident
    simply keeps its own locate task for a later opening.
    """
    names = []
    for row in screen.lines:
        if not 95 <= row.y <= 159 or (row.y - 95) % 16:
            continue
        cells = dict(row.cells)
        if cells.get(144) == UNKNOWN:
            continue
        name = dict(row.spans()).get(144)
        if not name or not _name_read_cleanly(row, name):
            continue
        names.append(name)
    names = house._general_names(list(dict.fromkeys(names)))
    valid = set((state.get('statuses') or {})) | set(state.get('names') or ())
    return [name for name in names if name in valid]


def _panel_may_house(screen, state, name, job):
    """Whether this castle panel can stand for the recalled general's place.

    His own row is proof. A panel whose every resident was read without him is
    proof of the opposite. With rows still unread, the named SELECT is the
    anchor, unless a tent was in view and the A may just have missed it.
    """
    residents = _castle_status_residents(screen, state)
    if name in residents:
        return True
    total = next((dict(row.spans()).get(176) for row in screen.lines if row.y == 79), None)
    if total is not None and total.isdigit() and int(total) == len(residents):
        return False
    return not job.get('tent_seen')


def _confirm_castle_co_residents(mem, state, castle, primary, screen):
    """Assign the other visible residents and consume their locate tasks."""
    residents = _castle_status_residents(screen, state)
    confirmed = []
    for other in residents:
        if other == primary:
            continue
        if _assign(mem, other, castle, evidence='native_castle_status_co_resident'):
            confirmed.append(other)
    if not confirmed:
        return
    wanted = set(confirmed)
    remaining = []
    consumed = []
    for task in state.get('tasks') or ():
        if (isinstance(task, dict) and task.get('kind') == 'locate'
                and task.get('name') in wanted):
            consumed.append(task['name'])
        else:
            remaining.append(task)
    state['tasks'] = remaining
    _log(mem, 'post_month_co_residents_confirmed', general=primary, castle=castle,
         observed_metric={'residents': residents, 'confirmed': confirmed,
                          'tasks_consumed': consumed},
         reason='同じ城ステータス画面に表示された在城将軍を一括確定し、重複する所在確認を省略する')


def _staging_castle(mem, castle):
    from ..strategy import routes
    from ... import hanjuku_chart as chart
    return (routes.staging_phase(mem) is not None
            and castle == chart.boss_staging(mem.get('chapter') or 0)['castle'])


def _assign(mem, name, castle, *, evidence):
    """Make an observed residence immediately available to the planner."""
    from ..os_layer.world import _owned
    from ..strategy.campaign import canonical_castle_name
    castle = canonical_castle_name(mem, castle)
    if castle not in _owned(mem):
        return False
    garrison = _world(mem).setdefault('garrison', {})
    for other, names in garrison.items():
        if other != castle and isinstance(names, list) and name in names:
            names.remove(name)
    if isinstance(garrison.get(castle), list) or not _staging_castle(mem, castle):
        occupants = garrison.setdefault(castle, [])
        if name not in occupants:
            occupants.append(name)
    # else: a recruit dropped the staging castle's list. Rebuilt from this one
    # name it read as a castle of one, with the hero gone and no spare for a
    # boss wave (g1754 2026-12-22 14:38). Left unread, the next order opens the
    # castle and reads everyone.
    row = (_flow(mem).get('post_month_status') or {}).get('statuses', {}).get(name)
    if isinstance(row, dict):
        row.update(castle=castle, castle_evidence=evidence)
    from ..strategy.orders import _continue_transit_sorties
    _continue_transit_sorties(mem, castle, [name])
    unknown = _world(mem).get('general_location_unknown')
    if isinstance(unknown, list) and name in unknown:
        unknown.remove(name)
    _log(mem, 'post_month_location_confirmed', general=name, castle=castle,
         reason='将軍本人の現在位置と城の実表示を対応させて在城リストを更新')
    return True


def _forget_field_residents(mem, name):
    for occupants in (_world(mem).get('garrison') or {}).values():
        if isinstance(occupants, list) and name in occupants:
            occupants.remove(name)


def _forget_pending(mem, name):
    pending = _world(mem).get('castle_location_pending')
    if isinstance(pending, dict):
        pending.pop(name, None)


def _note_pending_castle(mem, name, castle, *, evidence):
    """Keep a measured castle name until the ownership cache catches up.

    A general's own status can say しろのなかにいます while the roster triangle
    (or the castle status panel opened at his SELECT) names a castle the Y map
    still shows as enemy: the castle was taken moments ago and ``captured`` has
    not been refreshed yet (g1139 2026-11-07: ポワソン took ジュメルズ at 00:03,
    the roster bound him to it at 00:04, and the locate task spent three
    12-read waits because ``_assign`` kept rejecting the name; the Y map only
    recorded the capture at 00:09). The castle name is observed; only
    ownership is missing, so keep it here and never add him to a garrison of a
    castle we do not own yet. ``_promote_pending`` binds it once the Y map
    confirms the flag, without another SELECT round trip.
    """
    if not isinstance(name, str) or not isinstance(castle, str):
        return
    from ..strategy.campaign import canonical_castle_name
    castle = canonical_castle_name(mem, castle)
    world = _world(mem)
    pending = world.get('castle_location_pending')
    if not isinstance(pending, dict):
        pending = world['castle_location_pending'] = {}
    previous = pending.get(name)
    pending[name] = {'castle': castle, 'chapter': mem.get('chapter'),
                     'tick': int(mem.get('tick') or 0), 'evidence': evidence}
    # He is verifiably in *a* castle, just not one we may place him in yet. An
    # older garrison entry at another castle is no longer his observed station.
    _forget_field_residents(mem, name)
    row = ((_flow(mem).get('post_month_status') or {}).get('statuses') or {}).get(name)
    if isinstance(row, dict):
        row.update(castle=castle, castle_evidence=evidence, castle_pending=True)
    cached = ((receipts._persistent_status(mem, partial=True) or {}).get('statuses') or {}).get(name)
    if isinstance(cached, dict):
        # The full-scan snapshot was written before this locate task ran.
        cached.update(castle=castle, castle_evidence=evidence, castle_pending=True)
    if not isinstance(previous, dict) or previous.get('castle') != castle:
        _log(mem, 'post_month_castle_pending_ownership', general=name, castle=castle,
             observed_metric={'evidence': evidence, 'tick': int(mem.get('tick') or 0)},
             reason='城名は実画面で確認できたが所有一覧が未更新のため、所有確認まで在城一覧へ入れない')


def _promote_pending(mem, statuses):
    """Bind a remembered castle once the Y map proves it is ours."""
    pending = _world(mem).get('castle_location_pending')
    if not isinstance(pending, dict) or not pending:
        return 0
    from ..os_layer.world import _owned
    owned = _owned(mem)
    cache = receipts._persistent_status(mem, partial=True)
    promoted = 0
    for name in list(pending):
        record = pending.get(name)
        if not isinstance(record, dict) or record.get('chapter') != mem.get('chapter'):
            pending.pop(name, None)
            continue
        castle = record.get('castle')
        if not isinstance(castle, str) or castle not in owned:
            continue
        if not _assign(mem, name, castle, evidence='pending_ownership_confirmed'):
            continue
        pending.pop(name, None)
        promoted += 1
        row = statuses.get(name) if isinstance(statuses, dict) else None
        if isinstance(row, dict):
            row.update(castle=castle, castle_evidence='pending_ownership_confirmed')
            row.pop('castle_pending', None)
        cached = ((cache or {}).get('statuses') or {}).get(name)
        if isinstance(cached, dict):
            cached.update(castle=castle, castle_evidence='pending_ownership_confirmed')
            cached.pop('castle_pending', None)
    return promoted


def _complete_scan_blocked(state):
    """Which membership-proof guard still fails, for the failure record.

    ``post_month_status_unverified`` names the guard so a live
    ``roster_end_unconfirmed`` can be triaged from the decision log alone
    instead of a frame-by-frame replay (v506's residual problem).
    """
    names = list(state.get('names') or ())
    if not names or not state.get('top_confirmed'):
        return 'top_unconfirmed'
    if len(set(names)) != len(names):
        return 'duplicate_names'
    statuses = state.get('statuses')
    if (not isinstance(statuses, dict)
            or any(not isinstance(statuses.get(name), dict) for name in names)):
        return 'status_unread'
    if any(name in state.get('dirty', ()) for name in names):
        return 'dirty'
    if any(statuses[name].get('location') == 'unknown' for name in names):
        return 'location_unknown'
    return None


def _skipped_names(state):
    """Generals whose status page could not be verified in this walk.

    A skipped general is *not* a read status and must never enter ``names``:
    the names list is the membership proof that can evict absent generals.
    Keep the skip order (the roster walk itself is the ordering) and accept
    only non-empty strings so a corrupt persisted list cannot grow the walk.
    """
    skipped = state.get('skipped')
    if not isinstance(skipped, list):
        return []
    return [name for name in dict.fromkeys(skipped)
            if isinstance(name, str) and name]


def _roster_end_assumable(mem, state):
    """The walk listed the game's whole roster, only its end pixels failed.

    The roster caps at 32 (``MAX_SCAN``): once a walk that started at the hero
    has collected that many names, every resident is enumerated even when the
    live 299x224 frame shows no scroll-end pixels and ``down`` on the last row
    is a no-op (g1163 2026-11-09 19:00/19:17: ``roster_end_unconfirmed`` with
    ``names: 32`` and 13 stalled reads). The month then continues into the
    per-general tasks instead of dropping them, and nothing is evicted because
    ``complete`` stays False.

    A shorter roster hits the same dead end: a full last page stalls on its
    last row, and a wrapped or short page still fails when one membership
    guard (``location: unknown`` from an unrecognised status sentence, a
    duplicate OCR name) never passes ``_complete_scan``. The country's own
    headcount is the game's membership count: an enumeration that matches the
    verified ``country_general_count`` for this scope, with every collected
    name's status read and none still dirty, is the same proof the 32-name
    ceiling gives -- continue into the tasks, still with ``complete`` False.
    """
    names = list(state.get('names') or ())
    skipped = _skipped_names(state)
    if (not names and not skipped) or not state.get('top_confirmed'):
        return False
    if len(names) + len(skipped) >= MAX_SCAN:
        return True
    statuses = state.get('statuses')
    if (not isinstance(statuses, dict)
            or len(set(names)) != len(names)
            or any(not isinstance(statuses.get(name), dict) for name in names)
            or any(name in state.get('dirty', ()) for name in names)):
        return False
    country = mem.get('country_general_count')
    if not isinstance(country, dict):
        return False
    count = receipts.country_count(mem, 'generals')
    return (type(count) is int and count == len(names) + len(skipped)
            and country.get('scope') == list(state.get('scope') or []))


def _recorded_castle(mem, name):
    """The castle this general was last recorded in, when it is known."""
    if not isinstance(name, str) or not name:
        return None
    row = ((_flow(mem).get('post_month_status') or {}).get('statuses') or {}).get(name)
    if isinstance(row, dict) and isinstance(row.get('castle'), str):
        return row['castle']
    cached = ((mem.get('general_statuses') or {}).get('statuses') or {}).get(name)
    if isinstance(cached, dict) and isinstance(cached.get('castle'), str):
        return cached['castle']
    house = (mem.get('house_eggs') or {}).get(name)
    if isinstance(house, dict) and isinstance(house.get('castle'), str):
        return house['castle']
    return None


def _complete_scan(mem, state):
    skipped = _skipped_names(state)
    if ((not state['names'] and not skipped)
            or len(set(state['names'])) != len(state['names'])
            or not state.get('top_confirmed')
            or any(name not in state['statuses'] for name in state['names'])
            or any(name in state.get('dirty', ()) for name in state['names'])
            or any(state['statuses'][name].get('location') == 'unknown'
                   for name in state['names'])):
        return False
    country = mem.get('country_general_count') or {}
    mismatch = (isinstance(country, dict) and country.get('scope') == state['scope']
                and country.get('identity') == state['identity']
                and type(country.get('count')) is int
                and country['count'] != len(state['names']) + len(skipped))
    if mismatch:
        # #3751: the walk reached its end (every observed name read, none
        # dirty) but the national headcount drifted mid-visit -- g1153
        # 8-10 counted 32, then ポセイドン fell in battle and the roster
        # walked 31. A mismatched count is not a membership proof, so no
        # departure, prune or 'complete' publication -- but the read
        # statuses are still evidence: run their tasks instead of losing
        # the whole month's recalls to roster_end_unconfirmed.
        state['count_mismatch'] = int(country['count'])
        _log(mem, 'roster_count_mismatch',
             observed_metric={'country': country['count'],
                              'roster': len(state['names']) + len(skipped),
                              'generals': len(state['statuses'])},
             reason='国人数と名簿末尾が一致しない（走査中の死亡・加入の可能性）ため、'
                    '除籍は行わず読めた将軍のタスクだけを実行する')
    if skipped:
        # A name we could not verify is not a membership proof: never publish
        # complete and never evict a general this walk merely failed to read.
        # The read statuses are still usable, so continue into their tasks.
        state['skipped_count'] = len(skipped)
        state.pop('count_mismatch', None)
        state['complete'] = False
        _log(mem, 'post_month_status_skipped',
             observed_metric={'skipped': list(skipped),
                              'read': len(state['names']),
                              'generals': len(state['statuses'])},
             reason='ステータスを確認できなかった将軍を飛ばして月次確認を継続し、'
                    '除籍は行わず読めた将軍のタスクだけを実行する')
    elif not mismatch:
        state.pop('count_mismatch', None)
        state['complete'] = True
    else:
        state['complete'] = False
    state['steps'] = 0
    # A *complete* roster walk proves that missing names have left. A battle
    # defeat by itself never proves death. Exclude absent names and all their
    # pending/field references only after this membership proof.
    if state['complete']:
        missing = set(state['statuses']) - set(state['names'])
        for name in missing:
            receipts.record_departure(mem, name)
            _forget_field_residents(mem, name)
            _forget_pending(mem, name)
            for key in ('house_eggs', 'egg_types', 'egg_uses', 'egg_memory'):
                if isinstance(mem.get(key), dict):
                    mem[key].pop(name, None)
            for key in ('egg_recheck', 'roster_pending_joins'):
                if isinstance(mem.get(key), list):
                    mem[key] = [actor for actor in mem[key] if actor != name]
            # ``general_location_unknown`` lives in the world region; the flat
            # read here never matched it, so a departed general stayed queued for
            # a status confirmation he could never receive.
            unknown = _world(mem).get('general_location_unknown')
            if isinstance(unknown, list) and name in unknown:
                unknown.remove(name)
            _log(mem, 'post_month_general_departed', general=name,
                 reason='将軍名簿を末尾まで実測したが本人がいないため旧状態を除籍')
        # A name that was never in the cached statuses cannot be purged by the
        # ``missing`` loop above, yet the completed walk is the same membership
        # proof: only names on this list are employed generals.
        world = _world(mem)
        unknown = world.get('general_location_unknown')
        if isinstance(unknown, list):
            known = set(state['names'])
            kept = [name for name in unknown if name in known]
            if len(kept) != len(unknown):
                world['general_location_unknown'] = kept
        state['statuses'] = {name: state['statuses'][name] for name in state['names']}
    carry = [name for name, row in state['statuses'].items()
             if row.get('location') == 'carry']
    if state['complete']:
        tracking = mem.get('carry_tracking')
        if carry:
            if (not isinstance(tracking, dict)
                    or tracking.get('chapter') != mem.get('chapter')):
                mem['carry_tracking'] = {
                    'chapter': mem.get('chapter'), 'initial': len(carry),
                    'remaining': len(carry), 'started': list(state['scope']),
                    'last_scope': list(state['scope']), 'months': 0,
                    'overdue_done': False}
            else:
                tracking['initial'] = max(int(tracking.get('initial') or 0),
                                          len(carry))
                tracking['remaining'] = len(carry)
        else:
            mem.pop('carry_tracking', None)
    _count_boss_camps(mem, state['statuses'], list(state['scope']),
                      _boss_unlocked(mem), fresh=True)
    state['tasks'] = _tasks(state['statuses'], state['names'],
                            mem.get('boss_camp_exempt'), camp_stays=_camp_stays(mem),
                            road=_road_skips_checks(mem),
                            boss_unlocked=_boss_unlocked(mem),
                            chapter=mem.get('chapter'), mem=mem)
    # One repair attempt a month: an attempt that ended before the walk leaves
    # his cached row broken, and would only repeat the same trip.
    tried = state.get('pre_scan_repaired') or ()
    state['tasks'] = [job for job in state['tasks']
                      if job['kind'] != 'repair' or job['name'] not in tried]
    # A partial ledger is read again next month. A general who fell during this
    # walk must be measured first; a proven roster settles that question itself.
    fallen = ((receipts._persistent_status(mem, partial=True) or {}).get('suspected_departures')
              if state.get('count_mismatch') else None) or ()
    mem['general_statuses'] = {
        'scope': list(state['scope']), 'identity': state['identity'],
        'statuses': state['statuses'],
        'dirty': {name: ['egg', 'hp', 'location'] for name in fallen
                  if name in state['statuses']}, 'pending_joins': [],
        'suspected_departures': [], 'complete': bool(state['complete']),
        'partial': bool(state.get('count_mismatch')),
        'unlisted': ([name for name in state['statuses'] if name not in state['names']]
                     if state.get('count_mismatch') else []),
        'tick': int(mem.get('tick') or 0)}
    queue = state['tasks']
    # Commit the same full-survey contract that the existing planner, payroll
    # and egg-repair logic already understand. This is a verified per-general
    # scan, unlike the earlier month-menu names-only count.
    if state['complete']:
        mem['recruit_roster'] = {
            'chapter': state['scope'][0], 'month': state['scope'][1],
            'tick': state['started_tick'], 'identity': state['identity'],
            'names': list(state['names']),
            'wages': {name: receipts.fixed_wage(name) for name in state['names']},
            'complete': False}
        receipts.complete(mem, {
            'roster_started': state['started_tick'], 'seen': list(state['names']),
            'roster_end_observed': True})
    _stage(state, 'process')
    _log(mem, 'post_month_status_complete',
         observed_metric={'generals': list(state['names']),
                          'skipped': list(skipped),
                          'carry': carry, 'tasks': list(queue)},
         reason=('確認できない将軍を飛ばし、読めた将軍の卵・所在地だけを確定して処理を開始'
                 if skipped else
                 '全将軍の個別卵・所在地を確認したため帰還・修理・所在確定を開始'
                 if not carry else
                 '全将軍の個別卵・所在地を確認し、章またぎ待ちは在籍名簿の確認へ委ねる'))
    return True


def _finish(mem, state):
    failure = state.get('failure')
    carry = [name for name, row in (state.get('statuses') or {}).items()
             if row.get('location') == 'carry']
    _flow(mem)['post_month_status_last'] = {
        'scope': list(state['scope']), 'complete': bool(state['complete']),
        'statuses': state['statuses'], 'failed': failure,
        'skipped': _skipped_names(state),
        'manifest': state.get('manifest'),
        'manifest_done': bool(state.get('manifest_done')),
        'manifest_failed': state.get('manifest_failed'),
        'carry': carry,
        'tick': int(mem.get('tick') or 0)}
    _flow(mem).pop('post_month_status', None)
    _log(mem, 'post_month_sequence_finished',
         observed_metric={'complete': bool(state['complete']), 'failed': failure,
                          # How long the monthly walk took, in ticks: the only
                          # way to prove a reuse change helped (a run without
                          # this field cannot be compared with the next one).
                          'elapsed_ticks': max(0, int(mem.get('tick') or 0)
                                               - int(state.get('started_tick') or 0)),
                          'manifest': bool(state.get('manifest_done')),
                          'manifest_failed': state.get('manifest_failed'),
                          'carry': carry,
                          'remaining': list(state.get('tasks') or [])},
         reason=('確認できなかった月次情報を城の所在地として扱わず、通常の出撃計画へ制御を返す'
                 if failure else
                 '章またぎ待ちの在籍名簿を確認し、他の将軍の変更がなければ通常の計画へ制御を返す'
                 if state.get('manifest_done') else
                 '月次の個別確認と状態別の処理を終えて通常攻略の計画へ制御を返す'))


def _grant_sortie_turn(mem, state):
    """第12話のボス攻略中は、将軍別の処理1件ごとに出撃1件へマップを譲る。

    g1754 2026-12-22 16:38-16:52: 当月の出撃が1件出た後は譲らないため、8件の帰還・
    修理が防衛戦の合間のマップを全て使い、奪還もボス波も16:35から始まらなかった。
    譲るのは次の1件が出るまでで、合計は従来の月内上限 (SORTIE_FLOOR_YIELDS) に入る。
    """
    from ..strategy import routes
    from . import map as map_flow
    if routes.staging_phase(mem) != 'ready':
        return
    state['sortie_turn_yields'] = 0
    state['sortie_turn_launches'] = int(map_flow._month_sorties(mem).get('launches') or 0)
    state.pop('floor_idle_yields', None)
    state.pop('floor_idle_logged', None)


def _sortie_turn_open(mem, state):
    """True while the month, or the last finished task, still owes a sortie."""
    from . import map as map_flow
    launches = int(map_flow._month_sorties(mem).get('launches') or 0)
    granted = state.get('sortie_turn_launches')
    return launches == 0 or (type(granted) is int and launches <= granted
                             and int(state.get('sortie_turn_yields') or 0) < SORTIE_TURN_YIELDS)


def _task_complete(mem, state, *, result):
    job = state.get('job') or {}
    if job.get('kind') == 'repair' and job.get('pre_scan') and job.get('name'):
        state.setdefault('pre_scan_repaired', []).append(job['name'])
    if job.get('kind') == 'locate' and result != 'castle_verified':
        name = job.get('name')
        if name and name not in _world(mem).setdefault('general_location_unknown', []):
            _world(mem)['general_location_unknown'].append(name)
        _forget_field_residents(mem, name)
    _log(mem, 'post_month_task_result',
         general=job.get('name'), resulting_event=result,
         observed_metric={'task': job.get('kind')},
         reason='将軍別の処理を終了し次の将軍の処理へ進む')
    if result in SORTIE_TURN_RESULTS:
        _grant_sortie_turn(mem, state)
    state.pop('job', None)
    state['steps'] = 0
    _stage(state, 'process')


def recall_opened_castle(mem, recall):
    """Turn a camp recall whose A opened a castle into this month's locate.

    The castle menu is already open, so the locate goes on from its ステータス
    row: the castle name is read once and the general stops being a camper.
    """
    state = _flow(mem).get('post_month_status')
    job = state.get('job') if isinstance(state, dict) else None
    if (not isinstance(job, dict) or state.get('stage') != PostMonthStage.WAIT_RECALL
            or job.get('kind') not in ('recall', 'boss_move')
            or not job.get('name') or job['name'] != recall.get('general')):
        return False
    _flow(mem).pop('recall', None)
    state['job'] = {'kind': 'locate', 'name': job['name'], 'from_recall': True,
                    'tent_seen': bool(recall.get('tent_seen'))}
    state['steps'] = 0
    state['locate_retries'] = 0
    _stage(state, PostMonthStage.LOCATE_INFO)
    _log(mem, 'post_month_recall_opened_castle', general=job['name'],
         observed_metric={'task': job['kind'], 'target': recall.get('target')},
         reason='帰還のため本人の位置で決定したら城メニューが開いた。閉じてやり直さず、'
                'ステータスで城名を確かめる')
    return True


def _recall_found_home(mem, state, name):
    """His status said camp; the castle panel is newer. Drop the camp facts."""
    row = (state.get('statuses') or {}).get(name)
    cached = ((receipts._persistent_status(mem, partial=True) or {}).get('statuses') or {}).get(name)
    for item in (row, cached, (mem.get('house_eggs') or {}).get(name)):
        if isinstance(item, dict):
            item.update(location='castle', location_observed=True)
            item.pop('camp_observed', None)
            if item is not row and isinstance(row, dict) and row.get('castle'):
                item['castle'] = row['castle']
    _clear_dirty_field(mem, state, name, 'location')


def _recall_was_dispatched(mem, name, *, since):
    """Whether this month's recall A was actually sent for ``name``.

    ``camp_recheck._defer`` pops a recall that lost the foreground before the
    destination A.  ``recall_verification`` only exists once the dispatch
    step observed the same-run input receipt, so a missing or unsent receipt
    means nothing was sent.  ``since`` rejects a verification left over from
    an earlier month's recall of the same general.
    """
    verification = _flow(mem).get('recall_verification') or {}
    if (not isinstance(verification, dict)
            or verification.get('input_sent') is not True
            or verification.get('general') != name):
        return False
    requested = verification.get('requested_tick')
    return type(requested) is int and requested >= since


def _retry_location(mem, state, screen, reason):
    """Revisit the same general before discarding a location without proof."""
    general = (state.get('job') or {}).get('name')
    count = int(state.get('locate_retries') or 0)
    _log(mem, 'post_month_castle_location_unverified', general=general,
         resulting_event=reason,
         observed_metric={'attempt': count + 1, 'screen': screen.kind,
                          'text': (screen.text or '')[:120]},
         reason='SELECTの後に城名が確認できなかったため同じ将軍を再確認する')
    if count < LOCATE_RETRIES:
        state['locate_retries'] = count + 1
        _stage(state, 'locate_reset')
    else:
        _task_complete(mem, state, result=reason)
    return [pad('b')] if screen.kind in {
        'castle_menu', 'castle_info', 'main_menu', 'general_list', 'text'} else []


def reenter_after_reanchor(mem, resume):
    """Reopen this month's workflow from the recovered map, without blind A.

    SELECT reanchor always lands on アルマムーン, not the general whose status
    or castle was being inspected.  Preserve verified statuses, tasks and the
    pending job, but discard only the menu/cursor phase whose screen vanished.
    """
    state = _flow(mem).get('post_month_status')
    if (not isinstance(state, dict)
            or state.get('scope') != resume.get('scope')
            or state.get('scope') != [mem.get('chapter'), mem.get('month')]
            or state.get('identity') != receipts.run_identity(mem.get('_run_identity'))):
        return False
    if resume.get('owner_reentered'):
        return True
    previous = state.get('stage')
    if previous in {'roster', 'status', 'roster_next'}:
        # The prior roster highlight disappeared when SELECT moved the camera.
        # A fresh top-to-bottom membership proof is required; cached clean
        # individual statuses remain and dirty entries are reread.
        state['names'] = []
        state['list_moves'] = 0
        state['top_confirmed'] = False
        for key in ('highlight', 'selected', 'marker_reads', 'markers', 'top_seeks',
                    'end_stall', 'end_stall_selected', 'skipped', 'walked'):
            state.pop(key, None)
        _stage(state, 'open_menu')
        state['phase_reads'] = 2  # next map observation opens X immediately
    elif previous in {'task_menu', 'task_select', 'task_jump',
                      'locate_open', 'locate_info', 'locate_reset'}:
        # A task SELECT originally jumped to its general, but the recovery
        # SELECT moved to home.  Re-select the *named* general before A.
        _stage(state, 'task_menu' if state.get('job') else 'process', seeks=0)
        if state['stage'] == PostMonthStage.TASK_MENU:
            state['phase_reads'] = 2
    elif previous in {PostMonthStage.MANIFEST, PostMonthStage.MANIFEST_LIST, PostMonthStage.MANIFEST_CLOSE}:
        state.pop('manifest_scan', None)
        state.pop('job', None)
        _stage(state, PostMonthStage.MANIFEST_CLOSE if state.get('manifest_done') else PostMonthStage.MANIFEST)
        state['phase_reads'] = 2
    elif previous == PostMonthStage.OPEN_MENU:
        state['phase_reads'] = 2
    elif previous not in {PostMonthStage.AWAIT_MAP, PostMonthStage.PROCESS, PostMonthStage.BLOCKED, PostMonthStage.WAIT_REPAIR, PostMonthStage.WAIT_RECALL}:
        return False
    resume['owner_reentered'] = True
    _log(mem, 'post_month_reanchor_reenter',
         observed_metric={'from': previous, 'to': state.get('stage'),
                          'cached': len(state.get('statuses') or {}),
                          'pending': len(state.get('tasks') or [])},
         reason='カーソル復旧後、月次処理を元の段階から安全に開き直す')
    return True


# A battle can replace the general list/status panel with a map while this
# monthly owner still expects that now-closed panel. Re-enter the same owner
# rather than letting an exhausted [] handler or the sortie planner take over.
_BATTLE_SCAN_STAGES = frozenset({PostMonthStage.ROSTER, PostMonthStage.STATUS, PostMonthStage.ROSTER_NEXT})

# 簿記 (死亡確認・現況読み) のための scan 系 stage。boss 出撃の飢餓時に打ち切って
# よいのはこれらだけで、TASK_/LOCATE_/WAIT_REPAIR/WAIT_RECALL/TO_CAMP/PROCESS は
# 実行中の保守処理なので対象外 (完了まで従来どおり所有する)。
SCAN_BOOKKEEPING_STAGES = frozenset({
    PostMonthStage.MANIFEST, PostMonthStage.MANIFEST_LIST, PostMonthStage.MANIFEST_CLOSE,
    PostMonthStage.AWAIT_MAP,
    PostMonthStage.ROSTER, PostMonthStage.STATUS, PostMonthStage.ROSTER_NEXT,
})
_BATTLE_TASK_STAGES = frozenset({
    PostMonthStage.TASK_MENU, PostMonthStage.TASK_SELECT, PostMonthStage.TASK_JUMP,
    PostMonthStage.LOCATE_OPEN, PostMonthStage.LOCATE_INFO, PostMonthStage.LOCATE_RESET,
})


def resume_after_battle(mem, battle):
    """Resume an interrupted monthly status operation on the next field map.

    Keep previously observed statuses and queued recovery tasks. A roster
    traversal must start at its verified top again: a partial list after
    combat cannot prove that an absent general died. A SELECT-based task must
    reopen the named general's menu, not act on the combat camera position.
    """
    state = _flow(mem).get('post_month_status')
    if not isinstance(state, dict) or (
            state.get('scope') != [mem.get('chapter'), mem.get('month')]):
        return
    stage = state.get('stage')
    # docich#7448: ボスフェーズの連戦下で、この resume が戦闘ごとに scan を
    # 検証済み先頭へやり直しさせると、scan は永久に完了せず出撃も進まない
    # (ch8 ノブナーガ 6-9/6-10 で月内 order_start 0)。出撃が飢餓上限を超えた
    # 月では scan の再開自体を行わず state を手放す。保守タスクの resume
    # (TASK_/LOCATE_ 系) は対象外で、従来どおり中断箇所から再開する。
    if stage in SCAN_BOOKKEEPING_STAGES:
        from ..strategy.orders import boss_only_phase, order_dispatch_starved_peek
        if boss_only_phase(mem) and order_dispatch_starved_peek(mem):
            _log(mem, 'post_month_boss_scan_resume_dropped',
                 general=battle.get('ally') if isinstance(battle, dict) else None,
                 observed_metric={'stage': stage},
                 reason='ボスフェーズで出撃指示が飢餓しているため、戦闘で中断した簿記確認を再開せず'
                        'フィールドを出撃計画へ明け渡す')
            _flow(mem).pop('post_month_status', None)
            return
    actor = battle.get('ally') if isinstance(battle, dict) else None
    statuses = state.get('statuses') or {}
    if actor in statuses:
        # battle_end also dirties the persistent roster, but an already armed
        # monthly scan has its own snapshot of the dirty list.
        dirty = set(state.get('dirty') or ())
        dirty.add(actor)
        state['dirty'] = sorted(dirty)
    if stage in {PostMonthStage.MANIFEST, PostMonthStage.MANIFEST_LIST, PostMonthStage.MANIFEST_CLOSE}:
        state.pop('manifest_scan', None)
        state.pop('job', None)
        state['steps'] = 0
        _stage(state, PostMonthStage.MANIFEST_CLOSE if state.get('manifest_done') else PostMonthStage.MANIFEST)
        resumed = state['stage']
    elif stage in _BATTLE_SCAN_STAGES or (stage == PostMonthStage.BLOCKED and not state.get('job')):
        state['names'] = []
        state['complete'] = False
        for key in ('top_confirmed', 'top_seeks', 'list_moves', 'highlight',
                    'marker_reads', 'selected', 'markers', 'stray_backouts',
                    'end_stall', 'end_stall_selected', 'skipped', 'walked',
                    'failure'):
            state.pop(key, None)
        state['steps'] = 0
        _stage(state, 'await_map')
        resumed = 'await_map'
    elif stage in _BATTLE_TASK_STAGES or (stage == PostMonthStage.BLOCKED and state.get('job')):
        # Keep the exact job and remaining queue. The battle invalidated the
        # old SELECT position, so opening the list again is mandatory.
        state['steps'] = 0
        state.pop('failure', None)
        _stage(state, 'task_menu', seeks=0)
        state['phase_reads'] = 2  # first map frame opens X immediately
        resumed = 'task_menu'
    elif stage == PostMonthStage.OPEN_MENU:
        # First map frame after the battle may open X without three idle reads.
        state['phase_reads'] = 2
        resumed = 'open_menu'
    else:
        # await_map/process/wait_repair/wait_recall own their existing
        # continuations; never steal a live repair/recall transaction.
        resumed = stage
    _log(mem, 'post_month_battle_resume',
         general=actor,
         observed_metric={'previous_stage': stage, 'resume_stage': resumed},
         reason='戦闘で中断した月次ステータス処理を優先し、出撃計画ではなく元の確認手順へ戻る')


def state_is_current(mem, state):
    """True when ``state`` was armed for this chapter/month and this run.

    ``step`` drops any other state as stale or foreign.  The orchestrator's
    status-panel guard calls this same predicate: a state that step would drop
    must never suppress the orphan close on the general status page.
    """
    return (isinstance(state, dict)
            and state.get('scope') == [mem.get('chapter'), mem.get('month')]
            and state.get('identity') == receipts.run_identity(mem.get('_run_identity')))


def _sortie_movement_in_flight(mem):
    """True while the yielded field map is actively moving a sortie order.

    docich#6034: the FLOW attempt keys (``sortie_attempt`` / ``launch_probe``
    / ``deploy_holds``) only appear once the sortie flow has committed past
    the walk, so a yield that handed the map to a cursor walk toward the
    castle looked idle after three observations and the scan took the map
    back mid-route (g1373-b4c4126f ch8 21-12..24-5: ``order_launched`` stayed
    0 for 12.5h). An active plan step plus live movement evidence -- a
    castle/Y jump, an expected menu, a running nav search, or a fresh map
    nav step -- is still an in-flight launch. A stale cursor means the yield
    produces nothing, and the idle cap reclaims the map as before.
    """
    if _plan_region(mem).get('active') is None:
        return False
    if mem.get('castle_jump') or mem.get('y_jump') or mem.get('expect_menu'):
        return True
    if mem.get('nav_search') or mem.get('nav_search_leg'):
        return True
    last = mem.get('nav_last') or {}
    return (last.get('kind') == 'map'
            and type(mem.get('tick')) is int and type(last.get('tick')) is int
            and 0 <= mem['tick'] - last['tick'] <= 30)


def step(screen, mem, frame, *, boss_dispatch=False):
    """Return actions/[] while owned; None when unrelated foreground wins."""
    state = _flow(mem).get('post_month_status')
    if not isinstance(state, dict):
        return None
    if not state_is_current(mem, state):
        _flow(mem).pop('post_month_status', None)
        return None
    if screen.kind == 'yes_no':
        # docich#7661: no stage of this flow ever produces a yes/no prompt of
        # its own — the owned kinds are roster/status panels, castle menus,
        # sortie confirmations and the repair/recall transactions. A yes/no
        # here is a foreign monthly event (the Sugiyama concert invite sat
        # 101 zero-input observations in wait_repair: the stage machine only
        # answers its own kinds and silently held the prompt). Release it so
        # the dispatch reaches yes_no_step, the owner of those decisions;
        # the stage state survives and resumes once the event is dismissed.
        key = (screen.text or '')[-40:]
        if state.get('yes_no_ceded') != key:
            state['yes_no_ceded'] = key
            _log(mem, 'post_month_yes_no_ceded', screen=screen.kind,
                 observed_metric={'stage': state.get('stage')},
                 reason='月次確認の取引に無関係な選択イベントが前面に出たため、回答は yes_no の担当へ委ねる')
        return None
    state.pop('yes_no_ceded', None)
    # An already-armed scan (from before the boss waves appeared) must not
    # keep the field for minutes: a boss wave with a measured cell outranks
    # the remaining roster reads. #4779 stops the next arm; this ends the
    # current one after a bounded number of observations.
    from .boss_pursuit import wave_active
    if (mem.get('chapter') == 9 and wave_active(mem)
            and isinstance(mem.get('boss_cell'), dict)
            and int(state.get('steps') or 0) >= BOSS_WAVE_SCAN_STEPS):
        _log(mem, 'post_month_boss_scan_abandoned',
             observed_metric={'steps': state.get('steps'), 'stage': state.get('stage'),
                              'waves': len(mem.get('boss_wave_generals') or {})},
             reason='ボス波が飛んでいるため月次確認を打ち切り、フィールドをボス追撃へ明け渡す')
        _flow(mem).pop('post_month_status', None)
        return None
    # docich#7448: boss_only_phase で出撃指示が飢餓上限を超えた月では、簿記
    # スキャンが防御戦の合間の map を使い続けて出撃フローが next_order の評価に
    # すら到達しない (ch8 ノブナーガ 6-9/6-10: 2ヶ月連続 order_start 0)。ch9 の
    # ボス波打ち切りと同じく月次簿記よりボス出撃を優先するが、対象は scan 系
    # stage のみとし、実行中の保守処理 (repair/recall/locate/task) は従来どおり
    # 完了させる。OPEN_MENU は menu 操作中のため除外し、ROSTER 等へ進んだ時点で
    # 次の観測が打ち切る。放棄された scan は月をまたがない限り再アームされない。
    if (boss_dispatch and state.get('stage') in SCAN_BOOKKEEPING_STAGES):
        from ..strategy.orders import boss_only_phase
        if boss_only_phase(mem):
            _log(mem, 'post_month_boss_scan_abandoned',
                 observed_metric={'steps': state.get('steps'), 'stage': state.get('stage'),
                                  'starved': True},
                 reason='ボスフェーズで出撃指示が飢餓しているため月次の簿記確認を打ち切り、'
                        'フィールドを出撃計画へ明け渡す')
            _flow(mem).pop('post_month_status', None)
            return None
    # docich#4658: a sortie's castle jump owns the field and its menus. The
    # monthly scan used to reopen and close the same main menu while the jump
    # was mid-navigation: 106 of 106 jumps failed with 'menu_not_open' and no
    # order ever launched. Stand down for the whole transaction; the scan's
    # own reanchor carries return_to.owner == 'post_month_status' and keeps
    # running.
    jump = mem.get('castle_jump')
    if (isinstance(jump, dict)
            and (jump.get('return_to') or {}).get('owner') != 'post_month_status'):
        return None
    # docich#4658: once the scan has opened the main menu it must finish
    # walking it. month_sub (the monthly shop/refill transaction) is
    # usually active then and answers the same frames with its own keys,
    # which closed the menu after one observation and kept open_menu
    # from ever reaching roster. The menu-navigation stages keep the
    # frame even while month_sub/battle flags are set; real battle
    # screens below still win.
    menu_nav = (state.get('stage') in (PostMonthStage.OPEN_MENU, PostMonthStage.TASK_MENU)
                and screen.kind == 'main_menu')
    if (not menu_nav and (mem.get('battle') or _flow(mem).get('month_sub'))
            or screen.kind in BATTLE_FOREGROUND_KINDS
            or screen.kind == 'month_menu'):
        return None
    empty_process_release = (state.get('stage') == PostMonthStage.PROCESS
                             and not state.get('tasks'))
    if boss_dispatch and screen.kind == 'map' and not empty_process_release:
        # Only a free field map can be handed to the starved dispatch. On the
        # scan's own X menu/status close path, yielding cannot start a sortie;
        # it strands the foreground with no owner input (docich#6749).
        if not state.get('boss_dispatch_floor_logged'):
            state['boss_dispatch_floor_logged'] = True
            _log(mem, 'post_month_boss_dispatch_floor',
                 observed_metric={'stage': state.get('stage'), 'month': mem.get('month')},
                 reason='ボスフェーズの出撃指示が月次確認の後ろで枯渇しているため、マップを出撃計画へ明け渡す')
        return None
    if state.get('stage') == PostMonthStage.BLOCKED:
        # A failed verification must not hold the field forever. The old
        # state answered [] until a battle or a reanchor happened, so a scan
        # that gave up (observation_budget / status_unreadable / roster end)
        # left the map idle with no input for the rest of the month. Nothing
        # unverified was written to general_statuses, so releasing the screen
        # is safe: record the failure and return control to the field.
        _finish(mem, state)
        if screen.kind in STRAY_MENU_KINDS and not house.roster(screen):
            # Close the leftover menu once before the ordinary handlers run;
            # a map/text frame is released immediately instead.
            return [pad('b')]
        return None
    close_probe = (state.get('stage') == PostMonthStage.ROSTER_NEXT
                   and state.get('close_probe_pending') is True)
    # A scripted dialogue/event is not this owner's screen. The menu stages
    # below would answer [] and starve the ordinary A handler: g1133 stalled on
    # the new-partner ceremony at 2026-11-06 02:56 right after the status scan,
    # with every later observation still reading 'task_menu'. Only 'status'
    # reads a text panel (the individual general status) and the wait_* stages
    # hand the frame to recall/house; everything else releases it.
    if (screen.kind == 'text'
            and state['stage'] not in {PostMonthStage.STATUS, PostMonthStage.WAIT_REPAIR, PostMonthStage.WAIT_RECALL}
            and house.roster(screen) is None and not close_probe):
        return None
    # The sortie target picker belongs to the sortie that opened it: no stage
    # here reads it, and every stage answered [] on it. g1163 2026-11-11
    # 08:50:57: a battle ended while シャルドネ's target picker was open, the
    # resumed PostMonthStage.MANIFEST stage held map_target with no input, and the month
    # rolled over before the target was ever decided — four times in twenty
    # minutes. Only the wait_* stages hand the frame to a repair/recall that
    # may own the picker.
    if (screen.kind == 'map_target'
            and state['stage'] not in {PostMonthStage.WAIT_REPAIR, PostMonthStage.WAIT_RECALL}):
        return None
    # docich#4642: the scan's stray-menu backout cancelled sortie menus and
    # its map ownership starved the sortie plan for whole months. While the
    # month still lacks a confirmed launch toward an enemy castle and a
    # charted order can start, release the field map (and never cancel the
    # sortie flow's own menus) so map_step/deploy_step drive that order.
    # docich#4888: the deferral only covered the menu-walk stages, so a month
    # spent in the per-general task loop never yielded. 'process', PostMonthStage.MANIFEST
    # and 'locate_reset' only open the menu or pop the next task on the map --
    # pausing there strands nothing, so they defer while the task queue still
    # holds work. An empty queue means the stage is itself the month's last
    # bounded action (the manifest's X-open, the scan's finish): deferring it
    # would only stall the release, and PostMonthStage.MANIFEST must keep opening X on the
    # field map. Stages already inside a bounded sub-transaction (task_jump,
    # locate_*, wait_repair, wait_recall) keep the field; deferring there
    # would abandon a SELECT or a recall mid-flight.
    if (state['stage'] in {PostMonthStage.AWAIT_MAP, PostMonthStage.OPEN_MENU, PostMonthStage.TASK_MENU}
            or (state['stage'] in {PostMonthStage.PROCESS, PostMonthStage.MANIFEST, PostMonthStage.LOCATE_RESET}
                and state.get('tasks'))):
        if (screen.kind in STRAY_MENU_KINDS | {'card_select', 'sortie_confirm'}
                and _plan_region(mem).get('active') is not None):
            return None
        if screen.kind == 'map':
            from . import map as map_flow
            from ..strategy import orders as _orders
            if boss_dispatch:
                if not state.get('boss_dispatch_floor_logged'):
                    state['boss_dispatch_floor_logged'] = True
                    _log(mem, 'post_month_boss_dispatch_floor',
                         observed_metric={'stage': state['stage'], 'month': mem.get('month')},
                         reason='ボスフェーズの出撃指示が月次確認の後ろで枯渇しているため、マップを出撃計画へ明け渡す')
                return None
            # The moving boss's waves outrank the monthly roster scan: while
            # they are in flight and the cell is measured, yield the map so
            # boss_pursuit/map_step can re-aim them (live g1288 2026-11-20:
            # five waves camped while the scan held the field for minutes).
            # Bounded by the same cap; the scan resumes when they settle.
            if (mem.get('chapter') == 9 and wave_active(mem)
                    and isinstance(mem.get('boss_cell'), dict)
                    and int(state.get('boss_floor_yields') or 0) < SORTIE_FLOOR_YIELDS):
                state['boss_floor_yields'] = int(state.get('boss_floor_yields') or 0) + 1
                if state['boss_floor_yields'] == 1:
                    _log(mem, 'post_month_boss_floor',
                         observed_metric={'stage': state['stage'], 'month': mem.get('month'),
                                          'waves': len(mem.get('boss_wave_generals') or {})},
                         reason='ボス波が飛んでいる間は月次確認を延期し、マップをボス追撃へ明け渡す')
                return None
            if ((not state.get('scan_after_tasks') or _boss_staged(mem))
                    and _sortie_turn_open(mem, state)
                    and int(state.get('floor_yields') or 0) < SORTIE_FLOOR_YIELDS
                    and _orders.next_order(mem) is not None):
                # docich#5000: count only the yields that give the planner a
                # real attempt. No attempt in flight means the order cannot
                # start from the current garrison; handing the map back again
                # cannot fix that, while the roster walk (recall/repair/
                # recruit tasks) can.
                in_flight = bool(_flow(mem).get('sortie_attempt')
                                 or _flow(mem).get('launch_probe')
                                 or _flow(mem).get('deploy_holds')
                                 or _sortie_movement_in_flight(mem))
                idle = 0 if in_flight else int(state.get('floor_idle_yields') or 0)
                if idle >= SORTIE_FLOOR_IDLE_YIELDS:
                    if not state.get('floor_idle_logged'):
                        state['floor_idle_logged'] = True
                        _log(mem, 'post_month_sortie_floor_reclaimed',
                             observed_metric={'stage': state['stage'], 'month': mem.get('month'),
                                              'idle_yields': idle,
                                              'launches': int(map_flow._month_sorties(mem).get('launches') or 0)},
                             reason='出撃の試行が無いまま延期だけが続くため、マップを月次確認へ戻して帰還・修理のタスクで出撃元を作る')
                else:
                    state['floor_idle_yields'] = idle + 1
                    state['floor_yields'] = int(state.get('floor_yields') or 0) + 1
                    if state['floor_yields'] == 1:
                        _log(mem, 'post_month_sortie_floor',
                             observed_metric={'stage': state['stage'], 'month': mem.get('month')},
                             reason='当月に成立した出撃がまだ無く開始可能な指示があるため、月次確認を延期してマップを出撃計画へ明け渡す')
                    if type(state.get('sortie_turn_launches')) is int:
                        state['sortie_turn_yields'] = int(state.get('sortie_turn_yields') or 0) + 1
                        if state['sortie_turn_yields'] == 1:
                            _log(mem, 'post_month_sortie_turn',
                                 observed_metric={'stage': state['stage'], 'month': mem.get('month'),
                                                  'launches': state['sortie_turn_launches'],
                                                  'floor_yields': state['floor_yields'],
                                                  'tasks': len(state.get('tasks') or ())},
                                 reason='将軍別の処理を1件終えたため、次の処理の前に出撃1件へマップを譲る')
                    _orders.arm_sortie_floor_dispatch(mem)
                    return None
    # The monthly workflow owns this map.  A lost cursor is a temporary
    # navigation interrupt, not a reason to let the sortie planner take over.
    if (screen.kind == 'map' and screen.cursor and not screen.marker
            and mem.get('nav_search')
            and state.get('stage') not in {PostMonthStage.BLOCKED, PostMonthStage.WAIT_REPAIR, PostMonthStage.WAIT_RECALL}
            and not close_probe):
        from . import map as map_flow
        recovery = map_flow._start_reanchor_jump(mem, owner='post_month_status')
        if recovery is not None:
            return recovery
    if state['stage'] in {PostMonthStage.AWAIT_MAP, PostMonthStage.OPEN_MENU, PostMonthStage.TASK_MENU}:
        if screen.kind in STRAY_MENU_KINDS and not house.roster(screen):
            if _plan_region(mem).get('active'):
                # docich#6386: an order_start may still be inside the castle/list
                # before ``sortie_attempt`` is armed on the target picker. Those
                # menus belong to deploy_step; backing out here cancels the sortie.
                return None
            backouts = state.get('stray_backouts')
            backouts = backouts if type(backouts) is int and backouts >= 0 else 0
            if backouts < STRAY_MENU_BACKOUTS:
                state['stray_backouts'] = backouts + 1
                if backouts == 0:
                    _log(mem, 'post_month_stray_menu_backout', screen=screen.kind,
                         observed_metric={'stage': state['stage']},
                         reason='月越し後の確認が待つX・マップ画面ではなく城メニュー等が残っているため、Bで戻る')
                return [pad('b')]
        else:
            state.pop('stray_backouts', None)
    state['steps'] += 1
    stage = state['stage']
    if state['steps'] > MAX_STEPS and stage not in {PostMonthStage.WAIT_REPAIR, PostMonthStage.WAIT_RECALL}:
        state['failure'] = 'observation_budget'
        _log(mem, 'post_month_status_unverified',
             observed_metric={'stage': stage, 'names': list(state['statuses'])},
             reason='確認上限に達したため未確認情報を城の所在地として扱わない')
        _stage(state, 'blocked')
        return []
    state['phase_reads'] += 1
    if close_probe:
        state.pop('close_probe_pending', None)
        proof = state.pop('status_return', None)
        matched = status_return.matches(screen, frame, proof)
        tick = mem.get('tick')
        _log(mem, 'post_month_status_close_probe', general=state.get('selected'),
             observed_metric={'map_matched': matched, 'screen_kind': screen.kind,
                              'observation_tick': tick if type(tick) is int and tick >= 0 else 0},
             reason=('本人行と開く前の左地図が一致したため一覧への復帰を観測'
                     if matched else
                     '早い観測では一覧への復帰を確認できず入力せず通常周期へ戻る'))
        if not matched:
            # Exactly one early look: do not act on the surviving background
            # list or resend B. The next observation uses normal cadence and
            # the existing owner. Battles above retain immediate priority.
            return []
    if stage in {PostMonthStage.MANIFEST, PostMonthStage.MANIFEST_LIST, PostMonthStage.MANIFEST_CLOSE}:
        return _manifest_step(screen, mem, state)
    if stage == PostMonthStage.AWAIT_MAP:
        if screen.kind == 'map':
            _stage(state, 'open_menu')
            return [pad('x')]
        if screen.kind == 'main_menu' or house.roster(screen):
            # A battle can leave the global X/roster overlay open while the
            # monthly scan is being restarted. Close it as this owner's
            # recovery, rather than allowing deploy_step to claim the list.
            return [pad('b')]
        return None
    # These hops only relabel an already visible roster. Continue on the
    # same observation, with one budget increment and at most one pad. The
    # stable-highlight/marker gate in 'roster' still needs distinct frames.
    if stage == PostMonthStage.OPEN_MENU and house.roster(screen):
        _merge_persistent_dirty(mem, state)
        _stage(state, 'roster')
        stage = PostMonthStage.ROSTER
    if stage == PostMonthStage.TASK_MENU and house.roster(screen):
        _stage(state, 'task_select', seeks=0)
        stage = PostMonthStage.TASK_SELECT
    if stage == PostMonthStage.OPEN_MENU:
        if screen.kind == 'main_menu':
            # docich#4658/#4683: reach しょうぐん deterministically even when
            # the hand or row label blinks; the helper owns the bounded walk.
            return _main_menu_to_roster_step(screen, state)
        if screen.kind == 'map':
            if _open_retry_due(state, screen.kind):
                if int(state.get('phase_reads') or 0) > 6:
                    _log(mem, 'post_month_open_retry', screen=screen.kind,
                         observed_metric={'phase_reads': state['phase_reads'],
                                          'open_tries': state.get('open_tries')},
                         reason='月次確認のメニューを開くXが所定の読み取り位置を過ぎても済んでいないため、再試行する')
                return [pad('x')]
            # docich#4658: once every attempt is spent and the menu still has
            # not opened, the scan held the field for the rest of the month
            # (live: phase_reads 102 with no input, 10-12 s map holds). Release
            # the field to the sortie plan instead of waiting out MAX_STEPS.
            # docich#4680: every live month so far gave up here, so the scan
            # now releases the field at 12 reads instead of 30 (about two
            # seconds of map ownership saved per month); the X retries
            # still get their budget inside that window.
            tries = state.get('open_tries')
            tries = tries if type(tries) is int and tries >= 0 else 0
            if (tries >= OPEN_MENU_TRIES
                    and int(state.get('phase_reads') or 0) > OPEN_MENU_GIVEUP_READS):
                state['failure'] = 'menu_never_opened'
                fails = int(mem.get('post_month_open_failures') or 0) + 1
                if fails >= POST_MONTH_FAILURE_SKIP_AFTER:
                    mem['post_month_open_failures'] = 0
                    mem['post_month_skip_arms'] = POST_MONTH_SKIP_ARMS
                else:
                    mem['post_month_open_failures'] = fails
                _log(mem, 'post_month_open_giveup', screen=screen.kind,
                     observed_metric={'phase_reads': state.get('phase_reads'),
                                      'open_tries': tries},
                     reason='メニューが一度も開かないまま再試行を使い切ったため、当月のロスター確認を中止して出撃計画へ返す')
                _finish(mem, state)
                return None
        return []
    if stage == PostMonthStage.ROSTER:
        if screen.kind == 'main_menu':
            if int(state.get('phase_reads') or 0) <= ROSTER_OPEN_GRACE:
                return []
            return _reopen_overclosed_roster(mem, state, screen)
        if screen.kind == 'map':
            return _reopen_overclosed_roster(mem, state, screen)
        names = house.roster(screen)
        if not names or screen.selected not in names:
            return []
        # A SELECT or a previous roster visit can leave the list scrolled to
        # the middle. Only a walk beginning at the hero/top can prove a
        # defeated general absent; a partial tail must never evict residents.
        if not state.get('top_confirmed'):
            if names[0] == 'どうし' and screen.selected == 'どうし':
                state['top_confirmed'] = True
            else:
                state['top_seeks'] = state.get('top_seeks', 0) + 1
                if state['top_seeks'] > MAX_SCAN:
                    state['failure'] = 'roster_top_unconfirmed'
                    _stage(state, 'blocked')
                    return [pad('b')]
                return [pad('up')]
        selected = screen.selected
        skipped = _skipped_names(state)
        walked = [name for name in (state.get('walked') or ())
                  if isinstance(name, str) and name]
        if selected in state['names'] or selected in skipped:
            # A skipped first general is absent from names, so the wrap proof
            # uses the walk order then.  Without a skip the legacy proofs apply
            # unchanged (names[0], the screen's own last row, len(names)).
            first = (walked[0] if skipped and walked
                     else state['names'][0] if state['names'] else None)
            read_count = len(state['names']) + len(skipped)
            at_end = (house._roster_scroll_end(screen, frame)
                      or (len(names) < receipts.VISIBLE_NAME_ROWS
                          and selected == names[-1]))
            wrapped = selected == first and state.get('list_moves', 0) > 0
            if (at_end or wrapped) and _complete_scan(mem, state):
                state.pop('end_stall', None)
                state.pop('end_stall_selected', None)
                return [pad('b')]
            if (read_count >= receipts.VISIBLE_NAME_ROWS
                    and selected == names[-1]):
                # Full-page non-wrapping list (live 299x224): down on the last
                # row never moves and never shows scroll-end pixels. Count the
                # stall and let a passing membership proof finish the walk.
                if state.get('end_stall_selected') == selected:
                    stall = int(state.get('end_stall') or 0) + 1
                else:
                    stall = 1
                    state['end_stall_selected'] = selected
                state['end_stall'] = stall
                if stall >= END_STALL_READS and _complete_scan(mem, state):
                    state.pop('end_stall', None)
                    state.pop('end_stall_selected', None)
                    return [pad('b')]
            else:
                state.pop('end_stall', None)
                state.pop('end_stall_selected', None)
            if state['phase_reads'] > STATUS_RETRIES:
                if _roster_end_assumable(mem, state):
                    # The whole roster is enumerated; only the end proof is
                    # missing. Continue into the per-general tasks (no eviction)
                    # instead of failing the month and repeating it next month.
                    state['roster_end_assumed'] = True
                    state.pop('end_stall', None)
                    state.pop('end_stall_selected', None)
                    _log(mem, 'post_month_roster_end_assumed',
                         observed_metric={'names': len(state['names']),
                                          'dirty': list(state.get('dirty') or ()),
                                          'selected': selected},
                         reason='名簿上限まで列挙できたため末尾の未確認は置き、将軍別の確認へ進む')
                    _stage(state, 'process')
                    return [pad('b')]
                state['failure'] = 'roster_end_unconfirmed'
                _log(mem, 'post_month_status_unverified',
                     observed_metric={'names': len(state['names']),
                                      'selected': selected,
                                      'top_confirmed': bool(state.get('top_confirmed')),
                                      'dirty': list(state.get('dirty') or ()),
                                      'phase_reads': state['phase_reads'],
                                      'end_stall': int(state.get('end_stall') or 0),
                                      'blocked': _complete_scan_blocked(state)},
                     reason='将軍一覧の末尾が確認できず、通常の出撃計画を保留')
                _stage(state, 'blocked')
                return [pad('b')]
            state['list_moves'] = state.get('list_moves', 0) + 1
            return [pad('down')]
        if selected in state['statuses'] and selected not in state.get('dirty', ()):
            # The roster page establishes current membership, but does not
            # require pressing A on a cached, unchanged general.
            _note_roster_walked(state, selected)
            state.pop('end_stall', None)
            state.pop('end_stall_selected', None)
            return _advance_after_roster_skip(mem, state, screen, names)
        # Wait for a stable highlight so that the triangle belongs to this
        # general, not to the preceding row's last rendered frame.
        if state.get('highlight') != selected:
            state['highlight'] = selected
            state['marker_reads'] = 0
            return []
        # The manifest already proved this resident's castle. If HP/egg are
        # still dirty, open the status once for those fields without another
        # triangle read or SELECT locate.
        if selected in state.get('manifest_satisfied', ()):
            state.setdefault('markers', {})[selected] = {
                'castle_candidate': (state.get('manifest') or {}).get('castle'),
                'source': 'hero_castle_manifest'}
            return _open_status(screen, state, frame)
        residents = _initial_home_residents(state)
        if residents is not None and selected not in residents:
            marker = _marker(mem, frame, general=selected)
            candidate = marker.get('castle_candidate') if isinstance(marker, dict) else None
            if candidate:
                state.setdefault('markers', {})[selected] = marker
                _log(mem, 'post_month_roster_marker_mapped', general=selected, castle=candidate,
                     observed_metric={'reads': 1, 'source': marker.get('source'),
                                      'marker_reason': marker.get('marker_reason')},
                     reason='章初め名簿外でも選択三角マークの城候補を実測したため個別確認へ進む')
                return _open_status(screen, state, frame)
            _record_initial_carry(mem, state, selected)
            state.pop('end_stall', None)
            state.pop('end_stall_selected', None)
            return _advance_after_roster_skip(mem, state, screen, names)
        # The white selection triangle can be absent in one rendered frame.
        # The old path sampled it once then unconditionally entered the status
        # panel, so every failed sample became an expensive SELECT visit.
        marker = _marker(mem, frame, general=selected)
        reads = int(state.get('marker_reads') or 0) + 1
        state['marker_reads'] = reads
        candidate = marker.get('castle_candidate') if isinstance(marker, dict) else None
        static = _static_marker(state, marker)
        marker_reason = marker.get('marker_reason') if isinstance(marker, dict) else None
        retry_limit = MARKER_RETRIES
        if marker_reason == 'no_selection_marker':
            retry_limit = 1 if state.get('carry_seen') else NO_MARKER_RETRIES
        if frame is not None and not candidate and reads < retry_limit and not static:
            return []  # stay on the same highlighted general for another frame
        state.setdefault('markers', {})[selected] = marker
        if not candidate:
            _log(mem, 'post_month_roster_marker_unverified', general=selected,
                 observed_metric={'reads': reads, 'marker_seen': isinstance(marker, dict),
                                  'source': marker.get('source') if isinstance(marker, dict) else None,
                                  'marker_reason': (marker.get('marker_reason')
                                                    if isinstance(marker, dict) else None),
                                  'icons_seen': (marker.get('icons_seen')
                                                 if isinstance(marker, dict) else None),
                                  'marker_box': (marker.get('box')
                                                 if isinstance(marker, dict) else None),
                                  'marker_field': (marker.get('marker_field')
                                                   if isinstance(marker, dict) else None),
                                  'marker_distance': (marker.get('marker_distance')
                                                      if isinstance(marker, dict) else None),
                                  'marker_nearest': (marker.get('marker_nearest')
                                                    if isinstance(marker, dict) else None),
                                  'marker_hint': (marker.get('marker_hint')
                                                  if isinstance(marker, dict) else None),
                                  'marker_hint_distance': (marker.get('marker_hint_distance')
                                                           if isinstance(marker, dict) else None)},
                 reason='一覧の三角マークから城を確定できず個別状態確認後にSELECTへ委ねる')
        else:
            _log(mem, 'post_month_roster_marker_mapped', general=selected, castle=candidate,
                 observed_metric={'reads': reads, 'source': marker.get('source'),
                                  'marker_reason': marker.get('marker_reason')},
                 reason='一覧の選択三角マークから在城候補を観測した')
        return _open_status(screen, state, frame)
    if stage == PostMonthStage.STATUS:
        target = state.get('selected')
        if (house.roster(screen)
                and int(state.get('phase_reads') or 0) >= STATUS_OPEN_GRACE):
            # The status page never appeared for this A.  The orphan guard may
            # also have closed a readable foreign page before this flow ran
            # (its owner snapshot is false for a different name), leaving the
            # roster on screen.  Retrying here used to end in
            # status_unreadable and fail the whole month; skip this general
            # and continue the walk instead.
            return _skip_status(mem, state, reason='status_panel_not_open',
                                close=False)
        # A readable different name proves this is not the selected general's
        # page.  Leave before _observe_status can write that person's egg or
        # location data into this scan's ledger (#5410), but skip only this
        # general: one foreign panel used to finish the whole monthly scan as
        # status_unreadable and discard the other generals' reads.
        visible_general = house.general_status_name(screen, expected=target)
        if (visible_general is not None and isinstance(target, str) and target
                and visible_general != target):
            return _skip_status(mem, state, reason='status_general_mismatch',
                                visible=visible_general)
        info = house._observe_status(screen, mem, expected=target)
        if not info or info.get('general') != target:
            if state['phase_reads'] >= STATUS_RETRIES:
                if (isinstance(target, str) and target
                        and _is_status_panel(screen)):
                    # Bounded by STATUS_RETRIES, same as the mismatch path:
                    # one unreadable panel must not fail the month.
                    return _skip_status(mem, state, reason='status_unreadable',
                                        visible=visible_general)
                state['failure'] = 'status_unreadable'
                _log(mem, 'post_month_status_unverified',
                     general=target,
                     reason='将軍個別の状態を読めないため通常の出撃計画を保留')
                _stage(state, 'blocked')
                return [pad('b')]
            return []
        name = info['general']
        loc = _location(screen)
        marker = (state.get('markers') or {}).get(name)
        row = {**info, 'location': loc, 'status_text': house.location_row(screen),
               'marker': marker, 'tick': int(mem.get('tick') or 0)}
        state['names'].append(name)
        state['statuses'][name] = row
        state.pop('end_stall', None)
        state.pop('end_stall_selected', None)
        if name in state.get('dirty', []):
            state['dirty'].remove(name)
        if loc == 'carry':
            carry_seen = state.setdefault('carry_seen', [])
            if name not in carry_seen:
                carry_seen.append(name)
        if loc in ('camp', 'march', 'carry'):
            _forget_field_residents(mem, name)
            _forget_pending(mem, name)
        elif loc == 'castle':
            # Existing named castle rosters are still valid when the observed
            # status says resident. Do not repeat a costly SELECT for them.
            old = [castle for castle, residents in (_world(mem).get('garrison') or {}).items()
                   if isinstance(residents, list) and name in residents]
            candidate = marker.get('castle_candidate') if isinstance(marker, dict) else None
            if candidate:
                if _assign(mem, name, candidate, evidence='roster_triangle'):
                    _forget_pending(mem, name)
                else:
                    # The triangle and the status agree on the castle; only the
                    # Y map still lists it as enemy. Keep the name, skip the
                    # repeated SELECT, and promote it when ownership lands.
                    _note_pending_castle(mem, name, candidate, evidence='roster_triangle')
            elif len(old) == 1:
                from ..os_layer.world import _owned
                if old[0] in _owned(mem):
                    row.update(castle=old[0], castle_evidence='previous_named_roster')
                    _forget_pending(mem, name)
        proof = state.get('status_return')
        if isinstance(proof, dict) and proof.get('general') == name:
            state['close_probe_pending'] = True
        else:
            state.pop('status_return', None)
        _stage(state, 'roster_next')
        return [pad('b')]
    if stage == PostMonthStage.ROSTER_NEXT:
        if screen.kind == 'main_menu':
            if int(state.get('phase_reads') or 0) <= ROSTER_OPEN_GRACE:
                return []
            return _reopen_overclosed_roster(mem, state, screen)
        if screen.kind == 'map':
            return _reopen_overclosed_roster(mem, state, screen)
        names = house.roster(screen)
        if screen.kind in {'castle_menu', 'castle_info'} and not names:
            return None
        if names:
            _stage(state, 'roster')
            state['list_moves'] = state.get('list_moves', 0) + 1
            return [pad('down')]
        return []
    if stage == PostMonthStage.PROCESS:
        if screen.kind != 'map':
            if screen.kind in {'main_menu', 'castle_menu', 'castle_info', 'general_list'} or house.roster(screen):
                if (_plan_region(mem).get('active') is not None
                        and screen.kind in {'castle_menu', 'general_list'}):
                    return None
                return [pad('b')]
            return None
        if not state['tasks']:
            if state.pop('scan_after_tasks', None):
                _merge_persistent_dirty(mem, state)
                _reset_for_scan(state)
                _stage(state, 'await_map')
                _log(mem, 'post_month_scan_resumed_after_recall',
                     observed_metric={'reopen': list(state.get('dirty') or ())},
                     reason='先行的な野営帰還・修理タスクを終えたため、最新の再確認対象を残りの月次確認へ引き継ぐ')
                return []
            _finish(mem, state)
            return []
        job = state['tasks'].pop(0)
        state['job'] = job
        if job['kind'] == 'repair' and not state['statuses'][job['name']].get('castle'):
            _task_complete(mem, state, result='location_unverified')
            return []
        _stage(state, 'task_menu', seeks=0, locate_retries=0)
        return [pad('x')]
    if stage == PostMonthStage.TASK_MENU:
        if screen.kind == 'main_menu' and screen.hand:
            direction = menu_move(screen, 'しょうぐん', exact=False)
            if direction == 'here':
                _stage(state, 'task_select', seeks=0)
                return [pad('a')]
            return move_actions(direction) if direction else []
        if screen.kind == 'map':
            if _open_retry_due(state, screen.kind):
                if int(state.get('phase_reads') or 0) > 6:
                    _log(mem, 'post_month_open_retry', screen=screen.kind,
                         observed_metric={'phase_reads': state['phase_reads'],
                                          'open_tries': state.get('open_tries')},
                         reason='月次確認のメニューを開くXが所定の読み取り位置を過ぎても済んでいないため、再試行する')
                return [pad('x')]
            tries = state.get('open_tries')
            tries = tries if type(tries) is int and tries >= 0 else 0
            if (tries >= OPEN_MENU_TRIES
                    and int(state.get('phase_reads') or 0) > OPEN_MENU_GIVEUP_READS):
                state['failure'] = 'menu_never_opened'
                fails = int(mem.get('post_month_open_failures') or 0) + 1
                if fails >= POST_MONTH_FAILURE_SKIP_AFTER:
                    mem['post_month_open_failures'] = 0
                    mem['post_month_skip_arms'] = POST_MONTH_SKIP_ARMS
                else:
                    mem['post_month_open_failures'] = fails
                _log(mem, 'post_month_open_giveup', screen=screen.kind,
                     observed_metric={'phase_reads': state.get('phase_reads'),
                                      'open_tries': tries, 'stage': stage},
                     reason='将軍別タスクのメニューが一度も開かないまま再試行を使い切ったため、当月の月次確認を中止して出撃計画へ返す')
                _finish(mem, state)
                return None
        return []
    if stage == PostMonthStage.TASK_SELECT:
        names = house.roster(screen)
        if not names:
            return []
        job = state['job']
        if screen.selected == job['name']:
            _stage(state, 'task_jump')
            return [pad('select')]
        if state.get('seeks', 0) >= MAX_SCAN:
            if job.get('kind') == 'manifest':
                return _manifest_fail(mem, state, 'general_not_found')
            _task_complete(mem, state, result='general_not_found')
            return [pad('b')]
        state['seeks'] += 1
        if job.get('kind') == 'manifest' and job['name'] not in names:
            # The hero is the first roster row.  A list opened at a later
            # scroll position must walk up to it; Down would move away.
            return [pad('up')]
        direction = menu_to(screen, job['name'])
        return [pad('down')] if direction is None else [pad('a')] if direction == 'here' else [direction]
    if stage == PostMonthStage.TASK_JUMP:
        job = state['job']
        name = job['name']
        if screen.kind == 'world_map':
            return [pad('y')]
        if screen.kind != 'map':
            if (job['kind'] in ('locate', 'manifest', 'repair') and house.roster(screen)
                    and screen.selected == name
                    and state['phase_reads'] in (4, 8)):
                # A SELECT can be lost during the roster's closing animation.
                # Resend it even for repair: an A on the still-open roster
                # would open the individual status, not the castle menu.
                return [pad('select')]
            if state['phase_reads'] >= STATUS_RETRIES:
                if job['kind'] == 'locate':
                    return _retry_location(mem, state, screen, 'select_jump_unconfirmed')
                if job['kind'] == 'manifest':
                    return _manifest_fail(mem, state, 'select_jump_unconfirmed')
                _task_complete(mem, state, result='jump_unconfirmed')
                return [pad('b')]
            return []
        if job['kind'] == 'manifest':
            _stage(state, 'locate_open')
            return [pad('a')]
        if job['kind'] == 'locate':
            # SELECT is the observed anchor for *this named general*. The
            # cursor itself can completely cover the castle roof, so the
            # roof detector is not a prerequisite for opening its menu.
            _stage(state, 'locate_open')
            return [pad('a')]
        if job['kind'] in ('recall', 'boss_move'):
            camps = own_camps(frame) if frame is not None else []
            cursor = screen.cursor
            if not camps and cursor is None:
                _task_complete(mem, state, result='camp_cursor_unobserved')
                return []
            # SELECT in the named roster centres the field cursor on that
            # general. A tent hidden under its cursor can still be opened by
            # recall.py's one-shot occlusion path; never reuse an older map
            # coordinate without this observed SELECT->map transition.
            camp = (min(camps, key=lambda c: sum(abs(c['target'][a] - cursor[a])
                                                 for a in (0, 1)) if cursor else 0)
                    if camps else {'target': list(cursor), 'kind': None})
            if (cursor and sum(abs(camp['target'][a] - cursor[a])
                               for a in (0, 1)) > 12):
                _task_complete(mem, state, result='selected_general_camp_unconfirmed')
                return []
            # #4533: the picker-close grace and the relay leg both live in the
            # single `flow.recall` dict. A later task for another general used
            # to replace it here, losing the relay aim (and, since v1110, its
            # dead-reckoned road) before いどう could be chosen. camp_recheck
            # and battle already spare a relay-aimed recall; this handoff was
            # the remaining gap. Hold the frame until that flow releases it.
            active = _flow(mem).get('recall')
            if (isinstance(active, dict)
                    and (active.get('relay') or active.get('relay_menu_waits'))):
                if not state.get('relay_hold_logged'):
                    state['relay_hold_logged'] = True
                    relay = active.get('relay')
                    _log(mem, 'post_month_recall_held_for_relay', general=name,
                         chart_step=None,
                         observed_metric={'job': job['kind'],
                                          'stage': active.get('stage'),
                                          'relay': (list(relay.get('cell') or ())
                                                    if isinstance(relay, dict) else []),
                                          'menu_waits': active.get('relay_menu_waits')},
                         reason='ピッカーを閉じた直後のrelay帰還フローが残っているため、別将軍の帰還でflow.recallを上書きしない')
                return []
            state.pop('relay_hold_logged', None)
            from . import camp_recheck as camp_recheck_flow
            # A named monthly recall needs time for the camp menu, destination
            # picker and arrival check. If the month-end scene is inside the
            # existing safety margin, finish this task without sending input;
            # the next monthly roster scan will queue the still-camped general.
            if job['kind'] == 'recall' and recall_flow._month_end_soon(mem):
                camp_recheck_flow.release_for_task(mem, name)
                _task_complete(mem, state, result='recall_deferred_month_end')
                return []
            # The monthly task is an explicit return instruction for this
            # general. A stale retreat-recheck row (often from months ago,
            # attempts already spent) must not adopt this camp menu and close
            # it with B (live g1342 2026-11-24 23:41: キッシュ's boss_move was
            # consumed by `retreat_recheck_unconfirmed`). Drop the row and mark
            # the recall as task-owned; camp_recheck then hands it to recall.py.
            camp_recheck_flow.release_for_task(mem, name)
            _flow(mem)['recall'] = {
                'stage': RecallStage.TO_CAMP, 'target': list(camp['target']),
                'last_seen': list(camp['target']), 'steps': 0,
                'general': name, 'camp_kind': camp.get('kind'),
                'fort_actor': name,
                'task_recall': True, 'tent_seen': bool(camps),
                # #4901: without the measured body cell the menu stage's
                # flag->body retry can never arm on a task recall, so a tent
                # whose flag cell does not open the menu loops
                # camp_menu_not_opened until it aborts.
                **({'camp_body': body}
                   if (body := camp_body_target(frame, camp['target'])) else {}),
                **({'boss_move': True} if job['kind'] == 'boss_move' else {}),
                **({'goal': job['goal']} if job.get('goal') else {})}
            # docich#5105: the visible-camp path binds origin/camp_world at
            # creation; a task recall never did, so _recall_goal could not
            # locate this camp for the いどう→Y route. The SELECT-centred
            # cursor still stands on the tent — measure both anchors now.
            recall_state = _flow(mem)['recall']
            recall_flow._observe_recall_origin(screen, mem, frame, recall_state)
            camp_world = recall_flow._camp_world_cell(
                screen.marker or cursor, recall_state.get('origin'), camp['target'])
            if camp_world:
                recall_state['camp_world'] = camp_world
            recall_flow._reset_boss_jump(mem)
            _stage(state, 'wait_recall', recall_started=True)
            recall = recall_flow.camp_recall_step(screen, mem, frame)
            return recall if recall is not None else []
        if job['kind'] == 'repair':
            if EGG_REPAIR_DISABLED or not strong_egg_repair_allowed_general(name):
                _task_complete(mem, state, result='repair_disabled')
                return []
            if _flow(mem).get('house'):
                return []
            source = state['statuses'][name].get('castle')
            if not source:
                _task_complete(mem, state, result='repair_source_unconfirmed')
                return []
            # SELECT is the observed anchor for *this named general*. The
            # cursor brackets can completely cover the castle roof, so the
            # roof image is not a prerequisite for opening its menu — the
            # same occlusion that ended the locate task before #3487. The
            # house castle_verify FSM reads the actual castle name and its
            # resident list (and backs out of a camp/menu mismatch) before
            # any castle_sortie / card / destination / receipt transaction.
            _flow(mem)['house'] = {
                'phase': 'castle_verify', 'chapter': mem['chapter'],
                'roster_month': mem.get('month'), 'age': 0, 'total': 0,
                'seen': [], 'pending': [], 'month_scan': False,
                'general': name, 'source': source, 'castles': []}
            _stage(state, 'wait_repair')
            return [pad('a')]
        _task_complete(mem, state, result='unknown_task')
        return []
    if stage == PostMonthStage.LOCATE_OPEN:
        job = state.get('job') or {}
        if screen.kind in ('castle_menu', 'castle_info'):
            _stage(state, 'locate_info')
            return []
        if screen.kind == 'map' and _open_retry_due(state, screen.kind):
            # The first A may have been swallowed while SELECT closed the
            # roster; press again only on a confirmed map, boundedly.
            return [pad('a')]
        if state['phase_reads'] >= STATUS_RETRIES:
            if job.get('kind') == 'manifest':
                return _manifest_fail(mem, state, 'castle_menu_not_opened')
            return _retry_location(mem, state, screen, 'castle_menu_not_opened')
        return []
    if stage == PostMonthStage.LOCATE_INFO:
        job = state.get('job') or {}
        if job.get('kind') == 'manifest':
            if screen.kind == 'general_list':
                _stage(state, PostMonthStage.MANIFEST_LIST)
                return []
            manifest = state.get('manifest') or {}
            castle = map_registration._label(screen, mem.get('chapter'))
            if (castle is not None and manifest.get('castle')
                    and castle != manifest.get('castle')):
                return _manifest_fail(mem, state, 'hero_castle_changed')
            if screen.kind == 'castle_menu' and screen.hand:
                move = menu_to(screen, 'しゅつげき')
                actions = menu_confirm_actions(screen, 'しゅつげき', mem, move=move)
                if actions is not None and actions[-1] == pad('a') and state['phase_reads'] in (1, 4, 8):
                    _stage(state, PostMonthStage.MANIFEST_LIST)
                    return actions
                if actions is not None and actions[-1] != pad('a'):
                    return actions
            if state['phase_reads'] >= STATUS_RETRIES:
                return _manifest_fail(mem, state, 'general_list_not_opened')
            return []
        name = state['job']['name']
        # The native status panel keeps the castle menu visible behind it, so
        # the frame stays classified 'castle_menu' (the しゅつげき/ステータス box
        # is still drawn) even after ステータス is opened. Never claim a location
        # from the menu header alone: _label answers only when the panel text
        # carries the CASTLE_STATUS rows (name + しゅうにゅう/レベル/しょうぐん).
        castle = map_registration._label(screen, mem.get('chapter'))
        if castle is not None:
            if job.get('from_recall') and not _panel_may_house(screen, state, name, job):
                # The A missed his tent and hit the castle beside it. This
                # panel does not place him there.
                state['job'] = {**job, 'kind': 'recall'}
                _task_complete(mem, state, result='recall_opened_neighbour_castle')
                return [pad('b')]
            if _assign(mem, name, castle, evidence='native_castle_name'):
                if job.get('from_recall'):
                    _recall_found_home(mem, state, name)
                _confirm_castle_co_residents(mem, state, castle, name, screen)
                _task_complete(mem, state, result='castle_verified')
                return [pad('b')]
            # The panel named the castle. Waiting out STATUS_RETRIES here only
            # repeated the same three attempts every month (g1139 ポワソン
            # 2026-11-07): the missing fact was ownership, not the name, and the
            # Y map records it minutes later. Remember the name and finish.
            _note_pending_castle(mem, name, castle, evidence='native_castle_name')
            if job.get('from_recall'):
                _recall_found_home(mem, state, name)
            _task_complete(mem, state, result='castle_named_unowned')
            return [pad('b')]
        if screen.kind == 'castle_menu' and screen.hand:
            move = menu_to(screen, 'ステータス')
            actions = menu_confirm_actions(screen, 'ステータス', mem, move=move)
            if actions is not None and (actions[-1] != pad('a') or state['phase_reads'] in (1, 4, 8)):
                return actions
        if state['phase_reads'] >= STATUS_RETRIES:
            return _retry_location(mem, state, screen, 'castle_status_not_read')
        return []
    if stage == PostMonthStage.LOCATE_RESET:
        if screen.kind == 'map':
            _stage(state, 'task_menu', seeks=0)
            return [pad('x')]
        if screen.kind in ('castle_menu', 'castle_info', 'main_menu', 'general_list', 'text'):
            return [pad('b')]
        return []
    if stage == PostMonthStage.WAIT_RECALL:
        if _flow(mem).get('recall'):
            return recall_flow.camp_recall_step(screen, mem, frame)
        job = state.get('job') or {}
        name = job.get('name') if isinstance(job, dict) else None
        if job.get('kind') in ('recall', 'boss_move') and isinstance(name, str) and name:
            deferral = _flow(mem).get('recall_deferral')
            if (isinstance(deferral, dict)
                    and deferral.get('kind') == 'month_end_fort_sortie'):
                if deferral.get('chapter') != mem.get('chapter') or deferral.get('month') != mem.get('month'):
                    _flow(mem).pop('recall_deferral', None)
                    deferral = None
                elif deferral.get('general') == name:
                    _flow(mem).pop('recall_deferral', None)
                    _task_complete(mem, state, result='recall_deferred_month_end')
                    return []
            retries = state.get('recall_task_retries')
            retries = retries if isinstance(retries, dict) else {}
            used = retries.get(name)
            used = used if type(used) is int and used >= 0 else 0
            interrupted_at = _flow(mem).get('recall_interrupted')
            tick = mem.get('tick')
            verification = _flow(mem).get('recall_verification') or {}
            if (type(interrupted_at) is not int and isinstance(verification, dict)
                    and verification.get('status') == RecallVerificationStatus.DISPATCH_UNCONFIRMED
                    and verification.get('input_sent') is not True
                    and verification.get('interrupted') is True
                    and verification.get('general') == name):
                requested = verification.get('requested_tick')
                recorded = verification.get('interrupted_tick')
                started = state.get('started_tick')
                if (type(requested) is int and type(started) is int and requested >= started
                        and type(recorded) is int and requested <= recorded
                        and type(tick) is int and recorded <= tick):
                    # recall.py consumes the transient marker when it finalizes
                    # the attempt. Keep the scoped terminal proof so this
                    # monthly task can still recognize the interruption.
                    interrupted_at = recorded
            interrupted = (type(interrupted_at) is int and type(tick) is int
                           and 0 <= tick - interrupted_at <= RECALL_INTERRUPT_GRACE)
            dispatched = _recall_was_dispatched(
                mem, name, since=state.get('started_tick') or 0)
            vstatus = (verification.get('status')
                       if isinstance(verification, dict) else None)
            if (dispatched and vstatus in (RecallVerificationStatus.DISPATCHED,
                                           RecallVerificationStatus.ARRIVAL_UNCONFIRMED)):
                # docich#6022: the dispatch was accepted but nothing owned the
                # roster read that proves arrival — release_for_task had
                # already dropped the recheck row and observe_camp_status
                # skips a dispatched actor, so the task used to close as
                # 'recall_finished_or_deferred' with the general still camped.
                # Keep the task incomplete and drive camp_recall_step so
                # camp_recheck's bounded arrival_check_only read can confirm
                # (or keep denying) the return. The wait never resends the
                # return A; the month rollover still bounds it through the
                # state's scope.
                mark = state.get('recall_arrival_since')
                since = (mark.get('tick')
                         if isinstance(mark, dict) and mark.get('general') == name
                         and type(mark.get('tick')) is int else None)
                if since is None:
                    since = tick if type(tick) is int else 0
                    state['recall_arrival_since'] = {'general': name, 'tick': since}
                if type(tick) is int and tick - since <= RECALL_ARRIVAL_WAIT_TICKS:
                    from . import camp_recheck as camp_recheck_flow
                    camp_recheck_flow.track_dispatched_arrival(mem, name, verification)
                    arrival = recall_flow.camp_recall_step(screen, mem, frame)
                    if arrival is not None:
                        return arrival
                    # docich#6382: once the return A has been dispatched, this
                    # wait is only bookkeeping for the roster arrival proof.
                    # It must not consume a sortie foreground opened after the
                    # recall transaction ended; deploy_step owns those menus.
                    # camp_recheck still returns []/actions for the roster
                    # read it actively owns, so releasing only its no-opinion
                    # frames does not weaken the arrival verification.
                    return None
                state.pop('recall_arrival_since', None)
                _log(mem, 'post_month_recall_arrival_unconfirmed', general=name,
                     observed_metric={'waited_ticks': tick - since if type(tick) is int else None,
                                      'verification': vstatus},
                     reason='帰還の送信は確認できたが名簿の実読みによる到着確認が'
                            '上限内に終わらなかったため、未確認のまま月次タスクを閉じる')
                _task_complete(mem, state, result='recall_arrival_unconfirmed')
                return []
            if (interrupted or used < RECALL_TASK_RETRIES) and not dispatched:
                # A battle that took the foreground away before the recall A is
                # not the recall's own failure: retry it without spending the
                # month's budget (g1190 2026-11-17: two interruptions in a row
                # dropped a full-HP camper for the month, ~5200 ticks out).
                if not interrupted:
                    retries[name] = used + 1
                state['recall_task_retries'] = retries
                state.setdefault('tasks', []).append(dict(job))
                _log(mem, 'post_month_recall_requeued', general=name,
                     observed_metric={'attempt': retries.get(name, used),
                                      'limit': RECALL_TASK_RETRIES,
                                      'battle_interrupt': interrupted},
                     reason='帰還Aの送信前に戦闘・イベントが割り込み、本人の帰還が'
                            '未送信のため同月内に再試行する')
                _task_complete(mem, state, result='recall_interrupted_requeued')
                return []
            if dispatched and vstatus == RecallVerificationStatus.IN_CASTLE_OBSERVED:
                state.pop('recall_arrival_since', None)
                _task_complete(mem, state, result='recall_arrival_observed')
                return []
            if dispatched:
                # DISPATCH_PREEMPTED / DISPATCH_UNCONFIRMED with a send receipt:
                # the return A may have left, so the task closes without a
                # resend and the result names the unproven dispatch instead of
                # the generic 'finished_or_deferred' (docich#6022).
                state.pop('recall_arrival_since', None)
                _task_complete(mem, state, result='recall_dispatch_unconfirmed')
                return []
            if used >= RECALL_TASK_RETRIES and not interrupted:
                # docich#6022: the month's retry budget is spent and nothing
                # was ever dispatched — name the exhaustion instead of the
                # generic finish so the camp-abandon audit can see it.
                _task_complete(mem, state, result='recall_retries_exhausted')
                return []
        _task_complete(mem, state, result='recall_finished_or_deferred')
        return []
    if stage == PostMonthStage.WAIT_REPAIR:
        if _flow(mem).get('house'):
            return house.step(screen, mem, frame) or []
        _task_complete(mem, state, result='house_flow_finished')
        return []
    return []
