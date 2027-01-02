import json
import os
from dataclasses import replace
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
import sys
import uuid
import pytest
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from docich.config import load_global
from docich.paper_corner import PaperCornerManager


def setup(tmp_path):
    cfg=tmp_path/'config.toml'
    cfg.write_text(f'''[paths]
state_dir = "run"
[trading]
paper_worker_enabled = true
notifications_enabled = true
notification_speech_enabled = true
[webui]
soren_root = "{tmp_path}/soren"
[paper_corner]
enabled = true
start_hour = 22
''')
    return load_global(tmp_path,cfg)


class FakeResult:
    def __init__(self, status='succeeded', detail=None, error_code=None):
        self.status = status
        self.detail = detail
        self.error_code = error_code


class FakeCoordinator:
    def __init__(self, active=None):
        self.calls = []
        self.active_game = active

    def start(self, game):
        self.calls.append(('start', game))
        self.active_game = game
        return FakeResult()

    def switch(self, game):
        self.calls.append(('switch', game))
        self.active_game = game
        return FakeResult()

    def stop(self):
        self.calls.append(('stop', None))
        self.active_game = None
        return FakeResult()


def manager(g, **kwargs):
    kwargs.setdefault('coordinator', FakeCoordinator())
    return PaperCornerManager(g, **kwargs)


def _chain_config(tmp_path, *, script='@direct_default', direct_script='@direct_default',
                  improve='@direct_default', improve_direct='@direct_default'):
    chain = 'amd-api:DeepSeek-V4.1-Flash,cloudflare-api:meta/muse-ember-1.1'
    cfg = tmp_path / 'config.toml'
    cfg.write_text(f'''[paths]
state_dir = "run"
[trading]
paper_worker_enabled = true
notifications_enabled = true
notification_speech_enabled = true
[webui]
soren_root = "{tmp_path}/soren"
[llm.chains]
direct_default = "{chain}"
[paper_corner]
enabled = true
start_hour = 22
script_agents = "{script}"
direct_script_agents = "{direct_script}"
improve_agents = "{improve}"
improve_direct_agents = "{improve_direct}"
''')
    return load_global(tmp_path, cfg), chain


def test_paper_agents_resolve_direct_default_presets(tmp_path):
    from docich.trading.cli import _paper_corner_improve_agents

    g, chain = _chain_config(tmp_path)
    mgr = manager(g)
    assert mgr.script_agents == chain
    assert mgr.direct_script_agents == chain
    assert mgr.improve_agents == chain
    assert _paper_corner_improve_agents(g) == chain


def test_paper_agents_reject_unknown_presets_fail_closed(tmp_path, monkeypatch):
    from docich.trading.cli import _paper_corner_improve_agents

    g, _chain = _chain_config(tmp_path, script='@missing', direct_script='@missing',
                              improve='@missing', improve_direct='@missing')
    mgr = manager(g)
    assert mgr.script_agents == ''
    assert mgr.direct_script_agents == ''
    assert mgr.improve_agents == ''
    assert _paper_corner_improve_agents(g) == ''

    monkeypatch.setenv('DOCICH_PAPER_SCRIPT_DIRECT_ENABLED', '1')
    assert mgr._script_agents_for_dispatch() == ''


def test_improve_direct_unknown_preset_is_fail_closed(tmp_path, monkeypatch):
    from docich.trading.cli import TradingCliError, _paper_corner_improve_agents

    g, _chain = _chain_config(tmp_path, improve_direct='@missing')
    monkeypatch.setenv('DOCICH_PAPER_IMPROVE_DIRECT_ENABLED', '1')
    with pytest.raises(TradingCliError, match='improve_direct_agents is required'):
        _paper_corner_improve_agents(g)


@pytest.mark.parametrize('manual', [False, True])
@pytest.mark.parametrize('busy', [None, 'writer', 'switch'])
def test_terminal_failure_reconciliation_holds_both_ownership_guards(tmp_path, monkeypatch, manual, busy):
    import fcntl
    from docich.game_switch import CanonicalStateStore
    from docich.paper_corner_manual import ManualPaperCornerManager

    g = setup(tmp_path)
    mgr = (ManualPaperCornerManager if manual else PaperCornerManager)(g)
    original = {'status': 'failed', 'previous_game': 'sorengame', 'completed_at': 100,
                'last_error': 'original restore failure'}
    mgr.save(original)
    original_bytes = mgr.path.read_bytes()
    canonical = {'phase': 'ready', 'active': {'game': 'sorengame'}}
    monkeypatch.setattr(CanonicalStateStore, 'load', lambda self: (canonical, False))
    if busy == 'writer':
        mgr.tick_guard_path.parent.mkdir(parents=True, exist_ok=True)
        with mgr.tick_guard_path.open('a') as guard:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
            assert mgr.reconcile_terminal_failure() == 'already-running'
            assert mgr.path.read_bytes() == original_bytes
    elif busy == 'switch':
        with mgr.store.lock(exclusive=True):
            assert mgr.reconcile_terminal_failure() == 'switch-busy'
            assert mgr.path.read_bytes() == original_bytes

    assert mgr.reconcile_terminal_failure() == 'reconciled'
    assert json.loads(mgr.path.read_text()) == {**original, 'status': 'completed'}
    canonical['active']['game'] = 'moon-buggy'
    assert mgr.reconcile_terminal_failure() == 'unchanged'
    assert json.loads(mgr.path.read_text()) == {**original, 'status': 'completed'}


def test_released_prestart_paper_owner_allows_later_rotation(tmp_path, monkeypatch):
    g = setup(tmp_path)
    mgr = manager(g)
    old_request = str(uuid.uuid4())
    mgr.save({'status': 'starting', 'rotation_request_id': old_request,
              'previous_game': 'sorengame', 'requested_at': 100})
    canonical = {'phase': 'ready', 'active': {
        'game': 'sorengame', 'runtime_id': 'base', 'lease_id': 'lease', 'generation': 1}}
    monkeypatch.setattr(mgr.store.canonical, 'load', lambda: (canonical, False))

    assert mgr.settle_released_failure(old_request) is True
    saved = json.loads(mgr.path.read_text())
    assert saved['status'] == 'interrupted'
    assert saved['rotation_request_id'] == old_request
    assert saved['end_reason'] == 'released-failure-before-start'

    seen = []
    monkeypatch.setattr(mgr, '_start_locked', lambda **kwargs: seen.append(kwargs) or 'completed')
    new_request = str(uuid.uuid4())
    assert mgr.run_rotation(new_request) == 'completed'
    assert seen == [{'rotation_request_id': new_request}]


