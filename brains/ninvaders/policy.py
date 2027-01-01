"""nInvaders baseline policy: the seed the LLM improvement loop rewrites.

Contract (docich.ninvaders.sandbox): ``decide(obs, state) -> list[str]`` with keys
"Left" / "Right" / "Space".  ``state`` is a dict that persists for one match.
``obs`` comes from the trusted parser (docich.ninvaders.frame.parse):
  player [x, y] (x = cannon centre) | None, player_hit, bombs / missiles /
  aliens (centres) / barriers as [x, y] lists, ufo, score, level, lives, tick, text.

Measured on the real game (2026-09-19):
  * the cannon moves ~2 columns per Left/Right key; one missile at a time;
  * ``:`` is an alien bomb, falling ~8 rows/s (0.8 rows per 0.1 s tick);
  * ``!`` is our own missile (never a threat);
  * a missile fired from under a barrier is wasted and erodes the barrier.
"""
import math

CANNON_HALF = 2          # '/-^-\' spans centre-2 .. centre+2
STEP = 2                 # columns per key press
LEFT_EDGE, RIGHT_EDGE = 2, 77
TICK_S = 0.1
BOMB_ROWS_PER_TICK = 8.2 * TICK_S
REACT_TICKS = 16         # only care about bombs arriving within this many ticks
SAFE_GAP = CANNON_HALF + 1


def _ticks_to_go(bomb_y, cannon_y):
    return max(0.0, (cannon_y - bomb_y) / BOMB_ROWS_PER_TICK)


def _steps(px, nx):
    return int(math.ceil(abs(nx - px) / STEP))


def _dodge(px, py, bombs):
    """(move, active).  Nearest column every incoming bomb misses, reachable in time."""
    threats = []
    for bx, by in bombs:
        if by > py:
            continue
        t = _ticks_to_go(by, py)
        if t <= REACT_TICKS:
            threats.append((bx, t))
    if not threats or all(abs(bx - px) > SAFE_GAP for bx, _ in threats):
        return None, False
    best = None
    for nx in range(LEFT_EDGE, RIGHT_EDGE + 1):
        if any(abs(bx - nx) <= SAFE_GAP for bx, _ in threats):
            continue
        s = _steps(px, nx)
        if any(s + 1 > t for bx, t in threats if abs(bx - px) <= SAFE_GAP):
            continue
        if best is None or s < best[0]:
            best = (s, nx)
    if best is None:  # nowhere safe in time: run from the closest bomb
        bx = min(threats, key=lambda b: abs(b[0] - px))[0]
        if px >= bx and px < RIGHT_EDGE:
            return "Right", True
        return ("Left" if px > LEFT_EDGE else "Right"), True
    _, nx = best
    if nx == px:
        return None, True
    return ("Right" if nx > px else "Left"), True


def _formation_direction(aliens, state, level, score):
    """Track the horizontal direction of the invader formation for one match.

    The trusted parser sees individual alien centres.  A small translation of
    the whole set is therefore enough to infer direction without knowing the
    upstream phase counter.  Killed aliens only reduce overlap; a level/score
    reset discards the stale formation entirely.  The fastest upstream cadence
    can move five columns during one 0.1s policy tick, so the ±6 column window
    keeps that fastest translation plus a small capture-timing margin visible.
    A temporarily missing score is not a new-match signal: resetting direction
    on every such frame would repeatedly turn the cannon back to the default
    rightward lead even though the formation itself is still being tracked.
    """
    current = sorted(x for x, _ in aliens)
    previous = state.get("alien_cols")
    direction = state.get("alien_direction", 1)
    score_value = (
        score if isinstance(score, int) and not isinstance(score, bool) else None
    )
    previous_score = state.get("score")
    previous_score_value = (
        previous_score
        if isinstance(previous_score, int) and not isinstance(previous_score, bool)
        else None
    )
    score_reset = (
        score_value is not None
        and previous_score_value is not None
        and score_value < previous_score_value
    )
    if (not current or not previous or state.get("level") != level
            or score_reset):
        direction = 1
    else:
        best_shift = 0
        best_overlap = -1
        current_set = set(current)
        for shift in range(-6, 7):
            overlap = sum(1 for x in previous if x + shift in current_set)
            if overlap > best_overlap or (
                overlap == best_overlap and abs(shift) < abs(best_shift)
            ):
                best_shift = shift
                best_overlap = overlap
        if best_shift > 0:
            direction = 1
        elif best_shift < 0:
            direction = -1
    state["alien_cols"] = current
    state["alien_direction"] = direction
    state["level"] = level
    if score_value is not None:
        state["score"] = score_value
    return direction


