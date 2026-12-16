"""Focused scoring contracts for issue #2835 summon attack policy."""

from docich.hanjuku.judgment.events import (INSTANT_DEATH_CANDIDATE_SCORE,
                                            _score_monster_attack)


def test_general_group_prefers_all_target_attack():
    single = ('single', 20, 40, 1, False, False)
    all_target = ('all', 10, 10, 1, True, False)

    assert _score_monster_attack(all_target, 'general', True) > _score_monster_attack(
        single, 'general', True
    )


def test_single_general_does_not_get_all_target_bonus():
    single = ('single', 20, 40, 1, False, False)
    all_target = ('all', 10, 10, 1, True, False)

    assert _score_monster_attack(single, 'general', False) > _score_monster_attack(
        all_target, 'general', False
    )


def test_single_general_counts_attack_hits():
    """Owner policy: a general battle prefers the skill with more attacks."""
    multi = ('multi', 6, 6, 4, False, False)
    single = ('single', 8, 11, 1, False, False)

    assert _score_monster_attack(multi, 'general', False) == 104024
    assert _score_monster_attack(single, 'general', False) == 101011
    assert _score_monster_attack(multi, 'general', False) > _score_monster_attack(
        single, 'general', False
    )


def test_monster_target_ranks_power_times_hits():
    multi = ('multi', 7, 2, 4, False, False)
    single = ('single', 14, 20, 1, False, False)

    assert _score_monster_attack(multi, 'monster', False) == 100028
    assert _score_monster_attack(multi, 'monster', False) > _score_monster_attack(
        single, 'monster', False
    )


def test_instant_death_is_guaranteed_only_against_a_lone_general():
    death = ('エクスカリバる', 0, 0, 1, False, False)
    hits = ('マサムネる', 4, 3, 4, False, False)

    assert _score_monster_attack(death, 'general', False) > _score_monster_attack(
        hits, 'general', False
    )
    # A monster/boss target treats 即死 as an unquantified chance: the damage
    # total must win, matching the Excalibur/Unicorn rule.
    assert _score_monster_attack(death, 'monster', False) < _score_monster_attack(
        hits, 'monster', False
    )
    # With soldiers present the existing ALL/damage ranking decides.
    assert _score_monster_attack(death, 'general', True) < _score_monster_attack(
        hits, 'general', True
    )


def test_unread_general_soldiers_make_instant_death_only_a_low_candidate():
    death = ('エクスカリバる', 0, 0, 1, False, False)
    hits = ('マサムネる', 4, 3, 4, False, False)

    weak_hit = ('weak', 0, 1, 1, False, False)
    unread_death = _score_monster_attack(death, 'general', None)
    assert unread_death == 0.5
    assert unread_death < _score_monster_attack(hits, 'general', None)
    assert unread_death < _score_monster_attack(weak_hit, 'general', None)
    assert _score_monster_attack(death, 'general', False) == 10 ** 6
    # v2044: with soldiers present the instant-death row is the 0.5 low
    # candidate, not a plain zero — it outranks a pure-zero status row.
    assert _score_monster_attack(death, 'general', True) == INSTANT_DEATH_CANDIDATE_SCORE
    assert INSTANT_DEATH_CANDIDATE_SCORE == 0.5
    assert _score_monster_attack(death, 'general', True) > _score_monster_attack(
        ('effect', 0, 0, 1, False, False), 'general', True)


def test_instant_death_is_a_low_candidate_against_monsters_too():
    # v2044: against a monster/boss the instant-death row also scores 0.5 —
    # above a zero-effect/status row (0), below every positive-damage row,
    # regardless of the (irrelevant) ``multiple`` value.
    death = ('タマシイヌキ', 0, 0, 1, False, False)
    status = ('とけこむぞー', 0, 0, 1, False, False)
    weak_hit = ('weak', 1, 0, 1, False, False)
    for multiple in (False, True, None):
        assert _score_monster_attack(death, 'monster', multiple) == (
            INSTANT_DEATH_CANDIDATE_SCORE)
        assert _score_monster_attack(death, 'monster', multiple) > _score_monster_attack(
            status, 'monster', multiple)
    assert _score_monster_attack(death, 'monster', False) < _score_monster_attack(
        weak_hit, 'monster', False)
    # The self-damage check runs before the instant-death tier: a
    # self-damaging instant-death row stays -1 in every context.
    self_death = ('タマシイヌキ', 0, 0, 1, False, True)
    for opponent_kind in ('general', 'monster'):
        for multiple in (False, True, None):
            assert _score_monster_attack(self_death, opponent_kind, multiple) == -1


def test_a_monster_opponent_prefers_the_single_target_damage_attack():
    """Owner 2026-12-12: 兵士のいない相手では通常攻撃を選ぶ。"""
    single = ('single', 20, 40, 1, False, False)
    all_target = ('all', 5, 5, 1, True, False)

    assert _score_monster_attack(single, 'monster', False) > _score_monster_attack(
        all_target, 'monster', False
    )
    # Among ALL rows the damage columns still order them.
    stronger_all = ('all2', 9, 9, 1, True, False)
    assert _score_monster_attack(stronger_all, 'monster', False) > _score_monster_attack(
        all_target, 'monster', False
    )


def test_zero_damage_single_attack_does_not_beat_a_damaging_all_attack():
    effect = ('effect', 0, 0, 1, False, False)
    all_target = ('all', 5, 5, 1, True, False)

    assert _score_monster_attack(effect, 'monster', False) == 0
    assert _score_monster_attack(all_target, 'monster', False) > 0
    assert _score_monster_attack(all_target, 'general', False) > 0


def test_scoring_uses_the_owner_specified_general_formula():
    normal_one = ('one', 7, 11, 1, False, False)
    normal_four = ('four', 7, 6, 4, False, False)
    all_target = ('all', 7, 5, 1, True, False)

    assert _score_monster_attack(normal_one, 'general', False) == 101011
    assert _score_monster_attack(normal_four, 'general', False) == 104024
    assert _score_monster_attack(all_target, 'general', True) == 200005
    assert _score_monster_attack(all_target, 'general', False) == 5
    assert _score_monster_attack(normal_one, 'monster', False) == 100007
    assert _score_monster_attack(all_target, 'monster', False) == 7


def test_general_hit_count_wins_before_total_damage_for_tied_rows():
    # Table rows the owner cited: each pair has equal vs-general total damage,
    # so the extra hit bonus is the deciding term regardless of soldier state.
    ties = (
        (('バタバタアタック', 3, 2, 2, False, False), ('フラフラアタック', 5, 4, 1, False, False)),
        (('しっぽをふる', 4, 3, 6, False, False), ('けんかをする', 8, 6, 3, False, False)),
        (('てぬきこうじ', 4, 3, 3, False, False), ('ドリルでほる', 11, 9, 1, False, False)),
    )
    for many, few in ties:
        for multiple in (False, True):
            assert _score_monster_attack(many, 'general', multiple) > _score_monster_attack(
                few, 'general', multiple)
