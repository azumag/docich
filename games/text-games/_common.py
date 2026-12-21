"""Shared helpers for docich's self-contained terminal games."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path


def parse_args(description: str):
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--auto", action="store_true", help="auto-play (default)")
    parser.add_argument("--scorelog", default="", help="append match result JSONL")
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--delay", type=float, default=None)
    args = parser.parse_args()
    if args.seed is None:
        args.seed = time.time_ns() & 0x7FFFFFFF
    if args.delay is None:
        raw = os.environ.get("DOCICH_SELFPLAY_DELAY", "").strip()
        try:
            args.delay = float(raw) if raw else 0.15
        except ValueError:
            args.delay = 0.15
    if args.delay < 0:
        args.delay = 0.0
    return args


def render(frame: str) -> None:
    sys.stdout.write("\x1b[2J\x1b[H" + frame + "\n")
    sys.stdout.flush()


def pause(seconds: float) -> None:
    if seconds > 0:
        time.sleep(seconds)


def record_score(scorelog: str, game: str, score: int) -> None:
    if not scorelog:
        return
    try:
        path = Path(scorelog)
        path.parent.mkdir(parents=True, exist_ok=True)
        row = {
            "ts": int(time.time()),
            "game": game,
            "score": int(max(0, score)),
            "source": "wrapper",
        }
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass
