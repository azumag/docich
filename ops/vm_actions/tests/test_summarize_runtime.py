import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "ops" / "vm_actions" / "summarize_runtime.py"
COLLECTOR = ROOT / "ops" / "vm_actions" / "collect_diagnostics.py"


def load_module():
    spec = importlib.util.spec_from_file_location("summarize_runtime", str(SCRIPT))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_collector():
    spec = importlib.util.spec_from_file_location("collect_diagnostics_for_summary_test", str(COLLECTOR))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class RuntimeSummaryTests(unittest.TestCase):
    def setUp(self):
        self.mod = load_module()

    def test_summary_adds_bounded_ai_counts_and_fixed_causes(self):
        data = {
            "status": "warn",
            "workers": {
                "required_down": [],
                "required_stale": [],
                "paused": ["hidden-worker"],
                "duplicates": [],
                "zombies": [],
                "stale_pid_files": ["hidden-a", "hidden-b"],
                "unregistered": ["hidden-c"],
            },
            "queues": {"stale_locks": 0, "queue_giveups_15m": 1},
            "ai": {
                "attempts_15m": 17,
                "successes": 2,
                "failures_15m": 15,
                "rate_limits_15m": 1,
                "fallbacks_15m": 0,
                "all_failed_15m": 8,
                "recent_events": [
                    {"event": "fail", "component": "RADIO:news:prepass", "rc": "79", "error_preview": "429 slow down"},
                    {"event": "fail", "component": "RADIO:main", "rc": "1", "error_preview": "request timeout after 20s"},
                    {"event": "fail", "component": "COMMENT", "rc": "1", "error_preview": "403 RestrictedModelsError"},
                    {"event": "fail", "component": "IMPROVE:candidate", "rc": "1", "error_preview": "503 service unavailable"},
                    {"event": "fail", "component": "NEWS:brief", "rc": "1", "error_preview": "model not found"},
                    {"event": "fail", "component": "private-dynamic-component", "rc": "1", "error_preview": "validator rejected empty output"},
                    {"event": "fail", "component": "private-dynamic-component", "rc": "1", "error_preview": "opaque provider failure SECRET_VALUE"},
                    {"event": "all_failed", "component": "RADIO:news:prepass", "rc": ""},
                    {"event": "all_failed", "component": "COMMENT", "rc": ""},
                    {"event": "winner", "component": "RADIO:main", "rc": "0", "error_preview": "must not count"},
                ],
            },
            "improvement": {"stale": False, "retry_pending": False},
        }
        severity, summary = self.mod.summarize(data)
        self.assertEqual(severity, "warn")
        self.assertIn("ai_attempts_15m=17", summary)
        self.assertIn("ai_successes_15m=2", summary)
        self.assertIn("ai_recent_fail_sampled=7", summary)
        for cause in self.mod.CAUSES:
            self.assertIn(f"ai_recent_fail_{cause}=1", summary)
        self.assertIn("ai_recent_timeout_exact_20s=1", summary)
        self.assertIn("ai_recent_timeout_other_known=0", summary)
        self.assertIn("ai_recent_timeout_unknown=0", summary)
        self.assertIn("ai_recent_fail_component_radio_prepass=1", summary)
        self.assertIn("ai_recent_fail_component_radio_main=2", summary)
        self.assertIn("ai_recent_fail_component_comment=1", summary)
        self.assertIn("ai_recent_fail_component_improvement=1", summary)
        self.assertIn("ai_recent_fail_component_other=2", summary)
        self.assertIn("ai_recent_all_failed_sampled=2", summary)
        self.assertIn("ai_recent_all_failed_component_radio_prepass=1", summary)
        self.assertIn("ai_recent_all_failed_component_comment=1", summary)
        self.assertNotIn("private-dynamic-component", summary)
        self.assertNotIn("SECRET_VALUE", summary)
        self.assertNotIn("hidden-worker", summary)

    def test_queue_giveup_count_uses_hard_kept_ai_fallback_when_queues_are_omitted(self):
        severity, summary = self.mod.summarize({
            "status": "warn",
            "workers": {},
            "queues": {"status": "output_omitted"},
            "ai": {"queue_giveups_15m": 2, "recent_events": []},
            "improvement": {},
        })
        self.assertEqual(severity, "warn")
        self.assertIn("queue_giveups_15m=2", summary)

    def test_queue_giveup_count_prefers_authoritative_queues_key(self):
        severity, summary = self.mod.summarize({
            "status": "warn",
            "workers": {},
            "queues": {"queue_giveups_15m": 1},
            "ai": {"queue_giveups_15m": 2, "recent_events": []},
            "improvement": {},
        })
        self.assertEqual(severity, "warn")
        self.assertIn("queue_giveups_15m=1", summary)


    def test_queue_giveup_count_falls_back_when_queues_value_is_malformed(self):
        severity, summary = self.mod.summarize({
            "status": "warn",
            "workers": {},
            "queues": {"queue_giveups_15m": "2"},
            "ai": {"queue_giveups_15m": 2, "recent_events": []},
            "improvement": {},
        })
        self.assertEqual(severity, "warn")
        self.assertIn("queue_giveups_15m=2", summary)

    def test_validator_detail_counts_use_fixed_structural_buckets(self):
        data = {
            "status": "warn",
            "workers": {},
            "queues": {},
            "ai": {
                "recent_events": [
                    {"event": "fail", "component": "RADIO:main", "rc": "0", "error_preview": "validator_radio_parse_failed"},
                    {"event": "fail", "component": "RADIO:main", "rc": "0", "error_preview": "validator_radio_parse_missing_onair_marker"},
                    {"event": "fail", "component": "RADIO:main", "rc": "0", "error_preview": "validator_radio_parse_missing_summary_marker"},
                    {"event": "fail", "component": "RADIO:main", "rc": "0", "error_preview": "validator_radio_invalid_talk"},
                    {"event": "fail", "component": "COMMENT", "rc": "0", "error_preview": "validator_invalid_comment_talk"},
                    {"event": "fail", "component": "RADIO:main", "rc": "0", "error_preview": "invalid output rejected by validator"},
                    {"event": "fail", "component": "RADIO:main", "rc": "0", "error_preview": "validator_timeout"},
                    {"event": "fail", "component": "RADIO:main", "rc": "0", "error_preview": "empty output"},
                    {"event": "fail", "component": "RADIO:main", "rc": "1", "error_preview": "opaque SECRET_VALUE"},
                ],
            },
            "improvement": {},
        }
        _severity, summary = self.mod.summarize(data)
        self.assertIn("ai_recent_validator_detail_sampled=7", summary)
        self.assertIn("ai_recent_validator_detail_radio_parse_failed=1", summary)
        self.assertIn("ai_recent_validator_detail_radio_parse_missing_onair_marker=1", summary)
        self.assertIn("ai_recent_validator_detail_radio_parse_missing_summary_marker=1", summary)
        self.assertIn("ai_recent_validator_detail_radio_invalid_talk=1", summary)
        self.assertIn("ai_recent_validator_detail_invalid_comment_talk=1", summary)
        self.assertIn("ai_recent_validator_detail_unspecified=1", summary)
        self.assertIn("ai_recent_validator_detail_timeout=1", summary)
        self.assertIn("ai_recent_validator_detail_other=0", summary)
        self.assertNotIn("SECRET_VALUE", summary)

    def test_improvement_daemon_pause_owner_is_fixed_public_evidence(self):
        data = {
            "status": "warn",
            "workers": {},
            "queues": {},
            "ai": {},
            "improvement": {
                "daemon_pause_present": True,
                "daemon_pause_owner": "operator_owned",
                "daemon_pause_age_sec": 90000,
                "daemon_pause_waiting_for": "operator_action",
            },
            "corners": {},
        }
        _severity, summary = self.mod.summarize(data)
        self.assertIn("improvement_daemon_pause_present=1", summary)
        self.assertIn("improvement_daemon_pause_owner_operator=1", summary)
        self.assertIn("improvement_daemon_pause_owner_lifecycle=0", summary)
        self.assertIn("improvement_daemon_pause_owner_unknown=0", summary)
        self.assertIn("improvement_daemon_pause_age_sec=86400", summary)
        self.assertIn("improvement_daemon_pause_age_capped=1", summary)
        self.assertIn("improvement_daemon_pause_waiting_fresh_launch=0", summary)
        self.assertIn("improvement_daemon_pause_waiting_unknown=0", summary)

    def test_improvement_daemon_pause_waiting_is_fixed_public_evidence(self):
        data = {
            "status": "warn",
            "workers": {},
            "queues": {},
            "ai": {},
            "improvement": {
                "daemon_pause_present": True,
                "daemon_pause_owner": "lifecycle_owned",
                "daemon_pause_age_sec": 30,
                "daemon_pause_waiting_for": "fresh_launch",
            },
            "corners": {},
        }
        _severity, summary = self.mod.summarize(data)
        self.assertIn("improvement_daemon_pause_owner_lifecycle=1", summary)
        self.assertIn("improvement_daemon_pause_waiting_lifecycle_handover=0", summary)
        self.assertIn("improvement_daemon_pause_waiting_fresh_launch=1", summary)
        self.assertIn("improvement_daemon_pause_waiting_expired=0", summary)
        self.assertIn("improvement_daemon_pause_waiting_orphaned=0", summary)
        self.assertIn("improvement_daemon_pause_waiting_unknown=0", summary)

        data["improvement"]["daemon_pause_waiting_for"] = "expired_waiting"
        _severity, summary = self.mod.summarize(data)
        self.assertIn("improvement_daemon_pause_waiting_fresh_launch=0", summary)
        self.assertIn("improvement_daemon_pause_waiting_expired=1", summary)

    def test_stream_title_day_projection_is_fixed_public_evidence(self):
        data = {
            "status": "ok",
            "workers": {},
            "queues": {},
            "ai": {},
            "improvement": {},
            "stream_title_day": {
                "status": "fresh",
                "outcome": "unchanged",
                "age_sec": 90000,
                "system_active": "active",
                "system_enabled": "enabled",
                "user_active": "inactive",
                "user_enabled": "not-found",
            },
            "corners": {},
        }
        _severity, summary = self.mod.summarize(data)
        self.assertIn("stream_title_day_log_record_observed=1", summary)
        self.assertIn("stream_title_day_log_record_other=0", summary)
        self.assertIn("stream_title_day_log_outcome_unchanged=1", summary)
        self.assertIn("stream_title_day_log_outcome_failure=0", summary)
        self.assertIn("stream_title_day_log_outcome_intermediate=0", summary)
        self.assertIn("stream_title_day_log_age_sec=86400", summary)
        self.assertIn("stream_title_day_log_age_capped=1", summary)
        self.assertIn("stream_title_day_system_timer_active=1", summary)
        self.assertIn("stream_title_day_system_timer_enabled=1", summary)
        self.assertIn("stream_title_day_user_timer_active=0", summary)
        self.assertIn("stream_title_day_user_timer_enabled=0", summary)

        data["stream_title_day"]["outcome"] = "credential_selected"
        _severity, summary = self.mod.summarize(data)
        self.assertIn("stream_title_day_log_outcome_intermediate=1", summary)
        self.assertIn("stream_title_day_log_outcome_unknown=0", summary)

        data["stream_title_day"] = {}
        _severity, summary = self.mod.summarize(data)
        self.assertIn("stream_title_day_log_record_other=1", summary)
        self.assertIn("stream_title_day_log_outcome_unknown=1", summary)

    def test_direct_overlay_runtime_owner_is_fixed_public_evidence(self):
        data = {
            "status": "warn",
            "workers": {},
            "queues": {},
            "ai": {},
            "improvement": {},
            "direct_overlay_runtime_implementation": {
                "status": "ok",
                "source": "docich",
                "age_sec": 90000,
            },
        }
        _severity, summary = self.mod.summarize(data)
        self.assertIn("direct_overlay_runtime_record_present=1", summary)
        self.assertIn("direct_overlay_runtime_record_ok=1", summary)
        self.assertIn("direct_overlay_runtime_record_invalid=0", summary)
        self.assertIn("direct_overlay_runtime_source_docich=1", summary)
        self.assertIn("direct_overlay_runtime_source_fallback=0", summary)
        self.assertIn("direct_overlay_runtime_source_unknown=0", summary)
        self.assertIn("direct_overlay_runtime_age_sec=86400", summary)
        self.assertIn("direct_overlay_runtime_age_capped=1", summary)

    def test_ab_experiment_freshness_survives_corners_section_omission(self):
        data = {
            "status": "warn",
            "workers": {},
            "queues": {},
            "ai": {},
            "improvement": {},
            "corners": {"status": "output_omitted", "reason": "hard_ceiling"},
            "ab_experiment": {
                "state_present": True,
                "state_readable": True,
                "state_age_sec": 90000,
                "games_recorded": 24,
                "games_present": True,
                "games_age_sec": 30,
                "candidate_pending": False,
            },
        }
        _severity, summary = self.mod.summarize(data)
        self.assertIn("corner_ab_state_present=1", summary)
        self.assertIn("corner_ab_state_readable=1", summary)
        self.assertIn("corner_ab_state_age_sec=86400", summary)
        self.assertIn("corner_ab_state_age_capped=1", summary)
        self.assertIn("corner_ab_games_recorded=24", summary)
        self.assertIn("corner_ab_games_present=1", summary)
        self.assertIn("corner_ab_games_age_sec=30", summary)
        self.assertIn("corner_ab_games_age_capped=0", summary)

    def test_unregistered_count_survives_workers_section_omission(self):
        data = {
            "status": "warn",
            "workers": {"status": "output_omitted", "reason": "hard_ceiling"},
            "worker_severity_summary": {"unregistered_count": 2},
            "queues": {},
            "ai": {},
            "improvement": {},
        }
        _severity, summary = self.mod.summarize(data)
        self.assertIn("unregistered=2", summary)

    def test_required_worker_counts_survive_workers_section_omission(self):
        data = {
            "status": "warn",
            "workers": {"status": "output_omitted", "reason": "hard_ceiling"},
            "worker_severity_summary": {
                "required_down_categories": {"improvement": 1, "prediction": 1},
                "required_stale_categories": {"radio": 1},
            },
            "queues": {},
            "ai": {},
            "improvement": {},
        }
        _severity, summary = self.mod.summarize(data)
        self.assertIn("required_down=2", summary)
        self.assertIn("required_stale=1", summary)

    def test_required_worker_lists_stay_authoritative_when_present(self):
        data = {
            "status": "warn",
            "workers": {"required_down": [], "required_stale": ["radio_worker"]},
            "worker_severity_summary": {
                "required_down_categories": {"improvement": 1},
                "required_stale_categories": {"prediction": 1},
            },
            "queues": {},
            "ai": {},
            "improvement": {},
        }
        _severity, summary = self.mod.summarize(data)
        self.assertIn("required_down=0", summary)
        self.assertIn("required_stale=1", summary)

    def test_radio_archive_fixed_projection_reaches_public_summary(self):
        data = {
            "status": "ok",
            "workers": {},
            "queues": {},
            "ai": {},
            "improvement": {},
            "radio_archive": {
                "state": {"record": "present", "outcome": "ok", "age_sec": 90000, "file_count": 7},
                "timer": {
                    "system_active": "active", "system_enabled": "enabled",
                    "user_active": "inactive", "user_enabled": "not-found",
                },
            },
        }
        _severity, summary = self.mod.summarize(data)
        self.assertIn("radio_archive_section_present=1", summary)
        self.assertIn("radio_archive_state_record_present=1", summary)
        self.assertIn("radio_archive_state_record_absent=0", summary)
        self.assertIn("radio_archive_state_record_other=0", summary)
        self.assertIn("radio_archive_state_outcome_ok=1", summary)
        self.assertIn("radio_archive_state_outcome_unknown=0", summary)
        self.assertIn("radio_archive_state_age_sec=86400", summary)
        self.assertIn("radio_archive_state_age_capped=1", summary)
        self.assertIn("radio_archive_system_timer_active=1", summary)
        self.assertIn("radio_archive_system_timer_enabled=1", summary)
        self.assertIn("radio_archive_user_timer_active=0", summary)
        self.assertIn("radio_archive_user_timer_enabled=0", summary)

    def test_radio_archive_omission_stub_is_not_evidence(self):
        data = {
            "status": "ok",
            "workers": {},
            "queues": {},
            "ai": {},
            "improvement": {},
            "radio_archive": {"status": "output_omitted", "reason": "headroom_compact"},
        }
        _severity, summary = self.mod.summarize(data)
        self.assertIn("radio_archive_section_present=0", summary)
        self.assertIn("radio_archive_state_record_present=0", summary)
        self.assertIn("radio_archive_system_timer_active=0", summary)

    def test_full_window_all_failed_attribution_survives_recent_omission(self):
        data = {
            "status": "warn",
            "workers": {},
            "queues": {},
            "ai": {
                "all_failed_15m": 4,
                "all_failed_components": {
                    "radio_prepass": 1,
                    "radio_main": 1,
                    "news_spam_check": 0,
                    "comment": 1,
                    "improvement": 0,
                    "other": 1,
                },
                "recent_events": [],
                "recent_events_omitted": True,
            },
            "improvement": {},
        }
        _, summary = self.mod.summarize(data)
        self.assertIn("ai_recent_events_omitted=1", summary)
        self.assertIn("ai_recent_all_failed_sampled=0", summary)
        self.assertIn("ai_all_failed_attribution_consistent=1", summary)
        self.assertIn("ai_all_failed_component_radio_prepass=1", summary)
        self.assertIn("ai_all_failed_component_radio_main=1", summary)
        self.assertIn("ai_all_failed_component_comment=1", summary)
        self.assertIn("ai_all_failed_component_other=1", summary)

    def test_fixed_recent_failure_summary_survives_recent_omission(self):
        data = {
            "status": "warn",
            "workers": {},
            "queues": {},
            "ai": {
                "recent_events": [],
                "recent_events_omitted": True,
                "recent_failure_summary": {
                    "schema": 1,
                    "sampled": 3,
                    "causes": {"rate_limit": 2, "timeout": 1},
                    "components": {"radio_main": 3},
                    "rate_limit_backends": {"vercel": 2},
                    "rate_limit_backend_distinct_agents": {"vercel": 2},
                    "timeout_buckets": {"exact_20s": 1},
                    "timeout_exact_20s_origins": {"local_budget": 1},
                    "timeout_exact_20s_backends": {"amd": 1},
                    "timeout_components": {"exact_20s": {"radio_main": 1}},
                },
            },
            "improvement": {},
        }
        _, summary = self.mod.summarize(data)
        self.assertIn("ai_recent_fail_sampled=3", summary)
        self.assertIn("ai_recent_fail_rate_limit=2", summary)
        self.assertIn("ai_recent_fail_timeout=1", summary)
        self.assertIn("ai_recent_fail_component_radio_main=3", summary)
        self.assertIn("ai_recent_rate_limit_backend_vercel=2", summary)
        self.assertIn("ai_recent_rate_limit_backend_vercel_distinct_agents=2", summary)
        self.assertIn("ai_recent_timeout_exact_20s=1", summary)
        self.assertIn("ai_recent_timeout_exact_20s_origin_local_budget=1", summary)
        self.assertIn("ai_recent_timeout_exact_20s_backend_amd=1", summary)
        self.assertIn("ai_recent_timeout_exact_20s_component_radio_main=1", summary)

    def test_fixed_recent_failure_summary_fails_closed_on_mismatch(self):
        data = {
            "status": "warn",
            "workers": {},
            "queues": {},
            "ai": {
                "recent_events": [],
                "recent_events_omitted": True,
                "recent_failure_summary": {
                    "schema": 1,
                    "sampled": 2,
                    "causes": {"rate_limit": 2, "SECRET_CAUSE": 99},
                    "components": {"radio_main": 2},
                },
            },
            "improvement": {},
        }
        _, summary = self.mod.summarize(data)
        self.assertIn("ai_recent_fail_sampled=0", summary)
        self.assertIn("ai_recent_fail_rate_limit=0", summary)
        self.assertIn("ai_recent_fail_component_radio_main=0", summary)
        self.assertNotIn("SECRET_CAUSE", summary)

    def test_fixed_recent_failure_summary_matches_detailed_event_classification(self):
        events = [
            {"event": "fail", "component": "RADIO:news:prepass", "provider": "vercel", "model": "m1", "rc": "79", "error_preview": "429 slow down"},
            {"event": "fail", "component": "RADIO:main", "provider": "amd", "model": "m2", "rc": "1", "error_preview": "timeout after 20s"},
            {"event": "fail", "component": "COMMENT", "provider": "codex", "model": "m3", "rc": "1", "error_preview": "403 RestrictedModelsError"},
            {"event": "fail", "component": "IMPROVE:candidate", "provider": "opencode", "model": "m4", "rc": "1", "error_preview": "503 service unavailable"},
            {"event": "fail", "component": "NEWS:brief", "provider": "local", "model": "m5", "rc": "1", "error_preview": "model not found"},
            {"event": "fail", "component": "other-component", "provider": "other", "model": "m6", "rc": "1", "error_preview": "validator rejected empty output"},
            {"event": "fail", "component": "RADIO:main", "provider": "vercel", "model": "m7", "rc": "0", "error_preview": "validator_radio_parse_failed"},
            {"event": "fail", "component": "RADIO:main", "provider": "vercel", "model": "m8", "rc": "0", "error_preview": "validator_timeout"},
        ]
        detailed = {
            "status": "warn", "workers": {}, "queues": {}, "improvement": {},
            "ai": {"recent_events": events},
        }
        fixed = {
            "status": "warn", "workers": {}, "queues": {}, "improvement": {},
            "ai": {
                "recent_events": [],
                "recent_events_omitted": True,
                "recent_failure_summary": load_collector()._recent_failure_summary(events),
            },
        }
        _, detailed_summary = self.mod.summarize(detailed)
        _, fixed_summary = self.mod.summarize(fixed)

        def relevant(summary):
            return {
                part.split("=", 1)[0]: part.split("=", 1)[1]
                for part in summary.split(",")
                if part.startswith(("ai_recent_fail_", "ai_recent_rate_limit_backend_", "ai_recent_timeout_", "ai_recent_validator_detail_"))
            }

        self.assertEqual(self.mod.VALIDATOR_DETAIL_BUCKETS, load_collector().AI_VALIDATOR_DETAIL_BUCKETS)
        self.assertEqual(relevant(detailed_summary), relevant(fixed_summary))
        self.assertIn("ai_recent_validator_detail_radio_parse_failed=1", fixed_summary)
        self.assertIn("ai_recent_validator_detail_timeout=1", fixed_summary)
        self.assertIn("ai_recent_validator_detail_other=1", fixed_summary)
        self.assertIn("ai_recent_fail_timeout=1", fixed_summary)
        self.assertIn("ai_recent_fail_invalid_output=3", fixed_summary)

    def test_fixed_recent_failure_summary_rejects_validator_detail_overcount(self):
        data = {
            "status": "warn",
            "workers": {},
            "queues": {},
            "ai": {
                "recent_events": [],
                "recent_events_omitted": True,
                "recent_failure_summary": {
                    "schema": 1,
                    "sampled": 1,
                    "causes": {"provider_server": 1},
                    "components": {"radio_main": 1},
                    "validator_details": {"radio_parse_failed": 1},
                },
            },
            "improvement": {},
        }
        _, summary = self.mod.summarize(data)
        self.assertIn("ai_recent_fail_sampled=0", summary)
        self.assertIn("ai_recent_validator_detail_sampled=0", summary)

    def test_full_window_all_failed_attribution_fails_closed_on_mismatch(self):
        data = {
            "status": "warn",
            "workers": {},
            "queues": {},
            "ai": {
                "all_failed_15m": 3,
                "all_failed_components": {
                    "radio_prepass": 1,
                    "radio_main": 0,
                    "news_spam_check": 0,
                    "comment": 1,
                    "improvement": 0,
                    "other": 0,
                    "SECRET_DYNAMIC_BUCKET": 999,
                },
                "recent_events": [],
            },
            "improvement": {},
        }
        _, summary = self.mod.summarize(data)
        self.assertIn("ai_all_failed_attribution_consistent=0", summary)
        for component in self.mod.COMPONENTS:
            self.assertIn(f"ai_all_failed_component_{component}=0", summary)
        self.assertNotIn("SECRET_DYNAMIC_BUCKET", summary)

    def test_timeout_duration_uses_fixed_public_buckets_only(self):
        data = {
            "status": "warn",
            "workers": {},
            "queues": {},
            "ai": {
                "recent_events": [
                    {
                        "event": "fail",
                        "component": "RADIO:private-one",
                        "provider": "private-provider-a",
                        "model": "private-model-a",
                        "rc": "124",
                        "error_preview": "provider timeout after 20s private-provider-a",
                    },
                    {
                        "event": "fail",
                        "component": "RADIO:private-two",
                        "provider": "private-provider-b",
                        "model": "private-model-b",
                        "rc": "124",
                        "error_preview": "provider timed out after 45 seconds private-provider-b",
                    },
                    {
                        "event": "fail",
                        "component": "RADIO:private-three",
                        "provider": "private-provider-c",
                        "model": "private-model-c",
                        "rc": "124",
                        "error_preview": "provider timeout without duration private-provider-c",
                    },
                ]
            },
            "improvement": {},
        }
        _, summary = self.mod.summarize(data)
        self.assertIn("ai_recent_fail_timeout=3", summary)
        self.assertIn("ai_recent_timeout_exact_20s=1", summary)
        self.assertIn("ai_recent_timeout_other_known=1", summary)
        self.assertIn("ai_recent_timeout_unknown=1", summary)
        self.assertNotIn("45 seconds", summary)
        self.assertNotIn("private-provider", summary)
        self.assertNotIn("private-model", summary)
        self.assertNotIn("private-one", summary)

    def test_provider_and_model_identifiers_never_enter_summary(self):
        data = {
            "status": "warn",
            "workers": {},
            "queues": {},
            "ai": {
                "recent_events": [
                    {
                        "event": "fail",
                        "component": "RADIO:secret-program-name",
                        "provider": "private-provider",
                        "model": "private-model",
                        "rc": "1",
                        "error_preview": "500 internal server error",
                    },
                    {
                        "event": "all_failed",
                        "component": "RADIO:secret-program-name",
                        "provider": "private-provider",
                        "model": "private-model",
                    },
                ]
            },
            "improvement": {},
        }
        _, summary = self.mod.summarize(data)
        self.assertIn("ai_recent_fail_provider_server=1", summary)
        self.assertIn("ai_recent_fail_component_radio_main=1", summary)
        self.assertIn("ai_recent_all_failed_component_radio_main=1", summary)
        self.assertNotIn("secret-program-name", summary)
        self.assertNotIn("private-provider", summary)
        self.assertNotIn("private-model", summary)
        self.assertNotIn("internal server error", summary)

    def test_corner_lifecycle_is_reduced_to_fixed_boolean_flags(self):
        data = {
            "status": "warn",
            "workers": {},
            "queues": {},
            "ai": {},
            "improvement": {},
            "corners": {
                "game_switch": {
                    "readable": True,
                    "phase": "switching",
                    "active_game": "SECRET_GAME_NAME",
                },
                "retro_corner": {"status": "active", "game": "SECRET_RETRO_GAME"},
                "paper_corner": {"status": "completed", "last_error": "SECRET_PAPER_ERROR"},
                "paper_corner_manual": {"status": "restoring", "game": "SECRET_MANUAL_GAME"},
                "paper_improve": {"status": "running", "detail": "SECRET_IMPROVE_DETAIL"},
                "ab": {"candidate_pending": True, "pattern": "SECRET_PATTERN"},
            },
        }
        _, summary = self.mod.summarize(data)
        self.assertIn("corner_game_switch_busy=1", summary)
        self.assertIn("corner_retro_active=1", summary)
        self.assertIn("corner_retro_waiting=0", summary)
        self.assertIn("corner_paper_active=0", summary)
        self.assertIn("corner_paper_degraded=0", summary)
        self.assertIn("corner_paper_manual_active=1", summary)
        self.assertIn("corner_paper_improve_running=1", summary)
        self.assertIn("corner_ab_candidate_pending=1", summary)
        for secret in (
            "SECRET_GAME_NAME",
            "SECRET_RETRO_GAME",
            "SECRET_PAPER_ERROR",
            "SECRET_MANUAL_GAME",
            "SECRET_IMPROVE_DETAIL",
            "SECRET_PATTERN",
        ):
            self.assertNotIn(secret, summary)

    def test_malformed_numeric_and_corner_values_fail_closed_to_zero(self):
        data = {
            "status": "ok",
            "workers": {"required_down": "bad"},
            "queues": {"stale_locks": True},
            "ai": {"attempts_15m": -1, "successes": "3", "recent_events": "bad"},
            "improvement": {"stale": "true", "retry_pending": 1},
            "corners": {
                "game_switch": {"readable": "true", "phase": "switching"},
                "retro_corner": {"status": 1},
                "paper_corner": "active",
                "paper_corner_manual": None,
                "paper_improve": {"status": True},
                "ab": {"candidate_pending": "true"},
            },
        }
        severity, summary = self.mod.summarize(data)
        self.assertEqual(severity, "ok")
        self.assertIn("required_down=0", summary)
        self.assertIn("radio_archive_section_present=0", summary)
        self.assertIn("stale_locks=0", summary)
        self.assertIn("ai_attempts_15m=0", summary)
        self.assertIn("ai_successes_15m=0", summary)
        self.assertIn("ai_recent_timeout_exact_20s=0", summary)
        self.assertIn("ai_recent_timeout_other_known=0", summary)
        self.assertIn("ai_recent_timeout_unknown=0", summary)
        self.assertIn("ai_recent_all_failed_sampled=0", summary)
        self.assertIn("improvement_stale=0", summary)
        self.assertIn("retry_pending=0", summary)
        self.assertIn("corner_game_switch_busy=0", summary)
        self.assertIn("corner_retro_active=0", summary)
        self.assertIn("corner_retro_waiting=0", summary)
        self.assertIn("corner_paper_active=0", summary)
        self.assertIn("corner_paper_degraded=0", summary)
        self.assertIn("corner_paper_manual_active=0", summary)
        self.assertIn("corner_paper_improve_running=0", summary)
        self.assertIn("corner_ab_candidate_pending=0", summary)

    def test_degraded_paper_corner_is_reported_as_a_fixed_boolean(self):
        data = {
            "status": "ok",
            "workers": {},
            "queues": {},
            "ai": {},
            "improvement": {},
            "corners": {
                "paper_corner": {"status": "completed", "degraded": True,
                                 "end_reason": "generation-failed",
                                 "end_detail": "SECRET_FAILURE_DETAIL"},
            },
        }
        _, summary = self.mod.summarize(data)
        self.assertIn("corner_paper_degraded=1", summary)
        self.assertNotIn("SECRET_FAILURE_DETAIL", summary)
        self.assertNotIn("generation-failed", summary)

    def test_invalid_severity_is_rejected(self):
        with self.assertRaises(ValueError):
            self.mod.summarize({"status": "unknown"})

    def test_corner_component_buckets_into_radio_main(self):
        # Phase 3: CORNER: labels keep the existing radio_main bucket.
        self.assertEqual(
            self.mod._component_bucket({"component": "corner:x"}), "radio_main")
        self.assertEqual(
            self.mod._component_bucket({"component": "CORNER:x"}), "radio_main")


if __name__ == "__main__":
    unittest.main()