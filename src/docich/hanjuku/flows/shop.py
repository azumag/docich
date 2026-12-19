"""手順層: merchant lists, quantity input and soldier discharge."""
from __future__ import annotations

from ..state.session_phases import ArmyCheckStage
from ..state.regions import flow as _flow
import re

from ..os_layer.screen import Screen
from ... import hanjuku_chart as chart
from ...hanjuku_reference import weakest_general
from ..decision_log import _record
from .egg_recovery import MONTH_SUB_EXIT_KINDS
from ..os_layer.commands import (MERCHANT_LIST_PAD_FRAMES, MERCHANT_LIST_RELEASE_MS,
                                 menu_confirm_actions, menu_to, pad)
from ..os_layer.font import UNKNOWN
from ..os_layer.readers import ALL_CARD_NAMES, month_menu_ready, _current
from ..os_layer.roster import fixed_wage, run_identity
from ..strategy.bargains import (HOLD_CAP, held, hold_room, merchant_card_spendable,
                                 note_card_bought, plan_bargains, unknown_stock_ask)
from ..strategy.boss_cards import UNSEEN, note_card_purchase
from ..strategy.economy import (month_chart_step, MONTH_SUB_MENU_WAIT, SOLDIER_RECEIPT_PENDING_LIMIT, _army_count_increment, _egg_before_soldiers, _limit_soldier_refill,
                                _merchant_spendable, _month_key, _refresh_egg_priority, _reserve_general_repair,
                                _soldier_count_current, _soldier_count_scope, _soldiers_enough, refill_outcome,
                                soldier_enough)


def _merchant_pad(button):
    return pad(button, MERCHANT_LIST_PAD_FRAMES)


def _merchant_move_action(move):
    """Keep single-row merchant correction moves on the calibrated slow tap."""
    if not isinstance(move, dict):
        return move
    buttons = move.get('buttons')
    if (move.get('type') == 'pad'
            and isinstance(buttons, list) and len(buttons) == 1):
        return _merchant_pad(buttons[0])
    return move


def _merchant_quote_decline(screen, mem, shop, want, reason):
    # Close the rejected quote and its digit editor instead of reopening the
    # same cached target on the next frame. Other cards/owners/reserves stay.
    if shop.get('items') and shop['items'][0][0] == want[0]:
        shop['items'].pop(0)
    shop['want'] = None
    _record(mem, 'buy_skip', card=want[0], qty=want[1], price=want[2],
            gold=(screen.header or {}).get('gold'), deviation_reason=reason,
            reason='商人の実見積・同月所持金と、全賃金・未払回復等の予約を照合できないため購入を見送る')
    return [pad('b')]


QUOTE_STALL_LIMIT = 4      # identical visible quotes before the decline is forced


def _quote_prompt_visible(screen):
    """The merchant's price confirmation is on screen (うむッ!/いかんッ!)."""
    text = screen.text or ''
    return (re.search(r'\d+こで\d+Gになりまんな', ''.join(text.split())) is not None
            and 'うむッ' in text and 'いかんッ' in text)


def _quote_row_matches(screen, mem, shop, want, value):
    """The read quote is exactly this planned row and still affordable.

    ``selected`` is not required: on a fading frame the hand/choice word may be
    unreadable while the quote line（NこでNGになりまんな）still is. Both the
    quantity and the total must equal the planned row, and the same reserved
    funds check as the visible-selection path must pass.
    """
    if not isinstance(want, list) or len(want) != 3:
        return False
    name, target, price = want
    if (not isinstance(name, str) or type(target) is not int or target <= 0
            or type(price) is not int or price <= 0 or value != target):
        return False
    quotes = re.findall(r'(\d+)こで(\d+)Gになりまんな',
                        ''.join((screen.text or '').split()))
    if (len(quotes) != 1 or int(quotes[0][0]) != value
            or int(quotes[0][1]) != value * price):
        return False
    spendable = merchant_card_spendable(mem, shop, screen.header, name, price)
    return spendable is not None and int(quotes[0][1]) <= spendable


def _record_quote_purchase(screen, mem, shop, want, value):
    """Book one confirmed merchant purchase: ledger, last_buy, buy record.

    Runs before the A that accepts the quote (as the visible-selection path
    always did): the ledger first, then ``last_buy`` so a refusal can undo the
    row, then the record and the queue pop. Never leaves ``want`` behind.
    """
    bought = shop.setdefault('bought', [])
    bought.append([want[0], value, want[2]])
    # The ledger first: a known kind takes the copies, an unknown one stays
    # unknown for note_card_purchase below to record as UNSEEN (one of the
    # two, never both).
    note_card_bought(mem, want[0], value)
    shop['last_buy'] = {'row': [want[0], value, want[2]],  # undone if refused
                        'gold': (screen.header or {}).get('gold')}
    extra = want[0] in (shop.get('bargain_cards') or [])
    _record(mem, 'buy', card=want[0], qty=value, price=want[2],
            chart_step=month_chart_step(mem),
            strategy_variant='spare_cash_strong_cards' if extra else shop.get('variant', 'chart'),
            reason=('必要資金・予備費・買い足し上限を再確認し、安い強力札の購入を確定する'
                    if extra else 'チャート/予算計画どおりの個数を確認して購入'))
    note_card_purchase(mem, want[0], value)  # a boss card returns to its kit
    if shop.get('items') and shop['items'][0][0] == want[0]:
        shop['items'].pop(0)
    shop['want'] = None


def _quote_stall_watch(shop, screen):
    """True once the same visible quote has survived QUOTE_STALL_LIMIT reads.

    g1190 2026-11-18 10:26: a quote with no planned purchase kept pressing B,
    which does not close this confirmation; A/B alternated until screen_stalled
    ended the run. A single read still returns B (unread positions stay safe).
    """
    if not _quote_prompt_visible(screen):
        return False
    key = ''.join((screen.text or '').split())[:80]
    watch = shop.get('quote_stall') if isinstance(shop, dict) else None
    n = int(watch.get('n') or 0) + 1 if isinstance(watch, dict) and watch.get('key') == key else 1
    if isinstance(shop, dict):
        shop['quote_stall'] = {'key': key, 'n': n}
    return n >= QUOTE_STALL_LIMIT


def _quote_stall_decline(screen, mem, shop, want, reason):
    """Select いかんッ! for a stalled quote; fall back to the old no-op B."""
    if isinstance(shop, dict):
        shop.pop('quote_stall', None)
    row = want if isinstance(want, list) and len(want) == 3 else [None, 0, 0]
    _record(mem, 'buy_skip', card=row[0], qty=row[1], price=row[2],
            gold=(screen.header or {}).get('gold'), deviation_reason=reason,
            reason='同じ値段確認が続きBでは閉じないため、いかんッ!を選んで購入を見送る')
    move = menu_to(screen, 'いかんッ!')
    actions = menu_confirm_actions(screen, 'いかんッ!', mem, move=move)
    if actions is not None:
        return actions
    return [pad('b')]


SHOP_EXIT_LIMIT = 4    # owner 2026-11-26: 買わずに開閉を繰り返す商人は閉じる
SHOP_LOOP_ALERT_LIMIT = 2   # 買わずに2回開閉したらループとして issue を出す
SHOP_UNREADABLE_LIMIT = 8   # unreadable list/quantity frames before cancelling the visit


def _record_shop_exit(mem, shop, screen, reason, *, listed=None):
    """Record a merchant-list exit that spends nothing (diagnostic, no behavior change)."""
    items = (shop or {}).get('items') or []
    # owner 2026-11-26: 「商人のメニューを開いては閉じる」ループを止める。購入が
    # 一度も成立しないまま同じ月で退出が上限に達したら、その商人は当月
    # 閉じる（次の再入で何も買えないまま開閉を繰り返さない）。
    if isinstance(shop, dict):
        counts = mem.setdefault('shop_exit_counts', {})
        key = shop.get('key')
        exits = int(counts.get(key) or 0) + 1
        counts[key] = exits
        # owner 2026-11-26: ループが実際に起きたら issue を発行する
        # （fault_issue.note_decision_faults がこの決定を拾う）。閉じるより
        # 早い段階（2回）で知らせ、閉じるのは従来どおり4回。
        if (exits >= SHOP_LOOP_ALERT_LIMIT and not shop.get('bought')
                and not shop.get('loop_alerted')):
            shop['loop_alerted'] = True
            _record(mem, 'shop_reenter_loop', month=shop.get('key'),
                    observed_metric={'exits': exits, 'limit': SHOP_LOOP_ALERT_LIMIT,
                                     'reason': reason,
                                     'plan_month': mem.get('month')},
                    reason='購入なしの開閉が繰り返されたため、ループとして記録する')
        if exits >= SHOP_EXIT_LIMIT and not shop.get('bought') and not shop.get('closed'):
            shop['closed'] = True
            shop['merchant_closed'] = True
            _record(mem, 'shop_reenter_limit', month=shop.get('key'),
                    observed_metric={'exits': exits, 'limit': SHOP_EXIT_LIMIT,
                                     'reason': reason,
                                     'plan_month': mem.get('month')},
                    reason='購入なしの開閉が上限に達したため、当月この商人を閉じる')
    _record(mem, 'shop_list_exit', month=(shop or {}).get('key'),
            observed_metric={'reason': reason, 'planned': [list(row) for row in items[:4]],
                             'listed': dict(listed or {}),
                             'bargain_cards': list((shop or {}).get('bargain_cards') or []),
                             'header_month': _month_key(screen.header),
                             'mem_month': mem.get('month'), 'merchant_done': (shop or {}).get('merchant_done')},
            reason='商人の品揃えを見ずに一覧から戻ったため、購入せず終了した理由を記録する')


