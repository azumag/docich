"""戦略層: the monthly budget (soldiers, eggs, recruits, chikujou, merchants).

Price knowledge, wage/cash reserves, egg-recovery and repair targets, recruit
priority and the chikujou reserve. These functions decide amounts and
priorities; the month/shop flows carry them out through the menus.
"""
from __future__ import annotations
from ..state import egg_memory
from ..state.regions import (world as _world, sorties as _sorties,
                             plan as _plan_region, flow as _flow)
from ..state.house_phases import HousePhase

from ... import hanjuku_chart as chart
from ...hanjuku_egg_reference import general_max_hp
from ...hanjuku_reference import CARDS as REFERENCE_CARDS
from ..decision_log import _record
from ..os_layer.readers import STATUS_NAMES
from ..os_layer.world import NAME, _owned
from .orders import _hero_egg_broken
from .soldier_fallback import egg_deferred_for_soldiers, refresh_soldier_egg_deferral


# ---------------------------------------------------------------- month
def _month_key(header):
    return f"{header['year']}-{header['month']}" if header else None


# Measured cart prices. グリンボー/ミックミー/ブラッキー come from the base
# charts (2.md -66G/11個・-80G/2個, 3.md -63G/21個); the rest are measured.
KNOWN_PRICES = {'イッテツーン': 1, 'ノリウツール': 18, 'クースカン': 24, 'ゼンマイン': 32,
                'グリンボー': 6, 'ミックミー': 40, 'ブラッキー': 3,
                'マグネガキン': 34, 'エンジェリン': 32, 'ころぼぐんだん': 5}
# Other cards can be picked from an observed merchant listing when rich.
# Reference prices are upper bounds, never proof that a merchant stocks a card.
KNOWN_PRICES.update({name: data['price'] for name, data in REFERENCE_CARDS.items()
                     if name not in KNOWN_PRICES and type(data.get('price')) is int
                     and data['price'] > 0})
# These two requested cards have *no* reference gold price (event/treasure
# only). The large value is an acceptance ceiling, NOT an asserted shop price:
# they may be bought only after a readable real listing and verified quote.
UNPRICED_CARDS = ('フットバース', 'ピッグローラー')
KNOWN_PRICES.update({name: 999 for name in UNPRICED_CARDS})

# 兵士は1G=1人で2桁入力が上限。チャート計画の無い月の残金はここまでの補充に使う。
SOLDIER_CAP = 99
SOLDIER_ENOUGH = 50   # owner 2026-10-11: with this many on hand, buy no more soldiers
SOLDIER_TOPUP = 100   # the wider target _soldier_target asks for when cash allows
# Owner 2026-10-17: 兵士がこの人数以下の月は、卵・将軍・切り札より補充を最優先する。
LOW_ARMY = 20
LOW_ARMY_KEY = 'low_army_refill'


def _soldier_count_scope(mem, header):
    from ..os_layer.roster import run_identity
    identity = run_identity(mem.get('_run_identity'))
    key = _month_key(header)
    chapter = mem.get('chapter')
    return ([identity, chapter, key] if identity is not None
            and type(chapter) is int and 1 <= chapter <= 12
            and key is not None and key == mem.get('month') else None)


def _soldier_count_current(mem, header):
    scope = _soldier_count_scope(mem, header)
    count = mem.get('soldiers_seen')
    return (scope is not None and mem.get('soldiers_seen_scope') == scope
            and mem.get('soldiers_seen_key') == scope[-1]
            and type(count) is int and count >= 0)


def _army_count_increment(state, field, limit):
    value = state.get(field, 0)
    value = value + 1 if type(value) is int and 0 <= value < limit else limit
    state[field] = value
    return value


def low_army_first(shop):
    """This month's measured low army is refilled before eggs, recruits and cards."""
    state = shop.get(LOW_ARMY_KEY) if isinstance(shop, dict) else None
    return (isinstance(state, dict) and type(state.get('version')) is int
            and state['version'] == 1 and state.get('active') is True)


def _low_army_planned(mem, shop, header):
    """A low-army refill was planned for this run/chapter/month's measured count."""
    state = shop.get(LOW_ARMY_KEY) if isinstance(shop, dict) else None
    return (isinstance(state, dict) and _soldier_count_current(mem, header)
            and mem['soldiers_seen'] <= LOW_ARMY
            and state.get('scope') == _soldier_count_scope(mem, header))


def _low_army_refill(mem, shop, header):
    """A measured army of LOW_ARMY or fewer takes the month's cash first.

    Owner (2026-10-17): 兵士が20人以下の時は卵や将軍、切り札より補充を最優先。
    Only the house repair money stays in hand; the
    egg recovery hold, the hiring fee and unbought merchant cards wait for what
    the refill leaves (the merchant visit waits until the refill is settled).
    Recruitment waits for next month, as an empty army's always did. This is
    revalidated on every month observation; payment, receipts and attempt
    limits stay with the quantity editor and the free count inspection.
    """
    state = shop.get(LOW_ARMY_KEY) if isinstance(shop, dict) else None
    if isinstance(state, dict):
        state['active'] = False  # revalidate even on a faded/stale observation
    scope = _soldier_count_scope(mem, header)
    check = _flow(mem).get('army_count_check')
    if (isinstance(check, dict) and check.get('scope') == scope
            and (check.get('stage') == 'unverified'
                 or (check.get('stage') == 'closing' and check.get('result') == 'unverified'))):
        return  # an aborted inspection/refill cannot renew its monthly budget
    if (not _soldier_count_current(mem, header) or mem['soldiers_seen'] > LOW_ARMY
            or not shop or shop.get('key') != _month_key(header)
            or shop.get('soldier_receipt') or _flow(mem).get('month_sub')
            or shop.get('recruit') in ('opened', 'unverified')
            or egg_deferred_for_soldiers(shop)):
        return
    gold = (header or {}).get('gold')
    proposal = dict(shop, reserve=0, recruit_reserve=0, merchant_done=True)
    available = _soldier_spendable(mem, proposal, header, recruit=False, low_army=True)
    if available is None:
        return
    count = mem['soldiers_seen']
    total = _soldier_target(mem, shop, header)
    target = min(SOLDIER_CAP, max(0, total - count))
    amount = min(target, available)
    if amount <= 0:
        return  # no cash remains outside repair reservations
    if shop.get('recruit') != 'done':
        shop['recruit'] = 'deferred_army'
    shop.update(recruit_priority=False, recruit_reserve=0)
    extras = shop.get('bargain_cards')
    if extras and isinstance(shop.get('items'), list):
        # The spare-cash pass ran first: this month has no spare cash after all.
        shop['items'][:] = [row for row in shop['items'] if row[0] not in extras]
        shop['bargain_cards'] = []
    previous = state if isinstance(state, dict) else {}
    shop[LOW_ARMY_KEY] = {'version': 1, 'scope': scope, 'count': count,
                          'amount': amount, 'active': True}
    shop.update(soldiers=amount, soldiers_done=False, soldiers_target=target, closed=False,
                soldier_total_target=total)
    if (previous.get('scope') != scope or previous.get('count') != count
            or previous.get('amount') != amount):
        cards = [] if shop.get('merchant_done') else shop.get('items') or []
        _record(mem, 'low_army_refill_plan', month=shop['key'],
                observed_metric={'soldiers': count, 'gold': gold, 'refill': amount,
                                 'target': target, 'held': gold - available,
                                 'egg_reserve_after': shop.get('reserve', 0),
                                 'cards_after': [row[0] for row in cards
                                                 if isinstance(row, (list, tuple)) and row]
                                                if isinstance(cards, (list, tuple)) else None},
                reason='実兵数が20人以下のため、卵回復・将軍募集・切り札購入より先に、修理費だけを残した資金で兵士を補充する')


def _soldier_target(mem, shop, header):
    """Normally 50 on hand; about 100 only after necessities and spare cash."""
    gold = (header or {}).get('gold')
    if type(gold) is not int:
        return SOLDIER_ENOUGH
    cards = [] if shop.get('merchant_done') else shop.get('items') or []
    if (not isinstance(cards, (list, tuple))
            or any(not isinstance(row, (list, tuple)) or len(row) != 2
                   or not isinstance(row[0], str) or row[0] not in KNOWN_PRICES
                   or type(row[1]) is not int or row[1] < 0 for row in cards)
            or any(type(n) is not int or n < 0
                   for n in (shop.get('reserve', 0), shop.get('recruit_reserve', 0)))):
        return SOLDIER_ENOUGH
    repair = _house_repair_reserve(shop)
    if type(repair) is not int:
        return SOLDIER_ENOUGH
    egg = (0 if shop.get('egg') in ('done', 'not_needed') else
           max(shop.get('reserve', 0), EGG_RECOVER_COST * len(_egg_recovery_targets(mem))))
    held = (egg + repair + shop.get('recruit_reserve', 0)
            + sum(KNOWN_PRICES[name] * qty for name, qty in cards))
    key = (_month_key(header) if isinstance(header, dict)
           and header.get('year') is not None
           and header.get('month') is not None else None)
    count = mem.get('soldiers_seen')
    known = (key is not None and mem.get('soldiers_seen_key') == key
             and type(count) is int and count >= 0)
    extra = max(0, 100 - count) if known else 100
    return 100 if gold - held >= extra + RECRUIT_COST else SOLDIER_ENOUGH


def _soldier_wage_hold(mem):
    """Spending hold for wages: zero (owner 2026-10-20, Issue #2367).

    Necessary refills may use all current gold even if the balance ends at 0G.
    The old measured-payroll/WAGE_RESERVE floor is kept as an observation in
    ``_egg_recovery_wage_floor`` but no longer blocks a purchase.
    """
    return WAGE_SPEND_HOLD


def _soldier_spendable(mem, shop, header, *, recruit=True, low_army=False):
    """One actual cash/reservation gate for planning and payment."""
    if (not isinstance(header, dict)
            or any(type(header.get(k)) is not int for k in ('year', 'month', 'gold'))
            or header['year'] < 1 or not 1 <= header['month'] <= 12 or header['gold'] < 0
            or shop.get('key') != _month_key(header)
            or (mem.get('_run_identity') is not None
                and mem.get('month') not in (None, shop.get('key')))):
        return None
    # Pending chapter arrivals cannot block soldier cash entirely (#2611).
    # Necessary spending has no wage hold (#2367); measured reservations and
    # payment verification still apply.
    first = low_army or low_army_first(shop)
    repair = (_affordable_repair_reserve(shop, header['gold']) if first
              else _house_repair_reserve(shop))
    egg, hiring = shop.get('reserve', 0), shop.get('recruit_reserve', 0) if recruit else 0
    cards = [] if shop.get('merchant_done') or first else shop.get('items') or []
    if (repair is None or any(type(v) is not int or v < 0 for v in (egg, hiring))
            or not isinstance(cards, (list, tuple))
            or any(not isinstance(row, (list, tuple)) or len(row) != 2
                   or not isinstance(row[0], str) or row[0] not in KNOWN_PRICES
                   or type(row[1]) is not int or row[1] < 0 for row in cards)):
        return None
    if first:
        egg = hiring = 0  # a low army is refilled before eggs, recruits and cards
    return max(0, header['gold'] - _soldier_wage_hold(mem) - egg - repair - hiring
               - sum(KNOWN_PRICES[name] * qty for name, qty in cards))


def _collapsed_army(mem, shop, header, target):
    """A measured army at or below half the month's refill target (#4555).

    The refill target itself is the measure: fifty, or a hundred when spare
    cash planned the larger army. Half of it is a collapse; rebuilding then
    takes the month's balance ahead of the egg, recruit and card holds (only
    the house repair money stays back, the same rule the low-army refill
    follows for twenty or fewer).
    """
    key = (_month_key(header) if isinstance(header, dict)
           and header.get('year') is not None
           and header.get('month') is not None else None)
    count = mem.get('soldiers_seen')
    return (key is not None and isinstance(shop, dict) and key == shop.get('key')
            and mem.get('soldiers_seen_key') == key
            and type(count) is int and count >= 0
            and type(target) is int and count * 2 <= target)


