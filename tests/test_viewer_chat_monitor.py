import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "viewer_chat_monitor.sh"


class ViewerChatMonitorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="viewer monitor 日本語 ")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.runtime = self.base / "runtime root"
        self.runtime.mkdir()
        (self.runtime / "tmp" / ".viewer_chat").mkdir(parents=True)
        self.source = self.runtime / "tmp" / ".viewer_chat" / "comment_context_history.log"
        self.output = self.runtime / "tmp" / "state" / "viewer_chat_monitor.json"

    def env(self, **extra):
        env = os.environ.copy()
        for key in (
            "VIEWER_CHAT_MONITOR_SOURCE",
            "VIEWER_CHAT_MONITOR_FILE",
            "VIEWER_CHAT_MONITOR_LOOKBACK",
            "COMMENT_CONTEXT_HISTORY_FILE",
            "ELOOP_LIB_DIR",
        ):
            env.pop(key, None)
        env["SOREN_ROOT"] = str(self.runtime)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env.update({key: str(value) for key, value in extra.items()})
        return env

    def run_monitor(self, mode="line", **env):
        return subprocess.run(
            ["bash", str(SCRIPT), mode],
            cwd=self.base,
            env=self.env(**env),
            capture_output=True,
            text=True,
            timeout=10,
        )

    def write_source(self, lines):
        self.source.write_text("".join(line + "\n" for line in lines), encoding="utf-8")

    def payload(self):
        return json.loads(self.output.read_text(encoding="utf-8"))

    def test_defaults_use_runtime_viewer_history_and_state_paths(self):
        self.write_source(["alice: hello world"])

        result = self.run_monitor()

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.strip(), "alice: hello world")
        payload = self.payload()
        self.assertEqual(payload["source"], os.path.realpath(self.source))
        self.assertEqual(payload["latest"], "alice: hello world")
        self.assertEqual(payload["count"], 1)
        self.assertIsInstance(payload["source_snapshot"], list)
        self.assertFalse((ROOT / "tmp" / "state").exists())
        self.assertFalse((ROOT / "lib" / "__pycache__" / "viewer_chat_cache.pyc").exists())

    def test_json_mode_outputs_same_payload_and_atomic_file_has_no_tmp_left(self):
        self.write_source(["alice: one", "bob: two"])

        result = self.run_monitor("json")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        printed = json.loads(result.stdout)
        written = self.payload()
        self.assertEqual(printed["latest"], written["latest"])
        self.assertEqual(printed["source_snapshot"], written["source_snapshot"])
        self.assertFalse(Path(str(self.output) + ".tmp").exists())

    def test_filters_operational_noise_urls_emotes_and_binary_noise(self):
        self.write_source([
            "StreamElements: bot message",
            "@alice: rare card を獲得しました",
            "bob: https://example.invalid/x",
            "carol: emoteTest",
            "dave: hello chat",
            "\x00\x01\x02binary: noise",
        ])

        result = self.run_monitor()

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        payload = self.payload()
        self.assertEqual(payload["count"], 1)
        self.assertEqual(payload["latest"], "dave: hello chat")

    def test_recent_is_limited_to_last_three_observer_comments(self):
        self.write_source([f"user{i}: message {i}" for i in range(5)])

        result = self.run_monitor("json")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.payload()["recent"], ["user2: message 2", "user3: message 3", "user4: message 4"])

    def test_env_file_and_explicit_environment_override_paths(self):
        custom_source = self.runtime / "custom source.log"
        custom_output = self.runtime / "custom out" / "monitor.json"
        custom_source.write_text("alice: custom\n", encoding="utf-8")
        (self.runtime / ".env").write_text(
            "VIEWER_CHAT_MONITOR_SOURCE='" + str(custom_source) + "'\n"
            "VIEWER_CHAT_MONITOR_FILE='" + str(custom_output) + "'\n"
            "VIEWER_CHAT_MONITOR_LOOKBACK=25\n",
            encoding="utf-8",
        )

        result = self.run_monitor("json")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        payload = json.loads((custom_output).read_text(encoding="utf-8"))
        self.assertEqual(payload["latest"], "alice: custom")
        self.assertEqual(payload["lookback"], 25)
        self.assertFalse(self.output.exists())

    def test_env_file_wins_over_inherited_environment_like_before(self):
        file_source = self.runtime / "file.log"
        env_source = self.runtime / "env.log"
        file_source.write_text("alice: file\n", encoding="utf-8")
        env_source.write_text("alice: env\n", encoding="utf-8")
        (self.runtime / ".env").write_text("VIEWER_CHAT_MONITOR_SOURCE='" + str(file_source) + "'\n", encoding="utf-8")

        result = self.run_monitor("json", VIEWER_CHAT_MONITOR_SOURCE=env_source)

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["latest"], "alice: file")

    def test_missing_source_publishes_empty_valid_snapshot(self):
        result = self.run_monitor("json")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        payload = self.payload()
        self.assertIsNone(payload["source_snapshot"])
        self.assertEqual(payload["latest"], "")
        self.assertEqual(payload["count"], 0)

    def test_runtime_helper_is_not_used_instead_of_canonical_helper(self):
        runtime_lib = self.runtime / "lib"
        runtime_lib.mkdir()
        (runtime_lib / "viewer_chat_cache.py").write_text("raise RuntimeError('runtime helper must not be used')\n", encoding="utf-8")
        self.write_source(["alice: canonical helper"])

        result = self.run_monitor()

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.strip(), "alice: canonical helper")

    def test_missing_runtime_root_fails_closed(self):
        result = self.run_monitor(SOREN_ROOT=str(self.base / "missing"))

        self.assertEqual(result.returncode, 78)
        self.assertIn("SOREN_ROOT unavailable", result.stderr)


if __name__ == "__main__":
    unittest.main()
