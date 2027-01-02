"""Browser adapters.

Legacy :class:`BrowserAdapter` renders in the fixed ``run/browser-profile`` for
the current CLI lifecycle.  :class:`BrowserCoordinatorAdapter` is the P2
runtime-aware adapter: a runtime-specific profile and DevTools debugging port
inside the runtime directory, and readiness confirmed via DevTools against the
expected URL (or an explicit probe for ``launch_command``) instead of a generic
window/screenshot check (design v2 §4.2).
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from subprocess import TimeoutExpired

from .. import procs
from ..actions import Action
from ..broadcast_view import BROADCAST_TRANSLATE_ARGS
from ..game_switch import (
    DeadlineExceededError,
    ReadinessTimeoutError,
    RuntimeSpec,
    atomic_write_json,
    runtime_directory,
)
from ..tmux import SESSION, Tmux, TmuxOwnership
from ..xkit import XKit
from .base import Adapter, AdapterError, Observation

BROWSER_CANDIDATES = ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable")
DEFAULT_WINDOW_PATTERN = "Chrom"
DEVTOOLS_BASE_PORT = 9222
DEVTOOLS_PORT_RANGE = 1000
READY_POLL_S = 0.4
READY_IO_TIMEOUT_S = 0.1  # coordinator cancel grace (0.5s) より十分短い I/O slice
# Starting Node plus one CDP round trip on a page that is still compiling wasm
# routinely exceeds the readiness poll slice on the loaded production host, so
# the helper retries inside its own budget and is killed on cancel.
HOOK_INSTALL_BUDGET_S = 15.0
HOOK_INSTALL_EXIT_GRACE_S = 1.0
WINDOW_PLACE_BUDGET_S = 8.0
VIEWPORT_VERIFY_INTERVAL_S = 10.0
VIEWPORT_REPAIR_TIMEOUT_S = 0.5
VIEWPORT_REPAIR_MAX_BACKOFF_S = 60.0
RUNTIME_OWNED_FLAGS = ("--user-data-dir", "--remote-debugging-port")
# The page hook is installed by the coordinator process, while the screenshot
# brain runs in the separate agent process.  This small runtime-local record is
# the handoff between them; it contains only installation state and identity,
# never page data or browser credentials.
BROWSER_HOOK_STATE_FILE = "browser-hook-state.json"
# xdotool spends a few milliseconds per key pulse executing the keydown/keyup
# commands in addition to the requested sleep grid.  Four milliseconds is the
# median per-pulse overhead measured on the software-rendered browser-game
# path for dense gameplay pulses.  It is an estimator only: a process that
# exits early is still replaced immediately via poll(), while the unchanged
# two-second overrun branch remains reserved for a genuinely stuck process.
TAP_SEQ_XDOTOOL_OVERHEAD_MS_PER_TAP = 4


# --- shared [browser] helpers ----------------------------------------------


def browser_raw(game) -> dict:
    raw = game.raw.get("browser", {})
    if not isinstance(raw, dict):
        raise AdapterError("[browser] はテーブルである必要があります")
    return raw


def _playwright_revision(path: Path) -> int:
    if not path.name.startswith("chromium-"):
        return -1
    suffix = path.name.removeprefix("chromium-")
    digits = []
    for char in suffix:
        if not char.isdigit():
            break
        digits.append(char)
    return int("".join(digits)) if digits else -1


def _playwright_chromium_binary() -> str | None:
    """Return the newest installed full Playwright Chromium, if present.

    The Soren runtime already installs this browser for the Unity WebGL game,
    while system Chromium may be absent because browser game corners are new.
    Use only the bounded ``chromium-*/chrome-linux/chrome`` install shape; the
    headless-shell build is intentionally not a headed X11 browser.
    """
    roots = []
    override = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if override and override != "0":
        roots.append(Path(override).expanduser())
    roots.append(Path.home() / ".cache" / "ms-playwright")
    seen = set()
    for root in roots:
        try:
            key = root.resolve()
        except (OSError, RuntimeError):
            continue
        if key in seen:
            continue
        seen.add(key)
        try:
            entries = list(root.iterdir())
        except OSError:
            continue
        candidates = []
        for entry in entries:
            revision = _playwright_revision(entry)
            binary = entry / "chrome-linux" / "chrome"
            if revision >= 0 and binary.is_file() and os.access(binary, os.X_OK):
                candidates.append((revision, entry.name, binary))
        if candidates:
            return str(sorted(candidates, reverse=True)[0][2])
    return None


def resolve_browser_binary(game) -> str:
    binary = browser_raw(game).get("binary", "auto") or "auto"
    if binary != "auto":
        return binary
    for name in BROWSER_CANDIDATES:
        found = procs.which(name)
        if found:
            return found
    found = _playwright_chromium_binary()
    if found:
        return found
    raise AdapterError(
        "chromium が見つかりません。`sudo snap install chromium` を実行するか、"
        "Playwright Chromium をインストールしてください"
    )


def _binary_exists(binary: str) -> bool:
    path = Path(binary)
    if path.is_absolute():
        return path.is_file()
    return procs.which(binary) is not None


def _command_head(command, field: str) -> str:
    if not isinstance(command, list) or not command:
        raise AdapterError(f"{field} は空でないリストである必要があります")
    head = str(command[0]).strip()
    if not head:
        raise AdapterError(f"{field} の先頭コマンドは空にできません")
    return head


def _canvas_backing_size(raw: dict) -> tuple[int, int] | None:
    """Validated optional backing-store size for a fitted HSP/game canvas."""
    size = raw.get("canvas_backing_size")
    if size is None:
        return None
    if (
        not isinstance(size, list)
        or len(size) != 2
        or any(type(value) is not int or value <= 0 for value in size)
    ):
        raise AdapterError("[browser] canvas_backing_size は正の整数2個のリストである必要があります")
    return size[0], size[1]


def validate_browser_preflight(game) -> None:
    """Side-effect free validation of the [browser] definition (design v2 §4)."""
    raw = browser_raw(game)
    launch_command = raw.get("launch_command")
    if launch_command is not None:
        head = _command_head(launch_command, "[browser] launch_command")
        if not _binary_exists(head):
            raise AdapterError(f"[browser] launch_command の先頭コマンドが見つかりません: {head}")
    else:
        binary = raw.get("binary", "auto") or "auto"
        if binary == "auto":
            resolve_browser_binary(game)
        elif not _binary_exists(binary):
            raise AdapterError(f"[browser] binary が見つかりません: {binary}")
        if not raw.get("url"):
            raise AdapterError("[browser] に url が設定されていません (launch_command 未使用時は必須)")
        extra_args = raw.get("extra_args", []) or []
        if not isinstance(extra_args, list):
            raise AdapterError("[browser] extra_args はリストである必要があります")
        use_viewport = raw.get("use_viewport", False)
        if type(use_viewport) is not bool:
            raise AdapterError("[browser] use_viewport は boolean である必要があります")
        prevent_game_key_scroll = raw.get("prevent_game_key_scroll", False)
        if type(prevent_game_key_scroll) is not bool:
            raise AdapterError(
                "[browser] prevent_game_key_scroll は boolean である必要があります"
            )
        fit_game_canvas = raw.get("fit_game_canvas", False)
        if type(fit_game_canvas) is not bool:
            raise AdapterError(
                "[browser] fit_game_canvas は boolean である必要があります"
            )
        backing_size = _canvas_backing_size(raw)
        if backing_size is not None and fit_game_canvas is not True:
            raise AdapterError("[browser] canvas_backing_size には fit_game_canvas = true が必要です")
        for arg in extra_args:
            text = str(arg)
            if any(text == flag or text.startswith(f"{flag}=") for flag in RUNTIME_OWNED_FLAGS):
                raise AdapterError(
                    f"[browser] extra_args に runtime 予約フラグは指定できません: {arg}"
                )
    probe = raw.get("readiness_probe") or {}
    if probe:
        if not isinstance(probe, dict):
            raise AdapterError("[browser] readiness_probe はテーブルである必要があります")
        probe_type = probe.get("type")
        if probe_type not in ("process", "window", "http", "argv"):
            raise AdapterError(
                f"[browser] readiness_probe.type が不正です: {probe_type!r} "
                f"(対応: process/window/http/argv)"
            )
        if probe_type == "http" and not probe.get("url"):
            raise AdapterError("[browser] readiness_probe.http に url が必要です")
        if probe_type == "argv":
            head = _command_head(probe.get("command"), "[browser] readiness_probe.argv command")
            if not _binary_exists(head):
                raise AdapterError(
                    f"[browser] readiness_probe.argv の先頭コマンドが見つかりません: {head}"
                )


def browser_window_rect(g, game) -> tuple[int, int, int, int]:
    """Return x/y/width/height for the managed browser window."""
    raw = browser_raw(game)
    d = g.display
    use_viewport = raw.get("use_viewport", False)
    if type(use_viewport) is not bool:
        raise AdapterError("[browser] use_viewport は boolean である必要があります")
    if use_viewport:
        if d.viewport_width <= 0 or d.viewport_height <= 0:
            raise AdapterError("[browser] use_viewport には正の display viewport が必要です")
        width, height = d.viewport_width, d.viewport_height
        x, y = d.viewport_x, d.viewport_y
    else:
        width, height = d.width, d.height
        x, y = 0, 0
    return x, y, width, height


def browser_launch_command(
    g,
    game,
    profile_dir: Path,
    *,
    debug_port: int | None = None,
    binary: str | None = None,
) -> list[str]:
    raw = browser_raw(game)
    launch_command = raw.get("launch_command")
    if launch_command is not None:
        _command_head(launch_command, "[browser] launch_command")
        return [str(c) for c in launch_command]

    if binary is None:
        binary = resolve_browser_binary(game)
    url = raw.get("url")
    if not url:
        raise AdapterError("[browser] に url が設定されていません (launch_command 未使用時は必須)")
    kiosk = raw.get("kiosk", True)
    extra_args = raw.get("extra_args", []) or []
    if not isinstance(extra_args, list):
        raise AdapterError("[browser] extra_args はリストである必要があります")
    for arg in extra_args:
        text = str(arg)
        if any(text == flag or text.startswith(f"{flag}=") for flag in RUNTIME_OWNED_FLAGS):
            raise AdapterError(
                f"[browser] extra_args に runtime 予約フラグは指定できません: {arg}"
            )

    x, y, width, height = browser_window_rect(g, game)
    use_viewport = raw.get("use_viewport", False)
    cmd = [
        binary,
        f"--window-size={width},{height}",
        f"--window-position={x},{y}",
        "--no-first-run",
        "--disable-infobars",
        "--disable-session-crashed-bubble",
        "--autoplay-policy=no-user-gesture-required",
        # Browser-managed game pages are still broadcast views: a Chromium
        # translation tip over the game area would be visible on air.  The
        # shared switch list tracks both the legacy and current TranslateUI
        # gates instead of duplicating version-specific flags per game.
        *BROADCAST_TRANSLATE_ARGS,
        f"--user-data-dir={profile_dir}",
        *[str(a) for a in extra_args],
    ]
    if debug_port is not None:
        cmd.append(f"--remote-debugging-port={debug_port}")
    if use_viewport:
        # Kiosk mode intentionally ignores window geometry and takes the whole
        # X screen.  Chrome app mode still removes browser chrome, but remains
        # a normal window and is the mode that can be constrained to the
        # broadcast viewport rectangle.
        cmd.append(f"--app={url}")
    else:
        if kiosk:
            cmd.append("--kiosk")
        cmd.append(url)
    return cmd


def browser_devtools_port(generation: int) -> int:
    """Generation-derived DevTools debugging port (no fixed-port collisions
    across runtimes)."""
    return DEVTOOLS_BASE_PORT + (generation % DEVTOOLS_PORT_RANGE)


def _browser_hook_state_path(runtime_dir: Path) -> Path:
    return runtime_dir / BROWSER_HOOK_STATE_FILE


def _write_browser_hook_state(runtime_dir: Path, spec: RuntimeSpec, fit_game_canvas: bool) -> None:
    """Publish hook-install state for the separate screenshot agent.

    The record is best-effort because gameplay input must not depend on this
    observation-side handoff.  Absence or a write failure means the brain uses
    the unfitted-canvas geometry, which is the safe fallback when the hook did
    not provably install.
    """
    try:
        atomic_write_json(
            _browser_hook_state_path(runtime_dir),
            {
                "runtime_id": spec.runtime_id,
                "generation": spec.generation,
                "fit_game_canvas": fit_game_canvas,
            },
        )
    except OSError:
        pass


def _docich_bin() -> str:
    return str(Path(__file__).resolve().parents[3] / "bin" / "docich")


class BrowserAdapter(Adapter):
    name = "browser"

    def __init__(self, ctx):
        super().__init__(ctx)
        self._binary: str | None = None
        self._background_taps: dict[tuple, tuple[list[str], object, float]] = {}
        self._next_viewport_verify_at = time.monotonic() + VIEWPORT_VERIFY_INTERVAL_S
        self._viewport_repair_backoff_s = 0.0

    def _browser_raw(self) -> dict:
        return browser_raw(self.ctx.game)

    def _profile_dir(self) -> Path:
        return self.ctx.state.state_dir / "browser-profile"

    def _resolve_binary(self) -> str:
        if self._binary is not None:
            return self._binary
        self._binary = resolve_browser_binary(self.ctx.game)
        return self._binary

    # --- Adapter contract ------------------------------------------------

    def prepare(self) -> None:
        raw = self._browser_raw()
        if raw.get("launch_command") is None:
            self._resolve_binary()
        self._profile_dir().mkdir(parents=True, exist_ok=True)

    def command(self) -> list[str]:
        return browser_launch_command(
            self.ctx.g, self.ctx.game, self._profile_dir(), binary=self._binary
        )

    def _fit_game_canvas_hook_active(self, raw: dict) -> bool:
        """Whether the coordinator proved that this runtime's fit hook installed."""
        if raw.get("fit_game_canvas", False) is not True:
            return False
        fence = self.ctx.fence
        runtime_id = getattr(fence, "runtime_id", None)
        generation = getattr(fence, "generation", None)
        if not isinstance(runtime_id, str) or not runtime_id or type(generation) is not int:
            return False
        try:
            path = _browser_hook_state_path(runtime_directory(self.ctx.g.state_dir, runtime_id))
            if path.stat().st_size > 4096:
                return False
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        return (
            isinstance(data, dict)
            and data.get("runtime_id") == runtime_id
            and data.get("generation") == generation
            and data.get("fit_game_canvas") is True
        )

    def _maintain_viewport_window(self, raw: dict) -> None:
        """Re-apply the reviewed viewport rectangle when the WM leaves it.

        Startup placement is deliberately best effort so a window-manager hiccup
        cannot block the game switch.  That non-blocking contract also means a
        failed placement otherwise persists for the whole corner: screen-reading
        brains then crop the full-display capture with the configured rectangle
        while Chrome is actually somewhere else.  Re-verify only every ten
        seconds; the common already-placed path is one window lookup plus the
        two readbacks inside ``place_undecorated``.  A failed repair backs off so
        an unplaceable window cannot consume the short gameplay observation loop.
        Presentation repair is best effort and must never fail observation.
        """
        if raw.get("use_viewport") is not True:
            return
        now = time.monotonic()
        if now < self._next_viewport_verify_at:
            return
        self._next_viewport_verify_at = now + VIEWPORT_VERIFY_INTERVAL_S
        pattern = raw.get("window_pattern", DEFAULT_WINDOW_PATTERN)
        try:
            window_id = self.ctx.xkit.find_window(pattern)
            if window_id is None:
                return
            placed = self.ctx.xkit.place_undecorated(
                window_id,
                *browser_window_rect(self.ctx.g, self.ctx.game),
                timeout=VIEWPORT_REPAIR_TIMEOUT_S,
            )
        except Exception:
            placed = False
        if placed:
            self._viewport_repair_backoff_s = 0.0
            return
        if self._viewport_repair_backoff_s <= 0:
            self._viewport_repair_backoff_s = 2.0
        else:
            self._viewport_repair_backoff_s = min(
                VIEWPORT_REPAIR_MAX_BACKOFF_S,
                self._viewport_repair_backoff_s * 2,
            )
        self._next_viewport_verify_at = now + self._viewport_repair_backoff_s

    def observe(self) -> Observation:
        self._check_fence()
        d = self.ctx.g.display
        out_path = self.ctx.state.screenshots_dir / "latest.png"
        raw = self._browser_raw()
        self._maintain_viewport_window(raw)
        result = self.ctx.xkit.screenshot(out_path, d.width, d.height)
        meta = {}
        if raw.get("use_viewport") is True or raw.get("fit_game_canvas", False) is True:
            # Viewport placement and fitted-canvas scaling both require exact
            # browser geometry.  Screen-reading brains need that placement
            # because the observation image is still the full X display, not a cropped
            # browser-window bitmap.  Values are dimensions only, never pixels.
            x, y, window_width, window_height = browser_window_rect(self.ctx.g, self.ctx.game)
            meta["browser_window"] = {
                "x": x,
                "y": y,
                "width": window_width,
                "height": window_height,
            }
            if self._fit_game_canvas_hook_active(raw):
                # The capture hook scales the page canvas after launch, but only
                # after the coordinator's CDP injection succeeds.  Publishing the
                # requested configuration here without that proof made the brain
                # use fitted-canvas inverse geometry even when Node/CDP injection
                # had failed and the page still used its original fixed canvas.
                meta["browser_fit_game_canvas"] = True
        return Observation(
            game=self.ctx.game.name,
            title=self.ctx.game.title,
            adapter=self.name,
            ts=time.time(),
            kind="screenshot",
            screenshot=str(result),
            meta=meta,
        )

    def _focus(self) -> None:
        pattern = self._browser_raw().get("window_pattern", DEFAULT_WINDOW_PATTERN)
        window_id = self.ctx.xkit.find_window(pattern)
        if window_id is None:
            print(
                f"docich: 警告: '{pattern}' ウィンドウが見つかりません (フォーカスをスキップします)",
                file=sys.stderr,
            )
            return
        self.ctx.xkit.focus(window_id)


    def cleanup(self) -> None:
        self._cancel_background_taps()

    def _stop_background_tap(self, keys: list[str], process) -> None:
        if process.poll() is None:
            process.kill()
            try:
                process.wait(timeout=1)
            except TimeoutExpired:
                pass
        try:
            self.ctx.xkit.keyup(list(reversed(keys)))
        except Exception:
            pass

    def _cancel_background_taps(self) -> None:
        entries = list(self._background_taps.values())
        self._background_taps.clear()
        for keys, process, _end in entries:
            self._stop_background_tap(keys, process)

    def _act_background_tap_seq(self, action: Action) -> None:
        if not action.keys:
            raise AdapterError("browser の tap_seq アクションには keys が必要です")
        keys = tuple(action.keys)
        spec = (keys, action.hold_ms, action.gap_ms, action.count)
        duration = (
            action.count
            * (action.hold_ms + action.gap_ms + TAP_SEQ_XDOTOOL_OVERHEAD_MS_PER_TAP)
            / 1000.0
        )
        now = time.monotonic()
        current = self._background_taps.get(spec)
        if current is not None:
            _keys, process, end = current
            if process.poll() is None:
                remaining = end - now
                # Most cycles only observe while the bounded burst is already
                # injecting input.  Near expiry, wait out the small remainder
                # so the next burst starts without a vulnerable inputless gap.
                if remaining > 0.25:
                    return
                try:
                    process.wait(timeout=max(remaining, 0.0) + 0.5)
                except TimeoutExpired:
                    # xdotool incurs a small amount of per-action overhead in
                    # addition to the nominal sleep grid, and a loaded X server
                    # can stretch it further.  The process is still bounded;
                    # leaving it registered and retrying on the next cycle
                    # preserves input continuity instead of killing an active
                    # pulse stream merely because it overran the estimate.
                    # Only a long overrun is treated as a stuck xdotool.
                    if time.monotonic() - end < 2.0:
                        return
                    self._stop_background_tap(list(keys), process)
                    self._background_taps.pop(spec, None)
                    raise AdapterError("browser の background tap_seq が終了しませんでした")
            else:
                self.ctx.xkit.keyup(list(reversed(keys)))
            self._background_taps.pop(spec, None)
        # Independent streams are supported only while their key sets are
        # disjoint.  If a later spec reuses a key, replace the older stream:
        # otherwise its keyup would also clear the newer stream's key state.
        wanted = set(keys)
        for other_spec, (other_keys, other_process, _other_end) in list(self._background_taps.items()):
            if wanted.intersection(other_keys):
                self._stop_background_tap(other_keys, other_process)
                self._background_taps.pop(other_spec, None)
        self._focus()
        process = self.ctx.xkit.tap_seq_in_background(
            action.keys, action.hold_ms, action.gap_ms, action.count
        )
        self._background_taps[spec] = (list(keys), process, time.monotonic() + duration)

    def act(self, action: Action) -> None:
        self._check_fence()
        if action.type == "key":
            self._cancel_background_taps()
            self._focus()
            self.ctx.xkit.tap(action.keys, action.hold_ms)
            return
        if action.type == "tap_seq":
            if action.background:
                self._act_background_tap_seq(action)
                return
            self._cancel_background_taps()
            if not action.keys:
                raise AdapterError("browser の tap_seq アクションには keys が必要です")
            self._focus()
            self.ctx.xkit.tap_seq(action.keys, action.hold_ms, action.gap_ms, action.count)
            return
        if action.type == "text":
            self._cancel_background_taps()
            self._focus()
            self.ctx.xkit.type_text(action.text)
            return
        if action.type == "mouse":
            self._cancel_background_taps()
            self.ctx.xkit.mouse_click(action.x, action.y, action.button)
            return
        if action.type == "wait":
            return
        raise AdapterError(f"browser アダプタは action type '{action.type}' に対応していません")