def _unaffordable_live_recovery(shop, gold):
    """A live egg recovery this month's gold cannot pay keeps its hold.

    The collapsed rebuild may pass a recovery hold the month can actually pay
    (#4555), but the accumulating hold of a recovery it cannot pay is never
    troop money: spending it guarantees the egg stays broken (owner 2026-09-28,
    test_unaffordable_recovery_never_consumes_its_money_on_troops).
    """
    if shop.get('egg') in ('done', 'not_needed', 'skipped', None) or not shop.get('reserve'):
        return False
    if type(gold) is not int or gold < 0:
        return False
    return gold < _egg_estimate(shop)


def _collapsed_refill_budget(shop, gold):
    """Cash bound a collapsed army's refill may use: all but the repair money."""
    repair = (_affordable_repair_reserve(shop, gold) if low_army_first(shop)
              else _house_repair_reserve(shop))
    return max(0, gold - repair) if type(gold) is int and type(repair) is int else None


# A zero refill plan may be redone once for each of these: it was sized before
# the month's count was read, or by an egg hold the game has since released.
REPLAN_FLAGS = ('soldier_replan_after_measurement', 'soldier_replan_after_release')


def _replan_armed(shop):
    return (shop.get('variant') == 'soldier_refill_only' and not shop.get('refill_outcome')
            and any(shop.get(flag) for flag in REPLAN_FLAGS))


def _release_egg_reserve(shop):
    """Drop the egg hold on evidence it is not owed; reopen the zero plan it sized.

    docich#6270: the count was already read when 2-10 (23 soldiers) and 4-1
    (37 soldiers) planned zero behind the hold. The game then said no recovery
    was needed and both months closed with the cash unspent.
    """
    previous = shop.get('reserve', 0)
    shop['reserve'] = 0
    if (type(previous) is int and previous > 0 and not shop.get('soldiers')
            and shop.get('variant') == 'soldier_refill_only'
            and not shop.get('soldier_receipt') and not shop.get('refill_outcome')):
        shop['soldier_replan_after_release'] = True


def _limit_soldier_refill(mem, shop, header, *, payment=False):
    # Never rewrite a dispatched purchase or its pending payment receipt.
    if shop.get('soldier_receipt') or _flow(mem).get('month_sub'):
        return
    # A zero plan closes with soldiers_done before the month's count is even
    # measured; that unpaid close is exactly what the replan below reopens.
    # Every other finished refill (paid, cancelled, limited) stays final.
    if shop.get('soldiers_done') is True and (payment or not _replan_armed(shop)):
        return
    target = _soldier_target(mem, shop, header)
    key = (_month_key(header) if isinstance(header, dict)
           and header.get('year') is not None
           and header.get('month') is not None else None)
    count = mem.get('soldiers_seen')
    known = (key is not None and key == shop.get('key')
             and mem.get('soldiers_seen_key') == key
             and type(count) is int and count >= 0)
    need = max(0, target - count) if known else target
    cap = min(SOLDIER_CAP, need)
    # An unauthorised hiring fee must not shrink the necessary army and then
    # use that artificial spare cash to authorise itself. Keep the provisional
    # requirement for that gate; the actual digit confirmation is cash-capped.
    gold = (header or {}).get('gold')
    collapsed = _collapsed_army(mem, shop, header, target)
    spendable = held = budget = None
    if payment:
        spendable = _soldier_spendable(mem, shop, header)
        if collapsed and spendable is not None:
            rebuild = _collapsed_refill_budget(shop, gold)
            if rebuild is not None:
                spendable = rebuild
        budget = spendable if spendable is not None else 0
    elif type(gold) is int:
        # No payroll hold: the plan may use the cash left after the other
        # necessary reservations, even down to 0G. The optional recruitment
        # fee is not one of them: it must not shrink the necessary refill and
        # then use that artificial spare cash to authorise itself (#2367).
        if low_army_first(shop):
            repair = _affordable_repair_reserve(shop, gold)
            held = repair if type(repair) is int else _month_held_reserve(shop)
        else:
            held = _month_held_reserve(shop)
            if type(held) is int and collapsed and not _unaffordable_live_recovery(shop, gold):
                repair = _house_repair_reserve(shop)
                held = repair if type(repair) is int else held
        budget = max(0, gold - held) if type(held) is int else 0
    if budget is not None:
        cap = min(cap, budget)
    if not payment and _soldier_count_current(mem, header) and _replan_armed(shop):
        current = shop.get('soldiers')
        if type(current) is int and 0 <= current < cap:
            shop['soldiers'] = cap
            shop['soldiers_done'] = False
            # Once per arming: the recruit hold may trim this plan again and
            # must not be undone on every following frame.
            for flag in REPLAN_FLAGS:
                shop.pop(flag, None)
            _record(mem, 'soldier_refill_replanned', month=shop.get('key'),
                    observed_metric={'before': current, 'after': cap, 'soldiers': count,
                                     'target': target, 'gold': (header or {}).get('gold'),
                                     'reserve': shop.get('reserve', 0),
                                     'repair_reserve': _house_repair_reserve(shop)},
                    reason='当月の実兵数を基に、兵数未確認時または解放済みの卵予約で0になった兵士補充を同じ月内で再計画する')
    for field in ('soldiers', 'soldiers_target', 'soldiers_before_recruit'):
        value = shop.get(field)
        if type(value) is int and value >= 0:
            shop[field] = min(value, cap)
    if not shop.get('soldiers'):
        shop['soldiers_done'] = True
        if known and count >= target:
            _record(mem, 'soldier_refill_skip', month=shop.get('key'),
                    observed_metric={'soldiers': count, 'enough': target},
                    reason='当月の実兵士数が予算に応じた目標人数を満たすため資金を残す')
    _note_soldier_refill_plan(mem, shop, header, payment=payment,
                              count=count if known else None, target=target,
                              need=need, cap=cap, budget=budget, held=held,
                              spendable=spendable, collapsed=collapsed)
    shop['soldier_total_target'] = target


def _note_soldier_refill_plan(mem, shop, header, *, payment, count, target,
                              need, cap, budget, held, spendable, collapsed):
    """#4555: keep the reason a month's refill plan stops at 0/1 soldiers.

    The plan is bound either by the measured shortfall (49 -> 50 plans one)
    or by the cash left after the month's holds; record gold, the wage and
    income figures and each reservation so a stalled rebuild shows which one
    bound it. One record per changed signature, so the per-frame reclamp does
    not repeat itself.
    """
    if cap > 1:
        shop.pop('refill_plan_logged', None)
        return
    if need <= cap:
        clamp = 'enough' if need <= 0 else 'target_gap'
    elif payment and spendable is None:
        clamp = 'unreadable_budget'
    else:
        clamp = 'budget'
    signature = [cap, need, target, count, clamp, bool(payment), bool(collapsed),
                 budget, (header or {}).get('gold')]
    if shop.get('refill_plan_logged') == signature:
        return
    shop['refill_plan_logged'] = signature
    income = mem.get('country_income')
    wages = mem.get('country_wages')
    cards = [] if shop.get('merchant_done') else shop.get('items') or []
    card_cost = (sum(KNOWN_PRICES[name] * qty for name, qty in cards)
                 if all(name in KNOWN_PRICES for name, _ in cards) else None)
    _record(mem, 'soldier_refill_plan', month=shop.get('key'),
            observed_metric={'soldiers': count, 'target': target, 'need': need,
                             'cap': cap, 'clamp': clamp, 'payment': bool(payment),
                             'collapsed_army': bool(collapsed),
                             'gold': (header or {}).get('gold'),
                             'wage_hold': _soldier_wage_hold(mem),
                             'income': income.get('income') if isinstance(income, dict) else None,
                             'wages': wages.get('wages') if isinstance(wages, dict) else None,
                             'egg_reserve': shop.get('reserve', 0),
                             'repair_reserve': _house_repair_reserve(shop),
                             'recruit_reserve': shop.get('recruit_reserve', 0),
                             'card_cost': card_cost,
                             'held_reserve': held, 'spendable': spendable},
            reason=('当月の兵士補充の計画が0/1人で止まったため、'
                    '実測兵数・目標・所持金・収入・各種予約のどれで絞られたかを記録する'))


# Issue #2366: how a month's refill ended when no payment was matched. Only a
# paid soldier_refill_receipt is a purchase; an A press, a planned count or a
# control "done" flag never is.
REFILL_OUTCOMES = frozenset({'cancelled', 'insufficient_funds', 'unverified',
                             'attempt_limit', 'not_attempted'})


def refill_outcome(mem, shop, outcome, reason, **detail):
    """Record once per month why the soldier refill ended unpaid."""
    if (not isinstance(shop, dict) or outcome not in REFILL_OUTCOMES or shop.get('refill_outcome')
            or (shop.get('soldier_receipt') or {}).get('status') == 'paid'):
        return
    shop['refill_outcome'] = outcome
    key, count = shop.get('key'), mem.get('soldiers_seen')
    current = key is not None and mem.get('soldiers_seen_key') == key and type(count) is int
    planned = shop.get('soldiers')
    _record(mem, 'soldier_refill_outcome', month=key, resulting_event=outcome,
            observed_metric={'outcome': outcome, 'planned': planned if type(planned) is int else None,
                             'soldiers': count if current else None, 'gold': mem.get('gold'), **detail},
            reason=reason)


def _soldiers_enough(mem, shop, header):
    key = _month_key(header) if header else None
    count = mem.get('soldiers_seen')
    return (key is not None and key == shop.get('key') and mem.get('soldiers_seen_key') == key
            and type(count) is int and count >= _soldier_target(mem, shop, header))
# Owner 2026-10-20 (Issue #2367): 給与のための資金温存を廃止する。毎月、
# 必要な用途に所持金を使い切ってよい。支払後の残高が0Gになること自体を
# 理由に兵士補充・卵回復・募集を止めない。強制解雇が起きた場合は最弱将軍を
# 選ぶ (hanjuku_reference.weakest_general / flows.shop.discharge_step)。
# 実際の価格・所持金・支払済みreceiptの照合は従来どおり維持する。
# 必要支出は WAGE_SPEND_HOLD (0) を使う。任意の商人・築城は
# WAGE_RESERVE と実測給与による従来の留保を維持する。
WAGE_RESERVE = 30
WAGE_SPEND_HOLD = 0
# 月一の たまごのかいふく / しょうぐんぼしゅう (gcgx: どちらも50G)。
EGG_RECOVER_COST = 50
RECRUIT_COST = 50
# Owner 2026-12-06: do not open a recruitment while the measured balance
# is below 60G. This is a pre-payment balance floor, not a post-payment
# 60G reserve; the existing repair/egg holds can still require more.
RECRUIT_MINIMUM_GOLD = 60
# Owner 2026-11-02: with cash to spare (1000G or more) a general shortage is
# filled in one monthly visit instead of one general per month.
RECRUIT_BATCH_GOLD = 1000


def _batch_active(shop):
    batch = shop.get('recruit_batch') if isinstance(shop, dict) else None
    return isinstance(batch, dict) and type(batch.get('left')) is int and batch['left'] > 0


def _batch_continuing(shop):
    """A batch that already paid for at least one general this month."""
    return _batch_active(shop) and type(shop['recruit_batch'].get('done')) is int \
        and shop['recruit_batch']['done'] > 0


def _recruit_units(shop):
    """Recruit fees to keep aside: the whole batch, else one."""
    return shop['recruit_batch']['left'] if _batch_active(shop) else 1
