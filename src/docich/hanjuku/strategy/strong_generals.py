"""Static repair/retreat eligibility shared by strategy, flows and judgment.

This module reads only reference data and fixed policy constants. It neither
reads a frame nor builds pad input, so lower strategy code can use the same
actor set as battle judgment.
"""
from __future__ import annotations

from ... import hanjuku_reference as reference
from ..os_layer.world import NAME

RETREAT_STRONG_MIN_MAX_HP = 60
RETREAT_STRONG_MIN_COMBAT = 14
RETREAT_HIGH_HP_MIN_MAX_HP = 80
RETREAT_HIGH_HP_MIN_COMBAT = 12
# Owner 2026-12-22: 「卵保護は９わだけ外して（家への経路が障害物まみれな
# ため、時間がかかるので無視したい）」. This excludes only the house repair
# dispatch; battle retreat protection is unchanged.
EGG_REPAIR_EXCLUDED_CHAPTERS = frozenset({9})
# Owner 2026-12-22: 「アクアビット・ラターシュは保護将軍から除外して」.
# The exact roster spelling of the second name includes a space. These two keep
# the normal strong-general value assessment, but leave the shared
# retreat/repair protection set.
RETREAT_PROTECTION_EXCLUDED_GENERALS = frozenset({'アクアビット', 'ラ ターシュ'})


def egg_repair_chapter_allowed(chapter):
    """Whether the house repair sequence may act in this chapter."""
    return chapter not in EGG_REPAIR_EXCLUDED_CHAPTERS


def is_hero_general(ally):
    """The player character's measured/name-entry aliases."""
    return ally in (NAME, 'しゅじんこう', 'しじんこう')


def strong_statically_egg_bearing_general(ally, strength_lookup=None):
    """Whether ``ally`` is in the owner-approved strong egg-bearing protection set."""
    if (not isinstance(ally, str) or not ally or is_hero_general(ally)
            or ally in RETREAT_PROTECTION_EXCLUDED_GENERALS):
        return False
    lookup = strength_lookup or reference.general_strength
    stats = lookup(ally)
    if (stats is None or len(stats) < 4
            or type(stats[0]) is not int or type(stats[1]) is not int
            or stats[3] == '－'):
        return False
    return bool((stats[0] >= RETREAT_STRONG_MIN_MAX_HP
                 and stats[1] >= RETREAT_STRONG_MIN_COMBAT)
                or (stats[0] >= RETREAT_HIGH_HP_MIN_MAX_HP
                    and stats[1] >= RETREAT_HIGH_HP_MIN_COMBAT))


def strong_egg_repair_allowed_general(ally):
    """Whether the broken-egg house sequence may dispatch this general.

    Owner 2026-12-22: repair is limited to the strong statically egg-bearing
    generals already protected by the retreat row. The hero is deliberately
    outside this sequence even though ``retreat_allowed_general`` permits him.
    """
    return strong_statically_egg_bearing_general(ally)
