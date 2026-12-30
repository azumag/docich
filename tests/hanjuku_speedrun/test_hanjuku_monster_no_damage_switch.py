"""Measured no-effect summon skills switch to their other row (v2518)."""
from types import SimpleNamespace

from docich.hanjuku_speedrun.hanjuku.flows import battle_menus as menus
from docich.hanjuku_speedrun.hanjuku.judgment import battle as battle_judgment


def view(*, ally='はんぎょじん', enemy='シュゼット', enemy_hp=90, cursor=176,
         skills=('もりこうげき', 'あしひれアタック'), soldiers=0):
    rows = [SimpleNamespace(known=s, y=160 + 16 * i)
            for i, s in enumerate([*skills, 'たまごにもどれ'])]
    return SimpleNamespace(
        menu_rows=rows,
        egg_rows=[SimpleNamespace(name=ally, hp=300, side='ally'),
                  SimpleNamespace(name=enemy, hp=enemy_hp, side='enemy')],
        menu_cursor=cursor,
        # A lone human general is one raw enemy-palette unit.
        field_soldiers=(None, soldiers + 1),
    )


def memory():
    return {'chapter': 8, 'tick': 1, '_records': [],
            'battle': {'step': 'S1', 'ally': 'ガスパチョ', 'enemy': 'シュゼット'}}


def close_turn(mem):
    """Mirror decide()'s summon_turn_hold cleanup at the next box."""
    for key in ('monster_menu_key', 'monster_menu_cursor', 'monster_menu_hold',
                'monster_menu_choice', 'monster_menu_choice_key', 'monster_panel'):
        mem.pop(key, None)


def send_turn(sc, mem):
    mem['tick'] += 1       # compressed tick path: the stall latch cannot advance
    mem['_records'] = []
    actions = []
    for _ in range(4):
        actions = menus.monster_menu_step(sc, mem)
        if actions == [menus.pad('a')]:
            break
        action = mem.get('monster_menu_choice')
        index = {'skill1': 0, 'skill2': 1, 'retreat': len(sc.menu_rows) - 1}.get(action)
        if index is None:
            raise AssertionError(f'no choice to send: {actions!r}')
        sc.menu_cursor = sc.menu_rows[index].y
    else:
        raise AssertionError('never sent')
    action = mem.get('monster_menu_choice')
    records = list(mem['_records'])
    close_turn(mem)
    return action, actions, records


def test_chain_confirm_does_not_count_the_same_turn_twice():
    sc = view(cursor=160)
    mem = {'chapter': 8, 'tick': 5, '_records': [],
           'battle': {'step': 'S1', 'ally': 'ガスパチョ', 'enemy': 'シュゼット'},
           'monster_no_damage': {'skill2': 0},
           'monster_no_damage_scope': ['はんぎょじん', 'シュゼット', 'S1'],
           'monster_no_damage_pending': {
               'scope': ['はんぎょじん', 'シュゼット', 'S1'],
               'slot': 'skill2', 'tick': 4, 'enemy_hp': 90, 'enemy_soldiers': 0}}
    first = menus.monster_menu_step(sc, mem)
    menus.chain_confirm(menus.monster_menu_step, sc, mem, first)
    assert mem['monster_no_damage']['skill2'] == 1
    assert [r['decision'] for r in mem['_records']
            if r['decision'] == 'monster_skill_no_damage'] == ['monster_skill_no_damage']


def test_the_same_tick_after_a_send_is_not_a_new_turn():
    sc = view(cursor=176)
    mem = memory()
    mem['tick'] = 5
    assert menus.monster_menu_step(sc, mem) == [menus.pad('a')]
    assert mem['monster_no_damage_pending']['tick'] == 5
    close_turn(mem)
    mem['_records'] = []
    menus.monster_menu_step(sc, mem)
    assert mem['monster_no_damage'] == {}
    assert 'monster_skill_no_damage' not in [r['decision'] for r in mem['_records']]
    assert mem['monster_no_damage_pending']['slot'] == 'skill2'


def test_two_flat_turns_move_hangyojin_from_ashihire_to_mori():
    sc = view()
    mem = memory()
    assert send_turn(sc, mem)[0] == 'skill2'
    assert send_turn(sc, mem)[0] == 'skill2'
    action, _, records = send_turn(sc, mem)
    assert action == 'skill1'
    choice = next(r for r in records if r['decision'] == 'monster_menu_choice')
    assert choice['observed_metric']['monster_no_damage_replaced'] is True
    assert mem['monster_no_damage']['skill2'] == 2
    # The replacement is a real trial, not a one-turn detour: until skill1 is
    # itself measured no-effect twice, the reference-table winner must not
    # immediately restore the immune skill2 row.
    assert send_turn(sc, mem)[0] == 'skill1'


def test_a_hp_change_means_damage_and_does_not_count_the_skill():
    sc = view()
    mem = memory()
    assert send_turn(sc, mem)[0] == 'skill2'
    sc.egg_rows[1].hp = 72
    action, _, records = send_turn(sc, mem)
    assert action == 'skill2'
    assert 'monster_skill_no_damage' not in [r['decision'] for r in records]
    assert mem['monster_no_damage'] == {}


def test_the_no_damage_switch_never_enters_a_forbidden_zero_slot():
    sc = view(ally='カメレオンマン', enemy='ラズベリー', enemy_hp=63, cursor=160,
              skills=('たべちゃうぞー', 'とけこむぞー'))
    mem = memory()
    mem['battle']['enemy'] = 'ラズベリー'
    # カメレオンマンの1技目は対将軍に有効、2技目は対将軍0なので
    # general_zero_slots が2技目を禁じる。1技目が実効なしでも禁じた側へは切り替えない。
    actions = [send_turn(sc, mem)[0] for _ in range(3)]
    assert actions == ['skill1', 'skill1', 'skill1']
    assert mem['monster_no_damage']['skill1'] == 2


def test_battle_end_does_not_carry_the_measurement_into_the_next_battle():
    mem = {'monster_no_damage': {'skill2': 2},
           'monster_no_damage_scope': ['はんぎょじん', 'シュゼット', 'S1'],
           'monster_no_damage_pending': {'slot': 'skill2'}}
    battle_judgment.reset_battle_controls(mem)
    assert 'monster_no_damage' not in mem
    assert 'monster_no_damage_scope' not in mem
    assert 'monster_no_damage_pending' not in mem


def test_the_no_damage_replacement_credits_the_row_it_actually_chose():
    sc = view(cursor=176)
    mem = memory()
    mem['tick'] = 10
    mem['monster_no_damage'] = {'skill2': 2}
    mem['monster_no_damage_scope'] = ['はんぎょじん', 'シュゼット', 'S1']
    mem['monster_stall'] = {
        'scope': ['はんぎょじん', 'シュゼット'], 'enemy_hp': 90,
        'enemy_soldiers': 0, 'turns': {'skill2': 1},
        'last': 'skill2', 'tick': 1, 'ally_hp_start': 300}
    assert menus.monster_menu_step(sc, mem) == [menus.pad('up')]
    assert mem['monster_menu_choice'] == 'skill1'
    assert mem['monster_stall']['turns'] == {'skill2': 1, 'skill1': 1}
    assert mem['monster_stall']['last'] == 'skill1'
