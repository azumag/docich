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
import re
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
# A 64x64 white JPEG with a black pixel-art 7; generated offline, never a
# production frame.  The answer can only come from the image pixels.
TINY_JPEG_BASE64 = (
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAUDBAQEAwUEBAQFBQUGBwwIBwcHBw8LCwkMEQ8SEhEPERETFhwXExQaFRERGCEYGh0dHx8fExciJCIeJBweHx7/"
    "2wBDAQUFBQcGBw4ICA4eFBEUHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh4eHh7/wAARCABAAEADASIAAhEBAxEB/8QA"
    "HwAAAQUBAQEBAQEAAAAAAAAAAAECAwQFBgcICQoL/8QAtRAAAgEDAwIEAwUFBAQAAAF9AQIDAAQRBRIhMUEGE1FhByJxFDKBkaEII0KxwRVS0fAkM2JyggkK"
    "FhcYGRolJicoKSo0NTY3ODk6Q0RFRkdISUpTVFVWV1hZWmNkZWZnaGlqc3R1dnd4eXqDhIWGh4iJipKTlJWWl5iZmqKjpKWmp6ipqrKztLW2t7i5usLDxMXG"
    "x8jJytLT1NXW19jZ2uHi4+Tl5ufo6erx8vP09fb3+Pn6/8QAHwEAAwEBAQEBAQEBAQAAAAAAAAECAwQFBgcICQoL/8QAtREAAgECBAQDBAcFBAQAAQJ3AAEC"
    "AxEEBSExBhJBUQdhcRMiMoEIFEKRobHBCSMzUvAVYnLRChYkNOEl8RcYGRomJygpKjU2Nzg5OkNERUZHSElKU1RVVldYWVpjZGVmZ2hpanN0dXZ3eHl6goOE"
    "hYaHiImKkpOUlZaXmJmaoqOkpaanqKmqsrO0tba3uLm6wsPExcbHyMnK0tPU1dbX2Nna4uPk5ebn6Onq8vP09fb3+Pn6/9oADAMBAAIRAxEAPwD7LoorzP8A"
    "aj8U674L+BPiLxN4ZvvsGrWf2X7PceUkmzfdRI3yuCpyrMOQevrQB6ZRX5m/8NR/Hb/oef8Ayk2X/wAZo/4aj+O3/Q8/+Umy/wDjNAH6ZUV+Zv8Aw1H8dv8A"
    "oef/ACk2X/xmj/hqP47f9Dz/AOUmy/8AjNAH6ZUV4Z+xT498WfET4WanrfjHVv7Tv4NbltY5fs8UO2JYIGC4jVR952OcZ5+le50AFcz8UvBWlfETwJqPg7W7"
    "i9t7DUPK82SzdVlXy5UlG0srD7yDOQeM/WumooA+Zv8Ahir4Wf8AQf8AGf8A4GW3/wAj0f8ADFXws/6D/jP/AMDLb/5Hr6ZooA+Zv+GKvhZ/0H/Gf/gZbf8A"
    "yPXw145j8Nw+L9Vg8IS3s2gRXLx2E15IHlniU4ErERx4343BSgKhgpyQSfv/APbo+I3/AAhfwgk0Cyk26t4p8yxj+XOy1AH2l+UKnKsseMq377cpylfGf7Mn"
    "w5/4Wd8X9L0C5j36Tb5vtW+bGbWMruTh1b52ZI8qdy+ZuxhTQB9sfsO+Dr/wh8BLGXUX/fa9ctrKxYX91FLHGsQyrENujjSTsR5m0gFTXudFFABRRRQAUUV4"
    "B+3R8Rv+EL+EEmgWUm3VvFPmWMfy52WoA+0vyhU5VljxlW/fblOUoA+M/wBpv4jf8LO+L+qa/bSb9Jt8WOk/LjNrGW2vyit87M8mGG5fM25wor7M/YX+HP8A"
    "whfwgj1+9j26t4p8u+k+bOy1AP2ZOHKnKs0mcK377awylfGf7Mnw5/4Wd8X9L0C5j36Tb5vtW+bGbWMruTh1b52ZI8qdy+ZuxhTX6l0AFFFFABRRRQAV8Nft"
    "l/Cj4y+KviXf+MYfDn9s6HBbRW9gulSrcSwQByoQxBUldy7NK21XCiXG8hCR9y0UAeAfsL/Dn/hC/hBHr97Ht1bxT5d9J82dlqAfsycOVOVZpM4Vv321hlK9"
    "/oooAKKKKAP/2Q=="
)
PROBE_PROMPT = "The image contains a single digit. Reply with only that digit."
PROBE_EXPECTED_DIGIT = "7"
_REFUSAL_WORDS = frozenset({
    "cannot", "can't", "cant", "unable", "no", "not", "without", "sorry",
})
_OPENROUTER_PROBE_KEYS = (
    "OPENROUTER_API_KEY",
    "OPENROUTER_API_KEY_FILE",
    "DOCICH_CHAT_OPENROUTER_UPSTREAM",
    "DOCICH_CHAT_OPENROUTER_BILLING_MODE",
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


def _probe_answer_ok(output) -> bool:
    if not isinstance(output, str):
        return False
    cleaned = re.sub(r"[^a-z0-9]+", " ", output.lower()).strip()
    tokens = cleaned.split()
    if not tokens or len(tokens) > 8:
        return False
    if any(token in _REFUSAL_WORDS for token in tokens):
        return False
    return [token for token in tokens if token.isdigit()] == [PROBE_EXPECTED_DIGIT]


def _probe_provider_env(spec, env: dict[str, str]) -> dict[str, str]:
    """Fill only the fixed probe's OpenRouter settings from the owner env file.

    The general provider/gateway environment is not widened: this copy is
    used for one synthetic probe request and never written to os.environ.
    """
    filled = providers._direct_env(spec, env)
    if spec.provider == "openrouter-api":
        home = filled.get("HOME") or os.environ.get("HOME", "")
        if home:
            path = os.path.join(home, "soren", ".env")
            for key, value in providers._env_values_from_file(
                    path, _OPENROUTER_PROBE_KEYS).items():
                if not filled.get(key):
                    filled[key] = value
    return filled


def probe_model(raw: str, env: dict[str, str]) -> dict:
    """Send one synthetic image turn; return fixed metadata only."""
    try:
        specs = parse_agents(raw, env)
        if len(specs) != 1:
            return {"model": raw, "status": "failed", "failure_kind": "invalid_config"}
        spec = specs[0]
        provider_env = _probe_provider_env(spec, env)
        settings = direct_http.direct_settings_from_env(
            spec.provider.removesuffix("-api"), spec.model or "", provider_env)
        messages = [{"role": "user", "content": [
            {"type": "text", "text": PROBE_PROMPT},
            {"type": "image_url", "image_url": {
                "url": "data:image/jpeg;base64," + TINY_JPEG_BASE64}},
        ]}]
        output = direct_http.complete_chat_once(
            settings, messages, 30, raw_reply=True, limits="generation")
        if not isinstance(output, str) or not output.strip():
            return {"model": raw, "status": "failed", "failure_kind": "empty_output"}
        if not _probe_answer_ok(output):
            return {"model": raw, "status": "failed", "failure_kind": "image_challenge_failed"}
        return {"model": raw, "status": "ok", "failure_kind": None}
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
