from pathlib import Path
import stat
import sys
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich.llm.contracts import DispatchRequest  # noqa: E402
from docich.llm.direct_http import DirectChatRateLimit, DirectChatSettings  # noqa: E402
from docich.llm.policy import parse_agents  # noqa: E402
from docich.llm.providers import call_agent  # noqa: E402

TRANSPORT = "docich.llm.direct_http.complete_chat_once"


def _request(spec):
    return DispatchRequest(label="COMMENT:test", prompt="safe prompt", agents=(spec,))


def _script(root: Path, body: str) -> Path:
    path = root / "provider.py"
    path.write_text("#!/usr/bin/env python3\n" + body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def test_codex_spec_is_rejected_before_any_process():
    import pytest
    from docich.llm.contracts import AgentSpec, LlmError
    with pytest.raises(LlmError): parse_agents("codex:fixture")
    spec = AgentSpec(raw="codex:fixture", provider="codex", model="fixture")
    with mock.patch("docich.llm.providers._process") as process:
        assert call_agent(spec, _request(spec), timeout=5, env={}).failure_kind == "provider_removed"
        process.assert_not_called()


def test_opencode_retries_transient_failure_but_returns_clean_output(tmp_path):
    count_file = tmp_path / "count"
    script = _script(
        tmp_path,
        """
import os, pathlib, sys
path = pathlib.Path(os.environ['COUNT_FILE'])
count = int(path.read_text() or '0') + 1 if path.exists() else 1
path.write_text(str(count))
if count == 1:
    sys.stderr.write('temporary provider failure')
    raise SystemExit(1)
print('<analysis>hidden</analysis><final>usable</final>')
""",
    )
    spec = parse_agents("opencode:fixture")[0]
    env = {
        "OPENCODE_BIN": str(script),
        "COUNT_FILE": str(count_file),
        "OPENCODE_ABORT_RETRY": "1",
        "OPENCODE_ABORT_RETRY_WAIT_SEC": "0",
    }
    result = call_agent(spec, _request(spec), timeout=5, env=env)

    assert result.returncode == 0
    assert result.output == "usable"
    assert count_file.read_text(encoding="utf-8") == "2"


def test_opencode_uses_fixed_session_title_without_persisting_raw_label():
    spec = parse_agents("opencode:fixture")[0]
    request = DispatchRequest(
        label="COMMENT:private-topic",
        prompt="safe prompt",
        agents=(spec,),
    )
    with mock.patch(
        "docich.llm.providers._process",
        return_value=(0, "<final>usable</final>", ""),
    ) as process:
        result = call_agent(
            spec,
            request,
            timeout=5,
            env={"OPENCODE_BIN": "/tmp/fake-opencode", "OPENCODE_ABORT_RETRY": "0"},
        )

    assert result.returncode == 0
    command = process.call_args.args[0]
    title_index = command.index("--title")
    assert command[title_index + 1] == "docich:comment"
    assert "COMMENT:private-topic" not in command
    assert command[-1] == "safe prompt"


def test_opencode_session_title_buckets_are_fixed():
    from docich.llm.providers import _opencode_session_title

    cases = {
        "COMMENT:user-provided": "docich:comment",
        "IMPROVEMENT:secret": "docich:improvement",
        "PROBE:slot-1": "docich:probe",
        "RADIO:RESEARCH:topic": "docich:radio_prepass",
        "JIJI:news": "docich:radio_main",
        "UNKNOWN:private": "docich:other",
    }
    for label, expected in cases.items():
        assert _opencode_session_title(label) == expected


def test_provider_rate_limit_is_normalized_to_rc_79(tmp_path):
    script = _script(
        tmp_path,
        """
import sys
sys.stderr.write('429 rate limit exceeded')
raise SystemExit(7)
""",
    )
    spec = parse_agents("opencode:fixture")[0]
    result = call_agent(
        spec,
        _request(spec),
        timeout=5,
        env={"OPENCODE_BIN": str(script), "OPENCODE_ABORT_RETRY": "1"},
    )

    assert result.returncode == 79
    assert result.failure_kind == "rate_limit"
    assert result.detail == "rate_limit"


def test_direct_chat_specs_preserve_legacy_cli_and_use_explicit_profiles():
    for provider, model, key, extra in [
        ("openrouter", "openai/gpt-4.1-nano", "OPENROUTER_API_KEY", {
            "DOCICH_CHAT_OPENROUTER_UPSTREAM": "openai", "DOCICH_CHAT_OPENROUTER_BILLING_MODE": "credits_only"}),
        ("vercel", "openai/gpt-4.1-nano", "AI_GATEWAY_API_KEY", {
            "DOCICH_CHAT_VERCEL_UPSTREAM": "openai", "DOCICH_CHAT_VERCEL_BILLING_MODE": "credits_only"}),
        ("cloudflare", "cf/meta/llama-3.1-8b-instruct-fp8-fast", "CLOUDFLARE_API_TOKEN", {
            "DOCICH_CHAT_CLOUDFLARE_ACCOUNT_ID": "a" * 32}),
        ("amd", "DeepSeek-V4.1-Flash", "AMD_API_KEY", {
            "DOCICH_CHAT_AMD_UPSTREAM": "https://amd.example.test/v1"}),
    ]:
        spec = parse_agents(provider + "-api:" + model)[0]
        long_json = '{"reply": "' + "長文" * 600 + '"}'
        with mock.patch(TRANSPORT, return_value=long_json) as answer, \
                mock.patch("docich.llm.providers._process") as cli:
            result = call_agent(spec, _request(spec), timeout=90, env={key: "SYNTHETIC_KEY", **extra})
            assert result.returncode == 0 and result.output == long_json
            args = answer.call_args.args
            assert type(args[0]) is DirectChatSettings and args[0].provider == provider
            assert args[0].api_key == "SYNTHETIC_KEY"
            assert args[0].model == ("@" + model if provider == "cloudflare" else model)
            assert args[1] == [{"role": "user", "content": "safe prompt"}]
            # 90 s fits under the generation ceiling (120 s) and is passed through.
            assert args[2] == 90 and answer.call_args.kwargs == {"raw_reply": True,
                                                                  "limits": "generation"}
            assert answer.call_count == 1
            cli.assert_not_called()
        with mock.patch(TRANSPORT, return_value="radio direct") as answer:
            request = DispatchRequest(label="RADIO:paper-script", prompt="safe", agents=(spec,))
            result = call_agent(spec, request, timeout=5, env={key: "SYNTHETIC_KEY", **extra})
            assert result.returncode == 0 and result.output == "radio direct"
            assert answer.call_count == 1
        for label in ("COMMENT:RESEARCH", "COMMENT:PREPASS", "RADIO:RESEARCH", "IMPROVE:PREPASS"):
            with mock.patch(TRANSPORT) as answer:
                request = DispatchRequest(label=label, prompt="safe", agents=(spec,))
                assert call_agent(spec, request, timeout=5, env={key: "SYNTHETIC_KEY", **extra}).returncode != 0
                answer.assert_not_called()
    legacy = parse_agents("openrouter:fixture")[0]
    with mock.patch("docich.llm.providers._process", return_value=(0, "legacy", "")) as cli:
        assert call_agent(legacy, _request(legacy), timeout=5, env={"OPENCODE_ABORT_RETRY": "0"}).output == "legacy"
        assert "--model" in cli.call_args.args[0]


def test_direct_chat_configuration_failure_and_rate_limit_never_start_cli():
    spec = parse_agents("openrouter-api:openai/gpt-4.1-nano")[0]
    env = {"OPENROUTER_API_KEY": "SYNTHETIC_KEY", "DOCICH_CHAT_OPENROUTER_UPSTREAM": "openai",
           "DOCICH_CHAT_OPENROUTER_BILLING_MODE": "credits_only"}
    with mock.patch(TRANSPORT) as answer, mock.patch("docich.llm.providers._process") as cli:
        for extra in ({"OPENROUTER_API_KEY": ""}, {"DOCICH_CHAT_OPENROUTER_UPSTREAM": "a,b"},
                      {"DOCICH_CHAT_OPENROUTER_BILLING_MODE": ""}):
            assert call_agent(spec, _request(spec), timeout=5, env={**env, **extra}).returncode != 0
        answer.assert_not_called(); cli.assert_not_called()
    with mock.patch(TRANSPORT, side_effect=DirectChatRateLimit("LLM rate limited")) as answer, \
            mock.patch("docich.llm.providers._process") as cli:
        result = call_agent(spec, _request(spec), timeout=5, env=env)
        assert result.returncode == 79 and result.failure_kind == "rate_limit"
        assert answer.call_count == 1; cli.assert_not_called()
    import pytest
    from docich.llm.contracts import LlmError
    with pytest.raises(LlmError):
        parse_agents("openrouter-api:openai/gpt-4.1-nano,opencode:fixture")
    with pytest.raises(LlmError):
        parse_agents("openrouter-api:openai/gpt-4.1-nano,local:fixture")
    assert len(parse_agents("openrouter-api:openai/gpt-4.1-nano,vercel-api:openai/gpt-4.1-nano")) == 2


def test_direct_chat_valid_reply_about_429_is_not_a_rate_limit():
    spec = parse_agents("openrouter-api:openai/gpt-4.1-nano")[0]
    env = {"OPENROUTER_API_KEY": "SYNTHETIC_KEY", "DOCICH_CHAT_OPENROUTER_UPSTREAM": "openai",
           "DOCICH_CHAT_OPENROUTER_BILLING_MODE": "credits_only"}
    text = "HTTP 429 means too many requests; unauthorized means the API key is invalid."
    with mock.patch(TRANSPORT, return_value=text):
        result = call_agent(spec, _request(spec), timeout=5, env=env)
    assert result.returncode == 0 and result.output == text


def test_direct_model_variants_and_virtual_models_fail_before_worker():
    cases = [("openrouter-api:openai/gpt-4.1-nano:online", "OPENROUTER_API_KEY", {
                 "DOCICH_CHAT_OPENROUTER_UPSTREAM": "openai", "DOCICH_CHAT_OPENROUTER_BILLING_MODE": "credits_only"}),
             ("vercel-api:vmc/abc-123", "AI_GATEWAY_API_KEY", {
                 "DOCICH_CHAT_VERCEL_UPSTREAM": "openai", "DOCICH_CHAT_VERCEL_BILLING_MODE": "credits_only"})]
    for raw, key, extra in cases:
        spec = parse_agents(raw)[0]
        with mock.patch(TRANSPORT) as answer, mock.patch("docich.llm.providers._process") as cli:
            assert call_agent(spec, _request(spec), timeout=5, env={key: "SYNTHETIC_KEY", **extra}).returncode != 0
            answer.assert_not_called(); cli.assert_not_called()


def test_direct_adapter_model_must_match_agent_before_key_or_worker():
    from docich.llm.contracts import AgentSpec
    spec = AgentSpec("openrouter-api:openai/gpt-4.1-nano", "openrouter-api", "openai/gpt-6-luna")
    with mock.patch("docich.llm.direct_http.read_secret") as key, mock.patch(TRANSPORT) as answer:
        assert call_agent(spec, _request(spec), timeout=5, env={}).returncode != 0
        key.assert_not_called(); answer.assert_not_called()


def test_cc_translation_label_reaches_transport_and_only_exact_prefix_is_admitted():
    # Real _direct_chat gate; only the transport (complete_chat_once) is replaced.
    spec = parse_agents("vercel-api:openai/gpt-4.1-nano")[0]
    env = {"AI_GATEWAY_API_KEY": "SYNTHETIC_KEY", "DOCICH_CHAT_VERCEL_UPSTREAM": "openai",
           "DOCICH_CHAT_VERCEL_BILLING_MODE": "credits_only"}
    from docich.llm.contracts import DispatchRequest
    def request(label):
        return DispatchRequest(label=label, prompt="synthetic chunk", agents=(spec,))
    with mock.patch(TRANSPORT, return_value="translated") as answer:
        result = call_agent(spec, request("CC_TRANSLATION"), timeout=5, env=env)
        assert result.returncode == 0 and result.output == "translated"
        assert answer.call_count == 1
    for label in ("cc-translation", "CC_TRANSLATION_FOO", "CC_TRANSLATION2", "CC_TRANSLATION_RESEARCH",
                  "CC_TRANSLATION-PREPASS", "cc_translation", "CC_TRANSLATION "):
        with mock.patch(TRANSPORT) as answer:
            result = call_agent(spec, request(label), timeout=5, env=env)
            assert (result.returncode, result.failure_kind) == (2, "invalid_provider"), label
            answer.assert_not_called()


def test_sarashina_profile_routes_only_to_fixed_endpoint_and_fails_fast_otherwise():
    from docich.llm.contracts import DispatchRequest, LlmError
    spec = parse_agents("sarashina-api:sarashina3-nano")[0]
    good = {"SARASHINA_RELAY_TOKEN": "SYNTHETIC_KEY",
            "DOCICH_CHAT_SARASHINA_UPSTREAM": "https://sarashina.example.test/"}
    request = DispatchRequest(label="CC_TRANSLATION", prompt="synthetic chunk", agents=(spec,))
    with mock.patch(TRANSPORT, return_value="translated") as answer:
        result = call_agent(spec, request, timeout=5, env=good)
        assert result.returncode == 0 and result.output == "translated"
        settings = answer.call_args.args[0]
        assert (settings.base_url, settings.provider, settings.api_key, settings.model) == (
            "https://sarashina.example.test", "sarashina", "SYNTHETIC_KEY", "sarashina3-nano")
        assert (settings.upstream, settings.billing_mode) == ("", "")
    bad_envs = (
        {**good, "DOCICH_CHAT_SARASHINA_UPSTREAM": ""},
        {**good, "SARASHINA_RELAY_TOKEN": ""},
        {**good, "DOCICH_CHAT_SARASHINA_UPSTREAM": "http://sarashina.example.test"},
        {**good, "DOCICH_CHAT_SARASHINA_UPSTREAM": "https://user:pw@sarashina.example.test"},
        {**good, "DOCICH_CHAT_SARASHINA_UPSTREAM": "https://sarashina.example.test/?x=1"},
    )
    for env in bad_envs:
        with mock.patch(TRANSPORT) as answer, mock.patch("docich.llm.providers._process") as cli:
            assert call_agent(spec, request, timeout=5, env=env).returncode != 0
            answer.assert_not_called(); cli.assert_not_called()
    retired = parse_agents("sarashina-api:sarashina3-translate")[0]
    with mock.patch(TRANSPORT) as answer:
        assert call_agent(retired, DispatchRequest(label="CC_TRANSLATION", prompt="x", agents=(retired,)),
                          timeout=5, env=good).returncode != 0
        answer.assert_not_called()
    import pytest
    with pytest.raises(LlmError):
        parse_agents("sarashina-api:sarashina3-nano,opencode:fixture")
    from docich.cc_translation_adapter import parse_upstream
    assert parse_upstream("sarashina-api:sarashina3-nano").provider == "sarashina-api"


def _seen_amd_key(tmp_path, provider, *, mode=0o600, extra_env=None):
    """Run a fake opencode and report the AMD_API_KEY it received."""
    from docich.llm.contracts import AgentSpec

    config = tmp_path / ".config"
    config.mkdir(exist_ok=True)
    env_file = config / "soren-litellm.env"
    env_file.write_text('OPENCODE_GO_API_KEY=other\nAMD_API_KEY="fixture-amd-key"\n', encoding="utf-8")
    env_file.chmod(mode)
    script = _script(tmp_path, "import os\nprint('key=' + os.environ.get('AMD_API_KEY', 'missing'))\n")
    spec = AgentSpec(raw=f"{provider}:fixture", provider=provider, model="fixture")
    env = {"OPENCODE_BIN": str(script), "HOME": str(tmp_path), **(extra_env or {})}
    with mock.patch.dict("os.environ", {}, clear=False) as ambient:
        ambient.pop("AMD_API_KEY", None)
        result = call_agent(spec, _request(spec), timeout=10, env=env)
    assert result.returncode == 0
    return result.output.strip().removeprefix("key=")


def test_amd_call_reads_key_from_owner_env_file(tmp_path):
    assert _seen_amd_key(tmp_path, "amd") == "fixture-amd-key"


def test_amd_key_is_not_given_to_other_providers(tmp_path):
    assert _seen_amd_key(tmp_path, "opencode-go") == "missing"


def test_amd_key_from_environment_wins_over_file(tmp_path):
    assert _seen_amd_key(tmp_path, "amd", extra_env={"AMD_API_KEY": "from-env"}) == "from-env"


def test_amd_key_file_readable_by_others_is_ignored(tmp_path):
    assert _seen_amd_key(tmp_path, "amd", mode=0o644) == "missing"


# --- 多段 Direct HTTP チェーン: amd-api -> opencode-go-api -> cloudflare-api (ADR 0008) ---

DIRECT_CHAIN = ("amd-api:DeepSeek-V4.1-Flash,opencode-go-api:deepseek-v4.1-flash,"
                "cloudflare-api:cf/meta/llama-3.1-8b-instruct-fp8-fast")


def _direct_chain_env(tmp_path):
    # Synthetic values only; the HTTP transport is replaced in every test below.
    return {
        "DOCICH_LLM_STATE_DIR": str(tmp_path / "llm"),
        "AI_GENERATION_QUEUE_ENABLED": "0",
        "DOCICH_CHAT_AMD_UPSTREAM": "https://amd.example.test/v1",
        "AMD_API_KEY": "SYNTHETIC_AMD",
        "OPENCODE_GO_API_KEY": "SYNTHETIC_GO",
        "CLOUDFLARE_API_TOKEN": "SYNTHETIC_CF",
        "DOCICH_CHAT_CLOUDFLARE_ACCOUNT_ID": "0" * 32,
    }


def test_three_stage_direct_chain_parses_and_cli_mixing_stays_rejected():
    import pytest
    from docich.llm.contracts import LlmError
    from docich.llm.policy import direct_chain

    specs = parse_agents(DIRECT_CHAIN, {})
    assert [(spec.provider, spec.model) for spec in specs] == [
        ("amd-api", "DeepSeek-V4.1-Flash"), ("opencode-go-api", "deepseek-v4.1-flash"),
        ("cloudflare-api", "cf/meta/llama-3.1-8b-instruct-fp8-fast")]
    assert direct_chain(DIRECT_CHAIN, {}, max_agents=3) == DIRECT_CHAIN
    for mixed in ("opencode-go-api:deepseek-v4.1-flash,opencode-go:deepseek-v4.1-flash",
                  "amd:DeepSeek-V4.1-Flash,opencode-go-api:deepseek-v4.1-flash",
                  "opencode-go-api:deepseek-v4.1-flash,codex"):
        with pytest.raises(LlmError):
            parse_agents(mixed, {})
    for unknown in ("opencode-go-api:longcat-2.5-preview-free", "opencode-go-api:auto"):
        with pytest.raises(ValueError):
            direct_chain(unknown, {}, max_agents=3)


def test_opencode_go_api_never_starts_the_cli_and_fails_closed_without_key():
    spec = parse_agents("opencode-go-api:deepseek-v4.1-flash")[0]
    with mock.patch("docich.llm.providers._process") as cli, mock.patch(TRANSPORT) as answer:
        result = call_agent(spec, _request(spec), timeout=5, env={})
    assert (result.returncode, result.failure_kind) == (1, "provider_failed")
    cli.assert_not_called(); answer.assert_not_called()

    with mock.patch("docich.llm.providers._process") as cli, \
            mock.patch(TRANSPORT, return_value="go reply") as answer:
        result = call_agent(spec, _request(spec), timeout=5, env={"OPENCODE_GO_API_KEY": "SYNTHETIC_GO"})
    assert (result.returncode, result.output) == (0, "go reply")
    cli.assert_not_called()
    settings = answer.call_args.args[0]
    assert (settings.provider, settings.model, settings.base_url) == (
        "opencode-go", "deepseek-v4.1-flash", "https://opencode.ai/zen/go/v1")


def test_dispatcher_falls_back_through_the_three_direct_stages_and_records_backoff(tmp_path):
    from docich.ai_generate import run_prompt
    from docich.llm.backoff import BackoffStore
    from docich.llm.direct_http import DirectChatError

    env = {**_direct_chain_env(tmp_path), "DOCICH_ALLOW_REAL_AI": "1"}
    seen = []

    def transport(settings, messages, timeout, **_kwargs):
        seen.append(settings.provider)
        if settings.provider == "amd":
            raise DirectChatRateLimit("synthetic 429")
        if settings.provider == "opencode-go":
            raise DirectChatError("synthetic outage")
        return "cloudflare reply"

    with mock.patch("docich.llm.providers._process") as cli, mock.patch(TRANSPORT, side_effect=transport):
        result = run_prompt(None, label="CORNER:test", agents=DIRECT_CHAIN,
                            prompt_text="synthetic", env=env)
    cli.assert_not_called()
    assert seen == ["amd", "opencode-go", "cloudflare"]
    assert (result.returncode, result.output) == (0, "cloudflare reply")
    assert result.last_agent == "cloudflare-api:cf/meta/llama-3.1-8b-instruct-fp8-fast"
    assert (result.attempted, result.skipped) == (3, 0)

    store = BackoffStore(
        tmp_path / "llm" / "backoff",
        tmp_path / "llm" / "failure_streak",
        tmp_path / "llm" / "failure_backoff",
    )
    amd, go, cloudflare = parse_agents(DIRECT_CHAIN, {})
    assert store.remaining(amd) > 0         # 429 -> rate-limit backoff
    assert store.remaining(go) == 0         # generic failure is scoped, not rate-limit global
    assert store.failure_remaining(go, "CORNER:test") > 0
    assert store.failure_remaining(go, "RADIO:test") == 0
    assert store.remaining(cloudflare) == 0

    # The next call skips the backed-off stages and goes straight to stage 3.
    seen.clear()
    with mock.patch("docich.llm.providers._process"), mock.patch(TRANSPORT, side_effect=transport):
        again = run_prompt(None, label="CORNER:test", agents=DIRECT_CHAIN,
                           prompt_text="synthetic", env=env)
    assert seen == ["cloudflare"]
    assert (again.returncode, again.attempted, again.skipped) == (0, 1, 2)


def test_dispatcher_reports_rate_limit_when_every_direct_stage_fails(tmp_path):
    from docich.ai_generate import run_prompt
    from docich.llm.direct_http import DirectChatError

    env = {**_direct_chain_env(tmp_path), "DOCICH_ALLOW_REAL_AI": "1"}

    def transport(settings, messages, timeout, **_kwargs):
        if settings.provider == "opencode-go":
            raise DirectChatRateLimit("synthetic 429")
        raise DirectChatError("synthetic outage")

    with mock.patch(TRANSPORT, side_effect=transport) as answer:
        result = run_prompt(None, label="CORNER:test", agents=DIRECT_CHAIN,
                            prompt_text="synthetic", env=env)
    assert answer.call_count == 3
    assert (result.returncode, result.failure_kind, result.attempted) == (1, "rate_limit", 3)


# --- 汎用生成は "generation" 上限、切れた応答は固定分類 "truncated" ----------------

def _sarashina_env():
    return {"SARASHINA_RELAY_TOKEN": "SYNTHETIC_KEY",
            "DOCICH_CHAT_SARASHINA_UPSTREAM": "https://sarashina.example.test"}


def test_direct_chat_requests_generation_limits_for_every_lane_and_cc_translation():
    spec = parse_agents("sarashina-api:sarashina3-nano")[0]
    long_prompt = "資料" * 20000  # over the old 32 KiB request cap
    for label in ("COMMENT:test", "RADIO:test", "CORNER:test", "IMPROVE:test", "CC_TRANSLATION"):
        request = DispatchRequest(label=label, prompt=long_prompt, agents=(spec,))
        with mock.patch(TRANSPORT, return_value="x" * 6000) as answer:
            result = call_agent(spec, request, timeout=5, env=_sarashina_env())
        assert (result.returncode, len(result.output)) == (0, 6000), label
        assert answer.call_args.kwargs == {"raw_reply": True, "limits": "generation"}, label
        assert answer.call_args.args[1] == [{"role": "user", "content": long_prompt}]


def test_direct_chat_forwards_an_explicit_output_token_cap():
    spec = parse_agents("sarashina-api:sarashina3-nano")[0]
    request = DispatchRequest(label="CORNER:test", prompt="safe prompt", agents=(spec,), max_tokens=123)
    with mock.patch(TRANSPORT, return_value="ok") as answer:
        result = call_agent(spec, request, timeout=5, env=_sarashina_env())
    assert result.returncode == 0
    assert answer.call_args.kwargs["max_tokens"] == 123
    assert answer.call_args.kwargs["limits"] == "generation"


def test_direct_output_token_contract_matches_the_generation_ceiling():
    from docich.llm.contracts import MAX_DIRECT_OUTPUT_TOKENS
    from docich.llm.direct_http import GENERATION_LIMITS
    assert MAX_DIRECT_OUTPUT_TOKENS == GENERATION_LIMITS.max_tokens


def test_direct_chat_clamps_its_timeout_to_the_generation_ceiling():
    from docich.llm.direct_http import GENERATION_LIMITS
    spec = parse_agents("sarashina-api:sarashina3-nano")[0]
    for timeout, expected in ((90, 90.0), (120, 120.0), (240, 240.0), (300, GENERATION_LIMITS.max_timeout_sec)):
        with mock.patch(TRANSPORT, return_value="ok") as answer:
            result = call_agent(spec, _request(spec), timeout=timeout, env=_sarashina_env())
        assert result.returncode == 0
        assert answer.call_args.args[2] == expected
    assert GENERATION_LIMITS.max_timeout_sec == 240.0


def test_direct_chat_maps_truncation_to_a_fixed_failure_kind():
    from docich.llm.direct_http import DirectChatTruncated
    from docich.llm.dispatch import KNOWN_FAILURE_KINDS
    spec = parse_agents("sarashina-api:sarashina3-nano")[0]
    with mock.patch(TRANSPORT, side_effect=DirectChatTruncated("LLM reply truncated")):
        result = call_agent(spec, _request(spec), timeout=5, env=_sarashina_env())
    assert (result.returncode, result.failure_kind, result.detail, result.output) == (
        1, "truncated", "truncated", "")
    assert "truncated" in KNOWN_FAILURE_KINDS
    # Rate limits keep their own class and code.
    with mock.patch(TRANSPORT, side_effect=DirectChatRateLimit("LLM rate limited")):
        result = call_agent(spec, _request(spec), timeout=5, env=_sarashina_env())
    assert (result.returncode, result.failure_kind) == (79, "rate_limit")


def test_dispatcher_records_truncation_and_falls_back(tmp_path):
    import json
    from docich.llm.direct_http import DirectChatTruncated
    from docich.llm.dispatch import Dispatcher

    chain = parse_agents("sarashina-api:sarashina3-nano,sarashina-api:sarashina3-mini")
    env = {**_sarashina_env(), "DOCICH_LLM_STATE_DIR": str(tmp_path), "AI_GENERATION_QUEUE_ENABLED": "0"}

    def transport(settings, messages, timeout, **_kwargs):
        if settings.model == "sarashina3-nano":
            raise DirectChatTruncated("LLM reply truncated")
        return "second stage"

    with mock.patch(TRANSPORT, side_effect=transport):
        result = Dispatcher(env=env).dispatch(DispatchRequest("CORNER:test", "synthetic", chain))
    assert (result.returncode, result.output, result.last_agent) == (
        0, "second stage", "sarashina-api:sarashina3-mini")
    events = [json.loads(line) for path in (tmp_path / "stats").glob("*")
              for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert any(event.get("event") == "failure" and event.get("failure_kind") == "truncated"
               and event.get("agent") == "sarashina-api:sarashina3-nano" for event in events)


# --- Direct HTTP: 未設定の値だけをオーナー管理ファイルから補完する ---
# 値はすべて合成。HTTP 送信は TRANSPORT の差し替えで止める。

AMD_SPEC = "amd-api:DeepSeek-V4.1-Flash"
GO_SPEC = "opencode-go-api:deepseek-v4.1-flash"
CF_SPEC = "cloudflare-api:cf/meta/llama-3.1-8b-instruct-fp8-fast"
CF_ACCOUNT = "a" * 32
_DIRECT_NAMES = ("AMD_API_KEY", "AMD_API_KEY_FILE", "DOCICH_CHAT_AMD_UPSTREAM",
                 "OPENCODE_GO_API_KEY", "OPENCODE_GO_API_KEY_FILE",
                 "DOCICH_CHAT_CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN",
                 "CLOUDFLARE_API_TOKEN_FILE", "OPENROUTER_API_KEY", "AI_GATEWAY_API_KEY",
                 "DOCICH_AMD_ENV_FILE", "DOCICH_SOREN_ENV_FILE", "DOCICH_DIRECT_CHAT_ENV_FILE")


def _owner_file(path: Path, text: str, mode: int = 0o600) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)
    return path


def _owner_files(home: Path, *, litellm=None, soren=None, direct=None, mode=0o600):
    """Owner-managed files at their default places under a synthetic HOME."""
    if litellm is not None:
        _owner_file(home / ".config" / "soren-litellm.env", litellm, mode)
    if soren is not None:
        _owner_file(home / "soren" / ".env", soren, mode)
    if direct is not None:
        _owner_file(home / ".config" / "docich" / "direct-chat.env", direct, mode)


def _direct_call(raw: str, env: dict):
    spec = parse_agents(raw, {})[0]
    with mock.patch.dict("os.environ", {}, clear=False) as ambient:
        for name in _DIRECT_NAMES:
            ambient.pop(name, None)
        before = dict(ambient)
        with mock.patch(TRANSPORT, return_value="direct ok") as answer:
            result = call_agent(spec, _request(spec), timeout=5, env=env)
        assert dict(ambient) == before  # os.environ is never written
    return result, answer


def _sent(answer):
    answer.assert_called_once()
    return answer.call_args.args[0]


LITELLM = ('OPENROUTER_API_KEY=SYNTHETIC_OR\nAI_GATEWAY_API_KEY=SYN_VERCEL\n'
           'OPENCODE_GO_API_KEY=SYN_GO_OLD\nAMD_API_KEY="SYNTHETIC_AMD"\n')
DIRECT = "DOCICH_CHAT_AMD_UPSTREAM=https://amd.example.test/v1\n"


def test_amd_api_fills_key_and_upstream_from_owner_files(tmp_path):
    _owner_files(tmp_path, litellm=LITELLM, direct=DIRECT)
    env = {"HOME": str(tmp_path)}
    result, answer = _direct_call(AMD_SPEC, env)
    assert (result.returncode, result.output) == (0, "direct ok")
    settings = _sent(answer)
    assert (settings.api_key, settings.base_url, settings.model) == (
        "SYNTHETIC_AMD", "https://amd.example.test/v1", "DeepSeek-V4.1-Flash")
    assert env == {"HOME": str(tmp_path)}  # the caller's dict is not changed either


def test_direct_env_copies_only_the_profile_keys(tmp_path):
    from docich.llm.contracts import AgentSpec
    from docich.llm.providers import _direct_env

    _owner_files(tmp_path, litellm=LITELLM, direct=DIRECT,
                 soren="OPENCODE_GO_API_KEY=SYN_GO_NEW\nOPENROUTER_API_KEY=SYNTHETIC_OR\n")
    env = {"HOME": str(tmp_path)}
    amd = _direct_env(AgentSpec(raw=AMD_SPEC, provider="amd-api", model="DeepSeek-V4.1-Flash"), env)
    assert amd == {**env, "AMD_API_KEY": "SYNTHETIC_AMD",
                   "DOCICH_CHAT_AMD_UPSTREAM": "https://amd.example.test/v1"}
    go = _direct_env(AgentSpec(raw=GO_SPEC, provider="opencode-go-api",
                               model="deepseek-v4.1-flash"), env)
    assert go == {**env, "OPENCODE_GO_API_KEY": "SYN_GO_NEW"}


def test_opencode_go_api_reads_soren_env_not_litellm(tmp_path):
    _owner_files(tmp_path, litellm=LITELLM,
                 soren="FOO=bar\nexport OPENCODE_GO_API_KEY='SYN_GO_NEW'\n")
    result, answer = _direct_call(GO_SPEC, {"HOME": str(tmp_path)})
    assert result.returncode == 0
    assert _sent(answer).api_key == "SYN_GO_NEW"


def test_opencode_go_api_never_falls_back_to_litellm_key(tmp_path):
    _owner_files(tmp_path, litellm=LITELLM)  # no soren/.env
    result, answer = _direct_call(GO_SPEC, {"HOME": str(tmp_path)})
    assert (result.returncode, result.failure_kind) == (1, "provider_failed")
    answer.assert_not_called()


def test_cloudflare_api_fills_account_and_token_from_soren_env(tmp_path):
    _owner_files(tmp_path, soren=f"DOCICH_CHAT_CLOUDFLARE_ACCOUNT_ID={CF_ACCOUNT}\n"
                                 "CLOUDFLARE_API_TOKEN=SYNTHETIC_CF\n")
    result, answer = _direct_call(CF_SPEC, {"HOME": str(tmp_path)})
    assert result.returncode == 0
    settings = _sent(answer)
    assert settings.api_key == "SYNTHETIC_CF"
    assert settings.base_url == f"https://api.cloudflare.com/client/v4/accounts/{CF_ACCOUNT}/ai/v1"


def test_cloudflare_api_token_file_from_soren_env(tmp_path):
    token = _owner_file(tmp_path / "secrets" / "cf_token", "SYN_CF_FILE\n")
    _owner_files(tmp_path, soren=f"DOCICH_CHAT_CLOUDFLARE_ACCOUNT_ID={CF_ACCOUNT}\n"
                                 f"CLOUDFLARE_API_TOKEN_FILE={token}\n")
    result, answer = _direct_call(CF_SPEC, {"HOME": str(tmp_path)})
    assert result.returncode == 0
    assert _sent(answer).api_key == "SYN_CF_FILE"


def test_cloudflare_api_never_fills_both_token_forms(tmp_path):
    token = _owner_file(tmp_path / "secrets" / "cf_token", "SYN_CF_FILE\n")
    both = (f"DOCICH_CHAT_CLOUDFLARE_ACCOUNT_ID={CF_ACCOUNT}\n"
            f"CLOUDFLARE_API_TOKEN_FILE={token}\nCLOUDFLARE_API_TOKEN=SYNTHETIC_CF\n")
    _owner_files(tmp_path, soren=both)
    # Both forms in the file: only the value enters, so no exclusivity error.
    result, answer = _direct_call(CF_SPEC, {"HOME": str(tmp_path)})
    assert result.returncode == 0 and _sent(answer).api_key == "SYNTHETIC_CF"
    # The caller already gives the file form: the file's value is not added.
    env_token = _owner_file(tmp_path / "secrets" / "env_token", "SYN_CF_ENV\n")
    result, answer = _direct_call(CF_SPEC, {"HOME": str(tmp_path),
                                            "CLOUDFLARE_API_TOKEN_FILE": str(env_token)})
    assert result.returncode == 0 and _sent(answer).api_key == "SYN_CF_ENV"


def test_caller_env_wins_over_owner_files(tmp_path):
    _owner_files(tmp_path, litellm=LITELLM, direct=DIRECT,
                 soren=f"OPENCODE_GO_API_KEY=SYN_GO_NEW\n"
                       f"DOCICH_CHAT_CLOUDFLARE_ACCOUNT_ID={CF_ACCOUNT}\nCLOUDFLARE_API_TOKEN=SYNTHETIC_CF\n")
    env = {"HOME": str(tmp_path), "AMD_API_KEY": "FROM_ENV",
           "DOCICH_CHAT_AMD_UPSTREAM": "https://amd-env.example.test/v1"}
    result, answer = _direct_call(AMD_SPEC, env)
    assert result.returncode == 0
    assert (_sent(answer).api_key, _sent(answer).base_url) == (
        "FROM_ENV", "https://amd-env.example.test/v1")
    key_file = _owner_file(tmp_path / "secrets" / "amd_key", "FROM_KEY_FILE\n")
    result, answer = _direct_call(AMD_SPEC, {"HOME": str(tmp_path), "AMD_API_KEY_FILE": str(key_file)})
    assert result.returncode == 0 and _sent(answer).api_key == "FROM_KEY_FILE"
    result, answer = _direct_call(GO_SPEC, {"HOME": str(tmp_path), "OPENCODE_GO_API_KEY": "GO_ENV"})
    assert result.returncode == 0 and _sent(answer).api_key == "GO_ENV"
    other = "b" * 32
    result, answer = _direct_call(CF_SPEC, {"HOME": str(tmp_path),
                                            "DOCICH_CHAT_CLOUDFLARE_ACCOUNT_ID": other})
    assert result.returncode == 0 and f"/accounts/{other}/" in _sent(answer).base_url


def test_override_paths_replace_the_default_files(tmp_path):
    _owner_files(tmp_path, litellm=LITELLM, direct=DIRECT, soren="OPENCODE_GO_API_KEY=DEFAULT\n")
    alt_amd = _owner_file(tmp_path / "alt" / "amd.env", "AMD_API_KEY=ALT_AMD\n")
    alt_direct = _owner_file(tmp_path / "alt" / "direct.env",
                             "DOCICH_CHAT_AMD_UPSTREAM=https://alt.example.test/v1\n")
    alt_soren = _owner_file(tmp_path / "alt" / "soren.env", "OPENCODE_GO_API_KEY=ALT_GO\n")
    env = {"HOME": str(tmp_path), "DOCICH_AMD_ENV_FILE": str(alt_amd),
           "DOCICH_DIRECT_CHAT_ENV_FILE": str(alt_direct), "DOCICH_SOREN_ENV_FILE": str(alt_soren)}
    result, answer = _direct_call(AMD_SPEC, env)
    assert (_sent(answer).api_key, _sent(answer).base_url) == ("ALT_AMD", "https://alt.example.test/v1")
    result, answer = _direct_call(GO_SPEC, env)
    assert _sent(answer).api_key == "ALT_GO"


def test_loose_or_linked_owner_files_are_refused(tmp_path):
    import pytest

    _owner_files(tmp_path, litellm=LITELLM, direct=DIRECT, mode=0o644)
    result, answer = _direct_call(AMD_SPEC, {"HOME": str(tmp_path)})
    assert (result.returncode, result.failure_kind) == (1, "provider_failed")
    answer.assert_not_called()

    linked = tmp_path / "linked"
    real = _owner_file(tmp_path / "real" / "soren.env", "OPENCODE_GO_API_KEY=SYN_GO_NEW\n")
    (linked / "soren").mkdir(parents=True)
    try:
        (linked / "soren" / ".env").symlink_to(real)
    except OSError:
        pytest.skip("symlinks unavailable")
    result, answer = _direct_call(GO_SPEC, {"HOME": str(linked)})
    assert (result.returncode, result.failure_kind) == (1, "provider_failed")
    answer.assert_not_called()


def test_paid_gateways_and_sarashina_are_never_filled(tmp_path):
    from docich.llm.contracts import AgentSpec
    from docich.llm.providers import _direct_env

    paid = "OPENROUTER_API_KEY=SYNTHETIC_OR\nAI_GATEWAY_API_KEY=SYN_VERCEL\n"
    _owner_files(tmp_path, litellm=paid, soren=paid + "SARASHINA_RELAY_TOKEN=SYNTHETIC_SR\n",
                 direct="DOCICH_CHAT_SARASHINA_UPSTREAM=http://127.0.0.1:9/v1\n")
    env = {"HOME": str(tmp_path)}
    for raw in ("openrouter-api:openai/gpt-4.1-nano", "sarashina-api:sarashina3-nano"):
        spec = parse_agents(raw, {})[0]
        assert _direct_env(spec, env) == env, raw
        result, answer = _direct_call(raw, env)
        assert (result.returncode, result.failure_kind) == (1, "provider_failed"), raw
        answer.assert_not_called()
    vercel = AgentSpec(raw="vercel-api:openai/gpt-4.1-nano", provider="vercel-api",
                       model="openai/gpt-4.1-nano")
    assert _direct_env(vercel, env) == env


def test_env_value_from_file_bounds_and_parsing(tmp_path):
    from docich.llm.providers import _env_value_from_file, _env_values_from_file

    path = _owner_file(tmp_path / "f.env",
                       "export A_KEY=first\nA_KEY=second\nB_KEY=has space\nC_KEY='quoted'\nD_KEY=\n")
    assert _env_value_from_file(str(path), "A_KEY") == "second"
    assert _env_values_from_file(str(path), ("B_KEY", "C_KEY", "D_KEY", "E_KEY")) == {"C_KEY": "quoted"}
    big = _owner_file(tmp_path / "big.env", "A_KEY=x\n" + "#" * (64 * 1024))
    assert _env_value_from_file(str(big), "A_KEY") == ""
    assert _env_value_from_file(str(tmp_path / "missing.env"), "A_KEY") == ""
    assert _env_value_from_file(str(path), "bad key") == ""
    assert _env_value_from_file("", "A_KEY") == ""


def test_cloudflare_deepseek_v41_flash_parses_alone_and_in_three_stage_chain():
    from docich.llm.policy import direct_chain

    alone = parse_agents("cloudflare-api:cf/deepseek-ai/deepseek-v4.1-flash-1214", {})
    assert [(s.provider, s.model) for s in alone] == [
        ("cloudflare-api", "cf/deepseek-ai/deepseek-v4.1-flash-1214")]
    chain = ("amd-api:DeepSeek-V4.1-Flash,cloudflare-api:cf/deepseek-ai/deepseek-v4.1-flash-1214,"
             "opencode-go-api:deepseek-v4.1-flash")
    assert [s.provider for s in parse_agents(chain, {})] == [
        "amd-api", "cloudflare-api", "opencode-go-api"]
    assert direct_chain(chain, {}, max_agents=3) == chain


def test_cloudflare_deepseek_v41_flash_reaches_transport_with_soren_env(tmp_path):
    _owner_files(tmp_path, soren=f"DOCICH_CHAT_CLOUDFLARE_ACCOUNT_ID={CF_ACCOUNT}\n"
                                 "CLOUDFLARE_API_TOKEN=SYNTHETIC_CF\n")
    result, answer = _direct_call("cloudflare-api:cf/deepseek-ai/deepseek-v4.1-flash-1214",
                                  {"HOME": str(tmp_path)})
    assert result.returncode == 0
    settings = _sent(answer)
    assert settings.model == "@cf/deepseek-ai/deepseek-v4.1-flash-1214"
    assert answer.call_args.kwargs == {"raw_reply": True, "limits": "generation"}


def test_cloudflare_muse_ember_11_parses_alone_and_in_three_stage_chain():
    from docich.llm.policy import direct_chain

    alone = parse_agents("cloudflare-api:meta/muse-ember-1.1", {})
    assert [(s.provider, s.model) for s in alone] == [
        ("cloudflare-api", "meta/muse-ember-1.1")]
    chain = ("amd-api:DeepSeek-V4.1-Flash,cloudflare-api:meta/muse-ember-1.1,"
             "opencode-go-api:deepseek-v4.1-flash")
    assert [s.provider for s in parse_agents(chain, {})] == [
        "amd-api", "cloudflare-api", "opencode-go-api"]
    assert direct_chain(chain, {}, max_agents=3) == chain


def test_cloudflare_muse_ember_11_reaches_transport_with_soren_env(tmp_path):
    _owner_files(tmp_path, soren=f"DOCICH_CHAT_CLOUDFLARE_ACCOUNT_ID={CF_ACCOUNT}\n"
                                 "CLOUDFLARE_API_TOKEN=SYNTHETIC_CF\n")
    result, answer = _direct_call("cloudflare-api:meta/muse-ember-1.1",
                                  {"HOME": str(tmp_path)})
    assert result.returncode == 0
    settings = _sent(answer)
    assert settings.model == "meta/muse-ember-1.1"
    assert answer.call_args.kwargs == {"raw_reply": True, "limits": "generation"}


# --- [llm.chains] プリセット解決 ---

PRESET_DOC = {"llm": {"chains": {
    "direct_default": "  amd-api:DeepSeek-V4.1-Flash,opencode-go-api:deepseek-v4.1-flash  ",
    "empty": "   ", "nested": "@direct_default", "not_str": ["amd-api:DeepSeek-V4.1-Flash"],
}}}


def test_resolve_toml_chain_presets_and_literals():
    from docich.llm.policy import resolve_toml_chain

    for raw in ("", "   ", None, 0, ["@direct_default"]):
        assert resolve_toml_chain(PRESET_DOC, raw) == ""
    assert resolve_toml_chain(PRESET_DOC, "  opencode-go:deepseek-v4.1-flash ") == "opencode-go:deepseek-v4.1-flash"
    assert resolve_toml_chain({}, "amd-api:DeepSeek-V4.1-Flash") == "amd-api:DeepSeek-V4.1-Flash"
    assert resolve_toml_chain(PRESET_DOC, " @direct_default ") == (
        "amd-api:DeepSeek-V4.1-Flash,opencode-go-api:deepseek-v4.1-flash")


def test_resolve_toml_chain_rejects_bad_references():
    import pytest
    from docich.llm.policy import resolve_toml_chain

    bad = ["@missing", "@", "@-lead", "@has space", "@a/b", "@" + "x" * 65,
           "@empty", "@nested", "@not_str"]
    for raw in bad:
        with pytest.raises(ValueError, match="unknown or invalid llm chain preset"):
            resolve_toml_chain(PRESET_DOC, raw)
    for doc in ({}, {"llm": "x"}, {"llm": {"chains": "x"}}, {"llm": {}}):
        with pytest.raises(ValueError):
            resolve_toml_chain(doc, "@direct_default")
    # An unresolved reference can never run: "@" fails the agent identifier check.
    from docich.llm.contracts import LlmError
    with pytest.raises(LlmError):
        parse_agents("@direct_default", {})


def test_direct_chat_maps_bounded_failure_reasons_to_details():
    from docich.llm.direct_http import DirectChatError
    spec = parse_agents("amd-api:DeepSeek-V4.1-Flash")[0]
    env = {"AMD_API_KEY": "SYNTHETIC_AMD", "DOCICH_CHAT_AMD_UPSTREAM": "https://amd.example.test/v1"}
    cases = [
        ("timeout", "direct_timeout"),
        ("worker_timeout", "direct_worker_timeout"),
        ("transport_error", "direct_transport_error"),
        ("http_400", "direct_http_400"),
        ("http_401", "direct_http_401"),
        ("http_403", "direct_http_403"),
        ("http_404", "direct_http_404"),
        ("http_429", "direct_http_429"),
        ("http_4xx", "direct_http_4xx"),
        ("http_5xx", "direct_http_5xx"),
        ("http_other", "direct_http_other"),
        ("invalid_profile", "direct_invalid_profile"),
        ("invalid_request", "direct_invalid_request"),
        ("invalid_response", "direct_invalid_response"),
        ("worker_error", "direct_worker_error"),
        ("provider_failed", "direct_chat_failed"),
    ]
    for reason, detail in cases:
        with mock.patch(TRANSPORT, side_effect=DirectChatError("LLM request failed", reason=reason)):
            result = call_agent(spec, _request(spec), timeout=5, env=env)
        assert (result.returncode, result.failure_kind, result.detail) == (
            1, "provider_failed", detail), reason


def test_direct_chat_keeps_rate_limit_and_truncated_compatibility():
    from docich.llm.direct_http import DirectChatError, DirectChatTruncated
    spec = parse_agents("amd-api:DeepSeek-V4.1-Flash")[0]
    env = {"AMD_API_KEY": "SYNTHETIC_AMD", "DOCICH_CHAT_AMD_UPSTREAM": "https://amd.example.test/v1"}
    with mock.patch(TRANSPORT, side_effect=DirectChatRateLimit("LLM rate limited")):
        result = call_agent(spec, _request(spec), timeout=5, env=env)
    assert (result.returncode, result.failure_kind, result.detail) == (79, "rate_limit", "rate_limit")
    with mock.patch(TRANSPORT, side_effect=DirectChatTruncated("LLM reply truncated")):
        result = call_agent(spec, _request(spec), timeout=5, env=env)
    assert (result.returncode, result.failure_kind, result.detail) == (1, "truncated", "truncated")
    # Unknown reasons are normalized to provider_failed before mapping.
    with mock.patch(TRANSPORT, side_effect=DirectChatError("LLM request failed", reason="bogus")):
        result = call_agent(spec, _request(spec), timeout=5, env=env)
    assert (result.returncode, result.failure_kind, result.detail) == (
        1, "provider_failed", "direct_chat_failed")


@pytest.mark.parametrize("tail", [
    "\n</rfl:parameter>",
    "\n</rfl:parameter><|start|>assistant<|channel|>analysis<|message|>Need check.",
    "<|channel|>analysis<|message|>internal",
])
def test_clean_model_output_drops_leaked_chat_template_tail(tail):
    from docich.llm.providers import _clean_model_output

    assert _clean_model_output("本文です。" + tail) == "本文です。"
    assert _clean_model_output("a <| b |> c < d") == "a <| b |> c < d"


def test_shell_cleaner_drops_the_same_leaked_tail():
    import subprocess
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "lib/ai_generate.sh").read_text(encoding="utf-8")
    start = source.index("_ai_strip_reasoning_blocks() {")
    function = source[start:source.index("\n}\n", start) + 3]
    done = subprocess.run(
        ["bash", "-c", function + "_ai_strip_reasoning_blocks"],
        input="本文です。\n</rfl:parameter><|start|>assistant<|channel|>analysis<|message|>x",
        capture_output=True, text=True, timeout=20, check=True)
    assert done.stdout == "本文です。"
