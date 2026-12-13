"""Regressions for choosing たまごをつかう instead of こうげき in boss battles."""
from docich import hanjuku_chart as chart, hanjuku_experience as experience
from docich.hanjuku.flows import battle_menus as B
from docich.hanjuku.judgment import battle as rules
from docich.hanjuku.os_layer.screen import EggRow, Screen
from docich.hanjuku_font import TextLine


def _egg_menu(cursor=176, *, enemy_name='ハードロボ', enemy_hp=500,
              ally_name='ヘーゼル', ally_hp=50):
    rows = [
        TextLine(176, ((176, 'こうげき'),)),
        TextLine(192, ((176, 'もうこうげき'),)),
        TextLine(208, ((176, 'たまごをつかう'),)),
    ]
    screen = Screen(rows, None, 'こうげきもうこうげきたまごをつかう',
                    kind='egg_battle_menu', menu_rows=rows, menu_cursor=cursor)
    screen.egg_rows = [
        EggRow(ally_name, ally_hp, 'ally', 16),
        EggRow(enemy_name, enemy_hp, 'enemy', 80),
    ]
    return screen


def _boss_mem(*, chapter=6, enemy='ハードロボ', ally='ヘーゼル', ally_hp=50,
              enemy_hp=20, uses=3, castle=None):
    boss_castle = castle if castle is not None else chart.boss_castle(chapter)
    return {
        'chapter': chapter,
        'tick': 100,
        '_records': [],
        'egg_uses': {ally: uses},
        'attack': {'general': ally, 'castle': boss_castle, 'side': 'attack', 'step': 'A:boss:M1'},
        'battle': {
            'ally': ally,
            'enemy': enemy,
            'ally_hp': ally_hp,
            'enemy_hp': enemy_hp,
            'start_ally_hp': ally_hp,
            'start_enemy_hp': enemy_hp,
            'castle': boss_castle,
            'side': 'attack',
            'step': 'A:boss:M1',
            'planned_cards': [],
            'cards_used': [],
            'card_evidence_version': 1,
        },
    }


def test_boss_egg_battle_never_confirms_attack_when_cursor_stays_on_attack():
    """Even if down presses were dropped or egg_menu_stage is stale, never press A on こうげき."""
    mem = _boss_mem()
    mem['egg_menu_stage'] = 2  # stale stage from a previous turn
    screen = _egg_menu(cursor=176)
    # Cursor is still on こうげき (y=176): must step down, never press A.
    assert B.egg_battle_step(screen, mem) == [B.pad('down')]
    assert mem['egg_action'] == 'use_egg'
    # Still on こうげき after a dropped input: still down, never A.
    assert B.egg_battle_step(_egg_menu(cursor=176), mem) == [B.pad('down')]
    # On もうこうげき (y=192): step down again.
    assert B.egg_battle_step(_egg_menu(cursor=192), mem) == [B.pad('down')]
    # On たまごをつかう (y=208): now confirm with A.
    assert B.egg_battle_step(_egg_menu(cursor=208), mem) == [B.pad('a')]
    assert 'egg_menu_stage' not in mem


def test_boss_egg_battle_ignores_learned_attack_preference():
    """Learned 'attack' experience must not override たまごをつかう in a boss battle."""
    mem = _boss_mem(chapter=2, enemy='にせヒーロー', ally='アルテミス', ally_hp=49, enemy_hp=10)
    key = experience.situation_key('egg_summon', mem)
    mem['_experience'] = {key: {'attack': {'win': 9, 'loss': 0}}}
    # Boss general not in MONSTER_SKILLS: summon_threat is False, yet boss_fight must force use_egg.
    screen = _egg_menu(cursor=176, enemy_name='にせヒーロー', enemy_hp=10,
                       ally_name='アルテミス', ally_hp=49)
    assert B.egg_battle_step(screen, mem) == [B.pad('down')]
    assert mem['egg_action'] == 'use_egg'


def test_boss_egg_battle_escalates_stale_attack_latch_to_use_egg():
    """A pre-existing egg_action='attack' latch escalates to use_egg in a boss fight."""
    mem = _boss_mem(chapter=6, enemy='ハードロボ', ally='ヘーゼル', ally_hp=50, enemy_hp=20)
    mem.update(egg_battle=True, egg_action='attack', egg_needed=True)
    mem['battle']['independent'] = {'kind': 'egg_summon', 'action': 'attack'}
    screen = _egg_menu(cursor=176, enemy_name='ハードロボ', enemy_hp=20,
                       ally_name='ヘーゼル', ally_hp=50)
    assert B.egg_battle_step(screen, mem) == [B.pad('down')]
    assert mem['egg_action'] == 'use_egg'
    assert mem['battle']['independent']['action'] == 'use_egg'


def test_own_egg_needed_recognizes_boss_forms_and_boss_castle():
    mem = _boss_mem(chapter=6, enemy='ハードロボ', ally='アルテミス', ally_hp=49, enemy_hp=5)
    needed, evidence = rules._own_egg_needed(mem, mem['battle'], (49, 49))
    assert needed is True
    assert evidence['strong_rule'] == 'boss'


def test_dying_with_egg_recognizes_boss_castle_and_boss_form():
    mem = {'chapter': 6}
    battle = {'ally_hp': 7, 'enemy_hp': 82, 'enemy': 'ハードロボ',
              'castle': chart.boss_castle(6), 'egg_white_seen': True}
    assert rules._dying_with_egg(mem, battle) is True
