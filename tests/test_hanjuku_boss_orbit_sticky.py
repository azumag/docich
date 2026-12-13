"""Chapter 9: a general placed on the boss orbit stays put.

Covers the orbit target being held across re-aims, the cliff dead end going
home instead of marching straight, camps on the orbit being left alone, the
leg-aware recall castle, the cliff-west straggler recall and the order of the
rear generals' gather moves.
"""
from types import SimpleNamespace

import pytest

from docich import hanjuku_chart as chart
from docich.hanjuku.flows import boss_pursuit as bp
from docich.hanjuku.flows import camp_recheck, recall
from docich.hanjuku.os_layer import navigation as nav
from docich.hanjuku.os_layer import world
from docich.hanjuku.os_layer.commands import pad
from docich.hanjuku.os_layer.screen import Frame, Screen
from docich.hanjuku.state.recall_phases import RecallVerificationStatus
from docich.hanjuku.state.regions import flow as _flow, world as _world
from docich.hanjuku.strategy import orders, replan

SHIFT = bp.CH9_AMBUSH_X_OFFSET
A, B, C, D = (700, 300), (800, 500), (900, 700), (750, 850)
BOSS = chart.boss_castle(9)
ROAD = chart.corridor(9)
FRAME = Frame(256, 224, b'\x00' * (256 * 224 * 3))
POCKET = [564, 368]


@pytest.fixture(autouse=True)
def boss_cell():
    chart.set_boss_cell(9, C)
    yield
    chart.set_boss_cell(9, None)


def track(*cells):
    return [{'cell': list(c)} for c in cells]


def aim(cell):
    return [cell[0] + SHIFT, cell[1]]


def memory(wave=None, cells=(A, B, C), **extra):
    mem = {'chapter': 9, 'tick': 10000, '_records': [],
           'world': {'sorties': {}, 'garrison': {}},
           bp.LIST_KEY: wave if wave is not None else {'ミント': {'step': 'A', 'launched': 9500}},
           'boss_cell': {'chapter': 9, 'cell': list(C), 'tick': 9990},
           'boss_cell_track': track(*cells), 'plan': {'active': None}}
    mem.update(extra)
    return mem


def decisions(mem):
    return [r['decision'] for r in mem['_records']]


# ------------------------------------------------------------------ orbit target

def test_a_held_orbit_cell_survives_a_changed_track():
    mem = memory()
    first = bp._ambush(mem, 'ミント')
    mem[bp.LIST_KEY]['ミント']['orbit_cell'] = list(first)
    mem['boss_cell_track'] = track((600, 250), A, B, C, D)
    assert bp._ambush(mem, 'ミント') == first


def test_an_orbit_cell_off_the_track_is_chosen_again():
    mem = memory()
    mem[bp.LIST_KEY]['ミント']['orbit_cell'] = [990, 990]
    assert bp._ambush(mem, 'ミント') in {tuple(aim(c)) for c in (A, B, C)}


def test_a_rejected_orbit_cell_is_not_held():
    mem = memory()
    entry = mem[bp.LIST_KEY]['ミント']
    entry.update(orbit_cell=aim(A), failed_aims=[aim(A)])
    assert bp._ambush(mem, 'ミント') != tuple(aim(A))


def test_a_joining_general_takes_a_free_cell_and_moves_nobody():
    wave = {'ギー': {'step': 'B', 'orbit_cell': aim(B)},
            'ミント': {'step': 'A', 'orbit_cell': aim(C)}}
    mem = memory(wave=wave)
    before = [bp._ambush(mem, g) for g in ('ギー', 'ミント')]
    wave['カシス'] = {'step': 'C'}           # sorts first, shifting every index
    assert [bp._ambush(mem, g) for g in ('ギー', 'ミント')] == before
    assert bp._ambush(mem, 'カシス') == tuple(aim(A))


def _picker():
    return SimpleNamespace(kind='map_target', marker=(132, 113), cursor=None,
                           text='', hand=None, selected=None)


