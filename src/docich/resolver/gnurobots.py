"""GNU Robots resolver: a parameterized Scheme program (token-free).

GNU Robots is self-playing: the "brain" is a Scheme script that the game
executes.  The improvement loop (docich.resolver.improve) perturbs the
numeric weights, renders this template into a concrete ``resolver.scm``,
evaluates it with real headless matches, and promotes the best set.  The
live wrapper (``/usr/local/bin/gnurobots_docich``) re-reads the script at
every match start, so a promotion hot-swaps the running game.

Weights (all numeric, perturbable):

- ``food_urgency``: energy at/below which the robot prioritizes food over
  prizes.
- ``move_budget``: steps to spend walking toward a spotted item before
  giving up and re-seeking (bounds the per-target commitment).
- ``flee_retries``: random-turn attempts when a baddie blocks the way.
- ``wander_turn_one_in``: drunkard-walk turn probability (1 in N steps).
"""
from __future__ import annotations

import heapq
import re

TEMPLATE = """\
;;; docich gnurobots resolver (rendered; DO NOT edit by hand)
;;; weights: food_urgency=@food_urgency@ move_budget=@move_budget@
;;;          flee_retries=@flee_retries@ wander_turn_one_in=@wander_turn_one_in@

(define food-threshold @food_urgency@)
(define move-budget @move_budget@)
(define flee-retries @flee_retries@)
(define wander-turn-one-in @wander_turn_one_in@)

(define (low-energy?) (< (robot-get-energy) food-threshold))

;; Turn away when something dangerous is immediately ahead.  Returns #f
;; when every attempt still faces a baddie.
(define (flee)
  (let loop ((n flee-retries))
    (cond ((<= n 0) #f)
          ((robot-feel "baddie")
           (begin
             (robot-turn (+ 1 (random 2)))
             (loop (- n 1))))
          (else #t))))

;; One exploration step: avoid baddies, move when the way is clear,
;; occasionally change direction while wandering, turn when blocked.
;; Returns #t when the robot changed cells (or turned).
(define (safe-step)
  (cond
    ((robot-feel "baddie")
     (begin (flee) #f))
    ((robot-move 1)
     (begin
       (if (= (random wander-turn-one-in) 0)
           (robot-turn (+ 1 (random 2))))
       #t))
    (else
     (begin
       (robot-turn (+ 1 (random 2)))
       #f))))

;; Walk to a seen item and take it.  Prizes are grabbed in front; food is
;; grabbed the same way (grabbing then stepping onto the cell).
(define (collect thing)
  (let loop ((n move-budget))
    (cond
      ((<= n 0) #f)
      ((robot-feel "baddie")
       (begin (flee) #f))
      ((robot-feel thing)
       (begin
         (robot-grab)
         (robot-move 1)
         #t))
      ((robot-move 1) (loop (- n 1)))
      (else
       (begin
         (robot-turn (+ 1 (random 2)))
         #f)))))

(let main-loop ()
  (let* ((primary (if (low-energy?) "food" "prize"))
         (secondary (if (low-energy?) "prize" "food")))
    (cond
      ((and (robot-look primary) (collect primary)))
      ((and (robot-look secondary) (collect secondary)))
      (else (safe-step))))
  (main-loop))
"""

_WEIGHT_KEYS = ("food_urgency", "move_budget", "flee_retries", "wander_turn_one_in")

DEFAULT_STRATEGY: dict[str, float] = {
    "food_urgency": 400.0,
    "move_budget": 12.0,
    "flee_retries": 4.0,
    "wander_turn_one_in": 4.0,
}

_PLACEHOLDER_RE = re.compile(r"@([a-z_]+)@")


_DIRECTION_DELTAS = ((0, -1), (1, 0), (0, 1), (-1, 0))  # N,E,S,W
_BLOCKED_CELLS = {"#", "@"}
_OBJECT_CELLS = {"+", "$"}


