"""Chapter 9 before its boss phase: send every general to the next castle.

Owner 2026-11-11: ９話においては単純に機械的に次の城にすべての将軍を送っていき、
それ以外の操作はdisableにしてほしい. Earlier the road ran through the normal
planner (garrison-named orders, in-flight caps, retake reservations, adjusted
plans whose steps run once) and kept stalling on one gate after another.

Mechanical mode replaces all of that with castle-scoped orders:

* the castle beside the next road castle attacks it (a retake when it was ours);
* every other owned castle moves one hop along the road toward it;
* each order names nobody: the deploy step sends whoever the list cursor is on
  (the hero last, never in an attack) and takes cards from the top;
* an order's step id carries a per-castle sequence, so the next order from the
  same castle is a fresh step as soon as the previous one left;
* a castle whose live list showed nobody usable is skipped until something is
  sent into it or the month changes (``drained``).

Squads (owner 2026-11-11, v671): ３２人全員移動させると大変だから、先発隊６人を
敵城にいかせ、しろがとれたら将軍とプラス６人をいかせる（どちらも６人待つという
意味ではなく、６人がMAX）. Both limits are maxima; nothing waits for six.

* at most ``SQUAD`` attackers march at the next castle at once;
* each capture opens a wave: every owned road castle may move at most
  ``SQUAD`` generals straight to the castle beside the target — docich#3952
  measured one-hop relays feeding the front at ~1 general per 5 minutes, so
  オオキク's defender recovered between attacks (18 -> 34 -> 44); a direct
  leg keeps the front stocked and the squad cap real; any enemy castle on
  the way falls back to one hop;
* the hero is posted one road castle behind the front (owner 2026-11-12:
  主人公は前線の自城一つ前の自城に常駐 — 新しく雇った将軍は主人公のいる後方から
  送ることになるため). He walks forward only up to that post and steps back to it
  when he is already at the front;
* a wave whose front castle showed an empty list with no attacker marching
  opens a fresh budget, so a wiped vanguard never deadlocks the road;
* an attack never takes the hero's last companion from his castle.

The boss phase (every road castle ours) keeps the normal flows.
"""
from __future__ import annotations

from ... import hanjuku_chart as chart, hanjuku_chart_adjust as chart_adjust
from ..os_layer.world import _en_route, _owned, _world
from ..os_layer.world import NAME, SORTIE_BUSY_TICKS, _hero_castle
from ..state.lifecycle import MARCHING_STATUSES
from ..state.regions import flow as _flow_region, plan as _plan_region, sorties as _sorties
from . import routes

PREFIX = 'I:c9:'
DRAINED = 'corridor_drained'
WAVE = 'corridor_wave'
PROBE = 'corridor_probe'
SQUAD = 6
DRAINED_MIN_HOLD = 300      # ticks a fresh empty reading is trusted before a re-probe
# Probe orders a month may spend looking for unaccounted generals. A castle
# list cannot show a general who is camped on the field, so the probe tour
# never finds them and must not run forever (see ``_probe_spend``).
PROBE_BUDGET = 6
# Ticks after which one more look is allowed even when nothing was found.
PROBE_REARM_TICKS = 3600
# A recall's destination read is due only this long; an old entry must not
# keep minting an unbudgeted probe (the read pops only a complete roster).
# Shared with the chapter-agnostic due scan in ``routes`` (docich#5127).
ROSTER_READ_DUE_TTL = routes.ROSTER_READ_DUE_TTL
# A drained castle just read empty is not re-probed this soon: every tracked
# arrival already re-opens it (``_drained`` yields to a march that may still be
# on the road), and an untracked one needs time to walk in. Without the gap a
# single drained castle is re-read on every plan cycle while real orders wait
# behind it (g1190 2026-11-16 ch9: アルマムーン was the only drained castle and
# its empty list was re-opened six times a month, each ending
# 「出撃元に出せる将軍がいない」).
REPROBE_MIN_TICKS = 600
# Idle probes (nothing else to plan) are minted at most this often. Zero
# keeps one minted per observation, which is what stops the empty plan from
# standing still; the in-flight suppression is what removes the churn.
IDLE_PROBE_SPACING = 0
# A sortie attempt older than this is stale evidence, not a launch in flight.
SORTIE_ATTEMPT_TTL = 120
# Ticks a march may take before a dispatched general is treated as unknown
# rather than still on the road (a march is observed at ~1 tick/second).
ARRIVAL_RECHECK_TICKS = 120
MARCHING = MARCHING_STATUSES


def mechanical(mem) -> bool:
    chapter = mem.get('chapter')
    if not chart.guard_free(chapter) or not chart.corridor(chapter):
        return False
    owned = _owned(mem) & set(chart.castles(chapter))
    return chart.corridor_next(chapter, owned) is not None


def _drained(mem, castle, purpose) -> bool:
    entry = (mem.get(DRAINED) or {}).get(castle)
    if not isinstance(entry, dict):
        return False
    names = _front_names(mem, castle)
    if isinstance(names, list) and len(names) > 1:
        if entry.get('kind') == 'hero' and purpose != 'move' and NAME in names:
            others = [g for g in names if g != NAME]
            if len(others) >= 2:
                (mem.get(DRAINED) or {}).pop(castle, None)
                return False
        else:
            # The castle has company again: whatever the mark says, it is not
            # drained. g1163 2026-11-12 21:1x: オシロガ kept a 'hero' mark from an
            # older month while its page listed どうし+3, and the ドンドン retake
            # was skipped on every observation.
            (mem.get(DRAINED) or {}).pop(castle, None)
            return False
    if entry.get('month') != mem.get('month'):
        # A new month alone is not news about this castle. Re-probing every
        # drained castle at each month change cost about a fifth of the run's
        # navigation (g1163 2026-11-12 07:0x-07:3x: twelve タオ>サヌト orders in
        # an hour, each ending in 「出撃元に出せる将軍がいない」) while nobody had
        # been sent there. Only a castle somebody was dispatched into can have
        # gained a general, so only that one is re-read in the new month.
        since = entry.get('tick')
        if type(since) is not int:
            return False
        dispatched = any(isinstance(sortie, dict) and sortie.get('target') == castle
                         and type(sortie.get('tick')) is int and sortie['tick'] > since
                         for sortie in _sorties(mem).values())
        if not dispatched:
            return True
    if entry.get('kind') == 'hero' and purpose == 'move':
        return False                       # the hero alone still walks forward
    since = entry.get('tick')
    if type(since) is not int:
        return False
    now = int(mem.get('tick') or 0)
    for sortie in _sorties(mem).values():
        if not isinstance(sortie, dict) or sortie.get('target') != castle:
            continue
        tick = sortie.get('tick')
        if type(tick) is not int or tick <= since:
            continue
        # Only a confirmed arrival puts somebody back in this castle. A march
        # that was merely *sent* clears the mark while the general is still on
        # the road, so the plan opens this castle's list immediately, finds
        # nobody and spends a whole sortie cycle doing it: g1163 2026-11-11
        # 20:3x-21:4x ended 21 order starts as
        # 「出撃元に出せる将軍がいないため、この城を一時的に対象から外す」.
        # A march that already ended without arriving (overdue, closed) never
        # puts anybody in this castle, so re-checking it just repeats the same
        # empty list: g1163 2026-11-12 00:2x-00:3x re-ordered サヌト>オシロガ
        # every couple of minutes and closed it with
        # 「出撃元に出せる将軍がいない」 each time. Only a march that may still be
        # on the road gets the one recheck.
        status = sortie.get('status')
        if status == 'arrived':
            return False
        if status in ('en_route', 'launched_unconfirmed') and now - tick >= ARRIVAL_RECHECK_TICKS:
            # A castle just read empty is not re-opened a moment later unless
            # the mark itself is old. g1163 2026-11-12 11:0x-11:1x: 47 order
            # starts an hour against 8 launches, mostly アルマムーン>ハヤク /
            # ハヤク>タオ / タオ>サヌト into castles that had just been recorded
            # empty — each a jump, a status panel and a close.
            if now - since < DRAINED_MIN_HOLD:
                continue
            return False
    return True


def mark_drained(mem, castle, kind):
    """``kind``: 'empty' (no general) or 'hero' (only the hero; no attack)."""
    if kind == 'empty':
        # A live list that showed nobody disproves an older page's lower bound
        # for this castle: the names on that page have since left. Keeping the
        # partial made ``_drained`` see company again on the very next plan and
        # clear the mark, so the same empty sortie was re-minted every
        # observation (g1163 2026-11-13 09:5x-10:2x: 27 「出撃元に出せる将軍が
        # いない」 cycles, each a jump / status panel / close, while
        # ``garrison['ドンドン']`` was [] and only the page bound still held
        # four stale names). A 'hero' mark keeps the bound: there the page may
        # show company the complete read did not (v700, 2026-11-12 21:1x).
        partial = _world(mem).get('garrison_partial')
        if isinstance(partial, dict):
            partial.pop(castle, None)
    mem.setdefault(DRAINED, {})[castle] = {'kind': kind, 'tick': int(mem.get('tick') or 0),
                                          'month': mem.get('month')}


