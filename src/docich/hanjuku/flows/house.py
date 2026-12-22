"""Bounded, screen-driven broken-egg repair for eligible strong generals.

No ROM, emulator I/O, clocks or provider calls. The caller supplies the same
parsed native frame as the ordinary policy and persists ``mem['house']``.
Coordinates and menu paths are measured in the isolated libretro probe.
"""
from __future__ import annotations

import re
import unicodedata

from ..os_layer.font import UNKNOWN
from ..os_layer.commands import pad
from ...hanjuku_egg_stock import observed_uses
from ..os_layer import roster as receipts
# World facts shared with the economy strategy live in the OS layer.
from ..os_layer.world import HOUSE_VIEW, _castle_status_after_sortie, _repair_hp_ready
from ..strategy import goals
from ..strategy.strong_generals import egg_repair_chapter_allowed
from ..strategy.orders import active_sortie_launch_priority
from ..judgment.retreat import strong_egg_repair_allowed_general
from ..state import egg_memory
from ..state.lifecycle import SortieStatus, transition_sortie_status
from ..state.regions import (world as _world, flow as _flow, journal as _journal, owned_value,
                              sorties as _sorties, plan as _plan_region)
from ..state.house_phases import (HousePhase, PRE_DISPATCH_PHASES, PREPARE_SORTIE_PHASES, FIELD_HOUSE_PHASES,
                           RETURN_PHASES, HOUSE_IDLE_PHASES,
                           HOUSE_BOSS_DEFER_PHASES, coerce as _coerce_phase,
                           house_state, set_house_state, clear_house_state,
                           is_status_phase)
from ..os_layer.screen import BATTLE_FOREGROUND_KINDS, _general_name_spans
from ..judgment.battle import note_station_left

# The heart's centre and the selectable cell differ by half a view pixel
# (four field pixels). Chapter 2's successful isolated trip used (128, 94).
HOUSE_TARGET = {chapter: (int(x), int(y)) for chapter, (x, y) in HOUSE_VIEW.items()}
# Marker-minus-roof screen delta expected when the marker sits on the
# house's entry cell. The same あたしの家 sprite anchors every chapter, so
# the constant is chapter-independent; measured on the live g1075
# chapter-4 map (2026-10-30): the roof's bottom-centre anchor sits at
# field (556, 324) while the entry target is (568, 316).
HOUSE_ROOF_DELTA = (12, -8)
# How far the marker may sit from the entry cell and still identify the
# roof: the Y jump lands near the target cell, so a roof this close to the
# expected delta is the house, not an own castle (a castle's marker
# anchor sits on its own cell, not HOUSE_ROOF_DELTA away).
HOUSE_ROOF_MATCH = 28
# The house's own 16 px cell, relative to the roof anchor. Emulator run on a
# copy of the g1754 save (chapter 12, 2026-12-22): the game enters the house
# from every tried marker delta with x and y in -12..0 and camps beside it
# from (11,-7) (the charted offset), (4,0), (8,0), (0,4) and (0,8). (0,0) is
# the edge of the cell, so aim at its middle.
HOUSE_OWN_CELL_DELTA = (-4, -4)
HOUSE_OWN_CELL_ACCEPT = 3
# With the marker drawn over the hut the roof scan reads nothing or a wrong
# blob; it was exact with the marker this far to the right of the anchor. The
# anchor is therefore measured from beside the hut and remembered.
HOUSE_CLEAR_DX = 4
HOUSE_ANCHOR_JITTER = 2
HOUSE_ANCHOR_CLEAR_MOVES = 2
# Chapters where the charted offset was seen to camp BESIDE the house (g1097
# and g1139 chapter 5, g1754 chapter 12): never alternate back to it. The
# other chapters also start with the own cell (same sprite, same cell size)
# but keep the charted offset for when trips to it stay unconfirmed.
HOUSE_ENTRY_ONLY_OWN_CELL = frozenset({5, 12})
# The own cell was replayed into the house here, so an unconfirmed trip (lost
# on the road, interrupted) is no evidence against the cell and never bars it.
HOUSE_ENTRY_VERIFIED = frozenset({12})
# Unconfirmed trips must not dispatch to the same entry indefinitely. A
# candidate is retried once to tolerate transient missing arrival frames.
HOUSE_ENTRY_FAILURE_CAP = 2
# Post-Y-jump fine adjustment walks the marker toward the house's entry
# (door) cell one map cell per press: a longer hold can overshoot the
# one-cell doorway and land the general beside the hut (docich#4737).
HOUSE_ALIGN_CELL = 16


def _entry_failure_key(mem, entry):
    chapter = mem.get('chapter')
    if (type(chapter) is not int or chapter not in HOUSE_TARGET
            or not isinstance(entry, (list, tuple)) or len(entry) != 2
            or any(type(value) is not int for value in entry)
            or tuple(entry) not in (HOUSE_ROOF_DELTA, HOUSE_OWN_CELL_DELTA)):
        return None
    return f'{chapter}:{entry[0]},{entry[1]}'


def _entry_failures(mem, entry):
    key = _entry_failure_key(mem, entry)
    value = (mem.get('house_entry_failures') or {}).get(key) if key else None
    return value if type(value) is int and 0 <= value <= HOUSE_ENTRY_FAILURE_CAP else 0


def _entry_ledger_count(mem, key):
    # The ledgers are persisted as JSON, whose object keys are strings, while
    # an in-memory chapter is an int. Accept both so a reload does not
    # silently reset the parity (g1139 2026-11-06 saved {"5": 1} and an int
    # lookup kept returning the charted offset).
    ledger = mem.get(key) or {}
    chapter = mem.get('chapter')
    value = ledger.get(chapter, ledger.get(str(chapter), 0))
    return value if type(value) is int and value >= 0 else 0


def _entry_delta(mem):
    """The own cell, until ``HOUSE_ENTRY_FAILURE_CAP`` trips to it stayed unconfirmed.

    Only a trip that was dispatched says anything about the cell: a roof that
    could not be read, or a miss recorded against the old aim, must not send
    the next general to the charted cell beside the house.
    """
    if (mem.get('chapter') in HOUSE_ENTRY_ONLY_OWN_CELL
            or _entry_failures(mem, HOUSE_OWN_CELL_DELTA) < HOUSE_ENTRY_FAILURE_CAP):
        return HOUSE_OWN_CELL_DELTA
    return HOUSE_ROOF_DELTA


def _entry_exit(mem, reason, code, entry=None):
    """docich#4737: a failed post-Y-jump fine adjustment, counted per chapter.

    Every failure is recorded as ``house_entry_failed`` with the chapter's
    running retry count, so the success rate against ``house_egg_seen`` and
    the retries before a failure stay measurable.
    """
    retries = _entry_ledger_count(mem, 'house_entry_failed') + 1
    mem.setdefault('house_entry_failed', {})[mem.get('chapter')] = retries
    _record(mem, 'entry_failed', observed_metric={
        'entry': entry, 'code': code, 'retries': retries},
        reason='家の入口セルへの微調整が成立せず派遣を保留')
    return _exit(mem, reason, diagnostic_code=code)


GIFTS = (('スカーフ', 200), ('みずぎ', 100), ('ピアス', 50))
ROSTER_LIMIT = receipts.MAX_GENERALS
STEP_LIMIT = 24
# The general status page is reopened/held by the roster walk; the orchestrator
# now stands down its orphan B while this flow is the owner
# (status_panel.status_panel_owner_active).  A panel that cannot be read as the
# selected general must therefore leave after a bounded number of observations
# with B instead of spending the whole STEP_LIMIT as no-input holds.  Matches
# post_month_status.STATUS_RETRIES (12).
STATUS_READ_LIMIT = 12
# Expected cells of the empty-inventory receipt that may be hidden under the
# source castle's sprite (g1163 2026-11-11 いちじょうだに needs 1).
SORTIE_PANEL_OCCLUDED = 2
TRAVEL_LIMIT = 240
SESSION_LIMIT = 1200
SCAN_INTERVAL = 200
# A queued repair goal may spend this many extra field sessions per
# (chapter, month) scope beyond the two a free survey already allows.
GOAL_FIELD_EXTRA = 2
# キャンプしています: the general holds the tent (or the 砦 he founded).
# キャンプのなかにいます: he stays inside a 砦 another general holds.
CAMP_LOCATIONS = frozenset({'キャンプしています', 'キャンプのなかにいます'})
# しんぐんちゅうです is what the game prints for a marching general (probe of
# g1097, 2026-11-01); いどうしています was never seen on a real status panel.
MARCH_LOCATIONS = frozenset({'いどうしています', 'しんぐんちゅうです', 'いまこちらにむかっています'})
# 章またぎの引き継ぎ待ち。フィールド行軍ではないが、所在は「城ではない」
# 既知の待ち状態として扱う（実画面 g1153 2026-11-08）。
CARRY_LOCATIONS = frozenset({'いまこちらにむかっております'})
LEVEL_STATUS_WAIT = 12   # observations allowed for the two country-status pages
LEVEL_REPRESS_EVERY = 3  # observations between A presses on the unopened ステータス row
COUNTRY_PAGE1_SETTLE_LIMIT = 4  # changed receipt-row observations before giving up on an unstable page
LEVEL_UNREAD_LIMIT = 2   # unread months in a chapter before the page is left alone
COUNT_RETRY_LIMIT = 1    # status re-opens per visit when the level read left the count unread
INTERRUPTION_RETRIES = 2
OPEN_ALIGN_KEYS = {'castle_open': 'HOUSE:source', 'income_open': 'HOUSE:income'}
# Conservative route envelope, in whole-map view pixels (8 = 64 field pixels).
# This covers a castle footprint/localisation error and either axis-first route;
# it is not a measured terrain path or permission to invent detour waypoints.
HOUSE_ROUTE_CLEARANCE = 8


def location_row(screen):
    """The main status panel's location sentence, without the roster beside it.

    The right panel keeps listing generals on the same row (x=168, see
    ``roster``), so reading past it never equals a location sentence: until
    g1097 2026-11-01 ``キャンプしています`` was compared with
    ``キャンプしています リースリング`` and no real camp was ever observed.
    """
    return next((r.span(24, 168).replace(' ', '') for r in screen.lines if r.y == 151), None)


def name_has_digits(name):
    """True when an *expected* general name carries a digit of its own.

    Live panels in this repository only show digit-free names, so a digit in
    an OCR'd name is normally evidence of a misread (``ヴィーナス1``), and both
    readers reject it.  When the caller is matching one known general whose
    real name contains a digit (later chapters, e.g. ``てつじん8ごう``), the
    digit is part of the expected identity instead: the readers may accept it
    but only for that exact expected name.
    """
    return isinstance(name, str) and bool(re.search(r'\d', name))


def _name_row_readable(name, allow_digits):
    """Reject blank/unknown names and, unless the target has a digit, digits."""
    if receipts.fixed_wage(name) is not None:
        return True  # an exact roster spelling, blank included (ラ ターシュ)
    return (bool(name) and UNKNOWN not in name
            and not re.search(r'\s' if allow_digits else r'[\d\s]', name))


def general_status_name(screen, *, expected=None):
    """Read the named-general heading without requiring a readable egg row.

    A status reader must retain ownership when the name is visible but the egg
    row is temporarily unreadable; its bounded retry is responsible for that
    row. The name and adjacent しょうぐん label identify the page.

    ``expected`` only decides whether the target's own digits are acceptable;
    a different (digit-free) name is still returned so the caller can prove
    this is another general's page.
    """
    allow_digits = name_has_digits(expected)
    for x, y in ((24, 39), (16, 31)):
        row = next((r for r in screen.lines if r.y == y), None)
        if row is None:
            continue
        name = row.span(x, x + 64).strip()
        if (not _name_row_readable(name, allow_digits)
                or row.span(x + 64, x + 112) != 'しょうぐん'):
            continue
        return name
    return None


def general_status(screen, *, expected=None):
    """Read the named general and egg row, never equate zero uses with broken.

    Main-menu panels use x=24/88, y=39 and egg y=119. Field/sortie panels
    use x=16/80, y=31 and egg y=111. Unknown tiles invalidate the egg row.
    ``expected`` admits digits only when the target general's own name has
    one; every other caller keeps the measured digit rejection.
    """
    allow_digits = name_has_digits(expected)
    for x, y in ((24, 39), (16, 31)):
        row = next((r for r in screen.lines if r.y == y), None)
        egg = next((r for r in screen.lines if r.y == y + 80), None)
        if row is None or egg is None:
            continue
        name = row.span(x, x + 64).strip()
        if (not _name_row_readable(name, allow_digits)
                or row.span(x + 64, x + 112) != 'しょうぐん'):
            continue
        text = egg.span(x, x + 112).replace(' ', '')
        if UNKNOWN in text or not text.startswith('たまご'):
            continue
        body = text[len('たまご'):]
        broken = body == 'こわれている'
        # Angelin can leave five uses. Never fold extra digits into the egg name.
        uses = re.fullmatch(r'([^\d]+)([0-9])', body)
        if uses and observed_uses(int(uses[2])) is None:
            uses = None
        if not broken and body != 'なし' and not uses:
            continue
        hp_row = next((r for r in screen.lines if r.y == y + 16), None)
        hp_text = hp_row.span(x + 40, x + 112) if hp_row else ''
        hp_read = re.fullmatch(r'(\d+)\s*/\s*(\d+)\s*P?', hp_text)
        hp = int(hp_read[1]) if hp_read else None
        max_hp = int(hp_read[2]) if hp_read else None
        if hp is not None and not 0 <= hp <= max_hp:
            hp, max_hp = None, None
        wage_value = receipts.fixed_wage(name)  # stable salary; no extra individual screen
        location_text = location_row(screen)
        camp = location_text in CAMP_LOCATIONS if (x, y) == (24, 39) else False
        carry = any(phrase in screen.text for phrase in CARRY_LOCATIONS)
        return {'general': name, 'broken': broken, 'hp': hp, 'max_hp': max_hp, 'wage': wage_value,
                'egg': uses[1] if uses else None, 'uses': int(uses[2]) if uses else None,
                **({'camp_observed': True} if camp else {}),
                'carry_waiting': carry,
                'location': 'castle' if 'しろのなかにいます' in screen.text else 'field',
                'location_observed': camp or carry
                                    or any(phrase in screen.text for phrase in
                                           ('しろのなかにいます', *MARCH_LOCATIONS))}
    return None


def roster(screen):
    if 'Aボタンでステータスひょうじ' not in screen.text or not screen.hand:
        return None
    names = _names_at(screen, 168, 39, 151)
    if not names or any(UNKNOWN in n or (re.search(r'[\d\s]', n)
                                         and receipts.fixed_wage(n) is None) for n in names):
        return None
    # An unread unselected name must not block a positively identified row.
    # page() still rejects the whole page for membership/payroll accumulation;
    # the selected person's actual status must confirm its name before reuse.
    if (any(receipts.fixed_wage(n) is None for n in names)
            and (screen.selected not in names or receipts.fixed_wage(screen.selected) is None)):
        return None
    return names


def _singleton_page(screen, frame):
    """A fully drawn first row and physically empty remaining name slots.

    OCR's one readable name is insufficient: unknown or undrawn pixels in
    any other slot must not masquerade as a one-member global list.
    """
    from ..os_layer.phase import green
    return (frame is not None and roster(screen) == ['どうし']
            and screen.selected == 'どうし' and screen.hand[1] == 33
            and all(green(*frame.pixel(x, y))
                    for y in range(47, 159) for x in range(168, 232)))


def _roster_scroll_end(screen, frame):
    """Native final eight-row page: up arrow present, down slot empty.

    A stopped cursor or OCR alone is insufficient. Both the visible arrow
    and the green empty down-arrow slot must be drawn on this same frame.
    """
    from ..os_layer.phase import green
    names = roster(screen)
    return (frame is not None and frame.width == 256 and frame.height == 224
            and names is not None and len(names) == 8
            and screen.selected == names[-1] and screen.hand[1] in (145, 147)
            and all(min(frame.pixel(x, y)) >= 240
                    for y in range(30, 34) for x in range(195 - (y - 30), 196 + (y - 30)))
            and all(green(*frame.pixel(x, y))
                    for y in range(159, 162) for x in range(192, 199))
            and all(max(frame.pixel(x, 162)) <= 8 for x in range(192, 199))
            and all(170 <= frame.pixel(x, 163)[0] <= 220
                    and 110 <= frame.pixel(x, 163)[1] <= 170
                    and 50 <= frame.pixel(x, 163)[2] <= 100
                    for x in range(192, 199)))


def _general_names(names):
    """Drop the castle-status panel's labels from a name column read.

    The stored garrison must only name people: the plan spends a whole sortie
    cycle per phantom general (v678).
    """
    from ..os_layer.roster import known_generals
    return known_generals(names)


def _names_at(screen, x, y0, y1):
    from ..os_layer.readers import _name_read_cleanly
    names = []
    for row in screen.lines:
        if not y0 <= row.y <= y1 or (row.y - y0) % 16:
            continue
        name = dict(_general_name_spans(row)).get(x)
        if dict(row.cells).get(x) == UNKNOWN:
            return []
        if name:
            if not _name_read_cleanly(row, name):
                return []
            names.append(name)
    return names


def gift_prices(screen):
    listed = {}
    for row in screen.lines:
        if row.y not in (167, 183, 199):
            continue
        text = row.span(168, 232).replace(' ', '')
        match = re.fullmatch(r'(ピアス|みずぎ|スカーフ)(\d+)G', text)
        if match:
            listed[match[1]] = int(match[2])
    return listed if listed == dict(GIFTS) else None


def affordable_gift(gold, reserve):
    if type(gold) is not int:
        return None
    return next(((name, cost) for name, cost in GIFTS if gold >= cost + reserve), None)


def _record(mem, event, **fields):
    from ..decision_log import _record
    state = house_state(mem) or {}
    general = fields.pop('general', state.get('general'))
    _record(mem, 'house_' + event, chart_step=None, general=general,
            strategy_variant='broken_egg_repair', **fields)


TALLY_KEYS = 24      # distinct counters kept
TALLY_GENERALS = 40  # distinct generals kept per counter


def _tally(mem, key, general=None, ticks=0):
    """Issue #3194 (36): bounded counters of what observing costs.

    Counts only (no frames or text), capped in both dimensions, so it cannot
    grow without limit. It never feeds a decision. ``ticks`` accumulates the
    observations a single open waited on its screen (``state['age']``), the
    closest bounded proxy for elapsed time available inside the decider.
    """
    tally = mem.setdefault('obs_cost', {})
    if key not in tally and len(tally) >= TALLY_KEYS:
        return
    entry = tally.setdefault(key, {'n': 0, 'by_general': {}})
    entry['n'] += 1
    if ticks:
        entry['ticks'] = entry.get('ticks', 0) + ticks
    if general is not None and (general in entry['by_general']
                                or len(entry['by_general']) < TALLY_GENERALS):
        entry['by_general'][general] = entry['by_general'].get(general, 0) + 1


def _tally_status_open(mem, purpose, info, ticks=0):
    """Issue #3194 (36): one deliberately opened status panel, by purpose.

    The revised triage requires the purpose split of status opens, the fields
    each open actually yielded, and a cache hit/miss pair. Every open is a
    cache_miss (the receipt store could not serve the need); hits are tallied
    where a need was dropped without opening (target_satisfied_elsewhere,
    carried rows, reused survey rows). Only the three screen-derived fields
    are counted: the egg row is mandatory for a parse, hp needs both ints,
    and location needs an observed sentence. ``wage`` comes from the fixed
    reference table, not the screen, so it is excluded. Counts only; never
    read by a decision.
    """
    name = (info or {}).get('general')
    _tally(mem, 'status_open_' + purpose, name, ticks=ticks)
    _tally(mem, 'cache_miss', name)
    if not isinstance(info, dict):
        return
    _tally(mem, 'status_fields_read', 'egg')
    if type(info.get('hp')) is int and type(info.get('max_hp')) is int:
        _tally(mem, 'status_fields_read', 'hp')
    if info.get('location_observed') is True:
        _tally(mem, 'status_fields_read', 'location')


