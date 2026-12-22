"""OS層: command primitives that turn an intent into bounded pad input.

Pad construction and hand-cursor menu movement (``menu_to`` and the guarded
variant) live here. Functions in this module know *how* to press toward a
visible label; they never decide *which* label the strategy or judgment
layers want.
"""
from __future__ import annotations

import time

from .screen import Screen, month_confirmation_positions
from . import menu_feedback
from ..decision_log import _record
from .readers import _current, _options


FPS = 60
PAD_TAP_FRAMES = 4
PAD_TAP_HOLD_MS = max(16, round(PAD_TAP_FRAMES * 1000 / FPS))
VISIBLE_LIST_BATCH_MAX = 6
VISIBLE_LIST_RELEASE_MS = 35
# The merchant list was calibrated separately in #4274: three 100 ms taps with
# 50 ms releases were reliable, while denser input dropped cursor moves. Keep
# that slower merchant cadence even though the general menu tempo is shorter.
MERCHANT_LIST_BATCH_MAX = 3
MERCHANT_LIST_PAD_FRAMES = 6
MERCHANT_LIST_PAD_HOLD_MS = max(16, round(MERCHANT_LIST_PAD_FRAMES * 1000 / FPS))
MERCHANT_LIST_RELEASE_MS = 50
# 1500 ms: bounded prayer/dance fast-forward. One observation costs about 0.9 s
# on top of the hold, so 800 ms kept A down for less than half of the scene
# (g1754 2026-12-22 15:51-15:52, one press per 1.7 s).
FAST_FORWARD_HOLD_A_FRAMES = 90
# Holding A speeds up an animation (recruit dance 534 -> 304 frames), but a
# worded page only turns on a new press. The recruit scene replayed from a g1754
# save (2026-12-22) with 54/60/75 frames between holds: 1948/2044/2284 frames
# when pages were held 90 frames, 1798/1654/1684 when held 30.
PAGE_TURN_HOLD_A_FRAMES = 30
# One hold started while a summon turn's own animation runs. The adapter ends it
# when the next command cursor blinks (docich.hold_until); an adapter that does
# not know ``until`` holds this long. Eight replayed turns: 634 frames with a
# fixed hold of 180, 525 with 300; held to the next box they took 405.
SUMMON_TURN_HOLD_A_FRAMES = 300
SUMMON_TURN_HOLD_DELAY_MS = 500
SUMMON_TURN_HOLD_TICKS = 5          # observations its 5.5 s would have held
# The game reads the command B as a level, and only while the generals walk: a
# 4-frame tap during the opening fade is lost, and the first clash starts about
# one second later (g1754 2026-12-22 19:05, エダム at 4 HP). Replayed from a
# g1754 save, a tap opened the box only from frame 40 to 88 after the panel
# appeared; a 60-frame hold opened it from every frame tried, and with the box
# already open it closed and opened it again.
BATTLE_OPEN_HOLD_B_FRAMES = 60
BATTLE_TEXT_HOLD_A_FRAMES = 60    # 1000 ms: battle-dialogue fast-forward across observations


def pad(button, frames=PAD_TAP_FRAMES):
    return {'type': 'pad', 'buttons': [button], 'hold_ms': max(16, round(frames * 1000 / FPS))}


def hold_a(frames=FAST_FORWARD_HOLD_A_FRAMES):
    return pad('a', frames)


def hold_battle_open(actions, screen):
    """The same single B as ``actions``, held until the command box can open.

    Only for a readable panel without a card list: there B has no box to close.
    A list drawn over the panel keeps kind ``battle``, and its B closes the list.
    """
    from .screen import _card_picker_rows
    if (screen.battle is not None and not _card_picker_rows(screen)
            and isinstance(actions, list) and len(actions) == 1
            and isinstance(actions[0], dict) and actions[0].get('type') == 'pad'
            and actions[0].get('buttons') == ['b']):
        return [pad('b', BATTLE_OPEN_HOLD_B_FRAMES)]
    return actions


