"""awkaster vendored source and match-loop wrapper."""
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "games" / "cli-wrappers" / "awkaster_docich.sh"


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
    assert "function clearShotFrom" in source
    assert "distPP(posX, posY, tx, ty) >= 1.2" in source
    assert "progress -= 0.5" in source
    assert "retreatKey = moveKeys[retreatIdx]" in source
    assert "function moveBullet" in source
    assert "moveSprite(n, 0.6)" in source
    assert "mobileThreat" in source
    assert "dist < 2 || mobileThreat" in source
    assert "frames >= 1000" in source
    assert "AWKASTER_SEED" in source
    assert "AWKASTER_SCORELOG" in source
    assert (ROOT / "games" / "awkaster" / "LICENSE").is_file()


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
