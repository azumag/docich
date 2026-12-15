"""戦略層: bounded extra strong cards, without spending necessity reserves.

The month plan may invite a merchant even without charted purchases. Prices
here are ceilings, not evidence of a vendor's stock: the shop flow must read
and recheck the actual listing and final quote before confirming anything.
"""
from __future__ import annotations

from ..state.regions import flow as _flow
import random

from ..decision_log import _record
from .economy import (KNOWN_PRICES, UNPRICED_CARDS, _egg_recovery_targets,
                      _merchant_spendable, low_army_first, shop_price_ceiling)


# Owner 2026-10-15: buy useful cheap cards from merchants/carts when cash is
# plentiful. Do not buy a weak card merely because it costs only one gold.
# Owner 2026-11-02: stock the useful vendor cards too, not only the cheap
# four — マグネガキン halves egg/boss attack (CARRY_PRIORITY_CARDS), エンジェリン
# fully heals and refills the egg, ころぼぐんだん is the cheap egg-dropper
# of the recommended sets.
BARGAIN_TARGETS = {'ファバード': 1, 'エンジェリン': 2, 'ハリケーン': 1, 'ビッグウェイブ': 1,
                   'マグネガキン': 2, 'ドデカヘー': 1, 'リューキーシ': 1, 'ミックミー': 2,
                   'ゼンマイン': 2, 'クースカン': 3, 'ノリウツール': 3, 'イッテツーン': 1,
                   'グリンボー': 1, 'フットバース': 1, 'ころぼぐんだん': 2, 'ブラッキー': 1}
# Owner 2026-11-25: 切り札購入の優先度。商人から買う切り札はこの16種で、
# この順に買う。2026-12-06 の owner 指示で、通常商人・格安行商人・リッチ商人の
# 余剰購入対象はすべてこの16種に統一する。
# 2026-11-06 の9種と 2026-11-02 の行商人7種を1本の順序に統合し、価格降順の
# 並べ替え (v1415) を置き換える。ピッグローラーはこの優先度から外れる
# (余剰資金のランダム買い足しだけが対象)。
CARD_PURCHASE_PRIORITY = (
    'ファバード', 'エンジェリン', 'ハリケーン', 'ビッグウェイブ',
    'マグネガキン', 'ドデカヘー', 'リューキーシ', 'ミックミー',
    'ゼンマイン', 'クースカン', 'ノリウツール', 'イッテツーン',
    'グリンボー', 'フットバース', 'ころぼぐんだん', 'ブラッキー',
)
BARGAIN_ORDER = tuple(name for name in CARD_PURCHASE_PRIORITY
                      if name in BARGAIN_TARGETS)
# Owner 2026-12-16: in the cash-starved opening chapters, spare/merchant-card
# purchases are limited to the ultra-cost-effective cards. Chart-required boss
# preparations are not surplus purchases and keep their existing plan items.
EARLY_CHAPTER_BARGAIN_CARDS = ('イッテツーン', 'ブラッキー')


def _surplus_bargain_order(mem):
    chapter = mem.get('chapter') if isinstance(mem, dict) else None
    return (EARLY_CHAPTER_BARGAIN_CARDS if chapter in (1, 2) else BARGAIN_ORDER)
BARGAIN_CASH_BUFFER = 0
BARGAIN_MONTHLY_GOLD = 200
BARGAIN_MONTHLY_COPIES = 8
# A cart that sells a priority card at or below 60% of its reference price
# after the month's own merchant visit is a chance, not a second month: the
# single listing pass of the month was already spent. It gets one pass of its
# own; the wallet band decides whether the normal 200G/8-copy caps, a 500G
# cap, or no monthly cap applies. Every payment check below still applies.
CHEAP_VENDOR_RATIO = 0.6
# Owner 2026-11-06: at 1000G+ stock all explicitly requested cards, while
# keeping cash for essential spending. Random other cards use only leftover cash.
# Owner 2026-11-25: the requested set is the owner's purchase priority above.
RICH_MERCHANT_GOLD = 1000
RICH_MERCHANT_CARDS = CARD_PURCHASE_PRIORITY
RICH_MERCHANT_MAX_COPIES = 99
RICH_RANDOM_CARDS = tuple(name for name in KNOWN_PRICES
                          if name not in RICH_MERCHANT_CARDS and name not in BARGAIN_TARGETS)
RICH_RANDOM_MAX_COPIES = 8
RICH_RANDOM_MAX_KINDS = 3

_PURCHASE_RANK = {name: rank for rank, name in enumerate(CARD_PURCHASE_PRIORITY)}


