"""Shared fail-closed configuration for the AI civilization observer corner."""
from __future__ import annotations

from pathlib import Path
import tomllib

MAX_CONFIG_BYTES = 1024 * 1024


class AiCivObserverConfigError(ValueError):
    """Invalid or absent reviewed AI-civilization observer configuration."""


def load_ai_civ_observer_config(g) -> dict:
    path = getattr(g, "config_path", None)
    if path is None or not Path(path).is_file():
        raise AiCivObserverConfigError("ai-civilization observer is not configured")
    try:
        raw = Path(path).read_bytes()
    except OSError:
        raise AiCivObserverConfigError("ai-civilization observer is not configured") from None
    if len(raw) > MAX_CONFIG_BYTES:
        raise AiCivObserverConfigError("ai-civilization observer is not configured")
    try:
        doc = tomllib.loads(raw.decode("utf-8"))
        section = doc.get("ai_civ_observer_corner", {})
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        raise AiCivObserverConfigError("ai-civilization observer is not configured") from None
    if not isinstance(section, dict) or type(section.get("enabled")) is not bool:
        raise AiCivObserverConfigError("ai-civilization observer is not configured")
    base_url = section.get("base_url")
    if not isinstance(base_url, str) or not base_url.strip():
        raise AiCivObserverConfigError("ai-civilization observer base URL is not configured")
    region_id = section.get("region_id", "")
    if region_id is not None and not isinstance(region_id, str):
        raise AiCivObserverConfigError("ai-civilization observer region is invalid")
    narration_agents = section.get("narration_agents", "")
    if not isinstance(narration_agents, str):
        raise AiCivObserverConfigError("ai-civilization observer narration agents are invalid")
    from .llm.policy import resolve_toml_chain

    try:
        # "@name" refers to [llm.chains]; an unknown preset fails closed.
        narration_agents = resolve_toml_chain(doc, narration_agents)
    except ValueError:
        raise AiCivObserverConfigError("ai-civilization observer narration agents are invalid") from None
    try:
        from .ai_civ_observer_client import validate_base_url, validate_region_id

        validate_base_url(base_url)
        validate_region_id(region_id)
    except ValueError:
        raise AiCivObserverConfigError("ai-civilization observer endpoint config is invalid") from None
    return {**section, "narration_agents": narration_agents}


def ai_civ_observer_enabled(g) -> bool:
    try:
        return load_ai_civ_observer_config(g)["enabled"] is True
    except AiCivObserverConfigError:
        return False
