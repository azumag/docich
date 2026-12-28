"""Legacy ai_stats compatibility projection for native dispatch."""

from __future__ import annotations

import json
import time
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.llm.contracts import AgentSpec, DispatchRequest, ProviderResult  # noqa: E402
from docich.llm.dispatch import Dispatcher  # noqa: E402


def _env(tmp_path: Path) -> dict[str, str]:
    return {
        "DOCICH_LLM_STATE_DIR": str(tmp_path / "llm-state"),
        "DOCICH_LLM_STATS_DIR": str(tmp_path / "native-stats"),
        "DOCICH_LLM_LEGACY_STATS_DIR": str(tmp_path / "ai_stats"),
        # The migrated shell callers still own their legacy CLI fallback, so
        # the native chain-final failure must not look like a terminal outage.
        "DOCICH_LLM_LEGACY_ALL_FAILED": "0",
        "AI_BACKOFF_DIR": str(tmp_path / "backoff"),
        "AI_FAIL_STREAK_DIR": str(tmp_path / "streak"),
        "AI_GENERATION_QUEUE_ENABLED": "0",
        "OPENCODE_RUN_LOCK_ENABLED": "0",
    }


def _rows(directory: Path) -> list[dict]:
    target = directory / f"{time.strftime('%Y%m%d')}.jsonl"
    if not target.exists():
        return []
    return [json.loads(line) for line in target.read_text(encoding="utf-8").splitlines()]


def _spec(name: str) -> AgentSpec:
    provider, model = name.split(":", 1)
    return AgentSpec(name, provider, model)


def test_validation_fallback_projects_legacy_chain_rows(tmp_path):
    first = _spec("opencode:first")
    second = _spec("amd:second")
    replies = iter([
        ProviderResult(0, output="bad candidate"),
        ProviderResult(0, output="good candidate"),
    ])
    dispatcher = Dispatcher(env=_env(tmp_path), provider_caller=lambda *args: next(replies))

    result = dispatcher.dispatch(DispatchRequest(
        "COMMENT", "synthetic prompt", (first, second),
        validator=lambda output: output == "good candidate"))

    assert result.returncode == 0
    rows = _rows(tmp_path / "ai_stats")
    assert [(row["event"], row["agent"]) for row in rows] == [
        ("attempt", "opencode:first"),
        ("fail", "opencode:first"),
        ("attempt", "amd:second"),
        ("ok", "amd:second"),
        ("winner", "amd:second"),
    ]
    assert rows[1]["rc"] == "0"
    assert rows[1]["error"] == "validator_rejected"
    assert rows[3]["rc"] == "0"
    assert rows[4]["rc"] == "0"
    text = (tmp_path / "ai_stats" / f"{time.strftime('%Y%m%d')}.jsonl").read_text(encoding="utf-8")
    assert "synthetic prompt" not in text
    assert "bad candidate" not in text
    assert "good candidate" not in text
    native_events = [row["event"] for row in _rows(tmp_path / "native-stats")]
    assert native_events == ["attempt", "failure", "attempt", "success"]


def test_factcheck_style_lane_can_defer_winner_to_outer_acceptance(tmp_path):
    env = _env(tmp_path)
    env["DOCICH_LLM_LEGACY_WINNER"] = "0"
    spec = _spec("opencode:only")
    result = Dispatcher(env=env, provider_caller=lambda *args: ProviderResult(0, output="candidate")).dispatch(
        DispatchRequest("RADIO:weather:factcheck", "synthetic", (spec,)))

    assert result.returncode == 0
    rows = _rows(tmp_path / "ai_stats")
    assert [(row["event"], row["agent"]) for row in rows] == [
        ("attempt", "opencode:only"),
        ("ok", "opencode:only"),
    ]


def test_rate_limit_failure_projects_fail_without_premature_terminal_event(tmp_path):
    spec = _spec("opencode:only")
    dispatcher = Dispatcher(
        env=_env(tmp_path),
        provider_caller=lambda *args: ProviderResult(79, failure_kind="rate_limit"),
    )

    result = dispatcher.dispatch(DispatchRequest(
        "COMMENT", "prompt with synthetic-secret-looking-material", (spec,)))

    assert result.returncode == 1
    assert result.failure_kind == "rate_limit"
    rows = _rows(tmp_path / "ai_stats")
    assert [(row["event"], row["agent"]) for row in rows] == [
        ("attempt", "opencode:only"),
        ("fail", "opencode:only"),
    ]
    assert rows[1]["rc"] == "79"
    assert rows[1]["error"] == "rate_limit"
    text = (tmp_path / "ai_stats" / f"{time.strftime('%Y%m%d')}.jsonl").read_text(encoding="utf-8")
    assert "synthetic-secret-looking-material" not in text