def _purchase_rank(name):
    """Owner purchase priority: lower first, kinds outside the list last."""
    return _PURCHASE_RANK.get(name, len(CARD_PURCHASE_PRIORITY))


def _rich_card(shop, name):
    random_cards = shop.get('rich_random_cards', [])
    return (shop.get('rich_merchant') is True and shop.get('cheap_vendor') is not True
            and (name in RICH_MERCHANT_CARDS
                 or (isinstance(random_cards, list) and name in random_cards)))


# Owner 2026-11-06: each kind of card is held up to 99 copies. A merchant sells
# no more than that ("それいじょうもてないようですな"), so a plan that ignores
# what is already held is refused and, before #3589, froze the bot.
# Owner 2026-11-22: buy only the difference to 99, per kind.
#
# ``card_stock`` is the ledger of the *field* inventory (owner 2026-11-22):
# a carried card has already left the field when the sortie panel takes it
# (S0b), and a battle spends the carried copy, so neither moves the field
# stock again. A missing key is unknown, never 0.
HOLD_CAP = 99


def held(mem, name):
    """Field-inventory copies of ``name`` from the ledger, or None when unknown.

    Only a card panel read, a confirmed purchase of a known kind, or a carried
    card writes an entry. A kind the bot has never seen stays unknown so a
    spare-cash buy is not planned from an invented 0 (g1288: 17 kinds were
    zeroed by a window read and the next merchant was asked for 99 each).
    """
    stock = mem.get('card_stock')
    value = stock.get(name) if isinstance(stock, dict) else None
    return value if type(value) is int and value >= 0 else None


def hold_room(mem, name):
    """Copies of ``name`` the field can still take, or None when unknown."""
    count = held(mem, name)
    return None if count is None else max(0, HOLD_CAP - count)


def note_card_bought(mem, name, qty):
    """A confirmed purchase enters the ledger only when the kind is known.

    An unknown kind stays unknown: ``boss_cards.note_card_purchase`` records
    such a copy as UNSEEN instead (one of the two, never both), so adding it
    here would invent an observation. The caller must run this first; the
    purchase ledger decides UNSEEN from the kind's state afterwards.
    """
    if not (type(qty) is int and qty > 0 and isinstance(name, str)):
        return
    count = held(mem, name)
    if count is None:
        return
    mem.setdefault('card_stock', {})[name] = min(count + qty, HOLD_CAP)


def note_card_carried(mem, name, shown, taken):
    """The panel row is the ledger after taking ``taken`` copies.

    ``shown`` is the row's stock before the A presses. The picked copies leave
    the field inventory at that moment (S0b), so the next window reads the same
    value; deriving it from the row instead of subtracting from the old ledger
    keeps a stale ledger from being decremented twice.
    """
    if not isinstance(name, str) or not name or type(shown) is not int or type(taken) is not int:
        return
    mem.setdefault('card_stock', {})[name] = max(0, shown - taken)
    inferred = mem.get('card_stock_inferred_full')
    if isinstance(inferred, dict):
        inferred.pop(name, None)


def note_cards_returned(mem, names):
    """Credit unused carried cards that re-enter the field inventory.

    The live ch10 measurement (2026-12-13) showed a won target sortie's unused
    ファバード back in the next sortie panel. Only a known ledger entry can be
    incremented exactly; an unknown kind stays unknown rather than inventing
    the returned count as its whole stock. Returns the per-kind credited counts.
    """
    stock = mem.get('card_stock')
    if not isinstance(stock, dict) or not isinstance(names, (list, tuple)):
        return {}
    quantities = {}
    for name in names:
        if isinstance(name, str) and name:
            quantities[name] = quantities.get(name, 0) + 1
    credited = {}
    for name, qty in quantities.items():
        count = held(mem, name)
        if count is None:
            continue
        stock[name] = min(count + qty, HOLD_CAP)
        credited[name] = stock[name] - count
        inferred = mem.get('card_stock_inferred_full')
        if isinstance(inferred, dict):
            inferred.pop(name, None)
    return credited


def forget_held(mem, names):
    """Make ``names`` unknown in the ledger (a cancelled sortie's carried cards)."""
    stock = mem.get('card_stock')
    if not isinstance(stock, dict) or not names:
        return 0
    forgotten = 0
    for name in names:
        if isinstance(name, str) and name in stock:
            stock.pop(name)
            forgotten += 1
    return forgotten


