#!/usr/bin/env python3
"""Auto-player for the classic line-oriented Hunt the Wumpus binary.

Drives the real ``wumpus`` executable through a pseudo-terminal, answers its
prompts with a cautious room-graph explorer, and records one match score.
"""
from __future__ import annotations

import argparse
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
    def __init__(self) -> None:
        self.room = 0
        self.visited = {0}
        self.arrows = 5
        self.turns = 0
        self.shots = 0
        self.pit_risk: set[int] = set()
        self.bat_risk: set[int] = set()
        self.wumpus_risk: set[int] = set()
        self.pending_path: list[int] = []
        self.pending_move = 0

    def observe(self, segment: str) -> None:
        if "MISSED" in segment:
            # The Wumpus may have moved after a missed shot.
            self.wumpus_risk.clear()
        match = re.search(r"YOU ARE IN ROOM (\d+)", segment)
        if match:
            self.room = int(match.group(1)) - 1
            self.visited.add(self.room)
        neighbors = CAVE[self.room]
        if "I FEEL A DRAFT" in segment:
            self.pit_risk.update(neighbors)
        else:
            self.pit_risk.difference_update(neighbors)
        if "BATS NEARBY!" in segment:
            self.bat_risk.update(neighbors)
        else:
            self.bat_risk.difference_update(neighbors)
        if "I SMELL A WUMPUS!" in segment:
            self.wumpus_risk.update(neighbors)
        else:
            self.wumpus_risk.difference_update(neighbors)
        for room in self.visited:
            self.pit_risk.discard(room)
            self.wumpus_risk.discard(room)

    def _safe(self, room: int) -> bool:
        return room not in self.pit_risk and room not in self.wumpus_risk

    def _next_step_to_frontier(self) -> int | None:
        # BFS through known-safe visited rooms to the nearest unvisited neighbor.
        from collections import deque

        queue = deque([(self.room, [self.room])])
        seen = {self.room}
        while queue:
            room, path = queue.popleft()
            for nxt in CAVE[room]:
                if nxt not in self.visited:
                    if self._safe(nxt):
                        return path[1] if len(path) > 1 else nxt
                elif nxt not in seen and self._safe(nxt):
                    seen.add(nxt)
                    queue.append((nxt, path + [nxt]))
        return None

    def choose(self) -> tuple[str, object]:
        neighbors = CAVE[self.room]
        candidates = [n for n in neighbors if self._safe(n)]
        unvisited = [n for n in candidates if n not in self.visited]
        # Shoot when the smell narrows the Wumpus to one adjacent room.
        wumpus_here = [n for n in neighbors if n in self.wumpus_risk]
        if self.arrows > 0 and len(wumpus_here) == 1:
            return ("S", [wumpus_here[0]])
        if unvisited:
            # Prefer rooms that are not known bat rooms.
            unvisited.sort(key=lambda n: (n in self.bat_risk, n))
            return ("M", unvisited[0])
        step = self._next_step_to_frontier()
        if step is not None:
            return ("M", step)
        if candidates:
            candidates.sort(key=lambda n: (n in self.bat_risk, n))
            return ("M", candidates[0])
        if self.arrows > 0 and neighbors:
            return ("S", [neighbors[0]])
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
                    response = "Q"
                else:
                    kind, value = player.choose()
                    if kind == "S":
                        player.shots += 1
                        player.arrows = max(0, player.arrows - 1)
                        player.pending_path = list(value)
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
