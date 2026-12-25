"""Who stands in an enemy castle, as its own information panel listed them.

Owner 2026-12-25: right after a launch the field cursor still sits on the
target, and A opens that castle's panel. Until then only the generals the
chapter starts with are known. ``flows.castle_look`` reads the panel; this
module keeps the list and answers the planners.
"""
from __future__ import annotations


def record(mem, castle):
    """The list read this chapter, or None. ``generals`` maps a name to its egg icon."""
    row = (mem.get('castle_rosters') or {}).get(castle)
    if (not isinstance(row, dict) or row.get('chapter') != mem.get('chapter')
            or not isinstance(row.get('names'), list) or castle in (mem.get('captured') or ())):
        return None
    return row


def store(mem, castle, names, eggs, *, complete):
    mem.setdefault('castle_rosters', {})[castle] = {
        'names': list(names), 'eggs': [name for name in names if name in eggs],
        'complete': bool(complete), 'chapter': mem.get('chapter'), 'tick': int(mem.get('tick') or 0)}


def forget(mem, castle):
    """The castle changed hands: whoever stood there is gone."""
    (mem.get('castle_rosters') or {}).pop(castle, None)


def note_fight(mem, castle, general, hp):
    """The fallen leave the list; the one who still stands is met first next time."""
    row = record(mem, castle)
    if row is None or type(hp) is not int:
        return
    known = general in row['names']
    names = [name for name in row['names'] if name != general]
    if hp > 0:
        names.append(general)
        if not known:
            from docich.hanjuku_speedrun.hanjuku_egg_reference import enemy_egg_triggers
            if enemy_egg_triggers(general).has_egg is not False:
                row['eggs'] = [*row['eggs'], general]
    row['names'] = names
    row['eggs'] = [name for name in row['eggs'] if name in names]


def in_fight_order(mem, castle):
    """Expected order of the defenders: from the foot of the list upwards.

    Inferred, not proven: the generals a chapter places last to fight (ジン,
    マルガリータ, カイン) head the list.
    """
    row = record(mem, castle)
    return list(reversed(row['names'])) if row else []


def expected(mem, castle):
    """The opponent to plan for: the first with an egg, else the first to fight."""
    row = record(mem, castle)
    names = in_fight_order(mem, castle)
    return next((name for name in names if name in row['eggs']), names[0] if names else None)


def eggless(mem, castle):
    """True or False from the panel's egg icons; None while the castle was never read."""
    row = record(mem, castle)
    if row is None or not row['names']:
        return None
    return bool(row.get('complete')) and not row['eggs']
