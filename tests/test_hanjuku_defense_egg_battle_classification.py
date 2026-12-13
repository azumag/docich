"""A defence summon battle's command box must route to the egg battle owner.

g1190 2026-11-18 04:55-07:25: the box もうこうげき / たまごをつかう / grey
きりふだ sat over the live monster panel. The pixel read set mixed_item_box,
which classify_text returned as battle_menu *before* the egg rules below could
run, so a generic A pressed the grey row for 2.5 h (#4528).
"""
from docich.hanjuku.os_layer.font import TextLine
from docich.hanjuku.os_layer.screen import EggRow, Screen, classify_text


def box(*, mixed=True, egg=True):
    rows = ((176, 'もうこうげき'), (192, 'たまごをつかう'))
    screen = Screen([], None, ''.join(label for _, label in rows))
    screen.menu_rows = [
        TextLine(y, tuple((176 + 8 * i, ch) for i, ch in enumerate(label)))
        for y, label in rows]
    screen.menu_cursor = 208
    screen.mixed_item_box = mixed
    screen.egg_rows = ([EggRow('ブラウニー', 5, 'ally', 180),
                        EggRow('テュポーン', 8, 'enemy', 200)] if egg else [])
    return screen



def crying_command_box(ally='アクアビット', ally_hp=69, monster='とうめいにんげん', monster_hp=44):
    rows = [
        TextLine(192, tuple((176 + 8 * i, ch) for i, ch in enumerate('こうげき'))),
        TextLine(208, tuple((176 + 8 * i, ch) for i, ch in enumerate('たいきゃく'))),
    ]
    screen = Screen(rows, None, 'こうげきたいきゃく')
    screen.menu_rows = rows
    screen.menu_cursor = 192
    screen.egg_rows = [EggRow(ally, ally_hp, 'ally', 176),
                       EggRow(monster, monster_hp, 'enemy', 200)]
    screen.kind = classify_text(screen)
    assert screen.kind == 'battle_menu'
    return screen


def test_defence_summon_box_reads_as_egg_battle_menu():
    assert classify_text(box()) == 'egg_battle_menu'


def test_kit_read_box_without_a_monster_stays_battle_menu():
    # #4456: the same foreground rows over no monster panel are the read-only
    # defence kit flow, which battle_menu_step owns. Do not steal that box.
    assert classify_text(box(egg=False)) == 'battle_menu'


def test_a_box_without_the_pixel_flag_keeps_the_existing_egg_rule():
    assert classify_text(box(mixed=False)) == 'egg_battle_menu'


def test_defence_summon_egg_moves_up_from_disabled_card():
    from docich.hanjuku.flows.battle_menus import egg_battle_step

    screen = box()
    screen.kind = classify_text(screen)
    mem = {'egg_battle': True, 'egg_action': 'use_egg', 'egg_menu_stage': 2}
    assert [a['buttons'] for a in egg_battle_step(screen, mem)] == [['up']]
    screen.menu_cursor = 192
    assert [a['buttons'] for a in egg_battle_step(screen, mem)] == [['a']]


def test_defence_summon_egg_holds_when_cursor_unread():
    from docich.hanjuku.flows.battle_menus import egg_battle_step

    screen = box()
    screen.kind = classify_text(screen)
    screen.menu_cursor = None
    mem = {'egg_battle': True, 'egg_action': 'use_egg', 'egg_menu_stage': 2}
    assert egg_battle_step(screen, mem) == []


def test_crying_summon_box_stays_battle_menu_and_attacks_in_active_battle():
    from docich.hanjuku.flows.battle_menus import battle_menu_step
    from docich.hanjuku.os_layer.commands import pad

    screen = crying_command_box(ally='ペコリーノ', ally_hp=88,
                                monster='キャンドロー', monster_hp=231)
    mem = {
        'indep_menu': True,
        'indep_menu_action': 'pass',
        'battle': {'ally': 'ペコリーノ', 'enemy': 'ヘーゼル',
                   'ally_hp': 88, 'enemy_hp': 14},
        '_records': [],
    }
    assert battle_menu_step(screen, mem) == [pad('a')]
    assert mem['_records'][-1]['decision'] == 'battle_menu_plain_command'
    screen.menu_cursor = 208
    assert battle_menu_step(screen, mem) == [pad('up')]


