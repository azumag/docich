"""Input and timeout policy for the native provider chain."""

from __future__ import annotations

import re
import os
from collections.abc import Mapping

from .contracts import AgentSpec, LlmError


SAFE_LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
SAFE_AGENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$")
SUPPORTED_PROVIDERS = {
    "amd",
    "amd-api",
    "codex",
    "openrouter",
    "openrouter-api",
    "sarashina-api",
    "vercel-api",
    "cloudflare-api",
    "opencode-go-api",
    "opencode",
    "opencode-go",
    "vercel",
}
DIRECT_CHAT_PROVIDERS = frozenset({
    "amd-api", "openrouter-api", "vercel-api", "cloudflare-api", "sarashina-api",
    "opencode-go-api",
})
# (label prefix, generation queue lane, env switch: anything but "1" splits the
# lane back into one queue per label).
LABEL_LANES = (
    ("COMMENT", "comment", "AI_COMMENT_LANE_LOCK"),
    ("RADIO", "radio", "AI_RADIO_LANE_LOCK"),
    ("CORNER", "corner", "AI_CORNER_LANE_LOCK"),
    ("IMPROVE", "improve", "AI_IMPROVE_LANE_LOCK"),
    ("RESEARCH", "research", "AI_RESEARCH_LANE_LOCK"),
)
# Label prefixes whose normal generation may use the bounded direct chat API.
# RESEARCH substrings stay CLI-only regardless of prefix. RADIO prepass is
# part of the ADR 0008 Direct HTTP migration; other PREPASS lanes stay CLI-only.
DIRECT_LABEL_PREFIXES = ("COMMENT", "RADIO", "CORNER", "IMPROVE")
_DIRECT_FORBIDDEN_WORDS = ("RESEARCH",)
# Lanes that share the RADIO timeout / queue-wait / 429-backoff defaults.
RADIO_LIKE_PREFIXES = ("RADIO", "CORNER", "IMPROVE")
RETIRED_PROVIDER_RE = re.compile(r"(^|[:/])minimax([:/-]|$)", re.IGNORECASE)
MAX_PROMPT_BYTES = 1024 * 1024


def validate_label(label: str) -> str:
    label = str(label or "").strip()
    if not SAFE_LABEL_RE.fullmatch(label):
        raise LlmError("label は英数字・._:- の安全な識別子に限定されます")
    if label_lane(label) is None:
        prefixes = " / ".join(prefix for prefix, _, _ in LABEL_LANES)
        raise LlmError(f"label は {prefixes} のいずれかで始める必要があります")
    return label


def label_lane(label: str) -> str | None:
    """Return the generation queue lane for a label, or None if it has none."""

    for prefix, lane, _ in LABEL_LANES:
        if label.startswith(prefix):
            return lane
    return None


def direct_label_allowed(label: str) -> bool:
    """Whether a label may use the bounded direct chat API.

    Single source of truth shared by dispatch and providers. Labels containing
    RESEARCH stays CLI-only whatever its prefix (the RESEARCH lane is
    deliberately not direct-API capable). PREPASS is admitted only for RADIO,
    where ADR 0008 makes the research memo part of the Direct HTTP migration.
    """

    label = str(label or "")
    upper = label.upper()
    if not label.startswith(DIRECT_LABEL_PREFIXES):
        return False
    if any(word in upper for word in _DIRECT_FORBIDDEN_WORDS):
        return False
    return "PREPASS" not in upper or upper.startswith("RADIO:")


def _parse_one(raw: str) -> AgentSpec:
    if not SAFE_AGENT_RE.fullmatch(raw):
        raise LlmError("agents に安全でない識別子が含まれています")
    if RETIRED_PROVIDER_RE.search(raw) or raw.lower().startswith("minimax"):
        raise LlmError("退役済みのMiniMax providerは使用できません")
    if raw.split(":", 1)[0].lower() == "local":
        raise LlmError("local providerは廃止されました")
    if ":" not in raw:
        if raw != "codex":
            raise LlmError("agent は provider:model 形式で指定してください")
        return AgentSpec(raw=raw, provider=raw)
    provider, model = raw.split(":", 1)
    if provider not in SUPPORTED_PROVIDERS or not model:
        raise LlmError("未許可または空のprovider/modelです")
    return AgentSpec(raw=raw, provider=provider, model=model)


