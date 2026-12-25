"""The clear of a speedrun is looked back on as a speedrun (owner 2026-12-26)."""
import json

import pytest

from docich.hanjuku_speedrun.hanjuku_commentary import CLEAR_REFLECTION_LIMIT, clear_reflection_body
from docich.hanjuku_speedrun.rta import run_review, store

SEGMENTS = [2392206, 6759328, 10657104, 19142805, 9582609, 11785691,
            7582277, 9127750, 19880621, 14107817, 14098106, 23337761]


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.delenv(store.DATA_DIR_ENV, raising=False)
    runtime = tmp_path / 'state' / 'runtimes' / 'g1841-test'
    runtime.mkdir(parents=True)
    base = {'schema': 1, 'game': store.GAME, 'runtime_id': runtime.name, 'attempt_id': 'a2',
            'attempt_no': 2, 'status': 'finished', 'total_ms': sum(SEGMENTS), 'segments_ms': SEGMENTS,
            'splits': [], 'comparison': {}}
    folder = store.data_dir(runtime)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'timer.json').write_text(json.dumps(base))
    rows = [{'attempt_id': 'a2', 'chapter': n + 1, 'complete': True, 'segment_ms': ms, 'fight_ms': ms // 2,
             'month_ms': ms // 10, 'fights': 10, 'defence': [5, 4], 'lost': [['タタール', 1]]}
            for n, ms in enumerate(SEGMENTS)]
    (folder / 'chapter_reviews.json').write_text(json.dumps({'schema': 1, 'rows': rows}, ensure_ascii=False))
    (runtime / 'hanjuku_bot.json').write_text(json.dumps(
        {'policy': {'chapter': 12, 'final_boss_form': {'form': 'ボイルド', 'hp': 29}}}))
    (runtime / 'hanjuku_decisions.jsonl').write_text(json.dumps(
        {'event': 'decision', 'decision': 'boss_battle_seeded', 'chapter': 12, 'ally': 'ラクレット'},
        ensure_ascii=False) + '\n')
    return runtime


def test_the_first_finish_tells_time_and_where_it_went(run):
    text = clear_reflection_body(run)
    assert text.startswith('半熟英雄スピードラン、全12話を完走しました。タイムは41時間14分です。')
    assert '通しで走り切ったのはこれが初めて' in text
    assert '第12話の6時間28分、第9話の5時間31分、第4話の5時間19分' in text
    assert '城を守る戦いは60戦して48勝' in text and '延べ12回' in text
    assert 'ラクレットがボイルドを倒して' in text
    assert '次に縮めたいのは第12話です' in text
    assert 'めでたし' not in text and len(text) < CLEAR_REFLECTION_LIMIT


def test_a_later_finish_is_compared_with_the_fastest(run, monkeypatch):
    old = list(SEGMENTS)
    old[8] += 3_600_000
    old[1] -= 600_000
    monkeypatch.setattr(store, 'load_attempts', lambda _runtime: [
        {'attempt_id': 'a1', 'result': 'finished', 'total_ms': sum(old), 'segments_ms': old},
        {'attempt_id': 'a0', 'result': 'dnf', 'total_ms': 5, 'segments_ms': []}])
    text = clear_reflection_body(run)
    assert 'これまでの最速を50分縮めました。' in text
    assert '第9話で、1時間早く' in text and '第2話は10分遅く' in text


def test_another_runs_timer_is_not_used(run):
    path = store.timer_path(run)
    path.write_text(json.dumps({**json.loads(path.read_text()), 'runtime_id': 'g1-other'}))
    assert run_review.compose(run) is None