# 月イチイベント「ゴニンジャー」(gcgx event.html: 50Gで敵将軍の暗殺を依頼できる。
# 成功率は低い)。隠密戦隊ごにんじゃーへの依頼料。
GONINJA_COST = 50
# Owner (2026-10-17): 300G未満なら断る。募集の閾値には使わない。
GONINJA_MIN_GOLD = 300
MONTH_SUB_LIMIT = 8              # A presses through an unmeasured sub-screen
# The month menu stays on screen for a few observations after the A press that
# opens a sub (g462 18:06:02-05); only that stale frame may not end the sub.
MONTH_SUB_MENU_WAIT = 4
# docich#6053: an absolute bound on a pending soldier receipt. The menu-wait
# count only advances on frames where the month menu reads ready; a payment
# confirmation parked over the menu kept it false forever and month_step
# returned [] until screen_stalled (g1373). ~90 s at the 1.5 s cadence.
SOLDIER_RECEIPT_PENDING_LIMIT = 60
RECRUIT_CANDIDATE_LIMIT = 32     # paid candidate introductions outlast the generic 8 observations
EGG_RITUAL_LIMIT = 64            # measured paid recovery includes a long chant
MONTH_SUB_ABORT_B_LIMIT = 12     # ignored Bs (~18 s) before plain text is advanced with A (g662)
# After this many abort Bs the sub-action is abandoned for the month: the menu
# keeps offering it, so an endless B is an endless loop (g1163 2026-11-11
# 23:08-23:25: month menu and shop list flipped every 1.5 s until the repetition
# detector latched screen_stalled).
MONTH_SUB_ABANDON_BACKS = 20


def _eligible_recovery_actors(mem, actors):
    """A complete current survey limits payable owners, not historical stock."""
    from ..os_layer.roster import completed_survey
    survey = completed_survey(mem)
    if (survey is None or mem.get('recruit_payroll_pending')
            or 'roster_started' in (_flow(mem).get('house') or {})):
        return set(actors)
    return set(actors).intersection(survey['receipt']['names'])


def _depleted_eggs(mem):
    # Ordinary eggs recover to four, while one-shot/king eggs hold only one.
    # #4415: read the newest egg observation, so a measured no-egg / broken egg
    # is not budgeted as a recovery debt and a later recovery is not double-paid.
    return _eligible_recovery_actors(mem, egg_memory.depleted_egg_names(mem))


def _egg_measured_cost(mem):
    """Price one recovery per egg whose count was actually read below full.

    This is the price the month menu gates on: a recheck name is a question,
    not a debt, and pricing it there would refuse a check the game may quote at
    nothing (g574 2-9: one unread name priced 50G against 55G on hand, the
    screen was never opened; 3-2: two names priced 100G, the screen was 50G).
    The monthly hold in ``_extras_reserve`` stays an upper bound and the quote
    screen checks actual cost and repair reservations before payment.
    """
    return EGG_RECOVER_COST * len(_depleted_eggs(mem))


def _egg_recovery_targets(mem):
    targets = _depleted_eggs(mem)
    # An attempted summon makes the sortie count stale. Check the recovery
    # screen; this flag is not proof of consumption and never decrements stock.
    targets.update(mem.get('egg_recheck') or [])
    from ..os_layer.roster import completed_survey
    survey = completed_survey(mem)
    if survey is not None:
        targets.update(name for name, fields in survey.get('dirty', {}).items() if 'egg' in fields)
    shop = mem.get('shop') or {}
    paid = (shop.get('egg_paid_actors') or []) if shop.get('key') == mem.get('month') else []
    return sorted(_eligible_recovery_actors(mem, targets).difference(paid))


def _extras_reserve(mem, header):
    """Reserve the cost of all observed depleted eggs before soldiers.

    Owner rule (2026-09-28): with 50+ soldiers on hand (read from the
    「へいしすうはNめい」 line), egg recovery wins even when the gold is
    short of the full cost: hold ALL of it for the egg and buy no soldiers,
    so the balance grows until the recovery can run.

    The hero's depleted egg reserves first even without the soldier count:
    a castle defense cannot be retreated from and an eggless hero cannot
    answer a summon (g458 15:45: どうし 90 vs シェーブル 27, the enemy's egg
    summon came, the hero's egg was spent and he died -> game over).
    """
    targets = _egg_recovery_targets(mem)
    # The hold is an upper bound (recheck names included): it is money kept
    # from the soldiers and released in full once the real quote is paid, so a
    # possibly consumed egg must still own its fifty (a stale full sortie count
    # after an attempted summon). The gate that opens the screen prices the
    # measured eggs only - see _egg_estimate.
    cost = EGG_RECOVER_COST * len(targets)
    gold = (header or {}).get('gold')
    # Owner (2026-10-12): depleted eggs take their money before troops,
    # including armies below fifty. An unknown count cannot waive recovery.
    # Owner (2026-10-15): a known skip may release this hold for a measured
    # insufficient army, once, through refresh_soldier_egg_deferral.
    # Owner (2026-10-17): a measured army of LOW_ARMY or fewer is refilled
    # ahead of this hold (_low_army_refill); the hold itself is kept.
    if type(gold) is not int or gold < 0 or not cost:
        reserve = 0
    else:
        # 卵へ温存（兵士は今月見送り）。給与の留保はしない (Issue #2367)。
        reserve = min(cost, gold)
    return reserve, not _charted_purchase_ahead(mem, header)


def _egg_recheck(mem):
    ally = (mem.get('battle') or {}).get('ally')
    if ally:
        from ..os_layer.roster import dirty_status
        dirty_status(mem, [ally], fields=('egg',))
        pending = mem.setdefault('egg_recheck', [])
        if ally not in pending:
            pending.append(ally)


def _refresh_egg_priority(mem, shop, header):
    """Keep recoverable eggs first; a known skip must not starve the army."""
    if refresh_soldier_egg_deferral(mem, shop, header):
        return
    key = _month_key(header) if header else None
    if (key is None or key != shop.get('key')
            or shop.get('egg') in ('done', 'not_needed')):
        return
    targets = _egg_recovery_targets(mem)
    if not targets:
        from ..os_layer.roster import completed_survey
        if (completed_survey(mem) is not None and not mem.get('recruit_payroll_pending')
                and 'roster_started' not in (_flow(mem).get('house') or {})
                and shop.get('egg') not in ('opened', 'unverified')
                and (_flow(mem).get('month_sub') or {}).get('kind') != 'egg'
                and (shop.get('reserve', 0) or shop.get('egg_priority'))):
            previous = shop.get('reserve', 0)
            _release_egg_reserve(shop)
            shop.update(egg_cost=0, egg_priority=False)
            if (shop.get('egg_before_recruit') and shop.get('egg') == 'skipped'
                    and not shop.get('egg_recheck_settled')):
                shop['egg'] = 'check'  # a probe, never an inferred full egg
            _record(mem, 'egg_reserve_roster_reconciled', month=key,
                    observed_metric={'previous_reserve': previous,
                                     'current_members': completed_survey(mem)['receipt']['names']},
                    reason='同ラン同月の完全実名簿に回復対象がいないため、履歴を残して旧卵予算だけ再照合する')
        return
    if not shop.get('egg_priority'):
        shop['egg_priority'] = True
        if (shop.get('egg') not in ('opened', 'unverified')
                and not shop.get('egg_recheck_settled')):
            shop['egg'] = 'pending'
        _record(mem, 'egg_priority_replan', month=key,
                observed_metric={'soldiers': mem.get('soldiers_seen'), 'gold': (header or {}).get('gold'),
                                 'targets': targets, 'soldiers_planned': shop.get('soldiers')},
                reason='卵の回復対象が残るため、保存済みの購入計画も兵士補充より回復を優先する')
    shop['egg_cost'] = _egg_measured_cost(mem)
    reserve, _ = _extras_reserve(mem, header)
    shop['reserve'] = max(shop.get('reserve', 0), reserve)


def _egg_before_soldiers(shop):
    return bool((shop.get('egg_priority') or shop.get('egg_before_recruit'))
                and shop.get('egg') not in ('done', 'not_needed')
                and not egg_deferred_for_soldiers(shop) and not low_army_first(shop))


def _prepare_recruit_egg_check(mem, shop, gold):
    """Recruitment may spend only after this month's recovery is resolved.

    Empty caches are unknown, so probe the game's recovery screen even when
    no named depleted egg was read. A saved failed check is reconsidered once
    on adoption of this guard; an unverified payment is never retried.
    """
    if (shop.get('recruit') not in ('pending', 'check')
            or shop.get('egg') in ('done', 'not_needed')
            or shop.get('egg_before_recruit') or egg_deferred_for_soldiers(shop)):
        return
    shop['egg_before_recruit'] = True
    if shop.get('egg') in (None, 'check', 'skipped') and not shop.get('egg_recheck_settled'):
        shop['egg'] = 'pending'
    elif shop.get('egg') == 'opened' and not _flow(mem).get('month_sub'):
        shop['egg'] = 'unverified'
    shop['egg_cost'] = _egg_measured_cost(mem)
    cost = EGG_RECOVER_COST * len(_egg_recovery_targets(mem))
    if type(gold) is int:
        shop['reserve'] = max(shop.get('reserve', 0), min(cost, gold))


def _defer_recruit_for_egg(mem, shop):
    if shop.get('recruit') in ('pending', 'check'):
        wait = mem.get('defense_wait') or {}
        cycles = wait.get('cycles') if isinstance(wait, dict) else None
        gold = mem.get('gold')
        reserve = shop.get('reserve') if type(shop.get('reserve')) is int else 0
        if (type(cycles) is int and cycles >= 1 and type(gold) is int
                and gold >= reserve + RECRUIT_COST):
            # docich#4688: a castle holding one general can neither donate nor
            # attack, so the army waited six months for a second general while
            # 1501G sat unused and the egg check kept deferring recruitment
            # (ch3 month 11-x: next_order null, no candidates, gold 1501).
            # Recruit when the egg reserve is still paid for.
            _record(mem, 'recruit_promoted_for_stuck_army', month=shop.get('key'),
                    observed_metric={'cycles': cycles, 'gold': gold,
                                     'reserve': reserve, 'egg': shop.get('egg')},
                    reason='全城1将軍で候補が無いまま待機が続くため、卵の確保分を残して募集を優先する')
            return
        shop['recruit'] = 'deferred_egg'
        _record(mem, 'recruit_deferred_egg', month=shop.get('key'),
                observed_metric={'egg_status': shop.get('egg'), 'gold': mem.get('gold')},
                reason='当月の卵回復完了・回復不要を確認できないため募集を行わず次月へ持ち越す')
        from . import goals
        goals.note_attempt(mem, 'recruit', 'deferred')


def _previous_recruit_month(month):
    """Only the immediately preceding in-game month, including year rollover."""
    if not isinstance(month, str):
        return None
    parts = month.split('-')
    if (len(parts) != 2 or any(not part.isdecimal() for part in parts)
            or any(not part or len(part) > 4 for part in parts)):
        return None
    year, number = map(int, parts)
    if year < 1 or not 1 <= number <= 12:
        return None
    if number == 1:
        return f'{year - 1}-12' if year > 1 else None
    return f'{year}-{number - 1}'


def _monthly_general_count_unverified(mem):
    """A monthly status visit must not fall back to historical headcounts."""
    from ..os_layer.roster import country_count
    attempts = mem.get('recruit_month_scan_attempts') or {}
    return (attempts.get('scope') == [mem.get('chapter'), mem.get('month')]
            and type(attempts.get('count')) is int and attempts['count'] > 0
            and country_count(mem, 'generals') is None)


def _reset_unstarted_recruit_plan(mem):
    """A fresh national total supersedes an unpaid provisional batch."""
    shop = mem.get('shop')
    if (not isinstance(shop, dict) or shop.get('key') != mem.get('month')
            or _flow(mem).get('month_sub') or _batch_continuing(shop)
            or shop.get('recruit') in ('opened', 'done', 'unverified')):
        return
    for key in ('recruit_batch', 'recruit_budget_version', 'recruit_measured_budget'):
        shop.pop(key, None)
    shop.update(recruit_priority=False, recruit_reserve=0)