def test_crying_summon_box_attacks_instead_of_closing_a_spent_survival_menu():
    from docich.hanjuku.flows.battle_menus import battle_menu_step
    from docich.hanjuku.os_layer.commands import pad

    screen = crying_command_box()
    mem = {
        'battle': {'ally': 'アクアビット', 'enemy': 'オレガノ',
                   'ally_hp': 69, 'enemy_hp': 44,
                   'egg_summon_seen': True, 'ally_egg_summoned': True,
                   'card_summon_observed': True,
                   'survival': {'egg_priority': True, 'egg_attempted': True,
                                'egg_attempts': 1, 'menu_ticks': 0}},
        '_records': [],
    }

    assert battle_menu_step(screen, mem) == [pad('a')]
    assert mem['_records'][-1]['decision'] == 'battle_menu_plain_command'
    assert not any(row['decision'] in {'battle_survival_unavailable', 'battle_menu_rescue_exhausted'}
                   for row in mem['_records'])


def test_plain_general_rows_alone_do_not_bypass_the_survival_close():
    from docich.hanjuku.flows.battle_menus import battle_menu_step
    from docich.hanjuku.os_layer.commands import pad

    screen = crying_command_box(monster='オレガノ')
    mem = {
        'battle': {'ally': 'アクアビット', 'enemy': 'オレガノ',
                   'ally_hp': 69, 'enemy_hp': 44,
                   'survival': {'egg_attempted': True, 'egg_attempts': 1,
                                'menu_ticks': 0, 'cards_checked': 0,
                                'cards_attempted': []}},
        '_records': [],
    }

    assert battle_menu_step(screen, mem) == [pad('b')]
    assert mem['_records'][-1]['decision'] == 'battle_survival_unavailable'


def test_crying_summon_box_still_allows_a_selected_egg_fade_before_plain_attack():
    from docich.hanjuku.flows.battle_menus import battle_menu_step
    from docich.hanjuku.os_layer.commands import pad

    screen = crying_command_box()
    mem = {
        'battle': {'ally': 'アクアビット', 'enemy': 'オレガノ',
                   'ally_hp': 69, 'enemy_hp': 44,
                   'egg_summon_seen': True, 'egg_battle': True,
                   'survival': {'egg_priority': True, 'egg_pending': True,
                                'egg_wait': 0, 'egg_attempted': True,
                                'egg_attempts': 1, 'menu_ticks': 0,
                                'cards_checked': 0, 'cards_attempted': []}},
        '_records': [],
    }

    assert battle_menu_step(screen, mem) == []
    assert battle_menu_step(screen, mem) == []
    assert battle_menu_step(screen, mem) == []
    assert battle_menu_step(screen, mem) == [pad('a')]
    assert mem['_records'][-1]['decision'] == 'battle_menu_plain_command'


def test_crying_summon_box_lets_a_wounded_hero_retreat_before_plain_attack():
    from docich.hanjuku.flows.battle_menus import battle_menu_step
    from docich.hanjuku.os_layer.commands import pad

    screen = crying_command_box(ally='どうし', ally_hp=10)
    mem = {
        'battle': {'ally': 'どうし', 'enemy': 'オレガノ',
                   'ally_hp': 10, 'enemy_hp': 65,
                   'start_ally_hp': 73, 'start_enemy_hp': 65,
                   'side': 'attack', 'planned_cards': [],
                   'egg_summon_seen': True, 'egg_battle': True,
                   'cards_selected': ['フットバース'], 'cards_used': [],
                   'card_evidence_version': 1,
                   'survival': {'menu_ticks': 0, 'cards_checked': 0,
                                'cards_attempted': [], 'egg_attempted': True,
                                'egg_attempts': 1}},
        '_records': [],
    }

    assert battle_menu_step(screen, mem) == [pad('down')]
    screen.menu_cursor = 208
    assert battle_menu_step(screen, mem) == [pad('a')]
    assert mem['_records'][-1]['decision'] == 'battle_hero_retreat_select'


