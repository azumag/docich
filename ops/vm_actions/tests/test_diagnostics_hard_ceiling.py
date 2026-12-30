"""Hard-ceiling guarantee for the diagnostics envelope (#2533).

The collector's last-resort reductions used to be best-effort: a payload that
was still over ``HARD_JSON_BYTES`` after all of them was returned unchanged, and
the gateway then rejected the whole diagnostics operation closed. These checks
run under the parallel pytest step in ``vm-operations-ci``, so the guarantee
is exercised on every PR that touches ``ops/**``.
"""
import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
COLLECTOR = ROOT / "ops" / "vm_actions" / "collect_diagnostics.py"

# The gateway adds its own metadata (bundle_storage, projection review, ops
# brief projection) on top of the collector's envelope. Production measured
# +465 B; the allowance is deliberately generous so that future metadata growth
# does not silently invert the two caps (#2533).
GATEWAY_METADATA_ALLOWANCE = 4096


def load_collector():
    spec = importlib.util.spec_from_file_location("collect_diagnostics", str(COLLECTOR))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_gateway():
    spec = importlib.util.spec_from_file_location(
        "gateway", str(ROOT / "ops" / "vm_actions" / "gateway.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def production_scale_payload(**overrides):
    """An envelope whose corner projections alone exceed the hard ceiling."""
    payload = {
        "ai": {"recent_events": [], "recent_events_omitted": True,
               "anomalous_components": {}},
        "workers": {"details": {}},
        "nethack_history": {"daily": {"records": [], "omitted_records": 0,
                                       "output_omitted": False},
                            "completed_runs": {"records": [], "omitted_records": 0,
                                               "output_omitted": False}},
        "soren91_drop_profile": {"profileStatus": "unavailable", "groups": [],
                                 "games": [], "slowest": []},
        "corners": {
            "retro_corner": {"scene_narration": {"status": "ok"}},
            "rotation_evidence": {"corners": [
                {"corner": f"corner-{index}", "detail": "x" * 64}
                for index in range(700)
            ]},
        },
    }
    payload.update(overrides)
    return payload


class HardCeilingTests(unittest.TestCase):

    def setUp(self):
        self.module = load_collector()

    def _assert_bounded(self, payload):
        before = len(json.dumps(payload, sort_keys=True,
                                ensure_ascii=False).encode("utf-8"))
        self.assertGreater(before, self.module.HARD_JSON_BYTES)
        text = self.module._diagnostics_budget(payload)
        self.assertLessEqual(len(text.encode("utf-8")), self.module.HARD_JSON_BYTES)
        return payload

    def test_corner_projections_are_dropped_instead_of_failing_the_gateway(self):
        payload = self._assert_bounded(production_scale_payload())
        # #2884: the heaviest entry yields to a marked skeleton first, so the
        # rest of the section stays observable; the whole-section marker only
        # appears when even every skeleton cannot fit.
        corners = payload["corners"]
        self.assertNotEqual(corners.get("status"), "output_omitted")
        stub = corners["rotation_evidence"]
        self.assertEqual(stub["output_omitted"], "hard_ceiling")
        self.assertGreater(stub["omitted_bytes"], 40 * 1024)
        self.assertEqual(corners["retro_corner"]["scene_narration"]["status"],
                         "output_omitted")

    def test_largest_remaining_section_is_the_fallback(self):
        # The ordered drop names the sections that normally carry the weight. A
        # payload whose heavy block is not in that order must still be bounded,
        # so the fallback drops the largest remaining top-level section and
        # keeps ``meta`` (the deployed SHA and collection status).
        payload = self._assert_bounded(production_scale_payload(
            corners=None,
            storage_artifacts={"artifacts": [
                {"name": f"artifact-{index}", "detail": "x" * 64}
                for index in range(700)
            ]},
        ))
        self.assertEqual(payload["storage_artifacts"]["status"], "output_omitted")

    def test_the_cheapest_evidence_yields_before_the_corner_projections(self):
        # The guarantee must not be a blunt instrument: the reviewed cascade
        # yields the cheapest evidence first, and the corner projections are the
        # largest block, so they are the last thing to go. Build an envelope
        # just over the ceiling -- dropping retro_scores alone brings it back
        # under, so the corner projections have to survive.
        payload = production_scale_payload(
            corners={
                "retro_corner": {"scene_narration": {"status": "ok"}},
                "rotation_evidence": {"corners": [
                    {"corner": f"corner-{index}", "detail": "x" * 64}
                    for index in range(520)
                ]},
                "retro_scores": {"games": {"bastet": {"records": [
                    {"score": index, "detail": "x" * 64} for index in range(40)
                ]}}},
            },
        )
        before = len(json.dumps(payload, sort_keys=True,
                                ensure_ascii=False).encode("utf-8"))
        self.assertGreater(before, self.module.HARD_JSON_BYTES)
        text = self.module._diagnostics_budget(payload)
        self.assertLessEqual(len(text.encode("utf-8")), self.module.HARD_JSON_BYTES)
        self.assertEqual(payload["corners"]["retro_scores"],
                         {"status": "output_omitted"})
        self.assertIn("rotation_evidence", payload["corners"])

    def test_ai_alert_counters_survive_the_hard_ceiling_stub(self):
        all_failed = {component: 0 for component in self.module.AI_COMPONENTS}
        all_failed["radio_main"] = 1
        all_failed["unknown"] = 9
        queue_giveups = {component: 0 for component in self.module.AI_COMPONENTS}
        queue_giveups["comment"] = 2
        budget_exhausted = {component: 0 for component in self.module.AI_COMPONENTS}
        budget_exhausted["radio_prepass"] = 3
        ai = {
            "attempts_15m": 4,
            "successes": 0,
            "failures_15m": 4,
            "rate_limits_15m": 0,
            "fallbacks_15m": 0,
            "all_failed_15m": 1,
            "budget_exhausted_15m": 0,
            "queue_giveups_15m": 2,
            "recent_events_omitted": True,
            "all_failed_components": all_failed,
            "queue_giveup_components": queue_giveups,
            "budget_exhausted_components": budget_exhausted,
            "recent_failure_summary": {
                "schema": 1,
                "sampled": 3,
                "causes": {"provider_server": 2, "invalid_output": 1},
                "components": {"radio_main": 3},
                "rate_limit_backends": {},
                "rate_limit_backend_distinct_agents": {},
                "timeout_buckets": {},
                "timeout_exact_20s_origins": {},
                "timeout_exact_20s_backends": {},
                "timeout_components": {},
                "validator_details": {"radio_parse_failed": 1},
            },
            "radio_generation_correlation": {
                "window_sec": 900,
                "window_scoped": True,
                "tracked_generations": 2,
                "invalid_generation_ids": 0,
                "id_overflow": 0,
                "counts": {"generation_started": 2, "playback_started": 1},
                "incomplete": {"started_not_queued": 1},
                "durations": {"queue_to_playback_start_sec": {"count": 1, "sum": 120, "max": 120}},
                "radio_worker": {"pid_present": True, "alive": True, "zombie": False,
                                 "stale_pid_file": False, "paused": False},
                "scheduler": {
                    "last_run_age_sec": 120,
                    "queue_counts": {
                        "pending": 2, "playing": 1, "ready": 1,
                        "rendering": 1, "retry": 0,
                    },
                    "queue_scan_state": "ok",
                    "gate_mask": 5,
                    "raw_SECRET": "DO-NOT-PUBLISH",
                },
                "improvement_overlap": {
                    "basis": "last", "started_at": 100, "ended_at": 200,
                    "tracked_generations": 2, "playback_started": 1,
                    "playback_completed": 1, "queue_giveups": 0, "gate_giveups": 0,
                },
            },
            "unreduced_detail": "x" * 60000,
        }
        payload = self._assert_bounded(production_scale_payload(ai=ai))
        stub = payload["ai"]
        self.assertEqual(stub["status"], "output_omitted")
        self.assertEqual(stub["reason"], "hard_ceiling")
        self.assertEqual(stub["all_failed_15m"], 1)
        self.assertEqual(stub["attempts_15m"], 4)
        self.assertEqual(stub["queue_giveups_15m"], 2)
        self.assertEqual(stub["all_failed_components"], {
            "radio_prepass": 0,
            "radio_main": 1,
            "news_spam_check": 0,
            "comment": 0,
            "improvement": 0,
            "other": 0,
        })
        correlation = stub["radio_generation_correlation"]
        self.assertEqual(correlation["tracked_generations"], 2)
        self.assertEqual(correlation["radio_worker"]["alive"], True)
        self.assertEqual(correlation["durations"]["queue_to_playback_start_sec"]["max"], 120)
        self.assertEqual(correlation["scheduler"]["last_run_age_sec"], 120)
        self.assertEqual(correlation["scheduler"]["queue_counts"]["pending"], 2)
        self.assertEqual(correlation["scheduler"]["gate_mask"], 5)
        self.assertNotIn("raw_SECRET", correlation["scheduler"])
        self.assertEqual(correlation["improvement_overlap"]["basis"], "last")
        self.assertNotIn("started_at", correlation["improvement_overlap"])
        self.assertNotIn("ended_at", correlation["improvement_overlap"])
        self.assertEqual(stub["queue_giveup_components"]["comment"], 2)
        self.assertEqual(stub["budget_exhausted_components"]["radio_prepass"], 3)
        self.assertEqual(stub["recent_failure_summary"]["sampled"], 3)
        self.assertEqual(stub["recent_failure_summary"]["causes"], {"provider_server": 2, "invalid_output": 1})
        self.assertEqual(stub["recent_failure_summary"]["components"], {"radio_main": 3})
        self.assertEqual(stub["recent_failure_summary"]["validator_details"], {"radio_parse_failed": 1})
        self.assertNotIn("unreduced_detail", stub)

    def test_worker_severity_summary_survives_workers_hard_ceiling_drop(self):
        workers = {
            "details": {},
            "required_down": ["radio_worker"],
            "unreduced_detail": "x" * 60000,
        }
        summary = {
            "required_down_categories": {"radio": 1},
            "required_stale_categories": {},
            "unregistered_count": 1,
            "unregistered_health": {"alive": 1, "paused": 0, "stale_only": 0, "unknown": 0},
            "unregistered_flags": {"alive": 1, "stale": 0, "paused": 0},
        }
        payload = self._assert_bounded(production_scale_payload(
            workers=workers,
            worker_severity_summary=summary,
        ))
        self.assertEqual(payload["workers"]["status"], "output_omitted")
        self.assertEqual(payload["worker_severity_summary"], summary)

    def test_ab_rejection_streak_survives_the_hard_ceiling(self):
        # The counter gates the next WILDCARD trial and must not disappear with
        # ``corners`` or the largest-first fallback. The probe padding makes it
        # larger than every filler slice, so without the _HARD_KEEP entry the
        # fallback would drop it first.
        streak = {"present": True, "readable": True, "streak": 3,
                  "age_sec": 12, "test_padding": "x" * 400}
        payload = production_scale_payload(
            corners={"state_dir_found": True,
                     "rotation_evidence": {"corners": [
                         {"corner": f"corner-{index}", "detail": "x" * 64}
                         for index in range(300)
                     ]}},
            ab_rejection_streak=streak,
        )
        # Each slice must exceed the omission stub, or dropping it saves nothing.
        for index in range(400):
            payload[f"slice_{index:04d}"] = {"p": "x" * 200}
        before = len(json.dumps(payload, sort_keys=True,
                                ensure_ascii=False).encode("utf-8"))
        self.assertGreater(before, self.module.HARD_JSON_BYTES)

        text = self.module._diagnostics_budget(payload)

        self.assertLessEqual(len(text.encode("utf-8")),
                             self.module.HARD_JSON_BYTES)
        decoded = json.loads(text)
        self.assertEqual(decoded["corners"]["status"], "output_omitted")
        self.assertEqual(decoded["ab_rejection_streak"], streak)

    def test_ab_experiment_gate_evidence_survives_the_hard_ceiling(self):
        # improvement_blocked_by_ab_pending is actionable only if the small
        # fixed-shape experiment ages/counts survive the same corner drop.
        ab_experiment = {
            "state_present": True,
            "state_readable": True,
            "state_age_sec": 120,
            "games_recorded": 24,
            "games_present": True,
            "games_age_sec": 30,
            "candidate_pending": False,
        }
        payload = production_scale_payload(ab_experiment=ab_experiment)
        for index in range(400):
            payload[f"slice_{index:04d}"] = {"p": "x" * 200}

        text = self.module._diagnostics_budget(payload)

        self.assertLessEqual(len(text.encode("utf-8")),
                             self.module.HARD_JSON_BYTES)
        decoded = json.loads(text)
        self.assertEqual(decoded["ab_experiment"], ab_experiment)
        self.assertIn("ab_experiment", self.module._HARD_KEEP)

    def test_direct_overlay_runtime_owner_survives_the_hard_ceiling(self):
        # The live-runtime owner evidence is small fixed-shape migration gate
        # evidence: dropping it with ``corners`` would make the deploy-time
        # helper probe indistinguishable from actual runtime implementation use.
        runtime_owner = {"status": "ok", "source": "docich", "age_sec": 30}
        payload = production_scale_payload(
            direct_overlay_runtime_implementation=runtime_owner,
        )
        for index in range(400):
            payload[f"slice_{index:04d}"] = {"p": "x" * 200}

        text = self.module._diagnostics_budget(payload)

        self.assertLessEqual(len(text.encode("utf-8")),
                             self.module.HARD_JSON_BYTES)
        decoded = json.loads(text)
        self.assertEqual(decoded["direct_overlay_runtime_implementation"], runtime_owner)
        self.assertIn("direct_overlay_runtime_implementation", self.module._HARD_KEEP)

    def test_improvement_severity_evidence_survives_the_hard_ceiling(self):
        # The improvement severity triggers are hard-kept. Their small fixed-shape
        # explanation must survive with them; otherwise a WARN can say
        # improvement_retry_pending=1 while the detail projection reads 0 (#8738).
        improvement = {
            "running": False,
            "stale": False,
            "retry_pending": True,
            "retry_age_sec": 12,
            "blocked_by": ["unknown"],
            "persist": {"result": "fail", "stale": False},
            "test_padding": "x" * 400,
        }
        payload = production_scale_payload(improvement=improvement)
        for index in range(400):
            payload[f"slice_{index:04d}"] = {"p": "x" * 200}
        before = len(json.dumps(payload, sort_keys=True,
                                ensure_ascii=False).encode("utf-8"))
        self.assertGreater(before, self.module.HARD_JSON_BYTES)

        text = self.module._diagnostics_budget(payload)

        self.assertLessEqual(len(text.encode("utf-8")),
                             self.module.HARD_JSON_BYTES)
        decoded = json.loads(text)
        self.assertEqual(decoded["improvement"], improvement)
        self.assertIn("improvement", self.module._HARD_KEEP)

    def test_stream_recent_survives_host_metrics_whole_section_drop(self):
        stream_recent = [
            [120, "o", 20, 3600, 15, 13, 1, "o", 7000, 0],
            [60, "o", 20, 3644, 16, 14, 1, "o", 8414, 0],
        ]
        host_metrics = {
            "status": "ok",
            "samples": [{"age_sec": 60, "stream": stream_recent[-1][1:]}],
            "stream_recent": stream_recent,
            "padding": "x" * 60000,
        }
        payload = self._assert_bounded(production_scale_payload(
            host_metrics=host_metrics,
        ))
        stub = payload["host_metrics"]
        self.assertEqual(stub["status"], "ok")
        self.assertEqual(stub["stream_recent"], stream_recent)

    def test_stream_recent_hard_ceiling_copy_is_capped_at_the_reviewed_window(self):
        stream_recent = [
            [(20 - index) * 60, "o", 20, 3600, 15, 13, 1, "o", 7000, 0]
            for index in range(20)
        ]
        host_metrics = {
            "status": "ok",
            "samples": [],
            "stream_recent": stream_recent,
            "padding": "x" * 60000,
        }
        payload = self._assert_bounded(production_scale_payload(
            host_metrics=host_metrics,
        ))
        rows = payload["host_metrics"]["stream_recent"]
        self.assertEqual(len(rows), self.module.HOST_METRICS_STREAM_RECENT_MAX)
        self.assertEqual(rows, stream_recent[-self.module.HOST_METRICS_STREAM_RECENT_MAX:])

    def test_a_normal_envelope_is_left_alone(self):
        # The guarantee must not fire on the production envelope: measured
        # 50,280 B, it sits under the 56 KiB ceiling and every corner
        # projection has to survive.
        payload = production_scale_payload(
            corners={"retro_corner": {"scene_narration": {"status": "ok"}},
                     "rotation_evidence": {"corners": []}},
        )
        text = self.module._diagnostics_budget(payload)
        self.assertLessEqual(len(text.encode("utf-8")), self.module.HARD_JSON_BYTES)
        self.assertNotIn("status", payload["corners"])
        self.assertEqual(payload["corners"]["rotation_evidence"], {"corners": []})

    def test_retro_command_brain_evidence_survives_the_hard_ceiling(self):
        retro_scores = {"present": True, "games": {"moon-buggy": {"records": 3}}}
        rotation_evidence = {"improvements": {"moon-buggy": {"status": "ab-staged"}}}
        payload = production_scale_payload(
            retro_scores=retro_scores,
            rotation_evidence=rotation_evidence,
        )
        for index in range(400):
            payload[f"slice_{index:04d}"] = {"p": "x" * 200}

        text = self.module._diagnostics_budget(payload)

        self.assertLessEqual(len(text.encode("utf-8")), self.module.HARD_JSON_BYTES)
        decoded = json.loads(text)
        self.assertEqual(decoded["retro_scores"], retro_scores)
        self.assertEqual(decoded["rotation_evidence"], rotation_evidence)

    def test_hard_ceiling_leaves_headroom_for_gateway_metadata(self):
        # ``HARD_JSON_BYTES`` (collector) and ``DIAGNOSTICS_JSON_MAX`` (gateway)
        # are independent constants in different files, and #2533 was caused by
        # exactly that gap: the gateway re-serializes this envelope after adding
        # its own metadata, so a ceiling at or above the gateway cap fails the
        # whole operation closed. Guard the ordering mechanically instead of
        # relying on both sides being edited together.
        gateway = load_gateway()
        self.assertLessEqual(
            self.module.HARD_JSON_BYTES + GATEWAY_METADATA_ALLOWANCE,
            gateway.DIAGNOSTICS_JSON_MAX,
            "collector hard ceiling plus gateway metadata must stay under "
            "DIAGNOSTICS_JSON_MAX; #2533 recurred when the two drifted apart")


if __name__ == "__main__":
    unittest.main()
