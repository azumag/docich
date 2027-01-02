"""Corner execution adapters. No scheduling or random selection lives here."""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sys
import time

from .corner_terminal import (
    failed_improvement_is_terminal,
    normalize_terminal_chart_state,
    normalize_terminal_paper_failure,
)
from .retro_corner import RetroCornerManager, load_retro_corner_config
from .tsuitate_beta_control import CAPABILITY_ENV_KEYS as CONTROL_ENV_KEYS


class CornerExecutionError(RuntimeError):
    pass


def _queue_dispatch(g) -> bool:
    """Whether the common rotation dispatches continuously (no improve wait)."""
    from .corner_catalog import schedule_mode

    return schedule_mode(g) == "queue"


TERMINAL_IMPROVEMENT_STATUSES = frozenset({
    "promoted", "kept", "improved", "dry-run", "skipped", "ab-staged",
    # A policy rejection is a terminal attempt: ninvaders.improve logs it to
    # history.jsonl and the bridge only records completed_at once the try has
    # ended. Leaving it out wedges interval-mode rotation on
    # "other-corner-needs-finish-or-recovery" until an operator edits state
    # (2026-11-15 production incident, ninvaders policy-invalid).
    "rejected",
})


def _improvement_released(status_path, state):
    """Whether one improve_job's durable record releases the next corner.

    The caller already observed the single-flight lock free.  Successful
    statuses keep the strict ledger timestamp contract; a ``failed`` record is
    accepted only as this run's own bounded terminal evidence.
    """
    if not status_path.exists():
        return False
    status = json.loads(status_path.read_text())
    if status.get("status") == "failed":
        return failed_improvement_is_terminal(status, state)
    if status.get("status") not in TERMINAL_IMPROVEMENT_STATUSES:
        return False
    from .corner_rotation import timestamp
    return timestamp(status.get("started_at")) >= timestamp(state.get("completed_at"))


TARGET_MATCH_ENV = {
    "ninvaders": "NINVADERS_MAX_MATCHES",
    "nsnake": "NSNAKE_MAX_MATCHES",
    "bastet": "BASTET_MAX_MATCHES",
    "moon-buggy": "MOONBUGGY_MAX_MATCHES",
    "pacman4console": "PACMAN_MAX_MATCHES",
    "gnurobots": "GNUROBOTS_MAX_MATCHES",
}


class GameCornerAdapter:
    def __init__(self, g, corner):
        self.g, self.corner = g, corner
        cfg = replace(load_retro_corner_config(g), games=[corner.game],
                      daily_each_game=False, randomize_start=False)
        if corner.target_matches is not None:
            cfg = replace(cfg, target_matches=corner.target_matches)
        self.target_matches = cfg.target_matches
        self.manager = RetroCornerManager(g, config=cfg)

    @property
    def state_path(self):
        return self.manager.state_path

    def eligible(self):
        return self.corner.game in self.manager._playable_games()

    def _environment_game(self, request=None):
        return self.corner.game

    def _runtime_target_matches(self, request=None):
        target = self.target_matches
        request_id = request.get("request_id") if isinstance(request, dict) else None
        if not isinstance(request_id, str):
            return target
        try:
            state = json.loads(self.state_path.read_text())
        except (OSError, ValueError):
            return target
        persisted = state.get("target_matches") if isinstance(state, dict) else None
        if (isinstance(state, dict)
                and state.get("rotation_request_id") == request_id
                and type(persisted) is int and 1 <= persisted <= 100):
            return persisted
        return target

    @contextmanager
    def runtime_environment(self, request=None):
        """Expose the selected match limit only to the game subprocess.

        The manager's scorelog boundary is authoritative, but the tracked
        wrappers also auto-retry their foreground game.  Keeping the wrapper
        cap equal to the per-corner target prevents a second match from being
        started during the poll interval before the manager restores Soren.
        """
        ab_remaining = None
        ab_active = False
        game = self._environment_game(request) if hasattr(self, "corner") else None
        if game == "moon-buggy":
            from .moon_buggy_ab import MoonBuggyABError, pending_matches

            request_id = request.get("request_id") if isinstance(request, dict) else None
            if isinstance(request_id, str):
                try:
                    ab_remaining = pending_matches(self.g.state_dir)
                except MoonBuggyABError as exc:
                    raise CornerExecutionError("Moon Buggy A/B state is invalid") from exc
                ab_active = ab_remaining is not None

        if ab_active:
            target_matches = ab_remaining
        elif hasattr(self, "target_matches"):
            target_matches = self._runtime_target_matches(request)
        else:
            target_matches = None
        if target_matches is None:
            yield
            return

        env_names = ["DOCICH_TARGET_MATCHES"]
        target_env = TARGET_MATCH_ENV.get(game)
        if target_env:
            env_names.append(target_env)
        if ab_active:
            env_names.extend((
                "DOCICH_MOON_BUGGY_AB_STATE", "DOCICH_MOON_BUGGY_AB_ACTIVE",
                "DOCICH_MOON_BUGGY_AB_REQUEST",
            ))
        previous = {name: os.environ.get(name) for name in env_names}
        for name in env_names:
            if name == "DOCICH_TARGET_MATCHES" or name == target_env:
                os.environ[name] = str(target_matches)
        manager_config = self.manager.config
        if manager_config.target_matches != target_matches:
            self.manager.config = replace(manager_config, target_matches=target_matches)
        if ab_active:
            from .moon_buggy_ab import active_path, state_path

            os.environ["DOCICH_MOON_BUGGY_AB_STATE"] = str(state_path(self.g.state_dir))
            os.environ["DOCICH_MOON_BUGGY_AB_ACTIVE"] = str(active_path(self.g.state_dir))
            os.environ["DOCICH_MOON_BUGGY_AB_REQUEST"] = request_id
        try:
            yield
        finally:
            self.manager.config = manager_config
            for name, value in previous.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value

    def observations(self):
        paths = [self.state_path, self.state_path.with_name(self.state_path.stem + "_manual.json")]
        for path in paths:
            if path.exists():
                state = json.loads(path.read_text())
                if not isinstance(state, dict):
                    raise CornerExecutionError("invalid adapter state")
                # Retro shares one execution state file across game adapters.
                if state.get("game", self.corner.game) == self.corner.game:
                    yield state

    def run(self, request):
        return self.manager.run_rotation(request["request_id"], self.corner.game)

    def _manager_for_state_file(self, state_file):
        """Return the manager that owns one fixed main or manual state file."""

        if not isinstance(state_file, str) or Path(state_file).name != state_file:
            return None
        current = Path(self.state_path)
        if state_file == current.name:
            return self.manager
        if state_file != f"{current.stem}_manual.json":
            return None

        adapter = self.corner.adapter
        if adapter == "meriken":
            from .soren91_corner_manual import ManualSoren91CornerManager

            return ManualSoren91CornerManager(self.g)
        if adapter == "nethack":
            from .nethack_corner_manual import ManualNethackCornerManager

            return ManualNethackCornerManager(self.g)
        if adapter == "game":
            from .retro_corner_manual import ManualRetroCornerManager

            return ManualRetroCornerManager(self.g, game=self.corner.game)
        return None

    def reconcile_failed_start(self, request_id, *, state_file=None):
        """Reconcile only the adapter state file named by its rotation owner."""

        manager = self.manager if state_file is None else self._manager_for_state_file(state_file)
        if manager is None:
            return False
        if state_file is not None and manager.state_path.name != state_file:
            return False
        return manager.reconcile_failed_rotation_start(request_id)

    def settle_released_failure(self, request_id):
        """Retire the ``game``/NetHack/Meriken owner the rotation proved released (#2352, #2480).

        The common rotation calls this only after it re-proved that the shared
        program slot holds nothing from that request. The ``game`` adapter and
        the NetHack adapter are in scope: both own a state file whose released
        failed owner otherwise blocks every later dispatch with run_rotation's
        owner inspection. Production falsified the "separate fixed recovery
        entry" argument for NetHack on 2026-10-16: the released ledger stays
        ``waiting`` while ``nethack-corner recover-failed-rotation`` only
        accepts the ``recovery_required`` latch, so no entry could retire the
        owner and NetHack was never dispatched again. Meriken (soren91) has
        the same gap: soren91-corner recover-failed is gated on the
        recovery_required latch and cannot see the released ledger, so a
        released failed Meriken owner would also never be retired (#2480).
        The manager re-reads the durable
        release record of this exact request and re-proves the terminal receipt
        and the stable canonical owner under the shared store lock, so
        ``False`` leaves the current fail-closed state untouched.

        The manager's answer is forwarded unchanged: ``True`` retired, ``None``
        proved but not retired yet (the rotation keeps this shared state file
        out of selection and retries), ``False`` not applicable.
        """

        if getattr(self.corner, "adapter", None) not in {"game", "text_game", "nethack", "meriken"}:
            return False
        settle = getattr(self.manager, "settle_released_failure", None)
        if not callable(settle):
            return False
        outcome = settle(request_id, corner_id=self.corner.id)
        if outcome is True or outcome is False or outcome is None:
            return outcome
        return False

    def recover_failed_restore(self):
        """Timer-safe restore recovery for a failed corner *end* (#2187).

        Only managers that expose the reviewed, bounded restore replay are
        eligible; anything else returns ``None`` so the scheduler keeps its
        fail-closed latch. The scheduler owns the attempt budget.
        """

        runner = getattr(self.manager, "recover_failed_restore", None)
        if not callable(runner):
            return None
        return runner()

    def resume_released_restore_request(self):
        """Drive the recorded post-finish restore request to terminal (#6029).

        Only retro-family managers own a ``switch_request_id`` restore
        request; anything else has no hook and the rotation simply skips it.
        """

        resume = getattr(self.manager, "resume_released_restore_request", None)
        if not callable(resume):
            return None
        try:
            return resume()
        except Exception:
            return None

    def improvement_paths(self):
        root = Path(self.g.state_dir)
        return (root / "locks" / f"corner-improve-{self.corner.game}.lock",
                root / f"corner_improve_{self.corner.game}.json")

    def resources_released(self):
        """Wait for bounded post-corner jobs; unknown child ownership never passes.

        No arbitrary PID kill is safe here. A held job lock or a record that
        cannot prove this run ended blocks the next corner until completion or
        operator recovery.  Queue dispatch deliberately drops that wait: the
        improvement job is bounded and serialized by the improve lane, and the
        corner queue must keep firing (see docs/corner-rotation.md).
        """
        if _queue_dispatch(self.g):
            return True
        lock_path, status_path = self.improvement_paths()
        if lock_path.exists():
            with lock_path.open("a") as lock:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return False
        for state in self.observations():
            job = state.get("improve_job") or {}
            if job.get("spawned") is not True:
                continue
            if not _improvement_released(status_path, state):
                return False
        return True


