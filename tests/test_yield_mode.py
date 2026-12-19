"""yield_mode / yield_driver のユニットテスト (ADR 0009 段階 4)。

必須不変条件:
1. 既定 OFF で既存挙動が一切変わらない（全コーナー legacy）
2. soren91 は allowlist に書かれても強制拒否
3. allowlist 外・壊れた設定は fail-closed で legacy
4. yield 決定時は skip_drain=True・must_not_steal_focus=True
5. yield 状態は再起動を跨いで継承される（ファイル駆動）
"""

import json
import os
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from docich.yield_mode import (  # noqa: E402
    DEFAULT_PIP_MODE,
    YieldConfig,
    decide_corner_yield,
    validate_allowlist,
)
from docich import yield_driver  # noqa: E402


class TestDefaultOffRegression(unittest.TestCase):
    """既定 OFF 時に従来挙動（legacy = 停止パス）が一切変わらないこと。"""

    def test_default_config_is_disabled(self):
        config = YieldConfig()
        self.assertFalse(config.enabled)
        for corner in ("weather", "jiji-news", "hanjuku", "nethack"):
            decision = decide_corner_yield(corner, config)
            self.assertEqual(decision.mode, "legacy", corner)
            self.assertFalse(decision.skip_drain)
            self.assertFalse(decision.yields)

    def test_env_unset_means_disabled(self):
        config = YieldConfig.from_env({})
        self.assertFalse(config.enabled)
        decision = decide_corner_yield("weather", config)
        self.assertEqual(decision.mode, "legacy")

    def test_env_enabled_but_empty_allowlist_yields_nothing(self):
        config = YieldConfig.from_env({"SOREN_YIELD_MODE_ENABLED": "1"})
        self.assertEqual(decide_corner_yield("weather", config).mode, "legacy")


class TestSoren91HardRejection(unittest.TestCase):
    """soren91 は allowlist に書かれても強制拒否（ADR 0009 明示除外）。"""

    def config_with(self, corner, pip_mode="hidden"):
        return YieldConfig(enabled=True, allowlist={corner: pip_mode})

    def test_soren91_rejected_even_when_allowlisted(self):
        config = self.config_with("soren91")
        decision = decide_corner_yield("soren91", config)
        self.assertEqual(decision.mode, "legacy")
        self.assertIn("除外", decision.reason)

    def test_soren91_rejected_via_env_allowlist(self):
        config = YieldConfig.from_env({
            "SOREN_YIELD_MODE_ENABLED": "1",
            "SOREN_YIELD_CORNER_ALLOWLIST": json.dumps({"soren91": "show"}),
        })
        self.assertEqual(decide_corner_yield("soren91", config).mode, "legacy")

    def test_validate_allowlist_flags_soren91(self):
        problems = validate_allowlist({"soren91": "hidden", "weather": "hidden"})
        self.assertTrue(any("soren91" in p for p in problems))
        self.assertFalse(any("weather" in p for p in problems))

    def test_sorengame_itself_never_yielded(self):
        config = self.config_with("sorengame")
        self.assertEqual(decide_corner_yield("sorengame", config).mode, "legacy")


class TestFailClosed(unittest.TestCase):
    def test_unlisted_corner_is_legacy(self):
        config = YieldConfig(enabled=True, allowlist={"weather": "hidden"})
        self.assertEqual(decide_corner_yield("jiji-news", config).mode, "legacy")

    def test_broken_allowlist_json_disables_everything(self):
        config = YieldConfig.from_env({
            "SOREN_YIELD_MODE_ENABLED": "1",
            "SOREN_YIELD_CORNER_ALLOWLIST": "{broken json",
        })
        self.assertFalse(config.enabled)
        self.assertEqual(decide_corner_yield("weather", config).mode, "legacy")

    def test_unknown_pip_mode_falls_back_to_hidden(self):
        config = YieldConfig(enabled=True, allowlist={"weather": "bogus"})
        decision = decide_corner_yield("weather", config)
        self.assertEqual(decision.mode, "yield")
        self.assertEqual(decision.pip_mode, DEFAULT_PIP_MODE)

    def test_empty_corner_is_legacy(self):
        config = YieldConfig(enabled=True, allowlist={"weather": "hidden"})
        self.assertEqual(decide_corner_yield("", config).mode, "legacy")
        self.assertEqual(decide_corner_yield(None, config).mode, "legacy")


