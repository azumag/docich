"""Speedrun chart engine: situation rules over the orders that can start now.

``arrange`` puts the matching rules' sorties ahead of the mechanical
candidates, ``param`` answers the rules' switches and the march book lets the
map flow keep its hands off while an army is still due. The data lives in
``rta_charts``. ``DOCICH_HANJUKU_RTA_CHART=0`` turns the whole chart off.
"""
from __future__ import annotations

import os
import re
from collections import Counter

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun import hanjuku_chart_adjust as chart_adjust
from docich.hanjuku_speedrun.hanjuku.decision_log import _record
from docich.hanjuku_speedrun.hanjuku.strategy.rta_charts import BOSS_CARDS_2, CORE, FIGHTS, FIRST_DEFENDERS, PARAMS, RULES, WEAK_KIT_2

ENV = 'DOCICH_HANJUKU_RTA_CHART'
ANY = '*'
WHEN = frozenset({'captured', 'not_captured', 'lost', 'any_lost', 'all_normal', 'boss_open', 'stock', 'stock_short', 'shopped', 'marching_max',
                  'generals_min', 'generals_max', 'gold_min', 'gold_max', 'guarded', 'castles_left_max'})
# Measured 2026-12-23: アルマムーン→キカンドン, 182 cells, 2060 frames (34 s).
# A free map is read about every 0.6-1.5 s; the margin covers the detours.
OBSERVATIONS_PER_CELL = 0.27
MARCH_MARGIN = 20
# From chapter 5 on, a march between two castles. Of 416 such marches that ended
# in an attack (three laps, 2026-12-27 to 2027-01-01), 414 had arrived by this; the
# median took a third of the time above, so whoever reached a castle of ours on
# the way stood there unread for minutes. A boss march does need the longer time.
CASTLE_OBSERVATIONS_PER_CELL = 0.14


def enabled() -> bool:
    return os.environ.get(ENV, '1') != '0'


# Owner 2026-12-25: a general with one of these eggs is trouble on the other
# side, so ours stay in our castles for good and never march.
KEPT_EGGS = frozenset({'まねっこ', 'かぼちゃ', 'スロット'})


def kept_from_boss(mem, general) -> bool:
    """A general worth retreating whose egg is broken: no boss for him.

    Owner 2026-12-26: 「卵が壊れた退却対象将軍はボスに向かわせないように」. The hero
    keeps his own rules (``orders._hero_broken_sortie_suppressed``).
    """
    from docich.hanjuku_speedrun.hanjuku.state import egg_memory
    from docich.hanjuku_speedrun.hanjuku.strategy.strong_generals import strong_statically_egg_bearing_general
    return enabled() and strong_statically_egg_bearing_general(general) and egg_memory.beaten(mem, general)

def kept(general) -> bool:
    """Whether this general is held at home so that he never serves the enemy."""
    from docich.hanjuku_speedrun.hanjuku_reference import GENERAL_STATS
    stats = GENERAL_STATS.get(general) if enabled() and isinstance(general, str) else None
    return bool(stats) and stats[3] in KEPT_EGGS


def kept_hub_transfer(mem, order, *, source=None) -> bool:
    """Whether a kept general's move is the hero-hub exception.

    Owner 2026-12-27: the blanket kept-general hold does not apply to the
    hero's hub pipeline.  A generated escort/follow row may send him toward
    this chapter's hub (directly, or along the first transfer hop); every
    other kept-general sortie or transfer remains forbidden.
    """
    if not enabled() or not isinstance(order, dict) or order.get('purpose') != 'move':
        return False
    if order.get('hero_escort_move') is not True and order.get('hero_hub_follow') is not True:
        return False
    if not kept(order.get('general')):
        return False
    chapter = mem.get('chapter') or 0
    if chapter == 9:
        return False        # chapter 9 keeps its special-egg generals home for good
    hub = chart.hero_hub(chapter)
    source = source or order.get('source')
    target = order.get('target')
    if not all(isinstance(v, str) and v for v in (hub, source, target)) or source == target:
        return False
    from docich.hanjuku_speedrun.hanjuku.os_layer.world import _owned
    owned = _owned(mem) & set(chart.castles(chapter))
    if target == hub:
        return True
    # Defense in depth (docich#8581): the escort/follow exception is the hub
    # pipeline only -- direct, or the first hop of the transfer route toward
    # it. ``target in owned`` let the exception reach any owned castle.
    from docich.hanjuku_speedrun.hanjuku.strategy import routes
    return target == routes.transfer_hop(mem, source, hub, owned)


def kept_sortie_held(mem, order, selected, *, source=None) -> bool:
    """Whether a kept general keeps this order from starting.

    Deploy refuses such an order at the castle menu, so the plan must not call
    it startable either: an adjusted chart that named エピィ for a king was
    opened and backed out of nine times in 14 minutes while the mechanical
    plan waited behind it (g2025 ch4, 2026-12-31).
    """
    if not (kept(order.get('general')) or kept(selected)):
        return False
    return not (selected == order.get('general')
                and kept_hub_transfer(mem, order, source=source))


def kept_count(mem) -> int:
    """Ours among them, as far as our castles' lists show."""
    return sum(map(kept, placed_generals(mem))) if enabled() else 0


def missing(mem, general) -> bool:
    """Whether ``general`` is proven unavailable for this chapter.

    Partial pages and a transient location-unknown mark do not prove absence:
    the roster can continue off-screen, and ``march``/``camp`` status uses the
    same unknown mark while a normal sortie is still on the road.  A confirmed
    loss wins over stale garrison write-backs.  Otherwise only the complete
    home roster can carry forward the fact that an earlier chapter left him
    behind; a confirmed march, cancellation or arrival proves he is part of
    this chapter's force even when the home list is stale.
    """
    if general in (mem.get('generals_lost') or ()):
        return True
    world = mem.get('world') or {}
    complete = world.get('garrison') or {}
    partial = world.get('garrison_partial') or {}
    if any(isinstance(names, (list, tuple)) and general in names
           for names in (*complete.values(), *partial.values())):
        return False
    proof = {'en_route', 'arrived', 'cancelled',
             'arrived_house', 'redirected_house', 'recalled'}
    if any(isinstance(row, dict) and row.get('general') == general
           and (row.get('status') in proof or type(row.get('confirmation_tick')) is int
                or isinstance(row.get('departure_binding'), dict))
           for row in (world.get('sorties') or {}).values()):
        return False
    if mem.get('rta_stood_down') is True:
        return True         # until he is seen again; a dropped list proves nothing
    home = complete.get(chart.home_castle(mem.get('chapter') or 0))
    return isinstance(home, (list, tuple)) and bool(home) and general not in home


def short_handed(mem) -> bool:
    """Chapter 3 without one of the three its chart is written around.

    It goes on (``CORE`` does not name them there), but the lost one's castles
    wait for him: アバロン is reached from メガパタ alone, by ココット by name
    (g1874 2026-12-26 15:07, he fell in chapter 2).
    """
    return mem.get('chapter') == 3 and any(missing(mem, g) for g in ('ゼウス', 'ヴィーナス', 'ココット'))


def stood_down(mem) -> bool:
    """Whether this chapter's plan lost a general it is written around.

    The chart is a list of what each named general does. Without one of them it
    held the rest of the army back, hired nobody and repaired no egg (g1841,
    2026-12-24). The usual flow then runs the chapter: from that state it held
    or took castles on three of four seeds, the chart lost them all.
    """
    return any(missing(mem, general) for general in CORE.get(mem.get('chapter'), ()))


def active(mem) -> bool:
    return enabled() and not stood_down(mem)


def rules(chapter):
    return RULES.get(chapter, ()) if enabled() else ()


def _late_boss_spawned(mem, chapter) -> bool:
    if chapter not in (10, 11, 12):
        return False
    latched = mem.get('boss_spawned')
    skull = mem.get('boss_cell') or {}
    return (latched is True or latched == chapter
            or (isinstance(skull, dict) and skull.get('chapter') == chapter
                and isinstance(skull.get('cell'), (list, tuple)) and len(skull['cell']) == 2))


def situation(mem) -> dict:
    chapter = mem.get('chapter') or 0
    normal = {c for c in chart.castles(chapter) if not chart.is_boss_castle(c)}
    captured = set(mem.get('captured') or ())
    total = mem.get('country_general_count')
    from docich.hanjuku_speedrun.hanjuku.state.regions import world as _world
    from docich.hanjuku_speedrun.hanjuku.os_layer.world import NAME
    garrison = _world(mem).get('garrison') or {}
    trio = {'ゼウス', 'ヴィーナス', 'ココット', chart.HERO, NAME}
    guarded = {castle for castle, names in garrison.items()
               if isinstance(names, (list, tuple))
               and any(isinstance(n, str) and n not in trio for n in names)}
    spawned = _late_boss_spawned(mem, chapter)
    return {'captured': captured, 'lost': set(mem.get('lost') or ()),
            'all_normal': bool(normal) and normal <= captured | {chart.home_castle(chapter)}
            and not mem.get('home_lost'),
            'boss_open': mem.get('rta_boss_open') == chapter or spawned,
            'stock': _stock(mem), 'shopped': mem.get('rta_shopped') == chapter,
            'castles_left': len(normal - captured - {chart.home_castle(chapter)}),
            'marching': len(marches(mem)),
            'generals': total.get('count') if isinstance(total, dict) else None,
            'gold': mem.get('gold'), 'guarded': guarded}


def _stock(mem) -> dict:
    known, unseen = mem.get('card_stock') or {}, mem.get('card_bought_unseen') or {}
    return {card: (known.get(card) or 0) + (unseen.get(card) or 0) for card in {*known, *unseen}}


def matches(when, now) -> bool:
    for key, want in when.items():
        if key == 'captured':
            ok = set(want) <= now['captured']
        elif key == 'not_captured':
            ok = not set(want) & now['captured']
        elif key == 'lost':
            ok = set(want) <= now['lost']
        elif key == 'guarded':
            ok = set(want) <= now['guarded']
        elif key == 'any_lost':
            ok = bool(now['lost']) is want
        elif key == 'all_normal':
            ok = now['all_normal'] is want
        elif key == 'boss_open':
            ok = (now['boss_open'] or now['all_normal']) is want
        elif key in ('stock', 'stock_short'):
            ok = all(now['stock'].get(card, 0) >= want.count(card)
                     for card in want) is (key == 'stock')
        elif key == 'shopped':
            ok = now['shopped'] is want
        elif key == 'marching_max':
            ok = now['marching'] <= want
        else:
            name, _, bound = key.rpartition('_')
            value = now.get(name)
            ok = type(value) is int and (value >= want if bound == 'min' else value <= want)
        if not ok:
            return False
    return True


def matched(mem) -> list:
    table = rules(mem.get('chapter'))
    if not table:
        return []
    down = stood_down(mem)
    if down != (mem.get('rta_stood_down') is True):
        mem['rta_stood_down'] = down
        _record(mem, 'rta_chart_stood_down' if down else 'rta_chart_resumed',
                observed_metric={'chapter': mem.get('chapter'), 'core': list(CORE.get(mem.get('chapter'), ()))},
                reason='チャートが前提とする将軍がいないため、募集・卵の回復・出撃・戦闘を通常の判断に戻す' if down
                else 'チャートの将軍がそろったため、スピードランの規則に戻る')
    if down:
        return []
    now = situation(mem)
    return [rule for rule in table if matches(rule['when'], now)]


def param(mem, name, default=None):
    assert name in PARAMS
    return next((rule['set'][name] for rule in matched(mem) if name in rule.get('set', {})), default)


def note_boss_open(mem):
    """The barrier fell: measured to stay down when a side castle is lost."""
    if rules(mem.get('chapter')):
        mem['rta_boss_open'] = mem.get('chapter')


# Chapter 1 reads the barrier text and chapter 4 has four sites. In chapter 9
# the moving boss shows once イデ！ falls; everywhere else the boss castle appears (ドクロ on the whole
# map) once every normal castle is held at the same time.
BOSS_APPEARS = frozenset({2, 3, 5, 6, 7, 8, 9, 10, 11, 12})


def _note_boss_appeared(mem):
    """The boss castle stays on the map when a side castle is lost afterwards.

    Real ROM 2026-12-24: chapter 5 with two castles lost still showed the
    ドクロ, while the chart went back to retakes for thousands of seconds.
    Only the ドクロ itself counts: in chapter 6 the ledger held all eleven
    castles for a moment with none on the map, and eleven armies camped there.
    """
    chapter = mem.get('chapter')
    skull_seen = mem.get('boss_skull_seen') == chapter
    if (chapter in BOSS_APPEARS and rules(chapter) and mem.get('rta_boss_open') != chapter
            and (skull_seen or _late_boss_spawned(mem, chapter))):
        mem['rta_boss_open'] = chapter
        _record(mem, 'rta_boss_appeared', observed_metric={'captured': len(mem.get('captured') or ())},
                reason='全体マップでボス城のドクロを見たので、城を奪われてもボス攻撃を続ける' if skull_seen
                else 'ボス城の出現が章内ラッチまたは測定セルで確かなので、城を奪われてもボス攻撃を続ける')


