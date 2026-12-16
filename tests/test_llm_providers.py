from pathlib import Path
import stat
import sys
from unittest import mock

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
        ("amd", "DeepSeek-V4-Flash", "AMD_API_KEY", {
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
            assert args[2] == 45 and answer.call_args.kwargs == {"raw_reply": True,
                                                                  "limits": "generation"}
            assert answer.call_count == 1
            cli.assert_not_called()
        with mock.patch(TRANSPORT, return_value="radio direct") as answer:
            request = DispatchRequest(label="RADIO:paper-script", prompt="safe", agents=(spec,))
            result = call_agent(spec, request, timeout=5, env={key: "SYNTHETIC_KEY", **extra})
            assert result.returncode == 0 and result.output == "radio direct"
            assert answer.call_count == 1
        for label in ("COMMENT:RESEARCH", "COMMENT:PREPASS", "RADIO:RESEARCH", "RADIO:PREPASS"):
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

DIRECT_CHAIN = ("amd-api:DeepSeek-V4-Flash,opencode-go-api:deepseek-v4.1-flash,"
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
        ("amd-api", "DeepSeek-V4-Flash"), ("opencode-go-api", "deepseek-v4.1-flash"),
        ("cloudflare-api", "cf/meta/llama-3.1-8b-instruct-fp8-fast")]
    assert direct_chain(DIRECT_CHAIN, {}, max_agents=3) == DIRECT_CHAIN
    for mixed in ("opencode-go-api:deepseek-v4.1-flash,opencode-go:deepseek-v4.1-flash",
                  "amd:DeepSeek-V4-Flash,opencode-go-api:deepseek-v4.1-flash",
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

    store = BackoffStore(tmp_path / "llm" / "backoff", tmp_path / "llm" / "failure_streak")
    amd, go, cloudflare = parse_agents(DIRECT_CHAIN, {})
    assert store.remaining(amd) > 0         # 429 -> rate-limit backoff
    assert store.remaining(go) > 0          # failure -> failure backoff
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