def _dest_probe(**extra):
    probe = {'general': 'ミント', 'step': 'A', 'phase': 'dest', 'reads': 5,
             'seeks': 0, 'x_retries': 0, 'boss_cell0': {'cell': list(C), 'tick': 9990}}
    probe.update(extra)
    return probe


def _y_view(mem, monkeypatch, world_cell):
    """Run the real Y-view step with its opening cursor on ``world_cell``."""
    ox, oy = nav.Y_JUMP_OFFSET[9]
    cursor = (world_cell[0] / 8 + ox, world_cell[1] / 8 + oy)
    monkeypatch.setattr(nav, 'world_cursor', lambda f, ch=None: cursor)
    monkeypatch.setattr(nav, 'world_flags', lambda *a, **k: {})
    mem['y_jump'] = {'goal': BOSS, 'mode': 'target', 'step': bp.PURSUIT_STEP,
                     'moves': 0, 'wait': 0}
    nav._y_jump_step(mem, object())
    return mem.pop('y_jump')


def _dest_step(mem, monkeypatch, arrived=False, jumps=None):
    monkeypatch.setattr(bp.chart, 'moving_boss_cell', lambda ch: C)
    import docich.hanjuku.flows.map as m
    monkeypatch.setattr(m, '_target_roof_under_marker', lambda *a, **k: arrived)
    monkeypatch.setattr(nav, '_start_y_jump',
                        lambda m_, o, g, mode: (jumps is not None and jumps.append(g)) or ['jump'])
    return bp.step(_picker(), mem, object())


def test_the_confirmed_orbit_target_is_the_cell_behind_the_detour(monkeypatch):
    mem = memory(boss_pursuit=_dest_probe(unit_world=list(POCKET)))
    assert _dest_step(mem, monkeypatch) == ['jump']
    _y_view(mem, monkeypatch, POCKET)
    assert _dest_step(mem, monkeypatch, arrived=True) == [pad('a')]
    entry = mem[bp.LIST_KEY]['ミント']
    assert entry['ambush_cell'] == list(chart.CH9_BOSS_WAYPOINT)
    assert entry['orbit_cell'] == aim(A)
    assert entry['orbit_since'] == 10000


def test_a_lead_aim_is_not_held_as_an_orbit_target(monkeypatch):
    mem = memory(cells=(), boss_pursuit=_dest_probe(
        unit_world=list(POCKET), boss_cell0={'cell': [1000, 1000], 'tick': 9890}))
    assert _dest_step(mem, monkeypatch) == ['jump']
    assert _dest_step(mem, monkeypatch, arrived=True) == [pad('a')]
    assert 'orbit_cell' not in mem[bp.LIST_KEY]['ミント']


# ------------------------------------------------------------------ cliff dead end

def _exhausted_wave():
    return {'ミント': {'step': 'A', 'launched': 9500,
                       'failed_aims': [list(chart.CH9_BOSS_WAYPOINT),
                                       list(chart.CH9_EAST_MOUTH)]}}


def test_a_pocket_unit_with_every_leg_rejected_goes_home(monkeypatch):
    jumps = []
    mem = memory(wave=_exhausted_wave(), captured=list(ROAD[1:]),
                 boss_pursuit=_dest_probe(unit_world=list(POCKET)))
    assert _dest_step(mem, monkeypatch, jumps=jumps) == ['jump']
    probe = _flow(mem)['boss_pursuit']
    assert probe['recall_castle'] == 'イデ！' and jumps == ['イデ！']
    assert 'pursuit_aim' not in mem and 'pursuit_lead' not in mem

    mem['y_jumped'] = {bp.PURSUIT_STEP: 'イデ！'}
    assert _dest_step(mem, monkeypatch, jumps=jumps) == [pad('a')]
    assert 'ミント' not in mem[bp.LIST_KEY]
    assert mem['boss_wave_evicted'] == {'ミント': 'A'}
    assert 'boss_pursuit_detour_exhausted_recall' in decisions(mem)