def note_boss_entered(mem):
    """An army entered the boss castle, so the castle is on the map.

    The ドクロ is read only on the whole map, and that is not opened while the
    armies march. g2025 2026-12-31 chapter 5: four armies fought だいまおう from
    73.9 min on, the ドクロ was read at 94.9, and until then ten castles kept
    their only general at home: twenty minutes without a sortie, with the boss
    at 768 HP. The game's own entry message is the stronger proof.
    """
    chapter = mem.get('chapter')
    if chapter in BOSS_APPEARS and rules(chapter) and mem.get('rta_boss_open') != chapter:
        mem['rta_boss_open'] = chapter
        _record(mem, 'rta_boss_entered', observed_metric={'captured': len(mem.get('captured') or ())},
                reason='ボス城への突入文を読んだので、ドクロを読めていなくてもボス城は出現済みとして攻撃を続ける')


def note_shopped(mem):
    if rules(mem.get('chapter')):
        mem['rta_shopped'] = mem.get('chapter')


def settle_defender(mem, general, castle, *, fell=False):
    """A general who just fought for one of our castles stood there, not on the road.

    g1841 2026-12-24: ヘルメス stopped at オトラント on the way to クロチェット and
    won its defence, yet stayed "marching" for 25 minutes: neither he nor ゼウス
    beside him could be sent.

    ``fell``: he lost it, so the castle may be gone too. g2025 2027-01-01
    07:10:54: バタール reached シマウ, fell in its defence and stayed "marching"
    there until the march limit gave up on him 15 minutes later.
    """
    from docich.hanjuku_speedrun.hanjuku.state.regions import plan as _plan, world as _world
    from docich.hanjuku_speedrun.hanjuku.strategy import orders, routes
    if (not active(mem) or not isinstance(general, str) or not castle
            or not (fell or castle in orders._owned(mem))):
        return
    if fell:
        routes.forget_inbound(mem, general)
        mem['rta_marches'] = {g: march for g, march in marches(mem).items() if g != general}
    for step, sortie in list((_world(mem).get('sorties') or {}).items()):
        if (not isinstance(sortie, dict) or sortie.get('general') != general
                or sortie.get('status') not in ('en_route', 'launched_unconfirmed')
                or sortie.get('purpose') == 'house'):
            continue
        _world(mem)['sorties'].pop(step)
        (_world(mem).get('launched_orders') or {}).pop(step, None)
        (_plan(mem).get('orders') or {}).pop(step, None)
        mem['rta_marches'] = {g: march for g, march in marches(mem).items() if g != general}
        if fell:
            # An unconfirmed departure still holds the launch latch and its probe.
            if _plan(mem).get('active') == step:
                _plan(mem)['active'] = None
            orders.clear_sortie_launch_priority(mem, step)
        _record(mem, 'sortie_defender_settled', chart_step=step, general=general, castle=castle,
                observed_metric={'target': sortie.get('target'), 'source': sortie.get('source'),
                                 **({'fell': True} if fell else {})},
                reason='自城の防衛で敗れた将軍はもう歩いていないため、行軍中の記録を終える' if fell else
                '自城の防衛に勝った将軍はその城にいるため、行軍中の記録を終えて次の出撃に使う')


def _stood_unread(mem, row):
    """A defence nobody saw lost: the general reached the castle; read its list.

    An egg monster's end is often not read, and such a win stays unclassified:
    アテナ held ドンダム with 66 HP and stayed "marching" there, so nobody left
    the castle again (g1874 2026-12-26 14:05). The fight proves the arrival, not
    who is left, so the castle's own list decides that.
    """
    from docich.hanjuku_speedrun.hanjuku.strategy import orders
    general, castle = row.get('ally'), row.get('castle')
    hp = (row.get('observed_metric') or {}).get('ally_hp')
    if (active(mem) and type(hp) is int and hp > 0 and general in marches(mem)
            and castle in orders._owned(mem)):
        mem['rta_marches'] = {g: march for g, march in marches(mem).items() if g != general}
        mem.setdefault('roster_read_due', {})[castle] = int(mem.get('tick') or 0)


def _traitor_gone(mem, row):
    """The hero's fight with one of our own is the betrayal event: he is no longer ours.

    g1874 2026-12-26 14:48: ミント, on the road to メガパタ, turned on the hero and
    fell. The other moves went on waiting for his arrival, and the fight in the
    throne room was booked as リグア's defence with the hero standing there.
    """
    from docich.hanjuku_speedrun.hanjuku.state.regions import plan as _plan, world as _world
    from docich.hanjuku_speedrun.hanjuku.os_layer.world import NAME
    traitor, castle = row.get('enemy'), row.get('castle')
    if (not active(mem) or row.get('side') == 'attack' or row.get('ally') not in (NAME, chart.HERO)
            or not isinstance(traitor, str)):
        return
    from docich.hanjuku_speedrun.hanjuku.strategy import routes
    garrison = _world(mem).get('garrison') or {}
    sorties = _world(mem).get('sorties') or {}
    routes.forget_inbound(mem, traitor)
    steps = [step for step, sortie in sorties.items() if isinstance(sortie, dict)
             and sortie.get('general') == traitor and sortie.get('status') in ('en_route', 'launched_unconfirmed')]
    if not steps and traitor not in marches(mem) and not any(traitor in (names or ()) for names in garrison.values()):
        return
    for step in steps:
        sorties.pop(step)
        (_world(mem).get('launched_orders') or {}).pop(step, None)
        (_plan(mem).get('orders') or {}).pop(step, None)
    launched = _world(mem).get('launched') or {}
    for target in [t for t, sent in launched.items() if isinstance(sent, dict) and sent.get('general') == traitor]:
        launched.pop(target)
    if traitor in marches(mem):
        mem['rta_marches'] = {g: march for g, march in marches(mem).items() if g != traitor}
    home = chart.home_castle(mem.get('chapter') or 0)
    heroes = {NAME, chart.HERO}
    at_home = bool(heroes & set(garrison.get(home) or ()))
    for book in (garrison, _world(mem).get('garrison_partial') or {}):
        for name, names in list(book.items()):
            if isinstance(names, list):
                gone = {traitor} | (heroes if at_home and name == castle != home else set())
                book[name] = [g for g in names if g not in gone]
    _record(mem, 'traitor_gone', general=traitor, castle=castle, observed_metric={'sorties': steps},
            reason='主人公が自軍の将軍と戦うのは裏切りのイベントなので、その将軍を行軍・在城の記録から外す')


def observe(mem, records):
    """Follow this observation's records: the month's end and arrivals."""
    from docich.hanjuku_speedrun.hanjuku.strategy import routes
    _note_boss_appeared(mem)
    for row in records:
        kind = row.get('decision')
        if kind == 'month_done':
            note_shopped(mem)
            mem['rta_month_done_tick'] = int(mem.get('tick') or 0)
        elif kind == 'battle_result' and row.get('side') == 'defense' and row.get('outcome') == 'win':
            settle_defender(mem, row.get('ally'), row.get('castle'))
        elif kind == 'battle_result' and row.get('side') == 'defense' and row.get('outcome') == 'loss':
            settle_defender(mem, row.get('ally'), row.get('castle'), fell=True)
        elif kind == 'battle_result' and row.get('side') == 'defense' and row.get('outcome') == 'unclassified':
            _stood_unread(mem, row)
        if kind == 'battle_result':
            if row.get('side') == 'defense':
                routes.invalidate_roster_freshness(mem, row.get('castle'))
            _traitor_gone(mem, row)
        if kind in ('attack_observed', 'field_encounter_observed', 'sortie_outcome') and row.get('general') in marches(mem):
            mem['rta_marches'] = {g: march for g, march in marches(mem).items() if g != row['general']}


# The army every run starts with. Fewer than this and the rules run out of
# generals to send (g1841 second chapter, 2026-12-24: three left, no attack).
FULL_ARMY = 4


# With this many the boss takes a wave: the limit on boss marches, and the wait
# for the cards, are for the small army of a planned run (g1841 third chapter,
# 2026-12-24: 28 generals, 16 idle at home, one weak general at a time died).
WAVE_ARMY = 8


def known_generals(mem) -> int:
    """Generals known to serve: this month's exact total, else everyone in sight."""
    from docich.hanjuku_speedrun.hanjuku.strategy.economy import _recruit_headcount
    count, complete, _names = _recruit_headcount(mem)
    if complete and type(count) is int:
        return count
    world = mem.get('world') or {}
    names = {name for key in ('garrison', 'garrison_partial')
             for row in (world.get(key) or {}).values() for name in row or ()}
    names |= {row.get('general') for row in (world.get('sorties') or {}).values()
              if isinstance(row, dict) and row.get('general')}
    return len((names | set(marches(mem))) - set(world.get('general_location_unknown') or ()))


def next_kit_cost(mem) -> int:
    """What the cards the chart still wants will cost: this chapter's and the next's.

    A card the shop did not sell this month is still wanted. The next chapter's
    first visit may come before any income (g1906 1-7, 2026-12-28: 150G for 164G).
    """
    from docich.hanjuku_speedrun.hanjuku.strategy.economy import KNOWN_PRICES
    chapter, stock, cost = mem.get('chapter') or 0, _stock(mem), 0
    later = next((rule['set']['month'] for rule in rules(chapter + 1)
                  if 'month' in rule.get('set', {})), None)
    # Stock is consumed across the whole loop: subtracting the full inventory
    # in every chapter double-counts it when two charts want the same card,
    # and the reserve ends up short (docich#8581).
    remaining = {card: max(0, stock.get(card) or 0) for card in stock}
    for want in (param(mem, 'month'), later):
        totals = {}
        for card, count in (want or {}).get('cards', ()):
            totals[card] = max(count, totals.get(card, 0))
        for card, count in totals.items():
            have = max(0, remaining.get(card) or 0)
            cost += max(0, count - have) * KNOWN_PRICES[card]
            remaining[card] = max(0, have - count)
    return cost


