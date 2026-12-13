"""Loopback OpenAI-compatible adapter for the caption translation client.

Serves ``POST /v1/chat/completions`` on 127.0.0.1 and forwards the single user
prompt to one configured direct-chat upstream through the LLM dispatch layer.
``TranslationRuntimeClient`` in ``captions.py`` is unchanged; only the process
answering its loopback endpoint is replaced. Prompts and secrets are never
logged; failures are logged as a short kind only.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Mapping, Sequence

from .llm.contracts import AgentSpec, DispatchRequest
from .llm.policy import DIRECT_CHAT_PROVIDERS

LOGGER = logging.getLogger("docich.cc_translation_adapter")
LOOPBACK_HOST = "127.0.0.1"
DEFAULT_PORT = 4100
MAX_REQUEST_BYTES = 256 * 1024
MAX_PROMPT_CHARS = 64 * 1024
DEFAULT_TIMEOUT_SEC = 25.0
MAX_TIMEOUT_SEC = 45.0
CHAT_PATH = "/v1/chat/completions"
HEALTH_PATH = "/healthz"

# Adapter upstreams are exactly the bounded direct-chat providers.
ADAPTER_UPSTREAM_PROVIDERS = DIRECT_CHAT_PROVIDERS

# (prompt, timeout) -> (output, failure_kind); failure_kind is "" on success.
Translator = Callable[[str, float], tuple[str, str]]


def probe_health(port: int = DEFAULT_PORT, timeout: float = 1.0) -> dict:
    """Read-only loopback GET of ``/healthz``; never trusts a proxy.

    Returns ``{"state": "ok", "upstream": ...}`` or ``{"state": ...}`` with state
    in {"unreachable", "invalid"}. The body is reduced to the upstream name only.
    """

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    url = f"http://{LOOPBACK_HOST}:{port}{HEALTH_PATH}"
    try:
        with opener.open(url, timeout=timeout) as response:
            body = json.loads(response.read(4096).decode("utf-8"))
    except Exception:
        return {"state": "unreachable"}
    if not isinstance(body, dict) or body.get("status") != "ok" or not isinstance(
        body.get("upstream"), str
    ):
        return {"state": "invalid"}
    health = {"state": "ok", "upstream": body["upstream"]}
    failures = body.get("consecutive_failures")
    if isinstance(failures, int) and not isinstance(failures, bool) and failures >= 0:
        health["consecutive_failures"] = failures
    kind = body.get("last_failure_kind")
    if isinstance(kind, str) and kind:
        health["last_failure_kind"] = kind
    return health


def describe_health(health: dict) -> str:
    if health.get("state") == "ok":
        text = f"ok (upstream={health['upstream']})"
        failures = health.get("consecutive_failures")
        if isinstance(failures, int) and failures > 0:
            text += f"; consecutive_failures={failures}"
        kind = health.get("last_failure_kind")
        if isinstance(kind, str) and kind:
            text += f"; last_failure={kind}"
        return text
    return {"unreachable": "unreachable", "invalid": "invalid response"}[health["state"]]


def parse_upstream(raw: str) -> AgentSpec:
    """Accept only ``<adapter provider>:<model>`` as one adapter upstream."""

    provider, sep, model = raw.partition(":")
    if provider not in ADAPTER_UPSTREAM_PROVIDERS or not sep or not model.strip():
        raise ValueError("adapter upstream must be <provider>:<model>")
    return AgentSpec(raw=raw, provider=provider, model=model.strip())


def parse_upstreams(raw: str) -> tuple[AgentSpec, ...]:
    """Parse a comma-separated upstream fallback chain (first entry is primary)."""

    specs = tuple(parse_upstream(part.strip()) for part in raw.split(","))
    if not specs:
        raise ValueError("adapter upstream must be <provider>:<model>")
    return specs


def dispatch_translator(
    specs: Sequence[AgentSpec], env: Mapping[str, str]
) -> Translator:
    from .llm.providers import call_agent

    specs = tuple(specs)
    if not specs:
        raise ValueError("at least one adapter upstream is required")
    snapshot = dict(env)

    def translate(prompt: str, timeout: float) -> tuple[str, str]:
        # Dedicated label: _direct_chat admits CC_TRANSLATION explicitly. It is
        # not a COMMENT/RADIO lane and never reaches validate_label or dispatch().
        # Upstreams share one deadline so fallback cannot overrun the client
        # timeout; the first success wins and the last failure kind is reported.
        deadline = time.monotonic() + max(float(timeout), 0.1)
        last_kind = "provider_failed"
        for spec in specs:
            remaining = deadline - time.monotonic()
            if remaining <= 0.1:
                break
            request = DispatchRequest(label="CC_TRANSLATION", prompt=prompt, agents=(spec,))
            result = call_agent(spec, request, timeout=remaining, env=snapshot)
            if result.returncode == 0:
                return result.output, ""
            last_kind = result.failure_kind or "provider_failed"
        return "", last_kind

    return translate


def _make_handler(
    translate: Translator,
    timeout: float,
    upstream: str,
    state: dict | None = None,
) -> type[BaseHTTPRequestHandler]:
    if state is None:
        state = {"consecutive_failures": 0, "last_failure_kind": ""}
    state_lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        server_version = "docich-cc-adapter"
        sys_version = ""

        def do_GET(self) -> None:  # noqa: N802 - http.server API
            if self.path != HEALTH_PATH:
                self._send_error(404, "not_found")
                return
            # Only the configured upstream name and failure counters are
            # exposed; never the key or prompt.
            with state_lock:
                counters = {
                    "consecutive_failures": state["consecutive_failures"],
                    "last_failure_kind": state["last_failure_kind"],
                }
            self._send_json(200, {"status": "ok", "upstream": upstream, **counters})

        def do_POST(self) -> None:  # noqa: N802 - http.server API
            if self.path != CHAT_PATH:
                self._send_error(404, "not_found")
                return
            prompt = self._read_prompt()
            if prompt is None:
                return
            output, kind = translate(prompt, timeout)
            if kind:
                with state_lock:
                    state["consecutive_failures"] += 1
                    state["last_failure_kind"] = kind
                LOGGER.warning("[CC_TRANSLATION_ADAPTER] failed kind=%s status=502", kind)
                self._send_error(502, kind)
                return
            with state_lock:
                state["consecutive_failures"] = 0
                state["last_failure_kind"] = ""
            self._send_json(
                200, {"choices": [{"message": {"role": "assistant", "content": output}}]}
            )

        def _read_prompt(self) -> str | None:
            raw_length = self.headers.get("Content-Length", "")
            if not raw_length.isdigit() or int(raw_length) > MAX_REQUEST_BYTES:
                self._send_error(400, "invalid_request")
                return None
            try:
                body = json.loads(self.rfile.read(int(raw_length)).decode("utf-8"))
                messages = body["messages"]
                if (
                    not isinstance(messages, list)
                    or len(messages) != 1
                    or not isinstance(messages[0], dict)
                    or messages[0].get("role") != "user"
                    or not isinstance(messages[0].get("content"), str)
                    or len(messages[0]["content"]) > MAX_PROMPT_CHARS
                ):
                    raise ValueError("unsupported messages")
            except (ValueError, KeyError, TypeError):
                self._send_error(400, "invalid_request")
                return None
            return messages[0]["content"]

        def _send_error(self, status: int, kind: str) -> None:
            self._send_json(status, {"error": {"type": kind}})

        def _send_json(self, status: int, payload: dict) -> None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

    return Handler


def make_server(
    translate: Translator,
    *,
    port: int = DEFAULT_PORT,
    timeout: float = DEFAULT_TIMEOUT_SEC,
    upstream: str = "",
    state: dict | None = None,
) -> ThreadingHTTPServer:
    if not 0.1 <= timeout <= MAX_TIMEOUT_SEC:
        raise ValueError("adapter timeout must be between 0.1 and 45 seconds")
    handler = _make_handler(translate, timeout, upstream, state)
    return ThreadingHTTPServer((LOOPBACK_HOST, port), handler)


def check_sarashina_startup(env: Mapping[str, str]) -> None:
    """Fail before listening: valid pinned endpoint and a present API key (value never logged)."""
    from .llm.direct_http import read_secret, sarashina_pin
    sarashina_pin(env)
    if not read_secret(env, "SARASHINA_RELAY_TOKEN"):
        raise ValueError("sarashina API key is required")


def check_amd_startup(env: Mapping[str, str]) -> None:
    """Same fail-before-listening contract for the pinned AMD endpoint."""
    from .llm.direct_http import amd_pin, read_secret
    amd_pin(env)
    if not read_secret(env, "AMD_API_KEY"):
        raise ValueError("amd API key is required")


def main(env: Mapping[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    specs = parse_upstreams(env.get("DOCICH_CC_ADAPTER_UPSTREAM", ""))
    if any(spec.provider == "sarashina-api" for spec in specs):
        check_sarashina_startup(env)
    if any(spec.provider == "amd-api" for spec in specs):
        check_amd_startup(env)
    try:
        port = int(env.get("DOCICH_CC_ADAPTER_PORT", str(DEFAULT_PORT)))
        timeout = float(env.get("DOCICH_CC_ADAPTER_TIMEOUT_SEC", str(DEFAULT_TIMEOUT_SEC)))
    except ValueError as exc:
        raise ValueError("adapter port and timeout must be numeric") from exc
    if not 1 <= port <= 65535:
        raise ValueError("adapter port must be between 1 and 65535")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    server = make_server(
        dispatch_translator(specs, env),
        port=port,
        timeout=timeout,
        upstream=",".join(spec.raw for spec in specs),
    )
    LOGGER.info("[CC_TRANSLATION_ADAPTER] listening on %s:%s", LOOPBACK_HOST, port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
