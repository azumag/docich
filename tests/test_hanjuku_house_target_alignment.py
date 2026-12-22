from docich.hanjuku.state.regions import flow as _state_flow
"""Y intent is not field-marker arrival. All geometry here is synthetic."""
import json

import pytest

from docich.hanjuku.flows import house
from docich.hanjuku.os_layer import commands, world
from docich.hanjuku_pixels import Frame
from docich.hanjuku_screen import Screen
from test_hanjuku_house_route_safety import route, make_crossing_friendly
from docich.hanjuku.state.regions import sorties as _sorties

FRAME = Frame(256, 224, bytes(256 * 224 * 3))


def setup(route, monkeypatch):
    mem, cells = route
    cells.update(source=(1000, 1000), crossing=(1160, 1000))
    make_crossing_friendly(mem)
    _state_flow(mem)['house']['phase'] = 'house_confirm'
    # Two unconfirmed own-cell trips select the charted entry these tests exercise.
    mem['house_entry_failures'] = {'1:-4,-4': 2}
    roofs = [{'kind': 'own', 'target': (60, 60), 'clipped': False},
             {'kind': 'own', 'target': (220, 60), 'clipped': False}]
    monkeypatch.setattr(world, 'castle_roofs', lambda _: roofs)
    return mem, roofs


def marker(x=180, y=180):
    return Screen([], None, '', kind='map_target', marker=(x, y))


def test_y_return_offset_is_corrected_from_current_marker_before_dispatch(route, monkeypatch):
    mem, _ = setup(route, monkeypatch)
    mem.update(cursor=[1120, 1120], anchor='source', uncertain=False)
    assert house._repair_step(marker(164), mem, FRAME) == [commands.pad('right', 16)]
    assert _state_flow(mem)['house']['phase'] == 'house_confirm'
    assert not _state_flow(mem)['house'].get('departure_pending') and not mem.get('sorties')
    mem = json.loads(json.dumps(mem))
    assert house._repair_step(marker(), mem, FRAME) == [commands.pad('a')]
    assert _state_flow(mem)['house']['phase'] == 'travel' and _state_flow(mem)['house']['departure_pending']
    assert _state_flow(mem)['house']['target_observation']['position'] == [1120, 1120]
    assert not _state_flow(mem)['house'].get('purchased') and not mem.get('sorties')
    assert house._repair_step(Screen([], None, '', kind='map'), mem, FRAME) == []
    assert any(r['decision'] == 'house_departed' for r in mem['_records'])
    assert not any(r['decision'] in ('house_arrival_seen', 'house_repair_verified') for r in mem['_records'])


@pytest.mark.parametrize('case', ['no_frame', 'one_roof', 'no_marker', 'ambiguous'])
def test_unknown_landing_never_uses_cached_target_and_closes_finitely(route, monkeypatch, case):
    mem, roofs = setup(route, monkeypatch)
    mem.update(cursor=[1120, 1120], anchor='source', uncertain=False)
    _state_flow(mem)['house']['target_observation'] = {'position': [1120, 1120], 'target': [1120, 1120]}
    frame = None if case == 'no_frame' else FRAME
    s = marker()
    if case == 'one_roof': roofs.pop()
    elif case == 'no_marker': s.marker = None
    elif case == 'ambiguous':
        # A second matching two-roof constellation at another camera offset.
        _, cells = route; cells['other1'] = (1400, 1400); cells['other2'] = (1560, 1400)
    for _ in range(3):
        actions = house._repair_step(s, mem, frame)
        assert commands.pad('a') not in actions
        mem = json.loads(json.dumps(mem))
    assert _state_flow(mem)['house']['phase'] == 'close'
    assert mem['last_house_deferral']['code'] == 'position_unread'
    assert mem['last_house_deferral']['phase'] == 'house_confirm'
    assert not _state_flow(mem)['house'].get('departure_pending') and not mem.get('sorties')


