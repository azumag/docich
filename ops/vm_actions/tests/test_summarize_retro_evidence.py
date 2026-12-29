import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "ops" / "vm_actions" / "summarize_retro_evidence.py"


def load_module():
    spec = importlib.util.spec_from_file_location("summarize_retro_evidence", str(SCRIPT))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RetroEvidenceSummaryTests(unittest.TestCase):
    def setUp(self):
        self.mod = load_module()

    def payload(self):
        return {
            "diagnostics": {
                "retro_scores": {
                    "games": {
                        "ninvaders": {
                            "present": True,
                            "readable": True,
                            "records": 97,
                            "age_sec": 124,
                            "max_same_score_run": 1,
                            "last": [
                                {"score": 13250},
                                {"score": 13900},
                            ],
                        },
                        "moon-buggy": {
                            "present": True,
                            "readable": True,
                            "records": 64,
                            "age_sec": 3600,
                            "max_same_score_run": 3,
                            "last": [{"score": 16}, {"score": "bad"}, {"score": 25}],
                        },
                    },
                },
                "rotation_evidence": {
                    "improvements": {
                        "ninvaders": {
                            "present": True,
                            "readable": True,
                            "status": "promoted",
                            "reason_code": "policy-promoted",
                            "phase": "eval",
                        },
                        "moon-buggy": {
                            "present": True,
                            "readable": True,
                            "status": "ab-staged",
                            "reason_code": "ab-pending",
                            "phase": "state",
                        },
                    },
                    "moon_buggy_ab": {
                        "present": True,
                        "readable": True,
                        "status": "completed",
                        "matches": 4,
                        "winner": "B",
                        "baseline_mean": 18.5,
                        "candidate_mean": 25.25,
                    },
                },
            }
        }

    def test_projects_fixed_scores_improvement_and_ab_summary(self):
        summary = self.mod.summarize_retro_evidence(self.payload())
        self.assertIn("retro_evidence_available=1", summary)
        self.assertIn(
            "retro_score game=ninvaders present=1 readable=1 records=97 age_sec=124 same_run=1 last=13250,13900",
            summary,
        )
        self.assertIn(
            "retro_improve game=ninvaders present=1 readable=1 status=promoted reason=policy-promoted phase=eval",
            summary,
        )
        self.assertIn(
            "retro_moon_ab present=1 readable=1 status=completed matches=4 winner=B baseline_mean=18.5 candidate_mean=25.25",
            summary,
        )

    def test_nested_corner_shape_still_reads_as_legacy_fallback(self):
        payload = self.payload()
        diagnostics = payload["diagnostics"]
        diagnostics["corners"] = {
            "retro_scores": diagnostics.pop("retro_scores"),
            "rotation_evidence": diagnostics.pop("rotation_evidence"),
        }
        summary = self.mod.summarize_retro_evidence(payload)
        self.assertIn("retro_evidence_available=1", summary)
        self.assertIn("retro_score game=ninvaders present=1 readable=1 records=97", summary)

    def test_missing_data_is_compact_and_nonzero_exit_free_shape(self):
        self.assertEqual(self.mod.summarize_retro_evidence({}), "retro_evidence_available=0")
        summary = self.mod.summarize_retro_evidence({"diagnostics": {}})
        self.assertIn("retro_score game=ninvaders present=0 readable=0 records=-1", summary)
        self.assertIn("retro_improve game=ninvaders present=0 readable=0 status=unknown reason=unknown phase=unknown", summary)

    def test_dynamic_or_unbounded_values_never_pass_through(self):
        payload = self.payload()
        rotation = payload["diagnostics"]["rotation_evidence"]
        rotation["improvements"]["ninvaders"].update(
            status="SECRET_STATUS", reason_code="SECRET_REASON", phase="SECRET_PHASE"
        )
        scores = payload["diagnostics"]["retro_scores"]["games"]
        scores["ninvaders"]["last"] = [{"score": -1}, {"score": 10**10}, {"score": 42}]
        scores["ninvaders"]["records"] = "97"
        rotation["moon_buggy_ab"]["status"] = "SECRET_AB"
        summary = self.mod.summarize_retro_evidence(payload)
        self.assertNotIn("SECRET", summary)
        self.assertIn("status=unknown reason=unknown phase=unknown", summary)
        self.assertIn("records=-1", summary)
        self.assertIn("last=42", summary)
        self.assertIn("retro_moon_ab present=1 readable=1 status=unknown", summary)


if __name__ == "__main__":
    unittest.main()
