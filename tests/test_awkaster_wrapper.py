"""awkaster vendored source and match-loop wrapper."""
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "games" / "cli-wrappers" / "awkaster_docich.sh"


def _awk_function(source: str, name: str) -> str:
    start = source.index(f"function {name}(")
    opening = source.index("{", start)
    depth = 0
    for pos in range(opening, len(source)):
        if source[pos] == "{":
            depth += 1
        elif source[pos] == "}":
            depth -= 1
            if depth == 0:
                return source[start:pos + 1]
    raise AssertionError(f"unterminated awk function: {name}")


def test_awkaster_config_and_vendored_source():
    text = (ROOT / "config" / "games" / "awkaster.toml").read_text(encoding="utf-8")
    assert 'command = "/bin/sh games/cli-wrappers/awkaster_docich.sh"' in text
    assert 'requires = ["gawk"]' in text
    assert "self_play = true" in text
    source = (ROOT / "games" / "awkaster" / "awkaster.awk").read_text(encoding="utf-8")
    assert "AWKASTER_AUTO" in source
    assert "function autoplay_key" in source
    assert "function clearShot" in source
    assert "atan2(cross, dot)" in source
    assert "autoRot" in source
    assert "function quick_turn_left" in source
    assert "function quick_turn_right" in source
    assert "angle / 2" in source
    assert "return toupper(ROTL_KEY)" in source
    assert "return toupper(ROTR_KEY)" in source
    assert "avoidClearFrames" in source
    assert "curTileX == pathX[pathIdx]" in source
    assert "stuckFrames >= 30" in source
    assert "pathIdx = pathIdx - back + 1" in source
    assert "function retreat_progress" in source
    assert "distSP(monsterIdx, nx, ny) < 0.51" in source
    assert "avoidProbeX = nx" in source
    assert "worldMap(avoidProbeX, ny) == 0" in source
    assert "function clearShotFrom" in source
    assert "distPP(posX, posY, tx, ty) >= 1.2" in source
    assert "progress -= 0.5" in source
    assert "retreatKey = moveKeys[retreatIdx]" in source
    assert "function moveBullet" in source
    assert "moveSprite(n, 0.6)" in source
    assert "mobileThreat" in source
    assert "dist < 2 || mobileThreat" in source
    assert "if (chaseX != 0 && worldMap" in source
    assert "if (chaseY != 0 && worldMap" in source
    assert "frames >= 1000" in source
    assert "AWKASTER_SEED" in source
    assert "AWKASTER_SCORELOG" in source
    assert (ROOT / "games" / "awkaster" / "LICENSE").is_file()