def _step(mem, source, target, tag=''):
    """A fresh id past every id this castle pair has used.

    A count of settled ids collided with the castle's own history once a
    settled id sat above a pending hole (g1163 2026-11-11 15:41-17:34:
    タオ>サヌト had 0-3,6 done, 4,7 pending and 5 launched, so the count gave
    :6, already done; no order from the front ran for almost two hours).
    """
    prefix = f'{PREFIX}{source}>{target}:{tag}'
    used = {int(step[len(prefix):]) for step in (_plan_region(mem).get('orders') or {})
            if step.startswith(prefix) and step[len(prefix):].isdigit()}
    # A replaced plan (a chart adjust, a new month) forgets its settled ids.
    # The launched-order snapshots and live sorties still remember them; a
    # reused id re-runs an order whose empty source was already retired
    # (g1163 2026-11-13 21:37/21:40: ハヤク>タオ:45 twice).
    for extra in (_world(mem).get('launched_orders') or {}, _sorties(mem) or {}):
        if not isinstance(extra, dict):
            continue
        for step in extra:
            if (isinstance(step, str) and step.startswith(prefix)
                    and step[len(prefix):].isdigit()):
                used.add(int(step[len(prefix):]))
    return f'{prefix}{max(used) + 1 if used else 0}'


def _pair(step):
    """``(source, target)`` of a march step id, else ``None``."""
    if not isinstance(step, str) or not step.startswith(PREFIX):
        return None
    body = step[len(PREFIX):].rsplit(':', 1)[0]
    source, _, target = body.partition('>')
    return (source, target) if source and target else None


def _march(mem):
    """Every chapter 9 march sortie: ``(step, sortie, source, target)``."""
    for step, sortie in _sorties(mem).items():
        pair = _pair(step)
        if pair and isinstance(sortie, dict) and type(sortie.get('tick')) is int:
            yield step, sortie, *pair


def _attackers_marching(mem, target) -> int:
    """In-flight attackers at ``target``: the single budget both sides see.

    #3944: the planner counted corridor step ids while the deploy gate counted
    reserved targets, with caps 6 vs 3, so in-flight 3-5 kept minting retakes
    the gate then held every observation. Both now count the same sorties
    once: a corridor step whose hop is the target, or any sortie whose
    reserved target is the target (a ``launched_unconfirmed`` sortie reserves
    its intended target through ``launched_orders``). Non-corridor retakes
    (e.g. ``I:old``) count too; ``purpose == 'move'`` and settled/expired
    sorties do not.
    """
    from .orders import _arrival_limit, _sortie_reserved_target
    now = int(mem.get('tick') or 0)
    count = 0
    for step, sortie in _sorties(mem).items():
        if (not isinstance(sortie, dict) or type(sortie.get('tick')) is not int
                or sortie.get('purpose') == 'move' or sortie.get('status') not in MARCHING
                or not 0 <= now - sortie['tick'] < max(SORTIE_BUSY_TICKS, _arrival_limit(mem, sortie))):
            continue
        pair = _pair(step)
        if (pair and pair[1] == target) or _sortie_reserved_target(mem, step, sortie) == target:
            count += 1
    return count


def _wave(mem, target, front, lost=()):
    """The current capture's wave; a new target (a capture) opens a new one."""
    now = int(mem.get('tick') or 0)
    wave = mem.get(WAVE)
    if not isinstance(wave, dict) or wave.get('target') != target or type(wave.get('tick')) is not int:
        wave = mem[WAVE] = {'target': target, 'tick': now}
        return wave
    # A wiped vanguard: the front's live list was empty, nobody is marching at
    # the target and this wave's movers into the front have all been sent.
    drained = (mem.get(DRAINED) or {}).get(front) or {}
    # A front read down to one general is as wiped as an empty one: the wave
    # cannot keep attacking without a body to send, and emptying it loses the
    # castle (g1163 2026-11-12 20:2x took ドンドン and lost it again). Only a
    # measured list counts, and the list has to be thin after this wave's
    # movers left.
    thin = _front_thin(mem, front, target=target, lost=lost) if front else False
    front_drained = (drained.get('kind') in ('empty', 'hero')
                     and type(drained.get('tick')) is int
                     and drained['tick'] >= wave['tick'])
    if (front and (thin or front_drained)
            and not _movers_in_flight(mem, wave, front)
            and (not _attackers_marching(mem, target) or thin)):
        refilled = _moved(mem, wave, front) >= SQUAD
        if refilled or _saturated_relay_hops_idle(mem, wave, target):
            wave = mem[WAVE] = {'target': target, 'tick': now, 'refill': int(wave.get('refill') or 0) + 1}
    return wave


def _saturated_relay_hops_idle(mem, wave, target) -> bool:
    """A rear hop used up this wave's squad cap and every relay leg is quiet.

    The front can receive fewer than ``SQUAD`` generals when a middle castle is
    empty: the rear hop behind it stops at its own six-move cap, so the front
    never reaches the refill count that would reset the wave. One capped rear
    hop is enough evidence once no move is still marching on any relay hop.
    """
    chapter = mem.get('chapter')
    owned = _owned(mem) & set(chart.castles(chapter))
    routes_by = {source: routes.path(mem, source, target, owned) for source in sorted(owned)}
    hops = set()
    capped = False
    for source, route in routes_by.items():
        if not route or len(route) < 3:
            continue                       # the front itself attacks; rear castles relay
        hop = route[1]
        hops.add(hop)
        if _moved(mem, wave, hop, source) >= SQUAD:
            capped = True
    return capped and all(not _movers_in_flight(mem, wave, hop) for hop in hops)


def _movers_in_flight(mem, wave, hop) -> int:
    """Non-hero movers sent into ``hop`` in this wave that are still on the road."""
    from .orders import _arrival_limit
    now = int(mem.get('tick') or 0)
    return sum(
        1 for _, sortie, _, dst in _march(mem)
        if dst == hop
        and sortie['tick'] >= wave['tick']
        and sortie.get('purpose') == 'move'
        and sortie.get('general') != NAME
        and sortie.get('status') in MARCHING
        and 0 <= now - sortie['tick'] < max(SORTIE_BUSY_TICKS, _arrival_limit(mem, sortie))
    )


def _moved(mem, wave, hop, source=None):
    """Generals other than the hero this wave sent into ``hop``."""
    return sum(1 for _, sortie, src, dst in _march(mem)
               if dst == hop and (source is None or src == source)
               and sortie['tick'] >= wave['tick'] and sortie.get('purpose') == 'move'
               and sortie.get('general') != NAME)


def _hero_moved(mem, wave) -> bool:
    return wave.get('hero_absent') is True or any(
        sortie['tick'] >= wave['tick'] and sortie.get('general') == NAME for _, sortie, _, _ in _march(mem))


def _move_supply_count(mem, source) -> int:
    """Measured non-hero bodies still available for moves out of ``source``.

    A castle roster is not rewritten the instant a sortie is launched. Count
    the measured list, then remove only departed movers who are still visible
    in that list; once a fresher roster drops the name it is not subtracted
    twice.
    """
    names = _front_names(mem, source)
    if not isinstance(names, list):
        return 0
    remaining = [general for general in names if general != NAME]
    departed = {'launched_unconfirmed', 'en_route', 'arrived', 'overdue',
                'arrived_house', 'redirected_house'}
    for _, sortie, src, _ in _march(mem):
        if (src != source or sortie.get('purpose') != 'move'
                or sortie.get('general') == NAME or sortie.get('status') not in departed):
            continue
        general = sortie.get('general')
        if general in remaining:
            remaining.remove(general)
    return len(remaining)


def _latest_move_source(mem):
    """The source and tick of the newest non-hero move sortie, when known."""
    latest = None
    latest_tick = -1
    for _, sortie, src, _ in _march(mem):
        if sortie.get('purpose') != 'move' or sortie.get('general') == NAME:
            continue
        tick = sortie.get('tick')
        if type(tick) is int and tick >= latest_tick:
            latest, latest_tick = src, tick
    return (latest, latest_tick) if latest is not None else (None, None)


# The measured same-castle relaunch advantage is tens of observations. After
# this age the picker is no longer meaningfully "already there", so a stale
# move must not pin supply behind the front refill contract.
STICKY_MOVE_MAX_AGE = 60