def _lead_x(x, y, py, direction, alien_count, level, min_x, max_x):
    """Column where this alien should be when a newly fired missile arrives.

    Upstream runs at 50 timer ticks/s.  The player missile advances one row
    every two ticks (25 rows/s), while the formation moves one column every
    ``weite + 1`` ticks with the same integer ``weite`` recurrence as the real
    game.  Real frames show that the outermost alien centres reach columns 1
    and 76 exactly before the formation reverses.  Reflect the shared formation
    shift inside those bounds instead of clamping each alien independently:
    near an edge, a shot fired for a multi-row climb can arrive after the
    formation has already turned back toward the centre.
    """
    level = level if isinstance(level, int) and level > 0 else 1
    shipnum = max(1, alien_count)
    weite = int((shipnum + 10 - level * 5 + 5) / 10)
    if weite < 0:
        weite = 0
    flight_seconds = max(0.0, (py - y) / 25.0)
    period_seconds = (weite + 1) / 50.0
    distance = direction * flight_seconds / period_seconds
    # Parser noise can place the visible survivor bounds just outside the two
    # physical reflection columns.  Using those raw bounds would put the
    # triangular wave's zero-distance start outside its interval and create a
    # spurious lead even for a horizontally stationary formation.
    min_x = max(1, min_x)
    max_x = min(76, max_x)
    left = 1 - min_x
    right = 76 - max_x
    width = right - left
    if width <= 0:
        shift = 0
    else:
        # Fold the travelled distance into a triangular wave over the shift
        # interval [left, right].  Starting at shift zero keeps the mid-field
        # case identical to the unreflected lead calculation.
        start = -left
        period = width * 2
        phase = (start + distance) % period
        shift = (phase if phase <= width else period - phase) + left
    future = x + shift
    return max(0, min(77, int(round(future))))


# Alien scores in units of 50 points.  The upstream scoring rule grants one
# extra life only when the total score is exactly divisible by 6000 (120 of
# these units); because a whole wave is worth 140 units, careful ordering can
# hit that exact boundary at least once in essentially every wave.
BONUS_PERIOD_UNITS = 120
BOTTOM_TO_TOP_VALUES = (2, 2, 3, 3, 4)
EMPTY_COLUMN = 5


def _column_suffixes(obs):
    """Column-stage counts inferred from the number of survivors per lane.

    Aliens in a formation column share x exactly and can only be hit from the
    bottom row upward.  The original bottom-to-top score sequence is always
    blue/blue/green/green/red (2/2/3/3/4 in units of 50 points), so the number
    of surviving aliens in a lane identifies its next scoring stage without
    depending on level-specific sprite art.  This also keeps the policy robust
    when a bomb glyph temporarily overlaps alien artwork.
    """
    columns = {}
    for x, _y in obs.get("aliens") or []:
        columns[x] = columns.get(x, 0) + 1
    counts = [0] * 6
    target_x_by_stage = {}
    for x, survivors in columns.items():
        if not 1 <= survivors <= 5:
            return None
        stage = 5 - survivors
        counts[stage] += 1
        target_x_by_stage.setdefault(stage, set()).add(x)
    return tuple(counts), target_x_by_stage