def test_the_y_view_measurement_also_refuses_the_straight_march(monkeypatch):
    from docich.hanjuku.os_layer import readers
    ox, oy = nav.Y_JUMP_OFFSET[9]
    mem = memory(wave=_exhausted_wave(), captured=list(ROAD[1:]),
                 boss_pursuit=_dest_probe(pre_detour_aim=aim(B)),
                 pursuit_aim=aim(B),
                 y_jump={'goal': BOSS, 'mode': 'target', 'step': bp.PURSUIT_STEP,
                         'moves': 0, 'wait': 0})
    monkeypatch.setattr(world, '_apply_skull_boss', lambda m, f: None)
    monkeypatch.setattr(readers, 'world_cursor',
                        lambda f, ch=None: (POCKET[0] / 8 + ox, POCKET[1] / 8 + oy))
    monkeypatch.setattr(nav, '_y_jump_step', lambda m, f: ['y_step'])
    screen = SimpleNamespace(kind='world_map', marker=None, cursor=None,
                             text='', hand=None, selected=None)
    assert bp.step(screen, mem, SimpleNamespace(pixel=lambda x, y: (0, 0, 0))) == ['y_step']
    assert _flow(mem)['boss_pursuit']['recall_castle'] == 'イデ！'
    assert mem['y_jump']['goal'] == 'イデ！'
    assert mem['y_jump']['goal_cell'] == list(chart.CASTLES[9]['イデ！'])
    assert 'pursuit_aim' not in mem


def test_the_recall_castle_prefers_an_end_of_the_marched_leg():
    cells = chart.castles(9)
    spot = [cells['ドンドン'][0] + 8, cells['ドンドン'][1]]
    owned = set(ROAD)
    assert chart.ch9_unreachable_recall_castle(spot, owned) == 'ドンドン'
    assert chart.ch9_unreachable_recall_castle(spot, owned, leg=('タオ', 'サヌト')) in (
        'タオ', 'サヌト')
    assert chart.ch9_unreachable_recall_castle(spot, owned, leg=('イデ！', BOSS)) == 'ドンドン'


def test_sortie_leg_reads_the_step_or_the_latest_march():
    mem = memory()
    _world(mem)['sorties'] = {
        's1': {'general': 'ミント', 'source': 'タオ', 'target': 'サヌト', 'tick': 1},
        's2': {'general': 'ミント', 'source': 'サヌト', 'planned_target': 'オシロガ', 'tick': 2}}
    assert world.sortie_leg(mem, step='s1') == ('タオ', 'サヌト')
    assert world.sortie_leg(mem, general='ミント') == ('サヌト', 'オシロガ')
    assert world.sortie_leg(mem, general='ギー') is None


def test_a_named_cliff_camper_returns_along_its_leg():
    cells = chart.castles(9)
    spot = [cells['ドンドン'][0] + 8, cells['ドンドン'][1]]
    mem = memory()
    _world(mem)['sorties'] = {'s': {'general': 'ミント', 'source': 'タオ',
                                    'target': 'サヌト', 'tick': 1}}
    state = {'camp_world': spot, 'general': 'ミント'}
    assert set(orders._ch9_leg_ends(mem, state, sorted(ROAD))) <= {'タオ', 'サヌト'}
    assert orders._ch9_leg_ends(mem, {'camp_world': spot}, sorted(ROAD)) == sorted(ROAD)


# ------------------------------------------------------------------ camp recall

def _recall_mem(**extra):
    return memory(wave={}, tick=100, captured=list(ROAD[1:]), **extra)


def _find_camp(mem, monkeypatch, spot):
    monkeypatch.setattr(recall, 'castle_roofs', lambda _f: [])
    monkeypatch.setattr(world, 'observed_cursor_cell', lambda _s, _m, _f: tuple(spot))
    screen = Screen(lines=[], hand=None, text='', kind='map', cursor=(60, 60))
    return recall._camp_recall_step(screen, mem, FRAME, observed_camps=[{'target': [60, 60]}])


def test_a_camp_on_the_orbit_is_left_waiting(monkeypatch):
    mem = _recall_mem()
    assert _find_camp(mem, monkeypatch, (aim(A)[0] + 8, A[1])) is None
    assert 'recall' not in _flow(mem) and _flow(mem)['recall_skip']
    assert 'camp_last_world' not in _flow(mem)
    assert 'camp_on_orbit_kept' in decisions(mem) and 'camp_found' not in decisions(mem)


