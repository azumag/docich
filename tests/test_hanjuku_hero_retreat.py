"""主人公だけが全章で退却でき、退却操作は有界であることの回帰テスト。"""
from pathlib import Path

from docich import hanjuku_policy as p
from docich.hanjuku_bot import decide
from docich.hanjuku_pixels import read_png
from docich.hanjuku_font import TextLine
from docich.hanjuku_screen import EggRow, Screen
from test_hanjuku_survival import (g514_hero_egg_memory, hero_egg_screen,
                                   memory, menu)


def hero_memory(hp=12):
    mem = memory(hp, 50)
    mem['egg_uses'] = {p.NAME: 0}
    mem['battle'].update(side='attack', planned_cards=[], cards_selected=[],
                         ally_soldiers=0, enemy_soldiers=0, card_soldiers_current=True,
                         survival={'exhausted': True, 'cards_uncertain': False})
    return mem


def nonhero_memory(hp=4):
    mem = hero_memory(hp)
    mem['battle']['ally'] = 'ココット'
    mem['egg_uses'] = {'ココット': 0}
    return mem


def command_rows(labels, cursor=176, *, hidden=False, unread=False):
    if unread:
        return Screen([], None, '', kind='battle_menu', menu_cursor=176,
                      egg_rows=[EggRow(p.NAME, 12, 'ally', 80), EggRow('ミント', 50, 'enemy', 80)])
    rows = [TextLine(176 + 16 * i, ((176, label),)) for i, label in enumerate(labels)]
    return Screen(rows, None, ''.join(labels), kind='battle_menu', menu_rows=rows,
                  menu_cursor=cursor, hidden_battle_commands=hidden,
                  egg_rows=[EggRow(p.NAME, 12, 'ally', 80), EggRow('ミント', 50, 'enemy', 80)])


def test_hero_selects_retreat_on_the_normal_command_menu():
    mem = hero_memory()
    cur = mem['battle']
    assert p._hero_retreat_open(mem, cur) == [p.pad('b')]
    assert p._hero_retreat_menu(menu(selected=2), mem, cur) == [p.pad('a')]
    assert cur['hero_retreat']['selected'] == 1
    assert any(r['decision'] == 'battle_hero_retreat_select' for r in mem['_records'])


def test_retreat_select_carries_ledger_provenance_and_menu_unavailability():
    mem = hero_memory()
    cur = mem['battle']
    mem['egg_uses'] = {p.NAME: 1}
    screen = menu(('きりふだ', 'たいきゃく'), selected=1)
    assert p.battle_menu_step(screen, mem) == [p.pad('a')]
    row = [r for r in mem['_records'] if r['decision'] == 'battle_hero_retreat_select'][-1]
    metric = row['observed_metric']
    assert metric['egg_uses'] == 1
    assert metric['egg_uses_source'] == 'ledger'
    assert metric['egg_menu_unavailable_seen'] is True
    assert metric['egg_white_seen'] is False
    assert metric['egg_selected'] == 0
    assert metric['egg_available_unused'] is False
    assert metric['egg_broken_known'] is False
    assert metric['egg_absent_known'] is False
    assert metric['command_open_pending'] is False
    assert metric['resource_menu_observed'] is True


def test_egg_battle_step_returns_to_normal_menu_and_hero_retreat_is_selected():
    mem = g514_hero_egg_memory()
    assert p.egg_battle_step(hero_egg_screen(), mem) == [p.pad('b')]
    assert mem['battle']['hero_retreat']['opens'] == 1
    assert p.battle_menu_step(menu(selected=2), mem) == [p.pad('a')]
    assert mem['battle']['hero_retreat']['selected'] == 1
    assert any(r['decision'] == 'battle_hero_retreat_select' for r in mem['_records'])


def test_nonhero_never_opens_or_selects_retreat_outside_chapter_nine():
    mem = nonhero_memory()
    cur = mem['battle']
    assert mem['chapter'] == 1
    assert p._hero_retreat_needed(cur)
    assert p._hero_retreat_open(mem, cur) is None
    assert 'hero_retreat' not in cur
    assert p._hero_retreat_menu(menu(selected=2), mem, cur) is None
    assert not (cur.get('hero_retreat') or {}).get('selected')
    banned = [r for r in mem['_records'] if r['decision'] == 'battle_retreat_banned']
    assert len(banned) == 1
    p._hero_retreat_menu(menu(selected=2), mem, cur)
    assert len([r for r in mem['_records'] if r['decision'] == 'battle_retreat_banned']) == 1


def test_retreat_row_hidden_in_five_item_menu_is_scrolled_then_selected():
    mem = hero_memory()
    cur = mem['battle']
    upper = command_rows(('こうげき', 'もうこうげき'), cursor=176)
    assert p._hero_retreat_menu(upper, mem, cur) == [p.pad('down')]
    bottom = command_rows(('たまごをつかう', 'きりふだ', 'たいきゃく'), cursor=208)
    assert p._hero_retreat_menu(bottom, mem, cur) == [p.pad('a')]
    assert cur['hero_retreat']['selected'] == 1


