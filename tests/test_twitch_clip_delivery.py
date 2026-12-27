"""Clip HTTP/queue outcomes without contacting Twitch or sending chat."""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TOKEN_SENTINEL = "test-token-do-not-log"
ROTATED_TOKEN_SENTINEL = "fresh-rotated-token"
BEARER_PREFIX = "Authorization: " + "Bearer "



class TwitchClipHTTPSandbox(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="docich-clip-test-")
        self.addCleanup(self.temporary.cleanup)
        self.work = Path(self.temporary.name)
        for name in ("bin", "lib", "tmp/state"):
            (self.work / name).mkdir(parents=True, exist_ok=True)
        self.env = {
            "PATH": str(self.work / "bin") + os.pathsep + os.environ["PATH"],
            "TWITCH_CLIENT_ID": "test-client",
            "TWITCH_BROADCASTER_ID": "1234",
            "TWITCH_CLIP_TOKEN": TOKEN_SENTINEL,
            "TWITCH_CLIP_ENABLED": "1",
            "TWITCH_CLIP_POLL_MAX": "2",
            "TWITCH_CLIP_POLL_INTERVAL_SEC": "0",
            "SOVIET_CELEBRATION_BLUESKY_ENABLED": "0",
            "SOREN_ROOT": str(self.work),
        }
        shutil.copy(ROOT / "lib/curl_secure.sh", self.work / "lib/curl_secure.sh")
        (self.work / "lib/outbound_queue.sh").write_text(
            'enqueue_chat_message() { printf "%s\\n" "$1" >> chat.txt; }\n'
        )
        self.executable("bin/curl", """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
post = '-X' in args
assert '--connect-timeout' in args and '--max-time' in args
with open('http_calls.txt', 'a') as f:
    f.write(('POST' if post else 'GET') + '\\n')
assert not any(a.startswith('Authorization:') for a in args), 'authorization must not be in argv'
config = sys.stdin.read()
auth = ''
for line in config.splitlines():
    if line.startswith('header = "Authorization:'):
        auth = line[len('header = "'):-1]
with open('auth_headers.txt', 'a') as f:
    f.write(auth + '\\n')
mode_file = Path('http_mode.txt')
mode = mode_file.read_text().strip() if mode_file.exists() else 'success'
if post:
    if mode == 'timeout':
        print('000')
        sys.exit(28)
    if mode == 'dns':
        print('000')
        sys.exit(6)
    code = {'unavailable':'503', 'unauthorized':'401', 'rate_limit':'429'}.get(mode, '202')
    print(json.dumps({'data':[{'id':'TestClip'}]}))
    print(code)
elif mode == 'unconfirmed':
    print('{"data":[]}')
else:
    print(json.dumps({'data':[{'url':'https://clips.twitch.tv/TestClip'}]}))
""")

    def executable(self, path, source):
        target = self.work / path
        target.write_text(source)
        target.chmod(0o755)

    def run_shell(self, script):
        return subprocess.run(
            ["/bin/bash", "-c", script], cwd=self.work, env=self.env,
            text=True, capture_output=True, timeout=15,
        )

    def run_clip(self, mode="success"):
        (self.work / "http_mode.txt").write_text(mode)
        result = self.run_shell(f"bash {ROOT}/twitch_clip.sh celebration soviet")
        self.assertNotIn(TOKEN_SENTINEL, result.stdout + result.stderr)
        return result