def test_a_camp_left_of_the_shifted_aim_is_not_kept(monkeypatch):
    mem = _recall_mem()
    _find_camp(mem, monkeypatch, A)
    assert 'camp_on_orbit_kept' not in decisions(mem)
    assert mem['recall_orbit_aim'] == aim(A)


def test_a_camp_off_the_orbit_heads_for_the_nearest_orbit_cell(monkeypatch):
    mem = _recall_mem()
    _find_camp(mem, monkeypatch, chart.CH9_BOSS_WAYPOINT)
    assert _flow(mem)['recall'].get('boss') is True
    assert mem['recall_orbit_aim'] == aim(A)
    assert nav.boss_probe_cell(mem, BOSS, 'RECALL') == tuple(aim(A))


def test_a_thin_track_redirects_at_the_current_boss_cell(monkeypatch):
    mem = _recall_mem(cells=(A, B))
    _find_camp(mem, monkeypatch, chart.CH9_BOSS_WAYPOINT)
    assert _flow(mem)['recall'].get('boss') is True
    assert 'recall_orbit_aim' not in mem
    assert nav.boss_probe_cell(mem, BOSS, 'RECALL') == (C[0] + SHIFT, C[1])


def _dest_recall(**extra):
    state = {'stage': 'dest', 'steps': 0, 'boss': True, 'goal': BOSS, 'target': [60, 60],
             'camp_world': list(chart.CH9_BOSS_WAYPOINT)}
    return _recall_mem(recall=state, recall_orbit_aim=aim(A), **extra)


@pytest.mark.parametrize('end', ['reset', 'abort', 'confirm'])
def test_the_orbit_aim_never_outlives_the_redirect(monkeypatch, end):
    mem = _dest_recall()
    state = _flow(mem)['recall']
    if end == 'reset':
        recall._reset_boss_jump(mem)
    elif end == 'abort':
        recall._abort_boss_redirect(mem, state, 'boss_jump_failed', 'test')
    else:
        import docich.hanjuku.flows.map as m
        monkeypatch.setattr(m, '_target_roof_under_marker', lambda *a, **k: True)
        mem['y_jumped'] = {'RECALL': BOSS}
        screen = Screen(lines=[], hand=None, text='', kind='map_target', cursor=(70, 70))
        screen.marker = (70, 70)
        assert recall._boss_redirect_dest_step(screen, mem, FRAME, state, (70, 70)) == [pad('a')]
    assert 'recall_orbit_aim' not in mem


def test_a_dropped_redirect_leaves_no_orbit_aim_behind():
    mem = _recall_mem(recall_orbit_aim=aim(A))
    screen = Screen(lines=[], hand=None, text='', kind='map', cursor=(60, 60))
    recall._camp_recall_step(screen, mem, FRAME, observed_camps=[])
    assert 'recall_orbit_aim' not in mem


def test_other_chapters_ignore_the_orbit_aim():
    mem = {'chapter': 10, 'recall_orbit_aim': [111, 222]}
    assert nav.boss_probe_cell(mem, chart.boss_castle(10), 'RECALL') != (111, 222)


def test_another_chapters_camp_recall_ignores_the_orbit(monkeypatch):
    mem = memory(wave={}, tick=100, chapter=10)
    _find_camp(mem, monkeypatch, (A[0] + 10, A[1]))
    assert _flow(mem)['recall']['stage'] in ('to_camp', 'menu')
    assert 'camp_found' in decisions(mem) and 'camp_on_orbit_kept' not in decisions(mem)
    assert 'recall_orbit_aim' not in mem


def _deferral(spot):
    mem = _recall_mem(recall={'stage': 'to_camp', 'steps': 0, 'target': [60, 60],
                              'camp_world': list(spot)})
    _world(mem)['garrison'] = {'タオ': ['ギー', 'カシス']}
    mem[bp.LIST_KEY] = {'ミント': {'step': 'A', 'launched': 90}}
    screen = Screen(lines=[], hand=None, text='', kind='map', cursor=(60, 60))
    camp_recheck._step_flow(screen, mem, None, lambda *a, **k: None)
    return mem


