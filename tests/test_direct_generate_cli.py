import os
from pathlib import Path
import stat
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import direct_generate_cli  # noqa: E402
from docich.llm.contracts import ProviderResult  # noqa: E402


ROOT = Path(__file__).resolve().parents[1]
LIVE_CONFIG = ROOT / "config" / "docich.soren-live.toml"
DIRECT_DEFAULT = (
    "amd-api:DeepSeek-V4.1-Flash,"
    "opencode-go-api:beam-contributor,"
    "opencode-go-api:muse-ember-1.1,"
    "cloudflare-api:meta/muse-ember-1.1,"
    "opencode-go-api:deepseek-v4.1-flash"
)


def _prompt(tmp_path):
    path = tmp_path / "prompt.txt"
    path.write_text("offline test prompt\n", encoding="utf-8")
    return path


def _llm_env(monkeypatch, tmp_path):
    monkeypatch.setenv("DOCICH_ALLOW_REAL_AI", "1")
    monkeypatch.setenv("DOCICH_LLM_STATE_DIR", str(tmp_path / "llm-state"))
    monkeypatch.setenv("AI_BACKOFF_DIR", str(tmp_path / "backoff"))
    monkeypatch.setenv("AI_FAIL_STREAK_DIR", str(tmp_path / "streak"))
    monkeypatch.setenv("DOCICH_LLM_STATS_DIR", str(tmp_path / "stats"))
    monkeypatch.setenv("AI_GENERATION_QUEUE_ENABLED", "0")
    monkeypatch.setenv("PEAK_HOURS_AGENT_SWAP_ENABLED", "0")


def test_direct_default_resolves_to_live_three_stage_direct_http_chain():
    assert direct_generate_cli.resolve_agents("@direct_default", LIVE_CONFIG) == DIRECT_DEFAULT


def test_unknown_chain_reference_fails_closed(capsys, tmp_path):
    prompt = _prompt(tmp_path)
    rc = direct_generate_cli.main([
        "--label", "RADIO:theme",
        "--prompt-file", str(prompt),
        "--agents", "@unknown_chain",
        "--config", str(LIVE_CONFIG),
    ])
    captured = capsys.readouterr()
    assert rc != 0
    assert captured.out == ""
    assert "chain preset" in captured.err


def test_validator_rejection_falls_back_and_stdout_is_only_selected_text(
        monkeypatch, capsys, tmp_path):
    prompt = _prompt(tmp_path)
    _llm_env(monkeypatch, tmp_path)
    validator = tmp_path / "validator.py"
    validator.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "raise SystemExit(0 if sys.stdin.read().startswith('good') else 1)\n",
        encoding="utf-8",
    )
    validator.chmod(0o755)
    calls = []

    def provider(spec, request, timeout=None, env=None):
        calls.append(spec.raw)
        output = "bad candidate" if len(calls) == 1 else "good candidate"
        return ProviderResult(0, output=output)

    monkeypatch.setattr("docich.llm.dispatch.call_agent", provider)
    last_agent = tmp_path / "last-agent"
    failure_kind = tmp_path / "failure-kind"
    rc = direct_generate_cli.main([
        "--label", "RADIO:theme",
        "--prompt-file", str(prompt),
        "--agents", "@direct_default",
        "--config", str(LIVE_CONFIG),
        "--validator-cmd", str(validator),
        "--last-agent-file", str(last_agent),
        "--failure-kind-file", str(failure_kind),
    ])

    captured = capsys.readouterr()
    assert rc == 0
    assert captured.out == "good candidate"
    assert calls == DIRECT_DEFAULT.split(",")[:2]
    assert last_agent.read_text(encoding="utf-8").strip() == DIRECT_DEFAULT.split(",")[1]
    assert failure_kind.read_text(encoding="utf-8") == ""


def test_real_execution_requires_explicit_allow_env(monkeypatch, capsys, tmp_path):
    prompt = _prompt(tmp_path)
    monkeypatch.delenv("DOCICH_ALLOW_REAL_AI", raising=False)
    calls = []
    monkeypatch.setattr(
        "docich.llm.dispatch.call_agent",
        lambda *args: calls.append(args) or ProviderResult(0, output="must not run"),
    )
    rc = direct_generate_cli.main([
        "--label", "COMMENT",
        "--prompt-file", str(prompt),
        "--agents", "amd-api:DeepSeek-V4.1-Flash",
        "--config", str(LIVE_CONFIG),
    ])
    captured = capsys.readouterr()
    assert rc != 0
    assert captured.out == ""
    assert "DOCICH_ALLOW_REAL_AI" in captured.err
    assert calls == []


