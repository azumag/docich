import json
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
WRITER = ROOT / "ops" / "vm_actions" / "record_storage_stage_evidence.py"


class StorageStageEvidenceWriterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name) / "evidence.json"

    def run_writer(self, text, apply_flag="0", run="123456789-1"):
        return subprocess.run(
            ["python3", str(WRITER), apply_flag, str(self.out), run],
            input=text.encode("ascii"), stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, timeout=10, check=False,
        )

    def test_valid_input_is_projected_atomically(self):
        result = self.run_writer(
            "journal_vacuum ok none\napt_clean failed sudo_denied\n", "1")
        self.assertEqual(result.returncode, 0)
        data = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(data["schema"], 1)
        self.assertEqual(data["operation"], "storage_reclaim_staged")
        self.assertTrue(data["apply"])
        self.assertEqual(data["run"], "123456789-1")
        self.assertEqual(data["stages"], {
            "journal_vacuum": {"result": "ok", "reason": "none"},
            "apt_clean": {"result": "failed", "reason": "sudo_denied"},
        })
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o600)

    def test_invalid_or_injection_input_writes_nothing(self):
        bad_inputs = (
            "journal_vacuum ok none extra\n",
            "unknown_stage ok none\n",
            "journal_vacuum ok /etc/passwd\n",
            "journal_vacuum ok none\njournal_vacuum failed skipped\n",
        )
        for text in bad_inputs:
            self.out.unlink(missing_ok=True)
            result = self.run_writer(text)
            self.assertNotEqual(result.returncode, 0, text)
            self.assertFalse(self.out.exists(), text)

    def test_invalid_run_id_writes_nothing(self):
        result = self.run_writer("journal_vacuum ok none\n", run="not-a-run")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.out.exists())

    def test_empty_input_is_a_valid_start_marker(self):
        result = self.run_writer("")
        self.assertEqual(result.returncode, 0)
        data = json.loads(self.out.read_text(encoding="utf-8"))
        self.assertEqual(data["stages"], {})

    def test_input_is_bounded(self):
        text = "".join(
            f"{stage} ok none\n" for stage in (
                "journal_vacuum", "apt_clean", "snap_disabled", "snapd_cache",
                "docker_prune", "logrotate_install", "logrotate_run",
                "sys_tmp_test_artifacts",
            )
        )
        result = self.run_writer(text * 5)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
