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
LOOK_EVERY_S = 0.1        # plus about 0.3 s for the capture itself
MAX_HOLD_S = 9.0          # other users of the input gate wait INPUT_WAIT_S
LOOK_TIMEOUT_S = 2.0      # a stuck capture must not keep the button down
INPUT_WAIT_S = 15.0       # longer than the longest hold plus one stuck capture
LOOKS = 4
CURSOR_WIDTH, CURSOR_HEIGHT = 32, 24
TOLERANCE = 24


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
            if cursor_blinks(frames, width):
                break
            sleep(LOOK_EVERY_S)
    finally:
        xkit.keyup(list(reversed(keys)))
    return int((clock() - start) * 1000)
