"""Bounded, retry-free direct chat completions over fixed operator profiles.

Standard library only, with no relative or ``docich`` imports: the same file is
bind-mounted into the research sandbox, copied into the Discord image and run as
its own worker process (``python3 -I -B direct_http.py complete``).
"""
from __future__ import annotations

from dataclasses import dataclass, field
import http.client
import json
import math
import os
from pathlib import Path
import re
import secrets
import selectors
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
from types import MappingProxyType
from typing import Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener

MAX_RESPONSE_BYTES = 65536  # The "chat" response cap (Discord imports this name).
MAX_WORKER_INPUT_BYTES = 262144
MAX_WORKER_OUTPUT_BYTES = 262144
MAX_IMAGE_BYTES = 1024 * 1024
_IMAGE_DATA_URL_PREFIX = "data:image/jpeg;base64,"
MAX_IMAGE_DATA_URL_CHARS = len(_IMAGE_DATA_URL_PREFIX) + 4 * ((MAX_IMAGE_BYTES + 2) // 3)
MAX_IMAGE_REQUEST_BYTES = 2 * 1024 * 1024
MAX_IMAGE_WORKER_INPUT_BYTES = MAX_IMAGE_REQUEST_BYTES + 65536
_IMAGE_DATA_URL_RE = re.compile(
    r"data:image/jpeg;base64,[A-Za-z0-9+/]+={0,2}\Z")
MAX_DIRECT_TIMEOUT_SEC = 45.0
WORKER_MODE = "complete"
API_KEY_ENV = "DOCICH_DIRECT_API_KEY"

DIRECT_FAILURE_REASONS = frozenset({
    "provider_failed", "rate_limit", "truncated", "timeout", "worker_timeout",
    "transport_error", "http_400", "http_401", "http_403", "http_404", "http_429",
    "http_4xx", "http_5xx", "http_other", "invalid_profile", "invalid_request",
    "invalid_response", "worker_error",
})
WORKER_REPORTABLE_REASONS = frozenset({
    "provider_failed", "timeout", "transport_error", "http_400", "http_401",
    "http_403", "http_404", "http_429", "http_4xx", "http_5xx", "http_other",
    "invalid_response",
})


def _http_error_reason(code) -> str:
    if type(code) is not int:
        return "http_other"
    if code in (400, 401, 403, 404, 429):
        return f"http_{code}"
    if 400 <= code < 500:
        return "http_4xx"
    if 500 <= code < 600:
        return "http_5xx"
    return "http_other"


class DirectChatError(RuntimeError):
    """Only fixed, non-sensitive error descriptions cross this boundary."""

    def __init__(self, message: str, *, reason: str = "provider_failed") -> None:
        super().__init__(message)
        self.reason = reason if reason in DIRECT_FAILURE_REASONS else "provider_failed"


class DirectChatRateLimit(DirectChatError):
    """Fixed rate-limit signal; no provider body/headers cross the boundary."""

    def __init__(self, message: str = "LLM rate limited") -> None:
        super().__init__(message, reason="rate_limit")


class DirectChatTruncated(DirectChatError):
    """Fixed signal for ``finish_reason == "length"``: the reply was cut off.

    Still a failure (a cut-off JSON or script is never a reply); the subclass
    only lets callers record *why* without any provider text.
    """

    def __init__(self, message: str = "LLM reply truncated") -> None:
        super().__init__(message, reason="truncated")


@dataclass(frozen=True)
class DirectLimits:
    """Per-use ceilings: output tokens, request body, response body, wall-clock seconds."""

    max_tokens: int
    request_bytes: int
    response_bytes: int
    max_timeout_sec: float


# "chat": the original contract of Discord replies and the research answer.
CHAT_LIMITS = DirectLimits(max_tokens=500, request_bytes=32768, response_bytes=MAX_RESPONSE_BYTES,
                           max_timeout_sec=MAX_DIRECT_TIMEOUT_SEC)
# "generation": lane generation through providers._direct_chat (COMMENT / RADIO /
# CORNER / IMPROVE / CC_TRANSLATION).  max_tokens is a safety ceiling, not a
# per-corner budget; runaway output is bounded by the response cap and the
# wall-clock timeout.  Both byte caps stay below the worker's stdin/stdout caps.
# Long corner output (e.g. a 5-7 slide JSON script) does not finish within the
# chat's 45 s / 4096 tokens, so generation gets its own, larger ceilings.
GENERATION_LIMITS = DirectLimits(max_tokens=8192, request_bytes=196608, response_bytes=196608,
                                 max_timeout_sec=240.0)
DIRECT_LIMITS = MappingProxyType({"chat": CHAT_LIMITS, "generation": GENERATION_LIMITS})
# The research proposal keeps its own, smaller request cap.
STRICT_PROPOSAL_REQUEST_BYTES = 16384


def _limits(name) -> DirectLimits:
    if type(name) is not str or name not in DIRECT_LIMITS:
        raise DirectChatError("LLM request failed", reason="invalid_request")
    return DIRECT_LIMITS[name]


def _max_tokens(value, limits: DirectLimits) -> int:
    """``None`` means the use's ceiling; anything else must fit under it."""
    if value is None:
        return limits.max_tokens
    if type(value) is not int or not 1 <= value <= limits.max_tokens:
        raise DirectChatError("LLM request failed", reason="invalid_request")
    return value


@dataclass(frozen=True)
class DirectChatSettings:
    base_url: str
    model: str
    api_key: str = field(default="", repr=False)
    provider: str = "compatible"
    upstream: str = ""
    billing_mode: str = ""

    @classmethod
    def from_profile(cls, profile) -> DirectChatSettings:
        """Copy only the six request attributes; nothing else of a caller travels."""
        names = ("base_url", "model", "api_key", "provider", "upstream", "billing_mode")
        values = {name: getattr(profile, name, None) for name in names}
        if any(not isinstance(value, str) for value in values.values()):
            raise DirectChatError("invalid direct chat profile", reason="invalid_profile")
        return cls(**values)


DIRECT_CHAT_PROFILES = ("openrouter", "vercel", "cloudflare", "sarashina", "amd", "opencode-go")
# Concrete chat model IDs only. Gateway router/virtual/variant IDs can enable
# tools or override request-level provider/fallback restrictions.
_DIRECT_CHAT_MODEL_TABLE = {
    "openrouter": (
        "openai/gpt-4.1-nano",
        "openai/gpt-6-luna",
    ),
    "vercel": (
        "openai/gpt-4.1-nano",
        "openai/gpt-6-luna",
        "inclusionai/ling-3.0-flash-fin",
        "zai/glm-5.3-flash",
        "xiaomi/mimo-v2.5",
        "xiaomi/mimo-v2.5-pro",
        "alibaba/qwen3.8-flash",
    ),
    "amd": (
        "DeepSeek-V4-Flash",
        "DeepSeek-V4.1-Flash",
    ),
    "cloudflare": (
        "@cf/meta/llama-3.1-8b-instruct-fp8-fast",
        "@cf/zai-org/glm-4.7-flash",
        "@cf/deepseek-ai/deepseek-v4.1-flash-1214",
        "meta/muse-ember-1.1",
    ),
    "sarashina": (
        "sarashina3-nano",
        "sarashina3-mini",
    ),
    # OpenCode Go models. longcat-2.5-preview-free and space-bunny-free stay out
    # by owner decision (2026-12-12 / 12-14). beam-contributor costs nothing on
    # Go (requests may be used for training) and was admitted on 2026-12-30
    # after a production /chat/completions probe. Zen's own free models are not
    # listed: they only serve the OpenCode client and answer 429 here.
    # muse-ember-1.1 is admitted after a production /chat/completions probe.
    "opencode-go": (
        "deepseek-v4.1-flash",
        "deepseek-v4-flash",
        "muse-ember-1.1",
        "beam-contributor",
        "muse-spark-1.3-contributor",
        "muse-spark-1.2-contributor",
        "mimo-v2.6-flash",
    ),
}
DIRECT_CHAT_MODELS = MappingProxyType(
    {profile: frozenset(models) for profile, models in _DIRECT_CHAT_MODEL_TABLE.items()}
)
_ROUTER_MODELS = frozenset({"auto", "openrouter/auto", "openrouter/free"})
# Workers AI IDs use "@cf/..."; third-party models on the Cloudflare REST API
# use "<author>/<model>" (for example "meta/muse-ember-1.1"). Router and
# dynamic-route IDs stay out.
_CLOUDFLARE_MODEL_RE = re.compile(
    r"(?:@cf/[A-Za-z0-9._/-]{1,240}"
    r"|(?!cf/|dynamic/)[a-z0-9][a-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._/-]{0,239})"
)
_GATEWAY_BASE_URLS = {
    "openrouter": "https://openrouter.ai/api/v1",
    "vercel": "https://ai-gateway.vercel.sh/v1",
}
# Same fixed endpoint as reply_research_api.BASE_URL.
OPENCODE_GO_BASE_URL = "https://opencode.ai/zen/go/v1"
_OPENCODE_GO_USER_AGENT = "docich-direct/1.0"


def _model_shape_ok(profile: str, model: str) -> bool:
    """Second gate behind the allowlist: a future entry cannot add routing."""
    name, colon, variant = model.partition(":")
    if model in _ROUTER_MODELS or name in _ROUTER_MODELS:
        return False
    if profile == "cloudflare":
        return _CLOUDFLARE_MODEL_RE.fullmatch(model) is not None
    if profile == "vercel":
        return not colon
    if profile == "opencode-go":
        return not colon and "/" not in model
    if profile == "openrouter":
        # ``:online``, ``:nitro``, ``:floor`` etc. change routing or add tools.
        return not colon or (bool(name) and variant == "free")
    return True


def strict_json(raw):
    """Reject duplicate fields/non-finite constants at native HTTP boundaries."""
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("invalid_json")
            result[key] = value
        return result
    def constant(_):
        raise ValueError("invalid_json")
    return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)


