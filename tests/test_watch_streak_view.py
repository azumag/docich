"""Read-only 連続視聴ランキング view and program-adapter contracts."""
from __future__ import annotations

import http.client
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import uuid

import pytest
from http.server import ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich import watch_streak_leaderboard as lb  # noqa: E402
from docich import watch_streak_view as view  # noqa: E402
from docich.adapters import make_coordinator_adapter  # noqa: E402
from docich.adapters import program  # noqa: E402
from docich.adapters.base import AdapterError  # noqa: E402
from docich.game_switch import RuntimeSpec  # noqa: E402
from docich.naming import runtime_names  # noqa: E402


def _global(tmp_path):
    (tmp_path / "docich.toml").write_text("", encoding="utf-8")
    return SimpleNamespace(
        state_dir=tmp_path / "run",
        config_path=tmp_path / "docich.toml",
        display=SimpleNamespace(
            name=":98", width=1280, height=720,
            viewport_x=0, viewport_y=90,
            viewport_width=960, viewport_height=540,
        ),
    )


def _spec(tmp_path, *, generation=4, runtime_id="g4-a1b2c3d4"):
    names = runtime_names(generation)
    return RuntimeSpec(
        game=view.VIEW_NAME, adapter="program", generation=generation,
        runtime_id=runtime_id, lease_id=str(uuid.uuid4()),
        runtime_dir=tmp_path / "run" / "runtimes" / runtime_id,
        game_window=names.game_window, agent_window=names.agent_window,
        adapter_session=names.adapter_session,
    )


def _get(port, path):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        return response.status, response.read().decode("utf-8")
    finally:
        connection.close()


@pytest.fixture
def served(tmp_path):
    state = tmp_path / "run"
    state.mkdir(parents=True)
    lb.record_lines(state, [
        "[視聴記録] nimdavirus: 55連続視聴を達成しました",
        "[視聴記録] alice: 120連続視聴を達成しました",
    ], now=10)
    lease = str(uuid.uuid4())
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        view.handler_for(state, "g4-view", generation=4, lease_id=lease),
    )
    server.daemon_threads = False
    worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
    worker.start()
    try:
        yield state, server.server_port, lease
    finally:
        server.shutdown()
        server.server_close()
        worker.join(5.0)


def test_board_projects_ranking_and_bounds(tmp_path):
    state = tmp_path / "run"
    state.mkdir()
    data = view.board(state, clock=lambda: 1234.0)
    assert data["ok"] is True and data["updated_at"] == 1234
    assert data["ranking"] == [{"rank": 1, "user_name": "nimdavirus", "streak": 50}]
    lb.record_lines(state, ["[視聴記録] alice: 80連続視聴を達成しました"], now=1)
    data = view.board(state, limit=1)
    assert data["ranking"] == [{"rank": 1, "user_name": "alice", "streak": 80}]
    assert data["viewers"] == 2
    with pytest.raises(view.WatchStreakViewError):
        view.board(state, limit=0)
    with pytest.raises(view.WatchStreakViewError):
        view.board(state, limit=view.MAX_LIMIT_BOUND + 1)


def test_view_serves_broadcast_html_and_runtime_bound_api(served):
    _state, port, lease = served
    status, html = _get(port, "/broadcast")
    assert status == 200 and "連続視聴ランキング" in html
    assert 'lang="ja" translate="no"' in html
    assert '<meta name="google" content="notranslate">' in html

    status, raw = _get(port, "/api/watch-streak")
    data = json.loads(raw)
    assert status == 200 and data["ok"] is True
    assert (data["runtime_id"], data["generation"], data["lease_id"]) == ("g4-view", 4, lease)
    assert data["ranking"] == [
        {"rank": 1, "user_name": "alice", "streak": 120},
        {"rank": 2, "user_name": "nimdavirus", "streak": 55},
    ]
    status, _ = _get(port, "/nope")
    assert status == 404


def test_view_fails_closed_on_a_corrupt_ledger(tmp_path):
    state = tmp_path / "run"
    state.mkdir()
    (state / lb.FILE).write_text("{broken", encoding="utf-8")
    lease = str(uuid.uuid4())
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        view.handler_for(state, "g4-view", generation=4, lease_id=lease),
    )
    server.daemon_threads = False
    worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
    worker.start()
    try:
        status, raw = _get(server.server_port, "/api/watch-streak")
        data = json.loads(raw)
        assert status == 503 and data["ok"] is False
    finally:
        server.shutdown()
        server.server_close()
        worker.join(5.0)


def test_transient_read_failure_keeps_last_verified_ranking_briefly():
    """One loopback/ledger hiccup must not blank the ranking for a single poll.

    The rows are public, slowly changing ranking data.  The view may keep the
    last successfully rendered board for five seconds while marking it as
    reconfirming, but a continuing outage still has to fail closed.
    """
    import re
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not available")
    script = re.search(r"<script>(.*?)</script>", view.HTML, re.S)
    assert script is not None
    runner = ROOT / "tests" / "fixtures" / "watch_streak_view" / "poll_contract.js"
    result = subprocess.run(
        [node, str(runner)], input=json.dumps({"script": script.group(1)}),
        text=True, capture_output=True, timeout=15,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_display_name_is_bounded_and_control_free():
    assert view.display_name("  \u202eAli\u0000ce  ") == "Alice"
    assert view.display_name("\u200b") == "（表示名なし）"
    assert len(view.display_name("x" * 200)) == view.MAX_NAME_CHARS


def test_adapter_uses_viewport_and_rejects_a_corrupt_ledger(tmp_path, monkeypatch):
    monkeypatch.setattr(program, "_browser_bin", lambda: "/usr/bin/chromium")
    g = _global(tmp_path)
    spec = _spec(tmp_path)
    adapter = make_coordinator_adapter(g, spec)
    command = " ".join(adapter._viewer_command())
    assert "--app=http://127.0.0.1:" in command
    assert "--disable-translate" in command
    assert "--lang=ja-JP" in command
    assert "960" in command and "540" in command
    # The standard viewport keeps the status rails visible; it must not take
    # the full 1280x720 display reserved for approved fullscreen views.
    assert "1280" not in command and "720" not in command

    state = Path(g.state_dir)
    state.mkdir(parents=True)
    (state / lb.FILE).write_text("{broken", encoding="utf-8")
    with pytest.raises(AdapterError, match="連続視聴ランキング"):
        adapter.preflight(deadline=__import__("time").monotonic() + 5, cancel=None)
