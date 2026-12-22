"""Synthetic current panels and real-list gates; no ROM or input delivery claims."""
from copy import deepcopy

import pytest

from docich import hanjuku_policy as p
from docich.hanjuku_screen import Battle, Screen
from test_hanjuku_survival import menu


@pytest.fixture(autouse=True)
def refused_card(monkeypatch):
    """These tests pin what follows a refusal, so the hit itself is not the reason to allow.

    The rule for hits that do not finish the enemy is in test_hanjuku_card_wear_down.py.
    """
    monkeypatch.setattr('docich.hanjuku.judgment.battle._card_wears_down_enemy', lambda estimate: False)
    # #4411: the boss wear-down rule is also isolated here; its contracts live
    # in test_hanjuku_card_wear_down.py.
    monkeypatch.setattr('docich.hanjuku.judgment.battle._boss_card_wears_down_enemy',
                        lambda estimate, cur: False)
    # owner 2026-11-25: 総合スコア劣勢・敵卵ありの押し込みは
    # tests/test_hanjuku_score_pressure.py / test_hanjuku_egg_race_cards.py が持つ。
    # ここでは通常のカードゲート判定だけを固定する。
    monkeypatch.setattr('docich.hanjuku.judgment.battle._score_pressure', lambda *a: False)
    monkeypatch.setattr('docich.hanjuku.judgment.battle._egg_race_pressure', lambda *a: False)


def memory(card='ゼンマイン', *, enemy='クミン', enemy_hp=27, ally='ココット',
           ally_hp=22, soldiers=(0, 6), side='attack'):
    mem = {'chapter': 1, 'tick': 12, 'battle': {
        'enemy': enemy, 'ally': ally, 'enemy_hp': enemy_hp, 'ally_hp': ally_hp,
        'start_enemy_hp': enemy_hp, 'start_ally_hp': ally_hp,
        'side': side, 'step': None, 'castle': None,
        'cards_used': [], 'cards_selected': [], 'cards_unclassified': [],
        'card_evidence_version': 1, 'planned_cards': [card],
        'tactics_done': ['test-card'],
        'card_flow': {'card': card, 'stage': 'list', 'tactic_id': 'test-card'}}}
    p._card_battle_reading(panel(mem, soldiers=soldiers), mem['battle'])
    return mem


def panel(mem, *, soldiers=(0, 6)):
    cur = mem['battle']
    return Screen([], None, '', kind='battle', battle=Battle(
        cur['enemy'], cur['enemy_hp'], cur['ally'], cur['ally_hp']),
        field_soldiers=soldiers)


def cards(names, selected=0):
    return menu(tuple(names), selected=selected, kind='text')


def test_unclassified_summon_refusal_is_retired_even_at_critical_hp():
    from docich.hanjuku.judgment import battle as rules
    mem = memory('ゼンマイン', enemy='ニンフ', enemy_hp=60, ally_hp=6)
    cur = mem['battle']
    cur['egg_battle'] = True
    cur['cards_used'] = ['ミックミー']
    gate = rules._card_damage_gate(mem, cur, 'ゼンマイン', listed_cards=['ゼンマイン'])
    assert gate['allowed'] is False
    assert gate['role'] == 'damage_or_egg_risk_unclassified'
    assert rules._card_refusal_retired(gate['role'], cur) is True


def test_nonlethal_summon_refusal_is_retired_without_waiting_for_critical_hp():
    from docich.hanjuku.judgment import battle as rules
    mem = memory('ゼンマイン', enemy='ニンフ', enemy_hp=60, ally_hp=22)
    cur = mem['battle']
    cur['egg_battle'] = True
    gate = rules._card_damage_gate(mem, cur, 'ゼンマイン', listed_cards=['ゼンマイン'])
    assert gate['allowed'] is False
    assert rules._card_refusal_retired(gate['role'], cur) is True


def test_nonlethal_ordinary_battle_refusal_is_retired_at_any_hp():
    from docich.hanjuku.judgment import battle as rules
    mem = memory('ゼンマイン', enemy='クミン', enemy_hp=60, ally_hp=12)
    cur = mem['battle']
    gate = rules._card_damage_gate(mem, cur, 'ゼンマイン', listed_cards=['ゼンマイン'])
    assert gate['allowed'] is False
    assert gate['role'] == 'nonlethal_egg_risk'
    assert rules._card_refusal_retired(gate['role'], cur) is True


