"""Shared boss/relay camp policy."""
from __future__ import annotations

# docich#3659: the #3505 boss-adjacent camp exemption was indefinite, so a
# general camped on the boss castle could neither be recalled nor re-ordered
# toward it (no camp->boss route exists). Bound the exemption: after this many
# consecutive months the monthly pass queues the recall again, returning him
# to the planner's garrison pool so a later boss wave can send him.
BOSS_CAMP_EXEMPT_MONTHS = 3

# v1946 relay budget: a chapter-10 White House wall-surrounds camp needs up
# to four monthly boss_move legs (north corner -> alcove/side -> south road
# -> gate -> boss), which the three-month exemption cannot cover. Chapter
# 10 boss/relay sieges get two extra months (max 5), other chapters keep 3.
CH10_WH_RELAY_EXTRA_MONTHS = 2


def _ch10_whitehouse_relay_camp(info, chapter=None):
    """A chapter-10 camp inside the White House ring but bound to no castle.

    v1946 relay: the wall corners / south road a boss_move leg lands on do
    not bind to the boss (or any castle) in the roster marker — only
    ``marker_field`` remains. Such a camp is part of the boss march, not a
    straggler: marching it on monthly (``boss_move`` goal ``ボス``) walks it
    around the wall leg by leg. A camp bound to a normal castle keeps that
    castle's handling, and an injured/unmeasured one is not a relay camp:
    it falls through to the ordinary recall home. ``mapping.field`` is
    deliberately not used — it exists only when something bound.
    """
    if (chapter or 0) != 10 or not isinstance(info, dict):
        return False
    marker = info.get('marker')
    if not isinstance(marker, dict) or marker.get('castle_candidate'):
        return False
    field = marker.get('marker_field')
    if (not isinstance(field, (list, tuple)) or len(field) != 2
            or any(type(axis) not in (int, float) for axis in field)):
        return False
    from ... import hanjuku_chart as chart
    if not chart.in_ch10_wh_area(field):
        return False
    if info.get('broken') is True:
        return False
    hp, maximum = info.get('hp'), info.get('max_hp')
    return (type(hp) is int and type(maximum) is int
            and maximum > 0 and hp > maximum // 2)


def _boss_camp_holds_siege(info, chapter=None):
    """Whether a boss-adjacent camp still justifies keeping the general there.

    #3505/#3512: a general camped just outside the boss castle is part of an
    in-progress boss attack; a monthly recall would cancel it. A broken egg is
    the signal for the repair task below, but that task only starts from a
    verified castle, so a boss-adjacent camp can never satisfy it. Leaving him
    camped pins him indefinitely (live g1153 2026-11-07: ヴィーナス HP3/82,
    broken, camped at けっかい and never recalled). Recall him so the next
    monthly pass can repair him. An unread broken flag keeps the old exemption
    (never recall on unknown evidence).

    v1946: a chapter-10 relay camp inside ``CH10_WH_AREA`` bound to no
    castle (``_ch10_whitehouse_relay_camp``) also holds the siege — it is a
    boss march resting at a wall waypoint, not a straggler.
    """
    from ... import hanjuku_chart as chart
    marker = info.get('marker')
    candidate = marker.get('castle_candidate') if isinstance(marker, dict) else None
    if (isinstance(candidate, str) and chart.is_boss_castle(candidate)
            and info.get('broken') is not True):
        return True
    return _ch10_whitehouse_relay_camp(info, chapter)


def _boss_move_ready(info, chapter=None):
    """A siege-holding camper healthy enough to march on to the boss again.

    #3505: the exemption keeps the siege, but an intact general (アルテミス
    49/49 in the report) sitting three months still loses the boss fight.
    Send him on via the camp menu's いどう instead; an injured or unmeasured
    one keeps the plain exemption (負傷時は従来どおり).
    """
    hp, maximum = info.get('hp'), info.get('max_hp')
    return (_boss_camp_holds_siege(info, chapter)
            and type(hp) is int and type(maximum) is int
            and maximum > 0 and hp > maximum // 2)