class TextGameCornerAdapter(GameCornerAdapter):
    """One rotation parent that deterministically delegates to a CLI subgame."""

    def __init__(self, g, corner):
        self.g, self.corner = g, corner
        cfg = replace(load_retro_corner_config(g), games=list(corner.games),
                      daily_each_game=False, randomize_start=False)
        if corner.target_matches is not None:
            cfg = replace(cfg, target_matches=corner.target_matches)
        self.base_target_matches = cfg.target_matches
        self.target_matches = cfg.target_matches
        self.manager = RetroCornerManager(g, config=cfg)

    def _paused(self, game):
        return (Path(self.g.state_dir) / "corners" / f"{game}.paused").exists()

    def _candidates(self):
        playable = set(self.manager._playable_games())
        return [game for game in self.corner.games
                if game in playable and not self._paused(game)]

    def _state(self):
        try:
            state = json.loads(self.state_path.read_text())
        except (OSError, ValueError):
            return {}
        return state if isinstance(state, dict) else {}

    def _moon_buggy_ab_pending(self):
        if "moon-buggy" not in self.corner.games:
            return False
        try:
            from .moon_buggy_ab import MoonBuggyABError, pending_matches
            remaining = pending_matches(self.g.state_dir)
        except MoonBuggyABError:
            return False
        return remaining is not None and remaining > 0

    def _select_game(self, request_id, pinned=None):
        if not isinstance(request_id, str) or not request_id:
            raise CornerExecutionError("text-game selection requires a request id")
        state = self._state()
        current = state.get("game")
        if pinned is not None:
            if pinned not in self.corner.games:
                raise CornerExecutionError("requested game is outside the text-game corner")
            if (state.get("rotation_request_id") == request_id and current == pinned
                    or pinned in self._candidates()):
                return pinned
            raise CornerExecutionError("requested text-game subgame is not playable")
        if (state.get("rotation_request_id") == request_id
                and current in self.corner.games):
            return current
        candidates = self._candidates()
        if not candidates:
            raise CornerExecutionError("no playable text-game subgame")
        if "moon-buggy" in candidates and self._moon_buggy_ab_pending():
            return "moon-buggy"
        if len(candidates) > 1 and current in self.corner.games:
            candidates = [game for game in candidates if game != current]
        return min(
            candidates,
            key=lambda game: hashlib.sha256(f"{request_id}:{game}".encode()).digest(),
        )

    def _environment_game(self, request=None):
        request_id = request.get("request_id") if isinstance(request, dict) else None
        pinned = request.get("game") if isinstance(request, dict) else None
        return self._select_game(request_id, pinned=pinned)

    def _runtime_target_matches(self, request=None):
        game = self._environment_game(request)
        overrides = self.corner.target_matches_by_game or {}
        self.target_matches = overrides.get(game, self.base_target_matches)
        return super()._runtime_target_matches(request)

    def subgame_eligible(self, game):
        return game in self._candidates()

    def eligible(self):
        return bool(self._candidates())

    def observations(self):
        paths = [self.state_path, self.state_path.with_name(self.state_path.stem + "_manual.json")]
        for path in paths:
            if path.exists():
                state = json.loads(path.read_text())
                if not isinstance(state, dict):
                    raise CornerExecutionError("invalid adapter state")
                if state.get("game") in self.corner.games:
                    yield state

    def run(self, request):
        game = self._select_game(request["request_id"], pinned=request.get("game"))
        return self.manager.run_rotation(request["request_id"], game)

    def _manager_for_state_file(self, state_file):
        if not isinstance(state_file, str) or Path(state_file).name != state_file:
            return None
        current = Path(self.state_path)
        if state_file == current.name:
            return self.manager
        if state_file != f"{current.stem}_manual.json":
            return None
        path = Path(self.g.state_dir) / state_file
        try:
            state = json.loads(path.read_text())
        except (OSError, ValueError):
            return None
        game = state.get("game") if isinstance(state, dict) else None
        if game not in self.corner.games:
            return None
        from .retro_corner_manual import ManualRetroCornerManager

        return ManualRetroCornerManager(self.g, game=game)

    def _improvement_paths_for(self, game):
        root = Path(self.g.state_dir)
        return (root / "locks" / f"corner-improve-{game}.lock",
                root / f"corner_improve_{game}.json")

    def improvement_paths(self):
        state = self._state()
        game = state.get("game") if state.get("game") in self.corner.games else self.corner.games[0]
        return self._improvement_paths_for(game)

    def resources_released(self):
        if _queue_dispatch(self.g):
            return True
        for game in self.corner.games:
            lock_path, _ = self._improvement_paths_for(game)
            if lock_path.exists():
                with lock_path.open("a") as lock:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        return False
        for state in self.observations():
            job = state.get("improve_job") or {}
            if job.get("spawned") is not True:
                continue
            game = state.get("game") if state.get("game") in self.corner.games else self.corner.games[0]
            _, status_path = self._improvement_paths_for(game)
            if not _improvement_released(status_path, state):
                return False
        return True