def forget_picked(mem):
    """Drop the cards a cancelled sortie carried and clear the attempt.

    A confirmed sortie's carried copies are gone from the field (S0b), but
    whether a sortie cancelled before the departure confirmation returns them
    is not measured. Making every card taken in the attempt unknown beats
    keeping a count that may be one sortie behind. A priority kind also books
    the full field-list read, so the unknown does not wait for a merchant
    month to be noticed (owner 2026-11-29).
    """
    picked = [name for name in (mem.get('picked') or ()) if isinstance(name, str)]
    forgotten = forget_held(mem, picked)
    mem['picked'] = []
    # A cancelled sortie may have returned its carried copies to the field.
    # Its ledger key is gone, so book the field-list read for the next free
    # map instead of waiting for a merchant month to notice the unknown kind
    # (owner 2026-11-29: unknown must not freeze a priority card).
    if any(name in RICH_MERCHANT_CARDS for name in picked):
        from . import card_census as booking
        booking.demand(mem, 'forget_picked')
    return forgotten


def _rich_room(mem, name):
    """Copies a rich merchant may still sell: the 99 goal minus the ledger."""
    return hold_room(mem, name)


def _cheap_vendor_tier(gold):
    if type(gold) is not int:
        return 'normal'
    if gold >= 5000:
        return 'unlimited'
    if gold >= 1000:
        return 'capped_500'
    return 'normal'


def _effective_cheap_vendor_tier(shop, header=None):
    tier = shop.get('cheap_vendor_tier') if isinstance(shop, dict) else None
    if tier in ('normal', 'capped_500', 'unlimited'):
        return tier
    return _cheap_vendor_tier((header or {}).get('gold'))


def _cheap_vendor_bought_start(shop, bought_len):
    start = shop.get('cheap_vendor_bought_start') if isinstance(shop, dict) else None
    if type(start) is int and 0 <= start <= bought_len:
        return start
    return 0


def _caps(shop, header=None):
    """(monthly gold, monthly copies, per-card target factor) for this visit."""
    if isinstance(shop, dict) and shop.get('cheap_vendor') is True:
        tier = _effective_cheap_vendor_tier(shop, header)
        if tier == 'unlimited':
            return 10 ** 9, HOLD_CAP * len(CARD_PURCHASE_PRIORITY), 1
        if tier == 'capped_500':
            return 500, HOLD_CAP * len(CARD_PURCHASE_PRIORITY), 1
    return BARGAIN_MONTHLY_GOLD, BARGAIN_MONTHLY_COPIES, 1


def _cheap_unbounded(shop, header):
    return (isinstance(shop, dict) and shop.get('cheap_vendor') is True
            and _effective_cheap_vendor_tier(shop, header) in ('capped_500', 'unlimited'))


def cheap_listing(listed):
    """Target cards the cart sells at or below CHEAP_VENDOR_RATIO of the known price."""
    if not isinstance(listed, dict):
        return []
    return [name for name in BARGAIN_TARGETS
            if name not in UNPRICED_CARDS
            and type(listed.get(name)) is int and 0 < listed[name] <= KNOWN_PRICES[name] * CHEAP_VENDOR_RATIO]


def _egg_necessity_pending(mem, shop):
    """Egg recovery still owns the menu and its reserved cash."""
    return bool(shop.get('egg') not in ('done', 'not_needed')
                and (shop.get('egg_priority') or shop.get('egg_before_recruit')
                     or _egg_recovery_targets(mem)))


def _necessities_pending(mem, shop):
    # A spare-cash purchase must not take the menu away from recovery or
    # necessary recruitment. This gate stops a NEW extra from being planned;
    # an extra already planned before the recruit step may still be bought
    # when _merchant_spendable() keeps the fee (see merchant_card_spendable).
    recruit = (shop.get('recruit_priority')
               and shop.get('recruit') in ('check', 'pending', 'opened'))
    return bool(_egg_necessity_pending(mem, shop) or recruit)


# Owner 2026-11-29: an unobserved priority card is no longer a full stop. One
# visit may ask a small lot (1-3 copies, never past BARGAIN_TARGETS) so a
# field at 98/99 is refused at most once instead of never being bought; the
# refusal marks the kind full and books the full field-list read. A 99-copy
# probe is exactly the loop the ledger replaced (design doc F1/§3.3).
UNKNOWN_STOCK_ASK = 3


def unknown_stock_ask(name):
    """Copies one visit may ask for a kind whose field stock is unknown."""
    return min(UNKNOWN_STOCK_ASK, BARGAIN_TARGETS.get(name, UNKNOWN_STOCK_ASK))


def _mark_skip(shop, reason):
    """Remember why this month's surplus plan is empty (month log reads it)."""
    if isinstance(shop, dict):
        shop['bargain_skip_reason'] = reason