def test_released_prestart_paper_owner_clears_the_old_stop_marker(tmp_path, monkeypatch):
    """旧要求の durable stop marker を settle が残さず、新要求へ持ち越さない。

    stop_manual は starting の owner に marker を付ける。marker が残ったまま
    settle して新しい要求を始めると、Paper の _run_locked が同じ marker を読んで
    開始直後に restore へ進む (旧要求の停止が新要求へ持ち越される)。
    """
    from docich.corner_rotation import (STOP_REQUEST_DIR,
                                        CornerRotationManager,
                                        rotation_stop_requested,
                                        stop_manual)

    g = setup(tmp_path)
    mgr = manager(g)
    old_request = str(uuid.uuid4())
    mgr.save({'status': 'starting', 'rotation_request_id': old_request,
              'previous_game': 'sorengame', 'requested_at': 100})
    marker = Path(g.state_dir) / STOP_REQUEST_DIR / mgr.path.name

    # producer: 稼働中の rotation が共通 lock を持つ間、starting owner への
    # stop は直接実行ではなく durable marker になる。
    rotation = CornerRotationManager(g)
    with rotation.locked() as acquired:
        assert acquired is True
        assert stop_manual(g, mgr, lambda: 'direct') == 'queued'
    assert rotation_stop_requested(g, mgr.path) is True
    assert marker.exists()

    canonical = {'phase': 'ready', 'active': {
        'game': 'sorengame', 'runtime_id': 'base', 'lease_id': 'lease', 'generation': 1}}
    monkeypatch.setattr(mgr.store.canonical, 'load', lambda: (canonical, False))

    assert mgr.settle_released_failure(old_request) is True
    saved = json.loads(mgr.path.read_text())
    assert saved['status'] == 'interrupted'
    assert saved['rotation_request_id'] == old_request
    assert saved['end_reason'] == 'released-failure-before-start'

    # reader: 旧要求の停止は新 owner へ持ち越されない。
    assert rotation_stop_requested(g, mgr.path) is False
    assert not marker.exists()

    seen = []
    monkeypatch.setattr(mgr, '_start_locked', lambda **kwargs: seen.append(kwargs) or 'completed')
    new_request = str(uuid.uuid4())
    assert mgr.run_rotation(new_request) == 'completed'
    assert seen == [{'rotation_request_id': new_request}]
    assert rotation_stop_requested(g, mgr.path) is False


def test_refused_released_prestart_paper_owner_keeps_the_stop_marker(tmp_path, monkeypatch):
    """slot 解放を証明できない settle は marker を消さない (fail-closed)。"""
    from docich.corner_rotation import (CornerRotationManager, STOP_REQUEST_DIR,
                                        rotation_stop_requested, stop_manual)

    g = setup(tmp_path)
    mgr = manager(g)
    old_request = str(uuid.uuid4())
    mgr.save({'status': 'starting', 'rotation_request_id': old_request,
              'previous_game': 'sorengame', 'requested_at': 100})
    marker = Path(g.state_dir) / STOP_REQUEST_DIR / mgr.path.name
    rotation = CornerRotationManager(g)
    with rotation.locked() as acquired:
        assert acquired is True
        assert stop_manual(g, mgr, lambda: 'direct') == 'queued'
    assert marker.exists()

    canonical = {'phase': 'ready', 'active': {
        'game': 'paper-view', 'runtime_id': 'paper', 'lease_id': 'lease', 'generation': 2}}
    monkeypatch.setattr(mgr.store.canonical, 'load', lambda: (canonical, False))

    assert mgr.settle_released_failure(old_request) is False
    assert json.loads(mgr.path.read_text())['status'] == 'starting'
    assert rotation_stop_requested(g, mgr.path) is True
    assert marker.exists()


def test_released_prestart_paper_owner_rejects_unproven_slot(tmp_path, monkeypatch):
    g = setup(tmp_path)
    mgr = manager(g)
    old_request = str(uuid.uuid4())
    mgr.save({'status': 'starting', 'rotation_request_id': old_request,
              'previous_game': 'sorengame', 'requested_at': 100})
    canonical = {'phase': 'ready', 'active': {
        'game': 'paper-view', 'runtime_id': 'paper', 'lease_id': 'lease', 'generation': 2}}
    monkeypatch.setattr(mgr.store.canonical, 'load', lambda: (canonical, False))

    assert mgr.settle_released_failure(str(uuid.uuid4())) is False
    assert mgr.settle_released_failure(old_request) is False
    canonical['active'] = {
        'game': 'sorengame', 'runtime_id': 'base', 'lease_id': 'lease', 'generation': 3}
    canonical['phase'] = 'draining'
    assert mgr.settle_released_failure(old_request) is False
    canonical['phase'] = 'ready'
    with mgr.store.lock(exclusive=True):
        assert mgr.settle_released_failure(old_request) is False
    monkeypatch.setattr(mgr.store.receipts, 'load',
                        lambda _request_id: {'status': 'accepted'})
    assert mgr.settle_released_failure(old_request) is False
    assert json.loads(mgr.path.read_text())['status'] == 'starting'


