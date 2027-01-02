"""Speedrun fights: win before any egg is used (owner, 2026-12-23).

An egg battle costs 60-150 s against 10-20 s of melee, so the chart never opens
one itself. Against an egg holder it drops the egg with a card (a fixed sum of
both maximum HPs, no luck), plays a measured card chain, or relies on a melee
measured not to touch the enemy's own egg conditions. The data is ``FIGHTS`` in
``strategy/rta_charts``; a fight no entry covers stays with the usual flow.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import replace

from docich.hanjuku_speedrun import hanjuku_chart as chart, hanjuku_reference as reference
from docich.hanjuku_speedrun.hanjuku_egg_reference import GENERAL_EGGS, general_max_hp
from docich.hanjuku_speedrun.hanjuku.decision_log import _record
from docich.hanjuku_speedrun.hanjuku.judgment.battle import _battle_context, _begin_card_flow, _card_damage_context, _card_selection_copy_entries, _card_use_unclassified, _confirm_card_effect, _confirmed_carried_kit, _egg_drop_evidence, _own_egg_positive, _survival_needed
from docich.hanjuku_speedrun.hanjuku.os_layer.commands import pad
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Battle
from docich.hanjuku_speedrun.hanjuku.os_layer.world import NAME
from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart
from docich.hanjuku_speedrun.hanjuku.strategy.kit import _is_boss_order
from docich.hanjuku_speedrun.hanjuku.strategy.rta_charts import FIGHTS

TAPS, TAP_FRAMES, WAIT_MS = 50, 3, 50
LAST_TAPS, LAST_HP = 6, 10      # a tap after the end would open the map's menu
OPENING_TAPS = 6                # one exchange before a card chain
END_TAPS = 8
IDLE_MS = 500
CARD_TRIES = 2
EFFECT_HOLD_FRAMES = 300        # when the box cannot be watched; the effect took 246
EFFECT_B_FRAMES = 60
COVERED_LOOKS = 2
PROVING_LOOKS = 3
STALL_LOOKS = 15                 # about 13 s; a whole measured fight takes 10-14 s


def _force(name, hp):
    strength = reference.general_strength('しゅじんこう' if name == NAME else name)
    return strength[1] * hp if strength and type(hp) is int else None


def _losing(cur):
    """The weaker side at half its soldiers: our egg and retreat decide now."""
    hp, start = cur.get('ally_hp'), cur.get('start_ally_hp')
    if type(hp) is not int or type(start) is not int or hp * 2 > start:
        return False
    ours, theirs = _force(cur.get('ally'), hp), _force(cur.get('enemy'), cur.get('enemy_hp'))
    return ours is None or theirs is None or ours < theirs


def _worn_start(cur):
    """The weaker side in a fight entered with half the soldiers already gone.

    ``_losing`` measures against this fight's own start, so a general worn by the
    fight before never counted: ゼウス (21 of 85) met the next defender of the same
    castle (82) and was mashed to death in 17 s, his egg unused (g2059 2027-01-02
    02:25:19, chapter 2), as was ヴィーナス (7 of 82, against 49) on 2026-12-29.
    """
    ally, start = cur.get('ally'), cur.get('start_ally_hp')
    most = general_max_hp('しゅじんこう' if ally == NAME else ally)
    if type(start) is not int or type(most) is not int or start * 2 > most:
        return False
    # The opening HP of both sides: the answer does not change under a playing card.
    ours, theirs = _force(ally, start), _force(cur.get('enemy'), cur.get('start_enemy_hp'))
    return ours is not None and theirs is not None and ours < theirs


def _boss_order_road_fight(mem, cur):
    if (cur.get('entry_evidence') == 'measured_boss_entry'
            or _is_boss_order({'target': cur.get('castle')}, mem)):
        return False
    step = cur.get('step')
    if not step:
        return False
    from docich.hanjuku_speedrun.hanjuku.strategy import orders
    order = orders._order_for_step(mem, step)
    return bool(order and _is_boss_order(order, mem))


def entry(mem, cur, *, panel_only=False):
    """The chart's entry for this fight, or None for the usual flow."""
    if not rta_chart.enabled() or not isinstance(cur, dict) or cur.get('egg_battle') or cur.get('event_duel'):
        return None
    planned = rta_chart.active(mem)
    # An attacker at our gate fights with thinking pattern 1: he uses his egg
    # once his soldiers run low. Mashing him down invites exactly that and left
    # our own egg unused (g1841 ココット, 2026-12-24), so defences and fights
    # going against us keep the usual egg denial, own egg and retreat.
    if cur.get('side') == 'defense' or cur.get('rta_stalled') or _losing(cur):
        return None
    boss_road = _boss_order_road_fight(mem, cur)
    boss = chart.BOSSES.get(mem.get('chapter'))
    for row in FIGHTS.get(mem.get('chapter'), ()):
        if row['enemy'] not in ('*', cur.get('enemy')):
            continue
        if boss_road and not (row.get('boss_kit') or row['enemy'] == boss):
            return None
        if not planned and not (row.get('boss_kit') and (panel_only or _full_chain(mem, cur, row))):
            return None                 # without the chapter's plan only the boss's whole kit
        if row['enemy'] != boss and _worn_start(cur):
            return None
        if row['style'] == 'idle':      # nothing pressed: only for the stronger side
            ours = _force(cur.get('ally'), cur.get('start_ally_hp'))
            theirs = _force(cur.get('enemy'), cur.get('start_enemy_hp'))
            if ours is None or theirs is None or ours < theirs:
                return None
        return row
    return None


