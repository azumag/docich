"""External driver for the original pokete package."""
import importlib.util
import json
import os
from pathlib import Path
import pty
import subprocess
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]
DRIVER = ROOT / "games" / "pokete_auto.py"
WRAPPER = ROOT / "games" / "cli-wrappers" / "pokete_docich.sh"
FAKE = r'''#!/usr/bin/env python3
import json, os, pathlib, sys, time
save_dir = pathlib.Path(sys.argv[sys.argv.index("--save_dir") + 1])
log = pathlib.Path(os.environ["FAKE_POKETE_LOG"])
log.parent.mkdir(parents=True, exist_ok=True)
with log.open("a", encoding="utf-8") as f:
    f.write("ARGS " + " ".join(sys.argv[1:]) + "\n")
exit_requested = False
battle_announced = False
while True:
    ch = sys.stdin.read(1)
    if not ch:
        break
    with log.open("a", encoding="utf-8") as f:
        f.write(ch.encode("utf-8").hex() + "\n")
    if exit_requested and ch in {"y", "\r", " "}:
        with log.open("a", encoding="utf-8") as f:
            f.write("EXIT_GRACEFUL\n")
        break
    exit_requested = ch == "2"
    if ch == " " and not battle_announced:
        print("1: Attack  2: Run!", flush=True)
        battle_announced = True
    path = save_dir / "pokete.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["money"] = int(data.get("money", 0)) + 2
    data["time"] = int(data.get("time", 0)) + 1
    # atomic update: the driver can read the save at any moment, including
    # mid-write, so never leave a partial JSON document in place.
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, path)
'''


def _write_fake(tmp_path):
    fake = tmp_path / "pokete"
    fake.write_text(FAKE, encoding="utf-8")
    fake.chmod(0o700)
    return fake