class MerikenCornerAdapter(GameCornerAdapter):
    DEFAULT_ENV_FILE = Path("/home/ubuntu/soren/soren91-macos-agent.env")
    ENV_KEYS = (
        "SOREN91_MACOS_AGENT_BASE_URL",
        "SOREN91_LOCAL_AGENT_TOKEN",
        "SOREN91_WINDOWS_AGENT_BASE_URL",
        "SOREN91_WINDOWS_AGENT_TOKEN",
        "SOREN91_OCI_TAILSCALE_IP",
    )

    def __init__(self, g, corner):
        from .soren91_corner import Soren91CornerManager, GAME_NAME
        if corner.game != GAME_NAME:
            raise CornerExecutionError("Meriken adapter game mismatch")
        self.g, self.corner = g, corner
        self.manager = Soren91CornerManager(g)

    def eligible(self):
        if not self.manager.config.enabled:
            return False
        self.manager._validate_games()
        return True

    @classmethod
    def _read_env_file(cls, path):
        values = {}
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            raise CornerExecutionError("Soren91接続情報ファイルを読めません") from exc
        for line_number, line in enumerate(lines, 1):
            raw = line.strip()
            if not raw or raw.startswith("#"):
                continue
            if raw.startswith("export "):
                raw = raw[7:].lstrip()
            key, separator, value = raw.partition("=")
            if not separator or key not in cls.ENV_KEYS:
                continue
            value = value.strip()
            if value[:1] in {"'", '"'}:
                if len(value) < 2 or value[-1] != value[0]:
                    raise CornerExecutionError(
                        f"Soren91接続情報ファイルの引用符が不正です (line {line_number})"
                    )
                value = value[1:-1]
            if not value:
                raise CornerExecutionError(
                    f"Soren91接続情報ファイルの値が空です (line {line_number})"
                )
            values[key] = value
        return values

    @contextmanager
    def runtime_environment(self, request=None):
        """Load Meriken credentials and one fixed capture profile per request."""
        path = Path(os.environ.get("DOCICH_SOREN91_ENV_FILE", str(self.DEFAULT_ENV_FILE)))
        values = self._read_env_file(path) if path.is_file() else {}
        profile = request.get("capture_profile") if isinstance(request, dict) else None
        if profile not in {None, "rejected_png_v1"}:
            raise CornerExecutionError("unsupported Soren91 capture profile")
        overrides = ({
            "SOREN91_CAPTURE_PROFILE": "rejected_png_v1",
            "SOREN91_CAPTURE_FORMAT": "png",
            "SOREN91_REJECT_FRAME_DIAGNOSTICS": "1",
        } if profile == "rejected_png_v1" else {})
        values = {**values, **overrides}
        missing = object()
        previous = {key: os.environ.get(key, missing) for key in values}
        os.environ.update(values)
        try:
            yield
        finally:
            for key, value in previous.items():
                if value is missing:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    def run(self, request):
        return self.manager.run_rotation(request["request_id"])


class NethackCornerAdapter(GameCornerAdapter):
    def recovery_guard(self, reservation):
        return self.manager.legacy_return_recovery_guard(reservation)

    def __init__(self, g, corner):
        from .nethack_corner import NethackCornerManager, GAME_NAME
        from .nethack_corner import load_nethack_corner_config
        from .retro_corner import load_retro_corner_config
        if corner.game != GAME_NAME:
            raise CornerExecutionError("NetHack adapter game mismatch")
        self.g, self.corner = g, corner
        fixed = load_nethack_corner_config(g)
        rolling = load_retro_corner_config(g)
        # The catalog owns whether this entry is enabled. Keep NetHack's
        # save-boundary settings, but not its legacy fixed-hour schedule.
        self.manager = NethackCornerManager(
            g,
            config=replace(
                fixed,
                enabled=True,
                duration_minutes=rolling.duration_minutes,
                timezone=rolling.timezone,
            ),
        )

    def eligible(self):
        from .config import load_game

        self.manager._validate_games()
        game = load_game(self.g, self.corner.game)
        required = self.manager._required_executables(game)
        return all(self.manager._executable_exists(path) for path in required)


def _reconcile_terminal_paper_failures(g):
    from .paper_corner import PaperCornerManager
    from .paper_corner_manual import ManualPaperCornerManager

    ready = True
    for filename, manager_type in (("paper_corner.json", PaperCornerManager),
                                   ("paper_corner_manual.json", ManualPaperCornerManager)):
        if not (Path(g.state_dir) / filename).exists():
            continue
        if manager_type(g).reconcile_terminal_failure() in {"already-running", "switch-busy"}:
            ready = False
    return ready


class PaperCornerAdapter(GameCornerAdapter):
    def __init__(self, g, corner):
        from .paper_corner_fast import FastPaperCornerManager
        from .paper_corner import PAPER_VIEW_NAME
        if corner.game != PAPER_VIEW_NAME or corner.live_eligible is not False:
            raise CornerExecutionError("PAPER identity/safety contract mismatch")
        self.g, self.corner = g, corner
        self.manager = FastPaperCornerManager(g)

    @property
    def state_path(self):
        return self.manager.path

    def eligible(self):
        if not self.manager.enabled:
            return False
        self.manager._require_outputs()
        return True

    def observations(self):
        # PAPER owns dedicated files, unlike retro's shared per-game file.
        # Legacy manual runs may record game=null (or omit it altogether).
        for path in (self.state_path, self.state_path.with_name(self.state_path.stem + "_manual.json")):
            if not path.exists():
                continue
            state = json.loads(path.read_text())
            if not isinstance(state, dict):
                raise CornerExecutionError("invalid adapter state")
            yield normalize_terminal_paper_failure(self.g.state_dir, state, self.corner.game)

    def reconcile_terminal_failures(self):
        return _reconcile_terminal_paper_failures(self.g)

    def reconcile_failed_start(self, request_id, *, state_file=None):
        """PAPER has no retro-style per-request failed-start reconcile.

        Its failed-start proof is the canonical previous-game restoration, and
        the reviewed writer for it is `reconcile_terminal_failures` above (the
        same observation the scheduler runs every tick). Returning False keeps
        that writer as the only one and avoids the inherited retro-style lookup,
        which would raise for a manager that does not implement it.
        """
        return False

    def settle_released_failure(self, request_id):
        return self.manager.settle_released_failure(request_id)

    def run(self, request):
        return self.manager.run_rotation(request["request_id"])

    def improvement_paths(self):
        root = Path(self.g.state_dir)
        return root / "locks/paper-improve.lock", root / "trading/paper_improve_status.json"


class ResearchPaperCornerAdapter:
    """Research-paper corner using the proven shared new-corner lifecycle.

    The paper-specific work happens in the program adapter's preflight. This
    adapter only owns catalog eligibility and delegates scheduling, GameSwitch
    rollback/restoration and runtime teardown to ``NewCornerManager`` instead
    of the older isolated lifecycle implementation.
    """

    def __init__(self, g, corner):
        from .new_corner_manager import DEFAULT_DURATION_MINUTES, NewCornerManager
        from .new_corner_view import view_name_for

        view_name = view_name_for("research-paper")
        if corner.id != "research-paper" or corner.game != view_name or corner.live_eligible is not False:
            raise CornerExecutionError("Research paper identity/safety contract mismatch")
        if type(corner.audio_enabled) is not bool:
            raise CornerExecutionError("research paper requires a boolean audio_enabled")
        self.audio_enabled = corner.audio_enabled
        self.g, self.corner = g, corner
        self.manager = NewCornerManager(
            g,
            "research-paper",
            duration_minutes=(corner.duration_minutes
                              if corner.duration_minutes is not None
                              else DEFAULT_DURATION_MINUTES),
            audio_enabled=self.audio_enabled,
            require_production_flag=False,
        )
        self.state_path = self.manager.state_path

    def eligible(self):
        from .research_paper_config import research_paper_enabled

        return self.corner.duration_minutes is not None and research_paper_enabled(self.g)

    def observations(self):
        return iter(self.manager.observations())

    def run(self, request):
        return self.manager.run_rotation(request["request_id"])

    def reconcile_failed_start(self, request_id, *, state_file=None):
        if state_file is not None and state_file != self.state_path.name:
            return False
        return self.manager.reconcile_failed_start(request_id)

    def settle_released_failure(self, request_id):
        return self.manager.settle_released_failure(request_id)

    def resources_released(self):
        return self.manager.resources_released()

    def recover_failed_restore(self):
        """Timer-safe restore replay owned by the common scheduler (#2199)."""
        runner = getattr(self.manager, "recover_failed_restore", None)
        return runner() if callable(runner) else None