def test_delayed_boundary_runs_all_nine_narrations(tmp_path):
    g=setup(tmp_path)
    now=[datetime(2026,9,8,22,tzinfo=ZoneInfo('Asia/Tokyo')).timestamp()]
    due=now[0]; output=[]; voice=[]
    state=tmp_path/'soren/tmp/state'
    state.mkdir(parents=True, exist_ok=True)
    # An in-flight prediction is what the boundary must confirm.
    (state/'prediction_worker.pid').write_text(str(os.getpid()))
    (state/'current_prediction.json').write_text(json.dumps({'prediction_id':'p1','outcome_ids':['o1','o2'],'created_at':1}))
    def sleep(seconds):
        if now[0] == due:
            now[0]+=35*60
            (state/'corner_boundary_prediction.json').write_text(json.dumps({'completed_at':now[0]}))
        else: now[0]+=seconds
    mgr=manager(g,clock=lambda:now[0],sleep=sleep,overlay=lambda g,p:output.append(p),speech=lambda g,t,**kw:voice.append(kw))
    assert mgr.tick() == 'completed'
    saved=json.loads(mgr.path.read_text())
    assert saved['status']=='completed'
    assert saved['end_reason']=='all-slots-drained'
    assert saved['started_at']==due+2100
    # opening + nine finite fallback segments + end are speech-only while the
    # fullscreen dashboard is on air.
    assert len(output)==0 and len(voice)==11
    delivered={key for key in saved['reports'] if key.startswith('script:')}
    assert delivered=={f'script:{i}' for i in range(1,10)}
    assert all(saved['reports'][key]['source']=='fallback' and saved['reports'][key]['drained']
               for key in delivered)
    assert all(str(kw.get('event_id', '')).startswith('paper-corner:') for kw in voice)
    assert '切り替えました' in saved['reports']['opening']['text']
    assert saved['reports']['opening']['text'].startswith('PAPER・暗号資産コーナーです。')
    assert '模擬売買コーナー' not in saved['reports']['opening']['text']
    assert json.loads(mgr.presentation.read_text())['mode']=='compact'
    assert mgr.tick()=='not-due'


def test_stale_waiting_request_is_not_fired_late(tmp_path):
    g=setup(tmp_path)
    now=[datetime(2026,9,9,0,30,tzinfo=ZoneInfo('Asia/Tokyo')).timestamp()]
    coord=FakeCoordinator(active='sorengame')
    mgr=manager(g,clock=lambda:now[0],sleep=lambda s:None,
                overlay=lambda g,p:None,speech=lambda g,t,**k:None,coordinator=coord)
    mgr.save({'status':'waiting','date':'2026-09-08','requested_at':now[0]-86400})
    assert mgr.tick()=='expired'
    assert coord.calls==[]
    assert json.loads(mgr.path.read_text())['status']=='idle'


def test_switch_notice_announced_when_displacing_game(tmp_path):
    g=setup(tmp_path)
    now=[datetime(2026,9,8,22,tzinfo=ZoneInfo('Asia/Tokyo')).timestamp()]
    due=now[0]
    coord=FakeCoordinator(active='sorengame')

    def sleep(seconds):
        if now[0] == due:
            now[0]+=35*60
            state=tmp_path/'soren/tmp/state'
            state.mkdir(parents=True, exist_ok=True)
            (state/'corner_boundary_prediction.json').write_text(json.dumps({'completed_at':now[0]}))
        else:
            now[0]+=seconds

    mgr=manager(g,clock=lambda:now[0],sleep=sleep,
                overlay=lambda g,p:None,speech=lambda g,t,**kw:None,
                coordinator=coord)
    mgr._wait_for_speech=lambda state: True
    seen={'n':0}

    def _active():
        seen['n']+=1
        return 'sorengame' if seen['n'] == 1 else 'paper-view'

    mgr._active_game=_active
    assert mgr.tick() == 'completed'
    state=json.loads(mgr.path.read_text())
    assert '試合終了後に画面を切り替えます' in state['reports']['switch-notice']['text']
    assert '切り替えました' in state['reports']['opening']['text']


def test_stream_category_follows_paper_view_and_restored_game(tmp_path):
    g = setup(tmp_path)
    now = [1000.0]
    events = []

    class RecordingCoordinator(FakeCoordinator):
        def switch(self, game):
            events.append(f'switch:{game}')
            return super().switch(game)

    coord = RecordingCoordinator(active='sorengame')
    mgr = manager(
        g,
        clock=lambda: now[0],
        sleep=lambda seconds: now.__setitem__(0, now[0] + seconds),
        overlay=lambda g, p: None,
        speech=lambda g, t, **kw: None,
        coordinator=coord,
        stream_paper=lambda: events.append('announce:paper'),
        stream_game=lambda game: events.append(f'announce:{game}'),
    )
    mgr._active_game = lambda: coord.active_game
    mgr._next_narration_item = lambda state, index: {'key': f'script:{index}', 'text': '本文', 'source': 'fallback'}

    assert mgr._run_locked({
        'status': 'starting',
        'date': '2026-09-08',
        'previous_game': 'sorengame',
        'reports': {},
        'narration_schema': 3,
    }) == 'completed'
    assert events == [
        'switch:paper-view',
        'announce:paper',
        'switch:sorengame',
        'announce:sorengame',
    ]


def test_stream_category_failure_does_not_fail_paper_corner(tmp_path):
    g = setup(tmp_path)
    now = [1000.0]
    coord = FakeCoordinator(active='paper-view')
    mgr = manager(
        g,
        clock=lambda: now[0],
        sleep=lambda seconds: now.__setitem__(0, now[0] + seconds),
        overlay=lambda g, p: None,
        speech=lambda g, t, **kw: None,
        coordinator=coord,
        stream_paper=lambda: (_ for _ in ()).throw(RuntimeError('twitch unreachable')),
    )
    mgr._active_game = lambda: coord.active_game
    mgr._next_narration_item = lambda state, index: {'key': f'script:{index}', 'text': '本文', 'source': 'fallback'}

    assert mgr._run_locked({
        'status': 'starting',
        'date': '2026-09-08',
        'previous_game': 'paper-view',
        'reports': {},
        'narration_schema': 3,
    }) == 'completed'


def test_commit_verification_fails_when_old_game_remains(tmp_path):
    g=setup(tmp_path)
    now=[datetime(2026,9,8,22,tzinfo=ZoneInfo('Asia/Tokyo')).timestamp()]
    coord=FakeCoordinator(active='sorengame')
    mgr=manager(g,clock=lambda:now[0],sleep=lambda s:now.__setitem__(0,now[0]+s),
                overlay=lambda g,p:None,speech=lambda g,t,**kw:None,
                coordinator=coord)
    # Coordinator claims success but the old game is still canonical active.
    mgr._active_game=lambda:'sorengame'
    import pytest
    from docich.paper_corner import PaperCornerError
    mgr.save({'status':'starting','date':'2026-09-08','previous_game':'sorengame',
              'narration_schema':3,
              'requested_at':now[0]})
    with pytest.raises(PaperCornerError):
        mgr._tick_locked(None,datetime.fromtimestamp(now[0],tz=ZoneInfo('Asia/Tokyo')))