def test_burst_damage_retires_card_refusal_before_the_battle_is_already_lost():
    # owner 2026-12-05: ピンチへ入ってから開くのでは遅い。survival を開く
    # バースト被弾の時点で、非致死を理由にした切り札拒否は撤回する。
    from docich.hanjuku.judgment import battle as rules
    mem = memory('ゼンマイン', enemy='クミン', enemy_hp=27, ally_hp=22)
    cur = mem['battle']
    cur['last_ally_hp_drop'] = 12
    cur['max_ally_hp_drop'] = 12
    assert rules._survival_needed(cur) is True
    cur['last_ally_hp_drop'] = 0      # menu-open wait re-read the same HP
    assert rules._survival_needed(cur) is True
    gate = rules._card_damage_gate(mem, cur, 'ゼンマイン', listed_cards=['ゼンマイン'])
    assert gate['allowed'] is False
    assert rules._card_refusal_retired(gate['role'], cur) is True


def test_nonlethal_refusal_retirement_does_not_need_burst_danger():
    from docich.hanjuku.judgment import battle as rules
    mem = memory('ゼンマイン', enemy='クミン', enemy_hp=27, ally_hp=22)
    cur = mem['battle']
    cur['last_ally_hp_drop'] = 0
    cur['max_ally_hp_drop'] = 12
    assert 'ally_burst_danger_observed' not in cur
    assert rules._survival_needed(cur) is False
    gate = rules._card_damage_gate(mem, cur, 'ゼンマイン', listed_cards=['ゼンマイン'])
    assert rules._card_refusal_retired(gate['role'], cur) is True


def test_nonlethal_refusal_is_retired_without_losing_pressure_or_critical_hp():
    from docich.hanjuku.judgment import battle as rules
    mem = memory('ゼンマイン', enemy='クミン', enemy_hp=27, ally_hp=22)
    cur = mem['battle']
    gate = rules._card_damage_gate(mem, cur, 'ゼンマイン', listed_cards=['ゼンマイン'])
    assert rules._ordinary_general_losing_battle(cur) is False
    assert gate['allowed'] is False
    assert rules._card_refusal_retired(gate['role'], cur) is True
    assert rules._card_refusal_retired(gate['role'], cur) is True
    finished = dict(cur, ally_hp=0)
    assert rules._card_refusal_retired(gate['role'], finished) is False


def assert_not_spent(mem):
    cur = mem['battle']
    assert cur['cards_selected'] == cur['cards_used'] == cur['cards_unclassified'] == []
    assert not mem.get('kit_spent')


@pytest.mark.parametrize('hp,enemy_soldiers,allowed,damage', [
    (32, 0, True, 32), (33, 0, False, 32),
    (22, 1, True, 22), (23, 1, False, 22),
])
def test_final_selection_uses_soldier_absorption_and_exact_current_hp_boundary(
        hp, enemy_soldiers, allowed, damage):
    mem = memory(enemy='ソーピニヨン', enemy_hp=hp, ally='しゅじんこう',
                 ally_hp=90, soldiers=(6, enemy_soldiers))
    assert p.card_list_step(cards(['ゼンマイン']), mem) == [p.pad('a')]
    current = mem['battle']['card_assessment']
    assert current['damage_lower_bound'] == damage
    assert current['allowed'] is allowed
    assert current['lethal'] is allowed
    assert current['enemy_hp'] == hp


def test_unknown_counts_do_not_borrow_previous_hotloaded_counts():
    mem = memory(soldiers=(6, 0))
    mem['battle'].pop('card_soldiers_current')
    assert p.card_list_step(cards(['ゼンマイン']), mem) == [p.pad('a')]
    observed = mem['battle']['card_assessment']
    assert observed['ally_soldiers'] is observed['enemy_soldiers'] is None
    assert observed['enemy_soldier_hp_upper'] == 60
    assert mem['battle']['cards_selected'] == ['ゼンマイン']
    assert mem['battle']['cards_used'] == []


