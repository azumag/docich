"""Chapter 9's moving boss is located from the Y view's boss skull.

The boss has no static cell, so the bot never attacked it. The Y view draws it
with chapter 3's boss skull; the measured skull position maps to the chart
cell (chapter 3 measured: skull (101, 63) = cell (306, 141)). A fresh reading
is the only thing that unlocks the boss order.
"""
from pathlib import Path

import pytest

from docich import hanjuku_chart as chart
from docich.hanjuku.os_layer import world as W
from docich.hanjuku.os_layer.pixels import Frame, read_png
from docich.hanjuku.os_layer.readers import skull_cell_at, y_view_skulls
from docich.hanjuku.strategy import orders

FIXTURES = Path(__file__).resolve().parent / 'fixtures' / 'hanjuku'
CH3 = read_png(FIXTURES / 'g1075-ch3-y-view-boss-skull.png')
CH4 = read_png(FIXTURES / 'g1075-ch4-y-view-season-skulls.png')
CH9_RED_EYE = read_png(FIXTURES / 'g1190-ch9-y-view-red-eye-boss.png')


def test_the_reader_finds_chapter_three_boss_skull_and_its_cell():
    assert y_view_skulls(CH3) == [(101, 63)]
    assert skull_cell_at((101, 63), 3) == chart.CASTLES[3]['ボス']
    assert chart.CASTLES[3]['ボス'] == (306, 141)


def test_the_four_chapter_four_skulls_map_to_the_registered_sites():
    found = y_view_skulls(CH4)
    assert len(found) == 4
    assert {skull_cell_at(p, 4) for p in found} == set(chart.SEASON_SITE_CELLS.values())


def test_a_frame_without_a_skull_reads_nothing():
    assert y_view_skulls(Frame(256, 224, bytes(256 * 224 * 3))) == []


def test_the_live_chapter9_red_eye_boss_is_the_same_skull_sprite():
    # g1190 2026-11-15 71-3: the chapter-9 moving boss draws chapter 3's
    # skull with red pupils, and the local RGB565 palette is a few levels off
    # (gray 160,164,160 / white 248,252,248). The pixel-equal template missed
    # it, so the boss cell was never measured and the chapter could not end.
    assert y_view_skulls(CH9_RED_EYE) == [(133, 91)]
    assert skull_cell_at((133, 91), 9) == (562, 365)

def test_a_chapter9_survey_holds_the_view_for_the_second_reading():
    # The boss moves between Y visits, so a survey that closes after one
    # reading never confirms the cell. One observation on the same view
    # supplies the second equal reading.
    from docich.hanjuku.flows import map as map_flow
    from docich.hanjuku.os_layer.screen import Screen
    frame = CH9_RED_EYE.resized()
    screen = Screen([], None, '', kind='world_map')
    mem = {'chapter': 9, 'tick': 100, '_records': []}
    assert map_flow.world_map_step(screen, mem, frame) == []
    assert mem['boss_cell_streak']['count'] == 1
    assert not mem.get('boss_cell')
    mem['tick'] = 101
    actions = map_flow.world_map_step(screen, mem, frame)
    assert actions and actions[0]['buttons'] == ['y']
    assert mem['boss_cell']['cell'] == [562, 365]

def test_a_settled_single_reading_measures_the_moving_boss():
    # The Y view closes on its own before a second readable world_map frame
    # (live g1288 2026-11-20 05:20: the first survey frame was already
    # settled and the next observation was the closing fade). A settled frame
    # is as current as the two-reading rule, so it must register the cell.
    from docich.hanjuku.flows import map as map_flow
    from docich.hanjuku.os_layer.screen import Screen
    screen = Screen([], None, '', kind='world_map')
    # world_cursor(CH9_RED_EYE.resized()) with WORLD_MAP_OFFSET[9].
    mem = {'chapter': 9, 'tick': 100, 'cursor': [-62, 316], '_records': []}
    actions = map_flow.world_map_step(screen, mem, CH9_RED_EYE.resized())
    assert actions and actions[0]['buttons'] == ['y']
    assert mem['boss_cell'] == {'chapter': 9, 'cell': [562, 365],
                                'tick': 100, 'readings': 1}
    assert 'boss_cell_measured' in [r['decision'] for r in mem['_records']]


def test_a_transition_frame_is_not_used_as_a_boss_measurement():
    from docich.hanjuku.flows import map as map_flow
    from docich.hanjuku.os_layer.screen import Screen
    screen = Screen([], None, '', kind='world_map')
    # The previous field cursor is far from the transition frame's G cursor.
    mem = {'chapter': 9, 'tick': 100, 'cursor': [518, 436], '_records': []}
    assert map_flow.world_map_step(screen, mem, CH9_RED_EYE.resized()) == []
    assert not mem.get('boss_cell')
    assert mem['world_map_skull_hold']['reads'] == 1