def test_hidden_retreat_scroll_is_bounded_and_falls_back():
    mem = hero_memory()
    cur = mem['battle']
    upper = command_rows(('こうげき', 'もうこうげき'), cursor=176)
    for _ in range(p.HERO_RETREAT_SCROLL_LIMIT):
        assert p._hero_retreat_menu(upper, mem, cur) == [p.pad('down')]
    assert p._hero_retreat_menu(upper, mem, cur) is None
    assert cur['hero_retreat']['unavailable'] is True
    assert not cur['hero_retreat'].get('selected')
    # 以後は再試行せず、battle_menu_step が通常の生存/攻撃判断へ進める。
    assert p._hero_retreat_menu(upper, mem, cur) is None


def test_grey_or_unreadable_retreat_row_is_bounded_unavailable():
    for unread in (False, True):
        mem = hero_memory()
        cur = mem['battle']
        screen = command_rows((), hidden=True, unread=unread)
        assert p._hero_retreat_menu(screen, mem, cur) is None
        assert cur['hero_retreat']['unavailable'] is True
        assert not cur['hero_retreat'].get('selected')
        assert any(r['decision'] == 'battle_hero_retreat_unavailable' for r in mem['_records'])


def test_defense_and_event_duel_never_select_retreat_but_defense_egg_rescue_stays():
    mem = hero_memory()
    cur = mem['battle']
    cur['side'] = 'defense'
    cur.pop('survival', None)       # 防衛卵救済は生存メニュー未消費の状態で開く
    mem['egg_uses'] = {p.NAME: 4}
    assert p._hero_retreat_open(mem, cur) == [p.pad('b')]
    assert any(r['decision'] == 'battle_defense_egg_rescue' for r in mem['_records'])
    assert p._hero_retreat_menu(menu(selected=2), mem, cur) is None
    assert not (cur.get('hero_retreat') or {}).get('selected')

    mem = hero_memory()
    cur = mem['battle']
    cur['event_duel'] = True
    assert p._hero_retreat_open(mem, cur) is None
    assert p._hero_retreat_menu(menu(selected=2), mem, cur) is None
    assert not (cur.get('hero_retreat') or {}).get('selected')


def test_ch12_five_item_scroll_does_not_preempt_hero_retreat():
    mem = hero_memory()
    mem['chapter'] = 12
    cur = mem['battle']
    bottom = command_rows(('きりふだ', 'たいきゃく'), cursor=192)
    assert p.battle_menu_step(bottom, mem) == [p.pad('a')]
    assert cur['hero_retreat']['selected'] == 1
    assert not cur.get('human_command_scroll')


def test_identical_frame_does_not_buffer_hidden_scroll_presses():
    mem = hero_memory()
    cur = mem['battle']
    upper = command_rows(('こうげき', 'もうこうげき'), cursor=176)
    upper.frame_sha256 = 'same-frame'
    assert p._hero_retreat_menu(upper, mem, cur) == [p.pad('down')]
    assert p._hero_retreat_menu(upper, mem, cur) == []
    assert p._hero_retreat_menu(upper, mem, cur) is None
    assert cur['hero_retreat']['unavailable'] is True
    assert cur['hero_retreat']['scrolls'] == 1


def test_real_ch12_bottom_page_selects_retreat_before_the_attack_scroll():
    frame = read_png(Path('tests/fixtures/hanjuku/g1190-battle-menu-scrolled-bottom.png')).resized()
    mem = hero_memory()
    mem.update(chapter=12, tick=1)
    mem['battle'].update(enemy='カシス', enemy_hp=889, start_enemy_hp=1200,
                         castle='ファンゴル', step='x')
    actions, updated = decide(frame, {'policy': mem}, run_identity={
        'game': 'hanjuku-hero', 'runtime_id': 'hero-retreat-test',
        'generation': 1, 'lease_id': 'test'})
    assert actions == [p.pad('a')]
    assert updated['policy']['battle']['hero_retreat']['selected'] == 1
    assert not updated['policy']['battle'].get('human_command_scroll')
    assert any(r['decision'] == 'battle_hero_retreat_select' for r in updated['_records'])


def test_all_measured_hero_aliases_are_retreat_permitted():
    from docich.hanjuku.judgment.battle import _is_hero_general
    from docich.hanjuku.judgment.retreat import retreat_profile
    for ally in (p.NAME, 'しゅじんこう', 'しじんこう'):
        assert _is_hero_general(ally)
        assert retreat_profile({'ally': ally})['class'] == 'hero'
        mem = hero_memory()
        mem['battle']['ally'] = ally
        assert p._hero_retreat_menu(menu(selected=2), mem, mem['battle']) == [p.pad('a')]
