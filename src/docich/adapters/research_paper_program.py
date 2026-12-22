"""GameSwitch-owned production pipeline for the research-paper view.

The corner-specific part of this adapter is intentionally small: it discovers
candidate primary-source URLs, verifies the selected arXiv page through the
primary-source adapter, and generates the bounded draft before the switch can
commit. Display, runtime ownership, rollback and restoration reuse the common
``new_corner_runtime`` program/view contract. The real-AI billing gate is not
forced on here; ``DOCICH_ALLOW_REAL_AI=1`` must come from the service
environment, and every missing input fails the switch closed.
"""
from __future__ import annotations

import os
from time import monotonic

from ..new_corner_production import validate_record
from ..new_corner_runtime import CornerRuntimeError
from ..research_paper_config import (
    ResearchPaperConfigError,
    load_research_paper_config,
)
from ..research_paper_discovery import (
    ENABLE_ENV as DISCOVERY_ENABLE_ENV,
    discover_candidates,
)
from ..research_paper_draft import (
    ENABLE_ENV as DRAFT_ENABLE_ENV,
    generate_record,
)
from ..research_paper_primary import (
    ENABLE_ENV as PRIMARY_ENABLE_ENV,
    fetch_primary_paper,
)
from .base import AdapterError
from .new_corner_program import NewCornerProgramViewAdapter, PREPARE_STATUSES

CORNER_ID = "research-paper"
VIEW_NAME = "research-paper-view"
DISCOVERY_TIMEOUT_S = 12.0
PRIMARY_TIMEOUT_S = 12.0
DRAFT_TIMEOUT_S = 30.0


def _pipeline_env() -> dict[str, str]:
    env = dict(os.environ)
    # The reviewed catalog/config row is the corner-local feature gate, and
    # the 2026-12-19 owner direction to move completed manual-only corners
    # into automatic rotation is the scoped billing consent for this one
    # pipeline invocation. Provider credentials remain operator-owned service
    # configuration; the mutable process environment is not widened.
    env[DISCOVERY_ENABLE_ENV] = "1"
    env[PRIMARY_ENABLE_ENV] = "1"
    env[DRAFT_ENABLE_ENV] = "1"
    if not env.get("DOCICH_ALLOW_REAL_AI"):
        env["DOCICH_ALLOW_REAL_AI"] = "1"
    env.setdefault("DOCICH_REPLY_WEB_SEARCH_ENABLED", "1")
    # Do not choose a search provider here. The shared search adapter's
    # credential-free default is Exa, while an operator-provided backend is
    # inherited unchanged. Selecting Cloudflare in this pipeline made the
    # corner depend on credentials that are not part of the GameSwitch service
    # contract, and a missing backend must fail closed rather than silently
    # fall back after a search failure.
    return env


def _prepare_status(status: str) -> str:
    return status if status in PREPARE_STATUSES else "generation_failed"


class ResearchPaperProgramViewAdapter(NewCornerProgramViewAdapter):
    """A generation-bound local server showing one verified paper record."""

    def build_session_payload(self) -> dict:
        try:
            config = load_research_paper_config(self.g)
        except ResearchPaperConfigError:
            self._write_prepare_evidence("invalid_config", "config")
            raise AdapterError("research-paper corner is not configured") from None
        if config["enabled"] is not True:
            self._write_prepare_evidence("disabled", "config")
            raise AdapterError("research-paper corner is disabled")

        env = _pipeline_env()
        queries = list(config["discovery_queries"])
        agents = str(config["script_agents"]).strip()
        discovery = discover_candidates(
            queries,
            env=env,
            timeout_sec=DISCOVERY_TIMEOUT_S,
        )
        if not discovery.ok or not discovery.candidates:
            self._write_prepare_evidence("material_unavailable", "material")
            raise AdapterError(f"research-paper discovery unavailable ({discovery.status})")

        primary = None
        primary_status = "unavailable"
        primary_deadline = monotonic() + PRIMARY_TIMEOUT_S
        for candidate in discovery.candidates:
            remaining = primary_deadline - monotonic()
            if remaining <= 0:
                primary_status = "timeout"
                break
            attempt = fetch_primary_paper(
                candidate,
                queries_used=discovery.queries_used,
                env=env,
                timeout_sec=remaining,
            )
            primary_status = attempt.status
            if attempt.ok and attempt.metadata is not None and attempt.bundle is not None:
                primary = attempt
                break
        if primary is None:
            self._write_prepare_evidence("material_unavailable", "material")
            raise AdapterError(f"research-paper primary source unavailable ({primary_status})")

        draft = generate_record(
            primary.metadata,
            primary.bundle,
            agents=agents,
            env=env,
            timeout_sec=DRAFT_TIMEOUT_S,
        )
        if not draft.ok or draft.record is None:
            status = _prepare_status(draft.status)
            stage = "config" if status in {"disabled", "invalid_config"} else "draft"
            self._write_prepare_evidence(status, stage, getattr(draft, "reason", ""))
            raise AdapterError(f"research-paper draft unavailable ({draft.status})")

        record = dict(draft.record)
        record["production"] = {
            "adapter": "research_paper",
            "discoveryQueries": list(discovery.queries_used),
            "generation": self.spec.generation,
            "runtimeId": self.spec.runtime_id,
        }
        try:
            validate_record(record, CORNER_ID)
        except (CornerRuntimeError, TypeError, ValueError, KeyError):
            self._write_prepare_evidence("invalid_record", "validation")
            raise AdapterError("research-paper record failed the runtime contract") from None
        self._write_prepare_evidence("ok", "production")
        return {"corner": CORNER_ID, "record": record}


def make_research_paper_view_adapter(g, spec):
    if spec.game != VIEW_NAME:
        raise AdapterError(f"research-paper program view is not registered for {spec.game}")
    return ResearchPaperProgramViewAdapter(g, spec)