def test_a_cliff_west_camp_is_not_deferred_for_the_wave():
    mem = _deferral((324, 461))
    assert 'recall' in _flow(mem) and 'recall_skip' not in _flow(mem)
    assert _flow(mem)['recall']['cliff_straggler_recall'] is True
    assert 'camp_recall_deferred_for_boss' not in decisions(mem)
    assert decisions(mem).count('camp_recall_relay_straggler') == 1


def test_a_reachable_camp_is_still_deferred_and_held():
    mem = _deferral((700, 300))
    assert 'recall' not in _flow(mem) and _flow(mem)['recall_skip']
    assert 'camp_recall_deferred_for_boss' in decisions(mem)


def test_a_new_cliff_west_camp_may_start_during_the_wave(monkeypatch):
    mem = _recall_mem()
    _world(mem)['garrison'] = {'タオ': ['ギー', 'カシス']}
    mem[bp.LIST_KEY] = {'ミント': {'step': 'A', 'launched': 90}}
    screen = Screen(lines=[], hand=None, text='', kind='map', cursor=(60, 60))
    from docich.hanjuku.os_layer import readers
    monkeypatch.setattr(readers, 'own_camps', lambda _f: [{'target': [60, 60]}])
    monkeypatch.setattr(world, 'observed_cursor_cell', lambda _s, _m, _f: (324, 461))
    assert camp_recheck._step_flow(screen, mem, FRAME, lambda *a, **k: ['recall']) == ['recall']


def test_a_new_east_camp_is_still_deferred_during_the_wave(monkeypatch):
    mem = _recall_mem()
    _world(mem)['garrison'] = {'タオ': ['ギー', 'カシス']}
    mem[bp.LIST_KEY] = {'ミント': {'step': 'A', 'launched': 90}}
    screen = Screen(lines=[], hand=None, text='', kind='map', cursor=(60, 60))
    from docich.hanjuku.os_layer import readers
    monkeypatch.setattr(readers, 'own_camps', lambda _f: [{'target': [60, 60]}])
    monkeypatch.setattr(world, 'observed_cursor_cell', lambda _s, _m, _f: (700, 300))
    assert camp_recheck._step_flow(screen, mem, FRAME, lambda *a, **k: ['recall']) is None


def test_the_wave_exception_selects_only_the_west_camp(monkeypatch):
    mem = _recall_mem()
    _world(mem)['garrison'] = {'タオ': ['ギー', 'カシス']}
    mem[bp.LIST_KEY] = {'ミント': {'step': 'A', 'launched': 90}}
    screen = Screen(lines=[], hand=None, text='', kind='map', cursor=(160, 60))
    camps = [{'target': [180, 60]}, {'target': [60, 60]}]   # east is nearer the cursor
    from docich.hanjuku.os_layer import readers
    monkeypatch.setattr(readers, 'own_camps', lambda _f: [dict(c) for c in camps])
    monkeypatch.setattr(world, 'observed_cursor_cell', lambda _s, _m, _f: (500, 500))
    monkeypatch.setattr(recall, 'castle_roofs', lambda _f: [])
    seen = {}

    def existing(screen_, mem_, frame_, observed_camps=None):
        seen['targets'] = [list(c['target']) for c in observed_camps or []]
        return recall._camp_recall_step(screen_, mem_, frame_, observed_camps=observed_camps)

    camp_recheck._step_flow(screen, mem, FRAME, existing)
    assert seen['targets'] == [[60, 60]]
    assert _flow(mem)['recall']['target'] == [60, 60]
    assert _flow(mem)['recall']['camp_world'] == [400, 500]
    assert _flow(mem)['recall']['cliff_straggler_recall'] is True


