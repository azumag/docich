"""Offline shell contracts for the ADR 0008 Direct HTTP migration."""

import os
import shlex
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _write_fake_direct(tmp_path: Path) -> Path:
    fake = tmp_path / "fake-direct-generate"
    fake.write_text(
        """#!/usr/bin/env bash
{
  echo invocation
  printf 'legacy_stats=%s\n' "${DOCICH_LLM_LEGACY_STATS_DIR:-unset}"
  printf 'legacy_all_failed=%s\n' "${DOCICH_LLM_LEGACY_ALL_FAILED:-unset}"
  printf 'legacy_winner=%s\n' "${DOCICH_LLM_LEGACY_WINNER:-unset}"
  printf '%s\n' "$@"
} >> "${FAKE_ARGS_LOG:?}"
case "${FAKE_DIRECT_MODE:-success}" in
  success) ;;
  fail) exit 1 ;;
  ''|*[!0-9]*) ;;
  *) [ "${FAKE_DIRECT_MODE}" -eq 0 ] || exit "${FAKE_DIRECT_MODE}" ;;
esac
validator=""
while [ "$#" -gt 0 ]; do
  if [ "$1" = "--validator-cmd" ]; then
    validator="$2"
    shift 2
    continue
  fi
  shift
done
if [ -n "$validator" ] && [ "${FAKE_DIRECT_EXERCISE_VALIDATOR:-0}" = "1" ]; then
  if [ "${FAKE_VALIDATOR_SEQUENCE:-accept}" = "reject_then_accept" ]; then
    if printf '%s' "bad candidate" | "$validator"; then
      exit 24
    fi
    printf '%s' "good candidate" | "$validator" || exit 25
  else
    printf '%s' "${FAKE_VALIDATOR_INPUT:-${FAKE_DIRECT_OUTPUT:-direct-text}}" | "$validator" || exit 23
  fi
fi
printf '%s' "${FAKE_DIRECT_OUTPUT:-direct-text}"
""",
        encoding="utf-8",
    )
    fake.chmod(0o755)
    return fake