class TestYieldDecisionContract(unittest.TestCase):
    def test_allowlisted_corner_yields_with_contract_flags(self):
        config = YieldConfig(enabled=True, allowlist={"weather": "hidden"})
        decision = decide_corner_yield("weather", config)
        self.assertTrue(decision.yields)
        self.assertEqual(decision.pip_mode, "hidden")
        # drain（試合終了待ち）を待たず即座に明け渡す契約
        self.assertTrue(decision.skip_drain)
        # yield 中の再起動で配信面・X11 フォーカスを奪わない契約の目印
        self.assertTrue(decision.must_not_steal_focus)

    def test_env_allowlist_list_form_defaults_hidden(self):
        config = YieldConfig.from_env({
            "SOREN_YIELD_MODE_ENABLED": "1",
            "SOREN_YIELD_CORNER_ALLOWLIST": json.dumps(["weather", "jiji-news"]),
        })
        self.assertEqual(decide_corner_yield("weather", config).pip_mode, "hidden")
        self.assertEqual(decide_corner_yield("jiji-news", config).mode, "yield")

    def test_pip_mode_show_only_when_explicit(self):
        config = YieldConfig(enabled=True, allowlist={"weather": "show"})
        self.assertEqual(decide_corner_yield("weather", config).pip_mode, "show")


