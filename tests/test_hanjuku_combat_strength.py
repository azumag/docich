"""Named generals with conflicting HP/attack; not a damage or win-rate model."""
from copy import deepcopy

import pytest

from docich import hanjuku_policy as p
from test_hanjuku_survival import grey_menu_label, menu


def duel(ally='カシュー', enemy='チコリ', hp=28, enemy_hp=18, soldiers=(0, 0)):
    return {'ally': ally, 'enemy': enemy, 'ally_hp': hp, 'enemy_hp': enemy_hp,
            'start_ally_hp': hp, 'start_enemy_hp': enemy_hp,
            'side': 'attack', 'planned_cards': [], 'card_soldiers_current': True,
            'ally_soldiers': soldiers[0], 'enemy_soldiers': soldiers[1],
            'cards_used': [], 'card_evidence_version': 1}


def test_more_hp_does_not_hide_cashews_lower_attack_from_egg_decision():
    cur = duel()  # カシュー: HP39/戦闘1, チコリ: HP18/戦闘3.
    mem = {'battle': cur}
    needed, evidence = p._own_egg_needed(mem, cur, (28, 39))
    assert needed is True
    assert evidence['ally_combat'] == 1 and evidence['enemy_combat'] == 3
    assert evidence['ally_melee_score'] < evidence['enemy_melee_score']
    assert evidence['strong_general'] is False  # old maximum-HP assessment
    assert not cur.get('survival') and not cur.get('cards_selected')


def test_hp_lead_can_still_be_behind_and_open_the_real_rescue_menu():
    cur = duel()
    assert p._behind(cur) is True
    assert p._survival_needed(cur) is True
    mem = {'chapter': 1, 'battle': cur}
    # No safe card row on this actual parent-menu reading: select the egg.
    assert p.battle_menu_step(menu(('たまごをつかう',)), mem) == [p.pad('a')]
    assert cur['survival']['egg_attempted']
    assert cur.get('cards_used') == []


def test_lower_hp_with_higher_attack_is_not_the_hp_only_behind_signal():
    cur = duel(ally='チコリ', enemy='カシュー', hp=18, enemy_hp=24)
    assert p._behind(cur) is False
    assert p._hold_melee_egg({'battle': cur}, cur, {'きりふだ', 'たまごをつかう'}) is True


def test_hp_double_is_not_advantage_but_weak_general_can_accept_risk():
    cur = duel(hp=39)
    cur['survival'] = {'exhausted': True, 'cards_uncertain': False}
    assert p._healthy_melee_advantage(cur) is False
    assert p._hero_retreat_needed(cur) is False
    assert p._hero_retreat_open({'battle': cur}, cur) is None
    assert cur['retreat_assessment']['reason'] == 'accept_risk_after_resources_exhausted'
    cur['survival']['exhausted'] = False
    assert p._survival_needed(cur) is True
    assert p._hero_retreat_needed(cur) is False
    assert cur['retreat_assessment']['threshold_active'] is False


def test_current_soldiers_can_offset_attack_but_unknown_soldiers_cannot():
    cur = duel(hp=39, soldiers=(6, 0))
    assert p._own_egg_needed({'battle': cur}, cur, (39, 39))[0] is False
    cur['card_soldiers_current'] = False
    assert p._own_egg_needed({'battle': cur}, cur, (39, 39))[0] is False
    # At 28 HP, the actual six soldiers change this decision; stale ones do not.
    cur.update(ally_hp=28, card_soldiers_current=True)
    assert p._own_egg_needed({'battle': cur}, cur, (28, 39))[0] is False
    cur['card_soldiers_current'] = False
    assert p._own_egg_needed({'battle': cur}, cur, (28, 39))[0] is True


@pytest.mark.parametrize('side', ['ally', 'enemy'])
def test_unknown_generals_cannot_license_egg_conservation_or_retreat_suppression(side):
    cur = duel(hp=39)
    cur[side] = '未確認'
    assert p._own_egg_needed({'battle': cur}, cur, (39, 39))[0] is True
    assert not p._healthy_melee_advantage(cur)
    assert not p._hold_melee_egg({'battle': cur}, cur, {'きりふだ'})


