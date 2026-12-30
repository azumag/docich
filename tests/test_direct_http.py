"""Contracts of the stdlib-only direct HTTP module and the llm package around it.

Synthetic keys and loopback servers only; no real provider or public network.
"""
from __future__ import annotations

import ast
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
from unittest import mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))

from docich import reply_research_api as research_api  # noqa: E402
from docich.cc_translation_adapter import check_amd_startup, main as adapter_main, parse_upstream  # noqa: E402
from docich.comment.screen_reply import generate_screen_reply  # noqa: E402
from docich.llm import direct_http, images, policy  # noqa: E402
from docich.llm.contracts import AgentSpec, DispatchRequest, DispatchResult, LlmError  # noqa: E402
from docich.llm.dispatch import Dispatcher, _queue_path  # noqa: E402
from docich.llm.providers import call_agent  # noqa: E402

LLM_DIR = SRC / "docich" / "llm"
MESSAGES = [{"role": "user", "content": "synthetic"}]
OPENROUTER_URL = "https://openrouter.ai/api/v1"
VERCEL_URL = "https://ai-gateway.vercel.sh/v1"


def profile(provider="openrouter", **changes):
    values = {
        "openrouter": dict(base_url=OPENROUTER_URL, model="openai/gpt-4.1-nano",
                           upstream="openai", billing_mode="credits_only"),
        "vercel": dict(base_url=VERCEL_URL, model="openai/gpt-4.1-nano",
                       upstream="openai", billing_mode="credits_only"),
        "amd": dict(base_url="https://amd.example.test/v1", model="DeepSeek-V4-Flash"),
        "sarashina": dict(base_url="https://relay.example.test", model="sarashina3-nano"),
        "opencode-go": dict(base_url="https://opencode.ai/zen/go/v1", model="deepseek-v4.1-flash"),
        "compatible": dict(base_url="https://example.invalid/v1", model="synthetic"),
    }[provider]
    return direct_http.DirectChatSettings(**{"api_key": "SYNTHETIC_KEY", "provider": provider,
                                             **values, **changes})


def run_python(code: str, *args: str, src: Path = SRC) -> subprocess.CompletedProcess:
    """A clean interpreter: sys.modules assertions cannot depend on test order."""
    preamble = f"import sys; sys.path.insert(0, {str(src)!r})\n"
    result = subprocess.run([sys.executable, "-I", "-B", "-c", preamble + code, *args],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return result


# --- module boundaries -------------------------------------------------------

def _imports(path: Path):
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield 0, alias.name
        elif isinstance(node, ast.ImportFrom):
            yield node.level, node.module or ""
            for alias in node.names:
                yield node.level, (node.module + "." if node.module else "") + alias.name


@pytest.mark.parametrize("path", sorted(LLM_DIR.glob("*.py")), ids=lambda p: p.name)
def test_llm_package_never_imports_discord_or_research_modules(path):
    for _, name in _imports(path):
        assert not {"discord_chat", "reply_research_api"} & set(name.split(".")), (path.name, name)


def test_direct_http_uses_only_the_standard_library():
    for level, name in _imports(LLM_DIR / "direct_http.py"):
        assert level == 0, name
        root = name.split(".")[0]
        assert root == "__future__" or root in sys.stdlib_module_names, name


def test_llm_package_init_is_lazy():
    run_python("""
import docich.llm.direct_http
loaded = {name for name in sys.modules if name.startswith("docich.llm.")}
assert loaded == {"docich.llm.direct_http"}, loaded
import docich.llm
assert {"AgentSpec", "DispatchRequest", "DispatchResult", "Dispatcher", "ProviderResult"} <= set(dir(docich.llm))
from docich.llm import AgentSpec, Dispatcher
assert Dispatcher.__module__ == "docich.llm.dispatch" and AgentSpec.__module__ == "docich.llm.contracts"
try:
    docich.llm.missing
except AttributeError:
    pass
else:
    raise AssertionError("unknown attribute resolved")
""")


def test_direct_chat_provider_never_loads_discord_or_research_modules():
    run_python("""
from docich.llm import direct_http
from docich.llm.contracts import DispatchRequest
from docich.llm.policy import parse_agents
from docich.llm.providers import call_agent
direct_http._run_isolated = lambda *a: b'{"reply":"ok"}'
spec = parse_agents("openrouter-api:openai/gpt-4.1-nano")[0]
env = {"OPENROUTER_API_KEY": "SYNTHETIC_KEY", "DOCICH_CHAT_OPENROUTER_BILLING_MODE": "credits_only"}
result = call_agent(spec, DispatchRequest("COMMENT:x", "synthetic", (spec,)), timeout=5, env=env)
assert (result.returncode, result.output) == (0, "ok"), result
assert not {"docich.discord_chat", "docich.reply_research_api"} & set(sys.modules)
""")


def _copy_modules(target: Path, names) -> None:
    for name in names:
        destination = target / "docich" / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SRC / "docich" / name, destination)


def test_sandbox_public_modules_are_import_complete(tmp_path):
    _copy_modules(tmp_path, research_api.PUBLIC_MODULES)
    run_python("""
import docich.reply_research_api, docich.discord_chat
docich.discord_chat.ChatBackend
assert docich.discord_chat.__file__.startswith(sys.argv[1])
""", str(tmp_path.resolve()), src=tmp_path.resolve())


def _runtime_copy_sources():
    text = (ROOT / "containers/discord-chat/Dockerfile").read_text()
    runtime = text.split("AS test")[0].replace("\\\n", " ")
    sources = []
    for line in runtime.splitlines():
        if line.startswith("COPY "):
            sources += [part for part in line.split()[1:-1] if part.startswith("src/docich/")]
    return sources


def test_container_runtime_copy_set_is_import_complete_and_allowlisted(tmp_path):
    sources = _runtime_copy_sources()
    assert {"src/docich/llm/__init__.py", "src/docich/llm/direct_http.py"} <= set(sources)
    allowed = (ROOT / "containers/discord-chat/Dockerfile.dockerignore").read_text().splitlines()
    for source in sources:
        path = ROOT / source
        if path.is_dir():
            shutil.copytree(path, tmp_path / source, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            assert "!" + source in allowed, source
            (tmp_path / source).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, tmp_path / source)
    run_python("""
import docich.discord_chat, docich.reply_research_api, docich.reply_routing, docich.reply_research
assert docich.discord_chat.__file__.startswith(sys.argv[1])
assert not {"docich.llm.contracts", "docich.llm.dispatch"} & set(sys.modules)
""", str(tmp_path.resolve()), src=tmp_path.resolve() / "src")


# --- local provider is gone ----------------------------------------------------

@pytest.mark.parametrize("raw", ["local", "LOCAL", "Local:fixture", "local:fixture", "local:gemma4:12b",
                                 "opencode:first,local", "openrouter-api:openai/gpt-4.1-nano,local:x"])
def test_parse_agents_rejects_local(raw):
    with pytest.raises(LlmError):
        policy.parse_agents(raw, {"LOCAL_LLM_MODEL": "gemma4:12b"})


@pytest.mark.parametrize("spec", [AgentSpec("local", "local"), AgentSpec("local:fixture", "local", "fixture"),
                                  AgentSpec("local:fixture", "opencode", "fixture")])
def test_dispatch_rejects_typed_local_request(tmp_path, spec):
    provider = mock.Mock()
    env = {"DOCICH_LLM_STATE_DIR": str(tmp_path), "AI_GENERATION_QUEUE_ENABLED": "0"}
    with pytest.raises(LlmError):
        Dispatcher(env=env, provider_caller=provider).dispatch(
            DispatchRequest("COMMENT:x", "synthetic", (spec,)))
    provider.assert_not_called()


@pytest.mark.parametrize("model", [None, "fixture"])
def test_call_agent_rejects_local_without_any_transport(model):
    spec = AgentSpec("local:fixture" if model else "local", "local", model)
    with mock.patch("docich.llm.providers._process") as cli, \
            mock.patch.object(direct_http, "complete_chat_once") as direct, \
            mock.patch("socket.create_connection") as connect:
        result = call_agent(spec, DispatchRequest("COMMENT:x", "synthetic", (spec,)), timeout=5,
                            env={"LOCAL_LLM_BASE_URL": "http://127.0.0.1:9"})
    assert (result.returncode, result.failure_kind) == (2, "invalid_provider")
    cli.assert_not_called(); direct.assert_not_called(); connect.assert_not_called()


@pytest.mark.parametrize("raw", ["local:gemma4:12b", "local:x", "LOCAL:x", "local"])
def test_adapter_rejects_local_upstream(raw):
    with pytest.raises(ValueError):
        parse_upstream(raw)


