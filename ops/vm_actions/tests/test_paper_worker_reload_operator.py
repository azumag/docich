import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
AUTH = ROOT / "ops/vm_actions/authorize_paper_corner.py"
WF = ROOT / ".github/workflows/paper-corner-operator.yml"
GENERIC_AUTH = ROOT / "ops/vm_actions/authorize.py"
sys.path.insert(0, str(ROOT / "src"))

from docich import paper_corner_operator as operator  # noqa: E402
from docich.paper_corner import PaperCornerError  # noqa: E402


class ReloadAuthorizeTests(unittest.TestCase):
    def _run(self, body, state="open"):
        env = {
            "GITHUB_REPOSITORY": "azumag/docich",
            "GITHUB_REPOSITORY_ID": "1327276249",
            "GITHUB_REPOSITORY_OWNER": "azumag",
            "GITHUB_REPOSITORY_OWNER_ID": "9018513",
            "GITHUB_ACTOR": "azumag",
            "GITHUB_ACTOR_ID": "9018513",
            "GITHUB_TRIGGERING_ACTOR": "azumag",
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_REF_PROTECTED": "true",
            "GITHUB_DEFAULT_BRANCH": "main",
            "GITHUB_WORKFLOW_REF": "azumag/docich/.github/workflows/paper-corner-operator.yml@refs/heads/main",
            "GITHUB_EVENT_NAME": "issues",
            "GITHUB_EVENT_ACTION": "edited",
            "GITHUB_SHA": "a" * 40,
            "GITHUB_ISSUE_NUMBER": "293",
            "GITHUB_ISSUE_STATE": state,
            "GITHUB_ISSUE_AUTHOR": "azumag",
            "GITHUB_ISSUE_AUTHOR_ID": "9018513",
            "GITHUB_ISSUE_BODY": body,
            "INPUT_OPERATION": "",
            "INPUT_CONFIRM": "",
        }
        return subprocess.run(["python3", str(AUTH)], env=env, text=True, capture_output=True)

    def test_issue_bridge_accepts_only_fixed_reload_worker(self):
        body = json.dumps({
            "operation": "reload-worker",
            "confirm": "production",
            "nonce": "reload-1",
        })
        result = self._run(body)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["operation"], "reload-worker")
        self.assertEqual(payload["target"], "production")

        for operation in ("exec", "shell", "restart-all"):
            bad = json.dumps({
                "operation": operation,
                "confirm": "production",
                "nonce": "bad",
            })
            self.assertNotEqual(self._run(bad).returncode, 0)

    def test_reload_still_requires_exact_schema_and_confirmation(self):
        no_confirm = json.dumps({
            "operation": "reload-worker",
            "confirm": "",
            "nonce": "x",
        })
        extra = json.dumps({
            "operation": "reload-worker",
            "confirm": "production",
            "nonce": "x",
            "command": "id",
        })
        self.assertNotEqual(self._run(no_confirm).returncode, 0)
        self.assertNotEqual(self._run(extra).returncode, 0)

    def test_closed_command_issue_is_rejected(self):
        body = json.dumps({
            "operation": "reload-worker",
            "confirm": "production",
            "nonce": "closed",
        })
        result = self._run(body, state="closed")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not open", result.stderr)


