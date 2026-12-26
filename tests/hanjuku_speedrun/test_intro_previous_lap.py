"""The corner opens with the previous lap and the personal best (2026-12-26 12:16)."""
import json

from docich.retro_corner import describe_strategy_change

BEST = {'attempt_id': 'a0002', 'attempt_no': 2, 'total_ms': 148454075}


def _lap(number, status, **over):
    return {'attempt_id': f'a{number:04d}', 'attempt_no': number, 'status': status,
            'game': 'hanjuku-speedrun', **over}


def _intro(tmp_path, laps, best=None):
    directory = tmp_path / 'speedrun/hanjuku-speedrun'
    directory.mkdir(parents=True)
    (directory / 'attempts.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in laps))
    if best:
        (directory / 'records.json').write_text(json.dumps(
            {'game': 'hanjuku-speedrun', 'schema': 1, 'pb': best}))
    return describe_strategy_change(tmp_path, 'hanjuku-speedrun')


def test_the_lap_that_was_said_to_be_missing(tmp_path):
    laps = [_lap(1, 'dnf', current_index=1, total_ms=1787941),
            _lap(2, 'finished', current_index=12, total_ms=148454075)]
    assert _intro(tmp_path, laps, BEST) == (
        '前回の第2走は全12話を41時間14分で完走し、これが自己ベストです。今回はこの記録の更新を目指します。')


def test_a_slower_clear_and_a_stopped_lap_name_the_best(tmp_path):
    slower = _lap(3, 'finished', current_index=12, total_ms=150000000)
    assert _intro(tmp_path / 'a', [slower], BEST) == (
        '前回の第3走は全12話を41時間40分で完走しました。自己ベストは41時間14分です。今回はこの記録の更新を目指します。')
    stopped = _lap(3, 'dnf', current_index=4, total_ms=40000000)
    assert _intro(tmp_path / 'b', [stopped], BEST) == (
        '前回の第3走は第5話で終わりました。自己ベストは41時間14分です。今回はこの記録の更新を目指します。')


def test_without_a_clear_nothing_is_said_to_be_missing(tmp_path):
    stopped = _lap(1, 'dnf', current_index=1, total_ms=1787941)
    assert _intro(tmp_path / 'a', [stopped]) == '前回の第1走は第2話で終わりました。今回は全12話の完走を目指します。'
    assert _intro(tmp_path / 'b', []) == '今回は全12話の完走を目指します。'
