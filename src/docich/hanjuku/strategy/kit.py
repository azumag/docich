"""戦略層: the cards a sortie carries and the charted card tactics.

Card ids, carry slots, boss kits, the strong-card supplement and the per-step
tactics list the judgment layer evaluates in battle. No screen access.
"""
from __future__ import annotations

from ... import hanjuku_chart as chart, hanjuku_reference as reference
from ...hanjuku_egg_reference import GENERAL_EGGS, enemy_egg_triggers, general_max_hp
from ...hanjuku_egg_stock import observed_uses
from ..decision_log import _record
from ..state.regions import plan as _plan_region


def _is_boss_order(order, mem) -> bool:
    chapter = mem.get('chapter') or 0
    return bool(order) and order.get('target') in (chart.boss_castle(chapter), *chart.boss_sites(chapter))


def _order_general(order, mem):
    """Best confirmed/planned actor for carry rules; unknown stays fail-closed."""
    from .orders import _sortie_general
    return _sortie_general(order, mem)


def _carry_allowed_cards(cards, order, mem):
    general = _order_general(order, mem)
    return [card for card in cards if reference.card_carry_allowed(card, general)]


# Owner (2026-09-29): 敵にエッグを使わせない. gcgx ai.html: an enemy general
# uses its egg when the battle's card IDs total 48 or more (patterns 1-3).
CARD_IDS = reference.ALL_CARD_IDS
ENEMY_EGG_CARD_ID_SUM = reference.ENEMY_EGG_CARD_ID_SUM


def _cap_card_ids(cards, *, enforce_limit=True):
    """Keep known cards in plan order, optionally under the enemy egg threshold."""
    kept, total = [], 0
    for card in cards:
        card_id = CARD_IDS.get(card)
        if card_id is None or (enforce_limit and total + card_id >= ENEMY_EGG_CARD_ID_SUM):
            continue
        kept.append(card)
        total += card_id
    return kept


def _strict_boss_cards(order, mem) -> bool:
    """The base chart's boss sortie carries exactly its charted cards; an
    adjusted/interim boss order may leave an unavailable card behind (g438
    04:03: J1 wanted ミックミー, none was owned, and card_select held for good).

    The strict kit relies on the month plan buying its cards back
    (``strategy.boss_cards``), which covers the single boss order only. A
    chapter 4 四季王 site has no such plan, so it leaves a missing card behind
    (g1075 2026-10-30 08:14-08:16: 4-B1 waited for マグネガキン/ファバード past
    the list's last row and restarted the sortie every ~30 s)."""
    return (_is_boss_order(order, mem) and order.get('target') not in chart.boss_sites(4)
            and any(o['step'] == order['step'] for o in chart.orders(mem.get('chapter') or 0)))


def strong_card_kit_cards(value):
    """The strong supplement card names held by a legacy string or current list entry."""
    if isinstance(value, str):
        name = value.strip()
        return [name] if name else []
    if isinstance(value, (list, tuple)):
        return [card.strip() for card in value if isinstance(card, str) and card.strip()]
    if isinstance(value, dict):
        card = value.get('card')
        if isinstance(card, str) and card.strip():
            return [card.strip()]
        return [name.strip() for name in value if isinstance(name, str) and name.strip()]
    return []


def _restock_empty_kit(order, mem, cards, *, rare_kit=None):
    """Refresh a pre-launch empty kit whose planned cards were out of stock.

    Adjusted/mechanical orders snapshot the inventory when the plan is adopted.
    A monthly purchase or pickup can restock those cards before the sortie menu
    opens; without this refresh the empty snapshot itself becomes the departure
    kit (#7334).  This mirrors the pinned-card half of replan._stock_cards and
    never rewrites a launched order: after launch the measured/empty kit is
    battle evidence, not a planning input.
    """
    if cards or rare_kit is not None or _is_boss_order(order, mem):
        return cards
    if order.get('purpose') == 'move' or order.get('source_probe') or order.get('roster_probe'):
        return cards
    state = (_plan_region(mem).get('orders') or {}).get(order.get('step'))
    if state in ('launched', 'launched_unconfirmed'):
        return cards
    wanted = order.get('stock_wanted_cards')
    if not isinstance(wanted, list) or not all(isinstance(c, str) for c in wanted):
        return cards
    stock = mem.get('card_stock')
    if not isinstance(stock, dict) or not stock:
        return cards
    general = _order_general(order, mem)
    held = []
    for card in wanted:
        if (type(stock.get(card)) is int and stock[card] > held.count(card)
                and reference.card_carry_allowed(card, general)):
            held.append(card)
    refreshed = held
    if not refreshed:
        ranked = sorted(((name, count) for name, count in stock.items()
                         if type(count) is int and count > 0
                         and isinstance(name, str) and name not in reference.BOSS_ONLY_CARDS
                         and name not in reference.AUTO_CARRY_EXCLUDED_CARDS
                         and reference.card_carry_allowed(name, general)),
                        key=lambda row: -row[1])
        refreshed = [name for name, _ in ranked[:2]]
    if refreshed:
        logged = mem.setdefault('cards_restocked_log', {})
        signature = (tuple(wanted), tuple(refreshed))
        if logged.get(order.get('step')) != signature:
            logged[order.get('step')] = signature
            _record(mem, 'cards_restocked', chart_step=order.get('step'),
                    observed_metric={'planned': wanted, 'cards': refreshed},
                    reason='出撃計画時は在庫0で空になった切り札が出撃前に補充されたため、発射前の携行予定へ戻す')
    return refreshed