def test_the_wave_exception_ignores_a_castle_roof_false_positive(monkeypatch):
    mem = _recall_mem()
    _world(mem)['garrison'] = {'タオ': ['ギー', 'カシス']}
    mem[bp.LIST_KEY] = {'ミント': {'step': 'A', 'launched': 90}}
    screen = Screen(lines=[], hand=None, text='', kind='map', cursor=(60, 60))
    from docich.hanjuku.os_layer import readers
    monkeypatch.setattr(readers, 'own_camps', lambda _f: [
        {'target': [60, 60]}, {'target': [240, 60]}])
    monkeypatch.setattr(readers, 'castle_roofs', lambda _f: [
        {'kind': 'castle', 'target': [60, 60], 'box': [54, 54, 66, 66]}])
    monkeypatch.setattr(world, 'observed_cursor_cell', lambda _s, _m, _f: (324, 461))
    assert camp_recheck._step_flow(screen, mem, FRAME, lambda *a, **k: ['recall']) is None
    assert 'recall' not in _flow(mem)


def test_the_wave_exception_ignores_a_camp_awaiting_recheck(monkeypatch):
    identity = {'game': 'hanjuku-hero', 'runtime_id': 'test-runtime',
                'generation': 1, 'lease_id': 'test-lease'}
    mem = _recall_mem(_run_identity=identity)
    _world(mem)['garrison'] = {'タオ': ['ギー', 'カシス']}
    mem[bp.LIST_KEY] = {'ミント': {'step': 'A', 'launched': 90}}
    _flow(mem)['retreat_rechecks'] = {'カシス': {
        'identity': identity, 'chapter': 9, 'tick': 90, 'retry_after': 100,
        'attempts': 0, 'status': RecallVerificationStatus.NEEDS_OBSERVATION,
        'camp_observation': {'schema': 1, 'identity': identity, 'chapter': 9,
                             'episode': 1, 'episode_tick': 90, 'observed_tick': 90,
                             'origin': 'anonymous_map_open', 'target': [60, 60],
                             'frame_sha256': FRAME.digest(), 'roofs': []}}}
    screen = Screen(lines=[], hand=None, text='', kind='map', cursor=(60, 60))
    from docich.hanjuku.os_layer import readers
    monkeypatch.setattr(readers, 'own_camps', lambda _f: [{'target': [60, 60]}])
    monkeypatch.setattr(readers, 'castle_roofs', lambda _f: [])
    monkeypatch.setattr(world, 'observed_cursor_cell', lambda _s, _m, _f: (324, 461))
    assert camp_recheck._step_flow(screen, mem, FRAME, lambda *a, **k: ['recall']) is None
    assert 'recall' not in _flow(mem)
    assert 'retreat_rechecks' in _flow(mem)


def test_a_cliff_straggler_recall_opens_the_occluded_west_camp(monkeypatch):
    mem = _recall_mem()
    state = {'stage': 'to_camp', 'steps': 0, 'target': [60, 60],
             'last_seen': [60, 60], 'origin': [404, 500],
             'camp_world': [400, 500], 'cliff_straggler_recall': True}
    _flow(mem)['recall'] = state
    screen = Screen(lines=[], hand=None, text='', kind='map', cursor=(66, 60))
    monkeypatch.setattr(world, 'observed_cursor_cell', lambda _s, _m, _f: (406, 500))
    actions = recall._camp_recall_step(screen, mem, FRAME,
                                       observed_camps=[{'target': [180, 60]}])
    assert actions == [pad('a')]
    assert state['target'][0] <= 64
    assert state['target'] != [180, 60]
    assert state['occluded_enter'] is True


def test_a_cliff_straggler_recall_times_out_instead_of_switching_east(monkeypatch):
    mem = _recall_mem()
    state = {'stage': 'to_camp', 'steps': 0, 'target': [60, 60],
             'last_seen': [60, 60], 'origin': [460, 500],
             'camp_world': [400, 500], 'cliff_straggler_recall': True}
    _flow(mem)['recall'] = state
    screen = Screen(lines=[], hand=None, text='', kind='map', cursor=(120, 60))
    monkeypatch.setattr(world, 'observed_cursor_cell', lambda _s, _m, _f: (460, 500))
    for _ in range(3):
        actions = recall._camp_recall_step(screen, mem, FRAME,
                                           observed_camps=[{'target': [180, 60]}])
        assert actions == []
    assert 'recall' not in _flow(mem)
    verification = _flow(mem)['recall_verification']
    assert verification['status'] == RecallVerificationStatus.CAMP_UNOBSERVED
    assert verification['target'] != [180, 60]


