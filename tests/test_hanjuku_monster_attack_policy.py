"""Regression contracts for issue #2835 opponent-aware summon attacks."""
import time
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


def test_frost_baby_defaults_to_ogyaa_in_monster_duels():
    skills = attack_skills('フロストベビー')
    evidence = {}
    assert choose('フロストベビー', 'エッグスライム', *skills, evidence=evidence) == 'skill2'
    assert evidence['rule'] == 'frost_baby_ogyaa'
    assert evidence['choice'] == 'skill2'
    assert choose('フロストベビー', 'クイーン', *skills) == 'skill2'
    # 「基本」はモンスター戦の既定で、将軍戦の威力評価や低HPの止めは変えない。
    assert choose('フロストベビー', 'キャンディー', *skills,
                  battle={'enemy_soldiers': 0}) == 'skill1'
    assert choose('フロストベビー', 'エッグスライム', *skills, enemy_hp=10) == 'skill1'


def test_frost_baby_uses_babuu_once_the_general_is_alone():
    """Owner 2026-12-17: 兵士が残る将軍戦だけオギャー、単騎ではバブー。

    兵士数の保持値が古いままだと城の装飾などで zero を確定できない
    フィールドでも全体技へ固定される。正の保持値は短い鮮度で失効させ、
    未読として単体技へ戻す。
    """
    skills = attack_skills('フロストベビー')
    fresh = {
        'enemy_soldiers': 3,
        'enemy_soldiers_source': 'cached',
        'enemy_soldiers_measured_at': time.time(),
    }
    fresh_evidence = {}
    assert choose('フロストベビー', 'キャンディー', *skills,
                  battle=fresh, evidence=fresh_evidence) == 'skill2'
    assert fresh_evidence['enemy_soldiers'] == 3
    assert fresh_evidence['enemy_soldiers_expired'] is False

    stale = dict(fresh)
    stale['enemy_soldiers_expired'] = True
    stale_evidence = {}
    assert choose('フロストベビー', 'キャンディー', *skills,
                  battle=stale, evidence=stale_evidence) == 'skill1'
    assert stale_evidence['enemy_soldiers'] is None
    assert stale_evidence['enemy_soldiers_cached'] == 3
    assert stale_evidence['enemy_soldiers_expired'] is True

    measured_zero = dict(fresh)
    measured_zero['enemy_soldiers'] = 0
    assert choose('フロストベビー', 'キャンディー', *skills,
                  battle=measured_zero) == 'skill1'


def test_frost_baby_monster_duel_keeps_ogyaa_even_without_soldiers():
    """Owner correction 2026-12-20: モンスター戦はオギャーだけでよい。

    バブーは任意なので、兵士数 zero を実測していてもモンスター戦では
    単体技へ戻さない。低HPの止めと自傷回避だけは従来どおり優先する。
    """
    skills = attack_skills('フロストベビー')
    with_soldiers = {'enemy_soldiers': 3}
    evidence = {}
    assert choose('フロストベビー', 'エッグスライム', *skills,
                  battle=with_soldiers, evidence=evidence) == 'skill2'
    assert evidence['rule'] == 'frost_baby_ogyaa'
    assert evidence['frost_lone_general'] is False

    measured_zero = {'enemy_soldiers': 0}
    zero_evidence = {}
    assert choose('フロストベビー', 'エッグスライム', *skills,
                  battle=measured_zero, evidence=zero_evidence) == 'skill2'
    assert zero_evidence['rule'] == 'frost_baby_ogyaa'
    assert zero_evidence['frost_lone_general'] is True
    assert choose('フロストベビー', 'エッグスライム', *skills,
                  enemy_hp=10, battle=measured_zero) == 'skill1'


def test_all_attack_wins_only_against_a_general_with_soldiers():
    cases = (
        ('レッドドラゴン', 'skill1', 'skill2'),
        ('バール', 'skill1', 'skill2'),
        ('アレス', 'skill2', 'skill1'),
    )
    for ally, all_choice, normal_choice in cases:
        skills = attack_skills(ally)
        # 兵士6人では全体技のプール合計が単体技を超える（owner 2026-12-14）。
        assert choose(ally, 'キャンディー', *skills, battle={'enemy_soldiers': 6}) == all_choice
        assert choose(ally, 'キャンディー', *skills, battle={'enemy_soldiers': 0}) == normal_choice
        assert choose(ally, 'エッグスライム', *skills, battle={'enemy_soldiers': 0}) == normal_choice
        assert choose(ally, 'クイーン', *skills, battle={'enemy_soldiers': 0}) == normal_choice
        assert choose(ally, 'エッグスライム', *skills, enemy_hp=10,
                      battle={'enemy_soldiers': 0}) == normal_choice


