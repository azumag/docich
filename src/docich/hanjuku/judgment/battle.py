"""判断層: tactical battle judgment from the observed battle record.

Card damage gates, egg-drop/egg-threat plans, survival and retreat needs,
melee balance and defender last-resort rules. Every function evaluates the
current battle state and returns a judgment or bookkeeping update; none of
them reads the screen or produces pad input (see ``flows.battle``).
"""
from __future__ import annotations
from ..state import egg_memory
from ..state.regions import world as _world, sorties as _sorties, plan as _plan_region

import time
from collections import Counter
from dataclasses import asdict

from ...hanjuku_egg_reference import GENERAL_EGGS, enemy_egg_triggers, general_max_hp
from ... import hanjuku_chart as chart, hanjuku_reference as reference
from ...hanjuku_egg_stock import observed_uses
from ..decision_log import _record
from ..os_layer.readers import ALL_CARD_NAMES, CARD_NAMES
from ..os_layer.world import LONG_MARCH_TICKS, NAME, SORTIE_BUSY_TICKS
from .retreat import _is_hero_general
from ..strategy.strong_generals import strong_statically_egg_bearing_general
from ..strategy.kit import (CARD_IDS, ENEMY_EGG_CARD_ID_SUM, _deploy_cards, _is_boss_order,
                            strong_card_kit_cards)
from ..strategy.orders import (MOVING_BOSS_LATE_ENTRY_TICKS, SITE_LATE_ENTRY_TICKS,
                               _order_for_step, _sortie_step_for, _tactics)


ENTRY_RETURN_KINDS = frozenset({'main_menu', 'castle_info', 'castle_menu',
    'general_list', 'card_select', 'sortie_confirm', 'month_menu', 'shop_list',
    'shop_quantity_prompt', 'shop_quantity', 'shop_exit_confirm', 'discharge_menu'})


def _measured_boss_entry_context(mem, general):
    """Newest measured boss-entry context for this general.

    ``plan.attack`` is one shared slot, so a parallel boss entry overwrites an
    earlier one before either fight reaches its panel.  The entry message
    itself is measured per general; keep that per-general receipt available
    when the shared slot already points at another wave.
    """
    if not isinstance(general, str) or not general:
        return None
    entries = _world(mem).get('boss_entry_last') or {}
    entry = entries.get(general)
    if (not isinstance(entry, dict) or entry.get('general') != general
            or entry.get('side') != 'attack'
            or entry.get('entry_evidence') != 'measured_boss_entry'
            or not entry.get('castle')):
        return None
    return dict(entry)


#: A won assault can still have another defender behind it; only a later fight
#: at the captured castle is a defence. Ticks are about one second.
STATION_CAPTURE_SETTLE_TICKS = 60
STATION_MAX_TICKS = 1200
#: A status page is reread every month (1500-1800 ticks).
STATUS_STATION_MAX_TICKS = 1800


def note_general_station(mem, general, castle, *, captured):
    """Remember where a general won: he stays there until his next sortie."""
    if isinstance(general, str) and general and isinstance(castle, str) and castle:
        mem.setdefault('general_station', {})[general] = {
            'castle': castle, 'tick': int(mem.get('tick') or 0), 'captured': bool(captured)}


def note_station_left(mem, general):
    """He departed, or his last fight proved no castle.

    The mark outlives the sortie row, which expires after 900 ticks, so an
    older win or status page cannot place him back in the castle he left.
    """
    if not isinstance(general, str):
        return
    mem.setdefault('general_station', {})[general] = {
        'castle': None, 'tick': int(mem.get('tick') or 0)}


def _stationed_defense(mem, general):
    """The own castle this general is defending, from his last win, or None.

    The 「せめこまれました」 line is easily missed: a second attacker follows
    the first within a second, or the line passes while a map jump is on
    screen. Without a side the defender never opens おくのて. g1754 2026-12-22:
    マフィン 14:04:26, ビシソワーズ 14:19:39 and クミン 14:29:17 each fought
    again at the castle they had just won, unclassified, and died.
    """
    row = (mem.get('general_station') or {}).get(general)
    if not isinstance(row, dict) or type(row.get('tick')) is not int:
        return None
    age = int(mem.get('tick') or 0) - row['tick']
    if not (STATION_CAPTURE_SETTLE_TICKS if row.get('captured') else 0) <= age <= STATION_MAX_TICKS:
        return None
    castle = row.get('castle')
    if castle not in (mem.get('captured') or []) or chart.is_boss_castle(castle):
        return None
    return None if _left_since(mem, general, row['tick']) else castle


def _left_since(mem, general, tick):
    """Whether a sortie of this general was booked at or after ``tick``."""
    for pool in (_world(mem).get('sorties'), _world(mem).get('retired_sorties')):
        # A sortie row, or the list of attempts retired under one step.
        rows = [sortie for row in (pool.values() if isinstance(pool, dict) else ())
                for sortie in (row if isinstance(row, list) else (row,))]
        if any(isinstance(sortie, dict) and sortie.get('general') == general
               and (type(sortie.get('tick')) is not int or sortie['tick'] >= tick)
               for sortie in rows):
            return True
    return False


def _status_defense(mem, general):
    """The own castle his own status page placed this general in, or None.

    g1754 2026-12-22 18:14: ラ ターシュ's page said しろのなかにいます (アルマムーン)
    about 380 observations earlier, but his last win there was older than
    ``STATION_MAX_TICKS``. The missed 「せめこまれました」 left the fight without a
    side, so おくのて never opened and he attacked a 405 HP summon until he fell.
    """
    from ..os_layer.roster import _persistent_status
    ledger = _persistent_status(mem, partial=True)
    row = ledger['statuses'].get(general) if ledger else None
    station = (mem.get('general_station') or {}).get(general)
    if (not isinstance(row, dict) or row.get('location') != 'castle'
            or row.get('location_observed') is not True or type(row.get('tick')) is not int
            or row.get('castle_pending')
            or row.get('castle_evidence') == 'previous_named_roster'
            or (isinstance(station, dict) and type(station.get('tick')) is int
                and station['tick'] >= row['tick'])     # he left or fought since
            or 'location' in ((ledger.get('dirty') or {}).get(general) or ())
            or not 0 <= int(mem.get('tick') or 0) - row['tick'] <= STATUS_STATION_MAX_TICKS):
        return None
    castle = row.get('castle')
    if (castle not in (mem.get('captured') or []) or chart.is_boss_castle(castle)
            or _left_since(mem, general, row['tick'])):
        return None
    return castle


def _battle_context(mem, ally):
    """A matching attack message establishes a battle location and side.

    Without one, only a defender still standing where he last won is placed.
    """
    attack = _plan_region(mem).get('attack') or {}
    captured = set(mem.get('captured', []))
    boss_entry = _measured_boss_entry_context(mem, ally)
    if boss_entry is not None and attack.get('general') != ally:
        step = boss_entry.get('step')
        if step is None:
            step = _sortie_step_for(mem, ally, boss_entry.get('castle'))
        return {'castle': boss_entry.get('castle'), 'side': 'attack', 'step': step,
                'entry_evidence': 'measured_boss_entry'}
    if attack.get('side') == 'defense' or (attack.get('general') and attack.get('general') == ally):
        side = attack.get('side')
        if side == 'attack' and attack.get('castle') in captured:
            side = 'defense'          # a battle at a castle we hold is not a capture attempt
        step = attack.get('step')
        if step is None and side == 'attack':
            step = _sortie_step_for(mem, ally, attack.get('castle'))
        context = {'castle': attack.get('castle'), 'side': side, 'step': step,
                   'entry_evidence': attack.get('entry_evidence')}
        if attack.get('continuous_attack') is True:
            context['continuous_attack'] = True
        return context
    captured = set(mem.get('captured', []))
    en_route = [step for step, sortie in _sorties(mem).items()
                if sortie.get('general') == ally
                and sortie.get('status') in ('en_route', 'arrived', 'launched_unconfirmed')
                and sortie.get('target') not in captured]
    if len(en_route) == 1:
        step = en_route[0]
        order = _order_for_step(mem, step) or {}
        sortie = _sorties(mem).get(step) or {}
        target = sortie.get('target') or sortie.get('planned_target') or order.get('target')
        purpose = sortie.get('purpose') or order.get('purpose')
        attack_march = bool(purpose in ('attack', 'retake') or (target and target not in captured))
        return {'castle': None, 'side': None, 'step': step,
                'march_purpose': 'attack' if attack_march else purpose,
                'context': 'unclassified_location'}
    if en_route:
        return {'castle': None, 'side': None, 'step': None, 'context': 'ambiguous_sortie'}
    for castle, info in (_world(mem).get('launched') or {}).items():
        if info.get('general') == ally and castle not in captured:
            return {'castle': None, 'side': None, 'step': info.get('step'),
                    'context': 'unclassified_location'}
    castle = _stationed_defense(mem, ally) or _status_defense(mem, ally)
    if castle:
        return {'castle': castle, 'side': 'defense', 'step': None,
                'context': 'stationed_defense'}
    return {'castle': None, 'side': None, 'step': None, 'context': 'unclassified'}


def _launched_carried_snapshot(mem, ally):
    """Newest launched snapshot for this actor, keyed by its sortie step.

    A road/intermediate-castle battle can have no ``cur['step']`` even though
    its actor's measured launch kit is known.  The key is part of the result
    because ``kit_spent`` is per sortie: subtracting or booking a card against
    the battle's missing step would lose the consumption evidence.
    """
    if not isinstance(ally, str) or not ally:
        return None, None
    recent = []
    for step, snap in (_world(mem).get('launched_orders') or {}).items():
        if (not isinstance(step, str) or not step or not isinstance(snap, dict)
                or snap.get('general') != ally):
            continue
        binding = snap.get('departure_binding') or {}
        tick = snap.get('confirmation_tick')
        if type(tick) is not int:
            tick = binding.get('confirm_tick') if isinstance(binding, dict) else 0
        recent.append((tick if type(tick) is int else 0, len(recent), step, snap))
    if not recent:
        return None, None
    _, _, step, snap = max(recent, key=lambda item: (item[0], item[1]))
    return step, snap


def _boss_late_entry_ticks(mem, castle):
    """Late-entry window for a boss castle: 四季王サイト / 第9話 / その他ボス。"""
    if isinstance(castle, str) and castle in chart.boss_sites(4):
        return SITE_LATE_ENTRY_TICKS
    if (mem.get('chapter') or 0) == getattr(chart, 'MOVING_BOSS_CHAPTER', 9):
        return MOVING_BOSS_LATE_ENTRY_TICKS
    return LONG_MARCH_TICKS


def _measured_kit_result(mem, step, cards):
    """``kit_spent[step]`` を差し引いた携行札。カード一覧が無ければ不明。"""
    if not isinstance(cards, (list, tuple)):
        return None, None
    remaining = [card for card in cards if isinstance(card, str)]
    for card in (mem.get('kit_spent') or {}).get(step) or ():
        if card in remaining:
            remaining.remove(card)
    return step, remaining


def _measured_boss_kit(mem, general, castle=None):
    """実測のボス出撃携行札を将軍・ボス城から引く (U1)。

    返り値は ``(step, cards)`` (`kit_spent[step]` 差引済み) / ``(None, None)``
    (不明) / ``(step, [])`` (確定で空) で、「不明」と「確定で空」を区別する。

    ``world.launched_orders`` から ``general`` 一致かつ ``_is_boss_order`` な
    候補を ``confirm_tick`` (なければ sortie tick) 降順で選ぶ。
    ``departure_binding`` 付きは ``_valid_departure`` を満たすものだけを採用し
    (fail-closed)、時間窓は既存定数 (四季王サイト / 第9話 / その他ボス) を使う。
    tick 無しのレガシー候補は一意な場合のみ採用する。``launched_orders`` が空
    の場合のみ ``sorties`` / ``retired_sorties`` から
    ``evidence.actual_general`` 一致＋``cards`` を一意に引くが、その場合も
    行の ``target``/``planned_target`` が当章のボス城であることと、行に tick
    がある場合は遅延窓内であることを fail-closed で必須とする。注文ライフ
    サイクルには触れない (読み取り専用)。
    """
    if not isinstance(mem, dict) or not isinstance(general, str) or not general:
        return None, None
    from ..strategy.execution import _valid_departure
    now = mem.get('tick') if type(mem.get('tick')) is int else None
    launched = _world(mem).get('launched_orders')
    if isinstance(launched, dict) and launched:
        candidates = []
        for key, snap in launched.items():
            if not isinstance(snap, dict) or snap.get('general') != general:
                continue
            if not _is_boss_order(snap, mem):
                continue
            step = key if isinstance(key, str) and key else snap.get('step')
            if not isinstance(step, str) or not step:
                continue
            binding = snap.get('departure_binding')
            tick = None
            if binding is not None:
                if not _valid_departure(snap, mem):
                    continue  # fail-closed: バインド付き候補は検証を通るものだけ
                if isinstance(binding, dict) and type(binding.get('confirm_tick')) is int:
                    tick = binding['confirm_tick']
            if tick is None:
                for value in (snap.get('confirmation_tick'), snap.get('confirm_tick'),
                              snap.get('tick')):
                    if type(value) is int:
                        tick = value
                        break
            if tick is None:
                sortie = _sorties(mem).get(step)
                if isinstance(sortie, dict) and type(sortie.get('tick')) is int:
                    tick = sortie['tick']
            target = snap.get('target') or snap.get('planned_target')
            candidates.append({'step': step, 'snap': snap, 'tick': tick,
                               'target': target, 'seq': len(candidates)})
        if castle and candidates:
            matched = [c for c in candidates if c['target'] == castle]
            if matched:
                candidates = matched
            elif castle != chart.boss_castle(mem.get('chapter') or 0):
                return None, None
        ticked, tickless = [], []
        for candidate in candidates:
            tick = candidate['tick']
            if type(tick) is not int:
                tickless.append(candidate)
                continue
            if now is None:
                ticked.append(candidate)
                continue
            limit = _boss_late_entry_ticks(mem, candidate['target'] or castle)
            if 0 <= now - tick < limit:
                ticked.append(candidate)
        if ticked:
            chosen = max(ticked, key=lambda c: (c['tick'], c['seq']))
            return _measured_kit_result(mem, chosen['step'],
                                        chosen['snap'].get('cards'))
        if tickless and len(candidates) == 1:
            chosen = tickless[0]
            return _measured_kit_result(mem, chosen['step'],
                                        chosen['snap'].get('cards'))
        return None, None
    # launched_orders が空の場合のみ: sortie evidence の実測出撃者＋札から一意に引く。
    rows = []
    pools = []
    sorties = _sorties(mem)
    if isinstance(sorties, dict):
        pools.extend(sorties.items())
    retired = _world(mem).get('retired_sorties')
    if isinstance(retired, dict):
        for key, group in retired.items():
            if isinstance(group, list):
                pools.extend((key, row) for row in group)
            elif isinstance(group, dict):
                pools.append((key, group))
    for step, row in pools:
        if not isinstance(row, dict) or not isinstance(step, str) or not step:
            continue
        evidence = row.get('evidence') if isinstance(row.get('evidence'), dict) else {}
        if evidence.get('actual_general') != general:
            continue
        cards = None
        for source in (row.get('cards'), evidence.get('cards'),
                       (evidence.get('observed_metric') or {}).get('cards')
                       if isinstance(evidence.get('observed_metric'), dict) else None):
            if isinstance(source, (list, tuple)):
                cards = source
                break
        if cards is None:
            continue
        target = row.get('target') or row.get('planned_target')
        # Fail-closed: a fallback sortie row counts only when its target is
        # this chapter's boss castle (_is_boss_order equivalent).
        if not _is_boss_order({'target': target}, mem):
            continue
        tick = None
        for value in (row.get('tick'), row.get('confirmation_tick'),
                      row.get('confirm_tick')):
            if type(value) is int:
                tick = value
                break
        if tick is None and isinstance(evidence.get('observed_metric'), dict):
            for value in (evidence['observed_metric'].get('tick'),
                          evidence['observed_metric'].get('confirm_tick'),
                          evidence['observed_metric'].get('confirmation_tick')):
                if type(value) is int:
                    tick = value
                    break
        # When the row carries a tick, the boss late-entry window applies:
        # evidence outside the window is dropped rather than adopted.
        if type(tick) is int and now is not None:
            limit = _boss_late_entry_ticks(mem, target)
            if not 0 <= now - tick < limit:
                continue
        rows.append({'step': step, 'cards': cards, 'target': target, 'tick': tick})
    if castle and rows:
        matched = [r for r in rows if r['target'] == castle]
        if matched:
            rows = matched
        elif castle != chart.boss_castle(mem.get('chapter') or 0) and any(
                r['target'] for r in rows):
            return None, None
    unique = {}
    for row in rows:
        key = (row['step'], tuple(c for c in row['cards'] if isinstance(c, str)))
        unique.setdefault(key, row)
    if len(unique) != 1:
        return None, None
    row = next(iter(unique.values()))
    return _measured_kit_result(mem, row['step'], row['cards'])


def _receipt_owned_sortie(mem, step, ally):
    """The active or retired sortie row owning this actor's receipt."""
    rows = []
    current = _sorties(mem).get(step)
    if isinstance(current, dict):
        rows.append(current)
    retired = (_world(mem).get('retired_sorties') or {}).get(step)
    if isinstance(retired, list):
        rows.extend(row for row in retired if isinstance(row, dict))
    matches = []
    for row in rows:
        binding = row.get('departure_binding')
        confirm = row.get('confirmation_tick')
        if (isinstance(binding, dict) and binding.get('step') == step
                and binding.get('general') == ally
                and binding.get('general') == row.get('general')
                and binding.get('source') == row.get('source')
                and type(binding.get('confirm_tick')) is int
                and type(confirm) is int and binding['confirm_tick'] == confirm):
            matches.append((confirm, len(matches), row))
    if not matches:
        return None
    return max(matches, key=lambda item: (item[0], item[1]))[2]


def _boss_tactics_allowed(mem, cur):
    """Gate carried boss cards on entry text or a measured chapter-boss name.

    A boss dialogue may hide/skip the entry message (g484: Venus vs Queen).
    Reading the boss in the battle panel authorizes its carried tactics, but
    does not establish castle ownership, arrival, or a retry context.
    """
    if cur.get('entry_evidence') == 'measured_boss_entry':
        return True
    chapter = mem.get('chapter')
    enemy = cur.get('enemy')
    boss = chart.BOSSES.get(chapter)
    is_chapter_boss = bool(
        enemy and (
            enemy == boss
            or (enemy in reference.BOSS_GENERALS
                and (reference.general_profile(enemy) or {}).get('debut') == chapter)
        )
    )
    if not is_chapter_boss:
        return False
    if _is_boss_order(_order_for_step(mem, cur.get('step')), mem):
        return True
    # Owner 2026-11-21: 卵を使われる前にバルムンク×2. Chapter 9's boss is met
    # by a field ambush, so there is no charted boss order; the panel reading
    # せいめいたい (boss general) or ハデス (chart boss) is the authorization
    # (#4855). Other chapters keep the matching-sortie contract
    # (test_hanjuku_boss_events).
    return chapter == chart.MOVING_BOSS_CHAPTER


def _battle_labels(cur):
    return {'chart_step': cur.get('step'),
            'strategy_variant': cur.get('strategy_variant', 'chart'),
            'deviation_reason': cur.get('deviation_reason')}


def _card_actor_labels(cur):
    """Battle labels plus the acting general for card-use evidence.

    ``chart_step`` can stay on the launch or re-arm snapshot while a chained
    battle reaches another castle.  The battle record's measured ally is the
    actor identity the month audit needs when several boss windows overlap.
    """
    labels = _battle_labels(cur)
    if isinstance(cur.get('ally'), str) and cur.get('ally'):
        labels['general'] = cur.get('ally')
    return labels


CARD_FLOW_HISTORY_LIMIT = 32
CARD_FLOW_OPEN_LIMIT = 8
CARD_GATE_HISTORY_LIMIT = 12


def _flow_value(value):
    """One small JSON-safe value for persisted card-flow evidence."""
    if value is None or type(value) in (bool, int):
        return value
    if isinstance(value, str):
        return value[:80]
    if isinstance(value, (list, tuple)):
        return [item[:48] for item in value[:8] if isinstance(item, str)]
    return None


def _note_card_flow_event(mem, cur, event, card=None, **fields):
    """Append one bounded, ordered card-flow evidence entry to this battle.

    Decision rows only live for the current observation, while a boss fight can
    span many observations.  The battle record is therefore the only place where
    open/evaluate/refuse/select outcomes can survive until ``battle_end``.
    """
    if not isinstance(cur, dict):
        return None
    flow = cur.get('card_flow') if isinstance(cur.get('card_flow'), dict) else {}
    try:
        seq = int(cur.get('card_flow_seq') or 0) + 1
    except (TypeError, ValueError):
        seq = 1
    cur['card_flow_seq'] = seq
    tick = mem.get('tick') if isinstance(mem, dict) else None
    entry = {'seq': seq,
             'tick': tick if type(tick) is int else None,
             'event': event,
             'card': card if isinstance(card, str) else flow.get('card'),
             'stage': flow.get('stage')}
    for key, value in fields.items():
        compact = _flow_value(value)
        if compact is not None:
            entry[key] = compact
    history = cur.get('card_flow_history')
    if not isinstance(history, list):
        history = []
        cur['card_flow_history'] = history
    history.append(entry)
    del history[:-CARD_FLOW_HISTORY_LIMIT]
    return entry


def _begin_card_flow(mem, cur, flow, *, source):
    """Install a card flow and keep its opening HP/provenance for battle_end."""
    if isinstance(cur.get('card_flow'), dict):
        _release_interrupted_card_flow(
            mem, cur, '選択済み・消費未確認のまま後続の切り札/救済フローへ置き換わったため中断')
    flow = dict(flow)
    retry = cur.get('card_open_retry_pending')
    if isinstance(retry, dict) and retry.get('tactic_id') == flow.get('tactic_id'):
        cur.pop('card_open_retry_pending', None)
    flow.setdefault('ally_hp_at_open', cur.get('ally_hp'))
    flow.setdefault('enemy_hp_at_open', cur.get('enemy_hp'))
    flow.setdefault('enemy_soldiers_at_open', cur.get('enemy_soldiers'))
    if flow.get('stage') == 'menu':
        raw_b = cur.pop('opening_menu_b_issued_at', None)
        pre_tick = cur.pop('opening_menu_b_tick', None)
        cur_tick = mem.get('tick') if isinstance(mem, dict) else None
        if (type(raw_b) in (int, float)
                and 0.0 <= time.monotonic() - float(raw_b) <= 5.0
                and (pre_tick is None or cur_tick is None or pre_tick == cur_tick)):
            flow.setdefault('menu_open_issued_at', float(raw_b))
            flow['opening_b_reused'] = True
        else:
            flow.setdefault('menu_open_issued_at', time.monotonic())
    cur['card_flow'] = flow
    tick = mem.get('tick') if isinstance(mem, dict) else None
    opening = {'card': flow.get('card'), 'stage': flow.get('stage'), 'source': source,
               'tick': tick if type(tick) is int else None,
               'ally_hp': flow.get('ally_hp_at_open'),
               'enemy_hp': flow.get('enemy_hp_at_open'),
               'enemy_soldiers': flow.get('enemy_soldiers_at_open')}
    opens = cur.get('card_flow_opens')
    if not isinstance(opens, list):
        opens = []
        cur['card_flow_opens'] = opens
    opens.append(opening)
    del opens[:-CARD_FLOW_OPEN_LIMIT]
    _note_card_flow_event(mem, cur, 'open', card=flow.get('card'), source=source,
                          note=flow.get('note'), ally_hp=flow.get('ally_hp_at_open'),
                          enemy_hp=flow.get('enemy_hp_at_open'))
    return flow


def _remember_card_gate(cur, card, entry):
    if not isinstance(cur, dict) or not isinstance(card, str) or not card:
        return
    gates = cur.get('card_gate_history')
    if not isinstance(gates, dict):
        gates = {}
        cur['card_gate_history'] = gates
    if card not in gates and len(gates) >= CARD_GATE_HISTORY_LIMIT:
        gates.pop(next(iter(gates)), None)
    gates[card] = dict(entry)


def _carried_card_provenance(mem, cur):
    """Actual carried-card candidates and where each carry claim came from."""
    if not isinstance(cur, dict):
        return []
    step = cur.get('step')
    order = _order_for_step(mem, step)
    entries = {}

    def add(cards, source):
        if not isinstance(cards, (list, tuple)):
            return
        for card in cards:
            if not isinstance(card, str) or not card:
                continue
            row = entries.setdefault(card, {'card': card, 'provenance': []})
            if source not in row['provenance']:
                row['provenance'].append(source)

    add(cur.get('planned_cards'), 'planned_cards')
    if isinstance(order, dict):
        add(order.get('cards'), 'order_plan')
        binding = order.get('departure_binding')
        if isinstance(binding, dict):
            add(binding.get('cards'), 'departure_binding')
            roles = binding.get('roles') if isinstance(binding.get('roles'), dict) else {}
            add(roles.get('rare'), 'departure_role:rare')
            strong = roles.get('strong')
            add(strong_card_kit_cards(strong), 'departure_role:strong')
            add(roles.get('override'), 'departure_role:override')
    sortie = _sorties(mem).get(step) if step else None
    if isinstance(sortie, dict):
        add(sortie.get('cards'), 'sortie_record')
    try:
        add(_confirmed_carried_kit(mem, cur), 'confirmed_kit_remaining')
    except Exception:
        pass
    defense = cur.get('defense_card_menu')
    if isinstance(defense, dict):
        add(defense.get('cards'), 'defense_menu_read')
    for key, source in (('rare_card_kit', 'rare_card_kit'),
                        ('strong_card_kit', 'strong_card_kit'),
                        ('dropper_card_kit', 'dropper_card_kit')):
        ledger = mem.get(key)
        raw = ledger.get(step) if isinstance(ledger, dict) and step else None
        if isinstance(raw, dict):
            raw = [raw.get('card')]
        elif isinstance(raw, str):
            raw = [raw]
        add(raw, source)

    attempted = {*(cur.get('cards_selected') or []), *(cur.get('cards_used') or []),
                 *(cur.get('cards_unclassified') or []), *(cur.get('cards_missing') or [])}
    rows = []
    for card, row in entries.items():
        if card in (cur.get('cards_used') or []):
            state = 'used'
        elif card in (cur.get('cards_selected') or []):
            state = 'selected'
        elif card in (cur.get('cards_unclassified') or []):
            state = 'unclassified'
        elif card in (cur.get('cards_missing') or []):
            state = 'missing'
        else:
            state = 'leftover'
        rows.append({**row,
                     'state': state,
                     'remaining': card not in attempted,
                     'usable_in_battle': bool(card not in reference.BOSS_ONLY_CARDS
                                              or _boss_tactics_allowed(mem, cur))})
    return rows[:8]


def _card_flow_snapshot(flow):
    if not isinstance(flow, dict):
        return None
    return {'card': flow.get('card'), 'stage': flow.get('stage'),
            'selection_planned': bool(flow.get('selection_planned'))}


def _critical_survival_evidence(mem, cur):
    """Compact inputs behind the critical-card exception, including history."""
    ally_hp = cur.get('ally_hp')
    enemy_summon = bool(cur.get('egg_battle') or mem.get('egg_battle')
                        or cur.get('card_summon_observed') or cur.get('enemy_summon_observed')
                        or cur.get('summon_scene'))
    boss = bool(cur.get('enemy') in chart.BOSSES.values()
                or cur.get('enemy') in reference.BOSS_GENERALS
                or cur.get('boss_battle') or cur.get('boss')
                or chart.is_boss_castle(cur.get('castle')))
    critical_now = _critical_survival_needed(cur)
    critical = bool(cur.get('critical_survival_needed_observed') or critical_now)
    behind_now = _behind(cur)
    behind = bool(cur.get('survival_needed_observed') or behind_now
                  or cur.get('card_damage_rescue_needed') is True)
    balance = _melee_balance(cur)
    return {'needed': critical,
            'needed_now': critical_now,
            'needed_observed': bool(cur.get('critical_survival_needed_observed')),
            'ally_critical_hp': bool(type(ally_hp) is int and 0 < ally_hp <= GENERAL_CRITICAL_RETREAT_HP),
            'enemy_summon': enemy_summon,
            'boss': boss,
            'behind': behind,
            'behind_now': behind_now,
            'card_hp_unread': bool(cur.get('card_hp_unread')),
            'card_damage_rescue_needed': bool(cur.get('card_damage_rescue_needed')),
            'melee_balance': {key: balance.get(key) for key in
                              ('ally_combat', 'enemy_combat', 'ally_melee_score',
                               'enemy_melee_score', 'soldiers_current')}}


def _card_miss_evidence(mem, cur, card, *, outcome=None):
    """Self-contained evidence for judging one unused carried boss card."""
    opens = [dict(row) for row in (cur.get('card_flow_opens') or [])
             if isinstance(row, dict)]
    opening = next((row for row in reversed(opens) if row.get('card') == card), None)
    gates = cur.get('card_gate_history') if isinstance(cur.get('card_gate_history'), dict) else {}
    gate = gates.get(card)
    if gate is None and isinstance(cur.get('card_assessment'), dict) and cur['card_assessment'].get('card') == card:
        assessment = cur['card_assessment']
        gate = {'card': card, 'allowed': assessment.get('allowed'),
                'role': assessment.get('reason'), 'source': 'current_assessment',
                'ally_hp': cur.get('ally_hp'), 'enemy_hp': cur.get('enemy_hp')}
    if isinstance(gate, dict):
        gate = {key: gate.get(key) for key in
                ('card', 'allowed', 'role', 'source', 'ally_hp', 'enemy_hp', 'tick', 'seq')
                if key in gate}
    else:
        gate = None
    flow = cur.get('card_flow') if isinstance(cur.get('card_flow'), dict) else {}
    history = [dict(row) for row in (cur.get('card_flow_history') or [])
               if isinstance(row, dict)][-CARD_FLOW_HISTORY_LIMIT:]
    return {'outcome': outcome,
            'ally_hp_at_open': (opening or {}).get('ally_hp'),
            'enemy_hp_at_open': (opening or {}).get('enemy_hp'),
            'enemy_soldiers_at_open': (opening or {}).get('enemy_soldiers'),
            'card_opened': bool(opening),
            'any_card_opened': bool(opens),
            'card_open_card': (opening or {}).get('card'),
            'card_open_stage': (opening or {}).get('stage'),
            'card_open_source': (opening or {}).get('source'),
            'ally_hp_at_end': cur.get('ally_hp'),
            'enemy_hp_at_end': cur.get('enemy_hp'),
            'start_ally_hp': cur.get('start_ally_hp'),
            'start_enemy_hp': cur.get('start_enemy_hp'),
            'critical_survival': _critical_survival_evidence(mem, cur),
            'enemy_summon_observed': bool(cur.get('egg_battle') or mem.get('egg_battle')
                                          or cur.get('card_summon_observed')
                                          or cur.get('enemy_summon_observed')
                                          or cur.get('summon_scene')),
            'carried_cards': _carried_card_provenance(mem, cur),
            'damage_gate': gate,
            'card_flow': _card_flow_snapshot(flow),
            'card_flow_opens': opens[-CARD_FLOW_OPEN_LIMIT:],
            'card_flow_history': history}


def _bind_battle_strategy(mem, cur):
    if 'strategy_variant' in cur:
        return
    step = cur.get('step')
    retry = (mem.get('retry_context') or {}).get(step)
    sortie = (_plan_region(mem).get('order_context') or {}).get(step) or {}
    if sortie.get('actual_general') != cur.get('ally'):
        sortie = {}
    if retry or (_plan_region(mem).get('card_override') or {}).get(step):
        cur['strategy_variant'] = (retry or {}).get('strategy_variant', 'retry_with_opening_cards')
        cur['deviation_reason'] = (retry or {}).get('deviation_reason') or '保存済みの再攻撃用切り札計画を適用（元の敗北詳細は未分類）'
        cur['strategy_expected'] = (retry or {}).get('expected_metric') or {'goal': '敵HP減少と戦闘勝利'}
    elif sortie:
        cur['strategy_variant'] = sortie.get('strategy_variant', 'chart')
        cur['deviation_reason'] = sortie.get('deviation_reason')
        cur['strategy_expected'] = sortie.get('expected_metric')
    else:
        cur['strategy_variant'] = mem.get('variant', 'chart')
        cur['deviation_reason'] = None
        cur['strategy_expected'] = {'goal': 'チャート戦術による戦闘勝利'}


def _migrate_card_evidence(mem):
    """Legacy cards_used mixed selections/missing cards with actual use."""
    for scope in ('stats', 'previous_stats'):
        stats = mem.get(scope)
        if not isinstance(stats, dict) or stats.get('card_evidence_version') == 1:
            continue
        had_previous = 'cards_used' in stats
        previous = stats.get('cards_used')
        stats.update(cards_used=None, cards_confirmed=0, card_evidence_version=1)
        if had_previous:
            _record(mem, 'metric_invalidated', metric='cards_used', metric_scope=scope,
                    observed_metric={'previous_inferred_count': previous if type(previous) is int else None,
                                     'cards_used': None},
                    reason='旧切り札集計は予定・欠品を含むため未分類化。以後は実使用証拠のみ別途加算')
    cur = mem.get('battle')
    if not isinstance(cur, dict):
        return
    _bind_battle_strategy(mem, cur)
    if cur.get('card_evidence_version') == 1:
        return
    legacy = list(cur.get('cards_used') or [])
    cur.update(cards_used=[], cards_selected=[], cards_missing=[],
               cards_unclassified=legacy, card_consumption_complete=False, card_evidence_version=1)
    flow = cur.get('card_flow')
    if flow and flow.get('stage') == 'announce':
        pending = flow.get('card')
        if pending and pending not in legacy:
            cur['cards_unclassified'].append(pending)
        cur['card_flow'] = None
    _record(mem, 'battle_card_evidence_migrated', **_battle_labels(cur),
            observed_metric={'legacy_cards_unclassified': legacy},
            reason='旧戦闘の選択済みリストは実使用証拠でないためafter_cardを解禁しない')


def _card_chain_attempt_count(cur):
    """Settled card-use episodes that may unlock the next carried card.

    A confirmed use is the strong case. A selected card whose announce
    receipt stayed uncalibrated is weaker evidence, but it is still a bounded
    spend episode: the ambiguous card itself is already subtracted from the
    remaining kit, while every other carried card is certainly unused. Legacy
    unclassified rows without a selection stay excluded (the migration note
    explicitly must not unlock after_card chaining).
    """
    used = len(cur.get('cards_used') or [])
    selected = set(cur.get('cards_selected') or [])
    unconfirmed = sum(1 for card in (cur.get('cards_unclassified') or [])
                      if card in selected)
    return used + unconfirmed


def _card_spend_ledger_step(mem, cur, flow):
    step = cur.get('step') or (flow or {}).get('kit_step')
    if not step and cur.get('side') != 'defense':
        step, _snapshot = _launched_carried_snapshot(mem, cur.get('ally'))
    return step


def _book_card_spent(mem, cur, flow, card):
    if not isinstance(card, str) or not card:
        return
    step = _card_spend_ledger_step(mem, cur, flow)
    if not step:
        return
    spent = mem.setdefault('kit_spent', {}).setdefault(step, [])
    spent.append(card)
    # A step can be re-launched while the earlier unit is still marching.
    # Keep the same consumption on the exact sortie receipt too; the shared
    # step ledger is reset for the new launch and cannot separate the two.
    sortie = _receipt_owned_sortie(mem, step, (cur or {}).get('ally'))
    if isinstance(sortie, dict):
        own = sortie.setdefault('kit_spent', [])
        if isinstance(own, list):
            own.append(card)


