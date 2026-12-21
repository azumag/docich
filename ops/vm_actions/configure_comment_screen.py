#!/usr/bin/env python3
"""Owner-only fixed configurator for conditional comment screen context.

Writes only the reviewed screen-context keys into Soren's .env after a
Pillow/X11/scene capture preflight, backs up the previous file, restarts the
resident chat_worker, and verifies the replacement process's effective env.
The result is a fixed, secret-free JSON state file for read-only diagnostics.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import re
import shlex
import stat
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import configure_comment_classifier_jev as jev  # noqa: E402

ALLOWED_IMAGE_AGENTS = frozenset({
    "opencode-go-api:muse-ember-1.1",
    "openrouter-api:openai/gpt-4.1-nano",
})
DEFAULT_DISPLAY = ":99.0"
DEFAULT_SIZE = "1280x720"
DEFAULT_SCENE_FILE = "/home/ubuntu/docich/run-soren-live/game_switch.json"
DEFAULT_SOREN_ROOT = "/home/ubuntu/soren"
DEFAULT_DOCICH_ROOT = "/home/ubuntu/docich"
DEFAULT_OUTPUT = "/home/ubuntu/soren/tmp/state/comment_screen_configure.json"
ASSIGNMENT = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")
DOTENV_MAX_BYTES = 1024 * 1024
ENABLE_MANAGED_KEYS = (
    "COMMENT_SCREEN_CONTEXT_ENABLED",
    "COMMENT_SCREEN_SOURCE",
    "COMMENT_SCREEN_CAPTURE_APPROVED",
    "COMMENT_SCREEN_DISPLAY",
    "COMMENT_SCREEN_SIZE",
    "SOREN_DIRECT_STREAM_DISPLAY",
    "SOREN_DIRECT_STREAM_SIZE",
    "COMMENT_SCREEN_SCENE_FILE",
    "DOCICH_LLM_IMAGE_AGENTS",
    "DOCICH_COMMENT_SCREEN_AGENTS",
)
DISABLE_MANAGED_KEYS = (
    "COMMENT_SCREEN_CONTEXT_ENABLED",
    "COMMENT_SCREEN_CAPTURE_APPROVED",
    "DOCICH_COMMENT_SCREEN_AGENTS",
)


class ConfigureError(RuntimeError):
    """A fixed, secret-free configuration failure."""


def _regular_file(path: Path, label: str) -> os.stat_result:
    try:
        info = path.lstat()
    except FileNotFoundError as exc:
        raise ConfigureError(f"{label}_missing") from exc
    if not stat.S_ISREG(info.st_mode):
        raise ConfigureError(f"{label}_not_regular")
    return info


def _write_atomic(path: Path, data: bytes, info: os.stat_result) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.screen-", dir=path.parent)
    temporary_path = Path(temporary)
    try:
        os.fchmod(fd, stat.S_IMODE(info.st_mode))
        try:
            os.fchown(fd, info.st_uid, info.st_gid)
        except PermissionError:
            if os.geteuid() == 0:
                raise
        with os.fdopen(fd, "wb", closefd=True) as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_path, path)
        directory_fd = os.open(path.parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if temporary_path.exists():
            temporary_path.unlink()


def _backup_env(env_file: Path, data: bytes, info: os.stat_result) -> Path:
    backup_dir = env_file.parent / ".codex_deploy" / "comment-screen"
    backup_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(backup_dir, 0o700)
    timestamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    fd, temporary = tempfile.mkstemp(prefix=f".env.before-screen-{timestamp}-", dir=backup_dir)
    backup = Path(temporary)
    completed = False
    try:
        os.fchmod(fd, stat.S_IMODE(info.st_mode))
        try:
            os.fchown(fd, info.st_uid, info.st_gid)
        except PermissionError:
            if os.geteuid() == 0:
                raise
        with os.fdopen(fd, "wb", closefd=True) as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        completed = True
        return backup
    finally:
        if not completed and backup.exists():
            backup.unlink()


def _rewrite_env(env_file: Path, managed_keys, managed_lines: list[str]) -> Path:
    info = _regular_file(env_file, "env")
    try:
        original = env_file.read_bytes()
        text = original.decode("utf-8")
    except (OSError, UnicodeError) as exc:
        raise ConfigureError("env_unreadable") from exc
    keys = set(managed_keys)
    kept = []
    for line in text.splitlines(keepends=True):
        match = ASSIGNMENT.match(line)
        if match and match.group(1) in keys:
            continue
        kept.append(line)
    if kept and not kept[-1].endswith(("\n", "\r")):
        kept.append("\n")
    kept.extend(managed_lines)
    new_data = "".join(kept).encode("utf-8")
    backup = _backup_env(env_file, original, info)
    _write_atomic(env_file, new_data, info)
    return backup


def _env_values(env_file: Path, keys) -> dict[str, str]:
    try:
        info = env_file.lstat()
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise ConfigureError("env_unreadable") from exc
    if not stat.S_ISREG(info.st_mode):
        raise ConfigureError("env_not_regular")
    if info.st_size > DOTENV_MAX_BYTES:
        raise ConfigureError("env_unreadable")
    try:
        text = env_file.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise ConfigureError("env_unreadable") from exc
    wanted = set(keys)
    found = {}
    for line in text.splitlines():
        match = ASSIGNMENT.match(line)
        if not match or match.group(1) not in wanted:
            continue
        try:
            parts = shlex.split(line[match.end():], comments=True)
        except ValueError as exc:
            raise ConfigureError("env_unreadable") from exc
        if len(parts) > 1:
            raise ConfigureError("env_unreadable")
        found[match.group(1)] = parts[0] if parts else ""
    return found


def _jev_configured(env_values: dict[str, str]) -> bool:
    """Check the selected Jev route chain with the classifier's own key rule."""
    if env_values.get("COMMENT_CLASSIFIER_BACKEND") != "jev":
        return False
    raw_route = env_values.get("DOCICH_JEV_ROUTE") or "direct"
    try:
        from docich.semantic_decision import transport
        from docich.semantic_decision.routes import (
            parse_route_chain, resolve_endpoint, resolve_route)
        chain = parse_route_chain(raw_route)
    except Exception:
        return False
    for name in chain:
        try:
            profile = resolve_route(name)
        except Exception:
            return False
        if not transport._valid_key(env_values.get(profile.credential_env, "")):
            # The classifier returns missing_key and fails over to the next route.
            continue
        try:
            resolve_endpoint(profile, env_values)
        except (ValueError, TypeError):
            # invalid_config is not a failover status: the classifier stops here.
            return False
        return True
    return False