class AiCivObserverCornerAdapter:
    """AI civilization observer using the shared new-corner lifecycle."""

    def __init__(self, g, corner):
        from .new_corner_manager import DEFAULT_DURATION_MINUTES, NewCornerManager
        from .new_corner_view import view_name_for

        view_name = view_name_for("ai-civilization-observer")
        if corner.id != "ai-civilization-observer" or corner.game != view_name or corner.live_eligible is not False:
            raise CornerExecutionError("AI civilization observer identity/safety contract mismatch")
        if type(corner.audio_enabled) is not bool:
            raise CornerExecutionError("ai-civilization observer requires a boolean audio_enabled")
        self.audio_enabled = corner.audio_enabled
        self.g, self.corner = g, corner
        self.manager = NewCornerManager(
            g,
            "ai-civilization-observer",
            duration_minutes=(corner.duration_minutes
                              if corner.duration_minutes is not None
                              else DEFAULT_DURATION_MINUTES),
            audio_enabled=self.audio_enabled,
            require_production_flag=False,
        )
        self.state_path = self.manager.state_path

    def eligible(self):
        from .ai_civ_observer_config import ai_civ_observer_enabled

        return (self.corner.duration_minutes is not None
                and ai_civ_observer_enabled(self.g)
                and self.manager.eligible())

    def observations(self):
        return iter(self.manager.observations())

    def _completed_broadcast_identity(self, request_id):
        from .new_corner_manager import RUNTIME_IDENTITY_KEY

        try:
            states = list(self.manager.observations())
        except Exception:
            return None
        if len(states) != 1:
            return None
        state = states[0]
        if (state.get("status") != "completed"
                or state.get("game") != self.manager.view_name
                or state.get("rotation_request_id") != request_id):
            return None
        identity = state.get(RUNTIME_IDENTITY_KEY)
        return identity if isinstance(identity, dict) else None

    def run(self, request):
        result = self.manager.run_rotation(request["request_id"])
        if result == "completed":
            from .adapters.ai_civ_observer_program import finalize_pending, pending_path

            request_id = request["request_id"]
            identity = self._completed_broadcast_identity(request_id)
            path = pending_path(self.g.state_dir)
            if identity is not None and path.exists():
                if not finalize_pending(self.g.state_dir, runtime_identity=identity):
                    raise CornerExecutionError(
                        "ai-civilization observer pending record does not match the completed broadcast"
                    )
        return result

    def _discard_pending_for_failed_request(self, request_id):
        from .adapters.ai_civ_observer_program import discard_pending_for_attempt

        try:
            receipt = self.manager.store.receipts.load(request_id)
        except Exception:
            return False
        if not isinstance(receipt, dict):
            return False
        game = receipt.get("target")
        runtime_id = receipt.get("runtime_id")
        generation = receipt.get("generation")
        if (not isinstance(game, str) or not isinstance(runtime_id, str)
                or type(generation) is not int or isinstance(generation, bool)):
            return False
        return discard_pending_for_attempt(
            self.g.state_dir,
            game=game,
            runtime_id=runtime_id,
            generation=generation,
        )

    def reconcile_failed_start(self, request_id, *, state_file=None):
        if state_file is not None and state_file != self.state_path.name:
            return False
        settled = self.manager.reconcile_failed_start(request_id)
        if settled:
            self._discard_pending_for_failed_request(request_id)
        return settled

    def settle_released_failure(self, request_id):
        settled = self.manager.settle_released_failure(request_id)
        if settled:
            self._discard_pending_for_failed_request(request_id)
        return settled

    def resources_released(self):
        return self.manager.resources_released()

    def recover_failed_restore(self):
        runner = getattr(self.manager, "recover_failed_restore", None)
        return runner() if callable(runner) else None


class RetiredCornerObserver:
    """Observe a removed catalog entry until its old work is terminal."""

    STATE_FILES = {
        "game": "retro_corner.json",
        "text_game": "retro_corner.json",
        "paper": "paper_corner.json",
        "weather": "weather_corner.json",
        "tsuitate": "tsuitate_corner.json",
        "yoso": "yoso_corner.json",
        "watch_streak": "watch_streak_corner.json",
        "doushi": "doushi_corner.json",
        "puyo": "puyo_program.json",
        "mystery": "mystery_corner.json",
        "lawsim": "lawsim_corner.json",
        "jiji_news": "jiji_news_corner.json",
        # Retired corner: keep the mapping so old ledgers with known_corners
        # still load and their leftover state can be observed/normalized.
        "chart": "chart_corner_659_runtime.json",
        "trpg": "trpg_corner_state.json",
        "meriken": "soren91_corner.json",
        "nethack": "nethack_corner.json",
        "newcorner": "new_corner.json",
        "kenbun": "new_corner.json",
        "research_paper": "new_corner.json",
        "ai_civ_observer": "new_corner.json",
    }

    def __init__(self, g, record):
        self.g = g
        self.corner_id = record["id"]
        self.game = record["game"]
        self.games = tuple(record.get("games") or ())
        self.adapter_name = record["adapter"]
        self.state_path = Path(g.state_dir) / self.STATE_FILES[self.adapter_name]

    def observations(self):
        paths = [self.state_path, self.state_path.with_name(self.state_path.stem + "_manual.json")]
        for path in paths:
            if not path.exists():
                continue
            try:
                state = json.loads(path.read_text())
            except (OSError, ValueError):
                if self.adapter_name == "chart":
                    # Retired chart state cannot own a run; corrupt leftovers
                    # must not break rotation startup.
                    continue
                raise
            if not isinstance(state, dict):
                if self.adapter_name == "chart":
                    continue
                raise CornerExecutionError("invalid retired corner state")
            if self.adapter_name in {"text_game", "kenbun"}:
                owned = self.games or (self.game,)
                if state.get("game") not in owned:
                    continue
            elif self.adapter_name != "paper" and state.get("game", self.game) != self.game:
                continue
            if self.adapter_name == "paper" or self.adapter_name in {"text_game", "kenbun"} or state.get("game", self.game) == self.game:
                if self.adapter_name == "paper":
                    state = normalize_terminal_paper_failure(self.g.state_dir, state, self.game)
                elif self.adapter_name == "chart":
                    state = normalize_terminal_chart_state(self.g.state_dir, state, self.game)
                yield state

    def reconcile_terminal_failures(self):
        if self.adapter_name == "paper":
            return _reconcile_terminal_paper_failures(self.g)
        return True

    def improvement_path_sets(self):
        root = Path(self.g.state_dir)
        if self.adapter_name == "paper":
            return ((root / "locks/paper-improve.lock", root / "trading/paper_improve_status.json"),)
        games = self.games if self.adapter_name in {"text_game", "kenbun"} and self.games else (self.game,)
        return tuple((root / "locks" / f"corner-improve-{game}.lock",
                      root / f"corner_improve_{game}.json")
                     for game in games)

    def improvement_paths(self):
        return self.improvement_path_sets()[0]

    def resources_released(self):
        if _queue_dispatch(self.g):
            return True
        pairs = self.improvement_path_sets()
        for lock_path, _status_path in pairs:
            if lock_path.exists():
                with lock_path.open("a") as lock:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        return False
        for state in self.observations():
            job = state.get("improve_job") or {}
            if job.get("spawned") is not True:
                continue
            game = state.get("game") if self.adapter_name == "text_game" else self.game
            pair = next((pair for pair in pairs
                         if pair[1].name == f"corner_improve_{game}.json"), pairs[0])
            if not _improvement_released(pair[1], state):
                return False
        return True


