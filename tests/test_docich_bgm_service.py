import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import bgm_install, bgm_owner

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "bin" / "docich-bgm-run"
WAIT_PULSE = ROOT / "bin" / "docich-bgm-wait-pulse"
INSTALL = ROOT / "bin" / "docich-bgm-install"
UNIT = ROOT / "deploy" / "docich-bgm" / "docich-bgm.service"


class DocichBgmServiceTests(unittest.TestCase):
    def test_unit_static_contract(self):
        text = UNIT.read_text(encoding="utf-8")
        for needle in (
            "Requires=user@1001.service",
            "After=user@1001.service",
            "Environment=PULSE_SERVER=unix:/run/user/1001/pulse/native",
            "ExecStartPre=/home/ubuntu/docich/bin/docich-bgm-wait-pulse",
            "ExecStart=/home/ubuntu/docich/bin/docich-bgm-run",
            "SuccessExitStatus=75",
            "RestartPreventExitStatus=75 2",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, text)
        self.assertNotIn("pulseaudio --start", text)
        self.assertNotIn("autospawn = yes", text)

    def test_shell_entrypoints_have_valid_syntax_and_no_soviet_code_dependency(self):
        for script in (RUNNER, WAIT_PULSE, INSTALL):
            with self.subTest(script=script):
                result = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
        runner = RUNNER.read_text(encoding="utf-8")
        self.assertNotIn("games/soviet_now", runner)
        self.assertIn("DOCICH_BGM_OWNER", runner)
        self.assertIn("SOREN_BGM_STATE_DIR", runner)
        self.assertIn('source "$BGM_SCRIPT_DIR/lib/poll_wait.sh"', runner)
        self.assertIn("inputs_signature", runner)
        self.assertIn("REVALIDATE_SECS", runner)

    def test_wait_pulse_owner_gate_precedes_pulseaudio_access(self):
        env = os.environ.copy()
        env["DOCICH_BGM_OWNER"] = "soren"
        env["SOREN_ENV_FILE"] = "/tmp/docich-bgm-test-missing.env"
        env["PATH"] = "/definitely-missing"
        result = subprocess.run(["/bin/bash", str(WAIT_PULSE)], env=env, capture_output=True, text=True, timeout=3)
        self.assertEqual(result.returncode, 75)
        env["DOCICH_BGM_OWNER"] = "bad"
        result = subprocess.run(["/bin/bash", str(WAIT_PULSE)], env=env, capture_output=True, text=True, timeout=3)
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid DOCICH_BGM_OWNER", result.stderr)

    def test_wait_pulse_inherits_pulse_server_from_unit_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bindir = root / "bin"
            bindir.mkdir()
            log = root / "pulse.log"
            pactl = bindir / "pactl"
            pactl.write_text(
                "#!/bin/sh\n"
                "printf '%s\\n' \"$PULSE_SERVER\" > \"$FAKE_PULSE_LOG\"\n"
                "if [ \"$1\" = info ]; then exit 0; fi\n"
                "if [ \"$1\" = list ]; then printf '0\\tsoren_null\\tmodule-null-sink\\n'; exit 0; fi\n"
                "exit 1\n",
                encoding="utf-8",
            )
            pactl.chmod(0o755)
            env = os.environ.copy()
            env.update({
                "SOREN_ENV_FILE": str(root / "runtime.env"),
                "PULSE_SERVER": "unix:/run/user/1001/pulse/native",
                "SOREN_BGM_PULSE_WAIT_SEC": "5",
                "PATH": f"{bindir}:/usr/bin:/bin",
                "FAKE_PULSE_LOG": str(log),
            })
            env.pop("SOREN_BGM_PULSE_SERVER", None)
            env.pop("DOCICH_BGM_OWNER", None)
            (root / "runtime.env").write_text("DOCICH_BGM_OWNER=docich\n", encoding="utf-8")
            result = subprocess.run(["bash", str(WAIT_PULSE)], env=env, capture_output=True, text=True, timeout=3)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(log.read_text(encoding="utf-8").strip(), "unix:/run/user/1001/pulse/native")

    def test_owner_flag_exit_contract(self):
        env = os.environ.copy()
        env.pop("DOCICH_BGM_OWNER", None)
        env["SOREN_ENV_FILE"] = "/tmp/docich-bgm-test-missing.env"
        result = subprocess.run(["bash", str(RUNNER)], env=env, capture_output=True, text=True, timeout=3)
        self.assertEqual(result.returncode, 75)
        env["DOCICH_BGM_OWNER"] = "bad"
        result = subprocess.run(["bash", str(RUNNER)], env=env, capture_output=True, text=True, timeout=3)
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid DOCICH_BGM_OWNER", result.stderr)

    def test_owner_resolution_defaults_to_soren_and_honors_docich(self):
        self.assertEqual(bgm_owner.resolve_unit(environ={}), bgm_owner.SOREN_UNIT)
        self.assertEqual(
            bgm_owner.resolve_unit(environ={"DOCICH_BGM_OWNER": "docich"}),
            bgm_owner.DOCICH_UNIT,
        )
        self.assertEqual(
            bgm_owner.resolve_unit(environ={"DOCICH_BGM_OWNER": "soviet"}),
            bgm_owner.SOREN_UNIT,
        )
        with self.assertRaises(bgm_owner.BgmOwnerError):
            bgm_owner.resolve_unit(environ={"DOCICH_BGM_OWNER": "bad"})
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("DOCICH_BGM_OWNER='docich'\n", encoding="utf-8")
            self.assertEqual(bgm_owner.resolve_unit(environ={}, env_file=env_file), bgm_owner.DOCICH_UNIT)

    def test_status_reports_legacy_rollback_unit_and_guard_preconditions(self):
        class Done:
            def __init__(self, stdout="", returncode=0):
                self.stdout = stdout
                self.returncode = returncode

        def run(argv, **kwargs):
            if argv[:2] == ["systemctl", "is-enabled"]:
                return Done("enabled\n")
            if argv[:3] == ["systemctl", "is-active", "--quiet"]:
                return Done(returncode=0 if argv[3] == bgm_install.LEGACY_UNIT_NAME else 1)
            if argv[:2] == ["systemctl", "is-active"]:
                return Done("active\n" if argv[2] == bgm_install.LEGACY_UNIT_NAME else "inactive\n")
            raise AssertionError(argv)

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            legacy_source_dir = home / "soren/deploy/soren-bgm"
            legacy_source_dir.mkdir(parents=True)
            unit_dir = Path(tmp) / "units"
            unit_dir.mkdir()
            source = "[Service]\nExecStart=/home/ubuntu/soren/bgm_worker.sh\n"
            (legacy_source_dir / bgm_install.LEGACY_UNIT_NAME).write_text(source, encoding="utf-8")
            (unit_dir / bgm_install.LEGACY_UNIT_NAME).write_text(source, encoding="utf-8")
            guard = home / "soren/wait_soren_bgm_pulse.sh"
            guard.write_text("#!/bin/sh\n", encoding="utf-8")
            guard.chmod(0o755)
            status = bgm_install.collect_status(bgm_install.Paths(home, unit_dir), run=run)

        legacy = status["legacy_unit"]
        self.assertTrue(legacy["installed"])
        self.assertTrue(legacy["matches_source"])
        self.assertTrue(status["legacy_pulse_guard_executable"])

    def test_install_print_config_and_status_are_read_only(self):
        for args in (["--print-config"], ["--status"]):
            with self.subTest(args=args):
                result = subprocess.run(
                    ["bash", str(INSTALL), *args, "--home", str(ROOT.parent), "--unit-dir", "/tmp"],
                    cwd=ROOT,
                    text=True,
                    capture_output=True,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                payload = json.loads(result.stdout)
                self.assertEqual(payload["contract"], 1)

    def test_install_requires_confirmation_and_refuses_foreign_existing_unit(self):
        paths = bgm_install.Paths(ROOT.parent, Path("/tmp"))
        with self.assertRaises(bgm_install.InstallRefused):
            bgm_install.install_unit(paths, confirm_unit_placement=False, run=lambda *a, **k: None)
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            docich = home / "docich"
            (docich / "deploy/docich-bgm").mkdir(parents=True)
            (docich / "bin").mkdir()
            for name in ("docich-bgm-run", "docich-bgm-wait-pulse"):
                target = docich / "bin" / name
                target.write_text("#!/bin/sh\n", encoding="utf-8")
                target.chmod(0o755)
            unit_target_dir = Path(tmp) / "units"
            unit_target_dir.mkdir()
            source = UNIT.read_text(encoding="utf-8")
            (docich / "deploy/docich-bgm/docich-bgm.service").write_text(source, encoding="utf-8")
            (unit_target_dir / "docich-bgm.service").write_text("different\n", encoding="utf-8")
            paths = bgm_install.Paths(home, unit_target_dir)
            with self.assertRaises(bgm_install.InstallRefused):
                bgm_install.install_unit(paths, confirm_unit_placement=True, run=lambda *a, **k: None)

    def test_install_unit_invokes_only_install_and_daemon_reload(self):
        calls = []

        class Done:
            returncode = 0
            stdout = ""
            stderr = ""

        def run(argv, **kwargs):
            calls.append(argv)
            return Done()

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            docich = home / "docich"
            (docich / "deploy/docich-bgm").mkdir(parents=True)
            (docich / "bin").mkdir()
            for name in ("docich-bgm-run", "docich-bgm-wait-pulse"):
                target = docich / "bin" / name
                target.write_text("#!/bin/sh\n", encoding="utf-8")
                target.chmod(0o755)
            (docich / "deploy/docich-bgm/docich-bgm.service").write_text(UNIT.read_text(encoding="utf-8"), encoding="utf-8")
            unit_dir = Path(tmp) / "units"
            unit_dir.mkdir()
            result = bgm_install.install_unit(bgm_install.Paths(home, unit_dir), confirm_unit_placement=True, run=run)
        self.assertTrue(result["daemon_reloaded"])
        verbs = [call[2] if len(call) > 2 and call[0] == "sudo" and call[1] == "systemctl" else None for call in calls]
        self.assertEqual(verbs.count("daemon-reload"), 1)
        for forbidden in ("enable", "start", "restart", "stop", "disable"):
            self.assertNotIn(forbidden, verbs)


if __name__ == "__main__":
    unittest.main()