SORTIE_ATTEMPT_KEYS = 40  # distinct (target, purpose) pairs kept


# Outcomes that close an attempt without launching the unit: the two
# cancel-shaped terminals defined by issue #3326 stage 1's counting rule.
SORTIE_CANCEL_OUTCOMES = frozenset({'cancelled_unsent', 'cancelled_observed'})
# Gap buckets for the cancel→retry round trip, in observation ticks. Fixed
# labels keep the histogram bounded; the boundaries are wide enough to
# separate an immediate loop (same menu re-walk) from a spaced re-try.
SORTIE_PAIR_GAPS = (10, 100, 1000)
# Issue #3326 (34 stage 4): a retry whose gap to the pending cancel falls in
# the gap_le_100 band is the measured pathology (3-day window: same_sig x
# gap_le_100 = 13, gap_le_10 = 0). The bound is the band edge itself.
SORTIE_RETRY_DEFER_GAP = SORTIE_PAIR_GAPS[1]


def _tally_dropped(mem, key):
    """Issue #3326 (34 stage-1 gate): events that could not be recorded.

    ``_tally`` and ``_tally_sortie_attempt`` silently return when their
    bounded maps are full, which makes a saturated counter report the
    same shape as zero events. Stage 2 must tell "no retries" apart
    from "retries happened but were unobservable", so every rejected
    insert is counted here instead. The map lives beside ``obs_cost``
    (not inside it) precisely because ``obs_cost`` itself is what ran
    out of room; each value is capped like ``decision_log._tally`` so
    this cannot grow without limit either. Counts only; never read by
    a decision.
    """
    dropped = mem.setdefault('obs_cost_dropped', {})
    value = dropped.get(key)
    if type(value) is not int or value < 0:
        value = 0
    value = min(value + 1, 10 ** 6)
    dropped[key] = value
    return value


def _sortie_state_sig(mem, source, general):
    """Issue #3326 (34): HP / in-castle / gold / soldiers at the source.

    The state-change test the issue requires next to each retry: a retry
    whose signature matches the previous attempt at the same (target,
    purpose) had no new evidence, which is what the ≈0 gate must separate.
    """
    info = (mem.get('house_eggs') or {}).get(general) or {}
    garrison = (_world(mem).get('garrison') or {}).get(source)
    return [info.get('hp'), info.get('location'), mem.get('gold'),
            len(garrison) if isinstance(garrison, list) else None]


def _tally_sortie_attempt(mem, target, purpose, outcome, sig):
    """Issue #3326 (34 ①): one attempt = one terminal departure outcome.

    Counting rule fixed before implementation (issue #3326 constraint): after
    #3237 split the send journal, ``launched_unconfirmed`` (picker closed
    with no journaled send) is the same visible event as a cancel and counts
    as ``cancelled_unsent``; a released request counts separately as
    ``released``; roster proof that the unit stayed counts as
    ``cancelled_observed``. A whole obs_cost key is spent on this one entry
    instead of several #3259-style counters, so the remaining TALLY_KEYS
    budget is untouched; the inner by_key map is capped by
    SORTIE_ATTEMPT_KEYS. Counts only; never read by a decision.
    """
    cost = mem.setdefault('obs_cost', {})
    if 'sortie_retry' not in cost and len(cost) >= TALLY_KEYS:
        # The outer obs_cost map is full: the attempt happened but leaves
        # no row. Count it so a saturated board is not mistaken for ≈0.
        _tally_dropped(mem, 'sortie_retry')
        return
    entry = cost.setdefault('sortie_retry', {'n': 0, 'by_key': {}})
    entry['n'] += 1
    key = f'{target}|{purpose}'
    rows = entry['by_key']
    if key not in rows and len(rows) >= SORTIE_ATTEMPT_KEYS:
        # A new (target, purpose) pair arrived past the inner bound: the
        # attempt is real but has no per-key row. Count the drop so the
        # ≈0 gate does not read saturation as absence.
        _tally_dropped(mem, 'sortie_retry_key')
        return
    row = rows.setdefault(key, {'n': 0})
    row['n'] += 1
    row[outcome] = row.get(outcome, 0) + 1
    if row.get('sig') is not None:
        if list(sig) == row['sig']:
            row['unchanged'] = row.get('unchanged', 0) + 1
        else:
            row['changed'] = row.get('changed', 0) + 1
    row['sig'] = list(sig)
    # Issue #3326 (34 stage 3): the per-attempt unchanged/changed split
    # compares consecutive attempts and cannot restore the cancel→retry
    # round trip the frequency gate needs. Keep the latest cancel-shaped
    # terminal under cancel_pending; the next attempt at the same
    # (target, purpose) is one round trip and is counted under 'pairs'
    # with its gap bucket, its outcome and the signature comparison to
    # the cancel it retried. A consecutive second cancel is itself a
    # retried attempt: it closes the pending pair and re-arms it with
    # the newer cancel. A non-cancel attempt (departed/released) closes
    # the pair without re-arming. One fixed-size dict per bounded key;
    # counts only; never read by a decision.
    tick = int(mem.get('tick') or 0)
    pending = row.get('cancel_pending')
    if isinstance(pending, dict):
        pairs = row.setdefault('pairs', {'n': 0})
        pairs['n'] += 1
        gap = max(tick - int(pending.get('tick') or 0), 0)
        pairs['gap_sum'] = pairs.get('gap_sum', 0) + gap
        pairs['gap_max'] = max(pairs.get('gap_max', 0), gap)
        for bound in SORTIE_PAIR_GAPS:
            if gap <= bound:
                pairs['gap_le_%d' % bound] = pairs.get('gap_le_%d' % bound, 0) + 1
                break
        else:
            pairs['gap_gt_%d' % SORTIE_PAIR_GAPS[-1]] = pairs.get('gap_gt_%d' % SORTIE_PAIR_GAPS[-1], 0) + 1
        pairs['same_sig' if list(sig) == pending.get('sig') else 'diff_sig'] = (
            pairs.get('same_sig' if list(sig) == pending.get('sig') else 'diff_sig', 0) + 1)
        pairs[outcome] = pairs.get(outcome, 0) + 1
    if outcome in SORTIE_CANCEL_OUTCOMES:
        row['cancel_pending'] = {'tick': tick, 'sig': list(sig)}
    else:
        row.pop('cancel_pending', None)


def _sortie_retry_hold(mem, target, purpose, sig):
    """Issue #3326 (34 stage 4): a pending blind cancel→retry round trip.

    Returns ``(pending, first)`` — the ``cancel_pending`` dict and whether
    this is its first deferral — when a retry of the same
    (target, purpose) would start while its last terminal outcome was a
    cancel within SORTIE_RETRY_DEFER_GAP ticks AND the state signature is
    unchanged: no new evidence arrived, so the retry is the same blind
    round trip the stage-3 measurement observed. ``None`` otherwise —
    including a changed signature (diff_sig: a legitimate re-check the
    gate forbids suppressing) and a gap past the band (a spaced re-try
    the measurement showed as rare, not the loop).

    Only reads and marks measurement state: on the first deferral per
    pending cancel it stamps ``cancel_pending['deferred']`` and bumps
    ``row['deferred']`` so the obs_cost rows show how often the detector
    fired per (target, purpose). The ``first`` flag lets the caller
    record one decision per pending cancel instead of one per held
    observation. Both live inside the by_key-capped row and die with
    obs_cost at a run switch; nothing here issues input.
    """
    rows = ((mem.get('obs_cost') or {}).get('sortie_retry') or {}).get('by_key') or {}
    row = rows.get(f'{target}|{purpose}') or {}
    pending = row.get('cancel_pending')
    if not isinstance(pending, dict):
        return None
    tick = int(mem.get('tick') or 0)
    gap = tick - int(pending.get('tick') or 0)
    if gap < 0 or gap > SORTIE_RETRY_DEFER_GAP:
        # A negative gap means the clock rewound (run state carried across a
        # reset): a cancel recorded "in the future" is not evidence this
        # retry is the blind round trip, so it must not suppress the start.
        return None
    if list(sig) != pending.get('sig'):
        return None
    if not pending.get('deferred'):
        pending['deferred'] = True
        row['deferred'] = row.get('deferred', 0) + 1
        return pending, True
    return pending, False


def _tally_open_once(mem, state, purpose, info):
    """Issue #3194 (36): count a phase's first confirmed status read once.

    Several phases re-parse the same still-open panel on every observation
    while a later check keeps failing. Without this flag the same open would
    be tallied once per observation and drown the per-purpose split.
    ``_phase`` clears the flag, so each fresh open is counted again.
    """
    if state.get('_open_counted'):
        return
    _tally_status_open(mem, purpose, info, ticks=state.get('age'))
    state['_open_counted'] = True


def _phase(state, phase, **fields):
    state.pop('_open_counted', None)  # Issue #3194 (36): per-phase open tally
    state.update(phase=_coerce_phase(phase), age=0, **fields)


def _confirm_sent(actions):
    return isinstance(actions, list) and bool(actions) and actions[-1] == pad('a')


def _choose(screen, label, *, mem=None, confirm=True):
    from ..os_layer.commands import guarded_menu_to, menu_confirm_actions, menu_to
    # g604 (2026-10-06): the monthly survey pressed the same direction at a
    # cursor box that never moved for hours. The monthly entry uses a bounded
    # guard; other house phases retain their own existing step limits.
    move = (guarded_menu_to(screen, mem, label, key='house_nav')
            if mem is not None else menu_to(screen, label))
    if not confirm:
        if move is None:
            return []
        if isinstance(move, list):
            return move
        return [pad('a')] if move == 'here' else [move]
    actions = menu_confirm_actions(screen, label, mem if mem is not None else {}, move=move)
    return actions if actions is not None else []


def _goal_note(mem, state, outcome, name):
    """One attempt count per (session, actor): a deferral and the close that
    follows it are a single outcome for the ledger."""
    if not isinstance(name, str) or not name:
        return
    noted = state.setdefault('_goals_noted', {})
    if name in noted:
        return
    noted[name] = True
    goals.note_attempt(mem, 'repair', outcome, actor=name)


def _exit(mem, reason, *, limit=None, diagnostic_code="other"):
    state = house_state(mem)
    # A single diagnostic receipt survives close/finish; it never authorizes input.
    mem['last_house_deferral'] = {
        'identity': receipts.run_identity(mem.get('_run_identity')),
        'chapter': mem.get('chapter'), 'month': mem.get('month'),
        'tick': mem.get('tick'), 'code': diagnostic_code,
        'phase': state.get('phase')}
    if state['phase'].startswith('income_') or state['phase'] in {
            'month_open', 'open_roster', 'roster', 'status', 'roster_next', 'roster_advance', 'leave_roster'}:
        mem['recruit_roster_recheck'] = True
        mem['recruit_hold'] = {'chapter': mem.get('chapter'), 'month': mem.get('month'),
                              'status': 'observation_failed', 'reason': reason}
    _record(mem, 'deferred', reason=reason, observed_metric={
        'phase': state['phase'], 'age': state.get('age'), 'total': state.get('total'),
        'limit': limit})
    _goal_note(mem, state, 'interrupted', state.get('general'))
    _phase(state, 'close')
    return []


def _house_visitor(screen):
    """The general named by the house-visit line, or None."""
    found = re.search(r'([^\ufffd\s]+)しょうぐんがあたし.*いえを', screen.text or '', re.S)
    return found[1] if found else None


def _recalled_general(mem):
    recall = _flow(mem).get('recall') or {}
    return recall.get('general') or recall.get('fort_actor')


def travels_beside_recall(mem):
    """Whether another general's recall may run while ours walks to the house.

    2026-12-22 18:30 アクアビット left at 18:26:52 and the month's recall of
    チコリ dropped the trip, counting it as a miss of the house cell.
    """
    state, recall = house_state(mem), _flow(mem).get('recall')
    camper = _recalled_general(mem)
    return (isinstance(state, dict) and isinstance(recall, dict)
            and state.get('phase') == 'travel' and not state.get('departure_pending')
            and not recall.get('hero')
            # An unnamed camp may be the traveller's own.
            and camper is not None and camper != state.get('general'))


def _finish(mem, *, missed=True):
    """End the transaction; ``missed=False`` when it says nothing of the cell."""
    state = house_state(mem) or {}
    # A trip that ends without a seen arrival leaves its bookkeeping sortie
    # looking like a marching army. target=None then matches every castle in
    # _bind_sortie, which claimed キカンドン as this sortie's arrival at
    # 2026-10-01 07:08 and could turn later arrivals ambiguous. Close them
    # here; a successful trip already recorded them as 'recalled'.
    stale = [key for key, sortie in _sorties(mem).items()
             if sortie.get('purpose') == 'house'
             and sortie.get('status') in ('en_route', 'launched_unconfirmed')]
    for key in stale:
        transition_sortie_status(_world(mem).setdefault('sorties', {})[key], SortieStatus.CLOSED,
                             reason='house_finish_without_arrival', strict=True)
    if stale and not missed:
        _record(mem, 'sortie_closed', observed_metric={'sorties': stale},
                reason='別の手順が優先されて卵修理を終えたため、家のセルの失敗には数えない')
    elif stale:
        # The registered entry cell can sit on a neighbouring impassable
        # tile in some chapters (g1097 ch5: the general stopped beside the
        # tree next to the house). Repeated misses of the
        # own cell select the charted one (see _entry_delta).
        misses = mem.setdefault('house_entry_miss', {})
        chapter = mem.get('chapter')
        old = misses.get(chapter, misses.get(str(chapter), 0))
        misses[chapter] = (old if type(old) is int and old >= 0 else 0) + 1
        attempted = (state.get('target_observation') or {}).get('entry')
        key = _entry_failure_key(mem, attempted)
        if key:
            failed = mem.setdefault('house_entry_failures', {})
            failed[key] = min(HOUSE_ENTRY_FAILURE_CAP, _entry_failures(mem, attempted) + 1)
        _record(mem, 'sortie_closed', observed_metric={'sorties': stale,
                'entry_miss': misses[chapter], 'entry': attempted,
                'entry_failures': _entry_failures(mem, attempted)},
                reason='到着を確認できないまま卵修理を終了したため仮の出撃を閉じて入城表示との誤結合を防ぐ')
    state = clear_house_state(mem) or {}
    # A session that ends before its repairs leaves every still-broken target
    # queued; the ledger keeps it until a later status proves it fixed.
    interrupted = {name for name in (state.get('pending') or ())} | (
        {state['general']} if state.get('general') and not state.get('purchased') else set())
    for name in sorted(interrupted):
        _goal_note(mem, state, 'interrupted', name)
    # The free monthly roster check never completes or delays field repair.
    # Only a field transaction in its original chapter/month owns this marker.
    scope = [mem.get('chapter'), mem.get('month')]
    if (not state.get('month_scan') and state.get('chapter', scope[0]) == scope[0]
            and state.get('roster_month', scope[1]) == scope[1]):
        tick = int(mem.get('tick') or 0)
        mem['house_scan_tick'] = tick
        mem['house_scan_month'] = scope[1]
        mem['house_field_scan'] = {'scope': scope, 'tick': tick}
    mem['uncertain'] = True
    for key in ('near_goal', 'nav_last', 'anchor', 'expect_menu'):
        mem.pop(key, None)


def _field_budget(mem, scope):
    """Separate field budget, including a bounded migration of v121 state.

    v121's shared counter includes every monthly attempt. Both counters carry
    chapter/month scope, so subtract only matching, nonnegative integer counts.
    Freeze before any new monthly increment; the new counter thereafter remains
    independent of monthly checks, including the legacy marker provenance.
    """
    current = mem.get('recruit_field_scan_attempts') or {}
    if current.get('scope') == scope:
        return current.get('count', 0), current.get('legacy_monthly', False)
    def count(key):
        row = mem.get(key) or {}
        value = row.get('count')
        return value if row.get('scope') == scope and type(value) is int and value >= 0 else 0
    monthly = count('recruit_month_scan_attempts')
    field_count = min(2, max(0, count('recruit_roster_attempts') - monthly))
    current = {'scope': scope, 'count': field_count}
    if monthly:
        current['legacy_monthly'] = True
    mem['recruit_field_scan_attempts'] = current
    return field_count, bool(monthly)


def _survey_work(mem):
    """Repairs and payroll income are what another roster walk would add.

    The free monthly read records broken eggs and full wages but never leaves
    the monthly menu, so it cannot dispatch a repair or refresh a payroll
    receipt. Those two jobs, and only those, justify a second walk.
    """
    from ..os_layer.readers import STATUS_NAMES
    from ..os_layer.world import _owned
    from ..strategy.economy import _recruit_shortage
    month = mem.get('month')
    if receipts.recheck_targets(mem):
        return True
    if any(info.get('broken') and info.get('month') == month
           for info in (mem.get('house_eggs') or {}).values()):
        return True
    if _recruit_shortage(mem) is None:
        return False
    owned = sorted(_owned(mem))
    return any(receipts.economics(mem, [STATUS_NAMES.get(c, c)]) is None
               for c in owned)


def observe_hero_repair_status(info, mem, *, in_camp=False):
    """Remember a validated named reading without changing recall/receipt state."""
    from ..strategy.economy import _hero_repair_defer_reason
    from ..os_layer.world import NAME
    if isinstance(info, dict) and info.get('general') == NAME:
        if in_camp and info.get('location') == 'field':
            info = {**info, 'camp_observed': True, 'location_observed': True}
        mem.setdefault('house_eggs', {})[NAME] = {
            **info, 'month': mem.get('month'), 'observed_chapter': mem.get('chapter'),
            'observed_tick': mem.get('tick'),
            'observed_run_identity': receipts.run_identity(mem.get('_run_identity'))}
        _hero_repair_defer_reason(mem)


def _record_castle_location(mem, name, castle, evidence=None):
    """Bind one observed general to a castle without inventing a roster."""
    if not isinstance(name, str) or not name or not isinstance(castle, str) or not castle:
        return
    from ..strategy.campaign import canonical_castle_name
    castle = canonical_castle_name(mem, castle)
    garrison = _world(mem).setdefault('garrison', {})
    for other, names in list(garrison.items()):
        if other != castle and isinstance(names, list) and name in names:
            names.remove(name)
    members = garrison.get(castle)
    if not isinstance(members, list):
        members = garrison[castle] = []
    if name not in members:
        members.append(name)
    info = (mem.get('house_eggs') or {}).get(name)
    if isinstance(info, dict):
        info['location'] = 'castle'
        info['location_observed'] = True
        info['castle'] = castle
        receipts.status_observed(mem, info)
    unknown = _world(mem).get('general_location_unknown')
    if isinstance(unknown, list) and name in unknown:
        unknown.remove(name)
    _record(mem, 'general_castle_observed', general=name, castle=castle,
            observed_metric={'members': list(members[:8]), 'evidence': evidence or {}},
            reason='将軍一覧の選択マークと地図の城旗から現在の在城を実測し、在籍一覧を更新')


