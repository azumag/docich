"""NetHack-specific coordinator behavior for long-running program sessions.

The legacy/agent observation contract stays the normal CLI adapter: the game
still runs in the generation-specific tmux session and ``docich obs/send`` see
exactly the same text terminal.  This coordinator specialization adds only the
lifecycle semantics needed by the NetHack corner:

* always launch the game with one stable ``-u`` player name so normal NetHack
  save files can be restored by the next runtime;
* before any coordinator switch/stop, use NetHack's normal ``S`` command and
  wait for both the game process window to exit and a newly-created/changed
  save file for that player to exist;
* fail closed if durable suspension cannot be verified.  The coordinator then
  keeps/rolls back the runtime rather than silently destroying an adventure.

This is normal NetHack save/restore, not explore-mode save scumming.  A normal
restore consumes the previous save file; the next program boundary creates a
new one.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import stat
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Mapping

from ..game_switch import DeadlineExceededError, ReadinessTimeoutError, atomic_write_json
from ..nethack_observation import normalize_tty
from ..nethack_spectator import BOARD_STYLES, DEFAULT_BOARD_STYLE
from ..nethack_tiles_supervisor import (
    PRESENTATION_WINDOW_WAIT_S,
    _proc_identity,
    presentation_window_pattern,
    stop_manifest_process_group,
)
from ..xkit import XKit
from .base import AdapterError
from .cli_game import (
    CliCoordinatorAdapter,
    cli_cols,
    cli_font,
    cli_font_size,
    cli_rows,
)

DEFAULT_PLAYER_NAME = "docich"
DEFAULT_SAVE_DIR = Path("/var/games/nethack/save")
NETHACK_OPTIONS_FILE = "nethackrc"
NETHACK_OPTIONS_TEXT = """OPTIONS=time,autopickup,pickup_types:$%,role:Valkyrie,race:human,gender:female,align:lawful
AUTOPICKUP_EXCEPTION="> corpse"
AUTOPICKUP_EXCEPTION="<lichen corpse"
AUTOPICKUP_EXCEPTION="<lizard corpse"
"""
BOUNDARY_RESULT_FILENAME = "nethack_boundary.json"
BOUNDARY_DIAG_FILENAME = "nethack_boundary_diag.json"
# #1015: bounded, sanitized observation for a refused cancel / timed-out save
# boundary. Fixed enums only -- never raw pane text, paths, tokens or argv.
CANCEL_REFUSAL_REASONS = frozenset(
    {
        "deadline_exceeded",
        "cancel_requested",
        "session_missing",
        "session_unowned",
        "process_target_absent",
        "process_window_ambiguous",
        "process_window_probe_failed",
        "capture_failed",
        "prompt_not_pending",
        "process_gone",
        "post_key_probe_failed",
        "post_key_capture_failed",
        "wait_timeout",
        "runtime_processes_gone",
    }
)
PROMPT_CLASSES = frozenset(
    {
        "save_prompt_pending",
        "save_confirmation",
        "character_creation",
        "dead_disclosure",
        "capture_failed",
        "unknown",
    }
)
# The outcome already recorded in ``nethack_boundary.json`` for this runtime.
# Needed because "the birth window is gone" is only safe to act on together
# with reviewed boundary evidence (#1015).
BOUNDARY_OUTCOMES = frozenset({"suspended", "ended", "unknown"})
TILES_MANIFEST_STATUSES = frozenset(
    {
        "starting",
        "tiles_active",
        "fallback_starting",
        "fallback_tty",
        "failed",
        "stopped",
        "cleanup_failed",
    }
)
_STALE_PRESENTATION_STATUSES = frozenset(
    {"starting", "ready", "presentation_failed", "cleanup_failed"}
)
_PLAYER_RE = re.compile(r"^[A-Za-z0-9_]{1,31}$")
_SAVE_CONFIRMATION_RE = re.compile(r"really\s+save\?\s*\[yn\]", re.IGNORECASE)
# The confirmation while it is still waiting for an answer: NetHack shows the
# default ``(n)`` and nothing after it.  Once an answer has been typed the line
# ends with that key, which is no longer something we may take back.
_SAVE_PROMPT_PENDING_RE = re.compile(
    r"^\s*really\s+save\?\s*\[yn\]\s*\(n\)\s*$", re.IGNORECASE | re.MULTILINE
)

# Character-creation prompts have no durable run to save: NetHack has not
# created an adventure yet.  The normal ``S`` boundary only succeeds after a
# fresh save file appears, which can never happen here, so a switch away from a
# game that never reached gameplay would otherwise wait until the deadline,
# fail closed, and leave the canonical active game stuck on NetHack.
#
# Do not include post-creation banners such as "Welcome to NetHack!": that
# message can remain visible after the map/status line exists, at which point
# an adventure has started and must use the normal durable save boundary.
_PREGAME_SCREEN_MARKERS = (
    "do you want a tutorial",
    "shall i pick",
    "pick a character",
    "pick a role",
    "pick a race",
    "pick an alignment",
    "pick a gender",
    "is this ok",
)


def _is_character_creation_screen(text: str) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in _PREGAME_SCREEN_MARKERS)


def _is_save_confirmation_screen(text: str) -> bool:
    return _SAVE_CONFIRMATION_RE.search(text) is not None


def _is_save_prompt_pending(text: str) -> bool:
    return _SAVE_PROMPT_PENDING_RE.search(text) is not None


def _procfs_available() -> bool:
    return Path("/proc").is_dir()


def _presentation_recorded_groups_absent(presentation: Mapping[str, object]) -> bool:
    """True only when every process group recorded by the presenter is gone."""
    if "groups" not in presentation:
        return True
    groups = presentation.get("groups")
    if not isinstance(groups, list) or len(groups) > 8:
        raise AdapterError("NetHack presentation process groupsが不正です")
    for pid in groups:
        if type(pid) is not int or pid <= 1:
            raise AdapterError("NetHack presentation process groupsが不正です")
        try:
            os.killpg(pid, 0)
        except ProcessLookupError:
            continue
        except OSError:
            return False
        return False
    return True


def _is_dead_disclosure_prompt(text: str) -> bool:
    """Only the observed death disclosure; never infer death from prose alone."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return bool(
        lines
        and lines[0] == "Do you want your possessions identified? [ynq] (n)"
        and re.search(r"^Dlvl:\d+\s+.*\bHP:0\(\d+\)", text, re.MULTILINE)
    )


def _is_more_prompt(text: str, *, cols: int = 80, rows: int = 24) -> bool:
    """True only for a pager wait, not for a question containing the marker."""
    if not text:
        return False
    try:
        return normalize_tty(text, cols=cols, rows=rows).prompt == "more"
    except Exception:
        return False


def _is_extended_command_prompt(text: str) -> bool:
    """True while NetHack's ``#`` text entry is open on the message row.

    The first terminal row is the message window; map corridors, also drawn as
    ``#``, start on the row below, so a leading ``#`` there is always the entry.
    """
    return text.split("\n", 1)[0].startswith("#")


# Escape only empties a half-typed entry; a second one closes it.  The brain may
# reopen the entry while the boundary waits, so allow a few rounds, not endless.
_EXTENDED_PROMPT_MAX_ESCAPES = 12


