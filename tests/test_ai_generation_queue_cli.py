from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "lib" / "ai_generation_queue_cli.sh"


class AiGenerationQueueCliTests(unittest.TestCase):
    def make_runtime(self, tmp: str) -> Path:
        runtime = Path(tmp) / "runtime"
        (runtime / "lib").mkdir(parents=True)
        (runtime / "lib" / "ai_generate.sh").write_text(
            "_ai_generation_queue_enter() {\n"
            "  printf '%s' \"$PWD\" > \"$ELOOP_LIB_DIR/enter.cwd\"\n"
            "  AI_GENERATION_QUEUE_LAST_TOKEN=token-1\n"
            "}\n"
            "_ai_generation_queue_leave() {\n"
            "  printf '%s|%s|%s' \"$1\" \"$2\" \"$PWD\" > \"$ELOOP_LIB_DIR/leave.args\"\n"
            "}\n",
            encoding="utf-8",
        )
        return runtime

    def run_cli(self, runtime: Path, *args: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["ELOOP_LIB_DIR"] = str(runtime)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            ["bash", str(CLI), *args],
            text=True,
            capture_output=True,
            timeout=5,
            check=False,
            env=env,
        )

    def test_acquire_uses_exported_runtime_root_and_prints_only_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = self.make_runtime(tmp)
            result = self.run_cli(runtime, "acquire", "radio")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "token-1\n")
            self.assertEqual(result.stderr, "")
            self.assertEqual((runtime / "enter.cwd").read_text(encoding="utf-8"), str(runtime))

    def test_release_uses_exported_runtime_root_and_lane_label(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = self.make_runtime(tmp)
            result = self.run_cli(runtime, "release", "comment", "token-1")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertEqual(
                (runtime / "leave.args").read_text(encoding="utf-8"),
                f"token-1|COMMENT:node|{runtime}",
            )

    def test_disabled_queue_acquire_is_success_without_token_or_enter(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = self.make_runtime(tmp)
            result = self.run_cli(runtime, "acquire", "radio", extra_env={"AI_GENERATION_QUEUE_ENABLED": "0"})
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertFalse((runtime / "enter.cwd").exists())

    def test_unknown_lane_fails_with_fixed_usage_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = self.make_runtime(tmp)
            result = self.run_cli(runtime, "acquire", "bogus")
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stdout, "")
            self.assertIn("unknown queue lane: bogus", result.stderr)


if __name__ == "__main__":
    unittest.main()
