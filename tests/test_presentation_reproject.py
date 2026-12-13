"""Opt-in bounded re-projection of the presenter's own player (#2097).

A shared output-display restart (`start_all.sh --supervisor`) kills the owned
projection ffplay while the private Xvfb/viewer and the game keep running. The
presenter must re-attach *its own* player to the same source window, bounded,
and must leave the failed state for the operator path when the budget runs out.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich.presentation import ReprojectPolicy  # noqa: E402

SCRIPT = Path(__file__).resolve().parents[1] / 'src' / 'docich' / 'presentation.py'


def _ffplay_stub(spawns: Path, fail_first: int, pids: Path | None = None) -> str:
    """Stub ffplay: counts its own spawns.

    The counter is published with ``os.replace`` so a concurrent reader never
    observes the truncated slice -- a plain ``write_text`` truncates before it
    writes and made the whole-CI run fail with ``int('')`` (#2305). When
    ``pids`` is given, every spawn also appends its pid there so a test can
    prove a killed player was not left behind as an orphan process.
    """
    record_pids = ''
    if pids is not None:
        record_pids = (
            f"        with open({str(pids)!r}, 'a') as stream:\n"
            "            stream.write(str(os.getpid()) + '\\n')\n"
        )
    return textwrap.dedent(f'''\
        #!/usr/bin/env python3
        import os
        import time
        from pathlib import Path
        counter = Path({str(spawns)!r})
        count = int(counter.read_text()) + 1 if counter.exists() else 1
        tmp = counter.with_name('%s.%d.tmp' % (counter.name, os.getpid()))
        tmp.write_text(str(count))
        os.replace(tmp, counter)
{record_pids}        if count <= {fail_first}:
            raise SystemExit(1)
        time.sleep(120)
    ''')


def _xdotool_stub_projection_visibility(spawns: Path,
                                        appear_from_spawn: int | None) -> str:
    """Stub xdotool whose *output-display* window appears only from a spawn on.

    The projection search (``search --onlyvisible --name`` for this presenter's
    title, on the output ``DISPLAY``) returns nothing until the ffplay spawn
    count reaches ``appear_from_spawn`` -- modelling a player that is alive but
    whose window never shows up on the recreated output display. ``None``
    means the window never appears. Source-display searches (the viewer's own
    ``--pid`` / ``^RetroArch`` lookups) always return the source window.
    """
    threshold = appear_from_spawn if appear_from_spawn is not None else 10 ** 9
    return textwrap.dedent(f'''\
        #!/usr/bin/env python3
        import sys
        from pathlib import Path
        if sys.argv[1] == 'search':
            if '--name' in sys.argv and any('docich' in arg for arg in sys.argv):
                counter = Path({str(spawns)!r})
                try:
                    count = int(counter.read_text())
                except (OSError, ValueError):
                    count = 0
                if count >= {threshold}:
                    print('4242')
            else:
                print('4242')
        else:
            print('WINDOW=4242'); print('WIDTH=256'); print('HEIGHT=224')
    ''')

XVFB = '''#!/usr/bin/env python3
import os, sys, time
fd = int(sys.argv[sys.argv.index('-displayfd') + 1])
os.write(fd, b'99\\n'); os.close(fd)
time.sleep(120)
'''
XDOTOOL = '''#!/usr/bin/env python3
import sys
if sys.argv[1] == 'search':
    print('4242')
else:
    print('WINDOW=4242'); print('WIDTH=256'); print('HEIGHT=224')
'''


class ReprojectPolicyTests(unittest.TestCase):
    def test_first_loss_attempts_immediately_then_respects_the_interval(self):
        policy = ReprojectPolicy(window_s=60.0, interval_s=2.0, limit=4)
        policy.lost(100.0)
        self.assertTrue(policy.due(100.0))
        policy.attempted(100.0)
        self.assertFalse(policy.due(101.9))
        self.assertTrue(policy.due(102.0))

    def test_budget_stops_at_the_attempt_limit_and_the_window(self):
        limited = ReprojectPolicy(window_s=60.0, interval_s=0.0, limit=2)
        limited.lost(0.0)
        limited.attempted(0.0)
        limited.attempted(0.0)
        self.assertFalse(limited.due(0.0))
        expired = ReprojectPolicy(window_s=5.0, interval_s=0.0, limit=10)
        expired.lost(0.0)
        self.assertFalse(expired.due(5.1))

    def test_no_attempt_before_a_loss_and_reset_restores_the_budget(self):
        policy = ReprojectPolicy(window_s=60.0, interval_s=0.0, limit=2)
        self.assertFalse(policy.due(0.0))
        policy.lost(0.0)
        policy.attempted(0.0)
        policy.attempted(0.0)
        self.assertFalse(policy.due(0.0))
        policy.reset()
        self.assertFalse(policy.due(0.0), 'a reset budget waits for the next loss')
        policy.lost(10.0)
        self.assertTrue(policy.due(10.0))


class PresentationReprojectScript(unittest.TestCase):
    """Run the real script with stub X/ffplay binaries."""

    def _run(self, *, fail_first: int, flag: bool, window: float | None = None,
             interval: float | None = None,
             projection_appear_from_spawn: int | None = 0,
             record_pids: bool = False):
        """Run the presenter with stub binaries.

        ``projection_appear_from_spawn`` controls the output-display window:
        the default ``0`` keeps the historical always-visible stub, a positive
        count makes the window appear only from that ffplay spawn on, and
        ``None`` makes it never appear. ``record_pids`` makes every ffplay
        spawn append its pid to ``ffplay-pids`` next to the spawn counter.
        """
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        bin_dir = root / 'bin'
        bin_dir.mkdir()
        spawns = root / 'ffplay-count'
        xdotool_body = XDOTOOL
        if projection_appear_from_spawn != 0:
            xdotool_body = _xdotool_stub_projection_visibility(
                spawns, projection_appear_from_spawn)
        for name, body in (('Xvfb', XVFB), ('xdotool', xdotool_body)):
            path = bin_dir / name
            path.write_text(body)
            path.chmod(0o755)
        ffplay = bin_dir / 'ffplay'
        ffplay.write_text(_ffplay_stub(
            spawns, fail_first, root / 'ffplay-pids' if record_pids else None))
        ffplay.chmod(0o755)
        env = dict(os.environ, PATH=f'{bin_dir}{os.pathsep}{os.environ["PATH"]}')
        state = root / 'presentation.json'
        argv = [sys.executable, str(SCRIPT), '--display', ':0', '--title', 'docich-present-t',
                '--x', '0', '--y', '90', '--width', '960', '--height', '540',
                '--window-pattern', '^RetroArch', '--runtime-state', str(state)]
        if flag:
            argv.append('--reproject-on-player-loss')
        if window is not None:
            argv += ['--reproject-window-sec', str(window)]
        if interval is not None:
            argv += ['--reproject-interval-sec', str(interval)]
        argv += ['--', sys.executable, '-c', 'import time; time.sleep(120)']
        proc = subprocess.Popen(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, start_new_session=True)

        def stop():
            if proc.poll() is None:
                proc.send_signal(signal.SIGTERM)
            proc.communicate(timeout=15)
        self.addCleanup(stop)
        return proc, state, spawns

    def _wait_status(self, state: Path, wanted: set[str], timeout: float):
        limit = time.monotonic() + timeout
        seen = None
        while time.monotonic() < limit:
            if state.exists():
                try:
                    seen = json.loads(state.read_text()).get('status')
                except ValueError:
                    seen = None
                if seen in wanted:
                    return seen
            time.sleep(0.05)
        return seen

    def _wait_settled_spawns(self, spawns: Path, timeout: float,
                             stable_for: float = 1.5) -> int:
        """Return the spawn count once it has stopped growing.

        Both the poll sleep and the reader's retry budget are clamped to the
        caller's ``timeout``: a fixed sleep or a fixed retry budget must never
        stretch a short deadline (PR #2326 review).
        """
        limit = time.monotonic() + timeout
        last = self._read_spawn_count(spawns, deadline=limit)
        unchanged_since = time.monotonic()
        while True:
            remaining = limit - time.monotonic()
            if remaining <= 0:
                return last
            time.sleep(min(0.1, remaining))
            current = self._read_spawn_count(spawns, deadline=limit)
            if current != last:
                last = current
                unchanged_since = time.monotonic()
            elif time.monotonic() - unchanged_since >= stable_for:
                return last

    @staticmethod
    def _read_spawn_count(spawns: Path, attempts: int = 50,
                          delay: float = 0.005,
                          deadline: float | None = None) -> int:
        """Read the spawn counter, tolerating the not-yet-published file.

        The counter is written by a separate process, so an early poll can
        still find no file at all before the first publish. Retrying a bounded
        number of times keeps that start-up window from failing the poll loop
        (#2305). ``deadline`` (an absolute ``time.monotonic()`` stamp) clamps
        that budget to the caller's remaining time -- the reader never sleeps
        past it, so the retry budget cannot stretch a short deadline (PR #2326
        review). The publish itself is atomic (`os.replace`, see _ffplay_stub),
        so a reader never observes a truncated slice while a write is in
        flight; a counter that never becomes readable still raises after the
        attempts instead of hiding a real stall
        (test_read_spawn_count_gives_up_bounded_when_the_file_never_heals).
        """
        for _ in range(attempts):
            try:
                return int(spawns.read_text())
            except (ValueError, OSError):
                if deadline is None:
                    time.sleep(delay)
                    continue
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(delay, remaining))
        if not spawns.exists():
            return 0
        return int(spawns.read_text())

    def _wait_spawns(self, spawns: Path, count: int, timeout: float) -> int:
        """Wait for the ffplay stub to have been started `count` times."""
        limit = time.monotonic() + timeout
        seen = 0
        while time.monotonic() < limit:
            if spawns.exists():
                try:
                    seen = int(spawns.read_text())
                except ValueError:
                    seen = 0
                if seen >= count:
                    return seen
            time.sleep(0.05)
        return seen

    @staticmethod
    def _read_ffplay_pids(spawns: Path) -> list[int]:
        """Pids recorded by the ffplay stub, in spawn order."""
        path = spawns.with_name('ffplay-pids')
        if not path.exists():
            return []
        return [int(line) for line in path.read_text().splitlines() if line.strip()]

    def _wait_ffplay_pids(self, spawns: Path, count: int,
                          timeout: float) -> list[int]:
        """Wait until the ffplay stub has recorded `count` spawn pids."""
        limit = time.monotonic() + timeout
        pids: list[int] = []
        while time.monotonic() < limit:
            pids = self._read_ffplay_pids(spawns)
            if len(pids) >= count:
                return pids
            time.sleep(0.05)
        return pids

    @staticmethod
    def _pid_alive(pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True

    def _wait_pid_dead(self, pid: int, timeout: float) -> bool:
        limit = time.monotonic() + timeout
        while time.monotonic() < limit:
            if not self._pid_alive(pid):
                return True
            time.sleep(0.05)
        return not self._pid_alive(pid)

    def test_reproject_reattaches_the_owned_player_after_the_display_dies(self):
        proc, state, spawns = self._run(fail_first=1, flag=True)
        # The first player dies immediately (display restart); the presenter must
        # re-attach its own player and publish ready again.
        self.assertEqual(self._wait_spawns(spawns, 2, timeout=20), 2,
                         'exactly one re-projection')
        status = self._wait_status(state, {'ready'}, timeout=10)
        stderr = '' if proc.poll() is None else proc.communicate(timeout=5)[1]
        self.assertEqual(status, 'ready', stderr[-800:])
        time.sleep(1.0)
        self.assertEqual(spawns.read_text(), '2', 'no further re-projection while healthy')
        self.assertIsNone(proc.poll(), 'the presenter must keep supervising')

    def test_without_the_flag_the_failed_projection_is_left_alone(self):
        proc, state, spawns = self._run(fail_first=1, flag=False)
        status = self._wait_status(state, {'presentation_failed'}, timeout=10)
        self.assertEqual(status, 'presentation_failed')
        self.assertEqual(self._wait_spawns(spawns, 1, timeout=5), 1)
        time.sleep(3.0)
        self.assertEqual(spawns.read_text(), '1', 'no re-projection without the flag')
        self.assertEqual(json.loads(state.read_text()).get('status'), 'presentation_failed')
        self.assertIsNone(proc.poll())

    def test_reproject_gives_up_inside_the_window(self):
        # Every attempt dies: the presenter must retry inside the window, then
        # stop spawning, record the failure and keep running for the operator
        # path (a short window keeps this test fast; the default is 60s).
        proc, state, spawns = self._run(fail_first=99, flag=True, window=3.0, interval=0.3)
        settled = self._wait_settled_spawns(spawns, timeout=25)
        self.assertGreaterEqual(settled, 3, 'retries must happen inside the window')
        self.assertEqual(self._wait_status(state, {'presentation_failed'}, timeout=10),
                         'presentation_failed')
        self.assertEqual(self._read_spawn_count(spawns), settled, 'attempts stop at the window')
        self.assertEqual(json.loads(state.read_text()).get('status'), 'presentation_failed')
        self.assertIsNone(proc.poll())

    def test_reproject_kills_windowless_player_then_recovers_on_retry(self):
        # Spawn 1 (initial) dies with the output display. Spawn 2, the first
        # re-projected player, stays alive but its window never appears on the
        # output display: the presenter must terminate it instead of adopting
        # or orphaning it. Spawn 3 shows a window and must restore `ready`.
        proc, state, spawns = self._run(
            fail_first=1, flag=True, interval=0.3,
            projection_appear_from_spawn=3, record_pids=True)
        self.assertEqual(self._wait_spawns(spawns, 3, timeout=20), 3,
                         'initial player plus two re-projection attempts')
        status = self._wait_status(state, {'ready'}, timeout=10)
        stderr = '' if proc.poll() is None else proc.communicate(timeout=5)[1]
        self.assertEqual(status, 'ready', stderr[-800:])
        pids = self._wait_ffplay_pids(spawns, 3, timeout=5)
        self.assertEqual(len(pids), 3)
        self.assertTrue(self._wait_pid_dead(pids[1], timeout=5),
                        'the windowless first re-projection must be killed, '
                        'not left running')
        self.assertTrue(self._pid_alive(pids[2]),
                        'the recovered player must be the live spawn')
        time.sleep(1.0)
        self.assertEqual(spawns.read_text(), '3', 'no further re-projection while healthy')
        record = json.loads(state.read_text())
        self.assertEqual(record.get('status'), 'ready')
        self.assertEqual(len(record.get('groups', [])), 3,
                         'dead/replaced players must be pruned so groups stays at 3')
        self.assertEqual(record['groups'][2], pids[2])
        self.assertIsNone(proc.poll(), 'the presenter must keep supervising')

    def test_reproject_without_window_stays_failed_without_orphans(self):
        # Every re-projected player stays alive but no window ever appears on
        # the output display. Each attempt must be terminated by the presenter
        # itself; once the budget expires the failed state is kept and no
        # ffplay may survive as an orphan while the presenter runs on.
        proc, state, spawns = self._run(
            fail_first=1, flag=True, window=5.0, interval=0.3,
            projection_appear_from_spawn=None, record_pids=True)
        # stable_for must exceed one attempt's ~2s window wait, otherwise a
        # single in-flight (still window-polling) attempt looks settled.
        settled = self._wait_settled_spawns(spawns, timeout=30, stable_for=4.0)
        self.assertGreaterEqual(settled, 3,
                                'initial player plus retried re-projections')
        self.assertEqual(self._wait_status(state, {'presentation_failed'}, timeout=10),
                         'presentation_failed')
        self.assertEqual(self._read_spawn_count(spawns), settled,
                         'attempts stop at the window')
        pids = self._wait_ffplay_pids(spawns, settled, timeout=5)
        self.assertEqual(len(pids), settled)
        for pid in pids:
            self.assertTrue(self._wait_pid_dead(pid, timeout=5),
                            f'ffplay pid {pid} must not survive as an orphan')
        self.assertEqual(json.loads(state.read_text()).get('status'),
                         'presentation_failed')
        time.sleep(1.0)
        self.assertEqual(self._read_spawn_count(spawns), settled,
                         'no spawn after the budget expired')
        self.assertIsNone(proc.poll(), 'the presenter must keep running')


class SpawnCounterGuardTests(unittest.TestCase):
    """Regression: a torn counter read failed the whole-CI run (#2305)."""

    def test_read_spawn_count_retries_past_a_torn_write(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        counter = Path(tmp.name) / 'ffplay-count'
        counter.write_text('')  # the truncated slice a non-atomic writer leaves
        threading.Timer(0.03, lambda: counter.write_text('7')).start()
        self.assertEqual(PresentationReprojectScript._read_spawn_count(counter), 7)

    def test_read_spawn_count_gives_up_bounded_when_the_file_never_heals(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        counter = Path(tmp.name) / 'ffplay-count'
        counter.write_text('')
        with self.assertRaises(ValueError):
            PresentationReprojectScript._read_spawn_count(
                counter, attempts=3, delay=0.01)

    def test_ffplay_stub_publishes_the_counter_atomically(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        counter = root / 'ffplay-count'
        stub = root / 'ffplay'
        stub.write_text(_ffplay_stub(counter, fail_first=99))
        stub.chmod(0o755)
        proc = subprocess.Popen([sys.executable, str(stub)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)

        def stop():
            proc.kill()
            proc.communicate()
        self.addCleanup(stop)
        # A tight reader must never observe an empty/partial counter.
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and proc.poll() is None:
            value = PresentationReprojectScript._read_spawn_count(counter)
            self.assertGreaterEqual(value, 1)
        self.assertEqual(counter.read_text(), '1')
        self.assertEqual(list(root.glob('ffplay-count*.tmp')), [],
                         'the temp slice must not survive the rename')

    def test_ffplay_stub_never_truncates_the_live_counter(self):
        """The publish mechanism itself must not open the live counter.

        The torn read (#2305) is timing dependent, so the decisive check is
        the mechanism: the stub writes a private slice and publishes it with
        ``os.replace``, which leaves the live counter at either its previous
        value or the new one -- never empty. Reverting the stub to
        ``counter.write_text(str(count))`` fails this test, while the
        timed reader loops above still pass by luck.
        """
        stub = _ffplay_stub(Path('/tmp/unused/ffplay-count'), fail_first=1)
        self.assertIn('os.replace(tmp, counter)', stub)
        self.assertIn('tmp.write_text(str(count))', stub)
        self.assertNotIn('counter.write_text', stub)
        self.assertNotIn('counter.open(', stub)


class _FakeClock:
    """Deterministic ``monotonic``/``sleep`` pair for the deadline regressions.

    Times are rounded to nanoseconds so a sum of fake sleeps compares exactly
    against the deadline instead of drifting on binary rounding.
    """

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, delay: float) -> None:
        if delay < 0:
            raise AssertionError(f'negative sleep would move the clock back: {delay}')
        self.sleeps.append(delay)
        self.now = round(self.now + delay, 9)


class _UnpublishedCounter:
    """A counter that stays missing for its first ``missing_reads`` reads."""

    def __init__(self, missing_reads: int, value: str = '7') -> None:
        self.missing_reads = missing_reads
        self.value = value
        self.reads = 0

    def read_text(self) -> str:
        self.reads += 1
        if self.reads <= self.missing_reads:
            raise FileNotFoundError('the counter is not published yet')
        return self.value

    def exists(self) -> bool:
        return self.reads > self.missing_reads


class CallerDeadlineTests(unittest.TestCase):
    """A fixed sleep or retry budget must not stretch the caller's deadline.

    #2326 review: ``_wait_settled_spawns`` built ``limit`` and then called
    ``_read_spawn_count`` without it, so the fixed 50 x 5ms retry budget could
    overrun a short timeout by 20x; the fixed ``sleep(0.1)`` poll overran it on
    its own. Both are clamped to the deadline now. The fake clock keeps this
    deterministic instead of depending on real scheduling.
    """

    def setUp(self):
        # The script helpers only touch ``self._read_spawn_count``, so a bare
        # receiver exercises them without starting a presenter process.
        self.script = PresentationReprojectScript.__new__(PresentationReprojectScript)

    def _patch_clock(self, clock):
        module = sys.modules[__name__]
        original = module.time
        module.time = clock
        self.addCleanup(setattr, module, 'time', original)

    def test_poll_sleep_does_not_stretch_a_short_deadline(self):
        clock = _FakeClock()
        self._patch_clock(clock)
        counter = _UnpublishedCounter(missing_reads=0)
        settled = self.script._wait_settled_spawns(counter, timeout=0.01)
        self.assertEqual(settled, 7)
        self.assertLessEqual(clock.now, 0.01,
                             f'the poll sleep overran the deadline: {clock.sleeps}')

    def test_reader_budget_is_clamped_to_the_callers_deadline(self):
        clock = _FakeClock()
        self._patch_clock(clock)
        counter = _UnpublishedCounter(missing_reads=40)
        value = self.script._read_spawn_count(
            counter, deadline=clock.monotonic() + 0.01)
        self.assertEqual(value, 0, 'an unpublished counter is not a spawn count')
        self.assertLessEqual(clock.now, 0.01,
                             f'the retry budget overran the deadline: {clock.sleeps}')
        self.assertTrue(all(delay <= 0.01 for delay in clock.sleeps), clock.sleeps)

    def test_settled_wait_is_clamped_to_the_callers_deadline(self):
        clock = _FakeClock()
        self._patch_clock(clock)
        counter = _UnpublishedCounter(missing_reads=40)
        self.script._wait_settled_spawns(counter, timeout=0.01)
        self.assertLessEqual(clock.now, 0.01,
                             f'the wait overran the deadline: {clock.sleeps}')


if __name__ == '__main__':
    unittest.main()