def test_ignored_field_alignment_is_bounded_across_json_resume(route, monkeypatch):
    mem, _ = setup(route, monkeypatch)
    for _ in range(8):
        assert house._repair_step(marker(164), mem, FRAME) == [commands.pad('right', 16)]
        mem = json.loads(json.dumps(mem))
    assert house._repair_step(marker(164), mem, FRAME) == []
    assert _state_flow(mem)['house']['phase'] == 'close' and not _state_flow(mem)['house'].get('departure_pending')
    assert mem['last_house_deferral']['code'] == 'alignment_limit'
    assert house.step(marker(164), mem, FRAME) == [commands.pad('b')]


@pytest.mark.parametrize('value', [None, True, -1, '0', 99])
def test_malformed_alignment_budget_never_restarts_permission(route, monkeypatch, value):
    mem, _ = setup(route, monkeypatch)
    _state_flow(mem)['house']['alignment_moves'] = value
    assert house._repair_step(marker(164), mem, FRAME) == []
    assert _state_flow(mem)['house']['phase'] == 'close'


def test_a_new_confirmed_target_episode_has_its_own_alignment_budget(route, monkeypatch):
    mem, _ = setup(route, monkeypatch)
    _state_flow(mem)['house'].update(phase='out_target', alignment_moves=8, alignment_unread=2)
    assert house._repair_step(marker(164), mem, FRAME) == [commands.pad('y')]
    assert _state_flow(mem)['house']['phase'] == 'house_view'
    assert _state_flow(mem)['house']['alignment_moves'] == _state_flow(mem)['house']['alignment_unread'] == 0


def test_chapter5_own_cell_does_not_fall_back_to_known_wrong_charted_cell(route, monkeypatch):
    """A readable castle constellation is not proof of the house roof."""
    mem, _ = setup(route, monkeypatch)
    mem['chapter'] = 5
    # Chapter 5 has no HOUSE_VIEW coordinate in this test's chart data.
    # Supply synthetic geometry to exercise the fail-closed own-cell guard.
    monkeypatch.setitem(house.HOUSE_TARGET, 5, (140, 140))
    monkeypatch.setattr(house, '_defer_unsafe_house_route', lambda _: False)
    monkeypatch.setattr(house, '_house_roof_delta', lambda *args, **kwargs: None)
    from docich.hanjuku.os_layer import navigation
    monkeypatch.setattr(navigation, 'Y_JUMP_OFFSET', {5: (0, 0)})
    # Exactly on the old charted coordinate: this used to authorize A.
    target = [int(house.HOUSE_TARGET[5][a] * 8) for a in (0, 1)]
    monkeypatch.setattr(world, 'observed_cursor_cell', lambda *args, **kwargs: target)
    for _ in range(20):
        assert commands.pad('a') not in house._repair_step(marker(), mem, FRAME)
        if _state_flow(mem)['house']['phase'] == 'close':
            break
    assert _state_flow(mem)['house']['phase'] == 'close'
    assert mem['last_house_deferral']['code'] == 'position_unread'
    assert not _state_flow(mem)['house'].get('departure_pending')
    assert any(r['decision'] == 'house_entry_roof_unverified' for r in mem['_records'])


def test_failed_same_entry_twice_does_not_dispatch_third_time(route, monkeypatch):
    mem, _ = setup(route, monkeypatch)
    mem['house_entry_failures']['1:12,-8'] = 2
    assert house._repair_step(marker(), mem, FRAME) == []
    assert _state_flow(mem)['house']['phase'] == 'close'
    assert not _state_flow(mem)['house'].get('departure_pending')
    assert any(r['decision'] == 'house_entry_retry_blocked' for r in mem['_records'])


def test_failed_entry_count_survives_json_and_stops_same_candidate(route, monkeypatch):
    mem, _ = setup(route, monkeypatch)
    _state_flow(mem)['house'].update(phase='close', target_observation={
        'entry': [12, -8], 'basis': 'house_roof_delta'})
    mem['sorties'] = {'HOUSE_OUT:1': {
        'general': 'ゼウス', 'purpose': 'house', 'status': 'en_route'}}
    house._finish(mem)
    assert mem['house_entry_failures'] == {'1:-4,-4': 2, '1:12,-8': 1}
    assert _sorties(mem)['HOUSE_OUT:1']['status'] == 'closed'
    mem = json.loads(json.dumps(mem))
    assert house._entry_failures(mem, (12, -8)) == 1


