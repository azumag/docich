"""Read-only diagnostics projection for conditional comment screen context."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
COLLECTOR = ROOT / "ops" / "vm_actions" / "collect_diagnostics.py"


def load_collector():
    spec = importlib.util.spec_from_file_location("collect_diagnostics_screen", str(COLLECTOR))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_comment_screen_projects_fixed_env_and_state_without_secrets(tmp_path):
    module = load_collector()
    state = tmp_path / "tmp" / "state"
    state.mkdir(parents=True)
    (state / "comment_screen_probe.json").write_text(json.dumps({
        "pillow": True, "ffmpeg": True, "scene_ready": True,
        "models": [{"model": "opencode-go-api:muse-ember-1.1", "status": "ok",
                    "failure_kind": None, "secret": "DO-NOT-PUBLISH"}],
        "secret": "DO-NOT-PUBLISH",
    }), encoding="utf-8")
    (state / "comment_screen_configure.json").write_text(json.dumps({
        "status": "configured", "reason": None,
        "image_agent": "opencode-go-api:muse-ember-1.1",
        "pillow": True, "capture_preflight": "ok",
        "old_pid": 10, "new_pid": 20, "backup": True,
        "backup_path": "/home/ubuntu/secret-path", "secret": "DO-NOT-PUBLISH",
    }), encoding="utf-8")
    workers = {"details": {"chat_worker": {"pid": 4242, "alive": True}}}
    env = {
        "COMMENT_SCREEN_CONTEXT_ENABLED": "1",
        "COMMENT_SCREEN_SOURCE": "direct_x11",
        "COMMENT_SCREEN_CAPTURE_APPROVED": "1",
        "COMMENT_SCREEN_DISPLAY": ":99.0",
        "COMMENT_SCREEN_SIZE": "1280x720",
        "SOREN_DIRECT_STREAM_DISPLAY": ":99.0",
        "SOREN_DIRECT_STREAM_SIZE": "1280x720",
        "COMMENT_SCREEN_SCENE_FILE": "/home/ubuntu/docich/run-soren-live/game_switch.json",
        "DOCICH_LLM_IMAGE_AGENTS": "opencode-go-api:muse-ember-1.1",
        "UNRELATED_SECRET": "DO-NOT-PUBLISH",
    }
    with mock.patch.object(module, "_read_allowlisted_environ", return_value=env) as read:
        result = module._collect_comment_screen(workers, tmp_path)
    read.assert_called_once()
    assert result["present"] and result["readable"] and result["enabled"]
    assert result["source"] == "direct_x11" and result["capture_approved"] is True
    assert result["display"] == ":99.0" and result["size"] == "1280x720"
    assert result["stream_config_match"] is True
    assert result["scene_file_canonical"] is True
    assert result["image_agents"] == "opencode-go-api:muse-ember-1.1"
    assert result["probe"] == {
        "present": True, "readable": True, "pillow": True, "ffmpeg": True,
        "scene_ready": True,
        "models": [{"model": "opencode-go-api:muse-ember-1.1", "status": "ok",
                    "failure_kind": None}],
    }
    assert result["configure"] == {
        "present": True, "readable": True, "status": "configured", "reason": None,
        "image_agent": "opencode-go-api:muse-ember-1.1", "pillow": True,
        "capture_preflight": "ok", "old_pid": 10, "new_pid": 20, "backup": True,
    }
    rendered = json.dumps(result)
    for forbidden in ("DO-NOT-PUBLISH", "secret-path", "UNRELATED_SECRET"):
        assert forbidden not in rendered


def test_comment_screen_absent_or_dead_worker_reports_unreadable():
    module = load_collector()
    assert module._collect_comment_screen({"details": {}}, "/tmp/unused") == {
        "present": False, "readable": False,
        "recent": {"present": False, "readable": False, "entries": []},
        "probe": {"present": False, "readable": False},
        "configure": {"present": False, "readable": False},
    }
    with mock.patch.object(module, "_read_allowlisted_environ", return_value=None):
        result = module._collect_comment_screen(
            {"details": {"chat_worker": {"pid": 42, "alive": True}}}, "/tmp/unused")
    assert result["present"] is True and result["readable"] is False


def test_comment_screen_rejects_symlinked_state_files(tmp_path):
    module = load_collector()
    state = tmp_path / "tmp" / "state"
    state.mkdir(parents=True)
    real = tmp_path / "real.json"
    real.write_text(json.dumps({"status": "configured"}), encoding="utf-8")
    (state / "comment_screen_configure.json").symlink_to(real)
    result = module._collect_comment_screen({"details": {}}, tmp_path)
    assert result["configure"] == {"present": False, "readable": False}


def test_comment_screen_sanitizes_invalid_env_and_state_values(tmp_path):
    module = load_collector()
    state = tmp_path / "tmp" / "state"
    state.mkdir(parents=True)
    (state / "comment_screen_probe.json").write_text(json.dumps({
        "models": [{"model": "bad model!", "status": "weird", "failure_kind": "UPPER"}],
        "pillow": "yes",
    }), encoding="utf-8")
    (state / "comment_screen_configure.json").write_text(json.dumps({
        "status": "weird", "reason": "PRIVATE_REASON_TEXT", "old_pid": True,
        "new_pid": -1, "capture_preflight": "not-a-status", "backup": "yes",
    }), encoding="utf-8")
    workers = {"details": {"chat_worker": {"pid": 1, "alive": True}}}
    env = {
        "COMMENT_SCREEN_CONTEXT_ENABLED": "true",
        "COMMENT_SCREEN_SOURCE": "desktop",
        "COMMENT_SCREEN_CAPTURE_APPROVED": "yes",
        "COMMENT_SCREEN_DISPLAY": "bad display",
        "COMMENT_SCREEN_SIZE": "big",
        "SOREN_DIRECT_STREAM_DISPLAY": ":99.0",
        "SOREN_DIRECT_STREAM_SIZE": "1280x720",
        "COMMENT_SCREEN_SCENE_FILE": "/other/path",
        "DOCICH_LLM_IMAGE_AGENTS": "bad model!",
    }
    with mock.patch.object(module, "_read_allowlisted_environ", return_value=env):
        result = module._collect_comment_screen(workers, tmp_path)
    assert result["enabled"] is False and result["capture_approved"] is False
    assert result["source"] == "other" and result["display"] == "invalid" and result["size"] == "invalid"
    assert result["stream_config_match"] is False and result["scene_file_canonical"] is False
    assert result["image_agents"] is None
    assert result["probe"]["pillow"] is False and result["probe"]["models"] == []
    assert result["configure"]["status"] == "failed"
    assert result["configure"]["reason"] == "other"
    assert result["configure"]["old_pid"] is None and result["configure"]["new_pid"] is None
    assert result["configure"]["backup"] is False
    assert "PRIVATE_REASON_TEXT" not in json.dumps(result)


def test_comment_screen_recent_metrics_projects_only_fixed_fields(tmp_path):
    module = load_collector()
    logs = tmp_path / "logs"
    logs.mkdir()
    lines = [
        "provider error: SECRET_PROVIDER_TEXT",
        "not json at all",
        json.dumps({"component": "other", "screen_status": "attached"}),
        json.dumps({"component": "comment_screen", "screen_status": "attached",
                    "required_count": 1, "prepared_image_bytes": 12345,
                    "reply_images_sent": 1, "image_dispatch_requested": True,
                    "capture_ms": 12.3456, "raw": "DO-NOT-PUBLISH"}),
    ]
    for index in range(6):
        lines.append(json.dumps({
            "component": "comment_screen",
            "screen_status": "not_requested" if index < 5 else "stale_before_delivery",
            "required_count": index, "prepared_image_bytes": index * 100,
            "reply_images_sent": 0, "image_dispatch_requested": False,
            "capture_ms": 1.5, "prompt": "DO-NOT-PUBLISH",
        }))
    (logs / "ai_stderr.log").write_text("\n".join(lines) + "\n", encoding="utf-8")
    result = module._collect_comment_screen_recent(tmp_path)
    assert result["present"] is True and result["readable"] is True
    assert len(result["entries"]) == 5
    assert result["entries"][-1] == {
        "screen_status": "stale_before_delivery",
        "required_count": 5,
        "prepared_image_bytes": 500,
        "reply_images_sent": 0,
        "image_dispatch_requested": False,
        "capture_ms": 1.5,
    }
    rendered = json.dumps(result)
    assert "DO-NOT-PUBLISH" not in rendered
    assert "SECRET_PROVIDER_TEXT" not in rendered


def test_comment_screen_recent_metrics_rejects_symlink_log(tmp_path):
    module = load_collector()
    logs = tmp_path / "logs"
    logs.mkdir()
    real = tmp_path / "real.log"
    real.write_text(json.dumps({"component": "comment_screen", "screen_status": "attached"}) + "\n",
                    encoding="utf-8")
    (logs / "ai_stderr.log").symlink_to(real)
    result = module._collect_comment_screen_recent(tmp_path)
    assert result == {"present": True, "readable": False, "entries": []}