@pytest.mark.parametrize('missing', [None, (None, None), (0, None)])
def test_unread_count_can_reuse_a_measured_zero_enemy_soldier_count(missing):
    mem = memory(soldiers=(0, 0))
    p._card_battle_reading(panel(mem, soldiers=missing), mem['battle'])
    assert p.card_list_step(cards(['ゼンマイン']), mem) == [p.pad('a')]
    assert mem['battle']['card_assessment']['enemy_soldiers'] == 0
    assert mem['battle']['card_assessment']['enemy_soldier_hp_upper'] == 0


def test_unread_count_cannot_reuse_a_positive_enemy_soldier_count():
    mem = memory(soldiers=(0, 1))
    p._card_battle_reading(panel(mem, soldiers=(0, None)), mem['battle'])
    assert p.card_list_step(cards(['ゼンマイン']), mem) == [p.pad('a')]
    assert mem['battle']['card_assessment']['enemy_soldiers'] is None
    assert mem['battle']['card_assessment']['enemy_soldier_hp_upper'] == 60


def test_incomplete_battle_hp_cannot_authorize_from_a_previous_one_hp_reading():
    mem = memory(enemy_hp=1, soldiers=(0, 0))
    partial = panel(mem, soldiers=(0, 0))
    partial.battle.enemy_hp = None
    assert p.battle_step(partial, mem) == []
    assert p.card_list_step(cards(['ゼンマイン']), mem) == [p.pad('a')]
    assert mem['battle']['card_assessment']['enemy_hp'] is None
    assert mem['battle']['card_assessment']['lethal'] is None


def test_a_live_panel_on_the_card_menu_replaces_the_old_damage_inputs():
    mem = memory(enemy_hp=1, soldiers=(0, 0))
    screen = cards(['ゼンマイン'])
    screen.battle = Battle('クミン', 27, 'ココット', 22)
    screen.field_soldiers = (0, 6)
    assert p.card_list_step(screen, mem) == [p.pad('a')]
    assert mem['battle']['card_assessment']['enemy_hp'] == 27
    assert mem['battle']['card_assessment']['damage_lower_bound'] == 0


@pytest.mark.parametrize('enemy,side,allowed,role', [
    ('ミント', 'attack', True, 'no_autonomous_egg_trigger'),
    ('ミモザ', 'attack', True, 'no_autonomous_egg_trigger'),
    ('ミモザ', 'defense', False, 'nonlethal_egg_risk'),
    ('ミモザ', None, False, 'nonlethal_egg_risk'),
    ('だれか', None, False, 'damage_or_egg_risk_unclassified'),
])
def test_known_eggless_thought_zero_defense_override_and_unknown(enemy, side, allowed, role):
    mem = memory(enemy=enemy, enemy_hp=30, ally='しゅじんこう', ally_hp=90,
                 soldiers=(6, 6), side=side)
    assert p.card_list_step(cards(['ゼンマイン']), mem) == [p.pad('a')]
    assert mem['battle']['card_assessment']['reason'] == role
    assert mem['battle']['card_assessment']['allowed'] is allowed


def test_normal_egg_drop_does_not_need_to_penetrate_the_soldier_pool():
    mem = memory('イッテツーン')
    assert p.card_list_step(cards(['イッテツーン']), mem) == [p.pad('a')]
    cur = mem['battle']
    assert cur['card_assessment']['damage_lower_bound'] == 0
    assert cur['card_assessment']['lethal'] is False
    assert cur['card_assessment']['reason'] == 'egg_drop_candidate_not_a_kill'
    assert cur['cards_used'] == []
    assert cur['egg_drop_watch']['evidence_version'] == 2
    cur['enemy_hp'] = 26
    p._observe_egg_drop_candidate(mem, cur)
    assert cur['enemy_egg_drop_expected'] is True
    assert not cur.get('enemy_egg_dropped')


def test_thought_zero_manekko_egg_dropper_is_not_reclassified_as_no_threat():
    # シフォン62 + ココット24 = 86 → 余り6。思考0でもイッテツーンの
    # 卵落8は成立し、「敵が自発使用しない」だけの通常許可へ落とさない。
    mem = memory('イッテツーン', enemy='シフォン', enemy_hp=30, ally='ココット', ally_hp=24)
    assert p.card_list_step(cards(['イッテツーン']), mem) == [p.pad('a')]
    cur = mem['battle']
    assert cur['card_assessment']['reason'] == 'egg_drop_candidate_not_a_kill'
    assert cur['egg_drop_watch']['card'] == 'イッテツーン'
    assert cur['egg_drop_watch']['threshold'] == 7


