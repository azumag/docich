"""input_silence_owner_snapshot の記録規律を固定する（docich#7354）。"""

import time

import pytest

from docich.hanjuku.orchestrator import _note_input_silence


@pytest.fixture
def clock(monkeypatch):
    now = [10_000.0]
    monkeypatch.setattr(time, 'monotonic', lambda: now[0])
    return now


def _mem():
    return {'chapter': 3, 'tick': 100, '_records': []}


def _records(mem):
    return [r for r in mem['_records'] if r['decision'] == 'input_silence_owner_snapshot']


def test_no_record_before_the_first_threshold(clock):
    mem = _mem()
    _note_input_silence(mem, 'map', 'field', [], 0)
    clock[0] += 119.0
    _note_input_silence(mem, 'map', 'field', [], 0)
    assert not _records(mem)


def test_record_fires_once_per_threshold(clock):
    mem = _mem()
    _note_input_silence(mem, 'map', 'field', [], 0)
    clock[0] += 121.0
    _note_input_silence(mem, 'map', 'field', [], 0)
    clock[0] += 10.0
    _note_input_silence(mem, 'map', 'field', [], 0)
    records = _records(mem)
    assert len(records) == 1
    assert records[0]['observed_metric']['threshold'] == 120.0
    assert records[0]['observed_metric']['silence_seconds'] >= 120.0


def test_thresholds_escalate_to_three_records(clock):
    mem = _mem()
    _note_input_silence(mem, 'map', 'field', [], 0)
    for elapsed in (121.0, 301.0, 541.0):
        clock[0] = 10_000.0 + elapsed
        _note_input_silence(mem, 'map', 'field', [], 0)
    assert [r['observed_metric']['threshold'] for r in _records(mem)] == [120.0, 300.0, 540.0]
    # 4回目の観測では追加されない
    clock[0] += 100.0
    _note_input_silence(mem, 'map', 'field', [], 0)
    assert len(_records(mem)) == 3


def test_input_resets_and_rearms_the_episode(clock):
    mem = _mem()
    _note_input_silence(mem, 'map', 'field', [], 0)
    clock[0] += 121.0
    _note_input_silence(mem, 'map', 'field', [], 0)
    assert len(_records(mem)) == 1
    assert '_input_silence_since' in mem
    _note_input_silence(mem, 'map', 'field', ['a'], 0)
    assert '_input_silence_since' not in mem
    assert '_input_silence_reported' not in mem
    # 新しい沈黙は最初の閾値から数え直す
    clock[0] += 121.0
    _note_input_silence(mem, 'map', 'field', [], 0)
    clock[0] += 121.0
    _note_input_silence(mem, 'map', 'field', [], 0)
    assert len(_records(mem)) == 2


def test_restart_rewound_clock_reanchors(clock):
    mem = _mem()
    _note_input_silence(mem, 'map', 'field', [], 0)
    clock[0] += 121.0
    _note_input_silence(mem, 'map', 'field', [], 0)
    assert len(_records(mem)) == 1
    # 再起動で monotonic が巻き戻ると開始点を数え直す（記録は増えない）
    clock[0] = 5.0
    _note_input_silence(mem, 'map', 'field', [], 0)
    assert len(_records(mem)) == 1


def test_owner_snapshot_lists_live_bounded_wait_keys(clock):
    mem = _mem()
    mem['battle'] = {'ally_hp': 10, 'enemy_hp': 5}
    mem['sortie_launch_pending'] = {'kind': 'launch', 'probe': 'abc'}
    _note_input_silence(mem, 'map', 'field', [], 0)
    clock[0] += 121.0
    _note_input_silence(mem, 'map', 'field', [], 7)
    metric = _records(mem)[0]['observed_metric']
    assert metric['owners']['battle'] is True
    assert metric['sortie_launch_pending'] == {'kind': 'launch', 'probe': 'abc'}
    assert metric['frozen_streak'] == 7
