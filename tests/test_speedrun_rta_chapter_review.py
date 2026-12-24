"""The spoken look back at a cleared chapter: measured, checked, delivered once."""
import json

import pytest

from docich.hanjuku_speedrun.rta import chapter_review, spool, store

START = 1_700_000_000_000
IDENTITY = {'game': 'hanjuku-speedrun', 'runtime_id': 'g2-def456', 'generation': 2, 'lease_id': 'lease-2'}


def fight(at, seconds, ally, enemy, outcome, side, before=100, left=0):
    base = {'ally': ally, 'enemy': enemy, 'chapter': 4}
    return [{**base, 'at': at, 'decision': 'battle_start', 'observed_metric': {'enemy_hp': before}},
            {**base, 'at': at + seconds, 'decision': 'battle_result', 'outcome': outcome, 'side': side,
             'observed_metric': {'enemy_hp': left}}]


@pytest.fixture
def runtime(tmp_path):
    path = tmp_path / 'runtimes' / 'g2-def456'
    path.mkdir(parents=True)
    data = store.data_dir(path)
    spooled = spool.spool_dir(path, 'a0002-g2-def456')
    spooled.mkdir(parents=True)
    rows = []
    for number in range(6):
        rows += fight(10 + number * 100, 20, 'ゼウス', 'アネモス', 'win', 'defense')
    rows += fight(700, 200, 'ヘルメス', 'ウイナッツォ', 'unclassified', 'attack', 537, 170)
    rows += fight(1000, 100, 'ジェラート', 'ウイナッツォ', 'unclassified', 'attack', 160, 5)
    rows.append({'at': 1200, 'decision': 'castle_lost_observed', 'castle': 'アルカ'})
    for number, row in enumerate(rows):
        row.update(at=START / 1000 + row['at'], decision_id=f'd{number}')
    # Half of it already rotated into the spool, overlapping with the live file.
    (spooled / 'decisions-0001.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows[:9]))
    (path / 'hanjuku_decisions.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows[6:]) + 'broken')
    trace = [{'elapsed_ms': ms, 'phase': 'month_menu' if 1_300_000 <= ms < 1_400_000 else 'map'}
             for ms in range(0, 1_800_000, 10_000)]
    (spooled / 'trace-0001.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in trace))
    timer = {'runtime_id': path.name, 'attempt_id': 'a0002-g2-def456', 'attempt_no': 2, 'started_at_ms': START,
             'splits': [{'index': 3, 'end_index': 3, 'segment_ms': 1_800_000, 'cumulative_ms': 1_800_000,
                         'verdict': 'gold', 'merged': False}]}
    spool.write_json(data / 'timer.json', timer)
    spool.write_json(path / 'hanjuku_run.json', IDENTITY)
    return path


@pytest.fixture(autouse=True)
def loaded(monkeypatch):
    monkeypatch.setattr(store, 'load_timer', lambda rt: spool.read_json(store.data_dir(rt) / 'timer.json'))
    monkeypatch.setattr(store, 'load_run', lambda rt: dict(IDENTITY))


def test_the_points_say_where_time_went_and_what_was_good_or_bad(runtime):
    told, _ = chapter_review.build(runtime, store.load_timer(runtime), 3)
    text = '\n'.join(told)
    assert told[0] == '第4話のタイムは30分で、この章の初めての記録'
    assert '戦闘が8戦で合計7分0秒、月ごとの買い物や募集が1分40秒、残りの21分' in text
    assert 'いちばん長い戦いはヘルメス対ウイナッツォで3分20秒' in text
    # The next opening read 160, so that is what the first challenge left.
    assert 'よかった点: 四季王のウイナッツォとの戦いでは、ヘルメスがHPを537から160まで削った' in text
    assert 'よかった点: 城を守る戦いは6戦して6勝' in text
    assert 'わるかった点: 城のアルカを1回失った' in text
    assert '短縮できた部分: 30秒かからずに勝った戦いが6回' in text


@pytest.mark.parametrize('best, needle', [
    (2_000_000, '縮めた'), (1_500_000, '遅い'), (1_800_000, '最速と同じ')])
def test_a_chapter_is_judged_against_other_attempts_with_or_without_a_record(runtime, best, needle):
    spool.write_json(store.data_dir(runtime) / chapter_review.FILE, {'rows': [
        {'attempt_id': 'a0001-x', 'chapter': 4, 'segment_ms': best, 'fight_ms': 1_000_000, 'month_ms': 10_000,
         'complete': True}]})
    told, _ = chapter_review.build(runtime, store.load_timer(runtime), 3)
    assert needle in told[0]
    assert any('短縮できた部分: これまでの最速の回とくらべて、戦闘の時間が' in row for row in told)
    assert any('時間のかかった部分: これまでの最速の回とくらべて、出撃' in row for row in told)


def test_missing_logs_leave_only_the_time(runtime):
    for path in spool.spool_dir(runtime, 'a0002-g2-def456').iterdir():
        path.unlink()
    told, _ = chapter_review.build(runtime, store.load_timer(runtime), 3)
    assert told == ['第4話のタイムは30分で、この章の初めての記録']


def test_a_failed_model_still_speaks_the_points_and_a_busy_queue_is_retried(runtime):
    said, waits = [], []

    def deliver(_runtime, item, **_):
        said.append(dict(item))
        return 'delivery_failed' if len(said) == 1 else 'enqueued'
    clock = iter(range(100, 200))
    status = chapter_review.review(
        runtime, 3, g=object(), generate_fn=lambda *_: 1 / 0, deliver_fn=deliver,
        clock=lambda: next(clock), sleep=waits.append)
    assert status == 'enqueued' and len(said) == 2 and waits == [10]
    assert '城のアルカを1回失いました。' in said[1]['text'] and '点: ' not in said[1]['text']
    assert said[1]['at'] > said[0]['at']
    rows = json.loads((store.data_dir(runtime) / chapter_review.FILE).read_text())['rows']
    assert [(row['chapter'], row['attempt_id']) for row in rows] == [(4, 'a0002-g2-def456')]


def test_model_text_must_stay_inside_the_points():
    told = ['第4話のタイムは30分で、この章の初めての記録', 'よかった点: 城を守る戦いは6戦して6勝']
    good = '第4話は30分で通過しました。この章では初めての記録です。' + '城を守る戦いは6戦して6勝と、落ち着いて守れました。' * 5
    assert chapter_review.text_of(json.dumps({'text': good}), told) == good
    assert chapter_review.text_of(json.dumps({'text': good.replace('30分', '25分')}), told) is None
    assert chapter_review.text_of(json.dumps({'text': good + 'アルカを倒しました。'}), told) is None
    assert chapter_review.text_of(json.dumps({'text': '短い。'}), told) is None
    assert chapter_review.text_of('not json', told) is None


def test_one_review_is_started_per_chapter(runtime, monkeypatch):
    monkeypatch.delenv('DOCICH_HANJUKU_RTA_REVIEW', raising=False)
    started, timer = [], store.load_timer(runtime)
    split = timer['splits'][0]
    popen = lambda args, **_: started.append(args)
    assert chapter_review.launch(runtime, timer, split, popen=popen)
    assert not chapter_review.launch(runtime, timer, split, popen=popen)
    assert not chapter_review.launch(runtime, timer, {**split, 'index': 5, 'merged': True}, popen=popen)
    assert len(started) == 1 and started[0][-2:] == ['--index', '3']
