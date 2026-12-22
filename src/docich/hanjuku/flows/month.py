"""手順層: the monthly castle menu and its sub-transactions.

Walks the month menu, starts purchases, recruits and chikujou according to
the economy plan, and verifies each transaction against the visible receipt.
"""
from __future__ import annotations
from ..state.session_phases import ArmyCheckStage, MonthSubStage
from ..state.regions import flow as _flow, world as _world
from ..strategy.orders import _hero_station, active_sortie_launch_priority

import re
import unicodedata

from ..os_layer.screen import Screen
from ..os_layer.font import UNKNOWN
from ... import hanjuku_chart as chart
from ...hanjuku_egg_stock import observed_uses
from ..decision_log import _record
from .egg_recovery import MONTH_SUB_EXIT_KINDS, _egg_recovery_step, _individual_egg_selected
from .shop import quantity_step
from ..judgment.battle import _egg_quantities_unknown, _own_egg_empty
from ..state import egg_memory
from ..os_layer.commands import (FAST_FORWARD_HOLD_A_FRAMES, PAGE_TURN_HOLD_A_FRAMES,
                                MENU_NAV_BATCH_MAX,
                                MENU_NAV_PRESS_LIMIT, MENU_NAV_RELEASE_MS,
                                guarded_menu_to, hold_a, menu_confirm_actions,
                                menu_confirm_batch, menu_to, pad, PAD_TAP_HOLD_MS)
from ..os_layer.readers import (RECRUIT_GOODBYE, RECRUIT_INTRO, STATUS_NAMES, _current,
                                _is_duel_confirmation_screen, _month_dialog_body,
                                _month_dialog_unread, _month_menu_quiet, _options, egg_recovery_foreground,
                                month_menu_ready)
from ..os_layer.world import NAME, _owned
from ..strategy import goals
from ..strategy.bargains import (HOLD_CAP, RICH_MERCHANT_GOLD,
                                 chikujou_blocks_merchant, held, plan_bargains)
from ..strategy.economy import (EGG_RECOVER_COST, EGG_RITUAL_LIMIT, MONTH_SUB_ABANDON_BACKS,
                                   MONTH_SUB_ABORT_B_LIMIT, MONTH_SUB_LIMIT,
                                MONTH_SUB_MENU_WAIT, RECRUIT_CANDIDATE_LIMIT, RECRUIT_COST, RECRUIT_HIRE_CASH, RECRUIT_MINIMUM_GOLD,
                                low_army_threshold, soldier_enough,
                                WAGE_SPEND_HOLD, _affordable_repair_reserve, _army_count_increment, _batch_active, _chikujou_affordable, _chikujou_candidates, _chikujou_reserve,
                                _collapsed_army, _collapsed_refill_budget,
                                _defer_recruit_cash, _defer_recruit_for_egg, _depleted_eggs, _egg_before_soldiers,
                                _egg_estimate, _egg_measured_cost, _egg_recovery_targets,
                                _house_repair_reserve, _limit_soldier_refill, _merchant_alarm_spendable, _merchant_spendable, _soldier_spendable, _soldier_target,
                                _low_army_planned, _low_army_refill, _month_held_reserve, _month_key, _plan,
                                _prepare_recruit_egg_check,
                                _prioritise_recruit, _recruit_cash_floor, _recruit_dialog_cash_ready,
                                _recruit_egg_ready, _recruit_fee_observed, _recruit_spare_after_necessities, _recruit_units,
                                _refresh_egg_priority, _release_egg_reserve, _soldier_count_current, _soldier_count_scope,
                                _soldiers_enough, _spare_recruit_cash, _stop_uneconomic_recruit, _stop_unneeded_recruit,
                                low_army_first, refill_outcome)


MONTH_TEXT_ADVANCE_LIMIT = 6    # A presses per unread message over the month menu
# Selection batching skips the fresh observation between movement and A.  In
# the month menu it is limited to rows whose first A cannot itself dismiss a
# general, start a purchase, or open a payment editor; transaction rows keep
# the old confirm-on-fresh-frame ordering in both corners.
MONTH_SELECTION_BATCH_LABELS = frozenset({'しょうにん', 'も〜おしまい!'})
# An unread recruitment-payment confirmation stays fail-closed, but not forever:
# after this many observations the bounded transaction aborts instead of owning
# the monthly scene while the no-input fallback presses around it (#5681).
MONTH_SUB_UNREAD_CONFIRM_HOLD = 6


RECRUIT_READ_DELAY = 16        # ticks after a join before the home roster is read


def _schedule_recruit_roster_read(mem):
    """Schedule the hero castle's roster receipt without delaying a probe.

    Recruits join the hero's castle (owner 2026-11-18), which is the home
    castle only until he moves: reading the home list then left every recruit
    uncounted, so none of them was ever moved forward or sent out.
    """
    due = mem.setdefault('roster_read_due', {})
    castle = _hero_station(mem, _owned(mem))
    new_due = int(mem.get('tick') or 0) + RECRUIT_READ_DELAY
    existing_due = due.get(castle)
    # A recruitment receipt must not postpone a castle capture, return,
    # or reinforcement roster probe already scheduled for this castle.
    due[castle] = min(existing_due, new_due) if type(existing_due) is int else new_due


def army_count_owned(mem):
    from ..os_layer.roster import run_identity
    identity = run_identity(mem.get('_run_identity'))
    state = _flow(mem).get('army_count_check')
    shop = mem.get('shop') or {}
    return (identity is not None and isinstance(state, dict) and not _flow(mem).get('month_sub')
            and type(mem.get('chapter')) is int and 1 <= mem['chapter'] <= 12
            and isinstance(mem.get('month'), str)
            and re.fullmatch(r'[1-9][0-9]*-(?:[1-9]|1[0-2])', mem['month']) is not None
            and state.get('scope') == [identity, mem.get('chapter'), mem.get('month')]
            and (state.get('stage') not in (ArmyCheckStage.MEASURED, ArmyCheckStage.UNVERIFIED)
                 or (state.get('stage') == ArmyCheckStage.MEASURED and state.get('refill_requested') is True
                     and not shop.get('soldier_receipt') and not shop.get('soldiers_done'))))


def army_count_pending_step(screen, mem):
    """Unrecognized frames in this free check must never borrow a paid A."""
    if not army_count_owned(mem) or screen.kind == 'month_menu':
        return None
    state = _flow(mem)['army_count_check']
    if screen.kind not in ('text', 'unknown'):
        state.update(stage=ArmyCheckStage.UNVERIFIED, result='unverified')
        if isinstance(mem.get('shop'), dict) and not mem['shop'].get('soldier_receipt'):
            refill_outcome(mem, mem['shop'], 'cancelled', screen=screen.kind,
                           reason='兵数確認・補充の途中で別の画面に移ったため当月の補充を中止。購入はしていない')
            mem['shop']['soldiers_done'] = True
        return None  # a recognized battle/event keeps its own input owner
    if state.get('stage') != ArmyCheckStage.CLOSING:
        if _army_count_increment(state, 'unread_frames', 4) < 4:
            return []
        state.update(stage=ArmyCheckStage.CLOSING, result='unverified')
    if (state.get('result') == 'unverified' and isinstance(mem.get('shop'), dict)
            and not mem['shop'].get('soldier_receipt')):
        refill_outcome(mem, mem['shop'], 'unverified', screen=screen.kind,
                       reason='兵数確認・補充の画面を有限回読めないため当月の補充を中止。購入はしていない')
        mem['shop']['soldiers_done'] = True
    if _army_count_increment(state, 'exit_presses', 4) <= 3:
        return [pad('b')]
    if screen.kind == 'text':
        return _month_text_advance(screen, mem, 'へいしほじゅう') or []
    return []


def _month_army_count_check(screen, mem, shop):
    """Read the stock even when the purchase plan is zero; never pay here."""
    scope = _soldier_count_scope(mem, screen.header)
    if scope is None or _flow(mem).get('month_sub') or (shop or {}).get('soldier_receipt'):
        return None
    intro = (screen.selected == 'へいしほじゅう' and re.fullmatch(
        r'げんざいわがぐんのへいしすうは[0-9０-９]+めいですがなんめいほじゅうされますかな\?',
        _month_dialog_body(screen)) is not None)
    known = _soldier_count_current(mem, screen.header)
    state = _flow(mem).get('army_count_check')
    if not isinstance(state, dict) or state.get('scope') != scope:
        if known and not intro:
            return None
        state = _flow(mem)['army_count_check'] = {'scope': scope, 'stage': ArmyCheckStage.OPENING, 'observations': 0}
        if not known:
            mem.pop('soldiers_seen_key', None)  # an old total is history, not this scope
        _record(mem, 'army_count_check', month=scope[-1],
                observed_metric={'planned_refill': (shop or {}).get('soldiers')},
                reason='兵数未確認のため補充予定0でも実人数を確認する。確認入力では購入しない')
    if state.get('stage') == ArmyCheckStage.MEASURED and not known:
        state.update(stage=ArmyCheckStage.CLOSING, result='unverified')
        refill_outcome(mem, shop, 'unverified', reason='確認後の実兵数が未読になったため当月の補充を中止')
        if shop:
            shop['soldiers_done'] = True
        _record(mem, 'army_count_unverified', month=scope[-1],
                reason='確認後の実兵数が未読になったため補充を止める。確認予算を増やさない')
    if (state.get('stage') == ArmyCheckStage.MEASURED and state.get('refill_requested') is True
            and not intro and month_menu_ready(screen) and _month_menu_quiet(screen)):
        if _army_count_increment(state, 'refill_waits', 4) >= 4:
            state.update(stage=ArmyCheckStage.CLOSING, result='unverified')
            refill_outcome(mem, shop, 'attempt_limit', waits=state['refill_waits'],
                           reason='補充の数量画面が有限回の待機で開かないため当月の補充を打ち切る。購入はしていない')
            if shop:
                shop['soldiers_done'] = True
            return [pad('b')]
        return []  # the A that opens the editor must not be sent again
    if state.get('stage') in (ArmyCheckStage.MEASURED, ArmyCheckStage.UNVERIFIED):
        return None
    if state.get('stage') == ArmyCheckStage.CLOSING:
        if month_menu_ready(screen) and _month_menu_quiet(screen):
            state['stage'] = (ArmyCheckStage.MEASURED if state.get('result') == 'measured'
                              and _soldier_count_current(mem, screen.header) else ArmyCheckStage.UNVERIFIED)
            return None
        if _army_count_increment(state, 'exit_presses', 4) <= 3:
            return [pad('b')]
        # g1097 43-3: a leftover plain-text message over the menu ignores B
        # and only A dismisses it; without this the check held [] forever.
        advance = _month_text_advance(screen, mem, 'へいしほじゅう')
        if advance is not None:
            return advance
        # g1105 43-5: a foreground screen that can neither be closed nor
        # advanced must not stay owned forever - army_count_owned kept the
        # no-input escape suppressed and the menu froze until screen_stalled.
        # Hold this tick, then release the check as 'unverified' so the next
        # observation is handled like any other month-menu screen.
        state['stage'] = ArmyCheckStage.UNVERIFIED
        _record(mem, 'army_count_unverified', month=(state.get('scope') or [None, None, None])[-1],
                reason='兵数確認の終了処理中の画面を有限回で閉じられないため所有を手放す。購入はしていない')
        return []
    if state.get('stage') == ArmyCheckStage.QUANTITY_REQUESTED:
        # The real stock question needs one A to reach the digit editor.
        # Repeating that A on a delayed editor could confirm its default 01.
        if _army_count_increment(state, 'waits', 4) >= 4:
            state.update(stage=ArmyCheckStage.CLOSING, result='unverified')
            refill_outcome(mem, shop, 'attempt_limit', waits=state['waits'],
                           reason='兵数確認の数量画面が有限回の待機で開かないため当月の補充を打ち切る')
            return [pad('b')]
        return []
    if _soldier_count_current(mem, screen.header):
        if intro:
            state.update(stage=ArmyCheckStage.QUANTITY_REQUESTED, result='measured')
            return [pad('a')]  # native g7417458->7460: opens editor without payment
        state.update(stage=ArmyCheckStage.CLOSING, result='measured')
        return [pad('b')]  # the count dialogue/quantity editor is still open
    if _army_count_increment(state, 'observations', 24) >= 24:
        state.update(stage=ArmyCheckStage.CLOSING, result='unverified')
        refill_outcome(mem, shop, 'attempt_limit', observations=state['observations'],
                       reason='兵数の確認が有限上限に達したため当月の補充を打ち切る')
        _record(mem, 'army_count_unverified', month=scope[-1],
                reason='兵数の確認が有限上限に達したため購入せず戻る。未読を0や充足と扱わない')
        return [pad('b')]
    if state.get('stage') == ArmyCheckStage.REQUESTED:
        if _army_count_increment(state, 'waits', 4) >= 4:
            state.update(stage=ArmyCheckStage.CLOSING, result='unverified')
            refill_outcome(mem, shop, 'attempt_limit', waits=state['waits'],
                           reason='兵士補充の会話が有限回の待機で開かないため当月の補充を打ち切る')
            return [pad('b')]
        return []  # do not repeat A over a still-visible parent menu
    move = _month_menu_move(screen, mem, 'へいしほじゅう')
    if _month_opened(move, mem, 'へいしほじゅう'):
        state['stage'] = ArmyCheckStage.REQUESTED
        return move if isinstance(move, list) else [pad('a')]
    return move if isinstance(move, list) else [move] if move else []


def _month_menu_norm(text):
    return (text or '').replace('!', '').replace('！', '').replace('〜', '～')


_MONTH_MENU_POSITIONS = {
    _month_menu_norm(label): position
    for label, position in {
        'しょうにん': (0, 0), 'しょうぐんぼしゅう': (0, 1),
        'へいしほじゅう': (1, 0), 'しょうぐんかいこ': (1, 1),
        'ちくじょう': (2, 0), 'たまごのかいふく': (2, 1),
        'メインメニュー': (3, 0), 'も〜おしまい!': (3, 1),
    }.items()
}


def _month_menu_row_col(screen: Screen, label: str):
    """Strict (row, column) of ``label`` in the fixed two-column month grid.

    Rows sit at y=47/63/79/95 (16 px apart); the right column starts at x=128.
    A shortened OCR read may prove the fixed cell only when it is a prefix of
    that cell's own label.  Another full menu label with the same leading
    characters is never evidence for this target.
    """
    want = _month_menu_norm(label)
    position = _MONTH_MENU_POSITIONS.get(want)
    if position is None:
        return None
    for line in screen.lines:
        row = (line.y - 47) // 16
        if not 0 <= row <= 3:
            continue
        for x, word in line.spans():
            cell = (row, 1 if x >= 128 else 0)
            if cell != position:
                continue
            got = _month_menu_norm(word)
            if got == want or (2 <= len(got) < len(want) and want.startswith(got)):
                return position
            return None
    return None


def _month_nav_stuck(mem):
    """The guarded walk already cancelled once without reaching the target."""
    nav = mem.get('month_nav')
    return isinstance(nav, dict) and nav.get('cancel_sent') is True


def _month_menu_hint_only(screen):
    """Whether the readable foreground glyphs can only belong to the menu hint.

    The hand can cover part of 「じゅうじキー」, so an exact substring check
    is too strict. Accept a two-or-more-character subsequence only; any other
    dialogue remains owned by the foreground-text handler.
    """
    body = _month_dialog_body(screen).replace(' ', '')
    # The hand may hide the dakuten/small-kana tile; normalize only the
    # corresponding base glyphs that can occur in this fixed hint.
    body = body.translate(str.maketrans({'し': 'じ', 'ゆ': 'ゅ', 'き': 'キ'}))
    hint = 'じゅうじキー'
    if len(body) < 2:
        return False
    pos = 0
    for char in body:
        pos = hint.find(char, pos)
        if pos < 0:
            return False
        pos += 1
    return True


def _month_opened(move, mem, label: str):
    """'here' from the guarded walk, or a separately verified blind-nav A.

    The blind plan only positions the cursor. Its later A is sent on a fresh
    frame after the exact target row is observed, then this marker lets callers
    apply the same opened-state (month_sub, refill stage, exit/merchant flags).
    A stale label cannot match a walk move.
    """
    if move == 'here':
        return True
    if isinstance(move, list):
        for marker in ('month_blind_opened', 'month_select_opened'):
            if mem.get(marker) == label:
                mem.pop(marker, None)
                return True
    return False


def _blind_nav_exhausted(mem, label) -> bool:
    """The blind walk for this label already spent its tries this month."""
    state = mem.get('month_blind_nav_exhausted')
    return (isinstance(state, dict) and state.get('label') == label
            and state.get('month') == mem.get('month'))


def blind_nav_active(mem) -> bool:
    """A blind month-menu walk may still take the next input.

    An exhausted walk (tries at the limit) no longer owns the screen. The
    leftover state used to stay in the policy for the rest of the chapter and
    boss_pursuit read any month_blind_nav as a busy month menu (live g1288
    2026-11-21 21:02), so the pursuit stayed off while the boss wave stood on
    its waypoint. Field owners use this accessor instead of the raw key.
    """
    state = mem.get('month_blind_nav')
    return (isinstance(state, dict)
            and int(state.get('tries') or 0) < MONTH_BLIND_NAV_LIMIT)


