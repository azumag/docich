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
    wrapper = tmp_path / 'ops/vm_actions/run_paper_improve_with_ai_env.sh'
    wrapper.parent.mkdir(parents=True, exist_ok=True)
    wrapper.write_bytes((ROOT / 'ops/vm_actions/run_paper_improve_with_ai_env.sh').read_bytes())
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
    # opening + nine finite fallback segments + end (no AI configured)
    assert len(output)==len(voice)==11
    delivered={key for key in saved['reports'] if key.startswith('script:')}
    assert delivered=={f'script:{i}' for i in range(1,10)}
    assert all(saved['reports'][key]['source']=='fallback' and saved['reports'][key]['drained']
               for key in delivered)
    assert all(p['body'] for p in output)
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
        'narration_schema': 2,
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
        'narration_schema': 2,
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
              'narration_schema':2,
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
    state={'status':'active','date':'2026-09-08','started_at':now[0], 'narration_schema':2,
           'reports':{}, 'fallback_segments':{str(i):f'文{i}です。' for i in range(1,9)}}
    mgr.save(state)
    import pytest
    with pytest.raises(RuntimeError):mgr.tick()
    assert len(overlay)==1
    # The overlay half of the failed item was already committed durably.
    assert json.loads(mgr.path.read_text())['reports']['script:1']['overlay'] is True
    mgr.speech=lambda *a,**k:speech.append(k)
    now[0]+=10
    assert mgr.tick()=='completed'
    saved=json.loads(mgr.path.read_text())
    assert saved['end_reason']=='all-slots-drained'
    # nine fallback items + the closing announcement; overlay:1 is not repeated.
    assert len(overlay)==10 and len(speech)==10
    assert saved['reports']['script:1']['overlay'] is True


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


def test_improve_job_spawns_after_restore_when_configured(tmp_path):
    g = setup(tmp_path)
    cfg = tmp_path / 'config.toml'
    cfg.write_text(cfg.read_text().replace(
        '[paper_corner]\nenabled = true',
        '[paper_corner]\nimprove_agents = "opencode:x"\nenabled = true'))
    g = load_global(tmp_path, cfg)
    now = [datetime(2026, 9, 8, 22, tzinfo=ZoneInfo('Asia/Tokyo')).timestamp()]
    spawned = []
    mgr = manager(g, clock=lambda: now[0], sleep=lambda s: None,
                  overlay=lambda g, p: None, speech=lambda g, t, **kw: None,
                  coordinator=FakeCoordinator(active='paper-view'),
                  spawn=lambda argv, log: spawned.append((argv, log)))
    mgr._active_game = lambda: 'paper-view'
    mgr.save({'status': 'failed', 'date': '2026-09-08', 'previous_game': 'sorengame',
              'started_at': now[0] - 3600, 'ends_at': now[0] - 1800})
    assert mgr.tick() == 'completed'
    assert len(spawned) == 1
    argv, log_path = spawned[0]
    assert 'paper-improve' in argv and '--date' in argv and '2026-09-08' in argv
    assert argv[argv.index('--agents') + 1] == 'opencode:x'
    assert str(log_path).endswith('paper-corner-improve-2026-09-08.log')
    state = json.loads(mgr.path.read_text())
    assert state['improve_job']['spawned'] is True


def test_improve_direct_chain_is_shared_by_parent_and_child(tmp_path, monkeypatch):
    from docich.trading.cli import _paper_corner_improve_agents

    g = setup(tmp_path)
    cfg = tmp_path / 'config.toml'
    cfg.write_text(cfg.read_text().replace(
        '[paper_corner]\nenabled = true',
        '[paper_corner]\n'
        'improve_agents = "opencode:legacy"\n'
        'improve_direct_agents = "cloudflare-api:cf/qwen/qwen3-30b-a3b-fp8"\n'
        'enabled = true'))
    monkeypatch.setenv('DOCICH_PAPER_IMPROVE_DIRECT_ENABLED', '1')
    g = load_global(tmp_path, cfg)
    spawned = []
    mgr = manager(g, spawn=lambda argv, log: spawned.append((argv, log)))
    assert mgr.improve_agents == _paper_corner_improve_agents(g)
    assert mgr.improve_agents == 'cloudflare-api:cf/qwen/qwen3-30b-a3b-fp8'
    state = {'date': '2026-10-06'}
    mgr._spawn_improve_once(state)
    argv, _ = spawned[0]
    assert argv[argv.index('--agents') + 1] == mgr.improve_agents
    assert state['improve_job']['spawned'] is True