def opening(mem, battle):
    """The entry for a panel whose battle record is not open yet."""
    context = _battle_context(mem, battle.ally)
    return entry(mem, {**context, 'enemy': battle.enemy, 'ally': battle.ally,
                       'start_ally_hp': battle.ally_hp, 'start_enemy_hp': battle.enemy_hp}, panel_only=True)


def finish(mem):
    """Hurry a decided fight off the screen (measured: 7 s instead of 10)."""
    return _taps(END_TAPS) if rta_chart.enabled() else []


TAP_SEQ_CHUNK = 10


def _taps(count):
    tap = pad('a', TAP_FRAMES)
    count = max(1, int(count))
    return [{'type': 'tap_seq', 'buttons': ['a'], 'hold_ms': tap['hold_ms'],
             'gap_ms': WAIT_MS, 'count': chunk}
            for chunk in (min(TAP_SEQ_CHUNK, count - start)
                          for start in range(0, count, TAP_SEQ_CHUNK))]


def _egg_dropper(cur, carried):
    egg = GENERAL_EGGS.get(cur.get('enemy'))
    prediction = reference.egg_drop_prediction(cur.get('enemy'),
                                               'しゅじんこう' if cur.get('ally') == NAME else cur.get('ally'))
    if not egg or not egg[0] or prediction['max_hp_sum'] is None:
        return []
    cards = reference.egg_droppers(carried, prediction['max_hp_sum'])
    return sorted(cards, key=lambda card: reference.ALL_CARD_IDS.get(card, 99))[:1]


def _carried(mem, cur):
    from docich.hanjuku_speedrun.hanjuku.flows.battle_menus import _carried_cards_with_reconcile
    # The usual list only holds cards the static chart has a tactic for.
    return list(_confirmed_carried_kit(mem, cur) or _carried_cards_with_reconcile(mem, cur) or ())


def _boss_chain(carried, row):
    """The first measured kit held in full, else what there is of the best one."""
    chains = []
    for cards in row['boss_kit']:
        chain = []
        for step in cards:
            chain.append(next((c for c in (step if isinstance(step, tuple) else (step,))
                               if carried.count(c) > chain.count(c)), None))
        chains.append(chain)
    return next((chain for chain in chains if all(chain)), chains[0])


