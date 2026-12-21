import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
HELPER = ROOT / "ops/vm_actions/restart_soren_bridge.sh"


class RestartSorenBridgeTests(unittest.TestCase):
    def test_rejects_arguments(self):
        proc = subprocess.run(["bash", str(HELPER), "--bad"], capture_output=True, text=True)
        self.assertNotEqual(proc.returncode, 0)

    def test_refuses_missing_production_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                ["bash", str(HELPER), "--root", tmp],
                capture_output=True, text=True,
            )
        self.assertEqual(proc.returncode, 10, proc.stderr)
        self.assertIn("production Soren root unavailable", proc.stderr)


if __name__ == "__main__":
    unittest.main()
