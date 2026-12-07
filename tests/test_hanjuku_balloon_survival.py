"""Regressions for the owner-requested early-shout recovery threshold."""
import json
from types import SimpleNamespace

import pytest

from docich.hanjuku.judgment.balloon import (
    BALLOON_FINAL_JELLY_SHOUT_HP, BALLOON_MAX_CONSECUTIVE_INFLATES,
    BALLOON_SURVIVAL_HITS, balloon_assessment, balloon_command_selected,
    balloon_turn_boundary,
)

CAP = 9999


def panel(hp, name='バルーンフィンチ'):
    return SimpleNamespace(hp=hp, name=name)


def state():
    return {'battle': {'ally': 'ヴィーナス', 'enemy': 'クイーン'}}


def assess(mem, hp, enemy='ヒュドラ'):
    return balloon_assessment(mem, panel(hp), panel(1000, enemy), CAP)


def selected(mem, hp, action='skill1', enemy='ヒュドラ', cursor_confirmed=True):
    balloon_command_selected(mem, panel(hp), panel(1000, enemy), action, CAP,
                             cursor_confirmed=cursor_confirmed)


def learned():
    mem = state()
    assert assess(mem, 1000)['action'] == 'skill1'
    selected(mem, 1000)
    proof = assess(mem, 1800)
    assert proof['incoming_damage'] == 200
    return mem


@pytest.mark.parametrize('hp', [None, True, -1, 0, 192, 384, 768, 10000])
def test_invalid_or_low_hp_never_enables_early_shout(hp):
    assert assess(state(), hp)['action'] == 'skill1'


def test_full_cap_retains_existing_unknown_damage_fallback():
    proof = assess(state(), CAP)
    assert proof['action'] == 'skill2'
    assert proof['rule'] == 'hp_cap'
    assert proof['target_hp'] == CAP


@pytest.mark.parametrize('hp, action', [
    (4096, 'skill1'), (6143, 'skill1'),
    (6144, 'skill2'), (9998, 'skill2'),
])
def test_unmeasured_but_well_resourced_monster_shouts_before_cap(hp, action):
    proof = assess(state(), hp)
    assert proof['action'] == action
    assert proof['target_hp'] == 6144
    assert proof['rule'] == ('unmeasured_reserve' if action == 'skill2'
                             else 'recover_unmeasured')
    # No fabricated sample or claim that three enemy hits were measured.
    assert proof['incoming_damage'] is None
    assert proof['damage_samples'] == proof['zero_loss_samples'] == 0


def test_two_confirmed_zero_loss_inflations_lower_unmeasured_reserve():
    mem = state()
    selected(mem, 1024)
    one = assess(mem, 2048)
    assert one['zero_loss_samples'] == 1
    assert one['target_hp'] == 6144
    selected(mem, 2048)
    two = assess(mem, 4096)
    assert two['zero_loss_samples'] == 2
    assert two['action'] == 'skill2'
    assert two['rule'] == 'observed_zero_reserve'
    assert two['target_hp'] == 4096
    assert two['incoming_damage'] is None


def test_scope_change_invalidates_old_zero_loss_evidence():
    mem = state()
    selected(mem, 1024)
    assess(mem, 2048)
    selected(mem, 2048)
    assert assess(mem, 4096)['action'] == 'skill2'
    assert assess(mem, 4096, enemy='ダークエルフ')['action'] == 'skill1'
    assert mem['battle']['balloon_finch_survival']['zero_samples'] == 0


def test_unscoped_unknown_damage_never_uses_cautious_early_shout():
    assert assess({}, 9000)['action'] == 'skill1'



def test_confirmed_inflation_enables_shout_well_before_cap():
    proof = assess(learned(), 1800)
    assert proof['action'] == 'skill2'
    assert proof['rule'] == 'survival_buffer'
    assert proof['buffered_damage'] == 250
    assert proof['survival_hits'] == BALLOON_SURVIVAL_HITS == 3
    assert proof['target_hp'] == 1502


