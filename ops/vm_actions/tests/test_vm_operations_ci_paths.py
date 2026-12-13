import fnmatch
import pathlib
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github" / "workflows" / "vm-operations-ci.yml"


def _event_paths(text: str, event: str) -> list[str]:
    lines = text.splitlines()
    event_marker = f"  {event}:"
    start = lines.index(event_marker) + 1
    paths_start = next(
        index for index in range(start, len(lines)) if lines[index] == "    paths:"
    ) + 1

    paths = []
    for line in lines[paths_start:]:
        if not line.startswith("      - "):
            break
        paths.append(line.removeprefix("      - ").strip("'"))
    return paths


def _path_selected(patterns: list[str], path: str) -> bool:
    selected = False
    for pattern in patterns:
        excluded = pattern.startswith("!")
        candidate = pattern[1:] if excluded else pattern
        if fnmatch.fnmatchcase(path, candidate):
            selected = not excluded
    return selected


def _workflow_runs(patterns: list[str], changed_paths: list[str]) -> bool:
    return any(_path_selected(patterns, path) for path in changed_paths)


class VmOperationsCiPathContractTest(unittest.TestCase):
    def test_discord_only_container_and_compose_changes_are_excluded(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        discord_only = [
            "containers/discord-chat/Dockerfile",
            "containers/discord-chat/verify.py",
            "compose.discord-chat.yml",
            "compose.discord-chat.prod.yml",
        ]

        for event in ("pull_request", "push"):
            patterns = _event_paths(text, event)
            self.assertFalse(_workflow_runs(patterns, discord_only), event)

    def test_other_vm_paths_and_mixed_changes_still_run(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        cases = [
            ["containers/paper-strategy/Dockerfile"],
            ["compose.yml"],
            ["containers/discord-chat/Dockerfile", "ops/vm_actions/gateway.py"],
            ["compose.discord-chat.yml", "containers/paper-strategy/Dockerfile"],
        ]

        for event in ("pull_request", "push"):
            patterns = _event_paths(text, event)
            for changed_paths in cases:
                with self.subTest(event=event, changed_paths=changed_paths):
                    self.assertTrue(_workflow_runs(patterns, changed_paths))

    def test_scripts_systemd_only_changes_run_the_contract_suite(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("python3 -m pytest -q -n 4 --dist worksteal ops/vm_actions/tests", text)
        self.assertNotIn("unittest discover -s ops/vm_actions/tests", text)
        cases = [
            ["scripts/systemd/docich-host-metrics.service"],
            ["scripts/systemd/docich-host-metrics.timer"],
            ["scripts/systemd/docich-webui.service"],
            ["scripts/systemd/docich-nethack-canary-smoke.path"],
        ]

        for event in ("pull_request", "push"):
            patterns = _event_paths(text, event)
            for changed_paths in cases:
                with self.subTest(event=event, changed_paths=changed_paths):
                    self.assertTrue(_workflow_runs(patterns, changed_paths))

    def test_parallel_suite_has_no_duplicate_individual_vm_action_steps(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        for name in (
            "test_program_admission_diagnostics.py",
            "test_pr2537_independent_dynamic.py",
            "test_lifecycle_pause_diagnostics.py",
            "test_supervisor_identity_diagnostics.py",
            "test_corner_bgm_diagnostics.py",
            "test_soren_restart_scope.py",
            "test_runtime_registry.py",
        ):
            with self.subTest(name=name):
                self.assertNotIn(f"ops/vm_actions/tests/{name}", text)

    def test_registry_entrypoint_is_fetched_before_the_parallel_suite(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertLess(text.index("Fetch soviet_now entrypoint for registry drift check"),
                        text.index("VM action contracts (parallel)"))
        self.assertIn('SOVIET_START_ALL="$SOVIET_START_ALL" python3 -m pytest -q -n 4 --dist worksteal', text)

    def test_hanjuku_checkpoint_contracts_stay_in_the_parallel_vm_action_suite(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        parallel = text.split("VM action contracts (parallel)", 1)[1].split("Validate parent-owned operations brief", 1)[0]
        self.assertIn("ops/vm_actions/tests", parallel)
        for name in ("test_hanjuku_checkpoint_diagnostics.py", "test_hanjuku_resume_diagnostics.py"):
            with self.subTest(name=name):
                self.assertTrue((ROOT / "ops/vm_actions/tests" / name).is_file())
                self.assertNotIn(f"--ignore=ops/vm_actions/tests/{name}", parallel)

    def test_host_scan_files_are_isolated_from_xdist_and_run_once_in_a_parallel_job(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        parallel = text.split("VM action contracts (parallel)", 1)[1].split("Validate parent-owned operations brief", 1)[0]
        serial_job = text.split("host-scan-contracts:", 1)[1]
        for name in ("test_storage_reclaim.py", "test_storage_reclaim_critical_tmp.py"):
            with self.subTest(name=name):
                self.assertIn(f"--ignore=ops/vm_actions/tests/{name}", parallel)
                self.assertIn(f"ops/vm_actions/tests/{name}", serial_job)
        self.assertNotIn("--ignore=ops/vm_actions/tests/test_diagnostics.py", parallel)

    def test_discord_exclusions_follow_their_broad_includes(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        for event in ("pull_request", "push"):
            patterns = _event_paths(text, event)
            self.assertLess(
                patterns.index("containers/**"),
                patterns.index("!containers/discord-chat/**"),
            )
            self.assertLess(
                patterns.index("compose*.yml"),
                patterns.index("!compose.discord-chat*.yml"),
            )


if __name__ == "__main__":
    unittest.main()
