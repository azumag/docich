"""X11 input/output helpers: xdotool input injection and ffmpeg screenshots."""
from __future__ import annotations

import os
import re
import sys
import subprocess
import tempfile
import time
from pathlib import Path

from . import procs
from .agent import telemetry as telemetry_mod


class XKit:
    def __init__(self, display: str):
        self.display = display

    def _env(self) -> dict:
        return {"DISPLAY": self.display}

    def display_ready(self) -> bool:
        # xdpyinfo usually answers in milliseconds.  The probe itself must be
        # bounded: wait_display's outer deadline cannot fire while one probe is
        # stuck on a dead X socket, and corner startup uses this path before it
        # writes its owner state.
        try:
            r = procs.run(["xdpyinfo", "-display", self.display], env_extra=self._env(), timeout=3)
        except subprocess.TimeoutExpired:
            return False
        return r.returncode == 0

    def wait_display(self, timeout_s: float = 15) -> bool:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self.display_ready():
                return True
            time.sleep(0.5)
        return self.display_ready()

    def screenshot(self, out_path: Path, width: int, height: int, *, window_id: str | None = None,
                   low_latency: bool = False, timeout: float | None = None) -> Path:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(out_path.parent), prefix=f".{out_path.name}.", suffix=".tmp"
        )
        os.close(fd)
        tmp_path = Path(tmp_name)
        tel = telemetry_mod.active()
        capture_start = tel.now()
        tel.count("capture_spawns")
        try:
            procs.run(
                [
                    "ffmpeg", "-loglevel", "error", "-y", "-filter_threads", "1",
                    # x11grab has known geometry/format; probing many frames
                    # before returning one adds latency to reactive gameplay.
                    *(["-probesize", "32", "-analyzeduration", "0"] if low_latency else []),
                    # -draw_mouse 0 が無いとマウスポインタが画面中央に映り込む (architecture.md §5)
                    "-f", "x11grab", "-draw_mouse", "0",
                    *(["-window_id", window_id] if window_id is not None else []),
                    "-video_size", f"{width}x{height}", "-i", self.display,
                    "-frames:v", "1",
                    # 出力先は拡張子の無い一時ファイル名なので、ffmpeg のフォーマット
                    # 自動判定 (ファイル名の拡張子依存) に頼らず明示指定する。
                    "-c:v", "png", "-threads", "1", "-f", "image2",
                    str(tmp_path),
                ],
                env_extra=self._env(),
                check=True,
                timeout=timeout,
            )
            os.replace(tmp_path, out_path)
        finally:
            # Fixed counters only: invocation count and wall time. The frame
            # itself is never recorded (#3287 / #3151).
            tel.count("captures")
            tel.add_time("capture_s", capture_start)
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
        return out_path

    def find_window(self, pattern: str, *, timeout: float | None = None) -> str | None:
        args = ["xdotool", "search"]
        # --sync は対象が現れるまで待ち続けるため、deadline 付きの readiness
        # probe でだけ使う。既存の focus 経路は timeout=None で即時 probe を
        # 期待しており、ここで --sync すると window 不在時に無期限停止する。
        if timeout is not None:
            args.append("--sync")
        args += ["--onlyvisible", "--name", pattern]
        try:
            r = procs.run(
                args,
                env_extra=self._env(),
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            # ``--sync`` waits until a matching window appears.  The caller
            # deliberately gives it a short slice and performs another
            # liveness check afterwards, so a slice timeout is an ordinary
            # "not found yet" result rather than an adapter failure.
            return None
        if r.returncode != 0:
            return None
        lines = [line for line in r.stdout.splitlines() if line.strip()]
        return lines[0] if lines else None

    def focus(self, window_id: str) -> None:
        # WM の無い Xvfb では windowactivate (EWMH 依存) が機能しないため、
        # XSetInputFocus を直接叩く windowfocus --sync を主とする (architecture.md §9.2)。
        r = procs.run(
            ["xdotool", "windowfocus", "--sync", window_id], env_extra=self._env()
        )
        if r.returncode == 0:
            return
        r2 = procs.run(
            ["xdotool", "windowactivate", "--sync", window_id], env_extra=self._env()
        )
        if r2.returncode != 0:
            print(f"docich: ウィンドウのフォーカス取得に失敗しました (id={window_id})", file=sys.stderr)

    def set_geometry(self, window_id: str, x: int, y: int, width: int, height: int) -> None:
        """Move and resize one decorated X11 window to an exact outer rectangle."""
        frame = procs.run(
            ["xprop", "-id", window_id, "_NET_FRAME_EXTENTS"],
            env_extra=self._env(),
        )
        left = right = top = bottom = 0
        if frame.returncode == 0:
            values = re.search(r"=\s*(\d+),\s*(\d+),\s*(\d+),\s*(\d+)", frame.stdout)
            if values:
                left, right, top, bottom = (int(value) for value in values.groups())
        client_width = max(1, width - left - right)
        client_height = max(1, height - top - bottom)
        procs.run(
            ["xdotool", "windowmove", "--sync", window_id, str(x), str(y)],
            env_extra=self._env(),
            check=True,
        )
        procs.run(
            ["xdotool", "windowsize", "--sync", window_id, str(client_width), str(client_height)],
            env_extra=self._env(),
            check=True,
        )

    def place_undecorated(
        self, window_id: str, x: int, y: int, width: int, height: int,
        *, timeout: float = 5.0, cancel=None,
    ) -> bool:
        """Drop the WM frame and place the client area on an exact rectangle.

        Returns True only after reading back a frameless window at the
        requested rectangle.  ``--sync`` is avoided on purpose: xdotool waits
        for a change and would hang when the window is already in place.
        """
        # Shares the one typed-hint writer that Xfwm4 is known to accept.
        from .presentation import MOTIF_HINTS_SCRIPT

        deadline = time.monotonic() + timeout

        def call(cmd: list[str]):
            remaining = deadline - time.monotonic()
            if remaining <= 0 or (cancel is not None and cancel.is_set()):
                return None
            return procs.run_cancellable(
                cmd, timeout=min(3.0, remaining), cancel=cancel, env_extra=self._env()
            )

        def frameless() -> bool:
            result = call(["xprop", "-id", window_id, "_NET_FRAME_EXTENTS"])
            if result is None or result.returncode != 0:
                return False
            extents = re.search(r"=\s*(\d+),\s*(\d+),\s*(\d+),\s*(\d+)", result.stdout)
            # No property at all means no window manager frame.
            return extents is None or not any(int(value) for value in extents.groups())

        def in_place() -> bool:
            result = call(["xdotool", "getwindowgeometry", "--shell", window_id])
            if result is None or result.returncode != 0:
                return False
            values = dict(re.findall(r"^(X|Y|WIDTH|HEIGHT)=(-?\d+)$", result.stdout, re.M))
            return values == {
                "X": str(x), "Y": str(y), "WIDTH": str(width), "HEIGHT": str(height),
            }

        while True:
            if not frameless():
                call([sys.executable, "-c", MOTIF_HINTS_SCRIPT, str(int(window_id, 0))])
            elif in_place():
                return True
            else:
                # Move only once the frame is gone: a still-decorated window
                # would be shifted by its frame extents.
                call(["xdotool", "windowmove", window_id, str(x), str(y)])
                call(["xdotool", "windowsize", window_id, str(width), str(height)])
            remaining = deadline - time.monotonic()
            if remaining <= 0 or (cancel is not None and cancel.is_set()):
                return False
            time.sleep(min(0.1, remaining))

    def keydown(self, keys: list[str]) -> None:
        procs.run(["xdotool", "keydown", "--delay", "0", *keys], env_extra=self._env())

    def keyup(self, keys: list[str]) -> None:
        procs.run(["xdotool", "keyup", "--delay", "0", *keys], env_extra=self._env())

    def hold_in_background(self, keys: list[str], hold_ms: int) -> "BackgroundHold":
        """Press now, release after ``hold_ms`` even if this process is gone."""
        argv = ["xdotool", "keydown", "--delay", "0", *keys, "sleep", f"{max(hold_ms, 0) / 1000:.3f}",
                "keyup", "--delay", "0", *reversed(keys)]
        process = subprocess.Popen(argv, env={**os.environ, **self._env()}, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return BackgroundHold(self, keys, process)

    def tap(self, keys: list[str], hold_ms: int = 100) -> None:
        self.keydown(keys)
        time.sleep(max(hold_ms, 0) / 1000)
        self.keyup(list(reversed(keys)))

    @staticmethod
    def _tap_seq_argv(keys: list[str], hold_ms: int, gap_ms: int, count: int) -> list[str]:
        argv = ["xdotool"]
        for _index in range(count):
            argv.extend(["keydown", "--delay", "0", *keys])
            if hold_ms:
                argv.extend(["sleep", f"{hold_ms / 1000:.3f}"])
            argv.extend(["keyup", "--delay", "0", *reversed(keys)])
            if gap_ms:
                argv.extend(["sleep", f"{gap_ms / 1000:.3f}"])
        return argv

    def tap_seq_in_background(self, keys: list[str], hold_ms: int = 100,
                              gap_ms: int = 50, count: int = 1) -> subprocess.Popen:
        """Start one bounded tap sequence without waiting for it to finish.

        Browser action loops are observe-blocking: if the caller waits for a
        real-time burst, there is always an inputless observe/decide gap after
        it.  The process is still finite, so even an orphaned agent cannot
        leave the keyboard pulsing for longer than the requested burst.
        """
        count = max(1, int(count))
        hold_ms = max(0, int(hold_ms))
        gap_ms = max(0, int(gap_ms))
        argv = self._tap_seq_argv(keys, hold_ms, gap_ms, count)
        return subprocess.Popen(
            argv,
            env={**os.environ, **self._env()},
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def tap_seq(self, keys: list[str], hold_ms: int = 100, gap_ms: int = 50,
                count: int = 1) -> None:
        """Repeat a tap sequence inside one xdotool invocation.

        One process for the whole burst removes the per-tap keydown/keyup spawn
        cost that made production mashing about 30% slower than local trials.
        """
        count = max(1, int(count))
        hold_ms = max(0, int(hold_ms))
        gap_ms = max(0, int(gap_ms))
        if count == 1 and gap_ms == 0:
            self.tap(keys, hold_ms)
            return
        argv = self._tap_seq_argv(keys, hold_ms, gap_ms, count)
        timeout = (count * (hold_ms + gap_ms)) / 1000.0 + 2.0
        try:
            result = procs.run(argv, env_extra=self._env(), timeout=timeout)
        except subprocess.TimeoutExpired:
            self._release_after_failed_seq(keys)
            return
        if getattr(result, "returncode", 1) != 0:
            self._release_after_failed_seq(keys)

    def _release_after_failed_seq(self, keys: list[str]) -> None:
        # Do not replay a partially delivered burst: a second run would double
        # taps. Release the keys and let the next observation decide.
        try:
            self.keyup(list(reversed(keys)))
        except (OSError, subprocess.SubprocessError):
            pass

    def type_text(self, text: str) -> None:
        procs.run(["xdotool", "type", "--delay", "50", text], env_extra=self._env())

    def mouse_click(self, x: int, y: int, button: int = 1) -> None:
        procs.run(
            ["xdotool", "mousemove", str(x), str(y), "click", str(button)],
            env_extra=self._env(),
        )


class BackgroundHold:
    """Keys one xdotool process holds down and releases by itself."""

    def __init__(self, xkit, keys, process):
        self._xkit, self._keys, self._process = xkit, list(keys), process

    def cancel(self, *, release: bool) -> None:
        """End the timer; ``release=False`` leaves the keys down for a next hold."""
        if self._process.poll() is None:
            self._process.kill()
            self._process.wait()
            if release:
                self._xkit.keyup(list(reversed(self._keys)))