def orders(mem) -> list[dict]:
    if not mechanical(mem):
        return []
    # A stale location mark must not keep the whole army out of the road for
    # good; the sortie itself re-reads the castle's live list.
    from ..os_layer.world import expire_unknown_locations
    expire_unknown_locations(mem)
    chapter = mem.get('chapter')
    owned = _owned(mem) & set(chart.castles(chapter))
    # A front timer for a castle we no longer hold is meaningless. Left in the
    # state it would suppress the first attack after the castle is retaken
    # (the same name reuses the old hold): drop it with the ownership.
    for key in ('front_guard_hold', 'front_guard_expired_tick', 'front_mass_hold',
                'front_mass_expired_tick', 'front_mass_count', 'front_mass_release', 'defense_seen'):
        marks = mem.get(key)
        if isinstance(marks, dict):
            for castle in list(marks):
                if castle not in owned:
                    marks.pop(castle, None)
    # The page bound lives in world state. A page for a castle we no longer
    # hold is the enemy's roster (g1163 2026-11-13 22:3x: ドンドン's page
    # still listed キャロット after it fell); drop it with the ownership.
    world = _world(mem)
    for key in ('garrison_partial', 'garrison_partial_tick'):
        pages = world.get(key)
        if isinstance(pages, dict):
            for castle in list(pages):
                if castle not in owned:
                    pages.pop(castle, None)
    target = chart.corridor_next(chapter, owned)
    lost = set(mem.get('lost') or ())
    routes_by = {source: routes.path(mem, source, target, owned) for source in sorted(owned)}
    front = next((s for s, r in routes_by.items() if r and len(r) == 2), None)
    wave = _wave(mem, target, front, lost=lost)
    hero_at = _hero_castle(mem) or _believed_hero(mem)
    attacks, moves, hero = [], [], []
    for source, route in routes_by.items():
        if not route or len(route) < 2:
            continue
        recheck = False
        mass_expired = False
        if len(route) == 2:
            purpose = 'retake' if target in lost else 'attack'
            hop = target
            if _attackers_marching(mem, target) >= SQUAD:
                continue                   # the vanguard is full; nobody waits for six
            _front_names_now, _front_roster_is_exact = _front_reading(mem, source)
            _front_count = (len([g for g in _front_names_now if g != NAME])
                            if isinstance(_front_names_now, list) else None)
            # A castle we took moments ago must not be emptied by the attack
            # either: the winning general left, the enemy walked back in
            # (g1163 2026-11-12 23:3x: ドンドン won with 66 HP, then lost to a
            # 39-HP attacker while its general was marching at オオキク).
            # Only a castle that keeps flipping needs two at home. A freshly
            # captured front must still send its second general at the target:
            # keeping two there blocked every オオキク attack for the whole flip
            # window (g1163 2026-11-13 01:1x: `order_start` fell to 8 in half an
            # hour while ドンドン sat at two generals).
            # A retake of our own castle is worth more than holding: the flip
            # rule only protects castles we are trying to keep (g1163 2026-11-13
            # 02:1x: ドンドン retakes stalled while the front held two).
            # A front the enemy has just attacked keeps two as well: g1163
            # 2026-11-13 took オオキク at 14:05, the counter-attack began at
            # 14:15, and the attack on ナッテ had already left one defender.
            # This is not the just-captured rule that blocked attacks (v749):
            # it only applies after a measured せめこまれました.
            _keep = 2 if ((_flip_prone(mem, target) or _defended_recently(mem, source))
                          and purpose != 'retake') else 1
            # An empty front has no wait to keep: the next resident must start
            # a fresh clock. Left over, the old tick makes the first refill
            # look overdue and marches it out at once, emptying the castle
            # again (g1163 2026-11-13 20:3x: ドンドン stood empty with
            # front_guard_hold 143007).
            if isinstance(_front_names_now, list) and not _front_names_now:
                for key in ('front_guard_hold', 'front_guard_expired_tick',
                            'front_mass_hold', 'front_mass_expired_tick',
                            'front_mass_count', 'front_mass_release'):
                    (mem.get(key) or {}).pop(source, None)
            # A clock only belongs to the count that armed it. With more
            # residents than the keep, the one-general hold is not in force;
            # left behind, its old tick would fire the moment the front drops
            # back to one (g1163 2026-11-13 20:3x: guard hold 143007 still set
            # while ドンドン held three).
            if (_front_count is not None and _front_count > _keep):
                (mem.get('front_guard_hold') or {}).pop(source, None)
                (mem.get('front_guard_expired_tick') or {}).pop(source, None)
            _finish = _defender_nearly_dead(mem, target)
            _roster_recheck_needed = (
                not _finish and _repelled_alone(mem, target)
                and isinstance(_front_names_now, list)
                and _front_count is not None and 0 < _front_count < _keep + 2
                and ((not _front_roster_is_exact)
                     or _front_roster_stale(mem, source)))
            if (isinstance(_front_names_now, list)
                    and NAME in _front_names_now
                    and len(_front_names_now) < 4
                    and len([g for g in _front_names_now if g != NAME]) <= 1
                    and not _front_roster_stale(mem, source)
                    and not _roster_recheck_needed):
                # The hero stands at the front (PR #5255), and deploy refuses
                # any attack that would leave him alone (_keeps_hero_company).
                # Skip minting an attack that will immediately close with
                # drained='hero', so rear supply moves are not starved.
                _record_only(mem, 'front_guard_held', target=source,
                             observed_metric={'residents': list(_front_names_now)[:8]},
                             reason='前線の城に主人公と最後の1人しかいないため、この城から攻撃に出さず増援を優先する')
                continue
            if (not _finish and _wounded_attack(mem, source)
                    and not _front_guard_expired(mem, source)):
                # A nearly dead general is a lost sortie, not a wave: g1163
                # 2026-11-12 23:4x sent 15/22-HP generals at オオキク and lost
                # every one. Bounded by the same wait as the front guard.
                continue
            if (not _finish and _front_count is not None
                    and 0 < _front_count <= _keep
                    and not (isinstance(_front_names_now, list)
                             and NAME in _front_names_now
                             and _front_roster_stale(mem, source))
                    and not _roster_recheck_needed
                    and not (_front_guard_expired(mem, source)
                             and not _reinforcements_known(mem, source)
                             and not _defended_recently(mem, source))):
                # The last measured resident does not leave: an empty front is
                # retaken at once (g1163 2026-11-12 20:2x ドンドン went 6→5 and
                # back four times). The wave continues as soon as the refill
                # brings a second general. The v735 timeout still lets a front
                # with *no* known reinforcements march, but when another castle
                # holds generals the last resident waits for them: g1163
                # 2026-11-13 18:5x sent ドンドン's only general at a 65-HP
                # defender, the castle emptied and nine generals went unknown.
                # A castle the enemy just attacked keeps its last defender even
                # with no known reinforcements: marching him out hands the
                # castle over (defense_seen ドンドン 141585, 19:3x).
                # A stale hero-side roster is only a hint: minting the attack
                # reopens the sortie list, and deploy's hero-company check
                # decides on that fresh reading instead of starving the probe.
                _record_only(mem, 'front_guard_held', target=source,
                             observed_metric={'residents': list(_front_names_now)[:8]},
                             reason='前線の城に残る将軍が下限に達するため、この城から攻撃に出さない')
                continue
            # A defender that just repelled an attack is still healthy; one
            # general at a time only feeds it. Wait for ``_keep + 2`` residents
            # so two are left to march together (g1163 2026-11-13: ナッテ
            # repelled 32/39/46-HP defenders, and the オオキク retakes
            # マフィン/カシス lost alone to a 30/48-HP defender). A retake is
            # included: the flip rule already exempts it from ``_keep = 2``,
            # but the pair wait is about not feeding the defender, not about
            # protecting the castle.
            _mass = _keep + 2
            # A stale front reading is not a resident count: the pair wait
            # yields so the attack opens the castle's sortie list and reads
            # the residents again (see ``_front_roster_stale``). The guard
            # above still keeps the last measured resident home.
            _front_count_uncertain = (not _front_roster_is_exact
                                      and isinstance(_front_names_now, list)
                                      and _front_count is not None
                                      and 0 < _front_count < _mass)
            if (not _finish and _repelled_alone(mem, target)
                    and isinstance(_front_names_now, list)
                    and _front_count is not None and 0 < _front_count < _mass
                    and (_front_count_uncertain or _front_roster_stale(mem, source))):
                if _front_count_uncertain:
                    _record_only(mem, 'front_roster_uncertain', target=source,
                                 observed_metric={'residents': list(_front_names_now)[:8],
                                                  'need': _mass,
                                                  'read_tick': _front_read_tick(mem, source),
                                                  'tick': int(mem.get('tick') or 0)},
                                 reason='前線の在城一覧が1ページ分の下限しかなく2人待ちの人数を確定できないため、出撃一覧を最後まで読んで確認する')
                else:
                    _record_only(mem, 'front_roster_stale', target=source,
                                 observed_metric={'residents': list(_front_names_now)[:8],
                                                  'read_tick': _front_read_tick(mem, source),
                                                  'tick': int(mem.get('tick') or 0)},
                                 reason='前線の在城一覧が古いため2人待ちをせず出撃を始め、出撃一覧で在城を読み直す')
                _finish = True
                # The read is what this sortie is for: the deploy re-judges the
                # pair wait on the fresh list instead of always sending
                # (#4498: the bypass sent a lone general 290 times, emptied the
                # front and serialised the supply moves behind it).
                recheck = True
            mass_released = False
            if (not _finish and _repelled_alone(mem, target)
                    and isinstance(_front_names_now, list)
                    and _front_count is not None and 0 < _front_count < _mass):
                mass_released = _front_mass_release_valid(mem, source, _front_count,
                                                           step=_step(mem, source, hop, ''))
                if not mass_released:
                    mass_expired = _front_mass_expired(mem, source, _front_count)
            if (not _finish and _repelled_alone(mem, target)
                    and isinstance(_front_names_now, list)
                    and _front_count is not None and 0 < _front_count < _mass
                    and not mass_released and not mass_expired):
                # A sortie already opened from this front keeps executing even
                # though the corridor now holds the next one (g1163 2026-11-13
                # 18:33: front_wait_mass with 1 resident, then マフィン and
                # シェーブル marched solo). Stop that in-flight attack so the
                # move orders refill the castle instead.
                plan = _plan_region(mem)
                active = plan.get('active')
                parts = str(active).split(':') if active else []
                if len(parts) >= 3 and parts[2] == f'{source}>{target}':
                    plan['active'] = None
                    plan.setdefault('orders', {})[active] = 'pending'
                    _record_only(mem, 'front_mass_retracted', chart_step=active,
                                 target=source,
                                 observed_metric={'need': _mass, 'purpose': purpose,
                                                  'residents': list(_front_names_now)[:8]},
                                 reason='前線が2人待ちのため、実行中だった攻撃を止めて増援を待つ')
                _record_only(mem, 'front_wait_mass', target=source,
                             observed_metric={'residents': list(_front_names_now)[:8],
                                              'need': _mass, 'purpose': purpose},
                             reason='前回の攻撃を元気な守備将軍に退けられたため、2人同時に出せるまで前線に集める')
                continue
            if _front_count is not None and _front_count >= _mass:
                (mem.get('front_mass_hold') or {}).pop(source, None)
                (mem.get('front_mass_expired_tick') or {}).pop(source, None)
                (mem.get('front_mass_count') or {}).pop(source, None)
                (mem.get('front_mass_release') or {}).pop(source, None)
            # Owner 2026-11-12: 将軍のステータスによらず、どんどん上から順に将軍を
            # 送る（波状攻撃）。HPや戦闘力で出撃を見送ると、守備将軍に1人ずつ
            # 各個撃破されるだけで城は落ちない。待ち合わせ・冷却・強さ判定は
            # 攻撃側では行わない。
        else:
            purpose = 'move'
            # Owner 2026-11-16: the road reaches a castle only from the one
            # before it — a transfer aimed past a neighbour is absorbed by
            # the castle between and never arrives (タオ→オシロガ over サヌト
            # settled as move_overdue after 1400+ ticks). The leg is the next
            # hop only; the N-2→N-1→N relay rides successive orders.
            hop = route[1]
        if purpose == 'move' and _moved(mem, wave, hop, source) >= SQUAD:
            continue                       # this capture's six already left
        if purpose == 'move' and _capture_guard_short(mem, source):
            # A castle we just took is retaken the moment we empty it: g1163
            # 2026-11-12 19:0x took ドンドン twice (wave wins) and lost it twice
            # inside the same window because the next wave left it empty.
            # Attacks still leave (the wave the owner asked for); only the
            # move out of a freshly taken castle waits for a second general.
            continue
        if _drained(mem, source, purpose):
            continue
        order = _order(mem, source, hop, target, purpose)
        if recheck:
            order['front_roster_recheck'] = True
        if mass_expired:
            _note_front_mass_release(mem, source, order['step'], _front_count)
        (moves if purpose == 'move' else attacks).append((len(route), order))
    hero_order = _hero_post_order(mem, routes_by, hero_at, wave)
    if hero_order is not None:
        hero.append((2, hero_order))
    attacks.sort(key=lambda item: item[0])
    latest_source, latest_tick = _latest_move_source(mem)
    current_tick = mem.get('tick')
    sticky_age = ((current_tick - latest_tick)
                  if type(current_tick) is int and type(latest_tick) is int else None)
    sticky = (latest_source if sticky_age is not None and 0 <= sticky_age <= STICKY_MOVE_MAX_AGE
              else None)
    supplies = {order['source']: _move_supply_count(mem, order['source'])
                for _, order in moves}
    sticky_valid = (sticky in supplies and supplies.get(sticky, 0) > 0)

    def move_order_key(item):
        distance, order = item
        source = order['source']
        supply = supplies.get(source, 0)
        # Keep draining the castle the last move just left: the picker is
        # already there, so a remaining surplus can leave in short succession
        # instead of paying a castle-to-camera round trip after every body.
        # The stickiness is bounded by that measured surplus. Without it, keep
        # the castle immediately behind the front responsive first; among the
        # farther rear castles prefer a concentration with several bodies over
        # single-body scatter, then fall back to front proximity.
        sticky_rank = 0 if sticky_valid and source == sticky else 1
        if distance == 3 and supply > 0:
            group, concentration = 0, 0
        elif supply >= 2:
            group, concentration = 1, -supply
        else:
            group, concentration = 2, 0
        return sticky_rank, group, concentration, distance, source

    moves.sort(key=move_order_key)
    # The hero's post move outranks the staging moves: a hero left in the
    # front castle is where a recruit arrives under the enemy, and the owner
    # 2026-11-15 saw him stay there while the wave kept re-issuing moves
    # (g1190 ch9: the front stayed サヌト and the post タオ never received him).
    out = [order for _, order in (*attacks, *hero, *moves)]
    # A capture moves the front one castle; the hero's castle has to follow on
    # that same capture. When no roster or departure names him, read one
    # castle list before the rear marches, so the next observation can move
    # him instead of silently doing nothing (owner 2026-11-15).
    locate = _hero_locate_order(mem, routes_by, target, lost,
                                {order['source'] for order in out})
    if locate is not None:
        out.insert(len(attacks), locate)
    # The budget bounds only the preemption: a probe may precede reinforcement
    # moves while they wait, not forever, and never a ready front attack. With
    # nothing else to do the tour is the only thing that can find anybody, and
    # an empty plan leaves the bot
    # standing on the field map (g1163 2026-11-12 13:1x: 169 consecutive
    # no-input map plans, five minutes without a single press).
    if out and _attackers_marching(mem, target) > 0:
        # The wave owns the observation: a castle-list probe that jumps the
        # queue during an attack wave only spends a visit (g1163 2026-11-12
        # 20:0x: 20 probes in half an hour while オオキク was being attacked).
        # A *receipt* is different: a captured castle's roster (or a recall's
        # destination) is independent of the wave, and leaving it to the tour
        # starved it (g1163 2026-11-13 19:1x: roster_read_due オオキク 141027
        # still unread at 141337 while the front held).
        receipt = _due_probe(mem, routes_by, target, lost, roster_only=True)
        if receipt is not None:
            _probe_spend(mem, 'roster_probe_due', budgeted=False)
            _remember_probe(mem, receipt)
            out.insert(0, receipt)
        return out
    minted = _minted_probe(mem)
    if minted is not None:
        # One observation asks the plan several times (``_orders`` for the
        # shape, ``_next_order`` for the step to run). Minting a probe on every
        # call spent the whole month's budget in the first second and left
        # nothing to execute (g1163 2026-11-13 10:24:30: probe counts 1-6 in
        # one tick). Returning the order already minted at this tick keeps the
        # step the executor sees and spends one visit per observation.
        out.insert(len(attacks), minted)
        return out
    front_refill_ready = bool(
        front and _front_thin(mem, front, target=target, lost=lost)
        and any(route_len == 3 for route_len, _ in moves)
    )
    due = _due_probe(mem, routes_by, target, lost,
                     max_route_len=3 if front_refill_ready else None)
    if due is not None:
        # An arrival receipt is not the monthly tour: the destination list is
        # the only evidence that a transfer landed (g1163 2026-11-13 12:3x:
        # ten moves into ドンドン, garrison stayed at one because the tour
        # budget was spent and the list was never opened).
        _probe_spend(mem, 'roster_probe_due', budgeted=False)
        _remember_probe(mem, due)
        out.insert(len(attacks), due)
        return out
    if out and not _probe_budget_left(mem):
        return out
    if not out and _sortie_in_flight(mem):
        # The active order is being launched right now (a selection or a
        # departure is open). Minting an idle probe here replaced that order on
        # the next observation: g1163 2026-11-12 14:2x minted 19 idle probes in
        # ten minutes while the march started only 12 orders, and the probes
        # were never executed.
        return out
    if not out and _idle_probe_pending(mem):
        # An idle probe that was already minted and not started yet is this
        # observation's work. Minting another one every frame was the churn
        # v713 measured (19 probes in ten minutes, none executed).
        return out
    if not out and not _idle_probe_due(mem):
        # Spacing the idle tour left the bot standing on the field map again
        # (g1163 2026-11-12 15:0x: 79 of 162 plans in five minutes were
        # no-input map frames). The tour is what keeps it moving; only the
        # launch-time churn needed the tighter rule, and that is handled by
        # ``_sortie_in_flight``.
        return out
    probe = _roster_probe(mem, routes_by, target, lost)
    decision = 'roster_probe'
    if probe is None and not out:
        probe = _drained_probe(mem, routes_by, target, lost)
        decision = 'drained_probe'
    if probe is None:
        if not out:
            _probe_exhausted_once(mem)
        return out
    idle = not out
    _probe_spend(mem, f'{decision}_idle' if idle else decision, idle=idle)
    if idle:
        mem[PROBE]['idle_step'] = probe['step']
    _remember_probe(mem, probe)
    # Ready attacks go first; the re-read still precedes reinforcement moves.
    out.insert(len(attacks), probe)
    return out


