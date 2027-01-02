import ast
from pathlib import Path
import unittest
import importlib.util


ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github/workflows/vm-diagnostics-headroom-monitor.yml"
HELPER = ROOT / "ops/vm_actions/diagnostics_headroom.py"
COLLECTOR = ROOT / "ops/vm_actions/collect_diagnostics.py"
GATEWAY = ROOT / "ops/vm_actions/gateway.py"
REGISTRY = ROOT / "ops/vm_actions/runtime_registry.py"
_SPEC = importlib.util.spec_from_file_location("diagnostics_headroom", HELPER)
_HEADROOM = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_HEADROOM)


class DiagnosticsHeadroomMonitorContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW.read_text(encoding="utf-8")

    def test_runs_periodically_on_protected_main(self):
        self.assertIn("cron: '37 * * * *'", self.text)
        self.assertIn("github.ref_protected == true", self.text)
        self.assertIn("environment: vm-operations", self.text)

    def test_successful_deploy_completion_reprobes_the_exact_deployed_sha(self):
        self.assertIn("workflow_run:", self.text)
        self.assertIn('workflows: ["VM operations"]', self.text)
        self.assertIn("types: [completed]", self.text)
        self.assertIn("github.event_name == 'workflow_run'", self.text)
        self.assertIn("github.event.workflow_run.conclusion == 'success'", self.text)
        self.assertIn("github.event.workflow_run.event == 'push'", self.text)
        self.assertIn("github.event.workflow_run.head_branch == 'main'", self.text)
        self.assertIn("github.event.workflow_run.head_repository.full_name == github.repository", self.text)
        expr = "${{ github.event_name == 'workflow_run' && github.event.workflow_run.head_sha || 'main' }}"
        self.assertIn(f"ref: {expr}", self.text)

    def test_uses_reviewed_gateway_cap_and_warns_before_exhaustion(self):
        self.assertIn("gateway.DIAGNOSTICS_JSON_MAX", self.text)
        self.assertIn("WARN_PERCENT: '80'", self.text)
        self.assertIn("percent >= warn", self.text)

    def test_alerts_when_the_drop_cascade_hides_saturation(self):
        # #8446: the cascade pins the byte usage just under WARN_PERCENT.
        self.assertIn("WARN_SHED_SECTIONS: '30'", self.text)
        self.assertIn("or len(shed) >= int(sys.argv[3])", self.text)
        self.assertIn("- shed_sections: ${SHED_COUNT} (${SHED_SECTIONS:-none})", self.text)

    def test_alert_includes_the_validated_section_breakdown(self):
        self.assertIn("SECTION_BYTES_SUMMARY: ${{ steps.diagnostics.outputs.section_bytes_summary }}", self.text)
        self.assertGreaterEqual(self.text.count("- section_bytes: ${SECTION_BYTES_SUMMARY:-unavailable}"), 2)
        self.assertIn("summarize_section_bytes", self.text)
        self.assertIn("validated section names with byte counts", self.text)

    def test_alert_is_deduplicated_and_recovers(self):
        title = "[VM diagnostics] availability/headroom alert"
        self.assertGreaterEqual(self.text.count(title), 2)
        self.assertIn("gh issue edit", self.text)
        self.assertIn("gh issue close", self.text)
        self.assertIn("gh issue create", self.text)

    def test_raw_diagnostics_and_stderr_are_not_published(self):
        self.assertIn('2>"$err"', self.text)
        self.assertNotIn('cat "$RUNNER_TEMP/diagnostics-headroom.json"', self.text)
        self.assertNotIn('cat "$RUNNER_TEMP/diagnostics-headroom.err"', self.text)
        self.assertIn("Section values, raw diagnostics, stderr, paths, credentials, and command output are never published", self.text)