def test_restart_retries_only_failed_sink_and_preserves_completed_items(tmp_path):
    g=setup(tmp_path)
    now=[datetime(2026,9,8,22,tzinfo=ZoneInfo('Asia/Tokyo')).timestamp()]
    overlay=[]; speech=[]
    def flaky_speech(g,text,**kw):
        raise RuntimeError('sink unavailable')
    mgr=manager(g,clock=lambda:now[0],sleep=lambda t:now.__setitem__(0,now[0]+t),
                overlay=lambda g,p:overlay.append(p),speech=flaky_speech)
    state={'status':'active','date':'2026-09-08','started_at':now[0], 'narration_schema':3,
           'reports':{}, 'fallback_segments':{str(i):f'文{i}です。' for i in range(1,10)}}
    mgr.save(state)
    import pytest
    with pytest.raises(RuntimeError):mgr.tick()
    assert len(overlay)==0
    # The overlay half is durably marked as handled even though fullscreen
    # corner slots intentionally skip the hidden event overlay.
    assert json.loads(mgr.path.read_text())['reports']['script:1']['overlay'] is True
    mgr.speech=lambda *a,**k:speech.append(k)
    now[0]+=10
    assert mgr.tick()=='completed'
    saved=json.loads(mgr.path.read_text())
    assert saved['end_reason']=='all-slots-drained'
    # nine fallback items + the closing announcement; no corner-slot overlay is sent.
    assert len(overlay)==0 and len(speech)==10
    assert saved['reports']['script:1']['overlay'] is True


def test_live_is_only_the_final_slot_and_display_resets_before_restore(tmp_path):
    from docich.trading.corner_script import SEGMENT_KEYS

    assert SEGMENT_KEYS == ("corner", "news", "chart", "strategy", "result", "fills", "review", "improve", "live")
    g = setup(tmp_path)
    now = [1000.0]
    coord = FakeCoordinator(active='sorengame')
    mgr = manager(g, clock=lambda: now[0], sleep=lambda seconds: now.__setitem__(0, now[0] + seconds),
                  overlay=lambda g, p: None, speech=lambda g, t, **kw: None,
                  coordinator=coord)
    mgr._active_game = lambda: coord.active_game
    mgr._next_narration_item = lambda state, index: {
        'key': f'script:{index}', 'text': '本文', 'source': 'fallback'
    }
    wait_modes = []

    def wait_and_record(state):
        wait_modes.append(state.get('display_mode'))
        return True

    restore_modes = []
    restore = mgr._restore_locked

    def restore_and_record(state):
        restore_modes.append(state.get('display_mode'))
        return restore(state)

    mgr._wait_for_speech = wait_and_record
    mgr._restore_locked = restore_and_record

    assert mgr._run_locked({
        'status': 'starting', 'date': '2026-09-08', 'previous_game': 'sorengame',
        'reports': {}, 'narration_schema': 3,
    }) == 'completed'
    assert wait_modes == ['paper'] * 8 + ['live', 'live']
    assert restore_modes == ['paper']
    assert json.loads(mgr.path.read_text())['display_mode'] == 'paper'


def test_legacy_schema2_active_state_drains_and_restores_safely(tmp_path):
    g = setup(tmp_path)
    now = [1000.0]
    coord = FakeCoordinator(active='paper-view')
    mgr = manager(g, clock=lambda: now[0], sleep=lambda seconds: now.__setitem__(0, now[0] + seconds),
                  overlay=lambda g, p: None, speech=lambda g, t, **kw: None,
                  coordinator=coord)
    mgr._active_game = lambda: coord.active_game
    mgr._wait_for_speech = lambda state: True

    assert mgr._run_locked({
        'status': 'active', 'date': '2026-09-08', 'previous_game': 'sorengame',
        'started_at': now[0], 'reports': {}, 'narration_schema': 2,
    }) == 'completed'
    saved = json.loads(mgr.path.read_text())
    assert saved['end_reason'] == 'legacy-state'
    assert saved['legacy_narration_migration'] == 'restore-after-drain'
    assert saved['display_mode'] == 'paper'


def test_another_crashed_active_corner_blocks_new_start(tmp_path):
    import pytest
    from docich.corner_boundary import program_lock
    from docich.game_switch import atomic_write_json
    g=setup(tmp_path)
    other=g.state_dir/'retro_corner.json'
    other.parent.mkdir(parents=True)
    atomic_write_json(other,{'status':'active'})
    with program_lock(g,other):pass
    with pytest.raises(RuntimeError):
        with program_lock(g,g.state_dir/'paper_corner.json'):pass
    atomic_write_json(other,{'status':'completed'})
    with program_lock(g,g.state_dir/'paper_corner.json'):pass


def test_view_switch_and_restore_cycle(tmp_path):
    from docich.adapters.program import PAPER_VIEW_NAME
    g = setup(tmp_path)
    now = [datetime(2026, 9, 8, 22, tzinfo=ZoneInfo('Asia/Tokyo')).timestamp()]
    due = now[0]
    coord = FakeCoordinator(active='sorengame')

    def sleep(seconds):
        if now[0] == due:
            now[0] += 35 * 60
            state = tmp_path / 'soren/tmp/state'
            state.mkdir(parents=True, exist_ok=True)
            (state / 'corner_boundary_prediction.json').write_text(json.dumps({'completed_at': now[0]}))
        else:
            now[0] += seconds

    mgr = manager(g, clock=lambda: now[0], sleep=sleep,
                  overlay=lambda g, p: None, speech=lambda g, t, **kw: None,
                  coordinator=coord)
    mgr._wait_for_speech = lambda state: True
    seen = {'n': 0}

    def _active():
        # starting sees sorengame; the restore phase sees the live view.
        seen['n'] += 1
        return 'sorengame' if seen['n'] == 1 else 'paper-view'

    mgr._active_game = _active
    assert mgr.tick() == 'completed'
    state = json.loads(mgr.path.read_text())
    assert state['previous_game'] == 'sorengame'
    assert ('switch', PAPER_VIEW_NAME) in coord.calls
    assert ('switch', 'sorengame') in coord.calls
    assert coord.calls.index(('switch', PAPER_VIEW_NAME)) < coord.calls.index(('switch', 'sorengame'))