def _sortie_in_flight(mem) -> bool:
    """A selection or a requested departure is open for the active order.

    Only a fresh attempt counts. A ``sortie_attempt`` that was never cleared
    (g1163 2026-11-12 14:4x: confirmation_tick 95774 still present at tick
    96376, ten minutes later) would otherwise suppress every idle probe for
    good, and with every road castle drained the plan went empty.
    """
    flow = _flow_region(mem)
    if flow.get('departure_request'):
        return True
    attempt = flow.get('sortie_attempt')
    if not isinstance(attempt, dict):
        return False
    since = attempt.get('confirmation_tick')
    if type(since) is not int:
        return False
    now = int(mem.get('tick') or 0)
    return 0 <= now - since <= SORTIE_ATTEMPT_TTL


IDLE_PROBE_STALE_TICKS = 180    # an unstarted idle probe older than this is dropped


def _idle_probe_pending(mem) -> bool:
    """An earlier idle probe is still waiting to be executed.

    It only counts while the plan really holds it as a pending order and the
    mint is recent. g1163 2026-11-12 21:1x: the idle step stayed in the plan as
    a ``launched`` leftover, so every observation returned an empty plan and
    the field map stood still (122 no-input frames in seven minutes).
    """
    state = mem.get(PROBE)
    if not isinstance(state, dict):
        return False
    step = state.get('idle_step')
    if not isinstance(step, str):
        return False
    orders = _plan_region(mem).get('orders') or {}
    if orders.get(step) != 'pending':
        state.pop('idle_step', None)
        return False
    tick = state.get('idle_tick')
    now = int(mem.get('tick') or 0)
    if type(tick) is not int or now - tick > IDLE_PROBE_STALE_TICKS:
        state.pop('idle_step', None)
        return False
    if _plan_region(mem).get('active') == step:
        return False                     # it is running: a fresh one may wait
    return True


