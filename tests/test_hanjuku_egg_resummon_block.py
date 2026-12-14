"""召喚獣の帰還後に卵を選び直す無限ループの回帰テスト。"""
from types import SimpleNamespace

from docich.hanjuku.flows import battle_menus as menus
from docich.hanjuku.judgment.battle import reset_battle_controls
from test_hanjuku_boss_egg_use import _boss_mem, _egg_menu
from test_hanjuku_survival import menu as battle_menu


def monster_screen(*, ally_hp=300, enemy_hp=45, cursor=160):
    ally = SimpleNamespace(name='なると', hp=ally_hp, side='ally')
    enemy = SimpleNamespace(name='ラズベリー', hp=enemy_hp, side='enemy')
    return SimpleNamespace(
        menu_rows=[SimpleNamespace(known=s, y=160 + 16 * i)
                   for i, s in enumerate(['ぎざぎざ', 'うずまき', 'たまごにもどれ'])],
        egg_rows=[ally, enemy], menu_cursor=cursor)


def total_cap_screen():
    ally = SimpleNamespace(name='バルーンフィンチ', hp=1000, side='ally')
    enemy = SimpleNamespace(name='ヒュドラ', hp=1000, side='enemy')
    return SimpleNamespace(
        menu_rows=[SimpleNamespace(known=s, y=160 + i * 16)
                   for i, s in enumerate(['ふくらむ', 'シャウト', 'たまごに もどれ'])],
        egg_rows=[ally, enemy], menu_cursor=160)


def test_total_cap_blocks_boss_forced_resummon_and_attacks(monkeypatch):
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: mem.setdefault('_records', []).append({'decision': event, **kw}))
    mem = _boss_mem()
    mem['battle']['monster_menu_choices'] = menus.MONSTER_MENU_TOTAL_CHOICES + 1
    menus.monster_menu_step(total_cap_screen(), mem)
    assert mem['battle']['egg_resummon_blocked'] == 'total_cap'

    assert menus.egg_battle_step(_egg_menu(cursor=176), mem) == [menus.pad('a')]
    assert mem['egg_action'] == 'attack'
    assert 'egg_selected' not in mem['battle']
    assert any(r['decision'] == 'egg_resummon_blocked' for r in mem['_records'])


def test_battle_menu_use_egg_route_is_also_blocked(monkeypatch):
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: mem.setdefault('_records', []).append({'decision': event, **kw}))
    mem = {'chapter': 1, 'egg_uses': {'どうし': 2},
           'indep_menu': True, 'indep_menu_action': 'use_egg', 'indep_menu_key': 'test',
           'battle': {'enemy': 'ミント', 'ally': 'どうし', 'start_enemy_hp': 60,
                      'start_ally_hp': 90, 'enemy_hp': 50, 'ally_hp': 80, 'step': None,
                      'cards_used': [], 'card_evidence_version': 1,
                      'egg_resummon_blocked': 'total_cap'}}
    assert menus.battle_menu_step(battle_menu(('たまごをつかう', 'たいきゃく')), mem) == [menus.pad('b')]
    assert mem['indep_menu_action'] == 'pass'
    assert any(r['decision'] == 'egg_resummon_blocked' for r in mem['_records'])


def test_survival_menu_does_not_use_a_blocked_egg(monkeypatch):
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: mem.setdefault('_records', []).append({'decision': event, **kw}))
    mem = {'chapter': 1, 'egg_uses': {'どうし': 2},
           'battle': {'enemy': 'ミント', 'ally': 'どうし', 'start_enemy_hp': 60,
                      'start_ally_hp': 90, 'enemy_hp': 50, 'ally_hp': 30, 'step': None,
                      'cards_used': [], 'card_evidence_version': 1,
                      'egg_resummon_blocked': 'total_cap'}}
    assert menus.battle_menu_step(battle_menu(('たまごをつかう',)), mem) == [menus.pad('b')]
    assert 'egg_selected' not in mem['battle']
    assert any(r['decision'] == 'egg_resummon_blocked' for r in mem['_records'])


def test_new_egg_selection_clears_the_stall_return_latch(monkeypatch):
    monkeypatch.setattr(menus, '_summoner_return_risk', lambda *args: {})
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: None)
    mem = {'chapter': 3, 'tick': 1,
           'monster_stall': {'scope': ['なると', 'ラズベリー'], 'enemy_hp': 45,
                             'turns': {'skill1': 2, 'skill2': 2}, 'returned': 'bounded'},
           'monster_no_damage': {'skill1': 2},
           'monster_menu_choice': 'retreat',
           'monster_menu_choice_hp': (300, 45)}
    menus._note_egg_selected(mem)

    assert 'monster_stall' not in mem
    assert 'monster_no_damage' not in mem
    assert 'monster_menu_choice' not in mem
    menus.monster_menu_step(monster_screen(), mem)
    assert mem['monster_menu_choice'] != 'retreat'


def test_stall_return_resummon_bound_blocks_the_next_egg(monkeypatch):
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: mem.setdefault('_records', []).append({'decision': event, **kw}))
    mem = _boss_mem()
    mem['monster_stall'] = {'scope': ['なると', 'ラズベリー'], 'enemy_hp': 45,
                            'turns': {'skill1': 2, 'skill2': 2}, 'returned': 'bounded'}
    menus._note_egg_selected(mem)

    assert mem['battle']['monster_stall_resummons'] == menus.MONSTER_STALL_RESUMMON_LIMIT
    assert mem['battle']['egg_resummon_blocked'] == 'stall_return'
    assert menus.egg_battle_step(_egg_menu(cursor=176), mem) == [menus.pad('a')]
    assert mem['egg_action'] == 'attack'
    assert mem['battle']['egg_selected'] == 1      # 抑止後は増えない


