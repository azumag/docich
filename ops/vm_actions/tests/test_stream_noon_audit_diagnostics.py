"""Fixed-shape stream noon audit diagnostics projection tests."""

import importlib.util
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
COLLECTOR = ROOT / "ops" / "vm_actions" / "collect_diagnostics.py"


def load_collector():
    spec = importlib.util.spec_from_file_location("collect_diagnostics_noon_test", str(COLLECTOR))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_marker(root: Path, now: int, marker: dict) -> None:
    day = (now + 32400) // 86400
    directory = root / "tmp" / "state" / "stream_noon_audit"
    directory.mkdir(parents=True)
    (directory / f"{day}.json").write_text(json.dumps(marker), encoding="utf-8")


def test_stream_noon_audit_projection_keeps_only_fixed_enums_and_numbers(tmp_path):
    collector = load_collector()
    now = 1_767_000_000
    write_marker(tmp_path, now, {
        "jst_day": (now + 32400) // 86400,
        "decided_at": str(now - 75),
        "decision": "no_action",
        "detail": "phase=twitch offset_diff=-123s tolerance=600s 以内",
        "phase_source": "twitch",
        "session_created_before": "PRIVATE-SESSION-ID",
        "started_before": "999999",
    })

    result = collector._collect_stream_noon_audit(tmp_path, now)

    assert result == {
        "schema_version": 1,
        "present": True,
        "readable": True,
        "decision": "no_action",
        "outcome": None,
        "phase_source": "twitch",
        "decided_at": now - 75,
        "age_sec": 75,
        "decided_at_future": False,
        "offset_diff_sec": -123,
        "tolerance_sec": 600,
    }
    assert "PRIVATE" not in json.dumps(result)


def test_stream_noon_audit_restart_outcome_is_fixed_enum(tmp_path):
    collector = load_collector()
    now = 1_767_000_000
    write_marker(tmp_path, now, {
        "decided_at": now - 10,
        "decision": "restart_required",
        "outcome": "restart_session_merged",
        "phase_source": "local",
        "detail": "phase=local offset_diff=601s > tolerance=600s",
    })

    result = collector._collect_stream_noon_audit(tmp_path, now)

    assert result["decision"] == "restart_required"
    assert result["outcome"] == "restart_session_merged"
    assert result["phase_source"] == "local"
    assert result["offset_diff_sec"] == 601


def test_stream_noon_audit_invalid_fields_do_not_leak_free_text(tmp_path):
    collector = load_collector()
    now = 1_767_000_000
    write_marker(tmp_path, now, {
        "decided_at": "not-a-time",
        "decision": "PRIVATE decision",
        "outcome": "PRIVATE outcome",
        "phase_source": "PRIVATE source",
        "offset_diff": "99999",
        "tolerance_sec": "0",
    })

    result = collector._collect_stream_noon_audit(tmp_path, now)

    assert result["decision"] == "unknown"
    assert result["outcome"] == "unknown"
    assert result["phase_source"] == "unknown"
    assert result["decided_at"] is None
    assert result["age_sec"] is None
    assert result["offset_diff_sec"] is None
    assert result["tolerance_sec"] is None
    assert "PRIVATE" not in json.dumps(result)


def test_stream_noon_audit_absent_marker_is_explicit(tmp_path):
    collector = load_collector()
    result = collector._collect_stream_noon_audit(tmp_path, 1_767_000_000)
    assert result["present"] is False
    assert result["readable"] is False
    assert result["decision"] == "unknown"
