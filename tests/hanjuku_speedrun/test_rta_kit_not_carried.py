"""A sortie interrupted before it left has no cards in the defence (g1841 06:06)."""
import pytest

from docich.hanjuku_speedrun import hanjuku_policy as p
from docich.hanjuku_speedrun.hanjuku_screen import Screen
from docich.hanjuku_speedrun.hanjuku_font import TextLine


def row(y, text):
    return TextLine(y, tuple((176 + 8 * i, ch) for i, ch in enumerate(text)))


def menu(hidden=True):
    return Screen([row(176, 'たまごをつかう'), row(184, 'きりふだ'), row(192, 'たいきゃく')],
                  None, 'たまごをつかう', kind='battle_menu', menu_cursor=176,
                  hidden_battle_commands=hidden)


def memory(**changes):
    battle = {'ally': 'ユイートル', 'enemy': 'キール', 'side': None, 'castle': None,
              'start_ally_hp': 57, 'ally_hp': 57, 'start_enemy_hp': 65, 'enemy_hp': 65,
              'cards_used': [], 'card_evidence_version': 1,
              'planned_cards': ['ゼンマイン', 'ハリケーン', 'ビッグウェイブ'],
              'card_flow': {'card': 'ビッグウェイブ', 'stage': 'menu'},
              'step': None, 'card_soldiers_current': True,
              'egg_plan': {'ally_profile': {'has_egg': False},
                           'cards': [{'name': 'ビッグウェイブ', 'usable': True}]}}
    battle.update(changes)
    return {'chapter': 9, 'battle': battle}


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def names(mem):
    return [r['decision'] for r in mem.get('_records', [])]


def test_the_only_live_row_is_opened():
    mem = memory()
    assert p.okunote_step(menu(), mem) != [p.pad('b')]
    assert 'battle_kit_not_carried' in names(mem)
    assert 'battle_okunote_risk_accepted' in names(mem)
    assert mem['battle']['planned_cards'] == [] and 'card_flow' not in mem['battle']


@pytest.mark.parametrize('change', [{'side': 'attack'}, {'cards_used': ['ハリケーン']}])
def test_an_attack_or_a_spent_card_keeps_the_kit(change):
    mem = memory(**change)
    p.okunote_step(menu(), mem)
    assert 'battle_kit_not_carried' not in names(mem)
