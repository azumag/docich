"""The chapter-6 secret base is aimed at the tile that actually admitted an army.

The Y view puts the centre of the dark forest ring (the 完熟秘密基地) at pixel
(166.7, 67.5), which is the chart cell (818, 184). Armies aimed there never
entered. The only measured entry (v449, 2026-11-05, ブリオッシュ) used the
candidate one tile east, so the cell is (882, 184).
"""
from docich import hanjuku_chart as chart

FOREST_CENTRE_CELL = (818, 184)


def test_the_ch6_boss_cell_is_the_tile_that_admitted_the_army():
    # One 8 px tile = 64 chart units east of the measured forest centre.
    assert chart.castles(6)['ボス'] == (FOREST_CENTRE_CELL[0] + 64, FOREST_CENTRE_CELL[1])


def test_the_forest_centre_calibration_is_unchanged():
    ox, oy = chart.WORLD_MAP_OFFSET[6]
    x, y = FOREST_CENTRE_CELL[0] / 8 + ox, FOREST_CENTRE_CELL[1] / 8 + oy
    assert abs(x - 166.7) <= 1.5 and abs(y - 67.5) <= 1.5


def test_the_measured_ch6_cell_takes_no_probe_or_skull_override():
    cell = chart.castles(6)['ボス']
    assert 6 not in chart.BOSS_PROBE_CHAPTERS and 6 not in chart.BOSS_CELL_PROBES
    assert chart.boss_probe_cell(6, 'ボス', 0) == cell
    assert chart.boss_probe_cell(6, 'ボス', 5) == cell
    assert 6 not in chart.MOVEABLE_BOSS_CELL_CHAPTERS

    chart.DYNAMIC_BOSS_CELLS[6] = (cell[0] - 64, cell[1] - 16)
    try:
        assert chart.set_boss_cell(6, (cell[0] - 64, cell[1] - 16)) is None
        assert 6 not in chart.DYNAMIC_BOSS_CELLS
        assert chart.castles(6)['ボス'] == cell
    finally:
        chart.DYNAMIC_BOSS_CELLS.pop(6, None)
