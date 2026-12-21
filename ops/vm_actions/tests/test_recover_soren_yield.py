import json
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "ops/vm_actions"))

import recover_soren_yield  # noqa: E402


class RecoverSorenYieldTests(unittest.TestCase):
    def _fixture(self, tmp, *, game="hanjuku-hero", parked=True, env=None):
        base = Path(tmp)
        docich_root = base / "docich"
        state_dir = docich_root / "run-soren-live"
        state_dir.mkdir(parents=True)
        (state_dir / "game_switch.json").write_text(
            json.dumps({"phase": "ready", "active": {"game": game}}),
            encoding="utf-8",
        )
        soren_root = base / "soren"
        state = soren_root / "tmp/state"
        lifecycle = state / "game_lifecycle"
        lifecycle.mkdir(parents=True)
        yield_file = state / "broadcast_yield.json"
        (soren_root / "broadcast_yield_control.sh").write_text(
            "#!/bin/bash\n"
            "exec python3 - \"$@\" <<'PY'\n"
            "import json, os, sys\n"
            f"path = {str(yield_file)!r}\n"
            "if sys.argv[1] == 'activate':\n"
            "    value = {'active': True, 'corner': sys.argv[2], 'expires_at': 9999999999}\n"
            "    if len(sys.argv) > 5 and sys.argv[4] == 'show' and sys.argv[5]:\n"
            "        value.update(pip_mode='show', pip_rect=sys.argv[5])\n"
            "    open(path, 'w').write(json.dumps(value))\n"
            "elif sys.argv[1] == 'deactivate':\n"
            "    try: os.unlink(path)\n"
            "    except FileNotFoundError: pass\n"
            "PY\n",
            encoding="utf-8",
        )
        lifecycle_control = soren_root / "game_lifecycle_control.sh"
        lifecycle_control.write_text(
            "#!/bin/bash\n"
            "exec python3 - \"$@\" <<'PY'\n"
            "import os, sys\n"
            f"root = {str(soren_root)!r}\n"
            "if sys.argv[1] != 'fresh-start': raise SystemExit(2)\n"
            "if os.path.exists(root + '/lifecycle_fail'): raise SystemExit(1)\n"
            "for name in ('request.json', 'ack.json'):\n"
            "    try: os.unlink(root + '/tmp/state/game_lifecycle/' + name)\n"
            "    except FileNotFoundError: pass\n"
            "for name in ('improve_daemon', 'prediction_worker', 'soren_loop', 'soviet_watchdog'):\n"
            "    try: os.unlink(root + '/tmp/state/' + name + '.paused')\n"
            "    except FileNotFoundError: pass\n"
            "PY\n",
            encoding="utf-8",
        )
        lifecycle_control.chmod(0o755)
        if parked:
            (lifecycle / "request.json").write_text(
                json.dumps({"request_id": "11111111-2222-4333-8444-555555555555"}),
                encoding="utf-8",
            )
            (lifecycle / "ack.json").write_text(
                json.dumps({
                    "request_id": "11111111-2222-4333-8444-555555555555",
                    "status": "stopped",
                }),
                encoding="utf-8",
            )
            for name in ("improve_daemon", "prediction_worker", "soren_loop", "soviet_watchdog"):
                (state / f"{name}.paused").write_text(
                    "lifecycle:11111111-2222-4333-8444-555555555555", encoding="utf-8")
        if env is None:
            env = {
                "SOREN_YIELD_MODE_ENABLED": "1",
                "SOREN_YIELD_CORNER_ALLOWLIST": json.dumps({
                    "hanjuku-hero": {"pip_mode": "show", "pip_rect": "live_status"},
                }),
            }
        recovery = recover_soren_yield.YieldRecovery(
            docich_root=docich_root,
            soren_root=soren_root,
            state_dir=state_dir,
            yield_env=base / "soren-yield.env",
            environ=env,
        )
        return recovery, soren_root, state, lifecycle, yield_file

    def test_unparks_parked_yield_and_activates_pip(self):
        with tempfile.TemporaryDirectory() as tmp:
            recovery, _soren, state, lifecycle, yield_file = self._fixture(tmp)
            result = recovery.run()
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["reason"], "unparked")
            value = json.loads(yield_file.read_text(encoding="utf-8"))
            self.assertEqual(value["corner"], "hanjuku-hero")
            self.assertEqual(value["pip_mode"], "show")
            self.assertEqual(value["pip_rect"], "144x81@(808,635)")
            self.assertFalse((lifecycle / "request.json").exists())
            self.assertFalse((lifecycle / "ack.json").exists())
            for name in ("improve_daemon", "prediction_worker", "soren_loop", "soviet_watchdog"):
                self.assertFalse((state / f"{name}.paused").exists())

    def test_refuses_when_sorengame_is_already_active(self):
        with tempfile.TemporaryDirectory() as tmp:
            recovery, _soren, _state, lifecycle, yield_file = self._fixture(tmp, game="sorengame")
            result = recovery.run()
            self.assertEqual(result["status"], "incomplete")
            self.assertEqual(result["reason"], "yield_not_applicable")
            self.assertFalse(yield_file.exists())
            self.assertTrue((lifecycle / "request.json").exists())

    def test_refuses_when_fresh_start_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            recovery, soren, state, _lifecycle, _yield = self._fixture(tmp)
            (soren / "lifecycle_fail").write_text("1", encoding="utf-8")
            result = recovery.run()
            self.assertEqual(result["status"], "incomplete")
            self.assertEqual(result["reason"], "fresh_start_failed")
            self.assertTrue((state / "soren_loop.paused").exists())

    def test_already_unparked_is_noop_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            recovery, _soren, _state, _lifecycle, yield_file = self._fixture(tmp, parked=False)
            result = recovery.run()
            self.assertEqual(result["status"], "completed")
            self.assertEqual(result["reason"], "already_unparked")
            self.assertTrue(yield_file.exists())

    def test_refuses_when_yield_mode_is_disabled(self):
        with tempfile.TemporaryDirectory() as tmp:
            recovery, _soren, _state, _lifecycle, _yield = self._fixture(tmp, env={})
            result = recovery.run()
            self.assertEqual(result["status"], "incomplete")
            self.assertEqual(result["reason"], "yield_disabled")

    def test_env_file_parser_handles_quoted_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "soren-yield.env"
            path.write_text(
                "SOREN_YIELD_MODE_ENABLED=1\n"
                "SOREN_YIELD_CORNER_ALLOWLIST='{\"hanjuku-hero\":{\"pip_mode\":\"show\"}}'\n",
                encoding="utf-8",
            )
            values = recover_soren_yield._read_env_file(path)
            self.assertEqual(values["SOREN_YIELD_MODE_ENABLED"], "1")
            self.assertEqual(
                values["SOREN_YIELD_CORNER_ALLOWLIST"],
                '{"hanjuku-hero":{"pip_mode":"show"}}',
            )


if __name__ == "__main__":
    unittest.main()