def _deploy_cards(order, mem):
    from .execution import bound_fields
    boss = _is_boss_order(order, mem)
    bound = bound_fields(order, mem)
    if order.get('_execution_bound') is True and bound is None:
        return []
    if bound is not None:
        cards = list(bound['cards'])  # actual carried copies, never a later kit
        for card in (mem.get('kit_spent') or {}).get(order['step']) or ():
            if card in cards:
                cards.remove(card)
        return cards
    rare_kit = (mem.get('rare_card_kit') or {}).get(order['step'])
    strong = strong_card_kit_cards((mem.get('strong_card_kit') or {}).get(order['step'])) if rare_kit is None else []
    general = _order_general(order, mem)
    strong = [card for card in strong if reference.card_carry_allowed(card, general)]
    if _strict_boss_cards(order, mem) and rare_kit is None:
        cards = _carry_allowed_cards(list(order.get('cards') or ()), order, mem)
        # Only a card the measured panel proved out of stock leaves the boss
        # kit (flows.deploy._card_proven_absent); one copy per drop entry.
        for card in (mem.get('card_drop') or {}).get(order['step']) or ():
            if card in cards:
                cards.remove(card)
        return _with_strong_card(cards, strong, mem, order['step'], enforce_id_limit=not boss)
    cards = _carry_allowed_cards(
        list(rare_kit if rare_kit is not None else
             _plan_region(mem).get('card_override', {}).get(order['step'],
                                                        order.get('cards') or ())),
        order, mem)
    cards = _restock_empty_kit(order, mem, cards, rare_kit=rare_kit)
    if (not _is_boss_order(order, mem)
            and (_plan_region(mem).get('orders') or {}).get(order['step']) not in ('launched', 'launched_unconfirmed')):
        # Launched orders keep the measured kit for battle evidence; pending
        # orders must not plan a boss-only card into an ordinary sortie.
        cards = [card for card in cards if card not in reference.BOSS_ONLY_CARDS]
    # One planned copy leaves the kit per drop entry. g454 12:22: a planned
    # イッテツーン x2 had one copy already picked and the second recorded as
    # dropped; removing every copy of the card shrank the plan below what the
    # sortie actually carried and the confirmation held forever.
    for card in (mem.get('card_drop') or {}).get(order['step']) or ():
        if card in cards:
            cards.remove(card)
    # One carried copy leaves the kit per attempted use in this sortie (g452:
    # ヴィーナス spent both イッテツーン in one battle and the next battle
    # re-planned them, opened an empty きりふだ list and stalled).
    for card in (mem.get('kit_spent') or {}).get(order['step']) or ():
        if card in cards:
            cards.remove(card)
    # A card measured out of stock before this attempt began is not searched
    # for again: every chapter 4 sortie of g1075 (2026-10-29 17:40-17:50)
    # scrolled and waited 5 readings for エンジェリン at stock 0. A zero read
    # during the attempt keeps its bounded readings (flows.deploy._drop_card).
    zero = mem.get('card_zero_at_start')
    if isinstance(zero, dict) and zero.get('step') == order['step']:
        live_stock = mem.get('card_stock') if isinstance(mem.get('card_stock'), dict) else {}
        zero_cards = {c for c in (zero.get('cards') or ())
                      if int(live_stock.get(c) or 0) <= 0}
        cards = [card for card in cards if card not in zero_cards]
    capped = _cap_card_ids(cards, enforce_limit=not boss)
    if not boss and capped != cards and (mem.get('cards_capped') or {}).get(order['step']) != capped:
        mem.setdefault('cards_capped', {})[order['step']] = capped
        _record(mem, 'cards_capped', chart_step=order['step'],
                observed_metric={'planned': cards, 'carried': capped,
                                 'id_sum': sum(CARD_IDS[c] for c in capped)},
                reason='切り札IDの合計が48以上だと敵がエッグを使うため、47以下になるよう携行札を絞る')
    # 出撃時の卵落札 (#1553): 対戦相手が実測記録で判明している出撃は、卵落札を
    # 1枠に加える。追加後もID合計48未満を守る (``_with_extra_card``)。
    dropper = (mem.get('dropper_card_kit') or {}).get(order['step'])
    carried = _with_extra_card(capped, dropper, mem, order['step'], enforce_id_limit=not boss)
    if not carried:
        # owner 2026-11-24 / docich#5914 (owner 2026-12-01): 計画の札が確定
        # しない出撃でも取り消さず、在庫の安全な札（egg_drop 0）を携行枠まで
        # 携行する。追加予定の強い札の枠を残す。
        # 枠・ID合計の安全弁は _with_extra_card をそのまま通す。
        room = CARRY_SLOTS - len(strong)
        if order.get('kit_policy') == NORMAL_SORTIE_KIT_POLICY:
            # marker注文では selector の複数枚同札 (例: グルミーx2) をそのまま通す。
            # _with_extra_card は重複札を落とすため使わない。ID<48 は selector が保証する。
            carried = _cap_card_ids(
                _auto_carry_safe_cards(mem, order, limit=max(room, 0)),
                enforce_limit=not boss)
        else:
            for card in _auto_carry_safe_cards(mem, order, limit=max(room, 0)):
                carried = _with_extra_card(carried, card, mem, order['step'], enforce_id_limit=not boss)
    return _with_strong_card(carried, strong, mem, order['step'], enforce_id_limit=not boss)


