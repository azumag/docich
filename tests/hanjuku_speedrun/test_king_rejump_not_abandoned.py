"""A king's march cut by its third battle is aimed again, not given up (g1874 2026-12-26 16:55, v2369)."""
from unittest.mock import patch

import pytest

from docich.hanjuku_speedrun import hanjuku_policy as p
from docich.hanjuku_speedrun.hanjuku.flows import map as map_flow
from .test_hanjuku_execution_binding import confirm, memory
from .test_hanjuku_sortie_rejump_after_battle import STEP, battle_interrupts, placement, target_map


@pytest.mark.parametrize('boss', [True, False])
def test_only_an_ordinary_castle_is_given_up_after_three_battles(monkeypatch, boss):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    monkeypatch.setattr(map_flow, '_is_boss_order', lambda order, mem: boss)
    mem = memory()
    confirm(mem)
    placement(mem, 15)
    mem['sortie_target_rejump_counts'] = {STEP: 2}
    battle_interrupts(mem)
    p.observe_sortie_transition(target_map(), mem, 'defense_started')
    with patch.object(p, '_align_on_roof', return_value='on'), \
            patch.object(p, '_target_roof_under_marker', return_value=True):
        p.target_step(target_map(), mem, None)
    seen = [r['decision'] for r in mem['_records']]
    assert 'sortie_target_rejump' in seen
    assert ('sortie_rejump_abandoned' in seen) is not boss