def test_view_resolves_as_a_synthetic_coordinator_runtime(tmp_path):
    # The program view is synthetic, but recovery must still resolve it
    # without looking for a catalog game definition.
    from docich.adapters import make_coordinator_adapter
    from docich.game_switch import RuntimeSpec
    from pathlib import Path as _Path
    import uuid
    g = setup(tmp_path)
    spec = RuntimeSpec(game='paper-view', adapter='program', generation=1,
                       runtime_id='g1-x', lease_id=str(uuid.uuid4()),
                       runtime_dir=_Path(tmp_path) / 'run' / 'runtimes' / 'g1-x',
                       game_window='game-g1', agent_window='agent-g1',
                       adapter_session='docich-game-g1')
    adapter = make_coordinator_adapter(g, spec)
    assert adapter.name == 'program'
    assert adapter.agent_enabled is False
    assert adapter.requires_round_boundary is False


def test_restore_failure_is_failed_not_completed(tmp_path):
    from docich.paper_corner import PaperCornerError
    g = setup(tmp_path)
    now = [datetime(2026, 9, 8, 22, tzinfo=ZoneInfo('Asia/Tokyo')).timestamp()]

    class FailingRestore(FakeCoordinator):
        def switch(self, game):
            self.calls.append(('switch', game))
            if game == 'sorengame':
                from test_paper_corner import FakeResult as _R
                return _R(status='failed', detail='boom')
            self.active_game = game
            return FakeResult()

    coord = FailingRestore(active='sorengame')
    mgr = manager(g, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s),
                  overlay=lambda g, p: None, speech=lambda g, t, **kw: None,
                  coordinator=coord)
    started = now[0]
    mgr.save({'status': 'active', 'date': '2026-09-08', 'game': 'paper-view',
              'previous_game': 'sorengame',
              'started_at': started, 'ends_at': started + 1800})
    assert mgr.tick() == 'failed'
    state = json.loads(mgr.path.read_text())
    assert state['status'] == 'failed'
    assert 'boom' in (state.get('last_error') or '')


def test_starting_reentry_keeps_original_return_target(tmp_path):
    g = setup(tmp_path)
    now = [datetime(2026, 9, 8, 22, tzinfo=ZoneInfo('Asia/Tokyo')).timestamp()]
    coord = FakeCoordinator(active='sorengame')
    mgr = manager(g, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s),
                  overlay=lambda g, p: None, speech=lambda g, t, **kw: None,
                  coordinator=coord)
    mgr.save({'status': 'starting', 'date': '2026-09-08', 'previous_game': 'sorengame',
              'requested_at': now[0]})
    mgr._active_game = lambda: 'paper-view'
    mgr._tick_locked(None, datetime.fromtimestamp(now[0], tz=ZoneInfo('Asia/Tokyo')))
    assert json.loads(mgr.path.read_text())['previous_game'] == 'sorengame'


def test_restore_skips_live_game_without_view_evidence(tmp_path):
    g = setup(tmp_path)
    now = [datetime(2026, 9, 8, 22, tzinfo=ZoneInfo('Asia/Tokyo')).timestamp()]
    coord = FakeCoordinator(active='sorengame')
    mgr = manager(g, clock=lambda: now[0], sleep=lambda s: None,
                  overlay=lambda g, p: None, speech=lambda g, t, **kw: None,
                  coordinator=coord)
    mgr._active_game = lambda: 'sorengame'
    # Legacy active state with no previous_game: view never started.
    mgr.save({'status': 'active', 'date': '2026-09-08',
              'started_at': now[0] - 3600, 'ends_at': now[0] - 1800})
    assert mgr._restore_locked(json.loads(mgr.path.read_text())) == 'completed'
    assert coord.calls == []
    assert json.loads(mgr.path.read_text())['status'] == 'completed'


def test_improve_direct_chain_is_shared_by_parent_and_child(tmp_path, monkeypatch):
    from docich.trading.cli import _paper_corner_improve_agents

    g = setup(tmp_path)
    cfg = tmp_path / 'config.toml'
    cfg.write_text(cfg.read_text().replace(
        '[paper_corner]\nenabled = true',
        '[paper_corner]\n'
        'improve_agents = "opencode:legacy"\n'
        'improve_direct_agents = "cloudflare-api:cf/meta/llama-3.1-8b-instruct-fp8-fast"\n'
        'enabled = true'))
    monkeypatch.setenv('DOCICH_PAPER_IMPROVE_DIRECT_ENABLED', '1')
    g = load_global(tmp_path, cfg)
    mgr = manager(g)
    assert mgr.improve_agents == _paper_corner_improve_agents(g)
    assert mgr.improve_agents == 'cloudflare-api:cf/meta/llama-3.1-8b-instruct-fp8-fast'


def test_improve_direct_off_keeps_legacy_chain(tmp_path, monkeypatch):
    from docich.trading.cli import _paper_corner_improve_agents

    g = setup(tmp_path)
    cfg = tmp_path / 'config.toml'
    cfg.write_text(cfg.read_text().replace(
        '[paper_corner]\nenabled = true',
        '[paper_corner]\n'
        'improve_agents = "opencode:legacy"\n'
        'improve_direct_agents = "cloudflare-api:cf/meta/llama-3.1-8b-instruct-fp8-fast"\n'
        'enabled = true'))
    monkeypatch.setenv('DOCICH_PAPER_IMPROVE_DIRECT_ENABLED', '0')
    g = load_global(tmp_path, cfg)
    assert _paper_corner_improve_agents(g) == 'opencode:legacy'
    assert manager(g).improve_agents == 'opencode:legacy'