def _idle_probe_due(mem) -> bool:
    """One idle probe per ``IDLE_PROBE_SPACING`` ticks, not one per observation."""
    state = mem.get(PROBE)
    if not isinstance(state, dict) or state.get('month') != mem.get('month'):
        return True
    last = state.get('idle_tick')
    if type(last) is not int:
        return True
    return int(mem.get('tick') or 0) - last >= IDLE_PROBE_SPACING


def _garrison_names(mem) -> set:
    """Names the complete castle lists have actually shown."""
    world = _world(mem)
    names = set()
    for members in (world.get('garrison') or {}).values():
        if isinstance(members, list):
            names.update(members)
    return names


def _garrison_seen(mem) -> int:
    """Generals the castle lists actually showed (the probe's yield)."""
    return len(_garrison_names(mem))


def _probe_budget_left(mem) -> bool:
    """Whether one more castle-list probe may be spent this month.

    A probe exists to find generals the accounting cannot place. Generals who
    are camped on the field are in no castle list at all, so the tour that
    used to run forever never found them and took every cycle: g1163
    2026-11-12 12:4x spent a quarter of an hour opening drained castles, read
    「しょうぐんはおりません」 each time and never reached a sortie. The tour is
    bounded per month, re-armed when a castle list shows a *new* general
    (a recall, an arrival or a recruit) or after ``PROBE_REARM_TICKS``.

    The re-arm compares names, not the total headcount: g1163 2026-11-13
    11:0x-11:4x read the same オシロガ/ドンドン rosters on every sortie and the
    growing total re-armed the budget each time, so 27 probes were minted in
    thirty minutes while every drained castle was already empty.
    """
    state = mem.get(PROBE)
    if not isinstance(state, dict) or state.get('month') != mem.get('month'):
        return True
    if _garrison_names(mem) - set(state.get('seen_names') or ()):
        return True
    if int(mem.get('tick') or 0) - int(state.get('tick') or 0) >= PROBE_REARM_TICKS:
        return True
    return int(state.get('count') or 0) < PROBE_BUDGET


def _probe_spend(mem, decision, idle=False, budgeted=True):
    """Count one probe. An idle probe (nothing else to plan) is not budgeted.

    A due destination read (``budgeted=False``) is an arrival receipt, not the
    monthly tour, so it neither consumes nor is blocked by the tour budget.
    """
    state = mem.setdefault(PROBE, {})
    names = _garrison_names(mem)
    # A persisted probe state from before the budget counter existed (or one
    # cleared mid-month) must not crash the whole decision: the bot exited 2 on
    # KeyError('count') and sent no input (live 2026-11-28 04:3x).
    state.setdefault('count', 0)
    if state.get('month') != mem.get('month'):
        state.clear()
        state.update(month=mem.get('month'), count=0, seen=len(names),
                     seen_names=sorted(names))
    if idle:
        state['idle_tick'] = int(mem.get('tick') or 0)
    elif budgeted:
        state['count'] = int(state.get('count') or 0) + 1
    state['tick'] = int(mem.get('tick') or 0)
    state['seen'] = len(names)
    state['seen_names'] = sorted(names)
    state.pop('exhausted', None)
    _record_only(mem, decision,
                 observed_metric={'probe_count': int(state.get('count') or 0),
                                  'probe_budget': PROBE_BUDGET,
                                  'idle': idle,
                                  'budgeted': budgeted,
                                  'unaccounted': _unaccounted(mem)},
                 reason=('移動を受け入れた城の一覧で到着を確認する（月の巡回予算とは別）'
                         if not budgeted else
                         'ほかに出す指示がないため、所在不明の将軍を城一覧で確認する'
                         if idle else
                         '所在不明の将軍を城一覧で確認する（月ごとの上限つき）'))


MINTED_ORDER_KEYS = ('step', 'general', 'source', 'target', 'cards', 'after',
                     'purpose', 'source_probe', 'corridor', 'corridor_hero',
                     'corridor_strong_kit', 'note')
# A minted probe that is still pending this long is reused instead of minting
# (and budgeting) a second visit while the first is still being executed.
PROBE_MINT_TTL = 120


def _remember_probe(mem, order):
    """Keep the probe minted for this observation so the next call reuses it."""
    state = mem.setdefault(PROBE, {})
    state['mint_tick'] = int(mem.get('tick') or 0)
    state['mint_order'] = {key: order[key] for key in MINTED_ORDER_KEYS if key in order}


def _minted_probe(mem):
    """The probe order already minted and not yet finished, if it may still run.

    ``orders`` is a read for several callers in one decision (the plan shape,
    then the next step). It also mints and budgets a probe, so a second call
    used to mint a different step and count a second visit. The executor then
    saw a step the adopted plan did not have and the tour never ran (g1163
    2026-11-13 10:24:30: six probe records in the same tick, none executed).
    A started or settled step is not reused: that visit already happened. The
    TTL keeps a probe that never settles from freezing the tour.
    """
    state = mem.get(PROBE)
    if not isinstance(state, dict):
        return None
    minted_at = state.get('mint_tick')
    now = int(mem.get('tick') or 0)
    if type(minted_at) is not int or not 0 <= now - minted_at <= PROBE_MINT_TTL:
        return None
    order = state.get('mint_order')
    if not isinstance(order, dict) or not isinstance(order.get('step'), str):
        return None
    status = (_plan_region(mem).get('orders') or {}).get(order['step'])
    if status not in (None, 'pending'):
        return None
    return dict(order)


def _probe_exhausted_once(mem):
    state = mem.setdefault(PROBE, {})
    if state.get('exhausted'):
        return
    state['exhausted'] = True
    state.setdefault('month', mem.get('month'))
    _record_only(mem, 'corridor_probe_exhausted',
                 observed_metric={'probe_count': int(state.get('count') or 0),
                                  'probe_budget': PROBE_BUDGET,
                                  'unaccounted': _unaccounted(mem),
                                  'garrison_seen': _garrison_seen(mem)},
                 reason=('城一覧の確認を使い切ったため打ち切る。所在不明の将軍は'
                         '野営中の可能性が高く、城一覧では見つからない。帰還や入城で'
                         '城一覧に将軍が現れるか、月が変われば再開する'))


def _unaccounted(mem):
    """Employed generals whose location nobody can name.

    docich#3963 (g1163 2026-11-12 01:2x): the country held 32 generals while
    ``world.garrison`` listed 0 and ``general_location_unknown`` held 5, so
    27 were nowhere the plan could see. Accounting covers the three places a
    location can be recorded: the live list of a castle, the unknown list,
    and an in-flight march. A stale or unscoped count proves nothing.
    """
    count = mem.get('country_general_count')
    if not isinstance(count, dict) or type(count.get('count')) is not int:
        return 0
    if count.get('scope') != [mem.get('chapter'), mem.get('month')]:
        return 0
    world = _world(mem)
    known = {name for members in (world.get('garrison') or {}).values()
             if isinstance(members, list) for name in members}
    known.update(world.get('general_location_unknown') or ())
    for _, sortie, _, _ in _march(mem):
        if sortie.get('status') in MARCHING and sortie.get('general'):
            known.add(sortie['general'])
    return count['count'] - len(known)


def _due_probe(mem, routes_by, target, lost, *, roster_only=False, max_route_len=None):
    """A castle a transfer/recall was sent into: its list is the receipt.

    g1163 2026-11-13 12:3x sent ten generals from オシロガ into ドンドン, the
    source list confirmed each launch, but no sortie opened ドンドン's own
    list, so ``garrison`` stayed at one and the retake never reached three.
    ``routes.probe_due`` rate-limits the read by ``PROBE_INTERVAL``.

    ``roster_read_due`` is the recall flow's request: a recalled camp's
    generals land in a castle whose list nobody would otherwise open
    (g1163 2026-11-13 15:5x-16:3x recalled camps four times and never read
    where they landed). A due is consumed by the probe it mints and ignored
    once stale: the read only pops it on a complete roster, so a full page
    would otherwise keep an unbudgeted probe in front of every plan
    (g1163 2026-11-13 16:5x: roster_read_due still held オシロガ at tick
    110273).
    """
    # The recall stores a due *time*: its destination is read after the
    # recalled general has had time to walk there, not at the request tick.
    # ``routes.roster_read_due`` drops the stale entries and keeps the due
    # ones — the shared chapter-agnostic due scan (docich#5127).
    raw = mem.get('roster_read_due') or {}
    asked = routes.roster_read_due(mem)
    due = {source for source, route in routes_by.items()
           if route and len(route) >= 2
           and ((not roster_only
                 and (max_route_len is None or len(route) <= max_route_len)
                 and routes.probe_due(mem, source))
                or source in asked)}
    if not due:
        return None
    source = min(due, key=lambda c: (len(routes_by[c]),
                                     (mem.get('route_probe_read_tick') or {}).get(c, 0),
                                     c))
    if source in asked:
        raw.pop(source, None)              # one probe per recall request
    route = routes_by[source]
    purpose = ('retake' if target in lost else 'attack') if len(route) == 2 else 'move'
    return _order(mem, source, route[1], target, purpose)