@pytest.mark.parametrize('hp,action', [(1499, 'skill1'), (1500, 'skill1'),
                                      (1501, 'skill1'), (1502, 'skill2')])
def test_three_hits_must_leave_positive_hp_after_shout(hp, action):
    assert assess(learned(), hp)['action'] == action


def test_shout_residual_conservatively_estimates_enemy_hit_not_self_halving():
    mem = learned()
    selected(mem, 1800, 'skill2')
    proof = assess(mem, 700)  # 900 after own half, minus 200 hit
    assert proof['incoming_damage'] == 400  # double residual covers attack-before-shout
    assert proof['damage_samples'] == 2
    assert proof['target_hp'] == 3002
    assert proof['action'] == 'skill1'


def test_shout_exact_half_is_zero_loss_not_a_false_large_hit():
    mem = state()
    selected(mem, 4096, 'skill2')
    proof = assess(mem, 2048)
    assert proof['incoming_damage'] is None
    assert proof['zero_loss_samples'] == 1
    assert proof['damage_samples'] == 0


def test_unobserved_shout_does_not_invent_a_residual_hit():
    mem = state()
    selected(mem, 4096, 'skill2')
    proof = assess(mem, 3000)  # above the own-HP half: shout unconfirmed
    assert proof['incoming_damage'] is None
    assert proof['zero_loss_samples'] == 0


def test_repeated_frames_and_selection_do_not_invent_samples():
    mem = state()
    selected(mem, 1000)
    for _ in range(5):
        assert assess(mem, 1000)['incoming_damage'] is None
        selected(mem, 1000)
    assert assess(mem, 1800)['damage_samples'] == 1
    assert assess(mem, 1800)['damage_samples'] == 1


def test_planning_without_selection_does_not_count_as_inflation():
    mem = state()
    assess(mem, 1000)
    assert assess(mem, 1800)['incoming_damage'] is None


@pytest.mark.parametrize('change', ['monster', 'general', 'new_battle'])
def test_damage_does_not_leak_to_another_opponent_or_battle(change):
    mem = learned()
    enemy = 'ヒュドラ'
    if change == 'monster':
        enemy = 'ダークエルフ'
    elif change == 'general':
        mem['battle']['enemy'] = 'ヘーゼル'
    else:
        mem['battle'] = {'ally': 'ヴィーナス', 'enemy': 'クイーン'}
    proof = assess(mem, 1800, enemy)
    assert proof['action'] == 'skill1'
    assert proof['incoming_damage'] is None


def test_missing_hp_invalidates_previous_estimate():
    mem = learned()
    assess(mem, None)
    assert assess(mem, 1800)['incoming_damage'] is None


def test_smaller_later_hit_does_not_lower_the_battle_maximum():
    mem = learned()
    selected(mem, 1000)
    proof = assess(mem, 1850)
    assert proof['incoming_damage'] == 200
    assert proof['damage_samples'] == 2


def test_larger_hit_immediately_raises_recovery_threshold():
    mem = learned()
    selected(mem, 1800)
    proof = assess(mem, 3100)
    assert proof['incoming_damage'] == 500
    assert proof['target_hp'] == 3752
    assert proof['action'] == 'skill1'


def test_capped_inflation_is_not_a_zero_loss_sample():
    mem = state()
    selected(mem, 6000)
    proof = assess(mem, 9900)
    assert proof['incoming_damage'] is None
    assert proof['zero_loss_samples'] == 0


def test_zero_loss_is_observed_but_not_reported_as_known_positive_damage():
    mem = state()
    selected(mem, 1000)
    proof = assess(mem, 2000)
    assert proof['incoming_damage'] is None
    assert proof['zero_loss_samples'] == 1


def test_tiny_measured_damage_keeps_a_minimum_post_shout_reserve():
    mem = state()
    selected(mem, 1000)
    proof = assess(mem, 1999)
    assert proof['incoming_damage'] == 1
    assert proof['buffered_damage'] == 2
    assert proof['target_hp'] == 1026
    assert assess(mem, 1025)['action'] == 'skill1'
    assert assess(mem, 1026)['action'] == 'skill2'


