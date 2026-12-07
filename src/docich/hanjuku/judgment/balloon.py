"""Balloon Finch: measured survival and bounded no-damage-evidence fallback.

Positive, observed turn losses set the three-hit budget. With no positive
sample, use a generous, explicitly *unproven* reserve instead of waiting for
HP 9999 forever. Shout's own halving is never treated as enemy damage.
"""
from __future__ import annotations

BALLOON_SURVIVAL_HITS = 3
BALLOON_UNMEASURED_SHOUT_HP = 6144
BALLOON_ZERO_LOSS_SHOUT_HP = 4096
BALLOON_ZERO_LOSS_REQUIRED_SAMPLES = 2
BALLOON_MIN_POST_SHOUT_HP = 512
# A high-damage enemy can keep the post-inflation HP below every shout
# threshold forever. Bound the recovery loop itself: after three resolved
# consecutive inflates, spend one turn on シャウト even if the ideal reserve
# was never reached.
BALLOON_MAX_CONSECUTIVE_INFLATES = 3
# Owner 2026-11-24: against ファイナルゼリー, once ふくらむ has raised our HP to
# at least 1000, keep shouting until the opponent is gone instead of alternating
# back to ふくらむ after each shout halves our own HP below the target.
BALLOON_FINAL_JELLY_SHOUT_HP = 1000
BALLOON_FINAL_JELLY = 'ファイナルゼリー'
_STATE_KEY = 'balloon_finch_survival'
# A summon-only fight has no normal battle record. Keep the survival state on
# the monster menu's own scope, as omedetori does, instead of falling back to
# an unreachable HP9999 target forever.
_MENU_KEY = 'balloon_finch_survival_menu'


def _hp(value, max_hp):
    return type(value) is int and 0 < value <= max_hp


def _fresh_state(scope):
    return {'scope': scope, 'damage': 0, 'samples': 0, 'zero_samples': 0,
            'inflates': 0}


def _scoped_state(container, key, scope, max_hp):
    state = container.get(key)
    if (not isinstance(state, dict) or state.get('scope') != scope
            or type(state.get('damage')) is not int
            or not 0 <= state['damage'] < max_hp
            or type(state.get('samples')) is not int or state['samples'] < 0
            or type(state.get('zero_samples', 0)) is not int
            or state.get('zero_samples', 0) < 0
            or type(state.get('inflates', 0)) is not int
            or state.get('inflates', 0) < 0):
        state = container[key] = _fresh_state(scope)
    else:
        # Preserve positive-damage evidence from previous deployments.
        state.setdefault('zero_samples', 0)
        state.setdefault('inflates', 0)
        if type(state.get('turn_closed', False)) is not bool:
            state.pop('turn_closed', None)
    return state


def _state(mem, ally, enemy, max_hp):
    battle = mem.get('battle')
    if (ally is None or enemy is None or ally.name != 'バルーンフィンチ'
            or not _hp(ally.hp, max_hp) or not _hp(enemy.hp, max_hp)):
        if isinstance(battle, dict):
            battle.pop(_STATE_KEY, None)
        mem.pop(_MENU_KEY, None)
        return None
    if (isinstance(battle, dict) and isinstance(battle.get('ally'), str)
            and isinstance(battle.get('enemy'), str)):
        scope = [battle['ally'], battle['enemy'], ally.name, enemy.name]
        return _scoped_state(battle, _STATE_KEY, scope, max_hp)
    # No trustworthy normal battle record (a summon-only fight, a season-king
    # entry, or a hot reconnect). A pair-only menu scope survives interleaved
    # enemy skill menus instead of losing the inflate count on every enemy turn.
    menu_scope = mem.get('monster_menu_choice_scope')
    if (isinstance(menu_scope, list) and len(menu_scope) == 3
            and menu_scope[0] in ('ally', 'enemy', None)
            and isinstance(menu_scope[1], str) and isinstance(menu_scope[2], str)):
        pair_scope = ['menu_pair', ally.name, enemy.name]
        legacy_scope = ['menu', 'ally', menu_scope[1], menu_scope[2], ally.name, enemy.name]
        existing = mem.get(_MENU_KEY)
        if isinstance(existing, dict) and existing.get('scope') == legacy_scope:
            existing['scope'] = list(pair_scope)
        if menu_scope[0] == 'ally' or (isinstance(existing, dict)
                                       and existing.get('scope') == pair_scope):
            return _scoped_state(mem, _MENU_KEY, pair_scope, max_hp)
    return None