def _positive_stock_entries(mem):
    """Stock rows whose count is a positive int, as ``{name: count}``."""
    stock = mem.get('card_stock')
    if not isinstance(stock, dict):
        return {}
    return {name: count for name, count in stock.items()
            if isinstance(name, str) and type(count) is int and count > 0}


def _note_autocarry_empty(mem, order, detail):
    """Record once per step why auto-carry stayed empty despite positive stock.

    docich#7351: 台帳に携行可能な札があるのに自動携行が空を返すと、月末監査は
    非携行出撃を起票するが、評価時の入力（在庫・消費・破棄・fixed・limit）は
    月末状態から復元できず、空を返した経路を静的に特定できなかった。出撃の
    たびに評価されるため 1 step 1 回に限定し、除外理由つきで decision log へ残す。
    在庫が正でないなら空は当然なので記録しない。
    """
    step = order.get('step')
    if not step:
        return
    recorded = mem.setdefault('autocarry_empty_recorded', {})
    if not isinstance(recorded, dict) or step in recorded:
        return
    # docich#7361: 月末監査は発射確認の frame 記録しか見ず、出撃時のこの診断は
    # 窓の外にこぼれる。chapter 寿命のこの帳簿に detail を残せば、監査は mem
    # から直接読んで起票へ同梱できる（v2111 では True だけで経路を残せなかった）。
    recorded[step] = detail
    _record(mem, 'cards_autocarry_empty', chart_step=step,
            observed_metric=detail,
            reason='台帳に在庫があるのに自動携行が空を返したため、評価時の入力と除外理由を記録する')


def _auto_carry_safe_cards(mem, order, limit=None):
    """The safe cards to carry when the plan names none.

    docich#5914 (owner 2026-12-01): 出撃時点で所持している札があれば適当に
    最大 ``limit`` 枚選んで出撃を続行し、無ければ札なしで出撃する。計画の札が
    確定しないことを理由に出撃を取り消さない。owner 2026-11-24 の安全条件
    （egg_drop がちょうど 0 の札だけを自動携行し、敵へ卵を渡さない）は維持しつつ、
    通常戦で使えない札は ``reference.AUTO_CARRY_EXCLUDED_CARDS`` で外す
    (docich#6369)。枚数を1枚から携行枠まで広げる。在庫・消費・破棄済みを尊重し、
    選択は名前順で決定的。chapter 9 の自城間移動は明示的に札を携行しない。
    """
    if order.get('corridor') is True and order.get('purpose') == 'move':
        return []
    if limit is None:
        limit = CARRY_SLOTS
    if order.get('kit_policy') == NORMAL_SORTIE_KIT_POLICY:
        # marker注文だけ selector (最強札+卵落とし+ID調整) を使う。非marker注文は
        # 下記の egg_drop==0 名前順の現行規則をそのまま維持する。
        step = order.get('step')
        spent = set((mem.get('kit_spent') or {}).get(step) or ())
        dropped = set((mem.get('card_drop') or {}).get(step) or ())
        fixed = ()
        if step and _plan_region(mem).get('active') == step:
            fixed = tuple(mem.get('picked') or ())
        trace = {}
        chosen = select_normal_sortie_cards(
            mem, order, limit=limit, fixed=fixed, excluded=spent | dropped,
            trace=trace)
        if chosen:
            _record(mem, 'cards_autocarried', chart_step=step,
                    observed_metric={'cards': chosen},
                    reason='計画にカードが無いが通常キット (kit_policy) で選定できる札が在庫にあるため最大3枚まで携行する')
        elif _positive_stock_entries(mem):
            detail = {
                'path': 'normal_sortie_selector',
                'stock': dict(sorted(_positive_stock_entries(mem).items())),
                'spent': sorted(spent), 'dropped': sorted(dropped),
                'fixed': list(fixed), 'limit': limit,
            }
            # docich#7366: selector の決定的入力（敵・卵否定・予約・利用可能在庫）を
            # 写し、監査時再評価との発散を起票だけで読み切れるようにする。
            detail.update({k: v for k, v in trace.items() if v is not None})
            _note_autocarry_empty(mem, order, detail)
        return chosen
    stock = mem.get('card_stock')
    if not isinstance(stock, dict):
        return []
    step = order.get('step')
    spent = set((mem.get('kit_spent') or {}).get(step) or ())
    dropped = set((mem.get('card_drop') or {}).get(step) or ())
    chosen = []
    general = _order_general(order, mem)
    skip_reasons = {}
    for name in sorted(stock):
        if len(chosen) >= limit:
            break
        if not isinstance(name, str):
            continue
        reason = None
        if name in spent:
            reason = 'spent'
        elif name in dropped:
            reason = 'dropped'
        elif name in reference.BOSS_ONLY_CARDS:
            reason = 'boss_only'
        elif name in reference.AUTO_CARRY_EXCLUDED_CARDS:
            reason = 'excluded'
        elif not reference.card_carry_allowed(name, general):
            reason = 'carry_not_allowed'
        if reason is not None:
            skip_reasons[name] = reason
            continue
        try:
            count = int(stock.get(name) or 0)
        except (TypeError, ValueError):
            continue
        if count <= 0:
            continue
        card = reference.CARDS.get(name)
        if not isinstance(card, dict) or card.get('egg_drop') != 0:
            skip_reasons[name] = 'egg_drop'
            continue
        chosen.append(name)
    if chosen:
        _record(mem, 'cards_autocarried', chart_step=step,
                observed_metric={'cards': chosen},
                reason='計画にカードが無いが通常戦で使える安全な札（egg_drop 0）が在庫にあるため最大3枚まで携行する')
    else:
        positive = _positive_stock_entries(mem)
        if positive:
            _note_autocarry_empty(mem, order, {
                'path': 'safe_cards',
                'stock': dict(sorted(positive.items())),
                'spent': sorted(spent), 'dropped': sorted(dropped),
                'limit': limit,
                'skip_reasons': {name: skip_reasons.get(name) for name in sorted(positive)},
            })
    return chosen