def test_small_house_blob_authorizes_the_door_cell(route, monkeypatch):
    """docich#4737: a blob under the castle scan's floor still identifies the
    house; the marker is walked to the entry (door) cell, not the roof."""
    mem, _ = setup(route, monkeypatch)
    from docich.hanjuku.os_layer import screen as screen_mod
    # marker() is (180, 180); the house anchor sits one entry delta behind
    # it: (180 - 12, 180 + 8).
    hut = {'kind': 'house', 'clipped': False, 'target': (168, 188)}
    monkeypatch.setattr(screen_mod, 'castle_roofs', lambda frame: [])
    monkeypatch.setattr(screen_mod, 'house_roofs', lambda frame, roofs=None: [hut])
    assert house._repair_step(marker(), mem, FRAME) == [commands.pad('a')]
    assert _state_flow(mem)['house']['phase'] == 'travel' and _state_flow(mem)['house']['departure_pending']
    observation = _state_flow(mem)['house']['target_observation']
    assert observation['basis'] == 'house_sprite'
    assert observation['entry'] == [12, -8]


def test_door_cell_adjustment_steps_one_cell_per_press(route, monkeypatch):
    """docich#4737: the post-Y fine adjustment approaches the door cell one
    map cell per press instead of a long hold that can overshoot it."""
    mem, _ = setup(route, monkeypatch)
    from docich.hanjuku.os_layer import screen as screen_mod
    # Anchor 20 px left of the expected delta: err = (-20, 0) on the marker.
    hut = {'kind': 'house', 'clipped': False, 'target': (148, 188)}
    monkeypatch.setattr(screen_mod, 'castle_roofs', lambda frame: [])
    monkeypatch.setattr(screen_mod, 'house_roofs', lambda frame, roofs=None: [hut])
    assert house._repair_step(marker(), mem, FRAME) == [commands.pad('left', 16)]
    assert _state_flow(mem)['house']['phase'] == 'house_confirm'
    assert _state_flow(mem)['house']['alignment_moves'] == 1


def test_unreadable_marker_records_house_entry_failed(route, monkeypatch):
    """docich#4737: a failed fine adjustment is recorded with the retry count."""
    mem, _ = setup(route, monkeypatch)
    s = marker()
    s.marker = None
    assert house._repair_step(s, mem, FRAME) == []
    assert _state_flow(mem)['house']['phase'] == 'close'
    assert mem['house_entry_failed'] == {1: 1}
    failed = [r for r in mem['_records'] if r['decision'] == 'house_entry_failed']
    assert len(failed) == 1
    assert failed[0]['observed_metric']['code'] == 'position_unread'
    assert failed[0]['observed_metric']['retries'] == 1
    mem = json.loads(json.dumps(mem))
    # Nothing was dispatched, so the aim does not change.
    assert house._entry_delta(mem) == house.HOUSE_ROOF_DELTA


def test_alignment_limit_records_house_entry_failed(route, monkeypatch):
    """docich#4737: exhausting the fine-adjustment budget is a counted failure."""
    mem, _ = setup(route, monkeypatch)
    for _ in range(8):
        assert house._repair_step(marker(164), mem, FRAME) == [commands.pad('right', 16)]
        mem = json.loads(json.dumps(mem))
    assert house._repair_step(marker(164), mem, FRAME) == []
    assert _state_flow(mem)['house']['phase'] == 'close'
    assert mem['house_entry_failed'] == {1: 1}
    failed = [r for r in mem['_records'] if r['decision'] == 'house_entry_failed']
    assert len(failed) == 1
    assert failed[0]['observed_metric']['code'] == 'alignment_limit'
    assert failed[0]['observed_metric']['retries'] == 1


