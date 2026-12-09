import gzip
import os
import subprocess
import time
import unittest
from pathlib import Path

from temp_roots import real_tempdir

ROOT = Path(__file__).resolve().parents[3]
HELPER = ROOT / "ops" / "vm_actions" / "strategy_archive_compress.sh"
WORKFLOW = ROOT / ".github" / "workflows" / "vm-operations.yml"
OLD = time.time() - 30 * 86400
RECENT = time.time() - 3600
SOURCE = "def decide(game_state, analysis):\n    return {'x': 0, 'reason': 'ok'}\n" * 200


class StrategyArchiveCompressTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = real_tempdir()
        self.base = Path(self.tempdir.name)
        self.soren = self.base / "soren"
        self.archive = self.soren / "strategy_versions_archive" / "by_hash"
        self.archive.mkdir(parents=True)
        self._reader_files()

    def tearDown(self):
        self.tempdir.cleanup()

    def _reader_files(self):
        (self.soren / "lib").mkdir(parents=True, exist_ok=True)
        (self.soren / "strategy").mkdir(parents=True, exist_ok=True)
        (self.soren / "lib" / "strategy_archive.sh").write_text(
            "strategy_archive_resolve_plaintext .py.gz\n", encoding="utf-8")
        (self.soren / "eloop.sh").write_text(
            "strategy_archive_resolve_plaintext\n", encoding="utf-8")
        (self.soren / "strategy" / "regression.sh").write_text(
            "strategy_archive_candidates strategy_archive_copy\n", encoding="utf-8")
        (self.soren / "extract_decide_hash.py").write_text(
            "import gzip\n# endswith(\".gz\")\n", encoding="utf-8")

    def make_plain(self, name="abc123.py", content=SOURCE, mtime=OLD):
        path = self.archive / name
        path.write_text(content, encoding="utf-8")
        os.utime(path, (mtime, mtime))
        return path

    def run_helper(self, *args, apply=False):
        env = dict(os.environ)
        env["APPLY"] = "1" if apply else "0"
        argv = ["bash", str(HELPER), "--root", str(self.soren), "--skip-process-gate", *args]
        return subprocess.run(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, timeout=60, check=False)

    def test_dry_run_reports_candidates_without_mutating_archive(self):
        plain = self.make_plain()
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("mode=dry-run", result.stdout)
        self.assertIn("candidates=1", result.stdout)
        self.assertTrue(plain.exists())
        self.assertFalse(Path(str(plain) + ".gz").exists())
        self.assertNotIn(str(plain), result.stdout)

    def test_apply_compresses_old_plaintext_after_verified_roundtrip(self):
        plain = self.make_plain()
        result = self.run_helper(apply=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        gz = Path(str(plain) + ".gz")
        self.assertIn("compressed=1", result.stdout)
        self.assertFalse(plain.exists())
        self.assertTrue(gz.is_file())
        with gzip.open(gz, "rt", encoding="utf-8") as stream:
            self.assertEqual(stream.read(), SOURCE)
        self.assertEqual(gz.stat().st_mode & 0o777, 0o644)
        self.assertNotIn(str(plain), result.stdout)
        self.assertRegex(result.stdout, r"reclaimed_bytes=[1-9][0-9]*")

    def test_recent_plaintext_is_not_compressed(self):
        plain = self.make_plain(mtime=RECENT)
        result = self.run_helper(apply=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("compressed=0", result.stdout)
        self.assertTrue(plain.exists())
        self.assertFalse(Path(str(plain) + ".gz").exists())

    def test_existing_valid_gzip_allows_plaintext_dedup(self):
        plain = self.make_plain()
        gz = Path(str(plain) + ".gz")
        with gzip.open(gz, "wt", encoding="utf-8") as stream:
            stream.write(SOURCE)
        result = self.run_helper(apply=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("deduplicated=1", result.stdout)
        self.assertFalse(plain.exists())
        self.assertTrue(gz.exists())

    def test_symlinked_gzip_is_not_trusted(self):
        plain = self.make_plain()
        outside = self.base / "outside.py.gz"
        with gzip.open(outside, "wt", encoding="utf-8") as stream:
            stream.write(SOURCE)
        gz = Path(str(plain) + ".gz")
        gz.symlink_to(outside)
        result = self.run_helper(apply=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("errors=1", result.stdout)
        self.assertTrue(plain.exists())
        self.assertTrue(gz.is_symlink())

    def test_corrupt_existing_gzip_is_never_trusted_or_replaced(self):
        plain = self.make_plain()
        gz = Path(str(plain) + ".gz")
        gz.write_bytes(gzip.compress(SOURCE.encode())[:-5])
        before = gz.read_bytes()
        result = self.run_helper(apply=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("errors=1", result.stdout)
        self.assertTrue(plain.exists())
        self.assertEqual(gz.read_bytes(), before)

    def test_max_files_bounds_one_run(self):
        paths = [self.make_plain(f"h{i}.py") for i in range(3)]
        result = self.run_helper("--max-files", "2", apply=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("compressed=2", result.stdout)
        remaining = [p for p in paths if p.exists()]
        self.assertEqual(len(remaining), 1)

    def test_symlink_plaintext_is_not_followed(self):
        outside = self.base / "outside.py"
        outside.write_text(SOURCE, encoding="utf-8")
        link = self.archive / "linked.py"
        link.symlink_to(outside)
        os.utime(link, (OLD, OLD), follow_symlinks=False)
        result = self.run_helper(apply=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(outside.exists())
        self.assertTrue(link.is_symlink())
        self.assertFalse(Path(str(link) + ".gz").exists())

    def test_missing_reader_gate_fails_closed_without_mutation(self):
        (self.soren / "strategy" / "regression.sh").write_text("plain old reader\n", encoding="utf-8")
        plain = self.make_plain()
        result = self.run_helper(apply=True)
        self.assertEqual(result.returncode, 3)
        self.assertIn("reader_gate=fail", result.stdout)
        self.assertTrue(plain.exists())
        self.assertFalse(Path(str(plain) + ".gz").exists())

    def test_helper_payload_fits_gateway_stdin_cap(self):
        payload = b"APPLY=1\n" + HELPER.read_bytes()
        self.assertLessEqual(len(payload), 16384)

    def test_workflow_runs_fixed_helper_as_bounded_deploy_maintenance(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("Compress strategy permanent archive batch", text)
        self.assertIn("control/ops/vm_actions/strategy_archive_compress.sh", text)
        self.assertIn("printf 'APPLY=1\\n'", text)
        self.assertIn("deployment continues because this maintenance is best-effort", text)
        self.assertNotIn("--root", text.split("Compress strategy permanent archive batch", 1)[1])


if __name__ == "__main__":
    unittest.main()