def _month_menu_confirm_batch(screen: Screen, label: str, move, mem):
    """Measured two-column month-menu move+confirm batch.

    Unlike the generic reader, this uses the fixed 4x2 month grid, so it can
    cross one column after the vertical walk.  It still requires a readable
    current row and target row; blind navigation never carries an A.
    """
    if screen.kind != 'month_menu':
        return None
    target = _month_menu_row_col(screen, label)
    current = _current(screen)
    if target is None or current is None or not current[2]:
        return None
    row_offset = current[1] - 47
    if row_offset % 16 or not 0 <= row_offset <= 48:
        return None
    start = (row_offset // 16, 1 if current[0] >= 128 else 0)
    if start == target:
        return None
    vertical = target[0] - start[0]
    directions = (['down'] * vertical if vertical > 0 else ['up'] * -vertical)
    if target[1] != start[1]:
        directions.append('right' if target[1] else 'left')
    if not 1 <= len(directions) <= MENU_NAV_BATCH_MAX:
        return None
    first = move if isinstance(move, dict) else move[0] if isinstance(move, list) and move else None
    buttons = first.get('buttons') if isinstance(first, dict) else None
    if (not isinstance(first, dict) or first.get('type') != 'pad'
            or buttons != [directions[0]] or first.get('hold_ms') != PAD_TAP_HOLD_MS):
        return None
    if isinstance(move, list):
        if len(move) % 2 != 1:
            return None
        for index, action in enumerate(move):
            if index % 2 == 0:
                if (not isinstance(action, dict) or action.get('type') != 'pad'
                        or action.get('buttons') != [directions[0]]
                        or action.get('hold_ms') != PAD_TAP_HOLD_MS):
                    return None
            elif (not isinstance(action, dict) or set(action) != {'type', 'ms'}
                  or action.get('type') != 'wait'
                  or action.get('ms') != MENU_NAV_RELEASE_MS):
                return None
    actions = []
    for direction in directions:
        if actions:
            actions.append({'type': 'wait', 'ms': MENU_NAV_RELEASE_MS})
        actions.append(pad(direction))
    actions.extend([{'type': 'wait', 'ms': MENU_NAV_RELEASE_MS}, pad('a')])
    return actions


def _month_menu_move(screen: Screen, mem, label: str):
    hand = screen.hand
    # The hand can also sit on a menu row (g1190 2026-11-16 19-9: menu_nav_stuck
    # every ~84 observations with the same rows). The measured two-column
    # layout plus the exit label identifies this screen whatever the hand
    # reads, so blind navigation is the fallback once the walk provably cannot
    # work: the hand sits on the dialogue window (y>=175), or a guarded walk
    # already cancelled once without progress. A merely missing hand is not
    # evidence: menu_to holds then, the same as before the blind walk existed.
    # The menu proves itself by its own item labels, not only the じゅうじキー
    # hint: an income message (「ししき…せんとうさいかいですじゃ」 g1190 39-2)
    # replaces the hint and the menu still held forever without the blind nav.
    # Never blind-walk into a live dialogue: the presses would reach the
    # message, not the menu. The only exempt body is the menu's own じゅうじキー
    # hint line; any other foreground text is owned by _month_text_advance or
    # the hold path.
    dialogue_free = (_month_menu_quiet(screen) or screen.has('じゅうじキー')
                     or (hand and hand[1] >= 175 and _month_menu_hint_only(screen)))
    exhausted = _blind_nav_exhausted(mem, label)
    if (not exhausted and screen.kind != 'discharge_menu'
            and ((hand and hand[1] >= 175) or _month_nav_stuck(mem))
            and (screen.has('じゅうじキー') or screen.has('メインメニュー'))
            and screen.has(label.replace('!', '').replace('！', ''))
            and dialogue_free):
        # The hand reads the dialogue window under the menu (measured
        # g1190 2026-11-16: hand (202,197) on the 「じゅうじキー」 hint while
        # the menu rows sit at y47-95), so the hand-driven navigation cannot
        # reach も〜おしまい! and the month menu held forever. Walk the
        # measured two-column layout blind instead: top-left, down three,
        # right, confirm, bounded.
        row_col = _month_menu_row_col(screen, label)
        state = mem.get('month_blind_nav')
        if (not isinstance(state, dict) or state.get('label') != label
                or state.get('month') != mem.get('month')
                or state.get('row_col') != list(row_col)):
            state = mem['month_blind_nav'] = {
                'label': label, 'month': mem.get('month'),
                'row_col': list(row_col), 'tries': 0}
        row, col = row_col
        # The old blind walk appended A to the same batch as its cursor
        # positioning. If one directional press was dropped or the menu was
        # covered by a foreground panel, A could confirm a different row
        # (live g1190 ch9 73-8: the supposed ちくじょう open produced a
        # discharge_menu). A fresh frame must show the exact target row under
        # the hand before the confirm is allowed.
        current = _current(screen)
        current_row_col = None
        if current is not None:
            current_row = (current[1] - 47) // 16
            if 0 <= current_row <= 3:
                current_row_col = (current_row, 1 if current[0] >= 128 else 0)
        current_label = ((current[2] or '').replace('!', '').replace('！', '').replace('〜', '～')
                         if current is not None else '')
        target_label = (label or '').replace('!', '').replace('！', '').replace('〜', '～')
        if (screen.kind == 'month_menu' and current is not None
                and current_label == target_label and current_row_col == row_col):
            mem.pop('month_blind_nav', None)
            mem['month_blind_opened'] = label
            _record(mem, 'month_blind_nav_confirmed', screen=screen.kind, choice=label,
                    observed_metric={'row': row, 'col': col,
                                     'tries': int(state.get('tries') or 0)},
                    reason='盲操作後の新しい観測で対象行のカーソルを確認したため確定する')
            return [pad('a')]
        tries = int(state.get('tries') or 0)
        if tries < MONTH_BLIND_NAV_LIMIT:
            state['tries'] = tries + 1
            _record(mem, 'month_blind_nav', screen=screen.kind, choice=label,
                    observed_metric={'tries': state['tries'], 'hand': list(hand) if hand else None,
                                     'row': row, 'col': col, 'confirmed': False,
                                     'limit': MONTH_BLIND_NAV_LIMIT},
                    reason='月メニューのカーソル位置が読めないため、対象行まで移動して次の画面で選択を照合する')
            # Position only. Never combine blind navigation with a purchase/exit confirm.
            keys = (['up'] * 4 + ['right' if col else 'left'] + ['down'] * row)
            steps = []
            for key in keys:
                steps += [pad(key), {'type': 'wait', 'ms': MONTH_BLIND_NAV_WAIT_MS}]
            return steps
        if row_col is not None and not exhausted:
            # The blind walk spent its tries and took no input. Release the
            # screen: the leftover state used to stay in the policy for the
            # rest of the chapter, and boss_pursuit treats any
            # month_blind_nav as a busy month menu. One exhausted しょうにん
            # walk therefore stopped every boss pursuit (live g1288
            # 2026-11-21 21:02): the wave kept standing on its waypoint while
            # the measured boss had 1 HP left. The give-up marker keeps the
            # same label from restarting the same blind plan this month; a
            # new month may try the measured layout again.
            mem.pop('month_blind_nav', None)
            mem['month_blind_nav_exhausted'] = {
                'label': label, 'month': mem.get('month'),
                'tick': int(mem.get('tick') or 0)}
    mem.pop('month_blind_opened', None)
    move = guarded_menu_to(screen, mem, label, key='month_nav')
    if move == [] or (move is None and screen.hand is None):
        return _month_text_advance(screen, mem, label) or move
    confirm_batch = None
    if label in MONTH_SELECTION_BATCH_LABELS:
        confirm_batch = (_month_menu_confirm_batch(screen, label, move, mem)
                         or menu_confirm_batch(screen, label, move, mem))
    if confirm_batch is not None:
        # The caller applies the same opened-state as a fresh-frame A.  The
        # strict helper only fires on a fully visible path whose directional
        # run reaches the target exactly.
        mem['month_select_opened'] = label
        return confirm_batch
    return move


MONTH_BLIND_NAV_LIMIT = 4
MONTH_BLIND_NAV_WAIT_MS = 120


def _month_text_advance(screen: Screen, mem, label: str):
    """A message box over the month menu takes the input; only A closes it.

    g-1-11 (2026-10-11 13:0x): after the おねだり gift was bought the month
    menu stayed behind a message box. Down and the cancel B changed nothing,
    the guarded navigation then held for 150 s and the bot fallback's B kept
    the screen frozen. The normal month menu has no text in its dialogue
    window (y>=175), so once navigation is stuck, unread plain text there is
    advanced with A - never a うむッ/いかんッ choice, never inside a tracked
    egg/recruit/building flow, and a bounded number of times per message.
    """
    body = _month_dialog_body(screen)
    # Any unread glyph in the window may be a half-read うむッ!/いかんッ! choice
    # (the known-only body would hide it): only fully read text is plain.
    unread = _month_dialog_unread(screen)
    if (not body or unread or _flow(mem).get('month_sub') or screen.has('うむッ') or screen.has('いかんッ')
            or body in (RECRUIT_INTRO, RECRUIT_GOODBYE) or screen.has('じゅうじキー')):
        return None
    key = [mem.get('month'), body[-40:]]
    state = mem.get('month_text_advance')
    if not isinstance(state, dict) or state.get('key') != key:
        state = mem['month_text_advance'] = {'key': key, 'presses': 0}
    if state['presses'] >= MONTH_TEXT_ADVANCE_LIMIT:
        return None
    state['presses'] += 1
    mem.pop('month_nav', None)   # re-read the menu once the box is gone
    _record(mem, 'month_text_advance', screen=screen.kind, choice=label,
            observed_metric={'presses': state['presses'], 'text': body[-40:]},
            reason='月初メニューの前面に残った会話文でカーソルが動かないため、選択肢のない文だけAで送る')
    return [pad('a')]


def _recalc_soldiers(screen, mem, shop):
    """Adjusted plans: size the refill from the gold actually left after the
    merchant (1G per soldier, as in the base budget plan). Unreadable gold
    holds input rather than guessing."""
    gold = (screen.header or {}).get('gold')
    if type(gold) is not int:
        return False
    available = _soldier_spendable(mem, shop, screen.header)
    shop['soldiers'] = min(shop.get('soldiers_target', 0), available if available is not None else 0)
    shop['soldiers_done'] = shop['soldiers'] == 0
    shop['soldiers_recalculated'] = True
    _record(mem, 'soldier_plan_recalc', chart_step='adjusted-month',
            strategy_variant=shop.get('variant', 'chart_adjusted'), month=shop.get('key'),
            expected_metric={'soldiers_target': shop.get('soldiers_target')},
            observed_metric={'gold_after_merchant': gold, 'soldiers': shop['soldiers']},
            reason='商人での実購入後の所持金から兵士補充数を再計算')
    return True


MONTH_EXIT_REFUSAL_LIMIT = 3   # refused month exits per month before leaving anyway
MONTH_AMOUNT_BACK_LIMIT = 3    # bounded B presses out of the gold amount overlay


def _month_soldier_budget(mem, shop, header, gold):
    """Cash bound on this month's soldier plan inside the recruit branches.

    Normally the refill sees only what the month's holds (egg, repair and the
    pending recruit fee) leave. A collapsed army (a measured count at or below
    half the refill target, #4555) rebuilds first instead: every hold except
    the house repair money waits, so the plan may use the month's balance.
    """
    held = _month_held_reserve(shop)
    budget = (max(0, gold - held - shop.get('recruit_reserve', 0))
              if type(held) is int else 0)
    if _collapsed_army(mem, shop, header, _soldier_target(mem, shop, header)):
        rebuild = _collapsed_refill_budget(shop, gold)
        if rebuild is not None:
            budget = rebuild
    return budget


def _pending_chikujou_header_shop(mem):
    """Return this month's ready-to-build shop when the HUD header is unreadable.

    The monthly menu can still be recognized when one HUD digit is missing.
    In that frame _plan(mem, None) cannot recover the existing month-keyed
    shop, so the ordinary flow could reach も〜おしまい before retrying the
    already-planned build. Reuse only a shop whose month/chapter scope is
    explicit and whose earlier purchase/necessity steps are already settled.
    """
    shop = mem.get('shop')
    month = mem.get('month')
    if (not isinstance(shop, dict) or not isinstance(month, str)
            or re.fullmatch(r'[1-9][0-9]*-(?:[1-9]|1[0-2])', month) is None
            or shop.get('key') != month
            or mem.get('month_chapter') != mem.get('chapter')):
        return None
    if shop.get('chikujou_header_unverified') is True:
        return shop
    if (shop.get('chikujou') != 'check'
            or shop.get('soldiers_done') is not True
            or shop.get('cards_held') or _flow(mem).get('month_sub')
            or shop.get('egg') in ('pending', 'check')
            or shop.get('recruit') in ('pending', 'check')):
        return None
    return shop


MONTH_SUB_OPEN_LIMIT = 6   # 出撃未着手の月で月一メニューに使う上限(owner 2026-11-28)


def _month_sub_opens(mem):
    counts = _flow(mem).get('month_sub_opens')
    return counts if isinstance(counts, dict) else {}


def _note_month_sub_open(mem):
    key = mem.get('month')
    counts = _month_sub_opens(mem)
    count = int(counts.get('count') or 0) + 1 if counts.get('month') == key else 1
    _flow(mem)['month_sub_opens'] = {'month': key, 'count': count}


def _month_sub_over_budget(mem):
    """この月、出撃がまだ始まっていないのに月一メニューを開きすぎたか。"""
    key = mem.get('month')
    if mem.get('sortie_started_month') == key:
        return False
    counts = _month_sub_opens(mem)
    return counts.get('month') == key and int(counts.get('count') or 0) >= MONTH_SUB_OPEN_LIMIT


    # owner 2026-11-28: 出撃がまだ始まっていない月で月一メニューの処理が続くと、
    # 出撃0のまま月が終わる。上限を超えたらメニューを閉じてマップへ戻す。


def _capture_merchant_spendable(mem, shop, header):
    """Keep the post-築城 merchant budget before the merchant's own payments."""
    if (not isinstance(shop, dict) or 'merchant_spendable_start' in shop
            or chikujou_blocks_merchant(mem, shop, header)):
        return
    gold = (header or {}).get('gold') if isinstance(header, dict) else None
    if type(gold) is int and gold >= 0:
        shop['merchant_gold_start'] = gold
    spendable = _merchant_alarm_spendable(mem, shop, header)
    if type(spendable) is int and spendable >= 0:
        shop['merchant_spendable_start'] = spendable
    chart_spendable = _merchant_spendable(mem, shop, header)
    if type(chart_spendable) is int and chart_spendable >= 0:
        shop['merchant_chart_spendable_start'] = chart_spendable


def _merchant_lineup_evidence(mem, shop):
    """Classify the observed merchant lineup without treating unknown as full."""
    listed = shop.get('listed') if isinstance(shop, dict) else None
    valid = (isinstance(listed, dict) and bool(listed)
             and all(isinstance(name, str) and name
                     and type(price) is int and price > 0
                     for name, price in listed.items()))
    if not valid:
        return {'state': 'unknown', 'listed': {}, 'rows': [], 'open_rows': []}
    inferred = mem.get('card_stock_inferred_full')
    rows = []
    for name, price in sorted(listed.items()):
        count = held(mem, name)
        # A merchant refusal writes HOLD_CAP only to stop another too-large
        # ask. It proves field+ask>99, not field==99, so it is not evidence
        # of a full sale row for this alarm; the booked full read clears it.
        provisional = (isinstance(inferred, dict) and inferred.get(name) is True
                       and count == HOLD_CAP)
        room = None if count is None or provisional else max(0, HOLD_CAP - count)
        rows.append({'card': name, 'price': price, 'held': count, 'room': room,
                     'inferred_full': provisional})
    open_rows = [row for row in rows if row['room'] != 0]
    return {'state': 'not_full' if open_rows else 'full',
            'listed': dict(listed), 'rows': rows, 'open_rows': open_rows}


def _note_merchant_cards_unbought(mem, shop, header):
    """Record the owner's no-purchase alarm once, only when cash is proven ample.

    The lineup check is fail-open on purpose: only a complete observed list in
    which every card is known at HOLD_CAP suppresses the alarm. Unknown card
    stock or an unread/missing lineup is itself the defect the owner wants
    filed, so it must never inhibit the issue (owner 2026-11-30).
    """
    if (not isinstance(shop, dict) or shop.get('merchant_cards_unbought_recorded')
            or shop.get('bought')):
        return
    gold_start = shop.get('gold_start')
    merchant_gold_start = shop.get('merchant_gold_start')
    gold_end = (header or {}).get('gold') if isinstance(header, dict) else None
    golds = [value for value in (merchant_gold_start, gold_end)
             if type(value) is int and value >= 0]
    gold = max(golds) if golds else None
    if gold is None or gold < RICH_MERCHANT_GOLD:
        return
    spendable = shop.get('merchant_spendable_start')
    if shop.get('variant') in ('chart', 'budget_boss_kit_first', 'chart_adjusted'):
        # Payment for the month's own chart/adjusted rows uses the raw merchant
        # balance; future chart months are held only for optional extra cards.
        spendable = shop.get('merchant_chart_spendable_start')
    if type(spendable) is not int or spendable <= 0:
        return
    lineup = _merchant_lineup_evidence(mem, shop)
    if lineup['state'] == 'full':
        return
    if lineup['state'] == 'not_full':
        affordable = [row for row in lineup['open_rows'] if row['price'] <= spendable]
        if not affordable:
            return
    shop['merchant_cards_unbought_recorded'] = True
    # docich#7663: when the alarm fires on an inferred-full row, the discriminating
    # fact is why the inference survived — the census reservation's age/reason,
    # an abort/disable, or a completed read that re-inferred nothing. Record the
    # census state with the alarm so the next recurrence names its own cause.
    from ..strategy import card_census as _census_booking
    census_due = _census_booking.due(mem)
    census_state = {
        'due': bool(census_due),
        'due_reason': (census_due or {}).get('reason'),
        'due_month': (census_due or {}).get('month'),
        'due_tick': (census_due or {}).get('tick'),
        'due_age_ticks': ((int(mem.get('tick') or 0) - int(census_due.get('tick') or 0))
                          if isinstance(census_due, dict) and type(census_due.get('tick')) is int
                          else None),
        'disabled': bool(_flow(mem).get('card_census_disabled')),
        'abort': (_flow(mem).get('card_census_abort') or {}).get('reason')
                 if isinstance(_flow(mem).get('card_census_abort'), dict) else None,
        'active': bool(_flow(mem).get('card_census')),
        'inferred_full': sorted(mem.get('card_stock_inferred_full') or {}),
        'ledger_v': mem.get('card_ledger_v'),
    }
    _record(mem, 'merchant_cards_unbought', month=shop.get('key'),
            deviation_reason=shop.get('bargain_skip_reason') or 'no_card_purchase',
            observed_metric={
                'gold': gold, 'gold_start': gold_start,
                'merchant_gold_start': merchant_gold_start, 'gold_end': gold_end,
                'merchant_spendable_start': shop.get('merchant_spendable_start'),
                'merchant_chart_spendable_start': shop.get('merchant_chart_spendable_start'),
                'spendable_used': spendable,
                'lineup_state': lineup['state'],
                'listed': dict(list(lineup['listed'].items())[:20]),
                'open_rows': lineup['open_rows'][:20],
                'lineup_rows': lineup['rows'][:20],
                'bargain_skip_reason': shop.get('bargain_skip_reason'),
                'merchant_done': shop.get('merchant_done'),
                'planned': [list(row) for row in (shop.get('items') or [])[:4]],
                'bought': [list(row) for row in (shop.get('bought') or [])[:4]],
                'census': census_state,
            },
            reason='所持金が十分で販売切り札が満タンと証明できないのに、月の切り札購入が0件だったため記録する')


def _month_close_pending(shop):
    """Whether the month-end close record still has to run.

    Merchant re-entry guards reuse ``closed`` to stop the shop for this month.
    That merchant-local close is marked with ``merchant_closed`` and must not
    erase the month-end evidence record. An unmarked closed shop is the legacy
    or already-finished month close and stays closed.
    """
    return (isinstance(shop, dict) and not shop.get('month_done_recorded')
            and (not shop.get('closed') or shop.get('merchant_closed') is True))


def _month_overbudget_exit(screen: Screen, mem):
    """Leave the month menu after the no-sortie open budget is spent.

    B is only the menu cancel on this screen; it does not close the top-level
    month menu. The abort therefore uses the same measured も〜おしまい! walk
    as the ordinary month close. Active foreground dialogs/sub-flows are
    handled by their owners before this fallback is considered.
    """
    if _flow(mem).get('month_sub_deferred_noted') != mem.get('month'):
        _flow(mem)['month_sub_deferred_noted'] = mem.get('month')
        _record(mem, 'month_sub_deferred_sortie', month=mem.get('month'),
                observed_metric=_month_sub_opens(mem),
                reason='出撃が未着手のため、月一メニューの続きを打ち切ってマップへ戻る')
    move = _month_menu_move(screen, mem, 'も〜おしまい!')
    opened = _month_opened(move, mem, 'も〜おしまい!')
    if isinstance(move, list) and not opened:
        return move
    if opened:
        mem['month_exit'] = True
        return move if isinstance(move, list) else [pad('a')]
    return [move] if move else []


def month_step(screen: Screen, mem):
    if _is_duel_confirmation_screen(screen):
        interrupt_month_payment(mem)
        from . import prompts as _prompts
        return _prompts.yes_no_step(screen, mem)
    shop = None
    if screen.kind == 'month_menu' and screen.header is None:
        shop = _pending_chikujou_header_shop(mem)
        receipt = shop.get('soldier_receipt') if isinstance(shop, dict) else None
        receipt_pending = isinstance(receipt, dict) and receipt.get('status') == 'pending'
        if shop and shop.get('chikujou') == 'check' and not receipt_pending:
            # A refill's debit is not known until observe_events settles its
            # receipt. Let the existing pending-receipt guard below own these
            # frames; they must not consume the build affordability retry budget.
            # Run the same bounded gate before the exit row can be selected.
            # Never use the saved balance as payment evidence.
            result = _month_chikujou(screen, mem, shop)
            if result is not None:
                return result
            if shop.get('chikujou') == 'unverified':
                shop['chikujou_header_unverified'] = True
        if shop is None:
            shop = _plan(mem, screen.header)
    else:
        shop = _plan(mem, screen.header)
    body = _month_dialog_body(screen)
    # The amount-setting overlay draws the hand on the gold and the
    # 「じゅうじキー…ケタ…すうじ…」 hint over the month menu (measured g1190
    # 2026-11-16 19-9: the menu then held forever with the hand parked on the
    # gold and no menu cursor visible). The hand on the gold IS the amount
    # picker: let quantity_step drive it (v930 tried a bounded B there and the
    # overlay never closed).
    hand = screen.hand
    if shop:
        _refresh_egg_priority(mem, shop, screen.header)
        _low_army_refill(mem, shop, screen.header)
        _prioritise_recruit(mem, shop, (screen.header or {}).get('gold'))
        _limit_soldier_refill(mem, shop, screen.header)
        _capture_merchant_spendable(mem, shop, screen.header)
    # The soldier plan must be sized first: the picker reads shop['soldiers'].
    if (screen.has('じゅうじキー') and (not screen.has('へいしほじゅう')
                                       or (hand and hand[1] >= 175))):
        return quantity_step(screen, mem, soldiers=True)
    if (_flow(mem).get('month_sub', {}).get('kind') == 'recruit'
            and month_menu_ready(screen) and _month_menu_quiet(screen)):
        if not _finish_month_sub(screen, mem, shop):
            return []
    if body == RECRUIT_GOODBYE:
        _record(mem, 'month_recruit_goodbye', reason='実測した募集終了文を閉じて本メニューへ戻る')
        return [pad('a')]
    if (body == RECRUIT_INTRO
            and all(UNKNOWN not in line.span(8, 248) for line in screen.lines if line.y in (183, 199))):
        # g496: the real background hand remained visible, so a hand alone
        # could neither prove menu return nor rule out this measured dialogue.
        gold = (screen.header or {}).get('gold')
        if shop and not _recruit_egg_ready(mem, shop):
            if shop.get('recruit') != 'deferred_egg':
                shop['recruit'] = 'deferred_egg'
                _record(mem, 'recruit_deferred_egg', month=shop.get('key'),
                        reason='募集導入の復帰でも回復未確認のまま新たな募集費を払わず戻る')
            return [pad('b')]
        spare, evidence = _recruit_dialog_cash_ready(mem, shop, gold) if shop else (None, None)
        if shop and spare is not True:
            _defer_recruit_cash(mem, shop, gold, evidence)
            return [pad('b')]
        if (shop and shop.get('recruit') in ('opened', 'pending', 'check', 'unverified')
                and type(gold) is int
                and gold >= RECRUIT_COST and (shop.get('recruit_priority')
                                             or shop.get('soldiers', 0) >= soldier_enough(mem) or _soldiers_enough(mem, shop, screen.header))):
            _flow(mem)['month_sub'] = {'kind': 'recruit', 'gold_before': gold, 'presses': 0,
                                'key': shop['key'], 'left_menu': False}
            shop['recruit'] = 'opened'
            _record(mem, 'month_sub_resumed', choice='しょうぐんぼしゅう',
                    reason='実測した募集導入文と費用条件が一致したため失われた会話追跡を再開')
            return month_sub_step(screen, mem)
        _record(mem, 'recruit_intro_unowned_close', month=(shop or {}).get('key'),
                observed_metric={'recruit': (shop or {}).get('recruit'),
                                 'recruit_priority': bool((shop or {}).get('recruit_priority')),
                                 'soldiers': (shop or {}).get('soldiers'),
                                 'gold': gold},
                reason='追跡する月一募集がない募集導入文を無入力のまま保持せず、支払い前の会話としてBで閉じる')
        return [pad('b')]
    # The month menu itself draws the 「じゅうじキー…ケタが…」 hint in its
    # message window, so the hint alone is not the quantity picker. Requiring
    # the absence of the menu's own item labels keeps the main menu out of the
    # soldier-quantity flow (g1190 2026-11-16: the menu held forever because
    # quantity_step waited on a picker that was never open).
    if screen.has('じゅうじキー') and not screen.has('へいしほじゅう'):
        return quantity_step(screen, mem, soldiers=True)
    if ((mem.get('shop') or {}).get('soldier_receipt') or {}).get('status') == 'pending':
        # observe_events settles the receipt before another paid command can
        # change the balance. A few unchanged menu frames are not a receipt.
        return []
    if screen.has('うむッ') and screen.has('いかんッ'):
        # "よろしいですかな?" after も〜おしまい! confirms our own exit; the
        # same prompt also gates the merchant (しょうにん) we just opened.
        active_sub = _flow(mem).get('month_sub')
        merchant_armed = bool(mem.get('month_merchant_confirm'))
        # docich#6242: this prompt is shared by the exit confirm, the merchant
        # entry and in-flight sub payments — a dispatch yield can pop the sub
        # on this very frame, leaving the fee confirm to fall through here.
        # Only an armed month_exit that no sub, merchant claim or same-frame
        # sub pop owns is a month-end confirmation; the rest is recorded as a
        # generic yes/no so the month audit never reads it as the month ending.
        popped_tick = _flow(mem).get('month_sub_popped')
        same_frame_pop = (mem.get('tick') is not None and popped_tick == mem.get('tick'))
        exit_armed = (bool(mem.get('month_exit')) and not active_sub
                      and not merchant_armed and not same_frame_pop)
        choice = ('うむッ!' if (mem.get('month_exit') or active_sub
                               or mem.pop('month_merchant_confirm', None))
                  else 'いかんッ!')
        scope = _soldier_count_scope(mem, screen.header)
        check = _flow(mem).get('army_count_check')
        check = check if isinstance(check, dict) else {}
        unchecked = (not _soldier_count_current(mem, screen.header)
                     and (check.get('scope') != scope or check.get('stage') not in (ArmyCheckStage.MEASURED, ArmyCheckStage.UNVERIFIED)))
        if (scope is not None and mem.get('month_exit') and not _flow(mem).get('month_sub')
                and (unchecked or (shop and not shop.get('soldiers_done')))):
            # g747 2-4 (18:40-19:45): the refill never reached its quantity
            # screen, so every exit was refused and the menu looped for an
            # hour. Refuse a bounded number of times per month, then leave.
            month_key = (shop or {}).get('key') or str(scope)
            refusals = mem.get('month_exit_refusals')
            refusals = refusals if isinstance(refusals, dict) and refusals.get('key') == month_key else {
                'key': month_key, 'count': 0}
            refusals['count'] = int(refusals.get('count') or 0) + 1
            mem['month_exit_refusals'] = refusals
            if refusals['count'] <= MONTH_EXIT_REFUSAL_LIMIT:
                choice = 'いかんッ!'
                mem['month_exit'] = False
            else:
                if shop:
                    refill_outcome(mem, shop, 'attempt_limit', refusals=refusals['count'] - 1,
                                   reason='兵士補充・兵数確認が月初メニュー内で完了しないまま、月終了を断る上限に達した')
                    shop['soldiers_done'] = True
                _record(mem, 'month_exit_refusal_bound', month=month_key,
                        observed_metric={'refusals': refusals['count'] - 1, 'unchecked': bool(unchecked),
                                         'soldiers_planned': (shop or {}).get('soldiers')},
                        reason='兵士補充・兵数確認が月初メニュー内で完了しないため、上限回数で打ち切って月を進める')
        move = _month_menu_move(screen, mem, choice)
        opened = _month_opened(move, mem, choice)
        if isinstance(move, list) and not opened:
            return move
        if opened:
            if choice == 'うむッ!':
                # docich#6242: a yes/no answered while a month_sub tracks its
                # transaction is that transaction's own confirmation (recruit
                # fee / egg recovery). Mark it so a later yield/lost pop knows
                # the payment may already have left and must close 'unverified'
                # instead of re-queueing a second payment as 'pending'.
                active_sub = _flow(mem).get('month_sub')
                if isinstance(active_sub, dict) and active_sub.get('kind') in ('egg', 'recruit'):
                    active_sub['confirm_sent'] = True
                mem['month_exit'] = False
                # An observed exit, not the earlier purchase-complete flag, arms
                # the roster-first field sequence for the current month.
                from .post_month_status import arm as arm_post_month_status
                arm_post_month_status(mem)
            confirm_metric = {'exit_armed': exit_armed,
                              'merchant_confirm_armed': merchant_armed,
                              'month_sub_popped': same_frame_pop,
                              'month_sub': (active_sub.get('kind')
                                            if isinstance(active_sub, dict) else None),
                              'prompt': screen.text[-60:],
                              'selected': screen.selected}
            if exit_armed:
                _record(mem, 'month_confirm', month=(shop or {}).get('key'),
                        choice=choice, observed_metric=confirm_metric,
                        reason='月初メニュー終了の確認')
            else:
                _record(mem, 'month_yes_no_confirm', month=(shop or {}).get('key'),
                        choice=choice, observed_metric=confirm_metric,
                        reason='退出確認ではない月初メニュー上の yes/no'
                               '（商人入口・月一取引の支払い確認・未所有の確認など）')
            return move if isinstance(move, list) else [pad('a')]
        return [move] if move else [pad('b')]
    count_check = _month_army_count_check(screen, mem, shop)
    if count_check is not None:
        return count_check
    if _month_sub_over_budget(mem):
        return _month_overbudget_exit(screen, mem)
    # Owner: 将軍募集を切り札購入 (しょうにん/ちくじょう) より優先する。
    # 将軍が十分でなければ出撃できないため、募集が未決 (pending/check) や
    # 卵回復待ち (deferred_egg) の間は、募集の要否が決まる前に商人の札・築城へ
    # 進まない。卵回復と兵士補充は別扱い。人数未確認 (deferred_roster) の月は
    # 従来の購入順位を保ち、翌月の国ステータスで人数を読む。
    if shop:
        _settle_unverified_egg(mem, shop, screen.header)
    if shop and not _flow(mem).get('month_sub') and _recruit_precedes_cards(shop):
        extra = _month_extra(screen, mem, shop, recruit_only=True)
        if extra is not None:
            return extra
        _hold_month_cards(mem, shop)
    if (shop and shop.get('cards_held') == 'recruit_pending'
            and not _recruit_precedes_cards(shop)):
        # The held flag outlived the recruit question: a deferred_roster month
        # keeps the normal purchase order (comment above), so the cards and
        # merchant must be released or the menu loops forever (g1190 40-8).
        shop.pop('cards_held')
        if shop.pop('chikujou_held', None) and shop.get('chikujou') == 'skipped':
            shop['chikujou'] = 'check'
        _record(mem, 'month_cards_released', month=shop.get('key'),
                observed_metric={'recruit': shop.get('recruit'),
                                 'chikujou': shop.get('chikujou')},
                reason='将軍募集が当月実行不能に確定したため、保留していた切り札・商人・築城を解放する')
    if (_flow(mem).get('month_sub', {}).get('kind') == 'egg'
            and screen.has('おはらいのひつような') and screen.has('たまごはありませんぞ')):
        _drop_month_sub(mem)
        from ..os_layer.roster import dirty_status
        dirty_status(mem, _egg_recovery_targets(mem), fields=('egg',))
        mem.pop('egg_recheck', None)
        _egg_quantities_unknown(mem)  # reobserve each owner's quantity
        if shop:
            shop['egg'] = 'not_needed'
            if shop.get('egg_priority') or shop.get('egg_before_recruit'):
                _release_egg_reserve(shop)
        _record(mem, 'egg_recover_not_needed', reason='ゲームが回復不要と表示したため支払わず説明を閉じる')
        return [pad('a')]
    # Finish the tracked egg/recruit flow before opening another one;
    # after an egg-cost deferral recruitment is still pending here.
    if _flow(mem).get('month_sub') and not _finish_month_sub(screen, mem, shop):
        return []
    if shop:
        _limit_soldier_refill(mem, shop, screen.header)
    if shop:
        _prepare_recruit_egg_check(mem, shop, (screen.header or {}).get('gold'))
    if (shop and shop.get('recruit_priority') and not shop.get('recruit_measured_budget')
            and not _flow(mem).get('month_sub')):
        gold = (screen.header or {}).get('gold')
        if type(gold) is not int:
            return []
        held = _month_held_reserve(shop)
        shop['recruit_reserve'] = (0 if shop.get('recruit') == 'done' or type(held) is not int else
                                   min(RECRUIT_COST * _recruit_units(shop),
                                       max(0, gold - held)))
        if not shop.get('soldiers_done'):
            shop['soldiers'] = min(shop.get('soldiers', 0),
                                   _month_soldier_budget(mem, shop, screen.header, gold))
            shop['soldiers_done'] = shop['soldiers'] == 0
        shop['recruit_measured_budget'] = True
    if (shop and shop.get('soldiers_from_gold') and not shop.get('soldiers_recalculated')
            and not shop['soldiers_done']):
        if not _recalc_soldiers(screen, mem, shop):
            return []
    if shop and _egg_before_soldiers(shop):
        extra = _month_extra(screen, mem, shop, egg_only=True)
        if extra is not None:
            return extra
        # A known skip may release the unusable egg hold for a measured
        # shortage in this same observation. Unverified payments still hold.
        _refresh_egg_priority(mem, shop, screen.header)
        # Keep a planned low-army refill (formerly zero-army only) if no
        # new deferral applies.
        if (_egg_before_soldiers(shop)
                and not (_low_army_planned(mem, shop, screen.header)
                         or (_soldier_count_current(mem, screen.header) and mem['soldiers_seen'] == 0
                             and shop.get('zero_army_refill_recorded')))):
            shop['soldiers'] = 0
            shop['soldiers_done'] = True
    if (shop and shop.get('recruit_priority')
            and shop.get('recruit') in ('check', 'pending')):
        extra = _month_extra(screen, mem, shop, recruit_only=True)
        if extra is not None:
            return extra
    if _flow(mem).get('month_sub') and _flow(mem)['month_sub'].get('kind') == 'recruit':
        if not _finish_month_sub(screen, mem, shop):
            return []
    if shop and not shop['soldiers_done']:
        move = _month_menu_move(screen, mem, 'へいしほじゅう')
        opened = _month_opened(move, mem, 'へいしほじゅう')
        if isinstance(move, list) and not opened:
            return move
        if opened:
            check = _flow(mem).get('army_count_check')
            if (isinstance(check, dict) and check.get('stage') == ArmyCheckStage.MEASURED
                    and check.get('scope') == _soldier_count_scope(mem, screen.header)):
                check['refill_requested'] = True
            return move if isinstance(move, list) else [pad('a')]
        return [move] if move else []
    if _flow(mem).get('month_sub') and not _finish_month_sub(screen, mem, shop):
        # g462 18:06:04: the menu frame still predates the game's reaction to
        # the A press that opened the sub. Pressing anything here (も〜おしまい!
        # navigation) races the flow that is starting, so hold instead.
        return []
    extra = _month_extra(screen, mem, shop)
    if extra is not None:
        return extra
    # Owner 2026-12-15: 築城を完了（または当月実行不可を確定）させてから、
    # 残った余剰資金で商人の切り札を購入する。必要な兵士・卵・募集の処理は
    # ここより前に済んでいる。築城が未評価/進行中の間は計画・空振り確定・
    # 商人突入のいずれも行わず、資金を先に使わせない。
    if (shop and not _flow(mem).get('month_sub')
            and chikujou_blocks_merchant(mem, shop, screen.header)):
        return []
    receipt = shop.get('soldier_receipt') if isinstance(shop, dict) else None
    receipt_pending = isinstance(receipt, dict) and receipt.get('status') == 'pending'
    if shop and not receipt_pending:
        _capture_merchant_spendable(mem, shop, screen.header)
    if (shop and not _flow(mem).get('month_sub') and not receipt_pending
            and not shop.get('bargain_planned')):
        # ``_plan`` ran before this frame's sub-transaction/receipt state was
        # settled. Retry once that state is visible before treating an empty
        # list as "nothing to buy".
        plan_bargains(mem, shop, screen.header)
    if (shop and not _flow(mem).get('month_sub') and not receipt_pending
            and not shop.get('merchant_done') and not shop.get('items')
            and not shop.get('bargain_deferred')):
        # Nothing to buy: the merchant gate below needs shop['items'], so with an
        # empty list the merchant never runs and merchant_done never clears — the
        # month then refuses to exit and loops (g1190 41-1). A month with no
        # purchase list is a month whose merchant is already done.
        #
        # A deferred plan is not an empty month: the egg recovery / recruitment
        # still owns the menu and plan_bargains will fill the list once it is
        # settled (v1376 93-12 / 94-1 closed the merchant here before either
        # ran). plan_bargains clears the mark when it can plan again, so the
        # ordinary no-purchase month still closes here.
        shop['merchant_done'] = True
        # Owner 2026-11-29: the reason must be readable straight from the
        # decision payload. plan_bargains records the concrete cause
        # (unknown_stock / necessities_pending /
        # holding_full / insufficient_funds); the old 'gold' metric is kept.
        skip_reason = shop.get('bargain_skip_reason') or 'no_plan'
        _record(mem, 'month_merchant_skipped', month=shop.get('key'),
                deviation_reason=skip_reason,
                observed_metric={'gold': shop.get('gold_start'),
                                 'merchant_gold_start': shop.get('merchant_gold_start'),
                                 'reason': skip_reason,
                                 'bargain_deferred': shop.get('bargain_deferred'),
                                 'planned': [list(row) for row in (shop.get('items') or [])[:4]]},
                reason=f'購入対象が無いため商人を完了扱いにして月を終わらせる (理由: {skip_reason})')
    # Owner (2026-10-17): a low army's refill is bought before the cards.
    if (shop and not _flow(mem).get('month_sub') and not shop.get('cards_held')
            and not shop['merchant_done'] and shop['items'] and not low_army_first(shop)):
        move = _month_menu_move(screen, mem, 'しょうにん')
        opened = _month_opened(move, mem, 'しょうにん')
        if isinstance(move, list) and not opened:
            return move
        if opened:
            # The merchant entry asks 「うむッ/いかんッ」 (g1190 39-2: answering
            # いかんッ kept the merchant closed and the menu looped). Remember
            # the intent so the next うむッ/いかんッ prompt confirms the entry.
            mem['month_merchant_confirm'] = True
            return move if isinstance(move, list) else [pad('a')]
        return [move] if move else []
    if (shop and shop.get('items') and not shop.get('merchant_skip_logged')
            and not shop.get('cards_held')):
        # Diagnostic only: planned merchant items were skipped by the gate above
        # (g1059 8-5: bargain_plan, then month_done with bought []; no merchant
        # decision). Records which gate closed it, once per month.
        shop['merchant_skip_logged'] = True
        gate = ('cards_held' if shop.get('cards_held') else
                'low_army_first' if low_army_first(shop) else
                'merchant_done' if shop.get('merchant_done') else 'unknown')
        _record(mem, 'merchant_skipped', month=shop.get('key'),
                deviation_reason=gate,
                observed_metric={'merchant_done': bool(shop.get('merchant_done')),
                                 'low_army_first': bool(low_army_first(shop)),
                                 'gate': gate,
                                 'planned': [list(row) for row in shop['items'][:4]]},
                reason=f'商人の予定品があるのに月初メニューから商人へ入らなかった理由を記録する (理由: {gate})')
    if shop and shop.get('bargain_deferred'):
        # Closing the month: the mark only delays the empty-items close while
        # an egg/recruit step is still pending. The exit below (month_done and
        # も〜おしまい!) is not gated on the merchant, but a month whose
        # necessity never resolves must not carry the mark into the next
        # frame's empty-items close. Nothing was planned, so dropping it here
        # is the same "no purchase list" close as above.
        shop.pop('bargain_deferred', None)
    # 月一の将軍人数は国ステータスから直接取得するため、一覧巡回待ちは不要。
    if shop and _month_close_pending(shop) and _await_level_scan(mem, shop):
        return []
    if shop and _month_close_pending(shop):
        shop['closed'] = True
        shop['month_done_recorded'] = True
        mem.pop('chapter_start_recruit_pending', None)
        mem.pop('chapter_start_recruit_month', None)
        _note_chikujou_skip_unexplained(mem, shop)
        soldiers = _refill_month_outcome(mem, shop, screen.header)
        _note_merchant_cards_unbought(mem, shop, screen.header)
        _record(mem, 'month_done', month=shop['key'], gold_after=(screen.header or {}).get('gold'),
                observed_metric={'bought': shop.get('bought', []),
                                 'gold_start': shop['gold_start'],
                                 'gold_end': (screen.header or {}).get('gold'),
                                 'soldiers': soldiers},
                reason='月一の購入を終了')
    move = _month_menu_move(screen, mem, 'も〜おしまい!')
    opened = _month_opened(move, mem, 'も〜おしまい!')
    if isinstance(move, list) and not opened:
        return move
    if opened:
        mem['month_exit'] = True
        return move if isinstance(move, list) else [pad('a')]
    return [move] if move else []


def unowned_exit_step(screen: Screen, mem):
    """Last-resort close for a month menu no flow owns (docich#6100).

    The orchestrator's unowned escape already spent its B budget on the same
    unchanged frame (g1373/g1403/g1433 all ended screen_stalled on
    ``phase=month_menu`` with chNone). B is the menu's cancel, not its exit:
    the only no-purchase way out is the measured も〜おしまい! row. This
    drives the same guarded walk ``month_step`` uses, with the blind-layout
    fallback unlocked by marking the guarded walk as already cancelled once -
    nothing owns the menu, so a cancel costs nothing. Confirm still requires
    a fresh frame showing the cursor on the exact target row.
    """
    if screen.kind != 'month_menu':
        return None
    nav = mem.get('month_nav')
    if not (isinstance(nav, dict) and nav.get('cancel_sent') is True):
        mem['month_nav'] = {'cancel_sent': True}
    move = _month_menu_move(screen, mem, 'も〜おしまい!')
    opened = _month_opened(move, mem, 'も〜おしまい!')
    if isinstance(move, list) and not opened:
        return move
    if opened:
        mem['month_exit'] = True
        _record(mem, 'month_unowned_exit', screen=screen.kind,
                observed_metric={'row_col': _month_menu_row_col(screen, 'も〜おしまい!')},
                reason='所有者のいない月一メニューを測定済みの退出行で閉じる。購入はしない')
        return move if isinstance(move, list) else [pad('a')]
    return move if isinstance(move, list) else ([move] if move else None)


def _chikujou_sortie_deferral(mem, month, include_pending=False):
    """Return same-month evidence that a launch deferral ended the castle scan."""
    for row in reversed(mem.get('_records') or ()):
        if not isinstance(row, dict) or row.get('decision') != 'chikujou_deferred_sortie':
            continue
        if row.get('month') not in (None, month):
            continue
        metric = row.get('observed_metric') if isinstance(row.get('observed_metric'), dict) else {}
        return {'step': metric.get('step'), 'scrolls': metric.get('scrolls'),
                'deferrals': metric.get('deferrals')}
    state = mem.get('chikujou_defer')
    if (isinstance(state, dict) and int(state.get('count') or 0) > 0
            and list(state.get('key') or []) == [mem.get('chapter'), month]):
        return {'step': mem.get('sortie_launch_pending'), 'deferrals': state.get('count')}
    step = mem.get('sortie_launch_pending')
    if include_pending and step and mem.get('month') in (None, month):
        return {'step': step}
    return None


def _note_chikujou_skip_unexplained(mem, shop):
    """Name a month that closed 築城 as skipped without any recorded cause.

    The audit only files when none of the known holds is present (refusal,
    recruit hold, unreadable row, reserve/hero-repair eval). A month that
    skipped with none of those leaves the issue with no reason to read
    (docich#5278: gold 9975, candidate イデ！, shop_status skipped). Record the
    state once so the next occurrence is diagnosable from the decision log.
    This is diagnostic only: the audit does not treat it as an explanation.
    """
    if not isinstance(shop, dict) or shop.get('chikujou') != 'skipped':
        return
    if shop.get('chikujou_held'):
        return
    month = shop.get('key')
    last_eval = shop.get('chikujou_last_eval')
    if (isinstance(last_eval, dict) and last_eval.get('affordable') is False
            and last_eval.get('month') in (None, month)):
        return
    refused = mem.get('chikujou_refused')
    tried = shop.get('chikujou_tried') or []
    if isinstance(refused, dict) and refused.get('castles'):
        if not any(name not in tried for name in _chikujou_candidates(mem)):
            return
    # A bounded hold that gave up before the month closed is a cause too
    # (docich#5326/#5704: chikujou_held -> skipped). Name it instead of calling
    # the month unexplained; the audit still files, but the log now points at
    # the real failure.
    held_reason = None
    last_hold = shop.get('chikujou_last_hold')
    if isinstance(last_hold, dict) and last_hold.get('month') in (None, month):
        held_reason = last_hold.get('deviation_reason') or last_hold.get('reason')
    if held_reason is None:
        for row in reversed(mem.get('_records') or ()):
            if not isinstance(row, dict) or row.get('decision') != 'chikujou_held':
                continue
            if row.get('month') not in (None, month):
                continue
            held_reason = row.get('deviation_reason') or row.get('reason')
            break
    seen = shop.get('chikujou_skip_logged')
    if seen == month:
        return
    shop['chikujou_skip_logged'] = month
    deferred = _chikujou_sortie_deferral(mem, month, include_pending=held_reason is None)
    if deferred:
        metric = {'gold': (shop.get('gold_start')),
                  'chikujou': shop.get('chikujou'),
                  'tried': list(tried)[:8],
                  'candidates': sorted(_chikujou_candidates(mem))[:8]}
        for key in ('step', 'scrolls', 'deferrals'):
            if deferred.get(key) is not None:
                metric['deferral_' + key] = deferred[key]
        _record(mem, 'chikujou_skip_after_deferred_sortie', month=month,
                observed_metric=metric,
                reason='出撃デファーで築城探索を打ち切った後に skipped のまま月を終えた')
        return
    if held_reason:
        _record(mem, 'chikujou_skip_after_hold', month=month,
                observed_metric={'gold': (shop.get('gold_start')),
                                 'chikujou': shop.get('chikujou'),
                                 'tried': list(tried)[:8],
                                 'candidates': sorted(_chikujou_candidates(mem))[:8],
                                 'held_reason': held_reason},
                reason='築城の保留後に skipped のまま月を終えた')
        return
    _record(mem, 'chikujou_skip_unexplained', month=month,
            observed_metric={'gold': (shop.get('gold_start')),
                             'chikujou': shop.get('chikujou'),
                             'tried': list(tried)[:8],
                             'candidates': sorted(_chikujou_candidates(mem))[:8],
                             'has_refusal': isinstance(refused, dict)},
            reason='築城を skipped のまま月を終えたが、拒否・保留・読取不可・予約不足の記録が無い')


def _refill_month_outcome(mem, shop, header):
    """Summarize the month's refill for month_done; name an unrecorded unpaid end.

    Only a paid receipt is a purchase. g809 5-8 (5 soldiers, 65G) and 6-1 (29
    soldiers, 84G) closed unpaid with no record of why (Issue #2366).
    """
    receipt = shop.get('soldier_receipt') or {}
    count = mem.get('soldiers_seen')
    current = _soldier_count_current(mem, header)
    summary = {'outcome': None, 'soldiers': count if current else None}
    if receipt.get('status') == 'paid':
        summary.update(outcome='paid', qty=receipt.get('qty'))
        return summary
    if receipt:
        refill_outcome(mem, shop, 'unverified', qty=receipt.get('qty'),
                       reason='兵士補充の支払いを照合できないまま月を終える。購入人数を加算しない')
    elif not shop.get('refill_outcome') and _soldier_count_scope(mem, header) is not None:
        if current and count >= soldier_enough(mem):
            summary['outcome'] = 'not_needed'
            return summary
        gold = (header or {}).get('gold')
        repair = _house_repair_reserve(shop)
        if not current:
            refill_outcome(mem, shop, 'unverified',
                           reason='当月の実兵数を確認できないまま月を終えるため補充しない')
        elif type(gold) is not int or gold < 0 or repair is None:
            refill_outcome(mem, shop, 'unverified', reason='所持金または修理予約を読めないため補充しない')
        else:
            low_army = count <= low_army_threshold(mem)
            effective_repair = (_affordable_repair_reserve(shop, gold) if low_army
                                else repair)
            held = {'wage_hold': WAGE_SPEND_HOLD, 'repair': repair,
                    'effective_repair': effective_repair,
                    'egg_reserve': shop.get('reserve', 0), 'recruit_reserve': shop.get('recruit_reserve', 0),
                    'egg': shop.get('egg'), 'recruit': shop.get('recruit'),
                    'spendable': _soldier_spendable(mem, shop, header, low_army=low_army)}
            if gold - effective_repair <= 0:
                refill_outcome(mem, shop, 'insufficient_funds', **held,
                               reason='兵士が不足しているが、修理費を残すと補充に回せる資金がない')
            else:
                refill_outcome(mem, shop, 'not_attempted', **held,
                               reason='兵士が不足し修理費の外に資金があったが、他の予約・優先順位で当月は補充しなかった')
    summary['outcome'] = shop.get('refill_outcome')
    return summary


RECRUIT_BEFORE_CARDS = frozenset({'pending', 'check', 'deferred_egg'})


def _recruit_precedes_cards(shop):
    """Owner: an unresolved general recruitment outranks 商人 cards / 築城."""
    if shop.get('recruit') == 'deferred_egg':
        # docich#4980: deferred_egg re-pends only while this month's recovery
        # question is still live. A settled egg (done/not_needed/skipped)
        # or no egg question at all makes the deferral final, so the cards
        # and castle must not stay held for it. 'unverified' stays
        # preceding: the payment may have been spent but its completion is
        # unconfirmed, and the recovery-before-recruit design freezes
        # sub-screen opening until that question resolves.
        return shop.get('egg') not in ('done', 'not_needed', 'skipped', None)
    return shop.get('recruit') in RECRUIT_BEFORE_CARDS


def _keep_egg_receipt(shop, sub):
    """docich#5045: remember an unverified recovery's payment expectation.

    An interrupted sub cannot supply a receipt: its own guard already
    refuses every later balance change as evidence, so nothing is kept.
    A sub that never left the month menu cannot have paid either: its
    balance delta is a stale background, not a receipt
    (test_payment_delta_on_a_stale_background_is_not_a_recovery_completion_receipt).
    While the sub stayed tracked it owned the screen, so every debit since
    ``gold_before`` is either its own fee or a spend recorded after the
    mark - each baselined here for ``_settle_unverified_egg``.
    """
    if (sub.get('kind') != 'egg' or sub.get('payment_interrupted')
            or sub.get('key') != shop.get('key')
            or sub.get('left_menu') is not True
            or type(sub.get('gold_before')) is not int):
        return
    cost = sub.get('quoted_cost')
    shop['egg_receipt'] = {
        'before': sub['gold_before'],
        'cost': cost if type(cost) is int and cost > 0 else None,
        'bought': len(shop.get('bought') or []),
        'refill_status': (shop.get('soldier_receipt') or {}).get('status'),
        'upgrades': len(shop.get('chikujou_upgrades') or []),
        'recruit': shop.get('recruit')}


def _settle_unverified_egg(mem, shop, header):
    """docich#5045: settle an unverified recovery against the later balance.

    A tracked sub owned the screen until the mark, so the only debit it
    could make is its own fee; afterwards the recruit/cards/castle freeze
    leaves only spends the ledger records. Subtracting those recorded
    spends from the balance delta isolates the recovery's answer:

    - rest == 0: the fee never left - unpaid, so 'skipped', the same
      terminal a pre-quote abandon uses. ``egg_recheck_settled`` keeps the
      month's re-pending paths from reopening it (no retry loop).
    - rest == quoted_cost: the fee is the only debit left - 'done', the
      same receipt standard ``_finish_month_sub`` uses.
    - anything else stays 'unverified': never retried, never claimed done.
    """
    if (shop.get('egg') != 'unverified' or shop.get('egg_recheck_settled')
            or _flow(mem).get('month_sub')):
        return
    receipt = shop.get('egg_receipt')
    before = (receipt or {}).get('before')
    gold = (header or {}).get('gold')
    if type(before) is not int or type(gold) is not int or gold > before:
        return
    others = 0
    refill = shop.get('soldier_receipt') or {}
    if refill.get('status') != receipt.get('refill_status'):
        # The receipt row cannot be replaced once present, so a changed status
        # is a refill that ran after the mark and shares the delta.
        if refill.get('status') != 'paid':
            return  # a post-mark refill with an unread spend
        qty = refill.get('qty')
        if type(qty) is not int or qty <= 0:
            return  # a paid refill whose cost cannot be read shares the delta
        others += qty   # the refill receipt is exact: 1G per soldier
    bought, start = shop.get('bought') or [], receipt.get('bought')
    if type(start) is not int or len(bought) < start:
        return
    for row in bought[start:]:
        if (not isinstance(row, (list, tuple)) or len(row) < 3
                or type(row[1]) is not int or type(row[2]) is not int):
            return  # an unpriced merchant row shares the delta
        others += row[1] * row[2]  # [name, qty, unit_price] as bought records it
    if (len(shop.get('chikujou_upgrades') or []) != receipt.get('upgrades')
            or (shop.get('recruit') in ('done', 'unverified')
                and shop.get('recruit') != receipt.get('recruit'))):
        return  # a castle upgrade or a recruit fee could share the delta
    rest = before - gold - others
    if rest == 0:
        settled = 'skipped'
    elif type(receipt.get('cost')) is int and rest == receipt['cost']:
        settled = 'done'
    else:
        return
    shop['egg_recheck_settled'] = True
    shop['egg'] = settled
    _record(mem, 'egg_unverified_settled', month=shop.get('key'),
            observed_metric={'gold_before': before, 'gold_after': gold,
                             'quoted_cost': receipt.get('cost'), 'others': others,
                             'settled': settled},
            reason=('放棄した卵回復は残金変動を他の出費で説明し尽くせたため支払い不成立と確定し、'
                    '当月は未実施として切り札・築城の保留を解放する'
                    if settled == 'skipped' else
                    '放棄した卵回復の残金減少が提示額と一致したため支払い済みと確定し、'
                    '切り札・築城の保留を解放する'))


def _hold_month_cards(mem, shop):
    """Skip this month's card/castle purchases until the recruit question is settled."""
    if shop.get('cards_held'):
        return
    shop['cards_held'] = 'recruit_pending'
    if shop.get('chikujou') == 'check':
        shop['chikujou'] = 'skipped'
        shop['chikujou_held'] = True
    held = [list(row) for row in (shop.get('items') or [])[:4]]
    _record(mem, 'month_cards_held_for_recruit', month=shop.get('key'),
            observed_metric={'recruit': shop.get('recruit'), 'planned': held},
            reason='将軍募集が未決のため、切り札・築城の購入より募集を先に確定させる')


def _month_extra(screen, mem, shop, *, recruit_only=False, egg_only=False):
    """Recruit before soldiers when short; otherwise keep the old extras order."""
    if not shop:
        return None
    gold = (screen.header or {}).get('gold')
    if not _stop_unneeded_recruit(mem, shop):
        _stop_uneconomic_recruit(mem, shop)
    _prepare_recruit_egg_check(mem, shop, gold)
    for sub, label, cost in (('egg', 'たまごのかいふく', shop.get('reserve') or EGG_RECOVER_COST),
                             ('recruit', 'しょうぐんぼしゅう', RECRUIT_COST)):
        if (recruit_only and sub != 'recruit') or (egg_only and sub != 'egg'):
            continue
        if sub == 'egg' and (shop.get('egg_priority') or shop.get('egg_before_recruit')):
            # Before the refill the screen's own quote is the only exact
            # price: one recovery's fee is the probe (g498: estimate 150G,
            # quote 50G), and an unread recheck name probes at nothing.
            cost = min(_egg_estimate(shop), EGG_RECOVER_COST)
        low_egg = sub == 'egg' and any(observed_uses((mem.get('egg_uses') or {}).get(n)) in (0, 1)
                                     for n in _egg_recovery_targets(mem))
        if low_egg:
            cost = min(_egg_estimate(shop), EGG_RECOVER_COST)
        status = shop.get(sub)
        if status not in ('pending', 'check'):
            continue
        if sub == 'recruit' and not _recruit_egg_ready(mem, shop):
            # A recovery already skipped as unaffordable spends nothing this
            # month; with generals short the recruit keeps its own cash gate
            # (g684 2-9: egg skipped at 75G deferred recruitment again).
            if shop.get('egg') in ('pending', 'check'):
                actions = _month_extra(screen, mem, shop, egg_only=True)
                if actions is not None:
                    return actions
            _defer_recruit_for_egg(mem, shop)
            continue
        hero_repair = shop.get('hero_repair_reserve', 0)
        hero_repair_invalid = type(hero_repair) is not int or hero_repair < 0
        if sub == 'egg' and status == 'check':
            # After the soldiers: recover the eggs only from what is left.
            cost = _egg_estimate(shop)
            floor = WAGE_SPEND_HOLD
            if NAME in _depleted_eggs(mem):
                # Hero-only recovery (g604): 50G plus repair reservations.
                cost, floor = min(cost, EGG_RECOVER_COST), WAGE_SPEND_HOLD
            elif any(observed_uses((mem.get('egg_uses') or {}).get(n)) in (0, 1)
                     for n in _egg_recovery_targets(mem)):
                cost, floor = min(cost, EGG_RECOVER_COST), WAGE_SPEND_HOLD
            if type(gold) is not int or hero_repair_invalid or gold < cost + floor + hero_repair:
                shop[sub] = 'skipped'
                _record(mem, 'egg_recover_skip', month=shop.get('key'), gold=gold,
                        observed_metric={'cost': cost, 'gold': gold},
                        reason='兵士補充の後の残金が卵の回復費と修理予約に足りないため見送る')
                goals.note_attempt(mem, 'egg_recover', 'skipped')
                continue
        elif sub == 'recruit':
            spare, evidence = _recruit_spare_after_necessities(mem, shop, gold)
            if spare is not True:
                _defer_recruit_cash(mem, shop, gold, evidence)
                continue
            # Owner rule (2026-09-27): recruit only when the soldiers reached
            # their chapter standard and the fee plus necessary reservations is still left.
            floor = _recruit_cash_floor(shop)
            if (type(gold) is not int or (not shop.get('recruit_priority') and shop.get('soldiers', 0) < soldier_enough(mem)
                    and not _soldiers_enough(mem, shop, screen.header))
                    or floor is None or gold < floor):
                house_repair = _house_repair_reserve(shop)
                if (shop.get('recruit_priority') and type(gold) is int
                        and house_repair is not None
                        and gold >= RECRUIT_COST + house_repair
                        and shop.get('egg') in ('pending', 'check')):
                    # g498: estimate 150G, actual recovery only 50G; the
                    # early check must not permanently skip recruitment.
                    if not shop.get('recruit_deferred_egg'):
                        shop['recruit_deferred_egg'] = True
                        _record(mem, 'recruit_deferred_egg', month=shop.get('key'),
                                observed_metric={'gold': gold, 'egg_reserve': shop.get('reserve')},
                                reason='卵回復費は見積もりのため、回復後の実残金で募集を再判定する')
                    continue
                shop[sub] = 'skipped'
                _record(mem, 'recruit_skip', month=shop.get('key'), gold=gold,
                        observed_metric={'soldiers': shop.get('soldiers'), 'gold': gold},
                        reason=('募集費と卵回復・修理の予約が足りないため資金を温存して次月へ待つ'
                                if shop.get('recruit_priority') else
                                '必要な兵士の補充と他の必要予約の後に募集費が残っていないため将軍を募集しない'))
                goals.note_attempt(mem, 'recruit', 'skipped')
                continue
        elif (type(gold) is not int or hero_repair_invalid
              or gold < cost + hero_repair):
            shop[sub] = 'skipped'
            _record(mem, 'egg_recover_skip', month=shop.get('key'), gold=gold,
                    reason='所持金が卵の回復費に足りないため見送る')
            goals.note_attempt(mem, 'egg_recover', 'skipped')
            continue
        move = _month_menu_move(screen, mem, label)
        opened = _month_opened(move, mem, label)
        if isinstance(move, list) and not opened:
            return move
        if opened:
            shop[sub] = 'opened'
            if sub == 'recruit':
                shop.pop('recruit_menu_wait', None)
            elif sub == 'egg':
                shop.pop('egg_menu_wait', None)
            _flow(mem)['month_sub'] = {'kind': sub, 'gold_before': gold, 'presses': 0, 'key': shop.get('key'),
                                'left_menu': False}
            if sub == 'recruit':
                _flow(mem)['month_sub']['generals_before'] = sorted({
                    g for gs in (_world(mem).get('garrison') or {}).values() for g in gs or ()})
            _record(mem, 'month_sub_open', month=shop.get('key'), gold=gold, choice=label,
                    reason=f'{label}を選択')
            return move if isinstance(move, list) else [pad('a')]
        if move is None:
            if sub == 'egg' and (shop.get('egg_before_recruit') or shop.get('egg_priority')):
                waits = int(shop.get('egg_menu_wait') or 0) + 1
                shop['egg_menu_wait'] = waits
                if waits <= 6:
                    if waits == 1:
                        _record(mem, 'egg_recover_menu_wait', month=shop.get('key'),
                                observed_metric={'waits': waits},
                                reason='卵回復欄の一時的な未読で当月の回復を打ち切らず、有限回だけ再観測する')
                    return []  # a blinking/unread hand is not an absent recovery menu
                shop[sub] = 'unverified' if shop.get('egg_before_recruit') else 'skipped'
                _record(mem, 'egg_recover_menu_unconfirmed', month=shop.get('key'),
                        observed_metric={'waits': waits, 'terminal': shop[sub]},
                        reason=('回復欄・カーソルを有限回待っても読めないため回復を未確認とし募集を行わない'
                                if shop.get('egg_before_recruit') else
                                '回復欄・カーソルを有限回待っても読めないため当月の回復を見送り、回復費を兵士・切り札へ使わない'))
                continue
            if sub == 'recruit' and shop.get('recruit_priority'):
                # g508 1-8: the first menu/cursor reading was incomplete;
                # skipping immediately sent all optional money to soldiers.
                waits = int(shop.get('recruit_menu_wait') or 0) + 1
                shop['recruit_menu_wait'] = waits
                if waits <= 6:
                    if waits == 1:
                        _record(mem, 'recruit_menu_wait', month=shop.get('key'),
                                reason='将軍不足時の募集欄・カーソルを有限回待ち、兵士補充を先に始めない')
                    return []
                shop[sub] = 'unverified'
                _record(mem, 'recruit_menu_unconfirmed', month=shop.get('key'),
                        observed_metric={'waits': waits},
                        reason='募集欄を有限回待っても読めないため実行を未確認とし、募集費は温存する')
                continue
            shop[sub] = 'skipped'
            _record(mem, 'situation_held', screen=screen.kind, choice=label,
                    reason=f'月一メニューに{label}が読めないため見送る')
            continue
        if sub == 'recruit':
            shop.pop('recruit_menu_wait', None)
        elif sub == 'egg':
            shop.pop('egg_menu_wait', None)
        return [move]
    if recruit_only or egg_only or shop.get('cards_held'):
        return None
    return _month_chikujou(screen, mem, shop)
CHIKUJOU_SUB_LIMIT = 64        # bounded castle navigation, quote, result and return
CHIKUJOU_WAIT_LIMIT = 6        # no repeated A while a selection/result frame persists
CHIKUJOU_MENU_WAIT = 3         # month-menu frames re-read before giving up ちくじょう
CHIKUJOU_AFFORDABILITY_WAIT = 3  # transient unread gold/reserve frames before a safe skip
CHIKUJOU_SCROLL_SCHEMA = 3     # v3 keeps the chosen scan direction until a physical end probe
CHIKUJOU_SCROLL_RECOVER_WAIT = 2  # inputless observations before retrying a dead scroll episode


LEVEL_SCAN_WAIT = 4  # bounded wait for the country-status visit


def _await_level_scan(mem, shop):
    """Hold the month open briefly so the country-status level can be read.

    Issue #3011 (owner): 半熟レベル14以上では半熟値を稼ぐ行為を控える。その
    判定には当月の観測値が要るため、購入を終えた月イチメニューは国の
    ステータス確認（house.step の月次訪問）の開始を有限回だけ待つ。訪問が
    既に走った月は再待機しない。
    """
    if _flow(mem).get('month_sub') or _flow(mem).get('house'):
        return False
    scope = [mem.get('chapter'), mem.get('month')]
    from .house import _level_given_up
    if (mem.get('hanjuku_level_seen') or {}).get('scope') == scope or _level_given_up(mem):
        return False
    attempts = mem.get('recruit_month_scan_attempts') or {}
    if attempts.get('scope') == scope and attempts.get('count', 0) >= 2:
        return False   # the month's visit budget is already spent
    waits = int(shop.get('level_scan_wait') or 0)
    if waits >= LEVEL_SCAN_WAIT:
        return False
    shop['level_scan_wait'] = waits + 1
    if waits == 0:
        _record(mem, 'month_level_scan_wait', month=shop.get('key'),
                reason='半熟レベル未読のため、月一メニューを閉じる前に国のステータス確認の開始を短く待つ')
    return True


def _chikujou_castle_key(name):
    """Fold width variants for display matching; keep catalog labels as state."""
    return ''.join(unicodedata.normalize('NFKC', name or '').split())


def _chikujou_name_labels(chapter):
    """Map folded native labels to catalog-facing labels; reject ambiguous maps."""
    labels = {}
    for castle in chart.CASTLE_NAMES.get(chapter or 1, ()):
        label = STATUS_NAMES.get(castle, castle)
        key = _chikujou_castle_key(label)
        if not key or key in labels:
            return None
        labels[key] = label
    return labels


def _chikujou_list_rows(screen, chapter):
    labels = _chikujou_name_labels(chapter)
    if labels is None:
        return None
    rows = sorted((x, y, word) for x, y, word in _options(screen)
                  if _chikujou_castle_key(word) in labels)
    return labels, rows


def _chikujou_screen_label(screen, name, chapter):
    """Return the unique native spelling for a catalog candidate, if visible."""
    labels = _chikujou_name_labels(chapter)
    key = _chikujou_castle_key(name)
    if labels is None or key not in labels:
        return None
    matches = [word for _, _, word in _options(screen) if _chikujou_castle_key(word) == key]
    return matches[0] if len(matches) == 1 else None


def _chikujou_text_has_castle(text, name, suffix):
    return _chikujou_castle_key(f'{name}{suffix}') in _chikujou_castle_key(text)


def _chikujou_scan_direction(labels, rows, names, current):
    """Choose the direction of the nearest remaining castle row.

    The visible four rows are not guaranteed to be a contiguous slice of the
    chapter catalog (docich#5803). A remaining catalog index between the
    visible extremes therefore is not proof that the row is inside the
    window; choose the nearer window edge for such an interior candidate
    instead of treating it as already covered.
    """
    order = {key: index for index, key in enumerate(labels)}
    visible = [order[key] for _, _, word in rows
               if (key := _chikujou_castle_key(word)) in order]
    remaining = [order[key] for name in names or ()
                 if (key := _chikujou_castle_key(name)) in order]
    if not visible or not remaining:
        return current if current in ('up', 'down') else 'down'
    low, high = min(visible), max(visible)
    above = [index for index in remaining if index < low]
    below = [index for index in remaining if index > high]
    inside = [index for index in remaining if low < index < high]
    if current == 'up' and above:
        return 'up'
    if current == 'down' and below:
        return 'down'
    if above and below:
        up_distance = min(low - index for index in above)
        down_distance = min(index - high for index in below)
        return 'up' if up_distance < down_distance else 'down'
    if above:
        return 'up'
    if below:
        return 'down'
    if inside:
        up_distance = min(index - low for index in inside)
        down_distance = min(high - index for index in inside)
        if up_distance < down_distance:
            return 'up'
        if down_distance < up_distance:
            return 'down'
    return current if current in ('up', 'down') else 'down'


def _chikujou_opposite(direction):
    return 'up' if direction == 'down' else 'down'


def _chikujou_interior_catalog_candidate(labels, rows, names):
    """Whether a hidden candidate contradicts the contiguous-window position model."""
    order = {key: index for index, key in enumerate(labels)}
    visible = [order[key] for _, _, word in rows
               if (key := _chikujou_castle_key(word)) in order]
    remaining = [order[key] for name in names or ()
                 if (key := _chikujou_castle_key(name)) in order]
    if not visible:
        return False
    low, high = min(visible), max(visible)
    return any(low < index < high for index in remaining)


def _chikujou_list_members(mem):
    """Every owned castle label that can occupy a build-list row."""
    chapter = mem.get('chapter') or 1
    owned = _owned(mem)
    if mem.get('home_lost'):
        owned.discard(chart.home_castle(chapter))
    return [STATUS_NAMES.get(castle, castle)
            for castle in chart.CASTLE_NAMES.get(chapter, ())
            if castle in owned]


def _chikujou_catalog_end(labels, rows, cur, direction, members=None):
    """Whether the cursor is at the provable list end in this direction.

    The building list shows owned castles only, so its practical end is the
    extreme *member* row, not the chapter catalog's first/last ordinary row.
    ``members`` is the castle-label candidate set for that owned list; when it
    is omitted the older catalog-boundary rule is kept for direct callers.
    """
    keys = list(labels or ())
    if not keys or cur not in rows or len(rows) != 4:
        return False
    order = {key: index for index, key in enumerate(keys)}
    if members is not None:
        member_keys = {_chikujou_castle_key(name) for name in members}
        indices = [order[key] for key in member_keys if key in order]
        if not indices:
            return False
        if direction == 'up':
            boundary = keys[min(indices)]
            return cur == rows[0] and _chikujou_castle_key(rows[0][2]) == boundary
        if direction == 'down':
            boundary = keys[max(indices)]
            return cur == rows[-1] and _chikujou_castle_key(rows[-1][2]) == boundary
        return False
    if direction == 'up':
        return cur == rows[0] and _chikujou_castle_key(rows[0][2]) == keys[0]
    if direction == 'down':
        # The last catalog entry is the boss site (「ボス」/chapter 1's
        # けっかい), which never appears in the monthly building list. The
        # provable downward end is the last ordinary castle instead.
        end_key = keys[-2] if len(keys) > 1 else keys[-1]
        return cur == rows[-1] and _chikujou_castle_key(rows[-1][2]) == end_key
    return False


def _store_chikujou_hold(mem, sub, deviation_reason, metric, reason):
    """Keep the latest same-month build hold after the observation buffer resets."""
    shop = mem.get('shop')
    month = sub.get('key') if isinstance(sub, dict) else None
    if (not isinstance(shop, dict) or not isinstance(metric, dict)
            or (month is not None and shop.get('key') not in (None, month))):
        return
    hold = {'month': month or shop.get('key'),
            'deviation_reason': deviation_reason, 'reason': reason}
    for key in ('castle', 'scrolls', 'stalled', 'stage', 'screen_kind',
                'selected', 'direction', 'mode'):
        value = metric.get(key)
        if type(value) in (int, str):
            hold[key] = value
    for key in ('visible', 'seen', 'missing', 'unseen'):
        value = metric.get(key)
        if isinstance(value, list):
            hold[key] = [item for item in value if isinstance(item, str)][:16]
    shop['chikujou_last_hold'] = hold


def _record_chikujou_hold(mem, sub, deviation_reason, observed_metric, reason):
    metric = dict(observed_metric or {})
    _store_chikujou_hold(mem, sub, deviation_reason, metric, reason)
    return _record(mem, 'chikujou_held', month=sub.get('key'), deviation_reason=deviation_reason,
                   observed_metric=metric, reason=reason)


def _clear_chikujou_scroll_hold(mem, sub):
    shop = mem.get('shop')
    hold = shop.get('chikujou_last_hold') if isinstance(shop, dict) else None
    if (isinstance(hold, dict) and hold.get('month') in (None, sub.get('key'))
            and str(hold.get('deviation_reason') or '').startswith('castle_scroll')):
        shop.pop('chikujou_last_hold', None)


CHIKUJOU_UNSEEN_LIMIT = 12


def _chikujou_unseen_ledger(mem):
    ledger = _world(mem).get('chikujou_unseen')
    if not isinstance(ledger, dict):
        ledger = {}
        _world(mem)['chikujou_unseen'] = ledger
    return ledger


def _note_chikujou_unseen(mem, sub, names, state):
    """Ledger candidates whose row never appeared during an exhaustive scan.

    The entry is evidence for the next audit and for map re-observation; it
    never authorizes skipping the castle by itself. Rows seen later clear the
    mark, and castles that leave the candidate set drop out.
    """
    seen = {_chikujou_castle_key(name) for name in (state.get('seen_keys') or [])}
    unseen = [name for name in names or ()
              if isinstance(name, str) and _chikujou_castle_key(name) not in seen]
    ledger = _chikujou_unseen_ledger(mem)
    current = {_chikujou_castle_key(name) for name in _chikujou_candidates(mem)}
    for key in list(ledger):
        if key in seen or key not in current:
            ledger.pop(key, None)
    tick = mem.get('tick')
    for name in unseen[:CHIKUJOU_UNSEEN_LIMIT]:
        key = _chikujou_castle_key(name)
        entry = ledger.get(key) if isinstance(ledger.get(key), dict) else {}
        entry.update(castle=name, month=sub.get('key'),
                     tick=tick if type(tick) is int else None,
                     count=int(entry.get('count') or 0) + 1,
                     scrolls=int(state.get('presses') or 0))
        ledger[key] = entry
    while len(ledger) > CHIKUJOU_UNSEEN_LIMIT:
        ledger.pop(next(iter(ledger)), None)
    if unseen:
        _record(mem, 'chikujou_unseen', month=sub.get('key'),
                observed_metric={'castles': unseen[:8], 'count': len(unseen),
                                 'ledger': len(ledger)},
                reason='築城一覧を端まで走査しても候補行を確認できない城を一覧未出現として記録し、所有・在城・レベルの再観測へ残す')
    return unseen


def _chikujou_wait(screen, mem, sub, reason, extra_metric=None):
    sub['build_wait'] = int(sub.get('build_wait') or 0) + 1
    if sub['build_wait'] < CHIKUJOU_WAIT_LIMIT:
        return []
    sub['declined'] = True
    sub['aborted'] = True
    metric = {'castle': sub.get('chosen'), 'text': screen.text[-60:],
              'screen_kind': screen.kind}
    if isinstance(extra_metric, dict):
        for key, value in extra_metric.items():
            if key not in metric and value is not None:
                metric[key] = value
    _record_chikujou_hold(mem, sub, reason, metric,
                          '築城の画面遷移を有限回待っても確認できないため、追加確定せずBで戻る')
    return [pad('b')]


def _chikujou_unread_metric(screen, sub, rows=None, names=None):
    """Evidence for a ``castle_list_unread`` hold (docich#6049).

    The hold fires both when the list cannot be parsed at all and when it
    parses but fails the four-row invariant; keep what the screen actually
    showed (visible row names, scroll progress, still-missing candidates)
    so the month audit can tell those apart instead of seeing an empty hold.
    """
    metric = {}
    state = sub.get('build_scroll')
    if isinstance(state, dict):
        presses = state.get('presses')
        if type(presses) is int:
            metric['scrolls'] = presses
        seen = state.get('seen')
        if isinstance(seen, list):
            metric['seen'] = [item for item in seen if isinstance(item, str)][:16]
        seen_keys = state.get('seen_keys')
        if names and isinstance(seen_keys, list):
            keys = {_chikujou_castle_key(key) for key in seen_keys
                    if isinstance(key, str)}
            metric['missing'] = [name for name in names
                                 if isinstance(name, str)
                                 and _chikujou_castle_key(name) not in keys][:8]
    if rows:
        metric['visible'] = [row[2] for row in rows][:4]
        cur = _current(screen)
        if cur in rows:
            metric['selected'] = cur[2]
    return metric


def _chikujou_scroll_abort_state(state):
    """Bounded snapshot of the castle-list scan for a ``month_sub_abort``.

    docich#6234: a chikujou sub can hit ``CHIKUJOU_SUB_LIMIT`` while an
    affordable untried castle remains buildable; the abort record kept only
    the screen tail, so a direction oscillation and a label-match failure
    could not be told apart. Snapshot the ``build_scroll`` state that
    ``_chikujou_scroll`` maintains; ``None`` when the scan never ran.
    """
    if not isinstance(state, dict):
        return None
    snapshot = {}
    for key in ('direction', 'mode'):
        value = state.get(key)
        if isinstance(value, str):
            snapshot[key] = value
    for key in ('presses', 'same', 'since_new_row', 'input_episodes', 'wait'):
        value = state.get(key)
        if type(value) is int:
            snapshot[key] = value
    for key in ('end_down', 'end_up', 'catalog_unreliable'):
        value = state.get(key)
        if type(value) is bool:
            snapshot[key] = value
    for key in ('seen_keys', 'seen'):
        value = state.get(key)
        if isinstance(value, list):
            snapshot[key] = [item for item in value
                             if isinstance(item, (str, int))][:16]
    return snapshot


def _copy_chikujou_scroll_state(value):
    """Carry the month-long castle-row scan across continuations of one list."""
    if not isinstance(value, dict):
        return None
    copied = dict(value)
    for key in ('seen_keys', 'seen'):
        if isinstance(value.get(key), list):
            copied[key] = list(value[key])
    return copied


CHIKUJOU_DEFER_LIMIT = 2   # 月内で築城探索を出撃へ譲る回数の上限(owner 2026-11-27 #5733)


def _chikujou_scroll(screen, mem, sub, names=None):
    """Reveal off-screen holdings in the observed four-row castle list.

    g684: all four visible castles were already tried, but ゴーメン and
    スペンソニア remained below them. A repeated window is not proof that the
    untried rows are absent: the scan probes the reverse direction, treats only
    a provable catalog boundary as an end, waits out a dead input episode, and
    stops only after an end-to-end sweep or a full cycle with no new row.
    Selection/confirmation still requires the row itself.
    """
    chapter = mem.get('chapter') or 1
    resolved = _chikujou_list_rows(screen, chapter)
    if resolved is None:
        return _chikujou_wait(screen, mem, sub, 'castle_list_unread',
                              _chikujou_unread_metric(screen, sub, names=names))
    labels, rows = resolved
    cur = _current(screen)
    if (len(rows) != 4 or len({_chikujou_castle_key(r[2]) for r in rows}) != 4
            or len({r[0] for r in rows}) != 1
            or any(b[1] - a[1] != 16 for a, b in zip(rows, rows[1:]))
            or cur not in rows):
        return _chikujou_wait(screen, mem, sub, 'castle_list_unread',
                              _chikujou_unread_metric(screen, sub, rows=rows,
                                                      names=names))
    if names is None:
        tried = set(sub.get('rows_tried') or [])
        tried.update((mem.get('shop') or {}).get('chikujou_tried') or [])
        names = [c for c in _chikujou_candidates(mem) if c not in tried]
    signature = [list(r) for r in rows] + [list(cur)]
    state = sub.setdefault('build_scroll', {})
    direction = _chikujou_scan_direction(labels, rows, names, state.get('direction'))
    if state.get('schema') != CHIKUJOU_SCROLL_SCHEMA:
        # Keep the press count across the schema change: the launch-pending
        # deferral (owner 2026-11-27, #5696/#5702) fires after one press, and
        # a sub that already pressed must not lose that count to the migration.
        presses = int(state.get('presses') or 0)
        state.clear()
        state.update(schema=CHIKUJOU_SCROLL_SCHEMA, signature=None, direction=direction,
                     mode='scan', same=0, presses=presses, since_new_row=0, input_episodes=0,
                     end_down=False, end_up=False, seen_keys=[], seen=[], wait=0,
                     catalog_unreliable=False)
    seen_keys = state.get('seen_keys')
    if not isinstance(seen_keys, list):
        seen_keys = state['seen_keys'] = []
    visible_keys = [_chikujou_castle_key(r[2]) for r in rows]
    new_keys = [key for key in visible_keys if key and key not in seen_keys]
    if new_keys:
        seen_keys.extend(new_keys)
    state['seen'] = [labels.get(key, key) for key in seen_keys]
    changed = state.get('signature') is not None and state.get('signature') != signature
    if changed:
        _clear_chikujou_scroll_hold(mem, sub)
        state['input_episodes'] = 0
        if state.get('mode') == 'probe':
            probe = state.get('probe_direction')
            if probe in ('up', 'down'):
                state['direction'] = probe
            state['mode'] = 'scan'
            state['wait'] = 0
        elif state.get('mode') == 'wait':
            state['mode'] = 'scan'
            state['wait'] = 0
        state['same'] = 0
        state['since_new_row'] = (0 if new_keys else int(state.get('since_new_row') or 0) + 1)
    elif state.get('signature') is not None:
        state['same'] = int(state.get('same') or 0) + 1
    if _chikujou_interior_catalog_candidate(labels, rows, names):
        state['catalog_unreliable'] = True
    desired = _chikujou_scan_direction(labels, rows, names, state.get('direction'))
    if (state.get('mode') == 'scan' and desired != state.get('direction')
            and (int(state.get('presses') or 0) == 0 or not state.get('catalog_unreliable'))):
        # Catalog positions are a heuristic until an interior hidden candidate
        # contradicts them. After that, reversing on each reclassification can
        # oscillate around the row; keep the committed direction until an input
        # stall proves a physical end and the reverse probe runs (docich#5803).
        state['direction'] = desired
        state['same'] = 0
    unseen = [name for name in names or ()
              if isinstance(name, str)
              and _chikujou_castle_key(name) not in set(seen_keys)]
    metric = {'visible': [r[2] for r in rows], 'selected': cur[2],
              'direction': state.get('direction'), 'mode': state.get('mode'),
              'seen': list(state.get('seen') or []), 'missing': list(names or [])[:8],
              'unseen': unseen[:8], 'screen_kind': screen.kind}
    # owner 2026-11-27 (#5696/#5702): 出撃の開始から発射確認までの間は、築城一覧の
    # 探索を1回で打ち切って月一メニューを閉じ、発射確認へ時間を回す。
    launch_step = active_sortie_launch_priority(mem)
    # owner 2026-11-27 (#5733): 発射待ちのたびに築城を打ち切ると、出撃の多い月に
    # 「築城可能なまま月一終了」になる。月内の打ち切り回数に上限を置き、超えたら
    # 通常どおり築城一覧を探索する。
    defer_key = [mem.get('chapter'), mem.get('month')]
    defer_state = mem.get('chikujou_defer') if isinstance(mem.get('chikujou_defer'), dict) else {}
    if defer_state.get('key') != defer_key:
        defer_state = {'key': defer_key, 'count': 0}
    if (launch_step and int(state.get('presses') or 0) >= 1
            and int(defer_state.get('count') or 0) < CHIKUJOU_DEFER_LIMIT):
        defer_state['count'] = int(defer_state.get('count') or 0) + 1
        mem['chikujou_defer'] = defer_state
        sub['declined'] = True
        sub['aborted'] = True
        sub['sortie_deferred'] = True
        _record(mem, 'chikujou_deferred_sortie', month=sub.get('key'),
                observed_metric={'visible': [r[2] for r in rows],
                                 'scrolls': int(state.get('presses') or 0),
                                 'step': launch_step,
                                 'deferrals': defer_state['count']},
                reason='出撃の開始から発射確認までのため、築城一覧の探索を打ち切る')
        return [pad('b')]
    if (state.get('end_down') and state.get('end_up')
            or int(state.get('since_new_row') or 0) >= len(labels) + 4):
        sub['declined'] = True
        sub['aborted'] = True
        state['signature'] = signature
        metric.update(scrolls=int(state.get('presses') or 0), stalled=int(state.get('same') or 0),
                      text=screen.text[-60:])
        _record_chikujou_hold(mem, sub, 'castle_scan_exhausted', metric,
                              '築城一覧を端まで往復しても未試行候補行を確認できないため、城を推測して確定せず戻る')
        _note_chikujou_unseen(mem, sub, names, state)
        return [pad('b')]
    if state.get('mode') == 'wait':
        if not changed:
            wait = int(state.get('wait') or 0) + 1
            state['wait'] = wait
            if wait < CHIKUJOU_SCROLL_RECOVER_WAIT:
                state['signature'] = signature
                return []
        state['mode'] = 'scan'
        state['same'] = 0
        state['wait'] = 0
    if state.get('mode') == 'probe':
        probe = state.get('probe_direction') or _chikujou_opposite(state.get('direction'))
        if int(state.get('same') or 0) >= MENU_NAV_PRESS_LIMIT:
            state['mode'] = 'wait'
            state['wait'] = 0
            state['same'] = 0
            state['input_episodes'] = int(state.get('input_episodes') or 0) + 1
            metric.update(scrolls=int(state.get('presses') or 0), stalled=MENU_NAV_PRESS_LIMIT,
                          input_episodes=state['input_episodes'])
            _store_chikujou_hold(mem, sub, 'castle_scroll_input_stalled', metric,
                                 '築城一覧の逆方向確認も動かないため、入力の回復を待って走査を継続する')
            _record(mem, 'chikujou_scroll_stalled', month=sub.get('key'),
                    deviation_reason='castle_scroll_input_stalled', observed_metric=metric,
                    reason='築城一覧の逆方向確認も動かないため、確定せず入力の回復を待って走査を継続する')
            state['signature'] = signature
            return []
        action = probe
    elif int(state.get('same') or 0) >= MENU_NAV_PRESS_LIMIT:
        current = state.get('direction') if state.get('direction') in ('up', 'down') else 'down'
        if _chikujou_catalog_end(labels, rows, cur, current,
                                 members=_chikujou_list_members(mem)):
            state[f'end_{current}'] = True
        probe = _chikujou_opposite(current)
        state['mode'] = 'probe'
        state['probe_direction'] = probe
        state['same'] = 0
        action = probe
    else:
        action = state.get('direction') if state.get('direction') in ('up', 'down') else 'down'
    presses = int(state.get('presses') or 0) + 1
    state.update(signature=signature, presses=presses)
    sub['build_wait'] = 0
    metric.update(scrolls=presses, stalled=int(state.get('same') or 0), action=action)
    _record(mem, 'chikujou_scroll', month=sub.get('key'),
            observed_metric=metric,
            reason='未試行の所有城が画面外に残るため、4行の築城一覧を上下へ送って確認する')
    return [pad(action)]


def _month_chikujou(screen, mem, shop):
    """Owner (2026-09-29): with money to spare, ちくじょう raises a castle's level.

    wikiwiki 城: a defender's egg monster gains +level defense and speed and a
    defending general +level charge speed. Measured (isolated probe, chapter
    2): ちくじょう lists our castles (the first row is the home castle),
    「NGかかりますがよろしいですかな」 asks うむッ!/いかんッ!. gcgx info.html:
    one level per castle per month. Owner (2026-10-04): upgrade other holdings
    too when affordable. Verify each result and actual debit in the native
    castle list, then continue without closing it when another castle is affordable.
    """
    from ..os_layer.roster import run_identity
    if shop.get('chikujou') != 'check':
        return None
    # A refused list is stable while the castle set holds: the refusal was
    # observed with this exact candidate list (live g1190 ch9: identical
    # refusal text for 20+ months). Reopening cost ~6 s plus two
    # chikujou_leftover records. Retry when the candidates change and every
    # third month anyway, so a transient cause is rediscovered bounded-late.
    refused = mem.get('chikujou_refused') or {}
    if (refused.get('castles') == sorted(_chikujou_candidates(mem))
            and int(refused.get('skips') or 0) < 2):
        refused['skips'] = int(refused.get('skips') or 0) + 1
        shop['chikujou'] = 'skipped'
        return None
    tried = shop.setdefault('chikujou_tried', [])
    if not any(c not in tried for c in _chikujou_candidates(mem)):
        shop['chikujou'] = 'done' if shop.get('chikujou_upgrades') else 'skipped'
        return None
    gold = (screen.header or {}).get('gold')
    reserve = _chikujou_reserve(mem, shop)
    gold_readable = type(gold) is int and gold >= 0
    reserve_readable = type(reserve) is int and reserve >= 0
    if not gold_readable or not reserve_readable:
        previous = shop.get('chikujou_affordability_wait')
        waits = (min(previous + 1, CHIKUJOU_AFFORDABILITY_WAIT + 1)
                 if type(previous) is int and previous >= 0 else 1)
        shop['chikujou_affordability_wait'] = waits
        observed = {
            'waits': waits,
            'gold': gold if gold_readable else None,
            'reserve': reserve if reserve_readable else None,
            'gold_readable': gold_readable,
            'reserve_readable': reserve_readable,
            'header_readable': screen.header is not None,
            'screen': screen.kind,
        }
        if waits <= CHIKUJOU_AFFORDABILITY_WAIT:
            _record(mem, 'chikujou_affordability_wait', month=shop.get('key'),
                    observed_metric=observed,
                    reason='所持金または必要予約を一時的に読めないため、築城の可否を決めず有限回再観測する')
            return []
        shop['chikujou'] = 'unverified'
        observed['skipped'] = True
        _record(mem, 'chikujou_affordability_unverified', month=shop.get('key'),
                observed_metric=observed,
                deviation_reason=('month_header_unreadable' if screen.header is None
                                  else 'affordability_unreadable'),
                reason='所持金または必要予約を有限回待っても読めないため、支出せず当月の築城可否を未確認で閉じる')
        return None
    shop.pop('chikujou_affordability_wait', None)
    if not _chikujou_affordable(gold, reserve):
        # Keep the row open: a reserve released later in this same menu (an
        # egg/recruit skip, a repair deferral, a completed roster) frees the
        # build margin, so affordability is re-evaluated every observation.
        # Record each newly failing (gold, reserve) pair on the shop and in
        # the decision log, so the month audit names why the month ended
        # unbuilt instead of filing a reason-less chikujou_available_at_end
        # (docich#5163, #5186, #5195, #5200, #5201).
        last = shop.get('chikujou_last_eval')
        if not (isinstance(last, dict) and last.get('gold') == gold
                and last.get('reserve') == reserve):
            shop['chikujou_last_eval'] = {'month': shop.get('key'), 'gold': gold,
                                          'reserve': reserve, 'affordable': False}
            _record(mem, 'month_chikujou_skipped', month=shop.get('key'), gold=gold,
                    observed_metric={'reserve': reserve, 'gold': gold,
                                     'upgrades': len(shop.get('chikujou_upgrades') or [])},
                    deviation_reason='reserve_unsettled' if reserve is None else None,
                    reason=('必要費の予約額が未確定のため築城に回せる余剰を判定できず、当月の築城を保留する'
                            if reserve is None else
                            '必要資金の予約を残すと築城費が足りないため、余剰が出るまで築城を見送る'))
        return None
    shop['chikujou_last_eval'] = {'month': shop.get('key'), 'gold': gold,
                                  'reserve': reserve, 'affordable': True}
    # Bounded like every other month row (g684 2-8 14:52: a soldier-count
    # dialogue stayed in front of the menu and the unguarded walk pressed
    # down at an unmoving hand every observation).
    move = _month_menu_move(screen, mem, 'ちくじょう')
    opened = _month_opened(move, mem, 'ちくじょう')
    if isinstance(move, list) and not opened:
        return move
    if move is None:
        # The month menu can be unreadable for a frame or two while the
        # month's earlier purchases settle. Closing ちくじょう on the first
        # unread frame spent the month's only build slot silently: live g1190
        # ch1 9-1 (docich#5076) ended with every castle still buildable, no
        # ちくじょう record at all and the audit reason empty. Re-read the
        # menu a bounded number of times instead, then record why the month
        # ended without building so the next audit names the cause.
        waits = int(shop.get('chikujou_menu_wait') or 0) + 1
        shop['chikujou_menu_wait'] = waits
        if waits <= CHIKUJOU_MENU_WAIT:
            _record(mem, 'chikujou_menu_unreadable', month=shop.get('key'),
                    observed_metric={'waits': waits, 'gold': gold, 'reserve': reserve,
                                     'screen': screen.kind,
                                     'options': [word for _, _, word in _options(screen)][:8]},
                    reason='月メニューのちくじょう行を読めないため、当月の築城を閉じずに再観測する')
            return []
        shop['chikujou'] = 'skipped'
        _record(mem, 'chikujou_menu_unreadable', month=shop.get('key'),
                observed_metric={'waits': waits, 'gold': gold, 'reserve': reserve,
                                 'screen': screen.kind, 'skipped': True,
                                 'options': [word for _, _, word in _options(screen)][:8]},
                deviation_reason='menu_row_unreadable',
                reason='有限回待ってもちくじょう行を読めないため、当月は築城せずに月を終える')
        return None
    if not opened:
        return [move]
    shop['chikujou'] = 'opened'
    _flow(mem)['month_sub'] = {'kind': 'chikujou', 'gold_before': gold, 'presses': 0, 'key': shop.get('key'),
                        'left_menu': False, 'chikujou_version': 2, 'rows_tried': list(tried),
                        'chikujou_identity': run_identity(mem.get('_run_identity')),
                        'chikujou_chapter': mem.get('chapter')}
    _note_month_sub_open(mem)
    _record(mem, 'month_sub_open', month=shop.get('key'), gold=gold, choice='ちくじょう',
            observed_metric={'reserve': reserve, 'tried': list(tried)},
            reason='必要資金を残して、当月まだ増築していない所有城の防衛力を上げる')
    return move if isinstance(move, list) else [pad('a')]


def _chikujou_visible_maxed(screen, mem):
    """Read level 5 only from this native castle-list window, never a saved cap."""
    options = _options(screen)
    resolved = _chikujou_list_rows(screen, mem.get('chapter') or 1)
    if resolved is None:
        return []
    labels, rows = resolved
    if (not 1 <= len(rows) <= 4
            or len({_chikujou_castle_key(r[2]) for r in rows}) != len(rows)
            or any(x != 168 or y != 39 + i * 16 for i, (x, y, _) in enumerate(rows))
            or _current(screen) not in rows):
        return []
    levels = []
    for _, y, name in rows:
        values = [word for x, row_y, word in options if x == 232 and row_y == y]
        if len(values) != 1 or values[0] not in ('1', '2', '3', '4', '5'):
            return []
        if values[0] == '5':
            levels.append(labels[_chikujou_castle_key(name)])
    return levels


def _chikujou_continue_list(screen, mem, sub):
    """Continue only after this castle's result and exact native-list debit."""
    from ..os_layer.roster import run_identity
    shop = mem.get('shop') or {}
    identity = run_identity(mem.get('_run_identity'))
    key = sub.get('key')
    header = screen.header or {}
    resolved = _chikujou_list_rows(screen, mem.get('chapter') or 1)
    if resolved is None:
        return None
    _, rows = resolved
    if (identity is None or identity != run_identity(sub.get('chikujou_identity'))
            or sub.get('chikujou_chapter') != mem.get('chapter')
            or key is None or key != mem.get('month') or key != shop.get('key')
            or any(type(header.get(k)) is not int for k in ('year', 'month', 'gold'))
            or _month_key(header) != key or sub.get('payment_interrupted')
            or 'ぞうちくなさいます' not in screen.text
            or screen.has('うむッ') or screen.has('いかんッ')
            or not 1 <= len(rows) <= 4
            or len({_chikujou_castle_key(r[2]) for r in rows}) != len(rows)
            or any(x != 168 or y != 39 + i * 16 for i, (x, y, _) in enumerate(rows))
            or _current(screen) not in rows):
        return None
    cost, before, gold = sub.get('quoted_cost'), sub.get('confirm_gold'), header['gold']
    if not (sub.get('confirm_sent') and sub.get('upgraded') and sub.get('chosen')
            and type(cost) is int and cost >= 0 and type(before) is int and before - gold == cost):
        return _chikujou_wait(screen, mem, sub, 'list_payment_unconfirmed')
    tried = set(sub.get('rows_tried') or []) | set(shop.get('chikujou_tried') or []) | {sub['chosen']}
    if (not _chikujou_affordable(gold, _chikujou_reserve(mem, shop))
            or not any(c not in tried for c in _chikujou_candidates(mem))):
        return None  # one final B returns for the existing final receipt
    presses = sub.get('presses', 0)
    sub['receipt_on_list'] = True
    if not _finish_month_sub(screen, mem, shop):
        return []
    if shop.get('chikujou') != 'check':
        return [pad('b')]
    next_sub = {'kind': 'chikujou', 'gold_before': gold, 'presses': presses,
                'key': key, 'left_menu': True, 'chikujou_version': 2,
                'rows_tried': list(shop.get('chikujou_tried') or []),
                'chikujou_identity': identity, 'chikujou_chapter': mem.get('chapter')}
    scroll_state = _copy_chikujou_scroll_state(sub.get('build_scroll'))
    if scroll_state is not None:
        next_sub['build_scroll'] = scroll_state
    shop['chikujou'] = 'opened'
    _flow(mem)['month_sub'] = next_sub
    _record(mem, 'chikujou_continue', month=key,
            observed_metric={'gold': gold, 'tried': next_sub['rows_tried'], 'presses': presses},
            reason='実一覧で増築結果と実費減少を照合したため、月メニューへ戻らず次の城を選ぶ')
    return _chikujou_step(screen, mem, next_sub)


def _chikujou_continue_declined_list(screen, mem, sub):
    """Continue a price-only decline inside the same native castle list.

    No money moved for this row, so an unchanged same-month balance on the
    validated list is the receipt. A fresh sub object is used for the next
    row; this does not count as reopening ちくじょう from the month menu.
    """
    from ..os_layer.roster import run_identity
    shop = mem.get('shop') or {}
    identity = run_identity(mem.get('_run_identity'))
    key = sub.get('key')
    header = screen.header or {}
    resolved = _chikujou_list_rows(screen, mem.get('chapter') or 1)
    if resolved is None:
        return None
    _, rows = resolved
    if (identity is None or identity != run_identity(sub.get('chikujou_identity'))
            or sub.get('chikujou_chapter') != mem.get('chapter')
            or key is None or key != mem.get('month') or key != shop.get('key')
            or any(type(header.get(k)) is not int for k in ('year', 'month', 'gold'))
            or _month_key(header) != key or sub.get('payment_interrupted')
            or sub.get('aborted') or sub.get('stale_month')
            or 'ぞうちくなさいます' not in screen.text
            or screen.has('うむッ') or screen.has('いかんッ')
            or not 1 <= len(rows) <= 4
            or len({_chikujou_castle_key(r[2]) for r in rows}) != len(rows)
            or any(x != 168 or y != 39 + i * 16 for i, (x, y, _) in enumerate(rows))
            or _current(screen) not in rows):
        return None
    chosen = sub.get('chosen')
    before, gold = sub.get('gold_before'), header['gold']
    if not (sub.get('cost_declined') and sub.get('decline_sent') and chosen
            and type(before) is int and gold == before):
        return None
    tried_rows = sub.setdefault('rows_tried', [])
    if chosen not in tried_rows:
        tried_rows.append(chosen)
    tried = set(tried_rows) | set(shop.get('chikujou_tried') or [])
    if (not _chikujou_affordable(gold, _chikujou_reserve(mem, shop))
            or not any(c not in tried for c in _chikujou_candidates(mem))):
        return None
    presses = sub.get('presses', 0)
    sub['receipt_on_list'] = True
    if not _finish_month_sub(screen, mem, shop):
        return []
    if shop.get('chikujou') != 'check':
        return [pad('b')]
    next_sub = {'kind': 'chikujou', 'gold_before': gold, 'presses': presses,
                'key': key, 'left_menu': True, 'chikujou_version': 2,
                'rows_tried': list(shop.get('chikujou_tried') or []),
                'chikujou_identity': identity, 'chikujou_chapter': mem.get('chapter')}
    scroll_state = _copy_chikujou_scroll_state(sub.get('build_scroll'))
    if scroll_state is not None:
        next_sub['build_scroll'] = scroll_state
    shop['chikujou'] = 'opened'
    _flow(mem)['month_sub'] = next_sub
    _record(mem, 'chikujou_decline_continue', month=key,
            observed_metric={'gold': gold, 'tried': next_sub['rows_tried'], 'presses': presses},
            reason='価格見送り後の無支払いを同一一覧で照合したため、月メニューへ戻らず次の城を選ぶ')
    return _chikujou_step(screen, mem, next_sub)


def _chikujou_step(screen, mem, sub):
    from ..os_layer.roster import run_identity
    if (sub.get('chikujou_identity') is not None and (
            run_identity(sub['chikujou_identity']) != run_identity(mem.get('_run_identity'))
            or sub.get('chikujou_chapter') != mem.get('chapter'))):
        sub['declined'] = True
        sub['payment_interrupted'] = True
        return [pad('b')]
    text = screen.text
    header = screen.header or {}
    current = (_month_key(header) if header.get('year') is not None
               and header.get('month') is not None else None)
    key = sub.get('key')
    if key and any(value is not None and value != key for value in
                   (current, mem.get('month'), (mem.get('shop') or {}).get('key'))):
        if not sub.get('stale_month'):
            sub['stale_month'] = True
            _record(mem, 'chikujou_declined', month=key,
                    observed_metric={'current_month': current, 'shop_month': (mem.get('shop') or {}).get('key')},
                    reason='前月の築城状態が残っているため支払いを確定せずBで戻る')
        sub['declined'] = True
        return [pad('b')]
    if sub.get('chikujou_version') != 2:
        # Old memory wrote quoted_cost immediately before A, without a latch.
        # It may already have paid: never reissue that confirmation on hotload.
        sub['chikujou_version'] = 2
        if sub.get('quoted_cost') is not None:
            sub['confirm_sent'] = True
    if sub.get('aborted'):
        return [pad('b')]
    if sub.get('upgraded'):
        if 'になりましたぞ' in text:
            return _chikujou_wait(screen, mem, sub, 'result_frame_unchanged')
        continuation = _chikujou_continue_list(screen, mem, sub)
        return continuation if continuation is not None else [pad('b')]
    if 'になりましたぞ' in text:
        chosen = sub.get('chosen')
        if not (sub.get('confirm_sent') and chosen
                and _chikujou_text_has_castle(text, chosen, 'じょうのレベルが')):
            return _chikujou_wait(screen, mem, sub, 'result_castle_unconfirmed')
        sub['upgraded'] = True
        sub['build_wait'] = 0
        return [pad('a')]
    if sub.get('confirm_sent'):
        # A paid result may have been missed. A readable list permits a safe
        # return for receipt checking, never another selection/confirmation.
        if 'ぞうちくなさいます' in text or 'おかねがたりませんぞ' in text:
            return [pad('b')]
        return _chikujou_wait(screen, mem, sub, 'confirmation_result_unconfirmed')
    if screen.has('うむッ') and screen.has('いかんッ'):
        if sub.get('decline_sent'):
            return [pad('b')]
        # The aggregate joins readable glyphs: an occluded 16G becomes 6G
        # or1G. The native price field is two cells wide from x24/y199 and
        # right-aligned: 16G starts at x24, but 5G is a blank cell then 5 at
        # x32 (g889 live frame). Preserve every raw cell, accept only that
        # one-digit shape, and reject gaps/unknown digits instead of
        # authorizing a false quote.
        rows = [r for r in screen.lines if r.y == 199]
        digits = '0123456789０１２３４５６７８９'
        first = rows[0].cells[0] if len(rows) == 1 and rows[0].cells else None
        quote = (re.fullmatch(r'([0-9０-９]' + ('' if first[0] == 32 else '+') + r')Gかかりますが.*',
                              rows[0].span(24, 176))
                 if first and first[0] in (24, 32) and first[1] in digits else None)
        gold = (screen.header or {}).get('gold')
        cost = int(quote[1].translate(str.maketrans('０１２３４５６７８９', '0123456789'))) if quote else None
        reserve = _chikujou_reserve(mem, mem.get('shop') or {})
        if (sub.get('declined') or cost is None or type(gold) is not int
                or reserve is None or gold - cost < reserve):
            if (not sub.get('declined') and cost is not None and type(gold) is int
                    and reserve is not None and sub.get('chosen')
                    and _chikujou_text_has_castle(text, sub['chosen'], 'じょうですな')):
                sub['cost_declined'] = True  # this castle's price only
            sub['declined'] = True
            move = menu_to(screen, 'いかんッ!')
            actions = menu_confirm_actions(screen, 'いかんッ!', mem, move=move)
            if not sub.get('decline_recorded'):
                sub['decline_recorded'] = True
                _record(mem, 'chikujou_declined', month=key,
                        observed_metric={'cost': cost, 'gold': gold, 'reserve': reserve},
                        reason='築城の実費が不明か必要資金を割るため、支払わず見送る')
            if actions is not None and actions[-1] == pad('a'):
                sub['decline_sent'] = True
            return actions if actions is not None else [pad('b')]
        chosen = sub.get('chosen')
        if not (chosen in _chikujou_candidates(mem)
                and _chikujou_text_has_castle(text, chosen, 'じょうですな')):
            return _chikujou_wait(screen, mem, sub, 'quote_castle_unconfirmed')
        move = menu_to(screen, 'うむッ!')
        actions = menu_confirm_actions(screen, 'うむッ!', mem, move=move)
        if actions is not None and actions[-1] == pad('a'):
            sub['quoted_cost'] = cost
            sub['confirm_gold'] = gold
            sub['confirm_sent'] = True
            sub['build_wait'] = 0
            _record(mem, 'chikujou_confirm', month=key,
                    observed_metric={'castle': chosen, 'cost': cost, 'gold': gold, 'reserve': reserve},
                    reason=f'{chosen}を{cost}Gで増築し、実際の支払いを照合して次の城へ進む')
            return actions
        return actions if actions is not None else _chikujou_wait(screen, mem, sub, 'quote_cursor_unread')
    if sub.get('declined'):
        continuation = _chikujou_continue_declined_list(screen, mem, sub)
        return continuation if continuation is not None else [pad('b')]
    if 'これいじょう' in text or 'しょうぐんがおりませなんだ' in text:
        # A refusal applies to the chosen castle, not every castle. Never
        # infer a permanent level cap (it can also mean upgraded this month).
        chosen = sub.get('chosen')
        if (sub.get('rejected_frame') == text
                and chosen not in _chikujou_visible_maxed(screen, mem)):
            if chosen:
                # Input may not have taken effect yet. Do not attribute the
                # previous castle's unchanged refusal to our next candidate.
                return _chikujou_wait(screen, mem, sub, 'refusal_frame_unchanged')
        elif chosen:
            tried = sub.setdefault('rows_tried', [])
            if chosen not in tried:
                tried.append(chosen)
            if 'しょうぐんがおりませなんだ' in text:
                # Live observation: the chosen castle has no general inside.
                # Mark the garrison empty so later months stop offering it
                # until a roster read staffs it again (g1190: staffed on
                # record, marched out to the boss → refused every month).
                garrison = _world(mem).setdefault('garrison', {})
                real = next((c for c in chart.CASTLE_NAMES.get(mem.get('chapter') or 1, ())
                             if _chikujou_castle_key(STATUS_NAMES.get(c, c))
                             == _chikujou_castle_key(chosen)), chosen)
                if garrison.get(real) != []:
                    garrison[real] = []
            sub['rejected_frame'] = text
            sub.pop('chosen', None)
            sub.pop('quoted_cost', None)
            sub['build_wait'] = 0
            _record(mem, 'chikujou_castle_unavailable', month=key,
                    observed_metric={'castle': chosen},
                    reason='選択した城が増築不可のため、その城を今回の候補から外して次を探す')
        elif 'ぞうちくなさいます' in text and screen.hand is not None:
            # g684 1-10/1-11 13:11:05: reopening after アルマムーン's upgrade
            # showed the refusal line above a readable castle list with no
            # selection of ours. Declining there ended every month after the
            # home castle; pick the next untried castle from the list instead.
            if not sub.get('leftover_refusal_recorded'):
                sub['leftover_refusal_recorded'] = True
                _record(mem, 'chikujou_leftover_refusal',
                        observed_metric={'tried': list(sub.get('rows_tried') or []),
                                         'text': text[-60:]},
                        reason='前回の増築不可の文が残った一覧のため、未試行の所有城を選び直す')
        else:
            # Lost selection context cannot identify which castle was refused.
            sub['declined'] = True
            return [pad('b')]
    else:
        sub.pop('rejected_frame', None)
        sub.pop('rejected_wait', None)
    if 'ぞうちくなさいます' in text:
        # g438 03:37: the first row was ジョンリギ with nobody inside
        # (「しょうぐんがおりませなんだ」) and the upgrade never happened. Pick the
        # home castle, else a castle a general is known to hold.
        if sub.get('chosen'):
            return _chikujou_wait(screen, mem, sub, 'castle_selection_unconfirmed')
        tried = sub.setdefault('rows_tried', [])
        maxed = [c for c in _chikujou_visible_maxed(screen, mem) if c not in tried]
        if maxed:
            # gcgx info.html / rrpg basic.html: maximum level 5. An unchanged
            # refusal is otherwise indistinguishable from ignored input.
            # Skip observed capped rows before A, only in this month's substate.
            tried.extend(maxed)
            _record(mem, 'chikujou_max_level_seen', month=key,
                    observed_metric={'castles': maxed, 'level': 5},
                    reason='実一覧でレベル5を確認した城は当月の選択を省き、未表示の増築候補へ進む')
        names = [c for c in _chikujou_candidates(mem) if c not in tried]
        for name in names:
            move = menu_to(screen, name)
            if move is None:
                label = _chikujou_screen_label(screen, name, mem.get('chapter') or 1)
                if label is None:
                    continue
                move = menu_to(screen, label)
            if move is None:
                continue
            if move == 'here':
                sub['chosen'] = name
                sub['build_wait'] = 0
                return [pad('a')]
            return [move]
        if names:
            return _chikujou_scroll(screen, mem, sub, names)
        sub['declined'] = True
        _record(mem, 'chikujou_declined', observed_metric={'tried': tried},
                reason='当月未試行で増築候補となる所有城がなくなったため、築城を終える')
        return [pad('b')]
    return _chikujou_wait(screen, mem, sub, 'build_screen_unclassified')


def _note_chikujou_tried(shop, sub):
    """Keep the month's tried ledger when a chikujou sub is dropped unfinished.

    ``_finish_month_sub`` merges ``rows_tried`` + ``chosen`` on a measured
    return; a lost or abandoned sub must not silently forget which castles
    were already refused or upgraded this month (docich#5026).
    """
    if (not isinstance(shop, dict) or not isinstance(sub, dict)
            or sub.get('kind') != 'chikujou'
            or sub.get('key') is None or shop.get('key') != sub.get('key')):
        return
    tried = shop.setdefault('chikujou_tried', [])
    for castle in [*(sub.get('rows_tried') or []), *([sub['chosen']] if sub.get('chosen') else [])]:
        if castle not in tried:
            tried.append(castle)


def interrupt_month_payment(mem):
    """An unrelated event cannot supply the old monthly action's fee receipt."""
    sub = _flow(mem).get('month_sub')
    if (not isinstance(sub, dict) or sub.get('kind') not in ('egg', 'recruit', 'chikujou')
            or sub.get('payment_interrupted')):
        return
    sub['payment_interrupted'] = True
    _record(mem, 'month_payment_interrupted', month=sub.get('key'),
            observed_metric={'kind': sub['kind'], 'recruit_fee_observed': _recruit_fee_observed(sub)},
            reason='別イベントを確認したため旧月初取引の残金差を支払証拠にせず、既確認の募集費だけ保持する')


def _unpaid_egg_return(screen, mem, shop, sub):
    """A canceled pre-confirmation flow with an unchanged, same-month balance."""
    header = screen.header or {}
    return (sub.get('kind') == 'egg' and sub.get('aborted') is True
            and sub.get('left_menu') is True and sub.get('stage') in (None, MonthSubStage.CHOOSING)
            and not sub.get('payment_interrupted')
            and all(sub.get(k) is None for k in ('quoted_cost', 'confirm_identity', 'confirm_chapter', 'confirm_actor'))
            and all(type(header.get(k)) is int for k in ('year', 'month', 'gold'))
            and header['gold'] >= 0 and type(sub.get('gold_before')) is int
            and header['gold'] == sub['gold_before']
            and _soldier_count_scope(mem, header) is not None
            and sub.get('key') == (shop or {}).get('key') == _month_key(header)
            and month_menu_ready(screen) and _month_menu_quiet(screen))


def _continue_recruit_batch(mem, shop, sub, paid, gold):
    """Issue: 月初の不足人数分をまとめて募集する (owner 2026-11-02).

    Only a verified payment advances the batch, and only while the cash left
    after the existing reservations still covers another fee. Anything else
    ends the batch, so a stalled round never spends on a guess.
    """
    if not shop or not _batch_active(shop):
        return
    batch = shop['recruit_batch']
    if not paid:
        batch['left'] = 0
        _record(mem, 'recruit_batch_stopped', month=sub.get('key'),
                observed_metric={'done': batch.get('done', 0), 'initial': batch.get('initial')},
                reason='募集費の支払いを照合できないため、まとめ募集を打ち切り次の判断へ戻す')
        return
    batch['left'] -= 1
    batch['done'] = int(batch.get('done') or 0) + 1
    held = _month_held_reserve(shop)
    affordable = (batch['left'] > 0 and type(gold) is int and type(held) is int
                  and gold >= max(RECRUIT_MINIMUM_GOLD, RECRUIT_COST + held))
    spare = None
    if affordable and (batch.get('spare_cash') is True or batch.get('chapter_start_boost') is True):
        # Owner 2026-12-16: a below-1000G batch only spends spare cash. The
        # soldiers still missing to the chapter standard and pending cards
        # stay in hand, and the next menu's payment gate must agree, so the
        # round is not opened only to be backed out of.  Chapter-start batches
        # use the same proof but count cash in 50G fees rather than fee+wage.
        spare = _spare_recruit_cash(mem, shop, gold)[0]
        hire_cash = RECRUIT_COST if batch.get('chapter_start_boost') is True else RECRUIT_HIRE_CASH
        affordable = (type(spare) is int and spare >= hire_cash
                      and _recruit_spare_after_necessities(mem, shop, gold)[0] is True)
    if affordable:
        shop['recruit'] = 'pending'
        shop['recruit_reserve'] = RECRUIT_COST * batch['left']
        _record(mem, 'recruit_batch_continue', month=sub.get('key'),
                observed_metric={'done': batch['done'], 'left': batch['left'], 'gold': gold,
                                 'held': held, 'spare': spare},
                reason='不足人数が残り、予約を引いても募集費が残るため、同じ月の訪問で次の将軍を募集する')
        return
    batch['left'] = 0
    _record(mem, 'recruit_batch_end', month=sub.get('key'),
            observed_metric={'done': batch['done'], 'initial': batch.get('initial'), 'gold': gold,
                             'spare': spare},
            reason='まとめ募集を終える(不足を満たした、または残金が募集費と予約に足りない)')


def _finish_month_sub(screen, mem, shop) -> bool:
    """Back on the month menu: judge the sub-action by the gold it cost.

    Returns False while the sub must stay tracked. g462 18:06:02-18:11:11: the
    menu frame was still on screen when ちくじょう opened, so the sub ended
    before the game reacted; the castle list and its confirm then ran through
    the generic paths and the 「これいじょうのぞうちく」 exit screen repeated A
    for 300 s until the run watchdog ended the corner. Defer while the menu is
    unchanged (nothing judged yet): finish once the flow left the menu, the
    payment is readable, or MONTH_SUB_MENU_WAIT stale menu frames passed.
    """
    sub = _flow(mem).get('month_sub')
    if sub is None:
        return True
    if (sub['kind'] == 'chikujou' and shop and sub.get('key') is not None
            and shop.get('key') is not None and sub['key'] != shop['key']):
        _drop_month_sub(mem)
        _record(mem, 'chikujou', month=sub.get('key'), deviation_reason='month_changed',
                observed_metric={'castle': sub.get('chosen'), 'menu_month': shop.get('key')},
                reason='保存中の築城と現在の月が異なるため、前月の費用や試行城を今月へ持ち越さない')
        return True
    gold = (screen.header or {}).get('gold')
    before = sub.get('gold_before')
    if sub['kind'] == 'chikujou':
        before = sub.get('confirm_gold', before)
    cost = sub.get('quoted_cost') if sub['kind'] in ('egg', 'chikujou') else RECRUIT_COST
    paid = (not sub.get('payment_interrupted')
            and type(cost) is int and cost > 0 and type(gold) is int and type(before) is int
            and before - gold == cost)
    if sub['kind'] == 'egg':
        receipt = (paid and (sub.get('full_selected') is True
                            or (sub.get('hero_selected') is True and cost == EGG_RECOVER_COST)
                            or (_individual_egg_selected(mem, sub) and cost == EGG_RECOVER_COST
                                and sub.get('stage') == MonthSubStage.RECOVERING))
                   and sub.get('left_menu') is True and not sub.get('aborted')
                   and all(type((screen.header or {}).get(k)) is int for k in ('year', 'month'))
                   and sub.get('key') == (shop or {}).get('key') == _month_key(screen.header))
        # g700: the paid ritual returned at 34G (134G - quoted 100G)
        # before the upper cursor appeared. Keep this flow
        # until a ready menu can confirm it; do not reserve its cost twice.
        # Only a quiet, same-month return from our confirmed ritual gets
        # this bound. A different dialogue/debit/event remains unverified.
        if (receipt and sub.get('stage') == MonthSubStage.RECOVERING and screen.kind == 'month_menu'
                and screen.hand is None and _month_menu_quiet(screen)):
            sub['receipt_wait'] = int(sub.get('receipt_wait') or 0) + 1
            if sub['receipt_wait'] < MONTH_SUB_MENU_WAIT:
                _record(mem, 'egg_recover_receipt_wait', month=sub.get('key'),
                        observed_metric={'gold_before': before, 'gold_after': gold,
                                         'quoted_cost': cost, 'waits': sub['receipt_wait']},
                        reason='卵回復の実費減少が一致したため、月一カーソルの復帰を上限付きで再観測する')
                return False
        paid = bool(receipt and month_menu_ready(screen) and _month_menu_quiet(screen))
    if sub['kind'] == 'recruit':
        # g498: the 235 ->185 fee was observed in the candidate dialogue;
        # the final menu was 183, so later deductions cannot erase that fee.
        paid = paid or _recruit_fee_observed(sub)
    if sub['kind'] == 'chikujou':
        paid = paid or (not sub.get('payment_interrupted') and type(cost) is int and cost == 0
                        and sub.get('confirm_sent') and sub.get('upgraded')
                        and type(gold) is int and gold == before)
        if (sub.get('confirm_sent') or sub.get('upgraded')) and not paid and not sub.get('payment_interrupted'):
            # The header can lag behind a result. Keep ownership of the flow
            # while waiting for the receipt; no further purchase may start.
            sub['receipt_wait'] = int(sub.get('receipt_wait') or 0) + 1
            if sub['receipt_wait'] < MONTH_SUB_MENU_WAIT:
                return False
    if (sub.get('left_menu') is False and not paid and not sub.get('declined')
            and not sub.get('payment_interrupted')):
        wait = int(sub.get('menu_wait', 0)) + 1
        sub['menu_wait'] = wait
        if wait < MONTH_SUB_MENU_WAIT:
            return False
    sub = _flow(mem).pop('month_sub')
    _flow(mem)['month_sub_popped'] = mem.get('tick')
    unpaid_egg = not paid and _unpaid_egg_return(screen, mem, shop, sub)
    if sub['kind'] == 'egg' and sub.get('key') == mem.get('month'):
        from ..os_layer.roster import dirty_status
        actor = (NAME if sub.get('hero_selected') is True and sub.get('full_selected') is not True
                 else sub['individual_actor'] if _individual_egg_selected(mem, sub) else None)
        dirty_status(mem, [actor] if actor
                     else _egg_recovery_targets(mem), fields=('egg',))
    if shop and shop.get(sub['kind']) == 'opened':
        shop[sub['kind']] = 'done' if paid else 'skipped' if unpaid_egg else 'unverified'
        if sub['kind'] == 'egg' and shop[sub['kind']] == 'unverified':
            _keep_egg_receipt(shop, sub)
    if sub['kind'] == 'recruit':
        from ..os_layer.roster import invalidate
        invalidate(mem)  # payment/return never proves an extra general
        if shop and paid:
            shop['recruit_reserve'] = 0
        _continue_recruit_batch(mem, shop, sub, paid, gold)
        # A recruit joins the hero's castle, which need not be home.
        # Invalidate its old list; observe the candidate there before claiming
        # admission. Payment alone is not a roster increase.
        garrison = _world(mem).get('garrison') or {}
        placements = {c for c, gs in garrison.items() if NAME in (gs or ())}
        # The recruit joins the castle the newest evidence puts the hero in
        # (``_hero_station``: complete list, monthly status post, arrived hero
        # march); it falls back to home only while nothing places him. Popping
        # home unconditionally wiped a crowded home roster every month after
        # the hero had moved to the chapter's hub (2026-12-15 ch12 g1639: the
        # 18-name アルマムーン read fell back to a 3-name page and every home
        # send was held while the recruits joined ヘリオポリス).
        placements.add(_hero_station(mem, _owned(mem)))
        from ..strategy import routes
        for c in placements:
            garrison.pop(c, None)
            routes.invalidate_roster_freshness(mem, c)
        if paid:
            mem['recruit_verification'] = {
                'month': sub.get('key'), 'candidates': sorted(set(sub.get('candidate_names', []))
                                                           | set(sub.get('joined_names', []))),
                'generals_before': sub.get('generals_before', []), 'placement': 'unclassified'}
    if (shop and paid and sub['kind'] == 'egg'
            and (shop.get('egg_priority') or shop.get('egg_before_recruit'))):
        # The next clamp uses the actual balance after recovery. Its old
        # estimate is already paid and must not be reserved a second time.
        # No replan arming here: a paid recovery can be one general's, and
        # 'done' never re-holds another depleted egg's money from troops.
        shop['reserve'] = 0
    if (shop and type(gold) is int and not shop.get('soldiers_done')
            and (_house_repair_reserve(shop) or (paid and sub['kind'] == 'recruit'))):
        # g508: a confirmed 50G fee plus a further 12G deduction left 94G;
        # the original 76 soldiers then spent the wage reserve down to 18G.
        # All paid recruits need the actual balance, not only broken heroes.
        previous_soldiers = shop.get('soldiers', 0)
        shop['soldiers'] = min(previous_soldiers,
                               _month_soldier_budget(mem, shop, screen.header, gold))
        shop['soldiers_done'] = shop['soldiers'] == 0
        if paid and sub['kind'] == 'recruit':
            _record(mem, 'soldier_budget_after_recruit', month=sub.get('key'),
                    observed_metric={'gold_after': gold, 'soldiers_before': previous_soldiers,
                                     'soldiers': shop['soldiers'], 'wage_reserve': WAGE_SPEND_HOLD},
                    reason='募集後の実残金から兵士予算を再計算し、予約済みの必要費を二重に使わない')
    if paid and sub['kind'] == 'egg':
        actor = (NAME if sub.get('hero_selected') is True and sub.get('full_selected') is not True
                 else sub.get('individual_actor') if _individual_egg_selected(mem, sub) else None)
        if actor:
            # A paid recovery restores this actor's egg; keeping the
            # pre-payment zero here made the next battle refuse the visible
            # たまごをつかう row (owner 2026-11-22).  Other generals' zero
            # evidence is untouched.
            mem['egg_zero_owners'] = [n for n in (mem.get('egg_zero_owners') or []) if n != actor]
            (mem.get('egg_uses') or {}).pop(actor, None)
            # #4439: the paid actor's count goes unknown, but the newer
            # recovery-list presence must survive: dropping the record
            # re-adopted an older 「卵なし」 status row and briefly removed the
            # recovered general from the boss wave.
            egg_memory.invalidate_uses(mem, actor)
            if actor in (mem.get('house_eggs') or {}):
                mem['house_eggs'][actor]['uses'] = None
            mem['egg_recheck'] = [n for n in mem.get('egg_recheck') or [] if n != actor]
            if shop:
                actors = shop.setdefault('egg_paid_actors', [])
                if actor not in actors:
                    actors.append(actor)
                remaining = _egg_recovery_targets(mem)
                shop.update(egg='check' if remaining else 'done',
                            reserve=EGG_RECOVER_COST * len(remaining),
                            egg_cost=_egg_measured_cost(mem))
        else:
            _egg_quantities_unknown(mem)  # zero is released only by a named positive reading
            mem.pop('egg_recheck', None)
        if shop and (shop.get('egg_priority') or shop.get('egg_before_recruit')):
            if not shop.get('soldiers_done'):
                repair = _house_repair_reserve(shop)
                shop['soldiers'] = (0 if repair is None else min(
                    shop.get('soldiers', 0),
                    max(0, gold - shop.get('reserve', 0)
                        - repair - shop.get('recruit_reserve', 0))))
                shop['soldiers_done'] = shop['soldiers'] == 0
    if sub['kind'] == 'chikujou':
        chosen = sub.get('chosen')
        verified = bool(paid and sub.get('confirm_sent') and sub.get('upgraded') and chosen)
        if shop:
            tried = shop.setdefault('chikujou_tried', [])
            for castle in [*(sub.get('rows_tried') or []), *([chosen] if chosen else [])]:
                if castle not in tried:
                    tried.append(castle)
            if verified:
                built = _world(mem).setdefault('chikujou_verified', [])
                if chosen not in built:
                    built.append(chosen)
                upgrades = shop.setdefault('chikujou_upgrades', [])
                if not any(item.get('castle') == chosen for item in upgrades):
                    upgrades.append({'castle': chosen, 'cost': cost,
                                     'gold_before': before, 'gold_after': gold})
                reserve = _chikujou_reserve(mem, shop)
                more = (sub.get('key') is not None and sub.get('key') == shop.get('key')
                        and not sub.get('aborted') and _chikujou_affordable(gold, reserve)
                        and any(c not in tried for c in _chikujou_candidates(mem)))
                shop['chikujou'] = 'check' if more else 'done'
                # A verified build settles what the dispatch yield deferred;
                # a later unexplained miss is a real one again (docich#6240).
                shop.pop('chikujou_yielded', None)
            elif sub.get('declined') and type(gold) is int and gold == before:
                # A castle refused only on its own read price leaves the
                # others: each castle's price follows its own general's 内政.
                reserve = _chikujou_reserve(mem, shop)
                retryable = ((sub.get('cost_declined') and chosen and not sub.get('aborted'))
                             or sub.get('sortie_deferred'))
                more = (retryable
                        and sub.get('key') is not None and sub.get('key') == shop.get('key')
                        and _chikujou_affordable(gold, reserve)
                        and any(c not in tried for c in _chikujou_candidates(mem)))
                shop['chikujou'] = ('check' if more else
                                    'done' if shop.get('chikujou_upgrades') else 'skipped')
            else:
                shop['chikujou'] = 'unverified'
        _record(mem, 'chikujou', month=sub.get('key'),
                observed_metric={'castle': chosen, 'gold_before': before, 'gold_after': gold,
                                 'quoted_cost': cost, 'payment_verified': bool(paid),
                                 'upgrade_verified': verified,
                                 'receipt_screen': 'castle_list' if sub.get('receipt_on_list') else 'month_menu',
                                 'declined': sub.get('declined', False),
                                 'upgrades': list((shop or {}).get('chikujou_upgrades') or [])},
                deviation_reason=(None if verified or sub.get('declined') else
                                  'result_not_observed' if paid else 'cost_not_observed'),
                reason=('増築結果と実残金の減少が実費に一致。未試行の所有城も残金で判定する' if verified
                        else '築城を見送った。未試行の所有城は残金で再判定する'
                        if sub.get('declined') and (shop or {}).get('chikujou') == 'check'
                        else '築城を見送ったため追加の増築は行わない' if sub.get('declined')
                        else '結果と支払いを照合できないため追加の増築は行わない'))
        return True
    _record(mem, 'egg_recover' if sub['kind'] == 'egg' else 'recruit', month=sub.get('key'),
            strategy_variant='recruit_default_cursor' if sub['kind'] == 'recruit' else 'egg_recover',
            observed_metric={'gold_before': before, 'gold_after': gold, 'presses': sub.get('presses'),
                             'aborted': sub.get('aborted', False),
                             'full_selected': sub.get('full_selected'), 'quoted_cost': cost,
                             'individual_actor': sub.get('individual_actor'),
                             'payment_verified': bool(paid),
                             'unpaid_decline_verified': bool(unpaid_egg),
                             'menu_ready': month_menu_ready(screen),
                             'fee_receipt_gold': sub.get('recruit_paid_gold'),
                             'joined_announced': sub.get('joined_names', [])},
            deviation_reason=(None if paid or unpaid_egg else 'payment_interrupted'
                              if sub.get('payment_interrupted') else 'cost_not_observed'),
            reason=('月一メニュー復帰時の所持金で実行を確認' if paid else
                    '支払い確定前の中止と同月メニューの残金不変を確認。回復は見送り、兵士補充は別途判定する'
                    if unpaid_egg else
                    '別イベント割込み後の残金差は旧取引の支払証拠にしない'
                    if sub.get('payment_interrupted') else
                    '月一メニュー復帰時の支払い・操作可能状態を照合できない'))
    return True


CHIKUJOU_LEFTOVER = ('これいじょうのぞうちく', 'ぞうちくなさいます')


def chikujou_leftover(screen, mem) -> bool:
    """An untracked ちくじょう overlay: only B leaves it.

    g462 18:06:10-18:11: the sub had been closed early, so the castle list
    (「これいじょうのぞうちくはできませんぞ!! どのしろをぞうちくなさいますか?」)
    fell through to legacy A presses that changed nothing for 300 s and the run
    watchdog ended the corner. Measured screens: kind text, phrase above.
    """
    if _flow(mem).get('month_sub'):
        return False
    if not any(phrase in screen.text for phrase in CHIKUJOU_LEFTOVER):
        mem.pop('chikujou_leftover', None)
        return False
    if not mem.get('chikujou_leftover'):
        mem['chikujou_leftover'] = True
        _record(mem, 'chikujou_leftover', screen=screen.kind,
                observed_metric={'text': screen.text[-60:]},
                deviation_reason='chikujou_state_lost',
                reason='ちくじょうの画面を方策状態なしで確認したためBで閉じる')
    if 'これいじょう' in screen.text or 'しょうぐんがおりませなんだ' in screen.text:
        # Only an observed refusal line may suppress the next months: a bare
        # castle list left behind by a dropped sub is still selectable
        # (docich#5026), so closing it must not mark the candidates refused.
        mem['chikujou_refused'] = {'castles': sorted(_chikujou_candidates(mem)), 'skips': 0}
    return True


def _paid_recruit_candidate(screen, sub):
    """Measured candidate biography + paid recruitment receipt, not a blank fade."""
    if sub.get('payment_interrupted') and not _recruit_fee_observed(sub):
        return None
    gold = (screen.header or {}).get('gold')
    before = sub.get('gold_before')
    if sub.get('kind') != 'recruit' or type(gold) is not int or type(before) is not int or before - gold != RECRUIT_COST:
        return None
    body = ''.join(line.span(8, 248).replace(' ', '') for line in screen.lines if line.y == 151)
    match = re.fullmatch(r'「わたしのなは([^\ufffd]+)ともうします。', body)
    words = ''.join(line.known.replace(' ', '') for line in screen.lines if line.y >= 167)
    if (screen.kind != 'text' or not match or not all(w in words for w in ('HP', 'たまご', 'せんとう', 'ないせい', 'ちんぎん'))):
        return None
    return match[1]


RECRUIT_RETURN_LIMIT = 32
RECRUIT_SHOP_KINDS = frozenset({'shop_list', 'shop_quantity_prompt',
                               'shop_quantity', 'shop_exit_confirm'})


def _recruit_payment_evidence(screen, sub):
    """Measured 50G payment evidence owned by this recruit transaction."""
    if sub.get('kind') != 'recruit':
        return False
    if _recruit_fee_observed(sub) or sub.get('paid_candidates') is True:
        return True
    header = screen.header or {}
    before, gold = sub.get('gold_before'), header.get('gold')
    if type(before) is not int or type(gold) is not int or before - gold != RECRUIT_COST:
        return False
    if not all(type(header.get(k)) is int for k in ('year', 'month')):
        return False
    return _month_key(header) == sub.get('key')


def _worded_page(screen):
    """The message box holds words, not just the date and gold of the header."""
    body = re.sub(r'\s', '', screen.text or '')
    return bool(re.sub(r'\d*ねん\d*のつき\d*G?', '', body))


def _paid_recruit_dance_frame(screen, sub):
    """A non-interactive red-curtain dance frame after the measured 50G payment."""
    return (_recruit_payment_evidence(screen, sub)
            and not sub.get('aborted')
            and getattr(screen, 'red_curtain_scene', False)
            and screen.kind in ('unknown', 'text')
            and screen.hand is None
            and screen.kind not in RECRUIT_SHOP_KINDS
            and not month_menu_ready(screen)
            and not screen.has('うむッ') and not screen.has('いかんッ')
            and not screen.has('かいこに') and not screen.has('じゅうじキー'))


def recruit_input_guard(screen, mem):
    """A remembered recruitment does not own a fade or a merchant purchase."""
    sub = _flow(mem).get('month_sub')
    if not isinstance(sub, dict) or sub.get('kind') != 'recruit':
        return None
    # #4633: the recruit candidate roster reads like a price list
    # (「どの しょうぐんを かいこに?」 + nameG rows) and can classify as a
    # shop kind; that own screen must not be treated as a foreign purchase
    # (1079 consecutive holds on the local ch1 run).
    if screen.has('かいこに'):
        return None
    if screen.kind in RECRUIT_SHOP_KINDS or screen.has('じゅうじキー'):
        return 'foreign_purchase'
    if (screen.kind == 'unknown'
            or (screen.kind == 'month_menu' and _month_menu_quiet(screen)
                and not month_menu_ready(screen))
            or (screen.kind == 'text'
            and not any(line.known.strip() for line in screen.lines if line.y > 30))):
        if _paid_recruit_dance_frame(screen, sub):
            return None
        return 'unread'
    if sub.get('recruit_foreign_screen') and not month_menu_ready(screen):
        return 'foreign_return'
    return None


def _recruit_guard_step(screen, mem, reason):
    sub = _flow(mem)['month_sub']
    # Saturate across JSON saves. Returning to a readable recruitment dialogue
    # does not replenish this budget; a new month creates a new transaction.
    previous = sub.get('return_observations', 0)
    count = previous
    count = count + 1 if type(count) is int and 0 <= count < RECRUIT_RETURN_LIMIT else RECRUIT_RETURN_LIMIT
    sub['return_observations'] = count
    if reason == 'foreign_purchase':
        sub['recruit_foreign_screen'] = True
        sub['aborted'] = True
    if count == 1 or (count == RECRUIT_RETURN_LIMIT and previous != RECRUIT_RETURN_LIMIT):
        _record(mem, 'recruit_return_guard', screen=screen.kind,
                deviation_reason=reason,
                observed_metric={'observations': count, 'fee_observed': _recruit_fee_observed(sub)},
                reason='募集の暗転では決定せず、別の購入画面は閉じて月初への復帰を確認する')
    if count >= RECRUIT_RETURN_LIMIT or reason == 'unread':
        return []
    if screen.kind == 'shop_exit_confirm':
        # Only an observed shop-closing choice may take A. Never guess the
        # default cursor, nor delegate a stale purchase plan to shop_step.
        if not (screen.has('みせじまい') and screen.has('うむッ') and screen.has('いかんッ')):
            return []
        move = menu_to(screen, 'うむッ!')
        actions = menu_confirm_actions(screen, 'うむッ!', mem, move=move)
        return actions if actions is not None else []
    return [pad('b')]


def _drop_month_sub(mem):
    """Pop the tracked month sub and mark the frame it died on.

    docich#6242: a yes/no still on screen after the pop belongs to the dead
    transaction (a fee/entry confirm), never to the month exit. ``month_step``
    reads the marker to keep that frame's うむッ! out of ``month_confirm``.
    """
    _flow(mem).pop('month_sub', None)
    _flow(mem)['month_sub_popped'] = mem.get('tick')


def _requeue_unpaid_month_sub(mem, sub, shop, *, screen_kind, reason):
    """Return an opened-but-unpaid slot to its month's retry wait.

    'opened' is only meaningful while a month_sub tracks the transaction;
    once the sub is popped without a confirmed payment the slot must go back
    to 'pending' (egg/recruit) or 'check' (chikujou) or nothing will ever
    settle or retry it this month.
    """
    unpaid = not (sub.get('stage') == MonthSubStage.RECOVERING or sub.get('confirm_sent')
                  or sub.get('paid_candidates') or sub.get('recruit_paid_gold') is not None
                  or sub.get('payment_interrupted'))
    kind = sub.get('kind')
    if kind == 'chikujou':
        if not isinstance(shop, dict):
            return
        _note_chikujou_tried(shop, sub)
        if shop.get('key') != sub.get('key') or shop.get('chikujou') != 'opened':
            return
        # docich#6240: the yield/lost paths pop the sub here, so an
        # 'opened' chikujou slot orphaned exactly like the egg/recruit one
        # did before #6209 — _month_chikujou only runs on 'check', so the
        # month's build slot died silently. An unpaid sub re-queues to
        # 'check' and retries inside the existing refused-skip / open-limit /
        # menu-wait bounds; a sub whose payment may already have been sent
        # closes 'unverified' instead, because reopening could pay a second
        # build. The yield flag lets the month audit name the deferral
        # instead of filing a reason-less missed build.
        shop['chikujou_yielded'] = True
        if unpaid:
            shop['chikujou'] = 'check'
            _record(mem, 'month_sub_requeued', month=sub.get('key'),
                    observed_metric={'kind': kind, 'screen': screen_kind,
                                     'presses': sub.get('presses')},
                    reason=reason)
        else:
            shop['chikujou'] = 'unverified'
            _record(mem, 'month_sub_unverified', month=sub.get('key'),
                    observed_metric={'kind': kind, 'screen': screen_kind,
                                     'presses': sub.get('presses'),
                                     'confirm_sent': sub.get('confirm_sent'),
                                     'upgraded': sub.get('upgraded')},
                    reason='築城の確認送信済みで支払い未確定のまま追跡を失ったため、'
                           '二重支払いを避け当月は未確認で閉じる')
        return
    if (kind in ('egg', 'recruit')
            and shop.get('key') == sub.get('key')
            and shop.get(kind) == 'opened'):
        if unpaid:
            shop[kind] = 'pending'
            _record(mem, 'month_sub_requeued', month=sub.get('key'),
                    observed_metric={'kind': kind, 'screen': screen_kind,
                                     'presses': sub.get('presses')},
                    reason=reason)
        else:
            # docich#6242 review: the confirmation answer may already have
            # paid the fee, but the pop happens before the balance or the
            # candidate line can prove it. Re-opening as 'pending' would pay
            # a second time, so close the month 'unverified' — the same
            # terminal the chikujou side uses, which the egg/recruit
            # settlement paths already reconcile against later balances.
            # Keep the egg payment expectation first: without the receipt
            # baseline _settle_unverified_egg can never reconcile the close
            # against a later balance (second review round).
            if kind == 'egg':
                _keep_egg_receipt(shop, sub)
            shop[kind] = 'unverified'
            _record(mem, 'month_sub_unverified', month=sub.get('key'),
                    observed_metric={'kind': kind, 'screen': screen_kind,
                                     'presses': sub.get('presses'),
                                     'confirm_sent': sub.get('confirm_sent'),
                                     'recruit_paid_gold': sub.get('recruit_paid_gold')},
                    reason='確認応答済みで支払い未確定のまま追跡を失ったため、'
                           '二重支払いを避け当月は未確認で閉じる')


def _month_sub_payment_committed(sub):
    """The transaction already sent its payment confirmation or observed the fee.

    Mirrors the 'not unpaid' evidence in ``_requeue_unpaid_month_sub`` minus
    ``payment_interrupted``: an interrupted payment already lost its
    attribution, so the yield's 'unverified' close stays correct there. A
    committed sub popped by the yield could only ever close 'unverified'
    while its paid conversation still needed the tracker (docich#6293).
    """
    return (sub.get('stage') == MonthSubStage.RECOVERING or sub.get('confirm_sent')
            or sub.get('paid_candidates') or sub.get('recruit_paid_gold') is not None
            or _recruit_fee_observed(sub))


def month_sub_step(screen: Screen, mem, *, boss_dispatch=False):
    """Screens inside measured egg recovery / unmeasured general recruitment.

    Recruitment advances with A (first audition candidate, owner
    rule) and うむッ! on confirmations, at most MONTH_SUB_LIMIT presses; then
    B out and record. A map or battle means the month is over: drop it.
    """
    sub = _flow(mem).get('month_sub')
    if not isinstance(sub, dict):
        return None                  # abandoned for this month (MONTH_SUB_ABANDON_BACKS)
    if _is_duel_confirmation_screen(screen):
        interrupt_month_payment(mem)
        return None
    if boss_dispatch:
        # Only the ledger read is guarded: a missing/odd region shape must not
        # hide a programming error in the month flow itself.
        try:
            from docich.hanjuku.flows import map as _map_flow
            launches = int((_map_flow._month_sorties(mem).get('launches') or 0))
        except (AttributeError, TypeError, ValueError):
            launches = 0
        if launches == 0 and screen.has('うむッ') and screen.has('いかんッ'):
            # docich#6242: a yield on the payment confirmation frame pops the
            # sub and lets the same frame's yes/no fall through to month_step,
            # whose month_exit/month_merchant path then presses うむッ! — the
            # fee is paid with no sub tracking it, while the requeue above
            # already filed the slot as 'pending'. The retry then opens the
            # transaction again and pays a second time. Defer the yield for
            # this frame instead: the sub itself owns the confirmation, and
            # the next (non-confirm) frame still yields normally. The
            # confirmation resolves in one press, so the deferral cannot
            # starve the boss dispatch.
            if not sub.get('yield_deferred_confirm'):
                sub['yield_deferred_confirm'] = True
                _record(mem, 'month_sub_yield_deferred', screen=screen.kind,
                        observed_metric={'stage': sub.get('stage'),
                                         'kind': sub.get('kind')},
                        reason='支払い確認のうむッ/いかんッが提示されているため、'
                               '確認応答を追跡なしで月処理へ落とさないよう出撃への譲りを1フレーム遅らせる')
        elif launches == 0 and _month_sub_payment_committed(sub):
            # docich#6293: once the payment confirmation was sent (or the fee
            # already observed), a yield can only close the slot
            # 'unverified' — the paid conversation loses its tracker for good
            # (observed: confirm_sent recruit yielded mid-introduction and
            # closed month_sub_unverified). The sub's own press/abort bounds
            # still end it, so keep tracking instead of interrupting a
            # confirmed transaction.
            if not sub.get('yield_suppressed_paid'):
                sub['yield_suppressed_paid'] = True
                _record(mem, 'month_sub_yield_suppressed', month=sub.get('key'),
                        screen=screen.kind,
                        observed_metric={'stage': sub.get('stage'),
                                         'kind': sub.get('kind'),
                                         'confirm_sent': sub.get('confirm_sent'),
                                         'recruit_paid_gold': sub.get('recruit_paid_gold')},
                        reason='支払い確認送信済み・支払い観測済みの月一取引を出撃への譲渡で'
                               '中断すると未確認終了にしかならないため、上限付きの追跡を継続する')
        elif (launches == 0 and sub.get('kind') == 'egg'
              and (mem.get('shop') or {}).get('egg_dispatch_yielded') == sub.get('key')):
            # g1639 2-3: the yield re-queues the egg slot as 'pending', so
            # the month menu reopens it and a starved boss dispatch (no frame
            # bound there) would yield again: open/close forever. The second
            # sub of the same month runs its own short bounded transaction.
            if not sub.get('yield_suppressed_repeat'):
                sub['yield_suppressed_repeat'] = True
                _record(mem, 'month_sub_yield_suppressed', month=sub.get('key'),
                        screen=screen.kind,
                        observed_metric={'kind': 'egg', 'repeat': True},
                        reason='同じ月に卵回復を一度出撃へ譲ったため、開き直した卵回復は'
                               '上限付きの取引を最後まで行い、開く・譲るの往復を防ぐ')
        elif launches == 0:
            # docich#6209: the sub is popped here, so an opened-but-unpaid
            # egg/recruit slot must re-queue exactly like the
            # MONTH_SUB_EXIT_KINDS path below — otherwise shop[kind] stays
            # 'opened' with no month_sub left to settle it and the month's
            # extras never run again.
            _requeue_unpaid_month_sub(mem, sub, mem.get('shop') or {},
                                      screen_kind=screen.kind,
                                      reason='ボスフェーズで dispatch が枯渇しているため月一処理を中断したが'
                                             '支払い確定前のため、当月の再試行待ちへ戻す')
            _drop_month_sub(mem)
            _record(mem, 'month_sub_yielded_to_dispatch', month=sub.get('key'),
                    screen=screen.kind,
                    observed_metric={'stage': sub.get('stage'),
                                     'kind': sub.get('kind'),
                                     'month_exit': bool(mem.get('month_exit')),
                                     'month_merchant_confirm': bool(mem.get('month_merchant_confirm')),
                                     'yes_no_prompt': bool(screen.has('うむッ')
                                                           and screen.has('いかんッ')),
                                     'prompt': screen.text[-60:],
                                     'selected': screen.selected},
                    reason='ボスフェーズで dispatch が枯渇しているため月一処理を中断し、'
                           'マップを出撃計画へ明け渡す')
            if sub.get('kind') == 'egg':
                shop = mem.get('shop')
                if isinstance(shop, dict) and shop.get('key') == sub.get('key'):
                    shop['egg_dispatch_yielded'] = sub.get('key')
                if egg_recovery_foreground(screen):
                    # g1639 2-3: returning None here left the list to the
                    # legacy A, which opened the unaffordable full-recovery
                    # quote. The sub no longer owns the list, so close it.
                    return [pad('b')]
            return None
    kind = screen.kind
    if kind != 'month_menu':
        sub['left_menu'] = True     # the flow really left the month menu
    if kind in MONTH_SUB_EXIT_KINDS:
        # An interrupted purchase is not abandoned for the month when no
        # payment could have happened: it re-queues at 'pending' instead of
        # staying 'opened' unreachable (the queue ledger keeps the intent
        # and the attempt count either way).
        shop = mem.get('shop') or {}
        _requeue_unpaid_month_sub(mem, sub, shop, screen_kind=kind,
                                  reason='月一の実行中に別画面へ移ったが支払い確定前のため、当月の再試行待ちへ戻す')
        goal_kind = {'egg': 'egg_recover', 'recruit': 'recruit'}.get(sub.get('kind'))
        if goal_kind:
            goals.note_attempt(mem, goal_kind, 'interrupted')
        _note_chikujou_tried(shop, sub)
        _drop_month_sub(mem)
        _record(mem, 'month_sub_lost', screen=kind, observed_metric=sub,
                reason='月一の実行中に月一メニューへ戻らず別画面になったため追跡をやめる')
        return None
    guard = recruit_input_guard(screen, mem)
    if guard is not None:
        return _recruit_guard_step(screen, mem, guard)
    if sub.get('payment_interrupted') and not _recruit_fee_observed(sub):
        if not sub.get('aborted'):
            _record(mem, 'month_sub_abort', screen=kind,
                    reason='別イベントで旧取引の費用帰属が未確認になったため追加支払いせず戻る')
        sub['aborted'] = True
        return [pad('b')]
    candidate = _paid_recruit_candidate(screen, sub)
    if candidate:
        sub['recruit_paid_gold'] = screen.header['gold']
    recruit_paid = False
    if sub['kind'] == 'recruit':
        header = screen.header or {}
        key = (f"{header['year']}-{header['month']}" if type(header.get('year')) is int
               and type(header.get('month')) is int else None)
        before, gold, receipt = sub.get('gold_before'), header.get('gold'), sub.get('recruit_paid_gold')
        scope_ok = (sub.get('key') == key if key is not None else
                    mem.get('month') is None or sub.get('key') == mem.get('month'))
        # The receipt was month-scoped when it was measured.  Do not demand
        # that every later animation frame re-reads the same header: the
        # dance HUD's year/month OCR can lag or misread while the stored
        # candidate/fee evidence is already authoritative.
        stored_fee = _recruit_fee_observed(sub) or sub.get('paid_candidates') is True
        paid = bool(candidate) or stored_fee or (type(before) is int and scope_ok
                and type(receipt) is int and before - receipt == RECRUIT_COST)
        paid = paid or (not sub.get('payment_interrupted')
                        and type(before) is int and key is not None and sub.get('key') == key
                        and type(gold) is int and before - gold == RECRUIT_COST)
        if (paid and type(gold) is int and type(before) is int
                and before - gold == RECRUIT_COST and type(receipt) is not int):
            sub['recruit_paid_gold'] = gold
            receipt = gold
        recruit_paid = paid
        if (paid and sub.get('aborted') and not sub.get('paid_receipt_recovered')
                and not sub.get('payment_interrupted')):
            # g662 1-10 02:41: うむッ paid 50G (144->94G), the next fade had no
            # header, the unread gold was judged "no spare cash" and aborted;
            # the trio's 「おめにかかれて こうえいです」 introduction (not the
            # measured biography) then took 109 B presses for 300 s until the
            # run watchdog ended the corner. An observed fee is progress.
            sub['paid_receipt_recovered'] = True
            sub['presses'] = 0
            sub.pop('aborted', None)
            sub.pop('abort_backs', None)
            if mem.get('shop'):
                mem['shop']['recruit'] = 'opened'
            _record(mem, 'recruit_paid_receipt', month=sub.get('key'),
                    observed_metric={'gold_before': before, 'gold': gold, 'receipt': receipt},
                    reason='募集費50Gの実減少を確認したため離脱を取り消し、候補紹介を上限付きAで進める')
        if sub.get('aborted'):
            pass  # already leaving; the bounded abort handler below owns B
        elif not paid and not _recruit_egg_ready(mem, mem.get('shop') or {}):
            sub['aborted'] = True
            if mem.get('shop'):
                mem['shop']['recruit'] = 'deferred_egg'
            _record(mem, 'recruit_deferred_egg', month=sub.get('key'),
                    reason='追跡中の未払い募集導入でも卵回復を先に確認するため戻る')
        elif not paid:
            shop = mem.get('shop') or {}
            spare, evidence = _recruit_dialog_cash_ready(mem, shop, gold)
            if spare is not True and type(gold) is not int:
                # An unread header is not "no spare cash" (g662). Never confirm
                # a payment blind; other dialogue advances within the limit.
                if kind == 'yes_no' or (screen.has('うむッ') and screen.has('いかんッ')):
                    holds = int(sub.get('unread_confirm_holds') or 0) + 1
                    sub['unread_confirm_holds'] = holds
                    if holds <= MONTH_SUB_UNREAD_CONFIRM_HOLD:
                        return []
                    sub.pop('unread_confirm_holds', None)
                    sub['aborted'] = True
                    _record(mem, 'month_sub_unread_confirm_abort', screen=kind,
                            observed_metric={'held': holds, 'boss_dispatch': bool(boss_dispatch)},
                            reason='募集費確認の金額を読めないまま保留が上限へ達したため、支払わず月一取引を離脱する')
            elif spare is not True:
                sub['aborted'] = True
                if shop:
                    _defer_recruit_cash(mem, shop, gold, evidence)
    if sub['kind'] == 'recruit' and sub.get('recruit_paid_gold') is not None:
        for line in screen.lines:
            joined = re.fullmatch(r'([^�]+)がはいかにくわわった!', line.known.replace(' ', '').replace('！', '!'))
            if joined and joined[1] not in sub.setdefault('joined_names', []):
                sub['joined_names'].append(joined[1])
                from ..os_layer.roster import invalidate, record_join
                record_join(mem, joined[1])  # keep a confirmed join in the count
                # Payment alone is not a general. A unique join notice is.
                from ..os_layer.roster import run_identity, MAX_GENERALS
                country = mem.get('country_general_count')
                if (isinstance(country, dict)
                        and country.get('scope') == [mem.get('chapter'), mem.get('month')]
                        and country.get('identity') == run_identity(mem.get('_run_identity'))
                        and type(country.get('count')) is int
                        and country['count'] < MAX_GENERALS
                        and joined[1] not in country.setdefault('joined', [])):
                    country['count'] += 1
                    country['joined'].append(joined[1])
                invalidate(mem)
                # The new general is placed in our country; the hero castle's
                # own list is the receipt. Without a due nobody opens it and
                # the join stays "unclassified" while the country count and
                # the visible garrison disagree (g1163 2026-11-13 22:5x:
                # カシュー joined, no garrison listed him).
                _schedule_recruit_roster_read(mem)
                _record(mem, 'recruit_join_announced', general=joined[1], month=sub.get('key'),
                        observed_metric={'placement': 'unclassified'},
                        reason='募集の実加入告知を確認。配置は次の在城一覧で照合する')
    if candidate and candidate not in sub.setdefault('candidate_names', []):
        sub['candidate_names'].append(candidate)
    if candidate and not sub.get('paid_candidates'):
        # v16 may already have entered the old 8-observation abort. The
        # measured paid candidate screen is new progress, so recover once;
        # repeated/unknown screens can never reset this second bound again.
        sub['paid_candidates'] = True
        sub['presses'] = 0
        sub.pop('aborted', None)
        _record(mem, 'recruit_candidates_seen', general=candidate,
                reason='募集費50G支払い後の候補紹介を実測し、上限付き候補選択へ進む')
    sub['presses'] = int(sub.get('presses', 0)) + 1
    limit = (CHIKUJOU_SUB_LIMIT if sub['kind'] == 'chikujou' else
             EGG_RITUAL_LIMIT if sub.get('stage') == MonthSubStage.RECOVERING else
             RECRUIT_CANDIDATE_LIMIT if sub.get('paid_candidates') else MONTH_SUB_LIMIT)
    if sub.get('aborted') or sub['presses'] > limit:
        if not sub.get('aborted'):
            sub['aborted'] = True
            metric = {'text': screen.text[-40:]}
            if sub.get('kind') == 'chikujou':
                # docich#6234: keep the castle-scan state so the next abort
                # distinguishes direction oscillation from label mismatch.
                metric['build_scroll'] = _chikujou_scroll_abort_state(sub.get('build_scroll'))
            _record(mem, 'month_sub_abort', screen=kind, observed_metric=metric,
                    reason='月一の未測定画面が上限回数で終わらないためBで離脱')
        backs = int(sub.get('abort_backs') or 0) + 1
        sub['abort_backs'] = backs
        if backs >= MONTH_SUB_ABANDON_BACKS:
            # The menu keeps offering the same sub-action while B cannot close
            # it, so the abort path has to end somewhere: g1163 2026-11-11
            # 23:08-23:25 flipped month menu and shop list every 1.5 s and the
            # repetition detector latched screen_stalled. Drop the sub for this
            # month, mark its menu entry done and let the month plan move on.
            shop = mem.get('shop')
            # docich#5046: a recovery abandoned after its quote was accepted
            # may already have been paid. 'skipped' claims it was not done and
            # lets the same month reopen and repay it; the payment stays
            # 'unverified' instead (never retried, like a lost receipt).
            status = ('unverified' if sub.get('kind') == 'egg'
                      and sub.get('stage') == MonthSubStage.RECOVERING else 'skipped')
            if isinstance(shop, dict) and sub.get('kind') in shop:
                shop[sub['kind']] = status
                if status == 'unverified':
                    _keep_egg_receipt(shop, sub)
            _note_chikujou_tried(shop, sub)
            _drop_month_sub(mem)
            _record(mem, 'month_sub_abandoned', screen=kind,
                    observed_metric={'backs': backs, 'kind': sub.get('kind'),
                                     'shop_status': status},
                    reason='離脱のBで閉じない月一画面を上限回数で諦め、今月は実行しない')
            return [pad('b')]
        # B cannot close a plain message box (g662: 109 B, 300 s, corner
        # ended). After a bounded number of ignored Bs, a dialogue with no
        # menu cursor and no yes/no is advanced with A - A on plain text
        # cannot choose a purchase - then B is tried again.
        if (backs > MONTH_SUB_ABORT_B_LIMIT and screen.hand is None and kind == 'text'
                and not (screen.has('うむッ') or screen.has('いかんッ'))
                and backs % 2 == 0 and backs <= MONTH_SUB_ABORT_B_LIMIT + 2 * RECRUIT_CANDIDATE_LIMIT):
            if not sub.get('abort_text_advance'):
                sub['abort_text_advance'] = True
                _record(mem, 'month_sub_abort_text_advance', screen=kind,
                        observed_metric={'backs': backs, 'text': screen.text[-40:]},
                        reason='離脱のBで進まない会話文のため、カーソル・確認のない文だけAで送る')
            return [pad('a')]
        return [pad('b')]
    if sub['kind'] == 'egg':
        return _egg_recovery_step(screen, mem, sub)
    if sub['kind'] == 'chikujou':
        return _chikujou_step(screen, mem, sub)
    if kind == 'yes_no' or (screen.has('うむッ') and screen.has('いかんッ')):
        # docich#6242: answering this prompt may send the fee. Mark the sub only
        # when this batch carries the final A; movement-only and unreadable
        # frames have not paid anything yet and must remain retryable.
        move = menu_to(screen, 'うむッ!')
        actions = menu_confirm_actions(screen, 'うむッ!', mem, move=move)
        if actions is None:
            return []
        if actions[-1] != pad('a'):
            return actions
        sub['confirm_sent'] = True
    else:
        actions = None
        sub['confirm_sent'] = True
    _record(mem, 'month_sub_step', screen=kind, choice=screen.selected,
            observed_metric={'kind': sub['kind'], 'presses': sub['presses'], 'text': screen.text[-60:]},
            reason='月一の実行画面を既定カーソルのまま決定')
    paid_recruit_advance = (
        sub['kind'] == 'recruit' and recruit_paid and not sub.get('aborted')
        and screen.hand is None
        and not (kind == 'yes_no' or (screen.has('うむッ') and screen.has('いかんッ')))
        and not screen.has('かいこに') and screen.kind not in RECRUIT_SHOP_KINDS
        and (kind == 'text' or _paid_recruit_dance_frame(screen, sub)))
    if paid_recruit_advance:
        return [hold_a(PAGE_TURN_HOLD_A_FRAMES if _worded_page(screen)
                       else FAST_FORWARD_HOLD_A_FRAMES)]
    return actions if actions is not None else [pad('a')]
