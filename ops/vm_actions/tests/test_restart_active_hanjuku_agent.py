import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

MODULE_PATH = Path(__file__).resolve().parents[1] / "restart_active_hanjuku_agent.py"
SPEC = importlib.util.spec_from_file_location("restart_active_hanjuku_agent", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


def _alive(adapter, deadline, cancel):
    return adapter.agent_alive(deadline, cancel)


class FakeAdapter:
    def __init__(self, alive):
        self.alive = list(alive)
        self.calls = []
        self.agent_enabled = True

    def agent_alive(self, deadline, cancel):
        self.calls.append(("alive", deadline, cancel))
        if len(self.alive) > 1:
            return self.alive.pop(0)
        return self.alive[0]

    def stop_agent(self, deadline, cancel):
        self.calls.append(("stop", deadline, cancel))

    def start_agent(self, deadline, cancel):
        self.calls.append(("start", deadline, cancel))


class Clock:
    def __init__(self):
        self.value = 100.0

    def now(self):
        return self.value

    def sleep(self, seconds):
        self.value += seconds


class RestartActiveHanjukuAgentTests(unittest.TestCase):
    def test_restart_recycles_owned_agent_and_waits_for_fresh_liveness(self):
        clock = Clock()
        adapter = FakeAdapter([True, False, False, True])
        result = MODULE.restart_adapter(
            adapter,
            now=clock.now,
            sleep=clock.sleep,
            verify_seconds=2.0,
            verify_interval=0.25,
            alive=_alive,
        )
        self.assertEqual(
            result,
            {"status": "completed", "previous_alive": True, "agent_alive": True},
        )
        kinds = [call[0] for call in adapter.calls]
        self.assertEqual(kinds[:3], ["alive", "stop", "start"])
        self.assertEqual(kinds.count("stop"), 1)
        self.assertEqual(kinds.count("start"), 1)

    def test_restart_also_recreates_an_already_dead_agent_window(self):
        clock = Clock()
        adapter = FakeAdapter([False, True])
        result = MODULE.restart_adapter(
            adapter,
            now=clock.now,
            sleep=clock.sleep,
            verify_seconds=1.0,
            verify_interval=0.25,
            alive=_alive,
        )
        self.assertEqual(result["status"], "completed")
        self.assertFalse(result["previous_alive"])
        self.assertEqual([call[0] for call in adapter.calls[:3]], ["alive", "stop", "start"])

    def test_restart_fails_closed_when_new_agent_never_becomes_live(self):
        clock = Clock()
        adapter = FakeAdapter([True, False])
        with self.assertRaisesRegex(MODULE.RestartRefused, "agent_not_live_after_restart"):
            MODULE.restart_adapter(
                adapter,
                now=clock.now,
                sleep=clock.sleep,
                verify_seconds=1.0,
                verify_interval=0.25,
                alive=_alive,
            )
        self.assertEqual([call[0] for call in adapter.calls].count("start"), 1)


if __name__ == "__main__":
    unittest.main()


class _Tmux:
    def __init__(self, exists):
        self.exists = exists

    def window_target_exists(self, target):
        return self.exists


class _DetailAdapter(FakeAdapter):
    def __init__(self, alive, *, target, exists):
        super().__init__(alive)
        self.tmux = _Tmux(exists)
        self._target = target

    def _agent_window_target(self):
        return self._target


class RestartFailureDetailTests(unittest.TestCase):
    def test_the_failure_names_a_window_that_never_appeared(self):
        clock = Clock()
        adapter = _DetailAdapter([True, False], target="agent-1", exists=False)
        with self.assertRaises(MODULE.RestartRefused) as raised:
            MODULE.restart_adapter(adapter, now=clock.now, sleep=clock.sleep,
                                   verify_seconds=0.5, verify_interval=0.25,
                                   alive=lambda a, d, c: False)
        self.assertEqual(str(raised.exception),
                         "agent_not_live_after_restart:window_missing")

    def test_the_failure_names_a_window_that_exists_but_is_not_live(self):
        clock = Clock()
        adapter = _DetailAdapter([True, False], target="agent-1", exists=True)
        with self.assertRaises(MODULE.RestartRefused) as raised:
            MODULE.restart_adapter(adapter, now=clock.now, sleep=clock.sleep,
                                   verify_seconds=0.5, verify_interval=0.25,
                                   alive=lambda a, d, c: False)
        self.assertEqual(str(raised.exception),
                         "agent_not_live_after_restart:window_exists")

    def test_the_verify_window_covers_a_loaded_host(self):
        # 2026-11-30: the restarted agent came back after the old 30s window.
        self.assertGreaterEqual(MODULE.VERIFY_SECONDS, 60.0)


def _fake_docich(canonical, adapter):
    """Install minimal docich.* modules so _active_adapter's local imports resolve."""
    docich = types.ModuleType("docich")
    docich.__path__ = []
    adapters = types.ModuleType("docich.adapters")
    adapters.make_coordinator_adapter = lambda g, spec: adapter
    config_mod = types.ModuleType("docich.config")
    config_mod.load_global = lambda root, cfg: types.SimpleNamespace(state_dir=Path("/state"))
    game_switch = types.ModuleType("docich.game_switch")

    class _Store:
        def __init__(self, state_dir):
            self.canonical = types.SimpleNamespace(
                load=lambda: (canonical, False))

    class _Spec:
        @staticmethod
        def from_runtime(state_dir, active):
            return ("spec", active)

    game_switch.GameSwitchStore = _Store
    game_switch.RuntimeSpec = _Spec
    family = types.ModuleType("docich.hanjuku_family")
    family.is_hanjuku = lambda game: game in {"hanjuku-hero", "hanjuku-speedrun"}
    modules = {
        "docich": docich,
        "docich.adapters": adapters,
        "docich.config": config_mod,
        "docich.game_switch": game_switch,
        "docich.hanjuku_family": family,
    }
    return mock.patch.dict(sys.modules, modules)


class ActiveAdapterSelectionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._cwd = os.getcwd()
        os.chdir(self.root)

    def tearDown(self):
        os.chdir(self._cwd)
        self._tmp.cleanup()

    def _canonical(self, phase="ready", game="hanjuku-hero"):
        return {"phase": phase, "active": {"game": game}}

    def test_hanjuku_games_resolve_the_active_adapter(self):
        for game in ("hanjuku-hero", "hanjuku-speedrun"):
            with self.subTest(game=game):
                adapter = FakeAdapter([True])
                with _fake_docich(self._canonical(game=game), adapter):
                    got, reason = MODULE._active_adapter(root=self.root, config=self.root / "c.toml")
                self.assertIs(got, adapter)
                self.assertIsNone(reason)

    def test_non_ready_phase_and_non_hanjuku_game_are_noop(self):
        for canonical in (
            self._canonical(phase="switching"),
            self._canonical(game="soren91"),
            {"phase": "ready", "active": None},
        ):
            with self.subTest(canonical=canonical):
                adapter = FakeAdapter([True])
                with _fake_docich(canonical, adapter):
                    got, reason = MODULE._active_adapter(root=self.root, config=self.root / "c.toml")
                self.assertIsNone(got)
                self.assertIsInstance(reason, str)
                self.assertEqual(adapter.calls, [])

    def test_agent_disabled_is_noop(self):
        adapter = FakeAdapter([True])
        adapter.agent_enabled = False
        with _fake_docich(self._canonical(), adapter):
            got, reason = MODULE._active_adapter(root=self.root, config=self.root / "c.toml")
        self.assertIsNone(got)
        self.assertEqual(reason, "hanjuku_agent_disabled")

    def test_wrong_cwd_is_refused(self):
        os.chdir(self._cwd)
        with self.assertRaisesRegex(MODULE.RestartRefused, "fixed_production_root_required"):
            MODULE._active_adapter(root=self.root, config=self.root / "c.toml")


class HanjukuAgentRestartWiringTests(unittest.TestCase):
    def test_operation_is_exposed_in_dispatch_and_authorize(self):
        workflow = (Path(__file__).resolve().parents[3]
                    / ".github" / "workflows" / "vm-operations.yml").read_text(encoding="utf-8")
        authorize = (Path(__file__).resolve().parents[1] / "authorize.py").read_text(encoding="utf-8")
        self.assertIn("recover_soren_round, repair_soren_duplicate_game_record, configure_soren_improve_model_chain, configure_soren_wildcard_parallel, recover_bgm_mute, recover_hanjuku_projection, release_soren_loop_pause, recover_soren_yield, browser_profile_reclaim, restart_hanjuku_agent, restart_soren_bridge, probe_image_model, configure_comment_screen, disable_comment_screen]", workflow)
        self.assertIn("'restart_hanjuku_agent'", authorize)
        self.assertIn("steps.auth.outputs.operation == 'restart_hanjuku_agent'", workflow)

    def test_epoch_and_trigger_paths_are_wired(self):
        epoch = Path(__file__).resolve().parents[1] / "hanjuku_agent_restart_epoch"
        self.assertTrue(epoch.is_file())
        self.assertEqual(epoch.read_text(encoding="utf-8").strip(), "1")
        workflow = (Path(__file__).resolve().parents[3]
                    / ".github" / "workflows" / "vm-operations.yml").read_text(encoding="utf-8")
        for fragment in (
            "ops/vm_actions/hanjuku_agent_restart_epoch",
            "src/docich/agent",
            "src/docich/adapters/retroarch.py",
            "cat control/ops/vm_actions/restart_active_hanjuku_agent.sh",
            '"exec docich production $SHA"',
        ):
            self.assertIn(fragment, workflow)

    def test_wrapper_is_fixed_and_fail_closed(self):
        wrapper = Path(__file__).resolve().parents[1] / "restart_active_hanjuku_agent.sh"
        text = wrapper.read_text(encoding="utf-8")
        self.assertIn("set -euo pipefail", text)
        self.assertIn('[[ "$PWD" == "/home/ubuntu/docich" ]]', text)
        self.assertIn("exec python3 ops/vm_actions/restart_active_hanjuku_agent.py", text)
