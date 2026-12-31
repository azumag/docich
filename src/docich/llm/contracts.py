"""Small, typed contracts shared by the native LLM dispatcher.

The contracts deliberately contain no prompt persistence or provider-specific
credential fields. Prompts are carried in memory and provider adapters own
their short-lived transport details.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from .images import ImageAttachment


class LlmError(RuntimeError):
    """A deterministic input or dispatch-policy error."""


# Keep in sync with direct_http.GENERATION_LIMITS.max_tokens; direct_http is
# dependency-free by design, so the shared typed boundary carries the ceiling.
MAX_DIRECT_OUTPUT_TOKENS = 8192


@dataclass(frozen=True)
class AgentSpec:
    """One allowlisted provider/model entry from a fallback chain."""

    raw: str
    provider: str
    model: str | None = None

    @property
    def resolved_model(self) -> str:
        """Return the model identifier exposed to telemetry and the adapter."""

        if self.provider == "codex":
            return self.model or "amd-token-factory-deepseek-v4-flash"
        if self.provider == "opencode":
            return f"opencode/{self.model or ''}"
        if self.provider == "opencode-go":
            return f"opencode-go/{self.model or ''}"
        if self.provider == "openrouter":
            return f"openrouter/{self.model or ''}"
        if self.provider == "vercel":
            return f"vercel/{self.model or ''}"
        if self.provider == "amd":
            return f"amd-token-factory/{self.model or ''}"
        return self.raw


Validator = Callable[[str], bool]

KNOWN_FAILURE_DETAILS = frozenset({
    "direct_timeout",
    "direct_worker_timeout",
    "direct_transport_error",
    "direct_http_400",
    "direct_http_401",
    "direct_http_403",
    "direct_http_404",
    "direct_http_429",
    "direct_http_4xx",
    "direct_http_5xx",
    "direct_http_other",
    "direct_invalid_profile",
    "direct_invalid_request",
    "direct_invalid_response",
    "direct_worker_error",
    "direct_chat_failed",
    "validator_timeout",
    "validator_spawn_error",
    "validator_error",
    "validator_empty_candidate",
    "validator_provider_error_text",
    "validator_japanese_guard_empty",
    "validator_clean_empty",
    "validator_invalid_comment_talk",
    "validator_semantic_quality_rejected",
    "validator_radio_guard_empty",
    "validator_radio_provider_error_text",
    "validator_radio_parse_failed",
    "validator_radio_parse_missing_onair_marker",
    "validator_radio_parse_missing_summary_marker",
    "validator_radio_body_provider_error_text",
    "validator_radio_invalid_talk",
    "validator_rejected",
    "validator_exception",
})

VALIDATOR_FAILURE_DETAILS = frozenset(
    detail for detail in KNOWN_FAILURE_DETAILS if detail.startswith("validator_")
)


@dataclass(frozen=True)
class DispatchRequest:
    label: str
    prompt: str
    agents: tuple[AgentSpec, ...]
    timeout_sec: int | None = None
    validator: Validator | None = None
    images: tuple[ImageAttachment, ...] = field(default=(), repr=False)
    image_guard: Callable[[], bool] | None = field(default=None, repr=False, compare=False)
    # Explicit, opt-in shared budget for a Direct HTTP chain in a long generation
    # lane (RADIO / CORNER / IMPROVE); ``None`` keeps the lane default.
    direct_chain_budget_sec: float | None = None
    # Optional per-request Direct HTTP output ceiling. ``None`` keeps the
    # generation lane default; concise structured corners use this to prevent
    # an overlong reply from consuming the whole preflight wall-clock budget.
    max_tokens: int | None = None
    # Optional abort predicate consulted before each chain stage.  A switch
    # coordinator that has already cancelled or rolled back a generation can
    # stop the remaining (possibly paid) stages instead of letting the chain
    # run to completion and discarding the output afterwards.
    cancelled: Callable[[], bool] | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class ProviderResult:
    """Sanitized result from one provider attempt."""

    returncode: int
    output: str = ""
    failure_kind: str = ""
    detail: str = ""
    images_sent: int = 0


@dataclass(frozen=True)
class DispatchResult:
    """Final result of a fallback-chain dispatch."""

    returncode: int
    output: str = ""
    last_agent: str = ""
    failure_kind: str = ""
    attempted: int = 0
    skipped: int = 0
    detail: str = ""
    images_sent: int = 0

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and bool(self.output)
