"""Value-aware retreat policy for a currently observed ordinary melee.

Owner 2026-10-15: keep clearly favourable fights, protect strong generals
sooner, and accept more risk for weak or *observed* eggless generals.
Owner 2026-11-04: a general at 20/82 HP with six whole soldiers and a
combat-weighted melee lead (g1133 ヴィーナス 20 vs ココット 24, score
960 vs 672) must not retreat on the opening-HP fraction alone; the soldier
pool is still unspent and the legacy quarter-HP clause ignored it.
The thresholds below are policy choices, not a damage formula or win odds.
Resource selection, the hero, summons, bosses and unread panels retain the
existing safety path. This module never reads a frame or sends pad input.
"""
from __future__ import annotations

from ... import hanjuku_chart as chart, hanjuku_reference as reference
from ..os_layer.world import NAME


def _is_hero_general(ally):
    """The player character's measured/name-entry aliases.

    Missing, unread or unknown general names are deliberately not heroic:
    retreat permission is fail-closed because choosing it for the wrong actor
    can lose a general or stall the battle menu.
    """
    return ally in (NAME, 'しゅじんこう', 'しじんこう')


RETREAT_STRONG_MIN_MAX_HP = 60
RETREAT_STRONG_MIN_COMBAT = 14
RETREAT_HIGH_HP_MIN_MAX_HP = 80
RETREAT_HIGH_HP_MIN_COMBAT = 12


def retreat_allowed_general(ally):
    """Whether the owner permits this actor to use the retreat row.

    The hero always may. Other generals must be strong *and* statically
    egg-bearing; a consumed or broken egg does not turn a strong general
    expendable mid-battle. Unread, missing or unlisted names fail closed.
    """
    if _is_hero_general(ally):
        return True
    if not isinstance(ally, str) or not ally:
        return False
    stats = reference.general_strength(ally)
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
    return not _is_hero_general(ally) and retreat_allowed_general(ally)


STRONG_COMBAT = 10
STRONG_MAX_HP = 75
WEAK_COMBAT = 6
WEAK_MAX_HP = 40
STRONG_RETREAT_HP = 18
STRONG_RETREAT_PERCENT = 50
EXPENDABLE_RETREAT_HP = 4
EXPENDABLE_RETREAT_PERCENT = 20
HOPELESS_MELEE_RATIO = 4
MELEE_ADVANTAGE_RATIO_TENTHS = 13  # 1.3x combat-weighted force with soldiers read


def _strength(name):
    if not isinstance(name, str) or not name:
        return None
    value = reference.general_strength('しゅじんこう' if name == NAME else name)
    if (value is None or len(value) < 2
            or type(value[0]) is not int or value[0] <= 0
            or type(value[1]) is not int or not 1 <= value[1] <= 15):
        return None
    return value[0], value[1]


def retreat_profile(cur):
    """Strong status wins over egglessness; missing eggs never mean zero."""
    name = cur.get('ally')
    stats = _strength(name)
    if _is_hero_general(name):
        kind, basis = 'hero', 'game_over_protection'
    elif stats is None:
        kind, basis = 'unknown', 'unread_general_strength'
    elif stats[1] >= STRONG_COMBAT or stats[0] >= STRONG_MAX_HP:
        kind, basis = 'strong', 'general_combat_or_max_hp'
    elif cur.get('own_egg_zero_observed') is True:
        kind, basis = 'expendable', 'observed_egg_zero'
    elif stats[1] <= WEAK_COMBAT or stats[0] <= WEAK_MAX_HP:
        kind, basis = 'expendable', 'low_general_combat_or_max_hp'
    else:
        kind, basis = 'ordinary', 'ordinary_general'
    return {'class': kind, 'basis': basis,
            'max_hp': stats[0] if stats else None,
            'combat': stats[1] if stats else None}


