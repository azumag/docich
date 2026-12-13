"""v521: a summon with two zero-damage skills returns instead of repeating.

g1153 2026-11-08 17:45:26-17:47:25 JST: とうめいにんげん (イタズラがき /
イナイイナイバア) faced a transformed ゼウス. The enemy panel stayed at 85 HP
through seven own turns while the summon's HP fell 44 -> 31 -> 21 -> 11 -> 1,
and the log kept the choice (`monster_skill_stall` / monster_stall_both)
because returning would expose the general.

The menus here are synthetic frames in the shape the reader accepts. The
incident evidence is the live decision log
(run-soren-live/runtimes/g1153-e5c7fa38/hanjuku_decisions.previous.jsonl) and
the saved battle panel (decision-111.png, ゼウス 85 / ソーピニヨン 48); no
native menu frame of that turn was kept, so this test is not a replay of the
real pixels.
"""
from types import SimpleNamespace

from docich.hanjuku.flows import battle_menus
from docich.hanjuku.flows.battle_menus import (MONSTER_ATTACKLESS_TURNS, MONSTER_STALL_TURNS,
                                                _monster_stall_switch, monster_menu_step)
from docich.hanjuku.judgment.events import _monster_chikyu_choice, _monster_menu_attackless
from docich.hanjuku.os_layer.screen import parse
from test_hanjuku_chart_bot import monster_menu_frame

TOUMEI = ('イタズラがき', 'イナイイナイバア')


def menu(hp=44, enemy=('ゼウス', 85), cursor=0, skills=TOUMEI, ally_name='とうめいにんげん'):
    return parse(monster_menu_frame(list(skills), ally=(ally_name, hp),
                                    enemy=enemy, cursor=cursor))


def memory(enemy='ゼウス'):
    return {'chapter': 4, 'tick': 0,
            'battle': {'ally': 'ソーピニヨン', 'enemy': enemy, 'side': 'defense'}}


def decide(mem, screen):
    """One own turn: a later redraw forgets the cached choice."""
    mem['tick'] += 20
    mem.pop('monster_menu_choice', None)
    mem['_records'] = []
    buttons = monster_menu_step(screen, mem)
    return mem['monster_menu_choice'], buttons, [
        (r.get('decision'), r.get('strategy_variant')) for r in mem['_records']]


def test_the_two_zero_rows_are_read_from_the_opponent_column():
    ally = SimpleNamespace(name='とうめいにんげん', hp=44)
    general = SimpleNamespace(name='ゼウス', hp=85)
    monster = SimpleNamespace(name='コマイヌ', hp=85)
    assert _monster_menu_attackless('ally', ally, general, list(TOUMEI))
    assert _monster_menu_attackless('ally', ally, monster, list(TOUMEI))
    # Damage in either column keeps the menu out of the rule.
    woodball = SimpleNamespace(name='ウッドボール', hp=100)
    assert not _monster_menu_attackless('ally', woodball, general, ['たいあたり', 'ばくはつする'])
    # Fail closed: unknown monster, enemy-owned menu, unread spelling.
    assert not _monster_menu_attackless('ally', SimpleNamespace(name='なぞ', hp=10), general, list(TOUMEI))
    assert not _monster_menu_attackless('enemy', ally, general, list(TOUMEI))
    assert not _monster_menu_attackless('ally', ally, general, ['イタズラがき', 'ダークフォース'])
    assert not _monster_menu_attackless('ally', ally, None, list(TOUMEI))


def test_incident_sequence_tries_the_locked_instant_skill_once_then_returns():
    # とうめいにんげん's イタズラがき is an instant-death row against a lone
    # general (score 10**6), so the general attack lock pins skill1 even
    # while behind and the stall switch is blocked from the zero-damage
    # skill2. The attackless return judgment itself is unchanged: it fires
    # after that one locked attempt while behind and losing HP.
    mem = memory()
    choice, buttons, records = decide(mem, menu(44))
    assert choice == 'skill1'                      # locked instant-death skill
    assert ('monster_skill_stall', 'monster_stall_skill1') not in records
    choice, _, records = decide(mem, menu(31))
    assert choice == 'retreat'
    assert ('monster_skill_stall', 'monster_stall_general_zero_blocked') in records
    assert ('monster_skill_stall', 'monster_stall_return') in records
    record = next(r for r in mem['_records']
                  if r.get('strategy_variant') == 'monster_stall_return')
    choice, _, records = decide(mem, menu(21))
    assert choice == 'retreat'
    assert record['observed_metric']['attackless'] is True
    assert mem['monster_stall']['turns'] == {'skill1': MONSTER_ATTACKLESS_TURNS}


