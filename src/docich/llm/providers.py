"""Allowlisted provider adapters for the first native migration step."""

from __future__ import annotations

import math
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import tempfile
import time

from .contracts import AgentSpec, DispatchRequest, ProviderResult
from .images import image_capable, validate_images
from .policy import DIRECT_CHAT_PROVIDERS, direct_label_allowed


RATE_LIMIT_RE = re.compile(
    r"(?:rate[ -]?limit|too many requests|429|quota|resource[ -]?exhausted|usage[ -]?limit)",
    re.IGNORECASE,
)
PROVIDER_ERROR_RE = re.compile(
    r"(?:authentication failed|unauthorized|forbidden|invalid api key|provider error|api key required)",
    re.IGNORECASE,
)
MAX_OUTPUT_BYTES = 1024 * 1024
MAX_STDERR_BYTES = 64 * 1024


def _rate_limited(text: str) -> bool:
    return bool(RATE_LIMIT_RE.search(text or ""))


def _clean_model_output(text: str) -> str:
    import re as _re

    value = str(text or "")
    for tag in ("think", "analysis"):
        value = _re.sub(rf"<{tag}\b[^>]*>.*?</{tag}\s*>", "", value, flags=_re.I | _re.S)
        value = _re.sub(rf"<{tag}\b[^>]*>.*\Z", "", value, flags=_re.I | _re.S)
    value = _re.sub(r"</?(?:final|assistant_response)\b[^>]*>", "", value, flags=_re.I)
    return value.strip()


def _process(
    command: list[str], *, timeout: float, env: dict[str, str], capture_stdout: bool = True
) -> tuple[int, str, str]:
    """Run one fixed argv without a shell and reap the whole process group.

    Temporary files keep a provider that emits an unexpectedly large response
    from consuming unbounded Python heap memory. Callers still enforce the
    one-megabyte model-output contract after reading a bounded prefix.
    """

    with tempfile.TemporaryFile() as stdout_file, tempfile.TemporaryFile() as stderr_file:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=stdout_file if capture_stdout else subprocess.DEVNULL,
            stderr=stderr_file,
            env={**os.environ, **env},
            start_new_session=True,
        )

        timed_out = False
        try:
            process.communicate(timeout=max(float(timeout), 0.1))
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except OSError:
                process.kill()
            try:
                process.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except OSError:
                    process.kill()
                process.communicate()

        def read_prefix(handle, limit: int) -> str:
            handle.seek(0)
            return handle.read(limit + 1).decode("utf-8", "replace")

        stdout = read_prefix(stdout_file, MAX_OUTPUT_BYTES) if capture_stdout else ""
        stderr = read_prefix(stderr_file, MAX_STDERR_BYTES)
        if timed_out:
            return 124, stdout, stderr
        return process.returncode, stdout, stderr


def _failed(returncode: int, stderr: str = "", *, detail: str = "provider_failed") -> ProviderResult:
    if returncode == 124:
        return ProviderResult(124, failure_kind="timeout", detail="timeout")
    if _rate_limited(stderr) or returncode == 429:
        return ProviderResult(79, failure_kind="rate_limit", detail="rate_limit")
    return ProviderResult(returncode or 1, failure_kind="provider_failed", detail=detail)


def _retry_wait(env: dict[str, str]) -> float:
    try:
        value = float(env.get("OPENCODE_ABORT_RETRY_WAIT_SEC", "2") or 2)
    except (TypeError, ValueError):
        return 2.0
    return value if value >= 0 else 2.0


def _codex(spec: AgentSpec, request: DispatchRequest, timeout: float, env: dict[str, str]) -> ProviderResult:
    return ProviderResult(1, failure_kind="provider_removed", detail="provider_removed")


def _opencode_model(spec: AgentSpec) -> str:
    if spec.provider == "openrouter":
        return f"openrouter/{spec.model}"
    if spec.provider == "vercel":
        return f"vercel/{spec.model}"
    if spec.provider == "amd":
        return f"amd-token-factory/{spec.model}"
    if spec.provider == "opencode-go":
        return f"opencode-go/{spec.model}"
    return f"opencode/{spec.model}"


