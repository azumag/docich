"""Tests for tools/rotation_airtime.py (soviet_now#1073 measurement)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "rotation_airtime.py"

sys.path.insert(0, str(ROOT / "tools"))
import rotation_airtime  # noqa: E402


def _write_ledger(tmp_path, history):
    path = tmp_path / "corner_rotation.json"
    path.write_text(json.dumps({"history": history}), encoding="utf-8")
    return path


def test_pairs_reservation_with_completion_in_order():
    history = [
        {"corner": "weather", "at": 1000.0, "source": "reservation"},
        {"corner": "weather", "at": 1600.0, "source": "completion"},
    ]
    paired = rotation_airtime._pair_occupancy(history)
    assert len(paired["segments"]) == 1
    seg = paired["segments"][0]
    assert seg["start"] == 1000.0 and seg["end"] == 1600.0
    assert paired["unknowns"]["unclosed_starts"] == 0


def test_failure_closes_open_pair_without_timing():
    history = [
        {"corner": "weather", "at": 1000.0, "source": "reservation"},
        {"corner": "weather", "at": 1100.0, "source": "failure"},
    ]
    paired = rotation_airtime._pair_occupancy(history)
    assert paired["segments"] == []
    assert paired["unknowns"]["failures"] == 1
    assert paired["unknowns"]["unclosed_starts"] == 0


def test_unmatched_completion_and_unclosed_start_are_unknown_not_zero():
    history = [
        {"corner": "weather", "at": 900.0, "source": "completion"},
        {"corner": "paper", "at": 1000.0, "source": "reservation"},
    ]
    paired = rotation_airtime._pair_occupancy(history)
    assert paired["unknowns"]["unmatched_completions"] == 1
    assert paired["unknowns"]["unclosed_starts"] == 1


def test_interleaved_corners_pair_independently():
    history = [
        {"corner": "a", "at": 100.0, "source": "reservation"},
        {"corner": "b", "at": 200.0, "source": "reservation"},
        {"corner": "a", "at": 300.0, "source": "completion"},
        {"corner": "b", "at": 400.0, "source": "completion"},
    ]
    paired = rotation_airtime._pair_occupancy(history)
    assert len(paired["segments"]) == 2


def test_midnight_crossing_segment_splits_across_days():
    # JST midnight is 15:00 UTC. Segment from 14:00 to 16:00 UTC splits.
    from datetime import datetime, timezone
    base = datetime(2026, 12, 19, 14, 0, tzinfo=timezone.utc).timestamp()
    segments = [{"corner": "c", "start": base, "end": base + 7200}]
    daily = rotation_airtime._daily_minutes(segments, 9.0)
    assert daily["days"] == ["2026-12-19", "2026-12-20"]
    assert daily["corner_daily"]["2026-12-19"]["c"] == 60.0
    assert daily["corner_daily"]["2026-12-20"]["c"] == 60.0


def test_cli_end_to_end(tmp_path):
    ledger = _write_ledger(tmp_path, [
        {"corner": "weather", "at": 1000.0, "source": "reservation"},
        {"corner": "weather", "at": 1600.0, "source": "completion"},
    ])
    proc = subprocess.run(
        [sys.executable, str(TOOL), str(ledger), "--json"],
        capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    report = json.loads(proc.stdout)
    assert report["days"][0]["corner_minutes"] == 10.0
    assert report["days"][0]["sorengame_minutes_upper_bound"] == 1430.0


def test_cli_rejects_shapeless_ledger(tmp_path):
    ledger = tmp_path / "corner_rotation.json"
    ledger.write_text(json.dumps({"no_history": True}), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(TOOL), str(ledger)],
        capture_output=True, text=True, timeout=30,
    )
    assert proc.returncode == 1