class BrowserCoordinatorAdapter:
    """P2 runtime-aware browser adapter (design v2 §4.2).

    One instance is bound to exactly one runtime.  It launches the browser in
    the runtime's game window with a runtime-specific profile and DevTools
    debugging port, and confirms readiness against the expected URL (DevTools)
    or an explicit probe for ``launch_command``, never by a generic Chromium
    window or screenshot.
    """

    name = "browser"

    def __init__(self, g, game, spec: RuntimeSpec, *, xkit=None):
        self.g = g
        self.game = game
        self.spec = spec
        self.tmux = Tmux()
        self.xkit = xkit if xkit is not None else XKit(g.display.name)
        self.agent_enabled = game.agent.enabled
        self.requires_round_boundary = game.lifecycle.require_round_boundary

    def _ownership(self, role: str) -> TmuxOwnership:
        return TmuxOwnership(
            runtime_id=self.spec.runtime_id,
            generation=self.spec.generation,
            role=role,
        )

    def _check_active(self, deadline: float, cancel) -> None:
        if cancel is not None and cancel.is_set():
            raise DeadlineExceededError("adapter call はcancelされました")
        if time.monotonic() >= deadline:
            raise DeadlineExceededError("adapter call のdeadlineを超過しました")

    def _game_window_target(self) -> str:
        return f"{SESSION}:{self.spec.game_window}"

    def _agent_window_target(self) -> str:
        return f"{SESSION}:{self.spec.agent_window}"

    def _profile_dir(self) -> Path:
        return self.spec.runtime_dir / "browser-profile"

    def _debug_port(self) -> int:
        return browser_devtools_port(self.spec.generation)

    def _verify_window_ownership(self, target: str, role: str) -> None:
        expected = self._ownership(role)
        actual = self.tmux.read_window_ownership(target)
        if actual != expected:
            raise AdapterError(
                f"window ownershipが一致しません (expected={expected}, actual={actual})"
            )

    def _uses_launch_command(self) -> bool:
        return browser_raw(self.game).get("launch_command") is not None

    def _agent_command(self) -> list[str]:
        # Agent は世代別 window 内で run ループとして起動し、runtime identity
        # を束縛する (P3 lease fence)。lease 未発行の rare なspec では束縛なし。
        cmd = [
            _docich_bin(), "--config", str(self.g.config_path),
            "run", "agent", self.spec.game,
        ]
        if (
            self.spec.runtime_id is not None
            and self.spec.generation is not None
            and self.spec.lease_id is not None
        ):
            cmd += [
                "--runtime-id", str(self.spec.runtime_id),
                "--generation", str(self.spec.generation),
                "--lease-id", str(self.spec.lease_id),
            ]
        return cmd

    def _poll_wait(self, deadline: float, cancel, timeout_message: str) -> None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ReadinessTimeoutError(timeout_message)
        wait_s = min(remaining, READY_POLL_S)
        if cancel is not None:
            if cancel.wait(wait_s):
                raise ReadinessTimeoutError("adapter call はcancelされました")
        else:
            time.sleep(wait_s)

    # --- CoordinatorAdapter contract -------------------------------------

    def preflight(self, deadline: float, cancel) -> None:
        self._check_active(deadline, cancel)
        validate_browser_preflight(self.game)
        if self.agent_enabled and not Path(_docich_bin()).is_file():
            raise AdapterError(f"docich executable が見つかりません: {_docich_bin()}")
        self._check_active(deadline, cancel)

    def materialize_runtime(self, deadline: float, cancel) -> None:
        self._check_active(deadline, cancel)
        self._profile_dir().mkdir(parents=True, exist_ok=True)
        self._check_active(deadline, cancel)

        target = self._game_window_target()
        if self.tmux.window_target_exists(target):
            self._verify_window_ownership(target, "game")
            return
        self._check_active(deadline, cancel)
        debug_port = None if self._uses_launch_command() else self._debug_port()
        command = browser_launch_command(self.g, self.game, self._profile_dir(), debug_port=debug_port)
        self.tmux.create_window_owned(
            self.spec.game_window,
            command,
            self._ownership("game"),
            env={"DISPLAY": self.g.display.name},
        )
        self._check_active(deadline, cancel)

    def readiness(self, deadline: float, cancel) -> None:
        self._check_active(deadline, cancel)
        target = self._game_window_target()
        if not self.tmux.window_target_exists(target):
            raise ReadinessTimeoutError("game windowがありません")
        self._verify_window_ownership(target, "game")
        states = self.tmux.pane_states_checked(target)
        if any(pane.dead for pane in states):
            raise ReadinessTimeoutError("game paneがdeadです")
        if self._uses_launch_command():
            self._probe_launch_command(deadline, cancel)
        else:
            self._probe_expected_url(deadline, cancel)

    def _devtools_pages(self, wait_s: float) -> list[dict]:
        url = f"http://127.0.0.1:{self._debug_port()}/json"
        with urllib.request.urlopen(url, timeout=wait_s) as response:
            data = json.loads(response.read().decode("utf-8", errors="replace"))
        return data if isinstance(data, list) else []

    def _install_game_key_scroll_guard(
        self, expected_url: str, timeout: float, cancel=None
    ) -> bool:
        """Install the fixed presentation hooks through loopback DevTools.

        Gameplay input deliberately remains on the X11 path.  The page hook
        prevents the browser's default Space/arrow scrolling and can fit the
        game canvas; when a backing override is configured, the helper may
        perform one bounded startup reload so HSP initializes with that backing
        size.  It does not send game input or stop propagation to the game.
        The hook is a capture-quality mitigation, so helper failure is logged
        with a fixed message and does not make an otherwise healthy browser
        corner fail closed.
        """
        raw = browser_raw(self.game)
        fit_game_canvas = raw.get("fit_game_canvas", False) is True
        if (
            raw.get("prevent_game_key_scroll", False) is not True
            and not fit_game_canvas
        ):
            return False
        # Retries within one runtime must not inherit a stale success record:
        # a helper failure after an earlier success would otherwise keep the
        # screenshot brain on the wrong coordinate model indefinitely.
        _write_browser_hook_state(self.spec.runtime_dir, self.spec, False)
        node = procs.which("node")
        script = (
            Path(__file__).resolve().parents[3]
            / "scripts" / "browser" / "prevent_game_key_scroll.mjs"
        )
        if node is None or not script.is_file():
            print("docich: 警告: browser key scroll guard を install できません", file=sys.stderr)
            return False
        backing_size = _canvas_backing_size(raw) or (0, 0)
        started = time.monotonic()
        try:
            result = procs.run_cancellable(
                [
                    node,
                    str(script),
                    str(self._debug_port()),
                    expected_url,
                    "1" if fit_game_canvas else "0",
                    "1" if raw.get("prevent_game_key_scroll", False) is True else "0",
                    str(backing_size[0]),
                    str(backing_size[1]),
                    str(max(1, int(timeout * 1000))),
                ],
                # The helper normally ends on its own budget; the grace only
                # covers its startup and exit.  The caller budgets at most half
                # of the outer readiness remainder for this step, so cap the
                # grace by that helper budget: timeout+grace can then never
                # overrun the readiness deadline even when the remaining slice
                # is small.
                timeout=timeout + min(HOOK_INSTALL_EXIT_GRACE_S, timeout),
                cancel=cancel,
            )
        except OSError:
            result = None
        if result is None or result.returncode != 0:
            code = "timeout" if result is None else result.returncode
            print(
                "docich: 警告: browser key scroll guard を install できません "
                f"(exit={code}, elapsed={time.monotonic() - started:.1f}s)",
                file=sys.stderr,
            )
            return False
        _write_browser_hook_state(self.spec.runtime_dir, self.spec, fit_game_canvas)
        return True

    def _place_viewport_window(self, timeout: float, cancel=None) -> bool:
        """Remove the WM frame so the page fills exactly the broadcast viewport.

        An app-mode window is an ordinary window, so Xfwm4 adds a title bar
        that covers the banner above the viewport and shifts the page away from
        the rectangle that screen-reading brains assume.  Best effort.
        """
        if browser_raw(self.game).get("use_viewport", False) is not True:
            return False
        pattern = browser_raw(self.game).get("window_pattern", DEFAULT_WINDOW_PATTERN)
        deadline = time.monotonic() + timeout
        try:
            while not (cancel is not None and cancel.is_set()):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                # The title appears only once the page has loaded.
                window_id = self.xkit.find_window(pattern, timeout=min(0.3, remaining))
                if window_id is None:
                    time.sleep(min(0.1, remaining))
                    continue
                if self.xkit.place_undecorated(
                    window_id,
                    *browser_window_rect(self.g, self.game),
                    timeout=max(0.0, deadline - time.monotonic()),
                    cancel=cancel,
                ):
                    return True
                break
        except (OSError, ValueError) as exc:
            print(f"docich: 警告: browser window 配置エラー: {type(exc).__name__}", file=sys.stderr)
        print("docich: 警告: browser window の枠を除去・配置できません", file=sys.stderr)
        return False

    def _probe_expected_url(self, deadline: float, cancel) -> None:
        expected = str(browser_raw(self.game).get("url") or "")
        timeout_message = "DevTools で期待URLのページを確認できません"
        while True:
            if cancel is not None and cancel.is_set():
                raise ReadinessTimeoutError("adapter call はcancelされました")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ReadinessTimeoutError(timeout_message)
            try:
                pages = self._devtools_pages(min(remaining, READY_IO_TIMEOUT_S))
            except (urllib.error.URLError, OSError, ValueError):
                pages = []
            if any(expected in str(page.get("url", "")) for page in pages):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ReadinessTimeoutError(timeout_message)
                # Both steps are presentation-only and best effort: leave at
                # least half of the remaining request budget to the switch.
                self._install_game_key_scroll_guard(
                    expected, min(HOOK_INSTALL_BUDGET_S, remaining / 2), cancel
                )
                self._place_viewport_window(
                    min(WINDOW_PLACE_BUDGET_S, max(0.0, deadline - time.monotonic()) / 2),
                    cancel,
                )
                if cancel is not None and cancel.is_set():
                    raise ReadinessTimeoutError("adapter call はcancelされました")
                return
            self._poll_wait(deadline, cancel, timeout_message)

    def _probe_launch_command(self, deadline: float, cancel) -> None:
        probe = browser_raw(self.game).get("readiness_probe") or {"type": "process"}
        if not isinstance(probe, dict):
            raise AdapterError("[browser] readiness_probe はテーブルである必要があります")
        probe_type = probe.get("type", "process")
        if probe_type == "process":
            return  # 既に pane 生存を確認済み
        if probe_type == "window":
            pattern = str(probe.get("window_pattern") or DEFAULT_WINDOW_PATTERN)
            timeout_message = "期待するwindowが見つかりません"
            while True:
                if cancel is not None and cancel.is_set():
                    raise ReadinessTimeoutError("adapter call はcancelされました")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ReadinessTimeoutError(timeout_message)
                try:
                    window_id = self.xkit.find_window(
                        pattern, timeout=min(remaining, READY_IO_TIMEOUT_S)
                    )
                except TimeoutExpired:
                    window_id = None
                if window_id is not None:
                    return
                self._poll_wait(deadline, cancel, timeout_message)
        if probe_type == "http":
            target = str(probe.get("url") or "")
            timeout_message = f"http probe が応答しません: {target}"
            while True:
                if cancel is not None and cancel.is_set():
                    raise ReadinessTimeoutError("adapter call はcancelされました")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ReadinessTimeoutError(timeout_message)
                try:
                    with urllib.request.urlopen(
                        target, timeout=min(remaining, READY_IO_TIMEOUT_S)
                    ) as response:
                        if 200 <= response.status < 300:
                            return
                except (urllib.error.URLError, OSError):
                    pass
                self._poll_wait(deadline, cancel, timeout_message)
        if probe_type == "argv":
            argv = probe.get("command")
            timeout_message = "argv probe が成功しません"
            while True:
                if cancel is not None and cancel.is_set():
                    raise ReadinessTimeoutError("adapter call はcancelされました")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise ReadinessTimeoutError(timeout_message)
                try:
                    result = procs.run(
                        [str(c) for c in argv],
                        timeout=min(remaining, READY_IO_TIMEOUT_S),
                    )
                except TimeoutExpired:
                    result = None
                if result is not None and result.returncode == 0:
                    return
                self._poll_wait(deadline, cancel, timeout_message)
        raise AdapterError(f"[browser] readiness_probe.type が不正です: {probe_type}")

    def alive(self, deadline: float, cancel) -> bool:
        self._check_active(deadline, cancel)
        target = self._game_window_target()
        if not self.tmux.window_target_exists(target):
            return False
        self._verify_window_ownership(target, "game")
        states = self.tmux.pane_states_checked(target)
        return not any(pane.dead for pane in states)

    def cleanup_runtime(self, deadline: float, cancel) -> None:
        for name, role in (
            (self.spec.agent_window, "agent"),
            (self.spec.game_window, "game"),
        ):
            self._check_active(deadline, cancel)
            target = f"{SESSION}:{name}"
            if self.tmux.window_target_exists(target):
                self._check_active(deadline, cancel)
                self.tmux.kill_window_owned(target, self._ownership(role))

    def start_agent(self, deadline: float, cancel) -> None:
        self._check_active(deadline, cancel)
        target = self._agent_window_target()
        if self.tmux.window_target_exists(target):
            self._verify_window_ownership(target, "agent")
            return
        self._check_active(deadline, cancel)
        self.tmux.create_window_owned(
            self.spec.agent_window,
            self._agent_command(),
            self._ownership("agent"),
        )
        self._check_active(deadline, cancel)

    def stop_agent(self, deadline: float, cancel) -> None:
        self._check_active(deadline, cancel)
        target = self._agent_window_target()
        if self.tmux.window_target_exists(target):
            self._check_active(deadline, cancel)
            self.tmux.kill_window_owned(target, self._ownership("agent"))
