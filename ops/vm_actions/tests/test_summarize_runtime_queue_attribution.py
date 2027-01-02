import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
VMOPS = ROOT / "ops" / "vm_actions"
sys.path.insert(0, str(VMOPS))

import summarize_runtime_queue_attribution as attribution  # noqa: E402
import collect_diagnostics as collector  # noqa: E402


class QueueGiveupAttributionTests(unittest.TestCase):
    def test_missing_recent_sample_fails_closed_to_unknown(self):
        counts, consistent, exact = attribution.attribute_queue_giveups(
            {"queues": {"queue_giveups_15m": 2}, "ai": {}}
        )
        self.assertFalse(consistent)
        self.assertFalse(exact)
        self.assertEqual(counts["unknown"], 2)
        self.assertEqual(sum(counts.values()), 2)

    def test_bounded_sample_remainder_becomes_unknown(self):
        counts, consistent, exact = attribution.attribute_queue_giveups(
            {
                "queues": {"queue_giveups_15m": 3},
                "ai": {
                    "recent_events": [
                        {"event": "queue_giveup", "component": "RADIO:secret-route:main"},
                        {"event": "queue_giveup", "component": "NEWS:spam_check:secret-route"},
                        {"event": "fail", "component": "RADIO:secret-route:main"},
                    ]
                },
            }
        )
        self.assertTrue(consistent)
        self.assertFalse(exact)
        self.assertEqual(counts["radio_main"], 1)
        self.assertEqual(counts["news_spam_check"], 1)
        self.assertEqual(counts["unknown"], 1)
        self.assertEqual(sum(counts.values()), 3)

    def test_exact_sample_uses_only_fixed_component_buckets(self):
        counts, consistent, exact = attribution.attribute_queue_giveups(
            {
                "queues": {"queue_giveups_15m": 2},
                "ai": {
                    "recent_events": [
                        {"event": "queue_giveup", "component": "RADIO:private:prepass"},
                        {"event": "queue_giveup", "component": "COMMENT:private"},
                    ]
                },
            }
        )
        self.assertTrue(consistent)
        self.assertTrue(exact)
        self.assertEqual(counts["radio_prepass"], 1)
        self.assertEqual(counts["comment"], 1)
        self.assertEqual(counts["unknown"], 0)
        self.assertEqual(sum(counts.values()), 2)

    def test_sample_larger_than_aggregate_fails_closed(self):
        counts, consistent, exact = attribution.attribute_queue_giveups(
            {
                "queues": {"queue_giveups_15m": 1},
                "ai": {
                    "recent_events": [
                        {"event": "queue_giveup", "component": "RADIO:one"},
                        {"event": "queue_giveup", "component": "COMMENT:two"},
                    ]
                },
            }
        )
        self.assertFalse(consistent)
        self.assertFalse(exact)
        self.assertEqual(counts["unknown"], 1)
        self.assertEqual(sum(counts.values()), 1)
        self.assertTrue(all(counts[name] == 0 for name in attribution.COMPONENTS))

    def test_hard_kept_ai_scalar_restores_aggregate_when_queues_section_is_omitted(self):
        components = {component: 0 for component in attribution.COMPONENTS}
        components["comment"] = 2
        counts, consistent, exact = attribution.attribute_queue_giveups(
            {
                "queues": {"status": "output_omitted"},
                "ai": {
                    "queue_giveups_15m": 2,
                    "queue_giveup_components": components,
                    "recent_events": [],
                },
            }
        )
        self.assertTrue(consistent)
        self.assertTrue(exact)
        self.assertEqual(counts["comment"], 2)
        self.assertEqual(counts["unknown"], 0)
        self.assertEqual(sum(counts.values()), 2)

    def test_render_preserves_base_severity_and_hides_dynamic_labels(self):
        severity, summary = attribution.render(
            {
                "status": "warn",
                "workers": {},
                "queues": {"queue_giveups_15m": 2},
                "ai": {
                    "recent_events": [
                        {"event": "queue_giveup", "component": "RADIO:SUPERSECRET:main"}
                    ]
                },
                "improvement": {},
                "corners": {},
                "storage_artifacts": {},
                "bundle_storage": {},
            }
        )
        self.assertEqual(severity, "warn")
        self.assertIn("ai_queue_giveup_component_radio_main=1", summary)
        self.assertIn("ai_queue_giveup_component_unknown=1", summary)
        self.assertIn("ai_queue_giveup_attribution_exact=0", summary)
        self.assertIn("ai_rate_limit_pressure=0", summary)
        self.assertIn("improvement_running=0", summary)
        self.assertIn("improvement_backing_off=0", summary)
        self.assertNotIn("SUPERSECRET", summary)

    def test_render_exposes_only_bounded_fixed_improvement_retry_state(self):
        severity, summary = attribution.render(
            {
                "status": "warn",
                "workers": {},
                "queues": {"queue_giveups_15m": 0},
                "ai": {"recent_events": []},
                "improvement": {
                    "running": False,
                    "backing_off": True,
                    "retry_pending": True,
                    "retry_age_sec": 90000,
                    "backoff_age_sec": 301,
                    "blocked_by": ["rate_limit_backoff", "SECRET_FREE_FORM_BLOCKER"],
                },
                "corners": {},
                "storage_artifacts": {},
                "bundle_storage": {},
            }
        )
        self.assertEqual(severity, "warn")
        self.assertIn("retry_pending=1", summary)
        self.assertIn("improvement_running=0", summary)
        self.assertIn("improvement_backing_off=1", summary)
        self.assertIn("improvement_retry_age_sec=86400", summary)
        self.assertIn("improvement_retry_age_capped=1", summary)
        self.assertIn("improvement_backoff_age_sec=301", summary)
        self.assertIn("improvement_backoff_age_capped=0", summary)
        self.assertIn("improvement_blocked_by_rate_limit_backoff=1", summary)
        self.assertIn("improvement_blocked_by_peak_hour_defer=0", summary)
        self.assertIn("improvement_blocked_by_ab_pending=0", summary)
        self.assertIn("improvement_blocked_by_daemon_paused=0", summary)
        self.assertIn("improvement_blocked_by_unknown=0", summary)
        self.assertNotIn("SECRET_FREE_FORM_BLOCKER", summary)
        self.assertNotIn("90000", summary)

    def test_render_composes_pressure_with_queue_attribution(self):
        severity, summary = attribution.render(
            {
                "status": "warn",
                "workers": {},
                "queues": {"queue_giveups_15m": 2},
                "ai": {
                    "attempts_15m": 100,
                    "rate_limits_15m": 50,
                    "recent_events": [
                        {"event": "queue_giveup", "component": "RADIO:secret-route:main"}
                    ],
                },
                "improvement": {},
                "corners": {},
                "storage_artifacts": {},
                "bundle_storage": {},
            }
        )
        # Both observability signals must survive the single severity/summary
        # step-output pair the VM monitor reads.
        self.assertIn("ai_rate_limit_pressure=1", summary)
        self.assertIn("ai_queue_giveup_component_radio_main=1", summary)
        self.assertIn("ai_queue_giveup_component_unknown=1", summary)


    def test_render_projects_radio_playback_blocker_bits(self):
        corr = {
            "tracked_generations": 0,
            "invalid_generation_ids": 0,
            "id_overflow": 0,
            "counts": {key: 0 for key in attribution.RADIO_CORRELATION_COUNT_KEYS},
            "incomplete": {key: 0 for key in attribution.RADIO_CORRELATION_INCOMPLETE_KEYS},
            "durations": {
                key: {"count": 0, "sum": 0, "max": 0}
                for key in attribution.RADIO_CORRELATION_DURATION_KEYS
            },
            "radio_worker": {key: False for key in attribution.RADIO_CORRELATION_WORKER_KEYS},
            "scheduler": {
                "last_run_age_sec": -1,
                "queue_counts": {key: 0 for key in attribution.RADIO_CORRELATION_QUEUE_COUNT_KEYS},
                "queue_scan_state": "ok",
                "gate_mask": 0,
                "playback_blocker_mask": 7,
            },
            "improvement_overlap": {
                "tracked_generations": 0,
                "playback_started": 0,
                "playback_completed": 0,
                "queue_giveups": 0,
                "gate_giveups": 0,
                "basis": "none",
            },
        }
        data = {
            "status": "ok",
            "workers": {},
            "queues": {"queue_giveups_15m": 0},
            "ai": {"recent_events": [], "radio_generation_correlation": corr},
            "improvement": {},
            "corners": {},
            "storage_artifacts": {},
            "bundle_storage": {},
        }
        metrics = attribution.radio_generation_correlation_metrics(data)
        self.assertEqual(metrics["consistent"], 1)
        self.assertEqual(metrics["scheduler"]["playback_blocker_mask"], 7)
        _severity, summary = attribution.render(data)
        self.assertIn("ai_radio_corr_scheduler_playback_blocker_mask=7", summary)
        self.assertIn("ai_radio_corr_scheduler_playback_comment_backlog_present=1", summary)
        self.assertIn("ai_radio_corr_scheduler_playback_audio_worker_unavailable=1", summary)
        self.assertIn("ai_radio_corr_scheduler_playback_render_retry_due=1", summary)
        self.assertIn("ai_radio_corr_scheduler_playback_rendering_stale=0", summary)
        self.assertIn("ai_radio_corr_scheduler_playback_scan_incomplete=0", summary)

        corr["scheduler"]["playback_blocker_mask"] = 99
        metrics = attribution.radio_generation_correlation_metrics(data)
        self.assertEqual(metrics["consistent"], 0)
        self.assertEqual(metrics["scheduler"]["playback_blocker_mask"], 0)

        corr["scheduler"]["playback_blocker_mask"] = 7
        del corr["scheduler"]["playback_blocker_mask"]
        metrics = attribution.radio_generation_correlation_metrics(data)
        self.assertEqual(metrics["consistent"], 0)
        self.assertEqual(metrics["scheduler"]["playback_blocker_mask"], 0)


    def test_kenbun_topic_metrics_use_the_collectors_fixed_position_order(self):
        self.assertEqual(collector.KENBUN_TOPIC_HISTORY_VIEWS, (
            "geography-world-view",
            "international-politics-view",
            "english-view",
            "engineering-view",
            "physics-view",
            "architecture-view",
            "electronics-view",
            "information_engineering-view",
            "mega-infrastructure-view",
            "world-history-view",
        ))
        self.assertEqual(attribution.KENBUN_TOPIC_PUBLIC_KEYS, (
            "geography_world",
            "international_politics",
            "english",
            "engineering",
            "physics",
            "architecture",
            "electronics",
            "information_engineering",
            "mega_infrastructure",
            "world_history",
        ))
        selected = [-1] * 10
        completed = [-1] * 10
        selected[1] = 60
        completed[1] = 40
        data = {
            "corners": {
                "corner_rotation": {
                    "kenbun_topic_history_present": True,
                    "kenbun_topic_history_readable": True,
                    "kenbun_topic_history_valid": True,
                    "kenbun_topic_selection_age_sec": selected,
                    "kenbun_topic_completion_age_sec": completed,
                }
            }
        }
        lines = attribution.kenbun_topic_lines(data)
        self.assertIn("kenbun_topic_history_valid=1", lines)
        self.assertIn("kenbun_topic_selected_count=1", lines)
        self.assertIn("kenbun_topic_completed_count=1", lines)
        self.assertIn("kenbun_topic_international_politics_selected_age_sec=60", lines)
        self.assertIn("kenbun_topic_international_politics_completed_age_sec=40", lines)
        self.assertIn("kenbun_topic_geography_world_selected_age_sec=-1", lines)

        data["corners"]["corner_rotation"]["kenbun_topic_selection_age_sec"] = [60, "bad"]
        metrics = attribution.kenbun_topic_metrics(data)
        self.assertEqual(metrics["selected"], [-1] * 10)
        self.assertEqual(metrics["selected_count"], -1)
        self.assertEqual(attribution.kenbun_topic_metrics({"corners": {}})["completed_count"], -1)

    def test_render_projects_soren_merge_passup_fixed_shape(self):
        severity, summary = attribution.render(
            {
                "status": "warn",
                "workers": {},
                "queues": {"queue_giveups_15m": 0},
                "ai": {"recent_events": []},
                "improvement": {},
                "corners": {},
                "storage_artifacts": {},
                "bundle_storage": {},
                "soren_merge_passup": {
                    "status": "ok",
                    "games": 2,
                    "turns": 10,
                    "direct_avail": 5,
                    "direct_avail_pct": 50.0,
                    "passup": 2,
                    "passup_pct": 40.0,
                    "weaker_choice": 1,
                    "weaker_choice_pct": 20.0,
                    "pocket_suspect": 1,
                    "pocket_suspect_pct": 10.0,
                    "history_files": 3,
                    "history_age_sec": 123,
                    "duration_ms": 12,
                    "passup_reasons_truncated": True,
                    "passup_reasons_invalid": 1,
                    "bands": {
                        "early(<20)": {"turns": 4, "direct_avail": 2, "passup": 1,
                                       "direct_avail_pct": 50.0, "passup_pct": 50.0},
                        "mid(20-59)": {"turns": 4, "direct_avail": 2, "passup": 1,
                                       "direct_avail_pct": 50.0, "passup_pct": 50.0},
                        "late(60+)": {"turns": 2, "direct_avail": 1, "passup": 0,
                                      "direct_avail_pct": 50.0, "passup_pct": 0.0},
                    },
                    "passup_reasons": [
                        {"tag": "HEIGHT_CONTROL", "count": 3},
                        {"tag": "DEADLINE_GUARD", "count": 2},
                        {"tag": "SECRET_RUNTIME_DETAIL", "count": 7},
                    ],
                },
            }
        )
        self.assertEqual(severity, "warn")
        self.assertIn("soren_merge_passup_present=1", summary)
        self.assertIn("soren_merge_passup_status_ok=1", summary)
        self.assertIn("soren_merge_passup_games=2", summary)
        self.assertIn("soren_merge_passup_direct_avail_pct10=500", summary)
        self.assertIn("soren_merge_passup_passup_pct10=400", summary)
        self.assertIn("soren_merge_passup_weaker_choice_pct10=200", summary)
        self.assertIn("soren_merge_passup_pocket_suspect_pct10=100", summary)
        self.assertIn("soren_merge_passup_early_passup_pct10=500", summary)
        self.assertIn("soren_merge_passup_mid_turns=4", summary)
        self.assertIn("soren_merge_passup_late_passup=0", summary)
        self.assertIn("soren_merge_passup_reason_height_control=3", summary)
        self.assertIn("soren_merge_passup_reason_deadline_guard=2", summary)
        self.assertIn("soren_merge_passup_reason_unknown=7", summary)
        self.assertNotIn("SECRET_RUNTIME_DETAIL", summary)

    def test_render_projects_soren_landing_residual_breakdown(self):
        _severity, summary = attribution.render(
            {
                "status": "ok",
                "workers": {},
                "queues": {"queue_giveups_15m": 0},
                "ai": {"recent_events": []},
                "improvement": {},
                "corners": {},
                "storage_artifacts": {},
                "bundle_storage": {},
                "soren_landing_residuals": {
                    "status": "ok",
                    "history_input_files": 5,
                    "history_archive_files": 4,
                    "history_input_bytes": 123456,
                    "pairs": 50,
                    "overall": {
                        "center": {"n": 50, "mean": -0.4, "median": -0.5135, "p90": 0.615},
                    },
                    "by_type": {
                        "3": {"center": {"n": 7, "mean": -0.6, "median": -0.735, "p90": 0.615}},
                        "10": {"center": {"n": 5, "mean": -0.7, "median": -0.995, "p90": -0.155}},
                        "03": {"center": {"n": 99, "mean": 9, "median": 9, "p90": 9}},
                    },
                    "by_fast_drop": {
                        "false": {"center": {"n": 50, "mean": -0.4, "median": -0.5135, "p90": 0.615}},
                    },
                    "by_crowding": {
                        "sparse": {"center": {"n": 16, "mean": -0.3, "median": -0.355, "p90": 0.615}},
                        "mid": {"center": {"n": 25, "mean": -0.5, "median": -0.688, "p90": -0.256}},
                        "crowded": {"center": {"n": 9, "mean": -0.4, "median": -0.489, "p90": -0.255}},
                    },
                    "by_lane": {
                        "edge": {"center": {"n": 8, "mean": -0.5, "median": -0.686, "p90": 0.1}},
                        "center": {"center": {"n": 42, "mean": -0.4, "median": -0.499, "p90": 0.2}},
                    },
                    "duration_ms": 1234,
                    "dual_model": {
                        "n": 12,
                        "ellipse": {"n": 12, "mean": -0.2, "median": -0.1},
                        "circle": {"n": 12, "mean": -0.1, "median": -0.05},
                        "ellipse_median_abs": 0.2,
                        "circle_median_abs": 0.1,
                        "ellipse_mean_abs": 0.25,
                        "circle_mean_abs": 0.15,
                        "circle_closer_share": 0.667,
                    },
                    "calibration_validation": {
                        "sufficient": True,
                        "fit_n": 25,
                        "validation_n": 25,
                        "overall_fit_bias": -0.5135,
                        "type_fit_bias": {"3": -0.735, "10": -0.995, "03": 99},
                        "constant_model": {
                            "raw": {"median": -0.5135, "mean_abs": 0.62, "median_abs": 0.51},
                            "corrected": {"median": 0.0, "mean_abs": 0.25, "median_abs": 0.2},
                        },
                        "type_table_model": {
                            "raw": {"median": -0.5135, "mean_abs": 0.62, "median_abs": 0.51},
                            "corrected": {"median": 0.01, "mean_abs": 0.2, "median_abs": 0.15},
                        },
                    },
                },
            }
        )
        self.assertIn("soren_resid_present=1", summary)
        self.assertIn("soren_resid_status_ok=1", summary)
        self.assertIn("soren_resid_pairs=50", summary)
        self.assertIn("soren_resid_history_input_files=5", summary)
        self.assertIn("soren_resid_history_archive_files=4", summary)
        self.assertIn("soren_resid_history_input_bytes=123456", summary)
        self.assertIn("soren_resid_center_n=50", summary)
        self.assertIn("soren_resid_center_median=-0.5135", summary)
        self.assertIn("soren_resid_type_count=2", summary)
        self.assertIn("soren_resid_type_3_median=-0.735", summary)
        self.assertIn("soren_resid_type_10_p90=-0.155", summary)
        self.assertIn("soren_resid_fast_false_n=50", summary)
        self.assertIn("soren_resid_crowd_mid_median=-0.688", summary)
        self.assertIn("soren_resid_lane_edge_n=8", summary)
        self.assertIn("soren_resid_lane_center_median=-0.499", summary)
        self.assertIn("soren_resid_duration_ms=1234", summary)
        self.assertIn("soren_resid_dual_n=12", summary)
        self.assertIn("soren_resid_dual_circle_median=-0.05", summary)
        self.assertIn("soren_resid_dual_circle_mean_abs=0.15", summary)
        self.assertIn("soren_resid_dual_circle_closer_share=0.667", summary)
        self.assertIn("soren_resid_calib_sufficient=1", summary)
        self.assertIn("soren_resid_calib_fit_n=25", summary)
        self.assertIn("soren_resid_calib_overall_fit_bias=-0.5135", summary)
        self.assertIn("soren_resid_calib_const_corrected_median=0", summary)
        self.assertIn("soren_resid_calib_const_corrected_mean_abs=0.25", summary)
        self.assertIn("soren_resid_calib_typetab_corrected_mean_abs=0.2", summary)
        self.assertIn("soren_resid_calib_type_count=2", summary)
        self.assertIn("soren_resid_calib_type_10_bias=-0.995", summary)
        self.assertNotIn("soren_resid_type_03", summary)
        self.assertNotIn("soren_resid_calib_type_03", summary)

    def test_soren_landing_residuals_fail_closed_when_not_ok(self):
        _severity, summary = attribution.render(
            {
                "status": "ok",
                "workers": {},
                "queues": {"queue_giveups_15m": 0},
                "ai": {"recent_events": []},
                "improvement": {},
                "corners": {},
                "storage_artifacts": {},
                "bundle_storage": {},
                "soren_landing_residuals": {
                    "status": "timeout",
                    "history_input_files": 3,
                    "pairs": 999,
                    "overall": {"center": {"n": 999, "median": 999}},
                },
            }
        )
        self.assertIn("soren_resid_present=1", summary)
        self.assertIn("soren_resid_status_ok=0", summary)
        self.assertIn("soren_resid_history_input_files=3", summary)
        self.assertNotIn("soren_resid_pairs=", summary)
        self.assertNotIn("soren_resid_center_n=", summary)


    def test_soren_landing_validation_rows_fail_closed_on_malformed_shape(self):
        _severity, summary = attribution.render(
            {
                "status": "ok",
                "workers": {},
                "queues": {"queue_giveups_15m": 0},
                "ai": {"recent_events": []},
                "improvement": {},
                "corners": {}, "storage_artifacts": {}, "bundle_storage": {},
                "soren_landing_residuals": {
                    "status": "ok", "pairs": 1,
                    "overall": {"center": {"n": 1, "median": 0}},
                    "dual_model": {"n": 2, "circle_closer_share": 2.0},
                    "calibration_validation": {
                        "sufficient": True, "fit_n": 1, "validation_n": 1,
                        "overall_fit_bias": -0.5,
                        "type_fit_bias": {"bad-key": -0.5},
                    },
                },
            }
        )
        self.assertIn("soren_resid_dual_n=2", summary)
        self.assertNotIn("circle_closer_share", summary)
        self.assertIn("soren_resid_calib_present=1", summary)
        self.assertNotIn("bad-key", summary)
        self.assertIn("soren_resid_calib_type_count=0", summary)

    def test_soren_residual_number_normalizes_negative_zero(self):
        self.assertEqual(attribution._soren_residual_number(-0.00001), "0")
        self.assertEqual(attribution._soren_residual_number(-0.0), "0")

    def test_soren_landing_validation_omits_present_when_required_counts_are_malformed(self):
        _severity, summary = attribution.render(
            {
                "status": "ok",
                "workers": {},
                "queues": {"queue_giveups_15m": 0},
                "ai": {"recent_events": []},
                "improvement": {},
                "corners": {}, "storage_artifacts": {}, "bundle_storage": {},
                "soren_landing_residuals": {
                    "status": "ok", "pairs": 1,
                    "calibration_validation": {
                        "sufficient": True, "fit_n": 1,
                        "overall_fit_bias": -0.5,
                    },
                },
            }
        )
        self.assertNotIn("soren_resid_calib_present=", summary)
        self.assertNotIn("soren_resid_calib_sufficient=", summary)

    def test_invalid_calibration_type_keys_do_not_consume_the_projection_limit(self):
        type_bias = {f"{number:02d}": -0.1 for number in range(1, 21)}
        type_bias["3"] = -0.5
        _severity, summary = attribution.render(
            {
                "status": "ok",
                "workers": {},
                "queues": {"queue_giveups_15m": 0},
                "ai": {"recent_events": []},
                "improvement": {},
                "corners": {}, "storage_artifacts": {}, "bundle_storage": {},
                "soren_landing_residuals": {
                    "status": "ok", "pairs": 1,
                    "calibration_validation": {
                        "sufficient": True, "fit_n": 1, "validation_n": 1,
                        "overall_fit_bias": -0.5,
                        "type_fit_bias": type_bias,
                    },
                },
            }
        )
        self.assertIn("soren_resid_calib_type_count=1", summary)
        self.assertIn("soren_resid_calib_type_3_bias=-0.5", summary)

    def test_soren_merge_passup_missing_or_malformed_fails_closed(self):
        _severity, summary = attribution.render(
            {
                "status": "ok",
                "workers": {},
                "queues": {"queue_giveups_15m": 0},
                "ai": {"recent_events": []},
                "improvement": {},
                "corners": {},
                "storage_artifacts": {},
                "bundle_storage": {},
                "soren_merge_passup": {
                    "status": "timeout",
                    "history_files": 4,
                    "history_age_sec": 30 * 86400 + 9,
                    "duration_ms": 999999,
                    "bands": {
                        "early(<20)": {
                            "turns": 100,
                            "direct_avail": 50,
                            "passup": 20,
                            "direct_avail_pct": 50.0,
                            "passup_pct": 40.0,
                        },
                    },
                },
            }
        )
        self.assertIn("soren_merge_passup_present=1", summary)
        self.assertIn("soren_merge_passup_status_ok=0", summary)
        self.assertIn("soren_merge_passup_games=0", summary)
        self.assertIn("soren_merge_passup_history_files=4", summary)
        self.assertIn("soren_merge_passup_history_age_sec=2592000", summary)
        self.assertIn("soren_merge_passup_history_age_capped=1", summary)
        self.assertIn("soren_merge_passup_duration_ms=60000", summary)
        self.assertIn("soren_merge_passup_early_turns=0", summary)
        self.assertIn("soren_merge_passup_early_direct_avail=0", summary)
        self.assertIn("soren_merge_passup_early_passup=0", summary)
        self.assertIn("soren_merge_passup_early_direct_avail_pct10=0", summary)
        self.assertIn("soren_merge_passup_early_passup_pct10=0", summary)
        self.assertNotIn("soren_merge_passup_reason_", summary)


if __name__ == "__main__":
    unittest.main()
