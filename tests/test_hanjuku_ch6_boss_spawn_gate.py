"""Chapter 6's boss appears only after every ordinary castle is ours.

owner report 2026-11-29 (#5878 / #5865): with 11 of 12 castles held, five
generals sat camped on the not-yet-existing boss for months and no boss sortie
ever happened. The boss-camp exemption / boss_move path must stay closed until
the 完熟秘密基地 can exist.
"""
from docich.hanjuku.flows import post_month_status as post


def _mem(captured):
    return {'chapter': 6, 'month': '16-1', 'captured': list(captured)}


def test_the_boss_is_locked_until_every_ordinary_castle_is_held():
    from docich import hanjuku_chart as chart
    ordinary = [name for name in chart.castles(6)
                if name not in (chart.home_castle(6), chart.boss_castle(6))]
    assert len(ordinary) == 11
    assert post._boss_unlocked(_mem([chart.home_castle(6)] + ordinary[:-1])) is False
    assert post._boss_unlocked(_mem([chart.home_castle(6)] + ordinary)) is True


def test_a_camped_general_comes_home_before_the_boss_exists():
    from docich import hanjuku_chart as chart
    ordinary = [name for name in chart.castles(6)
                if name not in (chart.home_castle(6), chart.boss_castle(6))]
    mem = _mem([chart.home_castle(6)] + ordinary[:-1])
    status = {'location': 'camp', 'hp': 26, 'max_hp': 26, 'broken': False,
              'marker': {'castle_candidate': 'ボス'}}
    tasks = post._tasks({'キッシュ': status}, ['キッシュ'], {'キッシュ': 9},
                        boss_unlocked=post._boss_unlocked(mem), chapter=6, mem=mem)
    assert tasks == [{'kind': 'recall', 'name': 'キッシュ'}]
