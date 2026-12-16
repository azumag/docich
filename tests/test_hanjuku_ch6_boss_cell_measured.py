"""The chapter-6 secret base is aimed at the tile that actually admitted an army.

The Y view puts the centre of the dark forest ring (the 完熟秘密基地) at pixel
(166.7, 67.5), which is the chart cell (818, 184). Armies aimed there never
entered. The only measured entry (v449, 2026-11-05, ブリオッシュ) used the
candidate one tile east, so X is 882. Y keeps the owner's one-step-up
correction (184 -> 176, 8 chart units): the cell sat slightly below the
march dot on the minimap, first reported 2026-11-29 and re-reported
2026-12-17 after the (882, 184) re-basing dropped that step.
"""
from docich import hanjuku_chart as chart

FOREST_CENTRE_CELL = (818, 184)


def test_the_ch6_boss_cell_is_the_tile_that_admitted_the_army():
    # One 8 px tile east of the measured forest centre, one step (8 chart
    # units) north of it.
    assert chart.castles(6)['ボス'] == (FOREST_CENTRE_CELL[0] + 64, FOREST_CENTRE_CELL[1] - 8)


def test_the_forest_centre_calibration_is_unchanged():
    ox, oy = chart.WORLD_MAP_OFFSET[6]
    x, y = FOREST_CENTRE_CELL[0] / 8 + ox, FOREST_CENTRE_CELL[1] / 8 + oy
    assert abs(x - 166.7) <= 1.5 and abs(y - 67.5) <= 1.5