@pytest.mark.skipif(shutil.which("gawk") is None, reason="gawk not installed")
def test_retreat_progress_rejects_a_destination_inside_another_monster(tmp_path):
    source = (ROOT / "games" / "awkaster" / "awkaster.awk").read_text(encoding="utf-8")
    retreat = _awk_function(source, "retreat_progress")
    script = tmp_path / "retreat_case.awk"
    script.write_text(
        "function worldMap(x, y) { return 0 }\n"
        "function distPP(x1, y1, x2, y2) { return sqrt((x1 - x2) * (x1 - x2) + (y1 - y2) * (y1 - y2)) }\n"
        "function distSP(i, x, y) { return distPP(sprite[i][\"posX\"], sprite[i][\"posY\"], x, y) }\n"
        "function clearShotFrom(px, py, tx, ty) { return 1 }\n"
        + retreat
        + "\nBEGIN {\n"
        + "  MOVF_KEY = \"w\"; MOVB_KEY = \"s\"; MOVL_KEY = \"a\"; MOVR_KEY = \"d\"\n"
        + "  posX = 10; posY = 10; dirX = 1; dirY = 0; moveSpeed = 0.8\n"
        + "  sprite[1][\"type\"] = \"monster\"; sprite[1][\"posX\"] = 9.2; sprite[1][\"posY\"] = 10\n"
        + "  print retreat_progress(MOVB_KEY, 12, 10)\n"
        + "  delete sprite[1]\n"
        + "  print (retreat_progress(MOVB_KEY, 12, 10) > 0.7)\n"
        + "}\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        ["gawk", "-f", str(script)], capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().splitlines() == ["-1", "1"]


@pytest.mark.skipif(shutil.which("gawk") is None, reason="gawk not installed")
def test_avoidance_does_not_clear_into_a_diagonal_wall(tmp_path):
    source = (ROOT / "games" / "awkaster" / "awkaster.awk").read_text(encoding="utf-8")
    functions = "".join(
        _awk_function(source, name) + "\n"
        for name in (
            "distSP", "distPP", "inPosition", "clearShotFrom", "clearShot",
            "quick_turn_left", "quick_turn_right", "retreat_progress", "autoplay_key",
        )
    )
    script = tmp_path / "avoid_case.awk"
    script.write_text(
        "function worldMap(x, y) {\n"
        "  if (x == 10.8 && y == 10) return 0\n"
        "  if (x == 10.8 && y == 10.8) return 1\n"
        "  return 0\n"
        "}\n"
        + functions
        + "\nBEGIN {\n"
        + "  MOVF_KEY = \"w\"; MOVB_KEY = \"s\"; MOVL_KEY = \"a\"; MOVR_KEY = \"d\"\n"
        + "  ROTL_KEY = \"q\"; ROTR_KEY = \"e\"; UWIN_KEY = \"u\"; EXIT_KEY = \"x\"; FIRE_KEY = \" \"\n"
        + "  moves = 1; frames = 0; reloadTimeLeft = 0\n"
        + "  posX = 10; posY = 10; dirX = 0.8; dirY = 0.8; moveSpeed = 1; rotSpeed = 0.1\n"
        + "  avoidTurn = 1; avoidClearFrames = 0\n"
        + "  print autoplay_key(), avoidTurn, avoidClearFrames\n"
        + "}\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        ["gawk", "-f", str(script)], capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().split() == ["Q", "1", "0"]


@pytest.mark.skipif(shutil.which("gawk") is None, reason="gawk not installed")
def test_movesprite_reports_zero_when_an_orthogonal_step_is_blocked(tmp_path):
    source = (ROOT / "games" / "awkaster" / "awkaster.awk").read_text(encoding="utf-8")
    move_sprite = _awk_function(source, "moveSprite")
    script = tmp_path / "move_sprite_case.awk"
    script.write_text(
        "function worldMap(y, x) {\n"
        "  if (y == 10.5 && x == 2.2) return 0\n"
        "  if (y == 10.5 && x == 1.6) return 1\n"
        "  return 0\n"
        "}\n"
        + move_sprite
        + "\nBEGIN {\n"
        + "  sprite[1][\"posX\"] = 10.5; sprite[1][\"posY\"] = 2.2\n"
        + "  sprite[1][\"dirX\"] = 0; sprite[1][\"dirY\"] = -1\n"
        + "  print moveSprite(1, 0.6), sprite[1][\"posX\"], sprite[1][\"posY\"]\n"
        + "  sprite[2][\"posX\"] = 10.5; sprite[2][\"posY\"] = 2.2\n"
        + "  sprite[2][\"dirX\"] = 1; sprite[2][\"dirY\"] = 0\n"
        + "  print moveSprite(2, 0.6), sprite[2][\"posX\"], sprite[2][\"posY\"]\n"
        + "}\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        ["gawk", "-f", str(script)], capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 0, result.stderr
    lines = result.stdout.strip().splitlines()
    assert lines[0].split() == ["0", "10.5", "2.2"]
    assert lines[1].split() == ["1", "11.1", "2.2"]


def test_awkaster_wrapper_runs_matches_and_records_scores(tmp_path):
    fake = tmp_path / "gawk"
    fake.write_text(
        "#!/bin/sh\n"
        "printf 'YOU WIN! YOUR SCORE: 100\\n'\n"
        "printf '{\"ts\":1,\"game\":\"awkaster\",\"score\":100,\"source\":\"wrapper\"}\\n' "
        ">> \"$AWKASTER_SCORELOG\"\n",
        encoding="utf-8",
    )
    fake.chmod(0o700)
    scorelog = tmp_path / "run" / "scores" / "awkaster.jsonl"
    env = os.environ.copy()
    env.pop("AWKASTER_SCORELOG", None)
    env.update({
        "GAWK_BIN": str(fake),
        "AWKASTER_MAX_MATCHES": "2",
        "AWKASTER_SCORELOG": str(scorelog),
    })
    result = subprocess.run(
        ["/bin/sh", str(WRAPPER)], env=env, capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    rows = [json.loads(line) for line in scorelog.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 2
    assert all(row["game"] == "awkaster" for row in rows)


def test_awkaster_wrapper_rejects_invalid_match_limit(tmp_path):
    env = os.environ.copy()
    env.update({
        "GAWK_BIN": "/bin/true",
        "AWKASTER_MAX_MATCHES": "0",
        "AWKASTER_SCORELOG": str(tmp_path / "scores.jsonl"),
    })
    result = subprocess.run(
        ["/bin/sh", str(WRAPPER)], env=env, capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 2


@pytest.mark.skipif(shutil.which("gawk") is None, reason="gawk not installed")
def test_awkaster_real_gawk_autoplay_finishes_and_records_score(tmp_path):
    scorelog = tmp_path / "scores" / "awkaster.jsonl"
    scorelog.parent.mkdir(parents=True)
    env = {
        **os.environ,
        "AWKASTER_AUTO": "1",
        "AWKASTER_SEED": "7",
        "AWKASTER_SCORELOG": str(scorelog),
    }
    result = subprocess.run(
        ["gawk", "-f", str(ROOT / "games" / "awkaster" / "awkaster.awk")],
        env=env, capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert "YOU WIN!" in result.stdout
    rows = [json.loads(line) for line in scorelog.read_text(encoding="utf-8").splitlines()]
    assert rows and rows[-1]["game"] == "awkaster"