def _opencode_session_title(label: str) -> str:
    value = str(label or "").upper()
    if value.startswith("COMMENT"):
        return "docich:comment"
    if value.startswith(("IMPROVE", "IMPROVEMENT", "ROLLBACK-POSTMORTEM")):
        return "docich:improvement"
    if value.startswith("PROBE"):
        return "docich:probe"
    if value.startswith("CORNER"):
        return "docich:corner"
    if value.startswith(("RADIO", "NEWS", "JIJI", "CELEBRATION")):
        if "PREPASS" in value or "RESEARCH" in value:
            return "docich:radio_prepass"
        return "docich:radio_main"
    return "docich:other"


_AMD_KEY_LINE = re.compile(r"^(?:export )?AMD_API_KEY=(.*)$")
_AMD_ENV_FILE_MAX_BYTES = 64 * 1024


def _amd_key_from_file(path: str) -> str:
    """Return AMD_API_KEY from an owner-only env file, or "" when unusable."""
    descriptor = None
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
            return ""
        raw = os.read(descriptor, _AMD_ENV_FILE_MAX_BYTES + 1)
        if len(raw) > _AMD_ENV_FILE_MAX_BYTES:
            return ""
        lines = raw.decode("utf-8").splitlines()
    except (OSError, UnicodeError):
        return ""
    finally:
        if descriptor is not None:
            os.close(descriptor)
    value = ""
    for line in lines:
        match = _AMD_KEY_LINE.match(line)
        if match:
            value = match.group(1).strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1]
    if any(not 33 <= ord(c) <= 126 for c in value):
        return ""
    return value


def _amd_env(env: dict[str, str]) -> dict[str, str]:
    """Supply the key that opencode's amd-token-factory provider reads.

    Soren workers already carry AMD_API_KEY, but docich processes started by
    tmux or systemd do not, so every amd attempt ended in "Login required".
    Read it from the same owner-managed file, for amd calls only.
    """
    if env.get("AMD_API_KEY", os.environ.get("AMD_API_KEY", "")):
        return env
    path = env.get("DOCICH_AMD_ENV_FILE", "")
    if not path:
        home = env.get("HOME") or os.environ.get("HOME", "")
        if not home:
            return env
        path = os.path.join(home, ".config", "soren-litellm.env")
    value = _amd_key_from_file(path)
    return {**env, "AMD_API_KEY": value} if value else env


def _opencode(spec: AgentSpec, request: DispatchRequest, timeout: float, env: dict[str, str]) -> ProviderResult:
    binary = env.get("OPENCODE_BIN") or (
        "/snap/bin/opencode" if Path("/snap/bin/opencode").is_file() else "opencode"
    )
    base_command = [binary, "run", "--title", _opencode_session_title(request.label)]
    if spec.provider in {"opencode", "opencode-go", "vercel", "amd", "openrouter"}:
        role = "soren-research" if "RESEARCH" in request.label.upper() or "PREPASS" in request.label.upper() else "soren-lite"
        base_command += ["--agent", role]
    base_command += ["--model", _opencode_model(spec), request.prompt]
    if spec.provider == "amd":
        env = _amd_env(env)
    attempts = 2 if env.get("OPENCODE_ABORT_RETRY", "1") == "1" and spec.provider != "vercel" else 1
    started = time.monotonic()
    last_rc, last_stdout, last_stderr = 1, "", ""
    for attempt in range(attempts):
        remaining = float(timeout) - (time.monotonic() - started)
        if remaining <= 0:
            return ProviderResult(124, failure_kind="timeout", detail="timeout")
        last_rc, last_stdout, last_stderr = _process(
            base_command, timeout=remaining, env=env
        )
        if last_rc == 124 or (last_rc != 0 and _rate_limited(last_stderr)):
            break
        if last_rc == 0:
            output = _clean_model_output(last_stdout)
            if output and _rate_limited(output):
                return ProviderResult(79, failure_kind="rate_limit", detail="rate_limit")
            if output and not PROVIDER_ERROR_RE.search(output):
                if len(output.encode("utf-8")) > MAX_OUTPUT_BYTES:
                    return ProviderResult(1, failure_kind="output_too_large", detail="output_too_large")
                return ProviderResult(0, output=output)
        if attempt + 1 < attempts:
            wait_sec = _retry_wait(env)
            remaining = float(timeout) - (time.monotonic() - started)
            if remaining <= 0:
                break
            time.sleep(min(wait_sec, remaining))
    if last_rc != 0:
        return _failed(last_rc, last_stderr)
    output = _clean_model_output(last_stdout)
    if not output:
        return ProviderResult(1, failure_kind="empty_output", detail="empty_output")
    if _rate_limited(output):
        return ProviderResult(79, failure_kind="rate_limit", detail="rate_limit")
    if PROVIDER_ERROR_RE.search(output):
        return ProviderResult(1, failure_kind="provider_failed", detail="provider_error")
    if len(output.encode("utf-8")) > MAX_OUTPUT_BYTES:
        return ProviderResult(1, failure_kind="output_too_large", detail="output_too_large")
    return ProviderResult(0, output=output)


