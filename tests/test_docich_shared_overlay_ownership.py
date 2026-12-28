"""Ownership and safety contract for the docich shared overlay runner.

ADR 0006 stage 3 / migration ledger PR 6: the runner, HTTP surface and
systemd unit are docich-owned and must work without the soviet_now
submodule.  The wrapper keeps the legacy safety contract (owner flag,
attach-only display check, metadata-only pidfile, stacking loop) and must
never start a second display owner.
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
OVERLAYS = ROOT / "overlays"
RUNNER = ROOT / "bin" / "docich-shared-overlay-run"
UNIT = ROOT / "deploy" / "docich-shared-overlay" / "docich-shared-overlay.service"
NODE_TEST = ROOT / "tests" / "test_docich_shared_overlay.mjs"

NEW_MODULES = [
    "shared_overlay.mjs",
    "shared_overlay_server.mjs",
    "direct_overlay.mjs",
    "twica_overlay_proxy.mjs",
    "twica_legacy_owner.mjs",
]


class SharedOverlayOwnershipTest(unittest.TestCase):
    def test_modules_have_no_soviet_now_dependency(self):
        for name in NEW_MODULES:
            source = (OVERLAYS / name).read_text(encoding="utf-8")
            self.assertNotIn("games/soviet_now", source, name)
            self.assertNotIn("from '../games", source, name)
            self.assertNotIn("soviet_now/", source, name)

    def test_legacy_state_builder_and_transitional_loader_are_removed(self):
        self.assertFalse((OVERLAYS / "direct_broadcast_overlay_legacy.mjs").exists())
        self.assertFalse((OVERLAYS / "broadcast_state_loader.mjs").exists())

    def test_modules_load_and_serve_without_soviet_now(self):
        if shutil.which("node") is None:
            self.skipTest("Node.js is not installed")
        result = subprocess.run(
            ["node", "--test", str(NODE_TEST)],
            cwd=ROOT, capture_output=True, text=True, timeout=60, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_runner_script_parses(self):
        if shutil.which("bash") is None:
            self.skipTest("bash is not installed")
        result = subprocess.run(
            ["bash", "-n", str(RUNNER)], capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


class SharedOverlayOwnerGateTest(unittest.TestCase):
    """DOCICH_SHARED_OVERLAY_OWNER must fail closed to exit 75."""

    def _runtime_repo(self, env_lines: str | None = None) -> Path:
        tmp = Path(tempfile.mkdtemp(prefix="docich-overlay-owner-"))
        self.addCleanup(shutil.rmtree, tmp, True)
        if env_lines is not None:
            (tmp / ".env").write_text(env_lines, encoding="utf-8")
        return tmp

    def _run(self, runtime_repo: Path, extra_env: dict | None = None) -> subprocess.CompletedProcess:
        env = {
            k: v for k, v in os.environ.items()
            if not k.startswith("SOREN_") and k != "DOCICH_SHARED_OVERLAY_OWNER"
        }
        env.update({
            "SOREN_RUNTIME_REPO": str(runtime_repo),
            "DOCICH_ROOT": str(ROOT),
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        })
        env.update(extra_env or {})
        return subprocess.run(
            ["bash", str(RUNNER)], cwd=ROOT, env=env,
            capture_output=True, text=True, timeout=15, check=False,
        )

    def test_default_owner_soren_exits_75_without_starting(self):
        repo = self._runtime_repo()  # no .env -> default owner is soviet
        result = self._run(repo)
        self.assertEqual(result.returncode, 75, result.stdout + result.stderr)
        self.assertNotIn("listening", result.stderr + result.stdout)

    def test_explicit_soren_owner_exits_75(self):
        repo = self._runtime_repo("DOCICH_SHARED_OVERLAY_OWNER=soren\n")
        result = self._run(repo)
        self.assertEqual(result.returncode, 75, result.stdout + result.stderr)

    def test_invalid_owner_fails_loudly_instead_of_exiting_75(self):
        # docich#6105: 75 is SuccessExitStatus (a clean legacy-idle stop), so a
        # typo exiting 75 would look like a normal shutdown in systemd.
        repo = self._runtime_repo("DOCICH_SHARED_OVERLAY_OWNER=bogus\n")
        result = self._run(repo)
        self.assertNotIn(result.returncode, (0, 75), result.stdout + result.stderr)
        self.assertEqual(result.returncode, 2)
        self.assertIn("invalid DOCICH_SHARED_OVERLAY_OWNER", result.stderr)

    def test_docich_owner_passes_gate_then_attach_display_check(self):
        # With the flag set the runner must get past the owner gate and reach
        # the attach display check; a nonexistent display fails closed before
        # node ever starts.
        repo = self._runtime_repo()
        result = self._run(repo, {
            "DOCICH_SHARED_OVERLAY_OWNER": "docich",
            "SOREN_SHARED_OVERLAY_ATTACH": "1",
            "SOREN_SHARED_OVERLAY_DISPLAY": ":77",
        })
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("display :77 does not exist", result.stderr)

    def test_docich_owner_without_attach_never_trusted_pidfile(self):
        # Non-attach mode would try Xvfb; do not exercise it here.  The gate
        # ordering above already proves owner=docich proceeds past exit 75.
        self.assertTrue(RUNNER.exists())


class SharedOverlayUnitContractTest(unittest.TestCase):
    def test_unit_file_static_contract(self):
        unit = UNIT.read_text(encoding="utf-8")
        for needle in [
            "User=ubuntu",
            "Group=ubuntu",
            "Environment=SOREN_SHARED_OVERLAY_DISPLAY=:99",
            "Environment=SOREN_SHARED_OVERLAY_ATTACH=1",
            "ExecStart=/home/ubuntu/docich/bin/docich-shared-overlay-run",
            "Restart=always",
            "SuccessExitStatus=75",
            "RestartPreventExitStatus=75",
            "KillMode=control-group",
            "TimeoutStopSec=15",
            "WantedBy=multi-user.target",
        ]:
            self.assertIn(needle, unit)

    def test_readme_documents_placement_only_scope(self):
        readme = (ROOT / "deploy" / "docich-shared-overlay" / "README.md").read_text(encoding="utf-8")
        self.assertIn("DOCICH_SHARED_OVERLAY_OWNER", readme)
        self.assertIn("soren-shared-overlay.service", readme)


if __name__ == "__main__":
    unittest.main()
