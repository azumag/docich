"""Camp actions need a current tent and yield to real battle foregrounds."""
from copy import deepcopy

import pytest

from docich import hanjuku_chart as chart
from docich import hanjuku_policy as p
from docich.hanjuku_screen import Screen
from docich.hanjuku.state.regions import flow as _flow, journal as _journal, plan as _plan_region


MAP = Screen([], None, '', kind='map', cursor=(120, 100))


def memory():
    mem = {'chapter': 1, 'tick': 100}
    # No dispatchable orders: under the legacy test chart the base orders
    # would otherwise arm order_dispatch_starved once the tick advances
    # past its bound and make camp recall yield (that interplay is pinned
    # in tests/test_hanjuku_boss_dispatch_starved.py).  Retire them before
    # setting the legacy top-level 'recall' key, whose region migration
    # runs inside _plan_region.
    status = _plan_region(mem).setdefault('orders', {})
    for order in chart.orders(1):
        status.setdefault(order['step'], 'done')
    mem['recall'] = {'stage': 'to_camp', 'steps': 0, 'target': [120, 100]}
    return mem


@pytest.mark.parametrize('frame', [None, object()])
def test_a_missing_current_tent_never_confirms_the_saved_screen_coordinate(monkeypatch, frame):
    monkeypatch.setattr(p, 'own_camps', lambda _frame: [])
    mem = memory()
    for _ in range(3):
        assert p.camp_recall_step(MAP, mem, frame) == []
    assert 'recall' not in _flow(mem)
    assert _flow(mem)['recall_verification']['status'] == 'camp_unobserved'
    assert not _flow(mem)['recall_verification'].get('input_sent')


def test_a_lost_tent_is_not_chased_again_until_the_skip_window_passes(monkeypatch):
    # g1075 23:55-00:03: the same tent was found and lost 8 times in a row.
    current = []
    monkeypatch.setattr(p, 'own_camps', lambda _frame: current)
    mem = memory()
    for _ in range(3):
        assert p.camp_recall_step(MAP, mem, object()) == []
    current.append({'target': (120, 60)})
    mem['tick'] += 1
    assert p.camp_recall_step(MAP, mem, object()) is None
    assert 'recall' not in _flow(mem)
    mem['tick'] += p.RECALL_SKIP_TICKS
    assert p.camp_recall_step(MAP, mem, object())
    assert _flow(mem)['recall']['stage'] == 'to_camp'


def test_a_fresh_tent_replaces_the_old_coordinate_after_a_consistent_shift(monkeypatch):
    monkeypatch.setattr(p, 'own_camps', lambda _frame: [{'target': (150, 100)}])
    mem = memory()
    assert p.camp_recall_step(MAP, mem, object()) == []
    assert _flow(mem)['recall']['target'] == [120, 100]
    assert p.camp_recall_step(MAP, mem, object()) == [p.pad('right', 30)]
    assert _flow(mem)['recall']['target'] == [150, 100]
    assert _flow(mem)['recall']['stage'] == 'to_camp'


def test_a_one_observation_target_jump_does_not_reverse_the_servo(monkeypatch):
    # g1546 2026-12-08 ch9: right/left pad holds alternated for 2.5 minutes
    # while the measured camp cell jumped between both sides of the cursor.
    detections = [[{'target': (137, 100)}], [{'target': (102, 100)}],
                  [{'target': (137, 100)}]]
    monkeypatch.setattr(p, 'own_camps', lambda _frame: detections.pop(0))
    mem = {'chapter': 1, 'tick': 100,
           'recall': {'stage': 'to_camp', 'steps': 0, 'target': [137, 100]}}
    assert p.camp_recall_step(MAP, mem, object()) == [p.pad('right', 17)]
    assert p.camp_recall_step(MAP, mem, object()) == []
    assert _flow(mem)['recall']['target'] == [137, 100]
    assert p.camp_recall_step(MAP, mem, object()) == [p.pad('right', 17)]
    assert _flow(mem)['recall']['target'] == [137, 100]


def test_a_tent_move_uses_diagonal_and_residual_x(monkeypatch):
    monkeypatch.setattr(p, 'own_camps', lambda _frame: [{'target': (150, 80)}])
    mem = {'chapter': 1, 'tick': 100,
           'recall': {'stage': 'to_camp', 'steps': 0, 'target': [150, 80]}}
    actions = p.camp_recall_step(MAP, mem, object())
    assert actions[0]['buttons'] == ['right', 'up']
    assert len(actions) == 2 and actions[1]['buttons'] == ['right']