def test_eggless_enemy_is_not_reclassified_as_an_egg_drop_target():
    # キャラウェイは卵なし。思考0優先順の修正で、卵落値が数値上は成立しても
    # 卵落候補へ再分類されないことを固定する。
    mem = memory('イッテツーン', enemy='キャラウェイ', enemy_hp=30, ally='ココット', ally_hp=24)
    assert p.card_list_step(cards(['イッテツーン']), mem) == [p.pad('a')]
    cur = mem['battle']
    assert cur['card_assessment']['reason'] == 'no_autonomous_egg_trigger'
    assert 'egg_drop_watch' not in cur


@pytest.mark.parametrize('enemy', ['クイーン', 'にせヒーロー', 'プリンス', 'せいめいたい'])
def test_general_boss_never_uses_normal_general_egg_drop_as_permission(enemy):
    mem = memory('イッテツーン', enemy=enemy, enemy_hp=70, ally='どうし', ally_hp=90)
    assert p._egg_drop_evidence(mem['battle'], 'イッテツーン') is None
    assert p.card_list_step(cards(['イッテツーン']), mem) == [p.pad('a')]
    assert mem['battle']['card_assessment']['target_kind'] == 'boss_general'
    assert mem['battle']['card_assessment']['egg_drop_fit'] is None


def test_boss_control_effect_does_not_require_a_visible_followup():
    mem = memory('クースカン', enemy='プリンス', enemy_hp=100, ally='どうし', ally_hp=90)
    mem['battle']['planned_cards'] = ['クースカン', 'クースカン', 'ゼンマイン']
    assert p.card_list_step(cards(['クースカン']), mem) == [p.pad('a')]
    assert mem['battle']['card_assessment']['reason'] == 'boss_carry_priority'
    assert mem['battle']['cards_selected'] == ['クースカン']
    assert mem['battle']['cards_used'] == mem['battle']['cards_unclassified'] == []


def test_visible_control_chain_starts_without_claiming_a_kill_or_halved_soldier_hp():
    mem = memory('クースカン', enemy='プリンス', enemy_hp=100, ally='どうし', ally_hp=90)
    assert p.card_list_step(cards(['クースカン', 'クースカン', 'ゼンマイン']), mem) == [p.pad('a')]
    cur = mem['battle']
    assert cur['card_assessment']['reason'] == 'boss_carry_priority'
    assert cur['card_assessment']['remaining_hp_upper'] == 50
    assert cur['card_assessment']['enemy_soldier_hp_upper'] == 600
    assert cur['cards_selected'] == ['クースカン']
    assert cur['cards_used'] == []


def test_two_half_card_selections_do_not_authorize_zenmain_against_a_live_prince_soldier():
    mem = memory(enemy='プリンス', enemy_hp=25, ally='どうし', ally_hp=90, soldiers=(6, 1))
    mem['battle'].update(cards_selected=['クースカン', 'クースカン'],
                        cards_unclassified=['クースカン', 'クースカン'])
    assert p.card_list_step(cards(['ゼンマイン']), mem) == [p.pad('a')]
    current = mem['battle']['card_assessment']
    assert current['enemy_soldier_hp_upper'] == 100
    assert current['damage_lower_bound'] == 0
    assert current['remaining_hp_upper'] == 25
    assert mem['battle']['cards_selected'] == ['クースカン', 'クースカン', 'ゼンマイン']


def test_extra_attack_card_is_an_alternative_not_permission_to_use_weak_attack():
    mem = memory()
    screen = cards(['ゼンマイン', 'キャトルミュー'])
    assert p.card_list_step(screen, mem) == [p.pad('down')]
    assert mem['battle']['cards_selected'] == []
    assert mem['battle']['card_flow']['card'] == 'キャトルミュー'
    assert p.card_list_step(cards(['ゼンマイン', 'キャトルミュー'], 1), mem) == [p.pad('a')]
    assert mem['battle']['cards_selected'] == ['キャトルミュー']
    assert mem['battle']['card_assessment']['reason'] == 'single_card_lethal'