def a_advance_actions(actions):
    """Exactly one bounded A press, regardless of its measured hold duration."""
    return (isinstance(actions, list) and len(actions) == 1
            and isinstance(actions[0], dict) and actions[0].get('type') == 'pad'
            and actions[0].get('buttons') == ['a']
            and type(actions[0].get('hold_ms')) is int and actions[0]['hold_ms'] >= 16)


def menu_to(screen: Screen, label: str, *, exact=True):
    """One press toward ``label`` (menu with a hand cursor); 'here' when on it."""
    cur = _current(screen)
    target = [(x, y, w) for x, y, w in _options(screen)
              if (w == label if exact else w.startswith(label))]
    if not cur or not target:
        return None
    if cur[2] == label or (not exact and cur[2].startswith(label)):
        return 'here'
    tx, ty, _ = min(target, key=lambda t: abs(t[1] - cur[1]) + abs(t[0] - cur[0]))
    if abs(ty - cur[1]) > 2:
        return pad('down' if ty > cur[1] else 'up')
    return pad('right' if tx > cur[0] else 'left')


# Count failed movement within one menu/target episode, independently of cursor
# jitter. The legacy counter survived shop round trips and hotloads forever.
# Re-evaluate that old state once; never migrate an unobserved target arrival.
MENU_NAV_SCHEMA = 2
MENU_NAV_PRESS_LIMIT = 4
MENU_NAV_RETRY_HOLD = 2          # held observations after the cancel B before retrying
# A real cursor step moves a whole menu row (16 px in the measured layouts), so
# anything smaller is detection jitter, not progress toward the target.
MENU_NAV_PROGRESS_PX = 4

_FEEDBACK_MENU_KINDS = frozenset({'month_menu', 'main_menu', 'castle_menu', 'general_list',
                                'yes_no', 'shop_list', 'card_select', 'sortie_confirm',
                                'battle_menu', 'monster_menu', 'egg_battle_menu',
                                'okunote_menu', 'egg_choice_menu', 'name_entry'})


def menu_navigation_reading(screen):
    """Current visible row and readable destinations, for feedback timing only.

    This never creates an input, a target selection, or an arrival receipt.
    Unknown cursors/rows and clipped/fading menus keep normal cadence.
    """
    semantic = menu_feedback.reading(screen)
    if semantic is not None or (screen.kind == 'month_menu' and screen.has('じゅうじキー')):
        return semantic
    if screen.kind not in _FEEDBACK_MENU_KINDS:
        return None
    options = _options(screen)
    cur = _current(screen)
    if screen.hand:
        positions = month_confirmation_positions(screen) if screen.kind == 'month_menu' else []
        if positions:
            options = [(x, y, w) for x, y, w in options if (x, y) in positions]
        if cur is None or not cur[2] or cur not in options:
            return None
        x, y, _ = cur
    else:
        if type(screen.menu_cursor) is not int:
            return None
        rows = [(x, y, w) for x, y, w in options if y == screen.menu_cursor and w]
        if len(rows) != 1:
            return None
        x, y, _ = rows[0]
    directions = []
    for button, sign in (('up', -1), ('down', 1)):
        if any(abs(tx - x) <= 8 and (ty - y) * sign > 2 for tx, ty, word in options if word):
            directions.append(button)
    # menu_to/name_step also move horizontally, one observed press at a
    # time. Reading the next frame sooner never authorizes a confirm.
    for button, sign in (('left', -1), ('right', 1)):
        if any(abs(ty - y) <= 2 and (tx - x) * sign > 2 for tx, ty, word in options if word):
            directions.append(button)
    return {'kind': screen.kind, 'cursor': [x, y], 'directions': directions} if directions else None


def castle_list_batch(screen: Screen, label: str):
    """Tap along a fully visible castle-list path, or keep the caller's one step.

    This never scrolls beyond a visible row, wraps, or confirms a destination.
    Each tap has an explicit released interval so it is a distinct input.
    """
    return _visible_list_batch(screen, label, kind='text', menu='castle_list', x=168)