def read_secret(env: Mapping[str, str], name: str) -> str:
    value = env.get(name, "").strip()
    filename = env.get(name + "_FILE", "").strip()
    if value and filename:
        raise DirectChatError("secret value and secret file are mutually exclusive",
                              reason="invalid_profile")
    if not filename:
        return value
    descriptor = None
    try:
        descriptor = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o007:
            raise ValueError()
        raw = os.read(descriptor, 4097)
        if len(raw) > 4096:
            raise ValueError()
        value = raw.decode("ascii").removesuffix("\n").removesuffix("\r")
        if not value or any(not 33 <= ord(c) <= 126 for c in value):
            raise ValueError()
        return value
    except (OSError, UnicodeError, ValueError):
        raise DirectChatError("secret file unavailable or invalid", reason="invalid_profile") from None
    finally:
        if descriptor is not None:
            os.close(descriptor)


def clean_reply(value: str) -> str:
    if not isinstance(value, str):
        raise DirectChatError("invalid model reply", reason="invalid_response")
    for tag in ("think", "analysis"):
        value = re.sub(rf"<{tag}\b[^>]*>.*?</{tag}\s*>", "", value, flags=re.I | re.S)
        value = re.sub(rf"<{tag}\b[^>]*>.*\Z", "", value, flags=re.I | re.S)
    value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", value).strip()
    if not value:
        raise DirectChatError("empty model reply", reason="invalid_response")
    return value if len(value) <= 900 else value[:900] + "…"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _ResearchHTTPSConnection(http.client.HTTPSConnection):
    def _tunnel(self):
        """Canonical CONNECT independent of Python 3.11's HTTP/1.0 default.

        Keep the bridge/egress authority and strict header contract unchanged;
        no request credentials or user-controlled headers enter this handshake.
        """
        if self._tunnel_host != "opencode.ai" or self._tunnel_port != 443:
            raise OSError("invalid research authority")
        if any(name.casefold() != "host" or value != "opencode.ai:443"
               for name, value in self._tunnel_headers.items()):
            raise OSError("invalid research tunnel headers")
        self.send(b"CONNECT opencode.ai:443 HTTP/1.1\r\nHost: opencode.ai:443\r\n\r\n")
        response = self.response_class(self.sock, method="CONNECT")
        try:
            _, code, _ = response._read_status()
            total = 0
            while True:
                line = response.fp.readline(8193)
                total += len(line)
                if total > 8192 or not line:
                    raise OSError("invalid research tunnel response")
                if line == b"\r\n":
                    break
            if code != 200:
                raise OSError("research tunnel rejected")
        finally:
            response.close()


