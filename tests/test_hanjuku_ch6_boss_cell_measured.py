"""The chapter-6 secret base is aimed at the building anchor, at entry height.

The Y view puts the centre of the dark forest ring (the 完熟秘密基地) at pixel
(166.7, 67.5), which is the chart cell (818, 184). The only measured entry
(v449, 2026-11-05, ブリオッシュ) aimed one tile east of it, at (882, 184):
that march crossed the building from the west, so the aim only works for
western approaches (owner 2026-12-17: from the eastern castles nothing
crosses the base). X therefore sits on the building anchor: the GCGX flag
(102, 19) by the conversion that reproduces every WRAM tile read so far
(48 records) is tile (100, 18), and 8 * (tile + (3, 4)) gives X=824. Y
stays 184, the Y-view centre and the measured-entry Y: the one-step-up
corrections to 176 (2026-11-29, 2026-12-17 in #7205) came from minimap
eyeballing, and the owner watched live アルマムーン sorties pass north of
the base at Y=176 (2026-12-17: 「アルマムーンからの出撃の座標は上すぎる」),
so Y is 184 (v2066/v2067). Chapter 5 likewise keeps its WRAM X with the
owner's Y step.
"""
from docich import hanjuku_chart as chart
from docich.hanjuku_map_sources import SOURCE_BOSS_FLAGS

FOREST_CENTRE_CELL = (818, 184)
BOSS_FLAG = SOURCE_BOSS_FLAGS[6][0]


def test_the_ch6_boss_cell_is_the_building_anchor_at_entry_height():
    # X: flag -> game tile (flag - (2, 1)) -> anchor cell 8 * (tile + (3, 4)).
    anchor_x = 8 * (BOSS_FLAG[0] - 2 + 3)
    assert chart.castles(6)['ボス'] == (anchor_x, FOREST_CENTRE_CELL[1])


def test_the_forest_centre_calibration_is_unchanged():
    ox, oy = chart.WORLD_MAP_OFFSET[6]
    x, y = FOREST_CENTRE_CELL[0] / 8 + ox, FOREST_CENTRE_CELL[1] / 8 + oy
    assert abs(x - 166.7) <= 1.5 and abs(y - 67.5) <= 1.5