def test_unconfirmed_heal_or_large_loss_invalidates_small_old_estimate():
    mem = learned()
    selected(mem, 1000)
    proof = assess(mem, 950)
    assert proof['incoming_damage'] is None
    assert proof['action'] == 'skill1'


def test_json_round_trip_keeps_scope_and_pending_sample():
    mem = state()
    selected(mem, 1000)
    mem = json.loads(json.dumps(mem))
    assert assess(mem, 1800)['action'] == 'skill2'


def test_missing_battle_or_enemy_keeps_cap_fallback():
    assert assess({}, 1800)['action'] == 'skill1'
    mem = learned()
    proof = balloon_assessment(mem, panel(1800), None, CAP)
    assert proof['incoming_damage'] is None
    assert proof['action'] == 'skill1'


def test_fractional_damage_buffer_rounds_up():
    mem = state()
    selected(mem, 1000)
    proof = assess(mem, 1799)
    assert proof['incoming_damage'] == 201
    assert proof['buffered_damage'] == 252
    assert proof['target_hp'] == 1514


# Owner 2026-11-24: against ファイナルゼリー, inflate once to 1000 HP and then
# keep shouting instead of alternating back to ふくらむ after our own half.

def test_final_jelly_inflates_below_the_owner_threshold():
    proof = assess(state(), 999, enemy='ファイナルゼリー')
    assert proof['action'] == 'skill1'
    assert proof['rule'] == 'final_jelly_inflate'
    assert proof['target_hp'] == BALLOON_FINAL_JELLY_SHOUT_HP == 1000


def test_final_jelly_shouts_at_the_threshold():
    proof = assess(state(), 1000, enemy='ファイナルゼリー')
    assert proof['action'] == 'skill2'
    assert proof['rule'] == 'final_jelly_shout'
    assert proof['post_shout_hp'] == 500


def test_final_jelly_keeps_shouting_after_shout_halves_our_hp():
    mem = state()
    assert assess(mem, 1223, enemy='ファイナルゼリー')['action'] == 'skill2'
    # The generic survival rule would re-inflate at 500 HP; the final-jelly
    # latch keeps the shout route as the owner requested.
    for hp in (500, 250, 120, 60):
        proof = assess(mem, hp, enemy='ファイナルゼリー')
        assert proof['action'] == 'skill2'
        assert proof['rule'] == 'final_jelly_shout'


def test_final_jelly_threshold_does_not_apply_to_other_enemies():
    mem = state()
    assert assess(mem, 1000, enemy='ファイナルゼリー')['action'] == 'skill2'
    other = assess(mem, 1000, enemy='ヒュドラ')
    assert other['action'] == 'skill1'
    assert other['target_hp'] == 6144
    assert other['rule'] == 'recover_unmeasured'
    assert not mem['battle']['balloon_finch_survival'].get('final_jelly_shout')


def test_final_jelly_latch_is_scoped_to_the_battle_and_survives_json():
    mem = state()
    assess(mem, 1500, enemy='ファイナルゼリー')
    mem = json.loads(json.dumps(mem))
    proof = assess(mem, 600, enemy='ファイナルゼリー')
    assert proof['action'] == 'skill2'
    assert proof['rule'] == 'final_jelly_shout'
    # A new headline enemy (general) is a different battle scope.
    mem['battle'] = {'ally': 'ヴィーナス', 'enemy': 'ヘーゼル'}
    fresh = assess(mem, 600, enemy='ファイナルゼリー')
    assert fresh['action'] == 'skill1'
    assert fresh['rule'] == 'final_jelly_inflate'


