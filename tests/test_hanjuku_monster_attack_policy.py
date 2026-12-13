"""Regression contracts for issue #2835 opponent-aware summon attacks."""
from types import SimpleNamespace

from docich import hanjuku_reference as reference
from docich.hanjuku.judgment.events import _monster_attack_policy_default


def monster(name, hp=100):
    return SimpleNamespace(name=name, hp=hp)


def choose(ally, enemy, first, second, *, enemy_hp=100, battle=None, evidence=None):
    return _monster_attack_policy_default(
        'ally', monster(ally), monster(enemy, enemy_hp), [first, second],
        first, second, 100, enemy_hp, {'battle': battle or {}}, evidence=evidence,
    )


def test_warawara_reverses_choice_for_monster_and_general_opponents():
    skills = ('９９かいパンチ', '９９かいキック')
    assert choose('ワラワラ', 'エッグスライム', *skills) == 'skill2'
    assert choose('ワラワラ', 'あたし', *skills) == 'skill1'


def test_warawara_uses_monster_damage_column_for_boss():
    skills = ('９９かいパンチ', '９９かいキック')
    assert choose('ワラワラ', 'クイーン', *skills) == 'skill2'


def test_self_damage_skill_is_excluded_from_normal_selection():
    assert choose('ウッドボール', 'エッグスライム', 'たいあたり', 'ばくはつする') == 'skill1'


def test_general_battle_prefers_the_multi_hit_skill():
    # ラビットサタン: デスのカマ 11x1 vs ラビットキック 6x4 = 24.
    # Production g1153 kept デスのカマ against a general because the general
    # branch scored the per-hit power and ignored 攻撃回数.
    assert choose('ラビットサタン', 'キャンディー', 'デスのカマ', 'ラビットキック') == 'skill2'
    # フランソワーズ: にげまどう 14x1 vs すねる 8x8 = 64.
    assert choose('フランソワーズ', 'キャンディー', 'にげまどう', 'すねる') == 'skill2'


def test_effect_only_skill_never_beats_a_damaging_skill():
    # アモン: きゅうしゅう (HP吸収, no damage) vs あんこく 12x2.
    assert choose('アモン', 'キャンディー', 'きゅうしゅう', 'あんこく') == 'skill2'
    # デス: しにがみのカマ 8 vs タマシイヌキ (即死) against a monster.
    assert choose('デス', 'エッグスライム', 'しにがみのカマ', 'タマシイヌキ') == 'skill1'


def test_instant_death_wins_on_a_measured_lone_general_turn():
    # 即死 is guaranteed only when the soldier line was measured as zero;
    # an unread line is not evidence that the general is alone.
    lone = {'enemy_soldiers': 0}
    assert choose('エクスカリバー', 'カシュー', 'エクスカリバる', 'マサムネる',
                  battle=lone) == 'skill1'
    assert choose('ユニコーン', 'カシュー', 'つのでつく', 'うしろあしキック',
                  battle=lone) == 'skill1'
    assert choose('デス', 'カシュー', 'しにがみのカマ', 'タマシイヌキ',
                  battle=lone) == 'skill2'
    # A general's soldiers keep the existing ALL/damage ranking instead.
    assert choose('エクスカリバー', 'カシュー', 'エクスカリバる', 'マサムネる',
                  battle={'enemy_soldiers': 3}) == 'skill2'


def test_unread_enemy_soldiers_keep_instant_death_below_positive_damage():
    evidence = {}
    assert choose('デス', 'カシュー', 'しにがみのカマ', 'タマシイヌキ',
                  evidence=evidence) == 'skill1'
    assert evidence['enemy_soldiers'] is None
    assert evidence['multiple'] is None
    assert evidence['choice'] == 'skill1'
    assert evidence['score2'] == 0.5
    assert evidence['general_attack_lock'] is True   # 選ばれた正ダメージ技のほうは固定する


def test_unregistered_monster_and_unverified_menu_fail_closed():
    assert choose('エッグスライム', 'クイーン', 'たいあたり', 'ころがる') is None
    assert choose('ワラワラ', 'クイーン', '９９かいパンチ', '読めない技') is None


def test_every_reference_monster_has_a_scored_row():
    """The #2835 table covered only two monsters, so every other summon fell
    back to the first skill.  Keep the whole 121-monster table complete and
    label-compatible with the menu reader."""
    assert set(reference.MONSTER_ATTACK_DATA) == set(reference.MONSTER_SKILLS)
    for name, skills in reference.MONSTER_SKILLS.items():
        rows = reference.MONSTER_ATTACK_DATA[name]
        assert (rows['skill1'][0], rows['skill2'][0]) == tuple(skills)
        for row in (rows['skill1'], rows['skill2']):
            assert isinstance(row[3], int) and row[3] > 0
            assert isinstance(row[4], bool) and isinstance(row[5], bool)


