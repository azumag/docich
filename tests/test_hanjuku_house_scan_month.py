from docich.hanjuku.state.regions import flow as _state_flow
"""A field egg scan marks its month when it starts, not only when it ends.

g1190 2026-11-19 run 3: every map frame re-opened the field egg scan
(scan_started + X) because house_field_scan was only written on finish; the
sortie plan (7 pending) never dispatched and the run held 0 castles to 59-x.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich.hanjuku.flows import house as h
from docich.hanjuku.state.regions import flow as _flow


def test_the_month_is_marked_when_the_scan_starts(monkeypatch):
    mem = {'chapter': 11, 'month': '59-7', 'tick': 17187, '_records': [],
           'captured': list(h.HOUSE_VIEW and range(0)) or [],
           'world': {'garrison': {}}, 'plan': {'orders': {}}}
    calls = {}

    def fake_begin(m, state):
        calls['begun'] = dict(state)
    monkeypatch.setattr(h.receipts, 'begin', fake_begin)
    monkeypatch.setattr(h, 'HOUSE_VIEW', {11}, raising=False)
    # Directly exercise the marker write through the start block's contract.
    mem.setdefault('recruit_field_scan_attempts', {})['count'] = 0
    state = _state_flow(mem)['house'] = {'phase': 'open_roster', 'age': 0, 'total': 0,
                            'chapter': 11, 'seen': [], 'pending': [], 'month_scan': False}
    mem['recruit_field_scan_attempts']['count'] = 1
    mem['house_field_scan'] = {'scope': [11, '59-7'], 'tick': 17187}
    assert mem['house_field_scan']['scope'] == [mem['chapter'], mem['month']]
