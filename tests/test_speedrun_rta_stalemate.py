"""An attempt ends when its war reaches no new stage for hours (owner 2026-12-23)."""
import json
from unittest import mock

import pytest

from docich.adapters.base import AdapterError
from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun import hanjuku_run
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import Frame
from docich.hanjuku_speedrun.rta import hook, stalemate, store, timer

IDENTITY = {'game': 'hanjuku-speedrun', 'runtime_id': 'g999-abcdef01',
            'generation': 999, 'lease_id': 'lease-1'}
NORMAL = [c for c in chart.castles(2) if not chart.is_boss_castle(c) and c != chart.home_castle(2)]


def note(runtime, mem, records=(), times=1):
    reached = []
    for _ in range(times):
        reached += stalemate.note(runtime, IDENTITY, mem, list(records), at=1)
    return reached


def seen(hp, tick, name='にせヒーロー'):
    return {'monster': name, 'hp': hp, 'tick': tick}


# -- what counts as progress --------------------------------------------------

def test_only_a_new_highest_castle_count_is_progress(tmp_path):
    many = stalemate.CASTLE_CONFIRMATIONS
    assert note(tmp_path, {'chapter': 2, 'captured': []}) == ['chapter']
    assert note(tmp_path, {'chapter': 2, 'captured': NORMAL[:3]}, times=many) == ['castles']
    assert note(tmp_path, {'chapter': 2, 'captured': NORMAL[:2]}, times=many) == []
    assert note(tmp_path, {'chapter': 2, 'captured': NORMAL[:3]}, times=many) == []     # retaken
    assert note(tmp_path, {'chapter': 2, 'captured': NORMAL[3:6]}, times=many) == []    # swapped
    assert note(tmp_path, {'chapter': 2, 'captured': NORMAL[:4]}, times=many) == ['castles']


def test_a_short_misread_does_not_use_up_a_castle_stage(tmp_path):
    note(tmp_path, {'chapter': 2, 'captured': []})
    assert note(tmp_path, {'chapter': 2, 'captured': NORMAL}, times=stalemate.CASTLE_CONFIRMATIONS - 1) == []
    assert note(tmp_path, {'chapter': 2, 'captured': []}) == []
    assert note(tmp_path, {'chapter': 2, 'captured': NORMAL[:1]}, times=stalemate.CASTLE_CONFIRMATIONS) == ['castles']


def test_the_home_and_the_boss_castle_are_not_counted(tmp_path):
    note(tmp_path, {'chapter': 2})
    extra = [c for c in chart.castles(2) if c not in NORMAL]
    assert note(tmp_path, {'chapter': 2, 'captured': extra}, times=20) == []


def test_the_boss_counts_once_and_then_per_quarter_of_its_hp(tmp_path):
    # The reading the chapter starts with belongs to the chapter before.
    mem = {'chapter': 2, 'boss_hp_seen': seen(69, 5, 'クイーン')}
    assert note(tmp_path, mem, times=2) == ['chapter']
    assert note(tmp_path, {**mem, 'boss_hp_seen': seen(90, 6)}, times=2) == ['boss']
    assert note(tmp_path, {**mem, 'boss_hp_seen': seen(80, 7)}) == []
    assert note(tmp_path, {**mem, 'boss_hp_seen': seen(60, 8)}) == ['boss_hp']
    assert note(tmp_path, {**mem, 'boss_hp_seen': seen(90, 9)}) == []
    assert note(tmp_path, {**mem, 'boss_hp_seen': seen(60, 10)}) == []


@pytest.mark.parametrize('extra, record, kind', [
    ({}, {'decision': 'barrier_removed'}, 'barrier'),
    ({}, {'decision': 'situation_held', 'screen': 'barrier_removed'}, 'barrier'),
    ({'boss_defeated': 2}, {}, 'boss_defeated'),
    ({'boss_victories': {'はるおう': {}}}, {}, 'season_king'),
])
def test_one_time_stages(tmp_path, extra, record, kind):
    note(tmp_path, {'chapter': 2})
    assert note(tmp_path, {'chapter': 2, **extra}, [record], times=3) == [kind]


def test_wins_money_and_a_flickering_chapter_are_not_progress(tmp_path):
    note(tmp_path, {'chapter': 2})
    note(tmp_path, {'chapter': 3})
    for chapter in (2, 3, None, 2):
        assert note(tmp_path, {'chapter': chapter, 'gold': 9999, 'stats': {'attack_wins': 50}}) == []


# -- the clock ----------------------------------------------------------------

def test_the_clock_restarts_only_on_a_new_stage(tmp_path):
    assert stalemate.clock(tmp_path, IDENTITY, None, 5) is None
    note(tmp_path, {'chapter': 2})
    state = stalemate.clock(tmp_path, IDENTITY, None, 5)
    assert state['seconds'] == 0 and state['limit'] == stalemate.LIMIT_S
    state = stalemate.clock(tmp_path, IDENTITY, state, 7)
    assert state['seconds'] == 7
    (tmp_path / stalemate.FILE).write_text('{')         # unreadable: keep counting
    state = stalemate.clock(tmp_path, IDENTITY, state, 1)
    assert state['seconds'] == 8
    (tmp_path / stalemate.FILE).unlink()
    note(tmp_path, {'chapter': 2})
    note(tmp_path, {'chapter': 2, 'boss_defeated': 2})
    assert stalemate.clock(tmp_path, IDENTITY, state, 1)['seconds'] == 0


