import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
FILTER = ROOT / "lib" / "status_ai_output_filter.pl"


def run_filter(fallback, text):
    return subprocess.run(
        ["perl", str(FILTER), str(fallback)],
        input=text,
        text=True,
        capture_output=True,
        timeout=5,
        check=False,
    )


class StatusAiOutputFilterTests(unittest.TestCase):
    def test_sanitizes_and_drops_progress_lines_in_order(self):
        result = run_filter(
            0,
            "\x1b[31mkeep\x1b[0m\r\n"
            "\n"
            "opencode thinking\n"
            "Continue if you have next steps\n"
            "✱ progress\n"
            "→ progress\n"
            "← progress\n"
            "[IMPROVE] job start kept-without-fallback\n"
            "plain\n",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout,
            "keep\n[IMPROVE] job start kept-without-fallback\nplain\n",
        )

    def test_fallback_drops_improve_start_noise(self):
        result = run_filter(
            1,
            "[IMPROVE] job start x\n[IMPROVE] attached pid=1\nkeep\n",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "keep\n")

    def test_control_characters_are_removed_before_output(self):
        result = run_filter(0, "a\x00b\x07c\x7f\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "abc\n")


if __name__ == "__main__":
    unittest.main()