def _roster_probe(mem, routes_by, target, lost):
    """Re-read a drained castle list while generals are unaccounted.

    When the country's general count exceeds ``in garrison + unknown +
    marching``, somebody is standing in a castle the plan stopped visiting.
    A drained mark is what stops the visit, so the oldest mark gets one
    re-read order ahead of reinforcement moves (never ahead of a ready
    attack); the visit either launches whoever is found or re-marks the
    castle, and the next cycle picks the next-oldest mark, rotating the tour
    through the castles (docich#3963).
    ``_drained`` already yields to a march that may still be on the road,
    so a castle expecting an arrival is not probed.
    """
    if _unaccounted(mem) <= 0:
        return None
    due = _due_probe(mem, routes_by, target, lost)
    if due is not None:
        return due
    drained = {source: (mem.get(DRAINED) or {}).get(source)
               for source, route in routes_by.items()
               if route and len(route) >= 2
               and _drained(mem, source, 'move')}
    if not drained:
        return None
    now = int(mem.get('tick') or 0)
    stale = {source: entry for source, entry in drained.items()
             if not isinstance(entry, dict) or type(entry.get('tick')) is not int
             or now - entry['tick'] >= REPROBE_MIN_TICKS}
    if not stale:
        return None
    source = min(stale, key=lambda c: (len(routes_by[c]),
                                       (stale[c] or {}).get('tick') or 0,
                                       c))
    route = routes_by[source]
    purpose = ('retake' if target in lost else 'attack') if len(route) == 2 else 'move'
    return _order(mem, source, route[1], target, purpose)


def _drained_probe(mem, routes_by, target, lost):
    """Visit the front castle when every owned castle is marked empty.

    A drained mark is cleared only by observing a general inside that castle,
    and the plan never visits a drained castle, so nothing can ever clear it:
    g1163 2026-11-12 01:2x had all three road castles drained while the country
    held 32 generals, and the plan produced no order at all. One visit per cycle
    reads the live list and either launches the mover or marks the castle empty
    again, so the position recovers by itself.
    """
    if not routes_by:
        return None
    routable = {source: route for source, route in routes_by.items()
                if route and len(route) >= 2}
    if not routable:
        return None
    if not all(_drained(mem, source, 'move') or _drained(mem, source, 'attack')
               for source in routable):
        return None                       # only the all-drained deadlock
    # Rotate: always probing the front castle left the rear ones unread forever
    # (g1163 2026-11-12 08:0x: アルマムーン held どうし+3 and the plan never looked,
    # because タオ is the nearest routable castle every time). The oldest mark is
    # read next, so every drained castle comes round again.
    marks = mem.get(DRAINED) or {}
    _, source = min((int((marks.get(source) or {}).get('tick') or 0), source)
                    for source in routable)
    route = routable[source]
    if len(route) == 2:
        purpose = 'retake' if target in lost else 'attack'
    else:
        purpose = 'move'
    return _order(mem, source, route[1], target, purpose)


# A lone attacker that lost to a nearly untouched defender cannot win alone:
# g1163 2026-11-12 sent single generals at オオキク and watched the defender read
# 18, 34 and 44 HP in a row (each fresh attacker died without denting it). Two
# marching attackers are the least that changes that outcome.
REPELLED_FLOOR_HP = 30


def _reinforcements_known(mem, source) -> bool:
    """Another owned castle holds a movable general (the hero is not one).

    With reinforcements on the map the front's last resident waits instead of
    emptying the castle (g1163 2026-11-13 18:5x: ドンドン emptied, nine
    generals went unknown, and the enemy stood next to an empty castle).
    """
    for castle in _owned(mem):
        if castle == source:
            continue
        names = _front_names(mem, castle)
        if isinstance(names, list) and any(g != NAME for g in names):
            return True
    return False







def _residents(mem, castle):
    world = _world(mem)
    garrison = world.get('garrison') or {}
    names = garrison.get(castle) if isinstance(garrison, dict) else None
    if isinstance(names, list) and names:
        return list(names)
    partial = world.get('garrison_partial') or {}
    names = partial.get(castle) if isinstance(partial, dict) else None
    return list(names) if isinstance(names, list) else []




CAPTURE_GUARD = 2               # generals kept in a castle captured moments ago
# Owner 2026-11-15/16: the one-general guard still lost ナッテ to the counter-
# attack right after every capture. Two residents make the fresh capture hold
# while the next wave stages.


FRONT_REFILL_MIN = 2            # residents the attacking castle needs to hold itself


FRONT_GUARD_WAIT = 600          # ticks a one-general front may keep the wave home

# A front repelled by a healthy defender waits for a second attacker so two
# march together. This is not the "wait for six" the owner ruled out: six is
# the wave maximum, two is the smallest wave that can finish a fresh defender.
FRONT_MASS_WAIT = 900           # ticks the pair may wait for its second general


def _front_guard_expired(mem, castle) -> bool:
    """The front stayed at one general: the hold must not freeze the road.

    A hold without an end is the same stall v706 removed from the company rule
    (g1163 2026-11-12 21:0x: 166 no-input map frames in half an hour while the
    front sat at one). Waiting is useful only while reinforcements exist.

    An expiry is sticky for the observation: ``orders`` is called several
    times per decision, and the first call used to pop the hold (allow) while
    the next re-armed it (block), so the order it had just minted vanished
    from the executed plan (g1163 2026-11-13 15:49: front_guard_timeout and
    front_guard_held for ドンドン in the same second).
    """
    holds = mem.setdefault('front_guard_hold', {})
    now = int(mem.get('tick') or 0)
    expired = mem.setdefault('front_guard_expired_tick', {})
    if expired.get(castle) == now:
        return True
    since = holds.get(castle)
    if type(since) is not int:
        holds[castle] = now
        return False
    if now - since < FRONT_GUARD_WAIT:
        return False
    holds.pop(castle, None)
    expired[castle] = now
    _record_only(mem, 'front_guard_timeout', target=castle,
                 observed_metric={'waited': now - since},
                 reason='前線が1人のまま待ち時間の上限に達したため、単独でも攻撃に出る')
    return True


def _note_front_mass_release(mem, castle, step, count):
    """Pin an expired pair wait to the sortie that confirmed it."""
    mem.setdefault('front_mass_release', {})[castle] = {
        'step': step, 'count': count, 'tick': int(mem.get('tick') or 0)}


def _front_mass_release_valid(mem, castle, count=None, step=None) -> bool:
    """The pinned timeout is live for this order and resident count.

    The release exists so cursor restoration/selection can span observations:
    the one-tick expiry receipt alone would otherwise re-arm the wait on the
    next frame. It applies only while the pinned step is either the active
    order or the same still-unstarted candidate being judged; a roster probe
    or move that runs first does not consume it, and a differently numbered
    attack never inherits it. It dies with the order, with a changed resident
    count, and is cleared by the pair-ready/ownership cleanup in ``orders``.
    """
    releases = mem.get('front_mass_release')
    row = releases.get(castle) if isinstance(releases, dict) else None
    if not isinstance(row, dict):
        return False
    if count is not None and row.get('count') != count:
        releases.pop(castle, None)
        return False
    pinned = row.get('step')
    plan = _plan_region(mem)
    status = (plan.get('orders') or {}).get(pinned)
    if status not in (None, 'pending', 'launched_unconfirmed'):
        releases.pop(castle, None)
        return False
    return step is None or pinned == step or plan.get('active') == pinned


def _front_mass_expired(mem, castle, count=None) -> bool:
    """The repelled front may stop waiting for its second attacker.

    g1163 2026-11-13 09:3x-10:5x: every attack on ナッテ went in alone and lost
    to a 32-46 HP defender while the next general was still walking. The front
    guard leaves one general home, so with two residents only one can march;
    two residents *more than* the guard can march in consecutive observations
    and hit the defender together. Bounded like the one-general guard so a
    front that cannot refill still attacks.

    A reinforcement arriving restarts the wait: g1163 2026-11-13 17:5x had two
    residents and four more walking in from オシロガ; the old timer expired
    while they marched, sent one general alone at a 71-HP defender and lost
    him. The timer now measures how long the front has sat *unchanged*.
    """
    holds = mem.setdefault('front_mass_hold', {})
    now = int(mem.get('tick') or 0)
    expired = mem.setdefault('front_mass_expired_tick', {})
    counts = mem.setdefault('front_mass_count', {})
    if count is not None:
        previous = counts.get(castle)
        if previous is not None and previous != count:
            holds.pop(castle, None)
            expired.pop(castle, None)
            (mem.get('front_mass_release') or {}).pop(castle, None)
        counts[castle] = count
    if expired.get(castle) == now:
        return True
    since = holds.get(castle)
    if type(since) is not int:
        holds[castle] = now
        return False
    if now - since < FRONT_MASS_WAIT:
        return False
    holds.pop(castle, None)
    expired[castle] = now
    _record_only(mem, 'front_mass_timeout', target=castle,
                 observed_metric={'waited': now - since},
                 reason='2人同時出撃を待つ上限に達したため、集まった将軍で攻撃に出る')
    return True