def _capture_selection_marker(state, mem, frame, name):
    """Read the list's selection triangle before A replaces the map."""
    if frame is None or not isinstance(state, dict):
        return
    from ..os_layer.readers import MAP_PANEL_RIGHT, marker_castle, selection_marker
    marker = selection_marker(frame)
    if marker is None:
        state.pop('pending_marker', None)
        return
    # The fallback triangle right of the map panel is the list's scroll
    # arrow, not a position: mapping it costs a status panel every month
    # (g1190 box (192,161) on every walk). Skip it before it can queue a
    # castle check.
    box = marker.get('box') or ()
    if box and box[0] >= MAP_PANEL_RIGHT:
        state.pop('pending_marker', None)
        return
    state['pending_marker'] = {'general': name, 'marker': marker,
                               'mapped': marker_castle(frame, mem.get('chapter'),
                                                      hint=((mem.get('house_eggs') or {})
                                                            .get(name) or {}).get('castle')),
                               'tick': mem.get('tick')}


def _observe_status(screen, mem, *, expected=None):
    info = general_status(screen, expected=expected)
    if info:
        name = info['general']
        state = house_state(mem) or {}
        pending = state.get('pending_marker') or {}
        if isinstance(pending, dict) and pending.get('general') == name:
            if info.get('location') == 'castle' and info.get('location_observed') is True:
                mapped = pending.get('mapped')
                if isinstance(mapped, dict) and isinstance(mapped.get('castle'), str):
                    info.update(castle=mapped['castle'], castle_observed=True)
                    mem.setdefault('house_eggs', {})[name] = {
                        **info, 'month': mem.get('month'), 'observed_chapter': mem.get('chapter'),
                        'observed_tick': mem.get('tick'),
                        'observed_run_identity': receipts.run_identity(mem.get('_run_identity'))}
                    _record_castle_location(mem, name, mapped['castle'], {
                        'source': 'selection_marker', **mapped})
                else:
                    info.pop('castle', None)
                    targets = state.setdefault('castle_targets', [])
                    if name not in targets:
                        targets.append(name)
                    _record(mem, 'castle_location_unmapped', general=name,
                            observed_metric={'marker': (pending.get('marker') or {}).get('box'),
                                             'location': info.get('location')},
                            reason='在城は読めたが選択マークを城名へ束縛できないため、後でSELECTから城ステータスを確認する')
            else:
                info.pop('castle', None)
            state.pop('pending_marker', None)
        mem.setdefault('house_eggs', {})[name] = {
            **info, 'month': mem.get('month'), 'observed_chapter': mem.get('chapter'),
            'observed_tick': mem.get('tick'),
            'observed_run_identity': receipts.run_identity(mem.get('_run_identity'))}
        if info['uses'] is not None:
            mem.setdefault('egg_uses', {})[name] = info['uses']
            mem.setdefault('egg_types', {})[name] = info['egg']
        elif (info.get('broken') is True
              or (info.get('egg') is None and info.get('uses') is None)):
            # A broken/no-egg row is a newer measurement, not an unknown one.
            # Clear the stale positive count without writing 0: zero remains the
            # distinct spent-egg state (never equate zero with broken).
            mem.setdefault('egg_uses', {}).pop(name, None)
        # #4415: record the no-egg reading too, with the observation tick, so a
        # later boss-wave/recovery read can outrank an older remembered egg.
        egg_memory.observe(mem, name, egg=info.get('egg'), uses=info.get('uses'),
                           broken=info.get('broken') is True, source=egg_memory.STATUS)
        receipts.status_observed(mem, mem['house_eggs'][name])
        observe_hero_repair_status(info, mem)
        _record(mem, 'egg_seen', observed_metric=info, reason='将軍のステータスで卵の状態を確認')
    return info


def _fresh_align_budget(mem, key):
    """One jump, one budget: ``ALIGN_LIMIT`` bounds a visit, not a chapter.

    The HOUSE keys have no order step to scope them. g1097 2026-11-02 reached
    838 for 'HOUSE:source', so every later visit idled out unaligned.
    """
    (mem.get('align_steps') or {}).pop(key, None)


def _view_move(screen, mem, frame, target, next_phase, tolerance=0.6):
    from ..os_layer.commands import pad
    from ..os_layer.readers import world_cursor, world_flags
    from ..os_layer.world import _apply_world_flags
    state = house_state(mem)
    if screen.kind != 'world_map':
        return []
    cursor = world_cursor(frame)
    if cursor is None:
        return []
    flags = world_flags(frame, mem.get('chapter'), cursor)
    if flags:
        _apply_world_flags(mem, flags)
    dx, dy = target[0] - cursor[0], target[1] - cursor[1]
    if abs(dx) <= tolerance and abs(dy) <= tolerance:
        if next_phase == 'house_confirm' and _defer_unsafe_house_route(mem):
            return []
        _phase(state, next_phase)
        if next_phase in OPEN_ALIGN_KEYS:
            _fresh_align_budget(mem, OPEN_ALIGN_KEYS[next_phase])
        return [pad('a')]
    from ..os_layer.navigation import _diag_actions
    fx = min(56, max(1, round(abs(dx) * 2))) if abs(dx) > tolerance else 0
    fy = min(56, max(1, round(abs(dy) * 2))) if abs(dy) > tolerance else 0
    return _diag_actions('right' if dx > 0 else 'left', fx,
                         'down' if dy > 0 else 'up', fy)


def _castle_view(mem, name):
    from ... import hanjuku_chart as chart
    from ..os_layer.navigation import Y_JUMP_OFFSET
    x, y = chart.castles(mem['chapter'])[name]
    ox, oy = Y_JUMP_OFFSET[mem['chapter']]
    return x / 8 + ox, y / 8 + oy


def _house_route_problem(mem):
    """Reject unsafe/unknown repair routes; never use the destination cursor as origin.

    The game chooses the actual marching path. A line-only intersection test
    misses axis-first movement, so use the expanded source/destination box.
    We have no verified waypoint execution for repairs: a castle in that
    envelope must have a recent own flag, otherwise defer rather than attack
    it or guess a bypass. Field generals without a named source are unknown.
    """
    from ... import hanjuku_chart as chart
    from ..os_layer.navigation import Y_JUMP_OFFSET
    from ..os_layer.world import WORLD_FLAG_TRUST, _owned
    state = house_state(mem)
    chapter = mem.get('chapter')
    source = state.get('source')
    castles = chart.castles(chapter)
    # Boss entries are never ordinary route castles: chapter 4 registers
    # its boss as four named season-site castles, so 'ボス' is absent from
    # castles() while every ordinary castle cell is still required.
    expected = [name for name in (chart.CASTLE_NAMES.get(chapter) or ())
                if not chart.is_boss_castle(name)]
    if (chapter not in HOUSE_TARGET or chapter not in Y_JUMP_OFFSET
            or not expected or not set(expected) <= castles.keys()):
        return '修理ルートの城配置が未確認のため派遣を保留', []
    if source not in castles:
        return '修理対象の出発地点が未確認のため派遣を保留', []
    owned = _owned(mem)
    flags = mem.get('world_flags') or {}
    source_flag = flags.get(source) or {}
    if (source not in owned or (source_flag.get('chapter') == chapter
                               and source_flag.get('kind') == 'enemy')):
        return '修理の出発城が自軍と確認できないため派遣を保留', [source]
    start, target = _castle_view(mem, source), HOUSE_TARGET[chapter]
    margin = HOUSE_ROUTE_CLEARANCE
    bounds = [(min(a, b) - margin, max(a, b) + margin) for a, b in zip(start, target)]
    now = mem.get('tick')
    blocked = []
    for castle in castles:
        if castle == source:
            continue
        position = _castle_view(mem, castle)
        if not all(lo <= value <= hi for value, (lo, hi) in zip(position, bounds)):
            continue
        seen = flags.get(castle) or {}
        observed = seen.get('tick')
        own = (castle in owned and seen.get('kind') == 'own'
               and seen.get('chapter') == chapter
               and type(now) is int and type(observed) is int
               and 0 <= now - observed <= WORLD_FLAG_TRUST)
        if not own:
            blocked.append(castle)
    if blocked:
        return '修理ルートに敵城または所属未確認の城があり、確実な迂回を確認できないため派遣を保留', sorted(blocked)
    return None


def _house_roof_delta(screen, mem, frame, expected=HOUSE_ROOF_DELTA):
    """Marker-to-house screen delta and detection basis, or None.

    The house flies an own-coloured flag, so ``castle_roofs`` reports it as
    an 'own' roof; a castle's marker anchor sits on its own cell, not
    ``HOUSE_ROOF_DELTA`` away, so a roof matching the delta within
    ``HOUSE_ROOF_MATCH`` is the house itself. docich#4737: the hut's blob
    often survives the marker's overlap only below the colour scan's
    component floor, so ``house_roofs`` (the small-blob scan over the hut
    outline) supplies candidates too. The delta is camera-invariant
    (marker and roof scroll together), so ``expected - delta`` is the
    screen move that walks the marker onto the entry cell; a wrong
    landing leaves no matching anchor and defers through the bounded path.
    """
    if frame is None or screen.kind != 'map_target':
        return None
    from ..os_layer.screen import castle_roofs, house_roofs
    cursor = screen.marker or screen.cursor
    if cursor is None:
        return None
    roofs = castle_roofs(frame)
    candidates = [(roof['target'], 'house_roof_delta') for roof in roofs
                  if not roof.get('clipped') and roof.get('kind') == 'own']
    for hut in house_roofs(frame, roofs):
        if hut.get('clipped'):
            continue
        if any(all(abs(hut['target'][a] - anchor[a]) <= 4 for a in (0, 1))
               for anchor, _ in candidates):
            continue            # the castle scan already reported this blob
        candidates.append((hut['target'], 'house_sprite'))
    # Several own roofs can sit inside HOUSE_ROOF_MATCH on the own castle's
    # field (the castle flag and the house flag are both own-coloured). The
    # house is the one nearest the charted offset, so keep the closest match
    # instead of discarding the whole reading as ambiguous (docich#4737,
    # #4744).
    best, best_dist = None, None
    for anchor, basis in candidates:
        delta = (cursor[0] - anchor[0], cursor[1] - anchor[1])
        if not all(abs(delta[a] - expected[a]) <= HOUSE_ROOF_MATCH for a in (0, 1)):
            continue
        dist = abs(delta[0] - expected[0]) + abs(delta[1] - expected[1])
        if best_dist is None or dist < best_dist:
            best, best_dist = (delta, basis), dist
    return best


def _field_landmarks(frame, anchor):
    """Unclipped castle roofs away from the house: they prove a still camera."""
    from ..os_layer.screen import castle_roofs
    return [list(roof['target']) for roof in castle_roofs(frame)
            if not roof.get('clipped')
            and any(abs(roof['target'][a] - anchor[a]) > HOUSE_ROOF_MATCH + 12 for a in (0, 1))]


def _own_cell_error(screen, mem, frame, state):
    """Marker move onto the house's own cell, from a remembered roof anchor.

    Returns ``(move, basis)``; ``move`` is None while the anchor still has to
    be read, and a ``basis`` of None then means the reading was given up.
    """
    marker = screen.marker
    saved = state.get('house_anchor')
    if isinstance(saved, dict) and saved.get('settled'):
        marks = _field_landmarks(frame, saved['at'])
        if saved['marks'] and marks:
            still = any(all(abs(m[a] - k[a]) <= HOUSE_ANCHOR_JITTER + 1 for a in (0, 1))
                        for m in marks for k in saved['marks'])
        else:
            # No castle to compare with: a scrolling camera swallows the move,
            # so the marker must stand where the last press sends it.
            expect = saved.get('expect') or marker
            still = all(abs(marker[a] - expect[a]) <= HOUSE_ANCHOR_JITTER + 2 for a in (0, 1))
        if still:
            return [saved['at'][a] + HOUSE_OWN_CELL_DELTA[a] - marker[a] for a in (0, 1)], saved['basis']
        state.pop('house_anchor', None)     # the camera scrolled: read again
        saved = None
    matched = _house_roof_delta(screen, mem, frame)
    if matched is not None and matched[0][0] >= HOUSE_CLEAR_DX:
        delta, basis = matched
        at = [marker[a] - delta[a] for a in (0, 1)]
        agreed = (isinstance(saved, dict)
                  and all(abs(saved['at'][a] - at[a]) <= HOUSE_ANCHOR_JITTER for a in (0, 1)))
        # Two matching reads: the first may still be scrolling after the Y jump.
        state['house_anchor'] = {'at': at, 'basis': basis, 'settled': agreed,
                                 'expect': list(marker),
                                 'marks': _field_landmarks(frame, at)}
        state['alignment_unread'] = 0 if agreed else state.get('alignment_unread', 0)
        if agreed:
            return _own_cell_error(screen, mem, frame, state)
    reads = state.get('alignment_unread', 0)
    if type(reads) is not int or not 0 <= reads < 3 * (HOUSE_ANCHOR_CLEAR_MOVES + 1):
        return None, None
    state['alignment_unread'] = reads + 1
    if reads % 3 == 2 and reads // 3 < HOUSE_ANCHOR_CLEAR_MOVES:
        # The marker may be covering the hut: step to its right and look again.
        state.pop('house_anchor', None)
        return [HOUSE_ALIGN_CELL, 0], 'clear_of_house'
    return None, 'reading'


def _defer_unsafe_house_route(mem):
    problem = _house_route_problem(mem)
    if problem is None:
        return False
    reason, blocked = problem
    state = house_state(mem)
    # A serialized/partially prepared movement intent is not an issued trip.
    # Close through the existing bounded cancel path and retain the broken egg
    # observation; _finish applies the normal field-scan cooldown.
    state.pop('departure_pending', None)
    _record(mem, 'route_deferred', source=state.get('source'),
            observed_metric={'blocked_castles': blocked,
                             'target': HOUSE_TARGET.get(mem.get('chapter')),
                             'clearance_view_pixels': HOUSE_ROUTE_CLEARANCE},
            reason=reason)
    _goal_note(mem, state, 'deferred', state.get('general'))
    _exit(mem, reason, diagnostic_code='route_unverified')
    return True


def _next_general(mem):
    from ... import hanjuku_chart as chart
    from ..os_layer.world import _owned
    from ..strategy.economy import WAGE_SPEND_HOLD
    state = house_state(mem)
    queued = list(state.get('pending') or [])
    if goals.EGG_REPAIR_DISABLED or not egg_repair_chapter_allowed(mem.get('chapter')):
        if queued:
            _record(mem, 'repair_skipped_disabled' if goals.EGG_REPAIR_DISABLED else 'repair_skipped_chapter',
                    observed_metric={'generals': queued, 'chapter': mem.get('chapter')},
                    reason=('卵修理シーケンスが停止中のため派遣対象から外す' if goals.EGG_REPAIR_DISABLED else
                            '第9章では家への経路が障害物まみれで時間がかかるため卵修理へ派遣しない'))
        state['pending'] = []
        _phase(state, 'close')
        return
    repairable = [name for name in queued
                  if not egg_memory.broken_unrepairable_one_shot(mem, name)]
    skipped = [name for name in queued if name not in repairable]
    if skipped:
        _record(mem, 'repair_skipped_unrepairable', general=skipped[0],
                observed_metric={'generals': skipped},
                reason='拾得した使い切り卵の破損は修理できないため派遣対象から外す')
    pending = [name for name in repairable if strong_egg_repair_allowed_general(name)]
    ineligible = [name for name in repairable if name not in pending]
    if ineligible:
        _record(mem, 'repair_skipped_ineligible', general=ineligible[0],
                observed_metric={'generals': ineligible},
                reason='退却許可級の強い卵持ち将軍ではないため卵修理へ派遣しない')
    state['pending'] = pending
    if not pending:
        _phase(state, 'close')
        return
    if not affordable_gift(mem.get('gold'), WAGE_SPEND_HOLD):
        # Without this record an unaffordable trip closes silently and the
        # owner sees "the general never entered the house" with no evidence
        # (g530 2026-10-01 09:20:30: ゼウス broken, gold≈18-31 < 80).
        _record(mem, 'general_deferred',
                observed_metric={'gold': mem.get('gold'), 'pending': list(pending),
                                 'need': min(cost for _, cost in GIFTS) + WAGE_SPEND_HOLD},
                reason='所持金では破損卵の修理費（家の贈り物）を賄えないため派遣せず保留（次スキャンで再判定）')
        for pending_name in pending:
            _goal_note(mem, state, 'deferred', pending_name)
        _phase(state, 'close')
        return
    name = pending.pop(0)
    info = (mem.get('house_eggs') or {}).get(name) or {}
    state.update(general=name, pending=pending, source=None, purchased=False, purchase=None,
                 returning=False)
    state.pop('return_goal', None)
    state.pop('sole_defender', None)
    state.pop('pick_scan', None)
    # Re-routing a marching army was measured not to reach the house: the
    # 2026-10-01 06:48 dispatch re-aimed ヴィーナス while en_route, and she
    # instead charged キカンドン at 07:08 instead of the house. Wait for her
    # arrival instead of spending the session on a destination the game
    # ignores; the next scan retries her.
    marching = next((s for s in _sorties(mem).values()
                     if s.get('general') == name
                     and s.get('status') in ('en_route', 'launched_unconfirmed')
                     and not _castle_status_after_sortie(info, s, mem)), None)
    if marching:
        _record(mem, 'general_deferred',
                observed_metric={'status': marching.get('status'),
                                 'target': marching.get('target')},
                reason='行軍中の将軍はいどう先を到着まで確定できないため派遣を保留')
        _goal_note(mem, state, 'deferred', name)
        _next_general(mem)
        return
    if info.get('location') == 'castle':
        owned = _owned(mem) & chart.castles(mem['chapter']).keys()
        known = [c for c in sorted(owned) if name in (_world(mem).get('garrison') or {}).get(c, [])]
        state['castles'] = known + [c for c in sorted(owned) if c not in known]
        _phase(state, 'find_castle')
    else:
        _phase(state, 'find_field')


def _month_count(screen, mem, state, frame):
    """Monthly roster count: names from the list and scroll only (Issue #2367).

    The monthly check needs the number of resident generals, not their HP,
    egg type, remaining uses or location. Every visible name on each fresh
    page is merged into this scan; no status screen is opened. A page shorter
    than the native eight rows ends the list on screen, a wrapped cursor proves
    a full walk and the native scroll-end frame proves the last page. An
    unproven end leaves ``complete`` false and the existing retry cap applies.
    """
    from ..os_layer.commands import pad
    from ..os_layer.readers import _canonical_general
    names = roster(screen)
    if names is None or screen.selected not in names:
        return []
    selected = screen.selected
    if not state.get('seen'):
        state['roster_first_general'] = selected if selected == 'どうし' and screen.hand[1] == 33 else None
        state['singleton_first_page'] = _singleton_page(screen, frame)
    for name in names:
        # g1097 2026-11-02: one row read ポセイトン, and that spelling alone left
        # every monthly scan incomplete. page() still refuses the misread page,
        # so the general only counts once a clean page has shown the real name.
        name = _canonical_general(name)
        if name not in state.get('seen', []):
            state.setdefault('seen', []).append(name)
    if _roster_scroll_end(screen, frame):
        state['roster_end_observed'] = True
        _phase(state, 'leave_roster')
        return [pad('b')]
    if (len(state['seen']) >= 2 and state.get('month_moved')
            and selected == state['seen'][0]):
        state['roster_wrapped'] = True
        _phase(state, 'leave_roster')
        return [pad('b')]
    if len(names) < receipts.VISIBLE_NAME_ROWS:
        state['roster_end_observed'] = True
        _phase(state, 'leave_roster')
        return [pad('b')]
    state['selected'] = selected
    state['month_moved'] = True
    _phase(state, 'roster_advance')
    return [pad('down')]


