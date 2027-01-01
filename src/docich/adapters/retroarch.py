"""RetroArch adapters.

Legacy :class:`RetroArchAdapter` keeps the fixed ``run/retroarch/retroarch.cfg``
and the fixed network command port for the current CLI lifecycle.
:class:`RetroArchCoordinatorAdapter` is the P2 runtime-aware adapter: it writes
a generation-specific cfg inside the runtime directory, binds a
generation-derived network command port, runs the emulator in the runtime's
game window and confirms readiness on that runtime's own port (design v2 §4.2).
"""
from __future__ import annotations

import glob
import os
import re
import sys
import time
from contextlib import nullcontext
from pathlib import Path

from .. import procs
from ..actions import Action
from ..hold_until import INPUT_WAIT_S, LOOK_TIMEOUT_S, hold_until_command
from ..hanjuku_family import ORIGINAL, SPEEDRUN, hotload, is_hanjuku, module
from ..game_switch import (DeadlineExceededError, ReadinessTimeoutError, RuntimeSpec,
                           RoundBoundaryUnsupportedError, atomic_write_json)
from ..netcmd import send_ra_cmd
from ..retroarch_boundary import (BOUNDARY_FILE, MANUAL_SAVE_FILE, checkpoint_digest, identity,
                                 input_gate, matches, read_record, require_input_open)
from ..naming import runtime_directory
from ..x11_capture import capture as capture_window
from ..xkit import XKit
from ..tmux import SESSION, Tmux, TmuxOwnership
from .base import Adapter, AdapterError, Observation

WINDOW_PATTERN = "RetroArch"
NETWORK_CMD_PORT = 55355
# 半熟のミラー(ffplay x11grab)の取り込みfps。放送エンコーダは30fpsで、15は各フレームを
# 2回表示するため割り切れて不揃いにならない。30fpsのミラーは本番VMで約40%のCPUを使い、
# CPU飽和(PSI約70%)で音声のq overrunを起こしていた(docich#1811)。ミラーは表示専用で、
# bot の画面認識は別経路(隔離ディスプレイ)なので認識には影響しない。
HANJUKU_MIRROR_FRAMERATE = 15
# Speedrun: an A hold this long is a fast-forward of text or an effect. It stays
# down for this much longer, until the next action, because reading the next
# frame and deciding take about 0.9 s during which the text ran at normal speed.
FAST_FORWARD_HOLD_MS = 1000
FAST_FORWARD_TAIL_MS = 1000
RELEASE_GAP_S = 0.05        # three frames: a new press must be seen as one
# Speedrun: the picture after a short press is taken this long after the release.
# Starting ffmpeg used to provide that delay by accident (it read the pixels about
# 115-240 ms after its start), then spent another 50-100 ms on writing and exiting.
SETTLE_AFTER_RELEASE_S = 0.15
NETWORK_PORT_RANGE = 1000
RA_READY_POLL_S = 0.5
RA_READY_IO_TIMEOUT_S = 0.1
# Dead-runtime proof needs two spaced probes: one lost 0.1 s UDP round trip
# under CPU saturation (load 25+ in docich#4144) must not release a live
# runtime without a boundary (docich#4193, follow-up of #4190).
DEAD_PROBE_SPACING_S = 2.0
MANUAL_SAVE_TIMEOUT_S = 10.0
STALLED_TERMINAL_REASONS = frozenset({'screen_stalled', 'input_stalled'})


class ManualSaveTimeout(AdapterError):
    """A save attempt timed out while its outer operation is still live."""

# core = "auto" の探索順 (architecture.md §4.1)。
CORE_CANDIDATES = ("snes9x", "bsnes_mercury_performance", "bsnes_mercury_balanced")

# 意味ボタン -> (RetroArch cfg 値, xdotool キー名)。既定マップ (architecture.md §3.3)。
DEFAULT_BUTTONS: dict[str, tuple[str, str]] = {
    "a": ("x", "x"),
    "b": ("z", "z"),
    "x": ("s", "s"),
    "y": ("a", "a"),
    "l": ("q", "q"),
    "r": ("w", "w"),
    "start": ("enter", "Return"),
    "select": ("rshift", "Shift_R"),
    "up": ("up", "Up"),
    "down": ("down", "Down"),
    "left": ("left", "Left"),
    "right": ("right", "Right"),
}

# pad_map で上書きされた RetroArch cfg トークンを xdotool キー名へ変換する表。
_TOKEN_TO_XDOTOOL = {
    "enter": "Return",
    "rshift": "Shift_R",
    "lshift": "Shift_L",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "space": "space",
}


def _token_to_xdotool(token: str) -> str:
    if token in _TOKEN_TO_XDOTOOL:
        return _TOKEN_TO_XDOTOOL[token]
    if len(token) == 1 and token.isalnum():
        return token
    raise AdapterError(
        f"pad_map の値 '{token}' を xdotool キー名に変換できません "
        f"(対応: {sorted(_TOKEN_TO_XDOTOOL)} または英数字 1 文字)"
    )


# --- shared [retroarch] helpers -------------------------------------------


def retroarch_raw(game) -> dict:
    raw = game.raw.get("retroarch", {})
    if not isinstance(raw, dict):
        raise AdapterError("[retroarch] はテーブルである必要があります")
    return raw


def resolved_buttons(game) -> dict[str, tuple[str, str]]:
    pad_map = retroarch_raw(game).get("pad_map", {}) or {}
    if not isinstance(pad_map, dict):
        raise AdapterError("[retroarch.pad_map] はテーブルである必要があります")
    unknown = [k for k in pad_map if k not in DEFAULT_BUTTONS]
    if unknown:
        raise AdapterError(
            f"pad_map に不正なボタン名があります: {unknown} (使用可能: {sorted(DEFAULT_BUTTONS)})"
        )
    result: dict[str, tuple[str, str]] = {}
    for button, (cfg_val, xdotool_key) in DEFAULT_BUTTONS.items():
        if button in pad_map:
            token = pad_map[button]
            if not isinstance(token, str) or not token:
                raise AdapterError(f"pad_map.{button} は空でない文字列である必要があります")
            cfg_val = token
            xdotool_key = _token_to_xdotool(token)
        result[button] = (cfg_val, xdotool_key)
    return result


def resolve_rom(g, game) -> Path:
    rom = retroarch_raw(game).get("rom")
    if not rom:
        raise AdapterError(f"[retroarch] に rom が設定されていません ({game.path})")
    p = Path(rom)
    if not p.is_absolute():
        p = g.repo_root / p
    if not p.is_file():
        raise AdapterError(
            f"自己吸い出しした ROM を {p} に配置してください (games/roms/README.md 参照)"
        )
    return p


def resolve_core(game) -> str:
    core = retroarch_raw(game).get("core", "auto") or "auto"
    if core != "auto":
        p = Path(core)
        if not p.is_file():
            raise AdapterError(f"指定された core が見つかりません: {p}")
        return str(p)
    for candidate in CORE_CANDIDATES:
        matches = sorted(glob.glob(f"/usr/lib/*/libretro/{candidate}_libretro.so"))
        if matches:
            return matches[0]
    raise AdapterError(
        "RetroArch のコアが見つかりません。`sudo apt install libretro-snes9x` 等でコアを"
        "インストールするか、core に .so の絶対パスを指定してください"
    )