def _live_melee(cur):
    """Use current bounded HP/troops, never a saved monster or unknown army."""
    if (cur.get('side') != 'attack'
            or (cur.get('hero_retreat') or {}).get('selected')
            or cur.get('ally') is None or _is_hero_general(cur.get('ally'))
            or cur.get('enemy') in chart.BOSSES.values()
            or cur.get('enemy') in reference.BOSS_GENERALS
            or cur.get('egg_battle') or cur.get('card_summon_observed')
            or cur.get('enemy_summon_observed')
            or cur.get('card_hp_unread') or cur.get('card_context_unclassified')
            or cur.get('card_soldiers_current') is not True
            or cur.get('card_flow') or cur.get('event_duel')):
        return False
    ally, enemy = _strength(cur.get('ally')), _strength(cur.get('enemy'))
    if ally is None or enemy is None:
        return False
    hp, enemy_hp = cur.get('ally_hp'), cur.get('enemy_hp')
    return (type(hp) is int and 0 < hp <= ally[0]
            and type(enemy_hp) is int and 0 < enemy_hp <= enemy[0]
            and all(type(cur.get(key)) is int and 0 <= cur[key] <= 6
                    for key in ('ally_soldiers', 'enemy_soldiers')))


def _resources_exhausted(cur):
    """Risk tolerance must not skip an untried egg or an active card plan."""
    rescue = cur.get('survival')
    return (isinstance(rescue, dict) and rescue.get('exhausted') is True
            and not rescue.get('cards_uncertain')
            and not cur.get('planned_cards') and not cur.get('card_flow')
            and not (cur.get('own_egg_positive_observed') is True
                     and not rescue.get('egg_attempted')))


def _dominant_melee(cur, balance, hp_floor):
    """Remaining force, not percentage lost since an arbitrary opening."""
    hp, enemy = cur['ally_hp'], cur['enemy_hp']
    values = [balance.get(key) for key in
              ('ally_force', 'enemy_force', 'ally_melee_score', 'enemy_melee_score')]
    return (balance.get('soldiers_current') is True
            and all(type(value) is int and value > 0 for value in values)
            and hp > hp_floor and hp > 2 * enemy
            and values[0] > 2 * values[1] and values[2] > 2 * values[3])


def _quarter_hp_retreat(cur, profile):
    """The legacy final clause this module may refute, and only that one.

    _default_retreat_needed otherwise owns the resource, summon, boss and
    hero safety paths; refuting a retreat here must not relax those.
    """
    start, hp, enemy = (cur.get(key) for key in
                        ('start_ally_hp', 'ally_hp', 'enemy_hp'))
    return (type(start) is int and type(hp) is int and type(enemy) is int
            and 0 < hp < enemy
            and hp * 4 <= start <= (profile.get('max_hp') or 0))


def _measured_melee_advantage(cur, balance):
    """Whole soldiers plus a clear combat-weighted lead is not a defeat.

    The soldier pool absorbs damage before the general (10 HP each), so the
    general's HP fraction alone understates a fight that has not touched the
    army yet. Only a current panel with both soldier counts read counts.
    """
    from .battle import GENERAL_CRITICAL_RETREAT_HP
    if balance.get('soldiers_current') is not True:
        return False
    ours, theirs = balance.get('ally_melee_score'), balance.get('enemy_melee_score')
    hp = cur.get('ally_hp')
    return (type(hp) is int and hp > GENERAL_CRITICAL_RETREAT_HP
            and type(ours) is int and type(theirs) is int and ours > 0 and theirs > 0
            and ours * 10 >= theirs * MELEE_ADVANTAGE_RATIO_TENTHS)


def _hopeless_attack_melee(cur, balance):
    """#3042: spent resources against a far stronger defender is not a risk to take.

    g1075 2026-10-30 00:57: ビシソワーズ (27, combat 3) attacking ゼウス
    (85, combat 13) had used her egg and cards; the open menu offered
    たいきゃく at HP 27 (melee score 81 vs 949), but the HP threshold waited.
    HP fell 27 -> 18 -> 8 -> 0 in about two seconds. Attacks won at about
    2x behind, so only a 4x measured gap retreats. Owner 2026-10-30: weak
    generals retreat here too, ahead of the expendable HP-4 tolerance.
    """
    if (cur.get('side') != 'attack' or cur.get('ally') is None or _is_hero_general(cur.get('ally'))
            or cur.get('enemy') in chart.BOSSES.values()
            or cur.get('enemy') in reference.BOSS_GENERALS
            or cur.get('egg_battle') or cur.get('card_summon_observed')
            or cur.get('enemy_summon_observed')
            or cur.get('card_hp_unread') or cur.get('card_context_unclassified')
            or cur.get('event_duel') or (cur.get('hero_retreat') or {}).get('selected')
            or not _resources_exhausted(cur)):
        return False
    ours, theirs = balance.get('ally_melee_score'), balance.get('enemy_melee_score')
    hp = cur.get('ally_hp')
    return (type(hp) is int and hp > 0 and type(ours) is int and type(theirs) is int
            and ours > 0 and theirs >= HOPELESS_MELEE_RATIO * ours)