class _ResearchHTTPSHandler(HTTPSHandler):
    def https_open(self, request):
        return self.do_open(_ResearchHTTPSConnection, request, context=self._context)


def _pinned_base_ok(base_url: str, *, allow_loopback_http: bool) -> bool:
    """Single fixed endpoint: https (or opted-in loopback http), no userinfo/query/fragment."""
    try:
        url = urlsplit(base_url)
        _ = url.port
    except ValueError:
        return False
    if (url.scheme not in {"https", "http"} or url.username is not None or url.password is not None
            or url.query or url.fragment or not url.hostname or any(ord(c) <= 32 for c in base_url)):
        return False
    if url.scheme == "http" and not (allow_loopback_http
                                     and url.hostname in {"localhost", "127.0.0.1", "::1"}):
        return False
    segments = url.path.split("/")[1:]
    return (bool(re.fullmatch(r"(/[A-Za-z0-9._~-]{1,128})*", url.path))
            and not any(segment in {".", ".."} for segment in segments))


def _amd_base_ok(base_url: str) -> bool:
    """HTTPS only, and the base itself: never an empty ``?``/``#`` or the full route."""
    if any(c in "?#" or c.isspace() for c in base_url):
        return False
    if not _pinned_base_ok(base_url, allow_loopback_http=False):
        return False
    return not urlsplit(base_url).path.rstrip("/").endswith("/chat/completions")


def sarashina_pin(env: Mapping[str, str]) -> str:
    """Startup pin: the only scheme+host+port+path this profile may call.

    Redirects are never followed (_NoRedirect), so a request cannot leave the pin.
    """
    base = env.get("DOCICH_CHAT_SARASHINA_UPSTREAM", "").strip().rstrip("/")
    if not _pinned_base_ok(base, allow_loopback_http=True):
        raise DirectChatError("invalid sarashina upstream", reason="invalid_profile")
    url = urlsplit(base)
    return f"{url.scheme}://{url.netloc}{url.path}"


def amd_pin(env: Mapping[str, str]) -> str:
    """Startup pin for the operator's AMD endpoint (HTTPS, no loopback exception)."""
    base = env.get("DOCICH_CHAT_AMD_UPSTREAM", "").strip().rstrip("/")
    if not _amd_base_ok(base):
        raise DirectChatError("invalid amd upstream", reason="invalid_profile")
    url = urlsplit(base)
    return f"{url.scheme}://{url.netloc}{url.path}"


