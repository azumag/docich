#!/usr/bin/env python3
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "lib" / "ai_backoff_status.py"
SPEC = importlib.util.spec_from_file_location("ai_backoff_status", HELPER)
module = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(module)


class AiBackoffStatusTests(unittest.TestCase):
    def write_limit(self, state_dir, key, seconds):
        (Path(state_dir) / key).write_text(
            f"{int(time.time()) + seconds}\n", encoding="utf-8"
        )

    def run_cli(self, state_dir, agents):
        env = os.environ.copy()
        env.update({"AI_BACKOFF_DIR": str(state_dir), "COMMENT_AGENTS": agents})
        result = subprocess.run(
            [sys.executable, str(HELPER), "--lines"],
            cwd=ROOT,
            env=env,
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return [line for line in result.stdout.splitlines() if line.strip()]

    def test_effective_comment_agents_prefers_env_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env").write_text(
                'COMMENT_AGENTS="envfile:ignored"\n'
                'COMMENT_MAIN_AGENT="dotenv:main"\n',
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"COMMENT_AGENTS": "a:one, b:two"}, clear=False):
                self.assertEqual(module.effective_comment_agents(root), ["a:one", "b:two"])

    def test_effective_comment_agents_falls_back_to_main_and_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env").write_text(
                "COMMENT_MAIN_AGENT=dotenv:main\n"
                "COMMENT_MAIN_FALLBACK=dotenv:fallback\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"COMMENT_AGENTS": ""}, clear=False):
                self.assertEqual(
                    module.effective_comment_agents(root),
                    ["dotenv:main", "dotenv:fallback"],
                )

    def test_load_status_reports_beyond_first_two_sorted_by_remaining(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "state"
            state.mkdir()
            now = int(time.time())
            for key, offset in (
                ("vercel_zai_glm-5.3-flash", 600),
                ("amd_deepseek-v4-flash", 7200),
                ("minimax-api_minimax-m3", 3600),
            ):
                (state / key).write_text(str(now + offset), encoding="utf-8")
            agents = (
                "opencode:muse-a-free,opencode:muse-b-free,"
                "vercel:zai/glm-5.3-flash,amd:DeepSeek-V4-Flash,"
                "minimax-api:MiniMax-M3"
            )
            with patch.dict(
                os.environ,
                {"AI_BACKOFF_DIR": str(state), "COMMENT_AGENTS": agents},
                clear=False,
            ):
                status = module.load_status(now=now, base_dir=root)
        self.assertIsNotNone(status)
        self.assertEqual(
            [row["model"] for row in status["roles"]],
            ["DeepSeek-V4-Flash", "MiniMax-M3", "zai/glm-5.3-flash"],
        )
        self.assertEqual(status["roles"][0]["role"], "alt")
        self.assertEqual(status["active_count"], 3)
        self.assertEqual(status["total"], 5)

    def test_expired_malformed_and_duplicate_entries_are_not_active(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / "state"
            state.mkdir()
            now = int(time.time())
            (state / "codex_expired").write_text(str(now - 1), encoding="utf-8")
            (state / "codex_malformed").write_text("not-a-time", encoding="utf-8")
            with patch.dict(
                os.environ,
                {
                    "AI_BACKOFF_DIR": str(state),
                    "COMMENT_AGENTS": "codex:expired,codex:malformed,codex:expired",
                },
                clear=False,
            ):
                self.assertIsNone(module.load_status(now=now, base_dir=root))

    def test_cli_rows_are_capped_and_folded(self):
        agents = (
            "opencode:muse-a-free,opencode:muse-b-free,"
            "vercel:zai/glm-5.3-flash,amd:DeepSeek-V4-Flash,"
            "minimax-api:MiniMax-M3,codex:fixture-fallback"
        )
        with tempfile.TemporaryDirectory() as tmp:
            for key, seconds in (
                ("opencode_muse-a-free", 100),
                ("opencode_muse-b-free", 200),
                ("vercel_zai_glm-5.3-flash", 300),
                ("amd_deepseek-v4-flash", 400),
                ("minimax-api_minimax-m3", 500),
            ):
                self.write_limit(tmp, key, seconds)
            lines = self.run_cli(tmp, agents)
        self.assertEqual(len(lines), 4, lines)
        self.assertEqual(lines[-1], "他2件 (5/6 停止中)")

    def test_cli_reports_beyond_first_two_and_expired_entries_are_empty(self):
        agents = "opencode:free,amd:DeepSeek-V4-Flash,codex:expired"
        with tempfile.TemporaryDirectory() as tmp:
            self.write_limit(tmp, "amd_deepseek-v4-flash", 3600)
            self.write_limit(tmp, "codex_expired", -3600)
            lines = self.run_cli(tmp, agents)
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("fb=DeepSeek-V4-Flash", lines[0])


if __name__ == "__main__":
    unittest.main()