def _extra_card_name(extra):
    """The card an add-on kit entry names: a bare name or its record dict."""
    return extra if isinstance(extra, str) else (extra or {}).get('card')


def _with_extra_card(cards, extra, mem, step, *, enforce_id_limit=True):
    """A carried add-on card only when a slot, a budget and the kit allow it.

    予定札(チャート/調整/レア札)は外さない。追加後も携行ID合計が48未満の時
    だけ1枚足す (gcgx: 48以上だと敵がエッグを使う)。同じ札がもう1枚携行済み
    なら足さない(在庫を無駄にしない)。この出撃で消費・破棄した札は再び足さ
    ない: 一覧に無い札を開くと空の一覧で止まる (g438 04:18)。
    """
    card = _extra_card_name(extra)
    if not card or card in cards or len(cards) >= CARRY_SLOTS:
        return cards
    if card in ((mem.get('kit_spent') or {}).get(step) or ()) or card in ((mem.get('card_drop') or {}).get(step) or ()):
        return cards
    if (enforce_id_limit
            and sum(CARD_IDS[c] for c in cards) + CARD_IDS.get(card, ENEMY_EGG_CARD_ID_SUM) >= ENEMY_EGG_CARD_ID_SUM):
        return cards
    return [*cards, card]


def _sortie_defender(mem, order):
    """The opposing general this sortie's target castle is known to hold.

    #1553: 出撃前の画面に対戦相手の表示は無いため、判明の根拠はその城での
    前回戦闘パネル (``mem['castle_defenders']``、flows.battle が記録) だけ。
    章が違う記録・ボス城・最大HPが読めない将軍は判明扱いしない (fail-closed)。
    """
    if _is_boss_order(order, mem):
        return None
    record = (mem.get('castle_defenders') or {}).get(order.get('target'))
    if not isinstance(record, dict) or record.get('chapter') != (mem.get('chapter') or 0):
        return None
    enemy = record.get('general')
    if (not isinstance(enemy, str) or enemy in reference.BOSS_GENERALS
            or enemy in chart.BOSSES.values() or general_max_hp(enemy) is None):
        return None
    return enemy


def _with_strong_card(cards, strong, mem, step, *, enforce_id_limit=True):
    """Carried strong cards only when slots, budgets and the kit allow them.

    予定札(チャート/調整/レア札)は外さない。gcgx: 携行札のID合計が48以上だと敵が
    エッグを使うため、追加後も ``< 48`` を満たす札だけを順に足す。同じ札がもう1枚
    携行済みなら足さない(在庫を無駄にしない)。この出撃で消費・破棄した札は
    再び足さない: 一覧に無い札を開くと空の一覧で止まる(g438 04:18)。
    """
    for card in strong_card_kit_cards(strong):
        cards = _with_extra_card(cards, card, mem, step, enforce_id_limit=enforce_id_limit)
    return cards


RARE_SCAN_LIMIT = 32          # the entire 32-card catalogue, once per observed month
CARRY_SLOTS = 3               # card_select「あとNこ」の携行枠(実測 header は 0..3)

