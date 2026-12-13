"""owner 2026-11-29 (#5872): 合法出撃源ゼロが確定できる月は no_source を primary にする。"""
from docich.hanjuku import month_audit as audit


def test_no_source_beats_monthly_scan_hold():
    assert audit._primary_signal(['monthly_scan_hold', 'no_source']) == 'no_source'


def test_monthly_scan_hold_alone_still_wins():
    assert audit._primary_signal(['monthly_scan_hold']) == 'monthly_scan'


def test_earlier_signals_still_outrank_no_source():
    assert audit._primary_signal(['camp_recall_failed', 'no_source']) == 'camp_recall_failed'