def test_a_tent_move_with_one_axis_offset_stays_single_axis(monkeypatch):
    monkeypatch.setattr(p, 'own_camps', lambda _frame: [{'target': (150, 100)}])
    mem = {'chapter': 1, 'tick': 100,
           'recall': {'stage': 'to_camp', 'steps': 0, 'target': [150, 100]}}
    assert p.camp_recall_step(MAP, mem, object()) == [p.pad('right', 30)]


def test_one_missing_read_can_recover_only_from_a_new_visible_tent(monkeypatch):
    current = []
    monkeypatch.setattr(p, 'own_camps', lambda _frame: current)
    mem = memory()
    assert p.camp_recall_step(MAP, mem, object()) == []
    current.append({'target': (120, 100)})
    assert p.camp_recall_step(MAP, mem, object()) == [p.pad('a')]
    assert _flow(mem)['recall']['stage'] == 'menu'
    assert not _flow(mem)['recall'].get('camp_missing_reads')


@pytest.mark.parametrize('kind', ['battle', 'battle_menu', 'egg_battle_menu', 'monster_menu',
                                'attack_started', 'defense_started', 'boss_attack_started'])
@pytest.mark.parametrize('stage', ['to_camp', 'await_dispatch'])
def test_combat_foreground_keeps_the_pending_recall_but_does_not_advance_it(monkeypatch, kind, stage):
    monkeypatch.setattr(p, 'own_camps', lambda _frame: [{'target': (120, 100)}])
    mem = memory()
    _flow(mem)['recall']['stage'] = stage
    before = deepcopy(_flow(mem)['recall'])
    assert p.camp_recall_step(Screen([], None, '', kind=kind), mem, object()) is None
    after = _flow(mem)['recall']
    # docich#5108/#5134: hold_since preserves the pending recall. A
    # field-navigation/menu recall also records that combat moved the cursor,
    # so the first operable map frame can restart its bounded step budget.
    expected = dict(before)
    if stage == 'to_camp':
        expected['battle_return'] = True
    assert {k: v for k, v in after.items() if k != 'hold_since'} == expected
    assert after['hold_since'] == mem['tick']


def test_a_map_frame_with_an_unfinished_battle_does_not_start_camp_movement(monkeypatch):
    monkeypatch.setattr(p, 'own_camps', lambda _frame: [{'target': (120, 100)}])
    mem = {'chapter': 1, 'battle': {'ally': 'ココット', 'away': 1}}
    assert p.camp_recall_step(MAP, mem, object()) == []
    assert 'recall' not in _flow(mem)


def test_a_battle_result_frame_does_not_discard_an_already_pending_camp(monkeypatch):
    monkeypatch.setattr(p, 'own_camps', lambda _frame: [{'target': (120, 100)}])
    mem = memory()
    mem['battle'] = {'ally': 'ココット', 'away': 1}
    before = deepcopy(_flow(mem)['recall'])
    assert p.camp_recall_step(MAP, mem, object()) == []
    after = _flow(mem)['recall']
    # A battle-result map still belongs to the battle until its context is
    # settled; keep the pending recall, mark the bounded hold, and remember
    # that combat repositioned the field cursor.
    expected = dict(before)
    expected['battle_return'] = True
    assert {k: v for k, v in after.items() if k != 'hold_since'} == expected
    assert after['hold_since'] == mem['tick']


def test_cursor_covering_a_previously_seen_tent_opens_the_menu(monkeypatch):
    """Owner 2026-11-04: カーソルが野営画像を覆っても帰還を続ける."""
    monkeypatch.setattr(p, 'own_camps', lambda _frame: [])
    mem = memory()
    mem['recall']['last_seen'] = [120, 100]
    assert p.camp_recall_step(MAP, mem, object()) == [p.pad('a')]
    assert _flow(mem)['recall']['stage'] == 'menu'
    assert _flow(mem)['recall'].get('occluded_enter') is True
    # One occluded attempt only; a still-missing tent follows the old abort.
    assert p.camp_recall_step(MAP, mem, object()) == []