def _note_card_used(cur, card):
    """Append one confirmed physical card-use copy to the evidence multiset."""
    if not isinstance(card, str) or not card:
        return
    cur.setdefault('cards_used', []).append(card)


def _confirm_card_effect(mem, cur, flow, *, observed, expected, reason):
    """Book a selected card as used from measured post-selection effects."""
    flow = flow if isinstance(flow, dict) else {}
    card = flow.get('card')
    if not isinstance(card, str) or not card:
        return False
    cur['card_consumption_complete'] = True
    _book_card_spent(mem, cur, flow, card)
    _note_card_used(cur, card)
    _record(mem, 'battle_card_effect_confirmed', **_card_actor_labels(cur),
            card=card, observed_metric=observed, expected_metric=expected,
            reason=reason)
    _note_card_flow_event(mem, cur, 'effect_confirmed', card=card,
                          evidence=(observed or {}).get('evidence') if isinstance(observed, dict) else None,
                          ally_hp=cur.get('ally_hp'), enemy_hp=cur.get('enemy_hp'))
    cur['card_flow'] = None
    cur.pop('card_pending_confirm', None)
    return True


def _card_use_unclassified(mem, cur, reason, *, selected_interrupted=False):
    flow = cur.get('card_flow') or {}
    card = flow.get('card')
    selected = (selected_interrupted
                or flow.get('selection_planned') is True
                or (isinstance(card, str)
                    and card in (cur.get('cards_selected') or [])))
    if not selected:
        # g496: the B/menu opening expired before any list selection, but the
        # old path consumed an イッテツーン and counted it for after_card.
        # Preserve the carried kit and retry only this tactic, boundedly.
        tid = flow.get('tactic_id')
        done = cur.get('tactics_done', [])
        if tid is None and card:
            matches = [item for item in done if item.endswith(':' + card)]
            if len(matches) == 1:
                tid = matches[0]  # a flow opened by the previous bot version
        failures = cur.setdefault('card_open_failures', {})
        count = int(failures.get(tid, 0)) + 1 if tid else CARD_OPEN_ATTEMPTS
        retry_pending = False
        if tid:
            failures[tid] = count
            if count < CARD_OPEN_ATTEMPTS and tid in done:
                done.remove(tid)
                retry_pending = True
        if retry_pending:
            cur['card_open_retry_pending'] = {'tactic_id': tid, 'waits': 0}
        else:
            cur.pop('card_open_retry_pending', None)
        _record(mem, 'battle_card_open_unclassified', **_card_actor_labels(cur), card=card,
                expected_metric='実メニューと札一覧の選択',
                observed_metric={'selection_planned': False, 'attempts': count,
                                 'stage': flow.get('stage'), 'cause': reason,
                                 'retry_allowed': bool(tid and count < CARD_OPEN_ATTEMPTS)},
                reason='札の選択前に操作が戻ったため携行札を差し引かず、有限回だけ再試行')
        _note_card_flow_event(mem, cur, 'open_unclassified', card=card,
                              selection_planned=False, attempts=count, cause=reason)
        cur['card_flow'] = None
        return
    selection_counts = Counter(_card_selection_copy_entries(cur))
    used_counts = Counter(item for item in (cur.get('cards_used') or ())
                          if isinstance(item, str))
    already_confirmed = bool(card and selection_counts.get(card, 0) > 0
                             and used_counts.get(card, 0) >= selection_counts.get(card, 0))
    if card and not already_confirmed:
        cur.setdefault('cards_unclassified', []).append(card)
        # The banner hides the HP panel, so the drop is only visible once the
        # menu closes; leave a pending confirmation for battle_step.
        if type(flow.get('enemy_hp_at_open')) is int:
            cur['card_pending_confirm'] = {'card': card,
                                           'hp': flow['enemy_hp_at_open'],
                                           'tick': int(mem.get('tick') or 0)}
        # A selected card with no calibrated receipt still leaves the kit for
        # this sortie: re-planning it would open an empty list next battle.
        # An intermediate-castle/chain battle may carry no step of its own;
        # use the launch-snapshot key carried by the card flow (or the same
        # actor's newest launched snapshot) instead of dropping the ledger.
        _book_card_spent(mem, cur, flow, card)
    if not already_confirmed:
        cur['card_consumption_complete'] = False
    if not already_confirmed and not cur.get('deviation_reason'):
        cur['strategy_variant'] = 'card_use_unclassified'
        cur['deviation_reason'] = reason
    confirmation = 'already_confirmed' if already_confirmed else 'unclassified'
    _record(mem, 'battle_card_unclassified', **_card_actor_labels(cur), card=card,
            expected_metric='選択した切り札の実使用告知',
            observed_metric={'confirmation': confirmation,
                             **({'selected_interrupted': True,
                                 'stage': flow.get('stage')} if selected_interrupted else {})},
            reason=reason)
    if already_confirmed:
        _note_card_flow_event(mem, cur, 'release_confirmed', card=card,
                              selection_planned=True, cause=reason)
    else:
        _note_card_flow_event(mem, cur, 'use_unclassified', card=card,
                              selection_planned=True, cause=reason)
    if not already_confirmed and flow.get('egg_drop_only'):
        _egg_drop_trace(mem, cur, 'unclassified', card=card,
                        tactic_id=flow.get('tactic_id'), reason=reason)
    cur['card_flow'] = None


def _release_interrupted_card_flow(mem, cur, reason):
    """Release a card flow without erasing selected-but-unconfirmed evidence.

    Menu interruptions historically dropped pre-selection flows silently.  Keep
    that clean-kit behaviour until the selection input exists in the ledger;
    after it, the same interruption is consumption-unconfirmed evidence.
    """
    flow = cur.get('card_flow') or {}
    card = flow.get('card')
    if isinstance(card, str) and card in (cur.get('cards_selected') or []):
        _card_use_unclassified(mem, cur, reason, selected_interrupted=True)
    else:
        cur['card_flow'] = None


def _remember_egg_preempted_card(cur, flow):
    """Keep the tactical identity of a card flow interrupted for the ally egg.

    A pre-selection release intentionally leaves no consumption ledger entry,
    so without this small receipt the post-egg melee panel cannot tell that the
    opening card was already committed before the egg took priority.  HP
    baselines are deliberately not copied: a resumed open must measure its own
    effect from the new menu open.
    """
    if not isinstance(cur, dict) or not isinstance(flow, dict):
        return
    card = flow.get('card')
    if not isinstance(card, str) or not card:
        return
    keys = ('card', 'tactic_id', 'note', 'kit_step', 'egg_drop_only',
            'egg_capture', 'egg_denial_lethal')
    cur['egg_preempted_card'] = {key: flow[key] for key in keys if key in flow}


def reset_battle_controls(mem):
    mem['egg_battle'] = False
    mem.pop('battle_menu_pending_ticks', None)
    for key in ('egg_action', 'egg_key', 'egg_menu_stage', 'egg_battle_row_dead',
                'egg_retreat_tried', 'egg_retreat_flow', 'egg_choice', 'egg_row_dead',
                'indep_menu', 'indep_menu_key', 'indep_menu_action',
                'monster_menu_key', 'monster_menu_cursor', 'monster_menu_hold',
                'monster_menu_choice', 'monster_menu_choice_key', 'monster_menu_choice_scope', 'monster_menu_cursor_recheck', 'monster_panel',
                'omedetori_cycle_menu', 'balloon_finch_survival_menu', 'monster_menu_choices_menu',
                'egg_resummon_blocked_menu', 'monster_stall_resummons_menu',
                'rescue_reentry_count', 'rescue_rearm_count', 'lampkin_cycle'):
        mem.pop(key, None)


def _strong_cards_carried(mem, cur):
    """この戦闘で実際に携行している強い切り札(消費・破棄済みは除く)。

    計画は携行実績ではない。出撃確認の読めた札一覧だけを正本にし、
    この出撃で消費済みのコピーを差し引いてから戦術にする。
    """
    step = cur.get('step')
    from ..strategy.execution import bound_fields, execution_claimed
    from ..strategy.orders import _order_for_step
    order = _order_for_step(mem, step)
    bound = bound_fields(order, mem)
    if bound is not None:
        if cur.get('ally') != bound['general']:
            return []
        kit = strong_card_kit_cards(bound['roles']['strong'])
        carried = list(bound['cards'])
        for card in (mem.get('kit_spent') or {}).get(step) or ():
            if card in carried:
                carried.remove(card)
        return [card for card in kit if card in carried]
    if execution_claimed(mem, step):
        return []
    kit = strong_card_kit_cards((mem.get('strong_card_kit') or {}).get(step))
    if not kit or not step:
        return []
    context = (_plan_region(mem).get('order_context') or {}).get(step) or {}
    observed = (context.get('observed_metric') or {}).get('cards')
    if not isinstance(observed, list):
        return []
    carried = list(observed)
    for card in (mem.get('kit_spent') or {}).get(step) or ():
        if card in carried:
            carried.remove(card)
    return [card for card in kit if card in carried]


def _strong_enemy(mem, cur):
    """この敵が「強い将軍」か (gcgx shogun.html の戦闘・最大HPを主判定)。

    返り値は (verdict, evidence)。ボスは後期ボスが表 (SFC ID 0..127) に載らない
    ため、表の値に関わらず強い将軍とみなす。判定不能 (表に無い) は False に
    正規化し、積極利用は True の時だけ許可する。
    """
    enemy, ally = cur.get('enemy'), cur.get('ally')
    if ally == NAME:
        ally = 'しゅじんこう'
    verdict, evidence = reference.strong_general(enemy, ally)
    if enemy and enemy in chart.BOSSES.values():
        return True, {**evidence, 'rule': 'boss'}
    return verdict is True, evidence


def _strong_card_tactics(mem, cur, enemy):
    """携行した強い切り札を開幕に使う戦術 (実行は強い将軍と判定された時だけ)。"""
    return [{'enemy': enemy, 'card': card, 'open': True, 'step': cur.get('step'),
             'tactic_id': f"strong:{cur.get('step')}:{card}", 'strong_only': True,
             'note': '出撃時に携行した強い切り札を強い将軍へ開幕で使う'}
            for card in _strong_cards_carried(mem, cur)]


def _card_damage_context(mem, cur):
    """Prediction inputs and a bounded refusal key from current observations."""
    enemy = cur.get('enemy')
    summoned = bool(cur.get('egg_battle') or mem.get('egg_battle')
                    or cur.get('card_summon_observed'))
    if summoned:
        # The saved ordinary enemy HP is not the summoned monster's HP.
        # This gate only prevents a *future* summon; keep its damage unknown.
        target = ('boss_monster' if (enemy in reference.BOSS_GENERALS
                                    or enemy in chart.BOSSES.values() or enemy in reference.BOSS_HP)
                  else 'egg_monster')
    else:
        if enemy in reference.BOSS_GENERALS:
            target = 'boss_general'
        elif enemy in chart.BOSSES.values() or reference.is_boss_target(enemy):
            target = 'boss_monster'
        else:
            target = 'general'
    if (cur.get('card_context_unclassified')
            or any(type(cur.get(key)) is int and cur[key] <= 0 for key in ('enemy_hp', 'ally_hp'))
            or (summoned and cur.get('card_summon_observed') is not True)):
        target = 'unknown'
    fresh = cur.get('card_soldiers_current') is True and not summoned
    hp_known = not cur.get('card_hp_unread') and not summoned
    return {'target_kind': target, 'enemy_name': enemy,
            'enemy_hp': cur.get('enemy_hp') if hp_known else None,
            'ally_hp': cur.get('ally_hp') if hp_known else None,
            'ally_soldiers': cur.get('ally_soldiers') if fresh else None,
            'enemy_soldiers': cur.get('enemy_soldiers') if fresh else None}


def _monster_only_eggless_card_allowed(mem, cur, card):
    """Static ownership + live target rule for バグストーム-type cards."""
    if card not in reference.MONSTER_ONLY_EGGLESS_CARDS:
        return True
    if not isinstance(cur, dict) or not reference.is_eggless_general(cur.get('ally')):
        return False
    target = _card_damage_context(mem, cur).get('target_kind')
    return target in {'egg_monster', 'boss_monster'}


def _card_damage_key(mem, cur):
    context = _card_damage_context(mem, cur)
    # Reevaluate v151 refusals once after hotload, within the existing budget.
    return [2, cur.get('ally'), cur.get('side'), *context.values()]


CARD_CONTROL_SETUP = frozenset({'クースカン', 'ブレイコウ'})


def _control_melee_advantage(cur, enemy_hp, ally_soldiers, enemy_soldiers):
    """A healthy normal army can follow up; this is not a victory guarantee."""
    ally = reference.general_strength('しゅじんこう' if cur.get('ally') == NAME else cur.get('ally'))
    enemy = reference.general_strength(cur.get('enemy'))
    hp = cur.get('ally_hp')
    return (ally is not None and enemy is not None
            and cur.get('enemy') not in reference.BOSS_GENERALS
            and all(type(n) is int and n > 0 for n in (hp, enemy_hp))
            and all(type(n) is int and 0 <= n <= 6 for n in (ally_soldiers, enemy_soldiers))
            and ally_soldiers > 0 and ally_soldiers >= enemy_soldiers
            and ally[1] >= enemy[1]
            and hp > GENERAL_CRITICAL_RETREAT_HP
            and hp * 10 > ally[0] * BEHIND_EGG_RATIO_TENTHS
            and hp >= enemy_hp * 2)


def _card_halving_leads(cur, estimate):
    """クースカン halves the general's HP: after it we are not behind in HP.

    Owner 2026-11-04: 切り札はピンチの救済ではなく状況を有利にするために使う。
    Holding it does not stop a lost melee, it only throws the card away (g1133
    22:45: ally 38 vs enemy 46, クースカン refused six times in 36 s with no
    input, then the general retreated with the card unused; 14 refusals in 90
    minutes). The strict follow-up projection (``_control_melee_advantage``:
    twice the HP, army and combat parity) still decides the melee hold after
    the card; this only decides whether to open it. Bosses and unread HP keep
    the old refusal.
    """
    hp, remaining = cur.get('ally_hp'), estimate['remaining_hp_upper']
    return (estimate['effect_kind'] == 'half_enemy_hp' and not estimate['self_harm']
            and estimate['target_kind'] == 'general'
            and cur.get('enemy') not in reference.BOSS_GENERALS
            and type(estimate['damage_lower_bound']) is int and estimate['damage_lower_bound'] > 0
            and type(remaining) is int and type(hp) is int and hp > 0 and remaining <= hp)