class TsuitateCornerAdapter:
    """One beta.tsuitate.info match through the shared program slot."""

    CONTROL_KEYS = CONTROL_ENV_KEYS
    FORBIDDEN_SECRET_KEYS = ("DOCICH_WEBUI_TOKEN", "DOCICH_WEBUI_READONLY_TOKEN")

    def __init__(self, g, corner):
        from .tsuitate_corner import TsuitateCornerManager
        from .tsuitate_view import VIEW_NAME

        if corner.game != VIEW_NAME or corner.live_eligible is not False:
            raise CornerExecutionError("Tsuitate identity/safety contract mismatch")
        self.g, self.corner = g, corner
        # Speech is the catalog's explicit opt-in; the 感想戦 model chain is a
        # separate opt-in read from `[tsuitate_corner] review_agents`.
        self.manager = TsuitateCornerManager(g, audio_enabled=corner.audio_enabled)
        self.state_path = self.manager.state_path

    @staticmethod
    def _read_env_file(path):
        values = {}
        try:
            lines = Path(path).read_text(encoding="utf-8").splitlines()
        except OSError as exc:
            raise CornerExecutionError("Tsuitate制御情報ファイルを読めません") from exc
        allowed = set(TsuitateCornerAdapter.CONTROL_KEYS + TsuitateCornerAdapter.FORBIDDEN_SECRET_KEYS)
        for line_number, line in enumerate(lines, 1):
            raw = line.strip()
            if not raw or raw.startswith("#"):
                continue
            if raw.startswith("export "):
                raw = raw[7:].lstrip()
            key, separator, value = raw.partition("=")
            if not separator or key not in allowed:
                continue
            value = value.strip()
            if value[:1] in {"'", '"'}:
                if len(value) < 2 or value[-1] != value[0]:
                    raise CornerExecutionError(
                        f"Tsuitate制御情報ファイルの引用符が不正です (line {line_number})"
                    )
                value = value[1:-1]
            if not value:
                continue
            values[key] = value
        return values

    @contextmanager
    def runtime_environment(self, request=None):
        """Expose only the beta-control capability during this corner.

        The common rotation service deliberately does not inherit webui.env.
        Read the existing owner-only file but export only the two reviewed
        beta-control keys; WebUI operator/viewer tokens never enter the corner
        process environment.
        """
        path = Path.home() / ".config" / "docich" / "webui.env"
        values = self._read_env_file(path) if path.is_file() else {}
        controls = {key: value for key, value in values.items() if key in self.CONTROL_KEYS}
        secret = controls.get("DOCICH_BETA_CONTROL_SECRET") or os.environ.get("DOCICH_BETA_CONTROL_SECRET")
        forbidden = {
            values.get(key) or os.environ.get(key)
            for key in self.FORBIDDEN_SECRET_KEYS
        }
        if secret and secret in {value for value in forbidden if value}:
            raise CornerExecutionError("Tsuitate control secret must not reuse WebUI credentials")
        missing = object()
        previous = {key: os.environ.get(key, missing) for key in controls}
        os.environ.update(controls)
        try:
            yield
        finally:
            for key, value in previous.items():
                if value is missing:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    def eligible(self):
        with self.runtime_environment():
            return self.manager.eligible()

    def observations(self):
        return iter(self.manager.observations())

    def run(self, request):
        # The capability must cover the whole match, not just eligibility: the
        # manager calls status/start/stop from this process, and the view's own
        # tmux session env is built from this process during the switch.
        with self.runtime_environment():
            return self.manager.run_rotation(request["request_id"])

    def reconcile_failed_start(self, request_id, *, state_file=None):
        if state_file is not None and state_file != self.state_path.name:
            return False
        return self.manager.reconcile_failed_start(request_id)

    def settle_released_failure(self, request_id):
        return self.manager.settle_released_failure(request_id)

    def resources_released(self):
        return self.manager.resources_released()

    def recover_failed_restore(self):
        """Timer-safe restore replay owned by the common scheduler (#2199)."""
        runner = getattr(self.manager, "recover_failed_restore", None)
        return runner() if callable(runner) else None


class WeatherCornerAdapter:
    """Opt-in weather lifecycle through GameSwitch and the common program slot."""

    def __init__(self, g, corner):
        from .weather_corner import WeatherCornerManager
        from .weather_view import refresh_snapshot

        self.g, self.corner = g, corner
        audio_enabled = getattr(corner, "audio_enabled", False)
        audio_port = None
        if audio_enabled:
            from .soren_weather_audio import SorenWeatherAudioPort
            from .trading.soren_output import resolve_soren_root

            audio_port = SorenWeatherAudioPort(resolve_soren_root(g), g.state_dir)
        self.manager = WeatherCornerManager(
            g,
            duration_minutes=corner.duration_minutes,
            audio_enabled=audio_enabled,
            audio_port=audio_port,
            forecast_refresh=refresh_snapshot if getattr(corner, "fetch_on_start", False) else None,
        )
        self.state_path = self.manager.state_path

    def eligible(self):
        return self.manager.eligible()

    def observations(self):
        return iter(self.manager.observations())

    def run(self, request):
        return self.manager.run_rotation(request["request_id"])

    def reconcile_failed_start(self, request_id, *, state_file=None):
        if state_file is not None and state_file != self.state_path.name:
            return False
        return self.manager.reconcile_failed_start(request_id)

    def resources_released(self):
        return self.manager.resources_released()

    def recover_failed_restore(self):
        """Timer-safe restore replay owned by the common scheduler (#2199)."""
        runner = getattr(self.manager, "recover_failed_restore", None)
        return runner() if callable(runner) else None


class YosoCornerAdapter:
    """Bounded 予想王 leaderboard display through the shared slot (auto rotation or manual queue)."""

    def __init__(self, g, corner):
        from .yoso_corner import DEFAULT_DURATION_MINUTES, YosoCornerManager
        from .yoso_view import VIEW_NAME

        if corner.game != VIEW_NAME or corner.live_eligible is not False:
            raise CornerExecutionError("Yoso identity/safety contract mismatch")
        self.g, self.corner = g, corner
        self.manager = YosoCornerManager(
            g,
            duration_minutes=(corner.duration_minutes
                              if corner.duration_minutes is not None
                              else DEFAULT_DURATION_MINUTES),
            audio_enabled=corner.audio_enabled,
        )
        self.state_path = self.manager.state_path

    def eligible(self):
        return self.manager.eligible()

    def observations(self):
        return iter(self.manager.observations())

    def run(self, request):
        return self.manager.run_rotation(request["request_id"])

    def reconcile_failed_start(self, request_id, *, state_file=None):
        if state_file is not None and state_file != self.state_path.name:
            return False
        return self.manager.reconcile_failed_start(request_id)

    def resources_released(self):
        return self.manager.resources_released()

    def recover_failed_restore(self):
        """Timer-safe restore replay owned by the common scheduler (#2199)."""
        runner = getattr(self.manager, "recover_failed_restore", None)
        return runner() if callable(runner) else None