class TestYieldDriver(unittest.TestCase):
    """ドライバの activate/deactivate と再起動継承の契約。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state_file = os.path.join(self.tmp.name, "broadcast_yield.json")
        self.audit_file = os.path.join(self.tmp.name, "audit.jsonl")
        # 本物の broadcast_yield_control.sh は soviet_now にあるが、docich 側
        # テストでは最小の互換実装を使う（契約: activate は状態ファイルを書き、
        # deactivate は消す）。
        self.script = os.path.join(self.tmp.name, "control.sh")
        Path(self.script).write_text(textwrap.dedent(f"""\
            #!/bin/bash
            case "$1" in
            activate)
              printf '%s' '{{"active": true, "corner": "'"$2"'", "since": 1, "expires_at": 9999999999}}' > '{self.state_file}'
              echo activated ;;
            deactivate)
              rm -f '{self.state_file}'
              echo deactivated ;;
            status) exit 0 ;;
            *) exit 2 ;;
            esac
        """), encoding="utf-8")
        self.script_permissions()

    def script_permissions(self):
        os.chmod(self.script, os.stat(self.script).st_mode | stat.S_IEXEC)

    def test_activate_writes_state_and_deactivate_clears(self):
        result = yield_driver.activate_yield("weather", script=self.script)
        self.assertTrue(result.ok, result.detail)
        self.assertTrue(yield_driver.yield_active(state_file=self.state_file))
        result = yield_driver.deactivate_yield(script=self.script)
        self.assertTrue(result.ok, result.detail)
        self.assertFalse(yield_driver.yield_active(state_file=self.state_file))

    def test_state_survives_restart_inheritance_contract(self):
        """yield 中に sorengame が再起動しても状態は継承される。

        状態はファイル駆動でプロセスに紐付かないため、「再起動」（ここでは
        別プロセスからの再読み）後も活性のままであることを固定する。
        """
        yield_driver.activate_yield("weather", script=self.script)
        # 別プロセスから読んでも活性 = 再起動継承
        proc = subprocess.run(
            [sys.executable, "-c",
             f"import sys; sys.path.insert(0, {str(Path(__file__).resolve().parent.parent / 'src')!r});"
             f"from docich import yield_driver; print(yield_driver.yield_active(state_file={self.state_file!r}))"],
            capture_output=True, text=True, timeout=15,
        )
        self.assertIn("True", proc.stdout, proc.stderr)

    def test_expired_state_is_inactive(self):
        Path(self.state_file).write_text(json.dumps({"active": True, "expires_at": 1}), encoding="utf-8")
        self.assertFalse(yield_driver.yield_active(state_file=self.state_file))

    def test_missing_state_is_inactive(self):
        self.assertFalse(yield_driver.yield_active(state_file=self.state_file))

    def test_missing_control_script_returns_error_not_exception(self):
        result = yield_driver.activate_yield("weather", script="/nonexistent/control.sh")
        self.assertFalse(result.ok)

    def test_empty_corner_rejected(self):
        result = yield_driver.activate_yield("", script=self.script)
        self.assertFalse(result.ok)


if __name__ == "__main__":
    unittest.main()


class TestRotationReconcileWiring(unittest.TestCase):
    """corner_rotation._reconcile_broadcast_yield の配線テスト。

    既定 OFF ではドライバを一切呼ばないこと（回帰）、ON では allowlist
    対象コーナー占有中だけ activate / 終了で deactivate されることを固定する。
    """

    def _reconcile(self, state, env):
        from docich.corner_rotation import CornerRotationManager
        from docich import yield_mode
        # YieldConfig.from_env をテスト用環境に差し替える
        original = yield_mode.YieldConfig.from_env
        yield_mode.YieldConfig.from_env = classmethod(
            lambda cls, env_override=None: original(env)
        )
        try:
            # インスタンス不要: メソッドは self を参照しない（ドライバのみ）
            CornerRotationManager._reconcile_broadcast_yield(None, state)
        finally:
            yield_mode.YieldConfig.from_env = original

    def _enabled_env(self, allowlist):
        return {
            "SOREN_YIELD_MODE_ENABLED": "1",
            "SOREN_YIELD_CORNER_ALLOWLIST": json.dumps(allowlist),
        }

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state_file = os.path.join(self.tmp.name, "by.json")
        self._env_patchers = []
        # ドライバが参照する状態ファイルを隔離し、実 control script は使わず
        # 状態ファイルだけを操作する最小 control stub を張る
        self.script = os.path.join(self.tmp.name, "control.sh")
        Path(self.script).write_text(
            "#!/bin/bash\n"
            "case \"$1\" in\n"
            f"activate) printf '%s' '{{\"active\": true, \"corner\": \"'$2'\", \"expires_at\": 9999999999}}' > '{self.state_file}'; echo ok ;;\n"
            f"deactivate) rm -f '{self.state_file}'; echo ok ;;\n"
            "esac\n", encoding="utf-8")
        os.chmod(self.script, 0o755)
        self._old_script = yield_driver.DEFAULT_CONTROL_SCRIPT
        self._old_state_env = os.environ.get("BROADCAST_YIELD_STATE_FILE")
        yield_driver.DEFAULT_CONTROL_SCRIPT = self.script
        os.environ["BROADCAST_YIELD_STATE_FILE"] = self.state_file
        self.addCleanup(self._restore)

    def _restore(self):
        yield_driver.DEFAULT_CONTROL_SCRIPT = self._old_script
        if self._old_state_env is None:
            os.environ.pop("BROADCAST_YIELD_STATE_FILE", None)
        else:
            os.environ["BROADCAST_YIELD_STATE_FILE"] = self._old_state_env

    def test_default_off_never_touches_driver(self):
        self._reconcile({"pending": {"corner": "weather"}}, {})
        self.assertFalse(os.path.exists(self.state_file))

    def test_allowlisted_corner_activates_and_end_deactivates(self):
        env = self._enabled_env({"weather": "hidden"})
        self._reconcile({"pending": {"corner": "weather"}}, env)
        self.assertTrue(yield_driver.yield_active(state_file=self.state_file))
        # コーナー終了（pending 解消）で deactivate
        self._reconcile({"pending": None}, env)
        self.assertFalse(yield_driver.yield_active(state_file=self.state_file))

    def test_unlisted_corner_deactivates_even_if_state_exists(self):
        env = self._enabled_env({"weather": "hidden"})
        # 先に yield 状態がある状況で allowlist 外コーナーが占めると解除される
        yield_driver.activate_yield("weather", script=self.script)
        os.environ["BROADCAST_YIELD_STATE_FILE"] = self.state_file
        self.assertTrue(yield_driver.yield_active(state_file=self.state_file))
        self._reconcile({"pending": {"corner": "jiji-news"}}, env)
        self.assertFalse(yield_driver.yield_active(state_file=self.state_file))

    def test_soren91_reservation_never_activates(self):
        env = self._enabled_env({"soren91": "hidden", "weather": "hidden"})
        self._reconcile({"pending": {"corner": "soren91"}}, env)
        self.assertFalse(os.path.exists(self.state_file))

    def test_manual_pending_also_drives(self):
        env = self._enabled_env({"weather": "hidden"})
        self._reconcile({"manual_pending": {"corner": "weather"}}, env)
        self.assertTrue(yield_driver.yield_active(state_file=self.state_file))

    def test_driver_failure_does_not_raise(self):
        yield_driver.DEFAULT_CONTROL_SCRIPT = "/nonexistent.sh"
        env = self._enabled_env({"weather": "hidden"})
        # 例外なく黙って返ること（tick を止めない）
        self._reconcile({"pending": {"corner": "weather"}}, env)
