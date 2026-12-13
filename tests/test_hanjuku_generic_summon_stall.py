"""A generic summon's stall switch still runs end-to-end (#2979 regression intent).

おめでとり's ミカン→あたためる order bypasses the stall count (#2945), so the
end-to-end coverage of the generic stall switch lives on an ordinary summon here.
"""
from types import SimpleNamespace

import pytest

from docich.hanjuku.flows import battle_menus as menus
from docich.hanjuku.flows.battle_menus import MONSTER_STALL_RETURN_TURNS, MONSTER_STALL_TURNS


def view(*, cursor=160, enemy_hp=45, ally_hp=300, ally_name='なると',
         skills=('ぎざぎざ', 'うずまき')):
    ally = SimpleNamespace(name=ally_name, hp=ally_hp, side='ally')
    other = SimpleNamespace(name='ラズベリー', hp=enemy_hp, side='enemy')
    skills = list(skills)
    return SimpleNamespace(
        menu_rows=[SimpleNamespace(known=s, y=160 + 16 * i)
                   for i, s in enumerate([*skills, 'たまごにもどれ'])],
        egg_rows=[ally, other], menu_cursor=cursor,
    )


def turn(sc, mem, observations=20):
    mem['tick'] += observations
    mem.pop('monster_menu_choice', None)
    mem['_records'] = []
    menus.monster_menu_step(sc, mem)
    return mem['monster_menu_choice'], [r.get('decision') for r in mem['_records']]


@pytest.fixture(autouse=True)
def no_return_risk(monkeypatch):
    monkeypatch.setattr(menus, '_summoner_return_risk', lambda *args: {})


def test_a_generic_summon_tries_its_other_skill_after_the_bounded_turns_then_records_it():
    # Both rows deal positive damage to a general (セクシーボンバー:
    # ダイナマイト 6 / ミサイルくん 4), so the stall switch between damaging
    # skills still runs end-to-end. なると's zero-damage partner is covered
    # by the general-lock test below instead.
    sc, mem = view(ally_name='セクシーボンバー', skills=('ダイナマイト', 'ミサイルくん')), {'chapter': 3, 'tick': 1}
    choices = [turn(sc, mem) for _ in range(2 * MONSTER_STALL_TURNS + 1)]
    actions = [c for c, _ in choices]
    first = actions[0]
    other = 'skill2' if first == 'skill1' else 'skill1'
    assert actions == [first] * MONSTER_STALL_TURNS + [other] * MONSTER_STALL_TURNS + [first]
    stalls = [i for i, (_, recs) in enumerate(choices) if 'monster_skill_stall' in recs]
    assert stalls == [MONSTER_STALL_TURNS, 2 * MONSTER_STALL_TURNS]


def test_a_generic_summon_against_a_general_never_stalls_into_its_zero_damage_skill():
    # なると vs ラズベリー (a general): うずまき deals 0 to generals, so the
    # stall switch is blocked and records monster_stall_general_zero_blocked
    # exactly once while skill1 keeps being chosen.
    sc, mem = view(), {'chapter': 3, 'tick': 1}
    actions, blocked_records = [], []
    for _ in range(2 * MONSTER_STALL_TURNS + 1):
        choice, _ = turn(sc, mem)
        actions.append(choice)
        blocked_records += [r for r in mem['_records']
                            if r.get('strategy_variant') == 'monster_stall_general_zero_blocked']
    assert actions == ['skill1'] * (2 * MONSTER_STALL_TURNS + 1)
    assert mem['monster_stall'].get('zero_blocked') is True
    assert len(blocked_records) == 1
    assert '対将軍で状態異常' in blocked_records[0].get('reason', '')


def test_a_redraw_of_the_same_turn_keeps_its_choice_and_is_not_counted():
    sc, mem = view(), {'chapter': 3, 'tick': 1}
    for _ in range(MONSTER_STALL_TURNS):
        choice = turn(sc, mem)[0]
        assert turn(sc, mem, observations=1)[0] == choice    # redraw: same choice
    assert mem['monster_stall']['turns'] == {choice: MONSTER_STALL_TURNS}


def run_ally_hps(sc, mem, hps):
    actions = []
    for hp in hps:
        sc.egg_rows[0].hp = hp
        actions.append(turn(sc, mem)[0])
    return actions


def test_a_stall_returns_the_summon_after_the_bounded_total_turns():
    # docich#4738: a summon that never moves the enemy panel returns instead
    # of grinding to death, but only once it is both behind and losing HP.
    sc, mem = view(ally_hp=55, enemy_hp=60), {'chapter': 3, 'tick': 1}
    hps = [55 - 5 * i for i in range(MONSTER_STALL_RETURN_TURNS + 1)]
    actions = run_ally_hps(sc, mem, hps)
    assert actions[-1] == 'retreat'
    assert all(a in ('skill1', 'skill2') for a in actions[:-1])
    assert mem['monster_stall'].get('returned') == 'bounded'
    assert mem['monster_stall'].get('ally_hp_start') == 55
    # The return latches: a redrawn menu keeps returning without recounting,
    # even if a redraw fails to read ally HP.
    turns = dict(mem['monster_stall']['turns'])
    assert turn(sc, mem)[0] == 'retreat'
    assert mem['monster_stall']['turns'] == turns
    sc.egg_rows[0].hp = None
    assert turn(sc, mem, observations=1)[0] == 'retreat'
    assert mem['monster_stall']['turns'] == turns