class ReloadOperatorTests(unittest.TestCase):
    def _global(self, enabled=True):
        return SimpleNamespace(
            repo_root=Path("/home/ubuntu/docich"),
            config_path=Path("/home/ubuntu/docich/config/docich.soren-live.toml"),
            trading=SimpleNamespace(paper_worker_enabled=enabled),
            state_dir=Path(tempfile.mkdtemp(prefix="paper-reload-lock-test-")),
        )

    def test_reload_touches_only_trading_window_and_verifies_new_pane(self):
        tmux = mock.Mock()
        tmux.session = "docich"
        tmux.window_refs_checked.side_effect = [
            [SimpleNamespace(window_id="@1", name="trading")],
            [],
            [SimpleNamespace(window_id="@2", name="trading")],
        ]
        tmux.pane_states_for_window_checked.return_value = [SimpleNamespace(dead=False, pid=123)]
        tmux.new_window_checked.return_value = "@2"
        with mock.patch.object(operator, "load_global", return_value=self._global()), \
                mock.patch.object(operator, "_wait_for_worker_processes"):
            result = operator.reload_worker(Path("config.toml"), tmux=tmux, sleep=lambda _: None)

        self.assertEqual(result, {"status": "reloaded", "worker": "trading"})
        tmux.ensure_session.assert_called_once_with()
        tmux.kill_window_id.assert_called_once_with("@1")
        tmux.new_window_checked.assert_called_once_with(
            "trading",
            [
                "/home/ubuntu/docich/bin/docich",
                "--config",
                "/home/ubuntu/docich/config/docich.soren-live.toml",
                "run",
                "trading",
            ],
        )
        self.assertEqual(
            tmux.pane_states_for_window_checked.call_args_list,
            [mock.call("@1"), mock.call("@2")],
        )

    def test_reload_can_start_missing_worker_but_refuses_disabled_worker(self):
        tmux = mock.Mock()
        tmux.session = "docich"
        tmux.window_refs_checked.side_effect = [
            [],
            [SimpleNamespace(window_id="@2", name="trading")],
        ]
        tmux.pane_states_for_window_checked.return_value = [SimpleNamespace(dead=False, pid=123)]
        tmux.new_window_checked.return_value = "@2"
        with mock.patch.object(operator, "load_global", return_value=self._global()):
            result = operator.reload_worker(Path("config.toml"), tmux=tmux, sleep=lambda _: None)
        self.assertEqual(result["status"], "started")
        tmux.kill_window_id.assert_not_called()

        disabled = mock.Mock()
        with mock.patch.object(operator, "load_global", return_value=self._global(False)):
            with self.assertRaises(PaperCornerError):
                operator.reload_worker(Path("config.toml"), tmux=disabled, sleep=lambda _: None)
        disabled.ensure_session.assert_not_called()

    def test_reload_fails_closed_when_new_worker_is_dead(self):
        tmux = mock.Mock()
        tmux.session = "docich"
        tmux.window_refs_checked.side_effect = [
            [SimpleNamespace(window_id="@1", name="trading")],
            [],
            [SimpleNamespace(window_id="@2", name="trading")],
        ]
        tmux.pane_states_for_window_checked.return_value = [SimpleNamespace(dead=True, pid=123)]
        tmux.new_window_checked.return_value = "@2"
        with mock.patch.object(operator, "load_global", return_value=self._global()):
            with self.assertRaises(PaperCornerError):
                operator.reload_worker(Path("config.toml"), tmux=tmux, sleep=lambda _: None)

    def test_reload_uses_shared_window_lock_before_touching_tmux(self):
        tmux = mock.Mock()
        fake_g = self._global()
        expected = {"status": "reloaded", "worker": "trading"}
        with mock.patch.object(operator, "load_global", return_value=fake_g), \
                mock.patch.object(operator, "trading_window_lock") as lock, \
                mock.patch.object(operator, "_reload_worker_unlocked", return_value=expected) as inner:
            lock.return_value.__enter__.return_value = None
            result = operator.reload_worker(Path("config.toml"), tmux=tmux, sleep=lambda _: None)

        self.assertEqual(result, expected)
        lock.assert_called_once_with(fake_g)
        inner.assert_called_once_with(fake_g, tmux=tmux, sleep=mock.ANY)
        tmux.ensure_session.assert_not_called()


    def test_reload_lock_failure_uses_fixed_existing_state_category(self):
        tmux = mock.Mock()
        with mock.patch.object(operator, "load_global", return_value=self._global()), \
                mock.patch.object(operator, "trading_window_lock", side_effect=OSError("lock denied")):
            with self.assertRaises(operator.ReloadWorkerError) as caught:
                operator.reload_worker(Path("config.toml"), tmux=tmux, sleep=lambda _: None)

        self.assertEqual(
            caught.exception.reload_exit_code,
            operator.RELOAD_EXIT_CODES["existing_state_unverifiable"],
        )
        tmux.ensure_session.assert_not_called()


    def test_reload_failure_category_is_the_only_public_exit_signal(self):
        error = operator.ReloadWorkerError("previous_worker_still_running", "previous worker still running")
        with mock.patch.object(operator, "reload_worker", side_effect=error):
            rc = operator.main(["--config", "config.toml", "--reload-worker"])
        self.assertEqual(rc, operator.RELOAD_EXIT_CODES["previous_worker_still_running"])
        self.assertEqual(set(operator.RELOAD_EXIT_CODES), {
            "disabled",
            "existing_state_unverifiable",
            "stop_state_unverifiable",
            "previous_worker_still_running",
            "window_create_failed",
            "start_missing",
            "new_state_unverifiable",
            "startup_exited",
        })
        self.assertTrue(all(60 <= code <= 67 for code in operator.RELOAD_EXIT_CODES.values()))

        with mock.patch.object(operator, "reload_worker", side_effect=PaperCornerError("other")):
            self.assertEqual(operator.main(["--config", "config.toml", "--reload-worker"]), 2)


class ReloadWorkflowPolicyTests(unittest.TestCase):
    def test_workflow_uses_fixed_reload_command_only(self):
        text = WF.read_text(encoding="utf-8")
        self.assertIn("options: [start, reload-worker]", text)
        self.assertIn("steps.auth.outputs.operation == 'reload-worker'", text)
        self.assertIn("--reload-worker", text)
        self.assertIn("github.actor_id == 9018513", text)
        self.assertIn("github.ref_protected == true", text)
        self.assertIn("github.event.issue.state == 'open'", text)
        self.assertIn("GITHUB_ISSUE_STATE: ${{ github.event.issue.state }}", text)
        self.assertIn("Require production at the deployed reviewed baseline", text)
        self.assertIn("control/ops/vm_actions/check_operator_parity.py", text)
        self.assertNotIn("inputs.command", text)
        self.assertNotIn("event.comment.body", text)

    def test_public_repo_generic_exec_remains_disabled(self):
        text = GENERIC_AUTH.read_text(encoding="utf-8")
        self.assertIn("repo_private == 'false' and op == 'exec'", text)
        self.assertIn("arbitrary VM exec is disabled when the repository is public", text)


if __name__ == "__main__":
    unittest.main()
