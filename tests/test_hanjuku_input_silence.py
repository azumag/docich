"""input_silence_owner_snapshot の記録規律を固定する（docich#7354）。"""

from docich.hanjuku.orchestrator import _note_input_silence


def _mem():
    return {'chapter': 3, 'tick': 100, '_records': []}


def _records(mem):
    return [r for r in mem['_records'] if r['decision'] == 'input_silence_owner_snapshot']


def test_no_record_before_the_first_threshold():
    mem = _mem()
    for _ in range(59):
        _note_input_silence(mem, 'map', 'field', [], 0)
    assert not _records(mem)


def test_record_fires_once_per_threshold():
    mem = _mem()
    for _ in range(70):
        _note_input_silence(mem, 'map', 'field', [], 0)
    records = _records(mem)
    assert len(records) == 1
    assert records[0]['observed_metric']['threshold'] == 60
    assert records[0]['observed_metric']['silence_observations'] == 60


def test_thresholds_escalate_to_three_records():
    mem = _mem()
    for _ in range(310):
        _note_input_silence(mem, 'map', 'field', [], 0)
    assert [r['observed_metric']['threshold'] for r in _records(mem)] == [60, 150, 300]
    for _ in range(50):
        _note_input_silence(mem, 'map', 'field', [], 0)
    assert len(_records(mem)) == 3


def test_input_resets_and_rearms_the_episode():
    mem = _mem()
    for _ in range(60):
        _note_input_silence(mem, 'map', 'field', [], 0)
    assert len(_records(mem)) == 1
    assert mem['_input_silence_count'] == 60
    _note_input_silence(mem, 'map', 'field', ['a'], 0)
    assert '_input_silence_count' not in mem
    assert '_input_silence_reported' not in mem
    # 新しい沈黙は最初の閾値から数え直す
    for _ in range(60):
        _note_input_silence(mem, 'map', 'field', [], 0)
    assert len(_records(mem)) == 2


def test_count_survives_across_restart_state():
    # 観測回数は mem に残るため、再起動で state が引き継がれても数え続ける
    mem = _mem()
    for _ in range(59):
        _note_input_silence(mem, 'map', 'field', [], 0)
    assert mem['_input_silence_count'] == 59
    _note_input_silence(mem, 'map', 'field', [], 0)
    assert len(_records(mem)) == 1


def test_owner_snapshot_lists_live_bounded_wait_keys():
    mem = _mem()
    mem['battle'] = {'ally_hp': 10, 'enemy_hp': 5}
    mem['orphan_battle_menu'] = {'identity': {'runtime_id': 'g1740'}, 'attempts': 2}
    mem['sortie_launch_pending'] = {'kind': 'launch', 'probe': 'abc'}
    for _ in range(60):
        _note_input_silence(mem, 'map', 'field', [], 7)
    metric = _records(mem)[0]['observed_metric']
    assert metric['owners']['battle'] is True
    assert metric['owners']['orphan_battle_menu'] == {'attempts': 2}
    assert metric['sortie_launch_pending'] == {'kind': 'launch', 'probe': 'abc'}
    assert metric['frozen_streak'] == 7


def test_no_wall_clock_in_state():
    # cached/uncached 再現性のため state に wall-clock 由来の値を残さない
    mem = _mem()
    for _ in range(60):
        _note_input_silence(mem, 'map', 'field', [], 0)
    assert type(mem['_input_silence_count']) is int
    metric = _records(mem)[0]['observed_metric']
    assert 'silence_seconds' not in metric
    assert '_input_silence_since' not in mem
