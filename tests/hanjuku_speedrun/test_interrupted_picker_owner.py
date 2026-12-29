"""The picker a battle gives back belongs to the general it was opened for (v2341)."""

import pytest

from docich.hanjuku_speedrun import hanjuku_policy as p
from docich.hanjuku_speedrun.hanjuku.state.recall_phases import RecallStage
from docich.hanjuku_speedrun.hanjuku.state.regions import flow as _flow, plan as _plan_region, sorties as _sorties
from docich.hanjuku_speedrun.hanjuku_screen import Screen


def _order(step, general, source, target):
    return {'step': step, 'general': general, 'source': source, 'target': target,
            'purpose': 'attack', 'cards': [], 'after': None}


def _interrupted():
    """g1874 2026-12-26 12:58:08: ヴィーナス met an army while ココット's target was being picked."""
    mem = {'chapter': 2, 'month': '1-7', 'active': 'K', 'orders': {'K': 'pending', 'H': 'pending'},
           'garrison': {'フーリック': ['ココット'], 'アルマムーン': ['どうし', 'ヘラ']},
           'captured': ['フーリック', 'ハドリバーグ'],
           'order_context': {'K': {'actual_general': 'ココット'}},
           'sortie_attempt': {'step': 'K', 'target_seen': True}}
    _plan_region(mem)['chart_plan'] = {'source': 'mechanical', 'orders': [
        _order('K', 'ココット', 'フーリック', 'ドミノーラ'), _order('H', 'ヘラ', 'アルマムーン', 'スペランザ')]}
    p.observe_sortie_transition(Screen(kind='field_encounter_started', text='', lines=[], hand=None),
                                mem, 'map_target')
    assert _plan_region(mem)['orders']['K'] == 'launched_unconfirmed'
    return mem


def _picker(mem):
    p.observe_sortie_transition(Screen(kind='map_target', text='', lines=[], hand=(122, 41, 139, 53)),
                                mem, 'unknown')


def test_recheck_owned_recall_dest_picker_is_not_a_sortie_interruption():
    mem = {'chapter': 2, 'month': '1-7', 'active': 'K', 'orders': {'K': 'pending'},
           'garrison': {'フーリック': ['ココット']}, 'captured': ['フーリック'],
           'order_context': {'K': {'actual_general': 'ココット'}},
           'sortie_attempt': {'step': 'K', 'target_seen': True}}
    _plan_region(mem)['chart_plan'] = {'source': 'mechanical', 'orders': [
        _order('K', 'ココット', 'フーリック', 'ドミノーラ')]}
    _flow(mem)['camp_recheck'] = {'stage': RecallStage.DEST}

    p.observe_sortie_transition(Screen(kind='field_encounter_started', text='', lines=[], hand=None),
                                mem, 'map_target')

    assert _plan_region(mem)['orders']['K'] == 'pending'
    assert _flow(mem)['sortie_attempt'] == {'step': 'K', 'target_seen': True}


@pytest.mark.parametrize('owner_key', ['recall', 'camp_recheck'])
def test_recall_y_route_picker_is_not_a_sortie_interruption(owner_key):
    mem = {'chapter': 2, 'month': '1-7', 'active': 'K', 'orders': {'K': 'pending'},
           'garrison': {'フーリック': ['ココット']}, 'captured': ['フーリック'],
           'order_context': {'K': {'actual_general': 'ココット'}},
           'sortie_attempt': {'step': 'K', 'target_seen': True}}
    _plan_region(mem)['chart_plan'] = {'source': 'mechanical', 'orders': [
        _order('K', 'ココット', 'フーリック', 'ドミノーラ')]}
    _flow(mem)[owner_key] = {'stage': RecallStage.Y_ROUTE}

    p.observe_sortie_transition(Screen(kind='field_encounter_started', text='', lines=[], hand=None),
                                mem, 'map_target')

    assert _plan_region(mem)['orders']['K'] == 'pending'
    assert _flow(mem)['sortie_attempt'] == {'step': 'K', 'target_seen': True}


def test_another_order_does_not_take_the_restored_picker():
    mem = _interrupted()
    _plan_region(mem)['active'] = 'H'           # plan_map_activate, 12:58:32
    _picker(mem)
    assert _plan_region(mem)['active'] == 'K' and 'K' not in _sorties(mem)
    assert _plan_region(mem)['orders'] == {'K': 'pending', 'H': 'pending'}
    assert any(r['decision'] == 'sortie_target_resumed' for r in mem['_records'])


def test_the_other_orders_own_picker_stays_its_own():
    mem = _interrupted()
    _plan_region(mem)['active'] = 'H'
    _flow(mem)['sortie_attempt'] = {'step': 'H', 'target_seen': False}      # his own confirmation
    _picker(mem)
    assert _plan_region(mem)['active'] == 'H'
    assert _plan_region(mem)['orders']['K'] == 'launched_unconfirmed'


def test_a_replaced_plan_does_not_give_the_picker_away():
    mem = _interrupted()
    _plan_region(mem)['chart_plan']['orders'].pop(0)    # the launch snapshot still names his target
    _plan_region(mem)['active'] = 'H'
    _picker(mem)
    assert _plan_region(mem)['active'] == 'K' and p._order(mem)['target'] == 'ドミノーラ'


@pytest.mark.parametrize('kind', ['map', 'castle_menu', 'general_list', 'sortie_confirm'])
def test_a_picker_opened_after_the_field_returned_is_not_taken(kind):
    """The approvals for a corridor and an unreadable kit leave the old attempt behind."""
    mem = _interrupted()
    _plan_region(mem)['active'] = 'H'
    p.observe_sortie_transition(Screen(kind=kind, text='', lines=[], hand=None), mem, 'unknown')
    _picker(mem)
    assert _plan_region(mem)['active'] == 'H'
    assert _plan_region(mem)['orders']['K'] == 'launched_unconfirmed' and 'K' in _sorties(mem)