def _nearest_visible_target(targets, names, selected):
    """Issue #3194 (12): read a target already on screen before walking away.

    ``targets`` keeps registration order, which carries no urgency. The head
    stays first when it is visible (or nothing else is), so the oldest target
    is never starved: every read removes one target and the list is finite.
    Otherwise the visible target with the fewest cursor steps goes first.
    """
    head = targets[0]
    if head in names:
        return head
    visible = [t for t in targets if t in names]
    if not visible or selected not in names:
        return head
    here = names.index(selected)
    return min(visible, key=lambda t: abs(names.index(t) - here))


def _month_count_advance(screen, mem, state, frame):
    """Follow a list scroll without opening any general's status screen."""
    from ..os_layer.commands import pad
    names = roster(screen)
    if names is None or screen.selected not in names:
        state['month_advance_observations'] = 0
        return []
    if screen.selected != state.get('selected'):
        state.pop('month_advance_observations', None)
        _phase(state, 'roster')
        return []
    observations = int(state.get('month_advance_observations') or 0) + 1
    state['month_advance_observations'] = observations
    if observations >= 2:
        # A stalled cursor is not proof of the list end: the native
        # continuation page g749-11428 shows a full eight-row page whose
        # Down has not moved yet. Only a wrap, a short page or the native
        # scroll-end frame proves the end. Leave incomplete otherwise.
        _record(mem, 'month_roster_end_unproven',
                observed_metric={'generals': list(state.get('seen') or []),
                                 'observations': observations,
                                 'selected': screen.selected,
                                 'last_visible': names[-1]},
                reason='月次の一覧でスクロール端の証拠を得られないため、読めた名前だけを残して未完了で終了')
        _phase(state, 'leave_roster')
        return [pad('b')]
    return [pad('down')]


def _camp_recall_first(mem, frame):
    """The roster-first monthly sequence, not a map interrupt, owns returns."""
    # Keep this historical helper for compatibility. The roster scan
    # schedules named recall tasks, so a visible tent cannot steal a survey.
    return False


def _resume_completed_survey(screen, mem, frame, scope, field_count, field_tick):
    from ..os_layer.commands import pad
    from ..os_layer.readers import STATUS_NAMES
    from ..os_layer.world import _owned
    from ..strategy.economy import _recruit_shortage
    survey = receipts.reusable_survey(mem)
    if survey is None:
        return False, None
    if (screen.kind != 'map' or mem.get('chapter') not in HOUSE_VIEW
            or _plan_region(mem).get('active')
            or any(owned_value(mem, k) for k in ('y_jump', 'month_sub', 'battle')) or any(_flow(mem).get(k) for k in ('recall', 'sortie_attempt'))):
        return True, None
    dirty = receipts.recheck_targets(mem)
    pending = [name for name, info in survey['statuses'].items()
               if info.get('broken') is True and 'egg' not in survey.get('dirty', {}).get(name, [])
               and not goals.EGG_REPAIR_DISABLED
               and egg_repair_chapter_allowed(mem.get('chapter'))
               and strong_egg_repair_allowed_general(name)
               and not egg_memory.broken_unrepairable_one_shot(mem, name)]
    missing_incomes = ([c for c in sorted(_owned(mem))
                        if receipts.economics(mem, [STATUS_NAMES.get(c, c)]) is None]
                       if _recruit_shortage(mem) and not mem.get('recruit_payroll_pending') else [])
    missing = list(dict.fromkeys([*missing_incomes, *_unseen_castle_sources(mem)]))
    if not dirty and not pending and not missing:
        return True, None  # returning to the field is not a status change
    goal_due = goals.repair_dispatch_due(mem)
    recent = int(mem.get('tick') or 0) - int(field_tick) < SCAN_INTERVAL
    if field_count >= (2 + GOAL_FIELD_EXTRA if goal_due else 2) or (recent and not goal_due):
        return True, None
    if _camp_recall_first(mem, frame):
        return True, None
    if goal_due and (field_count >= 2 or recent):
        _record(mem, 'goal_dispatch',
                observed_metric={'goals': [goals._summary(g) for g in goals.pending(mem, 'repair')],
                                 'field_count': field_count, 'since_field_tick': int(mem.get('tick') or 0) - int(field_tick)},
                reason='延期されていた卵修理を、出撃・月一の無い空き時間に台帳から再開する')
    state = set_house_state(mem, {'phase': 'open_roster' if dirty else 'income_next' if missing else 'close',
        'chapter': mem['chapter'], 'roster_month': scope[1], 'month_scan': False,
        'age': 0, 'total': 0, 'seen': [], 'pending': pending, 'from_survey': True,
        'status_targets': dirty, 'income_castles': missing, 'income_failures': []})
    mem['recruit_field_scan_attempts']['count'] = field_count + 1
    _record(mem, 'survey_reused', observed_metric={'status_targets': dirty,
            'broken': pending, 'missing_incomes': missing_incomes,
            'unseen_castles': [c for c in missing if c not in missing_incomes]},
            reason='同月・同ランで読めた本人の情報を引き継ぎ、変化した本人や未読の城収入・一覧未出現の城だけ確認する')
    for _name in survey['statuses']:
        if _name not in dirty:
            _tally(mem, 'cache_hit', _name)
    if dirty:
        return True, [pad('x')]
    if not missing:
        _next_general(mem)
    return True, []


def _retry_target_current(mem):
    state = house_state(mem)
    name = state.get('general')
    info = (mem.get('house_eggs') or {}).get(name) or {}
    observed, now = info.get('observed_tick'), mem.get('tick')
    return (isinstance(name, str) and name and UNKNOWN not in name
            and isinstance(mem.get('month'), str) and bool(mem['month'])
            and mem.get('chapter') in HOUSE_VIEW
            and info.get('general') == name and info.get('broken') is True
            and info.get('location') == 'castle' and info.get('location_observed') is True
            and _repair_hp_ready(info) and not state.get('month_scan')
            and state.get('chapter') == info.get('observed_chapter') == mem.get('chapter')
            and state.get('roster_month') == info.get('month') == mem.get('month')
            and type(observed) is int and type(now) is int and 0 <= observed <= now
            and not goals.EGG_REPAIR_DISABLED and egg_repair_chapter_allowed(mem.get('chapter'))
            and strong_egg_repair_allowed_general(name)
            and not any(state.get(k) for k in ('purchase', 'purchased', 'returning', 'departure_pending'))
            and not egg_memory.broken_unrepairable_one_shot(mem, name))


def _retry_interrupted_repair(mem):
    state = house_state(mem)
    retries = state.get('interruption_retries', 0)
    if (state['phase'] not in PRE_DISPATCH_PHASES or not _retry_target_current(mem)
            or type(retries) is not int or not 0 <= retries < INTERRUPTION_RETRIES
            or state.get('total', 0) >= SESSION_LIMIT):
        return False
    prior = state['phase']
    _phase(state, 'repair_recheck', interruption_retries=retries + 1)
    state.pop('sole_defender', None)
    _record(mem, 'interruption_retry', observed_metric={
        'phase': prior, 'retry': retries + 1, 'limit': INTERRUPTION_RETRIES,
        'total': state.get('total')},
        reason='出撃前の修理が割り込まれたため、マップ復帰後に城・本人・卵・HPを再確認する')
    return True


def _level_given_up(mem):
    """A page that keeps failing must not cost a visit every month."""
    missed = mem.get('hanjuku_level_unread') or {}
    return (missed.get('chapter') == mem.get('chapter')
            and int(missed.get('count') or 0) >= LEVEL_UNREAD_LIMIT)


def _level_due(mem):
    """This month's country-status level page has not been read yet."""
    seen = mem.get('hanjuku_level_seen') or {}
    return (seen.get('scope') != [mem.get('chapter'), mem.get('month')]
            and not _level_given_up(mem))


def _level_change_signature(mem, income=None):
    """The facts that can change the country level page.

    Castle ownership and verified construction both change the income/level
    input; the measured income row is the direct receipt.  Comparing these
    before opening page 2 avoids a duplicate deep scan in a quiet month.
    """
    from ..os_layer.world import _owned
    if income is None:
        row = mem.get('country_income')
        income = row.get('income') if isinstance(row, dict) else None
    built = _world(mem).get('chikujou_verified') or []
    return {'chapter': mem.get('chapter'),
            'owned': sorted(c for c in _owned(mem) if isinstance(c, str)),
            'built': sorted(c for c in built if isinstance(c, str)),
            'income': income}


def _unchanged_level_scan(mem, income):
    seen = mem.get('hanjuku_level_seen') or {}
    baseline = seen.get('baseline')
    return (type(income) is int and isinstance(baseline, dict)
            and baseline == _level_change_signature(mem, income))


def _status_row_value(screen, label, *, unit=False):
    """Digits printed after ``label`` on the same status-page row.

    ``unit`` keeps a generic label ("しょうぐん"/"へいし") from matching a
    price or menu row: the digit must be followed by a counter (めい/にん/人).
    """
    for line in screen.lines:
        # ``known`` deletes unknown tiles.  For a numeric receipt that lossy
        # form is dangerous: 「32にん」 with an unrecognized tens tile becomes
        # 「2にん」 and looks like an exact count.  Preserve unknown cells and
        # fail closed whenever one occurs between the label and the digits;
        # an unknown unit cell likewise fails the explicit counter check.
        joined = line.text.replace(' ', '')
        idx = joined.find(label)
        if idx < 0:
            continue
        rest = joined[idx + len(label):]
        m = re.search(r'(\d+)', rest)
        if (not m or UNKNOWN in rest[:m.start()]
                or rest[m.end():m.end() + 1] == UNKNOWN):
            continue
        if unit and rest[m.end():m.end() + 1] not in ('め', 'に', '人'):
            continue
        return int(m.group(1))
    return None


# The country-status headcount rows were measured on the 1st page as
# 「しょうぐん Nにん」/「へいし Nにん」 (v511, live frame 22:57:08). The long
# forms below are kept for older/newer wordings, and the generic fallbacks
# require a counter so a 商人 price or a menu row is never a headcount.
GENERAL_COUNT_LABELS = ('しょうぐんにんすう', 'しょうぐんにんずう', 'しょうぐんすう',
                        'しょうぐんのかず', 'しょうぐんのすう', 'そうしょうぐんすう')
SOLDIER_COUNT_LABELS = ('へいしにんすう', 'へいしにんずう', 'へいしすう', 'へいしのかず',
                        'へいしのにんずう', 'そうへいしすう')


def _country_status_counts(screen):
    """This page's general/soldier totals, or (None, None) when unread.

    Only a page that shows the page-1 economy rows is a count source; the
    second page (半熟レベル) and the menu help line are never used.
    """
    text = screen.text.replace(' ', '')
    # そうちんぎん is the country page-1 marker. The castle status page also
    # prints しゅうにゅう and 「しょうぐん Nめい」, so income alone must never
    # authorize a headcount read (a misrouted castle page would write 0).
    if 'そうちんぎん' not in text:
        return None, None
    def first(labels, generic):
        for label in labels:
            value = _status_row_value(screen, label)
            if value is not None:
                return value
        return _status_row_value(screen, generic, unit=True)
    return first(GENERAL_COUNT_LABELS, 'しょうぐん'), first(SOLDIER_COUNT_LABELS, 'へいし')


def _country_status_level(screen):
    """Second country-status page: たまご count, 半熟レベル, 半熟値, next level.

    The page is identified by both level labels; a lone ``はんじゅくち`` also
    appears in the あ・た・し♥ event wording and must not pass here.
    """
    text = screen.text.replace(' ', '')
    if 'はんじゅくレベル' not in text or 'つぎのレベル' not in text:
        return None
    return {'level': _status_row_value(screen, 'はんじゅくレベル'),
            'value': _status_row_value(screen, 'はんじゅくち'),
            'needed': _status_row_value(screen, 'つぎのレベル')}


# Issue #3194 (18): phase hops that need no new screen. The hop only re-labels
# state after a roster frame was already read, so the next handler may run on
# that same frame instead of waiting a whole observation period (1.5 s).
INPUT_FREE_HOPS = {('roster_next', 'roster'), ('roster_advance', 'roster')}
MAX_INPUT_FREE_HOPS = 2
# Safety net for the roster walk. The hop only re-labels a frame that was
# already read, so it must never be the only thing an observation does: a run
# of observations that issues no pad is not progress. (Correction 2026-11-05:
# the 192 hop records of that morning were the normal walk -- every one of
# them sent ``down`` -- not a no-input spin; the guard stays as a bound on the
# case the log cannot rule out, and it has not fired live.) Only the roster
# walk is counted: other phases wait on a map screen by design (open_roster
# retries at age 3/6, travel), so a long wait there is not a spin.
HOUSE_IDLE_LIMIT = 10


def _corridor_march(mem) -> bool:
    """Chapter 9 before its boss: no egg survey, castle check or repair trip.

    Owner 2026-11-11: 月次の将軍チェックもとばしていいんじゃないか. g1163
    16:18-16:43 and 17:09-17:31: the roster survey, castle checks and repair
    dispatch owned the map for ~45 minutes while no sortie left. The monthly
    country status stays: the month menu's recruit decision reads its counts.
    """
    from ..strategy import corridor
    return corridor.mechanical(mem)


def step(screen, mem, frame):
    """Run one observation; follow input-free phase hops on the same frame.

    A hop is followed only when the handler returned ``[]`` (no pad issued) and
    moved along ``INPUT_FREE_HOPS``. Any pad, ``None`` (release to another
    owner) or ended flow stops the chain, so no input follows another input
    inside one observation and the hop count is bounded.

    Consecutive observations that issue no pad are counted as well: a menu that
    never accepts input is left (``house_idle_escape``) instead of spinning.
    """
    state = house_state(mem)
    # Do not import/evaluate the chapter-9 predicate for unrelated chapters or
    # when the house flow does not own a boss-deferable phase. Apart from
    # avoiding needless work, this keeps the normal policy facade's chart
    # rebinding contract intact (docich#5170 CI regression).
    if (isinstance(state, dict) and mem.get('chapter') == 9
            and state.get('phase') in HOUSE_BOSS_DEFER_PHASES):
        from .boss_pursuit import wave_active
        from .recall import boss_phase
        # docich#5170 (owner 2026-11-23): the whole boss phase (every road castle
        # ours, the moving boss the only target) must be free for the boss sortie.
        # Waiting for an active wave left the monthly roster scan owning the field
        # for the entire phase (live: 600 s / 4250 observations, zero battles).
        boss_phase_now = boss_phase(mem)
        if (boss_phase_now
                or (wave_active(mem) and isinstance(mem.get('boss_cell'), dict))):
            # The house's egg/roster walk owns the map for dozens of observations
            # while the boss waves camp (live g1288 2026-11-20 09:2x: five waves,
            # house roster_next, no pursuit). Leave the scan; the next month/reason
            # re-arms it after the waves settle.
            clear_house_state(mem)
            _record(mem, 'scan_deferred_for_boss',
                    observed_metric={'phase': state.get('phase'),
                                     'roster_month': state.get('roster_month'),
                                     'boss_phase': boss_phase_now},
                    reason=('ボス戦の段階（全街道城が自軍）のため卵・名簿スキャンを保留し、'
                            'フィールドをボス追撃へ明け渡す' if boss_phase_now else
                            'ボス波が飛んでいるため卵・名簿スキャンを保留し、フィールドをボス追撃へ明け渡す'))
            return None
    actions = _step_chain(screen, mem, frame)
    state = house_state(mem)
    if state is None:
        return actions
    if actions != [] or screen.kind != 'text' or state.get('phase') not in HOUSE_IDLE_PHASES:
        state.pop('idle_observations', None)
        state.pop('idle_phases', None)
        return actions
    idle = int(state.get('idle_observations') or 0) + 1
    state['idle_observations'] = idle
    phases = list(state.get('idle_phases') or [])
    if not phases or phases[-1] != state.get('phase'):
        phases.append(state.get('phase'))
        del phases[:-4]
        state['idle_phases'] = phases
    if idle < HOUSE_IDLE_LIMIT:
        return actions
    from ..os_layer.commands import pad
    _record(mem, 'idle_escape',
            observed_metric={'observations': idle, 'phases': phases,
                             'screen': screen.kind, 'seen': len(state.get('seen') or [])},
            reason='入力の無い観測が続き月内メニューが進まないため、名簿を閉じて通常の判断へ戻す')
    state.pop('idle_observations', None)
    state.pop('idle_phases', None)
    _phase(state, 'leave_roster')
    return [pad('b')]


def _step_chain(screen, mem, frame):
    """``step`` body: one handler run plus the bounded input-free hops."""
    for _ in range(MAX_INPUT_FREE_HOPS + 1):
        before = (house_state(mem) or {}).get('phase')
        current_state = house_state(mem)
        actions = _step_once(screen, mem, frame)
        after_state = house_state(mem)
        if (actions != [] or after_state is None or after_state is not current_state
                or (before, after_state.get('phase')) not in INPUT_FREE_HOPS):
            return actions
        _tally(mem, 'input_free_hop')
        _record(mem, 'input_free_hop', observed_metric={'from': before, 'to': after_state['phase']},
                reason='入力を伴わない内部遷移を同じ観測内で進め、観測周期の消費を省く')
    return actions


# The minister's line drawn over the monthly menu after メインメニュー is chosen
# (measured live g1506 4-9, 2026-12-06 08:50; it takes one A).
MAIN_MENU_NOTICE = 'ステータスやじかんのながれなどメインのメニューにうつりますぞ!'


def _main_menu_handoff(screen, mem):
    """Keep the frames between choosing メインメニュー and its arrival.

    Releasing them let month_step start the free army count on the survey's own
    way out; the main menu then read as a foreign owner and the whole month's
    refill was cancelled (1 soldier left, 95G unspent). Any other foreground
    text is still the monthly policy's (None).
    """
    from ..os_layer.readers import _month_dialog_body
    from .month import _month_text_advance
    body = _month_dialog_body(screen)
    if not MAIN_MENU_NOTICE.startswith(body) and 'メインのメニューにうつりますぞ' not in body:
        return None
    if 'メインのメニューにうつりますぞ' not in body:
        return []  # blank or still being typed
    return _month_text_advance(screen, mem, 'メインメニュー') or []


