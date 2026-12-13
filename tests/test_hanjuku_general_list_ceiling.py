"""docich#6072: a careful roster walk still ends at a finite press ceiling."""
from docich.hanjuku.flows import deploy
from docich.hanjuku.os_layer.readers import GENERAL_HP

from tests.test_hanjuku_general_list_scan import RosterWalk, boss_site_memory


def test_a_careful_walk_stops_at_the_press_ceiling():
    # Careful mode is exempt from the travel bound, not from a hard ceiling.
    # An anchor that never matches (OCR jitter) used to leave end unset and
    # keep pressing down forever; the raw press count now bounds it.
    names = list(GENERAL_HP)[:12]
    mem = boss_site_memory()
    walk = RosterWalk(names, wrap=False, window=8)
    walk.step(mem)

    scan = mem['general_list_scan']
    limit = deploy._scan_press_limit(mem)
    scan.update({'end': None, 'careful': True, 'travels': 0, 'presses': 4 * limit})

    walk.step(mem)
    assert mem['general_list_scan']['end'] == 'limit'
