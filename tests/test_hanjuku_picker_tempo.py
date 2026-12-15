"""Early R-picker feedback changes cadence, never the next selected castle."""
from copy import deepcopy
import hashlib
import json
from unittest.mock import patch

import pytest

from docich.hanjuku.flows import map as flow
from docich.hanjuku.os_layer.commands import menu_navigation_feedback, menu_navigation_reading, pad
from docich.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_bot import decide
from test_hanjuku_menu_cursor_tempo import entry
from test_hanjuku_picker_cycle import FIX, image, memory


def state(mem, step=8):
    reading = mem.get('_menu_navigation_feedback')
    return {'step': step, 'screen_kind': 'world_map', 'policy': mem,
            'menu_navigation_reading': {**reading, 'step': step} if reading else None}


def test_native_30_frame_cycle_keeps_the_same_six_castles_as_90_frames():
    proof = json.loads((FIX / 'ch11-recall-picker-tempo-evidence.json').read_text())
    slow, fast = proof['results']
    assert (slow['cycle_frames'], fast['cycle_frames']) == (90, 30)
    assert fast['route'] == slow['route']
    assert len(fast['route']) == 7 and fast['route'][0] == fast['route'][-1]
    assert sorted(row['castle'][0] for row in fast['route'][:-1]) == sorted(proof['owned'])
    path = FIX / proof['frame']['file']
    assert hashlib.sha256(path.read_bytes()).hexdigest() == proof['frame']['png_sha256']
    frame = read_png(path).resized()
    assert frame.digest() == proof['frame']['rgb_sha256']
    assert flow.world_cursor(frame, 11) == tuple(proof['frame']['cursor'])
    assert flow.world_flags(frame, 11) == proof['frame']['flags']


@pytest.mark.parametrize('name', ['g1190-ch11-recall-home', 'g1190-ch11-recall-gondal',
                                  'ch11-recall-picker-tempo-jansenia'])
def test_each_observed_castle_hop_gets_500ms_without_an_input_or_arrival_receipt(name):
    screen, frame = image(name)
    mem = memory()
    actions = flow.world_map_step(screen, mem, frame)
    observed = state(mem)
    before = deepcopy((observed, actions))
    assert actions == [pad('down')]
    assert entry.observation_interval_ms(observed, actions) == 250
    assert (observed, actions) == before
    assert not any(row['decision'] == 'camp_recall_requested' for row in mem['_records'])
    # A world-map picture alone does not identify the recall picker owner.
    assert menu_navigation_reading(screen) is None


def test_target_confirmation_clears_feedback():
    mem = memory()
    screen, frame = image('g1190-ch11-recall-home')
    flow.world_map_step(screen, mem, frame)
    assert mem.get('_menu_navigation_feedback')
    screen, frame = image('g1190-ch11-recall-maranma')
    actions = flow.world_map_step(screen, mem, frame)
    assert actions == [pad('a'), {'type': 'wait', 'ms': 700}, pad('a')]
    assert mem.get('_menu_navigation_feedback') is None
    assert entry.observation_interval_ms(state(mem), actions) == 250


def test_an_incomplete_following_flag_read_drops_the_previous_feedback(monkeypatch):
    screen, frame = image('g1190-ch11-recall-home')
    mem = memory()
    flow.world_map_step(screen, mem, frame)
    flags = flow.world_flags(frame, 11)
    flags.pop('ネペンテ')
    monkeypatch.setattr(flow, 'world_flags', lambda *_: flags)
    actions = flow.world_map_step(screen, mem, frame)
    # A non-cycle pick now holds proportionally to the remaining span (v1039);
    # the incomplete flag read still drops the previous fast feedback.
    assert actions == [pad('left', 56)]
    assert mem.get('_menu_navigation_feedback') is None
    assert entry.observation_interval_ms(state(mem), actions) == 250


def test_the_existing_finite_fallback_never_keeps_movement_feedback():
    screen, frame = image('g1190-ch11-recall-home')
    mem = memory()
    for _ in range(flow.PICKER_STILL_LIMIT):
        assert flow.world_map_step(screen, mem, frame) == [pad('down')]
        assert entry.observation_interval_ms(state(mem), [pad('down')]) == 250
    actions = flow.world_map_step(screen, mem, frame)
    assert actions == [pad('a'), {'type': 'wait', 'ms': 700}, pad('a')]
    assert mem.get('_menu_navigation_feedback') is None
    assert entry.observation_interval_ms(state(mem), actions) == 250


