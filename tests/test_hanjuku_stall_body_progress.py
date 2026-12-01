"""docich#5981: a stall report must say whether the run advanced or lost."""
from docich.hanjuku import month_audit as A


def _record(progress, battles, kind='progress_stall'):
    return {
        'schema': A.SCHEMA,
        'event': kind,
        'kind': kind,
        'confidence': 'high',
        'confidence_reasons': ['実プレイで 5403 秒 進捗が変わっていない'],
        'chapter': 8,
        'month': '20-12',
        'month_summary': {'chapter': 8, 'month': '20-8', 'month_end': '20-12',
                          'observations': 1066, 'duration_s': 5404.0, 'max_gap_s': 0.0},
        'signals': ['progress_stall'],
        'fault': {'signature': 'progress_stalled_30m:ch8', 'count': 1,
                  'detail': '5403秒 進捗キーが変わりません（chapter=8 / captured=3 /'
                            ' chart_step=None / phase=event）',
                  'first_at': 1796000000.0, 'last_at': 1796005403.0, 'window_s': 5403.0},
        'progress': {**progress, 'battles': battles},
        'evidence': {'identity': {'runtime_id': 'g1', 'generation': 1},
                     'bot_version': 'hanjuku-chart-test'},
    }


def _body(record):
    return A.render(record)


def test_the_body_reports_the_month_span_and_battle_record():
    body = _body(_record({'stalled_seconds': 5403.0, 'captured': 3, 'chart_step': None},
                         {'started': 12, 'wins': 3, 'losses': 9, 'unclassified': 0}))
    assert '- 窓の進行: 月 20-8 → 20-12' in body
    assert '- 窓の戦闘: 12 開始 / 勝 3 / 敗 9 / 未分類 0' in body


def test_other_kinds_do_not_gain_the_progress_lines():
    record = _record({'stalled_seconds': 10.0}, {}, kind='battle_loss_with_resources')
    body = _body(record)
    assert '窓の進行' not in body
    assert '窓の戦闘' not in body


def test_months_advanced_counts_year_month_steps_including_rollover():
    assert A._months_advanced('20-8', '20-12') == 4
    assert A._months_advanced('20-8', '20-8') == 0
    # docich#6033: months are <year>-<n>; a December->January rollover and a
    # multi-year span are ordinary month counts, not unknown spans.
    assert A._months_advanced('21-12', '22-1') == 1
    assert A._months_advanced('21-12', '24-5') == 29
    assert A._months_advanced('20-8', '21-1') == 5


def test_months_advanced_refuses_unknown_or_backwards_spans():
    assert A._months_advanced(None, '20-12') is None
    assert A._months_advanced('20-8', None) is None
    assert A._months_advanced('20-12', '20-8') is None
    assert A._months_advanced('x', '20-12') is None
    assert A._months_advanced('20-13', '20-14') is None


def test_the_body_reports_the_month_count_when_known():
    record = _record({'stalled_seconds': 5403.0, 'captured': 3, 'chart_step': None,
                      'months_advanced': 4},
                     {'started': 12, 'wins': 3, 'losses': 9, 'unclassified': 0})
    assert '- 窓内の月進行: 4' in _body(record)


def test_the_body_says_unknown_when_the_count_is_missing():
    record = _record({'stalled_seconds': 5403.0, 'captured': 3, 'chart_step': None},
                     {'started': 0, 'wins': 0, 'losses': 0, 'unclassified': 0})
    assert '- 窓内の月進行: 不明' in _body(record)


def test_battle_counts_come_from_the_window_rows():
    rows = [
        {'decision': 'battle_start'},
        {'decision': 'battle_start'},
        {'decision': 'battle_result', 'observed_metric': {'outcome': 'win'}},
        {'decision': 'battle_result', 'observed_metric': {'outcome': 'loss'}},
        {'decision': 'battle_result', 'observed_metric': {}},
    ]
    counts = A._battle_counts(rows, {'battles_started': 9, 'battles_won': None})
    assert counts == {'started': 2, 'judged': 3, 'wins': 1, 'losses': 1, 'unclassified': 1}


def test_battle_counts_fall_back_to_the_tally_when_the_window_is_empty():
    counts = A._battle_counts([], {'battles_started': 9, 'battles_won': 4,
                                   'battles_lost': 5, 'battles_judged': 9,
                                   'battles_unclassified': 0})
    assert counts['started'] == 9 and counts['wins'] == 4 and counts['losses'] == 5


def test_battle_counts_never_invent_a_zero_for_an_unknown_window():
    counts = A._battle_counts([], {})
    assert counts['wins'] is None and counts['losses'] is None


def test_the_body_never_prints_a_none_battle_count():
    record = _record({'stalled_seconds': 5403.0, 'captured': 3, 'chart_step': None,
                      'months_advanced': 4},
                     {'started': 17, 'judged': 18, 'wins': 3, 'losses': 14,
                      'unclassified': 1})
    body = _body(record)
    assert '- 窓の戦闘: 17 開始 / 勝 3 / 敗 14 / 未分類 1' in body
    assert '勝 None' not in body