def test_a_stall_that_heals_back_does_not_return():
    sc, mem = view(ally_hp=55, enemy_hp=60), {'chapter': 3, 'tick': 1}
    hps = [55, 50, 45, 45, 50, 55, 55]
    actions = run_ally_hps(sc, mem, hps)
    assert 'retreat' not in actions
    assert mem['monster_stall'].get('not_behind_keep') is True


def test_unchosen_turn_stall_backfills_ally_hp_start_and_requires_new_loss():
    sc, mem = view(ally_hp=45, enemy_hp=60), {'chapter': 3, 'tick': 1}
    mem['monster_stall'] = {'scope': ['なると', 'ラズベリー'], 'enemy_hp': 60,
                            'turns': {'skill1': 3, 'skill2': 3}}
    assert turn(sc, mem)[0] in ('skill1', 'skill2')
    assert mem['monster_stall']['ally_hp_start'] == 45
    assert not mem['monster_stall'].get('returned')
    sc.egg_rows[0].hp = 40
    assert turn(sc, mem)[0] == 'retreat'
    assert mem['monster_stall'].get('returned') == 'bounded'


def test_an_advantaged_stall_does_not_return_the_summon():
    sc, mem = view(ally_hp=200, enemy_hp=100), {'chapter': 3, 'tick': 1}
    actions = run_ally_hps(sc, mem, [200] * (MONSTER_STALL_RETURN_TURNS + 2))
    assert 'retreat' not in actions
    assert mem['monster_stall'].get('not_behind_keep') is True


def test_an_even_stall_does_not_return_the_summon():
    sc, mem = view(ally_hp=60, enemy_hp=60), {'chapter': 3, 'tick': 1}
    actions = run_ally_hps(sc, mem, [60] * (MONSTER_STALL_RETURN_TURNS + 2))
    assert 'retreat' not in actions
    assert mem['monster_stall'].get('not_behind_keep') is True


def test_an_unread_ally_hp_does_not_return_the_summon():
    sc, mem = view(ally_hp=None, enemy_hp=60), {'chapter': 3, 'tick': 1}
    actions = run_ally_hps(sc, mem, [None] * (MONSTER_STALL_RETURN_TURNS + 2))
    assert 'retreat' not in actions
    assert mem['monster_stall'].get('ally_hp_start') is None
    assert mem['monster_stall'].get('not_behind_keep') is True


def test_a_behind_but_unhurt_stall_does_not_return_the_summon():
    sc, mem = view(ally_hp=40, enemy_hp=60), {'chapter': 3, 'tick': 1}
    actions = run_ally_hps(sc, mem, [40] * (MONSTER_STALL_RETURN_TURNS + 2))
    assert 'retreat' not in actions
    assert mem['monster_stall'].get('not_behind_keep') is True


def test_a_stall_returns_once_an_accumulated_budget_becomes_disadvantaged_and_losing():
    sc, mem = view(ally_hp=120, enemy_hp=60), {'chapter': 3, 'tick': 1}
    hps = [120] * MONSTER_STALL_RETURN_TURNS + [55]
    actions = run_ally_hps(sc, mem, hps)
    assert actions[:-1] and 'retreat' not in actions[:-1]
    assert actions[-1] == 'retreat'
    assert mem['monster_stall'].get('returned') == 'bounded'


def test_a_stall_keeps_tanking_when_the_bound_general_is_wounded(monkeypatch):
    monkeypatch.setattr(menus, '_summoner_return_risk',
                        lambda *args: {'rule': 'wounded_general', 'general_hp': 3})
    sc, mem = view(), {'chapter': 3, 'tick': 1}
    actions = [turn(sc, mem)[0] for _ in range(MONSTER_STALL_RETURN_TURNS + 2)]
    assert 'retreat' not in actions

def test_a_stall_keeps_the_summon_when_the_enemy_is_finishable():
    # Owner 2026-11-22: the live run returned at enemy HP 27 / ally HP 515
    # after the 6-turn bound, throwing away a winning summon.  Keep pressing.
    sc, mem = view(ally_hp=515, enemy_hp=27), {'chapter': 3, 'tick': 1}
    actions = [turn(sc, mem)[0] for _ in range(MONSTER_STALL_RETURN_TURNS + 2)]
    assert 'retreat' not in actions
    assert mem['monster_stall'].get('finishing_keep') is True
