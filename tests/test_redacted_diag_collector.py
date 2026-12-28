"""Write-path containment contracts for the redacted diagnostics collector."""

from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lib import redacted_diag_collector as collector  # noqa: E402


class RedactedDiagCollectorWriteTest(unittest.TestCase):
    def test_symlink_escape_is_rejected_before_event_dir_mkdir(self):
        with tempfile.TemporaryDirectory(prefix="docich-redacted-write-") as tmp_raw:
            tmp = Path(tmp_raw)
            root = tmp / "snapshots"
            outside = tmp / "outside"
            root.mkdir()
            outside.mkdir()
            (root / "evt1").symlink_to(outside, target_is_directory=True)
            snapshot = {
                "event_id": "evt1",
                "source": "chat_worker_log_tail",
                "kind": "file_read",
                "status": "ok",
                "captured_at": 0,
                "evidence_ref": "chat_worker_log_tail",
                "content": "x",
                "content_sha256": "0" * 64,
            }
            with mock.patch.object(Path, "mkdir", side_effect=AssertionError("mkdir called")):
                with self.assertRaises(collector.CollectorError):
                    collector.write_snapshot(snapshot, root)
            self.assertFalse((outside / "chat_worker_log_tail.json").exists())


if __name__ == "__main__":
    unittest.main()