def screen_values(*, display: str, size: str, scene_file: str, image_agent: str) -> dict[str, str]:
    if image_agent not in ALLOWED_IMAGE_AGENTS:
        raise ConfigureError("invalid_image_agent")
    try:
        from docich.llm import direct_http, images
        from docich.llm.policy import parse_agents
        specs = parse_agents(image_agent, {})
        if len(specs) != 1 or specs[0].raw != image_agent:
            raise ConfigureError("invalid_image_agent")
        spec = specs[0]
        profile = spec.provider.removesuffix("-api")
        if (spec.provider not in images.IMAGE_PROVIDERS
                or spec.model not in direct_http.DIRECT_CHAT_MODELS.get(profile, ())):
            raise ConfigureError("invalid_image_agent")
    except ConfigureError:
        raise
    except Exception as exc:
        raise ConfigureError("invalid_image_agent") from exc
    if not re.fullmatch(r":[0-9]{1,5}(?:\.[0-9]{1,2})?", display):
        raise ConfigureError("invalid_display")
    if not re.fullmatch(r"[0-9]{3,4}x[0-9]{3,4}", size):
        raise ConfigureError("invalid_size")
    if not scene_file.startswith("/") or ".." in Path(scene_file).parts:
        raise ConfigureError("invalid_scene_file")
    return {
        "COMMENT_SCREEN_CONTEXT_ENABLED": "1",
        "COMMENT_SCREEN_SOURCE": "direct_x11",
        "COMMENT_SCREEN_CAPTURE_APPROVED": "1",
        "COMMENT_SCREEN_DISPLAY": display,
        "COMMENT_SCREEN_SIZE": size,
        "SOREN_DIRECT_STREAM_DISPLAY": display,
        "SOREN_DIRECT_STREAM_SIZE": size,
        "COMMENT_SCREEN_SCENE_FILE": scene_file,
        "DOCICH_LLM_IMAGE_AGENTS": image_agent,
    }


