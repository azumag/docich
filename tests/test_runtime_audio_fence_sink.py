"""Queue sink and player behaviour of the runtime audio fence.

Moved from soviet_now, which now only delegates here (ADR 0006).
"""
import importlib.util
import json
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('fence', ROOT / 'src/docich/runtime_audio_fence.py')
fence = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fence)


class HanjukuAudioFenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='hanjuku-audio-fence-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = self.root / 'state'
        (self.state / 'locks').mkdir(parents=True)
        (self.state / 'locks/game-switch.lock').touch()
        self.identity = dict(game='hanjuku-hero', runtime_id='g3-abcdef', generation=3,
                             lease_id='lease-3', expires_at=time.time() + 30)
        self.canonical = self.state / 'game_switch.json'
        self.run = self.state / 'runtimes/g3-abcdef/hanjuku_run.json'
        self.run.parent.mkdir(parents=True)
        self.set_state()
        self.target = self.root / 'comment_announce_1_hanjuku_commentary.txt'
        self.target.write_text('戦闘状況を確認しています。')
        fence.sidecar(self.target).write_text(json.dumps(self.identity))
        (self.root / 'tmp/.say_queue').mkdir(parents=True)
        self.env = dict(os.environ, ELOOP_LIB_DIR=str(ROOT),
                        SOREN_ACTIVE_GAME_CONTEXT_FILE=str(self.canonical),
                        OUTBOUND_CHAT_QUEUE_DIR=str(self.root / 'outbound'),
                        COMMENT_QUEUE_DIR=str(self.root / 'queue'),
                        COMMENT_AUDIO_DEDUP_TTL_SEC='0')
        (self.root / 'queue').mkdir()

    def set_state(self, *, lease=None, terminal=None, phase='ready'):
        active = {key: self.identity[key] for key in fence.KEYS}
        if lease:
            active['lease_id'] = lease
        self.canonical.write_text(json.dumps(dict(phase=phase, active=active)))
        self.run.write_text(json.dumps(dict(active, playing=True, terminal_reason=terminal)))

    def shell(self, script, *args):
        return subprocess.run(['bash', '-c', script, '_', *map(str, args)],
                              cwd=self.root, env=self.env, capture_output=True, text=True, timeout=8)

    def test_active_and_ordinary_items_remain_compatible(self):
        fence.check(self.canonical, self.target)
        fence.check(self.root / 'missing', self.root / 'ordinary.txt')
        result = self.shell('source "$1/lib/outbound_queue.sh"; enqueue_audio_text ordinary old_source 1', ROOT)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(list((self.root / 'queue').glob('*.txt'))), 1)
        self.assertEqual(len(list((self.root / 'queue').glob('*.runtime_fence.json'))), 0)

    def test_expiry_boundary_matches_docich_max_age_120_seconds(self):
        now = 1_800_000_000.0
        with patch.object(fence.time, 'time', return_value=now):
            for ttl in (5, 61, 119.9, 120):
                with self.subTest(ttl=ttl):
                    value = dict(self.identity, expires_at=now + ttl)
                    self.assertEqual(fence.validate(value), value)
            for ttl in (0, 120.1, 121):
                with self.subTest(ttl=ttl):
                    with self.assertRaises(ValueError):
                        fence.validate(dict(self.identity, expires_at=now + ttl))

    def test_identity_terminal_corruption_and_expiry_fail_closed(self):
        for change in ({'lease_id': 'other'}, {'runtime_id': 'g4-aaaaaa'}, {'generation': 4},
                       {'expires_at': time.time() - 1}, {'expires_at': float('nan')},
                       {'generation': True}, {'runtime_id': '../../elsewhere'}):
            with self.subTest(change=change):
                fence.sidecar(self.target).write_text(json.dumps(dict(self.identity, **change)))
                with self.assertRaises((ValueError, OSError)):
                    fence.check(self.canonical, self.target)
        fence.sidecar(self.target).write_text(json.dumps(self.identity))
        for reason in ('game_over', 'screen_stalled', 'unknown_terminal'):
            self.set_state(terminal=reason)
            with self.assertRaises(ValueError):
                fence.check(self.canonical, self.target)
        self.set_state()
        run = json.loads(self.run.read_text())
        run['terminal_candidate'] = True
        self.run.write_text(json.dumps(run))
        with self.assertRaises(ValueError):
            fence.check(self.canonical, self.target)
        self.set_state(phase='draining')
        with self.assertRaises(ValueError):
            fence.check(self.canonical, self.target)
        fence.sidecar(self.target).unlink()
        with self.assertRaises(OSError):
            fence.check(self.canonical, self.target)

    def test_locked_transition_fails_without_wait(self):
        import fcntl
        with (self.state / 'locks/game-switch.lock').open('rb') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            started = time.monotonic()
            with self.assertRaises(BlockingIOError):
                fence.check(self.canonical, self.target)
            self.assertLess(time.monotonic() - started, .2)

    def _sleeper(self, name, seconds=30):
        player = self.root / name
        player.write_text('import os, time\nfrom pathlib import Path\n'
                          f'Path("{name}.started").write_text(str(os.getpid()))\n'
                          f'time.sleep({seconds})\n')
        return [sys.executable, str(ROOT / 'src/docich/runtime_audio_fence.py'), 'play',
                str(self.canonical), str(self.target), '--', sys.executable, str(player)]

    def _wait_for(self, path, timeout=3):
        deadline = time.monotonic() + timeout
        while not path.exists() and time.monotonic() < deadline:
            time.sleep(.02)
        return path.exists()

    def test_expiry_gates_start_but_never_cuts_a_line_already_playing(self):
        stale = dict(self.identity, expires_at=time.time() - 1)
        fence.sidecar(self.target).write_text(json.dumps(stale))
        with self.assertRaises(ValueError):
            fence.check(self.canonical, self.target)
        # The in-flight re-check only needs liveness, so a line that already
        # started speaks to the end instead of being cut at the deadline.
        fence.active(self.canonical, stale, enforce_expiry=False)
        fence.sidecar(self.target).write_text(json.dumps(dict(self.identity, expires_at=time.time() + .8)))
        proc = subprocess.Popen(self._sleeper('expiry_player'), cwd=self.root)
        try:
            self.assertTrue(self._wait_for(self.root / 'expiry_player.started'))
            time.sleep(2)                       # past expires_at
            self.assertIsNone(proc.poll(), 'expiry must not cut a line already speaking')
            self.set_state(terminal='game_over')  # a real fence loss still stops it
            self.assertEqual(proc.wait(timeout=6), 75)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

    def test_brief_exclusive_hold_is_tolerated_and_a_sustained_one_drops_the_player(self):
        import fcntl
        lock_path = self.state / 'locks/game-switch.lock'
        proc = subprocess.Popen(self._sleeper('burst_player'), cwd=self.root)
        try:
            self.assertTrue(self._wait_for(self.root / 'burst_player.started'))
            with lock_path.open('rb') as burst:
                fcntl.flock(burst.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                release = threading.Timer(.2, lambda: fcntl.flock(burst.fileno(), fcntl.LOCK_UN))
                release.start()
                time.sleep(1.2)                 # coordinator-tick sized burst
                release.join()
            self.assertIsNone(proc.poll(), 'a momentary exclusive hold must not cut playback')
            with lock_path.open('rb') as held:
                fcntl.flock(held.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                self.assertEqual(proc.wait(timeout=8), 75)
                owned = int((self.root / 'burst_player.started').read_text())
                with self.assertRaises(ProcessLookupError):
                    os.kill(owned, 0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

    def test_the_speedrun_corner_speaks_through_the_same_source(self):
        # Every speedrun line was refused (g1841, 2026-12-24: the split time
        # of chapter 1 was dropped five times), so the corner stayed silent.
        self.identity = dict(self.identity, game='hanjuku-speedrun')
        self.set_state()
        result = self.shell(
            'source "$1/lib/outbound_queue.sh"; enqueue_audio_text text hanjuku_commentary "" "$2"',
            ROOT, json.dumps(self.identity))
        self.assertEqual(result.returncode, 0, result.stderr)
        target, = (self.root / 'queue').glob('*.txt')
        fence.check(self.canonical, target)
        self.set_state(terminal='game_over')
        with self.assertRaises(ValueError):
            fence.check(self.canonical, target)

    def test_invalid_enqueue_cannot_publish_unfenced_or_inject_path(self):
        for source, value in [('hanjuku:commentary', ''), ('hanjuku_commentary', ''), ('other', json.dumps(self.identity)),
                              ('../evil', ''), ('hanjuku_commentary', json.dumps(dict(self.identity, path='/tmp/no')) )]:
            result = self.shell('source "$1/lib/outbound_queue.sh"; enqueue_audio_text text "$2" "" "$3"', ROOT, source, value)
            self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list((self.root / 'queue').iterdir()), [])

    def test_player_not_started_after_tts_wait_and_stopped_on_terminal(self):
        player = self.root / 'player.py'
        player.write_text('import os, time\nfrom pathlib import Path\nPath("started").write_text(str(os.getpid()))\ntime.sleep(5)\n')
        command = [sys.executable, str(ROOT / 'src/docich/runtime_audio_fence.py'), 'play',
                   str(self.canonical), str(self.target), '--', sys.executable, str(player)]
        self.set_state(lease='replacement')
        result = subprocess.run(command, cwd=self.root, capture_output=True, timeout=3)
        self.assertEqual(result.returncode, 75)
        self.assertFalse((self.root / 'started').exists())
        self.set_state()
        proc = subprocess.Popen(command, cwd=self.root)
        try:
            deadline = time.monotonic() + 3
            while not (self.root / 'started').exists() and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue((self.root / 'started').exists())
            self.set_state(terminal='game_over')
            self.assertEqual(proc.wait(timeout=2), 75)
            owned_pid = int((self.root / 'started').read_text())
            with self.assertRaises(ProcessLookupError):
                os.kill(owned_pid, 0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

    def test_interrupt_reaps_only_the_owned_player(self):
        code = 'import os,time; from pathlib import Path; Path("owned_pid").write_text(str(os.getpid())); time.sleep(5)'
        proc = subprocess.Popen([sys.executable, str(ROOT / 'src/docich/runtime_audio_fence.py'), 'play',
                                 str(self.canonical), str(self.target), '--', sys.executable, '-c', code],
                                cwd=self.root)
        try:
            deadline = time.monotonic() + 3
            while not (self.root / 'owned_pid').exists() and time.monotonic() < deadline:
                time.sleep(.02)
            self.assertTrue((self.root / 'owned_pid').exists())
            proc.terminate()
            self.assertEqual(proc.wait(timeout=2), 75)
            with self.assertRaises(ProcessLookupError):
                os.kill(int((self.root / 'owned_pid').read_text()), 0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


class TrpgRuntimeAudioFenceTests(unittest.TestCase):
    """The TRPG corner shares the sink with Hanjuku but has its own run file."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='trpg-audio-fence-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = self.root / 'state'
        (self.state / 'locks').mkdir(parents=True)
        (self.state / 'locks/game-switch.lock').touch()
        self.identity = dict(game='trpg-view', runtime_id='g7-abcdef12', generation=4,
                             lease_id='lease-4', expires_at=time.time() + 30)
        self.canonical = self.state / 'game_switch.json'
        self.run_file = self.state / 'runtimes/g7-abcdef12/trpg_session.json'
        self.run_file.parent.mkdir(parents=True)
        self.set_state()
        self.target = self.root / 'comment_announce_1_trpg:scene.txt'
        self.target.write_text('シーン「城の地下」です。')
        fence.sidecar(self.target).write_text(json.dumps(self.identity))
        self.env = dict(os.environ, ELOOP_LIB_DIR=str(ROOT),
                        SOREN_ACTIVE_GAME_CONTEXT_FILE=str(self.canonical),
                        OUTBOUND_CHAT_QUEUE_DIR=str(self.root / 'outbound'),
                        COMMENT_QUEUE_DIR=str(self.root / 'queue'),
                        COMMENT_AUDIO_DEDUP_TTL_SEC='0')
        (self.root / 'queue').mkdir()

    def set_state(self, *, lease=None, phase='ready', session_phase='SCENE'):
        active = {key: self.identity[key] for key in fence.KEYS}
        if lease:
            active['lease_id'] = lease
        self.canonical.write_text(json.dumps(dict(phase=phase, active=active)))
        self.run_file.write_text(json.dumps(dict(active, state=dict(phase=session_phase))))

    def shell(self, script, *args):
        return subprocess.run(['bash', '-c', script, '_', *map(str, args)],
                              cwd=self.root, env=self.env, capture_output=True, text=True, timeout=8)

    def test_trpg_fence_is_accepted_and_publishes_a_sidecar(self):
        result = self.shell(
            'source "$1/lib/outbound_queue.sh"; enqueue_audio_text text trpg:scene "" "$2"',
            ROOT, json.dumps(self.identity))
        self.assertEqual(result.returncode, 0, result.stderr)
        target, = (self.root / 'queue').glob('*.txt')
        self.assertEqual(json.loads(fence.sidecar(target).read_text())['game'], 'trpg-view')

    def test_trpg_fence_is_rejected_for_another_games_source(self):
        # A Hanjuku fence must not be accepted for a TRPG source and the
        # other way round; the fence only belongs to its own namespace.
        for source, identity in (('trpg:scene', self.identity),
                                 ('hanjuku_commentary', dict(self.identity, game='hanjuku-hero'))):
            with self.subTest(source=source):
                result = self.shell(
                    'source "$1/lib/outbound_queue.sh"; enqueue_audio_text text "$2" "" "$3"',
                    ROOT, source, json.dumps(identity))
                self.assertEqual(result.returncode, 0, result.stderr)
        # A TRPG fence on a Hanjuku source is rejected outright.
        result = self.shell(
            'source "$1/lib/outbound_queue.sh"; enqueue_audio_text text hanjuku_commentary "" "$2"',
            ROOT, json.dumps(self.identity))
        self.assertNotEqual(result.returncode, 0)

    def test_trpg_source_without_fence_is_refused(self):
        result = self.shell(
            'source "$1/lib/outbound_queue.sh"; enqueue_audio_text text trpg:scene', ROOT)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(list((self.root / 'queue').iterdir()), [])

    def test_trpg_fence_required_even_without_sidecar(self):
        # Old producer form: a TRPG-named item with no sidecar must still be
        # treated as fence-required, so an unfenced stale item cannot be played
        # after the run ended (the new P2). Hanjuku-unrelated normal comments
        # keep their unfenced behaviour.
        for suffix in ('.txt', '.playing'):
            with self.subTest(suffix=suffix):
                target = self.root / ('comment_announce_999_trpg:scene' + suffix)
                target.write_text('旧世代のTRPG実況です。')
                self.assertTrue(fence.required(target))
                with self.assertRaises(OSError):
                    fence.check(self.canonical, target)
        # A plain (non-TRPG, non-Hanjuku) item without a sidecar stays unfenced.
        plain = self.root / 'comment_announce_999_other.txt'
        plain.write_text('通常コメントです。')
        self.assertFalse(fence.required(plain))

    def test_terminal_trpg_session_cannot_start_its_narration(self):
        for phase in ('END', 'FAILED', 'TIMEOUT'):
            with self.subTest(phase=phase):
                self.set_state(session_phase=phase)
                with self.assertRaises(ValueError):
                    fence.active(self.canonical, self.identity)

    def test_live_trpg_session_can_start_its_narration(self):
        for phase in ('IDLE', 'SCENE', 'CHOICE', 'RESOLVE', 'CLIMAX', 'REVEAL'):
            with self.subTest(phase=phase):
                self.set_state(session_phase=phase)
                fence.active(self.canonical, self.identity)

    def test_old_trpg_run_loses_the_fence_after_a_switch(self):
        self.set_state(lease='new-lease')
        with self.assertRaises(ValueError):
            fence.active(self.canonical, self.identity)

    def test_dedup_scope_lets_the_same_text_speak_in_another_scene(self):
        # Without a scope the text hash is global, so the second scene drops
        # the same sentence.  A per-scene scope keeps the in-scene guard and
        # lets the legitimate repeat through.
        self.env = dict(self.env, COMMENT_AUDIO_DEDUP_TTL_SEC='120')
        fence_json = json.dumps(self.identity)
        first = self.shell(
            'source "$1/lib/outbound_queue.sh"; enqueue_audio_text 同じ文 trpg:scene "" "$2" scene-1',
            ROOT, fence_json)
        self.assertEqual(first.returncode, 0, first.stderr)
        again = self.shell(
            'source "$1/lib/outbound_queue.sh"; enqueue_audio_text 同じ文 trpg:scene "" "$2" scene-1',
            ROOT, fence_json)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertEqual(len(list((self.root / 'queue').glob('*.txt'))), 1)
        other = self.shell(
            'source "$1/lib/outbound_queue.sh"; enqueue_audio_text 同じ文 trpg:scene "" "$2" scene-2',
            ROOT, fence_json)
        self.assertEqual(other.returncode, 0, other.stderr)
        self.assertEqual(len(list((self.root / 'queue').glob('*.txt'))), 2)


    def consume_queue(self, after_claim=''):
        # Real consumer (broadcast/comment_lib.sh::_play_comment_queue) with a
        # recording player stub; unrelated TTS/mode/metadata boundaries stay
        # inert, exactly like the Hanjuku suite's harness.
        (self.root / 'tmp/.say_queue').mkdir(parents=True, exist_ok=True)
        say = self.root / 'say_enqueue.sh'
        say.write_text('#!/bin/bash\nprintf \'%s\\n\' "$*" >> played.log\n')
        say.chmod(0o755)
        return self.shell('''source "$1/broadcast/comment_lib.sh"
COMMENT_PLAYED_HASHES_FILE=hashes
RADIO_SAY_RATE=120
_cp_my_pid=$$
_broadcast_read_expected_mode() { :; }
_broadcast_host_mode() { echo main; }
_broadcast_clear_expected_mode() { :; }
_comment_clear_generation_meta() { :; }
_comment_meta_sidecar_path() { echo nonexistent; }
_comment_has_bilingual_speech() { return 1; }
_comment_declares_bilingual_speech() { return 1; }
_comment_generation_debug_summary() { %s :; }
_remember_spoken_comment() { :; }
_play_deferred_radio_queue_once() { :; }
_play_comment_queue
''' % after_claim, ROOT)

    # --- Run-record size boundaries (#2548 review 2 P2) -----------------------

    def _write_session(self, total_bytes):
        record = {key: self.identity[key] for key in fence.KEYS}
        record['state'] = {'phase': 'SCENE'}
        record['pad'] = ''
        record['pad'] = 'x' * max(0, total_bytes - len(json.dumps(record)))
        return json.dumps(record)

    def test_trpg_session_record_size_boundaries(self):
        # A legal TRPG session embeds the scenario twice and can pass the old
        # 64 KiB generic cap; the fence reads the same 2 MiB budget docich
        # caps the session at, and still refuses one byte more.
        for total in (65536, 65537, 2 * 1024 * 1024):
            with self.subTest(total=total):
                self.run_file.write_text(self._write_session(total), encoding='utf-8')
                fence.active(self.canonical, self.identity)
        self.run_file.write_text(self._write_session(2 * 1024 * 1024 + 1), encoding='utf-8')
        with self.assertRaises(ValueError):
            fence.active(self.canonical, self.identity)

    def test_hanjuku_and_canonical_caps_are_not_loosened(self):
        # The TRPG budget must not widen the Hanjuku run-record cap or the
        # canonical state-file cap (Hanjuku safety guards stay as-is).
        hanjuku = dict(self.identity, game='hanjuku-hero',
                       runtime_id='g8-abcdef01', lease_id='lease-8')
        active = {key: hanjuku[key] for key in fence.KEYS}
        run = self.state / 'runtimes' / 'g8-abcdef01' / 'hanjuku_run.json'
        run.parent.mkdir(parents=True)
        canonical = self.state / 'hanjuku_switch.json'
        canonical.write_text(json.dumps(dict(phase='ready', active=active)))
        run.write_text(json.dumps(dict(active, playing=True)))
        fence.active(canonical, hanjuku)      # a small record still passes
        run.write_text(json.dumps(dict(active, playing=True, pad='x' * 70000)))
        with self.assertRaises(ValueError):
            fence.active(canonical, hanjuku)
        run.write_text(json.dumps(dict(active, playing=True)))
        canonical.write_text(json.dumps(dict(phase='ready', active=active,
                                             filler='y' * 70000)))
        with self.assertRaises(ValueError):
            fence.active(canonical, hanjuku)


if __name__ == '__main__':
    unittest.main()