def _full_chain(mem, cur, row):
    """Whether this fight began with every card of the boss's kit in hand."""
    return all(cur.get('rta_chain') or _boss_chain(_carried(mem, cur), row))


def _next_card(mem, cur, row):
    carried = _carried(mem, cur)
    if row.get('boss_kit'):
        chain = cur.setdefault('rta_chain', _boss_chain(carried, row))
    elif row['cards'] == 'drop_egg':
        chain = cur.setdefault('rta_chain', _egg_dropper(cur, carried))
    else:
        chain = cur.setdefault('rta_chain', [
            next((c for c in (step if isinstance(step, tuple) else (step,)) if c in carried), None)
            for step in row['cards']])
    tries = cur.setdefault('rta_tries', {})
    # A copy selected again because it never fired counts once.
    selected = Counter(_card_selection_copy_entries(cur) if row.get('boss_kit') else cur.get('cards_selected') or ())
    for index, card in enumerate(chain):
        if card is None:
            if index == 0 and not cur.get('clashed'):
                return None             # one exchange replaces the light first card
            continue
        copies = chain[:index + 1].count(card) if row.get('boss_kit') else 1
        if selected[card] >= copies or tries.get(card, 0) >= CARD_TRIES * copies:
            continue
        return card
    return None


def chain_goes_on(mem, cur):
    """A selected card's effect is playing and the chart plays another one next."""
    flow = cur.get('card_flow') if isinstance(cur, dict) else None
    if (not isinstance(flow, dict) or flow.get('stage') != 'announce' or flow.get('selection_planned') is not True
            or not str(flow.get('tactic_id')).startswith('rta:') or flow.get('announce_retried')
            or not cur.get('rta_chain') or mem.get('egg_battle')):
        return False
    row = entry(mem, cur)
    return bool(row and _next_card(mem, cur, row))


def cards_go_on(mem, cur):
    """A card's effect is playing in an ordinary fight and its command box is due again.

    A alone hurried the effect past the end of the pause, and the armies met
    before the next look: ゼウス (19 of 85) and ブレッツェル (14 of 71) fell with
    their egg unused (g2025 2026-12-31 23:12:33 and 2027-01-01 11:26:55). Owner
    2027-01-01: hold B, play the cards one after another, and use the egg when
    they are gone and the enemy still stands.
    """
    flow = cur.get('card_flow') if isinstance(cur, dict) else None
    if (not rta_chart.enabled() or not isinstance(flow, dict) or flow.get('stage') != 'announce'
            or flow.get('selection_planned') is not True or flow.get('announce_retried')
            or str(flow.get('tactic_id')).startswith('rta:')    # the chart proves its own card in the list
            or cur.get('side') == 'defense' or cur.get('event_duel')
            or cur.get('egg_battle') or mem.get('egg_battle') or cur.get('card_summon_observed')
            or any(type(cur.get(key)) is not int or cur[key] <= 0 for key in ('ally_hp', 'enemy_hp'))
            or entry(mem, cur) is not None):
        return False
    from docich.hanjuku_speedrun.hanjuku.flows import battle as battle_flow
    least = reference.card_damage_estimate(flow.get('card'), **_card_damage_context(mem, cur)).get('damage_lower_bound')
    if type(least) is int and least >= cur['enemy_hp']:
        return False                    # it ends the fight: no box will open
    return bool(battle_flow._carried_cards_left(mem, cur)
                or (not cur.get('egg_selected') and _own_egg_positive(mem, cur) and _survival_needed(cur)))


def card_effect_input(mem, cur):
    """The input while an ordinary card's effect plays, or None for the plain hurry."""
    if not cards_go_on(mem, cur):
        return None
    if (cur.get('enemy_egg_drop_confirmed') is not True
            and (_egg_drop_evidence(cur, cur['card_flow']['card']) or {}).get('drops')):
        return None                     # the egg-drop page comes first and waits for A
    return effect_hold()


