"""Hunt the Wumpus auto-player and tracked wrapper."""
import json
import os
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "games" / "cli-wrappers" / "wumpus_docich.sh"
FAKE_WUMPUS = r'''#!/usr/bin/env python3
import sys

def ask(prompt):
    print(prompt)
    print("?", flush=True)
    return sys.stdin.readline().strip()

ask("INSTRUCTIONS (Y-N)")
print("YOU ARE IN ROOM 1")
print("TUNNELS LEAD TO 2 5 8")
print(flush=True)
cmd = ask("SHOOT OR MOVE (S-M)")
if cmd == "M":
    ask("WHERE TO")
    print("AHA! YOU GOT THE WUMPUS!")
    print("HEE HEE HEE - THE WUMPUS'LL GET YOU NEXT TIME!!")
else:
    print("MISSED")
ask("SAME SETUP (Y-N)")
'''


def test_wumpus_config_and_auto_player_files():
    text = (ROOT / "config" / "games" / "wumpus.toml").read_text(encoding="utf-8")
    assert 'command = "/bin/sh games/cli-wrappers/wumpus_docich.sh"' in text
    assert 'requires = ["wumpus"]' in text
    assert "self_play = true" in text
    assert (ROOT / "games" / "wumpus_auto.py").is_file()


def test_wumpus_wrapper_plays_two_matches_and_records_score(tmp_path):
    fake = tmp_path / "wumpus"
    fake.write_text(FAKE_WUMPUS, encoding="utf-8")
    fake.chmod(0o700)
    scorelog = tmp_path / "run" / "scores" / "wumpus.jsonl"
    env = os.environ.copy()
    env.pop("WUMPUS_SCORELOG", None)
    env.update({
        "WUMPUS_BIN": str(fake),
        "WUMPUS_MAX_MATCHES": "2",
        "WUMPUS_SCORELOG": str(scorelog),
        "DOCICH_SELFPLAY_DELAY": "0",
    })
    result = subprocess.run(
        ["/bin/sh", str(WRAPPER)], env=env, capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    rows = [json.loads(line) for line in scorelog.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 2
    assert all(row["game"] == "wumpus" for row in rows)
    assert all(type(row["score"]) is int and row["score"] >= 0 for row in rows)


def test_wumpus_wrapper_rejects_invalid_match_limit(tmp_path):
    env = os.environ.copy()
    env.update({
        "WUMPUS_BIN": "/bin/true",
        "WUMPUS_MAX_MATCHES": "0",
        "WUMPUS_SCORELOG": str(tmp_path / "scores.jsonl"),
    })
    result = subprocess.run(
        ["/bin/sh", str(WRAPPER)], env=env, capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 2
