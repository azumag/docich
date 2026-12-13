"""ADR 0006 stage 3 / ledger PR 6b: ops tools resolve the shared overlay owner.

Default ``DOCICH_SHARED_OVERLAY_OWNER`` (unset or ``soren``/``soviet``) keeps
every tool on ``soren-shared-overlay.service``; ``docich`` moves them to
``docich-shared-overlay.service``; invalid values fail closed.
"""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from docich import shared_overlay_owner as owner  # noqa: E402
from ops.vm_actions import reload_shared_overlay as reload_mod  # noqa: E402
from ops.vm_actions import shared_overlay_memory_guard as guard  # noqa: E402

PY_HELPER = ROOT / "ops/vm_actions/enable_twica_common_once.py"
_spec = importlib.util.spec_from_file_location("twica_enable_owner_test", PY_HELPER)
twica_enable = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(twica_enable)


class ResolveUnitTests(unittest.TestCase):
    def test_default_is_the_legacy_unit(self):
        self.assertEqual(owner.resolve_unit(environ={}), owner.SOREN_UNIT)

    def test_docich_flag_selects_the_docich_unit(self):
        env = {owner.OWNER_ENV_KEY: "docich"}
        self.assertEqual(owner.resolve_unit(environ=env), owner.DOCICH_UNIT)

    def test_soviet_alias_means_soren(self):
        env = {owner.OWNER_ENV_KEY: "soviet"}
        self.assertEqual(owner.resolve_unit(environ=env), owner.SOREN_UNIT)

    def test_invalid_value_fails_closed(self):
        for bad in ("both", "DOCICH", "1"):
            with self.subTest(bad=bad):
                env = {owner.OWNER_ENV_KEY: bad}
                with self.assertRaises(owner.SharedOverlayOwnerError):
                    owner.resolve_unit(environ=env)


class ReloadTargetTests(unittest.TestCase):
    def _receipt(self, mod, **kwargs):
        before = {"stream": [1, 10], "encoder": [2, 20], "audio": [3, 30],
                  "active": {"game": "hanjuku-hero"}}
        with patch.object(mod, "snapshot", return_value=before), \
                patch.object(mod, "readiness", return_value=(True, 0)), \
                patch.object(mod.subprocess, "run") as run:
            receipt = mod.reload_shared_overlay(**kwargs)
        return receipt, run

    def test_default_owner_restarts_the_soren_unit(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(owner.OWNER_ENV_KEY, None)
            _, run = self._receipt(reload_mod)
        self.assertEqual(
            run.call_args.args[0],
            ["sudo", "-n", "systemctl", "restart", owner.SOREN_UNIT])

    def test_docich_owner_restarts_the_docich_unit(self):
        env = {owner.OWNER_ENV_KEY: "docich"}
        with patch.dict(os.environ, env):
            _, run = self._receipt(reload_mod)
        self.assertEqual(
            run.call_args.args[0],
            ["sudo", "-n", "systemctl", "restart", owner.DOCICH_UNIT])

    def test_explicit_unit_parameter_wins(self):
        _, run = self._receipt(reload_mod, unit=owner.DOCICH_UNIT)
        self.assertEqual(
            run.call_args.args[0],
            ["sudo", "-n", "systemctl", "restart", owner.DOCICH_UNIT])


class MemoryGuardTargetTests(unittest.TestCase):
    def test_default_owner_measures_the_soren_unit(self):
        calls = []

        class Completed:
            stdout = "123\n"

        def run(args, **kwargs):
            calls.append(args)
            return Completed()

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(owner.OWNER_ENV_KEY, None)
            assert guard.memory_current(run=run) == 123
        self.assertEqual(calls, [["systemctl", "show", owner.SOREN_UNIT,
                                  "-p", "MemoryCurrent", "--value"]])

    def test_docich_owner_measures_the_docich_unit(self):
        calls = []

        class Completed:
            stdout = "456\n"

        def run(args, **kwargs):
            calls.append(args)
            return Completed()

        env = {owner.OWNER_ENV_KEY: "docich"}
        with patch.dict(os.environ, env):
            assert guard.memory_current(run=run) == 456
        self.assertEqual(calls, [["systemctl", "show", owner.DOCICH_UNIT,
                                  "-p", "MemoryCurrent", "--value"]])

    def test_explicit_unit_parameter_wins(self):
        calls = []

        class Completed:
            stdout = "789\n"

        def run(args, **kwargs):
            calls.append(args)
            return Completed()

        assert guard.memory_current(unit=owner.DOCICH_UNIT, run=run) == 789
        self.assertEqual(calls[0][2], owner.DOCICH_UNIT)


class TwicaRestartTargetTests(unittest.TestCase):
    def test_restart_uses_the_resolved_unit(self):
        seen = []

        class Completed:
            returncode = 0

        def fake_run(argv, **kwargs):
            seen.append(list(argv))
            return Completed()

        def health():
            return True

        with patch.object(twica_enable, "_resolve_overlay_unit",
                          return_value=owner.DOCICH_UNIT) as resolve, \
                patch.object(twica_enable.subprocess, "run", fake_run), \
                patch.object(twica_enable.time, "monotonic", side_effect=[0, 0, 1]), \
                patch.object(twica_enable.time, "sleep"), \
                patch.object(twica_enable, "_shared_overlay_health_ready", health):
            twica_enable._restart_shared_overlay()
        resolve.assert_called_once()
        self.assertEqual(
            seen[0],
            ["sudo", "-n", "systemctl", "restart", owner.DOCICH_UNIT])
        self.assertEqual(
            seen[1],
            ["systemctl", "is-active", "--quiet", owner.DOCICH_UNIT])


class DiagnosticsRecognitionTests(unittest.TestCase):
    """docich-side argv must classify under the same shared-overlay owner."""

    @classmethod
    def setUpClass(cls):
        path = ROOT / "ops/vm_actions/collect_diagnostics.py"
        spec = importlib.util.spec_from_file_location("collect_diag_owner_test", path)
        cls.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.module)

    def _label(self, argv):
        return self.module._browser_owner_label(argv)

    def test_docich_runner_argv_maps_to_the_shared_overlay_owner(self):
        label = self._label([
            "/bin/bash", "/home/ubuntu/docich/bin/docich-shared-overlay-run"])
        self.assertEqual(label, "soren-shared-overlay")
        label = self._label([
            "node", "/home/ubuntu/docich/overlays/shared_overlay.mjs"])
        self.assertEqual(label, "soren-shared-overlay")

    def test_memory_alert_accepts_the_docich_owner_label(self):
        path = ROOT / "ops/vm_actions/shared_overlay_memory_alert.py"
        spec = importlib.util.spec_from_file_location("mem_alert_owner_test", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        wrapper = {"status": "diagnosed", "diagnostics": {"browser_processes": {
            "status": "ok", "scan_complete": 1,
            "by_owner": {"docich-shared-overlay": {"renderer_rss_mb": 5000.0}},
        }}}
        result = module.assess(wrapper)
        self.assertEqual(result["available"], 1)
        self.assertEqual(result["severity"], "warn")


if __name__ == "__main__":
    unittest.main()