def direct_chat_options(settings) -> dict:
    """Operator-only direct chat profiles; no provider/model fallback list.

    Legacy compatible endpoints retain their existing behavior. Named gateways
    require their canonical HTTPS endpoint with fallbacks off where the gateway
    has that switch; an explicit upstream additionally pins one provider.
    This is routing policy, not a dollar budget or an account billing audit.
    """
    provider, upstream = settings.provider, settings.upstream
    if provider == "compatible":
        if upstream or settings.billing_mode:
            raise DirectChatError("invalid direct chat profile", reason="invalid_profile")
        return {}
    if (provider not in DIRECT_CHAT_PROFILES
            or not isinstance(settings.api_key, str) or not 0 < len(settings.api_key) <= 4096
            or any(not 33 <= ord(c) <= 126 for c in settings.api_key)
            or not isinstance(settings.model, str)):
        raise DirectChatError("invalid direct chat profile", reason="invalid_profile")
    if settings.model not in DIRECT_CHAT_MODELS[provider]:
        raise DirectChatError("unregistered direct chat model", reason="invalid_profile")
    if not _model_shape_ok(provider, settings.model):
        raise DirectChatError("invalid direct chat profile", reason="invalid_profile")
    if provider == "cloudflare":
        if (upstream or settings.billing_mode
                or not re.fullmatch(r"https://api\.cloudflare\.com/client/v4/accounts/[a-f0-9]{32}/ai/v1", settings.base_url)
                or _CLOUDFLARE_MODEL_RE.fullmatch(settings.model) is None):
            raise DirectChatError("invalid direct chat profile", reason="invalid_profile")
        return {"options": {"rejectIfBusy": True}}
    if provider == "sarashina":
        # Single operator-owned endpoint from DOCICH_CHAT_SARASHINA_UPSTREAM.
        # https only, except loopback http for a local relay; no userinfo,
        # query, or fragment; no billing mode or upstream routing.
        if (upstream or settings.billing_mode
                or not _pinned_base_ok(settings.base_url, allow_loopback_http=True)):
            raise DirectChatError("invalid direct chat profile", reason="invalid_profile")
        return {}
    if provider == "amd":
        if upstream or settings.billing_mode or not _amd_base_ok(settings.base_url):
            raise DirectChatError("invalid direct chat profile", reason="invalid_profile")
        return {}
    if provider == "opencode-go":
        # One fixed endpoint; no routing, upstream pin or billing declaration.
        if upstream or settings.billing_mode or settings.base_url != OPENCODE_GO_BASE_URL:
            raise DirectChatError("invalid direct chat profile", reason="invalid_profile")
        return {}
    if (settings.base_url != _GATEWAY_BASE_URLS[provider]
            or (upstream and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,63}", upstream))
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}", settings.model)):
        raise DirectChatError("invalid direct chat profile", reason="invalid_profile")
    if provider == "openrouter":
        if settings.billing_mode != "credits_only":
            raise DirectChatError("OpenRouter direct chat requires credits-only billing", reason="invalid_profile")
        pinned = {"only": [upstream], "order": [upstream]} if upstream else {}
        return {"provider": {**pinned, "allow_fallbacks": False, "require_parameters": True}}
    # Vercel BYOK can fall through to system credentials and spend credits.
    # The operator must declare a credits-only account without configured BYOK.
    # No request option is claimed to enforce or verify that account state.
    if settings.billing_mode != "credits_only":
        raise DirectChatError("Vercel direct chat requires credits-only billing", reason="invalid_profile")
    return {"providerOptions": {"gateway": {"only": [upstream]}}} if upstream else {}


def low_reasoning_options(provider: str, model: str) -> dict:
    """Request options that keep a thinking model from spending the whole output ceiling.

    Measured on the OpenCode Go endpoint with one 5-7 slide JSON prompt: by default
    both models used (almost) all 8192 tokens on reasoning and returned a cut-off or
    empty reply. Each option below produced a finished reply on the same prompt.
    Cloudflare's Workers AI provider documentation names glm-4.7-flash as a
    reasoning-capable model whose REST JSON input accepts ``reasoning_effort``.
    """
    if provider == "cloudflare" and model == "@cf/zai-org/glm-4.7-flash":
        return {"reasoning_effort": "low"}
    if provider != "opencode-go":
        return {}
    # beam-contributor spent all 8192 tokens on reasoning for 2 of 6 long
    # production prompts by default; "low" finished every one (2026-12-30).
    if model.startswith("muse-") or model == "beam-contributor":
        return {"reasoning_effort": "low"}
    if model.startswith("deepseek-"):
        return {"thinking": {"type": "disabled"}}
    return {}


