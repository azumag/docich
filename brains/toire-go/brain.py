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
* stage 2 needs a short upward move before jump-locking;
* the red 500cm HUD warning is the trigger to stop jumping and dash toward
  the stage-2 toilet.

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

PULSE_HOLD_MS = 30
PULSE_GAP_MS = 20
DASH_PULSES = 20
RECOVERY_PULSES = 4
STAGE2_DASH_PULSES = 12
STAGE2_RECOVERY_PULSES = 3
STAGE2_ALIGN_HOLD_MS = 60
VERTICAL_HOLD_MS = 280
ENTER_PERIOD_S = 2.5
STALE_AFTER_S = 15.0
STAGE2_CYAN_MIN = 1500
RED_HUD_MIN = 8
STAGE1_TOILET_MIN = 500
STATE_SCHEMA = 1
# The stock Emscripten/HSP shell reserves a small fixed amount of vertical
# space above the bordered canvas even after the loading spinner is hidden.
# On the production 960x540 app window the canvas content begins 30 CSS pixels
# below the outer browser window top.  The browser adapter can only publish
# window geometry, so this game-specific probe calibration accounts for that
# fixed shell layout here rather than complicating the generic adapter.
HSP_SHELL_TOP_PX = 30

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

def _read_ffmpeg_rgb_image(path: str) -> tuple[int, int, bytes]:
    """Decode a local screenshot through the ffmpeg binary the adapter already requires.

    Pillow is the fast path where the optional screen tooling is installed, but
    the game agent must not silently lose stage detection on a minimal
    production Python install.  ffmpeg writes a simple binary PPM stream; only
    that fixed shape is accepted and malformed output fails closed to neutral
    probes rather than guessed gameplay input.
    """
    result = subprocess.run(
        [
            "ffmpeg", "-loglevel", "error", "-i", path,
            "-frames:v", "1", "-f", "image2pipe", "-c:v", "ppm", "-",
        ],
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


def _read_rgb_image(path: str) -> tuple[int, int, bytes]:
    try:
        from PIL import Image

        with Image.open(path) as image:
            rgb = image.convert("RGB")
            return rgb.width, rgb.height, rgb.tobytes()
    except ImportError:
        return _read_ffmpeg_rgb_image(path)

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
            return x, y + HSP_SHELL_TOP_PX, window_width, max(0, window_height - HSP_SHELL_TOP_PX)
    return 0, HSP_SHELL_TOP_PX, width, max(0, height - HSP_SHELL_TOP_PX)

def screenshot_features(path: str | None, meta: dict | None = None) -> dict:
    """Return bounded stage probes, or neutral values when unavailable."""
    if not path:
        return {"stage2_cyan": 0, "red_hud": 0, "stage1_toilet": 0}
    try:
        width, height, data = _read_rgb_image(path)
        # The game canvas is 640x410 and centered horizontally in the
        # browser viewport.  Probe broad fixed bands rather than text or
        # sprite templates so minor browser scaling differences do not
        # disable the safety-critical stage distinction.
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
            24,
        )
        red = _count_near_rgb(
            data,
            width,
            height,
            (canvas_left, min(canvas_bottom, canvas_top + 370), canvas_right, canvas_bottom),
            (255, 0, 0),
            36,
        )
        # Stage 1's toilet is mostly exact RGB(192,192,192); no other large
        # gameplay sprite uses that flat gray.  It sits lower on the screen.
        stage1_toilet = _count_near_rgb(
            data,
            width,
            height,
            (canvas_left, canvas_top + 145, canvas_right, min(canvas_bottom, canvas_top + 320)),
            (192, 192, 192),
            8,
        )
        return {
            "stage2_cyan": cyan,
            "red_hud": red,
            "stage1_toilet": stage1_toilet,
        }
    except Exception:
        return {"stage2_cyan": 0, "red_hud": 0, "stage1_toilet": 0}

def enter_action(state: dict, now: float) -> dict | None:
    last_enter = state.get("last_enter")
    if type(last_enter) not in (int, float) or now - float(last_enter) >= ENTER_PERIOD_S:
        state["last_enter"] = now
        return {"type": "key", "keys": [ENTER], "hold_ms": 40}
    return None