@pytest.mark.parametrize('survival', [False, True])
def test_lethal_card_beats_nonlethal_egg_drop_in_both_live_selection_routes(survival):
    mem = memory('ブラッキー', enemy_hp=27, soldiers=(0, 0))
    cur = mem['battle']
    if survival:
        cur['planned_cards'] = []
        cur['card_flow'] = {'card': None, 'stage': 'list', 'survival': True, 'list_ticks': 0}
        p._survival_state(mem, cur)
    names = ['ブラッキー', 'イッテツーン', 'ゼンマイン']
    assert p.card_list_step(cards(names), mem) == [p.pad('down')]
    assert p.card_list_step(cards(names, 1), mem) == [p.pad('down')]
    assert p.card_list_step(cards(names, 2), mem) == [p.pad('a')]
    assert cur['cards_selected'] == ['ゼンマイン']
    assert cur['card_assessment']['reason'] == 'single_card_lethal'


@pytest.mark.parametrize('hp,choice', [(12, 'エンジェリン'), (22, 'ゼンマイン'), (24, 'ゼンマイン')])
def test_health_need_decides_whether_healing_precedes_a_lethal_card(hp, choice):
    mem = memory('ブラッキー', ally_hp=hp, enemy_hp=27, soldiers=(0, 0))
    names = ['ブラッキー', 'エンジェリン', 'ゼンマイン']
    p.card_list_step(cards(names), mem)
    assert mem['battle']['card_flow']['card'] == choice


def test_control_without_attack_follows_a_visible_heal_instead(monkeypatch):
    # ally 10 vs enemy 27: halving (14 left) would still leave us behind.
    # This alternatives test is independent of the #5802 losing-battle override.
    monkeypatch.setattr('docich.hanjuku.judgment.battle._ordinary_general_losing_battle',
                        lambda cur: False)
    mem = memory('クースカン', ally_hp=10)
    assert p.card_list_step(cards(['クースカン', 'エンジェリン']), mem) == [p.pad('down')]
    assert p.card_list_step(cards(['クースカン', 'エンジェリン'], 1), mem) == [p.pad('a')]
    assert mem['battle']['cards_selected'] == ['エンジェリン']
    assert mem['battle']['card_assessment']['reason'] == 'healing_not_a_kill'


def test_fabard_is_a_survival_choice_and_beats_the_weaker_finisher():
    mem = memory()
    assert p.card_list_step(cards(['ゼンマイン', 'ファバード']), mem) == [p.pad('down')]
    assert p.card_list_step(cards(['ゼンマイン', 'ファバード'], 1), mem) == [p.pad('a')]
    assert mem['battle']['cards_selected'] == ['ファバード']


def test_old_flow_permission_and_inferred_drop_flags_cannot_bypass_a_remaining_guard():
    mem = memory('バルムンク')
    mem['battle']['card_flow'].update(damage_allowed=True, lethal=True)
    mem['battle'].update(enemy_egg_dropped=True, enemy_egg_drop_expected=True)
    assert p.card_list_step(cards(['バルムンク']), mem) == [p.pad('b')]
    assert mem['battle']['card_assessment']['reason'] == 'boss_only_balmung'
    assert_not_spent(mem)


@pytest.mark.parametrize('scope', ['outer', 'battle', 'both'])
def test_old_summon_flag_is_invalidated_by_current_complete_melee_panel(scope):
    mem = memory()
    if scope in ('outer', 'both'):
        mem['egg_battle'] = True
    if scope in ('battle', 'both'):
        mem['battle']['egg_battle'] = True
    screen = cards(['ゼンマイン'])
    screen.battle = Battle('クミン', 27, 'ココット', 22)
    screen.field_soldiers = (0, 6)
    assert p.card_list_step(screen, mem) == [p.pad('a')]
    assert mem['battle']['card_assessment']['target_kind'] == 'general'
    assert not mem['egg_battle']
    assert not mem['battle']['egg_battle']
    assert mem['battle']['cards_selected'] == ['ゼンマイン']
    assert mem['battle']['cards_used'] == []


def test_old_summon_flag_without_a_current_summon_observation_cannot_authorize_a():
    mem = memory()
    mem['egg_battle'] = True
    assert p.card_list_step(cards(['ゼンマイン']), mem) == [p.pad('a')]
    assert mem['battle']['card_assessment']['target_kind'] == 'unknown'
    assert mem['battle']['card_assessment']['reason'] == 'damage_or_egg_risk_unclassified'