def balloon_turn_boundary(mem):
    """Mark that the monster menu closed, so one command turn may resolve.

    HP can be unchanged after a full turn when inflation and the enemy hit
    exactly cancel out. HP evidence alone therefore cannot count that turn;
    the orchestrator calls this when the menu leaves the foreground.
    """
    battle = mem.get('battle')
    states = []
    if isinstance(battle, dict):
        states.append(battle.get(_STATE_KEY))
    states.append(mem.get(_MENU_KEY))
    for state in states:
        if (isinstance(state, dict)
                and (isinstance(state.get('pending'), dict)
                     or isinstance(state.get('unverified_pending'), dict))):
            state['turn_closed'] = True


def _sample(state, loss):
    if loss == 0:
        state['zero_samples'] += 1
    elif loss > 0:
        state['damage'] = max(state['damage'], loss)
        state['samples'] += 1


def _resolve_pending(state, hp, max_hp):
    confirmed = state.get('pending')
    unverified = state.get('unverified_pending')
    has_confirmed = isinstance(confirmed, dict)
    pending = confirmed if has_confirmed else unverified
    if not isinstance(pending, dict):
        return
    # Legacy/manual receipts may carry an explicit confirmed=False marker even
    # though current code keeps those attempts in unverified_pending instead.
    cursor_confirmed = has_confirmed and pending.get('confirmed', True) is not False
    old = pending.get('hp')
    if not _hp(old, max_hp) or pending.get('action') not in ('skill1', 'skill2'):
        state.update(damage=0, samples=0, zero_samples=0, inflates=0)
        state.pop('pending', None)
        state.pop('unverified_pending', None)
        state.pop('turn_closed', None)
        return
    closed = state.get('turn_closed') is True
    if hp == old and not closed:
        return
    state.pop('pending', None)
    state.pop('unverified_pending', None)
    state.pop('turn_closed', None)
    if pending['action'] == 'skill1':
        state['inflates'] = int(state.get('inflates') or 0) + 1
    else:
        state['inflates'] = 0
    # A predicted cursor is only an attempt. It may count toward the bounded
    # recovery loop, but it never becomes damage evidence.
    if not cursor_confirmed or hp == old:
        return
    if pending['action'] == 'skill1':
        if not old < hp <= min(2 * old, max_hp):
            # Failed/unobserved inflation: old estimates may be too small, so
            # clear them rather than guessing.
            state.update(damage=0, samples=0, zero_samples=0)
        elif 2 * old <= max_hp:
            # Verified zero loss is a valid observation, not a guarantee that
            # the next enemy attack also misses.
            _sample(state, 2 * old - hp)
    else:
        # The own-HP half is an expected part of シャウト, not enemy damage.
        # Residual loss gives a conservative bound.
        expected = (old + 1) // 2
        if _hp(hp, max_hp) and hp <= expected:
            _sample(state, 2 * (expected - hp))