def test_arrival_seen_carries_the_retry_count(route, monkeypatch):
    """docich#4737: the success metric pairs with the chapter's retry count."""
    from types import SimpleNamespace
    from docich.hanjuku.strategy import orders

    mem, _ = setup(route, monkeypatch)
    _state_flow(mem)['house'].update(phase='travel', target_observation={
        'entry': [12, -8], 'basis': 'house_sprite'})
    mem['sorties'] = {'HOUSE_OUT:1': {
        'general': 'ゼウス', 'purpose': 'house', 'status': 'en_route'}}
    mem['house_entry_failed'] = {1: 2}
    monkeypatch.setattr(house, 'gift_prices', lambda _: dict(house.GIFTS))
    monkeypatch.setattr(orders, '_garrison_move', lambda *args, **kwargs: None)
    screen = SimpleNamespace(kind='text', text='', header={'gold': 250})
    assert house._repair_step(screen, mem, FRAME) == []
    seen = [r for r in mem['_records'] if r['decision'] == 'house_arrival_seen']
    assert len(seen) == 1 and seen[0]['observed_metric']['entry_retries'] == 2


def test_gift_list_marks_arrival_before_purchase_or_return(route, monkeypatch):
    from types import SimpleNamespace
    from docich.hanjuku.strategy import orders

    mem, _ = setup(route, monkeypatch)
    _state_flow(mem)['house'].update(phase='travel', target_observation={
        'entry': [12, -8], 'basis': 'house_roof_delta'})
    mem['sorties'] = {'HOUSE_OUT:1': {
        'general': 'ゼウス', 'purpose': 'house', 'status': 'en_route'}}
    mem['house_entry_failures'] = {'1:-4,-4': 2, '1:12,-8': 1}
    monkeypatch.setattr(house, 'gift_prices', lambda _: dict(house.GIFTS))
    monkeypatch.setattr(orders, '_garrison_move', lambda *args, **kwargs: None)
    screen = SimpleNamespace(kind='text', text='', header={'gold': 250})
    assert house._repair_step(screen, mem, FRAME) == []
    assert _state_flow(mem)['house']['phase'] == 'buy'
    assert _sorties(mem)['HOUSE_OUT:1']['status'] == 'arrived_house'
    assert mem['house_entry_failures'] == {'1:-4,-4': 2}
    _state_flow(mem)['house']['phase'] = 'close'
    house._finish(mem)
    assert mem.get('house_entry_failures') == {'1:-4,-4': 2}
    assert mem.get('house_entry_miss') is None


def test_door_cell_adjustment_uses_diagonal_when_both_axes_are_off(route, monkeypatch):
    mem, _ = setup(route, monkeypatch)
    actions = house._repair_step(marker(164, 164), mem, FRAME)
    assert actions and actions[0]['buttons'] == ['right', 'down']
    assert _state_flow(mem)['house']['alignment_moves'] == 1


# --- the house's own cell (g1754 chapter 12, 2026-12-22) ------------------

HUT = (142, 137)        # roof anchor of the replayed save


def own_cell(route, monkeypatch, castles=((60, 60),)):
    """A hut whose roof cannot be read while the marker covers it."""
    from docich.hanjuku.os_layer import screen as screen_mod
    mem, _ = setup(route, monkeypatch)
    mem.pop('house_entry_failures')
    view = {'marker': (153, 130), 'hut': HUT, 'castles': list(castles)}

    def huts(frame, roofs=None):
        if view['marker'][0] - view['hut'][0] < 4:
            return []
        return [{'kind': 'house', 'clipped': False, 'target': view['hut']}]
    monkeypatch.setattr(screen_mod, 'castle_roofs', lambda frame: [
        {'kind': 'own', 'clipped': False, 'target': c} for c in view['castles']])
    monkeypatch.setattr(screen_mod, 'house_roofs', huts)

    def play(mem):
        actions = house._repair_step(marker(*view['marker']), mem, FRAME)
        x, y = view['marker']
        for action in actions:
            px = round(action.get('hold_ms', 0) * 60 / 1000)
            for button in action['buttons']:
                x += {'left': -px, 'right': px}.get(button, 0)
                y += {'up': -px, 'down': px}.get(button, 0)
        view['marker'] = (x, y)
        return actions
    return mem, view, play


