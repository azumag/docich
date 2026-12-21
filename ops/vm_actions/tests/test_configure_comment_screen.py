"""Tests for the owner-only comment screen configurator (no real VM/network)."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "ops" / "vm_actions" / "configure_comment_screen.py"


def load_script():
    spec = importlib.util.spec_from_file_location("configure_comment_screen", str(SCRIPT))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_docich_root(tmp_path, chain="amd-api:DeepSeek-V4.1-Flash,opencode-go-api:muse-ember-1.1"):
    root = tmp_path / "docich"
    config = root / "config"
    config.mkdir(parents=True)
    (config / "docich.soren-live.toml").write_text(
        f'[llm.chains]\ndirect_default = "{chain}"\n', encoding="utf-8")
    return root


def base_env(*, openrouter=False):
    lines = [
        "KEEP=1",
        "COMMENT_CLASSIFIER_BACKEND=jev",
        "TYPESAFE_API_KEY=SYNTHETIC_KEY",
        "OPENCODE_GO_API_KEY=SYNTHETIC_OPENCODE_KEY",
    ]
    if openrouter:
        lines += ["OPENROUTER_API_KEY=SYNTHETIC_OPENROUTER_KEY",
                  "DOCICH_CHAT_OPENROUTER_BILLING_MODE=credits_only"]
    return "\n".join(lines) + "\n"


def test_screen_values_accepts_only_reviewed_models_and_shapes():
    module = load_script()
    values = module.screen_values(
        display=":99.0", size="1280x720",
        scene_file="/home/ubuntu/docich/run-soren-live/game_switch.json",
        image_agent="opencode-go-api:muse-ember-1.1")
    assert values["COMMENT_SCREEN_CONTEXT_ENABLED"] == "1"
    assert values["COMMENT_SCREEN_CAPTURE_APPROVED"] == "1"
    assert values["DOCICH_LLM_IMAGE_AGENTS"] == "opencode-go-api:muse-ember-1.1"
    for agent in ("opencode-go-api:unknown", "local:vision", ""):
        with pytest.raises(module.ConfigureError):
            module.screen_values(display=":99.0", size="1280x720",
                                 scene_file="/home/ubuntu/docich/run-soren-live/game_switch.json",
                                 image_agent=agent)
    for display, size, scene in (("99", "1280x720", "/x"), (":99.0", "1280", "/x"),
                                 (":99.0", "1280x720", "relative"), (":99.0", "1280x720", "/a/../x")):
        with pytest.raises(module.ConfigureError):
            module.screen_values(display=display, size=size, scene_file=scene,
                                 image_agent="opencode-go-api:muse-ember-1.1")


def test_resolve_screen_chain_with_production_toml_covers_both_choices():
    module = load_script()
    production = ROOT / "config" / "docich.soren-live.toml"
    muse = module._resolve_screen_chain("@direct_default", production,
                                        "opencode-go-api:muse-ember-1.1")
    assert "opencode-go-api:muse-ember-1.1" in muse.split(",")
    assert "amd-api:DeepSeek-V4.1-Flash" in muse.split(",")
    assert muse.split(",").count("opencode-go-api:muse-ember-1.1") == 1
    openrouter = module._resolve_screen_chain("@direct_default", production,
                                              "openrouter-api:openai/gpt-4.1-nano")
    assert "openrouter-api:openai/gpt-4.1-nano" in openrouter.split(",")
    assert "amd-api:DeepSeek-V4.1-Flash" in openrouter.split(",")
    assert "opencode-go-api:muse-ember-1.1" in openrouter.split(",")
    assert openrouter.split(",")[-1] == "openrouter-api:openai/gpt-4.1-nano"


def test_rewrite_env_backs_up_and_preserves_unrelated_lines(tmp_path):
    module = load_script()
    env_file = tmp_path / ".env"
    original = "KEEP=1\nCOMMENT_SCREEN_CONTEXT_ENABLED=0\nOTHER=2\n"
    env_file.write_text(original, encoding="utf-8")
    env_file.chmod(0o600)
    lines = ["COMMENT_SCREEN_CONTEXT_ENABLED=1\n", "DOCICH_LLM_IMAGE_AGENTS=opencode-go-api:muse-ember-1.1\n"]
    backup = module._rewrite_env(env_file, ("COMMENT_SCREEN_CONTEXT_ENABLED", "DOCICH_LLM_IMAGE_AGENTS"), lines)
    assert backup.read_text(encoding="utf-8") == original
    assert backup.stat().st_mode & 0o777 == 0o600
    updated = env_file.read_text(encoding="utf-8")
    assert "KEEP=1" in updated and "OTHER=2" in updated
    assert updated.count("COMMENT_SCREEN_CONTEXT_ENABLED=") == 1
    assert "COMMENT_SCREEN_CONTEXT_ENABLED=1" in updated
    assert "DOCICH_LLM_IMAGE_AGENTS=opencode-go-api:muse-ember-1.1" in updated
    assert list(tmp_path.glob(".env.screen-*")) == []


def test_main_enable_and_disable_restart_chat_worker_and_write_fixed_result(tmp_path, monkeypatch):
    module = load_script()
    soren = tmp_path / "soren"
    soren.mkdir(parents=True)
    env_file = soren / ".env"
    env_file.write_text(base_env(), encoding="utf-8")
    env_file.chmod(0o600)
    docich = make_docich_root(tmp_path)
    preflight = []
    restarted = []

    monkeypatch.setattr(module, "preflight_capture", lambda values: preflight.append(values))
    monkeypatch.setattr(module.jev, "restart_chat_worker_verified",
                        lambda root, *, verify: restarted.append((root, verify)) or (100, 200))
    output = tmp_path / "configure.json"
    rc = module.main(["--soren-root", str(soren), "--docich-root", str(docich),
                      "--output", str(output),
                      "--image-agent", "opencode-go-api:muse-ember-1.1"])
    assert rc == 0
    assert len(preflight) == 1
    text = env_file.read_text(encoding="utf-8")
    assert "COMMENT_SCREEN_CONTEXT_ENABLED=1" in text
    assert "DOCICH_COMMENT_SCREEN_AGENTS=amd-api:DeepSeek-V4.1-Flash,opencode-go-api:muse-ember-1.1" in text
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["status"] == "configured" and result["reason"] is None
    assert (result["old_pid"], result["new_pid"]) == (100, 200)
    assert result["capture_preflight"] == "ok" and result["backup"] is True
    assert output.stat().st_mode & 0o777 == 0o600

    rc = module.main(["--soren-root", str(soren), "--docich-root", str(docich),
                      "--output", str(output), "--disable"])
    assert rc == 0
    text = env_file.read_text(encoding="utf-8")
    assert "KEEP=1" in text
    assert "COMMENT_SCREEN_CONTEXT_ENABLED=0" in text
    assert "COMMENT_SCREEN_CAPTURE_APPROVED=0" in text
    assert "DOCICH_COMMENT_SCREEN_AGENTS" not in text
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["status"] == "disabled" and result["reason"] is None


def test_openrouter_choice_extends_chain_and_requires_provider_config(tmp_path, monkeypatch):
    module = load_script()
    soren = tmp_path / "soren"
    soren.mkdir()
    env_file = soren / ".env"
    env_file.write_text(base_env(openrouter=True), encoding="utf-8")
    env_file.chmod(0o600)
    docich = make_docich_root(tmp_path)
    monkeypatch.setattr(module, "preflight_capture", lambda values: None)
    monkeypatch.setattr(module.jev, "restart_chat_worker_verified",
                        lambda root, *, verify: (10, 20))
    output = tmp_path / "configure.json"
    rc = module.main(["--soren-root", str(soren), "--docich-root", str(docich),
                      "--output", str(output),
                      "--image-agent", "openrouter-api:openai/gpt-4.1-nano"])
    assert rc == 0
    text = env_file.read_text(encoding="utf-8")
    assert ("DOCICH_COMMENT_SCREEN_AGENTS=amd-api:DeepSeek-V4.1-Flash,"
            "opencode-go-api:muse-ember-1.1,openrouter-api:openai/gpt-4.1-nano") in text

    env_file.write_text(base_env(openrouter=False), encoding="utf-8")
    rc = module.main(["--soren-root", str(soren), "--docich-root", str(docich),
                      "--output", str(output),
                      "--image-agent", "openrouter-api:openai/gpt-4.1-nano"])
    assert rc == 1
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["reason"] == "image_provider_not_configured"
    assert "DOCICH_COMMENT_SCREEN_AGENTS" not in env_file.read_text(encoding="utf-8")


def test_jev_not_configured_refuses_before_any_change(tmp_path, monkeypatch):
    module = load_script()
    soren = tmp_path / "soren"
    soren.mkdir()
    env_file = soren / ".env"
    env_file.write_text("KEEP=1\nOPENCODE_GO_API_KEY=SYNTHETIC_KEY\n", encoding="utf-8")
    docich = make_docich_root(tmp_path)
    monkeypatch.setattr(module, "preflight_capture", lambda values: pytest.fail("must not capture"))
    monkeypatch.setattr(module.jev, "restart_chat_worker_verified",
                        lambda *a, **k: pytest.fail("must not restart"))
    output = tmp_path / "configure.json"
    rc = module.main(["--soren-root", str(soren), "--docich-root", str(docich),
                      "--output", str(output)])
    assert rc == 1
    assert env_file.read_text(encoding="utf-8") == "KEEP=1\nOPENCODE_GO_API_KEY=SYNTHETIC_KEY\n"
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["status"] == "failed" and result["reason"] == "jev_not_configured"


def test_preflight_failure_leaves_env_unchanged_and_records_reason(tmp_path, monkeypatch):
    module = load_script()
    soren = tmp_path / "soren"
    soren.mkdir()
    env_file = soren / ".env"
    env_file.write_text(base_env(), encoding="utf-8")
    docich = make_docich_root(tmp_path)

    def fail(values):
        raise module.ConfigureError("pillow_missing")

    monkeypatch.setattr(module, "preflight_capture", fail)
    monkeypatch.setattr(module.jev, "restart_chat_worker_verified",
                        lambda *a, **k: pytest.fail("must not restart"))
    output = tmp_path / "configure.json"
    rc = module.main(["--soren-root", str(soren), "--docich-root", str(docich),
                      "--output", str(output)])
    assert rc == 1
    assert env_file.read_text(encoding="utf-8") == base_env()
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["status"] == "failed" and result["reason"] == "pillow_missing"
    assert result["backup"] is False and result["capture_preflight"] == "skipped"


def test_restart_failure_keeps_backup_and_records_fixed_reason(tmp_path, monkeypatch):
    module = load_script()
    soren = tmp_path / "soren"
    soren.mkdir()
    env_file = soren / ".env"
    env_file.write_text(base_env(), encoding="utf-8")
    docich = make_docich_root(tmp_path)
    monkeypatch.setattr(module, "preflight_capture", lambda values: None)

    def fail(*args, **kwargs):
        raise module.jev.ConfigureError("chat_worker_pid_invalid")

    monkeypatch.setattr(module.jev, "restart_chat_worker_verified", fail)
    output = tmp_path / "configure.json"
    rc = module.main(["--soren-root", str(soren), "--docich-root", str(docich),
                      "--output", str(output)])
    assert rc == 1
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["status"] == "failed" and result["reason"] == "chat_worker_pid_invalid"
    assert result["backup"] is True
    assert "COMMENT_SCREEN_CONTEXT_ENABLED=1" in env_file.read_text(encoding="utf-8")
    backups = list((soren / ".codex_deploy" / "comment-screen").glob(".env.before-screen-*"))
    assert len(backups) == 1 and backups[0].read_text(encoding="utf-8") == base_env()


def test_existing_different_stream_display_or_size_refuses_to_overwrite(tmp_path, monkeypatch):
    module = load_script()
    soren = tmp_path / "soren"
    soren.mkdir()
    env_file = soren / ".env"
    env_file.write_text(base_env() + "SOREN_DIRECT_STREAM_SIZE=1920x1080\n", encoding="utf-8")
    docich = make_docich_root(tmp_path)
    monkeypatch.setattr(module, "preflight_capture", lambda values: pytest.fail("must not capture"))
    output = tmp_path / "configure.json"
    rc = module.main(["--soren-root", str(soren), "--docich-root", str(docich),
                      "--output", str(output)])
    assert rc == 1
    assert env_file.read_text(encoding="utf-8") == base_env() + "SOREN_DIRECT_STREAM_SIZE=1920x1080\n"
    result = json.loads(output.read_text(encoding="utf-8"))
    assert result["status"] == "failed" and result["reason"] == "stream_config_mismatch"


def _enable_with_env(tmp_path, monkeypatch, env_text, *, image_agent="opencode-go-api:muse-ember-1.1"):
    module = load_script()
    soren = tmp_path / "soren"
    soren.mkdir(parents=True)
    env_file = soren / ".env"
    env_file.write_text(env_text, encoding="utf-8")
    env_file.chmod(0o600)
    docich = make_docich_root(tmp_path)
    monkeypatch.setattr(module, "preflight_capture", lambda values: None)
    monkeypatch.setattr(module.jev, "restart_chat_worker_verified",
                        lambda root, *, verify: (1, 2))
    output = tmp_path / "configure.json"
    rc = module.main(["--soren-root", str(soren), "--docich-root", str(docich),
                      "--output", str(output), "--image-agent", image_agent])
    return rc, env_file, json.loads(output.read_text(encoding="utf-8"))


def test_jev_route_auth_validation_matches_selected_classifier_route(tmp_path, monkeypatch):
    common = "OPENCODE_GO_API_KEY=SYNTHETIC_KEY\n"
    # Vercel-only classifier does not need the unused TypeSafe key.
    rc, _, result = _enable_with_env(
        tmp_path / "vercel", monkeypatch,
        common + "COMMENT_CLASSIFIER_BACKEND=jev\n"
        "DOCICH_JEV_ROUTE=vercel\nDOCICH_JEV_VERCEL_API_KEY=SYNTHETIC_VERCEL\n")
    assert rc == 0 and result["status"] == "configured"
    # Direct classifier reads TYPESAFE_API_KEY directly; _FILE is not read by it.
    rc, env_file, result = _enable_with_env(
        tmp_path / "direct-file", monkeypatch,
        common + "COMMENT_CLASSIFIER_BACKEND=jev\n"
        "TYPESAFE_API_KEY_FILE=/tmp/synthetic-key-file\n")
    assert rc == 1 and result["reason"] == "jev_not_configured"
    assert "COMMENT_SCREEN_CONTEXT_ENABLED" not in env_file.read_text(encoding="utf-8")
    # An ordered chain is usable when at least one selected route has a valid key.
    rc, _, result = _enable_with_env(
        tmp_path / "chain", monkeypatch,
        common + "COMMENT_CLASSIFIER_BACKEND=jev\n"
        "DOCICH_JEV_ROUTE=direct,vercel\nDOCICH_JEV_VERCEL_API_KEY=SYNTHETIC_VERCEL\n")
    assert rc == 0 and result["status"] == "configured"
    # Clef requires both the reviewed account shape and token.
    rc, _, result = _enable_with_env(
        tmp_path / "clef-ok", monkeypatch,
        common + "COMMENT_CLASSIFIER_BACKEND=jev\n"
        "DOCICH_JEV_ROUTE=clef\n"
        "DOCICH_JEV_CLOUDFLARE_ACCOUNT_ID=0123456789abcdef0123456789abcdef\n"
        "DOCICH_JEV_CLOUDFLARE_API_TOKEN=SYNTHETIC_CLEF_TOKEN\n")
    assert rc == 0 and result["status"] == "configured"
    rc, _, result = _enable_with_env(
        tmp_path / "clef-missing-account", monkeypatch,
        common + "COMMENT_CLASSIFIER_BACKEND=jev\n"
        "DOCICH_JEV_ROUTE=clef\n"
        "DOCICH_JEV_CLOUDFLARE_API_TOKEN=SYNTHETIC_CLEF_TOKEN\n")
    assert rc == 1 and result["reason"] == "jev_not_configured"


def test_dotenv_quotes_and_trailing_comments_are_parsed_like_shell(tmp_path, monkeypatch):
    env_text = (
        "KEEP=1\n"
        "COMMENT_CLASSIFIER_BACKEND=jev # active classifier\n"
        "TYPESAFE_API_KEY='SYNTHETIC_KEY' # active key\n"
        "OPENCODE_GO_API_KEY=\"SYNTHETIC_OPENCODE\" # active model key\n"
        "DOCICH_COMMENT_DIRECT_AGENTS=\"@direct_default\" # active preset\n"
        "DOCICH_CHAT_OPENROUTER_BILLING_MODE=credits_only # billing mode\n"
    )
    rc, env_file, result = _enable_with_env(
        tmp_path, monkeypatch, env_text, image_agent="openrouter-api:openai/gpt-4.1-nano")
    # OpenRouter still needs its key; this proves the quoted chain and comments
    # were parsed without failing on direct_chain_invalid.
    assert rc == 1 and result["reason"] == "image_provider_not_configured"
    assert "DOCICH_COMMENT_SCREEN_AGENTS" not in env_file.read_text(encoding="utf-8")

    env_text += "OPENROUTER_API_KEY='SYNTHETIC_OPENROUTER' # active openrouter key\n"
    rc, env_file, result = _enable_with_env(
        tmp_path / "ok", monkeypatch, env_text,
        image_agent="openrouter-api:openai/gpt-4.1-nano")
    assert rc == 0 and result["status"] == "configured"
    text = env_file.read_text(encoding="utf-8")
    assert "DOCICH_COMMENT_SCREEN_AGENTS=amd-api:DeepSeek-V4.1-Flash,opencode-go-api:muse-ember-1.1,openrouter-api:openai/gpt-4.1-nano" in text


def test_jev_route_validation_stops_on_invalid_config_instead_of_using_fallback(tmp_path, monkeypatch):
    common = "OPENCODE_GO_API_KEY=SYNTHETIC_KEY\nCOMMENT_CLASSIFIER_BACKEND=jev\n"
    # Clef has a valid token but no valid account ID: classifier stops at
    # invalid_config and never reaches the valid Vercel fallback.
    rc, _, result = _enable_with_env(
        tmp_path / "clef-bad-account", monkeypatch,
        common + "DOCICH_JEV_ROUTE=clef,vercel\n"
        "DOCICH_JEV_CLOUDFLARE_API_TOKEN=SYNTHETIC_CLEF_TOKEN\n"
        "DOCICH_JEV_VERCEL_API_KEY=SYNTHETIC_VERCEL\n")
    assert rc == 1 and result["reason"] == "jev_not_configured"
    # Missing Clef token is missing_key, which the classifier fails over from.
    rc, _, result = _enable_with_env(
        tmp_path / "clef-missing-key", monkeypatch,
        common + "DOCICH_JEV_ROUTE=clef,vercel\n"
        "DOCICH_JEV_VERCEL_API_KEY=SYNTHETIC_VERCEL\n")
    assert rc == 0 and result["status"] == "configured"
