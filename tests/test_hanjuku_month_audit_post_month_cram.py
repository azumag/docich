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


def test_post_month_cram_has_a_separate_primary_label():
    assert audit._primary_signal(['monthly_scan_after_done']) == 'monthly_scan_after_done'
    assert audit.PRIMARY_LABELS['monthly_scan_after_done'] != audit.PRIMARY_LABELS['monthly_scan']


def test_no_source_signal_distinguishes_stale_garrison_cache():
    context = {'flow': {}, 'plan': {}, 'world': {
        'garrison': {'A': ['G1'], 'B': ['G2']},
        'sorties': {'I:x': {'status': 'en_route', 'general': 'G3'}},
        'country_general_count': 4,
        'located_general_count': 3,
    }}
    signals = audit._signals(context, {}, set(), {}, 0)
    assert 'no_source' in signals
    assert 'garrison_stale_possible' in signals
    assert 'garrison_confirmed_singletons' not in signals


def test_no_source_signal_marks_confirmed_singletons_when_counts_match():
    context = {'flow': {}, 'plan': {}, 'world': {
        'garrison': {'A': ['G1'], 'B': ['G2']},
        'sorties': {'I:x': {'status': 'en_route', 'general': 'G3'}},
        'country_general_count': 3,
        'located_general_count': 3,
    }}
    signals = audit._signals(context, {}, set(), {}, 0)
    assert 'garrison_confirmed_singletons' in signals
    assert 'garrison_stale_possible' not in signals


def test_world_summary_carries_country_and_located_general_counts():
    mem = {
        'world': {
            'garrison': {'A': ['G1'], 'B': ['G2']},
            'sorties': {'I:x': {'status': 'en_route', 'general': 'G3', 'tick': 1}},
        },
        'country_general_count': {'count': 4},
    }
    world = audit._summarize_world(audit._world_snapshot(mem), 10)
    assert world['country_general_count'] == 4
    assert world['located_general_count'] == 3
    assert world['unlocated_general_count'] == 1