def test_return_reaches_the_egg_row_and_repeats_without_recounting():
    mem = memory()
    for hp in (44, 31, 21):
        decide(mem, menu(hp))
    assert mem['monster_menu_choice'] == 'retreat'
    turns = dict(mem['monster_stall']['turns'])
    # The confirm is sent once the cursor is confirmed on たまごに もどれ.
    choice, buttons, _ = decide(mem, menu(21, cursor=2))
    assert choice == 'retreat'
    assert buttons == [{'type': 'pad', 'buttons': ['a'], 'hold_ms': 100}]
    assert mem['monster_stall']['turns'] == turns     # no extra skill turn is spent


def test_a_damaging_menu_keeps_the_existing_two_skill_budget():
    mem = memory()
    mem['monster_stall'] = {'scope': ['ウッドボール', 'ゼウス'], 'enemy_hp': 85,
                            'turns': {'skill1': MONSTER_STALL_TURNS,
                                      'skill2': MONSTER_STALL_TURNS}}
    screen = parse(monster_menu_frame(['たいあたり', 'ばくはつする'],
                                      ally=('ウッドボール', 100), enemy=('ゼウス', 85), cursor=0))
    mem['tick'] += 20
    mem['_records'] = []
    monster_menu_step(screen, mem)
    assert mem['monster_menu_choice'] in ('skill1', 'skill2')
    assert ('monster_skill_stall', 'monster_stall_both') in [
        (r.get('decision'), r.get('strategy_variant')) for r in mem['_records']]


def test_special_monster_cycle_is_not_turned_into_a_return():
    mem = {'chapter': 3, 'tick': 0, 'battle': {'ally': 'ココット', 'enemy': 'ラズベリー'}}
    mem['monster_stall'] = {'scope': ['おめでとり', 'ラズベリー'], 'enemy_hp': 45,
                            'turns': {'skill1': MONSTER_ATTACKLESS_TURNS,
                                      'skill2': MONSTER_ATTACKLESS_TURNS}}
    screen = parse(monster_menu_frame(['ミカンをおす', 'あたためる'],
                                      ally=('おめでとり', 1000), enemy=('ラズベリー', 45), cursor=0))
    mem['tick'] += 20
    mem['_records'] = []
    monster_menu_step(screen, mem)
    assert mem['monster_menu_choice'] != 'retreat'


def test_the_return_latch_is_scoped_to_the_pair_and_enemy_hp():
    mem = memory()
    for hp in (44, 31, 21):
        decide(mem, menu(hp))
    assert mem['monster_menu_choice'] == 'retreat'
    # A different enemy panel HP is a new situation and starts a new count.
    choice, _, _ = decide(mem, menu(21, enemy=('ゼウス', 60)))
    assert choice in ('skill1', 'skill2')


def test_stall_switch_is_the_only_caller_entry_point_for_the_new_rule():
    mem = {'tick': 0}
    ally = SimpleNamespace(name='とうめいにんげん', hp=44)
    enemy = SimpleNamespace(name='ゼウス', hp=85)
    # The default stays on skill2 (behind); the switch and the return are both
    # decided from that same default on later turns while the HP loss continues.
    for hp, expected in ((44, 'skill2'), (31, 'skill1'), (21, 'retreat'), (21, 'retreat')):
        ally.hp = hp
        assert _monster_stall_switch(mem, 'ally', ally, enemy, 'skill2', 2,
                                     attackless=True) == expected
        mem['tick'] += 20
    # Once returned, an unread ally HP redraw keeps 'retreat' without recounting.
    turns = dict(mem['monster_stall']['turns'])
    ally.hp = None
    assert _monster_stall_switch(mem, 'ally', ally, enemy, 'skill2', 2,
                                 attackless=True) == 'retreat'
    assert mem['monster_stall']['turns'] == turns
    # The same behind-but-unhurt sequence keeps fighting instead of returning.
    mem = {'tick': 0}
    ally.hp = 44
    for expected in ('skill2', 'skill1', 'skill2'):
        assert _monster_stall_switch(mem, 'ally', ally, enemy, 'skill2', 2,
                                     attackless=True) == expected
        mem['tick'] += 20
    assert mem['monster_stall'].get('not_behind_keep') is True
    assert not mem['monster_stall'].get('returned')
    # Without the verified table the two-skill budget is unchanged.
    mem = {'tick': 0}
    ally.hp = 44
    for turn in range(4):
        mem['tick'] += 20
        action = _monster_stall_switch(mem, 'ally', ally, enemy, 'skill1', 2)
        assert action == ('skill1' if turn < MONSTER_STALL_TURNS else 'skill2')
    assert battle_menus.MONSTER_ATTACKLESS_TURNS == 1