def _resolve_screen_chain(base_raw: str, config_path: Path, image_agent: str) -> str:
    """Resolve the effective direct chain and append the image model if absent."""
    try:
        from docich.direct_generate_cli import DirectGenerateError, resolve_agents
        from docich.llm.policy import DIRECT_CHAT_PROVIDERS, parse_agents
        try:
            base_chain = resolve_agents(base_raw, config_path)
        except (DirectGenerateError, OSError, ValueError) as exc:
            raise ConfigureError("direct_chain_unavailable") from exc
        try:
            base_specs = parse_agents(base_chain, {})
            image_specs = parse_agents(image_agent, {})
        except Exception as exc:
            raise ConfigureError("direct_chain_invalid") from exc
        if (len(image_specs) != 1
                or any(spec.provider not in DIRECT_CHAT_PROVIDERS for spec in base_specs)
                or image_specs[0].provider not in DIRECT_CHAT_PROVIDERS):
            raise ConfigureError("direct_chain_invalid")
        ordered = [spec.raw for spec in base_specs]
        if image_agent not in ordered:
            ordered.append(image_agent)
        return ",".join(ordered)
    except ConfigureError:
        raise
    except Exception as exc:
        raise ConfigureError("direct_chain_unavailable") from exc


def _provider_configured(provider: str, env_values: dict[str, str]) -> bool:
    if provider == "opencode-go-api":
        return bool(env_values.get("OPENCODE_GO_API_KEY")
                    or env_values.get("OPENCODE_GO_API_KEY_FILE"))
    if provider == "openrouter-api":
        return bool(
            (env_values.get("OPENROUTER_API_KEY")
             or env_values.get("OPENROUTER_API_KEY_FILE"))
            and env_values.get("DOCICH_CHAT_OPENROUTER_BILLING_MODE") == "credits_only")
    return False


def preflight_capture(values: dict[str, str]) -> None:
    try:
        import PIL.Image  # noqa: F401
    except Exception as exc:
        raise ConfigureError("pillow_missing") from exc
    try:
        from docich.comment.screen_context import CaptureConfig, ScreenContextProvider
        env = {
            "COMMENT_SCREEN_SOURCE": values["COMMENT_SCREEN_SOURCE"],
            "COMMENT_SCREEN_CAPTURE_APPROVED": values["COMMENT_SCREEN_CAPTURE_APPROVED"],
            "COMMENT_SCREEN_DISPLAY": values["COMMENT_SCREEN_DISPLAY"],
            "COMMENT_SCREEN_SIZE": values["COMMENT_SCREEN_SIZE"],
            "SOREN_DIRECT_STREAM_DISPLAY": values["SOREN_DIRECT_STREAM_DISPLAY"],
            "SOREN_DIRECT_STREAM_SIZE": values["SOREN_DIRECT_STREAM_SIZE"],
            "COMMENT_SCREEN_SCENE_FILE": values["COMMENT_SCREEN_SCENE_FILE"],
        }
        provider = ScreenContextProvider(CaptureConfig.from_env(env))
        frame = provider.take()
        if not frame.image.data:
            raise ValueError("capture_failed")
    except ConfigureError:
        raise
    except ValueError as exc:
        reason = str(exc)
        raise ConfigureError(reason if re.fullmatch(r"[a-z_]{1,40}", reason) else "capture_failed") from exc
    except Exception as exc:
        raise ConfigureError("capture_failed") from exc


def _verify_enabled(values: dict[str, str]):
    def verify(runtime_env: dict[str, str]) -> None:
        for key, expected in values.items():
            if runtime_env.get(key) != expected:
                raise jev.ConfigureError("chat_worker_screen_env_mismatch")
    return verify