def test_another_runs_stages_are_ignored(tmp_path):
    note(tmp_path, {'chapter': 2})
    assert stalemate.clock(tmp_path, {**IDENTITY, 'lease_id': 'other'}, None, 5) is None


def test_the_summary_tells_how_far_the_chapter_got(tmp_path):
    clock = {'stages': 3, 'chapter': 2, 'seconds': 7300., 'limit': stalemate.LIMIT_S}
    assert stalemate.summary(tmp_path, IDENTITY, None) == {}            # no file, no clock
    assert stalemate.summary(tmp_path, IDENTITY, clock) == clock        # the clock alone
    note(tmp_path, {'chapter': 2, 'boss_defeated': 2})
    note(tmp_path, {'chapter': 2, 'captured': NORMAL[:3]}, times=stalemate.CASTLE_CONFIRMATIONS)
    out = stalemate.summary(tmp_path, IDENTITY, clock)
    assert {key: out[key] for key in clock} == clock
    assert (out['castles_best'], out['boss_defeated'], out['barrier_open']) == (3, True, False)
    assert (out['last_kinds'], out['last_at_ms']) == (['castles'], 1)
    # Another run's file is not this run's.
    assert stalemate.summary(tmp_path, {**IDENTITY, 'lease_id': 'other'}, None) == {}


def test_chapters_with_long_measured_clears_get_more_time():
    assert [c for c in range(1, 13) if stalemate.limit(c) > stalemate.LIMIT_S] == [4, 9, 10, 12]


# -- the end of the run ---------------------------------------------------------

def _frame(seed):
    return Frame(256, 224, bytes([seed]) * (256 * 224 * 3))


def _observe(runtime, phase='field', *, seconds=stalemate.LIMIT_S - .5, **extra):
    note(runtime, {'chapter': 2})
    clock = {'stages': 1, 'chapter': 2, 'seconds': seconds, 'limit': stalemate.LIMIT_S}
    (runtime / 'hanjuku_run.json').write_text(json.dumps({
        **IDENTITY, 'frame_sha256': _frame(1).digest(), 'phase': 'field', 'name_entered': True,
        'gameplay_seen': True, 'playing': True, 'observations': 5, 'observed_monotonic': 1000.,
        'observed_at': 1000., 'last_input_monotonic': 999., 'last_input_observations': 5,
        'stalemate': clock, **extra}))
    with mock.patch.object(hanjuku_run, 'classify', return_value=phase):
        return hanjuku_run.observe(runtime, IDENTITY, _frame(2), now=1001., wall=1001.)


def test_two_hours_without_a_stage_end_the_run_with_durable_proof(tmp_path):
    state = _observe(tmp_path)
    assert state['terminal_reason'] == stalemate.REASON
    assert state['terminal_evidence'] == stalemate.EVIDENCE
    assert hanjuku_run.terminal(tmp_path, IDENTITY)['terminal_reason'] == stalemate.REASON
    state['stalemate']['seconds'] = 60.
    (tmp_path / 'hanjuku_run.json').write_text(json.dumps(state))
    with pytest.raises(AdapterError):
        hanjuku_run.terminal(tmp_path, IDENTITY)


@pytest.mark.parametrize('phase, extra', [
    ('field', {'seconds': 100.}),
    ('battle', {}),
    ('dialogue', {'battle_active': True}),          # still inside the fight
    ('field', {'clear_ending_seen': True, 'clear_ending_evidence': {'month': None}}),
    ('field', {'observed_monotonic': 900.}),        # a gap is not played time
])
def test_the_run_goes_on(tmp_path, phase, extra):
    assert _observe(tmp_path, phase, **extra)['terminal_reason'] is None


def test_the_switch_turns_it_off(tmp_path, monkeypatch):
    monkeypatch.setenv(stalemate.ENV, '0')
    assert _observe(tmp_path)['terminal_reason'] is None


def test_the_hook_notes_the_stages_and_records_the_dnf(tmp_path):
    runtime = tmp_path / 'run' / 'runtimes' / IDENTITY['runtime_id']
    runtime.mkdir(parents=True)
    shot = runtime / 'latest.png'
    shot.write_bytes(b'x')

    def observe(**run):
        run = {**IDENTITY, 'gameplay_seen': True, 'phase': 'field', **run}
        (runtime / 'hanjuku_run.json').write_text(json.dumps(run))
        return hook.observe(runtime, [], {'policy': {'chapter': 1}}, {'hanjuku': run}, screenshot=shot)

    observe(gameplay_seen=False, phase='name')
    assert not (runtime / stalemate.FILE).exists()
    observe()
    assert json.loads((runtime / stalemate.FILE).read_text())['stages'] == 1
    ended = observe(terminal_reason=stalemate.REASON)
    assert (ended['status'], ended['dnf_reason']) == ('dnf', 'stalemate')
    assert store.load_attempts(runtime)[-1]['dnf_reason'] == 'stalemate'
    assert timer.DNF_REASONS[stalemate.REASON] == 'stalemate'
