"""Hunt the Wumpus auto-player and tracked wrapper."""
import json
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "games" / "cli-wrappers" / "wumpus_docich.sh"
sys.path.insert(0, str(ROOT / "games"))
import wumpus_auto  # noqa: E402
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


def test_wumpus_double_draft_requires_two_adjacent_pits():
    player = wumpus_auto.Player()
    player.observe(
        "I FEEL A DRAFT\nI FEEL A DRAFT\nYOU ARE IN ROOM 1\n"
        "TUNNELS LEAD TO 2 5 8\n"
    )
    neighbors = set(wumpus_auto.CAVE[0])
    pairs = player.infer()["pit_pairs"]
    assert pairs
    assert all(set(pair) <= neighbors for pair in pairs)


def test_wumpus_single_draft_is_an_exact_adjacent_pit_count():
    player = wumpus_auto.Player()
    player.observe(
        "I FEEL A DRAFT\nYOU ARE IN ROOM 1\n"
        "TUNNELS LEAD TO 2 5 8\n"
    )
    neighbors = set(wumpus_auto.CAVE[0])
    pairs = player.infer()["pit_pairs"]
    assert pairs
    assert all(len(set(pair) & neighbors) == 1 for pair in pairs)


def test_wumpus_bat_snatch_marks_the_entered_room_as_a_bat():
    player = wumpus_auto.Player()
    player.pending_move = 2
    player.observe(
        "ZAP--SUPER BAT SNATCH! ELSEWHEREVILLE FOR YOU!\n"
        "YOU ARE IN ROOM 1\nTUNNELS LEAD TO 2 5 8\n"
    )
    assert 1 in player.known_bats
    assert all(1 in pair for pair in player.infer()["bat_pairs"])


def test_wumpus_awake_wumpus_may_share_a_hazard_room():
    player = wumpus_auto.Player()
    player.wumpus_woke = True
    player.known_bats.add(8)
    player.not_wumpus.update(set(range(20)) - {8})
    assert player.infer()["wumpus_candidates"] == {8}


def test_wumpus_wake_transforms_candidates_by_one_tunnel():
    player = wumpus_auto.Player()
    player.wumpus_positive.append({1, 2})
    player.not_wumpus.update(set(range(20)) - {1, 2})
    player.observe("MISSED\nYOU ARE IN ROOM 1\nTUNNELS LEAD TO 2 5 8\n")
    # The pre-move support was {1,2}.  Staying or moving one tunnel reaches
    # {0,1,2,3,9,11}; the post-move no-smell observation in room 0 then
    # excludes 0,1,4,7, leaving exactly the rooms below.
    assert player.infer()["wumpus_candidates"] == {2, 3, 9, 11}


def test_wumpus_missed_arrow_path_is_negative_premove_evidence():
    player = wumpus_auto.Player()
    player.wumpus_positive.append({1, 4})
    player.not_wumpus.update(set(range(20)) - {1, 4})
    player.last_shot_path = [1]
    player.observe("MISSED\nYOU ARE IN ROOM 1\nTUNNELS LEAD TO 2 5 8\n")
    # Room 1 cannot have contained the pre-move Wumpus because the valid arrow
    # passed through it and missed.  Only pre-move room 4 remains; after the
    # one-step wake move and the post-move no-smell observation, {3,5} remain.
    assert player.infer()["wumpus_candidates"] == {3, 5}


def test_wumpus_shoots_a_simple_path_covering_every_wumpus_candidate():
    player = wumpus_auto.Player()
    player.room = 0
    candidates = {1, 4}
    player.wumpus_positive.append(set(wumpus_auto.CAVE[0]))
    player.not_wumpus.update(set(range(20)) - candidates)
    kind, path = player.choose()
    assert kind == "S"
    assert candidates <= set(path)
    assert len(path) <= 5
    assert player.room not in path
    assert len(path) == len(set(path))


def test_wumpus_uses_first_arrow_as_probe_when_frontier_is_trapped():
    player = wumpus_auto.Player()
    player.observe(
        "I FEEL A DRAFT\nI FEEL A DRAFT\nYOU ARE IN ROOM 1\n"
        "TUNNELS LEAD TO 2 5 8\n"
    )
    kind, path = player.choose()
    assert kind == "S"
    assert 3 <= len(path) <= 5
    assert player.room not in path


def test_wumpus_arrow_path_tiebreaks_away_from_previous_missed_path():
    player = wumpus_auto.Player()
    player.room = 0
    targets = set(range(20)) - {0, 1, 4, 7}
    _cover, first = player._best_arrow_path(targets)
    cover, second = player._best_arrow_path(targets, avoid=set(first))
    assert cover >= 3
    assert len(set(second) & set(first)) < len(set(first))


def test_wumpus_speculative_probe_keeps_two_arrows_in_reserve():
    player = wumpus_auto.Player()
    player.observe(
        "I FEEL A DRAFT\nI FEEL A DRAFT\nYOU ARE IN ROOM 1\n"
        "TUNNELS LEAD TO 2 5 8\n"
    )
    player.shots = wumpus_auto.SPECULATIVE_PROBE_LIMIT - 1
    kind, _value = player.choose()
    assert kind == "S"
    player.shots = wumpus_auto.SPECULATIVE_PROBE_LIMIT
    kind, _value = player.choose()
    assert kind == "M"


def test_wumpus_does_not_probe_when_frontier_is_proven_safe():
    player = wumpus_auto.Player()
    player.observe("YOU ARE IN ROOM 1\nTUNNELS LEAD TO 2 5 8\n")
    kind, _value = player.choose()
    assert kind == "M"


def test_wumpus_max_turns_stops_instead_of_sending_invalid_quit(tmp_path):
    fake = tmp_path / "wumpus-stall"
    fake.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "print('INSTRUCTIONS (Y-N)')\nprint('?', flush=True)\n"
        "sys.stdin.readline()\n"
        "print('YOU ARE IN ROOM 1')\nprint('TUNNELS LEAD TO 2 5 8')\n"
        "print('SHOOT OR MOVE (S-M)')\nprint('?', flush=True)\n"
        "sys.stdin.readline()\n",
        encoding="utf-8",
    )
    fake.chmod(0o700)
    result = subprocess.run(
        [
            sys.executable, str(ROOT / "games" / "wumpus_auto.py"),
            "--bin", str(fake), "--seed", "1", "--delay", "0", "--max-turns", "0",
        ],
        capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 0, result.stderr
    assert "RESULT: END" in result.stdout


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
