import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "probe_free_slot.sh"


class ProbeFreeSlotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.runtime = self.base / "runtime"
        (self.runtime / "lib").mkdir(parents=True)
        (self.runtime / "bin").mkdir()
        self.control = self.base / "control"
        self.control.mkdir()

        gate = self.runtime / "lib" / "opencode_rotation_gate_exec.sh"
        gate.write_text("#!/usr/bin/env bash\nexec \"$@\"\n", encoding="utf-8")
        gate.chmod(0o755)

        queue = self.runtime / "lib" / "ai_generation_queue_cli.sh"
        queue.write_text(
            "#!/usr/bin/env bash\n"
            "if [ -f \"$PROBE_CONTROL/queue_fail\" ]; then exit 92; fi\n"
            "case \"$1\" in\n"
            "  acquire) printf 'token-1\\n' ;;\n"
            "  release) printf '%s %s %s\\n' \"$1\" \"$2\" \"$3\" >> \"$PROBE_CONTROL/release.log\" ;;\n"
            "esac\n"
            "exit 0\n",
            encoding="utf-8",
        )
        queue.chmod(0o755)

        overlay = self.runtime / "overlay_notify.sh"
        overlay.write_text(
            "#!/usr/bin/env bash\n"
            "printf '%s\\n' \"$*\" >> \"$PROBE_CONTROL/overlay.log\"\n",
            encoding="utf-8",
        )
        overlay.chmod(0o755)

        self.opencode = self.runtime / "bin" / "opencode"
        self.opencode.write_text(
            "#!/usr/bin/env bash\n"
            "printf '%s\\n' \"$*\" >> \"$PROBE_CONTROL/opencode-args.log\"\n"
            "if [ -f \"$PROBE_CONTROL/mode_fail\" ]; then echo error; exit 1; fi\n"
            "if [ -f \"$PROBE_CONTROL/mode_wrong\" ]; then echo no; exit 0; fi\n"
            "if [ -f \"$PROBE_CONTROL/mode_rate\" ]; then exit 79; fi\n"
            "if [ -f \"$PROBE_CONTROL/mode_sleep\" ]; then sleep 5; fi\n"
            "printf 'はい\\n'\n",
            encoding="utf-8",
        )
        self.opencode.chmod(0o755)

    def env(self, **extra):
        env = os.environ.copy()
        env.update({
            "SOREN_ROOT": str(self.runtime),
            "OPENCODE_BIN": str(self.opencode),
            "PROBE_CONTROL": str(self.control),
            "FREE_PROBE_MODELS": "testmodel",
            "FREE_PROBE_TIMEOUT": "3",
        })
        env.update(extra)
        return env

    def run_probe(self, **env):
        return subprocess.run(
            ["bash", str(SCRIPT)],
            cwd=self.base,
            env=self.env(**env),
            capture_output=True,
            text=True,
            timeout=10,
        )

    def state_file(self, key="testmodel"):
        return self.runtime / "tmp" / "state" / "free_slot_probe" / key

    def test_success_records_ok_and_releases_queue_without_initial_overlay(self):
        result = self.run_probe()

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertRegex(self.state_file().read_text(encoding="utf-8"), r"^ok \d+\n$")
        self.assertFalse((self.control / "overlay.log").exists())
        self.assertIn("release radio token-1", (self.control / "release.log").read_text(encoding="utf-8"))
        self.assertFalse((ROOT / "tmp" / "state" / "free_slot_probe").exists())
        args = (self.control / "opencode-args.log").read_text(encoding="utf-8")
        self.assertIn("run --title docich:probe --model testmodel", args)

    def test_recovery_from_previous_failure_notifies_overlay(self):
        state_dir = self.state_file().parent
        state_dir.mkdir(parents=True)
        self.state_file().write_text("123 rc=1\n", encoding="utf-8")

        result = self.run_probe()

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        overlay = (self.control / "overlay.log").read_text(encoding="utf-8")
        self.assertIn("free枠復旧", overlay)
        self.assertIn("testmodel", overlay)

    def test_failed_probe_records_reason_and_still_exits_zero(self):
        (self.control / "mode_fail").write_text("1", encoding="utf-8")

        result = self.run_probe()

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertRegex(self.state_file().read_text(encoding="utf-8"), r"^\d+ rc=1\n$")
        self.assertIn("down (rc=1)", result.stdout)

    def test_wrong_answer_is_failure_even_when_command_succeeds(self):
        (self.control / "mode_wrong").write_text("1", encoding="utf-8")

        result = self.run_probe()

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertRegex(self.state_file().read_text(encoding="utf-8"), r"^\d+ rc=0\n$")

    def test_rate_limit_exit_is_recorded_as_fixed_reason(self):
        (self.control / "mode_rate").write_text("1", encoding="utf-8")

        result = self.run_probe()

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertRegex(self.state_file().read_text(encoding="utf-8"), r"^\d+ rate_limited\n$")

    def test_timeout_is_recorded_as_fixed_reason(self):
        (self.control / "mode_sleep").write_text("1", encoding="utf-8")

        result = self.run_probe(FREE_PROBE_TIMEOUT="1")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertRegex(self.state_file().read_text(encoding="utf-8"), r"^\d+ timeout 1s\n$")

    def test_queue_unavailable_skips_probe_without_invoking_model(self):
        (self.control / "queue_fail").write_text("1", encoding="utf-8")

        result = self.run_probe()

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("skipped: AI queue unavailable", result.stdout)
        self.assertFalse((self.control / "opencode-args.log").exists())
        self.assertFalse(self.state_file().exists())

    def test_multiple_models_are_trimmed_and_probe_each_key(self):
        result = self.run_probe(FREE_PROBE_MODELS=" one-model , opencode:two-model ")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue(self.state_file("one-model").exists())
        self.assertTrue(self.state_file("opencode_two-model").exists())

    def test_muse_free_model_uses_rate_limit_guard_and_opencode_model_name(self):
        guard = self.runtime / "lib" / "opencode_rate_limit_guard.py"
        guard.write_text(
            "import os, sys\n"
            "with open(os.environ['PROBE_CONTROL'] + '/guard-args.log', 'a', encoding='utf-8') as fh: fh.write(' '.join(sys.argv[1:]) + '\\n')\n"
            "os.execvp(sys.argv[2], sys.argv[2:])\n",
            encoding="utf-8",
        )

        result = self.run_probe(FREE_PROBE_MODELS="opencode:muse-spark-1.3-contributor-free")

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        guard_args = (self.control / "guard-args.log").read_text(encoding="utf-8")
        self.assertIn("3 bash ./lib/opencode_rotation_gate_exec.sh", guard_args)
        opencode_args = (self.control / "opencode-args.log").read_text(encoding="utf-8")
        self.assertIn("--model opencode/muse-spark-1.3-contributor-free", opencode_args)
        self.assertTrue(self.state_file("opencode_muse-spark-1.3-contributor-free").exists())

    def test_missing_rotation_gate_is_nonfatal(self):
        (self.runtime / "lib" / "opencode_rotation_gate_exec.sh").unlink()

        result = self.run_probe()

        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("rotation gate helper missing", result.stdout)

    def test_missing_runtime_root_fails_closed(self):
        result = self.run_probe(SOREN_ROOT=str(self.base / "missing"))

        self.assertEqual(result.returncode, 78)
        self.assertIn("SOREN_ROOT unavailable", result.stderr)


if __name__ == "__main__":
    unittest.main()