def test_evidence_reports_the_scored_pair_for_the_decision_log():
    evidence = {}
    assert choose('ラビットサタン', 'キャンディー', 'デスのカマ', 'ラビットキック',
                  evidence=evidence) == 'skill2'
    assert evidence['monster'] == 'ラビットサタン'
    assert evidence['opponent_kind'] == 'general'
    assert (evidence['score1'], evidence['score2']) == (101011, 104024)
    assert evidence['choice'] == 'skill2'
    assert evidence['rule'] == 'damage_rank'


def test_the_menu_skills_identify_a_monster_the_panel_name_missed():
    """g1163 2026-11-09 21:26: エクスカリバる/マサムネる had no policy.

    The ally panel named the summon differently from the table key, but the two
    visible skill labels are the table's own strings, so exactly one entry can
    be matched on them.
    """
    from types import SimpleNamespace
    from docich.hanjuku.judgment import events
    from docich import hanjuku_reference as reference

    ally = SimpleNamespace(name='エクスカリバる')      # not a table key
    enemy = SimpleNamespace(name='テュポーン')
    mem = {'chapter': 8, 'battle': {'enemy_soldiers': 0}}
    evidence = {}
    choice = events._monster_attack_policy_default(
        'ally', ally, enemy, [], 'エクスカリバる', 'マサムネる', 200, 200, mem, evidence)
    assert choice in ('skill1', 'skill2')
    assert evidence.get('monster') == 'エクスカリバる'
    assert evidence.get('skill1') in reference.MONSTER_ATTACK_DATA['エクスカリバー']['skill1'][0]


def attack_skills(name):
    rows = reference.MONSTER_ATTACK_DATA[name]
    return rows['skill1'][0], rows['skill2'][0]


def test_all_attack_wins_only_against_a_general_with_soldiers():
    cases = (
        ('レッドドラゴン', 'skill1', 'skill2'),
        ('バール', 'skill1', 'skill2'),
        ('アレス', 'skill2', 'skill1'),
    )
    for ally, all_choice, normal_choice in cases:
        skills = attack_skills(ally)
        assert choose(ally, 'キャンディー', *skills, battle={'enemy_soldiers': 3}) == all_choice
        assert choose(ally, 'キャンディー', *skills, battle={'enemy_soldiers': 0}) == normal_choice
        assert choose(ally, 'エッグスライム', *skills, battle={'enemy_soldiers': 0}) == normal_choice
        assert choose(ally, 'クイーン', *skills, battle={'enemy_soldiers': 0}) == normal_choice
        assert choose(ally, 'エッグスライム', *skills, enemy_hp=10,
                      battle={'enemy_soldiers': 0}) == normal_choice


def test_zero_damage_or_self_damage_partner_does_not_beat_a_damaging_all_attack():
    # クレクレ's ムシャムシャくう is also a guaranteed instant-death row against
    # a lone general, so that explicit exception keeps winning there.  Against
    # monsters its zero score does not receive the single-target bonus.
    cases = (
        ('スモーキーガスト', 'skill1'),
        ('バブリー', 'skill1'),
        ('ローラーキラー', 'skill1'),
        ('ハデデス', 'skill1'),
        ('クレクレ', 'skill2'),
    )
    for ally, all_choice in cases:
        skills = attack_skills(ally)
        assert choose(ally, 'エッグスライム', *skills) == all_choice
        assert choose(ally, 'クイーン', *skills) == all_choice
        assert choose(ally, 'エッグスライム', *skills, enemy_hp=10) == all_choice
    for ally, all_choice in cases[:-1]:
        assert choose(ally, 'キャンディー', *attack_skills(ally),
                      battle={'enemy_soldiers': 0}) == all_choice


def test_lone_general_instant_death_remains_the_exception():
    assert choose('クレクレ', 'キャンディー', *attack_skills('クレクレ'),
                  battle={'enemy_soldiers': 0}) == 'skill1'


def test_explicit_zero_enemy_soldiers_overrides_a_stale_battle_count():
    from docich.hanjuku.judgment.events import _monster_attack_policy_default
    skills = attack_skills('レッドドラゴン')
    choice = _monster_attack_policy_default(
        'ally', monster('レッドドラゴン'), monster('キャンディー'), list(skills), *skills,
        100, 100, {'battle': {'enemy_soldiers': 3}}, enemy_soldiers=0)
    assert choice == 'skill2'


def test_equal_power_general_rows_prefer_the_skill_with_more_hits():
    cases = (
        ('フラフラ', 'skill2'),
        ('ヘビーモス', 'skill2'),
        ('サンドワーム', 'skill2'),
    )
    for ally, expected in cases:
        skills = attack_skills(ally)
        for soldiers in (0, 3):
            assert choose(ally, 'キャンディー', *skills,
                          battle={'enemy_soldiers': soldiers}) == expected
