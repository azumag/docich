"""手順層: the sortie menus (castle menu, general list, cards, confirmation).

Carries out a chart/interim order through the castle menu: verifies the
source castle and general, selects the planned cards and confirms the sortie,
holding or cancelling when the visible menu contradicts the plan.
"""
from __future__ import annotations
from ..state.regions import world as _world, flow as _flow, journal as _journal, sorties as _sorties, plan as _plan_region

import re
import time

from ..os_layer.screen import BATTLE_FOREGROUND_KINDS, Screen, month_confirmation_positions
from ..os_layer.font import UNKNOWN
from ... import hanjuku_chart as chart, hanjuku_chart_adjust as chart_adjust, hanjuku_reference as reference
from ...hanjuku_egg_reference import enemy_egg_triggers, general_max_hp
from ..decision_log import _record
from ..os_layer.commands import (VISIBLE_LIST_BATCH_MAX, VISIBLE_LIST_RELEASE_MS,
                                 general_list_batch, menu_confirm_actions, menu_confirm_batch,
                                 menu_move, menu_to, move_actions, pad)
from ..os_layer.readers import (CASTLE_STATUS, STATUS_NAMES, _empty_card_select, _empty_sortie_inventory,
                                _general_strict_spans, _general_visible, _measured_card_select, _partial_card_select,
                                _options, _present_generals, _sortie_inventory, _current, _canonical_general,
                                month_menu_ready)
from ..os_layer.world import NAME, _en_route, _owned
from ..state import egg_memory
from ..state.lifecycle import SortieStatus, transition_sortie_status
from ..strategy.bargains import forget_picked, note_card_carried
from ..strategy.boss_cards import UNSEEN, boss_card_reserved, boss_kit
from ..strategy import card_census as card_census_booking
from ..strategy import unreadable_card_block
from ..strategy.kit import (CARD_IDS, CARD_MISS_LIMIT, CARD_SCROLL_LIMIT, CARD_UNREADABLE_LIMIT, CARRY_SLOTS,
                           NORMAL_CARD_UNREADABLE_LIMIT, SORTIE_CONFIRM_UNREADABLE_LIMIT,
                            ENEMY_EGG_CARD_ID_SUM, RARE_SCAN_LIMIT, SORTIE_CONFIRM_LIMIT, _cap_card_ids,
                            _card_panel_complete, _deploy_cards, _extra_card_name, _is_boss_order,
                            _observe_card_stock, observe_full_card_inventory,
                            _sortie_defender, _strict_boss_cards, strong_card_kit_cards)
from ..strategy.orders import (SOURCE_LOCATION_RECHECK_LIMIT, SORTIE_CANCELLED_OBSERVED_LIMIT,
                               SOURCE_DEFENDER_CANCEL_LIMIT, HERO_BROKEN_SORTIE_CANCEL_LIMIT,
                               _boss_companion_wait_expired,
                               _boss_egg_depleted, _boss_sole_consolidation_permitted,
                               _boss_target_unlocked, _broken_hero_order,
                               _boss_egg_depleted, _boss_target_unlocked, _broken_hero_order,
                               clear_sortie_launch_priority,
                               _continue_transit_sorties, _defense_move_pick, _few_castles,
                               _finish_order, _garrison_move, _hero_source_alternative, _known_roster,
                               _order,
                               _site_king_down, drop_retired_step_context,
                               _order_hero_alternatives, _record_source_defender_cancel,
                               _sortie_ordered, hero_attack_sortie_allowed,
                               _record_sortie_cancelled_observed, _reserve_source_guard, _retake_reserved,
                               _sortie_general, _sortie_resume_due, _sortie_resume_owe,
                               _sortie_resume_outcome,
                               _source, _source_location_recheck, _source_spare_missing,
                               _staffed_elsewhere, _unplaced_castle_generals)


CARD_SCROLL_HOLD_MAX = 8        # rows one burst scroll may cross (#4884)
RARE_REWIND_STEPS = 4           # rows one rewind observation may return


def _roster_probe_already_fresh(mem, order):
    """A read-only probe minted before another exact roster observation."""
    if order.get('roster_probe') is not True:
        return False
    from ..strategy import routes
    return routes.roster_fresh(mem, _source(order, mem))


def _staging_probe_floor(mem, order, present, unavailable):
    """The residents a boss probe must leave, when sending would break it.

    The staging castle's list was unread when the wave was planned, so the
    planner could not apply ``routes.source_keep``. The list just read decides;
    an empty reading is not a list yet.
    """
    if (not present or order.get('source_probe') is not True
            or not _is_boss_order(order, mem)
            or chart.boss_staging(mem.get('chapter') or 0) is None):
        return None
    from ..strategy import routes
    keep = routes.source_keep(mem, _source(order, mem))
    return keep if len(set(present) - set(unavailable)) <= keep else None


def _finish_fresh_roster_probe(mem, order, actions):
    source = _source(order, mem)
    from ..strategy import routes
    routes.roster_read_due(mem).pop(source, None)
    _record(mem, 'roster_probe_skipped_fresh', **_deploy_context(order, mem), castle=source,
            observed_metric={'tick': int(mem.get('tick') or 0)},
            reason='同一月の完全な名簿実測があり状態変更がないため、重複した確認読みを省略する')
    _finish_order(mem, 'done', reason='名簿が新鮮なため読取専用の出撃確認を省略する')
    return actions


def _cancel_broken_hero_sortie(mem, order):
    step = order['step']
    counts = mem.setdefault('hero_broken_sortie_cancel', {})
    for key in ('broken_hero_sortie_cancel', 'hero_broken_egg_sortie_cancel'):
        mem[key] = counts
    counts[step] = counts.get(step, 0) + 1
    count = counts[step]
    gates = mem.setdefault('hero_broken_sortie_gates', {})
    for key in ('broken_hero_sortie_gates', 'hero_broken_egg_sortie_gates'):
        mem[key] = gates
    _record(mem, 'hero_broken_egg_sortie_held', chart_step=order['step'],
            observed_metric={'target': order.get('target'), 'repair': 'unconfirmed',
                             'cancel_count': count},
            reason='主人公の卵破損を観測済みで修復未確認のため攻撃出撃を保留する')
    _flow(mem).pop('sortie_attempt', None)
    alternative = _hero_source_alternative(order, mem)
    if count >= HERO_BROKEN_SORTIE_CANCEL_LIMIT:
        gates.pop(step, None)
        _finish_order(mem, 'failed', reason='主人公の卵破損による出撃保留の上限に達したため計画を破棄する')
    else:
        gates[step] = {'month': mem.get('month'), 'count': count,
                       'alternative': alternative}
        _finish_order(mem, 'pending', reason='主人公の卵修復確認を待つ')
    return [pad('b')]


SITE_UNCONFIRMED_REARM_LIMIT = 2   # site steps reopened from an unreadable launch per month
VERIFY_LIST_OPEN_LIMIT = 6         # presses that may open the sortie list from the castle menu


def _rearm_unconfirmed_site_step(mem, order, sortie):
    """Reopen a site step whose interrupted launch cannot be verified.

    The destination was never confirmed (the sortie has no target), so the
    army cannot be marching to this site: keeping the step ``launched_
    unconfirmed`` only blocks it until the next Y-view reconciliation. Live
    g1342 2026-11-25 02:11:27-02:11:30 read the castle menu as the sortie
    list, gave up after three reads and left 4-B1 untouched for 20 minutes.
    Bounded per step per month; the site's closed marker still wins.
    """
    step, target = order['step'], order.get('target')
    if (mem.get('chapter') or 0) != 4 or target not in chart.boss_sites(4):
        return False
    if _site_king_down(mem, target) or sortie.get('target') is not None:
        return False
    month = mem.get('month')
    book = mem.setdefault('site_unconfirmed_rearm', {})
    entry = book.get(step)
    if not isinstance(entry, dict) or entry.get('month') != month:
        entry = {'month': month, 'count': 0}
    if entry['count'] >= SITE_UNCONFIRMED_REARM_LIMIT:
        return False
    entry['count'] += 1
    book[step] = entry
    _sorties(mem).pop(step, None)
    (_world(mem).get('launched_orders') or {}).pop(step, None)
    for name, launch in list((_world(mem).get('launched') or {}).items()):
        if isinstance(launch, dict) and launch.get('step') == step:
            _world(mem)['launched'].pop(name, None)
    for key in ('rare_card_kit', 'strong_card_kit', 'dropper_card_kit', 'sortie_actor_miss'):
        (mem.get(key) or {}).pop(step, None)
    for key in ('general_override', 'source_override', 'card_override'):
        (_plan_region(mem).get(key) or {}).pop(step, None)
    (_plan_region(mem).get('order_context') or {}).pop(step, None)
    (_plan_region(mem).get('sortie_general') or {}).pop(step, None)
    clear_sortie_launch_priority(mem, step)
    (_plan_region(mem).setdefault('orders', {}))[step] = 'pending'
    (mem.get('sortie_verify_open') or {}).pop(step, None)
    forget_picked(mem)
    _record(mem, 'site_unconfirmed_rearmed', chart_step=step,
            general=sortie.get('general'),
            observed_metric={'target': target, 'count': entry['count'], 'month': month},
            resulting_event=f'rearm:{step}',
            reason='出撃先の決定前に割り込まれ、在城確認が上限まで読めないため指示待ちへ戻す')
    return True


def _verify_sortie_source(screen, mem, order):
    """Never select a replacement while checking an interrupted departure.

    Presence proves cancellation. Only the explicit empty-list message proves
    absence here: a nonempty panel can be partial or scrolled, so missing a
    name on it is not evidence of departure.
    """
    step = order['step']
    sortie = _sorties(mem).get(step)
    if not isinstance(sortie, dict) or not isinstance(sortie.get('general'), str) or not sortie.get('general'):
        _record(mem, 'sortie_verification_held', chart_step=step,
                reason='出撃記録または将軍名が欠損しているため在城・不在を推定せず検証を保留する')
        _plan_region(mem)['active'] = None
        return [pad('b'), pad('b')]
    listed_move = menu_to(screen, 'しゅつげき')
    listed_actions = menu_confirm_actions(screen, 'しゅつげき', mem, move=listed_move)
    if listed_actions is not None:
        # The castle menu's left column plus the resident rows read as a
        # general list (live g1342 2026-11-25 02:11:27: candidates しゅつげき/
        # ステータス + どうし…). Its four rows are not the sortie roster, so a
        # missing name here proves nothing and must not spend the reads.
        # Opening the list is bounded: if the press never lands, the ordinary
        # read budget below still gives up and re-arms the site step.
        opens = mem.setdefault('sortie_verify_open', {})
        opens[step] = int(opens.get(step) or 0) + 1
        if opens[step] <= VERIFY_LIST_OPEN_LIMIT:
            return _deploy_input(screen, mem, order, listed_actions,
                                 '出撃メニューのしゅつげきを開いて出撃元の将軍一覧を確認する')
        # Past the bound the counter stays over the limit: the ordinary read
        # budget below resolves the launch instead of restarting this route.
    present = _present_generals(screen)
    if present and sortie['general'] in present and not _general_visible(screen, sortie['general']):
        present = None
    if present is None or (present and sortie['general'] not in present):
        sortie['verification_reads'] = sortie.get('verification_reads', 0) + 1
        if sortie['verification_reads'] >= 3:
            sortie['verification_unavailable'] = True
            _plan_region(mem)['active'] = None
            _record(mem, 'sortie_verification_held', chart_step=step,
                    reason='一覧で在城・不在を確定できないため出撃未確定を維持して別の指示へ進む')
            _rearm_unconfirmed_site_step(mem, order, sortie)
            return [pad('b'), pad('b')]
        return _hold_deploy(screen, mem, order, '出撃未確定の将軍の在城・不在を一覧で確定できないため保留')
    cancelled = sortie['general'] in present
    transition_sortie_status(sortie, SortieStatus.CANCELLED if cancelled else SortieStatus.EN_ROUTE,
                             reason='source_verification', strict=True)
    (mem.get('sortie_verify_open') or {}).pop(step, None)
    resume_owed = False
    if cancelled:
        status = (_plan_region(mem).get('orders') or {}).get(step)
        # docich#5020: a battle-resume source check is not an ordinary failed
        # launch. Do not increment the generic attempt/cancel suppression
        # before the same-month re-open is driven (Devin review on #5150).
        resume_owed = status != 'failed' and _sortie_resume_due(mem, step)
        if resume_owed:
            _sortie_resume_owe(mem, step)
            _record(mem, 'sortie_resume_source_confirmed', chart_step=step,
                    general=sortie['general'], source=sortie['source'],
                    observed_metric=present,
                    reason='再開対象の将軍が出撃元に残っていることを確認したため、通常取消抑止を使わず同じ指示のピッカー再開へ進む')
        else:
            from .house import _sortie_state_sig, _tally_sortie_attempt
            # Issue #3326 (34): roster presence proves cancellation.
            _tally_sortie_attempt(mem, sortie.get('target') or sortie.get('planned_target'),
                                  sortie.get('purpose'), 'cancelled_observed',
                                  _sortie_state_sig(mem, sortie.get('source'), sortie['general']))
            _record_sortie_cancelled_observed(mem, order, sortie)
        # _record_sortie_cancelled_observed may have just reached its
        # retry limit and marked the order failed. Re-read after that mutation;
        # the pre-record status above is stale and must not resurrect the step.
        current_status = (_plan_region(mem).get('orders') or {}).get(step)
        if current_status != 'failed':
            _plan_region(mem).setdefault('orders', {})[step] = 'pending'
    else:
        _plan_region(mem).setdefault('orders', {})[step] = 'launched'
        # The departure is proven: this logical sortie's selection strikes end.
        _clear_general_select_strikes(mem, order)
        _sortie_resume_outcome(mem, step, 'established',
                reason='出撃元の一覧に出撃将軍がいないため、割り込まれた出撃は成立していたと確定')
    if not cancelled:
        _garrison_move(mem, sortie['general'], source=sortie['source'])
        from .camp_recheck import observe_departure
        observe_departure(mem, sortie['general'], sortie.get('tick'))
    # owner 2026-11-26: 9話で出撃キャンセルが続く事象を issue から読めるよう、
    # 「なぜ出発しなかったか」の材料（確認要求・拒否・計画状態・在城観測）を残す。
    cancel_state = {
        'step': step,
        'plan_status': (_plan_region(mem).get('orders') or {}).get(step),
        'departure_requested': bool((_flow(mem).get('departure_request') or {}).get('step') == step),
        'decline_sent': bool(mem['sortie_decline'].get('decline_sent'))
        if isinstance(mem.get('sortie_decline'), dict) else False,
        'attempt_open': bool(_flow(mem).get('sortie_attempt')),
        'general': sortie['general'],
        'target': sortie.get('target') or sortie.get('planned_target'),
    }
    launch_metric = dict(present) if isinstance(present, dict) else {'present': present}
    launch_metric.update({'target': sortie.get('target') or sortie.get('planned_target'),
                          'purpose': sortie.get('purpose')})
    if cancelled:
        launch_metric['cancel_state'] = cancel_state
    _record(mem, 'sortie_cancelled_observed' if cancelled else 'sortie_departed_observed',
            chart_step=step, general=sortie['general'], source=sortie['source'], target=None,
            observed_metric=launch_metric,
            reason='将軍一覧で本人の在城を確認したため再試行可能' if cancelled
            else '出撃元が無人と確認できたため出撃を確定、行先は未確認')
    _flow(mem).pop('sortie_attempt', None)
    # docich#5020: keep the resumed order driving — ordinary settlements
    # release to None so next_order picks the best order fresh.
    _plan_region(mem)['active'] = step if resume_owed else None
    if cancelled:
        # The general is still home, so the carried cards may never have left
        # the field: forget them rather than keep a count that may be ahead.
        forget_picked(mem)
    else:
        mem['picked'] = []       # departed: the carried copies left the field (S0b)
    return [pad('b'), pad('b')]
BOSS_ABSENT_LIMIT = 10         # general-list readings without the boss general before giving up



BALMUNG_HELD = 'balmung_held'


def _card_arrow_metric(inventory):
    """The measured ▲/▼ readings of this panel, recorded but never acted on.

    True / False is a measured scroll arrow; None means it could not be read.
    The flow already consults them through ``_card_panel_complete`` when it
    decides whether the visible rows are the whole inventory. Copying them
    into ``observed_metric`` lets production verify that reading afterwards;
    it changes no decision.
    """
    return {'more_above': inventory.get('more_above'),
            'more_below': inventory.get('more_below')}


def _note_balmung_stock(mem, month, inventory):
    """Remember a measured バルムンク stock for this month's boss sorties.

    The rare-card sweep shows the whole list over several readings, but the
    boss order may not be the sortie that sweeps. A shown row sets / clears the
    record; a panel that proves the card absent (no ▲/▼ scroll arrow, or
    sandwiched between rows of the ID order) clears it too.
    """
    rows = inventory['rows']
    shown = next((r for r in rows if r['card'] == 'バルムンク'), None)
    if shown is not None:
        if shown['stock'] > 0:
            mem[BALMUNG_HELD] = {'month': month, 'stock': shown['stock']}
        else:
            mem.pop(BALMUNG_HELD, None)
    elif _card_proven_absent('バルムンク', inventory):
        mem.pop(BALMUNG_HELD, None)


def _boss_balmung_generic(mem, order) -> bool:
    """Every chapter's boss order except the live-tested chapter-two kit.

    owner 2026-11-04: ボスへ効く切り札(バルムンクはボス250)を積極的に使う。
    第2話 2-B1 は実プレイで検証済みの専用キット(イッテツーン+バルムンク2)を
    維持し、それ以外の章のボス注文(基礎チャート・調整・波状の追加隊)は
    ``_boss_balmung_kit`` で実在庫のバルムンクを先頭に足す。
    """
    chapter = mem.get('chapter')
    if type(chapter) is not int or not _is_boss_order(order, mem):
        return False
    return not (chapter == 2 and order.get('step') == '2-B1'
                and order.get('target') == chart.boss_castle(2))


def _boss_priority_stock(mem, inventory):
    """Measured boss-candidate stock visible now or proven by this month's sweep."""
    month = mem.get('month') or f"chapter-{mem.get('chapter')}:unknown"
    avail = {}
    if mem.get('rare_scan_month') == month and isinstance(mem.get('card_stock'), dict):
        for card, count in mem['card_stock'].items():
            if isinstance(card, str) and type(count) is int and count > 0:
                avail[card] = count
    # The unselected live panel is fresher than the ledger; a visible zero is a
    # measured zero, while rows outside the four-row window keep their sweep/ledger state.
    for row in inventory.get('rows') or ():
        card = row.get('card')
        count = row.get('stock')
        if isinstance(card, str) and type(count) is int:
            avail[card] = count
    held = mem.get(BALMUNG_HELD)
    if (isinstance(held, dict) and held.get('month') == month
            and type(held.get('stock')) is int and held['stock'] > 0
            and 'バルムンク' not in avail):
        avail['バルムンク'] = held['stock']
    return avail


def _boss_balmung_kit(mem, order, inventory):
    """Freeze the boss carry kit in the unified 15-card priority order.

    The kit is built only from measured stock.  Before the monthly rare sweep
    finishes, hidden rows are not invented from the persistent ledger; visible
    rows and the month's measured バルムンク receipt still count.  Planned cards
    keep slots the stocked priority cards cannot use.  Unlike an ordinary
    sortie, this boss kit is not capped by the enemy-egg card-ID budget.
    """
    step = order['step']
    if (not _is_boss_order(order, mem)
            or (_plan_region(mem).get('orders') or {}).get(step) not in (None, 'pending')
            or (mem.get('rare_card_kit') or {}).get(step) is not None
            or (mem.get('kit_spent') or {}).get(step)
            or (mem.get('card_drop') or {}).get(step)
            or mem.get('picked') or inventory['remaining'] != CARRY_SLOTS):
        return None
    avail = _boss_priority_stock(mem, inventory)
    general = _sortie_general(order, mem)
    priority = reference.boss_carry_priority_cards(avail, general, slots=CARRY_SLOTS)
    if not priority:
        return None
    month = mem.get('month') or f"chapter-{mem.get('chapter')}:unknown"
    panel_complete = inventory.get('more_above') is False and inventory.get('more_below') is False
    if (priority[0] != 'バルムンク' and mem.get('rare_scan_month') != month
            and not panel_complete):
        return None  # finish the bounded sweep before committing below-rank stock
    original = _deploy_cards(order, mem)
    accounted = list(priority)
    planned_rest = []
    for card in original:
        if card in accounted:
            accounted.remove(card)
        else:
            planned_rest.append(card)
    if (mem.get('chapter') == 2 and step == '2-B1'
            and order.get('target') == chart.boss_castle(2)
            and 'イッテツーン' in planned_rest and int(avail.get('イッテツーン') or 0) > 0):
        # Preserve the isolated-tested chapter-two kit's cheap road-protection
        # filler; the priority cards still occupy every earlier slot they can use.
        planned_rest.sort(key=lambda card: card != 'イッテツーン')
    kit = [*priority, *planned_rest][:CARRY_SLOTS]
    if not kit or sorted(kit) == sorted(original):
        return None
    mem.setdefault('rare_card_kit', {})[step] = kit
    mem.pop('rare_scan', None)
    mem.setdefault('strong_card_kit', {}).pop(step, None)
    first = priority[0]
    _record(mem, 'rare_card_kit', **_deploy_context(order, mem), chart_step=step,
            observed_metric={'card': first, 'stock': avail.get(first), 'cards': kit,
                             'priority_cards': priority,
                             'original_cards': original, 'boss': chart.BOSSES.get(mem.get('chapter')),
                             'boss_damage': reference.boss_damage_card(first),
                             'id_sum': sum(CARD_IDS[c] for c in kit),
                             'stocks': {card: avail.get(card) for card in set(kit)},
                             'inventory_evidence': inventory.get('inventory_evidence'),
                             'observed_rows': inventory.get('observed_rows'),
                             **_card_arrow_metric(inventory)},
            reason='未選択の実在庫を統一優先度順に確認したため、ボス注文の携行切り札を優先度順へ揃える')
    return []


def _chapter_two_balmung_inventory(mem, order, inventory):
    """Freeze the isolated-tested boss kit from this unselected live panel.

    g700: one イッテツーン plus two バルムンク, native carried confirmation,
    measured boss entry, first バルムンク selection then enemy HP0 / next
    chapter. The cheap card protects the event cards in road encounters.
    Never infer stock from an old global cache or alter a selected sortie.
    """
    step = order['step']
    priority_actions = _boss_balmung_kit(mem, order, inventory)
    if priority_actions is not None:
        return priority_actions
    if _boss_balmung_generic(mem, order):
        return None
    if (mem.get('chapter') != 2 or step != '2-B1'
            or order.get('target') != chart.boss_castle(2)
            or (_plan_region(mem).get('orders') or {}).get(step) not in (None, 'pending')
            or (mem.get('rare_card_kit') or {}).get(step) is not None
            or (mem.get('kit_spent') or {}).get(step)
            or (mem.get('card_drop') or {}).get(step)):
        return None
    stocks = {r['card']: r['stock'] for r in inventory['rows']}
    if stocks.get('イッテツーン', 0) < 1 or stocks.get('バルムンク', 0) < 2:
        return None
    if inventory['remaining'] in (1, 2):
        # g706's latest stall checkpoint contains one selected chart card.
        # Do not rewrite that partial kit or infer its identity. Back out of
        # both panels, then a new live panel can establish the complete kit.
        actions = _hold_guarded_sortie(mem, order, 'boss_stock_kit_restart',
            '不足した予定札の途中選択を取り消し、実測装備を未選択の一覧から確認し直す',
            {'remaining': inventory['remaining'],
             'visible_stocks': {c: stocks[c] for c in ('イッテツーン', 'バルムンク')}})
        # Keep this already-started boss order ahead of a new field survey.
        # The restart backs out completely before selecting another actor.
        _plan_region(mem)['active'] = step
        mem['boss_stock_restart'] = {'step': step, 'readings': 0}
        return actions
    if mem.get('picked') or inventory['remaining'] != CARRY_SLOTS:
        return None
    original = _deploy_cards(order, mem)
    kit = ['イッテツーン', 'バルムンク', 'バルムンク']
    mem.setdefault('rare_card_kit', {})[step] = kit
    mem.pop('rare_scan', None)
    mem.setdefault('strong_card_kit', {}).pop(step, None)
    _record(mem, 'rare_card_kit', **_deploy_context(order, mem), chart_step=step,
            observed_metric={'card': 'バルムンク', 'stock': stocks['バルムンク'],
                             'cards': kit, 'original_cards': original,
                             'id_sum': sum(CARD_IDS[c] for c in kit),
                             'stocks': {c: stocks[c] for c in set(kit)},
                             'inventory_evidence': inventory['inventory_evidence'],
                             'observed_rows': inventory['observed_rows'],
                             **_card_arrow_metric(inventory)},
            reason='実在庫のイベント札2枚と道中用の安価な札を確認し、第2話ボスの実測装備を携行する')
    return []  # the following observation selects and verifies the actual kit