def _step_once(screen, mem, frame):
    """Actions, or None to let battle/month/ordinary map policy run.

    A repair owns only its bounded menu transaction. Battles and monthly
    events retain their existing handlers; a changed chapter drops its route.
    """
    from ..os_layer.commands import menu_to, pad
    from ..os_layer.readers import STATUS_NAMES, month_menu_ready
    from ..os_layer.world import _owned
    from ..strategy.economy import _egg_recovery_targets, _recruit_shortage, _recruit_sufficient
    state = house_state(mem)
    if state and screen.kind == 'name_entry':
        _finish(mem)
        return None  # let the caller initialize the new game immediately
    if state and _flow(mem).get('recall'):
        if travels_beside_recall(mem):
            if gift_prices(screen) is None and _house_visitor(screen) != state.get('general'):
                return None
            # The arrival is on screen: the game left the recall's menus. The
            # camp is found again once the repair is over, at no cost to the
            # monthly task's retries. This look's own call answers the arrival.
            from .recall import yield_to_house_arrival
            yield_to_house_arrival(mem)
            _record(mem, 'recall_yielded', reason='派遣した将軍が家へ着いたため、別の将軍の帰還操作より到着の応対を先にする')
            return None
        else:
            _record(mem, 'aborted', reason='既存の緊急帰還を優先し、卵修理の移動を中断')
            # A recall of the traveller itself means it camped off the house.
            _finish(mem, missed=_recalled_general(mem) == state.get('general'))
            return None
    if state and screen.kind == 'yes_no':
        # docich#7661: no phase of the scan or repair transaction produces a
        # yes/no prompt itself — the owned kinds are menus, rosters, status
        # panels, sortie_confirm and the gift list. A yes/no here is a foreign
        # monthly event; the phase machine only answers its own kinds and used
        # to hold the prompt with zero input forever. Release it to yes_no_step
        # (the owner of those decisions); the phase state survives and resumes
        # once the event is dismissed.
        key = (screen.text or '')[-40:]
        if state.get('yes_no_ceded') != key:
            state['yes_no_ceded'] = key
            _record(mem, 'yes_no_ceded', screen=screen.kind,
                    observed_metric={'phase': state.get('phase')},
                    reason='家・修理の取引に無関係な選択イベントが前面に出たため、回答は yes_no の担当へ委ねる')
        return None
    if state:
        state.pop('yes_no_ceded', None)
    if state is None:
        tick = int(mem.get('tick') or 0)
        scope = [mem.get('chapter'), mem.get('month')]
        field_count, legacy_monthly = _field_budget(mem, scope)
        monthly = month_menu_ready(screen) and not _flow(mem).get('month_sub')
        if not monthly and _corridor_march(mem):
            return None
        # owner 2026-11-27 (#5702): 出撃の開始から発射確認までの間は、家来一覧や
        # 状態確認の探索より発射確認を優先する（メニューを開くとマップの▲が見えない）。
        launch_step = active_sortie_launch_priority(mem)
        if launch_step and not monthly:
            _record(mem, 'deferred_sortie',
                    observed_metric={'step': launch_step},
                    reason='出撃の開始から発射確認までのため、家来・状態の探索を見送る')
            return None
        # An explicit month-end inspection now owns returns and repairs.
        # Once it finishes, field surveys must not steal the next map plan.
        if (not monthly and (_flow(mem).get('post_month_status_last') or {}).get('scope') == scope):
            return None
        if monthly:
            if mem.get('battle') or _flow(mem).get('recall'):
                return None
            from .month import army_count_owned
            shop = mem.get('shop') or {}
            if (army_count_owned(mem)
                    or (shop.get('key') == mem.get('month')
                        and (shop.get('soldier_receipt') or {}).get('status') == 'pending')):
                # Issue #2366 (g809 5-7/6-2): the survey took the menu to
                # メインメニュー mid-inspection; the inspection read that as
                # another owner and dropped the month's refill. The count
                # check and an unsettled refill finish first (both bounded).
                return None
            # 国のステータスで当月の人数を読めるため、月一の将軍一覧は巡回しない。
            # One visit reads page 1 (income/wages/counts) and page 2 (level);
            # the bounded retry stays only for a visit that could not read
            # the page, never for a successful page-1 read (v511).
            counts_current = all(receipts.country_count(mem, kind) is not None
                                 for kind in ('generals', 'soldiers'))
            if counts_current and not _level_due(mem):
                return None
            shop = mem.get('shop') or {}
            if shop.get('key') == mem.get('month') and shop.get('recruit') in ('opened', 'done', 'unverified'):
                # Never steal a paid transaction. Missing monthly counts take
                # priority over the next purchase; once both are known only
                # the deferred level trigger needs another visit.
                if (shop.get('recruit') == 'opened'
                        or counts_current and not shop.get('level_scan_wait')):
                    return None
            from ..strategy.economy import _batch_active
            if (counts_current and _batch_active(shop)
                    and shop.get('recruit') in ('pending', 'check')):
                return None  # never interrupt a multi-recruit batch
            known_roster = receipts.fresh(mem)
            if (counts_current and shop.get('key') == mem.get('month')
                    and shop.get('recruit') in ('pending', 'check')
                    and known_roster is not None and known_roster.get('complete') is True
                    and not shop.get('level_scan_wait')):
                # The headcount is already measured by a complete current
                # roster; do not steal the pending paid recruit's input.
                # The existing bounded post-shopping level/status gate runs
                # after the recruitment transaction ends.
                return None
            if (counts_current and _egg_recovery_targets(mem)
                    and shop.get('egg') not in ('done', 'skipped', 'not_needed', 'unverified')):
                return None  # preserve recovery priority over free status
            attempts = mem.get('recruit_month_scan_attempts') or {}
            if attempts.get('scope') == scope and attempts.get('count', 0) >= 2:
                return None  # bounded even when the status page cannot be read
            move = menu_to(screen, 'メインメニュー')
            # Even an unread row starts a bounded free inspection. Releasing
            # it to month_step here could let a paid command precede the count.
            mem['recruit_month_scan_attempts'] = {
                'scope': scope,
                'count': (attempts.get('count', 0) if attempts.get('scope') == scope else 0) + 1}
        field = mem.get('house_field_scan') or {}
        field_done = field.get('scope') == scope
        # Legacy house_scan_* may be the last monthly check. Its source is
        # ambiguous when monthly attempts exist, so it cannot block the
        # remaining bounded field observation. A new field receipt can.
        field_tick = (field.get('tick', 0) if field_done else
                      0 if legacy_monthly else mem.get('house_scan_tick', 0))
        field_month = (scope[1] if field_done else
                       None if legacy_monthly else mem.get('house_scan_month'))
        if not monthly:
            carry = receipts.carry_forward(mem)
            if carry is not None:
                for _name in carry['carried']:
                    _tally(mem, 'carried_rows')
                    _tally(mem, 'cache_hit', _name)
                for _name in carry['reopen']:
                    # Not a cache_miss here: the open that follows already
                    # records it, so mirroring would count one need twice.
                    _tally(mem, 'reopened_rows')
                _record(mem, 'survey_carried', observed_metric=carry,
                        reason='前月に健康で城に居た将軍と章またぎ待ちの行を引き継ぎ、残りの本人だけ開き直す(月境界の持ち越し)')
            reused, actions = _resume_completed_survey(screen, mem, frame, scope, field_count, field_tick)
            if reused:
                return actions
        # Monthly roster/status reads return to the monthly menu and never
        # dispatch a repair trip. Only the field route needs a measured house.
        goal_due = goals.repair_dispatch_due(mem)
        field_cap = 2 + (GOAL_FIELD_EXTRA if goal_due else 0)
        recent = tick - int(field_tick) < SCAN_INTERVAL
        bypassed = (goal_due and not monthly
                    and (field_count >= 2 or recent or field_month == mem.get('month')))
        if ((screen.kind != 'map' and not monthly)
                # g1067 08:40: a chapterless checkpoint restore reached the
                # monthly menu; the scan's chapter scope raised KeyError on
                # every observation and the bot sent no input.
                or mem.get('chapter') is None
                or (not monthly and mem.get('chapter') not in HOUSE_VIEW)
                or (not monthly and (_plan_region(mem).get('active')
                                    or any(owned_value(mem, k) for k in ('y_jump', 'month_sub', 'battle')) or any(_flow(mem).get(k) for k in ('recall', 'sortie_attempt'))))
                or (not monthly and not goal_due and recent)
                or (not monthly and field_count >= field_cap)
                or (not monthly and field_month == mem.get('month') and not mem.get('recruit_roster_recheck')
                    and not goal_due)
                or (not monthly and receipts.surveyed(mem) and not _survey_work(mem)
                    and not mem.get('recruit_roster_recheck'))
                or (not monthly and _camp_recall_first(mem, frame))):
            return None
        if bypassed:
            _record(mem, 'goal_dispatch',
                    observed_metric={'goals': [goals._summary(g) for g in goals.pending(mem, 'repair')],
                                     'field_count': field_count, 'field_cap': field_cap,
                                     'since_field_tick': tick - int(field_tick)},
                    reason='延期されていた卵修理を、出撃・月一の無い空き時間に台帳から再開する')
        state = set_house_state(mem, {'phase': ('month_open' if monthly and move != 'here' else 'open_roster'),
                                'age': 0, 'total': 0,
                                'chapter': mem['chapter'], 'seen': [], 'pending': [], 'month_scan': monthly})
        if monthly:
            state['level_only'] = True  # status only; no roster receipt or walk
        else:
            mem['recruit_field_scan_attempts']['count'] = field_count + 1
            receipts.begin(mem, state)
            # Mark this month's field scan when it starts, not only when it
            # finishes: a scan that never completes otherwise re-opens on
            # every map frame and starves the sortie plan (g1190 2026-11-19
            # run 3: scan_started every month, order_start 0, 0 captures to
            # 59-x — #4613). A failed scan keeps its monthly slot; the next
            # month starts a fresh one.
            mem['house_field_scan'] = {'scope': scope, 'tick': int(mem.get('tick') or 0)}
        _record(mem, 'scan_started', reason=('月一の国ステータスで将軍数・兵士数・半熟レベルを確認'
                                          if monthly else '実一覧で将軍の卵状態を確認'))
        return ([pad('a')] if move == 'here' else [move] if move else []) if monthly else [pad('x')]
    if state.get('chapter') != mem.get('chapter'):
        _finish(mem, missed=False)
        return None
    if (not state.get('month_scan') and _corridor_march(mem)
            and state.get('phase') not in ('close', 'leave_roster')):
        return _exit(mem, '第9話の機械出撃中は卵修理・将軍の巡回をしないため、開いている画面を閉じる',
                     diagnostic_code='corridor_march')
    # A month rollover ends the previous month's roster visit. Keeping its
    # close step on the new month's menu owned the screen with no input until
    # the run hit screen_stalled (g1107 46-8->46-9, 2026-11-04 01:11).
    roster_month = state.get('roster_month')
    if (roster_month is not None and roster_month != mem.get('month')
            and state.get('phase') == 'close'):
        # Only the dead close step owns the new month's menu with no input.
        # Income/roster/level phases keep their own month-boundary handling.
        _record(mem, 'month_changed', observed_metric={
            'state_month': roster_month, 'month': mem.get('month'),
            'phase': state.get('phase')},
            reason='月が変わったため前月の名簿巡回の終了処理を打ち切り、月一フローへ画面を返す')
        _finish(mem)
        return None
    if state.get('from_survey') and receipts.reusable_survey(mem) is None:
        if state.get('phase') == 'close':
            # g684 2-11 15:49:04-15:50+: already closed, this check re-ran
            # _exit every observation, held [] and swallowed a duel yes/no
            # (「ごあいてねがえぬか?」). Release the screen to its owner.
            _finish(mem)
            return None
        return _exit(mem, '完了確認の月・ラン・名簿が無効になったため部分再確認を中断')
    phase = state['phase']
    if state.get('month_scan') and phase == 'month_open' and screen.kind == 'main_menu':
        # The information menu was already open on this frame (no navigation
        # was needed from the month menu); continue with its しょうぐん row.
        _phase(state, 'open_roster')
        phase = 'open_roster'
    # The monthly main-menu survey returns to the same monthly menu, never
    # starts a repair trip, and gives the ordinary spending policy the next
    # observation. Delayed pre-open monthly frames do not start another flow.
    if state.get('month_scan') and screen.kind == 'month_menu':
        if not month_menu_ready(screen):
            # A foreground quantity/confirmation/recruitment panel belongs to
            # the monthly transaction policy, not the background roster route.
            # Only a tracked transaction may pause the scan budget. Losing a
            # hand without such an owner is a failed observation, not an
            # unbounded suspension of this month's roster survey.
            if not _flow(mem).get('month_sub'):
                if phase == 'close':
                    _finish(mem)
                    return None
                state['age'] += 1
                state['total'] += 1
                if state['age'] >= STEP_LIMIT or state['total'] >= SESSION_LIMIT:
                    _exit(mem, '月初の前面を読み取れないため募集確認を有限に終了',
                          limit='step' if state['age'] >= STEP_LIMIT else 'session')
                elif phase == 'open_roster':
                    return _main_menu_handoff(screen, mem)
            return None
        if phase in ('level_status', 'leave_status'):
            # The country-status visit returned to the monthly row; reopen
            # the information menu and resume at the roster row.
            state['phase'] = phase = 'month_open'
            _record(mem, 'status_page_returned',
                    reason='国のステータス画面から月初メニューへ戻ったため情報メニューへの移動を再開')
        if phase == 'open_roster' and isinstance(menu_to(screen, 'メインメニュー'), dict):
            # v134 could label its recovery A as a successful menu selection.
            # Resume from the observed monthly row, preserving the scan budget.
            state['phase'] = phase = 'month_open'
            _record(mem, 'month_menu_reobserved',
                    reason='情報画面への遷移を確認できないため現在の選択行から移動を再開')
        if phase in ('leave_roster', 'close'):
            if phase == 'leave_roster' and not state.get('level_only'):
                complete = receipts.complete(mem, state)
                _tally(mem, 'roster_complete' if complete else 'roster_incomplete')
                _record(mem, 'month_scan_complete', observed_metric={'roster_complete': complete,
                        'generals': state['seen'], 'observations': state.get('total')},
                        reason='当月の実一覧を確認して月初メニューへ戻る')
                if complete:
                    # Owner 2026-11-03: 月一メニューを開いた直後の1回だけ名簿を
                    # 読み、その月は再スキャンしない。読み取った名簿は既存の
                    # receipt/house_eggs に保持され、当月の判断と表示に使う。
                    mem['month_roster_scan'] = {'scope': [mem.get('chapter'), mem.get('month')],
                                                 'tick': int(mem.get('tick') or 0)}
            _finish(mem)
            return []
        if phase == 'month_open':
            state['age'] += 1
            if state['age'] >= STEP_LIMIT:
                return _exit(mem, '月初の情報メニューへ移動できないため募集確認を有限に保留', limit='step')
            actions = _choose(screen, 'メインメニュー', mem=mem)
            if _confirm_sent(actions):
                _phase(state, 'open_roster')
            return actions
        if phase == 'open_roster':
            state['age'] += 1
            if state['age'] >= STEP_LIMIT:
                return _exit(mem, '月初メニューから情報画面を開けないため募集確認を有限に保留', limit='step')
            return []
    if ('roster_month' in state and state['roster_month'] != mem.get('month')
            and (phase in ('roster', 'status', 'roster_next', 'roster_advance')
                 or phase.startswith('income_'))):
        state['roster_invalidated'] = True
        return _exit(mem, '月が変わったため一覧の同一scanを破棄して次の再観測へ戻る')
    receipts.page(mem, roster(screen))
    owns_observation = (bool(mem.get('battle')) or bool(_flow(mem).get('month_sub'))
                        or screen.kind in BATTLE_FOREGROUND_KINDS)
    if not owns_observation:
        state['total'] += 1
    if mem.get('battle') and screen.kind == 'map':
        return []  # battle_end needs two map observations; do not start an unrelated sortie between them
    # Repair must never consume unrelated battle commands or monthly menus.
    if (mem.get('battle') or screen.kind in BATTLE_FOREGROUND_KINDS
            or screen.kind in {'month_menu', 'shop_quantity', 'shop_quantity_prompt', 'shop_exit_confirm', 'discharge_menu'}
            or _flow(mem).get('month_sub')):
        if phase not in ('travel', 'close', 'repair_recheck'):
            state['interrupted'] = True
        return None
    if state.pop('interrupted', False):
        if _retry_interrupted_repair(mem):
            return []
        return _exit(mem, '割り込みでメニューの同一性を失ったため修理操作を中断')
    state['age'] += 1
    if state['total'] > SESSION_LIMIT:
        if phase == 'close':
            _record(mem, 'aborted', reason='閉じる操作も上限に達したため入力を解放')
            _finish(mem)
            return None
        return _exit(mem, '卵修理の共通セッション観測上限に達したため入力を中止',
                     limit='session')
    phase_limit = TRAVEL_LIMIT if phase == 'travel' else STEP_LIMIT
    if state['age'] > phase_limit:
        if phase == 'close':
            _record(mem, 'aborted', reason='閉じる操作も上限に達したため入力を解放')
            _finish(mem)
            return None
        limit = 'travel' if phase == 'travel' else 'step'
        return _exit(mem, '卵修理の観測回数上限に達したため入力を中止', limit=limit)
    if phase == 'repair_recheck':
        if not _retry_target_current(mem):
            return _exit(mem, '修理対象の月・本人・卵状態が変わったため再試行しない')
        if screen.kind == 'map':
            name = state['general']
            state['pending'] = [name, *(n for n in state.get('pending') or [] if n != name)]
            _next_general(mem)  # rebuild owned castles; verify the resident before committing
            return []
        if screen.kind in {'world_map', 'castle_menu', 'general_list', 'card_select', 'sortie_confirm'}:
            return [pad('y' if screen.kind == 'world_map' else 'b')]
        return None  # unrelated dialogue keeps its ordinary handler
    if phase == 'close':
        if screen.kind == 'map':
            _finish(mem)
            return []
        return [pad('y' if screen.kind == 'world_map' else 'b')]
    if phase == 'open_roster':
        if screen.kind == 'map' and state['age'] in (3, 6):
            _record(mem, 'roster_open_retry', observed_metric={'age': state['age']},
                    reason='既知のマップへ戻ったままのため、将軍一覧を開くXを有限回再試行')
            return [pad('x')]
        if screen.kind == 'main_menu' and screen.hand:
            if state.get('level_only'):
                if not state.get('level_checked'):
                    # Issue #3011: the country-status page carries this
                    # month's hanjuku level; read it before leaving.
                    actions = _choose(screen, 'ステータス')
                    if _confirm_sent(actions):
                        state['level_checked'] = True
                        _phase(state, 'level_status')
                    return actions
                from ..os_layer.roster import country_count
                if (country_count(mem, 'generals') is None
                        and int(state.get('count_retry') or 0) < COUNT_RETRY_LIMIT):
                    # 半熟レベルの頁へ直接開いた等で1頁目の将軍数を拾えないまま
                    # ではないか、同じ訪問でステータスを開き直して読む。
                    actions = _choose(screen, 'ステータス')
                    if _confirm_sent(actions):
                        state['count_retry'] = int(state.get('count_retry') or 0) + 1
                        state['counts_unread_logged'] = False
                        _phase(state, 'level_status')
                        _record(mem, 'country_count_reopen',
                                reason='半熟レベルは読めたが1頁目の将軍数が未読のため、同じ訪問でステータスを開き直す')
                    return actions
                _phase(state, 'leave_roster')
                return [pad('b')]
            # Status reading is free. Repair dispatch still checks funds in
            # _next_general; never keep a stale egg state just because we are poor.
            actions = _choose(screen, 'しょうぐん')
            if _confirm_sent(actions):
                state['roster_opened'] = True
                _phase(state, 'roster')
            return actions
        return []
    if phase == 'level_status':
        # The first country-status page carries しゅうにゅう/そうちんぎん and
        # the national headcounts. Only that visible page is a count source;
        # the menu help line ("わがくにのじょうたいを…") and the level page are
        # not. Missing rows stay unknown and never fall back to old totals.
        page1 = 'そうちんぎん' in screen.text.replace(' ', '')
        if page1:
            # Do not receipt the first frame of a page.  If the page is
            # observed while being drawn, collapsing the row can make a
            # partially present two-digit count look exact.  The rows are
            # static once drawn, so require two identical observations of
            # just the receipt rows before trusting them.  A flickering page
            # advances without a numeric receipt rather than waiting forever.
            labels = ('しゅうにゅう', 'そうちんぎん', 'しょうぐん', 'へいし')
            # Store JSON-native lists so the comparison still matches after
            # hanjuku_bot.json round-trips mem between observations.
            fingerprint = [[line.y, line.text] for line in screen.lines
                           if any(label in line.text for label in labels)]
            if state.get('country_page1_fingerprint') != fingerprint:
                state['country_page1_fingerprint'] = fingerprint
                waits = int(state.get('country_page1_waits') or 0) + 1
                state['country_page1_waits'] = waits
                if waits < COUNTRY_PAGE1_SETTLE_LIMIT:
                    return []
                state.pop('country_page1_fingerprint', None)
                state.pop('country_page1_waits', None)
                _record(mem, 'country_status_counts_unstable',
                        observed_metric={'rows': [line.text[:40] for line in screen.lines][:12]},
                        reason='国ステータス1頁目の人数行が安定しないため、誤った人数を receipt にせず次頁へ進む')
                return [pad('a')]
            state.pop('country_page1_fingerprint', None)
            state.pop('country_page1_waits', None)
            from ..os_layer.roster import run_identity
            scope = [mem.get('chapter'), mem.get('month')]
            generals, soldiers = _country_status_counts(screen)
            if type(generals) is int and 0 <= generals <= 32:
                mem['country_general_count'] = {
                    'scope': scope, 'identity': run_identity(mem.get('_run_identity')),
                    'tick': int(mem.get('tick') or 0), 'count': generals, 'joined': []}
                _record(mem, 'country_general_count_observed',
                        observed_metric={'generals': generals},
                        reason='国ステータスで観測した実人数を募集判断に使用')
                from ..strategy.economy import _reset_unstarted_recruit_plan
                _reset_unstarted_recruit_plan(mem)
            if type(soldiers) is int and 0 <= soldiers <= 99999:
                mem['country_soldier_count'] = {
                    'scope': scope, 'identity': run_identity(mem.get('_run_identity')),
                    'tick': int(mem.get('tick') or 0), 'count': soldiers}
                from ..strategy.economy import _soldier_count_scope
                soldier_scope = _soldier_count_scope(mem, screen.header)
                if soldier_scope is not None:
                    mem['soldiers_seen'] = soldiers
                    mem['soldiers_seen_scope'] = soldier_scope
                    mem['soldiers_seen_key'] = soldier_scope[-1]
                _record(mem, 'country_soldier_count_observed',
                        observed_metric={'soldiers': soldiers},
                        reason='国ステータスで兵士数を確認し当月の補充判断に使用')
            if (generals is None or soldiers is None) and not state.get('counts_unread_logged'):
                # Evidence for the next policy step: the exact page-1 rows,
                # bounded and text-only, recorded once per visit.
                state['counts_unread_logged'] = True
                _record(mem, 'country_status_counts_unread',
                        observed_metric={'rows': [line.text[:40] for line in screen.lines][:12],
                                         'generals': generals, 'soldiers': soldiers},
                        reason='国ステータス1頁目は読めたが人数行を特定できないため、次回の行文言確認用に記録する')
        # Page 1 of the country status carries しゅうにゅう / そうちんぎん;
        # page 2 carries the hanjuku level/value. Keep the total income and
        # total wages as last observations for the status card; only a
        # readable country page rewrites them (owner 2026-11-04). A castle
        # status page has しゅうにゅう but no そうちんぎん and is not this page.
        income = _status_row_value(screen, 'しゅうにゅう') if page1 else None
        if type(income) is int and 0 <= income <= 99999:
            mem['country_income'] = {'scope': [mem.get('chapter'), mem.get('month')],
                                     'tick': int(mem.get('tick') or 0), 'income': income}
        wages = _status_row_value(screen, 'そうちんぎん') if page1 else None
        if type(wages) is int and 0 <= wages <= 99999:
            mem['country_wages'] = {'scope': [mem.get('chapter'), mem.get('month')],
                                    'tick': int(mem.get('tick') or 0), 'wages': wages}
        if page1 and _unchanged_level_scan(mem, income):
            # The first page is the monthly receipt for counts/income.  When
            # it matches the baseline measured with the last level page and
            # neither ownership nor verified construction changed, page 2 has
            # no new evidence: settle the monthly due and close here.
            prior = mem.get('hanjuku_level_seen') or {}
            mem['hanjuku_level_seen'] = {
                'scope': [mem.get('chapter'), mem.get('month')],
                'tick': int(mem.get('tick') or 0),
                'baseline': prior.get('baseline'), 'reused': True}
            _record(mem, 'hanjuku_level_scan_reused', screen=screen.kind,
                    observed_metric={'income': income,
                                     'owned': len((_level_change_signature(mem, income) or {}).get('owned') or ())},
                    reason='城の増減・増築・収入に変化がないため国ステータス2頁目の重複確認を省略する')
            _phase(state, 'leave_status')
            return [pad('b')]
        read = _country_status_level(screen)
        if isinstance(read, dict) and type(read['level']) is int:
            scope = [mem.get('chapter'), mem.get('month')]
            mem['hanjuku_level'] = read['level']
            mem['hanjuku_value'] = read.get('value')
            mem['hanjuku_level_seen'] = {'scope': scope, 'tick': int(mem.get('tick') or 0),
                                         'baseline': _level_change_signature(mem)}
            mem.pop('hanjuku_level_unread', None)
            _record(mem, 'hanjuku_level_observed', screen=screen.kind,
                    observed_metric={'level': read['level'], 'value': read.get('value'),
                                     'needed': read.get('needed')},
                    reason='国のステータス2頁目から当月の半熟レベルと半熟値を読んだ（#3011の閾値判定に使用）')
            _phase(state, 'leave_status')
            return [pad('b')]
        if isinstance(read, dict) or not re.search(r'しゅうにゅう|そうちんぎん', screen.text):
            # Page 2 without a readable level row, or an unrecognised frame:
            # wait boundedly instead of pressing past the evidence.
            state['level_waits'] = int(state.get('level_waits') or 0) + 1
            if state['level_waits'] >= LEVEL_STATUS_WAIT:
                _record(mem, 'hanjuku_level_unread', screen=screen.kind,
                        observed_metric={'text': screen.text[-60:]},
                        reason='半熟レベルの頁を読み取れないため今回の確認を終える')
                missed = mem.get('hanjuku_level_unread') or {}
                count = (int(missed.get('count') or 0) + 1
                         if missed.get('chapter') == mem.get('chapter') else 1)
                mem['hanjuku_level_unread'] = {'chapter': mem.get('chapter'), 'count': count}
                _phase(state, 'leave_status')
                return [pad('b')]
            # g1097 2026-11-02 (7 of 7 months): the menu opens on its greeting,
            # and an A there only brings up the row's help line. The page opens
            # on the next A, which this wait never sent.
            if ('じょうたいをみる' in screen.text.replace(' ', '')
                    and state['level_waits'] % LEVEL_REPRESS_EVERY == 0
                    and _choose(screen, 'ステータス') == [pad('a')]):
                return [pad('a')]
            return []
        return [pad('a')]   # country status page 1: advance to the level page
    if phase == 'leave_status':
        if screen.kind == 'main_menu' and screen.hand:
            _phase(state, 'open_roster')
            return []
        return [pad('b')]
    if phase == 'roster':
        if state.get('month_scan'):
            return _month_count(screen, mem, state, frame)
        names = roster(screen)
        if names is None:
            return []
        selected = screen.selected
        if selected not in names:
            return []
        if state.get('from_survey'):
            targets = state.get('status_targets') or []
            # Issue #3194 (05/16): another screen (battle panel, camp status)
            # may have read a target since this walk began. recheck_targets()
            # is the live "still needs a read" set, so a satisfied target is
            # dropped instead of opening a status screen that adds nothing.
            satisfied = [t for t in targets if t not in set(receipts.recheck_targets(mem))]
            if satisfied:
                targets[:] = [t for t in targets if t not in satisfied]
                _tally(mem, 'target_satisfied_elsewhere')
                for _name in satisfied:
                    _tally(mem, 'cache_hit', _name)
                _record(mem, 'target_satisfied_elsewhere', observed_metric={'generals': satisfied},
                        reason='別の画面で本人の状態を読み終えたため、この部分再確認から外して詳細を開き直さない')
            if not targets:
                _phase(state, 'leave_roster')
                return [pad('b')]
            if not state.get('walk_names'):
                state['walk_from_top'] = selected == 'どうし' and screen.hand[1] == 33
            walked = state.setdefault('walk_names', [])
            walked.extend(n for n in names if n not in walked)
            target = _nearest_visible_target(targets, names, selected)
            if target not in names:
                if target in walked:
                    return [pad('up')]  # passed on the way to a lower target
                if (state.get('walk_from_top')
                        and (len(names) < receipts.VISIBLE_NAME_ROWS
                             or _roster_scroll_end(screen, frame))
                        and receipts.forget_defeated(mem, target)):
                    targets.remove(target)
                    _record(mem, 'roster_defeated_gone', observed_metric={'general': target},
                            reason='一覧を端まで読んでも敗北した将軍が居ないため、この本人だけ名簿から外す')
                    return []
                return [pad('down')]  # the existing step budget bounds this search
            actions = _choose(screen, target, confirm=False)
            if _confirm_sent(actions):
                state['selected'] = target
                _capture_selection_marker(state, mem, frame, target)
                _phase(state, 'status', status_reads=0)
            elif actions:
                from ..os_layer.commands import roster_list_batch
                actions = roster_list_batch(screen, target) or actions
            return actions
        if not state['seen'] and state.get('roster_opened'):
            state['singleton_first_page'] = _singleton_page(screen, frame)
            state['roster_first_general'] = selected if selected == 'どうし' and screen.hand[1] == 33 else None
        if selected in state['seen'] or len(state['seen']) >= ROSTER_LIMIT:
            state['roster_wrapped'] = (len(state['seen']) >= 2 and selected == state['seen'][0]
                                       and len(state['seen']) <= ROSTER_LIMIT)
            _phase(state, 'leave_roster')
            return [pad('b')]
        state['selected'] = selected
        _capture_selection_marker(state, mem, frame, selected)
        _phase(state, 'status', status_reads=0)
        return [pad('a')]
    if phase == 'status':
        info = _observe_status(screen, mem)
        if not info or info['general'] != state.get('selected'):
            reads = int(state.get('status_reads') or 0) + 1
            state['status_reads'] = reads
            if reads >= STATUS_READ_LIMIT:
                # The orphan close now yields this page to us, so an unreadable
                # or wrong general must still end in a real B (one observation,
                # not a STEP_LIMIT of no-input holds with the panel held open).
                _record(mem, 'status_unreadable',
                        observed_metric={'reads': reads, 'limit': STATUS_READ_LIMIT,
                                         'selected': state.get('selected'),
                                         'screen': screen.kind},
                        reason='一覧から開いた本人ステータスを読めないため卵修理の観察を有限に終了')
                _exit(mem, '本人ステータスを読めないまま観察上限に達したため入力を止める')
                return [pad('b')]
            return []
        state.pop('status_reads', None)
        name = info['general']
        _tally_open_once(mem, state, 'partial' if state.get('from_survey') else 'full', info)
        receipts.wage(mem, info)
        state['seen'].append(name)
        if (info['broken'] and info.get('location') == 'castle'
                and info.get('location_observed') is True and name not in state['pending']
                and not goals.EGG_REPAIR_DISABLED
                and egg_repair_chapter_allowed(mem.get('chapter'))
                and strong_egg_repair_allowed_general(name)
                and not egg_memory.broken_unrepairable_one_shot(mem, name)):
            state['pending'].append(name)
        if state.get('from_survey') and name in state['status_targets']:
            state['status_targets'].remove(name)
        _phase(state, 'roster_next')
        return [pad('b')]
    if phase == 'roster_next':
        if roster(screen) is None:
            return []
        if state.get('from_survey'):
            _phase(state, 'roster')
            return []
        _phase(state, 'roster_advance')
        return [pad('down')]
    if phase == 'roster_advance':
        if state.get('month_scan'):
            return _month_count_advance(screen, mem, state, frame)
        names = roster(screen)
        if names is None:
            state['roster_end_observations'] = 0
            return []
        if screen.selected != state['selected']:
            state['roster_end_observations'] = 0
            state.pop('singleton_first_page', None)
            _phase(state, 'roster')
            return []
        end = (state.get('roster_first_general') == 'どうし'
               and state.get('seen', [])[:1] == ['どうし']
               and set(names) <= set(state['seen'])
               and _roster_scroll_end(screen, frame))
        state['roster_end_observations'] = state.get('roster_end_observations', 0) + 1 if end else 0
        if state['age'] >= 6 and state['roster_end_observations'] >= 3:
            state['roster_end_observed'] = True
            _phase(state, 'leave_roster')
            return [pad('b')]
        single = (state.get('singleton_first_page') and state['seen'] == ['どうし']
                  and _singleton_page(screen, frame))
        state['singleton_observations'] = state.get('singleton_observations', 0) + 1 if single else 0
        if state['age'] >= 6 and state['singleton_observations'] >= 3:
            state['roster_wrapped'] = True
            state['singleton_complete'] = True
            _phase(state, 'leave_roster')
            return [pad('b')]
        if state['age'] in (3, 6):
            return [pad('down')]
        if state['age'] >= 9:
            # The unchanged cursor alone proves nothing; complete() accepts it
            # only when every listed name was read on a page ending on screen.
            state['roster_wrapped'] = False
            _phase(state, 'leave_roster')
            return [pad('b')]
        return []
    if phase == 'leave_roster':
        if screen.kind == 'map':
            complete = (receipts.completed_survey(mem) is not None if state.get('from_survey')
                        else receipts.complete(mem, state))
            _tally(mem, 'roster_complete' if complete else 'roster_incomplete')
            _record(mem, 'scan_complete', observed_metric={'generals': list(state['seen']), 'broken': list(state['pending']),
                                                         'roster_complete': complete,
                                                         'observations': state.get('total')},
                    reason='一覧で確認した将軍の卵状態から修理対象を決定')
            # Reuse measured castle navigation/status paths to acquire only
            # missing incomes. No sortie or paid action is part of this survey.
            targets = [n for n in (state.get('castle_targets') or []) if isinstance(n, str) and n]
            if complete and targets:
                overflow = targets[CASTLE_CHECK_QUEUE_LIMIT:]
                targets = targets[:CASTLE_CHECK_QUEUE_LIMIT]
                state['castle_queue'] = targets
                state['castle_targets'] = []
                if overflow:
                    _record(mem, 'castle_check_deferred', observed_metric={'deferred': overflow},
                            reason='未確定の在城将軍が上限を超えたため、当月は上限まで確認し残りは次月の状態確認に委ねる')
                state['age'] = 0
                _phase(state, 'castle_check_next')
                _record(mem, 'castle_check_started', observed_metric={'generals': targets},
                        reason='選択マークで城名を確定できなかった在城将軍を、SELECTから城ステータスで確認する')
                return []
            if complete and (_recruit_shortage(mem) or _unseen_castle_sources(mem)):
                owned = sorted(_owned(mem))
                missing_incomes = [c for c in owned
                                   if receipts.economics(mem, [STATUS_NAMES.get(c, c)]) is None]
                missing = list(dict.fromkeys(
                    [*missing_incomes, *_unseen_castle_sources(mem)]))
                if missing and not mem.get('recruit_payroll_pending'):
                    _phase(state, 'income_next', income_castles=missing, income_failures=[])
                    return []
            _next_general(mem)
            return []
        return [pad('b')]
    if phase.startswith('castle_check_'):
        return _castle_check_step(screen, mem, frame)
    if phase.startswith('income_'):
        return _income_step(screen, mem, frame)
    if phase == 'month_open' and not isinstance(state.get('general'), str):
        # A monthly scan has no actor until the roster walk starts. A month
        # event (concert / バカンス / dialogue) can draw over the monthly menu
        # between the navigation press and the menu itself; the repair
        # fallback then read state['general'] and raised KeyError on every
        # observation, so the bot held the event forever (local g2001-ch9
        # 2026-11-15: repeated bot exit=2 on a concert screen). Release the
        # screen to the ordinary event policy; the scan resumes at the menu.
        if not state.get('month_open_released'):
            state['month_open_released'] = True
            _record(mem, 'month_scan_released', observed_metric={'screen': screen.kind},
                    reason='月一スキャン中に月イベント画面が前面に出たため、通常のイベント処理へ画面を返す')
        return None
    return _repair_step(screen, mem, frame)