def general_list_batch(screen: Screen, label: str):
    """Move to a visible sortie general; never scan, scroll or confirm."""
    return _visible_list_batch(screen, label, kind='general_list', menu='castle_roster', x=144)


def roster_list_batch(screen: Screen, label: str):
    """Move to a visible partial-survey target, without skipping survey reads."""
    return _visible_list_batch(screen, label, kind='text', menu='global_roster', x=168)


def merchant_list_batch(screen: Screen, label: str):
    """Move along visible priced rows; the shop flow still owns all purchases."""
    return _visible_list_batch(screen, label, kind='shop_list', menu='merchant_list', x=128,
                               limit=MERCHANT_LIST_BATCH_MAX,
                               pad_frames=MERCHANT_LIST_PAD_FRAMES,
                               release_ms=MERCHANT_LIST_RELEASE_MS)


def fort_list_batch(screen: Screen, label: str):
    return _visible_list_batch(screen, label, kind='text', menu='fort_roster', x=144)


def egg_recovery_list_batch(screen: Screen, label: str):
    return _visible_list_batch(screen, label, kind='text', menu='egg_recovery', x=32,
                               ys=(47, *range(71, 168, 16)))


def starter_list_batch(screen: Screen, label: str, *, limit=VISIBLE_LIST_BATCH_MAX):
    from .starter_view import NAME_LEFT, UPPER_ROW_Y
    return _visible_list_batch(screen, label, kind='starter_list', menu='starter_upper',
                               x=NAME_LEFT, ys=UPPER_ROW_Y, limit=limit)


def _visible_list_batch(screen, label, *, kind, menu, x, ys=tuple(range(39, 152, 16)),
                        limit=VISIBLE_LIST_BATCH_MAX, pad_frames=PAD_TAP_FRAMES,
                        release_ms=VISIBLE_LIST_RELEASE_MS):
    reading = menu_feedback.reading(screen)
    if not reading or reading.get('kind') != kind or reading.get('menu') != menu:
        return None
    if (reading['cursor'][0] != x or reading['cursor'][1] not in ys
            or type(limit) is not int or not 2 <= limit <= VISIBLE_LIST_BATCH_MAX):
        return None
    rows = [(y, word) for rx, y, word in _options(screen)
            if rx == x and y in ys]
    target = [y for y, word in rows if word == label]
    if len(target) != 1:
        return None
    current = ys.index(reading['cursor'][1])
    target_index = ys.index(target[0])
    delta = target_index - current
    distance = abs(delta)
    if distance < 2:
        return None
    sign = 1 if delta > 0 else -1
    # The full path to the requested row must be present, even when the
    # tap cap means this observation only traverses its first part.
    if any(sum(y == ys[current + sign * step] for y, _ in rows) != 1
           for step in range(distance + 1)):
        return None
    button = 'down' if sign > 0 else 'up'
    actions = [pad(button, pad_frames)]
    for _ in range(min(distance, limit) - 1):
        actions.extend([{'type': 'wait', 'ms': release_ms}, pad(button, pad_frames)])
    return actions