def test_screen_reply_falls_back_to_text_without_declared_image_model():
    assert images.IMAGE_PROVIDERS == policy.DIRECT_CHAT_PROVIDERS
    assert direct_http.MAX_IMAGE_BYTES == images.MAX_IMAGE_BYTES
    agent = AgentSpec("openrouter-api:openai/gpt-4.1-nano", "openrouter-api", "openai/gpt-4.1-nano")
    request = DispatchRequest("COMMENT", "original prompt", (agent,))
    dispatcher = mock.Mock()
    dispatcher.dispatch.return_value = DispatchResult(0, output="text reply")
    capture = mock.Mock()
    rows = [{"index": 1, "screen_need": "required", "screen_status": "jev",
             "screen_confidence": .9, "category": "general_question"}]
    reply = generate_screen_reply(
        request, rows, dispatcher=dispatcher, provider_factory=capture,
        env={"COMMENT_SCREEN_CONTEXT_ENABLED": "1"})
    assert reply.screen_status == "no_image_model" and reply.result.output == "text reply"
    sent = dispatcher.dispatch.call_args.args[0]
    assert not sent.images and sent.agents == (agent,)
    assert "添付画像なし" in sent.prompt
    assert "システム事情の弁解は口にしないこと" in sent.prompt
    assert "【画面参照状態】今回は画面を確認できていません" not in sent.prompt
    capture.assert_not_called()


def _image_messages(base64_chars=16):
    return [{"role": "user", "content": [
        {"type": "text", "text": "synthetic screen prompt"},
        {"type": "image_url", "image_url": {
            "url": "data:image/jpeg;base64," + "A" * base64_chars}},
    ]}]


def test_image_request_loopback_posts_text_and_jpeg_data_url(serve):
    image = images.ImageAttachment.from_rgb(bytes([255, 0, 0]) * 4, 2, 2)
    messages = [{"role": "user", "content": images.user_content("screen", (image,))}]
    base, calls = serve(body=REPLY)
    assert direct_http.complete_chat_once(
        profile("sarashina", base_url=base), messages, 20,
        raw_reply=True, limits="generation") == "loopback reply"
    sent = json.loads(calls[0][2])
    content = sent["messages"][0]["content"]
    assert [part["type"] for part in content] == ["text", "image_url"]
    assert content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_image_request_uses_bounded_image_limits_and_worker_cap(monkeypatch):
    messages = _image_messages(300000)
    seen = []
    monkeypatch.setattr(
        direct_http, "_run_isolated",
        lambda argv, payload, env, timeout, **kwargs: seen.append(
            (json.loads(payload), kwargs)) or b'{"reply":"ok"}')
    assert direct_http.complete_chat_once(
        profile("sarashina"), messages, 10, limits="generation") == "ok"
    assert len(seen[0][0]["messages"][0]["content"][1]["image_url"]["url"]) > direct_http.MAX_WORKER_INPUT_BYTES
    assert seen[0][1] == {"use_pipe": True}
    posted = []
    monkeypatch.setattr(direct_http, "post_chat_completion",
                        lambda settings, msgs, **kwargs: posted.append(msgs) or "worker reply")
    raw = _payload(messages=messages, provider="sarashina", model="sarashina3-nano",
                   limits="generation", raw_reply=True)
    assert len(raw) > direct_http.MAX_WORKER_INPUT_BYTES
    status, out = _worker(raw)
    assert (status, json.loads(out)) == (0, {"reply": "worker reply"})
    assert posted[0] == messages


def test_text_request_keeps_the_original_worker_cap(monkeypatch):
    monkeypatch.setattr(direct_http, "_run_isolated", lambda *a: pytest.fail("spawn"))
    big = [{"role": "user", "content": "x" * (direct_http.MAX_WORKER_INPUT_BYTES + 1)}]
    with pytest.raises(direct_http.DirectChatError) as caught:
        direct_http.complete_chat_once(profile("sarashina"), big, 10, limits="generation")
    assert caught.value.reason == "invalid_request"


def test_image_request_never_writes_a_temporary_file(monkeypatch, serve):
    image = images.ImageAttachment.from_rgb(bytes([0, 0, 255]) * 4, 2, 2)
    messages = [{"role": "user", "content": images.user_content("screen", (image,))}]
    base, calls = serve(body=REPLY)
    monkeypatch.setattr(direct_http.tempfile, "TemporaryFile",
                        lambda *a, **k: pytest.fail("image request used a temp file"))
    assert direct_http.complete_chat_once(
        profile("sarashina", base_url=base), messages, 20,
        raw_reply=True, limits="generation") == "loopback reply"
    assert len(calls) == 1


def test_text_request_still_uses_the_reviewed_temp_file_path(monkeypatch, serve):
    base, calls = serve(body=REPLY)
    created = []
    original = direct_http.tempfile.TemporaryFile

    def tracking(*args, **kwargs):
        created.append(True)
        return original(*args, **kwargs)

    monkeypatch.setattr(direct_http.tempfile, "TemporaryFile", tracking)
    assert direct_http.complete_chat_once(
        profile("sarashina", base_url=base), MESSAGES, 20) == "loopback reply"
    assert created == [True] and len(calls) == 1


