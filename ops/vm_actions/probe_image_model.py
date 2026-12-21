#!/usr/bin/env python3
"""Owner-only read-only probe for image-capable Direct HTTP comment models.

Sends one tiny synthetic JPEG (no captured screen, no viewer data) to the
fixed candidate models and records only fixed status/failure-kind fields in a
bounded state file for the read-only diagnostics projection. Never prints or
stores model output, prompts, credentials or raw exceptions.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from docich.llm import direct_http, providers  # noqa: E402
from docich.llm.contracts import LlmError  # noqa: E402
from docich.llm.policy import parse_agents  # noqa: E402
from docich.comment.screen_context import read_scene  # noqa: E402

DEFAULT_OUTPUT = "/home/ubuntu/soren/tmp/state/comment_screen_probe.json"
DEFAULT_SCENE = "/home/ubuntu/docich/run-soren-live/game_switch.json"
DEFAULT_MODELS = "opencode-go-api:muse-ember-1.1,openrouter-api:openai/gpt-4.1-nano"
# A 16x16 solid JPEG; generated offline, never a production frame.
TINY_JPEG_BASE64 = (
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAoHBwgHBgoICAgLCgoLDhgQDg0NDh0VFhEYIx8lJCIfIiEmKzcvJik0KSEiMEExNDk7Pj4+JS5ESUM8SDc9Pjv/"
    "2wBDAQoLCw4NDhwQEBw7KCIoOzs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozs7Ozv/wAARCAAQABADASIAAhEBAxEB/8QA"
    "HwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAk"
    "M2JyggkKFhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKz"
    "tLW2t7i5usLDxMXGx8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREA"
    "AgECBAQDBAcFBAQAAQJ3AAECAxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RV"
    "VldYWVpjZGVmZ2hpanN0dXZ3eHl6goOEhYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq"
    "8vP09fb3+Pn6/9oADAMBAAIRAxEAPwDmaKKK8g/RD//Z"
)


def _write_result(path: Path, result: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary_path = Path(temporary)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(result, stream, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary_path, 0o600)
        os.replace(temporary_path, path)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


def probe_model(raw: str, env: dict[str, str]) -> dict:
    """Send one synthetic image turn; return fixed metadata only."""
    try:
        specs = parse_agents(raw, env)
        if len(specs) != 1:
            return {"model": raw, "status": "failed", "failure_kind": "invalid_config"}
        spec = specs[0]
        provider_env = providers._direct_env(spec, env)
        settings = direct_http.direct_settings_from_env(
            spec.provider.removesuffix("-api"), spec.model or "", provider_env)
        messages = [{"role": "user", "content": [
            {"type": "text", "text": "Reply with OK."},
            {"type": "image_url", "image_url": {
                "url": "data:image/jpeg;base64," + TINY_JPEG_BASE64}},
        ]}]
        output = direct_http.complete_chat_once(
            settings, messages, 30, raw_reply=True, limits="generation")
        status = "ok" if isinstance(output, str) and output.strip() else "failed"
        return {"model": raw, "status": status,
                "failure_kind": None if status == "ok" else "empty_output"}
    except direct_http.DirectChatError as exc:
        return {"model": raw, "status": "failed", "failure_kind": exc.reason}
    except LlmError:
        return {"model": raw, "status": "failed", "failure_kind": "invalid_config"}
    except Exception:
        return {"model": raw, "status": "failed", "failure_kind": "probe_error"}


def collect(*, models: str, scene_file: str, env: dict[str, str]) -> dict:
    try:
        import PIL.Image  # noqa: F401
        pillow = True
    except Exception:
        pillow = False
    try:
        read_scene(Path(scene_file))
        scene_ready = True
    except Exception:
        scene_ready = False
    candidates = [item.strip() for item in models.split(",") if item.strip()]
    results = [probe_model(model, env) for model in candidates[:4]]
    return {
        "version": 1,
        "generated_at": int(time.time()),
        "pillow": pillow,
        "ffmpeg": shutil.which("ffmpeg") is not None,
        "scene_ready": scene_ready,
        "models": results,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", default=DEFAULT_OUTPUT)
    parser.add_argument("--scene-file", default=DEFAULT_SCENE)
    parser.add_argument("--models", default=DEFAULT_MODELS)
    args = parser.parse_args(argv)
    result = collect(models=args.models, scene_file=args.scene_file, env=dict(os.environ))
    _write_result(Path(args.output), result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