def effect_frame_input(screen, mem, phase):
    """The same hold over an effect frame without the card's name, or its egg-drop page.

    The page is closed with A, and B is down as the fight returns.
    """
    cur = mem.get('battle')
    if screen.kind == 'unknown' and phase == 'event':       # a fade to the map is 'transition'
        return card_effect_input(mem, cur)
    if (screen.kind != 'text' or 'タマゴをおとしてしまったようだ' not in re.sub(r'\s', '', screen.text or '')
            or not cards_go_on(mem, cur)):
        return None
    return [pad('a'), {'type': 'wait', 'ms': WAIT_MS},
            {**pad('b', EFFECT_HOLD_FRAMES), 'until': 'command'}]


def adopt_box_after_card(screen, mem, cur):
    """Judge the next step on the last panel, in the box the held B opened."""
    from docich.hanjuku_speedrun.hanjuku.flows import battle as battle_flow
    _confirm_card_effect(mem, cur, cur['card_flow'],
                         observed={'evidence': 'command_box_after_effect'},
                         expected='切り札の演出の後にコマンド欄が開くこと',
                         reason='切り札の演出が終わり、押し続けたBでぶつかる前にコマンド欄が開いたため、使用を確定して次の札へ進む')
    cur['box_after_card'] = True
    panel = Battle(cur['enemy'], cur['enemy_hp'], cur['ally'], cur['ally_hp'],
                   enemy_egg=cur.get('enemy_panel_egg_seen'), ally_egg=cur.get('ally_panel_egg_seen'))
    drop = cur.get('last_ally_hp_drop')
    battle_flow.battle_step(replace(screen, kind='battle', battle=panel), mem)
    cur.pop('command_open_pending', None)       # the box is open already
    if drop is not None:
        cur['last_ally_hp_drop'] = drop         # the same panel again is not a blow of 0


def effect_hold():
    """A and B stay down together until the command box is open.

    A hurries the effect (246 frames instead of 492) and B, held as the fight
    returns, opens the box 12-18 frames later. Neither confirms a row or closes
    the box while it stays down. With A alone the box never opened, and a second
    without input between two holds cost up to three (replays, 2026-12-26):
    クイーン used her egg in 8 of 8 fights with A 0.3 s then B 1 s, 2 looks in.
    """
    return [{**pad('a', EFFECT_HOLD_FRAMES), 'buttons': ['a', 'b'], 'until': 'command'}]


def covered_panel(mem, cur):
    """B for a fight whose HP panel is covered right after the effect, or None."""
    if (not (chain_goes_on(mem, cur) or cards_go_on(mem, cur)) or cur['card_flow'].get('announce_ticks', 0) < 1
            or cur['card_flow'].get('covered_looks', 0) >= COVERED_LOOKS):
        return None
    cur['card_flow']['covered_looks'] = cur['card_flow'].get('covered_looks', 0) + 1
    return [pad('b', EFFECT_B_FRAMES)]


def reopen_in_box(cur):
    """The held B opened the command box: read the list before booking the card."""
    cur['card_flow'].update(stage='menu', selection_planned=False, announce_ticks=0, command_menu_ticks=0,
                            cursor_ticks=0, proving=True)


