"""Ownership boundary for ADR 0006 PR 9 canonical audio queue helpers."""
import os
from pathlib import Path
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
SHELL = ROOT / "lib" / "outbound_queue.sh"
FENCE = ROOT / "src" / "docich" / "runtime_audio_fence.py"
ORDER = ROOT / "src" / "docich" / "outbound_queue_order.py"


class PR9AudioQueueOwnershipTests(unittest.TestCase):
    def test_canonical_files_exist_outside_games_soviet_now(self):
        for path in (SHELL, FENCE, ORDER):
            with self.subTest(path=path):
                self.assertTrue(path.is_file())
                self.assertNotIn("games/soviet_now", str(path))

    def test_shell_has_no_fixed_soviet_or_eloop_helper_path_dependency(self):
        source = SHELL.read_text(encoding="utf-8")
        for forbidden in (
            "games/soviet_now",
            "${ELOOP_LIB_DIR:-.}/lib/runtime_audio_fence.py",
            '$(dirname "${BASH_SOURCE[0]}")/outbound_queue_order.py',
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)
        self.assertIn("DOCICH_RUNTIME_AUDIO_FENCE_PY", source)
        self.assertIn("DOCICH_OUTBOUND_QUEUE_ORDER_PY", source)

    def test_shell_and_python_contract_files_pass_syntax_checks(self):
        bash = subprocess.run(["bash", "-n", str(SHELL)], text=True, capture_output=True, check=False)
        self.assertEqual(bash.returncode, 0, bash.stderr)
        compile_result = subprocess.run(
            ["python3", "-m", "py_compile", str(FENCE), str(ORDER)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(compile_result.returncode, 0, compile_result.stderr)

    def test_contract_helpers_run_with_cwd_outside_docich_and_without_games_reference(self):
        env = os.environ.copy()
        env["OUTBOUND_CHAT_QUEUE_DIR"] = "/tmp/docich-pr9-ownership-queue"
        result = subprocess.run(
            ["python3", str(ORDER), "/tmp/definitely-empty-docich-pr9-queue"],
            cwd="/tmp",
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("games/soviet_now", result.stderr)


if __name__ == "__main__":
    unittest.main()
