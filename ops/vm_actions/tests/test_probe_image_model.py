"""Tests for the owner-only synthetic image model probe (no real network)."""
from __future__ import annotations

import base64
import importlib.util
import io
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PROBE = ROOT / "ops" / "vm_actions" / "probe_image_model.py"


def load_probe():
    spec = importlib.util.spec_from_file_location("probe_image_model", str(PROBE))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def challenge(module, digit):
    for item_digit, image in module.CHALLENGE_IMAGES:
        if item_digit == digit:
            return (item_digit, image)
    raise AssertionError(digit)


def test_challenge_fixtures_are_valid_digit_jpegs_and_selection_is_random():
    module = load_probe()
    from docich.llm import direct_http
    from PIL import Image
    assert [digit for digit, _ in module.CHALLENGE_IMAGES] == ["1", "2", "4", "7", "9"]
    for digit, image in module.CHALLENGE_IMAGES:
        raw = base64.b64decode(image)
        assert raw[:2] == b"\xff\xd8" and raw[-2:] == b"\xff\xd9"
        decoded = Image.open(io.BytesIO(raw))
        decoded.load()
        assert decoded.size == (64, 64)
        messages = [{"role": "user", "content": [
            {"type": "text", "text": module.PROBE_PROMPT},
            {"type": "image_url", "image_url": {
                "url": "data:image/jpeg;base64," + image}},
        ]}]
        assert direct_http._valid_messages(messages)
    selected = module._select_challenges()
    assert len(selected) == module.PROBE_CHALLENGES
    assert len({digit for digit, _ in selected}) == module.PROBE_CHALLENGES
    assert all(item in module.CHALLENGE_IMAGES for item in selected)


def test_probe_model_requires_every_selected_challenge_in_exact_format(monkeypatch):
    module = load_probe()
    selected = [challenge(module, d) for d in ("1", "2", "4")]
    answers = iter(["1", "2", "4"])
    seen = []
    monkeypatch.setattr(
        module.direct_http, "complete_chat_once",
        lambda settings, messages, timeout, **kwargs: seen.append((settings, messages, kwargs)) or next(answers))
    env = {"OPENCODE_GO_API_KEY": "SYNTHETIC_KEY"}
    result = module.probe_model("opencode-go-api:muse-ember-1.1", env, challenges=selected)
    assert result == {"model": "opencode-go-api:muse-ember-1.1", "status": "ok",
                      "failure_kind": None}
    assert len(seen) == 3
    assert seen[0][0].model == "muse-ember-1.1"
    content = seen[0][1][0]["content"]
    assert [part["type"] for part in content] == ["text", "image_url"]
    assert seen[0][2] == {"raw_reply": True, "limits": "generation"}


def test_probe_model_rejects_guessing_wrong_or_explained_answers(monkeypatch):
    module = load_probe()
    selected = [challenge(module, d) for d in ("1", "2", "4")]
    for outputs, failure in (
        (["7", "7", "7"], "image_challenge_failed"),
        (["My guess is 1", "2", "4"], "image_challenge_failed"),
        (["The digit is 1", "2", "4"], "image_challenge_failed"),
        (["1", "", "4"], "empty_output"),
        (["1", "I cannot see the image.", "4"], "image_challenge_failed"),
    ):
        answers = iter(outputs)
        monkeypatch.setattr(module.direct_http, "complete_chat_once",
                            lambda *a, _answers=answers, **k: next(_answers))
        result = module.probe_model("opencode-go-api:muse-ember-1.1",
                                    {"OPENCODE_GO_API_KEY": "SYNTHETIC_KEY"},
                                    challenges=selected)
        assert result["status"] == "failed" and result["failure_kind"] == failure, outputs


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
    result = module.probe_model("openrouter-api:openai/gpt-4.1-nano", restricted,
                                challenges=[challenge(module, "7")])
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
                                {"OPENCODE_GO_API_KEY": "SYNTHETIC_KEY"},
                                challenges=[challenge(module, "7")])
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