class NethackCoordinatorAdapter(CliCoordinatorAdapter):
    """CLI coordinator adapter with NetHack's suspend/resume boundary."""

    # NetHack is the only adapter currently permitted to discard a proven
    # stalled live game without a save.  The coordinator still requires the
    # exact source fence and a post-teardown zero-process proof; this marker
    # is an adapter opt-in, not authorization by itself.
    supports_stalled_abandonment = True

    def __init__(self, g, game, spec):
        # NetHack's program boundary is a safe save, even though legacy
        # observation/action remains the normal CLI adapter.
        lifecycle = replace(game.lifecycle, require_round_boundary=True)
        super().__init__(g, replace(game, lifecycle=lifecycle), spec)
        self.player_name, self.save_dir = self._load_nethack_settings(game)
        self.presentation_mode = self._load_presentation_mode(game)
        self.board_style = self._load_board_style(game)

    @staticmethod
    def _presentation_settings(game) -> Mapping[str, object]:
        raw = game.raw.get("nethack", {}) if isinstance(game.raw, dict) else {}
        if raw is None:
            raw = {}
        if not isinstance(raw, dict):
            raise AdapterError("[nethack] はtableである必要があります")
        presentation = raw.get("presentation", {})
        if presentation is None:
            presentation = {}
        if not isinstance(presentation, dict):
            raise AdapterError("[nethack.presentation] はtableである必要があります")
        return presentation

    @classmethod
    def _load_presentation_mode(cls, game) -> str:
        mode = cls._presentation_settings(game).get("mode", "tty")
        if not isinstance(mode, str) or mode not in {"tty", "tiles"}:
            raise AdapterError("nethack.presentation.mode は tty または tiles を指定してください")
        return mode

    @classmethod
    def _load_board_style(cls, game) -> str:
        board = cls._presentation_settings(game).get("board", DEFAULT_BOARD_STYLE)
        if not isinstance(board, str) or board not in BOARD_STYLES:
            raise AdapterError("nethack.presentation.board は 2d または 3d を指定してください")
        return board

    def _tiles_manifest_path(self) -> Path:
        return self.spec.runtime_dir / "nethack_tiles.json"

    def _presentation_path(self) -> Path:
        return self.spec.runtime_dir / "presentation.json"

    def _tiles_manifest(self) -> dict:
        path = self._tiles_manifest_path()
        try:
            raw = path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        except OSError as exc:
            raise AdapterError("NetHack tiles manifestを読めません") from exc
        try:
            value = json.loads(raw)
        except ValueError as exc:
            raise AdapterError("NetHack tiles manifestが不正です") from exc
        if not isinstance(value, dict):
            raise AdapterError("NetHack tiles manifestがobjectではありません")
        return value

    def _validate_tiles_manifest(self, value: dict) -> None:
        if (
            type(value.get("schema_version")) is not int
            or value.get("schema_version") != 1
            or type(value.get("generation")) is not int
            or value.get("runtime_id") != self.spec.runtime_id
            or value.get("generation") != self.spec.generation
            or value.get("adapter_session") != self.spec.adapter_session
            or value.get("game_window") != self.spec.game_window
        ):
            raise AdapterError("NetHack tiles manifest のruntime所有権が一致しません")
        if (
            not isinstance(value.get("status"), str)
            or value.get("status") not in TILES_MANIFEST_STATUSES
        ):
            raise AdapterError("NetHack tiles manifest statusが不正です")
        if (
            not isinstance(value.get("mode"), str)
            or value.get("mode") not in {"tiles", "tty"}
        ):
            raise AdapterError("NetHack tiles manifest modeが不正です")

    @staticmethod
    def _load_nethack_settings(game) -> tuple[str, Path]:
        raw = game.raw.get("nethack", {}) if isinstance(game.raw, dict) else {}
        if raw is None:
            raw = {}
        if not isinstance(raw, dict):
            raise AdapterError("[nethack] はtableである必要があります")
        player = raw.get("player_name", DEFAULT_PLAYER_NAME)
        if not isinstance(player, str) or _PLAYER_RE.fullmatch(player) is None:
            raise AdapterError(
                "nethack.player_name は1-31文字の英数字/underscoreで指定してください"
            )
        save_dir_raw = raw.get("save_dir", str(DEFAULT_SAVE_DIR))
        if not isinstance(save_dir_raw, str) or not save_dir_raw.strip():
            raise AdapterError("nethack.save_dir は絶対path文字列で指定してください")
        save_dir = Path(save_dir_raw)
        if not save_dir.is_absolute():
            raise AdapterError("nethack.save_dir は絶対pathで指定してください")
        return player, save_dir

    def _game_command(self) -> list[str]:
        command = super()._game_command()
        # A second player-name source makes resume identity ambiguous.  Keep
        # this contract in [nethack] and let -u override rc/env name options.
        if any(arg == "-u" or arg.startswith("-u") for arg in command[1:]):
            raise AdapterError("[cli].command に -u を含めず nethack.player_name を使用してください")
        if any(arg in {"-D", "-X"} for arg in command[1:]):
            raise AdapterError("NetHack corner はwizard/explore modeを使用できません")
        return [*command, "-u", self.player_name]

    def _options_path(self) -> Path:
        return self.spec.runtime_dir / NETHACK_OPTIONS_FILE

    def _write_options_file(self) -> None:
        # AUTOPICKUP_EXCEPTION is a config-file statement, not a comma-separated
        # OPTIONS token, so it cannot be represented in the NETHACKOPTIONS value
        # itself. NetHack accepts an absolute filename in that environment
        # variable; keep the generated file inside this runtime directory.
        self.spec.runtime_dir.mkdir(parents=True, exist_ok=True)
        path = self._options_path()
        path.write_text(NETHACK_OPTIONS_TEXT, encoding="utf-8")
        os.chmod(path, 0o600)

    def materialize_runtime(self, deadline: float, cancel) -> None:
        self._write_options_file()
        super().materialize_runtime(deadline, cancel)

    def _game_session_env(self) -> dict[str, str]:
        # NetHack hides the turn counter unless the time option is enabled;
        # turn-driven progress and watchdog logic depend on the visible T: field.
        # Restrict autopickup to gold/comestibles: unrestricted pickup collects
        # rocks, weapons and armour, quickly making an early hero too encumbered
        # to fight or flee. ``pickup_thrown`` (on by default) still recovers the
        # hero's own missiles even though weapons are excluded here. The config
        # file then excludes ordinary corpses (notably deadly cockatrice corpses)
        # while keeping non-rotting lichen/lizard corpses. Past runs repeatedly
        # starved as foodless Wizards or died in melee as weak roles; fix a
        # lawful Valkyrie through NetHack's normal character options: she starts
        # with food, armor and a melee weapon rather than depending on a
        # favourable random role.
        return {"NETHACKOPTIONS": str(self._options_path())}

    def _xterm_command(self) -> list[str]:
        if self.presentation_mode != "tiles":
            return super()._xterm_command()
        display = self.g.display
        if display.viewport_width <= 0 or display.viewport_height <= 0:
            raise AdapterError("tiles presentation にはdisplay viewportが必要です")
        window_title = f"docich-present-{self.spec.runtime_id}"
        supervisor = Path(__file__).resolve().parents[1] / "nethack_tiles_supervisor.py"
        presentation = Path(__file__).resolve().parents[1] / "presentation.py"
        return [
            sys.executable,
            str(presentation),
            "--display", display.name,
            "--title", window_title,
            "--x", str(display.viewport_x),
            "--y", str(display.viewport_y),
            "--width", str(display.viewport_width),
            "--height", str(display.viewport_height),
            "--viewer-wait-sec", str(int(PRESENTATION_WINDOW_WAIT_S)),
            "--window-pattern", presentation_window_pattern(window_title),
            "--rebind-window",
            "--runtime-state", str(self._presentation_path()),
            "--",
            sys.executable,
            str(supervisor),
            "--state-dir", str(Path(self.g.state_dir).resolve()),
            "--runtime-dir", str(self.spec.runtime_dir),
            "--manifest", str(self._tiles_manifest_path()),
            "--presentation-state", str(self._presentation_path()),
            "--runtime-id", str(self.spec.runtime_id),
            "--generation", str(self.spec.generation),
            "--adapter-session", str(self.spec.adapter_session),
            "--game-window", str(self.spec.game_window),
            "--cols", str(cli_cols(self.game)),
            "--rows", str(cli_rows(self.game)),
            "--font", cli_font(self.game),
            "--font-size", str(cli_font_size(self.game)),
            "--window-title", window_title,
            "--board-style", self.board_style,
        ]

    def preflight(self, deadline: float, cancel) -> None:
        super().preflight(deadline, cancel)
        self._check_active(deadline, cancel)
        if self.presentation_mode == "tiles":
            if self.g.display.viewport_width <= 0 or self.g.display.viewport_height <= 0:
                raise AdapterError("tiles presentation にはdisplay viewportが必要です")
            supervisor = Path(__file__).resolve().parents[1] / "nethack_tiles_supervisor.py"
            if not supervisor.is_file():
                raise AdapterError("NetHack tiles supervisor が見つかりません")
            prior = self._tiles_manifest()
            if prior:
                self._validate_tiles_manifest(prior)
                if prior.get("status") != "stopped" or prior.get("cleanup_complete") is not True:
                    raise AdapterError("previous NetHack tiles child cleanupが未確認です")
        if not self.save_dir.is_dir():
            raise AdapterError(f"NetHack save directory がありません: {self.save_dir}")
        try:
            next(self.save_dir.iterdir(), None)
        except OSError as exc:
            raise AdapterError("NetHack save directory を検査できません") from exc
        self._check_active(deadline, cancel)

    def _runtime_process_window_target(self) -> str | None:
        """Resolve the birth window which owns the actual NetHack process.

        A healthy coordinator CLI runtime always has the named presentation
        window.  Therefore an empty/torn window listing is never interpreted
        as a real game end: that would turn a tmux probe failure into false
        success.  With the presentation window present, no remaining birth
        window means the NetHack process has genuinely ended.

        Since Issue #4344 the birth window is a persistent launch shell that
        outlives NetHack: after a death or a save the window stays, back at a
        shell prompt and renamed by tmux.  Treating that window as the live
        game wedged every boundary on a corpse (docich#5708: cancel refused
        with ``prompt_not_pending`` forever).  So a birth window that is
        *proven* to run nothing but its launch shell
        (``_birth_window_only_launch_shell``) also means the process ended.
        An unprovable check keeps returning the window, as before.
        """
        names = self.tmux.list_windows()
        if not names:
            raise AdapterError("NetHack runtime window一覧を取得できません")
        if self.spec.game_window not in names:
            raise AdapterError("NetHack presentation windowを確認できません")
        excluded = {self.spec.game_window, self.spec.agent_window}
        candidates = [name for name in names if name not in excluded]
        if not candidates:
            return None
        if len(candidates) != 1:
            raise AdapterError(
                f"NetHack runtime process windowを一意に特定できません: {candidates}"
            )
        target = f"{self.spec.adapter_session}:{candidates[0]}"
        if self._birth_window_only_launch_shell(target):
            return None
        return target

    def _birth_window_only_launch_shell(self, target: str) -> bool:
        """True only when ``target`` provably hosts nothing but its shell (#5708).

        Any missing capability, probe failure or unprovable proof is
        ``False`` -- i.e. the window keeps meaning "the game may still run",
        which is the conservative pre-#5708 reading.  Never sends a key.
        """
        probe = getattr(self.tmux, "pane_runs_only_launch_shell", None)
        if not callable(probe):
            return False
        try:
            return probe(target, self._ownership("adapter")) is True
        except Exception:  # noqa: BLE001 - an unprovable check is not an exit
            return False

    def _runtime_process_survivors(self) -> tuple[int, ...] | None:
        """NetHack death proof, including an operator-removed session (#5708).

        The generic proof walks the adapter session and therefore becomes
        unprovable exactly after the approved remediation drops that session.
        For NetHack, a strictly missing session may instead use the tmux
        ownership-tag scan for reparented leftovers.  Any missing capability,
        live-session ambiguity or probe failure stays ``None`` (fail closed).
        """
        try:
            if not self.tmux.session_target_exists(self.spec.adapter_session):
                probe = getattr(
                    self.tmux, "owned_processes_alive_after_session_loss", None
                )
                if not callable(probe):
                    return None
                return probe(self._ownership("adapter"))
        except Exception:  # noqa: BLE001 - an unprovable check fails closed
            return None
        return super()._runtime_process_survivors()

    def readiness(self, deadline: float, cancel) -> None:
        if self.presentation_mode != "tiles":
            return super().readiness(deadline, cancel)
        # Keep the existing game/session/ownership checks and require both the
        # fixed outer presenter and this generation's supervisor handshake.
        self._check_active(deadline, cancel)
        if not self.tmux.session_target_exists(self.spec.adapter_session):
            raise ReadinessTimeoutError("adapter sessionがありません")
        self._verify_session_ownership()
        game_target = self._game_window_target()
        if not self.tmux.window_target_exists(game_target):
            raise ReadinessTimeoutError("game windowがありません")
        self._verify_window_ownership(game_target, "game")
        states = self.tmux.pane_states_checked(self.spec.adapter_session)
        if any(pane.dead for pane in states):
            raise ReadinessTimeoutError("paneがdeadです")
        self.tmux.capture_pane_checked(self.spec.adapter_session)
        presenter = XKit(self.g.display.name)
        pattern = presentation_window_pattern(f"docich-present-{self.spec.runtime_id}")
        while True:
            self._check_active(deadline, cancel)
            if not self.tmux.session_target_exists(self.spec.adapter_session):
                raise ReadinessTimeoutError("adapter sessionがありません")
            self._verify_session_ownership()
            self._verify_window_ownership(game_target, "game")
            game_states = self.tmux.pane_states_checked(game_target)
            if any(pane.dead for pane in game_states):
                raise ReadinessTimeoutError("game window paneがdeadです")
            manifest = self._tiles_manifest()
            if manifest:
                self._validate_tiles_manifest(manifest)
                status = manifest.get("status")
                if status in {"failed", "stopped", "cleanup_failed"}:
                    raise ReadinessTimeoutError(f"NetHack tiles presentation is {status}")
                if status in {"tiles_active", "fallback_tty"}:
                    if status == "tiles_active" and (
                        manifest.get("mode") != "tiles"
                        or type(manifest.get("browser_pid")) is not int
                        or type(manifest.get("frame_port")) is not int
                        or not 1 <= manifest["frame_port"] <= 65535
                    ):
                        raise AdapterError("NetHack tiles readiness handshakeが不正です")
                    if status == "fallback_tty" and (
                        manifest.get("mode") != "tty"
                        or type(manifest.get("tty_pid")) is not int
                    ):
                        raise AdapterError("NetHack TTY fallback handshakeが不正です")
                    if presenter.find_window(pattern, timeout=0.1) is not None:
                        return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ReadinessTimeoutError("NetHack tiles presentationの準備がタイムアウトしました")
            if cancel is not None and cancel.wait(min(0.2, remaining)):
                raise DeadlineExceededError("adapter call はcancelされました")
            if cancel is None:
                time.sleep(min(0.2, remaining))

    def alive(self, deadline: float, cancel) -> bool:
        if not super().alive(deadline, cancel):
            return False
        if self.presentation_mode != "tiles":
            return True
        target = self._game_window_target()
        if not self.tmux.window_target_exists(target):
            return False
        self._verify_window_ownership(target, "game")
        if any(pane.dead for pane in self.tmux.pane_states_checked(target)):
            return False
        manifest = self._tiles_manifest()
        if not manifest:
            return False
        self._validate_tiles_manifest(manifest)
        status = manifest.get("status")
        if status == "tiles_active":
            return (
                manifest.get("mode") == "tiles"
                and type(manifest.get("browser_pid")) is int
                and type(manifest.get("frame_port")) is int
                and 1 <= manifest["frame_port"] <= 65535
            )
        if status == "fallback_tty":
            return manifest.get("mode") == "tty" and type(manifest.get("tty_pid")) is int
        return False

    def cleanup_runtime(self, deadline: float, cancel) -> None:
        if self.presentation_mode != "tiles":
            return super().cleanup_runtime(deadline, cancel)
        prior = self._tiles_manifest()
        if prior:
            self._validate_tiles_manifest(prior)
        super().cleanup_runtime(deadline, cancel)
        shutdown_confirmed = False
        next_shutdown_scan_at = float("-inf")
        while True:
            self._check_active(deadline, cancel)
            manifest = self._tiles_manifest()
            presentation = self._read_presentation_state()
            now = time.monotonic()
            status = presentation.get("status")
            if status == "stopped":
                shutdown_confirmed = True
            elif status in _STALE_PRESENTATION_STATUSES:
                if not _presentation_recorded_groups_absent(presentation):
                    shutdown_confirmed = False
                elif now >= next_shutdown_scan_at:
                    shutdown_confirmed = self._presentation_shutdown_confirmed(
                        presentation, deadline=deadline, cancel=cancel
                    )
                    next_shutdown_scan_at = now + 0.5
            else:
                shutdown_confirmed = False
            if not manifest:
                if prior:
                    raise AdapterError("NetHack tiles ownership manifestがcleanup中に消失しました")
                if not presentation:
                    return
                if shutdown_confirmed:
                    return
            else:
                self._validate_tiles_manifest(manifest)
            if (
                manifest
                and manifest.get("status") in {"stopped", "cleanup_failed"}
                and manifest.get("cleanup_complete") is True
                and manifest.get("browser_pid") is None
                and manifest.get("tty_pid") is None
                and shutdown_confirmed
            ):
                return
            if manifest and manifest.get("cleanup_complete") is not True:
                owner_alive = self._tiles_supervisor_alive(manifest)
                if owner_alive is False:
                    manifest = self._resume_orphaned_tiles_cleanup(
                        manifest, deadline=deadline, cancel=cancel
                    )
                    if shutdown_confirmed:
                        presentation = self._read_presentation_state()
                        if self._presentation_shutdown_confirmed(
                            presentation, deadline=deadline, cancel=cancel
                        ):
                            self._finish_orphaned_tiles_cleanup(
                                manifest, deadline=deadline, cancel=cancel
                            )
                            return
            if time.monotonic() >= deadline:
                raise ReadinessTimeoutError("NetHack tiles child cleanupが確認できません")
            time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))

    def _presentation_shutdown_confirmed(
        self,
        presentation: Mapping[str, object],
        *,
        deadline: float,
        cancel,
    ) -> bool:
        """True only with the presenter's normal or proven-stale shutdown evidence."""
        status = presentation.get("status")
        if status == "stopped":
            return True
        if status not in _STALE_PRESENTATION_STATUSES:
            return False
        if not _presentation_recorded_groups_absent(presentation):
            return False
        return self.runtime_processes_gone(deadline, cancel) is True

    def _tiles_supervisor_alive(self, manifest: dict) -> bool | None:
        """Return liveness only when the manifest records a verifiable owner."""
        owner_pid = manifest.get("owner_pid")
        owner_start_ticks = manifest.get("owner_start_ticks")
        if (
            type(owner_pid) is not int or owner_pid <= 1
            or type(owner_start_ticks) is not int or owner_start_ticks <= 0
        ):
            return None
        if not _procfs_available():
            return None
        identity = _proc_identity(owner_pid)
        if identity is None:
            return False
        if not identity:
            return None
        return identity.get("start_ticks") == owner_start_ticks

    def _resume_orphaned_tiles_cleanup(
        self,
        manifest: dict,
        *,
        deadline: float,
        cancel,
    ) -> dict:
        """Recover only browser/TTY groups pinned to this runtime and epoch."""
        self._validate_tiles_manifest(manifest)
        epoch = manifest.get("presentation_epoch")
        if not isinstance(epoch, str) or re.fullmatch(r"p-[0-9a-f]{32}", epoch) is None:
            raise AdapterError("NetHack tiles presentation epochを確認できません")
        changed = False
        for prefix in ("browser", "tty"):
            pid = manifest.get(f"{prefix}_pid")
            start_ticks = manifest.get(f"{prefix}_start_ticks")
            pgid = manifest.get(f"{prefix}_pgid")
            saved_members = manifest.get(f"{prefix}_members")
            if pid is None:
                if start_ticks is not None or pgid is not None or saved_members is not None:
                    raise AdapterError("NetHack tiles child processの所有情報が不整合です")
                continue
            self._check_active(deadline, cancel)
            if not stop_manifest_process_group(
                pid,
                start_ticks,
                pgid,
                deadline=deadline,
                saved_members=saved_members,
                cancel=cancel,
            ):
                self._check_active(deadline, cancel)
                raise AdapterError("NetHack tiles child processの所有権を再確認できません")
            manifest[f"{prefix}_pid"] = None
            manifest[f"{prefix}_start_ticks"] = None
            manifest[f"{prefix}_pgid"] = None
            manifest[f"{prefix}_members"] = None
            changed = True
        if changed:
            manifest["status"] = "cleanup_failed"
            manifest["cleanup_complete"] = False
            self._check_active(deadline, cancel)
            atomic_write_json(self._tiles_manifest_path(), manifest)
        return manifest

    def _finish_orphaned_tiles_cleanup(
        self,
        manifest: dict,
        *,
        deadline: float,
        cancel,
    ) -> None:
        """Publish complete only after both private groups and presenter stop."""
        for prefix in ("browser", "tty"):
            if manifest.get(f"{prefix}_pid") is not None:
                raise AdapterError("NetHack tiles child process cleanupが未完了です")
        profile = self.spec.runtime_dir / "nethack-tiles-profile"
        try:
            info = profile.lstat()
        except FileNotFoundError:
            pass
        except OSError as exc:
            raise AdapterError("NetHack tiles browser profile cleanupを確認できません") from exc
        else:
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                raise AdapterError("NetHack tiles browser profileの所有パスが不正です")
            try:
                self._check_active(deadline, cancel)
                shutil.rmtree(profile)
            except OSError as exc:
                raise AdapterError("NetHack tiles browser profile cleanupに失敗しました") from exc
        manifest["frame_port"] = None
        manifest["status"] = "stopped"
        manifest["cleanup_complete"] = True
        self._check_active(deadline, cancel)
        atomic_write_json(self._tiles_manifest_path(), manifest)

    def _read_presentation_state(self) -> dict:
        try:
            value = json.loads(self._presentation_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}

    def _save_name_matches_player(self, name: str) -> bool:
        # Unix NetHack save files are named ``<uid><player>``; an optional
        # compression suffix may be present while the save is at rest.  A
        # plain substring match can incorrectly treat another player's save
        # such as ``1000otherdocich`` as proof that this run was suspended.
        player = re.escape(self.player_name)
        return re.fullmatch(
            rf"\d+{player}(?:\.[A-Za-z0-9]+)?",
            name,
            flags=re.IGNORECASE,
        ) is not None

    def _matching_save_files(self) -> tuple[Path, ...]:
        try:
            entries = tuple(self.save_dir.iterdir())
        except OSError as exc:
            raise AdapterError("NetHack save directory を検査できません") from exc
        return tuple(
            entry
            for entry in entries
            if entry.is_file() and self._save_name_matches_player(entry.name)
        )

    def can_restore_stopped_runtime(self, deadline: float, cancel) -> bool:
        """Refuse rollback launches without a restore-only launcher contract.

        Save names/size (even a structurally valid save) cannot prove that the
        normal launcher will resume: NetHack may reject the save and fall back
        to creating a new hero. Until launch can enforce continuation only,
        a stopped adventure requires operator recovery. Living-runtime
        rollback and explicit starts do not use this gate.
        """
        self._check_active(deadline, cancel)
        return False

    def _save_signatures(self) -> dict[str, tuple[int, int]]:
        signatures: dict[str, tuple[int, int]] = {}
        for path in self._matching_save_files():
            try:
                stat = path.stat()
            except OSError as exc:
                raise AdapterError("NetHack save fileを検査できません") from exc
            signatures[path.name] = (stat.st_mtime_ns, stat.st_size)
        return signatures

    def _new_or_changed_save(
        self, before: dict[str, tuple[int, int]]
    ) -> Path | None:
        candidates: list[tuple[int, Path]] = []
        for path in self._matching_save_files():
            try:
                stat = path.stat()
            except OSError as exc:
                raise AdapterError("NetHack save fileを検査できません") from exc
            signature = (stat.st_mtime_ns, stat.st_size)
            if before.get(path.name) != signature:
                candidates.append((stat.st_mtime_ns, path))
        if not candidates:
            return None
        return max(candidates, key=lambda item: item[0])[1]

    def _write_boundary_result(
        self,
        request_id: str,
        *,
        outcome: str,
        save_file: Path | None = None,
    ) -> None:
        payload: dict[str, object] = {
            "schema_version": 1,
            "request_id": request_id,
            "game": self.spec.game,
            "runtime_id": self.spec.runtime_id,
            "generation": self.spec.generation,
            "player_name": self.player_name,
            "outcome": outcome,
            "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
        }
        if save_file is not None:
            # Do not persist host layout beyond the already configured save
            # directory; the basename is sufficient for operator diagnostics.
            payload["save_file"] = save_file.name
        atomic_write_json(self.spec.runtime_dir / BOUNDARY_RESULT_FILENAME, payload)

    def _record_ended_process_boundary(self, request_id: str) -> str:
        """Record the terminal boundary of a NetHack process that already ended.

        Shared by ``request_round_boundary`` and ``cancel_round_boundary`` so
        both paths classify the same evidence identically.  A player/agent may
        have used NetHack's normal save command: any matching save is kept as a
        suspension (the newest one).  Stale saves are not expected here because
        a normal restore consumes the previous save file, and no pre-``S``
        baseline exists when the cancel runs in a different process.  Without a
        save this is a terminal boundary (death/quit/ascension is classified
        later).  Raises when the evidence cannot be read or written.
        """
        existing = self._matching_save_files()
        save_file = None
        if existing:
            try:
                save_file = max(existing, key=lambda path: path.stat().st_mtime_ns)
            except OSError as exc:
                raise AdapterError("NetHack save fileを検査できません") from exc
        outcome = "suspended" if save_file is not None else "ended"
        self._write_boundary_result(request_id, outcome=outcome, save_file=save_file)
        return outcome

    def _boundary_wait_check(self, deadline: float, cancel) -> None:
        if cancel is not None and cancel.is_set():
            self._record_boundary_diag(
                "wait",
                reason="cancel_requested",
                process_target_present=None,
                process_alive=None,
                prompt_class="unknown",
                save_signature_changed=None,
            )
            raise DeadlineExceededError("NetHack save boundaryはcancelされました")
        if time.monotonic() >= deadline:
            self._record_boundary_diag(
                "wait",
                reason="wait_timeout",
                process_target_present=None,
                process_alive=None,
                prompt_class="unknown",
                save_signature_changed=self._save_signature_changed(),
            )
            raise ReadinessTimeoutError("NetHackの安全なsave終了を確認できませんでした")

    @staticmethod
    def _classify_prompt(text: str) -> str:
        """Map observed pane text onto a fixed enum. Never returns pane text."""
        if not text:
            return "unknown"
        if _is_save_prompt_pending(text):
            return "save_prompt_pending"
        if _is_save_confirmation_screen(text):
            return "save_confirmation"
        if _is_character_creation_screen(text):
            return "character_creation"
        if _is_dead_disclosure_prompt(text):
            return "dead_disclosure"
        return "unknown"

    def _save_signature_changed(self) -> bool | None:
        """Whether a save differs from the signature taken at boundary start.

        ``None`` means "unknown": either the wait never recorded a baseline
        (a different driver sent ``S``) or the save directory cannot be read
        right now. Unknown must never be reported as ``False``.
        """
        before = getattr(self, "_boundary_save_before", None)
        if before is None:
            return None
        try:
            return self._new_or_changed_save(before) is not None
        except AdapterError:
            return None

    def _classify_process_window_for_diag(self) -> str:
        """Classify the birth-window probe for diagnostics only (#1015).

        Returns one of ``present`` / ``absent`` / ``ambiguous`` / ``probe_failed``.
        This never feeds the fail-closed decision -- the caller already
        refused -- it only labels *why* the reviewed resolver could not give a
        target.
        """
        try:
            names = self.tmux.list_windows()
        except Exception:
            return "probe_failed"
        if not names:
            return "probe_failed"
        if getattr(self.spec, "game_window", None) not in names:
            return "probe_failed"
        excluded = {
            getattr(self.spec, "game_window", None),
            getattr(self.spec, "agent_window", None),
        }
        candidates = [name for name in names if name not in excluded]
        if not candidates:
            return "absent"
        if len(candidates) != 1:
            return "ambiguous"
        return "present"

    def _recorded_boundary_outcome(self) -> str:
        """Outcome already durably recorded for this runtime, else ``unknown``.

        Read-only and best effort: a missing/unreadable file is ``unknown``,
        never a success claim (#1015).
        """
        try:
            raw = (self.spec.runtime_dir / BOUNDARY_RESULT_FILENAME).read_text(
                encoding="utf-8"
            )
            data = json.loads(raw)
        except Exception:
            return "unknown"
        if not isinstance(data, dict):
            return "unknown"
        outcome = data.get("outcome")
        return outcome if outcome in ("suspended", "ended") else "unknown"

    def _record_boundary_diag(
        self,
        operation: str,
        *,
        reason: str,
        process_target_present: bool | None,
        process_alive: bool | None,
        prompt_class: str,
        save_signature_changed: bool | None,
        boundary_outcome: str | None = None,
        orphan_processes_present: int | None = None,
    ) -> None:
        """Best-effort bounded observation for owner-only diagnostics (#1015).

        Never raises and never writes pane text, paths or argv: a diagnostic
        failure must not change the fail-closed cancel decision. The whole
        body is guarded because fixtures and callers may carry a spec without
        a runtime directory at all.
        """
        try:
            if reason not in CANCEL_REFUSAL_REASONS or prompt_class not in PROMPT_CLASSES:
                return
            if boundary_outcome is None:
                boundary_outcome = self._recorded_boundary_outcome()
            if boundary_outcome not in BOUNDARY_OUTCOMES:
                boundary_outcome = "unknown"
            payload: dict[str, object] = {
                "schema_version": 1,
                "operation": operation,
                "reason": reason,
                "process_target_present": process_target_present,
                "process_alive": process_alive,
                "prompt_class": prompt_class,
                "save_signature_changed": save_signature_changed,
                "boundary_outcome": boundary_outcome,
                "orphan_processes_present": (
                    orphan_processes_present
                    if type(orphan_processes_present) is int
                    else None
                ),
                "generation": self.spec.generation,
                "runtime_id": self.spec.runtime_id,
                "recorded_at": dt.datetime.now(dt.timezone.utc)
                .isoformat()
                .replace("+00:00", "Z"),
            }
            runtime_dir = self.spec.runtime_dir
            atomic_write_json(Path(runtime_dir) / BOUNDARY_DIAG_FILENAME, payload)
        except Exception:
            pass

    def _refuse_cancel(
        self,
        reason: str,
        *,
        present: bool | None,
        alive: bool | None,
        prompt_class: str,
        orphan_processes_present: int | None = None,
    ) -> None:
        """Record a bounded observation for a refused cancel (#1015).

        Best effort: the caller still returns ``False`` / re-raises exactly as
        before, so a diagnostic problem can never turn a refusal into success.
        ``orphan_processes_present`` is the live runtime-owned process count
        the death proof observed (docich#4693); ``None`` stays "unmeasured".
        """
        self._record_boundary_diag(
            "cancel",
            reason=reason,
            process_target_present=present,
            process_alive=alive,
            prompt_class=prompt_class,
            save_signature_changed=self._save_signature_changed(),
            orphan_processes_present=orphan_processes_present,
        )

    def _ack_dead_runtime_cancel(
        self,
        request_id: str,
        *,
        present: bool | None,
        alive: bool | None,
        prompt_class: str,
        refuse_reason: str,
    ) -> bool:
        """Acknowledge a cancel whose runtime is proven dead (docich#4693).

        When the death proof shows no runtime-owned process survives -- inside
        or outside the birth window -- no save prompt can be pending and no
        save can be in flight, so the drain is safe to release.  The same
        terminal boundary the request path derives from ended-process evidence
        is recorded first; when that record cannot be written the cancel still
        refuses with the caller's original reason.  This path never sends a
        key and never kills a process.
        """
        try:
            outcome = self._record_ended_process_boundary(request_id)
        except Exception:
            self._refuse_cancel(
                refuse_reason,
                present=present,
                alive=alive,
                prompt_class=prompt_class,
            )
            return False
        self._record_boundary_diag(
            "cancel",
            reason="runtime_processes_gone",
            process_target_present=present,
            process_alive=alive,
            prompt_class=prompt_class,
            save_signature_changed=self._save_signature_changed(),
            boundary_outcome=outcome,
            orphan_processes_present=0,
        )
        return True

    def _at_character_creation(self, process_target: str) -> bool:
        try:
            text = self.tmux.capture_pane(process_target)
        except Exception:
            # A failed capture is not evidence of character creation.  Fall
            # through to the normal (fail-closed) save boundary.
            return False
        return _is_character_creation_screen(text)

    def _finish_dead_disclosure(
        self, request_id: str, process_target: str, deadline: float, cancel
    ) -> None:
        """Close the exact HP-zero disclosure and record the terminal boundary."""
        self._check_active(deadline, cancel)
        self.tmux.send_keys(process_target, ["q"], literal=True)
        while True:
            self._boundary_wait_check(deadline, cancel)
            self._verify_session_ownership()
            remaining_target = self._runtime_process_window_target()
            if remaining_target is None:
                # The owned presentation survives and the actual game
                # process is gone. Preserve xlog/result files untouched.
                self._write_boundary_result(request_id, outcome="ended")
                return
            if remaining_target != process_target:
                raise AdapterError("NetHack terminal process identityが変化しました")
            time.sleep(min(0.1, max(0.01, deadline - time.monotonic())))

    def request_round_boundary(self, request_id: str, deadline: float, cancel) -> None:
        self._check_active(deadline, cancel)
        if not self.tmux.session_target_exists(self.spec.adapter_session):
            raise ReadinessTimeoutError("NetHack adapter sessionがありません")
        self._verify_session_ownership()

        process_target = self._runtime_process_window_target()
        if process_target is None:
            self._record_ended_process_boundary(request_id)
            return

        if self._at_character_creation(process_target):
            # The adventure never started, so there is nothing to suspend.
            # Record a terminal boundary instead of waiting for a save file
            # that cannot be written, which would leave the active game stuck.
            self._write_boundary_result(request_id, outcome="ended")
            return

        # A dead character cannot be saved.  The corner already recognizes
        # this terminal prompt, but previously its restore sent S and waited
        # forever for a save that the disclosure UI cannot create (#1163).
        try:
            terminal_text = self.tmux.capture_pane(process_target)
        except Exception:
            terminal_text = ""
        if _is_dead_disclosure_prompt(terminal_text):
            self._finish_dead_disclosure(request_id, process_target, deadline, cancel)
            return

        if _is_more_prompt(terminal_text, cols=cli_cols(self.game), rows=cli_rows(self.game)):
            # At ``--More--`` the next key is consumed by the pager.  The old
            # sequence did not verify that this wait was cleared before issuing
            # ``S``, so the save command could itself be consumed as pager input
            # and the bounded wait then expired without any save having started.
            # Space is the pager's reviewed answer in the gameplay brain, so
            # clear only a positively classified pager before the ordinary save
            # sequence below.  The deadline bounds a multi-page chain; questions
            # containing the marker are not pagers.
            # A short chain of combat/page messages is normal; an unreadable
            # or frozen pane must not receive an unbounded stream of keys.
            for _ in range(8):
                self._boundary_wait_check(deadline, cancel)
                self.tmux.send_keys(process_target, [" "], literal=True)
                time.sleep(min(0.1, max(0.01, deadline - time.monotonic())))
                while True:
                    self._boundary_wait_check(deadline, cancel)
                    try:
                        terminal_text = self.tmux.capture_pane(process_target)
                    except Exception:
                        # A failed probe is neither proof that the pager remains
                        # nor proof that it cleared.  Probe again inside the
                        # same bounded deadline, but do not spend another Space
                        # until a captured frame positively classifies the pager
                        # again; blind repeats could be consumed by the game or
                        # by a yes/no prompt after the first key already cleared
                        # the pager.
                        time.sleep(min(0.05, max(0.01, deadline - time.monotonic())))
                        continue
                    break
                if not _is_more_prompt(
                    terminal_text, cols=cli_cols(self.game), rows=cli_rows(self.game)
                ):
                    break
            else:
                raise ReadinessTimeoutError("NetHackの--More-- pagerを確認付きで解除できませんでした")
            # Death frequently arrives as a paged message chain: ``You die...
            # --More--`` first, then the exact possessions disclosure.  Re-
            # classify the post-pager screen before falling through to ``S``;
            # otherwise a terminal death would wait for a save it cannot create.
            if _is_dead_disclosure_prompt(terminal_text):
                self._finish_dead_disclosure(request_id, process_target, deadline, cancel)
                return

        before = self._save_signatures()
        # Keep the baseline so a refused cancel can report whether a save
        # changed while waiting (#1015). Unknown must stay ``None``.
        self._boundary_save_before = before
        # Leave menus/prompts before issuing the normal save command.  Escape
        # is non-destructive at the map prompt; if it cannot normalize the UI,
        # the absence of a verified fresh save below makes the operation fail closed.
        self.tmux.send_keys(process_target, ["Escape"], literal=False)
        # The first capture must not race the terminal update.  A stale row
        # still showing typed text would make the loop spend one Escape merely
        # reproducing the edit already performed above, then require another
        # Escape to close the now-empty ``#`` entry.
        time.sleep(min(0.1, max(0.01, deadline - time.monotonic())))
        # Escape only empties a half-typed ``#`` entry; the entry remains open
        # until another Escape.  Verify the message row before spending ``S``:
        # otherwise the first save key is text input and the recovery below has
        # to spend the same bounded deadline merely getting back to the map.
        prompt_escapes = 1
        while True:
            self._boundary_wait_check(deadline, cancel)
            try:
                prompt_text = self.tmux.capture_pane(process_target)
            except Exception:
                # Capture failure has never been proof of a prompt state in this
                # boundary.  Preserve that availability contract: fall back to
                # the ordinary bounded save wait, which still requires a fresh
                # save file and therefore fails closed.
                break
            if not _is_extended_command_prompt(prompt_text):
                break
            if prompt_escapes >= _EXTENDED_PROMPT_MAX_ESCAPES:
                raise ReadinessTimeoutError("NetHackのextended commandを確認付きで閉じられませんでした")
            self._boundary_wait_check(deadline, cancel)
            self.tmux.send_keys(process_target, ["Escape"], literal=False)
            prompt_escapes += 1
            time.sleep(min(0.1, max(0.01, deadline - time.monotonic())))
        self._check_active(deadline, cancel)
        self.tmux.send_keys(process_target, ["S"], literal=True)
        save_confirmed = False
        resend_save = False

        while True:
            self._boundary_wait_check(deadline, cancel)
            try:
                process_alive = self.tmux.window_target_exists(process_target, strict=True)
            except Exception as exc:
                # A failed tmux probe is not evidence that the game exited.
                raise AdapterError("NetHack runtime processを確認できません") from exc
            if process_alive and self._birth_window_only_launch_shell(process_target):
                # The shell-first birth window outlives the saved game
                # (#4344/#5708); only the proven-empty shell counts as exited.
                process_alive = False

            if process_alive and not save_confirmed:
                try:
                    text = self.tmux.capture_pane(process_target)
                except Exception:
                    # A failed capture is not evidence that confirmation is needed.
                    # Keep waiting under the existing fail-closed deadline.
                    text = ""
                if _is_save_confirmation_screen(text):
                    self._boundary_wait_check(deadline, cancel)
                    self.tmux.send_keys(process_target, ["y"], literal=True)
                    save_confirmed = True
                elif _is_extended_command_prompt(text):
                    # The entry swallowed ``S`` as text (2026-12-31 outage).
                    # Close it, and save again only once it is seen closed.
                    if prompt_escapes < _EXTENDED_PROMPT_MAX_ESCAPES:
                        self._boundary_wait_check(deadline, cancel)
                        self.tmux.send_keys(process_target, ["Escape"], literal=False)
                        prompt_escapes += 1
                        resend_save = True
                elif resend_save and text.strip():
                    self._boundary_wait_check(deadline, cancel)
                    self.tmux.send_keys(process_target, ["S"], literal=True)
                    resend_save = False

            save_file = self._new_or_changed_save(before)
            if not process_alive and save_file is not None:
                self._write_boundary_result(
                    request_id, outcome="suspended", save_file=save_file
                )
                return
            # Process exit without a fresh/changed save is deliberately not
            # success; wait until the deadline so a just-finishing fsync can land.
            time.sleep(min(0.1, max(0.01, deadline - time.monotonic())))

    def cancel_round_boundary(self, request_id: str, deadline: float, cancel) -> bool:
        """Withdraw a save request, but only while its confirmation is unanswered.

        ``S`` is reversible exactly until it is confirmed: NetHack asks
        ``Really save? [yn] (n)`` and its default answer ``n`` simply continues
        the game.  If the driver that sent ``S`` died or timed out at that
        prompt, the game sits there and canonical state stays ``draining``
        forever, because generic recovery needs this method to acknowledge.
        So answer ``n`` -- and only ``n`` -- when the runtime is verified to be
        ours, its process window exists and the screen shows the *unanswered*
        prompt, then require the prompt gone and the process still alive before
        acknowledging.  After ``y`` the game is writing its save and exiting,
        which cannot be undone; a live process without that prompt and any
        capture failure refuse without sending a key so recovery stays
        fail-closed.

        There is one more acknowledgment (#1015 requirement 3): when the
        presentation window exists but the birth window is gone,
        ``_runtime_process_window_target`` guarantees the NetHack process
        genuinely ended, so no save prompt can be pending and no process can be
        mid-save.  The same terminal boundary the request path derives from that
        evidence (``_record_ended_process_boundary``) is recorded first and only
        then acknowledged, letting canonical leave ``draining`` while the active
        runtime identity is retained.  If the evidence cannot be recorded, the
        cancel still refuses.  This path never sends a key, never kills a
        process and never edits canonical state.

        A dead character is acknowledged the same way (#1163 follow-up): when
        the screen is the verified death disclosure
        (``_is_dead_disclosure_prompt``) there is no save to withdraw and the process can only end.  Without this, a
        request path that expired there left ``force-recover`` refusing (code
        30) until someone typed at the VM.  Send ``q`` -- NetHack's normal
        answer that skips the remaining disclosure -- exactly once, wait for the
        birth window to disappear, then record and acknowledge the terminal
        boundary as above.  A process that does not exit, a changed process
        identity or any probe failure still refuses.

        A fourth acknowledgment closes the abandoned-drain gap (docich#4693):
        a pane that shows no pending prompt, or a process the post-key probe
        reports as gone, is acknowledged once the death proof shows *zero*
        live processes still owned by this runtime -- pane leaders, their
        descendants and env-tagged orphans, all revalidated under pidfds so a
        recycled PID cannot forge the proof.  A live game that merely left
        the save prompt (stalled-but-live), any surviving orphan and any
        unprovable check keep refusing; the refusal records the live owned
        count as ``orphan_processes_present`` for the owner.  When the runtime
        session itself has already been removed (docich#5708), the same zero-
        process proof is repeated with the session-loss orphan scan before the
        missing session may be acknowledged as a dead runtime; otherwise it
        remains the historical hard refusal.

        Every refusal path records a bounded observation first (#1015) so the
        owner can classify *why* the cancel was refused without pane text.
        """
        try:
            self._check_active(deadline, cancel)
        except DeadlineExceededError:
            reason = (
                "cancel_requested"
                if cancel is not None and cancel.is_set()
                else "deadline_exceeded"
            )
            self._refuse_cancel(
                reason,
                present=None,
                alive=None,
                prompt_class="unknown",
            )
            raise
        if not self.tmux.session_target_exists(self.spec.adapter_session):
            # A missing session cannot have a pending save prompt, but only a
            # completed ownership-tag death proof may turn that operational
            # fact into an acknowledgement (docich#5708).  A survivor or an
            # unprovable scan keeps the historical hard refusal.
            survivors = self._runtime_process_survivors()
            if survivors == ():
                return self._ack_dead_runtime_cancel(
                    request_id,
                    present=False,
                    alive=False,
                    prompt_class="unknown",
                    refuse_reason="session_missing",
                )
            self._refuse_cancel(
                "session_missing",
                present=None,
                alive=None,
                prompt_class="unknown",
                orphan_processes_present=(
                    None if survivors is None else len(survivors)
                ),
            )
            return False
        try:
            self._verify_session_ownership()
        except Exception:
            self._refuse_cancel(
                "session_unowned", present=None, alive=None, prompt_class="unknown"
            )
            raise
        try:
            process_target = self._runtime_process_window_target()
        except AdapterError:
            # Presentation missing / ambiguous birth window: refuse without a
            # key, and keep the distinction visible (#1015).
            window_state = self._classify_process_window_for_diag()
            self._refuse_cancel(
                "process_window_ambiguous"
                if window_state == "ambiguous"
                else "process_window_probe_failed",
                present=None,
                alive=None,
                prompt_class="unknown",
            )
            raise
        if process_target is None:
            # Birth window gone (or proven to be only its launch shell,
            # #5708) + presentation window present means the game process
            # genuinely ended (see _runtime_process_window_target).
            # Record the same terminal boundary request_round_boundary derives
            # from this evidence, then acknowledge so the expired drain can be
            # cancelled (#1015 requirement 3). Refuse when the evidence itself
            # cannot be recorded.
            try:
                outcome = self._record_ended_process_boundary(request_id)
            except Exception:
                self._refuse_cancel(
                    "process_target_absent",
                    present=False,
                    alive=None,
                    prompt_class="unknown",
                )
                return False
            self._record_boundary_diag(
                "cancel",
                reason="process_target_absent",
                process_target_present=False,
                process_alive=None,
                prompt_class="unknown",
                save_signature_changed=None,
                boundary_outcome=outcome,
            )
            return True
        present = True
        try:
            alive = self.tmux.window_target_exists(process_target, strict=True)
        except Exception:
            alive = None
        try:
            text = self.tmux.capture_pane(process_target)
        except Exception:
            self._refuse_cancel(
                "capture_failed",
                present=present,
                alive=alive,
                prompt_class="capture_failed",
            )
            return False
        prompt_class = self._classify_prompt(text)
        if prompt_class == "dead_disclosure":
            return self._cancel_by_finishing_dead_disclosure(
                request_id, process_target, deadline, cancel
            )
        if not _is_save_prompt_pending(text):
            # A pane without the save prompt normally means a live game in a
            # different UI state, so the cancel refuses.  The exception is a
            # runtime whose owned processes are *all* verifiably gone --
            # inside and outside the birth window (docich#4693): no process
            # can still be sitting on the prompt or mid-save, and keeping
            # ``draining`` durable would wedge recovery on a corpse.  Any
            # survivor or an incomplete proof refuses exactly as before.
            survivors = self._runtime_process_survivors()
            if survivors == ():
                return self._ack_dead_runtime_cancel(
                    request_id,
                    present=present,
                    alive=alive,
                    prompt_class=prompt_class,
                    refuse_reason="prompt_not_pending",
                )
            self._refuse_cancel(
                "prompt_not_pending",
                present=present,
                alive=alive,
                prompt_class=prompt_class,
                orphan_processes_present=(
                    None if survivors is None else len(survivors)
                ),
            )
            return False

        self._check_active(deadline, cancel)
        self.tmux.send_keys(process_target, ["n"], literal=True)
        while True:
            try:
                self._check_active(deadline, cancel)
            except DeadlineExceededError:
                reason = (
                    "cancel_requested"
                    if cancel is not None and cancel.is_set()
                    else "deadline_exceeded"
                )
                self._refuse_cancel(
                    reason, present=present, alive=True, prompt_class="save_confirmation"
                )
                raise
            try:
                alive = self.tmux.window_target_exists(process_target, strict=True)
            except Exception:
                self._refuse_cancel(
                    "post_key_probe_failed",
                    present=present,
                    alive=None,
                    prompt_class="unknown",
                )
                return False
            if not alive:
                # The save went through anyway; nothing was cancelled -- but
                # when no runtime-owned process survives anywhere the runtime
                # is provably dead and the drain can still be released
                # (docich#4693).  A live survivor or an unprovable check
                # refuses with the original reason.
                survivors = self._runtime_process_survivors()
                if survivors == ():
                    return self._ack_dead_runtime_cancel(
                        request_id,
                        present=present,
                        alive=False,
                        prompt_class="unknown",
                        refuse_reason="process_gone",
                    )
                self._refuse_cancel(
                    "process_gone",
                    present=present,
                    alive=False,
                    prompt_class="unknown",
                    orphan_processes_present=(
                        None if survivors is None else len(survivors)
                    ),
                )
                return False
            try:
                text = self.tmux.capture_pane(process_target)
            except Exception:
                self._refuse_cancel(
                    "post_key_capture_failed",
                    present=present,
                    alive=True,
                    prompt_class="capture_failed",
                )
                return False
            if not _is_save_confirmation_screen(text):
                return True
            time.sleep(min(0.1, max(0.01, deadline - time.monotonic())))

    def _cancel_by_finishing_dead_disclosure(
        self, request_id: str, process_target: str, deadline: float, cancel
    ) -> bool:
        """Close a verified death disclosure and acknowledge once the game exits."""
        self._check_active(deadline, cancel)
        self.tmux.send_keys(process_target, ["q"], literal=True)
        while True:
            try:
                self._check_active(deadline, cancel)
            except DeadlineExceededError:
                reason = (
                    "cancel_requested"
                    if cancel is not None and cancel.is_set()
                    else "deadline_exceeded"
                )
                self._refuse_cancel(
                    reason, present=True, alive=True, prompt_class="dead_disclosure"
                )
                raise
            try:
                self._verify_session_ownership()
                remaining_target = self._runtime_process_window_target()
            except Exception:
                self._refuse_cancel(
                    "post_key_probe_failed",
                    present=True,
                    alive=None,
                    prompt_class="unknown",
                )
                return False
            if remaining_target is None:
                try:
                    outcome = self._record_ended_process_boundary(request_id)
                except Exception:
                    self._refuse_cancel(
                        "process_target_absent",
                        present=False,
                        alive=None,
                        prompt_class="dead_disclosure",
                    )
                    return False
                self._record_boundary_diag(
                    "cancel",
                    reason="process_target_absent",
                    process_target_present=False,
                    process_alive=None,
                    prompt_class="dead_disclosure",
                    save_signature_changed=None,
                    boundary_outcome=outcome,
                )
                return True
            if remaining_target != process_target:
                self._refuse_cancel(
                    "process_window_ambiguous",
                    present=True,
                    alive=None,
                    prompt_class="unknown",
                )
                return False
            time.sleep(min(0.1, max(0.01, deadline - time.monotonic())))