def direct_settings_from_env(profile: str, model: str, env: Mapping[str, str]) -> DirectChatSettings:
    """Build one operator profile from env and validate it before anything is sent."""
    upstream = billing = ""
    if profile in _GATEWAY_BASE_URLS:
        key_name = "OPENROUTER_API_KEY" if profile == "openrouter" else "AI_GATEWAY_API_KEY"
        base = _GATEWAY_BASE_URLS[profile]
        upstream = env.get("DOCICH_CHAT_" + profile.upper() + "_UPSTREAM", "")
        billing = env.get("DOCICH_CHAT_" + profile.upper() + "_BILLING_MODE", "")
    elif profile == "cloudflare":
        key_name = "CLOUDFLARE_API_TOKEN"
        account = env.get("DOCICH_CHAT_CLOUDFLARE_ACCOUNT_ID", "")
        base = f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1"
        if model.startswith("cf/"):
            model = "@" + model
        elif _CLOUDFLARE_MODEL_RE.fullmatch(model) is None:
            model = ""
    elif profile == "sarashina":
        key_name = "SARASHINA_RELAY_TOKEN"
        base = env.get("DOCICH_CHAT_SARASHINA_UPSTREAM", "").strip().rstrip("/")
    elif profile == "amd":
        key_name = "AMD_API_KEY"
        base = amd_pin(env)
    elif profile == "opencode-go":
        key_name = "OPENCODE_GO_API_KEY"
        base = OPENCODE_GO_BASE_URL
    else:
        raise DirectChatError("invalid direct chat profile", reason="invalid_profile")
    settings = DirectChatSettings(base_url=base, model=model, api_key=read_secret(env, key_name),
                                  provider=profile, upstream=upstream, billing_mode=billing)
    direct_chat_options(settings)  # Fail before worker/key transmission.
    return settings


