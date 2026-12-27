from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


class SystemProgressReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.canonical = base / "canonical"
        self.runtime = base / "runtime"
        (self.canonical / "lib").mkdir(parents=True)
        self.runtime.mkdir(parents=True)
        shutil.copy2(ROOT / "system_progress_report.sh", self.canonical / "system_progress_report.sh")
        shutil.copy2(ROOT / "lib" / "outbound_queue.sh", self.canonical / "lib" / "outbound_queue.sh")

    def run_report(self, *args, env=None, cwd=None):
        merged = os.environ.copy()
        merged["SOREN_ROOT"] = str(self.runtime)
        if env:
            merged.update(env)
        return subprocess.run(
            ["bash", str(self.canonical / "system_progress_report.sh"), *args],
            cwd=cwd or self.runtime,
            env=merged,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=10,
        )

    def queue_files(self, pattern="comment_announce_*_system_progress.txt"):
        return sorted((self.runtime / "tmp" / ".comment_queue").glob(pattern))

    def write_overlay_mock(self):
        overlay = self.runtime / "overlay_notify.sh"
        overlay.write_text(
            "#!/usr/bin/env bash\n"
            "printf '%s\\n' \"$*\" >> overlay_args.log\n",
            encoding="utf-8",
        )
        overlay.chmod(0o755)

    def test_success_enqueues_system_progress_and_notifies_overlay(self):
        self.write_overlay_mock()
        result = self.run_report("進捗テスト")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "進捗テスト\n")
        files = self.queue_files()
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].read_text(encoding="utf-8"), "進捗テスト\n")
        self.assertEqual((self.runtime / "overlay_args.log").read_text(encoding="utf-8"), "system システム改善進捗 進捗テスト info\n")
        speaker = self.runtime / "tmp" / ".comment_queue" / (files[0].name + ".speaker")
        meta = self.runtime / "tmp" / ".comment_queue" / files[0].name.replace(".txt", ".meta.json")
        self.assertEqual(speaker.read_text(encoding="utf-8"), "46")
        self.assertIn('"corner":"system_progress"', meta.read_text(encoding="utf-8"))
        self.assertFalse((self.canonical / "tmp").exists())

    def test_runtime_env_supplies_soren91_speaker_default(self):
        (self.runtime / ".env").write_text("SOREN91_VOICEVOX_SPEAKER=77\n", encoding="utf-8")
        result = self.run_report("進捗テスト", env={"SOREN91_VOICEVOX_SPEAKER": "11"})

        self.assertEqual(result.returncode, 0, result.stderr)
        files = self.queue_files()
        self.assertEqual(len(files), 1)
        speaker = self.runtime / "tmp" / ".comment_queue" / (files[0].name + ".speaker")
        self.assertEqual(speaker.read_text(encoding="utf-8"), "77")

    def test_system_progress_speaker_wins_over_soren91_default(self):
        (self.runtime / ".env").write_text(
            "SOREN91_VOICEVOX_SPEAKER=77\nSYSTEM_PROGRESS_AUDIO_SPEAKER=88\n",
            encoding="utf-8",
        )
        result = self.run_report("進捗テスト")

        self.assertEqual(result.returncode, 0, result.stderr)
        files = self.queue_files()
        self.assertEqual(len(files), 1)
        speaker = self.runtime / "tmp" / ".comment_queue" / (files[0].name + ".speaker")
        self.assertEqual(speaker.read_text(encoding="utf-8"), "88")

    def test_overlay_notify_is_optional(self):
        result = self.run_report("進捗テスト")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(self.queue_files()), 1)

    def test_missing_message_is_usage_error(self):
        result = self.run_report()

        self.assertEqual(result.returncode, 2)
        self.assertIn("usage:", result.stderr)
        self.assertFalse((self.runtime / "tmp").exists())

    def test_missing_queue_helper_fails_closed(self):
        (self.canonical / "lib" / "outbound_queue.sh").unlink()
        result = self.run_report("進捗テスト")

        self.assertEqual(result.returncode, 78)
        self.assertIn("outbound queue helper unavailable", result.stderr)
        self.assertFalse((self.runtime / "tmp").exists())

    def test_missing_runtime_root_fails_closed(self):
        missing = Path(self.tmp.name) / "missing"
        env = os.environ.copy()
        env["SOREN_ROOT"] = str(missing)
        result = subprocess.run(
            ["bash", str(self.canonical / "system_progress_report.sh"), "進捗テスト"],
            cwd=self.runtime,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=10,
        )

        self.assertEqual(result.returncode, 78)
        self.assertIn("SOREN_ROOT unavailable", result.stderr)
        self.assertFalse((self.runtime / "tmp").exists())


if __name__ == "__main__":
    unittest.main()
