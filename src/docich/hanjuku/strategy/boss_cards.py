"""戦略層: buy the base boss kit's cards back once measured stock runs short.

g825 (runtime g825-0111756c, 2026-10-17): chapter 1 charts one card purchase
(1-5). Ordinary sorties carried the クースカン the boss order 1-B1 needs as a
strong card, and no later month bought another: at 2-8 (127G) and 2-9 (88G)
the money went to recruits, soldiers and building while the boss sortie's
card list had none, and card select held from 08:58 to 09:39 JST. #2374 leaves
a card the panel proves absent (``card_drop``). This module plans the merchant
purchase that lets the next boss sortie carry it again, returns a bought card
to the boss kit, and keeps the strong-card supplement off the copies the boss
kit still needs.

Order of money: a measured army of LOW_ARMY or fewer is still refilled first
(owner 2026-10-17, v232). ``_low_army_refill``/``_soldier_spendable`` ignore
unbought cards and the merchant waits for that refill, so a rebuy only uses
what the refill leaves. Otherwise the rebuy is a necessity like a charted
card: it is priced after the wage floor, the egg recovery hold and the house
repair money (``_merchant_spendable``), ahead of the hiring fee and optional
soldiers, which are planned from what it leaves.
"""
from __future__ import annotations

from collections import Counter

from ... import hanjuku_chart as chart
from ... import hanjuku_reference as reference
from ..decision_log import _record
from .economy import (KNOWN_PRICES, _charted_purchase_reserve,
                      _charted_current_purchase_cost,
                      _merchant_spendable, _soldier_spendable)
from .bargains import held, hold_room
from .kit import _is_boss_order
from ..state.regions import plan as _plan_region

# Copies bought (confirmed at the merchant's quote) whose kind the ledger does
# not know. ``card_stock`` is the field-inventory ledger: a purchase of a known
# kind is added there, and only an unknown kind lands here, so the two never
# count the same copy twice.
UNSEEN = 'card_bought_unseen'


def boss_kit(mem):
    """``(step, Counter)`` of this chapter's base boss kit while it can still sortie.

    The base chart's boss order is the strict kit (``_strict_boss_cards``). An
    in-flight boss sortie already carries its cards, a measured event-card kit
    replaced them, and an exhausted (failed) or won boss needs no more.
    """
    chapter = mem.get('chapter')
    if type(chapter) is not int or mem.get('boss_defeated') == chapter:
        return None
    boss = chart.boss_castle(chapter)
    order = next((o for o in chart.orders(chapter) if o['target'] == boss), None)
    if order is None or not order['cards']:
        return None
    step = order['step']
    if ((_plan_region(mem).get('orders') or {}).get(step) not in (None, 'pending')
            or (mem.get('rare_card_kit') or {}).get(step) is not None):
        return None
    return step, Counter(order['cards'])


def _unseen(mem):
    ledger = mem.get(UNSEEN)
    return ledger if isinstance(ledger, dict) else {}


def _shortage(mem, kit, items):
    """Copies to buy per card: the field ledger + this month's plan.

    A known kind's confirmed purchases are already in the ledger
    (``bargains.note_card_bought``), so ``UNSEEN`` is not added on top: that
    sum counted a purchase twice whenever a stale receipt outlived the panel
    read that folded it into the ledger. A kind the ledger has never seen is
    not a measured shortage (as before); a charted purchase, which is the
    other necessity, still asks without stock knowledge.
    """
    stock = mem.get('card_stock')
    if not isinstance(stock, dict):
        return {}
    planned = Counter()
    for row in items:
        if isinstance(row, (list, tuple)) and len(row) == 2 and type(row[1]) is int:
            planned[row[0]] += row[1]
    short = {}
    for card, need in kit.items():
        seen = stock.get(card)
        if type(seen) is not int or seen < 0:
            continue  # never measured: no evidence that the copy is missing
        have = seen + planned[card]
        if have < need:
            short[card] = need - have
    return short