def month_plan(mem, key, gold):
    """The month's shopping when a rule states it, else None."""
    want = param(mem, 'month')
    if want is None or type(gold) is not int:
        return None
    from docich.hanjuku_speedrun.hanjuku.strategy.economy import KNOWN_PRICES, SOLDIER_CAP
    from docich.hanjuku_speedrun.hanjuku.strategy.economy import RECRUIT_HIRE_CASH, RECRUIT_MINIMUM_GOLD
    from docich.hanjuku_speedrun.hanjuku.strategy.economy import _egg_measured_cost, _egg_recovery_targets
    # Owner 2026-12-24: a short army hires before the boss cards and soldiers.
    generals = known_generals(mem)
    hire = (0 < generals < param(mem, 'full_army', FULL_ARMY)
            and gold >= RECRUIT_MINIMUM_GOLD)
    egg_targets = _egg_recovery_targets(mem)
    egg_recover = bool(egg_targets) and not hire
    stock, items = _stock(mem), []
    left = max(0, gold - RECRUIT_HIRE_CASH) if hire else gold
    for card, count in want['cards']:
        have = stock.get(card)
        need = (count - (have if type(have) is int and have > 0 else 0)
                - sum(row[1] for row in items if row[0] == card))
        need = min(need, left // KNOWN_PRICES[card])
        if need > 0:
            row = next((r for r in items if r[0] == card), None)
            if row is None:
                items.append([card, need])
            else:
                row[1] += need
            left -= need * KNOWN_PRICES[card]
    soldiers = max(0, min(want['soldiers'], SOLDIER_CAP, left))
    _record(mem, 'month_plan', month=key, gold=gold, strategy_variant='rta_chart',
            observed_metric={'generals': generals, 'egg_targets': egg_targets},
            plan={'cards': [list(row) for row in items], 'soldiers': soldiers,
                  'recruit': hire, 'egg_recover': egg_recover},
            reason='チャートの資金計画: 将軍が足りないため募集費を先に確保し、残りで札と兵士を買う' if hire
            else ('チャートの資金計画: ボス用の札を先に確保し、残りを兵士と消耗卵の回復に回す'
                  if egg_recover else
                  'チャートの資金計画: ボス用の札を先に確保し、残りを兵士に回して月一を短く終える'))
    return {'key': key, 'items': items, 'soldiers': soldiers, 'soldiers_done': soldiers == 0,
            'merchant_done': not items, 'variant': 'rta_chart', 'gold_start': gold, 'rta': True,
            'reserve': 0, 'egg': 'not_needed' if hire else ('check' if egg_recover else None),
            'egg_cost': _egg_measured_cost(mem) if egg_recover else 0,
            'recruit': 'check' if hire else None,
            'rta_recruit': hire, 'recruit_priority': hire, 'recruit_measured_budget': hire, 'chikujou': 'skipped',
            'chikujou_last_eval': {'month': key, 'gold': gold, 'reserve': 0, 'affordable': False,
                                   'reason': 'rta_chart'},
            'bargain_planned': True, 'bargain_listing_planned': True}


# -- marches on the road ---------------------------------------------------

def marches(mem) -> dict:
    """Confirmed departures whose arrival is still due, by general."""
    book = mem.get('rta_marches')
    return book if isinstance(book, dict) else {}


def _cells(chapter, a, b):
    (ax, ay), (bx, by) = chart.castles(chapter)[a], chart.castles(chapter)[b]
    return ((ax - bx) ** 2 + (ay - by) ** 2) ** .5


def _clock(mem, general, source, target):
    """The field time a walk between two castles takes, or None without a chart."""
    cells = chart.castles(mem.get('chapter') or 0)
    if (not rules(mem.get('chapter')) or not isinstance(general, str)
            or source not in cells or target not in cells):
        return None
    chapter = mem.get('chapter') or 0
    pace = (CASTLE_OBSERVATIONS_PER_CELL if chapter >= FOLLOW_FROM and not chart.is_boss_castle(target)
            else OBSERVATIONS_PER_CELL)
    return {'target': target, 'due': round(_cells(chapter, source, target) * pace) + MARCH_MARGIN}


def note_departure(mem, general, source, target):
    row = _clock(mem, general, source, target)
    if row is not None:
        mem['rta_marches'] = {**marches(mem), general: row}


def moves(mem) -> dict:
    """Chapter 3's walks between our own castles. Nobody waits for these."""
    book = mem.get('rta_moves')
    return book if isinstance(book, dict) and mem.get('chapter') == 3 else {}


def note_move(mem, general, source, target):
    row = _clock(mem, general, source, target) if mem.get('chapter') == 3 else None
    if row is not None:
        mem['rta_moves'] = {**moves(mem), general: row}


QUIET_OBSERVATIONS = 2      # a settle wait after a press is shorter than this


def waiting(mem) -> bool:
    """Whether the map only waits, so ``flows.fast_forward`` holds L+R."""
    count = mem.get('_input_silence_count')
    return type(count) is int and count >= QUIET_OBSERVATIONS


def still_walking(mem, sortie) -> bool:
    """The field clock has not yet run long enough for this march to arrive.

    Battles and the month's menus stop the field: アルテミス was written off on
    the way to リグア after 942 observations, of which about 90 had moved her
    (g1874 2026-12-26 14:07:19).
    """
    march = marches(mem).get(sortie.get('general'))
    return isinstance(march, dict) and march.get('target') == sortie.get('target') and march.get('due', 0) > 0


def tick(mem):
    """One free-map observation: menus stop the field clock, so only these count."""
    passed = 2 if waiting(mem) else 1      # L+R doubles the field clock
    if mem.get('chapter') == 9:
        for entry in (mem.get('boss_wave_generals') or {}).values():
            if isinstance(entry, dict):
                entry['field'] = int(entry.get('field') or 0) + passed
    for key, book in (('rta_marches', marches(mem)), ('rta_moves', moves(mem))):
        if not book:
            continue
        mem[key] = {g: {**row, 'due': row['due'] - passed} for g, row in book.items() if row['due'] > passed}
        if key == 'rta_moves':
            for general in book.keys() - mem[key].keys():
                _read_arrival(mem, general, book[general]['target'])


def _walked_to(sortie, castle) -> bool:
    return castle in (sortie.get('target'), sortie.get('planned_target')) and sortie.get('status') == 'en_route'


def _read_arrival(mem, general, castle):
    """A move whose time is up shows only in the list of the castle it went to.

    カシュー walked リグア -> グリン at 14:43 and stood there unknown until his record
    was dropped at 15:00, while the plan sent a guard to the same castle
    (g1874 2026-12-26).
    """
    from docich.hanjuku_speedrun.hanjuku.state.regions import world as _world
    from docich.hanjuku_speedrun.hanjuku.strategy import orders
    if (active(mem) and castle in orders._owned(mem)
            and any(isinstance(s, dict) and s.get('general') == general and s.get('purpose') == 'move'
                    and _walked_to(s, castle) for s in (_world(mem).get('sorties') or {}).values())):
        mem.setdefault('roster_read_due', {}).setdefault(castle, int(mem.get('tick') or 0))


def _gathers(mem, order) -> bool:
    """A move that brings the boss army forward to the chapter's staging castle.

    No boss wave leaves before the hero stands there, so this walk is the way to
    the boss, not work that can wait for the road to clear. g1841 21:29-21:46
    2026-12-25: every boss order waited for the gathering and the gathering
    waited for two marches still on the road, with twenty generals at home.

    Chapter 12 walks to its hub as soon as that is ours, before the boss stands
    (owner 2026-12-25: ヘリオポリス取れたら移動). The move had been planned from
    21:09 and refused here until the boss phase and beyond.
    """
    from docich.hanjuku_speedrun.hanjuku.strategy import routes
    chapter = mem.get('chapter') or 0
    if order.get('purpose') != 'move':
        return False
    if chapter == 12 and order.get('target') == chart.hero_hub(chapter):
        return True
    return routes.staging_phase(mem) is not None and order.get('target') != chart.home_castle(chapter)


def _walks_up(order) -> bool:
    """A named general's relay step towards a castle to be taken, not the boss."""
    # The plan keeps the note of an order, not the planner's ``interim_relay``.
    front = re.match(r'暫定: (.+)への中継として.+へ移動$', str(order.get('note') or ''))
    return (front is not None and not chart.is_boss_castle(front.group(1))
            and order.get('purpose') == 'move' and order.get('source_probe') is not True
            and order.get('general') != chart_adjust.PROBE_GENERAL)


# More than this many at a castle with no enemy in reach stand idle for good:
# three at コラダイン waited eleven minutes while there was always an army on the
# road from home (g1874 2026-12-26 14:55-15:06).
CROWDED = 2


def _relays_back(mem, order) -> bool:
    """A walk to the front that does not wait for the armies on other roads.

    Chapter 3, and only while a castle is lost or the castle is crowded: the run
    is off its chart then, and somebody is always on the road. g1874 2026-12-26 14:01-14:24: アテナ stood at ドンダム,
    four castles from the fighting, while single armies fought for グリン.
    """
    from docich.hanjuku_speedrun.hanjuku.state.regions import world as _world
    # The last general of a castle waits as before: his castle falls behind him.
    there = set((_world(mem).get('garrison') or {}).get(order.get('source')) or ()) - _away(mem)
    return (mem.get('chapter') == 3 and _walks_up(order)
            and len(there) > (1 if mem.get('lost') else CROWDED)
            and mem.get('rta_boss_open') != 3)


def _march_ended(mem, castle) -> bool:
    """A march on this castle has had its time, and the castle is ours.

    Only its list shows who stands there; reading it clears the request, so it
    is read once. g1874 2026-12-26 14:01-14:06: the read of ドンダム
    waited for armies on other roads while two generals stood there idle.
    """
    from docich.hanjuku_speedrun.hanjuku.state.regions import world as _world
    from docich.hanjuku_speedrun.hanjuku.strategy import orders, routes
    return castle in orders._owned(mem) and castle in routes.roster_read_due(mem) and any(
        isinstance(s, dict) and _walked_to(s, castle) and s.get('purpose') != 'house'
        and s.get('general') not in marches(mem) and s.get('general') not in moves(mem)
        for s in (_world(mem).get('sorties') or {}).values())


def _castles_done(mem) -> bool:
    """Chapter 4: every ordinary castle is ours and only the kings are left."""
    held = set(mem.get('captured') or ()) | {chart.home_castle(4)}
    return (bool(_kings_open(mem))
            and not any(not chart.is_boss_castle(c) and c not in held for c in chart.castles(4)))


def _nobody_to_send(mem) -> bool:
    """Every castle of ours is known to hold no more than the guard it keeps."""
    from docich.hanjuku_speedrun.hanjuku.state.regions import world as _world
    from docich.hanjuku_speedrun.hanjuku.strategy import replan, routes
    garrison, away = _world(mem).get('garrison') or {}, _away(mem)
    for castle in replan._owned(mem) & set(chart.castles(mem.get('chapter') or 0)):
        free = set(replan._known_residents(mem, garrison, castle) or ()) - away
        if len(free) > routes.source_keep(mem, castle) and free - {chart.HERO}:
            return False
    return True


def arrivals_unread(mem, castle) -> int:
    """How many generals last sent to this castle should stand there unlisted."""
    from docich.hanjuku_speedrun.hanjuku.state.regions import world as _world
    from docich.hanjuku_speedrun.hanjuku.strategy import replan
    world = _world(mem)
    names = ((set(replan._en_route(mem)[0]) | set(world.get('general_location_unknown') or ()))
             - set(marches(mem)))
    last = {}
    for order in (world.get('launched_orders') or {}).values():
        if isinstance(order, dict) and order.get('general') in names:
            sent = (order.get('departure_binding') or {}).get('confirm_tick')
            sent = sent if type(sent) is int else -1
            if sent >= last.get(order['general'], (-1, None))[0]:
                last[order['general']] = (sent, order.get('target'))
    read = (world.get('garrison_tick') or {}).get(castle)
    return sum(target == castle and (type(read) is not int or sent > read) for sent, target in last.values())


def roster_read_under_way(mem):
    """The castle whose general list the active order is opening, or None."""
    from docich.hanjuku_speedrun.hanjuku.strategy import orders
    step = (mem.get('plan') or {}).get('active')
    order = orders._order_for_step(mem, step) if step else None
    return order.get('source') if isinstance(order, dict) and order.get('roster_probe') is True else None


def _toward_kings(mem, order) -> bool:
    """Chapter 4: a general leaves a castle no king can be reached from.

    g1874 2026-12-26 16:29: with all seven castles held, ライム stood idle at
    アルマムーン until the armies on the road had arrived.
    """
    from docich.hanjuku_speedrun.hanjuku.strategy import routes
    kings = _kings_open(mem)
    return (_castles_done(mem)
            and not any(routes.allowed(mem, order.get('source'), site) for site in kings)
            and any(routes.allowed(mem, order.get('target'), site) for site in kings))


def last_beside_kept(mem, order) -> bool:
    """Whether this departure would leave a kept general alone in his castle.

    The plan may name several from one castle, some of them waiting for a
    march; only the list as it stands now tells who is the last to go. The
    hero's own move is the plan itself and keeps its own rules.
    """
    from docich.hanjuku_speedrun.hanjuku.os_layer.world import NAME
    from docich.hanjuku_speedrun.hanjuku.state.regions import world as _world
    from docich.hanjuku_speedrun.hanjuku.strategy import orders
    chapter = mem.get('chapter') or 0
    if (not isinstance(order, dict) or order.get('roster_probe') is True
            or order.get('purpose') == 'move' and order.get('general') in (chart.HERO, NAME)
            or kept_hub_transfer(mem, order)
            or ((mem.get('plan') or {}).get('orders') or {}).get(order.get('step')) == 'launched_unconfirmed'
            or not chart.guard_free(chapter) or chart.guard_free(chapter, measured=False)):
        return False
    there = set((_world(mem).get('garrison') or {}).get(orders._source(order, mem)) or ())
    return any(map(kept, there)) and sum(not kept(g) for g in there - _away(mem)) <= 1


def hands_off(mem, order) -> bool:
    """Whether this menu work should wait for the armies already on the road."""
    plan = mem.get('plan') or {}
    if (isinstance(order, dict) and order.get('purpose') != 'move' and chart.is_boss_castle(order.get('target'))
            and (plan.get('orders') or {}).get(order.get('step')) != 'launched_unconfirmed'
            and kept_from_boss(mem, (plan.get('general_override') or {}).get(order.get('step'))
                               or order.get('general'))):
        return True         # planned before his egg broke
    if last_beside_kept(mem, order):
        return True
    if isinstance(order, dict) and order.get('general') == chart.HERO and order.get('purpose') == 'move':
        # g1874 2026-12-26 16:38:58: sent to ビクトリア again while already on the way.
        from docich.hanjuku_speedrun.hanjuku.state.regions import world as _world
        if any(isinstance(s, dict) and s.get('general') == chart.HERO and s.get('purpose') == 'move'
               and _walked_to(s, order.get('target')) for s in (_world(mem).get('sorties') or {}).values()):
            return True
    if not marches(mem) or not isinstance(order, dict):
        return False
    if (order.get('corridor') is True or order.get('corridor_hero') is True) and order.get('purpose') == 'move':
        # Chapter 9 is one road: its moves are the relay that feeds the front
        # and the hero's walk behind it, and there is always somebody marching.
        # g1841 04:26-04:57 2026-12-25: 主人公 stood at ハヤク while タオ and
        # サヌト fell, his move refused as long as any army was on the road.
        return False
    if _gathers(mem, order) or _relays_back(mem, order):
        return False
    status = ((mem.get('plan') or {}).get('orders') or {}).get(order.get('step'))
    check = (order.get('roster_probe') is True or status == 'launched_unconfirmed'
             or (order.get('source_probe') is True and order.get('purpose') == 'move'))
    if check:
        # Once the boss castle stands, everyone who can march does so before the
        # wait: a list that names who is left is part of that (g1841 19:40-19:49
        # 2026-12-24: five recruits stood unread at home behind one march).
        if status != 'launched_unconfirmed' and mem.get('rta_boss_open') == mem.get('chapter'):
            return False
        # Chapter 4 likewise, with only the kings left: g1874 2026-12-26 16:34-16:39,
        # one general known in each castle while 主人公 and リースリング had arrived
        # unread, and the reads waited for two armies on another road.
        if order.get('roster_probe') is True and _castles_done(mem):
            return False
        # The same with a castle still to take: 主人公 had reached ビクトリア, where
        # アルテミス could leave once he was seen there. One march on another road
        # held that read for five minutes, every other castle down to its guard
        # (g2059 2027-01-02 07:39:08-07:44:49).
        if (order.get('roster_probe') is True and mem.get('chapter') == 4
                and arrivals_unread(mem, order.get('source')) and _nobody_to_send(mem)):
            return False
        # The one list that shows who can march next never waits: chapter 5 had
        # the read planned and refused for 1400 observations, with one march
        # after another on the road and nobody known to follow them.
        if order.get('roster_probe') is True and _march_ended(mem, order.get('source')):
            return False
        return (param(mem, 'hold_checks', False)
                and not (order.get('roster_probe') is True and order.get('source') is not None
                         and (order.get('source') == hidden_army(mem)
                              or reads_stops(mem) and str(order.get('note') or '').endswith(ARRIVAL_NOTE))))
    return (order.get('purpose') == 'move' and param(mem, 'hold_moves', False)
            and order.get('hero_hub_move') is not True      # his move to the hub is the plan itself
            and order.get('hero_escort_move') is not True   # its escorts move before him
            and order.get('hero_hub_follow') is not True    # kept generals follow him later
            and not _toward_kings(mem, order)
            and not ((mem.get('chapter') or 0) >= FOLLOW_FROM
                     and str(order.get('note') or '').startswith('チャート')))


# -- orders ----------------------------------------------------------------

def rule_order(order) -> bool:
    """Whether a chart rule wrote this order, not the mechanical plan."""
    return re.match(r'チャート\d+-', str(order.get('note') or '')) is not None


def fixed_kit(mem, order) -> bool:
    """Whether this order carries exactly the cards written in it.

    A chart rule's own order always does. ``bare`` extends that to the
    mechanical side sorties, which would otherwise take the boss's cards along:
    ``_bare`` wrote what they may take.
    """
    if not active(mem):
        return False
    return (rule_order(order)
            or bool(param(mem, 'bare', False)) and not chart.is_boss_castle(order.get('target')))


def _kit(mem, cards, general):
    """The held cards of a wish; a tuple inside it means the first one held."""
    from docich.hanjuku_speedrun import hanjuku_reference as reference
    # The month's purchases count at once: they stay ``bought_unseen`` until an
    # inventory read, and a defence can put that read off for a month (g1841:
    # クースカン x3 bought, ヴィーナス met クイーン with ブラッキー alone).
    held = _stock(mem)
    wanted = [next((c for c in card if held.get(c)), None) if isinstance(card, tuple) else card
              for card in cards]
    kit = []
    for card in wanted:
        if (card is not None and (not held or held.get(card, 0) > kit.count(card))
                and reference.card_carry_allowed(card, general)):
            kit.append(card)
    return kit


def boss_carry_cards(mem, available, general, slots=3):
    """``boss_carry_priority_cards``, with クースカン first in chapter 9.

    せいめいたい stands behind up to eight soldiers and takes no hit while one
    is left: nine ゼンマイン and three full armies left him at 4 HP (g1841
    2026-12-25 09:06-09:08). クースカン halves him and the soldiers together:
    two of them took him from 500 to 125 and cleared the way for the melee
    (キール 09:00). It stacks, so all slots carry it.
    """
    from docich.hanjuku_speedrun import hanjuku_reference as reference
    if enabled() and mem.get('chapter') == 2 and slots == CARRY_SLOTS:
        kit = boss_kit_2(available, general)
        if kit:
            return kit
    if not enabled() or mem.get('chapter') != 9 or not isinstance(available, dict) or slots <= 0:
        return reference.boss_carry_priority_cards(available, general, slots)
    held = available.get(BOSS_HALVER)
    count = (min(slots, held) if type(held) is int and held > 0
             and reference.card_carry_allowed(BOSS_HALVER, general) else 0)
    rest = {card: n for card, n in available.items() if card != BOSS_HALVER}
    return [*[BOSS_HALVER] * count,
            *reference.boss_carry_priority_cards(rest, general, slots - count)]


def boss_kit_2(available, general):
    """The held kit that beats にせヒーロー, else the one that takes most from him."""
    from docich.hanjuku_speedrun import hanjuku_reference as reference
    if not isinstance(available, dict):
        return []

    def resolve(cards):
        kit = []
        for step in cards:
            card = next((c for c in (step if isinstance(step, tuple) else (step,))
                         if type(available.get(c)) is int and available[c] > kit.count(c)
                         and reference.card_carry_allowed(c, general)), None)
            if card is None:
                return []
            kit.append(card)
        return kit
    return resolve(BOSS_CARDS_2) or resolve(WEAK_KIT_2)


def boss_kit_short(mem) -> dict:
    """Chapter 2: the total copies the shop must bring us to for its boss kits.

    One light card and one finisher go with each クースカン. Without クースカン, which
    the chapter does not sell, two armies with the next best kit do it together.
    """
    stock = _stock(mem)
    if mem.get('chapter') != 2 or not enabled() or not stock or mem.get('boss_defeated') == 2:
        return {}

    def held(cards):
        return sum(n for n in (stock.get(card) for card in cards) if type(n) is int and n > 0)
    halvers = min(BOSS_NEED_2[BOSS_HALVER], held((BOSS_HALVER,)))
    if not halvers:
        return {card: 2 * WEAK_KIT_2.count(card) for card in dict.fromkeys(WEAK_KIT_2)}
    need = {'グリンボー': (BOSS_CARDS_2[1], halvers), 'ノリウツール': (BOSS_CARDS_2[2], halvers)}
    return {card: held((card,)) + count - held(cards)
            for card, (cards, count) in need.items() if held(cards) < count}


def _boss_kit(mem, cards, general):
    """The rule's kit, its empty slots filled with the best stocked boss cards.

    A chart order carries exactly its own list. With マグネガキン and ファバード
    sold out, eleven armies in a row marched on だいまおう with nothing while 90
    ブラッキー, 85 ミックミー and 79 クースカン stayed in stock (g1841 2026-12-24
    19:49-20:09): アポロン lost his egg and had no card to follow it.
    """
    from docich.hanjuku_speedrun import hanjuku_reference as reference
    kit, once = _kit(mem, cards, general), {'フットバース', 'ノリウツール', 'クースカン'}
    if mem.get('chapter') == 9:
        once.discard(BOSS_HALVER)
    left = {card: count - kit.count(card) for card, count in _stock(mem).items()
            if type(count) is int and count > kit.count(card) and not (card in once and card in kit)}
    return [*kit, *boss_carry_cards(mem, left, general, CARRY_SLOTS - len(kit))]


def _castle_kit(mem, cards, general, target=None):
    """The rule's kit; a charted card that is sold out is replaced, not dropped.

    アルブラーカ's only charted card is ファバード: with none left アルテミス
    marched with nothing while 95 グリンボー, 89 ブラッキー and 78 クースカン
    stayed in stock (g1841 2026-12-24 20:26:30). A kit held in full, and a wish
    without cards, stay as written.

    A chapter opens with its ledger unread. The last chapter's then stands in:
    ヴィーナス was given ファバード, out of stock since chapter 6, looked through the
    whole list for it and left with a slot empty (g2025 2027-01-01 02:43:46).
    """
    from docich.hanjuku_speedrun import hanjuku_reference as reference
    if 'card_stock' not in mem and mem.get('card_stock_carried'):
        mem = {**mem, 'card_stock': mem['card_stock_carried']}
    keep = boss_need(mem) if _stock(mem) else {}
    held = {card: count - keep.get(card, 0) for card, count in _stock(mem).items()
            if type(count) is int}
    if target is not None and cards and eggless_castle(mem, target):
        kit = []
        for card in EGGLESS_KIT:
            if (len(kit) < CARRY_SLOTS and held.get(card, 0) > kit.count(card)
                    and reference.card_carry_allowed(card, general)):
                kit.append(card)
        if len(kit) == CARRY_SLOTS:
            return kit
    kit = _kit(mem, cards, general)
    kit = [card for n, card in enumerate(kit) if card not in keep or held.get(card, 0) > kit[:n].count(card)]
    if len(kit) >= len(cards):
        return kit
    # Owner 2026-12-24: strong cards end the fight before the egg. デュオニソス
    # took ゼウス from 85 to 34 with ブラッキー, クースカン and グリンボー, then
    # met ローラーキラー, while 80 ミックミー stayed in stock (g1841 20:50:42).
    if all((held.get(card) or 0) >= STRONG_CASTLE_KIT.count(card)
           and reference.card_carry_allowed(card, general) for card in STRONG_CASTLE_KIT):
        return list(STRONG_CASTLE_KIT)
    spare = [card for card in CASTLE_FILLERS if card not in kit and (held.get(card) or 0) > 0
             and reference.card_carry_allowed(card, general)]
    filled = [*kit, *spare[:max(0, CARRY_SLOTS - len(kit))]]
    if not cards:
        return filled
    if len(filled) >= CARRY_SLOTS:
        return filled
    # The written and filler cards are all absent from the ledger, or do not
    # fill every slot, but other egg-safe stock may be held (partial census or
    # a restock). A chart rule order is fixed_kit at launch and would otherwise
    # skip auto-carry and march with no cards (g1874 2026-12-26 ch8 Artemis to
    # しまばら), or leave slots empty after one filler (g1874 2026-12-27 ch8
    # Sugar had only ミックミー and met ブリオッシュ with nothing left).
    return _stock_fallback_kit(held, general, filled)


def _stock_fallback_kit(held, general, filled=()):
    """The safest castle kit the remaining stock can carry (egg_drop 0 first)."""
    from docich.hanjuku_speedrun import hanjuku_reference as reference
    usable = [(card, count) for card, count in held.items()
              if type(count) is int and count > 0
              and card not in reference.BOSS_ONLY_CARDS
              and card not in reference.AUTO_CARRY_EXCLUDED_CARDS
              and reference.card_carry_allowed(card, general)]
    safe = [(card, count) for card, count in usable
            if (reference.CARDS.get(card) or {}).get('egg_drop') == 0]
    # Once the charted cards/fillers have taken slots, only egg-safe cards
    # fill the rest; the broader fallback is for a completely empty kit.
    ranked = sorted(safe if filled else (safe or usable), key=lambda row: (-row[1], row[0]))
    out = list(filled)
    total = sum(reference.ALL_CARD_IDS.get(card, 0) for card in out)
    for card, _count in ranked:
        if card in out:
            continue
        card_id = reference.ALL_CARD_IDS.get(card)
        if (len(out) >= CARRY_SLOTS or card_id is None
                or total + card_id >= reference.ENEMY_EGG_CARD_ID_SUM):
            continue
        out.append(card)
        total += card_id
    return out

def stock_castle_kit(mem, general) -> list:
    """A non-boss castle kit from the current card ledger.

    The launch-side counterpart of ``_castle_kit``'s stock fallback: a chart
    rule order planned while the ledger was unread or empty (cards snapped to
    []) can be restocked from the stock observed at the card list, respecting
    the boss reserve and the enemy-egg ID limit (g1874 2026-12-27 ch8:
    グリッシーニ launched on まつやま with no cards).
    """
    keep = boss_need(mem) if _stock(mem) else {}
    held = {card: count - keep.get(card, 0) for card, count in _stock(mem).items()
            if type(count) is int}
    return _stock_fallback_kit(held, general)


def kit_from(mem, order, general, stock) -> list:
    """What this castle order carries when ``stock`` is all there is."""
    return _castle_kit({**mem, 'card_stock': dict(stock), 'card_bought_unseen': {}}, tuple(order.get('cards') or ()),
                       general, order.get('target'))


# Two egg droppers and the card the first chapters' castle kits share.
BARE_KIT = ('イッテツーン', 'イッテツーン', ('グリンボー', 'イッテツーン'))
# Only when none of those is left: ミント and ポセイドン marched with nothing while
# these lay in stock (g1874 2026-12-26 14:40).
BARE_LAST = ('ダイチスイム', 'ダイチスイム', 'フットバース')


def _bare(mem, sends, rest) -> list:
    """Side orders under ``bare``: none of the boss's cards, only spare ones.

    The switch emptied these kits altogether: アテナ and アルテミス marched on
    chapter 3's first castles with nothing while 16 イッテツーン stayed in stock,
    and no boss kit there names it (g1874 2026-12-26 13:46-13:47).

    Only ``BARE_KIT`` is taken, so ミックミー and the like stay for the chart's
    own orders, and every order counts what the ones before it carry. Chapters
    1 and 2 name the cards of every sortie themselves, so there the kit stays empty.
    """
    from docich.hanjuku_speedrun import hanjuku_reference as reference
    left = {} if mem.get('chapter') in FIGHTS else Counter(
        {card: count for card, count in _stock(mem).items() if type(count) is int})
    for card, count in boss_need(mem).items() if left else ():
        left[card] -= count
    for order in sends if left else ():
        left.subtract(order.get('cards') or ())
    out = []
    for order in rest:
        if chart.is_boss_castle(order.get('target')):
            out.append(order)
            continue
        kit = []
        # An attack by whoever the list shows is an attack all the same: ゼウス went
        # to メガパタ with nothing while eleven cards lay in stock (g1874
        # 2026-12-26 14:58). Only an order that just reads the list takes none.
        if left and order.get('purpose') != 'move' and order.get('roster_probe') is not True:
            common = any(left[c] > 0 for wish in BARE_KIT for c in (wish if isinstance(wish, tuple) else (wish,)))
            for wish in BARE_KIT if common else BARE_LAST:
                card = next((c for c in (wish if isinstance(wish, tuple) else (wish,)) if left[c] > 0
                             and reference.card_carry_allowed(c, order.get('general'))), None)
                if card is not None:
                    kit.append(card)
                    left[card] -= 1
        out.append({**order, 'cards': kit})
    return out


def kit_now(mem, order, general) -> list:
    """The kit this castle order's plan would write from the stock just read.

    A chart rule's order gets its own written cards, so one written without cards
    stays empty. A side order gets ``_bare``'s, less what the plan's other waiting
    castle orders carry; the boss's cards are kept back either way.
    """
    from docich.hanjuku_speedrun.hanjuku.state.regions import plan as _plan_region
    target = order.get('target')
    if order.get('purpose') == 'move' or chart.is_boss_castle(target):
        return []
    mem = {**mem, 'card_bought_unseen': {}}
    if not any(count > 0 for count in _stock(mem).values()):
        return []           # an unread ledger would hand out the rule's cards as written
    if rule_order(order):
        name = re.match(r'チャート(\d+-[^:]+):', str(order.get('note') or ''))
        cards = next((wish['cards'] for rule in rules(mem.get('chapter')) or ()
                      if name is not None and rule['id'] == name[1] for wish in rule.get('send', ())
                      if wish['target'] == target and wish.get('purpose') != 'move'
                      and wish['general'] in (ANY, general)
                      and wish['source'] in (ANY, order.get('source'))), ())
        return _castle_kit(mem, cards, general, target) if cards else []
    region = _plan_region(mem)
    states, overrides = region.get('orders') or {}, region.get('card_override') or {}
    waiting = [{**other, 'cards': overrides.get(other.get('step')) or other.get('cards')}
               for other in (region.get('chart_plan') or {}).get('orders') or ()
               if other.get('step') != order.get('step') and states.get(other.get('step')) == 'pending'
               and not chart.is_boss_castle(other.get('target'))]
    return _bare(mem, waiting, [{**order, 'general': general}])[0].get('cards') or []


def _egg_defender(mem, target):
    """The egg holder last met at this castle, or the one who opens the chapter there."""
    from docich.hanjuku_speedrun.hanjuku.state.regions import world as _world
    from docich.hanjuku_speedrun.hanjuku_egg_reference import enemy_egg_triggers
    # Chapters 1-2: general and cards of every fight are measured, egg included.
    if chart.is_boss_castle(target) or mem.get('chapter') in FIGHTS:
        return None
    from docich.hanjuku_speedrun.hanjuku.strategy import castle_roster
    listed = castle_roster.record(mem, target)
    if listed is not None and listed['names']:
        foe = castle_roster.expected(mem, target)
        return foe if foe in listed['eggs'] else None
    row = (mem.get('castle_defenders') or {}).get(target)
    if isinstance(row, dict) and row.get('chapter') == mem.get('chapter'):
        names = (row.get('general'),)
    elif target in (*(mem.get('captured') or ()), *(mem.get('lost') or ())):
        return None             # those who stood there at first were beaten
    else:
        ours = {name for names in (_world(mem).get('garrison') or {}).values() for name in names or ()}
        names = [name for name in FIRST_DEFENDERS.get(mem.get('chapter'), {}).get(target, ()) if name not in ours]
    return next((name for name in names if name and enemy_egg_triggers(name).has_egg is True), None)


def eggless_castle(mem, target) -> bool:
    """Whether nobody known to hold this castle has an egg.

    Owner 2026-12-25: without an egg holder there the card-ID limit is waived.
    The general last met and those who open the chapter must all be known.
    """
    from docich.hanjuku_speedrun.hanjuku.state.regions import world as _world
    from docich.hanjuku_speedrun.hanjuku_egg_reference import enemy_egg_triggers
    chapter = mem.get('chapter')
    if not enabled() or chapter in FIGHTS or not isinstance(target, str) or chart.is_boss_castle(target):
        return False
    from docich.hanjuku_speedrun.hanjuku.strategy import castle_roster
    listed = castle_roster.eggless(mem, target)
    if listed is not None:
        return listed
    names = []
    row = (mem.get('castle_defenders') or {}).get(target)
    if isinstance(row, dict) and row.get('chapter') == chapter:
        names.append(row.get('general'))
    if target not in (*(mem.get('captured') or ()), *(mem.get('lost') or ())):
        ours = {name for held in (_world(mem).get('garrison') or {}).values() for name in held or ()}
        names += [name for name in FIRST_DEFENDERS.get(chapter, {}).get(target, ()) if name not in ours]
    return bool(names) and all(enemy_egg_triggers(name).has_egg is False for name in names)


BOSS_ARMIES = 4         # boss kits kept in stock
# ノブナーガ has 1582 HP. One fixed 100-damage boss card per slot means sixteen
# cards at least, so chapter 8 needs six full three-card waves, not four.
BOSS_ARMIES_CHAPTER = {8: 6}
# Chapter 5's written boss cards are cart-only rare stock. Its ordinary merchant
# sells リューキーシ, the card the boss filler already takes when the written kit is absent.
BOSS_FALLBACK_NEED = {5: {'リューキーシ': BOSS_ARMIES * 3}}
# Chapter 2, also without its plan: アルテミス and ヴィーナス each took all three クースカン
# to a side castle, and ココット met にせヒーロー with one イッテツーン (g1874 2026-12-26).
BOSS_NEED_2 = {'クースカン': 3, 'ゼンマイン': 3, 'ノリウツール': 3, 'イッテツーン': 3, 'ダイチスイム': 2}
CASTLE_STOCK = {'クースカン': 6, 'ミックミー': 6}
# Bought before those: two armies' worth of each for 54G. With 30 to 60G a month for
# cards, chapter 4 of g2059 bought one クースカン (24G) and one グリンボー at a time, 31
# cards in twelve months, and its armies left with one card (2027-01-02).
CHEAP_STOCK = {'グリンボー': 6, 'ブラッキー': 6}


def boss_need(mem) -> dict:
    """Copies of the chapter's boss cards that no castle sortie may take."""
    chapter = mem.get('chapter')
    if chapter == 2 and enabled() and mem.get('boss_defeated') != chapter:
        return dict(BOSS_NEED_2)
    if not active(mem) or chapter in FIGHTS:
        return {}
    kits = [wish['cards'] for rule in rules(chapter) or () for wish in rule.get('send', ())
            if chart.is_boss_castle(wish['target'])]
    names = {card for kit in kits for card in kit if isinstance(card, str)}
    armies = BOSS_ARMIES_CHAPTER.get(chapter, BOSS_ARMIES)
    need = {card: armies * max(kit.count(card) for kit in kits) for card in sorted(names)}
    fallback = (BOSS_FALLBACK_NEED.get(chapter, {})
                if mem.get('rta_boss_open') == chapter else {})
    for card, count in fallback.items():
        need[card] = max(need.get(card, 0), count)
    return need


def card_goals(mem) -> list:
    """(card, copies to hold) in buying order: castles now, the boss, then a general stock.

    The merchant planner knew nothing of the chart: g1841 2026-12-25 02:01 had
    440G in chapter 8, bought one ハリケーン of the three each boss army takes,
    and a castle sortie spent it a minute later. With 9000G it bought up to 99
    of every kind and left 338G for the next month (chapter 10 seed 1).
    """
    from docich.hanjuku_speedrun.hanjuku.strategy.bargains import CARD_PURCHASE_PRIORITY, HOLD_CAP, UNLIMITED_CARDS
    from docich.hanjuku_speedrun.hanjuku.strategy.economy import shop_price_ceiling
    chapter = mem.get('chapter')
    if not enabled() or chapter in (None, *FIGHTS):
        return []
    boss, castles = boss_need(mem), {}
    done = set(mem.get('captured') or ())
    for target, cards in {wish['target']: wish['cards'] for rule in rules(chapter) or ()
                          for wish in rule.get('send', ())
                          if wish.get('purpose') != 'move' and wish['target'] not in done
                          and not chart.is_boss_castle(wish['target'])}.items():
        for card in cards:
            if isinstance(card, str):
                castles[card] = castles.get(card, 0) + 1
    goals = [*CHEAP_STOCK.items(), *CASTLE_STOCK.items(), *boss.items()]
    goals += [(card, boss.get(card, 0) + count) for card, count in castles.items()]
    goals += [(card, boss.get(card, 0) + (20 if shop_price_ceiling(card) <= 40 or card == 'フットバース' else 6))
              for card in CARD_PURCHASE_PRIORITY]
    # Last, so they take what the other goals leave.
    goals += [(card, HOLD_CAP) for card in UNLIMITED_CARDS]
    return goals


def _drop_card(mem, general, defender, target=None):
    """The stocked card with which this general knocks the defender's egg out.

    With several egg holders on the list of ``target``, the one good for most.
    """
    from docich.hanjuku_speedrun import hanjuku_reference as reference
    total = reference.egg_drop_prediction(defender, 'しゅじんこう' if general == chart.HERO else general)['max_hp_sum']
    if total is None:
        return None
    stock = _stock(mem)
    held = [card for card in DROP_CARDS if type(stock.get(card)) is int and stock[card] > 0
            and reference.card_carry_allowed(card, general)]
    # Whatever drops it does; the smaller 卵落 leaves the rarer card in stock.
    return next(iter(sorted(reference.egg_droppers(held, total), key=lambda card: (
        -_eggs_dropped(mem, general, card, target), -stock[card]))), None)


def _eggs_dropped(mem, general, card, target) -> int:
    """How many of the egg holders listed at ``target`` this card would disarm."""
    from docich.hanjuku_speedrun import hanjuku_reference as reference
    from docich.hanjuku_speedrun.hanjuku.strategy import castle_roster
    name = 'しゅじんこう' if general == chart.HERO else general
    totals = [reference.egg_drop_prediction(foe, name)['max_hp_sum']
              for foe in (castle_roster.record(mem, target) or {}).get('eggs') or ()]
    return sum(bool(reference.egg_droppers([card], total)) for total in totals if total is not None)


# What goes with the dropping card, strongest against a general first.
DROP_FOLLOWERS = ('ファバード', 'ミックミー', 'クースカン', 'グリンボー', 'ブラッキー')
# The boss's cards (マグネガキン, グルミー, バルムンク) are not spent on a castle.
DROP_CARDS = ('イッテツーン', 'フットバース', 'グリンボー', 'リューキーシ', 'ブラッキー', 'ブンシーン',
              'ミックミー', 'ダイチスイム')


def _egg_drop_senders(mem, names, defender, target=None):
    """The generals who can drop his egg and are at least his equal without it.

    The drop needs 卵落 > (both max HP) mod 16, so the general decides it: no
    card does it for ヴィーナス (82+27 = 13), who lost to ランプータン's ランプキン
    (g1841 2026-12-24 20:35:19).
    """
    from docich.hanjuku_speedrun import hanjuku_reference as reference
    foe = reference.general_strength(defender)
    able, count = [], {}
    for name in names:
        ours = reference.general_strength(name)
        card = _drop_card(mem, name, defender, target)
        if foe and ours and ours[0] * ours[1] >= foe[0] * foe[1] and card:
            able.append(name)
            count[name] = _eggs_dropped(mem, name, card, target)
    # Only those whose card is good for the most of the listed eggs.
    return [name for name in able if count[name] == max(count.values())]


def _with_drop_card(mem, kit, general, defender, target=None):
    """His egg goes first: the dropping card leads, the ID sum stays under 48.

    The strongest cards that still fit follow it. Cutting the rule's kit from
    its end took ファバード (240) out and left グリンボー, ブラッキー and クースカン:
    ポセイドン and レモン spent all three on 66 and 98 HP and did not win, with 93
    ファバード in stock (g1841 14:03 and 14:20 2026-12-25).
    """
    from docich.hanjuku_speedrun import hanjuku_reference as reference
    card = _drop_card(mem, general, defender, target) if defender else None
    if card is None:
        return kit
    keep = boss_need(mem) if _stock(mem) else {}
    held = {name: count - keep.get(name, 0) for name, count in _stock(mem).items() if type(count) is int}
    total, led = reference.ALL_CARD_IDS.get(card, 99), [card]
    for name in (*DROP_FOLLOWERS, *(c for c in kit if c not in DROP_FOLLOWERS)):
        while (len(led) < CARRY_SLOTS and (name in kit or held.get(name, 0) > 0)
               and held.get(name, kit.count(name)) > led.count(name)
               and not (name == 'クースカン' and name in led)
               and reference.card_carry_allowed(name, general)
               and total + reference.ALL_CARD_IDS.get(name, 99) < reference.ENEMY_EGG_CARD_ID_SUM):
            led.append(name)
            total += reference.ALL_CARD_IDS[name]
    return led


def _filled(mem, order):
    """The order's empty card slots filled as far as the ID sum (< 48) allows.

    One army often fights twice: on the road, then at the castle. バトウラ left
    with ミックミー and ころぼぐんだん (17+23), spent ミックミー on the road, dropped
    ミモザ's egg with the other and then had nothing against her 66 HP, while 98
    グリンボー (ID 5, 32 damage) stayed in stock (g1841 2026-12-25 02:09:26).
    An order written without cards stays without.
    """
    from docich.hanjuku_speedrun import hanjuku_reference as reference
    kit = list(order.get('cards') or ())
    if (not kit or (mem.get('chapter') or 0) < FOLLOW_FROM or order.get('purpose') == 'move'
            or chart.is_boss_castle(order.get('target'))):
        return order
    held = _stock(mem)
    while len(kit) < CARRY_SLOTS:
        total = sum(reference.ALL_CARD_IDS.get(card, 99) for card in kit)
        card = next((card for card in SLOT_FILLERS if (held.get(card) or 0) > kit.count(card)
                     and total + reference.ALL_CARD_IDS[card] < reference.ENEMY_EGG_CARD_ID_SUM
                     and not (card == 'クースカン' and card in kit)
                     and reference.card_carry_allowed(card, order.get('general'))), None)
        if card is None:
            break
        kit.append(card)
    return {**order, 'cards': kit}


def slots_to_fill(mem, order, picked) -> list:
    """More cards for an army whose planned ones are taken and whose slots are not full.

    ``_filled`` fills the slots (owner 2026-12-25) of the plans ``arrange`` writes from
    chapter 5 on. Chapter 3's side orders and every plan of chapter 4 named a card once:
    with イッテツーン sold out, キッシュ and ヘスティア left with one グリンボー of 13 and
    12, アルテミス with one of 13 (g2059 2027-01-02, chapters 3 and 4). Asked for while
    the card list is open, so every kind of plan comes through here.

    Chapters 3 and 4 add only the cheap cards, since ミックミー and クースカン go to the
    boss. What the boss, the kings still standing and the other waiting orders carry is
    left, and one card for each waiting side order that has none yet.
    """
    from docich.hanjuku_speedrun import hanjuku_reference as reference
    from docich.hanjuku_speedrun.hanjuku.state.regions import plan as _plan_region
    from docich.hanjuku_speedrun.hanjuku.strategy.kit import _order_general, capped_ids, cards_gone
    from docich.hanjuku_speedrun.hanjuku.strategy.orders import _site_king_down
    chapter, step, region = mem.get('chapter') or 0, order.get('step'), _plan_region(mem)
    if (not active(mem) or chapter < 3 or not picked or order.get('purpose') == 'move'
            or order.get('roster_probe') is True or chart.is_boss_castle(order.get('target'))
            or (region.get('orders') or {}).get(step) in ('launched', 'launched_unconfirmed')):
        return []
    left = Counter({card: count for card, count in (mem.get('card_stock') or {}).items()
                    if type(count) is int})
    left.subtract(boss_need(mem))
    for site in chart.boss_sites(4) if chapter == 4 else ():
        if not _site_king_down(mem, site):
            left.subtract(KING_KIT)
    states, overrides = region.get('orders') or {}, region.get('card_override') or {}
    bare = 0
    for other in (region.get('chart_plan') or {}).get('orders') or ():
        if other.get('step') == step or states.get(other.get('step')) not in (None, 'pending'):
            continue
        cards = overrides.get(other.get('step')) or other.get('cards') or ()
        left.subtract(cards)
        bare += (not cards and not rule_order(other) and other.get('purpose') != 'move'
                 and other.get('roster_probe') is not True)
    gone = cards_gone(mem, step)
    limit = reference.ENEMY_EGG_CARD_ID_SUM if capped_ids(order, mem) else 10 ** 6
    general = _order_general(order, mem)
    total, kinds = sum(reference.ALL_CARD_IDS.get(card, 99) for card in picked), SLOT_FILLERS
    if chapter < FOLLOW_FROM:
        kinds = CHEAP_FILLERS
    added = []
    while len(picked) + len(added) < CARRY_SLOTS:
        card = next((card for card in kinds if card not in gone
                     and left[card] > (bare if card in CHEAP_FILLERS else 0)
                     and total + reference.ALL_CARD_IDS[card] < limit
                     and not (card == 'クースカン' and card in (*picked, *added))
                     and reference.card_carry_allowed(card, general)), None)
        if card is None:
            break
        added.append(card)
        left[card] -= 1
        total += reference.ALL_CARD_IDS[card]
    return added


CARRY_SLOTS = 3
BOSS_HALVER = 'クースカン'
# Strongest against a general first; the last two are light enough for any kit.
SLOT_FILLERS = ('ミックミー', 'クースカン', 'グリンボー', 'ブラッキー')
CHEAP_FILLERS = ('グリンボー', 'ブラッキー')
# What an army takes to one of chapter 4's kings once the strong cards are gone.
KING_KIT = {'クースカン': 1, 'グリンボー': 2}
# IDs 13+17+17 = 47: one more and the enemy opens with his egg. By the owner's
# sheet it wipes a general of up to 69 HP together with his soldiers.
STRONG_CASTLE_KIT = ('クースカン', 'ミックミー', 'ミックミー')
# Against a castle without an egg holder: the cards that fell a general at once,
# one of the dear ones. IDs 31+17+17 = 65. The fourth replaces a missing ファバード:
# only CARRY_SLOTS of them go.
EGGLESS_KIT = ('ファバード', 'ミックミー', 'ミックミー', 'ミックミー')
# One of each, the cards the charts themselves give castle armies first; the
# boss's better cards (ミックミー and up) are left for the boss.
CASTLE_FILLERS = ('ブラッキー', 'クースカン', 'グリンボー', 'ミックミー')


# Chapters whose road is marched and stormed weakest general first (owner
# 2026-12-28: 全部弱い順にして). ``list`` puts the order of the list back.
WEAKEST_MARCH = frozenset({9})
WEAKEST_MARCH_ENV = 'DOCICH_HANJUKU_CH9_MARCH_ORDER'


def weakest_march(mem) -> bool:
    return (mem.get('chapter') in WEAKEST_MARCH and active(mem)
            and os.environ.get(WEAKEST_MARCH_ENV) != 'list')


def _pick(mem, wish, names, used, target=None):
    from docich.hanjuku_speedrun.hanjuku.strategy.orders import _march_ordered, _sortie_ordered
    from docich.hanjuku_speedrun.hanjuku.strategy.replan import _strongest_first, _too_hurt_to_attack
    free = [g for g in names if g not in used and g not in marches(mem)
            and g != chart_adjust.PROBE_GENERAL and not _too_hurt_to_attack(mem, g)]
    if wish == chart.HERO:
        return chart.HERO if chart.HERO in free else None
    free = [g for g in free if g != chart.HERO and not kept(g)]
    if wish != ANY:
        return wish if wish in free else None
    if chart.is_boss_castle(target):
        # Boss waves deliberately consume the weak generals first (owner
        # 2026-12-17); the launch list already substitutes them in that order.
        return next(iter(_sortie_ordered(mem, free, weakest_first=True)), None)
    weakest = weakest_march(mem)
    return next(iter(_march_ordered(mem, free, attack=True) if weakest else _strongest_first(mem, free)), None)


def _wave_stay(mem, names) -> int:
    """Who a boss wave leaves behind: one, or the hero and his guards (two unless the chart says)."""
    return 1 + param(mem, 'wave_hero_guards', 2) if chart.HERO in names else 1


def _wave_guarded(mem, orders, garrison, leaving=None):
    """The boss wave without the generals who hold a castle.

    A lost castle closes the boss again (g1841 11:26: パタゴーヌ fell, fifteen
    minutes to retake), so one stays everywhere and two stay beside the hero.
    The candidates come weakest first, so the strongest stay. When nobody else
    is left to send or on the road, the guards go as before. Cards planned for a guard pass to
    the first of the wave who has none and may carry them.
    """
    from docich.hanjuku_speedrun import hanjuku_reference as reference
    held, sent, spare = [], dict(leaving or {}), []
    for order in orders:
        source = order.get('source')
        if (order.get('purpose') != 'move' and chart.is_boss_castle(order.get('target'))
                and order.get('source_probe') is not True):
            names = [name for name in garrison.get(source) or () if not kept(name)]
            if sent.get(source, 0) >= len(names) - _wave_stay(mem, names):
                if order.get('cards'):
                    spare.append(order['cards'])
                continue
            sent[source] = sent.get(source, 0) + 1
            cards = next((c for c in spare if not order.get('cards')
                          and all(reference.card_carry_allowed(card, order.get('general')) for card in c)), None)
            if cards is not None:
                spare.remove(cards)
                order = {**order, 'cards': cards}
        held.append(order)
    from docich.hanjuku_speedrun.hanjuku.strategy.replan import _boss_wave_in_flight
    if sent or _boss_wave_in_flight(mem, chart.boss_castle(mem.get('chapter') or 0)):
        return held
    return orders


ARRIVAL_NOTE = 'の将軍一覧を読んで到着を確認する'


def reads_stops(mem) -> bool:
    """Whether castles where a march may have stopped are read while others march."""
    return active(mem) and (mem.get('chapter') or 0) >= FOLLOW_FROM and not _road_chapter(mem)


def _road_chapter(mem) -> bool:
    from docich.hanjuku_speedrun.hanjuku.strategy import routes
    return routes.is_road(mem.get('chapter') or 0)


def _staged_hero_due(mem, sortie) -> bool:
    """Whether this is the hero's march to the staging castle, due to have arrived."""
    from docich.hanjuku_speedrun.hanjuku.os_layer.world import NAME
    from docich.hanjuku_speedrun.hanjuku.strategy import routes
    chapter = mem.get('chapter') or 0
    if (not active(mem) or routes.staging_phase(mem) != 'gathering' or sortie.get('general') != NAME
            or sortie.get('target') != chart.boss_staging(chapter)['castle']
            or sortie.get('source') not in chart.castles(chapter) or type(sortie.get('tick')) is not int):
        return False
    march = _cells(chapter, sortie['source'], sortie['target']) * OBSERVATIONS_PER_CELL + MARCH_MARGIN
    return int(mem.get('tick') or 0) - sortie['tick'] >= march


def withdrawn_unconfirmed(sortie) -> bool:
    """A departure a battle broke off, withdrawn since: its castle became ours.

    Nothing asks for that march again, so no retry reads the list that would
    show whether he left (g2025 2026-12-31 23:38:52: ガスパチョ and the guard
    beside him stood unused in クロチェット for more than 25 minutes).
    """
    return sortie.get('status') == 'launched_unconfirmed' and sortie.get('settled_target_owned') is True


def _arrival_probe(mem, owned):
    """Read the list of a castle an army marched on before it became ours.

    A march also ends without a word at our own castle on its way. Chapter 5
    seed 1 (2026-12-24) sent twelve armies through カルーン and バスカビル; no
    list but the one at home was read after observation 600, and the next
    attack battle was 3200 observations away.

    Nothing announces that arrival, and the stale-list rereads try every other
    castle first (g1841: six lists before スペンソニア, where ゼウス stood).
    """
    from docich.hanjuku_speedrun.hanjuku.os_layer.world import _sorties
    from docich.hanjuku_speedrun.hanjuku.strategy import routes
    asked, now = mem.get('arrival_probe_tick') or {}, int(mem.get('tick') or 0)
    # A march whose record aged out still ended somewhere: the castle it was
    # sent to is ours and its list is older than the departure (g2025 chapter 5
    # 2027-01-01 00:14-00:30: ヘパイストス and アルファルファ in バスカビル, next
    # to the boss, while no army was left to send at him).
    unread = [c for c in sorted(owned) if reads_stops(mem) and arrivals_unread(mem, c)]
    unread.sort(key=lambda c: -arrivals_unread(mem, c))
    for sortie in (*_sorties(mem).values(), *({'target': c, 'status': 'en_route'} for c in unread)):
        castle = sortie.get('target') if isinstance(sortie, dict) else None
        if castle is not None and castle not in owned and reads_stops(mem):
            castle = chart.march_blocker(mem.get('chapter'), sortie.get('source'), castle, owned)
        unsure = isinstance(sortie, dict) and withdrawn_unconfirmed(sortie)
        if unsure:
            castle = sortie.get('source')       # only the list he may never have left can tell
        if (castle not in owned or not (unsure or sortie.get('status') == 'en_route')
                or sortie.get('purpose') == 'house'
                or sortie.get('general') in marches(mem)
                or type(asked.get(castle)) is int and 0 <= now - asked[castle] < routes.PROBE_INTERVAL):
            continue
        chapter = mem.get('chapter') or 0
        site = chart.boss_castle(chapter)
        purpose = 'attack'
        road = chart.corridor(chapter)
        if (chapter == 9 and castle in road
                and chart.corridor_next(chapter, owned) is None):
            # On chapter 9's completed road the receipt is the same read-only
            # hop the corridor planner mints: an interior castle aims one hop
            # forward, and only the last castle aims at the boss.
            at = road.index(castle)
            if at + 1 < len(road):
                site = road[at + 1]
                purpose = 'move'
        elif not param(mem, 'boss_only', False):
            open_sites = [c for c in chart.castles(chapter)
                          if c not in owned and not chart.is_boss_castle(c) and routes.allowed(mem, castle, c)]
            # With every castle ours only the boss is left to aim at. Chapter 12
            # then minted no read at all: the hero stood at the hub for 500 to
            # 700 observations while the boss waves waited to see him there.
            site = min(open_sites, key=lambda c: (_cells(chapter, castle, c), c),
                       default=site if _staged_hero_due(mem, sortie) else None)
        if site is None:
            continue
        return {'general': chart_adjust.PROBE_GENERAL, 'source': castle,
                'target': site, 'cards': [], 'after': None,
                'purpose': purpose, 'source_probe': True, 'roster_probe': True,
                'arrival_receipt': True,
                'note': f'暫定: {castle}{ARRIVAL_NOTE}'}
    return None


def _kings_open(mem) -> list:
    """The fourth chapter's kings an army may march at now."""
    if mem.get('chapter') != 4 or not active(mem):
        return []
    from docich.hanjuku_speedrun.hanjuku.strategy.orders import _boss_target_unlocked, _season_site_ready
    return [site for site in chart.boss_sites(4)
            if _season_site_ready({'target': site, 'purpose': 'attack'}, mem)
            and _boss_target_unlocked({'target': site, 'purpose': 'attack'}, mem)]


MONTH_FRESH = 1000      # longer than any month: a read after the month's end holds until the next
PROBE_RETRY = 120       # a list read that a battle broke off is asked again after this
UNPLACED_MIN = 3        # one or two missing names are ordinary bookkeeping lag


def placed_generals(mem) -> set:
    """Generals known to stand in our castles or to be marching."""
    from docich.hanjuku_speedrun.hanjuku.state.regions import world as _world
    from docich.hanjuku_speedrun.hanjuku.strategy import replan
    owned = replan._owned(mem) & set(chart.castles(mem.get('chapter') or 0))
    garrison = _world(mem).get('garrison') or {}
    located = {name for castle in owned for name in replan._known_residents(mem, garrison, castle) or ()}
    return located | replan._en_route(mem)[0]


def hidden_army(mem):
    """The hero's castle, when the list there no longer shows the army.

    Recruits join there and drop its list; what is left is the hero alone, and
    four sole defenders elsewhere read as "nobody to send" (g1841 2026-12-24
    15:53-16:24: seventeen generals, five located, no sortie for 30 minutes).
    A new chapter does the same: the army of the last one walks home in groups
    after the first list was read (chapter 5: eight stood unread for 25 minutes).
    """
    chapter = mem.get('chapter') or 0
    if not active(mem) or chapter == 4 and not _kings_open(mem):
        return None
    from docich.hanjuku_speedrun.hanjuku.state.regions import world as _world
    from docich.hanjuku_speedrun.hanjuku.strategy import orders, replan, routes
    total = mem.get('country_general_count')
    total = total.get('count') if isinstance(total, dict) else None
    world = _world(mem)
    owned = replan._owned(mem) & set(chart.castles(chapter))
    if type(total) is not int or total - len(placed_generals(mem)) < UNPLACED_MIN:
        return None
    castle = orders._hero_station(mem, owned)
    now = int(mem.get('tick') or 0)
    if castle not in owned or orders.roster_probe_blocked(mem, castle):
        return None
    # The read under way stays in the plan: its own start used to count as a
    # finished read, so the next replan dropped it (chapter 5 seed 1
    # 2026-12-24: started five times in 1300 observations, never read).
    if roster_read_under_way(mem) == castle:
        return castle
    if not routes.roster_may_have_changed(mem, castle):
        return None
    read = (world.get('garrison_tick') or {}).get(castle)
    asked = (mem.get('arrival_probe_tick') or {}).get(castle)
    # Three generals reach the castle with each month and none in between: every
    # read right after a month showed the hero and three new names, every other
    # one the hero alone (six runs of chapters 5 and 6, 2026-12-24).
    month = mem.get('rta_month_done_tick')
    fresh = replan.STALE_ROSTER_PROBE_INTERVAL
    if type(month) is int and type(read) is int and month <= now:
        fresh = MONTH_FRESH if read > month else 0
    if castle in owned and (world.get('garrison') or {}).get(castle) is None:
        # Newcomers and a defence drop the list; the read before them says
        # nothing about who is there now (g1841 2026-12-24 23:04-23:15: eight
        # generals at home, none of them known, one of them sent in 11 minutes).
        fresh = 0
    if (type(read) is int and 0 <= now - read < fresh
            or type(asked) is int and 0 <= now - asked < PROBE_RETRY):
        return None
    return castle


KING_WAVE = 3           # armies on the road to one king at once


def _king_wave(mem, garrison, beside_hero=2) -> list:
    """Every spare general marches on the kings, up to three on each.

    The mechanical plan has one order per king, so the armies arrived one by
    one. Nearest king first; one general stays in each castle and two beside
    the hero. Weakest first, as in every boss wave.
    """
    from collections import Counter
    from docich.hanjuku_speedrun.hanjuku.strategy import orders, replan, routes
    kings = _kings_open(mem)
    if not kings:
        return []
    heading = Counter({site: replan._boss_wave_in_flight(mem, site) for site in kings})
    reserve, wave, away = Counter(), [], replan._en_route(mem)[0]
    spares = {}
    for castle, names in garrison.items():
        here = [n for n in names or () if n not in away]
        if len(set(here)) != len(here):
            continue
        spare = len(here) - (1 + beside_hero if chart.HERO in here else 1)
        ranked = orders._order_hero_alternatives(
            {'target': kings[0], 'source': castle, 'purpose': 'attack'}, mem, here)
        if spare > 0 and ranked:
            spares[castle] = ranked[:spare]
    legs = sorted((_cells(4, castle, site), castle, site) for castle in spares for site in kings
                  if routes.allowed(mem, castle, site))
    for _distance, castle, site in legs:
        while spares[castle] and heading[site] < KING_WAVE:
            general = spares[castle].pop(0)
            cards = replan._boss_stock_cards(mem, None, general=general, reserve=reserve)
            reserve.update(cards)
            heading[site] += 1
            wave.append({'general': general, 'source': castle, 'target': site, 'cards': cards,
                         'after': None, 'purpose': 'attack', 'note': f'暫定: {general}で{site}へ波状攻撃'})
    # The road to a king is longer than _boss_wave_in_flight counts.
    if (not wave and beside_hero > 1 and not any(heading.values())
            and not set(kings) & set(replan._en_route(mem)[1])):
        # Nobody else can go and nobody is on the way: one guard beside him will do.
        return _king_wave(mem, garrison, 1)
    return wave


def _away(mem) -> set:
    from docich.hanjuku_speedrun.hanjuku.state.regions import world as _world
    from docich.hanjuku_speedrun.hanjuku.strategy import orders
    return set(orders._en_route(mem)[0]) | set(_world(mem).get('general_location_unknown') or ())


FOLLOW_FROM = 5         # the first chapter with an army to spare
FOLLOW_SPARE = 3        # idle generals at the source before one follows


def hero_follows(mem) -> bool:
    """Whether the chapter's hub holds enough generals for the hero to join them.

    Recruits join the hero's castle, so from home every new army walks to the
    front first (g1841 2026-12-25: タタール and クラボニア fell while four recruits
    a month were on that road). The guards are counted there, not sent ahead
    and waited for: that wait once kept seven generals at home.
    """
    from docich.hanjuku_speedrun.hanjuku.state.regions import world as _world
    from docich.hanjuku_speedrun.hanjuku.strategy import replan
    hub, want = chart.hero_hub(mem.get('chapter') or 0), param(mem, 'hero_follows', 0)
    if not want or hub not in replan._owned(mem):
        return False
    there = replan._known_residents(mem, _world(mem).get('garrison') or {}, hub) or ()
    return len(set(there) - _away(mem) - {chart.HERO}) >= want


def _stand_ins(candidates, garrison, stay, used, away, leaving) -> dict:
    """A relay planned for a general who stays, given to the one beside him.

    The planner names the first general of the list, and a stay-put name dropped
    the walk itself (g1874 2026-12-26 14:24: ヴィーナス named, アテナ idle).
    """
    from docich.hanjuku_speedrun.hanjuku.os_layer.world import NAME
    out_of_reach = {*stay, *used, *away, chart.HERO, NAME, *(o.get('general') for o in candidates.values())}
    out = {}
    for key, order in candidates.items():
        source = order.get('source')
        there = [g for g in garrison.get(source) or () if g not in away]
        if order.get('general') in stay and order.get('general') in there and _walks_up(order):
            name = next((g for g in there if g not in out_of_reach), None)
            if name is not None:
                out_of_reach.add(name)
                leaving[source] = leaving.get(source, 0) + 1
                order = {**order, 'general': name}
        out[key] = order
    return out


def _note_walked_back(mem, orders):
    """Remember who was sent back from behind the front: no guard duty for him.

    The guard rules fill the castles he has just left, and would send him
    straight back to where he came from.
    """
    chapter = mem.get('chapter') or 0
    home, cells = chart.home_castle(chapter), chart.castles(chapter)
    names = {o['general'] for o in orders
             if _walks_up(o) and home in cells and o.get('source') in cells and o.get('target') in cells
             and _cells(chapter, home, o['source']) > _cells(chapter, home, o['target'])}
    if names - _walked_back(mem):
        mem['rta_walked_back'] = {'chapter': chapter, 'names': sorted(names | _walked_back(mem))}


def _walked_back(mem) -> set:
    row = mem.get('rta_walked_back') or {}
    return set(row.get('names') or ()) if row.get('chapter') == mem.get('chapter') else set()


def _hero_move(mem, garrison, owned):
    """The hero's own order to the hub, in front of everything else."""
    from docich.hanjuku_speedrun.hanjuku.strategy import routes
    hub = chart.hero_hub(mem.get('chapter') or 0)
    source = routes.hero_confirmed_castle(mem, owned)
    if (source in (None, hub) or not hero_follows(mem) or routes.source_unlisted(mem, source)
            or _pick(mem, chart.HERO, garrison.get(source) or (), _away(mem)) is None):
        return None
    hop = routes.transfer_hop(mem, source, hub, owned)
    if hop is None:
        return None
    return {'general': chart.HERO, 'source': source, 'target': hop, 'cards': [], 'after': None,
            'purpose': 'move', 'hero_hub_move': True, 'hub_first': True,
            'note': f'チャート11-hero: 主人公を{hub}へ移して将軍募集の拠点にする'}


def arrange(mem, candidates, request) -> dict:
    """The mechanical candidates with the matching rules' sorties in front."""
    found = matched(mem)
    if not found:
        return candidates
    from docich.hanjuku_speedrun.hanjuku.state.regions import world as _world
    from docich.hanjuku_speedrun.hanjuku.os_layer.world import NAME
    from docich.hanjuku_speedrun.hanjuku.strategy import routes
    owned = set(request.get('owned') or ())
    # One order from a castle missing in the game's own list drops the whole
    # plan (chapter 6 seed 3 2026-12-24: the same send came back every time, no
    # sortie for 2000 observations with eight generals idle at home).
    listed = {castle for castle in owned if not routes.source_unlisted(mem, castle)}
    garrison = request.get('garrison') or {}
    heading = [row['target'] for row in marches(mem).values()]
    boss_limit, boss_only = param(mem, 'boss_marches'), param(mem, 'boss_only', False)
    # Whether a boss march arrives depends on the castle it leaves from; with
    # every gate lost the others try as before.
    gates = set(param(mem, 'boss_gates', ())) & listed
    wave = boss_limit is not None and known_generals(mem) >= WAVE_ARMY
    if wave:
        boss_limit = None
    stay = set(param(mem, 'stay', ()))
    used, aimed, sends, leaving = set(), [], [], {}
    # A kept general is no guard either: a castle left to him alone loses him.
    _note_walked_back(mem, [o for o in candidates.values() if o.get('general') not in stay])
    short = short_handed(mem)
    walked = _walked_back(mem)
    if short:       # whoever is on his way to the front guards nothing
        walked = walked | {o.get('general') for o in candidates.values() if _walks_up(o)}
    away = _away(mem) | {g for names in garrison.values() for g in names or () if kept(g)}

    def strands(source):
        """Whether the next one out leaves a kept general alone, to be lost."""
        there = garrison.get(source) or ()
        return (spare(source) < 1 and any(map(kept, there))
                and chart.guard_free(chapter) and not chart.guard_free(chapter, measured=False))

    def can_leave(source):
        """One general stays; an army still counted as marching is not there."""
        there = set(garrison.get(source) or ()) - away
        here = len(there) - leaving.get(source, 0)
        heroes, keep = there & {chart.HERO, NAME}, param(mem, 'home_keep', 0)
        if keep and heroes and here - len(heroes) <= keep:
            return False
        if strands(source):
            return False
        return here >= chart.sender_min(chapter)

    def spare(source):
        """Generals who could still leave this castle, one staying behind."""
        return len(set(garrison.get(source) or ()) - away) - leaving.get(source, 0) - 1

    def waving(source):
        """Generals a boss wave may take from this castle."""
        names = set(garrison.get(source) or ()) - away
        return len(names) - leaving.get(source, 0) - _wave_stay(mem, names)

    def room(target):
        if not chart.is_boss_castle(target):
            if follow:      # a second army only behind a first one
                return 0 < heading.count(target) + aimed.count(target) < armies
            return target not in heading and target not in aimed
        planned = heading.count(target) + sum(o['target'] == target for o in sends)
        return boss_limit is None or planned < boss_limit

    def stand_in(wish):
        """The wish open to anybody at its castle when its own general is gone."""
        if (short and wish['general'] not in (ANY, chart.HERO) and wish.get('purpose') != 'move'
                and not chart.is_boss_castle(wish['target']) and missing(mem, wish['general'])):
            return {**wish, 'general': ANY, 'anybody': True}
        return wish

    def sources(wish):
        if wish['source'] != ANY:
            return [wish['source']] if wish['source'] in listed else []
        usable = gates if gates and chart.is_boss_castle(wish['target']) else listed & set(cells)
        behind = chart.gateway(chapter)
        if behind and wish['target'] in behind['back']:
            usable = usable & {behind['hub'], *behind['back']}
        return sorted(usable, key=lambda c: (_cells(chapter, c, wish['target']), c))

    chapter = mem.get('chapter') or 0
    cells = chart.castles(chapter)
    unread = {c for c in owned if garrison.get(c) in (None, [], ()) and (_world(mem).get('garrison') or {}).get(c) is None}
    now_guarded = situation(mem).get('guarded') or set()
    # One march in four never arrives (five runs of chapters 5 and 6,
    # 2026-12-24), and its castle then waited 2200 observations with seven
    # generals idle at home. Once every target has an army, idle ones follow.
    # Castles taken one after another: only the first one not held is marched on.
    later = [c for c in param(mem, 'focus', ()) if c not in owned][1:]
    follow = False
    armies = param(mem, 'armies', 2 if chapter >= FOLLOW_FROM else 1)
    passes = (False, *(True,) * (armies - 1))
    def chart_rows():
        for stage_late in (False, True):
            for f in passes:
                if stage_late and f:
                    continue
                for r in found:
                    if (r['id'].endswith('-stage')) != stage_late:
                        continue
                    for w in map(stand_in, r.get('send', ())):
                        # One name per pass: a relay moves everybody spare on,
                        # and a boss wave takes everybody who may leave. Seven
                        # stood idle at タタール, next to the boss, while the
                        # plan named one of them (g1841 2026-12-25 17:26).
                        for s in sources(w):
                            count = (max(1, spare(s)) if w.get('relay') else
                                     max(1, waving(s)) if wave and not f
                                     and chart.is_boss_castle(w['target']) else 1)
                            for _ in range(count):
                                yield f, w, r, s

    for follow, wish, rule, source in chart_rows():
        target = wish['target']
        if follow and (chart.is_boss_castle(target) or wish.get('purpose') == 'move'
                       or spare(source) < FOLLOW_SPARE):
            continue
        purpose = wish.get('purpose') or ('retake' if target in (request.get('lost') or ()) else 'attack')
        if purpose != 'move' and (target in owned or target in later):
            continue
        if wish.get('relay') is True:
            if not gates or target not in listed:
                continue
        elif not room(target):
            continue
        if wish.get('guard') is True and (target not in owned or target in now_guarded or target in heading
                                          or request.get('lost') and spare(source) < 1):
            continue        # while castles fall, a guard who leaves one empty only moves the gap
        # The starting party stands at home before any list was read; the
        # deploy flow still checks the named general on the live list.
        blind = source in unread and wish['general'] != ANY
        names = (wish['general'],) if blind else garrison.get(source) or ()
        if wish['general'] == ANY and not chart.is_boss_castle(target) and wish.get('anybody') is not True:
            names = [name for name in names if name not in stay]
        if wish.get('guard') is True:
            names = [name for name in names if name not in walked]
        if purpose != 'move' and chart.is_boss_castle(target):
            names = [name for name in names if not kept_from_boss(mem, name)]
        foe = _egg_defender(mem, target) if purpose != 'move' else None
        free = [name for name in names if name not in used]
        general = (_pick(mem, ANY, _egg_drop_senders(mem, free, foe, target), used)
                   or _pick(mem, ANY, _egg_drop_senders(mem, free, foe), used)
                   if foe and wish['general'] == ANY else None) or _pick(mem, wish['general'], names, used, target)
        if general is None:
            continue
        cards = wish['cards']
        if wish.get('anybody') is True and not any(_stock(mem).get(card) for card in cards):
            cards = ('ミックミー', 'ブラッキー', 'ダイチスイム')      # better than nothing
        stop = (chart.march_blocker(chapter, source, target, owned)
                if chapter >= FOLLOW_FROM and purpose != 'move' and not chart.is_boss_castle(target)
                and not routes.is_road(chapter) else None)
        if stop is not None and stop != source:
            # A march stops at our own castle on its way; the order was handed
            # to that castle's only general, who may not leave. Reinforce it:
            # from there the second one can go on.
            if spare(source) < 1 or spare(stop) > 0 or not room(stop) or follow:
                continue
            target, purpose, cards = stop, 'move', ()
        order = {'general': general, 'source': source, 'target': target,
                 'cards': _with_drop_card(
                     mem, (_boss_kit(mem, cards, general) if chart.is_boss_castle(target)
                           else _castle_kit(mem, cards, general, target if purpose != 'move' else None)),
                     general, foe if purpose != 'move' else None, target),
                 'after': None,
                 'purpose': purpose,
                 'note': f"チャート{rule['id']}: {general}で{target}へ"}
        refusal = chart_adjust.startable(order, request)
        if (refusal is not None and not (blind and refusal == 'general_unconfirmed_at_source')
                or not routes.order_allowed(mem, order, source)):
            continue
        if not blind and not can_leave(source):
            continue
        used.add(general)
        aimed.append(target)
        leaving[source] = leaving.get(source, 0) + 1
        sends.append(order)
    hero = _hero_move(mem, garrison, owned)
    if hero is not None:
        sends.insert(0, hero)
    elif chapter not in routes.HERO_GUARD_CHAPTERS and not param(mem, 'hero_home', False):
        # The mechanical planner already built the chapter's hero->hub move
        # (chapters 1/2/4/5/8). Run it before the chart's other sorties so
        # they cannot take the last companion it leaves behind. Chapters
        # 11/12 keep the mechanical escort-first sequence order.
        hero_candidate = next((o for o in candidates.values()
                               if isinstance(o, dict) and o.get('hero_hub_move') is True), None)
        if hero_candidate is not None:
            sends.insert(0, hero_candidate)
            general = hero_candidate.get('general')
            if isinstance(general, str):
                used.add(general)
            source = hero_candidate.get('source')
            if isinstance(source, str):
                leaving[source] = leaving.get(source, 0) + 1
            candidates = {k: o for k, o in candidates.items() if o is not hero_candidate}
    if chapter == 3:
        # A castle left empty on the way to the front is lost behind him: カシュー
        # left リグア alone and it fell four minutes later (g1874 2026-12-26 14:43).
        candidates = {key: o for key, o in candidates.items() if not (
            _walks_up(o) and spare(o.get('source')) < 1)}
    # A roster probe only reads the list and backs out; it sends nobody.
    candidates = {key: o for key, o in candidates.items()
                  if o.get('roster_probe') is True or not strands(o.get('source'))
                  or kept_hub_transfer(mem, o)}
    candidates = _stand_ins(candidates, garrison, stay, used, away | set(marches(mem)), leaving)
    _note_walked_back(mem, candidates.values())
    rest = [o for o in candidates.values()
            if o.get('general') not in used
            and (not kept(o.get('general')) or kept_hub_transfer(mem, o))
            # The first chapter's chart is measured as a whole; elsewhere the
            # generals it leaves over follow to the same castle.
            and (chapter != 1 or o.get('purpose') == 'move' or o.get('target') not in aimed)
            and not (o.get('purpose') == 'move' and param(mem, 'gate_moves', False)
                     and gates and o.get('target') not in gates and o.get('source_probe') is not True)
            and (o.get('purpose') == 'move' or o.get('source_probe') is True or o.get('target') not in later)
            and not (o.get('hero_hub_move') is True and param(mem, 'hero_home', False))
            and not (o.get('general') in stay
                     and not chart.is_boss_castle(o.get('target')))
            and (o.get('purpose') == 'move' or not boss_only or chart.is_boss_castle(o.get('target')))
            and (o.get('roster_probe') is True
                 or not (o.get('purpose') != 'move' and chart.is_boss_castle(o.get('target'))
                         and (not room(o.get('target'))
                              or gates and o.get('source') not in gates and o.get('source_probe') is not True)))]
    if wave:
        rest = _wave_guarded(mem, rest, garrison, leaving)
    if param(mem, 'chart_only', False):
        rest = [o for o in rest if o.get('purpose') == 'move']
    if param(mem, 'bare', False):
        rest = _bare(mem, sends, rest)
    else:
        sends, rest = [_filled(mem, o) for o in sends], [_filled(mem, o) for o in rest]
    kings = _king_wave(mem, garrison)
    if kings:
        named = {o['general'] for o in kings}
        rest = [*kings, *(o for o in rest if o.get('general') not in named)]
    hidden, hidden_probe = hidden_army(mem), None
    if hidden is not None and not kings:
        site = next((s for s in _kings_open(mem) if routes.allowed(mem, hidden, s)), None)
        probe_first = site is None
        if site is None:
            # Any castle still to be taken will do: the list is read, nobody leaves.
            enemy = sorted((c for c in cells if c not in owned and routes.allowed(mem, hidden, c)),
                           key=lambda c: (chart.is_boss_castle(c), _cells(chapter, hidden, c), c))
            site = enemy[0] if enemy else None
        if site is not None:
            rest = [{'general': chart_adjust.PROBE_GENERAL, 'source': hidden, 'target': site, 'cards': [],
                     'after': None, 'purpose': 'attack', 'source_probe': True, 'roster_probe': True,
                     'note': f'暫定: {hidden}の将軍一覧を読んで募集した将軍を確認する'},
                    *(o for o in rest if o.get('roster_probe') is not True)]
            if probe_first:
                hidden_probe, rest = rest[0], rest[1:]
    if (boss_only and (not sends or chapter == 9)) or reads_stops(mem):
        probe = _arrival_probe(mem, owned)
        if probe is not None:
            rest = [probe, *(o for o in rest if o.get('source') != probe['source']
                             or o.get('roster_probe') is not True)]
    ordered_sends = list(sends)
    if chapter == 9 and boss_only:
        receipts = [o for o in rest if o.get('arrival_receipt') is True]
        if receipts:
            receipt_ids = {id(o) for o in receipts}
            rest = [o for o in rest if id(o) not in receipt_ids]
            first_move = next((n for n, o in enumerate(sends)
                               if o.get('purpose') == 'move'), len(sends))
            first_relay = next((n for n, o in enumerate(sends)
                                if o.get('purpose') == 'move'
                                and str(o.get('note') or '').startswith('チャート9-relay')),
                               first_move)
            ordered_sends[first_relay:first_relay] = receipts
    else:
        # The chart built its own boss/castle waves, so the mechanical boss
        # picker's v2397 urgency rule never saw these receipts.  Lift only a
        # receipt whose unread move is already inside that window; an ordinary
        # due read still waits behind the chart's sorties.
        urgent = [o for o in rest if o.get('arrival_receipt') is True
                  and routes.urgent_arrival_receipt(mem, o.get('source'), cooldown=True)]
        if urgent:
            urgent_ids = {id(o) for o in urgent}
            rest = [o for o in rest if id(o) not in urgent_ids]
            ordered_sends = [*urgent, *ordered_sends]
    ids = [rule['id'] for rule in found]
    key = [ids, [[o['general'], o['source'], o['target']] for o in sends]]
    if mem.get('rta_chart_seen') != key:
        mem['rta_chart_seen'] = key
        _record(mem, 'rta_chart', observed_metric={'rules': ids, 'sends': key[1],
                                                   'mechanical': len(rest)},
                reason='今の状況に合うスピードランチャートの規則で出撃順を決める' if sends
                else '出撃を決める規則が今の状況に無いため、機械計画の候補を使う')
    return {f"{o['purpose']}_{n}": o for n, o in enumerate(
        (*([hidden_probe] if hidden_probe else []), *ordered_sends, *rest), 1)}