def _driver_module():
    spec = importlib.util.spec_from_file_location("pokete_auto", DRIVER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_pokete_config_uses_real_package_and_external_driver():
    text = (ROOT / "config" / "games" / "pokete.toml").read_text(encoding="utf-8")
    assert 'command = "/bin/sh games/cli-wrappers/pokete_docich.sh"' in text
    assert 'requires = ["pokete"]' in text
    assert "require_round_boundary = true" in text
    assert "self_play = true" in text
    assert (ROOT / "games" / "pokete_auto.py").is_file()


def test_pokete_driver_sets_pty_size_for_child(tmp_path):
    try:
        master, slave = pty.openpty()
        os.close(master)
        os.close(slave)
    except OSError:
        pytest.skip("pty unavailable")
    fake = tmp_path / "pokete"
    size_file = tmp_path / "size.txt"
    fake.write_text(
        "#!/usr/bin/env python3\n"
        "import os, pathlib\n"
        "size = os.get_terminal_size()\n"
        "pathlib.Path(os.environ['FAKE_POKETE_SIZE']).write_text(\n"
        "    f'{size.columns}x{size.lines}')\n",
        encoding="utf-8",
    )
    fake.chmod(0o700)
    env = {**os.environ, "FAKE_POKETE_SIZE": str(size_file)}
    result = subprocess.run(
        [
            "python3", str(DRIVER), "--bin", str(fake),
            "--save-dir", str(tmp_path / "save"),
            "--scene-seconds", "1", "--startup-delay", "0.05", "--reset",
        ],
        env=env, capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert size_file.read_text(encoding="utf-8") == "80x24"


def test_pokete_driver_sends_keys_and_reads_save(tmp_path):
    fake = _write_fake(tmp_path)
    log = tmp_path / "log"
    save_dir = tmp_path / "save"
    scorelog = tmp_path / "scores" / "pokete.jsonl"
    env = {**os.environ, "FAKE_POKETE_LOG": str(log)}
    result = subprocess.run(
        [
            "python3", str(DRIVER), "--bin", str(fake),
            "--save-dir", str(save_dir), "--scorelog", str(scorelog),
            # Enter is the 7th key and Space the 13th; with the 50ms
            # startup delay and interval they arrive near 0.35s and 0.65s.
            "--scene-seconds", "1.5", "--key-interval", "0.05",
            "--startup-delay", "0.05", "--reset",
        ],
        env=env, capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 0, result.stderr
    lines = log.read_text(encoding="utf-8").splitlines()
    assert lines[0].startswith("ARGS ")
    assert "--save_dir" in lines[0] and "--no_audio" in lines[0]
    sent_hex = [line for line in lines[1:] if len(line) == 2]
    sent = [bytes.fromhex(line).decode("ascii") for line in sent_hex]
    assert any(ch in {"y", "w", "a", "s", "d"} for ch in sent), lines
    assert "\r" in sent, sent
    assert " " in sent, sent
    assert "E" not in sent and "S" not in sent, sent
    assert "EXIT_GRACEFUL" in lines, lines
    assert sent[-2:] == ["2", "y"], sent
    assert sent[-6:-2] == ["y"] * 4, sent
    saved = json.loads((save_dir / "pokete.json").read_text(encoding="utf-8"))
    assert saved["x"] == 72 and saved["y"] == 9
    assert saved["pokes"]["0"]["attacks"] == ["stone_crush", "tackle"]
    rows = [json.loads(line) for line in scorelog.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    assert rows[0]["game"] == "pokete"
    assert rows[0]["score"] > 0
    # The persistent save starts with caught=1/xp=50/money=10.  Those baseline
    # values belong to earlier progression and must not be re-reported as this
    # scene's match score.
    assert rows[0]["score"] < 100


def test_pokete_driver_preserves_progress_and_normalizes_scene_start(tmp_path):
    fake = _write_fake(tmp_path)
    log = tmp_path / "log"
    save_dir = tmp_path / "save"
    save_path = save_dir / "pokete.json"
    env = {**os.environ, "FAKE_POKETE_LOG": str(log)}

    def run_scene(seconds="0.8", reset=False):
        command = [
            "python3", str(DRIVER), "--bin", str(fake),
            "--save-dir", str(save_dir), "--scene-seconds", seconds,
            "--key-interval", "0.05", "--startup-delay", "0.05",
        ]
        if reset:
            command.append("--reset")
        result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=15)
        assert result.returncode == 0, result.stderr

    run_scene(reset=True)
    first = json.loads(save_path.read_text(encoding="utf-8"))
    first["pokes"]["0"]["hp"] = 7
    first["x"] = 1
    first["y"] = 1
    first["map"] = "intromap"
    save_path.write_text(json.dumps(first), encoding="utf-8")

    run_scene()
    second = json.loads(save_path.read_text(encoding="utf-8"))
    assert second["money"] > first["money"]
    assert second["pokes"]["0"]["hp"] == 7
    assert (second["map"], second["x"], second["y"]) == ("playmap_1", 72, 9)


def test_pokete_driver_recovers_interrupted_save_from_pre_scene_backup(tmp_path):
    fake = _write_fake(tmp_path)
    save_dir = tmp_path / "save"
    save_path = save_dir / "pokete.json"
    env = {**os.environ, "FAKE_POKETE_LOG": str(tmp_path / "log")}
    command = [
        "python3", str(DRIVER), "--bin", str(fake),
        "--save-dir", str(save_dir), "--scene-seconds", "0.8",
        "--key-interval", "0.05", "--startup-delay", "0.05", "--reset",
    ]
    result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    # The pre-scene backup intentionally belongs to the previous scene, so its
    # money can be lower than the first scene's final save.  Comparing those
    # two live values made the test depend on how many keys fitted into each
    # wall-clock scene.  Give the backup itself a deterministic progression
    # value before corrupting the main save; recovery must preserve at least
    # that value while the second scene may add more.
    backup = json.loads((save_dir / "pokete.backup.json").read_text(encoding="utf-8"))
    backup["money"] = 123
    (save_dir / "pokete.backup.json").write_text(json.dumps(backup), encoding="utf-8")
    save_path.write_text('{"partial":', encoding="utf-8")

    command.remove("--reset")
    result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    recovered = json.loads(save_path.read_text(encoding="utf-8"))
    assert recovered["money"] >= 123
    assert (recovered["map"], recovered["x"], recovered["y"]) == ("playmap_1", 72, 9)


def test_pokete_driver_restores_backup_when_main_save_is_missing(tmp_path):
    fake = _write_fake(tmp_path)
    save_dir = tmp_path / "save"
    save_path = save_dir / "pokete.json"
    env = {**os.environ, "FAKE_POKETE_LOG": str(tmp_path / "log")}
    command = [
        "python3", str(DRIVER), "--bin", str(fake),
        "--save-dir", str(save_dir), "--scene-seconds", "0.8",
        "--key-interval", "0.05", "--startup-delay", "0.05", "--reset",
    ]
    result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    progressed = json.loads(save_path.read_text(encoding="utf-8"))
    progressed["money"] = 999
    save_path.write_text(json.dumps(progressed), encoding="utf-8")
    (save_dir / "pokete.backup.json").write_text(json.dumps(progressed), encoding="utf-8")
    save_path.unlink()

    command.remove("--reset")
    result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    recovered = json.loads(save_path.read_text(encoding="utf-8"))
    # Before the restore path was unconditional, the missing main save caused
    # a fresh money=10 seed to be written before backup recovery could run.
    assert recovered["money"] >= 999


def test_drain_output_returns_at_eof_instead_of_busy_waiting():
    module = _driver_module()
    read_fd, write_fd = os.pipe()
    os.close(write_fd)
    started = time.monotonic()
    try:
        module.drain_output(read_fd, 0.5, output_tail=bytearray())
    finally:
        os.close(read_fd)
    assert time.monotonic() - started < 0.25


def test_battle_active_uses_only_the_newest_terminal_frame():
    module = _driver_module()
    battle_frame = b"\x1b[H" + (b"b" * 2100) + b"1: Attack  2: Run"
    overworld_frame = b"\x1b[H" + (b"o" * 2600) + b"1: Deck  2: Quit  3: Map"
    tail = bytearray((battle_frame + overworld_frame)[-4096:])
    # Both complete frames do not fit in the 4096-byte tail, but the stale
    # battle menu can still remain there after an overworld redraw.
    assert b"1: Attack" in tail
    assert not module.battle_active(tail)
    active = bytearray(overworld_frame + battle_frame)
    assert module.battle_active(active)
    partial_redraw = bytearray(battle_frame + b"\x1b[H" + (b"o" * 200))
    assert module.battle_active(partial_redraw)


def test_pokete_wrapper_runs_two_scenes(tmp_path):
    fake = _write_fake(tmp_path)
    log = tmp_path / "log"
    scorelog = tmp_path / "run" / "scores" / "pokete.jsonl"
    env = {
        **os.environ,
        "FAKE_POKETE_LOG": str(log),
        "POKETE_BIN": str(fake),
        "POKETE_MAX_MATCHES": "2",
        "POKETE_SCENE_SECONDS": "1",
        "POKETE_SCORELOG": str(scorelog),
        "POKETE_SAVE_DIR": str(tmp_path / "save"),
    }
    result = subprocess.run(
        ["/bin/sh", str(WRAPPER)], env=env, capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert "Another game?" in result.stdout
    rows = [json.loads(line) for line in scorelog.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 2
    assert all(row["game"] == "pokete" for row in rows)
    persisted = json.loads((tmp_path / "save" / "pokete.json").read_text(encoding="utf-8"))
    assert persisted["money"] > 10


def test_pokete_wrapper_rejects_invalid_scene_seconds(tmp_path):
    env = {
        **os.environ,
        "POKETE_BIN": "/bin/true",
        "POKETE_SCENE_SECONDS": "0",
        "POKETE_SCORELOG": str(tmp_path / "scores.jsonl"),
    }
    result = subprocess.run(
        ["/bin/sh", str(WRAPPER)], env=env, capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 2
