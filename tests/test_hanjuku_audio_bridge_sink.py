"""Real Python-bridge -> real Bash-sink regressions for Hanjuku narration.

g1841 (2026-12-24): every speedrun line was refused because the shell sink
allowed only ``hanjuku-hero`` for the shared ``hanjuku_commentary`` source
while the Python fence already accepted ``hanjuku-speedrun``.  Every game the
fence backs with ``hanjuku_run.json`` must therefore also pass the shell sink.
"""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import time

import pytest

from docich import config, runtime_audio_fence
from docich.trading import soren_output

REPO = Path(__file__).resolve().parents[1]
HANJUKU_GAMES = sorted(
    game for game, (run_file, _live) in runtime_audio_fence.GAMES.items()
    if run_file == "hanjuku_run.json"
)


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    sink = tmp_path / "sink"
    (sink / "lib").mkdir(parents=True)
    shutil.copyfile(REPO / "lib" / "outbound_queue.sh", sink / "lib" / "outbound_queue.sh")
    queue = tmp_path / "queue"
    queue.mkdir()
    monkeypatch.setenv("COMMENT_QUEUE_DIR", str(queue))
    for name, helper in (
        ("DOCICH_RUNTIME_AUDIO_FENCE_PY", "runtime_audio_fence.py"),
        ("DOCICH_OUTBOUND_QUEUE_ORDER_PY", "outbound_queue_order.py"),
        ("DOCICH_OUTBOUND_QUEUE_STATE_PY", "outbound_queue_state.py"),
    ):
        monkeypatch.setenv(name, str(REPO / "src" / "docich" / helper))
    cfg = tmp_path / "docich.toml"
    cfg.write_text(f'[webui]\nsoren_root = "{sink}"\n', encoding="utf-8")
    return queue, config.load_global(tmp_path, config_path=cfg)


def _fence(game):
    return {"game": game, "runtime_id": "g7-abcdef12", "generation": 7,
            "lease_id": "lease-7", "expires_at": time.time() + 60}


def test_both_hanjuku_corners_are_covered():
    assert HANJUKU_GAMES == ["hanjuku-hero", "hanjuku-speedrun"]


@pytest.mark.parametrize("game", HANJUKU_GAMES)
def test_sink_accepts_fenced_commentary_from_every_hanjuku_corner(bridge, game):
    queue, g = bridge
    soren_output.enqueue_audio_text(
        g, "第1話を39分52秒で通過。", context="hanjuku_commentary",
        runtime_fence=_fence(game), dedup_scope=f"{game}:chapter:1")
    items = sorted(queue.glob("*.txt"))
    assert len(items) == 1
    sidecar = Path(f"{items[0].with_suffix('')}.runtime_fence.json")
    assert json.loads(sidecar.read_text())["game"] == game


@pytest.mark.parametrize("game", [None, "trpg-view", "hanjuku"])
def test_sink_still_refuses_unfenced_and_foreign_commentary(bridge, game):
    queue, g = bridge
    with pytest.raises(soren_output.SorenOutputError):
        soren_output.enqueue_audio_text(
            g, "x", context="hanjuku_commentary", runtime_fence=_fence(game) if game else None)
    assert sorted(queue.glob("*.txt")) == []