def menu_navigation_feedback(state, actions):
    """Reobserve a short move or a bounded card/visible-list batch sooner."""
    reading = state.get('menu_navigation_reading')
    if (not isinstance(reading, dict) or type(state.get('step')) is not int
            or type(reading.get('step')) is not int or reading.get('step') != state['step']
            or (reading.get('kind') not in _FEEDBACK_MENU_KINDS
                and not menu_feedback.valid_context(reading.get('kind'), reading.get('menu')))
            or reading.get('kind') != state.get('screen_kind')
            or not isinstance(actions, list) or not actions):
        return False
    selection_confirmed = False
    if len(actions) >= 3:
        release, confirm = actions[-2:]
        merchant = (reading.get('kind'), reading.get('menu')) == ('shop_list', 'merchant_list')
        confirm_release = (MERCHANT_LIST_RELEASE_MS if merchant else
                           VISIBLE_LIST_RELEASE_MS
                           if (reading.get('kind'), reading.get('menu')) in (
                               ('text', 'castle_list'), ('general_list', 'castle_roster'),
                               ('text', 'global_roster'), ('text', 'fort_roster'),
                               ('text', 'egg_recovery'), ('starter_list', 'starter_upper'))
                           else MENU_NAV_RELEASE_MS)
        confirm_hold = MERCHANT_LIST_PAD_HOLD_MS if merchant else PAD_TAP_HOLD_MS
        if (isinstance(release, dict) and set(release) == {'type', 'ms'}
                and release.get('type') == 'wait' and release.get('ms') == confirm_release
                and isinstance(confirm, dict) and confirm.get('type') == 'pad'
                and confirm.get('buttons') == ['a'] and confirm.get('hold_ms') == confirm_hold):
            selection_confirmed = True
            actions = actions[:-2]  # validate the movement prefix below
    if not 1 <= len(actions) <= MENU_NAV_BATCH_MAX * 2 - 1:
        return False
    directions = reading.get('directions')
    cursor = reading.get('cursor')
    if (not isinstance(directions, list) or not 1 <= len(directions) <= 4
            or any(d not in ('up', 'down', 'left', 'right') for d in directions)
            or not isinstance(cursor, list) or len(cursor) != 2
            or any(type(n) is not int or not 0 <= n < bound for n, bound in zip(cursor, (256, 224)))):
        return False
    quantity = (reading.get('kind'), reading.get('menu')) in (
        ('month_menu', 'soldier_quantity'), ('shop_quantity', 'merchant_quantity'))
    if quantity and (selection_confirmed or len(actions) != 1
                     or cursor not in ([216, 199], [224, 199])):
        return False
    if ((reading.get('kind'), reading.get('menu')) == ('world_map', 'recall_castles')
            and (selection_confirmed or directions != ['down'] or actions != [pad('down')])):
        return False
    released_batch = (len(actions) > 1 and
                      (reading.get('kind'), reading.get('menu')) in
                      (('text', 'castle_list'), ('general_list', 'castle_roster'),
                       ('text', 'global_roster'), ('text', 'fort_roster'),
                       ('text', 'egg_recovery'), ('starter_list', 'starter_upper'),
                       ('shop_list', 'merchant_list')))
    if released_batch:
        if len(actions) % 2 != 1 or not 3 <= len(actions) <= VISIBLE_LIST_BATCH_MAX * 2 - 1:
            return False
        expected_release = (MERCHANT_LIST_RELEASE_MS
                            if (reading.get('kind'), reading.get('menu')) == ('shop_list', 'merchant_list')
                            else VISIBLE_LIST_RELEASE_MS)
        for release in actions[1::2]:
            if (not isinstance(release, dict) or set(release) != {'type', 'ms'}
                    or release.get('type') != 'wait' or type(release.get('ms')) is not int
                    or release['ms'] != expected_release):
                return False
        actions = actions[::2]  # local view only; preserve the complete plan
    nav_batch = (not released_batch and len(actions) > 1
                 and isinstance(actions[1], dict) and actions[1].get('type') == 'wait'
                 and reading.get('kind') in _FEEDBACK_MENU_KINDS)
    if nav_batch:
        # ``_menu_to_batch`` runs: pad,wait,pad,... with MENU_NAV_RELEASE_MS
        # releases and at most MENU_NAV_BATCH_MAX same-direction taps.
        if len(actions) % 2 != 1 or len(actions) > MENU_NAV_BATCH_MAX * 2 - 1:
            return False
        for release in actions[1::2]:
            if (not isinstance(release, dict) or set(release) != {'type', 'ms'}
                    or release.get('type') != 'wait' or type(release.get('ms')) is not int
                    or release['ms'] != MENU_NAV_RELEASE_MS):
                return False
        actions = actions[::2]  # local view only; preserve the complete plan
    if len(actions) > (VISIBLE_LIST_BATCH_MAX if released_batch
                       else MENU_NAV_BATCH_MAX if nav_batch else 4):
        return False
    if ((reading.get('kind'), reading.get('menu')) == ('shop_list', 'merchant_list')
            and len(actions) > MERCHANT_LIST_BATCH_MAX):
        return False
    batch = len(actions) > 1
    # Card batches retain their existing adjacent taps. Visible-list batches have
    # explicit releases. Neither path authorizes a confirmation or a receipt.
    if batch and not (released_batch or nav_batch
                      or (reading.get('kind') == 'card_select'
                          and reading.get('menu') == 'sortie_cards')):
        return False
    direction = None
    horizontal_suffix = False
    for index, action in enumerate(actions):
        if not isinstance(action, dict):
            return False
        buttons, hold = action.get('buttons'), action.get('hold_ms')
        measured_grid_side = (selection_confirmed and reading.get('kind') == 'month_menu'
                              and isinstance(buttons, list) and len(buttons) == 1
                              and buttons[0] in ('left', 'right'))
        if not (action.get('type') == 'pad' and isinstance(buttons, list) and len(buttons) == 1
                and buttons[0] in ('up', 'down', 'left', 'right')
                and (buttons[0] in directions or measured_grid_side)
                and type(hold) is int and 16 <= hold <= 100):
            return False
        if quantity and hold != PAD_TAP_HOLD_MS:
            return False
        if batch:
            vertical = buttons[0] in ('up', 'down')
            month_grid_suffix = (selection_confirmed and reading.get('kind') == 'month_menu'
                                 and buttons[0] in ('left', 'right')
                                 and index == len(actions) - 1)
            if vertical:
                if horizontal_suffix or hold != PAD_TAP_HOLD_MS or (direction is not None and buttons[0] != direction):
                    return False
            elif not (month_grid_suffix and hold == PAD_TAP_HOLD_MS):
                return False
            horizontal_suffix = horizontal_suffix or month_grid_suffix
        direction = direction or buttons[0]
    return True