def _verify_disabled(runtime_env: dict[str, str]) -> None:
    if runtime_env.get("COMMENT_SCREEN_CONTEXT_ENABLED") == "1":
        raise jev.ConfigureError("chat_worker_screen_still_enabled")
    if runtime_env.get("COMMENT_SCREEN_CAPTURE_APPROVED") == "1":
        raise jev.ConfigureError("chat_worker_screen_capture_still_approved")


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


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--soren-root", type=Path, default=Path(DEFAULT_SOREN_ROOT))
    parser.add_argument("--docich-root", type=Path, default=Path(DEFAULT_DOCICH_ROOT))
    parser.add_argument("--image-agent", default="opencode-go-api:muse-ember-1.1")
    parser.add_argument("--display", default=DEFAULT_DISPLAY)
    parser.add_argument("--size", default=DEFAULT_SIZE)
    parser.add_argument("--scene-file", default=DEFAULT_SCENE_FILE)
    parser.add_argument("--disable", action="store_true")
    parser.add_argument("--output", default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    output = Path(args.output)
    result = {
        "version": 1,
        "generated_at": int(time.time()),
        "status": "failed",
        "reason": None,
        "image_agent": None,
        "pillow": False,
        "capture_preflight": "skipped",
        "old_pid": None,
        "new_pid": None,
        "backup": False,
    }
    try:
        if args.disable:
            backup = _rewrite_env(
                args.soren_root / ".env", DISABLE_MANAGED_KEYS,
                ["COMMENT_SCREEN_CONTEXT_ENABLED=0\n",
                 "COMMENT_SCREEN_CAPTURE_APPROVED=0\n"])
            result["backup"] = True
            old_pid, new_pid = jev.restart_chat_worker_verified(
                args.soren_root, verify=_verify_disabled)
            result.update(status="disabled", old_pid=old_pid, new_pid=new_pid)
        else:
            values = screen_values(
                display=args.display, size=args.size,
                scene_file=args.scene_file, image_agent=args.image_agent)
            result["image_agent"] = args.image_agent
            existing = _env_values(
                args.soren_root / ".env",
                ("COMMENT_CLASSIFIER_BACKEND", "DOCICH_JEV_ROUTE",
                 "TYPESAFE_API_KEY", "DOCICH_JEV_VERCEL_API_KEY",
                 "DOCICH_JEV_CLOUDFLARE_ACCOUNT_ID", "DOCICH_JEV_CLOUDFLARE_API_TOKEN",
                 "DOCICH_COMMENT_DIRECT_AGENTS", "SOREN_DIRECT_STREAM_DISPLAY",
                 "SOREN_DIRECT_STREAM_SIZE", "OPENCODE_GO_API_KEY",
                 "OPENCODE_GO_API_KEY_FILE", "OPENROUTER_API_KEY",
                 "OPENROUTER_API_KEY_FILE", "DOCICH_CHAT_OPENROUTER_BILLING_MODE"))
            if not _jev_configured(existing):
                raise ConfigureError("jev_not_configured")
            base_raw = existing.get("DOCICH_COMMENT_DIRECT_AGENTS") or "@direct_default"
            config_path = args.docich_root / "config" / "docich.soren-live.toml"
            values["DOCICH_COMMENT_SCREEN_AGENTS"] = _resolve_screen_chain(
                base_raw, config_path, args.image_agent)
            from docich.llm.policy import parse_agents
            try:
                image_spec = parse_agents(args.image_agent, {})[0]
            except Exception as exc:
                raise ConfigureError("invalid_image_agent") from exc
            if not _provider_configured(image_spec.provider, existing):
                raise ConfigureError("image_provider_not_configured")
            for key in ("SOREN_DIRECT_STREAM_DISPLAY", "SOREN_DIRECT_STREAM_SIZE"):
                current = existing.get(key, "")
                if current and current != values[key]:
                    raise ConfigureError("stream_config_mismatch")
            try:
                import PIL.Image  # noqa: F401
                result["pillow"] = True
            except Exception:
                result["pillow"] = False
            preflight_capture(values)
            result["capture_preflight"] = "ok"
            lines = [f"{key}={values[key]}\n" for key in ENABLE_MANAGED_KEYS]
            backup = _rewrite_env(args.soren_root / ".env", ENABLE_MANAGED_KEYS, lines)
            result["backup"] = True
            old_pid, new_pid = jev.restart_chat_worker_verified(
                args.soren_root, verify=_verify_enabled(values))
            result.update(status="configured", old_pid=old_pid, new_pid=new_pid)
    except ConfigureError as exc:
        result["reason"] = str(exc)[:80]
        _write_result(output, result)
        return 1
    except jev.ConfigureError as exc:
        result["reason"] = str(exc)[:80]
        _write_result(output, result)
        return 1
    except Exception:
        result["reason"] = "unexpected_failure"
        _write_result(output, result)
        return 1
    _write_result(output, result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
