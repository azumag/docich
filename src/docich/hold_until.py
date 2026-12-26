"""Hold a button until the screen only shows a blinking cursor.

Measured on five replayed summon turns (Hanjuku, 2026-12-22): a command box
waiting for input is a still picture except for its cursor, which toggles every
30 frames inside 23x16 pixels. The pauses inside an animation (up to 114
frames) have no such blink. A held button never confirms the box, so the hold
may end up to a second after it opened.
"""
from __future__ import annotations

import time

LOOK_AFTER_S = 3.0        # the shortest measured turn took about 4.5 s
LOOK_EVERY_S = 0.05       # plus about 0.3 s for the capture itself
MAX_HOLD_S = 9.0          # other users of the input gate wait INPUT_WAIT_S
LOOK_TIMEOUT_S = 2.0      # a stuck capture must not keep the button down
INPUT_WAIT_S = 15.0       # longer than the longest hold plus one stuck capture
LOOKS = 4
CURSOR_WIDTH, CURSOR_HEIGHT = 32, 24
TOLERANCE = 24
# A battle command box with more rows than it shows also blinks a scroll arrow
# below (or above) the cursor. The two marks toggle out of step, 48 pixels apart,
# so neither the size nor the "same box every time" rule above fits them: of 164
# egg-battle turns of g1841 held to the 9 s bound, 107 ended on an open box.
MENU_SIZE = (256, 224)
MENU_LOOKS = 3
MENU_MARKS = (144, 164, 176, 218)     # left, top, right, bottom of cursor and arrows
MENU_PANEL, MENU_INSIDE = (238, 238, 238), (16, 72, 57)
MENU_POINTS = ((60, 170, MENU_PANEL), (100, 190, MENU_PANEL),
               (180, 172, MENU_INSIDE), (238, 190, MENU_INSIDE))

# The box is drawn whole in one frame, cursor included, and then only blinks: in
# 13 turns recorded live (g1874 2026-12-26 13:11) it stood open for 1.8-2.8 s, of
# which about a second went into watching the cursor toggle. The first look that
# shows box and cursor is enough. The area is inside the box's frame and left of its
# words; 56 boxes on file have 36 or more coloured pixels there, a narration box that
# passes the four points has none.
CURSOR_AREA = (151, 165, 176, 211)
CURSOR_PIXELS = 20



def _changed_box(a, b, width):
    """The bounding (width, height, left, top) of the differing pixels, or None."""
    if a == b:
        return None
    left, right, top, bottom = width, -1, None, 0
    stride = width * 3
    for y in range(0, len(a) // stride):
        row, other = a[y * stride:(y + 1) * stride], b[y * stride:(y + 1) * stride]
        if row == other:
            continue
        xs = [i // 3 for i in range(stride) if abs(row[i] - other[i]) > TOLERANCE]
        if xs:
            left, right = min(left, xs[0]), max(right, xs[-1])
            top, bottom = y if top is None else top, y
    return None if top is None else (right - left + 1, bottom - top + 1, left, top)


def cursor_blinks(frames, width):
    """Whether the last looks differ only by one small toggling cursor."""
    frames = frames[-LOOKS:]
    if len(frames) < LOOKS:
        return False
    boxes = [_changed_box(frames[0], other, width) for other in frames[1:]]
    seen = [box for box in boxes if box is not None]
    return (bool(seen) and len(set(seen)) == 1
            and seen[0][0] <= CURSOR_WIDTH and seen[0][1] <= CURSOR_HEIGHT)


def _command_box_open(rgb, width):
    """Whether the HP panels and the battle command box beside them are drawn."""
    if (width, len(rgb)) != (MENU_SIZE[0], MENU_SIZE[0] * MENU_SIZE[1] * 3):
        return False
    return all(abs(rgb[(y * width + x) * 3 + channel] - value) <= TOLERANCE
               for x, y, colour in MENU_POINTS for channel, value in enumerate(colour))


def command_box_ready(rgb, width):
    """Whether one look shows the battle command box with its cursor."""
    if not _command_box_open(rgb, width):
        return False
    left, top, right, bottom = CURSOR_AREA
    coloured = 0
    for y in range(top, bottom):
        for i in range((y * width + left) * 3, (y * width + right) * 3, 3):
            pixel = rgb[i:i + 3]
            coloured += (max(pixel) - min(pixel) > 60
                         and any(abs(a - b) > TOLERANCE for a, b in zip(pixel, MENU_INSIDE)))
    return coloured >= CURSOR_PIXELS


def command_marks_blink(frames, width):
    """Whether an open command box changes only in its cursor/arrow column."""
    frames = frames[-MENU_LOOKS:]
    if len(frames) < MENU_LOOKS or not all(_command_box_open(frame, width) for frame in frames):
        return False
    boxes = [box for box in (_changed_box(frames[0], other, width) for other in frames[1:])
             if box is not None]
    left, top, right, bottom = MENU_MARKS
    return bool(boxes) and all(x >= left and y >= top and x + w <= right and y + h <= bottom
                               for w, h, x, y in boxes)


def hold_until_command(xkit, keys, look, fallback_ms, *, clock=time.monotonic, sleep=time.sleep):
    """Hold ``keys`` until the command cursor blinks; return the held ms.

    ``look()`` returns ``(rgb bytes, width)``. A failed look ends the watching
    and leaves the ordinary fixed hold. The keys are always released.
    """
    start = clock()
    try:
        xkit.keydown(keys)
        sleep(LOOK_AFTER_S)
        frames = []
        while clock() - start < MAX_HOLD_S:
            try:
                rgb, width = look()
            except Exception:
                sleep(max(0.0, fallback_ms / 1000 - (clock() - start)))
                break
            frames = [*frames[1 - LOOKS:], bytes(rgb)]
            if (command_box_ready(frames[-1], width) or cursor_blinks(frames, width)
                    or command_marks_blink(frames, width)):
                break
            sleep(LOOK_EVERY_S)
    finally:
        xkit.keyup(list(reversed(keys)))
    return int((clock() - start) * 1000)