def test_a_changed_skull_reading_keeps_the_survey_open():
    # Live g1288 2026-11-20: the first Y frame is a camera transition whose
    # skull cell belongs to the old view. The next settled frame reads another
    # cell, and the old one-observation hold closed the view on that frame, so
    # every survey ended with count 1 and the boss cell aged out. The view must
    # stay open until two consecutive settled frames agree.
    from docich.hanjuku.flows import map as map_flow
    from docich.hanjuku.os_layer.screen import Screen
    screen = Screen([], None, '', kind='world_map')
    mem = {'chapter': 9, 'tick': 100, '_records': []}
    assert map_flow.world_map_step(screen, mem, CH9_RED_EYE.resized()) == []
    assert mem['boss_cell_streak'] == {'cell': [562, 365], 'count': 1}
    assert not mem.get('boss_cell')
    mem['tick'] = 101
    assert map_flow.world_map_step(screen, mem, CH3) == []
    assert mem['boss_cell_streak']['count'] == 1
    assert not mem.get('boss_cell')
    mem['tick'] = 102
    actions = map_flow.world_map_step(screen, mem, CH3)
    assert actions and actions[0]['buttons'] == ['y']
    assert mem['boss_cell']['cell'] == [306, 141]


def test_the_skull_hold_is_bounded_when_readings_keep_changing():
    from docich.hanjuku.flows import map as map_flow
    from docich.hanjuku.os_layer.screen import Screen
    screen = Screen([], None, '', kind='world_map')
    mem = {'chapter': 9, 'tick': 100, '_records': []}
    frames = [CH9_RED_EYE.resized(), CH3]
    for offset in range(map_flow.WORLD_MAP_SKULL_HOLD_LIMIT):
        mem['tick'] = 100 + offset
        assert map_flow.world_map_step(screen, mem, frames[offset % 2]) == []
        assert mem['boss_cell_streak']['count'] == 1
    mem['tick'] = 100 + map_flow.WORLD_MAP_SKULL_HOLD_LIMIT
    actions = map_flow.world_map_step(screen, mem, frames[map_flow.WORLD_MAP_SKULL_HOLD_LIMIT % 2])
    assert actions and actions[0]['buttons'] == ['y']


def test_a_hold_left_by_a_closed_view_does_not_spend_the_next_survey():
    # The Y view can close on its own between observations, leaving the
    # previous visit's hold dict in memory. Its read budget belongs to that
    # visit: the next survey must still get its full hold window.
    from docich.hanjuku.flows import map as map_flow
    from docich.hanjuku.os_layer.screen import Screen
    screen = Screen([], None, '', kind='world_map')
    mem = {'chapter': 9, 'tick': 500, '_records': [],
           'world_map_skull_hold': {'tick': 100, 'reads': 4, 'cell': [562, 365]}}
    assert map_flow.world_map_step(screen, mem, CH9_RED_EYE.resized()) == []
    assert mem['world_map_skull_hold']['reads'] == 1
    assert mem['world_map_skull_hold']['cell'] == [562, 365]


def test_the_skull_hold_observes_again_quickly():
    # The Y view closes on its own after about a second; the 1500 ms default
    # would return to the field before the second reading.
    import importlib.util
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location('red_eye_boss_entry',
                                                 root / 'brains/hanjuku/bot.py')
    entry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(entry)
    state = {'policy': {'world_map_skull_hold': {'tick': 100}, 'tick': 101}}
    assert entry.observation_interval_ms(state) == 250
    state['policy']['tick'] = 105
    assert entry.observation_interval_ms(state) == 1500


@pytest.fixture(autouse=True)
def clear_registry():
    for chapter in range(1, 13):
        chart.set_boss_cell(chapter, None)
    yield
    for chapter in range(1, 13):
        chart.set_boss_cell(chapter, None)


def test_a_measured_cell_overrides_a_chart_boss_cell():
    assert chart.castles(9).get('ボス') is None
    assert chart.set_boss_cell(9, (500, 600)) == (500, 600)
    assert chart.castles(9)['ボス'] == (500, 600)
    assert chart.moving_boss_cell(9) == (500, 600)
    # An approximate chart cell is replaced by the measured one.
    assert chart.castles(7)['ボス'] == (488, 320)
    chart.set_boss_cell(7, (306, 141))
    assert chart.castles(7)['ボス'] == (306, 141)
    # owner 2026-11-29: 5話ボスセルはミニマップで1タイル下に見えたため Y を 288 -> 280。
    assert chart.castles(5)['ボス'] == (744, 280)          # untouched
    chart.set_boss_cell(9, None)
    chart.set_boss_cell(7, None)
    assert chart.castles(9).get('ボス') is None
    assert chart.castles(7)['ボス'] == (488, 320)