def _garrison_lower_bound(mem):
    """Measured garrison names as a lower-bound headcount, or None.

    Field/legacy planning can use distinct per-castle names without claiming
    a full roster. Once this month's national-status inspection begins, its
    missing count must hold recruitment instead (owner 2026-11-07).
    """
    if _monthly_general_count_unverified(mem):
        return None
    garrison = _world(mem).get('garrison')
    if not isinstance(garrison, dict):
        return None
    names = set()
    for value in garrison.values():
        if isinstance(value, (list, tuple)):
            names.update(g for g in value if isinstance(g, str) and g)
    return len(names) if names else None


def _recruit_headcount(mem):
    """Prefer this month's exact total; use only last month's measured total
    to bootstrap a shortage while the current national status is not yet read.

    The monthly entry flow now inspects the national status before purchases.
    After that inspection begins, a missing current count blocks historical
    fallback. Older/field planning can still carry one provisional month
    (complete=False), never a full new roster or a replacement for the check.
    """
    from ..os_layer.roster import MAX_GENERALS, fresh, run_identity
    if _monthly_general_count_unverified(mem):
        return None, False, []
    country = mem.get('country_general_count') or {}
    identity = run_identity(mem.get('_run_identity'))
    chapter, month = mem.get('chapter'), mem.get('month')
    valid_country = (isinstance(country, dict)
                     and country.get('identity') == identity
                     and type(country.get('count')) is int
                     and 0 <= country['count'] <= MAX_GENERALS)
    if valid_country and country.get('scope') == [chapter, month]:
        return country['count'], True, []
    seen = fresh(mem)
    if seen is not None:
        return len(seen['names']), seen.get('complete') is True, list(seen['names'])
    # A previous run/chapter or a count from two months ago is never an
    # authority to spend. The current run must have a real identity and tick.
    previous = _previous_recruit_month(month)
    if (valid_country and identity is not None and type(chapter) is int
            and previous is not None and country.get('scope') == [chapter, previous]
            and type(country.get('tick')) is int and type(mem.get('tick')) is int
            and 0 <= country['tick'] <= mem['tick']):
        return country['count'], False, []
    return None, False, []


def _recruit_spare_after_necessities(mem, shop, gold):
    """Once each owned castle can be staffed, only real spare cash recruits.

    Keep the existing demand/economy checks. This extra gate reserves pending
    purchases, soldiers and repair; it never borrows the goninja floor.
    """
    count, complete, _ = _recruit_headcount(mem)
    owned = {STATUS_NAMES.get(c, c) for c in _owned(mem)}
    known = {STATUS_NAMES.get(c, c) for c in chart.CASTLE_NAMES.get(mem.get('chapter'), ())}
    evidence = {'generals': count if complete else None,
                'owned_castles': len(owned) if owned and owned <= known else None,
                'gold': gold, 'spare': None}
    if _monthly_general_count_unverified(mem):
        evidence['country_count_unverified'] = True
        return None, evidence
    continuing = _batch_continuing(shop)
    # A partial roster is only a lower bound, but an already approved
    # comfortable-cash recruitment must still reach the real cash check.
    # Keep unknown castle ownership and other incomplete rosters held.
    partial_eligible = (not complete and _recruit_shortage(mem) is not None
                        and type(gold) is int and gold >= RECRUIT_BATCH_GOLD
                        and _recruit_wage_hires(mem) > 0)
    if not continuing and (evidence['owned_castles'] is None
                           or (evidence['generals'] is None and not partial_eligible)):
        return None, evidence
    if partial_eligible:
        evidence['roster_lower_bound'] = count
    if (not continuing and evidence['generals'] is not None
            and evidence['generals'] < evidence['owned_castles']):
        return True, evidence  # the existing shortage cash rules still apply
    cards = [] if shop.get('merchant_done') else shop.get('items') or []
    # A stale provisional refill must not consume the recruitment cash when
    # this run's measured army already meets the current refill target.
    # Keep the original budget if the observation is missing or from another
    # run/month; a planned quantity is never proof of a paid refill.
    key = shop.get('key')
    parts = key.split('-') if isinstance(key, str) else []
    measured_enough = False
    if (len(parts) == 2 and all(part.isdigit() for part in parts)
            and int(parts[0]) >= 1 and 1 <= int(parts[1]) <= 12
            and type(gold) is int):
        header = {'year': int(parts[0]), 'month': int(parts[1]), 'gold': gold}
        measured_enough = (_soldier_count_current(mem, header)
                           and _soldiers_enough(mem, shop, header))
    completed = (shop.get('soldiers_before_recruit_done', shop.get('soldiers_done')) is True
                 or (shop.get('soldier_receipt') or {}).get('status') == 'paid'
                 or measured_enough)
    soldiers = (0 if completed else shop.get('soldiers_before_recruit', shop.get('soldiers')))
    evidence['measured_army_enough'] = measured_enough
    repair = _house_repair_reserve(shop)
    if (type(gold) is not int or any(name not in KNOWN_PRICES for name, _ in cards)
            or type(soldiers) is not int or soldiers < 0
            or type(repair) is not int or repair < 0):
        return None, evidence
    held = (soldiers + repair
            + sum(KNOWN_PRICES[name] * quantity for name, quantity in cards))
    evidence.update(held=held, spare=gold - held)
    return evidence['spare'] >= RECRUIT_COST, evidence


def _recruit_cash_floor(shop):
    """Keep the menu's fee and necessary reserves; no wage hold."""
    repair = _house_repair_reserve(shop)
    egg = (shop.get('reserve', 0) if shop.get('recruit_priority')
           and (shop.get('egg') in ('pending', 'check') or _egg_before_soldiers(shop)) else 0)
    if any(type(value) is not int or value < 0 for value in (repair, egg)):
        return None
    return max(RECRUIT_MINIMUM_GOLD, RECRUIT_COST + repair + egg)


def _recruit_dialog_cash_ready(mem, shop, gold):
    _reserve_general_repair(mem, shop, gold)
    spare, evidence = _recruit_spare_after_necessities(mem, shop, gold)
    floor = _recruit_cash_floor(shop)
    evidence['minimum_gold'] = floor
    if type(gold) is not int or floor is None:
        return None, evidence
    if gold < floor:
        return False, evidence
    return spare, evidence


def _defer_recruit_cash(mem, shop, gold, evidence):
    """Restore only an affordable pre-recruit plan; zero budget is not a receipt."""
    original = shop.get('soldiers_before_recruit')
    completed = (shop.get('soldiers_before_recruit_done', shop.get('soldiers_done')) is True
                 or (shop.get('soldier_receipt') or {}).get('status') == 'paid')
    cards = [] if shop.get('merchant_done') else shop.get('items') or []
    if not completed and type(original) is int and original >= 0:
        held = _month_held_reserve(shop)
        affordable = (max(0, gold - held
                         - sum(KNOWN_PRICES[name] * qty for name, qty in cards))
                      if type(gold) is int and type(held) is int
                      and all(name in KNOWN_PRICES for name, _ in cards) else 0)
        shop['soldiers'] = min(original, affordable)
        shop['soldiers_done'] = shop['soldiers'] == 0  # no purchase claimed
    shop.update(recruit='deferred_cash', recruit_priority=False, recruit_reserve=0)
    _record(mem, 'recruit_cash_held', month=shop.get('key'), observed_metric=evidence,
            reason='募集費・卵・修理の予約を支払い直前にも確認し、城を守る人数がいる場合は必要兵士の予算も温存する')
    from . import goals
    goals.note_attempt(mem, 'recruit', 'deferred')


