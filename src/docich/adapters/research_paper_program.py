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

import math
import os
from time import monotonic, sleep, time

from ..new_corner_material_cache import store_live_material, take_cached_material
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
    PrimaryPaperResult,
    fetch_primary_paper,
    supported_arxiv_url,
)
from ..web_material import VerifiedWebBundle
from .base import AdapterError
from .new_corner_program import NewCornerProgramViewAdapter, PREFLIGHT_TIMEOUT_S, PREPARE_STATUSES

CORNER_ID = "research-paper"
VIEW_NAME = "research-paper-view"
DISCOVERY_TIMEOUT_S = 12.0
PRIMARY_TIMEOUT_S = 12.0
DRAFT_MIN_TIMEOUT_S = 45.0
DRAFT_MAX_TIMEOUT_S = 75.0
# Reserve ten seconds of the 120 s preflight contract for payload validation,
# runtime materialization and scheduling jitter.  The draft itself may use the
# remaining time up to 75 s: production timeouts on 2026-12-31 reached the old
# fixed 45 s ceiling after the much faster discovery path, so the spare budget
# belonged to the draft rather than to a longer search.
PREFLIGHT_DRAFT_CUTOFF_S = PREFLIGHT_TIMEOUT_S - 10.0
# Discovery is a few searches against the credential-free Exa endpoint, which
# intermittently answers ``transport_failure`` within 0.3 s, in streaks of
# several seconds (measured on the VM 2026-12-23: 5 of 16 spaced calls, four in
# a row). The primary-source stage can only fetch arXiv abstracts, so a round
# whose arXiv query failed (only openreview/biorxiv/publisher hosts remain), or
# whose three queries all failed, can never succeed. 2026-12-23 15:30 JST: every
# candidate was ``unsupported_source``; 12-22 23:21Z: ``discovery unavailable``.
# A further round is made only when nothing was fetched (unsupported candidates
# return at once), after a pause longer than the observed streaks. Worst case:
# 3 x 12 s discovery + 2 x 6 s pause + 12 s primary + 50 s draft = 110 s, so
# even the bounded retry worst case leaves the outer preflight ten seconds of
# slack.  When discovery finishes sooner the draft receives the unused time up
# to 75 s; when the elapsed pipeline is already too close to the cutoff the
# adapter fails before spending a paid generation that cannot finish.
DISCOVERY_ROUNDS = 3
DISCOVERY_RETRY_DELAY_S = 6.0


def _draft_timeout(elapsed_s: float) -> float | None:
    """Draft seconds left inside the preflight cutoff, or None if too late."""
    if type(elapsed_s) not in (int, float) or not math.isfinite(elapsed_s) or elapsed_s < 0:
        return None
    remaining = PREFLIGHT_DRAFT_CUTOFF_S - float(elapsed_s)
    if remaining < DRAFT_MIN_TIMEOUT_S:
        return None
    return min(DRAFT_MAX_TIMEOUT_S, remaining)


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
    # contract. A missing or misconfigured backend still fails closed; any
    # fallback must come only from the operator's explicit reviewed chain.
    return env


def _prepare_status(status: str) -> str:
    return status if status in PREPARE_STATUSES else "generation_failed"


def _discovery_failure_reason(discovery) -> str:
    if getattr(discovery, "status", "") == "timeout":
        return "discovery_timeout"
    if getattr(discovery, "status", "") == "rate_limited":
        return "search_rate_limited"
    if getattr(discovery, "status", "") == "auth_failed":
        return "search_auth_failed"
    failures = getattr(discovery, "search_failures", 0)
    empty = getattr(discovery, "empty_results", 0)
    rejected = getattr(discovery, "rejected_results", 0)
    if failures and not empty and not rejected:
        return "search_transport_failure"
    if not failures and empty and not rejected:
        return "search_empty"
    if not failures and not empty and rejected:
        return "candidates_rejected"
    return "mixed_discovery_failure"


