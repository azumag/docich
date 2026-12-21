"""Tests for the owner-only synthetic image model probe (no real network)."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PROBE = ROOT / "ops" / "vm_actions" / "probe_image_model.py"


def load_probe():
    spec = importlib.util.spec_from_file_location("probe_image_model", str(PROBE))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_tiny_jpeg_fixture_is_accepted_by_direct_http_validator():
    module = load_probe()
    from docich.llm import direct_http
    import base64
    raw = base64.b64decode(module.TINY_JPEG_BASE64)
    assert raw[:2] == b"\xff\xd8" and raw[-2:] == b"\xff\xd9"
    messages = [{"role": "user", "content": [
        {"type": "text", "text": module.PROBE_PROMPT},
        {"type": "image_url", "image_url": {
            "url": "data:image/jpeg;base64," + module.TINY_JPEG_BASE64}},
    ]}]
    assert direct_http._valid_messages(messages)


def test_probe_model_sends_one_synthetic_image_and_returns_fixed_fields(monkeypatch):
    module = load_probe()
    seen = []
    monkeypatch.setattr(
        module.direct_http, "complete_chat_once",
        lambda settings, messages, timeout, **kwargs: seen.append((settings, messages, kwargs)) or "7")
    env = {"OPENCODE_GO_API_KEY": "SYNTHETIC_KEY"}
    result = module.probe_model("opencode-go-api:muse-ember-1.1", env)
    assert result == {"model": "opencode-go-api:muse-ember-1.1", "status": "ok",
                      "failure_kind": None}
    assert seen[0][0].model == "muse-ember-1.1"
    content = seen[0][1][0]["content"]
    assert [part["type"] for part in content] == ["text", "image_url"]
    assert seen[0][2] == {"raw_reply": True, "limits": "generation"}
    assert seen[0][1][0]["content"][0]["text"] == module.PROBE_PROMPT


def test_probe_model_rejects_image_ignoring_or_refusing_answers(monkeypatch):
    module = load_probe()
    for answer in ("I cannot see the image.", "I do not process images.", "The digit is 3.", ""):
        monkeypatch.setattr(module.direct_http, "complete_chat_once",
                            lambda *a, _answer=answer, **k: _answer)
        result = module.probe_model("opencode-go-api:muse-ember-1.1",
                                    {"OPENCODE_GO_API_KEY": "SYNTHETIC_KEY"})
        assert result["status"] == "failed"
        assert result["failure_kind"] == ("empty_output" if not answer else "image_challenge_failed")


def test_probe_model_loads_only_openrouter_probe_settings_from_owner_env(tmp_path, monkeypatch):
    module = load_probe()
    home = tmp_path / "home"
    (home / "soren").mkdir(parents=True)
    env_file = home / "soren" / ".env"
    env_file.write_text(
        "OPENROUTER_API_KEY=SYNTHETIC_OPENROUTER_KEY\n"
        "DOCICH_CHAT_OPENROUTER_UPSTREAM=openai\n"
        "DOCICH_CHAT_OPENROUTER_BILLING_MODE=credits_only\n", encoding="utf-8")
    env_file.chmod(0o600)
    seen = []
    monkeypatch.setattr(
        module.direct_http, "complete_chat_once",
        lambda settings, messages, timeout, **kwargs: seen.append(settings) or "7")
    restricted = {"HOME": str(home), "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
    result = module.probe_model("openrouter-api:openai/gpt-4.1-nano", restricted)
    assert result == {"model": "openrouter-api:openai/gpt-4.1-nano", "status": "ok",
                      "failure_kind": None}
    assert seen[0].api_key == "SYNTHETIC_OPENROUTER_KEY"
    assert seen[0].upstream == "openai" and seen[0].billing_mode == "credits_only"
    assert "OPENROUTER_API_KEY" not in restricted


def test_probe_model_maps_transport_failure_to_fixed_reason(monkeypatch):
    module = load_probe()

    def fail(*args, **kwargs):
        raise module.direct_http.DirectChatError("PRIVATE_PROVIDER_TEXT", reason="http_400")

    monkeypatch.setattr(module.direct_http, "complete_chat_once", fail)
    result = module.probe_model("opencode-go-api:muse-ember-1.1",
                                {"OPENCODE_GO_API_KEY": "SYNTHETIC_KEY"})
    assert result == {"model": "opencode-go-api:muse-ember-1.1", "status": "failed",
                      "failure_kind": "http_400"}
    assert "PRIVATE_PROVIDER_TEXT" not in json.dumps(result)


def test_probe_model_rejects_unlisted_model_without_network(monkeypatch):
    module = load_probe()
    monkeypatch.setattr(module.direct_http, "complete_chat_once",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))
    result = module.probe_model("opencode-go-api:not-allowed", {})
    assert result["status"] == "failed" and result["failure_kind"] == "invalid_profile"


def test_collect_and_write_result_are_bounded_and_private(tmp_path, monkeypatch):
    module = load_probe()
    monkeypatch.setattr(module, "probe_model",
                        lambda model, env: {"model": model, "status": "ok", "failure_kind": None})
    result = module.collect(
        models="opencode-go-api:muse-ember-1.1,openrouter-api:openai/gpt-4.1-nano,extra",
        scene_file=str(tmp_path / "missing.json"), env={})
    assert set(result) == {"version", "generated_at", "pillow", "ffmpeg", "scene_ready", "models"}
    assert result["scene_ready"] is False
    assert [item["model"] for item in result["models"]] == [
        "opencode-go-api:muse-ember-1.1", "openrouter-api:openai/gpt-4.1-nano", "extra"]
    path = tmp_path / "probe.json"
    module._write_result(path, result)
    assert path.stat().st_mode & 0o777 == 0o600
    assert json.loads(path.read_text(encoding="utf-8")) == result
    assert list(tmp_path.glob(".probe.json.*")) == []