def test_terminal_direct_chain_can_project_all_failed_when_fallback_is_disabled(tmp_path):
    env = _env(tmp_path)
    env["DOCICH_LLM_LEGACY_ALL_FAILED"] = "1"
    spec = _spec("opencode:only")
    dispatcher = Dispatcher(
        env=env,
        provider_caller=lambda *args: ProviderResult(1, failure_kind="provider_failed"),
    )

    result = dispatcher.dispatch(DispatchRequest("COMMENT", "synthetic", (spec,)))

    assert result.returncode == 1
    rows = _rows(tmp_path / "ai_stats")
    assert [(row["event"], row["agent"]) for row in rows] == [
        ("attempt", "opencode:only"),
        ("fail", "opencode:only"),
        ("all_failed", ""),
    ]
    assert rows[2]["resolved_model"] == "opencode/only"


def test_gate_giveup_projects_legacy_gate_event(tmp_path, monkeypatch):
    spec = _spec("opencode:only")
    monkeypatch.setattr("docich.llm.dispatch._radio_improve_gate", lambda *args: False)
    dispatcher = Dispatcher(env=_env(tmp_path), provider_caller=lambda *args: ProviderResult(0, output="x"))

    result = dispatcher.dispatch(DispatchRequest("RADIO:theme", "synthetic", (spec,)))

    assert result.returncode == 91
    rows = _rows(tmp_path / "ai_stats")
    assert [(row["event"], row["agent"]) for row in rows] == [("gate_giveup", "opencode:only")]
    assert rows[0]["resolved_model"] == "opencode/only"


def test_queue_giveup_projects_legacy_queue_event(tmp_path):
    spec = _spec("opencode:only")
    dispatcher = Dispatcher(
        env=_env(tmp_path),
        provider_caller=lambda *args: ProviderResult(92, failure_kind="queue_giveup"),
    )

    result = dispatcher.dispatch(DispatchRequest("COMMENT", "synthetic", (spec,)))

    assert result.returncode == 92
    rows = _rows(tmp_path / "ai_stats")
    assert [(row["event"], row["agent"]) for row in rows] == [
        ("attempt", "opencode:only"),
        ("queue_giveup", "opencode:only"),
    ]


def test_projection_is_opt_in(tmp_path):
    env = _env(tmp_path)
    legacy = Path(env.pop("DOCICH_LLM_LEGACY_STATS_DIR"))
    spec = _spec("opencode:only")
    result = Dispatcher(env=env, provider_caller=lambda *args: ProviderResult(0, output="x")).dispatch(
        DispatchRequest("COMMENT", "synthetic", (spec,)))

    assert result.returncode == 0
    assert not legacy.exists()
    assert [row["event"] for row in _rows(Path(env["DOCICH_LLM_STATS_DIR"]))] == ["attempt", "success"]


def test_direct_provider_failure_detail_is_native_only(tmp_path):
    env = _env(tmp_path)
    spec = AgentSpec("amd-api:DeepSeek-V4.1-Flash", "amd-api", "DeepSeek-V4.1-Flash")
    dispatcher = Dispatcher(
        env=env,
        provider_caller=lambda *args: ProviderResult(
            1, failure_kind="provider_failed", detail="direct_timeout"),
    )

    result = dispatcher.dispatch(DispatchRequest("COMMENT", "synthetic", (spec,)))

    assert result.returncode == 1
    native = _rows(tmp_path / "native-stats")
    failure = next(row for row in native
                   if row["event"] == "failure" and row["agent"] == spec.raw)
    assert failure["failure_kind"] == "provider_failed"
    assert failure["detail"] == "direct_timeout"
    legacy = _rows(tmp_path / "ai_stats")
    assert legacy and all("detail" not in row for row in legacy)
    legacy_text = (tmp_path / "ai_stats" / f"{time.strftime('%Y%m%d')}.jsonl").read_text(
        encoding="utf-8")
    assert "direct_timeout" not in legacy_text


def test_non_direct_provider_failure_detail_is_not_recorded(tmp_path):
    env = _env(tmp_path)
    spec = _spec("opencode:only")
    dispatcher = Dispatcher(
        env=env,
        provider_caller=lambda *args: ProviderResult(
            1, failure_kind="provider_failed", detail="direct_timeout"),
    )

    result = dispatcher.dispatch(DispatchRequest("COMMENT", "synthetic", (spec,)))

    assert result.returncode == 1
    native = _rows(tmp_path / "native-stats")
    failure = next(row for row in native
                   if row["event"] == "failure" and row["agent"] == spec.raw)
    assert "detail" not in failure


