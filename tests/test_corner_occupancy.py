"""Tests for append-only corner occupancy measurement rows."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.corner_occupancy import (  # noqa: E402
    OCCUPANCY_FILE,
    ROTATED_FILE,
    append_terminal_observation,
)


def _rows(path: Path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def test_append_terminal_observation_normalizes_iso_pair_and_dedupes(tmp_path):
    observation = {
        "status": "completed",
        "rotation_request_id": "req-1",
        "started_at": "2026-12-19T10:00:00+09:00",
        "completed_at": "2026-12-19T10:04:00+09:00",
    }
    assert append_terminal_observation(tmp_path, "weather", observation, recorded_at=1000.0)
    assert not append_terminal_observation(tmp_path, "weather", observation, recorded_at=1001.0)

    rows = _rows(tmp_path / OCCUPANCY_FILE)
    assert len(rows) == 1
    row = rows[0]
    assert row["corner"] == "weather"
    assert row["request_id"] == "req-1"
    assert row["outcome"] == "completed"
    assert row["ended_at"] - row["started_at"] == 240.0
    assert row["source"] == "adapter-state"


def test_append_terminal_observation_skips_unpaired_or_nonterminal(tmp_path):
    base = {"rotation_request_id": "req-1", "completed_at": 200.0}
    assert not append_terminal_observation(tmp_path, "weather", base, recorded_at=300.0)
    assert not append_terminal_observation(
        tmp_path, "weather", {**base, "status": "active", "started_at": 100.0}, recorded_at=300.0,
    )
    assert not (tmp_path / OCCUPANCY_FILE).exists()


def test_append_terminal_observation_rotates_once_and_keeps_previous_generation(tmp_path):
    def observation(index):
        return {
            "status": "completed",
            "rotation_request_id": f"req-{index}",
            "started_at": 100.0 + index * 200.0,
            "completed_at": 200.0 + index * 200.0,
        }

    for index in range(3):
        assert append_terminal_observation(
            tmp_path, "weather", observation(index), recorded_at=300.0, max_bytes=1,
        )

    active = _rows(tmp_path / OCCUPANCY_FILE)
    rotated = _rows(tmp_path / ROTATED_FILE)
    assert [row["request_id"] for row in active] == ["req-2"]
    assert [row["request_id"] for row in rotated] == ["req-1"]


def test_same_request_can_have_distinct_retried_intervals(tmp_path):
    base = {"status": "completed", "rotation_request_id": "req-retry"}
    first = {**base, "started_at": 100.0, "completed_at": 200.0}
    second = {**base, "started_at": 300.0, "completed_at": 400.0}
    assert append_terminal_observation(tmp_path, "text-game", first, recorded_at=500.0)
    assert append_terminal_observation(tmp_path, "text-game", second, recorded_at=600.0)
    rows = _rows(tmp_path / OCCUPANCY_FILE)
    assert [(row["started_at"], row["ended_at"]) for row in rows] == [(100.0, 200.0), (300.0, 400.0)]


def test_terminal_observation_without_request_id_uses_interval_identity(tmp_path):
    observation = {"status": "completed", "started_at": 100.0, "completed_at": 200.0}
    assert append_terminal_observation(tmp_path, "paper", observation, recorded_at=300.0)
    assert not append_terminal_observation(tmp_path, "paper", observation, recorded_at=301.0)
    rows = _rows(tmp_path / OCCUPANCY_FILE)
    assert len(rows) == 1
    assert rows[0]["request_id"] is None