@pytest.mark.parametrize('enemy,target', [('クミン', 'egg_monster'), ('クイーン', 'boss_monster'),
                                        ('ハードロボ', 'boss_monster')])
def test_measured_summon_is_separate_from_ordinary_enemy_hp_and_damage_gate(enemy, target):
    mem = memory(enemy=enemy)
    mem['battle']['card_summon_observed'] = True
    assert p.card_list_step(cards(['ゼンマイン']), mem) == [p.pad('a')]
    assessment = mem['battle']['card_assessment']
    assert assessment['target_kind'] == target
    assert assessment['enemy_hp'] is assessment['lethal'] is None
    assert assessment['reason'] == 'summon_already_observed'


@pytest.mark.parametrize('old_enemy,card', [('クミン', 'ゼンマイン'), ('ミント', 'ゼンマイン'),
                                         ('クミン', 'イッテツーン')])
@pytest.mark.parametrize('during_list', [False, True])
def test_different_combatant_panel_cannot_borrow_old_hp_or_egg_permissions(old_enemy, card, during_list):
    mem = memory(card, enemy=old_enemy, enemy_hp=1, soldiers=(0, 0))
    changed = Battle('ソーピニヨン', 40, 'ココット', 22)
    screen = cards([card])
    if during_list:
        screen.battle = changed
        screen.field_soldiers = (0, 6)
    else:
        assert p.battle_step(Screen([], None, '', kind='battle', battle=changed,
                                   field_soldiers=(0, 6)), mem) == []
    assert p.card_list_step(screen, mem) == [p.pad('a')]
    assert mem['battle']['card_assessment']['target_kind'] == 'unknown'
    assert mem['battle']['card_assessment']['allowed'] is False
    assert mem['battle']['cards_selected'] == [card]
    assert mem['battle']['cards_used'] == []


def test_an_old_already_selected_announcement_is_not_reclassified_as_never_used():
    mem = memory()
    cur = mem['battle']
    cur['cards_selected'] = ['ゼンマイン']
    cur['card_flow'].update(stage='announce', selection_planned=True,
                            announce_retried=True)  # already-retried: go straight to unclassified
    for _ in range(p.CARD_ANNOUNCE_LIMIT):
        assert p.card_list_step(cards(['ゼンマイン']), mem) == []
    assert p.card_list_step(cards(['ゼンマイン']), mem) == [p.pad('b')]
    assert cur['cards_selected'] == cur['cards_unclassified'] == ['ゼンマイン']
    assert cur['cards_used'] == []


def test_survival_list_uses_the_same_gate_and_then_a_real_egg():
    mem = memory('バルムンク')
    cur = mem['battle']
    cur['card_flow'] = {'card': None, 'stage': 'list', 'survival': True, 'list_ticks': 0}
    p._survival_state(mem, cur)
    assert p.card_list_step(cards(['バルムンク']), mem) == [p.pad('b')]
    assert_not_spent(mem)
    assert p.battle_menu_step(menu(selected=0), mem) == [p.pad('a')]
    assert cur['survival']['egg_attempted'] is True
    assert not cur.get('okunote_only_observed')


def test_menu_hp_observation_keeps_the_defender_delay_margin():
    mem = memory(enemy='ソーピニヨン', enemy_hp=48, side='defense')
    screen = cards(['ゼンマイン'])
    screen.battle = Battle('ソーピニヨン', 37, 'ココット', 22)
    screen.field_soldiers = (0, 6)
    p.card_list_step(screen, mem)
    assert mem['battle']['defender_enemy_hp_drop'] == 11


@pytest.mark.parametrize('card,enemy', [('ゼンマイン', 'ミント'), ('イッテツーン', 'クミン'),
                                     ('エンジェリン', 'クミン')])
@pytest.mark.parametrize('dead', ['ally_hp', 'enemy_hp'])
def test_zero_hp_panel_cannot_authorize_a_card_through_non_damage_permission(card, enemy, dead):
    mem = memory(card, enemy=enemy)
    mem['battle'][dead] = 0
    assert p.card_list_step(cards([card]), mem) == [p.pad('b')]
    assert_not_spent(mem)


