import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("brief_gateway_test", ROOT / "ops/vm_actions/gateway.py")
gw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gw)
brief = gw.ops_brief
SOURCE = "## 2026-09-22 — 最新の修正 Issue #123\nprivate body\n## 2026-09-21 — 配信復旧\n".encode()


class BriefGenerationTests(unittest.TestCase):
    def test_schema_one_rendering_preserves_installed_gateway_bytes(self):
        expected = ("# 直近の裏側の改修 (docich handoff.md から自動生成。手で編集しない)\n"
                    "- 最新の修正\n- 配信復旧\n").encode()
        for source in (brief.SOURCE_LEGACY, brief.SOURCE_TRACKED):
            with self.subTest(source=source):
                data = brief.build(SOURCE, source)
                self.assertEqual(brief.render(data), expected)
                self.assertEqual(brief.validate(data)["output_sha256"], brief.digest(expected))

    def clean_env(self):
        env = dict(os.environ)
        env.pop(brief.HANDOFF_ENV, None)
        return env

    def tracked_source_root(self, temp):
        root = Path(temp)
        script = root / "ops/vm_actions/ops_brief.py"
        script.parent.mkdir(parents=True)
        shutil.copyfile(ROOT / "ops/vm_actions/ops_brief.py", script)
        tracked = root / brief.SOURCE_TRACKED
        tracked.parent.mkdir(parents=True)
        tracked.write_bytes(SOURCE)
        return root, script, tracked

    def test_deterministic_public_projection_omits_body(self):
        data = brief.build(SOURCE)
        self.assertEqual(data, brief.build(SOURCE))
        self.assertNotIn(b"private body", data)
        self.assertEqual(brief.validate(data)["topics"], ["最新の修正", "配信復旧"])
        self.assertEqual(brief.validate(data)["source_sha256"], brief.digest(SOURCE))
        self.assertIn("- 最新の修正\n".encode(), brief.render(data))

    def test_body_only_change_invalidates_source_provenance(self):
        old, new = brief.build(SOURCE), brief.build(SOURCE + b"more private detail\n")
        self.assertNotEqual(old, new)
        self.assertEqual(brief.render(old), brief.render(new))

    def test_issue_pr_and_docich_identifiers_are_removed(self):
        for marker in ("PR #899", "pr-899", "Issue #899", "docich#899"):
            with self.subTest(marker=marker):
                data = brief.build(f"## 2026-09-22 — {marker} 配信復旧\n".encode())
                self.assertEqual(brief.validate(data)["topics"], ["配信復旧"])
        data = brief.build("## 2026-09-22 — PR #899等の対応\n".encode())
        self.assertEqual(brief.validate(data)["topics"], ["等の対応"])

    def test_bounded_topics_and_fenced_headings(self):
        source = "```md\n## fake\n```\n## " + "長" * 100 + "\n## second\n## third\n## fourth\n"
        topics = brief.validate(brief.build(source.encode()))["topics"]
        self.assertEqual(len(topics), 3)
        self.assertEqual(len(topics[0]), 70)
        self.assertEqual(topics[1:], ["second", "third"])

    def test_empty_invalid_and_tampered_artifacts_fail_closed(self):
        for source in (b"", b"no headings", b"\xff", b"x" * (brief.MAX_SOURCE + 1)):
            with self.subTest(source_size=len(source)), self.assertRaises((ValueError, UnicodeError)):
                brief.build(source)
        value = brief.validate(brief.build(SOURCE))
        for mutation in ({"topics": ["stale"]}, {"source": "games/soviet_now/handoff.md"},
                         {"schema": 2}, {"topics": ["line\ninjection"]}):
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                brief.validate(brief.encode({**value, **mutation}))

    def test_cli_detects_stale_missing_source_and_never_prints_content(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source, artifact = root / "handoff.md", root / "brief.json"
            source.write_bytes(SOURCE)
            base = [sys.executable, str(ROOT / "ops/vm_actions/ops_brief.py")]

            def run(op):
                result = subprocess.run(base + [op, "--handoff", str(source), "--artifact", str(artifact)],
                                        capture_output=True, text=True)
                self.assertNotIn("private body", result.stdout + result.stderr)
                self.assertNotIn("最新の修正", result.stdout + result.stderr)
                return result.returncode

            self.assertEqual(run("build"), 0)
            self.assertEqual(run("check-source"), 0)
            source.write_bytes(SOURCE + b"private changed\n")
            self.assertNotEqual(run("check-source"), 0)
            source.unlink()
            self.assertNotEqual(run("check-source"), 0)
            self.assertEqual(run("check-artifact"), 0)

    def test_repository_artifact_and_workflow_gate(self):
        artifact = brief.validate((ROOT / brief.ARTIFACT).read_bytes())
        self.assertEqual(artifact["source"], brief.SOURCE_TRACKED)
        self.assertTrue((ROOT / brief.SOURCE_TRACKED).is_file())
        result = subprocess.run(
            [sys.executable, str(ROOT / "ops/vm_actions/ops_brief.py"), "check-source"],
            env=self.clean_env(), capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

        workflow = (ROOT / ".github/workflows/vm-operations.yml").read_text()
        self.assertLess(workflow.index("Require parent operations brief gateway capability"),
                        workflow.index("Upload candidate to VM staging"))
        for capability in (brief.CAPABILITY, brief.CAPABILITY_TRACKED_SOURCE, gw.projection_io.CAPABILITY):
            self.assertIn(capability, workflow)
        self.assertIn("check-artifact --artifact candidate/" + brief.ARTIFACT, workflow)
        self.assertIn("/handoff.md", (ROOT / ".gitignore").read_text())
        self.assertIn("/handoff-archive/", (ROOT / ".gitignore").read_text())
        ops_ci = (ROOT / ".github/workflows/vm-operations-ci.yml").read_text()
        self.assertIn("ops_brief.py check-artifact", ops_ci)
        self.assertIn("ops_brief.py check-source", ops_ci)
        self.assertIn('"$source_dir/ops_brief.py"', (ROOT / "ops/vm_actions/install_vm_gateway.sh").read_text())
        self.assertIn('"$source_dir/projection_io.py"', (ROOT / "ops/vm_actions/install_vm_gateway.sh").read_text())
        self.assertNotIn('ab_gate_preflight', (ROOT / "ops/vm_actions/install_vm_gateway.sh").read_text().replace('rm -f /usr/local/libexec/azumag-vm-ops/ab_gate_preflight.py', ''))

    def test_explicit_shared_source_overrides_environment(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            shared = root / "shared" / "handoff.md"
            shared.parent.mkdir()
            shared.write_bytes(SOURCE)
            artifact = root / "brief.json"
            env = {**os.environ, brief.HANDOFF_ENV: str(root / "missing" / "handoff.md")}
            for op in ("build", "check-source"):
                result = subprocess.run(
                    [sys.executable, str(ROOT / "ops/vm_actions/ops_brief.py"), op,
                     "--handoff", str(shared), "--artifact", str(artifact)],
                    env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0)
                self.assertNotIn(str(shared), result.stdout + result.stderr)
                self.assertNotIn("private body", result.stdout + result.stderr)

    def test_legacy_shared_source_still_verifies_from_the_environment(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            shared = root / "shared" / "handoff.md"
            shared.parent.mkdir()
            shared.write_bytes(SOURCE)
            artifact = root / "brief.json"
            artifact.write_bytes(brief.build(SOURCE))
            env = {**os.environ, brief.HANDOFF_ENV: str(shared)}
            base = [sys.executable, str(ROOT / "ops/vm_actions/ops_brief.py")]
            result = subprocess.run(base + ["check-source", "--artifact", str(artifact)],
                                    env=env, cwd=root, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn(str(shared), result.stdout + result.stderr)
            self.assertNotIn("private body", result.stdout + result.stderr)

            shared.write_bytes(SOURCE + b"private changed\n")
            result = subprocess.run(base + ["check-source", "--artifact", str(artifact)],
                                    env=env, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("private changed", result.stdout + result.stderr)

    def test_default_build_no_longer_reads_any_private_source(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            script = root / "ops/vm_actions/ops_brief.py"
            script.parent.mkdir(parents=True)
            shutil.copyfile(ROOT / "ops/vm_actions/ops_brief.py", script)
            (root / "ops/runtime_context").mkdir(parents=True)
            shutil.copyfile(ROOT / brief.SOURCE_TRACKED, root / brief.SOURCE_TRACKED)
            env = {**os.environ, brief.HANDOFF_ENV: "unset/relative/path"}
            artifact = root / "brief.json"
            base = [sys.executable, str(script)]
            for op in ("build", "check-source"):
                result = subprocess.run(base + [op, "--artifact", str(artifact)],
                                        env=env, cwd=root, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(brief.validate(artifact.read_bytes())["source"], brief.SOURCE_TRACKED)

    def test_missing_shared_source_never_falls_back_to_checkout(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            script = root / "ops/vm_actions/ops_brief.py"
            script.parent.mkdir(parents=True)
            shutil.copyfile(ROOT / "ops/vm_actions/ops_brief.py", script)
            (root / "handoff.md").write_bytes(SOURCE)
            artifact = root / "brief.json"
            artifact.write_bytes(brief.build(SOURCE))
            before = artifact.read_bytes()
            env = dict(os.environ)
            env.pop(brief.HANDOFF_ENV, None)
            for configured in (None, "", str(root / "missing" / "handoff.md")):
                if configured is not None:
                    env[brief.HANDOFF_ENV] = configured
                for op in ("build", "check-source"):
                    with self.subTest(configured=configured, operation=op):
                        result = subprocess.run(
                            [sys.executable, str(script), op, "--artifact", str(artifact)],
                            env=env, cwd=root, capture_output=True, text=True)
                        self.assertNotEqual(result.returncode, 0)
                        self.assertEqual(artifact.read_bytes(), before)
                        self.assertNotIn("private body", result.stdout + result.stderr)
                        self.assertNotIn(str(root), result.stdout + result.stderr)

    def test_shared_source_requires_absolute_handoff_filename(self):
        for configured in ("handoff.md", "relative/handoff.md", "/shared/other.md"):
            with self.subTest(configured=configured), mock.patch.dict(
                    os.environ, {brief.HANDOFF_ENV: configured}), self.assertRaises(ValueError):
                brief.handoff_path(None)
        with mock.patch.dict(os.environ, {brief.HANDOFF_ENV: "/shared/handoff.md"}):
            for explicit in (Path("handoff.md"), Path("/shared/other.md")):
                with self.subTest(explicit=explicit), self.assertRaises(ValueError):
                    brief.handoff_path(explicit)

    def test_tracked_source_is_a_first_class_projection_input(self):
        with tempfile.TemporaryDirectory() as temp:
            root, script, tracked = self.tracked_source_root(temp)
            artifact = root / "brief.json"
            base = [sys.executable, str(script)]
            built = subprocess.run(base + ["build", "--source", str(tracked), "--artifact", str(artifact)],
                                   env=self.clean_env(), capture_output=True, text=True)
            self.assertEqual(built.returncode, 0)
            value = brief.validate(artifact.read_bytes())
            self.assertEqual(value["source"], brief.SOURCE_TRACKED)
            self.assertEqual(value["topics"], ["最新の修正", "配信復旧"])

            # The artifact's identity alone resolves the tracked file; no private
            # source or environment configuration is needed.
            checked = subprocess.run(base + ["check-source", "--artifact", str(artifact)],
                                     env=self.clean_env(), capture_output=True, text=True)
            self.assertEqual(checked.returncode, 0, checked.stderr)
            tracked.write_bytes(SOURCE + b"private changed\n")
            drifted = subprocess.run(base + ["check-source", "--artifact", str(artifact)],
                                     env=self.clean_env(), capture_output=True, text=True)
            self.assertNotEqual(drifted.returncode, 0)
            self.assertNotIn("private changed", drifted.stdout + drifted.stderr)

    def test_tracked_source_identity_mismatch_and_unknown_paths_fail_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            root, script, tracked = self.tracked_source_root(temp)
            artifact = root / "brief.json"
            artifact.write_bytes(brief.build(SOURCE, brief.SOURCE_TRACKED))
            other = root / "handoff.md"
            other.write_bytes(SOURCE)
            result = subprocess.run(
                [sys.executable, str(script), "check-source", "--source", str(other),
                 "--artifact", str(artifact)],
                env=self.clean_env(), capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(artifact.read_bytes(), brief.build(SOURCE, brief.SOURCE_TRACKED))

            tracked.unlink()
            missing = subprocess.run(
                [sys.executable, str(script), "check-source", "--artifact", str(artifact)],
                env=self.clean_env(), capture_output=True, text=True)
            self.assertNotEqual(missing.returncode, 0)

            with self.assertRaises(ValueError):
                brief.build(SOURCE, "ops/runtime_context/unknown.md")

    def test_artifact_operations_do_not_need_shared_source_configuration(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            artifact, output = root / "brief.json", root / "ops_brief.md"
            artifact.write_bytes(brief.build(SOURCE))
            base = [sys.executable, str(ROOT / "ops/vm_actions/ops_brief.py")]
            env = {**os.environ, brief.HANDOFF_ENV: "invalid/relative/path"}
            for op in ("check-artifact", "materialize"):
                args = [op, "--artifact", str(artifact)]
                if op == "materialize":
                    args += ["--output", str(output)]
                result = subprocess.run(base + args, env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0)
                self.assertNotIn("private body", result.stdout + result.stderr)
            self.assertEqual(output.read_bytes(), brief.render(artifact.read_bytes()))

    def test_configured_source_symlink_is_rejected_without_rewriting_artifact(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            target = root / "source.md"
            target.write_bytes(SOURCE)
            source = root / "handoff.md"
            source.symlink_to(target)
            artifact = root / "brief.json"
            artifact.write_bytes(brief.build(SOURCE))
            before = artifact.read_bytes()
            env = {**os.environ, brief.HANDOFF_ENV: str(source)}
            for op in ("build", "check-source"):
                result = subprocess.run(
                    [sys.executable, str(ROOT / "ops/vm_actions/ops_brief.py"), op,
                     "--source", str(source), "--artifact", str(artifact)],
                    env=env, capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(artifact.read_bytes(), before)
                self.assertNotIn(str(source), result.stdout + result.stderr)


class BriefDeploymentTests(unittest.TestCase):
    def setUp(self):
        # Local file:// submodule fixtures need the test-only Git protocol override.
        env_patch = mock.patch.dict(os.environ, {"VMOPS_TESTING": "1"})
        env_patch.start()
        self.addCleanup(env_patch.stop)
        self.addCleanup(os.umask, os.umask(0o022))
        temp = tempfile.TemporaryDirectory(prefix="vmops-brief-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root, self.sub, self.live = (self.base / name for name in ("parent", "sub", "live"))
        for path in (self.root, self.sub):
            path.mkdir()
            gw.git(path, "init", "-q")
            gw.git(path, "config", "user.name", "Test")
            gw.git(path, "config", "user.email", "test@example.invalid")
        (self.sub / "prompts").mkdir()
        self.legacy = b"# legacy\n- reviewed previous topic\n"
        (self.sub / brief.DESTINATION).write_bytes(self.legacy)
        (self.sub / "code.txt").write_text("before\n")
        self.sub_sha = self.commit(self.sub)
        gw.git(self.root, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(self.sub), brief.PROJECTION)
        self.baseline = self.commit(self.root)
        self.live.mkdir()
        (self.live / "prompts").mkdir()
        (self.live / brief.DESTINATION).write_bytes(self.legacy)
        (self.live / "code.txt").write_text("before\n")
        (self.live / "handoff.md").write_text("## stale VM handoff must never be read\n")
        self.cfg = {"state": str(self.base / "state"), "repos": {"docich": {
            "production": str(self.root), "mode": "git", "projections": {brief.PROJECTION: str(self.live)}}}}
        self.state_path = gw.current_file(self.cfg, "docich")
        gw.write_json(self.state_path, {"mode": "git", "sha": self.baseline})
        patcher = mock.patch.object(gw, "OWNED_SUBMODULES", {brief.PROJECTION: str(self.sub)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def commit(self, root):
        gw.git(root, "add", ".")
        gw.git(root, "commit", "-qm", "test")
        return gw.git(root, "rev-parse", "HEAD")

    def candidate(self, source=SOURCE, sub_change=False, remove=False):
        old = gw.git(self.root, "rev-parse", "HEAD")
        artifact = self.root / brief.ARTIFACT
        if remove:
            artifact.unlink()
        else:
            artifact.parent.mkdir(parents=True, exist_ok=True)
            artifact.write_bytes(brief.build(source))
        if sub_change:
            (self.sub / brief.DESTINATION).write_bytes(b"# stale submodule\n- wrong topic\n")
            (self.sub / "code.txt").write_text("after\n")
            new_sub = self.commit(self.sub)
            gw.git(self.root / brief.PROJECTION, "fetch", "-q", str(self.sub), new_sub)
            gw.git(self.root / brief.PROJECTION, "checkout", "-q", "--detach", new_sub)
        new = self.commit(self.root)
        bundle = gw.bundle_file(self.cfg, "docich", new)
        bundle.parent.mkdir(parents=True, exist_ok=True)
        gw.git(self.root, "bundle", "create", str(bundle), "HEAD")
        gw.git(self.root, "reset", "--hard", old)
        gw.sync_owned_submodules(self.root)
        return new

    def deploy(self, sha):
        return gw.deploy_git(self.cfg, "docich", sha)

    def test_parent_only_change_updates_live_and_provenance_without_submodule_commit(self):
        sha = self.candidate()
        self.assertEqual(self.deploy(sha)["status"], "deployed")
        self.assertEqual(gw.submodule_gitlink(self.root, brief.PROJECTION), self.sub_sha)
        self.assertEqual((self.live / brief.DESTINATION).read_bytes(), brief.render(brief.build(SOURCE)))
        self.assertEqual(gw.read_json(self.state_path)["ops_brief_source_sha256"], brief.digest(SOURCE))
        self.assertEqual(gw.status_result(self.cfg, "docich", "production", sha)["status"], "configured")
        self.assertIn("stale VM handoff", (self.live / "handoff.md").read_text())

    def test_submodule_brief_changes_cannot_overwrite_parent_projection(self):
        self.deploy(self.candidate(sub_change=True))
        self.assertEqual((self.live / "code.txt").read_text(), "after\n")
        self.assertEqual((self.live / brief.DESTINATION).read_bytes(), brief.render(brief.build(SOURCE)))

    def test_subsequent_parent_only_change_updates_brief(self):
        self.deploy(self.candidate())
        source = b"## next topic\n"
        self.deploy(self.candidate(source))
        self.assertEqual((self.live / brief.DESTINATION).read_bytes(), brief.render(brief.build(source)))
        self.assertEqual(gw.submodule_gitlink(self.root, brief.PROJECTION), self.sub_sha)

    def test_body_only_change_updates_provenance_and_same_commit_is_retryable(self):
        self.deploy(self.candidate())
        source = SOURCE + b"private body changed\n"
        sha = self.candidate(source)
        self.deploy(sha)
        self.deploy(sha)
        self.assertEqual(gw.read_json(self.state_path)["ops_brief_source_sha256"], brief.digest(source))
        self.assertEqual((self.live / brief.DESTINATION).read_bytes(), brief.render(brief.build(SOURCE)))

    def test_diagnostics_health_is_fixed_vocabulary_and_excludes_legacy_copy(self):
        self.assertEqual(gw._ops_brief_health(self.cfg, "docich", self.baseline), "unmanaged")
        sha = self.candidate(sub_change=True)
        self.deploy(sha)
        self.assertEqual(gw._ops_brief_health(self.cfg, "docich", sha), "matched")
        review = gw._projection_review(self.cfg, "docich", self.root, sha)
        self.assertNotIn(brief.DESTINATION, json.dumps(review))
        (self.live / brief.DESTINATION).write_bytes(self.legacy)
        self.assertEqual(gw._ops_brief_health(self.cfg, "docich", sha), "drift")
        self.assertEqual(gw._ops_brief_health(self.cfg, "docich", None), "unknown")

    def test_malformed_candidate_and_missing_mapping_refuse_deploy(self):
        artifact = self.root / brief.ARTIFACT
        artifact.parent.mkdir(parents=True)
        artifact.write_bytes(b"{}")
        bad_sha = self.commit(self.root)
        gw.git(self.root, "reset", "--hard", self.baseline)
        with self.assertRaises(ValueError):
            gw._plan_projections(self.cfg, "docich", self.root, self.baseline, bad_sha)
        sha = self.candidate()
        self.cfg["repos"]["docich"]["projections"] = {}
        with self.assertRaisesRegex(ValueError, "managed projection missing"):
            self.deploy(sha)

    def test_diagnostics_reports_stale_projection_as_warn_without_content(self):
        collector = self.root / "ops/vm_actions/collect_diagnostics.py"
        collector.parent.mkdir(parents=True)
        collector.write_text('print(\'{"status":"ok"}\')\n')
        self.baseline = self.commit(self.root)
        gw.write_json(self.state_path, {"mode": "git", "sha": self.baseline})
        sha = self.candidate()
        self.deploy(sha)
        healthy = gw.diagnostics_result(self.cfg, "docich", "production", sha)["diagnostics"]
        self.assertEqual(healthy["ops_brief_projection"], {"status": "matched"})
        (self.live / brief.DESTINATION).write_bytes(b"PRIVATE_RUNTIME_TEXT")
        stale = gw.diagnostics_result(self.cfg, "docich", "production", sha)["diagnostics"]
        self.assertEqual(stale["status"], "warn")
        self.assertEqual(stale["ops_brief_projection"], {"status": "drift"})
        for hidden in ("PRIVATE_RUNTIME_TEXT", "private body", brief.digest(SOURCE), "最新の修正"):
            self.assertNotIn(hidden, json.dumps(stale, ensure_ascii=False))

    def prepare_diagnostics(self):
        collector = self.root / "ops/vm_actions/collect_diagnostics.py"
        collector.parent.mkdir(parents=True)
        collector.write_text('print(\'{"status":"ok"}\')\n')
        self.baseline = self.commit(self.root)
        gw.write_json(self.state_path, {"mode": "git", "sha": self.baseline})
        sha = self.candidate()
        self.deploy(sha)
        return sha

    def assert_unknown_diagnostics_warn(self, sha):
        data = gw.diagnostics_result(self.cfg, "docich", "production", sha)["diagnostics"]
        self.assertEqual(data["ops_brief_projection"], {"status": "unknown"})
        self.assertEqual(data["status"], "warn")
        self.assertNotIn("private body", json.dumps(data))

    def test_unknown_malformed_artifact_warns(self):
        self.prepare_diagnostics()
        (self.root / brief.ARTIFACT).write_bytes(b"{}")
        sha = self.commit(self.root)
        gw.write_json(self.state_path, {"mode": "git", "sha": sha})
        self.assert_unknown_diagnostics_warn(sha)

    def test_unknown_missing_mapping_warns(self):
        sha = self.prepare_diagnostics()
        self.cfg["repos"]["docich"]["projections"] = {}
        self.assertEqual(gw._ops_brief_health(self.cfg, "docich", sha), "unknown")
        self.assert_unknown_diagnostics_warn(sha)
        report = gw.diagnostics_result(self.cfg, "docich", "production", sha)["diagnostics"]
        self.assertEqual(report["collection"], {"status": "unavailable", "reason": "projection_missing"})
        self.assertNotIn("workers", report)

    def test_unknown_symlink_and_dangling_symlink_warn(self):
        sha = self.prepare_diagnostics()
        output = self.live / brief.DESTINATION
        for target in (self.live / "handoff.md", self.live / "missing"):
            with self.subTest(target=target.name):
                output.unlink()
                output.symlink_to(target)
                self.assert_unknown_diagnostics_warn(sha)

    def test_unknown_projection_directory_symlink_warns(self):
        sha = self.prepare_diagnostics()
        prompts = self.live / "prompts"
        prompts.rename(self.live / "saved-prompts")
        prompts.symlink_to(self.live / "saved-prompts", target_is_directory=True)
        self.assert_unknown_diagnostics_warn(sha)

    def test_concurrent_edit_during_failure_is_preserved(self):
        sha = self.candidate()
        original = gw.write_json

        def fail_final(path, value):
            if value.get("sha") == sha and "deployment_intent" not in value:
                (self.live / brief.DESTINATION).write_bytes(b"concurrent operator edit")
                raise OSError("simulated failure")
            original(path, value)

        with mock.patch.object(gw, "write_json", side_effect=fail_final):
            with self.assertRaisesRegex(ValueError, "rollback incomplete"):
                self.deploy(sha)
        self.assertEqual((self.live / brief.DESTINATION).read_bytes(), b"concurrent operator edit")
        self.assertTrue(gw.read_json(self.state_path)["deployment_intent"]["recovery_required"])

    def test_unknown_legacy_drift_is_preserved_and_converged(self):
        sha = self.candidate()
        (self.live / brief.DESTINATION).write_bytes(b"unknown operator edit")
        drift = self.deploy(sha)["drift_preserved"]
        self.assertEqual(drift["count"], 1)
        saved = gw.state_root(self.cfg) / "drift-preserved" / drift["id"] / "0000.bin"
        self.assertEqual(saved.read_bytes(), b"unknown operator edit")
        self.assertEqual((self.live / brief.DESTINATION).read_bytes(), brief.render(brief.build(SOURCE)))

    def test_missing_live_and_stale_live_report_drift_until_redeployed(self):
        sha = self.candidate()
        self.deploy(sha)
        for content in (self.legacy, None):
            if content is None:
                (self.live / brief.DESTINATION).unlink()
            else:
                (self.live / brief.DESTINATION).write_bytes(content)
            self.assertEqual(gw.status_result(self.cfg, "docich", "production", sha)["status"], "drift")
            self.assertEqual(self.deploy(sha)["drift_preserved"]["count"], 1)
            self.assertEqual(gw.status_result(self.cfg, "docich", "production", sha)["status"], "configured")

    def test_state_commit_failure_rolls_back_projection_and_parent(self):
        sha = self.candidate()
        original = gw.write_json

        def fail_final(path, value):
            if value.get("sha") == sha and "deployment_intent" not in value:
                raise OSError("simulated final state failure")
            original(path, value)

        with mock.patch.object(gw, "write_json", side_effect=fail_final):
            with self.assertRaises(OSError):
                self.deploy(sha)
        self.assertEqual(gw.read_json(self.state_path)["sha"], self.baseline)
        self.assertEqual((self.live / brief.DESTINATION).read_bytes(), self.legacy)

    def test_removing_parent_artifact_cannot_reactivate_stale_submodule_brief(self):
        self.deploy(self.candidate())
        sha = self.candidate(remove=True)
        with self.assertRaisesRegex(ValueError, "artifact removal refused"):
            self.deploy(sha)

    def test_bootstrap_and_rebaseline_do_not_adopt_stale_brief(self):
        sha = self.candidate()
        gw.git(self.root, "reset", "--hard", sha)
        with self.assertRaisesRegex(ValueError, "ops brief projection drift"):
            gw.rebaseline_git(self.cfg, "docich", sha)
        self.state_path.unlink()
        with self.assertRaisesRegex(ValueError, "ops brief projection drift"):
            gw.bootstrap_git(self.cfg, "docich", sha)

    def test_symlink_destination_is_rejected(self):
        sha = self.candidate()
        output = self.live / brief.DESTINATION
        output.unlink()
        output.symlink_to(self.live / "handoff.md")
        with self.assertRaises(ValueError):
            self.deploy(sha)
        self.assertTrue(output.is_symlink())


if __name__ == "__main__":
    unittest.main()