# --- 通常出撃キット (kit_policy='normal_sortie') ---------------------------
# Owner 2026-12-14: チャート固定札のない通常出撃では、その時点での最強札
# (ファバード/グルミー/キャトルミュー) とID調整札、判明守備将軍への卵落とし札で
# 編成する。selector は純粋関数で、marker 付き注文にだけ使われる。
# owner 2026-12-16: ミックミーもチャート外の空き枠へ載せてよい強い札として扱う。
#
# 制約: 3枠・ID合計48未満・実測在庫・ボス注文予約と同一計画内の先行注文分を控除。
# egg_drop>0 を許すのは最強札と、判明した卵持ち守備将軍に実際に成立する
# 卵落とし札1枚のみ (owner 2026-11-24 の安全条件。他の埋め札は egg_drop==0)。
# 目的関数は辞書式: 卵封じ達成 (卵落とし成立、または自軍卵なしでの致死奪取。
# battle層 _egg_capture_conditions と同前提) → 致死札あり → 卵落とし札あり →
# 最強札の枚数 → CARRY_PRIORITY_CARDS の優先順 → 枚数 → ID合計小 → 名前順。
NORMAL_SORTIE_KIT_POLICY = 'normal_sortie'
NORMAL_SORTIE_STRONGEST_CARDS = frozenset({'キャトルミュー', 'ファバード', 'グルミー', 'ミックミー'})
NORMAL_SORTIE_CAPTURE_CARDS = ('キャトルミュー', 'ファバード')
_NORMAL_PRIORITY_INDEX = {card: i for i, card in enumerate(reference.CARRY_PRIORITY_CARDS)}
_NON_PRIORITY_RANK = len(reference.CARRY_PRIORITY_CARDS)
_EMPTY_SLOT_RANK = _NON_PRIORITY_RANK + 1


def _normal_sortie_return_key(card):
    """Deterministic return order: carry-priority rank, then card id, then name."""
    return (_NORMAL_PRIORITY_INDEX.get(card, _NON_PRIORITY_RANK),
            CARD_IDS.get(card, ENEMY_EGG_CARD_ID_SUM), card)


def _ally_egg_absent_for_capture(mem, general):
    """Side-effect-free mirror of judgment's `_own_egg_absent_for_race`.

    The judgment version may rewrite ``egg_zero_owners``; planning and audit
    reads must not. Same evidence rules, fail-closed on unknown counts:
    an observed positive count, a dirty (egg_recheck) count, or an unknown
    general with egg-capable metadata all mean the general may hold an egg.
    """
    if not isinstance(general, str) or not general:
        return False
    if general in (mem.get('egg_recheck') or []):
        return False
    uses = observed_uses((mem.get('egg_uses') or {}).get(general))
    if uses is not None and uses > 0:
        return False
    if general in (mem.get('egg_zero_owners') or []):
        return True
    if uses == 0:
        return True
    if uses is None:
        house = ((mem.get('house_eggs') or {}).get(general) or {}).get('uses')
        if type(house) is int and house == 0:
            return True
    meta = GENERAL_EGGS.get('しゅじんこう' if general == 'どうし' else general)
    return meta is not None and meta[0] is False


