"""Shared-overlay unit placement tool: read-only status, one gated mutation, never start anything.

ADR 0006 stage 3 / migration ledger PR 6b: mirrors ``docich.stream_install``.
``--install`` places ``docich-shared-overlay.service`` and daemon-reloads;
it must never enable/start/restart/stop/disable, never edit ``.env``, and
never overwrite a different installed unit.
"""
import ast
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import docich.shared_overlay_install as inst  # noqa: E402
from docich import shared_overlay_owner as owner  # noqa: E402

REAL_UNIT = ROOT / "deploy/docich-shared-overlay/docich-shared-overlay.service"
REAL_RUNNER = ROOT / "bin/docich-shared-overlay-run"
FORBIDDEN_VERBS = {"enable", "start", "restart", "stop", "disable", "reload", "kill", "mask", "link", "edit"}


class Sandbox:
    def __init__(self, testcase):
        self.tmp = tempfile.TemporaryDirectory(prefix="shared-overlay-install-")
        testcase.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name).resolve()
        self.paths = inst.Paths(home=self.home, unit_dir=self.home / "etc-systemd")
        (self.home / "etc-systemd").mkdir()
        self.paths.unit_source.parent.mkdir(parents=True)
        shutil.copy(REAL_UNIT, self.paths.unit_source)
        self.paths.runner.parent.mkdir(parents=True)
        shutil.copy(REAL_RUNNER, self.paths.runner)
        self.paths.runner.chmod(0o755)
        self.paths.soren_root.mkdir()
        self.calls = []

    def run(self, argv, **kw):
        """A fake sudo/systemctl: `install` really copies; everything is recorded."""
        self.calls.append(list(argv))
        head = argv[:2] == ["sudo", "-n"] and argv[2:] or argv
        if head[0] == "install":
            shutil.copyfile(head[-2], head[-1])
        # is-active --quiet probes: inactive unless the test says otherwise.
        rc = 3 if "--quiet" in argv else self.returncodes.get(head[0], 0)
        return subprocess.CompletedProcess(argv, rc, self.stdout.get(tuple(head[:2]), ""), "")

    returncodes: dict = {}
    stdout: dict = {}


def sandbox(testcase):
    box = Sandbox(testcase)
    box.returncodes, box.stdout = {}, {}
    return box


