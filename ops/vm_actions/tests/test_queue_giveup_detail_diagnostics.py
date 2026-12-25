import importlib.util
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
VMOPS = ROOT / "ops" / "vm_actions"
sys.path.insert(0, str(VMOPS))

import summarize_runtime_queue_attribution as attribution  # noqa: E402


def load_collector():
    spec = importlib.util.spec_from_file_location(
        "queue_detail_collect_diagnostics", VMOPS / "collect_diagnostics.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class QueueGiveupDetailDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.soren = Path(self.tmp.name) / "soren"
        self.now = int(time.time())
        self.stats = self.soren / "tmp" / "state" / "ai_stats"
        self.stats.mkdir(parents=True)
        self.collector = load_collector()

    def write_events(self, events):
        day = time.strftime("%Y%m%d", time.localtime(self.now))
        with open(self.stats / f"{day}.jsonl", "w", encoding="utf-8") as handle:
            for event in events:
                handle.write(json.dumps(event) + "\n")

    def detail(self, value):
        return {
            "ts": self.now,
            "event": "queue_giveup_detail",
            "label": "QUEUE_GIVEUP",
            "agent": "",
            "rc": "92",
            "error": value,
        }

    def test_strict_detail_grammar_exposes_only_fixed_metrics(self):
        self.write_events(
            [
                self.detail("wait=0;holder=radio_main"),
                self.detail("wait=86400;holder=news"),
                self.detail("wait=-1;holder=radio_main"),
                self.detail("wait=86401;holder=radio_main"),
                self.detail("wait=0001;holder=radio_main"),
                self.detail("wait=1;holder=private_holder"),
                self.detail("wait=1;holder=radio_main;token=SECRET_QUEUE_SENTINEL"),
                self.detail("prefix-wait=1;holder=radio_main"),
                {
                    "ts": self.now,
                    "event": "queue_giveup",
                    "label": "RADIO:private-route:main",
                    "agent": "vercel:m1",
                    "rc": "92",
                },
            ]
        )

        ai = self.collector._collect_ai(self.soren, self.now)
        self.assertEqual(ai["queue_giveup_detail_sampled"], 2)
        self.assertEqual(ai["queue_giveup_detail_malformed"], 6)
        self.assertEqual(ai["queue_giveup_detail_wait_max_sec"], 86400)
        self.assertEqual(ai["queue_giveup_detail_holders"]["radio_main"], 1)
        self.assertEqual(ai["queue_giveup_detail_holders"]["news"], 1)
        self.assertEqual(sum(ai["queue_giveup_detail_holders"].values()), 2)
        self.assertEqual([event["event"] for event in ai["recent_events"]], ["queue_giveup"])

        rendered = json.dumps(ai, sort_keys=True)
        self.assertNotIn("SECRET_QUEUE_SENTINEL", rendered)
        self.assertNotIn("private_holder", rendered)
        self.assertNotIn("prefix-wait", rendered)


    def test_aggregate_components_survive_bounded_recent_event_drop(self):
        self.write_events(
            [
                {
                    "ts": self.now,
                    "event": "queue_giveup",
                    "label": "RADIO:private-route:main",
                    "agent": "vercel:m1",
                    "rc": "92",
                }
            ]
        )
        ai = self.collector._collect_ai(self.soren, self.now)
        self.assertEqual(ai["queue_giveup_components"]["radio_main"], 1)
        ai["recent_events"] = []
        data = {
            "status": "warn",
            "workers": {},
            "queues": {"queue_giveups_15m": 1},
            "ai": ai,
            "improvement": {},
            "corners": {},
            "storage_artifacts": {},
            "bundle_storage": {},
        }
        _severity, summary = attribution.render(data)
        self.assertIn("ai_queue_giveup_component_radio_main=1", summary)
        self.assertIn("ai_queue_giveup_component_unknown=0", summary)
        self.assertIn("ai_queue_giveup_caller_attribution_exact=1", summary)

    def test_holder_summary_is_separate_from_caller_attribution(self):
        data = {
            "status": "warn",
            "workers": {},
            "queues": {"queue_giveups_15m": 2},
            "ai": {
                "queue_giveup_detail_sampled": 2,
                "queue_giveup_detail_malformed": 0,
                "queue_giveup_detail_wait_max_sec": 17,
                "queue_giveup_detail_holders": {
                    "radio_prepass": 0,
                    "radio_main": 1,
                    "news": 1,
                    "jiji": 0,
                    "celebration": 0,
                    "other": 0,
                    "unknown": 0,
                    "SECRET_EXTRA_HOLDER": 999,
                },
                "recent_events": [
                    {"event": "queue_giveup", "component": "RADIO:private:main"},
                    {"event": "queue_giveup", "component": "NEWS:spam_check:private"},
                ],
            },
            "improvement": {},
            "corners": {},
            "storage_artifacts": {},
            "bundle_storage": {},
        }

        severity, summary = attribution.render(data)
        self.assertEqual(severity, "warn")
        self.assertIn("ai_queue_giveup_caller_attribution_exact=1", summary)
        self.assertIn("ai_queue_giveup_component_radio_main=1", summary)
        self.assertIn("ai_queue_giveup_component_news_spam_check=1", summary)
        self.assertIn("ai_queue_giveup_holder_coverage_exact=1", summary)
        self.assertIn("ai_queue_giveup_holder_wait_max_sec=17", summary)
        self.assertIn("ai_queue_giveup_holder_radio_main=1", summary)
        self.assertIn("ai_queue_giveup_holder_news=1", summary)
        self.assertNotIn("SECRET_EXTRA_HOLDER", summary)
        self.assertNotIn("private", summary)

    def test_radio_correlation_fixed_keys_match_the_collector_projection(self):
        from ops.vm_actions import collect_diagnostics as collector

        self.assertEqual(attribution.RADIO_CORRELATION_COUNT_KEYS,
                         collector.RADIO_CORRELATION_COUNT_KEYS)
        self.assertEqual(attribution.RADIO_CORRELATION_INCOMPLETE_KEYS,
                         collector.RADIO_CORRELATION_INCOMPLETE_KEYS)
        self.assertEqual(attribution.RADIO_CORRELATION_DURATION_KEYS,
                         collector.RADIO_CORRELATION_DURATION_KEYS)
        self.assertEqual(attribution.RADIO_CORRELATION_WORKER_KEYS,
                         collector.RADIO_CORRELATION_WORKER_KEYS)
        self.assertEqual(attribution.RADIO_CORRELATION_QUEUE_COUNT_KEYS,
                         collector.RADIO_CORRELATION_QUEUE_COUNT_KEYS)
        self.assertEqual(attribution.RADIO_CORRELATION_QUEUE_SCAN_STATES,
                         collector.RADIO_CORRELATION_QUEUE_SCAN_STATES)
        self.assertEqual(attribution.RADIO_SCHEDULER_GATE_MASKS,
                         collector.RADIO_SCHEDULER_GATE_MASKS)
        self.assertEqual(attribution.RADIO_CORRELATION_MAX_GROUPS,
                         collector.RADIO_GENERATION_MAX_GROUPS)
        self.assertEqual(attribution.RADIO_CORRELATION_MAX_STAGE_SEC,
                         collector.RADIO_GENERATION_MAX_STAGE_SEC)
        self.assertEqual(attribution.RADIO_CORRELATION_SCHEDULER_MAX_AGE_SEC,
                         collector.RADIO_SCHEDULER_MAX_AGE_SEC)
        self.assertEqual(attribution.RADIO_CORRELATION_DEFERRED_SCAN_LIMIT,
                         collector.RADIO_DEFERRED_QUEUE_SCAN_LIMIT)

    def test_queue_acquired_and_radio_correlation_summary_are_fixed_metrics(self):
        data = {
            "status": "warn",
            "workers": {},
            "queues": {"queue_giveups_15m": 0},
            "ai": {
                "recent_events": [],
                "queue_acquired_detail_sampled": 2,
                "queue_acquired_detail_malformed": 1,
                "queue_acquired_detail_missing": 0,
                "queue_acquired_detail_wait_sum_sec": 13,
                "queue_acquired_detail_wait_max_sec": 9,
                "queue_acquired_detail_lanes": {
                    "comment": 0,
                    "radio": 1,
                    "improve": 1,
                    "other": 0,
                    "raw_SECRET_lane": 99,
                },
                "radio_generation_correlation": {
                    "window_sec": 900,
                    "window_scoped": True,
                    "tracked_generations": 1,
                    "invalid_generation_ids": 0,
                    "id_overflow": 0,
                    "counts": {
                        "generation_started": 1,
                        "model_attempts": 1,
                        "model_failures": 0,
                        "queue_acquired": 1,
                        "queue_giveups": 0,
                        "gate_giveups": 0,
                        "budget_exhausted": 0,
                        "queued": 1,
                        "render_ready": 1,
                        "playback_started": 1,
                        "playback_completed": 1,
                        "playback_retried": 0,
                        "playback_discarded": 0,
                    },
                    "incomplete": {
                        "started_not_queued": 0,
                        "queued_not_render_ready": 0,
                        "render_ready_not_playback_started": 0,
                        "playback_started_not_completed": 0,
                    },
                    "durations": {
                        "generation_to_queue_sec": {"count": 1, "sum": 80, "max": 80},
                        "generation_to_playback_start_sec": {"count": 1, "sum": 300, "max": 300},
                        "queue_to_playback_start_sec": {"count": 1, "sum": 220, "max": 220},
                        "render_to_playback_start_sec": {"count": 1, "sum": 100, "max": 100},
                        "playback_sec": {"count": 1, "sum": 50, "max": 50},
                    },
                    "radio_worker": {
                        "pid_present": True,
                        "alive": True,
                        "zombie": False,
                        "stale_pid_file": False,
                        "paused": False,
                    },
                    "scheduler": {
                        "last_run_age_sec": 120,
                        "queue_counts": {
                            "pending": 2, "playing": 1, "ready": 1,
                            "rendering": 1, "retry": 0,
                        },
                        "queue_scan_state": "ok",
                        # backpressure=1 + cpu=4; peak/program are clear.
                        "gate_mask": 5,
                        "playback_blocker_mask": 0,
                    },
                    "improvement_overlap": {
                        "basis": "last",
                        "started_at": 100,
                        "ended_at": 200,
                        "tracked_generations": 1,
                        "playback_started": 1,
                        "playback_completed": 1,
                        "queue_giveups": 0,
                        "gate_giveups": 0,
                    },
                },
            },
            "improvement": {},
            "corners": {},
            "storage_artifacts": {},
            "bundle_storage": {},
        }
        _severity, summary = attribution.render(data)
        self.assertIn("ai_queue_acquired_detail_sampled=2", summary)
        self.assertIn("ai_queue_acquired_detail_wait_max_sec=9", summary)
        self.assertIn("ai_queue_acquired_lane_radio=1", summary)
        self.assertIn("ai_radio_corr_present=1", summary)
        self.assertIn("ai_radio_corr_consistent=1", summary)
        self.assertIn("ai_radio_corr_tracked_generations=1", summary)
        self.assertIn("ai_radio_corr_count_playback_completed=1", summary)
        self.assertIn("ai_radio_corr_radio_worker_alive=1", summary)
        self.assertIn("ai_radio_corr_radio_worker_paused=0", summary)
        self.assertIn("ai_radio_corr_scheduler_present=1", summary)
        self.assertIn("ai_radio_corr_scheduler_last_run_age_sec=120", summary)
        self.assertIn("ai_radio_corr_scheduler_deferred_queue_pending=2", summary)
        self.assertIn("ai_radio_corr_scheduler_deferred_queue_ready=1", summary)
        self.assertIn("ai_radio_corr_scheduler_deferred_queue_rendering=1", summary)
        self.assertIn("ai_radio_corr_scheduler_backpressure_gate_marker=1", summary)
        self.assertIn("ai_radio_corr_scheduler_cpu_load_gate_marker=1", summary)
        self.assertIn("ai_radio_corr_duration_queue_to_playback_start_sec_max=220", summary)
        self.assertIn("ai_radio_corr_improvement_overlap_tracked_generations=1", summary)
        self.assertIn("ai_radio_corr_improvement_basis_last=1", summary)
        self.assertNotIn("raw_SECRET_lane", summary)
        self.assertNotIn("rg123", summary)

    def test_malformed_radio_scheduler_fails_closed_without_exposing_details(self):
        data = {
            "ai": {
                "radio_generation_correlation": {
                    "tracked_generations": 0,
                    "invalid_generation_ids": 0,
                    "id_overflow": 0,
                    "counts": {key: 0 for key in attribution.RADIO_CORRELATION_COUNT_KEYS},
                    "incomplete": {key: 0 for key in attribution.RADIO_CORRELATION_INCOMPLETE_KEYS},
                    "durations": {key: {"count": 0, "sum": 0, "max": 0}
                                  for key in attribution.RADIO_CORRELATION_DURATION_KEYS},
                    "radio_worker": {key: False for key in attribution.RADIO_CORRELATION_WORKER_KEYS},
                    "scheduler": {
                        "last_run_age_sec": 999999999,
                        "queue_counts": {"pending": 999999, "playing": -1},
                        "queue_scan_state": "raw_SECRET_state",
                        "gate_mask": "raw_SECRET_mask",
                    },
                    "improvement_overlap": {
                        "basis": "none", "tracked_generations": 0,
                        "playback_started": 0, "playback_completed": 0,
                        "queue_giveups": 0, "gate_giveups": 0,
                    },
                }
            }
        }
        metrics = attribution.radio_generation_correlation_metrics(data)
        self.assertEqual(metrics["consistent"], 0)
        self.assertEqual(metrics["scheduler"]["last_run_age_sec"], -1)
        self.assertEqual(metrics["scheduler"]["queue_counts"]["pending"], 0)
        self.assertEqual(metrics["scheduler"]["gate_mask"], 0)
        self.assertNotIn("raw_SECRET", repr(metrics))

    def test_malformed_radio_correlation_summary_fails_closed(self):
        data = {
            "ai": {
                "radio_generation_correlation": {
                    "tracked_generations": 999999,
                    "invalid_generation_ids": 0,
                    "id_overflow": 0,
                    "counts": {"generation_started": "raw"},
                    "incomplete": {},
                    "durations": {},
                    "improvement_overlap": {"basis": "raw_SECRET_basis"},
                }
            }
        }
        metrics = attribution.radio_generation_correlation_metrics(data)
        self.assertEqual(metrics["present"], 1)
        self.assertEqual(metrics["consistent"], 0)
        self.assertEqual(metrics["tracked_generations"], 0)
        self.assertEqual(metrics["basis"], "none")
        self.assertTrue(all(value == 0 for value in metrics["counts"].values()))

    def test_inconsistent_holder_map_fails_closed(self):
        data = {
            "queues": {"queue_giveups_15m": 1},
            "ai": {
                "queue_giveup_detail_sampled": 1,
                "queue_giveup_detail_malformed": 0,
                "queue_giveup_detail_wait_max_sec": 999999999,
                "queue_giveup_detail_holders": {"radio_main": 2},
            },
        }
        counts, sampled, malformed, wait_max, consistent, exact = (
            attribution.attribute_queue_giveup_holders(data)
        )
        self.assertEqual(sampled, 1)
        self.assertEqual(malformed, 0)
        self.assertFalse(consistent)
        self.assertFalse(exact)
        self.assertEqual(wait_max, 0)
        self.assertTrue(all(value == 0 for value in counts.values()))


if __name__ == "__main__":
    unittest.main()