def test_total_cap_allows_one_last_resort_resummon_for_a_dying_general(monkeypatch):
    # docich#6852 / g1639 ch11: グレイ used one egg, the bounded 40-choice
    # total cap returned it, and the cap then made him attack マリボー until he
    # died even though the white egg row was visible again.  The cap still
    # prevents routine summon cycling, but a dying general gets exactly one
    # measured last-resort resummon.
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: mem.setdefault('_records', []).append({'decision': event, **kw}))
    mem = _boss_mem(ally_hp=10, enemy_hp=66, uses=4)
    mem['battle'].update(egg_resummon_blocked='total_cap', egg_selected=1,
                         egg_summon_seen=True)

    screen = _egg_menu(cursor=176, ally_hp=10, enemy_hp=170)
    assert menus.egg_battle_step(screen, mem) == [menus.pad('down')]
    assert mem['egg_action'] == 'use_egg'
    assert mem['battle']['egg_resummon_last_resort_armed'] is True
    assert any(r['decision'] == 'battle_egg_resummon_last_resort' for r in mem['_records'])

    screen = _egg_menu(cursor=208, ally_hp=10, enemy_hp=170)
    assert menus.egg_battle_step(screen, mem) == [menus.pad('a')]
    assert mem['battle']['egg_selected'] == 2
    assert mem['battle']['egg_resummon_last_resort_used'] is True

    # The exception is one resummon, not a new unbounded summon loop.
    screen = _egg_menu(cursor=176, ally_hp=10, enemy_hp=170)
    assert menus.egg_battle_step(screen, mem) == [menus.pad('a')]
    assert mem['egg_action'] == 'attack'
    assert mem['battle']['egg_selected'] == 2


def test_survival_menu_uses_the_same_last_resort_resummon_once(monkeypatch):
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: mem.setdefault('_records', []).append({'decision': event, **kw}))
    mem = {'chapter': 1, 'egg_uses': {'どうし': 4},
           'battle': {'enemy': 'マリボー', 'ally': 'どうし', 'start_enemy_hp': 66,
                      'start_ally_hp': 73, 'enemy_hp': 66, 'ally_hp': 20, 'step': None,
                      'cards_used': [], 'card_evidence_version': 1,
                      'egg_resummon_blocked': 'total_cap', 'egg_selected': 1,
                      'egg_summon_seen': True}}

    assert menus.battle_menu_step(battle_menu(('たまごをつかう',)), mem) == [menus.pad('a')]
    assert mem['battle']['egg_selected'] == 2
    assert mem['battle']['egg_resummon_last_resort_used'] is True


def test_last_resort_resummon_requires_a_visible_white_egg_row(monkeypatch):
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: mem.setdefault('_records', []).append({'decision': event, **kw}))
    mem = _boss_mem(ally_hp=10, enemy_hp=66, uses=4,
                    enemy='マリボー', castle='タタール')
    mem['battle'].update(egg_resummon_blocked='total_cap', egg_selected=1,
                         egg_summon_seen=True)
    screen = _egg_menu(cursor=192, ally_hp=10, enemy_hp=170,
                       enemy_name='ダークエルフ')
    screen.text = 'こうげきもうこうげき'
    screen.lines = screen.lines[:2]
    screen.menu_rows = screen.menu_rows[:2]

    # The fallback is the measured fierce-attack row, never the absent egg row.
    assert menus.egg_battle_step(screen, mem) == [menus.pad('a')]
    assert mem['egg_action'] == 'attack'
    assert 'egg_resummon_last_resort_armed' not in mem['battle']


def test_dying_general_does_not_override_the_stall_return_bound(monkeypatch):
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: mem.setdefault('_records', []).append({'decision': event, **kw}))
    mem = _boss_mem(ally_hp=10, enemy_hp=66, uses=4)
    mem['battle'].update(egg_resummon_blocked='stall_return', egg_selected=1,
                         egg_summon_seen=True)

    screen = _egg_menu(cursor=176, ally_hp=10, enemy_hp=170)
    assert menus.egg_battle_step(screen, mem) == [menus.pad('a')]
    assert mem['egg_action'] == 'attack'
    assert 'egg_resummon_last_resort_armed' not in mem['battle']


def test_summon_only_fallback_blocks_resummon_and_is_cleared_after_battle(monkeypatch):
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: mem.setdefault('_records', []).append({'decision': event, **kw}))
    mem = {'chapter': 6, 'tick': 100, 'egg_uses': {'ヘーゼル': 3},
           'monster_menu_choices_menu': {
               'scope': ['バルーンフィンチ', 'ヒュドラ'],
               'count': menus.MONSTER_MENU_TOTAL_CHOICES + 1}}
    menus.monster_menu_step(total_cap_screen(), mem)
    assert mem['egg_resummon_blocked_menu']['reason'] == 'total_cap'

    assert menus.egg_battle_step(_egg_menu(cursor=176), mem) == [menus.pad('a')]
    assert mem['egg_action'] == 'attack'

    mem['monster_stall_resummons_menu'] = 1
    reset_battle_controls(mem)
    assert 'egg_resummon_blocked_menu' not in mem
    assert 'monster_stall_resummons_menu' not in mem
    assert 'monster_menu_choices_menu' not in mem
