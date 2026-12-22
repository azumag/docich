"""Observed losing defense can take one irreversible chance, never the hero."""
from copy import deepcopy
import pytest
from docich import hanjuku_policy as p
from docich.hanjuku_screen import Screen, Battle
from docich.hanjuku_font import TextLine


def memory():
    return {'chapter': 1, 'battle': {'ally': 'トレビス', 'enemy': 'シャルドネ',
        'castle': 'ゴーメン', 'side': 'defense', 'start_ally_hp': 66,
        'start_enemy_hp': 56, 'ally_hp': 22, 'enemy_hp': 56, 'cards_used': [],
        'card_evidence_version': 1, 'planned_cards': [], 'step': None}}


def menu(hidden=False):
    return Screen([TextLine(208, tuple((176+8*i,ch) for i,ch in enumerate('おくのて')))],
                  None, 'おくのて', kind='battle_menu', menu_cursor=208,
                  hidden_battle_commands=hidden)


def test_g510_trevis_losing_no_resource_defense_selects_last_chance_once():
    mem = memory()
    assert p.okunote_step(menu(), mem) == [p.pad('a')]
    cur = mem['battle']
    assert cur['okunote_last_resort_selected']
    assert any(r['decision'] == 'battle_okunote_last_resort' for r in mem['_records'])
    # A repeat/fading parent cannot enter another irreversible lottery, but
    # v366 resends an undelivered A boundedly while the row stays readable.
    for _ in range(4):
        assert p.okunote_step(menu(), mem) == [p.pad('a')]
    assert p.okunote_step(menu(), mem) == [p.pad('b')]
    assert sum(r['decision'] == 'battle_okunote_last_resort' for r in mem['_records']) == 1


def test_gray_rows_are_scrolled_before_confirming_last_resort():
    mem = memory()
    assert p.okunote_step(menu(True), mem) == [p.pad('down')]
    assert not mem['battle'].get('okunote_last_resort_selected')
    assert p.okunote_step(menu(), mem) == [p.pad('a')]


@pytest.mark.parametrize('changes', [
    {'ally': 'どうし'}, {'ally': 'しゅじんこう'}, {'ally': 'だいじん'},
    {'ally': '不明'}, {'enemy': '不明'}, {'enemy': 'クイーン'},
    {'side': 'attack'}, {'castle': None}, {'castle': '前章の城'},
    {'ally_hp': 60}, {'ally_hp': 0}, {'ally_hp': None}, {'ally_hp': True},
    {'enemy_hp': 44}, {'enemy_hp': 0}, {'start_enemy_hp': None},
    {'start_ally_hp': 999}, {'enemy_hp': 999},
    {'planned_cards': ['クースカン']}, {'card_flow': {'stage': 'menu'}}, {'egg_battle': True},
])
def test_hero_uncertainty_healthy_fight_and_chart_plan_keep_risk_decline(changes):
    mem = memory(); mem['battle'].update(changes)
    assert p.okunote_step(menu(), mem) == [p.pad('b')]
    assert not any(r['decision'] == 'battle_okunote_last_resort' for r in mem['_records'])


def test_no_current_menu_receipt_never_authorizes_last_chance():
    mem = memory()
    assert not p._defender_last_resort(mem, mem['battle'])
    mem['battle']['okunote_only_observed'] = True
    assert p._defender_last_resort(mem, mem['battle'])


def test_exhausted_healthy_rejection_reopens_once_on_later_losing_panel():
    # 60x6 against 56x8 is not yet a losing melee (49 now is, #2864).
    mem = memory(); cur = mem['battle']; cur['ally_hp'] = 60
    assert p.okunote_step(menu(), mem) == [p.pad('b')]
    cur['ally_hp'] = 22
    panel = Screen([], None, '', kind='battle', battle=Battle('シャルドネ', 56, 'トレビス', 22))
    # Initial battle_start stabilization is not part of this existing fight.
    assert p.battle_step(panel, mem) == [p.pad('b')]
    assert cur['okunote_last_resort_reopened'] and not cur['survival']['exhausted']
    assert any(r['decision'] == 'battle_okunote_recheck' for r in mem['_records'])
    assert p.okunote_step(menu(), mem) == [p.pad('a')]
    p.battle_step(panel, mem)
    assert sum(r['decision'] == 'battle_okunote_recheck' for r in mem['_records']) == 1


@pytest.mark.parametrize("hidden", [False, True])
def test_a_new_live_resource_invalidates_old_gray_menu_evidence(hidden):
    mem = memory(); mem['battle']['okunote_only_observed'] = True
    screen = menu(hidden); screen.lines.append(TextLine(192, tuple((176+8*i,ch) for i,ch in enumerate('きりふだ'))))
    assert p.okunote_step(screen, mem) == [p.pad('b')]
    assert not mem['battle']['okunote_only_observed']


