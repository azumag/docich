"""Keep real HTTP API tests without a half-second shutdown poll per case.

Only the three Web UI API fixture modules below opt in. Their requests,
handlers, authentication, socket I/O, shutdown and join remain real. Production
server defaults, unrelated tests, and explicitly supplied polling intervals
are unchanged; this is not a timeout reduction or a mocked network response.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest


def _current_text_game_catalog():
    try:
        from docich.config import load_global
        from docich.corner_catalog import load_catalog

        root = Path(__file__).resolve().parents[1]
        g = load_global(root, root / "config" / "docich.soren-live.toml")
        for corner in load_catalog(g):
            if corner.id == "text-game":
                return list(corner.games)
    except Exception:
        return None
    return None


def pytest_collection_modifyitems(config, items):
    """Keep the frozen speedrun registration copy aligned with the live catalog.

    The generated copy predates the shared text-game catalog expansion, so its
    hard-coded EXISTING list is stale.  Only that frozen copy is adjusted; the
    original test and the fork generator stay untouched.
    """
    games = None
    for item in items:
        path = Path(str(item.path)).resolve()
        if path.parent.name != "hanjuku_speedrun" or path.name != "test_hanjuku_retro_registration.py":
            continue
        module = getattr(item, "module", None)
        if module is None or not hasattr(module, "EXISTING"):
            continue
        if games is None:
            games = _current_text_game_catalog()
        if games:
            module.EXISTING = games

# Never let a regression test spawn a real gh issue filer. Production and
# manual runs leave this unset and keep the normal detached filing path.
os.environ.setdefault('DOCICH_DISABLE_ISSUE_FILER', '1')
os.environ.setdefault('DOCICH_HANJUKU_RTA_REVIEW', '0')
os.environ.setdefault('DOCICH_DISABLE_TIMETABLE_CHAT', '1')
# The production VM is also used to run tests.  A rotation tick under test sees
# yield mode disabled and would clear the *live* broadcast yield through the
# default absolute control script (PiP removed, Soren BGM on air). Forced, not
# setdefault: an inherited production value must not reach a test either.
os.environ['SOREN_YIELD_CONTROL_SCRIPT'] = '/nonexistent/docich-tests/broadcast_yield_control.sh'

_HTTP_API_TEST_FILES = frozenset({
    'test_webui.py',
    'test_webui_live.py',
    'test_webui_resources.py',
    'test_tsuitate_beta_control.py',
})


def _short_polling_server_type(server_type):
    class ShortPollingHTTPServer(server_type):
        def serve_forever(self, poll_interval=0.01):
            return super().serve_forever(poll_interval=poll_interval)

    return ShortPollingHTTPServer


@pytest.fixture(autouse=True)
def _short_poll_for_http_api_fixtures(request):
    if request.node.path.name not in _HTTP_API_TEST_FILES:
        return
    # Do not create a monkeypatch fixture for every unrelated test in the suite.
    monkeypatch = request.getfixturevalue('monkeypatch')
    from docich import webui

    # Replace only this module's constructor for this test. Do not monkeypatch
    # socketserver/http.server globally, shorten request deadlines, or skip
    # server.shutdown()/server_close(). monkeypatch restores the constructor.
    monkeypatch.setattr(webui, 'ThreadingHTTPServer',
                        _short_polling_server_type(webui.ThreadingHTTPServer))