def select_normal_sortie_cards(mem, order, *, limit=CARRY_SLOTS, fixed=(),
                               max_id_sum=ENEMY_EGG_CARD_ID_SUM,
                               planned_reserve=None, excluded=(), trace=None):
    """Choose the carry kit for a marker ('normal_sortie') ordinary order.

    Pure: reads ``mem``/``order``/``planned_reserve`` without mutating them
    and emits no decision record, so planning, deploy-time auto-carry, the
    unreadable-list mirror and month audit can share one definition.
    ``fixed`` cards (already picked on the card screen) are kept verbatim
    and never counted again against stock; additions must keep the total
    card-id sum below ``max_id_sum`` (48 = enemy-egg threshold).
    """
    from .boss_cards import boss_kit

    if not isinstance(order, dict):
        return []
    if _is_boss_order(order, mem) or chart.is_boss_castle(order.get('target')):
        if isinstance(trace, dict):
            trace['gate'] = 'boss_order'
        return []
    if order.get('corridor') is True and order.get('purpose') == 'move':
        if isinstance(trace, dict):
            trace['gate'] = 'corridor_move'
        return []
    if type(limit) is not int or limit < 0:
        if isinstance(trace, dict):
            trace['gate'] = 'bad_limit'
        return []
    fixed_list = [c for c in (fixed or ()) if isinstance(c, str) and c in CARD_IDS]
    fixed_id = sum(CARD_IDS[c] for c in fixed_list)
    rem_slots = limit - len(fixed_list)
    rem_budget = max_id_sum - fixed_id
    if rem_slots <= 0 or rem_budget <= 0:
        return list(fixed_list)
    stock = mem.get('card_stock') if isinstance(mem, dict) else None
    if not isinstance(stock, dict) or not stock:
        return list(fixed_list)
    general = _order_general(order, mem)
    kit = boss_kit(mem)
    boss_need = (kit[1] if kit else {}) or {}
    plan_reserve = {}
    if isinstance(planned_reserve, dict):
        plan_reserve = {k: v for k, v in planned_reserve.items()
                        if isinstance(k, str) and type(v) is int and v > 0}
    excluded_set = {c for c in (excluded or ()) if isinstance(c, str)}
    avail = {}
    for name, raw in stock.items():
        if not isinstance(name, str) or type(raw) is not int or raw <= 0:
            continue
        if name not in reference.CARDS or CARD_IDS.get(name) is None:
            continue
        if name in reference.BOSS_ONLY_CARDS or name in reference.AUTO_CARRY_EXCLUDED_CARDS:
            continue
        if name in excluded_set:
            continue
        if not reference.card_carry_allowed(name, general):
            continue
        room = raw - int(boss_need.get(name) or 0) - int(plan_reserve.get(name) or 0)
        if room > 0:
            avail[name] = room
    enemy = _sortie_defender(mem, order)
    enemy_max = general_max_hp(enemy) if enemy else None
    ally_name = 'しゅじんこう' if general == 'どうし' else general
    ally_max = general_max_hp(ally_name) if isinstance(ally_name, str) else None
    need_denial = bool(enemy and type(enemy_max) is int and enemy_max > 0
                       and enemy_egg_triggers(enemy, player_castle_defense=False).has_egg is True)
    dropper_set = frozenset()
    if need_denial and type(ally_max) is int and ally_max > 0:
        dropper_set = frozenset(reference.egg_droppers(
            [*avail, *fixed_list], enemy_max + ally_max))
    fixed_nonstrong_droppers = sum(
        1 for c in fixed_list
        if c not in NORMAL_SORTIE_STRONGEST_CARDS
        and (reference.CARDS.get(c) or {}).get('egg_drop', 0) > 0)
    dropper_room = max(0, 1 - fixed_nonstrong_droppers)
    kinds = []
    for name in avail:
        row = reference.CARDS.get(name) or {}
        if name in NORMAL_SORTIE_STRONGEST_CARDS or row.get('egg_drop') == 0:
            kinds.append(name)
        elif need_denial and name in dropper_set:
            kinds.append(name)
    kinds.sort(key=_normal_sortie_return_key)
    lethal = {}
    if enemy and type(enemy_max) is int and enemy_max > 0:
        for name in {*kinds, *fixed_list}:
            lethal[name] = reference.card_damage_estimate(
                name, target_kind='general', enemy_name=enemy,
                enemy_hp=enemy_max, ally_hp=None, ally_soldiers=None,
                enemy_soldiers=None).get('lethal') is True
    ally_egg_absent = _ally_egg_absent_for_capture(mem, general) if need_denial else False

    def score(kit):
        has_dropper = any(c in dropper_set for c in kit)
        capture = bool(need_denial and ally_egg_absent and any(
            c in NORMAL_SORTIE_CAPTURE_CARDS and lethal.get(c, False) for c in kit))
        egg_denied = (not need_denial) or has_dropper or capture
        has_lethal = any(lethal.get(c, False) for c in kit)
        strongest = sum(1 for c in kit if c in NORMAL_SORTIE_STRONGEST_CARDS)
        width = max(limit, len(kit))
        ranks = tuple(sorted(_NORMAL_PRIORITY_INDEX.get(c, _NON_PRIORITY_RANK)
                             for c in kit)
                      + [_EMPTY_SLOT_RANK] * (width - len(kit)))
        canonical = tuple(sorted(kit, key=_normal_sortie_return_key))
        return (0 if egg_denied else 1,
                0 if has_lethal else 1,
                0 if (need_denial and has_dropper) else 1,
                -strongest, ranks, -len(kit),
                sum(CARD_IDS[c] for c in kit), canonical)

    best, best_key = None, None

    def walk(index, chosen, id_sum, nonstrong_droppers):
        nonlocal best, best_key
        if index >= len(kinds) or len(chosen) >= rem_slots:
            candidate = score(fixed_list + chosen)
            if best_key is None or candidate < best_key:
                best, best_key = list(fixed_list + chosen), candidate
            return
        name = kinds[index]
        cid = CARD_IDS[name]
        is_dropper_only = (name not in NORMAL_SORTIE_STRONGEST_CARDS
                           and (reference.CARDS.get(name) or {}).get('egg_drop', 0) > 0)
        max_copies = min(avail[name], rem_slots - len(chosen))
        for copies in range(1, max_copies + 1):
            if fixed_id + id_sum + cid * copies >= max_id_sum:
                break
            if is_dropper_only and nonstrong_droppers + copies > dropper_room:
                break
            walk(index + 1, chosen + [name] * copies, id_sum + cid * copies,
                 nonstrong_droppers + (copies if is_dropper_only else 0))
        walk(index + 1, chosen, id_sum, nonstrong_droppers)

    if isinstance(trace, dict):
        # docich#7366: 出撃時に空・監査時に非空という発散の切り分けには、
        # 評価時点の敵・卵否定・予約・利用可能在庫が要る。selector は純粋関数を
        # 保ち、渡された時だけ入力の写しを残す（監査では渡さない）。
        enemy_name = None
        if isinstance(enemy, dict):
            enemy_name = enemy.get('name') or enemy.get('general')
        trace.update({
            'enemy': enemy_name,
            'enemy_max_hp': enemy_max,
            'ally_max_hp': ally_max,
            'need_denial': need_denial,
            'boss_need': dict(sorted(boss_need.items())) or None,
            'plan_reserve': dict(sorted(plan_reserve.items())) or None,
            'avail': dict(sorted(avail.items())) or None,
            'kinds': list(kinds),
            'dropper_set': sorted(dropper_set) or None,
            'excluded': sorted(excluded_set) or None,
        })
    walk(0, [], 0, 0)
    chosen_final = list(best) if best is not None else list(fixed_list)
    if isinstance(trace, dict):
        trace['chosen'] = list(chosen_final)
    return chosen_final