class TwitchClipHTTPTests(TwitchClipHTTPSandbox):
    def test_confirmed_clip_is_enqueued_once(self):
        result = self.run_clip()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.work / "chat.txt").read_text(),
                         "celebration | https://clips.twitch.tv/TestClip\n")
        self.assertEqual((self.work / "http_calls.txt").read_text(), "POST\nGET\n")

    def test_rotated_token_in_runtime_env_file_wins_over_inherited_environment(self):
        (self.work / ".env").write_text("TWITCH" + "_CLIP" + "_TOKEN" + "=" + ROTATED_TOKEN_SENTINEL + "\n")
        result = self.run_clip()
        self.assertEqual(result.returncode, 0, result.stderr)
        headers = set((self.work / "auth_headers.txt").read_text().splitlines())
        self.assertEqual(headers, {BEARER_PREFIX + ROTATED_TOKEN_SENTINEL})

    def test_missing_credentials_is_not_success(self):
        self.env.pop("TWITCH_CLIP_TOKEN")
        result = self.run_clip()
        self.assertEqual(result.returncode, 78)
        self.assertFalse((self.work / "http_calls.txt").exists())

    def test_empty_quoted_clip_token_in_env_file_falls_back_to_bot_token(self):
        (self.work / ".env").write_text(
            "TWITCH_CLIP_TOKEN=\"\"\nTWITCH_BOT_TOKEN=fallback-bot-token\n",
            encoding="utf-8",
        )
        result = self.run_clip()
        self.assertEqual(result.returncode, 0, result.stderr)
        headers = set((self.work / "auth_headers.txt").read_text().splitlines())
        self.assertEqual(headers, {BEARER_PREFIX + "fallback-bot-token"})

    def test_missing_outbound_queue_helper_fails_before_creating_clip(self):
        (self.work / "lib/outbound_queue.sh").unlink()
        result = self.run_clip()
        self.assertEqual(result.returncode, 78)
        self.assertFalse((self.work / "http_calls.txt").exists())

    def test_explicit_rejections_and_connection_failure_are_retryable(self):
        for mode in ("unavailable", "rate_limit", "dns"):
            with self.subTest(mode=mode):
                result = self.run_clip(mode)
                self.assertEqual(result.returncode, 75, result.stderr)
                self.assertFalse((self.work / "chat.txt").exists())

    def test_authentication_rejection_is_not_success_or_retryable(self):
        self.assertEqual(self.run_clip("unauthorized").returncode, 78)

    def test_ambiguous_timeout_is_not_automatically_retryable(self):
        self.assertEqual(self.run_clip("timeout").returncode, 1)
        self.assertEqual((self.work / "http_calls.txt").read_text(), "POST\n")

    def test_unconfirmed_clip_never_posts_a_dead_link(self):
        result = self.run_clip("unconfirmed")
        self.assertEqual(result.returncode, 1)
        self.assertEqual((self.work / "http_calls.txt").read_text(), "POST\nGET\nGET\n")
        self.assertFalse((self.work / "chat.txt").exists())

    def test_accepted_receipt_resume_uses_auth_on_get_without_reposting(self):
        (self.work / "tools").mkdir()
        shutil.copy(ROOT / "tools/clip_receipt.py", self.work / "tools/clip_receipt.py")
        receipt = self.work / "receipt.json"
        setup = subprocess.run(
            ["python3", str(self.work / "tools/clip_receipt.py"), str(receipt), "accepted", "TestClip"],
            text=True, capture_output=True,
        )
        self.assertEqual(setup.returncode, 0, setup.stderr)
        result = self.run_shell(f"bash {ROOT}/twitch_clip.sh celebration soviet {receipt}")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.work / "http_calls.txt").read_text(), "GET\n")
        self.assertEqual((self.work / "auth_headers.txt").read_text(),
                         BEARER_PREFIX + TOKEN_SENTINEL + "\n")

    def test_standalone_copy_without_soren_root_uses_script_directory(self):
        standalone = self.work / "standalone"
        shutil.copytree(self.work / "lib", standalone / "lib")
        shutil.copytree(self.work / "bin", standalone / "bin")
        shutil.copy(ROOT / "twitch_clip.sh", standalone / "twitch_clip.sh")
        env = dict(self.env)
        env.pop("SOREN_ROOT", None)
        env["PATH"] = str(standalone / "bin") + os.pathsep + os.environ["PATH"]
        result = subprocess.run(
            ["/bin/bash", "./twitch_clip.sh", "celebration", "soviet"],
            cwd=standalone, env=env, text=True, capture_output=True, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((standalone / "chat.txt").read_text(),
                         "celebration | https://clips.twitch.tv/TestClip\n")


if __name__ == "__main__":
    unittest.main()
