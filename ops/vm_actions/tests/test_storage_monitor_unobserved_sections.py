"""A diagnostics section shed by the size budget is neither an alert nor a recovery."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github/workflows/vm-storage-monitor.yml"
SPEC = importlib.util.spec_from_file_location(
    "collect_diagnostics", ROOT / "ops/vm_actions/collect_diagnostics.py")
collector = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(collector)

OMITTED = {"status": "output_omitted", "reason": "hard_ceiling"}
OAUTH = (("Twitch", "twitch_oauth"), ("Kick", "kick_oauth"))


def step(name):
    text = WORKFLOW.read_text(encoding="utf-8")
    return text.split(f"- name: {name}\n", 1)[1].split("\n      - name: ", 1)[0]


def assess(name, diagnostics):
    """Run one Assess step against ``diagnostics`` (None: no file) and parse its outputs."""
    script = textwrap.dedent(step(name).split("        run: |\n", 1)[1])
    with tempfile.TemporaryDirectory() as raw:
        output = Path(raw) / "output"
        output.touch()
        if diagnostics is not None:
            (Path(raw) / "runtime-diagnostics.json").write_text(
                json.dumps({"diagnostics": diagnostics}), encoding="utf-8")
        subprocess.run(
            ["bash", "-e", "-c", script], cwd=ROOT, check=True, timeout=30,
            env={**os.environ, "RUNNER_TEMP": raw, "GITHUB_OUTPUT": str(output)})
        return dict(line.split("=", 1) for line in output.read_text().splitlines())


class UnobservedSectionTests(unittest.TestCase):
    def test_unobserved_oauth_leaves_alerts_unchanged(self):
        for label, key in OAUTH:
            for diagnostics in (None, {}, {key: OMITTED}, {key: {"status": "unknown"}},
                                {key: {"status": None}}):
                with self.subTest(key=key, diagnostics=diagnostics):
                    outputs = assess(f"Assess {label} OAuth", diagnostics)
                    self.assertEqual((outputs["available"], outputs["alert"]), ("0", "0"))

    def test_observed_oauth_opens_or_closes_alerts(self):
        for label, key in OAUTH:
            for status, alert in (("ok", "0"), ("not_configured", "0"),
                                  ("reauth_required", "1"), ("refresh_token_missing", "1")):
                with self.subTest(key=key, status=status):
                    outputs = assess(f"Assess {label} OAuth", {key: {"status": status}})
                    self.assertEqual(
                        (outputs["available"], outputs["alert"], outputs["status"]),
                        ("1", alert, status))

    def test_omitted_drift_is_not_reported_as_recovered(self):
        self.assertEqual(
            assess("Assess tracked drift", {"tracked_drift": OMITTED})["available"], "0")
        for detected in (0, 1):
            with self.subTest(detected=detected):
                outputs = assess("Assess tracked drift",
                                 {"tracked_drift": {"drift_detected": detected}})
                self.assertEqual((outputs["available"], outputs["drift_detected"]),
                                 ("1", str(detected)))

    def test_issue_updates_require_an_observation(self):
        for name, step_id in (("Twitch OAuth", "twitch_oauth"), ("Kick OAuth", "kick_oauth"),
                              ("tracked drift", "drift")):
            with self.subTest(name=name):
                self.assertIn(f"if: ${{{{ steps.{step_id}.outputs.available == '1' }}}}",
                              step(f"Update deduplicated {name} alert"))


class MonitoredSectionBudgetTests(unittest.TestCase):
    def test_monitored_sections_survive_the_hard_ceiling(self):
        monitored = {
            "twitch_oauth": {"status": "reauth_required", "missing_scopes": []},
            "kick_oauth": {"status": "not_configured", "missing_scopes": []},
            "tracked_drift": {"drift_detected": 1, "scan_complete": 1},
        }
        payload = {
            "status": "ok", "meta": {"generated_at": 1},
            "ai": {"recent_events": [], "recent_events_omitted": False,
                   "anomalous_components": {}},
            "workers": {"details": {}}, "queues": {},
            "nethack_history": {
                "daily": {"records": [], "omitted_records": 0, "output_omitted": False},
                "completed_runs": {"records": [], "omitted_records": 0,
                                   "output_omitted": False}},
            "nethack_xlog": {}, "soren91_drop_profile": {"profileStatus": "unavailable"},
            "storage_breakdown": {}, "host_metrics": {}, "hanjuku_tactical": {},
            "corners": {}, "prediction": {},
            # Alone above the ceiling, so the fallback sheds everything it may.
            "lawsim": {"evidence": "x" * collector.HARD_JSON_BYTES},
            "sheddable": {"detail": "y" * 400},
            **monitored,
        }
        rendered = json.loads(collector._diagnostics_budget(payload))
        self.assertEqual(rendered["sheddable"]["status"], "output_omitted")
        for key, value in monitored.items():
            self.assertEqual(rendered[key], value)


if __name__ == "__main__":
    unittest.main()
