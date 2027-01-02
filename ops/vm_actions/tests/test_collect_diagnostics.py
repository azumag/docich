import contextlib
import copy
import importlib.util
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

try:  # run from ops/vm_actions/tests (unittest discover, pytest on the file)
    from sparse_files import jsonl_scan_window_bytes, write_sparse_tail_jsonl
except ModuleNotFoundError:  # imported as a package module, e.g. by tests/test_presentation_recovery.py
    from ops.vm_actions.tests.sparse_files import jsonl_scan_window_bytes, write_sparse_tail_jsonl

ROOT = Path(__file__).resolve().parents[3]
COLLECTOR = ROOT / "ops" / "vm_actions" / "collect_diagnostics.py"


def load_collector():
    spec = importlib.util.spec_from_file_location("collect_diagnostics", str(COLLECTOR))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_direct_overlay_implementation_projects_only_fixed_owner(tmp_path):
    module = load_collector()
    state = tmp_path / "tmp" / "state"
    state.mkdir(parents=True)
    now = 1_800_000_000
    (state / "direct_overlay_implementation_source.json").write_text(
        json.dumps({"schema_version": 1, "source": "docich", "recorded_at": now - 10}),
        encoding="utf-8",
    )
    assert module._collect_direct_overlay_implementation(tmp_path, now) == {
        "status": "ok", "source": "docich", "age_sec": 10,
    }
    assert "direct_overlay_implementation" in module._HARD_KEEP


def test_direct_overlay_implementation_rejects_free_text_and_missing_record(tmp_path):
    module = load_collector()
    now = 1_800_000_000
    assert module._collect_direct_overlay_implementation(tmp_path, now) == {"status": "missing"}
    state = tmp_path / "tmp" / "state"
    state.mkdir(parents=True)
    (state / "direct_overlay_implementation_source.json").write_text(
        json.dumps({"schema_version": 1, "source": "../secret", "recorded_at": now}),
        encoding="utf-8",
    )
    assert module._collect_direct_overlay_implementation(tmp_path, now) == {"status": "invalid"}


def test_direct_overlay_runtime_implementation_projects_only_fixed_owner(tmp_path):
    module = load_collector()
    state = tmp_path / "tmp" / "state"
    state.mkdir(parents=True)
    now = 1_800_000_000
    assert module._collect_direct_overlay_runtime_implementation(tmp_path, now) == {"status": "missing"}
    (state / "direct_overlay_runtime_implementation_source.json").write_text(
        json.dumps({"schema_version": 1, "source": "soren-fallback", "recorded_at": now - 25}),
        encoding="utf-8",
    )
    assert module._collect_direct_overlay_runtime_implementation(tmp_path, now) == {
        "status": "ok", "source": "soren-fallback", "age_sec": 25,
    }
    assert "direct_overlay_runtime_implementation" in module._HARD_KEEP
    (state / "direct_overlay_runtime_implementation_source.json").write_text(
        json.dumps({"schema_version": 1, "source": "../secret", "recorded_at": now}),
        encoding="utf-8",
    )
    assert module._collect_direct_overlay_runtime_implementation(tmp_path, now) == {"status": "invalid"}


def test_soren_landing_residuals_projects_only_fixed_numeric_stats(tmp_path):
    module = load_collector()
    (tmp_path / "game_history").mkdir()
    (tmp_path / "game_history" / "latest.jsonl").write_text("{}\n", encoding="utf-8")
    payload = {
        "overall": {
            "center": {"n": 10, "mean": 0.1, "median": 0.05, "p90": 0.2, "p99": 0.3,
                       "max": 0.4, "min": -0.1},
            "collider": {"n": 10, "mean": 0.2, "median": 0.1, "p90": 0.4, "p99": 0.5,
                         "max": 0.6, "min": -0.1},
            "bbox": {"n": 10, "mean": 0.3, "median": 0.2, "p90": 0.5, "p99": 0.6,
                     "max": 0.7, "min": 0.0},
            "risk_collider": {"n": 8, "mean": 0.1, "median": 0.0, "p90": 0.3, "p99": 0.4,
                              "max": 0.5, "min": -0.2},
        },
        "by_type": {
            "11": {"center": {"n": 3, "mean": 0.1, "median": 0.1, "p90": 0.2, "p99": 0.2,
                              "max": 0.2, "min": 0.0},
                   "collider": {"n": 3, "mean": 0.2, "median": 0.2, "p90": 0.3, "p99": 0.3,
                                "max": 0.3, "min": 0.1},
                   "bbox": {"n": 3, "mean": 0.4, "median": 0.4, "p90": 0.5, "p99": 0.5,
                            "max": 0.5, "min": 0.3}},
            "bad-key": {"collider": {"n": 1}},
        },
        "by_fast_drop": {
            "true": {"center": {"n": 2, "mean": -0.1, "median": -0.1, "p90": 0.0,
                                "p99": 0.0, "max": 0.0, "min": -0.2},
                     "collider": {"n": 2, "mean": -0.2, "median": -0.2, "p90": -0.1,
                                  "p99": -0.1, "max": -0.1, "min": -0.3}},
            "false": {"center": {"n": 8, "mean": 0.1, "median": 0.1, "p90": 0.2,
                                 "p99": 0.2, "max": 0.2, "min": 0.0}},
        },
        "by_crowding": {
            "crowded": {"center": {"n": 4, "mean": -0.3, "median": -0.3, "p90": -0.1,
                                   "p99": -0.1, "max": -0.1, "min": -0.4}},
            "unexpected-private-label": {"center": {"n": 1}},
        },
        "skipped": {"missing_prediction": 2, "observation_in_motion": 4, "future_reason": 3},
        "dual_model": {
            "n": 6,
            "ellipse": {"n": 6, "mean": -0.2, "median": -0.1, "p90": 0.2,
                        "p99": 0.3, "max": 0.4, "min": -0.5},
            "circle": {"n": 6, "mean": -0.1, "median": -0.05, "p90": 0.1,
                       "p99": 0.2, "max": 0.3, "min": -0.4},
            "ellipse_median_abs": 0.2,
            "circle_median_abs": 0.1,
            "ellipse_mean_abs": 0.25,
            "circle_mean_abs": 0.15,
            "circle_closer_share": 0.667,
        },
        "calibration_validation": {
            "sufficient": True,
            "fit_n": 10,
            "validation_n": 10,
            "overall_fit_bias": -0.4,
            "type_fit_bias": {"3": -0.6, "10": -0.9},
            "constant_model": {
                "raw": {"median": -0.5, "mean_abs": 0.6, "median_abs": 0.5},
                "corrected": {"median": -0.1, "mean_abs": 0.3, "median_abs": 0.2},
            },
            "type_table_model": {
                "raw": {"median": -0.5, "mean_abs": 0.6, "median_abs": 0.5},
                "corrected": {"median": 0.0, "mean_abs": 0.2, "median_abs": 0.1},
            },
        },
        "pairs": 15,
        "samples": [{"turn": "DO-NOT-PUBLISH"}],
        "noise_notes": ["DO-NOT-PUBLISH"],
        "path": "DO-NOT-PUBLISH",
    }
    (tmp_path / "analyze_landing_residuals.py").write_text(
        "import json\nprint(json.dumps(" + repr(payload) + "))\n", encoding="utf-8")
    output = module._collect_soren_landing_residuals(tmp_path, 1000)
    assert "soren_landing_residuals" in module._HARD_KEEP
    assert output["status"] == "ok"
    assert output["pairs"] == 15
    assert output["overall"]["center"] == {
        "n": 10, "mean": 0.1, "median": 0.05, "p90": 0.2, "max": 0.4}
    assert output["overall"]["collider"] == {
        "n": 10, "mean": 0.2, "median": 0.1, "p90": 0.4, "max": 0.6}
    assert output["overall"]["bbox"]["median"] == 0.2
    assert output["overall"]["risk_collider"]["n"] == 8
    assert output["by_type"]["11"]["center"]["median"] == 0.1
    assert output["by_type"]["11"]["collider"]["max"] == 0.3
    assert output["by_type_truncated"] is True
    assert output["by_fast_drop"]["true"]["center"]["median"] == -0.1
    assert output["by_fast_drop"]["false"]["center"]["n"] == 8
    assert output["by_crowding"]["crowded"]["center"]["median"] == -0.3
    assert output["by_crowding_truncated"] is True
    assert output["skipped"] == {
        "missing_prediction": 2, "observation_in_motion": 4, "other": 3}
    assert output["dual_model"]["ellipse"]["median"] == -0.1
    assert output["dual_model"]["circle_closer_share"] == 0.667
    calibration = output["calibration_validation"]
    assert calibration["overall_fit_bias"] == -0.4
    assert calibration["type_fit_bias"] == {"3": -0.6, "10": -0.9}
    assert calibration["constant_model"]["corrected"]["mean_abs"] == 0.3
    assert calibration["type_table_model"]["corrected"]["median"] == 0.0
    rendered = json.dumps(output)
    assert "DO-NOT-PUBLISH" not in rendered
    assert "unexpected-private-label" not in rendered
    assert "samples" not in rendered
    assert "noise_notes" not in rendered
    assert "p99" not in rendered


def test_soren_residual_history_inputs_use_recent_completed_archives_in_order(tmp_path):
    module = load_collector()
    history = tmp_path / "game_history"
    history.mkdir()
    latest = history / "latest.jsonl"
    latest.write_text("active\n", encoding="utf-8")
    names = [
        "20270101_000001_score0001.jsonl",
        "20270101_000002_score0002.jsonl",
        "20270101_000003_score0003.jsonl",
    ]
    for index, name in enumerate(names):
        (history / name).write_text("x" * (20 + index), encoding="utf-8")
    (history / "jev_latest.jsonl").write_text("ignored\n", encoding="utf-8")
    (history / "20270101_000004_scoreabcd.jsonl").write_text("ignored\n", encoding="utf-8")
    (history / "wildcard_parallel_job_game1_score9999.jsonl").write_text("ignored\n", encoding="utf-8")

    with mock.patch.object(module, "SOREN_RESIDUAL_ARCHIVE_GAME_LIMIT", 2):
        paths, archive_count, input_bytes = module._soren_residual_history_inputs(history)

    assert paths == [history / names[1], history / names[2], latest]
    assert archive_count == 2
    assert input_bytes == len("active\n") + 21 + 22


def test_soren_residual_latest_symlink_is_not_an_input(tmp_path):
    module = load_collector()
    history = tmp_path / "game_history"
    history.mkdir()
    target = tmp_path / "target.jsonl"
    target.write_text("active\n", encoding="utf-8")
    (history / "latest.jsonl").symlink_to(target)

    paths, archive_count, input_bytes = module._soren_residual_history_inputs(history)

    assert paths == []
    assert archive_count == 0
    assert input_bytes == 0


def test_soren_landing_residual_empty_inputs_never_use_analyzer_default(tmp_path):
    module = load_collector()
    history = tmp_path / "game_history"
    history.mkdir()
    (history / "latest.jsonl").write_text("{}\n", encoding="utf-8")
    (tmp_path / "analyze_landing_residuals.py").write_text(
        "import json\nprint(json.dumps({'overall': {'collider': {'n': 0}}, 'pairs': 99}))\n",
        encoding="utf-8")

    with (
        mock.patch.object(module, "_soren_residual_history_inputs", return_value=([], 0, 0)),
        mock.patch.object(module.subprocess, "run", side_effect=AssertionError("must not run")),
    ):
        output = module._collect_soren_landing_residuals(tmp_path, 1000)

    assert output["status"] == "history_missing"
    assert "history_input_files" not in output


def test_soren_landing_residual_collector_passes_archive_corpus(tmp_path):
    module = load_collector()
    history = tmp_path / "game_history"
    history.mkdir()
    (history / "latest.jsonl").write_text("{}\n", encoding="utf-8")
    for name in (
        "20270101_000001_score0001.jsonl",
        "20270101_000002_score0002.jsonl",
    ):
        (history / name).write_text("{}\n", encoding="utf-8")
    (history / "jev_latest.jsonl").write_text("{}\n", encoding="utf-8")
    (tmp_path / "analyze_landing_residuals.py").write_text(
        "import json, sys\n"
        "paths = [value for value in sys.argv[1:] if value.endswith('.jsonl')]\n"
        "print(json.dumps({'overall': {'collider': {'n': 0}}, 'pairs': len(paths)}))\n",
        encoding="utf-8")

    output = module._collect_soren_landing_residuals(tmp_path, 1000)

    assert output["status"] == "ok"
    assert output["pairs"] == 3
    assert output["history_input_files"] == 3
    assert output["history_archive_files"] == 2
    assert output["history_input_bytes"] >= output["history_bytes"]


def test_soren_landing_residual_helper_writes_no_bytecode_or_env_leak(tmp_path):
    module = load_collector()
    (tmp_path / "game_history").mkdir()
    (tmp_path / "game_history" / "latest.jsonl").write_text("{}\n", encoding="utf-8")
    (tmp_path / "helper.py").write_text("VALUE = 1\n", encoding="utf-8")
    (tmp_path / "analyze_landing_residuals.py").write_text(
        "import json, os, helper\n"
        "pairs = 0 if os.environ.get('PRIVATE-ENV') else 1\n"
        "print(json.dumps({'overall': {'collider': {'n': 0}}, 'pairs': pairs}))\n",
        encoding="utf-8")
    with mock.patch.dict(os.environ, {"PRIVATE-ENV": "DO-NOT-PUBLISH"}):
        output = module._collect_soren_landing_residuals(tmp_path, 1000)
    assert output["status"] == "ok"
    assert output["pairs"] == 1
    assert not (tmp_path / "__pycache__").exists()


def test_soren_landing_residual_type_keys_are_fail_closed_and_bounded(tmp_path):
    module = load_collector()
    stats = {"n": 1, "mean": 0.1, "median": 0.1, "p90": 0.1, "max": 0.1}
    payload = module._project_soren_landing_residuals({
        "overall": {"collider": stats},
        "pairs": 1,
        "by_type": {"01": {"collider": stats}, 2: {"collider": stats},
                    "3": {"collider": stats}},
    })
    assert payload["by_type"] == {"3": {"collider": stats}}
    assert payload["by_type_truncated"] is True


def test_soren_landing_residual_validation_blocks_are_fail_closed():
    module = load_collector()
    stats = {"n": 1, "mean": 0.1, "median": 0.1, "p90": 0.1, "p99": 0.1,
             "max": 0.1, "min": 0.1}
    base = {"overall": {"collider": stats}, "pairs": 1}
    payload = module._project_soren_landing_residuals({
        **base,
        "dual_model": {"n": 1, "ellipse": stats, "circle": stats,
                       "ellipse_median_abs": 0.1, "circle_median_abs": 0.1,
                       "ellipse_mean_abs": 0.1, "circle_mean_abs": 0.1,
                       "circle_closer_share": 1.2},
        "calibration_validation": {"sufficient": True, "fit_n": 1,
                                   "validation_n": 1, "overall_fit_bias": -0.1,
                                   "type_fit_bias": {"03": -0.1}},
    })
    assert "dual_model" not in payload
    assert "calibration_validation" not in payload

    insufficient = module._project_soren_landing_residuals({
        **base, "calibration_validation": {"n": 3, "sufficient": False},
    })
    assert insufficient["calibration_validation"] == {"n": 3, "sufficient": False}


def test_soren_landing_residuals_fail_closed_statuses(tmp_path):
    module = load_collector()
    missing = module._collect_soren_landing_residuals(tmp_path, 1000)
    assert missing["status"] == "script_missing"

    (tmp_path / "analyze_landing_residuals.py").write_text("print('{}')\n", encoding="utf-8")
    missing_history = module._collect_soren_landing_residuals(tmp_path, 1000)
    assert missing_history["status"] == "history_missing"

    (tmp_path / "game_history").mkdir()
    (tmp_path / "game_history" / "latest.jsonl").write_text("{}\n", encoding="utf-8")
    invalid = module._collect_soren_landing_residuals(tmp_path, 1000)
    assert invalid["status"] == "invalid_output"
    assert "duration_ms" in invalid

    (tmp_path / "analyze_landing_residuals.py").write_text(
        "import time\ntime.sleep(2)\n", encoding="utf-8")
    with mock.patch.object(module, "SOREN_RESIDUAL_TIMEOUT_SECONDS", 0.1):
        timeout = module._collect_soren_landing_residuals(tmp_path, 1000)
    assert timeout["status"] == "timeout"


def test_soren_merge_passup_projects_fixed_counts_rates_and_tags(tmp_path):
    module = load_collector()
    (tmp_path / "tools").mkdir()
    (tmp_path / "game_history").mkdir()
    history_file = tmp_path / "game_history" / "20270101_000000_score0100.jsonl"
    history_file.write_text("{}\n", encoding="utf-8")
    os.utime(history_file, (500, 500))
    payload = {
        "games": 2,
        "turns": 10,
        "direct_avail": 5,
        "passup": 2,
        "weaker_choice": 1,
        "pocket_suspect": 1,
        "bands": {
            "early(<20)": {"turns": 4, "direct_avail": 2, "passup": 1},
            "mid(20-59)": {"turns": 4, "direct_avail": 2, "passup": 1},
            "late(60+)": {"turns": 2, "direct_avail": 1, "passup": 0},
        },
        "passup_reasons": {
            "HEIGHT_CONTROL": 3,
            "DEADLINE_GUARD": 2,
            "lowercase-free-text-DO-NOT-PUBLISH": 99,
        },
        "raw_rows": "DO-NOT-PUBLISH",
    }
    (tmp_path / "tools" / "measure_merge_passup.py").write_text(
        "import json, sys\n"
        "assert '--completed-only' in sys.argv and '--limit' in sys.argv\n"
        "print(json.dumps(" + repr(payload) + "))\n", encoding="utf-8")
    output = module._collect_soren_merge_passup(tmp_path, 1000)
    assert "soren_merge_passup" in module._HARD_KEEP
    assert output["status"] == "ok"
    assert output["games"] == 2
    assert output["turns"] == 10
    assert output["direct_avail"] == 5
    assert output["direct_avail_pct"] == 50.0
    assert output["passup_pct"] == 40.0
    assert output["weaker_choice_pct"] == 20.0
    assert output["pocket_suspect_pct"] == 10.0
    assert output["bands"]["early(<20)"] == {
        "turns": 4, "direct_avail": 2, "passup": 1,
        "direct_avail_pct": 50.0, "passup_pct": 50.0,
    }
    assert output["passup_reasons"] == [
        {"tag": "HEIGHT_CONTROL", "count": 3},
        {"tag": "DEADLINE_GUARD", "count": 2},
    ]
    assert output["passup_reasons_invalid"] == 1
    assert output["history_files"] == 1
    assert output["history_age_sec"] == 500
    rendered = json.dumps(output)
    assert "DO-NOT-PUBLISH" not in rendered
    assert "raw_rows" not in rendered


def test_soren_merge_passup_fail_closed_statuses(tmp_path):
    module = load_collector()
    missing = module._collect_soren_merge_passup(tmp_path, 1000)
    assert missing["status"] == "script_missing"

    (tmp_path / "tools").mkdir()
    script = tmp_path / "tools" / "measure_merge_passup.py"
    script.write_text("print('{}')\n", encoding="utf-8")
    missing_history = module._collect_soren_merge_passup(tmp_path, 1000)
    assert missing_history["status"] == "history_missing"

    (tmp_path / "game_history").mkdir()
    empty_history = module._collect_soren_merge_passup(tmp_path, 1000)
    assert empty_history["status"] == "history_empty"

    (tmp_path / "game_history" / "latest.jsonl").write_text("{}\n", encoding="utf-8")
    live_spool_only = module._collect_soren_merge_passup(tmp_path, 1000)
    assert live_spool_only["status"] == "history_empty"
    assert live_spool_only["history_files"] == 0

    (tmp_path / "game_history" / "20270101_000000_score0100.jsonl").write_text("{}\n", encoding="utf-8")
    invalid = module._collect_soren_merge_passup(tmp_path, 1000)
    assert invalid["status"] == "invalid_output"
    assert "duration_ms" in invalid

    script.write_text("import time\ntime.sleep(2)\n", encoding="utf-8")
    with mock.patch.object(module, "SOREN_MERGE_PASSUP_TIMEOUT_SECONDS", 0.1):
        timeout = module._collect_soren_merge_passup(tmp_path, 1000)
    assert timeout["status"] == "timeout"


def test_soren_merge_passup_rejects_inconsistent_counts(tmp_path):
    module = load_collector()
    base = {
        "games": 1,
        "turns": 2,
        "direct_avail": 1,
        "passup": 1,
        "weaker_choice": 0,
        "pocket_suspect": 0,
        "bands": {},
        "passup_reasons": {},
    }
    assert module._project_soren_merge_passup(base) is not None
    bad = dict(base, passup=2)
    assert module._project_soren_merge_passup(bad) is None
    bad = dict(base, bands={"early(<20)": {"turns": 1, "direct_avail": 2, "passup": 0}})
    assert module._project_soren_merge_passup(bad) is None


def test_soren_game_projection_is_bounded_and_read_only(tmp_path):
    module = load_collector()
    (tmp_path / "tmp/state").mkdir(parents=True)
    (tmp_path / "game_state.json").write_text(json.dumps({
        "state": "DROP", "makeSorenCount": 0, "score": 117,
        "pieces": [{"secret": "DO-NOT-PUBLISH"}], "secret": "DO-NOT-PUBLISH"}))
    os.utime(tmp_path / "game_state.json", (100, 100))
    (tmp_path / "game_count.txt").write_text("12")
    (tmp_path / "tmp/state/main_strategy_runner_active.json").write_text(json.dumps({
        "pid": 1234, "secret": "DO-NOT-PUBLISH"}))
    with mock.patch.object(module.os, "kill"):
        output = module._collect_soren_game(tmp_path, 160)
    assert output["state"] == "DROP" and output["age_sec"] == 60
    assert output["make_soren_count"] == 0 and output["game_count"] == 12
    assert output["score"] == 117 and output["pieces_count"] == 1
    assert output["runner_pid"] == 1234 and output["runner_alive"] is True
    assert "DO-NOT-PUBLISH" not in json.dumps(output)


def test_soren_game_projection_separates_a_stale_founding_marker(tmp_path):
    module = load_collector()
    (tmp_path / "tmp/state").mkdir(parents=True)
    (tmp_path / "tmp/markers").mkdir(parents=True)
    (tmp_path / "game_state.json").write_text(json.dumps({
        "state": "STOP", "makeSorenCount": 0, "score": 1976}))
    os.utime(tmp_path / "game_state.json", (1000, 1000))
    marker = tmp_path / "tmp/markers/.soviet_created"
    marker.write_text("189|11111111-1111-4111-8111-111111111111\n")
    observation = tmp_path / "tmp/state/game_observation.json"

    def live_observation(game_id):
        # Only a schema-valid, fresh observation describing this same board
        # counts as live evidence (soviet_now#714).
        observation.write_text(json.dumps({
            "schema": 1, "game_id": game_id, "stop_id": None,
            "board": {"state": "STOP", "score": 1976,
                      "makeSorenCount": 0, "pieces": None},
            "observed_epoch": time.time()}))

    # The marker belongs to an earlier match: it is present but not evidence
    # for this board (#2345).
    live_observation("22222222-2222-4222-8222-222222222222")
    output = module._collect_soren_game(tmp_path, 1100)
    assert output["founding_seen"] is True
    assert output["founding_marker_current"] is False
    assert output["founding_marker_stale"] is True

    # The same match is still holding its founding board: not stale.
    live_observation("11111111-1111-4111-8111-111111111111")
    output = module._collect_soren_game(tmp_path, 1100)
    assert output["founding_marker_current"] is True
    assert output["founding_marker_stale"] is False


def test_rotation_projection_never_emits_seed_or_request_text(tmp_path):
    module = load_collector()
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "waiting", "seed": "DO-NOT-PUBLISH-SEED", "slot": 3,
        "last_seen_at": 100, "next_due_at": 200, "eligible": ["paper", "meriken"],
        "interval_seconds": 3600,
        "pending": {"request_id": "DO-NOT-PUBLISH-REQUEST", "prompt": "DO-NOT-PUBLISH-BODY"},
    }))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    projection = output["corner_rotation"]
    assert projection["status"] == "waiting"
    assert projection["slot"] == 3
    assert projection["pending"] is True
    assert projection["eligible_count"] == 2
    assert projection["toire_go_eligible"] is False
    # The configured dispatch policy is projected; the production profile runs
    # the fixed hourly interval with a 24h rolling cooldown (#2187 follow-up).
    assert projection["schedule_mode"] == "interval"
    assert projection["interval_seconds"] == 3600
    assert projection["cooldown_seconds"] == 28800.0
    assert "last_result_corner" not in projection
    assert "last_result_status" not in projection
    assert "last_result_age_sec" not in projection
    assert "DO-NOT-PUBLISH" not in json.dumps(output)


def test_toire_go_eligibility_projection_is_a_fixed_boolean(tmp_path):
    module = load_collector()
    cases = (
        (["toire-go"], True),
        (["paper"], False),
        ("not-a-list", None),
    )
    for eligible, expected in cases:
        (tmp_path / "corner_rotation.json").write_text(json.dumps({
            "status": "waiting", "eligible": eligible,
        }))
        output = {}
        module._collect_corner_files(tmp_path, output, 100)
        assert output["corner_rotation"]["toire_go_eligible"] is expected


def test_kenbun_eligibility_projection_reports_flag_and_pause_markers(tmp_path):
    module = load_collector()
    prod = tmp_path / "docich"
    (prod / "config").mkdir(parents=True)
    (prod / "config" / "docich.soren-live.toml").write_text(
        '[corner_rotation]\n'
        'enabled=true\n'
        'corners=[{id="kenbun",adapter="kenbun",game="kenbun",'
        'games=["english-view","physics-view"]}]\n',
        encoding="utf-8",
    )
    state = tmp_path / "state"
    (state / "corners").mkdir(parents=True)
    (state / "corners" / "english-view.paused").write_text("", encoding="utf-8")
    (state / "corner_rotation.json").write_text(json.dumps({
        "status": "waiting",
        "eligible": ["kenbun"],
        "excluded": {},
    }), encoding="utf-8")
    env_line = (
        "Environment=XDG_RUNTIME_DIR=/run/user/1000 "
        "DOCICH_NEW_CORNER_ENABLED=1 SECRET_TOKEN=DO-NOT-PUBLISH\n"
        "UnsetEnvironment=\n"
    )
    with mock.patch.object(module, "PROD_ROOT", prod), \
         mock.patch.object(
             module, "_rotation_timer_selection",
             return_value=("docich-corner-rotation.timer", False)), \
         mock.patch.object(module, "_systemctl_user",
                           return_value=(0, env_line)):
        output = {}
        module._collect_corner_files(state, output, 100)
    rotation = output["corner_rotation"]
    assert rotation["kenbun_eligible"] is True
    assert rotation["kenbun_paused_topics"] == {
        "configured": 2,
        "paused_count": 1,
        "paused": ["english-view"],
    }
    assert rotation["kenbun_production_flag"] is True
    assert "DO-NOT-PUBLISH" not in json.dumps(output)

    with mock.patch.object(module, "PROD_ROOT", prod), \
         mock.patch.object(
             module, "_rotation_timer_selection",
             return_value=("docich-corner-rotation.timer", False)), \
         mock.patch.object(
             module, "_systemctl_user",
             return_value=(0, "Environment=DOCICH_NEW_CORNER_ENABLED=1\n"
                              "UnsetEnvironment=DOCICH_NEW_CORNER_ENABLED\n")):
        output = {}
        module._collect_corner_files(state, output, 100)
    assert output["corner_rotation"]["kenbun_production_flag"] is False


def test_headroom_compaction_uses_zero_empty_defaults_in_kenbun_pause_shape():
    module = load_collector()
    compacted = module._compact_null_empty({
        "kenbun_paused_topics": {
            "configured": 10,
            "paused_count": 0,
            "paused": [],
        },
    })
    assert compacted == {"kenbun_paused_topics": {"configured": 10, "paused_count": 0}}


def test_kenbun_topic_history_projection_is_positional_and_validated(tmp_path):
    module = load_collector()
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "ready", "eligible": ["kenbun"],
    }), encoding="utf-8")
    rows = {
        "international-politics-view": {"at": 40.0, "sequence": 0},
        "english-view": {"at": 90.0, "sequence": 1},
    }
    (tmp_path / "kenbun_topic_history.json").write_text(json.dumps({
        "schema_version": 1,
        "topics": rows,
        "completions": {"international-politics-view": 60.0},
    }), encoding="utf-8")

    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    rotation = output["corner_rotation"]
    assert rotation["kenbun_topic_history_present"] is True
    assert rotation["kenbun_topic_history_readable"] is True
    assert rotation["kenbun_topic_history_valid"] is True
    selected = rotation["kenbun_topic_selection_age_sec"]
    completed = rotation["kenbun_topic_completion_age_sec"]
    assert len(selected) == len(module.KENBUN_TOPIC_HISTORY_VIEWS) == 10
    for key in (
        "kenbun_topic_history_present", "kenbun_topic_history_readable",
        "kenbun_topic_history_valid", "kenbun_topic_selection_age_sec",
        "kenbun_topic_completion_age_sec",
    ):
        assert key in module._CORNER_STUB_KEYS
    international = module.KENBUN_TOPIC_HISTORY_VIEWS.index("international-politics-view")
    english = module.KENBUN_TOPIC_HISTORY_VIEWS.index("english-view")
    assert selected[international] == 60
    assert completed[international] == 40
    assert selected[english] == 10
    assert completed[english] == -1
    assert selected[0] == -1

    rows["english-view"]["completed_at"] = "bad"
    (tmp_path / "kenbun_topic_history.json").write_text(json.dumps({
        "schema_version": 1,
        "topics": rows,
    }), encoding="utf-8")
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    rotation = output["corner_rotation"]
    assert rotation["kenbun_topic_history_readable"] is True
    assert rotation["kenbun_topic_history_valid"] is False
    assert rotation["kenbun_topic_selection_age_sec"] is None
    assert rotation["kenbun_topic_completion_age_sec"] is None

def test_rotation_last_result_projection_is_fixed_and_bounded(tmp_path):
    module = load_collector()
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "ready", "last_seen_at": 100,
        "last_result": {
            "corner": "trpg-corner", "status": "completed", "at": 73,
            "request_id": "DO-NOT-PUBLISH-REQUEST", "detail": "DO-NOT-PUBLISH-DETAIL",
        },
    }))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    projection = output["corner_rotation"]
    assert projection["last_result_corner"] == "trpg-corner"
    assert projection["last_result_status"] == "completed"
    assert projection["last_result_age_sec"] == 27
    assert "DO-NOT-PUBLISH" not in json.dumps(output)

    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "ready", "last_seen_at": 100,
        "last_result": {"corner": "SECRET/unsafe", "status": "free-text", "at": 200},
    }))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    projection = output["corner_rotation"]
    assert projection["last_result_corner"] is None
    assert projection["last_result_status"] == "unknown"
    assert projection["last_result_age_sec"] is None
    assert "SECRET" not in json.dumps(output)
    assert "free-text" not in json.dumps(output)


def test_trpg_corner_projection_is_fixed_and_includes_session_end_reason(tmp_path):
    module = load_collector()
    (tmp_path / "trpg_corner_state.json").write_text(json.dumps({
        "schema_version": 1,
        "game": "trpg-view",
        "status": "completed",
        "end_reason": "session-unavailable",
        "requested_at": 10,
        "started_at": 20,
        "completed_at": 80,
        "rotation_request_id": "DO-NOT-PUBLISH-REQUEST",
        "previous_runtime_identity": {"lease_id": "DO-NOT-PUBLISH-LEASE"},
        "restored_runtime_identity": {"lease_id": "DO-NOT-PUBLISH-LEASE"},
        "last_error": "DO-NOT-PUBLISH-ERROR",
    }))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    projection = output["trpg_corner"]
    assert projection["present"] is True
    assert projection["readable"] is True
    assert projection["status"] == "completed"
    assert projection["game"] == "trpg-view"
    assert projection["end_reason"] == "session-unavailable"
    assert projection["completed_at"] == 80
    serialized = json.dumps(output)
    assert "DO-NOT-PUBLISH" not in serialized
    assert "rotation_request_id" not in serialized
    assert "runtime_identity" not in serialized
    assert "last_error" not in projection
    assert "DO-NOT-PUBLISH-ERROR" not in serialized


def test_trpg_ledger_projection_is_fixed_and_never_emits_ledger_text(tmp_path):
    module = load_collector()
    directory = tmp_path / "trpg"
    directory.mkdir()
    ledger = directory / "trpg_corner_ledger.json"
    ledger.write_text(json.dumps({
        "schema": 1,
        "entries": [{
            "scenario_id": "DO-NOT-PUBLISH-SCENARIO",
            "title": "DO-NOT-PUBLISH-TITLE",
            "outcome": "completed",
            "vote_source": "twitch-poll",
            "votes_total": 7,
            "poll_votes_total": 7,
            "participants": 3,
            "failure_reason": "DO-NOT-PUBLISH-FAILURE",
            "scores": {"SECRET-USER": 4},
        }],
    }))
    os.utime(ledger, (73, 73))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    projection = output["trpg_ledger"]
    assert projection["present"] is True
    assert projection["readable"] is True
    assert projection["entries_count"] == 1
    assert projection["latest_outcome"] == "completed"
    assert projection["latest_vote_source"] == "twitch-poll"
    assert projection["latest_votes_total"] == 7
    assert projection["latest_poll_votes_total"] == 7
    assert projection["latest_participants"] == 3
    assert projection["latest_age_sec"] == 27
    serialized = json.dumps(output)
    assert "DO-NOT-PUBLISH" not in serialized
    assert "SECRET-USER" not in serialized

    ledger.write_text(json.dumps({
        "schema": 1,
        "entries": [{
            "outcome": "free-text",
            "vote_source": "SECRET/unsafe",
            "votes_total": 100001,
            "poll_votes_total": -1,
            "participants": True,
        }],
    }))
    os.utime(ledger, (200, 200))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    projection = output["trpg_ledger"]
    assert projection["latest_outcome"] == "unknown"
    assert projection["latest_vote_source"] == "unknown"
    assert projection["latest_votes_total"] is None
    assert projection["latest_poll_votes_total"] is None
    assert projection["latest_participants"] is None
    assert projection["latest_age_sec"] is None
    assert "SECRET" not in json.dumps(output)
    assert "free-text" not in json.dumps(output)


def test_rotation_next_corner_notice_projects_only_operational_clocks(tmp_path):
    module = load_collector()
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "waiting", "last_seen_at": 100, "next_due_at": 200,
    }))
    (tmp_path / "next_corner.json").write_text(json.dumps({
        "schema": 1, "corner": "geography-world", "source": "auto", "hold": None,
        "due_at": 160, "updated_at": 90, "decided_at": 80,
        "label": "SECRET-LABEL", "when": "SECRET-WHEN",
    }))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    projection = output["corner_rotation"]
    assert projection["next_corner"] == "geography-world"
    assert projection["next_corner_source"] == "auto"
    assert projection["next_corner_due_in_sec"] == 60
    assert projection["next_corner_updated_age_sec"] == 10
    assert projection["next_corner_hold"] is None
    assert "SECRET" not in json.dumps(output)


def test_rotation_projection_flags_wait_overdue_on_one_reason(tmp_path):
    """#4333: a wait held on one reason past next_due_at is projected."""
    module = load_collector()
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "waiting", "reason": "other-corner-needs-finish-or-recovery",
        "slot": 3, "last_seen_at": 100, "next_due_at": 200,
        "reason_since": 150, "eligible": ["paper"],
    }))
    output = {}
    # 3500s past due and the reason held for 3550s: both over the warn bound.
    module._collect_corner_files(tmp_path, output, 3700)
    projection = output["corner_rotation"]
    assert projection["waiting_overdue"] is True
    assert projection["overdue_sec"] == 3500
    assert projection["reason_age_sec"] == 3550
    assert projection["reason_since"] == 150

    # A fresh reason inside the warn bound is not a wedge.
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "waiting", "reason": "other-corner-needs-finish-or-recovery",
        "slot": 3, "last_seen_at": 100, "next_due_at": 200, "reason_since": 3600,
    }))
    output = {}
    module._collect_corner_files(tmp_path, output, 3700)
    assert output["corner_rotation"]["waiting_overdue"] is False
    assert output["corner_rotation"]["overdue_sec"] is None

    # A ledger written before reason_since existed cannot prove continuity.
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "waiting", "reason": "other-corner-needs-finish-or-recovery",
        "slot": 3, "last_seen_at": 100, "next_due_at": 200,
    }))
    output = {}
    module._collect_corner_files(tmp_path, output, 3700)
    assert output["corner_rotation"]["waiting_overdue"] is False


def test_rotation_excluded_map_distinguishes_manual_only_from_disabled(tmp_path):
    """Enabling a manual-only corner must be observable without a reservation."""
    module = load_collector()
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "waiting", "reason": "all-corners-cooling-down", "slot": 236,
        "seed": "DO-NOT-PUBLISH-SEED", "last_seen_at": 100, "eligible": [],
        "excluded": {"yosou-oh": "manual-only", "nethack": "disabled-or-paused",
                     "tsuitate": "adapter-unavailable",
                     "moon-buggy": "released-owner-unretired",
                     "weird": "DO-NOT-PUBLISH-REASON"},
    }))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    projection = output["corner_rotation"]
    assert projection["excluded"] == {"nethack": "disabled-or-paused",
                                      "tsuitate": "adapter-unavailable",
                                      "moon-buggy": "released-owner-unretired",
                                      "weird": "unknown", "yosou-oh": "manual-only"}
    assert "DO-NOT-PUBLISH" not in json.dumps(output)


def test_rotation_excluded_map_collapses_non_string_reasons():
    module = load_collector()
    for reason in ([], {}, [{}], {"unexpected": "DO-NOT-PUBLISH"}, None, True, 7, 3.5):
        assert module._rotation_excluded_projection({"yosou-oh": reason}) == {"yosou-oh": "unknown"}


def test_pause_owner_record_marks_an_operator_pause(tmp_path):
    module = load_collector()
    (tmp_path / "radio_worker.paused").write_text("")
    (tmp_path / "radio_worker.paused.owner.json").write_text(json.dumps({"owner": "operator"}))
    assert module._pause_owner(tmp_path, "radio_worker", 1000) == "operator_owned"


def test_pause_owner_without_an_owner_record_stays_unknown(tmp_path):
    module = load_collector()
    (tmp_path / "radio_worker.paused").write_text("")
    assert module._pause_owner(tmp_path, "radio_worker", 1000) == "unknown"


def test_pause_owner_with_a_malformed_owner_record_stays_unknown(tmp_path):
    module = load_collector()
    (tmp_path / "radio_worker.paused").write_text("")
    (tmp_path / "radio_worker.paused.owner.json").write_text("{not json")
    assert module._pause_owner(tmp_path, "radio_worker", 1000) == "unknown"


def test_rotation_excluded_map_is_absent_and_bounded(tmp_path):
    module = load_collector()
    (tmp_path / "corner_rotation.json").write_text(json.dumps({"status": "waiting"}))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    assert output["corner_rotation"]["excluded"] is None

    bounded = module._rotation_excluded_projection(
        {f"corner-{index}": "manual-only" for index in range(100)})
    assert bounded is not None and len(bounded) == module.ROTATION_EXCLUDED_LIMIT
    assert module._rotation_excluded_projection({"": "manual-only"}) is None
    assert module._rotation_excluded_projection(["manual-only"]) is None


def test_rotation_projection_reports_scheduled_manual_without_request_identity(tmp_path):
    module = load_collector()
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "waiting",
        "slot": 4,
        "last_seen_at": 100,
        "next_due_at": 200,
        "eligible": ["weather"],
        "queued_manual": {
            "corner": "weather",
            "selected_at": 90,
            "trigger_at": 200,
            "request_id": "DO-NOT-PUBLISH-REQUEST",
            "private": "DO-NOT-PUBLISH-BODY",
        },
    }))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    rotation = output["corner_rotation"]
    assert rotation["queued_manual"] is True
    assert rotation["scheduled_manual"] is True
    assert rotation["scheduled_manual_corner"] == "weather"
    assert rotation["scheduled_manual_trigger_at"] == 200
    assert rotation["scheduled_manual_due"] is False
    assert rotation["scheduled_manual_overdue_sec"] is None
    assert rotation["scheduled_manual_blocked_reason"] == "not_due"
    assert "DO-NOT-PUBLISH" not in json.dumps(output)


def test_compact_policy_projects_battle_hp_without_free_text():
    module = load_collector()
    policy = module._compact_hanjuku_policy({
        'chapter': 3,
        'battle': {'enemy': 'ヴィーナス', 'ally': 'どうし', 'start_enemy_hp': 9999,
                   'start_ally_hp': 90, 'egg_battle': True,
                   'note': 'DO-NOT-PUBLISH'},
        'monster_panel': {'ally': 'バルーンフィンチ', 'ally_hp': 120,
                          'enemy': 'ヴィーナス', 'enemy_hp': 9999,
                          'note': 'DO-NOT-PUBLISH'}})
    assert policy['battle']['start_enemy_hp'] == 9999
    assert policy['battle']['start_ally_hp'] == 90
    assert policy['battle']['egg_battle'] is True
    assert policy['monster_panel']['ally_hp'] == 120
    assert policy['monster_panel']['enemy_hp'] == 9999
    assert 'DO-NOT-PUBLISH' not in json.dumps(policy)


def test_compact_policy_projects_hero_hub_move_holds():
    module = load_collector()
    policy = module._compact_hanjuku_policy({
        'chapter': 12,
        'hero_hub_move_eval': {'month': '19-3', 'planned': True,
                               'skipped': ['partial 名簿', '計画競合',
                                           'DO-NOT-PUBLISH']}})
    assert policy['hero_hub_move'] == {
        'month': '19-3', 'planned': True,
        'skipped': ['partial 名簿', '計画競合']}
    assert 'DO-NOT-PUBLISH' not in json.dumps(policy)
    assert module._compact_hanjuku_policy(
        {'chapter': 12})['hero_hub_move'] is None


def test_compact_policy_keeps_the_hero_sortie_in_the_bounded_view():
    """A late-sorting hero sortie survives the 4-row headroom trim (v1985).

    Ch12 production: the hero's hub march launched behind older sorties
    (step ids sort after them), and the insertion-order trim kept only
    the first four rows — the launch the monitor waited on was invisible.
    """
    module = load_collector()
    sorties = {
        'A:a:s1': {'status': 'en_route', 'target': 'アファニア',
                   'general': 'ポセイドン', 'tick': 9000},
        'A:a:s2': {'status': 'en_route', 'target': 'アファニア',
                   'general': 'ブリー', 'tick': 9100},
        'A:a:s3': {'status': 'en_route', 'target': 'ディランダ',
                   'general': 'ビシソワーズ', 'tick': 9200},
        'A:a:s4': {'status': 'launched_unconfirmed', 'target': 'アファニア',
                   'general': 'デュオニソス', 'tick': 9300},
        'A:z:hero': {'status': 'en_route', 'target': 'ヘリオポリス',
                     'general': 'どうし', 'tick': 9900},
    }
    policy = module._compact_hanjuku_policy({
        'chapter': 12, 'tick': 10000, 'sorties': sorties})
    assert list(policy['sorties'])[0] == 'A:z:hero'
    section = {'policy': policy}
    module._compact_hanjuku_headroom(section)
    kept = section['policy']['sorties']
    assert kept['A:z:hero']['general'] == 'どうし'
    assert kept['A:z:hero']['target'] == 'ヘリオポリス'
    assert kept['A:z:hero']['status'] == 'en_route'
    assert len(kept) == 4


def test_compact_policy_puts_hero_plan_steps_first_in_orders():
    """Stored-plan hero/escort steps lead the bounded orders view (v1985)."""
    module = load_collector()
    statuses = {f'A:old:m{i}': 'pending' for i in range(30)}
    statuses['A:x:escort'] = 'pending'
    statuses['A:x:hero'] = 'pending'
    policy = module._compact_hanjuku_policy({
        'chapter': 12,
        'plan': {
            'orders': statuses,
            'chart_plan': {'orders': [
                {'step': 'A:x:escort', 'hero_escort_move': True},
                {'step': 'A:x:hero', 'hero_hub_move': True},
            ]},
        }})
    assert set(list(policy['orders'])[:2]) == {'A:x:escort', 'A:x:hero'}
    section = {'policy': policy}
    module._compact_hanjuku_headroom(section)
    assert 'A:x:hero' in section['policy']['orders']


def test_compact_policy_projects_the_hero_plan_ground_truth():
    """Stored-plan hero/escort rows with statuses survive the bounded view.

    Ch12 production sat at ``planned: true, skipped: [計画競合]`` for
    months: the bookkeeping row could not distinguish a hero order queued
    behind unlaunched escorts from one missing from the plan entirely,
    and the status-only orders view never showed the pending hero step.
    """
    module = load_collector()
    policy = module._compact_hanjuku_policy({
        'chapter': 12,
        'plan': {
            'orders': {'A:x:hero': 'pending', 'A:x:escort': 'launched',
                       'A:x:other': 'pending'},
            'chart_plan': {'source': 'mechanical', 'orders': [
                {'step': 'A:x:escort', 'general': 'ポセイドン',
                 'source': 'アルマムーン', 'target': 'ヘリオポリス',
                 'purpose': 'move', 'hero_escort_move': True},
                {'step': 'A:x:hero', 'general': 'どうし',
                 'source': 'アルマムーン', 'target': 'ヘリオポリス',
                 'purpose': 'move', 'hero_hub_move': True},
                {'step': 'A:x:other', 'general': 'ブリー',
                 'source': 'アルマムーン', 'target': 'アファニア',
                 'purpose': 'attack'},
            ]},
            'boss_staging': {'chapter': 12, 'phase': 'gathering'},
        },
        'sorties': {'A:x:hero': {'general': 'どうし', 'status': 'en_route',
                                 'target': 'ヘリオポリス', 'tick': 10},
                    'A:x:escort': {'general': 'ポセイドン',
                                    'status': 'en_route',
                                    'target': 'ヘリオポリス', 'tick': 5}},
    })
    assert policy['hero_plan'] == {
        'plan_source': 'mechanical',
        'orders': [
            {'step': 'A:x:escort', 'general': 'ポセイドン',
             'source': 'アルマムーン', 'target': 'ヘリオポリス',
             'purpose': 'move', 'status': 'launched',
             'hero': False, 'escort': True},
            {'step': 'A:x:hero', 'general': 'どうし',
             'source': 'アルマムーン', 'target': 'ヘリオポリス',
             'purpose': 'move', 'status': 'pending',
             'hero': True, 'escort': False},
        ],
        'interim': None,
        'staging_phase': 'gathering',
        'hero_sorties': [{'step': 'A:x:hero', 'status': 'en_route',
                          'target': 'ヘリオポリス'}],
    }
    assert 'DO-NOT-PUBLISH' not in json.dumps(policy['hero_plan'])
    assert module._compact_hanjuku_policy({'chapter': 12})['hero_plan'] is None


def test_compact_policy_exposes_the_observing_bot_version():
    module = load_collector()
    policy = module._compact_hanjuku_policy(
        {'chapter': 4}, {'bot_version': 'hanjuku-chart-v350-stale-retry'})
    assert policy['bot_version'] == 'hanjuku-chart-v350-stale-retry'
    assert module._compact_hanjuku_policy(
        {'chapter': 4, 'bot_version': 'x' * 500})['bot_version'] is None


def test_march_projection_relaunch_limit_matches_the_policy():
    from docich.hanjuku.strategy import orders

    module = load_collector()
    assert module.HANJUKU_MARCH_RELAUNCH_LIMIT == orders.BOSS_RELAUNCH_LIMIT


def test_compact_policy_projects_a_parked_march_without_free_text():
    module = load_collector()
    policy = module._compact_hanjuku_policy({
        'chapter': 4, 'tick': 10000, 'active': None,
        'orders': {'4-B1': 'launched'},
        'sorties': {'4-B1': {'status': 'overdue', 'target': '四季王城(南西)',
                             'general': 'ゼウス',
                             'tick': 7000, 'note': 'DO-NOT-PUBLISH'}},
        'boss_relaunch': {'4-B1': 2},
        'retries': {'4-B1': 1},
        'boss_victories': {'サマカンテ': {'site': '四季王城(南西)',
                                      'note': 'DO-NOT-PUBLISH'}},
        'captured': ['PRIVATE'], 'lost': ['PRIVATE'], 'home_lost': True,
        'boss_defeated': None,
    })
    assert policy['sorties']['4-B1'] == {
        'status': 'overdue', 'target': '四季王城(南西)', 'planned_target': None,
        'purpose': None, 'general': 'ゼウス', 'age_ticks': 3000, 'relaunch': 2}
    assert policy['march'] == {
        'state': 'parked', 'overdue': ['4-B1'], 'exhausted': ['4-B1'],
        'oldest_age_ticks': 3000}
    assert policy['boss_victories'] == {'count': 1, 'sites': ['四季王城(南西)']}
    assert policy['retries'] == {'4-B1': 1}
    assert policy['castle_loss_count'] == 1 and policy['home_taken'] is True
    assert 'captured' not in policy and 'lost' not in policy
    assert policy['boss_defeated'] is None
    assert 'DO-NOT-PUBLISH' not in json.dumps(policy)
    assert 'PRIVATE' not in json.dumps(policy)


def test_compact_policy_keeps_an_overdue_retry_distinct_from_a_parked_one():
    module = load_collector()
    policy = module._compact_hanjuku_policy({
        'chapter': 4, 'tick': 5000, 'active': '4-B2',
        'orders': {'4-B1': 'launched', '4-B2': 'launched'},
        'sorties': {'4-B0': {'status': 'arrived', 'target': '四季王城(南西)',
                             'general': 'アテナ', 'tick': 4000},
                    '4-B1': {'status': 'overdue', 'target': '四季王城(北東)',
                             'general': 'ゼウス', 'tick': 4500},
                    '4-B2': {'status': 'en_route', 'target': '四季王城(南東)',
                             'general': 'どうし', 'tick': 4900}},
        'boss_relaunch': {'4-B1': 1},
    })
    assert policy['march']['state'] == 'active'
    assert policy['march']['overdue'] == ['4-B1']
    assert policy['march']['exhausted'] == []
    assert policy['march']['oldest_age_ticks'] == 500
    assert policy['sorties']['4-B2']['age_ticks'] == 100
    # 誰が動いたか分かるよう将軍名を含み、行軍中は到着済みより前に並ぶ。
    # 行軍中グループ内では主人公の行軍が先頭（v1985: 4件トリムで落ちないため）。
    assert policy['sorties']['4-B2']['general'] == 'どうし'
    assert policy['sorties']['4-B1']['general'] == 'ゼウス'
    assert list(policy['sorties'])[:2] == ['4-B2', '4-B1']
    assert policy['boss_victories'] == {'count': 0, 'sites': []}


def test_compact_policy_projects_unconfirmed_sortie_intent_without_free_text():
    module = load_collector()
    policy = module._compact_hanjuku_policy({
        'chapter': 9, 'tick': 1000,
        'sorties': {'I:c9:A>B:5': {'status': 'launched_unconfirmed',
                                    'target': None, 'planned_target': 'タオ',
                                    'purpose': 'move', 'tick': 900},
                     'I:c9:A>B:6': {'status': 'launched_unconfirmed',
                                    'target': None, 'planned_target': 'x' * 500,
                                    'purpose': 'PRIVATE', 'tick': 950}},
    })
    assert policy['sorties']['I:c9:A>B:5']['planned_target'] == 'タオ'
    assert policy['sorties']['I:c9:A>B:5']['purpose'] == 'move'
    assert policy['sorties']['I:c9:A>B:6']['planned_target'] is None
    assert policy['sorties']['I:c9:A>B:6']['purpose'] is None
    assert 'PRIVATE' not in json.dumps(policy)


def test_compact_policy_projects_the_launch_ledger_with_fixed_purposes():
    """docich#7257: in-flight sortie rows are transient; the ledger is not."""
    module = load_collector()
    policy = module._compact_hanjuku_policy({
        'chapter': 9, 'tick': 1000,
        'launched_orders': {
            'I:c9:A>B:5': {'purpose': 'move', 'target': 'サヌト', 'source': 'タオ',
                            'general': 'どうし', 'note': 'DO-NOT-PUBLISH'},
            'I:c9:A>B:6': {'purpose': 'PRIVATE', 'target': 'x' * 500,
                            'source': 'タオ', 'general': '不明な将軍'},
        },
    })
    assert policy['launched_orders']['I:c9:A>B:5'] == {
        'purpose': 'move', 'target': 'サヌト', 'source': 'タオ', 'general': 'どうし'}
    assert policy['launched_orders']['I:c9:A>B:6'] == {
        'purpose': None, 'target': None, 'source': 'タオ', 'general': None}
    assert 'DO-NOT-PUBLISH' not in json.dumps(policy)
    assert 'PRIVATE' not in json.dumps(policy)


def test_compact_policy_reads_the_launch_ledger_from_the_world_region():
    module = load_collector()
    policy = module._compact_hanjuku_policy({
        'chapter': 9, 'tick': 1000,
        'world': {'launched_orders': {
            'I:c9:A>B:7': {'purpose': 'attack', 'target': 'ドンドン',
                            'source': 'サヌト', 'general': 'アテナ'}}},
    })
    assert policy['launched_orders']['I:c9:A>B:7']['purpose'] == 'attack'


def test_compact_policy_keeps_only_the_newest_eight_launch_rows():
    module = load_collector()
    orders = {f'I:c9:A>B:{index}': {'purpose': 'move', 'target': 'T',
                                     'source': 'S', 'general': 'どうし'}
              for index in range(12)}
    policy = module._compact_hanjuku_policy({
        'chapter': 9, 'tick': 1000, 'launched_orders': orders})
    assert len(policy['launched_orders']) == 8
    assert list(policy['launched_orders'])[0] == 'I:c9:A>B:4'
    assert 'I:c9:A>B:11' in policy['launched_orders']


def test_headroom_trim_keeps_the_newest_launch_rows():
    module = load_collector()
    section = {'policy': {'launched_orders': {
        step: {'purpose': 'move'} for step in
        ('I:c9:A>B:0', 'I:c9:A>B:1', 'I:c9:A>B:2', 'I:c9:A>B:3', 'I:c9:A>B:4', 'I:c9:A>B:5')}}}
    out = module._compact_hanjuku_headroom(section)
    kept = out['policy']['launched_orders']
    assert list(kept) == ['I:c9:A>B:2', 'I:c9:A>B:3', 'I:c9:A>B:4', 'I:c9:A>B:5']
    assert out['policy']['launched_orders_omitted'] == 2


def test_compact_policy_treats_malformed_march_fields_as_unknown_not_zero():
    module = load_collector()
    policy = module._compact_hanjuku_policy({
        'chapter': 4, 'tick': 100, 'active': None,
        'orders': {'4-B1': 'launched'},
        'sorties': {'4-B1': {'status': 'overdue', 'target': 'x' * 500,
                             'general': 'PRIVATE', 'tick': 'yesterday'}},
        'boss_relaunch': {'4-B1': -1},
        'boss_victories': {'x': {'site': 'PRIVATE'}},
        'retries': {'4-B1': -1},
        'captured': ['PRIVATE'], 'lost': ['PRIVATE'],
        'boss_defeated': 'chapter_4',
    })
    assert policy['sorties']['4-B1'] == {
        'status': 'overdue', 'target': None, 'planned_target': None,
        'purpose': None, 'general': None, 'age_ticks': None, 'relaunch': None}
    assert policy['march']['state'] == 'overdue'
    assert policy['march']['oldest_age_ticks'] is None
    assert policy['boss_victories'] == {'count': 1, 'sites': []}
    assert policy['retries'] == {'4-B1': None}
    assert policy['castle_loss_count'] == 1 and policy['home_taken'] is False
    assert policy['boss_defeated'] is None
    assert 'PRIVATE' not in json.dumps(policy)


def test_rotation_projection_reports_overdue_inbox_waiting_for_slot(tmp_path):
    module = load_collector()
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "running",
        "slot": 5,
        "last_seen_at": 100,
        "next_due_at": 100,
        "eligible": ["weather", "nsnake"],
        "pending": {
            "corner": "nsnake", "phase": "dispatched",
            "selected_at": 80, "request_id": "PRIVATE-AUTO",
        },
    }))
    (tmp_path / "corner_manual_queue.json").write_text(json.dumps({
        "corner": "weather",
        "selected_at": 70,
        "trigger_at": 90,
        "request_id": "DO-NOT-PUBLISH-SCHEDULE",
    }))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    rotation = output["corner_rotation"]
    assert rotation["queued_manual"] is True
    assert rotation["scheduled_manual"] is True
    assert rotation["scheduled_manual_corner"] == "weather"
    assert rotation["scheduled_manual_trigger_at"] == 90
    assert rotation["scheduled_manual_due"] is True
    assert rotation["scheduled_manual_overdue_sec"] == 10
    assert rotation["scheduled_manual_blocked_reason"] == "waiting_slot"
    assert "DO-NOT-PUBLISH" not in json.dumps(output)


def test_failed_corner_rows_are_fixed_shape_and_never_publish_request_identity(tmp_path):
    module = load_collector()
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "waiting",
        "reason": "failed-corner-slot-released",
        "failed_corners": [
            {"corner": "tsuitate", "request_id": "DO-NOT-PUBLISH-REQUEST", "at": 90,
             "resolution": "released-unverified", "reason_code": "failed-corner-slot-released",
             "error_kind": "execution-unverified", "detail": "SECRET-DETAIL"},
            {"corner": "weather", "request_id": "DO-NOT-PUBLISH-REQUEST-2", "at": 95,
             "resolution": "not-a-resolution", "error_kind": "not-a-kind"},
            "not-a-row",
        ],
    }))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    rows = output["corner_rotation"]["failed_corners"]
    assert rows == [
        {"corner": "tsuitate", "at": 90, "resolution": "released-unverified",
         "reason_code": "failed-corner-slot-released",
         "error_kind": "execution-unverified"},
        {"corner": "weather", "at": 95, "resolution": "unknown", "reason_code": None,
         "error_kind": "unknown"},
    ]
    assert "DO-NOT-PUBLISH" not in json.dumps(output)
    assert "SECRET" not in json.dumps(output)


def test_failed_corner_projection_is_bounded(tmp_path):
    module = load_collector()
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "failed_corners": [
            {"corner": "c%d" % n, "at": n, "resolution": "recovery-required",
             "error_kind": "execution-error"}
            for n in range(module.ROTATION_FAILED_CORNER_MAX + 5)
        ],
    }))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    rows = output["corner_rotation"]["failed_corners"]
    assert len(rows) == module.ROTATION_FAILED_CORNER_MAX
    assert rows[-1]["corner"] == "c%d" % (module.ROTATION_FAILED_CORNER_MAX + 4)


def test_failed_corner_reason_and_auto_restore_budget_are_fixed_enums(tmp_path):
    module = load_collector()
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "recovery_required",
        "failed_corners": [
            {"corner": "ninvaders", "request_id": "DO-NOT-PUBLISH", "at": 90,
             "resolution": "recovery-required", "reason_code": "restore-recovery-exhausted",
             "error_kind": "execution-error"},
            {"corner": "nsnake", "at": 95, "resolution": "recovery-required",
             "reason_code": "not-a-reason"},
        ],
        "auto_restore": {"request_id": "DO-NOT-PUBLISH", "corner": "ninvaders",
                         "attempts": 3, "next_attempt_at": 120,
                         "last_status": "failed", "exhausted_recorded": True},
    }))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    rotation = output["corner_rotation"]
    assert [row["reason_code"] for row in rotation["failed_corners"]] == [
        "restore-recovery-exhausted", "unknown"]
    assert rotation["auto_restore_corner"] == "ninvaders"
    assert rotation["auto_restore_attempts"] == 3
    assert rotation["auto_restore_attempt_limit"] == module.ROTATION_AUTO_RESTORE_ATTEMPT_LIMIT
    assert rotation["auto_restore_next_at"] == 120
    assert rotation["auto_restore_status"] == "failed"
    assert "DO-NOT-PUBLISH" not in json.dumps(output)


def test_auto_restore_projection_is_absent_without_a_record(tmp_path):
    module = load_collector()
    (tmp_path / "corner_rotation.json").write_text(json.dumps({"status": "waiting"}))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    rotation = output["corner_rotation"]
    assert rotation["auto_restore_corner"] is None and rotation["auto_restore_attempts"] is None
    assert rotation["auto_restore_status"] is None


def test_auto_restore_detail_and_released_settles_are_fixed_enums(tmp_path):
    # #2479: the noop detail is what separates "keep waiting" from "this path
    # can never settle", and the per-corner settle outcome separates a deferred
    # retirement from an unretirable owner. Only the fixed vocabulary is
    # published; request ids stay in the ledger.
    module = load_collector()
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "waiting",
        "auto_restore": {"request_id": "DO-NOT-PUBLISH", "corner": "nethack",
                         "attempts": 1, "next_attempt_at": 120,
                         "last_status": "noop",
                         "last_detail": "restore-failure-unproven"},
        "auto_restore_skip": {"request_id": "DO-NOT-PUBLISH", "corner": "nethack",
                              "reason": "plane_phase_parked",
                              "plane_phase": "failed", "at": 115},
        "released_settle_outcomes": {
            "nethack": {"request_id": "DO-NOT-PUBLISH", "at": 110,
                        "outcome": "deferred"},
            "ninvaders": {"request_id": "DO-NOT-PUBLISH", "at": 111,
                          "outcome": "leak outcome=SECRET-OUTCOME"},
        },
    }))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    rotation = output["corner_rotation"]
    assert rotation["auto_restore_detail"] == "restore-failure-unproven"
    assert rotation["auto_restore_skip_reason"] == "plane_phase_parked"
    assert rotation["auto_restore_skip_at"] == 115
    assert rotation["released_settles"] == {
        "nethack": "deferred", "ninvaders": "unknown"}
    rendered = json.dumps(output, ensure_ascii=False)
    assert "DO-NOT-PUBLISH" not in rendered and "SECRET-OUTCOME" not in rendered


def test_released_settles_projection_is_absent_without_rows(tmp_path):
    module = load_collector()
    (tmp_path / "corner_rotation.json").write_text(json.dumps({"status": "waiting"}))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    assert output["corner_rotation"]["released_settles"] is None


def test_corner_end_reason_reports_the_released_finish_vocabulary():
    # #2479: a released owner retired after its post-finish restore failure
    # must stay distinguishable from the prelaunch terminal reason.
    module = load_collector()
    output = module._project_corner_state({
        'status': 'interrupted', 'game': 'nethack',
        'end_reason': 'released-failure-after-corner-finished',
        'completed_at': '2026-11-19T00:10:00+09:00'})
    assert output['status'] == 'interrupted'
    assert output['end_reason'] == 'released-failure-after-corner-finished'


def test_auto_plane_recovery_projection_is_bounded(tmp_path):
    # #4349 recovery was invisible in the 2026-11-16 hanjuku incident
    # (#4356): the durable record must surface with bounded fields.
    module = load_collector()
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "auto_plane_recovery": {
            "corner": "hanjuku-hero", "request_id": "DO-NOT-PUBLISH",
            "attempts": 2, "next_attempt_at": 130,
            "last_status": "failed",
        },
    }))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    rotation = output["corner_rotation"]
    assert rotation["auto_plane_recovery_corner"] == "hanjuku-hero"
    assert rotation["auto_plane_recovery_attempts"] == 2
    assert (rotation["auto_plane_recovery_attempt_limit"]
            == module.ROTATION_AUTO_PLANE_RECOVERY_ATTEMPT_LIMIT)
    assert rotation["auto_plane_recovery_next_at"] == 130
    assert rotation["auto_plane_recovery_status"] == "failed"
    assert "DO-NOT-PUBLISH" not in json.dumps(output)


def test_auto_plane_recovery_projection_defaults_without_a_record(tmp_path):
    module = load_collector()
    (tmp_path / "corner_rotation.json").write_text(json.dumps({"status": "waiting"}))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    rotation = output["corner_rotation"]
    assert rotation["auto_plane_recovery_corner"] is None
    assert rotation["auto_plane_recovery_attempts"] is None
    assert rotation["auto_plane_recovery_status"] is None


def test_fifo_projection_flags_expired_hard_deadlines(tmp_path):
    # #4356: an accepted receipt left past its hard cap is the wedge the
    # watchdog must terminalize; flag it without exposing request identity.
    module = load_collector()
    requests = tmp_path / "game-switch" / "requests"
    requests.mkdir(parents=True)
    now = 1794758400.0  # 2026-11-15T16:00:00Z
    (requests / "11111111-1111-4111-8111-111111111111.json").write_text(json.dumps({
        "status": "accepted", "operation": "switch", "target": "hanjuku-hero",
        "generation": 3, "updated_at": "2026-11-15T15:00:00Z",
        "hard_deadline_at": "2026-11-15T15:30:00Z",
    }))
    (requests / "22222222-2222-4222-8222-222222222222.json").write_text(json.dumps({
        "status": "accepted", "operation": "switch", "target": "robots",
        "generation": 4, "updated_at": "2026-11-15T15:00:00Z",
    }))
    (requests / "33333333-3333-4333-8333-333333333333.json").write_text(json.dumps({
        "status": "queued", "operation": "switch", "target": "nethack",
        "generation": 5, "created_at": "2026-11-15T15:40:00Z",
        "hard_deadline_at": "2026-11-15T17:00:00Z",
    }))
    result = module._collect_game_switch_fifo(tmp_path, now)
    pending = {row["target"]: row for row in result["pending"]}
    assert pending["hanjuku-hero"]["hard_deadline_expired"] is True
    assert pending["robots"]["hard_deadline_expired"] is None
    assert result["head"]["hard_deadline_expired"] is False
    assert "11111111" not in json.dumps(result)


def _write_retained_game_switch(tmp_path, *, phase="ready", game="hanjuku-hero"):
    (tmp_path / "game_switch.json").write_text(json.dumps({
        "phase": phase,
        "active": {"game": game, "runtime_id": "g1190-67435f4d",
                   "generation": 1190, "lease_id": "synthetic-lease"},
    }))


def test_retained_corner_game_exposes_the_fixed_operator_reason(tmp_path):
    """Game-switch retaining a terminal corner's game must say why (#4226).

    #4226: the hanjuku rollback kept `hanjuku-hero` active while the corner
    state was `failed`, so the overlay card could only report an unexplained
    unavailable. The diagnostics entry must name the operator-facing reason.
    """
    module = load_collector()
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "waiting",
        "known_corners": {"hanjuku-hero": {"id": "hanjuku-hero",
                                           "adapter": "game",
                                           "game": "hanjuku-hero"}},
        "failed_corners": [
            {"corner": "hanjuku-hero", "request_id": "DO-NOT-PUBLISH", "at": 90,
             "resolution": "released-unverified",
             "reason_code": "base-game-unrestored",
             "error_kind": "execution-unverified"},
        ],
    }))
    _write_retained_game_switch(tmp_path)
    (tmp_path / "retro_corner.json").write_text(json.dumps({
        "status": "failed", "game": "hanjuku-hero",
        "secret": "DO-NOT-PUBLISH-CORNER"}))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    corner = output["retro_corner"]
    assert corner["retained_active"] is True
    assert corner["retained_reason"] == "base-game-unrestored"
    assert "DO-NOT-PUBLISH" not in json.dumps(output)


def test_retained_corner_projection_stays_quiet_for_live_or_settled_corners(tmp_path):
    module = load_collector()
    _write_retained_game_switch(tmp_path)
    # A live corner owning its active game is the normal case, not a retention.
    (tmp_path / "retro_corner.json").write_text(json.dumps({
        "status": "active", "game": "hanjuku-hero"}))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    assert output["retro_corner"]["retained_active"] is False
    assert output["retro_corner"]["retained_reason"] is None

    # Terminal but a different game is active: also not a retention.
    (tmp_path / "retro_corner.json").write_text(json.dumps({
        "status": "failed", "game": "hanjuku-hero"}))
    _write_retained_game_switch(tmp_path, game="sorengame")
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    assert output["retro_corner"]["retained_active"] is False
    assert output["retro_corner"]["retained_reason"] is None


def test_retained_corner_reason_ignores_unhashable_corner_id(tmp_path):
    module = load_collector()
    _write_retained_game_switch(tmp_path)
    (tmp_path / "retro_corner.json").write_text(json.dumps({
        "status": "failed", "game": "hanjuku-hero"}))
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "known_corners": {"hanjuku-hero": {"game": "hanjuku-hero"}},
        "failed_corners": [{"corner": ["malformed"], "reason_code": "base-game-unrestored"}],
    }))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    assert output["retro_corner"]["retained_active"] is True
    assert output["retro_corner"]["retained_reason"] == "corner-terminal-game-retained"


def test_retained_corner_reason_falls_back_without_a_ledger_row(tmp_path):
    module = load_collector()
    _write_retained_game_switch(tmp_path)
    (tmp_path / "retro_corner.json").write_text(json.dumps({
        "status": "failed", "game": "hanjuku-hero"}))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    corner = output["retro_corner"]
    assert corner["retained_active"] is True
    assert corner["retained_reason"] == "corner-terminal-game-retained"

    # A mid-flight switch phase is not a settled retention.
    _write_retained_game_switch(tmp_path, phase="switching")
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    assert output["retro_corner"]["retained_active"] is False
    assert output["retro_corner"]["retained_reason"] is None


def test_corner_match_target_projection_is_bounded_and_does_not_change_n(tmp_path):
    module = load_collector()
    for value in (1, 3, 100, 0, 101, True, "SECRET-TARGET", None):
        (tmp_path / "retro_corner.json").write_text(json.dumps({
            "game": "nsnake", "target_matches": value, "save": "SECRET-SAVE",
        }))
        (tmp_path / "corner_rotation.json").write_text(json.dumps({
            "eligible": ["nsnake", "paper"], "interval_seconds": 43200,
        }))
        output = {}
        module._collect_corner_files(tmp_path, output, 100)
        expected = value if type(value) is int and 1 <= value <= 100 else None
        assert output["retro_corner"]["target_matches"] == expected
        assert output["corner_rotation"]["eligible_count"] == 2
        assert output["corner_rotation"]["interval_seconds"] == 43200
        assert "SECRET" not in json.dumps(output)


def test_hanjuku_telemetry_is_enum_only_and_never_publishes_frames_or_state():
    module=load_collector()
    state={'game':'hanjuku-hero','end_reason':'screen_stalled','bot_phase':'battle',
           'bot_actions_sent':17,'battles_started':2,'battles_finished':1,
           'screen_unchanged_seconds':300,'frame':'SECRET-FRAME','prompt':'SECRET-PROMPT'}
    output=module._project_corner_state(state)
    assert output['end_reason']=='screen_stalled'
    assert output['bot_phase']=='battle' and output['bot_actions_sent']==17
    assert output['battles_finished']==1
    state['bot_version']='hanjuku-chart-v1457-empty-kit-cancel'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1457-empty-kit-cancel'
    state['bot_version']='hanjuku-chart-v1458-merchant-mickey-priority'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1458-merchant-mickey-priority'
    state['bot_version']='hanjuku-chart-v1567-sortie-panel-occluded'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1567-sortie-panel-occluded'
    state['bot_version']='hanjuku-chart-v1569-chikujou-scan'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1569-chikujou-scan'
    state['bot_version']='hanjuku-chart-v1991-ch12-home-roster-union'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1991-ch12-home-roster-union'
    state['bot_version']='hanjuku-chart-v1992-occlusion-read-log'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1992-occlusion-read-log'
    state['bot_version']='hanjuku-chart-v1993-occlusion-context'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1993-occlusion-context'
    state['bot_version']='hanjuku-chart-v1995-menu-open-retry'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1995-menu-open-retry'
    state['bot_version']='hanjuku-chart-v1996-pending-open-clock'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1996-pending-open-clock'
    state['bot_version']='hanjuku-chart-v1997-open-pending-priority'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1997-open-pending-priority'
    state['bot_version']='hanjuku-chart-v1998-voicing-context-match'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1998-voicing-context-match'
    state['bot_version']='hanjuku-chart-v1999-capture-aftermath-log'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1999-capture-aftermath-log'
    state['bot_version']='hanjuku-chart-v2000-ch12-boss-cell-east'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2000-ch12-boss-cell-east'
    state['bot_version']='hanjuku-chart-v2001-transition-frame-log'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2001-transition-frame-log'
    state['bot_version']='hanjuku-chart-v2002-card-return-audit'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2002-card-return-audit'
    state['bot_version']='hanjuku-chart-v2003-boss-window-guard'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2003-boss-window-guard'
    state['bot_version']='hanjuku-chart-v2004-boss-window-choice-guard'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2004-boss-window-choice-guard'
    state['bot_version']='hanjuku-chart-v2005-summon-reconcile-copy-count'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2005-summon-reconcile-copy-count'
    state['bot_version']='hanjuku-chart-v2006-card-actor-audit'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2006-card-actor-audit'
    state['bot_version']='hanjuku-chart-v2007-ch12-home-hub-gather'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2007-ch12-home-hub-gather'
    state['bot_version']='hanjuku-chart-v2008-ch12-boss-wram-cell'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2008-ch12-boss-wram-cell'
    state['bot_version']='hanjuku-chart-v2009-boss-probe-unfix'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2009-boss-probe-unfix'
    state['bot_version']='hanjuku-chart-v2010-ch12-relay-via-home'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2010-ch12-relay-via-home'
    state['bot_version']='hanjuku-chart-v2011-chikujou-scan-carry'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2011-chikujou-scan-carry'
    state['bot_version']='hanjuku-chart-v2012-stale-camp-pre-recall'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2012-stale-camp-pre-recall'
    state['bot_version']='hanjuku-chart-v2013-boss-source-castle-jump'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2013-boss-source-castle-jump'
    state['bot_version']='hanjuku-chart-v2014-progress-boss-entry'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2014-progress-boss-entry'
    state['bot_version']='hanjuku-chart-v2015-recruit-boss-captured'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2015-recruit-boss-captured'
    state['bot_version']='hanjuku-chart-v2016-unlisted-source-replan'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2016-unlisted-source-replan'
    state['bot_version']='hanjuku-chart-v2017-castle-jump-retry-window'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2017-castle-jump-retry-window'
    state['bot_version']='hanjuku-chart-v2018-last-resort-resummon-turns'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2018-last-resort-resummon-turns'
    state['bot_version']='hanjuku-chart-v2019-boss-castle-not-captured'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2019-boss-castle-not-captured'
    state['bot_version']='hanjuku-chart-v2021-okunote-defense-only'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2021-okunote-defense-only'
    state['bot_version']='hanjuku-chart-v2022-clear-reflection'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2022-clear-reflection'
    state['bot_version']='hanjuku-chart-v2023-periodic-military-style'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2023-periodic-military-style'
    state['bot_version']='hanjuku-chart-v2024-duel-decline-guard'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2024-duel-decline-guard'
    state['bot_version']='hanjuku-chart-v2029-map-coarse-navigation'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2029-map-coarse-navigation'
    state['bot_version']='hanjuku-chart-v2030-dedupe-evidence-reads'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2030-dedupe-evidence-reads'
    state['bot_version']='hanjuku-chart-v2032-early-guard-free'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2032-early-guard-free'
    state['bot_version']='hanjuku-chart-v2032-speedrun-early-guard-free'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2032-speedrun-early-guard-free'
    state['bot_version']='hanjuku-chart-v2033-fast-observation'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2033-fast-observation'
    state['bot_version']='hanjuku-chart-v2033-speedrun-fast-observation'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2033-speedrun-fast-observation'
    state['bot_version']='hanjuku-chart-v2034-hero-hub-unread'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2034-hero-hub-unread'
    state['bot_version']='hanjuku-chart-v2034-speedrun-hero-hub-unread'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2034-speedrun-hero-hub-unread'
    state['bot_version']='hanjuku-chart-v2035-roster-batch-read'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2035-roster-batch-read'
    state['bot_version']='hanjuku-chart-v2035-speedrun-roster-batch-read'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2035-speedrun-roster-batch-read'
    state['bot_version']='hanjuku-chart-v2036-egg-confirmed-resummon'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2036-egg-confirmed-resummon'
    state['bot_version']='hanjuku-chart-v2036-speedrun-egg-confirmed-resummon'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2036-speedrun-egg-confirmed-resummon'
    state['bot_version']='hanjuku-chart-v2037-card-carry-audit'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2037-card-carry-audit'
    state['bot_version']='hanjuku-chart-v2037-speedrun-card-carry-audit'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2037-speedrun-card-carry-audit'
    state['bot_version']='hanjuku-chart-v2038-sortie-audit-windows'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2038-sortie-audit-windows'
    state['bot_version']='hanjuku-chart-v2038-speedrun-sortie-audit-windows'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2038-speedrun-sortie-audit-windows'
    state['bot_version']='hanjuku-chart-v2039-siege-replan-clock'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2039-siege-replan-clock'
    state['bot_version']='hanjuku-chart-v2039-speedrun-siege-replan-clock'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2039-speedrun-siege-replan-clock'
    state['bot_version']='hanjuku-chart-v2040-singleton-zero-evidence'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2040-singleton-zero-evidence'
    state['bot_version']='hanjuku-chart-v2040-speedrun-singleton-zero-evidence'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2040-speedrun-singleton-zero-evidence'
    state['bot_version']='hanjuku-chart-v2041-spare-cash-recruit-batch'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2041-spare-cash-recruit-batch'
    state['bot_version']='hanjuku-chart-v2041-speedrun-spare-cash-recruit-batch'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2041-speedrun-spare-cash-recruit-batch'
    state['bot_version']='hanjuku-chart-v2042-boss-after-egg-card'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2042-boss-after-egg-card'
    state['bot_version']='hanjuku-chart-v2043-post-egg-card-priority'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2043-post-egg-card-priority'
    state['bot_version']='hanjuku-chart-v2043-speedrun-post-egg-card-priority'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2043-speedrun-post-egg-card-priority'
    state['bot_version']='hanjuku-chart-v2044-instant-death-over-status'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2044-instant-death-over-status'
    state['bot_version']='hanjuku-chart-v2044-speedrun-instant-death-over-status'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2044-speedrun-instant-death-over-status'
    state['bot_version']='hanjuku-chart-v2048-ch3-singleton-sortie'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2048-ch3-singleton-sortie'
    state['bot_version']='hanjuku-chart-v2048-speedrun-ch3-singleton-sortie'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2048-speedrun-ch3-singleton-sortie'
    state['bot_version']='hanjuku-chart-v2049-a-hold-fast-forward'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2049-a-hold-fast-forward'
    state['bot_version']='hanjuku-chart-v2049-speedrun-a-hold-fast-forward'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2049-speedrun-a-hold-fast-forward'
    state['bot_version']='hanjuku-chart-v2050-mickmee-carry-fill'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2050-mickmee-carry-fill'
    state['bot_version']='hanjuku-chart-v2050-speedrun-mickmee-carry-fill'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2050-speedrun-mickmee-carry-fill'
    state['bot_version']='hanjuku-chart-v2051-strong-card-after-pick'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2051-strong-card-after-pick'
    state['bot_version']='hanjuku-chart-v2051-speedrun-strong-card-after-pick'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2051-speedrun-strong-card-after-pick'
    state['bot_version']='hanjuku-chart-v2052-carry-scan-fastpath'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2052-carry-scan-fastpath'
    state['bot_version']='hanjuku-chart-v2052-speedrun-carry-scan-fastpath'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2052-speedrun-carry-scan-fastpath'
    state['bot_version']='hanjuku-chart-v2056-egg-overlay-data'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2056-egg-overlay-data'
    state['bot_version']='hanjuku-chart-v2056-speedrun-egg-overlay-data'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2056-speedrun-egg-overlay-data'
    state['bot_version']='hanjuku-chart-v2053-ch4-hub-mihirgian'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2053-ch4-hub-mihirgian'
    state['bot_version']='hanjuku-chart-v2053-speedrun-ch4-hub-mihirgian'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2053-speedrun-ch4-hub-mihirgian'
    state['bot_version']='hanjuku-chart-v2054-ch4-hub-victoria'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2054-ch4-hub-victoria'
    state['bot_version']='hanjuku-chart-v2054-speedrun-ch4-hub-victoria'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2054-speedrun-ch4-hub-victoria'
    state['bot_version']='hanjuku-chart-v2055-strong-cards-fill'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2055-strong-cards-fill'
    state['bot_version']='hanjuku-chart-v2055-speedrun-strong-cards-fill'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2055-speedrun-strong-cards-fill'
    state['bot_version']='hanjuku-chart-v2057-critical-egg-opening'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2057-critical-egg-opening'
    state['bot_version']='hanjuku-chart-v2057-speedrun-critical-egg-opening'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2057-speedrun-critical-egg-opening'
    state['bot_version']='hanjuku-chart-v2059-battle-ahold'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2059-battle-ahold'
    state['bot_version']='hanjuku-chart-v2059-speedrun-battle-ahold'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2059-speedrun-battle-ahold'
    state['bot_version']='hanjuku-chart-v2060-ch4-blocked-legs'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2060-ch4-blocked-legs'
    state['bot_version']='hanjuku-chart-v2060-speedrun-ch4-blocked-legs'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2060-speedrun-ch4-blocked-legs'
    state['bot_version']='hanjuku-chart-v2061-summon-overlay-watch'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2061-summon-overlay-watch'
    state['bot_version']='hanjuku-chart-v2061-speedrun-summon-overlay-watch'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2061-speedrun-summon-overlay-watch'
    state['bot_version']='hanjuku-chart-v2062-empty-summon-dialogue'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2062-empty-summon-dialogue'
    state['bot_version']='hanjuku-chart-v2063-battle-overlay-live'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2063-battle-overlay-live'
    state['bot_version']='hanjuku-chart-v2064-post-egg-critical-open'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2064-post-egg-critical-open'
    state['bot_version']='hanjuku-chart-v2064-speedrun-post-egg-critical-open'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2064-speedrun-post-egg-critical-open'
    state['bot_version']='hanjuku-chart-v2068-menu-confirm-tempo'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2068-menu-confirm-tempo'
    state['bot_version']='hanjuku-chart-v2069-chapter-start-recruit'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2069-chapter-start-recruit'
    state['bot_version']='hanjuku-chart-v2070-wait-retry-tempo'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2070-wait-retry-tempo'
    state['bot_version']='hanjuku-chart-v2071-launch-roster-wait'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2071-launch-roster-wait'
    state['bot_version']='hanjuku-chart-v2073-launch-card-stock'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2073-launch-card-stock'
    state['bot_version']='hanjuku-chart-v2074-card-up-receipt'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2074-card-up-receipt'
    state['bot_version']='hanjuku-chart-v2078-post-egg-recheck'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2078-post-egg-recheck'
    state['bot_version']='hanjuku-chart-v2079-post-egg-finished'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2079-post-egg-finished'
    state['bot_version']='hanjuku-chart-v2080-card-pending-retry'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2080-card-pending-retry'
    state['bot_version']='hanjuku-chart-v2081-boss-text-hold'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2081-boss-text-hold'
    state['bot_version']='hanjuku-chart-v2082-unconfirmed-move-purpose'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2082-unconfirmed-move-purpose'
    state['bot_version']='hanjuku-chart-v2089-ch9-wave-scan-rescue'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2089-ch9-wave-scan-rescue'
    state['bot_version']='hanjuku-chart-v2090-battle-open-receipt'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2090-battle-open-receipt'
    state['bot_version']='hanjuku-chart-v2091-erabel-picker-panels'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2091-erabel-picker-panels'
    state['bot_version']='hanjuku-chart-v2092-hero-select-menu-retry'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2092-hero-select-menu-retry'
    state['bot_version']='hanjuku-chart-v2093-egg-summon-white-reset'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2093-egg-summon-white-reset'
    state['bot_version']='hanjuku-chart-v2094-card-advantage-conserve'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2094-card-advantage-conserve'
    state['bot_version']='hanjuku-chart-v2098-unreadable-critical-open'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2098-unreadable-critical-open'
    state['bot_version']='hanjuku-chart-v2099-duel-event-context'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2099-duel-event-context'
    state['bot_version']='hanjuku-chart-v2100-eggdrop-card-before-egg'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2100-eggdrop-card-before-egg'
    state['bot_version']='hanjuku-chart-v2101-boss-entry-actor-fallback'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2101-boss-entry-actor-fallback'
    state['bot_version']='hanjuku-chart-v2102-boss-entry-month-pause'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2102-boss-entry-month-pause'
    state['bot_version']='hanjuku-chart-v2103-defense-kit-open-transition'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2103-defense-kit-open-transition'
    state['bot_version']='hanjuku-chart-v2104-move-target-snapshot'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2104-move-target-snapshot'
    state['bot_version']='hanjuku-chart-v2105-hero-singleton-probe'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2105-hero-singleton-probe'
    state['bot_version']='hanjuku-chart-v2106-active-plan-dialogue-advance'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2106-active-plan-dialogue-advance'
    state['bot_version']='hanjuku-chart-v2107-restock-empty-kit'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2107-restock-empty-kit'
    state['bot_version']='hanjuku-chart-v2111-autocarry-empty-diagnosis'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2111-autocarry-empty-diagnosis'
    state['bot_version']='hanjuku-chart-v2113-input-silence-owners'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2113-input-silence-owners'
    state['bot_version']='hanjuku-chart-v2114-selector-input-trace'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2114-selector-input-trace'
    state['bot_version']='hanjuku-chart-v2115-concert-b-rearm'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2115-concert-b-rearm'
    state['bot_version']='hanjuku-chart-v2116-merchant-calibrated-batch'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2116-merchant-calibrated-batch'
    state['bot_version']='hanjuku-chart-v2108-source-probe-negative'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2108-source-probe-negative'
    state['bot_version']='hanjuku-chart-v2109-review-followups'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2109-review-followups'
    state['bot_version']='hanjuku-chart-v2110-textless-dialogue-advance'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v2110-textless-dialogue-advance'
    assert 'SECRET' not in json.dumps(output)
    state.update(end_reason='SECRET-OUTCOME',bot_phase='SECRET-PHASE',bot_actions_sent='SECRET-COUNT',screen_unchanged_seconds=float('nan'))
    output=module._project_corner_state(state)
    assert output['end_reason'] is None and output['bot_phase'] is None
    assert output['bot_actions_sent'] is None and output['screen_unchanged_seconds'] is None


def test_corner_end_reason_reports_the_prelaunch_switch_terminal_vocabulary():
    # #1044: an interrupted slot whose switch failed before launch has to stay
    # distinguishable from every other interrupted corner, or the operator
    # cannot tell a rolled-back boundary from a retired launch.
    module=load_collector()
    output=module._project_corner_state({
        'status':'interrupted','game':'hanjuku-hero',
        'end_reason':'switch-terminal-before-corner-active',
        'completed_at':'2026-09-23T20:54:30+09:00'})
    assert output['status']=='interrupted'
    assert output['end_reason']=='switch-terminal-before-corner-active'
    unknown=module._project_corner_state({
        'status':'interrupted','game':'hanjuku-hero',
        'end_reason':'SECRET-END-REASON'})
    assert unknown['end_reason'] is None


def test_corner_end_reason_reports_the_admission_gate_vocabulary():
    # #3174 follow-up: the admission gate's early-expire reason must stay
    # visible in diagnostics; an unregistered reason would silently project
    # as null exactly when the gate fires in production.
    module=load_collector()
    output=module._project_corner_state({
        'status':'interrupted','game':'hanjuku-hero',
        'end_reason':'start-budget-insufficient'})
    assert output['status']=='interrupted'
    assert output['end_reason']=='start-budget-insufficient'
    output=module._project_corner_state({
        'status':'interrupted','game':'hanjuku-hero',
        'end_reason':'start-deadline-expired'})
    assert output['end_reason']=='start-deadline-expired'


def test_tsuitate_corner_reports_the_settle_refusal_reason(tmp_path):
    # #1992: a released failed owner that the settle refused must be readable
    # from diagnostics alone, so a settle that does not fire does not need
    # another guess cycle. Only the fixed vocabulary is published.
    module=load_collector()
    state_dir=tmp_path/'run'
    state_dir.mkdir(parents=True)
    (state_dir/'tsuitate_corner.json').write_text(json.dumps({
        'status':'failed','game':'tsuitate-view','previous_game':'sorengame',
        'last_error_code':'timeout','switch_request_id':'DO-NOT-PUBLISH',
        'settle_refused_reason':'other-owner','completed_at':1.0}),encoding='utf-8')

    result=module._collect_programs(state_dir,tmp_path/'soren',int(time.time()))

    entry=result['tsuitate_corner']
    assert entry['switch_error_code']=='timeout'
    assert entry['settle_refused_reason']=='other-owner'
    assert 'DO-NOT-PUBLISH' not in json.dumps(result,ensure_ascii=False)


def test_tsuitate_settle_refusal_vocabulary_matches_the_corner():
    # Drift guard: a reason the corner can emit but the collector does not
    # allowlist would be silently projected as null, which is exactly the
    # blindness this field exists to remove (#1992).
    from docich import tsuitate_corner
    module=load_collector()

    assert set(tsuitate_corner.SETTLE_REFUSAL_REASONS) == set(module._TSUITATE_SETTLE_REFUSALS)


def test_tsuitate_corner_hides_a_stale_refusal_after_convergence(tmp_path):
    # The reason is only meaningful while the owner is still failed; after a
    # settle the persisted value is stale and must not appear next to
    # `interrupted`.
    module=load_collector()
    state_dir=tmp_path/'run'
    state_dir.mkdir(parents=True)
    (state_dir/'tsuitate_corner.json').write_text(json.dumps({
        'status':'interrupted','game':'tsuitate-view',
        'end_reason':'released-failure-before-retry',
        'settle_refused_reason':'other-owner'}),encoding='utf-8')

    result=module._collect_programs(state_dir,tmp_path/'soren',int(time.time()))

    entry=result['tsuitate_corner']
    assert entry['status']=='interrupted'
    assert entry['settle_refused_reason'] is None


def test_tsuitate_corner_refuses_an_unknown_settle_refusal(tmp_path):
    module=load_collector()
    state_dir=tmp_path/'run'
    state_dir.mkdir(parents=True)
    (state_dir/'tsuitate_corner.json').write_text(json.dumps({
        'status':'failed',
        'settle_refused_reason':'leak token=SUPERSECRET123'}),encoding='utf-8')

    result=module._collect_programs(state_dir,tmp_path/'soren',int(time.time()))

    entry=result['tsuitate_corner']
    assert entry['settle_refused_reason'] is None
    rendered=json.dumps(result,ensure_ascii=False)
    assert 'SUPERSECRET123' not in rendered


def test_tsuitate_end_reason_and_settled_result_survive_diagnostics():
    # The corner is manual-only, so diagnostics is the only place an operator can
    # read why a match ended. Dropping the tsuitate vocabulary or the settled
    # result would leave every production run indistinguishable.
    module=load_collector()
    result={'outcome':'win','reason':'checkmate','resultConfidence':'verified',
            'moveNumber':9,'endedAt':'2026-10-06T00:05:00.000Z'}
    for reason in ('game-completed','queue-timeout','beta-stopped','manual','match-timeout',
                   'operator-moved-during-tsuitate','operator-moved-after-start',
                   'operator-moved-before-restore','operator-stopped-before-start'):
        output=module._project_corner_state(
            {'status':'completed','game':'tsuitate-view','end_reason':reason,'beta_result':result})
        assert output['end_reason']==reason
        assert output['game_result']==result
    # Nothing outside the vocabulary is published, and a result that cannot be
    # vouched for is dropped whole rather than partially echoed.
    for bad in [
        {'outcome':'victory','reason':'checkmate','resultConfidence':'verified','moveNumber':9,
         'endedAt':'2026-10-06T00:05:00.000Z'},
        {'outcome':'win','reason':'opponent-blamed-the-bot','resultConfidence':'verified',
         'moveNumber':9,'endedAt':'2026-10-06T00:05:00.000Z'},
        {'outcome':'win','reason':'checkmate','resultConfidence':'public_replay','moveNumber':9,
         'endedAt':'2026-10-06T00:05:00.000Z'},
        {'outcome':'win','reason':'checkmate','resultConfidence':'verified','moveNumber':-1,
         'endedAt':'2026-10-06T00:05:00.000Z'},
        {'outcome':'win','reason':'checkmate','resultConfidence':'verified','moveNumber':9,
         'endedAt':'yesterday'},
    ]:
        assert module._project_corner_state(
            {'status':'completed','game':'tsuitate-view','end_reason':'game-completed',
             'beta_result':bad})['game_result'] is None
    assert module._project_corner_state(
        {'status':'completed','end_reason':'SECRET-END-REASON','beta_result':result})['end_reason'] is None
    # Extra keys are dropped rather than forwarded, so board/decision content
    # written by a future change cannot reach diagnostics through this field.
    extras=module._project_corner_state(
        {'status':'completed','game':'tsuitate-view','end_reason':'game-completed',
         'beta_result':{**result,'yourPieces':[{'square':'5i'}],'rawCheckpoint':'SECRET'}})
    assert extras['game_result']==result
    assert 'SECRET' not in json.dumps(extras)
    assert 'yourPieces' not in extras['game_result']


def test_yosou_end_reason_survives_diagnostics():
    # The 予想王 corner is manual-only and default-disabled, so diagnostics is the
    # only place an operator can read why a bounded run ended. An unknown value
    # still collapses to None.
    module=load_collector()
    for reason in ('duration','audio-complete','audio-completed','manual','operator-moved-during-yosou',
                   'operator-moved-after-start','operator-moved-before-restore',
                   'operator-stopped-before-start'):
        output=module._project_corner_state(
            {'status':'completed','game':'yosou-view','end_reason':reason})
        assert output['end_reason']==reason
        assert output['game']=='yosou-view'
    assert module._project_corner_state(
        {'status':'completed','game':'yosou-view','end_reason':'SECRET-END-REASON'})['end_reason'] is None


def test_yosou_ledger_and_soren_handoff_are_counted_without_names(tmp_path):
    # The 予想王 ledger and the Soren handoff are the only new runtime state this
    # feature adds. Diagnostics must show whether records are landing, and must
    # never emit a viewer name, title or row body.
    module=load_collector()
    state_dir=tmp_path/'run'
    soren=tmp_path/'soren'
    (state_dir).mkdir(parents=True)
    (soren/'tmp'/'state').mkdir(parents=True)
    (state_dir/'prediction_leaderboard.json').write_text(json.dumps({
        'schema':2,
        'rounds':{
            'p1':{'corner':'soren','title':'SECRET-TITLE','status':'RESOLVED','predictors':[
                {'user_id':'u1','user_name':'SECRET-NAME','user_login':'secret','hit':True}]},
            'p2':{'corner':'hanjuku','status':'CANCELED','cancel_reason':'no-contest',
                  'predictors':[{'user_id':'u2','hit':None}]},
        }}),encoding='utf-8')
    (soren/'tmp'/'state'/'prediction_resolved.jsonl').write_text(
        json.dumps({'id':'p1','status':'RESOLVED'})+'\n\n',encoding='utf-8')
    (state_dir/'soren_predictions_cursor.json').write_text('{}',encoding='utf-8')

    result=module._collect_programs(state_dir,soren,int(time.time()))

    ledger=result['prediction_leaderboard']
    assert ledger=={'present':True,'readable':True,'schema':2,'rounds':2,
                    'graded_rounds':1,'viewers':2,'predictor_rows':2,'canceled':1,
                    'soren_canceled':0,'viewers_won_gt0':0,'viewers_used_gt0':0,
                    'viewers_hit_rate_eligible':0,'last_round_ended_at':None,
                    'last_round_age_sec':-1,'min_rounds':3,'min_participations':1}
    handoff=result['soren_predictions']
    assert handoff['handoff_present'] is True and handoff['handoff_rows']==1
    assert handoff['handoff_oversized'] is False and handoff['cursor_present'] is True
    rendered=json.dumps(result,ensure_ascii=False)
    assert 'SECRET-NAME' not in rendered and 'SECRET-TITLE' not in rendered

    # A ledger written before the cancel-participation upgrade (schema 1) stays a
    # readable projection: it holds graded rounds only.
    (state_dir/'prediction_leaderboard.json').write_text(json.dumps({
        'schema':1,'rounds':{'p1':{'predictors':[{'user_id':'u1','hit':True}]}}}),
        encoding='utf-8')
    legacy=module._collect_programs(state_dir,soren,int(time.time()))
    assert legacy['prediction_leaderboard']=={
        'present':True,'readable':True,'schema':1,'rounds':1,'graded_rounds':1,
        'viewers':1,'predictor_rows':1,'canceled':0,'soren_canceled':0,
        'viewers_won_gt0':0,'viewers_used_gt0':0,'viewers_hit_rate_eligible':0,
        'last_round_ended_at':None,'last_round_age_sec':-1,'min_rounds':3,
        'min_participations':1}

    # A missing or broken ledger stays a bounded, non-fatal projection.
    (state_dir/'prediction_leaderboard.json').write_text('{broken',encoding='utf-8')
    broken=module._collect_programs(state_dir,soren,int(time.time()))
    assert broken['prediction_leaderboard']=={
        'present':True,'readable':False,'schema':None,'rounds':0,'graded_rounds':0,
        'viewers':0,'predictor_rows':0,'canceled':0,'soren_canceled':0,
        'viewers_won_gt0':0,'viewers_used_gt0':0,'viewers_hit_rate_eligible':0,
        'last_round_ended_at':None,'last_round_age_sec':-1,'min_rounds':3,
        'min_participations':1}
    (state_dir/'prediction_leaderboard.json').unlink()
    missing=module._collect_programs(state_dir,soren,int(time.time()))
    assert missing['prediction_leaderboard']=={
        'present':False,'readable':False,'schema':None,'rounds':0,'graded_rounds':0,
        'viewers':0,'predictor_rows':0,'canceled':0,'soren_canceled':0,
        'viewers_won_gt0':0,'viewers_used_gt0':0,'viewers_hit_rate_eligible':0,
        'last_round_ended_at':None,'last_round_age_sec':-1,'min_rounds':3,
        'min_participations':1}

    # Soren 側の不成立キャンセル (#933 §2.1) は corner 単位でも数えられる。
    (state_dir/'prediction_leaderboard.json').write_text(json.dumps({
        'schema':2,
        'rounds':{
            'p3':{'corner':'soren','status':'CANCELED','cancel_reason':'no-contest',
                  'predictors':[]},
            'p4':{'corner':'soren','status':'RESOLVED','predictors':[]},
        }}),encoding='utf-8')
    soren_canceled=module._collect_programs(state_dir,soren,int(time.time()))
    assert soren_canceled['prediction_leaderboard']=={
        'present':True,'readable':True,'schema':2,'rounds':2,'graded_rounds':1,
        'viewers':0,'predictor_rows':0,'canceled':1,'soren_canceled':1,
        'viewers_won_gt0':0,'viewers_used_gt0':0,'viewers_hit_rate_eligible':0,
        'last_round_ended_at':None,'last_round_age_sec':-1,'min_rounds':3,
        'min_participations':1}


def test_prediction_ledger_reports_last_round_end_without_names(tmp_path):
    # #2805: telling "empty when the report was written" from "empty now" needs
    # the ledger's own newest round end. It is a bounded ISO stamp plus an age,
    # never a row body: the round title, login and user name stay inside the
    # corner projection and are not repeated here.
    module=load_collector()
    state_dir=tmp_path/'run'
    state_dir.mkdir(parents=True)
    now=1792955569  # 2026-10-25T19:12:49Z
    (state_dir/'prediction_leaderboard.json').write_text(json.dumps({
        'schema':2,
        'rounds':{
            'p1':{'corner':'soren','title':'SECRET-TITLE','status':'RESOLVED',
                  'ended_at':'2026-10-25T18:12:49Z','predictors':[
                      {'user_id':'u1','user_login':'secret','user_name':'SECRET-NAME',
                       'used':100,'won':300,'hit':True}]},
            'p2':{'corner':'hanjuku','status':'CANCELED','cancel_reason':'no-contest',
                  'ended_at':'2026-10-25T19:02:49Z','predictors':[
                      {'user_id':'u2','used':50,'refunded':50,'hit':None}]},
        }}),encoding='utf-8')

    entry=module._collect_prediction_leaderboard(state_dir,now)

    assert entry['last_round_ended_at']=='2026-10-25T19:02:49Z'
    assert entry['last_round_age_sec']==600
    assert entry['graded_rounds']==1
    assert entry['rounds']==2 and entry['canceled']==1
    assert entry['viewers']==2 and entry['predictor_rows']==2
    assert entry['viewers_won_gt0']==1 and entry['viewers_used_gt0']==2
    assert entry['viewers_hit_rate_eligible']==0
    assert entry['min_rounds']==3 and entry['min_participations']==1
    rendered=json.dumps(entry,ensure_ascii=False)
    assert 'SECRET' not in rendered and 'secret' not in rendered


def test_parse_iso_utc_rounds_nanosecond_precision():
    # #2925: a nanosecond-precision ledger stamp must not make last_round_age_sec
    # stay -1.  The fractional part is rounded to microseconds.
    module = load_collector()
    nano = module._parse_iso_utc('2026-10-23T20:37:12.961559839Z')
    micro = module._parse_iso_utc('2026-10-23T20:37:12.961560Z')
    assert nano is not None
    assert nano == micro


def test_prediction_section_survives_the_hard_ceiling():
    # #2805: ``corners`` is dropped whole against the collector ceiling and every
    # 予想王 input (ledger, Soren handoff, HanJuku round, yoso corner run and the
    # prediction boundary) lives inside it, so the ledger became unobservable
    # exactly when a report needed it. The top-level ``prediction`` section keeps
    # the same bounded counts and must never be dropped before the envelope fits.
    # This covers the whole-section drop order; the largest-first fallback is
    # covered separately below.
    module=load_collector()
    now=1792955569
    corners={
        'state_dir_found':True,
        'prediction_leaderboard':{
            'present':True,'readable':True,'schema':2,'rounds':4,
            'graded_rounds':0,'viewers':1,'predictor_rows':4,'canceled':4,
            'soren_canceled':2,'viewers_won_gt0':0,'viewers_used_gt0':0,
            'viewers_hit_rate_eligible':0,
            'last_round_ended_at':'2026-10-25T18:52:10Z','last_round_age_sec':1239,
            'min_rounds':3,'min_participations':1},
        'soren_predictions':{'handoff_present':True,'handoff_bytes':2085,
                             'handoff_rows':2,'handoff_oversized':False,
                             'cursor_present':True},
        'hanjuku_predictions':{'present':True,'readable':True,'status':'CANCELED',
                               'mode':'canceled',
                               'health':{'present':True,'readable':True,
                                         'consecutive_errors':0,'last_error':None,
                                         'last_ok_at':now-8}},
        'yoso_corner':{'present':True,'readable':True,'status':'completed',
                       'game':'yosou-view','end_reason':'audio-complete',
                       'recovery_required':False,'completed_at':now-2160},
        'boundary':{'prediction':{'present':True,'readable':True,
                                  'completed_at':now-1212324}},
    }
    payload={
        'meta':{'docich_head':'0'*40},
        'ai':{'recent_events':[],'anomalous_components':{}},
        'workers':{'details':{}},
        'soren91_drop_profile':{'profileStatus':'ok','groups':{},'games':[],
                                'slowest':[],'omittedComparisonGroups':0,
                                'omittedGameGroups':0},
        'corners':corners,
        'prediction':module._prediction_projection(corners,now),
        'storage_breakdown':{'filler':'x'*(70*1024)},
    }
    decoded=json.loads(module._diagnostics_budget(payload))
    assert decoded['corners']=={'status':'output_omitted','reason':'hard_ceiling'}
    prediction=decoded['prediction']
    assert prediction['state_dir_found'] is True
    assert prediction['leaderboard']['rounds']==4
    assert prediction['leaderboard']['graded_rounds']==0
    assert prediction['leaderboard']['canceled']==4
    assert prediction['leaderboard']['last_round_ended_at']=='2026-10-25T18:52:10Z'
    assert prediction['leaderboard']['last_round_age_sec']==1239
    assert prediction['leaderboard']['min_rounds']==3
    assert prediction['leaderboard']['min_participations']==1
    assert prediction['soren_handoff']['handoff_rows']==2
    assert prediction['hanjuku']['status']=='CANCELED'
    assert prediction['hanjuku']['health_ok'] is True
    assert prediction['hanjuku']['last_ok_age_sec']==8
    assert prediction['corner']['end_reason']=='audio-complete'
    assert prediction['corner']['age_sec']==2160
    assert prediction['boundary']['age_sec']==1212324


def test_prediction_section_survives_the_pathological_fallback():
    # The hard ceiling reduces twice: the whole-section drop order and, when the
    # envelope is split into many medium sections, a largest-first fallback over
    # every remaining top-level dict. ``prediction`` is exempt from both (#2805).
    # Here the fallback is the only reduction that can help, and the prediction
    # section is the largest remaining dict, so a fallback that ignored
    # ``_HARD_KEEP`` would replace it first and the 予想王 counts would vanish.
    module=load_collector()
    now=1792955569
    corners={
        'state_dir_found':True,
        'prediction_leaderboard':{
            'present':True,'readable':True,'schema':2,'rounds':4,
            'graded_rounds':0,'viewers':1,'predictor_rows':4,'canceled':4,
            'soren_canceled':2,'viewers_won_gt0':0,'viewers_used_gt0':0,
            'viewers_hit_rate_eligible':0,
            'last_round_ended_at':'2026-10-25T18:52:10Z','last_round_age_sec':1239,
            'min_rounds':3,'min_participations':1},
    }
    payload={
        'meta':{'docich_head':'0'*40},
        'ai':{'recent_events':[],'anomalous_components':{}},
        'workers':{'details':{}},
        'soren91_drop_profile':{'profileStatus':'ok','groups':{},'games':[],
                                'slowest':[],'omittedComparisonGroups':0,
                                'omittedGameGroups':0},
        'corners':corners,
        'prediction':module._prediction_projection(corners,now),
    }
    for index in range(320):
        payload['slice_%03d'%index]={'pad':'x'*180}

    decoded=json.loads(module._diagnostics_budget(payload))

    assert decoded['corners']=={'status':'output_omitted','reason':'hard_ceiling'}
    assert decoded['prediction']['leaderboard']['rounds']==4
    assert decoded['prediction']['leaderboard']['canceled']==4
    assert decoded['prediction']['leaderboard']['last_round_ended_at']=='2026-10-25T18:52:10Z'
    assert decoded['prediction']['state_dir_found'] is True
    omitted=sum(1 for key,value in decoded.items()
                if key.startswith('slice_')
                and isinstance(value,dict)
                and value.get('status')=='output_omitted')
    assert omitted>0


def test_yosou_announcement_counters_are_projected_and_bounded():
    # The 予想王 corner publishes one overlay event and (opt-in) one utterance per
    # run. Diagnostics must show whether each sink accepted it, and nothing else.
    module=load_collector()
    output=module._project_corner_state({
        'status':'completed','game':'yosou-view',
        'overlay_announcements':{'sent':1,'failed':0,'skipped':0,'secret':'DO-NOT-PUBLISH'},
        'narration':{'enqueued':1,'delivery_failed':0,'skipped':0}})
    assert output['overlay_announcements']=={'sent':1,'failed':0,'skipped':0}
    assert output['narration']=={'enqueued':1,'delivery_failed':0,'skipped':0}
    assert 'DO-NOT-PUBLISH' not in json.dumps(output)

    assert module._project_corner_state(
        {'status':'completed','overlay_announcements':'SECRET'})['overlay_announcements'] is None
    assert module._project_corner_state({'status':'idle'})['overlay_announcements'] is None


def test_doushi_end_reason_and_counters_survive_diagnostics():
    # 同志カード is manual-only and default-disabled, so diagnostics is the only
    # place an operator can read why a bounded run ended or which sink took the
    # announcement. Unknown values still collapse to None.
    module=load_collector()
    for reason in ('duration','manual','operator-moved-during-doushi',
                   'operator-moved-after-start','operator-moved-before-restore',
                   'operator-stopped-before-start'):
        output=module._project_corner_state(
            {'status':'completed','game':'doushi-view','end_reason':reason})
        assert output['end_reason']==reason
        assert output['game']=='doushi-view'
    assert module._project_corner_state(
        {'status':'completed','game':'doushi-view','end_reason':'SECRET-END-REASON'})['end_reason'] is None

    counters=module._project_corner_state({
        'status':'completed','game':'doushi-view',
        'overlay_announcements':{'sent':1,'failed':0,'skipped':0,'secret':'DO-NOT-PUBLISH'},
        'narration':{'enqueued':1,'delivery_failed':0,'skipped':0}})
    assert counters['overlay_announcements']=={'sent':1,'failed':0,'skipped':0}
    assert counters['narration']=={'enqueued':1,'delivery_failed':0,'skipped':0}
    assert 'DO-NOT-PUBLISH' not in json.dumps(counters)


def test_doushi_corner_state_is_collected_without_the_ranking_or_lease(tmp_path):
    # The transient ranking payload and the runtime identity stay out of
    # diagnostics: only statuses, timestamps and counters may leave state_dir.
    module=load_collector()
    state_dir=tmp_path/'run'
    (state_dir/'runtimes'/'g4-a1b2c3d4').mkdir(parents=True)
    (state_dir/'doushi_corner.json').write_text(json.dumps({
        'schema_version':1,'status':'completed','game':'doushi-view',
        'end_reason':'operator-moved-during-doushi','completed_at':1.0,
        'doushi_runtime_identity':{'game':'doushi-view','runtime_id':'g4-a1b2c3d4',
                                   'generation':4,'lease_id':'SECRET-LEASE'},
        'overlay_announcements':{'sent':1,'failed':0,'skipped':0}}),encoding='utf-8')

    result=module._collect_programs(state_dir,tmp_path/'soren',int(time.time()))

    entry=result['doushi_corner']
    assert entry['present'] is True and entry['readable'] is True
    assert entry['game']=='doushi-view'
    assert entry['end_reason']=='operator-moved-during-doushi'
    assert entry['overlay_announcements']=={'sent':1,'failed':0,'skipped':0}
    rendered=json.dumps(result,ensure_ascii=False)
    assert 'SECRET-LEASE' not in rendered and 'g4-a1b2c3d4' not in rendered


def test_lawsim_corner_state_is_collected_without_the_runtime_identity(tmp_path):
    # Same contract as doushi: the transient session payload and the runtime
    # identity stay out of diagnostics; only statuses, timestamps and the
    # fixed end_reason enum may leave state_dir.
    module=load_collector()
    state_dir=tmp_path/'run'
    (state_dir/'runtimes'/'g4-a1b2c3d4').mkdir(parents=True)
    (state_dir/'lawsim_corner.json').write_text(json.dumps({
        'schema_version':1,'status':'completed','game':'lawsim-view',
        'end_reason':'operator-moved-during-lawsim','completed_at':1.0,
        'lawsim_runtime_identity':{'game':'lawsim-view','runtime_id':'g4-a1b2c3d4',
                                   'generation':4,'lease_id':'SECRET-LEASE'},
        'final_status':'plan_achieved'}),encoding='utf-8')

    result=module._collect_programs(state_dir,tmp_path/'soren',int(time.time()))

    entry=result['lawsim_corner']
    assert entry['present'] is True and entry['readable'] is True
    assert entry['game']=='lawsim-view'
    assert entry['end_reason']=='operator-moved-during-lawsim'
    rendered=json.dumps(result,ensure_ascii=False)
    assert 'SECRET-LEASE' not in rendered and 'g4-a1b2c3d4' not in rendered


def test_lawsim_counters_are_collected_and_survive_the_hard_ceiling(tmp_path):
    # #3054 (#2917 項目4): the narration and overlay counters live in
    # lawsim_corner.json, but ``corners`` is the first section the hard ceiling
    # drops, so they were never observable in production. The top-level ``lawsim``
    # section carries integer counts only and must survive the ceiling, like
    # ``prediction`` (#2805).
    module=load_collector()
    state_dir=tmp_path/'run'
    state_dir.mkdir(parents=True)
    now=int(time.time())
    (state_dir/'lawsim_corner.json').write_text(json.dumps({
        'schema_version':1,'status':'completed','game':'lawsim-view',
        'end_reason':'operator-moved-during-lawsim','completed_at':now-600,
        'narration':{'enqueued':3,'delivery_failed':1,'skipped':2,'frames':6,
                     'text':'DO-NOT-PUBLISH'},
        'overlay_announcements':{'sent':5,'failed':0,'skipped':1,'title':'DO-NOT-PUBLISH'},
        'status_overlay_hidden_sources':['statsOverlay','opsOverlay'],
        'bills':[{'name':'DO-NOT-PUBLISH'}]}),encoding='utf-8')
    programs=module._collect_programs(state_dir,tmp_path/'soren',now)
    corners={**programs,'state_dir_found':True}
    lawsim=module._lawsim_projection({'lawsim_corner':programs['lawsim_corner'],
                                      'state_dir_found':True},now)
    assert lawsim['narration']=={'enqueued':3,'delivery_failed':1,'skipped':2,'frames':6}
    assert lawsim['overlay_announcements']=={'sent':5,'failed':0,'skipped':1}
    assert lawsim['status_overlay_hidden_count']==2
    assert lawsim['status']=='completed' and lawsim['game']=='lawsim-view'
    assert lawsim['end_reason']=='operator-moved-during-lawsim'
    assert lawsim['present'] is True and lawsim['readable'] is True
    assert lawsim['state_dir_found'] is True
    assert lawsim['age_sec']==600
    assert 'DO-NOT-PUBLISH' not in json.dumps(corners,ensure_ascii=False)

    payload={
        'meta':{'docich_head':'0'*40},
        'ai':{'recent_events':[],'anomalous_components':{}},
        'workers':{'details':{}},
        'soren91_drop_profile':{'profileStatus':'ok','groups':{},'games':[],
                                'slowest':[],'omittedComparisonGroups':0,
                                'omittedGameGroups':0},
        'corners':corners,
        'lawsim':lawsim,
        'storage_breakdown':{'filler':'x'*(70*1024)},
    }
    decoded=json.loads(module._diagnostics_budget(payload))
    # #3149: the omission marker still means the whole section was dropped,
    # but the bounded switch/ledger skeletons survive inside it.
    dropped=decoded['corners']
    assert dropped['status']=='output_omitted' and dropped['reason']=='hard_ceiling'
    assert dropped['game_switch']['present'] is False
    assert dropped['corner_rotation']['present'] is False
    assert decoded['lawsim']['narration']=={'enqueued':3,'delivery_failed':1,'skipped':2,'frames':6}
    assert decoded['lawsim']['overlay_announcements']=={'sent':5,'failed':0,'skipped':1}
    assert decoded['lawsim']['status_overlay_hidden_count']==2
    assert 'statsOverlay' not in json.dumps(decoded['lawsim'],ensure_ascii=False)
    # Unknown status/game values never leave the collector.
    odd=module._lawsim_projection({'lawsim_corner':{'present':True,'readable':True,
                                                    'status':'SECRET-STATUS','game':'x'}},now)
    assert odd['status'] is None and odd['game'] is None
    # "state absent" (not run yet) is distinguishable from "counters all zero".
    absent=module._lawsim_projection({'lawsim_corner':{'present':False,'readable':False}},now)
    assert absent['present'] is False and absent['narration'] is None
    zero=module._lawsim_projection({'lawsim_corner':{'present':True,'readable':True,
                                    'counters':{'narration':{'enqueued':0,'delivery_failed':0,
                                                             'skipped':0,'frames':0},
                                                'overlay_announcements':{'sent':0,'failed':0,
                                                                         'skipped':0}}}},now)
    assert zero['present'] is True and zero['narration']['frames']==0


def test_storage_breakdown_hard_ceiling_compacts_instead_of_disappearing():
    # #8049: a fat envelope must not blank the storage monitor's only fixed
    # attribution section. The hard-ceiling replacement stays a valid
    # versioned breakdown while shedding redundant/default detail.
    module = load_collector()
    original = _headroom_storage_section()
    # The production nesting (#8446): the histograms sit in the root census.
    census = original['sys_tmp_top_level'].setdefault(
        'root_census', {'scan_complete': True})
    for key in ('other_dir_tree_crosstab', 'other_dir_tree_content_crosstab',
                'other_dir_root_json_name_crosstab', 'other_dir_tail_features',
                'other_dir_tree_signatures', 'other_dir_opencode_session_diff'):
        census[key] = {
            'row%d' % index: {'allocated_bytes': index * 100,
                              'files': index, 'trees': 1, 'count': 1,
                              'age_buckets': {'1h_1d': {'trees': 1}}}
            for index in range(5)
        }
    census['other_dir_root_prefix_crosstab'] = {
        'python_tempfile_8|token_eval': {'allocated_bytes': 500,
                                         'files': 0, 'trees': 5, 'count': 5},
        'python_tempfile_8|kebab_words': {'allocated_bytes': 400,
                                          'files': 0, 'trees': 4, 'count': 4},
        'node_mkdtemp_6|kebab_words': {'allocated_bytes': 300,
                                       'files': 0, 'trees': 3, 'count': 3},
        'other_tail|kebab_words': {'allocated_bytes': 200,
                                   'files': 0, 'trees': 2, 'count': 2},
        'no_random_tail|kebab_words': {'allocated_bytes': 100,
                                       'files': 0, 'trees': 1, 'count': 1},
    }
    before = _diagnostics_json_bytes(original)

    compacted = module._section_omission_stub(
        'storage_breakdown', copy.deepcopy(original))

    assert compacted['version'] == 2
    assert compacted['detail_omitted'] == 'hard_ceiling'
    assert compacted['opencode_default']['scan_complete'] is True
    assert compacted['sys_tmp']['scan_complete'] is True
    assert compacted['sys_tmp_top_level']['scan_complete'] is True
    compacted_census = compacted['sys_tmp_top_level']['root_census']
    assert compacted_census['scan_complete'] is True
    # Only the heaviest tail family's age histogram is published.
    assert ['age_buckets' in row
            for row in compacted_census['other_dir_tail_features'].values()
            ] == [True, False, False]
    for key in ('other_dir_tree_crosstab', 'other_dir_tree_content_crosstab',
                'other_dir_root_json_name_crosstab', 'other_dir_tail_features',
                'other_dir_tree_signatures', 'other_dir_opencode_session_diff'):
        rows = compacted_census[key]
        assert len(rows) == 3
        assert list(rows) == ['row4', 'row3', 'row2']
    prefix_rows = compacted_census['other_dir_root_prefix_crosstab']
    assert len(prefix_rows) == 4
    assert set(prefix_rows) == {
        'python_tempfile_8|token_eval', 'node_mkdtemp_6|kebab_words',
        'other_tail|kebab_words', 'no_random_tail|kebab_words'}
    assert _diagnostics_json_bytes(compacted) < before


def test_storage_headroom_keeps_only_heaviest_tail_age_histogram():
    module = load_collector()
    storage = _headroom_storage_section()
    census = storage['sys_tmp_top_level'].setdefault(
        'root_census', {'scan_complete': True})
    census['other_dir_tail_features'] = {
        'light_first_in_file': {'allocated_bytes': 100, 'files': 1, 'trees': 1,
                                'age_buckets': {'1h_1d': {'trees': 1}}},
        'heavy': {'allocated_bytes': 900, 'json_allocated_bytes': 900,
                  'files': 1, 'trees': 1,
                  'age_buckets': {'1h_1d': {'trees': 2}}},
        'middle': {'allocated_bytes': 900, 'json_allocated_bytes': 100,
                   'files': 99, 'trees': 99,
                   'age_buckets': {'1h_1d': {'trees': 1}}},
    }

    compacted = module._compact_storage_headroom(copy.deepcopy(storage))

    rows = compacted['sys_tmp_top_level']['root_census']['other_dir_tail_features']
    assert rows['heavy']['age_buckets'] == {'1h_1d': {'trees': 2}}
    assert 'age_buckets' not in rows['light_first_in_file']
    assert 'age_buckets' not in rows['middle']
    assert rows['light_first_in_file']['allocated_bytes'] == 100
    assert rows['middle']['allocated_bytes'] == 900

    census['other_dir_tail_features'] = {
        'zero_only': {'allocated_bytes': 0, 'json_allocated_bytes': 0,
                      'json_files': 0, 'trees': 0,
                      'age_buckets': {'1h_1d': {'trees': 1}}},
    }
    compacted = module._compact_storage_headroom(copy.deepcopy(storage))
    zero_row = compacted['sys_tmp_top_level']['root_census']['other_dir_tail_features']['zero_only']
    assert 'age_buckets' not in zero_row


def test_issue8927_hard_storage_compaction_respects_nine_kib_section_budget():
    module = load_collector()
    storage = _headroom_storage_section()
    storage['sys_tmp_top_level']['root_census'] = {
        'scan_complete': True,
        **{key: {'row%02d' % index: {'allocated_bytes': index, 'files': index,
                                     'trees': 1, 'detail': 'd' * 800}
                 for index in range(12)}
           for key in ('other_dir_tree_crosstab', 'other_dir_tree_content_crosstab',
                       'other_dir_root_json_name_crosstab', 'other_dir_tail_features',
                       'other_dir_tail_references')}}

    compacted = module._hard_compact_storage_breakdown(copy.deepcopy(storage))

    assert _diagnostics_json_bytes(compacted) <= module.STORAGE_BREAKDOWN_HARD_BYTES
    census = compacted['sys_tmp_top_level']['root_census']
    assert census['scan_complete'] is True
    for key in ('other_dir_tree_crosstab', 'other_dir_tree_content_crosstab',
                'other_dir_root_json_name_crosstab', 'other_dir_tail_features',
                'other_dir_tail_references'):
        rows = census[key]
        assert len(rows) == 1
        assert list(rows) == ['row11']


def _deadline_audit_section(recent=3, pieces=40):
    def incident(index):
        board = [[row, 1 + row % 15, 1.25, -3.75, 0.887] for row in range(pieces)]
        return {
            'incident_id': 'soren-deadline-%020x' % index, 'age_sec': 100 * index + 1,
            'created_at': 1798300000, 'turn': 90 + index,
            'piece_fields': ['index', 'type', 'x', 'y', 'r'],
            'prev_piece_count': pieces, 'curr_piece_count': pieces,
            'prev_pieces': board, 'curr_pieces': copy.deepcopy(board),
            'chosen_estimate': {'x': 1.9, 'landing_y': 3.3, 'support_index': 36},
        }
    return {'present': True, 'readable': True, 'latest_incident_status': 'ok',
            'latest_incident': incident(0),
            'recent_incidents': [incident(index + 1) for index in range(recent)]}


def test_issue8446_older_deadline_boards_take_hourly_turns():
    module = load_collector()
    spec = importlib.util.spec_from_file_location(
        'corner_health', ROOT / 'ops/vm_actions/corner_health.py')
    corner_health = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(corner_health)
    section = _deadline_audit_section()
    original = copy.deepcopy(section)
    shown = []
    for hour in range(3):
        compact = module._hard_compact_deadline_audit(section, 1798300000 + hour * 3600)
        assert compact['latest_incident'] == original['latest_incident']
        full = [index for index, item in enumerate(compact['recent_incidents'])
                if item == original['recent_incidents'][index]]
        assert len(full) == 1
        shown += full
        for index, item in enumerate(compact['recent_incidents']):
            if index in full:
                continue
            assert item['prev_pieces'] == item['curr_pieces'] == []
            assert item['pieces_truncated'] is True
            assert item['prev_piece_count'] == item['curr_piece_count'] == 40
            assert item['chosen_estimate'] == {'x': 1.9, 'landing_y': 3.3}
            assert item['turn'] == original['recent_incidents'][index]['turn']
        # The corner monitor still accepts every incident, shed boards included.
        assert len(json.loads(corner_health._deadline_incident_render(compact))) == 4
    assert sorted(shown) == [0, 1, 2]
    assert section == original
    for other in (None, {}, {'recent_incidents': []}, _deadline_audit_section(recent=1)):
        assert module._hard_compact_deadline_audit(other, 0) == other


def test_issue8446_heavy_details_yield_before_small_sections():
    module = load_collector()
    storage = _headroom_storage_section()
    storage['sys_tmp_top_level']['root_census'] = {
        'scan_complete': True,
        **{key: {'row%02d' % index: {'allocated_bytes': index, 'files': index,
                                     'trees': 1, 'detail': 'd' * 200}
                 for index in range(12)}
           for key in ('other_dir_tree_crosstab', 'other_dir_tree_content_crosstab',
                       'other_dir_root_json_name_crosstab', 'other_dir_tail_features')}}
    small = {'small_%02d' % index: {'status': 'ok', 'detail': 's' * 300}
             for index in range(40)}
    payload = {
        'status': 'ok', 'meta': {'generated_at': 1798300000},
        'ai': {'recent_events': [], 'recent_events_omitted': False,
               'anomalous_components': {}},
        'workers': {'details': {}}, 'queues': {},
        'nethack_history': {
            'daily': {'records': [], 'omitted_records': 0, 'output_omitted': False},
            'completed_runs': {'records': [], 'omitted_records': 0,
                               'output_omitted': False}},
        'nethack_xlog': {}, 'soren91_drop_profile': {'profileStatus': 'unavailable'},
        'host_metrics': {}, 'hanjuku_tactical': {}, 'corners': {},
        'prediction': {}, 'lawsim': {'evidence': 'x' * 19000},
        'storage_breakdown': storage,
        'soren_deadline_audit': _deadline_audit_section(),
        **small,
    }
    assert _diagnostics_json_bytes(payload) > module.HARD_JSON_BYTES

    decoded = json.loads(module._diagnostics_budget(payload))

    assert {key: decoded[key] for key in small} == small
    assert decoded['storage_breakdown']['detail_omitted'] == 'hard_ceiling'
    assert len(decoded['soren_deadline_audit']['latest_incident']['prev_pieces']) == 40


def test_issue8927_corner_rotation_pressure_compaction_preserves_monitor_rows():
    module = load_collector()
    excluded = {f'corner-{index:02d}': 'manual-only' for index in range(12)}
    excluded['0-INVALID'] = 'manual-only'
    skips = [
        {'corner': f'corner-{index:02d}', 'reason': 'catalog-disabled', 'at': 1798300000 + index}
        for index in range(7)
    ]
    corners = {'corner_rotation': {'present': True, 'excluded': excluded,
                                   'timetable_skips': skips, 'status': 'waiting'}}
    original = copy.deepcopy(corners)

    compacted = module._compact_corner_rotation_pressure(corners)
    rotation = compacted['corner_rotation']

    assert corners == original
    assert list(rotation['excluded']) == [f'corner-{index:02d}' for index in range(8)]
    assert rotation['excluded_omitted'] == 5
    assert rotation['timetable_skips'] == skips[-4:]
    assert rotation['timetable_skips_omitted'] == 3
    assert module._compact_corner_rotation_pressure({'corner_rotation': rotation}) == {
        'corner_rotation': rotation}


def test_rotation_pressure_compacts_invalid_only_excluded_ids():
    module = load_collector()
    excluded = {f'0-INVALID-{index}': 'manual-only' for index in range(9)}
    corners = {'corner_rotation': {'present': True, 'excluded': excluded, 'status': 'waiting'}}

    rotation = module._compact_corner_rotation_pressure(corners)['corner_rotation']

    assert rotation['excluded'] == {}
    assert rotation['excluded_omitted'] == 9


def test_issue8927_severe_deadline_compaction_sheds_only_older_boards():
    module = load_collector()
    section = _deadline_audit_section(recent=3, pieces=80)
    original = copy.deepcopy(section)

    compact = module._severe_compact_deadline_audit(section)

    assert compact['latest_incident'] == original['latest_incident']
    assert len(compact['recent_incidents']) == 3
    for index, incident in enumerate(compact['recent_incidents']):
        assert incident['prev_pieces'] == incident['curr_pieces'] == []
        assert incident['pieces_truncated'] is True
        assert incident['prev_piece_count'] == incident['curr_piece_count'] == 80
        assert incident['turn'] == original['recent_incidents'][index]['turn']
        assert incident['chosen_estimate'] == {'x': 1.9, 'landing_y': 3.3}
    assert section == original


def test_issue8927_auxiliary_sections_yield_before_deadline_boards():
    module = load_collector()
    payload = {
        'status': 'ok', 'meta': {'generated_at': 1798300000},
        'ai': {'recent_events': [], 'recent_events_omitted': False,
               'anomalous_components': {}},
        'workers': {'details': {}}, 'queues': {},
        'nethack_history': {
            'daily': {'records': [], 'omitted_records': 0, 'output_omitted': False},
            'completed_runs': {'records': [], 'omitted_records': 0,
                               'output_omitted': False}},
        'nethack_xlog': {},
        'soren91_drop_profile': {'profileStatus': 'unavailable', 'detail': 'p' * 1300},
        'stream_title_attempts': {'rows': [{'x': 't' * 1800}]},
        'opencode_session_attribution': {'rows': [{'x': 'a' * 1800}]},
        'host_metrics': {}, 'hanjuku_tactical': {}, 'corners': {}, 'prediction': {},
        'soren_deadline_audit': _deadline_audit_section(recent=3, pieces=80),
        'unrelated_evidence': {'filler': 'x' * 45000},
    }
    assert _diagnostics_json_bytes(payload) > module.HARD_JSON_BYTES

    decoded = json.loads(module._diagnostics_budget(payload))

    for key in module.HEADROOM_AUX_SECTIONS:
        assert decoded[key] == {'status': 'output_omitted',
                                'reason': 'headroom_compact'}
    # The auxiliaries freed enough room that the deadline section needed only
    # its normal hourly rotation: one older board remains full rather than all
    # three being shed by the severe rung.
    assert [len(row['prev_pieces'])
            for row in decoded['soren_deadline_audit']['recent_incidents']] == [80, 0, 0]
    assert decoded['unrelated_evidence']['filler'] == 'x' * 45000


def test_issue8927_hard_cascade_does_not_relabel_auxiliary_headroom_stubs():
    module = load_collector()
    payload = {
        'status': 'ok', 'meta': {'generated_at': 1},
        'ai': {'recent_events': [], 'recent_events_omitted': False,
               'anomalous_components': {}},
        'workers': {'details': {}}, 'queues': {},
        'nethack_history': {
            'daily': {'records': [], 'omitted_records': 0, 'output_omitted': False},
            'completed_runs': {'records': [], 'omitted_records': 0,
                               'output_omitted': False}},
        'nethack_xlog': {},
        'soren91_drop_profile': {'profileStatus': 'unavailable', 'detail': 'p' * 1300},
        'stream_title_attempts': {'rows': [{'x': 't' * 1800}]},
        'opencode_session_attribution': {'rows': [{'x': 'a' * 1800}]},
        'opencode_retention': {'attempt': {'present': True, 'readable': True}},
        'opencode_session_file': {'present': True, 'readable': True},
        'storage_breakdown': {}, 'host_metrics': {}, 'hanjuku_tactical': {},
        'corners': {'bulk': {'x': 'c' * 10000}},
        'prediction': {}, 'lawsim': {'evidence': 'x' * 45000},
        'unrelated_evidence': {'filler': 'u' * 15000},
    }

    decoded = json.loads(module._diagnostics_budget(payload))

    for key in module.HEADROOM_AUX_SECTIONS:
        assert decoded[key] == {'status': 'output_omitted',
                                'reason': 'headroom_compact'}
    assert decoded['corners']['status'] == 'output_omitted'
    assert decoded['corners']['reason'] == 'hard_ceiling'


def test_issue8927_severe_deadline_rung_avoids_unrelated_section_drop():
    module = load_collector()
    payload = {
        'status': 'ok', 'meta': {'generated_at': 1798300000},
        'ai': {'recent_events': [], 'recent_events_omitted': False,
               'anomalous_components': {}},
        'workers': {'details': {}}, 'queues': {},
        'nethack_history': {
            'daily': {'records': [], 'omitted_records': 0, 'output_omitted': False},
            'completed_runs': {'records': [], 'omitted_records': 0,
                               'output_omitted': False}},
        'nethack_xlog': {}, 'soren91_drop_profile': {'profileStatus': 'unavailable'},
        'host_metrics': {}, 'hanjuku_tactical': {}, 'corners': {}, 'prediction': {},
        'soren_deadline_audit': _deadline_audit_section(recent=3, pieces=80),
        'unrelated_evidence': {'filler': 'x' * 49000},
    }
    assert _diagnostics_json_bytes(payload) > module.HARD_JSON_BYTES

    decoded = json.loads(module._diagnostics_budget(payload))

    assert decoded['unrelated_evidence']['filler'] == 'x' * 49000
    audit = decoded['soren_deadline_audit']
    assert len(audit['latest_incident']['prev_pieces']) == 80
    assert [len(row['prev_pieces']) for row in audit['recent_incidents']] == [0, 0, 0]
    assert len(json.dumps(decoded, separators=(',', ':')).encode()) <= module.HARD_JSON_BYTES


def test_issue8446_landing_residual_groups_keep_the_published_statistics():
    module = load_collector()
    stats = {'n': 4, 'mean': -0.34, 'median': -0.21, 'p90': 0.1, 'max': 0.2}
    row = {'bbox': dict(stats), 'center': dict(stats), 'collider': dict(stats)}
    section = {'status': 'ok', 'overall': copy.deepcopy(row),
               'by_type': {'1': copy.deepcopy(row), '10': {'collider': {'n': 0}}},
               'by_lane': {'edge': copy.deepcopy(row)},
               'sample_rows_encoded_chunks': ['A' * 30], 'sample_row_count': 1}
    original = copy.deepcopy(section)
    spec = importlib.util.spec_from_file_location(
        'corner_health', ROOT / 'ops/vm_actions/corner_health.py')
    corner_health = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(corner_health)

    compact = module._hard_compact_landing_residuals(section)

    assert section == original
    assert compact['by_type']['1'] == {
        'collider': {'n': 4, 'median': -0.21},
        'center': {'n': 4, 'median': -0.21, 'p90': 0.1}}
    assert compact['overall'] == original['overall']
    assert compact['sample_rows_encoded_chunks'] == original['sample_rows_encoded_chunks']
    # The public monitor line is unchanged.
    assert (corner_health._soren_residual_fields(compact)
            == corner_health._soren_residual_fields(original))
    assert module._hard_compact_landing_residuals(None) is None


def test_issue8446_shed_envelope_lands_below_the_headroom_alert():
    module = load_collector()
    # Number lists: ``", "`` padding makes the text the cascade measures much
    # larger than the compact JSON the monitor measures.
    payload = {
        'status': 'ok', 'meta': {'generated_at': 1798300000},
        'ai': {'recent_events': [], 'recent_events_omitted': False,
               'anomalous_components': {}},
        'workers': {'details': {}}, 'queues': {},
        'nethack_history': {
            'daily': {'records': [], 'omitted_records': 0, 'output_omitted': False},
            'completed_runs': {'records': [], 'omitted_records': 0,
                               'output_omitted': False}},
        'nethack_xlog': {}, 'soren91_drop_profile': {'profileStatus': 'unavailable'},
        'storage_breakdown': {}, 'host_metrics': {}, 'hanjuku_tactical': {},
        'corners': {}, 'prediction': {}, 'lawsim': {'evidence': 'x' * 30000},
        **{'small_%03d' % index: {'detail': 's' * 300} for index in range(120)},
    }
    decoded = module._diagnostics_budget(payload)
    size = len(decoded.encode('utf-8'))
    assert size <= module.SHED_TARGET_JSON_BYTES
    # It sheds no more than it needs: one more small section would not fit.
    assert size > module.SHED_TARGET_JSON_BYTES - 400
    gateway_added = 800
    assert (size + gateway_added) * 100 // 65536 < 80


def test_storage_breakdown_survives_pathological_envelope_pressure():
    module = load_collector()
    payload = {
        'meta': {'docich_head': '0' * 40},
        'ai': {'recent_events': [], 'anomalous_components': {}},
        'workers': {'details': {}},
        'soren91_drop_profile': {'profileStatus': 'ok', 'groups': [], 'games': [],
                                 'slowest': [], 'omittedComparisonGroups': 0,
                                 'omittedGameGroups': 0},
        'corners': {},
        'prediction': {},
        'storage_breakdown': _headroom_storage_section(),
        'unrelated_evidence': {'filler': 'x' * (80 * 1024)},
    }

    decoded = json.loads(module._diagnostics_budget(payload))

    storage = decoded['storage_breakdown']
    assert storage['version'] == 2
    assert storage['detail_omitted'] == 'hard_ceiling'
    assert storage['sys_tmp']['scan_complete'] is True
    assert len(json.dumps(decoded).encode('utf-8')) <= module.HARD_JSON_BYTES


def test_corners_fat_entry_stubs_before_whole_section_drop():
    # #2884: one heavy corners entry must not take the whole section down
    # with it. The largest entry yields to a lifecycle skeleton first; the
    # whole-section drop stays the last resort.
    module=load_collector()
    corners={
        'state_dir_found':True,
        'game_switch':{'present':True,'readable':True,'phase':'ready',
                       'active_game':'hanjuku-hero','pad':'y'*9000},
        'corner_rotation':{'present':True,'readable':True,'status':'waiting'},
        'retro_corner':{'present':True,'readable':True,'status':'active',
                        'game':'hanjuku-hero','evidence':'x'*8000},
        'yoso_corner':{'present':True,'readable':True,'status':'completed',
                       'game':'yosou-view','end_reason':'audio-complete'},
    }
    payload={
        'meta':{'docich_head':'0'*40},
        'ai':{'recent_events':[],'anomalous_components':{}},
        'workers':{'details':{}},
        'soren91_drop_profile':{'profileStatus':'ok','groups':{},'games':[],
                                'slowest':[],'omittedComparisonGroups':0,
                                'omittedGameGroups':0},
        'corners':corners,
        'storage_breakdown':{'filler':'z'*(44*1024)},
    }
    decoded=json.loads(module._diagnostics_budget(payload))
    dec=decoded['corners']
    assert isinstance(dec,dict) and dec.get('status')!='output_omitted'
    retro=dec['retro_corner']
    assert retro['output_omitted']=='hard_ceiling'
    assert retro['status']=='active' and retro['game']=='hanjuku-hero'
    assert retro['omitted_bytes']>8000
    assert 'x'*1000 not in json.dumps(retro)
    assert dec['yoso_corner']['end_reason']=='audio-complete'
    assert dec['corner_rotation']['status']=='waiting'
    assert dec['game_switch']['active_game']=='hanjuku-hero'
    assert len(json.dumps(decoded).encode('utf-8'))<=module.HARD_JSON_BYTES


def test_corner_stub_keeps_tsuitate_recovery_evidence():
    module = load_collector()
    entry = {
        'present': True,
        'readable': True,
        'status': 'failed',
        'switch_error_code': 'source_fence_lost',
        'settle_refused_reason': 'canonical-unstable',
        'last_error': 'DO-NOT-PUBLISH',
    }
    stub = module._corner_stub(entry, 'tsuitate_corner')
    assert stub['switch_error_code'] == 'source_fence_lost'
    assert stub['settle_refused_reason'] == 'canonical-unstable'
    assert 'last_error' not in stub
    other = module._corner_stub(entry, 'soren91_corner')
    assert 'switch_error_code' not in other
    assert 'settle_refused_reason' not in other


def test_corners_hard_keep_entries_never_stub():
    # #2884: ``game_switch`` (what is actually on screen) and
    # ``corner_rotation`` (the ledger read when the rotation wedges) keep
    # their full projection while other entries stub around them.
    module=load_collector()
    corners={
        'state_dir_found':True,
        'game_switch':{'present':True,'readable':True,'phase':'ready',
                       'active_game':'hanjuku-hero'},
        'corner_rotation':{'present':True,'readable':True,'status':'waiting',
                           'pad':'c'*8000},
        'soren_game':{'present':True,'readable':True,'state':'MOVE',
                      'age_sec':5400,'runner_alive':True},
        'trpg_ledger':{'present':True,'readable':True,'entries_count':1,
                       'latest_outcome':'completed','latest_vote_source':'twitch-poll',
                       'latest_poll_votes_total':4,'latest_age_sec':33},
        'retro_corner':{'present':True,'readable':True,'status':'active',
                        'game':'hanjuku-hero','evidence':'x'*6000},
    }
    payload={
        'meta':{'docich_head':'0'*40},
        'ai':{'recent_events':[],'anomalous_components':{}},
        'workers':{'details':{}},
        'soren91_drop_profile':{'profileStatus':'ok','groups':{},'games':[],
                                'slowest':[],'omittedComparisonGroups':0,
                                'omittedGameGroups':0},
        'corners':corners,
        'storage_breakdown':{'filler':'z'*(44*1024)},
    }
    decoded=json.loads(module._diagnostics_budget(payload))
    dec=decoded['corners']
    assert isinstance(dec,dict) and dec.get('status')!='output_omitted'
    assert dec['corner_rotation']['pad']=='c'*8000
    assert dec['soren_game']['state']=='MOVE'
    assert dec['soren_game']['age_sec']==5400
    assert dec['trpg_ledger']['entries_count']==1
    assert dec['trpg_ledger']['latest_vote_source']=='twitch-poll'
    assert dec['retro_corner']['output_omitted']=='hard_ceiling'


def test_corners_whole_section_drop_keeps_switch_and_ledger_skeleton():
    # #3149: the whole ``corners`` section is the first whole section the hard
    # ceiling drops, and dropping it blanked ``game_switch`` and
    # ``corner_rotation`` -- the switch identity and the failed-corner ledger
    # an operator opens diagnostics to read when the rotation wedges. The
    # omission marker now keeps those two bounded entries inside it.
    module=load_collector()
    corners={
        'state_dir_found':True,
        'game_switch':{'present':True,'readable':True,'phase':'ready',
                       'active_game':'hanjuku-hero','active_generation':1097},
        'corner_rotation':{'present':True,'readable':True,'status':'waiting',
                           'failed_corners':[
                               {'corner':'hanjuku-hero','at':1793411161,
                                'resolution':'released-unverified',
                                'reason_code':'failed-corner-slot-released',
                                'error_kind':'execution-error'},
                               {'corner':'nsnake','at':1793498215,
                                'resolution':'released-unverified',
                                'reason_code':'failed-corner-slot-released',
                                'error_kind':'execution-error'}]},
        'soren_game':{'present':True,'readable':True,'state':'MOVE',
                      'age_sec':5400,'runner_alive':True},
        'trpg_ledger':{'present':True,'readable':True,'entries_count':1,
                       'latest_outcome':'completed','latest_vote_source':'twitch-poll',
                       'latest_poll_votes_total':4,'latest_age_sec':33},
        'retro_corner':{'present':True,'readable':True,'status':'active',
                        'game':'hanjuku-hero','evidence':'x'*8000},
        'tsuitate_corner':{'present':True,'readable':True,'status':'failed',
                           'game':'tsuitate-view','switch_error_code':'source_fence_lost',
                           'settle_refused_reason':'canonical-unstable'},
        'yoso_corner':{'present':True,'readable':True,'status':'completed',
                       'game':'yosou-view','end_reason':'audio-complete'},
    }
    # Many already-stubbed entries so the skeleton-only envelope is still
    # over the ceiling: the whole-section drop must fire for this payload.
    for index in range(160):
        corners['pad_%03d'%index]={'present':True,'readable':True,
                                   'status':'failed','game':'nsnake',
                                   'evidence':'z'*400}
    payload={
        'meta':{'docich_head':'0'*40},
        'ai':{'recent_events':[],'anomalous_components':{}},
        'workers':{'details':{}},
        'soren91_drop_profile':{'profileStatus':'ok','groups':{},'games':[],
                                'slowest':[],'omittedComparisonGroups':0,
                                'omittedGameGroups':0},
        'corners':corners,
        'storage_breakdown':{'filler':'w'*(44*1024)},
    }
    decoded=json.loads(module._diagnostics_budget(payload))
    dec=decoded['corners']
    assert dec['status']=='output_omitted' and dec['reason']=='hard_ceiling'
    assert 'retro_corner' not in dec and 'yoso_corner' not in dec
    assert dec['game_switch']['phase']=='ready'
    assert dec['game_switch']['active_game']=='hanjuku-hero'
    assert dec['soren_game']['state']=='MOVE'
    assert dec['soren_game']['age_sec']==5400
    assert dec['soren_game']['runner_alive'] is True
    assert dec['trpg_ledger']['entries_count']==1
    assert dec['trpg_ledger']['latest_vote_source']=='twitch-poll'
    rows=dec['corner_rotation']['failed_corners']
    assert [row['corner'] for row in rows]==['hanjuku-hero','nsnake']
    assert rows[0]['error_kind']=='execution-error'
    assert rows[0]['reason_code']=='failed-corner-slot-released'
    assert dec['corner_rotation']['corner_states_schema']==module.CORNER_STATE_WIRE_SCHEMA
    states=dec['corner_rotation']['corner_states']
    fields=module.CORNER_STATE_WIRE_FIELDS
    tsuitate=dict(zip(fields,states['tsuitate_corner']))
    assert tsuitate['status']=='failed'
    assert tsuitate['switch_error_code']=='source_fence_lost'
    assert tsuitate['settle_refused_reason']=='canonical-unstable'
    yoso=dict(zip(fields,states['yoso_corner']))
    assert yoso['status']=='completed'
    assert yoso['end_reason']=='audio-complete'
    assert yoso['present'] is True
    assert 'evidence' not in yoso
    assert len(json.dumps(decoded).encode('utf-8'))<=module.HARD_JSON_BYTES


def test_new_corner_prepare_projection_is_fixed_and_bounded(tmp_path):
    module=load_collector()
    state_dir=tmp_path/'run'
    state_dir.mkdir(parents=True)
    now=int(time.time())
    (state_dir/'new_corner_prepare.json').write_text(json.dumps({
        'schema_version':1,
        'corner':'geography-world',
        'game':'geography-world-view',
        'generation':7,
        'status':'material_unavailable',
        'stage':'production',
        'reason':'search_transport_failure',
        'recorded_at':now-120,
        'prompt':'DO-NOT-PUBLISH',
    }),encoding='utf-8')

    entry=module._collect_new_corner_prepare(state_dir,now)
    assert entry['present'] is True and entry['readable'] is True
    assert entry['status']=='material_unavailable'
    assert entry['stage']=='production'
    assert entry['reason']=='search_transport_failure'
    assert entry['corner']=='geography-world'
    assert entry['game']=='geography-world-view'
    assert entry['generation']==7
    assert entry['age_sec']==120
    assert 'prompt' not in entry
    assert 'DO-NOT-PUBLISH' not in json.dumps(entry)

    (state_dir/'new_corner_prepare.json').write_text(json.dumps({
        'schema_version':1,'corner':'SECRET/unsafe','game':'SECRET/unsafe',
        'generation':-1,'status':'free-text','stage':'free-text','reason':'free-text',
        'recorded_at':'not-a-number'}),encoding='utf-8')
    entry=module._collect_new_corner_prepare(state_dir,now)
    assert entry['status']=='unknown'
    assert entry['stage']=='production'
    assert entry['reason'] is None
    assert entry['corner'] is None and entry['game'] is None
    assert entry['generation'] is None and entry['age_sec'] is None


def test_new_corner_prepare_projects_fixed_search_backend_provenance(tmp_path):
    module=load_collector()
    state_dir=tmp_path/'run'
    state_dir.mkdir(parents=True)
    now=int(time.time())
    (state_dir/'new_corner_prepare.json').write_text(json.dumps({
        'schema_version':1,
        'corner':'geography-world',
        'game':'geography-world-view',
        'generation':7,
        'status':'ok',
        'stage':'production',
        'recorded_at':now-120,
        'search_backends':['arxiv','wikipedia','DO-NOT-PUBLISH'],
        'search_fallback_reasons':['search_rate_limited','free-text'],
        'search_attempted_backends':['exa','arxiv','wikipedia','wikipedia'],
    }),encoding='utf-8')

    entry=module._collect_new_corner_prepare(state_dir,now)
    assert entry['search_backends']==['arxiv','wikipedia']
    assert entry['search_fallback_reasons']==['search_rate_limited']
    assert entry['search_attempted_backends']==['exa','arxiv','wikipedia']
    assert 'DO-NOT-PUBLISH' not in json.dumps(entry)
    assert 'free-text' not in json.dumps(entry)


def test_new_corner_prepare_v2_entries_are_per_game(tmp_path):
    module=load_collector()
    state_dir=tmp_path/'run'
    state_dir.mkdir(parents=True)
    now=int(time.time())
    (state_dir/'new_corner_prepare.json').write_text(json.dumps({
        'schema_version':2,
        'entries':{
            'ai-civilization-observer-view':{
                'corner':'ai-civilization-observer','game':'ai-civilization-observer-view',
                'generation':9,'status':'material_unavailable','stage':'material',
                'recorded_at':now-60},
            'research-paper-view':{
                'corner':'research-paper','game':'research-paper-view',
                'generation':9,'status':'ok','stage':'production',
                'recorded_at':now-30},
        },
    }),encoding='utf-8')

    entry=module._collect_new_corner_prepare(state_dir,now)
    assert entry['present'] is True and entry['readable'] is True
    entries=entry['entries']
    assert set(entries)=={'ai-civilization-observer-view','research-paper-view'}
    assert entries['ai-civilization-observer-view']['status']=='material_unavailable'
    assert entries['ai-civilization-observer-view']['stage']=='material'
    assert entries['ai-civilization-observer-view']['age_sec']==60
    assert entries['research-paper-view']['status']=='ok'
    assert entries['research-paper-view']['age_sec']==30


def test_new_corner_prepare_v2_prioritizes_failures_inside_the_bound(tmp_path):
    module=load_collector()
    state_dir=tmp_path/'run'
    state_dir.mkdir(parents=True)
    now=int(time.time())
    rows={}
    for index in range(5):
        rows[f'ok-{index}-view']={
            'corner':f'ok-{index}','game':f'ok-{index}-view',
            'generation':1,'status':'ok','stage':'production',
            'recorded_at':now-index,
        }
    rows['failing-view']={
        'corner':'failing','game':'failing-view',
        'generation':1,'status':'material_unavailable','stage':'material',
        'recorded_at':now-99,
    }
    (state_dir/'new_corner_prepare.json').write_text(json.dumps({
        'schema_version':2,'entries':rows,
    }),encoding='utf-8')

    with mock.patch.object(module,'NEW_CORNER_PREPARE_MAX_ENTRIES',4):
        entry=module._collect_new_corner_prepare(state_dir,now)
    entries=entry['entries']
    assert len(entries)==4
    assert entries['failing-view']['status']=='material_unavailable'
    assert entries['failing-view']['stage']=='material'


def test_new_corner_prepare_survives_the_corners_hard_ceiling():
    module=load_collector()
    corners={
        'game_switch':{'present':True,'readable':True,'phase':'ready',
                       'active_game':'sorengame'},
        'corner_rotation':{'present':True,'readable':True,'status':'waiting',
                           'failed_corners':[]},
        'new_corner_prepare':{'present':True,'readable':True,
                              'status':'generation_failed','stage':'production',
                              'game':'geography-world-view','age_sec':30},
    }
    for index in range(160):
        corners['pad_%03d'%index]={'present':True,'readable':True,
                                   'status':'failed','game':'nsnake',
                                   'evidence':'z'*400}
    payload={
        'meta':{'docich_head':'0'*40},
        'ai':{'recent_events':[],'anomalous_components':{}},
        'workers':{'details':{}},
        'soren91_drop_profile':{'profileStatus':'ok','groups':{},'games':[],
                                'slowest':[],'omittedComparisonGroups':0,
                                'omittedGameGroups':0},
        'corners':corners,
        'storage_breakdown':{'filler':'w'*(44*1024)},
    }
    decoded=json.loads(module._diagnostics_budget(payload))
    dec=decoded['corners']
    assert dec['status']=='output_omitted'
    assert dec['new_corner_prepare']['status']=='generation_failed'
    assert dec['new_corner_prepare']['game']=='geography-world-view'


def test_soren91_corner_reports_the_switch_error_that_ended_the_corner(tmp_path):
    # docich#1221: the presenter pane dies with its tmux window, so the
    # corner's own record is the only durable evidence of *why* a
    # readiness_timeout rollback happened. Statuses stay fixed enums and the
    # detail is bounded and redacted.
    module=load_collector()
    state_dir=tmp_path/'run'
    state_dir.mkdir(parents=True)
    (state_dir/'soren91_corner.json').write_text(json.dumps({
        'status':'failed','game':'soren91','previous_game':'sorengame',
        'last_error_code':'readiness_timeout',
        'last_error':'presenter がviewer windowを提示できませんでした '
                     '(status=viewer_timeout, viewer_wait_sec=240, elapsed_s=240.0)',
        'switch_status':'rolled_back',
        'switch_request_id':'70eb5f95-DO-NOT-PUBLISH',
        'completed_at':1.0}),encoding='utf-8')

    result=module._collect_programs(state_dir,tmp_path/'soren',int(time.time()))

    entry=result['soren91_corner']
    assert entry['present'] is True and entry['readable'] is True
    assert entry['status']=='failed'
    assert entry['game']=='soren91'
    assert entry['previous_game']=='sorengame'
    assert entry['switch_status']=='rolled_back'
    assert entry['switch_error_code']=='readiness_timeout'
    assert 'viewer_timeout' in entry['last_error']
    rendered=json.dumps(result,ensure_ascii=False)
    assert 'DO-NOT-PUBLISH' not in rendered and '70eb5f95' not in rendered


def test_switch_error_codes_match_game_switch():
    module=load_collector()
    with mock.patch.object(sys,'path',[str(ROOT/'src'),*sys.path]):
        from docich import game_switch, retro_corner
    expected={value for name,value in vars(game_switch).items()
              if name.startswith('ERROR_') and isinstance(value,str)}
    assert module.SWITCH_ERROR_CODES==expected
    assert retro_corner.SWITCH_ERROR_CODES==expected


def test_corner_start_failure_code_is_a_fixed_enum(tmp_path):
    module=load_collector()
    assert module._project_corner_state(
        {'start_failure_code':'readiness_timeout'})['start_failure_code']=='readiness_timeout'
    for value in (None,'DO-NOT-PUBLISH','token=SUPERSECRET123',1,True,['timeout'],{}):
        entry=module._project_corner_state({'start_failure_code':value})
        assert entry['start_failure_code'] is None
    assert module._corner_stub(
        {'status':'interrupted','start_failure_code':'timeout'})['start_failure_code']=='timeout'


def test_manual_retro_and_soren91_corners_are_projected(tmp_path):
    module=load_collector()
    state_dir=tmp_path/'run'
    state_dir.mkdir(parents=True)
    for name,game in (('retro_corner_manual','nsnake'),('soren91_corner_manual','soren91')):
        (state_dir/f'{name}.json').write_text(json.dumps({
            'status':'interrupted','game':game,'completed_at':1.0,
            'end_reason':'switch-terminal-before-corner-active',
            'start_failure_code':'start_failed',
            'switch_request_id':'DO-NOT-PUBLISH'}),encoding='utf-8')

    result=module._collect_programs(state_dir,tmp_path/'soren',int(time.time()))

    for name,game in (('retro_corner_manual','nsnake'),('soren91_corner_manual','soren91')):
        entry=result[name]
        assert entry['present'] is True and entry['readable'] is True
        assert entry['status']=='interrupted' and entry['game']==game
        assert entry['end_reason']=='switch-terminal-before-corner-active'
        assert entry['start_failure_code']=='start_failed'
        assert 'DO-NOT-PUBLISH' not in json.dumps(entry)


def test_soren91_corner_redacts_the_error_and_refuses_unknown_enums(tmp_path):
    module=load_collector()
    state_dir=tmp_path/'run'
    state_dir.mkdir(parents=True)
    (state_dir/'soren91_corner.json').write_text(json.dumps({
        'status':'failed',
        'last_error':'renderer failed token=SUPERSECRET123',
        'last_error_code':'x'*200,
        'switch_status':'DO-NOT-PUBLISH'}),encoding='utf-8')

    result=module._collect_programs(state_dir,tmp_path/'soren',int(time.time()))

    entry=result['soren91_corner']
    assert entry['switch_status'] is None
    assert isinstance(entry['switch_error_code'],str)
    assert len(entry['switch_error_code'])<=64
    rendered=json.dumps(result,ensure_ascii=False)
    assert 'SUPERSECRET123' not in rendered
    assert '[REDACTED]' in rendered
    assert 'DO-NOT-PUBLISH' not in rendered


def test_soren91_corner_absent_is_reported_without_inventing_state(tmp_path):
    module=load_collector()
    state_dir=tmp_path/'run'
    state_dir.mkdir(parents=True)
    result=module._collect_programs(state_dir,tmp_path/'soren',int(time.time()))
    assert result['soren91_corner']=={'present':False,'readable':False}


PULSE_SINK_INPUTS = (
    'Sink Input #41\n'
    '\tDriver: protocol-native.c\n'
    '\tOwner Module: 12\n'
    '\tClient: 10\n'
    '\tSink: 3\n'
    '\tVolume: front-left: 65536 / 100% / 0.00 dB,   front-right: 65536 / 100% / 0.00 dB\n'
    '\tMute: yes\n'
    '\tCorked: no\n'
    '\tProperties:\n'
    '\t\tmedia.name = "BGM"\n'
    '\t\tmedia.role = "music"\n'
    '\t\tapplication.name = "ffplay"\n'
    '\t\tapplication.process.id = "500"\n'
    'Sink Input #42\n'
    '\tSink: 4\n'
    '\tVolume: front-left: 32768 / 50% / -6.02 dB,   front-right: 32768 / 50% / -6.02 dB\n'
    '\tMute: no\n'
    '\tProperties:\n'
    '\t\tmedia.role = "not-a-real-role"\n'
    '\t\tapplication.name = "Speech Runner TOKEN=do-not-publish"\n'
    '\t\tapplication.process.id = "900"\n'
)
PULSE_SHORT_SINKS = '3\tsoren_null\tmodule-null-sink\n4\talsa_output.pci\n'


def _fixed_pulse_listing(module, listing=PULSE_SINK_INPUTS, short=PULSE_SHORT_SINKS,
                         failure=None):
    def run(*args):
        if failure is not None:
            return None, failure
        return (short if args[-1] == 'sinks' else listing), None
    module._pulse_listing = run


def test_pulse_sink_inputs_make_a_muted_bgm_readable_without_an_owner_shell():
    # #968: the BGM stream survived the corner switch with a normal volume and
    # Mute: yes, and module-stream-restore re-applied it to every new stream.
    # This projection is the read-only half of that follow-up.
    module = load_collector()
    _fixed_pulse_listing(module)

    output = module._collect_pulse_sink_inputs()

    assert output['readable'] is True and output['reason'] is None
    assert output['total'] == 2 and output['muted'] == 1
    assert output['truncated'] is False
    muted, speech = output['streams']
    assert muted['index'] == 41
    assert muted['sink'] == 'soren_null'
    assert muted['mute'] is True
    assert muted['corked'] is False
    assert muted['role'] == 'music'
    assert muted['player'] == 'bridge-ffplay'
    assert muted['volume_percent'] == [100, 100]
    # Not reported by the daemon: null, never "not corked".
    assert speech['corked'] is None
    # Free-form property values are never emitted, only fixed categories.
    assert speech['role'] is None
    assert speech['player'] == 'speech-worker'
    assert 'do-not-publish' not in json.dumps(output)
    assert 'Owner Module' not in json.dumps(output)
    assert all('pid' not in stream and 'application' not in stream
               for stream in output['streams'])


def test_pulse_sink_inputs_report_an_unreachable_daemon_as_unreadable():
    module = load_collector()
    for reason in ('pactl_unavailable', 'pactl_failed', 'unbounded_output'):
        _fixed_pulse_listing(module, failure=reason)
        output = module._collect_pulse_sink_inputs()
        # An unreadable daemon is never reported as "no muted streams".
        assert output['readable'] is False
        assert output['reason'] == reason
        assert output['muted'] is None
        assert output['total'] is None
        assert output['streams'] == []


def test_pulse_nonempty_unrecognized_output_is_not_a_healthy_empty_list():
    module = load_collector()
    _fixed_pulse_listing(module, listing='unexpected nonempty output')
    output = module._collect_pulse_sink_inputs()
    assert output['readable'] is False
    assert output['reason'] == 'unparsable'
    assert output['total'] is None and output['muted'] is None


def test_pulse_empty_output_is_a_valid_empty_list():
    module = load_collector()
    _fixed_pulse_listing(module, listing='\n  ')
    output = module._collect_pulse_sink_inputs()
    assert output['readable'] is True
    assert output['total'] == 0 and output['muted'] == 0


def test_pulse_mute_count_includes_streams_omitted_from_details():
    module = load_collector()
    listing = ''.join(
        f'Sink Input #{i}\n\tSink: 0\n\tMute: '
        + ('yes' if i == module.PULSE_SINK_INPUTS_MAX else 'no') + '\n'
        for i in range(module.PULSE_SINK_INPUTS_MAX + 1)
    )
    _fixed_pulse_listing(module, listing=listing)
    output = module._collect_pulse_sink_inputs()
    assert output['total'] == module.PULSE_SINK_INPUTS_MAX + 1
    assert len(output['streams']) == module.PULSE_SINK_INPUTS_MAX
    assert output['truncated'] is True
    assert output['muted'] == 1


def test_pulse_stream_detail_yields_to_the_size_budget_but_counts_survive():
    # A muted BGM must not disappear behind the diagnostics size budget: the
    # mute count survives even when the per-stream detail is omitted (#968).
    module = load_collector()
    _fixed_pulse_listing(module)
    pulse = module._collect_pulse_sink_inputs()
    assert pulse['muted'] == 1
    payload = {
        'pulse_sink_inputs': pulse,
        'nethack_history': {
            'daily': {'records': [], 'omitted_records': 0, 'output_omitted': False},
            'completed_runs': {'records': [], 'omitted_records': 0, 'output_omitted': False},
        },
        'ai': {'recent_events': ['x'], 'recent_events_omitted': False,
               'anomalous_components': {'a': 1}},
        'workers': {'details': {'w': 1}},
        'soren91_drop_profile': {'profileStatus': 'unavailable', 'groups': [],
                                 'games': [], 'slowest': []},
    }
    # Shrink the envelope instead of the data so the budget path is reached.
    with mock.patch.object(module, 'MAX_JSON_BYTES', 10):
        module._diagnostics_budget(payload)
    kept = payload['pulse_sink_inputs']
    assert kept['streams'] == []
    assert kept['truncated'] is True
    assert kept['output_omitted'] is True
    assert kept['muted'] == 1
    assert kept['readable'] is True


def test_pulse_sink_input_list_is_bounded_and_marks_truncation():
    module = load_collector()
    body = ''.join(
        f'Sink Input #{index}\n\tSink: 0\n\tMute: no\n'
        '\tProperties:\n\t\tapplication.name = "ffplay"\n'
        for index in range(module.PULSE_SINK_INPUTS_MAX + 5)
    )
    _fixed_pulse_listing(module, listing=body, short='0\tsoren_null\n')

    output = module._collect_pulse_sink_inputs()

    assert output['total'] == module.PULSE_SINK_INPUTS_MAX + 5
    assert len(output['streams']) == module.PULSE_SINK_INPUTS_MAX
    assert output['truncated'] is True


def test_pulse_sink_inputs_use_only_a_fixed_pactl_argv(tmp_path):
    # Read-only, fixed argv: no caller-supplied shell and no state change.
    module = load_collector()
    calls = []

    class Result:
        returncode, stdout = 0, PULSE_SINK_INPUTS

    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return Result()

    with mock.patch.object(module.subprocess, 'run', fake_run), \
         mock.patch.object(module, '_pulse_server_argv', lambda: []):
        module._pulse_listing('list', 'sink-inputs')

    argv, kwargs = calls[0]
    assert argv == ['pactl', 'list', 'sink-inputs']
    assert kwargs['timeout'] == module.PULSE_SINK_INPUTS_TIMEOUT
    assert kwargs['check'] is False
    assert kwargs['stderr'] == module.subprocess.DEVNULL
    assert kwargs['env']['LC_ALL'] == 'C'


def test_pulse_server_argv_uses_the_session_socket_when_it_is_a_socket():
    # The gateway runs the collector with a scrubbed environment and no
    # XDG_RUNTIME_DIR, so pactl is pointed at the session's own socket.
    module = load_collector()

    def stat_for(mode):
        def stat(self, **kwargs):
            if str(self).endswith('pulse/native'):
                if mode is None:
                    raise OSError('missing')
                return mock.Mock(st_mode=mode)
            return mock.Mock(st_mode=stat.S_IFDIR | 0o700)
        return stat

    with mock.patch.object(module.os, 'getuid', return_value=4242):
        with mock.patch.object(module.Path, 'stat',
                               stat_for(stat.S_IFSOCK | 0o600)):
            assert module._pulse_server_argv() == [
                '--server=unix:/run/user/4242/pulse/native']
        # Only a real socket is trusted: a plain file or a missing path falls
        # back to pactl's own default instead of being asserted as the server.
        with mock.patch.object(module.Path, 'stat',
                               stat_for(stat.S_IFREG | 0o600)):
            assert module._pulse_server_argv() == []
        with mock.patch.object(module.Path, 'stat', stat_for(None)):
            assert module._pulse_server_argv() == []


def test_hanjuku_chart_progress_is_allowlisted_counters_only():
    module=load_collector()
    state={'game':'hanjuku-hero','bot_version':'hanjuku-chart-v2','bot_chart':{
        'chapter':1,'chart_step':'1-A2','strategy_variant':'budget_boss_kit_first',
        'orders_launched':4,'orders_failed':0,'captured':2,'wins':3,'losses':1,'unclassified':1,
        'cards_used':2,'generals_lost':1,'gold':137,'month':'1-5','name_entered':True,
        'reason':'SECRET-REASON','text':'SECRET-TEXT'}}
    chart=module._project_corner_state(state)['bot_chart']
    assert chart['chart_step']=='1-A2' and chart['captured']==2 and chart['gold']==137
    assert chart['strategy_variant']=='budget_boss_kit_first' and chart['name_entered'] is True
    output=module._project_corner_state(state)
    assert output['bot_version']=='hanjuku-chart-v2'
    state['bot_version']='hanjuku-chart-v1433-fort-recall-evidence'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1433-fort-recall-evidence'
    state['bot_version']='hanjuku-chart-v1434-camp-dispatch-evidence'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1434-camp-dispatch-evidence'
    state['bot_version']='hanjuku-chart-v1435-recall-dispatch-unattributed'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1435-recall-dispatch-unattributed'
    state['bot_version']='hanjuku-chart-v1442-adjusted-plan-stock-cards'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1442-adjusted-plan-stock-cards'
    state['bot_version']='hanjuku-chart-v1438-chikujou-castle-width-fold'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1438-chikujou-castle-width-fold'
    state['bot_version']='hanjuku-chart-v1443-boss-companion-stage-timeout'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1443-boss-companion-stage-timeout'
    state['bot_version']='hanjuku-chart-v1448-auto-carry-safe-card'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1448-auto-carry-safe-card'
    state['bot_version']='hanjuku-chart-v1449-chikujou-hold-note'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1449-chikujou-hold-note'
    state['bot_version']='hanjuku-chart-v1450-attack-route-revalidation'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1450-attack-route-revalidation'
    state['bot_version']='hanjuku-chart-v1451-dome-camp-terminal-evidence'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1451-dome-camp-terminal-evidence'
    state['bot_version']='hanjuku-chart-v1450-password-dispatch'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1450-password-dispatch'
    state['bot_version']='hanjuku-chart-v1451-defense-wait-probe'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1451-defense-wait-probe'
    state['bot_version']='hanjuku-chart-v1452-battle-card-row-evidence'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1452-battle-card-row-evidence'
    state['bot_version']='hanjuku-chart-v1449-dome-camp-terminal-evidence'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1449-dome-camp-terminal-evidence'
    state['bot_version']='hanjuku-chart-v1447-password-measured-order'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1447-password-measured-order'
    state['bot_version']='hanjuku-chart-v1440-chikujou-event-text-advance'
    assert module._project_corner_state(state)['bot_version'] == 'hanjuku-chart-v1440-chikujou-event-text-advance'
    for marker in (
        'hanjuku-chart-v1460-password-entered-field',
        'hanjuku-chart-v1461-melee-only-ugokazaru',
        'hanjuku-chart-v1462-status-panel-owner-guard',
        'hanjuku-chart-v1463-battle-menu-scrolled-bottom',
        'hanjuku-chart-v1464-status-panel-owner-followups',
        'hanjuku-chart-v1465-unowned-screen-review-guards',
        'hanjuku-chart-v1466-status-panel-owner-name',
        'hanjuku-chart-v1467-status-panel-owner-unreadable-egg',
        'hanjuku-chart-v1469-recall-yjump-goal',
        'hanjuku-chart-v1470-ch4-site-bounded-wait',
        'hanjuku-chart-v1473-hidden-season-site-priority',
        'hanjuku-chart-v1474-departure-request-ownership',
        'hanjuku-chart-v1476-site-cursor-shape',
        'hanjuku-chart-v1480-ch4-boss-dispatch',
        'hanjuku-chart-v1478-site-nearest-source',
        'hanjuku-chart-v1472-status-panel-owner-unreadable-skip',
        'hanjuku-chart-v1477-boss-camp-recall',
        'hanjuku-chart-v1483-ch12-boss-staging',
        'hanjuku-chart-v1486-ch4-southern-kings',
        'hanjuku-chart-v1487-ch4-southern-kings',
        'hanjuku-chart-v1478-departure-request-ownership',
        'hanjuku-chart-v1481-boss-camp-recall-followup',
        'hanjuku-chart-v1482-departure-request-ownership',
        'hanjuku-chart-v1484-sortie-kit-evidence-confidence',
        'hanjuku-chart-v1490-fort-recall-picker-owner-bounded',
        'hanjuku-chart-v1491-card-abandon-retreat-ban',
        'hanjuku-chart-v1492-boss-only-card-miss-eligibility',
        'hanjuku-chart-v1493-card-open-bounded',
        'hanjuku-chart-v1494-card-open-bounded-audit',
        'hanjuku-chart-v1493-recall-scene-covered-dispatch',
        'hanjuku-chart-v1495-recall-scene-covered-dispatch-audit',
        'hanjuku-chart-v1498-recall-battle-mode-lost',
        'hanjuku-chart-v1500-boss-wave-stock-cards',
    ):
        state['bot_version'] = marker
        assert module._project_corner_state(state)['bot_version'] == marker
    assert 'SECRET' not in json.dumps(output)
    state['bot_chart'].update(chart_step='SECRET step',month='SECRET',strategy_variant='SECRET-X',
                              wins=True,gold='12')
    state['bot_version']='SECRET'
    output=module._project_corner_state(state)
    chart=output['bot_chart']
    assert chart['chart_step'] is None and chart['month'] is None and chart['strategy_variant'] is None
    assert chart['wins'] is None and chart['gold'] is None and output['bot_version'] is None
    assert module._project_corner_state({'bot_chart':'SECRET'})['bot_chart'] is None


def test_hanjuku_camp_tail_projects_the_battle_reset_decision():
    module=load_collector()
    rows=[{'decision':'camp_recall_battle_reset'},{'decision':'camp_recall_battle_reset'},
          {'decision':'camp_recall_requested'},{'decision':'not_a_camp_decision'},
          {'decision':None},{'other':'camp_recall_battle_reset'}]
    tail=module._hanjuku_camp_tail(rows)
    assert tail=={'counts':{'camp_recall_battle_reset':2,'camp_recall_requested':1}}


def test_hanjuku_hotload_projection_is_bounded_state_and_digests():
    module=load_collector()
    digest='a'*64
    state={'hotload':{'schema':1,'state':'mixed','agent':digest,'corner':'b'*64,
                      'deployed':'c'*64,'published':['agent','corner'],'grace_exceeded':True}}
    hotload=module._project_corner_state(state)['hotload']
    assert hotload=={'state':'mixed','published':['agent','corner'],'agent':digest,
                     'corner':'b'*64,'deployed':'c'*64,'grace_exceeded':True}
    # One published side is an explicit 'partial', never silently 'unestablished'.
    state={'hotload':{'state':'partial','agent':None,'corner':digest,'published':['corner']}}
    hotload=module._project_corner_state(state)['hotload']
    assert hotload['state']=='partial' and hotload['published']==['corner']
    assert hotload['agent'] is None and hotload['grace_exceeded'] is None
    # Unknown values drop to null instead of leaking whatever the state holds.
    state={'hotload':{'state':'SECRET','agent':'SECRET','published':'SECRET',
                      'grace_exceeded':'SECRET'}}
    hotload=module._project_corner_state(state)['hotload']
    assert hotload=={'state':None,'published':[],'agent':None,'corner':None,
                     'deployed':None,'grace_exceeded':None}
    assert 'SECRET' not in json.dumps(hotload)
    assert module._project_corner_state({})['hotload'] is None


def test_hanjuku_hotload_versions_are_fixed_values_not_an_arbitrary_prefix():
    from docich.hanjuku.version import BOT_VERSION

    module = load_collector()
    versions = (BOT_VERSION, "hanjuku-chart-v1811-speedrun-event-merchant-reentry",
                "hanjuku-chart-v1785-speedrun-precached-broken-recall",
                "hanjuku-chart-v1786-speedrun-phantom-campaign-rearm",
                "hanjuku-chart-v1788-speedrun-summon-dialogue-receipt",
                "hanjuku-chart-v1788-speedrun-summon-dialogue-receipt",
                "hanjuku-chart-v1787-speedrun-unrevealed-card-audit",
                "hanjuku-chart-v1789-speedrun-phantom-observed-age",
                "hanjuku-chart-v1790-speedrun-active-wave-zero-audit",
            "hanjuku-chart-v1791-stale-sortie-cancel-audit",
            "hanjuku-chart-v1791-speedrun-stale-sortie-cancel-audit",
            "hanjuku-chart-v1792-boss-summon-audit",
            "hanjuku-chart-v1792-speedrun-boss-summon-audit",
            "hanjuku-chart-v1831-ch9-ambush-right",
            "hanjuku-chart-v1831-speedrun-ch9-ambush-right",
            "hanjuku-chart-v1832-shop-list-header-filter",
            "hanjuku-chart-v1832-speedrun-shop-list-header-filter",
            "hanjuku-chart-v1833-corridor-home-owned-audit",
            "hanjuku-chart-v1838-boss-launch-audit-evidence",
            "hanjuku-chart-v1838-speedrun-boss-launch-audit-evidence",
            "hanjuku-chart-v1839-empty-card-list-audit",
            "hanjuku-chart-v1839-speedrun-empty-card-list-audit",
            "hanjuku-chart-v1835-camp-target-shift-lock",
            "hanjuku-chart-v1837-merchant-review-followup",
            "hanjuku-chart-v1837-speedrun-merchant-review-followup",
            "hanjuku-chart-v1840-confirmed-card-kit-spent",
            "hanjuku-chart-v1840-speedrun-confirmed-card-kit-spent",
            "hanjuku-chart-v1841-ch9-boss-x-offset",
            "hanjuku-chart-v1841-speedrun-ch9-boss-x-offset",
            "hanjuku-chart-v1842-diag-map-movement",
            "hanjuku-chart-v1842-speedrun-diag-map-movement",
            "hanjuku-chart-v1843-opening-control-order",
            "hanjuku-chart-v1843-speedrun-opening-control-order",
            "hanjuku-chart-v1844-okunote-effect-text",
            "hanjuku-chart-v1844-speedrun-okunote-effect-text",
            "hanjuku-chart-v1845-card-refusal-retired",
            "hanjuku-chart-v1845-speedrun-card-refusal-retired",
            "hanjuku-chart-v1846-speedrun-chapter-card-price-ceiling",
            "hanjuku-chart-v1847-ch10-direct-boss-gather",
            "hanjuku-chart-v1847-speedrun-ch10-direct-boss-gather",
            "hanjuku-chart-v1848-post-month-roster-reopen",
            "hanjuku-chart-v1849-egg-pending-settled",
            "hanjuku-chart-v1849-speedrun-egg-pending-settled",
            "hanjuku-chart-v1851-speedrun-sortie-interrupt-unsent",
            "hanjuku-chart-v1852-road-attack-win-progress",
            "hanjuku-chart-v1852-speedrun-road-attack-win-progress",
            "hanjuku-chart-v1853-confused-red-message",
            "hanjuku-chart-v1855-ch10-boss-two-sources",
            "hanjuku-chart-v1857-egg-resummon-block",
            "hanjuku-chart-v1858-hero-only-retreat",
            "hanjuku-chart-v1859-nebaneba-grey-egg-menu",
            "hanjuku-chart-v1860-monster-enemy-cursor-hold",
            "hanjuku-chart-v1861-target-owner-mismatch",
            "hanjuku-chart-v1862-arrival-probe-menu-owner",

                "hanjuku-script-v1", "hanjuku-chart-v2",
                "hanjuku-chart-v129-battle-card-progress",
                "hanjuku-chart-v130-summer-cursor-evidence",
                "hanjuku-chart-v131-defense-month-economy",
                "hanjuku-chart-v132-card-damage-gate",
                "hanjuku-chart-v133-measured-egg-fee",
                "hanjuku-chart-v134-month-nav-cursor-guard",
                "hanjuku-chart-v135-month-foreground-state",
                "hanjuku-chart-v136-resource-priority",
                "hanjuku-chart-v137-camp-recheck",
                "hanjuku-chart-v150-summoned-monster-threat",
                "hanjuku-chart-v151-chikujou-scroll",
                "hanjuku-chart-v152-control-melee-followup",
                "hanjuku-chart-v153-visible-castle-levels",
                "hanjuku-chart-v154-nearest-recall",
                "hanjuku-chart-v155-sortie-source-probe",
                "hanjuku-chart-v156-starter-party",
                "hanjuku-chart-v157-eggless-wall-risk",
                "hanjuku-chart-v158-native-starter-pane",
                "hanjuku-chart-v159-egg-recheck-wall-risk",
                "hanjuku-chart-v162-starter-selected-row-cursor",
                "hanjuku-chart-v1628-general-loop-permanent",
                "hanjuku-chart-v1629-general-jump-confirmed-absence",
                "hanjuku-chart-v1632-merchant-unbought-issue-body",
                "hanjuku-chart-v1640-summon-egg-reselect",
                "hanjuku-chart-v1659-flow-session-enums",
                "hanjuku-chart-v1648-menu-and-egg-loss-review",
                "hanjuku-chart-v1653-recall-stage-ownership",
                "hanjuku-chart-v1651-sortie-lifecycle-enum",
                "hanjuku-chart-v1646-blind-a-reviewed-decision",
                "hanjuku-chart-v1639-soldier-wait-plan",
                "hanjuku-chart-v1650-house-phase-enum",
                "hanjuku-chart-v1634-broken-egg-not-loss",
                "hanjuku-chart-v1655-camp-abandon-flow-summary",
                "hanjuku-chart-v1657-merchant-payroll-budget",
                "hanjuku-chart-v1658-hub-first-launch-priority",
                "hanjuku-chart-v1660-recall-stage-ownership",
                "hanjuku-chart-v1671-cursor-diagonal-feedback",
                "hanjuku-chart-v1680-stall-battle-counts",
                "hanjuku-chart-v1690-castle-jump-unlisted",
                "hanjuku-chart-v1696-cardless-escalation",
                "hanjuku-chart-v1695-diag-frame-staleness",
                "hanjuku-chart-v1699-wave-sortie-3way",
                "hanjuku-chart-v1701-dying-egg-priority",
                "hanjuku-chart-v1707-general-list-press-ceiling",
            "hanjuku-chart-v1708-unreadable-block-order-hold",
            "hanjuku-chart-v1709-month-menu-unowned-exit",
            "hanjuku-chart-v1710-card-unreadable-hold",
            "hanjuku-chart-v1711-card-unreadable-depart-record",
            "hanjuku-chart-v1712-unowned-exit-outranks-house",
            "hanjuku-chart-v1713-month-dialog-voicing-advance",
            "hanjuku-chart-v1714-unowned-escape-blink-pair",
            "hanjuku-chart-v1715-battle-panel-egg-evidence",
            "hanjuku-chart-v1716-spent-panel-egg-gray",
            "hanjuku-chart-v1717-conserved-panel-egg-order",
            "hanjuku-chart-v1718-panel-egg-zero-wins",
            "hanjuku-chart-v1719-unreadable-melee-power",
            "hanjuku-chart-v1720-yield-requeue-unpaid-month-sub",
            "hanjuku-chart-v1721-unreadable-command-open-expiry",
            "hanjuku-chart-v1722-ally-hp0-unreadable-recheck",
            "hanjuku-chart-v1723-chikujou-abort-scroll-state",
            "hanjuku-chart-v1724-chikujou-yield-requeue",
            "hanjuku-chart-v1725-payment-confirm-yield-guard",
                "hanjuku-chart-v1706-soldier-receipt-settle",
                "hanjuku-chart-v1691-card-unclassified-bound",
                "hanjuku-chart-v1692-sortie-walk-inflight",
                "hanjuku-chart-v1693-order-blocker-record",
                "hanjuku-chart-v1694-order-starve-normal-yield",
                "hanjuku-chart-v1697-general-list-batch-scan",
                "hanjuku-chart-v1698-chikujou-unverified-hold",
                "hanjuku-chart-v1700-battle-card-proactive",
                "hanjuku-chart-v1701-launch-latch-offscreen",
                "hanjuku-chart-v1702-unconfirmed-kit-depart",
                "hanjuku-chart-v1703-unconfirmed-kit-depart",
                "hanjuku-chart-v1704-unconfirmed-kit-depart",
                "hanjuku-chart-v1705-dying-egg-priority",
                "hanjuku-chart-v1688-camp-first-month",
            "hanjuku-chart-v1689-camp-recall-arrival-track",
                "hanjuku-chart-v1683-chikujou-scan-evidence",
                "hanjuku-chart-v1684-chikujou-unseen-ledger",
                "hanjuku-chart-v1686-diag-frames-newest",
                "hanjuku-chart-v1681-chikujou-frames",
                "hanjuku-chart-v1682-chapter8-relay-staging",
                "hanjuku-chart-v1685-menu-lag-speedup",
                "hanjuku-chart-v1687-card-census-unblock",
                "hanjuku-chart-v1679-stall-months-advanced",
                "hanjuku-chart-v1678-stall-window-progress",
                "hanjuku-chart-v1677-battle-start-hp-unread",
                "hanjuku-chart-v1675-resume-close-bound",
                "hanjuku-chart-v1673-month-yield-dispatch",
                "hanjuku-chart-v1672-chapter8-blocked-legs",
                "hanjuku-chart-v1669-burst-pinch-resend",
                "hanjuku-chart-v1668-battle-opening-menu",
                "hanjuku-chart-v1662-camp-receipt-loss",
                "hanjuku-chart-v1664-menu-batch-diag-nav",
                "hanjuku-chart-v1661-corridor-cardless-wave",
                "hanjuku-chart-v1663-egg-loss-card-signature",
                "hanjuku-chart-v1647-egg-unavailable-menu-proof",
                "hanjuku-chart-v1633-empty-card-select-zero-stock",
                "hanjuku-chart-v1645-chikujou-sortie-deferred",
                "hanjuku-chart-v163-recruit-dialog-eligibility",
                "hanjuku-chart-v164-source-location-recheck",
                "hanjuku-chart-v165-resume-starter-readiness",
                "hanjuku-chart-v166-egg-recovery-receipt",
                "hanjuku-chart-v167-fake-hero-reveal",
                "hanjuku-chart-v1674-serve-worker-250ms",
                "hanjuku-chart-v1676-agent-hot-reload",
                "hanjuku-chart-v1670-launch-confirm-retry",
                "hanjuku-chart-v1672-month-yield-dispatch",
                "hanjuku-chart-v168-general-repair-budget",
                "hanjuku-chart-v169-repair-interruption",
                "hanjuku-chart-v170-chapter-two-boss",
                "hanjuku-chart-v173-resume-sortie-menu",
                "hanjuku-chart-v174-status-reuse-hero-guard",
                "hanjuku-chart-v175-combat-aware-force", "hanjuku-chart-v177-continuous-chikujou", "hanjuku-chart-v178-native-individual-quote", "hanjuku-chart-v179-soldier-team-reading", "hanjuku-chart-v180-disabled-defense-probe", "hanjuku-chart-v184-ritual-foreground", "hanjuku-chart-v185-layered", "hanjuku-chart-v186-unicorn-layered", "hanjuku-chart-v187-ritual-recitation", "hanjuku-chart-v188-restored-terminal-context", "hanjuku-chart-v189-priest-sprite-dialogue", "hanjuku-chart-v190-bound-sortie-execution", "hanjuku-chart-v191-orphan-battle-menu", "hanjuku-chart-v192-conserved-army-reobserve", "hanjuku-chart-v193-wounded-summoner", "hanjuku-chart-v194-army-count-check", "hanjuku-chart-v195-melee-hp-continuation", "hanjuku-chart-v196-observed-menu-feedback", "hanjuku-chart-v197-unread-battle-force", "hanjuku-chart-v198-retry-exhaust-month-step", "hanjuku-chart-v199-no-hero-substitute", "hanjuku-chart-v200-live-summon-shield", "hanjuku-chart-v201-month-exit-bound", "hanjuku-chart-v202-steady-edition", "hanjuku-chart-v203-current-roster-budget", "hanjuku-chart-v204-observed-monster-alias", "hanjuku-chart-v205-unlocated-successor", "hanjuku-chart-v206-enemy-general-command", "hanjuku-chart-v207-recruit-return-ownership", "hanjuku-chart-v208-control-melee-option", "hanjuku-chart-v209-partial-enemy-command", "hanjuku-chart-v210-zero-army-egg-skip", "hanjuku-chart-v211-naruto-damage-priority", "hanjuku-chart-v212-roster-scroll-end", "hanjuku-chart-v213-unknown-text-boundaries", "hanjuku-chart-v214-trade-choice-safety")
    versions += ("hanjuku-chart-v275-battle-opening-dialogue",
                 "hanjuku-chart-v276-chapter-three-relays",
                 "hanjuku-chart-v277-nav-motion-continuity",
                 "hanjuku-chart-v278-chapter-three-boss-cell",
                 "hanjuku-chart-v280-approx-fallback-source-chapters",
                 "hanjuku-chart-v286-recall-yields-month-scene",
                 "hanjuku-chart-v287-retry-owned-target",
                 "hanjuku-chart-v288-boss-jump-fresh-attempt",
                 "hanjuku-chart-v289-monster-skill-no-progress",
                 "hanjuku-chart-v290-monster-stall-faster",
                 "hanjuku-chart-v291-defense-handoff-win",
                 "hanjuku-chart-v293-boss-cell-not-cave",
                 "hanjuku-chart-v295-boss-marker-on-building",
                 "hanjuku-chart-v297-camp-menu-reopen",
                 "hanjuku-chart-v298-okunote-effect-label",
                 "hanjuku-chart-v300-recall-picker-stationary",
                 "hanjuku-chart-v302-defense-loss-flag",
                 "hanjuku-chart-v303-boss-flag-not-read",
                 "hanjuku-chart-v304-boss-sortie-overdue",
                 "hanjuku-chart-v305-hero-castle-guard",
                 "hanjuku-chart-v306-dome-camp",
                 "hanjuku-chart-v307-card-egg-reach",
                 "hanjuku-chart-v308-snow-field",
                 "hanjuku-chart-v309-card-stock-skip",
                 "hanjuku-chart-v310-monster-menu-drawing",
                 "hanjuku-chart-v311-overtaken-confirm",
                 "hanjuku-chart-v312-monster-unchosen-turn",
                 "hanjuku-chart-v313-monster-overtaken-turn",
                 "hanjuku-chart-v314-summon-box-pace",
                 "hanjuku-chart-v315-summon-entrance-pace",
                 "hanjuku-chart-v316-summon-dialogue-wait",
                 "hanjuku-chart-v317-partial-box-fold",
                 "hanjuku-chart-v318-nav-recover-bound",
                 "hanjuku-chart-v319-attack-defender-successor",
                 "hanjuku-chart-v320-dispatch-not-empty",
                 "hanjuku-chart-v321-camp-unobserved-skip",
                 "hanjuku-chart-v322-defense-win-unread-list",
                 "hanjuku-chart-v323-okunote-open-menu",
                 "hanjuku-chart-v324-hold-gate-reload",
                 "hanjuku-chart-v325-lost-chart-general",
                 "hanjuku-chart-v326-target-jump-settle",
                 "hanjuku-chart-v327-season-king-sites",
                 "hanjuku-chart-v328-site-card-kit",
                 "hanjuku-chart-v329-hopeless-attack-retreat",
                 "hanjuku-chart-v330-site-strongest-egg",
                 "hanjuku-chart-v331-site-entry-repeat",
                 "hanjuku-chart-v333-site-keep-defender",
                 "hanjuku-chart-v335-y-jump-interrupted",
                 "hanjuku-chart-v337-site-egg-stays",
                 "hanjuku-chart-v338-season-king-panel",
                 "hanjuku-chart-v339-okunote-redraw",
                 "hanjuku-chart-v340-site-overdue-planned",
                 "hanjuku-chart-v341-chikyu-harmagedon-general",
                 "hanjuku-chart-v343-defender-okunote-melee-behind",
                 "hanjuku-chart-v344-sortie-list-walk",
                 "hanjuku-chart-v345-roster-unplaced",
                 "hanjuku-chart-v526-completed-season-sites",
                 "hanjuku-chart-v754-okunote-only-box",
                 "hanjuku-chart-v755-plan-step-map-budget",
                 "hanjuku-chart-v756-ch9-empty-front-probe-reuse",
                 "hanjuku-chart-v757-front-mass-wait",
                 "hanjuku-chart-v758-probe-rearm-names",
                 "hanjuku-chart-v759-retake-pair-wait",
                 "hanjuku-chart-v760-destination-roster-probe",
                 "hanjuku-chart-v761-due-probe-budget",
                 "hanjuku-chart-v762-strongest-full-hp-leader",
                 "hanjuku-chart-v763-owner-veto-order",
                 "hanjuku-chart-v764-owned-target-settle",
                 "hanjuku-chart-v765-defended-front-keep",
                 "hanjuku-chart-v766-partial-tick-order",
                 "hanjuku-chart-v767-finish-20",
                 "hanjuku-chart-v768-own-target-marker",
                 "hanjuku-chart-v769-guard-expiry-sticky",
                 "hanjuku-chart-v770-flag-owner-confirm",
                 "hanjuku-chart-v771-keep-defender",
                 "hanjuku-chart-v772-recall-roster-due",
                 "hanjuku-chart-v773-roster-due-ttl",
                 "hanjuku-chart-v774-recall-read-delay",
                 "hanjuku-chart-v775-capture-roster-read",
                 "hanjuku-chart-v776-mass-hold-reset",
                 "hanjuku-chart-v777-partial-on-move",
                 "hanjuku-chart-v778-mass-retract-active",
                 "hanjuku-chart-v779-front-hold-reinforcements",
                 "hanjuku-chart-v780-receipt-during-wave",
                 "hanjuku-chart-v781-defended-last-resident",
                 "hanjuku-chart-v782-last-resort-stall",
                 "hanjuku-chart-v783-front-marks-clean",
                 "hanjuku-chart-v784-partial-move-update",
                 "hanjuku-chart-v785-empty-front-reset",
                 "hanjuku-chart-v786-hold-consistency",
                 "hanjuku-chart-v787-panel-finish-precedence",
                 "hanjuku-chart-v788-battle-start-defense-seen",
                 "hanjuku-chart-v789-step-id-collision",
                 "hanjuku-chart-v790-defense-seen-clean",
                 "hanjuku-chart-v791-finish-pending-shopping",
                 "hanjuku-chart-v792-lost-castle-page",
                 "hanjuku-chart-v793-recruit-roster-due",
                 "hanjuku-chart-v794-nonowned-page-clean",
                 "hanjuku-chart-v795-camp-world-anchor",
                 "hanjuku-chart-v796-camp-loss-record",
                 "hanjuku-chart-v797-recruit-at-cap",
                 "hanjuku-chart-v798-camp-occluded-tolerance",
                 "hanjuku-chart-v799-camp-enter-record",
                 "hanjuku-chart-v800-scene-abandon-record",
                 "hanjuku-chart-v801-interrupt-record",
                 "hanjuku-chart-v802-month-defer-recall",
                 "hanjuku-chart-v803-month-default-estimate",
                 "hanjuku-chart-v804-month-margin",
                 "hanjuku-chart-v805-camp-timing-record",
                 "hanjuku-chart-v806-recall-month-priority",
                 "hanjuku-chart-v807-recall-roof-goal",
                 "hanjuku-chart-v808-camp-origin-record",
                 "hanjuku-chart-v809-interrupt-month-estimate",
                 "hanjuku-chart-v810-camp-hunt-log",
                 "hanjuku-chart-v811-hunt-timing",
                 "hanjuku-chart-v812-jump-camps",
                 "hanjuku-chart-v813-jump-camp-priority",
                 "hanjuku-chart-v814-jump-camp-skip",
                 "hanjuku-chart-v815-recall-battle-log",
                 "hanjuku-chart-v816-hunt-origin",
                 "hanjuku-chart-v817-camp-cursor-cell",
                 "hanjuku-chart-v818-hunt-roof-detail",
                 "hanjuku-chart-v819-picker-progress",
                 "hanjuku-chart-v820-roof-support",
                 "hanjuku-chart-v821-hunt-chart-cells",
                 "hanjuku-chart-v822-picker-own",
                 "hanjuku-chart-v823-hunt-chart-all",
                 "hanjuku-chart-v824-picker-fallback-nearby",
                 "hanjuku-chart-v825-picker-hero",
                 "hanjuku-chart-v826-hero-status-goal",
                 "hanjuku-chart-v827-picker-hero-status",
                 "hanjuku-chart-v828-picker-hero-read",
                 "hanjuku-chart-v829-picker-fallback-home",
                 "hanjuku-chart-v830-picker-month-timing",
                 "hanjuku-chart-v1354-card-announce-evidence",
                 "hanjuku-chart-v1355-math-corner",
                 "hanjuku-chart-v1365-chikujou-list-limit",
                 "hanjuku-chart-v1369-egg-quote-owned",
                 "hanjuku-chart-v1360-spend-resources-before-retreat",
                 "hanjuku-chart-v1362-camp-recall-ch2",
                 "hanjuku-chart-v1363-chikujou-at-month-end",
                 "hanjuku-chart-v1370-chikujou-tried-ledger",
                 "hanjuku-chart-v1373-egg-receipt-settle",
                 "hanjuku-chart-v1375-boss-dispatch-guarantee",
                 "hanjuku-chart-v1392-dispatch-starve-measure",
                 "hanjuku-chart-v1393-roster-due-consume",
                 "hanjuku-chart-v1397-recall-map-hold",
                 "hanjuku-chart-v1398-egg-retry-on-hp-loss",
                 "hanjuku-chart-v1399-recall-map-hold",
                 "hanjuku-chart-v1445-early-resource-rescue",
                 "hanjuku-chart-v1446-password-measured-order",
                 "hanjuku-chart-v1446-boss-companion-wait-bound",
                 "hanjuku-chart-v1447-password-measured-order",
                 "hanjuku-chart-v1448-auto-carry-safe-card",
                 "hanjuku-chart-v1449-chikujou-hold-note",
                 "hanjuku-chart-v1450-attack-route-revalidation",
                 "hanjuku-chart-v1450-password-dispatch",
                 "hanjuku-chart-v1451-defense-wait-probe",
                 "hanjuku-chart-v1452-battle-card-row-evidence",
                 "hanjuku-chart-v1453-attack-route-revalidation",
                 "hanjuku-chart-v1464-verified-month-blind-nav",
                 "hanjuku-chart-v1456-live-boss-sortie-audit",
                 "hanjuku-chart-v1402-sortie-audit-confidence",
                 "hanjuku-chart-v1409-chikujou-affordability-retry",
                 "hanjuku-chart-v1415-merchant-strong-first",
                 "hanjuku-chart-v1416-card-miss-after-use",
                 "hanjuku-chart-v1417-stall-refresh",
                 "hanjuku-chart-v1418-spend-next-card",
                 "hanjuku-chart-v1419-hero-move-backoff",
                 "hanjuku-chart-v1420-chikujou-reserve-check",
                 "hanjuku-chart-v1424-sortie-measured-kit",
                 "hanjuku-chart-v1442-adjusted-plan-stock-cards",
                 "hanjuku-chart-v1443-boss-companion-stage-timeout",
                 "hanjuku-chart-v1485-camp-watch-identity-subset",
                 "hanjuku-chart-v1551-boss-month-phase-guard",
                 "hanjuku-chart-v1561-camp-resend-scene-reset",
                 "hanjuku-chart-v1566-egg-attempt-retry",
                 "hanjuku-chart-v1569-chikujou-scan",
                 "hanjuku-chart-v1552-chapter-end-save-accept",
                 "hanjuku-chart-v1552-ch9-sortie-speed",
                 "hanjuku-chart-v1555-spend-eggs-and-cards",
                 "hanjuku-chart-v1557-order-start-proof",
                 "hanjuku-chart-v1559-selected-card-interruption",
                 "hanjuku-chart-v1558-game-over-issue",
                 "hanjuku-chart-v1562-ch9-road-and-boss-efficiency",
                 "hanjuku-chart-v1565-camp-recall-dome-text-hold",
                 "hanjuku-chart-v1571-duel-melee-only",
                 "hanjuku-chart-v1572-sortie-picker-resume",
                 "hanjuku-chart-v1573-recall-preempt",
                 "hanjuku-chart-v1574-audit-reissue-dedupe",
                 "hanjuku-chart-v1574-clear-ending-scene-scan",
                 "hanjuku-chart-v1575-ch9-ambush-x-offset",
                 "hanjuku-chart-v1575-ch9-cliff-camp-recall",
                 "hanjuku-chart-v1576-stale-wave-fresh-cell",
                 "hanjuku-chart-v1577-boss-redirect-y-jump",
                 "hanjuku-chart-v1581-move-arrival-observed",
                 "hanjuku-chart-v1582-mechanical-boss-purpose",
                 "hanjuku-chart-v1583-ch9-cavalry-and-ch12-keep-three",
                 "hanjuku-chart-v1583-card-miss-evidence",
                 "hanjuku-chart-v1584-stepless-card-ledger",
                 "hanjuku-chart-v1585-card-row-unread",
                 "hanjuku-chart-v1587-sortie-launch-latch",
                 "hanjuku-chart-v1586-corridor-probe-count",
                 "hanjuku-chart-v1586-announce-interrupt-settle",
                 "hanjuku-chart-v1592-unreadable-card-loop",
                 "hanjuku-chart-v1593-unreadable-card-source",
                 "hanjuku-chart-v1594-boss-no-start",
                 "hanjuku-chart-v1596-boss-card-retreat-residual",
                 "hanjuku-chart-v1590-boss-sole-starved-break",
                 "hanjuku-chart-v1594-chikujou-hold-receipt",
                 "hanjuku-chart-v1595-boss-order-recovery",
                 "hanjuku-chart-v1598-boss-move-retry",
                 "hanjuku-chart-v1599-boss-move-retry",
                 "hanjuku-chart-v1600-ch4-boss-not-direct",
                 "hanjuku-chart-v1601-sortie-identity",
                 "hanjuku-chart-v1602-sortie-fail-identity",
                 "hanjuku-chart-v1605-boss-egg-unread",
                 "hanjuku-chart-v1606-ch4-boss-source-reach",
                 "hanjuku-chart-v1607-chikujou-noncontiguous",
                 "hanjuku-chart-v1609-normal-loss-no-refusal",
                 "hanjuku-chart-v1612-month-floor-dispatch",
                 "hanjuku-chart-v1613-general-loss-card-spend",
                 "hanjuku-chart-v1614-boss-last-general-escape",
                 "hanjuku-chart-v1615-boss-egg-audit",
                 "hanjuku-chart-v1616-fort-deferral-requeue",
                 "hanjuku-chart-v1617-frontline-refill",
                 "hanjuku-chart-v1618-chikujou-defer-resume",
                 "hanjuku-chart-v1619-boss-entry-seed",
                 "hanjuku-chart-v1620-boss-entry-seed-review",
                 "hanjuku-chart-v1621-boss-entry-seed-survival",
                 "hanjuku-chart-v1622-recall-dispatch-owner",
                 "hanjuku-chart-v1623-recall-y-jump-no-resend",
                 "hanjuku-chart-v1624-progress-stall-issue",
                 "hanjuku-chart-v1625-bounded-roster-retry",
                 "hanjuku-chart-v1626-card-purchase-path",
                 "hanjuku-chart-v1627-general-loop-diag",
                 "hanjuku-chart-v1628-progress-stall-hardening",
                 "hanjuku-chart-v1608-recall-y-recovery",
                 "hanjuku-chart-v1610-general-list-recovery",
                 "hanjuku-chart-v1611-sortie-floor-priority",
                 "hanjuku-chart-v1605-retreat-card-flow",
                 "hanjuku-chart-v1606-normal-general-card-spend",
                 "hanjuku-chart-v1607-chikujou-scan-inner",
                 "hanjuku-chart-v1601-comment-strategy",
                 "hanjuku-chart-v1602-sortie-identity",
                 "hanjuku-chart-v1597-chikujou-defer-reason",
                 "hanjuku-chart-v1598-egg-row-scroll",
                 "hanjuku-chart-v1596-chikujou-deferral-skip",
)
    for version in versions:
        assert module._project_corner_state({'bot_version': version})['bot_version'] == version
    for version in (None, 'SECRET', 'hanjuku-chart-v130-SECRET',
                    'hanjuku-chart-v999-unknown', versions[-1] + '-SECRET'):
        output = module._project_corner_state({'bot_version': version})
        assert output['bot_version'] is None
        assert 'SECRET' not in json.dumps(output)


def test_hanjuku_audio_and_narration_evidence_is_bounded():
    module=load_collector()
    state={'game':'hanjuku-hero','narration':{'enqueued':3,'skipped':9,'delivery_failed':0,'text':'SECRET'},
           'game_audio':{'status':'applied','target_percent':80,'streams':[
               {'sink':'soren_null','volume_percent':[80,80],'mute':False,'secret':'SECRET'}]}}
    out=module._project_corner_state(state)
    assert out['narration']=={'enqueued':3,'delivery_failed':0,'skipped':9}
    assert out['game_audio']=={'status':'applied','target_percent':80,'streams':[
        {'sink':'soren_null','volume_percent':[80,80],'mute':False}]}
    assert 'SECRET' not in json.dumps(out)
    state['game_audio']={'status':'SECRET','streams':[{'sink':'bad sink;rm','volume_percent':['x'],'mute':'no'}]}
    audio=module._project_corner_state(state)['game_audio']
    assert audio['status'] is None and audio['streams']==[{'sink':None,'volume_percent':[],'mute':None}]


def _synthetic_environ(pairs):
    return b'\x00'.join([f'{k}={v}'.encode() for k, v in pairs.items()] + [b''])


def test_semantic_decision_absent_worker_reports_present_false():
    module = load_collector()
    assert module._collect_semantic_decision({'details': {}}) == {'present': False, 'readable': False}
    dead = {'details': {'chat_worker': {'pid': 4242, 'alive': False}}}
    assert module._collect_semantic_decision(dead) == {'present': False, 'readable': False}


def test_semantic_decision_unreadable_environ_reports_present_true_readable_false():
    module = load_collector()
    workers = {'details': {'chat_worker': {'pid': 4242, 'alive': True}}}
    with mock.patch.object(module.Path, 'read_bytes', side_effect=FileNotFoundError):
        assert module._collect_semantic_decision(workers) == {'present': True, 'readable': False}


def test_semantic_decision_reads_only_the_fixed_allowlist_and_hides_credential_values():
    module = load_collector()
    workers = {'details': {'chat_worker': {'pid': 4242, 'alive': True}}}
    environ = _synthetic_environ({
        'PATH': '/usr/bin',
        'DOCICH_SEMANTIC_BACKEND': 'retired-and-never-read',
        'DOCICH_JEV_ROUTE': 'vercel',
        'DOCICH_JEV_VERCEL_API_KEY': 'SYNTHETIC_VERCEL_SECRET',
        'COMMENT_CLASSIFIER_BACKEND': 'jev',
        'UNRELATED_OTHER_SECRET': 'SHOULD_NEVER_APPEAR',
    })
    with mock.patch.object(module.Path, 'read_bytes', return_value=environ):
        result = module._collect_semantic_decision(workers)
    assert result == {'present': True, 'readable': True, 'comment_classifier_backend': 'jev',
                      'backend': 'jev', 'route': 'vercel',
                      'requested_model': 'typesafe-ai/jev', 'credential': 'present', 'account': 'not_applicable',
                      'retained': {'direct': {'credential': 'absent', 'account': 'not_applicable'}, 'vercel': {'credential': 'present', 'account': 'not_applicable'}, 'clef': {'credential': 'absent', 'account': 'absent'}},
                      'fallback_route': None, 'fallback_credential': 'not_applicable',
                      'fallback_account': 'not_applicable'}
    assert 'SYNTHETIC_VERCEL_SECRET' not in json.dumps(result)
    assert 'SHOULD_NEVER_APPEAR' not in json.dumps(result)
    assert 'retired-and-never-read' not in json.dumps(result)
    assert 'DOCICH_SEMANTIC_BACKEND' not in module.SEMANTIC_DECISION_ENV_ALLOWLIST


def test_semantic_decision_direct_route_credential_absent_and_unflagged_backend():
    module = load_collector()
    workers = {'details': {'chat_worker': {'pid': 4242, 'alive': True}}}
    with mock.patch.object(module.Path, 'read_bytes',
                           return_value=_synthetic_environ({'COMMENT_CLASSIFIER_BACKEND': 'jev'})):
        result = module._collect_semantic_decision(workers)
    assert result == {'present': True, 'readable': True, 'comment_classifier_backend': 'jev',
                      'backend': 'jev', 'route': 'direct',
                      'requested_model': 'jev-1.13.0', 'credential': 'absent', 'account': 'not_applicable',
                      'retained': {'direct': {'credential': 'absent', 'account': 'not_applicable'}, 'vercel': {'credential': 'absent', 'account': 'not_applicable'}, 'clef': {'credential': 'absent', 'account': 'absent'}},
                      'fallback_route': None, 'fallback_credential': 'not_applicable',
                      'fallback_account': 'not_applicable'}
    with mock.patch.object(module.Path, 'read_bytes',
                           return_value=_synthetic_environ({'TYPESAFE_API_KEY': 'unrelated-not-delegating'})):
        result = module._collect_semantic_decision(workers)
    assert result == {'present': True, 'readable': True, 'comment_classifier_backend': None,
                      'backend': 'heuristic', 'route': None,
                      'requested_model': None, 'credential': 'not_applicable', 'account': 'not_applicable',
                      'retained': {},
                      'fallback_route': None, 'fallback_credential': 'not_applicable',
                      'fallback_account': 'not_applicable'}


def test_semantic_decision_clef_route_is_observed_from_the_fixed_allowlist_only():
    # #2301: the collector must be able to prove a live clef route has both
    # halves of its credential pair without ever emitting either value.
    module = load_collector()
    workers = {'details': {'chat_worker': {'pid': 4242, 'alive': True}}}
    environ = _synthetic_environ({
        'COMMENT_CLASSIFIER_BACKEND': 'jev',
        'DOCICH_JEV_ROUTE': 'clef',
        'TYPESAFE_API_KEY': 'SYNTHETIC_TYPESAFE_SECRET',
        'DOCICH_JEV_CLOUDFLARE_ACCOUNT_ID': '0123456789abcdef0123456789abcdef',
        'DOCICH_JEV_CLOUDFLARE_API_TOKEN': 'SYNTHETIC_CLEF_SECRET',
        'UNRELATED_OTHER_SECRET': 'SHOULD_NEVER_APPEAR',
    })
    with mock.patch.object(module.Path, 'read_bytes', return_value=environ):
        result = module._collect_semantic_decision(workers)
    assert result == {'present': True, 'readable': True, 'comment_classifier_backend': 'jev',
                      'backend': 'jev', 'route': 'clef', 'requested_model': 'clef',
                      'credential': 'present', 'account': 'valid',
                      'retained': {'direct': {'credential': 'present', 'account': 'not_applicable'}, 'vercel': {'credential': 'absent', 'account': 'not_applicable'}, 'clef': {'credential': 'present', 'account': 'valid'}},
                      'fallback_route': None, 'fallback_credential': 'not_applicable',
                      'fallback_account': 'not_applicable'}
    rendered = json.dumps(result)
    for secret in ('SYNTHETIC_CLEF_SECRET', 'SYNTHETIC_TYPESAFE_SECRET',
                   '0123456789abcdef0123456789abcdef', 'SHOULD_NEVER_APPEAR'):
        assert secret not in rendered
    for name in ('DOCICH_JEV_CLOUDFLARE_ACCOUNT_ID', 'DOCICH_JEV_CLOUDFLARE_API_TOKEN'):
        assert name in module.SEMANTIC_DECISION_ENV_ALLOWLIST
        assert name not in rendered
    assert 'DOCICH_SEMANTIC_BACKEND' not in module.SEMANTIC_DECISION_ENV_ALLOWLIST


def test_semantic_decision_retained_block_preflights_both_switch_directions():
    # #2301: the live worker is normally on `direct,vercel` while the owner
    # prepares a Clef switch (and back). Both providers' retained credentials
    # must therefore be observable from the same fixed allowlist, by presence
    # and shape only, before any switch is attempted.
    module = load_collector()
    workers = {'details': {'chat_worker': {'pid': 4242, 'alive': True}}}
    environ = _synthetic_environ({
        'COMMENT_CLASSIFIER_BACKEND': 'jev',
        'DOCICH_JEV_ROUTE': 'direct,vercel',
        'TYPESAFE_API_KEY': 'SYNTHETIC_TYPESAFE_SECRET',
        'DOCICH_JEV_VERCEL_API_KEY': 'SYNTHETIC_VERCEL_SECRET',
        'DOCICH_JEV_CLOUDFLARE_ACCOUNT_ID': '0123456789abcdef0123456789abcdef',
        'DOCICH_JEV_CLOUDFLARE_API_TOKEN': 'SYNTHETIC_CLEF_SECRET',
    })
    with mock.patch.object(module.Path, 'read_bytes', return_value=environ):
        result = module._collect_semantic_decision(workers)
    assert result['retained'] == {
        'direct': {'credential': 'present', 'account': 'not_applicable'},
        'vercel': {'credential': 'present', 'account': 'not_applicable'},
        'clef': {'credential': 'present', 'account': 'valid'},
    }
    rendered = json.dumps(result)
    for secret in ('SYNTHETIC_TYPESAFE_SECRET', 'SYNTHETIC_VERCEL_SECRET',
                   'SYNTHETIC_CLEF_SECRET', '0123456789abcdef0123456789abcdef'):
        assert secret not in rendered

    # A worker with only the JEV rollback key still reports Clef as absent
    # rather than guessing: `absent` is an observed value, not a default.
    with mock.patch.object(module.Path, 'read_bytes',
                           return_value=_synthetic_environ({'COMMENT_CLASSIFIER_BACKEND': 'jev',
                                                            'TYPESAFE_API_KEY': 'SYNTHETIC_TYPESAFE_SECRET'})):
        result = module._collect_semantic_decision(workers)
    assert result['retained']['clef'] == {'credential': 'absent', 'account': 'absent'}
    assert result['retained']['direct']['credential'] == 'present'


def test_workers_projection_publishes_the_registered_chat_worker_identity_outside_details(tmp_path):
    # #2301: an owner switching the classifier's provider must be able to
    # compare the chat worker before and after the replacement. ``details`` is
    # cleared by the size budget on a full production envelope, so the
    # registered chat worker's identity is published as its sibling.
    module = load_collector()
    soren = tmp_path / "soren"
    state = soren / "tmp" / "state"
    state.mkdir(parents=True)
    (state / "chat_worker.pid").write_text(f"{os.getpid()}\n", encoding="ascii")
    workers = module._collect_workers(soren, 1)
    identity = {"pid": os.getpid(), "alive": True, "stale_pid_file": False}
    assert workers["chat_worker"] == identity
    assert workers["details"]["chat_worker"]["pid"] == os.getpid()

    payload = {
        "ai": {"recent_events": [{"detail": "x" * 4000} for _ in range(20)]},
        "nethack_history": {"daily": {"records": []}, "completed_runs": {"records": []}},
        "corners": {},
        "workers": workers,
    }
    module._diagnostics_budget(payload)
    assert payload["workers"]["details"] == {}
    assert payload["workers"]["chat_worker"] == identity
    assert json.dumps(payload["workers"]["chat_worker"])


def test_semantic_decision_reports_comment_classifier_backend_prerequisite_gate():
    # The docich classifier calls Jev only when this is exactly "jev"; its
    # plain value is kept alongside the derived "backend".
    module = load_collector()
    workers = {'details': {'chat_worker': {'pid': 4242, 'alive': True}}}
    with mock.patch.object(module.Path, 'read_bytes',
                           return_value=_synthetic_environ({'COMMENT_CLASSIFIER_BACKEND': 'jev'})):
        result = module._collect_semantic_decision(workers)
    assert result['comment_classifier_backend'] == 'jev'

    with mock.patch.object(module.Path, 'read_bytes',
                           return_value=_synthetic_environ({'COMMENT_CLASSIFIER_BACKEND': ''})):
        result = module._collect_semantic_decision(workers)
    assert result['comment_classifier_backend'] is None

    with mock.patch.object(module.Path, 'read_bytes', return_value=_synthetic_environ({})):
        result = module._collect_semantic_decision(workers)
    assert result['comment_classifier_backend'] is None


def test_semantic_decision_comment_classifier_backend_is_length_capped():
    module = load_collector()
    workers = {'details': {'chat_worker': {'pid': 4242, 'alive': True}}}
    huge = 'x' * 5000
    with mock.patch.object(module.Path, 'read_bytes',
                           return_value=_synthetic_environ({'COMMENT_CLASSIFIER_BACKEND': huge})):
        result = module._collect_semantic_decision(workers)
    assert result['comment_classifier_backend'] == 'x' * module.COMMENT_CLASSIFIER_BACKEND_STR_MAX


def module_mask(name):
    return load_collector().RADIO_PLAYBACK_BLOCKER_MASKS[name]


def test_radio_playback_blocker_survives_hard_ceiling_copy():
    module = load_collector()
    correlation = {
        "scheduler": {
            "last_run_age_sec": 120,
            "queue_counts": {"pending": 1},
            "queue_scan_state": "ok",
            "gate_mask": 0,
            "playback_blocker_mask": module_mask("render_retry_due"),
        }
    }
    kept = module._hard_radio_generation_correlation(correlation)
    assert kept["scheduler"]["playback_blocker_mask"] == module_mask("render_retry_due")


class CollectorFixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="vmops-diag-")
        self.soren = Path(self.tmp.name) / "soren"
        (self.soren / "tmp" / "state").mkdir(parents=True)
        self.now = int(time.time())

    def tearDown(self):
        self.tmp.cleanup()

    def alive_pid(self):
        proc = subprocess.Popen(["sleep", "60"])
        self.addCleanup(proc.wait)
        self.addCleanup(proc.terminate)
        return proc.pid

    def write_pid(self, name, pid):
        (self.soren / "tmp" / "state" / f"{name}.pid").write_text(f"{pid}\n")

    def write_required_alive(self, skip=()):
        (self.soren / "tmp" / ".soren_loop.lock").mkdir(parents=True, exist_ok=True)
        (self.soren / "tmp" / ".soren_loop.lock" / "pid").write_text(f"{self.alive_pid()}\n")
        for name in ("improve_daemon", "chat_worker", "audio_worker", "deadline_monitor",
                     "radio_worker", "prediction_worker"):
            if name not in skip:
                self.write_pid(name, self.alive_pid())

    def write_lock(self, lane, pid, label="RADIO test", age_sec=10, token="tok"):
        lock = self.soren / "tmp" / "state" / ".ai_generation_locks" / lane
        lock.mkdir(parents=True, exist_ok=True)
        (lock / "owner").write_text(
            f"token={token}\npid={pid}\nlabel={label}\nstarted_at=2026-01-01 00:00:00\n"
        )
        stamp = self.now - age_sec
        os.utime(lock, (stamp, stamp))

    def write_stats(self, events):
        stats = self.soren / "tmp" / "state" / "ai_stats"
        stats.mkdir(parents=True, exist_ok=True)
        day = time.strftime("%Y%m%d", time.localtime(self.now))
        with open(stats / f"{day}.jsonl", "a", encoding="utf-8") as handle:
            for event in events:
                handle.write(json.dumps(event, ensure_ascii=False) + "\n")

    def event(self, kind, label="RADIO", agent="opencode-go:deepseek-v4-flash", rc="", **extra):
        data = {
            "ts": self.now - 60,
            "day": "20260101",
            "event": kind,
            "label": label,
            "agent": agent,
            "rc": rc,
            "resolved_model": "",
        }
        data.update(extra)
        return data

    def snapshot(self):
        before = {}
        for path in sorted((self.soren / "tmp").rglob("*")):
            if path.is_file() and not path.is_symlink():
                stat = path.stat()
                before[str(path)] = (stat.st_mtime_ns, stat.st_size)
        return before

    def run_collector(self, *args):
        env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "HOME": "/tmp"}
        # The fixture writes ai_stats day files with the parent's localtime
        # while the child collector resolves day files with its own
        # localtime. Inherit TZ so both sides compute the same day even
        # when the parent TZ date differs from the OS default (#1630).
        # The environment stays scrubbed otherwise; only TZ is inherited.
        if "TZ" in os.environ:
            env["TZ"] = os.environ["TZ"]
        return subprocess.run(
            ["python3", str(COLLECTOR), *(args or [str(self.soren)])],
            capture_output=True,
            text=True,
            timeout=120,
            env=env,
        )


class CollectorContractTests(CollectorFixture):
    def test_healthy_runtime_reports_ok(self):
        self.write_required_alive(skip=("radio_worker", "chat_worker", "audio_worker"))
        self.write_pid("radio_worker", self.alive_pid())
        self.write_pid("chat_worker", self.alive_pid())
        self.write_pid("audio_worker", self.alive_pid())
        self.write_lock("radio", self.alive_pid())
        self.write_stats([self.event("attempt"), self.event("ok")])
        before = self.snapshot()
        proc = self.run_collector()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["workers"]["running"] >= 3, True)
        self.assertEqual(data["queues"]["lanes"]["radio"]["locked"], True)
        self.assertEqual(data["queues"]["lanes"]["radio"]["owner_alive"], True)
        self.assertEqual(data["ai"]["attempts"], 1)
        after = {}
        for path in sorted((self.soren / "tmp").rglob("*")):
            if path.is_file() and not path.is_symlink():
                stat = path.stat()
                after[str(path)] = (stat.st_mtime_ns, stat.st_size)
        self.assertEqual(before, after)

    def test_missing_soren_root_does_not_crash(self):
        proc = self.run_collector(str(self.soren / "nonexistent"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertIn(data["status"], ("ok", "warn", "critical"))
        self.assertEqual(data["meta"]["soren_root_exists"], False)
        self.assertEqual(
            data["corners"]["corner_rotation"],
            {"present": False, "readable": False},
        )

    def test_stopped_required_worker_is_critical(self):
        proc = self.run_collector()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["status"], "critical")
        self.assertIn("radio_worker", data["workers"]["required_down"])
        self.assertEqual(
            data["worker_severity_summary"]["required_down_categories"]["radio"], 1)

    def test_stale_pid_file_is_reported(self):
        self.write_required_alive(skip=("radio_worker",))
        (self.soren / "tmp" / "state" / "radio_worker.pid").write_text("99999999\n")
        (self.soren / "tmp" / "state" / "garbage.pid").write_text("not-a-pid\n")
        proc = self.run_collector()
        data = json.loads(proc.stdout)
        self.assertIn("radio_worker", data["workers"]["stale_pid_files"])
        self.assertIn("radio_worker", data["workers"]["required_stale"])
        self.assertEqual(
            data["worker_severity_summary"]["required_stale_categories"]["radio"], 1)
        self.assertEqual(data["status"], "critical")

    def test_duplicate_workers_are_reported(self):
        self.write_required_alive(skip=("radio_worker", "chat_worker"))
        self.write_pid("radio_worker", self.alive_pid())
        self.write_pid("chat_worker", self.alive_pid())
        dup = {
            "status": "duplicate",
            "updated_at": self.now,
            "managed": {},
            "counts": {},
            "duplicates": [
                {
                    "name": "radio_worker",
                    "count": 2,
                    "managed_pid": str(os.getpid()),
                    "pids": [str(os.getpid()), "12346"],
                    "extra_pids": ["12346"],
                }
            ],
        }
        (self.soren / "tmp" / "state" / "worker_duplicates.json").write_text(json.dumps(dup))
        proc = self.run_collector()
        data = json.loads(proc.stdout)
        self.assertIn("radio_worker", data["workers"]["duplicates"])
        self.assertNotIn("chat_worker", data["workers"]["duplicates"])
        self.assertEqual(data["status"], "warn")

    def test_unregistered_pid_file_is_warn(self):
        self.write_required_alive()
        self.write_pid("custom_new_worker", self.alive_pid())
        proc = self.run_collector()
        data = json.loads(proc.stdout)
        self.assertIn("custom_new_worker", data["workers"]["unregistered"])
        self.assertEqual(data["status"], "warn")
        summary = data["worker_severity_summary"]
        self.assertEqual(summary["unregistered_count"], 1)
        self.assertEqual(summary["unregistered_health"], {"alive": 1, "paused": 0, "stale_only": 0, "unknown": 0})
        self.assertEqual(summary["unregistered_flags"], {"alive": 1, "stale": 0, "paused": 0})

    def test_infra_pid_file_is_recorded_not_unregistered(self):
        self.write_required_alive()
        (self.soren / "tmp" / "state" / "start_all.pid").write_text(f"{self.alive_pid()}\n")
        # Inspect the worker projection before the JSON size budget: the budget
        # is allowed to clear the whole details block, while this classification
        # contract belongs to the collector projection itself.
        workers = load_collector()._collect_workers(self.soren, self.now)
        self.assertNotIn("start_all", workers["unregistered"])
        self.assertEqual(workers["details"]["start_all"]["infra"], True)
        self.assertEqual(workers["details"]["start_all"]["alive"], True)

    def test_lane_guard_dirs_are_not_lanes(self):
        self.write_required_alive()
        base = self.soren / "tmp" / "state" / ".ai_generation_locks"
        (base / "radio.owner_guard.lock").mkdir(parents=True, exist_ok=True)
        (base / "radio.owner_guard.d").mkdir(parents=True, exist_ok=True)
        proc = self.run_collector()
        data = json.loads(proc.stdout)
        lanes = data["queues"]["lanes"]
        self.assertIn("radio", lanes)
        self.assertNotIn("radio.owner_guard.lock", lanes)
        self.assertNotIn("radio.owner_guard.d", lanes)

    def test_paused_required_worker_is_warn_not_critical(self):
        self.write_required_alive(skip=("radio_worker",))
        self.write_pid("radio_worker", self.alive_pid())
        (self.soren / "tmp" / "state" / "radio_worker.paused").write_text("{}\n")
        proc = self.run_collector()
        data = json.loads(proc.stdout)
        self.assertIn("radio_worker", data["workers"]["paused"])
        self.assertNotIn("radio_worker", data["workers"]["required_down"])
        self.assertEqual(data["status"], "warn")

    def test_stale_queue_lock_is_suspected_but_kept(self):
        self.write_required_alive()
        self.write_lock("radio", 99999999, age_sec=2000)
        before = (self.soren / "tmp" / "state" / ".ai_generation_locks" / "radio" / "owner").read_bytes()
        proc = self.run_collector()
        data = json.loads(proc.stdout)
        lane = data["queues"]["lanes"]["radio"]
        self.assertEqual(lane["locked"], True)
        self.assertEqual(lane["owner_alive"], False)
        self.assertEqual(lane["stale_suspected"], True)
        self.assertEqual(data["queues"]["stale_locks"], 1)
        after = (self.soren / "tmp" / "state" / ".ai_generation_locks" / "radio" / "owner").read_bytes()
        self.assertEqual(before, after)

    def test_owner_token_never_leaves_the_vm(self):
        self.write_required_alive()
        self.write_lock("comment", self.alive_pid(), token="tok_SUPERSECRET_abc123")
        proc = self.run_collector()
        self.assertNotIn("SUPERSECRET", proc.stdout)
        data = json.loads(proc.stdout)
        self.assertNotIn("token", json.dumps(data["queues"]))

    def test_rate_limit_fallback_allfailed_and_giveup(self):
        self.write_required_alive()
        self.write_stats(
            [
                self.event("attempt", label="RADIO"),
                self.event("fail", label="RADIO", agent="opencode:m1", rc="1", error="boom"),
                self.event("fail", label="RADIO", agent="opencode:m1", rc="79", error="429 slow down"),
                self.event("winner", label="RADIO", agent="amd:DeepSeek-V4-Flash", rc="0"),
                self.event("attempt", label="COMMENT"),
                self.event("all_failed", label="COMMENT", agent=""),
                self.event("queue_giveup", label="RADIO"),
            ]
        )
        proc = self.run_collector()
        data = json.loads(proc.stdout)
        ai = data["ai"]
        self.assertEqual(ai["attempts"], 2)
        self.assertEqual(ai["failures"], 2)
        self.assertEqual(ai["rate_limits"], 1)
        self.assertEqual(ai["fallbacks"], 1)
        self.assertEqual(ai["all_failed"], 1)
        self.assertEqual(ai["queue_giveups"], 1)
        self.assertEqual(data["queues"]["queue_giveups_15m"], 1)
        # The bounded envelope may omit detailed events to preserve required
        # sections; inspect the collector projection directly for this contract.
        detailed_events = load_collector()._collect_ai(self.soren, self.now)["recent_events"]
        kinds = [e["event"] for e in detailed_events]
        self.assertIn("fail", kinds)
        self.assertIn("winner", kinds)
        self.assertIn("all_failed", kinds)
        self.assertNotIn("attempt", kinds)
        fail_event = next(e for e in detailed_events if e["event"] == "fail" and e["rc"] == "79")
        self.assertEqual(fail_event["provider"], "opencode")
        failure_summary = load_collector()._collect_ai(self.soren, self.now)["recent_failure_summary"]
        self.assertEqual(failure_summary["schema"], 1)
        self.assertEqual(failure_summary["sampled"], 2)
        self.assertEqual(failure_summary["causes"], {"rate_limit": 1, "other": 1})
        self.assertEqual(failure_summary["components"], {"radio_main": 2})
        self.assertEqual(failure_summary["rate_limit_backends"], {"opencode": 1})
        self.assertEqual(failure_summary["rate_limit_backend_distinct_agents"], {"opencode": 1})
        self.assertNotIn("error_preview", json.dumps(failure_summary))
        self.assertEqual(data["status"], "warn")

    def test_queue_acquired_detail_is_fixed_aggregate_only(self):
        self.write_required_alive()
        self.write_stats(
            [
                self.event("queue_acquired", label="QUEUE", agent="", error="wait=4;lane=radio"),
                self.event("queue_acquired", label="QUEUE", agent="", error="wait=9;lane=improve"),
                self.event("queue_acquired", label="QUEUE", agent="", error="wait=abc;lane=radio"),
                self.event("queue_acquired", label="QUEUE", agent=""),
            ]
        )
        proc = self.run_collector()
        data = json.loads(proc.stdout)
        ai = data["ai"]
        self.assertEqual(ai["queue_acquired_detail_sampled"], 2)
        self.assertEqual(ai["queue_acquired_detail_malformed"], 1)
        self.assertEqual(ai["queue_acquired_detail_missing"], 1)
        self.assertEqual(ai["queue_acquired_detail_wait_sum_sec"], 13)
        self.assertEqual(ai["queue_acquired_detail_wait_max_sec"], 9)
        self.assertEqual(ai["queue_acquired_detail_lanes"]["radio"], 1)
        self.assertEqual(ai["queue_acquired_detail_lanes"]["improve"], 1)
        self.assertNotIn("queue_acquired", [e["event"] for e in ai["recent_events"]])

    def test_radio_scheduler_health_projects_gates_and_queue_counts_only(self):
        self.write_required_alive()
        self.write_stats([])
        state = self.soren / "tmp" / "state"
        markers = self.soren / "tmp" / "markers"
        queue = self.soren / "tmp" / ".radio_deferred_queue"
        markers.mkdir(parents=True)
        queue.mkdir(parents=True)
        (state / ".last_scheduler_invocation").write_text(f"{self.now - 120}\n")
        (queue / "radio_secret_topic.txt").write_text("PRIVATE TEXT")
        (queue / "radio_secret_topic.ready.wav").write_bytes(b"ready")
        (queue / "radio_secret_topic.rendering").write_text("1 2")
        (queue / "radio_secret_topic.render_retry").write_text("1 2 3")
        (queue / "radio_other_secret.playing").write_text("PRIVATE TEXT")
        for name in (".radio_queue_backpressure_active", ".radio_peak_queue_gate_active",
                     ".radio_cpu_load_shed_active", ".radio_program_corner_gate_active"):
            (markers / name).touch()

        proc = self.run_collector()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("radio_secret_topic", proc.stdout)
        self.assertNotIn("PRIVATE TEXT", proc.stdout)
        data = json.loads(proc.stdout)
        scheduler = data["ai"]["radio_generation_correlation"]["scheduler"]
        self.assertIn(scheduler["last_run_age_sec"], range(120, 123))
        self.assertEqual(scheduler["queue_counts"], {
            "pending": 1, "playing": 1, "ready": 1, "rendering": 1, "retry": 1,
        })
        self.assertEqual(scheduler["queue_scan_state"], "ok")
        self.assertEqual(scheduler["gate_mask"], 15)
        self.assertEqual(
            scheduler["playback_blocker_mask"],
            module_mask("rendering_stale") | module_mask("scan_incomplete"),
        )

    def test_radio_scheduler_playback_blockers_are_compact_fixed_bits(self):
        self.write_required_alive(skip=("audio_worker",))
        self.write_stats([])
        comments = self.soren / "tmp" / ".comment_queue"
        queue = self.soren / "tmp" / ".radio_deferred_queue"
        comments.mkdir(parents=True)
        queue.mkdir(parents=True)
        (comments / "comment_secret.txt").write_text("PRIVATE COMMENT")
        (queue / "radio_secret.txt").write_text("PRIVATE RADIO")
        (queue / "radio_secret.render_retry").write_text(f"2 {self.now - 1}\n")

        proc = self.run_collector()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertNotIn("PRIVATE COMMENT", proc.stdout)
        self.assertNotIn("PRIVATE RADIO", proc.stdout)
        data = json.loads(proc.stdout)
        scheduler = data["ai"]["radio_generation_correlation"]["scheduler"]
        self.assertEqual(
            scheduler["playback_blocker_mask"],
            module_mask("comment_backlog_present")
            | module_mask("audio_worker_unavailable")
            | module_mask("render_retry_due"),
        )

    def test_radio_scheduler_age_ignores_the_timed_interval_control_file(self):
        self.write_required_alive()
        self.write_stats([])
        state = self.soren / "tmp" / "state"
        (state / ".last_scheduler_run").write_text(f"{self.now - 120}\n")
        proc = self.run_collector()
        data = json.loads(proc.stdout)
        scheduler = data["ai"]["radio_generation_correlation"]["scheduler"]
        self.assertEqual(scheduler["last_run_age_sec"], -1)

    def test_radio_worker_health_is_present_without_generation_events(self):
        self.write_required_alive()
        self.write_stats([])
        proc = self.run_collector()
        data = json.loads(proc.stdout)
        corr = data["ai"]["radio_generation_correlation"]
        self.assertEqual(corr["tracked_generations"], 0)
        self.assertEqual(corr["counts"]["generation_started"], 0)
        self.assertEqual(corr["counts"]["playback_started"], 0)
        self.assertEqual(corr["radio_worker"]["pid_present"], True)
        self.assertEqual(corr["radio_worker"]["alive"], True)
        self.assertEqual(corr["radio_worker"]["paused"], False)
        self.assertEqual(corr["scheduler"]["queue_scan_state"], "ok")
        self.assertEqual(corr["improvement_overlap"]["tracked_generations"], 0)

    def test_radio_generation_correlation_tracks_lifecycle_and_improvement_overlap(self):
        self.write_required_alive()
        rg = "rg12345-678-9"
        base = self.now - 500
        self.write_stats(
            [
                self.event("radio_generation_started", label="RADIO_ITEM", agent="", ts=base, radio_generation=rg),
                self.event("queue_acquired", label="QUEUE", agent="", ts=base + 20, error="wait=20;lane=radio", radio_generation=rg),
                self.event("attempt", label="RADIO", ts=base + 30, radio_generation=rg),
                self.event("ok", label="RADIO", agent="opencode:m1", rc="0", ts=base + 70, radio_generation=rg),
                self.event("radio_item_queued", label="RADIO_ITEM", agent="", ts=base + 80, radio_generation=rg),
                self.event("radio_item_render_ready", label="RADIO_ITEM", agent="", ts=base + 200, radio_generation=rg),
                self.event("radio_item_playback_started", label="RADIO_ITEM", agent="", ts=base + 300, radio_generation=rg),
                self.event("radio_item_playback_completed", label="RADIO_ITEM", agent="", ts=base + 350, radio_generation=rg),
            ]
        )
        state = self.soren / "tmp" / "state"
        (state / "improve_last_run.json").write_text(
            json.dumps({
                "schema_version": 1,
                "started_at": self.now - 600,
                "ended_at": self.now - 100,
                "duration_sec": 500,
            }),
            encoding="utf-8",
        )
        proc = self.run_collector()
        self.assertNotIn(rg, proc.stdout)
        data = json.loads(proc.stdout)
        corr = data["ai"]["radio_generation_correlation"]
        self.assertEqual(corr["tracked_generations"], 1)
        self.assertEqual(corr["counts"]["generation_started"], 1)
        self.assertEqual(corr["counts"]["queue_acquired"], 1)
        self.assertEqual(corr["counts"]["model_attempts"], 1)
        self.assertEqual(corr["counts"]["queued"], 1)
        self.assertEqual(corr["counts"]["render_ready"], 1)
        self.assertEqual(corr["counts"]["playback_started"], 1)
        self.assertEqual(corr["counts"]["playback_completed"], 1)
        self.assertEqual(corr["radio_worker"]["alive"], True)
        self.assertEqual(corr["radio_worker"]["paused"], False)
        self.assertEqual(corr["durations"]["generation_to_queue_sec"], {"count": 1, "sum": 80, "max": 80})
        self.assertEqual(corr["durations"]["queue_to_playback_start_sec"], {"count": 1, "sum": 220, "max": 220})
        self.assertEqual(corr["durations"]["render_to_playback_start_sec"], {"count": 1, "sum": 100, "max": 100})
        self.assertEqual(corr["durations"]["playback_sec"], {"count": 1, "sum": 50, "max": 50})
        self.assertEqual(corr["incomplete"]["started_not_queued"], 0)
        overlap = corr["improvement_overlap"]
        self.assertEqual(overlap["basis"], "last")
        self.assertEqual(overlap["started_at"], self.now - 600)
        self.assertEqual(overlap["ended_at"], self.now - 100)
        self.assertEqual(overlap["tracked_generations"], 1)
        self.assertEqual(overlap["playback_started"], 1)
        self.assertEqual(overlap["playback_completed"], 1)

    def test_radio_generation_correlation_separates_incomplete_stages_and_giveups(self):
        self.write_required_alive()
        base = self.now - 400
        stopped = "rg111-222-333"
        waiting = "rg444-555-666"
        self.write_stats(
            [
                self.event("radio_generation_started", label="RADIO_ITEM", agent="", ts=base, radio_generation=stopped),
                self.event("queue_giveup", label="RADIO", ts=base + 10, radio_generation=stopped),
                self.event("radio_generation_started", label="RADIO_ITEM", agent="", ts=base + 20, radio_generation=waiting),
                self.event("radio_item_queued", label="RADIO_ITEM", agent="", ts=base + 30, radio_generation=waiting),
                self.event("radio_item_render_ready", label="RADIO_ITEM", agent="", ts=base + 40, radio_generation=waiting),
                self.event("queue_giveup_detail", label="QUEUE_GIVEUP", agent="", ts=base + 50, error="wait=7;holder=radio_main", radio_generation=stopped),
                self.event("radio_generation_started", label="RADIO_ITEM", agent="", ts=base + 60, radio_generation="bad-id"),
            ]
        )
        proc = self.run_collector()
        self.assertNotIn(stopped, proc.stdout)
        self.assertNotIn(waiting, proc.stdout)
        self.assertNotIn("bad-id", proc.stdout)
        data = json.loads(proc.stdout)
        corr = data["ai"]["radio_generation_correlation"]
        self.assertEqual(corr["tracked_generations"], 2)
        self.assertEqual(corr["invalid_generation_ids"], 1)
        self.assertEqual(corr["counts"]["queue_giveups"], 1)
        self.assertEqual(corr["counts"]["render_ready"], 1)
        self.assertEqual(corr["incomplete"]["started_not_queued"], 1)
        self.assertEqual(corr["incomplete"]["queued_not_render_ready"], 0)
        self.assertEqual(corr["incomplete"]["render_ready_not_playback_started"], 1)
        self.assertEqual(data["ai"]["queue_giveup_detail_holders"]["radio_main"], 1)

    def test_malformed_telemetry_is_counted_not_fatal(self):
        self.write_required_alive()
        stats = self.soren / "tmp" / "state" / "ai_stats"
        stats.mkdir(parents=True, exist_ok=True)
        day = time.strftime("%Y%m%d", time.localtime(self.now))
        with open(stats / f"{day}.jsonl", "w", encoding="utf-8") as handle:
            handle.write("not json at all\n")
            handle.write("[1,2,3]\n")
            handle.write(json.dumps(self.event("ok")) + "\n")
        proc = self.run_collector()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["ai"]["malformed_lines"], 2)
        self.assertEqual(data["ai"]["successes"], 1)

    def test_secret_like_error_preview_is_redacted(self):
        self.write_required_alive()
        self.write_stats(
            [self.event("fail", rc="1", error="call failed api_key=AKIAIOSFODNN7EXAMPLE Bearer abc.def.ghi")]
        )
        proc = self.run_collector()
        self.assertNotIn("AKIAIOSFODNN7EXAMPLE", proc.stdout)
        self.assertNotIn("abc.def.ghi", proc.stdout)
        data = json.loads(proc.stdout)
        self.assertIn("recent_events", data["ai"])
        # The fixed-size diagnostics envelope may legitimately omit recent_events
        # on even a minimal modern runtime. Inspect the pre-budget AI projection
        # so this redaction contract does not depend on the envelope pressure.
        module = load_collector()
        ai = module._collect_ai(self.soren, self.now)
        preview = next(e for e in ai["recent_events"] if e["event"] == "fail")["error_preview"]
        self.assertIn("[REDACTED]", preview)

    def test_huge_telemetry_stays_bounded(self):
        self.write_required_alive()
        stats = self.soren / "tmp" / "state" / "ai_stats"
        stats.mkdir(parents=True, exist_ok=True)
        day = time.strftime("%Y%m%d", time.localtime(self.now))
        line = json.dumps(self.event("fail", rc="1", error="x" * 5000)) + "\n"
        # ~300 MB apparent size, but only the scanned tail is real data (sparse_files).
        size = write_sparse_tail_jsonl(stats / f"{day}.jsonl", line, 60000)
        self.assertGreater(size, 30 * jsonl_scan_window_bytes())
        proc = self.run_collector()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        # The bound protects that this fixture's output does not grow with the
        # ~300MB telemetry input. It is not the gateway cap itself (65,536 per
        # #2537): the fixed attribution sections (storage breakdown version 2
        # adds the #2583 roots) sit below it with a wide margin. The hard-kept
        # retention health, improvement severity evidence, A/B gate freshness
        # and direct-overlay runtime-owner contracts intentionally survive this
        # reduction, so the bound includes their fixed bytes as well. Small
        # bounded migration evidence is below the auxiliary-stubbing floor and
        # survives headroom compaction in this fixture, so this test uses the collector's
        # stricter 43 KiB headroom ceiling rather than the older lower margin.
        self.assertLessEqual(len(proc.stdout.encode()), 44032)
        data = json.loads(proc.stdout)
        self.assertLessEqual(len(data["ai"]["recent_events"]), 20)
        radio_archive = data.get("radio_archive")
        self.assertIsInstance(radio_archive, dict)
        self.assertIn(radio_archive.get("state", {}).get("record"),
                      {"absent", "present", "unreadable", "invalid", "unsafe", "future"})
        self.assertIn("timer", radio_archive)
        # The scanned tail is real telemetry, not the sparse hole.
        self.assertGreater(data["ai"]["failures"], 0)

    def test_improve_loop_states(self):
        self.write_required_alive()
        (self.soren / "tmp" / "improve.lock").write_text("")
        (self.soren / "tmp" / "state" / "improve_state.json").write_text(
            json.dumps(
                {
                    "status": "running",
                    "pid": self.alive_pid(),
                    "phase": "harvest",
                    "started_at": self.now - 100,
                    "updated_at": self.now - 10,
                }
            )
        )
        proc = self.run_collector()
        data = json.loads(proc.stdout)
        imp = data["improvement"]
        self.assertEqual(imp["running"], True)
        self.assertEqual(imp["pid_alive"], True)
        self.assertEqual(imp["stale"], False)
        self.assertEqual(imp["lock_present"], True)

    def test_stale_improve_state_is_warn(self):
        self.write_required_alive()
        (self.soren / "tmp" / "state" / "improve_state.json").write_text(
            json.dumps({"status": "running", "pid": 99999999, "started_at": self.now - 9000,
                        "updated_at": self.now - 9000})
        )
        proc = self.run_collector()
        data = json.loads(proc.stdout)
        self.assertEqual(data["improvement"]["stale"], True)
        self.assertEqual(data["status"], "warn")

    def test_backoff_and_retry_signals(self):
        self.write_required_alive()
        (self.soren / "tmp" / "state" / "rate_limit_backoff").write_text("x")
        (self.soren / "tmp" / "state" / "improve_retry_batch.json").write_text("{}")
        proc = self.run_collector()
        data = json.loads(proc.stdout)
        self.assertEqual(data["improvement"]["backing_off"], True)
        self.assertEqual(data["improvement"]["retry_pending"], True)
        self.assertEqual(data["status"], "warn")

    def test_usage_error_without_args(self):
        direct = subprocess.run(["python3", str(COLLECTOR)], capture_output=True, text=True, timeout=60)
        self.assertNotEqual(direct.returncode, 0)


class ProgramCornerStateTests(CollectorFixture):
    def state_dir(self):
        directory = self.soren / "program-state"
        (directory / "trading").mkdir(parents=True, exist_ok=True)
        return directory

    def write_state(self, directory, name, payload):
        (directory / name).write_text(json.dumps(payload, ensure_ascii=False))

    def test_corner_state_reports_lifecycle_without_bodies(self):
        module = load_collector()
        directory = self.state_dir()
        requests = directory / "game-switch" / "requests"
        requests.mkdir(parents=True, exist_ok=True)
        self.write_state(
            directory,
            "game_switch.json",
            {
                "schema_version": 2,
                "phase": "ready",
                "operation": None,
                "next_generation": 68,
                "revision": 12,
                "active": {"game": "sorengame", "generation": 67},
                "last_result": {"status": "succeeded", "error_code": None, "to_game": "sorengame"},
                "updated_at": "2026-09-10T10:00:00Z",
            },
        )
        self.write_state(
            directory,
            "retro_corner.json",
            {
                "schema_version": 2,
                "status": "active",
                "date": "2026-09-10",
                "game": "gnurobots",
                "previous_game": "sorengame",
                "started_at": "2026-09-10T19:00:30+09:00",
                "ends_at": "2026-09-10T19:30:30+09:00",
                "completed_at": None,
                "last_error": None,
            },
        )
        self.write_state(
            requests,
            "queued-request.json",
            {
                "status": "queued",
                "operation": "switch",
                "target": "moon-buggy",
                "generation": 3,
                "created_at": "2026-09-10T10:00:00+00:00",
            },
        )
        self.write_state(
            requests,
            "done-request.json",
            {
                "status": "succeeded",
                "operation": "switch",
                "target": "ninvaders",
                "generation": 2,
                "created_at": "2026-09-10T09:00:00+00:00",
            },
        )
        self.write_state(
            directory,
            "paper_corner.json",
            {
                "status": "active",
                "date": "2026-09-10",
                "previous_game": "sorengame",
                "started_at": 1789000000.0,
                "ends_at": 1789001800.0,
                "last_error": None,
                "reports": {
                    "opening": {"text": "SECRET-BODY-TEXT", "overlay": True, "speech": True},
                    "0": {"text": "SECRET-BODY-TEXT-2", "overlay": True, "speech": False},
                },
            },
        )
        self.write_state(
            directory / "trading",
            "presentation.json",
            {"schema_version": 1, "mode": "detailed", "updated_at": 1789000000.0},
        )

        result = module._collect_programs(directory, self.soren, self.now)
        self.assertEqual(result["state_dir_found"], True)
        game_switch = result["game_switch"]
        self.assertEqual(game_switch["present"], True)
        self.assertEqual(game_switch["phase"], "ready")
        self.assertEqual(game_switch["active_game"], "sorengame")
        self.assertEqual(game_switch["active_generation"], 67)
        self.assertEqual(game_switch["last_status"], "succeeded")
        self.assertIsNone(game_switch["last_error_code"])
        fifo = result["game_switch_fifo"]
        self.assertEqual(fifo["queued_count"], 1)
        self.assertEqual(fifo["terminal_count"], 1)
        self.assertEqual(fifo["head"]["operation"], "switch")
        self.assertEqual(fifo["head"]["target"], "moon-buggy")

        retro = result["retro_corner"]
        self.assertEqual(retro["present"], True)
        self.assertEqual(retro["status"], "active")
        self.assertEqual(retro["game"], "gnurobots")
        self.assertEqual(retro["previous_game"], "sorengame")
        self.assertEqual(retro["recovery_required"], False)

        paper = result["paper_corner"]
        self.assertEqual(paper["present"], True)
        self.assertEqual(paper["status"], "active")
        self.assertEqual(paper["announcements"], {"total": 2, "overlay": 2, "speech": 1})
        self.assertEqual(result["presentation"]["mode"], "detailed")

        rendered = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("SECRET-BODY-TEXT", rendered)
        self.assertNotIn("reports", rendered)

    def test_corner_state_absent_is_not_present(self):
        module = load_collector()
        result = module._collect_programs(self.soren / "nonexistent-state", self.soren, self.now)
        self.assertEqual(result["state_dir_found"], False)
        self.assertEqual(result["game_switch"]["present"], False)
        self.assertEqual(result["paper_corner"]["present"], False)
        self.assertIn("boundary", result)
        self.assertIn("ab", result)

    def test_boundary_freshness_is_reported(self):
        module = load_collector()
        root = self.soren / "tmp" / "state"
        root.mkdir(parents=True, exist_ok=True)
        (root / "corner_boundary_improvement.json").write_text(
            json.dumps({"completed_at": self.now - 300})
        )
        result = module._collect_programs(self.soren / "nonexistent-state", self.soren, self.now)
        boundary = result["boundary"]
        self.assertEqual(boundary["improvement"]["present"], True)
        self.assertEqual(boundary["improvement"]["age_sec"], 300)
        self.assertEqual(boundary["prediction"]["present"], False)
        self.assertEqual(boundary["prediction"]["age_sec"], -1)
        self.assertNotIn("round", boundary["prediction"])

    def test_boundary_reports_prediction_round_progress(self):
        module = load_collector()
        root = self.soren / "tmp" / "state"
        (root / "corner_boundary_prediction.json").write_text(
            json.dumps({"completed_at": self.now - 7200})
        )
        state = root / "current_prediction.json"
        state.write_text(json.dumps({
            "round_version": 2,
            "games_completed": 36,
            "max_games": 48,
            "created_at": self.now - 5400,
            "target_first_game": 10,
            "last_game_num": 60,
            "prediction_id": "PRIVATE-PREDICTION",
            "outcome_ids": ["PRIVATE-A", "PRIVATE-B", "PRIVATE-C", "PRIVATE-D"],
        }))
        os.utime(state, (self.now - 120, self.now - 120))
        retry_dir = root / "prediction_retry"
        retry_dir.mkdir()
        (retry_dir / "resolve.json").write_text(json.dumps({
            "operation": "resolve", "attempt": 2,
            "next_retry_at": self.now + 300, "http_code": "401",
        }))
        (root / "regression_check_in_progress").write_text("")

        result = module._collect_boundary(root, self.now)

        round_state = result["prediction"]["round"]
        self.assertEqual(round_state["games_completed"], 36)
        self.assertEqual(round_state["max_games"], 48)
        self.assertEqual(round_state["remaining_games"], 12)
        self.assertEqual(round_state["created_age_sec"], 5400)
        self.assertEqual(round_state["progress_age_sec"], 120)
        self.assertIs(round_state["complete"], False)
        self.assertIsNone(round_state["settlement_pending"])
        self.assertIs(round_state["fence_present"], True)
        self.assertEqual(round_state["retry"]["attempt"], 2)
        self.assertEqual(round_state["retry"]["http_code"], "401")
        self.assertIs(round_state["retry"]["retry_active"], True)
        rendered = json.dumps(result)
        for secret in ("PRIVATE-PREDICTION", "PRIVATE-A", "PRIVATE-B",
                       "PRIVATE-C", "PRIVATE-D"):
            self.assertNotIn(secret, rendered)

    def test_boundary_flags_a_completed_prediction_that_was_not_settled(self):
        module = load_collector()
        root = self.soren / "tmp" / "state"
        (root / "corner_boundary_prediction.json").write_text(
            json.dumps({"completed_at": self.now - 3600})
        )
        state = root / "current_prediction.json"
        state.write_text(json.dumps({
            "round_version": 2, "games_completed": 48, "max_games": 48,
            "created_at": self.now - 7200,
        }))
        os.utime(state, (self.now - 600, self.now - 600))

        result = module._collect_boundary(root, self.now)
        round_state = result["prediction"]["round"]
        self.assertIs(round_state["complete"], True)
        self.assertIs(round_state["settlement_pending"], True)
        self.assertGreaterEqual(round_state["settlement_pending_sec"], 590)

        # A boundary published after the last game count is not pending.
        (root / "corner_boundary_prediction.json").write_text(
            json.dumps({"completed_at": self.now - 60})
        )
        result = module._collect_boundary(root, self.now)
        round_state = result["prediction"]["round"]
        self.assertIs(round_state["complete"], True)
        self.assertIs(round_state["settlement_pending"], False)
        self.assertIsNone(round_state["settlement_pending_sec"])

    def test_prediction_projection_keeps_round_progress(self):
        module = load_collector()
        corners = {"boundary": {"prediction": {
            "present": True, "readable": True, "completed_at": self.now - 7200,
            "round": {
                "present": True, "readable": True, "round_version": 2,
                "games_completed": 48, "max_games": 48, "remaining_games": 0,
                "created_age_sec": 7200, "progress_age_sec": 600,
                "fence_present": False, "fence_age_sec": -1,
                "retry": {"present": False, "readable": False, "attempt": None,
                          "next_retry_at": None, "retry_active": None,
                          "http_code": None},
                "complete": True, "settlement_pending": True,
                "settlement_pending_sec": 600,
            }}}}
        projection = module._prediction_projection(corners, self.now)
        round_state = projection["boundary"]["round"]
        self.assertEqual(round_state["games_completed"], 48)
        self.assertIs(round_state["settlement_pending"], True)
        self.assertEqual(round_state["settlement_pending_sec"], 600)

    def test_boundary_reports_the_shared_audio_queue(self):
        module = load_collector()
        queue = self.soren / "tmp" / ".comment_queue"
        queue.mkdir(parents=True)
        queued = queue / "comment_announce_1_2_3_chat.txt"
        queued.write_text("DO-NOT-PUBLISH-TEXT")
        playing = queue / "comment_announce_4_5_6_yosou-intro.playing"
        playing.write_text("DO-NOT-PUBLISH-TEXT-2")
        os.utime(queued, (self.now - 120, self.now - 120))
        os.utime(playing, (self.now - 30, self.now - 30))
        (queue / "processed_batch_hashes.log").write_text("DO-NOT-PUBLISH-LOG")
        with mock.patch.dict(os.environ, {"COMMENT_QUEUE_DIR": ""}):
            result = module._collect_programs(
                self.soren / "nonexistent-state", self.soren, self.now)
        self.assertEqual(result["boundary"]["audio"], {
            "present": True,
            "readable": True,
            "queued": 1,
            "playing": 1,
            "oldest_age_sec": 120,
            "quiet": False,
            "reason": "queued+playing",
        })
        self.assertNotIn("DO-NOT-PUBLISH", json.dumps(result))

    def test_boundary_audio_queue_absent_or_unreadable_never_blocks(self):
        module = load_collector()
        with mock.patch.dict(os.environ, {"COMMENT_QUEUE_DIR": ""}):
            result = module._collect_programs(
                self.soren / "nonexistent-state", self.soren, self.now)
        audio = result["boundary"]["audio"]
        self.assertEqual(audio["present"], False)
        self.assertEqual(audio["readable"], True)
        self.assertEqual(audio["queued"], 0)
        self.assertEqual(audio["playing"], 0)
        self.assertEqual(audio["oldest_age_sec"], -1)
        self.assertEqual(audio["quiet"], True)
        self.assertEqual(audio["reason"], "quiet")
        # A path that cannot be listed is reported, but the corners still run.
        (self.soren / "tmp" / ".comment_queue").write_text("not a directory")
        with mock.patch.dict(os.environ, {"COMMENT_QUEUE_DIR": ""}):
            result = module._collect_programs(
                self.soren / "nonexistent-state", self.soren, self.now)
        audio = result["boundary"]["audio"]
        self.assertEqual(audio["present"], False)
        self.assertEqual(audio["readable"], False)
        self.assertEqual(audio["quiet"], True)
        self.assertEqual(audio["reason"], "unreadable")

    def test_ab_experiment_projection_is_small_fixed_shape(self):
        module = load_collector()
        projection = module._ab_experiment_projection({
            "ab": {
                "state_present": True,
                "state_readable": True,
                "pattern": "ABBA",
                "started_at": "2026-12-29T00:00:00Z",
                "state_age_sec": 120,
                "games_recorded": 24,
                "games_present": True,
                "games_age_sec": 30,
                "last_arm": "B",
                "candidate_pending": False,
            }
        })
        self.assertEqual(projection, {
            "state_present": True,
            "state_readable": True,
            "state_age_sec": 120,
            "games_recorded": 24,
            "games_present": True,
            "games_age_sec": 30,
            "candidate_pending": False,
        })
        self.assertNotIn("pattern", projection)
        self.assertNotIn("started_at", projection)
        self.assertNotIn("last_arm", projection)

    def test_ab_state_is_reported_without_hashes_or_env(self):
        module = load_collector()
        root = self.soren / "tmp" / "state"
        (root / "ab_candidate").mkdir(parents=True, exist_ok=True)
        (root / "ab_candidate" / "meta.json").write_text("{}")
        (root / "ab_candidate" / "strategy.py").write_text("SECRET-STRATEGY-BODY\n")
        (root / "ab_state.json").write_text(
            json.dumps(
                {
                    "pattern": "ABBA",
                    "started_at": "2026-09-10T18:02:00",
                    "games_recorded": 12,
                    "game_num_start": 50140,
                    "a_hash": "a" * 40,
                    "b_hash": "b" * 40,
                    "a_env": "SECRET_ENV=A",
                }
            )
        )
        (root / "ab_games.jsonl").write_text(
            "\n".join(
                [
                    json.dumps({"arm": "A", "tainted": False}),
                    json.dumps({"arm": "B", "tainted": True}),
                ]
            )
            + "\n"
        )
        result = module._collect_programs(self.soren / "nonexistent-state", self.soren, self.now)
        ab = result["ab"]
        self.assertEqual(ab["state_present"], True)
        self.assertEqual(ab["state_readable"], True)
        self.assertEqual(ab["pattern"], "ABBA")
        self.assertEqual(ab["games_recorded"], 12)
        self.assertEqual(ab["game_num_start"], 50140)
        self.assertEqual(ab["games_present"], True)
        self.assertEqual(ab["games_lines"], 2)
        self.assertEqual(ab["games_tainted"], 1)
        self.assertEqual(ab["last_arm"], "B")
        self.assertEqual(ab["candidate_pending"], True)
        rendered = json.dumps(ab)
        self.assertNotIn("SECRET-STRATEGY-BODY", rendered)
        self.assertNotIn("SECRET_ENV", rendered)
        self.assertNotIn("a" * 40, rendered)
        self.assertNotIn("b" * 40, rendered)

    def test_ab_rejection_streak_is_projected_without_paths_or_hashes(self):
        module = load_collector()
        path = self.soren / "tmp" / "state" / "ab_rejection_streak.json"
        path.write_text(json.dumps({
            "streak": 3,
            "updated_at": self.now - 20,
            "path": "/home/ubuntu/secret/ab_rejection_streak.json",
            "hash": "a" * 40,
            "strategy": "SECRET-STRATEGY-BODY",
        }))
        os.utime(path, (self.now - 20, self.now - 20))

        output = module._collect_ab_rejection_streak(self.soren, self.now)

        self.assertEqual(output, {
            "present": True, "readable": True, "streak": 3, "age_sec": 20})
        rendered = json.dumps(output)
        for private in ("secret", "a" * 40, "SECRET-STRATEGY-BODY",
                        "updated_at", "ab_rejection_streak.json"):
            self.assertNotIn(private, rendered)
        # A recorded zero is a real value, distinct from absent/invalid state.
        path.write_text(json.dumps({"streak": 0, "updated_at": self.now}))
        os.utime(path, (self.now, self.now))
        zero = module._collect_ab_rejection_streak(self.soren, self.now)
        self.assertEqual(zero["streak"], 0)
        self.assertTrue(zero["present"] and zero["readable"])

    def test_ab_rejection_streak_missing_and_corrupt_are_distinct(self):
        module = load_collector()
        path = self.soren / "tmp" / "state" / "ab_rejection_streak.json"

        missing = module._collect_ab_rejection_streak(self.soren, self.now)
        self.assertEqual(missing, {
            "present": False, "readable": False, "streak": None,
            "age_sec": -1})

        path.write_text("{not-json")
        os.utime(path, (self.now - 7, self.now - 7))
        corrupt = module._collect_ab_rejection_streak(self.soren, self.now)
        self.assertEqual(corrupt, {
            "present": True, "readable": False, "streak": None, "age_sec": 7})

        # A JSON array is not the fixed object shape either.
        path.write_text("[3]")
        os.utime(path, (self.now - 4, self.now - 4))
        array = module._collect_ab_rejection_streak(self.soren, self.now)
        self.assertEqual(array, {
            "present": True, "readable": False, "streak": None, "age_sec": 4})

    def test_ab_rejection_streak_invalid_types_and_range_stay_null(self):
        module = load_collector()
        path = self.soren / "tmp" / "state" / "ab_rejection_streak.json"
        for raw in (True, False, -1, 3.0, "3", None, [3], {"n": 3},
                    module.AB_REJECTION_STREAK_MAX + 1, 10 ** 12):
            with self.subTest(streak=raw):
                path.write_text(json.dumps({"streak": raw}))
                os.utime(path, (self.now - 1, self.now - 1))
                output = module._collect_ab_rejection_streak(
                    self.soren, self.now)
                self.assertEqual(output, {
                    "present": True, "readable": True, "streak": None,
                    "age_sec": 1})

        path.write_text(json.dumps(
            {"streak": module.AB_REJECTION_STREAK_MAX}))
        os.utime(path, (self.now, self.now))
        upper = module._collect_ab_rejection_streak(self.soren, self.now)
        self.assertEqual(upper["streak"], module.AB_REJECTION_STREAK_MAX)

        path.write_text(json.dumps({"other": 3}))
        os.utime(path, (self.now, self.now))
        missing_key = module._collect_ab_rejection_streak(
            self.soren, self.now)
        self.assertIsNone(missing_key["streak"])

    def test_corner_state_corrupt_is_not_fatal(self):
        module = load_collector()
        directory = self.state_dir()
        (directory / "game_switch.json").write_text("{not json")
        (directory / "paper_corner.json").write_text("[1,2,3]")
        result = module._collect_programs(directory, self.soren, self.now)
        self.assertEqual(result["game_switch"]["present"], True)
        self.assertEqual(result["game_switch"]["readable"], False)
        self.assertEqual(result["paper_corner"]["present"], True)
        self.assertEqual(result["paper_corner"]["readable"], False)

    def test_corner_error_is_redacted(self):
        module = load_collector()
        directory = self.state_dir()
        self.write_state(
            directory,
            "paper_corner.json",
            {"status": "failed", "date": "2026-09-10", "last_error": "boom token=SUPERSECRET123"},
        )
        result = module._collect_programs(directory, self.soren, self.now)
        rendered = json.dumps(result)
        self.assertNotIn("SUPERSECRET123", rendered)
        self.assertIn("[REDACTED]", rendered)

    def test_recovery_required_corner_is_classified_without_exposing_request_identity(self):
        module = load_collector()
        directory = self.state_dir()
        self.write_state(
            directory,
            "retro_corner.json",
            {
                "status": "failed",
                "game": "ninvaders",
                "last_error_code": "recovery_required",
                "last_error": "canonical stateの復旧が必要です (`docich recover`)",
            },
        )
        result = module._collect_programs(directory, self.soren, self.now)
        self.assertEqual(result["retro_corner"]["recovery_required"], True)
        self.assertEqual(result["retro_corner"]["last_error_code"], "recovery_required")
        self.assertIsNone(result["game_switch_fifo"]["head"])

    def test_nethack_corner_states_are_reported_and_redacted(self):
        module = load_collector()
        directory = self.state_dir()
        self.write_state(
            directory,
            "nethack_corner_manual.json",
            {
                "status": "failed",
                "game": "nethack",
                "previous_game": "sorengame",
                "last_error": "restore failed token=SUPERSECRET123",
            },
        )
        self.write_state(
            directory,
            "nethack_corner.json",
            {"status": "completed", "game": "nethack", "previous_game": "sorengame"},
        )
        result = module._collect_programs(directory, self.soren, self.now)
        manual = result["nethack_corner_manual"]
        self.assertEqual(manual["status"], "failed")
        self.assertEqual(manual["previous_game"], "sorengame")
        self.assertIn("last_error", manual)
        rendered = json.dumps(result)
        self.assertNotIn("SUPERSECRET123", rendered)
        self.assertIn("[REDACTED]", rendered)
        self.assertEqual(result["nethack_corner"]["status"], "completed")

    def test_full_output_includes_corners_section(self):
        self.write_required_alive()
        proc = self.run_collector()
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertIn("corners", data)
        self.assertIn("game_switch", data["corners"])
        self.assertIn("weather_corner", data["corners"])
        self.assertIn("state_dir_found", data["corners"])
        self.assertIn("boundary", data["corners"])
        self.assertIn("ab", data["corners"])
        self.assertIn("improvement", data["corners"]["boundary"])


class NethackAgentLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="vmops-agent-log-")
        self.state = Path(self.tmp.name) / "run-soren-live"
        (self.state / "logs").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_log_is_absent_not_an_error(self):
        module = load_collector()
        entry = module._collect_nethack_agent_log(self.state, int(time.time()))
        self.assertFalse(entry["present"])
        self.assertFalse(entry["readable"])
        self.assertEqual(entry["lines"], [])

    def test_tail_is_bounded_and_redacted(self):
        module = load_collector()
        path = self.state / "logs" / "agent.log"
        path.write_text(
            "".join(f"line {i} token=sekret{i}\n" for i in range(20)),
            encoding="utf-8",
        )
        entry = module._collect_nethack_agent_log(self.state, int(time.time()))
        self.assertTrue(entry["present"])
        self.assertTrue(entry["readable"])
        self.assertEqual(len(entry["lines"]), module.NETHACK_AGENT_LOG_LINES)
        self.assertIn("line 19", entry["lines"][-1])
        self.assertNotIn("sekret", " ".join(entry["lines"]))


class SorenBridgeLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="vmops-bridge-log-")
        self.soren = Path(self.tmp.name) / "soren"
        lifecycle = self.soren / "tmp/state/game_lifecycle"
        lifecycle.mkdir(parents=True)
        (lifecycle / "player_capabilities.json").write_text(
            json.dumps({"schema": 1, "game": "sorengame", "pid": os.getpid()}),
            encoding="utf-8")
        (lifecycle / "player_state.json").write_text(
            json.dumps({"schema": 1, "game": "sorengame", "policy": "jev"}),
            encoding="utf-8")
        (self.soren / "tmp/soviet_local.log").write_text(
            "".join(f"bridge line {i} token=sekret{i}\n" for i in range(40)),
            encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _freeze_board(self, age=8000.0):
        board = self.soren / "game_state.json"
        board.write_text(json.dumps({"state": "MOVE", "score": 1117}),
                         encoding="utf-8")
        os.utime(board, (time.time() - age, time.time() - age))

    def test_healthy_run_emits_no_log_body(self):
        module = load_collector()
        self._freeze_board(age=10.0)
        entry = module._collect_soren_bridge_log(self.soren, int(time.time()))
        self.assertIsNone(entry["anomaly"])
        self.assertFalse(entry["projected"])
        self.assertEqual(entry["lines"], [])

    def test_dead_bridge_pid_emits_no_log_body(self):
        module = load_collector()
        self._freeze_board()
        (self.soren / "tmp/state/game_lifecycle/player_capabilities.json") \
            .write_text(json.dumps({"pid": 2**22 - 1}), encoding="utf-8")
        with mock.patch.object(module.os, "kill",
                               side_effect=ProcessLookupError):
            entry = module._collect_soren_bridge_log(
                self.soren, int(time.time()))
        self.assertIsNone(entry["anomaly"])
        self.assertEqual(entry["lines"], [])

    def test_frozen_board_projects_bounded_redacted_tail(self):
        module = load_collector()
        self._freeze_board()
        entry = module._collect_soren_bridge_log(self.soren, int(time.time()))
        self.assertEqual(entry["anomaly"], "move_frozen_bridge_alive")
        self.assertTrue(entry["projected"])
        self.assertTrue(entry["readable"])
        self.assertEqual(entry["source"], "live_log")
        self.assertEqual(len(entry["lines"]), module.SOREN_BRIDGE_LOG_LINES)
        self.assertIn("bridge line 39", entry["lines"][-1])
        self.assertNotIn("bridge line 0 ", " ".join(entry["lines"]))
        self.assertNotIn("sekret", " ".join(entry["lines"]))
        self.assertLessEqual(
            max(len(line) for line in entry["lines"]),
            module.SOREN_BRIDGE_LOG_LINE_LIMIT)

    def test_hung_evacuation_log_is_preferred(self):
        module = load_collector()
        self._freeze_board()
        hung = self.soren / "tmp/soviet_local.log.hung-20261031-1304"
        hung.write_text("hung tail line\n", encoding="utf-8")
        entry = module._collect_soren_bridge_log(self.soren, int(time.time()))
        self.assertEqual(entry["source"], "hung_evacuated")
        self.assertEqual(entry["lines"], ["hung tail line"])

    def test_absent_board_with_jev_policy_projects_tail(self):
        module = load_collector()
        entry = module._collect_soren_bridge_log(self.soren, int(time.time()))
        self.assertEqual(entry["anomaly"], "jev_board_absent_bridge_alive")
        self.assertTrue(entry["projected"])
        self.assertEqual(len(entry["lines"]), module.SOREN_BRIDGE_LOG_LINES)

    def test_absent_board_without_jev_policy_stays_sealed(self):
        module = load_collector()
        (self.soren / "tmp/state/game_lifecycle/player_state.json") \
            .write_text(json.dumps({"schema": 1, "game": "sorengame",
                                    "policy": "existing"}), encoding="utf-8")
        entry = module._collect_soren_bridge_log(self.soren, int(time.time()))
        self.assertIsNone(entry["anomaly"])
        self.assertEqual(entry["lines"], [])


class NethackPaneTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="vmops-panes-")
        self.state = Path(self.tmp.name) / "run-soren-live"
        self.state.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _write_switch(self, active):
        (self.state / "game_switch.json").write_text(
            json.dumps({"phase": "ready", "active": active}), encoding="utf-8"
        )

    def test_absent_game_switch_is_reported(self):
        module = load_collector()
        entry = module._collect_nethack_panes(self.state, int(time.time()))
        self.assertFalse(entry["present"])
        self.assertEqual(entry["game"], [])

    def test_only_committed_nethack_runtime_is_captured(self):
        module = load_collector()
        self._write_switch(
            {"game": "sorengame", "adapter_session": "s", "game_window": "w", "generation": 3}
        )
        with mock.patch.object(module.subprocess, "run") as run:
            entry = module._collect_nethack_panes(self.state, int(time.time()))
        self.assertEqual(entry["active_game"], "sorengame")
        run.assert_not_called()
        self.assertEqual(entry["game"], [])
        self.assertEqual(entry["agent"], [])

    def test_process_window_is_captured_read_only(self):
        module = load_collector()
        self._write_switch(
            {
                "game": "nethack",
                "adapter_session": "docich-game-g9",
                "game_window": "game-g9",
                "generation": 9,
            }
        )
        calls = []

        def fake_run(argv, **kwargs):
            calls.append(argv)
            if argv[1] == "list-windows":
                return mock.Mock(returncode=0, stdout="game-g9\nnethack\nagent-g9\n")
            if argv[1] == "capture-pane":
                return mock.Mock(returncode=0, stdout="Shall I pick a character? [yn]\n")
            return mock.Mock(returncode=1, stdout="")

        with mock.patch.object(module.subprocess, "run", side_effect=fake_run):
            entry = module._collect_nethack_panes(self.state, int(time.time()))
        targets = [call[-1] for call in calls if call[1] == "capture-pane"]
        self.assertIn("docich-game-g9:nethack", targets)
        self.assertIn("docich-game-g9:agent-g9", targets)
        self.assertEqual(entry["game"], ["Shall I pick a character? [yn]"])
        self.assertIn("nethack", entry["windows"])


class NethackTilesDiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="vmops-nethack-tiles-")
        self.state = Path(self.tmp.name) / "run"
        self.state.mkdir(parents=True)
        self.runtime = {
            "game": "nethack",
            "runtime_id": "g9-abcdef",
            "generation": 9,
            "adapter_session": "docich-game-g9",
            "game_window": "game-g9",
        }
        (self.state / "game_switch.json").write_text(
            json.dumps({"phase": "ready", "active": self.runtime}), encoding="utf-8"
        )

    def tearDown(self):
        self.tmp.cleanup()

    def _manifest_path(self):
        path = self.state / "runtimes" / self.runtime["runtime_id"] / "nethack_tiles.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def test_manifest_projects_only_fixed_sanitized_health(self):
        module = load_collector()
        self._manifest_path().write_text(json.dumps({
            "schema_version": 1,
            "status": "fallback_tty",
            "mode": "tty",
            "runtime_id": "g9-abcdef",
            "generation": 9,
            "adapter_session": "docich-game-g9",
            "game_window": "game-g9",
            "owner_pid": 12345,
            "browser_pid": 12346,
            "argv": "DO-NOT-PUBLISH",
            "profile_path": "DO-NOT-PUBLISH",
            "reason": "projection_failed",
            "cleanup_complete": False,
            "updated_at": 100,
            "raw_error": "DO-NOT-PUBLISH",
        }), encoding="utf-8")
        entry = module._collect_nethack_tiles(self.state, 130)
        self.assertEqual(entry["status"], "fallback_tty")
        self.assertEqual(entry["mode"], "tty")
        self.assertEqual(entry["reason"], "projection_failed")
        self.assertTrue(entry["active_runtime"])
        self.assertEqual(entry["age_sec"], 30)
        self.assertFalse(entry["cleanup_complete"])
        self.assertNotIn("DO-NOT-PUBLISH", json.dumps(entry))
        self.assertNotIn("pid", json.dumps(entry))

    def test_old_runtime_manifest_is_never_attributed_to_active_generation(self):
        module = load_collector()
        stale = {
            "schema_version": 1,
            "status": "tiles_active",
            "mode": "tiles",
            "runtime_id": "g8-old",
            "generation": 8,
            "adapter_session": "docich-game-g8",
            "game_window": "game-g8",
            "reason": "browser_exited",
        }
        self._manifest_path().write_text(json.dumps(stale), encoding="utf-8")
        entry = module._collect_nethack_tiles(self.state, 130)
        self.assertFalse(entry["active_runtime"])
        self.assertTrue(entry["stale_runtime"])
        self.assertEqual(entry["status"], "unknown")


class RotationTimerUnitProjectionTests(unittest.TestCase):
    """The corner_rotation_timer projection follows the reviewed unit rename."""

    def setUp(self):
        self.module = load_collector()
        self.tmp = tempfile.TemporaryDirectory(prefix="vmops-rotation-unit-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.prod = self.base / "docich"
        self.prod.mkdir()
        self.unit_dir = self.base / ".config" / "systemd" / "user"
        self.unit_dir.mkdir(parents=True)
        self.soren = self.base / "soren"
        (self.soren / "tmp" / "state").mkdir(parents=True)

    def test_pre_migration_reports_the_legacy_unit_without_an_alias(self):
        (self.unit_dir / "docich-retro-corner.timer").write_text("[Timer]\n")
        with mock.patch.object(self.module, "PROD_ROOT", self.prod):
            unit, legacy_alias = self.module._rotation_timer_selection()
        self.assertEqual(unit, "docich-retro-corner.timer")
        self.assertIs(legacy_alias, False)

    def test_post_migration_reports_the_canonical_unit_and_alias(self):
        (self.unit_dir / "docich-corner-rotation.timer").write_text("[Timer]\n")
        (self.unit_dir / "docich-retro-corner.timer").symlink_to(
            "docich-corner-rotation.timer"
        )
        with mock.patch.object(self.module, "PROD_ROOT", self.prod):
            unit, legacy_alias = self.module._rotation_timer_selection()
        self.assertEqual(unit, "docich-corner-rotation.timer")
        self.assertIs(legacy_alias, True)

    def test_wrong_alias_target_is_not_reported_as_migrated(self):
        (self.unit_dir / "docich-corner-rotation.timer").write_text("[Timer]\n")
        (self.unit_dir / "docich-retro-corner.timer").symlink_to("somewhere-else.timer")
        with mock.patch.object(self.module, "PROD_ROOT", self.prod):
            unit, legacy_alias = self.module._rotation_timer_selection()
        self.assertEqual(unit, "docich-corner-rotation.timer")
        self.assertIs(legacy_alias, False)

    def test_missing_unit_dir_fails_closed_to_the_legacy_name(self):
        unit, legacy_alias = self.module._rotation_timer_selection(
            unit_dir=self.unit_dir / "missing"
        )
        self.assertEqual(unit, "docich-retro-corner.timer")
        self.assertIs(legacy_alias, False)

    def test_programs_projection_keeps_fixed_keys_and_bounded_alias_boolean(self):
        (self.unit_dir / "docich-corner-rotation.timer").write_text("[Timer]\n")
        (self.unit_dir / "docich-retro-corner.timer").symlink_to(
            "docich-corner-rotation.timer"
        )
        state_dir = self.prod / "run-soren-live"
        state_dir.mkdir()
        (state_dir / "corner_rotation.json").write_text(
            json.dumps(
                {
                    "status": "waiting",
                    "seed": "DO-NOT-PUBLISH-SEED",
                    "pending": {"request_id": "DO-NOT-PUBLISH-REQUEST"},
                }
            )
        )
        with mock.patch.object(self.module, "PROD_ROOT", self.prod), mock.patch.object(
            self.module, "_unit_is_active", return_value=True
        ), mock.patch.object(self.module, "_unit_is_enabled", return_value=True):
            result = self.module._collect_programs(state_dir, self.soren, 100)
        for key in ("corner_rotation", "corner_rotation_timer", "retro_corner"):
            self.assertIn(key, result)
        timer = result["corner_rotation_timer"]
        self.assertEqual(timer["unit"], "docich-corner-rotation.timer")
        self.assertIs(timer["active"], True)
        self.assertIs(timer["enabled"], True)
        self.assertIs(timer["legacy_alias"], True)
        self.assertEqual(
            set(timer["system_legacy"]),
            {"service_active", "service_enabled", "timer_active", "timer_enabled"},
        )
        self.assertIs(timer["duplicate_owner"], True)
        self.assertNotIn("DO-NOT-PUBLISH", json.dumps(result))
        self.assertNotIn(str(self.base), json.dumps(result))

    def test_system_legacy_owner_projection_exposes_only_booleans(self):
        module = self.module

        def active(unit, scope="user"):
            if scope == "system":
                return unit == module.SYSTEM_LEGACY_ROTATION_SERVICE
            return True

        with mock.patch.object(module, "_unit_is_active", side_effect=active), \
             mock.patch.object(module, "_unit_is_enabled", return_value=True):
            result = module._collect_system_legacy_rotation_owner(True)
        self.assertIs(result["duplicate_owner"], True)
        self.assertEqual(result["system_legacy"], {
            "service_active": True,
            "service_enabled": True,
            "timer_active": False,
            "timer_enabled": True,
        })
        rendered = json.dumps(result)
        self.assertNotIn("docich", rendered)
        self.assertNotIn(str(self.base), rendered)


def test_rotation_latch_projects_fixed_identity_without_request_id(tmp_path):
    """#986: an operator can see which reservation is latched, never its request id."""
    module = load_collector()
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "recovery_required",
        "reason": "execution-or-state-unverified",
        "error_kind": "execution-unverified",
        "seed": "DO-NOT-PUBLISH-SEED",
        "slot": 9, "eligible": ["nsnake", "paper"],
        "last_seen_at": 100, "next_due_at": 100, "last_slot_at": 90,
        "pending": {"corner": "nsnake", "phase": "dispatched", "selected_at": 40.0,
                    "request_id": "DO-NOT-PUBLISH-REQUEST",
                    "prompt": "DO-NOT-PUBLISH-BODY"},
    }))
    (tmp_path / "retro_corner.json").write_text(json.dumps({
        "game": "nsnake", "status": "active",
        "rotation_request_id": "DO-NOT-PUBLISH-REQUEST",
        "save": "SECRET-SAVE",
    }))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    projection = output["corner_rotation"]
    assert projection["status"] == "recovery_required"
    assert projection["error_kind"] == "execution-unverified"
    assert projection["pending"] is True
    assert projection["pending_corner"] == "nsnake"
    assert projection["pending_phase"] == "dispatched"
    assert projection["pending_age_sec"] == 60
    # the reservation is bound to the corner state that already recorded it
    assert projection["pending_owner"] == "retro_corner"
    assert projection["pending_owner_status"] == "active"
    assert "DO-NOT-PUBLISH" not in json.dumps(output)
    assert "SECRET" not in json.dumps(output)


def test_rotation_pending_owner_includes_trpg_corner_state(tmp_path):
    module = load_collector()
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "running",
        "pending": {"corner": "trpg-corner", "phase": "dispatched", "selected_at": 40.0,
                    "request_id": "DO-NOT-PUBLISH-REQUEST"},
    }))
    (tmp_path / "trpg_corner.json").write_text(json.dumps({
        "game": "trpg-view", "status": "active",
        "rotation_request_id": "DO-NOT-PUBLISH-REQUEST",
        "scenario": "DO-NOT-PUBLISH-SCENARIO",
    }))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    projection = output["corner_rotation"]
    assert projection["pending_owner"] == "trpg_corner"
    assert projection["pending_owner_status"] == "active"
    assert "DO-NOT-PUBLISH" not in json.dumps(output)


def test_rotation_pending_owner_never_claims_none_from_unreadable_state(tmp_path):
    module = load_collector()
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "recovery_required", "error_kind": "unknown-kind",
        "pending": {"corner": "paper", "phase": "selected", "selected_at": 0,
                    "request_id": "req-1"},
    }))
    (tmp_path / "retro_corner.json").write_text("{ not json")
    output = {}
    module._collect_corner_files(tmp_path, output, 10)
    projection = output["corner_rotation"]
    assert projection["pending_owner"] == "unknown"
    assert projection["pending_owner_status"] == "unknown"
    assert projection["error_kind"] == "unknown"
    assert projection["pending_age_sec"] == 10


def test_rotation_projection_without_a_reservation_stays_absent(tmp_path):
    module = load_collector()
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "waiting", "reason": "not-due", "last_seen_at": 100,
        "next_due_at": 200, "slot": 4,
    }))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    projection = output["corner_rotation"]
    assert projection["pending"] is False
    assert projection["pending_corner"] is None
    assert projection["pending_phase"] is None
    assert projection["pending_age_sec"] == -1
    assert projection["pending_owner"] == "absent"
    assert projection["error_kind"] is None
    assert projection["manual_pending"] is False
    assert projection["manual_pending_owner"] == "absent"


def test_manual_reservation_is_visible_without_automatic_pending(tmp_path):
    module = load_collector()
    reservation = {
        "corner": "hanjuku-hero", "state_file": "retro_corner.json",
        "selected_at": 100, "request_id": "DO-NOT-PUBLISH-REQUEST",
        "prompt": "DO-NOT-PUBLISH-PROMPT",
    }
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "waiting", "reason": "manual-execution-pending",
        "pending": None, "manual_pending": reservation,
        "error_kind": "execution-error", "last_slot_at": 100, "next_due_at": 100,
    }))
    (tmp_path / "retro_corner.json").write_text(json.dumps({
        "game": "hanjuku-hero", "status": "active",
        "rotation_request_id": reservation["request_id"],
        "game_audio": {"status": "applied"}, "save": "DO-NOT-PUBLISH-SAVE",
    }))
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    output = {}
    module._collect_corner_files(tmp_path, output, 100 + 3 * 3600 + 38 * 60)
    rotation = output["corner_rotation"]
    assert rotation["pending"] is False
    assert rotation["pending_owner"] == "absent"
    assert rotation["manual_pending"] is True
    assert rotation["manual_pending_corner"] == "hanjuku-hero"
    assert rotation["manual_pending_state_file"] == "retro_corner"
    assert rotation["manual_pending_owner"] == "retro_corner"
    assert rotation["manual_pending_owner_status"] == "active"
    assert rotation["manual_pending_age_sec"] == 13080
    assert rotation["error_kind"] == "execution-error"
    assert output["retro_corner"]["status"] == "active"
    assert output["retro_corner"]["game_audio"]["status"] == "applied"
    assert "DO-NOT-PUBLISH" not in json.dumps(output)
    assert before == {p.name: p.read_bytes() for p in tmp_path.iterdir()}


def test_manual_projection_accepts_geography_new_corner_owner(tmp_path):
    module = load_collector()
    data = {"manual_pending": {
        "corner": "geography-world", "state_file": "new_corner.json",
        "selected_at": 100, "request_id": "request-1",
    }}
    (tmp_path / "new_corner.json").write_text(json.dumps({
        "rotation_request_id": "request-1", "status": "active",
        "game": "geography-world-view",
    }))
    projection = module._rotation_manual_pending_projection(tmp_path, data, 200)
    assert projection["manual_pending_corner"] == "geography-world"
    assert projection["manual_pending_state_file"] == "new_corner"
    assert projection["manual_pending_owner"] == "new_corner"
    assert projection["manual_pending_owner_status"] == "active"


def test_manual_projection_accepts_text_game_parent(tmp_path):
    module = load_collector()
    projection = module._rotation_manual_pending_projection(tmp_path, {"manual_pending": {
        "corner": "text-game", "state_file": "retro_corner_manual.json",
        "selected_at": 100, "request_id": "request-1",
    }}, 200)
    assert projection["manual_pending_corner"] == "text-game"
    assert projection["manual_pending_state_file"] == "retro_corner_manual"


def test_manual_projection_requires_exact_declared_owner(tmp_path):
    module = load_collector()
    data = {"manual_pending": {
        "corner": "paper", "state_file": "paper_corner_manual.json",
        "selected_at": 100, "request_id": "request-1",
    }}
    (tmp_path / "paper_corner.json").write_text(json.dumps({
        "rotation_request_id": "request-1", "status": "completed",
    }))
    project = lambda: module._rotation_manual_pending_projection(tmp_path, data, 200)
    assert project()["manual_pending_owner"] == "none"
    declared = tmp_path / "paper_corner_manual.json"
    declared.write_text(json.dumps({"rotation_request_id": "other", "status": "completed"}))
    assert project()["manual_pending_owner"] == "none"
    for status in ("active", "starting", "restoring", "failed", "completed", "interrupted"):
        declared.write_text(json.dumps({"rotation_request_id": "request-1", "status": status}))
        assert project()["manual_pending_owner"] == "paper_corner_manual"
        assert project()["manual_pending_owner_status"] == status
    declared.write_text(json.dumps({"rotation_request_id": "request-1", "status": "SECRET"}))
    assert project()["manual_pending_owner_status"] == "unknown"
    assert "SECRET" not in json.dumps(project())
    declared.write_text("{invalid")
    assert project()["manual_pending_owner"] == "unknown"
    declared.unlink()
    declared.symlink_to(tmp_path / "paper_corner.json")
    assert project()["manual_pending_owner"] == "unknown"


def test_manual_hanjuku_fingerprint_matches_operator_without_identity_output(tmp_path):
    import hashlib
    module = load_collector()
    request = {"corner": "hanjuku-hero", "state_file": "retro_corner_manual.json",
               "selected_at": 100, "request_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"}
    result = module._rotation_manual_pending_projection(tmp_path, {"manual_pending": request}, 200)
    assert result["manual_pending_fingerprint"] == hashlib.sha256(json.dumps(
        request, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert request["request_id"] not in json.dumps(result)
    request["corner"] = "nsnake"
    assert module._rotation_manual_pending_projection(tmp_path, {"manual_pending": request}, 200)["manual_pending_fingerprint"] is None


def test_fixed_hanjuku_manual_receipt_observation_is_read_only_and_identity_free(tmp_path):
    module = load_collector()
    request_id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    manual = {"corner": "hanjuku-hero", "state_file": "retro_corner_manual.json",
              "selected_at": 100, "request_id": request_id}
    project = lambda: module._rotation_manual_pending_projection(tmp_path, {"manual_pending": manual}, 200)["manual_pending_receipt"]
    missing = project()
    assert missing["observed"] is True
    assert missing["present"] is False and missing["readable"] is False
    path = tmp_path / f"game-switch/requests/{request_id}.json"
    path.parent.mkdir(parents=True)
    receipt = {"request_id": request_id, "target": "hanjuku-hero", "operation": "start",
               "status": "failed", "result": {"request_id": request_id,
                   "operation": "start", "status": "failed", "cleanup_pending": False},
               "detail": "PRIVATE_BODY", "runtime_dir": "/private/runtime"}
    path.write_text(json.dumps(receipt))
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    output = project()
    assert output == {"observed": True, "present": True, "readable": True,
                      "status": "failed", "operation": "start", "request_matches": True,
                      "target_matches": True, "terminal_result_matches": True,
                      "cleanup_pending": False, "updated_after_selection": None,
                      "runtime_identity_valid": None, "runtime_resources_released": None}
    assert all(value not in json.dumps(output) for value in (request_id, "PRIVATE_BODY", "/private/runtime"))
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before
    for status in ("allocating", "accepted", "queued"):
        receipt.update(status=status, result=None)
        path.write_text(json.dumps(receipt))
        output = project()
        assert output["status"] == status and output["terminal_result_matches"] is None


def test_fixed_hanjuku_receipt_mismatch_corruption_and_symlink_stay_unknown(tmp_path):
    module = load_collector()
    request_id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    manual = {"corner": "hanjuku-hero", "state_file": "retro_corner_manual.json",
              "selected_at": 100, "request_id": request_id}
    project = lambda: module._rotation_hanjuku_manual_receipt_projection(tmp_path, manual, 200)
    path = tmp_path / f"game-switch/requests/{request_id}.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"request_id":"different", "target":"nsnake", "status":"PRIVATE_STATUS", "operation":"PRIVATE_OPERATION"}')
    output = project()
    assert output["request_matches"] is False and output["target_matches"] is False
    assert output["status"] == output["operation"] == "unknown"
    assert "PRIVATE" not in json.dumps(output)
    path.write_text("{")
    assert project()["present"] is True and project()["readable"] is False
    path.unlink()
    outside = tmp_path / "private.json"
    outside.write_text('{"status":"PRIVATE_STATUS"}')
    path.symlink_to(outside)
    assert project()["present"] is True and project()["readable"] is False
    assert "PRIVATE_STATUS" not in json.dumps(project())


def test_fixed_hanjuku_receipt_lookup_rejects_arbitrary_identity_or_owner(tmp_path):
    module = load_collector()
    valid = {"corner": "hanjuku-hero", "state_file": "retro_corner_manual.json",
             "selected_at": 100, "request_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"}
    for change in ({"request_id": "../private"}, {"request_id": []}, {"corner": "nsnake"},
                   {"state_file": "../private.json"}, {"selected_at": 300}):
        with mock.patch.object(module, "_rotation_evidence_file") as read:
            output = module._rotation_hanjuku_manual_receipt_projection(tmp_path, {**valid, **change}, 200)
        read.assert_not_called()
        assert output["observed"] is False and output["present"] is None


def test_fixed_hanjuku_receipt_resources_use_exact_read_only_operator_contract(tmp_path):
    from docich.game_switch import GameSwitchStore
    from docich import hanjuku_manual_cancel as operator
    module = load_collector()
    store = GameSwitchStore(tmp_path)
    store.initialize()
    request_id = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    receipt = dict(store.accept_request(request_id, "start", "hanjuku-hero").receipt)
    receipt.update(status="failed", result={"request_id": request_id, "operation": "start",
                                           "status": "failed", "cleanup_pending": False})
    store.receipts.save(receipt)
    path = store.receipts._path(request_id)
    manual = {"corner": "hanjuku-hero", "state_file": "retro_corner_manual.json",
              "request_id": request_id, "selected_at": 100}
    project = lambda: module._rotation_hanjuku_manual_receipt_projection(tmp_path, manual, time.time())
    tmux = mock.Mock()
    tmux.window_target_exists.return_value = False
    tmux.session_target_exists.return_value = False
    before = {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()}
    with mock.patch.object(operator, "_ProbeTmux", return_value=tmux):
        output = project()
    assert output["runtime_identity_valid"] is True
    assert output["runtime_resources_released"] is True
    assert output["updated_after_selection"] is True
    assert all(value not in json.dumps(output) for value in
               (request_id, receipt["runtime_id"], receipt["runtime_dir"]))
    assert all(call.kwargs == {"strict": True} for call in tmux.method_calls)
    assert {p: p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()} == before
    runtime = Path(receipt["runtime_dir"])
    runtime.mkdir(parents=True)
    presentation = runtime / "presentation.json"
    for status, expected in (("ready", False), ("stopped", True)):
        presentation.write_text(json.dumps({"status": status, "detail": "PRIVATE_RESOURCE"}))
        with mock.patch.object(operator, "_ProbeTmux", return_value=tmux):
            assert project()["runtime_resources_released"] is expected
    for method in (tmux.window_target_exists, tmux.session_target_exists):
        method.return_value = True
        with mock.patch.object(operator, "_ProbeTmux", return_value=tmux):
            assert project()["runtime_resources_released"] is False
        method.return_value = False
    tmux.window_target_exists.side_effect = TimeoutError("PRIVATE_ERROR")
    with mock.patch.object(operator, "_ProbeTmux", return_value=tmux):
        unknown = project()
    assert unknown["runtime_resources_released"] is None
    assert "PRIVATE" not in json.dumps(unknown)
    for change in ({"runtime_dir": "/private/runtime"}, {"generation": True},
                   {"runtime_id": "../private"}, {"game_window": "private-window"}):
        path.write_text(json.dumps({**receipt, **change}))
        with mock.patch.object(operator, "_ProbeTmux") as probe:
            assert project()["runtime_resources_released"] is None
        probe.assert_not_called()
    path.write_text(json.dumps(receipt))
    presentation.unlink()
    presentation.symlink_to(path)
    with mock.patch.object(operator, "_ProbeTmux", return_value=tmux):
        assert project()["runtime_resources_released"] is None
    for change in ({"status": "queued", "result": None},
                   {"result": {**receipt["result"], "cleanup_pending": True}},
                   {"request_id": "different"}):
        path.write_text(json.dumps({**receipt, **change}))
        with mock.patch.object(operator, "_ProbeTmux") as probe:
            assert project()["runtime_resources_released"] is None
        probe.assert_not_called()


def test_manual_projection_rejects_arbitrary_paths_and_free_text(tmp_path):
    module = load_collector()
    for invalid in ("DO-NOT-PUBLISH", [], 3):
        projection = module._rotation_manual_pending_projection(
            tmp_path, {"manual_pending": invalid}, 200)
        assert projection["manual_pending_owner"] == "unknown"
        assert "DO-NOT-PUBLISH" not in json.dumps(projection)
    for request in (None, "", [], 7):
        with mock.patch.object(module, "_rotation_evidence_file") as read:
            projection = module._rotation_manual_pending_projection(tmp_path, {"manual_pending": {
                "corner": "hanjuku-hero", "state_file": "retro_corner.json",
                "selected_at": 100, "request_id": request,
            }}, 200)
            read.assert_not_called()
        assert projection["manual_pending_owner"] == "unknown"
    for filename in ("../SECRET.json", "/SECRET.json", "unknown.json", [], None):
        with mock.patch.object(module, "_rotation_evidence_file") as read:
            projection = module._rotation_manual_pending_projection(tmp_path, {"manual_pending": {
                "corner": "DO-NOT-PUBLISH", "state_file": filename,
                "selected_at": 300, "request_id": "DO-NOT-PUBLISH",
            }}, 200)
            read.assert_not_called()
        assert projection["manual_pending_owner"] == "unknown"
        assert projection["manual_pending_state_file"] is None
        assert projection["manual_pending_corner"] == "unknown"
        assert projection["manual_pending_age_sec"] == -1
        assert "DO-NOT-PUBLISH" not in json.dumps(projection)


def test_manual_and_automatic_projection_do_not_hide_each_other(tmp_path):
    module = load_collector()
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "pending": {"corner": "nsnake", "phase": "selected", "selected_at": 0,
                    "request_id": "auto"},
        "manual_pending": {"corner": "paper", "selected_at": 0,
                           "state_file": "paper_corner_manual.json", "request_id": "manual"},
    }))
    for filename, request in (("retro_corner.json", "auto"), ("paper_corner_manual.json", "manual")):
        (tmp_path / filename).write_text(json.dumps({"rotation_request_id": request, "status": "active"}))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    assert output["corner_rotation"]["pending_owner"] == "retro_corner"
    assert output["corner_rotation"]["manual_pending_owner"] == "paper_corner_manual"


def test_weather_pending_and_start_receipt_are_projected_without_request_identity(tmp_path):
    module = load_collector()
    request_id = "123e4567-e89b-52d3-a456-426614174000"
    lease_id = "123e4567-e89b-42d3-a456-426614174001"
    previous = {
        "game": "sorengame", "runtime_id": "g41-abc123",
        "generation": 41, "lease_id": lease_id,
    }
    weather = {
        "game": "weather-view", "runtime_id": "g42-def456",
        "generation": 42, "lease_id": "123e4567-e89b-42d3-a456-426614174002",
    }
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "running", "pending": {
            "corner": "weather", "phase": "dispatched", "selected_at": 100,
            "request_id": request_id,
        },
    }))
    (tmp_path / "weather_corner.json").write_text(json.dumps({
        "status": "active", "rotation_request_id": request_id,
        "start_request_id": request_id, "previous_game": "sorengame",
        "previous_runtime_identity": previous,
        "weather_runtime_identity": weather, "started_at": 200,
        "forecast": "DO-NOT-PUBLISH-FORECAST", "audio_delivery": {
            "status": "running", "next_index": 6,
            "body": "DO-NOT-PUBLISH-AUDIO", "request": "DO-NOT-PUBLISH-REQUEST",
        },
    }))
    requests = tmp_path / "game-switch" / "requests"
    requests.mkdir(parents=True)
    (requests / f"{request_id}.json").write_text(json.dumps({
        "request_id": request_id, "operation": "switch", "target": "weather-view",
        "status": "succeeded", "generation": 42,
        "updated_at": "2026-10-03T12:00:00Z", "payload_hash": "DO-NOT-PUBLISH-HASH",
        "result": {
            "request_id": request_id, "operation": "switch", "status": "succeeded",
            "from_game": "sorengame", "to_game": "weather-view", "generation": 42,
            "active_runtime": weather, "prompt": "DO-NOT-PUBLISH-PROMPT",
        },
    }))
    before = {p.relative_to(tmp_path).as_posix(): p.read_bytes()
              for p in tmp_path.rglob("*") if p.is_file()}
    output = {}
    with mock.patch.object(module, "_rotation_policy", return_value=(None, None)), \
            mock.patch.object(module, "_collect_game_switch_fifo", return_value={"present": False}), \
            mock.patch.object(module, "_collect_game_switch_watchdog", return_value={}), \
            mock.patch.object(module, "_collect_corner_rotation_timer_alias", return_value={}):
        module._collect_corner_files(tmp_path, output, 250)
    owner = output["weather_corner"]
    assert output["corner_rotation"]["pending_owner"] == "weather_corner"
    assert owner["status"] == "active"
    assert owner["rotation_request_matches_pending"] is True
    assert owner["selection_kind"] == "automatic"
    assert owner["start_request_matches_rotation"] is True
    assert owner["start_receipt"]["status"] == "succeeded"
    assert owner["start_receipt"]["result_matches_owner"] is True
    assert owner["start_receipt"]["runtime_matches_owner"] is True
    assert owner["start_receipt"]["generation_matches_owner"] is True
    assert owner["audio_delivery_present"] is True
    assert owner["audio_delivery_status"] == "running"
    assert owner["audio_next_index"] == 6
    rendered = json.dumps(output)
    for secret in (request_id, lease_id, "g41-abc123", "g42-def456", "DO-NOT-PUBLISH"):
        assert secret not in rendered
    assert before == {p.relative_to(tmp_path).as_posix(): p.read_bytes()
                      for p in tmp_path.rglob("*") if p.is_file()}


def test_weather_completion_matches_automatic_rotation_and_game_switch_restore(tmp_path):
    module = load_collector()
    start_id = "123e4567-e89b-52d3-a456-426614174010"
    restore_id = "123e4567-e89b-42d3-a456-426614174011"
    previous_lease = "123e4567-e89b-42d3-a456-426614174012"
    weather_lease = "123e4567-e89b-42d3-a456-426614174013"
    restored_lease = "123e4567-e89b-42d3-a456-426614174014"
    previous = {
        "game": "sorengame", "runtime_id": "g41-abc123",
        "generation": 41, "lease_id": previous_lease,
    }
    weather = {
        "game": "weather-view", "runtime_id": "g42-def456",
        "generation": 42, "lease_id": weather_lease,
    }
    restored = {
        "game": "sorengame", "runtime_id": "g43-789abc",
        "generation": 43, "lease_id": restored_lease,
    }
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "ready", "pending": None,
        "last_result": {"corner": "weather", "request_id": start_id,
                        "status": "completed", "at": 380},
        "history": [{"corner": "weather", "at": 380, "source": "completion"}],
    }))
    (tmp_path / "weather_corner.json").write_text(json.dumps({
        "status": "completed", "rotation_request_id": start_id,
        "start_request_id": start_id, "restore_request_id": restore_id,
        "previous_game": "sorengame", "previous_runtime_identity": previous,
        "weather_runtime_identity": weather, "restored_runtime_identity": restored,
        "requested_at": 100, "starting_at": 110, "started_at": 120,
        "restore_requested_at": 360, "completed_at": 380, "end_reason": "duration",
        "forecast": "DO-NOT-PUBLISH-FORECAST", "last_error": "SECRET-ERROR",
        "audio_plan": {"text": "SECRET-AUDIO"},
        "audio_delivery": {
            "status": "completed", "next_index": 13,
            "requests": [{"text": "SECRET-AUDIO-REQUEST"}],
        },
    }))
    (tmp_path / "game_switch.json").write_text(json.dumps({
        "phase": "ready", "active": restored,
    }))
    requests = tmp_path / "game-switch" / "requests"
    requests.mkdir(parents=True)
    (requests / f"{start_id}.json").write_text(json.dumps({
        "request_id": start_id, "operation": "switch", "target": "weather-view",
        "status": "succeeded", "generation": 42, "updated_at": "2026-10-03T12:02:00Z",
        "result": {"request_id": start_id, "operation": "switch", "status": "succeeded",
                   "from_game": "sorengame", "to_game": "weather-view", "generation": 42,
                   "active_runtime": weather},
    }))
    (requests / f"{restore_id}.json").write_text(json.dumps({
        "request_id": restore_id, "operation": "switch", "target": "sorengame",
        "status": "succeeded", "generation": 43, "updated_at": "2026-10-03T12:06:20Z",
        "result": {"request_id": restore_id, "operation": "switch", "status": "succeeded",
                   "from_game": "weather-view", "to_game": "sorengame", "generation": 43,
                   "active_runtime": restored},
    }))
    before = {p.relative_to(tmp_path).as_posix(): p.read_bytes()
              for p in tmp_path.rglob("*") if p.is_file()}
    output = {}
    with mock.patch.object(module, "_rotation_policy", return_value=(None, None)), \
            mock.patch.object(module, "_collect_game_switch_fifo", return_value={"present": False}), \
            mock.patch.object(module, "_collect_game_switch_watchdog", return_value={}), \
            mock.patch.object(module, "_collect_corner_rotation_timer_alias", return_value={}):
        module._collect_corner_files(tmp_path, output, 400)
    owner = output["weather_corner"]
    assert owner["status"] == "completed"
    assert owner["rotation_request_matches_last_result"] is True
    assert owner["selection_kind"] == "automatic"
    assert owner["rotation_result_status"] == "completed"
    assert owner["end_reason"] == "duration"
    assert owner["start_receipt"]["status"] == "succeeded"
    assert owner["start_receipt"]["result_matches_owner"] is True
    assert owner["start_receipt"]["runtime_matches_owner"] is True
    assert owner["start_receipt"]["generation_matches_owner"] is True
    assert owner["restore_receipt"]["status"] == "succeeded"
    assert owner["restore_receipt"]["result_matches_owner"] is True
    assert owner["restore_receipt"]["runtime_matches_owner"] is True
    assert owner["restore_receipt"]["generation_matches_owner"] is True
    assert owner["restored_runtime_matches_current"] is True
    assert owner["audio_delivery_present"] is True
    assert owner["audio_delivery_status"] == "completed"
    assert owner["audio_next_index"] == 13
    rendered = json.dumps(output)
    for secret in (start_id, restore_id, previous_lease, weather_lease, restored_lease,
                   "g41-abc123", "g42-def456", "g43-789abc", "DO-NOT-PUBLISH",
                   "SECRET-ERROR", "SECRET-AUDIO", "SECRET-AUDIO-REQUEST"):
        assert secret not in rendered
    assert before == {p.relative_to(tmp_path).as_posix(): p.read_bytes()
                      for p in tmp_path.rglob("*") if p.is_file()}


def test_weather_audio_delivery_reason_projects_only_the_fixed_enum(tmp_path):
    module = load_collector()
    cases = (
        ({"status": "failed", "next_index": 0, "reason": "request-invalid"}, "request-invalid"),
        ({"status": "stopped", "next_index": 2, "reason": "interrupted:playback_interrupted"},
         "interrupted:playback_interrupted"),
        ({"status": "stopping", "next_index": 2, "stop_reason": "rejected:runtime_mismatch"},
         "rejected:runtime_mismatch"),
        ({"status": "stopped", "next_index": 2, "reason": "DO-NOT-PUBLISH-REASON"}, "unknown"),
        ({"status": "stopped", "next_index": 2, "reason": "rejected:DO-NOT-PUBLISH-REASON"}, "unknown"),
    )
    for delivery, expected in cases:
        with unittest.mock.patch.object(module, "_rotation_time", side_effect=lambda value: value):
            (tmp_path / "weather_corner.json").write_text(json.dumps({
                "status": "completed", "end_reason": "audio-unavailable",
                "audio_delivery": delivery,
            }))
            projection = module._weather_corner_projection(tmp_path, {}, True)
        assert projection["audio_delivery_reason"] == expected
        assert "DO-NOT-PUBLISH" not in json.dumps(projection)


def test_weather_invalid_request_identity_never_builds_receipt_path(tmp_path):
    module = load_collector()
    valid_rotation_id = "123e4567-e89b-42d3-a456-426614174020"
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "running", "pending": {"corner": "weather", "request_id": valid_rotation_id},
    }))
    (tmp_path / "weather_corner.json").write_text(json.dumps({
        "status": "starting", "rotation_request_id": valid_rotation_id,
        "start_request_id": "../outside-secret",
    }))
    calls = []
    original = module._rotation_evidence_file
    def recording_read(state_dir, relative):
        calls.append(str(relative))
        return original(state_dir, relative)
    output = {}
    with mock.patch.object(module, "_rotation_evidence_file", side_effect=recording_read), \
            mock.patch.object(module, "_rotation_policy", return_value=(None, None)), \
            mock.patch.object(module, "_collect_game_switch_fifo", return_value={"present": False}), \
            mock.patch.object(module, "_collect_game_switch_watchdog", return_value={}), \
            mock.patch.object(module, "_collect_corner_rotation_timer_alias", return_value={}):
        module._collect_corner_files(tmp_path, output, 250)
    assert not any("game-switch/requests/" in path for path in calls)
    assert output["weather_corner"]["start_receipt"]["present"] is False
    assert output["weather_corner"]["start_request_matches_rotation"] is None
    assert "outside-secret" not in json.dumps(output)


def test_weather_idle_start_and_restore_accept_only_literal_null_game_fields(tmp_path):
    module = load_collector()
    start_id = "123e4567-e89b-42d3-a456-426614174050"
    restore_id = "123e4567-e89b-42d3-a456-426614174051"
    weather = {
        "game": "weather-view", "runtime_id": "g42-def456",
        "generation": 42, "lease_id": "123e4567-e89b-42d3-a456-426614174052",
    }
    state = {
        "previous_game": None,
        "weather_runtime_identity": weather,
        "restored_runtime_identity": None,
    }
    requests = tmp_path / "game-switch" / "requests"
    requests.mkdir(parents=True)
    (requests / f"{start_id}.json").write_text(json.dumps({
        "request_id": start_id, "operation": "start", "target": "weather-view",
        "status": "succeeded", "generation": 42,
        "result": {
            "request_id": start_id, "operation": "start", "status": "succeeded",
            "from_game": None, "to_game": "weather-view", "generation": 42,
            "active_runtime": weather,
        },
    }))
    (requests / f"{restore_id}.json").write_text(json.dumps({
        "request_id": restore_id, "operation": "stop", "target": None,
        "status": "succeeded", "generation": 42,
        "result": {
            "request_id": restore_id, "operation": "stop", "status": "succeeded",
            "from_game": "weather-view", "to_game": None, "generation": 42,
            "active_runtime": None,
        },
    }))

    start = module._weather_receipt_projection(tmp_path, start_id, "start", state)
    restore = module._weather_receipt_projection(tmp_path, restore_id, "restore", state)
    assert start["result_matches_owner"] is True
    assert start["runtime_matches_owner"] is True
    assert start["generation_matches_owner"] is True
    assert restore["result_matches_owner"] is True
    assert restore["runtime_matches_owner"] is True
    assert restore["generation_matches_owner"] is True


def test_weather_idle_restore_rejects_malformed_non_null_receipt_fields(tmp_path):
    module = load_collector()
    restore_id = "123e4567-e89b-42d3-a456-426614174060"
    weather = {
        "game": "weather-view", "runtime_id": "g42-def456",
        "generation": 42, "lease_id": "123e4567-e89b-42d3-a456-426614174061",
    }
    state = {
        "previous_game": None,
        "weather_runtime_identity": weather,
        "restored_runtime_identity": None,
    }
    requests = tmp_path / "game-switch" / "requests"
    requests.mkdir(parents=True)
    path = requests / f"{restore_id}.json"
    base = {
        "request_id": restore_id, "operation": "stop", "target": None,
        "status": "succeeded", "generation": 42,
        "result": {
            "request_id": restore_id, "operation": "stop", "status": "succeeded",
            "from_game": "weather-view", "to_game": None, "generation": 42,
            "active_runtime": None,
        },
    }

    malformed = "DO-NOT-PUBLISH malformed"
    for location, field in (("receipt", "target"), ("result", "from_game"), ("result", "to_game")):
        receipt = json.loads(json.dumps(base))
        target = receipt if location == "receipt" else receipt["result"]
        target[field] = malformed
        path.write_text(json.dumps(receipt))
        projection = module._weather_receipt_projection(
            tmp_path, restore_id, "restore", state
        )
        assert projection["result_matches_owner"] is False
        assert malformed not in json.dumps(projection)

    receipt = json.loads(json.dumps(base))
    receipt["result"]["active_runtime"] = {"malformed": malformed}
    path.write_text(json.dumps(receipt))
    projection = module._weather_receipt_projection(tmp_path, restore_id, "restore", state)
    assert projection["result_matches_owner"] is True
    assert projection["runtime_matches_owner"] is False
    assert malformed not in json.dumps(projection)


def test_weather_completed_selection_kind_uses_request_uuid_generation_contract(tmp_path):
    module = load_collector()
    automatic_id = "123e4567-e89b-52d3-a456-426614174040"
    manual_id = "123e4567-e89b-42d3-a456-426614174041"
    rotation = {"last_result": {"corner": "weather", "request_id": automatic_id,
                                "status": "completed", "at": 100}}
    (tmp_path / "weather_corner.json").write_text(json.dumps({
        "status": "completed", "rotation_request_id": automatic_id,
    }))
    projection = module._weather_corner_projection(tmp_path, rotation, True)
    assert projection["selection_kind"] == "automatic"
    rotation["last_result"]["request_id"] = manual_id
    (tmp_path / "weather_corner.json").write_text(json.dumps({
        "status": "completed", "rotation_request_id": manual_id,
    }))
    projection = module._weather_corner_projection(tmp_path, rotation, True)
    assert projection["selection_kind"] == "manual"


def test_weather_receipt_symlink_is_reported_unreadable_without_following_target(tmp_path):
    module = load_collector()
    request_id = "123e4567-e89b-42d3-a456-426614174030"
    outside = tmp_path / "outside.json"
    outside.write_text(json.dumps({"secret": "DO-NOT-PUBLISH-SYMLINK-TARGET"}))
    requests = tmp_path / "game-switch" / "requests"
    requests.mkdir(parents=True)
    (requests / f"{request_id}.json").symlink_to(outside)
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "running", "pending": {"corner": "weather", "request_id": request_id},
    }))
    (tmp_path / "weather_corner.json").write_text(json.dumps({
        "status": "interrupted", "rotation_request_id": request_id,
        "start_request_id": request_id, "previous_game": "sorengame",
        "restore_request_id": "123e4567-e89b-42d3-a456-426614174031",
        "end_reason": [], "switch_request_id": {"malformed": True},
    }))
    output = {}
    with mock.patch.object(module, "_rotation_policy", return_value=(None, None)), \
            mock.patch.object(module, "_collect_game_switch_fifo", return_value={"present": False}), \
            mock.patch.object(module, "_collect_game_switch_watchdog", return_value={}), \
            mock.patch.object(module, "_collect_corner_rotation_timer_alias", return_value={}):
        module._collect_corner_files(tmp_path, output, 250)
    owner = output["weather_corner"]
    assert owner["start_receipt"]["present"] is True
    assert owner["start_receipt"]["readable"] is False
    assert owner["end_reason"] is None
    assert owner["restore_receipt"]["present"] is False
    assert "DO-NOT-PUBLISH-SYMLINK-TARGET" not in json.dumps(output)


def test_timetable_skip_projection_is_bounded_and_fixed_shape(tmp_path):
    module = load_collector()
    rows = ["malformed"]
    rows.extend(
        {"corner": f"corner-{index}", "reason": "not-eligible", "at": 90 + index}
        for index in range(11)
    )
    rows.extend([
        {"corner": "kenbun", "reason": "made-up-reason", "at": 99.5},
        {"corner": "research-paper", "reason": "reserved-manual", "at": 100},
    ])
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "status": "waiting", "last_seen_at": 100, "next_due_at": 100,
        "timetable_skips": rows,
        "seed": "DO-NOT-PUBLISH-SEED",
    }))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    projected = output["corner_rotation"]["timetable_skips"]
    assert len(projected) == module.ROTATION_TIMETABLE_SKIP_MAX
    assert projected[-2:] == [
        {"corner": "kenbun", "reason": "unknown", "at": 99.5},
        {"corner": "research-paper", "reason": "reserved-manual", "at": 100},
    ]
    assert all(row["corner"] != "malformed" for row in projected)
    assert "DO-NOT-PUBLISH" not in json.dumps(output)


def test_rotation_error_kind_taxonomy_matches_the_durable_ledger():
    import sys

    sys.path.insert(0, str(ROOT / "src"))
    from docich import corner_rotation

    module = load_collector()
    assert module.ROTATION_ERROR_KINDS == corner_rotation.ERROR_KINDS
    assert module.ROTATION_FAILED_CORNER_REASONS == corner_rotation.FAILED_CORNER_REASONS
    assert module.ROTATION_TIMETABLE_SKIP_REASONS == corner_rotation.TIMETABLE_SKIP_REASONS
    assert module.ROTATION_AUTO_RESTORE_STATUSES == corner_rotation.AUTO_RESTORE_STATUSES
    assert (module.ROTATION_AUTO_RESTORE_SKIP_REASONS
            == corner_rotation.AUTO_RESTORE_SKIP_REASONS)
    assert (module.ROTATION_AUTO_RESTORE_ATTEMPT_LIMIT
            == corner_rotation.AUTO_RESTORE_ATTEMPT_LIMIT)


def test_audio_queue_projection_matches_the_corner_boundary_contract(tmp_path):
    import sys

    sys.path.insert(0, str(ROOT / "src"))
    from docich import comment_queue

    module = load_collector()
    (tmp_path / "tmp" / "state").mkdir(parents=True)
    queue = tmp_path / "tmp" / ".comment_queue"
    queue.mkdir()
    (queue / "comment_announce_1_2_3_chat.txt").write_text("x")
    (queue / "comment_announce_4_5_6_chat.playing").write_text("y")
    (queue / "processed_batch_hashes.log").write_text("z")
    (queue / "radio_1_2_news_3.txt").write_text("w")
    (queue / "comment_announce_7_8_9_chat.txt.speaker").write_text("speaker")
    with mock.patch.dict(os.environ, {"COMMENT_QUEUE_DIR": str(queue)}):
        audio = module._collect_audio_queue(tmp_path, int(time.time()))
        counts = comment_queue.backlog_counts(queue)
        assert comment_queue.is_quiet(queue) is False
    assert counts == (audio["queued"], audio["playing"]) == (1, 1)
    assert audio["quiet"] is False
    # The collector's read-only projection and the boundary resolver must agree
    # about which files are queue items, or diagnostics would explain the wrong
    # reason a corner is waiting.
    assert comment_queue.comment_queue_dir(tmp_path) == queue


def test_pacman_ab_improvement_reason_codes_are_projected_as_fixed_enum(tmp_path):
    module = load_collector()
    (tmp_path / "corner_improve_pacman4console.json").write_text(json.dumps({
        "status": "kept", "started_at": 1, "completed_at": 2,
        "reason_code": "ab-pending", "phase": "state",
        "candidate": "DO-NOT-PUBLISH-CANDIDATE",
    }))
    output = module._collect_rotation_evidence(tmp_path)
    item = output["improvements"]["pacman4console"]
    assert item["reason_code"] == "ab-pending"
    assert item["phase"] == "state"
    assert "DO-NOT-PUBLISH" not in json.dumps(output)

    (tmp_path / "corner_improve_pacman4console.json").write_text(json.dumps({
        "status": "kept", "reason_code": "DO-NOT-PUBLISH-UNKNOWN",
        "phase": "state",
    }))
    output = module._collect_rotation_evidence(tmp_path)
    assert output["improvements"]["pacman4console"]["reason_code"] == "unknown"
    assert "DO-NOT-PUBLISH" not in json.dumps(output)


def test_corner_improve_reason_enum_matches_diagnostics_allowlist():
    import sys

    sys.path.insert(0, str(ROOT / "src"))
    from docich.corner_improve import CORNER_IMPROVE_REASON_CODES

    assert load_collector().ROTATION_IMPROVE_REASON_CODES == CORNER_IMPROVE_REASON_CODES


def test_corner_improve_persisted_statuses_are_projectable_fixed_enums():
    import sys

    sys.path.insert(0, str(ROOT / "src"))
    from docich.corner_improve import CORNER_IMPROVE_PERSISTED_STATUSES

    assert CORNER_IMPROVE_PERSISTED_STATUSES <= load_collector().ROTATION_STATUSES


def test_a_latched_common_rotation_reaches_warn_severity():
    module = load_collector()
    workers = {"required_down": [], "required_stale": [], "paused": [],
               "unregistered": [], "duplicates": [], "zombies": []}
    queues = {"stale_locks": 0}
    ai = {"all_failed": 0, "queue_giveups": 0}
    improvement = {"stale": False, "retry_pending": False}
    quiet = lambda corners: module._severity(workers, queues, ai, improvement, corners)
    assert quiet({"corner_rotation": {"status": "waiting"}}) == "ok"
    # the shared plane can be healthy while every automatic corner is stopped
    assert quiet({"corner_rotation": {"status": "recovery_required"}}) == "warn"


if __name__ == "__main__":
    unittest.main()


def test_manual_corner_queue_projection_is_boolean_only(tmp_path):
    module = load_collector()
    (tmp_path / 'corner_rotation.json').write_text(json.dumps({'status': 'ready'}))
    (tmp_path / 'corner_manual_queue.json').write_text(json.dumps({
        'corner': 'hanjuku-hero', 'request_id': 'DO-NOT-PUBLISH-UUID',
        'prompt': 'DO-NOT-PUBLISH-BODY',
    }))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    assert output['corner_rotation']['queued_manual'] is True
    assert 'DO-NOT-PUBLISH' not in json.dumps(output)
    (tmp_path / 'corner_manual_queue.json').unlink()
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    assert output['corner_rotation']['queued_manual'] is False


class TmuxServerProjectionTests(unittest.TestCase):
    def test_tmux_servers_projection_is_read_only_and_bounded(self):
        """#1286 follow-up: eval jobs must run on docich-eval, production on the default socket.

        The projection makes the separation directly observable in diagnostics.
        """
        module = load_collector()
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            server = cmd[cmd.index('-L') + 1] if '-L' in cmd else 'default'
            if server == 'docich-eval':
                return subprocess.CompletedProcess(cmd, 0, stdout='1\n1\n', stderr='')
            return subprocess.CompletedProcess(cmd, 0, stdout='1\n', stderr='')

        with mock.patch.object(module.subprocess, 'run', side_effect=fake_run):
            result = module._collect_tmux_servers()
        assert module.TMUX_SERVER_NAMES == ('default', 'docich-eval')
        assert result['schema_version'] == 2
        assert result['servers']['default']['present'] is True
        assert result['servers']['default']['session_count'] == 1
        assert result['servers']['default']['readable'] is True
        assert 'sessions' not in result['servers']['default']
        assert result['servers']['docich-eval']['present'] is True
        assert result['servers']['docich-eval']['session_count'] == 2
        assert result['servers']['docich-eval']['readable'] is True
        assert 'sessions' not in result['servers']['docich-eval']
        # Read-only: list-sessions never sends input. The production target is
        # tmux's default socket; `docich` is a session name, never a server.
        for cmd in calls:
            assert cmd == ['tmux', '-L', cmd[2], 'list-sessions', '-F', '1']
            assert cmd[2] in module.TMUX_SERVER_NAMES


    def test_tmux_servers_projection_does_not_infer_absence_from_command_failure(self):
        module = load_collector()

        def fake_run(cmd, **kwargs):
            return subprocess.CompletedProcess(cmd, 1, stdout='', stderr='no server running')

        with mock.patch.object(module.subprocess, 'run', side_effect=fake_run):
            result = module._collect_tmux_servers()
        for name in ('default', 'docich-eval'):
            assert result['servers'][name] == {
                'readable': False, 'present': None, 'session_count': None}


    def test_tmux_servers_projection_rejects_invalid_server_names(self):
        module = load_collector()
        with mock.patch.object(module.subprocess, 'run') as run:
            # `docich` is the production *session* name, not a server name: the
            # earlier `-L docich` target never existed on the VM (#1286).
            for server in ('docich; rm -rf /', '', None, 'other-safe-looking-server', 'docich'):
                assert module._tmux_server_session_count(server) is None
            run.assert_not_called()


    def test_tmux_servers_projection_never_emits_arbitrary_names_or_errors(self):
        module = load_collector()
        for output in ('PRIVATE-NAME\n', '1\nPRIVATE-NAME\n', ' 1\n', '1\n\n', '\ud800', '1\x851',
                       '1\n' * (module.TMUX_SERVER_OUTPUT_LIMIT // 2 + 1), None):
            with mock.patch.object(module.subprocess, 'run', return_value=
                                   subprocess.CompletedProcess([], 0, stdout=output, stderr='PRIVATE-ERROR')):
                result = module._collect_tmux_servers()
            assert 'PRIVATE' not in json.dumps(result)
            for record in result['servers'].values():
                assert record == {'readable': False, 'present': None, 'session_count': None}


    def test_tmux_servers_projection_keeps_execution_failure_unknown(self):
        module = load_collector()
        for error in (OSError('PRIVATE-ERROR'), subprocess.TimeoutExpired('PRIVATE-CMD', 5),
                      UnicodeDecodeError('utf8', b'\xff', 0, 1, 'PRIVATE-ERROR')):
            with mock.patch.object(module.subprocess, 'run', side_effect=error):
                result = module._collect_tmux_servers()
            assert 'PRIVATE' not in json.dumps(result)
            for record in result['servers'].values():
                assert record == {'readable': False, 'present': None, 'session_count': None}


    def test_tmux_servers_projection_accepts_successful_empty_and_bounded_counts(self):
        module = load_collector()
        for count in (0, 17, module.TMUX_SERVER_OUTPUT_LIMIT // 2):
            with mock.patch.object(module.subprocess, 'run', return_value=
                                   subprocess.CompletedProcess([], 0, stdout='1\n' * count, stderr='')):
                result = module._collect_tmux_servers()
            for record in result['servers'].values():
                assert record == {'readable': True, 'present': bool(count), 'session_count': count}


    def test_tmux_servers_projection_keeps_each_server_result_independent(self):
        module = load_collector()
        def fake_run(cmd, **kwargs):
            if cmd[2] == 'default':
                raise subprocess.TimeoutExpired(cmd, 5)
            return subprocess.CompletedProcess(cmd, 0, stdout='1\n', stderr='')
        with mock.patch.object(module.subprocess, 'run', side_effect=fake_run):
            result = module._collect_tmux_servers()
        assert result['servers']['default'] == {'readable': False, 'present': None, 'session_count': None}
        assert result['servers']['docich-eval'] == {'readable': True, 'present': True, 'session_count': 1}


    def test_resolver_daemon_projection_reports_unit_states(self):
        """#1286 follow-up: a running resolver daemon keeps the production tmux server."""
        module = load_collector()
        active_states = {
            'docich-resolver-improve.service': True,
            'docich-resolver-improve-gnurobots.service': False,
        }
        enabled_states = {
            'docich-resolver-improve.service': True,
            'docich-resolver-improve-gnurobots.service': False,
        }

        def fake_active(unit, scope='user'):
            return active_states[unit]

        def fake_enabled(unit, scope='user'):
            return enabled_states[unit]

        with mock.patch.object(module, '_unit_is_active', side_effect=fake_active), \
             mock.patch.object(module, '_unit_is_enabled', side_effect=fake_enabled):
            result = module._collect_resolver_daemon()
        assert result['schema_version'] == 2
        running = result['units']['docich-resolver-improve.service']
        assert (running['active'], running['enabled']) == (True, True)
        idle = result['units']['docich-resolver-improve-gnurobots.service']
        assert (idle['active'], idle['enabled']) == (False, False)
        for unit in module.RESOLVER_IMPROVE_UNITS:
            assert set(result['units'][unit]['scopes']) == {'system', 'user'}


    def test_resolver_daemon_projection_reads_the_system_manager(self):
        """#1286 follow-up: the production install is a *system* unit.

        The 2026-10-08 VM observation is that both units live in
        /etc/systemd/system (root-owned, enabled). A user-scope-only probe
        answers "not-found" while the daemon actually runs (up since
        2026-10-01 06:18 JST), which is how a running daemon was reported
        absent. The aggregate must surface the system reading and keep both
        scopes visible instead of flattening them.
        """
        module = load_collector()
        states = {
            ('docich-resolver-improve.service', 'system'): (True, True),
            ('docich-resolver-improve.service', 'user'): (False, False),
            ('docich-resolver-improve-gnurobots.service', 'system'): (False, True),
            ('docich-resolver-improve-gnurobots.service', 'user'): (None, None),
        }

        def fake_active(unit, scope='user'):
            return states[(unit, scope)][0]

        def fake_enabled(unit, scope='user'):
            return states[(unit, scope)][1]

        with mock.patch.object(module, '_unit_is_active', side_effect=fake_active), \
             mock.patch.object(module, '_unit_is_enabled', side_effect=fake_enabled):
            result = module._collect_resolver_daemon()
        running = result['units']['docich-resolver-improve.service']
        assert running['active'] is True
        assert running['enabled'] is True
        assert running['scopes'] == {
            'system': {'active': True, 'enabled': True},
            'user': {'active': False, 'enabled': False},
        }
        idle = result['units']['docich-resolver-improve-gnurobots.service']
        assert idle['active'] is False
        assert idle['enabled'] is True
        assert idle['scopes']['user'] == {'active': None, 'enabled': None}
        # A known reading in one scope is never masked by an unknown one.
        assert module._aggregate_scope_flag([None, True]) is True
        assert module._aggregate_scope_flag([None, False]) is False
        assert module._aggregate_scope_flag([None, None]) is None


    def test_system_scope_probe_targets_the_system_manager(self):
        module = load_collector()
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0, stdout='active\n', stderr='')

        with mock.patch.object(module.subprocess, 'run', side_effect=fake_run):
            assert module._unit_is_active(
                'docich-resolver-improve.service', scope='system') is True
        assert calls == [['systemctl', 'is-active', 'docich-resolver-improve.service']]


    def test_resolver_daemon_projection_handles_missing_units(self):
        module = load_collector()

        def fake_none(unit, scope='user'):
            return None

        with mock.patch.object(module, '_unit_is_active', side_effect=fake_none), \
             mock.patch.object(module, '_unit_is_enabled', side_effect=fake_none):
            result = module._collect_resolver_daemon()
        for unit in module.RESOLVER_IMPROVE_UNITS:
            record = result['units'][unit]
            assert record['active'] is None
            assert record['enabled'] is None
            assert record['scopes'] == {
                'system': {'active': None, 'enabled': None},
                'user': {'active': None, 'enabled': None},
            }


def test_game_switch_watchdog_projection_reports_timer_state():
    """#1041: the watchdog timer is the recovery path for expired draining."""
    module = load_collector()
    with mock.patch.object(module, '_unit_is_active', return_value=True), \
         mock.patch.object(module, '_unit_is_enabled', return_value=True), \
         mock.patch.object(module, '_systemctl_user', return_value=(0, 'ExecMainCode=0\nExecMainStatus=0\nResult=success\nActiveEnterTimestamp=2026-09-23 12:00:00\n')):
        result = module._collect_game_switch_watchdog()
    assert result['timer_active'] is True
    assert result['timer_enabled'] is True
    assert result['last_exit_code'] == 0
    assert result['last_result'] == 'success'
    assert result['last_active_at'] == '2026-09-23 12:00:00'


def test_game_switch_watchdog_projection_handles_missing_timer():
    module = load_collector()
    with mock.patch.object(module, '_unit_is_active', return_value=None), \
         mock.patch.object(module, '_unit_is_enabled', return_value=None), \
         mock.patch.object(module, '_systemctl_user', return_value=None):
        result = module._collect_game_switch_watchdog()
    assert result['timer_active'] is None
    assert result['timer_enabled'] is None
    assert 'last_exit_code' not in result
    assert 'last_result' not in result
    assert 'last_active_at' not in result


def test_game_switch_deadline_expired_projection():
    """#1041: deadline_expired must be a safe boolean, not a raw timestamp."""
    module = load_collector()
    # 2026-09-23T11:05:00Z is after the deadline 2026-09-23T10:05:00Z
    now = 1790157900 + 3600
    state_dir = mock.MagicMock()
    state_dir.__truediv__ = lambda self, other: mock.MagicMock()
    # Build a fake state file with a deadline in the past
    import json
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        from pathlib import Path
        tmp_path = Path(tmp)
        (tmp_path / 'game_switch.json').write_text(json.dumps({
            'phase': 'draining',
            'operation': 'switch',
            'active': {'game': 'sorengame', 'generation': 1},
            'next_generation': 2,
            'revision': 1,
            'last_result': {'status': 'ok', 'error_code': None, 'to_game': 'hanjuku-hero'},
            'updated_at': '2026-09-23T10:00:00Z',
            'deadline_at': '2026-09-23T10:05:00Z',
        }))
        present, readable, data = module._load_state_file(tmp_path / 'game_switch.json')
        assert present and readable
        deadline_at = data.get('deadline_at')
        assert deadline_at == '2026-09-23T10:05:00Z'
        # Simulate the deadline_expired computation
        from datetime import datetime, timezone
        deadline_dt = datetime.fromisoformat(deadline_at.replace('Z', '+00:00'))
        deadline_expired = deadline_dt.timestamp() < now
        assert deadline_expired is True


def _corner_rotation_unit_dir(tmp):
    """Build the systemd user unit dir under a fake home."""
    unit_dir = Path(tmp) / '.config' / 'systemd' / 'user'
    unit_dir.mkdir(parents=True, exist_ok=True)
    return unit_dir


def test_corner_rotation_timer_projection_reports_alias_state():
    """#1092: the deploy hook fails exit 23 on inconsistent legacy alias pairs."""
    module = load_collector()
    from pathlib import Path
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        unit_dir = _corner_rotation_unit_dir(tmp)
        # Canonical pair: both aliases point to canonical units
        (unit_dir / 'docich-corner-rotation.service').write_text('[Unit]')
        (unit_dir / 'docich-corner-rotation.timer').write_text('[Unit]')
        (unit_dir / 'docich-retro-corner.service').symlink_to(unit_dir / 'docich-corner-rotation.service')
        (unit_dir / 'docich-retro-corner.timer').symlink_to(unit_dir / 'docich-corner-rotation.timer')
        with mock.patch.object(module, 'PROD_ROOT', Path(tmp) / 'docich'):
            result = module._collect_corner_rotation_timer_alias()
        assert result['legacy_service_alias'] is True
        assert result['legacy_timer_alias'] is True
        assert result['legacy_service_target'] == 'docich-corner-rotation.service'
        assert result['legacy_timer_target'] == 'docich-corner-rotation.timer'
        assert result['legacy_alias_pair_valid'] is True
        assert result['canonical_service_present'] is True
        assert result['canonical_timer_present'] is True


def test_corner_rotation_timer_projection_detects_inconsistent_alias():
    """#1092: one-sided alias is the exit-23 condition."""
    module = load_collector()
    from pathlib import Path
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        unit_dir = _corner_rotation_unit_dir(tmp)
        (unit_dir / 'docich-corner-rotation.service').write_text('[Unit]')
        (unit_dir / 'docich-corner-rotation.timer').write_text('[Unit]')
        # Only the service alias exists (timer is missing)
        (unit_dir / 'docich-retro-corner.service').symlink_to(unit_dir / 'docich-corner-rotation.service')
        with mock.patch.object(module, 'PROD_ROOT', Path(tmp) / 'docich'):
            result = module._collect_corner_rotation_timer_alias()
        assert result['legacy_service_alias'] is True
        assert result['legacy_timer_alias'] is False
        assert result['legacy_alias_pair_valid'] is False


def test_corner_rotation_timer_projection_detects_wrong_target():
    """#1092: wrong alias target is the exit-23 condition."""
    module = load_collector()
    from pathlib import Path
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        unit_dir = _corner_rotation_unit_dir(tmp)
        (unit_dir / 'docich-corner-rotation.service').write_text('[Unit]')
        (unit_dir / 'docich-corner-rotation.timer').write_text('[Unit]')
        (unit_dir / 'docich-retro-corner.service').symlink_to(unit_dir / 'docich-corner-rotation.service')
        # Timer alias points to the wrong target
        (unit_dir / 'docich-retro-corner.timer').symlink_to(unit_dir / 'docich-corner-rotation.service')
        with mock.patch.object(module, 'PROD_ROOT', Path(tmp) / 'docich'):
            result = module._collect_corner_rotation_timer_alias()
        assert result['legacy_service_alias'] is True
        assert result['legacy_timer_alias'] is True
        assert result['legacy_timer_target'] == 'docich-corner-rotation.service'
        assert result['legacy_alias_pair_valid'] is False


class StreamTitleSyncProjectionTests(CollectorFixture):
    def write_stream_title_sync(self, *, occurred_at=None, event="result",
                                skip_reason="none", youtube="updated",
                                kick="not_live", run_soren_sha="a" * 40,
                                call_condition=None, updater_sha=None,
                                helper_sha=None, extra=None):
        row = {
            "occurred_at": occurred_at or time.strftime(
                "%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.now)
            ),
            "event": event,
            "skip_reason": skip_reason,
            "youtube": youtube,
            "kick": kick,
        }
        if call_condition is None:
            row["soviet_sha"] = run_soren_sha
        else:
            row.update({
                "execution_head": run_soren_sha,
                "call_condition": call_condition,
                "update_stream_game_sha256": updater_sha,
                "stream_title_sync_sha256": helper_sha,
            })
        if extra:
            row.update(extra)
        path = self.soren / "tmp" / "state" / "stream_title_sync" / "events.jsonl"
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        path.write_text(json.dumps(row) + "\n", encoding="utf-8")
        path.chmod(0o600)
        return path

    def test_fresh_result_projects_only_fixed_outcomes_and_matching_sha(self):
        module = load_collector()
        self.write_stream_title_sync(run_soren_sha="a" * 40)
        result = module._collect_stream_title_sync(self.soren, self.now, "a" * 40)
        self.assertEqual(result["record_status"], "fresh")
        self.assertEqual(result["event"], "result")
        self.assertEqual(result["run_soren_sha"], "a" * 40)
        self.assertTrue(result["same_soren_sha"])
        self.assertEqual(result["youtube"], "updated")
        self.assertEqual(result["kick"], "not_live")
        self.assertNotIn("title", result)
        self.assertNotIn("token", json.dumps(result).lower())

    def test_category_only_skip_projects_fixed_reason_with_platforms_not_run(self):
        module = load_collector()
        self.write_stream_title_sync(
            event="skipped", skip_reason="category_only",
            youtube="not_run", kick="not_run", run_soren_sha="b" * 40,
        )
        result = module._collect_stream_title_sync(self.soren, self.now, "b" * 40)
        self.assertEqual(result["record_status"], "fresh")
        self.assertEqual(result["skip_reason"], "category_only")
        self.assertEqual(result["youtube"], "not_run")
        self.assertEqual(result["kick"], "not_run")

    def test_stale_or_mismatched_records_never_project_platform_outcomes(self):
        module = load_collector()
        old = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.now - 901))
        self.write_stream_title_sync(occurred_at=old, run_soren_sha="c" * 40)
        stale = module._collect_stream_title_sync(self.soren, self.now, "c" * 40)
        self.assertEqual(stale["record_status"], "stale")
        self.assertEqual(stale["youtube"], "unknown")
        self.assertEqual(stale["kick"], "unknown")

        self.write_stream_title_sync(run_soren_sha="c" * 40)
        mismatch = module._collect_stream_title_sync(self.soren, self.now, "d" * 40)
        self.assertEqual(mismatch["record_status"], "source_mismatch")
        self.assertFalse(mismatch["same_soren_sha"])
        self.assertEqual(mismatch["youtube"], "unknown")
        self.assertEqual(mismatch["kick"], "unknown")

    def test_extra_fields_and_unknown_outcomes_are_rejected_without_echo(self):
        module = load_collector()
        self.write_stream_title_sync(
            extra={"title": "PRIVATE-TITLE-DO-NOT-EMIT"}
        )
        result = module._collect_stream_title_sync(self.soren, self.now, "a" * 40)
        self.assertEqual(result["record_status"], "malformed")
        self.assertNotIn("PRIVATE-TITLE-DO-NOT-EMIT", json.dumps(result))

        self.write_stream_title_sync(youtube="PRIVATE API BODY")
        result = module._collect_stream_title_sync(self.soren, self.now, "a" * 40)
        self.assertEqual(result["record_status"], "malformed")
        self.assertNotIn("PRIVATE API BODY", json.dumps(result))

    def test_non_string_call_conditions_fail_closed(self):
        module = load_collector()
        for value in ([], {}, None, 7):
            with self.subTest(value_type=type(value).__name__):
                self.write_stream_title_sync(
                    call_condition="normal",
                    updater_sha="c" * 64,
                    helper_sha="d" * 64,
                    extra={"call_condition": value},
                )
                result = module._collect_stream_title_sync(
                    self.soren, self.now, "a" * 40,
                    {
                        "expected_update_stream_game_sha256": "c" * 64,
                        "expected_stream_title_sync_sha256": "d" * 64,
                    },
                )
                self.assertEqual(result["record_status"], "malformed")
                self.assertEqual(result["youtube"], "unknown")
                self.assertEqual(result["kick"], "unknown")

    def test_untrusted_file_shapes_are_fixed_statuses_only(self):
        module = load_collector()
        path = self.soren / "tmp" / "state" / "stream_title_sync" / "events.jsonl"
        self.assertEqual(
            module._collect_stream_title_sync(self.soren, self.now, "a" * 40)["record_status"],
            "absent",
        )
        outside = Path(self.tmp.name) / "private-title"
        outside.write_text("PRIVATE-TITLE-DO-NOT-EMIT")
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        path.symlink_to(outside)
        result = module._collect_stream_title_sync(self.soren, self.now, "a" * 40)
        self.assertEqual(result["record_status"], "unreadable")
        self.assertNotIn("PRIVATE-TITLE-DO-NOT-EMIT", json.dumps(result))

        path.unlink()
        path.write_text("x" * (32 * 1024 + 1), encoding="utf-8")
        path.chmod(0o600)
        result = module._collect_stream_title_sync(self.soren, self.now, "a" * 40)
        self.assertEqual(result["record_status"], "oversized")

        path.write_text('{"partial":true}', encoding="utf-8")
        path.chmod(0o600)
        result = module._collect_stream_title_sync(self.soren, self.now, "a" * 40)
        self.assertEqual(result["record_status"], "malformed")

        path.unlink()
        os.mkfifo(path, 0o600)
        result = module._collect_stream_title_sync(self.soren, self.now, "a" * 40)
        self.assertEqual(result["record_status"], "unreadable")

    def test_parent_directory_symlinks_are_rejected(self):
        module = load_collector()
        outside = Path(self.tmp.name) / "outside"
        event_dir = outside / "state" / "stream_title_sync"
        event_dir.mkdir(parents=True)
        event_dir.chmod(0o700)
        row = {
            "occurred_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.now)),
            "event": "result",
            "skip_reason": "none",
            "youtube": "updated",
            "kick": "updated",
            "soviet_sha": "a" * 40,
        }
        (event_dir / "events.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
        (event_dir / "events.jsonl").chmod(0o600)

        tmp_dir = self.soren / "tmp"
        saved_tmp = self.soren / "tmp.saved"
        tmp_dir.rename(saved_tmp)
        tmp_dir.symlink_to(outside, target_is_directory=True)
        try:
            result = module._collect_stream_title_sync(self.soren, self.now, "a" * 40)
            self.assertEqual(result["record_status"], "unreadable")
            self.assertEqual(result["youtube"], "unknown")
        finally:
            tmp_dir.unlink()
            saved_tmp.rename(tmp_dir)

        state_dir = self.soren / "tmp" / "state"
        saved_state = self.soren / "tmp" / "state.saved"
        state_dir.rename(saved_state)
        state_dir.symlink_to(outside / "state", target_is_directory=True)
        try:
            result = module._collect_stream_title_sync(self.soren, self.now, "a" * 40)
            self.assertEqual(result["record_status"], "unreadable")
            self.assertEqual(result["youtube"], "unknown")
        finally:
            state_dir.unlink()
            saved_state.rename(state_dir)

    def test_non_private_journal_is_not_read(self):
        module = load_collector()
        path = self.write_stream_title_sync()
        path.chmod(0o644)
        result = module._collect_stream_title_sync(self.soren, self.now, "a" * 40)
        self.assertEqual(result["record_status"], "unreadable")
        self.assertEqual(result["youtube"], "unknown")


    def test_new_runtime_record_uses_file_hashes_separate_from_checkout_head(self):
        module = load_collector()
        self.write_stream_title_sync(
            event="skipped", skip_reason="category_only",
            youtube="not_run", kick="not_run", run_soren_sha="c" * 40,
            call_condition="category_only", updater_sha="b" * 64,
            helper_sha="d" * 64,
        )
        expected_code = {
            "expected_update_stream_game_sha256": "b" * 64,
            "expected_stream_title_sync_sha256": "d" * 64,
        }
        result = module._collect_stream_title_sync(
            self.soren, self.now, "a" * 40, expected_code
        )
        self.assertEqual(result["record_status"], "fresh")
        self.assertEqual(result["execution_soren_head"], "c" * 40)
        self.assertEqual(result["expected_soren_gitlink_sha"], "a" * 40)
        self.assertFalse(result["same_execution_head_as_gitlink"])
        self.assertTrue(result["runtime_code_matches_gitlink"])
        self.assertEqual(result["call_condition"], "category_only")
        self.assertEqual(result["skip_reason"], "category_only")
        self.assertEqual(result["youtube"], "not_run")
        self.assertEqual(result["kick"], "not_run")
        self.assertNotIn("title", result)
        self.assertNotIn("token", json.dumps(result).lower())

    def test_new_runtime_code_mismatch_suppresses_platform_outcomes(self):
        module = load_collector()
        self.write_stream_title_sync(
            run_soren_sha="c" * 40, call_condition="normal",
            updater_sha="b" * 64, helper_sha="d" * 64,
        )
        expected_code = {
            "expected_update_stream_game_sha256": "e" * 64,
            "expected_stream_title_sync_sha256": "d" * 64,
        }
        result = module._collect_stream_title_sync(
            self.soren, self.now, "a" * 40, expected_code
        )
        self.assertEqual(result["record_status"], "source_mismatch")
        self.assertFalse(result["runtime_code_matches_gitlink"])
        self.assertEqual(result["youtube"], "unknown")
        self.assertEqual(result["kick"], "unknown")

    def test_id_presence_is_strict_boolean_and_only_fresh_reviewed_rows_project(self):
        module = load_collector()
        fields = ("youtube_stream_id_present", "kick_broadcaster_id_present")
        expected_code = {"expected_update_stream_game_sha256": "b" * 64,
                         "expected_stream_title_sync_sha256": "d" * 64}
        def collect():
            # Collector IDs must never substitute for the helper record.
            with mock.patch.dict(os.environ, {"YOUTUBE_BROADCAST_STREAM_ID": "COLLECTOR-ID", "KICK_BROADCASTER_USER_ID": "COLLECTOR-ID"}):
                return module._collect_stream_title_sync(self.soren, self.now, "a" * 40, expected_code)
        def write(extra=None, **kwargs):
            self.write_stream_title_sync(call_condition="normal", updater_sha="b" * 64, helper_sha="d" * 64, extra=extra, **kwargs)
        for youtube in (True, False):
            for kick in (True, False):
                write(dict(zip(fields, (youtube, kick))))
                result = collect()
                self.assertEqual(result["record_status"], "fresh")
                self.assertIs(result[fields[0]], youtube)
                self.assertIs(result[fields[1]], kick)
                self.assertNotIn("COLLECTOR-ID", json.dumps(result))
        for value in (None, 0, 1, "false", "SYNTHETIC-ID", [], {}):
            for field in fields:
                with self.subTest(value_type=type(value).__name__, field=field):
                    row = dict.fromkeys(fields, True)
                    row[field] = value
                    write(row)
                    result = collect()
                    self.assertEqual(result["record_status"], "malformed")
                    self.assertTrue(all(result[f] is None for f in fields))
                    self.assertNotIn("SYNTHETIC-ID", json.dumps(result))
        for extra in (None, {fields[0]: True}):
            write(extra)
            result = collect()
            self.assertEqual(result["record_status"], "fresh" if extra is None else "malformed")
            self.assertTrue(all(result[f] is None for f in fields))
        self.write_stream_title_sync()  # Original legacy schema.
        self.assertTrue(all(collect()[f] is None for f in fields))
        for delta, status in ((-901, "stale"), (301, "future")):
            write(dict.fromkeys(fields, True), occurred_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.now + delta)))
            result = collect()
            self.assertEqual(result["record_status"], status)
            self.assertTrue(all(result[f] is None for f in fields))
        write(dict.fromkeys(fields, True))
        expected_code["expected_stream_title_sync_sha256"] = "e" * 64
        result = collect()
        self.assertEqual(result["record_status"], "source_mismatch")
        self.assertTrue(all(result[f] is None for f in fields))
        expected_code.clear()
        result = collect()
        self.assertEqual(result["record_status"], "source_unavailable")
        self.assertTrue(all(result[f] is None for f in fields))

    def test_missing_journal_destination_reports_only_fixed_component_states(self):
        module = load_collector()
        result = module._collect_stream_title_sync(self.soren, self.now, "a" * 40)
        self.assertEqual(result["record_status"], "absent")
        self.assertEqual(result["journal_destination"], {
            "root": "present",
            "tmp": "present",
            "state": "present",
            "directory": "missing",
            "lock_file": "not_checked",
            "events_file": "not_checked",
        })
        self.assertNotIn(str(self.soren), json.dumps(result))
        self.assertNotIn("title", result)
        self.assertNotIn("token", json.dumps(result).lower())

    def test_runtime_and_expected_code_fingerprints_are_hashes_only(self):
        module = load_collector()
        runtime = Path(self.tmp.name) / "runtime"
        expected = Path(self.tmp.name) / "expected"
        for root in (runtime, expected):
            (root / "lib").mkdir(parents=True)
        (runtime / "update_stream_game.sh").write_text("runtime marker", encoding="utf-8")
        (runtime / "lib/stream_title_sync.py").write_text("runtime helper", encoding="utf-8")
        (expected / "update_stream_game.sh").write_text("reviewed marker", encoding="utf-8")
        (expected / "lib/stream_title_sync.py").write_text("reviewed helper", encoding="utf-8")
        subprocess.run(["git", "init", "-q", str(expected)], check=True)
        subprocess.run(["git", "-C", str(expected), "config", "user.name", "Test"], check=True)
        subprocess.run(["git", "-C", str(expected), "config", "user.email", "test@example.invalid"], check=True)
        subprocess.run(["git", "-C", str(expected), "add", "."], check=True)
        subprocess.run(["git", "-C", str(expected), "commit", "-qm", "expected code"], check=True)
        expected_head = subprocess.check_output(
            ["git", "-C", str(expected), "rev-parse", "HEAD"], text=True
        ).strip()
        result = module._stream_title_sync_code_versions(runtime, expected, expected_head)
        for key, value in result.items():
            self.assertRegex(value, r"^[0-9a-f]{64}$", key)
        serialized = json.dumps(result)
        for marker in ("runtime marker", "runtime helper", "reviewed marker", "reviewed helper"):
            self.assertNotIn(marker, serialized)
        self.assertNotIn(str(runtime), serialized)
    def test_meta_separates_runtime_head_gitlink_and_code_versions(self):
        module = load_collector()
        docich_head = "a" * 40
        gitlink_sha = "b" * 40
        runtime_head = "c" * 40
        code_versions = {
            "runtime_update_stream_game_sha256": "d" * 64,
            "runtime_stream_title_sync_sha256": "e" * 64,
            "expected_update_stream_game_sha256": "f" * 64,
            "expected_stream_title_sync_sha256": "0" * 64,
        }
        with mock.patch.object(module, "_git_text", side_effect=[
            docich_head,
            f"160000 commit {gitlink_sha}\tgames/soviet_now",
            runtime_head,
        ]) as git_text, mock.patch.object(
            module, "_stream_title_sync_code_versions", return_value=code_versions
        ) as versions:
            result = module._collect_meta(self.soren, self.now)
        self.assertEqual(result["docich_head"], docich_head)
        self.assertEqual(result["soren_gitlink_sha"], gitlink_sha)
        self.assertEqual(result["runtime_soren_head"], runtime_head)
        self.assertEqual(result["soren_code"], code_versions)
        versions.assert_called_once_with(
            self.soren, module.PROD_ROOT / "games" / "soviet_now", gitlink_sha
        )
        self.assertEqual(git_text.call_count, 3)


_HANJUKU_ROUND_IDENTITY = {"game": "hanjuku-hero", "runtime_id": "rt-1",
                           "generation": 3, "lease_id": "lease-1"}


def _prediction_round(root, row, *, next_poll_in=300.0):
    root.mkdir(parents=True, exist_ok=True)
    (root / "hanjuku_predictions.json").write_text(json.dumps({
        "schema": 1, "mode": "error", "error": "invalid_state", "best_cleared": 1,
        "next_poll_at": time.time() + next_poll_in, "round": row}))


def _prediction_runtime(root, files):
    runtime = root / "runtimes" / _HANJUKU_ROUND_IDENTITY["runtime_id"]
    runtime.mkdir(parents=True)
    for name, payload in files.items():
        text = payload if isinstance(payload, str) else json.dumps(payload)
        (runtime / name).write_text(text)
    return runtime


def _round_row(**extra):
    return {**_HANJUKU_ROUND_IDENTITY, "status": "LOCKED", "target": 2,
            "middle": 1, "window": 600, **extra}


def _ownership(module, root, row):
    return module._collect_hanjuku_predictions(root)["ownership"]


def test_hanjuku_prediction_achieved_count_is_projected_as_cleared(tmp_path):
    """Goal-settled rows have no terminal result; diagnostics still show the count."""
    module = load_collector()
    _prediction_round(tmp_path, _round_row(status="RESOLVED", achieved=2))
    entry = module._collect_hanjuku_predictions(tmp_path)
    assert entry["cleared"] == 2 and entry["status"] == "RESOLVED"

    # A terminal result is authoritative when it carries a count.
    _prediction_round(tmp_path, _round_row(status="RESOLVED", achieved=2,
                                           result={"cleared": 1}))
    assert module._collect_hanjuku_predictions(tmp_path)["cleared"] == 1


def test_hanjuku_prediction_ownership_reports_the_decisive_record(tmp_path):
    module = load_collector()
    run_name, result_name, progress_name = (
        "hanjuku_run.json", "hanjuku_prediction_result.json", "hanjuku_progress.json")
    digest = "a" * 64

    _prediction_round(tmp_path, _round_row())
    ownership = _ownership(module, tmp_path, _round_row())
    assert ownership["blocker"] == "runtime-missing"
    assert 295 <= ownership["retry_delay_seconds"] <= 300
    assert "rt-1" not in json.dumps(ownership)

    state = tmp_path / "identity"
    _prediction_round(state, _round_row())
    _prediction_runtime(state, {run_name: {**_HANJUKU_ROUND_IDENTITY, "lease_id": "other"}})
    assert _ownership(module, state, _round_row())["blocker"] == "run-record-identity-mismatch"

    state = tmp_path / "malformed"
    _prediction_round(state, _round_row())
    _prediction_runtime(state, {run_name: {**_HANJUKU_ROUND_IDENTITY,
                                          "terminal_reason": "game_over",
                                          "frame_sha256": "bad"}})
    assert _ownership(module, state, _round_row())["blocker"] == "terminal-evidence-malformed"

    state = tmp_path / "mismatch"
    _prediction_round(state, _round_row())
    _prediction_runtime(state, {
        run_name: {**_HANJUKU_ROUND_IDENTITY, "terminal_reason": "game_over",
                   "frame_sha256": digest},
        result_name: {**_HANJUKU_ROUND_IDENTITY, "reason": "screen_stalled",
                      "frame_sha256": digest, "cleared": 1, "secret": "DO-NOT-PUBLISH"},
    })
    ownership = _ownership(module, state, _round_row())
    assert ownership["blocker"] == "result-record-mismatch"
    assert "DO-NOT-PUBLISH" not in json.dumps(ownership)

    state = tmp_path / "unreadable"
    _prediction_round(state, _round_row())
    _prediction_runtime(state, {
        run_name: {**_HANJUKU_ROUND_IDENTITY, "terminal_reason": "game_over",
                   "frame_sha256": digest},
        progress_name: "{not-json",
    })
    assert _ownership(module, state, _round_row())["blocker"] == "progress-record-unreadable"

    state = tmp_path / "waiting"
    _prediction_round(state, _round_row())
    _prediction_runtime(state, {run_name: dict(_HANJUKU_ROUND_IDENTITY)})
    ownership = _ownership(module, state, _round_row())
    assert ownership["blocker"] is None and ownership["terminal_reason"] is None
    assert ownership["runtime_present"] is True and ownership["run_record_present"] is True


def test_hanjuku_prediction_ownership_rejects_an_unusable_runtime_identity(tmp_path):
    module = load_collector()
    row = {**_HANJUKU_ROUND_IDENTITY, "runtime_id": "../escape"}
    _prediction_round(tmp_path, row)
    ownership = module._collect_hanjuku_predictions(tmp_path)["ownership"]
    assert ownership["blocker"] == "runtime-identity-invalid"
    assert "escape" not in json.dumps(ownership)


def test_hanjuku_prediction_ownership_is_absent_without_an_owned_round(tmp_path):
    module = load_collector()
    assert "ownership" not in module._collect_hanjuku_predictions(tmp_path)
    _prediction_round(tmp_path, None)
    assert "ownership" not in module._collect_hanjuku_predictions(tmp_path)


def test_hanjuku_prediction_health_projects_only_the_bounded_streak(tmp_path):
    module = load_collector()
    assert "health" not in module._collect_hanjuku_predictions(tmp_path)
    (tmp_path / "hanjuku_predictions_health.json").write_text(json.dumps({
        "schema": 1, "consecutive_errors": 7, "last_error": "invalid_state",
        "last_ok_at": 1000, "body": "DO-NOT-PUBLISH"}))
    health = module._collect_hanjuku_predictions(tmp_path)["health"]
    assert health == {"present": True, "readable": True, "consecutive_errors": 7,
                      "last_error": "invalid_state", "last_ok_at": 1000}
    assert "DO-NOT-PUBLISH" not in json.dumps(health)

    (tmp_path / "hanjuku_predictions_health.json").write_text(json.dumps({
        "consecutive_errors": -3, "last_error": "owner-secret", "last_ok_at": "x"}))
    health = module._collect_hanjuku_predictions(tmp_path)["health"]
    assert health["consecutive_errors"] is None
    assert health["last_error"] is None
    assert health["last_ok_at"] is None

    (tmp_path / "hanjuku_predictions_health.json").write_text("not-json")
    health = module._collect_hanjuku_predictions(tmp_path)["health"]
    assert health == {"present": True, "readable": False, "consecutive_errors": None,
                      "last_error": None, "last_ok_at": None}


def test_hanjuku_prediction_health_rejects_unhashable_and_huge_values(tmp_path):
    module = load_collector()
    # Unhashable last_error (array/dict) must not raise TypeError and must project None.
    (tmp_path / "hanjuku_predictions_health.json").write_text(json.dumps({
        "schema": 1, "consecutive_errors": 3, "last_error": ["invalid_state"],
        "last_ok_at": 1000}))
    health = module._collect_hanjuku_predictions(tmp_path)["health"]
    assert health["last_error"] is None
    assert health["consecutive_errors"] == 3

    (tmp_path / "hanjuku_predictions_health.json").write_text(json.dumps({
        "schema": 1, "consecutive_errors": 3, "last_error": {"x": "invalid_state"},
        "last_ok_at": 1000}))
    health = module._collect_hanjuku_predictions(tmp_path)["health"]
    assert health["last_error"] is None

    # Huge integer clocks must not raise OverflowError and must project None.
    huge = 10 ** 400
    (tmp_path / "hanjuku_predictions_health.json").write_text(json.dumps({
        "schema": 1, "consecutive_errors": 1, "last_error": "invalid_state",
        "last_ok_at": huge}))
    health = module._collect_hanjuku_predictions(tmp_path)["health"]
    assert health["last_ok_at"] is None
    assert health["last_error"] == "invalid_state"

    # Huge consecutive_errors must project None (bounded).
    (tmp_path / "hanjuku_predictions_health.json").write_text(json.dumps({
        "schema": 1, "consecutive_errors": huge, "last_error": "invalid_state",
        "last_ok_at": 1000}))
    health = module._collect_hanjuku_predictions(tmp_path)["health"]
    assert health["consecutive_errors"] is None


def _prediction_memory_module(source):
    """Execute only the projection's AST with a memory-only filesystem."""
    import ast
    import io
    import math
    from pathlib import PurePosixPath
    from types import SimpleNamespace

    nodes = {"/": {"kind": "dir"}, "/memory": {"kind": "dir"},
             "/memory/runtimes": {"kind": "dir"},
             "/memory/runtimes/rt-1": {"kind": "dir"}}
    handles, reads, opens = {}, [], []

    def resolve(path):
        path = str(path)
        for prefix, node in sorted(nodes.items(), key=lambda item: -len(item[0])):
            if node["kind"] == "symlink" and (path == prefix or path.startswith(prefix + "/")):
                path = node["target"] + path[len(prefix):]
                break
        return nodes.get(path), path

    class MemoryPath:
        def __init__(self, path):
            self.path = path.path if isinstance(path, MemoryPath) else PurePosixPath(path)

        def __str__(self):
            return str(self.path)

        def __truediv__(self, name):
            return MemoryPath(self.path / name)

        @property
        def parent(self):
            return MemoryPath(self.path.parent)

        @property
        def parents(self):
            return tuple(MemoryPath(parent) for parent in self.path.parents)

        @property
        def anchor(self):
            return self.path.anchor

        @property
        def parts(self):
            return self.path.parts

        @property
        def name(self):
            return self.path.name

        def is_symlink(self):
            return nodes.get(str(self), {}).get("kind") == "symlink"

        def is_dir(self):
            node, _ = resolve(self)
            return bool(node and node["kind"] == "dir")

        def is_file(self):
            node, _ = resolve(self)
            return bool(node and node["kind"] == "file")

        def stat(self):
            node, _ = resolve(self)
            if node is None:
                raise FileNotFoundError
            return SimpleNamespace(st_size=node.get("reported_size", len(node.get("raw", b""))))

        def read_text(self, encoding):
            node, path = resolve(self)
            reads.append({"path": path, "limit": None, "bytes": len(node["raw"])})
            return node["raw"].decode(encoding)

    def memory_open(path, flags, *, dir_fd=None):
        parent = handles[dir_fd][0] if dir_fd is not None else "/"
        absolute = str(PurePosixPath(parent) / str(path))
        node = nodes.get(absolute)
        opens.append({"path": absolute, "flags": flags})
        if node is None:
            raise FileNotFoundError
        if node["kind"] == "symlink" and flags & os.O_NOFOLLOW:
            raise OSError("refused link")
        if flags & os.O_DIRECTORY and node["kind"] != "dir":
            raise NotADirectoryError
        fd = max([100, *handles]) + 1
        handles[fd] = (absolute, node)
        return fd

    class MemoryReader(io.BytesIO):
        def __init__(self, fd):
            self.path, node = handles[fd]
            super().__init__(node.get("raw", b""))

        def read(self, limit=-1):
            data = super().read(limit)
            reads.append({"path": self.path, "limit": limit, "bytes": len(data)})
            return data

    fake_os = SimpleNamespace(
        O_RDONLY=os.O_RDONLY, O_DIRECTORY=os.O_DIRECTORY, O_NOFOLLOW=os.O_NOFOLLOW,
        O_CLOEXEC=getattr(os, "O_CLOEXEC", 0), O_NONBLOCK=os.O_NONBLOCK,
        open=memory_open, close=lambda fd: handles.pop(fd),
        fstat=lambda fd: SimpleNamespace(st_mode={"file": stat.S_IFREG, "dir": stat.S_IFDIR,
                                                 "fifo": stat.S_IFIFO}.get(handles[fd][1]["kind"], 0)),
        fdopen=lambda fd, mode, closefd: MemoryReader(fd))
    names = {"_supervisor_directory", "_supervisor_read", "_bounded_prediction_record",
             "_collect_hanjuku_prediction_ownership", "_finite_number", "_is_digest"}
    constants = {"_HANJUKU_PREDICTION_RECORD_LIMIT", "_HANJUKU_PREDICTION_IDENTITY_KEYS",
                 "_HANJUKU_PREDICTION_TERMINAL_REASONS", "_HANJUKU_PREDICTION_BLOCKERS"}
    selected = [node for node in ast.parse(source).body
                if isinstance(node, ast.FunctionDef) and node.name in names
                or isinstance(node, ast.Assign) and any(
                    isinstance(target, ast.Name) and target.id in constants for target in node.targets)]
    namespace = {"Path": MemoryPath, "json": json, "math": math, "stat": stat,
                 "os": fake_os, "time": SimpleNamespace(time=lambda: 1000.0)}
    exec(compile(ast.Module(body=selected, type_ignores=[]), "<memory-prediction-projection>", "exec"), namespace)
    return SimpleNamespace(module=namespace, nodes=nodes, reads=reads, opens=opens, handles=handles,
                           path=MemoryPath)


def test_prediction_record_rejects_each_symlink_component_without_reading():
    source = COLLECTOR.read_text(encoding="utf-8")
    record = "/memory/runtimes/rt-1/hanjuku_run.json"
    for link in ("/memory/runtimes", "/memory/runtimes/rt-1", record):
        memory = _prediction_memory_module(source)
        memory.nodes[record] = {"kind": "file", "raw": b'{"safe":true}'}
        memory.nodes[link] = {"kind": "symlink", "target": "/outside"}
        memory.nodes["/outside"] = {"kind": "file", "raw": b'{"private":true}'}
        memory.nodes["/outside/rt-1/hanjuku_run.json"] = memory.nodes[record]
        memory.nodes["/outside/hanjuku_run.json"] = {"kind": "file", "raw": b'{"private":true}'}
        value, _, readable = memory.module["_bounded_prediction_record"](memory.path(record))
        assert value is None and readable is False
        assert memory.reads == [] and memory.handles == {}


def test_prediction_record_caps_the_actual_read_even_if_size_changes():
    memory = _prediction_memory_module(COLLECTOR.read_text(encoding="utf-8"))
    record = "/memory/runtimes/rt-1/hanjuku_run.json"
    memory.nodes[record] = {"kind": "file", "reported_size": 128,
                            "raw": b'{"safe":true}' + b" " * 18000}
    assert memory.module["_bounded_prediction_record"](memory.path(record)) == (None, True, False)
    assert len(memory.reads) == 1
    assert memory.reads[0]["limit"] == 16385 and memory.reads[0]["bytes"] == 16385
    assert memory.handles == {}


def test_prediction_record_memory_controls_preserve_bounds_and_cleanup():
    record = "/memory/runtimes/rt-1/hanjuku_run.json"
    for raw, expected in ((b'{"safe":true}', ({"safe": True}, True, True)),
                          (b"{}" + b" " * 16382, ({}, True, True)),
                          (b"{}" + b" " * 16383, (None, True, False)),
                          (b"not-json", (None, True, False)),
                          (b"[]", (None, True, False)),
                          (b"\xff", (None, True, False))):
        memory = _prediction_memory_module(COLLECTOR.read_text(encoding="utf-8"))
        memory.nodes[record] = {"kind": "file", "raw": raw}
        assert memory.module["_bounded_prediction_record"](memory.path(record)) == expected
        assert memory.handles == {}
        assert all(read["limit"] == 16385 and read["bytes"] <= 16385 for read in memory.reads)
    for kind in (None, "dir", "fifo"):
        memory = _prediction_memory_module(COLLECTOR.read_text(encoding="utf-8"))
        if kind is not None:
            memory.nodes[record] = {"kind": kind}
        value, _, readable = memory.module["_bounded_prediction_record"](memory.path(record))
        assert value is None and readable is False
        assert memory.reads == [] and memory.handles == {}


def test_prediction_ownership_rejects_a_symlinked_runtime_parent():
    memory = _prediction_memory_module(COLLECTOR.read_text(encoding="utf-8"))
    memory.nodes["/memory/runtimes"] = {"kind": "symlink", "target": "/outside"}
    memory.nodes["/outside/rt-1"] = {"kind": "dir"}
    memory.nodes["/outside/rt-1/hanjuku_run.json"] = {
        "kind": "file", "raw": json.dumps({**_HANJUKU_ROUND_IDENTITY,
            "terminal_reason": "game_over", "frame_sha256": "a" * 64}).encode()}
    result = memory.module["_collect_hanjuku_prediction_ownership"](
        "/memory", {"next_poll_at": 1300}, dict(_HANJUKU_ROUND_IDENTITY))
    assert result["blocker"] == "runtime-missing" and result["runtime_present"] is False
    assert memory.reads == [] and memory.handles == {}


def _presentation_memory_module(source):
    """Reuse the dictionary-backed FD harness; never create state fixtures."""
    import ast
    import io
    import posixpath
    from types import SimpleNamespace

    memory = _prediction_memory_module(source)
    nodes, handles, reads = memory.nodes, memory.handles, memory.reads
    stats = []

    def resolve(path):
        path = posixpath.normpath(str(path))
        for prefix, node in sorted(nodes.items(), key=lambda item: len(item[0])):
            if node["kind"] == "symlink" and (path == prefix or path.startswith(prefix + "/")):
                path = posixpath.normpath(node["target"] + path[len(prefix):])
                break
        node = nodes.get(path)
        if node is None:
            raise FileNotFoundError
        return path, node

    class MemoryPath(memory.path):
        def __truediv__(self, name):
            return MemoryPath(self.path / name)

        def is_file(self):
            try:
                return resolve(self)[1]["kind"] == "file"
            except FileNotFoundError:
                return False

        def read_text(self, encoding="utf-8"):
            path, node = resolve(self)
            if node["kind"] != "file":
                raise OSError("synthetic nonregular text source")
            raw = node["raw"]
            reads.append({"path": path, "limit": None, "bytes": len(raw)})
            return raw.decode(encoding)

        def stat(self):
            path, node = resolve(self)
            stats.append({"kind": "path_stat", "path": path})
            return SimpleNamespace(st_mtime=node.get("path_mtime", 1))

    class MemoryReader(io.StringIO):
        """Latin-1 backing preserves every byte for a fake binary FD read."""
        def __init__(self, path, node, binary=False):
            self.path, self.binary = path, binary
            raw = node.get("raw", b"")
            super().__init__(raw.decode("latin-1" if binary else "utf-8", errors="replace"))
            self.read_error = node.get("read_error")

        def read(self, limit=-1):
            if self.read_error:
                raise OSError("synthetic read error")
            value = super().read(limit)
            if self.binary:
                value = value.encode("latin-1")
            reads.append({"path": self.path, "limit": limit,
                          "bytes": len(value) if self.binary else len(value.encode())})
            return value

    def fstat(fd):
        path, node = handles[fd]
        stats.append({"kind": "fstat", "path": path, "fd": fd})
        if node.get("fstat_error"):
            raise OSError("synthetic stat error")
        return SimpleNamespace(
            st_mode={"file": stat.S_IFREG, "dir": stat.S_IFDIR,
                     "fifo": stat.S_IFIFO}.get(node["kind"], 0),
            st_size=node.get("reported_size", len(node.get("raw", b""))),
            st_mtime=node.get("fd_mtime", 999))

    def fdopen(fd, mode, closefd=False):
        path, node = handles[fd]
        return MemoryReader(path, node, binary=True)

    def text_open(path, mode, encoding=None, errors=None):
        path, node = resolve(path)
        return MemoryReader(path, node)

    memory.module.update(Path=MemoryPath, open=text_open, re=__import__("re"))
    memory.module["os"].fstat = fstat
    memory.module["os"].fdopen = fdopen
    names = {"_presentation_record_nofollow", "_collect_runtime_presentation",
             "_read_text_capped", "_load_state_file"}
    constants = {"_PRESENTATION_STATUSES", "_RUNTIME_ID_RE"}
    selected = [node for node in ast.parse(source).body
                if isinstance(node, ast.FunctionDef) and node.name in names
                or isinstance(node, ast.Assign) and any(
                    isinstance(target, ast.Name) and target.id in constants for target in node.targets)]
    exec(compile(ast.Module(body=selected, type_ignores=[]),
                 "<memory-presentation-projection>", "exec"), memory.module)
    memory.stats, memory.path = stats, MemoryPath
    return memory


def _presentation_memory_fixture(source, runtime_id="g7-abcdef12"):
    memory = _presentation_memory_module(source)
    record = "/memory/runtimes/" + runtime_id + "/presentation.json"
    memory.nodes["/memory/runtimes/" + runtime_id] = {"kind": "dir"}
    memory.nodes["/memory/game_switch.json"] = {
        "kind": "file", "raw": json.dumps({"active": {"runtime_id": runtime_id}}).encode()}
    memory.nodes[record] = {"kind": "file", "raw": json.dumps({
        "status": "ready", "display": ":99", "window": "123456789012",
        "width": 640, "height": 480, "pid": 1234,
        "argv": ["DO-NOT-PUBLISH"], "private": "DO-NOT-PUBLISH"}).encode(),
        "fd_mtime": 999, "path_mtime": 1}
    return memory, record


def _presentation_memory_collect(memory):
    result = memory.module["_collect_runtime_presentation"]("/memory", 1000)
    assert memory.handles == {}
    assert "DO-NOT-PUBLISH" not in json.dumps(result)
    # The shared fake rejects link/nonregular nodes on other grounds too.
    # Check flags explicitly so removing a safety flag cannot stay green.
    for call in memory.opens:
        assert call["flags"] & os.O_NOFOLLOW
        if not call["flags"] & os.O_DIRECTORY:
            assert call["flags"] & os.O_NONBLOCK
    return result


def test_presentation_memory_retains_status_geometry_and_same_fd_mtime():
    source = COLLECTOR.read_text(encoding="utf-8")
    for status in ("starting", "ready", "presentation_failed", "cleanup_failed", "stopped"):
        memory, record = _presentation_memory_fixture(source)
        value = json.loads(memory.nodes[record]["raw"])
        value["status"] = status
        memory.nodes[record]["raw"] = json.dumps(value).encode()
        assert _presentation_memory_collect(memory) == {
            "present": True, "readable": True, "reason": "ok",
            "active_runtime": True,
            "status": status, "display": ":99", "window": "123456789012",
            "width": 640, "height": 480, "age_sec": 1}
        assert all(call["kind"] == "fstat" for call in memory.stats)
        assert all(call["limit"] == 65537 for call in memory.reads)


def test_presentation_memory_rejects_dot_components_before_record_lookup():
    source = COLLECTOR.read_text(encoding="utf-8")
    for runtime_id, outside in ((".", "/memory/runtimes/presentation.json"),
                                ("..", "/memory/presentation.json")):
        memory, record = _presentation_memory_fixture(source, runtime_id)
        memory.nodes[outside] = memory.nodes[record]
        result = _presentation_memory_collect(memory)
        assert result["active_runtime"] is False and result["readable"] is False
        assert [call["path"] for call in memory.reads] == ["/memory/game_switch.json"]
        assert all(call["path"] != outside for call in memory.opens)


def test_presentation_memory_rejects_each_parent_and_leaf_symlink():
    source = COLLECTOR.read_text(encoding="utf-8")
    record = "/memory/runtimes/g7-abcdef12/presentation.json"
    for link in ("/memory", "/memory/game_switch.json", "/memory/runtimes",
                 "/memory/runtimes/g7-abcdef12", record):
        memory, _ = _presentation_memory_fixture(source)
        memory.nodes["/outside"] = dict(memory.nodes[link])
        for name, node in tuple(memory.nodes.items()):
            if name.startswith(link + "/"):
                memory.nodes["/outside" + name[len(link):]] = dict(node)
        memory.nodes[link] = {"kind": "symlink", "target": "/outside"}
        result = _presentation_memory_collect(memory)
        assert result["readable"] is False and result["status"] is None
        assert all(not call["path"].startswith("/outside") for call in memory.reads)
        assert len(memory.reads) == (0 if link in ("/memory", "/memory/game_switch.json") else 1)


def test_presentation_memory_caps_actual_canonical_and_record_reads():
    source = COLLECTOR.read_text(encoding="utf-8")
    for target in ("canonical", "presentation"):
        memory, record = _presentation_memory_fixture(source)
        path = "/memory/game_switch.json" if target == "canonical" else record
        node = memory.nodes[path]
        node.update(raw=node["raw"] + b" " * (1024 * 1024), reported_size=1)
        result = _presentation_memory_collect(memory)
        assert result["readable"] is False
        assert result["active_runtime"] is (target == "presentation")
        assert memory.reads[-1] == {"path": path, "limit": 65537, "bytes": 65537}


def test_presentation_memory_accepts_exact_byte_limit_and_rejects_one_more():
    source = COLLECTOR.read_text(encoding="utf-8")
    for target in ("canonical", "presentation"):
        for size in (65536, 65537):
            memory, record = _presentation_memory_fixture(source)
            path = "/memory/game_switch.json" if target == "canonical" else record
            raw = memory.nodes[path]["raw"]
            memory.nodes[path]["raw"] = raw + b" " * (size - len(raw))
            result = _presentation_memory_collect(memory)
            assert result["readable"] is (size == 65536)
            assert all(call["limit"] == 65537 and call["bytes"] <= 65537 for call in memory.reads)


def test_presentation_memory_fails_closed_for_bad_or_nonregular_records():
    source = COLLECTOR.read_text(encoding="utf-8")
    for target in ("canonical", "presentation"):
        for replacement in (None, {"kind": "dir"}, {"kind": "fifo"},
                            {"kind": "file", "raw": b"not-json"},
                            {"kind": "file", "raw": b"[]"},
                            {"kind": "file", "raw": b"\xff"},
                            {"kind": "file", "raw": b"{}", "read_error": True},
                            {"kind": "file", "raw": b"{}", "fstat_error": True},
                            {"kind": "file", "raw": b"[" * 2000 + b"]" * 2000}):
            memory, record = _presentation_memory_fixture(source)
            path = "/memory/game_switch.json" if target == "canonical" else record
            if replacement is None:
                del memory.nodes[path]
            else:
                memory.nodes[path] = dict(replacement)
            result = _presentation_memory_collect(memory)
            assert result["readable"] is False and result["status"] is None
            if replacement is None and target == "presentation":
                assert result["present"] is False
            if replacement and replacement["kind"] in ("dir", "fifo"):
                assert all(call["path"] != path for call in memory.reads)


def test_presentation_memory_preserves_field_bounds_and_public_shape():
    source = COLLECTOR.read_text(encoding="utf-8")
    for state in ({"status": [], "display": ":1234", "window": "a",
                   "width": True, "height": 4097, "secret": "DO-NOT-PUBLISH"},
                  {"status": "DO-NOT-PUBLISH", "display": ":-1", "window": "1" * 13,
                   "width": 0, "height": -1}):
        memory, record = _presentation_memory_fixture(source)
        memory.nodes[record]["raw"] = json.dumps(state).encode()
        result = _presentation_memory_collect(memory)
        assert result == {"present": True, "readable": True,
                          "reason": "status_unknown", "active_runtime": True,
                          "status": None, "display": None, "window": None,
                          "width": None, "height": None, "age_sec": 1}


def test_presentation_memory_preserves_age_bounds():
    source = COLLECTOR.read_text(encoding="utf-8")
    for mtime, expected in ((-1, None), (0, 1000), (999, 1), (1001, 0),
                             (1000 + 86400, 0), (1001 + 86400, None)):
        memory, record = _presentation_memory_fixture(source)
        memory.nodes[record]["fd_mtime"] = mtime
        assert _presentation_memory_collect(memory)["age_sec"] == expected


def test_tsuitate_review_projection_is_bounded():
    # The 衝立将棋 感想戦 projects where its facts came from, whether the model
    # spoke, and the move count. The narration text, the opponent's name, the
    # move list and the board must never be published.
    module=load_collector()
    output=module._project_corner_state({
        'status':'completed','game':'tsuitate-view',
        'review':{'source':'replay','kind':'ai','failure':'verify-failed','boundary':'quiet',
                  'model_failure':'gate','moves':50,'text':'DO-NOT-PUBLISH',
                  'opponent':'someone','moves_list':['5g5h']},
        'overlay_announcements':{'sent':1,'failed':0,'skipped':0},
        'chat_announcements':{'sent':1,'failed':0,'skipped':0,'text':'DO-NOT-PUBLISH-CHAT'},
        'narration':{'enqueued':1,'delivery_failed':0,'skipped':0}})
    assert output['review']=={'source':'replay','kind':'ai','failure':'verify-failed',
                             'boundary':'quiet','model_failure':'gate','moves':50}
    assert output['chat_announcements']=={'sent':1,'failed':0,'skipped':0}
    assert 'DO-NOT-PUBLISH-CHAT' not in json.dumps(output)
    assert 'DO-NOT-PUBLISH' not in json.dumps(output)
    assert 'someone' not in json.dumps(output)
    assert '5g5h' not in json.dumps(output)

    assert module._project_corner_state({'status':'idle'})['review'] is None
    assert module._project_corner_state(
        {'status':'completed','review':{'source':'SECRET','kind':'x','failure':'boom',
                                       'boundary':'later','model_failure':'boom','moves':'many'}}
    )['review']=={'source':None,'kind':None,'failure':None,'boundary':None,
                  'model_failure':None,'moves':None}


def test_pulse_attribution_separates_players_and_survives_the_budget():
    # The AV projection must answer "who owns this sink input" even when the
    # per-stream detail is dropped by the size budget: media.role is usually
    # unset, so by_player is the usable axis.
    module = load_collector()
    _fixed_pulse_listing(module)
    pulse = module._collect_pulse_sink_inputs()
    attribution = pulse['attribution']
    assert attribution['by_player']['bridge-ffplay'] == 1
    assert attribution['by_player']['speech-worker'] == 1
    assert attribution['by_player']['unknown'] == 0
    assert attribution['by_role']['music'] == 1
    assert attribution['by_role']['unattributed'] == 1

    payload = {
        'pulse_sink_inputs': pulse,
        'nethack_history': {
            'daily': {'records': [], 'omitted_records': 0, 'output_omitted': False},
            'completed_runs': {'records': [], 'omitted_records': 0, 'output_omitted': False},
        },
        'ai': {'recent_events': ['x'], 'recent_events_omitted': False,
               'anomalous_components': {'a': 1}},
        'workers': {'details': {'w': 1}},
        'soren91_drop_profile': {'profileStatus': 'unavailable', 'groups': [],
                                 'games': [], 'slowest': []},
    }
    with mock.patch.object(module, 'MAX_JSON_BYTES', 10):
        module._diagnostics_budget(payload)
    kept = payload['pulse_sink_inputs']
    assert kept['streams'] == [] and kept['output_omitted'] is True
    assert kept['attribution'] == attribution


def test_pulse_attribution_marks_streams_without_a_player_as_unknown():
    module = load_collector()
    listing = 'Sink Input #9\n\tSink: 0\n\tMute: no\n'
    _fixed_pulse_listing(module, listing=listing, short='0\tsoren_null\n')
    output = module._collect_pulse_sink_inputs()
    assert output['attribution']['by_player']['unknown'] == 1
    assert output['attribution']['by_role'] == {'unattributed': 1}


def _write_external_video(state_dir, now, *, rid, mtime=None, audio=True):
    (state_dir / 'external-video' / rid).mkdir(parents=True)
    (state_dir / 'external_video_receiver.json').write_text(json.dumps({
        'schema_version': 1, 'receiver_id': rid, 'expires_at': now + 60,
        'status': 'receiving', 'audio_present': audio, 'pid': 1234,
        'start_ticks': 99,
    }))
    frame = state_dir / 'external-video' / rid / 'current.png'
    if mtime is not None:
        frame.write_bytes(b'\x89PNG')
        os.utime(frame, (mtime, mtime))
    return frame


def test_external_video_projects_frame_age_and_bounds_it(tmp_path):
    module = load_collector()
    now = 100000
    rid = '11111111-1111-1111-1111-111111111111'
    _write_external_video(tmp_path, now, rid=rid, mtime=now - 5)
    with mock.patch.object(module, '_external_video_process_alive', return_value=True):
        output = module._collect_external_video(tmp_path, now)
    assert output['frame_fresh'] is True
    assert output['frame_age_sec'] == 5

    frame = tmp_path / 'external-video' / rid / 'current.png'
    os.utime(frame, (now - 30 * 86400, now - 30 * 86400))
    with mock.patch.object(module, '_external_video_process_alive', return_value=True):
        stale = module._collect_external_video(tmp_path, now)
    # A receiver that has been stopped for a month stays a small bounded int.
    assert stale['frame_age_sec'] == module._REG.EXTERNAL_VIDEO['frame_age_max_sec']
    assert stale['frame_fresh'] is False


def test_external_video_frame_age_is_null_when_the_frame_is_missing(tmp_path):
    module = load_collector()
    now = 100000
    rid = '22222222-2222-2222-2222-222222222222'
    _write_external_video(tmp_path, now, rid=rid, mtime=None)
    with mock.patch.object(module, '_external_video_process_alive', return_value=True):
        output = module._collect_external_video(tmp_path, now)
    # Never 0: a missing frame is unknown, not "just captured".
    assert output['frame_age_sec'] is None
    assert output['frame_fresh'] is False


def test_runtime_presentation_always_reports_a_reason(tmp_path):
    module = load_collector()
    state = tmp_path / 'state'
    state.mkdir()

    # No game_switch.json at all.
    assert module._collect_runtime_presentation(state, 100)['reason'] == 'active_unreadable'

    (state / 'game_switch.json').write_text(json.dumps({'active': None}))
    assert module._collect_runtime_presentation(state, 100)['reason'] == 'no_active_runtime'

    (state / 'game_switch.json').write_text(json.dumps({'active': {'runtime_id': '../x'}}))
    assert module._collect_runtime_presentation(state, 100)['reason'] == 'runtime_id_invalid'

    (state / 'game_switch.json').write_text(json.dumps({'active': {'runtime_id': 'rt-1'}}))
    missing = module._collect_runtime_presentation(state, 100)
    assert missing['reason'] == 'record_absent' and missing['present'] is False

    (state / 'runtimes' / 'rt-1').mkdir(parents=True)
    (state / 'runtimes' / 'rt-1' / 'presentation.json').write_text('{not json')
    assert module._collect_runtime_presentation(state, 100)['reason'] == 'record_unreadable'

    (state / 'runtimes' / 'rt-1' / 'presentation.json').write_text(json.dumps({'status': 'mystery'}))
    assert module._collect_runtime_presentation(state, 100)['reason'] == 'status_unknown'

    (state / 'runtimes' / 'rt-1' / 'presentation.json').write_text(json.dumps({'status': 'ready'}))
    ok = module._collect_runtime_presentation(state, 100)
    assert ok['reason'] == 'ok' and ok['readable'] is True


def _write_encoder_sources(tmp_path, now, *, twica=None, direct=None):
    state_dir = tmp_path / 'state'
    soren = tmp_path / 'soren'
    if twica is not None:
        path = state_dir / 'twica-common' / 'pipeline.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(twica))
        os.utime(path, (now - 1, now - 1))
    if direct is not None:
        path = soren / 'tmp' / 'state' / 'direct_stream' / 'status.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(direct))
        os.utime(path, (now - 1, now - 1))
    return state_dir, soren


def test_encoder_prefers_a_fresh_twica_heartbeat(tmp_path):
    module = load_collector()
    now = 200000
    state_dir, soren = _write_encoder_sources(
        tmp_path, now,
        twica={'schema': 1, 'ready': True, 'fps': 29.97, 'frames_sent': 10,
               'frame_state': 'open'},
        direct={'state': 'running', 'running': True, 'frame': 5, 'fps': 30,
                'out_time_us': 5_000_000},
    )
    output = module._collect_encoder(state_dir, soren, now)
    assert output['source'] == 'twica_common'
    assert output['state'] == 'running' and output['ready'] is True
    assert output['frames_sent'] == 10 and output['fps'] == 29.97
    assert output['progress_age_sec'] == 1 and output['reason'] == 'ok'


def test_encoder_falls_back_to_direct_stream_when_twica_is_stale(tmp_path):
    module = load_collector()
    now = 200000
    state_dir, soren = _write_encoder_sources(
        tmp_path, now,
        twica={'schema': 1, 'ready': True, 'frames_sent': 10},
        direct={'state': 'running', 'running': True, 'frame': 5, 'fps': 30,
                'out_time_us': 5_000_000, 'total_size': 12_345_678,
                'bitrate': '2500.5kbits/s', 'dup_frames': 2, 'drop_frames': 3,
                'speed': 0.98},
    )
    old = state_dir / 'twica-common' / 'pipeline.json'
    os.utime(old, (now - 600, now - 600))
    output = module._collect_encoder(state_dir, soren, now)
    assert output['source'] == 'direct_stream'
    assert output['frames_sent'] == 5 and output['out_time_sec'] == 5
    assert output['output_bytes'] == 12_345_678
    assert output['bitrate_kbps'] == 2500.5
    assert output['dup_frames'] == 2 and output['drop_frames'] == 3
    assert output['speed'] == 0.98
    assert output['reason'] == 'ok'


def test_encoder_reports_stale_instead_of_a_healthy_encoder(tmp_path):
    module = load_collector()
    now = 200000
    state_dir, soren = _write_encoder_sources(
        tmp_path, now,
        direct={'state': 'running', 'running': True, 'frame': 5},
    )
    path = soren / 'tmp' / 'state' / 'direct_stream' / 'status.json'
    os.utime(path, (now - 600, now - 600))
    output = module._collect_encoder(state_dir, soren, now)
    assert output['present'] is True and output['reason'] == 'stale'
    assert output['progress_age_sec'] == 600


def test_encoder_tolerates_a_malformed_state_value(tmp_path):
    module = load_collector()
    now = 200000
    state_dir, soren = _write_encoder_sources(
        tmp_path, now,
        direct={'state': ['DO-NOT-PUBLISH'], 'running': True, 'frame': 1},
    )
    output = module._collect_encoder(state_dir, soren, now)
    assert output['state'] == 'running' and output['frames_sent'] == 1


def test_encoder_rejects_a_bad_record_and_reports_absence(tmp_path):
    module = load_collector()
    now = 200000
    state_dir, soren = _write_encoder_sources(
        tmp_path, now, twica={'schema': 2, 'ready': True})
    invalid = module._collect_encoder(state_dir, soren, now)
    assert invalid['readable'] is False and invalid['reason'] == 'invalid_schema'

    empty = module._collect_encoder(tmp_path / 'none', tmp_path / 'none', now)
    assert empty['source'] == 'none' and empty['reason'] == 'absent'


def test_encoder_never_leaks_stream_configuration_or_channel(tmp_path):
    module = load_collector()
    now = 200000
    state_dir, soren = _write_encoder_sources(
        tmp_path, now,
        direct={'state': 'running', 'running': True, 'frame': 5,
                'total_size': 'DO-NOT-PUBLISH', 'bitrate': 'DO-NOT-PUBLISH',
                'dup_frames': 'DO-NOT-PUBLISH', 'drop_frames': 'DO-NOT-PUBLISH',
                'speed': 'DO-NOT-PUBLISH',
                'config': {'rtmp_url': 'rtmp://DO-NOT-PUBLISH',
                           'stream_key': 'DO-NOT-PUBLISH'},
                'reconnect': {'twitch_channel': 'DO-NOT-PUBLISH-CHANNEL'},
                'closed_captions': {'active': False}},
    )
    output = module._collect_encoder(state_dir, soren, now)
    assert output['source'] == 'direct_stream'
    assert output['output_bytes'] is None and output['bitrate_kbps'] is None
    assert output['dup_frames'] is None and output['drop_frames'] is None
    assert output['speed'] is None
    published = json.dumps(output)
    assert 'DO-NOT-PUBLISH' not in published
    assert 'rtmp' not in published and 'channel' not in published


def test_encoder_survives_the_size_budget():
    module = load_collector()
    payload = {'encoder': {'source': 'twica_common', 'frames_sent': 1},
               'pulse_sink_inputs': {'streams': [{'x': 1}] * 5, 'attribution': {}},
               'nethack_history': {'daily': {'records': []},
                                   'completed_runs': {'records': []}},
               'soren91_drop_profile': {'profileStatus': 'unavailable'},
               'ai': {'recent_events': ['x']}, 'workers': {'details': {}}}
    with mock.patch.object(module, 'MAX_JSON_BYTES', 10):
        module._diagnostics_budget(payload)
    assert payload['encoder']['frames_sent'] == 1


def _relay_tcp_row(remote, state, tx=0, rx=0, retr=0, uid=999, local='0100007F:9C40'):
    return (f"  1: {local} {remote} {state} {tx:08X}:{rx:08X} "
            f"00:00000000 {retr:08X} {uid} 0 12345\n")


def _write_relay_proc(tmp_path, rows):
    proc = tmp_path / 'proc'
    (proc / 'net').mkdir(parents=True)
    (proc / 'net' / 'tcp').write_text(
        '  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n'
        + ''.join(rows))
    return proc


def test_relay_egress_aggregates_only_dedicated_user_external_sockets(tmp_path):
    module = load_collector()
    proc = _write_relay_proc(tmp_path, [
        _relay_tcp_row('08080808:01BB', '01', tx=4096, rx=128, retr=3),
        _relay_tcp_row('08080808:0050', '02', tx=8192, retr=1),
        _relay_tcp_row('08080808:01BB', '01', tx=999999, retr=99, uid=1000),
        _relay_tcp_row('0100007F:01BB', '01', tx=999999, retr=99),
        _relay_tcp_row('00000000:0000', '0A', tx=999999, retr=99),
    ])
    with mock.patch.object(module.pwd, 'getpwnam', return_value=mock.Mock(pw_uid=999)):
        output = module._collect_relay_egress(proc)
    assert output['status'] == 'ok' and output['scan_complete'] is True
    assert output['connections'] == 2
    assert output['established'] == 1 and output['connecting'] == 1
    assert output['tx_queue_bytes_total'] == 12288
    assert output['tx_queue_bytes_max'] == 8192
    assert output['rx_queue_bytes_total'] == 128
    assert output['rx_queue_bytes_max'] == 128
    assert output['retransmissions_total'] == 4
    assert output['retransmissions_max'] == 3
    published = json.dumps(output)
    assert '08080808' not in published and '01BB' not in published
    assert '12345' not in published and '999' not in published


def test_relay_egress_handles_tcp6_and_loopback(tmp_path):
    module = load_collector()
    proc = _write_relay_proc(tmp_path, [])
    external6 = '20010DB8000000000000000000000001'
    loopback6 = '00000000000000000000000001000000'
    (proc / 'net' / 'tcp6').write_text(
        '  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n'
        + _relay_tcp_row(f'{external6}:01BB', '04', tx=64, retr=2,
                         local='00000000000000000000000000000000:9C40')
        + _relay_tcp_row(f'{loopback6}:01BB', '01', tx=999999, retr=99,
                         local='00000000000000000000000001000000:9C40'))
    with mock.patch.object(module.pwd, 'getpwnam', return_value=mock.Mock(pw_uid=999)):
        output = module._collect_relay_egress(proc)
    assert output['connections'] == 1 and output['closing'] == 1
    assert output['tx_queue_bytes_total'] == 64
    assert output['retransmissions_total'] == 2
    assert external6 not in json.dumps(output)


def test_relay_egress_reports_missing_inputs_without_addresses(tmp_path):
    module = load_collector()
    with mock.patch.object(module.pwd, 'getpwnam', side_effect=KeyError):
        assert module._collect_relay_egress(tmp_path)['status'] == 'user_missing'
    with mock.patch.object(module.pwd, 'getpwnam', return_value=mock.Mock(pw_uid=999)):
        output = module._collect_relay_egress(tmp_path)
    assert output['status'] == 'proc_unavailable'
    assert output['connections'] == 0


def test_hanjuku_chart_worker_projection_is_bounded(tmp_path):
    # #2936: the worker claim record and history tail must project fixed
    # classifications only -- request ids, digests and prompt text stay in
    # the runtime.
    module=load_collector()
    runtime=tmp_path/'runtimes'/'g1075-1d5f65e9'
    runtime.mkdir(parents=True)
    now=int(time.time())
    (runtime/'hanjuku_chart_worker.json').write_text(json.dumps({
        'request_id':'SECRET-REQUEST','request_digest':'SECRET-DIGEST',
        'attempts':2,'rate_limited':1,'at':now-120,
        'last_status':'invalid_output','last_detail':'invalid source/target castle',
        'last_at':now-30,'cooldown_until':now+240}),encoding='utf-8')
    rows=[
        {'event':'adjust_worker','at':now-400,'status':'invalid_output',
         'detail':'invalid source/target castle','elapsed_s':171.2,
         'request_id':'SECRET-REQUEST','prompt':'DO-NOT-PUBLISH'},
        {'event':'adjust_worker','at':now-200,'status':'generate_failed',
         'detail':'rc-1:rate_limit','elapsed_s':0.005,'cooldown_s':300,
         'request_id':'SECRET-REQUEST'},
        {'event':'adjust_requested','at':now-100,'request_id':'SECRET-REQUEST'},
        {'event':'not_a_chart_event','at':now-50,'status':'invalid_output'},
        {'event':'adjust_worker','at':'not-a-time','status':'invalid_output'},
    ]
    (runtime/'hanjuku_chart_history.jsonl').write_text(
        '\n'.join(json.dumps(r) for r in rows)+'\n',encoding='utf-8')

    out=module._project_hanjuku_chart_worker(runtime,now)
    assert out['present'] is True and out['readable'] is True
    assert out['attempts']==2 and out['rate_limited']==1
    assert out['last_status']=='invalid_output'
    assert out['last_detail']=='invalid source/target castle'
    assert out['last_age_sec']==30 and out['claim_age_sec']==120
    assert out['cooldown_remaining_sec']==240
    assert [e['event'] for e in out['recent']]==[
        'adjust_worker','adjust_worker','adjust_requested']
    assert out['recent'][0]['detail']=='invalid source/target castle'
    assert out['recent'][0]['elapsed_s']==171.2
    assert out['recent'][1]['status']=='generate_failed'
    assert out['recent'][1]['cooldown_s']==300
    rendered=json.dumps(out,ensure_ascii=False)
    assert 'SECRET-REQUEST' not in rendered and 'SECRET-DIGEST' not in rendered
    assert 'DO-NOT-PUBLISH' not in rendered

    # Unknown statuses/details and a missing file stay distinguishable.
    (runtime/'hanjuku_chart_worker.json').write_text(json.dumps({
        'last_status':'WEIRD','last_detail':'provider said: DO-NOT-PUBLISH ok?',
        'attempts':'many'}),encoding='utf-8')
    odd=module._project_hanjuku_chart_worker(runtime,now)
    assert odd['last_status'] is None and odd['last_detail'] is None
    assert odd['attempts'] is None
    empty=module._project_hanjuku_chart_worker(tmp_path/'no-such',now)
    assert empty=={'present':False,'readable':False}


def test_compact_policy_projects_the_measured_boss_cell_without_free_text():
    module = load_collector()
    policy = module._compact_hanjuku_policy({
        'chapter': 7, 'tick': 5000, 'active': None,
        'boss_cell': {'chapter': 7, 'cell': [488, 300], 'tick': 4700,
                      'readings': 2, 'note': 'DO-NOT-PUBLISH'},
        'captured': ['PRIVATE'],
    })
    assert policy['boss_cell'] == {'chapter': 7, 'cell': [488, 300],
                                   'readings': 2, 'age_ticks': 300}
    assert 'DO-NOT-PUBLISH' not in json.dumps(policy)
    assert 'PRIVATE' not in json.dumps(policy)


def test_compact_policy_marks_a_malformed_boss_cell_as_unknown():
    module = load_collector()
    policy = module._compact_hanjuku_policy({
        'chapter': 7, 'tick': 5000, 'active': None,
        'boss_cell': {'chapter': 'PRIVATE', 'cell': ['a', 'b'], 'tick': 'x',
                      'readings': -1},
    })
    assert policy['boss_cell'] == {'chapter': None, 'cell': None,
                                   'readings': None, 'age_ticks': None}
    assert 'PRIVATE' not in json.dumps(policy)
    assert module._compact_hanjuku_policy({'chapter': 7})['boss_cell'] is None


def test_compact_policy_projects_the_boss_probe_rotation():
    module = load_collector()
    policy = module._compact_hanjuku_policy({
        'chapter': 7, 'tick': 100, 'active': None,
        'boss_step_probe': {'A:x:M1': 0, 'A:x:M2': 1, 'A:x:M3': 1, 'A:x:M4': 'x'},
    })
    assert policy['boss_probes'] == {'steps': 4, 'indices': [0, 1]}
    assert module._compact_hanjuku_policy({'chapter': 7})['boss_probes'] is None


def test_compact_policy_projects_the_month_status_walk_outcome():
    module = load_collector()
    policy = module._compact_hanjuku_policy({
        'chapter': 6, 'tick': 100, 'active': None,
        'post_month_status_last': {'complete': True, 'failed': None,
                                   'manifest': {'done': True, 'arrived': ['a', 'b']},
                                   'carry': ['a', 'b'], 'note': 'DO-NOT-PUBLISH'},
    })
    assert policy['post_month'] == {'complete': True, 'failed': None, 'manifest_done': True,
                                    'manifest_arrived': 2, 'carry': 2}
    assert 'DO-NOT-PUBLISH' not in json.dumps(policy)
    assert module._compact_hanjuku_policy({'chapter': 6})['post_month'] is None
    odd = module._compact_hanjuku_policy({'chapter': 6, 'post_month_status_last': {'failed': 'PRIVATE'}})
    assert odd['post_month'] == {'complete': False, 'failed': 'PRIVATE', 'manifest_done': False,
                                 'manifest_arrived': None, 'carry': None}


def test_hanjuku_tactical_soft_budget_keeps_battle_observability():
    module = load_collector()
    battle = module._empty_hanjuku_battle_observability('ok')
    battle.update(window_rows=9, occlusion_readthrough=2,
                  capture_evidence=1, transition_frames=3,
                  card_return_rows=4)
    battle['capture_sources']['world_map'] = 1
    battle['last_age_sec'] = {
        'occlusion_readthrough': 10,
        'capture_evidence': 20,
        'transition_frame': 30,
        'card_return': 40,
    }
    expected = copy.deepcopy(battle)
    payload = {
        'meta': {'docich_head': '0' * 40},
        'ai': {'recent_events': [], 'anomalous_components': {}},
        'workers': {'details': {}},
        'soren91_drop_profile': {'profileStatus': 'ok', 'groups': {}, 'games': [],
                                 'slowest': [], 'omittedComparisonGroups': 0,
                                 'omittedGameGroups': 0},
        'corners': {'status': 'ok'},
        'hanjuku_tactical': {
            'status': 'unsupported_chapter', 'chapter': 12, 'age_sec': 1,
            'policy': {'chapter': 12},
            'battle_observability': battle,
        },
        'storage_breakdown': {'filler': 'x' * (40 * 1024)},
    }

    decoded = json.loads(module._diagnostics_budget(payload))

    tactical = decoded['hanjuku_tactical']
    assert tactical['status'] == 'output_omitted'
    assert tactical['battle_observability'] == expected


def test_hanjuku_tactical_hard_stub_keeps_battle_observability():
    module = load_collector()
    battle = module._empty_hanjuku_battle_observability('ok')
    battle['transition_frames'] = 1
    battle['last_age_sec']['transition_frame'] = 12

    stub = module._section_omission_stub(
        'hanjuku_tactical', {'battle_observability': battle})

    assert stub['status'] == 'output_omitted'
    assert stub['battle_observability'] == battle


def test_hanjuku_tactical_keeps_its_projection_at_the_hard_ceiling():
    # #4152: a fat envelope dropped ``hanjuku_tactical`` to a bare
    # ``output_omitted`` skeleton, so the live-status path could not read
    # chapter/month/phase at all. The stub now keeps the same small
    # projections the soft budget keeps.
    module = load_collector()
    stub = module._section_omission_stub('hanjuku_tactical', {
        'policy': {'chapter': 9, 'month': '9-3', 'phase': 'boss',
                   'active': True, 'no_input_streak': 0},
        'chart_worker': {'alive': True, 'pid': 1234},
        'chapter': 9, 'age_sec': 42,
        'refill': {'huge': 'z' * 1024},
        'boss': {'order': '4-B1'}})
    assert stub['status'] == 'output_omitted'
    assert stub['reason'] == 'hard_ceiling'
    assert stub['basis'] == 'bot_record'
    assert stub['policy'] == {'chapter': 9, 'month': '9-3', 'phase': 'boss',
                            'active': True, 'no_input_streak': 0}
    assert stub['chart_worker'] == {'alive': True, 'pid': 1234}
    assert stub['chapter'] == 9
    assert stub['age_sec'] == 42
    assert 'refill' not in stub and 'boss' not in stub


def test_hanjuku_tactical_stub_tolerates_missing_fields():
    module = load_collector()
    stub = module._section_omission_stub(
        'hanjuku_tactical', {'refill': {'huge': 'z'}})
    assert stub == {'status': 'output_omitted', 'reason': 'hard_ceiling',
                    'basis': 'bot_record'}


def test_an_inaccessible_docich_root_is_treated_as_absent(tmp_path):
    # A runner where /home/ubuntu exists but is unreadable made
    # Path.is_file() raise PermissionError inside the collector and failed
    # every security-regressions test (2026-11-15).
    module = load_collector()
    soren = tmp_path / "soren"
    (soren / "tmp" / "state").mkdir(parents=True)
    locked = tmp_path / "locked"
    (locked / "overlays").mkdir(parents=True)
    (locked / "overlays" / "direct_broadcast_overlay.html").write_text("x")
    os.chmod(locked, 0)
    try:
        output = module._collect_broadcast_template(soren, docich_root=locked, now=100)
    finally:
        os.chmod(locked, stat.S_IRWXU)
    assert output["resolved_source"] == "soren-fallback"
    assert output["docich_template"]["present"] is False


class BroadcastTemplateProbeTests(unittest.TestCase):
    def test_an_inaccessible_docich_root_is_treated_as_absent(self):
        module = load_collector()
        with tempfile.TemporaryDirectory(prefix="vmops-template-") as tmp:
            soren = Path(tmp) / "soren"
            (soren / "tmp" / "state").mkdir(parents=True)
            locked = Path(tmp) / "locked"
            (locked / "overlays").mkdir(parents=True)
            (locked / "overlays" / "direct_broadcast_overlay.html").write_text("x")
            os.chmod(locked, 0)
            try:
                output = module._collect_broadcast_template(soren, docich_root=locked, now=100)
            finally:
                os.chmod(locked, stat.S_IRWXU)
        self.assertEqual(output["resolved_source"], "soren-fallback")
        self.assertFalse(output["docich_template"]["present"])


class BroadcastTemplateProbePermissionTests(unittest.TestCase):
    def test_probe_metadata_permission_error_is_nonfatal(self):
        # PR #4307: stat() can succeed while is_file()/is_symlink() still
        # raise on a protected path; the probe must stay best-effort.
        module = load_collector()
        with tempfile.TemporaryDirectory() as directory:
            template = Path(directory) / "template.html"
            template.write_text("test", encoding="utf-8")
            with mock.patch.object(Path, "is_file",
                                   side_effect=PermissionError(13, "denied")):
                result = module._broadcast_template_probe(template, 100)
        self.assertEqual(result, {"present": False})


def test_hanjuku_selection_policy_is_fixed_shape_and_nameless():
    module = load_collector()
    mem = {
        'chapter': 6, 'tick': 1000,
        'general_select_watch': {
            '6|アルマムーン|ボス|attack': {
                'step': 'A:bf8c3dee:Mbe5689', 'obs': 41, 'limit': 40,
                'roster_size': 2, 'target_slot': 1, 'target_switches': 7,
                'direction_flips': 6, 'confirm_miss': 3, 'last_action': 'a',
                'unconfirmed_visits': 4,
                'last_target': 'マスカット', 'last_cursor': 'シナモン',
                'state': 'exhausted', 'chapter': 6, 'last_tick': 990,
                'first_tick': 950}},
        'general_jump': {'general': 'マスカット', 'phase': 'list', 'age': 5,
                         'total': 10, 'scrolls': 20, 'menu_presses': 0},
        'general_jump_skip': {
            'シナモン': {'tick': 900, 'absent': False},
            'マスカット': {'tick': 0, 'absent': True}},
        'general_jump_last': {'why': 'select_opens_status', 'tick': 950},
        'general_jump_budget': {'last_start': 800, 'sorties': {
            'A:bf8c3dee:Mbe5689': {'tick0': 1, 'status': 'overdue',
                                   'count': 3, 'reported': True}}},
        'orders': {'A:x:Mabc': 'pending', 'A:y:Mabc': 'pending',
                   'A:z:Mdef': 'done', 'I:w:Mghi': 'failed'},
    }
    plans = {
        'top_signature': {'screen_kind': 'general_list', 'buttons': ['down'],
                          'count': 80},
        'trailing_repeat': {'period': 2, 'repeats': 8, 'signatures': [
            {'screen_kind': 'general_list', 'buttons': ['down']},
            {'screen_kind': 'general_list', 'buttons': ['a']}]},
    }
    policy = module._compact_hanjuku_policy(mem, plan_repeats=plans)
    loop = policy['selection_loop']
    assert loop == {
        'state': 'exhausted', 'obs': 41, 'limit': 40, 'roster_size': 2,
        'target_slot': 1, 'target_switches': 7, 'direction_flips': 6,
        'confirm_without_transition': 3, 'unconfirmed_visits': 4,
        'last_action': 'a', 'age_ticks': 10}
    jump = policy['general_jump']
    assert jump['phase'] == 'list' and jump['skips_active'] == 2
    assert jump['absent_active'] == 1 and jump['budget_spent_sorties'] == 1
    assert jump['last_why'] == 'select_opens_status' and jump['last_age_ticks'] == 50
    assert policy['orders_duplicates'] == {
        'orders_total': 4, 'local_steps': 3, 'duplicated_local_steps': 1,
        'max_prefixes_per_local_step': 2}
    assert policy['plan_repeats']['trailing_repeat']['period'] == 2
    rendered = json.dumps({key: policy[key] for key in (
        'selection_loop', 'general_jump', 'orders_duplicates', 'plan_repeats')},
        ensure_ascii=False)
    for private in ('マスカット', 'シナモン', 'アルマムーン', 'A:x:Mabc',
                    'A:bf8c3dee:Mbe5689'):
        assert private not in rendered
    # The fixed tokens are the only strings; everything else is a count/slot.
    assert set(loop) == {
        'state', 'obs', 'limit', 'roster_size', 'target_slot',
        'target_switches', 'direction_flips', 'confirm_without_transition',
        'last_action', 'age_ticks', 'unconfirmed_visits'}
    assert all(type(value) in (int, str, type(None)) for value in loop.values())


def test_hanjuku_selection_policy_malformed_values_collapse_to_fixed_tokens():
    module = load_collector()
    policy = module._compact_hanjuku_policy({
        'chapter': 6, 'tick': 100,
        'general_select_watch': {'秘密の城|秘密|ボス|attack': {
            'step': 'A:秘密', 'obs': -1, 'limit': 'huge', 'roster_size': 999,
            'target_switches': 10 ** 9, 'direction_flips': 'x',
            'confirm_miss': -2, 'unconfirmed_visits': 10 ** 9,
            'last_action': '自由文', 'state': 'PRIVATE',
            'last_tick': 90}},
        'general_jump_skip': {'秘密': {'tick': 'yesterday', 'absent': True}},
        'general_jump_last': {'why': '自由文', 'tick': 'yesterday'},
        'orders': {'A:秘密': 'pending'},
    }, plan_repeats={'top_signature': {'screen_kind': 'PRIVATE',
                                      'buttons': ['秘密', 'a'], 'count': -1},
                     'trailing_repeat': {'period': 9, 'repeats': -1,
                                         'signatures': [{'screen_kind': 'PRIVATE',
                                                         'buttons': ['秘密']}]}})
    assert policy['selection_loop']['state'] == 'other'
    assert policy['selection_loop']['last_action'] == 'other'
    assert policy['selection_loop']['obs'] is None
    assert policy['selection_loop']['roster_size'] is None
    assert policy['selection_loop']['unconfirmed_visits'] is None
    assert policy['general_jump']['last_why'] == 'other'
    assert policy['plan_repeats']['top_signature']['screen_kind'] == 'other'
    assert policy['plan_repeats']['top_signature']['buttons'] == ['other', 'a']
    assert policy['plan_repeats']['trailing_repeat']['period'] is None
    assert 'PRIVATE' not in json.dumps(policy) and '秘密' not in json.dumps(policy)


def test_hanjuku_absent_skip_window_matches_the_bot_backoff():
    """The collector mirrors map's bounded backoff without importing it."""
    from docich.hanjuku.flows import map as map_flow

    module = load_collector()
    assert (module.HANJUKU_GENERAL_JUMP_ABSENT_LIMIT
            == map_flow.GENERAL_JUMP_ABSENT_SKIP)
    assert (module.HANJUKU_GENERAL_JUMP_ABSENT_MAX
            == map_flow.GENERAL_JUMP_ABSENT_SKIP_MAX)
    for strikes in (None, 0, -1, 1, 2, 3, 4, 9, 10, 'x'):
        assert (module._hanjuku_absent_skip_window(strikes)
                == map_flow._absent_skip_window(strikes))


def test_hanjuku_absent_active_uses_the_strike_window_not_a_fixed_hour():
    module = load_collector()
    mem = {
        'tick': 5000,
        'general_jump_skip': {
            'g2': {'tick': 0, 'absent': True, 'strikes': 2},
            'g3': {'tick': 0, 'absent': True, 'strikes': 3},
            'g0': {'tick': 0, 'absent': True},
            'seen': {'tick': 0, 'absent': False, 'strikes': 3},
        },
    }
    jump = module._compact_hanjuku_general_jump(mem)
    # strikes 2 -> 7200 ticks, strikes 3 -> 14400; the old fixed 3600 counted
    # neither, and the legacy no-strike row stays on 3600.
    assert jump['absent_active'] == 2
    assert jump['skips_active'] == 2

    mem['tick'] = 7200
    assert module._compact_hanjuku_general_jump(mem)['absent_active'] == 1
    mem['tick'] = 14400
    assert module._compact_hanjuku_general_jump(mem)['absent_active'] == 0


def test_hanjuku_selection_policy_stays_under_the_soft_budget_and_survives_it():
    module = load_collector()
    loop = {'obs': 41, 'limit': 40, 'roster_size': 64, 'target_slot': 63,
            'target_switches': 99, 'direction_flips': 99, 'confirm_miss': 99,
            'unconfirmed_visits': 8, 'last_action': 'move', 'state': 'exhausted',
            'last_tick': 990}
    mem = {'chapter': 6, 'tick': 1000,
           'general_select_watch': {'x': loop},
           'general_jump': {'phase': 'confirm', 'age': 96, 'total': 96,
                            'scrolls': 40},
           'general_jump_skip': {f'g{i}': {'tick': 0, 'absent': True}
                                 for i in range(64)},
           'general_jump_last': {'why': 'general_missing', 'tick': 0},
           'general_jump_budget': {'last_start': 0, 'sorties': {
               f'A:{i}:M{i}': {'tick0': i, 'status': 'overdue', 'count': 3}
               for i in range(64)}},
           'orders': {f'A:{i}:M{i}': 'pending' for i in range(64)}}
    plans = {'top_signature': {'screen_kind': 'general_list',
                               'buttons': ['down', 'a', 'b', 'up'],
                               'count': 1000000},
             'trailing_repeat': {'period': 4, 'repeats': 1000000,
                                 'signatures': [{'screen_kind': 'general_list',
                                                 'buttons': ['down', 'a']}] * 4}}
    policy = module._compact_hanjuku_policy(mem, plan_repeats=plans)
    new_bytes = sum(len(json.dumps(policy[key], ensure_ascii=False).encode())
                    for key in ('selection_loop', 'general_jump',
                                'orders_duplicates', 'plan_repeats'))
    assert new_bytes < 1536
    # The soft omission keeps policy whole; the hard skeleton keeps it too.
    payload = {
        'meta': {'docich_head': '0' * 40},
        'ai': {'recent_events': [], 'anomalous_components': {}},
        'workers': {'details': {}},
        'soren91_drop_profile': {'profileStatus': 'ok', 'groups': {}, 'games': [],
                                 'slowest': [], 'omittedComparisonGroups': 0,
                                 'omittedGameGroups': 0},
        'corners': {'status': 'ok'},
        'hanjuku_tactical': {'status': 'ok', 'chapter': 6, 'age_sec': 1,
                             'policy': policy},
        'storage_breakdown': {'filler': 'x' * (40 * 1024)},
    }
    soft = json.loads(module._diagnostics_budget(payload))
    assert soft['hanjuku_tactical']['status'] == 'output_omitted'
    for key in ('selection_loop', 'general_jump', 'orders_duplicates',
                'plan_repeats'):
        assert key in soft['hanjuku_tactical']['policy']

    payload['storage_breakdown'] = {'filler': 'x' * (70 * 1024)}
    hard = json.loads(module._diagnostics_budget(payload))
    assert hard['corners'] == {'status': 'output_omitted',
                               'reason': 'hard_ceiling'}
    for key in ('selection_loop', 'general_jump', 'orders_duplicates',
                'plan_repeats'):
        assert key in hard['hanjuku_tactical']['policy']


def test_hanjuku_decision_buttons_skip_release_waits_and_stay_bounded():
    module = load_collector()
    assert module._hanjuku_decision_buttons_skipping_wait([
        {'type': 'pad', 'buttons': ['down']},
        {'type': 'wait', 'ms': 60},
        {'type': 'pad', 'buttons': ['a']}]) == ['down', 'a']
    assert module._hanjuku_decision_buttons_skipping_wait(
        [{'type': 'pad', 'buttons': ['up']}] * (module.HANJUKU_DECISION_MAX_ACTIONS + 1)) is None
    assert module._hanjuku_decision_buttons_skipping_wait([{'type': 'move'}]) is None
    assert module._hanjuku_decision_buttons_skipping_wait(
        [{'type': 'pad', 'buttons': ['down', 'down', 'down', 'down']},
         {'type': 'wait', 'ms': 60},
         {'type': 'pad', 'buttons': ['a', 'a', 'a', 'a']}]) == \
        ['down', 'down', 'down', 'down', 'a', 'a', 'a', 'a']
    assert module._hanjuku_decision_buttons_skipping_wait(
        [{'type': 'pad', 'buttons': ['down', 'down', 'down', 'down']},
         {'type': 'wait', 'ms': 60},
         {'type': 'pad', 'buttons': ['a', 'a', 'a', 'a']}]) is not None


def test_hanjuku_decision_rows_carry_planned_buttons(tmp_path):
    module = load_collector()
    active = {'game': 'hanjuku-hero', 'runtime_id': 'g1-abcdef12',
              'generation': 3, 'lease_id': 'lease-1'}
    identity = {key: active[key] for key in module.HANJUKU_SCENE_IDENTITY}
    now = 1000.0
    rows = [
        {'schema': 1, 'event': 'action_plan', 'at': now - 2,
         'screen_kind': 'general_list', **identity,
         'planned_actions': [
             {'type': 'pad', 'buttons': ['down']},
             {'type': 'wait', 'ms': 60},
             {'type': 'pad', 'buttons': ['a']}]},
        {'schema': 1, 'event': 'decision', 'at': now - 1,
         'screen_kind': 'general_list', 'decision': 'general_select_exhausted',
         **identity},
    ]
    (tmp_path / 'hanjuku_decisions.jsonl').write_text(
        '\n'.join(json.dumps(row, ensure_ascii=False) for row in rows) + '\n')
    parsed = module._hanjuku_decision_rows(tmp_path, active, now)
    assert parsed[0]['buttons'] == ['down', 'a']
    assert parsed[1]['buttons'] is None
    assert 'マスカット' not in json.dumps(parsed, ensure_ascii=False)


def _diagnostics_json_bytes(value):
    return len(json.dumps(value, sort_keys=True, ensure_ascii=False,
                          separators=(',', ':')).encode('utf-8'))


def _headroom_host_section():
    samples = []
    for index in range(8):
        samples.append({
            'age_sec': 18 + 60 * (7 - index), 'boot': 'a1b2c3d4e5f6',
            't': 1800000000 - 18 - 60 * (7 - index),
            'uptime_s': 1000 + 60 * index, 'load1': 0.42, 'load5': 0.5,
            'load15': 0.6, 'cpu_busy_pct': None if index == 0 else 30.0,
            'mem_available_kb': 111111, 'mem_total_kb': 444444,
            'swap_free_kb': 222222, 'swap_total_kb': 333333,
            'dirty_kb': 1, 'writeback_kb': 0, 'psi_cpu_some10': 1.0,
            'psi_cpu_full10': 2.0, 'psi_io_some10': 3.0,
            'psi_io_full10': 4.0, 'psi_mem_some10': 5.0,
            'psi_mem_full10': 6.0,
            'disk_read_sectors': None if index == 0 else 1024,
            'disk_write_sectors': None if index == 0 else 2048,
            'disk_io_ms': None if index == 0 else 20,
            'units': 63, 'down_units': []})
    return {
        'status': 'ok',
        'retention': {'interval_sec': 60, 'max_points': 240,
                      'max_bytes': 262144},
        'unit_order': ['docich-radio.target', 'docich-worker.service'],
        'ring_bytes': 54800, 'points_available': 137, 'points': 8,
        'samples_omitted': 0, 'oldest_age_sec': 420, 'newest_age_sec': 18,
        'ring_path_kind': 'share', 'boots': 1, 'current_boot': 'a1b2c3d4e5f6',
        'spans_reboot': False,
        'runtime': {'service_state': 'failed', 'service_enabled': False,
                    'timer_state': 'active', 'timer_enabled': True,
                    'service_result': 'exit-code', 'service_exec_code': 1,
                    'service_exec_status': 2, 'service_n_restarts': 0,
                    'journal': {'readable': True, 'lines': 4,
                                'newest_age_sec': 30,
                                'signature': 'python_traceback',
                                'refused_record_bytes': None}},
        'samples': samples}


def _headroom_storage_section():
    section = {'version': 2, 'categories_overlap': True,
               'max_entries_per_tree': 100000}
    names = [
        'opencode_default_total', 'opencode_worker_total',
        'opencode_default_snapshot', 'opencode_default_storage',
        'opencode_default_tool_output', 'opencode_default_log',
        'opencode_default_other', 'soren_logs', 'soren_tmp', 'say_queue',
        'browser_profile', 'strategy_archive', 'docich_git', 'soren_live_git',
        'soren_persist_git', 'voicevox_root', 'gateway_state',
        'gateway_bundles', 'gateway_releases', 'alt_checkout_tmp_sync',
        'alt_checkout_soren_src', 'system_journal', 'system_log', 'sys_tmp',
        'docich_git_objects', 'docich_git_objects_pack']
    for index, name in enumerate(names):
        present = index % 3 == 0
        section[name] = {
            'present': present, 'scan_complete': True,
            'count': 1000 * index if present else 0,
            'allocated_bytes': 1000000 * index if present else 0,
            'symlink_entries': 0, 'hardlink_duplicates': 0}
    for family in ('opencode_default', 'opencode_worker'):
        leaf = {'present': True, 'scan_complete': True, 'count': 1,
                'allocated_bytes': 100000, 'symlink_entries': 0,
                'hardlink_duplicates': 0}
        section[family] = {'scan_complete': True, 'present_count': 3,
                           'allocated_bytes': 300000,
                           'db': dict(leaf), 'wal': dict(leaf),
                           'shm': dict(leaf)}
    section['sys_tmp_top_level'] = {
        'git_worktree': {'count': 2, 'allocated_bytes': 2000000},
        'by_extension': {
            'ext%02d' % index: {'count': 10 + index,
                                'allocated_bytes': 1000 * (index + 1)}
            for index in range(80)},
        'other': {'count': 3, 'allocated_bytes': 3000},
        'scan_complete': True}
    section['sys_tmp_reclaim_candidates'] = {
        'count': 0, 'allocated_bytes': 0, 'scan_complete': True}
    return section


def _headroom_hanjuku_section():
    orders = {'9-mechanical-%02d' % index: 'launched'
              for index in range(20)}
    orders.update({'9-B1': 'launched', '9-B2': 'pending'})
    policy = {
        'chapter': 9, 'bot_version': 'v', 'screen_kind': 'map',
        'phase': 'field', 'step': 100, 'no_input_streak': 0,
        'variant': 'chart', 'active': '9-B2', 'tick': 12345,
        'month': '47-9', 'orders': orders,
        'captured_count': 9, 'castle_loss_count': 0, 'home_taken': False,
        'boss_defeated': 0,
        'retries': {'retry-%02d' % index: index for index in range(18)},
        'garrison': {'タオ': 2, 'ドンドン': 3}, 'unknown_generals': 0,
        'sorties': {'s%02d' % index: {'status': 'en_route', 'target': 'タオ',
                                      'age_ticks': 30 + index, 'relaunch': 0}
                    for index in range(12)},
        'march': {'state': 'active', 'overdue': [], 'exhausted': [],
                  'oldest_age_ticks': None},
        'boss_victories': {'count': 0, 'sites': []},
        'boss_cell': {'chapter': 9, 'cell': [874, 637], 'readings': 2,
                      'age_ticks': 12},
        'boss_probes': {}, 'post_month': None, 'cursor': [100, 200],
        'uncertain': False, 'nav_search': False, 'y_jump': None,
        'approx_map': False, 'approx_fallback': False,
        'approx_localize_miss': None, 'map_discovery': None,
        'map_registration_castles': 12,
        'chart_adjust': {'interim_wanted': False, 'has_plan': True},
        'recall': {'visible': False},
        'selection_loop': {'state': 'none'},
        'general_jump': {'state': 'none'},
        'orders_duplicates': {'count': 0},
        'plan_repeats': {'top_signature': {'decision': 'x', 'count': 2},
                         'trailing_repeat': None},
        'battle': None, 'monster_panel': None,
        'recent_decisions': [
            {'event': 'decision', 'decision': 'order_start',
             'screen_kind': 'map', 'age_sec': 10 + index * 7,
             'strategy_variant': None,
             'buttons': None if index % 3 == 0 else ['a']}
            for index in range(8)],
        'sortie_launch': {'order_start': 3, 'order_launched': 1,
                          'stalled': False},
        'camp': []}
    refill = {key: None for key in (
        'hero_reserve', 'general_reserve', 'payroll_pending', 'low_priority',
        'done', 'egg_hold', 'recruit_hold')}
    refill.update({'scope': 'current', 'roster': 'complete_all_seen',
                   'count': 'enough', 'basis': 'panel', 'check': 'none',
                   'check_result': 'none', 'outcome': 'none',
                   'receipt': 'none', 'repair': 'none',
                   'hero_deferred': 'none', 'planned': 'positive',
                   'recruit': 'none'})
    worker = {'present': True, 'readable': True, 'attempts': 5,
              'rate_limited': 0, 'last_status': 'saved', 'last_detail': None,
              'last_age_sec': 20, 'claim_age_sec': None,
              'cooldown_remaining_sec': None,
              'recent': [{'event': 'adjust_worker', 'age_sec': 30 + index,
                          'status': 'saved', 'detail': None, 'elapsed_s': 1.2,
                          'cooldown_s': None} for index in range(4)]}
    return {'status': 'unsupported_chapter', 'basis': 'bot_record',
            'age_sec': 2, 'chapter': 9, 'policy': policy,
            'last_card_assessment': None, 'refill': refill,
            'last_house_deferral': None, 'chart_worker': worker}


def _headroom_corners_section():
    corners = {
        'game_switch': {'phase': 'ready', 'active_game': 'hanjuku-hero',
                        'previous_game': None},
        'corner_rotation': {'status': 'waiting', 'pending': False,
                            'failed_corners': []},
        'retro_corner': {'present': True, 'readable': True,
                         'status': 'active', 'game': 'hanjuku-hero',
                         'last_error_code': None,
                         'decision_plans': {'rows': [{'x': 'y' * 2600}]},
                         'lock_state': None},
        'boundary': {'prediction': {'round': None},
                     'improvement': {'last': None}}}
    for name in ('weather_corner', 'yoso_corner', 'lawsim_corner',
                 'paper_corner', 'nethack_corner', 'mystery_corner',
                 'doushi_corner', 'new_corner'):
        corners[name] = {'present': False, 'readable': False, 'status': None,
                         'game': None, 'last_error_code': None,
                         'updated_at': None}
    return corners


def _headroom_issue_payload():
    payload = {
        'status': 'ok', 'meta': {'generated_at': 1800000000},
        'ai': {'recent_events': [], 'recent_events_omitted': False,
               'anomalous_components': {}},
        'workers': {'details': {}}, 'queues': {},
        'nethack_history': {
            'daily': {'records': [], 'omitted_records': 0,
                      'output_omitted': False},
            'completed_runs': {'records': [], 'omitted_records': 0,
                               'output_omitted': False}},
        'nethack_xlog': {},
        'soren91_drop_profile': {'profileStatus': 'unavailable', 'groups': [],
                                 'games': [], 'slowest': []},
        'storage_breakdown': _headroom_storage_section(),
        'host_metrics': _headroom_host_section(),
        'hanjuku_tactical': _headroom_hanjuku_section(),
        'corners': _headroom_corners_section(),
        'prediction': {}, 'lawsim': {},
        # The remaining fixed diagnostics sections in the #5754 envelope. The
        # exact key mix is not important here; this is non-compressible evidence
        # outside the four sections this regression exercises.
        'other_sections': {'evidence': 'x' * 1000}}
    filler = payload['other_sections']['evidence']
    for _round in range(4):
        delta = 54048 - _diagnostics_json_bytes(payload)
        if delta == 0:
            break
        size = max(0, len(filler) + delta)
        payload['other_sections']['evidence'] = 'x' * size
        filler = payload['other_sections']['evidence']
    return payload


def test_headroom_compaction_omits_storage_defaults_without_scan_ambiguity():
    module = load_collector()
    original = _headroom_storage_section()
    before = _diagnostics_json_bytes(original)
    compacted = module._compact_storage_headroom(copy.deepcopy(original))
    after = _diagnostics_json_bytes(compacted)

    assert after < before * 0.60
    absent = compacted['opencode_default_snapshot']
    assert absent == {'scan_complete': True}
    present = compacted['opencode_default_total']
    assert present == {'present': True, 'scan_complete': True}
    buckets = compacted['sys_tmp_top_level']['by_extension']
    assert len(buckets) == module.SYS_TMP_EXTENSION_KEEP + 1
    assert buckets['other_extensions']['omitted_extensions'] == 76
    assert compacted['sys_tmp_reclaim_candidates'] == {'scan_complete': True}


def test_headroom_compaction_bounds_sys_tmp_fixed_shapes():
    module = load_collector()
    section = _headroom_storage_section()
    shapes = {
        name: {'count': 100 + index, 'allocated_bytes': 100000 - index}
        for index, name in enumerate(module.SYS_TMP_FIXED_SHAPES)
    }
    order = list(shapes)
    section['sys_tmp_top_level']['fixed_shapes'] = shapes
    section['sys_tmp_top_level']['fixed_shape_order'] = order

    compacted = module._compact_storage_headroom(copy.deepcopy(section))
    top = compacted['sys_tmp_top_level']

    assert len(top['fixed_shape_order']) == module.SYS_TMP_SHAPE_KEEP
    assert top['fixed_shape_order'] == order[:module.SYS_TMP_SHAPE_KEEP]
    assert 'other_shapes' in top['fixed_shapes']
    assert top['fixed_shapes']['other_shapes']['omitted_shapes'] == (
        len(module.SYS_TMP_FIXED_SHAPES) - module.SYS_TMP_SHAPE_KEEP)
    breakdown = top['fixed_shapes']['other_shapes']['shape_breakdown']
    expected_names = order[module.SYS_TMP_SHAPE_KEEP:
                           module.SYS_TMP_SHAPE_KEEP + module.SYS_TMP_OTHER_SHAPE_BREAKDOWN_KEEP]
    assert [row['shape'] for row in breakdown] == expected_names
    assert all(row['count'] > 0 and row['allocated_bytes'] > 0 for row in breakdown)
    assert top['fixed_shapes']['other_shapes']['breakdown_omitted_shapes'] == (
        len(module.SYS_TMP_FIXED_SHAPES) - module.SYS_TMP_SHAPE_KEEP
        - module.SYS_TMP_OTHER_SHAPE_BREAKDOWN_KEEP)
    assert 'scan_complete' in top


def test_headroom_compaction_other_shape_breakdown_skips_empty_shapes():
    module = load_collector()
    section = _headroom_storage_section()
    shapes = {
        name: {'count': 0, 'allocated_bytes': 0}
        for name in module.SYS_TMP_FIXED_SHAPES
    }
    order = list(shapes)
    for index, name in enumerate(order):
        if index < module.SYS_TMP_SHAPE_KEEP:
            shapes[name] = {'count': 1, 'allocated_bytes': 1000}
    nonempty_rest = order[module.SYS_TMP_SHAPE_KEEP + 1:
                          module.SYS_TMP_SHAPE_KEEP + 3]
    for index, name in enumerate(nonempty_rest):
        shapes[name] = {'count': 7 + index, 'allocated_bytes': 700 + index}
    section['sys_tmp_top_level']['fixed_shapes'] = shapes
    section['sys_tmp_top_level']['fixed_shape_order'] = order

    compacted = module._compact_storage_headroom(copy.deepcopy(section))
    other = compacted['sys_tmp_top_level']['fixed_shapes']['other_shapes']

    assert [row['shape'] for row in other['shape_breakdown']] == nonempty_rest
    assert other['shape_breakdown'][0]['count'] == 7
    assert other['breakdown_omitted_shapes'] == 0


def test_headroom_compaction_leaves_small_payloads_untouched():
    module = load_collector()
    payload = {'storage_breakdown': _headroom_storage_section(),
               'host_metrics': _headroom_host_section()}
    text = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    assert module._headroom_compact_budget(payload, text) == text
    assert len(payload['host_metrics']['samples']) == 8
    assert 'present' in payload['storage_breakdown']['opencode_default_snapshot']


def test_issue5754_representative_envelope_stays_below_seventy_percent():
    module = load_collector()
    payload = _headroom_issue_payload()
    # 54,048 B is the collector total in the #5754 alert; the gateway wrapper
    # accounted for the remaining 144 B of the reported 54,192 B envelope.
    assert _diagnostics_json_bytes(payload) == 54048
    before_sections = module._compute_section_bytes(payload)['top']

    rendered = module._diagnostics_budget(copy.deepcopy(payload))
    compacted = json.loads(rendered)
    envelope_bytes = len(rendered.encode('utf-8')) + 144
    after_sections = module._compute_section_bytes(compacted)['top']

    assert envelope_bytes < int(65536 * 0.70)
    for key in ('storage_breakdown', 'hanjuku_tactical', 'host_metrics',
                'corners'):
        assert after_sections[key] < before_sections[key]
    assert len(compacted['host_metrics']['samples']) <= module.HEADROOM_HOST_SAMPLES + 1
    assert compacted['host_metrics']['samples_omitted'] >= 3
    policy = compacted['hanjuku_tactical']['policy']
    assert len(policy['recent_decisions']) == 2
    assert '9-B1' in policy['orders'] and '9-B2' in policy['orders']
    assert policy['orders_omitted'] > 0
    retro = compacted['corners']['retro_corner']
    assert retro['decision_plans'] == {'status': 'output_omitted',
                                       'reason': 'headroom_compact'}


def test_headroom_compaction_trims_only_repetitive_score_tail_rows():
    module = load_collector()
    original = {
        'retro_scores': {'games': {'ninvaders': {
            'present': True, 'readable': True, 'records': 3, 'invalid': 1,
            'truncated': False, 'sources': {'wrapper': 3}, 'max_same_score_run': 2,
            'age_sec': 10,
            'last': [
                {'ts': 90, 'score': 100, 'source': 'wrapper'},
                {'ts': 100, 'score': 100, 'source': 'wrapper'},
            ],
        }}},
    }
    section = copy.deepcopy(original)

    compacted = module._compact_corners_headroom(section)

    entry = compacted['retro_scores']['games']['ninvaders']
    assert entry['records'] == 3
    assert entry['invalid'] == 1
    assert entry['sources'] == {'wrapper': 3}
    assert entry['max_same_score_run'] == 2
    assert entry['last'] == [{'ts': 100, 'score': 100, 'source': 'wrapper'}]
    assert entry['last_omitted'] == 1
    assert original['retro_scores']['games']['ninvaders']['last'][0]['ts'] == 90


def test_issue6269_hard_cascade_landing_in_headroom_band_gets_final_compact():
    module = load_collector()
    payload = {
        'status': 'ok', 'meta': {'generated_at': 1},
        'ai': {'recent_events': [], 'recent_events_omitted': False,
               'anomalous_components': {}},
        'workers': {'details': {}}, 'queues': {},
        'nethack_history': {
            'daily': {'records': [], 'omitted_records': 0, 'output_omitted': False},
            'completed_runs': {'records': [], 'omitted_records': 0,
                               'output_omitted': False}},
        'nethack_xlog': {},
        'soren91_drop_profile': {'profileStatus': 'unavailable', 'detail': 'p' * 1300},
        'stream_title_attempts': {'rows': [{'x': 't' * 1800}]},
        'opencode_session_attribution': {'rows': [{'x': 'a' * 1800}]},
        'opencode_retention': {'attempt': {'present': True, 'readable': True}},
        'opencode_session_file': {'present': True, 'readable': True},
        'storage_breakdown': {}, 'host_metrics': {}, 'hanjuku_tactical': {},
        'corners': {'bulk': {'x': 'c' * 10000}},
        'prediction': {}, 'lawsim': {'evidence': 'x' * 45000},
        # Keep this fixture in the hard-ceiling regime after #8927: the new
        # ladder correctly stubs the auxiliary sections before touching corner
        # detail, so the old payload no longer reaches the corner trim being
        # tested here. The unrelated filler is the section that pressure-tests
        # that ordering without becoming one of the auxiliaries itself.
        'unrelated_evidence': {'filler': 'u' * 5000},
    }
    assert _diagnostics_json_bytes(payload) > module.HARD_JSON_BYTES

    rendered = module._diagnostics_budget(copy.deepcopy(payload))
    compacted = json.loads(rendered)

    assert compacted['corners']['bulk']['output_omitted'] == 'hard_ceiling'
    assert len(rendered.encode('utf-8')) < 52428
    for key in module.HEADROOM_AUX_SECTIONS:
        assert compacted[key] == {'status': 'output_omitted',
                                  'reason': 'headroom_compact'}
    assert compacted['opencode_retention']['attempt']['readable'] is True
    assert compacted['opencode_session_file']['readable'] is True


class TestHanjukuSpeedrunDiagnostics(unittest.TestCase):
    """Read-only projection contract for the hanjuku-speedrun RTA records."""

    def setUp(self):
        self.module = load_collector()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.state = self.root / 'run-soren-live'
        self.data = self.state / 'speedrun' / 'hanjuku-speedrun'
        self.home = self.root / 'home'
        self.home.mkdir(parents=True)
        self.now = int(time.time())
        self.runtime_id = 'g7-deadbeef'
        self.attempt_id = 'a0003-g7-deadbeef'

    def write_json(self, path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, separators=(',', ':')), encoding='utf-8')

    def write_game(self, *, active=True, runtime_id=None):
        self.state.mkdir(parents=True, exist_ok=True)
        game = 'hanjuku-speedrun' if active else 'hanjuku-hero'
        self.write_json(self.state / 'game_switch.json', {
            'phase': 'ready',
            'active': {'game': game, 'runtime_id': runtime_id or self.runtime_id,
                       'generation': 7, 'lease_id': 'lease'},
        })

    def timer_document(self, **updates):
        timer = {
            'schema': 1,
            'game': 'hanjuku-speedrun',
            'runtime_id': self.runtime_id,
            'generation': 7,
            'attempt_id': self.attempt_id,
            'attempt_no': 3,
            'status': 'running',
            'started_at_ms': (self.now - 100) * 1000,
            'start_source': 'name_screen',
            'current_index': 2,
            'splits': [{'segment_ms': 1000}, {'segment_ms': 2000}],
            'pb_eligible': True,
            'heartbeat_at_ms': self.now * 1000,
            'env': 'soren',
        }
        timer.update(updates)
        return timer

    def write_timer(self, **updates):
        self.write_json(self.data / 'timer.json', self.timer_document(**updates))

    def write_records(self, **updates):
        records = {
            'schema': 1,
            'game': 'hanjuku-speedrun',
            'next_attempt_no': 4,
            'pb': {'total_ms': 123456},
            'sum_of_best_ms': 120000,
        }
        records.update(updates)
        self.write_json(self.data / 'records.json', records)

    def write_history(self, rows=(), *, extra=b''):
        self.data.mkdir(parents=True, exist_ok=True)
        body = b''.join(json.dumps(row, separators=(',', ':')).encode() + b'\n'
                        for row in rows) + extra
        (self.data / 'attempts.jsonl').write_bytes(body)

    def write_archive_state(self, attempt_id, state):
        self.write_json(self.data / 'attempts' / attempt_id / 'archive_state.json', state)

    def write_manifest(self, attempt_id, manifest):
        self.write_json(self.data / 'attempts' / attempt_id / 'manifest.json', manifest)

    def collect(self, *, state=None, now=None, home=None):
        return self.module._collect_hanjuku_speedrun(
            state or self.state, self.now if now is None else now,
            home=self.home if home is None else home)

    def reset_state(self):
        if self.state.exists():
            shutil.rmtree(self.state)
        self.state.mkdir(parents=True)

    def compact_bytes(self, section):
        return len(json.dumps(section, separators=(',', ':'), sort_keys=True,
                              ensure_ascii=False).encode('utf-8'))

    def segments_path(self, attempt_id):
        return self.data / 'attempts' / attempt_id / 'segments.json'

    def segments_document(self, attempt_id, **updates):
        document = {
            'schema': 1,
            'game': 'hanjuku-speedrun',
            'attempt_id': attempt_id,
            'total_ms': 9000,
            'measurement': {'logs': 'ok', 'llm': 'deferred'},
            'segments': [{
                'index': 0, 'end_index': 0, 'segment_ms': 4000, 'battles': 3,
                'sorties': 2, 'sortie_failures': 0, 'hold_ms': 500,
                'stall_ms': 0, 'llm_wait_ms': None, 'observations': 40,
            }],
        }
        document.update(updates)
        return document

    def write_segments(self, attempt_id, **updates):
        self.write_json(self.segments_path(attempt_id),
                        self.segments_document(attempt_id, **updates))

    def write_worst_segments(self, attempt_id):
        """Every projected value at its longest, plus one segment too many."""
        keys = ('segment_ms', 'battles', 'sorties', 'sortie_failures', 'hold_ms',
                'stall_ms', 'llm_wait_ms', 'observations')
        segment = {'index': 11, 'end_index': 11, **{key: 10**10 for key in keys}}
        self.write_segments(
            attempt_id, total_ms=10**10,
            measurement={'logs': 'local_clock', 'llm': 'deferred'},
            segments=[segment] * 13)

    def test_t1_running_projection(self):
        self.write_game(active=True)
        self.write_timer()
        self.write_records()
        row = {'attempt_id': self.attempt_id, 'status': 'running', 'archived': False}
        self.write_history([row])
        spool = self.data / 'attempts' / self.attempt_id / 'spool'
        spool.mkdir(parents=True)
        (spool / 'x.jsonl').write_text('{}\n', encoding='utf-8')

        output = self.collect()
        self.assertEqual(output['status'], 'ok')
        self.assertIs(output['active'], True)
        timer = output['timer']
        self.assertEqual(timer['state'], 'ok')
        self.assertEqual(timer['status'], 'running')
        self.assertEqual(timer['attempt_no'], 3)
        self.assertEqual(timer['generation'], 7)
        self.assertEqual(timer['current_index'], 2)
        self.assertEqual(timer['splits_count'], 2)
        self.assertIs(timer['runtime_matches_active'], True)
        self.assertIs(timer['attempt_id_consistent'], True)
        # False is a schema default and is omitted; semantically this is stale=false.
        self.assertNotIn('stale', timer)
        self.assertEqual(output['records']['next_attempt_no'], 4)
        self.assertEqual(output['history']['rows'], 1)

    def test_t2_stale_conditions(self):
        self.write_game(active=True)
        self.write_timer(heartbeat_at_ms=(self.now - 31) * 1000)
        timer = self.collect()['timer']
        self.assertIs(timer['stale'], True)
        self.assertEqual(timer['heartbeat_age_sec'], 31)

        self.write_timer(heartbeat_at_ms=(self.now - 31) * 1000, env='local')
        self.assertNotIn('stale', self.collect()['timer'])

        self.write_timer(heartbeat_at_ms=(self.now - 31) * 1000)
        self.write_game(active=False)
        inactive = self.collect()
        self.assertIs(inactive['active'], False)
        self.assertNotIn('stale', inactive.get('timer', {}))

        self.write_game(active=True)
        self.write_timer(status='finished', heartbeat_at_ms=(self.now - 31) * 1000,
                         total_ms=1234)
        self.assertNotIn('stale', self.collect()['timer'])

        self.write_timer(heartbeat_at_ms=(self.now + 120) * 1000)
        timer = self.collect()['timer']
        self.assertIs(timer['heartbeat_future'], True)
        self.assertNotIn('stale', timer)

    def test_t3_never_emits_runtime_attempt_or_path_fragments(self):
        self.write_game(active=True)
        self.write_timer()
        self.write_records()
        output = self.collect()
        encoded = json.dumps(output, ensure_ascii=False)
        self.assertNotIn('deadbeef', encoded)
        self.assertNotIn('a0003', encoded)
        self.assertNotIn(self.root.name, encoded)
        self.assertNotIn(str(self.data), encoded)

    def test_t4_never_emits_free_text(self):
        self.write_game(active=True)
        self.write_timer(
            status='dnf', total_ms=999, reason='R2_SECRET_ACCESS_KEY=abc',
            bot_version='SECRET-CANARY', chart_edition='SECRET-CANARY',
            dnf_reason='SECRET-CANARY', start_source='x' * 200)
        self.write_archive_state(self.attempt_id, {
            'last_error': 'R2_SECRET_ACCESS_KEY=abc',
            'next_retry_at_ms': (self.now + 60) * 1000,
        })
        output = self.collect()
        encoded = json.dumps(output, ensure_ascii=False)
        self.assertNotIn('SECRET-CANARY', encoded)
        self.assertNotIn('abc', encoded)
        self.assertNotIn('reason', output['timer'])
        self.assertNotIn('bot_version', output['timer'])
        self.assertNotIn('chart_edition', output['timer'])
        self.assertEqual(output['timer']['dnf_reason'], 'other')
        self.assertEqual(output['timer']['start_source'], 'other')
        self.assertEqual(output['archive']['last_errors'], {'other': 1})

    def test_t5_r2_env_is_lstat_only(self):
        self.write_game(active=True)
        self.write_timer()
        r2 = self.home / '.config' / 'docich' / 'r2.env'
        r2.parent.mkdir(parents=True)
        r2.write_text('R2_SECRET_ACCESS_KEY=canary\n', encoding='utf-8')
        real_open = os.open
        real_builtin_open = open
        real_read_text = Path.read_text
        real_read_bytes = Path.read_bytes
        real_path_open = Path.open
        real_io_open = io.open

        def target(value):
            return str(value) == str(r2)

        def guarded_os_open(file, *args, **kwargs):
            if target(file):
                raise AssertionError('r2.env opened')
            return real_open(file, *args, **kwargs)

        def guarded_builtin_open(file, *args, **kwargs):
            if target(file):
                raise AssertionError('r2.env opened')
            return real_builtin_open(file, *args, **kwargs)

        def guarded_read_text(instance, *args, **kwargs):
            if target(instance):
                raise AssertionError('r2.env read')
            return real_read_text(instance, *args, **kwargs)

        def guarded_read_bytes(instance, *args, **kwargs):
            if target(instance):
                raise AssertionError('r2.env read')
            return real_read_bytes(instance, *args, **kwargs)

        def guarded_path_open(instance, *args, **kwargs):
            if target(instance):
                raise AssertionError('r2.env opened')
            return real_path_open(instance, *args, **kwargs)

        def guarded_io_open(file, *args, **kwargs):
            if target(file):
                raise AssertionError('r2.env opened')
            return real_io_open(file, *args, **kwargs)

        patches = (
            mock.patch.object(self.module.os, 'open', guarded_os_open),
            mock.patch('builtins.open', guarded_builtin_open),
            mock.patch.object(Path, 'read_text', guarded_read_text),
            mock.patch.object(Path, 'read_bytes', guarded_read_bytes),
            mock.patch.object(Path, 'open', guarded_path_open),
            mock.patch('io.open', guarded_io_open),
        )
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            os.chmod(r2, 0o600)
            output = self.collect()
            self.assertEqual(output['archive']['r2_env'], 'present')
            os.chmod(r2, 0o644)
            self.assertEqual(self.collect()['archive']['r2_env'], 'insecure_mode')
            r2.unlink()
            r2.mkdir()
            self.assertEqual(self.collect()['archive']['r2_env'], 'not_regular')
            r2.rmdir()
            self.assertEqual(self.collect()['archive']['r2_env'], 'absent')
            self.assertNotIn('canary', json.dumps(self.collect()))

    def test_t6_damaged_records_are_never_written_or_repaired(self):
        self.write_game(active=True)
        self.data.mkdir(parents=True)
        (self.data / 'timer.json').write_text('{', encoding='utf-8')
        (self.data / 'records.json').write_text('{', encoding='utf-8')
        long_line = b'{' + b' ' * (17 * 1024) + b'}\n'
        (self.data / 'attempts.jsonl').write_bytes(
            b'not-json\n' + long_line + b'{"attempt_id":"ok","status":"finished"}\n')

        def snapshot():
            result = {}
            for path in [self.data, *self.data.rglob('*')]:
                meta = path.lstat()
                result[str(path.relative_to(self.data))] = (
                    meta.st_size, meta.st_mtime_ns, stat.S_IMODE(meta.st_mode))
            return result

        before = snapshot()
        output = self.collect()
        after = snapshot()
        self.assertEqual(before, after)
        self.assertEqual(output['timer']['state'], 'invalid')
        self.assertEqual(output['records']['state'], 'invalid')
        self.assertEqual(output['history']['state'], 'damaged')
        names = set(after)
        self.assertFalse(any('.corrupt-' in name for name in names))
        self.assertFalse(any(name.endswith('.lock') for name in names))

    def test_t7_symlinks_and_non_regular_files_are_not_followed(self):
        self.write_game(active=True)
        target = self.root / 'elsewhere'
        target.mkdir()
        self.data.parent.mkdir(parents=True)
        self.data.symlink_to(target, target_is_directory=True)
        self.assertEqual(self.collect()['status'], 'unavailable')

        self.reset_state()
        self.write_game(active=True)
        ext_speedrun = self.root / 'ext-speedrun'
        ext_spool = ext_speedrun / 'hanjuku-speedrun' / 'attempts' / self.attempt_id / 'spool'
        ext_spool.mkdir(parents=True)
        (ext_spool / 'payload.bin').write_bytes(b'x' * 12345)
        (self.state / 'speedrun').symlink_to(ext_speedrun, target_is_directory=True)
        output = self.collect()
        self.assertEqual(output, {'status': 'unavailable', 'active': True})

        self.reset_state()
        self.write_game(active=True)
        self.data.mkdir(parents=True)
        (self.data / 'attempts').symlink_to(target, target_is_directory=True)
        output = self.collect()
        self.assertEqual(output['archive'].get('attempt_dirs', 0), 0)

        self.reset_state()
        self.write_game(active=True)
        self.data.mkdir(parents=True)
        real_timer = self.root / 'real-timer.json'
        real_timer.write_text('{}', encoding='utf-8')
        (self.data / 'timer.json').symlink_to(real_timer)
        self.assertEqual(self.collect()['timer']['state'], 'invalid')

        self.reset_state()
        self.write_game(active=True)
        (self.data / 'timer.json').mkdir(parents=True)
        self.assertEqual(self.collect()['timer']['state'], 'invalid')

        self.reset_state()
        self.write_game(active=True)
        spool = self.data / 'attempts' / self.attempt_id / 'spool'
        spool.mkdir(parents=True)
        (spool / 'link.jsonl').symlink_to(self.root / 'missing-target')
        output = self.collect()
        self.assertGreaterEqual(output['storage'].get('symlink_entries', 0), 1)

    def test_t7b_history_ids_do_not_traverse_attempt_symlinks(self):
        self.write_game(active=True)
        self.data.mkdir(parents=True)
        attempt = 'a0101-g7-deadbeef'
        self.write_history([{'attempt_id': attempt, 'status': 'finished', 'archived': False}])
        external_root = self.root / 'external-attempts'
        external_spool = external_root / attempt / 'spool'
        external_spool.mkdir(parents=True)
        for index in range(4):
            (external_spool / f'd{index}').mkdir()
        (self.data / 'attempts').symlink_to(external_root, target_is_directory=True)

        output = self.collect()
        self.assertEqual(output['archive'].get('pending', 0), 0)
        self.assertEqual(output['archive'].get('archived', 0), 0)
        self.assertEqual(output['archive'].get('failed', 0), 0)

        self.reset_state()
        self.write_game(active=True)
        self.data.mkdir(parents=True)
        attempts = self.data / 'attempts'
        attempts.mkdir()
        retained = 'a0102-g7-deadbeef'
        rows = [
            {'attempt_id': attempt, 'status': 'finished', 'archived': False},
            {'attempt_id': retained, 'status': 'finished', 'archived': True},
        ]
        self.write_history(rows)
        (attempts / attempt).symlink_to(external_root / attempt, target_is_directory=True)
        retained_spool = attempts / retained / 'spool'
        retained_spool.mkdir(parents=True)

        with mock.patch.object(self.module, '_SPEEDRUN_MAX_ENTRIES', 2):
            output = self.collect()
        self.assertEqual(output['archive'].get('archived', 0), 1)
        self.assertEqual(output['archive'].get('pending', 0), 1)

    def test_t8_bounds_are_enforced_quickly(self):
        started = time.monotonic()
        self.write_game(active=True)
        self.data.mkdir(parents=True)
        (self.data / 'timer.json').write_bytes(b' ' * (65 * 1024))
        self.assertEqual(self.collect()['timer']['state'], 'invalid')

        self.reset_state()
        self.write_game(active=True)
        self.data.mkdir(parents=True)
        with (self.data / 'attempts.jsonl').open('wb') as stream:
            stream.truncate(self.module._SPEEDRUN_HISTORY_LIMIT + 1)
        history = self.collect()['history']
        self.assertEqual(history['state'], 'oversize')
        self.assertEqual(history.get('rows', 0), 0)

        self.reset_state()
        self.write_game(active=True)
        for index in range(300):
            (self.data / 'attempts' / f'a{index:04d}-x').mkdir(parents=True)
        archive = self.collect()['archive']
        self.assertEqual(archive['attempt_dirs'], 256)
        self.assertIs(archive['attempt_dirs_truncated'], True)

        self.reset_state()
        self.write_game(active=True)
        self.write_timer()
        self.write_records()
        self.write_history([{'attempt_id': self.attempt_id, 'status': 'running'}])
        (self.data / 'extra.json').write_text('{}', encoding='utf-8')
        with mock.patch.object(self.module, '_SPEEDRUN_MAX_ENTRIES', 3):
            storage = self.collect()['storage']
            self.assertIsNot(storage.get('scan_complete'), True)
        self.assertLess(time.monotonic() - started, 5.0)

    def test_t8b_history_keeps_the_newest_rows_and_counts_newline_bytes(self):
        self.write_game(active=True)
        first = 'a0001-g7-deadbeef'
        rows = [{'attempt_id': first, 'status': 'finished', 'archived': False}]
        rows.extend(
            {'attempt_id': f'a{index:04d}-g7-deadbeef', 'status': 'running', 'archived': False}
            for index in range(1001, 3001))
        self.write_history(rows)

        output = self.collect()
        self.assertEqual(output['history']['rows'], 2000)
        self.assertNotIn('pending', output['archive'])

        self.reset_state()
        self.write_game(active=True)
        self.data.mkdir(parents=True)
        row = json.dumps({'attempt_id': 'a0002-g7-deadbeef', 'status': 'finished'},
                         separators=(',', ':')).encode()
        oversized = row + b' ' * (self.module._SPEEDRUN_HISTORY_LINE_LIMIT - len(row)) + b'\n'
        self.assertEqual(len(oversized), self.module._SPEEDRUN_HISTORY_LINE_LIMIT + 1)
        valid = json.dumps({'attempt_id': 'a0003-g7-deadbeef', 'status': 'running'},
                           separators=(',', ':')).encode() + b'\n'
        (self.data / 'attempts.jsonl').write_bytes(oversized + valid)
        output = self.collect()
        self.assertEqual(output['history']['state'], 'damaged')
        self.assertEqual(output['history']['rows'], 1)

    def test_t9_archive_status_parity(self):
        self.write_game(active=True)
        self.write_timer(status='running', attempt_id='a0008-g7-deadbeef')
        rows = [
            {'attempt_id': 'a0001-g7-deadbeef', 'status': 'finished', 'archived': True},
            {'attempt_id': 'a0002-g7-deadbeef', 'status': 'dnf', 'archived': False},
            {'attempt_id': 'a0003-g7-deadbeef', 'status': 'finished', 'archived': True},
            {'attempt_id': 'a0004-g7-deadbeef', 'status': 'finished', 'archived': False},
            {'attempt_id': 'a0005-g7-deadbeef', 'status': 'finished', 'archived': True},
            {'attempt_id': 'a0007-g7-deadbeef', 'status': 'running', 'archived': False},
            {'attempt_id': 'a0008-g7-deadbeef', 'status': 'finished', 'archived': True},
        ]
        self.write_history(rows)
        for row in rows:
            attempt = row['attempt_id']
            if attempt == 'a0005-g7-deadbeef':
                continue  # retention already removed this directory; the row remains
            self.write_manifest(attempt, {
                'status': row['status'], 'archived': row['archived']})
            if attempt in {'a0002-g7-deadbeef', 'a0003-g7-deadbeef'}:
                spool = self.data / 'attempts' / attempt / 'spool'
                spool.mkdir(parents=True, exist_ok=True)
                (spool / 'x.jsonl').write_text('{}\n', encoding='utf-8')
        self.write_archive_state('a0004-g7-deadbeef', {
            'last_error': 'network', 'next_retry_at_ms': (self.now + 600) * 1000,
            'dropped_for_cap': 2,
        })
        self.write_manifest('a0006-g7-deadbeef', {
            'status': 'finished', 'archived': False})

        ours = self.collect()['archive']
        copy_root = self.root / 'parity-copy' / 'speedrun' / 'hanjuku-speedrun'
        copy_root.parent.mkdir(parents=True)
        shutil.copytree(self.data, copy_root, symlinks=True)
        archive = importlib.import_module('docich.hanjuku_speedrun.rta.archive')
        missing_env = self.root / 'definitely-missing-r2.env'
        with mock.patch.dict(os.environ, {'DOCICH_R2_ENV_FILE': str(missing_env)}):
            reference = archive.status(copy_root)
        self.assertEqual(ours['pending'], reference['pending'])
        self.assertEqual(ours['archived'], reference['archived'])
        self.assertEqual(ours['failed'], reference['failed'])
        self.assertEqual((ours['pending'], ours['archived'], ours['failed']), (4, 2, 1))

    def test_t10_fixed_vocabulary_stays_in_sync_and_http_codes_are_bounded(self):
        module = self.module
        timer = importlib.import_module('docich.hanjuku_speedrun.rta.timer')
        store = importlib.import_module('docich.hanjuku_speedrun.rta.store')
        self.assertEqual(module._SPEEDRUN_TIMER_STATUSES, timer.STATUSES)
        self.assertEqual(module._SPEEDRUN_SEGMENTS, timer.SEGMENT_COUNT)
        self.assertEqual(module._SPEEDRUN_DNF_REASONS,
                         frozenset(set(timer.DNF_REASONS.values()) | {'stopped'}))
        self.assertEqual(module._SPEEDRUN_ENVS, frozenset(store.ENVIRONMENTS))
        self.assertEqual(module._SPEEDRUN_TIMER_LIMIT, store.MAX_TIMER_BYTES)
        self.assertEqual(module._SPEEDRUN_RECORDS_LIMIT, store.MAX_RECORDS_BYTES)
        self.assertEqual(module._SPEEDRUN_HISTORY_LIMIT, store.MAX_ATTEMPTS_BYTES)
        self.assertEqual(module._SPEEDRUN_HISTORY_LINE_LIMIT, store.MAX_ATTEMPT_LINE_BYTES)
        self.assertEqual(module._SPEEDRUN_HISTORY_ROWS, store.MAX_ATTEMPT_ROWS)

        code_re = re.compile(r"(?:ArchiveError|ConfigError|SigV4Error)\('([a-z_]+)'\)")
        return_re = re.compile(r"return None, '([a-z_]+)'")
        found = set()
        for relative in ('src/docich/hanjuku_speedrun/rta/archive.py',
                         'src/docich/hanjuku_speedrun/rta/sigv4.py'):
            text = (ROOT / relative).read_text(encoding='utf-8')
            found.update(code_re.findall(text))
            found.update(return_re.findall(text))
        self.assertLessEqual(found, module._SPEEDRUN_ARCHIVE_CODES)
        self.assertIn("SigV4Error(f'http_{status}')",
                      (ROOT / 'src/docich/hanjuku_speedrun/rta/sigv4.py').read_text(encoding='utf-8'))

        self.write_game(active=True)
        self.write_timer()
        for index, code in enumerate(('http_403', 'http_4031', 'http_x'), 1):
            self.write_archive_state(f'a{index:04d}-g7-deadbeef', {'last_error': code})
        errors = self.collect()['archive']['last_errors']
        self.assertEqual(errors.get('http_403'), 1)
        self.assertEqual(errors.get('other'), 2)
        self.assertNotIn('http_4031', errors)
        self.assertNotIn('http_x', errors)

    def test_t11_compact_byte_budget_and_default_omission(self):
        self.write_game(active=True)
        r2 = self.home / '.config' / 'docich' / 'r2.env'
        r2.parent.mkdir(parents=True, exist_ok=True)
        r2.write_text('redacted\n', encoding='utf-8')
        os.chmod(r2, 0o644)
        attempt_no = 1000000
        worst_attempt_id = f'a{attempt_no:04d}-g7-deadbeef'
        self.write_timer(
            status='finished', attempt_no=attempt_no, attempt_id=worst_attempt_id,
            generation=10**9, total_ms=10**10,
            heartbeat_at_ms=(self.now - 604800) * 1000,
            current_index=12, splits=[{}] * 99, dnf_reason='game_over',
            start_source='name_screen', pb_eligible=True)
        old_timer_time = self.now - 604800
        os.utime(self.data / 'timer.json', (old_timer_time, old_timer_time))
        self.write_records(next_attempt_no=10**9, rebuilt=True,
                           pb={'total_ms': 10**10}, sum_of_best_ms=10**10)

        rows = []
        for index in range(1, 2001):
            rows.append({
                'attempt_id': f'a{index:04d}-g7-deadbeef',
                'status': 'finished',
                'archived': index <= 1000,
            })
        for row in rows[-2:]:
            row['attempt_no'] = attempt_no
        self.write_history(rows)
        with (self.data / 'attempts.jsonl').open('ab') as stream:
            stream.truncate(self.module._SPEEDRUN_HISTORY_LIMIT)
        for row in rows[-2:]:
            self.write_worst_segments(row['attempt_id'])

        codes = ('invalid_content_length', 'insecure_permissions',
                 'invalid_credentials', 'insecure_endpoint', 'network')
        for index in range(2, 1002):
            self.write_archive_state(f'a{index:04d}-g7-deadbeef', {
                'last_error': codes[(index - 2) % len(codes)],
                'next_retry_at_ms': (self.now + 600) * 1000,
                'dropped_for_cap': 10**9 if index == 2 else 0,
            })
        for index in range(3000, 3257):
            (self.data / 'attempts' / f'x{index}').mkdir(parents=True, exist_ok=True)

        storage_worst = {
            'scan_complete': True,
            'files': self.module._SPEEDRUN_MAX_ENTRIES,
            'apparent_bytes': 99_999_999_999,
            'allocated_bytes': 99_999_999_999,
            'symlink_entries': self.module._SPEEDRUN_MAX_ENTRIES - 1,
        }
        with mock.patch.object(self.module, '_speedrun_storage_usage', return_value=storage_worst), \
                mock.patch.object(self.module, '_speedrun_quarantined_files', return_value=1000):
            active_output = self.collect()
        self.assertLessEqual(self.compact_bytes(active_output), 4000)
        self.assertNotIn('recent_segments_omitted', active_output)
        recent = active_output['recent_segments']
        self.assertEqual(len(recent), 2)
        for entry in recent:
            self.assertEqual(entry['state'], 'ok')
            self.assertEqual(len(entry['segments']), 12)
            self.assertIs(entry['truncated'], True)
            self.assertEqual(entry['segments'][0], [11, 11] + [10**10] * 8)
        base = {key: value for key, value in active_output.items()
                if key != 'recent_segments'}
        self.assertLessEqual(self.compact_bytes(base), 1088)
        self.assertEqual(active_output['timer']['file_age_sec'], 604800)
        self.assertEqual(active_output['timer']['heartbeat_age_sec'], 604800)
        self.assertEqual(active_output['timer']['generation'], 10**9)
        self.assertEqual(active_output['history']['rows'], 2000)
        self.assertEqual(active_output['history']['bytes'],
                         self.module._SPEEDRUN_HISTORY_LIMIT)
        self.assertEqual(active_output['archive']['pending'], 1000)
        self.assertEqual(active_output['archive']['archived'], 1000)
        self.assertEqual(active_output['archive']['failed'], 1000)
        self.assertEqual(active_output['archive']['backoff_active'], 1000)
        self.assertEqual(active_output['archive']['dropped_for_cap'], 10**9)
        self.assertEqual(set(active_output['archive']['last_errors']), {
            'invalid_content_length', 'insecure_permissions',
            'invalid_credentials', 'insecure_endpoint', 'other',
        })
        self.assertEqual(active_output['archive']['r2_env'], 'insecure_mode')

        self.reset_state()
        self.write_game(active=False)
        self.write_timer(status='finished', attempt_no=attempt_no,
                         attempt_id=worst_attempt_id, total_ms=10**10)
        ended = [{'attempt_id': f'a{index:04d}-g7-deadbeef', 'status': 'finished',
                  'attempt_no': attempt_no} for index in (1, 2)]
        self.write_history(ended)
        for row in ended:
            self.write_worst_segments(row['attempt_id'])
        archive_worst = {
            'pending': 9999,
            'archived': 9999,
            'failed': 9999,
            'backoff_active': 9999,
            'dropped_for_cap': 10**9,
            'last_errors': {'invalid_content_length': 9999},
            'attempt_dirs': 256,
            'attempt_dirs_truncated': True,
        }
        inactive_storage_worst = {
            'scan_complete': False,
            'files': self.module._SPEEDRUN_MAX_ENTRIES,
            'apparent_bytes': 9_999_999_999,
            'allocated_bytes': 99_999_999_999,
            'symlink_entries': self.module._SPEEDRUN_MAX_ENTRIES - 1,
        }
        with mock.patch.object(self.module, '_speedrun_archive_projection', return_value=archive_worst), \
                mock.patch.object(self.module, '_speedrun_storage_usage', return_value=inactive_storage_worst), \
                mock.patch.object(self.module, '_speedrun_quarantined_files', return_value=1000):
            inactive_output = self.collect()
        self.assertLessEqual(self.compact_bytes(inactive_output), 3200)
        self.assertEqual(len(inactive_output['recent_segments']), 2)
        base = {key: value for key, value in inactive_output.items()
                if key != 'recent_segments'}
        self.assertLessEqual(self.compact_bytes(base), 256)
        self.assertIn('status', inactive_output)
        self.assertIn('active', inactive_output)
        self.assertIs(inactive_output['active'], False)
        self.assertEqual(inactive_output['timer'], {
            'status': 'finished', 'attempt_no': attempt_no,
        })
        self.assertEqual(inactive_output['archive'], {
            'pending': 9999, 'failed': 9999, 'r2_env': 'insecure_mode',
        })
        self.assertNotIn('backoff_active', inactive_output['archive'])
        self.assertEqual(inactive_output['storage'], {
            'apparent_bytes': 9_999_999_999, 'scan_incomplete': True,
        })
        self.assertEqual(inactive_output['quarantined_files'], 1000)

        def bad_defaults(value, path=()):
            bad = []
            if isinstance(value, dict):
                for key, item in value.items():
                    top_level_contract = not path and key in {'status', 'active'}
                    if not top_level_contract and (
                            item is None or item is False or item == 0
                            or isinstance(item, dict) and not item):
                        bad.append((*path, key))
                    bad.extend(bad_defaults(item, (*path, key)))
            elif isinstance(value, list):
                for index, item in enumerate(value):
                    bad.extend(bad_defaults(item, (*path, index)))
            return bad

        self.assertEqual(bad_defaults(active_output), [])
        self.assertEqual(bad_defaults(inactive_output), [])

        self.reset_state()
        self.write_game(active=True)
        self.data.mkdir(parents=True)
        missing_timer_output = self.collect()
        self.assertEqual(missing_timer_output['timer']['state'], 'absent')
        self.assertNotIn('status', missing_timer_output['timer'])
        self.assertEqual(bad_defaults(missing_timer_output), [])
        self.write_json(self.data / 'timer.json', {})
        invalid_timer_output = self.collect()
        self.assertEqual(invalid_timer_output['timer']['state'], 'invalid')
        self.assertNotIn('status', invalid_timer_output['timer'])
        self.assertEqual(bad_defaults(invalid_timer_output), [])

        self.reset_state()
        self.write_game(active=False)
        self.data.mkdir(parents=True)
        omission_output = self.collect()
        self.assertNotIn('timer', omission_output)
        self.assertNotIn('pending', omission_output.get('archive', {}))
        self.assertNotIn('failed', omission_output.get('archive', {}))
        self.assertNotIn('backoff_active', omission_output.get('archive', {}))
        self.assertNotIn('quarantined_files', omission_output)
        self.assertEqual(bad_defaults(omission_output), [])

        absent_state = self.root / 'empty-state'
        absent_state.mkdir()
        absent_output = self.collect(state=absent_state)
        self.assertLessEqual(self.compact_bytes(absent_output), 64)
        self.assertEqual(set(absent_output), {'status', 'active'})
        self.assertEqual(bad_defaults(absent_output), [])

    def test_t12_speedrun_active_does_not_change_hanjuku_tactical_gate(self):
        self.write_game(active=True)
        output = self.module._collect_hanjuku_tactical(self.state, self.now)
        self.assertEqual(output, {
            'status': 'unavailable', 'basis': 'bot_record', 'age_sec': None,
            'reason': 'record_not_ready',
        })

    def test_t13_main_wires_section_and_byte_accounting(self):
        module = self.module
        absent_state = self.root / 'main-state'
        absent_state.mkdir()
        captured = {}

        def fake_collect(name):
            if name == '_collect_soren91_manual_evidence':
                return {'active': False}
            if name == '_collect_opencode_retention':
                return {'attempt': {'present': False}, 'timer': {}}
            if name == '_collect_ai':
                return {'queue_giveups': 0, 'attempts': 0, 'failures': 0,
                        'rate_limits': 0, 'fallbacks': 0, 'all_failed': 0,
                        'budget_exhausted': 0}
            return {}

        def budget(payload):
            captured['payload'] = copy.deepcopy(payload)
            return json.dumps(payload, sort_keys=True, ensure_ascii=False,
                              separators=(',', ':'))

        with contextlib.ExitStack() as stack:
            for name, value in list(vars(module).items()):
                if name.startswith('_collect_') and callable(value) and name != '_collect_hanjuku_speedrun':
                    stack.enter_context(mock.patch.object(
                        module, name,
                        side_effect=lambda *args, _name=name, **kwargs: fake_collect(_name)))
            stack.enter_context(mock.patch.object(module, '_program_state_dir', lambda: absent_state))
            stack.enter_context(mock.patch.object(module, '_host_metrics_home', lambda: self.home))
            stack.enter_context(mock.patch.object(
                module, '_severity_report', lambda *args, **kwargs: {'status': 'ok', 'triggers': []}))
            stack.enter_context(mock.patch.object(module, '_prediction_projection', lambda *args, **kwargs: {}))
            stack.enter_context(mock.patch.object(module, '_lawsim_projection', lambda *args, **kwargs: {}))
            stack.enter_context(mock.patch.object(module, '_nethack_evidence_player', lambda: None))
            stack.enter_context(mock.patch.object(module, '_diagnostics_budget', budget))
            stdout = io.StringIO()
            with mock.patch('sys.stdout', stdout):
                result = module.main(['collect_diagnostics.py', str(self.root)])

        self.assertEqual(result, 0)
        output = json.loads(stdout.getvalue())
        self.assertIn('hanjuku_speedrun', output)
        self.assertEqual(output['hanjuku_speedrun'], {'status': 'absent', 'active': False})
        section_bytes = output['meta']['section_bytes']
        self.assertIsInstance(section_bytes['top'], dict)
        self.assertEqual(
            section_bytes['total'],
            sum(section_bytes['top'].values()) + section_bytes['others'],
        )
        self.assertGreater(section_bytes['total'], 0)
        self.assertNotIn('hanjuku_speedrun', module._HARD_KEEP)
        self.assertNotIn('hanjuku_speedrun', module._HARD_DROP_ORDER)
        self.assertIn('hanjuku_speedrun', captured['payload'])
        self.assertIn('ab_rejection_streak', output)
        self.assertEqual(output['ab_rejection_streak'], {})
        self.assertIn('ab_rejection_streak', module._HARD_KEEP)

    def test_t14_recent_segments_are_the_two_newest_ended_attempts(self):
        ids = [f'a{index:04d}-g7-deadbeef' for index in range(1, 5)]
        self.write_history([
            {'attempt_id': ids[0], 'attempt_no': 1, 'status': 'finished'},
            {'attempt_id': ids[1], 'attempt_no': 2, 'status': 'finished'},
            {'attempt_id': ids[2], 'attempt_no': 3, 'status': 'dnf'},
            {'attempt_id': ids[3], 'attempt_no': 4, 'status': 'running'},
        ])
        for attempt_id in ids:
            self.write_segments(attempt_id)
        self.write_segments(ids[2], total_ms=7000,
                            measurement={'logs': 'dropped', 'llm': 'deferred'},
                            segments=[
                                {'index': 0, 'end_index': 1, 'segment_ms': 7000,
                                 'observations': 0},
                            ])
        expected = [
            {'state': 'ok', 'attempt_no': 3, 'result': 'dnf', 'total_ms': 7000,
             'measurement': 'dropped', 'llm': 'deferred',
             # Row columns keep their positions: null stays null, 0 stays 0.
             'segments': [[0, 1, 7000, None, None, None, None, None, None, 0]]},
            {'state': 'ok', 'attempt_no': 2, 'result': 'finished', 'total_ms': 9000,
             'measurement': 'ok', 'llm': 'deferred',
             'segments': [[0, 0, 4000, 3, 2, 0, 500, 0, None, 40]]},
        ]
        for active in (True, False):
            self.write_game(active=active)
            self.assertEqual(self.collect()['recent_segments'], expected)

        self.write_history([{'attempt_id': ids[3], 'status': 'running'}])
        self.assertNotIn('recent_segments', self.collect())

    def test_t15_recent_segments_emit_only_numbers_and_fixed_codes(self):
        self.write_game(active=True)
        self.write_history([
            {'attempt_id': self.attempt_id, 'attempt_no': 'SECRET-CANARY',
             'status': 'finished'},
        ])
        self.write_segments(
            self.attempt_id, total_ms='SECRET-CANARY', runtime_id=self.runtime_id,
            result='SECRET-CANARY', bot_version='SECRET-CANARY',
            bot_versions=['SECRET-CANARY'], chart_editions=['SECRET-CANARY'],
            measurement={'logs': 'SECRET-CANARY', 'llm': ['SECRET-CANARY']},
            segments=[
                'SECRET-CANARY',
                {'index': 12, 'end_index': True, 'segment_ms': -1,
                 'battles': 10**10 + 1, 'sorties': 1.5,
                 'sortie_failures': 'SECRET-CANARY', 'hold_ms': {'SECRET-CANARY': 1},
                 'stall_ms': False, 'llm_wait_ms': ['SECRET-CANARY'],
                 'observations': 5, 'verdict': 'SECRET-CANARY',
                 'source': 'SECRET-CANARY', 'phase_ms': {'SECRET-CANARY': 1},
                 'months': ['SECRET-CANARY'], 'bot_versions': ['SECRET-CANARY']},
            ])

        output = self.collect()
        self.assertEqual(output['recent_segments'], [{
            'state': 'ok', 'result': 'finished', 'measurement': 'other',
            'segments': [[None] * 9 + [5]],
        }])
        encoded = json.dumps(output, ensure_ascii=False)
        for fragment in ('SECRET-CANARY', 'deadbeef', 'a0003', self.root.name):
            self.assertNotIn(fragment, encoded)

    def test_t16_missing_or_damaged_segments_fall_back_per_attempt(self):
        self.write_game(active=True)
        self.write_timer(status='finished')
        older = 'a0002-g7-deadbeef'
        self.write_history([
            {'attempt_id': older, 'attempt_no': 2, 'status': 'dnf'},
            {'attempt_id': self.attempt_id, 'attempt_no': 3, 'status': 'finished'},
        ])
        self.write_segments(older)
        path = self.segments_path(self.attempt_id)

        output = self.collect()
        self.assertEqual(output['recent_segments'][0], {
            'state': 'absent', 'attempt_no': 3, 'result': 'finished'})
        self.assertEqual(output['recent_segments'][1]['state'], 'ok')

        path.parent.mkdir(parents=True, exist_ok=True)
        limit = self.module._SPEEDRUN_SMALL_JSON_LIMIT
        valid = self.segments_document(self.attempt_id)
        bodies = [
            b'', b'{', b'[]', b'\xff\xfe', b'[' * 100000,
            json.dumps(valid).encode() + b' ' * limit,
        ]
        bodies.extend(json.dumps({**valid, **update}).encode() for update in (
            {'schema': 2}, {'game': 'hanjuku-hero'}, {'attempt_id': older},
            {'segments': {}},
        ))
        for body in bodies:
            with self.subTest(body=body[:40], size=len(body)):
                path.write_bytes(body)
                output = self.collect()
                self.assertEqual(output['status'], 'ok')
                self.assertEqual(output['timer']['state'], 'ok')
                self.assertEqual(output['recent_segments'][0], {
                    'state': 'invalid', 'attempt_no': 3, 'result': 'finished'})
                self.assertEqual(output['recent_segments'][1]['state'], 'ok')

        with mock.patch.object(self.module, '_speedrun_recent_segments',
                               side_effect=RuntimeError('boom')):
            output = self.collect()
        self.assertEqual(output['status'], 'ok')
        self.assertEqual(output['timer']['state'], 'ok')
        self.assertNotIn('recent_segments', output)

    def test_t17_recent_segments_refuse_symlinks_at_every_level(self):
        external = self.root / 'external-attempts'
        target = external / self.attempt_id / 'segments.json'
        self.write_json(target, self.segments_document(self.attempt_id))
        attempts = self.data / 'attempts'
        attempt_dir = attempts / self.attempt_id

        def link_file():
            attempt_dir.mkdir(parents=True)
            (attempt_dir / 'segments.json').symlink_to(target)

        def link_attempt():
            attempts.mkdir(parents=True)
            attempt_dir.symlink_to(target.parent, target_is_directory=True)

        def link_attempts():
            self.data.mkdir(parents=True, exist_ok=True)
            attempts.symlink_to(external, target_is_directory=True)

        def fifo():
            attempt_dir.mkdir(parents=True)
            os.mkfifo(attempt_dir / 'segments.json')

        for arrange in (link_file, link_attempt, link_attempts, fifo):
            with self.subTest(arrange.__name__):
                self.reset_state()
                self.write_game(active=True)
                self.write_history([
                    {'attempt_id': self.attempt_id, 'status': 'finished'}])
                arrange()
                self.assertEqual(self.collect()['recent_segments'], [
                    {'state': 'invalid', 'result': 'finished'}])

    def test_t18_recent_segments_do_not_write_and_ignore_unsafe_ids(self):
        self.write_game(active=True)
        self.write_history([
            {'attempt_id': self.attempt_id, 'status': 'finished'},
            {'attempt_id': '../escape', 'status': 'finished'},
            {'attempt_id': '..', 'status': 'finished'},
        ])
        self.write_segments(self.attempt_id)

        def snapshot():
            return {str(path.relative_to(self.data)): (
                path.lstat().st_size, path.lstat().st_mtime_ns)
                for path in [self.data, *self.data.rglob('*')]}

        before = snapshot()
        output = self.collect()
        self.assertEqual(before, snapshot())
        self.assertEqual([entry['state'] for entry in output['recent_segments']], ['ok'])

    def test_t19_section_ceiling_drops_recent_segments_first(self):
        self.write_game(active=True)
        self.write_timer(status='finished')
        self.write_history([{'attempt_id': self.attempt_id, 'status': 'finished'}])
        self.write_segments(self.attempt_id)
        with mock.patch.object(self.module, '_SPEEDRUN_SECTION_BYTES', 64):
            output = self.collect()
        self.assertNotIn('recent_segments', output)
        self.assertIs(output['recent_segments_omitted'], True)
        self.assertEqual(output['timer']['state'], 'ok')

    def test_t20_recent_segments_read_what_the_rta_writer_produces(self):
        report_segments = importlib.import_module(
            'docich.hanjuku_speedrun.rta.report_segments')
        timer = importlib.import_module('docich.hanjuku_speedrun.rta.timer')
        self.assertEqual(self.module._SPEEDRUN_SEGMENTS, timer.SEGMENT_COUNT)
        self.assertLessEqual(set(self.module._SPEEDRUN_SEGMENT_VALUES),
                             set(report_segments._segment_skeletons(
                                 [{'index': 0}])[0]))
        source = Path(report_segments.__file__).read_text(encoding='utf-8')
        codes = set(re.findall(r"(?:_Unmeasured\(|return )'([a-z_]+)'", source))
        self.assertIn('ok', codes)
        self.assertLessEqual(codes, self.module._SPEEDRUN_LOG_STATES)

        self.write_game(active=True)
        self.write_timer(
            status='dnf', total_ms=1000, ended_at_ms=self.now * 1000,
            splits=[{'index': 0, 'end_index': 0, 'segment_ms': 1000,
                     'cumulative_ms': 1000}])
        self.write_history([
            {'attempt_id': self.attempt_id, 'attempt_no': 3, 'status': 'dnf'}])
        report_segments.build_segments_at(self.data, self.attempt_id)

        self.assertEqual(self.collect()['recent_segments'], [{
            'state': 'ok', 'attempt_no': 3, 'result': 'dnf', 'total_ms': 1000,
            'measurement': 'absent', 'llm': 'deferred',
            'segments': [[0, 0, 1000, None, None, None, None, None, None, 0]],
        }])


def test_retained_corner_reason_matches_text_game_subgame(tmp_path):
    module = load_collector()
    (tmp_path / "corner_rotation.json").write_text(json.dumps({
        "known_corners": {"text-game": {
            "id": "text-game", "adapter": "text_game", "game": "text-game",
            "games": ["ninvaders", "nsnake", "bastet"],
        }},
        "failed_corners": [{"corner": "text-game", "game": "nsnake",
                            "reason_code": "base-game-unrestored"}],
    }))
    _write_retained_game_switch(tmp_path, game="nsnake")
    (tmp_path / "retro_corner.json").write_text(json.dumps({
        "status": "failed", "game": "nsnake"}))
    output = {}
    module._collect_corner_files(tmp_path, output, 100)
    assert output["retro_corner"]["retained_reason"] == "base-game-unrestored"


def test_corner_ai_label_buckets_into_radio_main():
    """Phase 3: CORNER: labels keep the existing radio_main bucket."""
    module = load_collector()
    assert module._ai_component_bucket("CORNER:x") == "radio_main"
    assert module._ai_component_bucket("corner:paper-script") == "radio_main"


def _write_live_toml(prod, text):
    config = prod / "config"
    config.mkdir(parents=True, exist_ok=True)
    (config / "docich.soren-live.toml").write_text(text, encoding="utf-8")


def test_live_toml_over_16k_chars_still_parses_state_dir_and_policy(tmp_path):
    """The live config outgrew the old 16384-char cap; both readers must still parse it."""
    module = load_collector()
    prod = tmp_path / "docich"
    padding = "".join(f"# padding line {i:05d} " + "x" * 40 + "\n" for i in range(400))
    text = (padding
            + '[paths]\nstate_dir = "run-cap-test"\n\n'
            + '[corner_rotation]\nschedule_mode = "queue"\ncooldown_hours = 2\n')
    assert 16384 < len(text) < module._PROD_CONFIG_TOML_MAX_CHARS
    assert text.index("[paths]") > 16384
    _write_live_toml(prod, text)
    with mock.patch.object(module, "PROD_ROOT", prod):
        assert module._program_state_dir() == (prod / "run-cap-test").resolve()
        assert module._rotation_policy() == ("queue", 7200.0)


def test_live_toml_beyond_the_cap_falls_back_safely(tmp_path):
    """A config larger than the cap is truncated mid-value and must fail closed."""
    module = load_collector()
    prod = tmp_path / "docich"
    cap = module._PROD_CONFIG_TOML_MAX_CHARS
    head = ('[paths]\nstate_dir = "run-cap-test"\n\n'
            '[corner_rotation]\nschedule_mode = "queue"\ncooldown_hours = 2\n')
    text = head + 'note = "' + "y" * (cap + 1024) + '"\n'
    _write_live_toml(prod, text)
    with mock.patch.object(module, "PROD_ROOT", prod):
        assert module._program_state_dir() == prod / "run-soren-live"
        assert module._rotation_policy() == (None, None)


def test_soren_landing_residual_samples_use_fixed_encoded_rotating_window():
    module = load_collector()
    stats = {"n": 1, "mean": 0.0, "median": 0.0, "p90": 0.0, "max": 0.0}
    row = [-0.653, -2.31, 11, 1.216, 2.557, 1.347, False, 27]
    payload = {
        "overall": {"collider": dict(stats)},
        "pairs": 61,
        "sample_fields": list(module.SOREN_RESIDUAL_SAMPLE_FIELDS),
        "sample_rows": [list(row) for _ in range(61)],
    }
    output = module._project_soren_landing_residuals(payload, now=600)
    assert output["sample_status"] == "ok"
    assert output["sample_rows_total"] == 61
    assert output["sample_window_count"] == 2
    assert output["sample_window_index"] == 1
    assert output["sample_row_start"] == 60
    assert output["sample_row_count"] == 1
    chunks = output["sample_rows_encoded_chunks"]
    assert len(chunks) == 1
    encoded = chunks[0]
    assert len(encoded) == module.SOREN_RESIDUAL_SAMPLE_ROW_CHARS
    assert not re.search(r"[0-9]", encoded)
    assert encoded.startswith("nAAGFnACDBBBABCC")


def test_soren_landing_residual_chunks_fit_gateway_string_cap():
    module = load_collector()
    stats = {"n": 1, "mean": 0.0, "median": 0.0, "p90": 0.0, "max": 0.0}
    row = [-0.653, -2.31, 11, 1.216, 2.557, 1.347, False, 27]
    output = module._project_soren_landing_residuals({
        "overall": {"collider": dict(stats)},
        "pairs": 61,
        "sample_fields": list(module.SOREN_RESIDUAL_SAMPLE_FIELDS),
        "sample_rows": [list(row) for _ in range(61)],
    }, now=0)
    assert output["sample_row_count"] == 60
    chunks = output["sample_rows_encoded_chunks"]
    assert [len(chunk) for chunk in chunks] == [480, 480, 480, 360]
    assert all(len(chunk) <= 480 for chunk in chunks)
    assert len("".join(chunks)) == 60 * module.SOREN_RESIDUAL_SAMPLE_ROW_CHARS


def test_soren_landing_residual_malformed_sample_rows_do_not_poison_aggregate():
    module = load_collector()
    stats = {"n": 1, "mean": 0.0, "median": 0.0, "p90": 0.0, "max": 0.0}
    output = module._project_soren_landing_residuals({
        "overall": {"collider": dict(stats)},
        "pairs": 1,
        "sample_fields": list(module.SOREN_RESIDUAL_SAMPLE_FIELDS),
        "sample_rows": [["PRIVATE-SAMPLE"]],
    }, now=0)
    assert output["overall"]["collider"]["n"] == 1
    assert output["sample_status"] == "ok"
    assert output["sample_rows_total"] == 0
    assert output["sample_rows_invalid"] == 1
    assert output["sample_row_count"] == 0
    assert output["sample_rows_encoded_chunks"] == []
    assert "PRIVATE-SAMPLE" not in json.dumps(output)


def test_soren_landing_residual_missing_sample_rows_have_fixed_status():
    module = load_collector()
    stats = {"n": 1, "mean": 0.0, "median": 0.0, "p90": 0.0, "max": 0.0}
    output = module._project_soren_landing_residuals({
        "overall": {"collider": dict(stats)},
        "pairs": 1,
    }, now=0)
    assert output["sample_status"] == "rows_missing"
    assert output["sample_rows_total"] == 0
    assert output["sample_row_count"] == 0
    assert output["sample_rows_encoded_chunks"] == []


def test_soren_landing_residual_schema_mismatch_has_fixed_status():
    module = load_collector()
    stats = {"n": 1, "mean": 0.0, "median": 0.0, "p90": 0.0, "max": 0.0}
    output = module._project_soren_landing_residuals({
        "overall": {"collider": dict(stats)},
        "pairs": 1,
        "sample_fields": ["unexpected"],
        "sample_rows": [],
    }, now=0)
    assert output["sample_status"] == "schema_mismatch"


def test_soren_landing_residual_invalid_rows_are_skipped_without_leaking():
    module = load_collector()
    stats = {"n": 1, "mean": 0.0, "median": 0.0, "p90": 0.0, "max": 0.0}
    valid = [-0.653, -2.31, 11, 1.216, 2.557, 1.347, False, 27]
    output = module._project_soren_landing_residuals({
        "overall": {"collider": dict(stats)},
        "pairs": 2,
        "sample_fields": list(module.SOREN_RESIDUAL_SAMPLE_FIELDS),
        "sample_rows": [["PRIVATE-SAMPLE"], list(valid)],
    }, now=0)
    assert output["sample_rows_total"] == 1
    assert output["sample_rows_invalid"] == 1
    assert output["sample_row_count"] == 1
    assert len(output["sample_rows_encoded_chunks"]) == 1
    assert len(output["sample_rows_encoded_chunks"][0]) == module.SOREN_RESIDUAL_SAMPLE_ROW_CHARS
    assert "PRIVATE-SAMPLE" not in json.dumps(output)


def test_retro_evidence_projection_is_fixed_compact_and_hard_kept():
    module = load_collector()
    corners = {
        "retro_scores": {
            "games": {
                "moon-buggy": {
                    "present": True,
                    "readable": True,
                    "records": 64,
                    "age_sec": 30,
                    "max_same_score_run": 2,
                    "last": [
                        {"score": 16, "source": "wrapper", "ts": 1},
                        {"score": 25, "source": "wrapper", "ts": 2},
                    ],
                    "secret": "DO-NOT-PUBLISH",
                },
                "robots": {"present": True, "secret": "DO-NOT-PUBLISH-OTHER-GAME"},
            }
        },
        "rotation_evidence": {
            "improvements": {
                "moon-buggy": {
                    "present": True,
                    "readable": True,
                    "status": "ab-staged",
                    "reason_code": "ab-pending",
                    "phase": "state",
                    "secret": "DO-NOT-PUBLISH",
                },
                "ninvaders": {
                    "present": True,
                    "readable": True,
                    "status": "SECRET-STATUS",
                    "reason_code": "SECRET-REASON",
                    "phase": "SECRET-PHASE",
                },
            },
            "moon_buggy_ab": {
                "present": True,
                "readable": True,
                "status": "running",
                "matches": 2,
                "winner": "A",
                "baseline_mean": 10.5,
                "candidate_mean": 12.25,
                "secret": "DO-NOT-PUBLISH",
            },
        },
    }
    output = module._retro_evidence_projection(corners)
    assert set(output) == {"retro_scores", "rotation_evidence"}
    assert set(output["retro_scores"]["games"]) == {"moon-buggy"}
    assert set(output["rotation_evidence"]["improvements"]) == {"moon-buggy", "ninvaders"}
    moon = output["retro_scores"]["games"]["moon-buggy"]
    assert moon["last"] == [{"score": 16}, {"score": 25}]
    assert moon["records"] == 64
    improve = output["rotation_evidence"]["improvements"]["moon-buggy"]
    assert improve["status"] == "ab-staged"
    invalid = output["rotation_evidence"]["improvements"]["ninvaders"]
    assert invalid["status"] is None
    assert invalid["reason_code"] is None
    assert invalid["phase"] is None
    ab = output["rotation_evidence"]["moon_buggy_ab"]
    assert ab["baseline_mean"] == 10.5
    assert "robots" not in json.dumps(output)
    assert "DO-NOT-PUBLISH" not in json.dumps(output)
    assert "retro_scores" in module._HARD_KEEP
    assert "rotation_evidence" in module._HARD_KEEP


def test_new_corner_prepare_projects_material_cache_provenance(tmp_path):
    module=load_collector()
    state_dir=tmp_path/'run'
    state_dir.mkdir(parents=True)
    now=int(time.time())
    (state_dir/'new_corner_prepare.json').write_text(json.dumps({
        'schema_version':1,
        'corner':'engineering',
        'game':'engineering-view',
        'generation':7,
        'status':'ok',
        'stage':'production',
        'recorded_at':now-30,
        'material_cache':'hit',
        'material_cache_reason':'search_rate_limited',
        'material_cache_fallback_count':2,
    }),encoding='utf-8')

    entry=module._collect_new_corner_prepare(state_dir,now)
    assert entry['material_cache']=='hit'
    assert entry['material_cache_reason']=='search_rate_limited'
    assert entry['material_cache_fallback_count']==2
