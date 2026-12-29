import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[3]
AUTH=ROOT/'ops/vm_actions/authorize.py'
GATEWAY=ROOT/'ops/vm_actions/gateway.py'
WF=ROOT/'.github/workflows/vm-operations.yml'

class AuthorizeTests(unittest.TestCase):
    def run_auth(self, **overrides):
        env={
            'GITHUB_REPOSITORY':'azumag/docich',
            'GITHUB_REPOSITORY_ID':'1327276249',
            'GITHUB_REPOSITORY_OWNER':'azumag',
            'GITHUB_REPOSITORY_OWNER_ID':'9018513',
            'GITHUB_REPOSITORY_PRIVATE':'true',
            'GITHUB_ACTOR':'azumag',
            'GITHUB_ACTOR_ID':'9018513',
            'GITHUB_TRIGGERING_ACTOR':'azumag',
            'GITHUB_REF':'refs/heads/main',
            'GITHUB_WORKFLOW_REF':'azumag/docich/.github/workflows/vm-operations.yml@refs/heads/main',
            'GITHUB_EVENT_NAME':'workflow_dispatch',
            'GITHUB_SHA':'a'*40,
            'INPUT_OPERATION':'deploy',
            'INPUT_TARGET':'preview',
            'INPUT_REF':'feature/test',
            'INPUT_CONFIRM':'',
        }
        env.update(overrides)
        return subprocess.run(['python3', str(AUTH)], text=True, capture_output=True, env=env)

    def test_owner_manual_preview_allowed(self):
        p=self.run_auth(); self.assertEqual(p.returncode,0,p.stderr)
        data=json.loads(p.stdout); self.assertEqual(data['ref'],'feature/test')

    def test_soviet_now_context_is_denied(self):
        p=self.run_auth(
            GITHUB_REPOSITORY='azumag/soviet_now',
            GITHUB_REPOSITORY_ID='1155505884',
            GITHUB_WORKFLOW_REF='azumag/soviet_now/.github/workflows/vm-operations.yml@refs/heads/main',
        )
        self.assertNotEqual(p.returncode,0)

    def test_non_owner_actor_denied(self):
        p=self.run_auth(GITHUB_ACTOR='collab',GITHUB_ACTOR_ID='42')
        self.assertNotEqual(p.returncode,0)

    def test_non_owner_rerun_denied(self):
        p=self.run_auth(GITHUB_TRIGGERING_ACTOR='collab')
        self.assertNotEqual(p.returncode,0)

    def test_workflow_must_be_main_copy(self):
        p=self.run_auth(GITHUB_WORKFLOW_REF='azumag/docich/.github/workflows/vm-operations.yml@refs/heads/feature')
        self.assertNotEqual(p.returncode,0)

    def test_production_exec_needs_confirmation(self):
        p=self.run_auth(INPUT_OPERATION='exec',INPUT_TARGET='production',INPUT_REF='main',INPUT_CONFIRM='')
        self.assertNotEqual(p.returncode,0)
        p=self.run_auth(INPUT_OPERATION='exec',INPUT_TARGET='production',INPUT_REF='main',INPUT_CONFIRM='production')
        self.assertEqual(p.returncode,0,p.stderr)

    def test_repository_visibility_context_is_required(self):
        p=self.run_auth(GITHUB_REPOSITORY_PRIVATE='')
        self.assertNotEqual(p.returncode,0)
        self.assertIn('invalid repository visibility context',p.stderr)

    def test_public_repository_disables_arbitrary_exec(self):
        p=self.run_auth(
            GITHUB_REPOSITORY_PRIVATE='false',
            INPUT_OPERATION='exec',
            INPUT_TARGET='preview',
            INPUT_REF='main',
        )
        self.assertNotEqual(p.returncode,0)
        self.assertIn('disabled when the repository is public',p.stderr)

    def test_public_repository_keeps_read_only_status_available(self):
        p=self.run_auth(
            GITHUB_REPOSITORY_PRIVATE='false',
            INPUT_OPERATION='status',
            INPUT_TARGET='production',
            INPUT_REF='main',
        )
        self.assertEqual(p.returncode,0,p.stderr)

    def test_configure_jev_requires_production_main_and_confirmation(self):
        p=self.run_auth(
            GITHUB_REPOSITORY_PRIVATE='false',
            INPUT_OPERATION='configure_jev',
            INPUT_TARGET='preview',
            INPUT_REF='main',
            INPUT_CONFIRM='production',
        )
        self.assertNotEqual(p.returncode,0)
        self.assertIn('production-only',p.stderr)
        p=self.run_auth(
            GITHUB_REPOSITORY_PRIVATE='false',
            INPUT_OPERATION='configure_jev',
            INPUT_TARGET='production',
            INPUT_REF='feature/test',
            INPUT_CONFIRM='production',
        )
        self.assertNotEqual(p.returncode,0)
        self.assertIn('must run from main',p.stderr)
        p=self.run_auth(
            GITHUB_REPOSITORY_PRIVATE='false',
            INPUT_OPERATION='configure_jev',
            INPUT_TARGET='production',
            INPUT_REF='main',
            INPUT_CONFIRM='',
        )
        self.assertNotEqual(p.returncode,0)
        self.assertIn('confirmation required',p.stderr)
        p=self.run_auth(
            GITHUB_REPOSITORY_PRIVATE='false',
            INPUT_OPERATION='configure_jev',
            INPUT_TARGET='production',
            INPUT_REF='main',
            INPUT_CONFIRM='production',
        )
        self.assertEqual(p.returncode,0,p.stderr)
        p=self.run_auth(
            GITHUB_REPOSITORY_PRIVATE='false',
            INPUT_OPERATION='disable_jev',
            INPUT_TARGET='production',
            INPUT_REF='main',
            INPUT_CONFIRM='production',
        )
        self.assertEqual(p.returncode,0,p.stderr)

    def test_configure_jev_route_requires_production_main_and_confirmation(self):
        for op in ('configure_jev_route_direct', 'configure_jev_route_vercel', 'configure_jev_route_clef',
                   'configure_jev_route_clef_reuse', 'disable_jev_route'):
            p=self.run_auth(
                GITHUB_REPOSITORY_PRIVATE='false',
                INPUT_OPERATION=op,
                INPUT_TARGET='preview',
                INPUT_REF='main',
                INPUT_CONFIRM='production',
            )
            self.assertNotEqual(p.returncode,0)
            self.assertIn('production-only',p.stderr)
            p=self.run_auth(
                GITHUB_REPOSITORY_PRIVATE='false',
                INPUT_OPERATION=op,
                INPUT_TARGET='production',
                INPUT_REF='feature/test',
                INPUT_CONFIRM='production',
            )
            self.assertNotEqual(p.returncode,0)
            self.assertIn('must run from main',p.stderr)
            p=self.run_auth(
                GITHUB_REPOSITORY_PRIVATE='false',
                INPUT_OPERATION=op,
                INPUT_TARGET='production',
                INPUT_REF='main',
                INPUT_CONFIRM='',
            )
            self.assertNotEqual(p.returncode,0)
            self.assertIn('confirmation required',p.stderr)
            p=self.run_auth(
                GITHUB_REPOSITORY_PRIVATE='false',
                INPUT_OPERATION=op,
                INPUT_TARGET='production',
                INPUT_REF='main',
                INPUT_CONFIRM='production',
            )
            self.assertEqual(p.returncode,0,p.stderr)

    def test_all_vm_ssh_calls_enable_encrypted_keepalives(self):
        workflow = WF.read_text(encoding="utf-8")
        ssh_configs = workflow.count("ssh_args=(-F /dev/null")
        self.assertGreater(ssh_configs, 0)
        self.assertEqual(workflow.count("ServerAliveInterval=30"), ssh_configs)
        self.assertEqual(workflow.count("ServerAliveCountMax=3"), ssh_configs)

    def test_market_paper_requires_production_and_main(self):
        p=self.run_auth(INPUT_OPERATION='market_paper',INPUT_TARGET='preview',INPUT_REF='main',INPUT_CONFIRM='production')
        self.assertNotEqual(p.returncode,0)
        self.assertIn('production-only',p.stderr)
        p=self.run_auth(INPUT_OPERATION='market_paper',INPUT_TARGET='production',INPUT_REF='feature',INPUT_CONFIRM='production')
        self.assertNotEqual(p.returncode,0)
        self.assertIn('must run from main',p.stderr)

    def test_market_paper_needs_confirmation(self):
        p=self.run_auth(INPUT_OPERATION='market_paper',INPUT_TARGET='production',INPUT_REF='main',INPUT_CONFIRM='')
        self.assertNotEqual(p.returncode,0)
        p=self.run_auth(INPUT_OPERATION='market_paper',INPUT_TARGET='production',INPUT_REF='main',INPUT_CONFIRM='production')
        self.assertEqual(p.returncode,0,p.stderr)

    def test_market_paper_not_blocked_by_public_repo_exec_disable(self):
        p=self.run_auth(
            GITHUB_REPOSITORY_PRIVATE='false',
            INPUT_OPERATION='market_paper',INPUT_TARGET='production',INPUT_REF='main',INPUT_CONFIRM='production',
        )
        self.assertEqual(p.returncode,0,p.stderr)

    def test_paper_ai_canary_requires_production_main_and_confirmation(self):
        for target, ref, confirm in (
            ("preview", "main", "production"),
            ("production", "feature", "production"),
            ("production", "main", ""),
        ):
            p = self.run_auth(
                INPUT_OPERATION="paper_ai_canary",
                INPUT_TARGET=target,
                INPUT_REF=ref,
                INPUT_CONFIRM=confirm,
            )
            self.assertNotEqual(p.returncode, 0)
        p = self.run_auth(
            GITHUB_REPOSITORY_PRIVATE="false",
            INPUT_OPERATION="paper_ai_canary",
            INPUT_TARGET="production",
            INPUT_REF="main",
            INPUT_CONFIRM="production",
        )
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_paper_ai_canary_workflow_uses_only_fixed_reviewed_helper(self):
        workflow = WF.read_text(encoding="utf-8")
        marker = "Run one-shot PAPER Web Search and direct-AI canary"
        self.assertIn(marker, workflow)
        block = workflow.split(marker, 1)[1].split("- name:", 1)[0]
        self.assertIn("steps.auth.outputs.operation == 'paper_ai_canary'", block)
        self.assertIn("cat control/ops/vm_actions/run_paper_ai_canary.sh", block)
        self.assertIn("EXPECTED_SHA=%s", block)
        self.assertIn('"exec docich production $SHA"', block)
        self.assertNotIn("VM_COMMAND", block)
        self.assertNotIn("inputs.command", block)
        self.assertIn(">/dev/null", block)

    def test_paper_ai_canary_runner_is_fixed_nonpublishing_cli(self):
        runner = (ROOT / "ops/vm_actions/run_paper_ai_canary.sh").read_text(encoding="utf-8")
        self.assertIn('root="/home/ubuntu/docich"', runner)
        self.assertIn('soren_root="/home/ubuntu/soren"', runner)
        self.assertIn('readonly expected_sha="${EXPECTED_SHA:-}"', runner)
        self.assertIn('[[ "$head" == "$expected_sha" ]]', runner)
        self.assertIn('status --porcelain --untracked-files=no --ignore-submodules=all', runner)
        self.assertIn('. "$env_file"', runner)
        self.assertIn('DOCICH_ALLOW_REAL_AI="1"', runner)
        self.assertIn('paper-ai-canary --execute', runner)
        self.assertIn('env -i', runner)
        for allowed in (
            'DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_ACCOUNT_ID',
            'DOCICH_REPLY_WEB_SEARCH_CLOUDFLARE_API_TOKEN',
            'DOCICH_CHAT_CLOUDFLARE_ACCOUNT_ID',
            'CLOUDFLARE_API_TOKEN',
            'CLOUDFLARE_API_TOKEN_FILE',
        ):
            self.assertIn(allowed, runner)
        for withheld in ('DISCORD_TOKEN', 'OPENCODE_API_KEY', 'OPENAI_API_KEY', 'AI_GATEWAY_API_KEY'):
            self.assertNotIn(withheld, runner)
        for forbidden in ("curl ", "wget ", "sudo ", "systemctl ", "tmux ", "kill ", "rm -", "VM_COMMAND"):
            self.assertNotIn(forbidden, runner)
        self.assertLess(len(runner.encode("utf-8")), 16384)

    def test_paper_ai_enable_disable_are_fixed_production_main_operations(self):
        for op in ("paper_ai_enable", "paper_ai_disable"):
            for target, ref, confirm in (
                ("preview", "main", "production"),
                ("production", "feature", "production"),
                ("production", "main", ""),
            ):
                p = self.run_auth(
                    INPUT_OPERATION=op,
                    INPUT_TARGET=target,
                    INPUT_REF=ref,
                    INPUT_CONFIRM=confirm,
                )
                self.assertNotEqual(p.returncode, 0)
            p = self.run_auth(
                GITHUB_REPOSITORY_PRIVATE="false",
                INPUT_OPERATION=op,
                INPUT_TARGET="production",
                INPUT_REF="main",
                INPUT_CONFIRM="production",
            )
            self.assertEqual(p.returncode, 0, p.stderr)

        workflow = WF.read_text(encoding="utf-8")
        enable = workflow.split(
            "Enable PAPER Web Search and direct AI after exact-SHA canary", 1
        )[1].split("- name:", 1)[0]
        disable = workflow.split(
            "Disable PAPER Web Search and direct AI for future ticks", 1
        )[1].split("- name:", 1)[0]
        self.assertIn("cat control/ops/vm_actions/enable_paper_ai.sh", enable)
        self.assertIn("cat control/ops/vm_actions/disable_paper_ai.sh", disable)
        for block in (enable, disable):
            self.assertIn("EXPECTED_SHA=%s", block)
            self.assertIn('"exec docich production $SHA"', block)
            self.assertNotIn("VM_COMMAND", block)
            self.assertNotIn("inputs.command", block)


    def test_restart_webui_requires_production_main_and_confirmation(self):
        p=self.run_auth(INPUT_OPERATION='restart_webui',INPUT_TARGET='preview',INPUT_REF='main',INPUT_CONFIRM='production')
        self.assertNotEqual(p.returncode,0)
        self.assertIn('production-only',p.stderr)
        p=self.run_auth(INPUT_OPERATION='restart_webui',INPUT_TARGET='production',INPUT_REF='feature',INPUT_CONFIRM='production')
        self.assertNotEqual(p.returncode,0)
        self.assertIn('must run from main',p.stderr)
        p=self.run_auth(INPUT_OPERATION='restart_webui',INPUT_TARGET='production',INPUT_REF='main',INPUT_CONFIRM='')
        self.assertNotEqual(p.returncode,0)
        self.assertIn('confirmation required',p.stderr)
        p=self.run_auth(INPUT_OPERATION='restart_webui',INPUT_TARGET='production',INPUT_REF='main',INPUT_CONFIRM='production')
        self.assertEqual(p.returncode,0,p.stderr)

    def test_restart_webui_not_blocked_by_public_repo_exec_disable(self):
        # 固定スクリプトだけを実行する operation なので、public repo で無効化
        # される arbitrary exec には該当しない (webui 反映の正規経路)。
        p=self.run_auth(
            GITHUB_REPOSITORY_PRIVATE='false',
            INPUT_OPERATION='restart_webui',INPUT_TARGET='production',INPUT_REF='main',INPUT_CONFIRM='production',
        )
        self.assertEqual(p.returncode,0,p.stderr)

    def test_workflow_restart_webui_uses_reviewed_fixed_script(self):
        workflow = WF.read_text(encoding="utf-8")
        self.assertIn("steps.auth.outputs.operation == 'restart_webui'", workflow)
        self.assertIn("cat control/ops/vm_actions/restart_webui.sh | ssh", workflow)
        # arbitrary exec の入力 ($VM_COMMAND) を webui 再起動へ流用しない
        step = workflow.split("Restart docich webui systemd unit", 1)[1].split("- name:", 1)[0]
        self.assertNotIn("VM_COMMAND", step)
        self.assertIn("github.event_name == 'push'", step)
        self.assertIn("steps.auth.outputs.operation == 'deploy'", step)
        self.assertIn("src/docich ops/runtime_context/webui_restart_epoch", step)
        self.assertIn('git -C candidate diff --quiet "$BEFORE_SHA" "$SHA"', step)

    def test_restart_chat_kick_workers_requires_production_main_and_confirmation(self):
        p=self.run_auth(INPUT_OPERATION='restart_chat_kick_workers',INPUT_TARGET='preview',INPUT_REF='main',INPUT_CONFIRM='production')
        self.assertNotEqual(p.returncode,0)
        self.assertIn('production-only',p.stderr)
        p=self.run_auth(INPUT_OPERATION='restart_chat_kick_workers',INPUT_TARGET='production',INPUT_REF='feature',INPUT_CONFIRM='production')
        self.assertNotEqual(p.returncode,0)
        self.assertIn('must run from main',p.stderr)
        p=self.run_auth(INPUT_OPERATION='restart_chat_kick_workers',INPUT_TARGET='production',INPUT_REF='main',INPUT_CONFIRM='')
        self.assertNotEqual(p.returncode,0)
        self.assertIn('confirmation required',p.stderr)
        p=self.run_auth(INPUT_OPERATION='restart_chat_kick_workers',INPUT_TARGET='production',INPUT_REF='main',INPUT_CONFIRM='production')
        self.assertEqual(p.returncode,0,p.stderr)

    def test_restart_chat_kick_workers_not_blocked_by_public_repo_exec_disable(self):
        # 固定スクリプトだけを実行する operation なので、public repo で無効化
        # される arbitrary exec には該当しない (targeted restart の正規経路)。
        p=self.run_auth(
            GITHUB_REPOSITORY_PRIVATE='false',
            INPUT_OPERATION='restart_chat_kick_workers',INPUT_TARGET='production',INPUT_REF='main',INPUT_CONFIRM='production',
        )
        self.assertEqual(p.returncode,0,p.stderr)

    def test_workflow_restart_chat_kick_workers_uses_reviewed_fixed_script(self):
        workflow = WF.read_text(encoding="utf-8")
        self.assertIn("steps.auth.outputs.operation == 'restart_chat_kick_workers'", workflow)
        self.assertIn("cat control/ops/vm_actions/restart_chat_kick_workers.sh | ssh", workflow)
        step = workflow.split("Restart chat and kick resident workers after owner confirmation", 1)[1].split("- name:", 1)[0]
        # 任意 command の入力を再起動へ流用しない (stdin は固定スクリプト本文だけ)。
        self.assertNotIn("VM_COMMAND", step)
        # deploy hook では決して発火しない dispatch-only の operation。
        self.assertNotIn("github.event_name == 'push'", step)
        self.assertIn("exec docich production $SHA", step)
        helper = (ROOT / "ops/vm_actions/restart_chat_kick_workers.sh").read_text(encoding="utf-8")
        # 対象は chat_worker / kick_worker の2つだけで、任意の worker 名を受けない。
        self.assertIn('targets=(chat_worker kick_worker)', helper)
        self.assertIn('root="/home/ubuntu/soren"', helper)
        self.assertIn('workers/${name}.sh', helper)
        for forbidden in ("systemctl", "sudo", "tmux", "pkill"):
            self.assertNotIn(forbidden, helper)

    def test_workflow_restart_poll_workers_covers_canonical_youtube_paths(self):
        workflow = WF.read_text(encoding="utf-8")
        step = workflow.split(
            "Restart resident poll workers after reviewed runtime epoch", 1
        )[1].split("- name:", 1)[0]
        self.assertIn("ops/vm_actions/restart_poll_workers_epoch", step)
        self.assertIn("youtube_chat.sh scripts/youtube/youtube_worker.sh", step)
        self.assertIn('[[ "$restart_required" -eq 1 ]] || exit 0', step)
        self.assertIn("cat control/ops/vm_actions/restart_poll_workers.sh |", step)
        self.assertIn("exec docich production $SHA", step)
        self.assertNotIn("VM_COMMAND", step)

    def test_workflow_restart_soviet_watchdog_uses_reviewed_fixed_script(self):
        workflow = WF.read_text(encoding="utf-8")
        self.assertIn("Restart resident soviet_watchdog after reviewed runtime epoch", workflow)
        self.assertIn("cat control/ops/vm_actions/restart_soviet_watchdog.sh |", workflow)
        step = workflow.split(
            "Restart resident soviet_watchdog after reviewed runtime epoch", 1
        )[1].split("- name:", 1)[0]
        # Same reviewed epoch as the poll workers: restart is an explicit,
        # reviewable push-deploy decision, not a dispatch-only or ad-hoc path.
        self.assertIn("ops/vm_actions/restart_poll_workers_epoch", step)
        self.assertIn("exec docich production $SHA", step)
        self.assertNotIn("VM_COMMAND", step)
        helper = (ROOT / "ops/vm_actions/restart_soviet_watchdog.sh").read_text(encoding="utf-8")
        # The watchdog owns its singleton through the lock owner file, not a pid
        # file, and the helper only ever signals that one reviewed process.
        self.assertIn('root="/home/ubuntu/soren"', helper)
        self.assertIn(".soviet_watchdog.lock/owner", helper)
        self.assertIn("soviet_watchdog.sh", helper)
        for forbidden in ("systemctl", "sudo", "tmux", "pkill"):
            self.assertNotIn(forbidden, helper)

    def test_recover_soren_game_is_fixed_production_operation(self):
        for target, ref, confirm in (("preview", "main", "production"),
                                     ("production", "feature", "production"),
                                     ("production", "main", "")):
            p = self.run_auth(INPUT_OPERATION="recover_soren_game", INPUT_TARGET=target,
                              INPUT_REF=ref, INPUT_CONFIRM=confirm)
            self.assertNotEqual(p.returncode, 0)
        p = self.run_auth(GITHUB_REPOSITORY_PRIVATE="false",
                          INPUT_OPERATION="recover_soren_game", INPUT_TARGET="production",
                          INPUT_REF="main", INPUT_CONFIRM="production")
        self.assertEqual(p.returncode, 0, p.stderr)
        workflow = WF.read_text(encoding="utf-8")
        step = workflow.split("Recover a stale non-founding Soren match", 1)[1].split("- name:", 1)[0]
        self.assertIn("cat control/ops/vm_actions/recover_soren_game.sh | ssh", step)
        self.assertNotIn("VM_COMMAND", step)

    def test_restart_soren_bridge_is_fixed_production_operation(self):
        for target, ref, confirm in (("preview", "main", "production"),
                                     ("production", "feature", "production"),
                                     ("production", "main", "")):
            p = self.run_auth(INPUT_OPERATION="restart_soren_bridge", INPUT_TARGET=target,
                              INPUT_REF=ref, INPUT_CONFIRM=confirm)
            self.assertNotEqual(p.returncode, 0)
        p = self.run_auth(GITHUB_REPOSITORY_PRIVATE="false",
                          INPUT_OPERATION="restart_soren_bridge", INPUT_TARGET="production",
                          INPUT_REF="main", INPUT_CONFIRM="production")
        self.assertEqual(p.returncode, 0, p.stderr)
        workflow = WF.read_text(encoding="utf-8")
        step = workflow.split("Restart main Soren game bridge after owner confirmation", 1)[1].split("- name:", 1)[0]
        self.assertIn("cat control/ops/vm_actions/restart_soren_bridge.sh | ssh", step)
        self.assertNotIn("VM_COMMAND", step)
        self.assertNotIn("github.event_name == 'push'", step)
        helper = (ROOT / "ops/vm_actions/restart_soren_bridge.sh").read_text(encoding="utf-8")
        self.assertIn('root="/home/ubuntu/soren"', helper)
        self.assertIn("soviet_local.mjs", helper)
        self.assertIn("soren_bridge", helper)
        for forbidden in ("systemctl", "sudo", "pkill"):
            self.assertNotIn(forbidden, helper)

    def test_recover_soren_yield_is_fixed_production_operation(self):
        for target, ref, confirm in (("preview", "main", "production"),
                                     ("production", "feature", "production"),
                                     ("production", "main", "")):
            p = self.run_auth(INPUT_OPERATION="recover_soren_yield", INPUT_TARGET=target,
                              INPUT_REF=ref, INPUT_CONFIRM=confirm)
            self.assertNotEqual(p.returncode, 0)
        p = self.run_auth(GITHUB_REPOSITORY_PRIVATE="false",
                          INPUT_OPERATION="recover_soren_yield", INPUT_TARGET="production",
                          INPUT_REF="main", INPUT_CONFIRM="production")
        self.assertEqual(p.returncode, 0, p.stderr)
        workflow = WF.read_text(encoding="utf-8")
        step = workflow.split("Unpark sorengame under an active yield corner", 1)[1].split("- name:", 1)[0]
        self.assertIn("cat control/ops/vm_actions/recover_soren_yield.sh | \\", step)
        self.assertNotIn("VM_COMMAND", step)
        helper = (ROOT / "ops/vm_actions/recover_soren_yield.sh").read_text(encoding="utf-8")
        self.assertIn("exec python3 ops/vm_actions/recover_soren_yield.py", helper)

    def test_recover_bgm_mute_is_fixed_production_operation(self):
        for target, ref, confirm in (("preview", "main", "production"),
                                     ("production", "feature", "production"),
                                     ("production", "main", "")):
            p = self.run_auth(INPUT_OPERATION="recover_bgm_mute", INPUT_TARGET=target,
                              INPUT_REF=ref, INPUT_CONFIRM=confirm)
            self.assertNotEqual(p.returncode, 0)
        for op in ("recover_bgm_mute --admin", "recover_bgm_mute;id"):
            p = self.run_auth(INPUT_OPERATION=op, INPUT_TARGET="production",
                              INPUT_REF="main", INPUT_CONFIRM="production")
            self.assertNotEqual(p.returncode, 0)
        p = self.run_auth(GITHUB_REPOSITORY_PRIVATE="false",
                          INPUT_OPERATION="recover_bgm_mute", INPUT_TARGET="production",
                          INPUT_REF="main", INPUT_CONFIRM="production")
        self.assertEqual(p.returncode, 0, p.stderr)
        workflow = WF.read_text(encoding="utf-8")
        step = workflow.split("Recover muted BGM sink-input with restore-memory refresh", 1)[1].split("- name:", 1)[0]
        self.assertIn("cat control/ops/vm_actions/recover_bgm_mute.sh | ssh", step)
        self.assertNotIn("VM_COMMAND", step)

    def test_loop_pause_release_is_fixed_confirmed_main_only(self):
        # docich #2061: the release must be owner-only, production-only,
        # main-only and confirmation-gated, and it must never accept an
        # argument or an arbitrary command.
        for overrides in (
            dict(INPUT_TARGET="preview"), dict(INPUT_REF="feature"), dict(INPUT_CONFIRM=""),
            dict(INPUT_CONFIRM="PRODUCTION"),
            dict(GITHUB_ACTOR="collab", GITHUB_ACTOR_ID="42"),
            dict(GITHUB_TRIGGERING_ACTOR="collab"),
        ):
            values = dict(INPUT_OPERATION="release_soren_loop_pause", INPUT_TARGET="production",
                          INPUT_REF="main", INPUT_CONFIRM="production")
            values.update(overrides)
            self.assertNotEqual(self.run_auth(**values).returncode, 0)
        for operation in ("release_soren_loop_pause --force", "release_soren_loop_pause;id",
                          "release_soren_loop_pause "):
            self.assertNotEqual(
                self.run_auth(INPUT_OPERATION=operation, INPUT_TARGET="production",
                              INPUT_REF="main", INPUT_CONFIRM="production").returncode,
                0,
            )
        p = self.run_auth(GITHUB_REPOSITORY_PRIVATE="false",
                          INPUT_OPERATION="release_soren_loop_pause", INPUT_TARGET="production",
                          INPUT_REF="main", INPUT_CONFIRM="production")
        self.assertEqual(p.returncode, 0, p.stderr)
        step = WF.read_text().split("Release the loop pause a consumed succeeded switch owns", 1)[1].split("- name:", 1)[0]
        self.assertIn("cat control/ops/vm_actions/release_soren_loop_pause.sh | \\", step)
        self.assertIn('"exec docich production $SHA"', step)
        self.assertNotIn("VM_COMMAND", step)
        # One fixed exit code per refusal reason, reported verbatim.
        for code, reason in (
            ("70", "canonical_unavailable"), ("71", "phase_not_releasable"),
            ("72", "game_still_active"), ("73", "no_soren_candidate"),
            ("74", "pause_not_owned"), ("75", "receipt_not_owner"),
            ("76", "unexpected_failure"), ("77", "handover_in_flight"),
        ):
            with self.subTest(code=code):
                self.assertIn(f'{code}) reason="{reason}"', step)
        self.assertIn('*) reason="transport_failure"', step)
        # The fixed entry itself is argument-free and pins the production root.
        script = (ROOT / "ops/vm_actions/release_soren_loop_pause.sh").read_text()
        self.assertIn('[[ $# -eq 0 ]] || exit 2', script)
        self.assertIn('[[ "$(pwd -P)" == /home/ubuntu/docich ]] || exit 3', script)
        self.assertIn("exec python3 ops/vm_actions/release_soren_loop_pause.py", script)
        self.assertNotIn("eval", script)
        self.assertNotIn("$1", script)
        entry = (ROOT / "ops/vm_actions/release_soren_loop_pause.py").read_text()
        self.assertIn('ROOT = Path("/home/ubuntu/docich")', entry)
        self.assertIn("len(sys.argv) != 1", entry)

    def test_push_is_fixed_to_production_deploy(self):
        p=self.run_auth(GITHUB_EVENT_NAME='push',INPUT_OPERATION='',INPUT_TARGET='',INPUT_REF='')
        self.assertEqual(p.returncode,0,p.stderr)
        data=json.loads(p.stdout); self.assertEqual((data['operation'],data['target'],data['ref']),('deploy','production','a'*40))

    def merge_bot_push(self, **overrides):
        values=dict(GITHUB_EVENT_NAME='push',INPUT_OPERATION='',INPUT_TARGET='',INPUT_REF='',
                    GITHUB_ACTOR='devin-ai-integration[bot]',GITHUB_ACTOR_ID='158243242',
                    GITHUB_TRIGGERING_ACTOR='devin-ai-integration[bot]')
        values.update(overrides)
        return self.run_auth(**values)

    def test_devin_merge_bot_push_is_fixed_to_production_deploy(self):
        # Owner decision 2026-12-05: PRs merged by the owner's Devin GitHub App
        # auto-deploy like owner pushes, so bot merges cannot silently strand
        # main undeployed the way #6247 did.
        p=self.merge_bot_push()
        self.assertEqual(p.returncode,0,p.stderr)
        data=json.loads(p.stdout); self.assertEqual((data['operation'],data['target'],data['ref']),('deploy','production','a'*40))

    def test_devin_merge_bot_workflow_dispatch_is_denied(self):
        # Only the fixed push deploy path widens: manual operations
        # (exec/restart/configure/...) stay owner-only.
        p=self.merge_bot_push(GITHUB_EVENT_NAME='workflow_dispatch',
                              INPUT_OPERATION='deploy',INPUT_TARGET='preview',INPUT_REF='feature/test')
        self.assertNotEqual(p.returncode,0)
        self.assertIn('authorization denied',p.stderr)

    def test_devin_merge_bot_requires_exact_actor_id(self):
        p=self.merge_bot_push(GITHUB_ACTOR_ID='42')
        self.assertNotEqual(p.returncode,0)

    def test_devin_merge_bot_requires_bot_triggering_actor(self):
        # A rerun requested by a different actor must not inherit the merge
        # bot's trust: actor and triggering actor must both be the app.
        p=self.merge_bot_push(GITHUB_TRIGGERING_ACTOR='azumag')
        self.assertNotEqual(p.returncode,0)

    def test_owned_round_recovery_requires_separate_fixed_owner_confirmation(self):
        for overrides in (
            dict(INPUT_TARGET="preview"), dict(INPUT_REF="feature"), dict(INPUT_CONFIRM=""),
            dict(GITHUB_ACTOR="collab", GITHUB_ACTOR_ID="42"),
        ):
            values = dict(INPUT_OPERATION="recover_soren_round", INPUT_TARGET="production",
                          INPUT_REF="main", INPUT_CONFIRM="production")
            values.update(overrides)
            self.assertNotEqual(self.run_auth(**values).returncode, 0)
        p = self.run_auth(GITHUB_REPOSITORY_PRIVATE="false", INPUT_OPERATION="recover_soren_round",
                          INPUT_TARGET="production", INPUT_REF="main", INPUT_CONFIRM="production")
        self.assertEqual(p.returncode, 0, p.stderr)
        step = WF.read_text().split("Recover only the held Soren round after explicit confirmation", 1)[1].split("- name:", 1)[0]
        self.assertIn("cat control/ops/vm_actions/recover_soren_round.sh | ssh", step)
        self.assertNotIn("VM_COMMAND", step)

    def test_soren_duplicate_repair_is_fixed_production_operation(self):
        for overrides in (
            dict(INPUT_TARGET="preview"), dict(INPUT_REF="feature"), dict(INPUT_CONFIRM=""),
            dict(GITHUB_ACTOR="collab", GITHUB_ACTOR_ID="42"),
        ):
            values = dict(INPUT_OPERATION="repair_soren_duplicate_game_record",
                          INPUT_TARGET="production", INPUT_REF="main",
                          INPUT_CONFIRM="production")
            values.update(overrides)
            self.assertNotEqual(self.run_auth(**values).returncode, 0)
        p = self.run_auth(GITHUB_REPOSITORY_PRIVATE="false",
                          INPUT_OPERATION="repair_soren_duplicate_game_record",
                          INPUT_TARGET="production", INPUT_REF="main",
                          INPUT_CONFIRM="production")
        self.assertEqual(p.returncode, 0, p.stderr)
        step = WF.read_text(encoding="utf-8").split(
            "Repair duplicated Soren game 63308 records", 1
        )[1].split("- name:", 1)[0]
        self.assertIn("control/ops/vm_actions/repair_soren_duplicate_game_record.sh", step)
        self.assertIn("REPAIR_APPLY", step)
        self.assertNotIn("VM_COMMAND", step)

    def test_configure_soren_improve_model_chain_is_fixed_production_operation(self):
        for overrides in (
            dict(INPUT_TARGET="preview"), dict(INPUT_REF="feature"), dict(INPUT_CONFIRM=""),
            dict(GITHUB_ACTOR="collab", GITHUB_ACTOR_ID="42"),
        ):
            values = dict(INPUT_OPERATION="configure_soren_improve_model_chain",
                          INPUT_TARGET="production", INPUT_REF="main",
                          INPUT_CONFIRM="production")
            values.update(overrides)
            self.assertNotEqual(self.run_auth(**values).returncode, 0)
        p = self.run_auth(GITHUB_REPOSITORY_PRIVATE="false",
                          INPUT_OPERATION="configure_soren_improve_model_chain",
                          INPUT_TARGET="production", INPUT_REF="main",
                          INPUT_CONFIRM="production")
        self.assertEqual(p.returncode, 0, p.stderr)
        step = WF.read_text(encoding="utf-8").split(
            "Configure Soren improvement model chain", 1
        )[1].split("- name:", 1)[0]
        self.assertIn("control/ops/vm_actions/configure_soren_improve_model_chain.sh", step)
        self.assertNotIn("VM_COMMAND", step)

    def test_configure_soren_wildcard_parallel_is_fixed_production_operation(self):
        for overrides in (
            dict(INPUT_TARGET="preview"), dict(INPUT_REF="feature"), dict(INPUT_CONFIRM=""),
            dict(GITHUB_ACTOR="collab", GITHUB_ACTOR_ID="42"),
        ):
            values = dict(INPUT_OPERATION="configure_soren_wildcard_parallel",
                          INPUT_TARGET="production", INPUT_REF="main",
                          INPUT_CONFIRM="production")
            values.update(overrides)
            self.assertNotEqual(self.run_auth(**values).returncode, 0)
        p = self.run_auth(GITHUB_REPOSITORY_PRIVATE="false",
                          INPUT_OPERATION="configure_soren_wildcard_parallel",
                          INPUT_TARGET="production", INPUT_REF="main",
                          INPUT_CONFIRM="production")
        self.assertEqual(p.returncode, 0, p.stderr)
        step = WF.read_text(encoding="utf-8").split(
            "Configure Soren WILDCARD 6-way parallel settings", 1
        )[1].split("- name:", 1)[0]
        self.assertIn("control/ops/vm_actions/configure_soren_wildcard_parallel.sh", step)
        self.assertNotIn("VM_COMMAND", step)


    def test_hanjuku_projection_adoption_is_confirmed_fixed_main_only(self):
        allowed=dict(INPUT_OPERATION="recover_hanjuku_projection",INPUT_TARGET="production",
                     INPUT_REF="main",INPUT_CONFIRM="production",GITHUB_REPOSITORY_PRIVATE="false")
        self.assertEqual(self.run_auth(**allowed).returncode,0)
        for overrides in [dict(INPUT_TARGET="preview"),dict(INPUT_REF="feature"),dict(INPUT_CONFIRM=""),
                          dict(GITHUB_TRIGGERING_ACTOR="collab"),dict(INPUT_OPERATION="recover_hanjuku_projection;id")]:
            self.assertNotEqual(self.run_auth(**dict(allowed,**overrides)).returncode,0)
        block=WF.read_text().split("- name: Recover only the verified active Hanjuku projection",1)[1].split("- name:",1)[0]
        self.assertIn("cat control/ops/vm_actions/recover_hanjuku_projection.sh | ssh",block)
        self.assertIn("cat control/ops/vm_actions/realign_hanjuku_presentation.sh | ssh",block)
        self.assertNotIn("VM_COMMAND",block)