def test_scoped_failure_backoff_skip_does_not_emit_new_all_failed(tmp_path):
    env = _env(tmp_path)
    env["DOCICH_LLM_LEGACY_ALL_FAILED"] = "1"
    spec = _spec("opencode:only")
    failing = lambda *args: ProviderResult(1, failure_kind="provider_failed")

    first = Dispatcher(env=env, provider_caller=failing).dispatch(
        DispatchRequest("RADIO:theme", "synthetic", (spec,)))
    assert first.returncode == 1
    rows_before = _rows(tmp_path / "ai_stats")
    assert rows_before

    calls = []
    skipped = Dispatcher(
        env=env,
        provider_caller=lambda *args: calls.append(1) or ProviderResult(0, output="ok"),
    ).dispatch(DispatchRequest("RADIO:news", "synthetic", (spec,)))
    assert skipped.returncode == 1
    assert (skipped.attempted, skipped.skipped, skipped.detail) == (0, 1, "failure_backoff")
    assert calls == []
    assert _rows(tmp_path / "ai_stats") == rows_before


def test_validator_failure_detail_is_fixed_in_legacy_stats_and_skips_backoff(tmp_path):
    env = _env(tmp_path)
    spec = _spec("opencode:only")

    class Validator:
        def evaluate(self, output):
            assert output == "PRIVATE_CANDIDATE"
            return False, "validator_invalid_comment_talk"

        def __call__(self, output):
            return self.evaluate(output)[0]

    dispatcher = Dispatcher(
        env=env,
        provider_caller=lambda *args: ProviderResult(0, output="PRIVATE_CANDIDATE"),
    )

    result = dispatcher.dispatch(DispatchRequest(
        "COMMENT", "synthetic", (spec,), validator=Validator()))

    assert result.returncode == 1
    native = _rows(tmp_path / "native-stats")
    failure = next(row for row in native
                   if row["event"] == "failure" and row["agent"] == spec.raw)
    assert failure["failure_kind"] == "validator_failed"
    assert failure["rc"] == 0
    assert failure["detail"] == "validator_invalid_comment_talk"
    legacy = _rows(tmp_path / "ai_stats")
    assert legacy and all("detail" not in row for row in legacy)
    legacy_text = (tmp_path / "ai_stats" / f"{time.strftime('%Y%m%d')}.jsonl").read_text(
        encoding="utf-8")
    assert "validator_invalid_comment_talk" in legacy_text
    legacy_failure = next(row for row in legacy if row["event"] == "fail")
    assert legacy_failure["error"] == "validator_invalid_comment_talk"
    native_text = (tmp_path / "native-stats" / f"{time.strftime('%Y%m%d')}.jsonl").read_text(
        encoding="utf-8")
    assert "PRIVATE_CANDIDATE" not in legacy_text
    assert "PRIVATE_CANDIDATE" not in native_text
    assert not (tmp_path / "backoff").exists()
    assert not (tmp_path / "streak").exists()


def test_validate_output_reasons_and_legacy_callable_compatibility(tmp_path):
    from docich.llm.dispatch import _validate_output

    class Evaluator:
        def __init__(self, result=None, error=None):
            self.result = result
            self.error = error

        def evaluate(self, output):
            if self.error is not None:
                raise self.error
            return self.result

    assert _validate_output(Evaluator((True, "")), "x") == (True, "")
    assert _validate_output(Evaluator((False, "validator_timeout")), "x") == (
        False, "validator_timeout")
    assert _validate_output(Evaluator((False, "unknown_reason")), "x") == (
        False, "validator_rejected")
    assert _validate_output(Evaluator(("yes", "")), "x") == (False, "validator_exception")
    assert _validate_output(Evaluator(error=RuntimeError("PRIVATE")), "x") == (
        False, "validator_exception")
    assert _validate_output(lambda output: output == "good", "good") == (True, "")
    assert _validate_output(lambda output: False, "good") == (False, "validator_rejected")
    assert _validate_output(lambda output: 1 / 0, "good") == (False, "validator_exception")


def test_unknown_native_detail_is_dropped(tmp_path):
    from docich.llm.telemetry import record

    record(
        tmp_path / "native-stats",
        event="failure",
        label="COMMENT",
        spec=_spec("opencode:only"),
        returncode=1,
        failure_kind="provider_failed",
        detail="PRIVATE_DETAIL",
    )
    rows = _rows(tmp_path / "native-stats")
    assert rows and "detail" not in rows[0]