def test_soldier_count_decides_all_vs_single_by_total_power():
    """Owner 2026-12-14: 兵士の有無だけでなく数で全体/単体が切り替わる。

    全体技の総威力 = 対将威力×回数 × (1 + 兵士数)、単体技の総威力 = 対将威力×回数。
    対将威力は実HPではなく威力ランクのため、敵将軍HPで頭打ちしない（v1966）。
    """
    # レッドドラゴン: ウイング ALL10 / マグマふんしゃ 単体10×6=60。
    skills = attack_skills('レッドドラゴン')
    for soldiers in (1, 2, 3, 4):
        assert choose('レッドドラゴン', 'キャンディー', *skills,
                      battle={'enemy_soldiers': soldiers}) == 'skill2', soldiers
    # 5人で60対60の同点（全体キープ）、6人で全体70が勝つ。
    for soldiers in (5, 6):
        assert choose('レッドドラゴン', 'キャンディー', *skills,
                      battle={'enemy_soldiers': soldiers}) == 'skill1', soldiers
    # 未読 (None) は従来どおり単体技で、総威力は記録されない。
    evidence = {}
    assert choose('レッドドラゴン', 'キャンディー', *skills, evidence=evidence) == 'skill2'
    assert evidence['enemy_soldiers'] is None
    assert evidence['enemy_soldiers_source'] is None
    assert evidence['all_total_power'] is None
    assert evidence['single_total_power'] is None

    # バール: もうどく ALL12 / マリオネット 単体8×8=64。5人で72対64。
    skills = attack_skills('バール')
    assert choose('バール', 'キャンディー', *skills,
                  battle={'enemy_soldiers': 3}) == 'skill2'
    assert choose('バール', 'キャンディー', *skills,
                  battle={'enemy_soldiers': 4}) == 'skill2'
    assert choose('バール', 'キャンディー', *skills,
                  battle={'enemy_soldiers': 5}) == 'skill1'

    # アレス: けんをかざす ALL10 / けんできる 単体12×2=24。2人で30対24。
    skills = attack_skills('アレス')
    assert choose('アレス', 'キャンディー', *skills,
                  battle={'enemy_soldiers': 1}) == 'skill1'
    assert choose('アレス', 'キャンディー', *skills,
                  battle={'enemy_soldiers': 2}) == 'skill2'

    # ムーンマッスル: ムーンライト ALL11 / ダンベルボム 単体9×6=54。4人で55対54。
    skills = attack_skills('ムーンマッスル')
    assert choose('ムーンマッスル', 'キャンディー', *skills,
                  battle={'enemy_soldiers': 3}) == 'skill2'
    assert choose('ムーンマッスル', 'キャンディー', *skills,
                  battle={'enemy_soldiers': 4}) == 'skill1'

    # ハードマン: ハードバズーカ ALL2 / ハードアタック 単体5。2人で6対5。
    skills = attack_skills('ハードマン')
    evidence = {}
    assert choose('ハードマン', 'キャンディー', *skills,
                  battle={'enemy_soldiers': 1}, evidence=evidence) == 'skill1'
    assert evidence['rule'] == 'soldier_count_pool'
    assert evidence['all_total_power'] == 4
    assert evidence['single_total_power'] == 5
    # battle フォールバックの兵士数は保持値として区別される。
    assert evidence['enemy_soldiers_source'] == 'cached'
    assert choose('ハードマン', 'キャンディー', *skills,
                  battle={'enemy_soldiers': 2}) == 'skill2'