HOLD_LIMIT_PRESS_LIMIT = 4     # A presses on one refusal message before leaving the shop


def holding_limit_message(screen: Screen) -> bool:
    """The merchant refused a card: う〜んそれいじょうもてないようですな!

    Match a short fragment: the wavy dash and the exclamation mark may not be
    in the font table, and only part of the line may be read.
    """
    return 'もてない' in ''.join(screen.text.split())


def _holding_limit_step(screen: Screen, mem, shop):
    """Close the merchant's refusal and retire that kind for this visit.

    The message sits over the still-visible price list, so it classifies as
    shop_list while the hand cursor is hidden (planning then waits for a
    cursor that never comes: live 2026-11-06, no input for 78 observations).
    A refusal is evidence that the kind's ledger was too low; the count is
    unknown again and the kind is not asked for twice (owner 2026-11-22:
    halving the ask and re-probing spent a refusal round-trip per try).
    ``_holding_limit_step`` still closes the message with a bounded number of
    A presses. Soldiers use another editor and stay.
    """
    if not isinstance(shop, dict):
        return [pad('b')]
    if shop.get('hold_limit_open') is not True:
        shop['hold_limit_open'] = True
        shop['hold_limit_presses'] = 0
        _learn_holding_limit(screen, mem, shop)
    presses = shop.get('hold_limit_presses')
    presses = presses + 1 if type(presses) is int and presses >= 0 else 1
    shop['hold_limit_presses'] = presses
    # A message that A cannot clear must not become the next endless hold.
    return [pad('a')] if presses <= HOLD_LIMIT_PRESS_LIMIT else [pad('b')]


def _learn_holding_limit(screen: Screen, mem, shop):
    """The refusal proves one kind's ledger wrong: unknown it and drop it today.

    A refusal was previously turned into a learned ceiling and a halved retry
    (v1329 bisected it). The owner's rule (2026-11-22) is difference
    management: a refusal means the count is not known, so the kind's ledger
    key is removed and this visit stops asking for it. Other kinds are
    separate 99-copy limits (measured) and continue. A refusal that cannot be
    tied to one request still stops every card this visit. A ``last_buy`` whose
    gold was seen to leave the hand is settled, so the refusal belongs to the
    pending ``want``; with unreadable gold neither can be told apart.
    """
    last = shop.get('last_buy')
    row = last.get('row') if isinstance(last, dict) else None
    bought = shop.get('bought')
    gold = (screen.header or {}).get('gold')
    gold_known = type(gold) is int and isinstance(last, dict) and type(last.get('gold')) is int
    paid_nothing = gold_known and gold >= last['gold']
    last_paid = gold_known and gold < last['gold']
    want = shop.get('want')
    want_ok = (isinstance(want, list) and len(want) == 3 and isinstance(want[0], str)
               and type(want[1]) is int and want[1] > 0)
    # Snapshot the pre-refusal shop state before mutating shop.pop/shop['want'] below.
    last_buy_snapshot = ({**last, 'row': list(last['row']) if isinstance(last.get('row'), list) else last.get('row')}\
                     if isinstance(last, dict) else last)
    want_snapshot = list(want) if isinstance(want, list) else want
    if paid_nothing and isinstance(row, list) and isinstance(bought, list) and bought and bought[-1] == row:
        bought.pop()                      # refused, not bought: do not count it
        attempt = row
        attribution = 'last_buy'
    elif want_ok and (not isinstance(last, dict) or last_paid):
        attempt = want                    # refused before any quantity was confirmed
        attribution = 'want'
    else:
        attempt = None                    # cannot tie the message to one request
        attribution = None
    shop.pop('last_buy', None)
    shop['want'] = None
    shop['hold_limit'] = int(shop.get('hold_limit') or 0) + 1
    items = [list(r) for r in (shop.get('items') or [])]
    name = qty = None
    if (isinstance(attempt, list) and len(attempt) >= 2 and isinstance(attempt[0], str)
            and type(attempt[1]) is int and attempt[1] > 0):
        name, qty = attempt[0], attempt[1]
    held_before = held(mem, name) if name else None
    if name is None:
        dropped, items = items, []        # unattributable: stop buying cards this visit
    else:
        # Owner 2026-11-29: the refusal proves field + ask > 99, so the kind is
        # treated as full until a read says otherwise. Keeping the old count
        # (or dropping it to unknown) made the next visit ask again: with an
        # unknown kind the small-lot fallback would repeat the same refusal.
        # A full field-list read is booked and overwrites this 99 with the
        # measured value (ledger_drift) instead of halving/re-asking.
        # UNSEEN is untouched (this is not a purchase).
        stock = mem.setdefault('card_stock', {})
        if isinstance(stock, dict):
            stock[name] = HOLD_CAP
            inferred = mem.setdefault('card_stock_inferred_full', {})
            if isinstance(inferred, dict):
                inferred[name] = True
        # S3: the refusal proved the ledger wrong for this kind; re-read the
        # whole field list instead of trusting the remaining entries.
        from ..strategy import card_census as _card_census
        _card_census.demand(mem, 'holding_limit_refusal')
        dropped = [r for r in items if r[0] == name]
        items = [r for r in items if r[0] != name]
    # Full holdings snapshot so a later refusal can be split between a
    # per-card cap and a whole-hand cap: per-name stock and its total, this
    # visit's buys (untruncated), and the pre-refusal value of the refused kind.
    stock = mem.get('card_stock')
    stock = {k: v for k, v in stock.items() if type(v) is int} if isinstance(stock, dict) else {}
    _record(mem, 'buy_skip', card=name, qty=qty, deviation_reason='holding_limit',
            observed_metric={'message': screen.text, 'dropped': dropped,
                             'attribution': attribution,
                             'held_before': held_before,
                             'ledger_after': (mem.get('card_stock') or {}).get(name),
                             'cap': HOLD_CAP,
                             'card_stock': dict(stock), 'card_stock_total': sum(stock.values()),
                             'card_bought_unseen': dict(mem.get(UNSEEN) or {}),
                             'bought': ([list(r) if isinstance(r, (list, tuple)) else r for r in bought]
                              if isinstance(bought, list) else bought),
                             # Record the full post-refusal queue and shop context,
                             # not just the first few dropped rows.
                             'items': [list(r) for r in items],
                             'shop_state': {'hold_limit': shop.get('hold_limit'),
                                            'hold_limit_open': shop.get('hold_limit_open'),
                                            'hold_limit_presses': shop.get('hold_limit_presses'),
                                            'last_buy': last_buy_snapshot,
                                            'want': want_snapshot,
                                            'gold': gold}},
            reason='所持上限で断られたため、この札の所持を未知にし、この訪問ではこの札をやめる(半分で聞き直さない)')
    shop['items'] = items


def _event_merchant_month(mem, shop, header):
    """当月の月イチ行商人として開いた店の月キー。通常の商人は None。"""
    shop_key = shop.get('key') if isinstance(shop, dict) else None
    month = _month_key(header) or shop_key
    if month is None:
        return None
    if mem.get('event_merchant_visit') == month:
        return month
    if shop_key == month and isinstance(shop, dict) and shop.get('event_merchant') is True:
        return month
    return None


def _finish_event_merchant_exit(mem, shop, header):
    """行商人の店を出た当月だけ記録し、通常商人の再入判定を変えない。"""
    month = _event_merchant_month(mem, shop, header)
    if month is not None:
        mem['event_merchant_done'] = month
        if isinstance(shop, dict):
            # The event merchant shares the month's shop row so payments and
            # reserves survive, but its listing/plan must not close or reuse
            # the ordinary month_menu merchant. Bought rows/card_stock remain
            # as payment facts; the next ordinary plan re-reads the lineup.
            shop.pop('event_merchant', None)
            for key in ('bargain_planned', 'bargain_listing_planned',
                        'listed', 'bargain_skip_reason',
                        'listing_scan', 'listing_scan_complete'):
                shop.pop(key, None)


MERCHANT_SCAN_BATCH = 1
MERCHANT_SCAN_PRESS_LIMIT = 48