def test_two_visible_camps_keep_the_started_target(monkeypatch):
    # Re-picking the nearest tent every step flipped the servo between two
    # visible camps (g1190 2026-11-15 74-12, 91 observations aborted).
    camps = [{'target': (120, 30)}, {'target': (120, 200)}]
    monkeypatch.setattr(p, 'own_camps', lambda _frame: camps)
    mem = {'chapter': 1, 'tick': 100,
           'recall': {'stage': 'to_camp', 'steps': 0, 'target': [120, 200]}}
    actions = p.camp_recall_step(MAP, mem, object())
    assert actions == [p.pad('down', 66)]
    assert _flow(mem)['recall']['target'] == [120, 200]


def test_an_off_screen_tent_is_scrolled_back_into_view(monkeypatch):
    # g1190 91-11: the recorded tent was at [-1, 9] (clipped at the edge), no
    # camp was detected, and the flow waited until camp_unobserved. The
    # camera only moves with the cursor, so push it toward the edge.
    monkeypatch.setattr(p, 'own_camps', lambda _frame: [])
    mem = {'chapter': 1, 'tick': 100,
           'recall': {'stage': 'to_camp', 'steps': 0,
                      'target': [-1, 9], 'last_seen': [-1, 9]}}
    actions = p.camp_recall_step(MAP, mem, object())
    assert actions and actions[0]['type'] == 'pad'
    assert actions[0]['buttons'] == ['left', 'up']
    assert _flow(mem)['recall']['edge_scroll'] == 1
    assert any(r['decision'] == 'camp_edge_scroll' for r in mem['_records'])


def test_a_cliff_adjacent_marker_moves_perpendicular_before_confirming():
    # Owner 2026-11-15: a unit standing against a cliff must step
    # perpendicular away; marching straight home stays pinned.
    from docich.hanjuku.os_layer.pixels import Frame
    rgb = bytearray(bytes((24, 141, 24)) * (256 * 224))    # grass
    for y in range(100, 150):
        for x in range(96, 119):                           # black cliff against the tent's left
            i = (y * 256 + x) * 3
            rgb[i:i + 3] = bytes((0, 0, 0))
    frame = Frame(256, 224, bytes(rgb))
    screen = Screen([], None, '', kind='map_target', marker=(128, 112))
    mem = {'chapter': 1, 'tick': 100, '_records': [],
           'recall': {'stage': 'dest', 'steps': 0, 'target': [128, 112]}}
    # The cliff is left of the marker, so the escape cell is one step right.
    # The marker must be steered there and confirmed — a real move order, not
    # a nudge of the home-bound marker (owner 2026-11-16).
    actions = p.camp_recall_step(screen, mem, frame)
    assert _flow(mem)['recall']['cliff_detour'] == 'right'
    assert _flow(mem)['recall']['escape_cell'] == [128 + 24, 112]
    assert any(r['decision'] == 'camp_cliff_detour' for r in mem['_records'])
    # Marker at (128,112) is left of escape (152,112): steer right toward it.
    assert actions == [p.pad('right', 6)]
    # Once the marker sits on the escape cell the move order is confirmed.
    screen2 = Screen([], None, '', kind='map_target', marker=(152, 112))
    actions2 = p.camp_recall_step(screen2, mem, frame)
    assert actions2 == [p.pad('a')]


@pytest.mark.parametrize('observed', [(460, 500), None])
def test_landing_on_the_tent_opens_it_after_a_long_walk(monkeypatch, observed):
    # The origin of the first look is 100 px old when the cursor covers the tent.
    from docich.hanjuku.os_layer import world
    from docich.hanjuku_pixels import Frame
    camps = [{'target': (160, 100)}]
    monkeypatch.setattr(p, 'own_camps', lambda _frame: camps)
    monkeypatch.setattr(world, 'observed_cursor_cell', lambda _s, _m, _f: observed)
    frame = Frame(256, 224, bytes(256 * 224 * 3))
    mem = {'chapter': 1, 'tick': 100,
           'recall': {'stage': 'to_camp', 'steps': 0, 'target': [160, 100],
                      'origin': [360, 500], 'camp_world': [460, 500]}}
    here = lambda x: Screen([], None, '', kind='map', cursor=(x, 100))
    assert p.camp_recall_step(here(60), mem, frame) == [p.pad('right', 66)]
    camps.clear()
    assert p.camp_recall_step(here(160), mem, frame) == [p.pad('a')]
    assert _flow(mem)['recall']['target'] == [160, 100]