def decide_hps(hps, *, enemy=('ゼウス', 85), skills=TOUMEI, ally_name='とうめいにんげん'):
    mem = memory(enemy[0])
    outcomes = [decide(mem, menu(hp, enemy=enemy, skills=skills, ally_name=ally_name))
                for hp in hps]
    return outcomes, mem


def variants(records):
    return [variant for _, variant in records]


def test_an_advantaged_zero_row_summon_does_not_return():
    # The instant-death skill1 is general-locked, so every turn stays on
    # skill1; the not-behind keep is recorded once (on the second turn)
    # instead of after trying the blocked zero-damage skill2.
    outcomes, mem = decide_hps((120, 110, 100))
    assert [choice for choice, _, _ in outcomes] == ['skill1', 'skill1', 'skill1']
    assert 'retreat' not in [choice for choice, _, _ in outcomes]
    assert [v for _, _, recs in outcomes for v in variants(recs)].count(
        'monster_stall_not_behind_keep') == 1
    assert not mem['monster_stall'].get('returned')


def test_a_finishable_enemy_is_pressed_when_ahead_but_disadvantaged_attackless_returns():
    # As above, the locked instant skill1 is pressed every turn; the
    # finishing keep is recorded on the second turn, and the disadvantaged
    # attackless return fires right after the single locked attempt.
    outcomes, mem = decide_hps((100, 90, 80), enemy=('ゼウス', 25))
    assert 'retreat' not in [choice for choice, _, _ in outcomes]
    assert [v for _, _, recs in outcomes for v in variants(recs)].count(
        'monster_stall_finishing_keep') == 1
    assert not mem['monster_stall'].get('returned')

    losing, losing_mem = decide_hps((20, 15, 10), enemy=('ゼウス', 25))
    assert [choice for choice, _, _ in losing] == ['skill1', 'retreat', 'retreat']
    assert losing_mem['monster_stall'].get('returned') is True


def test_eggman_zero_rows_do_not_return_while_even_or_ahead():
    skills = ('エッグチョップ', 'エッグキック')
    for hps in ((50, 50, 50), (100, 90, 80)):
        outcomes, mem = decide_hps(hps, enemy=('ゼウス', 50), skills=skills,
                                   ally_name='エッグマン')
        assert 'retreat' not in [choice for choice, _, _ in outcomes]
        assert 'monster_stall_not_behind_keep' in variants(outcomes[-1][2])
        assert not mem['monster_stall'].get('returned')


def test_chikyu_with_an_unknown_enemy_does_not_return_while_ahead():
    skills = ('だいじしん', 'ハルマゲドン')
    screen = menu(100, enemy=('なぞのてき', 50), skills=skills, ally_name='ちきゅうちゃん')
    panel = {row.side: row for row in screen.egg_rows if row.side}
    assert _monster_chikyu_choice('ally', panel['ally'], panel['enemy'], list(skills)) is None

    outcomes, mem = decide_hps((100, 90, 80), enemy=('なぞのてき', 50), skills=skills,
                               ally_name='ちきゅうちゃん')
    assert 'retreat' not in [choice for choice, _, _ in outcomes]
    assert 'monster_stall_not_behind_keep' in variants(outcomes[-1][2])
    assert not mem['monster_stall'].get('returned')
