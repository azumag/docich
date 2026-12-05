"""Speedrun-only regression for docich#6212."""
from docich.hanjuku_speedrun import hanjuku_policy as p
from docich.hanjuku_speedrun.hanjuku_font import TextLine
from docich.hanjuku_speedrun.hanjuku_screen import Screen


def menu(labels=('たまごをつかう', 'きりふだ', 'たいきゃく'), selected=0, kind='battle_menu'):
    lines = [TextLine(175 + 16*i, tuple((160+8*j, ch) for j, ch in enumerate(label)))
             for i, label in enumerate(labels)]
    hand = None if selected is None else (138, 169+16*selected, 156, 181+16*selected)
    return Screen(lines, hand, ''.join(labels), kind=kind)


def test_missing_card_returns_to_the_open_menu_for_the_egg():
    cur = {'ally': 'ソーピニヨン', 'enemy': 'ブレッツェル',
           'ally_hp': 30, 'enemy_hp': 65, 'start_ally_hp': 30, 'start_enemy_hp': 65,
           'side': 'attack', 'step': 'I:c9:カラ>イソ:0', 'planned_cards': ['クースカン'],
           'cards_used': [], 'cards_selected': [], 'cards_unclassified': [],
           'card_evidence_version': 1,
           'card_flow': {'card': 'クースカン', 'stage': 'list', 'list_observations': 1}}
    mem = {'chapter': 9, '_records': [], 'battle': cur,
           'egg_uses': {'ソーピニヨン': 3}}
    empty = Screen([], None, 'なにももってない', kind='text', frame_sha256='1' * 64)

    assert p.card_list_step(empty, mem) == [p.pad('b')]
    assert cur['card_flow'] is None
    assert cur['survival']['cards_exhausted'] is True
    assert cur['survival']['listed_cards'] == []
    assert any(rec.get('decision') == 'battle_card_missing_egg_rescue'
               for rec in mem['_records'])

    assert p.battle_menu_step(menu(selected=0), mem) == [p.pad('a')]
    assert cur['survival']['egg_attempted'] is True
    assert cur['survival']['egg_attempts'] == 1