def _direct_chat(spec: AgentSpec, request: DispatchRequest, timeout: float,
                 env: dict[str, str]) -> ProviderResult:
    """Explicit direct API specs never start OpenCode or invent a fallback.

    Normal COMMENT/RADIO/CORNER/IMPROVE generation is allowed; RESEARCH/PREPASS remain
    separate. CC_TRANSLATION is admitted only as an exact label (no prefix
    match) and only here: the caption adapter calls call_agent directly and
    never goes through dispatch(), so validate_label and the COMMENT/RADIO
    queue/backoff lanes do not apply to it. The request's ordered agents, if
    any, are still the operator's explicit application-level fallback policy.
    """
    from . import direct_http as _direct_http
    if not (direct_label_allowed(request.label) or request.label == "CC_TRANSLATION"):
        return ProviderResult(2, failure_kind="invalid_provider", detail="generation_only")
    if spec.raw != f"{spec.provider}:{spec.model}":
        return ProviderResult(2, failure_kind="invalid_provider", detail="invalid_provider")
    try:
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout")
        # Builds and validates the profile; fails before worker/key transmission.
        settings = _direct_http.direct_settings_from_env(
            spec.provider.removesuffix("-api"), spec.model or "", env)
        # Lane generation uses the "generation" ceilings, not the Discord chat ones.
        output = _direct_http.complete_chat_once(
            settings, [{"role": "user", "content": request.prompt}],
            min(float(timeout), _direct_http.MAX_DIRECT_TIMEOUT_SEC), raw_reply=True,
            limits="generation")
    except _direct_http.DirectChatRateLimit:
        return ProviderResult(79, failure_kind="rate_limit", detail="rate_limit")
    except _direct_http.DirectChatTruncated:
        return ProviderResult(1, failure_kind="truncated", detail="truncated")
    except Exception:
        return ProviderResult(1, failure_kind="provider_failed", detail="direct_chat_failed")
    output = _clean_model_output(output)
    if not output:
        return ProviderResult(1, failure_kind="empty_output", detail="empty_output")
    # A valid reply may discuss HTTP 429/auth errors; only transport signals
    # classify provider failure. Never infer quota from generated prose.
    return ProviderResult(0, output=output)


def call_agent(
    spec: AgentSpec,
    request: DispatchRequest,
    *,
    timeout: float,
    env: dict[str, str],
) -> ProviderResult:
    try:
        validate_images(request.images)
    except ValueError:
        return ProviderResult(2, failure_kind="invalid_response", detail="invalid_images")
    if request.images:
        if not image_capable(spec, env):
            return ProviderResult(2, failure_kind="unsupported_image_model")
        try:
            fresh = request.image_guard is not None and request.image_guard()
        except Exception:
            fresh = False
        if fresh is not True:
            return ProviderResult(1, failure_kind="image_context_expired")
    if spec.provider in DIRECT_CHAT_PROVIDERS:
        return _direct_chat(spec, request, timeout, env)
    if spec.provider == "codex":
        return _codex(spec, request, timeout, env)
    if spec.provider in {"amd", "openrouter", "opencode", "opencode-go", "vercel"}:
        return _opencode(spec, request, timeout, env)
    return ProviderResult(2, failure_kind="invalid_provider", detail="invalid_provider")