def _bonus_stages(counts, score):
    """Choose which exposed column stage gives the most exact 6000-point hits.

    There are only six column suffixes, so the exact dynamic program over the
    ten-column state vector has at most 3003 states per score residue.  The
    objective first maximizes exact extra-life hits remaining in the wave and
    then reaches the first such hit in as few shots as possible.  Score and
    alien values are both exact multiples of 50, making the modular state
    small and exact.
    """
    if not isinstance(score, int) or score < 0 or score % 50:
        return None
    residue = (score // 50) % BONUS_PERIOD_UNITS
    memo = {}

    def solve(state, r):
        key = (state, r)
        if key in memo:
            return memo[key]
        best_rank = None
        best_stages = []
        best_hits = 999
        for stage in range(EMPTY_COLUMN):
            if not state[stage]:
                continue
            value = BOTTOM_TO_TOP_VALUES[stage]
            nr = (r + value) % BONUS_PERIOD_UNITS
            exact = 1 if nr == 0 else 0
            nxt = list(state)
            nxt[stage] -= 1
            nxt[stage + 1] += 1
            future = solve(tuple(nxt), nr)
            bonuses = exact + future[0]
            shots = 1 if exact else (1 + future[1] if future[0] else 999)
            rank = (bonuses, -shots)
            if best_rank is None or rank > best_rank:
                best_rank = rank
                best_stages = [stage]
                best_hits = shots
            elif rank == best_rank:
                best_stages.append(stage)
                best_hits = min(best_hits, shots)
        if best_rank is None:
            best_rank = (0, -999)
        result = (best_rank[0], best_hits, tuple(best_stages))
        memo[key] = result
        return result

    return solve(tuple(counts), residue)[2]


def _bonus_target_xs(obs, state):
    parsed = _column_suffixes(obs)
    if parsed is None:
        return None
    counts, target_x_by_stage = parsed
    cache_key = (counts, obs.get("score"))
    if state.get("bonus_cache_key") == cache_key:
        stages = state.get("bonus_cache_stages")
    else:
        stages = _bonus_stages(counts, obs.get("score"))
        state["bonus_cache_key"] = cache_key
        state["bonus_cache_stages"] = stages
    if not stages:
        return None
    out = set()
    for stage in stages:
        out.update(target_x_by_stage.get(stage) or ())
    return out or None


def _aim(aliens, px, py, state, level, score, preferred_xs=None, direction=None):
    """(move, aligned) against the target's led firing column.

    A missed shot costs the whole climb of the one missile the game allows in
    flight.  ``aligned`` therefore means the cannon is already in the lane where
    the selected alien is predicted to arrive, not merely that some alien is
    visible above the cannon.  The caller fires only in that state; shooting
    while still walking to the lane would usually waste the missile.  It also
    withholds fire while a bomb dodge is moving the cannon, both because the
    measured lane would be left before the key batch ends and because an
    interleaved non-move key resets the upstream turbo movement state.
    ``direction`` is optional because direct unit tests exercise this helper
    alone; the production caller passes the direction already updated for the
    current frame so dodge ticks do not create a translation-tracking gap.
    """
    if not aliens:
        return None, False
    if direction is None:
        direction = _formation_direction(aliens, state, level, score)
    min_x = min(x for x, _ in aliens)
    max_x = max(x for x, _ in aliens)
    lane_bottom = {}
    for x, y in aliens:
        if x not in lane_bottom or y > lane_bottom[x]:
            lane_bottom[x] = y
    aim_bottom = lane_bottom
    if preferred_xs:
        preferred = {x: y for x, y in lane_bottom.items() if x in preferred_xs}
        if preferred:
            aim_bottom = preferred
    led = [
        (_lead_x(x, y, py, direction, len(aliens), level, min_x, max_x), y)
        for x, y in aim_bottom.items()
    ]
    # A missile cannot pass through the lowest survivor in its lane, so an
    # upper-row alien in that same column is not yet a hittable target.  Its
    # shorter predicted flight time can otherwise win the distance/row score
    # and make the cannon wait in a lane whose first possible victim is the
    # lower alien.  Target only the bottom survivor of each column while the
    # formation speed still uses the full alien count.
    # Lower aliens are the ones that end the game; near columns are cheaper to
    # reach.  Compare the cannon against the led firing column, not the alien's
    # already stale current column.
    tx, _ = min(led, key=lambda a: abs(a[0] - px) - 0.75 * a[1])
    if abs(tx - px) <= 1:
        return None, True
    return ("Right" if tx > px else "Left"), False


def _blocked_by_barrier(barriers, px, py):
    return any(bx == px and by < py for bx, by in barriers)


def decide(obs, state):
    player = obs.get("player")
    if not player or obs.get("player_hit"):
        return []
    px, py = player
    state["ticks"] = state.get("ticks", 0) + 1
    direction = None
    if obs["aliens"]:
        # Keep the translation track alive while dodging.  Otherwise several
        # avoidance ticks can move the formation beyond the matching window,
        # making the next aiming tick infer the opposite direction or lose the
        # edge-reversal phase exactly when the formation is fastest.
        direction = _formation_direction(
            obs["aliens"], state, obs.get("level"), obs.get("score")
        )
    move, dodging = _dodge(px, py, obs["bombs"])
    aligned = False
    if not dodging:
        move, aligned = _aim(
            obs["aliens"], px, py, state, obs.get("level"), obs.get("score"),
            preferred_xs=_bonus_target_xs(obs, state), direction=direction,
        )
    keys = []
    if move:
        keys.append(move)
    if (
        aligned
        and not obs["missiles"]
        and not _blocked_by_barrier(obs["barriers"], px, py)
    ):
        keys.append("Space")
    return keys