def _run_case(tmp_path: Path, name: str, body: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    case = tmp_path / f"{name}.sh"
    case.write_text("set -eu\n" + body, encoding="utf-8")
    run_env = os.environ.copy()
    if env:
        run_env.update(env)
    return subprocess.run(
        ["bash", str(case)],
        cwd=tmp_path,
        env=run_env,
        text=True,
        capture_output=True,
        timeout=20,
    )


def _assert_ok(result: subprocess.CompletedProcess[str]) -> None:
    assert result.returncode == 0, f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"


def _q(path: Path) -> str:
    return shlex.quote(str(path))


def test_comment_direct_success_fallback_and_switches(tmp_path: Path) -> None:
    fake = _write_fake_direct(tmp_path)
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("prompt", encoding="utf-8")
    args_log = tmp_path / "direct.args"
    legacy_log = tmp_path / "legacy.log"
    body = f"""
source {shlex.quote(str(ROOT / "scripts/comment/comment.sh"))}
ai_generate_list() {{ echo legacy >>{_q(legacy_log)}; printf '%s\n' "${{5:-}}" >>{_q(tmp_path / "legacy.validator")}; printf '%s' legacy-text; return 0; }}
_comment_is_valid_generation_candidate() {{ [ "$1" = "direct-text" ]; }}
_comment_is_valid_generation_candidate_detailed() {{ [ "$1" = "direct-text" ]; }}
printf '%s' prompt >{_q(prompt)}
run_case() {{
  local out rc
  if out=$(_comment_generate_attempt_text {_q(prompt)} legacy-agents 90 {_q(tmp_path / "last")} {_q(tmp_path / "failure")}); then
    rc=0
  else
    rc=$?
  fi
  printf '%s:%s\n' "$rc" "$out"
}}
export FAKE_ARGS_LOG={_q(args_log)}
export DOCICH_DIRECT_GENERATE_BIN={_q(fake)}
export FAKE_DIRECT_MODE=success
run_case
export FAKE_DIRECT_MODE=fail
run_case
export DOCICH_COMMENT_DIRECT_HTTP=0
run_case
export DOCICH_COMMENT_DIRECT_HTTP=1 COMMENT_SCREEN_CONTEXT_ENABLED=1 FAKE_DIRECT_MODE=success
run_case
export COMMENT_SCREEN_CONTEXT_ENABLED=0 DOCICH_COMMENT_DIRECT_FALLBACK_CLI=0 FAKE_DIRECT_MODE=fail
run_case
"""
    result = _run_case(tmp_path, "comment_cases", body)
    _assert_ok(result)
    assert result.stdout.splitlines() == [
        "0:direct-text",
        "0:legacy-text",
        "0:legacy-text",
        "0:legacy-text",
        "1:",
    ]
    args = args_log.read_text(encoding="utf-8")
    # Successful, fallback, and fallback-disabled cases invoke Direct HTTP;
    # switch-off and screen-context cases stay on the legacy route.
    assert args.count("invocation") == 3
    assert "--label\nCOMMENT\n" in args
    assert "--agents\n@direct_default\n" in args
    assert "--timeout\n45\n" in args
    assert "--validator-cmd\n" in args
    assert "--budget" not in args
    assert legacy_log.read_text(encoding="utf-8").count("legacy") == 3
    assert set((tmp_path / "legacy.validator").read_text(encoding="utf-8").splitlines()) == {
        "_comment_is_valid_generation_candidate_detailed"}


def test_radio_helper_direct_success_fallback_and_switch(tmp_path: Path) -> None:
    fake = _write_fake_direct(tmp_path)
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("prompt", encoding="utf-8")
    args_log = tmp_path / "direct.args"
    legacy_log = tmp_path / "legacy.log"
    body = f"""
source {shlex.quote(str(ROOT / "scripts/radio/direct_generate.sh"))}
ai_generate_list() {{ echo legacy >>{_q(legacy_log)}; printf '%s' legacy-text; return 0; }}
valid_candidate() {{ return 0; }}
printf '%s' prompt >{_q(prompt)}
run_case() {{
  local out rc
  out=$(_docich_radio_generate_with_ai_fallback RADIO:theme {_q(prompt)} legacy-agents "" valid_candidate {_q(tmp_path / "last")} "")
  rc=$?
  printf '%s:%s\n' "$rc" "$out"
}}
export FAKE_ARGS_LOG={_q(args_log)}
export DOCICH_DIRECT_GENERATE_BIN={_q(fake)}
export ELOOP_LIB_DIR={_q(tmp_path / "soren")}
export FAKE_DIRECT_MODE=success
run_case
export FAKE_DIRECT_MODE=fail
run_case
export DOCICH_RADIO_DIRECT_HTTP=0
run_case
"""
    result = _run_case(tmp_path, "radio_cases", body)
    _assert_ok(result)
    assert result.stdout.splitlines() == [
        "0:direct-text",
        "0:legacy-text",
        "0:legacy-text",
    ]
    args = args_log.read_text(encoding="utf-8")
    assert args.count("invocation") == 2
    expected_stats = str(tmp_path / "soren" / "tmp/state/ai_stats")
    assert args.count(f"legacy_stats={expected_stats}\n") == 2
    assert args.count("legacy_all_failed=0\n") == 2
    assert "--label\nRADIO:theme\n" in args
    assert "--agents\n@direct_default\n" in args
    assert "--timeout\n240\n" in args
    assert "--budget\n240\n" in args
    assert "--validator-cmd\n" in args
    assert legacy_log.read_text(encoding="utf-8").count("legacy") == 2


def test_shell_validator_is_serialized_and_enforced(tmp_path: Path) -> None:
    wrappers_before = set(Path("/tmp").glob("docich_direct_validator_*"))
    fake = _write_fake_direct(tmp_path)
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("prompt", encoding="utf-8")
    args_log = tmp_path / "direct.args"
    body = f"""
source {shlex.quote(str(ROOT / "scripts/radio/direct_generate.sh"))}
ai_generate_list() {{ printf '%s' legacy-text; return 1; }}
good_only() {{ [ "$1" = "good candidate" ]; }}
printf '%s' prompt >{_q(prompt)}
export FAKE_ARGS_LOG={_q(args_log)}
export DOCICH_DIRECT_GENERATE_BIN={_q(fake)}
export FAKE_DIRECT_EXERCISE_VALIDATOR=1
export FAKE_VALIDATOR_SEQUENCE=reject_then_accept
export FAKE_DIRECT_OUTPUT="good candidate"
out=$(_docich_radio_generate_with_ai_fallback RADIO:theme {_q(prompt)} legacy-agents "" good_only {_q(tmp_path / "last")} "")
printf '%s:%s\n' "$?" "$out"
"""
    result = _run_case(tmp_path, "validator_case", body)
    _assert_ok(result)
    assert result.stdout.strip() == "0:good candidate"
    assert "--validator-cmd\n" in args_log.read_text(encoding="utf-8")
    assert set(Path("/tmp").glob("docich_direct_validator_*")) == wrappers_before


def test_radio_beam_contributor_low_variant_independent_of_model_spelling(tmp_path: Path) -> None:
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("prompt", encoding="utf-8")
    body = f"""
source {shlex.quote(str(ROOT / "scripts/radio/radio_engine.sh"))}
log() {{ :; }}
RADIO_OPENCODE_PERMISSION=test
RADIO_OPENCODE_TIMEOUT=30
_radio_opencode_should_defer_for_improve() {{ return 1; }}
_opencode_xdg_state_home() {{ printf '%s' {_q(tmp_path / "state")}; }}
_opencode_xdg_data_home() {{ printf '%s' {_q(tmp_path / "data")}; }}
_opencode_sync_auth_to_xdg() {{ :; }}
_notify_webfetch_failure() {{ :; }}
_ai_guard_model_output() {{ cat; }}
_ai_strip_reasoning_blocks() {{ cat; }}
_contains_provider_error_text() {{ return 1; }}
_opencode_rotation_gate_run() {{
  printf '%s ' "$@"
  printf '\n'
}}
printf 'colon=%s\n' "$(_run_opencode_radio_unqueued opencode-go:beam-contributor {_q(prompt)} | grep -c -- '--variant low')"
printf 'slash=%s\n' "$(_run_opencode_radio_unqueued opencode-go/beam-contributor {_q(prompt)} | grep -c -- '--variant low')"
"""
    result = _run_case(tmp_path, "beam_low_variant", body)
    _assert_ok(result)
    assert result.stdout.splitlines() == ["colon=1", "slash=1"]


def test_radio_validator_wrapper_exports_engine_root(tmp_path: Path) -> None:
    valid = tmp_path / "valid-radio.txt"
    valid.write_text(
        "ON_AIR_SCRIPT_START\n"
        "こんばんは。確認済みの内容だけを落ち着いてお伝えします。\n"
        "===SUMMARY===\n"
        "確認済み\n"
        "境界確認\n",
        encoding="utf-8",
    )
    body = f"""
source {shlex.quote(str(ROOT / "scripts/radio/radio_engine.sh"))}
_ai_guard_model_output() {{ cat; }}
_contains_provider_error_text() {{ return 1; }}
_is_valid_radio_talk() {{ return 0; }}
wrapper=$(_docich_direct_validator_wrapper _radio_is_valid_generation_candidate)
[ -n "$wrapper" ]
expected=$_RADIO_ENGINE_DOCICH_ROOT
line=$(grep '^export _RADIO_ENGINE_DOCICH_ROOT=' "$wrapper")
unset _RADIO_ENGINE_DOCICH_ROOT
eval "$line"
[ "$_RADIO_ENGINE_DOCICH_ROOT" = "$expected" ]
run_wrapper() {{
  local rc=0
  if "$wrapper" <"$1" >/dev/null; then
    rc=0
  else
    rc=$?
  fi
  printf '%s' "$rc"
}}
printf 'valid=%s\n' "$(run_wrapper {_q(valid)})"
printf '%s' 'ON_AIR_SCRIPT_STARTのない原稿' >{_q(tmp_path / "missing-marker.txt")}
printf 'missing=%s\n' "$(run_wrapper {_q(tmp_path / "missing-marker.txt")})"
rm -f "$wrapper"
"""
    result = _run_case(tmp_path, "wrapper_radio_root", body)
    _assert_ok(result)
    assert result.stdout.splitlines() == ["valid=0", "missing=25"]


def test_factcheck_direct_success_fallback_and_switch(tmp_path: Path) -> None:
    fake = _write_fake_direct(tmp_path)
    args_log = tmp_path / "direct.args"
    legacy_log = tmp_path / "legacy.log"
    stats_log = tmp_path / "stats.log"
    body = f"""
source {shlex.quote(str(ROOT / "scripts/radio/radio_factcheck.sh"))}
log() {{ :; }}
_radio_fetch_web_grounding() {{ :; }}
_radio_compact_fact_check_context() {{ printf '%s' context; }}
_radio_cleanup_fact_checked_text() {{ cat; }}
_sanitize_onair_text() {{ cat; }}
_normalize_radio_tone() {{ cat; }}
_radio_extract_fact_check_issues() {{ printf '%s\n' なし; }}
_is_valid_radio_talk() {{ [ -n "$1" ]; }}
_radio_fact_check_length_ok() {{ return 0; }}
_radio_fact_check_style_reason() {{ return 0; }}
_run_opencode_radio() {{ echo legacy >>{_q(legacy_log)}; printf '%s' legacy-output; return 0; }}
_ai_stats_record() {{ printf '%s %s %s\n' "$1" "$2" "$3" >>{_q(stats_log)}; }}
run_case() {{
  local out rc
  out=$(_radio_fact_check_body weather context original-body 2>/dev/null)
  rc=$?
  printf '%s:%s\n' "$rc" "$out"
}}
export FAKE_ARGS_LOG={_q(args_log)}
export DOCICH_DIRECT_GENERATE_BIN={_q(fake)}
export RADIO_FACT_CHECK_AGENT=opencode-go:test
export FAKE_DIRECT_OUTPUT=corrected-output
export FAKE_DIRECT_MODE=success
run_case
export FAKE_DIRECT_MODE=fail
run_case
export DOCICH_RADIO_DIRECT_HTTP=0
run_case
"""
    result = _run_case(tmp_path, "factcheck_cases", body)
    _assert_ok(result)
    lines = result.stdout.splitlines()
    assert lines[0] == "0:corrected-output"
    assert lines[1] == "0:legacy-output"
    assert lines[2] == "0:legacy-output"
    args = args_log.read_text(encoding="utf-8")
    assert args.count("invocation") == 2
    assert "--label\nRADIO:weather:factcheck\n" in args
    assert "--timeout\n120\n" in args
    assert "--budget\n120\n" in args
    assert args.count("legacy_winner=0\n") == 2
    assert legacy_log.read_text(encoding="utf-8").count("legacy") == 2
    stats = stats_log.read_text(encoding="utf-8")
    assert stats.count("winner RADIO:weather:factcheck direct-http\n") == 1


@pytest.mark.parametrize("control_rc", [91, 92, 124, 130])
def test_comment_control_rc_does_not_fall_back_to_legacy(tmp_path: Path, control_rc: int) -> None:
    fake = _write_fake_direct(tmp_path)
    prompt = tmp_path / "prompt.txt"
    args_log = tmp_path / "direct.args"
    legacy_log = tmp_path / "legacy.log"
    body = f"""
source {shlex.quote(str(ROOT / "scripts/comment/comment.sh"))}
ai_generate_list() {{ echo legacy >>{_q(legacy_log)}; printf '%s' legacy-text; return 0; }}
_comment_is_valid_generation_candidate() {{ return 0; }}
printf '%s' prompt >{_q(prompt)}
export FAKE_ARGS_LOG={_q(args_log)}
export DOCICH_DIRECT_GENERATE_BIN={_q(fake)}
export FAKE_DIRECT_MODE={control_rc}
out=""
if out=$(_comment_generate_attempt_text {_q(prompt)} legacy-agents 90 {_q(tmp_path / "last")} {_q(tmp_path / "failure")}); then
  rc=0
else
  rc=$?
fi
printf '%s:%s\n' "$rc" "$out"
"""
    result = _run_case(tmp_path, f"comment_control_{control_rc}", body)
    _assert_ok(result)
    assert result.stdout.strip() == f"{control_rc}:"
    assert args_log.read_text(encoding="utf-8").count("invocation") == 1
    assert not legacy_log.exists()


@pytest.mark.parametrize("control_rc", [91, 92, 124, 130])
def test_radio_control_rc_does_not_fall_back_to_legacy(tmp_path: Path, control_rc: int) -> None:
    fake = _write_fake_direct(tmp_path)
    prompt = tmp_path / "prompt.txt"
    args_log = tmp_path / "direct.args"
    legacy_log = tmp_path / "legacy.log"
    body = f"""
source {shlex.quote(str(ROOT / "scripts/radio/direct_generate.sh"))}
ai_generate_list() {{ echo legacy >>{_q(legacy_log)}; printf '%s' legacy-text; return 0; }}
valid_candidate() {{ return 0; }}
printf '%s' prompt >{_q(prompt)}
export FAKE_ARGS_LOG={_q(args_log)}
export DOCICH_DIRECT_GENERATE_BIN={_q(fake)}
export FAKE_DIRECT_MODE={control_rc}
out=""
out=$(_docich_radio_generate_with_ai_fallback RADIO:theme {_q(prompt)} legacy-agents "" valid_candidate {_q(tmp_path / "last")} "") || rc=$?
printf '%s:%s\n' "${{rc:-0}}" "$out"
"""
    result = _run_case(tmp_path, f"radio_control_{control_rc}", body)
    _assert_ok(result)
    assert result.stdout.strip() == f"{control_rc}:"
    assert args_log.read_text(encoding="utf-8").count("invocation") == 1
    assert not legacy_log.exists()


def test_factcheck_control_rc_does_not_fall_back_to_legacy(tmp_path: Path) -> None:
    fake = _write_fake_direct(tmp_path)
    args_log = tmp_path / "direct.args"
    legacy_log = tmp_path / "legacy.log"
    body = f"""
source {shlex.quote(str(ROOT / "scripts/radio/radio_factcheck.sh"))}
log() {{ :; }}
_radio_fetch_web_grounding() {{ :; }}
_radio_compact_fact_check_context() {{ printf '%s' context; }}
_radio_cleanup_fact_checked_text() {{ cat; }}
_sanitize_onair_text() {{ cat; }}
_normalize_radio_tone() {{ cat; }}
_radio_extract_fact_check_issues() {{ printf '%s\n' なし; }}
_is_valid_radio_talk() {{ [ -n "$1" ]; }}
_radio_fact_check_length_ok() {{ return 0; }}
_radio_fact_check_style_reason() {{ return 0; }}
_run_opencode_radio() {{ echo legacy >>{_q(legacy_log)}; printf '%s' legacy-output; return 0; }}
export FAKE_ARGS_LOG={_q(args_log)}
export DOCICH_DIRECT_GENERATE_BIN={_q(fake)}
export RADIO_FACT_CHECK_AGENT=opencode-go:test
export FAKE_DIRECT_MODE=91
out=$(_radio_fact_check_body weather context original-body 2>/dev/null)
printf '%s:%s\n' "$?" "$out"
"""
    result = _run_case(tmp_path, "factcheck_control", body)
    _assert_ok(result)
    assert result.stdout.strip() == "0:original-body"
    assert args_log.read_text(encoding="utf-8").count("invocation") == 1
    assert not legacy_log.exists()


def test_target_call_sites_use_direct_http_bridge() -> None:
    comment = (ROOT / "scripts/comment/comment.sh").read_text(encoding="utf-8")
    engine = (ROOT / "scripts/radio/radio_engine.sh").read_text(encoding="utf-8")
    celebration = (ROOT / "scripts/radio/radio_celebration.sh").read_text(encoding="utf-8")
    factcheck = (ROOT / "scripts/radio/radio_factcheck.sh").read_text(encoding="utf-8")

    assert "attempt_talk=$(_comment_generate_attempt_text" in comment
    assert engine.count("_docich_radio_generate_with_ai_fallback") >= 3  # three call sites
    assert '"RADIO:${corner_name}:mixed_repair"' in engine
    assert '"RADIO:${corner_name}:prepass"' in engine
    assert '"RADIO:${corner_name}"' in engine
    assert '_docich_radio_generate_with_ai_fallback "RADIO:${tag}"' in celebration
    assert '"RADIO:${corner_name}:factcheck"' in factcheck
    assert '_run_opencode_radio "$model" "$prompt_file"' in factcheck

    rollback = (ROOT / "scripts/radio/radio_corners.sh").read_text(encoding="utf-8")
    rollback_body = rollback.split("\nstart_radio_corner_rollback() {", 1)[1].split("\n}\n", 1)[0]
    assert "_run_claude_radio" in rollback_body
    assert "docich-direct-generate" not in rollback


def test_comment_direct_and_legacy_both_use_detailed_validator(tmp_path: Path) -> None:
    fake = _write_fake_direct(tmp_path)
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("prompt", encoding="utf-8")
    args_log = tmp_path / "direct.args"
    legacy_validator_log = tmp_path / "legacy.validator"
    body = f"""
source {shlex.quote(str(ROOT / "scripts/comment/comment.sh"))}
ai_generate_list() {{ printf '%s\n' "${{5:-}}" >>{_q(legacy_validator_log)}; printf '%s' legacy-text; return 0; }}
_comment_is_valid_generation_candidate() {{ return 1; }}
_comment_is_valid_generation_candidate_detailed() {{ [ "$1" = "direct-text" ]; }}
printf '%s' prompt >{_q(prompt)}
run_case() {{
  local out rc
  if out=$(_comment_generate_attempt_text {_q(prompt)} legacy-agents 90 {_q(tmp_path / "last")} {_q(tmp_path / "failure")}); then
    rc=0
  else
    rc=$?
  fi
  printf '%s:%s\n' "$rc" "$out"
}}
export FAKE_ARGS_LOG={_q(args_log)}
export DOCICH_DIRECT_GENERATE_BIN={_q(fake)}
export FAKE_DIRECT_EXERCISE_VALIDATOR=1
export FAKE_DIRECT_OUTPUT=direct-text
run_case
export DOCICH_COMMENT_DIRECT_HTTP=0
run_case
"""
    result = _run_case(tmp_path, "comment_detailed_validator", body)
    _assert_ok(result)
    assert result.stdout.splitlines() == ["0:direct-text", "0:legacy-text"]
    assert legacy_validator_log.read_text(encoding="utf-8").splitlines() == [
        "_comment_is_valid_generation_candidate_detailed"]


def test_comment_generation_candidate_exit_codes_and_bool_wrapper(tmp_path: Path) -> None:
    body = f"""
source {shlex.quote(str(ROOT / "scripts/comment/comment.sh"))}
_contains_provider_error_text() {{ return 1; }}
_comment_guard_japanese_text() {{ printf '%s' "$1"; }}
_clean_comment_talk() {{ printf '%s' "$1"; }}
_sanitize_onair_text() {{ cat; }}
_is_valid_comment_talk() {{ return 0; }}
_comment_semantic_quality_accepts() {{ return 0; }}
call_detailed() {{
  local rc=0
  _comment_generation_candidate_exit_code "$1" || rc=$?
  printf '%s' "$rc"
}}
call_bool() {{
  if _comment_is_valid_generation_candidate "$1"; then printf '0'; else printf '1'; fi
}}
printf 'accept=%s\n' "$(call_detailed ok)"
printf 'empty=%s\n' "$(call_detailed '')"
_contains_provider_error_text() {{ return 0; }}
printf 'provider=%s\n' "$(call_detailed x)"
_contains_provider_error_text() {{ return 1; }}
_comment_guard_japanese_text() {{ printf ''; }}
printf 'guard=%s\n' "$(call_detailed x)"
printf 'guard_bool=%s\n' "$(call_bool x)"
_comment_guard_japanese_text() {{ printf '%s' "$1"; }}
_clean_comment_talk() {{ printf ''; }}
printf 'clean=%s\n' "$(call_detailed x)"
_clean_comment_talk() {{ printf '%s' "$1"; }}
_is_valid_comment_talk() {{ return 1; }}
printf 'talk=%s\n' "$(call_detailed x)"
_is_valid_comment_talk() {{ return 0; }}
_comment_semantic_quality_accepts() {{ return 1; }}
printf 'semantic=%s\n' "$(call_detailed x)"
_comment_semantic_quality_accepts() {{ return 0; }}
printf 'accept_bool=%s\n' "$(call_bool ok)"
"""
    result = _run_case(tmp_path, "comment_exit_codes", body)
    _assert_ok(result)
    assert result.stdout.splitlines() == [
        "accept=0",
        "empty=10",
        "provider=11",
        "guard=12",
        "guard_bool=1",
        "clean=13",
        "talk=14",
        "semantic=15",
        "accept_bool=0",
    ]


def test_radio_generation_candidate_exit_codes_are_bounded_details(tmp_path: Path) -> None:
    body = f"""
source {shlex.quote(str(ROOT / "scripts/radio/radio_engine.sh"))}
_ai_guard_model_output() {{ cat; }}
_contains_provider_error_text() {{ return 1; }}
_radio_parse_output_to_files() {{ printf '%s' body-text >"$1"; return 0; }}
_sanitize_onair_text() {{ cat; }}
_radio_dedup_text() {{ cat; }}
_is_valid_radio_talk() {{ return 0; }}
call_candidate() {{
  local rc=0
  _radio_is_valid_generation_candidate "$1" >/dev/null || rc=$?
  printf '%s' "$rc"
}}
printf 'accept=%s\n' "$(call_candidate ok)"
printf 'empty=%s\n' "$(call_candidate '')"
_ai_guard_model_output() {{ printf ''; }}
printf 'guard=%s\n' "$(call_candidate x)"
_ai_guard_model_output() {{ cat; }}
_contains_provider_error_text() {{ return 0; }}
printf 'provider=%s\n' "$(call_candidate x)"
_contains_provider_error_text() {{ [ "$1" = "body-text" ]; }}
printf 'body_provider=%s\n' "$(call_candidate x)"
_contains_provider_error_text() {{ return 1; }}
_radio_parse_output_to_files() {{ return 1; }}
printf 'parse=%s\n' "$(call_candidate x)"
_radio_parse_output_to_files() {{ return 25; }}
printf 'parse_onair=%s\n' "$(call_candidate x)"
_radio_parse_output_to_files() {{ return 26; }}
printf 'parse_summary=%s\n' "$(call_candidate x)"
_radio_parse_output_to_files() {{ printf '%s' body-text >"$1"; return 0; }}
_is_valid_radio_talk() {{ return 1; }}
printf 'talk=%s\n' "$(call_candidate x)"
"""
    result = _run_case(tmp_path, "radio_exit_codes", body)
    _assert_ok(result)
    assert result.stdout.splitlines() == [
        "accept=0",
        "empty=10",
        "guard=20",
        "provider=21",
        "body_provider=23",
        "parse=22",
        "parse_onair=25",
        "parse_summary=26",
        "talk=24",
    ]