def prove_last_card(mem, cur, names, empty):
    """The list tells whether the last card was spent: one copy of it is gone.

    Returns the input while the list is still undecided, else None: the flow
    then holds the next card, or this card again when it never fired.
    """
    flow = cur['card_flow']
    card, before = flow['card'], Counter(flow.get('names_at_select') or ())
    if names and names.count(card) >= max(1, before[card]):
        flow.pop('proving')
        flow.update(announce_retried=True, announce_retry_card=card, announce_absent_frames=[],
                    list_observations=0, list_same_observations=0, list_obs_sha=None)
        return None
    # Without the card in the list it was picked from, its absence now says nothing.
    one_gone = Counter(names) == before - Counter([card])
    if card not in before or not (one_gone or (empty and not names)):
        flow['proving_looks'] = flow.get('proving_looks', 0) + 1
        if flow['proving_looks'] < PROVING_LOOKS:
            return []
        _card_use_unclassified(mem, cur, '演出の後の一覧を読み切れず、選択した札の消費を確かめられないため閉じる',
                               selected_interrupted=True)
        return [pad('b')]
    row = entry(mem, cur)
    _confirm_card_effect(mem, cur, flow,
                         observed={'evidence': 'card_row_absent', 'listed_cards': list(names)},
                         expected='選択した札の行が一覧から消えること',
                         reason='演出の後に開いた一覧から選択した札の行が消えたため、使用を確定して次の札へ進む')
    if row is None or _next_card(mem, cur, row) is None:
        return [pad('b')]
    step(mem, cur, row)             # its B is not needed, the list is open
    cur['card_flow']['stage'] = 'list'
    return None


def _stalled(mem, cur):
    """Neither side lost a soldier for a whole fight's length: hand it back.

    Avoiding the egg must never cost more than the egg (owner, 2026-12-24), so
    the usual flow gets its cards, our egg and the retreat again.
    """
    seen = [cur.get('ally_hp'), cur.get('enemy_hp')]
    if any(type(hp) is not int for hp in seen) or seen != cur.get('rta_seen_hp'):
        cur['rta_seen_hp'], cur['rta_still'] = seen, 0
        return False
    cur['rta_still'] += 1
    if cur['rta_still'] < STALL_LOOKS:
        return False
    cur['rta_stalled'] = True
    _record(mem, 'battle_rta_stalled', enemy=cur.get('enemy'), general=cur.get('ally'),
            observed_metric={'enemy_hp': seen[1], 'ally_hp': seen[0], 'looks': cur['rta_still']},
            strategy_variant='rta_chart',
            reason='チャートの戦い方で双方のHPが動かないため、通常の戦い方（切り札・自分の卵・退却）へ戻す')
    return True


def step(mem, cur, row):
    card = _next_card(mem, cur, row)
    if card is not None:
        cur['rta_tries'][card] = cur['rta_tries'].get(card, 0) + 1
        _begin_card_flow(mem, cur, {'card': card, 'stage': 'menu', 'note': row['note'],
                                    'tactic_id': f"rta:{cur.get('enemy')}:{card}"}, source='rta_chart')
        _record(mem, 'battle_card', card=card, enemy=cur.get('enemy'), general=cur.get('ally'),
                enemy_hp=cur.get('enemy_hp'), ally_hp=cur.get('ally_hp'),
                observed_metric={'enemy_hp': cur.get('enemy_hp'), 'ally_hp': cur.get('ally_hp'),
                                 'chain': cur.get('rta_chain')},
                strategy_variant='rta_chart', reason=row['note'], resulting_event='card_planned')
        return [pad('b')]
    if _stalled(mem, cur):
        return []
    if not cur.get('rta_rush'):
        cur['rta_rush'] = True
        _record(mem, 'battle_rta_rush', enemy=cur.get('enemy'), general=cur.get('ally'),
                observed_metric={'enemy_hp': cur.get('enemy_hp'), 'ally_hp': cur.get('ally_hp')},
                strategy_variant='rta_chart', reason=f"卵を使わず使わせずに白兵({row['style']})で短く終える")
    if row['style'] == 'idle':
        return [{'type': 'wait', 'ms': IDLE_MS}]
    if (cur.get('rta_chain') or [''])[0] is None and not cur.get('clashed'):
        taps = OPENING_TAPS
    else:
        taps = LAST_TAPS if (cur.get('enemy_hp') or 0) <= LAST_HP else TAPS
    return _taps(taps)
