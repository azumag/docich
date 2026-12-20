"""Phase 2 lane policy: CORNER/IMPROVE share RADIO's direct-API gate and defaults."""

from __future__ import annotations

from pathlib import Path
import sys
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich import ai_generate  # noqa: E402
from docich.llm import direct_http, policy  # noqa: E402
from docich.llm.backoff import model_backoff_seconds  # noqa: E402
from docich.llm.contracts import AgentSpec, DispatchRequest, DispatchResult, LlmError, ProviderResult  # noqa: E402
from docich.llm.dispatch import Dispatcher, _request_checks  # noqa: E402
from docich.llm.providers import _opencode_session_title, call_agent  # noqa: E402


def _direct_spec() -> AgentSpec:
    model = sorted(direct_http.DIRECT_CHAT_MODELS["openrouter"])[0]
    return AgentSpec(f"openrouter-api:{model}", "openrouter-api", model)


ALLOWED = ["COMMENT", "RADIO:x", "RADIO:prepass", "CORNER:mystery", "IMPROVE:paper-improve"]
DENIED = ["RESEARCH:x", "CORNER:x-research", "IMPROVE:y-PREPASS", "OTHER:x", ""]


@pytest.mark.parametrize("label", ALLOWED)
def test_direct_label_allowed_accepts(label):
    assert policy.direct_label_allowed(label) is True


@pytest.mark.parametrize("label", DENIED)
def test_direct_label_allowed_rejects(label):
    assert policy.direct_label_allowed(label) is False


@pytest.mark.parametrize("label", ALLOWED + DENIED)
def test_dispatch_and_providers_agree_on_direct_label(label):
    spec = _direct_spec()
    expected = policy.direct_label_allowed(label)

    # dispatch side (typed request validation; empty label fails earlier on label policy)
    request = DispatchRequest(label, "synthetic", (spec,))
    try:
        _request_checks(request, {})
        dispatch_ok = True
    except LlmError:
        dispatch_ok = False
    if label:
        assert dispatch_ok is expected

    # providers side
    with mock.patch.object(direct_http, "direct_settings_from_env", return_value=object()), \
            mock.patch.object(direct_http, "complete_chat_once", return_value="ok") as chat:
        result = call_agent(spec, request, timeout=5, env={})
    assert (result.returncode == 0) is expected
    assert chat.called is expected
    if not expected:
        assert (result.returncode, result.failure_kind, result.detail) == (
            2, "invalid_provider", "generation_only")


def test_cc_translation_exact_label_stays_providers_only():
    spec = _direct_spec()
    assert policy.direct_label_allowed("CC_TRANSLATION") is False
    request = DispatchRequest("CC_TRANSLATION", "synthetic", (spec,))
    with mock.patch.object(direct_http, "direct_settings_from_env", return_value=object()), \
            mock.patch.object(direct_http, "complete_chat_once", return_value="ok"):
        assert call_agent(spec, request, timeout=5, env={}).returncode == 0
    with pytest.raises(LlmError):
        _request_checks(request, {})


@pytest.mark.parametrize("prefix", ["CORNER", "IMPROVE"])
def test_cli_and_direct_mixed_chain_rejected_for_new_lanes(prefix):
    direct = _direct_spec().raw
    for raw in (f"opencode:x,{direct}", f"{direct},opencode:x"):
        with pytest.raises(LlmError):
            policy.parse_agents(raw, {})
        with pytest.raises(LlmError):
            _request_checks(
                DispatchRequest(f"{prefix}:x", "synthetic",
                                (AgentSpec("opencode:x", "opencode", "x"), _direct_spec())), {})


@pytest.mark.parametrize("env", [{}, {"RADIO_CODEX_TIMEOUT": "123",
                                      "AI_RADIO_QUEUE_MAX_WAIT_SEC": "77",
                                      "RADIO_AGENT_BACKOFF_SEC": "4321"}])
@pytest.mark.parametrize("label", ["CORNER:x", "IMPROVE:x"])
def test_corner_improve_defaults_match_radio(label, env):
    spec = AgentSpec("opencode:x", "opencode", "x")
    assert policy.provider_timeout(label, spec, None, env) == policy.provider_timeout(
        "RADIO:x", spec, None, env)
    assert policy.queue_max_wait(label, env) == policy.queue_max_wait("RADIO:x", env)
    assert model_backoff_seconds(spec, label, env) == model_backoff_seconds(spec, "RADIO:x", env)


def test_radio_like_default_values_are_pinned():
    spec = AgentSpec("opencode:x", "opencode", "x")
    for label in ("CORNER:x", "IMPROVE:x"):
        assert policy.provider_timeout(label, spec, None, {}) == 240
        assert policy.queue_max_wait(label, {}) == 300
        assert model_backoff_seconds(spec, label, {}) == 18000
    # The global cap still wins over the RADIO-like default.
    assert policy.queue_max_wait("IMPROVE:x", {"AI_GENERATION_QUEUE_MAX_WAIT_SEC": "9"}) == 9


