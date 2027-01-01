"""BSD robots resolver (token-free).

Board layout (from the pane capture)::

    +--------------------------------------------------+ Directions: ...
    |   ...  @  ...  +  ...  *  ...                    | Commands: ...
    +--------------------------------------------------+ Score: 0

Rules implemented (bsdgames robots):

- The player ``@`` moves one cell in 8 directions (``h j k l y u b n``),
  may wait one turn in place (``.``) or teleport to a random free cell
  (``t``).  ``w`` is bsdgames' "wait for end" fast-forward and is fatal
  unless the level clears exactly on that turn: the resolver never sends
  it (verified empirically on the production pane, 2026-09-05).
- Every turn each live robot ``+`` moves one cell toward the player
  (both axes independently).
- A robot stepping onto a robot or onto junk ``*`` dies into junk (score).
- A robot stepping onto the player kills the player (match over).
- Junk is impassable for the player and stepping onto a robot's cell is
  suicide.

Policy: never die.  Prefer moves that trigger robot collisions (each
collision removes robots from the board), then keep distance from robots
and keep escape options; wait when safe (converging robots collide on
their own); teleport only when no safe move exists.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

Cell = tuple[int, int]

DIRECTIONS: dict[str, Cell] = {
    "h": (-1, 0),
    "l": (1, 0),
    "k": (0, -1),
    "j": (0, 1),
    "y": (-1, -1),
    "u": (1, -1),
    "b": (-1, 1),
    "n": (1, 1),
}

DEFAULT_STRATEGY: dict[str, "float | bool"] = {
    "w_dist": 5.0,        # score per cell of nearest-robot distance
    "w_near": 8.0,        # penalty per robot within danger_radius
    "danger_radius": 2.0,
    "w_mob": 2.5,         # score per safe escape option after the move
    "w_edge": 3.0,        # penalty per missing border cell of clearance
    "w_wait": 0.5,        # tie-break bonus for waiting (robots collide on their own)
    "w_junk": 2.0,        # score per permanent junk cell adjacent at the horizon
    "teleport_when_trapped": True,
}

WAIT_KEY = "."  # single-turn wait ('w' is the fatal wait-for-end fast-forward)

# bsdgames awards exactly 10 points per robot (ROB_SCORE in robots.h).  The
# retired one-ply policy used a larger heuristic collision weight because it
# could not see beyond the next turn; the multi-turn lookahead below must
# instead use the game's real reward units, or it overpays for a collision
# that leaves the player in a dead corridor just outside the search horizon.
ROBOT_SCORE = 10.0
# Clearing a wave has no immediate score bonus, but it unlocks every later
# wave.  Even the next wave is worth 100-400 points in robot kills, and later
# waves compound that opportunity, so a forced clear is worth more than the
# robots remaining in the current wave.  The depth-dependent term prefers the
# shorter of two forced clears.  Depth 3 is the measured production trade-off:
# it is deep enough to see collision set-ups and corridors that become fatal
# after the first move, while staying near or below an eighth of the 800ms
# production decision interval even in crowded fixed-seed headless positions.
LOOKAHEAD_DEPTH = 3
CLEAR_VALUE = 500.0
CLEAR_SPEED_VALUE = 50.0

_ROW_RE = re.compile(r"^\|(.*?)\|")
_SCORE_RE = re.compile(r"\bScore:\s*(\d+)")
_OVER_RE = re.compile(r"Another game|got you|quitter", re.IGNORECASE)


@dataclass
class Board:
    width: int
    height: int
    player: Cell
    robots: list[Cell]
    junk: list[Cell]
    score: int | None
    game_over: bool


def parse_board(text: str) -> Board | None:
    """Parse the pane text into a Board, or None when it is not a robots board.

    The right-hand panel (Directions/Commands/Legend/Score) is ignored; only
    the ``|...|`` rows are treated as board content.  A pane without exactly
    one ``@`` is not a playable board (presentation logs, transition frames).
    """
    rows: list[str] = []
    score = None
    for line in text.splitlines():
        m = _ROW_RE.match(line)
        if m:
            rows.append(m.group(1))
            continue
        if score is None:
            ms = _SCORE_RE.search(line)
            if ms:
                score = int(ms.group(1))
    if len(rows) < 3:
        return None
    width = max(len(row) for row in rows)
    if width < 5:
        return None
    player = None
    robots: list[Cell] = []
    junk: list[Cell] = []
    for y, row in enumerate(rows):
        for x, ch in enumerate(row):
            if ch == "@":
                if player is not None:
                    return None
                player = (x, y)
            elif ch == "+":
                robots.append((x, y))
            elif ch == "*":
                junk.append((x, y))
    if player is None:
        return None
    return Board(
        width=width,
        height=len(rows),
        player=player,
        robots=robots,
        junk=junk,
        score=score,
        game_over=bool(_OVER_RE.search(text)),
    )


def game_over(text: str) -> bool:
    """True when the pane shows the end-of-match prompt (raw-text check)."""
    return bool(_OVER_RE.search(text))


def score_from_text(text: str) -> int | None:
    m = _SCORE_RE.search(text)
    return int(m.group(1)) if m else None


def decide(text: str, strategy: dict | None = None) -> list[str]:
    """Return the keys to send for this pane text (empty = send nothing)."""
    st = dict(DEFAULT_STRATEGY)
    if strategy:
        st.update({k: v for k, v in strategy.items() if k in st})
    # The end-of-match prompt is checked on the raw text first: transition
    # frames (e.g. the "Teleport!" redraw) drop the '@' and do not parse.
    if game_over(text):
        return ["y"]
    board = parse_board(text)
    if board is None:
        return []
    if not board.robots:
        return ["."]  # level cleared: nudge the game to spawn the next wave
    key = _choose_move(board, st)
    if key is None and st["teleport_when_trapped"]:
        return ["t"]
    return [key] if key is not None else []


def _sign(v: int) -> int:
    return (v > 0) - (v < 0)


def _step_toward(robot: Cell, target: Cell) -> Cell:
    return (robot[0] + _sign(target[0] - robot[0]), robot[1] + _sign(target[1] - robot[1]))


def _manhattan(a: Cell, b: Cell) -> int:
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def _chebyshev(a: Cell, b: Cell) -> int:
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]))


def _simulate_detail(
    robots: list[Cell], junk: set[Cell], target: Cell
) -> tuple[list[Cell], int, set[Cell], int]:
    """One simultaneous robot step, including the cells that become junk.

    Upstream resolves robots in its internal array order as each one moves,
    but the pane exposes only occupied cells and not that order.  The search
    therefore uses the order-independent simultaneous aggregation shown here;
    fixed-seed matches below measure the resulting policy rather than claiming
    a byte-for-byte replay of upstream internals.  A third robot stepping
    into a cell where two robots collide on that same turn dies as well, and
    all such occupied collision cells become impassable junk before the next
    player move.  The lookahead needs those cells: reusing the pre-turn junk
    set would let a simulated robot walk through a heap that was created one
    turn earlier.
    """
    counts: dict[Cell, int] = {}
    hits = 0
    for r in robots:
        p = _step_toward(r, target)
        if p == target:
            hits += 1
            continue
        counts[p] = counts.get(p, 0) + 1
    survivors: list[Cell] = []
    killed = 0
    killed_cells: set[Cell] = set()
    for p, n in counts.items():
        if n >= 2 or p in junk:
            killed += n
            killed_cells.add(p)
        else:
            survivors.append(p)
    return survivors, killed, killed_cells, hits


def _simulate(robots: list[Cell], junk: set[Cell], target: Cell) -> tuple[list[Cell], int, int]:
    """One simultaneous robot step toward ``target``.

    Returns (surviving robot positions, robots killed by collisions or junk,
    robots that land on ``target``).  Robots landing on ``target`` hit the
    player: they are lethal, never scored as collision kills.
    """
    survivors, killed, _killed_cells, hits = _simulate_detail(robots, junk, target)
    return survivors, killed, hits


def _stationary_wait_clears(robots: list[Cell], junk: set[Cell], target: Cell) -> bool:
    """Whether doing nothing at ``target`` kills every remaining robot.

    The one-step safety simulation is intentionally conservative: a cell
    diagonally adjacent to a robot is not a usable escape even if waiting in
    place is safe.  In the endgame those two questions must stay separate,
    because the winning line is often to stand beyond a junk heap while the
    last robot walks onto it.  Since the robots deterministically close on a
    stationary target on both axes, this bounded replay ends in a collision,
    a junk death, or a hit on the player; it cannot loop indefinitely.

    Callers must keep this proof in the one/two-robot endgame.  With three or
    more robots a collision can leave survivors while also creating new junk;
    this helper deliberately does not model that extra junk because the
    endgame cases that use it either leave one pursuer or clear both robots.
    """
    survivors = list(robots)
    if not survivors:
        return True
    # A surviving robot's Chebyshev distance to the stationary target closes
    # by one each turn unless it dies first, so the initial farthest distance
    # is an exact bound for this replay on any board size.
    max_steps = max(_chebyshev(robot, target) for robot in survivors) + 1
    for _ in range(max_steps):
        if not survivors:
            return True
        survivors, _killed, hits = _simulate(survivors, junk, target)
        if hits:
            return False
    return False


def _transitions(
    robots: list[Cell], junk: set[Cell], player: Cell, width: int, height: int
) -> list[tuple[str, Cell, list[Cell], int, set[Cell]]]:
    """Legal player moves and their modeled post-turn states.

    The upstream game rejects a move onto an occupied cell and then advances
    every robot one king-step toward the chosen player cell.  It is turn-based,
    so wall-clock input latency does not belong in the model: the policy below
    is a small depth-limited search over these modeled transitions.
    """
    robot_set = set(robots)
    out: list[tuple[str, Cell, list[Cell], int, set[Cell]]] = []
    for key, (dx, dy) in [(WAIT_KEY, (0, 0))] + list(DIRECTIONS.items()):
        target = (player[0] + dx, player[1] + dy)
        if not (0 <= target[0] < width and 0 <= target[1] < height):
            continue
        if target in junk or target in robot_set:
            continue
        survivors, killed, killed_cells, hits = _simulate_detail(robots, junk, target)
        if hits:
            continue
        out.append((key, target, survivors, killed, junk | killed_cells))
    return out


def _leaf_value(
    robots: list[Cell], junk: set[Cell], player: Cell, st: dict, width: int, height: int
) -> float:
    """Static safety value used only at the fixed search horizon.

    Modeled kills and forced clears are scored by the search itself.  The leaf
    therefore carries only positional information the horizon cannot see:
    distance from the nearest pursuer, crowding, and the number of king-wise
    escape cells that no surviving robot can capture immediately.  Junk
    adjacency remains useful beyond the horizon because heaps are permanent
    terrain even when no robot reaches them inside three turns.  The older
    straight-ray lure bonus is deliberately absent here: robots move by
    independently closing x/y distance rather than following a geometric ray,
    and exact fixed-seed comparisons did not sustain that approximation.
    """
    if not robots:
        return CLEAR_VALUE
    dmin = min(_manhattan(player, r) for r in robots)
    nclose = sum(1 for r in robots if _manhattan(player, r) <= int(st["danger_radius"]))
    mob = 0
    for dx, dy in DIRECTIONS.values():
        n = (player[0] + dx, player[1] + dy)
        if 0 <= n[0] < width and 0 <= n[1] < height and n not in junk:
            if all(_chebyshev(n, r) > 1 for r in robots):
                mob += 1
    clear = min(player[0], width - 1 - player[0], player[1], height - 1 - player[1])
    value = st["w_dist"] * dmin - st["w_near"] * nclose + st["w_mob"] * mob
    if clear < 2:
        value -= st["w_edge"] * (2 - clear)
    value += st["w_junk"] * sum(
        1
        for dx, dy in DIRECTIONS.values()
        if (player[0] + dx, player[1] + dy) in junk
    )
    return value


def _future_value(
    robots: list[Cell], junk: set[Cell], player: Cell, depth: int, st: dict, width: int, height: int
) -> float:
    """Finite-horizon value of a modeled deterministic pursuit state."""
    if not robots:
        # ``depth`` is remaining budget, so a line that clears one turn earlier
        # keeps the larger value.  This matters because a slower clear gives
        # the post-horizon static evaluator no chance to prefer the safer line.
        return CLEAR_VALUE + CLEAR_SPEED_VALUE * depth
    if depth <= 0:
        return _leaf_value(robots, junk, player, st, width, height)
    best: float | None = None
    for _key, target, survivors, killed, next_junk in _transitions(
        robots, junk, player, width, height
    ):
        value = ROBOT_SCORE * killed + _future_value(
            survivors, next_junk, target, depth - 1, st, width, height
        )
        if best is None or value > best:
            best = value
    if best is None:
        # Every continuation is lethal inside the horizon.  Keep the value
        # finite only so the root can compare otherwise identical dead lines;
        # this remains a movement score rather than a teleport trigger because
        # curses robot collision order is not recoverable from the pane.
        return -10000.0
    return best


def _choose_move(board: Board, st: dict) -> str | None:
    junk = set(board.junk)
    player = board.player
    if len(board.robots) <= 2 and _stationary_wait_clears(board.robots, junk, player):
        # A guaranteed level clear outranks the finite search.  This proof is
        # not depth-limited, so it also handles a final robot that is still
        # farther away than the three-turn lookahead.
        return WAIT_KEY

    best_key: str | None = None
    best_score = float("-inf")
    for key, target, survivors, killed, next_junk in _transitions(
        board.robots, junk, player, board.width, board.height
    ):
        score = ROBOT_SCORE * killed + _future_value(
            survivors,
            next_junk,
            target,
            LOOKAHEAD_DEPTH - 1,
            st,
            board.width,
            board.height,
        )
        if key == WAIT_KEY:
            score += st["w_wait"]
        if score > best_score:
            best_score = score
            best_key = key
    return best_key
