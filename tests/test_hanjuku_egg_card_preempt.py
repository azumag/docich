from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import hanjuku_policy as p
from docich.hanjuku_screen import Battle, Screen
from docich.hanjuku_font import TextLine


def memory():
    ally = 'エシャロット'
    cur = {'enemy': 'シュゼット', 'ally': ally,
           'start_enemy_hp': 90, 'start_ally_hp': 10,
           'enemy_hp': 90, 'ally_hp': 10, 'side': 'attack',
           'step': None, 'cards_used': [],
           'planned_cards': ['ノリウツール', 'クースカン'],
           'card_evidence_version': 1}
    return {'chapter': 7, 'battle': cur,
            'egg_uses': {ally: 4}, 'egg_recheck': [ally]}


def battle(mem):
    cur = mem['battle']
    return Screen([], None, '', kind='battle', battle=Battle(
        cur['enemy'], cur['enemy_hp'], cur['ally'], cur['ally_hp']))


def menu(labels=('たまごをつかう', 'きりふだ', 'たいきゃく'), selected=0):
    lines = [TextLine(175 + 16*i, tuple((160+8*j, ch) for j, ch in enumerate(label)))
             for i, label in enumerate(labels)]
    hand = (138, 169+16*selected, 156, 181+16*selected)
    return Screen(lines, hand, ''.join(labels), kind='battle_menu')


def test_white_egg_preempts_active_opening_card_flow_for_dying_holder():
    mem = memory()
    assert p.battle_step(battle(mem), mem) == [p.pad('b')]
    cur = mem['battle']
    assert cur['card_flow']['card'] in cur['planned_cards']

    assert p.battle_menu_step(menu(), mem) == [p.pad('a')]
    assert cur.get('card_flow') is None
    assert cur['survival']['egg_attempted'] is True
    assert cur.get('cards_selected', []) == []
    select = next(r for r in mem['_records'] if r['decision'] == 'battle_survival_select')
    assert select['observed_metric']['label'] == 'たまごをつかう'