def test_failure_backoff_scope_matches_shell_lane_separation():
    from docich.llm.backoff import failure_backoff_scope

    assert failure_backoff_scope("RADIO:theme:prepass") == "radio_prepass"
    assert failure_backoff_scope("radio:news:PREPASS") == "radio_prepass"
    assert failure_backoff_scope("RADIO:theme") == "radio_main"
    assert failure_backoff_scope("COMMENT") == "default"
    assert failure_backoff_scope("CORNER:x") == "default"
    assert failure_backoff_scope("IMPROVE:x") == "default"


def test_research_lane_keeps_legacy_defaults():
    spec = AgentSpec("opencode:x", "opencode", "x")
    assert policy.provider_timeout("RESEARCH:x", spec, None, {}) == 300
    assert policy.queue_max_wait("RESEARCH:x", {}) == 0
    assert model_backoff_seconds(spec, "RESEARCH:x", {}) == 600


def test_opencode_session_titles_for_new_lanes():
    assert _opencode_session_title("CORNER:x") == "docich:corner"
    assert _opencode_session_title("IMPROVE:x") == "docich:improvement"
    assert _opencode_session_title("RADIO:x") == "docich:radio_main"


# --- direct_chain -------------------------------------------------------------

def test_direct_chain_accepts_allowlisted_models():
    raw = _direct_spec().raw
    assert policy.direct_chain(raw, {}, max_agents=2) == raw
    cf = sorted(direct_http.DIRECT_CHAT_MODELS["cloudflare"])[0]
    cf_raw = "cloudflare-api:" + cf.removeprefix("@")
    assert policy.direct_chain(f"{raw},{cf_raw}", {}, max_agents=2) == f"{raw},{cf_raw}"


@pytest.mark.parametrize("raw,max_agents", [
    ("openrouter-api:not/in-the-allowlist", 8),   # model outside the allowlist
    ("opencode:x", 8),                            # CLI provider
    ("", 8),                                      # empty (parse_agents error)
    ("{direct},{direct}", 1),                     # over the limit
])
def test_direct_chain_rejects_with_value_error(raw, max_agents):
    raw = raw.replace("{direct}", _direct_spec().raw)
    with pytest.raises(ValueError, match="invalid_config"):
        policy.direct_chain(raw, {}, max_agents=max_agents)


def test_direct_chain_rejects_cli_mixed_in():
    with pytest.raises(ValueError, match="invalid_config"):
        policy.direct_chain(f"{_direct_spec().raw},opencode:x", {}, max_agents=8)


def test_direct_chain_zero_limit_is_invalid():
    with pytest.raises(ValueError, match="invalid_config"):
        policy.direct_chain(_direct_spec().raw, {}, max_agents=0)


def test_direct_chain_missing_profile_is_value_error_not_key_error(monkeypatch):
    spec = _direct_spec()
    reduced = {k: v for k, v in direct_http.DIRECT_CHAT_MODELS.items() if k != "openrouter"}
    monkeypatch.setattr(direct_http, "DIRECT_CHAT_MODELS", reduced)
    with pytest.raises(ValueError, match="invalid_config"):
        policy.direct_chain(spec.raw, {}, max_agents=8)


# --- local remnant ------------------------------------------------------------

def test_local_spec_resolved_model_falls_back_to_raw():
    assert AgentSpec(raw="local:x", provider="local", model="x").resolved_model == "local:x"


# --- dispatch integration -----------------------------------------------------

def test_improve_label_uses_improve_queue_lane(tmp_path):
    state = tmp_path / "state"
    env = {"DOCICH_LLM_STATE_DIR": str(state), "AI_BACKOFF_DIR": str(tmp_path / "bo"),
           "AI_FAIL_STREAK_DIR": str(tmp_path / "st"), "DOCICH_LLM_STATS_DIR": str(tmp_path / "stats")}
    queue = state / "generation_queue"
    seen = {}

    def caller(spec, request, timeout, provider_env):
        # The queue lock is a directory held only while the provider runs.
        seen["improve"] = (queue / "improve").is_dir()
        seen["radio"] = (queue / "radio").exists()
        return ProviderResult(0, output="answer")

    spec = AgentSpec("opencode:x", "opencode", "x")
    result = Dispatcher(env=env, provider_caller=caller).dispatch(
        DispatchRequest("IMPROVE:x", "synthetic", (spec,)))
    assert isinstance(result, DispatchResult) and result.returncode == 0
    assert seen == {"improve": True, "radio": False}