@pytest.mark.parametrize('value', [None, True, False, 0, -1, 16, '8', 8.0])
def test_invalid_attack_values_are_unknown_not_a_safe_multiplier(monkeypatch, value):
    row = p.reference.GENERAL_STATS['カシュー']
    monkeypatch.setitem(p.reference.GENERAL_STATS, 'カシュー', (row[0], value, *row[2:]))
    cur = duel(hp=39)
    assert p._own_egg_needed({'battle': cur}, cur, (39, 39))[0] is True
    assert not p._healthy_melee_advantage(cur)


@pytest.mark.parametrize('change', [{'ally': p.NAME}, {'enemy': 'クイーン'},
                                    {'egg_battle': True}, {'card_summon_observed': True},
                                    {'card_context_unclassified': True}, {'ally_hp': 12}])
def test_attack_score_does_not_relax_existing_protection(change):
    cur = duel(ally='ヴィーナス', enemy='カシュー', hp=82, enemy_hp=19, soldiers=(2, 3))
    cur.update(change)
    assert not p._healthy_melee_advantage(cur)


def test_assessment_is_pure_and_stays_json_serializable():
    import json
    cur = duel(); mem = {'battle': cur}; before = deepcopy(mem)
    needed, evidence = p._own_egg_needed(mem, cur, (28, 39))
    assert needed
    assert mem == before
    assert json.loads(json.dumps(evidence))['ally_combat'] == 1


def test_old_hp_only_learning_cannot_govern_the_new_combat_context():
    from docich import hanjuku_experience as e
    cur = duel(); mem = {'chapter': 1, 'battle': cur}
    key = e.situation_key('egg_summon', mem)
    assert 'ctx4' in key.split('|')
    assert 'ally_combat=1' in key.split('|') and 'enemy_combat=3' in key.split('|')
    legacy = key.replace('|ctx4|', '|ctx3|').split('|ally_combat=')[0]
    exp = {'schema': 1, 'situations': {legacy: {'kind': 'egg_summon', 'actions': {
        'attack': {'wins': 20, 'losses': 0}, 'use_egg': {'wins': 0, 'losses': 5}}}}}
    before = deepcopy(exp)
    assert e.preferred(exp, key, default='use_egg', kind='egg_summon') == 'use_egg'
    assert exp == before


def test_unknown_attack_is_never_added_to_a_monster_skill_key():
    from docich import hanjuku_experience as e
    mem = {'chapter': 1, 'battle': duel(), 'monster_panel': {'ally': 'ワラワラ', 'enemy': 'エッグスライム'}}
    key = e.situation_key('monster_menu', mem)
    assert 'ctx4' not in key and 'combat=' not in key


@pytest.mark.parametrize('soldiers,needed', [((0, 0), True), ((1, 0), False),
                                           ((0, 1), True), ((6, 6), True)])
def test_current_army_and_each_generals_attack_both_affect_the_decision(soldiers, needed):
    cur = duel(soldiers=soldiers)
    assert p._own_egg_needed({'battle': cur}, cur, (28, 39))[0] is needed


@pytest.mark.parametrize('egg_uses,expected', [(1, 'use_egg'), (0, 'attack')])
def test_learned_attack_cannot_override_combat_danger_or_unlock_zero_eggs(egg_uses, expected):
    from docich import hanjuku_experience as e
    from test_hanjuku_survival import wounded_egg_screen
    cur = duel(); mem = {'chapter': 1, 'battle': cur, 'egg_uses': {'カシュー': egg_uses}}
    key = e.situation_key('egg_summon', mem)
    mem['_experience'] = {'schema': 1, 'situations': {key: {'kind': 'egg_summon', 'actions': {
        'attack': {'wins': 20, 'losses': 0}, 'use_egg': {'wins': 0, 'losses': 5}}}}}
    screen = wounded_egg_screen(28, ally='カシュー', enemy='エッグスライム')
    screen.egg_rows[1].hp = 1
    screen.text += 'たまごをつかう'
    p.egg_battle_step(screen, mem)
    assert mem['egg_action'] == expected
    assert mem['egg_uses']['カシュー'] == egg_uses  # selection is not consumption