class GatewayTests(unittest.TestCase):
    def test_gateway_accepts_docich_only_config_and_rejects_soviet_now(self):
        tempdir=tempfile.TemporaryDirectory(prefix='vmops-config-')
        self.addCleanup(tempdir.cleanup)
        base=Path(tempdir.name)
        state=base/'state'; state.mkdir()
        doc=base/'docich'; doc.mkdir()
        subprocess.run(['git','init','-q',doc],check=True)
        good=base/'good.json'
        good.write_text(json.dumps({'state':str(state),'repos':{'docich':{'production':str(doc),'mode':'git'}}}))
        env=os.environ.copy(); env['VMOPS_TESTING']='1'
        code='import importlib.util, pathlib; p=pathlib.Path(r"%s"); s=importlib.util.spec_from_file_location("g", r"%s"); m=importlib.util.module_from_spec(s); s.loader.exec_module(m); m.load_config(p)' % (good, GATEWAY)
        ok=subprocess.run(['python3','-c',code],env=env,capture_output=True)
        self.assertEqual(ok.returncode,0,ok.stderr.decode())
        bad=base/'bad.json'
        bad.write_text(json.dumps({'state':str(state),'repos':{'docich':{'production':str(doc),'mode':'git'},'soviet_now':{'production':str(base),'mode':'overlay'}}}))
        code=code.replace(str(good),str(bad))
        denied=subprocess.run(['python3','-c',code],env=env,capture_output=True)
        self.assertNotEqual(denied.returncode,0)

    def setUp(self):
        self.tempdir=tempfile.TemporaryDirectory(prefix='vmops-gw-')
        self.addCleanup(self.tempdir.cleanup)
        self.base=Path(self.tempdir.name)
        self.state=self.base/'state'; self.state.mkdir()
        self.doc=self.base/'docich'; self.doc.mkdir()
        subprocess.run(['git','init','-q',self.doc],check=True)
        subprocess.run(['git','-C',self.doc,'config','user.email','t@example.com'],check=True)
        subprocess.run(['git','-C',self.doc,'config','user.name','T'],check=True)
        (self.doc/'app.py').write_text('v1\n')
        subprocess.run(['git','-C',self.doc,'add','app.py'],check=True)
        subprocess.run(['git','-C',self.doc,'commit','-qm','v1'],check=True)
        self.config=self.base/'config.json'
        self.config.write_text(json.dumps({'state':str(self.state),'repos':{
            'docich':{'production':str(self.doc),'mode':'git'}
        }}))
    def call(self, cmd, payload=b''):
        env=os.environ.copy(); env['SSH_ORIGINAL_COMMAND']=cmd; env['VMOPS_TESTING']='1'
        return subprocess.run(['python3',str(GATEWAY),str(self.config)],input=payload,capture_output=True,env=env)

    def make_docich_bundle(self, text='v2\n'):
        candidate=self.base/'candidate'
        subprocess.run(['git','clone','-q',self.doc,candidate],check=True)
        subprocess.run(['git','-C',candidate,'config','user.email','t@example.com'],check=True)
        subprocess.run(['git','-C',candidate,'config','user.name','T'],check=True)
        (candidate/'app.py').write_text(text)
        subprocess.run(['git','-C',candidate,'add','app.py'],check=True)
        subprocess.run(['git','-C',candidate,'commit','-qm','candidate'],check=True)
        sha=subprocess.check_output(['git','-C',candidate,'rev-parse','HEAD'],text=True).strip()
        bundle=self.base/'candidate.bundle'
        subprocess.run(['git','-C',candidate,'bundle','create',bundle,'HEAD'],check=True)
        return sha,bundle.read_bytes()

    def test_docich_production_uses_git_bundle_and_preserves_git_head(self):
        sha,bundle=self.make_docich_bundle()
        p=self.call(f'upload docich production {sha}',bundle)
        self.assertEqual(p.returncode,0,p.stderr.decode())
        p=self.call(f'bootstrap docich production {sha}')
        self.assertEqual(p.returncode,0,p.stderr.decode())
        p=self.call(f'deploy docich production {sha}')
        self.assertEqual(p.returncode,0,p.stderr.decode())
        head=subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip()
        self.assertEqual(head,sha)
        self.assertEqual((self.doc/'app.py').read_text(),'v2\n')
        status=subprocess.check_output(['git','-C',self.doc,'status','--porcelain','--untracked-files=no','--ignore-submodules=all'],text=True)
        self.assertEqual(status,'')

    def test_docich_git_deploy_preserves_and_converges_tracked_drift(self):
        # Owner decision 2026-12-24: drift must not block a deploy.
        sha,bundle=self.make_docich_bundle()
        self.assertEqual(self.call(f'upload docich production {sha}',bundle).returncode,0)
        self.assertEqual(self.call(f'bootstrap docich production {sha}').returncode,0)
        (self.doc/'app.py').write_text('manual-hotfix\n')
        p=self.call(f'deploy docich production {sha}')
        self.assertEqual(p.returncode,0,p.stderr.decode())
        self.assertEqual((self.doc/'app.py').read_text(),'v2\n')
        drift=json.loads(p.stdout.decode())['drift_preserved']
        self.assertEqual((drift['count'],drift['paths']),(1,['checkout/app.py']))
        saved=self.state/'drift-preserved'/drift['id']
        self.assertEqual((saved/'0000.bin').read_text(),'manual-hotfix\n')
        self.assertEqual((saved/'0000.bin').stat().st_mode&0o777,0o600)

    def _unreviewed_commit(self):
        """An out-of-band commit on production still refuses every deploy."""
        (self.doc/'app.py').write_text('manual-hotfix\n')
        subprocess.run(['git','-C',self.doc,'-c','user.email=t@example.com','-c','user.name=T',
                        'commit','-qam','out-of-band'],check=True)

    def test_docich_git_deploy_refuses_unreviewed_commit(self):
        sha,bundle=self.make_docich_bundle()
        self.assertEqual(self.call(f'upload docich production {sha}',bundle).returncode,0)
        self.assertEqual(self.call(f'bootstrap docich production {sha}').returncode,0)
        self._unreviewed_commit()
        p=self.call(f'deploy docich production {sha}')
        self.assertNotEqual(p.returncode,0)
        self.assertEqual((self.doc/'app.py').read_text(),'manual-hotfix\n')


    def _write_baseline(self, sha):
        (self.state/'current').mkdir(parents=True,exist_ok=True)
        (self.state/'current'/'docich.json').write_text(json.dumps({'mode':'git','sha':sha,'previous_head':None,'pending_repairs':[]}))

    def test_deploy_reject_reports_fixed_reason_code(self):
        sha,bundle=self.make_docich_bundle()
        self.assertEqual(self.call(f'upload docich production {sha}',bundle).returncode,0)
        self.assertEqual(self.call(f'bootstrap docich production {sha}').returncode,0)
        self._unreviewed_commit()
        p=self.call(f'deploy docich production {sha}')
        self.assertNotEqual(p.returncode,0)
        err=p.stderr.decode()
        self.assertIn('VM operation rejected: tracked_vm_drift',err)
        self.assertNotIn('tracked VM drift detected',err)

    def test_deploy_reject_is_recorded_and_reported_by_status(self):
        # docich#3666: the workflow reconcile step only sees a failed deploy
        # via the status op. A rejected deploy must leave its fixed reason
        # code in the state root so status can report it, and a later
        # successful deploy must clear it.
        sha,bundle=self.make_docich_bundle()
        self.assertEqual(self.call(f'upload docich production {sha}',bundle).returncode,0)
        self.assertEqual(self.call(f'bootstrap docich production {sha}').returncode,0)
        self._unreviewed_commit()
        self.assertNotEqual(self.call(f'deploy docich production {sha}').returncode,0)
        p=self.call(f'status docich production {sha}')
        self.assertEqual(p.returncode,0,p.stderr.decode())
        self.assertEqual(json.loads(p.stdout.decode()).get('last_deploy_reject'),'tracked_vm_drift')
        subprocess.run(['git','-C',self.doc,'reset','-q','--hard','HEAD~1'],check=True)
        self.assertEqual(self.call(f'deploy docich production {sha}').returncode,0)
        p=self.call(f'status docich production {sha}')
        self.assertIsNone(json.loads(p.stdout.decode()).get('last_deploy_reject'))

    def test_last_deploy_reject_is_bound_to_the_rejected_sha(self):
        # PR #3667 review: a rejection recorded for sha A must not be
        # attributed to a status query for a different sha B -- the
        # submodule_unchanged terminal message would otherwise misread a
        # stale reason as the current push's cause.
        sha,bundle=self.make_docich_bundle()
        self.assertEqual(self.call(f'upload docich production {sha}',bundle).returncode,0)
        self.assertEqual(self.call(f'bootstrap docich production {sha}').returncode,0)
        self._unreviewed_commit()
        self.assertNotEqual(self.call(f'deploy docich production {sha}').returncode,0)
        other='0'*40
        p=self.call(f'status docich production {other}')
        self.assertEqual(p.returncode,0,p.stderr.decode())
        self.assertIsNone(json.loads(p.stdout.decode()).get('last_deploy_reject'))
        p=self.call(f'status docich production {sha}')
        self.assertEqual(json.loads(p.stdout.decode()).get('last_deploy_reject'),'tracked_vm_drift')

    # Issue #410: unexpected deploy exceptions must not bypass fixed reason
    # codes with raw tracebacks (argv/paths) on Actions output.
    def _load_gateway(self):
        import importlib.util
        spec=importlib.util.spec_from_file_location("gw410",str(GATEWAY))
        module=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def _run_main_with_failure(self, module):
        import io
        from contextlib import redirect_stderr
        sha=subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip()
        env=dict(os.environ)
        env['SSH_ORIGINAL_COMMAND']=f'deploy docich production {sha}'
        env['VMOPS_TESTING']='1'
        old_argv, old_environ = sys.argv, dict(os.environ)
        os.environ.clear(); os.environ.update(env)
        sys.argv=['gateway.py',str(self.config)]
        buf=io.StringIO()
        try:
            with redirect_stderr(buf):
                module.main()
        except SystemExit as exc:
            code=exc.code
        finally:
            sys.argv=old_argv; os.environ.clear(); os.environ.update(old_environ)
        return code, buf.getvalue(), sha

    def _raise_unexpected(self, exc):
        def _fail(cfg, repo, sha):
            raise exc
        return _fail

    def test_unexpected_deploy_errors_use_fixed_code_without_leak(self):
        import subprocess as sp
        module=self._load_gateway()
        failures=[
            sp.CalledProcessError(128,['git','SECRET-ARGV-MARKER','/tmp/SECRET-PATH-MARKER']),
            sp.TimeoutExpired(['git','SECRET-ARGV-MARKER'],300),
            OSError('SECRET-OSERROR-MARKER /tmp/SECRET-PATH-MARKER'),
        ]
        for failure in failures:
            with self.subTest(failure=type(failure).__name__):
                before=set((self.state/'logs').glob('unknown-*.log')) if (self.state/'logs').exists() else set()
                module.deploy_prod=self._raise_unexpected(failure)
                code, err, sha=self._run_main_with_failure(module)
                self.assertEqual(code,1)
                self.assertEqual(err,'VM operation rejected: operation_rejected\n')
                for marker in ('Traceback','SECRET-ARGV-MARKER','SECRET-PATH-MARKER','SECRET-OSERROR-MARKER'):
                    self.assertNotIn(marker,err)
                after=set((self.state/'logs').glob('unknown-*.log'))
                new_logs=after-before
                self.assertEqual(len(new_logs),1)
                log=next(iter(new_logs))
                self.assertEqual(oct(log.stat().st_mode & 0o777),'0o600')
                self.assertIn(type(failure).__name__,log.read_text(errors='replace'))

    def test_keyboard_interrupt_is_not_swallowed(self):
        module=self._load_gateway()
        module.deploy_prod=self._raise_unexpected(KeyboardInterrupt())
        with self.assertRaises(KeyboardInterrupt):
            self._run_main_with_failure(module)

    def test_known_value_error_keeps_specific_code(self):
        module=self._load_gateway()
        module.deploy_prod=self._raise_unexpected(ValueError('tracked VM drift detected'))
        code, err, sha=self._run_main_with_failure(module)
        self.assertEqual(code,1)
        self.assertEqual(err,'VM operation rejected: tracked_vm_drift\n')

    def test_broken_repo_deploy_never_prints_traceback(self):
        import shutil
        sha,bundle=self.make_docich_bundle()
        self.assertEqual(self.call(f'upload docich production {sha}',bundle).returncode,0)
        self.assertEqual(self.call(f'bootstrap docich production {sha}').returncode,0)
        shutil.rmtree(self.doc/'.git')
        (self.doc/'.git').write_text('broken\n')
        p=self.call(f'deploy docich production {sha}')
        self.assertNotEqual(p.returncode,0)
        err=p.stderr.decode()
        self.assertTrue(err.startswith('VM operation rejected: '),err)
        self.assertNotIn('Traceback (most recent call last)',err)

    def test_rebaseline_recovers_ancestor_drift_then_deploys(self):
        base=subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip()
        subprocess.run(['git','-C',self.doc,'commit','--allow-empty','-qm','B'],check=True)
        drift=subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip()
        cand=self.base/'rebased-cand'
        subprocess.run(['git','clone','-q',self.doc,cand],check=True)
        subprocess.run(['git','-C',cand,'config','user.email','t@example.com'],check=True)
        subprocess.run(['git','-C',cand,'config','user.name','T'],check=True)
        (Path(cand)/'app.py').write_text('v3\n')
        subprocess.run(['git','-C',cand,'add','app.py'],check=True)
        subprocess.run(['git','-C',cand,'commit','-qm','C'],check=True)
        sha=subprocess.check_output(['git','-C',cand,'rev-parse','HEAD'],text=True).strip()
        bundle_path=self.base/'rebased.bundle'
        subprocess.run(['git','-C',cand,'bundle','create',bundle_path,'HEAD'],check=True)
        self.assertEqual(self.call(f'upload docich production {sha}',bundle_path.read_bytes()).returncode,0)
        self._write_baseline(base)
        p=self.call(f'rebaseline docich production {sha}')
        self.assertEqual(p.returncode,0,p.stderr.decode())
        state=json.loads((self.state/'current'/'docich.json').read_text())
        self.assertEqual(state['sha'],drift)
        p=self.call(f'deploy docich production {sha}')
        self.assertEqual(p.returncode,0,p.stderr.decode())
        self.assertEqual(subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip(),sha)

    def test_rebaseline_refuses_non_ancestor(self):
        sha,bundle=self.make_docich_bundle()
        self.assertEqual(self.call(f'upload docich production {sha}',bundle).returncode,0)
        base=subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip()
        subprocess.run(['git','-C',self.doc,'commit','--allow-empty','-qm','D'],check=True)
        self._write_baseline(base)
        p=self.call(f'rebaseline docich production {sha}')
        self.assertNotEqual(p.returncode,0)
        self.assertIn('rebaseline_not_ancestor',p.stderr.decode())

    # docich#2681: a clean checkout whose HEAD moved out-of-band is
    # auto-rebaselined inside the deploy when the HEAD is an ancestor of the
    # requested reviewed commit (rebaseline_git's reviewed conditions).
    def test_deploy_auto_rebaselines_clean_ancestor_head(self):
        base=subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip()
        subprocess.run(['git','-C',self.doc,'commit','--allow-empty','-qm','out-of-band'],check=True)
        drift=subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip()
        cand=self.base/'auto-rebase-cand'
        subprocess.run(['git','clone','-q',self.doc,cand],check=True)
        subprocess.run(['git','-C',cand,'config','user.email','t@example.com'],check=True)
        subprocess.run(['git','-C',cand,'config','user.name','T'],check=True)
        (Path(cand)/'app.py').write_text('v3\n')
        subprocess.run(['git','-C',cand,'add','app.py'],check=True)
        subprocess.run(['git','-C',cand,'commit','-qm','reviewed'],check=True)
        sha=subprocess.check_output(['git','-C',cand,'rev-parse','HEAD'],text=True).strip()
        bundle_path=self.base/'auto-rebase.bundle'
        subprocess.run(['git','-C',cand,'bundle','create',bundle_path,'HEAD'],check=True)
        self.assertEqual(self.call(f'upload docich production {sha}',bundle_path.read_bytes()).returncode,0)
        self._write_baseline(base)
        p=self.call(f'deploy docich production {sha}')
        self.assertEqual(p.returncode,0,p.stderr.decode())
        payload = json.loads(p.stdout)
        self.assertEqual(payload.pop('git_gc'), {'status': 'unavailable'})
        payload.pop('bundle_mode', None)
        # docich#6588: the applied live-projection range (no projections configured here).
        self.assertEqual(payload.pop('projection'), {'status':'applied','from':base,'to':sha})
        self.assertEqual(payload, {'status':'deployed','sha':sha,'rebaselined_from':base})
        state=json.loads((self.state/'current'/'docich.json').read_text())
        self.assertEqual(state['sha'],sha)
        self.assertEqual(state['rebaseline_history'][-1],
                         {'from':base,'to':drift,'target':sha,'auto':True})
        self.assertEqual((self.doc/'app.py').read_text(),'v3\n')

    # The 2026-10-23 incident shape: a local commit that never reached main is
    # not an ancestor of the reviewed deploy target and must still fail closed,
    # with the out-of-band HEAD preserved for diagnosis.
    def test_deploy_auto_rebaseline_refuses_out_of_band_commit_not_on_main(self):
        sha,bundle=self.make_docich_bundle()
        self.assertEqual(self.call(f'upload docich production {sha}',bundle).returncode,0)
        base=subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip()
        subprocess.run(['git','-C',self.doc,'commit','--allow-empty','-qm','local gitlink bump'],check=True)
        drift=subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip()
        self._write_baseline(base)
        p=self.call(f'deploy docich production {sha}')
        self.assertNotEqual(p.returncode,0)
        self.assertIn('VM operation rejected: tracked_vm_drift',p.stderr.decode())
        state=json.loads((self.state/'current'/'docich.json').read_text())
        self.assertEqual(state['sha'],base)
        self.assertEqual(subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip(),drift)

    # docich#2681 review: a deploy that fails after the auto-rebaseline must
    # roll production back to the out-of-band HEAD and keep the rebaselined
    # baseline, so state.json and the checkout stay consistent for the next
    # deploy attempt (baseline == HEAD, no deployment_intent).
    def test_deploy_failure_after_auto_rebaseline_keeps_rebaselined_baseline(self):
        base=subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip()
        (self.doc/'app.py').write_text('out-of-band\n')
        subprocess.run(['git','-C',self.doc,'add','app.py'],check=True)
        subprocess.run(['git','-C',self.doc,'commit','-qm','out-of-band'],check=True)
        head=subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip()
        cand=self.base/'rollback-cand'
        subprocess.run(['git','clone','-q',self.doc,cand],check=True)
        subprocess.run(['git','-C',cand,'config','user.email','t@example.com'],check=True)
        subprocess.run(['git','-C',cand,'config','user.name','T'],check=True)
        (Path(cand)/'app.py').write_text('reviewed\n')
        subprocess.run(['git','-C',cand,'add','app.py'],check=True)
        subprocess.run(['git','-C',cand,'commit','-qm','reviewed'],check=True)
        sha=subprocess.check_output(['git','-C',cand,'rev-parse','HEAD'],text=True).strip()
        bundle_path=self.base/'rollback.bundle'
        subprocess.run(['git','-C',cand,'bundle','create',bundle_path,'HEAD'],check=True)
        self.assertEqual(self.call(f'upload docich production {sha}',bundle_path.read_bytes()).returncode,0)
        self._write_baseline(base)
        module=self._load_gateway()
        def _induce(*args, **kwargs):
            raise RuntimeError('induced projection failure')
        module._plan_projections=_induce
        import io
        from contextlib import redirect_stderr
        env=dict(os.environ)
        env['SSH_ORIGINAL_COMMAND']=f'deploy docich production {sha}'
        env['VMOPS_TESTING']='1'
        old_argv, old_environ = sys.argv, dict(os.environ)
        os.environ.clear(); os.environ.update(env)
        sys.argv=['gateway.py',str(self.config)]
        buf=io.StringIO(); code=None
        try:
            with redirect_stderr(buf):
                module.main()
        except SystemExit as exc:
            code=exc.code
        finally:
            sys.argv=old_argv; os.environ.clear(); os.environ.update(old_environ)
        self.assertEqual(code,1)
        self.assertEqual(buf.getvalue(),'VM operation rejected: operation_rejected\n')
        state=json.loads((self.state/'current'/'docich.json').read_text())
        self.assertEqual(state['sha'],head)
        self.assertNotIn('deployment_intent',state)
        self.assertEqual(state['rebaseline_history'][-1],
                         {'from':base,'to':head,'target':sha,'auto':True})
        self.assertEqual(subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip(),head)
        self.assertEqual((self.doc/'app.py').read_text(),'out-of-band\n')


    def test_preview_deploy_and_exec(self):
        sha,bundle=self.make_docich_bundle()
        self.assertEqual(self.call(f'upload docich preview {sha}',bundle).returncode,0)
        p=self.call(f'deploy docich preview {sha}')
        self.assertEqual(p.returncode,0,p.stderr.decode())
        p=self.call(f'exec docich preview {sha}',b'printf hello')
        self.assertEqual(p.returncode,0,p.stderr.decode())
        self.assertIn(b'hello',p.stdout)
        self.assertEqual((self.state/'releases'/'docich'/sha/'app.py').read_text(),'v2\n')


    def test_production_exec_hides_command_output(self):
        sha=subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip()
        p=self.call(f'exec docich production {sha}',b'printf SUPERSECRET')
        self.assertEqual(p.returncode,0,p.stderr.decode())
        self.assertNotIn(b'SUPERSECRET',p.stdout)
        logs=list((self.state/'logs').glob('*.log'))
        self.assertTrue(logs)
        self.assertIn('SUPERSECRET',logs[-1].read_text())

    def test_production_exec_returns_only_bounded_fixed_stage_enums(self):
        sha=subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip()
        valid=[
            'stage=journal_vacuum result=ok reason=none',
            'stage=apt_clean result=failed reason=sudo_denied',
        ]
        invalid=[
            'stage=unknown result=ok reason=none',
            'stage=journal_vacuum result=ok reason=none trailing',
            'prefix stage=journal_vacuum result=ok reason=none',
            'stage=journal_vacuum result=ok reason=none;cat /secret',
            'SUPERSECRET',
        ]
        overflow=['stage=sys_tmp_test_artifacts result=ok reason=none']*40
        lines=valid+invalid+overflow
        payload=("printf '%s\\n' "+" ".join("'"+line+"'" for line in lines)).encode()
        p=self.call(f'exec docich production {sha}',payload)
        self.assertEqual(p.returncode,0,p.stderr.decode())
        data=json.loads(p.stdout)
        self.assertEqual(data['output'],'withheld')
        self.assertEqual(len(data['output_enums']),32)
        self.assertEqual(data['output_enums'][:2],valid)
        self.assertTrue(all(line in valid or line==overflow[0] for line in data['output_enums']))
        self.assertNotIn('SUPERSECRET',p.stdout.decode())
        self.assertNotIn('cat /secret',p.stdout.decode())

    def test_configure_jev_uses_fixed_reviewed_script_and_withholds_key(self):
        soren=self.base/'soren'; soren.mkdir()
        script_dir=self.doc/'ops'/'vm_actions'; script_dir.mkdir(parents=True)
        (script_dir/'configure_comment_classifier_jev.py').write_text(
            'import os\n'
            'from pathlib import Path\n'
            'Path(os.environ["SOREN_ROOT"], "observed").write_text('
            '"present" if os.environ.get("TYPESAFE_API_KEY") else "missing")\n'
            'print("configured api_key=present")\n',
            encoding='utf-8',
        )
        subprocess.run(['git','-C',self.doc,'add','.'],check=True)
        subprocess.run(['git','-C',self.doc,'commit','-qm','jev configurator'],check=True)
        sha=subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip()
        self.config.write_text(json.dumps({'state':str(self.state),'repos':{
            'docich':{'production':str(self.doc),'mode':'git',
                      'projections':{'games/soviet_now':str(soren)}}
        }}))
        p=self.call(f'configure_jev docich production {sha}',b'SECRET_KEY')
        self.assertEqual(p.returncode,0,p.stderr.decode())
        self.assertNotIn(b'SECRET_KEY',p.stdout)
        self.assertEqual((soren/'observed').read_text(), 'present')
        logs=list((self.state/'logs').glob('*.log'))
        self.assertTrue(logs)
        self.assertNotIn('SECRET_KEY', logs[-1].read_text())
        p=self.call(f'disable_jev docich production {sha}')
        self.assertEqual(p.returncode,0,p.stderr.decode())
        self.assertEqual((soren/'observed').read_text(), 'missing')

    def test_configure_jev_route_uses_fixed_reviewed_script_withholds_key_and_owns_disjoint_keys(self):
        soren=self.base/'soren'; soren.mkdir()
        script_dir=self.doc/'ops'/'vm_actions'; script_dir.mkdir(parents=True)
        (script_dir/'configure_jev_route.py').write_text(
            'import os, sys\n'
            'from pathlib import Path\n'
            'args=sys.argv[1:]\n'
            'route = args[args.index("--route")+1] if "--route" in args else ("disable" if "--disable" in args else None)\n'
            'Path(os.environ["SOREN_ROOT"], "observed").write_text(\n'
            '    "route=%s vercel_key=%s typesafe_key_untouched=%s clef_account=%s clef_token=%s reuse=%s" % (\n'
            '        route,\n'
            '        "present" if os.environ.get("DOCICH_JEV_VERCEL_API_KEY") else "absent",\n'
            '        "yes" if "TYPESAFE_API_KEY" not in os.environ else "no",\n'
            '        "present" if os.environ.get("DOCICH_JEV_CLOUDFLARE_ACCOUNT_ID") else "absent",\n'
            '        "present" if os.environ.get("DOCICH_JEV_CLOUDFLARE_API_TOKEN") else "absent",\n'
            '        "yes" if "--reuse-existing-cloudflare-credentials" in args else "no",\n'
            '    )\n'
            ')\n'
            'print("configured")\n',
            encoding='utf-8',
        )
        subprocess.run(['git','-C',self.doc,'add','.'],check=True)
        subprocess.run(['git','-C',self.doc,'commit','-qm','jev route configurator'],check=True)
        sha=subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip()
        self.config.write_text(json.dumps({'state':str(self.state),'repos':{
            'docich':{'production':str(self.doc),'mode':'git',
                      'projections':{'games/soviet_now':str(soren)}}
        }}))
        account='a'*32
        token='SYNTHETIC_CLEF_TOKEN'
        # direct: no stdin secret, TYPESAFE_API_KEY (a #678-owned key) never
        # flows through this operation at all.
        p=self.call(f'configure_jev_route_direct docich production {sha}')
        self.assertEqual(p.returncode,0,p.stderr.decode())
        self.assertEqual((soren/'observed').read_text(),
                         'route=direct vercel_key=absent typesafe_key_untouched=yes '
                         'clef_account=absent clef_token=absent reuse=no')
        # vercel: stdin carries only the vercel key, withheld from stdout/logs.
        p=self.call(f'configure_jev_route_vercel docich production {sha}',b'SECRET_VERCEL_KEY')
        self.assertEqual(p.returncode,0,p.stderr.decode())
        self.assertNotIn(b'SECRET_VERCEL_KEY',p.stdout)
        self.assertEqual((soren/'observed').read_text(),
                         'route=vercel vercel_key=present typesafe_key_untouched=yes '
                         'clef_account=absent clef_token=absent reuse=no')
        logs=sorted((self.state/'logs').glob('*.log'), key=lambda p: p.stat().st_mtime)
        self.assertTrue(logs)
        self.assertNotIn('SECRET_VERCEL_KEY', logs[-1].read_text())
        # clef with empty stdin: the reversible switch that reuses the running
        # chat worker's already-retained pair. Neither half is sent here.
        p=self.call(f'configure_jev_route_clef docich production {sha}')
        self.assertEqual(p.returncode,0,p.stderr.decode())
        self.assertEqual((soren/'observed').read_text(),
                         'route=clef vercel_key=absent typesafe_key_untouched=yes '
                         'clef_account=absent clef_token=absent reuse=no')
        # clef with the one-time provisioning pair: both halves reach the
        # configurator and neither value reaches stdout or the VM log.
        p=self.call(f'configure_jev_route_clef docich production {sha}',
                    ('%s\n%s' % (account, token)).encode())
        self.assertEqual(p.returncode,0,p.stderr.decode())
        self.assertNotIn(token.encode(),p.stdout)
        self.assertNotIn(account.encode(),p.stdout)
        self.assertEqual((soren/'observed').read_text(),
                         'route=clef vercel_key=absent typesafe_key_untouched=yes '
                         'clef_account=present clef_token=present reuse=no')
        log_text=''.join(p.read_text() for p in sorted((self.state/'logs').glob('*.log')))
        self.assertNotIn(token, log_text)
        self.assertNotIn(account, log_text)
        # disable: no stdin secret either; the retained Clef pair is not sent.
        p=self.call(f'disable_jev_route docich production {sha}')
        self.assertEqual(p.returncode,0,p.stderr.decode())
        self.assertEqual((soren/'observed').read_text(),
                         'route=disable vercel_key=absent typesafe_key_untouched=yes '
                         'clef_account=absent clef_token=absent reuse=no')
        # clef_reuse: the fixed reuse operation appends its own flag, sends no
        # secret to the child, and still requires empty stdin.
        p=self.call(f'configure_jev_route_clef_reuse docich production {sha}')
        self.assertEqual(p.returncode,0,p.stderr.decode())
        self.assertEqual((soren/'observed').read_text(),
                         'route=clef vercel_key=absent typesafe_key_untouched=yes '
                         'clef_account=absent clef_token=absent reuse=yes')
        p=self.call(f'configure_jev_route_clef_reuse docich production {sha}',b'UNEXPECTED')
        self.assertNotEqual(p.returncode,0)
        self.assertIn('configure_jev_route_key_invalid',p.stderr.decode())

    def test_configure_jev_route_clef_rejects_malformed_or_partial_credential_pair(self):
        soren=self.base/'soren'; soren.mkdir()
        script_dir=self.doc/'ops'/'vm_actions'; script_dir.mkdir(parents=True)
        (script_dir/'configure_jev_route.py').write_text('print("should not run")\n', encoding='utf-8')
        subprocess.run(['git','-C',self.doc,'add','.'],check=True)
        subprocess.run(['git','-C',self.doc,'commit','-qm','jev route configurator'],check=True)
        sha=subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip()
        self.config.write_text(json.dumps({'state':str(self.state),'repos':{
            'docich':{'production':str(self.doc),'mode':'git',
                      'projections':{'games/soviet_now':str(soren)}}
        }}))
        account_ref='a'*32
        cases={
            'token only': b'SYNTHETIC_CLEF_TOKEN',
            'account only': account_ref.encode(),
            'empty token': ('%s\n' % account_ref).encode(),
            'empty account': b'\nSYNTHETIC_CLEF_TOKEN',
            'uppercase account': ('%s\n%s' % ('A'*32, 'SYNTHETIC_CLEF_TOKEN')).encode(),
            'short account': ('%s\n%s' % ('a'*31, 'SYNTHETIC_CLEF_TOKEN')).encode(),
            'token with newline': ('%s\n%s\n%s' % (account_ref, 'SYNTHETIC', 'CLEF_TOKEN')).encode(),
            'carriage return': ('%s\n%s' % (account_ref, 'SYNTHETIC\rTOKEN')).encode(),
            'nul byte': ('%s\n%s' % (account_ref, 'SYNTHETIC\0TOKEN')).encode(),
            'oversized': account_ref.encode() + b'\n' + b't'*9000,
        }
        for label,payload in cases.items():
            p=self.call(f'configure_jev_route_clef docich production {sha}',payload)
            self.assertNotEqual(p.returncode,0,label)
            self.assertIn('configure_jev_route_clef_credential_invalid',p.stderr.decode(),label)
        # A rejected payload must not have run the configurator at all.
        self.assertFalse((soren/'observed').exists())

    def test_configure_jev_route_clef_is_production_only(self):
        # The gateway reports only fixed reason codes, so this proves the
        # production gate for both Clef operations; that the reuse operation is
        # recognised at all is covered by its empty-stdin execution test.
        for op in ('configure_jev_route_clef', 'configure_jev_route_clef_reuse'):
            p=self.call(f'{op} docich preview {"0"*40}')
            self.assertNotEqual(p.returncode,0)
            self.assertIn('configure_jev_route_production_only',p.stderr.decode(),op)

    def test_configure_jev_route_direct_rejects_unexpected_stdin_payload(self):
        soren=self.base/'soren'; soren.mkdir()
        script_dir=self.doc/'ops'/'vm_actions'; script_dir.mkdir(parents=True)
        (script_dir/'configure_jev_route.py').write_text('print("should not run")\n', encoding='utf-8')
        subprocess.run(['git','-C',self.doc,'add','.'],check=True)
        subprocess.run(['git','-C',self.doc,'commit','-qm','jev route configurator'],check=True)
        sha=subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip()
        self.config.write_text(json.dumps({'state':str(self.state),'repos':{
            'docich':{'production':str(self.doc),'mode':'git',
                      'projections':{'games/soviet_now':str(soren)}}
        }}))
        p=self.call(f'configure_jev_route_direct docich production {sha}',b'UNEXPECTED')
        self.assertNotEqual(p.returncode,0)
        self.assertIn('configure_jev_route_key_invalid',p.stderr.decode())
        p=self.call(f'disable_jev_route docich production {sha}',b'UNEXPECTED')
        self.assertNotEqual(p.returncode,0)
        self.assertIn('configure_jev_route_key_invalid',p.stderr.decode())

    def test_configure_jev_route_returns_only_fixed_failure_code(self):
        soren=self.base/'soren'; soren.mkdir()
        script_dir=self.doc/'ops'/'vm_actions'; script_dir.mkdir(parents=True)
        (script_dir/'configure_jev_route.py').write_text(
            'import sys\n'
            'print("configuration failed: chat_worker_docich_route_mismatch", file=sys.stderr)\n'
            'raise SystemExit(1)\n',
            encoding='utf-8',
        )
        subprocess.run(['git','-C',self.doc,'add','.'],check=True)
        subprocess.run(['git','-C',self.doc,'commit','-qm','jev route failure'],check=True)
        sha=subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip()
        self.config.write_text(json.dumps({'state':str(self.state),'repos':{
            'docich':{'production':str(self.doc),'mode':'git',
                      'projections':{'games/soviet_now':str(soren)}}
        }}))
        p=self.call(f'configure_jev_route_direct docich production {sha}')
        self.assertNotEqual(p.returncode,0)
        result=json.loads(p.stdout)
        self.assertEqual(result['status'],'failed')
        self.assertEqual(result['error_code'],'chat_worker_docich_route_mismatch')

    def test_configure_jev_returns_only_fixed_failure_code(self):
        soren=self.base/'soren'; soren.mkdir()
        script_dir=self.doc/'ops'/'vm_actions'; script_dir.mkdir(parents=True)
        (script_dir/'configure_comment_classifier_jev.py').write_text(
            'import sys\n'
            'print("configuration failed: chat_worker_model_mismatch", file=sys.stderr)\n'
            'raise SystemExit(1)\n',
            encoding='utf-8',
        )
        subprocess.run(['git','-C',self.doc,'add','.'],check=True)
        subprocess.run(['git','-C',self.doc,'commit','-qm','jev failure'],check=True)
        sha=subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip()
        self.config.write_text(json.dumps({'state':str(self.state),'repos':{
            'docich':{'production':str(self.doc),'mode':'git',
                      'projections':{'games/soviet_now':str(soren)}}
        }}))
        p=self.call(f'configure_jev docich production {sha}',b'SECRET_KEY')
        self.assertNotEqual(p.returncode,0)
        result=json.loads(p.stdout)
        self.assertEqual(result['status'],'failed')
        self.assertEqual(result['error_code'],'chat_worker_model_mismatch')
        self.assertNotIn('SECRET_KEY',p.stdout.decode())

    # Issue #225: dedicated narrow reconcile operation (no exec channel).
    def _reconcile_shas(self):
        old_root='0'*40
        old_sub='1'*40
        new_sub='2'*40
        return old_root, old_sub, new_sub

    def test_reconcile_rejects_non_production_target(self):
        old_root, old_sub, new_sub=self._reconcile_shas()
        sha=subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip()
        p=self.call(f'reconcile docich preview {sha}',
                    f'{old_root} {old_sub} {new_sub} lineage'.encode())
        self.assertNotEqual(p.returncode,0)
        self.assertIn('VM operation rejected: reconcile_production_only',p.stderr.decode())

    def test_reconcile_rejects_malformed_payloads(self):
        sha=subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip()
        bad_payloads=[
            b'',
            b'only two tokens here',
            f'{"0"*39} {"1"*40} {"2"*40} lineage'.encode(),  # short sha
            f'{"0"*40} {"1"*40} {"1"*40} lineage'.encode(),  # no advance
            f'NOTHEX{"0"*34} {"1"*40} {"2"*40} lineage'.encode(),
            f'{"0"*40} {"1"*40} {"2"*40} bogus'.encode(),  # bad marker
            f'{"0"*40} {"1"*40} {"2"*40} lineage only-one'.encode(),  # partial triple
            f'{"0"*40} {"1"*40} {"2"*40} lineage has space {"f"*64} 100644'.encode(),
            f'{"0"*40} {"1"*40} {"2"*40} lineage goodpath {"g"*64} 100644'.encode(),  # non-hex digest
            f'{"0"*40} {"1"*40} {"2"*40} lineage goodpath {"f"*64} 100777'.encode(),  # bad mode
            b'\x00'+b'0'*40+b' '+b'1'*40+b' '+b'2'*40,
            ('0'*40).encode()+b' '+b'1'*40+b' '+b'2'*40+b' \xe9\x81\x95',
        ]
        for payload in bad_payloads:
            with self.subTest(payload=payload[:24]):
                p=self.call(f'reconcile docich production {sha}',payload)
                self.assertNotEqual(p.returncode,0)
                self.assertIn('VM operation rejected: reconcile_invalid_request',p.stderr.decode())

    def test_reconcile_rejects_oversized_payload(self):
        sha=subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip()
        p=self.call(f'reconcile docich production {sha}',b'x'*8193)
        self.assertNotEqual(p.returncode,0)
        self.assertIn('VM operation rejected: reconcile_invalid_request',p.stderr.decode())

    def test_reconcile_rejects_unknown_candidate_object(self):
        # Valid hex but absent locally: deterministic without network, since
        # the local object check precedes any fetch.
        unknown='3'*40
        old_root, old_sub, new_sub=self._reconcile_shas()
        p=self.call(f'reconcile docich production {unknown}',
                    f'{old_root} {old_sub} {new_sub} lineage'.encode())
        self.assertNotEqual(p.returncode,0)
        self.assertIn('VM operation rejected: reconcile_object_missing',p.stderr.decode())

    def test_reconcile_rejects_missing_reviewed_helpers(self):
        # Temp HEAD has no helper files: rejected before any mutation.
        sha=subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip()
        old_root, old_sub, new_sub=self._reconcile_shas()
        p=self.call(f'reconcile docich production {sha}',
                    f'{old_root} {old_sub} {new_sub} lineage'.encode())
        self.assertNotEqual(p.returncode,0)
        self.assertIn('VM operation rejected: reconcile_helper_missing',p.stderr.decode())

    def test_reconcile_runs_reviewed_helpers_with_fixed_argv_and_minimal_env(self):
        # Stub helpers committed at the helper relpaths record their argv and
        # environment; the op must pass fixed argv over argv-lists (no shell)
        # with a minimal secret-free environment.
        script_dir=self.doc/'ops'/'vm_actions'; script_dir.mkdir(parents=True)
        observed=self.base/'observed.json'
        stub=('import json,os,sys\n'
              '__import__("pathlib").Path(r"%s").write_text(\n'
              '    json.dumps({"argv":sys.argv[1:],"env":sorted(os.environ.keys())}))\n' % observed)
        (script_dir/'reconcile_presynced_root.py').write_text(stub,encoding='utf-8')
        (script_dir/'reconcile_presynced_submodule.py').write_text(stub,encoding='utf-8')
        subprocess.run(['git','-C',self.doc,'add','.'],check=True)
        subprocess.run(['git','-C',self.doc,'commit','-qm','stub helpers'],check=True)
        sha=subprocess.check_output(['git','-C',self.doc,'rev-parse','HEAD'],text=True).strip()
        # Minimal env must not carry the sentinel even when exported.
        env=os.environ.copy()
        env['RECONCILE_PARENT_SENTINEL']='MUST_NOT_LEAK_9f1c'
        code=('import importlib.util;'
              'spec=importlib.util.spec_from_file_location("gw",r"%s");'
              'gw=importlib.util.module_from_spec(spec);spec.loader.exec_module(gw);'
              'print(gw._run_reviewed_helper('
              'gw._reviewed_helper(__import__("pathlib").Path(r"%s"),r"%s",'
              '"ops/vm_actions/reconcile_presynced_root.py"),'
              '["--sentinel-check"],open(r"%s","wb")))' % (GATEWAY,self.doc,sha,self.base/'helper.log'))
        p=subprocess.run(['python3','-c',code],env=env,capture_output=True)
        self.assertEqual(p.returncode,0,p.stderr.decode())
        self.assertEqual(p.stdout.decode().strip(),'0')
        record=json.loads(observed.read_text())
        self.assertEqual(record['argv'],['--sentinel-check'])
        self.assertNotIn('RECONCILE_PARENT_SENTINEL',record['env'])
        self.assertIn('PATH',record['env'])