def _front_reading(mem, castle):
    """The newest resident evidence for ``castle`` and whether it is exact.

    A complete roster is exact. A full page is only a lower bound: it proves
    the visible names are present, never that the rows below the window are
    absent. The pair wait needs that distinction; treating the page as the
    roster undercounts a front whose first rows include the hero.
    """
    world = _world(mem)
    full = (world.get('garrison') or {}).get(castle)
    partial = (world.get('garrison_partial') or {}).get(castle)
    if isinstance(full, list) and isinstance(partial, list):
        tick = (world.get('garrison_tick') or {}).get(castle)
        ptick = (world.get('garrison_partial_tick') or {}).get(castle)
        if type(tick) is int and type(ptick) is int:
            return (partial, False) if ptick > tick else (full, True)
        if type(tick) is int:
            return full, True              # the page predates tick tracking
        names = max(full, partial, key=len)  # legacy/unstamped: keep v700 rule
        return names, names is full
    if isinstance(full, list):
        return full, True
    if isinstance(partial, list):
        return partial, False
    return None, False


def _front_names(mem, castle):
    """The measured resident list for ``castle`` (roster or page).

    The page can show company the last complete read did not: g1163 2026-11-12
    21:1x had ``garrison`` at ['どうし'] while the page listed どうし+3, and the
    shorter list kept the castle looking hero-only.

    The *newer* of the two wins when both carry a tick: g1163 2026-11-13
    15:0x had a complete read of two residents (キール/ロックフォール) while
    an older page still listed four names, so ``_front_names`` reported four
    and the pair wait let the attack leave only one defender.
    """
    return _front_reading(mem, castle)[0]


FRONT_ROSTER_STALE_TICKS = 600   # observations before a front's resident list is re-read


def _front_read_tick(mem, castle):
    """The newest tick of a full or partial resident read of ``castle``."""
    world = _world(mem)
    ticks = [t for t in ((world.get('garrison_tick') or {}).get(castle),
                         (world.get('garrison_partial_tick') or {}).get(castle))
             if type(t) is int]
    return max(ticks) if ticks else None


def _front_roster_stale(mem, castle) -> bool:
    """The front's resident list is too old to hold the wave on.

    g1190 2026-11-16 ch9: transfers into サヌト whose ▲ the Y view missed were
    rolled back as failed launches, yet they had arrived (the castle menu
    listed アンディーブ/ヘラ/カシュー/ショコラ/▼). The pair wait and the front
    guard count residents from the last read, and nothing re-reads a front
    castle (the tour only visits drained ones), so the wave waited on a
    16000-tick-old list of two. An unstamped reading is not judged stale.
    """
    read = _front_read_tick(mem, castle)
    if read is None:
        return False
    return int(mem.get('tick') or 0) - read > FRONT_ROSTER_STALE_TICKS


def _front_thin(mem, castle, *, target=None, lost=()) -> bool:
    """True when ``castle`` holds fewer residents than needed to attack."""
    names = _front_names(mem, castle)
    if not isinstance(names, list):
        return False                       # unread is not thin
    need = FRONT_REFILL_MIN
    if target is not None:
        purpose = 'retake' if target in lost else 'attack'
        keep = 2 if ((_flip_prone(mem, target) or _defended_recently(mem, castle))
                     and purpose != 'retake') else 1
        need = max(FRONT_REFILL_MIN, keep + 1)
        if _repelled_alone(mem, target) and not _defender_nearly_dead(mem, target):
            need = max(need, keep + 2)
    if NAME in names:
        return len([g for g in names if g != NAME]) < need
    return len(names) < need


WOUNDED_ATTACK_HP = 20          # a general this spent is not worth a sortie
FINISHING_HP = 25               # a defender this low may be finished by anyone


def finish_pending(mem) -> bool:
    """A measured near-dead defender is waiting for its finish sortie.

    Used by the optional monthly shopping: an opportunity the defender's
    heal/replacement can close must not wait behind the card planning
    (g1163 2026-11-13 22:2x: オオキク's defender sat at 3 HP through the
    month routine).
    """
    if not mechanical(mem):
        return False
    owned = _owned(mem) & set(chart.castles(mem.get('chapter') or 0))
    target = chart.corridor_next(mem.get('chapter') or 0, owned)
    return bool(target) and _defender_nearly_dead(mem, target)


def _defender_nearly_dead(mem, target) -> bool:
    """The target's last measured defender is one hit from falling.

    g1163 2026-11-13 01:0x: オオキク's defender read 3 HP; the wound guard then
    held the next attack at home. A finish beats every keep-home rule.
    g1163 2026-11-13 14:5x-15:1x: ナッテ's defender was left at 16 and then
    24 HP by the last attacks; the 10-HP bound did not mark either a finish,
    the pair wait held the next attacker, and the defender recovered. 25 HP
    is still one good hit.
    """
    record = (mem.get('castle_defenders') or {}).get(target) or {}
    panel_hp = record.get('hp') if isinstance(record, dict) else None
    if type(panel_hp) is int and panel_hp > 0:
        # A current panel reading is authoritative, even when it is *high*:
        # the defender heals or is replaced between battles, and a stale
        # 3-HP history then made the next attack a pointless finish.
        # g1163 2026-11-13 21:0x: the last attack left オオキク at 3 HP, the
        # next one (54 ticks later) faced 60 HP and lost.
        return panel_hp <= FINISHING_HP
    for row in reversed(mem.get('sortie_history') or []):
        if not isinstance(row, dict) or row.get('target') != target:
            continue
        value = row.get('enemy_hp')
        if type(value) is int:
            return 0 < value <= FINISHING_HP
    return False


def _wounded_attack(mem, castle) -> bool:
    """Nobody at the front is healthy enough to attack."""
    hp = _world(mem).get('general_hp') or {}
    if not isinstance(hp, dict):
        return False
    names = _front_names(mem, castle) or []
    if not names:
        return False
    best = 0
    for name in names:
        row = hp.get(name) if isinstance(hp.get(name), dict) else {}
        value = row.get('hp')
        # An unobserved resident might be healthy: do not block the entire
        # front based on a low reading from only some of its generals.
        if type(value) is not int or value <= 0:
            return False
        best = max(best, value)
    if best <= 0 or best > WOUNDED_ATTACK_HP:
        return False
    _record_only(mem, 'front_wounded', target=castle,
                 observed_metric={'best_hp': best, 'threshold': WOUNDED_ATTACK_HP,
                                  'residents': list(names)[:8]},
                 reason='前線で最も元気な将軍でも攻撃に足るHPがないため、装復・交代を待つ')
    return True


def _captured_recently(mem, castle) -> bool:
    """This castle changed hands to us inside the flip window."""
    now = int(mem.get('tick') or 0)
    captured_at = None
    for row in mem.get('sortie_history') or ():
        if not isinstance(row, dict) or row.get('target') != castle:
            continue
        tick = row.get('tick')
        if type(tick) is not int:
            continue
        if row.get('outcome') == 'won':
            captured_at = tick
        elif captured_at is not None and tick > captured_at:
            captured_at = None
    return captured_at is not None and now - captured_at <= FLIP_WINDOW_TICKS


def _capture_guard_short(mem, castle) -> bool:
    """This castle was captured just now and holds only the guard.

    Emptying it lets the enemy walk back in (the flip the road kept paying
    for). A measured list is the only evidence; an unread castle is not empty.
    """
    now = int(mem.get('tick') or 0)
    captured_at = None
    for row in mem.get('sortie_history') or ():
        if not isinstance(row, dict) or row.get('target') != castle:
            continue
        tick = row.get('tick')
        if type(tick) is not int:
            continue
        if row.get('outcome') == 'won':
            captured_at = tick
        elif captured_at is not None and tick > captured_at:
            captured_at = None             # lost again: not a fresh capture
    if captured_at is None or now - captured_at > FLIP_WINDOW_TICKS:
        return False
    world = _world(mem)
    garrison = world.get('garrison') or {}
    names = garrison.get(castle) if isinstance(garrison, dict) else None
    if not isinstance(names, list):
        partial = world.get('garrison_partial') or {}
        names = partial.get(castle) if isinstance(partial, dict) else None
    if not isinstance(names, list) or len(names) > CAPTURE_GUARD:
        return False
    _record_only(mem, 'capture_guard_held', target=castle,
                 observed_metric={'residents': list(names)[:8], 'keep': CAPTURE_GUARD},
                 reason='取ったばかりの城を空にすると奪い返されるため、この城からの移動は控える')
    return True


def _repelled_alone(mem, target) -> bool:
    """The last attack on this castle lost against a barely-damaged defender."""
    history = [h for h in (mem.get('sortie_history') or [])
               if isinstance(h, dict) and h.get('target') == target]
    if not history:
        return False
    last = history[-1]
    enemy_hp = last.get('enemy_hp')
    return (last.get('outcome') == 'lost' and type(enemy_hp) is int
            and enemy_hp >= REPELLED_FLOOR_HP)


FLIP_WINDOW_TICKS = 900    # a capture lost again inside this window is a flip
DEFENSE_WINDOW_TICKS = 900  # ticks a just-attacked front keeps two home


def _defended_recently(mem, castle) -> bool:
    """The enemy attacked this castle inside the defence window.

    Set by the せめこまれました observation (battle.py). g1163 2026-11-13:
    オオキク was retaken at 14:05 and counter-attacked from 14:15; the attack
    on ナッテ left one defender and the castle was lost again.
    """
    tick = (mem.get('defense_seen') or {}).get(castle)
    return (type(tick) is int
            and 0 <= int(mem.get('tick') or 0) - tick <= DEFENSE_WINDOW_TICKS)


