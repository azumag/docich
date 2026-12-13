"""Canonical model-chain defaults owned by docich (Phase 4a).

This module is the single source of truth for the three shell-side agent
chains that ``src/docich/webui_resources/defaults.json`` mirrors for the
WebUI and that ``bin/docich-chain-defaults`` emits for shell consumers
(Phase 4b connects ``soviet_now``).  Edit chains here, then run
``python3 ops/build_webui_resources.py`` to sync ``defaults.json`` and
``manifest.json`` in the same commit.

Only these three keys are owned here.  ``AI_BACKOFF_SEC_ITEMS`` is
deliberately excluded: it is not a ``provider:model`` chain but a
space-separated list of ``model:seconds`` backoff pairs, so it cannot be
validated by ``parse_agents`` and does not belong to the chain-default
emission contract.  It stays only in ``defaults.json``.

The module imports only the standard library at top level so the launcher
stays cheap and side-effect free; ``parse_agents`` is imported lazily
inside :func:`validate_chain_defaults`.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections.abc import Mapping
from types import MappingProxyType

OWNED_KEYS = (
    "AI_COMMON_AGENTS",
    "MODEL_IMPROVE_LIST",
    "PEAK_HOURS_AGENT_PREFERENCE",
)

# Independent gate for sh output: a double-quoted ``${KEY:-value}`` expansion
# is only safe when the value contains no shell-significant characters.
# This deliberately does not reuse policy.SAFE_AGENT_RE (which also lacks
# the comma and allows a length cap for a different purpose).
_SH_SAFE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/\-,]*$")

_AI_COMMON_AGENTS = (
    "opencode:muse-spark-1.3-contributor-free",
    "opencode:muse-spark-1.2-contributor-free",
    "vercel:poolside/laguna-s-2.1-free",
    "vercel:inclusionai/ling-3.0-flash-fin",
    "vercel:zai/glm-5.3-flash",
    "vercel:xiaomi/mimo-v2.5",
    "vercel:alibaba/qwen3.8-flash",
    "vercel:xiaomi/mimo-v2.5-pro",
    "amd:DeepSeek-V4-Flash",
    "opencode-go:muse-spark-1.3-contributor",
    "opencode-go:muse-spark-1.2-contributor",
    "opencode-go:deepseek-v4.1-flash",
    "opencode-go:deepseek-v4-flash",
)

_MODEL_IMPROVE_LIST = (
    "opencode:muse-spark-1.3-contributor-free",
    "opencode:muse-spark-1.2-contributor-free",
    "opencode-go:muse-spark-1.3-contributor",
    "opencode-go:muse-spark-1.2-contributor",
    "opencode-go:deepseek-v4.1-flash",
    "opencode-go:deepseek-v4-flash",
)

_PEAK_HOURS_AGENT_PREFERENCE = (
    "opencode:muse-spark-1.3-contributor-free",
    "opencode:muse-spark-1.2-contributor-free",
    "vercel:poolside/laguna-s-2.1-free",
    "vercel:inclusionai/ling-3.0-flash-fin",
    "vercel:zai/glm-5.3-flash",
    "vercel:xiaomi/mimo-v2.5",
    "vercel:alibaba/qwen3.8-flash",
    "vercel:xiaomi/mimo-v2.5-pro",
    "amd:DeepSeek-V4-Flash",
    "opencode-go:muse-spark-1.3-contributor",
    "opencode-go:muse-spark-1.2-contributor",
)

_CHAINS = {
    "AI_COMMON_AGENTS": _AI_COMMON_AGENTS,
    "MODEL_IMPROVE_LIST": _MODEL_IMPROVE_LIST,
    "PEAK_HOURS_AGENT_PREFERENCE": _PEAK_HOURS_AGENT_PREFERENCE,
}

CHAIN_DEFAULTS: Mapping[str, str] = MappingProxyType(
    {key: ",".join(_CHAINS[key]) for key in OWNED_KEYS}
)


def chain_default(key: str) -> str:
    """Return the canonical default for an owned key (KeyError if not owned)."""

    return CHAIN_DEFAULTS[key]


def validate_chain_defaults(defaults: Mapping[str, str] = CHAIN_DEFAULTS) -> None:
    """Validate every owned chain; raise ValueError on any inconsistency.

    Checks, for each owned key: presence, non-empty elements, acceptance by
    ``parse_agents(value, {})``, parsed/split count agreement, no
    duplicates, exact ``",".join(raws) == value`` reconstruction, and the
    independent sh-safe regex (injection characters such as ``;``, ``$``,
    backticks, quotes, whitespace, or newlines are rejected).
    """

    from docich.llm.policy import parse_agents

    for key in OWNED_KEYS:
        try:
            value = defaults[key]
        except KeyError:
            raise ValueError(f"chain default missing: {key}") from None
        if not isinstance(value, str) or not value:
            raise ValueError(f"chain default invalid: {key}")
        if _SH_SAFE_RE.fullmatch(value) is None:
            raise ValueError(f"chain default invalid: {key}")
        raws = value.split(",")
        if any(not raw for raw in raws):
            raise ValueError(f"chain default invalid: {key}")
        if len(set(raws)) != len(raws):
            raise ValueError(f"chain default invalid: {key}")
        try:
            specs = parse_agents(value, {})
        except Exception as exc:
            raise ValueError(f"chain default invalid: {key}") from exc
        spec_raws = [spec.raw for spec in specs]
        if len(spec_raws) != len(raws):
            raise ValueError(f"chain default invalid: {key}")
        if ",".join(spec_raws) != value:
            raise ValueError(f"chain default invalid: {key}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="docich-chain-defaults")
    parser.add_argument("--format", choices=("sh", "json"), default="sh")
    args = parser.parse_args(argv)
    try:
        validate_chain_defaults()
    except Exception:
        sys.stderr.write("docich-chain-defaults: invalid chain defaults\n")
        return 1
    if args.format == "json":
        output = (
            json.dumps(
                {key: CHAIN_DEFAULTS[key] for key in OWNED_KEYS},
                separators=(",", ":"),
            )
            + "\n"
        )
    else:
        output = "".join(
            f'{key}="${{{key}:-{CHAIN_DEFAULTS[key]}}}"\n' for key in OWNED_KEYS
        )
    sys.stdout.write(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
