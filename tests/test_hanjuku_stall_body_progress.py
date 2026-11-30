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