def status_panel_feedback(state, actions):
    """One early look after the monthly owner opens/closes a read-only status.

    The orchestrator replaces this annotation on every observation. It says
    nothing about delivery, the panel opening, or the general's actual state.
    """
    reading = state.get('status_panel_feedback')
    if (not isinstance(reading, dict) or set(reading) != {'step', 'kind', 'transition'}
            or type(state.get('step')) is not int or type(reading.get('step')) is not int
            or reading['step'] != state['step']
            or reading.get('kind') != 'text' or state.get('screen_kind') != 'text'
            or reading.get('transition') not in ('general_status_open', 'general_status_close')
            or not isinstance(actions, list) or len(actions) != 1
            or not isinstance(actions[0], dict)):
        return False
    action = actions[0]
    button = 'a' if reading['transition'] == 'general_status_open' else 'b'
    return (action.get('type') == 'pad' and action.get('buttons') == [button]
            and type(action.get('hold_ms')) is int and action['hold_ms'] == PAD_TAP_HOLD_MS)


def _menu_distance(screen: Screen, label: str):
    """Manhattan distance from the hand to the row :func:`menu_to` would pick."""
    cur = _current(screen)
    target = [(x, y, w) for x, y, w in _options(screen) if w == label]
    if not cur or not target:
        return None
    tx, ty, _ = min(target, key=lambda t: abs(t[1] - cur[1]) + abs(t[0] - cur[0]))
    return abs(ty - cur[1]) + abs(tx - cur[0])


# A contiguous vertical column of menu rows can be pressed through in one run:
# each released tap reads as a distinct move, so a 2-row target = down,wait,down.
MENU_NAV_BATCH_MAX = 6
MENU_NAV_RELEASE_MS = 40


