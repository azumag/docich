"""Tracked GNU Robots wrapper: match cap, state-scoped scorelog, tracked path."""
import json
import os
from pathlib import Path
import subprocess


ROOT = Path(__file__).resolve().parents[1]
WRAPPER = ROOT / "games" / "gnurobots" / "gnurobots_docich.sh"


def test_gnurobots_config_launches_deployed_tracked_wrapper():
    text = (ROOT / "config" / "games" / "gnurobots.toml").read_text(encoding="utf-8")
    assert 'command = "/bin/sh games/gnurobots/gnurobots_docich.sh"' in text
    assert "/usr/local/bin/gnurobots_docich" not in text


def test_gnurobots_wrapper_caps_matches_and_uses_state_dir_scorelog(tmp_path):
    calls = tmp_path / "calls"
    fake_bin = tmp_path / "fake-gnurobots"
    fake_bin.write_text(
        "#!/bin/sh\n"
        f"printf '%s\\n' \"$*\" >> {str(calls)!r}\n"
        "n=$(wc -l < \"$CALLS\")\n"
        "printf '{\"ts\":\"%s\",\"game\":\"gnurobots\",\"score\":%s,\"source\":\"wrapper\"}\\n' "
        "\"$(date +%s)\" \"$((n * 10))\" >> \"$GNUROBOTS_SCORELOG\"\n",
        encoding="utf-8",
    )
    fake_bin.chmod(0o700)
    state_dir = tmp_path / "run"
    env = os.environ.copy()
    env.pop("GNUROBOTS_SCORELOG", None)
    env.update({
        "GNUROBOTS_BIN": str(fake_bin),
        "GNUROBOTS_MAX_MATCHES": "2",
        "GNUROBOTS_RESTART_DELAY": "0",
        "DOCICH_STATE_DIR": str(state_dir),
        "CALLS": str(calls),
    })

    result = subprocess.run(
        ["/bin/sh", str(WRAPPER)], env=env, capture_output=True, text=True, timeout=20,
    )

    assert result.returncode == 0, result.stderr
    assert len(calls.read_text(encoding="utf-8").splitlines()) == 2
    scorelog = state_dir / "scores" / "gnurobots.jsonl"
    rows = [json.loads(line) for line in scorelog.read_text(encoding="utf-8").splitlines()]
    assert [row["score"] for row in rows] == [10, 20]


def test_gnurobots_wrapper_rejects_invalid_match_limit(tmp_path):
    env = os.environ.copy()
    env.update({"GNUROBOTS_MAX_MATCHES": "0", "DOCICH_STATE_DIR": str(tmp_path / "run")})
    result = subprocess.run(
        ["/bin/sh", str(WRAPPER)], env=env, capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 2