def _rare_card_inventory(screen, mem, order, inventory):
    """Discover event stock before picking; freeze a positive, measured kit.

    One bounded sweep per month reaches hidden event cards without declaring
    the first four rows a complete inventory. Rewind before normal selection.
    Never change an already picked/in-flight sortie or invent event stock.
    """
    if (mem.get('picked') or inventory['remaining'] == 0
            or order.get('purpose') == 'move'
            or (mem.get('rare_card_kit') or {}).get(order['step']) is not None):
        return None
    month = mem.get('month') or f"chapter-{mem.get('chapter')}:unknown"
    boss_generic = _boss_balmung_generic(mem, order)
    _note_balmung_stock(mem, month, inventory)
    scan_field, scan_key = 'rare_scan_month', month
    scan = mem.get('rare_scan') or {}
    if scan.get('rewind', 0) > 0:
        # Same row batching as the sweep itself: one up per observation cost 52
        # decisions an hour (g1163 2026-11-10 05:3x). The list clamps at the
        # top, and the landing is always re-read before any selection.
        steps = max(1, min(RARE_REWIND_STEPS, int(scan['rewind'])))
        scan['rewind'] -= steps
        if not scan['rewind']:
            mem.pop('rare_scan', None)
        _clear_deploy_holds(mem, order)
        _record(mem, 'sortie_input', **_deploy_context(order, mem),
                screen='card_select', observed_metric={'rare_scan': 'rewind',
                                                       'remaining': scan['rewind'],
                                                       'steps': steps},
                reason='レア札在庫の有限探索後に選択カーソルを戻す')
        return [pad('up') for _ in range(steps)]
    if boss_generic and _boss_balmung_kit(mem, order, inventory) is not None:
        mem[scan_field] = scan_key
        return []                        # バルムンクを確認: 次の観測で選択する
    row = next((r for r in inventory['rows'] if r['card'] == 'キャトルミュー'), None)
    dropped = (mem.get('card_drop') or {}).get(order['step']) or ()
    stock_cattle = int((mem.get('card_stock') or {}).get('キャトルミュー') or 0)
    use_cached_cattle = (
        row is None
        and len(inventory['rows']) == 4
        and stock_cattle > 0
        and 'キャトルミュー' not in dropped
        and not boss_generic
        and not _strict_boss_cards(order, mem)
        and not _card_proven_absent('キャトルミュー', inventory)
    )
    if (not _is_boss_order(order, mem)
            and ((row and row['stock'] > 0) or use_cached_cattle) and inventory['remaining'] > 0):
        original = _deploy_cards(order, mem)
        kit = _cap_card_ids(['キャトルミュー', *[c for c in original if c != 'キャトルミュー']])[:3]
        mem.setdefault('rare_card_kit', {})[order['step']] = kit
        if row is not None:
            # 実パネルでキャトルミューを確認したときだけ当月探索を完了扱いにする
            # (#4882: キャッシュ採用で rare_scan_month を早閉じすると同月のボス出撃で
            # バルムンク探索が走らなくなる)。
            mem[scan_field] = scan_key
        mem.pop('rare_scan', None)
        _record(mem, 'rare_card_kit', **_deploy_context(order, mem), chart_step=order['step'],
                observed_metric={'card': 'キャトルミュー',
                                 'stock': row['stock'] if row else stock_cattle,
                                 'stock_source': 'panel' if row else 'card_stock',
                                 'cards': kit,
                                 'original_cards': original,
                                 'id_sum': sum(CARD_IDS[c] for c in kit),
                                 **_card_arrow_metric(inventory)},
                reason='実在庫と携行枠を確認し、イベント札を1枚携行して活用する')
        return []
    if not isinstance(month, str) or mem.get(scan_field) == scan_key:
        return None
    scan = mem.setdefault('rare_scan', {'step': order['step'], 'presses': 0, 'rows': None})
    if scan['step'] != order['step']:
        mem.pop('rare_scan', None)
        return None
    rows = [r['card'] for r in inventory['rows']]
    at_bottom = inventory['selected_y'] == inventory['rows'][-1]['y']
    if (len(rows) < 4 or scan['presses'] >= RARE_SCAN_LIMIT
            or (at_bottom and scan['rows'] == rows and scan.get('was_bottom'))):
        mem[scan_field] = scan_key
        if scan['presses']:
            scan['rewind'] = scan['presses'] - 1
            if not scan['rewind']:
                mem.pop('rare_scan', None)
            _clear_deploy_holds(mem, order)
            _record(mem, 'sortie_input', **_deploy_context(order, mem),
                    screen='card_select', observed_metric={'rare_scan': 'rewind', 'remaining': scan['rewind']},
                    reason='レア札探索の末尾または上限に達したため選択カーソルを戻す')
            return [pad('up')]
        mem.pop('rare_scan', None)
        return None
    # The list is ID-sorted, so the distance to キャトルミュー is known: send up
    # to four rows per observation instead of one (g1163 2026-11-10 00:38: 34
    # consecutive sortie_input decisions, ~1 minute, for a single monthly
    # sweep). The landing is still read before any selection.
    frames = 1
    target = CARD_IDS.get('キャトルミュー')
    ids = [CARD_IDS.get(name) for name in rows]
    remaining_presses = max(1, RARE_SCAN_LIMIT - int(scan.get('presses') or 0))
    if target is not None and None not in ids and target > max(ids):
        frames = max(1, min((target - max(ids)) // 4 + 1, 4))
    # Owner 2026-11-10 (tests/test_hanjuku_merchant_bargains.py): a jump never
    # spends more than the sweep's remaining press budget.
    frames = min(frames, remaining_presses)
    scan.update(presses=scan['presses'] + frames, rows=rows, was_bottom=at_bottom)
    _clear_deploy_holds(mem, order)
    _record(mem, 'sortie_input', **_deploy_context(order, mem), screen='card_select',
            observed_metric={'rare_scan': 'discover', 'presses': scan['presses'], 'rows': rows,
                             'frames': frames, **_card_arrow_metric(inventory)},
            reason='未選択の実在庫を有限回探索し、隠れたイベント札の有無を確認する')
    return [pad('down') for _ in range(frames)]


def _egg_drop_substitutes(mem, order, present):
    """Substitutes able to drop the measured defender's egg, in list order.

    g1075 2026-10-29 12:58: the K1 retake of リグア sent シャルドネ (max HP 56)
    against ガルバンゾー (30): 86 mod 16 = 6, no stocked card has 卵落 above
    it, ガルバンゾー summoned at HP 13 and シャルドネ fell. The substitute
    was simply the first name in the list (デーメーテール, 49 + 30 -> 15).
    With the same stock リースリング (37 + 30 = 67 -> 3) drops it with
    グリンボー (卵落 4). Only a measured defender that holds an egg counts;
    otherwise the list order is kept (fail-closed).
    """
    enemy = _sortie_defender(mem, order)
    enemy_max = general_max_hp(enemy) if enemy else None
    if (enemy is None or enemy_egg_triggers(enemy).has_egg is not True
            or type(enemy_max) is not int or enemy_max <= 0):
        return []
    stock = mem.get('card_stock') or {}
    cards = [name for name in reference.CARDS
             if int(stock.get(name, 0) or 0) > 0
             and CARD_IDS.get(name, ENEMY_EGG_CARD_ID_SUM) < ENEMY_EGG_CARD_ID_SUM
             and not boss_card_reserved(mem, order, name)]
    able = []
    for general in present:
        ally_max = general_max_hp(general)
        if type(ally_max) is not int or ally_max <= 0:
            continue
        plan = reference.egg_drop_plan(enemy_max, ally_max)
        if reference.egg_droppers(cards, plan['max_hp_sum']):
            able.append(general)
    return able


def _dropper_card_inventory(mem, order, inventory, wanted) -> bool:
    """Reserve one carry slot for an egg-dropper when the defender is measured.

    #1553: 出撃前の画面に対戦相手の表示は無い。判明の根拠はその城での前回戦闘
    パネル (``castle_defenders``、flows.battle が記録) だけなので、未判明の出撃
    は現状どおり (fail-closed)。判明している時だけ、出撃将軍と敵将軍の最大HP
    合計から ``卵落 > (最大HP合計) mod 16`` の札を実在庫から1枚選び、携行枠と
    ID合計48未満を守って加える。予定札は外さず、レア札キットには割り込まない。
    戦闘側 (``battle_egg_plan``) は実測した敵で同じ算出を行い、記録した守備将軍
    と一致しなければこの計画を使わない。強い切り札より先に1枠を確保する。
    """
    step = order['step']
    if order.get('kit_policy') == 'normal_sortie':
        return False                     # 通常キットは selector が卵落としまで計算済み
    if (mem.get('dropper_card_kit') or {}).get(step) is not None:
        return False
    if (mem.get('rare_card_kit') or {}).get(step) is not None:
        return False                     # レア札キットが携行札の主導権を持つ
    # 1枚でも選ぶ前 (予定札の内訳がまだ揃っている時点) だけ決める。
    if mem.get('picked') or inventory['remaining'] - len(wanted) < 1:
        return False                     # 残り枠は予定札で埋まる
    enemy = _sortie_defender(mem, order)
    if enemy is None:
        return False
    enemy_max = general_max_hp(enemy)
    general = _sortie_general(order, mem)
    ally_max = general_max_hp('しゅじんこう' if general == NAME else general)
    if type(enemy_max) is not int or enemy_max <= 0 or type(ally_max) is not int or ally_max <= 0:
        return False
    plan = reference.egg_drop_plan(enemy_max, ally_max)
    stock = mem.get('card_stock') or {}
    used = sum(CARD_IDS[c] for c in wanted)
    candidates = [name for name in reference.CARDS
                  if int(stock.get(name, 0) or 0) > 0
                  and name not in wanted
                  and used + CARD_IDS.get(name, ENEMY_EGG_CARD_ID_SUM) < ENEMY_EGG_CARD_ID_SUM
                  and len(wanted) + 1 <= CARRY_SLOTS
                  and not boss_card_reserved(mem, order, name)]
    droppers = reference.egg_droppers(candidates, plan['max_hp_sum'])
    if not droppers:
        return False
    card = droppers[0]          # 卵落の強い順・同値はIDが小さい札 (reference.egg_droppers)
    mem.setdefault('dropper_card_kit', {})[step] = {
        'card': card, 'defender': enemy, 'defender_evidence': 'castle_defenders',
        'max_hp_sum': plan['max_hp_sum'], 'threshold': plan['threshold']}
    carried = _deploy_cards(order, mem)
    _record(mem, 'dropper_card_kit', **_deploy_context(order, mem), chart_step=step, card=card,
            observed_metric={'stock': int(stock.get(card, 0) or 0), 'planned': list(wanted),
                             'cards': carried, 'id_sum': sum(CARD_IDS[c] for c in carried),
                             'remaining': inventory['remaining'], 'defender': enemy,
                             'defender_evidence': 'castle_defenders',
                             'max_hp_sum': plan['max_hp_sum'], 'threshold': plan['threshold'],
                             **_card_arrow_metric(inventory)},
            reason='実測した守備将軍の最大HPから卵落の閾値を算出し、卵落札を1枠に加えて開幕の卵ディニアルに備える')
    return True


def _strong_card_names(mem, order):
    """The cards a sortie may carry as its strong-card supplement, in carry order.

    Boss and ordinary sorties share ``reference.CARRY_PRIORITY_CARDS``; the
    ordinary side only removes boss-only cards, and static ownership rules keep
    monster-only eggless cards such as バグストーム off generals who cannot
    carry them.
    """
    cards = tuple(reference.CARRY_PRIORITY_CARDS)
    general = _sortie_general(order, mem)
    if not _is_boss_order(order, mem):
        cards = tuple(card for card in cards if card not in reference.BOSS_ONLY_CARDS)
    return tuple(card for card in cards if reference.card_carry_allowed(card, general))


def _strong_card_inventory(mem, order, inventory, wanted) -> bool:
    """Add held strong cards to a sortie that still has carry slots free.

    owner 2026-10-03: 「強い切り札を偶然手に入れている時などは、強い将軍とたたかう
    ときに積極的に利用するようにして下さい」→ 携行はここで決めるが、使うのは
    戦闘で敵が強い将軍と判定されたときだけ (``reference.strong_general``)。

    予定札(チャート/調整)は外さず、追加後も携行札のID合計が48未満を維持する
    (gcgx: 48以上だと敵がエッグを使う)。レア札キットの出撃と残枠なしの出撃には
    追加しない。予定札を落として残枠が増えた後は、携行済みの強い札を残したまま
    追加候補を再評価する(order_start で破棄して次の出撃で選び直す)。
    在庫の根拠は直前に更新された ``card_stock`` の正数だけにする。
    追加した時だけ True を返し、呼び出し側が同じ観測の選択対象を並べ直す
    (予定札が先頭なので、強い切り札は残り枠が空いた時に選ばれる)。
    """
    step = order['step']
    if order.get('kit_policy') == 'normal_sortie':
        return False                     # 通常キットは selector が控除込みで選定済み
    existing = strong_card_kit_cards((mem.get('strong_card_kit') or {}).get(step))
    if (mem.get('rare_card_kit') or {}).get(step) is not None:
        return False                     # レア札キットが携行札の主導権を持つ
    # 選択後でも残枠があれば足す。ID合計には選択済みの札も数える。
    free_slots = inventory['remaining'] - len(wanted)
    if free_slots < 1:
        return False                     # 残り枠は予定札で埋まる
    picked = [card for card in (mem.get('picked') or []) if card in CARD_IDS]
    stock = mem.get('card_stock') or {}
    budget_cards = [*picked, *wanted]
    budget_cards.extend(card for card in existing if card not in budget_cards)
    used = sum(CARD_IDS[c] for c in budget_cards)
    boss = _is_boss_order(order, mem)
    chosen, reserved = [], []
    for name in _strong_card_names(mem, order):
        if len(chosen) >= free_slots:
            break
        if (name in wanted or name in picked or name in chosen or name in existing
                or int(stock.get(name, 0) or 0) <= 0):
            continue
        if not boss and used + CARD_IDS.get(name, ENEMY_EGG_CARD_ID_SUM) >= ENEMY_EGG_CARD_ID_SUM:
            continue
        # Copies the pending base boss kit still needs are not spare (g825).
        if boss_card_reserved(mem, order, name):
            reserved.append(name)
            continue
        chosen.append(name)
        used += CARD_IDS.get(name, 0)
    marker = [mem.get('month'), step, reserved]
    if reserved and mem.get('strong_card_reserved') != marker:
        mem['strong_card_reserved'] = marker
        _record(mem, 'strong_card_reserved_for_boss', **_deploy_context(order, mem), chart_step=step,
                observed_metric={'reserved': reserved,
                                 'stock': {name: stock.get(name) for name in reserved},
                                 'boss_kit': dict((boss_kit(mem) or (None, {}))[1]), 'chosen': list(chosen)},
                reason='ボス注文に必要な枚数しかない切り札は、非ボスの出撃へ強い切り札として足さない')
    if not chosen:
        return False
    combined = [*existing, *chosen]
    mem.setdefault('strong_card_kit', {})[step] = combined[0] if len(combined) == 1 else list(combined)
    carried = _deploy_cards(order, mem)
    _record(mem, 'strong_card_kit', **_deploy_context(order, mem), chart_step=step, card=chosen[0],
            observed_metric={'stock': {name: int(stock.get(name, 0) or 0) for name in chosen},
                             'chosen': list(chosen), 'planned': list(wanted),
                             'cards': carried, 'id_sum': sum(CARD_IDS[c] for c in carried),
                             'remaining': inventory['remaining'],
                             **_card_arrow_metric(inventory)},
            reason='実在庫の強い切り札を空いている携行枠へ順に加え、強い将軍との戦闘で開幕に使う')
    return True


def _drop_card(screen, mem, order, card, inventory):
    """Leave a planned card behind after it stays unselectable (non-boss only).

    A measured panel shows at most four rows, so a card absent from a full
    panel is not proven to be out of stock (it may be scrolled off), but
    holding forever is worse: g401 21:16 an adjusted-chart order wanted
    ダイチスイム and the sortie screen stayed open for minutes. After
    ``CARD_MISS_LIMIT`` readings the card is dropped with evidence; with no
    carry slot left every remaining card is dropped.
    """
    misses = mem.setdefault('card_miss', {})
    key = f"{order['step']}:{card}"
    misses[key] = misses.get(key, 0) + 1
    if misses[key] < CARD_MISS_LIMIT:
        return None
    misses.pop(key, None)
    wanted = _deploy_cards(order, mem)
    for picked in mem.get('picked') or ():
        if picked in wanted:
            wanted.remove(picked)
    # One entry per unselectable copy: with no carry slot left every remaining
    # planned copy goes, otherwise every copy of the missing card does.
    dropped = (list(wanted) if inventory['remaining'] == 0
               else [c for c in wanted if c == card])
    mem.setdefault('card_drop', {}).setdefault(order['step'], []).extend(dropped)
    _clear_deploy_holds(mem, order)
    context = {**_deploy_context(order, mem),
               'deviation_reason': f'{card}を選べないため携行せずに出撃する'}
    _record(mem, 'card_dropped', **context, card=card, dropped=dropped,
            observed_metric={'rows': [[r['card'], r['stock']] for r in inventory['rows']],
                             'remaining': inventory['remaining'],
                             # only the measured absence of both scroll arrows is complete
                             'complete_list': _card_panel_complete(inventory),
                             'readings': CARD_MISS_LIMIT,
                             **_card_arrow_metric(inventory)},
            reason='予定切り札の在庫・携行枠を確認できない状態が続いたため、その札を外して出撃を続ける')
    return []


def _card_proven_absent(card, inventory, *, bottom=False):
    """The readable panel proves this card is out of stock, not scrolled off.

    Rows are listed in card-ID order and depleted cards disappear. A card shown
    with stock 0, missing from a panel that drew neither the ▲ nor the ▼ scroll
    arrow (so nothing is hidden above or below), or whose ID falls between two
    visible rows' IDs cannot be elsewhere in the list. Row count alone is not
    proof: a three-row tail with ▲ is still a window (g1288 23:10:40).
    g825 2-9 (2026-10-17 09:3x): 1-B1 wanted クースカン(13); the panel showed
    ブラッキー/フットバース/ノリウツール(11)/バルムンク(16) and the strict boss
    kit held for good.
    """
    rows = inventory['rows']
    if inventory['remaining'] == 0:
        return False
    shown = next((r for r in rows if r['card'] == card), None)
    if shown is not None:
        return shown['stock'] == 0
    ids = [CARD_IDS.get(r['card']) for r in rows]
    target = CARD_IDS.get(card)
    if target is None or None in ids or ids != sorted(ids):
        return False
    return (_card_panel_complete(inventory) or min(ids) < target < max(ids)
            or (bottom and target > max(ids)))


def _card_scroll_frames(mem, card, inventory):
    """Frames to hold one scroll toward ``card`` (1 = the measured single down).

    The card list is ID-sorted and shows the cards with stock, so the number of
    held cards between the visible edge and the target is the number of rows
    left to scroll. Holding four at once replaces four observations with one
    (g1163 2026-11-09: 68 scrolls in 15 minutes, ~8 per sortie). The landing is
    still read before any selection, and the flow can scroll back up.
    """
    target = CARD_IDS.get(card)
    rows = inventory.get('rows') or []
    ids = [CARD_IDS.get(r['card']) for r in rows]
    if target is None or None in ids or len(rows) != 4:
        return 1
    down = target > max(ids)
    lo, hi = (max(ids), target) if down else (target, min(ids))
    stock = mem.get('card_stock') if isinstance(mem.get('card_stock'), dict) else {}
    between = [c for c, cid in CARD_IDS.items()
               if type(cid) is int and lo < cid < hi and int(stock.get(c, 0) or 0) > 0]
    target_held = int(stock.get(card, 0) or 0) > 0
    if not between and not target_held:
        return 1
    steps = len(between) + (1 if target_held else 0)
    selected_y = inventory.get('selected_y')
    if type(selected_y) is int:
        edge_y = rows[-1]['y'] if down else rows[0]['y']
        if type(edge_y) is int:
            steps += max(0, min(3, abs(edge_y - selected_y) // 16))
    return max(1, min(steps, CARD_SCROLL_HOLD_MAX))


def _lower_card_boundary(mem, order, inventory):
    """The panel shows the list's last row: Down twice left it unchanged.

    The cursor sits on the fourth row, so each Down scrolls when more rows
    exist. g1075 2026-10-29 17:43:00-03: three Downs kept クースカン..
    バグストーム(24), yet マグネガキン(27) and ファバード(31) were never
    proven gone, so every chapter 4 sortie searched for them again.
    """
    rows = inventory['rows']
    last = mem.get('card_scroll_last') or {}
    return (len(rows) == 4 and inventory['remaining'] > 0
            and last.get('step') == order['step'] and last.get('direction') == 'down'
            and last.get('rows') == [[r['card'], r['stock']] for r in rows]
            and inventory['selected_y'] == rows[-1]['y'] == last.get('selected_y')
            and int(last.get('unchanged') or 0) >= 2)


def _upper_card_boundary(mem, order, card, inventory):
    """Prove the top only with two delivered Up inputs and unchanged rows."""
    from ..os_layer.roster import run_identity
    identity = run_identity(mem.get('_run_identity'))
    rows = inventory['rows']
    ids = [CARD_IDS.get(r['card']) for r in rows]
    if (identity is None or len(rows) != 4 or None in ids or ids != sorted(ids)
            or CARD_IDS.get(card) is None or CARD_IDS[card] >= min(ids)
            or inventory['selected_y'] != rows[0]['y'] or inventory['remaining'] <= 0):
        mem.pop('card_upper_boundary', None)
        return False
    scope = {'identity': identity, 'chapter': mem.get('chapter'), 'step': order['step'],
             'card': card, 'rows': [[r['card'], r['stock']] for r in rows],
             'remaining': inventory['remaining']}
    state = mem.get('card_upper_boundary')
    if not isinstance(state, dict) or state.get('scope') != scope:
        state = mem['card_upper_boundary'] = {'scope': scope, 'confirmed': 0}
    receipt = mem.get('_card_scroll_input') or {}
    trace = state.get('request_trace')
    if trace and receipt.get('request_trace') == trace and receipt.get('up_inputs') == 1:
        count = state.get('confirmed', 0)
        state['confirmed'] = min(2, count + 1) if type(count) is int and 0 <= count <= 2 else 0
        state.pop('request_trace', None)
        state.pop('await_input', None)
        if state['confirmed'] == 2:
            _record(mem, 'card_upper_boundary_verified', chart_step=order['step'], card=card,
                    observed_metric={'rows': scope['rows'], 'delivered_up_inputs': 2,
                                     **_card_arrow_metric(inventory)},
                    reason='一覧先頭で上入力を2回送っても同じ実在庫のため、この札は上に存在しない')
    return state.get('confirmed') == 2


def _actor_name_slip(observed, selected):
    """An unreadable-by-one-character OCR slip of the intended actor.

    The sortie screen prints the general's name; OCR read ポセイドン as
    ホセイドン and ポ??ドン (g1163 2026-11-10 01:09-01:30: every ポセイドン
    sortie was cancelled after three "unconfirmed" reads). The observed text is
    not a known general, so a single mismatching character is a read error, not
    a different actor.
    """
    if not isinstance(observed, str) or not isinstance(selected, str):
        return False
    if len(observed) != len(selected) or len(selected) < 3:
        return False
    if general_max_hp(observed) is not None:
        return False          # a real general: never treat it as a slip
    mismatches = 0
    known = 0
    for a, b in zip(observed, selected):
        if a == UNKNOWN:
            continue
        known += 1
        if a != b:
            mismatches += 1
    if known >= 3 and mismatches <= 1:
        return True
    # A short name with most of its characters unread (キール read as キ??)
    # still names the intended general when every readable character matches in
    # place and no other known general fits: g1163 2026-11-10 02:1x cancelled
    # every キール sortie this way.
    return known >= 1 and mismatches == 0 and len(selected) >= 3


def _selected_actor_guard(screen, mem, order):
    """A runtime sortie must show its actual named actor before confirmation.

    x16/80 y31 is the existing measured field/sortie status layout. A planned
    A on the list can miss; its stored name alone never authorizes card or
    departure confirmation. Untagged legacy calls acquire no scoped receipt.
    """
    from ..os_layer.roster import run_identity
    scoped = run_identity(mem.get('_run_identity')) is not None
    selected = (_sortie_general(order, mem) if scoped else
                (_plan_region(mem).get('sortie_general') or {}).get(order['step']))
    if (order.get('source_probe') is True and (not selected or selected == NAME)
            and not (selected == NAME and order.get('corridor') is True and order.get('purpose') == 'move')):
        (_plan_region(mem).get('general_override') or {}).pop(order['step'], None)
        (mem.get('sortie_actor_miss') or {}).pop(order['step'], None)
        return _hold_guarded_sortie(mem, order, 'sortie_actor_unconfirmed',
            '実一覧で選んだ将軍の証拠がないため配置確認の出撃を取り消す',
            {'selected': selected, 'observed': None, 'screen': screen.kind})
    row = next((line for line in screen.lines if line.y == 31), None)
    name = row.span(16, 80).strip() if row else None
    hero_panel_forbidden = (name == NAME and order.get('purpose') != 'move'
                            and not _is_boss_order(order, mem)
                            and not hero_attack_sortie_allowed(order, mem))
    if (not scoped and not hero_panel_forbidden
            and (order['general'] != NAME and order.get('source_probe') is not True and not _is_boss_order(order, mem)
                 or not selected or selected == NAME)):
        return None
    # The name itself is the strong evidence. A readable name that equals the
    # intended actor is accepted even when the しょうぐん menu label is not at
    # its measured columns: the label drifts with the frame's layout while the
    # name stays the actor (g1163 2026-11-10 01:0x: 7 sorties an hour were
    # cancelled after three label misses).
    if hero_panel_forbidden:
        (_plan_region(mem).get('general_override') or {}).pop(order['step'], None)
        (mem.get('sortie_actor_miss') or {}).pop(order['step'], None)
        return _hold_guarded_sortie(mem, order, 'hero_sortie_forbidden',
            'この章では主人公の攻撃出撃が禁止されているため実画面の主人公を取り消す',
            {'selected': selected, 'observed': name, 'screen': screen.kind,
             'hero_forbidden': True, 'chapter': mem.get('chapter')})
    if not row or not name:
        misses = mem.setdefault('sortie_actor_miss', {})
        misses[order['step']] = misses.get(order['step'], 0) + 1
        if misses[order['step']] < 3:
            return _hold_deploy(screen, mem, order, '代役の出撃画面の本人名を読めないため保留')
        reason = '代役の出撃画面の本人名を3回で確認できず出撃を取り消す'
    elif name == selected:
        # The name is the actor; the menu label and its columns may drift.
        (mem.get('sortie_actor_miss') or {}).pop(order['step'], None)
        return None
    elif _actor_name_slip(name, selected):
        # OCR read ポセイドン as ホセイドン or ポ??ドン; the readable characters
        # still name the intended general, so the sortie is not cancelled
        # (g1163 2026-11-10 01:19-01:46: fifteen retries of this one sortie).
        (mem.get('sortie_actor_miss') or {}).pop(order['step'], None)
        _record(mem, 'sortie_actor_ocr_slip', **_deploy_context(order, mem),
                observed=name, screen=screen.kind,
                reason=f'出撃画面の将軍名{name}を{selected}の読み違いとして扱う')
        return None
    elif (isinstance(selected, str) and selected and selected != NAME and name != NAME
          and general_max_hp(name) is not None
          and not chart.is_boss_castle(order.get('target'))
          and not _strict_boss_cards(order, mem)):
        # Owner 2026-11-10: for an ordinary castle a different general may
        # depart in place of the planned one. Boss sorties keep the strict
        # check (their card kit and cancellation budget belong to the plan).
        # P1 (#3864) migrated sortie_general into the plan region; writing to
        # the legacy flat key here would let migrate_legacy_state replace the
        # whole plan dict and drop other steps' cached actors (#3918).
        _plan_region(mem).setdefault('sortie_general', {})[order['step']] = name
        (_plan_region(mem).get('general_override') or {}).pop(order['step'], None)
        (mem.get('sortie_actor_miss') or {}).pop(order['step'], None)
        _record(mem, 'sortie_actor_substituted', **_deploy_context(order, mem),
                observed=name, screen=screen.kind,
                reason=f'計画の{selected}に代わり実画面の{name}を出撃させる（オーナー指示の代替出撃）')
        return None
    else:
        # A readable, different actor cancels at once: the planned substitute
        # must never be relabelled onto whoever the panel shows (the hero
        # included). Only an *unreadable* name earns the three holds above.
        reason = f'選択予定の{selected}と実画面の{name}が違うため出撃を取り消す'
    (_plan_region(mem).get('general_override') or {}).pop(order['step'], None)
    (mem.get('sortie_actor_miss') or {}).pop(order['step'], None)
    return _hold_guarded_sortie(mem, order, 'sortie_actor_unconfirmed', reason,
                               {'selected': selected, 'observed': name, 'screen': screen.kind})


def _deploy_context(order, mem, *, expected_metric=None):
    general = _sortie_general(order, mem)
    context = {'general': general, 'planned_general': order['general'],
            'expected_metric': expected_metric,
            'strategy_variant': 'substitute_general' if general != order['general'] else mem.get('variant', 'chart'),
            'deviation_reason': (f"計画の{order['general']}に代わり{general}を出撃させる"
                                 if general != order['general'] else None)}
    retry = (mem.get('retry_context') or {}).get(order['step'])
    if retry:
        context.update(strategy_variant=retry.get('strategy_variant', 'retry_with_opening_cards'),
                       deviation_reason=retry.get('deviation_reason'),
                       expected_metric=retry.get('expected_metric'))
    rare_kit = (mem.get('rare_card_kit') or {}).get(order['step'])
    if rare_kit and 'キャトルミュー' in rare_kit:
        context.update(strategy_variant='rare_cattlemyu',
                       deviation_reason='実在庫のキャトルミューを活用するため携行札を変更')
    elif rare_kit and 'バルムンク' in rare_kit:
        context.update(strategy_variant='rare_balmung_boss',
                       deviation_reason=('実在庫のバルムンクを第2話ボスの実測装備として携行'
                                          if mem.get('chapter') == 2 else
                                          '実在庫のバルムンク(ボス250)をボス注文の先頭に携行して積極的に使う'))
    return context


def _clear_deploy_holds(mem, order):
    """Real progress restarts the consecutive unclassified-screen budget."""
    (_flow(mem).get('deploy_holds') or {}).pop(order['step'], None)
    (mem.get('general_list_hold') or {}).pop(order['step'], None)


def _deploy_input(screen, mem, order, actions, reason):
    # A real input is progress: the unclassified-screen budget is consecutive,
    # not a cumulative tax on a long but advancing card/general selection.
    _clear_deploy_holds(mem, order)
    # Retry navigation used to have no decision record, losing its context in
    # action_plan. Ordinary first-attempt records retain their existing shape.
    if (mem.get('retry_context') or {}).get(order['step']):
        _record(mem, 'sortie_input', **_deploy_context(order, mem), screen=screen.kind,
                observed_metric={'planned_buttons': [a.get('buttons') for a in actions]},
                reason=reason)
    return actions


DEPLOY_HOLD_LIMIT = 6   # consecutive unclassified sortie screens before cancelling


def _empty_kit_blocks_departure(want, carried):
    """Whether a readable confirm shows no cards while the plan names some.

    docich#5353: the plan names cards but the measured panel shows none.
    docich#5914 (owner 2026-12-01): only the strict base-chart boss kit still
    cancels on this (its cards are bought back by the month plan); every other
    order departs with the measured kit — empty included — instead of
    cancelling for an unconfirmed plan. A partial mismatch (some cards
    carried) keeps the existing approve path either way.
    """
    return bool(want) and carried == []


def _hold_deploy(screen, mem, order, reason, *, card=None, carried=None, hold_variant=None,
                 extra_metric=None, caller_bounded=False):
    context = _deploy_context(order, mem, expected_metric={'cards': _deploy_cards(order, mem)})
    # docich#4715: an unclassified sortie screen held forever — the live run sat
    # on `field hold` (map_target) for many minutes with months passing and no
    # sortie. Count the holds per step and cancel like the general-list path
    # does once the budget is spent, so the plan can move on.
    holds = _flow(mem).setdefault('deploy_holds', {})
    count = int(holds.get(order['step']) or 0) + 1
    holds[order['step']] = count
    if not caller_bounded and count > DEPLOY_HOLD_LIMIT:
        holds.pop(order['step'], None)
        context.update(observed_metric={'hold_count': count, 'screen': screen.kind})
        _note_general_select_strike(mem, order)
        return _hold_guarded_sortie(mem, order, 'sortie_hold_abandoned',
                                    '出撃画面を分類できないまま保留上限に達したため取り消す',
                                    {'hold_count': count, 'screen': screen.kind})
    if not (mem.get('retry_context') or {}).get(order['step']):
        context.update(strategy_variant='sortie_cards_unclassified' if screen.kind == 'sortie_confirm'
                       else 'sortie_menu_unclassified', deviation_reason=reason)
    observed = {'hand': screen.hand,
                # OCR yield: live frames can render with no
                # readable text at all (g1163 2026-11-10 04:39:
                # 299x224 frames parsed to ''), so the held screen
                # records how much text it actually produced.
                'text_len': len(getattr(screen, 'text', '') or ''),
                'candidates': [{'x': x, 'y': y, 'text': w[:80]} for x, y, w in _options(screen)[:32]],
                'carried_cards_read': carried, 'confirmation': 'unclassified',
                'hold_variant': hold_variant}
    if extra_metric:
        observed.update(extra_metric)
    if screen.kind == 'general_list':
        _mark_general_select_hold(mem, order)
    _record(mem, 'situation_held', **context, screen=screen.kind, card=card,
            observed_metric=observed,
            reason=reason)
    return []



GENERAL_LIST_HOLD_LIMIT = 4
GENERAL_LIST_SCAN_RECOVERY_AFTER = 3   # strict failures before scan-backed narrowing
STRICT_FAILURE_RECORD_LIMIT = 6
# Selection-loop guard (owner 2026-11-29): a general-list selection had no counter that
# noticed "A was pressed and the same list/name came back" or "the cursor
# ping-pongs between two rows". The roster walk, the hold budget and the
# absence counter all stayed quiet, so the flow could keep pressing forever.
# One logical order gets 4 simultaneous watches (oldest evicted), and a watch
# dies with its order or after this many quiet ticks.
GENERAL_SELECT_WATCH_LIMIT = 4
GENERAL_SELECT_STALE_TICKS = 600
GENERAL_SELECT_CONFIRM_MISS_LIMIT = 3
GENERAL_SELECT_TARGET_SWITCH_LIMIT = 4
GENERAL_SELECT_DIRECTION_FLIP_LIMIT = 4
# A normal walk is at most _scan_press_limit() down presses + the 8-press list
# hold budget + 16 rows moved one press at a time, so this margin never cuts a
# legitimate read.
GENERAL_SELECT_OBSERVATION_MARGIN = 16
# The watch survives a cancelled sortie's window, so a different finite wait
# (boss companion, hold budget) can end one visit and start the next minutes
# later. Counters describe one continuous stay on the list: observations more
# than this many ticks apart begin a new visit.
GENERAL_SELECT_VISIT_GAP_TICKS = 2
# If a visit ends with an unmatched A and the same logical sortie comes back
# as another visit, that A did not move the list. Other finite waits (a
# companion hold, an unreadable frame) are not counted here. The A receipt is
# kept on the watch (``visit_sent_a``) so a hold that arrives *after* the A
# still counts: overwriting ``last_action`` with the hold no longer hides it.
GENERAL_SELECT_UNCONFIRMED_VISIT_LIMIT = 4
# Selection-loop strikes (owner 2026-12-01). Each budget above is finite per
# attempt, but a rebuilt plan re-issues the same logical sortie with fresh
# counters, so a full counter could revive again and again inside one chapter.
# One logical selection keeps a strike count across those re-issues; two or
# more strikes arm a bounded backoff before that selection may run again. The
# count is cleared by a proven selection (cards/confirm), a confirmed launch or
# the chapter change -- it never stops the sortie permanently.
GENERAL_SELECT_STRIKE_LIMIT = 16
GENERAL_SELECT_BACKOFF_TICKS = {2: 600, 3: 1200}
GENERAL_SELECT_BACKOFF_MAX_TICKS = 2400


def _general_select_logical(order, mem):
    """The retry guard's cross-step identity, or None when it has none."""
    from . import sortie_retry_guard
    return sortie_retry_guard._logical_key(order, mem)


def _general_select_key(order, mem):
    """Logical sortie key for a selection, or the step as its fallback key.

    An A:/I: order whose source/target cannot be read has no cross-step
    identity; keyed by its step it is still bounded (and, because there is no
    equivalent re-issue identity, treated like an on-chart step on the second
    exhausted visit).
    """
    key = _general_select_logical(order, mem)
    if key is None:
        key = str(order.get('step') or '')
    return key or None


def _new_general_select_entry(step, chapter, tick):
    return {'step': step, 'chapter': chapter, 'obs': 0, 'confirm_miss': 0,
            'target_switches': 0, 'direction_flips': 0, 'unconfirmed_visits': 0,
            'a_streak': 0, 'last_action': None, 'visit_sent_a': False,
            'cards_seen': False,
            'last_target': None, 'last_cursor': None, 'last_cursor_y': None,
            'last_dir': None, 'roster_size': None, 'target_slot': None,
            'first_tick': tick, 'last_tick': tick, 'state': 'watching',
            'visit_closed': False, 'limit': None}


def _general_select_int(value, default=0):
    """A stored counter as an int; a corrupted legacy row must not raise."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _general_select_backoff_ticks(strikes):
    """The bounded wait a strike count earns; one strike still tries at once."""
    count = _general_select_int(strikes)
    if count < 2:
        return 0
    if count >= 4:
        return GENERAL_SELECT_BACKOFF_MAX_TICKS
    return GENERAL_SELECT_BACKOFF_TICKS[count]


def _general_select_strike_table(mem):
    """The chapter-scoped strike table, with stale-chapter rows dropped."""
    table = mem.get('general_select_strikes')
    if not isinstance(table, dict):
        mem['general_select_strikes'] = table = {}
        return table
    chapter = mem.get('chapter')
    for key, entry in list(table.items()):
        if not isinstance(entry, dict) or entry.get('chapter') != chapter:
            table.pop(key, None)
    return table


def _prune_general_select_strikes(table):
    """Cap the table; the oldest failed selection loses its row first."""
    if len(table) > GENERAL_SELECT_STRIKE_LIMIT:
        oldest = sorted(table, key=lambda k: _general_select_int(
            table[k].get('tick') if isinstance(table.get(k), dict) else 0))
        for key in oldest[:len(table) - GENERAL_SELECT_STRIKE_LIMIT]:
            table.pop(key, None)


def _note_general_select_strike(mem, order):
    """Count one failed selection attempt for this logical sortie.

    Called from the bounded evidence sites only (budget exhausted, hold limit,
    abandoned sortie screen, absent boss), so a normal walk that fails once
    earns a strike but is not gated (one strike waits zero ticks).
    """
    key = _general_select_key(order, mem)
    if key is None:
        return 0
    table = _general_select_strike_table(mem)
    entry = table.get(key)
    if not isinstance(entry, dict):
        entry = {'count': 0, 'tick': 0, 'chapter': mem.get('chapter')}
    entry['count'] = max(0, _general_select_int(entry.get('count'))) + 1
    entry['tick'] = _general_select_int(mem.get('tick'))
    entry['chapter'] = mem.get('chapter')
    table[key] = entry
    _prune_general_select_strikes(table)
    wait = _general_select_backoff_ticks(entry['count'])
    if wait:
        # Once per (key, count): the row is rewritten only when the strike
        # count moves, so this is the arming of the next wait, not a per-tick
        # "still waiting" log.
        _record(mem, 'sortie_select_backoff', chart_step=order.get('step'),
                source=_source(order, mem), target=order.get('target'),
                observed_metric={'key': key, 'strikes': entry['count'],
                                 'wait_ticks': wait},
                reason='同じ論理出撃の将軍選択が繰り返し失敗したため、上限付きの待機後にだけ再試行する')
    return entry['count']


def _clear_general_select_strikes_by_key(mem, key):
    table = mem.get('general_select_strikes')
    if isinstance(table, dict) and key is not None:
        table.pop(key, None)


def _clear_general_select_strikes(mem, order):
    """A proven selection/launch ends the strike episode for its sortie."""
    _clear_general_select_strikes_by_key(mem, _general_select_key(order, mem))


def _general_select_backoff(order, mem):
    """(strikes, wait_ticks, remaining_ticks) for this logical sortie.

    ``remaining_ticks`` is > 0 while the selection must not be retried. It is
    measured from the last strike and the wait is capped, so an order never
    stops forever. A clock that went backwards (a restore or a lost tick) is
    treated as the wait being over instead of restarting it, so the wait can
    never exceed the schedule.
    """
    key = _general_select_key(order, mem)
    table = mem.get('general_select_strikes')
    entry = table.get(key) if key is not None and isinstance(table, dict) else None
    if not isinstance(entry, dict) or entry.get('chapter') != mem.get('chapter'):
        return 0, 0, 0
    count = max(0, _general_select_int(entry.get('count')))
    wait = _general_select_backoff_ticks(count)
    if not wait:
        return count, 0, 0
    last = entry.get('tick')
    elapsed = (_general_select_int(mem.get('tick')) - last
               if type(last) is int else wait)
    if elapsed < 0:
        # A restored/regressed clock (or a lost tick) is read as "the wait is
        # over" instead of restarting it: the wait can never grow past the
        # capped schedule and a backward clock does not hold the order longer
        # than a forward one would.
        return count, wait, 0
    return count, wait, min(wait, max(0, wait - elapsed))


def _general_select_backoff_active(order, mem):
    return _general_select_backoff(order, mem)[2] > 0


def _selection_cursor(screen):
    """The cursor, or None for a screen whose hand box is not a 4-tuple.

    Deploy's own readers never produce a malformed hand, but the selection
    budget runs before the last-castle hold and must not turn an unreadable
    synthetic frame into an exception.
    """
    hand = screen.hand
    if not hand or not isinstance(hand, (tuple, list)) or len(hand) != 4:
        return None
    return _current(screen)


def _selection_direction(value):
    """The pad direction in a menu_to/press-run action, if any."""
    if isinstance(value, str) and value in ('up', 'down', 'left', 'right'):
        return value
    actions = value if isinstance(value, list) else [value]
    for action in actions:
        if not isinstance(action, dict) or action.get('type') != 'pad':
            continue
        for name in action.get('buttons') or ():
            if name in ('up', 'down', 'left', 'right'):
                return name
    return None


def _prune_general_select_watch(mem):
    """Drop finished/stale/chapter-changed watches and cap the table at four."""
    watch = mem.get('general_select_watch')
    if not isinstance(watch, dict):
        mem['general_select_watch'] = watch = {}
        return watch
    orders = _plan_region(mem).get('orders') or {}
    tick = int(mem.get('tick') or 0)
    chapter = mem.get('chapter')
    for key, entry in list(watch.items()):
        if not isinstance(entry, dict) or not entry.get('step'):
            watch.pop(key, None)
            continue
        status = orders.get(entry['step'])
        if status in ('launched', 'launched_unconfirmed', 'done'):
            watch.pop(key, None)
            # A confirmed launch (or a settled order) ends the selection
            # episode; an unconfirmed one keeps its strikes until the launch
            # is proven either way.
            if status in ('launched', 'done'):
                _clear_general_select_strikes_by_key(mem, key)
            continue
        last = entry.get('last_tick')
        if (entry.get('chapter') != chapter or type(last) is not int
                or tick - last >= GENERAL_SELECT_STALE_TICKS):
            watch.pop(key, None)
    if len(watch) > GENERAL_SELECT_WATCH_LIMIT:
        oldest = sorted(watch, key=lambda k: int(watch[k].get('last_tick') or 0))
        for key in oldest[:len(watch) - GENERAL_SELECT_WATCH_LIMIT]:
            watch.pop(key, None)
    return watch


def _general_select_budget(screen, mem, order):
    """Bounded evidence that this general-list selection is not progressing.

    Returns backout actions once the same logical order has spent its
    observation/confirm/switch/flip budget, else None. The watch (not this
    function) carries the counters across steps re-issued under another A:
    prefix, because the key is the sortie's logical identity.
    """
    step = order.get('step')
    watch = _prune_general_select_watch(mem)
    status = (_plan_region(mem).get('orders') or {}).get(step)
    if status in ('launched', 'launched_unconfirmed', 'done'):
        return None
    if order.get('roster_probe') is True:
        return None
    key = _general_select_key(order, mem)
    if key is None:
        return None
    tick = int(mem.get('tick') or 0)
    chapter = mem.get('chapter')
    logical = _general_select_logical(order, mem)
    entry = watch.get(key)
    if not isinstance(entry, dict) or entry.get('chapter') != chapter:
        entry = _new_general_select_entry(step, chapter, tick)
        watch[key] = entry
        if len(watch) > GENERAL_SELECT_WATCH_LIMIT:
            _prune_general_select_watch(mem)
    else:
        # A rebuilt plan re-issues the same logical sortie under a new A:/I:
        # step; the counters must survive that (only the cleanup key moves).
        entry['step'] = step
        if entry.get('state') == 'exhausted':
            if logical is None:
                # No cross-step identity (an on-chart step, or an A:/I: step
                # whose source/target is unreadable): the same list came back
                # after the backout, so finish it instead of looping again.
                _finish_order(mem, 'failed',
                              deviation_reason='将軍選択の打ち切り後も同じ出撃一覧へ戻った',
                              observed_metric={'obs': int(entry.get('obs') or 0),
                                               'confirm_miss': int(entry.get('confirm_miss') or 0),
                                               'target_switches': int(entry.get('target_switches') or 0),
                                               'direction_flips': int(entry.get('direction_flips') or 0)},
                              source=_source(order, mem),
                              reason='将軍一覧の選択を打ち切った後も同じ注文で一覧に戻ったため出撃を取り消す')
                watch.pop(key, None)
                return [pad('b'), pad('b')]
            # An A:/I: step only reaches deploy again after _ready passed, i.e.
            # the world fingerprint that caused the backout changed (the retry
            # guard released it). Reusing the exhausted counters would back the
            # fresh attempt out on its first observation, so start it clean.
            entry = _new_general_select_entry(step, chapter, tick)
            watch[key] = entry
        else:
            last_tick = entry.get('last_tick')
            gap = tick - last_tick if type(last_tick) is int else None
            # Our own B,B closed the list. The next observation is a new visit
            # even when it lands two ticks later (one B lost, castle_menu ->
            # list immediately): otherwise the per-visit counters keep adding
            # up and the selection budget fires before the finite companion
            # wait it is supposed to leave alone can time out.
            closed = entry.get('visit_closed') is True
            entry['visit_closed'] = False
            if closed or gap is None or gap > GENERAL_SELECT_VISIT_GAP_TICKS:
                # A different wait ended the previous stay on this list (a
                # companion hold, an unreadable frame, a battle detour). The
                # per-visit counters start over; only an A that never moved
                # the list is carried as a separate, bounded visit count. A
                # card/confirm screen clears that too (see the transition
                # note in deploy_step). The A receipt survives a later hold
                # (``visit_sent_a``), so a hold that overwrote last_action
                # cannot hide an A that never moved the list.
                if entry.get('last_action') == 'a' or entry.get('visit_sent_a'):
                    entry['unconfirmed_visits'] = int(entry.get('unconfirmed_visits') or 0) + 1
                entry.update(obs=0, confirm_miss=0, target_switches=0,
                             direction_flips=0, a_streak=0, first_tick=tick,
                             last_action=None, visit_sent_a=False,
                             last_target=None, last_cursor=None,
                             last_cursor_y=None, last_dir=None)
    # A list observation is a fresh look at the list: the next card/confirm
    # screen really is the transition off it. Card/confirm holds that repeat
    # without coming back through the list must not re-arm the clear (see
    # ``_note_general_select_transition``).
    entry['cards_seen'] = False
    cur = _selection_cursor(screen)
    cur_name = cur[2] if cur and cur[2] else None
    # The walked roster keeps names the window no longer shows; comparing its
    # order is what tells a scroll (the cursor stays on the same row while the
    # names move) from a reversal. Visible rows are the fallback.
    roster = _listed_generals(screen, mem, order)
    roster_size = len(roster) if isinstance(roster, list) else None
    target_slot = (roster.index(cur_name)
                   if roster_size is not None and cur_name in roster else None)
    obs = int(entry.get('obs') or 0) + 1
    confirm_miss = int(entry.get('confirm_miss') or 0)
    switches = int(entry.get('target_switches') or 0)
    flips = int(entry.get('direction_flips') or 0)
    a_streak = int(entry.get('a_streak') or 0)
    previous = entry.get('last_action')
    previous_target = entry.get('last_target')
    previous_dir = entry.get('last_dir')
    previous_name = entry.get('last_cursor')
    if previous == 'a' and cur_name:
        a_streak += 1
        if previous_target and cur_name == previous_target:
            # The first observation after A is the list's transition fade; the
            # list only counts as stuck from the second unchanged observation.
            if a_streak >= 2:
                confirm_miss += 1
        elif previous_target and cur_name != previous_target:
            # A landed on one name and the cursor is now on another: the
            # confirm did not stick.
            switches += 1
            flips = 0
            a_streak = 0
    else:
        a_streak = 0
        if previous == 'move' and cur_name and previous_dir:
            reverted = False
            if (isinstance(roster, list) and previous_name in roster
                    and cur_name in roster):
                delta = roster.index(cur_name) - roster.index(previous_name)
                reverted = ((previous_dir == 'down' and delta < 0)
                            or (previous_dir == 'up' and delta > 0))
            # A lost input leaves the cursor where it was (delta 0) and is not
            # a reversal; the observation limit covers a truly stuck list.
            if reverted:
                switches += 1
                flips = 0
    limit = (_scan_press_limit(mem) + GENERAL_LIST_HOLD_LIMIT
             + GENERAL_SELECT_OBSERVATION_MARGIN)
    entry.update(obs=obs, limit=limit, roster_size=roster_size,
                 target_slot=target_slot, target_switches=switches,
                 direction_flips=flips, confirm_miss=confirm_miss,
                 a_streak=a_streak, last_tick=tick)
    unconfirmed_visits = int(entry.get('unconfirmed_visits') or 0)
    reason = None
    if obs > limit:
        reason = '同じ将軍一覧で観測上限に達した'
    elif unconfirmed_visits >= GENERAL_SELECT_UNCONFIRMED_VISIT_LIMIT:
        reason = 'Aを送った来訪が一覧の遷移に至らないまま繰り返されている'
    elif confirm_miss >= GENERAL_SELECT_CONFIRM_MISS_LIMIT:
        reason = '同じ将軍へAを送っても一覧が遷移しない'
    elif switches >= GENERAL_SELECT_TARGET_SWITCH_LIMIT:
        reason = '将軍一覧のカーソルが選択対象の間で切り替わり続ける'
    elif flips >= GENERAL_SELECT_DIRECTION_FLIP_LIMIT:
        reason = '同じ選択対象のままカーソル方向が反転し続ける'
    if reason is None:
        return None
    entry['state'] = 'exhausted'
    _note_general_select_strike(mem, order)
    return _hold_guarded_sortie(
        mem, order, 'general_select_exhausted', reason,
        {'obs': min(obs, 10_000), 'limit': limit,
         'confirm_miss': min(confirm_miss, 1_000),
         'target_switches': min(switches, 1_000),
         'direction_flips': min(flips, 1_000),
         'unconfirmed_visits': min(unconfirmed_visits, 1_000),
         'roster_size': roster_size})


def _note_general_select(screen, mem, order, action, *, target=None, move=None):
    """Record one planned A/move/scan so the next observation can judge it."""
    watch = mem.get('general_select_watch')
    if not isinstance(watch, dict):
        return
    key = _general_select_key(order, mem)
    entry = watch.get(key) if key is not None else None
    if not isinstance(entry, dict):
        return
    cur = _selection_cursor(screen)
    cur_name = cur[2] if cur and cur[2] else None
    cur_y = cur[1] if cur else None
    tick = int(mem.get('tick') or 0)
    if action in ('a', 'move'):
        if target and entry.get('last_target') and target != entry.get('last_target'):
            entry['target_switches'] = int(entry.get('target_switches') or 0) + 1
            entry['direction_flips'] = 0
        if target:
            entry['last_target'] = target
        entry['last_cursor'] = cur_name
        entry['last_cursor_y'] = cur_y
    if action == 'move':
        direction = _selection_direction(move)
        if (direction and entry.get('last_dir') and direction != entry['last_dir']
                and entry.get('last_target') == (target or entry.get('last_target'))):
            entry['direction_flips'] = int(entry.get('direction_flips') or 0) + 1
        entry['last_dir'] = direction
        entry['a_streak'] = 0
    else:
        entry['last_dir'] = None
        if action == 'a':
            # The A receipt outlives a later hold: the cross-visit counter
            # must still know that this stay sent an A at the list.
            entry['visit_sent_a'] = True
        if action in ('scan', 'hold'):
            entry['a_streak'] = 0
        if action == 'scan':
            # A scan is the roster walk, not a selection of the cursor's name.
            # Writing it to last_target made the first planned move after the
            # walk count as a target switch (M2, v1624 review). The cursor is
            # still remembered so the next move can be judged by list order.
            entry['last_cursor'] = cur_name
            entry['last_cursor_y'] = cur_y
    entry['last_action'] = action
    entry['last_tick'] = tick
    entry['cards_seen'] = False


def _close_general_select_visit(mem, order):
    """We ourselves left the list with B,B: the next stay is a new visit.

    A dropped/ignored backout can re-enter the same general list from the
    castle menu two ticks later, which the tick-gap test alone read as the same
    continuous stay. Mark the boundary so per-visit counters restart and a
    finite hold (the boss companion wait) is not cut short by the selection
    budget.
    """
    watch = mem.get('general_select_watch')
    if not isinstance(watch, dict):
        return
    key = _general_select_key(order, mem)
    entry = watch.get(key) if key is not None else None
    if isinstance(entry, dict):
        entry['visit_closed'] = True


def _mark_general_select_hold(mem, order):
    """A hold is not an A that failed to move the list.

    The cross-visit counter only counts stays that ended on an unmatched A.
    Recording the hold keeps a finite wait (a companion hold, an unreadable
    frame) counted as a hold rather than as an A miss. ``visit_sent_a`` is
    deliberately left set: an A sent before the hold still means the next
    visit counts against ``unconfirmed_visits`` if the list never moved.
    """
    watch = mem.get('general_select_watch')
    if not isinstance(watch, dict):
        return
    key = _general_select_key(order, mem)
    entry = watch.get(key) if key is not None else None
    if isinstance(entry, dict) and entry.get('state') != 'exhausted':
        entry.update(last_action='hold', a_streak=0)


def _note_general_select_transition(mem, order):
    """A card/confirm screen proves the last A moved off the list.

    Without this, a normal selection that reaches the cards and later returns
    to the same order's list (a battle detour, a re-entered menu) made the next
    observation count as a confirm miss or target switch, so two normal returns
    alone could exhaust the selection budget (M3, v1624 review).

    Only the list -> cards crossing is a selection success, so only that
    crossing clears the strike count. A card/confirm screen that stays on
    screen (an unreadable confirmation holding for many ticks) keeps its
    strikes; clearing on every observation made the abandoned-hold strike
    reset to one every tick and the backoff unreachable.
    """
    watch = mem.get('general_select_watch')
    key = _general_select_key(order, mem)
    entry = watch.get(key) if isinstance(watch, dict) and key is not None else None
    if isinstance(entry, dict) and entry.get('cards_seen') is not True:
        # Reaching the cards is the proven end of the selection episode: the
        # logical sortie's strike count starts over too.
        _clear_general_select_strikes(mem, order)
    if not isinstance(entry, dict):
        return
    entry.update(confirm_miss=0, target_switches=0, direction_flips=0,
                 unconfirmed_visits=0, a_streak=0, last_action=None,
                 visit_sent_a=False, cards_seen=True,
                 last_target=None, last_cursor=None, last_cursor_y=None,
                 last_dir=None, visit_closed=False)


def _strict_roster_failure_metric(screen, present, visible, *, scan_completed=False):
    """Bounded per-general reasons a strict roster confirmation failed."""
    failures = []
    if present is None:
        failures.append({'general': None, 'condition': 'list_unreadable'})
    else:
        counts = {g: present.count(g) for g in set(present)}
        for general in dict.fromkeys(present):
            if counts[general] > 1:
                failures.append({'general': general, 'condition': 'duplicate'})
            if general in visible and not _general_visible(screen, general):
                failures.append({'general': general, 'condition': 'not_strictly_visible'})
            if general_max_hp('しゅじんこう' if general == NAME else general) is None:
                failures.append({'general': general, 'condition': 'max_hp_unknown'})
    return {'strict_failures': failures[:STRICT_FAILURE_RECORD_LIMIT],
            'strict_failure_count': len(failures),
            'strict_failure_omitted': max(0, len(failures) - STRICT_FAILURE_RECORD_LIMIT),
            'present_count': None if present is None else len(present),
            'visible_count': len(visible),
            'scan_completed': scan_completed}


def _scan_backed_roster(screen, mem, order, visible):
    """A complete walked roster usable as evidence for narrowed confirmation.

    ``limit`` is not completion evidence: it only says the walk was stopped.
    The current page and cursor must still belong to the walked roster, and
    selecting anyone still requires the strict row+cursor check later.
    """
    scan = mem.get('general_list_scan')
    if (not isinstance(scan, dict) or scan.get('step') != order['step']
            or scan.get('castle') != _source(order, mem)
            or scan.get('end') not in {'wrapped', 'stalled'}):
        return None
    names = scan.get('names')
    if (not isinstance(names, list) or not names or len(names) != len(set(names))
            or any(general_max_hp('しゅじんこう' if g == NAME else g) is None for g in names)):
        return None
    if not visible or not set(visible) <= set(names):
        return None
    cur = _current(screen)
    if not cur or cur[2] not in names:
        return None
    return list(names), scan


def _cursor_strictly_confirmed(screen, general):
    """The hand is on the one strictly readable row for ``general``."""
    cur = _current(screen)
    strict = _general_strict_spans(screen, general)
    total = [(x, y) for x, y, w in _options(screen) if x > 100 and w == general]
    return bool(cur and cur[2] == general and len(strict) == 1 and len(total) == 1
                and (cur[0], cur[1]) == strict[0])


def _note_scan_backed_recovery(screen, mem, order, scan, failure_metric):
    """Record the first use of a completed scan as narrowed evidence."""
    step = order['step']
    notes = mem.setdefault('general_list_scan_recovery', {})
    if step in notes:
        return
    notes[step] = {'castle': _source(order, mem), 'tick': int(mem.get('tick') or 0)}
    names = list(scan.get('names') or [])
    _record(mem, 'general_list_scan_recovery', **_deploy_context(order, mem), screen=screen.kind,
            observed_metric={**failure_metric,
                             'scan_end': scan.get('end'), 'scan_presses': scan.get('presses'),
                             'scan_general_count': len(names), 'scan_generals': names[:12]},
            reason='走査完了済みの名簿を証拠に、厳密確認を選択本人の行とカーソルへ絞って出撃を回復する')


def _hold_general_list_bounded(screen, mem, order, reason, variant, extra_metric=None):
    """Fail a stuck general-list selection before the 60-tick menu watchdog."""
    step = order['step']
    holds = mem.setdefault('general_list_hold', {})
    holds[step] = holds.get(step, 0) + 1
    metric = {'hold_variant': variant}
    if extra_metric:
        metric.update(extra_metric)
    if holds[step] >= GENERAL_LIST_HOLD_LIMIT:
        count = holds.pop(step)
        (mem.get('target_cancel') or {}).pop(step, None)
        metric['hold_count'] = count
        _note_general_select_strike(mem, order)
        _record(mem, 'general_list_hold_exhausted',
                **_deploy_context(order, mem), screen=screen.kind,
                observed_metric=metric,
                reason=reason)
        _finish_order(mem, 'failed', deviation_reason=reason,
                      observed_metric=dict(metric),
                      source=_source(order, mem),
                      reason='将軍一覧の停滞上限に達したため出撃指示を取り消す')
        _close_general_select_visit(mem, order)
        return [pad('b'), pad('b')]
    return _hold_deploy(screen, mem, order, reason, hold_variant=variant, extra_metric=extra_metric)


def _hold_boss_card_selection(screen, mem, order, reason, *, card=None):
    """A strict kit forbids an unverified departure, not bounded cancellation."""
    from ..os_layer.roster import run_identity
    scope = {'identity': run_identity(mem.get('_run_identity')), 'chapter': mem.get('chapter')}
    waits = mem.get('boss_card_hold')
    old_scope = mem.get('boss_card_hold_scope')
    if waits is None or old_scope is not None and old_scope != scope:
        waits = mem['boss_card_hold'] = {}
    mem['boss_card_hold_scope'] = scope
    old = waits.get(order['step'], 0) if isinstance(waits, dict) else None
    reads = min(CARD_UNREADABLE_LIMIT, old + 1) if type(old) is int and old >= 0 else CARD_UNREADABLE_LIMIT
    if isinstance(waits, dict):
        waits[order['step']] = reads
    if reads < CARD_UNREADABLE_LIMIT:
        return _hold_deploy(screen, mem, order, reason, card=card, caller_bounded=True)
    actions = _hold_guarded_sortie(mem, order, 'boss_card_selection_unconfirmed',
        '必須切り札の実一覧・在庫・携行余枠を有限観測で確認できず、装備条件を変えず出撃を取り消す',
        {'screen': screen.kind, 'readings': reads, 'required_cards': _deploy_cards(order, mem),
         'card': card, 'departure': 'unconfirmed'})
    mem['boss_stock_restart'] = {'step': order['step'], 'readings': 0, 'cancel_only': True,
                                 'identity': scope['identity']}
    return actions


def _move_general_pick(screen, mem, order):
    """Pick the general a move sends: the planned one, never the donor's last.

    A garrison rotation names the general that should thicken the castle near
    the enemy (replan picks the strongest spare) and writes that name into the
    order, so the sortie honours it when the general is selectable from this
    castle. The head of the list stays the fallback for an order that carries
    no usable name: the MOVE_ANY_GENERAL sentinel, the hero, a general already
    on the road, or one that is not here any more.
    g1139 2026-11-06 21:16: a thickening move to ジュメルズ named ゼウス
    (HP 85) and the list head セルリアク (HP 32) went instead; ジュメルズ fell
    seven minutes later.
    """
    present = _listed_generals(screen, mem, order)
    if present is None:
        return _hold_deploy(screen, mem, order, '移動元の将軍一覧を読めないため保留')
    # Chapter 9 may empty a rear castle and walks the hero forward too
    # (owner 2026-11-09 / 2026-11-11). The boss-only consolidation is the
    # separate bounded exception minted by the mechanical plan (#5769).
    road_walk = chart.guard_free(mem.get('chapter'))
    corridor_walk = chart.corridor_march(mem.get('chapter'))
    busy = _en_route(mem)[0]
    if corridor_walk:
        # A chapter-9 leg takes about 200 ticks but counts as marching for
        # 800: a name standing in the live list has arrived.
        arrived = [g for g in present if g in busy]
        if arrived:
            from ..strategy import routes
            routes.settle_listed_arrivals(mem, _source(order, mem), arrived)
            busy = busy - set(arrived)
    spare = sorted((g for g in present if g not in busy), key=lambda g: g == NAME)
    sole_consolidation = _boss_sole_consolidation_permitted(order, mem)
    hero_exception = (corridor_walk or sole_consolidation
                      or order.get('hero_hub_move') is True)
    sole_hero = len(present) < 2 and bool(spare) and all(g == NAME for g in spare)
    if ((len(present) < 2 and (not road_walk or (sole_hero and not hero_exception))
         and not sole_consolidation) or not spare):
        # owner 2026-11-27: 同じ移動（例: アルマムーン>スペンソニア）が毎回
        # 新しい step 名で再計画され、月内に何度も失敗していた。失敗した leg を
        # 月単位で覚え、次回の計画から外す。
        # An empty chapter-9 donor is no broken leg: its recorded [] already
        # stops the plan, and a probe reopens it when somebody is due there.
        if present or not road_walk:
            leg = f"{_source(order, mem)}>{order.get('target')}"
            legs = mem.get('move_leg_failed')
            legs = legs if isinstance(legs, dict) else {}
            prior = legs.get(leg)
            count = (prior.get('count') if isinstance(prior, dict)
                     and prior.get('month') == mem.get('month')
                     and type(prior.get('count')) is int else 0) + 1
            legs[leg] = {'month': mem.get('month'), 'tick': int(mem.get('tick') or 0),
                         'count': count}
            mem['move_leg_failed'] = legs
        _finish_order(mem, 'failed', deviation_reason='移動元に残す将軍がいない',
                      observed_metric=present[:8], source=_source(order, mem),
                      reason='移動元の将軍が1人以下のため移動を取り消す（一覧は駐留として記録）')
        return [pad('b'), pad('b')]
    general = _plan_region(mem).get('general_override', {}).get(order['step'])
    if general not in spare:
        planned = order.get('general')
        # The hero may leave for the gateway hub: ``hero_hub_move`` is the
        # owner's exception (recruiting happens at the hero's castle, so the
        # hub only grows when he stands there). Without this the pick fell back
        # to another general and the hero never arrived (g1190 2026-11-18
        # 15:12: the order named どうし and ラビオリ departed instead — #4546).
        if planned in spare and (planned != NAME or corridor_walk
                                 or order.get('hero_hub_move') is True
                                 or sole_consolidation):
            general = planned
            reason = '計画が名指しした将軍をそのまま移動させる'
        else:
            general = (_defense_move_pick(mem, _source(order, mem), order['target'], spare)
                       or spare[0])
            reason = '移動元に1人以上残して主人公以外の将軍を空の城へ送る'
        _plan_region(mem).setdefault('general_override', {})[order['step']] = general
        _record(mem, 'move_general_picked', chart_step=order['step'], general=general,
                source=_source(order, mem), target=order['target'], observed_metric=present[:8],
                reason=reason)
    move = _list_menu_to(screen, mem, order, general)
    if move is None:
        return _hold_deploy(screen, mem, order, '移動させる将軍へカーソルを合わせられないため保留')
    return _deploy_input(screen, mem, order, _general_selection_actions(screen, general, move, mem),
                         '移動させる将軍を選択')


# g1075 2026-10-30 (#3077): every read of アルマムーン's list held exactly four
# names while recruits joined there; the window size of this list is
# unmeasured, so a list of four or more is walked down to its end.
GENERAL_LIST_FULL = 4
GENERAL_LIST_ROWS = 8          # name rows the list screen can draw (y 39..151)
GENERAL_LIST_SCAN_PRESSES = 16
GENERAL_LIST_SCAN_STALLS = 3
GENERAL_LIST_SCAN_TICKS = 60


def _scan_press_limit(mem):
    """Presses a roster walk may take before the safety limit ends it.

    g1190 2026-11-16 33-4: イデ！'s boss-phase roster held 18 generals and the
    walk hit the flat 16-press cap every read, so end='limit' never cleared
    ``roster_read_due`` and the interim probe order was re-issued 100+ times.
    A roster cannot exceed the country's general count, so that count (plus
    the stall margin) is the bound; the constant stays the fallback.
    """
    army = (mem.get('country_general_count') or {}).get('count')
    if type(army) is not int or army <= 0:
        return GENERAL_LIST_SCAN_PRESSES
    return max(GENERAL_LIST_SCAN_PRESSES, army + GENERAL_LIST_SCAN_STALLS)


def _planned_general_on_page(screen, mem, order, present):
    """The plan's own general when this page already shows him.

    Owner 2026-11-07: when the plan says which general sorties (or moves), the
    list is a lookup, not a survey. Once that general is on screen the sortie
    can proceed from this page; pressing down to the end only delays it.
    Boss, hero, probe and unconfirmed-departure steps still need the whole
    list: they pick companions from it, prove a source roster, or settle a
    launch.
    """
    if ((_plan_region(mem).get('orders') or {}).get(order['step']) == 'launched_unconfirmed'
            or _is_boss_order(order, mem) or order.get('source_probe') is True):
        return None
    general = _sortie_general(order, mem) or order.get('general')
    if not general or general == NAME or general in _en_route(mem)[0]:
        return None
    if general not in present or not _general_visible(screen, general):
        return None
    return general


def _general_list_scan(screen, mem, order):
    """Released down-press batches that walk this general list once, or None once read.

    Each observation sends up to VISIBLE_LIST_BATCH_MAX taps with
    VISIBLE_LIST_RELEASE_MS releases, capped so consecutive pages keep one
    overlapping row and never skip a name. The walk ends when the cursor
    returns to the row it started on (a wrapped list — verified by a clean-lap
    or complete-page signature, else one careful press per observation),
    stops moving for GENERAL_LIST_SCAN_STALLS frames after a press, or after
    the press bound. A step that names its general ends the walk on the page
    where he appears: the rest of the list cannot change who sorties. An
    unreadable frame leaves the walk where it was and lets the callers hold
    as before.
    """
    if (_plan_region(mem).get('orders') or {}).get(order['step']) == 'launched_unconfirmed':
        return None
    present = _present_generals(screen)
    if present is None:
        return None
    castle, now = _source(order, mem), int(mem.get('tick') or 0)
    scan = mem.get('general_list_scan')
    fresh = (isinstance(scan, dict) and scan.get('step') == order['step'] and scan.get('castle') == castle
             and 0 <= now - int(scan.get('tick') or 0) <= GENERAL_LIST_SCAN_TICKS)
    if not fresh and len(present) < GENERAL_LIST_FULL:
        mem.pop('general_list_scan', None)
        return None
    cur = _current(screen)
    if not cur or cur[2] not in present:
        return None
    if not fresh:
        scan = mem['general_list_scan'] = {'step': order['step'], 'castle': castle, 'anchor': cur[2],
                                           'last': cur[2], 'names': [], 'presses': 0, 'stalls': 0,
                                           'end': None, 'prev_present': None, 'pending': 0,
                                           'travels': 0, 'first_present': list(present),
                                           'prev_y': None, 'careful': False}
    scan['tick'] = now
    if scan['end']:
        return None
    scan['names'] += [g for g in present if g not in scan['names']]
    # A scroll batch must keep one visible row of overlap with the page it
    # left, or names between the two pages are never read. Consecutive pages
    # share a row exactly while the window advances less than a full page.
    prev_present = scan.get('prev_present')
    contiguous = (prev_present is None
                  or bool(set(present) & set(prev_present)))
    scan['prev_present'] = list(present)
    # A batch can carry the cursor past the anchor row, so the name check alone
    # would start a second lap. The hand dropping back to the top of the page
    # while every visible name was already read is the other wrap signature.
    moved = cur[2] != scan['last']
    if moved:
        # Only presses that actually moved the cursor count toward the walk
        # bound: a batch fired at the last row of a non-wrapping list is all
        # no-ops, and counting those taps would end the walk as 'limit' before
        # the stall signature can.
        scan['travels'] = scan.get('travels', 0) + scan.get('pending', 0)
    scan['pending'] = 0
    # Fewer names than the eight-row window means the whole roster is on
    # screen in every frame, so names == present proves the read complete —
    # provided the page never scrolled (present still matches the first
    # frame). A full eight-name page can still hide rows past the scroll
    # point, so it never qualifies.
    static_page = (len(present) < GENERAL_LIST_ROWS
                   and list(present) == scan.get('first_present')
                   and len(scan['names']) == len(present))
    wrapped = False
    if moved and cur[2] == scan['anchor']:
        wrapped = True
    elif not moved and scan['presses'] and cur[2] == scan['anchor']:
        # A batch sized as a multiple of the roster lands the cursor back on
        # the anchor row in one jump, leaving identical frames. On a page
        # that provably shows every name that frame is the wrap; otherwise it
        # is indistinguishable from a stall, so verify one press at a time.
        if static_page:
            wrapped = True
        else:
            scan['careful'] = True
    elif (scan['presses'] and scan.get('prev_y') is not None
          and cur[1] < scan['prev_y'] - 4
          and all(g in scan['names'] for g in present)):
        wrapped = True
    if wrapped:
        # A wrap only proves the lap when every roster row was read. Two
        # signatures suffice: travels >= names (one confirmed move per roster
        # row — a clean lap), or the static complete page above. Anything
        # else verifies once at one press.
        if (len(scan['names']) >= scan.get('travels', 0)
                or static_page or scan.get('careful')):
            scan['end'] = 'wrapped'
        else:
            scan['careful'] = True
    if moved:
        scan['last'], scan['stalls'] = cur[2], 0
    elif scan['presses']:
        scan['stalls'] += 1
        if scan['stalls'] >= GENERAL_LIST_SCAN_STALLS and not scan['end']:
            scan['end'] = 'stalled'
    # docich#6072: careful mode verifies one press at a time, so it must not
    # switch the safety bound off. A roster whose anchor never matches (OCR
    # jitter) would otherwise keep pressing down forever. The bound counts
    # confirmed travels, and careful mode still records them.
    limit = _scan_press_limit(mem)
    travels = scan.get('travels', 0)
    if (not scan['end']
            and ((travels >= limit and not scan.get('careful'))
                 # docich#6072: careful mode needs extra travels to verify a
                 # lap, so it keeps its exemption from the travel bound, but
                 # the raw press count still has a hard ceiling: an anchor
                 # that never matches (OCR jitter) would otherwise press
                 # down forever.
                 or scan.get('presses', 0) >= 4 * limit)):
        scan['end'] = 'limit'
    if not scan['end'] and order.get('front_roster_recheck') is not True:
        # A pair-wait recheck is the exception to the named-general shortcut:
        # the hidden rows below him are exactly what decides the sortie.
        found = _planned_general_on_page(screen, mem, order, present)
        if found:
            scan['end'], scan['general'] = 'named', found
    if scan['end'] == 'named':
        _record(mem, 'general_list_scanned', **_deploy_context(order, mem), castle=castle,
                observed_metric={'generals': list(scan['names']), 'end': 'named',
                                 'general': scan.get('general'), 'presses': scan['presses']},
                reason=f"計画が名指しした{scan.get('general')}が一覧に見えたため、最後まで送らず出撃の選択へ進む")
        return None
    if scan['end']:
        _record(mem, 'general_list_scanned', **_deploy_context(order, mem), castle=castle,
                observed_metric={'generals': list(scan['names']), 'end': scan['end'],
                                 'presses': scan['presses']},
                reason='出撃元の将軍一覧を下へ送り、画面外の将軍も含めて全員を読んだ')
        return None
    scan['prev_y'] = cur[1]
    cur_idx = present.index(cur[2])
    if scan.get('careful'):
        steps = 1
    else:
        # Presses past the bottom row scroll the window one row each, so one
        # batch covers the trip to the bottom plus the scroll. The batch may
        # not exceed the visible page: on a list that fits the window a larger
        # batch wraps the cursor a full lap in one jump and the next frame is
        # indistinguishable from a stall. The cap keeps the window advance at
        # len(present)-1 rows or fewer, leaving one overlapping row so no name
        # is skipped; fall back to a single press after a stall or a broken
        # overlap.
        steps = min(VISIBLE_LIST_BATCH_MAX, len(present),
                    2 * (len(present) - 1) - cur_idx)
        if scan['stalls'] or not contiguous:
            steps = 1
    steps = max(1, steps)
    scan['presses'] += steps
    scan['pending'] = steps
    actions = [pad('down')]
    for _ in range(steps - 1):
        actions.extend(({'type': 'wait', 'ms': VISIBLE_LIST_RELEASE_MS}, pad('down')))
    return actions


def _corridor_list_end(screen, mem, order):
    """Chapter 9 march order whose list offers nobody: close it, skip the castle.

    The general list is terminal in mechanical mode (owner 2026-11-11: それ以外
    の操作はdisable): no walk, substitute or source fallback. An unreadable
    list holds within the existing bound.
    """
    from ..strategy import corridor
    present = _present_generals(screen)
    if present is None:
        return _hold_general_list_bounded(screen, mem, order,
            '第9話の出撃一覧を読めないため保留', 'cursor_unreadable')
    others = [g for g in present if g != NAME]   # listed here means here (see _cursor_order_pick)
    if others and not _keeps_hero_company(order, present):
        # Generals are listed but the hand/cursor could not be read: never
        # record the castle as drained from an unread frame.
        return _hold_general_list_bounded(screen, mem, order,
            '第9話の出撃一覧のカーソルを読めないため保留', 'cursor_unreadable')
    kind = 'empty' if not others and NAME not in present else 'hero'
    corridor.mark_drained(mem, _source(order, mem), kind)
    _observe_garrison(screen, mem, order, complete=len(present) < GENERAL_LIST_FULL)
    _finish_order(mem, 'done', observed_metric=present[:8], source=_source(order, mem),
                  reason=('第9話: 出撃元に出せる将軍がいないため、この城を一時的に対象から外す' if kind == 'empty'
                          else '第9話: 主人公と最後の1人を残すため攻撃せず、この城を一時的に対象から外す'))
    return [pad('b'), pad('b')]


def _restore_roster_scan_cursor(screen, mem, order, scan):
    """Return a finished recheck walk to the row where the sortie list opened.

    The walk's down batches leave the cursor deep in a non-wrapping list. A
    chapter-9 cursor-order sortie would otherwise confirm that deep row and
    skip the generals above it. ``True`` means the anchor row is already back
    under the cursor; an action list/hold means the caller must wait before
    the normal pick.
    """
    cur = _current(screen)
    anchor = scan.get('anchor') if isinstance(scan, dict) else None
    present = _present_generals(screen)
    if scan.get('cursor_restored') is True:
        return True
    if not anchor or not cur or not present or cur[2] not in present:
        return True                         # the normal bounded reader owns this frame
    if cur[2] == anchor:
        scan['cursor_restored'] = True
        return True
    move = _list_menu_to(screen, mem, order, anchor)
    if move == 'here':
        return True
    if move is None:
        return _hold_general_list_bounded(screen, mem, order,
            '一覧走査前の行へカーソルを戻せないため保留', 'scan_cursor_restore')
    actions = move if isinstance(move, list) else [move]
    _note_general_select(screen, mem, order, 'scan')
    return _deploy_input(screen, mem, order, actions,
                         '出撃順を崩さないため、一覧走査前の行へカーソルを戻す')


def _corridor_roster_recheck(screen, mem, order):
    """A roster-uncertain attack re-judges the pair wait on the walked list.

    ``corridor.orders`` lifts the repelled-front pair wait when the front's
    resident evidence is too old or only a full-page lower bound, purely so
    the sortie opens the list and reads it again (``front_roster_recheck``).
    A full first page can hide the rows that make the pair possible; counting
    it as the whole roster cancelled the sortie before departure (g1502 ch9:
    カラ listed どうし/ミュスカデ/ヴィーナス/コンポート plus a scroll arrow,
    while ゼウス and other residents were below the window). Walk the list
    before deciding. When the complete list still shows fewer than
    ``_keep + 2`` non-hero residents and the wait itself has not run out,
    the read is the answer the plan asked for: record it, close the menu,
    and let the refill moves run. The bounds mirror the planner's, so a
    nearly dead defender or an expired wait still marches the lone general.
    """
    source = _source(order, mem)
    scan = mem.get('general_list_scan')
    same_scan = (isinstance(scan, dict) and scan.get('step') == order['step']
                 and scan.get('castle') == source)
    if (((order.get('front_roster_recheck') is not True and not same_scan)
            or order.get('corridor') is not True
            or order.get('roster_probe') is True
            or (_plan_region(mem).get('orders') or {}).get(order['step']) == 'launched_unconfirmed')):
        return None
    present = _present_generals(screen)
    if present is None:
        return None                         # the normal path bounds the hold
    from ..strategy import corridor
    target = order['target']
    keep = 2 if ((corridor._flip_prone(mem, target)
                  or corridor._defended_recently(mem, source))
                 and order.get('purpose') != 'retake') else 1
    mass = keep + 2
    visible_count = len([g for g in present if g != NAME])
    if visible_count >= mass and not same_scan:
        return None                         # even the untouched lower bound already allows the pair

    if len(present) >= GENERAL_LIST_FULL or (same_scan and not scan.get('end')):
        walk = _general_list_scan(screen, mem, order)
        if walk is not None:
            _note_general_select(screen, mem, order, 'scan')
            return _deploy_input(screen, mem, order, walk,
                                 '2人待ちの判定のため、出撃元の将軍一覧を下へ送って画面外の将軍を読む')
        scan = mem.get('general_list_scan')
        same_scan = (isinstance(scan, dict) and scan.get('step') == order['step']
                     and scan.get('castle') == source)

    scan_end = scan.get('end') if same_scan else None
    scan_complete = scan_end in ('wrapped', 'stalled')
    short_complete = len(present) < GENERAL_LIST_FULL and not same_scan
    if scan_complete:
        roster = list(scan.get('names') or [])
        # The walk is useful beyond this one decision: store the complete
        # roster so the planner does not reopen and rescan the same page for
        # every successive corridor step.
        _observe_garrison(screen, mem, order, complete=True)
    elif short_complete:
        roster = list(present)
    else:
        roster = None

    count = len([g for g in roster if g != NAME]) if roster is not None else None
    wait_applies = (count is not None and 0 < count < mass
                    and corridor._repelled_alone(mem, target))
    released = False
    if wait_applies:
        released = corridor._front_mass_release_valid(mem, source, count, step=order['step'])
        if not released and corridor._front_mass_expired(mem, source, count):
            corridor._note_front_mass_release(mem, source, order['step'], count)
            released = True
    thin = wait_applies and not released
    if not thin:
        if scan_end:
            restored = _restore_roster_scan_cursor(screen, mem, order, scan)
            if restored is not True:
                return restored
        return None                         # march, or keep an inconclusive walk unproven
    _observe_garrison(screen, mem, order, complete=True)
    _record(mem, 'front_mass_confirmed', **_deploy_context(order, mem), castle=source,
            observed_metric={'present': roster[:8], 'need': mass,
                             'scan_end': scan.get('end') if scan_complete else None},
            reason='出撃一覧を最後まで読んで前線の在城を確認したところ、2人同時に出せる人数に足りないため出さずに増援を待つ')
    _finish_order(mem, 'done', source=source,
                  reason='前線の在城一覧を読み直した結果2人待ちの条件が続いているため、この出撃を閉じて増援を優先する')
    return [pad('b'), pad('b')]


CASTLE_STATUS_AS_LIST_LIMIT = 3   # B presses on a ステータス panel read as the list before cancelling
CURSOR_PICK_DOWNS = 2 * GENERAL_LIST_FULL   # presses past the hero before the normal path takes over


def _cursor_order_pick(screen, mem, order):
    """Chapter 9: send whoever the list cursor is on; the hero goes last.

    Owner 2026-11-11: 9話にかぎり、出撃の時に将軍を選ぶ必要ないので、カーソルが
    あった順に出撃させれば短縮になる。ただし主人公だけはゲームオーバーにならない
    ために最後とする. Chapter 9 lifts every keep-a-defender rule
    (``chart.guard_free``), so walking the whole list and steering to a named
    general only costs time. The cursor's general goes at once. On the hero
    the cursor steps down; he leaves only by a move, and only when nobody else
    is left. An attack with nobody but the hero falls back to the normal path,
    which never sends him. Boss orders, read-only roster probes and launch
    verifications keep the full list.
    """
    if not chart.cursor_order_sortie(mem.get('chapter')) or _is_boss_order(order, mem):
        return None
    if (order.get('roster_probe') is True
            or (_plan_region(mem).get('orders') or {}).get(order['step']) == 'launched_unconfirmed'):
        return None
    present, cur = _present_generals(screen), _current(screen)
    if not present or not screen.hand or not cur or cur[2] not in present:
        return None
    busy = _en_route(mem)[0] | set(_world(mem).get('general_location_unknown') or ())
    if order.get('corridor') is True:
        # Chapter 9's march trusts the live list: a general listed here is in
        # this castle, whatever an unsettled march record says (g1163
        # 2026-11-11 14:59-15:04: タオ listed アルファルファ, still recorded as
        # marching, and five orders closed the list as "nobody to send").
        busy = set()
    name, step = cur[2], order['step']
    downs = mem.setdefault('cursor_pick_downs', {})
    if order.get('corridor_hero') is True:
        return _corridor_hero_pick(screen, mem, order, present, cur)
    if _keeps_hero_company(order, present):
        downs.pop(step, None)
        return None                     # see _corridor_list_end
    if order.get('purpose') == 'move' and order.get('corridor') is True:
        healthy = _healthier_mover(mem, present, name)
        if healthy is not None:
            move = menu_to(screen, healthy)
            if move and move != 'here' and int(downs.get(step) or 0) < CURSOR_PICK_DOWNS:
                downs[step] = int(downs.get(step) or 0) + 1
                _record(mem, 'healthy_mover_pick', chart_step=step,
                        observed_metric={'present': present[:8], 'cursor': name,
                                         'chosen': healthy},
                        reason='前線へ送る将軍は、傷ついた将軍より元気な将軍を先に出す')
                return _deploy_input(screen, mem, order,
                                     _general_selection_actions(screen, healthy, move),
                                     '増援は元気な将軍へカーソルを送る')
    if order.get('purpose') != 'move' and order.get('corridor') is True:
        leader = _full_hp_leader(mem, present, name,
                                 keep_best=_source_defended(mem, order))
        if leader is not None:
            move = menu_to(screen, leader)
            if move and move != 'here' and int(downs.get(step) or 0) < CURSOR_PICK_DOWNS:
                downs[step] = int(downs.get(step) or 0) + 1
                _record(mem, 'full_hp_leader', chart_step=step,
                        observed_metric={'present': present[:8], 'cursor': name, 'chosen': leader},
                        reason='カーソルの将軍が半減以下のため、満タンの将軍を先頭にして攻撃する')
                return _deploy_input(screen, mem, order,
                                     _general_selection_actions(screen, leader, move),
                                     '攻撃は満タンの将軍へカーソルを送る')
    if name == NAME or name in busy:
        others = [g for g in present if g != NAME and g not in busy]
        whole = len(present) < GENERAL_LIST_FULL
        if others or (not whole and int(downs.get(step) or 0) < CURSOR_PICK_DOWNS):
            downs[step] = int(downs.get(step) or 0) + 1
            return _deploy_input(screen, mem, order, [pad('down')],
                                 '第9話は主人公を最後にするため、カーソルを次の将軍へ送る')
        if name == NAME:
            # Owner 2026-11-12: the hero is posted one road castle behind the
            # front (``corridor._hero_post_order``). Letting a regular march
            # send him took him to the front: g1163 2026-11-12 12:4x recorded
            # I:c9:サヌト>オシロガ:328 with どうし as the mover, left サヌト
            # empty and walked the hero straight back next cycle.
            downs.pop(step, None)
            _record(mem, 'hero_move_refused', chart_step=step,
                    strategy_variant='hero_move_refused',
                    observed_metric={'present': present[:8]},
                    deviation_reason='主人公を前線へ出す代わりに、移動の指示を閉じる',
                    reason='主人公は前線の一つ後ろの自城に常駐させるため、行軍の代役にしない')
            # The same move was re-minted with a new interim id every
            # observation and reopened the sortie window (ch9 1-1: hero alone
            # after the whole army sortied).  Remember the refusal so the
            # cross-step guard suppresses equivalent reissues until the
            # garrison actually changes, and retire this step.
            from . import sortie_retry_guard as _sortie_guard
            _sortie_guard.note_cancel(mem, order, 'hero_move_refused')
            plan_orders = _plan_region(mem).setdefault('orders', {})
            if plan_orders.get(step) != 'failed':
                plan_orders[step] = 'failed' if step.startswith('I:') else 'pending'
            _plan_region(mem)['active'] = None
            return None
    downs.pop(step, None)
    return _cursor_take(screen, mem, order, name, present)


MOVE_HP_MARGIN = 20            # HP a staged mover gains over the cursor one


def _healthier_mover(mem, present, current):
    """The healthiest listed general, when the cursor one is clearly wounded.

    Reinforcements are what the front fights with: moving a 15-HP general
    forward spends a march and delivers nothing. Only measured HP counts, and
    the hero is never offered.
    """
    hp = (_world(mem).get('general_hp') or {}) if isinstance(_world(mem), dict) else {}
    if not isinstance(hp, dict):
        return None

    def value(name):
        row = hp.get(name) if isinstance(hp.get(name), dict) else {}
        return row.get('hp') if type(row.get('hp')) is int else None

    def row(name):
        return hp.get(name) if isinstance(hp.get(name), dict) else {}

    current_row = row(current)
    current_hp = current_row.get('hp') if type(current_row.get('hp')) is int else None
    if current_hp is None:
        return None
    # A general with no HP record has never been measured in battle: a fresh
    # recruit (generals never heal in this run — 12k ticks of readings show no
    # rise, while new ones arrive whole). Send those forward first when the
    # cursor general is hurt.
    maximum = current_row.get('max')
    hurt = type(maximum) is int and maximum > 0 and current_hp < maximum * 8 // 10
    if hurt:
        for general in present:
            if general == NAME or general == current:
                continue
            if (row(general).get('hp') is None
                    and general_max_hp('しゅじんこう' if general == NAME else general) is not None):
                return general
    best, best_hp = None, current_hp
    for general in present:
        if general == NAME:
            continue
        got = value(general)
        if got is not None and got - best_hp >= MOVE_HP_MARGIN:
            best, best_hp = general, got
    return best


FULL_HP_LEADER = 80            # percentage of max HP a wave leader needs


DEFENSE_KEEP_TICKS = 900       # a just-attacked front keeps its strongest home


def _source_defended(mem, order) -> bool:
    """The sortie's source castle was attacked inside the defence window."""
    source = _source(order, mem)
    tick = (mem.get('defense_seen') or {}).get(source)
    now = int(mem.get('tick') or 0)
    return (type(tick) is int and 0 <= now - tick <= DEFENSE_KEEP_TICKS)


def _full_hp_leader(mem, present, current, keep_best=False):
    """A whole general when the cursor one is badly hurt.

    Owner 2026-11-12: 将軍のステータスによらず、どんどん上から順に将軍を送る.
    A battle here is an HP duel and generals never heal (three hours of
    readings show no rise), so a half-dead leader simply loses. The wave keeps
    going; only the body that leads it changes, and only when a whole general
    is right there. Among whole generals the one with the most HP leads: the
    retake of オオキク (2026-11-13 13:4x) fought a gauntlet of 80/42-HP
    defenders with a 74-HP general and lost at 19 HP.

    ``keep_best`` is for a front the enemy has just attacked: the strongest
    general stays home as the defender and the next one leads the sortie.
    g1163 2026-11-13 15:3x-16:1x lost several defences at enemy 1-8 HP while
    the healthiest resident had already marched out.
    """
    hp = _world(mem).get('general_hp') or {}
    if not isinstance(hp, dict):
        return None

    def row(name):
        return hp.get(name) if isinstance(hp.get(name), dict) else {}

    current_row = row(current)
    current_hp, maximum = current_row.get('hp'), current_row.get('max')
    if (type(current_hp) is not int or type(maximum) is not int or maximum <= 0
            or current_hp * 2 >= maximum):
        return None
    whole = []
    for general in present:
        if general == NAME:
            continue
        got = row(general)
        if (type(got.get('hp')) is int and type(got.get('max')) is int
                and got['max'] > 0 and got['hp'] * 100 >= got['max'] * FULL_HP_LEADER):
            whole.append((general, (got['hp'], got['max'])))
    if not whole:
        return None
    whole.sort(key=lambda item: item[1], reverse=True)
    if keep_best and len(whole) >= 2:
        return whole[1][0]
    return whole[0][0]


def _keeps_hero_company(order, present) -> bool:
    """A chapter 9 attack never takes the hero's last companion (v671).

    Squads leave the hero with whoever is not in the vanguard; sending the
    last one would leave him alone in the castle the enemy retakes first.
    Only a whole list (every general visible) can prove "the last one".
    """
    others = [g for g in present if g != NAME]
    return (order.get('corridor') is True and order.get('purpose') != 'move' and NAME in present
            and len(present) < GENERAL_LIST_FULL and len(others) <= 1)


def _corridor_hero_pick(screen, mem, order, present, cur):
    """Chapter 9 hero order: move the hero himself one hop forward (v671).

    Owner 2026-11-11: しろがとれたら将軍とプラス６人をいかせる. The cursor is
    steered to the hero's row (bounded); a list without him ends the hero's
    move for this capture.
    """
    from ..strategy import corridor
    step = order['step']
    downs = mem.setdefault('cursor_pick_downs', {})
    if cur[2] == NAME:
        downs.pop(step, None)
        return _cursor_take(screen, mem, order, NAME, present)
    whole = len(present) < GENERAL_LIST_FULL
    if (NAME in present or not whole) and int(downs.get(step) or 0) < CURSOR_PICK_DOWNS:
        downs[step] = int(downs.get(step) or 0) + 1
        up = NAME in present and present.index(NAME) < present.index(cur[2])
        return _deploy_input(screen, mem, order, [pad('up' if up else 'down')],
                             '第9話の主人公の移動のため、カーソルを主人公へ合わせる')
    downs.pop(step, None)
    corridor.hero_absent(mem)
    _finish_order(mem, 'done', observed_metric=present[:8], source=_source(order, mem),
                  reason='第9話: 主人公がこの城の一覧にいないため、この回の主人公の移動をやめる')
    return [pad('b'), pad('b')]


def _cursor_take(screen, mem, order, name, present):
    step = order['step']
    _observe_garrison(screen, mem, order, complete=len(present) < GENERAL_LIST_FULL)
    _plan_region(mem).setdefault('general_override', {})[step] = name
    _plan_region(mem).setdefault('sortie_general', {})[step] = name
    _record(mem, 'cursor_order_pick', **_deploy_context(order, mem), castle=_source(order, mem),
            observed_metric={'general': name, 'planned': order.get('general'), 'visible': present[:8]},
            reason='第9話は出撃将軍を選ばず、一覧のカーソル位置の将軍をそのまま出す（主人公は最後）')
    # The cursor path is still a list confirmation: note the A like every
    # other selection path so an A that never moves the list is counted as an
    # unconfirmed visit (and a hold after it cannot hide that receipt).
    _note_general_select(screen, mem, order, 'a', target=name)
    return _deploy_input(screen, mem, order, [pad('a')], '一覧のカーソル位置の将軍を出撃させる')


CURSOR_CARD_DOWNS = 12          # rows walked past empty or over-cap cards before the list is closed
CARD_PICK_RELEASE_MS = 150      # released interval so a batched card pick reads as a distinct A


def _cursor_order_cards(order, mem) -> bool:
    """Chapter 9 picks cards from the top of the list (owner 2026-11-11)."""
    return (chart.cursor_order_sortie(mem.get('chapter')) and not _is_boss_order(order, mem)
            and not _strict_boss_cards(order, mem)
            and order.get('purpose') != 'move'
            and order.get('corridor_strong_kit') is not True
            and (_plan_region(mem).get('orders') or {}).get(order['step']) != 'launched_unconfirmed')


def _corridor_nonboss_attack(order, mem) -> bool:
    """Chapter 9 road attack/retake whose kit must never lock the sortie."""
    return (order.get('corridor') is True and order.get('purpose') in ('attack', 'retake')
            and not _is_boss_order(order, mem) and not _strict_boss_cards(order, mem))


def _cursor_card_step(screen, mem, order, inventory, picked):
    """Take the highlighted card, else step down; close the list when full.

    Owner 2026-11-11: 9話限定で切り札も上から順に適当に選ぶようにして良い. The
    plan's cards were searched for by scrolling (g1163 12:15: four scrolls for
    クースカン on every sortie). The highlighted row is taken while it has
    stock and keeps the carried ID total under the enemy-egg threshold
    (``ENEMY_EGG_CARD_ID_SUM``); otherwise the cursor steps down. The picks
    become the order's kit (``card_override``) so the departure confirmation
    compares against what was actually taken.
    """
    from ..strategy.kit import ENEMY_EGG_CARD_ID_SUM
    step = order['step']
    for key in ('strong_card_kit', 'dropper_card_kit', 'rare_card_kit'):
        (mem.get(key) or {}).pop(step, None)
    _plan_region(mem).setdefault('card_override', {})[step] = list(picked)
    downs = mem.setdefault('cursor_card_downs', {})
    row = next((r for r in inventory['rows'] if r['y'] == inventory['selected_y']), None)
    total = sum(CARD_IDS.get(card, 0) for card in picked)
    general = _sortie_general(order, mem)
    if inventory['remaining'] > 0 and row is not None:
        card_id = CARD_IDS.get(row['card'])
        need = inventory['remaining']
        # The cursor stays on a stocked row after a pick (the same card's
        # stock decrements 1 per A), so a row that covers every remaining slot
        # under the egg-ID cap is taken with one batched A run. The previous
        # one-pick-per-observation loop spent a full cycle confirming each A.
        if (row['stock'] >= need and card_id is not None
                and row['card'] not in reference.BOSS_ONLY_CARDS
                and row['card'] not in reference.AUTO_CARRY_EXCLUDED_CARDS
                and reference.card_carry_allowed(row['card'], general)
                and total + need * card_id < ENEMY_EGG_CARD_ID_SUM):
            picked.extend([row['card']] * need)
            _plan_region(mem)['card_override'][step] = list(picked)
            note_card_carried(mem, row['card'], row['stock'], need)
            _record(mem, 'card_pick', **_deploy_context(order, mem), card=row['card'],
                    observed_metric={'stock': row['stock'], 'remaining': need, 'count': need,
                                     'id_sum': total + need * card_id, 'cursor_order': True,
                                     'inventory_evidence': inventory['inventory_evidence'],
                                     'observed_rows': inventory['observed_rows'],
                                     **_card_arrow_metric(inventory)},
                    resulting_event='selection_planned_not_yet_confirmed',
                    reason='第9話は一覧のカーソル位置の札を上から順に携行し、残り枠をまとめて取る')
            _clear_deploy_holds(mem, order)
            actions = [pad('a')]
            for _ in range(need - 1):
                actions.extend([{'type': 'wait', 'ms': CARD_PICK_RELEASE_MS}, pad('a')])
            return actions
        if (row['stock'] > 0 and card_id is not None
                and row['card'] not in reference.BOSS_ONLY_CARDS
                and row['card'] not in reference.AUTO_CARRY_EXCLUDED_CARDS
                and reference.card_carry_allowed(row['card'], general)
                and total + card_id < ENEMY_EGG_CARD_ID_SUM):
            picked.append(row['card'])
            _plan_region(mem)['card_override'][step] = list(picked)
            note_card_carried(mem, row['card'], row['stock'], 1)
            _record(mem, 'card_pick', **_deploy_context(order, mem), card=row['card'],
                    observed_metric={'stock': row['stock'], 'remaining': inventory['remaining'],
                                     'id_sum': total + card_id, 'cursor_order': True,
                                     'inventory_evidence': inventory['inventory_evidence'],
                                     'observed_rows': inventory['observed_rows'],
                                     **_card_arrow_metric(inventory)},
                    resulting_event='selection_planned_not_yet_confirmed',
                    reason='第9話は切り札を選ばず、一覧のカーソル位置の札を上から順に携行する')
            _clear_deploy_holds(mem, order)
            return [pad('a')]
        if int(downs.get(step) or 0) < CURSOR_CARD_DOWNS:
            downs[step] = int(downs.get(step) or 0) + 1
            return _deploy_input(screen, mem, order, [pad('down')],
                                 '第9話はカーソル位置の札が使えないため次の札へ送る')
    downs.pop(step, None)
    return _deploy_input(screen, mem, order, [pad('b')], '第9話の上から順の切り札選択を終えて携行確認へ進む')


def _listed_generals(screen, mem, order):
    """The walked list when this screen belongs to it, else the visible rows."""
    present = _present_generals(screen)
    scan = mem.get('general_list_scan')
    if (present is not None and isinstance(scan, dict) and scan.get('end')
            and scan.get('step') == order['step'] and scan.get('castle') == _source(order, mem)
            and set(present) <= set(scan['names'])):
        return list(scan['names'])
    return present


def _list_menu_to(screen, mem, order, general):
    """``menu_to``, or a press run toward a walked name outside the window.

    A walked list knows the target's index, so an off-screen destination is a
    fixed distance: release-separated taps cover it in one observation instead
    of one row per frame. The landing is still observed before any A.
    """
    move = menu_to(screen, general)
    names, cur = _listed_generals(screen, mem, order), _current(screen)
    if move is not None or not names or not cur or general not in names or cur[2] not in names:
        return move
    distance = names.index(general) - names.index(cur[2])
    direction = 'down' if distance > 0 else 'up'
    actions = [pad(direction)]
    for _ in range(min(abs(distance), VISIBLE_LIST_BATCH_MAX) - 1):
        actions.extend([{'type': 'wait', 'ms': VISIBLE_LIST_RELEASE_MS}, pad(direction)])
    return actions


def _general_selection_actions(screen, general, move, mem=None):
    """Batch a fully readable general selection after the caller's guards.

    The strict helper attaches A only when the live cursor and target row are
    both readable and the complete vertical path is visible.  Otherwise the
    old movement-only fallback still makes the next observation own the
    confirm.
    """
    if move == 'here':
        return [pad('a')]
    if mem is not None:
        movement = move if isinstance(move, list) else general_list_batch(screen, general) or move
        actions = menu_confirm_actions(screen, general, mem, move=movement,
                                       release_ms=VISIBLE_LIST_RELEASE_MS)
        if actions is not None:
            return actions
    if isinstance(move, list):
        return move
    return general_list_batch(screen, general) or [move]


GARRISON_EMPTY_READINGS = 2      # equal empty list frames before "no generals"


def _clear_absent_jump_targets(mem, names):
    """Pop a roster-jump skip row when the general is observed in a castle.

    ``world.garrison`` keeps only complete rosters and a first page is stored
    separately as a lower bound, so the jump's unlock check on the complete
    roster alone missed a general who came back onto the first page.
    The observation itself is the evidence: clear either kind of listing now,
    not when the next jump candidate happens to look. A row with a strike
    count is cleared too even when ``absent`` is false, because an early walk
    failure keeps the streak for the next absence; the general was just seen,
    so that streak is stale.
    """
    skips = mem.get('general_jump_skip')
    if not isinstance(skips, dict) or 'general' in skips:
        return
    for name in names or ():
        key = _canonical_general(str(name or ''))
        row = skips.get(key)
        if not isinstance(row, dict):
            continue
        strikes = row.get('strikes')
        if row.get('absent') or (type(strikes) is int and strikes >= 1):
            skips.pop(key, None)


def _observe_garrison(screen, mem, order, *, complete=True):
    """Remember who a castle's general list showed (``interim_candidates``).

    ``complete`` is false when the walk stopped at the plan's general: that
    page proves the names on it, not the rest of the castle, so it refreshes
    the location evidence but is never recorded as the garrison roster.
    """
    present = _listed_generals(screen, mem, order)
    if present is None:
        return
    _clear_absent_jump_targets(mem, present)
    from ..strategy.campaign import canonical_castle_name
    castle = canonical_castle_name(mem, _source(order, mem))
    if not castle:
        return
    if NAME in present:
        # A live list that shows the hero names his castle; keep the corridor's
        # belief in step so a later capture can still move him (v844).
        from ..strategy import corridor
        corridor.note_hero_post(mem, castle)
    if not present:
        # A frame that shows the game's own "no generals" line is evidence on
        # its own. Anything else is a transition/OCR miss until it repeats: the
        # menu frame of a staffed castle can read as no rows (g1163 2026-11-09
        # 08:31:26 recorded {} for アルマムーン with どうし+3 standing there),
        # and a known-empty castle would stop its sorties and defender checks.
        if 'おりません' not in (screen.text or ''):
            streak = mem.setdefault('garrison_empty_streak', {})
            count = int(streak.get(castle) or 0) + 1
            streak[castle] = count
            if count < GARRISON_EMPTY_READINGS or not complete:
                return
    else:
        (mem.get('garrison_empty_streak') or {}).pop(castle, None)
    garrison = _world(mem).setdefault('garrison', {})
    visible = set(_present_generals(screen) or ())
    _world(mem)['general_location_unknown'] = [g for g in _world(mem).get('general_location_unknown') or ()
                                       if g not in present
                                       or (g in visible and not _general_visible(screen, g))]
    if not complete:
        # A full page still proves who is standing here: GENERAL_LIST_FULL rows
        # means the list scrolls, not that the names are unknown. Refusing to
        # record them left the castle "drained" while sorties were launched out
        # of it (g1163 2026-11-12 10:3x: タオ／ハヤク／アルマムーン all read 0
        # generals while リーキ and コリアンダー marched from one of them). Only
        # the completeness stamp below is withheld, so the listing stays a lower
        # bound rather than a full roster.
        partial = _world(mem).setdefault('garrison_partial', {})
        if present and partial.get(castle) != present:
            # A page is not the roster: `garrison` stays untouched (that rule is
            # deliberate — a page proves those names are here, never who else
            # is). The lower bound is still worth keeping so a castle read this
            # way is not mistaken for an empty one. Its tick decides whether it
            # is newer than the last complete read (corridor._front_names).
            partial[castle] = present
            _world(mem).setdefault('garrison_partial_tick', {})[castle] = int(mem.get('tick') or 0)
            _record(mem, 'garrison_partial_seen', **_deploy_context(order, mem), castle=castle,
                    observed_metric=present[:8],
                    reason='将軍一覧の1ページ分を確認したため在城者の下限として記録')
        # A blind world-map probe waits 200 ticks for this castle's roster and
        # then rolls the launch back. On a full page that roster never arrives
        # (GENERAL_LIST_FULL rows means "the list scrolls", not "complete"), so
        # real launches were rolled back and the same move re-sent: g1163
        # 2026-11-12 14:0x failed I:c9:オシロガ>ドンドン:41-44 at once while
        # ブカティーニ and バーミセリ were already marching, and タオ>サヌト
        # carried 13-15 launch misses. A page still proves presence (rollback),
        # and, once the marker survey is blind, its absence confirms.
        from .map import settle_launch_probes_from_roster
        if order.get('corridor') is True and present:
            from ..strategy import routes
            routes.observed_roster(mem, castle, present)
        settle_launch_probes_from_roster(mem, castle, present, complete=False)
        return
    # Display-only evidence: decisions never consult this wall-clock field.
    _world(mem).setdefault('garrison_observed_at', {})[castle] = time.time()
    # A complete read's tick: corridor._front_names prefers the newer of this
    # roster and an earlier page lower bound.
    _world(mem).setdefault('garrison_tick', {})[castle] = int(mem.get('tick') or 0)
    verification = mem.get('recruit_verification') or {}
    joined = (set(present) & set(verification.get('candidates') or ())) - set(
        verification.get('generals_before') or ())
    if joined:
        _record(mem, 'recruit_join_observed', castle=castle, month=verification.get('month'),
                observed_metric={'generals': sorted(joined)},
                reason='募集で紹介された将軍を在城一覧で確認し、採用後の配置を実測した')
        mem.pop('recruit_verification', None)
    if garrison.get(castle) != present:
        garrison[castle] = present
        _record(mem, 'garrison_seen', **_deploy_context(order, mem), castle=castle,
                observed_metric=present[:8], reason='出撃元の将軍一覧から駐留将軍を記録')
    from ..strategy import routes
    routes.observed_roster(mem, castle, present)
    routes.note_roster_fresh(mem, castle, present)
    scan = mem.get('general_list_scan') or {}
    active_scan = scan.get('castle') == castle and scan.get('step') == order['step']
    completed = (active_scan and scan.get('end') in ('wrapped', 'stalled'))
    # A short list needs no walk only when there is no unfinished scan.
    # A partial OCR frame during a long walk must not confirm a launch.
    short_complete = len(present) < GENERAL_LIST_FULL and not active_scan
    if completed or short_complete:
        # Only a conclusive read consumes the verification request. Otherwise
        # the planner must be able to retry the roster probe.
        due = mem.get('roster_read_due') or {}
        due.pop(castle, None)
        # The same castle may be requested under the on-screen spelling
        # (イデ！ draws as イデ！): a complete read settles both entries.
        from .map import _castle_key, settle_launch_probes_from_roster
        for key in [k for k in due if _castle_key(k) == _castle_key(castle)]:
            due.pop(key, None)
        # A completed walk of the source list is the evidence a blind
        # world-map probe waits for (g1133: chapter 6 draws units as
        # portraits, so the Y view never showed the committed unit).
        settle_launch_probes_from_roster(mem, castle, present)
    if castle in _owned(mem):
        # A marching general the game stopped inside this castle is only
        # visible here: our own castles print no entry message. Continue his
        # order from this castle toward its original destination.
        _continue_transit_sorties(mem, castle, present)


def _fixed_castle_menu_move(screen, label):
    """Move within the two fixed castle-menu rows when OCR loses a label.

    ``classify_text`` can prove the active castle menu from its hand and row
    fragments even when one kana tile is unreadable. The row meanings are part
    of the game's fixed menu layout (しゅつげき at y=31, ステータス at y=47),
    so the visible hand row is enough for navigation. This fallback is used
    only after normal OCR-driven ``menu_to`` cannot decide.
    """
    rows = {'しゅつげき': 31, 'ステータス': 47}
    if screen.kind != 'castle_menu' or not screen.hand or label not in rows:
        return None
    x0, y0, _x1, _y1 = screen.hand
    row = y0 + 6
    if not (39 <= x0 <= 46 and row in (31, 47)):
        return None
    target = rows[label]
    if row == target:
        return 'here'
    return pad('down' if target > row else 'up')


def _check_source_castle(screen, mem, order):
    """Read the castle's name (ステータス) before sending anyone from it.

    g421 18:13: a Y jump to アルマムーン closed early, A opened the menu of
    the castle under the cursor - フーリック, where the hero stood - and the
    bot recorded どうし at アルマムーン and sent him to フーリック itself; the
    sortie went nowhere. Measured (isolated probe): ステータス shows
    「<name>じょう しゅうにゅう… しょうぐんNめい …」 beside the menu and B
    returns to it. ``None`` means verified: continue with しゅつげき.
    """
    step, source = order['step'], _source(order, mem)
    m = CASTLE_STATUS.search(screen.text)
    if m is None:
        if mem.get('castle_verified') == step:
            return None
        status_move = menu_to(screen, 'ステータス')
        actions = menu_confirm_actions(screen, 'ステータス', mem, move=status_move)
        if actions is None:
            move = _fixed_castle_menu_move(screen, 'ステータス')
            if move is None:
                return None               # unreadable menu: the old path holds with evidence
            actions = [pad('a')] if move == 'here' else [move]
        return _deploy_input(screen, mem, order, actions,
                             '出撃前に城のステータスで城名を確認')
    name = m.group(1)
    from .map import _castle_key
    if name == source or STATUS_NAMES.get(source) == name or _castle_key(name) == _castle_key(source):
        mem['castle_verified'] = step
        _observe_status_garrison(screen, mem, name=source)
        # The open castle menu belongs to the castle under the cursor, and its
        # status just named it: that is the cursor's position. g1163
        # 2026-11-11 00:07: after the jump to ながはま the estimate stayed on
        # あるまむーん, so the next home order pressed A on ながはま
        # (source_castle_mismatch) and lost ~20 s plus the hero-select jump.
        cell = chart.castles(mem.get('chapter') or 0).get(source)
        if cell:
            mem['cursor'], mem['uncertain'] = list(cell), False
        # Verification does not prove the status panel has closed. Its hand
        # is hidden while open, so attempting a sortie here can wait forever.
        # Keep closing only the positively identified panel until it is gone.
        return [pad('b')]
    mem.pop('castle_verified', None)
    cells = chart.castles(mem.get('chapter') or 0)
    label = next((k for k, v in STATUS_NAMES.items() if v == name and k in cells), name)
    if label not in cells:
        label = next((c for c in cells if _castle_key(c) == _castle_key(label)), label)
    if label in cells:
        mem['cursor'], mem['uncertain'] = list(cells[label]), False    # we know where we are now
        _observe_status_garrison(screen, mem, name=label)
    misses = _count_source_mismatch(mem, step, label)
    _record(mem, 'source_castle_mismatch', chart_step=step, source=source,
            observed_metric={'castle': name, 'misses': misses},
            reason=f'出撃元{source}のつもりで開いた城が{name}だったため出撃せず現在地を直して向かい直す')
    return [pad('b'), {'type': 'wait', 'ms': 500}, pad('b')]


def _observe_status_garrison(screen, mem, name):
    """Record the verified castle status panel's residents as its garrison.

    The sortie path records ``world.garrison`` only from the general list
    (``_observe_garrison``); the status panel this check opens shows the same
    residents but was read for the castle name alone, so a castle whose list
    never opened stayed "empty" while its panel was read on every order
    (docich#3963: ハヤク's panel read ラズベリー while ``world.garrison``
    held 0 generals). Reuse the house check's exact contract: the
    「しょうぐんNめい」 count must match the cleanly read names and no label
    may bleed into the name column (v678), else nothing is written.
    """
    from .house import _general_names, _names_at
    count = re.search(r'しょうぐん(\d+)めい', screen.text or '')
    names = _general_names(_names_at(screen, 144, 95, 159))
    if not count or len(names) != int(count[1]) or any(UNKNOWN in g for g in names):
        return
    _clear_absent_jump_targets(mem, names)
    world = _world(mem)
    world.setdefault('garrison_tick', {})[name] = int(mem.get('tick') or 0)
    if world.setdefault('garrison', {}).get(name) != names:
        world['garrison'][name] = names
        _record(mem, 'garrison_seen', castle=name,
                observed_metric=names[:8],
                reason='城ステータスの在城人数と氏名欄が一致したため在城一覧を記録')
    unknown = world.get('general_location_unknown')
    if isinstance(unknown, list):
        world['general_location_unknown'] = [g for g in unknown if g not in names]


def _count_source_mismatch(mem, step, label):
    """Count consecutive mismatches at the same wrong castle.

    Only the same wrong castle counts as the same failure: opening a different
    castle each time means the position estimate is being corrected and the
    march is making progress (g1133 2026-11-05 opened the home castle three
    times while aiming at オケアナ, which is the case this bounds).
    """
    misses = mem.setdefault('source_miss', {})
    seen = mem.setdefault('source_mismatch_castle', {})
    if seen.get(step) != label:
        misses[step] = 0
        seen[step] = label
    misses[step] = misses.get(step, 0) + 1
    return misses[step]


def _keep_last_castle(screen, mem, order):
    """Never send out the last general standing in any castle of ours.

    g421 18:55: フーリック had fallen, アルマムーン was our only castle and どうし
    its only general; he was sent to ドミノーラ, the empty castle was taken at
    18:57 and with no castle left the game ended (title, game_over). The
    isolated probe then showed the same with two castles: エシャロット left
    アルマムーン and ゼウス left フーリック, both empty at once. A sortie whose
    list shows one general, while no other castle of ours is known to keep
    one, is cancelled and waits (bounded) for another general. ``None`` lets
    the sortie go on.
    """
    if _is_boss_order(order, mem) or order.get('purpose') == 'move':
        return None                        # the boss battle ends the chapter; a move keeps one (_move_general_pick)
    source = _source(order, mem)
    present = _listed_generals(screen, mem, order)
    if (present is None or len(present) != 1 or source not in _owned(mem)
            or not _few_castles(mem) or _staffed_elsewhere(mem, source)):
        return None
    mem['last_castle_hold'] = {'castle': source, 'tick': int(mem.get('tick') or 0)}
    _plan_region(mem)['orders'][order['step']] = 'pending'
    _plan_region(mem)['active'] = None
    forget_picked(mem)
    _record(mem, 'sortie_held_last_castle', chart_step=order['step'], source=source,
            observed_metric=present[:4],
            reason=f'{source}の将軍が{len(present)}人で他の自軍城に待機将軍がいないため、全城を空にして落城・ゲームオーバーにならないよう出撃しない')
    return [pad('b'), {'type': 'wait', 'ms': 300}, pad('b')]


def _hold_guarded_sortie(mem, order, decision, reason, observed):
    orders = _plan_region(mem).setdefault('orders', {})
    # A cancel limit may have just retired the step (failed); an adjusted
    # step put back to pending was re-issued every 10 s (g1075 J2 x15).
    if orders.get(order['step']) != 'failed':
        orders[order['step']] = 'failed' if order['step'].startswith('I:') else 'pending'
    _plan_region(mem)['active'] = None
    # A sortie cancelled before its departure confirmation may return the
    # cards it had taken, so those kinds become unknown (not a guess).
    forget_picked(mem)
    _plan_region(mem).setdefault('sortie_general', {}).pop(order['step'], None)
    _plan_region(mem).setdefault('order_context', {}).pop(order['step'], None)
    # A step retired here ('failed') loses the rest of its plan context too;
    # a step put back to 'pending' is live and keeps it (docich#4054).
    drop_retired_step_context(mem)
    _mark_general_select_hold(mem, order)
    _close_general_select_visit(mem, order)
    _record(mem, decision, chart_step=order['step'], source=_source(order, mem),
            target=order['target'], observed_metric=observed, reason=reason)
    return [pad('b'), pad('b')]


def _settle_owned_target(mem, order):
    """Close a conquest order whose target is already ours as done.

    'pending' hands the stale attack back to every activation path and the
    deploy gate cancelled it again every observation (docich#5623: ch5 wave
    attacks on an already-taken バスカビル kept the month at zero launches);
    'failed' would feed the failure books and re-arm windows a conquest that
    simply happened without this march.
    """
    (_plan_region(mem).setdefault('orders', {}))[order['step']] = 'done'
    _plan_region(mem)['active'] = None
    forget_picked(mem)
    _plan_region(mem).setdefault('sortie_general', {}).pop(order['step'], None)
    _plan_region(mem).setdefault('order_context', {}).pop(order['step'], None)
    drop_retired_step_context(mem)
    _record(mem, 'sortie_settled_owned_target', chart_step=order['step'],
            source=_source(order, mem), target=order.get('target'),
            observed_metric={'source': _source(order, mem), 'target': order.get('target')},
            reason='攻撃目標の城は既に自軍のため出撃せず、征服済みの指示として閉じる')
    return [pad('b'), pad('b')]


def _hold_locked_boss(mem, order):
    """Recheck unsent active orders too; retain already-sent reconciliation."""
    status = (_plan_region(mem).get('orders') or {}).get(order['step'])
    if (status in ('launched', 'launched_unconfirmed')
            or _boss_target_unlocked(order, mem)):
        return None
    _flow(mem).pop('sortie_attempt', None)
    return _hold_guarded_sortie(mem, order, 'boss_target_locked',
            '章内の通常城をすべて制圧した現在の根拠がないため、未解放ボス城への未送信出撃を保留',
            {'chapter': mem.get('chapter'), 'captured': sorted(mem.get('captured') or [])})


def _settle_self_target_sortie(mem, order):
    """Close an impossible order whose source and destination are the same.

    A move from a castle to itself needs no input; treating it as pending
    re-enters the same picker forever.  The next plan rebuilds from the
    current garrisons, so a general who is not actually there is planned
    afresh instead of through a self-sortie.
    """
    target = order.get('target')
    general = _sortie_general(order, mem)
    present = _known_roster(mem, (_world(mem).get('garrison') or {}), target)
    arrived = bool(general and general in (present or ()))
    state = 'done' if order.get('purpose') == 'move' and arrived else 'failed'
    (_plan_region(mem).setdefault('orders', {}))[order['step']] = state
    _plan_region(mem)['active'] = None
    forget_picked(mem)
    _plan_region(mem).setdefault('sortie_general', {}).pop(order['step'], None)
    _plan_region(mem).setdefault('order_context', {}).pop(order['step'], None)
    drop_retired_step_context(mem)
    _record(mem, 'sortie_self_target_settled', chart_step=order['step'],
            source=_source(order, mem), target=order.get('target'),
            observed_metric={'source': _source(order, mem), 'target': order.get('target'),
                             'purpose': order.get('purpose'), 'state': state},
            reason='出撃元と出撃先が同じ不能な注文のため、ゲームへ確定せず計画として閉じる')
    return [pad('b'), pad('b')]


def _hold_unrouted_sortie(mem, order):
    from ..strategy import routes
    if order.get('source_probe') or order.get('roster_probe'):
        # A source/roster probe only opens the castle's general list; it does
        # not march.  The route gate cancelled it every time in chapter 3 and
        # the list was never read (owner 2026-11-23: normal sortie cancelled
        # with the general present).
        return None
    status = (_plan_region(mem).get('orders') or {}).get(order['step'])
    if status in ('launched', 'launched_unconfirmed'):
        return None
    source = _source(order, mem)
    if source and source == order.get('target'):
        return _settle_self_target_sortie(mem, order)
    if routes.order_allowed(mem, order, source):
        return None
    mem.pop('y_jump', None)
    _flow(mem).pop('sortie_attempt', None)
    if order.get('purpose') == 'attack' and order.get('target') in _owned(mem):
        # An attack on a castle already ours can never launch; handing it
        # back to 'pending' just re-arms the same stale step (docich#5623).
        return _settle_owned_target(mem, order)
    return _hold_guarded_sortie(mem, order, 'sortie_route_unverified',
            f"第{mem.get('chapter') or 0}話の既存城間ルートにない直行を取り消し、中継城経由で選び直す",
            {'source': _source(order, mem), 'target': order.get('target')})


def _refute_unplaced(mem, order):
    """The read list refutes "unplaced joiners stand here" for this castle
    until the unplaced set changes (g684 3-1 16:09-16:10: the same order
    was re-issued and cancelled every 10 s)."""
    refuted = mem.setdefault('unplaced_refuted_castles', {})
    previous = mem.get('unplaced_refuted') or {}
    if previous.get('castle'):
        refuted[previous['castle']] = dict(previous)
    mem['unplaced_refuted'] = {'castle': _source(order, mem), 'month': mem.get('month'),
                               'names': _unplaced_castle_generals(mem)}
    refuted[_source(order, mem)] = dict(mem['unplaced_refuted'])


def _keep_sortie_defender(screen, mem, order):
    if not _reserve_source_guard(order, mem):
        return None
    present = _listed_generals(screen, mem, order)
    if present is None:
        return _hold_deploy(screen, mem, order, '守備を残せる将軍一覧を読めないため出撃を保留')
    unavailable = _en_route(mem)[0] | set(_world(mem).get('general_location_unknown') or ())
    available = set(present) - unavailable
    if len(available) >= 2:
        (mem.get('source_location_rechecks') or {}).pop(_source(order, mem), None)
        return None
    source = _source(order, mem)
    recheck = _source_location_recheck(mem, source)
    if recheck is not None:
        recheck['attempts'] = min(SOURCE_LOCATION_RECHECK_LIMIT, recheck['attempts'] + 1)
        mem.setdefault('source_location_rechecks', {})[source] = recheck
        _record_source_defender_cancel(mem, order, present=present, available=sorted(available),
                                       gate=False)
        return _hold_guarded_sortie(mem, order, 'sortie_held_source_defender',
            '所在未確認の将軍を守備人数に含めず取り消し、同じ一覧の再確認を上限付きで残す',
            {'present': present[:8], 'available': sorted(available),
             'location_recheck_attempts': recheck['attempts']})
    (mem.get('source_location_rechecks') or {}).pop(source, None)
    # owner 2026-11-27: 守備を残せない城は、その月の出撃元として使えない。
    # 記録して次の計画で別の城（将軍2人以上）を選ばせる。同じ城で毎回
    # キャンセルを繰り返すと、月の予算を捨てて出撃0のまま終わる。
    depleted = mem.get('sortie_source_depleted')
    depleted = depleted if isinstance(depleted, dict) else {}
    depleted[source] = mem.get('month')
    mem['sortie_source_depleted'] = depleted
    _refute_unplaced(mem, order)
    _record_source_defender_cancel(mem, order, present=present, available=sorted(available))
    return _hold_guarded_sortie(mem, order, 'sortie_held_source_defender',
        '奪還・暫定攻撃の出撃元に待機将軍を1人残せないため出撃を取り消す',
        {'present': present[:8], 'available': sorted(available)})


def _keep_hero_guard(screen, mem, order):
    """An off-chart order never leaves the hero's castle thin (owner 2026-10-29).

    The real list is the evidence: with the hero present, the general who
    would leave must keep ``HERO_CASTLE_GUARD`` others beside him. A planned
    hero or a spare picked on this list counts as one companion leaving; the
    hero alone still goes as planned. Base chart and boss orders keep their
    own sequences, and our only castle may leave the hero alone (owner:
    otherwise nothing could attack).
    """
    if (_is_boss_order(order, mem) or len(_owned(mem)) == 1
            or not order['step'].startswith((chart_adjust.INTERIM_PREFIX, chart_adjust.PLAN_PREFIX))):
        return None
    present = _listed_generals(screen, mem, order)
    if present is None:
        return _hold_deploy(screen, mem, order, '主人公の城の守備人数を数える将軍一覧を読めないため出撃を保留')
    unavailable = _en_route(mem)[0] | set(_world(mem).get('general_location_unknown') or ())
    available = set(present) - unavailable
    general = order['general']
    if general == NAME or order.get('source_probe') is True:
        if not available - {NAME}:
            return None
        general = None
    if not chart_adjust.hero_guard_short(available, general):
        return None
    _refute_unplaced(mem, order)
    _record_source_defender_cancel(mem, order, present=present, available=sorted(available))
    return _hold_guarded_sortie(mem, order, 'sortie_held_hero_guard',
        f'主人公の城に主人公以外の将軍を{chart_adjust.HERO_CASTLE_GUARD}人残せないため出撃を取り消す',
        {'present': present[:8], 'available': sorted(available), 'general': order['general'],
         'guard': chart_adjust.HERO_CASTLE_GUARD})


def resume_sortie_step(screen: Screen, mem):
    """Close only the verified restored menu before fresh chapter/route survey."""
    pending = mem.get('resume_sortie_cancel')
    if not isinstance(pending, dict):
        return None
    if mem.get('chapter') and not mem.get('resume_chapter_pending'):
        mem.pop('resume_sortie_cancel', None)
        mem['world_map_due'] = True
        return None
    if screen.kind in BATTLE_FOREGROUND_KINDS or screen.kind == 'month_menu':
        return None
    from ..os_layer.screen import resume_sortie_panel
    pending['readings'] = min(12, int(pending.get('readings') or 0) + 1)
    if screen.kind == 'castle_menu' and pending['readings'] < 12:
        move = menu_to(screen, 'ステータス')
        if move is not None:
            _record(mem, 'resume_sortie_cancel', screen=screen.kind,
                    observed_metric={'readings': pending['readings'], 'chapter': None,
                                     'read_only_choice': 'ステータス'},
                    reason='出撃を取り消した城の実ステータスを開いて章を確認する')
            return [pad('a')] if move == 'here' else [move]
    safe_cancel = (resume_sortie_panel(screen)
                   or screen.kind == 'general_list')
    if not safe_cancel or pending['readings'] >= 12:
        _record(mem, 'situation_held', screen=screen.kind,
                reason='復元後の出撃画面を閉じた証拠と章を確認できないため承認せず保留')
        return []
    _record(mem, 'resume_sortie_cancel', screen=screen.kind,
            observed_metric={'readings': pending['readings'], 'chapter': None},
            reason='章表示のない復元済み出撃メニューを承認せず閉じて再観測する')
    return [pad('b')]


CHAPTER_PROBE_OPEN_LIMIT = 3   # status openings per month while the chapter is unknown
CHAPTER_PROBE_MAP_OPEN_LIMIT = 3   # field A presses per month that try to open the interior menu
CHAPTER_PROBE_MAIN_OPEN_LIMIT = 3  # メインメニュー openings per month while the chapter is unknown
# Screen kinds the chapterless probe owns: the free field and every menu on the
# map -> 城内メニュー (month layout) -> メインメニュー -> ステータス route.
CHAPTER_PROBE_KINDS = frozenset({'map', 'month_menu', 'main_menu', 'castle_menu', 'castle_info'})


def chapterless_status_step(screen: Screen, mem):
    """Open the castle status to learn the chapter when none is known.

    g1163 restarted chapter 8 after a game over with no chapter and every
    dispatch branch waiting for one, so the castle menu looped on B/A forever.
    The status panel names the castle; observe_events turns a name unique to
    one chapter into the chapter. A name still unresolved here is ambiguous.

    #4530: a battery-save resume left the same chapterless bot on the free
    map, where no flow ever opens a menu and the hold never ends. One measured
    A on the field opens the castle's interior menu (the month-menu layout),
    whose メインメニュー row is the only route to ステータス from there, so
    the probe walks map -> month_menu(メインメニュー) -> main_menu(ステータス)
    -> status panel. Every input is bounded per month; unreadable screens and
    foregrounds owned by someone else fail closed.
    """
    if mem.get('chapter'):
        mem.pop('chapter_probe', None)
        return None
    probe = mem.get('chapter_probe')
    if not isinstance(probe, dict) or probe.get('month') != mem.get('month'):
        probe = {'month': mem.get('month'), 'opens': 0, 'seen': []}
        mem['chapter_probe'] = probe
    panel = CASTLE_STATUS.search(screen.text)
    if panel:
        name = panel[1]
        if name not in probe['seen']:
            probe['seen'].append(name)
        _record(mem, 'chapter_probe_ambiguous', screen=screen.kind,
                observed_metric={'castle': name, 'opens': probe['opens']},
                reason='城名が複数の章に存在するため章を確定できない')
        return [pad('b')]
    if screen.kind == 'map':
        # A chapterless plan can never start, so an active order, a battle or
        # a monthly/repair session is the only way the field is already owned.
        # One bounded A opens the interior menu for the two-stage route below.
        if (_plan_region(mem).get('active') or mem.get('battle')
                or _flow(mem).get('month_sub') or _flow(mem).get('house')):
            return []
        presses = int(probe.get('map_presses') or 0)
        if presses >= CHAPTER_PROBE_MAP_OPEN_LIMIT:
            return []
        probe['map_presses'] = presses + 1
        _record(mem, 'chapter_probe_field_open', screen=screen.kind,
                observed_metric={'presses': probe['map_presses'], 'month': probe.get('month')},
                reason='章が未確定で計画も無いためAで城内メニューを開き、城名から章を確認する')
        return [pad('a')]
    if screen.kind == 'castle_info':
        # An information panel without a resolvable castle name carries no
        # chapter evidence; close it to reach the menu behind it.
        return [pad('b')]
    if screen.kind == 'month_menu':
        if month_confirmation_positions(screen):
            # A うむッ/いかんッ choice over the menu is declined, never
            # confirmed: B returns to the menu and the probe continues.
            return [pad('b')]
        # ready = menu hand in the grid, no confirmation/amount picker, and no
        # recruitment dialogue. An unreadable foreground holds: a selected
        # row's help line is decoration, not a dialogue owner.
        if not month_menu_ready(screen):
            return []
        presses = int(probe.get('main_opens') or 0)
        if presses >= CHAPTER_PROBE_MAIN_OPEN_LIMIT:
            return []
        move = menu_to(screen, 'メインメニュー')
        if move is None:
            return []
        if move != 'here':
            return [move]
        probe['main_opens'] = presses + 1
        _record(mem, 'chapter_probe_main_menu', screen=screen.kind,
                observed_metric={'opens': probe['main_opens'], 'month': probe.get('month')},
                reason='章が未確定のためメインメニューを開いてステータスへの経路を確保する')
        return [pad('a')]
    if int(probe.get('opens') or 0) >= CHAPTER_PROBE_OPEN_LIMIT:
        return []
    move = menu_to(screen, 'ステータス')
    if move is None:
        return []
    if move != 'here':
        return [move]
    probe['opens'] = int(probe.get('opens') or 0) + 1
    _record(mem, 'chapter_probe_status', screen=screen.kind,
            observed_metric={'opens': probe['opens'], 'month': probe.get('month')},
            reason='章が未確定のため城のステータスを開いて城名から章を確認する')
    return [pad('a')]


SORTIE_CANCEL_READ_LIMIT = 12  # one bounded, identity-owned refusal episode


def _sortie_decline_panel(screen):
    """Recognize the measured refusal layout independently of carried cards.

    The inventory reader intentionally requires the hand on YES. Reusing it
    after moving down would reject NO and recreate the confirmation hold.
    Unknown card names do not authorize departure, but need not prevent NO.
    """
    if screen.kind not in {'sortie_confirm', 'yes_no', 'text', 'unknown'}:
        return False
    rows = {line.y: line for line in screen.lines}
    choices = {111: 'うむッ!', 127: 'いかんッ!'}
    if any(tuple((x, ch) for x, ch in rows[y].cells if x >= 160) !=
           tuple((160 + 8 * i, ch) for i, ch in enumerate(label))
           for y, label in choices.items() if y in rows):
        return False
    return (31 in rows and rows[31].span(80, 128) == 'しょうぐん'
            and 47 in rows and rows[47].span(136, 176) == 'きりふだ'
            and 95 in rows and rows[95].span(136, 184) == 'ーしゅつげき'
            and rows[95].span(192, 240) == 'しますか?ー'
            and 111 in rows and rows[111].span(160, 200) == 'うむッ!'
            and 127 in rows and rows[127].span(160, 208) == 'いかんッ!')


def _cancelled_sortie_step(screen, mem, owner):
    """Try NO once, only after a later observation reads its actual cursor.

    This owns UI cancellation, never a departure, payment or stock receipt.
    The owner remains until an observed map/castle backout. A missed input,
    unread hand or animation cannot renew its finite observation budget.
    """
    reads = owner.get('decline_reads', 0)
    reads = reads if type(reads) is int and 0 <= reads <= SORTIE_CANCEL_READ_LIMIT else SORTIE_CANCEL_READ_LIMIT
    if reads >= SORTIE_CANCEL_READ_LIMIT:
        _record(mem, 'situation_held', screen=screen.kind,
                reason='出撃拒否の有限観測を終えても実画面の取消を確認できないため承認せず保留')
        return []
    owner['decline_reads'] = reads + 1
    if screen.kind in {'general_list', 'card_select'}:
        # Refusal may return through these existing sortie menus. B is only a
        # bounded backout request; it does not establish arrival or completion.
        owner.pop('decline_ready_tick', None)
        return [pad('b')] if owner.get('decline_sent') is True else []
    # g1133 decision-003: the decline cursor's left edge jitters x0 138/139
    # like the card_select hand; both are the same measured sprite.
    refusal_hands = ((138, 105, 156, 118), (138, 105, 158, 118),
                     (138, 121, 156, 134), (138, 121, 158, 134),
                     (139, 105, 156, 118), (139, 105, 158, 118),
                     (139, 121, 156, 134), (139, 121, 158, 134))
    if not _sortie_decline_panel(screen) or screen.hand not in refusal_hands:
        owner.pop('decline_ready_tick', None)
        _record(mem, 'situation_held', screen=screen.kind,
                reason='出撃拒否の選択肢と現在カーソルを確認できないため承認せず保留')
        return []
    if owner.get('decline_sent') is True:
        return []  # even a missed refusal A is not an unlimited confirm loop
    current = _current(screen)
    if current is None or current[2] not in {'うむッ!', 'いかんッ!'}:
        owner.pop('decline_ready_tick', None)
        return []
    row = next(line for line in screen.lines if line.y == 31)
    general = row.span(16, 80).strip()
    if (not general or UNKNOWN in general
            or general_max_hp('しゅじんこう' if general == NAME else general) is None
            or owner.get('decline_general', general) != general):
        owner.pop('decline_ready_tick', None)
        return []  # a different actor cannot inherit the prior navigation
    move = menu_move(screen, 'いかんッ!')
    confirm_batch = menu_confirm_batch(screen, 'いかんッ!', move, mem)
    tick = mem.get('tick')
    previous = owner.get('decline_ready_tick')
    if confirm_batch is not None:
        owner['decline_sent'] = True
        _record(mem, 'sortie_cancel_requested', chart_step=owner['step'],
                screen=screen.kind, observed_metric={'choice': 'いかんッ!', 'readings': reads + 1,
                                                     'batch': True},
                resulting_event='refusal_planned_not_yet_confirmed',
                reason='現在カーソルと拒否行の完全な経路を確認したため移動と出撃拒否をまとめて要求')
        return confirm_batch
    if move == 'here':
        if (type(tick) is not int or type(previous) is not int or tick != previous + 1
                or owner.get('decline_general') != general):
            owner.pop('decline_ready_tick', None)
            return []  # only a fresh readback of our previous direction may confirm
        owner['decline_sent'] = True
        _record(mem, 'sortie_cancel_requested', chart_step=owner['step'],
                screen=screen.kind, observed_metric={'choice': 'いかんッ!', 'readings': reads + 1},
                resulting_event='refusal_planned_not_yet_confirmed',
                reason='別観測で拒否行のカーソルを確認したため出撃拒否を要求')
        return [pad('a')]
    if move is not None:
        owner['decline_ready_tick'] = tick if type(tick) is int and tick >= 0 else None
        owner['decline_general'] = general
        return move_actions(move)  # visible row only; never guess a direction or confirm YES
    owner.pop('decline_ready_tick', None)
    return []


def boss_stock_restart_step(screen: Screen, mem):
    """Keep ownership of a partly read sortie confirmation while backing out."""
    from ..os_layer.roster import run_identity
    if screen.kind in {'map', 'castle_menu'}:
        # These observed backouts finish the old UI episode before normal
        # map_step can open a new survey/Y view with a different owner.
        owner = mem.get('boss_stock_cancelled')
        if (isinstance(owner, dict) and owner.get('identity') == run_identity(mem.get('_run_identity'))
                and owner.get('chapter') == mem.get('chapter')
                and _plan_region(mem).get('active') in (None, owner.get('step'))):
            _record(mem, 'sortie_cancel_backout_observed', screen=screen.kind,
                    reason='自由マップまたは城メニューへの復帰を観測し出撃取消ownerを解除')
        for key in ('boss_stock_restart', 'boss_stock_cancelled', 'boss_stock_cancelled_identity',
                    'boss_card_hold', 'boss_card_hold_scope'):
            mem.pop(key, None)
        return None
    rows = {line.y: line for line in screen.lines}
    partial_confirmation = (screen.kind in {'yes_no', 'text', 'unknown'}
            and 31 in rows and rows[31].span(80, 128) == 'しょうぐん'
            and 47 in rows and rows[47].span(136, 176) == 'きりふだ'
            and 111 in rows and rows[111].span(160, 200) == 'うむッ!'
            and 127 in rows and rows[127].span(160, 208) == 'いかんッ!')
    cancelled = mem.get('boss_stock_cancelled')
    if cancelled:
        if isinstance(cancelled, dict) and (
                not isinstance(cancelled.get('step'), str) or not cancelled['step']
                or type(cancelled.get('chapter')) is not int
                or _plan_region(mem).get('active') not in (None, cancelled.get('step'))
                or cancelled.get('chapter') != mem.get('chapter')
                or 'identity' not in cancelled
                or cancelled['identity'] != run_identity(mem.get('_run_identity'))):
            mem.pop('boss_stock_cancelled', None)
            mem.pop('boss_stock_cancelled_identity', None)
            return None
        # Legacy boolean latches have no step evidence. Keep their original
        # confirmation guard, but never claim a new card/actor/survey view.
        held_kinds = {'sortie_confirm', 'unknown'}
        if isinstance(cancelled, dict):
            held_kinds.update({'card_select', 'general_list', 'map_target', 'world_map'})
        elif screen.kind in {'card_select', 'general_list', 'map_target', 'world_map'}:
            mem.pop('boss_stock_cancelled', None)
            mem.pop('boss_stock_cancelled_identity', None)
            return None
        owned_fragment = (isinstance(cancelled, dict)
            and screen.kind in {'yes_no', 'text'}
            and 31 in rows and rows[31].span(80, 128) == 'しょうぐん'
            and 47 in rows and rows[47].span(136, 176) == 'きりふだ'
            and (111 in rows and rows[111].span(160, 200) == 'うむッ!'
                 or 127 in rows and rows[127].span(160, 208) == 'いかんッ!'))
        if screen.kind in held_kinds or partial_confirmation or owned_fragment:
            if isinstance(cancelled, dict):
                return _cancelled_sortie_step(screen, mem, cancelled)
            _record(mem, 'situation_held', screen=screen.kind,
                    reason='取り消し上限後も同じ出撃確認が残るため承認せず保留')
            return []
    restarting = mem.get('boss_stock_restart')
    if not isinstance(restarting, dict):
        return None
    order = _order(mem)
    kind = screen.kind
    if restarting.get('cancel_only') is True:
        order = next((row for row in chart.orders(mem.get('chapter') or 0)
                      if row['step'] == restarting.get('step') and _is_boss_order(row, mem)), None)
        if (_plan_region(mem).get('active') not in (None, restarting.get('step')) or 'identity' not in restarting
                or restarting['identity'] != run_identity(mem.get('_run_identity'))):
            order = None  # a different actor/order keeps its own foreground
    if order is None or restarting.get('step') != order['step']:
        mem.pop('boss_stock_restart', None)
        return None
    fade = kind == 'unknown' and not partial_confirmation
    if kind not in {'general_list', 'card_select', 'sortie_confirm', 'map_target', 'world_map'}:
        # The action label can lose a glyph and classify as generic yes/no.
        # Retain only this measured status+carry+choice layout; unrelated
        # events, battle menus and monthly confirmations keep their owners.
        if not partial_confirmation and not fade:
            return None
    restarting['readings'] = int(restarting.get('readings') or 0) + 1
    if restarting['readings'] >= 12:
        mem.pop('boss_stock_restart', None)
        mem['boss_stock_cancelled'] = {'step': order['step'], 'chapter': mem.get('chapter'),
                                       'identity': run_identity(mem.get('_run_identity'))}
        mem.pop('boss_stock_cancelled_identity', None)
        actions = _hold_guarded_sortie(mem, order, 'boss_stock_restart_deferred',
            '選択画面の取り消し確認が上限に達したため、承認せず出撃を取り消す',
            {'screen': kind, 'readings': 12})
        return [] if fade else actions
    return [] if fade else [pad('b')]


def _empty_card_select_step(screen, mem, order):
    """Use the empty picker as a structured zero-stock read.

    docich#5903/#5904/#5907: chapter 7's picker was not a malformed inventory
    window at all. It explicitly said 「きりふだはありません……」. Treating that
    receipt as unreadable kept the ledger unknown, so the replanner demanded
    the same opening cards forever and every departure was cancelled empty.
    A proven empty picker is a complete field-inventory read: write zero stock,
    satisfy the census reservation, and drop only the copies that cannot be
    picked before continuing to the confirmation panel.
    """
    if not _empty_card_select(screen):
        return None
    step = order['step']
    census_was_due = card_census_booking.due(mem) is not None
    # This panel is readable positive evidence about the inventory, so the
    # source is not an unreadable-card source any more.
    unreadable_card_block.clear(mem, source=_source(order, mem))
    observe_full_card_inventory(mem, [])
    mem.pop(BALMUNG_HELD, None)
    # Drift records inside the full read may themselves book a census. This
    # receipt is already that complete inventory proof, so every such
    # reservation is satisfied rather than re-armed into another abort.
    card_census_booking.clear(mem)
    picked = mem.setdefault('picked', [])
    planned = list(_deploy_cards(order, mem))
    unpicked = list(planned)
    for card in picked:
        if card in unpicked:
            unpicked.remove(card)
    if unpicked:
        mem.setdefault('card_drop', {}).setdefault(step, []).extend(unpicked)
    for key in ('card_unreadable', 'card_skip_departure'):
        (mem.get(key) or {}).pop(step, None)
    misses = mem.get('card_miss') or {}
    for key in [key for key in misses if key == step or key.startswith(step + ':')]:
        misses.pop(key, None)
    _record(mem, 'card_select_empty',
            **_deploy_context(order, mem, expected_metric={'cards': planned}),
            cards=unpicked,
            observed_metric={'planned': planned, 'dropped': unpicked, 'picked': list(picked),
                             'census_due_cleared': census_was_due,
                             'evidence': 'measured_empty_card_select'},
            resulting_event='empty_inventory_departure',
            reason='切り札選択画面が「きりふだはありません」を示すため、全所持を0として確定し、選べない計画札を外して携行確認へ進む')
    return [pad('b')]


def deploy_step(screen: Screen, mem, *, frame=None):
    restart = boss_stock_restart_step(screen, mem)
    if restart is not None:
        return restart
    order = _order(mem)
    kind = screen.kind
    if kind in {'castle_menu', 'general_list'}:
        mem.pop('boss_card_hold', None)  # observed backout/new actor selection, never a requeued intent
        mem.pop('boss_card_hold_scope', None)
    if order is None:
        # Menus we did not open (e.g. confirm pressed by an earlier fallback).
        return [pad('b')]
    if kind in {'card_select', 'sortie_confirm'}:
        # Reaching the cards/confirmation is the evidence that the list's last
        # A moved the flow. It also separates a normal re-entry from a stuck
        # confirm (M3, v1624 review).
        _note_general_select_transition(mem, order)
    if (kind != 'sortie_confirm'
            and (_plan_region(mem).get('orders') or {}).get(order['step']) != 'launched_unconfirmed'):
        # docich#5146: the blind-approve allowance and its miss budget belong
        # to one uninterrupted confirmation round. Any other observed screen
        # means the panel was left (a battle can swallow the blind A and drop
        # the flow back through the menus), so the re-entered confirmation
        # gets its own single blind approval instead of inheriting the spent
        # flag and cancelling on its third unreadable observation. An
        # unconfirmed launch keeps the flag: its menu reads reconcile the
        # previous departure, they do not rearm it (map.py order_start).
        for key in ('sortie_confirm_miss', 'sortie_confirm_blind'):
            (mem.get(key) or {}).pop(order['step'], None)
    if ('_run_identity' in mem
            and (_plan_region(mem).get('orders') or {}).get(order['step']) != 'launched_unconfirmed'):
        # The deploy continuation (castle menu, general list, card select,
        # sortie confirm) runs without ``_ready``: an adopted interim order
        # can outlive the run map receipt that verified its endpoints, so a
        # later call with a missing/invalid run identity must not steer or
        # confirm it. Stop the unsent order before any confirmation side
        # effect, exactly like the map layer's precondition gate; the next
        # observation backs out of the menu through the order-less path.
        # ``decide()`` always supplies the identity key and None must not
        # opt out of the check (see ``_ready``). A launched sortie keeps its
        # reconciliation: the departure already happened, so the
        # verification path below still owns the screen.
        cells = chart.castles(mem.get('chapter') or 0)
        source = _source(order, mem)
        if source not in cells or order.get('target') not in cells:
            from ..os_layer.roster import run_identity
            # Keep this a hold: the generic no-input fallback must not turn a
            # map-unverifiable confirmation screen into a blind input.
            mem['_map_registration_hold'] = True
            _record(mem, 'order_precondition_lost', chart_step=order['step'],
                    source=source, target=order.get('target'),
                    observed_metric={'identity': run_identity(mem.get('_run_identity')),
                                     'chapter': mem.get('chapter'),
                                     'registered': sorted(cells)},
                    reason='このランの地図に出撃元・目標城の登録座標がそろわないため、未送信の出撃を取り消して指示を選び直す')
            _plan_region(mem)['active'] = None
            forget_picked(mem)
            return []
    routed = _hold_unrouted_sortie(mem, order)
    if routed is not None:
        return routed
    locked = _hold_locked_boss(mem, order)
    if locked is not None:
        return locked
    if kind == 'general_list' and (_plan_region(mem).get('orders') or {}).get(order['step']) != 'launched_unconfirmed':
        # A newly selected sortie may use a different actor. An interrupted
        # departure instead retains its evidence for source reconciliation.
        _plan_region(mem).setdefault('order_context', {}).pop(order['step'], None)
        _plan_region(mem).setdefault('sortie_general', {}).pop(order['step'], None)
    if (_broken_hero_order(order, mem)
            and kind != 'general_list'
            and not (kind == 'castle_menu' and _hero_source_alternative(order, mem))):
        return _cancel_broken_hero_sortie(mem, order)
    if _retake_reserved(order, mem):
        return _hold_guarded_sortie(mem, order, 'sortie_held_target_reserved',
            '同じ奪還先へ向かう部隊が既にいるため重複出撃を取り消す',
            {'target': order['target']})
    if kind in {'castle_menu', 'general_list'} and _roster_probe_already_fresh(mem, order):
        return _finish_fresh_roster_probe(mem, order,
            [pad('b')] if kind == 'castle_menu' else [pad('b'), pad('b')])
    if kind != 'general_list' and _source_spare_missing(order, mem, allow_probe=kind == 'castle_menu'):
        _record_source_defender_cancel(mem, order,
            present=(_world(mem).get('garrison') or {}).get(_source(order, mem)))
        return _hold_guarded_sortie(mem, order, 'sortie_held_source_defender',
            '出撃元の記録で待機将軍を1人残せないため出撃を取り消す',
            {'present': (_world(mem).get('garrison') or {}).get(_source(order, mem))})
    if kind == 'castle_menu':
        checked = _check_source_castle(screen, mem, order)
        if checked is not None:
            return checked
        (mem.get('source_miss') or {}).pop(order['step'], None)
        sortie_move = menu_to(screen, 'しゅつげき')
        actions = menu_confirm_actions(screen, 'しゅつげき', mem, move=sortie_move)
        if actions is None:
            move = _fixed_castle_menu_move(screen, 'しゅつげき')
            if move is None:
                # No hand (or unreadable menu): hold with evidence instead of a
                # silent empty plan that never advances and never explains itself.
                return _hold_deploy(screen, mem, order, '出撃メニューのしゅつげきをカーソルで判定できないため保留')
            actions = [pad('a')] if move == 'here' else [move]
        return _deploy_input(screen, mem, order, actions,
                             '出撃メニューを選択')
    if kind == 'general_list' and CASTLE_STATUS.search(screen.text or ''):
        # The ステータス panel the source check opens (its hand is hidden, so a
        # stray sprite can make it read as the general list). It is that
        # check's screen: let it read the castle name and close the panel.
        # v667 pressed B here without verifying, so the check reopened the
        # panel forever (g1163 2026-11-11 15:28-15:30 at オシロガ, ten orders).
        # A panel that keeps coming back after the name was verified still
        # cancels the order within a bound.
        misses = mem.setdefault('castle_status_as_list', {})
        if mem.get('castle_verified') == order['step']:
            misses[order['step']] = int(misses.get(order['step']) or 0) + 1
        _record(mem, 'castle_status_not_list', **_deploy_context(order, mem), castle=_source(order, mem),
                observed_metric={'count': int(misses.get(order['step']) or 0)},
                reason='将軍一覧ではなく城のステータス表示のため、出撃元の城名確認として読んで閉じる')
        if int(misses.get(order['step']) or 0) > CASTLE_STATUS_AS_LIST_LIMIT:
            misses.pop(order['step'], None)
            _finish_order(mem, 'failed', deviation_reason='出撃一覧の代わりに城のステータス表示が開き続けた',
                          reason='城のステータス表示から出撃一覧へ進めないため指示を取り消す')
            return [pad('b'), pad('b')]
        return _check_source_castle(screen, mem, order)
    if kind == 'general_list':
        guarded = _general_select_budget(screen, mem, order)
        if guarded is not None:
            return guarded
        rechecked = _corridor_roster_recheck(screen, mem, order)
        if rechecked is not None:
            return rechecked
        picked = _cursor_order_pick(screen, mem, order)
        if picked is not None:
            return picked
        if order.get('corridor') is True:
            return _corridor_list_end(screen, mem, order)
        walk = _general_list_scan(screen, mem, order)
        if walk is not None:
            _note_general_select(screen, mem, order, 'scan')
            return _deploy_input(screen, mem, order, walk, '出撃元の将軍一覧を下へ送って画面外の将軍を読む')
        scan = mem.get('general_list_scan') or {}
        named_stop = (scan.get('end') == 'named' and scan.get('step') == order['step']
                      and scan.get('castle') == _source(order, mem))
        _observe_garrison(screen, mem, order, complete=not named_stop)
        if order.get('roster_probe') is True:
            # docich#3515: a read-only launch verification. The roster read
            # above settled any blind probe for this castle (still-listed
            # rolls the phantom launch back to pending). Back out without
            # selecting or sending; the reopened order re-sends next.
            present = _listed_generals(screen, mem, order)
            source = _source(order, mem)
            verified = source not in (mem.get('roster_read_due') or {})
            if present is not None:
                # The read is the evidence: joiners this castle was expected
                # to hold are refuted when the list does not show them, so a
                # one-general castle is not probed again for the same set.
                _refute_unplaced(mem, order)
            # Owner 2026-11-23: a completed confirmation read must arm the
            # source-probe cooldown.  Without it the rebuilt plan minted a new
            # roster_probe step every observation and reopened the same list
            # (ch6 8-8: アルマムーン→オケアナ, 40 reads in ~20 s).
            mem.setdefault('arrival_probe_tick', {})[source] = int(mem.get('tick') or 0)
            (mem.get('roster_read_due') or {}).pop(source, None)
            _record(mem, 'roster_probe_complete' if verified else 'roster_probe_incomplete',
                    **_deploy_context(order, mem), castle=source,
                    observed_metric={'generals': list(present or [])[:12], 'roster_read': verified},
                    reason='出撃元一覧の読取結果を記録し、未確定なら次回の再読取要求を保持する')
            _finish_order(mem, 'done',
                          reason='読取のみの指示を終了し、未確定なら次回再試行する')
            return [pad('b'), pad('b')]
        if (_plan_region(mem).get('orders') or {}).get(order['step']) == 'launched_unconfirmed':
            return _verify_sortie_source(screen, mem, order)
        guard = _keep_sortie_defender(screen, mem, order)
        if guard is not None:
            return guard
        guard = _keep_last_castle(screen, mem, order)
        if guard is not None:
            return guard
        guard = _keep_hero_guard(screen, mem, order)
        if guard is not None:
            return guard
        if order.get('purpose') == 'move':
            actions = _move_general_pick(screen, mem, order)
            # deploy_step has no local ``step`` (M1, v1624 review): the move
            # order's own step names its general_override row.
            target = ((_plan_region(mem).get('general_override') or {}).get(order['step'])
                      or order.get('general'))
            _note_general_select(screen, mem, order,
                                 ('a' if actions and actions[-1] == pad('a')
                                  else ('move' if _selection_direction(actions) else 'hold')),
                                 target=target, move=actions)
            return actions
        # A readable list is the selection evidence. Boss orders used to
        # force the chart hero and discard the actual substitute identity.
        # Prefer an idle companion when the planned attacker is the hero;
        # preserve a chart's explicit non-hero role.
        if order['general'] == NAME or _is_boss_order(order, mem) or order.get('source_probe') is True:
            _plan_region(mem).setdefault('sortie_general', {}).pop(order['step'], None)
            _plan_region(mem).setdefault('order_context', {}).pop(order['step'], None)
            (mem.get('sortie_actor_miss') or {}).pop(order['step'], None)
            present = _listed_generals(screen, mem, order)
            visible = set(_present_generals(screen) or ())
            scan = mem.get('general_list_scan')
            scan_completed = (isinstance(scan, dict) and scan.get('step') == order['step']
                              and scan.get('castle') == _source(order, mem) and bool(scan.get('end')))
            failure_metric = _strict_roster_failure_metric(
                screen, present, visible, scan_completed=scan_completed)
            narrowed = False
            if failure_metric['strict_failure_count']:
                hold_count = int((mem.get('general_list_hold') or {}).get(order['step']) or 0) + 1
                scan_backed = (_scan_backed_roster(screen, mem, order, visible)
                               if hold_count >= GENERAL_LIST_SCAN_RECOVERY_AFTER else None)
                if scan_backed is None:
                    return _hold_general_list_bounded(screen, mem, order,
                        '出撃一覧の本人・カーソルを確認できないため保留', 'roster_unreadable',
                        extra_metric=failure_metric)
                present, scan = scan_backed
                narrowed = True
                _note_scan_backed_recovery(screen, mem, order, scan,
                                           {**failure_metric, 'hold_count': hold_count})
            candidates = (_order_hero_alternatives(order, mem, present)
                          if order['general'] == NAME or _is_boss_order(order, mem)
                          or order.get('source_probe') is True else [])
            unavailable = (_en_route(mem)[0]
                           | set(_world(mem).get('general_location_unknown') or ()))
            probe_hero_fallback = (
                not candidates and order.get('source_probe') is True
                and order.get('purpose') != 'move'
                and hero_attack_sortie_allowed(order, mem)
                and NAME in present and NAME not in unavailable)
            if (not candidates and not probe_hero_fallback
                    and order.get('source_probe') is True
                    and order.get('purpose') in ('attack', 'retake')
                    and not _is_boss_order(order, mem)
                    and present and len(present) == len(set(present))
                    and (len(present) < GENERAL_LIST_FULL or scan_completed)):
                # A source probe is evidence gathering with an opportunistic
                # sortie attached.  Once the complete list proves that no
                # sendable spare exists, the negative read is the result: it
                # is not a failed launch attempt (#7330).
                source = _source(order, mem)
                _refute_unplaced(mem, order)
                mem.setdefault('arrival_probe_tick', {})[source] = int(mem.get('tick') or 0)
                (mem.get('roster_read_due') or {}).pop(source, None)
                _finish_order(mem, 'done', terminal_decision='source_probe_no_sendable_actor',
                              observed_metric={'generals': list(present)[:12],
                                               'scan_completed': scan_completed},
                              source=source,
                              reason='出撃元一覧に送れる余剰がないため、読取結果だけを確定して指示を終える')
                return [pad('b'), pad('b')]
            floor = _staging_probe_floor(mem, order, present, unavailable)
            if floor is not None:
                source = _source(order, mem)
                mem.setdefault('arrival_probe_tick', {})[source] = int(mem.get('tick') or 0)
                (mem.get('roster_read_due') or {}).pop(source, None)
                _finish_order(mem, 'done', terminal_decision='source_probe_no_sendable_actor',
                              observed_metric={'generals': list(present or ())[:12], 'keep': floor},
                              source=source,
                              reason='拠点の実一覧では残留人数を割るため、ボスへ送らず読取結果だけを確定する')
                return [pad('b'), pad('b')]
            fallback_hero = False
            if _is_boss_order(order, mem) and not candidates:
                # Owner 2026-12-12: the hero never sorties alone against a
                # boss, whatever the wait. A defeat is game over and a restart
                # from chapter 1 (g1635 ch12 クーモン). The bounded wait still
                # records its timeout receipt, but the order keeps waiting for
                # an eligible companion instead of falling back to the hero.
                expired = _boss_companion_wait_expired(mem, order)
                return _hold_guarded_sortie(mem, order, 'boss_companion_required',
                    '十分な能力の代役を実一覧で確認できないため、主人公を出さずに待つ',
                    {'present': present[:8], 'hero_forbidden': True,
                     'wait_expired': expired})
            if (not candidates and order['general'] == NAME
                    and order.get('purpose') != 'move'
                    and not hero_attack_sortie_allowed(order, mem)):
                return _hold_guarded_sortie(mem, order, 'hero_sortie_forbidden',
                    'この章では主人公の攻撃出撃が禁止されているため、代役のいる城を待つ',
                    {'present': present[:8], 'hero_forbidden': True,
                     'chapter': mem.get('chapter')})
            general = (candidates[0] if candidates
                       else (NAME if fallback_hero or probe_hero_fallback else order['general']))
            # A stale override is not a receipt, and a companion selected in
            # this list must not inherit the hero's depleted-egg guard.
            _plan_region(mem).setdefault('general_override', {}).pop(order['step'], None)
            if general != order['general']:
                _plan_region(mem)['general_override'][order['step']] = general
            bound_general = _sortie_general(order, mem)
            if fallback_hero and ((order.get('_execution_bound') is True and bound_general != NAME)
                                  or _broken_hero_order(order, mem) or _boss_egg_depleted(order, mem)):
                _finish_order(mem, 'failed',
                              deviation_reason='代役待ち上限後も主人公の卵・修復状態が出撃条件を満たさない',
                              observed_metric={'general': NAME, 'bound_general': bound_general,
                                               'egg_uses': egg_memory.current_uses(mem, NAME),
                                               'broken': (mem.get('house_eggs') or {}).get(NAME, {}).get('broken') is True},
                              source=_source(order, mem),
                              reason='主人公単独出撃の安全条件を満たさないため、代役不在のボス注文を終了する')
                return [pad('b'), pad('b')]
            if general not in present or general in _en_route(mem)[0]:
                holds = mem.setdefault('boss_absent', {})
                holds[order['step']] = holds.get(order['step'], 0) + 1
                if holds[order['step']] >= BOSS_ABSENT_LIMIT:
                    holds.pop(order['step'], None)
                    (mem.get('target_cancel') or {}).pop(order['step'], None)
                    _note_general_select_strike(mem, order)
                    _finish_order(mem, 'failed', deviation_reason=f"{general}が出撃元で待機していない",
                                  observed_metric=present[:8], source=_source(order, mem),
                                  reason='出撃できる本人を有限回の一覧読取で確認できず指示を取り消す')
                    return [pad('b'), pad('b')]
                return _hold_deploy(screen, mem, order, '出撃できる本人が一覧にいないため保留')
            if _broken_hero_order(order, mem):
                return _cancel_broken_hero_sortie(mem, order)
            if _boss_egg_depleted(order, mem):
                return _hold_guarded_sortie(mem, order, 'boss_sortie_cancelled_for_egg',
                    '代役がいないため主人公の卵回復を待つ',
                    {'general': NAME, 'egg_uses': egg_memory.current_uses(mem, NAME)})
            (mem.get('boss_absent') or {}).pop(order['step'], None)
            move = _list_menu_to(screen, mem, order, general)
            if move is None:
                return _hold_general_list_bounded(screen, mem, order,
                    '選択本人へカーソルを合わせられないため保留', 'cursor_unreachable',
                    extra_metric=failure_metric if narrowed else None)
            if narrowed and move == 'here' and not _cursor_strictly_confirmed(screen, general):
                return _hold_general_list_bounded(screen, mem, order,
                    '選択本人の行とカーソルを厳密に確認できないため保留', 'cursor_unconfirmed',
                    extra_metric={**failure_metric, 'selected_general': general})
            (mem.get('general_list_hold') or {}).pop(order['step'], None)
            def note_confirmed_general():
                _plan_region(mem).setdefault('sortie_general', {})[order['step']] = general
                if general != order['general'] and general != NAME:
                    _record(mem, 'hero_priority_selected', **_deploy_context(order, mem),
                            observed_metric={'present': present[:8], 'selected': general},
                            reason='主人公の敗北でゲームオーバーになる危険を避け、実在する待機将軍を先発にする')
                elif probe_hero_fallback:
                    _record(mem, 'probe_hero_fallback_selected', **_deploy_context(order, mem),
                            observed_metric={'present': present[:8], 'selected': general,
                                             'chapter': mem.get('chapter')},
                            reason='実一覧に代役がおらず、主人公の攻撃が許される序盤章のため主人公を選ぶ')
                elif fallback_hero:
                    _record(mem, 'boss_companion_hero_fallback', **_deploy_context(order, mem),
                            observed_metric={'present': present[:8], 'selected': general},
                            reason='代役待ち上限後、出撃元の実一覧で主人公を確認したため単独でボスへ出撃する')
            if move == 'here':
                note_confirmed_general()
                _note_general_select(screen, mem, order, 'a', target=general)
                return _deploy_input(screen, mem, order, [pad('a')], '実一覧の出撃本人を選択')
            selection_actions = _general_selection_actions(screen, general, move, mem)
            selection_confirmed = selection_actions[-1] == pad('a')
            if selection_confirmed:
                note_confirmed_general()
            _note_general_select(screen, mem, order,
                                 'a' if selection_confirmed else 'move',
                                 target=general, move=selection_actions)
            return _deploy_input(screen, mem, order, selection_actions,
                                 '主人公以外の待機将軍を優先して選択カーソルを移動')
        empty_list = 'おりません' in screen.text
        if not screen.hand and not empty_list:
            return _hold_general_list_bounded(screen, mem, order,
                '将軍選択カーソルを判定できないため入力を保留', 'cursor_unreadable')
        general = _plan_region(mem).get('general_override', {}).get(order['step'], order['general'])
        move = _list_menu_to(screen, mem, order, general) if screen.hand else None
        if move is None:
            # The chart's general is not at this castle (routed or lost).
            # Whoever is actually here goes instead, so the castle, later
            # steps and the boss condition stay reachable.
            # An empty list message is not a general name.
            ui = {'しゅつげき', 'ステータス', 'しょうぐんは', 'おりません', 'おりません……'}
            present = [] if empty_list else [w for x, y, w in _options(screen) if x > 100 and w not in ui
                                             and not re.search(r'\d', w) and 'おりません' not in w]
            present = [g for g in present if g not in _en_route(mem)[0]]
            # Never send the hero in place of a missing general: a lost
            # attack ends the game, and the hero alone at the source would
            # leave it empty (2-C1 in g421 sent どうし 22 times this way).
            # The source fallback or the order's failure takes over instead.
            if NAME in present:
                present.remove(NAME)
                _record(mem, 'hero_substitute_refused', chart_step=order['step'],
                        strategy_variant='hero_substitute_refused',
                        observed_metric={'present': [NAME, *present][:8]},
                        reason='計画の将軍がいないため、主人公を代役にせず他の将軍か出撃元の変更を待つ')
            if present and not _plan_region(mem).get('general_override', {}).get(order['step']):
                droppers = _egg_drop_substitutes(mem, order, present)
                ordered = _sortie_ordered(mem, present,
                                          weakest_first=_is_boss_order(order, mem))
                chosen = next((g for g in ordered if g in droppers), ordered[0])
                _plan_region(mem).setdefault('general_override', {})[order['step']] = chosen
                _record(mem, 'order_substitute', strategy_variant='substitute_general',
                        deviation_reason=f"{order['general']}が出撃元にいないため{chosen}が代わりに出撃",
                        observed_metric=present[:8], expected_metric=f"{order['target']}の占領",
                        reason=('守備将軍の卵を落とせる最大HPの将軍を代役にする' if droppers
                                else '後続手順とボス条件を満たすため'))
                move = menu_to(screen, chosen)
                selection_actions = (_general_selection_actions(screen, chosen, move, mem)
                                     if move else [])
                if selection_actions:
                    _note_general_select(screen, mem, order,
                                         'a' if selection_actions[-1] == pad('a') else 'move',
                                         target=chosen, move=selection_actions)
                return selection_actions
            from ..strategy import routes
            home = chart.home_castle(mem.get('chapter') or 1)
            source = _source(order, mem)
            if (not _plan_region(mem).get('source_override', {}).get(order['step'])
                    and home != source and home in _owned(mem)
                    and routes.order_allowed(mem, order, home)):
                _plan_region(mem).setdefault('source_override', {})[order['step']] = home
                _plan_region(mem).setdefault('general_override', {}).pop(order['step'], None)
                _plan_region(mem)['orders'][order['step']] = 'pending'
                _record(mem, 'order_source_changed', strategy_variant='source_fallback',
                        deviation_reason=f"{order['source']}に出撃できる将軍がいない",
                        observed_metric=present[:8], reason='本城から出撃し直す')
                _plan_region(mem)['active'] = None
                return [pad('b'), pad('b')]
        if move is None:
            # No departure input was sent: the freshly read list refuted the
            # planned actor.  Retire the stale order so the plan rebuilds from
            # this roster, but do not call the non-launch a failed sortie.
            _finish_order(mem, 'failed', terminal_decision='sortie_actor_missing',
                          deviation_reason=f"{order['general']}が出撃一覧に見えない",
                          observed_metric=[w for _, _, w in _options(screen)][:12],
                          reason='チャートの将軍が出撃元の城にいないため、未送信の古い指示を終了し実名簿で選び直す')
            return [pad('b')]
        selection_actions = _general_selection_actions(screen, general, move, mem)
        _note_general_select(screen, mem, order,
                             'a' if selection_actions[-1] == pad('a') else 'move',
                             target=general, move=selection_actions)
        return _deploy_input(screen, mem, order, selection_actions,
                             '出撃将軍を選択')
    if kind in {'card_select', 'sortie_confirm'}:
        if (_is_boss_order(order, mem) and _sortie_general(order, mem) == NAME
                and (_plan_region(mem).get('orders') or {}).get(order['step']) != 'launched_unconfirmed'):
            return _hold_guarded_sortie(mem, order, 'boss_companion_required',
                '主人公のボス出撃を取り消し、十分な戦力の代役を待つ',
                {'general': NAME, 'screen': kind, 'hero_forbidden': True})
        if ((_plan_region(mem).get('orders') or {}).get(order['step']) != 'launched_unconfirmed'
                and order.get('purpose') != 'move' and _sortie_general(order, mem) == NAME
                and not hero_attack_sortie_allowed(order, mem)):
            return _hold_guarded_sortie(mem, order, 'hero_sortie_forbidden',
                'この章では主人公の攻撃出撃が禁止されているため携行確認を取り消す',
                {'general': NAME, 'screen': kind, 'hero_forbidden': True,
                 'chapter': mem.get('chapter')})
        guard = _selected_actor_guard(screen, mem, order)
        if guard is not None:
            return guard
    if kind in {'card_select', 'sortie_confirm'} and _boss_egg_depleted(order, mem):
        # observe_events reads the egg row before this decision. Cancel a
        # sortie that was chosen while its quantity was still unknown.
        _plan_region(mem).setdefault('orders', {})[order['step']] = 'pending'
        _plan_region(mem)['active'] = None
        forget_picked(mem)
        _plan_region(mem).setdefault('order_context', {}).pop(order['step'], None)
        _record(mem, 'boss_sortie_cancelled_for_egg', chart_step=order['step'],
                observed_metric={'general': NAME, 'egg_uses': egg_memory.current_uses(mem, NAME),
                                 'screen': kind}, expected_metric={'egg_uses': 4},
                reason='出撃画面で主人公の卵の消耗を確認したため、ボス出撃を取り消して回復を待つ')
        return [pad('b'), pad('b')]
    if kind == 'card_select':
        empty_card_select = _empty_card_select_step(screen, mem, order)
        if empty_card_select is not None:
            return empty_card_select
    if kind in {'card_select', 'sortie_confirm'} and _is_boss_order(order, mem):
        _plan_region(mem).setdefault('order_context', {}).pop(order['step'], None)
        if not (_plan_region(mem).get('sortie_general') or {}).get(order['step']):
            if kind == 'card_select' and _strict_boss_cards(order, mem):
                return _hold_boss_card_selection(screen, mem, order,
                    'ボス出撃の選択本人cacheを確認できないため承認せず保留')
            return _hold_deploy(screen, mem, order, 'ボス出撃の選択本人を確認できないため保留')
    if kind == 'card_select':
        _plan_region(mem).setdefault('order_context', {}).pop(order['step'], None)
        picked = mem.setdefault('picked', [])
        # Pass the frame only when the caller has one: synthetic screens carry
        # their arrow evidence in card_more_above/below, and several tests
        # monkeypatch this reader with a one-argument callable.
        inventory = (_measured_card_select(screen, frame) if frame is not None
                     else _measured_card_select(screen))
        if inventory is None:
            wanted = _deploy_cards(order, mem)
            for picked_card in picked:
                if picked_card in wanted:
                    wanted.remove(picked_card)
            card = wanted[0] if wanted else None
            if order.get('corridor') is True and order.get('purpose') == 'move':
                return _deploy_input(screen, mem, order, [pad('b')],
                                     '第9話の自城間移動は切り札を携行しないため一覧を閉じる')
            if _strict_boss_cards(order, mem):
                return _hold_boss_card_selection(screen, mem, order,
                    '必須切り札一覧の名前・数量・配置またはカーソルを読めないため承認せず保留', card=card)
            else:
                # An unreadable panel must not hold the sortie forever (g454
                # 10:02: an unknown card name stalled シェーブル's sortie). The
                # base boss kit has its own cancellation budget above.
                # docich#6102: a hold is not a departure. Record it under
                # its own event so audits that count
                # card_list_unreadable_depart see only real limit-reached
                # departures; the same sample is reused by that record.
                misses = mem.setdefault('card_unreadable', {})
                misses[order['step']] = misses.get(order['step'], 0) + 1
                partial = _partial_card_select(screen)
                # Owner 2026-11-10: depart without the planned cards rather
                # than cancelling the sortie (シュゼット/バーミセリ lost their
                # sorties to six unreadable readings each). Closing the list
                # once reaches the departure confirmation, whose readable
                # kit is the truth (sortie_kit_mismatch approves it).
                if misses[order['step']] >= NORMAL_CARD_UNREADABLE_LIMIT:
                    misses_before = misses[order['step']]
                    misses.pop(order['step'], None)
                    skips = mem.setdefault('card_skip_departure', {})
                    attempts = int(skips.get(order['step']) or 0)
                    skips[order['step']] = attempts + 1
                    _record(mem, 'card_list_unreadable_depart',
                            **_deploy_context(order, mem),
                            observed_metric={'screen': screen.kind,
                                             'readings': NORMAL_CARD_UNREADABLE_LIMIT,
                                             'attempt': attempts + 1,
                                             'wanted': list(wanted),
                                             'picked': list(picked),
                                             'misses': misses_before,
                                             'screen_text': getattr(screen, 'text', '')[:200],
                                             'partial_cards': (partial or {}).get('visible_cards', []),
                                             'partial_stock': (partial or {}).get('visible_stock', {})},
                            reason='切り札一覧を読み取れないため選択を打ち切り、実携行を確認画面で判定する')
                    if attempts == 0:
                        # One B closes the card list and reaches the departure
                        # confirmation.
                        return [pad('b')]
                    if attempts <= 3:
                        # The list is still on screen: B did not leave it
                        # (g1163 2026-11-10 08:39: the same ながはま sortie
                        # looped here). Take the highlighted card so the flow
                        # can move on; the kit is settled at the confirmation.
                        return [pad('a')]
                    if _corridor_nonboss_attack(order, mem):
                        # A road attack must not be cancelled over its card panel:
                        # restart the same B/A escape cycle and let the
                        # departure confirmation settle the kit actually carried.
                        skips[order['step']] = 0
                        return [pad('b')]
                    skips.pop(order['step'], None)
                    _finish_order(mem, 'failed', deviation_reason='切り札一覧から抜けられない',
                                  observed_metric={'attempts': attempts},
                                  reason='切り札一覧を閉じても進めないため出撃を取り消して次の指示へ進む')
                    return [pad('b'), pad('b')]
                _record(mem, 'card_list_unreadable_hold',
                        **_deploy_context(order, mem),
                        observed_metric={'wanted': list(wanted),
                                         'picked': list(picked),
                                         'card': card,
                                         'misses': misses[order['step']],
                                         'screen': screen.kind,
                                         'screen_text': getattr(screen, 'text', '')[:200],
                                         'partial_cards': (partial or {}).get('visible_cards', []),
                                         'partial_stock': (partial or {}).get('visible_stock', {})},
                        reason='切り札一覧を実測構造として読めないため携行札の選択を保留')
            return _hold_deploy(screen, mem, order,
                                '切り札一覧の名前・数量・配置またはカーソルが実測構造と一致しないため保留', card=card)
        mem.get('card_unreadable', {}).pop(order['step'], None)
        # A measured card panel is positive evidence that this source is not
        # trapped in the unreadable-list state.
        unreadable_card_block.clear(mem, source=_source(order, mem))
        _observe_card_stock(mem, inventory)
        wanted = _deploy_cards(order, mem)
        for picked_card in picked:
            if picked_card in wanted:
                wanted.remove(picked_card)
        card = wanted[0] if wanted else None
        _note_balmung_stock(mem, mem.get('month') or f"chapter-{mem.get('chapter')}:unknown", inventory)
        if order.get('corridor') is True and order.get('purpose') == 'move':
            return _deploy_input(screen, mem, order, [pad('b')],
                                 '第9話の自城間移動は切り札を選ばず携行確認へ進む')
        if _cursor_order_cards(order, mem):
            return _cursor_card_step(screen, mem, order, inventory, picked)
        boss_actions = _chapter_two_balmung_inventory(mem, order, inventory)
        if boss_actions is not None:
            return boss_actions
        rare_actions = _rare_card_inventory(screen, mem, order, inventory)
        if rare_actions is not None:
            return rare_actions
        if _dropper_card_inventory(mem, order, inventory, wanted):
            # 卵落札を1枠に加えた: この観測の選択対象も並べ直す(予定札が先頭)。
            wanted = _deploy_cards(order, mem)
            for card in picked:
                if card in wanted:
                    wanted.remove(card)
        if _strong_card_inventory(mem, order, inventory, wanted):
            # 携行枠へ追加した: この観測の選択対象も並べ直す(予定札が先頭)。
            wanted = _deploy_cards(order, mem)
            for card in picked:
                if card in wanted:
                    wanted.remove(card)
        strong = (mem.get('strong_card_kit') or {}).get(order['step'])
        if not wanted:
            return _deploy_input(screen, mem, order, [pad('b')], '予定切り札の選択入力後に携行確認へ進む')
        # Pick what is on screen first: a full 4-row panel scrolls, and a card
        # below it (g421 13:27: クースカン, bought x4) is reached by scrolling.
        # 予定札(チャート/調整)が残っている間は、追加携行の強い切り札・卵落札を
        # 先に選ばない: 空き枠に足した札が予定札より先に消費されるのを避ける。
        extra = {card for card in (
            *strong_card_kit_cards(strong),
            _extra_card_name((mem.get('dropper_card_kit') or {}).get(order['step']))) if card}
        planned = [c for c in wanted if c not in extra] or wanted
        shown = {r['card'] for r in inventory['rows'] if r['stock'] > 0}
        card = next((c for c in planned if c in shown), planned[0])
        row = next((row for row in inventory['rows'] if row['card'] == card), None)
        upper_absent = row is None and _upper_card_boundary(mem, order, card, inventory)
        bottom = (row is None and not _strict_boss_cards(order, mem)
                  and _lower_card_boundary(mem, order, inventory))
        if (row is None and len(inventory['rows']) == 4 and inventory['remaining'] > 0
                and not upper_absent and not _card_proven_absent(card, inventory, bottom=bottom)
                and int((mem.get('card_scroll') or {}).get(order['step'], 0)) < (RARE_SCAN_LIMIT if (mem.get('rare_card_kit') or {}).get(order['step'])
                   else CARD_SCROLL_LIMIT)):
            scrolls = mem.setdefault('card_scroll', {})
            scrolls[order['step']] = scrolls.get(order['step'], 0) + 1
            _record(mem, 'card_scroll', **_deploy_context(order, mem), card=card,
                    observed_metric={'rows': [[r['card'], r['stock']] for r in inventory['rows']],
                                     'selected_y': inventory['selected_y'], 'scrolls': scrolls[order['step']],
                                     **_card_arrow_metric(inventory)},
                    reason='予定切り札が一覧に見えないため下へ送って隠れた行を表示する')
            direction = ('up' if CARD_IDS.get(card, 99) <
                         min(CARD_IDS[r['card']] for r in inventory['rows']) else 'down')
            shown_rows = [[r['card'], r['stock']] for r in inventory['rows']]
            last = mem.get('card_scroll_last') or {}
            same = (last.get('step') == order['step'] and last.get('direction') == direction
                    and last.get('rows') == shown_rows
                    and last.get('selected_y') == inventory['selected_y'])
            mem['card_scroll_last'] = {'step': order['step'], 'direction': direction,
                                       'rows': shown_rows, 'selected_y': inventory['selected_y'],
                                       'unchanged': int(last.get('unchanged') or 0) + 1 if same else 0}
            boundary = mem.get('card_upper_boundary')
            if direction == 'up' and isinstance(boundary, dict):
                boundary['await_input'] = True
                boundary.pop('request_trace', None)
            frames = _card_scroll_frames(mem, card, inventory)
            if direction == 'up' and isinstance(boundary, dict):
                frames = 1
            # The card list does not auto-repeat: a held direction moved exactly
            # one row in the live check (g1163 2026-11-09 11:46:26-27: the window
            # advanced one row per four-frame hold). Send distinct taps instead;
            # the landing is read before any selection.
            _clear_deploy_holds(mem, order)
            return [pad(direction) for _ in range(frames)]
        if row is None or row['stock'] == 0 or inventory['remaining'] == 0:
            proven = upper_absent or _card_proven_absent(card, inventory, bottom=bottom)
            if proven:
                # Measured, even for a card never listed before: a month plan
                # buys a short boss card back (strategy.boss_cards).
                mem.setdefault('card_stock', {})[card] = 0
                (mem.get(UNSEEN) or {}).pop(card, None)
            if (_corridor_nonboss_attack(order, mem)
                    and (inventory['remaining'] == 0 or (row is not None and row['stock'] == 0) or proven)):
                _record(mem, 'corridor_strong_kit_fallback', **_deploy_context(order, mem), card=card,
                        observed_metric={'rows': [[r['card'], r['stock']] for r in inventory['rows']],
                                         'remaining': inventory['remaining'], 'proven_absent': proven,
                                         **_card_arrow_metric(inventory)},
                        reason='第9話の敵城攻撃で指定の強い切り札を選べないため、上から選べる札へ切り替える')
                return _cursor_card_step(screen, mem, order, inventory, picked)
            # A strict boss card that cannot be selected is dropped like any
            # other unselectable card — the assault must not be deferred or
            # cancelled for stock that cannot be bought anyway (owner
            # 2026-11-02: マグネやファバードは屋台や中華商人でしか買えず、
            # 切り札不足でも延期しない).
            dropped = _drop_card(screen, mem, order, card, inventory)
            if dropped is not None:
                return dropped
            return _hold_deploy(screen, mem, order,
                                '予定切り札の正数在庫と携行余枠を確認できないため選択せず保留', card=card)
        if inventory['selected_y'] == row['y']:
            picked.append(card)
            mem.pop('card_upper_boundary', None)
            # The row shows the field stock before this A; the carried copy
            # leaves the field now (S0b), so the ledger is the row minus one.
            note_card_carried(mem, card, row['stock'], 1)
            # A new card is a new bounded search; selection still needs the
            # existing carried-card confirmation before departure.
            (mem.get('card_scroll') or {}).pop(order['step'], None)
            _record(mem, 'card_pick', **_deploy_context(order, mem), card=card,
                    observed_metric={'stock': row['stock'], 'remaining': inventory['remaining'],
                                     'inventory_evidence': inventory['inventory_evidence'],
                                     'observed_rows': inventory['observed_rows'],
                                     **_card_arrow_metric(inventory)},
                    resulting_event='selection_planned_not_yet_confirmed', reason=order['note'])
            _clear_deploy_holds(mem, order)
            return [pad('a')]
        move = pad('down' if row['y'] > inventory['selected_y'] else 'up')
        selected = next(item for item in inventory['rows'] if item['y'] == inventory['selected_y'])
        _record(mem, 'sortie_input',
                **_deploy_context(order, mem, expected_metric={'card': card, 'goal': '予定切り札へカーソルを合わせる'}),
                screen=screen.kind, card=card,
                observed_metric={'desired_card': card, 'selected_y': selected['y'],
                                 'selected_card': selected['card'], 'target_y': row['y'],
                                 'target_stock': row['stock'], 'remaining': inventory['remaining'],
                                 'inventory_evidence': inventory['inventory_evidence'],
                                 'observed_rows': inventory['observed_rows'],
                                 **_card_arrow_metric(inventory)},
                reason='実測配置の正数在庫と携行余枠を確認し、予定切り札へカーソルを移動')
        return [move]
    if kind == 'sortie_confirm':
        _plan_region(mem).setdefault('order_context', {}).pop(order['step'], None)
        from .house import SORTIE_PANEL_OCCLUDED
        # docich#5146: the same castle-sprite occlusion the repair dispatch
        # already tolerates (house.py SORTIE_PANEL_OCCLUDED, #3920/v655) hid
        # the departure panel at ながはま every frame and cancelled sorties.
        empty_receipt = _empty_sortie_inventory(screen, occluded=SORTIE_PANEL_OCCLUDED)
        slot_receipt = _sortie_inventory(screen, occluded=SORTIE_PANEL_OCCLUDED)
        carried = [] if empty_receipt else slot_receipt
        inventory_evidence = ('measured_empty_sortie' if empty_receipt else
                              'measured_single_card_sortie' if slot_receipt and len(slot_receipt) == 1 else
                              'structured_card_slots')
        ambiguous = carried is None
        want = sorted(_deploy_cards(order, mem))
        got = sorted(carried) if carried is not None else None
        if (order.get('corridor') and not want and carried is not None
                and (_plan_region(mem).get('orders') or {}).get(order['step'])
                not in {'launched', 'launched_unconfirmed'}):
            # Chapter 9's mechanical order names no cards on purpose (owner
            # 2026-11-11: 切り札を選ばず、一覧のカーソル位置の札を上から順に携行する),
            # so a readable kit can never match the empty plan. Holding for the
            # mismatch budget every sortie only slowed the road: g1163
            # 2026-11-12 09:2x-09:3x held 42 card picks for 15 sorties.
            _record(mem, 'sortie_kit_corridor_approve',
                    **_deploy_context(order, mem, expected_metric=want),
                    carried=carried,
                    observed_metric={'carried': carried, 'planned': want},
                    reason='第9話は切り札を選ばないため、読み取れた携行札をそのまま承認する')
            return [pad('a')]
        if ambiguous or got != want:
            misses = mem.setdefault('sortie_confirm_miss', {})
            misses[order['step']] = misses.get(order['step'], 0) + 1
            # Strict boss kits approve a readable carried kit too — the
            # assault must not be cancelled over cards that cannot be bought
            # anyway (owner 2026-11-02: 切り札不足でも延期しない).
            ordinary = (not chart.is_boss_castle(order.get('target'))
                        and not _strict_boss_cards(order, mem))
            # An ordinary sortie departs after a short unreadable spell (the
            # panel is unreadable for 63 of 165 holds in 40 minutes); a boss
            # keeps its full cancellation budget (#3201).
            limit = (SORTIE_CONFIRM_UNREADABLE_LIMIT
                     if carried is None and ordinary else SORTIE_CONFIRM_LIMIT)
            if misses[order['step']] >= limit:
                if carried is None:
                    # Owner 2026-11-10: an unreadable departure confirmation
                    # must not cancel the sortie — press the default (はい)
                    # once and let the departure itself prove it. A second
                    # unreadable round means the blind A did nothing, so the
                    # existing cancel path takes over.
                    if ordinary and not (mem.get('sortie_confirm_blind') or {}).get(order['step']):
                        mem.setdefault('sortie_confirm_blind', {})[order['step']] = True
                        misses.pop(order['step'], None)
                        _record(mem, 'sortie_confirm_blind_approve',
                                **_deploy_context(order, mem, expected_metric=sorted(_deploy_cards(order, mem))),
                                observed_metric={'carried': None, 'screen': screen.kind},
                                reason='出撃確認の携行札を読めないため既定（はい）で出撃を承認する')
                        # Two presses: the confirmation panel takes the
                        # selection and then the うむッ! row (g1163 2026-11-10
                        # 04:04: a single blind A left the screen unchanged).
                        return [pad('a'), {'type': 'wait', 'ms': 150}, pad('a')]
                    misses.pop(order['step'], None)
                    _finish_order(mem, 'failed', deviation_reason='出撃確認の携行札を読めない',
                                  observed_metric={'carried': None, 'blind_approved': bool(
                                      (mem.get('sortie_confirm_blind') or {}).get(order['step']))},
                                  reason='出撃確認を読み取れないため出撃を取り消して次の指示へ進む')
                    return [pad('b'), pad('b')]
                if misses[order['step']] == limit:
                    # docich#6789: a readable empty confirmation must never
                    # become a cardless launch while the order still expects
                    # cards. The unreadable-list escape cannot prove either
                    # the inventory or the kit, so cancel the attempt, block
                    # that source for the month and let the bounded full-card
                    # census rebuild the ledger before the retry.
                    if (_empty_kit_blocks_departure(want, carried)
                            and not _corridor_nonboss_attack(order, mem)):
                        misses.pop(order['step'], None)
                        unreadable_attempt = int((mem.get('card_skip_departure') or {}).get(order['step']) or 0)
                        if unreadable_attempt:
                            row, created = unreadable_card_block.mark(
                                mem, order, source=_source(order, mem), cards=want,
                                step=order['step'], attempt=unreadable_attempt)
                            if created:
                                _record(mem, 'unreadable_card_loop_blocked',
                                        **_deploy_context(order, mem),
                                        observed_metric={'source': row['source'], 'cards': row['cards'],
                                                         'month': row.get('month'), 'screen': screen.kind,
                                                         'attempt': row.get('attempt'), 'strikes': row.get('strikes')},
                                        reason='不可読の切り札一覧から空携行確認へ進んだため、この出撃元の札付き出撃を同じ月内で停止する')
                            card_census_booking.book(mem, 'unreadable_card_loop')
                            card_census_booking.demand(mem, 'unreadable_card_loop')
                        _record(mem, 'sortie_kit_empty_cancel',
                                **_deploy_context(order, mem, expected_metric=want),
                                carried=carried,
                                observed_metric={'carried': carried, 'planned': want,
                                                 'unreadable_attempt': unreadable_attempt},
                                reason='計画の切り札が携行されていないため出撃を取り消し、在庫読み直し後の再出撃に持ち越す')
                        _finish_order(mem, 'failed', deviation_reason='carried_kit_empty',
                                      observed_metric={'carried': [], 'planned': want},
                                      reason='携行札なしの出撃を避けるため取り消して次の指示へ進む')
                        return [pad('b'), pad('b')]
                    else:
                        # A readable panel is the truth: approve the shown kit.
                        _record(mem, 'sortie_kit_mismatch',
                                **_deploy_context(order, mem, expected_metric=want),
                                carried=carried,
                                observed_metric={'carried': carried, 'planned': want},
                                reason='読み取れた携行札を実際の携行として出撃を承認（計画と不一致）')
            else:
                if (_strict_boss_cards(order, mem) and misses[order['step']] >= SORTIE_CONFIRM_LIMIT
                        and (_plan_region(mem).get('orders') or {}).get(order['step']) not in {'launched', 'launched_unconfirmed'}):
                    from ..os_layer.roster import run_identity
                    _hold_guarded_sortie(mem, order, 'sortie_confirmation_unconfirmed',
                        '必須携行札を有限観測で確認できないため装備条件を変えず出撃拒否へ進む',
                        {'carried': carried, 'planned': want, 'readings': SORTIE_CONFIRM_LIMIT})
                    owner = mem['boss_stock_cancelled'] = {
                        'step': order['step'], 'chapter': mem.get('chapter'),
                        'identity': run_identity(mem.get('_run_identity'))}
                    return _cancelled_sortie_step(screen, mem, owner)
                return _hold_deploy(screen, mem, order,
                                    '携行切り札の読取が不確実または計画と不一致のため出撃承認を保留',
                                    carried=carried,
                                    hold_variant=(f'kit_mismatch:{len(carried)}/{len(want)}'
                                                  if isinstance(carried, list) else 'kit_unreadable'),
                                    caller_bounded=True)
        else:
            mem.get('sortie_confirm_miss', {}).pop(order['step'], None)
        move = menu_move(screen, 'うむッ!')
        confirm_batch = menu_confirm_batch(screen, 'うむッ!', move, mem)
        if move is None:
            return _hold_deploy(screen, mem, order, '出撃確認カーソルまたは承認項目を読めないため保留', carried=carried)
        if move == 'here' or confirm_batch is not None:
            context = _deploy_context(order, mem, expected_metric=want)
            from ..strategy.execution import confirm_departure_order
            from ..os_layer.roster import run_identity
            source = _source(order, mem)
            departure = confirm_departure_order(order, mem, context['general'], source, carried)
            if run_identity(mem.get('_run_identity')) is not None and departure is None:
                return _hold_guarded_sortie(mem, order, 'sortie_actor_unconfirmed',
                    '確認した将軍・出撃元・持ち札が一致しないため出撃を取り消す',
                    {'general': context['general'], 'source': source})
            _plan_region(mem).setdefault('order_context', {})[order['step']] = {
                'strategy_variant': context['strategy_variant'],
                'deviation_reason': context['deviation_reason'],
                'actual_general': context['general'], 'planned_general': order['general'],
                'expected_metric': (context['expected_metric'] if (mem.get('retry_context') or {}).get(order['step'])
                                    else {'general': order['general'], 'cards': want}),
                'observed_metric': {'general': context['general'], 'cards': got},
                **({'departure_order': departure} if departure is not None else {})}
            _record(mem, 'sortie_confirm', **context, cards=carried,
                    inventory_evidence=inventory_evidence,
                    observed_metric=got,
                    reason='出撃確認で読み取った切り札が計画と一致したため承認を予定')
            _flow(mem)['sortie_attempt'] = {'step': order['step'], 'target_seen': False,
                **({'confirmation_tick': departure['departure_binding']['confirm_tick']}
                   if departure is not None else {})}
            cell = chart.castles(mem['chapter']).get(source)
            if cell is None:
                # Unreachable while the entrance precondition holds; kept so a
                # future in-call mutation can still never raise here.
                mem['_map_registration_hold'] = True
                return _hold_deploy(screen, mem, order,
                                    '出撃元の登録座標が参照直前に確認できないため出撃を承認せず保留',
                                    carried=carried)
            mem['cursor'] = list(cell)
            mem['uncertain'] = False      # the target marker starts on the source castle
            mem.pop('nav_search', None)
            mem.pop('nav_search_leg', None)
            return confirm_batch or [pad('a')]
        return _deploy_input(screen, mem, order, move_actions(move), '携行品一致を確認したため出撃承認項目へ移動')
    return []