def _card_melee_projection(cur, card, context, estimate):
    # gcgx kirihuda.html: クースカン halves enemy general/soldier HP and
    # stuns. Keep the prospective effect separate from observed live HP.
    hp = context['enemy_hp']
    ours, theirs = context['ally_soldiers'], context['enemy_soldiers']
    if (card != 'クースカン' or estimate['target_kind'] != 'general'
            or type(hp) is not int or hp <= 0
            or not _control_melee_advantage(cur, (hp + 1) // 2, ours, theirs)):
        return None
    return {'enemy_hp_before': hp, 'enemy_hp_after_upper': (hp + 1) // 2,
            'enemy_soldier_hp_after_upper': theirs * ((reference.GENERAL_SOLDIER_HP + 1) // 2),
            'ally_soldiers': ours, 'enemy_soldiers': theirs,
            'effect_confirmation': 'unclassified', 'rule': 'healthy_hp_double_equal_army_combat'}


def _watch_card_melee(mem, cur, gate):
    if (gate['role'] in ('control_then_melee_not_a_kill', 'observed_control_chain_not_a_kill')
            and gate.get('melee_followup')):
        cur['card_melee_followup'] = {**gate['melee_followup'],
            'ally': cur.get('ally'), 'enemy': cur.get('enemy'),
            'selected_tick': int(mem.get('tick') or 0), 'bursts': 0}
    else:
        cur.pop('card_melee_followup', None)


def _card_melee_ready(mem, cur):
    watch = cur.get('card_melee_followup') or {}
    hp = cur.get('enemy_hp')
    return bool(watch and 'クースカン' in cur.get('cards_selected', [])
                and (watch.get('ally'), watch.get('enemy')) == (cur.get('ally'), cur.get('enemy'))
                and 0 <= int(mem.get('tick') or 0) - watch['selected_tick'] <= CARD_MELEE_OBSERVE_LIMIT
                and watch['bursts'] < MELEE_HOLD_LIMIT
                and not (cur.get('egg_battle') or mem.get('egg_battle') or cur.get('card_summon_observed'))
                and not cur.get('card_hp_unread') and cur.get('card_soldiers_current') is True
                and type(hp) is int and 0 < hp <= watch['enemy_hp_after_upper']
                and hp < watch['enemy_hp_before']
                and _control_melee_advantage(cur, hp, cur.get('ally_soldiers'), cur.get('enemy_soldiers')))


# gcgx EggHero 白兵戦闘処理 (X はキャラ左端)。前衛の開始位置と接触間隔、
# 左右の壁、後退初速ごとの後退ドット。将軍は後衛 (前衛の 24 ドット後ろ) に
# 立つとみる: 剣の稽古の初接触 (同じ戦闘14同士) で敵将軍 X=85 は前衛の
# 接触 112 から 24 と押し返しを引いた値に合う。兵士が無くてもそう扱う。
CLASH_ENEMY_FRONT_START = 48
CLASH_ALLY_FRONT_START = 200
CLASH_GAP = 24
CLASH_LEFT_WALL = 4
CLASH_RIGHT_WALL = 240
CLASH_REAR_OFFSET = 24
CLASH_BACKOFF_DOTS = {5: 62, 6: 77, 7: 92, 8: 107, 9: 122, 10: 137}
CLASH_MASH_MAX = 8            # 後退中の連打は 8 回分までしか加速に入らない
CLASH_APTITUDE_SPEED = 6      # 得意地形・季節。城攻・城守・洞窟は速度が上がらない
CLASH_NO_SPEED_APTITUDES = frozenset({'', '城攻', '城守', '洞窟'})
CLASH_MARGIN = 16             # 離散移動・押し返し・壁際の処理順の誤差
CLASH_SAFE_EFFECTS = frozenset({'fixed', 'hp_scaled', 'soldier_clear'})


def _backoff_dots(pusher_soldiers, pushed_soldiers, pusher_combat):
    """押し返された側の後退ドット。初速が表の外なら None (外挿しない)。"""
    a = max(0, 2 * pusher_soldiers - 2 * pushed_soldiers)
    return CLASH_BACKOFF_DOTS.get(max(5, (a + pusher_combat) // 4 + 4))


def _enemy_egg_reach(mem, cur, context, estimate):
    """攻城戦の残りの白兵で、敵の思考タイプの卵判定に届くか。

    gcgx EggHero 卵使用思考: B (瀕死) と D (4の倍数) は敵将軍の壁接触、
    C は接触時の敵将軍 X <= 話数*4+32 で判定する。A は開幕で決まり、当方の
    携行は47以下。押し合いの加速・後退から、敵の加速は下限 (兵士0・連打0・
    城補正0)、当方は上限 (兵士は読めた数か6・連打8・得意補正) で
    敵将軍の最左位置を出す。接触ごとに左へ寄るなら届くとする。
    単発の切り札は位置を動かさないので、届かなければ倒し切れなくても
    この戦闘で卵は出ない。止める・半減・自傷の札は位置に効くので対象外。
    """
    chapter = mem.get('chapter')
    enemy_name = cur.get('enemy')
    ally_name = 'しゅじんこう' if cur.get('ally') == NAME else cur.get('ally')
    ally = reference.general_strength(ally_name)
    enemy = reference.general_strength(enemy_name)
    profile = reference.general_profile(ally_name)
    if (cur.get('side') != 'attack' or type(chapter) is not int or chapter not in range(1, 13)
            or enemy_name in reference.BOSS_GENERALS or enemy_name in chart.BOSSES.values()
            or ally is None or enemy is None or profile is None
            or estimate['effect_kind'] not in CLASH_SAFE_EFFECTS or estimate['self_harm']):
        return None
    triggers = enemy_egg_triggers(enemy_name, player_castle_defense=False)
    ours = context['ally_soldiers']
    ours = ours if type(ours) is int and 0 <= ours <= reference.MAX_BATTLE_SOLDIERS else None
    soldiers = reference.MAX_BATTLE_SOLDIERS if ours is None else ours
    aptitude = 0 if profile['aptitude'] in CLASH_NO_SPEED_APTITUDES else CLASH_APTITUDE_SPEED
    ally_accel = 2 * soldiers + CLASH_MASH_MAX + 16 + ally[1] + aptitude
    enemy_accel = 16 + enemy[1]
    enemy_back = _backoff_dots(soldiers, 0, ally[1])
    ally_back = _backoff_dots(0, soldiers, enemy[1])
    clash_x = chapter * 4 + 32
    bound = {'ally_soldiers_upper': soldiers, 'ally_accel_upper': ally_accel,
             'enemy_accel_lower': enemy_accel, 'enemy_backoff_upper': enemy_back,
             'ally_backoff_lower': ally_back, 'clash_x_threshold': clash_x,
             'clash_checked': triggers.clash_position is not False,
             'enemy_general_x_min': None, 'unreachable': False}
    if enemy_back is None or ally_back is None or enemy_accel * ally_back < ally_accel * enemy_back:
        return bound  # 接触が左へ寄り続け、いずれ敵将軍が壁に当たる
    travel = CLASH_ALLY_FRONT_START - CLASH_ENEMY_FRONT_START - CLASH_GAP
    first = CLASH_ENEMY_FRONT_START + travel * enemy_accel / (enemy_accel + ally_accel)
    # 当方の将軍が右壁で後退を止められると接触はここへ寄っていく。
    settled = (CLASH_RIGHT_WALL - CLASH_REAR_OFFSET - CLASH_GAP
               - enemy_back * ally_accel / enemy_accel)
    general_x = min(first, settled) - CLASH_MARGIN - CLASH_REAR_OFFSET
    bound['enemy_general_x_min'] = round(general_x, 1)
    bound['unreachable'] = (general_x - enemy_back > CLASH_LEFT_WALL
                            and (not bound['clash_checked'] or general_x > clash_x))
    return bound


def _card_wears_down_enemy(estimate):
    """A plain hit that reaches the general or removes a soldier.

    Owner 2026-11-02: damage the soldiers absorb is not lost, the army gap it
    opens wins the melee. Halving, healing and self-harm keep their own rules.

    """
    raw, pool = estimate['raw_damage_min'], estimate['enemy_soldier_hp_upper']
    soldiers = estimate['enemy_soldiers_upper']
    if (estimate['effect_kind'] not in CLASH_SAFE_EFFECTS or estimate['self_harm']
            or type(raw) is not int or raw <= 0 or type(pool) is not int):
        return False
    return raw > pool or (soldiers > 0 and raw >= pool / soldiers)


def _boss_card_wears_down_enemy(estimate, cur):
    """#4411: a boss hit that the ordinary "remove a soldier" proxy misses.

    A boss soldier has 100 HP, so a 90-damage card never removes one even
    though the pool really drops.  A positive guaranteed raw hit is the
    whittle-down itself.  This is not a claim about the general's own HP:
    damage_lower_bound stays as the estimator computed it, and the gate
    keeps every egg flag and threat untouched.  The stale-chain guard is
    scoped here so the ordinary permission above is never withdrawn.
    """
    if estimate['target_kind'] != 'boss_general' or _card_wears_down_enemy(estimate):
        return False
    raw, pool = estimate['raw_damage_min'], estimate['enemy_soldier_hp_upper']
    if (estimate['effect_kind'] not in CLASH_SAFE_EFFECTS or estimate['self_harm']
            or type(raw) is not int or raw <= 0 or type(pool) is not int):
        return False
    return not _card_control_chain_pending(cur)


def _card_control_chain_pending(cur):
    """A half/control card is selected but its effect has not been re-observed.

    #4411: an unconfirmed クースカン/ブレイコウ chain must not authorize a
    boss hit.  The next real panel has to prove the soldier state again.
    """
    pending = [*(cur.get('cards_selected') or []), *(cur.get('cards_unclassified') or [])]
    return any(card in CARD_CONTROL_SETUP for card in pending)


def _ally_burst_danger(cur, hp):
    """Persistent latch for a measured burst drop inside its two-hit band.

    The latest drop can arm the latch at once.  The battle maximum may also
    arm it when a later positive hit carries HP into that larger hit's
    two-hit band, unless the current combat-weighted melee is clearly
    safe (better than 2:1); in a continuous castle attack the next exchange can otherwise end the defender
    and leave the successor no controlled rescue window (#6857).
    """
    if not isinstance(cur, dict) or type(hp) is not int:
        return False
    last = cur.get('last_ally_hp_drop')
    maximum = cur.get('max_ally_hp_drop')
    if type(last) is int and last >= 6 and hp <= last * 2:
        cur['ally_burst_danger_observed'] = True
    elif (type(last) is int and last > 0 and type(maximum) is int
          and maximum >= 6 and hp <= maximum * 2):
        balance = _melee_balance(cur)
        ours, theirs = balance.get('ally_melee_score'), balance.get('enemy_melee_score')
        clearly_safe = (balance.get('soldiers_current') is True
                        and ours is not None and theirs is not None
                        and ours > theirs * 2)
        if not clearly_safe:
            cur['ally_burst_danger_observed'] = True
    if cur.get('ally_burst_danger_observed') is not True:
        return False
    if type(maximum) is int and maximum > 0 and hp > maximum * 2:
        cur.pop('ally_burst_danger_observed', None)
        return False
    return True


def _ordinary_general_losing_battle(cur):
    """通常将軍戦で、敗北へ向かう局面として救済判定が開く状態か。"""
    if not isinstance(cur, dict):
        return False
    enemy = cur.get('enemy')
    if (not isinstance(enemy, str) or not enemy
            or enemy in reference.BOSS_GENERALS or enemy in chart.BOSSES.values()
            or cur.get('event_duel') or cur.get('egg_battle')
            or cur.get('card_summon_observed') or cur.get('enemy_summon_observed')
            or cur.get('enemy_transform_observed')
            or cur.get('card_hp_unread') or cur.get('card_context_unclassified')):
        return False
    hp, enemy_hp, start = (cur.get(k) for k in ('ally_hp', 'enemy_hp', 'start_ally_hp'))
    if any(type(n) is not int or n <= 0 for n in (hp, enemy_hp)):
        return False
    if (hp <= GENERAL_CRITICAL_RETREAT_HP
            or hp * 10 <= enemy_hp * BEHIND_EGG_RATIO_TENTHS):
        return True
    if type(start) is int and start > 0 and hp < enemy_hp and hp * 5 <= start * 2:
        return True
    # survival を開いた致命的ペースのバースト被弾では、静的条件の「敗色」へ
    # 落ちるまで切り札を温存すると次の被弾で間に合わない。消耗開戦や開幕劣勢は
    # メニュー確認の対象だが、敵が既に低HPの有利側まで札使用へ緩めない。
    if (_ally_burst_danger(cur, hp)
            and not _one_hit_lethal(cur) and not _hp1_resource_hold(cur)):
        return True
    # 「敗色」とみなす70%帯まで待つと、少しずつ押し負ける戦闘では
    # 切り札確認が次の被弾に間に合わない。救済経路では、現在のHP/兵数/戦闘値で
    # 少しでも劣勢なら開く。非致死拒否の撤回自体は戦況へ依存しない。
    return _combat_behind(cur) or _behind(cur)


def _card_damage_gate(mem, cur, card, *, listed_cards=None):
    """A selection gate, separate from use, hit, kill and egg-loss receipts.

    B may inspect a real inventory even when no kill can be proven.  The
    final A needs a fresh evaluation with that inventory. A control card
    may set up observed cards or a healthy, measured normal-army follow-up;
    neither is classified as a guaranteed kill or an egg-loss receipt.
    """
    context = _card_damage_context(mem, cur)
    estimate = reference.card_damage_estimate(card, **context)
    side = cur.get('side')
    triggers = enemy_egg_triggers(cur.get('enemy'), player_castle_defense=(
        True if side == 'defense' else False if side == 'attack' else None))
    summoned = bool(cur.get('egg_battle') or mem.get('egg_battle')
                    or cur.get('card_summon_observed'))
    boss = cur.get('enemy') in reference.BOSS_GENERALS
    threat = True if boss else _egg_threat(triggers)
    drop = _egg_drop_evidence(cur, card) if not summoned and not boss else None
    reach = (_enemy_egg_reach(mem, cur, context, estimate)
             if not summoned and threat is not False else None)
    result = {'allowed': False, 'needs_live_list': False, 'role': 'nonlethal_egg_risk',
              'estimate': estimate, 'enemy_egg_threat': threat,
              'egg_risk_flags': asdict(triggers), 'egg_drop': drop,
              'egg_reach': reach, 'listed_followups': []}
    finished = any(type(cur.get(key)) is int and cur[key] <= 0 for key in ('enemy_hp', 'ally_hp'))
    # Owner 2026-11-06: バルムンクはボス専用。チャート札にも使用直前の制限を適用。
    measured_boss = bool(boss or cur.get('enemy') in chart.BOSSES.values()
                         or cur.get('entry_evidence') == 'measured_boss_entry')
    if card in reference.MONSTER_ONLY_EGGLESS_CARDS:
        if _monster_only_eggless_card_allowed(mem, cur, card):
            result.update(allowed=True, role='eggless_monster_target')
        else:
            result['role'] = 'eggless_monster_target_required'
    elif card in reference.BOSS_ONLY_CARDS and not measured_boss:
        result['role'] = 'boss_only_balmung'
    elif estimate.get('effect_kind') == 'retreat':
        result['role'] = 'retreat_effect_excluded'
    elif (not finished and measured_boss and card in {'フットバース', 'ノリウツール', 'クースカン'}
            and estimate['target_kind'] in {'boss_general', 'boss_monster', 'egg_monster'}):
        # Control and defense-halving boss cards have value beyond the plain
        # lethal/whittle damage gates. バグストーム keeps its stricter
        # ownership/target branch above; direct-damage cards still use the
        # measured damage rules below.
        result.update(allowed=True, role='boss_carry_priority')
    elif (not finished and measured_boss and card == 'ファバード'
            and estimate['target_kind'] in {'boss_general', 'boss_monster'}
            and type(estimate.get('raw_damage_min')) is int and estimate['raw_damage_min'] > 0):
        # ファバードは自軍半減の犠牲札だが、ownerのボス携行優先順では4位の
        # 100ダメージ札。携行だけして自傷ゲートへ一律拒否される矛盾を防ぐ。
        result.update(allowed=True, role='boss_carry_priority')
    elif (card in EGG_CAPTURE_CARDS and not finished
            and (capture := _egg_capture_conditions(mem, cur, card=card)) is not None):
        # 卵なし×敵卵ありの奪取: 最大HPで静的に一撃と分かるので、現在HPが
        # 未読の一覧でも拒否せず (卵落札への差し替えをさせない) 選択する。
        result.update(allowed=True, role='egg_capture_lethal', egg_capture=capture)
    elif (not finished and cur.get('card_context_unclassified') and not summoned
            and not cur.get('card_combatants_changed') and drop and drop.get('drops')):
        # 卵落 depends on the generals' max HP, not on this panel. g1097 07:11:
        # ミックミー would have dropped the egg and was refused as unclassified.
        result.update(allowed=True, role='egg_drop_candidate_not_a_kill')
    elif (card in EGG_LETHAL_CARDS and not finished and not summoned
            and not cur.get('card_combatants_changed')
            and cur.get('card_hp_unread')
            and (denial := _egg_denial_lethal_conditions(mem, cur, card=card)) is not None):
        # 自軍卵あり×敵卵ありの開幕一撃封じ: 最大HPで静的に一撃と分かるので、
        # HP未読の一覧でも拒否せず選択する (卵落札は上の分岐で先に許可される)。
        result.update(allowed=True, role='single_card_lethal', egg_denial_lethal=denial)
    elif (cur.get('card_context_unclassified') or finished
            or (summoned and cur.get('card_summon_observed') is not True
                and cur.get('enemy_summon_observed') is not True)):
        # docich#5998/#5987: egg_battle の live フラグは召喚戦メニュー中だけ
        # 立ち、通常パネルへ戻っても menu-only フレームでは掃除されない。
        # 敵召喚獣の実パネルを一度でも観測済み (enemy_summon_observed) なら
        # 召喚戦は解決済みで、敵将軍との通常戦闘へ戻っている。ダメージ推定を
        # 未分類として切り札を拒否し続けると、卵を使った末に札を残して
        # 敗北する。未観測の召喚直後だけは従来どおり拒否する。
        result['role'] = 'damage_or_egg_risk_unclassified'
    elif summoned:
        result.update(allowed=True, role='summon_already_observed')
    elif estimate['lethal'] is True:
        result.update(allowed=True, role='single_card_lethal')
    elif card == 'エンジェリン':
        result.update(allowed=True, role='healing_not_a_kill')
    elif drop and drop.get('drops') and triggers.has_egg is not False:
        # 思考0は敵が自発的に卵を使わないだけで、こちらの卵落としを
        # 不能にしない。落下条件が成立する札は通常ダメージ判断より先に
        # 卵落候補として扱う。卵なしが確定している敵は対象にしない。
        result.update(allowed=True, role='egg_drop_candidate_not_a_kill')
    elif threat is False:
        result.update(allowed=True, role='no_autonomous_egg_trigger')
    elif reach and reach['unreachable']:
        result.update(allowed=True, role='enemy_egg_triggers_unreachable')
    elif _card_wears_down_enemy(estimate) or _boss_card_wears_down_enemy(estimate, cur):
        # Owner 2026-11-02: a card need not finish the enemy in one hit. Holding
        # it does not stop the enemy's egg either; the melee reaches the same
        # triggers. g1097 07:05: ミックミー was refused four times with ヴィーナス
        # at 41 (7 left at most), and ココット fell with the card in hand.
        result.update(allowed=True, role='damage_not_a_kill')
    elif listed_cards is None:
        result.update(needs_live_list=True, role='inspect_live_inventory_before_selection')
    elif card in CARD_CONTROL_SETUP:
        # A half/control setup is a conditional chain, not a proven kill.
        # Follow-up cards must be on this screen.  Their actual final damage
        # will be recomputed from the next observed HP/counts, never from the
        # number of クースカン selections or from inferred soldier HP loss.
        followups = []
        for other in dict.fromkeys(listed_cards):
            if (other == card or other not in ALL_CARD_NAMES
                    or other in CARD_CONTROL_SETUP
                    or (other in reference.BOSS_ONLY_CARDS and not measured_boss)):
                continue
            predicted = reference.card_damage_estimate(other, **context)
            raw = predicted.get('raw_damage_min')
            if (type(raw) is int and raw > 0
                    and predicted['effect_kind'] not in ('heal', 'retreat', 'half_both_hp')
                    and (not predicted['self_harm'] or other in (cur.get('planned_cards') or []))):
                followups.append(other)
        if followups:
            result.update(allowed=True, role='observed_control_chain_not_a_kill',
                          listed_followups=followups)
            # g749: carrying a weak Footbath must not erase a healthy
            # post-control melee option. The next complete panel still has
            # to prove HP progress and current army/combat advantage; this
            # projection is neither a card-use receipt nor permission now.
            melee = _card_melee_projection(cur, card, context, estimate)
            if melee:
                result['melee_followup'] = melee
        else:
            melee = _card_melee_projection(cur, card, context, estimate)
            if melee:
                result.update(allowed=True, role='control_then_melee_not_a_kill', melee_followup=melee)
            elif card == 'クースカン' and _card_halving_leads(cur, estimate):
                result.update(allowed=True, role='halving_not_a_kill')
            elif _egg_race_pressure(mem, cur) and _egg_race_card_advances(estimate):
                # Owner 2026-11-25: 卵なし・敵卵ありでは、ピンチでなくても
                # 切り札で押し切り、卵を使わせる前に倒す。追撃の保証が無い
                # 制御札も、確実に敵将軍を半減できるなら選択する。
                result.update(allowed=True, role='egg_race_not_a_kill')
            elif _score_pressure(mem, cur) and _egg_race_card_advances(estimate):
                # Owner 2026-11-25: 戦闘力×残HP×残兵士の総合スコアで劣勢なら、
                # ピンチを待たず切り札で押し切る（制御札も同じ根拠で選択）。
                result.update(allowed=True, role='score_pressure_not_a_kill')
            else:
                result['role'] = 'control_has_no_observed_followup'
    elif _egg_race_pressure(mem, cur) and _egg_race_card_advances(estimate):
        # Owner 2026-11-25: 卵なし・敵卵ありでは、致死・卵落・兵士消耗の
        # 従来根拠に当たらない札でも、確実に敵将軍へ効いて戦闘を前へ進める
        # 効果なら選択する（回復・退却・自傷は除外）。
        result.update(allowed=True, role='egg_race_not_a_kill')
    elif _score_pressure(mem, cur) and _egg_race_card_advances(estimate):
        # Owner 2026-11-25: 総合スコアで劣勢なら、従来根拠に当たらない札でも
        # 確実に敵将軍へ効く効果なら選択する（回復・退却・自傷は除外）。
        result.update(allowed=True, role='score_pressure_not_a_kill')
    elif estimate['lethal'] is None:
        result['role'] = 'damage_or_egg_risk_unclassified'
    cur['card_assessment'] = {
        'card': card, 'enemy_hp': context['enemy_hp'],
        'ally_soldiers': context['ally_soldiers'], 'enemy_soldiers': context['enemy_soldiers'],
        'target_kind': estimate['target_kind'], 'raw_damage_min': estimate['raw_damage_min'],
        'enemy_soldier_hp_upper': estimate['enemy_soldier_hp_upper'],
        'damage_lower_bound': estimate['damage_lower_bound'],
        'remaining_hp_upper': estimate['remaining_hp_upper'], 'lethal': estimate['lethal'],
        'egg_drop_fit': drop.get('drops') if drop else None,
        'allowed': result['allowed'], 'reason': result['role'],
        **({'melee_followup': result['melee_followup']} if result.get('melee_followup') else {})}
    mem['last_card_assessment'] = {**cur['card_assessment'], 'tick': mem.get('tick')}
    gate_entry = {'card': card, 'allowed': result['allowed'], 'role': result['role'],
                  'source': 'evaluation', 'ally_hp': cur.get('ally_hp'),
                  'enemy_hp': cur.get('enemy_hp'), 'tick': mem.get('tick')}
    _remember_card_gate(cur, card, gate_entry)
    event = _note_card_flow_event(mem, cur, 'gate_evaluation', card=card,
                                  allowed=result['allowed'], role=result['role'],
                                  needs_live_list=result.get('needs_live_list'),
                                  lethal=estimate.get('lethal'),
                                  target_kind=estimate.get('target_kind'),
                                  ally_hp=cur.get('ally_hp'), enemy_hp=cur.get('enemy_hp'))
    if event and type(event.get('seq')) is int:
        gates = cur.get('card_gate_history')
        if isinstance(gates, dict) and isinstance(gates.get(card), dict):
            gates[card]['seq'] = event['seq']
    return result


# owner 2026-11-28: ダメージ判定による札の拒否を廃止する。判定（role/estimate）は
# 札を選ぶ順序の材料として残すが、拒否して一覧を閉じることはしない。
# 主人公の退却も残り札の使用を優先するため、札を持ったまま負ける方が悪い。
# 一撃で倒せる保証がないことを理由にした拒否は廃止する。
# 非致死リスク・追撃未観測・ダメージ/卵リスク未分類の3種は、HPや戦況に
# 関わらず撤回する。ボス専用札の持ち越し誤用、卵なしモンスター専用札の対象制約、
# 実一覧未確認、退却効果札、戦闘終了済みなど、札種/対象/状態の整合性を守る拒否は残す。
CARD_REFUSAL_RETIRED_ROLES = frozenset({
    'nonlethal_egg_risk',
    'control_has_no_observed_followup',
    'damage_or_egg_risk_unclassified',
})


def _card_refusal_retired(role=None, cur=None):
    if role not in CARD_REFUSAL_RETIRED_ROLES:
        return False
    if isinstance(cur, dict) and any(
            type(cur.get(key)) is int and cur[key] <= 0
            for key in ('enemy_hp', 'ally_hp')):
        return False
    return True


def _card_gate_refused(mem, cur, card, gate, *, listed_cards):
    """Remember a refusal without consuming the card or looping B unchanged."""
    signature = _card_damage_key(mem, cur)
    refused = cur.setdefault('card_damage_refusals', {})
    if refused.get(card) != signature:
        _record(mem, 'battle_card_damage_rejected', **_battle_labels(cur), card=card,
                expected_metric='敵兵士の吸収後も単発で倒せるか、独立した卵封じ・回復・連携根拠',
                observed_metric={**gate, 'listed_cards': list(listed_cards)},
                resulting_event='card_not_selected',
                reason='単発で倒し切れる保証がなく、次の接触・壁判定で敵に召喚される危険があるため実一覧の代替手段を確認')
    refused[card] = signature
    _note_card_flow_event(mem, cur, 'gate_refused', card=card,
                          allowed=gate.get('allowed'), role=gate.get('role'),
                          listed_cards=listed_cards,
                          ally_hp=cur.get('ally_hp'), enemy_hp=cur.get('enemy_hp'))
    # #2896: suppress rescue-needed latch in favourable battles (branch-local).
    if not _full_hp_melee_advantage(cur):
        cur['card_damage_rescue_needed'] = True
    flow = cur.get('card_flow') or {}
    tid = flow.get('tactic_id')
    if flow.get('card') == card and tid in cur.get('tactics_done', []):
        cur['tactics_done'].remove(tid)  # may reconsider after actual HP/counts change


def _card_gate_alternatives(mem, cur, names, *, omit=None):
    allowed = []
    for candidate in SURVIVAL_CARDS:
        if (candidate in names and candidate != omit
                and candidate not in (cur.get('cards_selected') or [])):
            gate = _card_damage_gate(mem, cur, candidate, listed_cards=names)
            if gate['allowed'] or _card_refusal_retired(gate.get('role'), cur):
                allowed.append(candidate)
    return allowed


def _card_healing_needed(mem, cur):
    """Whether spending エンジェリン now has measured healing value.

    An unread or dead HP reading is fail-closed: the heal is conserved rather
    than spent on speculation.  Otherwise the card is reserved for critical
    HP, at most half of the measured maximum, or a wounded general whose own
    egg has already been spent/lost.
    """
    hp = cur.get('ally_hp')
    if type(hp) is not int or hp <= 0:
        return False
    if hp <= GENERAL_CRITICAL_RETREAT_HP:
        return True
    maximum = general_max_hp('しゅじんこう' if cur.get('ally') == NAME else cur.get('ally'))
    full = max((value for value in (maximum, cur.get('ref_ally_hp'), cur.get('start_ally_hp'))
                if type(value) is int and value > 0), default=None)
    if type(full) is int and full > 0 and hp * 2 <= full:
        return True
    egg_spent = (_own_egg_empty(mem, cur)
                 or bool(cur.get('ally_egg_lost'))
                 or bool(cur.get('own_egg_zero_observed')))
    return bool(egg_spent and type(full) is int and full > 0 and hp < full)


def _card_gate_choice(mem, cur, candidates, names):
    """Healing when needed, proven lethal, drop candidate, then control setup."""
    if not candidates:
        return None
    gates = {card: _card_damage_gate(mem, cur, card, listed_cards=names) for card in candidates}
    measured_boss = bool(cur.get('enemy') in reference.BOSS_GENERALS
                         or cur.get('enemy') in chart.BOSSES.values()
                         or cur.get('entry_evidence') == 'measured_boss_entry')
    healing_needed = _card_healing_needed(mem, cur)
    capture_choice = next(
        (cap for cap in EGG_CAPTURE_CARDS
         if cap in candidates and gates[cap]['role'] == 'egg_capture_lethal'),
        None)
    if capture_choice is not None:
        choice = capture_choice     # 敵を倒せば戦闘が終わるので回復より先
    elif 'エンジェリン' in candidates and healing_needed:
        choice = 'エンジェリン'
    elif measured_boss:
        # Boss candidates arrive in carry/priority order.  In particular
        # キャトルミュー must not jump ahead of the nine higher cards, and
        # an unneeded エンジェリン is held instead of being spent full.
        choice = next((card for card in candidates if card != 'エンジェリン'), None)
    else:
        choice = None
        for role in ('single_card_lethal', 'egg_drop_candidate_not_a_kill', 'damage_not_a_kill',
                     'observed_control_chain_not_a_kill', 'control_then_melee_not_a_kill',
                     'halving_not_a_kill'):
            choices = [card for card in candidates if gates[card]['role'] == role]
            if choices:
                choice = _rescue_card(mem, choices, cur)
                # Stronger finishers need not be conserved for a later fight.
                break
        if choice is None:
            choice = _rescue_card(mem, candidates, cur)
    if choice is not None:
        _card_damage_gate(mem, cur, choice, listed_cards=names)  # last assessment is the choice
    return choice


def _card_damage_probe_exhausted(cur):
    """Use the fight's existing count/HP budget, never a per-refusal reset."""
    holds = max(int(cur.get('melee_holds') or 0), int(cur.get('card_damage_probe_ticks') or 0))
    holds += int(cur.get('card_damage_rechecks') or 0)
    hp, start = cur.get('ally_hp'), cur.get('start_ally_hp')
    if type(hp) is not int or type(start) is not int or hp <= 0 or start <= 0:
        return True
    return (bool(cur.get('melee_forced')) or holds >= MELEE_HOLD_LIMIT
            or start - hp >= max(MELEE_HP_HOLD_FLOOR, start // MELEE_HP_HOLD_DIVISOR))


def _card_damage_recheck_resources(mem, cur):
    """Changed readings can recheck withheld cards within the fight's budget.

    Readable/unread soldier counts may oscillate without any game progress.
    Charge each inventory recheck to the same budget as a short melee probe,
    and grant the chart loop permission only for this accepted observation.
    """
    blocked = cur.get('card_damage_list_blocked')
    if cur.get('cards_empty_observed') or not blocked or not cur.get('card_damage_rescue_needed'):
        return
    signature = _card_damage_key(mem, cur)
    if blocked.get('key') == signature:
        return
    exhausted = _card_damage_probe_exhausted(cur)
    if exhausted:
        # The count/HP budget stops further probing.  At that boundary a
        # newly observed target or zero soldier count may already make a real
        # card selectable; permit one final inventory check, not another probe
        # budget and not an A from the old list.
        if cur.get('card_damage_final_recheck'):
            return
        names = blocked.get('cards') or []
        selectable = False
        for card in names:
            gate = _card_damage_gate(mem, cur, card, listed_cards=names)
            finishing = (gate['allowed'] and (
                gate['role'] in ('single_card_lethal', 'egg_capture_lethal',
                                 'control_then_melee_not_a_kill')
                or (gate['role'] == 'healing_not_a_kill' and _card_healing_needed(mem, cur))))
            if finishing or _card_refusal_retired(gate.get('role'), cur):
                selectable = True
                break
        if not selectable:
            return
        cur['card_damage_final_recheck'] = True
    else:
        cur['card_damage_rechecks'] = int(cur.get('card_damage_rechecks') or 0) + 1
    blocked['key'] = signature
    cur['card_damage_recheck_key'] = signature
    rescue = cur.get('survival')
    if rescue:
        rescue.update(cards_exhausted=False, exhausted=False, cards_checked=0,
                      pending_opens=0, menu_ticks=0)
        rescue.pop('conserving_melee', None)  # a changed panel permits this bounded real-card recheck
    _record(mem, 'battle_card_damage_recheck', **_battle_labels(cur),
            observed_metric={'enemy_hp': cur.get('enemy_hp'), 'ally_hp': cur.get('ally_hp'),
                             'ally_soldiers': cur.get('ally_soldiers'),
                             'enemy_soldiers': cur.get('enemy_soldiers'),
                             'probe_ticks': cur.get('card_damage_probe_ticks', 0),
                             'inventory_rechecks': cur.get('card_damage_rechecks', 0),
                             'final_inventory_check': exhausted},
            reason='HP・兵数の読取変化から保留した実在札を再確認。可読性の変化も戦闘通算の保持予算へ計上')


CARD_OPEN_ATTEMPTS = 2        # initial chart opening plus one bounded retry
CARD_MENU_OPEN_RETRIES = 2    # spaced B retries while the command menu has not opened yet
# Battle frames to wait after each open B before the next one.  The measured
# B-to-menu latency is up to ~5 s (#6213), and B toggles the menu: a retry
# fired while the first open is still drawing cancels the opening menu
# (g1502 2026-12-05 01:42: the opening card flow pressed B twice in the first
# two seconds, the menu never appeared, and the lethal battle's rescue window
# was spent waiting for a confirmation that could never come).
CARD_MENU_OPEN_DRAW_WAITS = 8
# Same measured p90 opening window as the critical command-open retry.  A
# losing egg race cannot wait for the full latency bound: the first swallowed
# B otherwise gets its retry only after the lethal blow (#6806).  Use it once,
# then return to the full spacing above because B toggles the menu.
CARD_MENU_OPEN_CRITICAL_RETRY_SECONDS = 3.0
# Same spent-general floor as attack planning.  At this HP a losing general
# can die while the successfully opened menu is still being navigated; below it
# the first swallowed open cannot wait for the full draw window.  Higher-HP
# pressure battles keep conservative spacing because early B can cancel a menu
# that is merely slow to draw.
CARD_MENU_OPEN_CRITICAL_HP = 20
CARD_LIST_OPEN_WAITS = 4      # battle panels tolerated while the card list draws (#4645)
CARD_LIST_CURSOR_LIMIT = 10  # same finite list budget as survival selections
CARD_ANNOUNCE_LIMIT = 6      # shared by chart and survival confirmation waits
MELEE_HOLD_LIMIT = 8          # egg-safe holds in one fight before melee proceeds
CARD_MELEE_OBSERVE_LIMIT = (CARD_ANNOUNCE_LIMIT + CARD_LIST_CURSOR_LIMIT
                            + 2 * CARD_MENU_OPEN_RETRIES + MELEE_HOLD_LIMIT)
# g692: animation/menus took 26 observations before a fresh advantageous
# panel. Keep their bounded read budget separate from the eight power bursts.
# A hold that bleeds the general past this share of the fight's opening HP
# stops before the count bound (g530 09:52 defense: 90 -> 81 by the 7th hold,
# the count alone let it reach 73, and the forced push that followed fought
# the summoned モーグリ at 73 and died with it at 4 HP; entering with the 8 HP
# the budget saves wins that trade, by a thin margin). The floor keeps a
# small opening HP from tripping on the first scratch.
MELEE_HP_HOLD_DIVISOR = 10
MELEE_HP_HOLD_FLOOR = 3


def _card_menu_open_retry_counters(flow, *, increment=False):
    """Shared counter arithmetic for card-menu open retries."""
    waited = int(flow.get('battle_frames_without_receipt') or 0)
    if increment:
        waited += 1
        flow['battle_frames_without_receipt'] = waited
    since_b = waited - int(flow.get('menu_open_last_b_frame') or 0)
    retries = int(flow.get('menu_open_retries') or 0)
    return waited, since_b, retries


def _card_menu_open_transition_active(flow):
    """Whether the spaced open transition still owns a draw frame."""
    if not isinstance(flow, dict) or flow.get('read_kit'):
        return False
    _waited, since_b, retries = _card_menu_open_retry_counters(flow)
    if retries < CARD_MENU_OPEN_RETRIES:
        return True
    return since_b < CARD_MENU_OPEN_DRAW_WAITS


def _read_kit_menu_open_transition_active(flow):
    """Whether a read-only defense-kit menu open still owns a draw frame."""
    if not isinstance(flow, dict) or not flow.get('read_kit'):
        return False
    _waited, since_b, retries = _card_menu_open_retry_counters(flow)
    if retries < CARD_MENU_OPEN_RETRIES:
        return True
    return since_b < CARD_MENU_OPEN_DRAW_WAITS


def _read_kit_menu_open_retry_step(flow):
    """Advance the read-only defense-kit menu open clock.

    Unlike a real card flow there is no consumption receipt and no critical
    timed shortcut.  The conservative frame-spaced retry still has to count
    unknown/text transition frames; otherwise a battle that darkens while the
    menu is drawing leaves ``card_flow:menu`` pending until the hero dies.
    """
    waited, since_b, retries = _card_menu_open_retry_counters(flow, increment=True)
    if since_b < CARD_MENU_OPEN_DRAW_WAITS:
        return 'wait'
    if retries >= CARD_MENU_OPEN_RETRIES:
        return 'exhausted'
    flow['menu_open_last_b_frame'] = waited
    flow['menu_open_retries'] = retries + 1
    flow['menu_open_issued_at'] = time.monotonic()
    return 'retry'


def _card_menu_open_retry_due(_mem, cur, flow):
    """Whether an unopened card-command menu may retry B now.

    The ordinary guard stays frame-based because the menu's draw latency was
    measured in bot observations.  The critical shortcut is time-based: in the
    fast lethal battles it protects, waiting eight processed frames already
    consumes the whole rescue window.  It is limited to one retry per opening
    flow and to a losing low-HP/burst-danger fight, so higher-HP egg races do
    not cancel a menu that is still drawing.
    """
    if not isinstance(flow, dict) or flow.get('read_kit'):
        return None, None
    waited, since_b, _retries = _card_menu_open_retry_counters(flow)
    issued_at = flow.get('menu_open_issued_at')
    elapsed = (max(0.0, time.monotonic() - float(issued_at))
               if type(issued_at) in (int, float) else None)
    if since_b >= CARD_MENU_OPEN_DRAW_WAITS:
        return 'confirm_wait_expired', elapsed
    if flow.get('menu_open_retries') or flow.get('critical_open_retry_used'):
        return None, elapsed
    hp, enemy_hp = cur.get('ally_hp'), cur.get('enemy_hp')
    losing = (type(hp) is int and type(enemy_hp) is int
              and 0 < hp < enemy_hp)
    critical = bool(losing and (hp <= CARD_MENU_OPEN_CRITICAL_HP
                                or _ally_burst_danger(cur, hp)))
    if (critical and elapsed is not None
            and elapsed >= CARD_MENU_OPEN_CRITICAL_RETRY_SECONDS):
        return 'critical_open_unconfirmed', elapsed
    return None, elapsed


def _card_menu_open_retry_step(mem, cur, flow, *, transition_screen=None):
    """Advance one card-menu open frame and report the retry state."""
    waited, _since_b, retries = _card_menu_open_retry_counters(flow, increment=True)
    evidence, open_elapsed = _card_menu_open_retry_due(mem, cur, flow)
    if evidence is None:
        return 'wait'
    if retries >= CARD_MENU_OPEN_RETRIES:
        return 'exhausted'
    flow['menu_open_last_b_frame'] = waited
    flow['menu_open_retries'] = retries + 1
    flow['menu_open_issued_at'] = time.monotonic()
    if evidence == 'critical_open_unconfirmed':
        flow['critical_open_retry_used'] = True
    metric = {'retry': retries + 1,
              'battle_frames_without_receipt': waited,
              'evidence': evidence}
    if transition_screen is not None:
        metric['transition_screen'] = transition_screen
    if open_elapsed is not None:
        metric['open_elapsed_s'] = round(open_elapsed, 3)
    _record(mem, 'battle_card_menu_open_retry', **_battle_labels(cur),
            card=flow.get('card'),
            observed_metric=metric,
            resulting_event='menu_open_retry_not_yet_confirmed',
            reason=('開放Bの確認が致死圏の早期窓まで取れないため、1回だけ再送する'
                    if evidence == 'critical_open_unconfirmed' else
                    '開放Bの確認が描画待ちを超えても取れないため、開き途中の取消しを避けて間隔を置いて再送する'))
    return 'retry'


def _charted_melee(mem, cur) -> bool:
    """The chart needs this fight's melee to progress toward a card.

    Holding input under the clash egg risk never reaches ``after_clash`` or
    the HP gate of a ``when_hp_at_most`` card (g454 08:19: the queen battle
    held, どうし fell to 43 and the rescue used its own egg -> ヒュドラ; g456
    14:13: どうし 90 vs ガルバンゾー 30 held until the フットバース gate at
    enemy HP 24 was unreachable, and the hero died).
    """
    if cur.get('card_damage_rescue_needed'):
        return False  # a rejected finishing plan cannot justify unbounded chart pushing
    return any((t.get('after_clash') or t.get('when_hp_at_most') is not None)
               and t.get('enemy') in (None, cur.get('enemy'))
               and t.get('step') in (None, cur.get('step'))
               for t in _tactics(mem, cur.get('step')))


def _melee_balance(cur: dict) -> dict:
    """Comparable general/army estimate, not the game's damage formula.

    The fixed named-general combat stat affects attack, while the native
    panel supplies current HP and (only when proven current) soldier counts.
    Weight each side's existing HP pool by its own combat stat. Missing
    stats never borrow the other side's value or an optimistic default.
    Summoned-monster HP/attack and castle/terrain speed are not estimated.
    """
    combat = {}
    for side in ('ally', 'enemy'):
        name = cur.get(side)
        name = 'しゅじんこう' if side == 'ally' and name == NAME else name
        row = reference.general_strength(name) if isinstance(name, str) else None
        value = row[1] if isinstance(row, (tuple, list)) and len(row) >= 2 else None
        combat[side] = value if type(value) is int and 1 <= value <= 15 else None
    measured = (cur.get('card_soldiers_current') is True
                and not cur.get('card_hp_unread')
                and not cur.get('card_context_unclassified')
                and all(type(cur.get(side + '_soldiers')) is int
                        and 0 <= cur[side + '_soldiers'] <= 6 for side in ('ally', 'enemy')))
    out = {'assessment_method': 'hp_pool_times_combat_heuristic',
           'assessment_scope': 'general_matchup', 'soldiers_current': measured}
    for side in ('ally', 'enemy'):
        hp = cur.get(side + '_hp')
        force = (hp + (10 * cur[side + '_soldiers'] if measured else 0)
                 if type(hp) is int and hp > 0 else None)
        out[side + '_combat'] = combat[side]
        out[side + '_force'] = force
        out[side + '_melee_score'] = (force * combat[side]
                                     if force is not None and combat[side] is not None else None)
    return out


def _combat_behind(cur):
    if (cur.get('egg_battle') or cur.get('card_summon_observed')
            or cur.get('enemy') in chart.BOSSES.values()):
        return False  # a general's attack is not a summoned monster's attack
    balance = _melee_balance(cur)
    ours, theirs = balance['ally_melee_score'], balance['enemy_melee_score']
    return (ours is not None and theirs is not None
            and ours * 10 <= theirs * BEHIND_EGG_RATIO_TENTHS)


def _unreadable_power_mash_ready(mem, cur):
    """Active human melee whose correct unknown-frame input is the A burst.

    A battle panel often becomes unreadable exactly while the generals clash.
    Never invent that permission for an in-flight card/rescue/retreat menu:
    those owners still need their bounded B/A sequences.  Once the melee was
    already pushed, forced by its hold budget, or the rescue menu was exhausted,
    the battle has no safer action left and an unreadable frame must not revert
    to minutes of passive waiting.
    """
    if not isinstance(mem, dict) or not isinstance(cur, dict):
        return False
    if mem.get('egg_battle') or cur.get('egg_battle') or cur.get('card_summon_observed'):
        return False
    ally_hp, enemy_hp = cur.get('ally_hp'), cur.get('enemy_hp')
    # docich#6220: a battle that opened on the unread-zero (#5983) and never
    # measured a positive ally HP keeps ally_hp unset; the opening itself
    # proves the general was alive, so the live-melee mash stays available.
    ally_alive = (type(ally_hp) is int and ally_hp > 0) or (
        ally_hp is None and cur.get('ally_hp_unread') is True
        and cur.get('ally_hp_positive_seen') is not True)
    if not (ally_alive and type(enemy_hp) is int and enemy_hp > 0):
        return False
    if cur.get('card_flow') or cur.get('command_open_pending'):
        return False
    rescue = cur.get('survival') if isinstance(cur.get('survival'), dict) else {}
    retreat = cur.get('hero_retreat') if isinstance(cur.get('hero_retreat'), dict) else {}
    preempt = cur.get('okunote_egg_preempt') if isinstance(cur.get('okunote_egg_preempt'), dict) else {}
    if rescue.get('pending_opens', 0) > 0 or rescue.get('menu_ticks', 0) > 0:
        return False
    if (retreat.get('opens', 0) > 0 and not retreat.get('exhausted')
            and not retreat.get('unavailable')):
        return False
    if ((preempt.get('stage') in {'opening', 'menu', 'selected'} and not preempt.get('exhausted'))
            or preempt.get('close_pending')):
        return False
    return bool(cur.get('event_duel') or cur.get('power_mash') or cur.get('melee_forced')
                or rescue.get('exhausted') or cur.get('card_unreadable_released'))


def _summon_pair_behind(cur: dict):
    """Complete summon HP pair when general HPs cannot ground a comparison."""
    if not (cur.get('egg_battle') or cur.get('card_summon_observed')):
        return None
    ally_hp, enemy_hp = cur.get('ally_hp'), cur.get('enemy_hp')
    ally_unread = type(ally_hp) is not int or ally_hp <= 0
    enemy_unread = type(enemy_hp) is not int or enemy_hp <= 0
    if not (ally_unread or enemy_unread):
        return None
    summon_ally = cur.get('summon_ally_hp')
    summon_enemy = cur.get('summon_enemy_hp')
    if type(summon_ally) is not int or type(summon_enemy) is not int:
        return None
    if not (0 < summon_ally <= 9999 and 0 < summon_enemy <= 9999):
        return None
    return summon_ally < summon_enemy


def _behind(cur: dict) -> bool:
    if not (cur.get('egg_battle') or cur.get('card_summon_observed')):
        balance = _melee_balance(cur)
        ours, theirs = balance['ally_melee_score'], balance['enemy_melee_score']
        if ours is not None and theirs is not None:
            return ours < theirs
        if (isinstance(cur.get('ally'), str) and isinstance(cur.get('enemy'), str)
                and all(type(cur.get(k)) is int and cur[k] > 0 for k in ('ally_hp', 'enemy_hp'))):
            return True  # unknown attack cannot license ordinary melee conservation
    # Monster-menu comparisons intentionally supply HP alone, not generals.
    enemy_hp, ally_hp = cur.get('enemy_hp'), cur.get('ally_hp')
    if type(enemy_hp) is not int or type(ally_hp) is not int or ally_hp <= 0 or enemy_hp <= 0:
        summon = _summon_pair_behind(cur)
        return False if summon is None else summon
    return ally_hp < enemy_hp


# Only non-sacrificial cards are eligible for automatic survival use. Rank
# healing first, then boss-only バルムンク (gated to measured bosses by
# _card_damage_gate, #4855), then control/damage; this is not a guaranteed
# damage model. Effects: https://gcgx.games/hanjuku/kirihuda.html
SURVIVAL_CARDS = ('エンジェリン', 'バルムンク', 'キャトルミュー', 'ミックミー',
                  'マグネガキン', 'クースカン',
                  'グリンボー', 'ゼンマイン', 'ブラッキー', 'ファイアーボイス',
                  'ファバード', 'ハリケーン', 'ビッグウェイブ', 'ブンシーン',
                  'ピッグローラー', 'イッテツーン',
                  'カンケリン', 'フットバース', 'ダイチスイム', 'ノリウツール')
# 実在庫の札が順位表に無くても ValueError にしない (全32札を表に持つようになったため)。
SURVIVAL_RANK = {card: index for index, card in enumerate(SURVIVAL_CARDS)}


def _egg_max_hp(cur):
    """(enemy max HP, ally max HP, exclusion reason) for this battle (#2364).

    The fixed char.csv HP is the max HP; the battle panel's current HP is not
    used. The hero uses the remembered full-strength ``ref_ally_hp`` when it
    exists. A boss/normal-general boundary or an unknown general returns a
    reason and no arithmetic, so the display can say 対象外/判定不能 instead of
    filling a missing max HP with the current HP or 0.
    """
    enemy = cur.get('enemy')
    if isinstance(enemy, str) and (enemy in reference.BOSS_GENERALS
                                   or enemy in chart.BOSSES.values()):
        return None, None, 'boss'
    ally_max = cur.get('ref_ally_hp')
    if type(ally_max) is not int or ally_max <= 0:
        ally_name = 'しゅじんこう' if cur.get('ally') == NAME else cur.get('ally')
        ally_max = general_max_hp(ally_name)
    enemy_max = general_max_hp(enemy)
    if type(enemy_max) is not int or enemy_max <= 0:
        return None, ally_max, 'enemy_unknown'
    if type(ally_max) is not int or ally_max <= 0:
        return enemy_max, None, 'ally_unknown'
    return enemy_max, ally_max, None


def _egg_drop_evidence(cur, card):
    """This battle's 卵落 fit for ``card``, or None when max HP is unknown.

    gcgx: a card drops the enemy egg when its 卵落 exceeds the two generals'
    *max* HP sum mod 16. A wounded battle reading is not max HP, so the
    comparison uses the fixed char.csv HP (hero: the remembered full-strength
    ``ref_ally_hp``) and fails closed to the fixed priority when the general
    is unknown.
    """
    enemy_max, ally_max, _ = _egg_max_hp(cur)
    value = reference.egg_drop_value(card)
    if value is None or any(type(n) is not int or n <= 0 for n in (enemy_max, ally_max)):
        return None
    total = enemy_max + ally_max
    return {'value': value, 'threshold': reference.egg_drop_threshold(total),
            'max_hp_sum': total, 'drops': reference.can_drop_egg(card, total)}


def _egg_threat(triggers):
    """敵がこの戦闘で卵を使える能力か。未読は None (安全と推定しない)。

    開幕の「携行ID合計 >= 48」判定は当方の携行が47以下なので起きない
    (``_cap_card_ids``)。残るのは激突・壁の判定で、思考タイプ0の敵には無い。
    """
    if triggers.has_egg is None:
        return None
    if triggers.has_egg is False:
        return False
    flags = (triggers.clash_position, triggers.wall_critical, triggers.wall_mod4)
    if any(flag is True for flag in flags):
        return True
    return None if any(flag is None for flag in flags) else False


def _carried_kit(mem, cur):
    """この戦闘で実際に携行している切り札。出撃注文が特定できない戦闘は None。"""
    order = _order_for_step(mem, cur.get('step'))
    return None if order is None else _deploy_cards(order, mem)


# #4456: a defense battle has no sortie order, so its kit is unknown until the
# real きりふだ list is read. The flow layer records that read on the battle;
# bounded and scope-bound so a stale or foreign menu never becomes a kit.
DEFENSE_MENU_READ_LIMIT = 4


def _defense_menu_kit(mem, cur):
    """Real きりふだ names read in this defense battle, or None when unknown.

    ``cur['defense_card_menu']`` is written only by the flow layer from a
    readable card list, with no selection and no consumption. Scope binding
    rejects a menu read from another battle or an older opening panel. An
    unreadable/empty list is recorded with no names and stays kit_unknown
    (fail-closed); a defense menu we could not read is never an assumed kit.
    """
    if cur.get('side') != 'defense' or cur.get('step') or cur.get('cards_empty_observed'):
        return None
    seen = cur.get('defense_card_menu')
    if not isinstance(seen, dict):
        # The existing defense survival path already reads the real きりふだ
        # list and records its names. Reuse that ground truth instead of
        # opening a second menu (#4456 DSH review: no parallel menu path).
        rescue = cur.get('survival')
        listed = rescue.get('listed_cards') if isinstance(rescue, dict) else None
        if not isinstance(listed, list) or not listed:
            return None
        seen = {'cards': listed, 'readings': 1}
    elif any(seen.get(k) != cur.get(k) for k in
             ('enemy', 'ally', 'start_enemy_hp', 'start_ally_hp')):
        return None
    readings = seen.get('readings')
    if type(readings) is not int or not 1 <= readings <= DEFENSE_MENU_READ_LIMIT:
        return None
    cards = seen.get('cards')
    if not isinstance(cards, (list, tuple)):
        return None
    names = []
    for name in cards:
        if isinstance(name, str) and name in reference.CARDS and name not in names:
            names.append(name)
    return names[:40] or None


def _confirmed_carried_kit(mem, cur):
    """出撃時に確定した携行札の未使用残り。確定できない戦闘は None。

    ``departure_binding`` は出撃確認で実際に読まれた携行札の確定記録であり、
    チャートや予定札ではない。確定使用 (``kit_spent``) は ``_deploy_cards``
    が差し引くため、返る一覧は「確定携行 − 確定使用」の差分だけを残す。
    バインドが読めない・出撃が未確定の戦闘は、実メニューで確認するため None。
    """
    from ..strategy.execution import bound_fields
    order = _order_for_step(mem, cur.get('step'))
    if order is None or bound_fields(order, mem) is None:
        return None
    return _deploy_cards(order, mem)


def _egg_inventory(mem, cur, kit):
    """Bounded display/decision rows for the observed cards (#2364).

    ``card_stock`` is the observed inventory, ``kit`` the cards this sortie
    actually carried. A card in stock but not in the kit is *not* usable in
    this battle, while an unobserved stock entry stays null instead of 0.
    Duplicate carried cards are counted, and a card already used/selected is
    not offered again. One shared row feeds both the card and the tactic.
    """
    stock = mem.get('card_stock') if isinstance(mem.get('card_stock'), dict) else {}
    # 1回の使用は選択時 (cards_selected) と結果確定時 (cards_used /
    # cards_unclassified) の両方に載るため、札ごとに多い方の件数を使う。
    selected = cur.get('cards_selected') or []
    settled = [*(cur.get('cards_used') or []), *(cur.get('cards_unclassified') or [])]
    sortie_spent = (mem.get('kit_spent') or {}).get(cur.get('step')) or []
    ordered = []
    for name in [*(kit or []), *sorted(stock, key=lambda n: (CARD_IDS.get(n, 99), str(n)))]:
        if isinstance(name, str) and name and name not in ordered:
            ordered.append(name[:24])
    rows = []
    for name in ordered[:40]:
        carried = (kit or []).count(name)
        count = stock.get(name)
        count = count if type(count) is int and 0 <= count <= 99 else None
        if carried <= 0 and count == 0:
            continue                      # known absent, not an owned card
        # _deploy_cards already removed settled sortie uses. Only this
        # battle's overlapping settled entries may be credited: a prior
        # battle's use must not cancel a new pending selection.
        credited = min(settled.count(name), sortie_spent.count(name))
        spent = max(selected.count(name), settled.count(name)) - credited
        if kit is None:
            available, unavailable = None, 'kit_unknown'
        elif carried <= 0:
            available, unavailable = 0, 'not_carried'
        elif carried > spent:
            available, unavailable = carried - spent, None
        else:
            available, unavailable = 0, 'used'
        prediction = reference.card_drop_prediction(name, None)
        rows.append({'name': name, 'id': prediction['id'],
                     'egg_drop': prediction['egg_drop'], 'drops': None,
                     'stock': count, 'carried': carried,
                     'available': available, 'usable': (available or 0) > 0,
                     'unavailable': unavailable})
    return rows


def _month_number(value):
    """Calendar month number from the bot's year-month key, else None."""
    if type(value) is int and 1 <= value <= 12:
        return value
    if isinstance(value, str):
        tail = value.rsplit('-', 1)[-1]
        if tail.isdigit():
            month = int(tail)
            if 1 <= month <= 12:
                return month
    return None


def _battle_egg_table(mem, general, side):
    """Static/dynamic egg appearance facts for one battle combatant.

    The type and remaining count are measured through egg_memory when that
    side has been observed. Enemy eggs start at three uses in the battle;
    an observed enemy summon spends one. A measured no-egg row overrides the
    static initial equipment with '－' so the overlay does not offer a stale table.
    """
    canonical = 'しゅじんこう' if general == NAME else general
    if not isinstance(canonical, str) or not canonical:
        return None
    observed_type = egg_memory.egg_type(mem, general)
    uses = egg_memory.current_uses(mem, general)
    if canonical != general:
        if observed_type is None:
            observed_type = egg_memory.egg_type(mem, canonical)
        if uses is None:
            uses = egg_memory.current_uses(mem, canonical)
    rec = egg_memory.record(mem, general) or (
        egg_memory.record(mem, canonical) if canonical != general else None)
    if isinstance(rec, dict) and rec.get('present') is False:
        observed_type = '－'
    if side == 'ally':
        # A live summon is the consumption receipt for a one-shot egg.  The
        # ledger is settled at battle_end, but the battle overlay needs the
        # same fact immediately: after the summon it must not keep projecting
        # the pre-use random table as if the egg were still unused.
        battle = mem.get('battle') if isinstance(mem.get('battle'), dict) else {}
        battle_ally = battle.get('ally')
        if (battle.get('ally_egg_summoned') is True
                and battle_ally in (general, canonical)):
            egg_for_use = observed_type
            if egg_for_use is None:
                egg_for_use = (reference.general_profile(canonical) or {}).get('egg_type')
            if reference.normalize_egg_type(egg_for_use) in ('いっぱつ', 'キング'):
                # The transformation reference makes a use-once egg broken/none
                # after the summon, not the same type with one zero-use row left.
                observed_type = '－'
                uses = None
    enemy_uses_observed = None
    if side != 'ally':
        # egg_uses/egg_memory are allied roster ledgers. Enemy use counts are
        # battle-local: three by default, decreased by observed enemy summons.
        battle = mem.get('battle') if isinstance(mem.get('battle'), dict) else {}
        measured_count = battle.get('enemy_egg_use_count')
        if type(measured_count) is int and 0 <= measured_count <= 5:
            enemy_uses_observed = measured_count
        else:
            enemy_uses_observed = int(bool(
                battle.get('enemy_transform_observed')
                or battle.get('enemy_summon_observed')
                or battle.get('enemy_monster')))
        uses = None
    return reference.egg_monster_table_for_general(
        canonical, mem.get('hanjuku_level'), _month_number(mem.get('month')),
        uses, side=side, chapter=mem.get('chapter'), egg_type=observed_type,
        enemy_uses_observed=enemy_uses_observed)


def _egg_plan(mem, cur):
    """将軍の最大HPと携行切り札の卵落を組み合わせた、この戦闘の卵ディニアル計画。

    owner 2026-10-03: 「全ての将軍と切り札のデータをちゃんと内部でデータとして
    持って、その組み合わせで卵を使わせないか、落とさせるようにたたかう」。
    gcgx: 携行札のID合計が48以上だと敵が先に卵を使い、「卵落 > 敵・味方将軍の
    最大HP合計 mod 16」で命中した札は敵の卵を落として以後の召喚を封じる。
    将軍名・最大HP・携行が判明しない項目は fail-closed で None のまま残す。

    #2364: 右ステータス表示と開幕戦術が同じ計算を参照するよう、両将軍の
    最大HP・余り・札ごとの予測・卵の状態も同じ plan に残す。チャートが指す
    札も「卵を落とせる携行札」としては除外しない (HPゲートや after_clash の
    札を開幕の卵落へ回すかは flows.battle の優先順位で決める)。
    """
    enemy = cur.get('enemy')
    side = cur.get('side')
    defense = True if side == 'defense' else False if side == 'attack' else None
    triggers = enemy_egg_triggers(enemy, player_castle_defense=defense)
    kit = _carried_kit(mem, cur)
    kit_source = 'order' if kit is not None else 'unknown'
    # #4456: a defense battle has no sortie order. Fall back to the real
    # きりふだ names read by the flow layer, but only when defense, no step,
    # and the kit is otherwise unknown. A menu we could not read stays unknown.
    if kit is None and defense is True and not cur.get('step'):
        menu_kit = _defense_menu_kit(mem, cur)
        if menu_kit is not None:
            kit, kit_source = menu_kit, 'menu_read'
    # #4456 review condition: a defense battle never claims a carried card-ID
    # total. Even a real menu read cannot prove the enemy's opening-egg gate,
    # so id_sum / deny_opening_egg stay None whatever the kit source.
    ids = None if kit is None or defense is True else [CARD_IDS.get(card) for card in kit]
    enemy_max, ally_max, excluded = _egg_max_hp(cur)
    total = (enemy_max + ally_max
             if type(enemy_max) is int and type(ally_max) is int else None)
    # 敵卵の状態: 静的な保有能力と、この戦闘で観測した使用/落下を分ける。
    # HP低下だけの落下は unconfirmed、固定台詞で読めたものだけ confirmed。
    if triggers.has_egg is False:
        egg_state = 'none'
    elif triggers.has_egg is None:
        egg_state = 'unknown'
    elif cur.get('enemy_egg_drop_confirmed') is True:
        egg_state = 'dropped_confirmed'
    elif cur.get('enemy_egg_drop_expected') is True:
        egg_state = 'dropped_unconfirmed'
    elif cur.get('egg_battle') or cur.get('card_summon_observed'):
        egg_state = 'used'
    else:
        egg_state = 'available'
    plan = {'enemy': enemy, 'ally': cur.get('ally'),
            'threat': _egg_threat(triggers), 'has_egg': triggers.has_egg,
            'egg_state': egg_state,
            'kit_known': kit is not None, 'kit_source': kit_source,
            'carried': list(kit or []),
            'id_sum': None if ids is None or any(i is None for i in ids) else sum(ids),
            'deny_opening_egg': None,
            'enemy_max_hp': enemy_max, 'ally_max_hp': ally_max,
            'max_hp_sum': total,
            'remainder': total % reference.EGG_DROP_MOD if total is not None else None,
            'threshold': reference.egg_drop_threshold(total) if total is not None else None,
            'cards': [], 'droppers': [], 'dropper': None, 'charted': [],
            'excluded': excluded,
            'egg_drop': None, 'sortie_dropper': None, 'triggers': asdict(triggers),
            'capture': None, 'capture_evidence': None,
            'opening_lethal': None, 'opening_lethal_evidence': None,
            'enemy_profile': reference.general_profile(enemy if isinstance(enemy, str) else None),
            'ally_profile': reference.general_profile(
                'しゅじんこう' if cur.get('ally') == NAME else
                (cur.get('ally') if isinstance(cur.get('ally'), str) else None)),
            'enemy_egg_table': _battle_egg_table(mem, enemy, 'enemy'),
            'ally_egg_table': _battle_egg_table(mem, cur.get('ally'), 'ally')}
    # The display validates profile identity against the live battle name.
    # Hero stats use the canonical table row, but its label and carried max
    # HP must match the value used by the battle plan.
    if cur.get('ally') == NAME and plan['ally_profile'] is not None:
        plan['ally_profile'].update(name=NAME, max_hp=ally_max)
    plan['verdict'] = ('excluded' if excluded == 'boss'
                       else 'unknown' if excluded or total is None or egg_state == 'unknown'
                       else 'no_egg' if egg_state == 'none'
                       else 'used' if egg_state == 'used'
                       else 'dropped_confirmed' if egg_state == 'dropped_confirmed'
                       else 'dropped_unconfirmed' if egg_state == 'dropped_unconfirmed'
                       # 思考0は敵の自発使用がないだけで、卵落としの対象外ではない。
                       # 携行が未確認でも実行面は fail-closed で not_droppable のままにし、
                       # 思考トリガーだけを対象外の理由にしない。
                       else 'not_droppable')
    # 出撃時の卵落計画 (#1553): 守備将軍の実測記録から出撃時に加えた卵落札。
    # 実測した敵が記録と一致する時だけ計画を残し、同じ算出 (max_hp_sum /
    # threshold) になったことを 'agreement' で残す。一致しない戦闘では計画を
    # 使わず (fail-closed)、矛盾を戦闘ごとに1回だけ記録する。
    sortie_kit = (mem.get('dropper_card_kit') or {}).get(cur.get('step'))
    if isinstance(sortie_kit, dict) and isinstance(sortie_kit.get('card'), str):
        if kit is not None and sortie_kit['card'] in kit and sortie_kit.get('defender') == enemy:
            plan['sortie_dropper'] = {'card': sortie_kit['card'], 'defender': enemy,
                                      'max_hp_sum': sortie_kit.get('max_hp_sum'),
                                      'threshold': sortie_kit.get('threshold')}
        elif kit is not None and sortie_kit.get('defender') not in (None, enemy) and not cur.get('sortie_dropper_mismatch_seen'):
            cur['sortie_dropper_mismatch_seen'] = True
            _record(mem, 'sortie_dropper_mismatch', **_battle_labels(cur), enemy=enemy,
                    expected_metric={'defender': sortie_kit.get('defender'),
                                     'card': sortie_kit['card']},
                    observed_metric={'battle_enemy': enemy},
                    reason='出撃時の卵落計画は別の守備将軍向けのため、この戦闘では計画を使わず実測した敵で算出する')
    rows = _egg_inventory(mem, cur, kit)
    if total is not None:
        for row in rows:
            prediction = reference.card_drop_prediction(row['name'], total)
            row['drops'] = prediction['drops']
    plan['cards'] = rows
    # 卵奪取 (卵なしの将軍×卵持ちの敵×携行ファバード): 卵を落とさせると拾え
    # ないので、成立中は卵落札を選ばない。携行が判明した戦闘だけここで決める
    # (kit 不明の戦闘は flows が確認済み携行の残りで判定する)。
    missing = set(cur.get('cards_missing') or ())
    held = [row['name'] for row in rows
            if row['name'] in EGG_LETHAL_CARDS and type(row['available']) is int
            and row['available'] > 0] if kit is not None else []
    capture_card = _egg_capture_card(mem, cur, carried=held)
    if capture_card is not None:
        plan['capture'] = capture_card
        plan['capture_evidence'] = _egg_capture_conditions(mem, cur, card=capture_card)
        plan['verdict'] = 'capturable'
    elif kit is not None and _kit_has_no_dropper(cur, (), total):
        # Owner 2026-12-22: 一撃で倒せる札は、自軍の卵や卵落とし札より先に使う。
        # この戦闘で卵落とし札を既に試した後だけは重ね撃ちしない。
        for card in EGG_LETHAL_CARDS:
            if card in held and card not in missing:
                evidence = _egg_denial_lethal_conditions(mem, cur, card=card)
                if evidence is not None:
                    plan['opening_lethal'] = card
                    plan['opening_lethal_evidence'] = evidence
                    break
    # 携行IDの合計が48以上だと敵が開幕で卵を使う (gcgx ai.html)。不明IDは失敗扱い。
    # 防衛では携行ID合計未知のため確定しない (#4456 レビュー条件2)。
    if kit is not None and defense is not True:
        plan['deny_opening_egg'] = plan['id_sum'] is not None and plan['id_sum'] < ENEMY_EGG_CARD_ID_SUM
    if isinstance(plan['sortie_dropper'], dict):
        # 出撃時と戦闘時で同じ対戦相手なら同じ算出になるはず (#1553)。
        plan['sortie_dropper']['agreement'] = (
            plan['sortie_dropper'].get('max_hp_sum') == plan['max_hp_sum']
            and plan['sortie_dropper'].get('threshold') == plan['threshold'])
    if total is None or kit is None:
        cur['egg_plan'] = plan
        return plan
    plan['droppers'] = [row['name'] for row in rows
                        if row['usable'] and row['drops'] is True]
    # この戦闘のチャートが指す札。除外には使わないが、選択理由として残す。
    plan['charted'] = sorted({t['card'] for t in _tactics(mem, cur.get('step'))
                              if t.get('step') in (None, cur.get('step'))
                              and t.get('enemy') in (None, enemy)})
    # Owner 2026-11-06: 卵持ちで落下条件が成立する携行札は、敵AIの
    # 自発的な卵使用リスクにかかわらず開幕に使う。
    if not (plan['has_egg'] is True and plan['droppers']
            and egg_state == 'available'):
        cur['egg_plan'] = plan
        return plan
    # Owner 2026-11-06: 成立する開幕卵落を、チャート・再攻撃・
    # 通常の温存/救済判断より優先する。
    free = list(plan['droppers'])
    # 卵落の強い札を先に、同値は将軍へのダメージが小さい札を (主力を温存)。
    preferred = None if not free else min(free, key=lambda card: (
        -reference.egg_drop_value(card),
        reference.CARDS.get(card, {}).get('general_damage') or 0,
        SURVIVAL_RANK.get(card, len(SURVIVAL_CARDS)), CARD_IDS.get(card, 99)))
    if plan['capture'] is not None:
        # droppers は表示用に残し、開幕の卵落札だけを止める。条件が外れた
        # 次の再計算では dropper が自動的に戻る。
        if preferred is not None and not cur.get('egg_capture_preempt_recorded'):
            cur['egg_capture_preempt_recorded'] = True
            _egg_drop_trace(mem, cur, 'preempted_by_capture', card=preferred, plan=plan,
                            tactic_id=f"eggdrop:{cur.get('step')}:{preferred}")
        cur['egg_plan'] = plan
        return plan
    if plan.get('opening_lethal') is not None:
        # 一撃で倒せる札が先。droppers 一覧は表示・監査用に残す。
        cur['egg_plan'] = plan
        return plan
    plan['dropper'] = preferred
    if plan['dropper'] is not None:
        plan['egg_drop'] = _egg_drop_evidence(cur, plan['dropper'])
        plan['verdict'] = 'droppable'
        if not cur.get('egg_drop_decision_recorded'):
            cur['egg_drop_decision_recorded'] = True
            cur['egg_drop_decision_tick'] = mem.get('tick')
            _egg_drop_trace(mem, cur, 'decided', card=plan['dropper'], plan=plan,
                            tactic_id=f"eggdrop:{cur.get('step')}:{plan['dropper']}")
    plan['egg_drop_free'] = bool(free)
    cur['egg_plan'] = plan
    return plan


def _egg_drop_trace(mem, cur, stage, *, card=None, tactic_id=None, plan=None, **extra):
    """One link in the opening egg-drop decision -> execution trace (#4456).

    g1270: a droppable decision and a selected card were followed by the
    enemy's egg use and an empty settled-use list. Every stage writes the same
    tactic id and the ticks it was observed at, so the order can be checked in
    the decision log without inferring execution from the decision alone.
    """
    plan = plan if isinstance(plan, dict) else (cur.get('egg_plan') or {})
    flow = cur.get('card_flow') or {}
    # Preserve the opening attempt across transient plans and card flows.
    identity = cur.get('egg_drop_trace_identity') or {}
    if stage == 'enemy_egg_used' and identity:
        card = card or identity.get('card')
        tactic_id = tactic_id or identity.get('tactic_id')
    card = card or flow.get('card') or plan.get('dropper')
    tid = tactic_id or flow.get('tactic_id')
    if tid is None and card and cur.get('egg_drop_decision_tick') is not None:
        tid = f"eggdrop:{cur.get('step')}:{card}"
    if stage in ('decided', 'selected') and card and tid:
        cur['egg_drop_trace_identity'] = {'card': card, 'tactic_id': tid}
    observed = {'tick': mem.get('tick'),
                'decision_tick': cur.get('egg_drop_decision_tick'),
                'selected_tick': cur.get('egg_drop_selected_tick'),
                'kit_source': plan.get('kit_source'), 'verdict': plan.get('verdict'),
                'max_hp_sum': plan.get('max_hp_sum'), 'remainder': plan.get('remainder'),
                'threshold': plan.get('threshold'),
                'drop_value': reference.egg_drop_value(card) if card else None,
                'cards_selected': list(cur.get('cards_selected') or []),
                'cards_unclassified': list(cur.get('cards_unclassified') or []),
                'enemy_transform_observed': bool(cur.get('enemy_transform_observed')),
                **extra}
    return _record(mem, 'battle_egg_drop_trace', **_battle_labels(cur),
                   card=card, tactic_id=tid, stage=stage,
                   expected_metric='決定→選択→実使用/未確認→敵卵使用の順序',
                   observed_metric=observed,
                   reason=f'開幕卵落の{stage}時点を記録（実行の確定ではない）')


def _defense_kit_read_window(mem, cur):
    """A defense opening egg drop blocked only by an unread kit (#4456).

    Unlike the okunote deadline this is not HP-driven: the enemy can use its
    egg at any time, so the card list is read once at the opening. Existing
    bounded defenses (okunote/summon/last resort) keep priority; this only
    fills the gap when no other rescue is due and the kit alone blocks a drop.
    """
    if cur.get('side') != 'defense' or cur.get('step'):
        return None
    if (_defender_egg_window(mem, cur) or _defender_summon_preempt(mem, cur)
            or _defender_last_resort(mem, cur)
            or any((cur.get(k) or {}).get('exhausted') for k in
                   ('okunote_egg_preempt', 'okunote_summon_preempt', 'defense_egg_kit_read'))):
        return None
    # A rescue/conservation episode is already in charge of the card menu (and
    # records its names). Do not start a second menu episode behind it.
    rescue = cur.get('survival') or {}
    if (rescue.get('opens') or rescue.get('pending_opens') or rescue.get('listed_cards')
            or rescue.get('critical_open_recheck') or rescue.get('egg_attempted')
            or rescue.get('conserving_melee') or cur.get('card_damage_rescue_needed')
            or cur.get('command_open_pending')):
        return None
    plan = cur.get('egg_plan') or {}
    if (plan.get('has_egg') is not True or plan.get('egg_state') != 'available'
            or type(plan.get('max_hp_sum')) is not int
            or plan.get('kit_source') != 'unknown' or plan.get('dropper') is not None
            or cur.get('defense_card_menu') is not None
            or cur.get('card_flow') or cur.get('egg_battle')
            or cur.get('card_summon_observed') or cur.get('enemy_summon_observed')
            or cur.get('card_damage_list_blocked') or cur.get('cards_unclassified')
            or (cur.get('survival') or {}).get('exhausted')
            or _one_hit_lethal(cur) or _hp1_resource_hold(cur)):
        return None
    return {'reason': 'egg_drop_kit_unread', 'due': True,
            'max_hp_sum': plan['max_hp_sum'], 'remainder': plan.get('remainder'),
            'threshold': plan.get('threshold')}


def _defense_kit_read_unread(mem, cur, reason):
    """Close an unreadable defense card-menu read and stay fail-closed."""
    guard = cur.setdefault('defense_egg_kit_read', {'opens': 1})
    guard['read_done'] = True
    cur['card_flow'] = None
    _record(mem, 'battle_defense_kit_read_unread', **_battle_labels(cur),
            observed_metric={'opens': guard.get('opens', 1), 'reason': reason},
            reason='防衛の実切り札一覧を読めず、kit_unknown のまま fail-closed で戻る')


def _egg_drop_tactics(mem, cur, enemy, plan=None):
    """成立する未使用の携行札を、後続チャートより先に開幕で使う。

    未知・不成立・卵なし・使用不能は発動しない。実メニューで再確認する。
    """
    plan = _egg_plan(mem, cur) if plan is None else plan
    card = plan.get('dropper')
    if not card:
        return []
    return [{'enemy': enemy, 'card': card, 'open': True, 'step': cur.get('step'),
             'tactic_id': f"eggdrop:{cur.get('step')}:{card}", 'egg_drop_only': True,
             'note': ('携行札の卵落が敵味方将軍の最大HP合計の余りを超えるため開幕に使い、'
                      '敵の卵を落として召喚を封じる')}]


def _egg_capture_tactics(mem, cur, enemy, plan, *, carried=None, ledger_step=None):
    """卵奪取の開幕ファバード。kit 不明時は確認済み携行の残り ``carried`` で判定。

    ``_carried_opening_tactics`` を経由しないので、チャートの後続ファバードや
    他の押し込み札の有無に左右されない。実際の携行は実一覧で再確認する。
    """
    card = (plan.get('capture') if plan.get('kit_known')
            else _egg_capture_card(mem, cur, carried=carried))
    if not card:
        return []
    step = cur.get('step')
    return [{'enemy': enemy, 'card': card, 'open': True, 'step': step,
             'tactic_id': f"eggcapture:{ledger_step or step}:{card}", 'egg_capture': True,
             **({'kit_step': ledger_step} if ledger_step else {}),
              'note': ('卵なしの将軍が卵持ちの敵をファバードで一撃で倒し、卵を落とさせずに'
                       '拾うため開幕で使用（卵落札より優先）')}]


def _egg_denial_lethal_tactics(mem, cur, enemy, plan, *, carried=None, ledger_step=None):
    """卵持ちの敵を開幕の一撃で倒す tactic (0件か1件)。

    出撃注文が分からない戦闘は、確認済み携行の残り ``carried`` で判定する。
    """
    card = plan.get('opening_lethal') if isinstance(plan, dict) else None
    evidence = plan.get('opening_lethal_evidence') if card else None
    if (not card and isinstance(plan, dict) and not plan.get('kit_known')
            and _kit_has_no_dropper(cur, (), plan.get('max_hp_sum'))):
        card = _egg_lethal_card(mem, cur, carried or ())
        evidence = _egg_denial_lethal_conditions(mem, cur, card=card) if card else None
    if not card or evidence is None:
        return []
    step = cur.get('step')
    return [{'enemy': enemy, 'card': card, 'open': True, 'step': step,
             'tactic_id': f"eggdenial:{ledger_step or step}:{card}",
             'egg_denial_lethal': True, 'egg_denial_evidence': evidence,
             **({'kit_step': ledger_step} if ledger_step else {}),
             'note': f'卵持ちの敵を{card}で一撃で倒し、卵を使わせないため開幕で使用'}]


def _watch_egg_drop(cur, card, hp, evidence):
    """Track an egg-loss candidate only after selecting its measured row."""
    cur.pop('egg_drop_watch', None)
    if (evidence and evidence.get('drops')
            and enemy_egg_triggers(cur.get('enemy')).has_egg is not False):
        cur['egg_drop_watch'] = {'card': card, 'hp': hp, 'value': evidence['value'],
                                 'threshold': evidence['threshold'],
                                 'max_hp_sum': evidence['max_hp_sum'],
                                 'evidence_version': 2}


def _observe_egg_drop_candidate(mem, cur):
    """Keep selection/damage evidence without declaring the enemy disarmed.

    A damage decrease can be melee, a failed selection, or an earlier hit.
    Unlike a bounded chart follow-up, skipping all egg-risk checks requires
    an actual egg-loss receipt. No such screen signature is calibrated yet.
    """
    if cur.pop('enemy_egg_dropped', None) is True:
        cur['enemy_egg_drop_expected'] = True
        _record(mem, 'battle_egg_drop_invalidated', **_battle_labels(cur),
                observed_metric={'previous_inferred_egg_drop': True,
                                 'egg_drop_confirmation': 'unclassified'},
                reason='旧版の選択とHP低下だけによる卵落確定を取り消し、敵召喚への警戒を戻す')
    watch = cur.get('egg_drop_watch')
    if not watch:
        return
    if watch.get('evidence_version') != 2:
        cur.pop('egg_drop_watch', None)  # old watchers started before selection
        return
    hp, at_open = cur.get('enemy_hp'), watch.get('hp')
    if type(hp) is not int or hp <= 0 or type(at_open) is not int or hp >= at_open:
        return
    if watch['card'] not in (cur.get('cards_selected') or []):
        return                      # 札一覧の選択に達していない＝使用の根拠がない
    already_flagged = cur.get('enemy_egg_drop_expected') is True
    cur['enemy_egg_drop_expected'] = True
    cur.pop('egg_drop_watch', None)
    if already_flagged:
        return  # 同一戦闘の曖昧さは一度だけ記録する（unclassified が複数回残る実害 #4335）
    _record(mem, 'battle_egg_drop_unconfirmed', **_battle_labels(cur), card=watch['card'],
            enemy=cur.get('enemy'), enemy_hp=hp, ally_hp=cur.get('ally_hp'),
            egg_drop={'value': watch['value'], 'threshold': watch['threshold'],
                      'max_hp_sum': watch['max_hp_sum']},
            expected_metric='卵落札が実際に命中すれば召喚を封じる。実使用と卵落は未確認',
            observed_metric={'enemy_hp': hp, 'hp_at_card': at_open,
                             'selected': True, 'egg_drop_confirmation': 'unclassified'},
            reason='卵落札の選択後にHP低下を観測したが、白兵ダメージと区別できないため召喚不能とは扱わない')


def _rescue_card(mem, candidates, cur):
    """The rescue card: a needed heal first, else the best egg dropper.

    ``SURVIVAL_CARDS`` stays the damage/control fallback. A card that would
    drop this battle's egg goes before it: the enemy summon is what a
    low-HP rescue is usually racing. HPs are the battle's start readings
    (the hero's remembered full strength); without them the fixed order stands.
    An unneeded エンジェリン is conserved and never fills this choice by itself.
    """
    if not candidates:
        return None
    for cap in EGG_CAPTURE_CARDS:
        if cap in candidates and _egg_capture_conditions(mem, cur, card=cap) is not None:
            return cap
    if 'エンジェリン' in candidates:
        if _card_healing_needed(mem, cur):
            return 'エンジェリン'                 # measured healing need goes first
        candidates = [card for card in candidates if card != 'エンジェリン']
    if not candidates:
        return None
    if 'キャトルミュー' in candidates:
        return 'キャトルミュー'                   # instant general kill / 224 EM / 90 boss
    if enemy_egg_triggers(cur.get('enemy')).has_egg is False:
        return candidates[0]                      # no egg to drop
    droppers = [card for card in candidates
                if (_egg_drop_evidence(cur, card) or {}).get('drops')]
    if not droppers:
        return candidates[0]
    return min(droppers, key=lambda card: (-reference.egg_drop_value(card),
                                           SURVIVAL_RANK.get(card, len(SURVIVAL_CARDS))))


BEHIND_EGG_RATIO_TENTHS = 7    # ally HP at or below 70% of the enemy's: rescue (egg) now
GENERAL_CRITICAL_RETREAT_HP = 12
SINGLE_DIGIT_ENEMY_HP_MAX = 9
SINGLE_DIGIT_MELEE_MIN_HP_LEAD = 15
SINGLE_DIGIT_MELEE_MIN_HP_RATIO = 3
# docich#4999 (owner 2026-11-22): spend the remaining egg/cards before the
# retreat row. A committed card selection keeps its bounded announce
# lifecycle instead of an instant preemption, and a listed leftover card
# gets one bounded retry through the survival menu. The floor is the g460
# counterweight: one melee contact has been observed removing ≥10 HP, so
# under RETREAT_RESOURCE_FLOOR_HP any further card wait or menu detour only
# costs the general; there the retreat preempts again. The own egg stays
# eligible at any HP because its transform is itself the survival
# mechanism (_egg_before_retreat keeps its own EGG_ATTEMPT_LIMIT bound).
RETREAT_RESOURCE_FLOOR_HP = 4    # immediate-loss band: card waits/detours stop
RETREAT_CARD_GRACE_LIMIT = 6     # battle observations a pending card may hold the retreat


def _unarmed_clash_risk(cur):
    """Check resources before a non-boss egg clash, rather than idle into it."""
    if (cur.get('planned_cards')
            or cur.get('enemy') in chart.BOSSES.values()):
        return False
    side = cur.get('side')
    defense = True if side == 'defense' else False if side == 'attack' else None
    triggers = enemy_egg_triggers(cur.get('enemy'), player_castle_defense=defense)
    return triggers.has_egg is True and triggers.clash_position is True


def _carryover_wear(cur):
    """HP already worn against max HP when this battle began.

    前の戦闘の消耗で最大HPの7割以下（特に5割以下）のまま開戦した将軍は、
    ``start_ally_hp`` 基準の減少率では救済が遅れる。現在HPが最大HP比で
    消耗していれば、開始HPからの追加減少を待たずに資源確認へ進める。
    7割帯は _behind または同格以下の戦力差を要求し、完全な有利側では
    開かない。
    """
    hp = cur.get('ally_hp')
    _, ally_max, _ = _egg_max_hp(cur)
    if (type(hp) is not int or hp <= 0
            or type(ally_max) is not int or ally_max <= 0):
        return False
    if hp * 10 <= ally_max * 5:
        return True
    if hp * 10 <= ally_max * OPENING_RESOURCE_MENU_MAX_HP_TENTHS:
        if _behind(cur):
            return True
        balance = _melee_balance(cur)
        ours, theirs = (balance['ally_melee_score'],
                        balance['enemy_melee_score'])
        return ours is not None and theirs is not None and ours <= theirs
    return False


def _worn_resource_possible(cur):
    """Cur-level evidence this general might still hold a usable resource.

    ``_survival_needed`` は mem を受け取らないため、卵台帳や確定携行キットは
    見えない。cur に残る観測フラグと計画札だけで「卵ゼロ確定かつ札なし」
    を除外し、それ以外の消耗将軍は実メニューでの確認対象に残す。
    """
    if cur.get('planned_cards'):
        return True
    if (cur.get('own_egg_positive_observed') or cur.get('egg_white_seen')
            or cur.get('egg_available_unused')):
        return True
    return cur.get('own_egg_zero_observed') is not True


def _continuous_attack_resource_check(cur):
    """An attacker chained into the castle's next defender needs an early look.

    In a continuous castle attack there is no recovery or controlled rescue
    window between defenders: the next fresh defender appears in the same
    foreground immediately after the previous one falls (docich#6937).  A
    remaining planned card must not suppress that inspection either.  This is
    only a menu-inspection trigger; the live menu still proves and chooses the
    egg/card.  A clearly ahead melee stays on the ordinary finish path.
    """
    if not isinstance(cur, dict) or cur.get('continuous_attack') is not True:
        return False
    if (cur.get('side') != 'attack' or cur.get('event_duel') or cur.get('egg_battle')
            or cur.get('card_summon_observed') or cur.get('enemy_summon_observed')
            or _boss_battle(cur) or cur.get('enemy') in chart.BOSSES.values()
            or cur.get('enemy') in reference.BOSS_GENERALS):
        return False
    hp, enemy = cur.get('ally_hp'), cur.get('enemy_hp')
    if any(type(n) is not int or n <= 0 for n in (hp, enemy)):
        return False
    balance = _melee_balance(cur)
    ours, theirs = balance['ally_melee_score'], balance['enemy_melee_score']
    if ours is not None and theirs is not None:
        return ours <= theirs
    return hp < enemy


# Low-max-HP egg holders can die before the absolute HP12 rescue floor even
# when their high combat stat makes the hp*combat heuristic look favorable.
FRAGILE_EGG_MAX_HP = 30
FRAGILE_EGG_REMAINING_TENTHS = 8


def _fragile_low_max_hp_egg_risk(cur):
    """A fragile initial egg holder is losing enough HP that melee may end it.

    The combat-weighted melee heuristic is useful for ordinary generals, but a
    27HP holder such as マスカット has only a few hit points of margin.  At 80%
    or less of max HP and behind on live HP, open the resource menu before the
    absolute critical-HP floor.  This is a menu inspection trigger only; the
    live menu still decides whether the egg is actually present and worth using.
    """
    if not isinstance(cur, dict):
        return False
    if (cur.get('event_duel') or cur.get('egg_battle') or cur.get('card_summon_observed')
            or cur.get('enemy_summon_observed') or cur.get('planned_cards')
            or _boss_battle(cur) or cur.get('enemy') in chart.BOSSES.values()
            or cur.get('enemy') in reference.BOSS_GENERALS):
        return False
    hp, enemy = cur.get('ally_hp'), cur.get('enemy_hp')
    if not (type(hp) is int and type(enemy) is int and hp > 0 and enemy > 0 and hp < enemy):
        return False
    _, ally_max, exclusion = _egg_max_hp(cur)
    if exclusion or type(ally_max) is not int or ally_max > FRAGILE_EGG_MAX_HP:
        return False
    ally_name = 'しゅじんこう' if cur.get('ally') == NAME else cur.get('ally')
    meta = GENERAL_EGGS.get(ally_name)
    initial_holder = isinstance(meta, (tuple, list)) and meta and meta[0] is True
    observed_holder = bool(cur.get('own_egg_positive_observed') or cur.get('egg_white_seen')
                           or cur.get('egg_available_unused'))
    if not (initial_holder or observed_holder):
        return False
    if _one_hit_lethal(cur) or _hp1_resource_hold(cur):
        return False
    return hp * 10 <= ally_max * FRAGILE_EGG_REMAINING_TENTHS


def _survival_needed(cur):
    hp, enemy, start = (cur.get(k) for k in ('ally_hp', 'enemy_hp', 'start_ally_hp'))
    if any(type(n) is not int or n <= 0 for n in (hp, enemy)):
        return False
    # Sword practice and monthly event duels have no B command menu; trying to
    # open it wastes every frame until the hero dies (#4867: どうし 83->0 vs 92).
    if cur.get('event_duel'):
        return False
    if (cur.get('enemy'), cur.get('ally'), start, cur.get('start_enemy_hp'), cur.get('step')) == (
            'だいじん', 'どうし', 90, 90, None):
        return False
    if _critical_survival_needed(cur):
        cur['survival_needed_observed'] = True
        return True  # current danger is known; historical HP is not required
    # Burst damage: a single observation chopped a large slice off the ally.
    # At that pace the next one or two reads are lethal, so the rescue opens
    # before the static ratios/HP floor are reached (owner 2026-11-30: 卵や
    # 切り札を使わずに押し切られて負ける).  One-hit-lethal and hp1 resource
    # holds keep their no-waste protection.
    if (_ally_burst_danger(cur, hp)
            and not _one_hit_lethal(cur) and not _hp1_resource_hold(cur)):
        cur['survival_needed_observed'] = True
        return True
    if _fragile_low_max_hp_egg_risk(cur):
        cur['survival_needed_observed'] = True
        return True
    if (_continuous_attack_resource_check(cur) and _worn_resource_possible(cur)
            and not _one_hit_lethal(cur) and not _hp1_resource_hold(cur)):
        cur['survival_needed_observed'] = True
        return True
    if type(start) is not int or start <= 0:
        return False
    # Far behind the enemy from the start: the old 40%-of-start rule fired
    # only at HP ~10, after the melee had already decided the fight, and
    # generals died with an unused egg (g421 15:09 26 vs 48, 15:13 27 vs 38;
    # owner: eggs unused while dying).
    # Behind from the very start (g438 03:31: ココット 22 vs キッシュ 26 went
    # 22 -> 10 in one observation of melee before any card was used, then
    # died). The rescue (cards first, then the egg) opens before the melee.
    # Not for boss fights or battles with charted cards: their plan runs.
    # A start gap within 10% is no rescue signal for a general whose combat-
    # weighted melee is ahead (g1075 2026-10-30 08:56: ゼウス 85x13 vs the
    # eggless バーミセリ 89x12 spent ちきゅうちゃん; owner: no egg was
    # needed). g438 ココット 22 vs キッシュ 26 (85%) still opens.
    balance = _melee_balance(cur)
    ours, theirs = balance['ally_melee_score'], balance['enemy_melee_score']
    behind_start = (type(cur.get('start_enemy_hp')) is int and start < cur['start_enemy_hp']
                    and not cur.get('planned_cards') and cur.get('enemy') not in chart.BOSSES.values()
                    and not (ours is not None and theirs is not None and ours >= theirs
                             and start * 10 > cur['start_enemy_hp'] * 9))
    # #4606: a summon-class opponent's live panel HP out-scales the stale
    # general reading; compare the observed summon value, never an inferred one.
    threat = (_summon_enemy_hp(cur) or enemy) if _summon_class_enemy(cur) else enemy
    needed = (hp <= GENERAL_CRITICAL_RETREAT_HP or (hp < enemy and hp * 5 <= start * 2)
              or hp * 10 <= threat * BEHIND_EGG_RATIO_TENTHS or behind_start
              or (_carryover_wear(cur) and _worn_resource_possible(cur)
                  and not _one_hit_lethal(cur) and not _hp1_resource_hold(cur))
              or cur.get('card_damage_rescue_needed') is True
              or _unarmed_clash_risk(cur) or _unarmed_wall_risk(cur)
              or (not cur.get('planned_cards') and _combat_behind(cur)))
    if needed:
        cur['survival_needed_observed'] = True
    return needed


# Open a measured, one-shot rescue before the ordinary low-HP/retreat gates.
# 70% remaining means at least 30% of the HP brought into this battle has
# already been lost. The live menu still owns the final card damage gate.
EARLY_RESOURCE_RESCUE_REMAINING_TENTHS = 7


def _early_resource_rescue_needed(mem, cur):
    """Open one bounded resource inspection after a meaningful losing HP trade.

    Only current, named evidence can license this: the actor is behind, has
    lost at least 30% of its opening HP, and a positive personal egg or a
    confirmed carried survival card still has a path through the damage gate.
    Charted/boss fights, event duels, the immediate-retreat HP floor and spent rescue
    budgets keep their existing timing.
    """
    if not isinstance(mem, dict) or not isinstance(cur, dict):
        return False
    hp, start, enemy = (cur.get(k) for k in ('ally_hp', 'start_ally_hp', 'enemy_hp'))
    if (type(hp) is not int or type(start) is not int or type(enemy) is not int
            or start <= 0 or enemy <= 0 or hp <= RETREAT_RESOURCE_FLOOR_HP):
        return False
    # 開戦時点で既に最大HP比で消耗している将軍は、開始HPからの追加減少を
    # 待たずに対象にする（前戦の消耗持ち越し）。
    if (hp * 10 > start * EARLY_RESOURCE_RESCUE_REMAINING_TENTHS
            and not _carryover_wear(cur)):
        return False
    if (cur.get('event_duel') or cur.get('egg_battle') or mem.get('egg_battle')
            or cur.get('card_summon_observed') or cur.get('planned_cards')
            or cur.get('card_flow') or cur.get('command_open_pending')):
        return False
    if (cur.get('enemy') in chart.BOSSES.values()
            or cur.get('enemy') in reference.BOSS_GENERALS):
        return False
    if _boss_tactics_allowed(mem, cur) or not _behind(cur):
        return False

    rescue = cur.get('survival')
    rescue = rescue if isinstance(rescue, dict) else {}
    if rescue.get('early_resource_triggered') or rescue.get('exhausted'):
        return False
    opens, pending = rescue.get('opens', 0), rescue.get('pending_opens', 0)
    if (type(opens) is not int or type(pending) is not int
            or opens < 0 or pending < 0 or opens >= 12 or pending >= 3):
        return False

    egg_spent = _egg_attempt_spent(rescue, hp)
    egg_ready = (not rescue.get('egg_pending') and not egg_spent
                 and _thought_zero_egg_conservation(mem, cur) is None
                 and _own_egg_positive(mem, cur) and not _own_egg_empty(mem, cur))

    cards_ready = False
    checked = rescue.get('cards_checked', 0)
    if (not rescue.get('cards_exhausted') and type(checked) is int
            and 0 <= checked < CARD_SPEND_ATTEMPT_LIMIT):
        kit = _confirmed_carried_kit(mem, cur)
        spend_attempts = _card_spend_attempts(cur)
        if isinstance(kit, (list, tuple)):
            # Reuse the inventory multiset rule so one selected copy does not
            # hide a second, still-unselected copy of the same carried card.
            for row in _egg_inventory(mem, cur, kit):
                card, available = row.get('name'), row.get('available')
                attempts_for_card = spend_attempts.get(card, 0)
                if (card not in SURVIVAL_CARDS or type(available) is not int or available <= 0
                        or type(attempts_for_card) is not int or attempts_for_card < 0
                        or attempts_for_card >= CARD_SPEND_ATTEMPT_LIMIT):
                    continue
                try:
                    gate = _card_damage_gate(mem, cur, card)
                except Exception:
                    continue
                if gate.get('allowed') is True or gate.get('needs_live_list') is True:
                    cards_ready = True
                    break
    return egg_ready or cards_ready


# #5959 (owner 2026-11-30): 戦闘は必ずHP>0で始まる。開始直後、当方がまだ
# 敵へダメージを与えていない完全パネルで、自軍最大HPの7割以下の将軍が卵
# または切り札を持つなら、実メニューで使用可否を確認する機会を開幕に確保
# する。開けなかった場合の再試行は OPENING_RESOURCE_MENU_LIMIT 回まで。
OPENING_RESOURCE_MENU_MAX_HP_TENTHS = 7
OPENING_RESOURCE_MENU_LIMIT = 2


def _opening_cards_held(mem, cur):
    """Planned or confirmed carried cards usable in this battle.

    judgment 層では flows の ``_remaining_carried_cards`` を import できない
    ため、確定携行キット (``_confirmed_carried_kit`` / ``_carried_kit``) を
    使う。開幕メニューは消費前なので未使用残数との差はない。最終的な使用
    可否は実メニュー側が判断する。
    """
    if cur.get('planned_cards'):
        return True
    return bool(_confirmed_carried_kit(mem, cur) or _carried_kit(mem, cur))


def _opening_resource_menu(mem, cur):
    """Opening menu window for a wounded holder of eggs or cards (#5959).

    戦闘開始時に一度もメニューを開かず卵・切り札を使わないまま敗北した実例
    （ベーグル戦）への対応。救済・退却・開幕札・防衛キット読みの各経路が
    先に処理するため、ここへ届くのはそれらが発火しなかった戦闘だけ。
    一騎打ち・卵戦闘・召喚獣/ボス戦などメニュー経路の異なる開始形は対象外。
    戻り値は観測メトリクス用の dict。開くかどうかの最終判断は実メニュー側。
    """
    if not isinstance(mem, dict) or not isinstance(cur, dict):
        return None
    if _single_digit_eggless_melee_finish(mem, cur) is not None:
        return None
    if (cur.get('event_duel') or cur.get('egg_battle') or mem.get('egg_battle')
            or cur.get('cards_empty_observed')
            or cur.get('card_summon_observed') or cur.get('enemy_summon_observed')
            or cur.get('enemy_transform_observed')
            or cur.get('card_flow') or cur.get('command_open_pending')
            or cur.get('cards_selected') or cur.get('independent')
            or cur.get('resource_menu_observed') or cur.get('okunote_only_observed')
            or (cur.get('hero_retreat') or {}).get('selected')
            or _boss_battle(cur)):
        return None
    if (cur.get('enemy') in chart.BOSSES.values()
            or cur.get('enemy') in reference.BOSS_GENERALS):
        return None
    hp, enemy_hp, enemy_start, ally_start = (cur.get(k) for k in
                                           ('ally_hp', 'enemy_hp',
                                            'start_enemy_hp', 'start_ally_hp'))
    if not (type(hp) is int and hp > 0 and type(enemy_hp) is int and enemy_hp > 0
            and type(enemy_start) is int and enemy_hp == enemy_start):
        # The opening ends once our damage shows on the enemy. Our own HP may
        # already sit below its start value from carry-over wear or the
        # enemy's first hit; the max-HP wear check below and the bounded
        # open limit still gate the retries.
        return None
    _, ally_max, _ = _egg_max_hp(cur)
    if not (type(ally_max) is int and ally_max > 0
            and hp * 10 <= ally_max * OPENING_RESOURCE_MENU_MAX_HP_TENTHS):
        return None
    rescue = cur.get('survival')
    if isinstance(rescue, dict):
        if (rescue.get('exhausted') or rescue.get('egg_pending')
                or rescue.get('conserving_melee')):
            return None
        opens, pending = rescue.get('opens', 0), rescue.get('pending_opens', 0)
        if ((type(opens) is int and opens >= 12)
                or (type(pending) is int and pending >= 3)):
            return None  # the shared menu-open budget is already spent
    ally_name = 'しゅじんこう' if cur.get('ally') == NAME else cur.get('ally')
    egg_meta = GENERAL_EGGS.get(ally_name)
    # 台帳未読（egg_uses None / egg_recheck 中）でも、卵ゼロ確定でも初期卵なし
    # 確定でもない限り実メニューで使用可否を確認する。初期卵なしメタが
    # あっても名前付きの正数観測（いっぱつエッグ等）があれば対象に残す。
    egg_unconfirmed = not (_own_egg_empty(mem, cur)
                           or (egg_meta is not None and egg_meta[0] is False
                               and cur.get('own_egg_positive_observed') is not True))
    if egg_unconfirmed and _thought_zero_egg_conservation(mem, cur) is None:
        held = 'egg'
    elif _card_usable_here(cur) and _opening_cards_held(mem, cur):
        held = 'cards'
    else:
        return None
    return {'held': held, 'ally_hp': hp, 'enemy_hp': enemy_hp,
            'ally_max_hp': ally_max, 'start_ally_hp': ally_start,
            'start_enemy_hp': enemy_start,
            'egg_uses': (mem.get('egg_uses') or {}).get(cur.get('ally'))
            if isinstance(mem.get('egg_uses'), dict) else None}


def _unarmed_wall_risk(cur):
    """Inspect initially eggless attackers before a wall-triggered summon.

    g684 Trevis66 vs Alfalfa38 carried a card but had no timed chart tactic.
    Clash=False allowed unchecked melee until Sandworm202 was already out.
    Check the real resource menu first; a carried kit is not a usable-card
    receipt. Initially eggless generals can acquire an いっぱつエッグ after
    a victory: a named positive count overrides that initial metadata.
    Initial metadata requests inspection, never proves live availability:
    only the actual menu can authorize a resource selection.
    """
    ally = GENERAL_EGGS.get('しゅじんこう' if cur.get('ally') == NAME else cur.get('ally'))
    if (cur.get('side') != 'attack' or cur.get('planned_cards') or cur.get('egg_battle')
            or cur.get('own_egg_positive_observed') is True
            or cur.get('enemy') in chart.BOSSES.values()
            or cur.get('enemy') in reference.BOSS_GENERALS
            or ally is None or not (ally[0] is False or cur.get('own_egg_zero_observed') is True)):
        return False
    triggers = enemy_egg_triggers(cur.get('enemy'), player_castle_defense=False)
    return (triggers.has_egg is True and triggers.clash_position is False
            and (triggers.wall_critical is True or triggers.wall_mod4 is True))


# Owner 2026-11-25: こっちが卵を持っていなくて相手が卵を持っていて、切り札を
# こっちが持っている時、ピンチでなくても切り札を積極的に使い、卵を使わせない
# うちに倒す。対象にできる条件だけを使う: 卵の有無は静的能力であり、
# 実際に使える/使った卵の証拠ではない。ボスは専用キット、召喚後は召喚獣戦の
# 既存判断、判定不能は従来の安全側へ戻す (fail-closed)。
EGG_RACE_EFFECTS = frozenset({'fixed', 'hp_scaled', 'soldier_clear', 'damage_and_stun',
                              'half_enemy_hp'})


def _own_egg_absent_for_race(mem, cur):
    """本人の卵が無いと言える根拠 (owner 2026-11-25 「こっちが卵を持っていなくて」)。

    名前付きで観測した卵0、または初期データが卵なしで正数観測が無い場合だけ。
    選択で汚れた古い残数 (``egg_recheck``) と未読は「無い」とみなさない。
    戦闘中の白行などのライブ陽性フラグがある場合も「無い」とみなさない
    (``_own_egg_present`` との排他性を保つため。卵奪取側は従来から同じ
    フラグで弾いており、奪取条件の意味は変わらない)。
    """
    ally = cur.get('ally')
    if ally in (mem.get('egg_recheck') or []):
        return False                     # 選択で古い残数は汚れている
    if (cur.get('own_egg_positive_observed') or cur.get('egg_white_seen')
            or cur.get('egg_available_unused') or cur.get('ally_panel_egg_seen') is True):
        return False                     # 卵を撃てる直接証拠がある
    if _own_egg_empty(mem, cur):
        return True
    meta = GENERAL_EGGS.get('しゅじんこう' if ally == NAME else ally)
    return meta is not None and meta[0] is False and not _own_egg_positive(mem, cur)


def _own_egg_present(mem, cur):
    """本人の卵が使用可能にあると言える陽性根拠。未読・矛盾は fail-closed で False。

    名前付き正数の観測 (``_own_egg_positive``) か、戦闘中の白行などの直接
    陽性フラグがある場合だけ True。``egg_recheck`` で古い残数が汚れている
    場合、名前付き観測0と矛盾する場合、破損済みの記録は True にしない。
    ``_own_egg_absent_for_race`` とは排他 (両方 True にはならない)。
    ``_own_egg_empty`` 経由で ``egg_zero_owners`` の古い登録を掃除する
    ことがあるため純粋関数ではない (判定層の既存の陽性判定と同じ)。
    """
    if not isinstance(mem, dict) or not isinstance(cur, dict):
        return False
    ally = cur.get('ally')
    if not isinstance(ally, str) or not ally:
        return False
    if ally in (mem.get('egg_recheck') or []):
        return False                     # 選択で古い残数は汚れている
    if _own_egg_empty(mem, cur):
        return False                     # 観測0との矛盾は fail-closed
    rec = egg_memory.record(mem, ally)
    if rec is not None and rec.get('broken') is True:
        return False
    if _own_egg_positive(mem, cur):
        return True
    return bool(cur.get('own_egg_positive_observed') or cur.get('egg_white_seen')
                or cur.get('egg_available_unused'))


EGG_CAPTURE_CARD = 'ファバード'
EGG_CAPTURE_CARDS = ('キャトルミュー', 'ファバード')
# Owner 2026-12-22: a card that kills an egg holder outright is used at once,
# before our own egg. グルミー (68) kills only through few enough soldiers, and
# always drops the egg it does not kill, so it never serves the capture route.
EGG_LETHAL_CARDS = ('キャトルミュー', 'グルミー', 'ファバード')  # ファバード halves us too


def _kit_has_no_dropper(cur, rows, total):
    """判明キットと今戦の既試行札に卵落とし札が無いと確定できるか。

    携行内札は「この戦闘で成立する」ものだけでなく、最大HP合計が不明な
    時に卵落とし得る札 (egg_drop != 0) も残す。今戦で既に選択・使用・
    未分類になった卵落とし札も「あった」ものとして扱い、開幕で卵落とし札を
    使った直後に開幕一撃封じを重ね撃ちしない。実一覧で不在と確認済みの札
    (``cards_missing``) は無かったものとして除く。
    """
    if cur.get('egg_drop_watch'):
        return False
    missing = set(cur.get('cards_missing') or ())
    for row in rows:
        if (row.get('carried') or 0) <= 0 or row.get('name') in missing:
            continue
        if row.get('drops') is True:
            return False
        if row.get('drops') is None and row.get('egg_drop') != 0:
            return False
    attempted = {*(cur.get('cards_selected') or ()),
                 *(cur.get('cards_used') or ()),
                 *(cur.get('cards_unclassified') or ())}
    for card in attempted:
        if not isinstance(card, str):
            continue
        if total is not None:
            if reference.card_drop_prediction(card, total)['drops'] is not False:
                return False
        elif reference.egg_drop_value(card) != 0:
            return False
    return True


def _egg_opening_lethal_base(mem, cur, card):
    """開幕一撃 (卵奪取 / 卵封じ) 共通の敵側・文脈側条件。成立時は (最大HP, 見積)。

    自軍の卵の有無だけは呼び出し元が ``_own_egg_absent_for_race`` /
    ``_own_egg_present`` で判定する。最大HPで判定するので現在HPが未読の
    開幕フレームでも成立する。未知・未読の根拠は不成立にする。
    ``_egg_plan`` と ``_card_damage_gate`` から呼ばれるため、そのどちらも
    呼ばない。
    """
    if card not in EGG_LETHAL_CARDS:
        return None
    if not isinstance(mem, dict) or not isinstance(cur, dict):
        return None
    ally, enemy = cur.get('ally'), cur.get('enemy')
    if not isinstance(ally, str) or not isinstance(enemy, str) or not ally or not enemy:
        return None
    if (cur.get('egg_battle') or mem.get('egg_battle') or cur.get('card_summon_observed')
            or cur.get('enemy_summon_observed') or cur.get('enemy_transform_observed')
            or cur.get('enemy_egg_drop_expected') is True):
        return None                      # もう拾える卵が無い、または召喚獣戦
    hp_only_unclassified = bool(cur.get('card_hp_unread') and not cur.get('card_combatants_changed'))
    if (_boss_battle(cur) or not _card_usable_here(cur) or cur.get('event_duel')
            or (cur.get('card_context_unclassified') and not hp_only_unclassified)
            or cur.get('card_combatants_changed')):
        return None
    if any(type(cur.get(key)) is int and cur[key] <= 0 for key in ('enemy_hp', 'ally_hp')):
        return None
    if enemy_egg_triggers(enemy, player_castle_defense=False).has_egg is not True:
        return None
    max_hp = general_max_hp(enemy)
    target_kind = _card_damage_context(mem, cur)['target_kind']
    if target_kind == 'unknown' and hp_only_unclassified and max_hp is not None:
        target_kind = 'general'
    soldiers = (cur.get('enemy_soldiers') if _melee_balance(cur).get('soldiers_current') is True
                else None)
    estimate = reference.card_damage_estimate(
        card, target_kind=target_kind,
        enemy_name=enemy, enemy_hp=max_hp, ally_soldiers=None, enemy_soldiers=soldiers)
    if estimate['lethal'] is not True:
        return None
    return max_hp, estimate


def _egg_capture_conditions(mem, cur, card=EGG_CAPTURE_CARD):
    """携行の有無以外の卵奪取条件。成立時は記録用の根拠、他は None。

    こちらが卵なし・相手が卵持ちで、対象札 (キャトルミュー / ファバード) の
    計算下限が相手の最大HPを超える (非ボス将軍) 戦闘だけ。最大HPで判定するの
    で現在HPが未読の開幕フレームでも成立する。未知・未読の根拠は不成立にする。
    ``_egg_plan`` と ``_card_damage_gate`` から呼ばれるため、そのどちらも
    呼ばない。
    """
    if card not in EGG_CAPTURE_CARDS:
        return None                      # グルミー only denies the enemy egg
    base = _egg_opening_lethal_base(mem, cur, card)
    if base is None:
        return None
    if not _own_egg_absent_for_race(mem, cur):
        return None
    if (cur.get('own_egg_positive_observed') or cur.get('egg_white_seen')
            or cur.get('egg_available_unused') or cur.get('ally_panel_egg_seen') is True):
        return None                      # 卵を撃てる直接証拠がある
    max_hp, estimate = base
    return {'has_egg': True,
            'own_egg': 'observed_zero' if _own_egg_empty(mem, cur) else 'eggless_general',
            'enemy_max_hp': max_hp, 'lethal': True,
            'damage_lower_bound': estimate['damage_lower_bound'],
            'enemy_panel_egg_seen': cur.get('enemy_panel_egg_seen')}


def _egg_denial_lethal_conditions(mem, cur, card=EGG_CAPTURE_CARD):
    """敵卵ありで、対象札が最大HP基準で一撃致死となる根拠 (卵奪取が成立しない時)。

    携行はここでは見ない。自軍の卵の残数が未読でも、倒せば召喚を封じられる
    ことに変わりはないので成立させる (owner 2026-12-22)。
    """
    base = _egg_opening_lethal_base(mem, cur, card)
    if base is None or _egg_capture_conditions(mem, cur, card=card) is not None:
        return None
    max_hp, estimate = base
    return {'has_egg': True,
            'own_egg': 'observed_positive' if _own_egg_present(mem, cur) else 'unread',
            'mode': 'opening_lethal',
            'enemy_max_hp': max_hp, 'lethal': True,
            'damage_lower_bound': estimate['damage_lower_bound'],
            'enemy_panel_egg_seen': cur.get('enemy_panel_egg_seen')}


def _egg_lethal_card(mem, cur, cards):
    """The first of ``cards`` that kills this egg holder outright, or None."""
    missing = cur.get('cards_missing') or () if isinstance(cur, dict) else ()
    return next((card for card in EGG_LETHAL_CARDS
                 if card in cards and card not in missing
                 and _egg_opening_lethal_base(mem, cur, card) is not None), None)


def _egg_lethal_flow(cur):
    """Whether an unselected card flow is on its way to kill this egg holder.

    Such a flow goes before our own egg and before a retreat. Once the card was
    chosen and its effect is still unproven, the ordinary rescue takes over.
    """
    flow = cur.get('card_flow') or {}
    return bool((flow.get('egg_denial_lethal') or flow.get('egg_capture') or flow.get('lethal_only'))
                and flow.get('stage') != 'announce' and not flow.get('selection_planned'))


def _egg_capture_card(mem, cur, *, carried=None, listed=None):
    """条件が成立し、奪取札が残りの携行か実一覧にある時だけ札名を返す。"""
    pool = listed if listed is not None else carried
    if not pool:
        return None
    missing = cur.get('cards_missing') or () if isinstance(cur, dict) else ()
    for card in EGG_CAPTURE_CARDS:
        if card not in pool:
            continue
        if listed is None and card in missing:
            continue                     # 実一覧に無いと確認済み
        if _egg_capture_conditions(mem, cur, card=card) is not None:
            return card
    return None


def _egg_race_pressure(mem, cur):
    """Our egg is gone and the enemy can still use its egg: press with cards.

    根拠は現在の戦闘の同一性（将軍名・side）と、名前付きで観測した本人の卵0、
    または初期データの卵なし（名前付きの正数観測があれば解除）だけ。敵は静的
    な卵所持 (``has_egg``) と使用判定能力 (``_egg_threat``) が真で、この戦闘で
    召喚・変身・卵落ち未確認をまだ観測していない場合に限る。
    """
    if not isinstance(mem, dict) or not isinstance(cur, dict):
        return False
    ally, enemy = cur.get('ally'), cur.get('enemy')
    if not isinstance(ally, str) or not isinstance(enemy, str) or not ally or not enemy:
        return False
    if cur.get('side') not in ('attack', 'defense'):
        return False
    if (enemy in reference.BOSS_GENERALS or enemy in chart.BOSSES.values()
            or cur.get('event_duel') or _hp1_resource_hold(cur)):
        return False
    if (cur.get('egg_battle') or mem.get('egg_battle') or cur.get('card_summon_observed')
            or cur.get('enemy_summon_observed') or cur.get('enemy_transform_observed')
            or cur.get('enemy_egg_drop_expected') is True):
        return False                     # 卵の競争は既に決着している
    hp = cur.get('enemy_hp')
    if type(hp) is not int or hp <= 0 or cur.get('card_hp_unread'):
        return False                     # 部分パネルの古いHPでは押し込まない
    if not _own_egg_absent_for_race(mem, cur):
        return False
    triggers = enemy_egg_triggers(enemy, player_castle_defense=(
        True if cur.get('side') == 'defense' else False))
    return triggers.has_egg is True and _egg_threat(triggers) is True


def _egg_race_card_advances(estimate):
    """A guaranteed positive effect that shortens the fight toward the enemy.

    Healing, retreat and self-harm do not finish the enemy before its egg and
    keep their existing gates. ``half_enemy_hp`` (クースカン) is included: the
    halved HP is the follow-up the race needs, and the melee that precedes the
    egg still decides the battle afterwards.
    """
    if not isinstance(estimate, dict) or estimate.get('self_harm'):
        return False
    kind = estimate.get('effect_kind')
    if kind not in EGG_RACE_EFFECTS:
        return False
    if kind == 'half_enemy_hp':
        return estimate.get('target_kind') in ('general', 'egg_monster')
    raw = estimate.get('raw_damage_min')
    return type(raw) is int and raw > 0


# Owner 2026-11-25: 切り札を持っている場合、ピンチのとき以外に、相手の戦闘力と
# 残っているHPと残っている兵士の数を掛け算したスコアで、こちらのスコアが総合的に
# 負けている場合は優先的に切り札を使ってください。相手が卵を持っていてこちらが
# 持っていない場合も同様に優先的に使うこと。開幕で卵落とし条件に合致する場合は
# 開幕すぐその該当の切り札を使うこと。
def _melee_product_scores(cur):
    """戦闘力 × 残HP × 残兵士数 の両軍スコア。

    兵士0は掛け算で0になり「総合的に負けている」判定が消えるため、将軍個人の
    戦力として1人分と数える（兵士1人以上は指示どおりその人数を掛ける）。
    HP・兵士数・将軍戦闘力が現在値として揃わない側は None (fail-closed)。
    """
    if not isinstance(cur, dict):
        return None, None
    if (cur.get('egg_battle') or cur.get('card_summon_observed')
            or cur.get('card_hp_unread') or cur.get('card_context_unclassified')
            or cur.get('event_duel')):
        return None, None
    balance = _melee_balance(cur)
    if balance.get('soldiers_current') is not True:
        return None, None
    scores = []
    for side in ('ally', 'enemy'):
        hp, combat = cur.get(side + '_hp'), balance.get(side + '_combat')
        soldiers = cur.get(side + '_soldiers')
        if not (type(hp) is int and 0 < hp <= 9999
                and type(combat) is int and 1 <= combat <= 15
                and type(soldiers) is int and 0 <= soldiers <= 6):
            return None, None
        scores.append(combat * hp * (soldiers if soldiers > 0 else 1))
    return scores[0], scores[1]


def _score_pressure(mem, cur):
    """総合スコアで負けているなら、ピンチを待たず切り札を優先する。

    現在のHP・両軍の兵士数・将軍の戦闘力がすべて現在値として揃った通常将軍戦だけを
    対象にする。ボス・召喚獣戦・一騎打ち、および本人の卵の変身が先に必要な
    ``_dying_with_egg`` は従来の判断へ戻す (fail-closed)。
    """
    if not isinstance(mem, dict) or not isinstance(cur, dict):
        return False
    ally, enemy = cur.get('ally'), cur.get('enemy')
    if not isinstance(ally, str) or not isinstance(enemy, str) or not ally or not enemy:
        return False
    if cur.get('side') not in ('attack', 'defense'):
        return False
    if (enemy in reference.BOSS_GENERALS or enemy in chart.BOSSES.values()
            or cur.get('event_duel') or _hp1_resource_hold(cur)):
        return False
    if (cur.get('egg_battle') or mem.get('egg_battle') or cur.get('card_summon_observed')
            or cur.get('enemy_summon_observed') or cur.get('enemy_transform_observed')):
        return False
    if _dying_with_egg(mem, cur):
        return False                     # 卵の変身が先 (既存の安全弁)
    ours, theirs = _melee_product_scores(cur)
    return ours is not None and theirs is not None and ours < theirs


def _survival_state(mem, cur):
    if 'survival' not in cur:
        cur['survival'] = {'opens': 0, 'menu_ticks': 0, 'cards_checked': 0,
                           'cards_attempted': [], 'egg_attempted': False}
        _record(mem, 'battle_survival', **_battle_labels(cur),
                observed_metric={'ally_hp': cur.get('ally_hp'), 'enemy_hp': cur.get('enemy_hp'),
                                 'melee_balance': _melee_balance(cur)},
                expected_metric='使用可能な切り札・たまごを確認して選択',
                reason=('携行戦術のない卵持ち敵との衝突前に、戦闘メニューで救済手段を確認'
                        if _unarmed_clash_risk(cur)
                        else '初期卵なしまたは観測残数0の攻撃将軍は、敵の壁判定召喚より先に実資源を確認'
                        if _unarmed_wall_risk(cur)
                        else '観測した召喚獣・大型敵が実敵のため、戦闘メニューで救済手段を確認'
                        if _summon_class_enemy(cur)
                        else 'HP・兵士数・将軍の戦闘力で不利なため、戦闘メニューで救済手段を確認'
                        if _combat_behind(cur)
                        else 'HP低下のため温存を中止し、戦闘メニューで救済手段を確認'))
    rescue = cur['survival']
    if isinstance(rescue, dict):
        rescue.setdefault('opens', 0)
        rescue.setdefault('menu_ticks', 0)
        rescue.setdefault('cards_checked', 0)
        rescue.setdefault('cards_attempted', [])
        rescue.setdefault('egg_attempted', False)
    return rescue


def _bound_summoner_general(mem, owner, ally, enemy):
    """Return only a valid, same-runtime general reading for this battle."""
    from ..os_layer.roster import run_identity
    battle = mem.get('battle') or {}
    reading = battle.get('summon_general_reading')
    if (owner != 'ally' or ally is None or enemy is None
            or ally.name not in reference.MONSTER_SKILLS or enemy.name not in reference.MONSTER_SKILLS
            or any(type(hp) is not int or hp <= 0 for hp in (ally.hp, enemy.hp))
            or not isinstance(reading, dict)
            or run_identity(reading.get('identity')) is None
            or run_identity(reading['identity']) != run_identity(mem.get('_run_identity'))
            or not battle.get('ally') or not battle.get('enemy')
            or (reading.get('ally'), reading.get('enemy')) != (battle['ally'], battle['enemy'])
            or reading.get('hp') != battle.get('ally_hp')):
        return None
    hp, full = reading.get('hp'), reading.get('max_hp')
    return reading if type(hp) is int and type(full) is int and 0 < hp <= full else None


def _wounded_summoner(mem, owner, ally, enemy):
    """A living owned summon still shields its measured wounded general."""
    reading = _bound_summoner_general(mem, owner, ally, enemy)
    return bool(reading and (reading['hp'] <= GENERAL_CRITICAL_RETREAT_HP
                            or reading['hp'] * 2 <= reading['max_hp']))


def _summoner_return_risk(mem, owner, ally, enemy):
    """HP-pool exposure risk, not a prediction of monster skill damage."""
    reading = _bound_summoner_general(mem, owner, ally, enemy)
    if reading is None:
        return None
    hp, full = reading['hp'], reading['max_hp']
    wounded = hp <= GENERAL_CRITICAL_RETREAT_HP or hp * 2 <= full
    if not wounded and hp * 2 > enemy.hp:
        return None
    return {'rule': 'wounded_general' if wounded else 'general_vs_monster_hp',
            'general': reading['ally'], 'general_hp': hp, 'general_max_hp': full,
            'enemy_monster': enemy.name, 'enemy_monster_hp': enemy.hp}


def _critical_survival_needed(cur):
    hp, enemy = cur.get('ally_hp'), cur.get('enemy_hp')
    needed = (not cur.get('card_hp_unread') and type(hp) is int
              and 0 < hp <= GENERAL_CRITICAL_RETREAT_HP
              and type(enemy) is int and enemy > 0)
    if needed:
        cur['critical_survival_needed_observed'] = True
    return needed


GENERAL_EGG_REOPEN_LIMIT = 2


def _general_egg_rescue_recheck(mem, cur):
    """Reopen an unobserved rescue menu before a known egg holder collapses.

    Three B attempts landing in dialogue are not evidence of an empty egg.
    Only a bound, worsening HP trade grants two extra finite episodes; each
    needs further HP loss. The visible menu still owns resource selection.
    """
    from ..os_layer.roster import run_identity
    rescue = cur.get('survival')
    if (not isinstance(rescue, dict)
            or cur.get('ally') in (None, NAME, 'しじんこう', 'しゅじんこう', 'だいじん')
            or cur.get('enemy') in chart.BOSSES.values()
            or cur.get('enemy') in reference.BOSS_GENERALS
            or cur.get('egg_battle') or mem.get('egg_battle') or cur.get('event_duel')
            or cur.get('card_summon_observed') or cur.get('card_flow') or cur.get('planned_cards')
            or cur.get('card_hp_unread') or cur.get('card_context_unclassified')
            or cur.get('resource_menu_observed') or cur.get('okunote_only_observed')
            or cur.get('independent') or cur.get('cards_selected')
            or rescue.get('egg_attempted') or rescue.get('egg_pending')
            or _thought_zero_egg_conservation(mem, cur) is not None
            or rescue.get('cards_checked') or rescue.get('cards_attempted')
            or rescue.get('conserving_melee')
            or (cur.get('hero_retreat') or {}).get('selected')
            or not _own_egg_positive(mem, cur) or _own_egg_empty(mem, cur)):
        return False
    identity = run_identity(mem.get('_run_identity'))
    hp, enemy, start, enemy_start = (cur.get(k) for k in
                                    ('ally_hp', 'enemy_hp', 'start_ally_hp', 'start_enemy_hp'))
    maximum, enemy_maximum = general_max_hp(cur.get('ally')), general_max_hp(cur.get('enemy'))
    scope = [identity, cur.get('ally'), cur.get('enemy'), start, enemy_start]
    if (identity is None or cur.get('melee_opening_scope') != scope
            or any(type(n) is not int or n <= 0 for n in
                   (hp, enemy, start, enemy_start, maximum, enemy_maximum))
            or not hp < start <= maximum or not enemy <= enemy_start <= enemy_maximum
            or hp >= enemy or hp * 3 > start * 2
            or hp * enemy_start >= enemy * start):
        return False
    opens, pending, ticks, episodes = (rescue.get(k, 0) for k in
        ('opens', 'pending_opens', 'menu_ticks', 'general_egg_rechecks'))
    last_hp = rescue.get('general_egg_recheck_hp')
    if (any(type(n) is not int for n in (opens, pending, ticks, episodes))
            or not 3 <= opens < 12 or pending != 3 or ticks != 0
            or not 0 <= episodes < GENERAL_EGG_REOPEN_LIMIT
            or (episodes > 0 and (type(last_hp) is not int or not hp < last_hp <= start))):
        return False
    rescue.update(general_egg_rechecks=episodes + 1, general_egg_recheck_hp=hp,
                  exhausted=False, egg_priority=True, opens=opens + 1,
                  pending_opens=1, menu_ticks=0)
    _record(mem, 'battle_general_egg_recheck', **_battle_labels(cur),
            general=cur.get('ally'), enemy=cur.get('enemy'),
            observed_metric={'ally_hp': hp, 'enemy_hp': enemy,
                             'ally_opening_hp': start, 'enemy_opening_hp': enemy_start,
                             'egg_uses': (mem.get('egg_uses') or {}).get(cur.get('ally')),
                             'episode': episodes + 1, 'limit': GENERAL_EGG_REOPEN_LIMIT,
                             'opens': opens + 1, 'menu_observed': False},
            reason='卵残数が正数の一般将軍が押し負けているため、開けなかった実メニューを有限回だけ再確認する')
    return True


HERO_SURVIVAL_REOPEN_LIMIT = 2    # extra unopened-menu episodes for a losing hero
RESCUE_REENTRY_LIMIT = HERO_SURVIVAL_REOPEN_LIMIT  # bounded summon-battle re-entry
RESCUE_REARM_LIMIT = HERO_SURVIVAL_REOPEN_LIMIT    # bounded re-arm after exhausted


def _hero_losing_melee(cur):
    """A hero melee the white trade itself proves we are losing.

    どうしの戦死はゲームオーバー（run全体の喪失）で、防衛戦には退却が無い。
    g749 08:37 どうし90 vs アテナ66（防衛戦・携行札なし・卵1）: the three
    opening B presses landed on the enemy's battle dialogue, so the resource
    menu never appeared; the hold budget then cut to ``power_mash`` and the
    hero died 54 -> 6 while アテナ's panel never left 66. The static
    combat×HP score still called the fight even (a measured 896 vs 1276 needs
    the soldiers), so the usable evidence is the measured trade: our HP pool
    has lost a third of its opening while the enemy's opening panel has not
    moved at all. 卵落・激突のリスクより、主人公の死亡のほうが重い。
    """
    if (cur.get('ally') != NAME or cur.get('egg_battle') or cur.get('card_flow')
            or cur.get('planned_cards') or cur.get('event_duel')):
        return False
    if (cur.get('enemy'), cur.get('ally'), cur.get('start_ally_hp'), cur.get('start_enemy_hp'), cur.get('step')) == (
            'だいじん', NAME, 90, 90, None):
        return False
    hp, enemy, start, enemy_start = (cur.get(k) for k in
                                     ('ally_hp', 'enemy_hp', 'start_ally_hp', 'start_enemy_hp'))
    if any(type(n) is not int or n <= 0 for n in (hp, enemy, start, enemy_start)):
        return False
    if hp < enemy and enemy >= enemy_start and hp * 3 <= start * 2:
        return True
    if not (hp < enemy and hp * 2 <= start):
        return False
    ally_lost = start - hp
    enemy_lost = max(0, enemy_start - enemy)
    return ally_lost > 0 and hp * enemy_lost <= enemy * ally_lost


def _melee_continuation_evidence(mem, cur, *, allow_card_state=False):
    """An ordinary general may conserve an overwhelming current advantage.

    A scoped opening need not be above 70% of maximum HP: that percentage
    alone does not erase a measured twofold advantage in remaining force.
    Once our HP falls, require actual enemy HP/troop progress as before.
    This is a remaining-force heuristic, never a promised win or egg loss.
    """
    from ..os_layer.roster import run_identity
    identity = run_identity(mem.get('_run_identity'))
    if not all(isinstance(cur.get(k), str) for k in ('ally', 'enemy')):
        return None
    opening = cur.get('melee_opening_scope')
    if (not isinstance(opening, list) or len(opening) != 5
            or run_identity(opening[0]) != identity):
        return None
    hp, enemy, start, enemy_start = (cur.get(k) for k in
                                    ('ally_hp', 'enemy_hp', 'start_ally_hp', 'start_enemy_hp'))
    maximum = general_max_hp(cur.get('ally'))
    enemy_maximum = general_max_hp(cur.get('enemy'))
    scope = [identity, cur.get('ally'), cur.get('enemy'), start, enemy_start]
    if (identity is None or cur.get('melee_opening_scope') != scope
            or cur.get('ally') in (NAME, 'しゅじんこう') or cur.get('enemy') in chart.BOSSES.values()
            or cur.get('egg_battle') or mem.get('egg_battle') or cur.get('event_duel') or cur.get('card_summon_observed')
            or cur.get('card_hp_unread') or cur.get('card_context_unclassified')
            or (not allow_card_state
                and (cur.get('card_flow') or cur.get('card_damage_rescue_needed')))
            or any(type(n) is not int or n <= 0 for n in
                   (hp, enemy, start, enemy_start, maximum, enemy_maximum))
            or not GENERAL_CRITICAL_RETREAT_HP < hp <= start <= maximum
            or not enemy <= enemy_start <= enemy_maximum):
        return None
    balance = _melee_balance(cur)
    values = [balance[k] for k in ('ally_force', 'enemy_force', 'ally_melee_score', 'enemy_melee_score')]
    if (balance['soldiers_current'] is not True
            or any(type(n) is not int or n <= 0 for n in values)
            or values[0] <= 2 * values[1] or values[2] <= 2 * values[3]):
        return None
    # Low general HP alone must not spend an egg when both measured troop
    # count and combat stat dominate. Keep the existing twofold total-force
    # and combat-score margins, and the critical-HP floor above.
    if hp <= enemy * 2 and not (
            cur['ally_soldiers'] > cur['enemy_soldiers']
            and balance['ally_combat'] > balance['enemy_combat']):
        return None
    opening_army = cur.get('melee_opening_army')
    army_known = (isinstance(opening_army, list) and len(opening_army) == 2
                  and all(type(n) is int and 0 <= n <= 6 for n in opening_army))
    soldier_progress = army_known and cur['enemy_soldiers'] < opening_army[1]
    if hp < start and enemy >= enemy_start and not soldier_progress:
        return None
    return {'rule': 'melee_finish_after_damage' if hp < start else 'melee_advantage_at_opening',
            'ally_hp': hp, 'enemy_hp': enemy,
            'ally_opening_hp': start, 'enemy_opening_hp': enemy_start,
            'opening_soldiers': list(opening_army) if army_known else None,
            'enemy_progress': ('hp' if enemy < enemy_start else
                               'soldiers' if soldier_progress else 'not_observed'),
            'ally_max_hp': maximum, **balance}


# High-value damage/rare cards worth keeping for a later dangerous fight. This
# is not a damage ranking: healing and cheap/setup cards keep their existing
# survival, egg-drop and chart rules.
CARD_ADVANTAGE_CONSERVE_CARDS = frozenset({
    'バルムンク', 'グルミー', 'ファバード', 'ハリケーン', 'ビッグウェイブ',
    'マグネガキン', 'リューキーシ', 'ドデカヘー', 'キャトルミュー',
})


def _card_advantage_conservation(mem, cur, card, *, gate=None):
    """Measured overwhelming melee evidence for conserving a strong card.

    The evidence is deliberately the same scoped, twofold remaining-force
    margin used for melee continuation. Unknown HP, soldiers, combat stats,
    bosses, summons, duels and critical survival stay fail-closed. Explicit
    egg capture/drop tactics and the owner-specified egg race still win.
    """
    if card not in CARD_ADVANTAGE_CONSERVE_CARDS or not isinstance(cur, dict):
        return None
    if any(type(cur.get(key)) is int and cur[key] <= 0
           for key in ('enemy_hp', 'ally_hp')):
        return None
    if isinstance(gate, dict) and (
            gate.get('egg_capture') or gate.get('egg_denial_lethal')
            or gate.get('role') in {'egg_capture_lethal', 'egg_drop_candidate_not_a_kill'}):
        return None
    if _egg_opening_lethal_base(mem, cur, card) is not None:
        return None                      # an egg holder it kills outright: at once
    if _critical_survival_needed(cur) or _dying_with_egg(mem, cur):
        return None
    if _egg_race_pressure(mem, cur):
        return None
    evidence = _melee_continuation_evidence(mem, cur, allow_card_state=True)
    if evidence is None:
        return None
    return {'card': card, **evidence}


def _healthy_melee_margin_evidence(mem, cur, *, allow_empty_egg=False):
    """A scoped, healthy advantage even under pessimistic unread troop bounds.

    A resource inspection is not evidence that an egg must be spent. Unknown
    CURRENT troops range from zero to six: credit us with the lower bound
    and the enemy with the upper bound, never store either as an observation.
    Require a 3:2 combat-weighted margin, healthy HP and no losing HP trade.
    These are conservative policy thresholds, not a damage/win prediction.
    """
    from ..os_layer.roster import run_identity
    identity = run_identity(mem.get('_run_identity'))
    if _enemy_transformed(mem, cur):
        return None
    ally, enemy_name = cur.get('ally'), cur.get('enemy')
    if identity is None or not all(isinstance(n, str) for n in (ally, enemy_name)):
        return None
    hp, enemy, start, enemy_start = (cur.get(k) for k in
                                    ('ally_hp', 'enemy_hp', 'start_ally_hp', 'start_enemy_hp'))
    maximum = general_max_hp('しゅじんこう' if ally == NAME else ally)
    enemy_maximum = general_max_hp(enemy_name)
    if (cur.get('melee_opening_scope') != [identity, ally, enemy_name, start, enemy_start]
            or cur.get('card_soldiers_current') is not True
            or cur.get('card_hp_unread') or cur.get('card_context_unclassified')
            or cur.get('egg_battle') or mem.get('egg_battle') or cur.get('event_duel') or cur.get('card_summon_observed')
            or enemy_name in chart.BOSSES.values() or enemy_name in reference.BOSS_GENERALS
            or cur.get('card_flow') or cur.get('planned_cards') or cur.get('card_damage_rescue_needed')
            or (not allow_empty_egg and _own_egg_empty(mem, cur))
            or any(type(n) is not int or n <= 0 for n in
                   (hp, enemy, start, enemy_start, maximum, enemy_maximum))
            or not GENERAL_CRITICAL_RETREAT_HP < hp <= start <= maximum
            or not enemy <= enemy_start <= enemy_maximum
            or hp <= enemy or hp * 10 <= maximum * BEHIND_EGG_RATIO_TENTHS):
        return None
    # A high starting score must not excuse a one-sided or losing live trade.
    if hp < start and (enemy >= enemy_start
                       or (start - hp) * enemy_start > (enemy_start - enemy) * start):
        return None
    ours, theirs = cur.get('ally_soldiers'), cur.get('enemy_soldiers')
    if any(n is not None and (type(n) is not int or not 0 <= n <= 6)
           for n in (ours, theirs)):
        return None
    balance = _melee_balance(cur)
    ac, ec = balance['ally_combat'], balance['enemy_combat']
    if any(type(n) is not int or not 1 <= n <= 15 for n in (ac, ec)):
        return None
    own_min, enemy_max = (ours if ours is not None else 0), (theirs if theirs is not None else 6)
    own_force, enemy_force = hp + 10 * own_min, enemy + 10 * enemy_max
    own_score, enemy_score = own_force * ac, enemy_force * ec
    if (own_force * 10 <= enemy_force * BEHIND_EGG_RATIO_TENTHS
            or own_score * 2 <= enemy_score * 3):
        return None
    return {'rule': 'healthy_melee_margin', 'ally_hp': hp, 'enemy_hp': enemy,
            'ally_max_hp': maximum, 'ally_opening_hp': start, 'enemy_opening_hp': enemy_start,
            'soldiers_observed': [ours, theirs], 'ally_soldiers_min': own_min,
            'enemy_soldiers_max': enemy_max, 'ally_force_min': own_force,
            'enemy_force_max': enemy_force, 'ally_melee_score_min': own_score,
            'enemy_melee_score_max': enemy_score, 'score_margin': [3, 2],
            'army_basis': 'observed' if ours is not None and theirs is not None else 'pessimistic_bounds'}


def _enemy_transformed(mem, cur):
    """Detect that the enemy used an egg / transformed during this battle.

    The opening melee scope pins the enemy name and HP. A different enemy
    name, an enemy HP that recovered above its opening watermark, or a
    recorded transform observation means the opening conservation premise no
    longer applies.
    """
    if not isinstance(cur, dict):
        return False
    if cur.get('enemy_transform_observed') is True:
        return True
    scope = cur.get('melee_opening_scope')
    if isinstance(scope, (list, tuple)) and len(scope) >= 5:
        opening_enemy = scope[2]
        opening_enemy_hp = scope[4]
        enemy = cur.get('enemy')
        enemy_hp = cur.get('enemy_hp')
        if (isinstance(enemy, str) and isinstance(opening_enemy, str)
                and enemy != opening_enemy):
            return True
        if (type(enemy_hp) is int and type(opening_enemy_hp) is int
                and enemy_hp > opening_enemy_hp):
            return True
    return False


def _stale_army_melee_hold(mem, cur):
    """Last-observed evidence that melee is still the better first move.

    The live battle panel can be covered by the rescue/clash menu, so the
    current-HP/soldiers markers go unread even though the last panel was
    healthy and clearly ahead. Troops only decrease inside a battle, so the
    last counts are upper bounds: credit us with none and the enemy with its
    last observed total. This only delays the egg by one melee observation;
    the caller bounds how often it may do so, and it never licences the
    hero's last egg without a doubled margin.
    """
    from ..os_layer.roster import run_identity
    identity = run_identity(mem.get('_run_identity'))
    if _enemy_transformed(mem, cur):
        return None
    ally, enemy_name = cur.get('ally'), cur.get('enemy')
    if identity is None or not all(isinstance(n, str) for n in (ally, enemy_name)):
        return None
    # Only the stale case: a current panel has its own stricter rules.
    if not (cur.get('card_soldiers_current') is not True or cur.get('card_hp_unread')
            or cur.get('card_context_unclassified')):
        return None
    hp, enemy, start, enemy_start = (cur.get(k) for k in
                                    ('ally_hp', 'enemy_hp', 'start_ally_hp', 'start_enemy_hp'))
    maximum = general_max_hp('しゅじんこう' if ally == NAME else ally)
    enemy_maximum = general_max_hp(enemy_name)
    ours, theirs = cur.get('ally_soldiers'), cur.get('enemy_soldiers')
    if (cur.get('melee_opening_scope') != [identity, ally, enemy_name, start, enemy_start]
            or cur.get('egg_battle') or mem.get('egg_battle') or cur.get('event_duel') or cur.get('card_summon_observed')
            or enemy_name in chart.BOSSES.values() or enemy_name in reference.BOSS_GENERALS
            or cur.get('card_flow') or cur.get('planned_cards') or cur.get('card_damage_rescue_needed')
            or _own_egg_empty(mem, cur)
            or any(type(n) is not int or not 0 <= n <= 6 for n in (ours, theirs))
            or any(type(n) is not int or n <= 0 for n in
                   (hp, enemy, start, enemy_start, maximum, enemy_maximum))
            or not GENERAL_CRITICAL_RETREAT_HP < hp <= start <= maximum
            or not enemy <= enemy_start <= enemy_maximum
            or hp <= enemy or hp * 10 <= maximum * BEHIND_EGG_RATIO_TENTHS):
        return None
    if hp < start and (enemy >= enemy_start
                       or (start - hp) * enemy_start > (enemy_start - enemy) * start):
        return None
    balance = _melee_balance(cur)
    ac, ec = balance['ally_combat'], balance['enemy_combat']
    if any(type(n) is not int or not 1 <= n <= 15 for n in (ac, ec)):
        return None
    own_force, enemy_force = hp, enemy + 10 * theirs
    own_score, enemy_score = own_force * ac, enemy_force * ec
    if own_force * 10 <= enemy_force * BEHIND_EGG_RATIO_TENTHS or own_score <= enemy_score:
        return None
    if ally == NAME and not (hp > 2 * enemy_force and own_score > 2 * enemy_score):
        return None
    return {'rule': 'stale_army_melee_hold', 'ally_hp': hp, 'enemy_hp': enemy,
            'ally_max_hp': maximum, 'ally_opening_hp': start, 'enemy_opening_hp': enemy_start,
            'soldiers_last': [ours, theirs], 'ally_soldiers_min': 0,
            'enemy_soldiers_max': theirs, 'ally_force_min': own_force,
            'enemy_force_max': enemy_force, 'ally_melee_score_min': own_score,
            'enemy_melee_score_max': enemy_score, 'army_basis': 'stale_upper_bounds'}


HP_ONLY_MARGIN_NUM, HP_ONLY_MARGIN_DEN = 3, 2    # own score at least 1.5x the enemy's


def _hp_only_clear_margin(mem, cur):
    """Keep the egg when the HP-and-combat comparison is clearly ours, armies unread.

    Owner 2026-11-05: 有利なのに卵を無駄に使ってしまう. g1133 23:23:22 ヘスティア
    (HP 25/25, combat 9) against ヘーゼル (HP 33, combat 4) spent the egg at the
    pre-clash check: the soldier counts were unread (``card_soldiers_current``
    False), every conservation rule needs them, so the egg went although the
    score was 225 to 132. With both armies unread the comparison is HP only on
    both sides (``_melee_balance`` credits nobody), a fair estimate; a clear 1.5x
    margin with a healthy general keeps the melee. Nothing is spent for good:
    the survival menu re-asks on every ordinary panel, so an HP loss, a read
    army or a summon takes the egg back at once. Strong generals, the hero,
    wounded generals and unread HP keep the old behaviour.
    """
    if (cur.get('card_hp_unread') or cur.get('card_context_unclassified')
            or cur.get('ally') in (NAME, 'しゅじんこう')):
        return None
    hp, enemy = cur.get('ally_hp'), cur.get('enemy_hp')
    maximum = max((n for n in (general_max_hp(cur.get('ally')), cur.get('ref_ally_hp'),
                               cur.get('start_ally_hp')) if type(n) is int and n > 0),
                  default=None)
    balance = _melee_balance(cur)
    ac, ec = balance['ally_combat'], balance['enemy_combat']
    if (any(type(n) is not int or n <= 0 for n in (hp, enemy, maximum, ac, ec))
            or hp > maximum or hp * 10 <= maximum * BEHIND_EGG_RATIO_TENTHS
            or hp <= GENERAL_CRITICAL_RETREAT_HP):
        return None
    strong, _ = _strong_enemy(mem, cur)
    if strong:
        return None
    own, theirs = hp * ac, enemy * ec
    if own * HP_ONLY_MARGIN_DEN < theirs * HP_ONLY_MARGIN_NUM:
        return None
    return {'rule': 'hp_only_clear_margin', 'ally_hp': hp, 'ally_max_hp': maximum,
            'enemy_hp': enemy, 'ally_combat': ac, 'enemy_combat': ec,
            'ally_melee_score': own, 'enemy_melee_score': theirs,
            'army_basis': 'unread_both_sides_hp_only'}


def _melee_winning_for_okunote(mem, cur):
    """Measured clear melee superiority that makes an optional okunote wasteful.

    The egg-conservation evidence deliberately treats an observed empty egg as
    unusable evidence.  Okunote conservation needs the same melee comparison
    without that egg-owner premise: an eggless general that is already winning
    must finish by melee rather than pay the self-damage lottery.  Summon,
    boss, event, card-flow and unread/unclassified panels stay fail-closed.
    """
    if not isinstance(mem, dict) or not isinstance(cur, dict):
        return None
    if (cur.get('egg_battle') or mem.get('egg_battle') or cur.get('event_duel')
            or cur.get('card_summon_observed') or cur.get('enemy_summon_observed')
            or cur.get('enemy') in chart.BOSSES.values()
            or cur.get('enemy') in reference.BOSS_GENERALS
            or cur.get('card_flow') or cur.get('card_damage_rescue_needed')
            or cur.get('card_hp_unread') or cur.get('card_context_unclassified')):
        return None
    evidence = (_healthy_melee_margin_evidence(mem, cur, allow_empty_egg=True)
                or _melee_continuation_evidence(mem, cur))
    balance = _melee_balance(cur)
    if evidence is not None:
        return {'rule': 'okunote_melee_winning', 'evidence': evidence,
                'melee_balance': balance}
    if cur.get('card_soldiers_current') is not True:
        return None
    hp, enemy = cur.get('ally_hp'), cur.get('enemy_hp')
    own, theirs = balance.get('ally_melee_score'), balance.get('enemy_melee_score')
    if (any(type(n) is not int or n <= 0 for n in (hp, enemy, own, theirs))
            or hp <= enemy or own <= theirs * 3):
        return None
    return {'rule': 'okunote_melee_winning', 'evidence': {
                'rule': 'current_measured_melee_margin', 'ally_hp': hp,
                'enemy_hp': enemy, 'ally_melee_score': own,
                'enemy_melee_score': theirs, 'score_margin': [3, 1]},
            'melee_balance': balance}


def _melee_not_losing_for_okunote(mem, cur):
    """The strict winning evidence, or a fully measured non-losing melee.

    The broader non-losing result is only a gate for healthy generals whose HP
    is already above the worst self-damage.  It never justifies opening or
    redraw preemption by itself.
    """
    winning = _melee_winning_for_okunote(mem, cur)
    if winning is not None:
        return winning
    if not isinstance(mem, dict) or not isinstance(cur, dict):
        return None
    if (cur.get('egg_battle') or mem.get('egg_battle') or cur.get('event_duel')
            or cur.get('card_summon_observed') or cur.get('enemy_summon_observed')
            or cur.get('enemy') in chart.BOSSES.values()
            or cur.get('enemy') in reference.BOSS_GENERALS
            or cur.get('card_flow') or cur.get('card_damage_rescue_needed')
            or cur.get('card_hp_unread') or cur.get('card_context_unclassified')
            or cur.get('card_soldiers_current') is not True):
        return None
    hp, enemy = cur.get('ally_hp'), cur.get('enemy_hp')
    balance = _melee_balance(cur)
    own, theirs = balance.get('ally_melee_score'), balance.get('enemy_melee_score')
    if (any(type(n) is not int or n <= 0 for n in (hp, enemy, own, theirs))
            or hp < enemy or own < theirs):
        return None
    return {'rule': 'okunote_melee_not_losing', 'evidence': {
                'rule': 'current_measured_melee_not_losing', 'ally_hp': hp,
                'enemy_hp': enemy, 'ally_melee_score': own,
                'enemy_melee_score': theirs},
            'melee_balance': balance}


def _single_digit_eggless_melee_finish(mem, cur):
    """Measured ordinary-general melee finish against an eggless one-digit enemy.

    The panel egg silhouette is the primary evidence: a measured missing egg
    means the enemy cannot transform (unused, spent or broken).  When that
    row is unread, only static ``has_egg is False`` is safe enough.  Enemy
    soldiers either must already be gone, or the current army-inclusive force
    comparison must preserve the same HP lead and ratio.  Every unknown stays
    fail-closed.
    """
    if not isinstance(mem, dict) or not isinstance(cur, dict):
        return None
    enemy = cur.get('enemy')
    if (not isinstance(enemy, str) or not enemy
            or _boss_battle(cur)
            or enemy in chart.BOSSES.values()
            or enemy in reference.BOSS_GENERALS
            or cur.get('egg_battle') or mem.get('egg_battle')
            or cur.get('event_duel') or cur.get('card_summon_observed')
            or cur.get('enemy_summon_observed') or _enemy_transformed(mem, cur)
            or cur.get('card_hp_unread') or cur.get('card_context_unclassified')
            or _critical_survival_needed(cur)):
        return None
    ally_hp, enemy_hp = cur.get('ally_hp'), cur.get('enemy_hp')
    if not (type(enemy_hp) is int and 1 <= enemy_hp <= SINGLE_DIGIT_ENEMY_HP_MAX):
        return None
    panel_egg = cur.get('enemy_panel_egg_seen')
    if panel_egg is True:
        return None
    egg_basis = 'panel_absent'
    if panel_egg is not False:
        if enemy_egg_triggers(enemy).has_egg is not False:
            return None
        egg_basis = 'static_eggless'
    if not (type(ally_hp) is int and ally_hp > GENERAL_CRITICAL_RETREAT_HP):
        return None
    if (cur.get('ally') in (NAME, 'しゅじんこう') and _hero_losing_melee(cur)):
        return None
    hp_margin = {'ally_hp_lead': ally_hp - enemy_hp,
                 'ally_hp_ratio': [ally_hp, enemy_hp]}
    if not (ally_hp - enemy_hp >= SINGLE_DIGIT_MELEE_MIN_HP_LEAD
            and ally_hp >= enemy_hp * SINGLE_DIGIT_MELEE_MIN_HP_RATIO):
        return None
    ally_soldiers, enemy_soldiers = cur.get('ally_soldiers'), cur.get('enemy_soldiers')
    army_basis = 'enemy_soldiers_zero'
    ally_force, enemy_force = ally_hp, enemy_hp
    if enemy_soldiers is None:
        return None
    if type(enemy_soldiers) is not int or not 0 <= enemy_soldiers <= 6:
        return None
    if enemy_soldiers:
        if (cur.get('card_soldiers_current') is not True
                or type(ally_soldiers) is not int or not 0 <= ally_soldiers <= 6):
            return None
        ally_force = ally_hp + 10 * ally_soldiers
        enemy_force = enemy_hp + 10 * enemy_soldiers
        if not (ally_force - enemy_force >= SINGLE_DIGIT_MELEE_MIN_HP_LEAD
                and ally_force >= enemy_force * SINGLE_DIGIT_MELEE_MIN_HP_RATIO):
            return None
        army_basis = 'current_force_with_soldiers'
    return {'rule': 'single_digit_eggless_melee_finish',
            'ally_hp': ally_hp, 'enemy_hp': enemy_hp,
            'enemy_egg_basis': egg_basis,
            'ally_soldiers': ally_soldiers, 'enemy_soldiers': enemy_soldiers,
            'ally_force': ally_force, 'enemy_force': enemy_force,
            'force_lead': ally_force - enemy_force,
            'min_hp_lead': SINGLE_DIGIT_MELEE_MIN_HP_LEAD,
            'min_hp_ratio': SINGLE_DIGIT_MELEE_MIN_HP_RATIO,
            'army_basis': army_basis, **hp_margin}


def _copycat_egg_hold(mem, cur):
    """Evidence for not summoning before a まねっこエッグ holder has.

    まねっこ copies the summon on the other side, and with nothing to copy it
    only yields ランプキン. Owner 2026-12-22: 卵を使わず白兵で倒す。相手が先に
    使えばランプキンなので、出てから叩く。Live 2026-12-22 20:36: チコリ's
    サマカンテ was copied at HP1143 and the lost fight took five minutes.
    This holds on defense too, and for a frail holder; a critical general
    still uses the egg, because the menu offers no おくのて while it is usable.
    """
    if not isinstance(mem, dict) or not isinstance(cur, dict):
        return None
    stats = reference.GENERAL_STATS.get(cur.get('enemy'))
    if (stats is None or stats[3] != 'まねっこ'
            or _critical_survival_needed(cur) or _enemy_transformed(mem, cur)
            or cur.get('egg_battle') or mem.get('egg_battle') or cur.get('event_duel')
            or cur.get('egg_selected') or cur.get('egg_summon_seen') or cur.get('ally_egg_summoned')
            or cur.get('card_summon_observed') or cur.get('enemy_summon_observed')
            or _own_egg_empty(mem, cur)):
        return None
    return {'rule': 'enemy_copycat_egg', 'enemy': cur.get('enemy'),
            'critical_hp_ceiling': GENERAL_CRITICAL_RETREAT_HP}


def _thought_zero_egg_conservation(mem, cur):
    """Evidence for holding our egg against a roster thought-zero enemy.

    Thought zero has no voluntary enemy egg trigger.  The owner-directed
    contract is therefore stricter than the generic melee conservation rule:
    do not spend our egg merely because the melee is unfavorable; keep it
    until the actor is actually dying/critical.  Player-castle defense is
    excluded because every attacker there uses the thought-one override, and
    summon/transform/boss contexts keep their own resource rules.
    """
    if not isinstance(mem, dict) or not isinstance(cur, dict):
        return None
    copycat = _copycat_egg_hold(mem, cur)
    if copycat is not None:
        return {**copycat, 'thought': 0}
    if (cur.get('side') == 'defense'
            or _critical_survival_needed(cur)
            or _enemy_transformed(mem, cur)
            or cur.get('egg_battle') or mem.get('egg_battle') or cur.get('event_duel')
            or cur.get('egg_selected') or cur.get('egg_summon_seen') or cur.get('ally_egg_summoned')
            or cur.get('card_summon_observed') or cur.get('enemy_summon_observed')
            or cur.get('enemy') in chart.BOSSES.values()
            or cur.get('enemy') in reference.BOSS_GENERALS):
        return None
    enemy = cur.get('enemy')
    entry = GENERAL_EGGS.get(enemy)
    if entry is None or entry[1] != 0:
        return None
    return {'rule': 'enemy_thought_zero', 'enemy': enemy, 'thought': 0,
            'critical_hp_ceiling': GENERAL_CRITICAL_RETREAT_HP}


def _hold_melee_egg(mem, cur, labels):
    """Preserve a healthy advantage or a scoped, overwhelming ordinary melee.

    Compare current HP pools weighted by each named general's combat stat.
    Unknown/old counts or stats do not prove advantage; summons/critical HP win.
    """
    if (_enemy_transformed(mem, cur)
            or _critical_survival_needed(cur)
            or _own_egg_empty(mem, cur)
            or cur.get('egg_battle') or mem.get('egg_battle') or cur.get('event_duel')
            or cur.get('card_summon_observed')
            or cur.get('enemy') in chart.BOSSES.values()
            or cur.get('enemy') in reference.BOSS_GENERALS):
        return False
    thought_zero = _thought_zero_egg_conservation(mem, cur)
    if (thought_zero is not None
            and (thought_zero['rule'] == 'enemy_copycat_egg'
                 or not _fragile_low_max_hp_egg_risk(cur))):
        # Do not proactively open only for this egg (see _opening_resource_menu),
        # but once a fragile low-max-HP holder's own survival trigger has opened
        # the menu, closing it again as "not yet critical" wastes the one rescue
        # window that trigger was created to use.
        return True
    if _single_digit_eggless_melee_finish(mem, cur) is not None:
        return True
    if (cur.get('card_soldiers_current') is not True
            or cur.get('card_hp_unread') or cur.get('card_context_unclassified')):
        # The live panel is covered: the last observed counts are upper
        # bounds, so only the conservative stale evidence may hold the egg.
        return (_stale_army_melee_hold(mem, cur) is not None
                or _hp_only_clear_margin(mem, cur) is not None)
    if _healthy_melee_margin_evidence(mem, cur) is not None:
        return True
    continuation = _melee_continuation_evidence(mem, cur)
    if continuation is not None:
        return True
    if _fragile_low_max_hp_egg_risk(cur):
        return False  # generic hp*combat comfort is not enough for a 27HP egg holder
    hp, enemy = cur.get('ally_hp'), cur.get('enemy_hp')
    ours, theirs = cur.get('ally_soldiers'), cur.get('enemy_soldiers')
    maximum = max((n for n in (general_max_hp('しゅじんこう' if cur.get('ally') == NAME
                                             else cur.get('ally')),
                              cur.get('ref_ally_hp'), cur.get('start_ally_hp'))
                   if type(n) is int and n > 0), default=None)
    balance = _melee_balance(cur)
    scores = balance['ally_melee_score'], balance['enemy_melee_score']
    healthy = (all(type(n) is int and n > 0 for n in (hp, enemy, maximum, *scores))
            and all(type(n) is int and 0 <= n <= 6 for n in (ours, theirs))
            and hp * 10 > maximum * BEHIND_EGG_RATIO_TENTHS
            and (hp + 10 * ours) * 10 > (enemy + 10 * theirs) * BEHIND_EGG_RATIO_TENTHS
            and scores[0] > scores[1])
    if 'きりふだ' not in labels and cur.get('ally') in (NAME, 'しゅじんこう'):
        # No cards is not itself a reason to spend the hero's last egg.
        # Keep his full-health/game-over protection and demand a larger
        # current margin than for an ordinary healthy general.
        return (healthy and hp <= maximum and hp > enemy * 2
                and hp + 10 * ours > 2 * (enemy + 10 * theirs)
                and scores[0] > 2 * scores[1]
                and not cur.get('card_flow') and not cur.get('card_damage_rescue_needed')
                and not _hero_losing_melee(cur))
    return healthy


def _conserved_army_recheck_available(mem, cur):
    """Whether the bounded unread-army reobservation may apply, without consuming it."""
    from ..os_layer.roster import run_identity
    rescue = cur.get('survival') or {}
    identity = run_identity(mem.get('_run_identity'))
    hp, enemy = cur.get('ally_hp'), cur.get('enemy_hp')
    maximum = general_max_hp('しゅじんこう' if cur.get('ally') == NAME else cur.get('ally'))
    balance = _melee_balance(cur)
    ac, ec = balance.get('ally_combat'), balance.get('enemy_combat')
    if (identity is None or rescue.get('conserving_melee') is not True
            or rescue.get('exhausted') or rescue.get('egg_attempted')
            or _critical_survival_needed(cur) or _own_egg_empty(mem, cur)
            or cur.get('card_flow') or cur.get('command_open_pending')
            or cur.get('card_damage_rescue_needed')
            or cur.get('card_hp_unread') or cur.get('card_context_unclassified')
            or cur.get('egg_battle') or mem.get('egg_battle') or cur.get('event_duel') or cur.get('card_summon_observed')
            or cur.get('card_soldiers_current') is not True
            or any(cur.get(k) is not None and
                   (type(cur.get(k)) is not int or not 0 <= cur[k] <= 6)
                   for k in ('ally_soldiers', 'enemy_soldiers'))
            or all(type(cur.get(k)) is int for k in ('ally_soldiers', 'enemy_soldiers'))
            or any(type(n) is not int or n <= 0 for n in (hp, enemy, maximum, ac, ec))
            or hp > maximum or hp * 10 <= maximum * BEHIND_EGG_RATIO_TENTHS
            or hp * ac <= enemy * ec):
        return False
    scope = [identity, cur.get('ally'), cur.get('enemy'),
             cur.get('start_ally_hp'), cur.get('start_enemy_hp')]
    claim = cur.get('conserved_army_recheck')
    return (claim is None or (isinstance(claim, dict) and claim.get('scope') == scope
            and type(claim.get('observations')) is int
            and 0 <= claim['observations'] < 2))


def _conserved_army_recheck(mem, cur):
    """Briefly reobserve unread troops after a real healthy conservation menu.

    g745 Coco/Semillon1436 conserved; 1446's clipped army invalidated both
    counts and immediately reopened the egg. This grants two observations
    per battle, not stale troop counts or permission to continue melee.
    HP danger, a summon, a pending tactic or a spent egg bypasses the wait.
    """
    from ..os_layer.roster import run_identity
    identity = run_identity(mem.get('_run_identity'))
    scope = [identity, cur.get('ally'), cur.get('enemy'),
             cur.get('start_ally_hp'), cur.get('start_enemy_hp')]
    claim = cur.get('conserved_army_recheck')
    if not _conserved_army_recheck_available(mem, cur):
        if claim is not None and (not isinstance(claim, dict) or claim.get('scope') != scope
                                  or type(claim.get('observations')) is not int
                                  or not 0 <= claim['observations'] < 2):
            cur['conserved_army_recheck'] = {'scope': scope, 'observations': 2}
        return False
    if claim is None:
        claim = cur['conserved_army_recheck'] = {'scope': scope, 'observations': 0}
    claim['observations'] += 1
    return True

def _retreat_immediate_loss(cur):
    """Ally HP in the immediate-loss band: no card wait or spend detour (#4999).

    One melee contact has removed ≥10 HP in a single observation (g460),
    so at or below RETREAT_RESOURCE_FLOOR_HP the next contact is almost
    certainly lethal and only the retreat itself (and the egg's transform,
    which is survival not spending) is still worth the frames.
    """
    hp = cur.get('ally_hp')
    return type(hp) is int and 0 < hp <= RETREAT_RESOURCE_FLOOR_HP


def _retreat_remaining_cards(cur):
    """Selected cards with no confirmed use — the audit's remaining list.

    Unclassified selections stay in the remainder: an unconfirmed use is
    not a receipt (month_audit._remaining_cards applies the same rule).

    Owner decision 2026-11-23 (#5117): a card the live list proved missing
    (`battle_card_missing`) is not carried, so it is not a remaining resource.
    Counting it asked the bot to spend a card that was not there and made the
    audit file "left card behind" for a card the inventory no longer held.
    """
    missing = {card for card in (cur.get('cards_missing') or ())
               if isinstance(card, str)}
    used = [card for card in (cur.get('cards_used') or ()) if isinstance(card, str)]
    remaining = []
    for card in _card_selection_copy_entries(cur):
        if card in used:
            used.remove(card)
        elif card not in missing:
            remaining.append(card)
    return remaining


# Owner decision 2026-11-23 (#5101): a retreat that leaves a usable card
# behind is not the desired outcome even when it is the designed bound. A card
# is re-selected until this many spend attempts have failed; only then may the
# retreat row be taken (the immediate-loss floor still wins at any count).
CARD_SPEND_ATTEMPT_LIMIT = 3


def _card_spend_attempts(cur):
    """Spend attempts made per card (legacy list counts as one attempt)."""
    attempts = {}
    for card in cur.get('cards_spend_retry') or ():
        if isinstance(card, str):
            attempts[card] = max(attempts.get(card, 0), 1)
    stored = cur.get('cards_spend_attempts')
    if isinstance(stored, dict):
        for card, count in stored.items():
            if isinstance(card, str) and type(count) is int:
                attempts[card] = max(attempts.get(card, 0), count)
    return attempts


def _note_card_spend_attempt(cur, card):
    attempts = dict(cur.get('cards_spend_attempts') or {})
    attempts[card] = int(attempts.get(card, 0)) + 1
    cur['cards_spend_attempts'] = attempts
    # cards_spend_retry stays as the "was re-selected" receipt the audit reads.
    legacy = cur.setdefault('cards_spend_retry', [])
    if card not in legacy:
        legacy.append(card)


def _card_selection_copy_entries(cur, *, legacy_retry_attempts=False):
    """Selection actions collapsed to the distinct-copy episodes they prove.

    ``cards_selected`` is an action ledger, not an inventory count. A bounded
    retry deliberately selects the same unconfirmed physical card again, so
    that repeated action must not mint another remaining copy. New states mark
    the exact re-selection in ``cards_retry_selected``. The legacy spend-attempt
    count is only for post-battle audit compatibility: during live play it can
    precede the re-selection input, so it must not consume an untouched copy.
    At least one selection for a name always remains: a retry count can
    collapse duplicate actions but cannot erase the first copy.
    """
    cur = cur if isinstance(cur, dict) else {}
    selected = [card for card in (cur.get('cards_selected') or ())
                if isinstance(card, str)]
    counts = Counter(selected)
    retry_counts = Counter(card for card in (cur.get('cards_retry_selected') or ())
                           if isinstance(card, str))
    if legacy_retry_attempts:
        for card, count in _card_spend_attempts(cur).items():
            if count > 0:
                retry_counts[card] = max(retry_counts.get(card, 0), count)
    keep = {}
    for card, count in counts.items():
        retries = min(retry_counts.get(card, 0), max(0, count - 1))
        keep[card] = count - retries
    emitted = Counter()
    entries = []
    for card in selected:
        if emitted[card] < keep.get(card, 0):
            entries.append(card)
            emitted[card] += 1
    return entries


def _retreat_cards_to_spend(cur):
    """Remaining cards that still have a spend path before the retreat row.

    A name is re-selected until CARD_SPEND_ATTEMPT_LIMIT attempts have been
    made, then the retreat may proceed; _retreat_immediate_loss still stops the
    detour at any attempt count, and the survival menu's own bounds
    (cards_checked, cards_exhausted, exhausted) cap it too.
    """
    rescue = cur.get('survival') or {}
    checks = int(rescue.get('cards_checked') or 0)
    over_check_limit = checks > 6 if _critical_survival_needed(cur) else checks >= CARD_SPEND_ATTEMPT_LIMIT
    if rescue.get('exhausted') or rescue.get('cards_exhausted') or over_check_limit:
        return False
    attempts = _card_spend_attempts(cur)
    return any(attempts.get(card, 0) < CARD_SPEND_ATTEMPT_LIMIT
               for card in _retreat_remaining_cards(cur))


def _critical_safe_card(mem, cur, rescue, *, for_retreat=False):
    # Only the observed list, not a chart kit, licenses delaying an active
    # egg for a heal/proven finishing blow. Selection is still not a use.
    # The bounded-failure guards apply to every card: a stale inventory
    # must not suppress retreat indefinitely.
    if for_retreat and (rescue.get('cards_checked', 0) >= 3
            or rescue.get('cards_exhausted')
            or (rescue.get('exhausted') and rescue.get('critical_menu_recheck'))):
        return False
    names = rescue.get('listed_cards') or []
    for card in names:
        if (card not in SURVIVAL_CARDS or card in rescue.get('cards_attempted', [])
                or card in cur.get('cards_selected', [])):
            continue
        gate = _card_damage_gate(mem, cur, card, listed_cards=names)
        if not gate['allowed'] and not _card_refusal_retired(gate.get('role'), cur):
            continue
        # A proven finisher (or a needed heal) defers retreat at any HP:
        # the observed kill lands on this turn, before the enemy's next
        # hit (test_hanjuku_finish_before_retreat). The immediate-loss
        # floor below only cuts off the speculative spend-before-retreat
        # detour (#4999), never a confirmed kill.
        if (gate['role'] in ('single_card_lethal', 'egg_capture_lethal')
                or (gate['role'] == 'healing_not_a_kill' and _card_healing_needed(mem, cur))):
            return True
        if for_retreat:
            # docich#4999: before the retreat row, spend any unattempted
            # card the gate permits (lethal, damage, control, drop, heal) —
            # not only a proven finisher. A heal still needs a wound.
            # Below the immediate-loss floor the gamble stops and the
            # retreat proceeds (g460: the general died 24 -> 12 -> 0 while
            # waiting in card menus).
            if _retreat_immediate_loss(cur):
                continue
            if gate['role'] != 'healing_not_a_kill' or _card_healing_needed(mem, cur):
                return True
    return False


# Monthly duel events: 武芸者の挑戦 (「…ごあいてねがえぬか?」), はたしあい and
# 裏切り. Owner (2026-10-11): these fights barely used the blue gauge.
DUEL_EVENT_TOKENS = ('ごあいて', 'はたしあい', 'うらぎ', 'ぶげいしゃ', 'いっきうち')
DUEL_EVENT_WINDOW = 40          # observations (~60 s) from the event text to the battle


def _bind_event_duel(mem, cur):
    """A battle right after a duel event, outside any castle attack/defense.

    gcgx battle.html: ぶつかった際にバーが青くなるので、その間にAを連打すると
    踏ん張って前進しやすくなる. The egg-safe hold sends nothing at exactly that
    clash, so a duel held through its blue windows (owner 2026-10-11).
    """
    event = mem.get('duel_event')
    if (not isinstance(event, dict) or cur.get('side') or cur.get('castle')
            or int(mem.get('tick') or 0) - int(event.get('tick') or 0) > DUEL_EVENT_WINDOW):
        return
    cur['event_duel'] = True
    mem.pop('duel_event', None)
    _record(mem, 'battle_event_duel', **_battle_labels(cur),
            observed_metric={'event_text': event.get('text')},
            reason='月一イベントの一騎打ちのため、卵の激突保留をせず青ゲージでA連打する')


def _tactic_enemy_ok(tactic, enemy, cur):
    """A tactic applies to this enemy, or to the defender standing in for it."""
    if tactic.get('enemy') in (None, enemy):
        return True
    sub = cur.get('tactic_substitute') if isinstance(cur, dict) else None
    return bool(tactic.get('open') and isinstance(sub, dict)
                and sub.get('expected') == tactic.get('enemy') and sub.get('actual') == enemy)


def _bind_substitute_defender(mem, cur, b):
    """Apply a step's opening cards when another, at-least-as-strong general defends.

    g684 12:01: 1-C2 sends ココット (max 24) with ダイチスイム×2・ブラッキー for
    the chart's opening against タピオカ (50). ソーピニヨン (48) defended
    スペンソニア instead, the enemy-keyed tactic never matched, no card was
    used and ココット died 24->18->0. The kit (general damage 6+6+22, gcgx
    kirihuda) is the chart's answer to that matchup, not to the name.
    """
    step = cur.get('step')
    if not step or not b.enemy or type(b.enemy_hp) is not int or type(b.ally_hp) is not int:
        return
    tactics = [t for t in _tactics(mem, step) if t.get('step') == step]
    if any(t.get('enemy') in (None, b.enemy) for t in tactics):
        return
    expected = {t['enemy'] for t in tactics if t.get('open') and t.get('enemy')}
    # Only a clear mismatch (g684: 48 vs 24). A near-even substitute keeps
    # the egg-drop opener and melee (キッシュ 26 vs ココット 24).
    if len(expected) != 1 or b.enemy_hp * 2 < b.ally_hp * 3:
        return
    cur['tactic_substitute'] = {'expected': next(iter(expected)), 'actual': b.enemy}
    _record(mem, 'tactic_substitute_defender', **_battle_labels(cur), enemy=b.enemy, ally=b.ally,
            observed_metric={'expected': cur['tactic_substitute']['expected'],
                             'enemy_hp': b.enemy_hp, 'ally_hp': b.ally_hp},
            reason='チャート想定と別の将軍が守るが、HPが自軍の1.5倍以上のため同じ手順の開幕切り札を使う')


EGG_ATTEMPT_LIMIT = 2      # summon-menu selections per battle before melee resumes
# owner 2026-11-23 (#5143/#5144): a selection whose use was never confirmed is
# not proof the egg is unusable. When the general keeps losing HP after the
# failed selection, reopen the retry up to this hard cap (both bounds are small
# so a menu that ignores every input cannot loop).
EGG_ATTEMPT_HARD_LIMIT = 4


def _egg_attempt_spent(rescue, hp):
    """True when the counted egg-selection budget for this battle is spent."""
    attempts = rescue.get('egg_attempts', 0)
    if type(attempts) is not int or attempts < 0:
        attempts = EGG_ATTEMPT_HARD_LIMIT
    limit = EGG_ATTEMPT_LIMIT
    last_hp = rescue.get('egg_attempt_hp')
    if ((rescue.get('egg_summon_confirmed')
            or (type(last_hp) is int and type(hp) is int and hp < last_hp))
            and attempts < EGG_ATTEMPT_HARD_LIMIT):
        # The general lost more HP after the failed selection, or the menu was
        # proven to work by a real summon: the egg is still carried and the
        # earlier attempt proved nothing. One more bounded try.
        limit = EGG_ATTEMPT_HARD_LIMIT
    # A legacy flag without the counter means the menu was already used: only
    # the counted attempts (v726) may retry.
    return attempts >= limit or (rescue.get('egg_attempted') and not attempts)


def _egg_before_retreat(mem, cur, *, menu=False):
    """Inspect this actor's untried positive egg before fleeing ordinary melee.

    A count requests the menu; only its usable row licenses selection.
    Exhausted/failed attempts and summons keep the existing retreat route.
    """
    rescue = cur.get('survival') or {}
    # A real conservation menu already inspected the egg. Recheck current
    # strength before reopening it; danger cancels this permission.
    if (rescue.get('conserving_melee') is True
            and _hold_melee_egg(mem, cur, set(rescue.get('conserved_labels') or ()))):
        return False
    if (rescue.get('conserving_melee') is True
            and _conserved_army_recheck_available(mem, cur)):
        return False  # unread troops get their bounded reobservation before reopening the egg
    hp = cur.get('ally_hp')
    spent = _egg_attempt_spent(rescue, hp)
    return (not cur.get('egg_battle') and not cur.get('event_duel')
            and _thought_zero_egg_conservation(mem, cur) is None
            and _survival_needed(cur)
            # #4606: against an observed summon/large enemy the retreat must not
            # wait behind another probe of the same unreliable command box.
            and not _summon_class_enemy(cur)
            and (_critical_survival_needed(cur) or _ally_burst_danger(cur, hp)
                 or _dying_with_egg(mem, cur) or _continuous_attack_resource_check(cur)
                 or not cur.get('planned_cards'))
            and _own_egg_positive(mem, cur) and not _own_egg_empty(mem, cur)
            and not spent and not rescue.get('exhausted')
            and (menu or (int(rescue.get('opens') or 0) < 12
                          and int(rescue.get('pending_opens') or 0) < 3))
            and not (cur.get('hero_retreat') or {}).get('selected'))


def _egg_rescue_pending(cur):
    """Allow the one selected egg a bounded fade without toggling its menu."""
    rescue = cur.get('survival') or {}
    if not (rescue.get('egg_priority') and rescue.get('egg_pending')):
        return False
    if cur.get('ally_egg_lost'):
        rescue['egg_pending'] = False
        rescue.pop('egg_wait', None)
        return False
    rescue['egg_wait'] = int(rescue.get('egg_wait') or 0) + 1
    if rescue['egg_wait'] <= 3:
        return True
    rescue['egg_pending'] = False
    return False


def _monster_panel_enemy(cur):
    """The record itself opened on a summon/large-enemy panel (#4606).

    ``cur['enemy']`` holds the opponent panel's name, so a direct battle
    against a monster reads e.g. ドラゴンフライ/ランプキン/テュポーン there
    instead of a general's name (the ch11 panels whose command box then
    ignored every input). Only the ``MONSTER_SKILLS`` table discriminates:
    a large enemy absent from it is indistinguishable from an unread
    general, and a monster sharing a general's name (none today) would
    read as the general. Chapter bosses, boss generals/monsters and the
    season kings keep their own fight rules.
    """
    enemy = cur.get('enemy')
    if not isinstance(enemy, str) or enemy not in reference.MONSTER_SKILLS:
        return False
    if enemy in chart.BOSSES.values() or reference.is_boss_target(enemy):
        return False
    from ...hanjuku_map_sources import SEASON_KINGS
    return enemy not in SEASON_KINGS and general_max_hp(enemy) is None


def _summon_class_enemy(cur):
    """The observed opponent is a summon monster or large enemy (#4606).

    A record that opened on the monster panel reads its name into
    ``cur['enemy']``; a mid-battle summon keeps the general's name there
    while the monster panels latch ``enemy_summon_observed`` instead. The
    latch only proves a summon was seen, so it carries the egg_battle
    threshold; the panel itself is the "this kind of enemy" the issue
    avoids. Which panels freeze their command box cannot be discriminated
    from observations, so the whole class is treated as unplannable.
    """
    return (_monster_panel_enemy(cur)
            or cur.get('enemy_summon_observed') is True)


def _summon_enemy_hp(cur):
    """The live summon-class opponent's observed panel HP, or None.

    ``summon_enemy_hp`` records the enemy monster's own reading and an armed
    bait's ``monster_hp`` the observed one from the summon proof, while
    ``enemy_hp`` holds the general's; a record opened on the monster carries
    it in ``enemy_hp`` itself. The largest observed value decides so a stale
    pre-summon general HP cannot hide the live summon.
    """
    bait = cur.get('enemy_egg_bait')
    monster = (bait.get('monster_hp') if isinstance(bait, dict)
               and bait.get('phase') == 'summoned' else None)
    values = [v for v in (cur.get('enemy_hp'), cur.get('summon_enemy_hp'), monster)
              if type(v) is int and v > 0]
    return max(values, default=None)


def _default_retreat_needed(cur):
    """Any general's retreat threshold in an attack battle.

    The hero keeps his remembered full-strength reference; another general
    uses this battle's start HP (g460 16:11: ココット 24 vs タピオカ 50 spent
    the whole fight in card menus, fell 24->12->0 and died with no retreat).
    """
    if (cur.get('ally') and cur.get('egg_battle') and cur.get('egg_retreat_needed')
            and all(type(cur.get(k)) is int and cur[k] > 0
                    for k in ('ally_hp', 'enemy_hp', 'start_ally_hp'))):
        return True
    if not cur.get('ally') or not _survival_needed(cur):
        return False
    if _critical_survival_needed(cur):
        return True
    hp, enemy, start = (cur.get(k) for k in ('ally_hp', 'enemy_hp', 'start_ally_hp'))
    start_known = type(start) is int and start > 0
    ref = ((max(start, int(cur.get('ref_ally_hp') or 0)) if _is_hero_general(cur.get('ally')) else start)
           if start_known else None)
    rescue = cur.get('survival') or {}
    if ((((_unarmed_clash_risk(cur) or _unarmed_wall_risk(cur))
          and not cur.get('card_damage_rescue_needed'))
         or (cur.get('card_damage_rescue_needed') and _card_damage_probe_exhausted(cur)))
            and rescue.get('exhausted')
            and not rescue.get('cards_uncertain')
            and not (_healthy_melee_advantage(cur) or _pre_summon_hp_advantage(cur)
                    or _full_hp_melee_advantage(cur))):
        return True  # no observed rescue remains; retreat before the summon
    if cur.get('egg_battle') or _summon_class_enemy(cur):
        # An enemy summon we cannot answer (no egg left, no cards) is not a
        # winnable melee: retreat before the general dies (owner 2026-09-29;
        # g460 16:46: ヴィーナス 82 vs アルファルファ 38 summoned and killed
        # her while the bot chose こうげき and the retreat came too late).
        # #4606: compare the live summon HP, never the stale general reading;
        # the latches may be missing when the box froze before they were
        # written. A record that opened on the monster panel itself
        # (ドラゴンフライ/ランプキン/テュポーン) never had a winnable melee
        # plan, so any observed deficit retreats; a summon behind a general's
        # name keeps the existing half-pool threshold.
        threat = _summon_enemy_hp(cur) or enemy
        behind = hp < threat if _monster_panel_enemy(cur) else hp * 2 <= threat
        return hp <= GENERAL_CRITICAL_RETREAT_HP or behind or (type(ref) is int and hp * 2 <= ref)
    return hp <= GENERAL_CRITICAL_RETREAT_HP or (type(ref) is int and hp < enemy and hp * 4 <= ref)


def _hero_retreat_needed(cur):
    """Value-aware ordinary retreat with the existing special-case guards."""
    from .retreat import retreat_needed
    return retreat_needed(cur)


def _pre_summon_hp_advantage(cur):
    """Owner policy: a clear HP lead can keep melee after a resource probe.

    Reverse the existing 70%-HP disadvantage boundary. This is a willingness
    to continue before a summon, not a combat estimate or a promise of a win.
    Unknown armies stay unknown; no soldier count is needed or manufactured.
    """
    from .retreat import _resources_exhausted, _strength, retreat_profile, STRONG_RETREAT_HP

    profile, enemy_stats = retreat_profile(cur), _strength(cur.get('enemy'))
    if (profile['class'] in ('hero', 'unknown') or enemy_stats is None
            or cur.get('side') != 'attack'
            or cur.get('enemy') in chart.BOSSES.values()
            or cur.get('enemy') in reference.BOSS_GENERALS
            or cur.get('egg_battle') or cur.get('card_summon_observed')
            or cur.get('card_hp_unread') or cur.get('card_context_unclassified')
            or cur.get('card_damage_rescue_needed') or cur.get('event_duel')
            or (cur.get('hero_retreat') or {}).get('selected')
            or not _resources_exhausted(cur)):
        return False
    hp, enemy = cur.get('ally_hp'), cur.get('enemy_hp')
    floor = STRONG_RETREAT_HP if profile['class'] == 'strong' else GENERAL_CRITICAL_RETREAT_HP
    return (type(hp) is int and floor < hp <= profile['max_hp']
            and type(enemy) is int and 0 < enemy <= enemy_stats[0]
            and enemy * 10 <= hp * BEHIND_EGG_RATIO_TENTHS)


def _healthy_melee_advantage(cur):
    """A current ordinary panel can refute resource exhaustion as defeat.

    Do not use remembered HP alone, a monster panel, unknown soldiers or a
    hero's advantage to relax the hero's game-over protection.
    """
    if (_is_hero_general(cur.get('ally')) or cur.get('enemy') in chart.BOSSES.values()
            or cur.get('egg_battle') or cur.get('card_summon_observed')
            or cur.get('card_hp_unread') or cur.get('card_context_unclassified')
            or cur.get('card_soldiers_current') is not True):
        return False
    hp, enemy, start = (cur.get(k) for k in ('ally_hp', 'enemy_hp', 'start_ally_hp'))
    ours, theirs = cur.get('ally_soldiers'), cur.get('enemy_soldiers')
    balance = _melee_balance(cur)
    scores = balance['ally_melee_score'], balance['enemy_melee_score']
    return (all(type(n) is int and n > 0 for n in (hp, enemy, start, *scores))
            # The native g713 Zeus frame has seven silhouettes (the general
            # can be counted too). Keep its old bounded retreat guard, but
            # _melee_balance never credits a seven-count as seven soldiers.
            and all(type(n) is int and 0 <= n <= 7 for n in (ours, theirs))
            and hp + 10 * ours > 2 * (enemy + 10 * theirs)
            and scores[0] > 2 * scores[1]
            and hp > GENERAL_CRITICAL_RETREAT_HP
            and hp > enemy * 2 and hp * 10 > start * 7)


# Measured B-to-menu latency in production (g1059-g1075, n=47): median
# 1.9 s, p90 2.8 s, max 5.0 s; g1635 confirmed-menu episodes (n=21) had
# median 2.83 s and max 5.32 s. Two waits re-pressed B while the box was
# still sliding in and closed it: 34 of 81 openings failed and generals died
# with eggs and cards unused (g1075 ドンダム 28->2 HP, 2026-10-28). The
# screen can keep the full battle panel during that slide, so neither a
# readable panel nor continued melee damage proves the press was dropped.
# Wait out the measured latency plus a small margin before a retry; the
# count budget below is only for pending receipts written before issued_at
# existed.
COMMAND_OPEN_CONFIRM_SECONDS = 5.5
COMMAND_OPEN_WAITS = 4
COMMAND_OPEN_RETRIES = 2      # spaced re-sends of one unconfirmed menu-open B
COMMAND_OPEN_RETRY = 'command_open_retry'
COMMAND_OPEN_CRITICAL_MELEE = 'command_open_critical_melee'
COMMAND_OPEN_CRITICAL_HP_DROP = 8  # g1639#6773: the unrescued burst landed as 9/9/14
COMMAND_OPEN_CRITICAL_RETRY_SECONDS = 3.0


def _command_open_dying_egg(mem, cur, pending):
    if pending.get('owner') != 'survival':
        return False
    rescue = cur.get('survival')
    return bool(isinstance(rescue, dict)
                and not rescue.get('egg_pending')
                and not _egg_attempt_spent(rescue, cur.get('ally_hp'))
                and _dying_with_egg(mem, cur)
                and _own_egg_positive(mem, cur) and not _own_egg_empty(mem, cur))


def _command_open_critical_egg_melee(mem, cur, pending):
    if pending.get('owner') != 'survival':
        return False, 0, 0
    rescue = cur.get('survival')
    if (not isinstance(rescue, dict) or rescue.get('egg_priority') is not True
            or rescue.get('egg_pending')
            or _egg_attempt_spent(rescue, cur.get('ally_hp'))
            or not _own_egg_positive(mem, cur) or _own_egg_empty(mem, cur)):
        return False, 0, 0
    hp = cur.get('ally_hp')
    opened_hp = pending.get('ally_hp')
    fresh_damage = (type(hp) is int and type(opened_hp) is int
                    and 0 < hp < opened_hp)
    hp_since_open = opened_hp - hp if fresh_damage else 0
    if fresh_damage:
        drop = cur.get('last_ally_hp_drop')
        if type(drop) is int and drop >= COMMAND_OPEN_CRITICAL_HP_DROP:
            pending['critical_hp_drop'] = max(int(pending.get('critical_hp_drop') or 0), drop)
        # Chip damage below the single-hit threshold still empties the pool
        # inside one 5.5s window (loss-corpus survey 2026-12-14: survival
        # opens waited inputless through repeated sub-8 hits).  Mirror the
        # retreat owner's cumulative latch.
        if hp_since_open >= COMMAND_OPEN_CRITICAL_HP_DROP:
            pending['critical_cumulative_drop'] = True
        if hp <= RETREAT_RESOURCE_FLOOR_HP:
            pending['critical_hp_floor'] = True
    opened_enemy = pending.get('enemy_hp')
    if type(opened_hp) is int and type(opened_enemy) is int and 0 < opened_hp <= GENERAL_CRITICAL_RETREAT_HP:
        opening_probe = dict(cur)
        opening_probe.update(ally_hp=opened_hp, enemy_hp=opened_enemy)
        if _dying_with_egg(mem, opening_probe):
            pending['critical_opening_hp'] = True
    critical = bool(pending.get('critical_hp_drop') or pending.get('critical_cumulative_drop')
                    or pending.get('critical_hp_floor') or pending.get('critical_opening_hp'))
    return critical, hp_since_open, int(pending.get('critical_hp_drop') or 0)


def _command_open_critical_melee(mem, cur, pending):
    """Retreat opens have no egg-priority gate, but lethal damage during the
    draw window must not leave the general inputless (g1639#6882: Lydia died
    about 18s after battle_command_open_requested with her egg unspent,
    because the retreat open waited out up to three 5.5s windows).  Latch on
    a single >=8 hit, >=8 cumulative damage since the open press, or the HP
    floor.  The caller still keeps the toggle guard by only meleeing while a
    readable battle panel is observed; the pending receipt stays alive so
    the menu can still be taken once it foregrounds.

    A survival open at the immediate-loss HP floor has the same transport
    problem even when the egg was already spent: docich#7292 opened at HP1,
    waited inputless through the lethal slide, and reached HP0 before the
    ordinary 5.5s retry deadline.  Higher-HP survival inspections keep the
    old wait because a speculative A can confirm the wrong row if the menu
    did in fact open.
    """
    owner = pending.get('owner')
    if owner not in ('retreat', 'survival'):
        return False, 0, 0
    hp = cur.get('ally_hp')
    if owner == 'survival' and not (type(hp) is int and 0 < hp <= RETREAT_RESOURCE_FLOOR_HP):
        return False, 0, 0
    opened_hp = pending.get('ally_hp')
    fresh_damage = (type(hp) is int and type(opened_hp) is int
                    and 0 < hp < opened_hp)
    hp_since_open = opened_hp - hp if fresh_damage else 0
    if type(hp) is int and 0 < hp <= RETREAT_RESOURCE_FLOOR_HP:
        pending['critical_hp_floor'] = True
    if fresh_damage:
        drop = cur.get('last_ally_hp_drop')
        if type(drop) is int and drop >= COMMAND_OPEN_CRITICAL_HP_DROP:
            pending['critical_hp_drop'] = max(int(pending.get('critical_hp_drop') or 0), drop)
        if hp_since_open >= COMMAND_OPEN_CRITICAL_HP_DROP:
            pending['critical_cumulative_drop'] = True
    critical = bool(pending.get('critical_hp_drop')
                    or pending.get('critical_cumulative_drop')
                    or pending.get('critical_hp_floor'))
    return critical, hp_since_open, int(pending.get('critical_hp_drop') or 0)


def _command_open_retry(mem, cur, pending, screen_kind=None, *, evidence=None):
    """Re-send one unconfirmed menu-open B after its allowed draw window.

    The open press is a transport attempt, not a new survival/retreat decision,
    so the owner flow budgets are not incremented here.  Resetting the draw
    window keeps later retries spaced by the measured menu latency; the small
    retry count bounds the toggle risk when the menu was in fact opening but
    stayed unreadable.  A lethal egg-priority burst may use the shorter p90
    window once before this full-latency spacing resumes.
    """
    retries = int(pending.get('open_retries') or 0)
    if retries >= COMMAND_OPEN_RETRIES:
        return None
    elapsed = None
    issued_at = pending.get('issued_at')
    if type(issued_at) in (int, float):
        elapsed = max(0.0, time.monotonic() - float(issued_at))
    pending['open_retries'] = retries + 1
    pending['waits'] = 0
    pending['unreadable_waits'] = 0
    pending['issued_at'] = time.monotonic()
    metric = {'owner': pending.get('owner'), 'retry': retries + 1,
              'retry_limit': COMMAND_OPEN_RETRIES,
              'ally_hp': cur.get('ally_hp'), 'enemy_hp': cur.get('enemy_hp')}
    if screen_kind is not None:
        metric['screen_kind'] = screen_kind
    if elapsed is not None:
        metric['open_elapsed_s'] = round(elapsed, 3)
    if evidence:
        metric['evidence'] = evidence
    reason = ('開放Bの確認が致死被弾時の早期窓まで取れないため、開き途中の連打を避けて1回だけ再送する'
              if evidence == 'critical_open_unconfirmed' else
              '開放Bの確認が描画待ち上限まで取れないため、開き途中の連打を避けて間隔を置いて再送する')
    _record(mem, 'battle_command_open_retry', **_battle_labels(cur),
            observed_metric=metric,
            resulting_event='command_open_retry_not_yet_confirmed',
            reason=reason)
    return True


def _full_hp_melee_advantage(cur):
    if (_is_hero_general(cur.get('ally')) or cur.get('side') != 'attack'
            or cur.get('enemy') in chart.BOSSES.values()
            or cur.get('enemy') in reference.BOSS_GENERALS
            or cur.get('egg_battle') or cur.get('card_summon_observed')
            or cur.get('card_hp_unread') or cur.get('card_context_unclassified')
            or cur.get('card_soldiers_current') is not True):
        return False
    hp, enemy, start = (cur.get(k) for k in ('ally_hp', 'enemy_hp', 'start_ally_hp'))
    ours, theirs = cur.get('ally_soldiers'), cur.get('enemy_soldiers')
    balance = _melee_balance(cur)
    scores = balance['ally_melee_score'], balance['enemy_melee_score']
    max_hp = general_max_hp(cur.get('ally'))
    return (all(type(n) is int and n > 0 for n in (hp, enemy, start, *scores))
            and all(type(n) is int and 0 <= n <= 7 for n in (ours, theirs))
            and type(max_hp) is int and hp == max_hp
            and hp > GENERAL_CRITICAL_RETREAT_HP
            and hp > enemy
            and hp * 10 > start * 7
            and scores[0] > scores[1])


# (aliases removed; callers use _full_hp_melee_advantage directly)


def _command_open_wait(mem, cur, screen_kind=None):
    pending = cur.get('command_open_pending')
    if not pending:
        return None
    owner_flow = cur.get({'survival': 'survival', 'retreat': 'hero_retreat',
                          'defender_summon': 'okunote_summon_preempt',
                          'defender_egg': 'okunote_egg_preempt'}.get(pending.get('owner'), '')) or {}
    if owner_flow.get('exhausted') or owner_flow.get('unavailable'):
        cur.pop('command_open_pending', None)
        return None
    if cur.get('ally_hp') == 0 or cur.get('enemy_hp') == 0:
        owner = pending.get('owner')
        cur.pop('command_open_pending', None)
        _record(mem, 'battle_command_open_terminal_cancelled', **_battle_labels(cur),
                observed_metric={'owner': owner,
                                 'kind_trace': list(pending.get('kind_trace') or []),
                                 'ally_hp': cur.get('ally_hp'), 'enemy_hp': cur.get('enemy_hp')},
                reason='戦闘HP0の終了パネルでは救済メニューを開けないため、未確認の開放待ちを再送せず清算')
        return None
    # A complete HP panel can survive while the command box slides in.
    # Repeated B there can close the menu just requested. Melee damage during
    # the slide is expected too, so it is not evidence that the open was
    # dropped; only the measured maximum draw latency can end the ordinary
    # hold. A lethal egg-priority or immediate-loss-HP burst gets one shorter retry instead.
    pending['waits'] = pending.get('waits', 0) + 1
    issued_at = pending.get('issued_at')
    elapsed = (time.monotonic() - float(issued_at)
               if type(issued_at) in (int, float) else None)
    critical = False
    hp_since_open = critical_hp_drop = 0
    dying_with_egg = _command_open_dying_egg(mem, cur, pending)
    # HP readings are the last measured panel values, not pixels re-read from
    # this frame. Unknown/text draw frames therefore still advance the lethal
    # retry clock; only the power-mash fallback waits for a readable battle
    # panel below. Gating the clock itself on kind='battle' let docich#7292
    # spend the whole lethal window in transition frames without a retry.
    critical, hp_since_open, critical_hp_drop = _command_open_critical_egg_melee(mem, cur, pending)
    owner_critical, owner_since, owner_drop = _command_open_critical_melee(mem, cur, pending)
    if owner_critical:
        critical, hp_since_open, critical_hp_drop = True, owner_since, owner_drop
    if elapsed is not None and elapsed < COMMAND_OPEN_CONFIRM_SECONDS:
        expired = False
    elif elapsed is None and pending['waits'] <= COMMAND_OPEN_WAITS:
        expired = False
    else:
        expired = True
    critical_retry_due = bool(
        (critical or dying_with_egg) and not pending.get('critical_open_retry_used')
        and elapsed is not None and elapsed >= COMMAND_OPEN_CRITICAL_RETRY_SECONDS)
    if expired or critical_retry_due:
        evidence = ('critical_open_unconfirmed' if critical_retry_due and not expired
                    else 'confirm_wait_expired')
        retry = _command_open_retry(mem, cur, pending, screen_kind,
                                    evidence=evidence)
        if retry:
            if critical_retry_due:
                pending['critical_open_retry_used'] = True
            return COMMAND_OPEN_RETRY
        cur.pop('command_open_pending', None)
        # 再送上限に達しても開放を確認できず諦める終端は、致死窓で最も
        # 起きてはいけない静寂なので kind trace つきで残す（docich#7316/#7332）。
        _record(mem, 'battle_command_open_abandoned', **_battle_labels(cur),
                observed_metric={'owner': pending.get('owner'),
                                 'open_retries': pending.get('open_retries'),
                                 'evidence': evidence,
                                 'kind_trace': list(pending.get('kind_trace') or []),
                                 'ally_hp': cur.get('ally_hp'), 'enemy_hp': cur.get('enemy_hp')},
                reason='開放Bの再送上限まで確認が取れないためこれ以上の連打を止め、破棄時の画面列を記録する')
        return None
    if critical and screen_kind == 'battle':
        if not pending.get('critical_melee_noted'):
            pending['critical_melee_noted'] = True
            metric = {'owner': pending['owner'], 'waits': pending['waits'],
                      'ally_hp': cur.get('ally_hp'), 'enemy_hp': cur.get('enemy_hp'),
                      'hp_since_open': hp_since_open, 'critical_hp_drop': critical_hp_drop}
            if pending.get('critical_hp_floor'):
                metric['critical_hp_floor'] = True
            if pending.get('critical_cumulative_drop'):
                metric['critical_cumulative_drop'] = True
            if pending.get('critical_opening_hp'):
                metric['critical_opening_hp'] = True
            if elapsed is not None:
                metric['open_elapsed_s'] = round(max(0.0, elapsed), 3)
            reason = ('開放時点のHPが既に1撃圏内だったため、開放再送の判定とは別に白兵入力へ戻す'
                      if pending.get('critical_opening_hp') and hp_since_open == 0
                      and not (pending.get('critical_hp_drop') or pending.get('critical_cumulative_drop')
                               or pending.get('critical_hp_floor'))
                      else '開放待ち中に致死ペースの被弾を実測したため、開放再送の判定とは別に白兵入力へ戻す')
            _record(mem, 'battle_command_open_critical_melee', **_battle_labels(cur),
                    observed_metric=metric, reason=reason)
        return COMMAND_OPEN_CRITICAL_MELEE
    metric = {'owner': pending['owner'], 'waits': pending['waits'],
              'ally_hp': cur.get('ally_hp'), 'enemy_hp': cur.get('enemy_hp')}
    if elapsed is not None:
        metric['open_elapsed_s'] = round(max(0.0, elapsed), 3)
    _record(mem, 'battle_command_open_wait', **_battle_labels(cur),
            observed_metric=metric,
            reason='戦闘メニューの表示を短く再観測し、未確認の再BやAを送らない')
    return [{'type': 'wait', 'ms': 50}]


def _available_rare_tactic(mem, cur):
    return next((t for t in _tactics(mem, cur.get('step'))
                 if t['card'] == 'キャトルミュー' and t.get('step') == cur.get('step')
                 and t.get('tactic_id') not in cur.get('tactics_done', [])
                 and (not t.get('boss_only') or _boss_tactics_allowed(mem, cur))), None)


OKUNOTE_MAX_SELF_DAMAGE = 88  # gcgx: ヤケクソ at castle Lv1; higher levels reduce it
# A non-finishing okunote is drawn again before the enemy summons (owner
# 2026-10-30). gcgx okunote.html: each draw shows 3 of 16 random choices and
# only the もどき (10..125) or だいじんアタック reliably damage the general.
OKUNOTE_REDRAW_LIMIT = 4         # draws per fight, the first one included
# Owner 2026-12-22: a general allowed to retreat (the hero aside) resists to the
# end with おくのて; the others keep the limits. Still finite, so a fight that
# moves neither HP cannot hold the corner forever.
OKUNOTE_LAST_STAND_DRAWS = 12
# Owner 2026-12-22: against a summoned monster everyone but the protected
# generals gives up after about three draws (g1754 22:34-23:19: 17-25 draws,
# five to seven minutes each, and the castle fell anyway). A monster at about
# 200 HP or less is within reach, so it may be drawn against without this limit.
OKUNOTE_SUMMON_DRAW_LIMIT = 3
OKUNOTE_SUMMON_REACHABLE_HP = 200
OKUNOTE_REDRAW_HP_FLOOR = 48     # しんだフリ at Lv1: a best-of-3 this bad is ~5%
EGG_WALL_DAMAGE = 4          # gcgx battle.html: a hit against the edge costs 4 HP
DEFENDER_EGG_OPEN_LIMIT = 3
# A one-digit enemy summon is the same case the egg-battle command already
# handles with こうげき rather than もうこうげき.  With a healthy general it
# does not justify the self-damage lottery either.
SUMMON_OKUNOTE_LOW_HP_LIMIT = 10


def _boss_battle(cur):
    """The current panel is a chapter boss, boss general/monster, or boss entry.

    Owner 2026-11-25: ボス戦以外では、相手のHPが1なら資源を使わない. Boss
    battles keep their own tactics, so the HP1 conservation rule must not
    capture them. This mirrors ``judgment.events``/``_note_boss_panel_hp``:
    every name in ``chart.BOSSES``, every reference boss form, a boss castle,
    and a measured boss entry. A renamed or unlisted later form is covered by
    the entry receipt even when its name is not in the tables.
    """
    if not isinstance(cur, dict):
        return False
    if cur.get('entry_evidence') == 'measured_boss_entry':
        return True
    enemy = cur.get('enemy')
    if isinstance(enemy, str) and (enemy in chart.BOSSES.values()
                                   or reference.is_boss_target(enemy)):
        return True
    castle = cur.get('castle')
    return bool(isinstance(castle, str) and castle and chart.is_boss_castle(castle))


def _one_hit_lethal(cur):
    """The next push already wins: no okunote, egg or card is worth spending.

    Owner 2026-11-02: 相手のHPが1で、一回ぶつかれば勝てるのでこの場合は
    おくのても卵も切り札もいらない. An edge hit costs at least
    ``EGG_WALL_DAMAGE`` HP, so an enemy at or below it dies to one push.
    Only a complete, current battle panel counts (``_card_battle_reading``
    clears the unread flags on one): a stale HP, a summon or an egg battle
    is not evidence that the enemy general is one hit from defeat.
    This is the *safe finish* claim. ``_hp1_resource_hold`` separately
    suppresses resources at HP1 with soldiers still standing; it does not
    imply the next push is the last one.
    """
    if not isinstance(cur, dict):
        return False
    hp, enemy = cur.get('ally_hp'), cur.get('enemy_hp')
    # Owner 2026-11-22: ボスだからではなく、ボス兵士が残っているとHPが削れない.
    # The enemy general's HP can sit at 1 while its soldiers still stand and
    # soak the push (live g1288: HP1のボスに3連敗). Require measured zero
    # enemy soldiers; an unread soldier row is not evidence either.
    return (type(enemy) is int and 0 < enemy <= EGG_WALL_DAMAGE
            and type(hp) is int and hp > EGG_WALL_DAMAGE
            and cur.get('enemy_soldiers') == 0
            and not (cur.get('card_hp_unread') or cur.get('card_context_unclassified')
                     or cur.get('egg_battle') or cur.get('card_summon_observed')))


def _hp1_resource_hold(cur):
    """Owner 2026-11-25: ボス戦以外では、相手のHPが1なら資源を使わない.

    A non-boss enemy at exactly 1 HP is effectively decided: a trump card,
    okunote or egg spent here is waste. This is a conservation rule, not the
    safe-melee-finish claim of ``_one_hit_lethal``. Enemy soldiers may still
    stand (the owner's 2026-11-22 correction), so the zero-soldier condition
    deliberately does not apply. Boss battles keep their tactics. Like the
    one-hit rule, only a complete current panel counts: a stale HP, a summon
    or an egg battle is not evidence, and the panel's own ally HP must be
    known.
    """
    if not isinstance(cur, dict) or _boss_battle(cur):
        return False
    hp, enemy = cur.get('ally_hp'), cur.get('enemy_hp')
    return (type(enemy) is int and enemy == 1
            and type(hp) is int and hp > 0
            and not (cur.get('card_hp_unread') or cur.get('card_context_unclassified')
                     or cur.get('egg_battle') or cur.get('card_summon_observed')))


def _summon_low_hp_safe_for_attack(cur, *, ally_hp=None, enemy_hp=None):
    """A low-HP enemy summon the healthy general can finish by こうげき.

    ``egg_battle_step`` already avoids もうこうげき against any one-digit enemy
    row.  The same low-HP evidence must also suppress the optional okunote:
    the summon is close enough to defeat that a normal attack is the safer
    resource.  Require both a healthy portion of the general's maximum HP and
    more than twice the monster's remaining HP; unknown values stay unsafe.
    """
    if not isinstance(cur, dict):
        return False
    hp = cur.get('ally_hp') if ally_hp is None else ally_hp
    enemy = cur.get('summon_enemy_hp') if enemy_hp is None else enemy_hp
    if not (type(hp) is int and type(enemy) is int
            and 0 < enemy < SUMMON_OKUNOTE_LOW_HP_LIMIT
            and hp > max(EGG_WALL_DAMAGE, enemy * 2)):
        return False
    ally = cur.get('ally')
    full = general_max_hp('しゅじんこう' if ally == NAME else ally)
    return type(full) is int and full > 0 and hp * 2 >= full


def _defender_egg_window(mem, cur, *, menu_open=False):
    """A measured eggless defender's deadline before the next enemy summon.

    gcgx ai.html: every ordinary attacker of our castle uses thought 1,
    regardless of its roster thought. After wall damage, living HP < chapter+3
    triggers its egg; contact at internal X <= chapter*4+32 can trigger earlier.
    No calibrated front X or egg-loss receipt exists, so neither a low enemy
    HP nor a selected dropper proves a safe finishing blow. Unknown generals,
    bosses and unobserved resource availability do not get an invented rule.
    A known castle name and observed defense suffice here: no navigation uses
    this decision, so later chapters do not need guessed map coordinates.

    menu_open: the rescue menu on screen now shows おくのて as the only usable
    command (#2989). g1075 2026-10-29/30: that menu was open about 1-3 s
    into defenses that waited for these deadlines; where measured, the enemy
    summoned 10-28 s in, mostly far above the HP window. 8 such defenses
    were lost, while all 6 that selected おくのて before any summon were
    won. A non-hero defender takes it from the open menu; HP is then no
    lower than at any later deadline, so the self-damage lottery is not
    worse. The hero keeps the HP and position deadlines.
    """
    chapter = mem.get('chapter')
    guard = cur.get('okunote_egg_preempt') or {}
    if (type(chapter) is not int or chapter not in range(1, 13)
            or cur.get('side') != 'defense'
            or cur.get('castle') not in (*chart.castles(chapter), *chart.CASTLE_NAMES.get(chapter, ()))
            or cur.get('ally') in (None, 'だいじん') or cur.get('enemy') in chart.BOSSES.values()
            or cur.get('egg_battle') or mem.get('egg_battle') or cur.get('event_duel') or cur.get('card_flow')
            or cur.get('enemy_summon_observed')
            or not cur.get('okunote_only_observed')
            or guard.get('selected') or guard.get('exhausted') or guard.get('unavailable')):
        return None
    triggers = enemy_egg_triggers(cur.get('enemy'), player_castle_defense=True)
    if triggers.has_egg is not True or triggers.wall_critical is not True:
        return None
    hp, enemy, start, enemy_start = (cur.get(k) for k in
        ('ally_hp', 'enemy_hp', 'start_ally_hp', 'start_enemy_hp'))
    ally_max = general_max_hp('しゅじんこう' if cur.get('ally') == NAME else cur.get('ally'))
    enemy_max = general_max_hp(cur.get('enemy'))
    if (any(type(n) is not int or n <= 0 for n in (hp, enemy, start, enemy_start, ally_max, enemy_max))
            or max(hp, start) > ally_max or max(enemy, enemy_start) > enemy_max):
        return None
    observed_drop = cur.get('defender_enemy_hp_drop')
    observed_drop = observed_drop if type(observed_drop) is int and observed_drop > 0 else 0
    # Leave one wall hit in addition to the largest observed inter-frame loss
    # for capture/input/menu latency. This cannot bound an unseen X trigger.
    margin = EGG_WALL_DAMAGE + max(EGG_WALL_DAMAGE, observed_drop)
    critical_hp = chapter + 2
    holds = int(cur.get('melee_holds') or 0)
    hp_budget = max(MELEE_HP_HOLD_FLOOR, start // MELEE_HP_HOLD_DIVISOR)
    position_guard_exhausted = (bool(cur.get('melee_forced')) or holds >= MELEE_HOLD_LIMIT
                                or start - hp >= hp_budget)
    # g1075 2026-10-30 08:59 アルカ: キール's first draw (いあつする/うそなき/
    # しんだフリ) left リーキ at 30; back in melee it fell 30→24→14→8 in 5 s
    # and the window's reopening lost the race to its egg. A drawn,
    # non-finishing okunote is drawn again at once while HP allows.
    draws = cur.get('okunote_draws') or 0
    redraw = (0 < draws < OKUNOTE_LAST_STAND_DRAWS if okunote_last_stand(cur) else
              0 < draws < OKUNOTE_REDRAW_LIMIT and hp > OKUNOTE_REDRAW_HP_FLOOR
              and cur.get('ally') not in (NAME, 'しゅじんこう'))
    # gcgx battle.html: an edge hit costs 4 HP. At or below that the next
    # successful push kills outright, so the living-HP summon trigger can
    # never fire and the self-damage lottery is unnecessary (owner 2026-11-02:
    # 「一回ぶつかれば勝てるような場合におくのては必要ない」).
    one_hit_lethal = enemy <= EGG_WALL_DAMAGE
    melee_winning = _melee_winning_for_okunote(mem, cur)
    reason = ('wall_hp_window' if enemy <= critical_hp + margin
              else 'okunote_redraw' if redraw
              else 'unmeasured_clash_guard_exhausted' if position_guard_exhausted
              else 'menu_open_contact_unmeasured'
              if menu_open and cur.get('ally') not in (NAME, 'しゅじんこう') else None)
    if guard.get('reason') and not one_hit_lethal:
        reason = guard['reason']  # a menu opening keeps its chosen rescue route
    # The contact/redraw routes are pre-summon conveniences, not emergency HP
    # deadlines.  A current measured melee rout can finish without paying the
    # self-damage lottery again; the immediate wall-HP window stays armed.
    melee_suppressed = {'menu_open_contact_unmeasured', 'okunote_redraw',
                        'unmeasured_clash_guard_exhausted'}
    if one_hit_lethal or (melee_winning is not None and reason in melee_suppressed):
        reason = None
    return {'thought': 1, 'thought_basis': 'player_castle_defense',
            'enemy_egg_basis': 'static_general_data', 'own_egg_usable': False,
            'resources_basis': 'observed_okunote_only', 'enemy_hp': enemy, 'ally_hp': hp,
            'wall_critical_hp': critical_hp, 'wall_damage': EGG_WALL_DAMAGE,
            'observed_hp_drop': observed_drop, 'input_margin_hp': margin,
            'open_at_hp': critical_hp + margin,
            'clash_internal_x_threshold': chapter * 4 + 32, 'clash_position_measured': False,
            'hold_count': holds, 'hold_hp_bled': start - hp, 'hold_hp_budget': hp_budget,
            'okunote_draws': draws, 'reason': reason, 'due': reason is not None,
            'one_hit_lethal': one_hit_lethal,
            'melee_winning_rule': ((melee_winning.get('evidence') or {}).get('rule')
                                   if melee_winning else None),
            'short_burst': enemy <= critical_hp + 2 * margin}


def _card_usable_here(cur):
    """owner 2026-11-26: 自城（防御戦）では切り札を使えない。

    切り札は攻めの道具で、自城の防衛戦では選べない。携行していても
    「使える資源」として数えない（g1190: 自城の召喚獣戦で きりふだ を
    開こうとして失敗し、おくのてへ移れなかった）。
    """
    return not (isinstance(cur, dict)
                and (cur.get('side') == 'defense' or cur.get('cards_empty_observed')
                     # Owner 2026-12-17: ゾンビなどの0ダメージ召喚獣には切り札も使わず、
                     # こうげきだけで処理する。
                     or cur.get('melee_only_summon')))


DEFENDER_SUMMON_OPEN_LIMIT = 3
# The egg-battle command box shows 3 rows; おくのて is a 4th row below the
# greyed たまごをつかう (owner-confirmed layout, v362). Bounded downward
# presses until it is visible.
DEFENDER_SUMMON_SCROLL_LIMIT = 4
# Presses sent in one observation on that bounded scroll. Two is measured safe:
# the box clamps its hand on the last row, the pair is the same input order as
# two single downs, and the labels are re-read before any confirm.
SUMMON_SCROLL_BATCH = 2


def okunote_last_stand(cur):
    """A strong general the retreat row protects draws おくのて to the end."""
    return strong_statically_egg_bearing_general(cur.get('ally'))


def okunote_summon_reachable(enemy_hp):
    return type(enemy_hp) is int and 0 < enemy_hp <= OKUNOTE_SUMMON_REACHABLE_HP


def okunote_summon_draws_spent(cur, enemy_hp=None):
    """Whether おくのて against this fight's summon has had its share."""
    if okunote_last_stand(cur):
        return False
    if okunote_summon_reachable(cur.get('summon_enemy_hp') if enemy_hp is None else enemy_hp):
        return False
    return int(cur.get('okunote_summon_draws') or 0) >= OKUNOTE_SUMMON_DRAW_LIMIT


def okunote_place_possible(mem, cur):
    """Whether this fight can offer おくのて: our castle, or a place nobody read.

    An attacker's box has no such row (game rule). A fight with neither a march
    nor an entry message behind it is most often a defence whose
    「せめこまれました」 was missed, so the bounded scroll looks for the row; only
    a row that is really read is ever confirmed.
    """
    chapter = mem.get('chapter')
    if cur.get('side') == 'defense':
        return cur.get('castle') in (*chart.castles(chapter),
                                     *chart.CASTLE_NAMES.get(chapter, ()))
    return (cur.get('side') is None and cur.get('castle') is None
            and cur.get('context') == 'unclassified')


def _defender_summon_preempt(mem, cur):
    """Bounded okunote against an enemy summon our resources cannot answer.

    Owner 2026-11-02: 敵の召喚獣が出たら味方もおくのてで対抗したい. The
    summon is already observed (``card_summon_observed`` or the latched
    ``enemy_summon_observed``), so this is not the
    pre-summon HP deadline of ``_defender_egg_window``: a general whose own
    egg is gone/empty and who carries no usable cards opens the command menu
    boundedly and takes the lottery. Our own egg still fighting, bosses, an
    unbounded menu, unknown context, and HP at/below the worst self-damage
    keep the old policy. The worst-case self-damage does not gate this path:
    like ``_defender_egg_window``, an unanswered summon is the worse outcome,
    and the menu-side HP decline/last-resort rules still run first. A measured
    ゾンビ summon is not a threat (0-damage ゾンビパンチ, self-heal ケアル) and
    keeps melee instead (owner 2026-11-24).
    """
    chapter = mem.get('chapter')
    guard = cur.get('okunote_summon_preempt') or {}
    # Owner 2026-11-24: 相手がゾンビなら卵を使わず白兵で対処する。ゾンビパンチ
    # は0ダメージで、自傷する抽選を0ダメージの相手へ賭ける理由がない。
    if cur.get('melee_only_summon'):
        return None
    # Owner 2026-11-04: 相手（召喚獣）のHPが一撃で倒せる残りなら奥の手は不要。
    # Owner 2026-12-06: 一桁HPで味方将軍に余裕があるなら、通常攻撃で安全に
    # 仕留められるため自傷抽選を開かない。
    enemy_hp = cur.get('summon_enemy_hp')
    if ((type(enemy_hp) is int and 0 < enemy_hp <= EGG_WALL_DAMAGE)
            or _summon_low_hp_safe_for_attack(cur)):
        return None
    # docich#6866: a futile redraw loop (combat_return clears every per-draw
    # guard) latches off here once flows/okunote.combat_return has measured
    # OKUNOTE_SUMMON_STALL_DRAWS completed draws without the summon HP
    # falling.  A summon that has since come within reach reopens it, up to the
    # idle bound every general keeps.
    if cur.get('okunote_summon_stalled') and not (
            okunote_summon_reachable(enemy_hp)
            and int(cur.get('okunote_summon_no_progress_draws') or 0) < OKUNOTE_LAST_STAND_DRAWS):
        return None
    if okunote_summon_draws_spent(cur):
        return None
    # The latch outlives the summon. Back in a melee we lead, just clash on; a
    # summon panel sets card_summon_observed again and reopens this route.
    if _melee_ahead_eggless(cur):
        return None
    # Owner 2026-12-15: 攻撃側ではおくのてを選べない（ゲーム仕様）。自分の卵が
    # 空でも攻撃側でメニューを開くと、無い行を探して入力を空振りするだけ。
    if (type(chapter) is not int or chapter not in range(1, 13)
            or not okunote_place_possible(mem, cur)
            or cur.get('ally') in (None, 'だいじん')
            or cur.get('enemy') in chart.BOSSES.values()
            # Our own egg still fighting keeps the old policy; once the egg
            # row is dead (spent/greyed on the summon menu) it no longer does.
            or ((cur.get('egg_battle') or mem.get('egg_battle'))
                and not cur.get('summon_egg_unavailable'))
            or cur.get('card_flow')
            or not (cur.get('card_summon_observed') or cur.get('enemy_summon_observed'))
            or guard.get('selected') or guard.get('exhausted') or guard.get('unavailable')):
        return None
    resources_free = (cur.get('okunote_only_observed')
                      or ((_own_egg_empty(mem, cur) or cur.get('summon_egg_unavailable'))
                          # owner 2026-11-26: 自城の防御戦では切り札を使えない。
                          # 携行していても「使える資源」ではないので、卵が無い
                          # 召喚獣戦はメニューを開いておくのてを選ぶ。
                          and (cur.get('summon_egg_unavailable')
                               or not (_card_usable_here(cur)
                                       and cur.get('planned_cards')))))
    hp = cur.get('ally_hp')
    draws = int(cur.get('okunote_draws') or 0)
    if not resources_free:
        return None
    # Owner 2026-11-03 の「倒し切るまで引き直す」は、2026-12-22 から保護対象の
    # 将軍か、残りHPが届く範囲の召喚獣に限る（okunote_summon_draws_spent）。
    return {'resources_basis': ('observed_okunote_only' if cur.get('okunote_only_observed')
                                else 'summon_menu_egg_unavailable' if cur.get('summon_egg_unavailable')
                                else 'own_egg_empty_no_cards'),
            'enemy': cur.get('enemy'), 'ally_hp': hp, 'okunote_draws': draws,
            'reason': 'enemy_summon_present', 'due': True}


def _melee_ahead_eggless(cur):
    """We lead the plain melee and the enemy has no egg left to turn it.

    Owner 2026-12-22 (フリオニール 33/67 vs ランプータン 27, combat 15 vs 4, its
    egg already spent): such a fight is won by clashing on, and おくのて only
    adds self-damage. Unread soldiers count as none for us and six for them.
    A summon drawn behind the open menu, and a menu that B does not close, keep
    the old route.
    """
    if cur.get('menu_shows_summon') or cur.get('ahead_menu_stuck'):
        return False
    if not (cur.get('enemy_summon_observed')
            or enemy_egg_triggers(cur.get('enemy'), player_castle_defense=False).has_egg is False):
        return False
    hp, enemy = cur.get('ally_hp'), cur.get('enemy_hp')
    balance = _melee_balance(cur)
    ours, theirs = balance['ally_combat'], balance['enemy_combat']
    if (any(type(v) is not int or v <= 0 for v in (hp, enemy, ours, theirs))
            or cur.get('card_hp_unread') or cur.get('card_context_unclassified')
            or cur.get('egg_battle') or cur.get('card_summon_observed')
            or cur.get('enemy') in chart.BOSSES.values()
            or hp <= GENERAL_CRITICAL_RETREAT_HP or hp <= enemy or ours <= theirs):
        return False
    if balance['soldiers_current']:
        return balance['ally_melee_score'] > balance['enemy_melee_score']
    return hp * ours > (enemy + 60) * theirs


def _defender_last_resort(mem, cur):
    """A losing non-hero human defender may take the irreversible last chance.

    HP defeat is not certain death; neither is the lottery safe. This only
    replaces repeated losing melee after *measured* resource unavailability.
    Boss kits, the hero, uncertain locations and healthy fights stay excluded.
    """
    if (cur.get('ally') in (None, NAME, 'しじんこう', 'しゅじんこう', 'だいじん')
            or cur.get('side') != 'defense'
            or cur.get('castle') not in chart.castles(mem.get('chapter') or 0)
            or cur.get('enemy') in chart.BOSSES.values()
            or cur.get('planned_cards') or cur.get('card_flow') or cur.get('egg_battle')
            or cur.get('okunote_last_resort_selected')
            or (cur.get('okunote_egg_preempt') or {}).get('selected')
            or _one_hit_lethal(cur) or _hp1_resource_hold(cur)
            or _melee_ahead_eggless(cur)
            or not cur.get('okunote_only_observed')):
        return False
    hp, enemy, start, enemy_start = (cur.get(k) for k in
        ('ally_hp', 'enemy_hp', 'start_ally_hp', 'start_enemy_hp'))
    ally_max = general_max_hp(cur.get('ally'))
    enemy_max = general_max_hp(cur.get('enemy'))
    if any(type(v) is not int or v <= 0 for v in
           (hp, enemy, start, enemy_start, ally_max, enemy_max)):
        return False
    # #2864: the 70% melee rule that opened this rescue menu already measures
    # a losing fight; waiting for HP to halve came too late. g1075 10-30 11:04
    # デュオニソス 28/54 vs アンディーブ 36 (228 vs 528 with soldiers) declined
    # here, the one recheck at HP 14 never reached the menu, and フヌイヌム
    # fell. The lottery's table self-damage did not show on the panel either:
    # 15 g1075 picks of negative choices moved it 0..14, しんだフリ (-48)
    # at HP 8 left 8.
    return (hp <= start <= ally_max and enemy <= enemy_start <= enemy_max
            and enemy * 5 >= enemy_start * 4
            and (hp * 2 <= start or _combat_behind(cur)))


def _defender_summon_last_resort(mem, cur, reading):
    """The current exposed defender can take the same risky last chance.

    Monster HP is kept separate from both generals' ordinary HP. This uses
    a current bound reading, never the stale opponent HP from before summon.
    """
    # Owner 2026-12-15: 攻撃側ではおくのてを選べない（ゲーム仕様）。
    if (not reading or not cur.get('okunote_only_observed')
            or cur.get('side') == 'attack'
            or (cur.get('side') != 'defense' and not _own_egg_empty(mem, cur))
            or cur.get('ally') in (None, 'だいじん')
            or cur.get('castle') not in chart.castles(mem.get('chapter') or 0)
            or cur.get('enemy') in chart.BOSSES.values() or cur.get('planned_cards') or cur.get('card_flow')):
        return False
    hp, enemy = reading.get('ally_hp'), reading.get('enemy_monster_hp')
    starts = (cur.get('start_ally_hp'), cur.get('start_enemy_hp'))
    if ((type(enemy) is int and 0 < enemy <= EGG_WALL_DAMAGE)
            or _summon_low_hp_safe_for_attack(cur, ally_hp=hp, enemy_hp=enemy)):
        return False   # 通常攻撃で仕留められる残りHPでは奥の手を使わない
    if okunote_summon_draws_spent(cur, enemy):
        return False
    return (type(hp) is int and type(enemy) is int and 0 < hp <= OKUNOTE_MAX_SELF_DAMAGE
            and all(type(v) is int and v > 0 for v in starts)
            and type(general_max_hp(cur.get('enemy'))) is int
            and 0 < enemy <= 999 and reading.get('enemy_monster') in reference.MONSTER_SKILLS
            and (reading['enemy_monster'] == 'ダークエルフ' or hp * 10 <= enemy * BEHIND_EGG_RATIO_TENTHS))


def _hold_general_loss_metric(mem):
    """HP defeat is not proof of death; invalidate old inferred counters once.

    No death/roster-loss observer exists yet. Preserve HP battle counters and
    original JSONL history, but mark both current and archived in-memory loss
    totals unknown on the next observation, even if the old total was zero.
    """
    for scope in ('stats', 'previous_stats'):
        old_stats = mem.get(scope)
        if not isinstance(old_stats, dict):
            continue
        previous = old_stats.get('generals_lost')
        mem[scope] = {**old_stats, 'generals_lost': None}
        if previous is not None:
            bounded_previous = previous if type(previous) is int and 0 <= previous <= 10**6 else None
            _record(mem, 'metric_invalidated', metric='generals_lost', metric_scope=scope,
                    expected_metric='将軍の死亡または喪失を直接確認する証拠',
                    observed_metric={'previous_inferred_count': bounded_previous,
                                     'generals_lost': None, 'status': 'unclassified'},
                    reason='HP敗北から将軍喪失は確定できず、喪失観測器がないため旧集計を未分類化')


HERO_RECALL_RATIO_TENTHS = 4   # hero HP at or below 40% of his full strength after a win
HERO_RECALL_MIN_HP = 20        # and never below this when his full strength is unknown


def _rescue_rearm(mem, cur, context):
    """Bounded re-arm of an exhausted rescue state on tide change."""
    if not isinstance(cur, dict):
        return False
    rescue = cur.get('survival') or {}
    if not rescue.get('exhausted'):
        return False
    count = int(cur.get('rescue_rearm_count') or 0)
    if count >= RESCUE_REARM_LIMIT:
        return False
    context = context or {}
    hp = cur.get('ally_hp')
    prev = cur.get('_rescue_eval_hp')
    # Record HP at the exhausted latch on first evaluation so a later tide
    # change (HP drop) can be detected (design §2.2 ①).
    if prev is None and type(hp) is int:
        cur['_rescue_eval_hp'] = hp
        return False
    rearm = (type(prev) is int and type(hp) is int
             and prev - hp >= max(1, GENERAL_CRITICAL_RETREAT_HP // 2))
    if not rearm:
        return False
    rescue['exhausted'] = False
    cur['rescue_rearm_count'] = count + 1
    cur['_rescue_eval_hp'] = hp
    try:
        _record(mem, 'battle_rescue_rearmed', **_battle_labels(cur),
                reason='tide change re-armed exhausted rescue',
                observed_metric={'hp': hp, 'previous_hp': prev,
                                'episode': count + 1, 'limit': RESCUE_REARM_LIMIT})
    except Exception:
        pass
    return True

def _hero_marching(mem):
    now = int(mem.get('tick') or 0)
    return [step for step, s in _sorties(mem).items()
            if s.get('general') == NAME and s.get('status') in ('en_route', 'launched_unconfirmed')
            and s.get('tick') is not None and now - int(s['tick']) < SORTIE_BUSY_TICKS]


def _own_egg_empty(mem, battle):
    """Observed absence/breakage or an integer zero excludes this egg.

    A missing or unread count is unknown. Selection alone is not a use
    receipt, so neither this gate nor _egg_recheck invents a decrement.
    """
    ally = battle.get('ally') if isinstance(battle, dict) else None
    rec = egg_memory.record(mem, ally) if ally else None
    if rec is not None and (rec.get('broken') is True or rec.get('present') is False):
        return True
    uses = observed_uses((mem.get('egg_uses') or {}).get(ally)) if ally else None
    if uses is not None and uses > 0:
        if ally in (mem.get('egg_zero_owners') or []):
            mem['egg_zero_owners'] = [n for n in mem['egg_zero_owners'] if n != ally]
        return False
    if ally and ally in (mem.get('egg_zero_owners') or []):
        return True
    if uses is None and ally:
        # A bulk recovery/unknown reading does not prove this actor has uses.
        # A later named positive quantity remains the only release here.
        uses = ((mem.get('house_eggs') or {}).get(ally) or {}).get('uses')
    return type(uses) is int and uses == 0


def _egg_quantities_unknown(mem):
    """An aggregate receipt invalidates counts but cannot release a zero."""
    counts = mem.get('egg_uses') or {}
    blocked = {n for n in mem.get('egg_zero_owners') or []
               if observed_uses(counts.get(n)) in (None, 0)}
    blocked.update(n for n, value in counts.items() if type(value) is int and value == 0)
    mem['egg_zero_owners'] = sorted(blocked)[:32]
    mem['egg_uses'] = {}
    # #4439: a receipt invalidates the counts, not the measured presence. The
    # record keeps type/presence/tick so it still outranks an older 「卵なし」
    # status row right after a payment; dropping it re-adopted that row and
    # briefly removed the recovered general from the boss wave.
    egg_memory.invalidate_uses(mem)


def _own_egg_positive(mem, battle):
    """A named, observed 1..5 count overrides initially eggless metadata.

    No selection or victory infers an acquisition/count. This reads the
    same named observation ledger as the zero-count guard and never alters it.
    """
    ally = battle.get('ally') if isinstance(battle, dict) else None
    uses = observed_uses((mem.get('egg_uses') or {}).get(ally)) if ally else None
    rec = egg_memory.record(mem, ally) if ally else None
    if ally in (mem.get('egg_recheck') or []):
        if isinstance(battle, dict) and battle.get('egg_white_seen') is True:
            return True
        if (rec is not None and (rec.get('broken') is True or rec.get('present') is False)):
            return False
        if uses == 0 or ally in (mem.get('egg_zero_owners') or []):
            return False
        selected = (mem.get('egg_selection_upper_bounds') or {}).get(ally)
        return bool(type(uses) is int and type(selected) is int
                    and selected >= 0 and uses > selected)
    if rec is not None and rec.get('broken') is True:
        return False
    if uses == 0 or ally in (mem.get('egg_zero_owners') or []):
        return False  # an observed zero is narrower evidence than the possession icon
    if isinstance(battle, dict) and battle.get('ally_panel_egg_seen') is True:
        return True   # current panel evidence outranks a stale no-egg/status row
    if rec is not None and rec.get('present') is False:
        return False
    return uses is not None and uses > 0


def _dying_with_egg(mem, battle):
    """この将軍が次の1〜2撃で倒れる見込みで、確定した卵が残っているか。

    HP が敵の半分以下 (ally*10 <= enemy*5) の将軍は、開幕切り札を消費して
    いる間に倒れて卵を撃てない。卵の変身だけが生存を保つため、切り札より
    先に卵を選ぶ根拠とする (owner 2026-12: キッシュ 26 vs カペリーニ 63 が
    切り札を消費して卵を使わず敗北)。確定回数の無い卵は fail-closed で
    扱わず、未読なら従来の切り札優先のまま残す。
    """
    if not isinstance(battle, dict) or _copycat_egg_hold(mem, battle) is not None:
        return False
    hp, enemy = battle.get('ally_hp'), battle.get('enemy_hp')
    if not (type(hp) is int and type(enemy) is int and hp > 0 and enemy > 0):
        return False
    dying = hp * 10 <= enemy * 5
    if not dying:
        # docich#5987: HP比が敵の半分を超えても、低HPで戦闘力負けの将軍は
        # 1〜2撃で倒れる (ガルバンゾー30 vs キール65)。卵の変身だけが生存を
        # 保つため、実メニューの白行が見えていれば卵を切り札より先に選ぶ。
        balance = _melee_balance(battle)
        ac, ec = balance.get('ally_combat'), balance.get('enemy_combat')
        dying = (hp <= 35 and type(ac) is int and type(ec) is int
                 and ac * 2 <= ec and hp < enemy)
    if not dying:
        return False
    if _own_egg_positive(mem, battle) and not _own_egg_empty(mem, battle):
        return True
    # owner 2026-11-28: 卵の残数が未読でも、実メニューで「たまごをつかう」の白行を
    # 観測していれば卵は撃てる。負けている戦闘で攻撃を続けて卵を使わずに落ちる
    # 事例があるため認める。ボス戦限定を外し通常戦でも同じ証拠を使う
    # （呼び出し側の egg_ready が同じ画面の白行と卵残数を再確認する）。
    return bool(battle.get('own_egg_positive_observed') or battle.get('egg_white_seen')
                or battle.get('egg_available_unused'))


def _own_egg_needed(mem, battle, general_reading=None):
    """自軍の卵の必要性を現在HP・兵士数・両将軍の戦闘値で判定する。

    正典 (docs/hanjuku_script_bot.md ⑥) は「HP不利かつチャートに切り札指示
    なし → use_egg」。合戦力は gcgx battle.html「兵士は1人ずつHP10を持っている」
    に従う HP + 10×兵士へ、両将軍本人の戦闘値をそれぞれ掛ける。
    判断用の近似スコアであり、ゲームのダメージ式や勝利保証ではない。
    兵士未読は両側ともHPのみ、戦闘値不明は温存を許可しない。
    加えて自軍のHPが最大の7割を超えていること（`general_reading`）も要る。
    オーナー確認 (2026-10-03): 30/82 のように自軍が大破していれば、敵将軍の
    絶対値HPが低くても勝てそうにはならず卵を使う。読み取れない時も温存しない。
    強い将軍 (shogun.html の評・ボス) は常に要る。HP不明でも要る (従来どおり)。
    """
    evidence = {'strong_general': None, 'strong_rule': None, 'ally_hp': None,
                'ally_max_hp': None,
                'enemy_hp': None, 'ally_soldiers': None, 'enemy_soldiers': None,
                'ally_force': None, 'enemy_force': None, 'healthy': None,
                'ratio_tenths': BEHIND_EGG_RATIO_TENTHS, 'rule': 'unknown_battle'}
    if not isinstance(battle, dict):
        return True, evidence
    balance = _melee_balance(battle)
    combat_known = all(type(balance[side + '_combat']) is int for side in ('ally', 'enemy'))
    strong, strong_evidence = (_strong_enemy(mem, battle) if combat_known else
                               (False, {'rule': 'unknown'}))
    attack_castle = ((_plan_region(mem).get('attack') or {}).get('castle')
                     if isinstance(mem, dict) else None)
    if _boss_battle(battle) or (isinstance(attack_castle, str) and chart.is_boss_castle(attack_castle)):
        strong, strong_evidence = True, {**strong_evidence, 'rule': 'boss'}
    reading = general_reading if isinstance(general_reading, (tuple, list)) else None
    healthy = (bool(reading) and len(reading) == 2
               and type(reading[0]) is int and type(reading[1]) is int and reading[1] > 0
               and reading[0] * 10 > reading[1] * BEHIND_EGG_RATIO_TENTHS)
    ally_hp, enemy_hp = battle.get('ally_hp'), battle.get('enemy_hp')
    ally_soldiers, enemy_soldiers = battle.get('ally_soldiers'), battle.get('enemy_soldiers')
    # Use the same current-panel evidence as learned tactics (ctx3). A
    # partial/foreign panel invalidates its marker but retains old counts.
    # Missing or invalid armies fall back to HP only, never one-sided credit.
    measured = balance['soldiers_current']
    ally_force, enemy_force = balance['ally_force'], balance['enemy_force']
    ours, theirs = balance['ally_melee_score'], balance['enemy_melee_score']
    comfortable = (healthy and type(ours) is int and type(theirs) is int
                   and ours * 10 > theirs * BEHIND_EGG_RATIO_TENTHS)
    fragile_egg_risk = _fragile_low_max_hp_egg_risk(battle)
    if fragile_egg_risk:
        rule = 'fragile_low_max_hp'
    elif not healthy:
        rule = 'ally_wounded'    # 大破中は敵より上でも温存しない
    elif not combat_known:
        rule = 'combat_unknown'
    elif measured:
        rule = 'soldier_force'
    else:
        rule = 'hp_only'
    return (strong or fragile_egg_risk or not comfortable), {
        **strong_evidence,
        **balance,
        'strong_rule': strong_evidence.get('rule'),
        'strong_general': strong, 'ally_hp': ally_hp,
        'ally_max_hp': reading[1] if isinstance(reading, (tuple, list)) and len(reading) == 2
        and type(reading[1]) is int else None,
        'enemy_hp': enemy_hp,
        'ally_soldiers': ally_soldiers if measured else None,
        'enemy_soldiers': enemy_soldiers if measured else None,
        'ally_force': ally_force, 'enemy_force': enemy_force, 'healthy': healthy,
        'ratio_tenths': BEHIND_EGG_RATIO_TENTHS, 'rule': rule,
        'fragile_low_max_hp': fragile_egg_risk,
    }