def test_named_unknown_attack_cannot_turn_an_hp_lead_into_a_melee_default():
    cur = duel(ally='未確認', hp=39)
    assert p._behind(cur) is True
    assert p._behind({'ally_hp': 39, 'enemy_hp': 18}) is False  # monster HP-only


@pytest.mark.parametrize('egg_uses,expected', [(1, 'use_egg'), (0, 'attack')])
def test_hotload_rechecks_an_existing_attack_without_unlocking_zero_eggs(egg_uses, expected):
    from test_hanjuku_survival import wounded_egg_screen
    cur = duel()
    mem = {'chapter': 1, 'battle': cur, 'egg_uses': {'カシュー': egg_uses},
           'egg_battle': True, 'egg_action': 'attack', 'egg_needed': True,
           'egg_key': 'old|ctx3', '_records': []}
    screen = wounded_egg_screen(28, ally='カシュー', enemy='エッグスライム')
    screen.egg_rows[1].hp = 1
    screen.text += 'たまごをつかう'
    p.egg_battle_step(screen, mem)
    assert mem['egg_action'] == expected
    assert mem['egg_uses']['カシュー'] == egg_uses


def test_favorable_full_army_does_not_use_egg_when_card_row_is_missing():
    cur = duel(ally='ヴィーナス', enemy='カシュー', hp=82, enemy_hp=39, soldiers=(6, 6))
    mem = {'chapter': 1, 'battle': cur}
    p._survival_state(mem, cur).update(cards_checked=3, cards_exhausted=True)
    assert p.battle_menu_step(menu(('たまごをつかう', 'たいきゃく')), mem) == [p.pad('b')]
    assert cur['survival']['egg_attempted'] is False
    assert mem['_records'][-1]['decision'] == 'battle_egg_conserve'
    assert not p._hero_retreat_needed(cur)  # conserving a real egg is not exhausted defeat
    assert cur['cards_used'] == []


@pytest.mark.parametrize('change', [{'ally_hp': 12}, {'ally_hp': 40}, {'ally': p.NAME},
                                    {'card_summon_observed': True},
                                    {'enemy_soldiers': None}, {'ally_soldiers': 7},
                                    {'ally_soldiers': 3, 'enemy': 'ゼウス', 'enemy_hp': 85}])
def test_missing_card_row_keeps_the_measured_health_and_attack_guards(change):
    cur = duel(ally='ヴィーナス', enemy='カシュー', hp=82, enemy_hp=39, soldiers=(6, 6))
    cur.update(change)
    assert not p._hold_melee_egg({'battle': cur}, cur, {'たまごをつかう'})


def test_unread_armies_keep_the_egg_only_on_a_clear_hp_and_combat_margin():
    """Owner 2026-11-05 (有利なのに卵を無駄に使う) replaced the old rule that unread
    soldiers never allow conservation: 82 against 39 is clear on HP alone, so the
    egg stays; a nearly even fight (see test_hanjuku_hp_only_egg_margin.py) does not."""
    cur = duel(ally='ヴィーナス', enemy='カシュー', hp=82, enemy_hp=39, soldiers=(6, 6))
    cur['card_soldiers_current'] = False
    assert p._hold_melee_egg({'battle': cur}, cur, {'たまごをつかう'})
    cur.update(enemy='ゼウス', enemy_hp=85)    # an even, strong opponent: no clear margin
    assert not p._hold_melee_egg({'battle': cur}, cur, {'たまごをつかう'})