class DiagnosticsHeadroomSummaryTest(unittest.TestCase):
    def test_reports_all_sections_within_the_32_section_bound(self):
        bad_key = "bad" + chr(10) + "::error::inject"
        diagnostics = {
            "corners": "c" * 10558,
            "workers": "w" * 4000,
            bad_key: "b" * 2000,
            "ai": "a" * 1200,
            "markets": "m" * 1000,
            "orders": "o" * 900,
            "storage_breakdown": "s" * 800,
            "host_metrics": "h" * 700,
            "hanjuku_tactical": "t" * 600,
            "prediction": "p" * 500,
            "nethack_history": "n" * 400,
            "miscellaneous": "z" * 300,
            # The collector's embedded map must never be treated as a section.
            "meta": {"section_bytes": {
                "top": {"collector_only": 999999},
                "others": 1,
                "total": 2,
            }},
        }
        compact, lines = _HEADROOM.summarize_section_bytes({"diagnostics": diagnostics})
        for name in (
            "corners", "workers", "ai", "markets", "orders",
            "storage_breakdown", "host_metrics", "hanjuku_tactical",
            "prediction", "nethack_history", "miscellaneous", "meta",
        ):
            self.assertIn(f"{name}=", compact)
        self.assertIn("?=", compact)
        self.assertNotIn("collector_only", compact)
        self.assertNotIn("inject", compact)
        self.assertNotIn("cccc", compact)
        self.assertNotIn("wwww", compact)
        self.assertIn("others=0B", compact)
        self.assertIn("omitted=0", compact)
        self.assertIn("total=", compact)
        section_rows = [
            line for line in lines
            if line.startswith("  - ")
            and not line.startswith("  - others:")
            and not line.startswith("  - omitted_sections:")
            and not line.startswith("  - total:")
        ]
        self.assertEqual(len(section_rows), len(diagnostics))

    def test_section_output_is_capped_and_reports_omitted_count(self):
        diagnostics = {
            f"section_{index:02d}": "x" * (40 - index)
            for index in range(36)
        }
        compact, lines = _HEADROOM.summarize_section_bytes({"diagnostics": diagnostics})
        self.assertIn("section_00=", compact)
        self.assertIn("section_31=", compact)
        self.assertNotIn("section_32=", compact)
        self.assertIn("omitted=4", compact)
        self.assertIn("others=", compact)
        section_rows = [
            line for line in lines
            if line.startswith("  - section_")
        ]
        self.assertEqual(len(section_rows), 32)

    def test_shed_sections_counts_only_hard_ceiling_drops(self):
        omitted = {"status": "output_omitted", "reason": "hard_ceiling"}
        self.assertEqual(_HEADROOM.shed_sections({"diagnostics": {
            "workers": omitted,
            "corners": {**omitted, "game_switch": {"present": True}},
            "bad\nname": omitted,
            "stream_title_attempts": {"status": "output_omitted",
                                      "reason": "headroom_compact"},
            "storage_breakdown": {"version": 2, "detail_omitted": "hard_ceiling"},
            "ai": {"attempts_15m": 1}, "status": "ok",
        }}), ["?", "corners", "workers"])
        for document in (None, {}, {"diagnostics": None}, {"diagnostics": []}):
            with self.subTest(document=document):
                self.assertEqual(_HEADROOM.shed_sections(document), [])

    def test_unserializable_section_is_zeroed(self):
        compact, _ = _HEADROOM.summarize_section_bytes({
            "diagnostics": {"broken": object(), "valid": "ok"}
        })
        self.assertIn("broken=0B", compact)
        self.assertIn("valid=", compact)

    def test_missing_or_malformed_diagnostics_are_unavailable(self):
        for document in ({}, {"diagnostics": None}, {"diagnostics": []}):
            with self.subTest(document=document):
                compact, lines = _HEADROOM.summarize_section_bytes(document)
                self.assertEqual(compact, "unavailable")
                self.assertIn("unavailable", lines[0])


def _eval_const(node):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Tuple):
        return tuple(_eval_const(item) for item in node.elts)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mult):
        return _eval_const(node.left) * _eval_const(node.right)
    raise AssertionError(f"Unsupported constant AST node: {ast.dump(node)}")


def _module_constants(path, names):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = {}
    for node in tree.body:
        if (isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id in names):
            found[node.targets[0].id] = _eval_const(node.value)
    return found


