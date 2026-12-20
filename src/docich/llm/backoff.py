"""File-backed, secret-free provider backoff state."""

from __future__ import annotations

import os
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from .contracts import AgentSpec
from .policy import RADIO_LIKE_PREFIXES


_SAFE_KEY_RE = re.compile(r"[^A-Za-z0-9._:-]+")
_DEFAULT_RATE_LIMIT_BACKOFF_SEC = {
    "opencode-go:longcat-2.5-preview-free": 86400,
    "opencode-go:space-bunny-free": 86400,
}


def safe_key(value: str) -> str:
    return _SAFE_KEY_RE.sub("_", str(value))[:160] or "unknown"


def failure_backoff_scope(label: str) -> str:
    """Mirror the shell policy's generic-failure scope separation.

    Explicit rate-limit backoff stays agent-wide.  Generic provider failures
    (timeouts, transport/CLI failures) are scoped so a long RADIO timeout does
    not suppress the same provider in COMMENT/CORNER/IMPROVE, and an optional
    prepass failure does not suppress RADIO main generation.
    """

    lower = str(label or "").lower()
    if lower.startswith("radio:") and ":prepass" in lower:
        return "radio_prepass"
    if lower.startswith("radio"):
        return "radio_main"
    return "default"


def _atomic_text(path: Path, value: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".llm-", dir=str(path.parent), text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(value)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass


@dataclass
class BackoffStore:
    backoff_dir: Path
    failure_streak_dir: Path
    failure_backoff_dir: Path | None = None

    def _path(self, root: Path, agent: AgentSpec | str) -> Path:
        raw = agent.raw if isinstance(agent, AgentSpec) else str(agent)
        return root / safe_key(raw)

    def _failure_root(self) -> Path:
        return self.failure_backoff_dir or (self.backoff_dir.parent / "failure_backoff")

    def _scoped_failure_path(self, root: Path, agent: AgentSpec | str, label: str) -> Path:
        raw = agent.raw if isinstance(agent, AgentSpec) else str(agent)
        return root / safe_key(failure_backoff_scope(label)) / safe_key(raw)

    def _scoped_streak_path(self, agent: AgentSpec | str, label: str) -> Path:
        raw = agent.raw if isinstance(agent, AgentSpec) else str(agent)
        return self.failure_streak_dir / (
            f"generic__{safe_key(failure_backoff_scope(label))}__{safe_key(raw)}"
        )

    def remaining(self, agent: AgentSpec, *, now: int | None = None) -> int:
        path = self._path(self.backoff_dir, agent)
        try:
            until = int(path.read_text(encoding="utf-8").strip())
        except (FileNotFoundError, ValueError, OSError):
            return 0
        remaining = until - int(time.time() if now is None else now)
        if remaining <= 0:
            try:
                path.unlink()
            except (FileNotFoundError, OSError):
                pass
            return 0
        return remaining

    def set(self, agent: AgentSpec, seconds: int, *, now: int | None = None) -> None:
        if seconds < 1:
            return
        current = int(time.time() if now is None else now)
        _atomic_text(self._path(self.backoff_dir, agent), f"{current + seconds}\n")

    def failure_remaining(
        self, agent: AgentSpec, label: str, *, now: int | None = None
    ) -> int:
        path = self._scoped_failure_path(self._failure_root(), agent, label)
        try:
            until = int(path.read_text(encoding="utf-8").strip())
        except (FileNotFoundError, ValueError, OSError):
            return 0
        remaining = until - int(time.time() if now is None else now)
        if remaining <= 0:
            try:
                path.unlink()
            except (FileNotFoundError, OSError):
                pass
            return 0
        return remaining

    def set_failure(
        self, agent: AgentSpec, label: str, seconds: int, *, now: int | None = None
    ) -> None:
        if seconds < 1:
            return
        current = int(time.time() if now is None else now)
        _atomic_text(
            self._scoped_failure_path(self._failure_root(), agent, label),
            f"{current + seconds}\n",
        )

    def record_failure(self, agent: AgentSpec, label: str = "") -> int:
        path = self._scoped_streak_path(agent, label)
        try:
            previous = int(path.read_text(encoding="utf-8").strip())
        except (FileNotFoundError, ValueError, OSError):
            previous = 0
        current = previous + 1
        _atomic_text(path, f"{current}\n")
        return current

    def clear_failure(self, agent: AgentSpec, label: str = "") -> None:
        try:
            self._scoped_streak_path(agent, label).unlink()
        except (FileNotFoundError, OSError):
            pass


def model_backoff_seconds(
    spec: AgentSpec,
    label: str,
    env: dict[str, str],
    *,
    now: int | None = None,
) -> int:
    """Resolve explicit rate-limit backoff using the shell-compatible names."""

    model_keys = {spec.resolved_model.lower()}
    if spec.model:
        # The legacy config historically keys OpenCode quota entries by the
        # model suffix (for example ``muse-spark-...``), while Vercel entries
        # commonly use the resolved ``vercel/...`` form. Accept both so the
        # native dispatcher consumes the same operator policy.
        model_keys.add(spec.model.lower())
    for item in env.get("AI_BACKOFF_SEC_ITEMS", "").split():
        name, separator, seconds = item.partition(":")
        if separator and name.lower() in model_keys and seconds.isdigit() and int(seconds) > 0:
            configured = int(seconds)
            # Zen Muse free is an IP daily bucket reset at UTC midnight, not a
            # rolling 24-hour lockout. Preserve shorter explicit overrides.
            if spec.raw in {
                "opencode:muse-spark-1.2-contributor-free",
                "opencode:muse-spark-1.3-contributor-free",
            }:
                current = int(time.time() if now is None else now)
                return min(configured, 86400 - current % 86400)
            return configured
    default_for_agent = _DEFAULT_RATE_LIMIT_BACKOFF_SEC.get(spec.raw)
    if default_for_agent is not None:
        return default_for_agent
    name = "COMMENT_AGENT_BACKOFF_SEC" if label.startswith("COMMENT") else "RADIO_AGENT_BACKOFF_SEC"
    default = 18000 if label.startswith(("COMMENT",) + RADIO_LIKE_PREFIXES) else 600
    raw = env.get(name, str(default))
    return int(raw) if str(raw).isdigit() and int(raw) > 0 else default


def failure_backoff_seconds(env: dict[str, str], streak: int) -> int:
    raw = env.get("AI_BACKOFF_FAILURE_SEC", "300")
    base = int(raw) if str(raw).isdigit() and int(raw) > 0 else 300
    cap_raw = env.get("AI_FAILURE_STREAK_MAX_BACKOFF_SEC", "3600")
    cap = int(cap_raw) if str(cap_raw).isdigit() and int(cap_raw) > 0 else 3600
    multiplier = 2 ** min(max(streak - 1, 0), 3)
    return min(base * multiplier, cap)
