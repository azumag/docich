#!/usr/bin/env python3
"""External auto-player for the original ``pokete`` terminal game.

Seeds a save in an isolated ``--save_dir``, launches the installed ``pokete``
package in a pseudo-terminal, sends movement/accept/attack keys from outside,
and records a score derived from the game's own save file.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import pty
import select
import struct
import subprocess
import sys
import termios
import time
import tty
from pathlib import Path

# The first accept selects Singleplayer.  Afterwards the driver patrols left
# and right inside the meadow; `y` is deliberately repeated because it is both
# Pokete's normal accept key and its quick-attack-1 hotkey, so the same input
# is harmless in the overworld and attacks immediately in battle.  Sparse
# Enter/Space inputs provide redundant accept presses without using menu or
# clock hotkeys that would leave the overworld.
KEYS = [
    "y",
    "d", "y", "a", "y",
    "d", "Enter", "a", "y",
    "d", "y", "a", "Space",
]
# The symbolic entries above are terminal keys, not text to type.  Sending the
# literal letters E/n/t/e/r includes Pokete's menu hotkey `e`; the old driver
# therefore opened the settings menu and typed subsequent movement keys into
# the player-name field instead of moving through the overworld.
KEY_BYTES = {"Enter": b"\r", "Space": b" "}


def parse_args():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bin", default=os.environ.get("POKETE_BIN", "pokete"))
    parser.add_argument("--save-dir", required=True)
    parser.add_argument("--scorelog", default="")
    parser.add_argument("--scene-seconds", type=float, default=15.0)
    parser.add_argument("--key-interval", type=float, default=0.25)
    parser.add_argument("--startup-delay", type=float, default=1.5)
    parser.add_argument("--reset", action="store_true")
    return parser.parse_args()


def seed_save(path: Path) -> None:
    data = {
        "user": "docich",
        "represent_char": "a",
        "map": "playmap_1",
        "oldmap": "playmap_1",
        "last_center_map": "playmap_1",
        # Meadow2 occupies x68-82/y9 in the middle of its grass band.  The
        # original town spawn was more than sixty collision-prone tiles away,
        # so the short scene ended before the random walk reached any wild
        # encounter.  Starting inside the meadow is a legal save position and
        # makes the autonomous episode exercise the intended core loop.
        "x": 72,
        "y": 9,
        "achievements": [],
        "pokes": {
            "0": {
                "name": "steini",
                "xp": 50,
                "hp": "SKIP",
                "ap": ["SKIP", "SKIP"],
                # Both moves are legally known by steini at this level.  Put
                # the damaging stone move first because the external driver's
                # accept key is also Pokete's quick-attack-1 hotkey; the old
                # default ordering spent that hotkey on the much weaker Tackle.
                "attacks": ["stone_crush", "tackle"],
            }
        },
        "inv": {"poketeball": 15, "healing_potion": 1},
        "settings": {"load_mods": False, "autosave": True},
        "caught_poketes": ["steini"],
        "visited_maps": ["playmap_1"],
        "used_npcs": [],
        "hotkeys": {},
        "pokete_care": {"entry": 0, "poke": None},
        "time": 0,
        "money": 10,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def read_score(path: Path) -> tuple[int, int, int]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0, 0, 0
    if not isinstance(data, dict):
        return 0, 0, 0
    try:
        money = max(0, int(data.get("money", 0) or 0))
    except (TypeError, ValueError):
        money = 0
    caught = len(data.get("caught_poketes") or [])
    pokes = data.get("pokes") or {}
    xp = 0
    if isinstance(pokes, dict):
        for poke in pokes.values():
            if isinstance(poke, dict):
                try:
                    xp += max(0, int(poke.get("xp", 0) or 0))
                except (TypeError, ValueError):
                    pass
    try:
        game_time = max(0, int(data.get("time", 0) or 0))
    except (TypeError, ValueError):
        game_time = 0
    score = max(0, money + caught * 100 + xp + game_time // 10)
    return score, caught, money


def record_score(scorelog: str, score: int) -> None:
    if not scorelog:
        return
    try:
        path = Path(scorelog)
        path.parent.mkdir(parents=True, exist_ok=True)
        row = {"ts": int(time.time()), "game": "pokete", "score": int(score), "source": "wrapper"}
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def main() -> int:
    args = parse_args()
    save_dir = Path(args.save_dir)
    save_dir.mkdir(parents=True, exist_ok=True)
    save_path = save_dir / "pokete.json"
    if args.reset or not save_path.exists():
        seed_save(save_path)
    command = [args.bin, "--save_dir", str(save_dir), "--no_audio", "--no_mods"]
    try:
        parent_size = os.get_terminal_size()
        cols, rows = parent_size.columns, parent_size.lines
    except OSError:
        cols, rows = 80, 24
    if cols < 70 or rows < 20:
        cols, rows = 80, 24
    master = None
    try:
        master, slave = pty.openpty()
        try:
            fcntl.ioctl(
                slave, termios.TIOCSWINSZ,
                struct.pack("HHHH", rows, cols, 0, 0),
            )
            tty.setraw(slave)
        except OSError:
            pass
        use_pty = True
        stdin = stdout = stderr = slave
    except OSError:
        use_pty = False
        stdin, stdout, stderr = subprocess.PIPE, subprocess.PIPE, subprocess.STDOUT
    proc = subprocess.Popen(
        command,
        stdin=stdin,
        stdout=stdout,
        stderr=stderr,
        close_fds=True,
        bufsize=0,
        env={
            **os.environ,
            "TERM": "xterm-256color",
            "COLUMNS": str(cols),
            "LINES": str(rows),
        },
    )
    if use_pty:
        os.close(slave)
        read_fd = master
    else:
        read_fd = proc.stdout.fileno()
    start = time.monotonic()
    next_key = start + max(0.0, args.startup_delay)
    key_index = 0
    try:
        while time.monotonic() - start < args.scene_seconds and proc.poll() is None:
            ready, _, _ = select.select([read_fd], [], [], 0.05)
            if ready:
                try:
                    data = os.read(read_fd, 4096)
                except OSError:
                    break
                if data:
                    sys.stdout.buffer.write(data)
                    sys.stdout.buffer.flush()
            if time.monotonic() >= next_key and proc.poll() is None:
                key = KEYS[key_index % len(KEYS)]
                key_index += 1
                payload = KEY_BYTES.get(key, key.encode("ascii"))
                try:
                    if use_pty:
                        os.write(master, payload)
                    else:
                        proc.stdin.write(payload)
                        proc.stdin.flush()
                except OSError:
                    break
                next_key += max(0.02, args.key_interval)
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
        # docich#7612: EOF/HUP で子プロセスが終了処理（セーブ書き込み等）を
        # 終える猶予を与えてから terminate する。即 terminate だとキー処理中に
        # 落とされ、最後の入力分のセーブが欠ける競合があった。
        eof_grace = time.monotonic() + 2.0
        while proc.poll() is None and time.monotonic() < eof_grace:
            time.sleep(0.05)
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=1.0)
    score, caught, money = read_score(save_path)
    sys.stdout.write(
        f"\nRESULT: POKETE score={score} caught={caught} money={money}\n"
    )
    sys.stdout.flush()
    record_score(args.scorelog, score)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