def retroarch_audio(g, game) -> tuple[bool, str]:
    """A game may use the existing broadcast bus without owning that bus."""
    raw = retroarch_raw(game)
    enabled = raw.get("audio_enabled", g.audio.enabled)
    sink = raw.get("audio_sink", g.audio.sink_name)
    if type(enabled) is not bool:
        raise AdapterError("retroarch.audio_enabled must be a boolean")
    if not isinstance(sink, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+", sink):
        raise AdapterError("retroarch.audio_sink must be a PulseAudio sink name")
    return enabled, sink


def retroarch_audio_volume(game):
    """Optional per-game stream volume (percent) applied to this game only."""
    value = retroarch_raw(game).get("audio_volume_percent")
    if value is not None and (type(value) is not int or not 1 <= value <= 150):
        raise AdapterError("retroarch.audio_volume_percent must be an integer from 1 to 150")
    return value


def retroarch_projection_sdl_software_render(game) -> bool:
    """CPU renderer for the projection ffplay only, never RetroArch itself."""
    value = retroarch_raw(game).get("projection_sdl_software_render", True)
    if type(value) is not bool:
        raise AdapterError("[retroarch] projection_sdl_software_render は真偽値である必要があります")
    return value


def retroarch_cfg_lines(g, game, cfg_path: Path, network_port: int) -> list[str]:
    buttons = resolved_buttons(game)
    d = g.display
    audio_enabled, audio_sink = retroarch_audio(g, game)
    audio_enable = "true" if audio_enabled else "false"
    retroarch_audio_volume(game)       # validate early, before any process starts
    latency = retroarch_raw(game).get("audio_latency_ms")
    if latency is not None and (type(latency) is not int or not 8 <= latency <= 512):
        raise AdapterError("retroarch.audio_latency_ms must be an integer from 8 to 512")
    rdir = cfg_path.parent

    lines = [
        'input_driver = "sdl2"',
        'video_driver = "sdl2"',
        'audio_driver = "pulse"',
        f'audio_enable = "{audio_enable}"',
        *([f'audio_device = "{audio_sink}"'] if audio_enabled else []),
        *([f'audio_latency = "{latency}"'] if audio_enabled and latency is not None else []),
        'video_fullscreen = "true"',
        f'video_fullscreen_x = "{d.width}"',
        f'video_fullscreen_y = "{d.height}"',
        'pause_nonactive = "false"',
        'config_save_on_exit = "false"',
        'menu_driver = "rgui"',
        'gamemode_enable = "false"',
        'network_cmd_enable = "true"',
        f'network_cmd_port = "{network_port}"',
        f'savestate_directory = "{rdir / "states"}"',
        f'savefile_directory = "{rdir / "saves"}"',
        f'system_directory = "{rdir / "system"}"',
        # 誤爆でエミュレータが終了するのを防ぐ (停止は SIGTERM 経由。architecture.md §4.1)
        'input_exit_emulator = "nul"',
    ]
    for button, (cfg_val, _xdotool_key) in buttons.items():
        lines.append(f'input_player1_{button} = "{cfg_val}"')
    if d.viewport_width > 0:
        # Keep the core's ordinary window scale/aspect, independently of the
        # broadcast rectangle. presentation.py scales only its captured image.
        lines = [line for line in lines if not line.startswith('video_fullscreen')]
        lines += ['video_fullscreen = "false"', 'video_scale = "3.0"',
                  'video_force_aspect = "true"', 'video_crop_overscan = "false"',
                  'savestate_auto_index = "false"', 'state_slot = "0"']
    # [retroarch] force_aspect = false asks for the core's raw pixels (Snes9x
    # 256x224) instead of the 4:3 window (299x224). The deterministic screen
    # signatures match 8-pixel glyph cells exactly, so a horizontally stretched
    # 299-wide capture reads as zero text (g1163 2026-11-10 04:39: live card
    # select parsed to ''; the 256x224 fixture parsed in full).
    force_aspect = retroarch_raw(game).get("force_aspect")
    if force_aspect is not None:
        if type(force_aspect) is not bool:
            raise AdapterError("[retroarch] force_aspect は真偽値である必要があります")
        value = "true" if force_aspect else "false"
        lines = [line for line in lines if not line.startswith('video_force_aspect')]
        lines.append(f'video_force_aspect = "{value}"')
    if is_hanjuku(game) and hotload(game).enabled(game):
        if d.viewport_width > 0:
            # Keep the core's aspect ratio at the small window scale (Snes9x:
            # 299x224). An explicit [retroarch] force_aspect overrides this.
            lines = [line for line in lines if not line.startswith('video_scale =')]
            lines.append('video_scale = "1.0"')
            if force_aspect is False:
                lines = [line for line in lines if not line.startswith('video_force_aspect')]
                lines.append('video_force_aspect = "false"')
        # Stable native pixels for the deterministic screen signatures.
        lines += ['video_smooth = "false"',
                  # Paused LOAD/SAVE/slot OSD persists over native dialogue
                  # (g704: State slot #0 hid two glyphs). Keep the observed
                  # game pixels readable without weakening restore evidence.
                  'video_font_enable = "false"',
                  # Custom configs may have no core-info search directory. The
                  # loaded core still has to provide a nonzero serialize size.
                  'core_info_savestate_bypass = "true"',
                  'sort_savestates_enable = "false"',
                  'sort_savestates_by_content_enable = "false"']
    return lines


def retroarch_command(g, game, cfg_path: Path) -> list[str]:
    rom = resolve_rom(g, game)
    core = resolve_core(game)
    # dbus-run-session が無いと GameMode 統合の dbus 呼び出しで abort する (architecture.md §9-1b)。
    return [
        "dbus-run-session", "--", "retroarch",
        "--config", str(cfg_path),
        "-L", str(core),
        str(rom),
    ]


def retroarch_network_port(generation: int) -> int:
    """Generation-derived network command port (replace mode: no concurrent
    runtimes, but the deterministic offset avoids stale-runtime collisions)."""
    return NETWORK_CMD_PORT + (generation % NETWORK_PORT_RANGE)


def _docich_bin() -> str:
    return str(Path(__file__).resolve().parents[3] / "bin" / "docich")


class RetroArchAdapter(Adapter):
    name = "retroarch"

    def __init__(self, ctx):
        super().__init__(ctx)
        self._window_id: str | None = None
        self._rom_path: Path | None = None
        self._core_path: str | None = None

    # --- rom / core resolution ----------------------------------------

    def _resolve_rom(self) -> Path:
        return resolve_rom(self.ctx.g, self.ctx.game)

    def _resolve_core(self) -> str:
        return resolve_core(self.ctx.game)

    def _resolved_buttons(self) -> dict[str, tuple[str, str]]:
        return resolved_buttons(self.ctx.game)

    def _cfg_path(self) -> Path:
        return self.ctx.state.retroarch_dir / "retroarch.cfg"

    def _runtime_dir(self) -> Path | None:
        fence = self.ctx.fence
        if fence is not None:
            return runtime_directory(self.ctx.g.state_dir, fence.runtime_id)
        if self.ctx.g.display.viewport_width > 0:
            raise AdapterError("contained RetroArch I/O requires a runtime fence")
        return None

    def _source(self):
        runtime_dir = self._runtime_dir()
        if self.ctx.g.display.viewport_width <= 0:
            return self.ctx.xkit, None
        state = read_record(runtime_dir / "presentation.json")
        if (state.get("status") not in {"ready", "presentation_failed"} or not isinstance(state.get("display"), str)
                or not state["display"].startswith(":")
                or not state["display"][1:].isdigit()
                or state["display"] == self.ctx.g.display.name
                or not str(state.get("window", "")).isdigit()
                or any(type(state.get(k)) is not int or state[k] <= 0
                       for k in ("width", "height"))):
            raise AdapterError("RetroArch native presentation is not ready")
        return XKit(state["display"]), state

    # --- Adapter contract ------------------------------------------------

    def prepare(self) -> None:
        self._rom_path = self._resolve_rom()
        self._core_path = self._resolve_core()

        cfg_path = self._cfg_path()
        rdir = cfg_path.parent
        states_dir = rdir / "states"
        saves_dir = rdir / "saves"
        system_dir = rdir / "system"
        for d in (rdir, states_dir, saves_dir, system_dir):
            d.mkdir(parents=True, exist_ok=True)

        lines = retroarch_cfg_lines(self.ctx.g, self.ctx.game, cfg_path, NETWORK_CMD_PORT)
        cfg_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def command(self) -> list[str]:
        rom = self._rom_path or self._resolve_rom()
        core = self._core_path or self._resolve_core()
        # dbus-run-session が無いと GameMode 統合の dbus 呼び出しで abort する (architecture.md §9-1b)。
        return [
            "dbus-run-session", "--", "retroarch",
            "--config", str(self._cfg_path()),
            "-L", str(core),
            str(rom),
        ]

    def observe(self) -> Observation:
        self._check_fence()
        d = self.ctx.g.display
        out_path = self.ctx.state.screenshots_dir / "latest.png"
        # Stable Hanjuku hot-load trampoline (#1469): both long-lived observers
        # run the deployed logic generation, not the one this process happened
        # to import at start-up.
        family_game = (self.ctx.game.name
                       if is_hanjuku(self.ctx.game.name) else ORIGINAL)
        hotload_module = hotload(family_game)
        runtime_dir = self._runtime_dir()
        scripted = hotload_module.enabled(self.ctx.game) and runtime_dir is not None
        if scripted:
            out_path = runtime_dir / 'screenshots' / 'latest.png'
            # Honour the brain's autosave request here too: a held screen sends
            # no action, so act() alone would never perform the save (g1163
            # 2026-11-10 20:38: the request sat unread for minutes).
            self._honor_autosave(runtime_dir)
        meta = {}
        # Both the agent and the corner monitor observe. Serialize capture,
        # decode and terminal evidence with actual pad input for this runtime.
        with (input_gate(runtime_dir, time.monotonic() + 15) if scripted else nullcontext()):
            source, native = self._source()
            if native and scripted and self._captured_after_press(native, out_path):
                result = out_path
            elif native:
                result = source.screenshot(out_path, native["width"], native["height"],
                                           window_id=native["window"],
                                           **({'low_latency': True} if scripted else {}))
            else:
                result = source.screenshot(out_path, d.width, d.height)
            if scripted:
                frame = module(family_game, 'hanjuku_pixels').read_png(
                    Path(result)).resized()
                reply = send_ra_cmd('GET_STATUS', port=retroarch_network_port(self.ctx.fence.generation), wait_reply_s=.1)
                paused = bool(reply and reply.startswith('GET_STATUS PAUSED '))
                state = hotload_module.observe(
                    runtime_dir, hotload_module.runtime_identity(self.ctx.fence),
                    frame, playing=not paused)
                try:
                    # Side channel only: at most one daemon-thread LLM call
                    # for an off-chart request; the bot keeps holding meanwhile.
                    module(family_game, 'hanjuku_chart_worker').consider(
                        self.ctx.g, self.ctx.game, runtime_dir,
                        terminal=bool(state.get('terminal_reason') or state.get('terminal_candidate')))
                except Exception:
                    print('[hanjuku-chart-adjust] status=consider_failed', file=sys.stderr)
                meta = {'runtime_dir': str(runtime_dir),
                        'terminal_reason': state.get('terminal_reason'),
                        'terminal_candidate': state.get('terminal_candidate', False),
                        'hanjuku': state}
        return Observation(
            game=self.ctx.game.name,
            title=self.ctx.game.title,
            adapter=self.name,
            ts=time.time(),
            kind="screenshot",
            screenshot=str(result),
            meta=meta,
        )

    def _note_short_press(self, action) -> None:
        if self.ctx.game.name == SPEEDRUN and action.hold_ms < FAST_FORWARD_HOLD_MS:
            self._released_at = time.monotonic()

    def _captured_after_press(self, native, out_path) -> bool:
        """Take the picture that answers a short press without starting ffmpeg.

        Only the speedrun, and only right after a tap: readings that wait for an
        animation keep their pace, because several holds count observations.
        """
        released, self._released_at = getattr(self, "_released_at", None), None
        if released is None:
            return False
        time.sleep(max(0.0, released + SETTLE_AFTER_RELEASE_S - time.monotonic()))
        try:
            return capture_window(native["display"], native["window"],
                                  native["width"], native["height"], out_path)
        except (OSError, ValueError) as exc:
            print(f"docich: 警告: 画面の直接取得に失敗しました: {exc}", file=sys.stderr)
            return False

    def _ensure_focus(self) -> None:
        if self._window_id is None:
            self._window_id = self.ctx.xkit.find_window(WINDOW_PATTERN)
        if self._window_id is None:
            print(
                f"docich: 警告: {WINDOW_PATTERN} ウィンドウが見つかりません (フォーカスをスキップします)",
                file=sys.stderr,
            )
            return
        self.ctx.xkit.focus(self._window_id)

    def _honor_autosave(self, runtime_dir) -> None:
        """Perform a save the brain asked for (see hanjuku_run.request_autosave)."""
        family_game = (self.ctx.game.name
                       if is_hanjuku(self.ctx.game.name) else ORIGINAL)
        request = runtime_dir / module(family_game, 'hanjuku_run').AUTOSAVE_REQUEST
        try:
            if not request.exists():
                return
        except OSError:
            return
        try:
            # The live adapter is the legacy adapter: it has no _network_port,
            # so derive the port from the generation exactly like observe().
            port = retroarch_network_port(self.ctx.fence.generation)
            send_ra_cmd('SAVE_STATE', port=port, wait_reply_s=.2)
        except Exception as exc:
            print(f"docich: 警告: autosave に失敗しました: {exc}", file=sys.stderr)
            return
        try:
            request.unlink()
        except OSError:
            pass

    def act(self, action: Action) -> None:
        self._check_fence()
        runtime_dir = self._runtime_dir()
        family_game = (self.ctx.game.name
                       if is_hanjuku(self.ctx.game.name) else ORIGINAL)
        hotload_module = hotload(family_game)
        with (input_gate(runtime_dir, time.monotonic() + INPUT_WAIT_S) if runtime_dir else nullcontext()):
            if runtime_dir:
                self._honor_autosave(runtime_dir)
                require_input_open(runtime_dir)
                if hotload_module.enabled(self.ctx.game):
                    run = hotload_module.load(runtime_dir, hotload_module.runtime_identity(self.ctx.fence))
                    if run.get('terminal_reason') or run.get('terminal_candidate'):
                        raise AdapterError('Hanjuku terminal evidence holds input')
            source, native = self._source()
            if native:
                # Never focus or inject into the broadcast presenter.
                self.ctx.xkit = source
                self._window_id = native["window"]
            self._act(action, native if hotload_module.enabled(self.ctx.game) else None)
            if runtime_dir and hotload_module.enabled(self.ctx.game):
                hotload_module.action_sent(runtime_dir, hotload_module.runtime_identity(self.ctx.fence), action)

    def _look(self, native):
        family_game = (self.ctx.game.name if is_hanjuku(self.ctx.game.name) else ORIGINAL)
        shot = self.ctx.xkit.screenshot(
            self._runtime_dir() / 'screenshots' / 'hold.png', native["width"], native["height"],
            window_id=native["window"], low_latency=True,
            timeout=LOOK_TIMEOUT_S)
        frame = module(family_game, 'hanjuku_pixels').read_png(Path(shot)).resized()
        return frame.rgb, frame.width

    def _act(self, action: Action, native=None) -> None:
        # The speedrun's L+R wait returns at once and stays held while the next
        # frame is read: blocking for the hold left the field at normal speed
        # for the other half of every cycle (g1841 2026-12-24).
        waiting = (action.type == "pad" and set(action.buttons) == {"l", "r"}
                   and self.ctx.game.name == SPEEDRUN)
        self._released_at = None
        held, self._background_hold = getattr(self, "_background_hold", None), None
        if held is not None:
            held, held_buttons = held
            keep = waiting and set(held_buttons) == {"l", "r"}
            held.cancel(release=not keep)
            if not keep:
                # Also when it has just ended by itself: that release may be
                # younger than one frame.
                time.sleep(RELEASE_GAP_S)
        if action.type == "pad":
            buttons = self._resolved_buttons()
            keys = []
            for button_name in action.buttons:
                if button_name not in buttons:
                    raise AdapterError(f"未知の pad ボタンです: {button_name}")
                keys.append(buttons[button_name][1])
            self._ensure_focus()
            if action.until == "command" and native:
                # The receipt must carry the measured hold, not the fallback.
                action.hold_ms = hold_until_command(
                    self.ctx.xkit, keys, lambda: self._look(native), action.hold_ms)
                return
            if waiting:
                self._background_hold = (
                    self.ctx.xkit.hold_in_background(keys, action.hold_ms + 500), ("l", "r"))
                return
            if (action.buttons == ["a"] and action.hold_ms >= FAST_FORWARD_HOLD_MS
                    and self.ctx.game.name == SPEEDRUN):
                self._background_hold = (self.ctx.xkit.hold_in_background(
                    keys, action.hold_ms + FAST_FORWARD_TAIL_MS), ("a",))
                time.sleep(action.hold_ms / 1000)
                return
            self.ctx.xkit.tap(keys, action.hold_ms)
            self._note_short_press(action)
            return
        if action.type == "tap_seq":
            if action.keys or not action.buttons:
                raise AdapterError("retroarch の tap_seq アクションには pad buttons が必要です")
            buttons = self._resolved_buttons()
            keys = []
            for button_name in action.buttons:
                if button_name not in buttons:
                    raise AdapterError(f"未知の pad ボタンです: {button_name}")
                keys.append(buttons[button_name][1])
            self._ensure_focus()
            self.ctx.xkit.tap_seq(keys, action.hold_ms, action.gap_ms, action.count)
            self._note_short_press(action)
            return
        if action.type == "key":
            self._ensure_focus()
            self.ctx.xkit.tap(action.keys, action.hold_ms)
            return
        if action.type == "wait":
            return
        raise AdapterError(f"retroarch アダプタは action type '{action.type}' に対応していません")


class RetroArchCoordinatorAdapter:
    """P2 runtime-aware RetroArch adapter (design v2 §4.2).

    One instance is bound to exactly one runtime.  It writes the cfg inside
    the runtime directory, binds a generation-derived network command port
    (no fixed-port collisions), runs the emulator in the runtime's game
    window with ownership tags, and confirms readiness on the runtime's own
    port instead of a generic window/screenshot check.
    """

    name = "retroarch"

    def __init__(self, g, game, spec: RuntimeSpec):
        self.g = g
        self.game = game
        self.spec = spec
        self.tmux = Tmux()
        self.agent_enabled = game.agent.enabled
        self.requires_round_boundary = game.lifecycle.require_round_boundary
        # stop historically bypasses draining; opt in without changing the
        # lifecycle of unrelated adapters in this RetroArch implementation.
        self.requires_stop_boundary = game.lifecycle.require_round_boundary
        self.round_boundary_timeout_s = game.lifecycle.boundary_timeout_s
        if not self.requires_round_boundary:
            # game_switch treats the callable boundary method itself as a
            # capability. Hide it for legacy RetroArch games so the lifecycle
            # policy remains a real opt-in, matching the CLI adapter.
            self.request_round_boundary = None
            self.cancel_round_boundary = None

    def _contained(self) -> bool:
        return self.g.display.viewport_width > 0

    def _presentation_path(self) -> Path:
        return self.spec.runtime_dir / "presentation.json"

    def _game_command(self) -> list[str]:
        command = retroarch_command(self.g, self.game, self._cfg_path())
        if not self._contained():
            return command
        d = self.g.display
        audio_enabled, audio_sink = retroarch_audio(self.g, self.game)
        volume = retroarch_audio_volume(self.game)
        scripted_hanjuku = (hotload(self.game.name).enabled
                            if is_hanjuku(self.game) else (lambda _game: False))
        return [sys.executable, str(Path(__file__).resolve().parents[1] / "presentation.py"),
                '--display', d.name, '--title', f'docich-present-{self.spec.runtime_id}',
                '--x', str(d.viewport_x), '--y', str(d.viewport_y),
                '--width', str(d.viewport_width), '--height', str(d.viewport_height),
                '--window-pattern', '^RetroArch',
                *(['--framerate', str(HANJUKU_MIRROR_FRAMERATE), '--nearest', '--align', 'right'] if scripted_hanjuku(self.game) else []),
                '--runtime-state', str(self._presentation_path()),
                # A shared display restart must not leave the broadcast game area
                # black: the presenter re-attaches its own projection, bounded
                # (#2097). If that budget is exhausted the state stays
                # presentation_failed and the operator recovery path remains.
                '--reproject-on-player-loss',
                *(['--projection-sdl-software-render']
                  if retroarch_projection_sdl_software_render(self.game) else []),
                *(['--audio-sink', audio_sink] if audio_enabled else []),
                *(['--audio-volume-percent', str(volume)] if audio_enabled and volume is not None else []),
                '--', *command]

    def _ownership(self, role: str) -> TmuxOwnership:
        return TmuxOwnership(
            runtime_id=self.spec.runtime_id,
            generation=self.spec.generation,
            role=role,
        )

    def _check_active(self, deadline: float, cancel, reason: str | None = None) -> None:
        if cancel is not None and cancel.is_set():
            raise DeadlineExceededError("adapter call はcancelされました")
        if time.monotonic() >= deadline:
            detail = "adapter call のdeadlineを超過しました"
            # #3149: the bare deadline message reaches request receipts and the
            # switch log, where the caller cannot tell which adapter wait died.
            # ``reason`` is a fixed literal per call site (the adapter-side
            # operation name), never exception text or runtime state (#986).
            if reason is not None:
                detail = f"{detail} ({reason})"
            raise DeadlineExceededError(detail)

    def _game_window_target(self) -> str:
        return f"{SESSION}:{self.spec.game_window}"

    def _agent_window_target(self) -> str:
        return f"{SESSION}:{self.spec.agent_window}"

    def _cfg_path(self) -> Path:
        return self.spec.runtime_dir / "retroarch.cfg"

    def _network_port(self) -> int:
        return retroarch_network_port(self.spec.generation)

    def _verify_window_ownership(self, target: str, role: str) -> None:
        expected = self._ownership(role)
        actual = self.tmux.read_window_ownership(target)
        if actual != expected:
            raise AdapterError(
                f"window ownershipが一致しません (expected={expected}, actual={actual})"
            )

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

    # --- CoordinatorAdapter contract -------------------------------------

    def preflight(self, deadline: float, cancel) -> None:
        self._check_active(deadline, cancel, "preflight")
        if self.game.lifecycle.require_round_boundary and not self._contained():
            raise AdapterError("safe RetroArch requires a private contained presentation")
        retroarch_projection_sdl_software_render(self.game)
        resolve_rom(self.g, self.game)
        resolve_core(self.game)
        scripted_hanjuku = (hotload(self.game.name).enabled
                            if is_hanjuku(self.game) else (lambda _game: False))
        if self._contained() and scripted_hanjuku(self.game) and procs.which("ffmpeg") is None:
            raise AdapterError("コマンドが見つかりません: ffmpeg")
        for binary in ("dbus-run-session", "retroarch", *(("Xvfb", "ffplay", "xdotool")
                                                        if self._contained() else ())):
            if procs.which(binary) is None:
                raise AdapterError(f"コマンドが見つかりません: {binary}")
        if self.agent_enabled and not Path(_docich_bin()).is_file():
            raise AdapterError(f"docich executable が見つかりません: {_docich_bin()}")
        self._check_active(deadline, cancel, "preflight")

    def materialize_runtime(self, deadline: float, cancel) -> None:
        self._check_active(deadline, cancel, "materialize_runtime")
        self.spec.runtime_dir.mkdir(parents=True, exist_ok=True)
        for d in ("states", "saves", "system"):
            (self.spec.runtime_dir / d).mkdir(parents=True, exist_ok=True)
        if is_hanjuku(self.game):
            module(self.game.name, 'hanjuku_resume').claim(self, deadline, cancel)
        cfg_path = self._cfg_path()
        lines = retroarch_cfg_lines(self.g, self.game, cfg_path, self._network_port())
        cfg_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self._check_active(deadline, cancel, "materialize_runtime")

        target = self._game_window_target()
        if self.tmux.window_target_exists(target):
            self._verify_window_ownership(target, "game")
            return
        self._check_active(deadline, cancel, "materialize_runtime")
        if self._contained():
            if read_record(self.spec.runtime_dir / BOUNDARY_FILE).get("status") == "reached":
                raise AdapterError("saved RetroArch runtime needs explicit checkpoint restoration")
            prior = read_record(self._presentation_path())
            if prior and prior.get("status") != "stopped":
                raise AdapterError("previous RetroArch child cleanup is unconfirmed")
            atomic_write_json(self._presentation_path(), {"status": "starting"})
        self.tmux.create_window_owned(
            self.spec.game_window,
            self._game_command(),
            self._ownership("game"),
            env={"DISPLAY": self.g.display.name},
        )
        self._check_active(deadline, cancel, "materialize_runtime")

    def readiness(self, deadline: float, cancel) -> None:
        self._check_active(deadline, cancel, "readiness")
        target = self._game_window_target()
        if not self.tmux.window_target_exists(target):
            raise ReadinessTimeoutError("game windowがありません")
        self._verify_window_ownership(target, "game")
        states = self.tmux.pane_states_checked(target)
        if any(pane.dead for pane in states):
            raise ReadinessTimeoutError("game paneがdeadです")
        # runtime 固有 network command port で status を確認する
        # (generic RetroArch window や screenshot の存在だけでは ready にしない)。
        self._probe_network_status(deadline, cancel, check=self._require_presenter_not_terminal)
        if self._contained():
            presenter = XKit(self.g.display.name)
            while True:
                self._check_active(deadline, cancel, "readiness")
                if not self.alive(deadline, cancel):
                    raise ReadinessTimeoutError("RetroArch presenter exited")
                state = self._require_presenter_not_terminal()
                if state.get("status") == "ready" and presenter.find_window(
                    f"^docich-present-{self.spec.runtime_id}$", timeout=0.1
                ):
                    if is_hanjuku(self.game):
                        module(self.game.name, 'hanjuku_resume').restore(self, deadline, cancel)
                    return
                time.sleep(min(0.05, max(0, deadline - time.monotonic())))

    def _require_presenter_not_terminal(self) -> dict:
        """Terminal presenter states never become ready: roll back now
        instead of holding the switch until its deadline (gen317)."""
        if not self._contained():
            return {}
        state = read_record(self._presentation_path())
        if state.get("status") in {"presentation_failed", "cleanup_failed", "stopped"}:
            raise ReadinessTimeoutError(f"RetroArch presentation is {state.get('status')}")
        return state

    def _probe_network_status(self, deadline: float, cancel, check=None) -> None:
        while True:
            if cancel is not None and cancel.is_set():
                raise ReadinessTimeoutError("adapter call はcancelされました")
            if check is not None:
                check()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ReadinessTimeoutError("network command port からの応答がありません")
            reply = send_ra_cmd(
                "GET_STATUS",
                port=self._network_port(),
                wait_reply_s=min(remaining, RA_READY_IO_TIMEOUT_S),
            )
            if reply is not None:
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ReadinessTimeoutError("network command port からの応答がありません")
            wait_s = min(remaining, RA_READY_POLL_S)
            if cancel is not None:
                if cancel.wait(wait_s):
                    raise ReadinessTimeoutError("adapter call はcancelされました")
            else:
                time.sleep(wait_s)

    def alive(self, deadline: float, cancel) -> bool:
        self._check_active(deadline, cancel, "alive")
        target = self._game_window_target()
        if not self.tmux.window_target_exists(target):
            if self._contained():
                record = read_record(self._presentation_path())
                if ((record or self._cfg_path().exists())
                        and record.get("status") != "stopped"
                        and not self._presentation_groups_stopped(record)):
                    raise AdapterError("RetroArch child shutdown is not confirmed")
            return False
        self._verify_window_ownership(target, "game")
        states = self.tmux.pane_states_checked(target)
        if self._contained() and any(pane.dead for pane in states):
            record = read_record(self._presentation_path())
            if (record.get("status") != "stopped"
                    and not self._presentation_groups_stopped(record)):
                raise AdapterError("RetroArch child shutdown is not confirmed")
        return not any(pane.dead for pane in states)

    @staticmethod
    def _presentation_groups_stopped(record: dict) -> bool:
        """Whether every child process group recorded by the presenter is gone.

        The presenter publishes ``stopped`` from its own ``finally`` block.
        A tmux teardown can escalate to SIGKILL while that block is still
        reaping children, leaving ``status='ready'`` with a valid groups list
        behind even though every child is gone.  Treat that stale record as
        proof only when all recorded groups are actually absent; an empty or
        malformed record stays unknown (fail closed).
        """
        groups = record.get("groups")
        if (not isinstance(groups, list) or not groups or len(groups) > 16):
            return False
        for pid in groups:
            if type(pid) is not int or pid < 2:
                return False
            try:
                os.killpg(pid, 0)
            except ProcessLookupError:
                continue
            except OSError:
                return False
            return False
        return True

    def agent_alive(self, deadline: float, cancel) -> bool:
        """Liveness of the agent window only; the game window is not consulted."""
        self._check_active(deadline, cancel, "agent_alive")
        target = self._agent_window_target()
        if not self.tmux.window_target_exists(target):
            return False
        self._verify_window_ownership(target, "agent")
        states = self.tmux.pane_states_checked(target)
        return not any(pane.dead for pane in states)

    def runtime_provably_dead(self, deadline: float, cancel) -> bool:
        """True when nothing of this contained runtime can still be saved.

        The safe-boundary contract protects a *live* game from being killed
        without a save.  A runtime whose tmux game/agent windows are gone and
        whose RetroArch command port no longer answers (two probes separated
        by ``DEAD_PROBE_SPACING_S``, so one lost round trip is not proof) has
        no state left to protect.  This probe exists so recovery can
        distinguish "the boundary has not arrived yet" from "the runtime died
        before it arrived" — the latter strands canonical in ``failed``
        forever because the missing boundary can never be produced (#4187,
        2026-11-14 tmux death; #4193 double probe).
        """
        if not self._contained():
            return False
        self._check_active(deadline, cancel, "runtime_provably_dead")
        if self.tmux.window_target_exists(self._game_window_target()):
            return False
        if self.tmux.window_target_exists(self._agent_window_target()):
            return False
        self._check_active(deadline, cancel, "runtime_provably_dead")
        # The command port is the last survivor when a presenter or a detached
        # RetroArch process outlives the window; a reply proves it is alive.
        # One unanswered 0.1 s probe is not proof of death: a saturated CPU can
        # drop a single round trip, and releasing a live runtime without its
        # boundary is destructive (#4193). Only two probes separated in time,
        # both unanswered, prove the runtime is gone.
        port = self._network_port()
        for attempt in range(2):
            if attempt:
                remaining = deadline - time.monotonic()
                if remaining <= DEAD_PROBE_SPACING_S + RA_READY_IO_TIMEOUT_S:
                    # No budget for a properly spaced second probe: death stays
                    # unproven, so the caller keeps the normal boundary path.
                    return False
                if cancel is not None:
                    if cancel.wait(DEAD_PROBE_SPACING_S):
                        raise DeadlineExceededError("adapter call はcancelされました")
                else:
                    time.sleep(DEAD_PROBE_SPACING_S)
                self._check_active(deadline, cancel, "runtime_provably_dead")
            reply = send_ra_cmd("GET_STATUS", port=port, wait_reply_s=.1)
            self._check_active(deadline, cancel, "runtime_provably_dead")
            if reply is not None:
                return False
        return True

    def _require_safe_cleanup(self, deadline: float, cancel) -> None:
        if self._contained():
            from ..agent.fence import read_canonical
            state = read_canonical(self.g.state_dir)
            committed = any(isinstance(state.get(slot), dict) and
                            state[slot].get("runtime_id") == self.spec.runtime_id
                            for slot in ("active", "previous"))
            if committed and self.runtime_provably_dead(deadline, cancel):
                # Nothing can be saved any more, so the boundary requirement
                # would only make the dead runtime unreleasable.
                return
            if committed:
                record = read_record(self.spec.runtime_dir / BOUNDARY_FILE)
                if not matches(record, self.spec, record.get("request_id")) or record.get("status") != "reached":
                    raise AdapterError("RetroArch committed runtime has no safe boundary")
                hotload_module = hotload(
                    self.game.name if is_hanjuku(self.game) else ORIGINAL)
                if is_hanjuku(self.game) and hotload_module.enabled(self.game):
                    if record.get('outcome') in {'suspended', 'manual_forced_stop'}:
                        self._verify_manual_boundary(record, deadline, cancel, allow_stopped=True)
                        return
                    terminal = hotload_module.terminal(
                        self.spec.runtime_dir, hotload_module.runtime_identity(self.spec))
                    if (terminal and record.get('outcome') == terminal['terminal_reason']
                            and record.get('frame_sha256') == terminal['frame_sha256']):
                        if terminal['terminal_reason'] in STALLED_TERMINAL_REASONS:
                            self._verify_stall_boundary(record, deadline, cancel, allow_stopped=True)
                        return
                    raise AdapterError('Hanjuku terminal evidence is missing')
                if self.tmux.window_target_exists(self._game_window_target()):
                    states = self.tmux.pane_states_checked(self._game_window_target())
                    if not any(pane.dead for pane in states):
                        self._require_paused(deadline, cancel)
                        if checkpoint_digest(self._checkpoint(record["checkpoint"]), deadline, cancel) != record.get("sha256"):
                            raise AdapterError("RetroArch checkpoint changed before cleanup")

    def can_release_terminal_previous(self, deadline: float, cancel) -> bool:
        """Only an identity-bound, acknowledged Hanjuku terminal may be released."""
        self._check_active(deadline, cancel, "can_release_terminal_previous")
        if not self._contained() or not is_hanjuku(self.game):
            return False
        run_module = module(self.game.name, 'hanjuku_run')
        if not run_module.enabled(self.game):
            return False
        run = run_module.load(self.spec.runtime_dir, run_module.runtime_identity(self.spec))
        if run.get('terminal_reason') is not None and run['terminal_reason'] not in run_module.TERMINAL_REASONS:
            raise AdapterError('unknown Hanjuku terminal reason')
        terminal = run_module.terminal(
            self.spec.runtime_dir, run_module.runtime_identity(self.spec))
        if terminal is None:
            return False
        self._require_safe_cleanup(deadline, cancel)
        return True

    def can_release_dead_previous(self, deadline: float, cancel) -> bool:
        """A committed Hanjuku runtime that is provably gone may be released.

        Only the *absence* of every live part of the runtime (game window,
        agent window, RetroArch command port) authorises this.  A runtime that
        still answers is never released here: it owes a boundary first.
        """
        self._check_active(deadline, cancel, "can_release_dead_previous")
        if (not self._contained() or not is_hanjuku(self.game)
                or not module(self.game.name, 'hanjuku_run').enabled(self.game)):
            return False
        return self.runtime_provably_dead(deadline, cancel)

    def cleanup_runtime(self, deadline: float, cancel) -> None:
        self._require_safe_cleanup(deadline, cancel)
        for name, role in (
            (self.spec.agent_window, "agent"),
            (self.spec.game_window, "game"),
        ):
            self._check_active(deadline, cancel, "cleanup_runtime")
            target = f"{SESSION}:{name}"
            if self.tmux.window_target_exists(target):
                self._check_active(deadline, cancel, "cleanup_runtime")
                self.tmux.kill_window_owned(target, self._ownership(role))

    def request_round_boundary(self, request_id: str, deadline: float, cancel) -> None:
        if not self._contained():
            raise RoundBoundaryUnsupportedError("RetroArch safe boundary requires private presentation")
        if is_hanjuku(self.game) and hotload(self.game.name).enabled(self.game):
            return self._request_script_boundary(request_id, deadline, cancel)
        path = self.spec.runtime_dir / BOUNDARY_FILE
        with input_gate(self.spec.runtime_dir, deadline, cancel):
            self._check_active(deadline, cancel, "request_round_boundary")
            record = read_record(path)
            if record and record.get("status") != "cancelled":
                if not matches(record, self.spec, request_id):
                    raise AdapterError("RetroArch boundary identity mismatch")
            else:
                atomic_write_json(path, dict(identity(self.spec, request_id),
                                             status="waiting", requested_ns=time.time_ns()))
        while True:
            self._check_active(deadline, cancel, "request_round_boundary")
            if not self.alive(deadline, cancel):
                raise AdapterError("RetroArch exited without a safe boundary")
            with input_gate(self.spec.runtime_dir, deadline, cancel):
                record = read_record(path)
                if not matches(record, self.spec, request_id):
                    raise AdapterError("RetroArch boundary identity changed")
                if record.get("status") == "reached":
                    checkpoint = self._checkpoint(record["checkpoint"])
                    if checkpoint_digest(checkpoint, deadline, cancel) != record.get("sha256"):
                        raise AdapterError("RetroArch checkpoint changed")
                    self._require_paused(deadline, cancel)
                    return
                if record.get("status") != "waiting":
                    raise AdapterError("RetroArch boundary needs explicit recovery")
            if cancel is not None:
                cancel.wait(min(0.05, max(0, deadline - time.monotonic())))
            else:
                time.sleep(min(0.05, max(0, deadline - time.monotonic())))

    def _request_script_boundary(self, request_id, deadline, cancel):
        """Wait for game-over/stasis evidence while the bot continues playing."""
        hotload_module = hotload(self.game.name)
        path = self.spec.runtime_dir / BOUNDARY_FILE
        while True:
            self._check_active(deadline, cancel, "_request_script_boundary")
            if not self.alive(deadline, cancel):
                raise AdapterError('Hanjuku exited before terminal evidence')
            with input_gate(self.spec.runtime_dir, deadline, cancel):
                record = read_record(path)
                if record and record.get('status') != 'cancelled' and not matches(record, self.spec, request_id):
                    raise AdapterError('Hanjuku boundary identity mismatch')
                if not record or record.get('status') == 'cancelled':
                    # The fence must exist before any slow save/verification
                    # work: an outer deadline expiring inside the first save
                    # attempt otherwise left no record at all and the input
                    # gate failed open (test_outer_deadline_does_not_authorize
                    # _forced_stop: record must read 'waiting' even when the
                    # boundary wait is interrupted). This is the single write
                    # per iteration: ``record`` is read once per loop pass, so
                    # the trailing repeat of this block was guaranteed to
                    # fire with the same stale precondition and has been
                    # removed (docich#8579).
                    atomic_write_json(path, dict(identity(self.spec, request_id), status='waiting',
                                                requested_ns=time.time_ns()))
                terminal = hotload_module.terminal(
                    self.spec.runtime_dir, hotload_module.runtime_identity(self.spec))
                manual = read_record(self.spec.runtime_dir / MANUAL_SAVE_FILE)
                if not terminal and manual and matches(manual, self.spec, request_id):
                    if record.get('status') == 'reached':
                        self._verify_manual_boundary(record, deadline, cancel)
                        return
                    try:
                        self._save_manual_boundary(request_id, deadline, cancel)
                    except ManualSaveTimeout:
                        self._check_active(deadline, cancel, "_request_script_boundary")
                        manual = read_record(self.spec.runtime_dir / MANUAL_SAVE_FILE)
                        if not matches(manual, self.spec, request_id) or manual.get('allow_unsaved_stop') is not True:
                            raise
                        self._verify_manual_content(deadline, cancel)
                        atomic_write_json(path, dict(identity(self.spec, request_id),
                            status='reached', outcome='manual_forced_stop', save_error='save_timeout'))
                    return
                if terminal:
                    if terminal['terminal_reason'] in STALLED_TERMINAL_REASONS:
                        if record.get('status') == 'reached':
                            self._verify_stall_boundary(record, deadline, cancel)
                        else:
                            # Stasis is recoverable progress, not a lost game.
                            # A missing/failed save must keep this runtime alive;
                            # the manual-stop unsaved policy does not apply.
                            self._save_checkpoint_boundary(request_id, deadline, cancel,
                                outcome=terminal['terminal_reason'],
                                frame_sha256=terminal['frame_sha256'])
                        return
                    atomic_write_json(path, dict(identity(self.spec, request_id), status='reached',
                        outcome=terminal['terminal_reason'], frame_sha256=terminal['frame_sha256']))
                    return
            if cancel is not None:
                cancel.wait(.1)
            else:
                time.sleep(.1)

    def _verify_manual_boundary(self, record, deadline, cancel, *, allow_stopped=False):
        if record.get('outcome') != 'manual_forced_stop':
            return self._verify_manual_save(record, deadline, cancel, allow_stopped=allow_stopped)
        self._check_active(deadline, cancel, "_verify_manual_boundary")
        manual = read_record(self.spec.runtime_dir / MANUAL_SAVE_FILE)
        if (not matches(manual, self.spec, record.get('request_id'))
                or manual.get('allow_unsaved_stop') is not True
                or record.get('save_error') != 'save_timeout'):
            raise AdapterError('Hanjuku unsaved stop authorization mismatch')
        if not allow_stopped:
            self._verify_manual_content(deadline, cancel)

    def _verify_manual_content(self, deadline, cancel):
        self._check_active(deadline, cancel, "_verify_manual_content")
        self._verify_window_ownership(self._game_window_target(), 'game')
        reply = send_ra_cmd('GET_STATUS', port=self._network_port(), wait_reply_s=.1)
        self._check_active(deadline, cancel, "_verify_manual_content")
        fields = reply.split(' ', 2) if reply else []
        if (len(fields) != 3 or fields[0] != 'GET_STATUS' or fields[1] not in {'PLAYING', 'PAUSED'}
                or len(fields[2].split(',')) < 2
                or fields[2].strip().split(',')[1] != resolve_rom(self.g, self.game).stem):
            raise AdapterError('Hanjuku force-stop content identity is unconfirmed')

    def _verify_manual_save(self, record, deadline, cancel, *, allow_stopped=False):
        manual = read_record(self.spec.runtime_dir / MANUAL_SAVE_FILE)
        if (not matches(manual, self.spec, record.get('request_id'))
                or record.get('outcome') != 'suspended'):
            raise AdapterError('Hanjuku manual save request mismatch')
        self._verify_saved_checkpoint(record, deadline, cancel, allow_stopped=allow_stopped)

    def _verify_stall_boundary(self, record, deadline, cancel, *, allow_stopped=False):
        run_module = module(self.game.name, 'hanjuku_run')
        terminal = run_module.terminal(
            self.spec.runtime_dir, run_module.runtime_identity(self.spec))
        if (not terminal or terminal['terminal_reason'] not in STALLED_TERMINAL_REASONS
                or record.get('status') != 'reached'
                or not matches(record, self.spec, record.get('request_id'))
                or record.get('outcome') != terminal['terminal_reason']
                or record.get('frame_sha256') != terminal['frame_sha256']):
            raise AdapterError('Hanjuku stalled checkpoint identity mismatch')
        self._verify_saved_checkpoint(record, deadline, cancel, allow_stopped=allow_stopped)

    def _verify_saved_checkpoint(self, record, deadline, cancel, *, allow_stopped=False):
        self._check_active(deadline, cancel, "_verify_saved_checkpoint")
        live = True
        if allow_stopped:
            target = self._game_window_target()
            live = self.tmux.window_target_exists(target)
            if live:
                self._verify_window_ownership(target, 'game')
                live = not any(pane.dead for pane in self.tmux.pane_states_checked(target))
        if live:
            self._require_paused(deadline, cancel)
        if checkpoint_digest(self._checkpoint(record.get('checkpoint')), deadline, cancel) != record.get('sha256'):
            raise AdapterError('Hanjuku saved checkpoint changed')

    def _save_manual_boundary(self, request_id, deadline, cancel):
        """Called under the input gate; only a fenced operator request opts in."""
        return self._save_checkpoint_boundary(request_id, deadline, cancel, outcome='suspended')

    def _save_checkpoint_boundary(self, request_id, deadline, cancel, *, outcome, frame_sha256=None):
        """Save under the input gate; acknowledge only stable, fsynced bytes."""
        save_deadline = time.monotonic() + MANUAL_SAVE_TIMEOUT_S
        name = resolve_rom(self.g, self.game).stem + '.state'
        saved = self._checkpoint(name)
        if saved.is_symlink():
            raise AdapterError('Hanjuku checkpoint may not be a symlink')
        self._check_active(deadline, cancel, "_save_checkpoint_boundary")
        self._verify_window_ownership(self._game_window_target(), 'game')
        reply = send_ra_cmd('GET_STATUS', port=self._network_port(), wait_reply_s=.1)
        stem = resolve_rom(self.g, self.game).stem
        paused = bool(reply and reply.startswith('GET_STATUS PAUSED '))
        prefix = 'GET_STATUS PAUSED ' if paused else 'GET_STATUS PLAYING '
        fields = reply[len(prefix):].strip().split(',') if reply and reply.startswith(prefix) else []
        if len(fields) < 2 or fields[1] != stem:
            raise AdapterError('Hanjuku save content identity is unconfirmed')
        record = dict(identity(self.spec, request_id), status='waiting', requested_ns=time.time_ns())
        if outcome in STALLED_TERMINAL_REASONS:
            record.update(outcome=outcome, frame_sha256=frame_sha256, save_required=True)
        atomic_write_json(self.spec.runtime_dir / BOUNDARY_FILE, record)
        paused_here = False
        try:
            if not paused:
                send_ra_cmd('PAUSE_TOGGLE', port=self._network_port(), wait_reply_s=.1)
                paused_here = True
            self._require_paused(deadline, cancel)
            prior = saved.stat() if saved.exists() else None
            prior_fingerprint = ((prior.st_dev, prior.st_ino, prior.st_size,
                                  prior.st_mtime_ns, prior.st_ctime_ns) if prior else None)
            send_ra_cmd('SAVE_STATE', port=self._network_port(), wait_reply_s=.1)
            previous = None
            while True:
                self._check_active(deadline, cancel, "_save_checkpoint_boundary")
                if time.monotonic() >= save_deadline:
                    raise ManualSaveTimeout('Hanjuku save did not complete before timeout')
                if saved.exists():
                    metadata = saved.stat()
                    # Empty/incomplete/old writes are not completion. Wait for
                    # a current nonempty file; checksum rejects unsafe paths.
                    fingerprint = (metadata.st_dev, metadata.st_ino, metadata.st_size,
                                   metadata.st_mtime_ns, metadata.st_ctime_ns)
                    if (metadata.st_size == 0 or metadata.st_mtime_ns < record['requested_ns']
                            or fingerprint == prior_fingerprint):
                        previous = None
                        time.sleep(.1)
                        continue
                    digest = checkpoint_digest(saved, deadline, cancel)
                    current = (metadata.st_mtime_ns, metadata.st_size, digest)
                    if metadata.st_mtime_ns >= record['requested_ns'] and current == previous:
                        with saved.open('rb') as stream:
                            os.fsync(stream.fileno())
                        # The checkpoint lives in states/, not alongside the
                        # boundary receipt. Persist its new directory entry too.
                        flags = os.O_RDONLY | getattr(os, 'O_DIRECTORY', 0)
                        directory_fd = os.open(saved.parent, flags)
                        try:
                            os.fsync(directory_fd)
                        finally:
                            os.close(directory_fd)
                        self._require_paused(deadline, cancel)
                        if checkpoint_digest(saved, deadline, cancel) != digest:
                            raise AdapterError('Hanjuku checkpoint is still changing')
                        if saved.stat().st_mtime_ns != metadata.st_mtime_ns:
                            raise AdapterError('Hanjuku checkpoint metadata is still changing')
                        atomic_write_json(self.spec.runtime_dir / BOUNDARY_FILE,
                                          dict(record, status='reached', checkpoint=name,
                                               sha256=digest, outcome=outcome,
                                               checkpoint_bytes=metadata.st_size,
                                               checkpoint_mtime_ns=metadata.st_mtime_ns))
                        return
                    previous = current
                time.sleep(.1)
        except Exception as exc:
            # Preserve a pre-existing operator pause. Undo only our own pause
            # while this request still owns an unconfirmed boundary.
            current = read_record(self.spec.runtime_dir / BOUNDARY_FILE)
            if (outcome in STALLED_TERMINAL_REASONS and matches(current, self.spec, request_id)
                    and current.get('status') == 'waiting'):
                try:
                    atomic_write_json(self.spec.runtime_dir / BOUNDARY_FILE, dict(current,
                        save_error='save_timeout' if isinstance(exc, ManualSaveTimeout) else 'save_failed'))
                except Exception:
                    pass  # Reporting failure must never authorize cleanup.
            if paused_here and matches(current, self.spec, request_id) and current.get('status') == 'waiting':
                try:
                    self._require_paused(time.monotonic() + 1, None)
                    send_ra_cmd('PAUSE_TOGGLE', port=self._network_port(), wait_reply_s=.1)
                except Exception:
                    pass
            raise

    def _checkpoint(self, name: str) -> Path:
        if name != resolve_rom(self.g, self.game).stem + '.state':
            raise AdapterError("checkpoint must be a slot-zero .state basename")
        path = self.spec.runtime_dir / 'states' / name
        if path.parent.is_symlink():
            raise AdapterError("checkpoint directory may not be a symlink")
        return path

    def _require_paused(self, deadline: float, cancel) -> None:
        self._check_active(deadline, cancel, "_require_paused")
        if not self._contained() or not self.alive(deadline, cancel):
            raise AdapterError("RetroArch native runtime is not alive")
        self._verify_window_ownership(self._game_window_target(), "game")
        reply = send_ra_cmd("GET_STATUS", port=self._network_port(),
                            wait_reply_s=min(0.1, max(0.001, deadline - time.monotonic())))
        self._check_active(deadline, cancel, "_require_paused")
        # v1.18 GET_STATUS: PAUSED <core>,<content basename>[,<crc>].
        # A menu, missing response, PLAYING or generic OK is not a boundary.
        prefix = "GET_STATUS PAUSED "
        fields = reply[len(prefix):].strip().split(',') if reply and reply.startswith(prefix) else []
        if len(fields) < 2 or fields[1] != resolve_rom(self.g, self.game).stem:
            raise AdapterError("RetroArch paused content identity is unconfirmed")

    def confirm_safe_boundary(self, request_id: str, checkpoint: str, deadline: float, cancel) -> None:
        """Explicit operator acknowledgement of a completed paused checkpoint.

        Caller holds the canonical shared lock and verifies draining identity.
        No save, pause, quit, or automatic game-over inference is issued here.
        """
        path = self.spec.runtime_dir / BOUNDARY_FILE
        with input_gate(self.spec.runtime_dir, deadline, cancel):
            record = read_record(path)
            if not matches(record, self.spec, request_id) or record.get("status") != "waiting":
                raise AdapterError("RetroArch has no matching pending boundary")
            self._require_paused(deadline, cancel)
            saved = self._checkpoint(checkpoint)
            digest = checkpoint_digest(saved, deadline, cancel)
            if saved.stat().st_mtime_ns < record["requested_ns"]:
                raise AdapterError("checkpoint predates the boundary request")
            # The operator attests save completion. fsync plus a second digest
            # rejects a changing checkpoint; do not infer save success from UDP.
            with saved.open('rb') as stream:
                os.fsync(stream.fileno())
            self._require_paused(deadline, cancel)
            if checkpoint_digest(saved, deadline, cancel) != digest:
                raise AdapterError("checkpoint is still changing")
            self._check_active(deadline, cancel, "confirm_safe_boundary")
            atomic_write_json(path, dict(record, status="reached", checkpoint=checkpoint,
                                         sha256=digest, outcome="suspended"))

    def cancel_round_boundary(self, request_id: str, deadline: float, cancel) -> bool:
        # Only our waiting marker is reversible. Never unpause a user's game
        # or release a confirmed hold as a side effect of timeout/recovery.
        with input_gate(self.spec.runtime_dir, deadline, cancel):
            path = self.spec.runtime_dir / BOUNDARY_FILE
            record = read_record(path)
            if not record:
                return True
            if not matches(record, self.spec, request_id):
                return False
            if record.get("status") not in {"waiting", "cancelled"}:
                return False
            atomic_write_json(path, dict(record, status="cancelled"))
            return True

    def start_agent(self, deadline: float, cancel) -> None:
        if is_hanjuku(self.game):
            module(self.game.name, 'hanjuku_resume').require_verified(self.spec)
        self._check_active(deadline, cancel, "start_agent")
        target = self._agent_window_target()
        if self.tmux.window_target_exists(target):
            self._verify_window_ownership(target, "agent")
            return
        self._check_active(deadline, cancel, "start_agent")
        self.tmux.create_window_owned(
            self.spec.agent_window,
            self._agent_command(),
            self._ownership("agent"),
        )
        self._check_active(deadline, cancel, "start_agent")

    def stop_agent(self, deadline: float, cancel) -> None:
        self._check_active(deadline, cancel, "stop_agent")
        if self._contained():
            record = read_record(self.spec.runtime_dir / BOUNDARY_FILE)
            if record and record.get("status") not in {"reached", "cancelled"}:
                raise AdapterError("RetroArch committed runtime has no safe boundary")
        target = self._agent_window_target()
        if self.tmux.window_target_exists(target):
            self._check_active(deadline, cancel, "stop_agent")
            self.tmux.kill_window_owned(target, self._ownership("agent"))
