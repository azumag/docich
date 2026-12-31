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
from .images import image_capable, user_content, validate_images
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

_DIRECT_DETAIL_BY_REASON = {
    "timeout": "direct_timeout",
    "worker_timeout": "direct_worker_timeout",
    "transport_error": "direct_transport_error",
    "http_400": "direct_http_400",
    "http_401": "direct_http_401",
    "http_403": "direct_http_403",
    "http_404": "direct_http_404",
    "http_429": "direct_http_429",
    "http_4xx": "direct_http_4xx",
    "http_5xx": "direct_http_5xx",
    "http_other": "direct_http_other",
    "invalid_profile": "direct_invalid_profile",
    "invalid_request": "direct_invalid_request",
    "invalid_response": "direct_invalid_response",
    "worker_error": "direct_worker_error",
    "provider_failed": "direct_chat_failed",
}


def _rate_limited(text: str) -> bool:
    return bool(RATE_LIMIT_RE.search(text or ""))


def _clean_model_output(text: str) -> str:
    import re as _re

    value = str(text or "")
    for tag in ("think", "analysis"):
        value = _re.sub(rf"<{tag}\b[^>]*>.*?</{tag}\s*>", "", value, flags=_re.I | _re.S)
        value = _re.sub(rf"<{tag}\b[^>]*>.*\Z", "", value, flags=_re.I | _re.S)
    value = _re.sub(r"</?(?:final|assistant_response)\b[^>]*>", "", value, flags=_re.I)
    # beam-contributor sometimes appends its chat-template markup, and even its
    # reasoning, after the finished reply. Nothing from there on is content.
    value = _re.sub(r"(?:</?rfl:|<\|(?:start|channel|message|end|return)\|>).*\Z", "", value,
                    flags=_re.I | _re.S)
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


_ENV_FILE_MAX_BYTES = 64 * 1024
_ENV_KEY_RE = re.compile(r"[A-Z][A-Z0-9_]{0,127}")


def _env_values_from_file(path: str, keys) -> dict[str, str]:
    """Return only ``keys`` from an owner-only ``KEY=VALUE`` file; unusable means {}.

    The file is opened without following a symlink and must be a regular file
    that neither group nor others can access, at most 64 KiB of UTF-8. Every
    other assignment in the file is ignored, so no unrelated secret is ever
    copied out. As with ``set -a; . file``, the last assignment of a key wins.
    A value that is not printable ASCII (a space, an inline comment) is dropped.
    """
    wanted = tuple(keys)
    if not path or any(not _ENV_KEY_RE.fullmatch(key) for key in wanted):
        return {}
    descriptor = None
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
            return {}
        raw = os.read(descriptor, _ENV_FILE_MAX_BYTES + 1)
        if len(raw) > _ENV_FILE_MAX_BYTES:
            return {}
        lines = raw.decode("utf-8").splitlines()
    except (OSError, UnicodeError):
        return {}
    finally:
        if descriptor is not None:
            os.close(descriptor)
    found: dict[str, str] = {}
    for line in lines:
        name, separator, value = line.removeprefix("export ").partition("=")
        if separator and name in wanted:
            found[name] = value.strip()
    values = {}
    for name, value in found.items():
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if value and all(33 <= ord(c) <= 126 for c in value):
            values[name] = value
    return values


def _env_value_from_file(path: str, key: str) -> str:
    """Return one key from an owner-only env file, or "" when unusable."""
    return _env_values_from_file(path, (key,)).get(key, "")


def _home(env: dict[str, str]) -> str:
    return env.get("HOME") or os.environ.get("HOME", "")


def _owner_file(env: dict[str, str], override: str, *default: str) -> str:
    """``env[override]`` if given, else ``$HOME/<default...>``; "" without a home."""
    path = env.get(override, "")
    if path:
        return path
    home = _home(env)
    return os.path.join(home, *default) if home else ""


def _amd_env(env: dict[str, str]) -> dict[str, str]:
    """Supply the key that opencode's amd-token-factory provider reads.

    Soren workers already carry AMD_API_KEY, but docich processes started by
    tmux or systemd do not, so every amd attempt ended in "Login required".
    Read it from the same owner-managed file, for amd calls only.
    """
    if env.get("AMD_API_KEY", os.environ.get("AMD_API_KEY", "")):
        return env
    path = _owner_file(env, "DOCICH_AMD_ENV_FILE", ".config", "soren-litellm.env")
    value = _env_value_from_file(path, "AMD_API_KEY")
    return {**env, "AMD_API_KEY": value} if value else env


