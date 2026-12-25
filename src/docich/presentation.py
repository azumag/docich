"""Present a native-size X11 game inside a fixed broadcast rectangle.

Own only the private X server, game viewer and local ffplay window. The live
encoder, display and audio bus belong to the existing broadcast runtime.
"""
from __future__ import annotations

import argparse
import os
import re
import select
import signal
import subprocess
import sys
import time
import json
from pathlib import Path
import tempfile


def _write_state(path, **fields):
    if not path:
        return
    target = Path(path)
    fd, temporary = tempfile.mkstemp(dir=target.parent, prefix='.presentation-')
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(fields, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
        directory_fd = os.open(target.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _record_viewer_failure(path, viewer, *, viewer_wait_sec, elapsed_s):
    """Record why this presenter never showed a viewer window.

    The reason is otherwise lost with the tmux pane, leaving the owning
    adapter to report only that the game window vanished.  Best effort and
    bounded: recording must never replace the real startup failure.
    """
    if not path:
        return
    exit_code = viewer.poll()
    try:
        _write_state(
            path,
            status='viewer_timeout' if exit_code is None else 'viewer_exited',
            reason='native game viewer did not appear',
            viewer_wait_sec=viewer_wait_sec,
            elapsed_s=round(max(0.0, elapsed_s), 3),
            viewer_exit_code=exit_code,
            at=time.time(),
        )
    except OSError:
        pass


def _groups_stopped(children):
    # A reaped wrapper (e.g. dbus-run-session) does not prove its children
    # exited. Never publish stopped while its process group still exists.
    for process in children:
        try:
            os.killpg(process.pid, 0)
        except ProcessLookupError:
            continue
        return False
    return True


def _terminate_process_group(process):
    """Terminate a launched child's whole process group, escalating to SIGKILL."""
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=2)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()


def _prune_dead_group(children, process):
    """Remove a replaced/failed player from children once its pgrp is gone."""
    try:
        os.killpg(process.pid, 0)
    except ProcessLookupError:
        if process in children:
            children.remove(process)
    except PermissionError:
        pass


# SDL2 の ffplay は、窓の framebuffer 用に OpenGL レンダラ(Mesa llvmpipe =
# CPU のソフトウェア GL)を内部で作る。SDL_RENDER_DRIVER=software だけでは
# 抑止できず(llvmpipe スレッドが居残る)、SDL_FRAMEBUFFER_ACCELERATION=0 も
# 要る。VM(4 vCPU / Xvfb)での FlyHome 実測では、表示 ffplay 2 本の CPU のほぼ
# 全て(約 1 コア)が llvmpipe だった。--sdl-software-render で両方を設定する。
# --projection-sdl-software-render は投影 ffplay だけに設定し、包んでいる側の
# プロセス(RetroArch 本体の SDL 描画)は変えない。
SDL_SOFTWARE_RENDER_ENV = {
    'SDL_RENDER_DRIVER': 'software',
    'SDL_FRAMEBUFFER_ACCELERATION': '0',
}

# 投影 ffplay の x11grab 入力は、既定ではストリーム解析(FPS 推定)で読んだ約20
# フレームを捨てずに先頭から表示する。x11grab は ffplay の realtime 扱いではない
# ので外部クロックはこの遅れを取り戻さず、起動時の遅れがそのまま常駐する。
# 15fps では約1.3秒になり、RetroArch から直接 Pulse へ出る音声が配信で映像より
# 約1秒先行した(2026-10-29 本番 VM 実測: 元窓→:99 の投影遅延 1.2〜1.3秒)。
# 解析で読んだフレームは捨て、FPS 推定の先読みもしない(VM の FFmpeg 6.1.1 で
# 最初に渡るフレームが約1.2秒前のものから約0.07秒前のものになることを確認)。
PROJECTION_INPUT_LOW_LATENCY = ('-fflags', 'nobuffer', '-fpsprobesize', '0')

CELL_ASPECT_MIN = 0.25
CELL_ASPECT_MAX = 4.0


def cell_aspect_scale(value: str) -> float:
    """Return the horizontal scale that shows ``W:H`` cells as square cells.

    Terminal fonts are roughly twice as tall as wide, so a tile-based CLI game
    (pacman4console) draws its square-tile maze vertically stretched.  Callers
    pass the terminal's real cell ratio explicitly; the presentation then
    widens only the captured window before the contain fit.  Never guessed
    from the window geometry here: the cell ratio is a property of the font.
    """
    if not isinstance(value, str):
        raise ValueError(f"cell aspect must be a W:H string (got {value!r})")
    match = re.fullmatch(r"\s*([0-9]+)\s*:\s*([0-9]+)\s*", value)
    if match is None:
        raise ValueError(f"cell aspect must be a W:H string (got {value!r})")
    cell_width, cell_height = int(match.group(1)), int(match.group(2))
    if not (1 <= cell_width <= 64 and 1 <= cell_height <= 64):
        raise ValueError("cell aspect values must be between 1 and 64")
    scale = cell_height / cell_width
    if not (CELL_ASPECT_MIN <= scale <= CELL_ASPECT_MAX):
        raise ValueError("cell aspect correction must stay within 1/4..4")
    return scale


def _cell_aspect(value: str) -> float:
    try:
        return cell_aspect_scale(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from exc


def contain_filter(width: int, height: int, *, cell_stretch: float = 1.0,
                   nearest: bool = False, align: str = 'center') -> str:
    if align not in ('center', 'left', 'right'):
        raise ValueError('invalid contain alignment')
    filters = []
    if cell_stretch != 1.0:
        # 端末セルを正方形として見せるための水平補正。等倍 (既定) では従来と
        # 同一のフィルタ列を出し、配信経路の差分を増やさない。中間フレームの
        # 幅が奇数になり得るが、x11grab の bgra 入力は間引きが無く、最終段の
        # pad が 960x540 (偶数) に正規化するため配信フォーマットは変わらない。
        filters.append(f"scale=iw*{cell_stretch:g}:ih:flags=neighbor")
    filters.append(f"scale={width}:{height}:force_original_aspect_ratio=decrease"
                   + (":flags=neighbor" if nearest else ""))
    x = '0' if align == 'left' else '(ow-iw)' if align == 'right' else '(ow-iw)/2'
    filters.append(f"pad={width}:{height}:{x}:(oh-ih)/2:color=black")
    filters.append("setsar=1")
    return ",".join(filters)


def measured_contain_size(native_width, native_height, width, height):
    """Measure the actual RGB scaling pipeline, including FFmpeg rounding."""
    result = subprocess.run([
        'ffmpeg', '-v', 'info', '-f', 'rawvideo', '-pix_fmt', 'bgra',
        '-s', f'{native_width}x{native_height}', '-i', 'pipe:0',
        '-vf', f'scale={width}:{height}:force_original_aspect_ratio=decrease:flags=neighbor,showinfo',
        '-frames:v', '1', '-f', 'null', '-',
    ], input=bytes(native_width * native_height * 4), capture_output=True, check=True, timeout=10)
    sizes = re.findall(rb'\bs:(\d+)x(\d+)\b', result.stderr)
    if len(sizes) != 1:
        raise RuntimeError('contain measurement unavailable')
    w, h = map(int, sizes[0])
    if not (0 < w <= width and 0 < h <= height):
        raise RuntimeError('contain measurement outside viewport')
    return w, h


def tv_filter(width: int, height: int) -> str:
    """A native 256x224 SNES frame at the 4:3 it had when RetroArch drew it
    3x (897x672), centred with bars, nearest neighbour (crisp and cheap).
    Filling a 16:9 rectangle stretched it sideways (owner, 2026-09-27)."""
    w, h = min(width, height * 4 // 3), min(height, width * 3 // 4)
    w, h = w - w % 2, h - h % 2
    return (f"scale={w}:{h}:flags=neighbor,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1")


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError(f"must be a positive integer (got {value!r})")
    if number < 1:
        raise argparse.ArgumentTypeError(f"must be a positive integer (got {value!r})")
    return number


def _volume_percent(value: str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError(f"must be an integer percent (got {value!r})")
    if not 1 <= number <= 150:
        raise argparse.ArgumentTypeError(f"must be between 1 and 150 (got {value!r})")
    return number


# Bounded re-projection budget for the presenter's own player (#2097). The
# output display restart is short, so a 60s window with a 2s cadence covers it
# while still giving up (and leaving the failed state for the operator path).
REPROJECT_WINDOW_S = 60.0
REPROJECT_INTERVAL_S = 2.0
REPROJECT_ATTEMPT_LIMIT = 30
# After a re-projected player has survived this long, the next loss gets a
# fresh budget instead of inheriting the exhausted one.
REPROJECT_RESET_AFTER_S = 10.0

# A window manager may decorate the projection ffplay (title bar + border)
# even though ffplay is started with -noborder: -noborder only asks SDL to
# set the Motif hint, and a recreated output display (Xvfb :99, 2026-11-13)
# made Xfwm4 ignore the request. A decorated window is shifted by its frame
# extents, so the projection no longer matches the broadcast rectangle and
# the post-deploy realign fails closed with exit 24 (docich#4051). Force the
# decoration off after launch instead of trusting the launch-time request.
#
# The property must carry the type _MOTIF_WM_HINTS. ``xprop -f ... 32c`` stores
# it as CARDINAL, which Xfwm4 does not accept: on 2026-12-25 the title bar stayed
# on the broadcast although the hint was set, and went away without a remap once
# the type was right. Xlib exits its process on a vanished window, hence the
# separate interpreter.
MOTIF_HINTS_SCRIPT = """
import ctypes, sys
x = ctypes.CDLL('libX11.so.6')
x.XOpenDisplay.restype = ctypes.c_void_p
x.XInternAtom.restype = ctypes.c_ulong
display = x.XOpenDisplay(None)
if not display:
    sys.exit(1)
display = ctypes.c_void_p(display)
window = ctypes.c_ulong(int(sys.argv[1]))
atom = ctypes.c_ulong(x.XInternAtom(display, b'_MOTIF_WM_HINTS', 0))
hints = (ctypes.c_ulong * 5)(2, 0, 0, 0, 0)
x.XDeleteProperty(display, window, atom)
x.XChangeProperty(display, window, atom, atom, 32, 0, ctypes.byref(hints), 5)
x.XSync(display, 0)
"""
# The window manager can start (or restart) after the player did.
DECORATION_RECHECK_S = 30.0
UNDECORATE_WAIT_S = 2.0
UNDECORATE_POLL_S = 0.1


def _projection_window_id(title, env, *, wait_s=UNDECORATE_WAIT_S, process=None):
    """Return the visible projection window id, or '' when it never appears."""
    deadline = time.monotonic() + wait_s
    while True:
        if process is not None and process.poll() is not None:
            return ''
        try:
            found = subprocess.run(
                ['xdotool', 'search', '--onlyvisible', '--name',
                 f'^{re.escape(title)}$'],
                env=env, capture_output=True, text=True, timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            return ''
        ids = [line.strip() for line in found.stdout.splitlines()
               if re.fullmatch(r'[1-9][0-9]*', line.strip())]
        if len(ids) == 1:
            return ids[0]
        if time.monotonic() >= deadline:
            return ''
        time.sleep(UNDECORATE_POLL_S)


def _frame_extents(window_id, env):
    """Return the (left, right, top, bottom) frame extents, or None if unknown."""
    try:
        output = subprocess.check_output(
            ['xprop', '-id', window_id, '_NET_FRAME_EXTENTS'],
            env=env, text=True, timeout=3)
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return None
    match = re.search(
        r'_NET_FRAME_EXTENTS\(CARDINAL\) = ([0-9]+), ([0-9]+), ([0-9]+), ([0-9]+)',
        output)
    if match is None:
        return None
    return tuple(int(match.group(i)) for i in range(1, 5))


def _undecorate_window(window_id, env, x, y):
    """Force decorations off and move the window to (x, y). Best effort."""
    try:
        subprocess.run(
            [sys.executable, '-c', MOTIF_HINTS_SCRIPT, window_id],
            env=env, check=True, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=5)
        # Give the window manager a moment to drop the frame before placing
        # the now undecorated client area.
        time.sleep(0.5)
        subprocess.run(
            ['xdotool', 'windowmove', '--sync', window_id, str(x), str(y)],
            env=env, check=True, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=3)
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        print(f'undecorate projection window failed: {type(exc).__name__}',
              file=sys.stderr, flush=True)


def _ensure_projection_undecorated(title, env, x, y, *, process=None):
    """Remove WM decoration from the just-started projection window (#4051).

    Best effort: a missing window, missing tools, or a failed hint change
    must never stop the projection itself; the post-deploy realign still
    fails closed on a real geometry mismatch. Returns the visible window id
    once one has been identified, even if a later best-effort hint query or
    change fails, so a healthy player is not killed merely because decoration
    removal failed. Returns '' when no window appeared or identification itself
    failed, so callers that must require a window can fail closed without
    extra polling.
    """
    window_id = ''
    try:
        window_id = _projection_window_id(title, env, process=process)
        if not window_id:
            return ''
        extents = _frame_extents(window_id, env)
        if not extents or not any(extents):
            return window_id
        _undecorate_window(window_id, env, x, y)
        return window_id
    except Exception as exc:  # noqa: BLE001 - never break the projection
        print(f'undecorate projection window failed: {type(exc).__name__}',
              file=sys.stderr, flush=True)
        return window_id


class ReprojectPolicy:
    """One bounded restart budget for the owned projection player.

    Only the player this process started is ever restarted: no other process is
    adopted, no window is re-searched and the game/viewer children are left
    untouched. Attempts stop at the window or the attempt limit, after which the
    presenter keeps publishing ``presentation_failed`` for the operator path.
    """

    def __init__(self, *, window_s: float = REPROJECT_WINDOW_S,
                 interval_s: float = REPROJECT_INTERVAL_S,
                 limit: int = REPROJECT_ATTEMPT_LIMIT) -> None:
        self.window_s = window_s
        self.interval_s = interval_s
        self.limit = limit
        self.lost_at: float | None = None
        self.last_attempt_at: float | None = None
        self.attempts = 0

    def lost(self, now: float) -> None:
        if self.lost_at is None:
            self.lost_at = now

    def due(self, now: float) -> bool:
        if self.lost_at is None or self.attempts >= self.limit:
            return False
        if now - self.lost_at > self.window_s:
            return False
        return self.last_attempt_at is None or now - self.last_attempt_at >= self.interval_s

    def attempted(self, now: float) -> None:
        self.attempts += 1
        self.last_attempt_at = now

    def reset(self) -> None:
        self.lost_at = None
        self.last_attempt_at = None
        self.attempts = 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser()
    parser.add_argument('--display', required=True)
    parser.add_argument('--title', required=True)
    parser.add_argument('--x', type=int, required=True)
    parser.add_argument('--y', type=int, required=True)
    parser.add_argument('--width', type=int, required=True)
    parser.add_argument('--height', type=int, required=True)
    # How long to wait for the native viewer window before giving up.
    # SRT listeners (e.g. the Soren91 Mac remote renderer) show no window
    # until the first frame arrives, which can take a minute or more, so
    # callers on that path pass a longer budget. The default stays at 10s
    # so local-render CLI/paper corners behave exactly as before.
    parser.add_argument('--viewer-wait-sec', type=_positive_int, default=10)
    # Terminal games only: the terminal cell ratio (W:H). Setting it widens
    # the captured window in the presentation so square tiles are displayed
    # square (pacman4console's maze). The game window itself is untouched.
    parser.add_argument('--cell-aspect', type=_cell_aspect, dest='cell_stretch')
    # Optional PulseAudio sink for the viewer's own audio. SRT viewers (the
    # Soren91 Mac remote renderer) carry game audio that must reach the
    # broadcast encoder, which listens on the shared `soren_null` sink.
    parser.add_argument('--audio-sink', default=None)
    # Optional per-game playback volume for the viewer's own PulseAudio
    # streams only (never the shared sink or other workers' streams).
    parser.add_argument('--audio-volume-percent', type=_volume_percent, default=None)
    # Used by RetroArch only: dbus-run-session owns the process group, but
    # the X window belongs to its child. Search only the private X server.
    parser.add_argument('--window-pattern')
    # Projection capture rate and fit. The broadcast encoder runs at 30 fps;
    # 15 fps (the default, unchanged for other games) shows every frame twice.
    parser.add_argument('--framerate', type=_positive_int, default=15)
    parser.add_argument('--fit', choices=('contain', 'tv'), default='contain')
    parser.add_argument('--nearest', action='store_true',
                        help='Use nearest-neighbour scaling for contained pixel-art sources')
    # Some runtime-owned viewers (NetHack's tile shell) may replace their X11
    # window with a native TTY fallback. Rebind the projection only when the
    # exact named window changes; never restart repeatedly against one failed
    # window.
    parser.add_argument('--rebind-window', action='store_true')
    # Opt-in: the shared output display can be recreated (start_all.sh restart)
    # and take our own projection ffplay with it while the game keeps running.
    # Re-attaching that player to the still-owned source window is bounded and
    # never adopts another process; without this flag the projection stays
    # failed for the operator path (#2097).
    parser.add_argument('--reproject-on-player-loss', action='store_true')
    parser.add_argument('--reproject-window-sec', type=float, default=REPROJECT_WINDOW_S,
                        help='How long the owned projection may be re-attached (default 60s)')
    parser.add_argument('--reproject-interval-sec', type=float, default=REPROJECT_INTERVAL_S,
                        help='Minimum seconds between re-projection attempts (default 2s)')
    parser.add_argument('--align', choices=('center', 'left', 'right'), default='center')
    parser.add_argument('--runtime-state')
    # Optional durable record of *why* the viewer window never appeared. The
    # tmux window that runs this script is destroyed with its pane, so a
    # caller that only observes "the game window is gone" cannot tell a
    # missing window from a viewer that never showed one (docich#1221).
    # Written only when this presenter gives up; never used to supervise.
    parser.add_argument('--failure-state')
    # Opt-in: make the viewer ffplay and the x11grab projection ffplay use
    # SDL's CPU renderer instead of Mesa llvmpipe (software OpenGL, which burns
    # ~1 core on a 4 vCPU VM for 960x540). Off by default so other games keep
    # their current rendering path until each is measured.
    parser.add_argument('--sdl-software-render', action='store_true')
    parser.add_argument('--projection-sdl-software-render', action='store_true')
    parser.add_argument('command', nargs=argparse.REMAINDER)
    return parser


def main(argv=None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ['--'] else args.command
    if not command or min(args.width, args.height) <= 0:
        parser.error('command and positive presentation dimensions are required')
    if args.rebind_window and not args.window_pattern:
        parser.error('--rebind-window requires --window-pattern')
    if args.reproject_window_sec <= 0 or args.reproject_interval_sec <= 0:
        parser.error('re-projection window and interval must be positive')
    children = []

    def stop(_sig, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGHUP, stop)

    def launch(argv, **kwargs):
        process = subprocess.Popen(argv, start_new_session=True, **kwargs)
        children.append(process)
        return process

    display_read_fd = None
    viewer = None
    try:
        read_fd, write_fd = os.pipe()
        display_read_fd = read_fd
        try:
            launch(['Xvfb', '-displayfd', str(write_fd), '-screen', '0',
                    '4096x2160x24', '-noreset', '-nolisten', 'tcp'], pass_fds=(write_fd,))
            os.close(write_fd)
            write_fd = -1
            # Xvfb writes the display number and its trailing newline through
            # this fd.  Keep the read end open until Xvfb exits: closing it
            # after a short read can make a split displayfd write fail with
            # EPIPE, even though the display itself is ready.
            data = bytearray()
            deadline = time.monotonic() + 10
            while b'\n' not in data:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RuntimeError('private display startup timed out')
                if not select.select([read_fd], [], [], remaining)[0]:
                    raise RuntimeError('private display startup timed out')
                chunk = os.read(read_fd, 32)
                if not chunk:
                    break
                data.extend(chunk)
                if len(data) > 32:
                    raise RuntimeError('private display startup failed')
            if b'\n' not in data:
                raise RuntimeError('private display startup failed')
            number = data.split(b'\n', 1)[0].decode().strip()
            if not number.isdigit():
                raise RuntimeError('private display startup failed')
        finally:
            if write_fd >= 0:
                os.close(write_fd)
        source_env = dict(os.environ, DISPLAY=f':{number}')
        source_env.pop('TMUX', None)
        if args.sdl_software_render:
            source_env.update(SDL_SOFTWARE_RENDER_ENV)
        # Route the viewer's audio to the requested PulseAudio sink (the
        # broadcast encoder captures `<sink>.monitor`). Only the viewer gets
        # this; the x11grab projection below stays video-only.
        if args.audio_sink:
            source_env['PULSE_SINK'] = str(args.audio_sink)
            source_env.setdefault('SDL_AUDIODRIVER', 'pulseaudio')
        if args.runtime_state and args.rebind_window:
            _write_state(args.runtime_state, status='starting', display=f':{number}',
                         groups=[child.pid for child in children])
        viewer = launch(command, env=source_env)
        if args.audio_volume_percent is not None and args.runtime_state:
            evidence = Path(args.runtime_state).with_name('audio_volume.json')
            # Production runs this file as a script (no parent package), so a
            # package-relative import fails there.  Volume is optional: a
            # setup failure is recorded, never allowed to stop the game.
            try:
                if __package__:
                    from .pulse_volume import keep_applied, reset_monitor_capture
                else:
                    from pulse_volume import keep_applied, reset_monitor_capture
                keep_applied(viewer, args.audio_volume_percent, evidence, env=source_env)
                if args.audio_sink:
                    # A manual capture boost survives corner switches and
                    # ffmpeg restarts (PA stream-restore), so normalize it on
                    # every launch before it can blow out the next game.
                    reset_monitor_capture(args.audio_sink, env=source_env)
            except Exception as exc:
                print(f'audio volume setup failed: {type(exc).__name__}', file=sys.stderr, flush=True)
                try:
                    evidence.write_text(json.dumps({'status': 'setup_failed', 'at': time.time()}))
                except OSError:
                    pass
        def find_window():
            def search(*selector):
                found = subprocess.run(
                    ['xdotool', 'search', '--onlyvisible', *selector],
                    env=source_env, capture_output=True, text=True, timeout=2)
                if found.returncode != 0 or not found.stdout.strip():
                    return []
                return found.stdout.strip().splitlines()

            owned = search('--pid', str(viewer.pid))
            if len(owned) == 1:
                return owned[0]
            if not args.window_pattern:
                return owned[0] if owned else ''
            if len(owned) > 1:
                owned_named = search('--all', '--pid', str(viewer.pid),
                                     '--name', args.window_pattern)
                if len(owned_named) == 1:
                    return owned_named[0]
                if len(owned_named) > 1:
                    raise RuntimeError('native game window is ambiguous')

            # Some X clients omit _NET_WM_PID. Use the exact runtime-owned
            # title pattern only when the process-based lookup has no result.
            windows = search('--name', args.window_pattern)
            if len(windows) > 1:
                raise RuntimeError('native game window is ambiguous')
            return windows[0] if windows else ''

        deadline = time.monotonic() + args.viewer_wait_sec
        started = time.monotonic()
        window = ''
        while time.monotonic() < deadline and viewer.poll() is None:
            window = find_window()
            if window:
                break
            time.sleep(0.1)
        if not window:
            _record_viewer_failure(
                args.failure_state,
                viewer,
                viewer_wait_sec=args.viewer_wait_sec,
                elapsed_s=time.monotonic() - started,
            )
            raise RuntimeError('native game viewer did not appear')
        output_env = dict(os.environ, DISPLAY=args.display)
        player_x = [args.x]             # where the last projection was placed
        if args.sdl_software_render or args.projection_sdl_software_render:
            output_env.update(SDL_SOFTWARE_RENDER_ENV)

        projection = {}

        def start_projection(window_id, *, require_window=False):
            nonlocal projection
            geometry = subprocess.check_output(
                ['xdotool', 'getwindowgeometry', '--shell', window_id],
                env=source_env, text=True, timeout=2)
            dimensions = dict(re.findall(r'^(WIDTH|HEIGHT)=(\d+)$', geometry, re.M))
            width, height = int(dimensions['WIDTH']), int(dimensions['HEIGHT'])
            if width > 4096 or height > 2160:
                raise RuntimeError('native viewer exceeds private display capacity')
            cell_note = '' if args.cell_stretch is None else f' cell-stretch={args.cell_stretch:g}'
            if args.sdl_software_render or args.projection_sdl_software_render:
                cell_note += ' sdl=software'
            print(f'native={width}x{height} output={args.width}x{args.height} fit={args.fit}'
                  f' fps={args.framerate}{cell_note}', flush=True)
            player_width = args.width
            player_left = args.x
            video_filter = (tv_filter(args.width, args.height) if args.fit == 'tv'
                            else contain_filter(args.width, args.height,
                                                cell_stretch=args.cell_stretch or 1.0,
                                                nearest=args.nearest, align=args.align))
            if args.align in ('left', 'right'):
                if args.fit != 'contain' or args.cell_stretch not in (None, 1.0):
                    raise RuntimeError('edge projection requires native contain')
                player_width, content_height = measured_contain_size(width, height, args.width, args.height)
                gap_width = args.width - player_width
                crop_x = 0 if args.align == 'left' else gap_width
                content_x = 0 if args.align == 'left' else gap_width
                player_left = args.x + content_x
                # Remove only measured horizontal black padding from the
                # projection window, exposing the shared browser behind it.
                # Native capture/input coordinates remain unchanged.
                video_filter += f',crop={player_width}:{args.height}:{crop_x}:0:exact=1'
                projection = {'align': args.align, 'viewport': [args.x, args.y, args.width, args.height],
                              'content': [content_x, (args.height-content_height)//2,
                                          player_width, content_height]}
            process = launch([
                'ffplay', '-loglevel', 'warning', '-nostats', '-an', '-sn',
                *PROJECTION_INPUT_LOW_LATENCY,
                '-f', 'x11grab', '-framerate', str(args.framerate), '-draw_mouse', '0',
                '-window_id', window_id, '-video_size', f'{width}x{height}',
                '-i', f':{number}',
                '-vf', video_filter,
                '-noborder', '-window_title', args.title,
                '-left', str(player_left), '-top', str(args.y),
                '-x', str(player_width), '-y', str(args.height),
            ], env=output_env)
            # -noborder alone does not stop the window manager decorating
            # the projection after an output-display recreation (#4051).
            projection_window_id = _ensure_projection_undecorated(
                args.title, output_env, player_left, args.y, process=process)
            player_x[0] = player_left
            if require_window and (not projection_window_id
                                   or process.poll() is not None):
                if process.poll() is None:
                    _terminate_process_group(process)
                _prune_dead_group(children, process)
                raise RuntimeError('projection window did not appear')
            return process, width, height

        player, width, height = start_projection(window)
        _write_state(args.runtime_state, status='ready', projection=projection, display=f':{number}',
                     window=window, width=width, height=height,
                     groups=[child.pid for child in children])
        # In the runtime-tracked RetroArch path, loss of the projection alone
        # must not end gameplay. Keep supervising the native display/game;
        # ordinary TERM/HUP handling remains responsive for owned cleanup.
        watched = children[:-1] if args.runtime_state else children
        projection_failed = False
        projection_failed_at = None
        missing_since = None
        reproject = (ReprojectPolicy(window_s=args.reproject_window_sec,
                                     interval_s=args.reproject_interval_sec)
                     if (args.reproject_on_player_loss and args.runtime_state) else None)
        player_alive_since = time.monotonic()
        decoration_checked_at = player_alive_since
        while all(process.poll() is None for process in watched):
            if (time.monotonic() - decoration_checked_at >= DECORATION_RECHECK_S
                    and player.poll() is None):
                decoration_checked_at = time.monotonic()
                _ensure_projection_undecorated(
                    args.title, output_env, player_x[0], args.y, process=player)
            if args.runtime_state and player.poll() is not None and not projection_failed:
                _write_state(args.runtime_state, status='presentation_failed',
                             display=f':{number}', window=window, width=width, height=height,
                             groups=[child.pid for child in children])
                projection_failed = True
                projection_failed_at = time.monotonic()
                if reproject is not None:
                    reproject.lost(projection_failed_at)
            if reproject is not None:
                now = time.monotonic()
                if player.poll() is None:
                    if now - player_alive_since >= REPROJECT_RESET_AFTER_S:
                        reproject.reset()
                elif reproject.due(now):
                    # Our own player died with the output display (start_all.sh
                    # restart) while the game kept running: re-attach it to the
                    # same owned source window. Bounded, opt-in, no adoption.
                    reproject.attempted(now)
                    old_player = player
                    try:
                        player, width, height = start_projection(
                            window, require_window=True)
                    except Exception as exc:  # noqa: BLE001 - keep supervising
                        print(f'reproject failed: {exc}', flush=True)
                    else:
                        _prune_dead_group(children, old_player)
                        player_alive_since = now
                        projection_failed = False
                        projection_failed_at = None
                        if args.runtime_state:
                            _write_state(args.runtime_state, status='ready', projection=projection,
                                         display=f':{number}', window=window, width=width,
                                         height=height, groups=[child.pid for child in children])
            if args.rebind_window:
                current_window = find_window()
                now = time.monotonic()
                if not current_window:
                    missing_since = now if missing_since is None else missing_since
                    if (args.runtime_state and not projection_failed
                            and now - missing_since >= 0.75):
                        _write_state(args.runtime_state, status='presentation_failed',
                                     display=f':{number}', window=window, width=width,
                                     height=height, groups=[child.pid for child in children])
                        projection_failed = True
                        projection_failed_at = now
                else:
                    missing_since = None
                    # A live source window changing XID (browser -> TTY) is a
                    # normal fallback transition. Rebind once to that new
                    # identity. After a projection failure, leave a short
                    # observation window for the owning supervisor to react;
                    # a dead player on the same XID is never restarted.
                    can_rebind = (not projection_failed or projection_failed_at is None
                                  or now - projection_failed_at >= 0.75)
                    if current_window != window and can_rebind:
                        if player.poll() is None:
                            _terminate_process_group(player)
                        _prune_dead_group(children, player)
                        window = current_window
                        player, width, height = start_projection(window)
                        player_alive_since = time.monotonic()
                        projection_failed = False
                        projection_failed_at = None
                        if args.runtime_state:
                            _write_state(args.runtime_state, status='ready', projection=projection,
                                         display=f':{number}', window=window,
                                         width=width, height=height,
                                         groups=[child.pid for child in children])
            time.sleep(0.2)
        return player.returncode or 1
    finally:
        for process in reversed(children):
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        for process in reversed(children):
            try:
                process.wait(timeout=8 if args.rebind_window and process is viewer else 3)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        if args.runtime_state:
            # Do not escalate against detached/unknown processes or declare
            # cleanup complete solely because the owned tmux pane vanished.
            limit = time.monotonic() + 3
            while not _groups_stopped(children) and time.monotonic() < limit:
                time.sleep(0.05)
            _write_state(args.runtime_state,
                         status='stopped' if _groups_stopped(children) else 'cleanup_failed')
        if display_read_fd is not None:
            os.close(display_read_fd)


if __name__ == '__main__':
    raise SystemExit(main())