def test_crying_summon_box_releases_a_stale_okunote_preempt_to_plain_attack():
    from docich.hanjuku.flows.battle_menus import battle_menu_step
    from docich.hanjuku.os_layer.commands import pad

    screen = crying_command_box()
    mem = {
        'battle': {'ally': 'アクアビット', 'enemy': 'オレガノ',
                   'ally_hp': 69, 'enemy_hp': 44,
                   'egg_summon_seen': True, 'egg_battle': True,
                   'okunote_egg_preempt': {'stage': 'opening'},
                   'survival': {'egg_attempted': True, 'egg_attempts': 1,
                                'menu_ticks': 0, 'cards_checked': 0,
                                'cards_attempted': []}},
        '_records': [],
    }

    assert battle_menu_step(screen, mem) == [pad('a')]
    assert mem['_records'][-1]['decision'] == 'battle_menu_plain_command'


def test_crying_summon_box_releases_an_interrupted_survival_card_flow():
    from docich.hanjuku.flows.battle_menus import battle_menu_step
    from docich.hanjuku.os_layer.commands import pad

    screen = crying_command_box()
    mem = {
        'battle': {'ally': 'アクアビット', 'enemy': 'オレガノ',
                   'ally_hp': 69, 'enemy_hp': 44,
                   'egg_summon_seen': True, 'egg_battle': True,
                   'card_flow': {'card': 'フットバース', 'stage': 'down', 'survival': True},
                   'card_evidence_version': 1,
                   'survival': {'egg_attempted': True, 'egg_attempts': 1,
                                'menu_ticks': 0, 'cards_checked': 0,
                                'cards_attempted': []}},
        '_records': [],
    }

    assert battle_menu_step(screen, mem) == [pad('a')]
    assert mem['_records'][-1]['decision'] == 'battle_menu_plain_command'


def test_crying_summon_box_attacks_even_when_wounded():
    from docich.hanjuku.flows.battle_menus import egg_battle_step
    from docich.hanjuku.os_layer.commands import pad

    screen = crying_command_box(ally='ペコリーノ', ally_hp=30,
                                monster='キャンドロー', monster_hp=231)
    screen.kind = 'egg_battle_menu'
    mem = {
        'egg_battle': True,
        'egg_action': 'attack',
        'battle': {'ally': 'ペコリーノ', 'enemy': 'キャンドロー',
                   'ally_hp': 30, 'enemy_hp': 231, 'side': 'attack',
                   'planned_cards': [], 'egg_retreat_attempts': 3},
        '_records': [],
    }
    assert egg_battle_step(screen, mem) == [pad('a')]
    assert mem['battle']['egg_attack_label'] == 'こうげき'


def test_dimmed_knight_cursor_is_detected():
    from docich.hanjuku_pixels import Frame
    from docich.hanjuku.os_layer.screen import _menu_cursor

    w, h = 256, 224
    buf = bytearray([16, 72, 56] * (w * h))
    colors = ((160, 132, 88), (160, 80, 64), (176, 104, 112))
    for i in range(12):
        px = 156 + (i % 6)
        py = 190 + (i // 6)
        off = (py * w + px) * 3
        buf[off:off + 3] = bytes(colors[i % len(colors)])
    rows = [
        TextLine(192, tuple((176 + 8 * i, ch) for i, ch in enumerate('こうげき'))),
        TextLine(208, tuple((176 + 8 * i, ch) for i, ch in enumerate('たいきゃく'))),
    ]
    assert _menu_cursor(Frame(w, h, bytes(buf)), rows) == 192
