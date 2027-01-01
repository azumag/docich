#!/usr/bin/env python3
"""Stateless moon-buggy CommandBrain: crater jumps and meteor-directed laser.

Controls verified in Debian moon-buggy(6): Space/j jumps; a/l fires.  The
parser works backwards from the HUD row: the upper ground row carries craters,
and the buggy baseline carries meteor glyphs (`O`/`o`/`,`).  Jumps are timed
from the contiguous crater edge and the scroll-tick jump physics; laser fire
is sent only while grounded with a meteor in range, because fire costs score
and airborne shots cannot hit ground meteors.  The legacy `laser_period`
weight remains the single numeric A/B weight but is clamped as the laser
engagement distance.
Transitions belong exclusively to the wrapper.  Only stdlib, no token usage.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
WEIGHTS_PATH = Path(os.environ.get(
    "DOCICH_BRAIN_WEIGHTS", str(REPO_ROOT / "run/brain/moon-buggy/weights.json"),
))
AB_ACTIVE_PATH = os.environ.get("DOCICH_MOON_BUGGY_AB_ACTIVE")
AB_EXPERIMENT_ID = os.environ.get("DOCICH_MOON_BUGGY_AB_EXPERIMENT_ID")
AB_MATCH_INDEX = os.environ.get("DOCICH_MOON_BUGGY_AB_MATCH_INDEX")
DEFAULT_WEIGHTS = {"laser_period": 7.0}


def load_weights() -> dict | None:
    if AB_ACTIVE_PATH:
        try:
            active_path = Path(AB_ACTIVE_PATH)
            if active_path.is_symlink():
                return None
            active = json.loads(active_path.read_text(encoding="utf-8"))
            data = active.get("weights") if isinstance(active, dict) else None
            expected_index = int(AB_MATCH_INDEX) if AB_MATCH_INDEX else -1
            if (not isinstance(active, dict)
                    or type(active.get("schema_version")) is not int
                    or active.get("schema_version") != 1
                    or active.get("arm") not in {"A", "B"} or not isinstance(data, dict)
                    or not AB_EXPERIMENT_ID
                    or active.get("experiment_id") != AB_EXPERIMENT_ID
                    or type(active.get("index")) is not int
                    or not 0 <= expected_index < len("ABBA")
                    or active.get("index") != expected_index
                    or active.get("arm") != "ABBA"[expected_index]
                    or active.get("match_id") != f"{AB_EXPERIMENT_ID}:{expected_index}"):
                return None
            period = data.get("laser_period")
            if (set(data) != {"laser_period"} or type(period) not in (int, float)
                    or not math.isfinite(period) or not 2 <= period <= 100):
                return None
            canonical = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
            digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
            if active.get("weights_sha256") != digest:
                return None
            return {"laser_period": period}
        except (OSError, ValueError, TypeError, OverflowError, RecursionError):
            return None

    weights = dict(DEFAULT_WEIGHTS)
    try:
        data = json.loads(WEIGHTS_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            for key in weights:
                value = data.get(key)
                if type(value) in (int, float) and math.isfinite(value):
                    weights[key] = value
    except (OSError, ValueError, OverflowError, RecursionError):
        pass
    return weights


def _play_rows(text: str) -> tuple[list[str], int, int, int] | None:
    """Return (lines, hud, baseline, crater-row) for an in-play pane.

    The curses layout is fixed: HUD, key help, two ground rows, then the buggy
    baseline above them.  Work backwards from the HUD instead of using absolute
    row numbers so leading blank lines in tmux captures cannot shift the parser.
    """
    lines = text.splitlines()
    for hud in range(len(lines) - 1, max(len(lines) - 5, -1), -1):
        line = lines[hud].lower()
        if re.search(r"\blevel:\s*[0-9]+\b", line) and re.search(r"\bscore:\s*[0-9]+\b", line):
            baseline = hud - 4
            crater_row = hud - 3
            if baseline >= 0 and crater_row >= 0:
                return lines, hud, baseline, crater_row
            return None
    return None


def decide(text: str, weights: dict) -> list[dict]:
    lower = text.lower()
    if any(marker in lower for marker in (
        "start game", "new game", "game over", "main menu", "difficulty",
        "press any key", "enter your name", "high score", "paused",
    )):
        return []
    parsed = _play_rows(text)
    if parsed is None or not isinstance(weights, dict):
        return []
    lines, _hud, baseline_row, crater_row = parsed
    width = max(80, len(lines[baseline_row]), len(lines[crater_row]))
    baseline = lines[baseline_row].ljust(width)
    ground = lines[crater_row].ljust(width)
    # moon-buggy keeps the buggy at min(COLS, 80) - 12.  Obstacles scroll
    # rightwards towards it, so only the left side is ahead of the car.
    car_x = max(0, min(width, 80) - 12)
    car_baseline = baseline[car_x:car_x + 7]
    grounded = "(" in car_baseline
    if not grounded:
        return []

    # moon-buggy's jump animation keeps both wheels airborne for 11 scroll
    # ticks.  The collision test looks at the two wheel columns car_x+1 and
    # car_x+5 while the ground advances one column per 80ms tick.  For a
    # contiguous crater, the trailing (left) edge therefore has to pass the
    # right wheel before the first post-landing collision check.  The nominal
    # 11-tick animation alone would put that trigger near car_x-5/-6 depending
    # on scroll-boundary ordering.  The control target is one or two columns
    # earlier at car_x-7 because capture, command spawn, key delivery, and
    # collision sampling all quantize the real timing in the deployed 200ms
    # loop.  An immediate-only trigger still misses narrow timing windows
    # because this command brain is polled every 200ms (2.5 scroll ticks).
    # When the crater is close, emit the protocol's wait action and press
    # Space at the calculated tick instead of hoping that the next poll lands
    # inside the window.  The wait is capped at five ticks so distant craters
    # are still re-observed normally.
    nearest_crater_start = None
    x = 0
    while x < width:
        if ground[x] != " ":
            x += 1
            continue
        crater_start = x
        while x < width and ground[x] == " ":
            x += 1
        crater_end = x - 1
        if crater_end < car_x + 1:
            # Positions increase as craters approach and then pass the fixed
            # buggy.  Scanning left to right therefore leaves the rightmost
            # crater that has not reached the left wheel in this variable:
            # that is the immediate threat, while any crater further left is
            # a later one.
            nearest_crater_start = crater_start

    if nearest_crater_start is not None:
        target_start = car_x - 7
        if nearest_crater_start >= target_start:
            return [{"type": "key", "keys": ["Space"]}]
        ticks_until_target = target_start - nearest_crater_start
        if 0 < ticks_until_target <= 5:
            return [
                {"type": "wait", "ms": ticks_until_target * 80},
                {"type": "key", "keys": ["Space"]},
            ]

    # The laser costs 1 point and needs repeated hits, but a destroyed meteor
    # is worth 13 and avoids a crash.  Fire only when an actual meteor glyph is
    # in range on the ground baseline; score-cadence fire usually shoots while
    # airborne or when no meteor exists.  The legacy laser_period weight is
    # clamped into the useful engagement distance so old weight files remain safe.
    engagement = int(max(24, min(40, weights.get("laser_period", DEFAULT_WEIGHTS["laser_period"]))))
    meteor_positions = [x for x, ch in enumerate(baseline[:car_x]) if ch in {"O", "o", ","}]
    if meteor_positions and car_x - max(meteor_positions) <= engagement:
        return [{"type": "key", "keys": ["l"]}]
    return []


def main() -> int:
    code = 0
    actions = []
    try:
        obs = json.load(sys.stdin)
        if not isinstance(obs, dict) or not isinstance(obs.get("text"), str):
            code = 2
        else:
            actions = decide(obs["text"], load_weights())
    except (ValueError, OSError, RecursionError):
        code = 2
    print(json.dumps({"actions": actions}), flush=True)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