@pytest.mark.parametrize('flag', [None, '0', '1'])
def test_production_profile_initializes_paper_and_full_rotation_offline(tmp_path, monkeypatch, flag):
    import subprocess
    import tomllib
    from docich.corner_rotation import CornerRotationManager

    if flag is None:
        monkeypatch.delenv('DOCICH_PAPER_IMPROVE_DIRECT_ENABLED', raising=False)
    else:
        monkeypatch.setenv('DOCICH_PAPER_IMPROVE_DIRECT_ENABLED', flag)

    def reject_runtime(*args, **kwargs):
        raise AssertionError('constructor must not execute runtime/provider commands')

    monkeypatch.setattr(subprocess, 'run', reject_runtime)
    monkeypatch.setattr(subprocess, 'Popen', reject_runtime)
    config = ROOT / 'config/docich.soren-live.toml'
    g = replace(load_global(ROOT, config), state_dir=tmp_path / 'state')
    from docich.llm.policy import resolve_toml_chain
    profile = tomllib.loads(config.read_text())
    expected = resolve_toml_chain(
        profile,
        profile['paper_corner']['improve_direct_agents' if flag == '1' else 'improve_agents'])
    paper = manager(g)
    rotation = CornerRotationManager(g)
    assert paper.improve_agents == expected
    assert rotation.adapters['paper'].manager.improve_agents == expected
    assert set(rotation.adapters) == {corner.id for corner in rotation.catalog}
    assert not g.state_dir.exists()


@pytest.mark.parametrize('flag,direct_agents', [
    ('invalid', 'cloudflare-api:cf/meta/llama-3.1-8b-instruct-fp8-fast'),
    ('1', ''),
    ('1', 'opencode:legacy'),
    ('1', 'local:fixture'),
    ('1', 'cloudflare-api:cf/qwen/qwen3-30b-a3b-fp8'),
])
def test_improve_direct_rejects_invalid_or_non_direct_chain(tmp_path, monkeypatch, flag, direct_agents):
    from docich.trading.cli import TradingCliError

    g = setup(tmp_path)
    cfg = tmp_path / 'config.toml'
    cfg.write_text(cfg.read_text().replace(
        '[paper_corner]\nenabled = true',
        '[paper_corner]\n'
        'improve_agents = "opencode:legacy"\n'
        f'improve_direct_agents = "{direct_agents}"\n'
        'enabled = true'))
    monkeypatch.setenv('DOCICH_PAPER_IMPROVE_DIRECT_ENABLED', flag)
    g = load_global(tmp_path, cfg)
    with pytest.raises(TradingCliError):
        manager(g)


def test_restore_skips_operator_moved_on(tmp_path):
    g = setup(tmp_path)
    now = [datetime(2026, 9, 8, 22, tzinfo=ZoneInfo('Asia/Tokyo')).timestamp()]
    coord = FakeCoordinator(active='nethack')
    mgr = manager(g, clock=lambda: now[0], sleep=lambda s: None,
                  overlay=lambda g, p: None, speech=lambda g, t, **kw: None,
                  coordinator=coord)
    mgr._active_game = lambda: 'nethack'
    mgr.save({'status': 'failed', 'date': '2026-09-08', 'previous_game': 'sorengame',
              'started_at': now[0] - 3600, 'ends_at': now[0] - 1800})
    assert mgr.tick() == 'completed'
    assert coord.calls == []
    assert json.loads(mgr.path.read_text())['status'] == 'completed'


def test_failed_restore_retries_next_tick(tmp_path):
    g = setup(tmp_path)
    now = [datetime(2026, 9, 8, 22, tzinfo=ZoneInfo('Asia/Tokyo')).timestamp()]

    class Flaky(FakeCoordinator):
        def __init__(self):
            super().__init__(active='paper-view')
            self.attempts = 0

        def switch(self, game):
            self.calls.append(('switch', game))
            self.attempts += 1
            if self.attempts == 1:
                return FakeResult(status='failed', detail='boom')
            self.active_game = game
            return FakeResult()

    coord = Flaky()
    mgr = manager(g, clock=lambda: now[0], sleep=lambda s: None,
                  overlay=lambda g, p: None, speech=lambda g, t, **kw: None,
                  coordinator=coord)
    mgr._active_game = lambda: coord.active_game
    mgr.save({'status': 'failed', 'date': '2026-09-08', 'previous_game': 'sorengame',
              'started_at': now[0] - 3600, 'ends_at': now[0] - 1800})
    assert mgr.tick() == 'failed'
    assert mgr.tick() == 'completed'
    assert coord.calls.count(('switch', 'sorengame')) == 2


class FakeTmux:
    def __init__(self, session='docich', windows=None, dead=None, fail=None):
        from docich.tmux import PaneState, WindowRef
        self.session = session
        self.windows = dict(windows or {})
        self.dead = set(dead or [])
        self.fail = fail
        self.calls = []
        self.PaneState = PaneState
        self.WindowRef = WindowRef
        self.window_ids = {name: f'@{index + 1}' for index, name in enumerate(self.windows)}
        self.next_window_id = len(self.window_ids)

    def _maybe_fail(self, what):
        if self.fail == what or self.fail == 'all':
            raise RuntimeError(f'fake tmux {what} failure')

    def ensure_session(self):
        self.calls.append(('ensure_session',))
        self._maybe_fail('ensure_session')

    def has_window(self, name):
        self.calls.append(('has_window', name))
        self._maybe_fail('has_window')
        return name in self.windows

    def pane_states_checked(self, target):
        self.calls.append(('pane_states_checked', target))
        self._maybe_fail('pane_states_checked')
        name = target.split(':')[-1]
        if name not in self.windows:
            raise RuntimeError('no such window')
        return [self.PaneState(dead=(name in self.dead), pid=1234)]

    def kill_window(self, name):
        self.calls.append(('kill_window', name))
        self._maybe_fail('kill_window')
        self.windows.pop(name, None)
        self.dead.discard(name)
        self.window_ids.pop(name, None)

    def window_refs_checked(self):
        self.calls.append(('window_refs_checked',))
        self._maybe_fail('window_refs_checked')
        return [self.WindowRef(window_id, name) for name, window_id in self.window_ids.items()]

    def pane_states_for_window_checked(self, window_id):
        self.calls.append(('pane_states_for_window_checked', window_id))
        self._maybe_fail('pane_states_for_window_checked')
        names = [name for name, candidate in self.window_ids.items() if candidate == window_id]
        if not names:
            raise RuntimeError('no such window')
        name = names[0]
        return [self.PaneState(dead=(name in self.dead), pid=1234)]

    def kill_window_id(self, window_id):
        self.calls.append(('kill_window_id', window_id))
        self._maybe_fail('kill_window_id')
        names = [name for name, candidate in self.window_ids.items() if candidate == window_id]
        for name in names:
            self.windows.pop(name, None)
            self.dead.discard(name)
            self.window_ids.pop(name, None)

    def new_window(self, name, cmd, env=None):
        self.calls.append(('new_window', name, list(cmd)))
        self._maybe_fail('new_window')
        self.windows[name] = list(cmd)
        self.next_window_id += 1
        self.window_ids[name] = f'@{self.next_window_id}'

    def new_window_checked(self, name, cmd, env=None):
        self.calls.append(('new_window_checked', name, list(cmd)))
        self._maybe_fail('new_window_checked')
        self.windows[name] = list(cmd)
        self.next_window_id += 1
        window_id = f'@{self.next_window_id}'
        self.window_ids[name] = window_id
        return window_id


