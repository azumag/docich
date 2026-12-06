from copy import deepcopy

import pytest

from docich import hanjuku_policy as p
from docich.hanjuku_font import TextLine
from docich.hanjuku_screen import Screen
from test_hanjuku_general_egg_recheck import IDENTITY


def winning_memory(*, ally='ゼウス', enemy='ミント', ally_hp=80, enemy_hp=10,
                   side='defense', castle=None):
    cur = {
        'ally': ally, 'enemy': enemy, 'ally_hp': ally_hp, 'enemy_hp': enemy_hp,
        'start_ally_hp': ally_hp, 'start_enemy_hp': enemy_hp,
        'ally_soldiers': 6, 'enemy_soldiers': 0, 'card_soldiers_current': True,
        'card_evidence_version': 1, 'cards_used': [], 'cards_selected': [],
        'cards_unclassified': [], 'planned_cards': [], 'side': side,
        'castle': castle or p.chart.home_castle(4), 'step': None,
        'melee_opening_scope': [deepcopy(IDENTITY), ally, enemy, ally_hp, enemy_hp],
        'melee_opening_army': [6, 0],
    }
    return {'chapter': 4, 'tick': 1, '_run_identity': deepcopy(IDENTITY),
            'egg_zero_owners': [ally], 'battle': cur}


def parent_menu():
    lines = [TextLine(208, tuple((176 + 8 * j, ch) for j, ch in enumerate('おくのて')))]
    return Screen(lines, None, 'おくのて', kind='battle_menu', menu_cursor=208)


def decisions(mem):
    return [r['decision'] for r in mem.get('_records', [])]


@pytest.mark.parametrize(('ally', 'ally_hp'), [('ゼウス', 80), ('ジン', 95)])
def test_eggless_melee_winning_general_returns_to_melee_instead_of_okunote(ally, ally_hp):
    mem = winning_memory(ally=ally, ally_hp=ally_hp)
    cur = mem['battle']
    assert p._own_egg_empty(mem, cur)
    assert p._hold_melee_egg(mem, cur, set()) is False
    assert p._melee_winning_for_okunote(mem, cur) is not None
    assert p.okunote_step(parent_menu(), mem) == [p.pad('b')]
    assert ('battle_okunote_healthy_risk_conserved' if ally_hp > 88
            else 'battle_okunote_risk_conserved') in decisions(mem)


def test_healthy_attacker_does_not_open_okunote_without_melee_evidence():
    mem = {
        'chapter': 4,
        'battle': {
            'ally': 'ジン', 'enemy': 'ミント', 'ally_hp': 95, 'enemy_hp': 30,
            'start_ally_hp': 95, 'start_enemy_hp': 30,
            'cards_used': [], 'cards_selected': [], 'cards_unclassified': [],
            'planned_cards': [], 'card_evidence_version': 1,
            'side': 'attack', 'castle': 'けっかい',
        },
    }
    assert p.okunote_step(parent_menu(), mem) == [p.pad('b')]
    assert 'battle_okunote_healthy_risk_conserved' in decisions(mem)


def egg_window_memory(*, enemy_hp=20, redraws=0, melee_holds=0):
    mem = winning_memory(ally='ジン', enemy='ココット', ally_hp=95, enemy_hp=enemy_hp)
    mem['battle'].update(okunote_only_observed=True, okunote_draws=redraws,
                         melee_holds=melee_holds)
    return mem


@pytest.mark.parametrize(('redraws', 'melee_holds'), [(0, 0), (1, 0), (0, p.MELEE_HOLD_LIMIT)])
def test_melee_winning_suppresses_contact_redraw_and_guard_egg_windows(redraws, melee_holds):
    mem = egg_window_memory(redraws=redraws, melee_holds=melee_holds)
    result = p._defender_egg_window(mem, mem['battle'], menu_open=True)
    assert not result['due']
    assert result['reason'] is None
    assert result['melee_winning_rule'] == 'healthy_melee_margin'


def test_wall_hp_window_still_fires_even_when_melee_is_winning():
    mem = egg_window_memory(enemy_hp=10)
    result = p._defender_egg_window(mem, mem['battle'], menu_open=True)
    assert result['due'] and result['reason'] == 'wall_hp_window'