class OwnerResolutionTest(unittest.TestCase):
    def test_normalize_owner_enums(self):
        self.assertEqual(owner.normalize_owner("docich"), "docich")
        self.assertEqual(owner.normalize_owner("soren"), "soren")
        self.assertEqual(owner.normalize_owner("soviet"), "soren")
        self.assertIsNone(owner.normalize_owner(None))
        self.assertIsNone(owner.normalize_owner(""))
        self.assertIsNone(owner.normalize_owner("  "))
        for bad in ("Docich", "both", "1", "soren "):
            with self.subTest(bad=bad):
                if bad == "soren ":
                    self.assertEqual(owner.normalize_owner(bad), "soren")
                else:
                    with self.assertRaises(owner.SharedOverlayOwnerError):
                        owner.normalize_owner(bad)

    def test_resolve_defaults_to_soren(self):
        self.assertEqual(owner.resolve_unit(environ={}), owner.SOREN_UNIT)
        self.assertEqual(owner.owner_unit("docich"), owner.DOCICH_UNIT)
        self.assertEqual(owner.owner_unit("soren"), owner.SOREN_UNIT)

    def test_explicit_env_wins_over_probe(self):
        env = {owner.OWNER_ENV_KEY: "docich"}
        probe = lambda unit: unit == owner.SOREN_UNIT  # noqa: E731
        self.assertEqual(owner.resolve_unit(environ=env, probe=probe), owner.DOCICH_UNIT)

    def test_unset_env_honours_the_running_unit(self):
        probe = lambda unit: unit == owner.DOCICH_UNIT  # noqa: E731
        self.assertEqual(owner.resolve_unit(environ={}, probe=probe), owner.DOCICH_UNIT)
        both = lambda unit: True  # noqa: E731
        with self.assertRaises(owner.SharedOverlayOwnerError):
            owner.resolve_unit(environ={}, probe=both)

    def test_env_file_is_used_when_environ_is_unset(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("OTHER=1\nDOCICH_SHARED_OVERLAY_OWNER=docich\n")
            self.assertEqual(owner.resolve_unit(environ={}, env_file=env_file), owner.DOCICH_UNIT)
            env_file.write_text("DOCICH_SHARED_OVERLAY_OWNER=bogus\n")
            with self.assertRaises(owner.SharedOverlayOwnerError):
                owner.resolve_unit(environ={}, env_file=env_file)

    def test_explicit_soren_beats_a_running_docich_unit(self):
        env = {owner.OWNER_ENV_KEY: "soren"}
        probe = lambda unit: unit == owner.DOCICH_UNIT  # noqa: E731
        self.assertEqual(owner.resolve_unit(environ=env, probe=probe), owner.SOREN_UNIT)


class StatusTest(unittest.TestCase):
    def test_status_is_read_only_and_exposes_only_enums_and_hashes(self):
        box = sandbox(self)
        (box.paths.env_file).write_text(
            "STREAM_KEY=live_SECRET_abc123\nDOCICH_SHARED_OVERLAY_OWNER=docich\n")
        box.stdout = {("systemctl", "is-enabled"): "enabled\n",
                      ("systemctl", "is-active"): "active\n"}
        fetch = lambda url, timeout: (True, {"ready": True, "browserReady": True})  # noqa: E731
        state = inst.collect_status(box.paths, box.run, fetch)
        text = json.dumps(state)
        for secret in ("SECRET", "live_", "abc123"):
            self.assertNotIn(secret, text)
        self.assertEqual(state["env"], {"owner": "docich"})
        self.assertEqual(state["resolved_unit"], owner.DOCICH_UNIT)
        self.assertEqual(state["unit"]["enabled"], "enabled")
        self.assertEqual(state["legacy_unit"]["name"], owner.SOREN_UNIT)
        self.assertTrue(state["runner_executable"])
        self.assertEqual(state["healthz"], {"reachable": True, "ready": True})
        self.assertEqual(len(state["unit"]["source_sha256"]), 64)
        for call in box.calls:
            self.assertNotEqual(call[0], "sudo", "status never escalates")
            if call[0] == "systemctl":
                self.assertIn(call[1], inst.READONLY_SYSTEMCTL)

    def test_missing_pieces_are_reported_not_raised(self):
        box = sandbox(self)
        box.paths.unit_source.unlink()
        box.paths.runner.unlink()
        state = inst.collect_status(box.paths, box.run, lambda url, t: (False, None))
        self.assertEqual(state["env"], {"owner": "unset"})
        self.assertEqual(state["unit"]["source_sha256"], None)
        self.assertFalse(state["runner_executable"])
        self.assertEqual(state["healthz"], {"reachable": False, "ready": False})
        self.assertEqual(state["resolved_unit"], owner.SOREN_UNIT)

        def broken(argv, **kw):
            raise OSError("no such binary")
        state = inst.collect_status(box.paths, broken, lambda url, t: (False, None))
        self.assertEqual(state["unit"]["enabled"], "unavailable")
        # A dead systemctl bus means "unknown", so resolution falls back to
        # the configured default rather than guessing a running unit.
        self.assertEqual(state["resolved_unit"], owner.SOREN_UNIT)

    def test_unusual_env_values_are_classified_not_echoed(self):
        box = sandbox(self)
        (box.paths.env_file).write_text(
            "DOCICH_SHARED_OVERLAY_OWNER=\"hunter2\"\nOTHER_SECRET=zzz\n")
        state = inst.collect_status(box.paths, box.run, lambda url, t: (False, None))
        self.assertEqual(state["env"]["owner"], "invalid")
        self.assertNotIn("hunter", json.dumps(state))
        self.assertNotIn("zzz", json.dumps(state))

    def test_healthz_reports_reachability_and_ready_only(self):
        box = sandbox(self)
        fetch = lambda url, timeout: (True, {"ready": False, "token": "SECRET"})  # noqa: E731
        state = inst.collect_status(box.paths, box.run, fetch)
        self.assertEqual(state["healthz"], {"reachable": True, "ready": False})
        self.assertNotIn("SECRET", json.dumps(state))


class InstallTest(unittest.TestCase):
    def install(self, box, **kw):
        options = dict(confirm=True, run=box.run, analyze=False, require_default_home=False)
        options.update(kw)
        return inst.install_unit(box.paths, **options)

    def test_places_the_unit_and_reloads_only(self):
        box = sandbox(self)
        result = self.install(box)
        self.assertEqual(result, {"unit": "installed", "daemon_reload": True,
                                  "enabled": False, "started": False})
        self.assertEqual(box.paths.unit_target.read_bytes(), box.paths.unit_source.read_bytes())
        self.assertEqual([c[:3] for c in box.calls],
                         [["sudo", "-n", "install"], ["sudo", "-n", "systemctl"]])
        install_call, reload_call = box.calls
        self.assertEqual(install_call[3:9], ["-o", "root", "-g", "root", "-m", "0644"])
        self.assertEqual(reload_call, ["sudo", "-n", "systemctl", "daemon-reload"])
        flat = {part for call in box.calls for part in call}
        self.assertFalse(flat & FORBIDDEN_VERBS,
                         "nothing may be enabled, started, restarted or stopped")

    def test_a_second_run_is_a_no_op(self):
        box = sandbox(self)
        self.install(box)
        box.calls.clear()
        self.assertEqual(self.install(box), {"unit": "unchanged", "daemon_reload": False})
        self.assertEqual(box.calls, [])

    def test_every_refusal_changes_nothing(self):
        for label, mutate, kwargs, text in (
            ("no confirmation", lambda b: None, dict(confirm=False), "--confirm-unit-placement"),
            ("wrong root", lambda b: None, dict(require_default_home=True), "unexpected install root"),
            ("source missing", lambda b: b.paths.unit_source.unlink(), {}, "unit source is missing"),
            ("environment file", lambda b: b.paths.unit_source.write_text(REAL_UNIT.read_text() + "EnvironmentFile=/x\n"), {}, "EnvironmentFile"),
            ("pre-start hook", lambda b: b.paths.unit_source.write_text(REAL_UNIT.read_text() + "ExecStartPre=/x\n"), {}, "ExecStartPre"),
            ("stream url", lambda b: b.paths.unit_source.write_text(REAL_UNIT.read_text() + "# rtmp://x/y\n"), {}, "rtmp://"),
            ("no restart policy", lambda b: b.paths.unit_source.write_text(REAL_UNIT.read_text().replace("Restart=always", "Restart=no")), {}, "Restart=always"),
            ("no owner gate", lambda b: b.paths.unit_source.write_text(REAL_UNIT.read_text().replace("RestartPreventExitStatus=75 2", "RestartPreventExitStatus=75")), {}, "RestartPreventExitStatus"),
            ("other exec", lambda b: b.paths.unit_source.write_text(REAL_UNIT.read_text().replace("docich-shared-overlay-run", "evil")), {}, "ExecStart"),
            ("wrapper not executable", lambda b: b.paths.runner.chmod(0o644), {}, "executable"),
            ("different unit installed", lambda b: b.paths.unit_target.write_text("[Service]\n"), {}, "already installed"),
            ("target is a symlink", lambda b: b.paths.unit_target.symlink_to(b.home / "elsewhere"), {}, "symlink"),
            ("analyze rejects", lambda b: None, dict(analyze=True, run=lambda argv, **kw: subprocess.CompletedProcess(argv, 1, "", "")), "rejected"),
        ):
            with self.subTest(label):
                box = sandbox(self)
                before = box.paths.unit_target.exists()
                mutate(box)
                with self.assertRaisesRegex(inst.InstallRefused, text):
                    self.install(box, **kwargs)
                self.assertEqual([c for c in box.calls if c[0] == "sudo"], [],
                                 "no privileged command ran")
                if label not in ("different unit installed", "target is a symlink"):
                    self.assertEqual(box.paths.unit_target.exists(), before)

    def test_a_failing_privileged_step_is_reported(self):
        box = sandbox(self)
        box.returncodes = {"install": 1}
        with self.assertRaisesRegex(inst.InstallRefused, "install failed"):
            self.install(box)
        box = sandbox(self)
        box.returncodes = {"systemctl": 1}
        with self.assertRaisesRegex(inst.InstallRefused, "systemctl failed"):
            self.install(box)

    def test_a_privileged_copy_that_does_not_match_is_caught(self):
        box = sandbox(self)
        def corrupting(argv, **kw):
            box.calls.append(list(argv))
            if "install" in argv:
                box.paths.unit_target.write_text("tampered")
            return subprocess.CompletedProcess(argv, 0, "", "")
        with self.assertRaisesRegex(inst.InstallRefused, "does not match"):
            self.install(box, run=corrupting)


class CliTest(unittest.TestCase):
    def run_cli(self, *args, extra_env=None):
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(ROOT / "src"),
               **(extra_env or {})}
        return subprocess.run([sys.executable, "-B", "-m", "docich.shared_overlay_install",
                               *args], capture_output=True, text=True, timeout=30,
                              check=False, env=env, cwd="/")

    def test_one_action_is_required_and_the_mutations_are_gated(self):
        self.assertEqual(self.run_cli().returncode, 2)
        self.assertEqual(self.run_cli("--status", "--install").returncode, 2)
        done = self.run_cli("--install")
        self.assertEqual((done.returncode, done.stdout), (3, ""), done.stderr)
        self.assertIn("refused", done.stderr)

    def test_read_only_actions_print_json(self):
        config = json.loads(self.run_cli("--print-config").stdout)
        self.assertEqual(config["unit_target"],
                         "/etc/systemd/system/docich-shared-overlay.service")
        self.assertIn("start", config["never_does"])
        self.assertEqual(config["owner_units"]["docich"], owner.DOCICH_UNIT)
        status = self.run_cli("--status")
        self.assertEqual(status.returncode, 0, status.stderr)
        payload = json.loads(status.stdout)
        self.assertIn("unit", payload)
        self.assertIn("resolved_unit", payload)
        self.assertIn("healthz", payload)

    def test_launcher_runs_the_module(self):
        launcher = ROOT / "bin/docich-shared-overlay-install"
        self.assertTrue(os.access(launcher, os.X_OK))
        done = subprocess.run([str(launcher), "--print-config"], capture_output=True,
                              text=True, timeout=30, check=False,
                              env={"PATH": os.environ.get("PATH", "")})
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(json.loads(done.stdout)["contract"], 1)


class StaticTest(unittest.TestCase):
    def test_no_lifecycle_verb_can_reach_the_privileged_path(self):
        source = (ROOT / "src/docich/shared_overlay_install.py").read_text()
        tree = ast.parse(source)
        strings = [n.value for n in ast.walk(tree)
                   if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        # The only literal place the lifecycle verbs may appear is the
        # human-readable never_does list (each verb exactly once).
        for verb in ("enable", "start", "restart", "stop", "disable"):
            hits = [s for s in strings if s == verb]
            self.assertEqual(len(hits), 1, f"{verb!r} must appear only in never_does")
        self.assertEqual(inst.MUTATING_SYSTEMCTL, frozenset({"daemon-reload"}))
        self.assertFalse(inst.READONLY_SYSTEMCTL & inst.MUTATING_SYSTEMCTL)


if __name__ == "__main__":
    unittest.main()