def test_ensure_trading_window_disabled_without_worker(tmp_path):
    from docich.paper_corner import ensure_trading_window
    g = setup(tmp_path)
    g.trading.paper_worker_enabled = False
    fake = FakeTmux()
    assert ensure_trading_window(g, tmux=fake) == 'disabled'
    assert fake.calls == []


def test_ensure_trading_window_ok_when_live(tmp_path):
    from docich.paper_corner import ensure_trading_window
    g = setup(tmp_path)
    fake = FakeTmux(windows={'trading': ['old']})
    assert ensure_trading_window(g, tmux=fake) == 'ok'
    assert [c[0] for c in fake.calls] == ['ensure_session', 'window_refs_checked', 'pane_states_for_window_checked']


def test_ensure_trading_window_creates_when_missing(tmp_path):
    from docich.paper_corner import ensure_trading_window
    g = setup(tmp_path)
    fake = FakeTmux(windows={'bash': []})
    assert ensure_trading_window(g, tmux=fake) == 'created'
    created = [c for c in fake.calls if c[0] == 'new_window_checked']
    assert len(created) == 1 and created[0][1] == 'trading'
    argv = created[0][2]
    assert argv[0].endswith('/bin/docich')
    assert argv[1:3] == ['--config', str(g.config_path)]
    assert argv[3:] == ['run', 'trading']


def test_ensure_trading_window_recreates_dead_pane(tmp_path):
    from docich.paper_corner import ensure_trading_window
    g = setup(tmp_path)
    fake = FakeTmux(windows={'trading': ['stale']}, dead={'trading'})
    assert ensure_trading_window(g, tmux=fake) == 'recreated'
    assert ('kill_window_id', '@1') in fake.calls
    assert any(c[0] == 'new_window_checked' and c[1] == 'trading' for c in fake.calls)


def test_ensure_trading_window_leaves_live_duplicates_for_reload_operator(tmp_path):
    from docich.paper_corner import ensure_trading_window
    from docich.tmux import PaneState, WindowRef

    class DuplicateTmux:
        session = 'docich'

        def __init__(self, dead):
            self.refs = [WindowRef('@1', 'trading'), WindowRef('@2', 'trading')]
            self.dead = dead
            self.killed = []
            self.created = []

        def ensure_session(self):
            pass

        def window_refs_checked(self):
            return list(self.refs)

        def pane_states_for_window_checked(self, window_id):
            return [PaneState(dead=self.dead, pid=1234)]

        def kill_window_id(self, window_id):
            self.killed.append(window_id)
            self.refs = [ref for ref in self.refs if ref.window_id != window_id]

        def new_window_checked(self, name, cmd, env=None):
            self.created.append((name, list(cmd)))
            self.refs.append(WindowRef('@3', name))
            return '@3'

    g = setup(tmp_path)
    live = DuplicateTmux(dead=False)
    assert ensure_trading_window(g, tmux=live).startswith('unavailable:')
    assert live.killed == [] and live.created == []

    dead = DuplicateTmux(dead=True)
    assert ensure_trading_window(g, tmux=dead) == 'recreated'
    assert dead.killed == ['@1', '@2']
    assert len(dead.created) == 1 and dead.created[0][0] == 'trading'


