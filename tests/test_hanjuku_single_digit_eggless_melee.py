"""一桁HP・卵なしの通常将軍は、危険でなければ卵を使わず白兵で押し切る。"""
import pytest

from docich import hanjuku_policy as p
from test_hanjuku_survival import memory, battle, menu


def finish_memory(ally_hp=30, enemy_hp=5, *, enemy='ミント', soldiers=(0, 0),
                  enemy_panel_egg_seen=False):
    mem = memory(ally_hp, enemy_hp)
    cur = mem['battle']
    cur.update(enemy=enemy, start_enemy_hp=enemy_hp, start_ally_hp=90,
               enemy_panel_egg_seen=enemy_panel_egg_seen,
               ally_soldiers=soldiers[0], enemy_soldiers=soldiers[1],
               card_soldiers_current=True)
    return mem


def finish(mem):
    return p._single_digit_eggless_melee_finish(mem, mem['battle'])


def test_single_digit_eggless_enemy_is_finished_by_melee_even_below_seven_tenths():
    mem = finish_memory()
    cur = mem['battle']
    evidence = finish(mem)
    assert evidence is not None
    assert evidence['rule'] == 'single_digit_eggless_melee_finish'
    assert evidence['enemy_egg_basis'] == 'panel_absent'
    assert p._hold_melee_egg(mem, cur, {'たまごをつかう'}) is True


def test_rescue_menu_closes_without_egg_even_when_card_row_is_absent():
    mem = finish_memory()
    cur = mem['battle']
    p._survival_state(mem, cur)
    screen = menu(('たまごをつかう', 'たいきゃく'))
    assert p.battle_menu_step(screen, mem) == [p.pad('b')]
    assert cur['survival']['conserving_melee'] is True
    assert cur['survival']['egg_attempted'] is False
    record = mem['_records'][-1]
    assert record['decision'] == 'battle_egg_conserve'
    assert record['rule'] == 'single_digit_eggless_melee_finish'
    assert (record['observed_metric']['conservation']['rule']
            == 'single_digit_eggless_melee_finish')


def test_battle_panel_opens_neither_opening_resource_nor_rescue_menu():
    mem = finish_memory()
    assert p._opening_resource_menu(mem, mem['battle']) is None
    screen = battle(mem)
    screen.field_soldiers = (0, 0)
    actions = p.battle_step(screen, mem)
    assert actions
    assert all('b' not in action.get('buttons', []) for action in actions)
    assert not mem['battle'].get('survival')
    assert not any(record['decision'] in ('battle_opening_resource_menu', 'battle_survival_early_resource',
                                          'battle_egg_before_retreat')
                   for record in mem.get('_records', []))
    assert any(record['decision'] == 'battle_melee' for record in mem['_records'])


@pytest.mark.parametrize('enemy_hp', range(1, 10))
def test_every_single_digit_enemy_hp_qualifies_with_a_sufficient_lead(enemy_hp):
    mem = finish_memory(ally_hp=max(30, enemy_hp * 3), enemy_hp=enemy_hp)
    assert finish(mem) is not None


@pytest.mark.parametrize('enemy_hp', [0, 10, 11, 40])
def test_non_single_digit_enemy_hp_does_not_qualify(enemy_hp):
    mem = finish_memory(enemy_hp=enemy_hp)
    assert finish(mem) is None


@pytest.mark.parametrize('ally_hp,enemy_hp', [(20, 9), (14, 5), (26, 9), (12, 1)])
def test_insufficient_or_critical_ally_hp_does_not_qualify(ally_hp, enemy_hp):
    mem = finish_memory(ally_hp=ally_hp, enemy_hp=enemy_hp)
    assert finish(mem) is None


def test_enemy_with_a_visible_egg_does_not_qualify_and_can_use_own_egg():
    mem = finish_memory(enemy_panel_egg_seen=True)
    cur = mem['battle']
    assert finish(mem) is None
    p._survival_state(mem, cur).update(cards_checked=3, cards_exhausted=True)
    assert p.battle_menu_step(menu(('たまごをつかう', 'たいきゃく')), mem) == [p.pad('a')]
    assert cur['survival']['egg_attempted'] is True


def test_unread_enemy_panel_egg_uses_only_static_eggless_evidence():
    eggless = finish_memory(enemy='ミント', enemy_panel_egg_seen=None)
    assert finish(eggless) is not None
    assert finish(eggless)['enemy_egg_basis'] == 'static_eggless'
    holder = finish_memory(enemy='クミン', enemy_panel_egg_seen=None)
    assert finish(holder) is None


def test_zero_enemy_soldiers_may_use_a_stale_last_observation():
    mem = finish_memory(soldiers=(0, 0))
    mem['battle']['card_soldiers_current'] = False
    assert finish(mem) is not None


@pytest.mark.parametrize('field_soldiers', [(0, 0), (None, None)])
def test_conserving_latch_survives_unread_counts_and_opening_hp_loss_while_finish_holds(field_soldiers):
    mem = finish_memory()
    cur = mem['battle']
    cur['card_soldiers_current'] = False
    cur['survival'] = {'opens': 0, 'menu_ticks': 0, 'cards_checked': 0,
                       'cards_attempted': [], 'egg_attempted': False,
                       'conserving_melee': True, 'conserved_labels': ['たまごをつかう']}
    screen = battle(mem)
    screen.field_soldiers = field_soldiers
    actions = p.battle_step(screen, mem)
    assert cur['survival']['conserving_melee'] is True
    assert cur['survival']['opens'] == 0
    assert all('b' not in action.get('buttons', []) for action in actions)


def test_conserving_latch_still_releases_when_finish_no_longer_holds():
    mem = finish_memory(enemy_hp=10)
    cur = mem['battle']
    cur['survival'] = {'opens': 0, 'menu_ticks': 0, 'cards_checked': 0,
                       'cards_attempted': [], 'egg_attempted': False,
                       'conserving_melee': True, 'conserved_labels': ['たまごをつかう']}
    screen = battle(mem)
    screen.field_soldiers = (0, 0)
    p.battle_step(screen, mem)
    assert 'conserving_melee' not in cur['survival']


def test_remaining_enemy_soldiers_must_be_current_and_force_included():
    mem = finish_memory(ally_hp=30, enemy_hp=8, soldiers=(0, 3))
    assert finish(mem) is None
    strong = finish_memory(ally_hp=30, enemy_hp=1, soldiers=(1, 1))
    evidence = finish(strong)
    assert evidence is not None
    assert evidence['army_basis'] == 'current_force_with_soldiers'
    assert (evidence['ally_force'], evidence['enemy_force']) == (40, 11)
    strong['battle']['card_soldiers_current'] = False
    assert finish(strong) is None


def test_unread_enemy_soldiers_fail_closed():
    mem = finish_memory(soldiers=(0, None))
    assert finish(mem) is None


@pytest.mark.parametrize('update', [
    {'egg_battle': True},
    {'event_duel': True},
    {'card_summon_observed': True},
    {'enemy_summon_observed': True},
    {'enemy_transform_observed': True},
    {'card_hp_unread': True},
    {'card_context_unclassified': True},
    {'enemy': 'クイーン'},
    {'enemy': None},
    {'entry_evidence': 'measured_boss_entry'},
])
def test_non_ordinary_or_uncertain_battles_do_not_qualify(update):
    mem = finish_memory()
    mem['battle'].update(update)
    assert finish(mem) is None