CASTLE_CHECK_LIMIT = 10
CASTLE_CHECK_QUEUE_LIMIT = 3


def _castle_check_step(screen, mem, frame):
    """Resolve a castle read from status but not bound by the map marker.

    The owner flow: open the information menu, put the cursor on the named
    general, press SELECT to jump to his map position, open the castle menu,
    choose ステータス, read the castle name and its general list, then close
    back to the field. Only a status that already read しろのなかにいます
    reaches this queue. Nothing is inferred from an unread panel.
    """
    from ..os_layer.commands import menu_to, pad
    from ..os_layer.readers import CASTLE_STATUS, is_camp_menu
    state = house_state(mem)
    phase = state['phase']
    name = state.get('castle_current')
    state['age'] = int(state.get('age') or 0) + 1
    if state['age'] > CASTLE_CHECK_LIMIT:
        if name:
            _record(mem, 'castle_check_unconfirmed', general=name,
                    observed_metric={'phase': phase, 'age': state['age']},
                    reason='SELECTからの城ステータス確認を有限回で終えられないため、この将軍は未確定のまま次へ進む')
        state['age'] = 0
        state.pop('castle_current', None)
        _phase(state, 'castle_check_next')
        return [pad('b')] if screen.kind in ('castle_menu', 'text', 'main_menu', 'general_list') else []
    if phase == 'castle_check_next':
        if state.get('castle_current') is None:
            queue = [n for n in (state.get('castle_queue') or []) if isinstance(n, str) and n]
            if not queue:
                mem['month_status_complete'] = {'scope': [mem.get('chapter'), mem.get('month')],
                                                'tick': int(mem.get('tick') or 0)}
                _record(mem, 'month_status_complete',
                        observed_metric={'castles': list(state.get('castle_checked') or []),
                                         'generals': list(state.get('seen') or [])},
                        reason='将軍の状態確認と在城の確定を終え、通常の計画フェーズへ戻す')
                _next_general(mem)
                return []
            # g1190 98-3: main_menu に残ったまま next が open へ進むと対象を
            # 持たない pick が上限までスクロールを空回りし続けた。対象はどの
            # 画面から来ても必ず pop してから開く。
            state['castle_current'] = queue.pop(0)
            state['castle_queue'] = queue
            state['age'] = 0
        if screen.kind == 'main_menu' and screen.hand:
            _phase(state, 'castle_check_open')
            return []
        if screen.kind != 'map':
            return [pad('b')] if screen.kind in ('castle_menu', 'text', 'main_menu', 'general_list') else []
        _phase(state, 'castle_check_open')
        return [pad('x')]
    if phase == 'castle_check_open':
        if screen.kind != 'main_menu':
            return []
        if not screen.hand:
            return []
        actions = _choose(screen, 'しょうぐん', mem=mem)
        if _confirm_sent(actions):
            _phase(state, 'castle_check_pick')
        return actions
    if phase == 'castle_check_pick':
        names = roster(screen)
        if names is None:
            return []
        if name not in names:
            state['scrolls'] = int(state.get('scrolls') or 0) + 1
            if state['scrolls'] > ROSTER_LIMIT:
                _record(mem, 'castle_check_missing', general=name,
                        reason='SELECT前の一覧で対象将軍を有限回で確認できないため、この将軍の在城は未確定のまま次へ進む')
                state['scrolls'] = 0
                state.pop('castle_current', None)
                _phase(state, 'castle_check_next')
                return [pad('b')]
            return [pad('down')]
        move = menu_to(screen, name)
        if move == 'here':
            state['age'] = 0
            _phase(state, 'castle_check_focus')
            return [pad('select')]
        return [move] if move else []
    if phase == 'castle_check_focus':
        if screen.kind == 'world_map':
            return [pad('y')]
        if screen.kind == 'map':
            _phase(state, 'castle_check_menu')
            return [pad('a')]
        if screen.kind in ('main_menu', 'general_list', 'castle_menu'):
            return [pad('b')]
        return []
    if phase == 'castle_check_menu':
        if screen.kind == 'castle_menu':
            actions = _choose(screen, 'ステータス', mem=mem)
            if _confirm_sent(actions):
                _phase(state, 'castle_check_read')
            return actions
        if screen.kind == 'text' and is_camp_menu(screen):
            # SELECT landed on a tent, not a castle: the status sentence and
            # this menu disagree, so the castle stays unconfirmed.
            _record(mem, 'castle_check_camp', general=name,
                    reason='在城表示の将軍をSELECTした先が野営メニューだったため城名を推定しない')
            state['age'] = 0
            state.pop('castle_current', None)
            _phase(state, 'castle_check_next')
            return [pad('b')]
        if screen.kind == 'map':
            return [pad('a')]
        return []
    if phase == 'castle_check_read':
        match = CASTLE_STATUS.search(screen.text)
        if match is None:
            if screen.kind == 'castle_menu':
                actions = _choose(screen, 'ステータス', mem=mem)
                if actions:
                    return actions
            return []
        from ..strategy.campaign import canonical_castle_name
        castle = canonical_castle_name(mem, match[1])
        count = re.search(r'しょうぐん(\d+)めい', screen.text)
        names = _general_names(_names_at(screen, 144, 95, 159))
        if not count or len(names) != int(count[1]) or any(UNKNOWN in g for g in names):
            _record(mem, 'castle_check_unread', general=name, castle=castle,
                    observed_metric={'count': count[1] if count else None, 'names': names},
                    reason='城ステータスの在城人数・氏名を完全に読めないため一覧を更新せず閉じる')
        else:
            _world(mem).setdefault('garrison', {})[castle] = names
            if name in names:
                queue = list(state.get('castle_queue') or [])
                deferred = list(state.get('castle_targets') or [])
                unchecked = {n for n in [*queue, *deferred] if isinstance(n, str)}
                confirmed = [name]
                confirmed.extend(other for other in names
                                 if other != name and other in unchecked)
                checked = state.setdefault('castle_checked', [])
                for resident in confirmed:
                    _record_castle_location(mem, resident, castle,
                                            {'source': 'castle_status', 'members': names[:8]})
                    if resident not in checked:
                        checked.append(resident)
                extra = set(confirmed[1:])
                if extra:
                    state['castle_queue'] = [n for n in queue if n not in extra]
                    state['castle_targets'] = [n for n in deferred if n not in extra]
                    _record(mem, 'castle_check_co_residents', general=name, castle=castle,
                            observed_metric={'confirmed': confirmed, 'members': names[:8]},
                            reason='同じ城ステータス画面に表示された未確認将軍を一括確定し、重複する城確認を省略する')
            else:
                _record(mem, 'castle_check_absent', general=name, castle=castle,
                        observed_metric={'members': names[:8]},
                        reason='城ステータスの在籍一覧に対象将軍がいないため、在城を確定しない')
        state['age'] = 0
        _phase(state, 'castle_check_close')
        return [pad('b')]
    if phase == 'castle_check_close':
        if screen.kind == 'castle_menu':
            return [pad('b')]
        if screen.kind == 'map':
            state['age'] = 0
            state.pop('castle_current', None)
            _phase(state, 'castle_check_next')
            return []
        if screen.kind in ('text', 'main_menu', 'general_list'):
            return [pad('b')]
        return []
    return None


