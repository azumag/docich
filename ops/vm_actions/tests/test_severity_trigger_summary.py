import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
COLLECTOR = ROOT / "ops" / "vm_actions" / "collect_diagnostics.py"
SUMMARIZER = ROOT / "ops" / "vm_actions" / "summarize_runtime.py"


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SeverityTriggerTests(unittest.TestCase):
    """#3658: every warn branch must be named in the public summary.

    Before this change a ``severity=warn`` payload could leave every public
    actionable counter at zero (e.g. ``corner_rotation`` recovery or an
    ``improvement.persist`` failure), so the runtime health alert could not
    explain what fired. ``severity_triggers`` now carries a fixed-enum bool
    per branch, computed before the budget trims evidence sections.
    """

    def setUp(self):
        self.collector = load(COLLECTOR, "collect_diagnostics_severity_triggers")
        self.summarizer = load(SUMMARIZER, "summarize_runtime_severity_triggers")

    @staticmethod
    def quiet_inputs():
        workers = {
            "required_down": [],
            "required_stale": [],
            "paused": [],
            "duplicates": [],
            "zombies": [],
            "unregistered": [],
            "pause_ownership": {},
            "unregistered_health": {},
        }
        queues = {"stale_locks": 0}
        ai = {"all_failed": 0, "queue_giveups": 0}
        improvement = {"stale": False, "retry_pending": False}
        return workers, queues, ai, improvement

    def report(self, workers=None, queues=None, ai=None, improvement=None, **kwargs):
        w, q, a, i = self.quiet_inputs()
        return self.collector._severity_report(
            workers or w, queues or q, ai or a, improvement or i, **kwargs
        )

    def diagnostics(self, triggers=None):
        w, q, a, i = self.quiet_inputs()
        data = {
            "status": "warn",
            "workers": w,
            "queues": q,
            "ai": {**a, "recent_events": []},
            "improvement": i,
        }
        if triggers is not None:
            data["severity_triggers"] = triggers
        return data

    def test_enum_sync(self):
        self.assertEqual(
            self.collector.SEVERITY_TRIGGERS,
            self.summarizer.SEVERITY_TRIGGERS,
        )

    def test_ok_has_no_triggers(self):
        report = self.report()
        self.assertEqual(report["status"], "ok")
        self.assertFalse(any(report["triggers"].values()))
        self.assertEqual(set(report["triggers"]), set(self.collector.SEVERITY_TRIGGERS))

    def test_confirmed_dead_stale_lock_is_context_not_warn(self):
        queues = {
            "stale_locks": 1,
            "lanes": {
                "radio": {
                    "stale_suspected": True,
                    "owner_alive": False,
                    "owner_pid": 12345,
                },
            },
        }
        report = self.report(queues=queues)
        self.assertEqual(report["status"], "ok")
        self.assertFalse(report["triggers"]["stale_locks"])

    def test_live_or_unknown_stale_lock_still_warns(self):
        for state in (
            {"stale_suspected": True, "owner_alive": True, "owner_pid": 12345},
            {"stale_suspected": True, "owner_alive": False},
            {"stale_suspected": True, "owner_pid": 12345},
        ):
            with self.subTest(state=state):
                report = self.report(queues={"stale_locks": 1, "lanes": {"radio": state}})
                self.assertEqual(report["status"], "warn")
                self.assertTrue(report["triggers"]["stale_locks"])

    def test_stale_lock_without_lane_detail_fails_closed(self):
        report = self.report(queues={"stale_locks": 1})
        self.assertEqual(report["status"], "warn")
        self.assertTrue(report["triggers"]["stale_locks"])

    def queue_ai(self, total, **components):
        values = {component: 0 for component in self.collector.AI_COMPONENTS}
        values.update(components)
        return {
            "all_failed": 0,
            "queue_giveups": total,
            "queue_giveup_components": values,
        }

    def test_single_auxiliary_news_queue_giveup_is_not_warn(self):
        report = self.report(ai=self.queue_ai(1, news_spam_check=1))
        self.assertEqual(report["status"], "ok")
        self.assertFalse(report["triggers"]["ai_queue_giveups"])

    def test_repeated_auxiliary_news_queue_giveups_warn_at_threshold(self):
        report = self.report(ai=self.queue_ai(2, news_spam_check=2))
        self.assertFalse(report["triggers"]["ai_queue_giveups"])
        report = self.report(ai=self.queue_ai(3, news_spam_check=3))
        self.assertEqual(report["status"], "warn")
        self.assertTrue(report["triggers"]["ai_queue_giveups"])

    def test_main_line_queue_giveup_still_warns_with_auxiliary_news(self):
        report = self.report(ai=self.queue_ai(2, news_spam_check=1, radio_main=1))
        self.assertEqual(report["status"], "warn")
        self.assertTrue(report["triggers"]["ai_queue_giveups"])

    def test_non_news_auxiliary_component_keeps_existing_warn_semantics(self):
        report = self.report(ai=self.queue_ai(1, radio_prepass=1))
        self.assertEqual(report["status"], "warn")
        self.assertTrue(report["triggers"]["ai_queue_giveups"])

    def test_queue_giveup_without_consistent_components_fails_closed_to_warn(self):
        for ai in (
            {"all_failed": 0, "queue_giveups": 1},
            self.queue_ai(1, news_spam_check=1) | {"queue_giveup_components": {"news_spam_check": "1"}},
            self.queue_ai(1, news_spam_check=1) | {"queue_giveup_components": {"news_spam_check": 1}},
            self.queue_ai(2, news_spam_check=1),
        ):
            with self.subTest(ai=ai):
                report = self.report(ai=ai)
                self.assertEqual(report["status"], "warn")
                self.assertTrue(report["triggers"]["ai_queue_giveups"])

    def test_corner_rotation_warn_names_trigger(self):
        report = self.report(corners={"corner_rotation": {"status": "recovery_required"}})
        self.assertEqual(report["status"], "warn")
        self.assertTrue(report["triggers"]["corner_rotation_recovery_required"])
        self.assertEqual(sum(report["triggers"].values()), 1)

    def test_corner_rotation_overdue_warn_names_trigger(self):
        # #4333: the wedged rotation kept status=waiting with a healthy-looking
        # reason for ~8h. The projection ages the unchanged reason; the trigger
        # must name the branch so the runtime health alert explains itself.
        report = self.report(corners={"corner_rotation": {"waiting_overdue": True}})
        self.assertEqual(report["status"], "warn")
        self.assertTrue(report["triggers"]["corner_rotation_overdue"])
        self.assertEqual(sum(report["triggers"].values()), 1)
        report = self.report(corners={"corner_rotation": {"waiting_overdue": False}})
        self.assertFalse(report["triggers"]["corner_rotation_overdue"])

    def test_corner_bgm_split_brain_warn_names_trigger(self):
        report = self.report(corner_bgm={"ownership": "split_brain"})
        self.assertEqual(report["status"], "warn")
        self.assertTrue(report["triggers"]["corner_bgm_split_brain"])
        self.assertEqual(sum(report["triggers"].values()), 1)
        report = self.report(corner_bgm={"ownership": "single_active"})
        self.assertEqual(report["status"], "ok")
        self.assertFalse(report["triggers"]["corner_bgm_split_brain"])

    def test_expired_waiting_game_switch_names_trigger(self):
        # docich#5708: a NetHack drain held ``draining`` ~3.5 h past its
        # deadline with every other trigger quiet, so nothing alerted.
        wedged = {
            "present": True,
            "readable": True,
            "phase": "draining",
            "deadline_expired": True,
            "deadline_overdue_sec": 12_600,
        }
        report = self.report(corners={"game_switch": wedged})
        self.assertEqual(report["status"], "warn")
        self.assertTrue(report["triggers"]["game_switch_in_flight_expired"])
        self.assertEqual(sum(report["triggers"].values()), 1)
        for phase in ("quiescing", "stopping"):
            report = self.report(corners={"game_switch": {**wedged, "phase": phase}})
            self.assertTrue(report["triggers"]["game_switch_in_flight_expired"], phase)

    def test_game_switch_trigger_ignores_settled_fresh_or_unproven_states(self):
        wedged = {
            "present": True,
            "readable": True,
            "phase": "draining",
            "deadline_expired": True,
            "deadline_overdue_sec": 12_600,
        }
        quiet = {
            "settled ready": {**wedged, "phase": "ready"},
            "settled idle": {**wedged, "phase": "idle"},
            "rollback has its own budget": {**wedged, "phase": "rolling_back"},
            "deadline still ahead": {
                **wedged, "deadline_expired": False, "deadline_overdue_sec": None,
            },
            "within grace": {**wedged, "deadline_overdue_sec": 30},
            "unparseable deadline": {
                **wedged, "deadline_expired": None, "deadline_overdue_sec": None,
            },
            "bool overdue": {**wedged, "deadline_overdue_sec": True},
            "unreadable": {"present": True, "readable": False},
        }
        for name, game_switch in quiet.items():
            with self.subTest(name):
                report = self.report(corners={"game_switch": game_switch})
                self.assertFalse(report["triggers"]["game_switch_in_flight_expired"])
                self.assertEqual(report["status"], "ok")

    def test_game_switch_projection_ages_the_expired_deadline(self):
        import json
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            (state_dir / "game_switch.json").write_text(
                json.dumps(
                    {
                        "phase": "draining",
                        "active": {"game": "nethack", "generation": 1352},
                        "deadline_at": "2026-11-26T14:48:56Z",
                    }
                ),
                encoding="utf-8",
            )
            payload = {}
            now = 1795717736  # 2026-11-26T18:28:56Z, 3h40m past the deadline
            self.collector._collect_corner_files(state_dir, payload, now)
        entry = payload["game_switch"]
        self.assertIs(entry["deadline_expired"], True)
        self.assertEqual(entry["deadline_overdue_sec"], 13_200)
        report = self.report(corners={"game_switch": entry})
        self.assertTrue(report["triggers"]["game_switch_in_flight_expired"])

    def test_retry_batch_behind_ab_is_designed_wait_not_warn(self):
        # docich#8837: _improve_ab_pending intentionally holds a failed retry
        # batch until the active experiment retires ab_state.json. Presence of
        # the batch alone is therefore not actionable during that designed wait.
        improvement = {"retry_pending": True, "blocked_by": ["ab_pending"]}
        report = self.report(improvement=improvement)
        self.assertEqual(report["status"], "ok")
        self.assertFalse(report["triggers"]["improvement_retry_pending"])

    def test_retry_batch_behind_ab_and_controlled_daemon_pause_is_designed_wait(self):
        # docich#8846: a lifecycle-owned fresh-launch pause can overlap the A/B
        # gate. Both are controlled scheduler waits, so their combination is not
        # a stuck retry even though it is no longer the exact sole-ab_pending shape.
        improvement = {
            "retry_pending": True,
            "blocked_by": ["ab_pending", "daemon_paused"],
            "daemon_pause_owner": "lifecycle_owned",
            "daemon_pause_waiting_for": "fresh_launch",
        }
        report = self.report(improvement=improvement)
        self.assertEqual(report["status"], "ok")
        self.assertFalse(report["triggers"]["improvement_retry_pending"])

    def test_retry_batch_behind_operator_or_handover_pause_is_controlled_wait(self):
        cases = {
            "operator": ("operator_owned", "operator_action"),
            "handover": ("lifecycle_owned", "lifecycle_handover"),
        }
        for name, (owner, waiting_for) in cases.items():
            with self.subTest(name):
                improvement = {
                    "retry_pending": True,
                    "blocked_by": ["daemon_paused"],
                    "daemon_pause_owner": owner,
                    "daemon_pause_waiting_for": waiting_for,
                }
                report = self.report(improvement=improvement)
                self.assertEqual(report["status"], "ok")
                self.assertFalse(report["triggers"]["improvement_retry_pending"])

    def test_retry_batch_behind_unproven_daemon_pause_still_warns(self):
        cases = {
            "expired": ("lifecycle_owned", "expired_waiting"),
            "orphaned": ("lifecycle_owned", "orphaned_lifecycle_pause"),
            "unknown waiting": ("lifecycle_owned", "unknown"),
            "unknown owner": ("unknown", "fresh_launch"),
            "missing detail": (None, None),
        }
        for name, (owner, waiting_for) in cases.items():
            with self.subTest(name):
                improvement = {
                    "retry_pending": True,
                    "blocked_by": ["ab_pending", "daemon_paused"],
                    "daemon_pause_owner": owner,
                    "daemon_pause_waiting_for": waiting_for,
                }
                report = self.report(improvement=improvement)
                self.assertEqual(report["status"], "warn")
                self.assertTrue(report["triggers"]["improvement_retry_pending"])

    def test_retry_batch_snapshot_during_live_improvement_is_progress_not_warn(self):
        # soviet_now writes improve_retry_batch.json at every job start, not
        # only after failed_no_apply. A live job must not alert merely because
        # that restart snapshot exists.
        improvement = {"retry_pending": True, "running": True, "blocked_by": []}
        report = self.report(improvement=improvement)
        self.assertEqual(report["status"], "ok")
        self.assertFalse(report["triggers"]["improvement_retry_pending"])

    def test_retry_batch_still_warns_for_unknown_or_mixed_blockers(self):
        cases = {
            "missing blocker detail": {"retry_pending": True},
            "unknown blocker": {"retry_pending": True, "blocked_by": ["unknown"]},
            "mixed blocker": {
                "retry_pending": True,
                "blocked_by": ["rate_limit_backoff", "ab_pending"],
            },
            "empty blocker detail": {"retry_pending": True, "blocked_by": []},
        }
        for name, improvement in cases.items():
            with self.subTest(name):
                report = self.report(improvement=improvement)
                self.assertEqual(report["status"], "warn")
                self.assertTrue(report["triggers"]["improvement_retry_pending"])

    def test_persist_fail_names_trigger(self):
        _, _, _, i = self.quiet_inputs()
        i["persist"] = {"result": "fail"}
        report = self.report(improvement=i)
        self.assertEqual(report["status"], "warn")
        self.assertTrue(report["triggers"]["improvement_persist_fail"])

    def test_persist_clone_disappeared_requires_activity(self):
        _, _, _, i = self.quiet_inputs()
        i["running"] = True
        i["persist"] = {"clone_present": False}
        report = self.report(improvement=i)
        self.assertTrue(report["triggers"]["improvement_persist_clone_disappeared"])
        i["running"] = False
        report = self.report(improvement=i)
        self.assertFalse(report["triggers"]["improvement_persist_clone_disappeared"])

    def test_clone_missing_failure_idle_not_actionable(self):
        _, _, _, i = self.quiet_inputs()
        i["persist"] = {"last_failure": {"reason": "clone_missing"}}
        report = self.report(improvement=i)
        self.assertEqual(report["status"], "ok")
        i["running"] = True
        report = self.report(improvement=i)
        self.assertTrue(report["triggers"]["improvement_persist_failure"])

    def test_required_worker_down_trigger_and_critical(self):
        w, _, _, _ = self.quiet_inputs()
        w["required_down"] = ["some_worker"]
        report = self.report(workers=w)
        self.assertEqual(report["status"], "critical")
        self.assertTrue(report["triggers"]["required_worker_down"])
        self.assertFalse(report["triggers"]["required_worker_stale"])

    def test_radio_prepass_all_failed_not_actionable(self):
        # docich#3661: radio_prepass all_failed iterations are structural and
        # must not raise WARN; other components still do.
        _, _, a, _ = self.quiet_inputs()
        a["all_failed"] = 3
        a["all_failed_components"] = {"radio_prepass": 3}
        report = self.report(ai=a)
        self.assertEqual(report["status"], "ok")
        a["all_failed"] = 4
        report = self.report(ai=a)
        self.assertEqual(report["status"], "warn")
        self.assertTrue(report["triggers"]["ai_all_failed"])

    def test_opencode_retention_warn_names_the_failing_branch(self):
        base_attempt = {
            "present": True,
            "readable": True,
            "stale": False,
            "status": "completed",
        }
        base = {"attempt": base_attempt, "timer": {"active": True}}
        report = self.report(opencode_retention=base)
        self.assertEqual(report["status"], "ok")
        self.assertFalse(any(report["triggers"].values()))

        cases = [
            ({"readable": False}, "opencode_retention_attempt_unreadable"),
            ({"stale": True}, "opencode_retention_attempt_stale"),
            ({"status": "failed"}, "opencode_retention_attempt_unhealthy_status"),
            ({"status": "deferred"}, "opencode_retention_attempt_unhealthy_status"),
            ({"status": "gate_timeout"}, "opencode_retention_attempt_unhealthy_status"),
            ({"status": "unknown"}, "opencode_retention_attempt_unhealthy_status"),
        ]
        for update, expected in cases:
            with self.subTest(expected=expected, update=update):
                report = self.report(opencode_retention={
                    "attempt": {**base_attempt, **update},
                    "timer": {"active": True},
                })
                self.assertEqual(report["status"], "warn")
                self.assertTrue(report["triggers"][expected])
                self.assertEqual(sum(report["triggers"].values()), 1)

        report = self.report(opencode_retention={
            "attempt": dict(base_attempt),
            "timer": {"active": False},
        })
        self.assertEqual(report["status"], "warn")
        self.assertTrue(report["triggers"]["opencode_retention_timer_inactive"])
        self.assertEqual(sum(report["triggers"].values()), 1)

    def test_opencode_retention_absent_attempt_preserves_existing_gate(self):
        report = self.report(opencode_retention={
            "attempt": {"present": False, "readable": False},
            "timer": {"active": False},
        })
        self.assertEqual(report["status"], "ok")
        self.assertFalse(any(report["triggers"].values()))

    def test_opencode_retention_trigger_reaches_public_summary(self):
        triggers = {name: False for name in self.collector.SEVERITY_TRIGGERS}
        triggers["opencode_retention_timer_inactive"] = True
        severity, summary = self.summarizer.summarize(self.diagnostics(triggers))
        self.assertEqual(severity, "warn")
        self.assertIn("severity_trigger_opencode_retention_timer_inactive=1", summary)
        self.assertIn("severity_trigger_opencode_retention_attempt_stale=0", summary)

    def test_severity_wrapper_matches(self):
        w, q, a, i = self.quiet_inputs()
        self.assertEqual(
            self.collector._severity(w, q, a, i, corners={"corner_rotation": {"status": "recovery_required"}}),
            "warn",
        )

    def test_summary_projects_trigger_booleans(self):
        triggers = {name: False for name in self.collector.SEVERITY_TRIGGERS}
        triggers["corner_rotation_recovery_required"] = True
        severity, summary = self.summarizer.summarize(self.diagnostics(triggers))
        self.assertEqual(severity, "warn")
        self.assertIn("severity_triggers_reported=1", summary)
        self.assertIn("severity_trigger_corner_rotation_recovery_required=1", summary)
        self.assertIn("severity_trigger_improvement_persist_fail=0", summary)

    def test_summary_handles_missing_triggers(self):
        # Older collectors do not emit ``severity_triggers``; the projection
        # must fail closed to reported=0 with every trigger at 0 rather than
        # crashing or inventing names.
        severity, summary = self.summarizer.summarize(self.diagnostics())
        self.assertIn("severity_triggers_reported=0", summary)
        self.assertIn("severity_trigger_worker_zombies=0", summary)

    def test_summary_ignores_malformed_triggers(self):
        severity, summary = self.summarizer.summarize(
            self.diagnostics(triggers={"corner_rotation_recovery_required": "yes"})
        )
        self.assertIn("severity_trigger_corner_rotation_recovery_required=0", summary)

    def test_multiple_warn_triggers_are_all_reported(self):
        _, _, _, improvement = self.quiet_inputs()
        improvement["retry_pending"] = True
        improvement["persist"] = {"result": "fail"}
        report = self.report(
            improvement=improvement,
            corners={"corner_rotation": {"status": "recovery_required"}},
        )
        self.assertEqual(report["status"], "warn")
        expected = {
            "corner_rotation_recovery_required",
            "improvement_retry_pending",
            "improvement_persist_fail",
        }
        self.assertEqual(
            {name for name, active in report["triggers"].items() if active},
            expected,
        )
        _, summary = self.summarizer.summarize(self.diagnostics(report["triggers"]))
        for name in expected:
            self.assertIn(f"severity_trigger_{name}=1", summary)

    def test_critical_precedes_simultaneous_warn_triggers(self):
        workers, _, _, _ = self.quiet_inputs()
        workers["required_stale"] = ["worker_a"]
        report = self.report(
            workers=workers,
            corners={"corner_rotation": {"status": "recovery_required"}},
        )
        self.assertEqual(report["status"], "critical")
        self.assertTrue(report["triggers"]["required_worker_stale"])
        self.assertTrue(report["triggers"]["corner_rotation_recovery_required"])

    def test_lifecycle_handover_down_is_warn_not_critical(self):
        workers, _, _, _ = self.quiet_inputs()
        workers["required_down"] = ["worker_a"]
        report = self.report(
            workers=workers,
            lifecycle_pause={"active": True, "waiting_for": "lifecycle_handover"},
        )
        self.assertEqual(report["status"], "warn")
        self.assertTrue(report["triggers"]["required_worker_down"])


    def test_unattributed_warn_is_named_in_collector_and_summary(self):
        report = self.report()
        self.assertEqual(report["status"], "ok")
        self.assertIn("severity_unattributed", report["triggers"])
        triggers = {name: False for name in self.collector.SEVERITY_TRIGGERS}
        severity, summary = self.summarizer.summarize(self.diagnostics(triggers))
        self.assertEqual(severity, "warn")
        self.assertIn("severity_trigger_severity_unattributed=1", summary)

    def test_ops_brief_trigger_names_reach_public_summary(self):
        triggers = {name: False for name in self.collector.SEVERITY_TRIGGERS}
        triggers["ops_brief_projection_drift"] = True
        severity, summary = self.summarizer.summarize(self.diagnostics(triggers))
        self.assertEqual(severity, "warn")
        self.assertIn("severity_trigger_ops_brief_projection_drift=1", summary)
        self.assertIn("severity_trigger_ops_brief_projection_unknown=0", summary)
        self.assertIn("severity_trigger_severity_unattributed=0", summary)

    def test_summarizer_detached_claim_promotion_names_its_trigger(self):
        data = self.diagnostics({name: False for name in self.collector.SEVERITY_TRIGGERS})
        data["status"] = "ok"
        data["hanjuku_resume"] = {"status": "detached_claim"}
        severity, summary = self.summarizer.summarize(data)
        self.assertEqual(severity, "warn")
        self.assertIn("severity_trigger_hanjuku_resume_detached_claim=1", summary)
        self.assertIn("severity_trigger_severity_unattributed=0", summary)

    def test_stream_profile_triggers_reach_public_summary(self):
        for name in ("stream_profile_drift", "stream_profile_comparison_unavailable"):
            with self.subTest(name):
                triggers = {trigger: False for trigger in self.collector.SEVERITY_TRIGGERS}
                triggers[name] = True
                severity, summary = self.summarizer.summarize(self.diagnostics(triggers))
                self.assertEqual(severity, "warn")
                self.assertIn(f"severity_trigger_{name}=1", summary)
                self.assertIn("severity_trigger_severity_unattributed=0", summary)

    def test_collector_output_boundary_names_unattributed_warn(self):
        triggers = {name: False for name in self.collector.SEVERITY_TRIGGERS}
        payload = {"status": "warn", "severity_triggers": triggers}
        out = json.loads(self.collector._diagnostics_budget(payload))
        self.assertTrue(out["severity_triggers"]["severity_unattributed"])
        self.assertTrue(payload["severity_triggers"]["severity_unattributed"])

        payload = {"status": "warn"}
        out = json.loads(self.collector._diagnostics_budget(payload))
        self.assertTrue(out["severity_triggers"]["severity_unattributed"])

        payload = {"status": "ok"}
        out = json.loads(self.collector._diagnostics_budget(payload))
        self.assertNotIn("severity_triggers", out)

    def market_row(self, **overrides):
        row = {
            "enabled": True,
            "unit_active": True,
            "health_present": True,
            "health_readable": True,
            "worker_stale": False,
            "health_status": "ok",
        }
        row.update(overrides)
        return row

    def market_paper(self, stocks=None, fx=None):
        return {
            "stocks": stocks or self.market_row(),
            "fx": fx or self.market_row(),
        }

    def test_disabled_market_health_absence_is_not_warn(self):
        disabled = self.market_row(
            enabled=False,
            unit_active=True,
            health_present=False,
            health_readable=False,
            health_age_sec=-1,
        )
        report = self.report(market_paper=self.market_paper(stocks=disabled, fx=disabled))
        self.assertEqual(report["status"], "ok")
        self.assertFalse(report["triggers"]["market_paper_stocks_unhealthy"])
        self.assertFalse(report["triggers"]["market_paper_fx_unhealthy"])

    def test_enabled_market_stale_health_warns_only_that_market(self):
        stocks = self.market_row(worker_stale=True)
        report = self.report(market_paper=self.market_paper(stocks=stocks))
        self.assertEqual(report["status"], "warn")
        self.assertTrue(report["triggers"]["market_paper_stocks_unhealthy"])
        self.assertFalse(report["triggers"]["market_paper_fx_unhealthy"])

    def test_enabled_market_inactive_or_failed_health_warns(self):
        stocks = self.market_row(unit_active=False)
        fx = self.market_row(health_status="failed")
        report = self.report(market_paper=self.market_paper(stocks=stocks, fx=fx))
        self.assertEqual(report["status"], "warn")
        self.assertTrue(report["triggers"]["market_paper_stocks_unhealthy"])
        self.assertTrue(report["triggers"]["market_paper_fx_unhealthy"])

    def test_enabled_market_missing_health_warns(self):
        stocks = self.market_row(health_present=False, health_readable=False)
        report = self.report(market_paper=self.market_paper(stocks=stocks))
        self.assertEqual(report["status"], "warn")
        self.assertTrue(report["triggers"]["market_paper_stocks_unhealthy"])


if __name__ == "__main__":
    unittest.main()
