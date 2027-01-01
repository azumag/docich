import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tomllib

import pytest

ROOT = Path(__file__).resolve().parents[1]
BRAIN = ROOT / "brains/moon-buggy/brain.py"


def pane(*, score=0, level=1, crater_start=None, crater_width=2, craters=(), meteor_x=None, airborne=False):
    lines = [""] * 24
    ground = ["#"] * 80
    specs = list(craters)
    if crater_start is not None:
        specs.append((crater_start, crater_width))
    for start, width in specs:
        for x in range(start, min(start + width, 80)):
            ground[x] = " "
    baseline = [" "] * 80
    if meteor_x is not None:
        baseline[meteor_x] = "O"
    if not airborne:
        baseline[68:75] = list("(|)-(|)")
    lines[19] = "".join(baseline)
    lines[20] = "".join(ground)
    lines[21] = "#" * 80
    lines[22] = "SPC,j:jump  a,l:fire  q,n:abort game  r,C-l:redraw"
    lines[23] = f"                                    level: {level}    lives: 3     score: {score}"
    return "\n".join(lines)


PLAY = pane()


def run(raw, weights, extra_env=None):
    proc = subprocess.run(
        [sys.executable, str(BRAIN)], input=raw, capture_output=True,
        text=True, timeout=15,
        env={**os.environ, "DOCICH_BRAIN_WEIGHTS": str(weights), **(extra_env or {})},
    )
    assert proc.stderr == ""
    return proc.returncode, json.loads(proc.stdout)


def decide(text, tmp_path):
    code, out = run(json.dumps({"game": "moon-buggy", "text": text}), tmp_path / "weights.json")
    assert code == 0
    return out["actions"]


def test_safe_ground_waits(tmp_path):
    assert decide(PLAY, tmp_path) == []
    assert decide(PLAY, tmp_path) == decide(PLAY, tmp_path)


def test_jumps_only_for_near_crater(tmp_path):
    immediate = [{"type": "key", "keys": ["Space"]}]
    assert decide(pane(crater_start=64), tmp_path) == immediate
    assert decide(pane(crater_start=20), tmp_path) == []
    assert decide(pane(crater_start=55, crater_width=1), tmp_path) == []
    assert decide(pane(crater_start=56, crater_width=1), tmp_path) == [
        {"type": "wait", "ms": 400}, {"type": "key", "keys": ["Space"]},
    ]
    assert decide(pane(crater_start=60, crater_width=1), tmp_path) == [
        {"type": "wait", "ms": 80}, {"type": "key", "keys": ["Space"]},
    ]
    assert decide(pane(crater_start=61, crater_width=1), tmp_path) == immediate
    assert decide(pane(crater_start=55, crater_width=8), tmp_path) == []
    assert decide(pane(crater_start=62, crater_width=5), tmp_path) == immediate
    assert decide(pane(crater_start=61, crater_width=9), tmp_path) == []
    assert decide(pane(crater_start=72, crater_width=2), tmp_path) == []


def test_nearest_crater_controls_the_jump_timing(tmp_path):
    # The left crater is a later threat.  If it were selected instead of the
    # rightmost approaching crater, this observation would schedule a wait
    # rather than jumping immediately for the crater already at the trigger.
    assert decide(pane(craters=[(60, 1), (64, 2)]), tmp_path) == [{"type": "key", "keys": ["Space"]}]


def test_fires_only_at_meteor_in_range(tmp_path):
    assert decide(pane(meteor_x=50), tmp_path) == [{"type": "key", "keys": ["l"]}]
    assert decide(pane(meteor_x=20), tmp_path) == []


def test_airborne_frames_do_not_fire_or_rejump(tmp_path):
    assert decide(pane(crater_start=64, meteor_x=50, airborne=True), tmp_path) == []


@pytest.mark.parametrize("text", [
    "", "broken pane", "moon-buggy", "y:start game", "y,RET:new game",
    "Game Over", "Main Menu", "difficulty", "Press any key...",
    PLAY + "\ny,RET:new game", PLAY + "\ny:start game",
    PLAY + "\nEnter your name", "score: 2", "level: 1",
])
def test_non_play_is_silent(text, tmp_path):
    assert decide(text, tmp_path) == []


