"""Screen-aware comment CLI resolves the reviewed direct chain and scopes real-AI permission."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace
from unittest import mock

import pytest

from docich.comment import screen_cli
from docich.llm.contracts import DispatchResult

ROOT = Path(__file__).resolve().parents[1]


def test_screen_cli_resolves_direct_default_preset(tmp_path, monkeypatch):
    config = tmp_path / "docich.toml"
    config.write_text('[llm.chains]\ndirect_default = "opencode-go-api:muse-ember-1.1"\n', encoding="utf-8")
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("prompt", encoding="utf-8")
    seen = {}

    def fake_generate(request, rows, *, env, overall_timeout_sec):
        seen["agents"] = request.agents
        return SimpleNamespace(
            result=DispatchResult(0, output="screen reply", last_agent=request.agents[0].raw),
            metrics=lambda: {"screen_status": "attached", "required_count": 1,
                             "prepared_image_bytes": 10, "reply_images_sent": 1,
                             "image_dispatch_requested": True, "capture_ms": 1.0})

    monkeypatch.setattr(screen_cli, "generate_screen_reply", fake_generate)
    env = {"DOCICH_ALLOW_REAL_AI": "1", "DOCICH_DIRECT_CONFIG": str(config)}
    monkeypatch.setattr(os, "environ", env)
    stdin = SimpleNamespace(buffer=io.BytesIO(
        json.dumps([{"index": 1, "category": "general_question"}]).encode()))
    stdout = open(tmp_path / "stdout.txt", "w", encoding="utf-8")
    monkeypatch.setattr("sys.stdin", stdin)
    monkeypatch.setattr("sys.stdout", stdout)
    try:
        rc = screen_cli.main([
            "--prompt-file", str(prompt), "--agents", "@direct_default", "--timeout", "20",
            "--last-agent-file", str(tmp_path / "last"), "--failure-kind-file", str(tmp_path / "fail"),
        ])
    finally:
        stdout.close()
    assert rc == 0
    assert [spec.raw for spec in seen["agents"]] == ["opencode-go-api:muse-ember-1.1"]


def test_screen_cli_refuses_unresolved_preset_without_generation(tmp_path, monkeypatch):
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("prompt", encoding="utf-8")
    monkeypatch.setattr(screen_cli, "generate_screen_reply",
                        mock.Mock(side_effect=AssertionError("must not generate")))
    monkeypatch.setattr(os, "environ", {"DOCICH_ALLOW_REAL_AI": "1",
                                        "DOCICH_DIRECT_CONFIG": str(tmp_path / "missing.toml")})
    stdin = SimpleNamespace(buffer=io.BytesIO(b"[]"))
    monkeypatch.setattr("sys.stdin", stdin)
    rc = screen_cli.main([
        "--prompt-file", str(prompt), "--agents", "@direct_default", "--timeout", "20",
        "--last-agent-file", str(tmp_path / "last"), "--failure-kind-file", str(tmp_path / "fail"),
    ])
    assert rc == 2


@pytest.mark.parametrize("validator", [
    "_comment_is_valid_generation_candidate",
    "_comment_is_valid_generation_candidate_detailed",
])
def test_screen_route_uses_direct_chain_and_scopes_real_ai_permission(tmp_path, validator):
    fake = tmp_path / "screen"
    log = tmp_path / "screen.log"
    fake.write_text(
        "#!/usr/bin/env bash\n"
        f"printf 'agents=%s\\n' \"$4\" > {str(log)!r}\n"
        "printf 'real=%s\\n' \"${DOCICH_ALLOW_REAL_AI:-}\" >> " + str(log) + "\n"
        "printf 'screen reply\\n'\n",
        encoding="utf-8")
    fake.chmod(0o755)
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("prompt", encoding="utf-8")
    script = f"""
ai_generate_list() {{ printf 'base\\n'; }}
source {str(ROOT / 'scripts/comment/comment_screen_context.sh')!r}
classification_json='[]'
attempt=1
COMMENT_SCREEN_CONTEXT_ENABLED=1 DOCICH_COMMENT_DIRECT_HTTP=1 \\
  DOCICH_COMMENT_DIRECT_AGENTS='@direct_default' DOCICH_COMMENT_SCREEN_CLI={str(fake)!r} \\
  _docich_screen_route COMMENT {str(prompt)!r} legacy-agents 5 {validator} {str(tmp_path / 'last')!r} {str(tmp_path / 'fail')!r}
