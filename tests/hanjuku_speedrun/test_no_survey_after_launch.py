"""A sortie does not open the whole-island view (owner 2026-12-28).

g1906 opened it 24 times within three seconds of a launch, 91 s in an hour, to
look for a unit marker that never confirmed a launch in the twenty runs kept.
"""
import pytest

from docich.hanjuku_speedrun.hanjuku import orchestrator
from docich.hanjuku_speedrun.hanjuku.flows import map as M
from docich.hanjuku_speedrun.hanjuku.state.regions import flow as _flow, sorties as _sorties
from .test_hanjuku_departure_request import FIELD, TRACE, commit, request, sent, survey
from .test_hanjuku_execution_binding import confirm, memory

STEP = '1-A3'


def launched(**extra):
    mem = memory()
    confirm(mem)
    mem.update({'world_map_tick': int(mem.get('tick') or 0), **extra})
    commit(mem)
    return mem


def test_a_launch_asks_for_no_survey():
    mem = launched()
    assert not mem.get('world_map_due')
    assert M._world_map_wanted(mem) is False
    assert _flow(mem)['launch_probe'][STEP]['reads'] == 0       # still to be confirmed


@pytest.mark.parametrize('routine', ['interval', 'pending'])
def test_a_routine_survey_lets_the_next_sortie_go_first(routine):
    mem = launched()
    start = _sorties(mem)[STEP]['tick']
    if routine == 'interval':
        mem['world_map_tick'] = start - M.WORLD_SURVEY_TICKS
    else:
        mem.update(world_map_tick=start - M.PENDING_SURVEY_TICKS, world_map_pending={'グロン': 'enemy'})
    assert M._world_map_wanted(mem) is False
    mem['tick'] = start + M.LAUNCH_SURVEY_DEFER_TICKS
    assert M._world_map_wanted(mem) is True


def test_the_idle_field_refresh_waits_too():
    mem = launched()        # the plan's last sortie: nothing pending, nothing active
    start = _sorties(mem)[STEP]['tick']
    mem['world_map_tick'] = start - orchestrator.FIELD_IDLE_WORLD_MAP_INTERVAL
    assert orchestrator.field_idle_world_map_nudge(mem, 'field', 'map', 1) is None
    mem['tick'] = start + M.LAUNCH_SURVEY_DEFER_TICKS
    assert orchestrator.field_idle_world_map_nudge(mem, 'field', 'map', 1) == [orchestrator.pad('y')]


def test_an_attacked_castle_is_still_read_at_once():
    mem = launched(world_map_due=True)
    assert M._world_map_wanted(mem) is True


def test_the_ninth_chapters_boss_trace_keeps_its_pace():
    mem = {'chapter': 9, 'tick': 500, 'world_map_tick': 500 - M.BOSS_TRACK_SURVEY_TICKS,
           'boss_wave_generals': ['ゼウス'], '_records': []}
    _sorties(mem)['9-B1'] = {'status': 'en_route', 'tick': 499}
    assert M._world_map_wanted(mem) is True


def test_a_long_march_without_a_marker_goes_to_the_roster(monkeypatch):
    mem = launched()
    probe = _flow(mem)['launch_probe'][STEP]
    start = probe['tick']
    mem['tick'] = start + M.LAUNCH_PROBE_MARKER_TICKS - 1
    survey(monkeypatch, mem, [])
    assert not probe.get('blind')
    mem['tick'] = start + M.LAUNCH_PROBE_MARKER_TICKS
    survey(monkeypatch, mem, [])
    assert probe['blind'] is True and probe['reads'] == 2 and probe['source'] in mem['roster_read_due']


def test_a_move_into_our_own_castle_goes_to_the_roster_without_a_survey(monkeypatch):
    mem = memory()
    confirm(mem)
    request(mem)['request_trace'] = dict(TRACE)
    sent(mem, 1)
    monkeypatch.setattr(M, '_owned', lambda _mem: {'カストーラ', 'スペンソニア'})
    M.observe_sortie_transition(FIELD, mem, 'map_target')
    probe = _flow(mem)['launch_probe'][STEP]
    assert probe['blind'] is True and probe['source'] in mem['roster_read_due']
    assert not mem.get('world_map_due')