# Direct HTTP settings each profile may take from an owner-managed file when the
# process env lacks them. One entry per value: (env names that mean "already
# configured", file override env, default path under $HOME, keys to read; the
# first key found is used, so a value and its _FILE form never both enter).
# Only these three free/low-cost profiles are listed: openrouter, vercel and
# sarashina are deliberately absent, so a paid gateway is never enabled here.
_SOREN_ENV = ("DOCICH_SOREN_ENV_FILE", ("soren", ".env"))
_DIRECT_ENV_SOURCES = {
    "amd-api": (
        (("AMD_API_KEY", "AMD_API_KEY_FILE"),
         "DOCICH_AMD_ENV_FILE", (".config", "soren-litellm.env"), ("AMD_API_KEY",)),
        (("DOCICH_CHAT_AMD_UPSTREAM",),
         "DOCICH_DIRECT_CHAT_ENV_FILE", (".config", "docich", "direct-chat.env"),
         ("DOCICH_CHAT_AMD_UPSTREAM",)),
    ),
    # soren/.env holds the current key; the copy in soren-litellm.env is older.
    "opencode-go-api": (
        (("OPENCODE_GO_API_KEY", "OPENCODE_GO_API_KEY_FILE"),
         *_SOREN_ENV, ("OPENCODE_GO_API_KEY",)),
    ),
    "cloudflare-api": (
        (("DOCICH_CHAT_CLOUDFLARE_ACCOUNT_ID",),
         *_SOREN_ENV, ("DOCICH_CHAT_CLOUDFLARE_ACCOUNT_ID",)),
        (("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_API_TOKEN_FILE"),
         *_SOREN_ENV, ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_API_TOKEN_FILE")),
    ),
}


def _direct_env(spec: AgentSpec, env: dict[str, str]) -> dict[str, str]:
    """Return a copy of ``env`` with this profile's missing settings filled in.

    The caller's env (a value or its ``*_FILE`` form) always wins. Nothing is
    written to ``os.environ``, and only the listed keys are read, so other
    secrets in the same files never reach this process's env or a child.
    """
    sources = _DIRECT_ENV_SOURCES.get(spec.provider, ())
    filled = dict(env)
    cache: dict[tuple[str, tuple[str, ...]], dict[str, str]] = {}
    for configured, override, default, keys in sources:
        if any(filled.get(name, "").strip() for name in configured):
            continue
        path = _owner_file(filled, override, *default)
        if (path, keys) not in cache:
            cache[(path, keys)] = _env_values_from_file(path, keys)
        values = cache[(path, keys)]
        for key in keys:
            if values.get(key):
                filled[key] = values[key]
                break
    return filled


def _opencode(spec: AgentSpec, request: DispatchRequest, timeout: float, env: dict[str, str]) -> ProviderResult:
    binary = env.get("OPENCODE_BIN") or (
        "/snap/bin/opencode" if Path("/snap/bin/opencode").is_file() else "opencode"
    )
    base_command = [binary, "run", "--title", _opencode_session_title(request.label)]
    if spec.provider in {"opencode", "opencode-go", "vercel", "amd", "openrouter"}:
        role = "soren-research" if "RESEARCH" in request.label.upper() or "PREPASS" in request.label.upper() else "soren-lite"
        base_command += ["--agent", role]
    if spec.model == "beam-contributor":
        base_command += ["--variant", "low"]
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


_LOW_REASONING_LABELS = frozenset({
    "CORNER:jiji-news-briefing",
    "CORNER:trpg-scenario",
    "CORNER:hanjuku-scene",
    "CORNER:paper-corner-draft",
    "CORNER:paper-corner-draft-repair",
})


def _direct_chat(spec: AgentSpec, request: DispatchRequest, timeout: float,
                 env: dict[str, str]) -> ProviderResult:
    """Explicit direct API specs never start OpenCode or invent a fallback.

    Normal COMMENT/RADIO/CORNER/IMPROVE generation is allowed; RESEARCH and
    non-RADIO PREPASS remain separate. CC_TRANSLATION is admitted only as an exact
    label (no prefix match) and only here: the caption adapter calls call_agent directly and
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
            spec.provider.removesuffix("-api"), spec.model or "", _direct_env(spec, env))
        content = user_content(request.prompt, request.images)
        # Lane generation uses the "generation" ceilings, not the Discord chat ones.
        # JSON-output corners that must not spend the ceiling on reasoning opt in;
        # other lanes keep their models' defaults.
        extra = ({"low_reasoning": True}
                 if request.label in _LOW_REASONING_LABELS or spec.model == "beam-contributor" else {})
        if request.max_tokens is not None:
            extra["max_tokens"] = request.max_tokens
        output = _direct_http.complete_chat_once(
            settings, [{"role": "user", "content": content}],
            min(float(timeout), _direct_http.GENERATION_LIMITS.max_timeout_sec), raw_reply=True,
            limits="generation", **extra)
    except _direct_http.DirectChatRateLimit:
        return ProviderResult(79, failure_kind="rate_limit", detail="rate_limit")
    except _direct_http.DirectChatTruncated:
        return ProviderResult(1, failure_kind="truncated", detail="truncated")
    except _direct_http.DirectChatError as exc:
        if exc.reason == "rate_limit":
            return ProviderResult(79, failure_kind="rate_limit", detail="rate_limit")
        if exc.reason == "truncated":
            return ProviderResult(1, failure_kind="truncated", detail="truncated")
        return ProviderResult(
            1, failure_kind="provider_failed",
            detail=_DIRECT_DETAIL_BY_REASON.get(exc.reason, "direct_chat_failed"))
    except Exception:
        return ProviderResult(1, failure_kind="provider_failed", detail="direct_chat_failed")
    output = _clean_model_output(output)
    if not output:
        return ProviderResult(1, failure_kind="empty_output", detail="empty_output")
    # A valid reply may discuss HTTP 429/auth errors; only transport signals
    # classify provider failure. Never infer quota from generated prose.
    return ProviderResult(0, output=output, images_sent=len(request.images))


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