def _label_key(text):
    return ''.join(unicodedata.normalize('NFKC', text or '').split())


def _unseen_castle_sources(mem):
    """Owned castles whose build-list row never appeared in an exhaustive scan."""
    from ..os_layer.readers import STATUS_NAMES
    from ..os_layer.world import _owned
    ledger = _world(mem).get('chikujou_unseen')
    if not isinstance(ledger, dict) or not ledger:
        return []
    keys = set()
    for key, entry in ledger.items():
        keys.add(_label_key(str(key)))
        if isinstance(entry, dict) and isinstance(entry.get('castle'), str):
            keys.add(_label_key(entry['castle']))
    return [castle for castle in sorted(_owned(mem))
            if _label_key(STATUS_NAMES.get(castle, castle)) in keys
            or _label_key(castle) in keys]


def _record_castle_panel(mem, castle, screen):
    """Store the level/resident facts a verified castle-status panel exposes."""
    from ..strategy.campaign import canonical_castle_name
    castle = canonical_castle_name(mem, castle)
    observed = False
    count = re.search(r'しょうぐん(\d+)めい', screen.text)
    names = _general_names(_names_at(screen, 144, 95, 159))
    if count and len(names) == int(count[1]) and not any(UNKNOWN in name for name in names):
        _world(mem).setdefault('garrison', {})[castle] = names
        observed = True
    level = re.search(r'レベル\s*(\d+)', screen.text)
    if level:
        _world(mem).setdefault('castle_level', {})[castle] = int(level[1])
        observed = True
    ledger = _world(mem).get('chikujou_unseen')
    if observed and isinstance(ledger, dict):
        from ..os_layer.readers import STATUS_NAMES
        targets = {_label_key(castle), _label_key(STATUS_NAMES.get(castle, castle))}
        for key, entry in list(ledger.items()):
            entry_key = _label_key(str(key))
            entry_name = (_label_key(entry.get('castle'))
                          if isinstance(entry, dict) and isinstance(entry.get('castle'), str) else '')
            if entry_key in targets or entry_name in targets:
                ledger.pop(key, None)


def _income_step(screen, mem, frame):
    from ... import hanjuku_chart as chart
    from ..os_layer.commands import pad
    from ..os_layer.navigation import Y_JUMP_TOL, _align_on_roof
    from ..os_layer.readers import CASTLE_STATUS, STATUS_NAMES, is_camp_menu
    from ..os_layer.world import _owned
    state = house_state(mem)
    phase = state['phase']
    if phase == 'income_next':
        if screen.kind != 'map':
            return [pad('b')]
        queue = state.get('income_castles') or []
        if not queue:
            _record(mem, 'income_survey_finished', observed_metric={
                'failures': state.get('income_failures') or []},
                reason='城ステータスの収入・一覧未出現候補を有限回で確認し通常進行へ戻る')
            _next_general(mem)
            return []
        source = queue.pop(0)
        if source not in _owned(mem) or source not in chart.castles(mem['chapter']):
            state['income_failures'].append(source)
            return []
        state['source'] = source
        _phase(state, 'income_view')
        return [pad('y')]
    if phase == 'income_view':
        return _view_move(screen, mem, frame, _castle_view(mem, state['source']),
                          'income_open', Y_JUMP_TOL)
    if phase == 'income_open':
        if screen.kind == 'map':
            aligned = _align_on_roof(screen, mem, frame, {'own'}, 'HOUSE:income')
            if aligned == 'on':
                receipts.owner(mem, STATUS_NAMES.get(state['source'], state['source']), 'own')
                _phase(state, 'income_verify')
                return [pad('a')]
            return aligned or []
        return []
    if phase == 'income_verify':
        match = CASTLE_STATUS.search(screen.text)
        if match:
            from ..strategy.campaign import canonical_castle_name
            source = canonical_castle_name(mem, state['source'])
            observed_castle = canonical_castle_name(mem, match[1])
            if observed_castle not in (source, STATUS_NAMES.get(source)):
                state['income_failures'].append(source)
            else:
                _record_castle_panel(mem, source, screen)
            _phase(state, 'income_close')
            return [pad('b')]
        if screen.kind == 'castle_menu':
            return _choose(screen, 'ステータス')
        if screen.kind == 'text' and is_camp_menu(screen):
            state['income_failures'].append(state['source'])
            _phase(state, 'income_close')
            return [pad('b')]
        return []
    if phase == 'income_close':
        if screen.kind == 'map':
            _phase(state, 'income_next')
            return []
        return [pad('b')]
    return []


# docich#4894: the castle status panel shows four clean name rows per page
# while 「しょうぐんNめい」 counts every resident. The sortie list pages at the
# same four rows. A full page shorter than the count is truncation, not a
# misread.
CASTLE_STATUS_PAGE_NAMES = 4
GENERAL_LIST_PAGE = 4
CASTLE_PICK_SCAN_PRESSES = 16
CASTLE_PICK_SCAN_STALLS = 3


def _sole_defender_repair_due(mem, name, source):
    """Repair immediately unless this is the hero or last-castle sole defender.

    Issue #2834: owner note (2026-10-11) states broken Venus must be
    prioritized even as sole defender/last castle. See
    https://github.com/azumag/docich/issues/2834 for context.
    A previous-month deferral is not permission to leave the hero
    unprotected, including after a hotload.
    """
    from ..os_layer.world import NAME, VENUS_NAME, _owned
    owned = _owned(mem)
    if name == NAME:
        return False
    if name == VENUS_NAME:
        return source in owned
    return source in owned and len(owned) > 1