def _menu_to_batch(screen: Screen, label: str, move, *, exact=True,
                   release_ms=MENU_NAV_RELEASE_MS, pad_frames=PAD_TAP_FRAMES,
                   batch_max=MENU_NAV_BATCH_MAX):
    """Expand a hand-cursor menu's vertical move into a bounded press run.

    A hand-cursor menu can move two ways, so only a pure-vertical path (target
    in the same column) batches; a left/right detour stays a single press so
    the 2D path still re-reads each step. An unreadable/non-contiguous column
    returns ``move`` unchanged.
    """
    buttons = move.get('buttons') if isinstance(move, dict) else None
    direction = buttons[0] if isinstance(buttons, list) and buttons else None
    if direction not in ('up', 'down'):
        return move
    cur = _current(screen)
    if not cur:
        return move
    target = [(x, y, w) for x, y, w in _options(screen)
              if (w == label if exact else w.startswith(label))]
    if not target:
        return move
    tx, ty, _ = min(target, key=lambda t: abs(t[1] - cur[1]) + abs(t[0] - cur[0]))
    if abs(tx - cur[0]) > 4:
        return move
    rows = sorted({y for x, y, w in _options(screen) if abs(x - tx) <= 4})
    if cur[1] not in rows or ty not in rows:
        return move
    dist = rows.index(ty) - rows.index(cur[1])
    count = dist if direction == 'down' else -dist
    if count <= 1:
        return move
    count = min(count, batch_max)
    actions = [move]
    for _ in range(count - 1):
        actions.extend([{'type': 'wait', 'ms': release_ms}, pad(direction, pad_frames)])
    return actions


def _vertical_menu_path(screen: Screen, label: str, *, exact=True):
    """Strict same-column path for a confirm batch, or None.

    Every row on the path must be visible in a regular 16 px column.  The
    current row must itself be readable; a fallback cursor cell never starts a
    confirm batch.
    """
    cur = _current(screen)
    if not cur or not cur[2]:
        return None
    target = [(x, y, w) for x, y, w in _options(screen)
              if (w == label if exact else w.startswith(label))]
    if len(target) != 1:
        return None
    tx, ty, _ = target[0]
    if abs(tx - cur[0]) > 4:
        return None
    rows = sorted({y for x, y, w in _options(screen) if abs(x - tx) <= 4 and w})
    if cur[1] not in rows or ty not in rows:
        return None
    low, high = sorted((cur[1], ty))
    path_rows = [y for y in rows if low <= y <= high]
    if path_rows != list(range(low, high + 1, 16)):
        return None
    distance = rows.index(ty) - rows.index(cur[1])
    if not distance:
        return None
    return ('down' if distance > 0 else 'up'), abs(distance)


def menu_confirm_batch(screen: Screen, label: str, move, mem, *, exact=True,
                       release_ms=MENU_NAV_RELEASE_MS, pad_frames=PAD_TAP_FRAMES,
                       batch_max=MENU_NAV_BATCH_MAX):
    """Append A to a complete strict vertical menu move.

    Returns None unless ``move`` is exactly the directional run needed to reach
    the visible target.  In particular a capped long walk, horizontal detour,
    cancel, malformed wait, or incomplete movement never receives a confirm.
    """
    path = _vertical_menu_path(screen, label, exact=exact)
    if path is None:
        return None
    direction, needed = path
    if isinstance(move, dict):
        actions = [move]
    elif isinstance(move, list):
        actions = list(move)
    else:
        return None
    if not actions or len(actions) % 2 != 1 or (len(actions) + 1) // 2 != needed:
        return None
    if needed > batch_max:
        return None
    presses = actions[::2]
    releases = actions[1::2]
    pad_hold_ms = max(16, round(pad_frames * 1000 / FPS))
    for action in presses:
        buttons = action.get('buttons') if isinstance(action, dict) else None
        if (not isinstance(action, dict) or action.get('type') != 'pad'
                or buttons != [direction] or action.get('hold_ms') != pad_hold_ms):
            return None
    for release in releases:
        if (not isinstance(release, dict) or set(release) != {'type', 'ms'}
                or release.get('type') != 'wait'
                or release.get('ms') != release_ms):
            return None
    return [*actions, {'type': 'wait', 'ms': release_ms}, pad('a', pad_frames)]


