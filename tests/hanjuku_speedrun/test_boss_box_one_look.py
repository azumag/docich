"""One look at a boss's command box sends the moves and the A (owner 2026-12-26, v2374)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.orchestrator import decide
from docich.hanjuku_speedrun.hanjuku_pixels import read_png
from .test_hanjuku_season_king_panel import FIXTURES


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _policy(ally, **extra):
    battle = {'enemy': 'ウイナッツォ', 'ally': ally, 'start_enemy_hp': 527, 'start_ally_hp': 45, 'enemy_hp': 125,
              'ally_hp': 45, 'cards_used': [], 'cards_selected': [], 'cards_missing': [], 'cards_unclassified': [],
              'card_consumption_complete': True, 'card_evidence_version': 1, 'panel': 'season_king_stack',
              'away': 0, 'precombat': False, 'side': 'attack', 'castle': '四季王城(南東)', 'summon_scene': True,
              'entry_evidence': 'measured_boss_entry', 'plan': None, 'planned_cards': ['グリンボー', 'グリンボー'],
              **extra}
    return {'chapter': 4, 'tick': 100, 'battle': battle}


def _presses(name, policy):
    actions, state = decide(read_png(FIXTURES / f'g1874-king-box-{name}.png'), {'policy': policy})
    return [a['buttons'][0] for a in actions if a.get('type') == 'pad' and a.get('hold_ms', 0) < 500], state['policy']


def test_a_card_is_opened_from_the_top_row_in_one_look():
    presses, mem = _presses('grey-egg', _policy('ラズベリー'))
    assert presses == ['down', 'down', 'down', 'a']
    assert mem['battle']['card_flow']['stage'] == 'list'


@pytest.mark.parametrize('extra, tick', [({'opening_box_fresh': True}, None), ({}, 100)])
def test_a_box_that_may_drop_a_press_shows_its_row_before_the_a(extra, tick):
    policy = _policy('ラズベリー', **extra)
    if tick:
        policy['command_box_tick'] = tick
    presses, mem = _presses('grey-egg', policy)
    assert presses == ['down', 'down', 'down'] and not mem['battle'].get('card_flow')


def test_a_card_just_played_is_checked_at_the_first_look():
    flow = {'card': 'グリンボー', 'stage': 'announce', 'selection_planned': True}
    presses, mem = _presses('grey-egg', _policy('ラズベリー', card_flow=flow, cards_selected=['グリンボー']))
    assert presses == ['down', 'down', 'down', 'a']
    assert mem['battle']['card_flow']['summon_reconcile'] is True


def test_the_egg_is_chosen_in_one_look():
    presses, _ = _presses('white-egg', _policy('キッシュ', ally_hp=13, start_ally_hp=26))
    assert presses == ['down', 'down', 'a']


def test_a_blind_walk_to_an_unread_egg_row_does_not_send_the_a(monkeypatch):
    from docich.hanjuku_speedrun.hanjuku.flows import battle_menus

    def blind(screen, mem):
        stage = int(mem.get('egg_menu_stage') or 0)
        mem['egg_menu_stage'] = stage + 1
        return [battle_menus.pad('down' if stage < 2 else 'a')]
    monkeypatch.setattr(battle_menus, 'egg_battle_step', blind)
    policy = _policy('キッシュ', ally_hp=13, start_ally_hp=26)
    policy['egg_menu_stage'] = 1
    presses, mem = _presses('white-egg', policy)
    assert presses == ['down'] and mem['egg_menu_stage'] == 2