@pytest.mark.parametrize("content", [
    [{"type": "text", "text": "only text"}],
    [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,AAAA"}}],
    [{"type": "text", "text": "a"}, {"type": "image_url", "image_url": {
        "url": "data:image/png;base64,AAAA"}}],
    [{"type": "text", "text": "a"}, {"type": "image_url", "image_url": {
        "url": "data:image/jpeg;base64,AAAA"}},
     {"type": "text", "text": "b"}],
    [{"type": "text", "text": "a"}, {"type": "image_url", "image_url": {
        "url": "data:image/jpeg;base64," + "A" * (direct_http.MAX_IMAGE_DATA_URL_CHARS + 1)}}],
    [{"type": "text", "text": "a", "extra": 1}, {"type": "image_url", "image_url": {
        "url": "data:image/jpeg;base64,AAAA"}}],
])
def test_invalid_image_message_shapes_are_rejected(content):
    assert not direct_http._valid_messages([{"role": "user", "content": content}])
    assert not direct_http._valid_messages([{"role": "system", "content": content}])


def test_valid_image_message_shape_is_accepted():
    assert direct_http._valid_messages(_image_messages())


def test_image_requests_reject_compatible_and_research_modes():
    messages = _image_messages()
    with mock.patch.object(direct_http, "build_opener") as opener:
        with pytest.raises(direct_http.DirectChatError):
            direct_http.post_chat_completion(profile("compatible"), messages, limits="generation")
        with pytest.raises(direct_http.DirectChatError):
            direct_http.post_chat_completion(profile("amd"), messages, strict_proposal=True)
        with pytest.raises(direct_http.DirectChatError):
            direct_http.post_chat_completion(profile("amd"), messages,
                                             proxy_url="http://127.0.0.1:3456")
        with pytest.raises(direct_http.DirectChatError):
            direct_http.post_chat_completion(profile("amd"), messages, session_id="a" * 32)
    opener.assert_not_called()


# --- profile policy matrix -----------------------------------------------------

@pytest.mark.parametrize("upstream,expected", [
    ("openai", {"provider": {"only": ["openai"], "order": ["openai"],
                             "allow_fallbacks": False, "require_parameters": True}}),
    ("", {"provider": {"allow_fallbacks": False, "require_parameters": True}}),
])
def test_openrouter_options(upstream, expected):
    assert direct_http.direct_chat_options(profile(upstream=upstream)) == expected


@pytest.mark.parametrize("upstream,expected", [
    ("openai", {"providerOptions": {"gateway": {"only": ["openai"]}}}),
    ("", {}),
])
def test_vercel_options(upstream, expected):
    assert direct_http.direct_chat_options(profile("vercel", upstream=upstream)) == expected


def test_every_registered_model_passes_the_shape_gate_and_table_is_read_only():
    assert set(direct_http.DIRECT_CHAT_MODELS) == set(direct_http.DIRECT_CHAT_PROFILES)
    for name, models in direct_http.DIRECT_CHAT_MODELS.items():
        assert type(models) is frozenset and models
        assert all(direct_http._model_shape_ok(name, model) for model in models)
    with pytest.raises(TypeError):
        direct_http.DIRECT_CHAT_MODELS["openrouter"] = frozenset()
    assert {"inclusionai/ling-3.0-flash-fin", "zai/glm-5.3-flash", "xiaomi/mimo-v2.5",
            "xiaomi/mimo-v2.5-pro", "alibaba/qwen3.8-flash"} <= direct_http.DIRECT_CHAT_MODELS["vercel"]
    assert direct_http.DIRECT_CHAT_MODELS["amd"] == {
        "DeepSeek-V4-Flash", "DeepSeek-V4.1-Flash"}
    assert "@cf/zai-org/glm-4.7-flash" in direct_http.DIRECT_CHAT_MODELS["cloudflare"]
    assert "meta/muse-ember-1.1" in direct_http.DIRECT_CHAT_MODELS["cloudflare"]
    assert direct_http.DIRECT_CHAT_MODELS["opencode-go"] == {
        "deepseek-v4.1-flash", "deepseek-v4-flash",
        "muse-ember-1.1", "beam-contributor",
        "muse-spark-1.3-contributor", "muse-spark-1.2-contributor", "mimo-v2.6-flash"}


@pytest.mark.parametrize("name,model,ok", [
    *[(name, model, False) for name in direct_http.DIRECT_CHAT_PROFILES
      for model in ("auto", "openrouter/auto", "openrouter/free")],
    ("openrouter", "vendor/model", True), ("openrouter", "vendor/model:free", True),
    ("openrouter", "vendor/model:online", False), ("openrouter", "vendor/model:nitro", False),
    ("openrouter", "vendor/model:floor", False), ("openrouter", "vendor/model:free:online", False),
    ("openrouter", "openrouter/auto:free", False), ("openrouter", ":free", False),
    ("vercel", "vendor/model", True), ("vercel", "vendor/model:free", False),
    ("cloudflare", "@cf/vendor/model", True), ("cloudflare", "cf/vendor/model", False),
    ("cloudflare", "meta/muse-ember-1.1", True), ("cloudflare", "meta/muse-ember-1.1:free", False),
    ("cloudflare", "dynamic/route", False),
    ("opencode-go", "deepseek-v4.1-flash", True), ("opencode-go", "deepseek-v4.1-flash:free", False),
    ("opencode-go", "opencode-go/deepseek-v4.1-flash", False),
])
def test_model_shape(name, model, ok):
    assert direct_http._model_shape_ok(name, model) is ok


def test_shape_gate_still_applies_to_an_allowlisted_variant(monkeypatch):
    monkeypatch.setattr(direct_http, "DIRECT_CHAT_MODELS",
                        {"openrouter": frozenset({"vendor/model:online", "vendor/model:free"})})
    with pytest.raises(direct_http.DirectChatError):
        direct_http.direct_chat_options(profile(model="vendor/model:online"))
    assert direct_http.direct_chat_options(profile(model="vendor/model:free"))


@pytest.mark.parametrize("name,changes", [
    ("openrouter", dict(model="openai/gpt-4.1-nano:online")), ("openrouter", dict(model="openrouter/auto")),
    ("openrouter", dict(billing_mode="")), ("openrouter", dict(upstream="a,b")),
    ("openrouter", dict(base_url=VERCEL_URL)), ("vercel", dict(billing_mode="byok")),
    ("vercel", dict(model="vmc/abc")), ("amd", dict(upstream="openai")),
    ("amd", dict(billing_mode="credits_only")), ("amd", dict(model="deepseek-v4-flash")),
    ("amd", dict(api_key="")), ("amd", dict(api_key="has space")), ("amd", dict(api_key="x" * 4097)),
    ("amd", dict(base_url="http://127.0.0.1:8080/v1")), ("amd", dict(base_url="http://amd.example.test/v1")),
    ("compatible", dict(upstream="openai")), ("compatible", dict(billing_mode="credits_only")),
    ("opencode-go", dict(base_url="https://opencode.ai/zen/v1")),
    ("opencode-go", dict(base_url="https://opencode.ai/zen/go/v1/")),
    ("opencode-go", dict(base_url="http://opencode.ai/zen/go/v1")),
    ("opencode-go", dict(upstream="deepseek")), ("opencode-go", dict(billing_mode="credits_only")),
    ("opencode-go", dict(model="auto")), ("opencode-go", dict(model="longcat-2.5-preview-free")),
    ("opencode-go", dict(model="space-bunny-free")), ("opencode-go", dict(model="muse-ember-1.1-free")),
    ("opencode-go", dict(model="muse-ember-1.0")), ("opencode-go", dict(model="muse-ember-1.1:free")),
    ("opencode-go", dict(model="omen-alpha")),
    ("opencode-go", dict(model="deepseek-v4.1-flash:free")), ("opencode-go", dict(model="DeepSeek-V4-Flash")),
    ("opencode-go", dict(api_key="")), ("opencode-go", dict(api_key="has space")),
])
def test_invalid_profiles_fail(name, changes):
    with pytest.raises(direct_http.DirectChatError):
        direct_http.direct_chat_options(profile(name, **changes))


def test_opencode_go_options_add_nothing_and_share_the_research_endpoint():
    assert direct_http.direct_chat_options(profile("opencode-go")) == {}
    assert direct_http.OPENCODE_GO_BASE_URL == research_api.BASE_URL == "https://opencode.ai/zen/go/v1"


def test_opencode_go_muse_ember_11_is_registered_and_accepted():
    env = {"OPENCODE_GO_API_KEY": "SYNTHETIC_KEY"}
    settings = direct_http.direct_settings_from_env("opencode-go", "muse-ember-1.1", env)
    assert settings.model == "muse-ember-1.1"
    assert settings.base_url == "https://opencode.ai/zen/go/v1"
    assert direct_http.direct_chat_options(settings) == {}
    for near in ("muse-ember-1.0", "muse-ember-1.1-free", "muse-ember-1.1:free"):
        with pytest.raises(direct_http.DirectChatError):
            direct_http.direct_settings_from_env("opencode-go", near, env)


def test_opencode_go_settings_from_env_reads_key_or_file_and_fails_closed(tmp_path):
    settings = direct_http.direct_settings_from_env(
        "opencode-go", "deepseek-v4.1-flash", {"OPENCODE_GO_API_KEY": " SYNTHETIC_KEY "})
    assert (settings.base_url, settings.provider, settings.model, settings.api_key,
            settings.upstream, settings.billing_mode) == (
        "https://opencode.ai/zen/go/v1", "opencode-go", "deepseek-v4.1-flash", "SYNTHETIC_KEY", "", "")
    assert "SYNTHETIC_KEY" not in repr(settings)
    # Operator env cannot move the fixed endpoint.
    moved = {"OPENCODE_GO_API_KEY": "SYNTHETIC_KEY", "DOCICH_CHAT_OPENCODE_GO_UPSTREAM": "https://evil.test/v1",
             "DOCICH_CHAT_OPENCODE-GO_UPSTREAM": "https://evil.test/v1"}
    assert direct_http.direct_settings_from_env("opencode-go", "mimo-v2.6-flash", moved).base_url == \
        "https://opencode.ai/zen/go/v1"

    key_file = tmp_path / "go.key"
    key_file.write_text("FILE_SYNTHETIC_KEY\n", encoding="utf-8")
    key_file.chmod(0o600)
    from_file = direct_http.direct_settings_from_env(
        "opencode-go", "deepseek-v4-flash", {"OPENCODE_GO_API_KEY_FILE": str(key_file)})
    assert from_file.api_key == "FILE_SYNTHETIC_KEY"

    for env in ({}, {"OPENCODE_GO_API_KEY": ""},
                {"OPENCODE_GO_API_KEY": "SYNTHETIC_KEY", "OPENCODE_GO_API_KEY_FILE": str(key_file)},
                {"OPENCODE_GO_API_KEY_FILE": str(tmp_path / "missing.key")}):
        with pytest.raises(direct_http.DirectChatError):
            direct_http.direct_settings_from_env("opencode-go", "deepseek-v4.1-flash", env)
    for model in ("longcat-2.5-preview-free", "auto", "opencode-go/deepseek-v4.1-flash", ""):
        with pytest.raises(direct_http.DirectChatError):
            direct_http.direct_settings_from_env("opencode-go", model, {"OPENCODE_GO_API_KEY": "SYNTHETIC_KEY"})


def test_opencode_go_request_names_itself_and_sends_a_session_id():
    response = mock.MagicMock()
    response.__enter__.return_value = response
    response.read.return_value = REPLY
    opener = mock.Mock()
    opener.open.return_value = response
    with mock.patch.object(direct_http, "build_opener", return_value=opener) as build:
        assert direct_http.post_chat_completion(profile("opencode-go"), MESSAGES) == "loopback reply"
    request = opener.open.call_args.args[0]
    assert request.full_url == "https://opencode.ai/zen/go/v1/chat/completions"
    assert request.get_header("Authorization") == "Bearer SYNTHETIC_KEY"
    assert request.get_header("User-agent") == "docich-direct/1.0"
    assert re.fullmatch(r"[0-9a-f]{32}", request.get_header("X-opencode-session") or "")
    body = json.loads(request.data)
    assert set(body) == {"model", "messages", "stream", "max_tokens"}
    assert body["model"] == "deepseek-v4.1-flash"
    assert isinstance(build.call_args.args[1], direct_http._NoRedirect)


def test_amd_options_add_nothing():
    assert direct_http.direct_chat_options(profile("amd")) == {}
    assert direct_http.direct_chat_options(profile("amd", api_key="x" * 4096)) == {}


@pytest.mark.parametrize("bad", [
    "", "http://amd.example.test/v1", "http://localhost:8080/v1", "https://u@amd.example.test",
    "https://u:p@amd.example.test", "https://amd.example.test/v1?x=1", "https://amd.example.test?",
    "https://amd.example.test#", "https://amd.example.test/v1#f", "https://amd.example.test/a b",
    "https://amd .example.test", "https://amd.example.test/v1/../x",
    "https://amd.example.test/v1/chat/completions",
])
def test_amd_pin_rejects(bad):
    with pytest.raises(direct_http.DirectChatError):
        direct_http.amd_pin({"DOCICH_CHAT_AMD_UPSTREAM": bad})


def test_amd_pin_and_settings_from_env():
    env = {"DOCICH_CHAT_AMD_UPSTREAM": " https://amd.example.test:8443/v1/ ", "AMD_API_KEY": "SYNTHETIC_KEY"}
    assert direct_http.amd_pin(env) == "https://amd.example.test:8443/v1"
    settings = direct_http.direct_settings_from_env("amd", "DeepSeek-V4-Flash", env)
    assert (settings.base_url, settings.provider, settings.api_key, settings.upstream, settings.billing_mode) == (
        "https://amd.example.test:8443/v1", "amd", "SYNTHETIC_KEY", "", "")
    assert "SYNTHETIC_KEY" not in repr(settings)
    with pytest.raises(direct_http.DirectChatError):
        direct_http.direct_settings_from_env("amd", "DeepSeek-V4-Flash", {**env, "AMD_API_KEY": ""})


@pytest.mark.parametrize("name,key", [("openrouter", "OPENROUTER_API_KEY"), ("vercel", "AI_GATEWAY_API_KEY")])
def test_gateway_settings_from_env_upstream_is_optional(name, key):
    env = {key: "SYNTHETIC_KEY", f"DOCICH_CHAT_{name.upper()}_BILLING_MODE": "credits_only"}
    assert direct_http.direct_settings_from_env(name, "openai/gpt-4.1-nano", env).upstream == ""
    pinned = {**env, f"DOCICH_CHAT_{name.upper()}_UPSTREAM": "openai"}
    assert direct_http.direct_settings_from_env(name, "openai/gpt-4.1-nano", pinned).upstream == "openai"


def test_settings_from_env_rejects_unknown_profile():
    with pytest.raises(direct_http.DirectChatError):
        direct_http.direct_settings_from_env("compatible", "synthetic", {})


def test_from_profile_copies_six_attributes_and_requires_strings():
    class Wide:
        base_url, model, api_key, provider, upstream, billing_mode = "u", "m", "k", "compatible", "", ""
        token = "PRIVATE_BOT"
    copied = direct_http.DirectChatSettings.from_profile(Wide())
    assert type(copied) is direct_http.DirectChatSettings and not hasattr(copied, "token")
    for name in ("base_url", "model", "api_key", "provider", "upstream", "billing_mode"):
        broken = Wide()
        setattr(broken, name, None)
        with pytest.raises(direct_http.DirectChatError):
            direct_http.DirectChatSettings.from_profile(broken)
    with pytest.raises(direct_http.DirectChatError):
        direct_http.DirectChatSettings.from_profile(object())


# sarashina and amd add no request options, so an options-based guard missed them.
@pytest.mark.parametrize("name", ["openrouter", "vercel", "amd", "sarashina", "opencode-go"])
@pytest.mark.parametrize("kwargs", [dict(proxy_url="http://127.0.0.1:3456"), dict(strict_proposal=True),
                                    dict(session_id="a" * 32)])
def test_named_profiles_refuse_research_proposal_features(name, kwargs):
    changes = {"upstream": ""} if name == "vercel" else {}
    with mock.patch.object(direct_http, "build_opener") as opener:
        with pytest.raises(direct_http.DirectChatError):
            direct_http.post_chat_completion(profile(name, **changes), MESSAGES, **kwargs)
    opener.assert_not_called()


def test_amd_startup_check_runs_before_listening():
    good = {"DOCICH_CHAT_AMD_UPSTREAM": "https://amd.example.test/v1", "AMD_API_KEY": "SYNTHETIC_KEY"}
    check_amd_startup(good)
    for change in ({"AMD_API_KEY": ""}, {"DOCICH_CHAT_AMD_UPSTREAM": "http://127.0.0.1:1"}):
        env = {**good, **change, "DOCICH_CC_ADAPTER_UPSTREAM": "amd-api:DeepSeek-V4-Flash"}
        with mock.patch("docich.cc_translation_adapter.make_server") as server:
            with pytest.raises((ValueError, direct_http.DirectChatError)):
                adapter_main(env)
        server.assert_not_called()


# --- isolated worker -------------------------------------------------------------

def _gone(pid: int) -> bool:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(.02)
    return False


def _spawn_recorder(monkeypatch):
    original = direct_http.subprocess.Popen
    spawned = []
    def spawn(argv, **kwargs):
        process = original(argv, **kwargs)
        spawned.append((process, kwargs))
        return process
    monkeypatch.setattr(direct_http.subprocess, "Popen", spawn)
    return spawned


@pytest.mark.parametrize("leader_exits", [False, True])
def test_run_isolated_timeout_kills_the_process_group_and_reaps(monkeypatch, tmp_path, leader_exits):
    """The grandchild inherits stdout; it must die even if the leader already exited."""
    marker = tmp_path / "grandchild"
    code = ("import subprocess, sys, time\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
            f"open({str(marker)!r}, 'w').write(str(child.pid))\n"
            + ("" if leader_exits else "time.sleep(30)\n"))
    spawned = _spawn_recorder(monkeypatch)
    started = time.monotonic()
    with pytest.raises(direct_http.DirectChatError):
        direct_http._run_isolated([sys.executable, "-I", "-c", code], b"", {}, 2.0)
    assert time.monotonic() - started < 10
    process, kwargs = spawned[0]
    assert process.returncode is not None
    assert kwargs["start_new_session"] and kwargs["close_fds"] and kwargs["cwd"] == "/"
    assert kwargs["stderr"] == subprocess.DEVNULL
    assert _gone(int(marker.read_text()))


def test_run_isolated_passes_stdin_and_only_the_given_environment(monkeypatch):
    monkeypatch.setenv("PRIVATE_PARENT_SECRET", "do-not-inherit")
    code = ("import os, sys; sys.stdout.write(sys.stdin.read() + '|' + os.getcwd() + '|' "
            "+ str('PRIVATE_PARENT_SECRET' in os.environ))")
    assert direct_http._run_isolated([sys.executable, "-I", "-c", code], b"payload", {}, 10) == b"payload|/|False"


@pytest.mark.parametrize("size,ok", [(direct_http.MAX_WORKER_OUTPUT_BYTES, True),
                                     (direct_http.MAX_WORKER_OUTPUT_BYTES + 1, False)])
def test_run_isolated_output_boundary(size, ok):
    argv = [sys.executable, "-I", "-c", f"import sys; sys.stdout.buffer.write(b'x' * {size})"]
    if ok:
        assert len(direct_http._run_isolated(argv, b"", {}, 10)) == size
    else:
        with pytest.raises(direct_http.DirectChatError):
            direct_http._run_isolated(argv, b"", {}, 10)


def test_run_isolated_nonzero_exit_and_spent_budget_fail(monkeypatch):
    with pytest.raises(direct_http.DirectChatError):
        direct_http._run_isolated([sys.executable, "-I", "-c", "print('x'); raise SystemExit(3)"], b"", {}, 10)
    monkeypatch.setattr(direct_http.subprocess, "Popen", lambda *a, **k: pytest.fail("spawned"))
    for budget in (0, -1, float("nan")):
        with pytest.raises(direct_http.DirectChatError):
            direct_http._run_isolated([sys.executable], b"", {}, budget)


@pytest.mark.parametrize("remaining", [0, -1, 45.001, float("nan"), float("inf"), True, None, "3"])
def test_complete_chat_once_rejects_bad_budget(monkeypatch, remaining):
    monkeypatch.setattr(direct_http, "_run_isolated", lambda *a: pytest.fail("spawned"))
    with pytest.raises(direct_http.DirectChatError):
        direct_http.complete_chat_once(profile(), MESSAGES, remaining)


@pytest.mark.parametrize("messages", [
    [], None, "x", [{}], [{"role": "tool", "content": "x"}], [{"role": "user", "content": []}],
    [{"role": "user", "content": "x", "name": "y"}],
    [{"role": "user", "content": "x" * direct_http.MAX_WORKER_INPUT_BYTES}],
])
def test_complete_chat_once_rejects_bad_or_oversized_messages(monkeypatch, messages):
    monkeypatch.setattr(direct_http, "_run_isolated", lambda *a: pytest.fail("spawned"))
    with pytest.raises(direct_http.DirectChatError):
        direct_http.complete_chat_once(profile(), messages, 3)


def test_complete_chat_once_validates_profile_before_spawn(monkeypatch):
    monkeypatch.setattr(direct_http, "_run_isolated", lambda *a: pytest.fail("spawned"))
    with pytest.raises(direct_http.DirectChatError):
        direct_http.complete_chat_once(profile(api_key=""), MESSAGES, 3)


def test_complete_chat_once_command_environment_and_payload(monkeypatch):
    seen = []
    def runner(argv, payload, env, timeout):
        seen.append((argv, json.loads(payload), env, timeout))
        return b'{"reply":"ok"}'
    monkeypatch.setattr(direct_http, "_run_isolated", runner)
    assert direct_http.complete_chat_once(profile(), MESSAGES, 45, max_tokens=64) == "ok"
    argv, payload, env, timeout = seen[0]
    assert argv == [sys.executable, "-I", "-B", str(Path(direct_http.__file__).resolve()), "complete"]
    assert env == {"DOCICH_DIRECT_API_KEY": "SYNTHETIC_KEY"}
    assert "SYNTHETIC_KEY" not in json.dumps(payload) and payload["max_tokens"] == 64
    assert 0 < timeout <= 45


@pytest.mark.parametrize("raw,error", [
    (b'{"error":"rate_limit"}', direct_http.DirectChatRateLimit),
    (b'{"error":"other"}', direct_http.DirectChatError), (b'{"reply":1}', direct_http.DirectChatError),
    (b'{"reply":"a","extra":1}', direct_http.DirectChatError),
    (b'{"reply":"a","reply":"b"}', direct_http.DirectChatError),
    (b'', direct_http.DirectChatError), (b'{"reply":"trunc', direct_http.DirectChatError),
    (b'[]', direct_http.DirectChatError),
])
def test_complete_chat_once_strict_worker_response(monkeypatch, raw, error):
    monkeypatch.setattr(direct_http, "_run_isolated", lambda *a: raw)
    with pytest.raises(direct_http.DirectChatError) as caught:
        direct_http.complete_chat_once(profile(), MESSAGES, 3)
    assert type(caught.value) is error


# --- loopback end to end ---------------------------------------------------------

@pytest.fixture
def serve():
    servers = []
    def start(status=200, headers=(), body=b""):
        calls = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", 0))
                calls.append((self.path, self.headers.get("Authorization"), self.rfile.read(length)))
                self.send_response(status)
                for name, value in headers:
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        servers.append((server, thread))
        return f"http://127.0.0.1:{server.server_port}", calls
    yield start
    for server, thread in servers:
        server.shutdown()
        server.server_close()
        thread.join(5)


REPLY = json.dumps({"choices": [{"finish_reason": "stop", "message": {"content": "loopback reply"}}],
                    "usage": {"completion_tokens": 3}}).encode()


@pytest.mark.parametrize("name", ["compatible", "sarashina"])
def test_loopback_worker_posts_once_and_ignores_ambient_proxy(monkeypatch, serve, name):
    base, calls = serve(body=REPLY)
    proxy, proxied = serve(body=REPLY)
    for variable in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.setenv(variable, proxy)
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    assert direct_http.complete_chat_once(profile(name, base_url=base), MESSAGES, 20) == "loopback reply"
    assert len(calls) == 1 and not proxied
    assert calls[0][:2] == ("/chat/completions", "Bearer SYNTHETIC_KEY")


def test_loopback_worker_refuses_redirect(serve):
    target, followed = serve(body=REPLY)
    base, calls = serve(status=302, headers=(("Location", target + "/chat/completions"),))
    with pytest.raises(direct_http.DirectChatError):
        direct_http.complete_chat_once(profile("sarashina", base_url=base), MESSAGES, 20)
    assert len(calls) == 1 and not followed


def test_loopback_worker_reports_rate_limit_without_retry(serve):
    base, calls = serve(status=429, body=b"PRIVATE_PROVIDER_BODY")
    with pytest.raises(direct_http.DirectChatRateLimit, match="^LLM rate limited$"):
        direct_http.complete_chat_once(profile("sarashina", base_url=base), MESSAGES, 20)
    assert len(calls) == 1


def test_script_runs_directly_without_the_package(serve):
    base, calls = serve(body=REPLY)
    payload = {"base": base, "model": "synthetic", "messages": MESSAGES, "timeout": 20,
               "provider": "compatible", "upstream": "", "billing_mode": "", "raw_reply": False,
               "max_tokens": 500, "limits": "chat"}
    result = subprocess.run(
        [sys.executable, "-I", "-B", str(LLM_DIR / "direct_http.py"), "complete"],
        input=json.dumps(payload).encode(), env={direct_http.API_KEY_ENV: "SYNTHETIC_KEY"},
        capture_output=True, timeout=60)
    assert result.returncode == 0 and result.stderr == b""
    assert json.loads(result.stdout) == {"reply": "loopback reply"}
    assert len(calls) == 1


# --- worker input validation -------------------------------------------------------

def _payload(**changes):
    value = {"base": "https://example.invalid/v1", "model": "synthetic", "messages": MESSAGES,
             "timeout": 3, "provider": "compatible", "upstream": "", "billing_mode": "",
             "raw_reply": False, "max_tokens": 500, "limits": "chat"}
    value.update(changes)
    return json.dumps(value).encode()


def _worker(raw, argv=("complete",), environ=None):
    output = io.BytesIO()
    environ = {direct_http.API_KEY_ENV: "SYNTHETIC_KEY"} if environ is None else environ
    return direct_http._worker_main(list(argv), io.BytesIO(raw), output, environ), output.getvalue()


@pytest.mark.parametrize("raw,argv,environ", [
    (_payload(), (), None), (_payload(), ("answer",), None), (_payload(), ("complete", "x"), None),
    (_payload(), ("complete",), {}),
    (b"not json", ("complete",), None), (b"[]", ("complete",), None),
    (b'{"base":"a","base":"b"}', ("complete",), None),
    (_payload(extra=1), ("complete",), None), (_payload(raw_reply=1), ("complete",), None),
    (_payload(timeout=46), ("complete",), None), (_payload(timeout=True), ("complete",), None),
    (_payload(messages=[]), ("complete",), None), (_payload(model=1), ("complete",), None),
    (_payload(limits=None), ("complete",), None), (_payload(limits="unbounded"), ("complete",), None),
    (b" " * (direct_http.MAX_WORKER_INPUT_BYTES + 1), ("complete",), None),
])
def test_worker_rejects_invalid_input_without_post(monkeypatch, raw, argv, environ):
    monkeypatch.setattr(direct_http, "build_opener", lambda *a: pytest.fail("post"))
    assert _worker(raw, argv, environ) == (2, b"")


@pytest.mark.parametrize("change", [dict(max_tokens=501), dict(provider="unknown"), dict(upstream="x"),
                                    dict(limits="generation")])
def test_worker_failure_emits_nothing(monkeypatch, change):
    monkeypatch.setattr(direct_http, "build_opener", lambda *a: pytest.fail("post"))
    assert _worker(_payload(**change)) == (1, b"")


# --- label lanes -------------------------------------------------------------------

LANES = (("COMMENT", "comment", "AI_COMMENT_LANE_LOCK"), ("RADIO", "radio", "AI_RADIO_LANE_LOCK"),
         ("CORNER", "corner", "AI_CORNER_LANE_LOCK"), ("IMPROVE", "improve", "AI_IMPROVE_LANE_LOCK"),
         ("RESEARCH", "research", "AI_RESEARCH_LANE_LOCK"))


def test_label_lane_table():
    assert policy.LABEL_LANES == LANES


@pytest.mark.parametrize("prefix,lane,switch", LANES)
def test_label_lane_queue_assignment(tmp_path, prefix, lane, switch):
    label = prefix + ":topic"
    assert policy.validate_label(label) == label
    assert policy.label_lane(label) == lane
    queue = tmp_path / "generation_queue"
    assert _queue_path(tmp_path, label, {}) == queue / lane
    assert _queue_path(tmp_path, label, {switch: "1"}) == queue / lane
    split = _queue_path(tmp_path, label, {switch: "0"})
    assert split.parent == queue and split.name not in {name for _, name, _ in LANES}
    assert _queue_path(tmp_path, label, {switch: "0", "AI_GENERATION_QUEUE_LOCK_DIR": "/x"}) == Path("/x")
    others = {name: "0" for _, _, name in LANES if name != switch}
    assert _queue_path(tmp_path, label, others) == queue / lane


@pytest.mark.parametrize("label", ["", "OTHER", "comment", "radio:x", "PROBE", "X-COMMENT", "CORNER x"])
def test_validate_label_rejects_other_prefixes(label):
    with pytest.raises(LlmError):
        policy.validate_label(label)


def test_comment_and_radio_timeout_defaults_are_unchanged():
    spec = AgentSpec("opencode:x", "opencode", "x")
    assert policy.provider_timeout("COMMENT:x", spec, None, {}) == 90
    assert policy.provider_timeout("RADIO:x", spec, None, {}) == 240
    # CORNER/IMPROVE share the RADIO defaults (Phase 2); RESEARCH keeps the legacy ones.
    for label in ("CORNER:x", "IMPROVE:x"):
        assert policy.provider_timeout(label, spec, None, {}) == 240
        assert policy.queue_max_wait(label, {}) == 300
    assert policy.provider_timeout("RESEARCH:x", spec, None, {}) == 300
    assert policy.queue_max_wait("RESEARCH:x", {}) == 0


def test_provider_sets():
    assert "local" not in policy.SUPPORTED_PROVIDERS and "amd-api" in policy.SUPPORTED_PROVIDERS
    assert policy.DIRECT_CHAT_PROVIDERS == {"amd-api", "openrouter-api", "vercel-api",
                                            "cloudflare-api", "sarashina-api", "opencode-go-api"}
    assert policy.DIRECT_CHAT_PROVIDERS <= policy.SUPPORTED_PROVIDERS


# --- per-use limits: "chat" (Discord / research) vs "generation" (lane generation) --

def _reply(content="generated", *, finish="stop", tokens=3):
    return json.dumps({"choices": [{"finish_reason": finish, "message": {"content": content}}],
                       "usage": {"completion_tokens": tokens}}, ensure_ascii=False).encode()


def _opener(body):
    response = mock.MagicMock()
    response.__enter__.return_value = response
    response.read.side_effect = lambda size: body[:size]
    opener = mock.Mock()
    opener.open.return_value = response
    return opener


def _big_messages(size):
    return [{"role": "user", "content": "x" * size}]


def test_limits_table_keeps_the_chat_contract_and_fits_the_worker():
    assert direct_http.CHAT_LIMITS == direct_http.DirectLimits(500, 32768, 65536, 45.0)
    assert direct_http.CHAT_LIMITS.max_timeout_sec == direct_http.MAX_DIRECT_TIMEOUT_SEC == 45.0
    assert direct_http.GENERATION_LIMITS == direct_http.DirectLimits(8192, 196608, 196608, 240.0)
    assert direct_http.MAX_RESPONSE_BYTES == direct_http.CHAT_LIMITS.response_bytes
    assert direct_http.STRICT_PROPOSAL_REQUEST_BYTES == 16384
    generation = direct_http.GENERATION_LIMITS
    assert generation.max_tokens > 500 and generation.request_bytes > 32768
    assert generation.response_bytes > direct_http.MAX_RESPONSE_BYTES
    # The isolated worker must be able to carry a full request and reply.
    assert generation.request_bytes < direct_http.MAX_WORKER_INPUT_BYTES
    assert generation.response_bytes < direct_http.MAX_WORKER_OUTPUT_BYTES
    assert set(direct_http.DIRECT_LIMITS) == {"chat", "generation"}
    with pytest.raises(TypeError):
        direct_http.DIRECT_LIMITS["chat"] = generation


@pytest.mark.parametrize("limits,max_tokens,ok", [
    ("chat", None, True), ("chat", 500, True), ("chat", 501, False),
    ("generation", None, True), ("generation", 501, True), ("generation", 4096, True),
    ("generation", 8192, True), ("generation", 8193, False), ("generation", 0, False),
    ("generation", True, False),
    ("unbounded", None, False), (None, None, False),
])
def test_max_tokens_ceiling_per_use(limits, max_tokens, ok):
    expected = {"chat": 500, "generation": 8192}.get(limits)
    opener = _opener(_reply())
    with mock.patch.object(direct_http, "build_opener", return_value=opener):
        call = lambda: direct_http.post_chat_completion(profile("amd"), MESSAGES, max_tokens=max_tokens,
                                                         limits=limits)
        if not ok:
            with pytest.raises(direct_http.DirectChatError):
                call()
            opener.open.assert_not_called()
            return
        assert call() == "generated"
    sent = json.loads(opener.open.call_args.args[0].data)["max_tokens"]
    assert sent == (max_tokens if max_tokens is not None else expected)


def test_default_post_and_complete_keep_the_500_token_chat_contract(monkeypatch):
    opener = _opener(_reply())
    with mock.patch.object(direct_http, "build_opener", return_value=opener):
        direct_http.post_chat_completion(profile("amd"), MESSAGES)
    assert json.loads(opener.open.call_args.args[0].data)["max_tokens"] == 500
    seen = []
    monkeypatch.setattr(direct_http, "_run_isolated",
                        lambda argv, payload, env, timeout: seen.append(json.loads(payload)) or b'{"reply":"ok"}')
    assert direct_http.complete_chat_once(profile("amd"), MESSAGES, 10) == "ok"
    assert (seen[0]["max_tokens"], seen[0]["limits"]) == (500, "chat")
    with pytest.raises(direct_http.DirectChatError):
        direct_http.complete_chat_once(profile("amd"), MESSAGES, 10, max_tokens=501)
    assert direct_http.complete_chat_once(profile("amd"), MESSAGES, 10, limits="generation") == "ok"
    assert (seen[1]["max_tokens"], seen[1]["limits"]) == (8192, "generation")


@pytest.mark.parametrize("limits,timeout,ok", [
    ("chat", 45.0, True), ("chat", 45.5, False), ("chat", 90.0, False),
    ("generation", 45.5, True), ("generation", 90.0, True), ("generation", 120.0, True),
    ("generation", 240.0, True), ("generation", 240.5, False), ("generation", float("inf"), False),
])
def test_post_timeout_ceiling_per_use(limits, timeout, ok):
    opener = _opener(_reply())
    with mock.patch.object(direct_http, "build_opener", return_value=opener):
        call = lambda: direct_http.post_chat_completion(profile("amd"), MESSAGES, timeout_sec=timeout,
                                                         limits=limits)
        if not ok:
            with pytest.raises(direct_http.DirectChatError):
                call()
            opener.open.assert_not_called()
            return
        assert call() == "generated"
    assert opener.open.call_args.kwargs["timeout"] == timeout


@pytest.mark.parametrize("limits,timeout,ok", [
    ("chat", 45.0, True), ("chat", 46.0, False),
    ("generation", 90.0, True), ("generation", 120.0, True), ("generation", 240.0, True),
    ("generation", 241.0, False),
])
def test_complete_timeout_ceiling_per_use(monkeypatch, limits, timeout, ok):
    seen = []
    monkeypatch.setattr(direct_http, "_run_isolated",
                        lambda argv, payload, env, remaining: seen.append(json.loads(payload)) or b'{"reply":"ok"}')
    call = lambda: direct_http.complete_chat_once(profile("amd"), MESSAGES, timeout, limits=limits)
    if not ok:
        with pytest.raises(direct_http.DirectChatError):
            call()
        assert seen == []
        return
    assert call() == "ok"
    assert (seen[0]["timeout"], seen[0]["limits"]) == (timeout, limits)


@pytest.mark.parametrize("limits,timeout,code", [
    ("chat", 45, 0), ("chat", 46, 2), ("generation", 90, 0), ("generation", 120, 0),
    ("generation", 240, 0), ("generation", 241, 2),
])
def test_worker_timeout_ceiling_follows_the_requested_limits(monkeypatch, limits, timeout, code):
    seen = []

    def fake_post(settings, messages, **kwargs):
        seen.append(kwargs)
        return "worker reply"

    monkeypatch.setattr(direct_http, "post_chat_completion", fake_post)
    # post_chat_completion is replaced: only the worker's own input validation runs.
    raw = _payload(timeout=timeout, limits=limits)
    if code:
        assert _worker(raw) == (2, b"")
        assert seen == []
        return
    status, out = _worker(raw)
    assert (status, json.loads(out)) == (0, {"reply": "worker reply"})
    assert (seen[0]["timeout_sec"], seen[0]["limits"]) == (timeout, limits)


def test_generation_limits_are_refused_for_the_compatible_profile(monkeypatch):
    monkeypatch.setattr(direct_http, "_run_isolated", lambda *a: pytest.fail("spawn"))
    with mock.patch.object(direct_http, "build_opener") as opener:
        with pytest.raises(direct_http.DirectChatError):
            direct_http.post_chat_completion(profile("compatible"), MESSAGES, limits="generation")
    opener.assert_not_called()
    with pytest.raises(direct_http.DirectChatError):
        direct_http.complete_chat_once(profile("compatible"), MESSAGES, 10, limits="generation")


@pytest.mark.parametrize("limits,size,ok", [
    ("chat", 32000, True), ("chat", 33000, False),
    ("generation", 40000, True), ("generation", 190000, True), ("generation", 200000, False),
])
def test_named_request_body_cap_per_use(limits, size, ok):
    opener = _opener(_reply())
    with mock.patch.object(direct_http, "build_opener", return_value=opener):
        call = lambda: direct_http.post_chat_completion(profile("amd"), _big_messages(size), limits=limits)
        if ok:
            assert call() == "generated"
        else:
            with pytest.raises(direct_http.DirectChatError):
                call()
            opener.open.assert_not_called()


def test_strict_proposal_keeps_its_16_kib_request_cap():
    research = profile("compatible")
    with mock.patch.object(direct_http, "build_opener") as opener:
        with pytest.raises(direct_http.DirectChatError):
            direct_http.post_chat_completion(research, _big_messages(17000), max_tokens=256,
                                             strict_proposal=True)
    opener.assert_not_called()


@pytest.mark.parametrize("limits,size,ok", [
    ("chat", 60000, True), ("chat", 70000, False),
    ("generation", 70000, True), ("generation", 190000, True), ("generation", 200000, False),
])
def test_response_cap_per_use(limits, size, ok):
    body = _reply("y" * (size - 120), tokens=10)
    assert abs(len(body) - size) < 200
    opener = _opener(body)
    with mock.patch.object(direct_http, "build_opener", return_value=opener):
        call = lambda: direct_http.post_chat_completion(profile("amd"), MESSAGES, limits=limits,
                                                         raw_reply=True)
        if ok:
            assert call().startswith("yyy")
        else:
            with pytest.raises(direct_http.DirectChatError):
                call()
    assert opener.open.return_value.read.call_args.args[0] == (
        direct_http.DIRECT_LIMITS[limits].response_bytes + 1)


def test_long_json_reply_over_500_tokens_is_accepted_only_under_generation():
    slides = json.dumps({"slides": [{"title": f"見出し{i}", "body": "本文" * 300} for i in range(7)]},
                        ensure_ascii=False)
    body = _reply(slides, tokens=1800)
    with mock.patch.object(direct_http, "build_opener", return_value=_opener(body)):
        assert json.loads(direct_http.post_chat_completion(
            profile("amd"), MESSAGES, limits="generation", raw_reply=True))["slides"][6]["title"] == "見出し6"
    # The chat contract still rejects usage above its 500-token ceiling.
    with mock.patch.object(direct_http, "build_opener", return_value=_opener(body)):
        with pytest.raises(direct_http.DirectChatError):
            direct_http.post_chat_completion(profile("amd"), MESSAGES, raw_reply=True)


@pytest.mark.parametrize("limits", ["chat", "generation"])
def test_length_finish_is_a_distinct_failure(limits):
    body = _reply('{"slides": [{"title": "途中', finish="length", tokens=10)
    with mock.patch.object(direct_http, "build_opener", return_value=_opener(body)):
        with pytest.raises(direct_http.DirectChatTruncated, match="^LLM reply truncated$"):
            direct_http.post_chat_completion(profile("amd"), MESSAGES, limits=limits, raw_reply=True)
    assert issubclass(direct_http.DirectChatTruncated, direct_http.DirectChatError)
    assert not issubclass(direct_http.DirectChatTruncated, direct_http.DirectChatRateLimit)


@pytest.mark.parametrize("finish", [None, "tool_calls", "content_filter"])
def test_other_non_stop_finishes_stay_generic_failures(finish):
    body = _reply("partial", finish=finish)
    with mock.patch.object(direct_http, "build_opener", return_value=_opener(body)):
        with pytest.raises(direct_http.DirectChatError) as caught:
            direct_http.post_chat_completion(profile("amd"), MESSAGES, limits="generation")
    assert type(caught.value) is direct_http.DirectChatError
    assert caught.value.reason == "invalid_response"


def test_worker_reports_truncation_as_a_fixed_token(serve):
    base, calls = serve(body=_reply("PRIVATE_PARTIAL_TEXT", finish="length"))
    with pytest.raises(direct_http.DirectChatTruncated):
        direct_http.complete_chat_once(profile("sarashina", base_url=base), MESSAGES, 20,
                                       limits="generation", raw_reply=True)
    assert len(calls) == 1
    raw, out = _worker(_payload(base=base, provider="sarashina", model="sarashina3-nano",
                                limits="generation", max_tokens=4096, raw_reply=True))
    assert (raw, json.loads(out)) == (0, {"error": "truncated"})


def test_call_agent_generation_over_loopback_accepts_long_prompt_and_reply(serve):
    """Real _direct_chat -> isolated worker -> POST; only the endpoint is local."""
    long_reply = "長い台本です。" * 1200
    base, calls = serve(body=_reply(long_reply, tokens=2500))
    spec = AgentSpec("sarashina-api:sarashina3-nano", "sarashina-api", "sarashina3-nano")
    env = {"SARASHINA_RELAY_TOKEN": "SYNTHETIC_KEY", "DOCICH_CHAT_SARASHINA_UPSTREAM": base}
    prompt = "資料" * 20000  # ~120 KB of UTF-8: over the old 32 KiB request cap
    result = call_agent(spec, DispatchRequest("CORNER:test", prompt, (spec,)), timeout=20, env=env)
    assert (result.returncode, result.output) == (0, long_reply)
    sent = json.loads(calls[0][2])
    assert sent["max_tokens"] == direct_http.GENERATION_LIMITS.max_tokens
    assert len(calls[0][2]) > 32768


def test_call_agent_image_over_loopback_sends_image_and_reports_images_sent(serve):
    image = images.ImageAttachment.from_rgb(bytes([0, 255, 0]) * 4, 2, 2)
    base, calls = serve(body=_reply("screen reply", tokens=4))
    spec = AgentSpec("sarashina-api:sarashina3-nano", "sarashina-api", "sarashina3-nano")
    env = {"SARASHINA_RELAY_TOKEN": "SYNTHETIC_KEY",
           "DOCICH_CHAT_SARASHINA_UPSTREAM": base,
           "DOCICH_LLM_IMAGE_AGENTS": spec.raw}
    request = DispatchRequest("COMMENT", "screen prompt", (spec,), images=(image,),
                              image_guard=lambda: True)
    result = call_agent(spec, request, timeout=20, env=env)
    assert (result.returncode, result.output, result.images_sent) == (0, "screen reply", 1)
    sent = json.loads(calls[0][2])
    content = sent["messages"][0]["content"]
    assert [part["type"] for part in content] == ["text", "image_url"]
    assert content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_call_agent_generation_truncation_is_classified(serve):
    base, calls = serve(body=_reply("PRIVATE_PARTIAL_TEXT", finish="length"))
    spec = AgentSpec("sarashina-api:sarashina3-nano", "sarashina-api", "sarashina3-nano")
    env = {"SARASHINA_RELAY_TOKEN": "SYNTHETIC_KEY", "DOCICH_CHAT_SARASHINA_UPSTREAM": base}
    result = call_agent(spec, DispatchRequest("RADIO:test", "synthetic", (spec,)), timeout=20, env=env)
    assert (result.returncode, result.failure_kind, result.detail, result.output) == (
        1, "truncated", "truncated", "")
    assert "PRIVATE_PARTIAL_TEXT" not in repr(result)
    assert len(calls) == 1


def test_worker_serves_a_legacy_payload_without_limits_as_chat(serve):
    """Deploy skew: a parent on the previous module sends the old nine fields."""
    base, calls = serve(body=_reply("legacy reply", tokens=3))
    legacy = json.loads(_payload(base=base, provider="sarashina", model="sarashina3-nano",
                                 raw_reply=True))
    del legacy["limits"]
    code, out = _worker(json.dumps(legacy).encode())
    assert (code, json.loads(out)) == (0, {"reply": "legacy reply"})
    assert json.loads(calls[0][2])["max_tokens"] == 500
    # Without "limits" the chat ceilings apply: 501 tokens is still refused.
    calls.clear()
    assert _worker(json.dumps({**legacy, "max_tokens": 501}).encode()) == (1, b"")
    assert calls == []
    # Unknown extra keys are still refused, with or without "limits".
    assert _worker(json.dumps({**legacy, "extra": 1}).encode()) == (2, b"")


def _sent_request(settings):
    opener = _opener(REPLY)
    with mock.patch.object(direct_http, "build_opener", return_value=opener):
        direct_http.post_chat_completion(settings, MESSAGES)
    return opener.open.call_args.args[0]


def test_opencode_go_session_id_is_fresh_per_request():
    first = _sent_request(profile("opencode-go")).get_header("X-opencode-session")
    second = _sent_request(profile("opencode-go")).get_header("X-opencode-session")
    assert re.fullmatch(r"[0-9a-f]{32}", first) and re.fullmatch(r"[0-9a-f]{32}", second)
    assert first != second


CLOUDFLARE_PROFILE = direct_http.DirectChatSettings(
    api_key="SYNTHETIC_KEY", provider="cloudflare", model="@cf/meta/llama-3.1-8b-instruct-fp8-fast",
    base_url="https://api.cloudflare.com/client/v4/accounts/" + "0" * 32 + "/ai/v1")


@pytest.mark.parametrize("name", ["amd", "cloudflare", "sarashina", "openrouter", "vercel"])
def test_other_profiles_send_no_opencode_session(name):
    settings = CLOUDFLARE_PROFILE if name == "cloudflare" else profile(name)
    request = _sent_request(settings)
    assert request.get_header("X-opencode-session") is None
    assert request.get_header("User-agent") != "docich-direct/1.0"


CF_DEEPSEEK = "@cf/deepseek-ai/deepseek-v4.1-flash-1214"
CF_MUSE = "meta/muse-ember-1.1"


def test_cloudflare_deepseek_v41_flash_is_registered_and_accepted():
    assert CF_DEEPSEEK in direct_http.DIRECT_CHAT_MODELS["cloudflare"]
    assert direct_http._model_shape_ok("cloudflare", CF_DEEPSEEK)
    env = {"DOCICH_CHAT_CLOUDFLARE_ACCOUNT_ID": "0" * 32, "CLOUDFLARE_API_TOKEN": "SYNTHETIC_KEY"}
    settings = direct_http.direct_settings_from_env(
        "cloudflare", CF_DEEPSEEK.removeprefix("@"), env)
    assert settings.model == CF_DEEPSEEK
    assert settings.base_url == "https://api.cloudflare.com/client/v4/accounts/" + "0" * 32 + "/ai/v1"
    assert direct_http.direct_chat_options(settings) == {"options": {"rejectIfBusy": True}}
    # The neighbouring IDs stay outside the allowlist.
    for near in ("cf/deepseek-ai/deepseek-v4.1-flash", "cf/deepseek-ai/deepseek-v4.1-flash-1215"):
        with pytest.raises(direct_http.DirectChatError):
            direct_http.direct_settings_from_env("cloudflare", near, env)


def test_cloudflare_muse_ember_11_is_registered_and_accepted():
    assert CF_MUSE in direct_http.DIRECT_CHAT_MODELS["cloudflare"]
    assert direct_http._model_shape_ok("cloudflare", CF_MUSE)
    env = {"DOCICH_CHAT_CLOUDFLARE_ACCOUNT_ID": "0" * 32, "CLOUDFLARE_API_TOKEN": "SYNTHETIC_KEY"}
    settings = direct_http.direct_settings_from_env("cloudflare", CF_MUSE, env)
    assert settings.model == CF_MUSE
    assert settings.base_url == "https://api.cloudflare.com/client/v4/accounts/" + "0" * 32 + "/ai/v1"
    assert direct_http.direct_chat_options(settings) == {"options": {"rejectIfBusy": True}}
    # Neighbouring or unprefixed Workers AI IDs stay outside the allowlist.
    for near in ("meta/muse-ember-1.1-free", "meta/muse-ember-1.0", "cf/meta/muse-ember-1.1"):
        with pytest.raises(direct_http.DirectChatError):
            direct_http.direct_settings_from_env("cloudflare", near, env)


# --- failure detail reasons (bounded, no body/URL/header/key exposure) -----------

def _post_error(monkeypatch, exc, *, provider="amd", **kwargs):
    opener = mock.Mock()
    opener.open.side_effect = exc
    with mock.patch.object(direct_http, "build_opener", return_value=opener):
        with pytest.raises(direct_http.DirectChatError) as caught:
            direct_http.post_chat_completion(profile(provider), MESSAGES, **kwargs)
    return caught.value


@pytest.mark.parametrize("code,reason", [
    (400, "http_400"), (401, "http_401"), (403, "http_403"), (404, "http_404"),
    (418, "http_4xx"), (500, "http_5xx"), (503, "http_5xx"),
    (302, "http_other"),
])
def test_post_http_error_reason_classification(monkeypatch, code, reason):
    from urllib.error import HTTPError
    exc = HTTPError("https://example.invalid/v1/chat/completions", code, "PRIVATE_HEADER", {},
                    io.BytesIO(b"PRIVATE_BODY"))
    caught = _post_error(monkeypatch, exc)
    assert type(caught) is direct_http.DirectChatError
    assert caught.reason == reason
    assert str(caught) == "LLM request failed"
    assert "PRIVATE" not in str(caught) and "PRIVATE" not in repr(caught.reason)


def test_named_and_compatible_429_are_classified_differently(monkeypatch):
    from urllib.error import HTTPError
    named = HTTPError("https://example.invalid", 429, "PRIVATE_HEADER", {}, io.BytesIO(b"PRIVATE_BODY"))
    caught = _post_error(monkeypatch, named, provider="amd")
    assert type(caught) is direct_http.DirectChatRateLimit
    assert caught.reason == "rate_limit"
    assert str(caught) == "LLM rate limited"
    compatible = HTTPError("https://example.invalid", 429, "PRIVATE_HEADER", {}, io.BytesIO(b"PRIVATE_BODY"))
    caught = _post_error(monkeypatch, compatible, provider="compatible")
    assert type(caught) is direct_http.DirectChatError and caught.reason == "http_429"


@pytest.mark.parametrize("exc,reason", [
    (TimeoutError("PRIVATE_TIMEOUT"), "timeout"),
    (OSError("PRIVATE_TRANSPORT"), "transport_error"),
])
def test_post_network_error_reasons(monkeypatch, exc, reason):
    caught = _post_error(monkeypatch, exc)
    assert type(caught) is direct_http.DirectChatError
    assert caught.reason == reason
    assert "PRIVATE" not in str(caught) and "PRIVATE" not in repr(caught.reason)


def test_post_urlerror_timeout_and_transport_reasons(monkeypatch):
    import socket
    from urllib.error import URLError
    assert _post_error(monkeypatch, URLError(TimeoutError("PRIVATE"))).reason == "timeout"
    assert _post_error(monkeypatch, URLError(socket.timeout("PRIVATE"))).reason == "timeout"
    assert _post_error(monkeypatch, URLError(OSError("PRIVATE"))).reason == "transport_error"


def test_post_http_exception_and_bad_json_reasons(monkeypatch):
    import http.client
    assert _post_error(monkeypatch, http.client.HTTPException("PRIVATE")).reason == "transport_error"
    assert _post_error(monkeypatch, ValueError("PRIVATE")).reason == "invalid_response"
    assert _post_error(monkeypatch, KeyError("PRIVATE")).reason == "invalid_response"
    assert _post_error(monkeypatch, TypeError("PRIVATE")).reason == "invalid_response"


def test_post_input_and_profile_errors_carry_reasons(monkeypatch):
    with mock.patch.object(direct_http, "build_opener") as opener:
        with pytest.raises(direct_http.DirectChatError) as caught:
            direct_http.post_chat_completion(profile("amd"), MESSAGES, timeout_sec=0)
        assert caught.value.reason == "invalid_request"
        with pytest.raises(direct_http.DirectChatError) as caught:
            direct_http.post_chat_completion(profile("compatible"), MESSAGES, limits="generation")
        assert caught.value.reason == "invalid_request"
        with pytest.raises(direct_http.DirectChatError) as caught:
            direct_http.post_chat_completion(profile("amd", api_key=""), MESSAGES)
        assert caught.value.reason == "invalid_profile"
        opener.assert_not_called()
    with pytest.raises(direct_http.DirectChatError) as caught:
        direct_http.direct_chat_options(profile("amd", api_key=""))
    assert caught.value.reason == "invalid_profile"
    with pytest.raises(direct_http.DirectChatError) as caught:
        direct_http.DirectChatSettings.from_profile(object())
    assert caught.value.reason == "invalid_profile"
    with pytest.raises(direct_http.DirectChatError) as caught:
        direct_http._limits("bogus")
    assert caught.value.reason == "invalid_request"
    with pytest.raises(direct_http.DirectChatError) as caught:
        direct_http._max_tokens(501, direct_http.CHAT_LIMITS)
    assert caught.value.reason == "invalid_request"


@pytest.mark.parametrize("token", sorted(direct_http.WORKER_REPORTABLE_REASONS))
def test_complete_chat_once_round_trips_reportable_worker_tokens(monkeypatch, token):
    monkeypatch.setattr(direct_http, "_run_isolated",
                        lambda *a: json.dumps({"error": token}).encode())
    with pytest.raises(direct_http.DirectChatError) as caught:
        direct_http.complete_chat_once(profile(), MESSAGES, 3)
    assert type(caught.value) is direct_http.DirectChatError
    assert caught.value.reason == token
    assert str(caught.value) == "LLM request failed"


@pytest.mark.parametrize("raw", [
    b'{"error":"invalid_request"}', b'{"error":"invalid_profile"}',
    b'{"error":"worker_error"}', b'{"error":"bogus"}', b'{"error":1}',
    b'{"error":"timeout","extra":1}',
])
def test_complete_chat_once_unknown_worker_tokens_are_invalid_response(monkeypatch, raw):
    monkeypatch.setattr(direct_http, "_run_isolated", lambda *a: raw)
    with pytest.raises(direct_http.DirectChatError) as caught:
        direct_http.complete_chat_once(profile(), MESSAGES, 3)
    assert type(caught.value) is direct_http.DirectChatError
    assert caught.value.reason == "invalid_response"


def test_complete_chat_once_truncated_token_and_internal_failures(monkeypatch):
    monkeypatch.setattr(direct_http, "_run_isolated",
                        lambda *a: b'{"error":"truncated"}')
    with pytest.raises(direct_http.DirectChatTruncated) as caught:
        direct_http.complete_chat_once(profile(), MESSAGES, 3)
    assert caught.value.reason == "truncated"
    monkeypatch.setattr(direct_http, "_run_isolated",
                        lambda *a: (_ for _ in ()).throw(OSError("PRIVATE_SPAWN")))
    with pytest.raises(direct_http.DirectChatError) as caught:
        direct_http.complete_chat_once(profile(), MESSAGES, 3)
    assert caught.value.reason == "worker_error"
    assert "PRIVATE" not in str(caught.value)
    monkeypatch.setattr(direct_http, "_run_isolated", lambda *a: b"not json")
    with pytest.raises(direct_http.DirectChatError) as caught:
        direct_http.complete_chat_once(profile(), MESSAGES, 3)
    assert caught.value.reason == "invalid_response"


def test_complete_chat_once_input_errors_carry_reasons(monkeypatch):
    monkeypatch.setattr(direct_http, "_run_isolated", lambda *a: pytest.fail("spawned"))
    with pytest.raises(direct_http.DirectChatError) as caught:
        direct_http.complete_chat_once(profile(), MESSAGES, 0)
    assert caught.value.reason == "invalid_request"
    with pytest.raises(direct_http.DirectChatError) as caught:
        direct_http.complete_chat_once(profile(), [], 3)
    assert caught.value.reason == "invalid_request"
    with pytest.raises(direct_http.DirectChatError) as caught:
        direct_http.complete_chat_once(profile(), MESSAGES, 3, limits="bogus")
    assert caught.value.reason == "invalid_request"


def test_run_isolated_failure_reasons(monkeypatch):
    with pytest.raises(direct_http.DirectChatError) as caught:
        direct_http._run_isolated([sys.executable, "-I", "-c", "import time; time.sleep(5)"],
                                  b"", {}, 0.2)
    assert caught.value.reason == "worker_timeout"
    with pytest.raises(direct_http.DirectChatError) as caught:
        direct_http._run_isolated([sys.executable, "-I", "-c", "raise SystemExit(3)"], b"", {}, 10)
    assert caught.value.reason == "worker_error"
    with pytest.raises(direct_http.DirectChatError) as caught:
        direct_http._run_isolated([sys.executable], b"", {}, 0)
    assert caught.value.reason == "invalid_request"


def test_worker_emits_reportable_reason_and_silences_input_errors(monkeypatch):
    def raise_reason(*args, **kwargs):
        raise direct_http.DirectChatError("LLM request failed", reason="http_404")
    monkeypatch.setattr(direct_http, "post_chat_completion", raise_reason)
    assert _worker(_payload()) == (0, b'{"error":"http_404"}')

    def raise_input(*args, **kwargs):
        raise direct_http.DirectChatError("LLM request failed", reason="invalid_request")
    monkeypatch.setattr(direct_http, "post_chat_completion", raise_input)
    assert _worker(_payload()) == (1, b"")