class WatchStreakCornerAdapter:
    """Bounded 連続視聴ランキング display through the shared slot."""

    def __init__(self, g, corner):
        from .watch_streak_corner import DEFAULT_DURATION_MINUTES, WatchStreakCornerManager
        from .watch_streak_view import VIEW_NAME

        if corner.game != VIEW_NAME or corner.live_eligible is not False:
            raise CornerExecutionError("WatchStreak identity/safety contract mismatch")
        self.g, self.corner = g, corner
        self.manager = WatchStreakCornerManager(
            g,
            duration_minutes=(corner.duration_minutes
                              if corner.duration_minutes is not None
                              else DEFAULT_DURATION_MINUTES),
            audio_enabled=corner.audio_enabled,
        )
        self.state_path = self.manager.state_path

    def eligible(self):
        return self.manager.eligible()

    def observations(self):
        return iter(self.manager.observations())

    def run(self, request):
        return self.manager.run_rotation(request["request_id"])

    def reconcile_failed_start(self, request_id, *, state_file=None):
        if state_file is not None and state_file != self.state_path.name:
            return False
        return self.manager.reconcile_failed_start(request_id)

    def resources_released(self):
        return self.manager.resources_released()

    def recover_failed_restore(self):
        """Timer-safe restore replay owned by the common scheduler (#2199)."""
        runner = getattr(self.manager, "recover_failed_restore", None)
        return runner() if callable(runner) else None


class DoushiCornerAdapter:
    """Bounded 同志カード大賞 display through the shared slot.

    2026-10-15 オーナー承認で auto-rotation の対象（manual_only なし）。表示は
    15 秒 × 4 ページ、上限は ``doushi_corner.DEFAULT_DURATION_MINUTES``（2分）。
    """

    def __init__(self, g, corner):
        from .doushi_corner import DEFAULT_DURATION_MINUTES, DoushiCornerManager
        from .doushi_view import VIEW_NAME

        if corner.game != VIEW_NAME or corner.live_eligible is not False:
            raise CornerExecutionError("Doushi identity/safety contract mismatch")
        self.g, self.corner = g, corner
        self.manager = DoushiCornerManager(
            g,
            duration_minutes=(corner.duration_minutes
                              if corner.duration_minutes is not None
                              else DEFAULT_DURATION_MINUTES),
            audio_enabled=corner.audio_enabled,
        )
        self.state_path = self.manager.state_path

    def eligible(self):
        return self.manager.eligible()

    def observations(self):
        return iter(self.manager.observations())

    def run(self, request):
        return self.manager.run_rotation(request["request_id"])

    def reconcile_failed_start(self, request_id, *, state_file=None):
        if state_file is not None and state_file != self.state_path.name:
            return False
        return self.manager.reconcile_failed_start(request_id)

    def settle_released_failure(self, request_id):
        return self.manager.settle_released_failure(request_id)

    def resources_released(self):
        return self.manager.resources_released()


class PuyoCornerAdapter:
    """Bounded 連鎖パズル対戦 self-play view through the shared slot.

    Read-only display of one played offline match (Issue #698, default
    disabled and manual_only). No audio, no fetch and no live_eligible run.
    """

    def __init__(self, g, corner):
        from .puyo_program import DEFAULT_DURATION_MINUTES, PuyoProgramManager
        from .puyo_view import VIEW_NAME

        if corner.game != VIEW_NAME or corner.live_eligible is not False:
            raise CornerExecutionError("Puyo identity/safety contract mismatch")
        self.g, self.corner = g, corner
        self.manager = PuyoProgramManager(
            g,
            duration_minutes=(corner.duration_minutes
                              if corner.duration_minutes is not None
                              else DEFAULT_DURATION_MINUTES),
            audio_enabled=(corner.audio_enabled if type(corner.audio_enabled) is bool
                           else False),
        )
        self.state_path = self.manager.state_path

    def eligible(self):
        return self.manager.eligible()

    def observations(self):
        return iter(self.manager.observations())

    def run(self, request):
        return self.manager.run_rotation(request["request_id"])

    def reconcile_failed_start(self, request_id, *, state_file=None):
        if state_file is not None and state_file != self.state_path.name:
            return False
        return self.manager.reconcile_failed_start(request_id)

    def settle_released_failure(self, request_id):
        return self.manager.settle_released_failure(request_id)

    def resources_released(self):
        return self.manager.resources_released()


class TrpgCornerAdapter:
    """Bounded participatory TRPG / murder-mystery view through the shared slot.

    Manual-only; the catalog's audio opt-in is passed to the lifecycle owner.
    """

    def __init__(self, g, corner):
        from .trpg_program import DEFAULT_DURATION_MINUTES, TrpgProgramManager
        from .trpg_session import default_poll_client_factory
        from .trpg_view import VIEW_NAME

        if corner.game != VIEW_NAME or corner.live_eligible is not False:
            raise CornerExecutionError("Trpg identity/safety contract mismatch")
        self.g, self.corner = g, corner
        self.manager = TrpgProgramManager(
            g,
            duration_minutes=(corner.duration_minutes
                              if corner.duration_minutes is not None
                              else DEFAULT_DURATION_MINUTES),
            audio_enabled=corner.audio_enabled,
            poll_client_factory=default_poll_client_factory,
        )
        self.state_path = self.manager.state_path

    def eligible(self):
        return self.manager.eligible()

    def observations(self):
        return iter(self.manager.observations())

    def run(self, request):
        return self.manager.run_rotation(request["request_id"])

    def reconcile_failed_start(self, request_id, *, state_file=None):
        if state_file is not None and state_file != self.state_path.name:
            return False
        return self.manager.reconcile_failed_start(request_id)

    def settle_released_failure(self, request_id):
        return self.manager.settle_released_failure(request_id)

    def resources_released(self):
        return self.manager.resources_released()


class MysteryCornerAdapter:
    """Bounded AI探偵ミステリー case session through the shared slot.

    One deterministic case per slot: viewers pick investigation actions via
    Twitch polls and wager on the culprit with a channel-point prediction.
    The engine owns the solution; this adapter only owns the lifecycle.
    """

    def __init__(self, g, corner):
        from .mystery_corner import (
            DEFAULT_DURATION_MINUTES,
            MAX_DURATION_MINUTES,
            MysteryCornerManager,
            default_status_overlay_control,
        )
        from .mystery_view import VIEW_NAME

        if corner.game != VIEW_NAME or corner.live_eligible is not False:
            raise CornerExecutionError("Mystery identity/safety contract mismatch")
        self.g, self.corner = g, corner
        self.manager = MysteryCornerManager(
            g,
            duration_minutes=(corner.duration_minutes
                              if corner.duration_minutes is not None
                              else DEFAULT_DURATION_MINUTES),
            audio_enabled=corner.audio_enabled,
            status_overlay_control=default_status_overlay_control(g),
        )
        if self.manager.duration_minutes > MAX_DURATION_MINUTES:
            raise CornerExecutionError("Mystery duration exceeds the reviewed bound")
        self.state_path = self.manager.state_path

    def eligible(self):
        return self.manager.eligible()

    def observations(self):
        return iter(self.manager.observations())

    def run(self, request):
        return self.manager.run_rotation(request["request_id"])

    def reconcile_failed_start(self, request_id, *, state_file=None):
        if state_file is not None and state_file != self.state_path.name:
            return False
        return self.manager.reconcile_failed_start(request_id)

    def settle_released_failure(self, request_id):
        return self.manager.settle_released_failure(request_id)

    def resources_released(self):
        return self.manager.resources_released()


class LawSimCornerAdapter:
    """Bounded 共産主義法律シミュレーター display through the shared slot.

    Same shape as doushi: speech is an opt-in via audio_enabled (lawsim_narration).
    """

    def __init__(self, g, corner):
        from .lawsim_corner import (
            DEFAULT_DURATION_MINUTES,
            LawSimCornerManager,
            default_status_overlay_control,
        )
        from .lawsim_view import VIEW_NAME

        if corner.game != VIEW_NAME or corner.live_eligible is not False:
            raise CornerExecutionError("LawSim identity/safety contract mismatch")
        if type(corner.audio_enabled) is not bool:
            raise CornerExecutionError("LawSim corner requires a boolean audio_enabled")
        self.audio_enabled = corner.audio_enabled
        self.g, self.corner = g, corner
        self.manager = LawSimCornerManager(
            g,
            duration_minutes=(corner.duration_minutes
                              if corner.duration_minutes is not None
                              else DEFAULT_DURATION_MINUTES),
            audio_enabled=self.audio_enabled,
            status_overlay_control=default_status_overlay_control(g),
        )
        self.state_path = self.manager.state_path

    def eligible(self):
        return self.manager.eligible()

    def observations(self):
        return iter(self.manager.observations())

    def run(self, request):
        return self.manager.run_rotation(request["request_id"])

    def reconcile_failed_start(self, request_id, *, state_file=None):
        if state_file is not None and state_file != self.state_path.name:
            return False
        return self.manager.reconcile_failed_start(request_id)

    def settle_released_failure(self, request_id):
        return self.manager.settle_released_failure(request_id)

    def resources_released(self):
        return self.manager.resources_released()


