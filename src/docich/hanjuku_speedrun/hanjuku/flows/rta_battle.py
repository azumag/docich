"""Speedrun fights: win before any egg is used (owner, 2026-12-23).

An egg battle costs 60-150 s against 10-20 s of melee, so the chart never opens
one itself. Against an egg holder it drops the egg with a card (a fixed sum of
both maximum HPs, no luck), plays a measured card chain, or relies on a melee
measured not to touch the enemy's own egg conditions. The data is ``FIGHTS`` in
``strategy/rta_charts``; a fight no entry covers stays with the usual flow.
"""
from __future__ import annotations

from docich.hanjuku_speedrun import hanjuku_reference as reference
from docich.hanjuku_speedrun.hanjuku_egg_reference import GENERAL_EGGS
from docich.hanjuku_speedrun.hanjuku.decision_log import _record
from docich.hanjuku_speedrun.hanjuku.judgment.battle import _begin_card_flow, _confirmed_carried_kit
from docich.hanjuku_speedrun.hanjuku.os_layer.commands import pad
from docich.hanjuku_speedrun.hanjuku.os_layer.world import NAME
from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart
from docich.hanjuku_speedrun.hanjuku.strategy.rta_charts import FIGHTS

TAPS, TAP_FRAMES, WAIT_MS = 50, 3, 50
LAST_TAPS, LAST_HP = 6, 10      # a tap after the end would open the map's menu
OPENING_TAPS = 6                # one exchange before a card chain
END_TAPS = 8
IDLE_MS = 500
CARD_TRIES = 2


def _force(name, hp):
    strength = reference.general_strength('しゅじんこう' if name == NAME else name)
    return strength[1] * hp if strength and type(hp) is int else None


def _carried(mem, cur):
    from docich.hanjuku_speedrun.hanjuku.flows.battle_menus import _carried_cards_with_reconcile
    return list(_confirmed_carried_kit(mem, cur) or _carried_cards_with_reconcile(mem, cur) or ())


def _chain_for(row, cur, carried):
    """The row's card chain resolved against what the side actually carries."""
    if row['cards'] == 'drop_egg':
        return _egg_dropper(cur, carried)
    return [next((c for c in (step if isinstance(step, tuple) else (step,)) if c in carried), None)
            for step in row['cards']]


def entry(mem, cur, probe=False):
    """The chart's entry for this fight, or None for the usual flow.

    ``probe`` is the opening-panel lookup, whose synthetic record carries no
    sortie step: the carried-card ledger cannot resolve there, so the
    unmeasured-chain check belongs to the opened battle record only.
    """
    if not rta_chart.enabled() or not isinstance(cur, dict) or cur.get('egg_battle') or cur.get('event_duel'):
        return None
    for row in FIGHTS.get(mem.get('chapter'), ()):
        if row['enemy'] not in ('*', cur.get('enemy')):
            continue
        if row['style'] == 'idle':      # nothing pressed: only for the stronger side
            ours = _force(cur.get('ally'), cur.get('start_ally_hp'))
            theirs = _force(cur.get('enemy'), cur.get('start_enemy_hp'))
            if ours is None or theirs is None or ours < theirs:
                return None
        if row['cards'] and not probe:
            # Every measurement behind a card row spent those cards first. A
            # side that cannot play any of them - a bare defender above all -
            # is an unmeasured fight, and a futile rush cost ココット a castle
            # defence at HP 0:1 (docich#7841). Used or tried cards keep the
            # entry: their damage is the measurement. Consumed cards leave the
            # carried list, so the spent evidence must not be re-read as bare.
            chain = cur.get('rta_chain') or _chain_for(row, cur, _carried(mem, cur))
            tries = cur.get('rta_tries') or {}
            selected = cur.get('cards_selected') or ()
            spec = {c for step in ((chain,) if row['cards'] == 'drop_egg' else row['cards'])
                    for c in (step if isinstance(step, (tuple, list)) else (step,)) if c}
            spent = any(c in selected or tries.get(c) for c in spec)
            if not spent and not any(chain):
                return None
        return row
    return None


def opening(mem, battle):
    """The entry for a panel whose battle record is not open yet."""
    return entry(mem, {'enemy': battle.enemy, 'ally': battle.ally,
                       'start_ally_hp': battle.ally_hp, 'start_enemy_hp': battle.enemy_hp},
                 probe=True)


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


def _next_card(mem, cur, row):
    # The usual list only holds cards the static chart has a tactic for.
    chain = cur.setdefault('rta_chain', _chain_for(row, cur, _carried(mem, cur)))
    tries = cur.setdefault('rta_tries', {})
    for index, card in enumerate(chain):
        if card is None:
            if index == 0 and not cur.get('clashed'):
                return None             # one exchange replaces the light first card
            continue
        if card in (cur.get('cards_selected') or ()) or tries.get(card, 0) >= CARD_TRIES:
            continue
        return card
    return None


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
