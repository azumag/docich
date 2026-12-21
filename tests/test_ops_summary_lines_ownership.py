"""Run the broadcast-overlay top-rail ops-line contract under pytest/CI."""
import shutil
import subprocess
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
HTML = ROOT / "overlays" / "direct_broadcast_overlay.html"
TEST = ROOT / "tests" / "test_ops_summary_lines.mjs"


class OpsSummaryLinesOwnershipTest(unittest.TestCase):
    def test_ops_summary_contract_is_owned_and_tested_by_docich(self):
        source = HTML.read_text(encoding="utf-8")
        self.assertIn("ops-summary-pure:begin", source)
        self.assertIn("function currentOpsSummaryLine", source)
        self.assertIn("currentOpsSummaryLine(ops, pattern)", source)
        self.assertIn("HISTORICAL", source)
        if shutil.which("node") is None:
            self.skipTest("Node.js is not installed")
        result = subprocess.run(
            ["node", "--test", str(TEST)], cwd=ROOT,
            capture_output=True, text=True, timeout=20, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