def post_chat_completion(settings, messages, *, max_tokens=None, timeout_sec=45, proxy_url=None,
                         strict_proposal=False, session_id=None, raw_reply=False,
                         limits="chat", low_reasoning=False) -> str:
    """Exactly one POST with no retry, redirect or ambient proxy.

    ``limits`` selects :data:`DIRECT_LIMITS`; ``max_tokens=None`` uses its ceiling.
    """
    s = DirectChatSettings.from_profile(settings)
    use = _limits(limits)
    max_tokens = _max_tokens(max_tokens, use)
    if (type(timeout_sec) not in (int, float)
            or not 0 < timeout_sec <= use.max_timeout_sec):
        raise DirectChatError("LLM request failed", reason="invalid_request")
    # Only the fixed namespace bridge may supply this explicit proxy. The
    # regular conversation API still ignores all ambient proxy settings.
    if proxy_url is not None and (not isinstance(proxy_url, str)
            or not re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}", proxy_url)
            or int(proxy_url.rsplit(":", 1)[1]) > 65535):
        raise DirectChatError("LLM request failed", reason="invalid_request")
    if session_id is not None and (not isinstance(session_id, str) or not re.fullmatch(r"[a-f0-9]{32}", session_id)):
        raise DirectChatError("LLM request failed", reason="invalid_request")
    options = direct_chat_options(s)
    if low_reasoning is True:
        options = {**options, **low_reasoning_options(s.provider, s.model)}
    # Research-only transport features never combine with a named paid profile,
    # including the profiles whose request options are empty.
    if s.provider != "compatible" and (proxy_url is not None or strict_proposal or session_id is not None):
        raise DirectChatError("LLM request failed", reason="invalid_request")
    # Larger generation ceilings exist only for the named, finish-checked profiles.
    if use is not CHAT_LIMITS and s.provider == "compatible":
        raise DirectChatError("LLM request failed", reason="invalid_request")
    body = json.dumps({"model": s.model, "messages": messages,
                       "stream": False, "max_tokens": max_tokens, **options}, ensure_ascii=False).encode()
    has_images = _messages_have_images(messages)
    if has_images and (s.provider == "compatible" or proxy_url is not None
                       or strict_proposal or session_id is not None):
        raise DirectChatError("LLM request failed", reason="invalid_request")
    request_limit = MAX_IMAGE_REQUEST_BYTES if has_images else use.request_bytes
    if ((strict_proposal and len(body) > STRICT_PROPOSAL_REQUEST_BYTES)
            or (s.provider != "compatible" and len(body) > request_limit)):
        raise DirectChatError("LLM request failed", reason="invalid_request")
    headers = {"Content-Type": "application/json"}
    if s.api_key:
        headers["Authorization"] = "Bearer " + s.api_key
    if s.provider == "opencode-go":
        # Not urllib's default agent; the research path also names itself.
        headers["User-Agent"] = _OPENCODE_GO_USER_AGENT
        # OpenCode Go rejects chat requests without a session id (HTTP 400
        # MissingSessionID). Each call is its own one-turn conversation here,
        # so a fresh random id per request; it carries no caller data.
        headers["x-opencode-session"] = secrets.token_hex(16)
    if session_id is not None:
        headers.update({"User-Agent": "docich-research/1.0",
                        "x-opencode-session": session_id})
    request = Request(s.base_url + "/chat/completions", data=body,
                      headers=headers, method="POST")
    try:
        proxy = {"https": proxy_url} if proxy_url else {}
        handlers = [ProxyHandler(proxy), _NoRedirect()]
        if proxy_url is not None:
            handlers.append(_ResearchHTTPSHandler())
        with build_opener(*handlers).open(request, timeout=timeout_sec) as response:
            raw = response.read(use.response_bytes + 1)
        if len(raw) > use.response_bytes:
            raise ValueError("oversized response")
        result = strict_json(raw) if strict_proposal or s.provider != "compatible" else json.loads(raw)
        if strict_proposal and (type(result) is not dict or type(result.get("choices")) is not list
                                or len(result["choices"]) != 1):
            raise ValueError("invalid research response")
        if s.provider != "compatible":
            choices = result.get("choices")
            if (type(choices) is list and len(choices) == 1 and type(choices[0]) is dict
                    and choices[0].get("finish_reason") == "length"):
                raise DirectChatTruncated("LLM reply truncated")
            usage = result.get("usage", {})
            if (type(result.get("choices")) is not list or len(result["choices"]) != 1
                    or result["choices"][0].get("finish_reason") != "stop"
                    or type(usage) is not dict
                    or type(usage.get("completion_tokens")) is not int
                    or not 0 <= usage["completion_tokens"] <= max_tokens):
                raise ValueError("invalid chat response")
        choice = result["choices"][0]
        message = choice["message"]
        if (message.get("tool_calls") is not None or message.get("function_call") is not None
                or choice.get("finish_reason") in {"tool_calls", "function_call"}):
            raise ValueError("tool result is not a chat reply")
        if strict_proposal:
            usage = result.get("usage", {})
            content = message["content"]
            if (choice.get("finish_reason") != "stop" or not isinstance(content, str)
                    or len(content.encode("utf-8")) > 8192
                    or type(usage) is not dict
                    or type(usage.get("completion_tokens")) is not int
                    or not 0 <= usage["completion_tokens"] <= max_tokens
                    or type(strict_json(content)) is not dict):
                raise ValueError("invalid research proposal")
            return content  # Never truncate a structured proposal.
        if raw_reply:
            content = message["content"]
            if not isinstance(content, str) or not content.strip():
                raise ValueError("invalid chat response")
            return content  # Preserve caller-owned structured reply payloads.
        return clean_reply(message["content"])
    except (DirectChatTruncated, DirectChatRateLimit):
        raise
    except DirectChatError as exc:
        raise DirectChatError("LLM request failed", reason=exc.reason) from None
    except HTTPError as exc:
        limited = s.provider != "compatible" and exc.code == 429
        reason = "rate_limit" if limited else _http_error_reason(exc.code)
        exc.close()
        if limited:
            raise DirectChatRateLimit("LLM rate limited") from None
        raise DirectChatError("LLM request failed", reason=reason) from None
    except URLError as exc:
        timed_out = isinstance(getattr(exc, "reason", None), (TimeoutError, socket.timeout))
        raise DirectChatError(
            "LLM request failed", reason="timeout" if timed_out else "transport_error") from None
    except (TimeoutError, socket.timeout):
        raise DirectChatError("LLM request failed", reason="timeout") from None
    except (OSError, http.client.HTTPException):
        raise DirectChatError("LLM request failed", reason="transport_error") from None
    except (ValueError, KeyError, TypeError):
        raise DirectChatError("LLM request failed", reason="invalid_response") from None
    except Exception:
        raise DirectChatError("LLM request failed", reason="provider_failed") from None


def _valid_timeout(value, *, max_timeout: float = MAX_DIRECT_TIMEOUT_SEC) -> bool:
    return (type(value) in (int, float) and math.isfinite(value)
            and 0 < value <= max_timeout)


def _valid_messages(messages) -> bool:
    """Plain text turns, or one bounded user text+JPEG data-URL turn.

    Tool, name and provider-specific fields stay forbidden.  The only
    multimodal shape accepted is the exact one built by ``user_content``:
    a single user message with one text part followed by one JPEG data-URL
    part.  The text-only contract is unchanged.
    """
    return (type(messages) is list and bool(messages)
            and all(type(m) is dict and set(m) == {"role", "content"}
                    and m["role"] in ("system", "user", "assistant")
                    and _valid_message_content(m["role"], m["content"])
                    for m in messages))


def _valid_message_content(role, content) -> bool:
    if type(content) is str:
        return True
    if role != "user" or type(content) is not list or len(content) != 2:
        return False
    text, image = content
    if (type(text) is not dict or set(text) != {"type", "text"}
            or text.get("type") != "text" or type(text.get("text")) is not str):
        return False
    if (type(image) is not dict or set(image) != {"type", "image_url"}
            or image.get("type") != "image_url"):
        return False
    attachment = image.get("image_url")
    if type(attachment) is not dict or set(attachment) != {"url"}:
        return False
    url = attachment.get("url")
    return (type(url) is str and len(url) <= MAX_IMAGE_DATA_URL_CHARS
            and _IMAGE_DATA_URL_RE.fullmatch(url) is not None)