@pytest.mark.parametrize('cell', [(None, 5), (500, None), (-1, 5), (99999, 5), 'x'])
def test_an_invalid_cell_is_never_registered(cell):
    assert chart.set_boss_cell(9, cell) is None
    assert chart.castles(9).get('ボス') is None


def boss_order():
    return next(o for o in chart.all_orders(9) if o['target'] == 'ボス')


def test_the_boss_order_is_locked_without_a_measured_cell():
    mem = {'chapter': 9, 'tick': 10}
    assert orders._boss_target_unlocked(boss_order(), mem) is False
    chart.set_boss_cell(9, (500, 600))
    assert orders._boss_target_unlocked(boss_order(), mem) is True
    chart.set_boss_cell(9, None)
    assert orders._boss_target_unlocked(boss_order(), mem) is False


def test_two_equal_y_view_readings_record_the_cell():
    mem = {'chapter': 9, 'tick': 100, '_records': []}
    W._apply_skull_boss(mem, CH3)
    assert not mem.get('boss_cell')              # one reading is not enough
    W._apply_skull_boss(mem, CH3)
    assert mem['boss_cell']['cell'] == [306, 141]
    assert mem['boss_cell']['chapter'] == 9
    assert mem['boss_cell']['tick'] == 100
    assert [r['decision'] for r in mem['_records']] == ['boss_cell_measured']


def test_a_different_position_restarts_the_confirmation():
    mem = {'chapter': 9, 'tick': 100, '_records': []}
    W._apply_skull_boss(mem, CH3)
    mem['boss_cell_streak'] = {'cell': [1, 2], 'count': 1}
    W._apply_skull_boss(mem, CH3)
    assert not mem.get('boss_cell')
    assert mem['boss_cell_streak']['cell'] == [306, 141]


def test_a_frame_without_a_skull_drops_the_partial_confirmation():
    mem = {'chapter': 9, 'tick': 100, '_records': [],
           'boss_cell_streak': {'cell': [306, 141], 'count': 1}}
    W._apply_skull_boss(mem, Frame(256, 224, bytes(256 * 224 * 3)))
    assert not mem.get('boss_cell_streak')


def test_a_static_chapter_also_measures_its_boss_cell():
    mem = {'chapter': 7, 'tick': 100, '_records': []}
    W._apply_skull_boss(mem, CH3)
    W._apply_skull_boss(mem, CH3)
    assert mem['boss_cell']['chapter'] == 7
    assert mem['boss_cell']['cell'] == [306, 141]


def test_chapter_four_sites_never_use_the_single_skull_rule():
    mem = {'chapter': 4, 'tick': 100, '_records': []}
    W._apply_skull_boss(mem, CH4)
    W._apply_skull_boss(mem, CH4)
    assert not mem.get('boss_cell')


def test_decide_registers_a_fresh_cell_and_drops_a_stale_moving_one():
    from docich.hanjuku_bot import decide
    blank = Frame(256, 224, bytes(256 * 224 * 3))
    fresh = {'policy': {'chapter': 9, 'tick': 200,
                        'boss_cell': {'chapter': 9, 'cell': [500, 600], 'tick': 100}}}
    decide(blank, fresh)
    assert chart.moving_boss_cell(9) == (500, 600)
    stale = {'policy': {'chapter': 9, 'tick': 100 + chart.MOVING_BOSS_TICKS + 1,
                        'boss_cell': {'chapter': 9, 'cell': [500, 600], 'tick': 100}}}
    decide(blank, stale)
    assert chart.moving_boss_cell(9) is None


def test_a_static_chapter_keeps_an_old_measurement():
    from docich.hanjuku_bot import decide
    blank = Frame(256, 224, bytes(256 * 224 * 3))
    state = {'policy': {'chapter': 7, 'tick': 100 + chart.MOVING_BOSS_TICKS * 3,
                        'boss_cell': {'chapter': 7, 'cell': [488, 300], 'tick': 100}}}
    decide(blank, state)
    assert chart.moving_boss_cell(7) == (488, 300)


def test_a_measurement_from_another_chapter_is_ignored():
    from docich.hanjuku_bot import decide
    blank = Frame(256, 224, bytes(256 * 224 * 3))
    state = {'policy': {'chapter': 6, 'tick': 200,
                        'boss_cell': {'chapter': 5, 'cell': [500, 600], 'tick': 100}}}
    decide(blank, state)
    assert chart.moving_boss_cell(6) is None


def test_a_chapter_with_a_measured_cell_never_takes_a_skull_estimate():
    """Chapters 1-3, 5 and 6 already have measured cells; a skull estimate may be 2 tiles off."""
    for chapter in (1, 2, 3, 5, 6):
        before = chart.castles(chapter).get(chart.boss_castle(chapter))
        assert chart.set_boss_cell(chapter, (10, 10)) is None
        assert chart.castles(chapter).get(chart.boss_castle(chapter)) == before