def _defer(mem, shop, reason, **metric):
    """Defer the plan with a visible reason; never re-log the same state."""
    previous = shop.get('bargain_deferred')
    shop['bargain_deferred'] = reason
    shop['bargain_skip_reason'] = reason
    if previous != reason:
        _record(mem, 'bargain_deferred', month=shop.get('key'),
                deviation_reason=reason,
                observed_metric={'reason': reason, **metric},
                reason='卵回復・募集・兵力補充が先に必要なため、余剰切り札の計画を延期する')


def _rearm_observation(mem, names):
    """Book the minimal full read when priority kinds are still unknown.

    The planner sees a merchant only before the month's field actions, so it
    cannot read the list itself. It books the existing field-list census; the
    first free map after the month performs it. A chapter disabled by two
    aborted reads is re-armed once per month by ``card_census.demand`` (the
    same-month no-retry marker still stands), so an unknown priority kind
    cannot stay unknown for the rest of the chapter.
    """
    if not names:
        return
    from . import card_census as booking
    booking.demand(mem, 'unknown_priority_stock')


def bargain_spendable(mem, shop, header, *, rich=False):
    """Recheck actual cash, pending essentials and this month's extra cap."""
    cash = _merchant_spendable(mem, shop, header)
    if cash is None:
        return None
    soldiers = 0 if shop.get('soldiers_done') is True else shop.get('soldiers', 0)
    before_recruit = (0 if shop.get('soldiers_before_recruit_done') is True
                      else shop.get('soldiers_before_recruit', soldiers))
    if before_recruit is None:
        before_recruit = soldiers
    if any(type(n) is not int or n < 0 for n in (soldiers, before_recruit)):
        return None
    extras = shop.get('bargain_cards', [])
    random_cards = shop.get('rich_random_cards', [])
    if (not isinstance(extras, list)
            or any(not isinstance(name, str) or name not in KNOWN_PRICES for name in extras)
            or len(extras) != len(set(extras))
            or not isinstance(random_cards, list)
            or any(not isinstance(name, str) or name not in RICH_RANDOM_CARDS
                   for name in random_cards)
            or len(random_cards) != len(set(random_cards))):
        return None
    items, bought = shop.get('items', []), shop.get('bought', [])
    if not isinstance(items, list) or not isinstance(bought, list):
        return None
    committed = spent = 0
    for row in items:
        if (not isinstance(row, (list, tuple)) or len(row) != 2
                or not isinstance(row[0], str) or row[0] not in KNOWN_PRICES
                or type(row[1]) is not int or not 0 < row[1] <= 99):
            return None
        if row[0] not in extras:
            committed += KNOWN_PRICES[row[0]] * row[1]
    cheap_vendor = shop.get('cheap_vendor') is True
    cheap_start = (_cheap_vendor_bought_start(shop, len(bought))
                   if cheap_vendor else len(bought))
    for index, row in enumerate(bought):
        if (not isinstance(row, (list, tuple)) or len(row) != 3
                or not isinstance(row[0], str)
                or any(type(n) is not int or n <= 0 for n in row[1:])):
            return None
        if cheap_vendor and index < cheap_start:
            continue
        if row[0] in extras and not _rich_card(shop, row[0]):
            spent += row[1] * row[2]
    funds = (cash - max(soldiers, before_recruit) - committed
             - BARGAIN_CASH_BUFFER)
    if rich:
        if shop.get('rich_merchant') is not True:
            return None
        if shop.get('cheap_vendor') is not True:
            return max(0, funds)
    return max(0, min(_caps(shop, header)[0] - spent, funds))