class JijiNewsCornerAdapter:
    """Bounded 時事ニュースコーナー display through the shared program slot."""

    def __init__(self, g, corner):
        from .jiji_news_corner import DEFAULT_DURATION_MINUTES, JijiNewsCornerManager, MAX_DURATION_MINUTES
        from .jiji_news_view import VIEW_NAME

        if corner.game != VIEW_NAME or corner.live_eligible is not False:
            raise CornerExecutionError("JijiNews identity/safety contract mismatch")
        if type(corner.audio_enabled) is not bool:
            raise CornerExecutionError("JijiNews corner requires a boolean audio_enabled")
        duration = corner.duration_minutes if corner.duration_minutes is not None else DEFAULT_DURATION_MINUTES
        if type(duration) is not int or not 1 <= duration <= MAX_DURATION_MINUTES:
            raise CornerExecutionError("JijiNews duration exceeds the reviewed bound")
        self.g, self.corner = g, corner
        self.manager = JijiNewsCornerManager(
            g,
            duration_minutes=duration,
            audio_enabled=corner.audio_enabled,
        )
        self.state_path = self.manager.state_path

    def eligible(self):
        return self.manager.eligible()

    def observations(self):
        return iter(self.manager.observations())

    def run(self, request):
        return self.manager.run_rotation(request["request_id"])

    def reconcile_failed_start(self, request_id, *, state_file=None):
        if state_file is not None and state_file != self.state_path.name:
            return False
        return self.manager.reconcile_failed_start(request_id)

    def settle_released_failure(self, request_id):
        return self.manager.settle_released_failure(request_id)

    def resources_released(self):
        return self.manager.resources_released()

    def recover_failed_restore(self):
        runner = getattr(self.manager, "recover_failed_restore", None)
        return runner() if callable(runner) else None


class NewCornerAdapter:
    """Bounded new_corner_runtime view through the shared slot (#5584).

    One data-driven adapter for every corner registered in ``CORNER_SPECS``:
    the catalog row's ``id`` selects the runtime spec and ``<id>-view`` the
    program view. Real-material collection and ``CORNER:*`` generation happen
    in the program adapter's preflight (fail-closed) behind
    ``DOCICH_NEW_CORNER_ENABLED`` — while the flag is off this adapter stays
    ineligible and existing rotation behaviour is unchanged.
    """

    def __init__(self, g, corner):
        from .new_corner_manager import DEFAULT_DURATION_MINUTES, NewCornerManager
        from .new_corner_view import view_name_for

        view_name = view_name_for(corner.id)
        if corner.game != view_name or corner.live_eligible is not False:
            raise CornerExecutionError("NewCorner identity/safety contract mismatch")
        if type(corner.audio_enabled) is not bool:
            raise CornerExecutionError("NewCorner corner requires a boolean audio_enabled")
        if type(corner.production_enabled) is not bool:
            raise CornerExecutionError("NewCorner corner requires a boolean production_enabled")
        self.audio_enabled = corner.audio_enabled
        self.g, self.corner = g, corner
        self.manager = NewCornerManager(
            g,
            corner.id,
            duration_minutes=(corner.duration_minutes
                              if corner.duration_minutes is not None
                              else DEFAULT_DURATION_MINUTES),
            audio_enabled=self.audio_enabled,
            production_corner_enabled=corner.production_enabled,
        )
        self.state_path = self.manager.state_path

    def eligible(self):
        return self.manager.eligible()

    def observations(self):
        return iter(self.manager.observations())

    def run(self, request):
        return self.manager.run_rotation(request["request_id"])

    def reconcile_failed_start(self, request_id, *, state_file=None):
        if state_file is not None and state_file != self.state_path.name:
            return False
        return self.manager.reconcile_failed_start(request_id)

    def settle_released_failure(self, request_id):
        return self.manager.settle_released_failure(request_id)

    def resources_released(self):
        return self.manager.resources_released()


