"""A general that did not move after いどう gets a different aim.

Live g1288 2026-11-21 19:0x-19:2x: three wave generals kept the same measured
cell across many redirects while their aims were on the track — the order was
not accepted (cliff/blocked), so the aim must be dropped and re-picked.
"""
from docich import hanjuku_chart as chart
from docich.hanjuku.flows import boss_pursuit as bp


def memory():
    return {'chapter': 9, 'tick': 10000, '_records': [],
            bp.LIST_KEY: {'ミント': {'step': 'A', 'launched': 9500,
                                    'ambush_cell': [674, 333],
                                    'move_from': [676, 336]}}}


def test_an_unchanged_unit_drops_the_failed_aim():
    mem = memory()
    entry = mem[bp.LIST_KEY]['ミント']
    entry['ambush_cell'] = [760, 333]         # 83 px away: not arrived
    metric = {'unit_world': [677, 337]}       # 2 px, not a march
    bp._note_redirect_move(mem, entry, {'step': 'A', 'general': 'ミント'}, metric)
    assert 'ambush_cell' not in entry
    assert metric['no_move'] is True
    assert entry['move_from'] == [677, 337]
    assert any(r['decision'] == 'boss_pursuit_no_move' for r in mem['_records'])


def test_a_real_move_keeps_the_aim():
    mem = memory()
    entry = mem[bp.LIST_KEY]['ミント']
    metric = {'unit_world': [700, 400]}       # moved 63 px
    bp._note_redirect_move(mem, entry, {'step': 'A', 'general': 'ミント'}, metric)
    assert entry['ambush_cell'] == [674, 333]
    assert 'no_move' not in metric


def _decisions(mem):
    return [r['decision'] for r in mem['_records']]


def test_an_arrived_unit_keeps_its_aim():
    mem = memory()
    entry = mem[bp.LIST_KEY]['ミント']
    metric = {'unit_world': [677, 337]}       # 7 px from the aim: standing on it
    bp._note_redirect_move(mem, entry, {'step': 'A', 'general': 'ミント'}, metric)
    assert entry['ambush_cell'] == [674, 333]
    assert 'failed_aims' not in entry and 'ambush_offset' not in entry
    assert metric['on_station'] is True and 'no_move' not in metric
    assert 'boss_pursuit_on_station' in _decisions(mem)
    assert 'boss_pursuit_no_move' not in _decisions(mem)


def test_standing_left_of_the_shifted_aim_is_not_arrival():
    mem = memory()
    entry = mem[bp.LIST_KEY]['ミント']
    entry.update(ambush_cell=[700 + bp.CH9_AMBUSH_X_OFFSET, 500], move_from=[702, 501])
    metric = {'unit_world': [702, 501]}       # on the unshifted boss cell
    bp._note_redirect_move(mem, entry, {'step': 'A', 'general': 'ミント'}, metric)
    assert metric['no_move'] is True and 'on_station' not in metric
    assert entry['failed_aims'] == [[724, 500]]


def test_standing_where_the_y_jump_landed_is_arrival():
    mem = memory()
    entry = mem[bp.LIST_KEY]['ミント']
    entry.update(ambush_cell=[724, 500], placed_cell=[740, 508], move_from=[740, 508])
    metric = {'unit_world': [741, 507]}
    bp._note_redirect_move(mem, entry, {'step': 'A', 'general': 'ミント'}, metric)
    assert metric['on_station'] is True
    assert entry['ambush_cell'] == [724, 500] and 'failed_aims' not in entry


def test_each_axis_has_its_own_arrival_tolerance():
    mem = memory()
    entry = mem[bp.LIST_KEY]['ミント']
    entry.update(ambush_cell=[800, 500], move_from=[808, 508])
    metric = {'unit_world': [808, 508]}       # 8 px off on both axes
    bp._note_redirect_move(mem, entry, {'step': 'A', 'general': 'ミント'}, metric)
    assert metric['on_station'] is True


def test_arriving_at_a_detour_point_is_progress_not_failure():
    mem = memory()
    entry = mem[bp.LIST_KEY]['ミント']
    wx, wy = chart.CH9_BOSS_WAYPOINT
    entry.update(ambush_cell=[wx, wy], move_from=[wx + 4, wy])
    bp._note_redirect_move(mem, entry, {'step': 'A', 'general': 'ミント'},
                           {'unit_world': [wx + 4, wy]})
    assert not entry.get('failed_aims')
    assert entry['ambush_cell'] == [wx, wy]


def test_a_rejected_orbit_aim_is_no_longer_held():
    mem = memory()
    entry = mem[bp.LIST_KEY]['ミント']
    entry.update(ambush_cell=[900, 333], orbit_cell=[900, 333], orbit_since=9000)
    bp._note_redirect_move(mem, entry, {'step': 'A', 'general': 'ミント'},
                           {'unit_world': [677, 337]})
    assert 'orbit_cell' not in entry and 'orbit_since' not in entry
    assert entry['failed_aims'] == [[900, 333]]