# One Down moves the cursor one row and, from the fourth row, scrolls the panel
# one row. Reaching the last row of the catalogue therefore costs up to
# ``rows - 1`` presses, so the fixed 8 only walked four rows of a full list.
# g1163 2026-11-08 23:55-23:56: the panel held 15 rows in card-ID order
# (1,2,3,5,6,7,8,11,...); 8 Downs reached ノリウツール(11), and the planned
# エンジェリン(22), マグネガキン(27) and ファバード(31) were never shown, so
# each boss sortie held five readings and then dropped the card (196 scroll
# decisions, 68 holds and 16 drops of those three cards in 1.5 h). Bound the
# search by the whole catalogue, like the rare scan, instead of by a guess.
CARD_SCROLL_LIMIT = len(reference.ALL_CARD_IDS)
CARD_MISS_LIMIT = 5           # card_select readings before a missing card is left behind
CARD_UNREADABLE_LIMIT = 6     # unreadable card_select readings before cancelling the sortie
NORMAL_CARD_UNREADABLE_LIMIT = 3  # an ordinary sortie escapes the list sooner (owner: depart anyway)
SORTIE_CONFIRM_UNREADABLE_LIMIT = 3  # an ordinary unreadable confirmation departs after this many
SORTIE_CONFIRM_LIMIT = 8      # readings before a readable but mismatched kit is approved
# Owner 2026-11-26: keep every catalogue kind. The old 24-kind cap popped the
# oldest inserted entry whenever a panel read added a kind, so a proven 0 of a
# purchase target could leave the ledger: S2 never buys an unknown kind, and
# the dropped target stayed unbuyable. The catalogue is only 32 names, so the
# adjusted-chart request can carry them all. (The cap's eviction is verified by
# `test_a_zero_buy_target_survives_a_binding_stock_limit`; live g1342 14-2
# showed `forget_picked` after an unconfirmed launch instead, which is why its
# card_stock lost kinds twice at 01:18/01:39.)
CARD_STOCK_LIMIT = len(reference.ALL_CARD_IDS)  # every catalogue kind stays in the ledger


def _card_panel_complete(inventory) -> bool:
    """True only when the measured panel drew neither scroll arrow.

    A きりふだ panel is a four-row window, so a short panel is not a complete
    inventory when a row above disappeared (▲) or more rows follow (▼). Only
    the measured absence of both arrows proves the visible rows are all rows;
    a missing key or None means the arrows could not be read and is never
    treated as complete.
    """
    return inventory.get('more_above') is False and inventory.get('more_below') is False


def _note_ledger_drift(mem, card, read, basis):
    """Record a read that contradicts the field-inventory ledger before fixing it.

    The read wins (the panel is the measurement), but a difference means the
    ledger moved without the bot's own actions: a purchase the merchant did
    not actually take, a card returned by a cancelled sortie, or a kind the
    bot wrote twice. One record per card and read, so a whole-window read
    leaves each mismatch visible in the decision log.
    """
    from .bargains import held
    previous = held(mem, card)
    if previous is None or previous == read:
        return False
    _record(mem, 'ledger_drift', card=card,
            observed_metric={'ledger': previous, 'read': read, 'basis': basis},
            reason='切り札の台帳と実測の在庫が食い違ったため、読みを正として台帳を上書きする'
                   '(購入・携行・帰還のいずれかで台帳が動いた証拠)')
    from . import card_census as _card_census
    _card_census.book(mem, 'ledger_drift')
    return True


def _observe_card_stock(mem, inventory):
    """Remember the stocks a sortie card panel showed and reconcile the ledger.

    A complete panel -- neither the ▲ nor the ▼ scroll arrow is drawn -- lists
    the whole inventory (depleted items disappear), so a known card absent
    from it is out of stock now and recorded as 0. A panel with either arrow,
    or with unreadable arrows (None), is a window and only its rows are
    updated. Row count alone proves nothing: g1288 2026-11-21 23:10:40 read a
    three-row tail (キャトルミュー was carried, ▲ still drawn) and the old
    "fewer than four rows is everything" rule zeroed the 17 cards above it,
    including イッテツーン at 99.

    g438 04:04: the adjusted chart planned ミックミー and エンジェリン for
    chapter 1, where neither was ever in the panel -- the model was never told
    what the player actually holds. The request now carries this so it plans
    from observed stock.

    Rows are listed in card-ID order, so a known card whose ID lies between
    two shown rows' IDs is out of stock too (the proof of #2374's
    ``_card_proven_absent``). g825 2-5..2-9: 1-B1's クースカン(13) was gone
    from ブラッキー/フットバース/ノリウツール(11)/バルムンク(16) panels while
    card_stock kept its stale 1, so no month saw the boss card missing.
    A card read here is no longer an unseen purchase (``boss_cards.UNSEEN``).
    ``card_stock`` is the field-inventory ledger (unknown = no key), so a read
    that differs from it is logged as ``ledger_drift`` before the read wins.
    """
    stock = mem.setdefault('card_stock', {})
    shown = {row['card']: row['stock'] for row in inventory['rows']}
    for card, read in shown.items():
        _note_ledger_drift(mem, card, read, 'window')
    stock.update(shown)
    read_cards = set(shown)
    unseen = mem.get('card_bought_unseen')
    unseen = unseen if isinstance(unseen, dict) else {}
    ids = [CARD_IDS.get(row['card']) for row in inventory['rows']]
    ordered = bool(ids) and None not in ids and ids == sorted(ids)
    complete = _card_panel_complete(inventory)
    for card in [*stock, *(c for c in unseen if c not in stock)]:
        if card not in shown and (complete or (
                ordered and min(ids) < CARD_IDS.get(card, -1) < max(ids))):
            _note_ledger_drift(mem, card, 0, 'proof')
            stock[card] = 0
            read_cards.add(card)
    for card in read_cards.intersection(unseen):
        unseen.pop(card)
    revived = False
    zero = mem.get('card_zero_at_start')
    if isinstance(zero, dict) and isinstance(zero.get('cards'), list):
        kept = [c for c in zero['cards'] if shown.get(c, 0) <= 0]
        if len(kept) != len(zero['cards']):
            zero['cards'] = kept
            revived = True
    while len(stock) > CARD_STOCK_LIMIT:
        stock.pop(next(iter(stock)))
    return revived


