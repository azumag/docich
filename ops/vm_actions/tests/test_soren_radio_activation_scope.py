import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import soren_radio_activation_scope as module

OLD = 'a' * 40
NEW = 'b' * 40
C1 = 'c' * 40
PROTECTED = 'core/config.sh'


def entry(filename, status='modified'):
    return {'filename': filename, 'status': status}


def comparison(files, commits=None, status='ahead', ahead_by=1, behind_by=0):
    commits = [{'sha': NEW}] if commits is None else commits
    return {
        'base_commit': {'sha': OLD},
        'merge_base_commit': {'sha': OLD},
        'status': status,
        'ahead_by': ahead_by,
        'behind_by': behind_by,
        'total_commits': len(commits),
        'commits': commits,
        'files': [entry(path) for path in files],
    }


def detail(sha, files):
    return {'sha': sha, 'files': files}


class RadioActivationScopeTest(unittest.TestCase):
    def test_fixed_path_classification(self):
        for path in (
            'broadcast/radio_engine.sh', 'broadcast/radio_state.sh',
            'broadcast/scheduler.sh', 'lib/outbound_queue.sh',
        ):
            with self.subTest(path=path):
                self.assertTrue(module.is_radio_runtime_path(path))
        for path in (
            'workers/radio_worker.sh', 'prompts/radio_weather.md', 'lib/radio_topics.py', 'twitch_chat.sh',
            'broadcast/comment.sh', 'core/config.sh', '', '/tmp/x', 'a\\b',
        ):
            with self.subTest(path=path):
                self.assertFalse(module.is_radio_runtime_path(path))

    def test_deferred_restarts_for_projected_radio_runtime(self):
        data = comparison(['broadcast/radio_engine.sh'])
        details = {NEW: detail(NEW, [entry('broadcast/radio_engine.sh'), entry('tests/test_radio.sh')])}
        self.assertEqual(module.classify_deferred(data, details, OLD, NEW), 'restart')

    def test_deferred_skips_unrelated_independent_projection(self):
        data = comparison(['twitch_chat_daemon.sh'])
        details = {NEW: detail(NEW, [entry('twitch_chat_daemon.sh')])}
        self.assertEqual(module.classify_deferred(data, details, OLD, NEW), 'skip')

    def test_eval_sourced_radio_file_is_exempt_from_cochange_hold(self):
        data = comparison(['broadcast/scheduler.sh'])
        details = {NEW: detail(NEW, [entry('broadcast/scheduler.sh'), entry(PROTECTED)])}
        self.assertEqual(module.classify_deferred(data, details, OLD, NEW), 'restart')

    def test_removed_eval_sourced_radio_file_is_held(self):
        data = comparison(['broadcast/scheduler.sh'])
        details = {NEW: detail(NEW, [entry('broadcast/scheduler.sh', 'removed'), entry(PROTECTED)])}
        self.assertEqual(module.classify_deferred(data, details, OLD, NEW), 'skip')

    def test_malformed_or_incomplete_detail_is_unknown(self):
        data = comparison(['broadcast/radio_engine.sh'])
        self.assertEqual(module.classify_deferred(data, {}, OLD, NEW), 'unknown')
        details = {NEW: detail(NEW, [entry('broadcast/radio_engine.sh')] * 300)}
        self.assertEqual(module.classify_deferred(data, details, OLD, NEW), 'unknown')

    def test_diverged_or_too_many_commits_are_not_projection_proof(self):
        diverged = comparison(['broadcast/radio_engine.sh'], status='diverged', behind_by=1)
        details = {NEW: detail(NEW, [entry('broadcast/radio_engine.sh')])}
        self.assertEqual(module.deferred_radio_runtime_projected(diverged, details, OLD, NEW), False)
        commits = [{'sha': NEW} for _ in range(51)]
        many = comparison(['broadcast/radio_engine.sh'], commits=commits, ahead_by=51)
        self.assertEqual(module.deferred_radio_runtime_projected(many, {}, OLD, NEW), False)


if __name__ == '__main__':
    unittest.main()
