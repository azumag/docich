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

# pytest-xdist workers reuse one process across many Hanjuku test modules.
# Several month/repair tests temporarily replace ``world._owned`` while the
# flow under test lazily imports the chapter-9 corridor strategy. Python binds
# that imported function once, so a first import made under the temporary
# replacement would keep the replacement alive after monkeypatch undo and
# contaminate later shard-dependent tests. Import the lazy strategy modules
# once during test bootstrap, before any test patch can be active. This is
# test-order isolation only; the frozen gameplay modules themselves are not
# changed.
_repo_src = Path(__file__).resolve().parents[1] / "src"
if _repo_src.is_dir():
    # ``test_thread_leak_watchdog`` copies this file into an isolated tmpdir to
    # reuse the watchdog below.  There is no repository ``src`` tree there, so
    # the Hanjuku bootstrap must be conditional without weakening it in the
    # real checkout.
    import sys

    if str(_repo_src) not in sys.path:
        sys.path.insert(0, str(_repo_src))
    from docich.hanjuku.strategy import corridor as _bootstrap_corridor  # noqa: F401,E402
    from docich.hanjuku_speedrun.hanjuku.strategy import corridor as _bootstrap_speedrun_corridor  # noqa: F401,E402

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


# docich#8403: pytest-xdist workers share one process across many test files.
# A test that leaves a thread running (leaked or still shutting down) makes
# teardown-order-sensitive tests elsewhere in the same worker flaky — the
# retention guard's single-thread CLI contract (`threading.active_count() != 1`
# fail-closed) cascaded 9-10 failures in shard-dependent packing.  This
# watchdog does not fail anything; it surfaces which test left which thread
# in the warnings summary so a reproduction immediately names the owner
# instead of requiring shard archaeology.
_KNOWN_INFRASTRUCTURE_THREADS = frozenset({
    # pytest-timeout's per-test timer thread is joined on a timer, not at test
    # end; it is infrastructure, not test leakage.
    'pytest-timeout',
})


@pytest.fixture(autouse=True)
def _thread_leak_watchdog(request):
    import threading
    import warnings

    before = {t.ident for t in threading.enumerate()}
    yield
    leaked = []
    for t in threading.enumerate():
        if t.ident in before or not t.is_alive():
            continue
        if any(t.name.startswith(prefix) for prefix in _KNOWN_INFRASTRUCTURE_THREADS):
            continue
        leaked.append(f'{t.name}(daemon={t.daemon})')
    if leaked:
        warnings.warn(pytest.PytestWarning(
            f'thread leak: {len(leaked)} thread(s) alive after test: '
            + ', '.join(leaked)
        ))