def _messages_have_images(messages) -> bool:
    return (type(messages) is list and any(
        type(message) is dict and type(message.get("content")) is list
        for message in messages))


def _run_isolated(argv, payload: bytes, env: dict[str, str], timeout: float,
                  *, use_pipe: bool = False) -> bytes:
    """Bounded output and deadline; kill the whole group AND reap on every outcome.

    Image requests use an in-memory stdin pipe so the JPEG never touches a
    filesystem temporary file.  Text-only requests keep the established
    TemporaryFile path, which is small and already reviewed.
    """
    if not timeout > 0:
        raise DirectChatError("LLM request failed", reason="invalid_request")
    deadline = time.monotonic() + timeout
    incoming = None
    if use_pipe:
        stdin_arg = subprocess.PIPE
    else:
        incoming = tempfile.TemporaryFile()
        incoming.write(payload)
        incoming.seek(0)
        stdin_arg = incoming
    proc = None
    try:
        proc = subprocess.Popen(argv, stdin=stdin_arg, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, env=env, cwd="/",
                                start_new_session=True, close_fds=True)
        output = bytearray()
        try:
            if use_pipe:
                fd = proc.stdin.fileno()
                os.set_blocking(fd, False)
                view = memoryview(payload)
                offset = 0
                with selectors.DefaultSelector() as selector:
                    selector.register(proc.stdin, selectors.EVENT_WRITE)
                    while offset < len(view):
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise DirectChatError("LLM request failed", reason="worker_timeout")
                        if not selector.select(min(remaining, .2)):
                            if proc.poll() is not None:
                                break
                            continue
                        try:
                            written = os.write(fd, view[offset:offset + 65536])
                        except BlockingIOError:
                            continue
                        except BrokenPipeError:
                            break
                        if written <= 0:
                            break
                        offset += written
                try:
                    proc.stdin.close()
                except OSError:
                    pass
            with selectors.DefaultSelector() as selector:
                selector.register(proc.stdout, selectors.EVENT_READ)
                while selector.get_map():
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise DirectChatError("LLM request failed", reason="worker_timeout")
                    for key, _ in selector.select(min(remaining, .2)):
                        data = os.read(key.fd, min(8192, MAX_WORKER_OUTPUT_BYTES + 1 - len(output)))
                        if not data:
                            selector.unregister(key.fileobj)
                            continue
                        output.extend(data)
                        if len(output) > MAX_WORKER_OUTPUT_BYTES:
                            raise DirectChatError("LLM request failed", reason="invalid_response")
        finally:
            # Signal the group before any poll()/wait() reaps the leader, so the
            # group id cannot have been reused and no descendant survives.
            if proc is not None:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                try:
                    proc.wait(timeout=5)
                finally:
                    if proc.stdin is not None:
                        try:
                            proc.stdin.close()
                        except OSError:
                            pass
                    if proc.stdout is not None:
                        proc.stdout.close()
    finally:
        if incoming is not None:
            incoming.close()
    if proc is None:
        raise DirectChatError("LLM request failed", reason="worker_error")
    # A negative status is the kill above racing a worker that already closed
    # stdout; the caller's strict parse rejects anything incomplete.
    if proc.returncode > 0:
        raise DirectChatError("LLM request failed", reason="worker_error")
    return bytes(output)


