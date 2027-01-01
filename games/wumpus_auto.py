#!/usr/bin/env python3
"""Auto-player for the classic line-oriented Hunt the Wumpus binary.

Drives the real ``wumpus`` executable through a pseudo-terminal, answers its
prompts with a cautious room-graph explorer, and records one match score.
"""
from __future__ import annotations

import argparse
from collections import deque
from itertools import combinations
import json
import os
import pty
import re
import select
import subprocess
import sys
import time
from pathlib import Path

# Same dodecahedral room graph as ESR's wumpus.c (0-indexed).
CAVE = [
    (1, 4, 7), (0, 2, 9), (1, 3, 11), (2, 4, 13), (0, 3, 5),
    (4, 6, 14), (5, 7, 16), (0, 6, 8), (7, 9, 17), (1, 8, 10),
    (9, 11, 18), (2, 10, 12), (11, 13, 19), (3, 12, 14), (5, 13, 15),
    (14, 16, 19), (6, 15, 17), (8, 16, 18), (10, 17, 19), (12, 15, 18),
]

# Speculative probes are useful only while every forward frontier carries
# hazard pressure.  Three misses still leave two arrows for the post-probe
# endgame; fixed-seed evaluation was worse when the reserve was reduced to
# one, while stopping after one or two probes won less often.
SPECULATIVE_PROBE_LIMIT = 3


def parse_args():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bin", default=os.environ.get("WUMPUS_BIN", "wumpus"))
    parser.add_argument("--scorelog", default="")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--delay", type=float, default=None)
    parser.add_argument("--max-turns", type=int, default=80)
    args = parser.parse_args()
    if args.seed is None:
        args.seed = time.time_ns() & 0x7FFFFFFF
    if args.delay is None:
        raw = os.environ.get("DOCICH_SELFPLAY_DELAY", "").strip()
        try:
            args.delay = float(raw) if raw else 0.15
        except ValueError:
            args.delay = 0.15
    args.delay = max(0.0, args.delay)
    return args


def record_score(scorelog: str, score: int) -> None:
    if not scorelog:
        return
    try:
        path = Path(scorelog)
        path.parent.mkdir(parents=True, exist_ok=True)
        row = {"ts": int(time.time()), "game": "wumpus", "score": int(max(0, score)), "source": "wrapper"}
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def render(transcript: list[str], status: str = "") -> None:
    tail = transcript[-19:]
    frame = ["Hunt the Wumpus | auto-play"]
    if status:
        frame.append(status)
    frame.extend(tail)
    sys.stdout.write("\x1b[2J\x1b[H" + "\n".join(frame) + "\n")
    sys.stdout.flush()


def read_until_prompt(master: int, timeout: float = 5.0) -> str:
    deadline = time.monotonic() + timeout
    chunks: list[bytes] = []
    while time.monotonic() < deadline:
        remaining = max(0.0, deadline - time.monotonic())
        ready, _, _ = select.select([master], [], [], min(0.2, remaining))
        if not ready:
            continue
        try:
            data = os.read(master, 4096)
        except OSError:
            break
        if not data:
            break
        chunks.append(data)
        if b"?" in data:
            break
    return b"".join(chunks).decode("utf-8", "replace")