def g1075_memory(**changes):
    """g1075 10-30 11:04 フヌイヌム: デュオニソス 54 vs アンディーブ 36, soldiers 1 vs 3."""
    cur = {'ally': 'デュオニソス', 'enemy': 'アンディーブ', 'castle': 'フヌイヌム',
           'side': 'defense', 'start_ally_hp': 54, 'start_enemy_hp': 36,
           'ally_hp': 28, 'enemy_hp': 36, 'cards_used': [], 'card_evidence_version': 1,
           'planned_cards': [], 'step': None, 'card_soldiers_current': True,
           'ally_soldiers': 1, 'enemy_soldiers': 3}
    cur.update(changes)
    return {'chapter': 4, 'battle': cur}


def test_g1075_measured_losing_melee_takes_last_chance_before_hp_halves():
    # 28*2 > 54: the old half-HP rule declined here and フヌイヌム fell.
    mem = g1075_memory()
    assert p.okunote_step(menu(), mem) == [p.pad('a')]
    assert mem['battle']['okunote_last_resort_selected']
    rec = [r for r in mem['_records'] if r['decision'] == 'battle_okunote_last_resort']
    assert len(rec) == 1 and rec[0]['observed_metric']['ally_hp'] == 28
    assert not any(r['decision'] == 'battle_okunote_risk_declined' for r in mem['_records'])


def test_trevis_losing_melee_before_half_hp_takes_last_chance():
    # 34/66 is above half HP, but 34x6 against 56x8 is a measured losing melee.
    mem = memory(); mem['battle']['ally_hp'] = 34
    assert p.okunote_step(menu(), mem) == [p.pad('a')]
    assert any(r['decision'] == 'battle_okunote_last_resort' for r in mem['_records'])


@pytest.mark.parametrize('changes', [
    {'ally_hp': 50, 'card_soldiers_current': False},   # 300 vs 288: not losing
    {'enemy_hp': 28},                                 # enemy already lost over 20%
    {'ally': 'しゅじんこう'}, {'side': 'attack'}, {'castle': 'ゴーメン'},
    {'egg_battle': True}, {'planned_cards': ['クースカン']},
])
def test_melee_rule_keeps_existing_exclusions(changes):
    mem = g1075_memory(**changes)
    if changes == {'enemy_hp': 28}:
        # The enemy is already damaged, but the low-HP losing melee opens the
        # lottery (owner 2026-11-04); the last-resort record stays absent.
        assert p.okunote_step(menu(), mem) in ([p.pad('a')], [p.pad('down')], [p.pad('up')])
        assert not any(r['decision'] == 'battle_okunote_last_resort' for r in mem['_records'])
        return
    assert p.okunote_step(menu(), mem) == [p.pad('b')]
    assert not any(r['decision'] == 'battle_okunote_last_resort' for r in mem['_records'])


def spent_egg_melee(**changes):
    """g1754 2026-12-22 18:37: ランプータン's summon is gone, back in plain melee."""
    mem = memory()
    mem['chapter'] = 12
    mem['battle'].update({
        'ally': 'フリオニール', 'enemy': 'ランプータン', 'castle': 'アルマムーン',
        'start_ally_hp': 67, 'ally_hp': 33, 'start_enemy_hp': 27, 'enemy_hp': 27,
        'enemy_summon_observed': True, 'card_summon_observed': False,
        'summon_enemy_hp': 40, 'summon_egg_unavailable': True}, **changes)
    return mem


@pytest.mark.parametrize('soldiers', [{}, {
    'card_soldiers_current': True, 'ally_soldiers': 3, 'enemy_soldiers': 3}])
def test_a_melee_we_lead_after_the_enemy_egg_is_spent_never_draws_okunote(soldiers):
    mem = spent_egg_melee(**soldiers)
    assert p.okunote_step(menu(), mem) == [p.pad('b')]
    assert not any('last_resort' in r['decision'] or 'preempt' in r['decision']
                   for r in mem['_records'])


@pytest.mark.parametrize('changes', [
    {'ally_hp': 20},                          # behind on HP
    {'ally_hp': 12, 'enemy_hp': 11, 'start_enemy_hp': 11},   # one bad clash from falling
    {'card_summon_observed': True},           # the summon is on screen
    {'card_soldiers_current': True, 'ally_soldiers': 0, 'enemy_soldiers': 6,
     'ally': 'トレビス', 'start_ally_hp': 66, 'enemy': 'シャルドネ', 'start_enemy_hp': 56}])
def test_other_defenses_keep_the_last_resort(changes):
    mem = spent_egg_melee(**changes)
    assert p.okunote_step(menu(), mem) == [p.pad('a')]


def test_a_menu_b_does_not_close_falls_back_to_the_old_route():
    mem = spent_egg_melee()
    actions = [p.okunote_step(menu(), mem) for _ in range(12)]
    assert actions[0] == [p.pad('b')]
    assert [p.pad('a')] in actions
    # back in melee the ordinary B/A play goes on; one stuck box is recorded once
    assert sum(r['decision'] == 'battle_okunote_ahead_menu_stuck' for r in mem['_records']) == 1


def test_a_summon_drawn_behind_the_menu_is_not_a_plain_melee():
    from docich.hanjuku.judgment.battle import _melee_ahead_eggless
    cur = spent_egg_melee()['battle']
    assert _melee_ahead_eggless(cur)
    cur['menu_shows_summon'] = True
    assert not _melee_ahead_eggless(cur)