@pytest.mark.parametrize('later_hp', [82, 12])
def test_conservation_stops_menu_tours_but_new_critical_hp_reopens_rescue(later_hp):
    from test_hanjuku_card_damage_gate import panel
    cur = duel(ally='ヴィーナス', enemy='カシュー', hp=82, enemy_hp=39, soldiers=(6, 6))
    cur.update(step=None, castle=None, tactics_done=[], cards_selected=[], cards_unclassified=[])
    mem = {'chapter': 1, 'tick': 12, 'battle': cur}
    p._survival_state(mem, cur).update(cards_checked=3, cards_exhausted=True)
    p.battle_menu_step(menu(('たまごをつかう', 'たいきゃく')), mem)
    cur['ally_hp'] = later_hp
    for _ in range(3):
        actions = p.battle_step(panel(mem, soldiers=(6, 6)), mem)
        if later_hp == 82:
            assert all('b' not in action.get('buttons', []) for action in actions)
            assert cur['survival']['opens'] == 0
        else:
            assert actions == [p.pad('b')]
            break
    assert cur['survival']['egg_attempted'] is False


@pytest.mark.parametrize('uses', [0, 1, None])
def test_observed_zero_is_not_a_conserved_rescue_resource(uses):
    cur = duel(ally='チコリ', enemy='カシュー', hp=18, enemy_hp=24)
    mem = {'chapter': 1, 'battle': cur, 'egg_uses': {'チコリ': uses}}
    screen = menu(('たまごをつかう', 'たいきゃく'))
    if uses == 0:
        grey_menu_label(screen, 'たまごをつかう')
    assert p.battle_menu_step(screen, mem) == [p.pad('b')]
    if uses == 0:
        assert cur['survival']['exhausted'] is True
        assert not cur['survival'].get('conserving_melee')
        assert not p._hero_retreat_needed(cur)
        assert cur['retreat_assessment']['reason'] == 'accept_risk_after_resources_exhausted'
    else:
        assert cur['survival']['conserving_melee'] is True
        assert cur['survival']['exhausted'] is False
        assert not p._hero_retreat_needed(cur)
    assert cur['survival']['egg_attempted'] is False


def test_hotloaded_conservation_rechecks_a_new_named_zero_before_continuing():
    from test_hanjuku_card_damage_gate import panel
    cur = duel(ally='チコリ', enemy='カシュー', hp=18, enemy_hp=24)
    cur.update(step=None, castle=None, tactics_done=[], cards_selected=[], cards_unclassified=[])
    mem = {'chapter': 1, 'battle': cur, 'egg_uses': {'チコリ': 1}}
    p.battle_menu_step(menu(('たまごをつかう', 'たいきゃく')), mem)
    mem['egg_uses']['チコリ'] = 0
    assert not p._hold_melee_egg(mem, cur, {'たまごをつかう'})
    assert p.battle_step(panel(mem, soldiers=(0, 0)), mem) == [p.pad('b')]
    greyed = grey_menu_label(menu(('たまごをつかう', 'たいきゃく')), 'たまごをつかう')
    p.battle_menu_step(greyed, mem)
    assert cur['survival']['exhausted'] is True and not p._hero_retreat_needed(cur)
    assert cur['retreat_assessment']['reason'] == 'accept_risk_after_resources_exhausted'
    assert mem['egg_uses']['チコリ'] == 0


@pytest.mark.parametrize('cached', [False, True])
@pytest.mark.parametrize('uses,expected', [(1, 'use_egg'), (0, 'pass')])
def test_unknown_combat_overrides_learned_or_saved_pass_without_unlocking_zero(cached, uses, expected):
    from docich import hanjuku_experience as e
    cur = duel(ally='未確認', enemy='ミント', hp=39, enemy_hp=18)
    mem = {'chapter': 1, 'battle': cur, 'egg_uses': {'未確認': uses}}
    key = e.situation_key('battle_menu', mem)
    mem['_experience'] = {'schema': 1, 'situations': {key: {'kind': 'battle_menu', 'actions': {
        'pass': {'wins': 20, 'losses': 0}, 'use_egg': {'wins': 0, 'losses': 5}}}}}
    if cached:
        mem.update(indep_menu=True, indep_menu_action='pass', indep_menu_key=key)
        cur['independent'] = {'kind': 'battle_menu', 'key': key, 'action': 'pass'}
    actions = p.battle_menu_step(menu(('たまごをつかう',)), mem)
    assert mem['indep_menu_action'] == expected
    assert actions == [p.pad('a' if uses else 'b')]
    assert mem['egg_uses']['未確認'] == uses
    if cached:
        assert cur['independent']['action'] == expected