def test_a_cliff_straggler_tracks_continuously_when_a_roof_leaves(monkeypatch):
    mem = _recall_mem()
    state = {'stage': 'to_camp', 'steps': 0, 'target': [100, 214],
             'last_seen': [100, 214], 'origin': [400, 500],
             'camp_world': [400, 523], 'cliff_straggler_recall': True}
    _flow(mem)['recall'] = state
    origins = iter([(400, 500), None, None])
    monkeypatch.setattr(world, 'observed_cursor_cell',
                        lambda _s, _m, _f: next(origins, None))
    first = Screen(lines=[], hand=None, text='', kind='map', cursor=(100, 191))
    recall._camp_recall_step(first, mem, FRAME,
                             observed_camps=[{'target': [100, 214]}])
    second = Screen(lines=[], hand=None, text='', kind='map', cursor=(100, 200))
    actions = recall._camp_recall_step(second, mem, FRAME,
                                       observed_camps=[{'target': [100, 204]},
                                                       {'target': [180, 204]}])
    assert actions == []
    assert 'camp_missing_reads' not in state
    third = Screen(lines=[], hand=None, text='', kind='map', cursor=(100, 200))
    actions = recall._camp_recall_step(third, mem, FRAME,
                                       observed_camps=[{'target': [100, 200]},
                                                       {'target': [180, 200]}])
    assert actions == [pad('a')]
    assert state['target'] == [100, 200]
    assert 'recall_verification' not in _flow(mem)


def test_a_roofless_camp_uses_the_y_opening_cell_to_pick_the_orbit(monkeypatch):
    mem = _recall_mem()
    state = {'stage': 'dest', 'steps': 0, 'boss': True, 'goal': BOSS, 'target': [60, 60]}
    _flow(mem)['recall'] = state
    mem['y_jump'] = {'goal': BOSS, 'mode': 'target', 'step': 'RECALL',
                     'moves': 0, 'wait': 0}
    spot = C
    ox, oy = nav.Y_JUMP_OFFSET[9]
    monkeypatch.setattr(nav, 'world_cursor', lambda f, ch=None: (spot[0] / 8 + ox,
                                                                  spot[1] / 8 + oy))
    monkeypatch.setattr(nav, 'world_flags', lambda *a, **k: {})
    nav._y_jump_step(mem, object())
    assert state['camp_world'] == list(spot)
    assert mem['recall_orbit_aim'] == aim(C)
    assert mem['y_jump']['goal_cell'] == aim(C)


# ------------------------------------------------------------------ gather order

def test_the_rear_gather_moves_follow_the_boss_wave(monkeypatch):
    castles = list(chart.castles(9))
    mem = {'chapter': 9, 'month': '9-8', 'tick': 349000, 'captured': list(castles),
           'lost': [], 'orders': {}, 'garrison': {c: [] for c in castles},
           'world': {'sorties': {}}, 'house_eggs': {}, 'general_location_unknown': []}
    _world(mem)['garrison'].update({'イデ！': ['将軍Z'], 'イソ': ['将軍F', '将軍G'],
                                    'カラ': ['将軍A', '将軍B'],
                                    'シマウ': ['将軍C', '将軍D', '将軍E']})
    real = replan._corridor_forward_moves
    rest = []

    def spy(*args, **kwargs):
        out = real(*args, **kwargs)
        rest.extend((o['general'], o['source']) for o in out[1])
        return out

    monkeypatch.setattr(replan, '_corridor_forward_moves', spy)
    defence = {'general': '将軍E', 'source': 'シマウ', 'target': 'カラ', 'cards': [],
               'after': None, 'purpose': 'move', 'defense_rebalance': True}
    monkeypatch.setattr(replan, '_ch10_boss_gather_moves', lambda *a: [dict(defence)])
    plan = [(o['general'], o['source'])
            for o in replan.interim_candidates(mem).values()]
    assert rest
    last_gather = max(plan.index(move) for move in rest if move in plan)
    assert last_gather < plan.index(('将軍E', 'シマウ'))
