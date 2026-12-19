"""Real Python-bridge -> real Bash-sink regressions for new-corner narration.

The first geography-audio implementation passed a runtime fence with the
generic source ``new-corner``.  The production sink correctly refused it: the
source had no registered game namespace, the fence game was unsupported, and
the six-minute corner end exceeded the fence start-gate lifetime.  These tests
run the real bridge and sink so that contract cannot regress behind mocked
``speech()`` calls.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import time

import pytest

from docich import config
from docich.trading import soren_output

REPO = Path(__file__).resolve().parents[1]


def _bridge_root(tmp_path, monkeypatch):
    sink = tmp_path / "sink"
    (sink / "lib").mkdir(parents=True)
    shutil.copyfile(REPO / "lib" / "outbound_queue.sh", sink / "lib" / "outbound_queue.sh")
    queue = tmp_path / "queue"
    queue.mkdir()
    monkeypatch.setenv("COMMENT_QUEUE_DIR", str(queue))
    monkeypatch.setenv("COMMENT_AUDIO_DEDUP_TTL_SEC", "120")
    monkeypatch.setenv("DOCICH_RUNTIME_AUDIO_FENCE_PY", str(REPO / "src" / "docich" / "runtime_audio_fence.py"))
    monkeypatch.setenv("DOCICH_OUTBOUND_QUEUE_ORDER_PY", str(REPO / "src" / "docich" / "outbound_queue_order.py"))
    monkeypatch.setenv("DOCICH_OUTBOUND_QUEUE_STATE_PY", str(REPO / "src" / "docich" / "outbound_queue_state.py"))
    cfg = tmp_path / "docich.toml"
    cfg.write_text(f'[webui]\nsoren_root = "{sink}"\n', encoding="utf-8")
    g = config.load_global(tmp_path, config_path=cfg)
    return queue, g


def _fence(**overrides):
    value = {
        "game": "geography-world-view",
        "runtime_id": "g7-abcdef12",
        "generation": 4,
        "lease_id": "lease-4",
        "expires_at": time.time() + 60,
    }
    value.update(overrides)
    return value


def _items(queue):
    return sorted(queue.glob("*.txt"))


def test_real_bridge_enqueues_a_fenced_geography_new_corner_line(tmp_path, monkeypatch):
    queue, g = _bridge_root(tmp_path, monkeypatch)

    soren_output.enqueue_audio_text(
        g,
        "地形の因果を読み上げます。",
        context="new-corner:geography-world-view",
        runtime_fence=_fence(),
        dedup_scope="new-corner:geography-world-view:test:0",
    )

    items = _items(queue)
    assert len(items) == 1
    assert items[0].name.endswith("_new-corner:geography-world-view.txt")
    assert items[0].read_text(encoding="utf-8").strip() == "地形の因果を読み上げます。"
    fence = json.loads(Path(f"{items[0].with_suffix('')}.runtime_fence.json").read_text())
    assert fence["game"] == "geography-world-view"
    assert fence["expires_at"] <= time.time() + 120


def test_real_bridge_rejects_unfenced_or_wrong_namespace_new_corner_audio(tmp_path, monkeypatch):
    queue, g = _bridge_root(tmp_path, monkeypatch)

    with pytest.raises(soren_output.SorenOutputError):
        soren_output.enqueue_audio_text(
            g, "x", context="new-corner:geography-world-view",
            dedup_scope="new-corner:test:unfenced",
        )
    with pytest.raises(soren_output.SorenOutputError):
        soren_output.enqueue_audio_text(
            g, "x", context="new-corner:geography-world-view",
            runtime_fence=_fence(game="trpg-view"),
            dedup_scope="new-corner:test:wrong-game",
        )
    with pytest.raises(soren_output.SorenOutputError):
        soren_output.enqueue_audio_text(
            g, "x", context="new-corner",
            runtime_fence=_fence(),
            dedup_scope="new-corner:test:legacy-generic-source",
        )

    assert _items(queue) == []

def test_real_bridge_enqueues_fenced_chart_and_non_geography_new_corner_lines(tmp_path, monkeypatch):
    queue, g = _bridge_root(tmp_path, monkeypatch)

    soren_output.enqueue_audio_text(
        g,
        "チャートを解説します。",
        context="chart:chart-659",
        runtime_fence=_fence(game="chart-659"),
        dedup_scope="chart:g7-abcdef12:0",
    )
    soren_output.enqueue_audio_text(
        g,
        "英語の話題を読み上げます。",
        context="new-corner:english-view",
        runtime_fence=_fence(game="english-view"),
        dedup_scope="new-corner:english-view:test:0",
    )

    items = _items(queue)
    assert len(items) == 2
    assert {item.name.rsplit("_", 1)[-1] for item in items} == {
        "chart:chart-659.txt",
        "new-corner:english-view.txt",
    }


def test_real_bridge_rejects_unfenced_chart_audio(tmp_path, monkeypatch):
    queue, g = _bridge_root(tmp_path, monkeypatch)

    with pytest.raises(soren_output.SorenOutputError):
        soren_output.enqueue_audio_text(
            g, "x", context="chart:chart-659",
            dedup_scope="chart:test:unfenced",
        )
    with pytest.raises(soren_output.SorenOutputError):
        soren_output.enqueue_audio_text(
            g, "x", context="chart:chart-659",
            runtime_fence=_fence(game="geography-world-view"),
            dedup_scope="chart:test:wrong-game",
        )

    assert _items(queue) == []