def menu_move(screen: Screen, label: str, *, exact=True):
    """``menu_to`` with vertical multi-row batching.

    Returns 'here'/None unchanged; a single-press dict becomes the
    ``_menu_to_batch`` plan (a dict when batching does not apply, otherwise a
    list of pad/wait actions).  Use ``move_actions`` to normalize the result
    into an action list.
    """
    move = menu_to(screen, label, exact=exact)
    if isinstance(move, dict):
        return _menu_to_batch(screen, label, move, exact=exact)
    return move


def move_actions(move):
    """Normalize a ``menu_move``/``_menu_to_batch`` result into an action list."""
    return move if isinstance(move, list) else [move]


_COMPUTE_MENU_MOVE = object()


def menu_confirm_actions(screen: Screen, label: str, mem, *, exact=True, move=_COMPUTE_MENU_MOVE,
                         release_ms=MENU_NAV_RELEASE_MS, pad_frames=PAD_TAP_FRAMES,
                         batch_max=MENU_NAV_BATCH_MAX):
    """Movement actions toward ``label``, with A attached only on a strict path.

    ``move`` may be the caller's freshly computed ``menu_to`` result; a single
    vertical press is expanded through the same batching rules before the
    strict confirm check.  Any unreadable coordinate, horizontal detour,
    incomplete/capped path, or irregular spacing falls back to the ordinary
    movement plan, so the next observation still owns the confirm.
    """
    if move is _COMPUTE_MENU_MOVE:
        move = menu_to(screen, label, exact=exact)
    if isinstance(move, dict):
        path = _vertical_menu_path(screen, label, exact=exact)
        if path is not None:
            move = _menu_to_batch(screen, label, move, exact=exact,
                                  release_ms=release_ms, pad_frames=pad_frames,
                                  batch_max=batch_max)
    if move == 'here':
        return [pad('a', pad_frames)]
    if move is None:
        return None
    return (menu_confirm_batch(screen, label, move, mem, exact=exact, release_ms=release_ms,
                               pad_frames=pad_frames, batch_max=batch_max)
            or move_actions(move))


def guarded_menu_to(screen: Screen, mem, label: str, *, key: str, limit=MENU_NAV_PRESS_LIMIT):
    """Move toward an observed label; cancel once after bounded non-progress.

    A may confirm a purchase or an unwanted answer, so recovery never emits
    it. Only the caller's explicit ``'here'`` branch may confirm the target.
    """
    move = menu_to(screen, label)
    if not isinstance(move, dict):
        mem.pop(key, None)
        return move
    buttons = move.get('buttons')
    direction = buttons[0] if isinstance(buttons, list) and buttons else None
    state = mem.get(key)
    distance = _menu_distance(screen, label)
    context = [screen.kind, label, mem.get('chapter'), mem.get('month'),
               bool(month_confirmation_positions(screen))]
    same = (isinstance(state, dict) and state.get('schema') == MENU_NAV_SCHEMA
            and state.get('context') == context and state.get('direction') == direction
            and direction is not None)
    cancel_sent = False
    if not same:
        presses = 0
    else:
        before = state.get('distance')
        progressed = (isinstance(distance, int) and isinstance(before, int)
                      and distance + MENU_NAV_PROGRESS_PX <= before)
        previous = state.get('presses')
        previous = previous if type(previous) is int and previous >= 0 else 0
        presses = 0 if progressed else min(previous + 1, limit + 1)
        cancel_sent = not progressed and state.get('cancel_sent') is True
    held = int(state.get('held') or 0) if same and cancel_sent else 0
    state = mem[key] = {'schema': MENU_NAV_SCHEMA, 'context': context,
                        'direction': direction, 'distance': distance,
                        'presses': presses, 'cancel_sent': cancel_sent, 'held': held}
    if presses < limit:
        return _menu_to_batch(screen, label, move)
    if not cancel_sent:
        state['cancel_sent'] = True
        _record(mem, 'menu_nav_stuck', screen=screen.kind, choice=label,
                observed_metric={'presses': presses, 'direction': direction,
                                 'route': key},
                reason='目標行へ近づかないため確定せずBで戻り、前面を再観測する')
        return [pad('b')]
    # 2026-10-11 1-11 and 2-1: right after the month menu appeared, the moves
    # and the cancel B were ignored and this hold lasted until the bot's 150 s
    # no-input fallback, whose fresh navigation then worked. Retry the same
    # bounded move/cancel episode after a short wait instead (never A).
    state['held'] = held + 1
    if state['held'] < MENU_NAV_RETRY_HOLD:
        return []
    mem[key] = {'schema': MENU_NAV_SCHEMA, 'context': context, 'direction': direction,
                'distance': distance, 'presses': 0, 'cancel_sent': False, 'held': 0}
    _record(mem, 'menu_nav_retry', screen=screen.kind, choice=label,
            observed_metric={'held': state['held'], 'direction': direction, 'route': key},
            reason='Bで戻った後も目標行へ近づかないため、短い待機の後に移動をやり直す')
    return _menu_to_batch(screen, label, move)


