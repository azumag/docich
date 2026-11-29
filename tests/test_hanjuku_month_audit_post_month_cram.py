"""owner 2026-11-29 (#5872): 月次処理が当月内に完了した月は「占有」と書かない。"""
from docich.hanjuku import month_audit as audit


def _context(flow=None):
    return {'flow': flow or {}, 'world': {}, 'plan': {}}


def test_a_completed_month_reports_the_post_month_cram_not_occupation():
    signals = audit._signals(_context(), {'post_month_status': 3, 'month_done': 1},
                             set(), {}, 0)
    assert 'monthly_scan_after_done' in signals
    assert 'monthly_scan_hold' not in signals


def test_a_month_that_never_finished_still_reports_occupation():
    signals = audit._signals(_context(), {'post_month_status': 3}, set(), {}, 0)
    assert 'monthly_scan_hold' in signals


def test_both_signals_share_the_monthly_scan_primary():
    assert audit._primary_signal(['monthly_scan_after_done']) == 'monthly_scan'