def merchant_card_spendable(mem, shop, header, name, price):
    """Chart purchases keep their old gate; extras recheck the stricter one."""
    extras = shop.get('bargain_cards', [])
    if (not isinstance(extras, list)
            or any(not isinstance(n, str) or n not in KNOWN_PRICES for n in extras)
            or len(extras) != len(set(extras))):
        return None
    if name not in extras:
        return _merchant_spendable(mem, shop, header)
    ceiling = shop_price_ceiling(name)
    if (type(price) is not int or price <= 0 or ceiling is None
            or price > ceiling or _egg_necessity_pending(mem, shop)):
        return None
    rich = _rich_card(shop, name)
    cash = bargain_spendable(mem, shop, header, rich=rich)
    if cash is None:
        return None
    # Revalidate quantities at the real quote, independently of cached plans.
    # The ledger already counts every copy bought at this visit, so the billed
    # rows are used only for the monthly caps, never as held stock.
    room = hold_room(mem, name)
    if room is None:
        # Owner 2026-11-29: an unobserved priority kind gets one bounded small
        # ask per visit instead of a full stop. The plan already wrote that
        # bound; this is the payment-time recheck.
        room = unknown_stock_ask(name)
    bought = shop.get('bought', [])  # validated by bargain_spendable
    cheap_vendor = shop.get('cheap_vendor') is True
    cheap_start = (_cheap_vendor_bought_start(shop, len(bought))
                   if cheap_vendor else len(bought))
    used = sum(q for index, (n, q, _) in enumerate(bought)
               if (not cheap_vendor or index >= cheap_start)
               and n in extras and not _rich_card(shop, n))
    _, copy_cap, factor = _caps(shop, header)
    if rich:
        copies = (min(room, RICH_RANDOM_MAX_COPIES)
                  if name in (shop.get('rich_random_cards') or []) else room)
    elif _cheap_unbounded(shop, header) and held(mem, name) is not None:
        copies = max(0, min(copy_cap - used, room))
    else:
        copies = max(0, min(copy_cap - used, BARGAIN_TARGETS[name] * factor, room))
    return min(cash, copies * price)


def chikujou_blocks_merchant(mem, shop, header=None):
    """Whether the monthly castle-build row still owns the merchant's cash.

    Field vendors (the event merchant/cheap cart) are outside the month menu
    and keep their existing timing. In the month menu, a recruit-held or open
    or unevaluated build row blocks the merchant; a terminal row, a month
    with no remaining candidate, or a fresh same-(gold, reserve) unaffordable
    evaluation does not, so the merchant cannot be blocked forever by a build
    that cannot run.
    """
    if (not isinstance(shop, dict) or shop.get('event_merchant') is True
            or shop.get('cheap_vendor') is True):
        return False
    if shop.get('cards_held') or shop.get('chikujou_held'):
        return True
    status = shop.get('chikujou')
    if status in (None, 'done', 'skipped', 'unverified'):
        return False
    if status == 'opened':
        return True
    if status != 'check':
        return False
    from .economy import _chikujou_candidates, _chikujou_reserve
    tried = shop.get('chikujou_tried') or []
    candidates = [name for name in _chikujou_candidates(mem) if name not in tried]
    if not candidates:
        return False
    gold = (header or {}).get('gold') if isinstance(header, dict) else None
    reserve = _chikujou_reserve(mem, shop)
    last = shop.get('chikujou_last_eval')
    if (isinstance(last, dict) and last.get('affordable') is False
            and type(gold) is int and last.get('gold') == gold
            and last.get('reserve') == reserve):
        return False
    return True