def _repair_step(screen, mem, frame):
    from ..os_layer.commands import menu_to, pad
    from ..os_layer.navigation import Y_JUMP_TOL, _align_on_roof
    from ..os_layer.readers import (CASTLE_STATUS, STATUS_NAMES, _current, _empty_sortie_inventory,
                                    _present_generals, is_camp_menu)
    from ..os_layer.world import NAME, VENUS_NAME, _owned
    from ..strategy.economy import WAGE_SPEND_HOLD
    from ..strategy.orders import _garrison_move
    state = house_state(mem)
    phase, name = state['phase'], state['general']
    repair_actor_phases = PREPARE_SORTIE_PHASES | FIELD_HOUSE_PHASES | RETURN_PHASES
    if goals.EGG_REPAIR_DISABLED and phase in repair_actor_phases:
        return _exit(mem, '卵修理シーケンスが停止中のため中断する')
    if not egg_repair_chapter_allowed(mem.get('chapter')) and phase in repair_actor_phases:
        return _exit(mem, '第9章では家への経路が障害物まみれで時間がかかるため卵修理を中断する')
    if (phase in repair_actor_phases and isinstance(name, str)
            and not strong_egg_repair_allowed_general(name)):
        return _exit(mem, '退却許可級の強い卵持ち将軍ではないため卵修理を中断する')
    if (phase in ('castle_kit', 'castle_confirm', 'house_confirm')
            and state.get('sole_defender')):
        from ..os_layer.world import NAME as _HNAME
        if name == _HNAME:
            return _exit(mem, '主人公を修理へ派遣しない')
        if not _sole_defender_repair_due(mem, name, state.get('source')):
            return _exit(mem, '主人公または最後の自軍城の唯一の守将を修理へ派遣しない')
    if phase == 'find_castle':
        if screen.kind != 'map':
            if screen.kind == 'text' and roster(screen) is None:
                return None  # event/dialogue text: the ordinary handler advances it
            return [pad('y' if screen.kind == 'world_map' else 'b')]
        castles = state.get('castles') or []
        if not castles:
            _record(mem, 'general_deferred', reason='修理対象の在城を確認できないため次の将軍へ進む')
            _next_general(mem)
            return []
        state['source'] = castles.pop(0)
        if state['source'] not in _owned(mem):
            return []
        _phase(state, 'castle_view')
        return [pad('y')]
    if phase == 'castle_view':
        # The ring jitters over a flag. Use the existing castle-jump tolerance;
        # roof alignment and the castle's written name still verify the source.
        return _view_move(screen, mem, frame, _castle_view(mem, state['source']), 'castle_open', Y_JUMP_TOL)
    if phase == 'castle_open':
        if screen.kind == 'map':
            aligned = _align_on_roof(screen, mem, frame, {'own'}, 'HOUSE:source')
            if aligned == 'on':
                _phase(state, 'castle_verify')
                return [pad('a')]
            return aligned or []
        return []
    if phase == 'castle_verify':
        match = CASTLE_STATUS.search(screen.text)
        if match:
            from ..strategy.campaign import canonical_castle_name
            source = canonical_castle_name(mem, state['source'])
            observed_castle = canonical_castle_name(mem, match[1])
            if observed_castle not in (source, STATUS_NAMES.get(source)):
                _phase(state, 'find_castle')
                return [pad('b')]
            count = re.search(r'しょうぐん(\d+)めい', screen.text)
            names = _general_names(_names_at(screen, 144, 95, 159))
            total = int(count[1]) if count else None
            complete = total is not None and len(names) == total
            # docich#4894: 「しょうぐんNめい」 is the resident total while the
            # panel's name column fits four rows. A full page shorter than the
            # count is truncation, not a misread; a page that could hold the
            # whole garrison still must match it.
            if (not count or len(names) > total or any(UNKNOWN in g for g in names)
                    or len(names) < min(total, CASTLE_STATUS_PAGE_NAMES)):
                return _exit(mem, '出撃元の在城人数を完全に読めないため派遣しない')
            if complete:
                _world(mem).setdefault('garrison', {})[source] = names
            if name not in names and complete:
                _phase(state, 'find_castle')
            elif total < 2 and not _sole_defender_repair_due(mem, name, source):
                _record(mem, 'general_deferred', reason='主人公または最後の自軍城の唯一の守将を残す')
                _next_general(mem)
            else:
                from ..os_layer.world import VENUS_NAME as _VENUS_NAME
                if name not in names:
                    # The page verified the castle but cannot prove membership;
                    # the sortie list is the complete manifest (docich#4894).
                    _record(mem, 'castle_verify_partial', castle=source,
                            observed_metric={'count': total, 'names': list(names)},
                            reason='城ステータスの氏名列は1頁4名までしか出さないため、対象の在城は出撃一覧で確かめる')
                    state.pop('sole_defender', None)
                elif total < 2:
                    state['sole_defender'] = True
                    if name == _VENUS_NAME:
                        _record(mem, 'repair_sole_defender', castle=source,
                                observed_metric={'month': mem.get('month'), 'owned_castles': len(_owned(mem))},
                                reason='ヴィーナスの卵破損を最優先し、最終城でも修理に向かわせる')
                    else:
                        _record(mem, 'repair_sole_defender', castle=source,
                                observed_metric={'month': mem.get('month'), 'owned_castles': len(_owned(mem))},
                                reason='主人公でも最後の自軍城でもないため、城を空けても卵修復を優先する')
                else:
                    state.pop('sole_defender', None)
                _phase(state, 'castle_sortie')
            return [pad('b')]
        if screen.kind == 'castle_menu':
            return _choose(screen, 'ステータス')
        if screen.kind == 'text' and is_camp_menu(screen):
            _phase(state, 'find_castle')
            return [pad('b')]
        return []
    if phase == 'castle_sortie':
        if screen.kind == 'castle_menu':
            actions = _choose(screen, 'しゅつげき')
            if _confirm_sent(actions):
                _phase(state, 'castle_pick', pick_scan=None)
            return actions
        return []
    if phase == 'castle_pick':
        if screen.kind != 'general_list':
            return []
        present = _present_generals(screen)
        if present is None:
            return []
        if name not in present:
            # docich#4894: a crowded castle pages the sortie list too, so an
            # absent name on the current page is not absence. A short page is
            # the whole list; a full one is walked once, like the carry
            # manifest, before moving on to the next castle.
            scan = state.get('pick_scan')
            if len(present) < GENERAL_LIST_PAGE and not (isinstance(scan, dict) and scan['presses']):
                _phase(state, 'find_castle')
                return [pad('b')]
            cur = _current(screen)
            if not cur or cur[2] not in present:
                return []
            if not isinstance(scan, dict):
                scan = state['pick_scan'] = {'anchor': cur[2], 'last': cur[2], 'names': [],
                                             'presses': 0, 'stalls': 0, 'end': None}
            scan['names'] += [g for g in present if g not in scan['names']]
            if cur[2] != scan['last']:
                scan['last'] = cur[2]
                scan['stalls'] = 0
                if cur[2] == scan['anchor']:
                    scan['end'] = 'wrapped'
            elif scan['presses']:
                scan['stalls'] += 1
                if scan['stalls'] >= CASTLE_PICK_SCAN_STALLS:
                    scan['end'] = 'stalled'
            if not scan['end'] and scan['presses'] >= CASTLE_PICK_SCAN_PRESSES:
                scan['end'] = 'limit'
            if scan['end']:
                _phase(state, 'find_castle')
                return [pad('b')]
            scan['presses'] += 1
            return [pad('down')]
        seen = set(present) | set((state.get('pick_scan') or {}).get('names') or ())
        if ((len(seen) < 2 and not _sole_defender_repair_due(mem, name, state['source']))
                or state['source'] not in _owned(mem)):
            return _exit(mem, '出撃直前の在城・守備条件を満たさないため派遣しない')
        if len(seen) < 2:
            state['sole_defender'] = True
            from ..os_layer.world import _owned as _owned_fn, VENUS_NAME as _VENUS_NAME
            if name == _VENUS_NAME:
                _record(mem, 'repair_sole_defender', castle=state['source'],
                        observed_metric={'month': mem.get('month'), 'owned_castles': len(_owned_fn(mem))},
                        reason='ヴィーナスの卵破損を最優先し、最終城でも修理に向かわせる')
            else:
                _record(mem, 'repair_sole_defender', castle=state['source'],
                        observed_metric={'month': mem.get('month'), 'owned_castles': len(_owned_fn(mem))},
                        reason='主人公でも最後の自軍城でもないため、城を空けても卵修復を優先する')
        else:
            state.pop('sole_defender', None)
        actions = _choose(screen, name, confirm=False)
        if _confirm_sent(actions):
            _phase(state, 'castle_kit')
        return actions
    if phase == 'castle_kit':
        if screen.kind != 'card_select':
            return []
        from ..os_layer.world import NAME as _NAME
        if name == _NAME and state.get('sole_defender'):
            return _exit(mem, '主人公を修理へ派遣しない')
        if state.get('sole_defender') and not _sole_defender_repair_due(mem, name, state.get('source')):
            if name == _NAME:
                return _exit(mem, '主人公を修理へ派遣しない')
            return _exit(mem, '主人公または最後の自軍城の唯一の守将を修理へ派遣しない')
        info = general_status(screen)
        if info is None:
            return []
        _tally_open_once(mem, state, 'dispatch', info)
        if info['general'] != name or not info['broken']:
            return _exit(mem, '出撃画面で対象本人の卵割れを確認できないため派遣しない')
        if egg_memory.broken_unrepairable_one_shot(mem, name):
            return _exit(mem, '拾得した使い切り卵の破損は修理できないため派遣しない')
        if not _repair_hp_ready(info):
            return _exit(mem, '負傷またはHP未確認の将軍を無装備の卵修理へ派遣せず在城で回復を待つ')
        _phase(state, 'castle_confirm')
        return [pad('b')]  # no battle cards are spent on a repair trip
    if phase == 'castle_confirm':
        if screen.kind != 'sortie_confirm':
            return []
        info = general_status(screen)
        if info is not None:
            _tally_open_once(mem, state, 'dispatch', info)
        if (not info or info['general'] != name or not info['broken']
                or not _empty_sortie_inventory(screen, occluded=SORTIE_PANEL_OCCLUDED)):
            return []
        if not _repair_hp_ready(info):
            return _exit(mem, '派遣確定前に全快HPを確認できないため出撃を取り消す')
        if not affordable_gift(mem.get('gold'), WAGE_SPEND_HOLD):
            return _exit(mem, '派遣前に修理資金が不足したため出撃を取り消す')
        if _defer_unsafe_house_route(mem):
            return []
        actions = _choose(screen, 'うむッ!')
        if _confirm_sent(actions):
            _phase(state, 'out_target')
        return actions
    if phase == 'out_target':
        if screen.kind == 'map_target':
            state.pop('target_observation', None)
            state.pop('house_anchor', None)
            _phase(state, 'house_view', alignment_unread=0, alignment_moves=0)
            return [pad('y')]
        return []
    if phase == 'house_view':
        return _view_move(screen, mem, frame, HOUSE_TARGET[mem['chapter']], 'house_confirm')
    if phase == 'house_confirm':
        if screen.kind == 'map_target':
            if _defer_unsafe_house_route(mem):
                return []
            from ..os_layer.world import observed_cursor_cell
            from ..os_layer.navigation import Y_JUMP_OFFSET
            # A on the Y view only proposes a landing. Measure the current
            # field marker before committing this unit's movement; the old
            # integrated cursor / house_view phase cannot authorize that A.
            position = observed_cursor_cell(screen, mem, frame, max_error=2, ambiguity=4)
            offset = Y_JUMP_OFFSET.get(mem.get('chapter'))
            entry = _entry_delta(mem)
            if offset is None or not screen.marker:
                return _entry_exit(mem, '家への実マーカー位置を現在の屋根配置で確認できないため派遣を保留',
                                   'position_unread', entry=entry)
            target = [(HOUSE_TARGET[mem['chapter']][a] - offset[a]) * 8 for a in (0, 1)]
            # A roof/heart anchor matching the entry delta is the strongest
            # evidence: walk the marker onto the house's entry (door) cell
            # one map cell at a time rather than the registered cell, which
            # can sit a tile off on source-derived chapters (docich#4737).
            if (mem.get('chapter') not in HOUSE_ENTRY_VERIFIED
                    and _entry_failures(mem, entry) >= HOUSE_ENTRY_FAILURE_CAP):
                _record(mem, 'entry_retry_blocked', observed_metric={
                    'entry': entry, 'unconfirmed_trips': _entry_failures(mem, entry)},
                    reason='同じ家の着地点への派遣で到着を連続して確認できず、再派遣を中止')
                return _entry_exit(mem, '家の着地点への未確認派遣が続いたため、再計測するまで同じ座標に派遣しない',
                                   'position_unread', entry=entry)
            own_cell = entry == HOUSE_OWN_CELL_DELTA
            matched = None if own_cell else _house_roof_delta(screen, mem, frame, entry)
            if own_cell:
                delta, basis = (_own_cell_error(screen, mem, frame, state)
                                if frame is not None else (None, None))
                if delta is None and basis is not None:
                    return []
                if delta is None:
                    # The charted cell must never stand in for the own cell:
                    # that camped the general beside the house.
                    _record(mem, 'entry_roof_unverified', observed_metric={
                        'entry': entry, 'position': position},
                        reason='家の屋根を特定できず、旧登録座標での代替確定を禁止')
                    return _entry_exit(mem, '家の屋根を識別できないため、補正前の座標には派遣しない',
                                       'position_unread', entry=entry)
                accept = HOUSE_OWN_CELL_ACCEPT
                # Field coordinates of the marker and of the own cell.
                target = [target[a] - HOUSE_ROOF_DELTA[a] + entry[a] for a in (0, 1)]
                position = [target[a] - delta[a] for a in (0, 1)]
            elif matched is not None:
                roof_delta, basis = matched
                err = [entry[a] - roof_delta[a] for a in (0, 1)]
                position = [roof_delta[a] + target[a] - entry[a] for a in (0, 1)]
                delta, accept = err, 4
            elif position is None:
                reads = state.get('alignment_unread', 0)
                if type(reads) is not int or not 0 <= reads < 2:
                    return _entry_exit(mem, '家への実マーカー位置を現在の屋根配置で確認できないため派遣を保留',
                                       'position_unread', entry=entry)
                state['alignment_unread'] = reads + 1
                return []
            else:
                delta = [target[a] - position[a] for a in (0, 1)]
                accept, basis = 2, 'current_two_roof_constellation'
            if any(abs(d) > accept for d in delta):
                moves = state.get('alignment_moves', 0)
                if type(moves) is not int or not 0 <= moves < 8:
                    return _entry_exit(mem, '家への実マーカー位置合わせが有限上限に達したため派遣を保留',
                                       'alignment_limit', entry=entry)
                state['alignment_moves'] = moves + 1
                from ..os_layer.navigation import _diag_actions
                fx = min(HOUSE_ALIGN_CELL, abs(delta[0])) if abs(delta[0]) > accept else 0
                fy = min(HOUSE_ALIGN_CELL, abs(delta[1])) if abs(delta[1]) > accept else 0
                if own_cell and isinstance(state.get('house_anchor'), dict):
                    state['house_anchor']['expect'] = [
                        screen.marker[0] + (fx if delta[0] > 0 else -fx),
                        screen.marker[1] + (fy if delta[1] > 0 else -fy)]
                # One cell per press toward the door cell: a longer hold can
                # overshoot the one-cell doorway (docich#4737).
                return _diag_actions('right' if delta[0] > 0 else 'left', fx,
                                     'down' if delta[1] > 0 else 'up', fy)
            state['target_observation'] = {'position': position, 'target': target,
                                           'entry': list(entry), 'basis': basis,
                                           'tick': mem.get('tick')}
            _phase(state, 'travel', departure_pending=True)
            _record(mem, 'dispatch_requested', source=state.get('source'),
                    observed_metric={'view': HOUSE_TARGET[mem['chapter']], 'field_position': position,
                                     'field_target': target, 'basis': basis},
                    reason='卵が壊れた本人をあたしの家へ派遣する入力を確定')
            return [pad('a')]
        return []
    if phase in ('find_field', 'field_roster_open', 'field_pick', 'field_open', 'field_status', 'field_read', 'unit_move'):
        return _field_step(screen, mem, frame)
    if phase == 'travel':
        # Checked before the map early-return: an arrival toast can be drawn
        # over the field map (parse keeps kind 'map' while the free cursor is
        # visible), where the old `return []` left it unanswered forever and
        # the trip starved to its travel limit instead of entering the house.
        discovery = _house_visitor(screen)
        if discovery and discovery != name:
            return _exit(mem, '家を訪れた将軍が派遣対象と異なるため購入しない')
        if screen.kind == 'map':
            if state.pop('departure_pending', False):
                # The garrison update is reserved for the arrival
                # observation below: leaving the map only proves the unit
                # started moving, not that it reached the house (W4
                # reroute, issuecomment-6645962702).
                for sortie in _sorties(mem).values():
                    if sortie.get('general') == name and sortie.get('status') in ('en_route', 'launched_unconfirmed'):
                        transition_sortie_status(sortie, SortieStatus.REDIRECTED_HOUSE,
                                             reason='house_departure_redirect', strict=True)
                tick = int(mem.get('tick') or 0)
                note_station_left(mem, name)
                _world(mem).setdefault('sorties', {})[f'HOUSE_OUT:{tick}'] = {
                    'general': name, 'source': state.get('source'),
                    'target': None, 'status': SortieStatus.EN_ROUTE, 'purpose': 'house', 'tick': tick}
                _record(mem, 'departed', reason='移動先選択からフィールドへ戻ったことを確認')
                return []
            if discovery:
                return [pad('a')]  # dismiss the house-visit toast; prices arrive next
            return []
        prices = gift_prices(screen)
        if prices:
            # The gift list proves actual arrival, even if a later purchase or
            # return step aborts. Never miscount such a visit as a bad entry.
            for sortie in _sorties(mem).values():
                if (sortie.get('general') == name and sortie.get('purpose') == 'house'
                        and sortie.get('status') in ('en_route', 'launched_unconfirmed')):
                    transition_sortie_status(sortie, SortieStatus.ARRIVED_HOUSE,
                                     reason='house_arrival_observed', strict=True)
            entry_key = _entry_failure_key(mem, (state.get('target_observation') or {}).get('entry'))
            if entry_key:
                (mem.get('house_entry_failures') or {}).pop(entry_key, None)
            # Observed arrival: the prices panel only exists inside the
            # house, so this is where the dispatch actually landed. The
            # garrison fact moves here from the old departure-time write.
            _garrison_move(mem, name, source=state.get('source'))
            # docich#4737: pair the success with the chapter's entry-failure
            # count, so the retry rate behind each house_egg_seen is legible.
            _record(mem, 'arrival_seen', screen=screen.kind,
                    observed_metric={'prices': prices, 'gold': (screen.header or {}).get('gold'),
                                     'entry_retries': _entry_ledger_count(mem, 'house_entry_failed')},
                    reason='家の贈り物一覧と価格を実画面で確認')
            gold = (screen.header or {}).get('gold')
            gift = affordable_gift(gold, WAGE_SPEND_HOLD)
            if not gift:
                _record(mem, 'purchase_skipped', reason='到着時の所持金では破損卵の修理費（実費）を支払えないため購入しない')
                _phase(state, 'decline')
                return []
            state['purchase'] = {'item': gift[0], 'cost': gift[1], 'gold_before': gold,
                                 'month': mem.get('month')}
            _phase(state, 'buy')
            return []
        if screen.kind == 'text' and any(s in screen.text for s in ('あたし', 'たまご', 'かって')):
            return [pad('a')]
        return None
    if phase == 'buy':
        if not gift_prices(screen):
            return []
        buy = state['purchase']
        gold = (screen.header or {}).get('gold')
        if type(gold) is not int or gold < buy['cost'] + WAGE_SPEND_HOLD:
            return _exit(mem, '購入直前の所持金を確認できないため購入しない')
        move = menu_to(screen, buy['item'], exact=False)
        if move == 'here':
            buy['gold_before'] = gold
            _phase(state, 'receipt')
            _record(mem, 'purchase_requested', observed_metric=dict(buy),
                    reason='実表示の価格と所持金を確認して贈り物を一度だけ選択')
            return [pad('a')]
        return [move] if move else []
    if phase == 'receipt':
        buy = state['purchase']
        gold = (screen.header or {}).get('gold')
        if type(gold) is int and gold == buy['gold_before'] - buy['cost'] and mem.get('month') == buy['month']:
            buy['gold_after'] = gold
        if 'おかねがたりません' in screen.text:
            return _exit(mem, '所持金不足の実表示を確認したため購入失敗として扱う')
        if screen.kind == 'map':
            _phase(state, 'verify_open')
            return [pad('x')]
        if gift_prices(screen):
            return []  # the old list may persist during a fade; never buy twice
        if screen.kind == 'text':
            return [pad('a')]
        return None
    if phase == 'decline':
        gold = (screen.header or {}).get('gold')
        if gift_prices(screen) and type(gold) is int and gold < 200:
            # This forced gift list ignores B. An unaffordable choice closes
            # it with the measured おかねがたりません message, without spending.
            move = menu_to(screen, 'スカーフ', exact=False)
            if move == 'here':
                _phase(state, 'decline_done')
                return [pad('a')]
            return [move] if move else []
        return []
    if phase == 'decline_done':
        if screen.kind == 'map':
            _phase(state, 'find_field', returning=True)
            return []
        if screen.kind == 'text':
            return [pad('a')]
        return []
    if phase == 'verify_open':
        if screen.kind == 'main_menu' and screen.hand:
            actions = _choose(screen, 'しょうぐん')
            if _confirm_sent(actions):
                _phase(state, 'verify_pick', scrolls=0)
            return actions
        return []
    if phase == 'verify_pick':
        names = roster(screen)
        if names is None:
            return []
        if name in names:
            actions = _choose(screen, name, confirm=False)
            if _confirm_sent(actions):
                _phase(state, 'verify_status')
            return actions
        if state['scrolls'] >= ROSTER_LIMIT:
            return _exit(mem, '購入後の本人を一覧で確認できないため成功扱いしない')
        state['scrolls'] += 1
        state['age'] = 0
        return [pad('down')]
    if phase == 'verify_status':
        info = general_status(screen)
        if not info or info['general'] != name:
            return []
        _tally_open_once(mem, state, 'verify', info)
        buy = state['purchase']
        gold = (screen.header or {}).get('gold')
        if type(gold) is int and gold == buy['gold_before'] - buy['cost'] and mem.get('month') == buy['month']:
            buy['gold_after'] = gold
        repaired = not info['broken'] and info['uses'] is not None and 'gold_after' in buy
        state['purchased'] = repaired
        _observe_status(screen, mem)
        _record(mem, 'repair_verified' if repaired else 'repair_unconfirmed',
                observed_metric={**buy, 'status': info},
                reason='購入後の本人の卵表示と支払額を照合した結果')
        _phase(state, 'return_close', returning=True)
        return [pad('b')]
    if phase == 'return_close':
        if screen.kind == 'map':
            _phase(state, 'find_field')
            return []
        return [pad('b')]
    if phase in ('return_view', 'return_confirm'):
        return _return_step(screen, mem, frame)
    if phase == 'return_done':
        if screen.kind == 'map':
            receipts.dirty_status(mem, [name], fields=('hp', 'location'))
            tick = int(mem.get('tick') or 0)
            for sortie in _sorties(mem).values():
                if sortie.get('general') == name and sortie.get('purpose') == 'house':
                    transition_sortie_status(sortie, SortieStatus.RECALLED,
                                     reason='house_return_started', strict=True)
            note_station_left(mem, name)
            _world(mem).setdefault('sorties', {})[f'HOUSE:{tick}'] = {
                'general': name, 'target': state['return_goal'], 'status': SortieStatus.EN_ROUTE,
                'purpose': 'move', 'tick': tick}
            _next_general(mem)
        return []
    return []


def _field_step(screen, mem, frame):
    from ..os_layer.commands import menu_to, pad
    from ..os_layer.readers import is_camp_menu
    from ..os_layer.world import NAME
    state = house_state(mem)
    phase, name = state['phase'], state['general']
    if phase == 'find_field':
        if screen.kind != 'map':
            if screen.kind == 'text' and roster(screen) is None:
                return None  # event/dialogue text: the ordinary handler advances it
            return [pad('y' if screen.kind == 'world_map' else 'b')]
        if name == NAME:
            _phase(state, 'field_open')
            return [pad('select')]
        _phase(state, 'field_roster_open')
        return [pad('x')]
    if phase == 'field_roster_open':
        if screen.kind == 'main_menu' and screen.hand:
            actions = _choose(screen, 'しょうぐん')
            if _confirm_sent(actions):
                _phase(state, 'field_pick', scrolls=0)
            return actions
        return []
    if phase == 'field_pick':
        names = roster(screen)
        if names is None:
            return []
        if name not in names:
            if state['scrolls'] >= ROSTER_LIMIT:
                return _exit(mem, '対象本人を一覧で確認できないため位置選択を中止')
            state['scrolls'] += 1
            state['age'] = 0
            return [pad('down')]
        move = menu_to(screen, name)
        if move == 'here':
            # In the main roster SELECT jumps directly to the selected
            # general. Field SELECT alone would always focus the hero.
            _phase(state, 'field_open')
            return [pad('select')]
        return [move] if move else []
    if phase == 'field_open':
        if screen.kind == 'map':
            _phase(state, 'field_status')
            return [pad('a')]
        if screen.kind == 'text':
            # A menu the SELECT jump left behind is closed; any other text is
            # an event the ordinary handler advances (holding [] here starved
            # the dispatch until STEP_LIMIT when a concert cut in at 07:01).
            return [pad('b')] if roster(screen) is not None else None
        if screen.kind == 'world_map':
            return [pad('y')]
        if screen.kind in ('main_menu', 'castle_menu', 'castle_info', 'general_list'):
            return [pad('b')]
        return []  # transition/unknown frames still wait for the map
    if phase == 'field_status':
        if is_camp_menu(screen):
            actions = _choose(screen, 'ステータス')
            if _confirm_sent(actions):
                _phase(state, 'field_read')
            return actions
        if screen.kind in ('castle_menu', 'castle_info') or (screen.kind == 'map' and state['age'] > 4):
            return _exit(mem, '本人の部隊メニューを確認できないため派遣を保留')
        if screen.kind == 'map':
            return []
        if screen.kind == 'text':
            # Not the camp menu: a lingering roster closes, an event text is
            # yielded so the ordinary handler can advance it (07:44/07:52).
            return [pad('b')] if roster(screen) is not None else None
        if screen.kind == 'world_map':
            return [pad('y')]
        if screen.kind in ('main_menu', 'general_list'):
            return [pad('b')]
        return []
    if phase == 'field_read':
        info = general_status(screen)
        if info is None:
            return []
        _tally_open_once(mem, state, 'dispatch', info)
        if info['general'] != name or (not state.get('returning') and not info['broken']):
            return _exit(mem, '本人の卵割れまたは帰還対象を確認できないため操作を中止')
        field_panel = any(r.y == 31 and r.span(16, 80).strip() == name
                          and r.span(80, 128) == 'しょうぐん' for r in screen.lines)
        observe_hero_repair_status(info, mem, in_camp=field_panel)
        if not state.get('returning') and not _repair_hp_ready(info):
            state['returning'] = True
            _record(mem, 'recall_needed', observed_metric={'hp': info.get('hp'), 'max_hp': info.get('max_hp')},
                    reason='負傷またはHP未確認の卵割れ将軍は修理へ向かわせず、自軍旗を確認した城へ帰還する')
        _phase(state, 'unit_move')
        return [pad('b')]
    if phase == 'unit_move':
        if not is_camp_menu(screen):
            return []
        label = 'きかん' if state.get('returning') else 'いどう'
        actions = _choose(screen, label)
        if _confirm_sent(actions):
            _phase(state, 'return_view' if state.get('returning') else 'out_target')
        return actions
    return []


def _return_step(screen, mem, frame):
    from ... import hanjuku_chart as chart
    from ..os_layer.commands import pad
    from ..os_layer.navigation import _align_on_roof
    from ..os_layer.readers import WORLD_MAP_OFFSET, world_cursor, world_flags
    state = house_state(mem)
    if screen.kind == 'world_map':
        cursor = world_cursor(frame)
        if cursor is None:
            return []
        # きかん uses a castle picker with an R ring, not the movable Y/G
        # cursor. Its blue/white ring cannot create an own red flag, which
        # remains readable underneath it (chapter 2 isolated measurement).
        flags = world_flags(frame, mem['chapter'])
        ox, oy = WORLD_MAP_OFFSET[mem['chapter']]
        nearby = [c for c, (x, y) in chart.castles(mem['chapter']).items()
                  if abs(x / 8 + ox - cursor[0]) <= 6 and abs(y / 8 + oy - cursor[1]) <= 6]
        if len(nearby) == 1 and flags.get(nearby[0]) == 'own':
            state['return_goal'] = nearby[0]
            if state['phase'] == 'return_view':
                _phase(state, 'return_confirm')
                _fresh_align_budget(mem, 'HOUSE:return')
            else:
                _return_requested(mem)
            return [pad('a')]
        if state['phase'] == 'return_confirm':
            return _exit(mem, '帰還確定前に自軍旗と選択城の一致を確認できないため中止')
        return [pad('right')]  # bounded by STEP_LIMIT; never approve an enemy flag
    if state['phase'] != 'return_confirm':
        return []
    if screen.kind == 'map_target':
        goal = state['return_goal']
        aligned = _align_on_roof(screen, mem, frame, {'own'}, 'HOUSE:return')
        if aligned == 'on':
            _return_requested(mem)
            return [pad('a')]
        return aligned or []
    if screen.kind == 'map':
        _return_requested(mem)
    return []


def _return_requested(mem):
    state = house_state(mem)
    _record(mem, 'return_requested', target=state['return_goal'],
            reason='本人の部隊メニューから自軍城への帰還を指示（到着は未確認）')
    _phase(state, 'return_done')