def _static_map_plan_actions(map_text: str):
    """Return a deterministic action list for a known map, or ``None``.

    GNU Robots maps are static and the robot always starts at ``(1, 1)``
    facing east.  Once the map text is available at render time, random
    exploration is needlessly weak: an object ahead must be grabbed before it
    can be entered, but after that first grab its cell becomes ordinary space.
    The planner below therefore uses Dijkstra search over ``(x, y, direction)``
    and repeatedly routes to the nearest uncollected prize.  Treating walls
    and baddies as blocked keeps shields intact; collateral food/prize cells on
    the route are collected during execution and removed from the remaining
    target set.  This is deliberately generic over the supplied map rather
    than a hard-coded ``small.map`` script.
    """
    raw_rows = [line.rstrip("\r") for line in map_text.splitlines()]
    if not raw_rows:
        return None

    # ``fload_map`` reads into a fixed 40x20 board.  A newline before column
    # 40 pads that row with WALL rather than open space, extra columns and
    # rows are discarded, and ``cleanup_map`` then overwrites the perimeter
    # with walls.  Mirror those rules here: padding a short row with open
    # space can invent a corridor that the real game never loads.
    width, height = 40, 20
    final_row_has_newline = map_text.endswith(("\n", "\r"))
    valid_cells = _BLOCKED_CELLS | _OBJECT_CELLS | {" "}
    grid = []
    for y in range(height):
        if y < len(raw_rows):
            row = raw_rows[y][:width]
            pad = "#" if y < len(raw_rows) - 1 or final_row_has_newline else " "
            row = row.ljust(width, pad)
        else:
            row = " " * width
        grid.append([ch if ch in valid_cells else " " for ch in row])
    for x in range(width):
        grid[0][x] = "#"
        grid[height - 1][x] = "#"
    for y in range(height):
        grid[y][0] = "#"
        grid[y][width - 1] = "#"
    if (
        not final_row_has_newline
        and raw_rows
        and 0 < len(raw_rows[-1]) < width
        and len(raw_rows) < height
    ):
        # EOF on a partial final row makes upstream wall-fill the following
        # row rather than padding the partial row itself.
        grid[len(raw_rows)] = ["#"] * width

    def cell(pos):
        x, y = pos
        if y < 0 or y >= len(grid) or x < 0 or x >= width:
            return "#"
        return grid[y][x]

    start = (1, 1)
    # main.c unconditionally replaces the start cell with ROBOT after map
    # loading.  Represent it as open space so a source wall/object there does
    # not make the cell impassable on a later return path.
    grid[start[1]][start[0]] = " "
    objects = {
        (x, y)
        for y, row in enumerate(grid)
        for x, value in enumerate(row)
        if value in _OBJECT_CELLS
    }
    prizes = {pos for pos in objects if cell(pos) == "$"}
    if not prizes:
        return None

    collected = set()
    position = start
    direction = 1  # east
    actions = []
    energy = 1000

    def passable(pos):
        return cell(pos) not in _BLOCKED_CELLS

    def route_to(targets):
        start_state = (position[0], position[1], direction)
        distances = {start_state: 0}
        previous = {}
        counter = 0
        queue = [(0, counter, start_state)]
        while queue:
            cost, _, state = heapq.heappop(queue)
            if cost != distances.get(state):
                continue
            x, y, facing = state
            if (x, y) in targets:
                chain = []
                while state != start_state:
                    state, action = previous[state]
                    chain.append(action)
                chain.reverse()
                return chain
            for delta in (1, -1):
                nx, ny, nf = x, y, (facing + delta) % 4
                nxt = (nx, ny, nf)
                new_cost = cost + 2
                if new_cost < distances.get(nxt, 10**12):
                    distances[nxt] = new_cost
                    previous[nxt] = (state, ("turn", delta, (nx, ny)))
                    counter += 1
                    heapq.heappush(queue, (new_cost, counter, nxt))
            dx, dy = _DIRECTION_DELTAS[facing]
            nx, ny = x + dx, y + dy
            npos = (nx, ny)
            if passable(npos):
                # Object cells are enterable only after a successful grab.  The
                # +5 is part of path cost even for food: food's later energy
                # refund must not make long detours look artificially cheap.
                entry_cost = 2 + (5 if npos in objects and npos not in collected else 0)
                nxt = (nx, ny, facing)
                new_cost = cost + entry_cost
                if new_cost < distances.get(nxt, 10**12):
                    distances[nxt] = new_cost
                    previous[nxt] = (state, ("move", 0, npos))
                    counter += 1
                    heapq.heappush(queue, (new_cost, counter, nxt))
        return None

    while prizes - collected:
        path = route_to(prizes - collected)
        if path is None:
            break
        for kind, value, target in path:
            if kind == "turn":
                direction = (direction + value) % 4
                actions.append(("turn", value))
                energy -= 2 * abs(value)
            else:
                if target in objects and target not in collected:
                    actions.append(("grab", 0))
                    collected.add(target)
                    energy -= 5
                    # Energy is charged before the grab result is applied; a
                    # food cell cannot rescue the robot when the grab itself
                    # consumes the last energy.
                    if energy < 1:
                        return None
                    if cell(target) == "+":
                        energy += 15
                actions.append(("move", 1))
                energy -= 2
                position = target
            # The real game exits as soon as energy drops below one.  Do not
            # replace the adaptive fallback with a static route that is already
            # known to die mid-plan; on small.map the complete perimeter route
            # finishes with ample energy, so this guard does not exclude it.
            if energy < 1:
                return None
    if not actions:
        return None
    return actions


