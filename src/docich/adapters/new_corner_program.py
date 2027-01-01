"""GameSwitch-owned read-only view for ``new_corner_runtime`` corners (#5584).

One data-driven program adapter serves every corner registered in
``CORNER_SPECS``: ``spec.game`` is ``<corner_id>-view`` and selects the spec.
The adapter produces the corner record fail-closed through
:mod:`docich.new_corner_production` — theme selection, verified Web material
collection and the bounded ``CORNER:*`` direct-API draft all happen here,
before the switch commits — then hands the validated record to the view
process as a transient runtime file. It never talks to Twitch and never
touches the stream encoder; the corner manager owns when this runtime exists.

The production path is gated by the corner's ``DOCICH_NEW_CORNER_ENABLED``
flag in the service environment. ``[new_corner] draft_agents`` must name an
explicit bounded direct-API chain; because that reviewed non-empty chain is
the scoped billing consent for this preflight, the adapter passes
``DOCICH_ALLOW_REAL_AI=1`` only to ``produce_record`` when the operator has
not already set that variable. Any missing gate fails the switch closed.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
from time import monotonic, sleep, time
import tomllib
from urllib.error import URLError
from urllib.request import urlopen

from ..config import GameAgentConfig, GameConfig, GameLifecycleConfig
from ..game_switch import (
    DeadlineExceededError,
    ReadinessTimeoutError,
    RuntimeSpec,
    atomic_write_json,
)
from ..new_corner_production import (
    ENABLE_ENV,
    INVALID_OUTPUT_REASONS,
    MATERIAL_COLLECTOR_REASONS,
    PRODUCTION_STATUSES,
    produce_record,
    validate_record,
)
from ..new_corner_runtime import CORNER_SPECS, CornerRuntimeError
from ..new_corner_view import port_for, view_name_for
from .base import AdapterError
from .cli_game import CliCoordinatorAdapter
from .program import (
    ProgramViewAdapter,
    broadcast_browser_command,
    broadcast_view_session_env,
)

READY_PATH = "/api/new-corner"
PAYLOAD_FILENAME = "new_corner_record.json"
RUNTIME_STATE_FILENAME = "new_corner_runtime.json"
PREPARE_STATE_FILENAME = "new_corner_prepare.json"
PREPARE_STAGES = frozenset({
    "config", "theme", "material", "discovery", "primary", "draft", "record", "production", "validation", "storage",
})
PREPARE_STATUSES = PRODUCTION_STATUSES | frozenset({
    "draft_agents_missing", "record_contract_failed", "record_too_large",
    "record_store_failed", "unknown",
})
# Operational failure reasons are fixed vocabulary too. They are deliberately
# coarse enough that they cannot carry provider names, URLs, snippets, queries,
# exceptions, or generated text.
PREPARE_REASONS = INVALID_OUTPUT_REASONS | MATERIAL_COLLECTOR_REASONS | frozenset({
    "discovery_timeout", "search_transport_failure", "search_rate_limited", "search_auth_failed", "search_empty",
    "candidates_rejected", "mixed_discovery_failure", "material_fetch_failure",
    "search_invalid_config",
})
PREPARE_SEARCH_BACKENDS = frozenset({"exa", "cloudflare", "wikipedia", "arxiv"})
PREPARE_SEARCH_FALLBACK_REASONS = frozenset({"transport_failure", "search_rate_limited"})
# Generation can spend up to the produce_record 60 s cap in preflight: theme
# generation, verified-web collection, the first draft chain, and one bounded
# schema repair. Holding the writer lock for that whole span would needlessly
# block unrelated switch bookkeeping, so this uses the same lock-outside
# preflight pattern as the long jiji-news generation adapter. The 120 s cap
# leaves room for payload storage and loopback readiness while remaining well
# below the coordinator's hard adapter maximum.
PREFLIGHT_TIMEOUT_S = 120.0
MAX_PAYLOAD_BYTES = 256 * 1024
#: One read of the [new_corner] config table per preflight.
MAX_CONFIG_BYTES = 1024 * 1024


def _corner_id_for(game: str) -> str:
    if not isinstance(game, str) or not game.endswith("-view"):
        raise AdapterError(f"new-corner program view is not registered for {game}")
    corner_id = game.removesuffix("-view")
    if corner_id not in CORNER_SPECS or view_name_for(corner_id) != game:
        raise AdapterError(f"new-corner program view is not registered for {game}")
    return corner_id


def new_corner_view_game_config(corner_id: str) -> GameConfig:
    """Return the synthetic view definition; it is not a playable game."""

    return GameConfig(
        name=view_name_for(corner_id),
        title=corner_id,
        adapter="program",
        raw={"cli": {"cols": 80, "rows": 24, "font": "monospace", "font_size": 18}},
        agent=GameAgentConfig(enabled=False),
        lifecycle=GameLifecycleConfig(require_round_boundary=False),
    )


def _draft_agents(g) -> str:
    """The reviewed ``[new_corner] draft_agents`` direct-API chain."""
    path = getattr(g, "config_path", None)
    if path is None or not Path(path).is_file():
        raise AdapterError("new-corner draft agents are not configured")
    try:
        raw = Path(path).read_bytes()
    except OSError:
        raise AdapterError("new-corner draft agents are not configured") from None
    if len(raw) > MAX_CONFIG_BYTES:
        raise AdapterError("new-corner draft agents are not configured")
    try:
        section = tomllib.loads(raw.decode("utf-8")).get("new_corner", {})
    except (UnicodeDecodeError, tomllib.TOMLDecodeError):
        raise AdapterError("new-corner draft agents are not configured") from None
    agents = section.get("draft_agents") if isinstance(section, dict) else None
    if not isinstance(agents, str) or not agents.strip():
        raise AdapterError("new-corner draft agents are not configured")
    return agents.strip()


def _production_env() -> dict[str, str]:
    env = dict(os.environ)
    if env.get(ENABLE_ENV) == "1" and not env.get("DOCICH_ALLOW_REAL_AI"):
        env["DOCICH_ALLOW_REAL_AI"] = "1"
    return env


class NewCornerProgramViewAdapter(ProgramViewAdapter):
    """A generation-bound local server showing one produced corner record."""

    preflight_timeout_s = PREFLIGHT_TIMEOUT_S
    preflight_outside_lock = True

    def __init__(self, g, spec: RuntimeSpec, *, fullscreen_display: bool = False):
        self.corner_id = _corner_id_for(spec.game)
        super().__init__(g, new_corner_view_game_config(self.corner_id), spec)
        self.dashboard_kind = "html"
        self.dashboard_port = port_for(self.corner_id)
        self.fullscreen_display = fullscreen_display

    @property
    def payload_path(self) -> Path:
        # Transient runtime file: regenerated on every start and removed with
        # the runtime directory. It is never promoted into persistent state.
        return self.spec.runtime_dir / PAYLOAD_FILENAME

    @property
    def runtime_state_path(self) -> Path:
        # Small identity record used by the runtime-audio fence. Keeping it
        # separate from the large content payload lets the fence validate the
        # exact generation without trusting narration text or model output.
        return self.spec.runtime_dir / RUNTIME_STATE_FILENAME

    @property
    def prepare_state_path(self) -> Path:
        # Persistent fixed-code preflight evidence. The transient runtime
        # directory disappears with a rolled-back prepare, so this small file
        # lives beside the manager state instead.
        return Path(self.g.state_dir) / PREPARE_STATE_FILENAME

    def _write_prepare_evidence(
        self, status: str, stage: str, reason: str = "", *,
        search_backends=(), search_fallback_reasons=(), search_attempted_backends=(),
        material_cache: str = "", material_cache_reason: str = "",
        material_cache_fallback_count: int = 0, material_cache_age_sec: int = 0,
    ) -> None:
        # Observability must never change the fail-closed production result.
        try:
            entry = {
                "corner": self.corner_id,
                "game": self.spec.game,
                "generation": self.spec.generation,
                "status": status if status in PREPARE_STATUSES else "unknown",
                "stage": stage if stage in PREPARE_STAGES else "production",
                "recorded_at": time(),
            }
            if reason in PREPARE_REASONS:
                entry["reason"] = reason
            backends = [
                value for value in search_backends
                if isinstance(value, str) and value in PREPARE_SEARCH_BACKENDS
            ]
            if backends:
                entry["search_backends"] = list(dict.fromkeys(backends))[:3]
            attempted_backends = [
                value for value in search_attempted_backends
                if isinstance(value, str) and value in PREPARE_SEARCH_BACKENDS
            ]
            if attempted_backends:
                entry["search_attempted_backends"] = list(dict.fromkeys(attempted_backends))[:3]
            fallback_reasons = [
                value for value in search_fallback_reasons
                if isinstance(value, str) and value in PREPARE_SEARCH_FALLBACK_REASONS
            ]
            if fallback_reasons:
                entry["search_fallback_reasons"] = list(dict.fromkeys(fallback_reasons))[:3]
            if material_cache == "hit":
                entry["material_cache"] = "hit"
                if material_cache_reason in PREPARE_REASONS:
                    entry["material_cache_reason"] = material_cache_reason
                if type(material_cache_fallback_count) is int and 1 <= material_cache_fallback_count <= 2:
                    entry["material_cache_fallback_count"] = material_cache_fallback_count
                if (type(material_cache_age_sec) is int
                        and 0 <= material_cache_age_sec <= 24 * 60 * 60):
                    entry["material_cache_age_sec"] = material_cache_age_sec
            # schema_version 2: entries keyed by game.  The file is shared by
            # every new-corner program adapter (ai-civilization-observer and
            # research-paper as of 2026-12-20), so a single-slot write let one
            # corner's successful prepare overwrite another corner's failure
            # evidence within the same rotation cycle, and the corner health
            # monitor could never attach the failing stage to its alert
            # (docich#7401 stayed undiagnosable for 18h).  Game-switch prepare
            # is serialized, so read-modify-write cannot race in production.
            entries = {}
            try:
                existing = json.loads(self.prepare_state_path.read_text(encoding="utf-8"))
            except Exception:
                existing = None
            if isinstance(existing, dict):
                if existing.get("schema_version") == 2 and isinstance(existing.get("entries"), dict):
                    entries = {
                        key: value for key, value in existing["entries"].items()
                        if isinstance(key, str) and isinstance(value, dict)
                    }
                elif existing.get("schema_version") == 1 and isinstance(existing.get("game"), str):
                    migrated = {key: existing[key] for key in
                                ("corner", "game", "generation", "status", "stage", "recorded_at", "reason",
                                 "search_backends", "search_fallback_reasons", "search_attempted_backends",
                                 "material_cache", "material_cache_reason", "material_cache_fallback_count",
                                 "material_cache_age_sec")
                                if key in existing}
                    entries[migrated["game"]] = migrated
            entries[self.spec.game] = entry
            atomic_write_json(self.prepare_state_path, {"schema_version": 2, "entries": entries})
        except Exception:
            pass

    def _game_command(self) -> list[str]:
        return [
            sys.executable, "-m", "docich.new_corner_view",
            "--payload-file", str(self.payload_path),
            "--port", str(self.dashboard_port),
            "--runtime-id", self.spec.runtime_id,
            "--generation", str(self.spec.generation),
            "--lease-id", str(self.spec.lease_id),
        ]

    def _game_session_env(self) -> dict[str, str]:
        # tmux starts the command from the server environment and never
        # inherits the operator's PYTHONPATH, so bind this checkout explicitly
        # through the shared broadcast-view helper (repository standard).
        return broadcast_view_session_env()

    def _viewer_command(self) -> list[str]:
        # 翻訳UI抑止・日本語UIの固定は共通の broadcast_browser_command に一本化する
        # （docs/broadcast-html-view-standard.md）。
        display = self.g.display
        full_width = int(getattr(display, "width", 0) or 0)
        full_height = int(getattr(display, "height", 0) or 0)
        if self.fullscreen_display and full_width > 0 and full_height > 0:
            # 見聞(kenbun)の各トピック（2026-12-23）と AI文明観察
            # （2026-12-27）は配信ネイティブの情報画面として、全画面寸法が
            # 既知の環境ではステータス枠ごと配信フレームを占有する
            # （オーナー指示）。寸法が無い環境は従来の viewport へ
            # fallback する。
            present_x, present_y = 0, 0
            present_width, present_height = full_width, full_height
            browser_width, browser_height = present_width, present_height
        else:
            present_x, present_y = display.viewport_x, display.viewport_y
            present_width, present_height = display.viewport_width, display.viewport_height
            browser_width, browser_height = 960, 540
        command = broadcast_browser_command(
            f"http://127.0.0.1:{self.dashboard_port}/broadcast",
            window_size=(browser_width, browser_height),
            window_position=(0, 0),
            profile_dir=self.spec.runtime_dir / "new-corner-browser-profile",
            label=f"{self.corner_id} HTML view",
        )
        if present_width > 0 and present_height > 0:
            return [
                sys.executable,
                str(Path(__file__).resolve().parents[1] / "presentation.py"),
                "--display", display.name,
                "--title", f"docich-present-{self.spec.runtime_id}",
                "--x", str(present_x),
                "--y", str(present_y),
                "--width", str(present_width),
                "--height", str(present_height),
                "--", *command,
            ]
        return command

    def build_session_payload(self) -> dict:
        """Produce and contract-validate this generation's corner record."""
        try:
            agents = _draft_agents(self.g)
        except AdapterError:
            self._write_prepare_evidence("draft_agents_missing", "config")
            raise
        try:
            result = produce_record(
                self.corner_id,
                env=_production_env(),
                agents=agents,
                generation=self.spec.generation,
                root=self.g.repo_root,
                state_dir=self.g.state_dir,
            )
        except Exception:
            self._write_prepare_evidence("unknown", "production")
            raise
        if not result.ok:
            stage = result.phase if result.phase in PREPARE_STAGES else "production"
            self._write_prepare_evidence(
                result.status, stage, result.reason,
                search_backends=getattr(result, "search_backends", ()),
                search_fallback_reasons=getattr(result, "search_fallback_reasons", ()),
                search_attempted_backends=getattr(result, "search_attempted_backends", ()),
                material_cache=getattr(result, "material_cache", ""),
                material_cache_reason=getattr(result, "material_cache_reason", ""),
                material_cache_fallback_count=getattr(result, "material_cache_fallback_count", 0),
                material_cache_age_sec=getattr(result, "material_cache_age_sec", 0),
            )
            raise AdapterError(f"new-corner record unavailable ({result.status})")
        record = dict(result.record)
        try:
            validate_record(record, self.corner_id)
        except (CornerRuntimeError, TypeError, ValueError, KeyError):
            self._write_prepare_evidence("record_contract_failed", "validation")
            raise AdapterError("new-corner record failed the runtime contract") from None
        self._write_prepare_evidence(
            "ok", "production",
            search_backends=getattr(result, "search_backends", ()),
            search_fallback_reasons=getattr(result, "search_fallback_reasons", ()),
            search_attempted_backends=getattr(result, "search_attempted_backends", ()),
            material_cache=getattr(result, "material_cache", ""),
            material_cache_reason=getattr(result, "material_cache_reason", ""),
            material_cache_fallback_count=getattr(result, "material_cache_fallback_count", 0),
            material_cache_age_sec=getattr(result, "material_cache_age_sec", 0),
        )
        return {"corner": self.corner_id, "record": record}

    def _write_runtime_state(self, status: str) -> None:
        runtime_state = {
            "game": self.spec.game,
            "runtime_id": self.spec.runtime_id,
            "generation": self.spec.generation,
            "lease_id": self.spec.lease_id,
            "corner": self.corner_id,
            "status": status,
        }
        self.runtime_state_path.write_text(
            json.dumps(runtime_state, ensure_ascii=False, allow_nan=False),
            encoding="utf-8",
        )

    def write_session_payload(self) -> dict:
        try:
            payload = self.build_session_payload()
            self.spec.runtime_dir.mkdir(parents=True, exist_ok=True)
            body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
            if len(body) > MAX_PAYLOAD_BYTES:
                self._write_prepare_evidence("record_too_large", "storage")
                raise AdapterError("new-corner record is too large")
            self.payload_path.write_bytes(body)
            self._write_runtime_state("prepared")
        except AdapterError:
            raise
        except (OSError, ValueError):
            self._write_prepare_evidence("record_store_failed", "storage")
            raise AdapterError("new-corner record cannot be stored") from None
        return payload

    def materialize_runtime(self, deadline, cancel) -> None:
        super().materialize_runtime(deadline, cancel)
        try:
            self._write_runtime_state("active")
        except OSError:
            raise AdapterError("new-corner runtime state cannot be stored") from None

    def preflight(self, deadline: float, cancel) -> None:
        self._check_active(deadline, cancel)
        # A missing or contract-breaking record fails the switch instead of
        # putting unvalidated content on air (same fail-closed skip contract
        # as the other view corners).
        self.write_session_payload()
        super().preflight(deadline, cancel)

    def readiness(self, deadline: float, cancel) -> None:
        CliCoordinatorAdapter.readiness(self, deadline, cancel)
        url = f"http://127.0.0.1:{self.dashboard_port}{READY_PATH}"
        while True:
            self._check_active(deadline, cancel)
            try:
                with urlopen(url, timeout=min(2.0, max(0.05, deadline - monotonic()))) as response:
                    data = json.loads(response.read(256 * 1024))
                if (
                    response.status == 200
                    and isinstance(data, dict)
                    and data.get("ok") is True
                    and data.get("corner") == self.corner_id
                    and data.get("runtime_id") == self.spec.runtime_id
                    and type(data.get("generation")) is int
                    and data.get("generation") == self.spec.generation
                    and data.get("lease_id") == self.spec.lease_id
                    and isinstance(data.get("frames"), list)
                    and isinstance(data.get("statusEntry"), dict)
                ):
                    return
            except (OSError, ValueError, URLError):
                pass
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise ReadinessTimeoutError("new-corner view is not ready")
            if cancel is not None and cancel.is_set():
                raise DeadlineExceededError("new-corner view readiness was cancelled")
            sleep(min(0.25, remaining))


def make_new_corner_view_adapter(g, spec: RuntimeSpec):
    _corner_id_for(spec.game)
    # Generic new-corner views are the kenbun topics in production. Their
    # parent corner owns the full broadcast frame (2026-12-23 owner request).
    # ai-civilization-observer uses its own fullscreen subclass (2026-12-27
    # owner request); research-paper uses its own subclass and keeps the
    # default viewport display.
    return NewCornerProgramViewAdapter(g, spec, fullscreen_display=True)