def test_selected_or_unclassified_copy_is_not_automatically_reselected_as_alternative():
    mem = memory('バルムンク')
    mem['battle'].update(cards_selected=['キャトルミュー'], cards_unclassified=['キャトルミュー'])
    assert p.card_list_step(cards(['バルムンク', 'キャトルミュー']), mem) == [p.pad('b')]
    assert mem['battle']['cards_selected'] == ['キャトルミュー']


@pytest.mark.parametrize('enemy', ['クミン', 'プリンス'])
def test_full_hp_nonlethal_cards_are_selected_in_normal_and_boss_battles(enemy):
    mem = memory('ゼンマイン', enemy=enemy, enemy_hp=60, ally='どうし', ally_hp=90,
                 soldiers=(6, 6))
    mem['battle']['start_ally_hp'] = 90
    assert p.card_list_step(cards(['ゼンマイン']), mem) == [p.pad('a')]
    assert mem['battle']['cards_selected'] == ['ゼンマイン']
    assert mem['battle']['card_assessment']['reason'] in {
        'nonlethal_egg_risk', 'damage_or_egg_risk_unclassified', 'damage_not_a_kill'}


def test_control_without_followup_is_selected_instead_of_latching_cards_exhausted():
    mem = memory('クースカン', enemy='クミン', enemy_hp=60, ally='どうし', ally_hp=90,
                 soldiers=(6, 6))
    cur = mem['battle']
    cur['start_ally_hp'] = 90
    cur['card_flow'] = {'card': None, 'stage': 'list', 'survival': True, 'list_ticks': 0}
    p._survival_state(mem, cur)
    assert p.card_list_step(cards(['クースカン']), mem) == [p.pad('a')]
    assert cur['cards_selected'] == ['クースカン']
    assert cur['card_assessment']['reason'] in {'control_has_no_observed_followup',
                                                'halving_not_a_kill',
                                                'control_then_melee_not_a_kill'}
    assert cur['survival'].get('cards_exhausted') is not True


def test_current_assessment_is_bounded_and_history_is_independent_of_battle_lifetime():
    mem = memory()
    p.card_list_step(cards(['ゼンマイン']), mem)
    assessment = deepcopy(mem['last_card_assessment'])
    mem.pop('battle')
    assert mem['last_card_assessment'] == assessment
    assert set(assessment) == {'card', 'enemy_hp', 'ally_soldiers', 'enemy_soldiers',
                               'target_kind', 'raw_damage_min', 'enemy_soldier_hp_upper',
                               'damage_lower_bound', 'remaining_hp_upper', 'lethal',
                               'egg_drop_fit', 'allowed', 'reason', 'tick'}


@pytest.mark.parametrize('enemy,has_egg', [('キャラウェイ', False), ('ココット', True)])
def test_fabard_is_conserved_when_measured_melee_is_overwhelming(enemy, has_egg):
    # owner 2026-12-18: HP・戦闘力・兵数で押し切っている通常戦では、
    # ファバードのような強い札を使わず後の危険な戦闘へ残す。
    # owner 2026-12-22: ただし卵持ちの敵を一撃で倒せるなら、すぐに使う。
    ident = {'game': 'hanjuku-hero', 'runtime_id': 'g1-abcdef12', 'generation': 1,
             'lease_id': 'l'}
    mem = memory('ファバード', enemy=enemy, enemy_hp=16, ally='ヴィーナス',
                 ally_hp=70, soldiers=(5, 1))
    cur = mem['battle']
    cur.update(start_ally_hp=82, start_enemy_hp=24,
               melee_opening_scope=[dict(ident), 'ヴィーナス', enemy, 82, 24],
               melee_opening_army=[5, 2])
    mem['_run_identity'] = dict(ident)

    actions = p.card_list_step(cards(['ファバード']), mem)
    if has_egg:
        assert actions == [p.pad('a')]
        return
    assert actions == [p.pad('b')]
    assert_not_spent(mem)
    assert cur['card_flow'] is None
    assert 'ファバード' in cur['card_advantage_conserved']
    assert any(r.get('decision') == 'battle_card_advantage_conserved'
               and r.get('card') == 'ファバード'
               for r in mem.get('_records', []))