def plan_boss_card_rebuy(mem, shop):
    """Put a short boss card first in a new month's merchant list.

    Called from ``_plan_extras`` once per new month shop, after the egg hold
    and repair money are set and before the hiring fee and soldiers are sized.
    Only measured stock counts as missing (``card_stock`` 0 or below the kit).
    A month already planned, a finished merchant visit or a later charted
    purchase this chapter plans nothing.
    """
    if (not isinstance(shop, dict) or shop.get('merchant_done') or shop.get('boss_card_rebuy')
            or not isinstance(shop.get('items'), list)):
        return
    kit = boss_kit(mem)
    try:
        year, month = (int(part) for part in str(shop.get('key')).split('-'))
    except ValueError:
        return
    gold = shop.get('gold_start')
    if kit is None or type(gold) is not int:
        return
    header = {'year': year, 'month': month, 'gold': gold}
    step, need = kit
    short = _shortage(mem, need, shop['items'])
    if not short:
        return
    evidence = {'boss_step': step, 'kit': dict(need), 'short': dict(short), 'gold': gold,
                'card_stock': {c: (mem.get('card_stock') or {}).get(c) for c in need},
                'bought_unseen': {c: _unseen(mem)[c] for c in need if c in _unseen(mem)},
                'card_drop': list((mem.get('card_drop') or {}).get(step) or ())}
    budget = _merchant_spendable(mem, shop, header)
    # Includes an adopted adjusted plan; 0 when nothing remains, None when the
    # amount cannot be derived (then the rebuy keeps the old stop).
    reserve = _charted_purchase_reserve(mem, header)
    # docich#5891: the rebuy row is written before this month's charted cards,
    # so those rows compete for the same purse. Reserve them as well.
    current = _charted_current_purchase_cost(mem, header)
    if (budget is None or reserve is None or current is None
            or budget - reserve - current <= 0):
        ahead = ((reserve or 0) > 0) or ((current or 0) > 0)
        deferred = ('chart_purchase_ahead' if (reserve is None or ahead)
                    else 'insufficient_funds')
        shop['boss_card_rebuy'] = {'step': step, 'cards': [], 'deferred': deferred}
        evidence['reserve'] = reserve
        evidence['current_plan'] = current
        _record(mem, 'boss_card_rebuy_deferred', month=shop['key'], chart_step=step,
                observed_metric=evidence, deviation_reason=deferred,
                reason=('ボス札の実在庫が不足しているが、この章の後の月にチャートの購入があるため予算を残す'
                        if deferred == 'chart_purchase_ahead' else
                        'ボス札の実在庫が不足しているが、賃金予備・卵回復・修理費を残すと買えないため翌月に再判定する'))
        return
    if reserve:
        # Owner 2026-11-29: only the future chart months' chart_gold is held;
        # the surplus may still rebuy a measured short boss card.
        budget -= reserve
    if current:
        # docich#5891: keep this month's own charted rows funded too.
        budget -= current
    evidence['reserve'] = reserve
    evidence['current_plan'] = current
    rows = []
    for card in need:  # charted kit order: the first card is used first in the boss battle
        price = KNOWN_PRICES.get(card)
        if card not in short or type(price) is not int or price <= 0 or budget is None:
            continue
        # The ledger is known here (an unknown kind has no measured shortage),
        # so never ask past the room the 99-copy cap leaves.
        qty = min(short[card], budget // price, hold_room(mem, card) or 0)
        if qty > 0:
            rows.append([card, qty])
            budget -= qty * price
    evidence['spendable'] = _merchant_spendable(mem, shop, header)
    shop['boss_card_rebuy'] = {'step': step, 'cards': [list(r) for r in rows]}
    if not rows:
        shop['boss_card_rebuy']['deferred'] = 'insufficient_funds'
        _record(mem, 'boss_card_rebuy_deferred', month=shop['key'], chart_step=step,
                observed_metric=evidence, deviation_reason='insufficient_funds',
                reason='ボス札の実在庫が不足しているが、賃金予備・卵回復・修理費を残すと買えないため翌月に再判定する')
        return
    shop['items'][:0] = rows  # bought before charted/adjusted cards and extras
    if not shop.get('soldiers_done') and type(shop.get('soldiers')) is int:
        available = _soldier_spendable(mem, shop, header, recruit=False)
        if available is not None and available < shop['soldiers']:
            shop['soldiers'] = available
            shop['soldiers_done'] = available == 0
    _record(mem, 'boss_card_rebuy_plan', month=shop['key'], chart_step=step,
            strategy_variant='boss_card_rebuy', plan={'cards': [list(r) for r in rows],
                                                      'soldiers': shop.get('soldiers')},
            observed_metric=evidence,
            reason='ボス注文の切り札の実在庫が足りないため、賃金予備・卵回復・修理費を残した資金で商人から買い直す'
                   '（20人以下の兵士補充はこれより先）')


def note_card_purchase(mem, card, qty):
    """A confirmed merchant purchase of a boss-kit card returns it to the boss kit.

    The quote was matched and うむッ pressed (the same basis as ``bought``).
    ``bargains.note_card_bought`` has already added the copies to the ledger
    when the kind was known; only an unknown kind is recorded as UNSEEN here,
    so a copy is counted once (owner 2026-11-22). Removing the copy from
    ``card_drop`` lets the next boss sortie look for it; its scroll budget and
    miss count restart so a proven-absent copy is dropped again, not held for.
    """
    kit = boss_kit(mem)
    if kit is None or type(qty) is not int or qty <= 0 or card not in kit[1]:
        return
    step = kit[0]
    unseen_copies = None
    if held(mem, card) is None:
        # Unknown kind: the field ledger cannot take the copies yet.
        ledger = mem.get(UNSEEN)
        if not isinstance(ledger, dict):
            ledger = mem[UNSEEN] = {}
        previous = ledger.get(card, 0)
        ledger[card] = (previous if type(previous) is int and previous > 0 else 0) + qty
        unseen_copies = ledger[card]
    dropped = (mem.get('card_drop') or {}).get(step)
    restored = 0
    while isinstance(dropped, list) and card in dropped and restored < qty:
        dropped.remove(card)
        restored += 1
    if restored:
        (mem.get('card_scroll') or {}).pop(step, None)
        (mem.get('card_miss') or {}).pop(f'{step}:{card}', None)
    _record(mem, 'boss_card_restored' if restored else 'boss_card_bought', chart_step=step,
            card=card, qty=qty,
            observed_metric={'restored': restored, 'card_drop': list(dropped or ()),
                             'bought_unseen': unseen_copies,
                             'card_stock': (mem.get('card_stock') or {}).get(card)},
            reason=('買い直したボス札を外した札から戻し、次のボス出撃で携行する。在庫は台帳と次の札一覧で確認する'
                    if restored else 'ボス札の購入を記録し、札一覧で在庫を確認するまで重ねて買わない'))


def boss_card_reserved(mem, order, card):
    """A non-boss sortie may not add a copy the battle cannot spend.

    Strong cards are carried to strong generals (owner 2026-10-03); only the
    measured surplus beyond the base boss kit is spare for that (g825: the
    strong-card kit took 1-B1's クースカン in ordinary sorties).

    A boss-only card (``reference.BOSS_ONLY_CARDS``) is never a supplement: the
    battle refuses it before a measured boss entry (owner 2026-11-06), so
    carrying it only risks losing it with the general (owner 2026-11-08;
    g1153 13:21 ココット carried a surplus バルムンク as the measured
    egg-dropper to ドンダム, never spent it against ゼウス and lost it).
    """
    if _is_boss_order(order, mem):
        return False
    if card in reference.BOSS_ONLY_CARDS:
        return True
    kit = boss_kit(mem)
    if kit is None or card not in kit[1]:
        return False
    seen = (mem.get('card_stock') or {}).get(card)
    return type(seen) is int and seen <= kit[1][card]
