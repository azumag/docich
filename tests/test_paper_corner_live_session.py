import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_paper_corner import FakeCoordinator, manager, setup as _paper_setup


def test_live_session_refresh_updates_prestart_fallback(tmp_path, monkeypatch):
    import docich.trading.corner_script as corner_script
    import docich.trading.dashboard_live_snapshot as live_snapshot

    g = _paper_setup(tmp_path)
    mgr = manager(g, clock=lambda: 1000.0)
    state = {
        'status': 'active', 'started_at': 1000.0,
        'fallback_segments': {'1': 'keep', '9': 'stale-live'},
    }
    mgr.save(state)
    performance = {
        'as_of': 1000.0, 'complete': True, 'position_count': 0,
        'realized_total_jpy': '0', 'unrealized_pnl_jpy': '0',
        'cumulative_pnl_jpy': '0', 'equity_jpy': '10000',
    }
    monkeypatch.setattr(live_snapshot, 'build_live_dashboard_snapshot',
                        lambda *args, **kwargs: {'available': True, 'performance': performance})
    monkeypatch.setattr(corner_script, 'build_facts', lambda *args, **kwargs: {
        'live': {
            'available': True,
            'prior_comparison': {'status': 'ready', 'delta': {'cumulative_pnl_jpy': '200'}},
        }
    })

    mgr._record_live_session_and_refresh_fallback(state)

    history = json.loads((mgr.trading_dir / 'dashboard_live_session_history.json').read_text())
    assert history['sessions'][0]['key'] == 'live:1000000'
    assert history['sessions'][0]['metrics']['equity_jpy'] == '10000'
    assert state['fallback_segments']['1'] == 'keep'
    assert '前回比200円' in state['fallback_segments']['9']
    assert state['fallback_segments']['9'] != 'stale-live'
    assert state['live_fallback_started_at'] == 1000.0


def test_live_session_refresh_runs_after_activation_before_postswitch_fallback(tmp_path):
    g = _paper_setup(tmp_path)
    now = [datetime(2026, 9, 8, 22, tzinfo=ZoneInfo('Asia/Tokyo')).timestamp()]
    coord = FakeCoordinator(active='sorengame')
    order = []
    mgr = manager(g, clock=lambda: now[0],
                  sleep=lambda t: now.__setitem__(0, now[0] + 2000),
                  overlay=lambda g, p: None, speech=lambda g, t, **kw: None,
                  coordinator=coord)
    mgr._wait_for_speech = lambda state: True
    mgr._next_narration_item = lambda state, index: {
        'key': f'script:{index}', 'text': '本文', 'source': 'fallback'}

    def fallback(state):
        order.append('fallback')
        state['fallback_segments'] = {str(i): 'x' for i in range(1, 10)}
        mgr.save(state)
    mgr._ensure_fallback_script = fallback

    def refresh(state):
        order.append('refresh-active' if state.get('started_at') is not None else 'refresh-inactive')
        state['live_fallback_started_at'] = state.get('started_at')
    mgr._record_live_session_and_refresh_fallback = refresh

    orig_switch = coord.switch

    def switch(game):
        order.append(f'switch:{game}')
        return orig_switch(game)
    coord.switch = switch
    mgr._active_game = (
        lambda: 'sorengame' if not any(o.startswith('switch:') for o in order) else 'paper-view'
    )

    assert mgr.start() == 'completed'
    assert order[:3] == ['fallback', 'switch:paper-view', 'refresh-active']
    assert order[3] == 'fallback'


def test_live_interval_cursor_uses_numeric_trade_order_when_advancing(tmp_path):
    from docich.trading.corner_interval import get_cursor

    g = _paper_setup(tmp_path)
    mgr = manager(g)
    state = {'status': 'active', 'started_at': 100.0}
    db = mgr.trading_dir / 'paper.sqlite3'

    assert mgr._advance_interval_cursor(state, 'live', [200.0, 'OAS/JPY:999']) is True
    assert mgr._advance_interval_cursor(state, 'live', [200.0, 'OAS/JPY:1000']) is True
    assert get_cursor(db, 'live') == (200.0, 'OAS/JPY:1000')

    assert mgr._advance_interval_cursor(state, 'live', [200.0, 'OAS/JPY:999']) is True
    assert get_cursor(db, 'live') == (200.0, 'OAS/JPY:1000')