def _flip_prone(mem, target) -> bool:
    """This castle was captured and lost again almost at once.

    g1163 2026-11-12 09:54/09:56: ドンドン was taken and lost again two minutes
    later, twice in the same afternoon. A lone attacker captures, moves on (or
    falls), and the enemy walks straight back in — the castle changes hands
    without the road advancing. Waiting for a second marching attacker costs a
    little time; losing the general and the castle costs both.
    """
    history = [h for h in (mem.get('sortie_history') or [])
               if isinstance(h, dict) and h.get('target') == target
               and type(h.get('tick')) is int]
    if len(history) < 2:
        return False
    last, before = history[-1], history[-2]
    if last.get('outcome') != 'lost' or before.get('outcome') != 'won':
        return False
    return 0 <= last['tick'] - before['tick'] <= FLIP_WINDOW_TICKS


HERO_POST_HOPS = 3          # the hero stands this many castles from the target
# docich: owner 2026-11-15 — 一つ敵城を落としたら前線を一つあげられるので、主人公の
# いる城も一つ上がる. The post rule can only move a hero it can name: a departure
# deletes him from the source roster and the destination roster is only read by
# a later castle visit, so an unread arrival leaves the hero unnamed and the
# advance silently stops. The belief below bridges that gap, and the bounded
# read below re-binds him when even the belief is gone.
HERO_POST = 'hero_post'
HERO_LOCATE = 'hero_locate'
HERO_POST_TTL = 7200        # observations a departed hero's destination stays believed
HERO_LOCATE_BUDGET = 4      # castle-list visits a chapter may spend looking for the hero
HERO_LOCATE_SPACING = 240   # ticks between two hero-locating visits


def _believed_hero(mem):
    """The owned castle the hero was last sent to, while nothing refutes it.

    Only a corridor departure or a measured roster writes this, and it is
    dropped as soon as a live list misses him there (``hero_absent``), the
    castle stops being ours, he is marching, or he is marked unknown.
    """
    post = mem.get(HERO_POST)
    if not isinstance(post, dict):
        return None
    castle, tick = post.get('castle'), post.get('tick')
    chapter = mem.get('chapter') or 0
    if (not isinstance(castle, str) or type(tick) is not int
            or castle not in chart.castles(chapter) or castle not in _owned(mem)
            or NAME in _en_route(mem)[0]
            or NAME in (_world(mem).get('general_location_unknown') or ())):
        return None
    if int(mem.get('tick') or 0) - tick > HERO_POST_TTL:
        return None
    return castle


def note_hero_post(mem, castle, *, tick=None):
    """Record where the hero is believed to stand (departure or live list)."""
    if not isinstance(castle, str) or not castle:
        return
    mem[HERO_POST] = {'castle': castle,
                      'tick': int((mem.get('tick') or 0) if tick is None else tick)}


def clear_hero_post(mem):
    mem.pop(HERO_POST, None)


def _hero_locate_order(mem, routes_by, target, lost, visited=()):
    """Read one castle list to find a hero nobody has named.

    g1163's chapter 9 reached five owned castles with every recorded roster
    empty: nothing had read the front castle since before it was taken, so the
    post rule saw no hero on any observation and never moved him. The visit is
    an ordinary march order (a staffed castle sends somebody, an empty one is
    re-marked), placed once per ``HERO_LOCATE_SPACING`` inside a small budget;
    the castle the hero should hold is read first, then the front, then the
    rear.
    """
    if _hero_castle(mem) or _believed_hero(mem) or NAME in _en_route(mem)[0]:
        return None
    if _unaccounted(mem) <= 0:
        return None      # the headcount does not prove anybody is missing
    now = int(mem.get('tick') or 0)
    state = mem.get(HERO_LOCATE)
    if not isinstance(state, dict) or state.get('month') != mem.get('month'):
        state = mem[HERO_LOCATE] = {'month': mem.get('month'), 'count': 0, 'tick': None}
    if state.get('tick') == now and isinstance(state.get('order'), dict):
        return state['order']          # same observation: reuse the minted step
    if int(state.get('count') or 0) >= HERO_LOCATE_BUDGET:
        return None
    last = state.get('tick')
    if type(last) is int and now - last < HERO_LOCATE_SPACING:
        return None
    routable = {source: route for source, route in routes_by.items()
                if route and len(route) >= 2}
    # A castle an order already visits is read by that visit; a second order
    # from it would only spend another sortie on the same list.
    routable = {source: route for source, route in routable.items()
                if source not in visited}
    if not routable:
        return None
    read = _world(mem).get('garrison_tick')
    if not isinstance(read, dict):
        read = {}

    def fresh(castle):
        tick = read.get(castle)
        return type(tick) is int and now - tick < HERO_LOCATE_SPACING

    # The post first (that is where a working rule keeps him), then the front
    # he may have been left in, then the rear castles.
    post_len = 2 if (mem.get('chapter') or 0) == 9 else HERO_POST_HOPS
    candidates = sorted(
        (source for source in routable if not fresh(source)),
        key=lambda source: (0 if len(routable[source]) == post_len
                            else 1 if len(routable[source]) == 2 else 2,
                            len(routable[source]), source))
    if not candidates:
        return None
    source = candidates[0]
    route = routable[source]
    purpose = ('retake' if target in lost else 'attack') if len(route) == 2 else 'move'
    order = _order(mem, source, route[1], target, purpose)
    order['hero_locate'] = True
    order['note'] = f'第9話: 主人公の所在を確認するため{source}の将軍一覧を読む'
    state.update(count=int(state.get('count') or 0) + 1, tick=now, order=order, castle=source)
    _record_only(mem, 'hero_locate_order', chart_step=order['step'], castle=source,
                 observed_metric={'reads': int(state['count']), 'budget': HERO_LOCATE_BUDGET},
                 reason='主人公の城を記録から特定できないため、自城の一覧を読んで所在を確認する')
    return order


def _hero_post_order(mem, routes_by, hero_at, wave):
    """Move the hero to one road castle behind the front, never past it.

    Owner 2026-11-12: 主人公は前線の自城一つ前の自城に常駐したほうが良い。
    新しく将軍をやとったときに常に主人公のいる後方から送ることになる。
    The hero therefore walks forward only while he is behind that post, stays
    when he is on it, and steps back one hop when a previous wave left him in
    the front castle itself (where a recruit would arrive under the enemy).
    """
    if not hero_at or hero_at not in routes_by or _hero_moved(mem, wave):
        return None
    dists = {source: len(route) for source, route in routes_by.items() if route}
    here = dists.get(hero_at)
    if here is None:
        return None
    # Owner 2026-11-16: ボスフェーズのみ最前線の「イデ」に主人公をおいてよい —
    # once every road castle is ours the post advances to the front itself,
    # so the hero gathers at イデ！ with the wave instead of staying behind.
    chapter = mem.get('chapter') or 0
    boss_phase = (bool(chart.corridor(chapter))
                  and chart.corridor_next(chapter, _owned(mem)) is None)
    # Owner 2026-11-24: in chapter 9 the hero follows the captured castle to
    # the front itself, not one castle behind it.
    if chapter == 9:
        post = min(dists.values())
    else:
        post = (min(dists.values()) if boss_phase
                else next((d for d in sorted(set(dists.values())) if d >= HERO_POST_HOPS), None))
    if post is None:
        return None                       # only the front and the target: stay
    if here > post:
        return _order(mem, hero_at, routes_by[hero_at][1], routes_by[hero_at][-1],
                      'move', hero=True)
    if here < post:
        behind = next((source for source, d in dists.items() if d == here + 1), None)
        if behind is None:
            return None
        return _order(mem, hero_at, behind, routes_by[hero_at][-1], 'move', hero=True)
    return None                           # already posted


def _record_only(mem, decision, **fields):
    """Record a decision without touching the plan (corridor holds)."""
    from ..decision_log import _record
    _record(mem, decision, **fields)


def _order(mem, source, hop, target, purpose, hero=False):
    cards = []
    strong_kit = False
    if not hero and purpose in ('attack', 'retake') and mem.get('chapter') == 9:
        stock = mem.get('card_stock')
        if isinstance(stock, dict) and stock:
            from .replan import _strong_stock_kit
            strong = _strong_stock_kit(mem, stock)
            if strong:
                cards = list(strong)
                strong_kit = True
    order = {'step': _step(mem, source, hop, 'h' if hero else ''), 'general': chart_adjust.PROBE_GENERAL,
             'source': source, 'target': hop, 'cards': cards, 'after': None,
             'purpose': purpose, 'source_probe': True, 'corridor': True,
             'note': (f'第9話: {source}から{target}へ最大{SQUAD}人' if hop == target
                      else f'第9話: {target}の手前{hop}へ{source}から最大{SQUAD}人移動')}
    if strong_kit:
        order['corridor_strong_kit'] = True
    if hero:
        order.update(corridor_hero=True, note=f'第9話: 城を取ったため主人公を{source}から{hop}へ進める')
    return order


def hero_absent(mem):
    """The hero order's live list did not show him: drop it for this wave."""
    wave = mem.get(WAVE)
    if isinstance(wave, dict):
        wave['hero_absent'] = True
    # The castle the belief named did not hold him, so the belief is refuted:
    # keep it and every later wave would order the same impossible move
    # instead of looking for him (owner 2026-11-15).
    clear_hero_post(mem)