class Player:
    """Cautious Wumpus player using exact static-hazard constraints.

    Each warning is a disjunctive constraint: exactly one neighbouring room
    contains the corresponding hazard, and a repeated warning raises that exact
    count to two, while absence of the warning proves
    every neighbour clear for that hazard.  With only twenty rooms and two
    pits/bats, exhaustive pair enumeration is small and avoids the older
    set-union approximation, which confused "possibly one of these rooms"
    with "every one of these rooms".
    """

    def __init__(self) -> None:
        self.room = 0
        self.visited = {0}
        self.arrows = 5
        self.turns = 0
        self.shots = 0
        self.pit_positive: list[tuple[set[int], int]] = []
        self.bat_positive: list[tuple[set[int], int]] = []
        self.wumpus_positive: list[set[int]] = []
        self.not_pit: set[int] = set()
        self.not_bat: set[int] = set()
        self.not_wumpus: set[int] = set()
        self.known_bats: set[int] = set()
        self.wumpus_woke = False
        self.pending_path: list[int] = []
        self.last_shot_path: list[int] = []
        self.pending_move = 0

    @staticmethod
    def _pair_candidates(
        positive: list[tuple[set[int], int]],
        negative: set[int],
        excluded: set[int],
        required: set[int] | None = None,
    ) -> list[tuple[int, int]]:
        """Exact two-object placements satisfying the exact-count constraints."""
        required = required or set()
        if len(required) > 2:
            return []
        out = []
        for pair in combinations(range(20), 2):
            pairset = set(pair)
            if not required <= pairset:
                continue
            if pairset & negative or pairset & excluded:
                continue
            if all(len(pairset & constraint) == count for constraint, count in positive):
                out.append(pair)
        return out

    @staticmethod
    def _pair_probabilities(pairs: list[tuple[int, int]]) -> dict[int, float]:
        if not pairs:
            return {}
        counts = {room: 0 for room in range(20)}
        for first, second in pairs:
            counts[first] += 1
            counts[second] += 1
        return {room: count / len(pairs) for room, count in counts.items()}

    def _wumpus_candidates(self, excluded: set[int]) -> set[int]:
        candidates = set(range(20)) - self.not_wumpus - excluded
        for constraint in self.wumpus_positive:
            candidates &= constraint
        if candidates:
            return candidates
        # A transcript parse or wake-transition inconsistency must not make
        # every room look safe.  Fall back to the broadest still-possible set.
        return set(range(20)) - excluded

    def infer(self) -> dict:
        """Infer exact hazard candidates and marginal risks.

        Pit and bat constraints are independent apart from the game's rule
        that all occupants start in distinct rooms.  Certainties derived from
        one hazard therefore exclude the others; iterating that fixed point a
        few times captures the useful cases without enumerating joint worlds.
        """
        pit_excluded: set[int] = set()
        bat_excluded: set[int] = set()
        wumpus_excluded: set[int] = set()
        pit_pairs: list[tuple[int, int]] = []
        bat_pairs: list[tuple[int, int]] = []
        wumpus_candidates: set[int] = set()
        for _ in range(4):
            pit_pairs = self._pair_candidates(
                self.pit_positive,
                self.not_pit,
                pit_excluded | self.known_bats,
            )
            bat_pairs = self._pair_candidates(
                self.bat_positive,
                self.not_bat,
                bat_excluded,
                required=set(self.known_bats),
            )
            pit_certain = set.intersection(*(set(pair) for pair in pit_pairs)) if pit_pairs else set()
            bat_certain = set.intersection(*(set(pair) for pair in bat_pairs)) if bat_pairs else set()
            hazard_excluded = (
                set() if self.wumpus_woke
                else wumpus_excluded | pit_certain | bat_certain | self.known_bats
            )
            wumpus_candidates = self._wumpus_candidates(hazard_excluded)
            wumpus_certain = set(wumpus_candidates) if len(wumpus_candidates) == 1 else set()
            # Initial occupants are distinct, so an un-woken Wumpus excludes
            # pit/bat placements.  Once awake it is explicitly not bothered by
            # hazards and may share their rooms, so that exclusion is unsound.
            movable_exclusion = set() if self.wumpus_woke else wumpus_certain
            new_pit_excluded = bat_certain | movable_exclusion
            new_bat_excluded = pit_certain | movable_exclusion
            new_wumpus_excluded = pit_certain | bat_certain
            if (new_pit_excluded == pit_excluded
                    and new_bat_excluded == bat_excluded
                    and new_wumpus_excluded == wumpus_excluded):
                break
            pit_excluded = new_pit_excluded
            bat_excluded = new_bat_excluded
            wumpus_excluded = new_wumpus_excluded
        return {
            "pit_pairs": pit_pairs,
            "bat_pairs": bat_pairs,
            "wumpus_candidates": wumpus_candidates,
            "pit_probability": self._pair_probabilities(pit_pairs),
            "bat_probability": self._pair_probabilities(bat_pairs),
        }

    def observe(self, segment: str) -> None:
        woke = "MISSED" in segment or "BUMPED A WUMPUS" in segment
        if woke:
            # A missed crooked arrow is negative evidence before the wake
            # move.  The planner emits only tunnel-valid deterministic paths,
            # so a path that ended in MISSED cannot have passed through the
            # pre-move Wumpus room.  Apply that before discarding the stale
            # smell constraints; this is the difference between a nearly
            # empty posterior and blindly re-exploring rooms already excluded
            # by the arrow.
            if "MISSED" in segment:
                self.not_wumpus.update(self.last_shot_path)
            prewake = self.infer()["wumpus_candidates"]
            # The wake move is exactly one Markov step: stay in place with
            # probability 1/4 or move through one of the three tunnels with
            # probability 1/4 each.  Pre-wake smell constraints describe the
            # old position and must not be reused directly, but transforming
            # their support through that one-step move preserves every room
            # that is still reachable.  Resetting to the whole cave here made
            # a single missed arrow erase most of the information gathered
            # before the shot.
            reachable = set(prewake)
            for room in prewake:
                reachable.update(CAVE[room])
            self.wumpus_positive.clear()
            self.not_wumpus = set(range(20)) - reachable
            self.wumpus_woke = True
        if "ZAP--SUPER BAT SNATCH" in segment and self.pending_move:
            # The room deliberately entered immediately before the bat snatch
            # is a permanent bat room.  The final room after relocation is
            # necessarily non-bat because a bat there would have snatched again.
            self.known_bats.add(self.pending_move - 1)
        match = re.search(r"YOU ARE IN ROOM (\d+)", segment)
        if match:
            self.room = int(match.group(1)) - 1
            self.visited.add(self.room)
        neighbors = set(CAVE[self.room])
        self.not_pit.add(self.room)
        self.not_bat.add(self.room)
        self.not_wumpus.add(self.room)
        pit_count = min(2, segment.count("I FEEL A DRAFT"))
        if pit_count:
            self.pit_positive.append((neighbors, pit_count))
        else:
            self.not_pit.update(neighbors)
        bat_count = min(2, segment.count("BATS NEARBY!"))
        if bat_count:
            self.bat_positive.append((neighbors, bat_count))
        else:
            self.not_bat.update(neighbors)
        if "I SMELL A WUMPUS!" in segment:
            self.wumpus_positive.append(neighbors)
        else:
            self.not_wumpus.update(neighbors)

    def _best_arrow_path(
        self, targets: set[int], avoid: set[int] | None = None
    ) -> tuple[int, list[int]]:
        """Simple valid arrow path covering as many target rooms as possible.

        Paths avoid the player's room and repeated rooms.  That keeps the
        deterministic arrow from hitting the player and also satisfies the
        game's rejection of immediately crooked A-B-A trajectories.  ``avoid``
        is only a tie-breaker: a missed arrow proves that its pre-move target
        was outside the previous deterministic path, so among equally broad
        candidates the next probe should prefer the rooms not already covered.
        The woken Wumpus can move back into an avoided room, therefore these
        rooms remain valid targets rather than hard exclusions.
        """
        avoid = avoid or set()
        best_key: tuple[int, int, int] | None = None
        best_cover = 0
        best_path: list[int] = []

        def visit(room: int, path: list[int], seen: set[int]) -> None:
            nonlocal best_key, best_cover, best_path
            cover = len(set(path) & targets)
            overlap = len(set(path) & avoid)
            key = (cover, -overlap, -len(path))
            if best_key is None or key > best_key:
                best_key = key
                best_cover = cover
                best_path = list(path)
            if len(path) >= 5:
                return
            for nxt in CAVE[room]:
                if nxt == self.room or nxt in seen:
                    continue
                visit(nxt, path + [nxt], seen | {nxt})

        visit(self.room, [], set())
        return best_cover, best_path

    def _travel_safe(self, room: int, info: dict) -> bool:
        return (
            room in self.visited
            and info["pit_probability"].get(room, 1.0) == 0.0
            and (room not in info["wumpus_candidates"])
            and info["bat_probability"].get(room, 1.0) == 0.0
        )

    def _frontier_paths(self, info: dict) -> dict[int, list[int]]:
        """Shortest paths through proven-safe visited rooms to frontier rooms."""
        queue = deque([(self.room, [self.room])])
        seen = {self.room}
        frontier: dict[int, list[int]] = {}
        while queue:
            room, path = queue.popleft()
            for nxt in CAVE[room]:
                if nxt not in self.visited:
                    if nxt not in frontier:
                        frontier[nxt] = path + [nxt]
                elif nxt not in seen and self._travel_safe(nxt, info):
                    seen.add(nxt)
                    queue.append((nxt, path + [nxt]))
        return frontier

    def _frontier_choice(self, info: dict) -> int | None:
        frontier = self._frontier_paths(info)
        if not frontier:
            return None
        wumpus_candidates = info["wumpus_candidates"]
        wumpus_probability = {
            room: (1.0 / len(wumpus_candidates) if room in wumpus_candidates else 0.0)
            for room in range(20)
        } if wumpus_candidates else {room: 1.0 for room in range(20)}

        def key(room: int):
            pit = info["pit_probability"].get(room, 1.0)
            bat = info["bat_probability"].get(room, 1.0)
            wumpus = wumpus_probability[room]
            path_len = len(frontier[room])
            # Pits are certainly fatal and the Wumpus is fatal half the time
            # when bumped (stay, or move back into the player).  Bats are not
            # directly fatal but discard positional control, so prefer exact
            # pit/Wumpus safety first and then low bat risk.
            safe = pit == 0.0 and wumpus == 0.0
            if safe:
                return (0, bat, path_len, room)
            expected_death = pit + 0.5 * wumpus + 0.25 * bat
            return (1, expected_death, path_len, room)

        target = min(frontier, key=key)
        path = frontier[target]
        return path[1] if len(path) > 1 else target

    def choose(self) -> tuple[str, object]:
        info = self.infer()
        wumpus_candidates = info["wumpus_candidates"]
        if self.arrows > 0 and wumpus_candidates:
            cover, path = self._best_arrow_path(wumpus_candidates)
            # Covering every candidate is a guaranteed win.  With only three
            # or four candidates, a deterministic path through two of them is
            # also preferable to stepping into a possible Wumpus room: a miss
            # wakes the Wumpus, but a bumped Wumpus is immediately lethal half
            # the time.  Fixed-seed ESR-binary evaluation retained more wins
            # with this bounded probe than with certainty-only shooting.
            if cover == len(wumpus_candidates) or (len(wumpus_candidates) <= 4 and cover >= 2):
                return ("S", path)
        frontier = self._frontier_paths(info)
        wumpus_probability = {
            room: (1.0 / len(wumpus_candidates) if room in wumpus_candidates else 0.0)
            for room in range(20)
        } if wumpus_candidates else {room: 1.0 for room in range(20)}
        best_pressure = min(
            (
                info["pit_probability"].get(room, 1.0)
                + info["bat_probability"].get(room, 1.0)
                + wumpus_probability.get(room, 1.0)
                for room in frontier
            ),
            default=0.0,
        )
        adjacent_wumpus = bool(set(CAVE[self.room]) & wumpus_candidates)
        if (self.arrows > 0 and self.shots < SPECULATIVE_PROBE_LIMIT and frontier
                and best_pressure > 0.0 and not adjacent_wumpus):
            cover, path = self._best_arrow_path(
                wumpus_candidates, avoid=set(self.last_shot_path)
            )
            # A safe retreat does not help when every unvisited frontier room
            # carries at least this much hazard pressure: it only delays the
            # same gamble.  The summed marginals are a bounded pressure
            # heuristic rather than an exact joint probability, because bat
            # displacement is costly even when it is not immediately fatal.
            # In that trapped opening, a speculative arrow is safer than it
            # first looks.  Because no Wumpus candidate is adjacent to the
            # player, a miss cannot move the woken Wumpus into the player's
            # room in its single tunnel step.  The arrow either wins
            # immediately or makes its deterministic path negative pre-move
            # evidence.  Repetition is capped rather than unlimited: static
            # pits and bats continue to block the same frontier after a miss,
            # so the player must keep enough arrows for the endgame instead
            # of spending all five in place.  Three covered candidates is
            # the minimum worthwhile hit density for a speculative shot;
            # narrower candidate sets are already handled by the
            # deterministic probe rule above.
            if cover >= 3:
                return ("S", path)
        step = self._frontier_choice(info)
        if step is not None:
            return ("M", step)
        neighbors = list(CAVE[self.room])
        neighbors.sort()
        return ("M", neighbors[0])


