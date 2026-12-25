"""The command box is a new one once our own egg monster is gone (g1841 2026-12-25 23:46)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle_menus as B
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Screen
from docich.hanjuku_speedrun.hanjuku_screen import EggRow


@pytest.mark.parametrize('chart, waited', [('1', False), ('0', True)])
def test_the_downs_spent_before_the_egg_do_not_count(monkeypatch, chart, waited):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', chart)
    mem = {'chapter': 12, 'tick': 100, '_records': [], 'battle': {
        'ally': 'アルファルファ', 'enemy': 'クーモン', 'castle': 'ボス', 'side': 'attack', 'step': 'x',
        'planned_cards': ['ファバード', 'ファバード'], 'summon_card_scroll': 3,
        'ally_egg_summoned': True, 'ally_egg_lost': False}}
    screen = Screen([], None, 'こうげきもうこうげき', kind='egg_battle_menu')
    screen.egg_rows = [EggRow('アルファルファ', 19, 'ally', 191), EggRow('ボイルド', 550, 'enemy', 207)]
    B.egg_battle_step(screen, mem)
    decisions = [r['decision'] for r in mem['_records']]
    assert 'battle_ally_egg_ended' in decisions
    assert ('battle_summon_card_exhausted' in decisions) is waited