def test_radio_improve_gate_holds_radio_only(tmp_path):
    """The legacy gate protects live RADIO generation from the Soren improve job.

    IMPROVE:/CORNER: labels (including the three migrated improvement callers)
    are not held behind it; only RADIO labels wait for the running job.
    """

    import json
    import os
    import time

    from docich.llm.dispatch import _radio_improve_gate

    state = tmp_path / "improve_state.json"
    state.write_text(
        json.dumps({"status": "running", "pid": os.getpid(), "started_at": time.time()}),
        encoding="utf-8",
    )
    env = {"IMPROVE_STATE_FILE": str(state), "AI_GENERATION_QUEUE_WAIT_SEC": "1"}
    spec = AgentSpec("opencode:x", "opencode", "x")
    expired = time.monotonic() - 1.0  # a held label gives up at once instead of sleeping

    def gate(label: str) -> bool:
        return _radio_improve_gate(DispatchRequest(label, "synthetic", (spec,)), env, expired)

    assert gate("RADIO:x") is False
    for label in ("IMPROVE:paper-improve", "IMPROVE:nethack-improve",
                  "IMPROVE:retro-improve", "CORNER:mystery",
                  "CORNER:paper-script", "CORNER:tsuitate-review",
                  "IMPROVE:market-stocks-selector"):
        assert gate(label) is True


# --- run_ai env ---------------------------------------------------------------

def test_run_ai_gate_and_dispatch_use_the_passed_env(tmp_path, monkeypatch):
    prompt = tmp_path / "p.txt"
    prompt.write_text("hello\n", encoding="utf-8")
    monkeypatch.delenv("DOCICH_ALLOW_REAL_AI", raising=False)
    captured = {}

    def fake_run_prompt(g, **kwargs):
        captured.update(kwargs)
        return DispatchResult(0, output="x", last_agent="opencode:x")

    monkeypatch.setattr(ai_generate, "run_prompt", fake_run_prompt)
    env = {"DOCICH_ALLOW_REAL_AI": "1"}
    rc, _detail = ai_generate.run_ai(
        None, label="COMMENT:x", agents="opencode:x", prompt_file=prompt, env=env)
    assert rc == 0
    assert captured["env"] is env

    # Without the env override the process environment is still the gate.
    with pytest.raises(ai_generate.AiError):
        ai_generate.run_ai(None, label="COMMENT:x", agents="opencode:x", prompt_file=prompt)
    with pytest.raises(ai_generate.AiError):
        ai_generate.run_ai(None, label="COMMENT:x", agents="opencode:x", prompt_file=prompt,
                           env={})


# --- caller labels / webui hint -----------------------------------------------

def test_improve_callers_use_improve_prefix():
    from docich.trading import paper_improve

    assert paper_improve.IMPROVE_LABEL == "IMPROVE:paper-improve"
    assert 'label="IMPROVE:retro-improve"' in (ROOT / "src/docich/corner_improve.py").read_text(encoding="utf-8")
    assert 'label="IMPROVE:nethack-improve"' in (ROOT / "src/docich/nethack_daily_improve.py").read_text(encoding="utf-8")


def test_phase3_migrated_labels_are_pinned():
    """Phase 3: corner callers moved to CORNER:, market labs to IMPROVE:."""
    from docich import (mystery_narration, new_corner_production,
                        research_paper_draft, trpg_generation, trpg_narration,
                        tsuitate_narration)
    from docich.trading import corner_script, paper_ai_canary

    assert mystery_narration.NARRATION_LABEL == "CORNER:mystery-narration"
    assert new_corner_production.LABEL == "CORNER:new-corner-draft"
    assert research_paper_draft.LABEL == "CORNER:paper-corner-draft"
    assert research_paper_draft.REPAIR_LABEL == "CORNER:paper-corner-draft-repair"
    assert corner_script.SCRIPT_LABEL == "CORNER:paper-script"
    assert corner_script.NEXT_SCRIPT_LABEL == "CORNER:paper-next"
    assert paper_ai_canary.CANARY_LABEL == "CORNER:paper-canary"
    assert trpg_generation.GENERATION_LABEL == "CORNER:trpg-scenario"
    assert trpg_narration.NARRATION_LABEL == "CORNER:trpg-narration"
    assert tsuitate_narration.REVIEW_LABEL == "CORNER:tsuitate-review"
    assert tsuitate_narration.CHUNK_LABEL == tsuitate_narration.REVIEW_LABEL

    # Inline labels (no exported constant) are pinned at their call sites.
    def source(*parts):
        return (ROOT / "src/docich").joinpath(*parts).read_text(encoding="utf-8")

    assert 'label="CORNER:flyhome-closing"' in source("external_video_closing.py")
    assert 'label="CORNER:jiji-news-briefing"' in source("jiji_news_briefing.py")
    assert 'label=f"IMPROVE:market-{book.market}"' in source(
        "trading/markets/lab.py")
    assert 'label="IMPROVE:market-stocks-selector"' in source(
        "trading/markets/selector_lab.py")


def test_webui_chain_hint_knows_new_lanes():
    from docich.webui import _label_chain_hint

    assert _label_chain_hint("CORNER:mystery") == "(corner config)"
    assert _label_chain_hint("IMPROVE:paper-improve") == "(corner config)"
    assert _label_chain_hint("RADIO:x") == "RADIO_AGENTS"