def jump_run_actions(stage2: bool = False) -> list[dict]:
    # HSP's stick bit for Space is edge-triggered for starting a jump.  One
    # long keypress therefore does not chain jumps, while independent browser
    # key actions lose too much time to process startup.  tap_seq keeps the
    # precise press/release grid in one xdotool process.  Shift is present only
    # in the first group.  The pulse grid itself keeps Shift down about half
    # of the input sequence; observe/brain overhead lowers the effective duty
    # cycle toward 35%.  That is stamina-positive while averaging roughly
    # 1.7x distance speed, leaving enough margin inside the bladder timer.
    # The short 50ms press grid also bounds the vulnerable grounded gap after
    # each 72-frame jump arc far better than a slower pulse train.  Stage 2
    # uses a shorter burst: its toilet starts moving as soon as the finish
    # warning appears, so the brain must regain control before the next jump
    # can carry the player through the collision.
    dash_count = STAGE2_DASH_PULSES if stage2 else DASH_PULSES
    recovery_count = STAGE2_RECOVERY_PULSES if stage2 else RECOVERY_PULSES
    base_keys = [RIGHT, SPACE]
    dash_keys = [RIGHT, SPACE, SHIFT]
    return [
        {
            "type": "tap_seq",
            "keys": dash_keys,
            "hold_ms": PULSE_HOLD_MS,
            "gap_ms": PULSE_GAP_MS,
            "count": dash_count,
        },
        {
            "type": "tap_seq",
            "keys": base_keys,
            "hold_ms": PULSE_HOLD_MS,
            "gap_ms": PULSE_GAP_MS,
            "count": recovery_count,
        },
    ]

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
    # therefore treated as a new run; otherwise a stale stage-2 flag could
    # skip the mandatory lane adjustment in the new game.
    last_seen = state.get("last_seen")
    if type(last_seen) in (int, float) and now - float(last_seen) > STALE_AFTER_S:
        state = {}
    state["schema"] = STATE_SCHEMA
    state["last_seen"] = now

    probes = screenshot_features(obs.get("screenshot"), obs.get("meta"))
    stage2 = probes["stage2_cyan"] >= STAGE2_CYAN_MIN
    red_hud = probes["red_hud"] >= RED_HUD_MIN
    # Do not use the dark entrance sprite as an OR trigger here: black-clad
    # actors share nearly the same color and produced large false-positive
    # counts in live captures.  The red HUD is a fixed gameplay signal and is
    # present well before the moving stage-2 toilet appears.
    stage2_finish = stage2 and red_hud

    gameplay_actions: list[dict] = []

    if stage2:
        if type(state.get("stage2_since")) not in (int, float):
            state["stage2_since"] = now
            state["stage2_up_pulses"] = 0

        up_pulses = state.get("stage2_up_pulses")
        if type(up_pulses) is not int:
            up_pulses = 0
        if up_pulses < 2:
            # Two short upward holds move the starting lane (y=60) into the
            # toilet's collision band (around y=24, clamped at y=20).  They do
            # not include Space: starting a jump first would make vertical
            # input inert.  The second hold is deliberate input-loss redundancy.
            gameplay_actions.append({
                "type": "key",
                "keys": [RIGHT, UP, SHIFT],
                "hold_ms": VERTICAL_HOLD_MS,
            })
            state["stage2_up_pulses"] = up_pulses + 1
        elif stage2_finish:
            # When the red 500cm warning appears, jumping must stop at once:
            # it also suppresses the toilet collision, and the current jump
            # arc cannot be cancelled.  The finish sprint holds Shift for
            # nearly the whole observation cycle.
            gameplay_actions.append({
                "type": "key",
                "keys": [RIGHT, UP, SHIFT],
                "hold_ms": 480,
            })
        else:
            # Vertical input is ignored for the whole jump arc, and a pulse
            # containing both Up and Space is normally consumed as a jump
            # before the lane move is applied.  Keep a short no-Space upward
            # edge before every stage-2 burst as well: software rendering can
            # run far below 60fps, so the two startup holds alone may cover
            # only a few game frames and leave the runner below the toilet.
            gameplay_actions.append({
                "type": "key",
                "keys": [RIGHT, UP, SHIFT],
                "hold_ms": STAGE2_ALIGN_HOLD_MS,
            })
            gameplay_actions.extend(jump_run_actions(stage2=True))
    else:
        # In stage 1 the distance is clamped at 500cm for the whole toilet
        # phase, so the red HUD is itself the earliest stable finish signal.
        # The gray toilet sprite is a secondary confirmation; relying only on
        # the sprite can leave the runner jump-locked through the first lethal
        # boss frames because jump invulnerability also suppresses the toilet
        # collision needed to finish.
        if red_hud or probes["stage1_toilet"] >= STAGE1_TOILET_MIN:
            align_pulses = state.get("stage1_align_pulses")
            if type(align_pulses) is not int:
                align_pulses = 0
            # At the x=280 cap the starting lane is just outside the toilet
            # circle.  Two short left pulses move inward; horizontal input
            # works even during the finishing jump arc.  Down input is then
            # kept bounded only by the finish signal itself.  Vertical input
            # is ignored while airborne, so a fixed three-pulse budget could
            # expire entirely inside one 1.2s jump arc and leave the runner
            # stuck forever.  Once grounded, continued Down passes through
            # the toilet's collision band before reaching the bottom clamp.
            keys = [LEFT, DOWN] if align_pulses < 2 else [DOWN]
            gameplay_actions.append({
                "type": "key",
                "keys": keys,
                "hold_ms": 100,
            })
            state["stage1_align_pulses"] = align_pulses + 1
        else:
            # Title, intro, clear, game-over and normal stage-1 play all use
            # the same safe movement script.  Enter is a separate non-repeated
            # action below; embedding it in tap_seq would press it dozens of
            # times and skip whole screens unintentionally.
            gameplay_actions.extend(jump_run_actions())
            state.pop("stage1_align_pulses", None)
        state.pop("stage2_since", None)
        state.pop("stage2_up_pulses", None)

    actions = list(gameplay_actions)
    enter = enter_action(state, now)
    if enter is not None:
        actions.append(enter)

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