class WorkflowPolicyTests(unittest.TestCase):
    def test_installer_projects_docich_owned_soviet_submodule_only(self):
        text=(ROOT/'ops/vm_actions/install_vm_gateway.sh').read_text()
        self.assertIn('\"projections\"', text)
        self.assertIn('games/soviet_now', text)
        self.assertIn('/home/ubuntu/soren', text)
        self.assertNotIn('\"soviet_now\": {\"production\"', text)

    def test_owner_and_environment_gates_present(self):
        text=WF.read_text()
        self.assertIn("environment: vm-operations",text)
        self.assertIn("github.actor_id == 9018513",text)
        self.assertIn("github.triggering_actor == 'azumag'",text)
        # Owner decision 2026-12-05: the owner's Devin merge app also passes
        # the job gate, but only for push events (the fixed auto-deploy path).
        self.assertIn("github.actor_id == 158243242",text)
        self.assertIn("github.triggering_actor == 'devin-ai-integration[bot]'",text)
        self.assertIn("github.event_name == 'push'",text)
        self.assertIn("github.ref_protected == true",text)
        self.assertIn("GITHUB_REPOSITORY_PRIVATE: ${{ github.event.repository.private }}",text)
        self.assertIn("persist-credentials: false",text)
        self.assertIn("submodules: false",text)
        self.assertNotIn('pull_request_target:',text)
    def test_ssh_is_pinned_and_no_interactive_shell(self):
        text=WF.read_text()
        self.assertIn('StrictHostKeyChecking=yes',text)
        self.assertIn('ForwardAgent=no',text)
        self.assertIn('ClearAllForwardings=yes',text)
        self.assertIn('VM_SSH_KNOWN_HOSTS',text)
        self.assertNotIn('ssh-keyscan',text)
        self.assertIn('bundle create',text)
        self.assertNotIn('build_archive.py',text)

    def test_jev_configuration_uses_environment_secret_and_fixed_gateway_operation(self):
        text=WF.read_text()
        self.assertIn('configure_jev',text)
        self.assertIn('disable_jev',text)
        self.assertIn('TYPESAFE_API_KEY: ${{ secrets.TYPESAFE_API_KEY }}',text)
        self.assertIn('printf \'%s\' "$TYPESAFE_API_KEY" | ssh',text)
        self.assertIn('"configure_jev docich production $SHA"',text)
        self.assertIn('The VM gateway loads the',text)
        self.assertNotIn('VM_COMMAND: ${{ secrets.TYPESAFE_API_KEY }}',text)

    def test_jev_route_configuration_uses_environment_secret_and_fixed_gateway_operation(self):
        text=WF.read_text()
        for op in ('configure_jev_route_direct', 'configure_jev_route_vercel', 'configure_jev_route_clef',
                   'configure_jev_route_clef_reuse', 'disable_jev_route'):
            self.assertIn(op,text)
        self.assertIn('DOCICH_JEV_VERCEL_API_KEY: ${{ secrets.DOCICH_JEV_VERCEL_API_KEY }}',text)
        self.assertIn('printf \'%s\' "$DOCICH_JEV_VERCEL_API_KEY" | ssh',text)
        self.assertIn('"configure_jev_route_direct docich production $SHA"',text)
        self.assertIn('"configure_jev_route_vercel docich production $SHA"',text)
        self.assertIn('"configure_jev_route_clef docich production $SHA"',text)
        self.assertIn('"configure_jev_route_clef_reuse docich production $SHA"',text)
        self.assertIn('"disable_jev_route docich production $SHA"',text)
        self.assertNotIn('VM_COMMAND: ${{ secrets.DOCICH_JEV_VERCEL_API_KEY }}',text)
        # The direct route never binds or sends #678's own TYPESAFE_API_KEY
        # secret (a comment there explains why; only the binding/send matters).
        start=text.index('Route Jev classification through the docich core (direct)')
        end=text.index('Route Jev classification through the docich core (vercel)',start)
        block=text[start:end]
        self.assertNotIn('TYPESAFE_API_KEY: ${{',block)
        self.assertNotIn('"$TYPESAFE_API_KEY"',block)
        self.assertIn('< /dev/null ssh',block)

    def test_clef_route_step_sends_both_secrets_or_none_and_keeps_jev_reversible(self):
        # #2301: the Clef switch is explicit and reversible. When the dedicated
        # pair is configured it is the only stdin payload; when it is absent the
        # step must still run with empty stdin so the worker's already-retained
        # Clef credentials are reused instead of demanding re-entry.
        text=WF.read_text()
        start=text.index('Route Jev classification through Cloudflare Workers AI (clef)')
        end=text.index('Disable docich Jev route delegation',start)
        block=text[start:end]
        self.assertIn('DOCICH_JEV_CLOUDFLARE_ACCOUNT_ID: ${{ secrets.DOCICH_JEV_CLOUDFLARE_ACCOUNT_ID }}',block)
        self.assertIn('DOCICH_JEV_CLOUDFLARE_API_TOKEN: ${{ secrets.DOCICH_JEV_CLOUDFLARE_API_TOKEN }}',block)
        self.assertIn('printf \'%s\\n%s\' "$DOCICH_JEV_CLOUDFLARE_ACCOUNT_ID" "$DOCICH_JEV_CLOUDFLARE_API_TOKEN" | ssh',block)
        self.assertIn('< /dev/null ssh',block)
        self.assertIn('"configure_jev_route_clef docich production $SHA"',block)
        # Never bind either Clef half as a generic command channel, and never
        # let the JEV-direct key or the Vercel key ride the Clef step.
        self.assertNotIn('VM_COMMAND',block)
        self.assertNotIn('TYPESAFE_API_KEY',block)
        self.assertNotIn('DOCICH_JEV_VERCEL_API_KEY',block)

    def test_reconcile_uses_dedicated_narrow_operation_without_exec_shell(self):
        # Issue #225: the reviewed pre-synced reconcile must not ride the
        # arbitrary exec channel; only strict tokens go over the dedicated op.
        text=WF.read_text()
        self.assertIn('"reconcile docich production $SHA"',text)
        start=text.index('Reconcile reviewed pre-synced Soren checkout')
        end=text.index('Normalize other owned submodule checkouts',start)
        block=text[start:end]
        self.assertNotIn('"exec docich production $SHA"',block)
        self.assertNotIn('reconcile_presynced_root.py\' | python3',block)
        self.assertNotIn('reconcile_presynced_submodule.py\' | python3',block)

if __name__=='__main__': unittest.main()