@pytest.mark.parametrize("raw", ["not json", "", "[]", "null", "{}", '{"text":42}', '{"text":null}'])
def test_bad_input(raw, tmp_path):
    assert run(raw, tmp_path / "missing") == (2, {"actions": []})


def test_weight_hot_swap(tmp_path):
    play = pane(meteor_x=38)
    weights = tmp_path / "weights.json"
    weights.write_text('{"laser_period":7}')
    assert decide(play, tmp_path) == []
    weights.write_text('{"laser_period":40}')
    assert decide(play, tmp_path) == [{"type": "key", "keys": ["l"]}]


@pytest.mark.parametrize("raw", ['bad', '[]', '{"laser_period":"q"}', '{"laser_period":null}', '{"laser_period":true}', '{"laser_period":NaN}', '{"laser_period":Infinity}'])
def test_invalid_weights_fall_back(raw, tmp_path):
    (tmp_path / "weights.json").write_text(raw)
    assert decide(pane(meteor_x=50), tmp_path) == [{"type": "key", "keys": ["l"]}]


def test_ab_arm_uses_its_pinned_snapshot_instead_of_live_weights(tmp_path):
    weights = tmp_path / "weights.json"
    weights.write_text('{"laser_period":7}')
    active = tmp_path / "active.json"
    pinned = {"laser_period": 40}
    digest = hashlib.sha256(
        json.dumps(pinned, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    experiment_id = "12345678-1234-5678-1234-567812345678"
    active.write_text(json.dumps({
        "schema_version": 1,
        "experiment_id": experiment_id,
        "match_id": f"{experiment_id}:0",
        "index": 0,
        "arm": "A",
        "weights": pinned,
        "weights_sha256": digest,
    }))
    env = {
        "DOCICH_MOON_BUGGY_AB_ACTIVE": str(active),
        "DOCICH_MOON_BUGGY_AB_EXPERIMENT_ID": experiment_id,
        "DOCICH_MOON_BUGGY_AB_MATCH_INDEX": "0",
    }
    proc = subprocess.run(
        [sys.executable, str(BRAIN)],
        input=json.dumps({"game": "moon-buggy", "text": pane(meteor_x=38)}),
        capture_output=True, text=True, timeout=15,
        env={**os.environ, "DOCICH_BRAIN_WEIGHTS": str(weights), **env},
    )
    assert proc.returncode == 0 and proc.stderr == ""
    assert json.loads(proc.stdout)["actions"] == [{"type": "key", "keys": ["l"]}]


def test_ab_arm_with_wrong_arm_fails_closed(tmp_path):
    experiment_id = "12345678-1234-5678-1234-567812345678"
    active = tmp_path / "active.json"
    pinned = {"laser_period": 8}
    digest = hashlib.sha256(
        json.dumps(pinned, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    active.write_text(json.dumps({
        "schema_version": 1,
        "experiment_id": experiment_id,
        "match_id": f"{experiment_id}:0",
        "index": 0,
        "arm": "B",  # ABBA index 0 is A.
        "weights": pinned,
        "weights_sha256": digest,
    }))
    env = {
        "DOCICH_MOON_BUGGY_AB_ACTIVE": str(active),
        "DOCICH_MOON_BUGGY_AB_EXPERIMENT_ID": experiment_id,
        "DOCICH_MOON_BUGGY_AB_MATCH_INDEX": "0",
    }
    proc = subprocess.run(
        [sys.executable, str(BRAIN)], input=json.dumps({"game": "moon-buggy", "text": PLAY}),
        capture_output=True, text=True, timeout=15,
        env={**os.environ, **env},
    )
    assert proc.returncode == 0 and proc.stderr == ""
    assert json.loads(proc.stdout)["actions"] == []


def test_config_contract():
    cfg = tomllib.loads((ROOT / "config/games/moon-buggy.toml").read_text())
    assert cfg["cli"]["command"] == "/bin/sh games/cli-wrappers/moon-buggy_docich.sh"
    assert cfg["agent"]["enabled"] is True
    assert cfg["agent"]["brain"] == "command"
    assert cfg["agent"]["command"] == ["python3", "brains/moon-buggy/brain.py"]
    assert cfg["corner"]["self_play"] and cfg["corner"]["intro"]
    assert cfg["retro_corner"]["unattended"]
    assert cfg["lifecycle"]["require_round_boundary"] is False
