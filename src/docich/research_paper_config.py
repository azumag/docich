"""Shared fail-closed configuration for the research-paper corner."""
from __future__ import annotations

from pathlib import Path
import tomllib

MAX_CONFIG_BYTES = 1024 * 1024


class ResearchPaperConfigError(ValueError):
    """Invalid or absent reviewed research-paper configuration."""


def load_research_paper_config(g) -> dict:
    path = getattr(g, "config_path", None)
    if path is None or not Path(path).is_file():
        raise ResearchPaperConfigError("research-paper corner is not configured")
    try:
        raw = Path(path).read_bytes()
    except OSError:
        raise ResearchPaperConfigError("research-paper corner is not configured") from None
    if len(raw) > MAX_CONFIG_BYTES:
        raise ResearchPaperConfigError("research-paper corner is not configured")
    try:
        section = tomllib.loads(raw.decode("utf-8")).get("research_paper_corner", {})
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        raise ResearchPaperConfigError("research-paper corner is not configured") from None
    if not isinstance(section, dict) or type(section.get("enabled")) is not bool:
        raise ResearchPaperConfigError("research-paper corner is not configured")
    agents = section.get("script_agents")
    if not isinstance(agents, str) or not agents.strip():
        raise ResearchPaperConfigError("research-paper script agents are not configured")
    queries = section.get("discovery_queries")
    if (not isinstance(queries, list) or not 1 <= len(queries) <= 3
            or not all(isinstance(query, str) and query.strip() for query in queries)):
        raise ResearchPaperConfigError("research-paper discovery queries are not configured")
    return section


def research_paper_enabled(g) -> bool:
    try:
        return load_research_paper_config(g)["enabled"] is True
    except ResearchPaperConfigError:
        return False