def test_same_hp_closed_inflate_turns_are_bounded_and_shout_resets_the_count():
    mem = state()
    selected(mem, 800)
    for count in range(1, BALLOON_MAX_CONSECUTIVE_INFLATES + 1):
        balloon_turn_boundary(mem)
        proof = assess(mem, 800)
        assert proof['consecutive_inflates'] == count
        if count < BALLOON_MAX_CONSECUTIVE_INFLATES:
            assert proof['action'] == 'skill1'
            selected(mem, 800)
        else:
            assert proof['action'] == 'skill2'
            assert proof['rule'] == 'inflate_cap_shout'
    selected(mem, 800, 'skill2')
    balloon_turn_boundary(mem)
    proof = assess(mem, 800)
    assert proof['consecutive_inflates'] == 0
    assert proof['action'] == 'skill1'


def test_unconfirmed_cursor_counts_the_loop_without_damage_evidence():
    mem = state()
    selected(mem, 800, cursor_confirmed=False)
    assert 'pending' not in mem['battle']['balloon_finch_survival']
    balloon_turn_boundary(mem)
    proof = assess(mem, 800)
    assert proof['consecutive_inflates'] == 1
    assert proof['incoming_damage'] is None
    assert proof['damage_samples'] == proof['zero_loss_samples'] == 0
    assert 'unverified_pending' not in mem['battle']['balloon_finch_survival']


def test_summon_only_fight_uses_the_menu_scope_for_survival_state():
    mem = {'monster_menu_choice_scope': ['ally', 'バルーンフィンチ', 'ヒュドラ']}
    proof = assess(mem, 1000)
    assert proof['rule'] == 'recover_unmeasured'
    assert proof['target_hp'] == 6144
    assert 'balloon_finch_survival_menu' in mem
    selected(mem, 1000)
    for count in range(1, BALLOON_MAX_CONSECUTIVE_INFLATES + 1):
        balloon_turn_boundary(mem)
        proof = assess(mem, 1000)
        assert proof['consecutive_inflates'] == count
        if count < BALLOON_MAX_CONSECUTIVE_INFLATES:
            selected(mem, 1000)
    assert proof['action'] == 'skill2'
    assert proof['rule'] == 'inflate_cap_shout'


def test_completely_unscoped_memory_still_never_counts_or_shouts_early():
    mem = {}
    selected(mem, 9000)
    proof = assess(mem, 9000)
    assert proof['action'] == 'skill1'
    assert proof['consecutive_inflates'] == 0
    assert 'balloon_finch_survival_menu' not in mem


def test_final_jelly_reaching_1000_on_third_inflate_latches_continuous_shout():
    mem = state()
    for hp, next_hp in ((150, 300), (300, 600), (600, 1200)):
        assert assess(mem, hp, enemy='ファイナルゼリー')['action'] == 'skill1'
        selected(mem, hp, enemy='ファイナルゼリー')
        proof = assess(mem, next_hp, enemy='ファイナルゼリー')
    assert proof['action'] == 'skill2'
    assert proof['rule'] == 'final_jelly_shout'
    # After shouting from 1200 -> 600, the Final Jelly latch must stay on skill2.
    selected(mem, 1200, 'skill2', enemy='ファイナルゼリー')
    after = assess(mem, 600, enemy='ファイナルゼリー')
    assert after['action'] == 'skill2'
    assert after['rule'] == 'final_jelly_shout'


def test_interleaved_enemy_menu_preserves_menu_scoped_survival_state():
    mem = {'monster_menu_choice_scope': ['ally', 'バルーンフィンチ', 'ヒュドラ']}
    assert assess(mem, 800)['action'] == 'skill1'
    selected(mem, 800)
    # Enemy turn overwrites monster_menu_choice_scope[0] to 'enemy'.
    mem['monster_menu_choice_scope'] = ['enemy', 'バルーンフィンチ', 'ヒュドラ']
    balloon_turn_boundary(mem)
    mem['monster_menu_choice_scope'] = ['ally', 'バルーンフィンチ', 'ヒュドラ']
    proof = assess(mem, 800)
    assert proof['consecutive_inflates'] == 1
