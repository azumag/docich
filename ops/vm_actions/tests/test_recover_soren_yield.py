import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "ops/vm_actions"))

import recover_soren_yield  # noqa: E402


class RecoverSorenYieldTests(unittest.TestCase):
    def _fixture(self, tmp, *, game="hanjuku-hero", parked=True, env=None):
        base = Path(tmp)
        docich_root = base / "docich"
        state_dir = docich_root / "run-soren-live"
        state_dir.mkdir(parents=True)
        config_dir = docich_root / "config"
        config_dir.mkdir()
        (config_dir / "docich.soren-live.toml").write_text(
            '[corner_rotation]\n'
            'enabled=true\n'
            'corners=[{id="hanjuku-hero",adapter="game",game="hanjuku-hero"}]\n',
            encoding="utf-8",
        )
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
            "    if len(sys.argv) > 6 and sys.argv[6]:\n"
            "        value['game'] = sys.argv[6]\n"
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

    def test_maps_nested_active_game_to_catalog_corner_and_adapter(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "SOREN_YIELD_MODE_ENABLED": "1",
                "SOREN_YIELD_CORNER_ALLOWLIST": json.dumps({
                    "text-game": {"pip_mode": "show", "pip_rect": "live_status"},
                }),
            }
            recovery, _soren, _state, _lifecycle, yield_file = self._fixture(
                tmp, game="robots", env=env)
            config = _soren.parent / "docich/config/docich.soren-live.toml"
            config.write_text(
                '[corner_rotation]\nenabled=true\n'
                'corners=[{id="text-game",adapter="text_game",game="text-game",games=["robots"]}]\n',
                encoding="utf-8",
            )

            result = recovery.run()

            self.assertEqual(result["status"], "completed")
            value = json.loads(yield_file.read_text(encoding="utf-8"))
            self.assertEqual(value["corner"], "text-game")
            self.assertEqual(value["pip_mode"], "show")
            self.assertEqual(value["pip_rect"], "144x81@(808,635)")

    def test_meriken_records_game_key_for_drain_skip(self):
        # コーナー id と切替 target がずれるコーナー（meriken -> soren91）は
        # game キーが drain/stop スキップ照合に必須。activate へ第6引数で
        # spec.game が渡され、state に game が記録されること。
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "SOREN_YIELD_MODE_ENABLED": "1",
                "SOREN_YIELD_CORNER_ALLOWLIST": json.dumps({
                    "meriken": {"pip_mode": "show", "pip_rect": "default"},
                }),
            }
            recovery, _soren, _state, _lifecycle, yield_file = self._fixture(
                tmp, game="soren91", env=env)
            config = _soren.parent / "docich/config/docich.soren-live.toml"
            config.write_text(
                '[corner_rotation]\nenabled=true\n'
                'corners=[{id="meriken",adapter="meriken",game="soren91"}]\n',
                encoding="utf-8",
            )

            result = recovery.run()

            self.assertEqual(result["status"], "completed")
            value = json.loads(yield_file.read_text(encoding="utf-8"))
            self.assertEqual(value["corner"], "meriken")
            self.assertEqual(value["game"], "soren91")
            self.assertEqual(value["pip_mode"], "show")
            self.assertEqual(value["pip_rect"], "256x144@(992,560)")

    def test_meriken_reactivates_when_game_key_missing(self):
        # 旧 control script が残した game 無し state（game != corner なので
        # corner 一致だけでは照合できない）は張り直して game を記録する。
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "SOREN_YIELD_MODE_ENABLED": "1",
                "SOREN_YIELD_CORNER_ALLOWLIST": json.dumps({
                    "meriken": {"pip_mode": "show", "pip_rect": "default"},
                }),
            }
            recovery, _soren, _state, _lifecycle, yield_file = self._fixture(
                tmp, game="soren91", env=env)
            config = _soren.parent / "docich/config/docich.soren-live.toml"
            config.write_text(
                '[corner_rotation]\nenabled=true\n'
                'corners=[{id="meriken",adapter="meriken",game="soren91"}]\n',
                encoding="utf-8",
            )
            yield_file.write_text(json.dumps({
                "active": True, "corner": "meriken", "expires_at": 9999999999,
                "pip_mode": "show", "pip_rect": "256x144@(992,560)",
            }), encoding="utf-8")

            result = recovery.run()

            self.assertEqual(result["status"], "completed")
            value = json.loads(yield_file.read_text(encoding="utf-8"))
            self.assertEqual(value["game"], "soren91")

    def test_meriken_recovers_with_old_control_script_via_game_patch(self):
        # ローリングデプロイ混在期の旧 control script は第6引数（game）を
        # 記録しない。activate 成功後も game が欠けるが、game 差分だけなら
        # set_yield_state_game で補正して復旧を完了させる（activate 失敗扱いで
        # 裏ゲームを止めたままにしない）。
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "SOREN_YIELD_MODE_ENABLED": "1",
                "SOREN_YIELD_CORNER_ALLOWLIST": json.dumps({
                    "meriken": {"pip_mode": "show", "pip_rect": "default"},
                }),
            }
            recovery, soren, _state, _lifecycle, yield_file = self._fixture(
                tmp, game="soren91", env=env)
            config = soren.parent / "docich/config/docich.soren-live.toml"
            config.write_text(
                '[corner_rotation]\nenabled=true\n'
                'corners=[{id="meriken",adapter="meriken",game="soren91"}]\n',
                encoding="utf-8",
            )
            soren.joinpath("broadcast_yield_control.sh").write_text(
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

            result = recovery.run()

            self.assertEqual(result["status"], "completed")
            value = json.loads(yield_file.read_text(encoding="utf-8"))
            self.assertEqual(value["corner"], "meriken")
            self.assertEqual(value["game"], "soren91")
            self.assertEqual(value["pip_mode"], "show")
            self.assertEqual(value["pip_rect"], "256x144@(992,560)")

    def test_non_game_mismatch_does_not_patch_game(self):
        # activate 後に pip_rect が不一致かつ game も欠ける場合、game 差分
        # だけではないので set_yield_state_game は呼ばず、game を書かずに
        # yield_activate_failed で fail-closed する。
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "SOREN_YIELD_MODE_ENABLED": "1",
                "SOREN_YIELD_CORNER_ALLOWLIST": json.dumps({
                    "meriken": {"pip_mode": "show", "pip_rect": "default"},
                }),
            }
            recovery, soren, _state, _lifecycle, yield_file = self._fixture(
                tmp, game="soren91", env=env)
            config = soren.parent / "docich/config/docich.soren-live.toml"
            config.write_text(
                '[corner_rotation]\nenabled=true\n'
                'corners=[{id="meriken",adapter="meriken",game="soren91"}]\n',
                encoding="utf-8",
            )
            soren.joinpath("broadcast_yield_control.sh").write_text(
                "#!/bin/bash\n"
                "exec python3 - \"$@\" <<'PY'\n"
                "import json, os, sys\n"
                f"path = {str(yield_file)!r}\n"
                "if sys.argv[1] == 'activate':\n"
                "    value = {'active': True, 'corner': sys.argv[2], 'expires_at': 9999999999}\n"
                "    if len(sys.argv) > 5 and sys.argv[4] == 'show' and sys.argv[5]:\n"
                "        value.update(pip_mode='show', pip_rect='320x180@(960,540)')\n"
                "    open(path, 'w').write(json.dumps(value))\n"
                "elif sys.argv[1] == 'deactivate':\n"
                "    try: os.unlink(path)\n"
                "    except FileNotFoundError: pass\n"
                "PY\n",
                encoding="utf-8",
            )
            with mock.patch.object(
                    recover_soren_yield.yield_driver, "set_yield_state_game",
                    side_effect=AssertionError("patch must not run")):
                result = recovery.run()

            self.assertEqual(result["status"], "incomplete")
            self.assertEqual(result["reason"], "yield_activate_failed")
            value = json.loads(yield_file.read_text(encoding="utf-8"))
            self.assertNotIn("game", value)

    def test_game_patch_failure_fails_closed(self):
        # game 差分だけでも set_yield_state_game が失敗したら復旧を完了に
        # せず yield_activate_failed で fail-closed する。
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "SOREN_YIELD_MODE_ENABLED": "1",
                "SOREN_YIELD_CORNER_ALLOWLIST": json.dumps({
                    "meriken": {"pip_mode": "show", "pip_rect": "default"},
                }),
            }
            recovery, soren, _state, _lifecycle, yield_file = self._fixture(
                tmp, game="soren91", env=env)
            config = soren.parent / "docich/config/docich.soren-live.toml"
            config.write_text(
                '[corner_rotation]\nenabled=true\n'
                'corners=[{id="meriken",adapter="meriken",game="soren91"}]\n',
                encoding="utf-8",
            )
            soren.joinpath("broadcast_yield_control.sh").write_text(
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
            with mock.patch.object(
                    recover_soren_yield.yield_driver, "set_yield_state_game",
                    return_value=SimpleNamespace(ok=False)) as patch_game:
                result = recovery.run()

            patch_game.assert_called_once()
            self.assertEqual(result["status"], "incomplete")
            self.assertEqual(result["reason"], "yield_activate_failed")
            value = json.loads(yield_file.read_text(encoding="utf-8"))
            self.assertNotIn("game", value)

    def test_non_overlay_adapter_degrades_show_to_hidden(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                "SOREN_YIELD_MODE_ENABLED": "1",
                "SOREN_YIELD_CORNER_ALLOWLIST": json.dumps({
                    "yosou-oh": {"pip_mode": "show", "pip_rect": "live_status"},
                }),
            }
            recovery, _soren, _state, _lifecycle, yield_file = self._fixture(
                tmp, game="yosou-view", env=env)
            config = _soren.parent / "docich/config/docich.soren-live.toml"
            config.write_text(
                '[corner_rotation]\nenabled=true\n'
                'corners=[{id="yosou-oh",adapter="yoso",game="yosou-view"}]\n',
                encoding="utf-8",
            )

            result = recovery.run()

            self.assertEqual(result["status"], "completed")
            value = json.loads(yield_file.read_text(encoding="utf-8"))
            self.assertEqual(value["corner"], "yosou-oh")
            self.assertNotIn("pip_mode", value)
            self.assertNotIn("pip_rect", value)

    def test_activation_without_requested_pip_is_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            recovery, soren, state, _lifecycle, yield_file = self._fixture(tmp)
            (soren / "broadcast_yield_control.sh").write_text(
                "#!/bin/bash\n"
                "if [ \"$1\" = activate ]; then\n"
                f"  printf '%s' '{{\"active\": true, \"corner\": \"'$2'\", \"expires_at\": 9999999999}}' > '{yield_file}'\n"
                "  echo ok\n"
                "fi\n",
                encoding="utf-8",
            )

            result = recovery.run()

            self.assertEqual(result["status"], "incomplete")
            self.assertEqual(result["reason"], "yield_activate_failed")
            self.assertTrue((state / "soren_loop.paused").exists())

    def test_unresolved_active_game_is_fail_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            recovery, _soren, _state, lifecycle, yield_file = self._fixture(tmp, game="unknown-game")
            result = recovery.run()
            self.assertEqual(result["status"], "incomplete")
            self.assertEqual(result["reason"], "yield_not_applicable")
            self.assertFalse(yield_file.exists())
            self.assertTrue((lifecycle / "request.json").exists())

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