def _result(cur, profile, needed, reason, *, active=False, hp_floor=None, percent=None):
    # A fresh assessment is diagnostic state, never a cached permission.
    # All values are bounded policy labels/numbers; no new input/log channel.
    cur['retreat_assessment'] = {**profile, 'needed': bool(needed), 'reason': reason,
                               'threshold_active': active, 'critical_hp': hp_floor,
                               'retreat_percent': percent}
    return bool(needed)


def retreat_needed(cur):
    """Preserve resource-first safety, then compare value and current forces."""
    # Late import avoids a cycle and keeps the compatibility facade's test
    # rebinding pointed at the owning rules module.
    from . import battle as rules

    profile = retreat_profile(cur)
    baseline = rules._default_retreat_needed(cur)
    if _hopeless_attack_melee(cur, rules._melee_balance(cur)):
        return _result(cur, profile, True, 'hopeless_attack_melee', active=True)
    if not _live_melee(cur):
        return _result(cur, profile, baseline, 'existing_guard_unclassified_or_special')

    exhausted = _resources_exhausted(cur)
    risk_tolerant = profile['class'] == 'expendable' and exhausted
    floor = EXPENDABLE_RETREAT_HP if risk_tolerant else rules.GENERAL_CRITICAL_RETREAT_HP
    balance = rules._melee_balance(cur)
    if _dominant_melee(cur, balance, floor):
        return _result(cur, profile, False, 'measured_remaining_force_advantage',
                       active=True, hp_floor=floor)
    # g1133 2026-11-04 15:05 ジュメルズ: ヴィーナス 20/82 vs ココット 24 with
    # six soldiers each scored 960 vs 672 (combat 12 vs 8) yet the legacy
    # quarter-HP clause retreated without ever reading the intact army.
    if (_quarter_hp_retreat(cur, profile)
            and _measured_melee_advantage(cur, balance)):
        return _result(cur, profile, False, 'measured_melee_advantage_intact_soldiers',
                       active=True, hp_floor=rules.GENERAL_CRITICAL_RETREAT_HP)

    # Keep the ordinary rescue/retreat sequence until real resources have
    # been checked. A chart plan, unknown cards or an untried positive egg
    # must not be thrown away to implement a preservation preference.
    start, hp, enemy = (cur.get(key) for key in ('start_ally_hp', 'ally_hp', 'enemy_hp'))
    if (not exhausted or type(start) is not int
            or not hp <= start <= profile['max_hp']):
        return _result(cur, profile, baseline, 'existing_resource_first_guard')

    if profile['class'] == 'strong':
        behind = hp < enemy or rules._combat_behind(cur)
        threshold = (hp <= STRONG_RETREAT_HP
                     or (behind and hp * 100 <= profile['max_hp'] * STRONG_RETREAT_PERCENT))
        return _result(cur, profile, baseline or threshold, 'protect_strong_general',
                       active=True, hp_floor=STRONG_RETREAT_HP, percent=STRONG_RETREAT_PERCENT)
    if risk_tolerant:
        threshold = (hp <= EXPENDABLE_RETREAT_HP
                     or (hp < enemy and hp * 100 <= start * EXPENDABLE_RETREAT_PERCENT))
        return _result(cur, profile, threshold, 'accept_risk_after_resources_exhausted',
                       active=True, hp_floor=EXPENDABLE_RETREAT_HP,
                       percent=EXPENDABLE_RETREAT_PERCENT)
    return _result(cur, profile, baseline, 'existing_ordinary_guard')
