import json
from pathlib import Path
import subprocess
import sys

from docich.corner_boundary_publish import main, publish


def test_publish_writes_atomic_public_marker(tmp_path):
    publish(tmp_path, "prediction")
    first = json.loads((tmp_path / "corner_boundary_prediction.json").read_text())
    publish(tmp_path, "improvement")

    assert set(first) == {"completed_at"}
    assert first["completed_at"] > 0
    assert len(list(tmp_path.iterdir())) == 2


def test_publish_rejects_unknown_kind(tmp_path):
    try:
        publish(tmp_path, "game")
    except ValueError:
        pass
    else:
        raise AssertionError("unknown boundary kind was accepted")


def test_cli_publishes_and_validates_argument_count(tmp_path):
    script = Path(__file__).resolve().parents[1] / "src" / "docich" / "corner_boundary_publish.py"
    bad = subprocess.run(
        [sys.executable, str(script)], capture_output=True, text=True, check=False,
    )
    assert bad.returncode == 2
    assert "usage:" in bad.stderr

    good = subprocess.run(
        [sys.executable, str(script), str(tmp_path), "prediction"],
        capture_output=True, text=True, check=False,
    )
    assert good.returncode == 0, good.stderr
    assert (tmp_path / "corner_boundary_prediction.json").exists()
    assert main([str(tmp_path), "improvement"]) == 0
    assert (tmp_path / "corner_boundary_improvement.json").exists()
