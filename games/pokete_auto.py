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
    parser.add_argument("--finish-reserve-seconds", type=float, default=15.0)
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
    write_json_atomic(path, data)


def write_json_atomic(path: Path, data: dict) -> None:
    """Write a save without leaving a partial JSON document behind."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def read_save_document(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def backup_path(save_path: Path) -> Path:
    return save_path.with_name("pokete.backup.json")


def valid_progress_save(data: dict | None) -> bool:
    """Whether a document has the progression fields this driver must preserve."""
    if not isinstance(data, dict):
        return False
    required = (
        "user", "represent_char", "map", "oldmap", "x", "y", "money", "time",
        "pokes", "inv", "settings", "caught_poketes", "visited_maps",
        "used_npcs", "pokete_care",
    )
    return all(key in data for key in required) and isinstance(data.get("pokes"), dict)


def prepare_persistent_save(path: Path) -> None:
    """Keep progression intact while placing the next broadcast scene in the meadow.

    Only the current map coordinates are normalized.  HP, AP, XP, money,
    inventory, caught Poketes, NPC state, and ``last_center_map`` are copied
    unchanged.  In particular this is not a free heal: upstream Pokete already
    applies its own faint penalty, heal, money loss, and center teleport when
    all party members faint, and normal persistent damage intentionally remains
    visible across scenes.  Repositioning is still needed because a faint can
    otherwise leave every later 55-second broadcast scene more than sixty
    collision-prone tiles away from the meadow encounter loop.
    """
    data = read_save_document(path)
    backup = backup_path(path)
    if not valid_progress_save(data):
        # Pokete upstream writes its save non-atomically.  If a shutdown lands
        # in that write, do not erase the whole progression by reseeding while
        # the last known-good launch state is available.  The backup is written
        # before each scene, so recovery loses at most that interrupted scene.
        backup_data = read_save_document(backup)
        data = backup_data if valid_progress_save(backup_data) else None
    if data is None:
        seed_save(path)
        data = read_save_document(path)
    if data is None:
        return
    data["map"] = "playmap_1"
    data["oldmap"] = "playmap_1"
    data["x"] = 72
    data["y"] = 9
    write_json_atomic(path, data)
    write_json_atomic(backup, data)


def recover_interrupted_save(path: Path) -> None:
    """Restore the pre-scene backup when the final upstream save is unreadable."""
    if valid_progress_save(read_save_document(path)):
        return
    backup_data = read_save_document(backup_path(path))
    if valid_progress_save(backup_data):
        write_json_atomic(path, backup_data)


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


def battle_active(output_tail: bytes | bytearray) -> bool:
    """Whether the most recent terminal frame still contains fight controls.

    Pokete redraws a full terminal frame from cursor home (``ESC[H``).  Its
    battle and overworld frames are each around 2 KiB, so the bounded byte tail
    can still contain the previous battle menu after the newest frame returned
    to the overworld.  Judge the newest frame boundary first; falling back to
    the raw tail is still necessary for partial output before the first redraw
    marker or while a redraw is still arriving.  ``ESC[2J`` and ``ESC[1;1H``
    are accepted as equivalent full-frame starts for alternate terminal writers.
    """
    data = bytes(output_tail)
    frame_start = 0
    for marker in (b"\x1b[2J", b"\x1b[H", b"\x1b[1;1H"):
        found = data.rfind(marker)
        if found >= 0:
            frame_start = max(frame_start, found + len(marker))
    frame = data[frame_start:]
    if b"1: Attack" in frame or b"2: Run" in frame:
        return True
    # A full overworld frame ends in movement-menu controls that battle frames
    # never show.  Treat that positive overworld evidence as authoritative even
    # when the bounded tail still contains the previous battle menu.  If the
    # newest frame is only a partial redraw and has no menu footer yet, retain
    # the older battle evidence instead of dropping the latch mid-redraw.
    if b"2: Quit" in frame or b"3: Map" in frame:
        return False
    return b"1: Attack" in data or b"2: Run" in data


def drain_output(
    read_fd: int,
    seconds: float,
    proc: subprocess.Popen | None = None,
    output_tail: bytearray | None = None,
) -> None:
    """Forward child output for a bounded period while waiting for input effects."""
    end = time.monotonic() + max(0.0, seconds)
    while time.monotonic() < end:
        if proc is not None and proc.poll() is not None:
            return
        ready, _, _ = select.select([read_fd], [], [], 0.05)
        if not ready:
            continue
        try:
            data = os.read(read_fd, 4096)
        except OSError:
            return
        if not data:
            # A pipe becomes readable again immediately at EOF.  Treat EOF the
            # same as a closed descriptor; otherwise the bounded wait becomes a
            # CPU-spinning loop after a pipe-mode child has already exited.
            return
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
        if output_tail is not None:
            output_tail.extend(data)
            # Pokete redraws the terminal frame on every state change.  A
            # fight frame is about 2 KiB in this scene; keeping two frames
            # survives split reads without retaining a finished fight menu
            # through the following overworld patrol.  The old 8 KiB tail
            # latched the driver in battle-only input mode after victory.
            if len(output_tail) > 4096:
                del output_tail[:-4096]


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
    if args.reset:
        seed_save(save_path)
    # A missing main save is not a reset request: prepare_persistent_save()
    # restores the pre-scene backup first and seeds only when neither document
    # is valid.  Seeding here would overwrite that backup before recovery.
    prepare_persistent_save(save_path)
    start_score, _start_caught, _start_money = read_score(save_path)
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
    # The reserve is only useful after the driver had time to open the game and
    # explore the meadow.  Clamp it so a short/manual scene can never spend its
    # whole lifetime in the no-movement finish phase; the production 55s scene
    # still receives the full configured reserve.
    reserve_seconds = min(
        max(0.0, args.finish_reserve_seconds),
        max(0.0, args.scene_seconds - 10.0),
    )
    reserve_start = start + max(0.0, args.scene_seconds - reserve_seconds)
    next_key = start + max(0.0, args.startup_delay)
    key_index = 0
    output_tail = bytearray()

    def send_payload(payload: bytes) -> None:
        if use_pty:
            os.write(master, payload)
        else:
            proc.stdin.write(payload)
            proc.stdin.flush()

    try:
        while time.monotonic() - start < args.scene_seconds and proc.poll() is None:
            drain_output(read_fd, 0.05, proc, output_tail)
            if time.monotonic() >= next_key and proc.poll() is None:
                if battle_active(output_tail):
                    # Movement keys are dead inputs during a fight and, worse,
                    # they overwrite the single pending-input slot that could
                    # have held quick attack/accept.  Once the fight frame is
                    # visible, send only accept presses; this both chooses
                    # Stone crush quickly and advances victory text reliably.
                    key = "y"
                elif time.monotonic() >= reserve_start:
                    # Do not aggro a fresh wild Pokete during the final reserve.
                    # A victory uses several seconds of fixed death/cleanup
                    # animation even after the last attack lands; starting a
                    # new encounter in the last seconds made the shutdown grace
                    # expire on the victory/fight screen, so the normal exit
                    # save never ran.  Continuing inputs remain available to an
                    # already-active fight through the branch above.
                    next_key += max(0.02, args.key_interval)
                    continue
                else:
                    key = KEYS[key_index % len(KEYS)]
                    key_index += 1
                payload = KEY_BYTES.get(key, key.encode("ascii"))
                try:
                    send_payload(payload)
                except OSError:
                    break
                next_key += max(0.02, args.key_interval)
        # Upstream autosaves only once every five minutes, while this driver
        # owns a much shorter broadcast scene.  Ask for the normal exit path
        # instead: `2` is Pokete's exit hotkey in the overworld and the
        # following accepts answer the confirmation prompt, whose handler saves
        # before exiting.  Several accepts are needed because Pokete's input
        # slot holds only one key: an accept sent while the fight engine is
        # still animating victory text can be overwritten before it is consumed.
        # In a still-active battle the same `2` is a run attempt, so repeat the
        # sequence; once the battle or its end text has finished, a later
        # sequence reaches the overworld exit path.
        # This is intentionally not the debug-console save command: it uses
        # only documented player-facing controls and cannot write a corrupt or
        # battle-inconsistent state.  If the scene ended mid-battle and the
        # run/exit sequence cannot complete in the small grace window, the
        # existing terminate fallback below still bounds the corner.
        for _attempt in range(3):
            if proc.poll() is not None:
                break
            try:
                send_payload(b"2")
            except OSError:
                break
            drain_output(read_fd, 1.0, proc, output_tail)
            for _accept in range(4):
                try:
                    send_payload(b"y")
                except OSError:
                    break
                drain_output(read_fd, 0.5, proc, output_tail)
                if proc.poll() is not None:
                    break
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
        # docich#7612: EOF/HUP で子プロセスへ入力側の終了を知らせ、正常終了
        # 済みなら後処理を終える猶予を与えてから terminate する。上記の通常
        # 終了シーケンスが途中の戦闘に阻まれた場合でも、この時間上限で corner
        # 全体の終了は保証される。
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
    recover_interrupted_save(save_path)
    final_score, caught, money = read_score(save_path)
    # The save is now persistent, so the raw document value is cumulative
    # progression rather than a match result.  Scorelogs back the broadcast's
    # per-match histogram/history; record only this scene's net progression or
    # later scenes would look stronger merely because they started later.
    score = max(0, final_score - start_score)
    sys.stdout.write(
        f"\nRESULT: POKETE score={score} caught={caught} money={money}\n"
    )
    sys.stdout.flush()
    record_score(args.scorelog, score)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