def test_the_egg_menu_gets_one_bounded_retry():
    """g1163 2026-11-12 18:0x: the menu opened, the box never became readable."""
    cur = duel()
    mem = {'chapter': 1, 'battle': cur, 'egg_uses': {'カシュー': 2}}
    assert p.battle_menu_step(menu(('たまごをつかう',)), mem) == [p.pad('a')]
    assert cur['survival']['egg_attempts'] == 1
    mem['egg_recheck'] = []                 # the count was re-read after the selection
    cur['survival']['egg_pending'] = False
    assert p._egg_before_retreat(mem, cur) is True, 'one failed selection may retry'
    cur['survival']['egg_attempts'] = 2
    assert p._egg_before_retreat(mem, cur) is False, 'the retry is bounded'


def test_a_failed_egg_selection_retries_after_the_general_loses_more_hp():
    # owner 2026-11-23 (#5143/#5144): 選択が使用に至らなかったことは卵が
    # 使えない証拠ではない。HP がさらに減ったら上限まで再試行し、卵を残して
    # 敗北する経路を減らす（上限は小さく、入力が効かないメニューで輪にならない）。
    from docich.hanjuku.judgment import battle as rules
    cur = duel()
    mem = {'chapter': 1, 'battle': cur, 'egg_uses': {'カシュー': 4}}
    cur['survival'] = {'egg_attempted': True, 'egg_attempts': 2,
                       'egg_attempt_hp': 28, 'opens': 0, 'pending_opens': 0}
    assert p._egg_before_retreat(mem, cur) is False, 'HP が変わらなければ再試行しない'
    cur['ally_hp'] = 20
    assert p._egg_before_retreat(mem, cur) is True, 'HP 減少後は再試行する'
    cur['survival']['egg_attempts'] = rules.EGG_ATTEMPT_HARD_LIMIT
    assert p._egg_before_retreat(mem, cur) is False, '上限で止まる'


def test_the_hp_drop_retry_can_reselect_the_visible_egg_in_the_menu():
    # docich#5536 follow-up: the outer retry gate is meaningless unless the
    # open survival menu uses the same counted budget instead of the binary
    # egg_attempted flag.
    cur = duel()
    mem = {'chapter': 1, 'battle': cur, 'egg_uses': {'カシュー': 4}}
    cur['survival'] = {'egg_attempted': True, 'egg_attempts': 2,
                       'egg_attempt_hp': 28, 'opens': 0, 'pending_opens': 0,
                       'menu_ticks': 0, 'cards_checked': 0, 'cards_attempted': []}
    cur['ally_hp'] = 20
    assert p._egg_before_retreat(mem, cur) is True
    assert p.battle_menu_step(menu(('たまごをつかう',)), mem) == [p.pad('a')]
    assert cur['survival']['egg_attempts'] == 3
    assert cur['survival']['egg_attempt_hp'] == 20
    assert cur['survival']['egg_wait'] == 0

def test_thought_zero_enemy_holds_the_egg_until_critical_hp():
    # owner 2026-12-18: 思考パターン0の敵は自発的に卵を使わないため、
    # 不利なだけの白兵でこちらの卵を消費しない。瀕死（危険HP帯）では使う。
    cur = duel(ally='カシュー', enemy='シフォン', hp=28, enemy_hp=60)
    mem = {'chapter': 1, 'battle': cur, '_records': []}
    assert p._thought_zero_egg_conservation(mem, cur)['thought'] == 0
    assert p.battle_menu_step(menu(('たまごをつかう', 'たいきゃく')), mem) == [p.pad('b')]
    assert cur['survival']['egg_attempted'] is False
    rec = mem['_records'][-1]
    assert rec['decision'] == 'battle_egg_conserve'
    assert rec['observed_metric']['conservation']['rule'] == 'enemy_copycat_egg'

    critical = duel(ally='カシュー', enemy='シフォン', hp=12, enemy_hp=60)
    critical_mem = {'chapter': 1, 'battle': critical, '_records': []}
    assert p._thought_zero_egg_conservation(critical_mem, critical) is None
    assert p.battle_menu_step(menu(('たまごをつかう', 'たいきゃく')), critical_mem) == [p.pad('a')]
    assert critical['survival']['egg_attempted'] is True