def parse_agents(raw: str, env: dict[str, str] | None = None) -> tuple[AgentSpec, ...]:
    """Parse the ordered chain without resolving credentials or calling a provider."""

    effective_env = os.environ if env is None else env
    if not isinstance(raw, str) or not raw.strip():
        raise LlmError("agents は空にできません")
    parts = [part.strip() for part in raw.split(",")]
    if any(not part for part in parts):
        raise LlmError("agents に空の要素があります")
    specs = []
    for part in parts:
        spec = _parse_one(part)
        if spec.provider == "codex":
            raise LlmError("COMMENT/RADIOではCodex providerを使用できません")
        # Bare legacy names resolve to the same operator-selected defaults as
        # the shell dispatcher.  Environment values are still constrained to
        # the same safe model alphabet before they become argv/telemetry.
        if spec.provider == "codex" and spec.model is None:
            model = str(effective_env.get("CODEX_MODEL", "") or "").strip()
            if model:
                if not SAFE_AGENT_RE.fullmatch(model):
                    raise LlmError("CODEX_MODEL は安全なモデル識別子に限定されます")
                spec = AgentSpec(raw=spec.raw, provider=spec.provider, model=model)
        specs.append(spec)
    specs = tuple(specs)
    if not specs:
        raise LlmError("agents は空にできません")
    if (any(spec.provider in DIRECT_CHAT_PROVIDERS for spec in specs)
            and any(spec.provider not in DIRECT_CHAT_PROVIDERS for spec in specs)):
        raise LlmError("direct chat のfallbackは明示したbounded direct APIだけに限定されます")
    return specs


def _positive_int(env: dict[str, str], name: str, default: int) -> int:
    raw = env.get(name)
    if raw is None or not str(raw).isdigit() or int(raw) < 1:
        return default
    return int(raw)


def provider_timeout(
    label: str,
    spec: AgentSpec,
    override: int | None,
    env: dict[str, str],
) -> int:
    """Resolve the COMMENT / RADIO-like (RADIO, CORNER, IMPROVE) timeout defaults deterministically."""

    if override is not None:
        if type(override) is not int or override < 1:
            raise LlmError("timeout は1以上の整数である必要があります")
        return override
    if label.startswith("COMMENT"):
        return _positive_int(env, "COMMENT_CODEX_TIMEOUT", 90)
    if label.startswith(RADIO_LIKE_PREFIXES):
        return _positive_int(env, "RADIO_CODEX_TIMEOUT", 240)
    if spec.provider == "vercel":
        return _positive_int(env, "VERCEL_OPENCODE_TIMEOUT", 45)
    return _positive_int(env, "CODEX_TIMEOUT", 300)


def queue_max_wait(label: str, env: dict[str, str]) -> int:
    """Return the queue wait cap; zero retains the legacy unbounded default."""

    name = "AI_GENERATION_QUEUE_MAX_WAIT_SEC"
    if name in env:
        raw = env[name]
        return int(raw) if str(raw).isdigit() and int(raw) >= 0 else 0
    if label.startswith(RADIO_LIKE_PREFIXES):
        raw = env.get("AI_RADIO_QUEUE_MAX_WAIT_SEC", "300")
        return int(raw) if str(raw).isdigit() and int(raw) >= 0 else 300
    return 0


def opencode_max_wait(env: dict[str, str]) -> int:
    raw = env.get("OPENCODE_RUN_LOCK_MAX_WAIT_SEC", "0")
    return int(raw) if str(raw).isdigit() and int(raw) >= 0 else 0


def allow_vercel(spec: AgentSpec, env: dict[str, str]) -> bool:
    """Honor the existing emergency disable switch without exposing its value."""

    return spec.provider != "vercel" or bool(env.get("VERCEL_FREE_AGENTS", "").strip())


_CHAIN_PRESET_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def resolve_toml_chain(doc: Mapping[str, object], raw: object) -> str:
    """Resolve a TOML chain value against the document's ``[llm.chains]`` presets.

    Empty (or not a string) stays "" (LLM off). A value not starting with "@"
    is a literal chain and is returned stripped. "@name" must name a non-empty
    string in ``[llm.chains]`` that is not itself a reference; anything else
    raises ValueError so callers fail closed. An unresolved "@..." is also
    rejected later by SAFE_AGENT_RE.
    """
    if not isinstance(raw, str) or not raw.strip():
        return ""
    value = raw.strip()
    if not value.startswith("@"):
        return value
    name = value[1:]
    llm = doc.get("llm") if isinstance(doc, Mapping) else None
    chains = llm.get("chains") if isinstance(llm, Mapping) else None
    chain = chains.get(name) if isinstance(chains, Mapping) and _CHAIN_PRESET_RE.fullmatch(name) else None
    if not isinstance(chain, str) or not chain.strip() or chain.strip().startswith("@"):
        raise ValueError("unknown or invalid llm chain preset")
    return chain.strip()


def direct_chain(raw: str, env: Mapping[str, str], *, max_agents: int) -> str:
    """Parse an explicit direct-API-only chain; ValueError("invalid_config") otherwise."""

    from .direct_http import DIRECT_CHAT_MODELS

    try:
        specs = parse_agents(raw, dict(env))
    except LlmError as exc:
        raise ValueError("invalid_config") from exc
    if not 1 <= len(specs) <= max_agents:
        raise ValueError("invalid_config")
    for spec in specs:
        if spec.provider not in DIRECT_CHAT_PROVIDERS:
            raise ValueError("invalid_config")
        profile = spec.provider.removesuffix("-api")
        model = (
            "@" + spec.model
            if profile == "cloudflare" and spec.model.startswith("cf/")
            else spec.model
        )
        if model not in DIRECT_CHAT_MODELS.get(profile, ()):
            raise ValueError("invalid_config")
    return ",".join(spec.raw for spec in specs)