@pytest.mark.parametrize('actions', [[], [pad('a')], [pad('b')], [pad('up')],
    [pad('down'), pad('down')], [pad('down'), pad('a')], [pad('down', 3)],
    [pad('down', 12)], [{**pad('down'), 'buttons': ['down', 'a']}],
    [{**pad('down'), 'hold_ms': 100.0}]])
def test_world_map_cadence_is_fast_for_every_action(actions):
    # world_map self-reports 250 ms regardless of the picker reading, so the
    # feedback contract no longer gates this screen's cadence.
    screen, frame = image('g1190-ch11-recall-home')
    mem = memory()
    flow.world_map_step(screen, mem, frame)
    assert entry.observation_interval_ms(state(mem), actions) == 250


@pytest.mark.parametrize('change', ['old_step', 'other_kind', 'missing', 'other_menu', 'other_direction'])
def test_old_or_foreign_picker_reading_still_reads_fast_on_world_map(change):
    screen, frame = image('g1190-ch11-recall-home')
    mem = memory()
    flow.world_map_step(screen, mem, frame)
    observed = state(mem)
    if change == 'old_step': observed['step'] += 1
    elif change == 'other_kind': observed['screen_kind'] = 'map'
    elif change == 'missing': observed['menu_navigation_reading'] = None
    elif change == 'other_menu': observed['menu_navigation_reading']['menu'] = 'survey'
    else: observed['menu_navigation_reading']['directions'] = ['up', 'down']
    # world_map self-reports 250 ms; a foreign screen kind keeps normal cadence.
    expected = 250 if observed['screen_kind'] == 'world_map' else 1500
    assert entry.observation_interval_ms(observed, [pad('down')]) == expected


def test_orchestrator_stamps_then_discards_the_transient_picker_evidence():
    _, frame = image('g1190-ch11-recall-home')
    def picker(screen, mem, source): return flow.world_map_step(screen, mem, source)
    with patch('docich.hanjuku.flows.map_registration.step', return_value=None), \
         patch('docich.hanjuku.flows.post_month_status.step', return_value=None), \
         patch('docich.hanjuku.flows.arrival_status.step', return_value=None), \
         patch('docich.hanjuku.flows.house.step', side_effect=picker):
        actions, observed = decide(frame, {'step': 17, 'policy': memory()})
    assert actions == [pad('down')]
    assert observed['menu_navigation_reading']['step'] == observed['step'] == 18
    assert '_menu_navigation_feedback' not in observed['policy']
    assert entry.observation_interval_ms(observed, actions) == 250
    following = read_png(FIX / 'g745-god-dialogue-8128.png')
    _, observed = decide(following, observed)
    assert observed['menu_navigation_reading'] is None
    assert not menu_navigation_feedback(observed, actions)
    assert entry.observation_interval_ms(observed, actions) == 250


def test_chapter_change_discards_pending_picker_evidence():
    from docich.hanjuku.strategy import campaign
    screen, frame = image('g1190-ch11-recall-home')
    mem = memory()
    flow.world_map_step(screen, mem, frame)
    campaign._enter_chapter(mem, 2, reason='test')
    assert '_menu_navigation_feedback' not in mem


def test_action_plan_keeps_native_pixels_current_feedback_and_original_input(tmp_path):
    screen, frame = image('g1190-ch11-recall-home')
    mem = memory()
    actions = flow.world_map_step(screen, mem, frame)
    observed = state(mem)
    identity = {'game': 'hanjuku-hero', 'runtime_id': 'test-runtime',
                'generation': 1, 'lease_id': 'test-lease'}
    with patch('docich.hanjuku_scene.observe'), patch('docich.hanjuku_progress.record'):
        entry.persist(tmp_path, observed, [], {'hanjuku': identity}, actions=actions,
                      frame_sha256=frame.digest(), frame=frame)
    rows = [json.loads(line) for line in (tmp_path / 'hanjuku_decisions.jsonl').read_text().splitlines()]
    plan = next(row for row in rows if row['event'] == 'action_plan')
    assert plan['planned_actions'] == actions == [pad('down')]
    assert plan['observation_interval_ms'] == 250
    assert plan['menu_navigation_feedback'] == observed['menu_navigation_reading']
    assert read_png(tmp_path / 'hanjuku_frames' / plan['snapshot']).digest() == frame.digest()