def run_match(args) -> int:
    command = [args.bin]
    if args.seed is not None:
        command += ["-s", str(args.seed)]
    master = None
    try:
        master, slave = pty.openpty()
        use_pty = True
        stdin = stdout = stderr = slave
    except OSError:
        # Restricted sandboxes may have no pty devices; fake/test binaries
        # that flush prompts still work over pipes.
        use_pty = False
        stdin, stdout, stderr = subprocess.PIPE, subprocess.PIPE, subprocess.STDOUT
    proc = subprocess.Popen(
        command,
        stdin=stdin,
        stdout=stdout,
        stderr=stderr,
        close_fds=True,
        bufsize=0,
        env={**os.environ, "TERM": "xterm"},
    )
    if use_pty:
        os.close(slave)
        read_fd = master
    else:
        read_fd = proc.stdout.fileno()
    player = Player()
    transcript: list[str] = []
    status = ""
    result = "UNKNOWN"
    score = 0
    try:
        segment = read_until_prompt(read_fd)
        while segment:
            transcript.extend(line for line in segment.splitlines() if line.strip())
            if "SAME SETUP (Y-N)" in segment:
                break
            if "INSTRUCTIONS (Y-N)" in segment:
                response = "N"
            elif "SHOOT OR MOVE (S-M)" in segment:
                player.observe(segment)
                player.turns += 1
                if player.turns > args.max_turns:
                    # The real binary accepts only S/M here, so "Q" loops
                    # forever.  Stop driving it and let the cleanup terminate
                    # the child instead of hanging the broadcast command.
                    result = "END"
                    break
                else:
                    kind, value = player.choose()
                    if kind == "S":
                        player.shots += 1
                        player.arrows = max(0, player.arrows - 1)
                        player.pending_path = list(value)
                        player.last_shot_path = list(value)
                        response = "S"
                    else:
                        response = "M"
                        player.pending_move = int(value) + 1
            elif "NO. OF ROOMS (1-5)" in segment:
                response = str(len(player.pending_path))
            elif "ROOM #" in segment:
                response = str(player.pending_path.pop(0) + 1)
            elif "WHERE TO" in segment:
                response = str(player.pending_move)
            else:
                # Unknown prompt: end safely rather than hanging.
                response = "N"
            render(transcript, status)
            if args.delay > 0:
                time.sleep(args.delay)
            payload = (response + "\n").encode("ascii")
            if use_pty:
                os.write(master, payload)
            else:
                proc.stdin.write(payload)
                proc.stdin.flush()
            segment = read_until_prompt(read_fd)
        transcript.extend(line for line in segment.splitlines() if line.strip())
        joined = "\n".join(transcript)
        if "AHA! YOU GOT THE WUMPUS!" in joined or "THE WUMPUS'LL GET YOU NEXT TIME" in joined:
            result = "WIN"
            score = max(0, 1000 - player.turns * 10 - player.shots * 50)
        elif any(marker in joined for marker in (
            "HA HA HA - YOU LOSE", "TSK TSK TSK - WUMPUS GOT YOU",
            "FELL IN PIT", "OUCH! ARROW GOT YOU", "BUMPED A WUMPUS",
        )):
            result = "LOSE"
            score = max(0, 100 - player.turns * 5)
        status = f"RESULT: {result} turns={player.turns} shots={player.shots} score={score}"
        render(transcript, status)
        record_score(args.scorelog, score)
        return 0
    finally:
        if master is not None:
            try:
                os.close(master)
            except OSError:
                pass
        for stream in (proc.stdin, proc.stdout):
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=1.0)


def main() -> int:
    return run_match(parse_args())


if __name__ == "__main__":
    raise SystemExit(main())
