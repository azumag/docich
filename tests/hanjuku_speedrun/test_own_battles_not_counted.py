"""Our own marches' battles do not use up a sortie's rejump limit (v2561).

g2025 2027-01-01 07:46:55-07:49:03, chapter 9: three fights on the way to イソ
cut ヴィーナス' destination picker to ドンドン, and the order was given up.
"""
from unittest.mock import patch

import pytest

from docich.hanjuku_speedrun import hanjuku_policy as p
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Screen
from docich.hanjuku_speedrun.hanjuku.state.regions import flow as _flow, plan as _plan
from .test_hanjuku_execution_binding import confirm, memory
from .test_hanjuku_sortie_rejump_after_battle import STEP, placement, target_map


@pytest.fixture(autouse=True)
def measured_chart(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_SPEEDRUN_CHART', '1')       # the order 1-A3 of memory()


def _cut_by(mem, *kinds):
    """One interruption showing these screens, then the picker given back."""
    previous = 'map_target'
    for kind in kinds:
        p.observe_sortie_transition(Screen([], None, '', kind=kind), mem, previous)
        previous = kind
    p.observe_sortie_transition(target_map(), mem, previous)
    with patch.object(p, '_align_on_roof', return_value='on'), \
            patch.object(p, '_target_roof_under_marker', return_value=True):
        p.target_step(target_map(), mem, None)


def _run(kinds, counted):
    mem = memory()
    confirm(mem)
    placement(mem, 15)
    mem['sortie_target_rejump_counts'] = {STEP: counted}
    _cut_by(mem, *kinds)
    return mem, [r['decision'] for r in mem['_records']]


@pytest.mark.parametrize('kinds', [
    ('attack_started', 'battle'), ('boss_attack_started', 'battle'), ('field_encounter_started', 'battle'),
    ('field_encounter_started', 'battle', 'attack_started', 'battle')])
def test_our_own_fight_is_not_counted(kinds):
    mem, seen = _run(kinds, 2)
    assert 'sortie_target_rejump' in seen and 'sortie_rejump_abandoned' not in seen
    assert mem['sortie_target_rejump_counts'] == {STEP: 2}


@pytest.mark.parametrize('kinds', [
    ('defense_started', 'battle'), ('battle',),
    ('attack_started', 'battle', 'defense_started', 'battle'),
    ('defense_started', 'battle', 'attack_started', 'battle')])
def test_a_defence_or_an_unannounced_fight_still_counts(kinds):
    mem, seen = _run(kinds, 2)
    assert 'sortie_rejump_abandoned' in seen
    assert mem['sortie_target_rejump_counts'] == {STEP: 3}


@pytest.mark.parametrize('kinds, own', [
    (('battle', 'attack_started', 'battle'), False), (('attack_started', 'battle'), True),
    (('attack_started', 'battle', 'defense_started'), False)])
def test_during_our_own_jump_the_first_screen_decides(kinds, own):
    # The order stays active here, so the later announcement is seen as well.
    mem = memory()
    confirm(mem)
    placement(mem, 15)
    mem['y_jump'] = {'mode': 'target', 'step': STEP}
    for kind in kinds:
        p.observe_sortie_transition(Screen([], None, '', kind=kind), mem, 'map_target')
    assert _plan(mem)['active'] == STEP
    assert _flow(mem)['sortie_attempt']['own_march_battle'] is own


def test_a_defence_before_the_interruption_leaves_no_mark():
    mem = memory()
    confirm(mem)
    placement(mem, 15)
    _plan(mem)['active'] = None
    p.observe_sortie_transition(Screen([], None, '', kind='defense_started'), mem, 'map')
    assert 'own_march_battle' not in _flow(mem)['sortie_attempt']