def _compress_static_actions(actions):
    compressed = []
    for kind, value in actions:
        if compressed and kind == "move" and compressed[-1][0] == "move":
            compressed[-1] = ("move", compressed[-1][1] + value)
        elif compressed and kind == "turn" and compressed[-1][0] == "turn" and compressed[-1][1] * value > 0:
            compressed[-1] = ("turn", compressed[-1][1] + value)
        else:
            compressed.append((kind, value))
    return compressed


def _render_static_map_plan(map_text: str) -> str | None:
    actions = _static_map_plan_actions(map_text)
    if actions is None:
        return None
    lines = [
        ";;; docich gnurobots resolver (rendered; DO NOT edit by hand)",
        ";;; static map-aware plan; search/flee weights are unnecessary on a known map",
    ]
    for kind, value in _compress_static_actions(actions):
        if kind == "turn":
            lines.append(f"(robot-turn {value})")
        elif kind == "grab":
            lines.append("(robot-grab)")
        else:
            lines.append(f"(robot-move {value})")
    lines.append("(stop)")
    return "\n".join(lines) + "\n"


def render(weights: dict, *, map_text: str | None = None) -> str:
    """Render the Scheme template with concrete weight values.

    ``map_text`` is optional because older unit tests and callers render the
    reactive fallback without a map.  Production evaluation/promotion passes
    the exact map; when its static route can be planned, that plan takes
    precedence over the random reactive program.
    """
    st = dict(DEFAULT_STRATEGY)
    if weights:
        st.update({k: weights[k] for k in st if k in weights})
    if map_text is not None:
        planned = _render_static_map_plan(map_text)
        if planned is not None:
            return planned
    out = TEMPLATE
    for key in _WEIGHT_KEYS:
        out = out.replace(f"@{key}@", str(int(round(float(st[key])))))
    if _PLACEHOLDER_RE.search(out):
        raise ValueError("resolver template に未置換のweightがあります")
    return out


def parse_statistics(text: str) -> dict:
    """Parse the STATISTICS block printed at match end."""
    score = energy = shields = None
    for line in text.splitlines():
        m = re.search(r"^Score:\s*(\d+)", line.strip())
        if m:
            score = int(m.group(1))
        m = re.search(r"^Energy:\s*(\d+)", line.strip())
        if m:
            energy = int(m.group(1))
        m = re.search(r"^Shields:\s*(\d+)", line.strip())
        if m:
            shields = int(m.group(1))
    return {"score": score, "energy": energy, "shields": shields}