def test_ensure_trading_window_holds_shared_window_lock(tmp_path):
    import fcntl
    from unittest import mock
    from docich import paper_corner
    from docich.paper_corner import ensure_trading_window

    g = setup(tmp_path)
    observed = []

    def locked_inner(_g, tmux=None):
        probe = (tmp_path / 'run' / 'locks' / 'paper-trading-window.lock').open('a+')
        try:
            try:
                fcntl.flock(probe.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                observed.append('locked')
            else:
                observed.append('unlocked')
                fcntl.flock(probe.fileno(), fcntl.LOCK_UN)
        finally:
            probe.close()
        return 'ok'

    with mock.patch.object(paper_corner, '_ensure_trading_window_unlocked', side_effect=locked_inner):
        assert ensure_trading_window(g) == 'ok'
    assert observed == ['locked']


def test_ensure_trading_window_never_raises(tmp_path):
    from docich.paper_corner import ensure_trading_window
    g = setup(tmp_path)
    assert ensure_trading_window(g, tmux=FakeTmux(fail='all')).startswith('unavailable:')
    assert ensure_trading_window(g, tmux=FakeTmux(windows={}), ).startswith(('created', 'unavailable'))
    assert ensure_trading_window(object()) == 'disabled'


def test_long_switch_notice_truncates_overlay_but_keeps_full_speech(tmp_path):
    # The pre-switch notice is the one announcement still using the shared
    # event overlay. It keeps the bounded-overlay/full-speech split.
    from docich.overlay_queue import OVERLAY_BODY_LIMIT, validate_event
    g = setup(tmp_path)
    now = [datetime(2026, 9, 8, 22, tzinfo=ZoneInfo('Asia/Tokyo')).timestamp()]
    overlay = []
    speech = []

    def fake_overlay(g, payload):
        overlay.append(validate_event(dict(payload)))

    def fake_speech(g, text, **kw):
        speech.append((text, kw))

    mgr = manager(g, clock=lambda: now[0], sleep=lambda t: None,
                  overlay=fake_overlay, speech=fake_speech)
    long_text = 'あ' * (OVERLAY_BODY_LIMIT + 100)
    state = {'status': 'active', 'date': '2026-09-08'}
    mgr.announce(state, 'switch-notice', long_text)
    assert len(overlay[0]['body']) <= OVERLAY_BODY_LIMIT
    assert speech[0][0] == long_text
    assert state['reports']['switch-notice']['overlay'] is True
    assert state['reports']['switch-notice']['speech'] is True
    assert state['reports']['switch-notice']['text'] == long_text


def test_paper_flag_advertises_active_window_and_clears_on_restore(tmp_path):
    import json as _json
    from docich.paper_corner import PAPER_FLAG_TTL_S
    g = setup(tmp_path)
    now = [datetime(2026, 9, 8, 22, tzinfo=ZoneInfo('Asia/Tokyo')).timestamp()]
    flag = tmp_path / 'soren' / 'tmp' / '.paper_corner_active'
    mgr = manager(g, clock=lambda: now[0], sleep=lambda t: None,
                  overlay=lambda g, p: None, speech=lambda g, t, **kw: None)
    # Non-active states never advertise.
    mgr._refresh_paper_flag({'status': 'starting'})
    assert not flag.exists()
    # The expiry slides with progress instead of encoding a fixed duration.
    mgr._refresh_paper_flag({'status': 'active', 'date': '2026-09-08',
                             'started_at': now[0], 'last_progress_at': now[0]})
    payload = _json.loads(flag.read_text())
    assert payload['ends_at'] == now[0] + PAPER_FLAG_TTL_S
    assert payload['progress_at'] == now[0]
    now[0] += 600
    mgr._refresh_paper_flag({'status': 'active', 'date': '2026-09-08',
                             'started_at': now[0] - 600, 'last_progress_at': now[0]})
    assert _json.loads(flag.read_text())['ends_at'] == now[0] + PAPER_FLAG_TTL_S
    mgr._clear_paper_flag()
    assert not flag.exists()
    # Clearing twice is harmless.
    mgr._clear_paper_flag()


def test_end_text_is_date_stamped_against_dup_suppression(tmp_path):
    g = setup(tmp_path)
    mgr = manager(g)
    assert '9月8日' in mgr._end_text({'date': '2026-09-08'})


def test_end_text_falls_back_without_a_date(tmp_path):
    g = setup(tmp_path)
    mgr = manager(g)
    assert mgr._end_text({'date': 'not-a-date'}) == 'PAPER・暗号資産コーナーを終え、通常の短報に戻ります。'


def test_start_prepares_fallback_before_switch(tmp_path):
    g = setup(tmp_path)
    now = [datetime(2026, 9, 8, 22, tzinfo=ZoneInfo('Asia/Tokyo')).timestamp()]
    coord = FakeCoordinator(active='sorengame')
    order = []
    mgr = manager(g, clock=lambda: now[0],
                  sleep=lambda t: now.__setitem__(0, now[0] + 2000),
                  overlay=lambda g, p: None, speech=lambda g, t, **kw: None,
                  coordinator=coord)
    mgr._wait_for_speech = lambda state: True
    mgr._next_narration_item = lambda state, index: {'key': f'script:{index}', 'text': '本文', 'source': 'fallback'}

    def spy(state):
        order.append('fallback')
        state['fallback_segments'] = {'1': 'x'}
        mgr.save(state)
    mgr._ensure_fallback_script = spy
    orig_switch = coord.switch

    def switch(game):
        order.append(f'switch:{game}')
        return orig_switch(game)
    coord.switch = switch
    mgr._active_game = (
        lambda: 'sorengame' if not any(o.startswith('switch:') for o in order) else 'paper-view'
    )
    assert mgr.start() == 'completed'
    assert order[0] == 'fallback'
    assert order.index('fallback') < order.index('switch:paper-view')


def test_base_prewarm_is_noop(tmp_path):
    g = setup(tmp_path)
    mgr = manager(g)
    state = {'status': 'waiting', 'date': '2026-09-08'}
    assert mgr._prewarm_script(state) is None
    assert 'fallback_segments' not in state
    assert 'script_job' not in state


def test_display_mode_is_recorded_and_reset_outside_active_corner(tmp_path):
    g = setup(tmp_path)
    mgr = manager(g)
    active = {'status': 'active', 'started_at': 100.0, 'display_mode': 'live'}
    mgr.save(active)
    assert json.loads(mgr.path.read_text())['display_mode'] == 'live'

    completed = dict(active, status='completed')
    mgr.save(completed)
    assert json.loads(mgr.path.read_text())['display_mode'] == 'paper'

    invalid = {'status': 'active', 'started_at': 100.0, 'display_mode': 'unexpected'}
    mgr.save(invalid)
    assert json.loads(mgr.path.read_text())['display_mode'] == 'paper'


def test_live_interval_cursor_advances_only_after_successful_explanation(tmp_path):
    from docich.trading.corner_interval import get_cursor

    g = setup(tmp_path)
    mgr = manager(g)
    state = {'status': 'active', 'started_at': 100.0}
    assert mgr._advance_interval_cursor(state, 'live', [200.0, 'fill-a']) is True
    assert get_cursor(mgr.trading_dir / 'paper.sqlite3', 'live') == (200.0, 'fill-a')

    failed = dict(state, ai_failure_reason='AiTextError:gate')
    assert mgr._advance_interval_cursor(failed, 'live', [300.0, 'fill-b']) is False
    assert get_cursor(mgr.trading_dir / 'paper.sqlite3', 'live') == (200.0, 'fill-a')


def test_corner_slots_skip_overlay_but_still_send_speech(tmp_path):
    g = setup(tmp_path)
    now = [datetime(2026, 9, 8, 22, tzinfo=ZoneInfo('Asia/Tokyo')).timestamp()]
    overlay = []
    speech = []
    mgr = manager(g, clock=lambda: now[0], sleep=lambda seconds: None,
                  overlay=lambda g, payload: overlay.append(payload),
                  speech=lambda g, text, **kw: speech.append((text, kw)))
    state = {'status': 'active', 'date': '2026-09-08'}

    mgr.announce(state, 'script:2', '本文です。')
    assert overlay == []
    assert speech[0][0] == '本文です。'
    assert state['reports']['script:2']['overlay'] is True
    assert state['reports']['script:2']['speech'] is True