def test_the_marker_is_walked_onto_the_house_cell_it_cannot_see(route, monkeypatch):
    mem, view, play = own_cell(route, monkeypatch)
    for _ in range(10):
        actions = play(mem)
        mem = json.loads(json.dumps(mem))
        if actions == [commands.pad('a')]:
            break
    assert _state_flow(mem)['house']['phase'] == 'travel'
    delta = [view['marker'][a] - HUT[a] for a in (0, 1)]
    assert all(-12 <= d <= 0 for d in delta)      # the measured house cell
    assert _state_flow(mem)['house']['target_observation']['entry'] == [-4, -4]


def test_a_marker_already_over_the_house_steps_aside_to_read_it(route, monkeypatch):
    mem, view, play = own_cell(route, monkeypatch)
    view['marker'] = (139, 134)
    seen = [play(mem) for _ in range(3)]
    assert seen == [[], [], [commands.pad('right', 16)]]
    for _ in range(10):
        if play(mem) == [commands.pad('a')]:
            break
    assert _state_flow(mem)['house']['phase'] == 'travel'
    assert all(-12 <= view['marker'][a] - HUT[a] <= 0 for a in (0, 1))


def test_a_scrolled_camera_discards_the_remembered_house(route, monkeypatch):
    mem, view, play = own_cell(route, monkeypatch)
    play(mem)
    assert play(mem) != []                        # settled, first move issued
    view.update(marker=(173, 130), hut=(162, 137), castles=[(80, 60)])
    assert play(mem) == []                        # read again, no stale A
    for _ in range(10):
        if play(mem) == [commands.pad('a')]:
            break
    assert _state_flow(mem)['house']['phase'] == 'travel'
    assert all(-12 <= view['marker'][a] - (162, 137)[a] <= 0 for a in (0, 1))


def test_a_house_that_is_never_read_is_not_dispatched_to(route, monkeypatch):
    mem, view, play = own_cell(route, monkeypatch)
    view['hut'] = (400, 400)
    sent = []
    for _ in range(20):
        sent += play(mem)
        mem = json.loads(json.dumps(mem))
        if _state_flow(mem)['house']['phase'] == 'close':
            break
    assert _state_flow(mem)['house']['phase'] == 'close'
    assert commands.pad('a') not in sent and len(sent) == house.HOUSE_ANCHOR_CLEAR_MOVES
    assert mem['house_entry_failed'] == {'1': 1} or mem['house_entry_failed'] == {1: 1}


@pytest.mark.parametrize('castles', [(), ((60, 60),)])
def test_a_scroll_without_a_castle_in_view_is_noticed_by_the_marker(route, monkeypatch, castles):
    mem, view, play = own_cell(route, monkeypatch, castles=castles)
    play(mem)
    assert play(mem) != []
    # The camera swallowed the move: the marker did not reach (138, 130).
    view.update(marker=(150, 130), hut=(154, 137), castles=[])
    assert play(mem) == [] and commands.pad('a') not in play(mem)
    assert _state_flow(mem)['house']['phase'] == 'house_confirm'
    for _ in range(12):
        mem = json.loads(json.dumps(mem))
        if play(mem) == [commands.pad('a')]:
            break
    assert _state_flow(mem)['house']['phase'] == 'travel'
    assert all(-12 <= view['marker'][a] - (154, 137)[a] <= 0 for a in (0, 1))


def test_two_disagreeing_reads_do_not_settle_the_house(route, monkeypatch):
    mem, view, play = own_cell(route, monkeypatch)
    assert play(mem) == []
    view.update(marker=(163, 130), hut=(147, 137))      # still scrolling
    assert play(mem) == []
    assert _state_flow(mem)['house']['house_anchor']['settled'] is False


def test_a_verified_chapter_keeps_trying_the_house_cell():
    mem = {'chapter': 12, 'house_entry_failures': {'12:-4,-4': 2}}
    assert house._entry_delta(mem) == house.HOUSE_OWN_CELL_DELTA
    assert 12 in house.HOUSE_ENTRY_VERIFIED
