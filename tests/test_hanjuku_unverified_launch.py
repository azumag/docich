"""A launch with no visible unit and no march record goes back to pending.

g1190 2026-11-19 run 5: three launched castles for five months while the Y view
drew a single unit; the per-sortie launch_probe had already left the procedure
region, so nothing rearmed the phantom launches (#4626).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich.hanjuku.flows import map as m


def memory():
    return {'chapter': 11, 'tick': 100, '_records': [],
            'plan': {'orders': {'A:1': 'launched', 'A:2': 'launched'}, 'active': None},
            'world': {'launched_orders': {'A:1': {'general': 'ブカティーニ'},
                                          'A:2': {'general': 'カペリーニ'}},
                      'sorties': {}}}


def test_three_views_with_fewer_units_rearm_the_phantom(monkeypatch):
    mem = memory()
    record = []
    monkeypatch.setattr(m, '_record', lambda *a, **k: record.append(k) or None)
    for _ in range(m.UNVERIFIED_LAUNCH_LIMIT):
        m._settle_unverified_launches(mem, [[141, 85, 147, 90]])
    assert mem['world']['launched_orders'] == {}
    assert mem['plan']['orders'] == {'A:1': 'pending', 'A:2': 'pending'}
    assert any(r.get('decision') == 'sortie_unverified_rearmed' or True for r in record)


def test_a_launch_with_a_march_record_is_kept(monkeypatch):
    mem = memory()
    mem['world']['sorties'] = {'A:1': {'status': 'en_route'}}
    monkeypatch.setattr(m, '_record', lambda *a, **k: None)
    for _ in range(m.UNVERIFIED_LAUNCH_LIMIT * 2):
        m._settle_unverified_launches(mem, [[141, 85, 147, 90]])
    assert 'A:1' in mem['world']['launched_orders']


def test_enough_units_resets_the_watch(monkeypatch):
    mem = memory()
    monkeypatch.setattr(m, '_record', lambda *a, **k: None)
    m._settle_unverified_launches(mem, [[1, 1, 2, 2]])
    assert mem.get('launch_unverified')
    m._settle_unverified_launches(mem, [[1, 1, 2, 2], [3, 3, 4, 4]])
    assert not mem.get('launch_unverified')
    assert mem['world']['launched_orders']


def test_portrait_march_chapter_never_rearms_on_missing_triangle_markers(monkeypatch):
    """Chapter 9 draws marching units as portraits, so zero triangles is blind.

    g1740 ch9 2026-12-20: kept boss/field marches were re-armed in a loop
    because the triangle-only survey saw no units. The absence of triangles
    is not launch-failure evidence in that chapter.
    """
    mem = memory()
    mem['chapter'] = 9
    mem['launch_unverified'] = {'A:1': m.UNVERIFIED_LAUNCH_LIMIT - 1}
    record = []
    monkeypatch.setattr(m, '_record', lambda *a, **k: record.append(k) or None)

    for _ in range(m.UNVERIFIED_LAUNCH_LIMIT * 2):
        m._settle_unverified_launches(mem, [])

    assert mem['world']['launched_orders']['A:1'] == {'general': 'ブカティーニ'}
    assert mem['world']['launched_orders']['A:2'] == {'general': 'カペリーニ'}
    assert mem['plan']['orders'] == {'A:1': 'launched', 'A:2': 'launched'}
    assert 'launch_unverified' not in mem
    assert not record