def test_soldier_count_choice_does_not_revert_at_low_enemy_hp():
    """敵将軍HPが低くても選択が逆転しない（v1965の異単位クランプ回帰）。

    旧式は対将威力（ランク）を敵将軍HP・兵士HP10（実HP）で頭打ちし、
    enemy_hp<=10 で同点化して全体技へ逆戻りしていた。
    """
    # レッドドラゴン / バール: hp=100 と同じ選択を hp=10, hp=5 でも保つ。
    for ally in ('レッドドラゴン', 'バール'):
        skills = attack_skills(ally)
        for enemy_hp in (100, 10, 5):
            # 兵士1人では単体技、6人では全体技。敵HPに依存しない。
            assert choose(ally, 'キャンディー', *skills, enemy_hp=enemy_hp,
                          battle={'enemy_soldiers': 1}) == 'skill2', (ally, enemy_hp)
            assert choose(ally, 'キャンディー', *skills, enemy_hp=enemy_hp,
                          battle={'enemy_soldiers': 6}) == 'skill1', (ally, enemy_hp)
    # たまごまじん ALL7 / 単体20: 兵士2人で21対20。hp=5でも全体を保つ。
    skills = attack_skills('たまごまじん')
    for enemy_hp in (100, 10, 5):
        assert choose('たまごまじん', 'キャンディー', *skills, enemy_hp=enemy_hp,
                      battle={'enemy_soldiers': 2}) == 'skill2', enemy_hp
    # 全体技が skill2 側のアレスでも低HPで降格が効く（ALL10×2=20 < 単体24）。
    # ただしrule名はfinisher分岐が優先し low_hp_finisher になる（総威力は証拠に残る）。
    skills = attack_skills('アレス')
    evidence = {}
    assert choose('アレス', 'キャンディー', *skills, enemy_hp=5, evidence=evidence,
                  battle={'enemy_soldiers': 1}) == 'skill1'
    assert evidence['all_total_power'] == 20
    assert evidence['single_total_power'] == 24


def test_soldier_count_pool_skips_monster_boss_and_edge_counts():
    """相手がモンスター/ボス将軍、または兵士数の境界値ではプール比較しない。"""
    skills = attack_skills('レッドドラゴン')
    # 敵モンスター・ボス将軍相手は兵士数6でも従来の単体優先で、総威力はNone。
    for enemy in ('エッグスライム', 'クイーン'):
        evidence = {}
        assert choose('レッドドラゴン', enemy, *skills, evidence=evidence,
                      battle={'enemy_soldiers': 6}) == 'skill2', enemy
        assert evidence['all_total_power'] is None, enemy
    # 負値・boolは整数の兵士数として扱わない（boolは未読）。
    for soldiers in (-1, True):
        evidence = {}
        assert choose('レッドドラゴン', 'キャンディー', *skills, evidence=evidence,
                      battle={'enemy_soldiers': soldiers}) == 'skill2', soldiers
        assert evidence['all_total_power'] is None, soldiers
    # ダメージ0・自爆の相方しかない全体技は兵士1人でも従来どおり選ばれる。
    assert choose('クレクレ', 'キャンディー', *attack_skills('クレクレ'),
                  battle={'enemy_soldiers': 1}) == 'skill2'
    # ハデデス (基礎HP666) at HP100 spends its 自爆 on the general instead (v2175).
    assert choose('ハデデス', 'キャンディー', *attack_skills('ハデデス'),
                  battle={'enemy_soldiers': 1}) == 'skill2'
    # 相方にダメージ技があっても兵士1人で全体が勝つ体は従来どおり全体を選ぶ
    # （にんげんライダー: ALL9×2=18 > 単体11。v1966の効果範囲外の回帰防止）。
    evidence = {}
    assert choose('にんげんライダー', 'キャンディー', *attack_skills('にんげんライダー'),
                  battle={'enemy_soldiers': 1}, evidence=evidence) == 'skill1'
    assert evidence['rule'] == 'damage_rank'
    assert evidence['all_total_power'] == 18
    assert evidence['single_total_power'] == 11


def test_demoted_all_keeps_single_target_lock_and_source_is_frame_when_explicit():
    from docich.hanjuku.judgment.events import _monster_attack_policy_default
    skills = attack_skills('レッドドラゴン')
    evidence = {}
    choice = _monster_attack_policy_default(
        'ally', monster('レッドドラゴン'), monster('キャンディー'), list(skills), *skills,
        100, 100, {'battle': {'enemy_soldiers': 6}}, enemy_soldiers=1, evidence=evidence)
    assert choice == 'skill2'
    assert evidence['rule'] == 'soldier_count_pool'
    assert evidence['general_attack_lock'] is True
    assert evidence['general_zero_slots'] == []
    assert evidence['enemy_soldiers_source'] == 'frame'
    assert evidence['all_total_power'] == 20
    assert evidence['single_total_power'] == 60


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
    # Against a lone general an ALL attack takes only 攻撃力, so a sure-hit
    # HP半減 partner takes more from HP100 (v2175, owner 2026-12-22).
    for ally, choice in (('スモーキーガスト', 'skill2'), ('バブリー', 'skill2'),
                         ('ローラーキラー', 'skill1')):
        assert choose(ally, 'キャンディー', *attack_skills(ally),
                      battle={'enemy_soldiers': 0}) == choice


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