def test_validator_timeout_and_spawn_failure_are_safe_rejections(monkeypatch, tmp_path):
    validator = direct_generate_cli.make_validator(
        str(tmp_path / "missing-validator"), timeout_sec=1)
    assert validator("candidate") is False
    sleeper = tmp_path / "sleeper.py"
    sleeper.write_text(
        "#!/usr/bin/env python3\nimport time\ntime.sleep(2)\n",
        encoding="utf-8",
    )
    sleeper.chmod(0o755)
    slow = direct_generate_cli.make_validator(str(sleeper), timeout_sec=0.1)
    assert slow("candidate") is False


def test_shell_wrapper_is_executable():
    wrapper = ROOT / "bin" / "docich-direct-generate"
    assert wrapper.is_file()
    assert stat.S_IMODE(wrapper.stat().st_mode) & stat.S_IXUSR
    assert os.access(wrapper, os.X_OK)


def test_external_validator_evaluate_reports_bounded_reasons(monkeypatch, tmp_path):
    from docich.direct_generate_cli import ExternalValidator, _VALIDATOR_EXIT_REASONS

    for code, reason in _VALIDATOR_EXIT_REASONS.items():
        validator = ExternalValidator(
            [sys.executable, "-c", f"raise SystemExit({code})"], timeout_sec=5)
        assert validator.evaluate("candidate") == (False, reason)
        assert validator("candidate") is False

    ok = ExternalValidator([sys.executable, "-c", "raise SystemExit(0)"], timeout_sec=5)
    assert ok.evaluate("candidate") == (True, "")
    assert ok("candidate") is True
    other = ExternalValidator([sys.executable, "-c", "raise SystemExit(1)"], timeout_sec=5)
    assert other.evaluate("candidate") == (False, "validator_rejected")

    slow = ExternalValidator(
        [sys.executable, "-c", "import time; time.sleep(2)"], timeout_sec=0.1)
    assert slow.evaluate("candidate") == (False, "validator_timeout")
    missing = ExternalValidator([str(tmp_path / "missing-validator")], timeout_sec=1)
    assert missing.evaluate("candidate") == (False, "validator_spawn_error")

    def raise_value_error(*args, **kwargs):
        raise ValueError("PRIVATE")
    with monkeypatch.context() as patch:
        patch.setattr("docich.direct_generate_cli.subprocess.run", raise_value_error)
        broken = ExternalValidator(["validator"], timeout_sec=1)
        assert broken.evaluate("candidate") == (False, "validator_error")

    made = direct_generate_cli.make_validator(
        f"{sys.executable} -c 'raise SystemExit(14)'", timeout_sec=5)
    assert isinstance(made, ExternalValidator)
    assert made.evaluate("candidate") == (False, "validator_invalid_comment_talk")


def test_validator_failure_detail_reaches_native_telemetry_without_candidate_text(
        monkeypatch, capsys, tmp_path):
    import json
    prompt = _prompt(tmp_path)
    _llm_env(monkeypatch, tmp_path)
    validator = tmp_path / "validator.py"
    validator.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        "text = sys.stdin.read()\n"
        "raise SystemExit(12 if text.startswith('PRIVATE_BAD') else 0)\n",
        encoding="utf-8",
    )
    validator.chmod(0o755)
    calls = []

    def provider(spec, request, timeout=None, env=None):
        calls.append(spec.raw)
        output = "PRIVATE_BAD candidate" if len(calls) == 1 else "good candidate"
        return ProviderResult(0, output=output)

    monkeypatch.setattr("docich.llm.dispatch.call_agent", provider)
    rc = direct_generate_cli.main([
        "--label", "RADIO:theme",
        "--prompt-file", str(prompt),
        "--agents", "@direct_default",
        "--config", str(LIVE_CONFIG),
        "--validator-cmd", str(validator),
    ])
    captured = capsys.readouterr()
    assert rc == 0 and captured.out == "good candidate"
    assert "PRIVATE_BAD" not in captured.err

    rows = [json.loads(line) for path in (tmp_path / "stats").glob("*.jsonl")
            for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    failure = next(row for row in rows if row["event"] == "failure")
    assert failure["failure_kind"] == "validator_failed"
    assert failure["rc"] == 0
    assert failure["detail"] == "validator_japanese_guard_empty"
    raw = "".join(path.read_text(encoding="utf-8")
                  for path in (tmp_path / "stats").glob("*.jsonl"))
    assert "PRIVATE_BAD" not in raw and "good candidate" not in raw
    # validator_failed never writes failure backoff/streak.
    assert not (tmp_path / "backoff").exists()
    assert not (tmp_path / "streak").exists()