class KenbunCornerAdapter:
    """One 見聞コーナー parent that delegates to a nested new-corner topic.

    A queued request may pin one nested view, and an interrupted retry keeps
    the topic already recorded for the same request.  A fresh automatic choice
    uses the oldest confirmed topic selection so every playable topic finishes
    a bounded round even when random request ids are unlucky.  Equal
    timestamps fall back to the monotonic selection sequence, and only a
    complete tie such as a fresh all-missing history uses the request id hash.
    Selection history is written before generation starts,
    because a topic whose production repeatedly fails must not remain the
    oldest forever and starve the rest.  The concrete NewCornerManager still
    owns the shared ``new_corner.json`` file and GameSwitch lifecycle.
    """

    def __init__(self, g, corner, *, clock=time.time):
        from .new_corner_manager import DEFAULT_DURATION_MINUTES, STATE_FILENAME
        from .new_corner_runtime import CORNER_SPECS
        from .new_corner_view import view_name_for

        valid = {view_name_for(corner_id): corner_id for corner_id in CORNER_SPECS}
        if (corner.id != "kenbun" or corner.game != "kenbun"
                or not corner.games or any(game not in valid for game in corner.games)
                or len(set(corner.games)) != len(corner.games)
                or corner.live_eligible is not False):
            raise CornerExecutionError("Kenbun identity/safety contract mismatch")
        if type(corner.audio_enabled) is not bool:
            raise CornerExecutionError("Kenbun corner requires a boolean audio_enabled")
        if type(corner.production_enabled) is not bool:
            raise CornerExecutionError("Kenbun corner requires a boolean production_enabled")
        self.g, self.corner = g, corner
        self.clock = clock
        self.audio_enabled = corner.audio_enabled
        self.duration_minutes = (corner.duration_minutes
                                 if corner.duration_minutes is not None
                                 else DEFAULT_DURATION_MINUTES)
        self.corner_ids = {game: valid[game] for game in corner.games}
        self.state_path = Path(g.state_dir) / STATE_FILENAME
        self._managers = {}
        self.manager = _KenbunManagerFacade(self)

    def _manager_for_game(self, game):
        if game not in self.corner_ids:
            raise CornerExecutionError("requested game is outside the kenbun corner")
        manager = self._managers.get(game)
        if manager is None:
            from .new_corner_manager import NewCornerManager

            manager = NewCornerManager(
                self.g,
                self.corner_ids[game],
                duration_minutes=self.duration_minutes,
                audio_enabled=self.audio_enabled,
                production_corner_enabled=self.corner.production_enabled,
            )
            self._managers[game] = manager
        return manager

    def _paused(self, game):
        return (Path(self.g.state_dir) / "corners" / f"{game}.paused").exists()

    def _state(self):
        try:
            state = json.loads(self.state_path.read_text())
        except (OSError, ValueError):
            return {}
        return state if isinstance(state, dict) else {}

    def _candidates(self):
        return [game for game in self.corner.games
                if not self._paused(game) and self._manager_for_game(game).eligible()]

    def _record_topic_selection(self, game):
        from .kenbun_topic_history import KenbunTopicHistoryError, record_use

        try:
            record_use(self.g, self.corner.games, game, self.clock())
        except KenbunTopicHistoryError as exc:
            raise CornerExecutionError("kenbun topic selection history is not writable") from exc

    def _select_game(self, request_id, pinned=None):
        if not isinstance(request_id, str) or not request_id:
            raise CornerExecutionError("kenbun selection requires a request id")
        state = self._state()
        current = state.get("game")
        if pinned is not None:
            if pinned not in self.corner.games:
                raise CornerExecutionError("requested game is outside the kenbun corner")
            if state.get("rotation_request_id") == request_id and current == pinned:
                return pinned
            if pinned in self._candidates():
                self._record_topic_selection(pinned)
                return pinned
            raise CornerExecutionError("requested kenbun topic is not playable")
        if state.get("rotation_request_id") == request_id and current in self.corner.games:
            return current
        candidates = self._candidates()
        if not candidates:
            raise CornerExecutionError("no playable kenbun topic")
        if len(candidates) > 1 and current in self.corner.games:
            candidates = [game for game in candidates if game != current]
        if len(candidates) == 1:
            chosen = candidates[0]
        else:
            from .kenbun_topic_history import KenbunTopicHistoryError, load

            try:
                last_used = load(self.g, self.corner.games)
            except KenbunTopicHistoryError as exc:
                raise CornerExecutionError("kenbun topic selection history is invalid") from exc
            # Missing history is oldest.  Equal timestamps are ordered by the
            # monotonically increasing selection sequence, and the request-id
            # hash only separates entries that are identical in both (notably
            # a fresh install where every topic is still missing).  Confirming
            # any selection makes it newest immediately, so a repeatedly failing
            # generator cannot hold the oldest slot and starve the other topics.
            oldest_at = min(last_used.get(game, {}).get("at", -1.0) for game in candidates)
            oldest_candidates = [game for game in candidates
                                 if last_used.get(game, {}).get("at", -1.0) == oldest_at]
            oldest_sequence = min(last_used.get(game, {}).get("sequence", -1)
                                  for game in oldest_candidates)
            ordered_candidates = [game for game in oldest_candidates
                                  if last_used.get(game, {}).get("sequence", -1) == oldest_sequence]
            chosen = min(
                ordered_candidates,
                key=lambda game: hashlib.sha256(f"{request_id}:{game}".encode()).digest(),
            )
        self._record_topic_selection(chosen)
        return chosen

    def _owner_manager(self):
        game = self._state().get("game")
        if game not in self.corner.games:
            return None
        return self._manager_for_game(game)

    def eligible(self):
        return bool(self._candidates())

    def subgame_eligible(self, game):
        return game in self._candidates()

    def observations(self):
        state = self._state()
        if state.get("game") in self.corner.games:
            return iter([state])
        return iter(())

    def _record_topic_completion(self, game, request_id):
        """Best-effort durable proof that this selected topic finished.

        The fairness selection timestamp is deliberately written before
        generation, so it cannot double as broadcast evidence.  Once the
        delegated manager reports completion, only the matching shared owner
        state proves that this exact request/topic reached its completed
        restore path.  A history-write failure must not convert that already
        completed corner into a rotation failure and cause a duplicate run;
        the fixed stderr line leaves the observability loss visible instead.
        """
        state = self._state()
        if (state.get("rotation_request_id") != request_id
                or state.get("game") != game
                or state.get("status") != "completed"):
            return
        completed_at = state.get("completed_at")
        if type(completed_at) not in (int, float) or isinstance(completed_at, bool):
            return
        from .kenbun_topic_history import KenbunTopicHistoryError, record_completion

        try:
            record_completion(self.g, self.corner.games, game, completed_at)
        except KenbunTopicHistoryError:
            print("kenbun topic completion history was not recorded", file=sys.stderr)

    def run(self, request):
        game = self._select_game(request["request_id"], pinned=request.get("game"))
        result = self._manager_for_game(game).run_rotation(request["request_id"])
        if result == "completed":
            self._record_topic_completion(game, request["request_id"])
        return result

    def reconcile_failed_start(self, request_id, *, state_file=None):
        if state_file is not None and state_file != self.state_path.name:
            return False
        manager = self._owner_manager()
        return False if manager is None else manager.reconcile_failed_start(request_id)

    def settle_released_failure(self, request_id):
        manager = self._owner_manager()
        return False if manager is None else manager.settle_released_failure(request_id)

    def resources_released(self):
        manager = self._owner_manager()
        return True if manager is None else manager.resources_released()


class _KenbunManagerFacade:
    """Expose the shared-slot surface while delegating owner-specific actions."""

    def __init__(self, adapter):
        self._adapter = adapter
        self.state_path = adapter.state_path
        from .game_switch import GameSwitchStore

        self.store = GameSwitchStore(adapter.g.state_dir)

    def run_rotation(self, request_id):
        manager = self._adapter._owner_manager()
        if manager is None:
            raise CornerExecutionError("kenbun state has no owned topic")
        return manager.run_rotation(request_id)

    def stop(self):
        manager = self._adapter._owner_manager()
        if manager is None:
            return "not-active"
        return manager.stop()


ADAPTERS = {
    "game": GameCornerAdapter,
    "text_game": TextGameCornerAdapter,
    "meriken": MerikenCornerAdapter,
    "paper": PaperCornerAdapter,
    "nethack": NethackCornerAdapter,
    "weather": WeatherCornerAdapter,
    "tsuitate": TsuitateCornerAdapter,
    "yoso": YosoCornerAdapter,
    "watch_streak": WatchStreakCornerAdapter,
    "doushi": DoushiCornerAdapter,
    "puyo": PuyoCornerAdapter,
    "trpg": TrpgCornerAdapter,
    "mystery": MysteryCornerAdapter,
    "lawsim": LawSimCornerAdapter,
    "jiji_news": JijiNewsCornerAdapter,
    "newcorner": NewCornerAdapter,
    "kenbun": KenbunCornerAdapter,
    "research_paper": ResearchPaperCornerAdapter,
    "ai_civ_observer": AiCivObserverCornerAdapter,
}


def make_corner_adapter(g, corner):
    return ADAPTERS[corner.adapter](g, corner)


class CornerExecutionCoordinator:
    """One program-slot owner around adapter execution and game-switch receipts.

    GameSwitchCoordinator remains responsible for boundary, generation ownership,
    process/child stop verification, rollback, and the shared infrastructure.
    """
    def __init__(self, g, *, clock, sleep, wait_seconds=600):
        self.g, self.clock, self.sleep = g, clock, sleep
        self.wait_seconds = wait_seconds

    def execute(self, adapter, request):
        from .corner_boundary import program_slot, CornerWaitExpired
        from .game_switch import GameSwitchBusyError
        from contextlib import nullcontext
        try:
            with adapter.manager.store.lock(exclusive=False):
                canonical, _ = adapter.manager.store.canonical.load()
                # Queueing is allowed while draining; unsafe rollback/failure is not.
                if canonical.get("phase") not in {"idle", "ready", "draining"}:
                    raise CornerExecutionError("game-switch requires recovery")
        except GameSwitchBusyError:
            return "queued"
        try:
            environment = getattr(adapter, "runtime_environment", None)
            scope = environment(request) if callable(environment) else nullcontext()
            with scope:
                with program_slot(
                    self.g, adapter.state_path,
                    requested_at=request["selected_at"],
                    wait_deadline_ts=self.clock() + self.wait_seconds,
                    wait_boundary=True, sleep=self.sleep, now=self.clock,
                ):
                    # Dispatch the corner's own Hanjuku package.  A queued
                    # request names its corner (and, in newer records, the
                    # game); the configured adapter is the fallback.  A
                    # Non-family corner skips the call, which is what the
                    # original prepare_start did by returning early.
                    from .hanjuku_family import is_hanjuku, module
                    game = request.get('game')
                    if not isinstance(game, str):
                        game = request.get('corner')
                    if not isinstance(game, str):
                        game = getattr(getattr(adapter, 'corner', None), 'game', None)
                    if is_hanjuku(game):
                        module(game, 'hanjuku_resume').prepare_start(self.g, request)
                    return adapter.run(request)
        except CornerWaitExpired:
            return "queued"