def plan_bargains(mem, shop, header, *, listed=None):
    """Plan once for a visit, then once from the actual vendor's listing.

    Saved observations only avoid overstocking; they are never updated as a
    purchase receipt. The listing pass replaces only our provisional extras,
    so a cart selling a different strong card is not skipped just because an
    earlier provisional candidate was unavailable. Neither pass is rearmed
    after a rejected quote, a purchase, or JSON save/hotload. A deferred pass
    is not final: it is re-evaluated until its prerequisite settles.
    """
    if isinstance(shop, dict) and chikujou_blocks_merchant(mem, shop, header):
        _defer(mem, shop, 'chikujou_pending', chikujou=shop.get('chikujou'))
        return shop
    if (isinstance(shop, dict) and isinstance(header, dict)
            and type(header.get('gold')) is int and header['gold'] >= RICH_MERCHANT_GOLD):
        shop['rich_merchant'] = True  # latched after 築城: the later quote may show less than 1000G
    cheap_pass = (isinstance(shop, dict) and listed is not None
                  and shop.get('bargain_listing_planned') is True
                  and shop.get('cheap_vendor_planned') is not True
                  and (shop.get('merchant_done') or shop.get('closed'))
                  and bool(cheap_listing(listed)))
    replan_deferred = bool(isinstance(shop, dict) and shop.get('bargain_deferred'))
    if (not isinstance(shop, dict) or shop.get('want') or _flow(mem).get('month_sub')
            or not isinstance(header, dict)
            or any(type(header.get(k)) is not int for k in ('year', 'month', 'gold'))
            or (not cheap_pass and (shop.get('merchant_done') or shop.get('closed')
                                    or (listed is None and shop.get('bargain_planned')
                                        and not replan_deferred)
                                    or (listed is not None and shop.get('bargain_listing_planned'))))):
        return shop
    receipt = shop.get('soldier_receipt')
    if receipt:
        if not isinstance(receipt, dict):
            return shop
        status = receipt.get('status')
        if status == 'pending':
            _defer(mem, shop, 'soldier_receipt_pending',
                   qty=receipt.get('qty'), gold_before=receipt.get('gold_before'))
            return shop
        if status != 'paid' and shop.get('soldiers_done') is not True:
            return shop
    low_army = low_army_first(shop)
    egg_necessity = _egg_necessity_pending(mem, shop)
    necessities = _necessities_pending(mem, shop)
    if low_army or necessities:
        # Recruitment is already priced out of ``bargain_spendable`` (payroll,
        # repairs, and the measured batch fee).  A positive budget is therefore
        # surplus cash, not recruit money: docich#6458 skipped every card with
        # 1494G spendable only because recruitment was still pending.  Egg
        # recovery keeps the old hard priority, and recruitment still defers
        # when its reserve leaves no affordable extra, so the empty ``items``
        # list is not mistaken for "nothing to buy" before necessities settle
        # (v1376).
        budget_hint = bargain_spendable(mem, shop, header)
        rich_hint = (bargain_spendable(mem, shop, header, rich=True)
                     if shop.get('rich_merchant') is True else 0)
        budget_hint = max(budget_hint or 0, rich_hint or 0)
        cheapest = min(KNOWN_PRICES[n] for n in BARGAIN_TARGETS)
        if low_army or egg_necessity or budget_hint < cheapest:
            _defer(mem, shop, 'low_army' if low_army else 'necessities_pending',
                   low_army=bool(low_army), egg=shop.get('egg'),
                   recruit=shop.get('recruit'), budget=budget_hint)
            return shop
    shop.pop('bargain_deferred', None)
    shop.pop('bargain_skip_reason', None)
    budget_shop = shop
    if cheap_pass:
        budget_shop = dict(shop)
        budget_shop['cheap_vendor'] = True
        budget_shop['cheap_vendor_tier'] = _cheap_vendor_tier(header['gold'])
        prior_bought = shop.get('bought')
        budget_shop['cheap_vendor_bought_start'] = (len(prior_bought)
                                                     if isinstance(prior_bought, list) else 0)
    budget = bargain_spendable(mem, budget_shop, header)
    rich = (budget_shop.get('rich_merchant') is True
            and budget_shop.get('cheap_vendor') is not True)
    rich_budget = bargain_spendable(mem, budget_shop, header, rich=True) if rich else 0
    if budget is None or (rich and rich_budget is None):
        # Malformed saved reservations leave the plan (and shop) untouched.
        _mark_skip(shop, 'unreadable_budget')
        return shop
    if budget <= 0 and (not rich or rich_budget <= 0):
        _mark_skip(shop, 'insufficient_funds')
        return shop
    if listed is None and budget < min(KNOWN_PRICES[n] for n in BARGAIN_TARGETS) and not rich_budget:
        _mark_skip(shop, 'insufficient_funds')
        return shop
    if listed is not None and (not isinstance(listed, dict) or not listed
            or any(not isinstance(n, str) or type(p) is not int or p <= 0
                   for n, p in listed.items())):
        shop.pop('cheap_vendor', None)
        shop.pop('cheap_vendor_tier', None)
        shop.pop('cheap_vendor_bought_start', None)
        _mark_skip(shop, 'unreadable_listing')
        return shop
    stock = mem.get('card_stock', {})
    if not isinstance(stock, dict):
        _mark_skip(shop, 'unreadable_stock')
        return shop
    if cheap_pass:
        shop['cheap_vendor'] = True
        shop['cheap_vendor_tier'] = budget_shop['cheap_vendor_tier']
        shop['cheap_vendor_bought_start'] = budget_shop['cheap_vendor_bought_start']
    items = shop.setdefault('items', [])
    previous = shop.get('bargain_cards', [])
    # Only the first readable listing can revise the tentative visit plan.
    items[:] = [row for row in items if row[0] not in previous]
    queued = {name for name, _ in items}
    bought = {}
    for name, qty, _ in shop.get('bought', []):
        bought[name] = bought.get(name, 0) + qty
    added, copies = [], 0
    _, copy_cap, factor = _caps(shop, header)
    # Basis the plan actually used per card (the ledger's field stock). The
    # ledger already includes this visit's purchases, so the billed ``bought``
    # rows are never added here; they only size the monthly gold/copy caps.
    seen_basis = {}
    # On the observed listing, buy both requested cards before optional extras.
    # Pair purchases prevent the cheaper card from monopolizing the budget.
    # The observed listing is authoritative. Round-robin the requested kinds
    # so a cheap first item cannot consume all cash before other requested
    # kinds get a chance. Stop at 99 held copies of each, or the real budget.
    # Owner 2026-11-22: a rich merchant (1000G+) buys every strong card it
    # knows up to 99; the monthly 200G/8-copy caps belong to the ordinary
    # merchant and the low-wallet cheap vendor only.
    rich_targets = [*RICH_MERCHANT_CARDS,
                    *(name for name in BARGAIN_TARGETS if name not in RICH_MERCHANT_CARDS)]
    # Owner 2026-11-25: buy in the owner's purchase-priority order, not by the
    # listed price. Kinds outside the priority (a future addition, a bargain
    # kind not in it) sort last so the order stays deterministic for retries
    # and hotloads.
    rich_targets.sort(key=_purchase_rank)
    if rich and listed is None:
        # #4988 moved the ordinary-target pass behind ``not rich``. Without a
        # listing there is no real price, but an empty ``items`` list means the
        # month never opens the merchant (flows/month.py: month_merchant_skipped)
        # and the listing pass below never runs: a rich month then buys nothing
        # (prod g1190 9883G, local run16 9999G).
        # A kind the ledger knows and can still take gets one tentative copy
        # only to reach the listing; the listing pass owns the real prices and
        # quantities and replaces these rows (``items[:] = [row for row in items
        # if row[0] not in previous]`` with ``previous =
        # shop['bargain_cards']``).
        #
        for name in rich_targets:
            price = KNOWN_PRICES[name]
            room = hold_room(mem, name)
            if (name in queued or name in bought or name in UNPRICED_CARDS
                    or room is None or room <= 0 or price > rich_budget):
                continue
            added.append([name, 1])
            queued.add(name)
            seen_basis[name] = room
            rich_budget -= price
        if not added:
            # Owner 2026-11-29: all known targets at their cap but a priority
            # kind is still unobserved. One tentative copy opens the merchant;
            # previously an all-unknown ledger left ``items`` empty and the
            # month closed it (month_merchant_skipped) before the listing pass
            # could observe or buy anything. The listing pass owns the real
            # prices and bounds an unknown ask to a small lot.
            for name in rich_targets:
                price = KNOWN_PRICES[name]
                if (name in queued or name in bought or name in UNPRICED_CARDS
                        or held(mem, name) is not None or price > rich_budget):
                    continue
                added.append([name, 1])
                queued.add(name)
                seen_basis[name] = None
                rich_budget -= price
                break
    if rich and listed is not None:
        choices = []
        rooms = {}
        for name in rich_targets:
            price = listed.get(name)
            room = _rich_room(mem, name)
            if room is None:
                # Unknown stock: one visit asks a small lot, never 99 (the
                # refusal loop this ledger replaced).
                room = unknown_stock_ask(name)
            ceiling = shop_price_ceiling(name)
            if (name not in queued and type(price) is int and ceiling is not None
                    and 0 < price <= ceiling and room):
                seen_basis[name] = held(mem, name)
                rooms[name] = room
                choices.append(name)
        amounts = {name: 0 for name in choices}
        remaining = rich_budget
        while True:
            changed = False
            for name in choices:
                price = listed[name]
                if amounts[name] < rooms[name] and remaining >= price:
                    amounts[name] += 1
                    remaining -= price
                    changed = True
            if not changed:
                break
        for name in choices:
            if amounts[name]:
                added.append([name, amounts[name]])
                queued.add(name)

        # Optional random purchases are allowed only after every available
        # requested card has exhausted its budget/holding room. A stable seed
        # keeps retries and hotload from changing the chosen list.
        random_names = list(shop.get('rich_random_cards', []))
        candidates = []
        for name in sorted(listed):
            if (name not in RICH_RANDOM_CARDS or name in queued or name in bought
                    or type(listed[name]) is not int or not 0 < listed[name] <= KNOWN_PRICES[name]
                    or not hold_room(mem, name)):
                continue
            candidates.append(name)
        rng = random.Random(f"{shop.get('key')}:{mem.get('chapter')}:{shop.get('gold_start')}")
        rng.shuffle(candidates)
        for name in candidates:
            if len(random_names) >= RICH_RANDOM_MAX_KINDS:
                break
            qty = min(RICH_RANDOM_MAX_COPIES, hold_room(mem, name) or 0,
                      remaining // listed[name])
            if qty:
                added.append([name, qty])
                queued.add(name)
                random_names.append(name)
                remaining -= qty * listed[name]
        shop['rich_random_cards'] = random_names
    if not rich:
        cheap_unbounded = _cheap_unbounded(shop, header)
        for name in _surplus_bargain_order(mem):
            target = BARGAIN_TARGETS[name]
            if name in queued or (name in bought and not cheap_pass):
                continue  # chart quantities and already-attempted purchases stay untouched
            count = held(mem, name)
            unknown_stock = count is None
            if unknown_stock:
                if listed is None:
                    # The provisional pass below opens the merchant with one
                    # row; there is no real price to size a lot yet.
                    continue
                # Owner 2026-11-29: a listed concern whose field stock is
                # unknown gets one bounded small ask at ANY merchant, not only
                # the half-price cart. A 99-copy probe stays impossible.
                count = 0
            price = KNOWN_PRICES[name] if listed is None else listed.get(name)
            ceiling = shop_price_ceiling(name)
            if type(price) is not int or ceiling is None or not 0 < price <= ceiling:
                continue
            seen_basis[name] = count if not unknown_stock else None
            if unknown_stock:
                need = unknown_stock_ask(name)
                room = need
            else:
                target = target * factor
                need = max(0, target - count)
                if cheap_unbounded:
                    need = copy_cap
                elif not need and budget > 0:
                    # Owner (2026-11-05): 目標在庫に達していても、チャートに関係なく
                    # 余剰資金で買い足す。月次の金額・枚数上限と実売価格の確認は同じ。
                    need = copy_cap
                room = hold_room(mem, name)
            if room is None:
                continue
            qty = min(need, copy_cap - copies, budget // price, room)
            if qty:
                added.append([name, qty])
                budget -= qty * price
                copies += qty
    if not rich and listed is None and not added:
        # All known targets are at their cap (or none is known) but a priority
        # kind is unobserved: put one tentative copy in the plan so the month
        # opens the merchant and its listing pass can plan the small lot
        # (owner 2026-11-29). A missing count is never guessed as 0.
        for name in _surplus_bargain_order(mem):
            if name in queued or name in bought:
                continue
            if held(mem, name) is not None:
                continue
            price = KNOWN_PRICES[name]
            if price > budget:
                continue
            added.append([name, 1])
            queued.add(name)
            seen_basis[name] = None
            budget -= price
            break
    # Unknown priority kinds: book the field-list read for the next free map.
    # The merchant cannot read it here, and the small lot above does not prove
    # the count, so the ledger is still repaired by the full read.
    targets = rich_targets if rich else _surplus_bargain_order(mem)
    unknown = [name for name in targets if held(mem, name) is None]
    _rearm_observation(mem, unknown)
    if necessities and not added:
        # Nothing buyable is known yet. Keep the merchant open until the
        # necessity settles: settling can release its reserve, while treating
        # this empty plan as final would repeat the v1376 premature close.
        if cheap_pass:
            shop.pop('cheap_vendor', None)
            shop.pop('cheap_vendor_tier', None)
            shop.pop('cheap_vendor_bought_start', None)
        _defer(mem, shop, 'necessities_pending', egg=shop.get('egg'),
               recruit=shop.get('recruit'), budget=budget)
        return shop
    if added:
        shop.pop('bargain_skip_reason', None)
    elif unknown:
        _mark_skip(shop, 'unknown_stock')
    elif all(hold_room(mem, name) == 0 for name in targets):
        _mark_skip(shop, 'holding_full')
    else:
        _mark_skip(shop, 'no_target')
    shop['bargain_planned'] = True
    if listed is not None:
        shop['bargain_listing_planned'] = True
    if cheap_pass:
        shop['cheap_vendor_planned'] = True
    shop['bargain_cards'] = [name for name, _ in added]
    if cheap_pass:
        # Earlier extras bought this month keep counting against the caps.
        shop['bargain_cards'] = list(dict.fromkeys([*shop['bargain_cards'], *previous]))
    if added:
        items.extend(added)
        _record(mem, 'bargain_plan', month=shop.get('key'),
                strategy_variant='spare_cash_strong_cards', plan={'cards': added},
                observed_metric={'listing_seen': listed is not None,
                                 'cash_buffer': BARGAIN_CASH_BUFFER,
                                 'extra_gold_cap': BARGAIN_MONTHLY_GOLD,
                                 'extra_copy_cap': BARGAIN_MONTHLY_COPIES,
                                 'seen': dict(seen_basis),
                                 'unknown_stock': list(unknown),
                                 'planned_cards_seen_total':
                                     sum(value for value in seen_basis.values()
                                         if type(value) is int)},
                reason='必要資金と予備費を残し、在庫不足の強力札を月次購入へ追加。実売価格は店内で再確認する')
    return shop