def balloon_assessment(mem, ally, enemy, max_hp):
    """Choose a bounded early shout; distinguish proven and unproven reserves.

    An observed uncapped inflate yields 2*old-new: a conservative turn-loss
    estimate even if the enemy attacks before inflation. An observed shout
    yields at most old/2 HP, so double the residual loss to cover attack-before-
    shout ordering. Neither formula covers unobserved stronger attacks.

    ファイナルゼリー is the owner-requested exception (2026-11-24): after one
    inflation reaches 1000 HP, keep shouting instead of alternating back to
    ふくらむ when the shout halves our own HP below 1000.
    """
    state = _state(mem, ally, enemy, max_hp)
    hp = ally.hp if ally is not None else None
    if state is not None:
        _resolve_pending(state, hp, max_hp)
    damage = state['damage'] if state is not None else 0
    zeros = state['zero_samples'] if state is not None else 0
    inflates = state['inflates'] if state is not None else 0
    buffered = (5 * damage + 3) // 4 if damage else None
    required = BALLOON_SURVIVAL_HITS * buffered if buffered is not None else None
    if required is not None:
        reserve = max(required, BALLOON_MIN_POST_SHOUT_HP)
        target = min(max_hp, 2 * (reserve + 1))
        early = _hp(hp, max_hp) and hp // 2 > reserve
    elif state is not None:
        # Explicitly cautious heuristics, not proof of surviving three hits.
        # The unknown route also handles missed/read-unavailable cursors.
        target = min(max_hp, (BALLOON_ZERO_LOSS_SHOUT_HP
                              if zeros >= BALLOON_ZERO_LOSS_REQUIRED_SAMPLES
                              else BALLOON_UNMEASURED_SHOUT_HP))
        early = _hp(hp, max_hp) and hp >= target
    else:
        target, early = max_hp, False
    capped = _hp(hp, max_hp) and hp == max_hp
    post_shout_hp = hp // 2 if _hp(hp, max_hp) else None
    if (state is not None and enemy is not None
            and enemy.name == BALLOON_FINAL_JELLY and _hp(hp, max_hp)):
        # Latch the route: the first shout halves our own HP below 1000, and
        # the owner wants the remaining turns to keep shouting, not re-inflate.
        if hp >= BALLOON_FINAL_JELLY_SHOUT_HP:
            state['final_jelly_shout'] = True
        shouting = bool(state.get('final_jelly_shout'))
        capped_inflate = not shouting and inflates >= BALLOON_MAX_CONSECUTIVE_INFLATES
        return {
            'action': 'skill2' if (shouting or capped_inflate) else 'skill1',
            'rule': ('final_jelly_shout' if shouting else
                     'inflate_cap_shout' if capped_inflate else
                     'final_jelly_inflate'),
            'target_hp': BALLOON_FINAL_JELLY_SHOUT_HP,
            'incoming_damage': damage or None,
            'buffered_damage': None,
            'survival_hits': BALLOON_SURVIVAL_HITS,
            'post_shout_hp': hp // 2,
            'damage_samples': state['samples'],
            'zero_loss_samples': zeros,
            'consecutive_inflates': inflates,
        }
    if state is not None and inflates >= BALLOON_MAX_CONSECUTIVE_INFLATES and not (early or capped):
        return {'action': 'skill2', 'rule': 'inflate_cap_shout',
                'target_hp': target, 'incoming_damage': damage or None,
                'buffered_damage': buffered,
                'survival_hits': BALLOON_SURVIVAL_HITS,
                'post_shout_hp': post_shout_hp,
                'damage_samples': state['samples'],
                'zero_loss_samples': zeros,
                'consecutive_inflates': inflates}
    if capped:
        rule = 'hp_cap'
    elif early and damage:
        rule = 'survival_buffer'
    elif early:
        rule = ('observed_zero_reserve' if zeros >= BALLOON_ZERO_LOSS_REQUIRED_SAMPLES
                else 'unmeasured_reserve')
    else:
        rule = ('recover_buffer' if damage else
                'recover_unmeasured' if state is not None else 'damage_unknown')
    return {'action': 'skill2' if early or capped else 'skill1',
            'rule': rule, 'target_hp': max_hp if capped else target,
            'incoming_damage': damage or None, 'buffered_damage': buffered,
            'survival_hits': BALLOON_SURVIVAL_HITS,
            'post_shout_hp': post_shout_hp,
            'damage_samples': state['samples'] if state is not None else 0,
            'zero_loss_samples': zeros,
            'consecutive_inflates': inflates}


def balloon_command_selected(mem, ally, enemy, action, max_hp, *, cursor_confirmed=True):
    """Remember one command attempt, distinguishing measured cursors.

    A predicted cursor is not damage evidence, but it still counts toward the
    bounded inflate loop once a later HP change or menu boundary resolves the
    turn; otherwise an unreadable cursor could keep ふくらむ selected forever.
    """
    state = _state(mem, ally, enemy, max_hp)
    if state is None or action not in ('skill1', 'skill2'):
        return
    if cursor_confirmed:
        pending = state.get('pending')
        if isinstance(pending, dict) and pending.get('hp') == ally.hp:
            pending['action'] = action
            return  # a repeated unchanged menu is not another resolved turn
        state['pending'] = {'action': action, 'hp': ally.hp}
        state.pop('unverified_pending', None)
    else:
        if isinstance(state.get('pending'), dict):
            return  # a cursor-confirmed receipt is stronger than this attempt
        pending = state.get('unverified_pending')
        if isinstance(pending, dict) and pending.get('hp') == ally.hp:
            pending['action'] = action
            return  # a repeated unchanged menu is not another resolved turn
        state['unverified_pending'] = {'action': action, 'hp': ally.hp}
    state.pop('turn_closed', None)