"""
    env = {key: value for key, value in os.environ.items() if key != "DOCICH_ALLOW_REAL_AI"}
    env["DOCICH_ALLOW_REAL_AI"] = "0"
    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env, timeout=20)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "screen reply"
    values = dict(line.split("=", 1) for line in log.read_text(encoding="utf-8").splitlines())
    assert values["agents"] == "@direct_default"
    assert values["real"] == "1"


def _run_screen_route_fallback(tmp_path, screen_rc, fallback="1", failure_kind=""):
    fake = tmp_path / "screen-fail"
    fake.write_text(
        "#!/usr/bin/env bash\n"
        "failure_kind_file=''\n"
        "while [ $# -gt 0 ]; do\n"
        "  if [ \"$1\" = '--failure-kind-file' ]; then failure_kind_file=\"$2\"; shift 2; continue; fi\n"
        "  shift\n"
        "done\n"
        + (f"if [ -n \"$failure_kind_file\" ]; then printf '%s\\n' {failure_kind!r} > \"$failure_kind_file\"; fi\n" if failure_kind else "")
        + "exit " + str(screen_rc) + "\n",
        encoding="utf-8")
    fake.chmod(0o755)
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("prompt", encoding="utf-8")
    legacy_log = tmp_path / "legacy.log"
    script = f"""
ai_generate_list() {{
  printf 'legacy-called\\n' >> {str(legacy_log)!r}
  cat "$2" >> {str(legacy_log)!r}
  printf 'legacy reply\\n'
}}
source {str(ROOT / 'scripts/comment/comment_screen_context.sh')!r}
classification_json='[]'
attempt=1
COMMENT_SCREEN_CONTEXT_ENABLED=1 DOCICH_COMMENT_DIRECT_HTTP=1 \\
  DOCICH_COMMENT_DIRECT_AGENTS='@direct_default' DOCICH_COMMENT_SCREEN_CLI={str(fake)!r} \\
  DOCICH_COMMENT_DIRECT_FALLBACK_CLI={fallback!r} \\
  _docich_screen_route COMMENT {str(prompt)!r} legacy-agents 5 _comment_is_valid_generation_candidate {str(tmp_path / 'last')!r} {str(tmp_path / 'fail')!r}
