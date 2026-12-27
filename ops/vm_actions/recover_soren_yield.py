#!/usr/bin/env python3
"""Fixed owner-only recovery: unpark sorengame under an active yield corner.

When a corner owns the broadcast through ADR 0009 yield, sorengame must keep
running in the background PiP.  A legacy stop that raced the yield activation
can leave the lifecycle broker parked (``ack.json`` stopped) with the loop,
improvement, prediction and watchdog pause markers still present.  This entry
releases only that parked sorengame lifecycle for the exact active yield
corner, and never touches Hanjuku, the game-switch canonical ledger, shared
display/audio/stream services or systemd units.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))

from docich import yield_driver  # noqa: E402
from docich.yield_mode import (  # noqa: E402
    HARD_EXCLUDED_CORNERS,
    YieldConfig,
    decide_corner_yield,
)

PROD_DOCICH = Path("/home/ubuntu/docich")
PROD_SOREN = Path("/home/ubuntu/soren")
PROD_YIELD_ENV = Path("/home/ubuntu/.config/docich/soren-yield.env")
PAUSE_NAMES = ("improve_daemon", "prediction_worker", "soren_loop", "soviet_watchdog")

REASONS = frozenset({
    "game_switch_not_ready",
    "yield_not_applicable",
    "yield_disabled",
    "yield_not_allowed",
    "yield_activate_failed",
    "pause_not_owned",
    "lifecycle_not_stopped",
    "lifecycle_control_unavailable",
    "fresh_start_failed",
    "unpark_incomplete",
    "unexpected_failure",
})
REASON_EXIT_CODES = {
    "game_switch_not_ready": 80,
    "yield_not_applicable": 81,
    "yield_disabled": 82,
    "yield_not_allowed": 83,
    "yield_activate_failed": 84,
    "pause_not_owned": 85,
    "lifecycle_not_stopped": 86,
    "lifecycle_control_unavailable": 87,
    "fresh_start_failed": 88,
    "unpark_incomplete": 89,
    "unexpected_failure": 90,
}


class YieldRecovery:
    """Fixed recovery implementation; all paths are injectable for tests."""

    def __init__(
        self,
        *,
        docich_root: Path = PROD_DOCICH,
        soren_root: Path = PROD_SOREN,
        state_dir: Path | None = None,
        yield_env: Path = PROD_YIELD_ENV,
        environ: dict[str, str] | None = None,
        timeout_s: float = 60.0,
    ):
        self.docich_root = Path(docich_root)
        self.soren_root = Path(soren_root)
        self.state_dir = Path(state_dir) if state_dir is not None else self.docich_root / "run-soren-live"
        self.yield_env = Path(yield_env)
        self.timeout_s = timeout_s
        if environ is None:
            merged: dict[str, str] = {}
            merged.update(_read_env_file(self.soren_root / ".env"))
            merged.update(_read_env_file(self.yield_env))
            merged.update(os.environ)
            self.environ = merged
        else:
            self.environ = dict(environ)

    @staticmethod
    def _read_json(path: Path) -> dict | None:
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return value if isinstance(value, dict) else None

    @staticmethod
    def _refuse(reason: str) -> dict:
        safe = reason if reason in REASONS else "unexpected_failure"
        return {"status": "incomplete", "reason": safe, "yield_active": None}

    def _yield_state_file(self) -> Path:
        return self.soren_root / "tmp/state/broadcast_yield.json"

    def _resolve_corner_spec(self, active_game: str):
        """Resolve an active game-switch game to exactly one catalog corner."""
        try:
            from docich.corner_catalog import load_catalog
            catalog = load_catalog(SimpleNamespace(
                config_path=self.docich_root / "config" / "docich.soren-live.toml"))
        except Exception:
            return None
        matches = []
        for spec in catalog:
            if spec.adapter in {"text_game", "kenbun"}:
                matched = active_game in (spec.games or ())
            else:
                matched = spec.game == active_game
            if matched:
                matches.append(spec)
        return matches[0] if len(matches) == 1 else None

    @staticmethod
    def _yield_matches(current, corner: str, decision, game: str | None = None) -> bool:
        if not current or current.get("corner") != corner:
            return False
        # コーナー id と切替 target がずれるコーナー（meriken -> soren91,
        # jiji-news -> jiji-news-view）では game キーが drain/stop スキップ
        # 照合に必須なので、欠損も不一致として張り直す。id=game のコーナーは
        # corner 一致で照合できるため、旧スクリプトが残さない game 欠損では
        # 張り直さない。
        recorded_game = current.get("game")
        if (game and recorded_game != game
                and (recorded_game is not None or game != corner)):
            return False
        if decision.pip_mode == "show":
            return (current.get("pip_mode") == "show"
                    and current.get("pip_rect") == decision.pip_rect)
        return (current.get("pip_mode") in (None, "hidden")
                and current.get("pip_rect") is None)

    def run(self) -> dict:
        switch = self._read_json(self.state_dir / "game_switch.json")
        if not isinstance(switch, dict) or switch.get("phase") != "ready":
            return self._refuse("game_switch_not_ready")
        active = switch.get("active")
        active_game = active.get("game") if isinstance(active, dict) else None
        if (not isinstance(active_game, str) or not active_game or active_game == "sorengame"
                or active_game in HARD_EXCLUDED_CORNERS):
            return self._refuse("yield_not_applicable")
        spec = self._resolve_corner_spec(active_game)
        if spec is None:
            return self._refuse("yield_not_applicable")
        corner = spec.id

        config = YieldConfig.from_env(self.environ)
        if not config.enabled:
            return self._refuse("yield_disabled")
        decision = decide_corner_yield(corner, config, adapter=spec.adapter)
        if not decision.yields:
            return self._refuse("yield_not_allowed")

        state_file = self._yield_state_file()
        current = yield_driver.read_yield_state(state_file=str(state_file))
        if not self._yield_matches(current, corner, decision, game=spec.game):
            result = yield_driver.activate_yield(
                corner,
                pip_mode=decision.pip_mode,
                pip_rect=decision.pip_rect,
                game=spec.game,
                script=str(self.soren_root / "broadcast_yield_control.sh"),
            )
            if not result.ok:
                return self._refuse("yield_activate_failed")
            current = yield_driver.read_yield_state(state_file=str(state_file))
            if (not self._yield_matches(current, corner, decision, game=spec.game)
                    and spec.game and spec.game != corner
                    and self._yield_matches(current, corner, decision)
                    and current.get("game") != spec.game):
                # 旧 control script が第6引数を落とす混在期は activate が
                # 成功しても game キーが残らない/古いままになる。game 差分だけ
                # （corner・pip が既に一致）なら set_yield_state_game で
                # 補正してから再検証する。
                # pip 等の game 以外が不一致なら patch では治らないため game を
                # 書かず、補正失敗時も含め従来どおり失敗扱い（fail-closed）。
                patched = yield_driver.set_yield_state_game(
                    corner, spec.game,
                    script=str(self.soren_root / "broadcast_yield_control.sh"),
                    state_file=str(state_file),
                )
                if patched.ok:
                    current = yield_driver.read_yield_state(
                        state_file=str(state_file))
            if not self._yield_matches(current, corner, decision, game=spec.game):
                return self._refuse("yield_activate_failed")

        lifecycle = self.soren_root / "tmp/state/game_lifecycle"
        request = self._read_json(lifecycle / "request.json")
        ack = self._read_json(lifecycle / "ack.json")
        markers = [self.soren_root / f"tmp/state/{name}.paused" for name in PAUSE_NAMES]
        if request is None or ack is None:
            if any(marker.exists() for marker in markers):
                return self._refuse("pause_not_owned")
            return {"status": "completed", "reason": "already_unparked", "yield_active": True}

        request_id = request.get("request_id")
        if (not isinstance(request_id, str) or not request_id
                or ack.get("request_id") != request_id
                or ack.get("status") != "stopped"):
            return self._refuse("lifecycle_not_stopped")

        control = self.soren_root / "game_lifecycle_control.sh"
        if not control.is_file():
            return self._refuse("lifecycle_control_unavailable")
        try:
            proc = subprocess.run(
                [str(control), "fresh-start", request_id],
                cwd=str(self.soren_root),
                capture_output=True,
                text=True,
                timeout=self.timeout_s,
            )
        except (OSError, subprocess.TimeoutExpired):
            return self._refuse("fresh_start_failed")
        if proc.returncode != 0:
            return self._refuse("fresh_start_failed")
        if (lifecycle / "request.json").exists() or (lifecycle / "ack.json").exists():
            return self._refuse("unpark_incomplete")
        if any(marker.exists() for marker in markers):
            return self._refuse("unpark_incomplete")
        return {"status": "completed", "reason": "unparked", "yield_active": True}


def _read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return values
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key] = value
    return values


def main() -> int:
    try:
        result = YieldRecovery().run()
    except Exception:
        result = {"status": "incomplete", "reason": "unexpected_failure", "yield_active": None}
    print(json.dumps(result, sort_keys=True))
    if result.get("status") == "completed":
        return 0
    reason = result.get("reason")
    return REASON_EXIT_CODES.get(reason if reason in REASONS else "unexpected_failure", 90)


if __name__ == "__main__":
    raise SystemExit(main())