def test_thought_zero_fragile_low_max_hp_holder_does_not_conserve_again():
    # docich#7551: ヘスティア(max25)はHP19/敵62で fragile holder 用の生存確認が
    # メニューを開いたのに、thought-zero 温存が固定HP12まで卵を閉じ出し、
    # 白い卵行を見たまま敗北した。開くトリガとメニュー内判断を同じ危険帯へ揃える。
    cur = duel(ally='ヘスティア', enemy='ブラマンジェ', hp=19, enemy_hp=62)
    mem = {'chapter': 11, 'battle': cur, '_records': []}
    assert p._critical_survival_needed(cur) is False
    assert p._fragile_low_max_hp_egg_risk(cur) is True
    assert p._thought_zero_egg_conservation(mem, cur) is not None
    assert p._hold_melee_egg(mem, cur, {'たまごをつかう', 'たいきゃく'}) is False
    assert p.battle_menu_step(menu(('たまごをつかう', 'たいきゃく')), mem) == [p.pad('a')]
    assert cur['survival']['egg_attempted'] is True


def test_thought_zero_hold_does_not_apply_to_player_castle_defense_override():
    cur = duel(ally='カシュー', enemy='ブラマンジェ', hp=28, enemy_hp=60)
    cur['side'] = 'defense'
    mem = {'chapter': 1, 'battle': cur}
    assert p._thought_zero_egg_conservation(mem, cur) is None
    assert p._hold_melee_egg(mem, cur, {'たまごをつかう'}) is False


def test_muscat_low_max_hp_egg_is_not_hidden_by_high_combat_score():
    """マスカット(最大27/戦闘15/初期卵あり)はhp*戦闘の見かけ有利で卵を温存しない。"""
    cur = duel(ally='マスカット', enemy='バジル', hp=21, enemy_hp=24)
    cur.update(start_ally_hp=27, start_enemy_hp=24)
    assert p._behind(cur) is False  # 21*9 > 24*3: 従来ヒューリスティックは有利側
    assert p._survival_needed(cur) is True
    needed, evidence = p._own_egg_needed({'battle': cur}, cur, (21, 27))
    assert needed is True
    assert evidence['rule'] == 'fragile_low_max_hp'
    assert evidence['fragile_low_max_hp'] is True


def test_muscat_fragile_window_requires_losing_hp_and_a_real_margin_gap():
    cur = duel(ally='マスカット', enemy='バジル', hp=22, enemy_hp=24)
    cur.update(start_ally_hp=27, start_enemy_hp=24)
    assert p._survival_needed(cur) is False  # まだ最大HPの8割超
    cur['ally_hp'] = 21
    cur['enemy_hp'] = 20
    assert p._survival_needed(cur) is False  # HPで後れていない

def test_muscat_fragile_menu_does_not_conserve_available_white_egg():
    from test_hanjuku_survival import menu
    cur = duel(ally='マスカット', enemy='バジル', hp=21, enemy_hp=24)
    cur.update(start_ally_hp=27, start_enemy_hp=24)
    mem = {'chapter': 1, 'battle': cur}
    assert p._hold_melee_egg(mem, cur, {'きりふだ', 'たまごをつかう'}) is False
    assert p.battle_menu_step(menu(('たまごをつかう', 'たいきゃく')), mem) == [p.pad('a')]
    assert cur['survival']['egg_attempted'] is True


def test_fragile_survival_with_unread_start_hp_does_not_crash_retreat_judgment():
    cur = duel(ally='マスカット', enemy='バジル', hp=21, enemy_hp=24)
    cur.update(start_ally_hp=None, start_enemy_hp=24)
    assert p._survival_needed(cur) is True
    assert p._default_retreat_needed(cur) is False