"""
    result = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=20)
    return result, legacy_log


def test_screen_route_falls_back_to_unconfirmed_legacy_cli_on_allowed_failure(tmp_path):
    result, legacy_log = _run_screen_route_fallback(tmp_path, 1, fallback="1")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "legacy reply"
    log = legacy_log.read_text(encoding="utf-8")
    assert "legacy-called" in log
    assert "添付画像なし" in log


@pytest.mark.parametrize("screen_rc", [91, 92, 124, 130])
def test_screen_route_does_not_fall_back_on_forbidden_exit_codes(tmp_path, screen_rc):
    result, legacy_log = _run_screen_route_fallback(tmp_path, screen_rc, fallback="1")
    assert result.returncode == screen_rc
    assert result.stdout.strip() == ""
    assert not legacy_log.exists()


def test_screen_route_respects_disabled_legacy_fallback(tmp_path):
    result, legacy_log = _run_screen_route_fallback(tmp_path, 1, fallback="0")
    assert result.returncode == 1
    assert result.stdout.strip() == ""
    assert not legacy_log.exists()


@pytest.mark.parametrize("failure_kind", ["screen_scene_changed", "screen_frame_stale"])
def test_screen_route_does_not_fallback_on_stale_or_changed_scene(tmp_path, failure_kind):
    result, legacy_log = _run_screen_route_fallback(
        tmp_path, 1, fallback="1", failure_kind=failure_kind)
    assert result.returncode == 1
    assert result.stdout.strip() == ""
    assert not legacy_log.exists()


def test_screen_cli_writes_capture_expiry_sidecar(tmp_path, monkeypatch):
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("prompt", encoding="utf-8")
    expiry_file = tmp_path / "expiry"
    fake = SimpleNamespace(
        result=DispatchResult(0, output="ok", last_agent="fixture"),
        metrics=lambda: {"screen_status": "attached", "required_count": 1,
                         "prepared_image_bytes": 10, "reply_images_sent": 1,
                         "image_dispatch_requested": True, "capture_ms": 1.0},
        expires_at_monotonic=123.5)
    monkeypatch.setattr(screen_cli, "generate_screen_reply", lambda *a, **k: fake)
    monkeypatch.setattr(os, "environ", {"DOCICH_ALLOW_REAL_AI": "1"})
    monkeypatch.setattr("sys.stdin", SimpleNamespace(buffer=io.BytesIO(b"[]")))
    stdout = open(tmp_path / "stdout.txt", "w", encoding="utf-8")
    monkeypatch.setattr("sys.stdout", stdout)
    try:
        rc = screen_cli.main([
            "--prompt-file", str(prompt), "--agents", "opencode-go-api:muse-ember-1.1",
            "--timeout", "20", "--last-agent-file", str(tmp_path / "last"),
            "--failure-kind-file", str(tmp_path / "fail"),
            "--screen-expiry-file", str(expiry_file),
        ])
    finally:
        stdout.close()
    assert rc == 0
    assert expiry_file.read_text(encoding="utf-8") == "123.500000\n"


def test_screen_cli_validator_repairs_known_viewer_honorifics(tmp_path, monkeypatch):
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("prompt", encoding="utf-8")
    seen = {}

    def fake_generate(request, rows, *, env, overall_timeout_sec):
        seen["validator"] = request.validator
        return SimpleNamespace(
            result=DispatchResult(0, output="ok", last_agent="fixture"),
            metrics=lambda: {"screen_status": "not_requested", "required_count": 0,
                             "prepared_image_bytes": 0, "reply_images_sent": 0,
                             "image_dispatch_requested": False, "capture_ms": 0.0})

    monkeypatch.setattr(screen_cli, "generate_screen_reply", fake_generate)
    monkeypatch.setattr(os, "environ", {"DOCICH_ALLOW_REAL_AI": "1"})
    rows = [{"index": 1, "user": "ボブ", "comment": "こんにちは",
             "category": "chitchat", "screen_need": "not_required"}]
    monkeypatch.setattr("sys.stdin", SimpleNamespace(
        buffer=io.BytesIO(json.dumps(rows).encode())))
    stdout = open(tmp_path / "stdout.txt", "w", encoding="utf-8")
    monkeypatch.setattr("sys.stdout", stdout)
    try:
        rc = screen_cli.main([
            "--prompt-file", str(prompt), "--agents", "opencode-go-api:muse-ember-1.1",
            "--timeout", "20", "--last-agent-file", str(tmp_path / "last"),
            "--failure-kind-file", str(tmp_path / "fail"),
        ])
    finally:
        stdout.close()
    assert rc == 0
    validator = seen["validator"]
    assert validator.evaluate("ボブさん、こんにちは。今日はいい天気ですね。") == (True, "")
    assert validator.evaluate(
        "同志ボブ、こんにちは。今日はいい天気ですね。\n\n"
        "===COMMENT_ADVICE===\n"
        "ボブ: コメント返しの改善点を記録。\n"
        "===COMMENT_ADVICE==="
    ) == (True, "")
    assert validator.evaluate("未知さん、こんにちは。今日はいい天気ですね。")[0] is False


def test_comment_shell_checks_screen_expiry_after_translation_before_queue():
    import subprocess
    shell = f"""
source {str(ROOT / 'scripts/comment/comment.sh')!r} >/dev/null 2>&1
_comment_screen_reply_expired 1.0; echo past=$?
_comment_screen_reply_expired 999999999999.0; echo future=$?
_comment_screen_reply_expired ''; echo empty=$?
_comment_screen_reply_expired not-a-number; echo invalid=$?
"""
    result = subprocess.run(["bash", "-c", shell], capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert "past=0" in result.stdout and "future=1" in result.stdout
    assert "empty=1" in result.stdout and "invalid=0" in result.stdout
    text = (ROOT / "scripts/comment/comment.sh").read_text(encoding="utf-8")
    translation = text.index('if [ "${english_comment_count:-0}" -gt 0 ]; then')
    expiry_check = text.index('_comment_screen_reply_expired "$attempt_screen_expiry"')
    queue_write = text.index('_comment_write_country_named_queue_file "$attempt_talk"')
    assert translation < expiry_check < queue_write