def _recruit_wage_hires(mem):
    """How many more hires the measured income can carry; 0 when unknown.

    Owner 2026-11-06: with cash in hand (RECRUIT_BATCH_GOLD), keep hiring up
    to MAX_GENERALS while income does not fall below the wages. Both values
    are the measured month-page figures; an unobserved one is not headroom.
    """
    from ..os_layer.roster import MAX_RECRUIT_WAGE
    income = mem.get('country_income')
    wages = mem.get('country_wages')
    inc = income.get('income') if isinstance(income, dict) else None
    wag = wages.get('wages') if isinstance(wages, dict) else None
    if type(inc) is not int or type(wag) is not int:
        return 0
    return max(0, (inc - wag) // MAX_RECRUIT_WAGE)


def _recruit_wage_headroom(mem):
    return _recruit_wage_hires(mem) > 0


def _recruit_target(mem):
    from ..os_layer.roster import roles
    chapter = mem.get('chapter')
    expected = set(chart.CASTLE_NAMES.get(chapter, ())) - {chart.boss_castle(chapter)}
    owned = _owned(mem)
    # Unknown ownership/chapters are not zero castles; aliases count once.
    owned = {STATUS_NAMES.get(c, c) for c in owned}
    expected = {STATUS_NAMES.get(c, c) for c in expected}
    if not owned or not owned <= expected or type(chapter) is not int:
        return None
    raw = (_plan_region(mem).get('chart_plan') or {}).get('recruitment')
    if raw is None:
        raw = chart.RECRUITMENT_BY_CHAPTER.get(chapter, {'per_castle': 2, 'attack': 3})
    try:
        spec = roles(raw)
    except ValueError:
        return None
    # Owner 2026-11-04: 資金に余裕がある（所持金1000G以上）月は、所有城だけで
    # なく、その章のフィールド上の全城（ボス城を除く）の守備・交代分まで
    # 募集してよい。所持金が未観測・1000G未満なら従来どおり所有城で数える。
    # 1000Gは既存のまとめ募集（RECRUIT_BATCH_GOLD）と同じ閾値。
    gold = mem.get('gold')
    comfortable = type(gold) is int and gold >= RECRUIT_BATCH_GOLD
    from ..os_layer.roster import MAX_GENERALS
    if comfortable and _recruit_wage_headroom(mem):
        # Owner 2026-11-06: cash is comfortable and the payroll still leaves
        # room under the income, so fill the roster to the cap.
        return MAX_GENERALS
    castles = expected if comfortable else owned
    target = spec['per_castle'] * len(castles) + spec['attack']
    return min(target, MAX_GENERALS) if target > 0 else None


def _recruit_sufficient(mem):
    count, complete, names = _recruit_headcount(mem)
    target = _recruit_target(mem)
    from ..os_layer.roster import MAX_GENERALS
    # At the cap no recruit can be placed: the missing visible names are not a
    # shortage. g1163 2026-11-14 00:0x: the country held 32 = MAX and the
    # month still logged recruit_roster_unknown because the visible garrison
    # lists were empty.
    if type(count) is int and count >= MAX_GENERALS and complete:
        return True
    # A carried national count can establish a possible shortage, not prove
    # that the same number still serve after a month of battles.
    return (count is not None and target is not None and count >= target
            and (complete or bool(names)))


def _stop_unneeded_recruit(mem, shop):
    if shop.get('recruit') in ('opened', 'done', 'unverified'):
        return True
    if _batch_continuing(shop):
        return False  # preserve the initial shortage across a paid batch
    count, complete, _ = _recruit_headcount(mem)
    if count is None:
        count = _garrison_lower_bound(mem)
    target = _recruit_target(mem)
    if count is not None and target is not None and count < target:
        # Owner 2026-11-06: a partial list is a lower bound; with cash in hand
        # and wage headroom the roster still grows (g1139 48-1 kept
        # recruit_hold=deferred_roster even after the shortage rule changed).
        gold = mem.get('gold')
        if (complete or (type(gold) is int and gold >= RECRUIT_BATCH_GOLD
                         and _recruit_wage_hires(mem) > 0)):
            return False
    sufficient = _recruit_sufficient(mem)
    if sufficient:
        # docich#4724: a full roster is not a full army. ch6 23-x held 32
        # generals, gold 9849 and only 50 soldiers, so every sortie left with
        # the same thin army and the chapter ground on. When spare cash covers
        # the soldier top-up the target already computes (the same rule the
        # shop uses), keep the recruit open: the general brings its soldiers.
        count_now = mem.get('soldiers_seen')
        if (_soldier_target(mem, shop, mem.get('header') if isinstance(mem.get('header'), dict) else None)
                > SOLDIER_ENOUGH and type(count_now) is int and count_now < SOLDIER_TOPUP):
            _record(mem, 'recruit_soldier_topup', month=shop.get('key'),
                    observed_metric={'soldiers': count_now, 'gold': mem.get('gold')},
                    reason='将軍数は足りているが兵士が薄く余剰金があるため、兵士補充を兼ねて募集を続ける')
            return False
    status = 'not_needed' if sufficient else 'deferred_roster'
    if shop.get('recruit') != status:
        _record(mem, 'recruit_not_needed' if sufficient else 'recruit_roster_unknown',
                month=shop.get('key'),
                observed_metric={'roster_lower_bound': count,
                                 'target': target, 'complete': complete},
                reason=('当月の実人数が必要人数以上のため募集を見送る' if sufficient
                        else '当月の人数または必要人数が不明のため募集を保留する'))
    shop['recruit'] = status
    shop['recruit_priority'] = False
    mem['recruit_hold'] = {'chapter': mem.get('chapter'), 'month': shop.get('key'),
                          'reason': ('enough_observed' if sufficient
                                     else 'roster_incomplete' if count is not None and target is not None
                                     else 'roster_or_demand_unknown'), 'status': status}
    if sufficient:
        shop['recruit_reserve'] = 0
    else:
        mem['recruit_roster_recheck'] = True
    return True


def _recruit_shortage(mem):
    count, complete, names = _recruit_headcount(mem)
    if count is None:
        # Owner 2026-11-06: the month's first menu runs before the national
        # status read; the garrison still proves a shortage (lower bound).
        count = _garrison_lower_bound(mem)
    target = _recruit_target(mem)
    if count is None or target is None or count >= target:
        return None
    if not complete:
        # Owner 2026-11-06: a partial list is a lower bound. With cash in hand
        # and wage headroom the roster still grows (g1139 47-12: 12 generals,
        # 9899G, yet recruit_hold=roster_or_demand_unknown for the whole month).
        gold = mem.get('gold')
        if not (type(gold) is int and gold >= RECRUIT_BATCH_GOLD
                and _recruit_wage_hires(mem) > 0):
            return None
    return {'available_observed': names, 'count_lower_bound': count,
            'target': target, 'total_roster': count,
            'garrison': _world(mem).get('garrison') or {}, 'placement': 'observed_only'}


def _stop_uneconomic_recruit(mem, shop):
    """Recruitment is not gated by the payroll/income balance (Issue #2367).

    Owner 2026-10-20: 給与収支が不明／赤字であることだけを理由に、必要な
    募集を保留しない。実価格・実残金・必要兵士・卵・修理の予約、未払い
    receipt は従来どおり別のゲートで扱う。Owner 2026-10-21: 現在の
    完全一覧で不足を確認できれば、前章の未確認メンバーを記録に残して募集する。
    """
    if shop.get('recruit') in ('opened', 'done', 'unverified'):
        return False  # finish the existing conversation without guessing refunds
    if _batch_continuing(shop):
        return False
    if (not mem.get('recruit_payroll_pending')
            or (shop.get('key') == mem.get('month') and _recruit_shortage(mem))):
        mem.pop('recruit_hold', None)
        return False
    status = 'deferred_economy'
    if shop.get('recruit') != status:
        _record(mem, 'recruit_membership_held', month=shop.get('key'),
                observed_metric={'pending_employees': mem.get('recruit_payroll_pending') or []},
                reason='章替わり後の在籍メンバーが未確認のため、名簿を再確認するまで募集を保留')
    shop['recruit'] = status
    shop['recruit_priority'] = False
    mem['recruit_hold'] = {'chapter': mem.get('chapter'), 'month': shop.get('key'),
                          'reason': 'pending_employees', 'status': status}
    mem['recruit_roster_recheck'] = True
    return True

def _house_repair_reserve(shop):
    values = (shop.get('hero_repair_reserve', 0), shop.get('general_repair_reserve', 0))
    return sum(values) if all(type(v) is int and v >= 0 for v in values) else None


def _affordable_repair_reserve(shop, gold):
    """The hero-first repair reservation this month's gold can actually pay."""
    hero = shop.get('hero_repair_reserve', 0)
    general = shop.get('general_repair_reserve', 0)
    if any(type(v) is not int or v < 0 for v in (gold, hero, general)):
        return None
    kept = 0
    if hero and gold >= hero:
        kept += hero
    if general and gold - kept >= general:
        kept += general
    return kept


def _month_held_reserve(shop):
    egg = shop.get('reserve', 0)
    repair = _house_repair_reserve(shop)
    return egg + repair if type(egg) is int and egg >= 0 and type(repair) is int else None


def _general_repair_targets(mem):
    """Named current castle statuses that the house route can safely recheck."""
    from ..os_layer.world import HOUSE_VIEW, _castle_status_after_sortie, _repair_hp_ready
    if mem.get('chapter') not in HOUSE_VIEW:
        return []
    owned = _owned(mem)
    if not owned:
        return []
    targets = []
    for name, info in (mem.get('house_eggs') or {}).items():
        if (name == NAME or not isinstance(info, dict) or info.get('general') != name
                or general_max_hp(name) is None or info.get('broken') is not True
                or info.get('location') != 'castle' or info.get('location_observed') is not True
                or info.get('observed_chapter') != mem.get('chapter')
                or not mem.get('month') or info.get('month') != mem.get('month')
                or type(info.get('observed_tick')) is not int or type(mem.get('tick')) is not int
                or not 0 <= info['observed_tick'] <= mem['tick'] or not _repair_hp_ready(info)):
            continue
        if any(s.get('general') == name and s.get('status') in ('en_route', 'launched_unconfirmed')
               and not _castle_status_after_sortie(info, s, mem)
               for s in _sorties(mem).values()):
            continue
        from ..os_layer.world import VENUS_NAME
        # Issue #2834: broken Venus must go to repair even when sole defender/last castle
        # Owner instruction (2026-10-11) in issue #2834 prioritizes broken Venus.
        # See https://github.com/azumag/docich/issues/2834
        if name == VENUS_NAME:
            targets.append(name)
            continue
        if len(owned) == 1 and not any(
                name in (_world(mem).get('garrison') or {}).get(c, [])
                and len((_world(mem).get('garrison') or {}).get(c, [])) > 1 for c in owned):
            continue  # keep the last castle's sole defender; dispatch rechecks it too
        targets.append(name)
    return sorted(targets)


def _reserve_general_repair(mem, shop, gold):
    targets = _general_repair_targets(mem)
    reserve = 50 if targets else 0  # one affordable next trip, not a fee for every unread general
    changed = (shop.get('general_repair_reserve', 0) != reserve
               or shop.get('general_repair_targets', []) != targets)
    shop.update(general_repair_reserve=reserve, general_repair_targets=targets)
    # A low army's refill already keeps the repair money (_soldier_spendable).
    if reserve and not shop.get('soldiers_done') and type(gold) is int and not low_army_first(shop):
        cards = [] if shop.get('merchant_done') else shop.get('items') or []
        if all(n in KNOWN_PRICES for n, _ in cards):
            card_cost = sum(KNOWN_PRICES[n] * qty for n, qty in cards)
            held = _month_held_reserve(shop)
            if type(held) is int:
                shop['soldiers'] = min(shop.get('soldiers', 0), max(0, gold - card_cost
                    - held - shop.get('recruit_reserve', 0)))
                shop['soldiers_done'] = shop['soldiers'] == 0
    if changed:
        _record(mem, 'general_repair_funds_reserved', month=shop.get('key'),
                observed_metric={'generals': targets, 'reserve': reserve, 'gold': gold,
                                 'soldiers': shop.get('soldiers')},
                reason='在城・卵破損を確認した将軍の次の家修復費を募集・兵士・築城より先に確保する')


def _hero_repair_defer_reason(mem):
    """Keep an observed deferral until repair readiness is positively rechecked.

    The latch is a spending policy, not a claim that old HP is still current.
    Monthly roster-only reads do not invalidate it. A different run/chapter
    does, and an active purchase/trip always retains ownership of its cash.
    """
    import re
    from ..os_layer.roster import run_identity
    def valid_month(value):
        return isinstance(value, str) and re.fullmatch(r'[1-9][0-9]*-(?:[1-9]|1[0-2])', value) is not None
    identity = run_identity(mem.get('_run_identity'))
    chapter = mem.get('chapter')
    key = 'hero_repair_deferral'
    deferred = mem.get(key)
    if (identity is None or type(chapter) is not int
            or not isinstance(deferred, dict)
            or run_identity(deferred.get('run_identity')) != identity
            or type(deferred.get('chapter')) is not int or deferred.get('chapter') != chapter
            or deferred.get('reason') not in ('wounded', 'moving')
            or type(deferred.get('observed_tick')) is not int
            or type(mem.get('tick')) is not int
            or not 0 <= deferred['observed_tick'] <= mem['tick']
            or not valid_month(deferred.get('month'))):
        mem.pop(key, None)
        deferred = None
    info = (mem.get('house_eggs') or {}).get(NAME)
    now = mem.get('tick')
    if (identity is not None and type(chapter) is int and isinstance(info, dict)
            and run_identity(info.get('observed_run_identity')) == identity
            and info.get('general') == NAME
            and type(info.get('observed_chapter')) is int and info.get('observed_chapter') == chapter
            and valid_month(mem.get('month')) and info.get('month') == mem.get('month')
            and type(info.get('observed_tick')) is int and type(now) is int
            and 0 <= info['observed_tick'] <= now
            and now - info['observed_tick'] <= 400):
        hp, maximum = info.get('hp'), info.get('max_hp')
        known_hp = (type(hp) is int and type(maximum) is int
                    and maximum > 0 and 0 <= hp <= maximum)
        moving = (info.get('location_observed') is True
                  and info.get('location') == 'field'
                  and info.get('camp_observed') is not True)
        ready = (known_hp and hp == maximum
                 and info.get('location_observed') is True
                 and (info.get('location') == 'castle'
                      or info.get('camp_observed') is True))
        if info.get('broken') is False or (info.get('broken') is True and ready):
            mem.pop(key, None)
            deferred = None
        elif info.get('broken') is True and ((known_hp and hp < maximum) or moving):
            deferred = {'run_identity': dict(identity), 'chapter': chapter,
                        'reason': 'wounded' if known_hp and hp < maximum else 'moving',
                        'observed_tick': info['observed_tick'], 'month': info['month']}
            mem[key] = deferred
    state = _flow(mem).get('house') or {}
    if (_flow(mem).get('month_sub') or (state.get('general') == NAME and (
            state.get('phase') not in (None, HousePhase.CLOSE)
            or any(state.get(k) for k in ('purchase', 'purchased', 'returning', 'departure_pending'))))):
        return None
    return deferred['reason'] if deferred is not None else None


def _hero_repair_floor(mem):
    return 50 if _hero_egg_broken(mem) and _hero_repair_defer_reason(mem) is None else 0


def _reserve_hero_repair(mem, shop, gold):
    reason = _hero_repair_defer_reason(mem)
    if reason is not None:
        released = shop.get('hero_repair_reserve', 0)
        if type(released) is not int or released < 0:
            return  # malformed reservation is not spendable cash
        previous = shop.get('hero_repair_deferred')
        shop.update(hero_repair_reserve=0, hero_repair_deferred=reason)
        if released or previous != reason:
            _record(mem, 'hero_repair_funds_released', month=shop.get('key'),
                    observed_metric={'released': released, 'building_floor_released': max(50, released),
                                     'gold': gold, 'condition': reason,
                                     'observed_tick': mem['hero_repair_deferral']['observed_tick'],
                                     'observation_month': mem['hero_repair_deferral']['month']},
                    reason='同一ラン・章で確認した修理不能による解放を、次の修理可能確認まで維持する')
        return
    shop.pop('hero_repair_deferred', None)
    if not _hero_egg_broken(mem) or shop.get('hero_repair_reserve'):
        return
    shop['hero_repair_reserve'] = 50  # cheapest measured house gift; no wage hold
    items = [] if shop.get('merchant_done') else shop.get('items') or []
    card_cost = (sum(KNOWN_PRICES[n] * qty for n, qty in items)
                 if all(n in KNOWN_PRICES for n, _ in items) else None)
    held = _month_held_reserve(shop)
    if (not shop.get('soldiers_done') and type(gold) is int and card_cost is not None
            and type(held) is int and not low_army_first(shop)):
        shop['soldiers'] = min(shop.get('soldiers', 0), max(0, gold - card_cost
                               - held
                               - shop.get('recruit_reserve', 0)))
        shop['soldiers_done'] = shop['soldiers'] == 0
    _record(mem, 'hero_repair_funds_reserved', month=shop.get('key'),
            observed_metric={'gold': gold, 'reserve': 50, 'soldiers': shop.get('soldiers')},
            reason='主人公の壊れた卵の家修復費を募集・兵士・築城へ使い切らず温存する')


def _prioritise_recruit(mem, shop, gold):
    """Once per month, reserve a recruitment fee before optional soldiers.

    Includes existing cached shops on hotload. Original card purchases and
    the existing egg reserves are kept; unconfirmed deaths are not used.
    """
    # Hot-loaded fixes must also revive a cash hold recorded by the old
    # partial-roster gate earlier in the *same* month. Only revive when the
    # current shortage and real held-budget checks now both approve it.
    if (shop.get('recruit') == 'deferred_cash'
            and type(gold) is int and gold >= RECRUIT_BATCH_GOLD
            and _recruit_shortage(mem) is not None
            and _recruit_spare_after_necessities(mem, shop, gold)[0] is True):
        shop['recruit'] = 'pending'
        shop.pop('recruit_measured_budget', None)
        _record(mem, 'recruit_cash_rechecked', month=shop.get('key'),
                reason='同じ月の募集保留を実際の残金・兵士・修理予約で再判定して再開する')
    # The army pass can finish inside the same monthly visit. An older
    # deferred_army must no longer cancel recruitment once the soldiers are
    # enough (g1190 2026-11-18 65-7: the fallback refilled to SOLDIER_ENOUGH
    # and the recruit stayed deferred_army until the month ended, so the
    # collapsed roster never regrew).
    if (shop.get('recruit') == 'deferred_army'
            and _recruit_shortage(mem) is not None
            and ((type(mem.get('soldiers_seen')) is int
                  and mem['soldiers_seen'] >= SOLDIER_ENOUGH)
                 or shop.get('soldiers_done') is True)):
        shop['recruit'] = 'pending'
        shop.pop('recruit_measured_budget', None)
        _record(mem, 'recruit_army_rechecked', month=shop.get('key'),
                observed_metric={'soldiers': mem.get('soldiers_seen'),
                                 'enough': SOLDIER_ENOUGH},
                reason='兵士補充が完了したため、同じ月の募集保留を再計画する')
    # Recovery may finish later in this *same* monthly visit. An older
    # deferred_egg must no longer cancel recruitment after a verified
    # recovery/no-recovery result; the normal cash/shortage gates still apply.
    if (shop.get('recruit') == 'deferred_egg'
            and shop.get('egg') in ('done', 'not_needed')
            and _recruit_shortage(mem) is not None):
        shop['recruit'] = 'pending'
        shop.pop('recruit_measured_budget', None)
        _record(mem, 'recruit_egg_rechecked', month=shop.get('key'),
                reason='同月の卵回復完了を確認したため募集を再計画する')
    if (egg_deferred_for_soldiers(shop)
            or shop.get('recruit') in ('deferred_egg', 'deferred_cash', 'deferred_army')
            or _stop_unneeded_recruit(mem, shop)):
        return
    if 'soldiers_before_recruit' not in shop:
        shop['soldiers_before_recruit'] = (None if shop.get('recruit_budget_version') == 2
                                           else shop.get('soldiers'))
        shop['soldiers_before_recruit_done'] = (None if shop.get('recruit_budget_version') == 2
                                               else shop.get('soldiers_done') is True)
    if shop.get('recruit_budget_version') == 2 and shop.get('recruit') == 'check':
        return
    shortage = _recruit_shortage(mem)
    if not shortage or _stop_uneconomic_recruit(mem, shop):
        return
    shop['recruit_budget_version'] = 2
    shop['recruit_priority'] = True
    need = shortage['target'] - shortage['count_lower_bound']
    from ..os_layer.roster import MAX_GENERALS
    if shortage['target'] >= MAX_GENERALS:
        # Owner 2026-11-06: fill the roster only while the measured payroll
        # still leaves room under the income; a partial roster's lower bound
        # must not over-hire past that budget.
        hires = _recruit_wage_hires(mem)
        if hires <= 0:
            return
        need = min(need, hires)
    if ('recruit_batch' not in shop and need > 1 and type(gold) is int
            and gold >= RECRUIT_BATCH_GOLD and shop.get('recruit') not in ('opened', 'done', 'unverified')):
        shop['recruit_batch'] = {'left': need, 'initial': need, 'done': 0, 'gold_start': gold}
        _record(mem, 'recruit_batch_planned', month=shop.get('key'),
                observed_metric={**shortage, 'gold': gold, 'need': need},
                reason='資金に余裕(1000G以上)があり将軍が不足しているため、不足人数分をこの月の訪問で続けて募集する')
    if shop.get('recruit') not in ('opened', 'done', 'unverified'):
        shop['recruit'] = 'check'
    items = shop.get('items') or []
    card_cost = (sum(KNOWN_PRICES[n] * qty for n, qty in items)
                 if all(n in KNOWN_PRICES for n, _ in items) else None)
    # Only subtract pending card purchases. A cached post-merchant menu
    # already shows the remaining balance.
    if shop.get('merchant_done'):
        card_cost = 0
    held = _month_held_reserve(shop)
    available = (max(0, gold - card_cost - held)
                 if type(gold) is int and card_cost is not None and type(held) is int else 0)
    budget = 0 if shop.get('recruit') == 'done' else min(RECRUIT_COST * _recruit_units(shop), available)
    shop['recruit_reserve'] = budget
    if not shop.get('soldiers_done'):
        if card_cost is not None:
            shop['soldiers'] = min(shop.get('soldiers', 0), max(0, available - budget))
        if shop['soldiers'] == 0:
            shop['soldiers_done'] = True
    _record(mem, 'recruit_priority_plan', month=shop.get('key'),
            observed_metric={**shortage, 'gold': gold, 'reserved': budget,
                             'soldiers': shop.get('soldiers')},
            reason='確認できる将軍が不足しているため募集費を兵士補充より先に確保する。総人数や死亡は未確定')


def month_chart_step(mem) -> str:
    """Chart step label of a month plan: the current chapter's, not chapter 1's.

    Chapter 2 runs recorded their month plans as ``1-month`` (g745), which
    attributed them to chapter 1 in the decision log and chart review.
    """
    chapter = mem.get('chapter')
    return f'{chapter}-month' if type(chapter) is int and chapter > 0 else 'month'


def _mechanical_march(mem) -> bool:
    """Chapter 9's castle-scoped march still owns the next road castle."""
    chapter = mem.get('chapter')
    try:
        castles = set(chart.castles(chapter))
        owned = _owned(mem) & castles
        return bool(chart.guard_free(chapter) and chart.corridor(chapter)
                    and chart.corridor_next(chapter, owned) is not None)
    except (AttributeError, TypeError):
        return False


def _plan_extras(mem, shop, reserve, recruit):
    shop['reserve'] = reserve
    egg_cost = _egg_measured_cost(mem)
    shop['egg'] = 'pending' if reserve else ('check' if _egg_recovery_targets(mem) else None)
    shop['egg_cost'] = egg_cost
    shop['egg_priority'] = bool(_egg_recovery_targets(mem))
    shop['recruit'] = 'check' if recruit else None
    # Owner correction 2026-11-15: chapter 9's march must still build castles.
    # The 2026-11-11 skip saved month time, but the front castles then fell to
    # counterattacks and retaking them cost more. The broken hero's house fund
    # still wins (the owner's 2026-10-11 rule): no optional building until it
    # is paid.
    if _mechanical_march(mem):
        broken_hero = bool(_hero_egg_broken(mem)) and _hero_repair_defer_reason(mem) is None
        if broken_hero:
            if shop.get('chikujou') != 'skipped':
                _record(mem, 'month_chikujou_skipped', chart_step=month_chart_step(mem),
                        month=shop.get('key'),
                        reason='第9話でも壊れた家の修理費を優先し、築城は見送る')
            shop['chikujou'] = 'skipped'
            # Leave the eval marker too, so the month audit recognises the
            # skipped row as an explained hold instead of filing a reason-less
            # chikujou_available_at_end (docich#5163).
            shop['chikujou_last_eval'] = {'month': shop.get('key'),
                                          'gold': shop.get('gold_start'),
                                          'reserve': shop.get('reserve'),
                                          'affordable': False,
                                          'reason': 'hero_repair'}
        else:
            shop['chikujou'] = 'check'
    else:
        shop['chikujou'] = 'check'
    _reserve_hero_repair(mem, shop, shop.get('gold_start'))
    _reserve_general_repair(mem, shop, shop.get('gold_start'))
    # A short base boss card is bought before the hiring fee and soldiers are sized.
    from .boss_cards import plan_boss_card_rebuy
    plan_boss_card_rebuy(mem, shop)
    _prioritise_recruit(mem, shop, shop.get('gold_start'))
    _limit_soldier_refill(mem, shop, {'year': int(shop['key'].split('-')[0]),
        'month': int(shop['key'].split('-')[1]), 'gold': shop.get('gold_start')})
    if reserve or recruit:
        _record(mem, 'month_extras_plan', chart_step=month_chart_step(mem), month=shop['key'],
                strategy_variant=shop.get('variant', 'chart'),
                observed_metric={'egg_uses': dict(mem.get('egg_uses') or {})},
                plan={'egg_recover': bool(reserve), 'egg_recover_budget': reserve,
                      'egg_recover_estimate': egg_cost,
                      'egg_recover_targets': _egg_recovery_targets(mem),
                      'recruit_if_left': RECRUIT_COST if recruit else None,
                      'recruit_before_soldiers': bool(shop.get('recruit_priority')),
                      'recruit_reserve': shop.get('recruit_reserve', 0)},
                reason=('将軍不足時は募集費を兵士より先に確保し、卵回復・修理の予約も維持する'
                        if shop.get('recruit_priority') else
                        '使用回数が減った卵の全回復費を兵士より先に確保し、必要な兵士の補充の後に余りがあれば将軍を募集'))


def _adjusted_plan(mem, header, key):
    """Month purchases from an adopted adjusted chart (#1085 L2).

    Cards reuse the merchant flow (unlisted/unaffordable items are skipped
    and recorded there). An adjusted chart may buy cards whose price was never
    measured, so the soldier count here is only a provisional estimate: after
    the merchant, ``month_step`` recomputes it from the gold read on screen
    (``_recalc_soldiers``) before opening the refill. General recruitment has
    no measured menu yet, so it is recorded as a deviation and not attempted.
    """
    spec = (_plan_region(mem).get('chart_plan') or {}).get('purchases')
    if not spec or key != f'{spec["month"][0]}-{spec["month"][1]}':
        return None
    gold = header['gold']
    items = [list(i) for i in spec['cards']]
    target = min(spec['soldiers'], 99)
    unpriced = sorted({name for name, _ in items if name not in KNOWN_PRICES})
    reserve, recruit = _extras_reserve(mem, header)
    left = gold - sum(KNOWN_PRICES.get(name, 0) * qty for name, qty in items) - reserve
    soldiers = max(0, min(target, left))
    shop = mem['shop'] = {'key': key, 'items': items, 'soldiers': soldiers, 'merchant_done': False,
                          'variant': 'chart_adjusted', 'soldiers_done': target == 0,
                          'soldiers_target': target, 'soldiers_from_gold': True,
                          'gold_start': gold}
    _plan_extras(mem, shop, reserve, recruit)
    _record(mem, 'month_plan', chart_step='adjusted-month', strategy_variant='chart_adjusted',
            month=key, gold=gold,
            plan={'cards': items, 'soldiers_provisional': soldiers, 'unpriced_cards': unpriced},
            deviation_reason=('recruit_owner_rule' if spec.get('generals') else None),
            expected_metric={'adjusted_cards': [list(i) for i in spec['cards']],
                             'adjusted_soldiers': spec['soldiers'],
                             'adjusted_generals': spec.get('generals', 0)},
            reason=spec.get('note') or '調整チャートの月次購入')
    return shop


def _charted_purchase_ahead(mem, header):
    """True while a charted month purchase still lies ahead.

    Kept for the callers that only need the boolean (the recruit reservation
    and the no-purchase-month plan). The spare-cash planners use
    ``_charted_purchase_reserve`` instead: a future month reserves its
    ``chart_gold``, it does not stop every optional purchase by itself.
    """
    if not header:
        return False
    here = (header['year'], header['month'])
    planned = [tuple(p.get('month') or ()) for p in chart.purchases(mem.get('chapter') or 0)]
    adjusted = ((_plan_region(mem).get('chart_plan') or {}).get('purchases') or {}).get('month')
    if adjusted:
        planned.append(tuple(adjusted))
    return any(plan > here for plan in planned)


def _adjusted_purchase_cost(spec):
    """Gold an adopted adjusted purchase month needs, or None when unpriced.

    ``_adjusted_plan`` spends the charted cards first and then at most
    ``min(soldiers, 99)`` at 1G each. A kind without a known price (event or
    treasure only) cannot be reserved safely: the caller must keep the old
    stop for that month.
    """
    cards = spec.get('cards')
    if cards is None:
        cards = ()
    soldiers = spec.get('soldiers', 0)
    if (not isinstance(cards, (list, tuple))
            or type(soldiers) is not int or soldiers < 0):
        return None
    total = 0
    for row in cards:
        if (not isinstance(row, (list, tuple)) or len(row) != 2
                or not isinstance(row[0], str) or row[0] not in KNOWN_PRICES
                or type(row[1]) is not int or row[1] < 0):
            return None
        total += KNOWN_PRICES[row[0]] * row[1]
    return total + min(soldiers, 99)


def _charted_purchase_reserve(mem, header):
    """Gold to keep for this chapter's remaining charted purchase months.

    Owner 2026-11-29: a future chart month reserves the ``chart_gold`` it will
    need (or the adjusted plan's card cost + soldiers); only the surplus above
    that reserve may buy optional strong cards. A month with ``cards: ()``
    (soldier refill only) therefore no longer freezes every spare-cash buy.

    Returns ``0`` when nothing future remains. Returns ``None`` when the month,
    a plan, or its amount cannot be read/derived: callers keep the old safe
    stop instead of spending a budget they cannot prove.
    """
    if not isinstance(header, dict):
        return None
    year, month = header.get('year'), header.get('month')
    if type(year) is not int or type(month) is not int:
        return None
    here = (year, month)
    chapter = mem.get('chapter') or 0
    try:
        plans = chart.purchases(chapter)
    except (AttributeError, TypeError):
        return None
    if not isinstance(plans, (list, tuple)):
        return None
    reserved = {}
    for plan in plans:
        if not isinstance(plan, dict):
            return None
        when = plan.get('month')
        if (not isinstance(when, (list, tuple)) or len(when) != 2
                or any(type(part) is not int for part in when)):
            return None
        when = tuple(when)
        if when <= here:
            continue
        cost = plan.get('chart_gold')
        if type(cost) is not int or cost < 0:
            return None
        reserved[when] = cost
    adjusted = (_plan_region(mem).get('chart_plan') or {}).get('purchases')
    if adjusted is not None:
        if not isinstance(adjusted, dict):
            return None
        when = adjusted.get('month')
        if (not isinstance(when, (list, tuple)) or len(when) != 2
                or any(type(part) is not int for part in when)):
            return None
        when = tuple(when)
        if when > here:
            cost = _adjusted_purchase_cost(adjusted)
            if cost is None:
                return None
            # The adopted plan supersedes the base chart for that month.
            reserved[when] = cost
    return sum(reserved.values())


def _charted_current_purchase_cost(mem, header):
    """Gold this month's own charted purchase still needs (docich#5891).

    A boss-card rebuy row is written before the month's charted cards, so it
    competes with them for the same purse. Reserving only future months let a
    rebuy spend money the current chart row was going to need (Devin's review
    of #5888: 2,641G with a 2,545G future reserve still paid 48G of rebuy).

    Returns 0 when this month has no charted purchase, and None when the month
    or its amount cannot be read (the caller keeps its safe stop).
    """
    if not isinstance(header, dict):
        return None
    year, month = header.get('year'), header.get('month')
    if type(year) is not int or type(month) is not int:
        return None
    here = (year, month)
    chapter = mem.get('chapter') or 0
    try:
        plans = chart.purchases(chapter)
    except (AttributeError, TypeError):
        return None
    if not isinstance(plans, (list, tuple)):
        return None
    cost = 0
    for plan in plans:
        if not isinstance(plan, dict):
            return None
        when = plan.get('month')
        if (not isinstance(when, (list, tuple)) or len(when) != 2
                or any(type(part) is not int for part in when)):
            return None
        if tuple(when) != here:
            continue
        gold = plan.get('chart_gold')
        if type(gold) is not int or gold < 0:
            return None
        cost = max(cost, gold)
    adjusted = (_plan_region(mem).get('chart_plan') or {}).get('purchases')
    if isinstance(adjusted, dict):
        when = adjusted.get('month')
        if (isinstance(when, (list, tuple)) and len(when) == 2
                and all(type(part) is int for part in when) and tuple(when) == here):
            adopted = _adjusted_purchase_cost(adjusted)
            # An adapted row without a known price cannot be reserved here; the
            # charted chart_gold (if any) is still held.
            if adopted is not None:
                cost = max(cost, adopted)
    return cost


def _plan(mem, header):
    from .bargains import plan_bargains
    shop = plan_bargains(mem, _base_month_plan(mem, header), header)
    if isinstance(shop, dict) and 'merchant_spendable_start' not in shop:
        # The first plan-time budget is the month-end evidence for the
        # no-card-purchase alarm. Later frames may already include soldiers,
        # recruitment or recovery payments and must not replace it.
        spendable = _merchant_alarm_spendable(mem, shop, header)
        if type(spendable) is int and spendable >= 0:
            shop['merchant_spendable_start'] = spendable
        chart_spendable = _merchant_spendable(mem, shop, header)
        if type(chart_spendable) is int and chart_spendable >= 0:
            # Chart/adjusted purchases are allowed to use this raw balance at
            # payment time; keep it separately from the reserve-net extras budget.
            shop['merchant_chart_spendable_start'] = chart_spendable
    return shop


def _base_month_plan(mem, header):
    key = _month_key(header)
    shop = mem.get('shop')
    if shop and shop.get('key') == key:
        _reserve_hero_repair(mem, shop, (header or {}).get('gold'))
        _reserve_general_repair(mem, shop, (header or {}).get('gold'))
        _limit_soldier_refill(mem, shop, header)
        return shop
    adjusted = _adjusted_plan(mem, header, key) if header else None
    if adjusted:
        return adjusted
    spec = None
    if header:
        spec = chart.purchase_for(mem.get('chapter') or 0, header['year'], header['month'])
    ahead = _charted_purchase_ahead(mem, header)
    if not spec:
        if ahead:
            if _soldier_count_current(mem, header) and mem['soldiers_seen'] <= LOW_ARMY:
                return _soldier_refill_plan(mem, header, key)
            gold = header.get('gold')
            if type(gold) is not int or gold < 0:
                return None          # an unreadable wallet cannot size a plan
            # Owner 2026-11-29: a future chart reserves its chart_gold; it no
            # longer makes the month buy nothing. The month still refuses
            # soldiers, recruits and building, but the surplus above the
            # reserve may buy strong cards (``plan_bargains``), read the
            # inventory and rebuy a measured short boss card.
            reserve, _ = _extras_reserve(mem, header)
            shop = mem['shop'] = {'key': key, 'items': [], 'soldiers': 0,
                'merchant_done': False, 'soldiers_done': True,
                'gold_start': gold, 'variant': 'charted_reserve_spare',
                'reserve': reserve,
                'egg': 'pending' if reserve else None,
                'egg_priority': bool(_egg_recovery_targets(mem)),
                'egg_cost': _egg_measured_cost(mem)}
            _reserve_hero_repair(mem, shop, gold)
            _reserve_general_repair(mem, shop, gold)
            # Recruitment stays a necessity ahead of optional cards; with no
            # measured shortage this returns without reserving anything.
            _prioritise_recruit(mem, shop, gold)
            from .boss_cards import plan_boss_card_rebuy
            plan_boss_card_rebuy(mem, shop)
            _record(mem, 'month_plan', chart_step=month_chart_step(mem), month=key,
                    gold=gold, strategy_variant='charted_reserve_spare',
                    plan={'cards': [], 'reserved': reserve},
                    reason='将来のチャート購入額を確保したうえで、余剰資金の切り札購入と在庫観測だけを行う')
            return shop
        return _soldier_refill_plan(mem, header, key)
    gold = header['gold']
    if gold >= spec['chart_gold']:
        items = [list(i) for i in spec['cards']]
        variant, deviation = 'chart', None
        # Unpriced cards would overstate the gold left for soldiers.
        leftover = (gold - sum(KNOWN_PRICES[name] * qty for name, qty in items)
                    if all(name in KNOWN_PRICES for name, _ in items) else None)
    else:
        items, left = [], gold
        for name, qty in spec['priority']:
            if name not in KNOWN_PRICES:
                break
            n = min(qty, left // KNOWN_PRICES[name])
            if n:
                items.append([name, n])
                left -= n * KNOWN_PRICES[name]
        leftover = left
        variant = 'budget_boss_kit_first'
        deviation = f"所持金{gold}Gがチャート想定{spec['chart_gold']}G未満"
    # With a later charted purchase ahead, its budget wins: the chart's own
    # soldier count is the ceiling. Otherwise the gold left goes to soldiers.
    limit = spec['soldiers'] if ahead else SOLDIER_CAP
    reserve, recruit = _extras_reserve(mem, header)
    if leftover is None:
        reserve = 0          # unpriced cards: no measured room for the egg
    soldiers = (spec['soldiers'] if leftover is None
                else max(0, min(limit, leftover - reserve)))
    shop = mem['shop'] = {'key': key, 'items': items, 'soldiers': soldiers, 'merchant_done': False,
                          'variant': variant,
                          'soldiers_done': soldiers == 0, 'gold_start': gold}
    _plan_extras(mem, shop, reserve, recruit)
    _record(mem, 'month_plan', chart_step=month_chart_step(mem), strategy_variant=variant, month=key, gold=gold,
            plan={'cards': items, 'soldiers': shop['soldiers']}, deviation_reason=deviation,
            expected_metric={'chart_cards': [list(i) for i in spec['cards']],
                             'chart_soldiers': spec['soldiers'], 'chart_gold': spec['chart_gold']},
            reason=spec['note'])
    return shop


def _soldier_refill_plan(mem, header, key):
    """Months the chart has no purchase for: spend the gold left on soldiers.

    The owner policy (2026-10-12) aims at fifty, or about a hundred
    with surplus after recovery and other necessities.
    """
    if not header:
        return None
    gold = header['gold']
    reserve, recruit = _extras_reserve(mem, header)
    soldiers = min(SOLDIER_CAP, max(0, gold - reserve))
    shop = mem['shop'] = {'key': key, 'items': [], 'soldiers': soldiers, 'merchant_done': False,
                          'variant': 'soldier_refill_only', 'soldiers_done': soldiers == 0,
                          'gold_start': gold}
    if not _soldier_count_current(mem, header):
        # The zero/small plan was sized without this month's real count: after
        # the free measurement lands it may be replanned once. A plan made
        # with the count already known is deliberate and must not be second-
        # guessed (docich#6270 review: fully stocked merchant month).
        shop['soldier_replan_after_measurement'] = True
    _plan_extras(mem, shop, reserve, recruit)
    _record(mem, 'month_plan', chart_step=month_chart_step(mem), strategy_variant='soldier_refill_only',
            month=key, gold=gold,
            plan={'cards': [list(row) for row in shop['items']], 'soldiers': shop['soldiers']},
            deviation_reason='chart_month_uncovered',
            expected_metric={'soldier_cap': SOLDIER_CAP},
            reason='チャートに当月の購入計画がないため残金で兵士を補充')
    return shop


def _egg_estimate(shop):
    """What the month menu may gate on: measured eggs, never a recheck guess.

    Zero is a real estimate (only unread recheck names remain) and must not
    fall back to a fee the game has not asked for; the quote screen carries its
    own actual-cost and repair checks, so an optimistic estimate cannot authorize an unaffordable payment.
    """
    return shop['egg_cost'] if type(shop.get('egg_cost')) is int else EGG_RECOVER_COST


CHIKUJOU_SPARE = 1             # gold beyond the necessities before a castle's quote is read


def _chikujou_affordable(gold, reserve):
    """Any gold above the necessities may buy a level; the quote decides.

    Owner (2026-10-11): アルマムーン alone was upgraded. A level costs
    20 - the defending general's 内政 (gcgx info.html), at most 20G, but a
    castle was only opened with 40G spare beyond the reserve, so the home
    upgrade used up the margin of every other holding. The reserve already
    holds the wage, egg, hero repair, recruit, soldier and card money, and
    the real NGかかりますが quote is still checked against it before うむッ.
    """
    return type(gold) is int and reserve is not None and gold >= reserve + CHIKUJOU_SPARE


def _no_empty_egg_to_recover(mem):
    """Every egg awaiting recovery was read with uses left (none at 0, none unread)."""
    uses = mem.get('egg_uses') or {}
    targets = _egg_recovery_targets(mem)
    return bool(targets) and all(type(uses.get(name)) is int and uses[name] >= 1 for name in targets)


def _severe_recruit_shortage(mem):
    """At most half the roster target remains on the measured (lower) count."""
    shortage = _recruit_shortage(mem)
    if not isinstance(shortage, dict):
        return False
    count, target = shortage.get('count_lower_bound'), shortage.get('target')
    return (type(count) is int and type(target) is int and target > 0
            and count * 2 <= target)


def _recruit_egg_ready(mem, shop):
    """The menu and each unpaid dialogue share the same recovery permission.

    A collapsed army outranks the egg question: the priority flag is set by
    ``_prioritise_recruit``, which returns early while a month is already
    deferred_egg, so after mass casualties the roster never regrew (g1190
    2026-11-18 64-10: three generals, 9999G, recruit deferred_egg every
    month). A measured count at or below half the target releases that gate.
    """
    if shop.get('egg') in ('done', 'not_needed'):
        return True
    return (shop.get('egg') == 'skipped'
            and (bool(shop.get('recruit_priority')) or _severe_recruit_shortage(mem))
            and _no_empty_egg_to_recover(mem)
            and not set(_egg_recovery_targets(mem)).intersection(mem.get('egg_recheck') or []))


def _chikujou_reserve(mem, shop):
    """Only money left after unfinished necessities may fund optional building."""
    hero_reserve = shop.get('hero_repair_reserve', 0)
    if type(hero_reserve) is not int or hero_reserve < 0:
        return None  # unknown repair cash cannot become optional spending
    def amount(value):
        return value if type(value) is int and value > 0 else 0

    # Optional building yields to the worst case while this month's recovery
    # is unresolved: the estimate is a lower bound (measured counts only),
    # while an unread recheck name may still turn into a real quote.
    # Owner (2026-10-11): 145G on hand and no castle was built. A recovery
    # already skipped as unaffordable this month spends nothing more now, so
    # it keeps only the hero's egg (g604: an eggless hero in a defense is game
    # over), not 50G per general that had summoned once against a level
    # costing at most 20G.
    status = shop.get('egg')
    if status in ('done', 'not_needed'):
        egg = 0
    elif status == 'skipped':
        # The hero awaiting a re-read after a summon (egg_recheck / dirty
        # roster egg, old count 4 or none) is not proof his egg is full.
        egg = EGG_RECOVER_COST if NAME in _egg_recovery_targets(mem) else 0
    else:
        egg = max(amount(shop.get('reserve')), amount(shop.get('egg_cost')),
                  EGG_RECOVER_COST * len(_egg_recovery_targets(mem)))
    repair = ((0 if _hero_repair_defer_reason(mem) is not None else
               max(amount(shop.get('hero_repair_reserve')), _hero_repair_floor(mem)))
              + (50 if _general_repair_targets(mem) else 0))
    soldiers = 0 if shop.get('soldiers_done') else amount(shop.get('soldiers'))
    # A recruit stopped as unneeded/unaffordable no longer holds its fee; a
    # general shortage (recruit_priority) still saves it for the next month.
    recruit = (amount(shop.get('recruit_reserve'))
               if shop.get('recruit') != 'done' and (
                   shop.get('recruit') in ('pending', 'check', 'opened')
                   or shop.get('recruit_priority')) else 0)
    if shop.get('recruit_priority') and shop.get('recruit') not in ('done', 'opened', 'unverified'):
        # g684 2-9: deferral zeroed recruit_reserve, so building spent the
        # fee every month while generals stayed short (7 of 13).
        recruit = max(recruit, RECRUIT_COST)
    cards = [] if shop.get('merchant_done') else shop.get('items') or []
    if any(name not in KNOWN_PRICES for name, _ in cards):
        return None  # an unpriced required purchase is not spare money
    return (max(WAGE_RESERVE, _egg_recovery_wage_floor(mem)) + egg + repair + recruit + soldiers
            + sum(KNOWN_PRICES[name] * quantity for name, quantity in cards))


def _chikujou_candidates(mem):
    """Home, staffed holdings, then unmeasured holdings; never an enemy/empty castle."""
    chapter = mem.get('chapter') or 1
    home = chart.home_castle(chapter)
    owned = _owned(mem)
    if mem.get('home_lost'):
        owned.discard(home)  # also protect a hotloaded stale captured-home record
    garrison = _world(mem).get('garrison') or {}
    names = [c for c in chart.CASTLE_NAMES.get(chapter, ())
             if c in owned and not (c in garrison and garrison[c] == [])]
    names.sort(key=lambda c: (c != home, not bool(garrison.get(c))))
    return [STATUS_NAMES.get(c, c) for c in names]


def _recruit_fee_observed(sub):
    before, receipt = sub.get('gold_before'), sub.get('recruit_paid_gold')
    return (sub.get('kind') == 'recruit' and type(before) is int and type(receipt) is int
            and before - receipt == RECRUIT_COST)


def _hero_egg_wage_floor(mem):
    """Wage floor for the hero's own egg: this month's measured payroll.

    The value remains a payroll observation, never a spending permission
    (Issue #2367 uses ``WAGE_SPEND_HOLD`` at the gates). g604 3-11 had 68G and
    a measured payroll of 16G (0+4+4+5+3), so the blind floor refused the
    50G that would have kept the hero alive. Only a fresh, complete roster
    with every wage read lowers it; otherwise 30G.
    """
    from ..os_layer.roster import MAX_RECRUIT_WAGE, fresh, payroll_hold
    receipt = fresh(mem)
    wages = (receipt or {}).get('wages')
    if (not receipt or receipt.get('complete') is not True or mem.get('recruit_payroll_pending')
            or not isinstance(wages, dict) or set(wages) != set(receipt.get('names') or ())
            or any(type(v) is not int or not 0 <= v <= MAX_RECRUIT_WAGE for v in wages.values())):
        return max(WAGE_RESERVE, payroll_hold(mem))
    return sum(wages.values())


def _egg_recovery_wage_floor(mem):
    """Measured full current payroll (an observation, not a spending hold).

    The old gate reserved this entire sum before recovery. Issue #2367 removes
    that reservation; callers that spend must use ``WAGE_SPEND_HOLD``. This
    function stays as the measured-payroll reading used by analysis and by
    explicit shortfall checks.
    """
    from ..os_layer.roster import MAX_RECRUIT_WAGE, fresh, run_identity, payroll_hold
    receipt = fresh(mem)
    identity = run_identity(mem.get('_run_identity'))
    wages = (receipt or {}).get('wages')
    if (identity is None or not receipt or receipt.get('identity') != identity
            or receipt.get('complete') is not True or mem.get('recruit_payroll_pending')
            or not isinstance(wages, dict) or set(wages) != set(receipt.get('names') or ())
            or any(type(v) is not int or not 0 <= v <= MAX_RECRUIT_WAGE for v in wages.values())):
        return max(WAGE_RESERVE, payroll_hold(mem))
    return sum(wages.values())


def _merchant_spendable(mem, shop, header):
    """Cash after the same payroll and unpaid necessities used by recovery.

    A chart/adjusted/cached card plan is not authority to spend the wage or
    egg reserve. Unknown/malformed month, money or reserves cannot confirm.
    Soldier refills remain optional and are recalculated after the merchant.
    """
    if (not isinstance(header, dict)
            or any(type(header.get(k)) is not int for k in ('year', 'month', 'gold'))
            or header['year'] < 1 or not 1 <= header['month'] <= 12 or header['gold'] < 0
            or shop.get('key') != _month_key(header)
            or mem.get('month') not in (None, shop.get('key'))):
        return None
    repair = _house_repair_reserve(shop)
    egg, recruit = shop.get('reserve', 0), shop.get('recruit_reserve', 0)
    if repair is None or any(type(v) is not int or v < 0 for v in (egg, recruit)):
        return None
    if (shop.get('recruit_priority')
            and shop.get('recruit') not in ('done', 'not_needed', 'opened', 'unverified')):
        # The merchant is visited before _prioritise_recruit measures the fee.
        # Keep the whole batch's fee out of the spare-cash budget so an
        # optional card cannot spend the month's recruitment money. The live
        # 49-10 merchant had 8734G yet skipped an affordable card because the
        # boolean necessity hold treated the pending recruit as unaffordable.
        recruit = max(recruit, RECRUIT_COST * _recruit_units(shop))
    return max(0, header['gold'] - _egg_recovery_wage_floor(mem) - egg - repair - recruit)


def _merchant_alarm_spendable(mem, shop, header):
    """Month-end evidence budget after future chart purchases are held back.

    ``_merchant_spendable`` is the payment-time balance before callers apply
    their own chart holds. The no-purchase alarm must use the money that was
    actually available to this month's merchant cards, so future charted
    ``chart_gold`` is subtracted here; unreadable reserves stay fail-closed.
    """
    spendable = _merchant_spendable(mem, shop, header)
    reserve = _charted_purchase_reserve(mem, header)
    if spendable is None or reserve is None:
        return None
    return max(0, spendable - reserve)


def _goninja_budget(mem, header):
    """Readable cash and the owner's explicit floor, else None.

    Owner (2026-10-17): 所持金300G未満・読取不明は断る。
    This supersedes the old chart-purchase/reserve-based spare calculation.
    Never substitute remembered funds or borrow this floor for recruitment.
    """
    gold = (header or {}).get('gold')
    if type(gold) is not int or gold < 0:
        return None
    return {'gold': gold, 'minimum_gold': GONINJA_MIN_GOLD}