def complete_chat_once(settings, messages, remaining, *, raw_reply=False, max_tokens=None,
                       limits="chat", low_reasoning=False) -> str:
    """One persona API request in a child process, forcibly bounded by its caller.

    ``limits`` selects :data:`DIRECT_LIMITS` (default ``"chat"``, the original
    500-token / 32 KiB contract); ``max_tokens=None`` uses that ceiling.
    """
    use = _limits(limits)
    if not _valid_timeout(remaining, max_timeout=use.max_timeout_sec):
        raise DirectChatError("LLM request failed", reason="invalid_request")
    started = time.monotonic()
    profile = DirectChatSettings.from_profile(settings)
    direct_chat_options(profile)
    max_tokens = _max_tokens(max_tokens, use)
    if (not _valid_messages(messages) or type(raw_reply) is not bool
            or (use is not CHAT_LIMITS and profile.provider == "compatible")):
        raise DirectChatError("LLM request failed", reason="invalid_request")
    has_images = _messages_have_images(messages)
    if has_images and (profile.provider == "compatible"
                       or profile.provider not in DIRECT_CHAT_PROFILES):
        raise DirectChatError("LLM request failed", reason="invalid_request")
    try:
        payload = json.dumps({"base": profile.base_url, "model": profile.model,
                              "messages": messages, "timeout": remaining,
                              "provider": profile.provider, "upstream": profile.upstream,
                              "billing_mode": profile.billing_mode, "raw_reply": raw_reply,
                              "max_tokens": max_tokens, "limits": limits,
                              **({"low_reasoning": True} if low_reasoning is True else {})},
                             ensure_ascii=False).encode()
    except (ValueError, TypeError):
        raise DirectChatError("LLM request failed", reason="invalid_request") from None
    payload_limit = MAX_IMAGE_WORKER_INPUT_BYTES if has_images else MAX_WORKER_INPUT_BYTES
    if len(payload) > payload_limit:
        raise DirectChatError("LLM request failed", reason="invalid_request")
    try:
        argv = [sys.executable, "-I", "-B", str(Path(__file__).resolve()), WORKER_MODE]
        # No Discord token, memory path, ambient credentials or proxy environment.
        env = {API_KEY_ENV: profile.api_key}
        budget = remaining - (time.monotonic() - started)
        if budget <= 0:
            raise DirectChatError("LLM request failed", reason="worker_timeout")
        if has_images:
            raw = _run_isolated(argv, payload, env, budget, use_pipe=True)
        else:
            raw = _run_isolated(argv, payload, env, budget)
        value = strict_json(raw)
    except DirectChatError:
        raise
    except (ValueError, TypeError):
        raise DirectChatError("LLM request failed", reason="invalid_response") from None
    except Exception:
        raise DirectChatError("LLM request failed", reason="worker_error") from None
    if type(value) is dict and set(value) == {"error"} and type(value.get("error")) is str:
        token = value["error"]
        if token == "rate_limit":
            raise DirectChatRateLimit("LLM rate limited")
        if token == "truncated":
            raise DirectChatTruncated("LLM reply truncated")
        if token in WORKER_REPORTABLE_REASONS:
            raise DirectChatError("LLM request failed", reason=token)
        raise DirectChatError("LLM request failed", reason="invalid_response")
    if type(value) is not dict or set(value) != {"reply"} or type(value["reply"]) is not str:
        raise DirectChatError("LLM request failed", reason="invalid_response")
    return value["reply"]


_REQUEST_FIELDS = frozenset({"base", "model", "messages", "timeout", "provider", "upstream",
                             "billing_mode", "raw_reply", "max_tokens", "limits"})
# A parent still running the previous module (until its process restarts after a
# deploy) sends no "limits"; serve it exactly as before, with the chat limits.
_LEGACY_REQUEST_FIELDS = _REQUEST_FIELDS - {"limits"}


def _worker_main(argv, stdin, stdout, environ) -> int:
    """Child side of complete_chat_once. Never emit keys, text or raw exceptions."""
    try:
        if list(argv) != [WORKER_MODE]:
            return 2
        raw = stdin.read(MAX_IMAGE_WORKER_INPUT_BYTES + 1)
        if len(raw) > MAX_IMAGE_WORKER_INPUT_BYTES:
            return 2
        payload = strict_json(raw)
        if type(payload) is dict and set(payload) == _LEGACY_REQUEST_FIELDS:
            payload = {**payload, "limits": "chat"}
        low_reasoning = False
        if type(payload) is dict and "low_reasoning" in payload:
            payload = dict(payload)
            low_reasoning = payload.pop("low_reasoning") is True
        if (type(payload) is not dict or set(payload) != _REQUEST_FIELDS
                or type(payload["raw_reply"]) is not bool
                or type(payload["limits"]) is not str or payload["limits"] not in DIRECT_LIMITS
                or not _valid_timeout(payload["timeout"],
                                      max_timeout=DIRECT_LIMITS[payload["limits"]].max_timeout_sec)
                or not _valid_messages(payload["messages"])
                or len(raw) > (MAX_IMAGE_WORKER_INPUT_BYTES
                               if _messages_have_images(payload["messages"])
                               else MAX_WORKER_INPUT_BYTES)
                or API_KEY_ENV not in environ):
            return 2
        settings = DirectChatSettings.from_profile(DirectChatSettings(
            base_url=payload["base"], model=payload["model"], api_key=environ[API_KEY_ENV],
            provider=payload["provider"], upstream=payload["upstream"],
            billing_mode=payload["billing_mode"]))
    except Exception:
        return 2
    try:
        try:
            result = {"reply": post_chat_completion(
                settings, payload["messages"], max_tokens=payload["max_tokens"],
                timeout_sec=payload["timeout"], raw_reply=payload["raw_reply"],
                limits=payload["limits"],
                **({"low_reasoning": True} if low_reasoning else {}))}
        except DirectChatRateLimit:
            result = {"error": "rate_limit"}
        except DirectChatTruncated:
            result = {"error": "truncated"}
        except DirectChatError as exc:
            if exc.reason not in WORKER_REPORTABLE_REASONS:
                return 1
            result = {"error": exc.reason}
        stdout.write(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode())
        stdout.flush()
        return 0
    except Exception:
        return 1


if __name__ == "__main__":
    raise SystemExit(_worker_main(sys.argv[1:], sys.stdin.buffer, sys.stdout.buffer, os.environ))