def _purchase_priority_index():
    """Owner purchase priority as ``{card: rank}`` (local import: bargains reads kit)."""
    from .bargains import CARD_PURCHASE_PRIORITY
    return {name: rank for rank, name in enumerate(CARD_PURCHASE_PRIORITY)}


def _buy_targets(mem):
    """Card kinds some current plan can still ask a merchant to sell.

    A proven 0 that no plan will ever buy may be dropped when the ledger is
    trimmed, but a 0 the month plan can buy must stay: S2 skips an unknown
    kind, so a dropped 0 is never bought again (owner policy: 99 copies of
    each kind). Imports are local: bargains/boss_cards both read this module.
    """
    from .bargains import BARGAIN_TARGETS, RICH_MERCHANT_CARDS
    targets = set(RICH_MERCHANT_CARDS) | set(BARGAIN_TARGETS)
    from .boss_cards import boss_kit
    kit = boss_kit(mem)
    if kit is not None:
        targets.update(kit[1])
    return targets


def observe_full_card_inventory(mem, rows):
    """Replace the field-inventory ledger from a complete field-list read.

    The field list (X → きりふだ) is the whole inventory: every catalogue card
    absent from it is proven at 0, and every shown row is its measured count.
    A difference from the previous ledger is recorded per card as
    ``ledger_drift`` with ``basis='full'`` before the read wins (a purchase the
    merchant refused, a card returned or spent outside the bot's ledger).

    Returns ``(read_cards, dropped)``: the cards written, and the entries the
    ``CARD_STOCK_LIMIT`` dropped -- with the 2026-11-26 limit (every catalogue
    kind) nothing is dropped, and the list stays as a guard should the
    catalogue ever outgrow the bound.

    The limit keeps the cards the bot can actually use first: positive stock
    (in count order), then the proven zeros some plan can still buy
    (``_buy_targets``), in the owner's purchase-priority order, then the other
    zeros; card ID inside each rank.
    A full read always rebuilds all 32 catalogue kinds. Dropping the lowest IDs
    threw away the common 99s (イッテツーン at ID 0) that sorties carry;
    dropping a usable 0 loses it for good, because S2 never buys an unknown
    kind (ファバード and エンジェリン are high-ID rich-merchant cards). With
    the 2026-11-25 purchase priority the 16 target kinds compete for those
    slots, so if the limit ever binds the zeros kept are the ones the merchant
    plan buys first. Ties stay in card-ID order, the list's own order, so the
    choice is deterministic.
    """
    shown = {row['card']: row['stock'] for row in rows}
    stock = mem.setdefault('card_stock', {})
    for card, read in shown.items():
        _note_ledger_drift(mem, card, read, 'full')
    ordered = sorted(CARD_IDS, key=lambda name: CARD_IDS[name])
    for card in ordered:
        if card not in shown:
            _note_ledger_drift(mem, card, 0, 'full')
    targets = _buy_targets(mem)
    priority = _purchase_priority_index()

    def rank(name):
        count = shown.get(name, 0)
        if count > 0:
            return (0, -count, CARD_IDS[name])
        if name in targets:
            return (1, priority.get(name, len(priority)), CARD_IDS[name])
        return (2, 0, CARD_IDS[name])

    keep = set(sorted(ordered, key=rank)[:CARD_STOCK_LIMIT])
    dropped = {card: shown.get(card, 0) for card in ordered if card not in keep}
    stock.clear()
    inferred = mem.get('card_stock_inferred_full')
    if isinstance(inferred, dict):
        inferred.clear()
    for card in ordered:
        if card in keep:
            stock[card] = shown.get(card, 0)
    unseen = mem.get('card_bought_unseen')
    if isinstance(unseen, dict):
        unseen.clear()
    zero = mem.get('card_zero_at_start')
    if isinstance(zero, dict) and isinstance(zero.get('cards'), list):
        zero['cards'] = [c for c in zero['cards'] if stock.get(c, 0) <= 0]
    return [card for card in ordered if card in keep], dropped