def _collector_main_payload_keys():
    tree = ast.parse(COLLECTOR.read_text(encoding="utf-8"))
    main = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "main"
    )
    key_sets = []
    for node in ast.walk(main):
        if (isinstance(node, ast.Assign)
                and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id == "payload"
                and isinstance(node.value, ast.Dict)):
            keys = {
                key.value for key in node.value.keys
                if isinstance(key, ast.Constant) and isinstance(key.value, str)
            }
            key_sets.append(keys)
    return max(key_sets, key=len)


class DiagnosticsEnvelopeBudgetInvariantTest(unittest.TestCase):
    """Contract checks for the #3328 per-section envelope budget design."""

    def test_budget_caps_preserve_strict_band_ordering_and_gateway_margin(self):
        reg = _module_constants(REGISTRY, {"MAX_JSON_BYTES"})
        col = _module_constants(COLLECTOR, {
            "HEADROOM_COMPACT_BYTES",
            "HARD_JSON_BYTES",
            "HEADROOM_HOST_SAMPLES",
            "SYS_TMP_EXTENSION_KEEP",
            "_SECTION_BYTES_TOP_N",
        })
        gw = _module_constants(GATEWAY, {
            "DIAGNOSTICS_STDOUT_MAX",
            "DIAGNOSTICS_JSON_MAX",
        })
        warn_bytes = (gw["DIAGNOSTICS_JSON_MAX"] * 80) // 100

        self.assertEqual(gw["DIAGNOSTICS_STDOUT_MAX"], gw["DIAGNOSTICS_JSON_MAX"])
        self.assertLess(reg["MAX_JSON_BYTES"], col["HEADROOM_COMPACT_BYTES"])
        self.assertLess(col["HEADROOM_COMPACT_BYTES"], warn_bytes)
        self.assertLess(warn_bytes, col["HARD_JSON_BYTES"])
        self.assertLess(col["HARD_JSON_BYTES"], gw["DIAGNOSTICS_JSON_MAX"])
        # Reserve at least 8 KiB for gateway-appended sections and re-serialization.
        self.assertGreaterEqual(
            gw["DIAGNOSTICS_JSON_MAX"] - col["HARD_JSON_BYTES"], 8192
        )
        self.assertGreater(col["HEADROOM_HOST_SAMPLES"], 0)
        self.assertGreater(col["SYS_TMP_EXTENSION_KEEP"], 0)
        self.assertGreater(col["_SECTION_BYTES_TOP_N"], 0)

    def test_section_tiers_are_disjoint_and_backed_by_collector_payload(self):
        col = _module_constants(COLLECTOR, {
            "_HARD_KEEP",
            "_HARD_DROP_ORDER",
            "HEADROOM_AUX_SECTIONS",
        })
        payload_keys = _collector_main_payload_keys()

        hard_keep = set(col["_HARD_KEEP"])
        hard_drop = set(col["_HARD_DROP_ORDER"])
        aux = set(col["HEADROOM_AUX_SECTIONS"])

        self.assertTrue(hard_keep.isdisjoint(hard_drop))
        self.assertTrue(hard_keep.isdisjoint(aux))
        self.assertTrue(hard_keep.issubset(payload_keys))
        self.assertTrue(hard_drop.issubset(payload_keys))
        self.assertTrue(aux.issubset(payload_keys))
        self.assertIn("meta", hard_keep)
        self.assertIn("severity_triggers", hard_keep)
        self.assertIn("opencode_retention", hard_keep)
        self.assertIn("opencode_session_file", hard_keep)
        # vm-storage-monitor.yml opens and closes alerts from these (#8440, #8441).
        self.assertLessEqual({"twitch_oauth", "kick_oauth", "tracked_drift"}, hard_keep)
        self.assertEqual(col["_HARD_DROP_ORDER"][0], "corners")
        self.assertEqual(col["_HARD_DROP_ORDER"][-1], "host_metrics")


if __name__ == "__main__":
    unittest.main()