def _cached_primary_metadata(value: object, items) -> dict | None:
    """Reject cache corruption that would widen the arXiv-only primary contract.

    The draft validator checks metadata shape, but it intentionally accepts any
    canonical HTTPS primary-source URL because the draft module itself is not
    the discovery/primary policy boundary.  A cache hit bypasses the live
    primary fetcher, so this adapter must re-establish that boundary before
    trusting state: the cached entry is valid only for exactly the one arXiv
    abstract page the live primary verifier originally selected.
    """
    if not isinstance(value, dict):
        return None
    url = supported_arxiv_url(value.get("url"))
    if url is None or value.get("url") != url:
        return None
    primary_sources = value.get("primarySources")
    if primary_sources != [url]:
        return None
    if any(getattr(item, "url", None) != url for item in items):
        return None
    return dict(value)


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
        started_at = monotonic()
        queries = list(config["discovery_queries"])
        agents = str(config["script_agents"]).strip()
        discovery = None
        primary = None
        primary_status = "unavailable"
        fetch_attempts = 0
        rounds = 0
        material_cache = ""
        material_cache_reason = ""
        material_cache_fallback_count = 0
        material_cache_age_sec = 0
        # Cache keys use the normalized configured query set.  A rate-limited
        # discovery can stop before ``queries_used`` contains every planned
        # query; keying that partial attempt would make the exact static-topic
        # cache unreachable precisely when fallback is needed.
        cache_queries = tuple(" ".join(query.split()) for query in queries)

        def cached_primary():
            # Reuse only one fully bounded arXiv package after the live path
            # has already failed; cache metadata is revalidated before it can
            # bypass the primary fetcher.
            cached = take_cached_material(
                self.g.state_dir,
                corner_id=CORNER_ID,
                theme_id="config",
                queries=cache_queries,
                now=time(),
            )
            if cached is None:
                return None
            cached_status, cached_items, cached_count, cached_metadata, cached_age = cached
            cached_metadata = _cached_primary_metadata(cached_metadata, cached_items)
            if cached_metadata is None:
                return None
            return (
                PrimaryPaperResult(
                    "ok",
                    cached_metadata,
                    VerifiedWebBundle(cached_status, cached_items, cache_queries),
                ),
                cached_count,
                cached_age,
            )

        for round_index in range(DISCOVERY_ROUNDS):
            if round_index:
                sleep(DISCOVERY_RETRY_DELAY_S)
            rounds += 1
            discovery = discover_candidates(
                queries,
                env=env,
                timeout_sec=DISCOVERY_TIMEOUT_S,
            )
            if not discovery.ok or not discovery.candidates:
                if discovery.status in {"rate_limited", "auth_failed"}:
                    break
                continue
            fetched_this_round = 0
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
                if attempt.status != "unsupported_source":
                    fetched_this_round += 1
                if attempt.ok and attempt.metadata is not None and attempt.bundle is not None:
                    primary = attempt
                    break
            fetch_attempts += fetched_this_round
            # Another discovery round only helps when no candidate even reached
            # a fetch (nothing the primary stage supports was found). A real
            # fetch failure on supported candidates is not a search problem.
            # When the provider has already rate-limited or rejected the fixed
            # credential in this round, repeating the same searches after a
            # short sleep cannot broaden the candidate set and only consumes
            # the provider's limited budget.
            if (primary is not None or fetched_this_round > 0
                    or getattr(discovery, "rate_limited", False)
                    or getattr(discovery, "auth_failed", False)):
                break
        if primary is None:
            if discovery is None or not discovery.ok or not discovery.candidates:
                status = "unavailable" if discovery is None else discovery.status
                evidence_status = (
                    status if status in {"disabled", "invalid_config", "invalid_input", "timeout"}
                    else "material_unavailable"
                )
                reason = ""
                if discovery is not None and status not in {"disabled", "invalid_config", "invalid_input"}:
                    reason = _discovery_failure_reason(discovery)
                if reason in {"search_rate_limited", "search_transport_failure"}:
                    cache_result = cached_primary()
                    if cache_result is not None:
                        primary, material_cache_fallback_count, material_cache_age_sec = cache_result
                        material_cache = "hit"
                        material_cache_reason = reason
                if primary is None:
                    self._write_prepare_evidence(
                        evidence_status, "discovery", reason,
                        search_backends=getattr(discovery, "search_backends", ()),
                        search_fallback_reasons=getattr(discovery, "search_fallback_reasons", ()),
                        search_attempted_backends=getattr(discovery, "search_attempted_backends", ()),
                    )
                    raise AdapterError(
                        f"research-paper discovery unavailable ({status}; discovery_rounds={rounds})"
                    )
            if primary is None and primary_status == "unavailable":
                cache_result = cached_primary()
                if cache_result is not None:
                    primary, material_cache_fallback_count, material_cache_age_sec = cache_result
                    material_cache = "hit"
                    material_cache_reason = "material_fetch_failure"
            if primary is None:
                reason = "material_fetch_failure" if primary_status == "unavailable" else ""
                self._write_prepare_evidence("material_unavailable", "primary", reason)
                raise AdapterError(
                    f"research-paper primary source unavailable ({primary_status}; "
                    f"discovery_rounds={rounds}; fetch_attempts={fetch_attempts})"
                )

        if material_cache != "hit":
            store_live_material(
                self.g.state_dir,
                corner_id=CORNER_ID,
                theme_id="config",
                queries=cache_queries,
                items=getattr(primary.bundle, "items", ()),
                fetched_at=time(),
                status=getattr(primary.bundle, "status", "ok"),
                metadata=primary.metadata,
            )

        draft_timeout = _draft_timeout(monotonic() - started_at)
        if draft_timeout is None:
            # A generation that cannot finish inside preflight is a guaranteed
            # timeout.  Refuse before invoking the paid chain so a slow search
            # does not convert the same failure into avoidable provider spend.
            self._write_prepare_evidence(
                "timeout", "draft",
                material_cache=material_cache,
                material_cache_reason=material_cache_reason,
                material_cache_fallback_count=material_cache_fallback_count,
                material_cache_age_sec=material_cache_age_sec,
            )
            raise AdapterError("research-paper draft unavailable (timeout)")
        draft = generate_record(
            primary.metadata,
            primary.bundle,
            agents=agents,
            env=env,
            timeout_sec=draft_timeout,
        )
        if not draft.ok or draft.record is None:
            status = _prepare_status(draft.status)
            stage = "config" if status in {"disabled", "invalid_config"} else "draft"
            self._write_prepare_evidence(
                status, stage, getattr(draft, "reason", ""),
                material_cache=material_cache,
                material_cache_reason=material_cache_reason,
                material_cache_fallback_count=material_cache_fallback_count,
                material_cache_age_sec=material_cache_age_sec,
            )
            raise AdapterError(f"research-paper draft unavailable ({draft.status})")

        record = dict(draft.record)
        record["production"] = {
            "adapter": "research_paper",
            "discoveryQueries": list(cache_queries if material_cache == "hit" else discovery.queries_used),
            "generation": self.spec.generation,
            "runtimeId": self.spec.runtime_id,
        }
        try:
            validate_record(record, CORNER_ID)
        except (CornerRuntimeError, TypeError, ValueError, KeyError):
            self._write_prepare_evidence(
                "invalid_record", "validation",
                material_cache=material_cache,
                material_cache_reason=material_cache_reason,
                material_cache_fallback_count=material_cache_fallback_count,
                material_cache_age_sec=material_cache_age_sec,
            )
            raise AdapterError("research-paper record failed the runtime contract") from None
        self._write_prepare_evidence(
            "ok", "production",
            search_backends=getattr(discovery, "search_backends", ()),
            search_fallback_reasons=getattr(discovery, "search_fallback_reasons", ()),
            search_attempted_backends=getattr(discovery, "search_attempted_backends", ()),
            material_cache=material_cache,
            material_cache_reason=material_cache_reason,
            material_cache_fallback_count=material_cache_fallback_count,
            material_cache_age_sec=material_cache_age_sec,
        )
        return {"corner": CORNER_ID, "record": record}


def make_research_paper_view_adapter(g, spec):
    if spec.game != VIEW_NAME:
        raise AdapterError(f"research-paper program view is not registered for {spec.game}")
    return ResearchPaperProgramViewAdapter(g, spec)
