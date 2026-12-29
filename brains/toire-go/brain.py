#!/usr/bin/env python3
"""Deterministic browser-game brain for トイレへGO.

The game is an HSP3Dish canvas game.  DevTools injection is not a safe control
path for it: the renderer can starve the page's main thread, and production
input must remain the same X11 key path used by other browser games.  This
brain therefore uses only the screenshot already produced by the browser
adapter plus fixed game rules reviewed from the published HSP source.

Important game invariants used here:

* only a fresh jump-key press starts a jump; collision checks are skipped
  for the whole jump arc, so the brain uses a precise press/release grid;
* horizontal movement remains available during a jump, but vertical movement
  is intentionally blocked by the game while airborne;
* stage 1's fixed toilet is approached from the left; jumping must stop
  and the runner must make one small final lane/x adjustment or the jump
  invulnerability also suppresses the toilet collision;
* stage 2 keeps jump-locking through the 500cm warning because obstacles
  still spawn; once the distance enters the 200cm/100cm finish window the
  brain cancels Shift and Space, then moves Up while the moving toilet
  traverses the runner's lane.

The screenshot classifiers are intentionally narrow fixed-color probes.  They
never store or print image content and are used only to distinguish the
stage-2 cyan window background and the red bottom HUD warning.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
import sys
import tempfile
import time

SPACE_PULSE_HOLD_MS = 20
SPACE_PULSE_GAP_MS = 20
# A thousand pulses is the action-contract maximum, but its nominal forty
# seconds becomes long enough under xdotool/X11 overhead that the adapter can
# treat the bounded process as stuck on a loaded software-rendering host.  A
# ten-second burst has the same input grid, is still finite and explicitly
# cancellable, and its measured overhead stays well inside the adapter grace.
SPACE_PULSES = 250
SHIFT_HOLD_MS = 100
SHIFT_GAP_MS = 100
SHIFT_PULSES = 35
HORIZONTAL_HOLD_MS = 200
DOWN_HOLD_MS = 8000
# A jump arc is 74 game frames.  Under the software renderer observed in
# production-like Xvfb this can take close to four wall-clock seconds, and the
# bottom-to-stage1-toilet climb then needs about two more seconds at 2 internal
# pixels per frame.  A three-second Up burst therefore often expired just before
# the final landing and the runner stayed in the bottom lane.  Eight seconds is
# still bounded, but covers the worst final jump plus the climb.  Overshooting
# upward is safe here: the fixed/moving toilet collision is checked while the
# runner passes through its band, so the input need not stop at an exact lane.
FINISH_UP_HOLD_MS = 8000
# Stage 1 stops spawning new obstacles as soon as the 500cm boss/toilet phase
# starts, but already spawned walkers/cars keep crossing the screen.  Cancelling
# the jump chain immediately leaves the runner grounded while those residual
# obstacles can still overlap the landing frame.  Keep the protective jump chain
# for a bounded grace period first; at the observed software-rendering frame
# rate this lets even the slow residual walker leave the screen before the final
# landing/climb begins.
STAGE1_FINISH_JUMP_CLEAR_S = 10.0
# The stage-1 boss is fixed at x=200 and uses a radius-25 collision probe.
# Once the runner lands right of x=225 the boss cannot collide regardless of
# the shared y position.  Keep the collision-skipping jump chain until the
# runner is safely past that line; cancelling only because a fixed grace had
# elapsed left slow software-rendered runs grounded at x~170 while moving
# toward the toilet.
STAGE1_FINISH_BOSS_SAFE_X = 230.0
# Even if player detection or horizontal input is unhealthy, do not jump-lock
# forever.  This fallback is deliberately much longer than the residual
# obstacle grace: at the slow rate observed in the local end-to-end run,
# x=40 -> x=230 takes roughly twenty-four seconds.
STAGE1_FINISH_MAX_AIRBORNE_S = 35.0
# Post-grace horizontal correction happens only after residual obstacles are
# expected to be gone.  A half-second pulse is intentionally longer than the
# normal targeting nudge: software rendering otherwise turns a 100ms key hold
# into only a couple of game frames, making the left-side-to-toilet crossing
# take most of the remaining stamina.
FINISH_HORIZONTAL_HOLD_MS = 500
# Forward distance decreases regardless of the runner's x position.  Normal
# play therefore keeps the runner far left, where a newly spawned obstacle at
# x=320 leaves several seconds of reaction time even under software rendering.
# Moving toward the fixed stage-1 toilet x is delayed until residual finish
# obstacles have cleared; there is no rush because that toilet is stationary.
NORMAL_X = 40
STAGE1_TOILET_X = 260
DISTANCE_FINISH_HAMMING_MAX = 72
ENTER_PERIOD_S = 2.5
STALE_AFTER_S = 15.0
STAGE2_CYAN_MIN = 1500
RED_HUD_MIN = 8
STAGE1_TOILET_MIN = 80
STATE_SCHEMA = 5
# The stock Emscripten/HSP shell reserves a small fixed amount of vertical
# space above the bordered canvas even after the loading spinner is hidden.
# On the production 960px-wide app window the canvas content begins 30 CSS pixels
# below the outer browser window top.  The browser adapter can only publish
# window geometry, so this game-specific probe calibration accounts for that
# fixed shell layout here rather than complicating the generic adapter.
HSP_SHELL_TOP_PX = 30
GAME_CANVAS_WIDTH = 640
GAME_CANVAS_HEIGHT = 410
# The legacy probes were calibrated against the unmodified page whose canvas
# starts 7.5 CSS px left of the brain's centered-canvas approximation.  The
# fitted reconstruction uses the real canvas instead of that accidental page
# layout.  HUD digit cells are measured directly in canvas display pixels and
# therefore move seven columns right; player coordinates are divided by two
# for internal game units, so the same layout difference is 3.75 there.  Keep
# the gameplay controller in its validated legacy coordinate frame.
FITTED_PROBE_X_SHIFT = 3.75
FITTED_DIGIT_X_SHIFT = 7

# Exact red core bitmaps of HUD digits in the fixed HSP canvas font, packed
# as 16 bits per row.  The game scales its internal 320x200 canvas by two, so
# a digit occupies a deterministic 16x23 screenshot cell.  Tiny fixed bitmaps
# are used instead of an OCR dependency: only leading "2" (299-200cm) and
# fallback "1" are needed for the stage-2 finish safety window, and matching
# is confined to the bottom HUD digit cell.
DIGIT1_ROWS = (
    0x0180, 0x0180, 0x1f80, 0x1f80, 0x0780, 0x0780, 0x0780, 0x0780,
    0x0780, 0x0780, 0x0780, 0x0780, 0x0780, 0x0780, 0x0780, 0x0780,
    0x0780, 0x0780, 0x0780, 0x0780, 0x0780, 0x0780, 0x0780,
)
DIGIT2_ROWS = (
    0x3fc0, 0x3fc0, 0xc030, 0xc030, 0x003c, 0x003c, 0x003c, 0x003c,
    0x003c, 0x0030, 0x0030, 0x00f0, 0x00f0, 0x00c0, 0x00c0, 0x0f00,
    0x0f00, 0x3c00, 0x3c00, 0xf000, 0xf000, 0xfffc, 0xfffc,
)
# Black exact core bitmap of digit "6".  A leading black 6 means a fresh
# sub-7000cm attempt (the exact 7000 initial value lasts only one decrement)
# and is used only to clear a stale finish latch after death.
DIGIT6_ROWS = (
    0x00f0, 0x00f0, 0x0c0c, 0x0c0c, 0x3000, 0x3000, 0x3000, 0xf000,
    0xf000, 0xf0f0, 0xf0f0, 0xf00c, 0xf00c, 0xc00c, 0xc00c, 0xf00c,
    0xf00c, 0x300c, 0x300c, 0x300c, 0x300c, 0x0c30, 0x0c30,
)

RIGHT = "Right"
LEFT = "Left"
UP = "Up"
DOWN = "Down"
SPACE = "space"
SHIFT = "Shift_L"
ENTER = "Return"

def default_state_file() -> Path:
    return Path(__file__).resolve().parents[2] / "run" / "brain" / "toire-go" / "state.json"

def state_file() -> Path:
    override = os.environ.get("DOCICH_TOIRE_STATE_FILE")
    return Path(override) if override else default_state_file()

def load_state(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}

def save_state(path: Path, state: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state, fh, sort_keys=True, separators=(",", ":"))
        os.replace(tmp_name, path)
    except OSError:
        # Gameplay must never stop because the small state cache could not be
        # written.  The next cycle simply rebuilds the same bounded state.
        try:
            os.unlink(tmp_name)
        except (OSError, UnboundLocalError):
            pass

def _count_near_rgb(data: bytes, width: int, height: int, box, target, tolerance: int) -> int:
    left = max(0, min(width, int(box[0])))
    top = max(0, min(height, int(box[1])))
    right = max(left, min(width, int(box[2])))
    bottom = max(top, min(height, int(box[3])))
    if right <= left or bottom <= top:
        return 0
    if tolerance == 0:
        needle = bytes((target[0], target[1], target[2]))
        total = 0
        row_len = (right - left) * 3
        for y in range(top, bottom):
            start = (y * width + left) * 3
            end = start + row_len
            pos = start
            while True:
                pos = data.find(needle, pos, end)
                if pos < 0:
                    break
                if (pos - start) % 3 == 0:
                    total += 1
                pos += 1
        return total
    total = 0
    for y in range(top, bottom):
        row = y * width * 3
        for x in range(left, right):
            index = row + x * 3
            if (abs(data[index] - target[0]) <= tolerance
                    and abs(data[index + 1] - target[1]) <= tolerance
                    and abs(data[index + 2] - target[2]) <= tolerance):
                total += 1
    return total


def _red_digit_hamming(data: bytes, width: int, height: int, left: int, top: int, rows: tuple[int, ...]) -> int:
    """Compare the first bottom-HUD digit cell with a fixed red digit bitmap."""
    if left < 0 or top < 0 or left + 16 > width or top + len(rows) > height:
        return 999
    diff = 0
    for yy, expected_row in enumerate(rows):
        row = (top + yy) * width * 3
        for xx in range(16):
            index = row + (left + xx) * 3
            red = (data[index] > 150 and data[index + 1] < 120 and data[index + 2] < 120
                   and data[index] > data[index + 1] * 1.5 and data[index] > data[index + 2] * 1.5)
            expected = bool(expected_row & (1 << (15 - xx)))
            if red != expected:
                diff += 1
    return diff


def _black_digit_hamming(data: bytes, width: int, height: int, left: int, top: int, rows: tuple[int, ...]) -> int:
    """Compare the first bottom-HUD digit cell with a fixed black digit bitmap."""
    if left < 0 or top < 0 or left + 16 > width or top + len(rows) > height:
        return 999
    diff = 0
    for yy, expected_row in enumerate(rows):
        row = (top + yy) * width * 3
        for xx in range(16):
            index = row + (left + xx) * 3
            black = data[index] < 60 and data[index + 1] < 60 and data[index + 2] < 60
            expected = bool(expected_row & (1 << (15 - xx)))
            if black != expected:
                diff += 1
    return diff


def _player_position(
    data: bytes, width: int, height: int,
    left: int, top: int, right: int, bottom: int,
) -> tuple[float, float] | None:
    """Locate the runner from its unique exact skin color in the scaled canvas.

    The sprite is scaled by two.  In the first animation cell the leftmost
    skin pixel is 10 internal pixels right of the sprite origin and its top is
    6 internal pixels below it.  Those offsets are stable across the two run
    frames in live captures, so integer internal coordinates are enough for
    lane control and avoid any OCR/model dependency.
    """
    clipped_left = max(0, left)
    clipped_top = max(0, top)
    clipped_right = min(width, right)
    clipped_bottom = min(height, bottom)
    if clipped_right <= clipped_left or clipped_bottom <= clipped_top:
        return None
    needle = bytes((255, 162, 117))
    count = 0
    min_x = None
    min_y = None
    row_len = (clipped_right - clipped_left) * 3
    for y in range(clipped_top, clipped_bottom):
        start = (y * width + clipped_left) * 3
        end = start + row_len
        pos = start
        while True:
            pos = data.find(needle, pos, end)
            if pos < 0:
                break
            if (pos - start) % 3 == 0:
                count += 1
                x = clipped_left + (pos - start) // 3
                if min_x is None or x < min_x:
                    min_x = x
                if min_y is None:
                    min_y = y
            pos += 1
    if count < 20 or min_x is None or min_y is None:
        return None
    return ((min_x - left - 20) / 2.0, (min_y - top) / 2.0 - 6.0)

def _read_ffmpeg_rgb_image(
    path: str, crop_scale: tuple[int, int, int, int] | None = None,
) -> tuple[int, int, bytes]:
    """Decode a local screenshot through the ffmpeg binary the adapter already requires.

    Pillow is the fast path where the optional screen tooling is installed, but
    the game agent must not silently lose stage detection on a minimal
    production Python install.  ffmpeg writes a simple binary PPM stream; only
    that fixed shape is accepted and malformed output fails closed to neutral
    probes rather than guessed gameplay input.
    """
    command = [
        "ffmpeg", "-loglevel", "error", "-i", path,
    ]
    if crop_scale is not None:
        crop_x, crop_y, crop_width, crop_height = crop_scale
        command += [
            "-vf",
            f"crop={crop_width}:{crop_height}:{crop_x}:{crop_y},"
            f"scale={GAME_CANVAS_WIDTH}:{GAME_CANVAS_HEIGHT}:flags=neighbor",
        ]
    command += [
        "-frames:v", "1", "-f", "image2pipe", "-c:v", "ppm", "-",
    ]
    result = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=3,
        check=False,
    )
    if result.returncode != 0:
        raise ValueError("ffmpeg could not decode screenshot")
    match = re.match(rb"^P6\s+(\d+)\s+(\d+)\s+255\s", result.stdout)
    if match is None:
        raise ValueError("unexpected ffmpeg ppm header")
    width = int(match.group(1))
    height = int(match.group(2))
    if not (0 < width <= 4096 and 0 < height <= 4096):
        raise ValueError("screenshot dimensions are outside the bounded shape")
    pixels = result.stdout[match.end():]
    if len(pixels) != width * height * 3:
        raise ValueError("unexpected ffmpeg ppm payload length")
    return width, height, pixels


def _read_rgb_image(
    path: str, crop_scale: tuple[int, int, int, int] | None = None,
) -> tuple[int, int, bytes]:
    try:
        from PIL import Image

        with Image.open(path) as image:
            rgb = image.convert("RGB")
            if crop_scale is not None:
                crop_x, crop_y, crop_width, crop_height = crop_scale
                rgb = rgb.crop((crop_x, crop_y, crop_x + crop_width, crop_y + crop_height))
                rgb = rgb.resize(
                    (GAME_CANVAS_WIDTH, GAME_CANVAS_HEIGHT),
                    Image.Resampling.NEAREST,
                )
            return rgb.width, rgb.height, rgb.tobytes()
    except ImportError:
        return _read_ffmpeg_rgb_image(path, crop_scale)


def _fitted_canvas_crop(meta: dict | None) -> tuple[int, int, int, int] | None:
    """Return the scaled CSS canvas crop when the capture hook fitted it.

    The presentation hook scales the 640x410 canvas with nearest-neighbor
    rendering.  Reconstructing that crop back to 640x410 keeps the small
    digit/skin probes exact-color based instead of forcing every probe to
    understand fractional browser scaling.
    """
    if not isinstance(meta, dict) or meta.get("browser_fit_game_canvas") is not True:
        return None
    window = meta.get("browser_window")
    if not isinstance(window, dict):
        return None
    x = window.get("x")
    y = window.get("y")
    window_width = window.get("width")
    window_height = window.get("height")
    if not (type(x) is int and type(y) is int
            and type(window_width) is int and type(window_height) is int
            and x >= 0 and y >= 0 and window_width > 0 and window_height > 0):
        return None
    scale = min(
        window_width / GAME_CANVAS_WIDTH,
        window_height / GAME_CANVAS_HEIGHT,
    )
    scaled_width = GAME_CANVAS_WIDTH * scale
    scaled_height = GAME_CANVAS_HEIGHT * scale
    precise_left = x + (window_width - scaled_width) / 2
    precise_top = y
    left = int(round(precise_left))
    right = int(round(precise_left + scaled_width))
    top = int(round(precise_top))
    bottom = int(round(precise_top + scaled_height))
    return (left, top, max(1, right - left), max(1, bottom - top))

def _canvas_origin(width: int, height: int, meta: dict | None) -> tuple[int, int, int, int]:
    """Return the browser-window canvas area inside a full-display screenshot."""
    window = meta.get("browser_window") if isinstance(meta, dict) else None
    if isinstance(window, dict):
        x = window.get("x")
        y = window.get("y")
        window_width = window.get("width")
        window_height = window.get("height")
        if (type(x) is int and type(y) is int
                and type(window_width) is int and type(window_height) is int
                and 0 <= x < width and 0 <= y < height
                and 0 < window_width <= width - x and 0 < window_height <= height - y):
            return (
                x, y + HSP_SHELL_TOP_PX,
                window_width, max(0, window_height - HSP_SHELL_TOP_PX),
            )
    return 0, HSP_SHELL_TOP_PX, width, max(0, height - HSP_SHELL_TOP_PX)

def screenshot_features(path: str | None, meta: dict | None = None) -> dict:
    """Return bounded stage probes, or neutral values when unavailable."""
    if not path:
        return {"stage2_cyan": 0, "red_hud": 0, "stage1_toilet": 0,
            "distance_finish_diff": 999, "restart_digit_diff": 999,
            "player_x": None, "player_y": None}
    try:
        crop_scale = _fitted_canvas_crop(meta)
        width, height, data = _read_rgb_image(path, crop_scale)
        # The game canvas is 640x410 and centered horizontally in the
        # browser viewport.  The large gameplay fills are exact flat colors
        # in live Chrome captures, so exact byte scans stay cheap even at
        # this game's short observation interval.  A fitted browser canvas is
        # first reconstructed to the same logical 640x410 shape, so the scan
        # coordinates below intentionally remain shared by both layouts.
        if crop_scale is not None:
            canvas_left = 0
            canvas_right = min(width, GAME_CANVAS_WIDTH)
            canvas_top = 0
            canvas_bottom = min(height, GAME_CANVAS_HEIGHT)
        else:
            window_x, window_y, window_width, _window_height = _canvas_origin(width, height, meta)
            canvas_left = max(0, window_x + (window_width - 640) // 2)
            canvas_right = min(width, canvas_left + 640)
            canvas_top = max(0, window_y)
            canvas_bottom = min(height, canvas_top + 410)
        cyan = _count_near_rgb(
            data,
            width,
            height,
            (canvas_left, canvas_top + 20, canvas_right, min(canvas_bottom, canvas_top + 180)),
            (0, 255, 255),
            0,
        )
        red = _count_near_rgb(
            data,
            width,
            height,
            (canvas_left, min(canvas_bottom, canvas_top + 370), canvas_right, canvas_bottom),
            (255, 0, 0),
            0,
        )
        # Stage 1's toilet is mostly exact RGB(192,192,192); no other large
        # gameplay sprite uses that flat gray.  It sits lower on the screen.
        stage1_toilet = _count_near_rgb(
            data,
            width,
            height,
            (canvas_left, canvas_top + 145, canvas_right, min(canvas_bottom, canvas_top + 320)),
            (192, 192, 192),
            0,
        )
        digit_x_shift = FITTED_DIGIT_X_SHIFT if crop_scale is not None else 0
        digit1_diff = min(
            _red_digit_hamming(
                data, width, height,
                canvas_left + 78 + digit_x_shift + dx, canvas_top + 384 + dy, DIGIT1_ROWS,
            )
            for dx in (-1, 0, 1)
            for dy in ((-1, 0, 1) if crop_scale is not None else (0,))
        )
        digit2_diff = min(
            _red_digit_hamming(
                data, width, height,
                canvas_left + 78 + digit_x_shift + dx, canvas_top + 384 + dy, DIGIT2_ROWS,
            )
            for dx in (-1, 0, 1)
            for dy in ((-1, 0, 1) if crop_scale is not None else (0,))
        )
        distance_finish_diff = min(digit1_diff, digit2_diff)
        restart_digit_diff = min(
            _black_digit_hamming(
                data, width, height,
                canvas_left + 78 + digit_x_shift + dx, canvas_top + 384 + dy, DIGIT6_ROWS,
            )
            for dx in (-1, 0, 1)
            for dy in ((-1, 0, 1) if crop_scale is not None else (0,))
        )
        player = _player_position(
            data, width, height, canvas_left, canvas_top, canvas_right, min(canvas_bottom, canvas_top + 370),
        )
        if crop_scale is not None and player is not None:
            player = (player[0] - FITTED_PROBE_X_SHIFT, player[1])
        return {
            "stage2_cyan": cyan,
            "red_hud": red,
            "stage1_toilet": stage1_toilet,
            "distance_finish_diff": distance_finish_diff,
            "restart_digit_diff": restart_digit_diff,
            "player_x": player[0] if player is not None else None,
            "player_y": player[1] if player is not None else None,
        }
    except Exception:
        return {"stage2_cyan": 0, "red_hud": 0, "stage1_toilet": 0,
            "distance_finish_diff": 999, "restart_digit_diff": 999,
            "player_x": None, "player_y": None}

def enter_action(state: dict, now: float) -> dict | None:
    last_enter = state.get("last_enter")
    if type(last_enter) not in (int, float) or now - float(last_enter) >= ENTER_PERIOD_S:
        state["last_enter"] = now
        # Enter is start/restart UI input, not movement.  Keep it as an
        # independent bounded stream so it does not cancel the continuous
        # Space/Shift streams and reopen a landing-frame collision window.
        return {
            "type": "tap_seq",
            "keys": [ENTER],
            "hold_ms": 40,
            "gap_ms": 0,
            "count": 1,
            "background": True,
        }
    return None

def continuous_run_actions(player_x: float | None, target_x: float = NORMAL_X) -> list[dict]:
    """Keep the runner airborne with a dense bounded input grid.

    Live browser measurement is decisive for the input shape here: one long
    Space hold jumps once but does not reliably re-arm after landing in this
    Emscripten/HSP build, while a 20ms-down/20ms-up pulse grid keeps the
    runner chaining jumps.  The exact browser input coalescing mechanism is
    not part of the contract; the bounded grid simply keeps ordered release
    and press transitions shorter than the roughly 50ms software-rendered
    frame interval.  The stream is finite so a crashed agent cannot hold the
    keyboard forever, but long enough that adapter-side replacement seams are
    rare.
    Down is held in its own stream: vertical input is ignored while
    airborne, but each landing frame moves the lane downward.  The bottom lane
    is intentionally used during the long run because random obstacle y
    positions are least dense around its collision point.  Right/Left are
    separate small streams because horizontal position does not affect forward
    progress.  Normal play uses the left side for reaction time; finish logic
    uses its own post-grace horizontal correction toward the toilet.
    """
    actions = [
        {
            "type": "tap_seq",
            "keys": [SPACE],
            "hold_ms": SPACE_PULSE_HOLD_MS,
            "gap_ms": SPACE_PULSE_GAP_MS,
            "count": SPACE_PULSES,
            "background": True,
        },
        {
            "type": "tap_seq",
            "keys": [SHIFT],
            "hold_ms": SHIFT_HOLD_MS,
            "gap_ms": SHIFT_GAP_MS,
            "count": SHIFT_PULSES,
            "background": True,
        },
        {
            "type": "tap_seq",
            "keys": [DOWN],
            "hold_ms": DOWN_HOLD_MS,
            "gap_ms": 0,
            "count": 1,
            "background": True,
        },
    ]
    if type(player_x) in (int, float):
        if player_x < target_x - 6:
            horizontal = RIGHT
        elif player_x > target_x + 6:
            horizontal = LEFT
        else:
            horizontal = None
        if horizontal is not None:
            actions.append({
                "type": "tap_seq",
                "keys": [horizontal],
                "hold_ms": HORIZONTAL_HOLD_MS,
                "gap_ms": 0,
                "count": 1,
                "background": True,
            })
    return actions

def cancel_streams_action() -> dict:
    # Enter is inert during active gameplay but is a normal foreground action,
    # so BrowserAdapter uses it to cancel every background movement stream.
    # Dedicated finish inputs after this action can then be airborne-free.
    return {"type": "key", "keys": [ENTER], "hold_ms": 40}

def decide(obs: dict, *, state_path: Path | None = None) -> tuple[list[dict], dict]:
    now = obs.get("ts")
    if type(now) not in (int, float):
        now = time.time()
    now = float(now)
    path = state_path if state_path is not None else state_file()
    state = load_state(path)
    if state.get("schema") not in (None, STATE_SCHEMA):
        state = {}

    # A corner restart tears down the browser and agent but not necessarily
    # this small cache.  Any observation gap far longer than the 500ms loop is
    # therefore treated as a new run; otherwise a stale finish latch could
    # leave the next attempt grounded forever.
    last_seen = state.get("last_seen")
    if type(last_seen) in (int, float) and now - float(last_seen) > STALE_AFTER_S:
        state = {}
    state["schema"] = STATE_SCHEMA
    state["last_seen"] = now

    probes = screenshot_features(obs.get("screenshot"), obs.get("meta"))
    stage2 = probes["stage2_cyan"] >= STAGE2_CYAN_MIN
    red_hud = probes["red_hud"] >= RED_HUD_MIN
    player_x = probes.get("player_x")

    if probes["restart_digit_diff"] <= 28:
        # A leading black 6 means a fresh sub-7000cm attempt.  This is stronger
        # evidence than a missing red frame and must clear finish latches even
        # when Enter restarts a failed attempt in less than two seconds.
        for key in (
            "stage1_finish", "stage1_cancel_sent", "stage1_red_last_seen",
            "stage1_finish_since", "stage2_finish", "stage2_cancel_sent",
            "stage2_red_last_seen", "stage1_finish_up_fired", "stage1_x_missing_ticks",
        ):
            state.pop(key, None)

    gameplay_actions: list[dict] = []

    if stage2:
        state.pop("stage1_finish", None)
        state.pop("stage1_cancel_sent", None)
        state.pop("stage1_red_last_seen", None)
        state.pop("stage1_finish_since", None)
        state.pop("stage1_finish_up_fired", None)
        state.pop("stage1_x_missing_ticks", None)
        if red_hud:
            state["stage2_red_last_seen"] = now
            # The leading 2 first appears at 299cm.  With Shift released the
            # toilet activates 19 frames later and then needs about 60 more
            # frames to reach the x=260 lane.  At the low software-rendering
            # frame rate this is normally close to one 74-frame jump arc, so
            # most chained jumps end just as the toilet arrives.  Holding Shift
            # here would shorten that margin and is deliberately avoided.
            if probes["distance_finish_diff"] <= DISTANCE_FINISH_HAMMING_MAX:
                state["stage2_finish"] = True
        elif (type(state.get("stage2_red_last_seen")) in (int, float)
                and now - float(state["stage2_red_last_seen"]) > 4.0):
            # Red distance text is persistent during this phase.  A long
            # absence means death/clear/transition rather than a one-frame
            # classification miss, so do not keep the next attempt grounded.
            state.pop("stage2_finish", None)
            state.pop("stage2_cancel_sent", None)
            state.pop("stage2_red_last_seen", None)

        if state.get("stage2_finish") is True:
            if state.get("stage2_cancel_sent") is not True:
                gameplay_actions.append(cancel_streams_action())
                state["stage2_cancel_sent"] = True
            # The stage-2 toilet collision band is high (y=24, with upward
            # movement clamped at y=20).  Keep Up held in an independent
            # bounded stream; it is inert while the final jump arc finishes
            # and then moves the runner into that band.  No Space, Shift, or
            # horizontal input is included: the moving toilet traverses every
            # x position by itself.
            gameplay_actions.append({
                "type": "tap_seq",
                "keys": [UP],
                "hold_ms": FINISH_UP_HOLD_MS,
                "gap_ms": 0,
                "count": 1,
                "background": True,
            })
        else:
            gameplay_actions.extend(continuous_run_actions(player_x))
    else:
        for key in ("stage2_finish", "stage2_cancel_sent", "stage2_red_last_seen"):
            state.pop(key, None)
        # In stage 1 the distance is clamped at 500cm and the toilet is fixed
        # at x=260,y=90.  The red HUD itself is therefore a stable finish
        # signal; the gray sprite is only a secondary visual confirmation.
        if red_hud or probes["stage1_toilet"] >= STAGE1_TOILET_MIN:
            state["stage1_finish"] = True
            state["stage1_red_last_seen"] = now
            if type(state.get("stage1_finish_since")) not in (int, float):
                state["stage1_finish_since"] = now
        elif (type(state.get("stage1_red_last_seen")) in (int, float)
                and now - float(state["stage1_red_last_seen"]) > 4.0):
            state.pop("stage1_finish", None)
            state.pop("stage1_cancel_sent", None)
            state.pop("stage1_red_last_seen", None)
            state.pop("stage1_finish_since", None)
            state.pop("stage1_finish_up_fired", None)
            state.pop("stage1_x_missing_ticks", None)

        if state.get("stage1_finish") is True:
            finish_since = state.get("stage1_finish_since")
            if type(finish_since) not in (int, float):
                finish_since = now
                state["stage1_finish_since"] = now
            finish_elapsed = now - float(finish_since)
            detected_x = type(player_x) in (int, float)
            # Horizontal movement remains available during a jump.  Use the
            # protected finish arc itself to move toward the fixed toilet, and
            # cancel only after the runner is horizontally beyond the boss's
            # collision reach.  Missing detection or stuck horizontal input
            # eventually falls back to the old time-only behaviour rather than
            # deadlocking the corner.  Once cancellation has started it is
            # terminal: post-cancel horizontal correction must be allowed to
            # cross the pre-cancel safety threshold while centering on x=260.
            boss_clear = (
                detected_x and float(player_x) >= STAGE1_FINISH_BOSS_SAFE_X
            ) or finish_elapsed >= STAGE1_FINISH_MAX_AIRBORNE_S
            if (state.get("stage1_cancel_sent") is not True
                    and (finish_elapsed < STAGE1_FINISH_JUMP_CLEAR_S or not boss_clear)):
                gameplay_actions.extend(
                    continuous_run_actions(player_x, target_x=STAGE1_TOILET_X)
                )
            else:
                if state.get("stage1_cancel_sent") is not True:
                    gameplay_actions.append(cancel_streams_action())
                    state["stage1_cancel_sent"] = True
                # Normal play intentionally uses the safer bottom lane, so the
                # finish must climb back through the fixed toilet's y=90 collision
                # band.  Up is bounded and independent; unlike the cancelled Down
                # stream, it becomes effective as soon as the final jump lands.
                # It starts only once horizontal detection is inside the fixed
                # toilet's x band: otherwise the runner would pass the whole
                # vertical band before reaching x=245 and then wait uselessly at
                # the ceiling.  Missing player detection keeps the previous
                # optimistic fallback rather than deadlocking the finish.
                detected = type(player_x) in (int, float)
                if detected:
                    state.pop("stage1_x_missing_ticks", None)
                    horizontal_aligned = (
                        STAGE1_TOILET_X - 15 <= player_x <= STAGE1_TOILET_X + 14
                    )
                else:
                    # docich#8736 item10: 1 tick の欠測で楽観フォールバックすると
                    # 帯外のまま UP が発火し、再検出されてもキー非重複で解除されず
                    # 左端から天井へ張り付く。1 tick の欠測では発火せず連続欠測でだけ
                    # 従来の楽観フォールバック (デッドロック回避) を効かせる。
                    missing = int(state.get("stage1_x_missing_ticks") or 0) + 1
                    state["stage1_x_missing_ticks"] = missing
                    horizontal_aligned = missing >= 2
                if (detected and not horizontal_aligned
                        and state.pop("stage1_finish_up_fired", None)):
                    # 帯外で再検出されたら進行中の UP をキャンセルする。
                    # Enter は gameplay 中で inert な前景入力で、全背景ストリームを
                    # 止める。水平補正は同 tick に後続で再発行される。
                    gameplay_actions.append(cancel_streams_action())
                if horizontal_aligned:
                    state["stage1_finish_up_fired"] = True
                    gameplay_actions.append({
                        "type": "tap_seq",
                        "keys": [UP],
                        "hold_ms": FINISH_UP_HOLD_MS,
                        "gap_ms": 0,
                        "count": 1,
                        "background": True,
                    })
                # Grounded at the original y=60 the vertical margin is 20px, so
                # the fixed toilet can be hit from x=245..274 while passing that
                # band.  Normal play now stays far left for reaction time, so
                # the finish phase corrects toward x=260 only after residual
                # obstacles have had time to leave the screen.
                if type(player_x) in (int, float):
                    horizontal = None
                    if player_x < STAGE1_TOILET_X - 15:
                        horizontal = RIGHT
                    elif player_x > STAGE1_TOILET_X + 14:
                        horizontal = LEFT
                    if horizontal is not None:
                        gameplay_actions.append({
                            "type": "tap_seq",
                            "keys": [horizontal],
                            "hold_ms": FINISH_HORIZONTAL_HOLD_MS,
                            "gap_ms": 0,
                            "count": 1,
                            "background": True,
                        })
        else:
            # Title, intro, clear, game-over and normal stage-1 play all use
            # the same movement script.  Enter is a separate non-repeated
            # action below; embedding it in the continuous movement stream
            # would press it dozens of times and skip whole screens.
            gameplay_actions.extend(continuous_run_actions(player_x))
            state.pop("stage1_finish", None)
            state.pop("stage1_cancel_sent", None)
            state.pop("stage1_red_last_seen", None)
            state.pop("stage1_finish_since", None)

    enter = enter_action(state, now)
    actions = ([enter] if enter is not None else []) + list(gameplay_actions)

    save_state(path, state)
    return actions, state

def main() -> int:
    try:
        raw = sys.stdin.read()
        obs = json.loads(raw)
        if not isinstance(obs, dict):
            raise ValueError("observation is not an object")
        if not isinstance(obs.get("game"), str) or not obs.get("game"):
            raise ValueError("observation game is missing")
        actions, _state = decide(obs)
        print(json.dumps({"actions": actions}, ensure_ascii=False, separators=(",", ":")))
        return 0
    except Exception:
        # CommandBrain treats nonzero output as a bounded no-action cycle.
        # No exception text is printed: it can contain local paths, which are
        # not useful gameplay diagnostics and must not enter broadcast logs.
        print(json.dumps({"actions": []}, separators=(",", ":")))
        return 2

if __name__ == "__main__":
    raise SystemExit(main())
