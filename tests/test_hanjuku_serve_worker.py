"""常駐ワーカー(--serve)と250ms最短観測の回帰テスト。"""
import importlib.util
import json
import subprocess
import sys
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

spec = importlib.util.spec_from_file_location('hanjuku_bot_under_test', ROOT / 'brains' / 'hanjuku' / 'bot.py')
bot = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = bot
spec.loader.exec_module(bot)

from docich import config  # noqa: E402
from docich.adapters import base  # noqa: E402
from docich.agent import brains  # noqa: E402
from docich.hanjuku.os_layer.commands import pad  # noqa: E402


def menu_state():
    reading = {'kind': 'month_menu', 'menu': None, 'step': 8,
               'cursor': [64, 47], 'directions': ['up', 'down']}
    return {'step': 8, 'screen_kind': 'month_menu', 'policy': {},
            'menu_navigation_reading': reading}


class TestServeCadence(unittest.TestCase):
    def test_cursor_feedback_is_250_status_panel_250_default_1500(self):
        self.assertEqual(bot.observation_interval_ms(menu_state(), [pad('down')]), 250)
        panel = {'step': 8, 'screen_kind': 'text', 'policy': {},
                 'status_panel_feedback': {'step': 8, 'kind': 'text',
                                           'transition': 'general_status_open'}}
        self.assertEqual(bot.observation_interval_ms(panel, [pad('a')]), 250)
        self.assertEqual(bot.observation_interval_ms({'policy': {}}, []), 1500)


class TestServeMode(unittest.TestCase):
    def _serve(self, lines):
        proc = subprocess.Popen(
            [sys.executable, str(ROOT / 'brains' / 'hanjuku' / 'bot.py'), '--serve'],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            cwd=str(ROOT), text=True)
        out, _ = proc.communicate('\n'.join(lines) + '\n', timeout=120)
        return proc, out

    def test_ndjson_loop_answers_every_line_and_exits_on_eof(self):
        proc, out = self._serve(['not json', '{}'])
        rows = [json.loads(line) for line in out.splitlines() if line.strip()]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0].get('error'), 'invalid_json')
        self.assertEqual(rows[1]['actions'], [])
        self.assertEqual(proc.returncode, 0)

    def test_single_shot_mode_still_works(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / 'brains' / 'hanjuku' / 'bot.py')],
            input='{}', capture_output=True, text=True, cwd=str(ROOT), timeout=120)
        row = json.loads(proc.stdout.strip())
        self.assertEqual(row['actions'], [])
        self.assertEqual(proc.returncode, 2)


class TestSingleShotIntervalClamp(unittest.TestCase):
    """旧 run_agent 親(500/1500 のみ受理)との互換: 単発 main() は 250 を
    500 に丸め、serve() は 250 を維持する。"""

    def _payload_250(self, _obs):
        return ({'actions': [], 'observation_interval_ms': 250}, 0, set())

    def test_main_clamps_250_to_500(self):
        import contextlib
        import io
        orig = bot.decide_observation
        bot.decide_observation = self._payload_250
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                with unittest.mock.patch('sys.stdin', io.StringIO('{}')):
                    code = bot.main()
        finally:
            bot.decide_observation = orig
        row = json.loads(out.getvalue().strip())
        self.assertEqual(row['observation_interval_ms'], 500)
        self.assertEqual(code, 0)

    def test_serve_keeps_250(self):
        import contextlib
        import io
        orig = bot.decide_observation
        bot.decide_observation = self._payload_250
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                with unittest.mock.patch('sys.stdin', io.StringIO('{}\n')):
                    code = bot.serve()
        finally:
            bot.decide_observation = orig
        row = json.loads(out.getvalue().strip())
        self.assertEqual(row['observation_interval_ms'], 250)
        self.assertEqual(code, 0)


class TestServeRecycleDecisions(unittest.TestCase):
    def _serve_rows(self, decision, lines=2):
        import contextlib
        import io
        orig = bot.decide_observation
        bot.decide_observation = lambda _obs: ({'actions': [], 'observation_interval_ms': 250}, 0, {decision})
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                with unittest.mock.patch('sys.stdin', io.StringIO('{}\n' * lines)):
                    code = bot.serve()
        finally:
            bot.decide_observation = orig
        self.assertEqual(code, 0)
        return [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]

    def test_month_seen_does_not_recycle_the_worker(self):
        rows = self._serve_rows('month_seen')
        self.assertEqual(len(rows), 2)

    def test_month_done_and_chapter_seen_still_recycle_the_worker(self):
        self.assertEqual(len(self._serve_rows('month_done')), 1)
        self.assertEqual(len(self._serve_rows('chapter_seen')), 1)


class TestCommandBrainWorker(unittest.TestCase):
    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.repo_root = Path(self._tmp.name)
        self.g = config.load_global(self.repo_root)

    def tearDown(self):
        self._tmp.cleanup()

    def _game(self, command):
        return config.GameConfig(
            name='hanjuku-hero', title='t', adapter='retroarch',
            raw={'hanjuku': {'script_bot': True}},
            agent=config.GameAgentConfig(brain='command', command=command),
            path=self.repo_root / 'config' / 'games' / 'hanjuku-hero.toml')

    def _write_worker(self, body):
        path = self.repo_root / 'fake_worker.py'
        path.write_text(body)
        return path

    def test_persistent_worker_serves_multiple_observations_and_interval(self):
        worker = self._write_worker(
            'import sys, json\n'
            'for line in sys.stdin:\n'
            '    print(json.dumps({"actions": [], "observation_interval_ms": 250}), flush=True)\n')
        brain = brains.CommandBrain(self.g, self._game(f'{sys.executable} {worker}'))
        obs = base.Observation(game='hanjuku-hero', title='t', adapter='retroarch',
                               ts=time.time(), kind='text', text='x')
        first = brain._ensure_worker()
        for _ in range(3):
            self.assertEqual(brain.decide(obs), [])
            self.assertEqual(brain.observation_interval_ms, 250)
        self.assertIs(brain._ensure_worker(), first)  # 同一プロセスが再利用される
        brain._kill_worker()

    def test_dead_worker_is_restarted_on_next_observation(self):
        worker = self._write_worker(
            'import sys, json\n'
            'line = sys.stdin.readline()\n'
            'print(json.dumps({"actions": [], "observation_interval_ms": 500}), flush=True)\n'
            # 1応答で終了（recycle相当）→ 次観測で新規起動される
        )
        brain = brains.CommandBrain(self.g, self._game(f'{sys.executable} {worker}'))
        obs = base.Observation(game='hanjuku-hero', title='t', adapter='retroarch',
                               ts=time.time(), kind='text', text='x')
        self.assertEqual(brain.decide(obs), [])
        first = brain._worker
        self.assertEqual(brain.decide(obs), [])   # EOFを検出して再起動
        self.assertIsNotNone(brain._worker)
        self.assertIsNot(brain._worker, first)
        brain._kill_worker()


if __name__ == '__main__':
    unittest.main()
