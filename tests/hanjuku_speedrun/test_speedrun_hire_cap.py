"""Spare cash no longer fills the roster to 32 (g1841 2-9, 2026-12-24)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.strategy import economy, rta_chart


@pytest.mark.parametrize('chapter,wanted,target', [(3, 32, 12), (3, 7, 7), (3, None, None), (12, 32, 32)])
def test_the_speedrun_hires_no_more_than_it_fights_with(monkeypatch, chapter, wanted, target):
    monkeypatch.setenv(rta_chart.ENV, '1')
    monkeypatch.setattr(economy, '_uncapped_recruit_target', lambda mem: wanted)
    assert economy._recruit_target({'chapter': chapter}) == target


def test_a_full_speedrun_roster_does_not_hire_for_soldiers(monkeypatch):
    monkeypatch.setenv(rta_chart.ENV, '1')
    monkeypatch.setattr(economy, '_uncapped_recruit_target', lambda mem: 32)
    monkeypatch.setattr(economy, '_recruit_headcount', lambda mem: (12, True, []))
    mem = {'chapter': 3, 'gold': 2000, 'soldiers_seen': 10, '_records': []}
    shop = {'key': '2-9', 'recruit': 'check'}
    assert economy._stop_unneeded_recruit(mem, shop)
    assert shop['recruit'] == 'not_needed'
