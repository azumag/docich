"""A card that takes the boss's last HP goes before the egg (owner 2026-12-25)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle_menus as menus
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Screen, TextLine


def fight(monkeypatch, hp, cards, shown=None, flag='1', **battle):
    """g1841 04:13 チコリ vs ノブナーガ; ``shown`` puts an HP on this very panel."""
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', flag)
    cur = {'ally': 'チコリ', 'castle': 'ボス', 'side': 'attack', 'entry_evidence': 'measured_boss_entry',
           'ally_hp': 18, 'start_ally_hp': 18, 'planned_cards': list(cards), 'step': 's', **battle}
    mem = {'chapter': 8, 'tick': 5, '_records': [], 'battle': cur, 'egg_uses': {'チコリ': 4},
           'egg_action': 'use_egg',
           'plan': {'attack': {'castle': 'ボス', 'general': 'チコリ', 'side': 'attack', 'step': 's'}},
           'boss_hp_seen': {'castle': 'ボス', 'monster': 'ノブナーガ', 'hp': hp, 'general': 'ポワソン', 'tick': 1}}
    rows = [TextLine(176, ((176, 'こうげき'),)), TextLine(192, ((176, 'もうこうげき'),)),
            TextLine(208, ((176, 'たまごをつかう'),))]
    screen = Screen(rows, None, 'こうげきもうこうげきたまごをつかう', kind='egg_battle_menu',
                    menu_rows=rows, menu_cursor=208)
    row = type('Row', (), {})
    ally, enemy = row(), row()
    ally.name, ally.hp, ally.side = 'チコリ', 18, 'ally'
    enemy.name, enemy.hp, enemy.side = 'ノブナーガ', shown or hp, 'enemy'
    screen.egg_rows = [ally, enemy]
    return menus.egg_battle_step(screen, mem), mem


def opened_egg(mem):
    return bool(mem['battle'].get('egg_selected'))


def test_a_hundred_damage_card_goes_before_the_egg(monkeypatch):
    actions, mem = fight(monkeypatch, 96, ['ハリケーン'])
    assert not opened_egg(mem) and [a['buttons'] for a in actions] == [['down']]
    note = next(r for r in mem['_records'] if r['decision'] == 'battle_boss_card_before_egg')
    assert '削り切れる' in note['reason']


@pytest.mark.parametrize('hp,cards,flag', [(101, ['ハリケーン'], '1'), (96, ['クースカン'], '1'),
                                           (96, ['ハリケーン'], '0')])
def test_otherwise_the_egg_stays_first(monkeypatch, hp, cards, flag):
    assert opened_egg(fight(monkeypatch, hp, cards, flag=flag)[1])


def test_the_hp_on_the_panel_beats_the_older_reading(monkeypatch):
    assert not opened_egg(fight(monkeypatch, 457, ['ハリケーン'], shown=96)[1])


def test_the_card_that_finishes_is_the_one_opened(monkeypatch):
    _, mem = fight(monkeypatch, 96, ['クースカン', 'ビッグウェイブ'])
    scroll = next(r for r in mem['_records'] if r['decision'] == 'battle_summon_card_scroll')
    assert scroll['observed_metric']['cards_left'][0] == 'ビッグウェイブ'