def test_improve_direct_off_keeps_legacy_chain(tmp_path, monkeypatch):
    from docich.trading.cli import _paper_corner_improve_agents

    g = setup(tmp_path)
    cfg = tmp_path / 'config.toml'
    cfg.write_text(cfg.read_text().replace(
        '[paper_corner]\nenabled = true',
        '[paper_corner]\n'
        'improve_agents = "opencode:legacy"\n'
        'improve_direct_agents = "cloudflare-api:cf/qwen/qwen3-30b-a3b-fp8"\n'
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
    expected = ('cloudflare-api:cf/meta/llama-3.1-8b-instruct-fp8-fast' if flag == '1'
                else tomllib.loads(config.read_text())['paper_corner']['improve_agents'])
    paper = manager(g)
    rotation = CornerRotationManager(g)
    assert paper.improve_agents == expected
    assert rotation.adapters['paper'].manager.improve_agents == expected
    assert set(rotation.adapters) == {corner.id for corner in rotation.catalog}
    assert not g.state_dir.exists()


@pytest.mark.parametrize('flag,direct_agents', [
    ('invalid', 'cloudflare-api:cf/qwen/qwen3-30b-a3b-fp8'),
    ('1', ''),
    ('1', 'opencode:legacy'),
    ('1', 'local:fixture'),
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


def test_improve_job_not_spawned_when_unconfigured(tmp_path):
    g = setup(tmp_path)
    now = [datetime(2026, 9, 8, 22, tzinfo=ZoneInfo('Asia/Tokyo')).timestamp()]
    spawned = []
    mgr = manager(g, clock=lambda: now[0], sleep=lambda s: None,
                  overlay=lambda g, p: None, speech=lambda g, t, **kw: None,
                  coordinator=FakeCoordinator(active='paper-view'),
                  spawn=lambda argv, log: spawned.append((argv, log)))
    mgr._active_game = lambda: 'paper-view'
    mgr.save({'status': 'failed', 'date': '2026-09-08', 'previous_game': 'sorengame',
              'started_at': now[0] - 3600, 'ends_at': now[0] - 1800})
    assert mgr.tick() == 'completed'
    assert spawned == []
    assert 'improve_job' not in json.loads(mgr.path.read_text())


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
        from docich.tmux import PaneState
        self.session = session
        self.windows = dict(windows or {})
        self.dead = set(dead or [])
        self.fail = fail
        self.calls = []
        self.PaneState = PaneState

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

    def new_window(self, name, cmd, env=None):
        self.calls.append(('new_window', name, list(cmd)))
        self._maybe_fail('new_window')
        self.windows[name] = list(cmd)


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
    assert [c[0] for c in fake.calls] == ['ensure_session', 'has_window', 'pane_states_checked']


def test_ensure_trading_window_creates_when_missing(tmp_path):
    from docich.paper_corner import ensure_trading_window
    g = setup(tmp_path)
    fake = FakeTmux(windows={'bash': []})
    assert ensure_trading_window(g, tmux=fake) == 'created'
    created = [c for c in fake.calls if c[0] == 'new_window']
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
    assert ('kill_window', 'trading') in fake.calls
    assert any(c[0] == 'new_window' and c[1] == 'trading' for c in fake.calls)


def test_ensure_trading_window_never_raises(tmp_path):
    from docich.paper_corner import ensure_trading_window
    g = setup(tmp_path)
    assert ensure_trading_window(g, tmux=FakeTmux(fail='all')).startswith('unavailable:')
    assert ensure_trading_window(g, tmux=FakeTmux(windows={}), ).startswith(('created', 'unavailable'))
    assert ensure_trading_window(object()) == 'disabled'


def test_long_segment_truncates_overlay_but_keeps_full_speech(tmp_path):
    # Regression for the 2026-09-17 22:00 incident: enriched (#424) segments up
    # to 600-700 chars crashed tick() in announce() because the overlay queue
    # rejects bodies over 500 chars (OverlayQueueError -> SorenOutputError),
    # killing narration after script:1. Overlay gets the truncated copy while
    # state and speech keep the full text.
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
    mgr.announce(state, 'script:2', long_text)
    assert len(overlay[0]['body']) <= OVERLAY_BODY_LIMIT
    assert speech[0][0] == long_text
    assert state['reports']['script:2']['overlay'] is True
    assert state['reports']['script:2']['speech'] is True
    assert state['reports']['script:2']['text'] == long_text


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


def test_systemd_improve_submission_is_independent_and_bounded(tmp_path, monkeypatch):
    import subprocess
    g = setup(tmp_path)
    mgr = manager(g)
    monkeypatch.setattr(sys, 'platform', 'linux')
    monkeypatch.setenv('INVOCATION_ID', 'parent-corner')
    monkeypatch.setenv('PRIVATE_TEST_TOKEN', 'must-not-forward')
    # Reproduce the tick service environment that caused the production
    # failures: no user-bus variables at all (#947).
    monkeypatch.delenv('XDG_RUNTIME_DIR', raising=False)
    monkeypatch.delenv('DBUS_SESSION_BUS_ADDRESS', raising=False)
    calls = []
    def fake_run(argv, **kw):
        calls.append((argv, kw))
        return subprocess.CompletedProcess(argv, 0, '', '')
    monkeypatch.setattr(subprocess, 'run', fake_run)
    monkeypatch.setattr(subprocess, 'Popen', lambda *a, **kw: (_ for _ in ()).throw(AssertionError('child in parent cgroup')))
    child = ['/python', '-m', 'docich', 'trading', 'paper-improve']
    log = g.state_dir / 'logs' / 'improve.log'
    mgr._default_spawn_improve_proc(child, log)
    argv, kwargs = calls[0]
    assert argv[:4] == ['systemd-run', '--user', '--quiet', '--collect']
    assert '--property=Type=exec' in argv
    assert '--property=RuntimeMaxSec=3600' in argv
    assert '--property=TimeoutStopSec=30' in argv
    assert '--setenv=DOCICH_ALLOW_REAL_AI=1' in argv
    assert f'--setenv=PYTHONPATH={g.repo_root / "src"}' in argv
    assert f'--property=StandardOutput=append:{log.resolve()}' in argv
    child_argv = argv[argv.index('--') + 1:]
    assert child_argv[:3] == [
        '/usr/bin/bash',
        str(g.repo_root / 'ops/vm_actions/run_paper_improve_with_ai_env.sh'),
        '--',
    ]
    assert child_argv[3:] == child
    assert 'must-not-forward' not in str(argv)
    assert kwargs['check'] is False
    assert kwargs['timeout'] == 30
    # The submission must carry the user-bus environment itself; the tick unit
    # it runs under does not reliably provide it (#947).
    assert kwargs['env']['XDG_RUNTIME_DIR'] == f'/run/user/{os.getuid()}'


def test_failed_systemd_submission_is_recorded_without_unsafe_fallback(tmp_path, monkeypatch):
    import subprocess
    g = setup(tmp_path)
    mgr = manager(g)
    mgr.improve_agents = 'test-agent'
    monkeypatch.setattr(sys, 'platform', 'linux')
    monkeypatch.setenv('INVOCATION_ID', 'parent-corner')
    def fail(*a, **kw):
        raise subprocess.CalledProcessError(1, 'systemd-run')
    monkeypatch.setattr(subprocess, 'run', fail)
    monkeypatch.setattr(subprocess, 'Popen', lambda *a, **kw: (_ for _ in ()).throw(AssertionError('unsafe fallback')))
    state = {'date': '2026-09-19'}
    mgr._spawn_improve_once(state)
    assert state['improve_job']['spawned'] is False


def test_rejected_systemd_submission_keeps_the_systemd_message(tmp_path, monkeypatch):
    """The durable record must classify the failure, not only flag it (#947)."""
    import subprocess
    g = setup(tmp_path)
    mgr = manager(g)
    mgr.improve_agents = 'test-agent'
    monkeypatch.setattr(sys, 'platform', 'linux')
    monkeypatch.setenv('INVOCATION_ID', 'parent-corner')
    def rejected(argv, **kw):
        return subprocess.CompletedProcess(
            argv, 1, '', 'Failed to connect to bus: No medium found\n')
    monkeypatch.setattr(subprocess, 'run', rejected)
    monkeypatch.setattr(subprocess, 'Popen', lambda *a, **kw: (_ for _ in ()).throw(AssertionError('unsafe fallback')))
    state = {'date': '2026-09-19'}
    mgr._spawn_improve_once(state)
    assert state['improve_job']['spawned'] is False
    error = state['improve_job']['error']
    assert 'rc=1' in error
    assert 'No medium found' in error


def test_missing_improvement_wrapper_fails_closed_before_systemd_submission(tmp_path, monkeypatch):
    import subprocess
    g = setup(tmp_path)
    (g.repo_root / 'ops/vm_actions/run_paper_improve_with_ai_env.sh').unlink()
    mgr = manager(g)
    mgr.improve_agents = 'test-agent'
    monkeypatch.setattr(sys, 'platform', 'linux')
    monkeypatch.setenv('INVOCATION_ID', 'parent-corner')

    def unexpected(*args, **kwargs):
        raise AssertionError('missing wrapper must not submit or fall back')

    monkeypatch.setattr(subprocess, 'run', unexpected)
    monkeypatch.setattr(subprocess, 'Popen', unexpected)
    state = {'date': '2026-10-06'}
    mgr._spawn_improve_once(state)
    assert state['improve_job']['spawned'] is False
    assert 'wrapper' in state['improve_job']['error']


def test_non_systemd_improve_preserves_detached_launch(tmp_path, monkeypatch):
    import subprocess
    g = setup(tmp_path)
    mgr = manager(g)
    monkeypatch.delenv('INVOCATION_ID', raising=False)
    calls = []
    monkeypatch.setattr(subprocess, 'Popen', lambda argv, **kw: calls.append((argv, kw)))
    mgr._default_spawn_improve_proc(['python', '-m', 'docich'], g.state_dir / 'logs' / 'improve.log')
    assert calls[0][1]['start_new_session']
    assert calls[0][1]['env']['DOCICH_ALLOW_REAL_AI'] == '1'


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