def _merchant_visible_rows(screen):
    """Readable priced rows in the currently visible merchant window."""
    rows = []
    for line in screen.lines:
        if line.y < 32:
            continue   # the dated gold header can otherwise parse as a fake "のつき" card
        joined = ''.join(line.words(120, 256))
        # Numeric cash headers (for example 300G) are not product names.
        m = re.match(r'^([^\d\s]+)(\d+)G$', joined)
        if m:
            rows.append((line.y, m.group(1), int(m.group(2))))
    return rows


def _scan_down_actions():
    actions = [_merchant_pad('down')]
    for _ in range(MERCHANT_SCAN_BATCH - 1):
        actions.extend([{'type': 'wait', 'ms': MERCHANT_LIST_RELEASE_MS}, _merchant_pad('down')])
    return actions


def _merchant_row_index(rows, hand):
    """Nearest visible priced row for the hand cursor, or None."""
    if hand is None or not rows:
        return None
    hand_y = hand[1] + 6
    return min(range(len(rows)), key=lambda index: abs(rows[index][0] - hand_y))


def _merchant_listing_scan_step(shop, rows, screen):
    """Scan the paginated merchant list before spending the visit budget.

    Only the first window is visible when the shop opens. Treating that window
    as the whole catalogue fills the capped budget with cheap low-priority rows
    and never discovers ファバード/エンジェリン lower in the list. Down inputs
    are harmless in this list, so scan in small batches while every frame is
    re-read; overlapping windows preserve every intermediate row.
    """
    if not isinstance(shop, dict) or shop.get('listing_scan_complete') is True:
        return None
    existing_scan = shop.get('listing_scan') if isinstance(shop.get('listing_scan'), dict) else None
    if existing_scan is None and len(rows) < 8:
        # Eight rows fill the merchant window. Fewer rows are already the
        # complete catalogue, so there is no hidden lower page to discover.
        return None
    valid = rows and all(name in ALL_CARD_NAMES for _, name, _ in rows)
    scan = shop.setdefault('listing_scan', {})
    if not valid:
        unread = int(scan.get('unreadable') or 0) + 1
        scan['unreadable'] = unread
        if unread < SHOP_UNREADABLE_LIMIT:
            return []
        # Fail open to the historical visible-window behaviour rather than
        # owning the shop forever on a faded or OCR-hostile frame.
        scan['complete'] = True
        shop['listing_scan_complete'] = True
        return None

    scan['unreadable'] = 0
    seen = scan.setdefault('seen', {})
    order = scan.setdefault('order', [])
    new_names = []
    for _, name, price in rows:
        if name not in seen:
            # Downward scanning discovers rows in catalogue order. Keeping
            # that order lets the purchase step move back to a target even
            # when the scan ended on a different window.
            order.append(name)
            new_names.append(name)
        seen[name] = price
    fingerprint = [name for _, name, _ in rows]
    cursor_y = screen.hand[1] if screen.hand else None
    cursor_index = _merchant_row_index(rows, screen.hand)
    presses = int(scan.get('presses') or 0)
    if presses == 0:
        scan.update(first_fp=fingerprint, last_fp=fingerprint,
                    last_cursor=cursor_y, last_cursor_index=cursor_index,
                    same_batches=0, stale_batches=0,
                    scrolled=False)
    else:
        same = fingerprint == scan.get('last_fp') and cursor_y == scan.get('last_cursor')
        scan['same_batches'] = int(scan.get('same_batches') or 0) + 1 if same else 0
        scan['stale_batches'] = 0 if new_names else int(scan.get('stale_batches') or 0) + 1
        if fingerprint != scan.get('first_fp'):
            scan['scrolled'] = True
        wrapped = scan.get('scrolled') and fingerprint == scan.get('first_fp')
        bottom = (same and cursor_index == len(rows) - 1
                  and scan['same_batches'] >= (2 if cursor_y is not None else 4))
        cycled = (scan.get('scrolled') and scan['stale_batches'] >= 2
                  and presses >= MERCHANT_SCAN_BATCH * 4)
        # A catalogue that fits exactly in the eight-row window never changes
        # its fingerprint: down at the bottom simply wraps the hand to the top.
        # Without this proof the old scan confused that full catalogue with a
        # paginated one and kept cycling until the hard 48-press cap (owner
        # report 2026-12-20: the cursor went around and around before buying).
        last_index = scan.get('last_cursor_index')
        # The scan only ever sends down. In a scrolling catalogue the hand can
        # therefore advance or remain at the bottom while the window moves, but
        # it cannot move back to a smaller visible row. A backward cursor jump
        # with an unchanged fingerprint is the wrap proof for a catalogue that
        # fits entirely in the window.
        unscrolled_wrap = (not scan.get('scrolled') and fingerprint == scan.get('first_fp')
                           and type(last_index) is int and type(cursor_index) is int
                           and cursor_index < last_index)
        if wrapped or bottom or cycled or unscrolled_wrap or presses >= MERCHANT_SCAN_PRESS_LIMIT:
            if unscrolled_wrap:
                scan['no_scroll_wrap'] = True
            scan['complete'] = True
            shop['listing_scan_complete'] = True
            return None

    scan['last_fp'] = fingerprint
    scan['last_cursor'] = cursor_y
    scan['last_cursor_index'] = cursor_index
    scan['presses'] = presses + MERCHANT_SCAN_BATCH
    return _scan_down_actions()


def _merchant_menu_move(screen, shop, name, rows):
    """One re-observed move toward a visible merchant row.

    The merchant list is circular. Once the scan has proved that the whole
    catalogue fits in the window, use the short circular direction:
    top→bottom is one up press, not seven down presses. Hidden/paginated
    catalogues keep the plain visible-row move.
    """
    move = _merchant_move_action(menu_to(screen, name))
    if not (isinstance(move, dict) and move.get('type') == 'pad'
            and move.get('buttons') in (['up'], ['down']) and len(rows) > 1):
        return move
    scan = shop.get('listing_scan') if isinstance(shop.get('listing_scan'), dict) else {}
    complete_window = scan.get('no_scroll_wrap') is True
    names = [row_name for _, row_name, _ in rows]
    current = _current(screen)
    if (not complete_window or current is None or len(set(names)) != len(names)
            or current[2] not in names or name not in names):
        return move
    current_index = names.index(current[2])
    target_index = names.index(name)
    forward = (target_index - current_index) % len(names)
    backward = (current_index - target_index) % len(names)
    button = 'down' if forward <= backward else 'up'
    if button == move.get('buttons')[0] or scan.get('reverse_wrap_failed') is True:
        scan.pop('wrap_move', None)
        return move
    if button == 'down':
        # This direction's wrap is the one the scan directly observed.
        scan.pop('wrap_move', None)
        return _merchant_pad(button)

    # Downward wrap is proved by the scan; upward wrap is strongly implied by
    # the circular list but is still a consequential purchase input. Retry one
    # dropped input, then permanently fall back to the plain visible-row move
    # for this vendor rather than pressing a dead reverse direction forever.
    pending = scan.get('wrap_move') if isinstance(scan.get('wrap_move'), dict) else None
    if (pending is not None and pending.get('target') == name
            and pending.get('button') == button
            and pending.get('start_index') == current_index):
        attempts = int(pending.get('attempts') or 0) + 1
        if attempts >= 2:
            scan['reverse_wrap_failed'] = True
            scan.pop('wrap_move', None)
            return move
        pending['attempts'] = attempts
    else:
        scan['wrap_move'] = {'target': name, 'button': button,
                             'start_index': current_index, 'attempts': 0}
    return _merchant_pad(button)


def _scanned_merchant_move(screen, shop, name, rows):
    """One move toward a scanned target outside the visible merchant window."""
    scan = shop.get('listing_scan') if isinstance(shop.get('listing_scan'), dict) else {}
    order = scan.get('order')
    if (shop.get('listing_scan_complete') is not True or name in [row[1] for row in rows]
            or not isinstance(order, list) or name not in order or not screen.hand):
        return None
    hand_y = screen.hand[1] + 6
    distances = [(abs(row_y - hand_y), index) for index, (row_y, _, _) in enumerate(rows)]
    if not distances:
        return None
    distance, row_index = min(distances)
    if distance > 2:
        return None
    current = rows[row_index][1]
    if current not in order:
        return None
    delta = order.index(name) - order.index(current)
    if delta == 0:
        return None
    return _merchant_pad('down' if delta > 0 else 'up')


def _shop_list_exit(mem, shop, screen):
    _finish_event_merchant_exit(mem, shop, screen.header)
    return [pad('b')]