# ---------------------------------------------------------------- name entry
# ひらがな page of the name grid (measured). The hand can hide the glyph it
# passes over, so the fixed layout supplies target cells OCR cannot see.
KANA_GRID = ('あいうえおらりるれろ', 'かきくけこわをん  ', 'さしすせそっゃゅょ ',
             'たちつてとがぎぐげご', 'なにぬねのざじずぜぞ', 'はひふへほだぢづでど',
             'まみむめもばびぶべぼ', 'やゆよ  ぱぴぷぺぽ')


def kana_cell(ch):
    for r, row in enumerate(KANA_GRID):
        c = row.find(ch)
        if c >= 0:
            return (80 + 16 * c if c < 5 else 168 + 16 * (c - 5)), 87 + 16 * r
    return None


def _human_menu_open(cur, owner, mem=None):
    pre_b = None
    if isinstance(cur, dict):
        raw_b = cur.pop('opening_menu_b_issued_at', None)
        pre_tick = cur.pop('opening_menu_b_tick', None)
        cur_tick = mem.get('tick') if isinstance(mem, dict) else None
        if (type(raw_b) in (int, float)
                and 0.0 <= time.monotonic() - float(raw_b) <= 5.0
                and (pre_tick is None or cur_tick is None or pre_tick == cur_tick)):
            pre_b = float(raw_b)
    if (not cur.get('egg_battle')
            and all(type(cur.get(k)) is int and cur[k] > 0 for k in ('ally_hp', 'enemy_hp'))):
        cur['command_open_pending'] = {'owner': owner, 'waits': 0,
                                       'issued_at': pre_b if pre_b is not None else time.monotonic(),
                                       'ally_hp': cur.get('ally_hp'), 'enemy_hp': cur.get('enemy_hp')}
        if mem is not None:
            _record(mem, 'battle_command_open_requested',
                    ally=cur.get('ally'), enemy=cur.get('enemy'),
                    observed_metric={'owner': owner,
                                     **({'reused_opening_b': True} if pre_b is not None else {})},
                    reason=('開幕1フレーム目で先行送信済みのBを引き継ぎ、二重送信せずメニュー表示を待つ'
                            if pre_b is not None else
                            '通常戦闘の救済メニューを開くBを計画。送信・表示成功は未確認'))
        if pre_b is not None:
            return []
    return [pad('b')]


def _battle_menu_to(screen, label):
    if screen.hand:
        return menu_to(screen, label)
    target = [y for x, y, word in _options(screen) if word == label]
    if not target:
        # Self-review (#5919): a substring match would also accept もうこうげき
        # for こうげき. Require the compact row text to start with the label.
        compact = label.replace(' ', '')
        target = [line.y for line in screen.lines
                  if compact and line.text.replace(' ', '').startswith(compact)]
    if not target:
        compact = label.replace(' ', '')
        target = [line.y for line in (getattr(screen, 'grey_menu_rows', None) or ())
                  if compact and line.text.replace(' ', '').startswith(compact)]
    if screen.menu_cursor is None or not target:
        return None
    y = min(target, key=lambda y: abs(y - screen.menu_cursor))
    if y == screen.menu_cursor:
        return 'here'
    return pad('down' if y > screen.menu_cursor else 'up')