def shop_step(screen: Screen, mem):
    shop = mem.get('shop')
    kind = screen.kind
    if kind in ('shop_list', 'text') and holding_limit_message(screen):
        return _holding_limit_step(screen, mem, shop)
    if isinstance(shop, dict) and shop.get('hold_limit_open'):
        shop['hold_limit_open'] = False   # the refusal is closed; a later one counts anew
    if kind == 'shop_exit_confirm':
        move = menu_to(screen, 'うむッ!')
        actions = menu_confirm_actions(screen, 'うむッ!', mem, move=move)
        if shop:
            if _event_merchant_month(mem, shop, screen.header) is None:
                shop['merchant_done'] = True
            _finish_event_merchant_exit(mem, shop, screen.header)
            # Leaving the shop abandons any unconfirmed selection: a want left
            # here kept the generic A away from another owner's quote for the
            # rest of the month (g1190 63-5 shape).
            shop['want'] = None
            # The next physical shop is a fresh vendor even when it shares the
            # monthly ledger. Allow its catalogue scan to be reset again.
            shop.pop('listing_scan_visit_reset', None)
        # Without a readable hand, the measured default cursor is うむッ (#960).
        return actions if actions is not None else [pad('a')]
    if kind == 'shop_quantity_prompt':
        if _quote_prompt_visible(screen):
            # The quote can be classified as the underlying "how many?" prompt
            # when that text is still legible. quantity_step records the row
            # before A; the blind A here spent the money without the buy.
            return quantity_step(screen, mem)
        return [pad('a')]
    if kind == 'shop_quantity':
        return quantity_step(screen, mem)
    # shop_list
    gold = (screen.header or {}).get('gold')
    month = _month_key(screen.header)
    if ((not shop or shop.get('key') != month) and month is not None
            and mem.get('event_merchant_visit') == month
            and mem.get('event_merchant_done') != month):
        # 月イチ行商人は month_menu のしょうにん選択より先に開く。前月の
        # 購入計画が残っているだけで当月計画を作っていないため、ここで通常の
        # 月初計画と同じ資金・予約・上限ガード付きプランを初期化する。
        from ..strategy.economy import _plan
        shop = _plan(mem, screen.header)
        if isinstance(shop, dict):
            shop['event_merchant'] = True
    if not shop or shop.get('key') != month:
        if isinstance(shop, dict):
            shop['want'] = None   # the list is from another month; no quote is pending
        _record_shop_exit(mem, shop, screen, 'month_key_mismatch')
        return _shop_list_exit(mem, shop, screen)
    spendable = _merchant_spendable(mem, shop, screen.header)
    if spendable is None:
        # A faded header is not permission or evidence of missing stock. Log
        # the silent exit: a quiet 'b' here once left a planned purchase unbought.
        shop['want'] = None       # B abandons the unconfirmed selection
        _record_shop_exit(mem, shop, screen, 'spendable_unreadable')
        return _shop_list_exit(mem, shop, screen)
    if ((shop.get('merchant_done') or shop.get('closed'))
            and not shop.get('listing_scan_visit_reset')):
        # A cart entered after the month's own merchant is a different
        # paginated catalogue despite sharing the monthly shop ledger.
        shop.pop('listing_scan', None)
        shop.pop('listing_scan_complete', None)
        shop['listing_scan_visit_reset'] = True
    rows = _merchant_visible_rows(screen)
    listed = {name: price for _, name, price in rows}
    scan_actions = _merchant_listing_scan_step(shop, rows, screen)
    if scan_actions is not None:
        return scan_actions
    scan = shop.get('listing_scan') if isinstance(shop.get('listing_scan'), dict) else {}
    if scan.get('seen'):
        listed.update(scan['seen'])
    if listed:
        # Month-end issue detection needs the merchant's actual lineup after
        # the list has closed. A later faded/empty frame must not erase it.
        shop['listed'] = dict(listed)
    plan_bargains(mem, shop, screen.header, listed=listed)
    had_items = bool(shop['items'])
    while shop['items']:
        name, qty = shop['items'][0]
        room = hold_room(mem, name)
        if room is None and name in (shop.get('bargain_cards') or []):
            # Unknown surplus kind: the bounded small lot is the most one
            # visit may ask (owner 2026-11-29). A chart/necessity row keeps
            # its old unknown-count ask.
            room = unknown_stock_ask(name)
        if room == 0:
            # The ledger already says the field holds the per-kind cap, so no
            # quantity can be sold. Asking anyway costs a full refusal
            # round-trip per card (g1163 2026-11-09 08:53-08:57: fifteen capped
            # bargain cards, 3.5 minutes of the month). Unknown kinds stay
            # unknown and are asked (a necessity), because a missing key is not
            # evidence of 99.
            _record(mem, 'buy_skip', card=name, qty=qty, gold=gold,
                    deviation_reason='holding_cap',
                    observed_metric={'held': held(mem, name), 'cap': HOLD_CAP,
                                     'card_stock': (mem.get('card_stock') or {}).get(name)},
                    reason='所持上限(種類ごと99)に達しているため商人に聞かずにこの札をやめる')
            shop['items'].pop(0)
            continue
        price = listed.get(name)
        available = merchant_card_spendable(mem, shop, screen.header, name, price)
        if (type(qty) is not int or qty <= 0 or price is None or price <= 0
                or available is None or price > available):
            _record(mem, 'buy_skip', card=name, qty=qty, price=price, gold=gold,
                    listed=dict(listed),
                    deviation_reason='invalid_quantity' if type(qty) is not int or qty <= 0
                                     else 'not_listed' if price is None else 'reserved_funds',
                    reason='商人の品揃えまたは全賃金・未払回復等を保持した購入予算の制約')
            shop['items'].pop(0)
            continue
        n = min(qty, available // price)
        if room is not None:
            # A necessity (chart/rebuy) keeps its ask when the kind is unknown,
            # but a known kind never asks past its remaining room.
            n = min(n, room)
        shop['items'][0] = [name, n]
        shop['want'] = [name, n, price]
        move = _merchant_menu_move(screen, shop, name, rows)
        # Merchant purchases are consequential and this list scrolls.  Do not
        # chain a multi-row cursor batch, nor append A before re-observing the
        # cursor: one dropped or duplicated directional input would otherwise
        # confirm the wrong row.  The calibrated single tap is slower, but the
        # next frame owns verification and only a cursor already on the target
        # receives A (owner report after #7422, 2026-12-20).
        if move == 'here':
            shop.pop('unread_selection', None)
            return [_merchant_pad('a')]
        if move is not None:
            shop.pop('unread_selection', None)
            return [move]
        if move is None:
            scanned_move = _scanned_merchant_move(screen, shop, name, rows)
            if scanned_move is not None:
                return [scanned_move]
            if shop.get('unread_selection') != name:
                shop['unread_selection_count'] = 0
                _record(mem, 'situation_held', screen=kind,
                        strategy_variant='shop_selection_unread', item=name,
                        observed_metric={'remaining_items': len(shop['items']),
                                         'hand_visible': screen.hand is not None},
                        reason='購入予定品は残っているがカーソルを読めないため商店一覧の所有を保持して再観測')
            shop['unread_selection'] = name
            count = int(shop.get('unread_selection_count') or 0) + 1
            shop['unread_selection_count'] = count
            if count >= SHOP_UNREADABLE_LIMIT:
                shop.pop('unread_selection', None)
                shop.pop('unread_selection_count', None)
                shop['want'] = None
                _record_shop_exit(mem, shop, screen, 'selection_unreadable', listed=listed)
                return _shop_list_exit(mem, shop, screen)
            return []
    if had_items is False:
        _record_shop_exit(mem, shop, screen, 'nothing_planned', listed=listed)
        if shop.get('merchant_done'):
            # g1190 99-7: the finished merchant was re-entered ~every 85
            # observations and nothing_planned kept closing it. Latch the
            # visit closed so no plan re-adds it; evidence stays recorded.
            if not shop.get('closed'):
                _record(mem, 'shop_reenter', month=shop.get('key'),
                        observed_metric={'header_month': _month_key(screen.header),
                                         'listed': dict(listed or {})},
                        reason='購入完了済みの商人へ予定品なしで再入したため、当月起こさないよう閉じる')
            shop['closed'] = True
            shop['merchant_closed'] = True
    # B leaves the list: no planned row was chosen, so an older want (from a
    # row the previous observation selected) is not a live quote any more.
    # Keeping it would block the generic A on another owner's purchase
    # confirmation for the rest of the month (g1190 63-5 shape).
    shop.pop('unread_selection', None)
    shop['want'] = None
    return _shop_list_exit(mem, shop, screen)


def _observe_soldier_receipt(screen, mem, directly_seen=None):
    """Add a refill once, after returning with its exact 1G/person payment."""
    shop = mem.get('shop') or {}
    receipt = shop.get('soldier_receipt') or {}
    if receipt.get('status') != 'pending':
        return
    # docich#6053: the menu-wait bound below only counts frames where the
    # month menu reads ready. A payment confirmation parked over the menu
    # keeps month_menu_ready false on every observation, so 'pending' never
    # settled and month_step returned [] until the run hit screen_stalled
    # (g1373). Bound the pending state itself on any frame; a receipt that
    # still cannot be verified is 'unverified', never 'paid'.
    receipt['pending_observations'] = int(receipt.get('pending_observations') or 0) + 1
    header = screen.header
    month = _month_key(header) if header else None
    gold = (header or {}).get('gold')
    before, qty = receipt.get('gold_before'), receipt.get('qty')
    same_month = month == receipt.get('key') and month is not None
    left = (screen.kind in MONTH_SUB_EXIT_KINDS
            or (month is not None and not same_month))
    paid = (not left and same_month and type(before) is int and type(gold) is int
            and type(qty) is int and qty > 0 and before - gold == qty)
    if paid:
        receipt['payment_seen'] = True
        if directly_seen is not None:
            receipt['direct_total_after_payment'] = directly_seen
    if not left and not month_menu_ready(screen):
        # docich#6072: a paid refill whose confirmation dialog never becomes a
        # ready month menu used to return forever (``paid`` short-circuited the
        # bound), leaving the receipt 'pending' and month_step emitting no
        # input until the corner stalled. The pending window is a bound, not a
        # paid exception: once it is spent the receipt settles either way and
        # the caller can proceed.
        if receipt['pending_observations'] < SOLDIER_RECEIPT_PENDING_LIMIT:
            return
        receipt['status'] = 'unverified'
        if paid:
            receipt['status'] = 'paid'
    if (receipt.get('status') == 'pending' and not left and not paid
            and (gold is None or gold == before)):
        receipt['menu_wait'] = int(receipt.get('menu_wait') or 0) + 1
        if receipt['menu_wait'] < MONTH_SUB_MENU_WAIT:
            return
    receipt['status'] = 'paid' if paid else 'unverified'
    if paid and directly_seen is None and type(receipt.get('direct_total_after_payment')) is int:
        directly_seen = receipt['direct_total_after_payment']
        mem['soldiers_seen'] = directly_seen
        mem['soldiers_seen_key'] = month
        mem['soldiers_seen_basis'] = 'screen_total'
    count_before = receipt.get('soldiers_before')
    added = paid and directly_seen is None and type(count_before) is int
    if added:
        mem['soldiers_seen'] = count_before + qty
        mem['soldiers_seen_key'] = month
        mem['soldiers_seen_basis'] = 'observed_plus_paid_refill'
    elif directly_seen is None:
        # Missing payment or a stale/missing baseline cannot establish the
        # army total. Retain the old value for history, but not its freshness.
        mem.pop('soldiers_seen_key', None)
        mem['soldiers_seen_basis'] = 'unverified_refill'
    _record(mem, 'soldier_refill_receipt', month=receipt.get('key'),
            observed_metric={'qty': qty, 'gold_before': before, 'gold_after': gold,
                             'soldiers_before': count_before,
                             'soldiers_after': mem.get('soldiers_seen')
                             if mem.get('soldiers_seen_key') == month and same_month else None,
                             'basis': mem.get('soldiers_seen_basis')},
            resulting_event='paid' if paid else 'unverified',
            reason=('兵士補充の支払いを確認し、当月に読んだ兵士数へ購入人数を一度だけ加算'
                    if added else '兵士補充後の実人数表示を優先して記録'
                    if paid and directly_seen is not None else
                    '購入または購入前の兵士数を照合できないため人数を推測で加算しない'))


def quantity_step(screen: Screen, mem, soldiers=False):
    shop = mem.get('shop') or {}
    if soldiers:
        # Keep full wage/egg/repair clamps even while the free inspection is
        # in charge: its early return must not retain an unsafe saved budget.
        _reserve_general_repair(mem, shop, (screen.header or {}).get('gold'))
        _refresh_egg_priority(mem, shop, screen.header)
        _limit_soldier_refill(mem, shop, screen.header, payment=True)
        state = _flow(mem).get('army_count_check')
        scope = _soldier_count_scope(mem, screen.header)
        if mem.get('_run_identity') is not None and scope is None:
            # A save can resume inside the month menu before the chapter is
            # observable. Cancel this editor without confirming a purchase;
            # otherwise the missing chapter makes every observation a hold.
            header = screen.header or {}
            key = _month_key(header) if header.get('year') is not None and header.get('month') is not None else None
            identity = run_identity(mem.get('_run_identity'))
            if (identity is not None and mem.get('chapter') is None
                    and mem.get('resume_chapter_pending') is True
                    and type(header.get('year')) is int and header['year'] > 0
                    and type(header.get('month')) is int and 1 <= header['month'] <= 12
                    and key == mem.get('month') == shop.get('key')
                    and not shop.get('soldier_receipt') and not _flow(mem).get('month_sub')
                    and screen.has('じゅうじキー') and screen.has('かわりますぞ')):
                cancel = shop.get('chapterless_refill_cancel')
                if cancel is None:
                    cancel = shop['chapterless_refill_cancel'] = {'identity': identity, 'key': key, 'presses': 0}
                    refill_outcome(mem, shop, 'unverified', reason='章が未確認の再開時は兵士購入を確定せず中止')
                    shop['soldiers_done'] = True
                if (isinstance(cancel, dict) and cancel.get('identity') == identity
                        and cancel.get('key') == key and shop.get('soldiers_done') is True):
                    return [pad('b')] if _army_count_increment(cancel, 'presses', 4) <= 3 else []
            # g1190-ch1fresh: an unscoped editor that stays unscoped for many
            # observations never releases. The resume path above is a narrow
            # escape; hold a bounded count first (a transient chapter=None can
            # still resolve), then cancel so the month can leave.
            hold = mem.get('unscoped_refill_hold')
            if not isinstance(hold, dict) or hold.get('key') != key:
                hold = mem['unscoped_refill_hold'] = {'key': key, 'count': 0}
            hold['count'] = int(hold.get('count') or 0) + 1
            if hold['count'] >= UNSCOPED_REFILL_LIMIT:
                mem.pop('unscoped_refill_hold', None)
                shop['soldiers_done'] = True
                _record(mem, 'unscoped_refill_abandoned', month=key,
                        observed_metric={'holds': hold['count'], 'chapter': mem.get('chapter')},
                        reason='章が解決せず数量入力画面が有限回を超えても保留されるため、当月の補充を諦めて月を進める')
                return [pad('b')]
            return []  # a faded month/header cannot authorize a runtime purchase
        if (scope is not None and isinstance(state, dict) and state.get('scope') == scope
                and state.get('stage') == ArmyCheckStage.MEASURED
                and not _soldier_count_current(mem, screen.header)
                and not shop.get('soldier_receipt')):
            # A prior inspection is not authority to pay after its actual
            # total becomes unreadable. Preserve the exhausted read budget.
            state.update(stage=ArmyCheckStage.CLOSING, result='unverified')
            refill_outcome(mem, shop, 'unverified', reason='確認後の実兵数が未読になったため補充を確定せず中止')
            shop['soldiers_done'] = True
            _record(mem, 'army_count_unverified', month=scope[-1],
                    reason='確認後の実兵数が未読になったため補充を確定せず戻る。確認予算を増やさない')
        if (scope is not None and not _soldier_count_current(mem, screen.header)
                and not shop.get('soldier_receipt')
                and (not isinstance(state, dict) or state.get('scope') != scope)):
            state = _flow(mem)['army_count_check'] = {'scope': scope, 'stage': ArmyCheckStage.REQUESTED, 'observations': 0}
            mem.pop('soldiers_seen_key', None)
        if (scope is not None and isinstance(state, dict) and state.get('scope') == scope
                and state.get('stage') == ArmyCheckStage.UNVERIFIED
                and not _soldier_count_current(mem, screen.header)):
            refill_outcome(mem, shop, 'unverified', reason='実兵数を確認できない補充画面では数量を確定せず中止')
            shop['soldiers_done'] = True
            state.update(stage=ArmyCheckStage.CLOSING, result='unverified')
            return [pad('b')]  # a reopened unread editor still cannot authorize payment
        if (scope is not None and isinstance(state, dict) and state.get('scope') == scope
                and state.get('stage') != ArmyCheckStage.MEASURED):
            if state.get('stage') not in (ArmyCheckStage.OPENING, ArmyCheckStage.REQUESTED, ArmyCheckStage.QUANTITY_REQUESTED, ArmyCheckStage.CLOSING):
                state.update(stage=ArmyCheckStage.CLOSING, result='unverified')
            if state.get('stage') == ArmyCheckStage.CLOSING:
                return [pad('b')] if _army_count_increment(state, 'exit_presses', 4) <= 3 else []
            if _soldier_count_current(mem, screen.header):
                state.update(stage=ArmyCheckStage.CLOSING, result='measured')
                return [pad('b')]
            if _army_count_increment(state, 'quantity_reads', 4) >= 4:
                state.update(stage=ArmyCheckStage.CLOSING, result='unverified')
                refill_outcome(mem, shop, 'unverified', reads=state['quantity_reads'],
                               reason='補充画面で実人数を有限回読めないため数量を確定せず中止')
                _record(mem, 'army_count_unverified', month=scope[-1],
                        reason='実人数を読み取れないため補充の確定をせず戻る。兵数は未確認のまま保持')
                return [pad('b')]
            return []
        if _egg_before_soldiers(shop) and not shop.get('soldier_receipt'):
            # This is where the army total first becomes visible. Leave the
            # old quantity plan before sending a purchase confirmation.
            return [pad('b')]
        if _soldiers_enough(mem, shop, screen.header) and not shop.get('soldier_receipt'):
            # Owner (2026-10-11): そもそも兵士も十分いるから兵士も買わなくていい
            # (g684 2-12: 79 read, 75 more bought, 105G -> 30G).
            if not shop.get('soldiers_done'):
                _record(mem, 'soldier_refill_skip', month=shop.get('key'),
                        observed_metric={'soldiers': mem.get('soldiers_seen'),
                                         'planned': shop.get('soldiers'), 'enough': soldier_enough(mem)},
                        reason='当月の兵士数が十分なため兵士補充を行わず資金を残す')
            shop['soldiers'] = 0
            shop['soldiers_done'] = True
            # g684 3-7: 133 soldiers meant no refill, but the saved 56G
            # pre-recruit budget still blocked recruitment at 86G. The
            # measured sufficient army fulfils that necessity without a
            # payment receipt; recheck the real spare cash on menu return.
            shop['soldiers_before_recruit_done'] = True
            if shop.get('recruit') == 'deferred_cash':
                shop['recruit'] = 'pending'
            return [pad('b')]
        receipt = shop.get('soldier_receipt') or {}
        if scope is not None and receipt:
            if (receipt.get('key') != scope[-1] or type(receipt.get('qty')) is not int
                    or not 0 < receipt['qty'] <= 99
                    or type(receipt.get('gold_before')) is not int
                    or receipt['gold_before'] < 0):
                return [pad('b')]
            if receipt.get('status') == 'pending':
                # Wait for the actual debit once; an unchanged editor must
                # neither repeat A nor strand this month indefinitely.
                waits = receipt.get('quantity_waits', 0)
                if type(waits) is not int or not 0 <= waits < 3:
                    receipt['status'] = 'unverified'
                    refill_outcome(mem, shop, 'unverified', qty=receipt.get('qty'),
                                   reason='確定入力後も数量画面が残り支払いを照合できない。補充できたとは扱わない')
                    shop['soldiers_done'] = True
                    return [pad('b')]
                receipt['quantity_waits'] = waits + 1
                return []
        if scope is not None and shop.get('soldiers_done') and not receipt:
            return [pad('b')]  # a saved done flag is not a new payment request
        if receipt.get('status') in ('paid', 'unverified') or receipt.get('payment_seen'):
            return [pad('b')]
        # Digits sit at x=216 (tens) and x=224 (ones). The hand on the ones
        # digit hides the tens digit, so keep the last tens digit seen.
        line = next((l for l in screen.lines if 'かわりますぞ' in l.known.replace(' ', '')), None)
        cells = dict(line.cells) if line else {}
        ones_ch, tens_ch = cells.get(224), cells.get(216)
        if tens_ch and tens_ch.isdigit() and screen.hand and screen.hand[0] < 200:
            shop['soldier_tens'] = int(tens_ch)
        tens_seen = shop.get('soldier_tens')
        if ones_ch and ones_ch.isdigit() and tens_seen is not None:
            value = tens_seen * 10 + int(ones_ch)
        else:
            value = None
            if screen.hand and screen.hand[0] >= 200:
                return [pad('left')]     # reveal the tens digit first
        target = shop.get('soldiers', 0)
    else:
        m = re.search(r'(\d+)こで', screen.text)
        value = int(m.group(1)) if m else None
        want = shop.get('want') or [None, 0, 0]
        target = want[1]
        if _quote_prompt_visible(screen):
            # The merchant's purchase confirmation is the shop flow's own step.
            # ``selected`` may be unreadable while the quote and its buttons are
            # visible; the quote line is then the evidence. The generic A used
            # to take this screen and spend the money without recording buy,
            # last_buy or card_stock (prod v1374 93-9), so the next list asked
            # for the same card again until the merchant refused it.
            if value == target and target:
                if _quote_row_matches(screen, mem, shop, want, value):
                    move = menu_to(screen, 'うむッ!')
                    actions = menu_confirm_actions(screen, 'うむッ!', mem, move=move)
                    if actions is None:
                        # No readable cursor still has the measured default on
                        # うむッ!; the row is recorded before that blind A.
                        _record_quote_purchase(screen, mem, shop, want, value)
                        return [pad('a')]
                    if actions[-1] == pad('a'):
                        _record_quote_purchase(screen, mem, shop, want, value)
                    return actions
                return _merchant_quote_decline(screen, mem, shop, want,
                                               'quote_or_reserved_funds')
            if _quote_stall_watch(shop, screen):
                return _quote_stall_decline(screen, mem, shop, want, 'quote_stall')
            return [pad('b')]
    if value is None or not screen.hand:
        if soldiers:
            return []
        count = int(shop.get('quantity_unreadable_count') or 0) + 1
        shop['quantity_unreadable_count'] = count
        if count < SHOP_UNREADABLE_LIMIT:
            return []
        shop.pop('quantity_unreadable_count', None)
        name, qty, price = want
        if shop.get('items') and shop['items'][0][0] == name:
            shop['items'].pop(0)
        shop['want'] = None
        _record(mem, 'buy_skip', card=name, qty=qty, price=price,
                gold=(screen.header or {}).get('gold'),
                deviation_reason='quantity_unreadable',
                observed_metric={'reads': count, 'hand_visible': screen.hand is not None},
                reason='行商人の数量入力を有限回読めないため、この購入を中止して一覧へ戻る')
        return [pad('b')]
    if not target:
        if _quote_stall_watch(shop, screen):
            return _quote_stall_decline(screen, mem, shop, want, 'quote_stall_no_target')
        return [pad('b')]
    shop.pop('quantity_unreadable_count', None)
    # Digit editor: hand x>=200 is the ones digit, a smaller x the tens digit.
    ones_selected = screen.hand[0] >= 200
    tens, ones = divmod(value % 100, 10)
    want_tens, want_ones = divmod(min(target, 99), 10)
    if tens != want_tens:
        if ones_selected:
            return [pad('left')]
        if soldiers:
            shop['soldier_tens'] = None      # re-read after the change
        return [pad('up' if (want_tens - tens) % 10 <= 5 else 'down')]
    if ones != want_ones:
        if not ones_selected:
            return [pad('right')]
        return [pad('up' if (want_ones - ones) % 10 <= 5 else 'down')]
    if soldiers:
        shop['soldiers_done'] = True
        if not shop.get('soldier_receipt'):
            header = screen.header
            key = _month_key(header) if header else None
            count = mem.get('soldiers_seen')
            fresh = (key is not None and key == shop.get('key')
                     and mem.get('soldiers_seen_key') == key
                     and type(count) is int and count >= 0)
            shop['soldier_receipt'] = {
                'status': 'pending', 'key': shop.get('key'), 'qty': value,
                'gold_before': (header or {}).get('gold'),
                'soldiers_before': count if fresh else None}
            year, month = (int(p) for p in shop.get('key', '0-0').split('-'))
            expected = shop.get('soldiers')
            _record(mem, 'soldier_refill', qty=value, chart_step=month_chart_step(mem),
                    strategy_variant=shop.get('variant', 'chart'),
                    expected_metric=expected,
                    observed_metric=value, reason='兵士補充数を確認して確定を要求。支払いは次の画面で照合')
    return [pad('a')]


# ---------------------------------------------------------------- prompts
DISCHARGE_LIMIT = 32             # at most the full roster, one confirmed removal at a time
DISCHARGE_REMOVAL_LIMIT = 8      # failed removal verify before trying the next weakest
DISCHARGE_UNVERIFIED_LIMIT = 8   # unreadable list/cursor reads before confirming at the cursor
DISCHARGE_SCAN_LIMIT = 20        # preserve the existing bounded cursor walk
DISCHARGE_EXIT_LIMIT = 4         # B presses per month once the balance is paid up
UNSCOPED_REFILL_LIMIT = 32       # holds before cancelling an unscoped refill editor


_NEGATIVE_DISCHARGE_GOLD = re.compile(r'(?:(\d+)わ)?(\d+)ねん(\d+)のつきー(\d+)G')


def _negative_discharge_gold(screen):
    """The signed negative header balance on a forced-discharge screen.

    The normal header parser intentionally accepts only non-negative digits.
    In this menu the debt itself is visible as ``ー24G``; keeping that exact
    first value lets the flow stop after the verified wages cover it even
    when the positive balance's plus sign is not readable.
    """
    matches = list(_NEGATIVE_DISCHARGE_GOLD.finditer(screen.text or ''))
    if len(matches) != 1:
        return None
    amount = int(matches[0].group(4))
    return -amount if amount > 0 else None


def _estimated_discharge_balance(state):
    initial = state.get('initial_negative_gold')
    recovered = state.get('recovered_wages')
    if (type(initial) is not int or initial >= 0
            or type(recovered) is not int or recovered < 0):
        return None
    return initial + recovered


def _estimated_paid_up_exit(screen, mem, state, key):
    """Leave once verified wages arithmetically cover the measured debt."""
    estimate = _estimated_discharge_balance(state)
    if estimate is None or estimate < 0 or state.get('estimate_rejected'):
        return None
    attempts = int(state.get('estimated_exits') or 0)
    metric = {'month': key, 'initial_negative_gold': state.get('initial_negative_gold'),
              'recovered_wages': state.get('recovered_wages'),
              'estimated_balance': estimate, 'estimated_exits': attempts,
              'selected': screen.selected}
    if attempts >= DISCHARGE_EXIT_LIMIT:
        state['estimate_rejected'] = True
        _record(mem, 'discharge_estimate_rejected', observed_metric=metric,
                reason='賃金加算では残高が非負のはずだがBで抜けないため、今月は推定退出を止め解雇を続ける')
        return None
    state['estimated_exits'] = attempts + 1
    metric['estimated_exits'] = state['estimated_exits']
    _record(mem, 'discharge_exit', strategy_variant='wage_arithmetic_leave_with_b',
            observed_metric=metric,
            reason='初期の負債額と解雇確認済み賃金の合計で残高が0以上になるため、これ以上解雇せずBで画面を出る')
    return [pad('b')]


def discharge_candidates(screen):
    """Read the forced-discharge list, or None when any row is not proven.

    The measured list is one name per 16px row at x=24 from y=47. A partial or
    unknown name invalidates the whole list: the weakest candidate cannot be
    confirmed from an incomplete set. The list may scroll; callers accumulate
    rows across fresh frames rather than assuming one page is the whole army.
    """
    if screen.kind != 'discharge_menu':
        return None
    names = []
    for y in range(47, 160, 16):
        row = next((line for line in screen.lines if line.y == y), None)
        if row is None:
            continue
        name = row.span(24, 96).strip()
        if not name:
            continue
        # The status panel's left border tiles sit on the lower rows of the
        # same 16px grid (y=127/143). They are not candidates: a border-only
        # row has no wage in x=96..136 and every name cell is unreadable.
        # Treating it as a candidate invalidated the whole list and the bot
        # held the forced-discharge screen forever (local ch9 2026-11-15:
        # gold -246G, 101 observations per no-input fallback, months passing
        # with no dismissal). A wage-bearing row with a partial name still
        # invalidates the list below.
        cells = [ch for x, ch in row.cells if 24 <= x < 96]
        status = [ch for x, ch in row.cells if x >= 144 and ch != UNKNOWN]
        if (cells and all(ch == UNKNOWN for ch in cells)
                and not re.search(r'\d', row.span(96, 136)) and status):
            # The right-hand status panel owns this line (e.g. 「ちんぎん 6G」)
            # while the left border contributes unreadable frame tiles. A real
            # candidate row always carries its wage here; an unreadable one
            # without a wage still invalidates the list below.
            continue
        if UNKNOWN in name or re.search(r'[\d\s]', name) or fixed_wage(name) is None:
            return None
        names.append(name)
    if not names or len(set(names)) != len(names):
        return None
    return names


def _discharge_scroll_end(screen, frame, names):
    """Native last-page proof for the discharge list (same green list panel).

    The discharge list shows one name per 16px row from y=47. A full eight-row
    page whose cursor sits on the last row still needs the native up-arrow and
    empty down-arrow slot; a stalled cursor alone is not an end proof.
    """
    from ..os_layer.phase import green
    if (frame is None or frame.width != 256 or frame.height != 224
            or len(names) != 8 or screen.selected != names[-1]
            or not screen.hand or not 137 <= screen.hand[1] <= 160):
        return False
    return (all(min(frame.pixel(x, y)) >= 240
                for y in range(30, 34) for x in range(195 - (y - 30), 196 + (y - 30)))
            and all(green(*frame.pixel(x, y))
                    for y in range(159, 162) for x in range(192, 199))
            and all(max(frame.pixel(x, 162)) <= 8 for x in range(192, 199))
            and all(170 <= frame.pixel(x, 163)[0] <= 220
                    and 110 <= frame.pixel(x, 163)[1] <= 170
                    and 50 <= frame.pixel(x, 163)[2] <= 100
                    for x in range(192, 199)))


def discharge_step(screen: Screen, mem, frame=None):
    """Forced discharge list: dismiss the weakest general only while in debt.

    Wages come out at the month boundary; a negative balance forces
    dismissing generals (their 賃金 becomes cash) until it is back to at
    least zero (gcgx 収入). While the balance is negative the header gold is
    unreadable (the game prints ー1G and the header only matches digits) and
    B is refused. Once the balance is non-negative the header gold parses:
    leave with B instead of dismissing more generals (owner 2026-09-28:
    そもそも将軍解雇はしないで欲しい).

    Issue #2367 (owner 2026-10-20): if a dismissal is forced, choose the
    weakest general instead of the default cursor. The list is scanned from
    the same fresh frames, the cursor is moved to the candidate and the
    selection is re-read before A. A name or cursor that cannot be read never
    confirms a candidate. One general at a time is dismissed, then the list
    and the balance are re-observed; a paid-up balance leaves with B.
    """
    month = re.search(r'(\d+)ねん(\d+)のつき', screen.text)
    key = f'{month[1]}-{month[2]}' if month else None
    gold = (screen.header or {}).get('gold')
    paid_up = type(gold) is int
    state = mem.get('discharge') or {}
    if state.get('key') != key or type(state.get('presses')) is not int:
        state = {'key': key, 'presses': 0, 'exits': 0}
    mem['discharge'] = state
    negative_gold = _negative_discharge_gold(screen)
    if negative_gold is not None and type(state.get('initial_negative_gold')) is not int:
        state['initial_negative_gold'] = negative_gold
        state['recovered_wages'] = 0
    if paid_up:
        pending = state.pop('pending_target', None)
        if pending is not None:
            _record(mem, 'discharge_verified', general=pending,
                    observed_metric={'month': key, 'gold': gold, 'basis': 'balance_nonnegative'},
                    reason='解雇要求後に残高が非負になり強制解雇が解消したことを確認（候補消失の確認とは区別）')
        exits = int(state.get('exits') or 0)
        if exits >= DISCHARGE_EXIT_LIMIT:
            if not state.get('held'):
                state['held'] = True
                _record(mem, 'situation_held', screen=screen.kind, strategy_variant='discharge_exit_failed',
                        observed_metric={'month': key, 'gold': gold, 'exits': exits},
                        reason='所持金が0以上でも解雇画面がBで抜けないため入力を保留')
            return []
        state['exits'] = exits + 1
        _record(mem, 'discharge_exit', strategy_variant='paid_up_leave_with_b',
                observed_metric={'month': key, 'gold': gold, 'exits': state['exits'],
                                 'selected': screen.selected},
                reason='所持金が0以上になったため解雇を続けずBで画面を出る')
        return [pad('b')]

    # Never dismiss the last known general: the army would be left with one
    # (or none) and stall (measured local chapter 1/2: the balance turned
    # positive but the header stayed unreadable, so the bot kept firing).
    roster = (mem.get('recruit_roster') or {}).get('names')
    if isinstance(roster, list) and len(set(roster)) <= 1:
        if not state.get('last_general_held'):
            state['last_general_held'] = True
            _record(mem, 'discharge_last_general', observed_metric={
                'month': key, 'gold': gold, 'roster': list(roster)[:4]},
                reason='将軍が1人だけになるため、これ以上解雇せずBで画面を出る')
        return [pad('b')]
    if negative_gold is None:
        estimated_exit = _estimated_paid_up_exit(screen, mem, state, key)
        if estimated_exit is not None:
            return estimated_exit
    names = discharge_candidates(screen)
    if names is None or screen.selected not in names:
        # An unread name/cursor is not proof that this is the weakest entry.
        if not state.get('unverified'):
            state['unverified'] = True
            _record(mem, 'situation_held', screen=screen.kind,
                    strategy_variant='discharge_unverified',
                    observed_metric={'month': key, 'selected': screen.selected,
                                     'names': names},
                    reason='解雇候補の名前またはカーソルを読めないため最弱将軍を確定せず入力を保留')
        observations = int(state.get('unverified_observations') or 0) + 1
        state['unverified_observations'] = observations
        if observations < DISCHARGE_UNVERIFIED_LIMIT:
            return []
        # 強制解雇はBでキャンセルできないため、読めないままの無界保留は
        # no_input_fallback のBを空打ちして月だけが進む (issue #4641 実測:
        # ch1 年4月 -4G で62〜84+連続保留)。上限でカーソル位置をAで確認し、
        # カウントは次の未読連続へ再武装する。カーソルが既知の将軍名を指す
        # なら成立検証の対象にし、読めなければ対象不明の確認として記録する。
        state['unverified_observations'] = 0
        if state['presses'] >= DISCHARGE_LIMIT:
            if not state.get('held'):
                state['held'] = True
                _record(mem, 'situation_held', screen=screen.kind, strategy_variant='discharge_limit',
                        observed_metric={'month': key, 'presses': state['presses']},
                        reason='解雇画面で上限回数まで決定しても抜けないため入力を保留')
            return []
        state['presses'] = int(state['presses']) + 1
        selected = screen.selected
        chosen = selected if (isinstance(selected, str)
                              and fixed_wage(selected) is not None) else None
        known = [n for n in (state.get('scan') or []) if isinstance(n, str)]
        weakest, _ranking = weakest_general(known) if known else (None, None)
        metric = {'month': key, 'presses': state['presses'], 'selected': selected,
                  'names': names, 'unverified_observations': observations,
                  'basis': ('weakest_known' if chosen is not None and chosen == weakest
                            else 'cursor_named' if chosen is not None else 'cursor_unread'),
                  'hand': list(screen.hand) if screen.hand else None}
        if chosen is None:
            _record(mem, 'discharge_unverified_confirm',
                    strategy_variant='unverified_cursor',
                    observed_metric=metric,
                    reason='候補・カーソルを読めないまま上限に達しBでは抜けないため、カーソル位置をAで確認する。対象は未読')
            return [pad('a')]
        if state.get('pending_target') is None:
            state['pending_target'] = chosen
        for field in ('scan', 'moved', 'moves'):
            state.pop(field, None)
        state['phase'] = 'after'
        _record(mem, 'discharge_general', general=chosen,
                strategy_variant='unverified_cursor',
                observed_metric=metric,
                reason='候補一覧を読めないまま上限に達したため、カーソル位置の既知候補を確認する。成立は未確認')
        return [pad('a')]
    state.pop('unverified', None)
    state.pop('unverified_observations', None)
    selected = screen.selected
    scan = [n for n in (state.get('scan') or []) if isinstance(n, str)]
    scan = list(dict.fromkeys([*scan, *names]))
    state['scan'] = scan
    phase = state.get('phase') or 'scan'
    if phase == 'select_move':
        phase = state['phase'] = 'select'
    if phase == 'after':
        phase = state['phase'] = 'scan'
    if phase in ('scan', 'scan_move'):
        state['moves'] = int(state.get('moves') or 0) + 1
        wrapped = (selected == scan[0] and state.get('moved') is True
                   and len(scan) > len(names))
        proven = (len(names) < 8 or wrapped
                  or _discharge_scroll_end(screen, frame, names))
        if not proven:
            if state['moves'] > DISCHARGE_SCAN_LIMIT:
                if not state.get('scan_held'):
                    state['scan_held'] = True
                    _record(mem, 'situation_held', screen=screen.kind,
                            strategy_variant='discharge_scan_unproven',
                            observed_metric={'month': key, 'candidates': scan,
                                             'moves': state['moves'],
                                             'selected': selected},
                            reason='解雇候補の一覧端を証明できないため、未走査ページを残したまま最弱を確定しない')
                return []
            state['moved'] = True
            state['phase'] = 'scan_move'
            return [pad('down')]
        pending = state.get('pending_target')
        if pending is not None:
            if pending in scan:
                # A is a request, not a receipt. Never repeat it while the
                # previous target is still in the complete candidate list.
                if not state.get('removal_held'):
                    state['removal_held'] = True
                    _record(mem, 'situation_held', screen=screen.kind,
                            strategy_variant='discharge_removal_unverified',
                            observed_metric={'month': key, 'target': pending},
                            reason='前の解雇対象が候補一覧に残るため、成立未確認として決定入力を重ねない')
                held_count = int(state.get('removal_observations') or 0) + 1
                state['removal_observations'] = held_count
                if held_count >= DISCHARGE_REMOVAL_LIMIT:
                    failed = [n for n in (state.get('failed_targets') or []) if isinstance(n, str)]
                    if pending not in failed:
                        failed.append(pending)
                    state['failed_targets'] = failed
                    _record(mem, 'discharge_removal_failed', general=pending,
                            strategy_variant='discharge_removal_unverified',
                            observed_metric={'month': key, 'target': pending,
                                             'removal_observations': held_count},
                            reason='解雇要求後も対象が一覧に残るため、不成立として別の候補へ進む')
                    state.pop('pending_target', None)
                    state.pop('removal_held', None)
                    state.pop('removal_observations', None)
                for field in ('scan', 'moved', 'moves'):
                    state.pop(field, None)
                state['phase'] = 'scan'
                return []
            wage = fixed_wage(pending)
            if type(wage) is int:
                recovered = state.get('recovered_wages')
                state['recovered_wages'] = (recovered if type(recovered) is int and recovered >= 0 else 0) + wage
            _record(mem, 'discharge_verified', general=pending,
                    observed_metric={'month': key, 'basis': 'complete_list_removal',
                                     'wage': wage,
                                     'recovered_wages': state.get('recovered_wages'),
                                     'estimated_balance': _estimated_discharge_balance(state)},
                    reason='完全な解雇候補一覧から前の対象が消えたことを確認')
            state.pop('pending_target', None)
            state.pop('removal_held', None)
            if negative_gold is None:
                estimated_exit = _estimated_paid_up_exit(screen, mem, state, key)
                if estimated_exit is not None:
                    return estimated_exit
        if state['presses'] >= DISCHARGE_LIMIT:
            if not state.get('held'):
                state['held'] = True
                _record(mem, 'situation_held', screen=screen.kind, strategy_variant='discharge_limit',
                        observed_metric={'month': key, 'presses': state['presses']},
                        reason='解雇画面で上限回数まで決定しても抜けないため入力を保留')
            return []
        failed = {n for n in (state.get('failed_targets') or []) if isinstance(n, str)}
        candidates = [n for n in scan if n not in failed] if failed else scan
        target, evidence = weakest_general(candidates)
        if target is None:
            if not state.get('unresolved'):
                state['unresolved'] = True
                _record(mem, 'situation_held', screen=screen.kind,
                        strategy_variant='discharge_unresolved',
                        observed_metric={'month': key, 'unresolved': evidence['unresolved']},
                        reason='候補に静的データの無い将軍がいるため最弱を確定せず入力を保留')
            return []
        state['target'] = target
        state['ranking'] = evidence['candidates']
        state['phase'] = 'select'
        phase = 'select'
    if phase == 'select':
        target = state.get('target')
        if not isinstance(target, str) or target not in scan:
            state['phase'] = 'scan'
            return []
        moves = int(state.get('cursor_moves') or 0)
        if moves > DISCHARGE_SCAN_LIMIT:
            if not state.get('cursor_held'):
                state['cursor_held'] = True
                _record(mem, 'situation_held', screen=screen.kind,
                        strategy_variant='discharge_cursor_unreached',
                        observed_metric={'month': key, 'target': target,
                                         'selected': selected, 'moves': moves},
                        reason='最弱候補へカーソルを移動できないため解雇を確定せず入力を保留')
            return []
        if selected != target:
            state['cursor'] = selected
            state['cursor_moves'] = moves + 1
            if target in names:
                return [pad('down' if names.index(target) > names.index(selected) else 'up')]
            # The candidate is on an earlier/later page. Walk the real list
            # back to it instead of re-reading this page forever.
            target_index = scan.index(target)
            if target_index < scan.index(names[0]):
                return [pad('up')]
            if target_index > scan.index(names[-1]):
                return [pad('down')]
            state['phase'] = 'scan'
            return []
        state['presses'] = int(state['presses']) + 1
        _record(mem, 'discharge_general', general=target,
                strategy_variant='weakest_general',
                observed_metric={'month': key, 'presses': state['presses'],
                                 'selected': selected, 'target': target,
                                 'candidates': scan, 'ranking': state.get('ranking'),
                                 'hand': list(screen.hand) if screen.hand else None},
                reason='所持金不足で強制解雇のため、最弱将軍をカーソルで確認して解雇を要求。成立は未確認')
        state['pending_target'] = target
        state.pop('scan', None)
        state.pop('ranking', None)
        state.pop('target', None)
        state.pop('still', None)
        state.pop('moved', None)
        state.pop('last', None)
        state.pop('moves', None)
        state.pop('cursor_moves', None)
        state.pop('cursor', None)
        state['phase'] = 'after'
        return [pad('a')]
    return []
