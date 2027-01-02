"""Contracts for the corner health Issue monitor."""

import json
from pathlib import Path
import sys
import tempfile
import unittest

from ops.vm_actions import corner_health as health


ROOT = Path(__file__).resolve().parents[3]
WORKFLOW = ROOT / ".github/workflows/vm-corner-monitor.yml"
NOW = 2_000_000.0


def base_document(*, rotation=None, timer=None, states=None):
    rotation_state = {
        "present": True,
        "readable": True,
        "status": "waiting",
        "waiting_overdue": False,
        "overdue_sec": None,
        "reason_age_sec": None,
        "last_seen_at": NOW - 60,
        "next_due_at": NOW + 3600,
        "pending": False,
        "manual_pending": False,
        "pending_corner": None,
        "pending_phase": None,
        "pending_age_sec": -1,
        "pending_owner": "absent",
        "manual_pending_corner": None,
        "manual_pending_age_sec": -1,
        "manual_pending_owner": "absent",
        "excluded": {},
        "failed_corners": [],
    }
    rotation_state.update(rotation or {})
    timer_state = {"active": True, "enabled": True}
    timer_state.update(timer or {})
    corners = {
        "state_dir_found": True,
        "corner_rotation": rotation_state,
        "corner_rotation_timer": timer_state,
    }
    corners.update(states or {})
    return {"diagnostics": {"meta": {"generated_at": NOW}, "corners": corners}}


def decode_deadline_incident(payload):
    items = json.loads(payload)
    assert items and all(item.startswith(health.DEADLINE_ENCODED_PREFIX) for item in items)
    decode_digits = str.maketrans("ABCDEFGHIJ", "0123456789")
    return json.loads(items[0][len(health.DEADLINE_ENCODED_PREFIX):].translate(decode_digits))


def deadline_incident_document():
    document = base_document()
    document["diagnostics"]["soren_deadline_audit"] = {
        "present": True,
        "readable": True,
        "tracked_events": 1,
        "audit_log_tail_lines": 1,
        "latest_incident_status": "ok",
        "last_scan": {"status": "ok", "age_sec": 30},
        "latest_incident": {
            "incident_id": "soren-deadline-69d90dc41dd10d885616",
            "created_at": NOW - 120,
            "age_sec": 120,
            "piece_fields": ["index", "type", "x", "y", "r"],
            "verification": "independent_geometry",
            "turn": 64,
            "next_turn": 65,
            "decision_x": -3.0,
            "deadline_y": 3.38,
            "decision_had_safety_override": True,
            "decision_risk_top_y_after_drop": 3.61,
            "decision_top_y_after_drop": 3.2,
            "decision_motion_margin": 0.125,
            "decision_pocket_divergence": 1.4567,
            "decision_merge_contact_overlap": 0.034,
            "decision_wall_hang_top_y": 3.52,
            "decision_covers_nextnext_open_target": True,
            "rescue_merge_lane_count": 2,
            "rescue_merge_direct_count": 1,
            "rescue_merge_best_x": -0.25,
            "rescue_merge_best_top_y": 2.875,
            "settle_fast_drop": True,
            "settle_awake": 3,
            "settle_max_speed": 42.125,
            "merge_opportunity_outcome": "selected",
            "deadline_candidate_count": 146,
            "deadline_safe_candidate_count": 89,
            "deadline_clean_candidate_count": 89,
            "reactor_reactive_pairs": 4,
            "danger_piece_count": 2,
            "deadline_crossed": True,
            "merge_available": False,
            "best_merge_grade": "direct",
            "decision_crosses_deadline": True,
            "decision_strategy_deadline_risk": True,
            "decision_merge_result_crosses_deadline": False,
            "danger_merge_available": False,
            "danger_direct_merge_available": False,
            "reason_tags": {"main": "height_control", "aux": ["no_merge", "crossing"]},
            "actual_new_piece": {"type": 11, "x": -3.0, "y": 2.43, "r": 0.982, "top_y": 3.412},
            "chosen_estimate": {"x": -3.0, "landing_y": 2.43, "top_y": 3.412, "support_index": 0},
            "best_lower_alternative": {"x": -2.0, "landing_y": -4.8, "top_y": -3.8, "support_index": 0},
            "prev_piece_count": 1,
            "curr_piece_count": 2,
            "prev_pieces": [[0, 13, -2.15, 2.67, 1.566]],
            "curr_pieces": [[0, 13, -2.15, 2.67, 1.566], [1, 11, -3.0, 2.43, 0.982]],
        },
    }
    return document


class FakeGh:
    """Bounded ``gh`` stand-in that records every call."""

    def __init__(self, issues=None, fail_query=False, fail_publish=False):
        self.issues = [dict(item) for item in (issues or [])]
        self.fail_query = fail_query
        self.fail_publish = fail_publish
        self.calls = []
        self._next = 100

    def __call__(self, args):
        args = list(args)
        self.calls.append(args)
        if args[:2] == ["issue", "list"]:
            if self.fail_query:
                raise health.GhError("query failed")
            return json.dumps(self.issues)
        if args[:2] in (["issue", "create"], ["issue", "edit"], ["issue", "close"]):
            if self.fail_publish:
                raise health.GhError("publish failed")
            return self._mutate(args)
        raise AssertionError(f"unexpected gh call: {args}")

    def _mutate(self, args):
        if args[:2] == ["issue", "create"]:
            title = args[args.index("--title") + 1]
            self.issues.append({"number": self._next, "title": title})
            self._next += 1
        elif args[:2] == ["issue", "edit"]:
            number = int(args[2])
            body = args[args.index("--body") + 1]
            for item in self.issues:
                if item["number"] == number:
                    item["body"] = body
        elif args[:2] == ["issue", "close"]:
            number = int(args[2])
            self.issues = [item for item in self.issues if item["number"] != number]
        return ""

    def mutations(self):
        return [
            call for call in self.calls
            if call[:2] in (["issue", "create"], ["issue", "edit"], ["issue", "close"])
        ]


class AssessTests(unittest.TestCase):
    def test_fixed_enums_stay_in_sync_with_the_rotation_ledger(self):
        sys.path.insert(0, str(ROOT / "src"))
        from docich.corner_rotation import ERROR_KINDS, FAILED_CORNER_REASONS, TIMETABLE_SKIP_REASONS
        from docich.adapters.new_corner_program import PREPARE_REASONS, PREPARE_STAGES, PREPARE_STATUSES
        from ops.vm_actions import collect_diagnostics as collector

        self.assertEqual(health.ERROR_KINDS, ERROR_KINDS)
        self.assertEqual(health.FAILED_CORNER_REASONS, FAILED_CORNER_REASONS)
        self.assertEqual(health.TIMETABLE_SKIP_REASONS, TIMETABLE_SKIP_REASONS)
        self.assertEqual(collector.ROTATION_TIMETABLE_SKIP_REASONS, TIMETABLE_SKIP_REASONS)
        self.assertEqual(health.NEW_CORNER_PREPARE_STAGES, PREPARE_STAGES)
        self.assertEqual(health.NEW_CORNER_PREPARE_STATUSES, PREPARE_STATUSES)
        self.assertEqual(health.NEW_CORNER_PREPARE_REASONS, PREPARE_REASONS)
        self.assertEqual(health.LAST_RESULT_STATUSES, collector.ROTATION_LAST_RESULT_STATUSES)
        self.assertEqual(health.ROTATION_EXCLUDED_REASONS, collector.ROTATION_EXCLUDED_REASONS)
        self.assertEqual(health.TRPG_RUN_OUTCOMES, collector.TRPG_RUN_OUTCOMES)
        self.assertEqual(health.TRPG_VOTE_SOURCES, collector.TRPG_VOTE_SOURCES)
        self.assertEqual(health.TSUITATE_SWITCH_ERROR_CODES,
                         collector._TSUITATE_SWITCH_ERROR_CODES)
        self.assertEqual(health.TSUITATE_SETTLE_REFUSALS,
                         collector._TSUITATE_SETTLE_REFUSALS)
        self.assertEqual(collector.NEW_CORNER_PREPARE_STAGES, PREPARE_STAGES)
        self.assertEqual(collector.NEW_CORNER_PREPARE_STATUSES, PREPARE_STATUSES)
        self.assertEqual(collector.NEW_CORNER_PREPARE_REASONS, PREPARE_REASONS)
        self.assertEqual(health.HOST_METRICS_UNIT_STATES,
                         frozenset(collector.HOST_METRICS_UNIT_STATE_ENUMS) | {"unknown"})
        self.assertEqual(health.HOST_METRICS_SERVICE_RESULTS,
                         frozenset(collector.HOST_METRICS_RESULT_ENUMS) | {"unknown"})
        self.assertEqual(health.HOST_METRICS_JOURNAL_SIGNATURES,
                         frozenset(collector.HOST_METRICS_JOURNAL_SIGNATURES))
        self.assertEqual(health.STREAM_NOON_AUDIT_DECISIONS,
                         collector.STREAM_NOON_AUDIT_DECISIONS)
        self.assertEqual(health.STREAM_NOON_AUDIT_OUTCOMES,
                         collector.STREAM_NOON_AUDIT_OUTCOMES)
        self.assertEqual(health.STREAM_NOON_AUDIT_PHASE_SOURCES,
                         collector.STREAM_NOON_AUDIT_PHASE_SOURCES)

    def test_healthy_snapshot_has_no_alerts(self):
        assessment = health.assess(base_document())
        self.assertTrue(assessment["available"])
        self.assertEqual(assessment["abnormal"], [])
        self.assertEqual(assessment["rotation"], [])

    def test_snapshot_uses_only_safe_positive_ids(self):
        document = base_document(
            rotation={"status": "running"},
            states={
                "new_corner": {
                    "readable": True,
                    "status": "active",
                    "game": "geography-world-view",
                },
                "game_switch": {
                    "readable": True,
                    "phase": "ready",
                    "active_game": "geography-world-view",
                },
                "trpg_corner": {
                    "readable": True,
                    "status": "completed",
                    "end_reason": "session-unavailable",
                },
                "trpg_ledger": {
                    "present": True,
                    "readable": True,
                    "entries_count": 1,
                    "latest_outcome": "completed",
                    "latest_vote_source": "twitch-poll",
                    "latest_poll_votes_total": 4,
                    "latest_age_sec": 33,
                },
            },
        )
        document["diagnostics"]["corners"]["corner_rotation"].update(
            pending_corner="geography-world", pending_phase="dispatched", pending_age_sec=42,
            last_result_corner="trpg-corner", last_result_status="completed", last_result_age_sec=77,
            next_corner="geography-world", next_corner_due_in_sec=120,
            next_corner_updated_age_sec=20, toire_go_eligible=True)
        snapshot = health.assess(document)["snapshot"]
        self.assertEqual(snapshot, {
            "active_game": "geography-world-view",
            "switch_phase": "ready",
            "new_corner_status": "active",
            "new_corner_game": "geography-world-view",
            "new_corner_end_reason": "none",
            "new_corner_start_failure_code": "none",
            "new_corner_end_age_sec": -1,
            "rotation_status": "running",
            "rotation_reason": "none",
            "rotation_excluded": "none",
            "rotation_toire_go_eligible": "yes",
            "busy_states": "new_corner(geography-world-view):active/-1s",
            "queued_manual": "absent",
            "manual_pending": "absent",
            "pending_corner": "geography-world",
            "pending_phase": "dispatched",
            "pending_age_sec": 42,
            "last_result_corner": "trpg-corner",
            "last_result_status": "completed",
            "last_result_age_sec": 77,
            "trpg_ledger_present": "present",
            "trpg_ledger_readable": "readable",
            "trpg_ledger_entries_count": 1,
            "trpg_outcome": "completed",
            "trpg_vote_source": "twitch-poll",
            "trpg_poll_votes_total": 4,
            "trpg_age_sec": 33,
            "trpg_state_status": "completed",
            "trpg_state_end_reason": "session-unavailable",
            "next_corner": "geography-world",
            "next_corner_due_in_sec": 120,
            "next_corner_updated_age_sec": 20,
        })

        document["diagnostics"]["corners"]["game_switch"]["active_game"] = "SECRET/unsafe"
        document["diagnostics"]["corners"]["new_corner"]["status"] = "do/not-publish"
        document["diagnostics"]["corners"]["new_corner"]["end_reason"] = "SECRET/unsafe"
        document["diagnostics"]["corners"]["trpg_corner"]["status"] = "SECRET/unsafe"
        document["diagnostics"]["corners"]["trpg_corner"]["end_reason"] = "SECRET/unsafe"
        document["diagnostics"]["corners"]["corner_rotation"].update(
            pending_corner="SECRET/unsafe", pending_phase="free-text", pending_age_sec=999999,
            last_result_corner="SECRET/unsafe", last_result_status="free-text", last_result_age_sec=3000000,
            next_corner="SECRET/unsafe", next_corner_due_in_sec=999999,
            next_corner_updated_age_sec=999999)
        snapshot = health.assess(document)["snapshot"]
        self.assertEqual(snapshot["active_game"], "none")
        self.assertEqual(snapshot["new_corner_status"], "absent")
        self.assertEqual(snapshot["new_corner_end_reason"], "none")
        self.assertEqual(snapshot["new_corner_start_failure_code"], "none")
        self.assertEqual(snapshot["pending_corner"], "none")
        self.assertEqual(snapshot["pending_phase"], "none")
        self.assertEqual(snapshot["pending_age_sec"], -1)
        self.assertEqual(snapshot["last_result_corner"], "none")
        self.assertEqual(snapshot["last_result_status"], "unknown")
        self.assertEqual(snapshot["last_result_age_sec"], -1)
        self.assertEqual(snapshot["next_corner"], "none")
        self.assertEqual(snapshot["next_corner_due_in_sec"], -99999)
        self.assertEqual(snapshot["next_corner_updated_age_sec"], -1)
        self.assertEqual(snapshot["trpg_state_status"], "absent")
        self.assertEqual(snapshot["trpg_state_end_reason"], "none")
        self.assertNotIn("hanjuku_mirror", snapshot)

    def test_snapshot_projects_toire_go_eligibility_as_fixed_yes_no(self):
        cases = ((True, "yes"), (False, "no"), ("free-text", "unknown"))
        for value, expected in cases:
            with self.subTest(value=value):
                document = base_document(rotation={"toire_go_eligible": value})
                snapshot = health.assess(document)["snapshot"]
                self.assertEqual(snapshot["rotation_toire_go_eligible"], expected)

    def test_snapshot_projects_rotation_excluded_fixed_reasons_without_unsafe_ids(self):
        document = base_document(rotation={"excluded": {
            "toire-go": "adapter-unavailable",
            "yosou-oh": "free-text",
            "SECRET/unsafe": "manual-only",
        }})
        snapshot = health.assess(document)["snapshot"]
        self.assertEqual(snapshot["rotation_excluded"], "toire-go:adapter-unavailable,yosou-oh:unknown")
        self.assertNotIn("SECRET", json.dumps(snapshot))

    def test_snapshot_rotation_excluded_counts_pressure_compacted_rows(self):
        excluded = {f"corner-{index:02d}": "manual-only" for index in range(8)}
        document = base_document(rotation={"excluded": excluded, "excluded_omitted": 4})
        snapshot = health.assess(document)["snapshot"]
        expected = ",".join(f"corner-{index:02d}:manual-only" for index in range(8))
        self.assertEqual(snapshot["rotation_excluded"], expected + ",+4")

    def test_snapshot_rotation_excluded_counts_rows_hidden_after_invalid_compaction(self):
        document = base_document(rotation={"excluded": {}, "excluded_omitted": 9})
        snapshot = health.assess(document)["snapshot"]
        self.assertEqual(snapshot["rotation_excluded"], "+9")

        excluded = {f"corner-{index:02d}": "manual-only" for index in range(7)}
        document = base_document(rotation={"excluded": excluded, "excluded_omitted": 5})
        snapshot = health.assess(document)["snapshot"]
        expected = ",".join(f"corner-{index:02d}:manual-only" for index in range(7))
        self.assertEqual(snapshot["rotation_excluded"], expected + ",+5")

    def test_snapshot_projects_manual_queue_presence_without_identity(self):
        document = base_document(rotation={
            "queued_manual": True,
            "manual_pending": True,
            "manual_pending_corner": "PRIVATE-CORNER",
        })
        snapshot = health.assess(document)["snapshot"]
        self.assertEqual(snapshot["queued_manual"], "present")
        self.assertEqual(snapshot["manual_pending"], "present")
        self.assertNotIn("PRIVATE-CORNER", json.dumps(snapshot))

    def test_deadline_incident_is_numeric_bounded_and_rejects_extra_text(self):
        document = deadline_incident_document()
        snapshot = health.assess(document)["snapshot"]
        self.assertFalse(any(ch.isdigit() for ch in snapshot["deadline_incident"]))
        incident = decode_deadline_incident(snapshot["deadline_incident"])
        self.assertEqual(incident["incident_id"], "soren-deadline-69d90dc41dd10d885616")
        self.assertEqual(incident["turn"], 64)
        self.assertEqual(incident["piece_fields"], ["index", "type", "x", "y", "r"])
        self.assertEqual(incident["chosen_estimate"]["support_index"], 0)
        self.assertEqual(incident["decision_had_safety_override"], True)
        self.assertEqual(incident["deadline_clean_candidate_count"], 89)
        self.assertEqual(incident["decision_crosses_deadline"], True)
        self.assertEqual(incident["best_merge_grade"], "direct")
        self.assertEqual(incident["reason_tags"], {"main": "height_control", "aux": ["no_merge", "crossing"]})
        self.assertEqual(incident["prev_pieces"], [[0, 13, -2.15, 2.67, 1.566]])
        self.assertNotIn("created_at", incident)
        self.assertLess(len(snapshot["deadline_incident"]), health.DEADLINE_RENDER_MAX_CHARS)
        self.assertEqual(
            snapshot["deadline_audit_status"],
            "present=yes readable=yes tracked=1 tail_lines=1 projection=ok scan=ok/30s incident=present render=ok",
        )

        invalid_tags = deadline_incident_document()
        invalid_tags["diagnostics"]["soren_deadline_audit"]["latest_incident"]["reason_tags"]["aux"] = ["free form text"]
        invalid_snapshot = health.assess(invalid_tags)["snapshot"]
        self.assertNotIn("deadline_incident", invalid_snapshot)
        self.assertIn("render=invalid_or_oversize", invalid_snapshot["deadline_audit_status"])
        self.assertNotIn("free form text", json.dumps(invalid_snapshot))

        document["diagnostics"]["soren_deadline_audit"]["latest_incident"]["skipped_unusable_records"] = 1
        snapshot = health.assess(document)["snapshot"]
        self.assertEqual(decode_deadline_incident(snapshot["deadline_incident"])["skipped_unusable_records"], 1)

        older = json.loads(json.dumps(document["diagnostics"]["soren_deadline_audit"]["latest_incident"]))
        older["incident_id"] = "soren-deadline-abcdef1234567890"
        older["turn"] = 63
        document["diagnostics"]["soren_deadline_audit"]["recent_incidents"] = [older]
        snapshot = health.assess(document)["snapshot"]
        encoded_items = json.loads(snapshot["deadline_incident"])
        self.assertEqual(len(encoded_items), 2)

        document["diagnostics"]["soren_deadline_audit"]["latest_incident"]["decision_reason"] = "SECRET text"
        snapshot = health.assess(document)["snapshot"]
        incident = decode_deadline_incident(snapshot["deadline_incident"])
        self.assertEqual(incident["incident_id"], "soren-deadline-abcdef1234567890")
        self.assertNotIn("SECRET text", json.dumps(snapshot))

        del document["diagnostics"]["soren_deadline_audit"]["recent_incidents"]
        snapshot = health.assess(document)["snapshot"]
        self.assertNotIn("deadline_incident", snapshot)
        self.assertIn("render=invalid_or_oversize", snapshot["deadline_audit_status"])
        self.assertNotIn("SECRET text", json.dumps(snapshot))

    def test_snapshot_projects_stream_noon_audit_without_private_detail(self):
        document = base_document()
        document["diagnostics"]["stream_noon_audit"] = {
            "present": True,
            "decision": "no_action",
            "outcome": None,
            "phase_source": "twitch",
            "offset_diff_sec": -42,
            "age_sec": 300,
            "tolerance_sec": 600,
            "detail": "PRIVATE detail",
            "session_before": "PRIVATE-SESSION",
        }
        snapshot = health.assess(document)["snapshot"]
        self.assertEqual(snapshot["stream_noon_audit_present"], "yes")
        self.assertEqual(snapshot["stream_noon_audit_decision"], "no_action")
        self.assertEqual(snapshot["stream_noon_audit_outcome"], "none")
        self.assertEqual(snapshot["stream_noon_audit_phase_source"], "twitch")
        self.assertEqual(snapshot["stream_noon_audit_offset_diff_sec"], -42)
        self.assertEqual(snapshot["stream_noon_audit_age_sec"], 300)
        self.assertEqual(snapshot["stream_noon_audit_tolerance_sec"], 600)
        self.assertNotIn("PRIVATE", json.dumps(snapshot))

        document["diagnostics"]["stream_noon_audit"].update(
            decision="PRIVATE", outcome="PRIVATE", phase_source="PRIVATE",
            offset_diff_sec=-99999, age_sec=999999, tolerance_sec=0)
        snapshot = health.assess(document)["snapshot"]
        self.assertEqual(snapshot["stream_noon_audit_decision"], "unknown")
        self.assertEqual(snapshot["stream_noon_audit_outcome"], "unknown")
        self.assertEqual(snapshot["stream_noon_audit_phase_source"], "unknown")
        self.assertEqual(snapshot["stream_noon_audit_offset_diff_sec"], -99999)
        self.assertEqual(snapshot["stream_noon_audit_age_sec"], -1)
        self.assertEqual(snapshot["stream_noon_audit_tolerance_sec"], -1)

    def test_snapshot_projects_soren_and_encoder_health_without_private_detail(self):
        document = base_document(states={
            "soren_game": {"state": "MOVE", "age_sec": 5400, "runner_alive": True},
        })
        document["diagnostics"]["encoder"] = {
            "state": "running", "progress_age_sec": 12, "fps": 29.97,
            "output_bytes": 123456789, "bitrate_kbps": 2500.5,
            "dup_frames": 2, "drop_frames": 3, "speed": 0.98,
        }
        document["diagnostics"]["relay_egress"] = {
            "status": "ok", "connections": 2, "established": 1,
            "tx_queue_bytes_total": 4096, "tx_queue_bytes_max": 2048,
            "retransmissions_total": 3, "retransmissions_max": 2,
            "remote_address": "PRIVATE-ADDRESS",
        }
        document["diagnostics"]["soren_bridge_log"] = {
            "anomaly": "move_frozen_bridge_alive",
            "lines": ["PRIVATE-LOG-TEXT"],
        }
        snapshot = health.assess(document)["snapshot"]
        self.assertEqual(snapshot["soren_state"], "MOVE")
        self.assertEqual(snapshot["soren_age_sec"], 5400)
        self.assertEqual(snapshot["soren_runner_alive"], "yes")
        self.assertEqual(snapshot["encoder_state"], "running")
        self.assertEqual(snapshot["encoder_progress_age_sec"], 12)
        self.assertEqual(snapshot["encoder_fps"], 29.97)
        self.assertEqual(snapshot["encoder_output_bytes"], 123456789)
        self.assertEqual(snapshot["encoder_bitrate_kbps"], 2500.5)
        self.assertEqual(snapshot["encoder_dup_frames"], 2)
        self.assertEqual(snapshot["encoder_drop_frames"], 3)
        self.assertEqual(snapshot["encoder_speed"], 0.98)
        self.assertEqual(snapshot["relay_egress_status"], "ok")
        self.assertEqual(snapshot["relay_egress_connections"], 2)
        self.assertEqual(snapshot["relay_egress_established"], 1)
        self.assertEqual(snapshot["relay_egress_tx_queue_bytes_total"], 4096)
        self.assertEqual(snapshot["relay_egress_tx_queue_bytes_max"], 2048)
        self.assertEqual(snapshot["relay_egress_retransmissions_total"], 3)
        self.assertEqual(snapshot["relay_egress_retransmissions_max"], 2)
        self.assertEqual(snapshot["soren_bridge_anomaly"], "move_frozen_bridge_alive")
        self.assertNotIn("PRIVATE-LOG-TEXT", json.dumps(snapshot))
        self.assertNotIn("PRIVATE-ADDRESS", json.dumps(snapshot))

        document["diagnostics"]["corners"]["soren_game"].update(
            state="PRIVATE/free text", age_sec=99999999, runner_alive="yes")
        document["diagnostics"]["encoder"].update(
            state="PRIVATE/free text", progress_age_sec=999999, fps=999,
            output_bytes=2**60, bitrate_kbps=2000000, dup_frames=-1,
            drop_frames="PRIVATE", speed=1001)
        document["diagnostics"]["relay_egress"].update(
            status="PRIVATE/free text", connections=999999, established=-1,
            tx_queue_bytes_total=2**50, tx_queue_bytes_max="PRIVATE",
            retransmissions_total=2**40, retransmissions_max=None)
        document["diagnostics"]["soren_bridge_log"]["anomaly"] = {"unsafe": []}
        snapshot = health.assess(document)["snapshot"]
        self.assertEqual(snapshot["soren_state"], "unknown")
        self.assertEqual(snapshot["soren_age_sec"], -1)
        self.assertEqual(snapshot["soren_runner_alive"], "unknown")
        self.assertEqual(snapshot["encoder_state"], "unknown")
        self.assertEqual(snapshot["encoder_progress_age_sec"], -1)
        self.assertEqual(snapshot["encoder_fps"], -1)
        self.assertEqual(snapshot["encoder_output_bytes"], -1)
        self.assertEqual(snapshot["encoder_bitrate_kbps"], -1)
        self.assertEqual(snapshot["encoder_dup_frames"], -1)
        self.assertEqual(snapshot["encoder_drop_frames"], -1)
        self.assertEqual(snapshot["encoder_speed"], -1)
        self.assertEqual(snapshot["relay_egress_status"], "unknown")
        self.assertEqual(snapshot["relay_egress_connections"], -1)
        self.assertEqual(snapshot["relay_egress_established"], -1)
        self.assertEqual(snapshot["relay_egress_tx_queue_bytes_total"], -1)
        self.assertEqual(snapshot["relay_egress_tx_queue_bytes_max"], -1)
        self.assertEqual(snapshot["relay_egress_retransmissions_total"], -1)
        self.assertEqual(snapshot["relay_egress_retransmissions_max"], -1)
        self.assertEqual(snapshot["soren_bridge_anomaly"], "unknown")
        self.assertNotIn("PRIVATE", json.dumps(snapshot))

    def test_snapshot_projects_tsuitate_recovery_evidence_without_private_detail(self):
        document = base_document(states={
            "tsuitate_corner": {
                "readable": True,
                "status": "failed",
                "switch_error_code": "source_fence_lost",
                "settle_refused_reason": "canonical-unstable",
                "last_error": "DO-NOT-PUBLISH",
            },
        })
        snapshot = health.assess(document)["snapshot"]
        self.assertEqual(snapshot["tsuitate_status"], "failed")
        self.assertEqual(snapshot["tsuitate_switch_error"], "source_fence_lost")
        self.assertEqual(snapshot["tsuitate_settle_refusal"], "canonical-unstable")
        self.assertNotIn("DO-NOT-PUBLISH", json.dumps(snapshot))

        document["diagnostics"]["corners"]["tsuitate_corner"].update(
            status="PRIVATE/free text",
            switch_error_code="PRIVATE-CODE",
            settle_refused_reason="PRIVATE-REFUSAL",
        )
        snapshot = health.assess(document)["snapshot"]
        self.assertEqual(snapshot["tsuitate_status"], "unknown")
        self.assertEqual(snapshot["tsuitate_switch_error"], "unknown")
        self.assertEqual(snapshot["tsuitate_settle_refusal"], "unknown")
        self.assertNotIn("PRIVATE", json.dumps(snapshot))

    def test_snapshot_projects_only_the_bounded_hanjuku_mirror_framerate(self):
        document = base_document()
        document["diagnostics"]["audio_priority"] = {
            "mirror": {"present": True, "framerate": 15},
        }
        snapshot = health.assess(document)["snapshot"]
        self.assertEqual(snapshot["hanjuku_mirror"], "present")
        self.assertEqual(snapshot["hanjuku_mirror_framerate"], 15)

        document["diagnostics"]["audio_priority"] = {
            "mirror": {"present": True, "framerate": "15"},
        }
        snapshot = health.assess(document)["snapshot"]
        self.assertEqual(snapshot["hanjuku_mirror"], "present")
        self.assertEqual(snapshot["hanjuku_mirror_framerate"], -1)

        document["diagnostics"]["audio_priority"] = {"mirror": {"present": True, "framerate": 999}}
        snapshot = health.assess(document)["snapshot"]
        self.assertEqual(snapshot["hanjuku_mirror_framerate"], -1)

        document["diagnostics"]["audio_priority"] = {}
        snapshot = health.assess(document)["snapshot"]
        self.assertEqual(snapshot["hanjuku_mirror"], "absent")
        self.assertEqual(snapshot["hanjuku_mirror_framerate"], -1)

    def test_snapshot_uses_hard_ceiling_new_corner_fallback(self):
        document = base_document(rotation={"status": "running"})
        rotation = document["diagnostics"]["corners"]["corner_rotation"]
        rotation["corner_states"] = {
            "new_corner": {
                "present": True,
                "readable": True,
                "status": "interrupted",
                "game": "geography-world-view",
                "completed_at": NOW - 900,
            },
        }
        document["diagnostics"]["corners"] = {
            "status": "output_omitted",
            "reason": "hard_ceiling",
            "corner_rotation": rotation,
            "game_switch": {"phase": "ready", "active_game": "sorengame"},
        }
        snapshot = health.assess(document)["snapshot"]
        self.assertEqual(snapshot["new_corner_status"], "interrupted")
        self.assertEqual(snapshot["new_corner_game"], "geography-world-view")
        self.assertEqual(snapshot["new_corner_end_age_sec"], 900)

    def test_snapshot_decodes_schema2_hard_ceiling_corner_fallback(self):
        document = base_document(rotation={"status": "running"})
        rotation = document["diagnostics"]["corners"]["corner_rotation"]
        rotation["corner_states_schema"] = 2
        rotation["corner_states"] = {
            "new_corner": [True, "interrupted", "geography-world-view", None, NOW - 900],
        }
        document["diagnostics"]["corners"] = {
            "status": "output_omitted",
            "reason": "hard_ceiling",
            "corner_rotation": rotation,
            "game_switch": {"phase": "ready", "active_game": "sorengame"},
        }
        snapshot = health.assess(document)["snapshot"]
        self.assertEqual(snapshot["new_corner_status"], "interrupted")
        self.assertEqual(snapshot["new_corner_game"], "geography-world-view")
        self.assertEqual(snapshot["new_corner_end_age_sec"], 900)
        self.assertIsNone(health._decode_corner_state_wire([]))

    def test_snapshot_new_corner_end_age_is_bounded_and_terminal_only(self):
        for status, completed_at, expected in (
            ("interrupted", NOW - 900, 900),
            ("interrupted", "1970-01-24T03:18:20+00:00", 900),
            ("completed", NOW - 60, 60),
            ("failed", NOW - (30 * 86400) - 100, 30 * 86400),
            ("interrupted", NOW + 301, -1),
            ("interrupted", None, -1),
            ("active", NOW - 900, -1),
        ):
            with self.subTest(status=status, completed_at=completed_at):
                state = {
                    "readable": True,
                    "status": status,
                    "game": "geography-world-view",
                }
                if completed_at is not None:
                    state["completed_at"] = completed_at
                document = base_document(states={"new_corner": state})
                self.assertEqual(
                    health.assess(document)["snapshot"]["new_corner_end_age_sec"],
                    expected,
                )

    def test_snapshot_and_start_failure_project_prepare_evidence(self):
        document = base_document(
            states={
                "new_corner": {
                    "readable": True,
                    "status": "interrupted",
                    "game": "geography-world-view",
                    "completed_at": NOW - 900,
                    "end_reason": "switch-terminal-before-corner-active",
                    "start_failure_code": "prepare_failed",
                },
                "new_corner_prepare": {
                    "present": True,
                    "readable": True,
                    "status": "material_unavailable",
                    "stage": "production",
                    "reason": "missing_keys",
                    "game": "geography-world-view",
                    "age_sec": 870,
                },
            },
        )
        assessment = health.assess(document)
        snapshot = assessment["snapshot"]
        self.assertEqual(snapshot["new_corner_end_reason"], "switch-terminal-before-corner-active")
        self.assertEqual(snapshot["new_corner_start_failure_code"], "prepare_failed")
        self.assertEqual(snapshot["new_corner_end_age_sec"], 900)
        self.assertEqual(snapshot["prepare_summary"],
                         "geography-world-view:material_unavailable/production/missing_keys/870s")
        self.assertEqual(len(assessment["abnormal"]), 1)
        row = assessment["abnormal"][0]
        self.assertEqual(row["prepare_status"], "material_unavailable")
        self.assertEqual(row["prepare_stage"], "production")
        self.assertEqual(row["prepare_reason"], "missing_keys")
        body = health.render_abnormal_body(assessment, repo="azumag/docich")
        self.assertIn("prepare_status: `material_unavailable`", body)
        self.assertIn("prepare_reason: `missing_keys`", body)

    def test_prepare_summary_projects_fixed_discovery_failure_reason(self):
        document = base_document(states={
            "new_corner_prepare": {
                "present": True,
                "readable": True,
                "status": "material_unavailable",
                "stage": "discovery",
                "reason": "search_transport_failure",
                "game": "research-paper-view",
                "age_sec": 120,
            },
        })
        self.assertEqual(
            health.assess(document)["snapshot"]["prepare_summary"],
            "research-paper-view:material_unavailable/discovery/search_transport_failure/120s",
        )


    def test_prepare_search_backend_provenance_is_fixed_and_rendered(self):
        document = base_document(
            states={
                "new_corner": {
                    "readable": True,
                    "status": "interrupted",
                    "game": "research-paper-view",
                    "completed_at": NOW - 900,
                    "end_reason": "switch-terminal-before-corner-active",
                    "start_failure_code": "prepare_failed",
                },
                "new_corner_prepare": {
                    "present": True,
                    "readable": True,
                    "status": "material_unavailable",
                    "stage": "discovery",
                    "reason": "search_rate_limited",
                    "game": "research-paper-view",
                    "age_sec": 870,
                    "search_backends": ["arxiv", "wikipedia", "DO-NOT-PUBLISH"],
                    "search_fallback_reasons": ["search_rate_limited", "free-text"],
                    "search_attempted_backends": ["exa", "arxiv", "wikipedia"],
                },
            },
        )
        assessment = health.assess(document)
        row = assessment["abnormal"][0]
        self.assertEqual(row["prepare_search_backends"], ["arxiv", "wikipedia"])
        self.assertEqual(row["prepare_search_fallback_reasons"], ["search_rate_limited"])
        self.assertEqual(row["prepare_search_attempted_backends"], ["exa", "arxiv", "wikipedia"])
        body = health.render_abnormal_body(assessment, repo="azumag/docich")
        self.assertIn("search_backends: `arxiv,wikipedia`", body)
        self.assertIn("search_fallback_reasons: `search_rate_limited`", body)
        self.assertIn("search_attempted_backends: `exa,arxiv,wikipedia`", body)
        self.assertNotIn("DO-NOT-PUBLISH", body)
        self.assertNotIn("free-text", body)

    def test_prepare_evidence_does_not_attach_to_a_different_new_corner_game(self):
        document = base_document(
            states={
                "new_corner": {
                    "readable": True,
                    "status": "interrupted",
                    "game": "geography-world-view",
                    "completed_at": NOW - 900,
                    "end_reason": "switch-terminal-before-corner-active",
                    "start_failure_code": "prepare_failed",
                },
                "new_corner_prepare": {
                    "present": True,
                    "readable": True,
                    "status": "generation_failed",
                    "stage": "production",
                    "game": "english-view",
                    "age_sec": 870,
                },
            },
        )
        row = health.assess(document)["abnormal"][0]
        self.assertNotIn("prepare_status", row)

    def test_v2_entries_attach_per_game_despite_other_corner_success(self):
        # docich#7401: the shared single-slot file let a successful
        # research-paper prepare overwrite the ai-civ failure evidence within
        # one rotation cycle, and the alert could never name the failing stage.
        document = base_document(
            states={
                "new_corner": {
                    "readable": True,
                    "status": "interrupted",
                    "game": "ai-civilization-observer-view",
                    "completed_at": NOW - 900,
                    "end_reason": "switch-terminal-before-corner-active",
                    "start_failure_code": "prepare_failed",
                },
                "new_corner_prepare": {
                    "present": True,
                    "readable": True,
                    "entries": {
                        "ai-civilization-observer-view": {
                            "status": "material_unavailable",
                            "stage": "material",
                            "game": "ai-civilization-observer-view",
                            "age_sec": 870,
                        },
                        "research-paper-view": {
                            "status": "ok",
                            "stage": "production",
                            "game": "research-paper-view",
                            "age_sec": 30,
                        },
                    },
                },
            },
        )
        assessment = health.assess(document)
        row = assessment["abnormal"][0]
        self.assertEqual(row["prepare_status"], "material_unavailable")
        self.assertEqual(row["prepare_stage"], "material")
        self.assertEqual(row["prepare_age_sec"], 870)
        self.assertEqual(
            assessment["snapshot"]["prepare_summary"],
            "ai-civilization-observer-view:material_unavailable/material/-/870s,"
            "research-paper-view:ok/production/-/30s",
        )

    def test_prepare_summary_redacts_unknown_reason_and_missing_age(self):
        document = base_document(states={
            "new_corner_prepare": {
                "present": True,
                "readable": True,
                "status": "invalid_output",
                "stage": "draft",
                "reason": "DO-NOT-PUBLISH",
                "game": "geography-world-view",
            },
        })
        self.assertEqual(
            health.assess(document)["snapshot"]["prepare_summary"],
            "geography-world-view:invalid_output/draft/-/-",
        )
        self.assertNotIn(
            "DO-NOT-PUBLISH",
            health.assess(document)["snapshot"]["prepare_summary"],
        )

    def test_missing_or_unreadable_rotation_is_unavailable(self):
        for document in (
            {},
            {"diagnostics": {"corners": {}}},
            {"diagnostics": {"corners": {"corner_rotation": {
                "present": False, "readable": False}}}},
        ):
            assessment = health.assess(document)
            self.assertFalse(assessment["available"])
            self.assertEqual(assessment["abnormal"], [])
            self.assertEqual(assessment["rotation"], [])

    def test_failed_corner_state_is_reported_with_fixed_fields(self):
        assessment = health.assess(base_document(states={
            "retro_corner": {
                "readable": True,
                "status": "failed",
                "game": "nsnake",
                "started_at": NOW - 3600,
                "completed_at": NOW - 900,
                "recovery_required": True,
                "last_error": "DO-NOT-PUBLISH",
                "last_error_code": "recovery_required",
            },
        }))
        self.assertEqual(len(assessment["abnormal"]), 1)
        row = assessment["abnormal"][0]
        self.assertEqual(row["corner"], "retro_corner")
        self.assertEqual(row["game"], "nsnake")
        self.assertEqual(row["source"], "state")
        self.assertEqual(row["age_sec"], 900)
        self.assertIs(row["recovery_required"], True)
        body = health.render_abnormal_body(assessment, repo="azumag/docich")
        self.assertIn("retro_corner", body)
        self.assertIn("nsnake", body)
        self.assertIn("状態ファイルが failed", body)
        self.assertIn("要復旧: yes", body)
        self.assertNotIn("DO-NOT-PUBLISH", body)

    def test_transient_failed_state_waits_for_the_grace_window(self):
        assessment = health.assess(base_document(states={
            "weather_corner": {
                "readable": True,
                "status": "failed",
                "completed_at": NOW - 60,
                "recovery_required": False,
            },
        }))
        self.assertEqual(assessment["abnormal"], [])

    def test_old_failed_state_is_ignored_unless_it_needs_recovery(self):
        old = {
            "readable": True,
            "status": "failed",
            "completed_at": NOW - health.FAILED_STATE_MAX_AGE_SECONDS - 60,
            "recovery_required": False,
        }
        self.assertEqual(
            health.assess(base_document(states={"weather_corner": old}))["abnormal"], []
        )
        old["recovery_required"] = True
        self.assertEqual(
            len(health.assess(base_document(states={"weather_corner": old}))["abnormal"]), 1
        )

    def test_weather_completed_abnormal_end_reason_is_reported_with_audio_fields(self):
        assessment = health.assess(base_document(states={
            "weather_corner": {
                "readable": True,
                "status": "completed",
                "completed_at": NOW - 900,
                "end_reason": "audio-unavailable",
                "audio_delivery_status": "failed",
                "audio_delivery_reason": "request-invalid",
                "audio_next_index": 0,
            },
        }))
        self.assertEqual(len(assessment["abnormal"]), 1)
        row = assessment["abnormal"][0]
        self.assertEqual(row["corner"], "weather_corner")
        self.assertEqual(row["state_status"], "completed")
        self.assertEqual(row["end_reason"], "audio-unavailable")
        self.assertEqual(row["audio_delivery_status"], "failed")
        self.assertEqual(row["audio_delivery_reason"], "request-invalid")
        self.assertEqual(row["audio_next_index"], 0)
        body = health.render_abnormal_body(assessment, repo="azumag/docich")
        self.assertIn("end_reason: `audio-unavailable`", body)
        self.assertIn("audio_delivery_status: `failed`", body)
        self.assertIn("audio_delivery_reason: `request-invalid`", body)
        self.assertIn("audio_next_index: 0", body)

    def test_weather_interrupted_before_start_end_reasons_are_reported(self):
        for end_reason in sorted(health.WEATHER_ABNORMAL_INTERRUPTED_END_REASONS):
            with self.subTest(end_reason=end_reason):
                assessment = health.assess(base_document(states={
                    "weather_corner": {
                        "readable": True,
                        "status": "interrupted",
                        "completed_at": NOW - 900,
                        "end_reason": end_reason,
                        "audio_delivery_status": "stopped",
                        "audio_delivery_reason": "interrupted:playback_interrupted",
                        "audio_next_index": 3,
                    },
                }))
                self.assertEqual(len(assessment["abnormal"]), 1)
                row = assessment["abnormal"][0]
                self.assertEqual(row["state_status"], "interrupted")
                self.assertEqual(row["end_reason"], end_reason)
                self.assertEqual(row["audio_delivery_reason"], "interrupted:playback_interrupted")

    def test_weather_abnormal_end_reason_respects_grace_and_recent_window(self):
        state = {
            "readable": True,
            "status": "completed",
            "end_reason": "forecast-expired",
        }
        state["completed_at"] = NOW - 60
        fresh = health.assess(base_document(states={"weather_corner": dict(state)}))
        self.assertEqual(fresh["abnormal"], [])

        state["completed_at"] = NOW - health.RECENT_RELEASED_FAILURE_SECONDS - 60
        old = health.assess(base_document(states={"weather_corner": dict(state)}))
        self.assertEqual(old["abnormal"], [])

        state["completed_at"] = NOW - health.RECENT_RELEASED_FAILURE_SECONDS
        boundary = health.assess(base_document(states={"weather_corner": dict(state)}))
        self.assertEqual(len(boundary["abnormal"]), 1)

    def test_weather_normal_end_reasons_are_not_reported(self):
        for status, end_reason in (
            ("completed", "audio-completed"),
            ("completed", "duration"),
            ("completed", "manual"),
            ("interrupted", "operator-stopped-before-start"),
        ):
            with self.subTest(status=status, end_reason=end_reason):
                assessment = health.assess(base_document(states={
                    "weather_corner": {
                        "readable": True,
                        "status": status,
                        "completed_at": NOW - 900,
                        "end_reason": end_reason,
                    },
                }))
                self.assertEqual(assessment["abnormal"], [])

    def test_weather_alert_sanitizes_unknown_audio_fields(self):
        assessment = health.assess(base_document(states={
            "weather_corner": {
                "readable": True,
                "status": "completed",
                "completed_at": NOW - 900,
                "end_reason": "audio-unavailable",
                "audio_delivery_status": "DO-NOT-PUBLISH-STATUS",
                "audio_delivery_reason": "rejected:DO-NOT-PUBLISH-REASON",
                "audio_next_index": 99,
            },
        }))
        row = assessment["abnormal"][0]
        self.assertEqual(row["audio_delivery_status"], "unknown")
        self.assertEqual(row["audio_delivery_reason"], "unknown")
        self.assertIsNone(row["audio_next_index"])
        rendered = json.dumps(assessment) + health.render_abnormal_body(
            assessment, repo="azumag/docich"
        )
        self.assertNotIn("DO-NOT-PUBLISH", rendered)

    @staticmethod
    def _start_failed(corner="soren91_corner", *, age=600, **overrides):
        entry = {
            "readable": True,
            "status": "interrupted",
            "game": "soren91",
            "completed_at": NOW - age,
            "end_reason": "switch-terminal-before-corner-active",
            "start_failure_code": "readiness_timeout",
            "recovery_required": False,
        }
        entry.update(overrides)
        return health.assess(base_document(states={corner: entry}))

    def test_start_failure_is_reported_for_every_covered_corner_and_code(self):
        for corner in (
            "retro_corner", "retro_corner_manual", "soren91_corner",
            "soren91_corner_manual", "nethack_corner", "nethack_corner_manual",
            "new_corner",
        ):
            for code in (
                "readiness_timeout", "start_failed", "agent_start_failed",
                "prepare_failed", "rollback_failed", "timeout",
            ):
                with self.subTest(corner=corner, code=code):
                    assessment = self._start_failed(corner, start_failure_code=code)
                    [row] = assessment["abnormal"]
                    self.assertEqual(row["corner"], corner)
                    self.assertEqual(row["start_failure_code"], code)
                    body = health.render_abnormal_body(assessment, repo="azumag/docich")
                    self.assertIn("開始前に切替が失敗しコーナー未開始", body)
                    self.assertIn(f"start_failure_code: `{code}`", body)
                    self.assertIn(
                        "end_reason: `switch-terminal-before-corner-active`", body)

    def test_start_failure_respects_grace_and_recent_window(self):
        self.assertEqual(self._start_failed(age=240)["abnormal"], [])
        self.assertEqual(len(self._start_failed(age=600)["abnormal"]), 1)
        self.assertEqual(self._start_failed(age=25 * 3600)["abnormal"], [])

    def test_start_failure_without_a_timestamp_is_not_reported(self):
        self.assertEqual(self._start_failed(completed_at=None)["abnormal"], [])

    def test_start_failure_ignores_other_codes_reasons_and_statuses(self):
        for overrides in (
            {"start_failure_code": "source_fence_lost"},
            {"start_failure_code": "busy"},
            {"start_failure_code": None},
            {"start_failure_code": "DO-NOT-PUBLISH"},
            {"start_failure_code": ["timeout"]},
            {"end_reason": "operator-stopped-before-start"},
            {"end_reason": "start-deadline-expired"},
            {"end_reason": None},
            {"status": "completed"},
            {"readable": False},
        ):
            with self.subTest(overrides=overrides):
                self.assertEqual(self._start_failed(**overrides)["abnormal"], [])

    def test_start_failure_is_limited_to_state_files_that_record_the_code(self):
        for corner in ("tsuitate_corner", "weather_corner", "mystery_corner",
                       "paper_corner"):
            with self.subTest(corner=corner):
                self.assertEqual(self._start_failed(corner)["abnormal"], [])

    def test_quiesce_failed_start_has_its_own_label(self):
        assessment = self._start_failed(start_failure_code="quiesce_failed")
        body = health.render_abnormal_body(assessment, repo="azumag/docich")
        self.assertIn("前ゲームの区切り待ちが失敗しコーナー未開始", body)
        self.assertNotIn("開始前に切替が失敗しコーナー未開始", body)

    def test_start_failure_body_contains_no_free_text(self):
        assessment = self._start_failed(
            last_error="DO-NOT-PUBLISH-ERROR",
            switch_error_code="DO-NOT-PUBLISH-CODE",
            presentation_failure_reason="DO-NOT-PUBLISH-REASON",
            presentation_failure={"reason": "DO-NOT-PUBLISH-NESTED"},
        )
        self.assertEqual(len(assessment["abnormal"]), 1)
        body = health.render_abnormal_body(assessment, repo="azumag/docich")
        self.assertNotIn("DO-NOT-PUBLISH", body)

    def test_start_failure_vocabulary_matches_diagnostics(self):
        from ops.vm_actions import collect_diagnostics

        self.assertEqual(health.SWITCH_ERROR_CODES, collect_diagnostics.SWITCH_ERROR_CODES)
        self.assertLessEqual(
            health.START_FAILURE_ABNORMAL_CODES | health.START_FAILURE_BOUNDARY_CODES,
            health.SWITCH_ERROR_CODES,
        )
        self.assertLessEqual(health.START_FAILURE_CORNERS, set(health.CORNER_STATE_NAMES))
        self.assertLessEqual(
            set(health.CORNER_STATE_NAMES), set(collect_diagnostics.CORNER_STATE_FILES))
        self.assertEqual(health.CORNER_STATE_NAMES,
                         collect_diagnostics.CORNER_HEALTH_STATE_NAMES)
        self.assertEqual(health.CORNER_STATE_WIRE_SCHEMA,
                         collect_diagnostics.CORNER_STATE_WIRE_SCHEMA)
        self.assertEqual(health.CORNER_STATE_WIRE_FIELDS,
                         collect_diagnostics.CORNER_STATE_WIRE_FIELDS)

    def test_recent_released_failure_is_reported_then_ages_out(self):
        recent = health.assess(base_document(rotation={"failed_corners": [{
            "corner": "mystery",
            "at": NOW - 600,
            "resolution": "released-unverified",
            "reason_code": "failed-corner-slot-released",
            "error_kind": "execution-error",
        }]}))
        self.assertEqual(len(recent["abnormal"]), 1)
        row = recent["abnormal"][0]
        self.assertEqual(row["corner"], "mystery")
        self.assertEqual(row["source"], "rotation-audit")
        self.assertEqual(row["resolution"], "released-unverified")
        self.assertEqual(row["reason_code"], "failed-corner-slot-released")
        self.assertEqual(row["error_kind"], "execution-error")

        old = health.assess(base_document(rotation={"failed_corners": [{
            "corner": "mystery",
            "at": NOW - health.RECENT_RELEASED_FAILURE_SECONDS - 600,
            "resolution": "released-unverified",
        }]}))
        self.assertEqual(old["abnormal"], [])

    def test_verified_released_failure_uses_the_same_24h_audit_retention(self):
        rotation = {"failed_corners": [{
            "corner": "tsuitate",
            "at": NOW - 600,
            "resolution": "released",
            "reason_code": "execution-or-state-unverified",
            "error_kind": "execution-error",
        }]}
        recent = health.assess(base_document(rotation=rotation))
        self.assertEqual(len(recent["abnormal"]), 1)
        row = recent["abnormal"][0]
        self.assertEqual(row["resolution"], "released")
        self.assertEqual(row["reason_code"], "execution-or-state-unverified")
        self.assertEqual(health._abnormal_label(row), "解放確認済みの失敗を記録してローテーションを継続")

        old_rotation = {"failed_corners": [{
            "corner": "tsuitate",
            "at": NOW - health.RECENT_RELEASED_FAILURE_SECONDS - 600,
            "resolution": "released",
            "reason_code": "execution-or-state-unverified",
            "error_kind": "execution-error",
        }]}
        old = health.assess(base_document(rotation=old_rotation))
        self.assertEqual(old["abnormal"], [])

    def test_released_resolution_vocabulary_matches_diagnostics(self):
        from ops.vm_actions import collect_diagnostics

        self.assertEqual(health.FAILED_CORNER_RESOLUTIONS,
                         collect_diagnostics.ROTATION_FAILED_CORNER_RESOLUTIONS)

    def test_released_audit_row_is_suppressed_after_a_later_clean_completion(self):
        audit_at = NOW - 3600
        rotation = {"failed_corners": [{
            "corner": "nethack",
            "at": audit_at,
            "resolution": "released-unverified",
            "reason_code": "failed-corner-slot-released",
            "error_kind": "execution-error",
        }]}
        completed = {
            "readable": True,
            "status": "completed",
            "game": "nethack",
            "started_at": audit_at + 60,
            "completed_at": audit_at + 600,
            "recovery_required": False,
        }
        assessment = health.assess(base_document(
            rotation=rotation,
            states={"nethack_corner": completed},
        ))
        self.assertEqual(assessment["abnormal"], [])

        older_completion = dict(completed, completed_at=audit_at - 1)
        still_current = health.assess(base_document(
            rotation=rotation,
            states={"nethack_corner": older_completion},
        ))
        self.assertEqual(len(still_current["abnormal"]), 1)

    def test_hard_ceiling_corner_states_fallback_suppresses_a_released_row(self):
        audit_at = NOW - 3600
        document = base_document(rotation={"failed_corners": [{
            "corner": "nethack",
            "at": audit_at,
            "resolution": "released-unverified",
            "reason_code": "failed-corner-slot-released",
            "error_kind": "execution-error",
        }]})
        corners = document["diagnostics"]["corners"]
        rotation = corners["corner_rotation"]
        rotation["corner_states"] = {
            "nethack_corner": {
                "present": True,
                "readable": True,
                "status": "completed",
                "game": "nethack",
                "started_at": audit_at + 60,
                "completed_at": audit_at + 600,
                "recovery_required": False,
            },
        }
        document["diagnostics"]["corners"] = {
            "status": "output_omitted",
            "reason": "hard_ceiling",
            "corner_rotation": rotation,
        }
        assessment = health.assess(document)
        self.assertEqual(assessment["abnormal"], [])

    def test_collector_hard_ceiling_output_clears_a_released_row(self):
        from ops.vm_actions import collect_diagnostics as collector

        audit_at = NOW - 3600
        corners = {
            "state_dir_found": True,
            "game_switch": {
                "present": True, "readable": True, "phase": "ready",
                "active_game": "hanjuku-hero",
            },
            "corner_rotation": {
                "present": True, "readable": True, "status": "waiting",
                "failed_corners": [{
                    "corner": "nethack",
                    "at": audit_at,
                    "resolution": "released-unverified",
                    "reason_code": "failed-corner-slot-released",
                    "error_kind": "execution-error",
                }],
            },
            "nethack_corner": {
                "present": True, "readable": True, "status": "completed",
                "game": "nethack", "started_at": audit_at + 60,
                "completed_at": audit_at + 600, "recovery_required": False,
            },
        }
        for index in range(160):
            corners[f"pad_{index:03d}"] = {
                "present": True, "readable": True, "status": "failed",
                "game": "nsnake", "evidence": "z" * 400,
            }
        payload = {
            "meta": {"docich_head": "0" * 40},
            "ai": {"recent_events": [], "anomalous_components": {}},
            "workers": {"details": {}},
            "soren91_drop_profile": {
                "profileStatus": "ok", "groups": {}, "games": [],
                "slowest": [], "omittedComparisonGroups": 0,
                "omittedGameGroups": 0,
            },
            "corners": corners,
            "storage_breakdown": {"filler": "w" * (44 * 1024)},
        }
        decoded = json.loads(collector._diagnostics_budget(payload))
        self.assertEqual(decoded["corners"]["status"], "output_omitted")
        self.assertEqual(decoded["corners"]["reason"], "hard_ceiling")
        self.assertIn("nethack_corner", decoded["corners"]["corner_rotation"]["corner_states"])
        assessment = health.assess(decoded, now=NOW)
        self.assertEqual(assessment["abnormal"], [])

    def test_hard_ceiling_corner_states_fallback_keeps_weather_alertable(self):
        document = base_document()
        corners = document["diagnostics"]["corners"]
        rotation = corners["corner_rotation"]
        rotation["corner_states"] = {
            "weather_corner": {
                "present": True,
                "readable": True,
                "status": "completed",
                "completed_at": NOW - 900,
                "end_reason": "audio-unavailable",
                "audio_delivery_status": "failed",
                "audio_delivery_reason": "request-invalid",
                "audio_next_index": 0,
            },
        }
        document["diagnostics"]["corners"] = {
            "status": "output_omitted",
            "reason": "hard_ceiling",
            "corner_rotation": rotation,
        }
        assessment = health.assess(document)
        self.assertEqual(len(assessment["abnormal"]), 1)
        row = assessment["abnormal"][0]
        self.assertEqual(row["corner"], "weather_corner")
        self.assertEqual(row["end_reason"], "audio-unavailable")
        self.assertEqual(row["audio_delivery_status"], "failed")
        self.assertEqual(row["audio_delivery_reason"], "request-invalid")

    def test_released_audit_row_survives_abnormal_or_incomplete_later_states(self):
        audit_at = NOW - 3600
        rotation = {"failed_corners": [{
            "corner": "nethack",
            "at": audit_at,
            "resolution": "released-unverified",
        }]}
        for state in (
            {"status": "failed", "game": "nethack", "completed_at": audit_at + 600},
            {"status": "interrupted", "game": "nethack", "completed_at": audit_at + 600},
            {"status": "completed", "game": "nethack", "completed_at": audit_at + 600,
             "recovery_required": True},
            {"status": "completed", "game": "nethack", "started_at": audit_at + 600},
        ):
            with self.subTest(state=state):
                state.setdefault("readable", True)
                assessment = health.assess(base_document(
                    rotation=rotation,
                    states={"nethack_corner": state},
                ))
                self.assertEqual(len(assessment["abnormal"]), 1)

    def test_recovery_required_audit_row_is_current_only_while_latched(self):
        row = {
            "corner": "weather",
            "at": NOW - 3 * 86400,
            "resolution": "recovery-required",
            "reason_code": "terminal-owner-absent",
            "error_kind": "execution-unverified",
        }
        latched = health.assess(base_document(rotation={
            "status": "recovery_required",
            "failed_corners": [row],
        }))
        self.assertEqual(len(latched["abnormal"]), 1)
        self.assertIs(latched["abnormal"][0]["recovery_required"], True)

        resolved = health.assess(base_document(rotation={
            "status": "waiting",
            "failed_corners": [row],
        }))
        self.assertEqual(resolved["abnormal"], [])

    def test_audit_row_merges_into_the_matching_state_failure(self):
        assessment = health.assess(base_document(
            rotation={
                "status": "waiting",
                "failed_corners": [{
                    "corner": "nethack",
                    "at": NOW - 3 * 86400,
                    "resolution": "recovery-required",
                    "reason_code": "restore-recovery-exhausted",
                    "error_kind": "execution-error",
                }],
            },
            states={
                "nethack_corner": {
                    "readable": True,
                    "status": "failed",
                    "game": "nethack",
                    "completed_at": NOW - 3 * 86400,
                },
            },
        ))
        self.assertEqual(len(assessment["abnormal"]), 1)
        row = assessment["abnormal"][0]
        self.assertEqual(row["corner"], "nethack_corner")
        self.assertEqual(row["game"], "nethack")
        self.assertEqual(row["reason_code"], "restore-recovery-exhausted")
        self.assertEqual(row["error_kind"], "execution-error")
        self.assertIs(row["recovery_required"], True)

    def test_older_audit_row_does_not_relabel_a_newer_state_failure(self):
        assessment = health.assess(base_document(
            rotation={
                "status": "waiting",
                "failed_corners": [{
                    "corner": "nethack",
                    "at": NOW - 3 * 86400,
                    "resolution": "released-unverified",
                    "reason_code": "failed-corner-slot-released",
                    "error_kind": "execution-error",
                }],
            },
            states={
                "nethack_corner": {
                    "readable": True,
                    "status": "failed",
                    "game": "nethack",
                    "completed_at": NOW - 3600,
                },
            },
        ))
        self.assertEqual(len(assessment["abnormal"]), 1)
        row = assessment["abnormal"][0]
        self.assertEqual(row["corner"], "nethack_corner")
        self.assertEqual(row["age_sec"], 3600)
        self.assertIsNone(row["reason_code"])
        self.assertIsNone(row["error_kind"])

    def test_latched_rotation_reports_pending_identity(self):
        assessment = health.assess(base_document(rotation={
            "status": "recovery_required",
            "error_kind": "execution-unverified",
            "pending": True,
            "pending_corner": "hanjuku-hero",
            "pending_phase": "dispatched",
            "pending_age_sec": 1200,
            "pending_owner": "none",
        }))
        rows = {row["code"]: row for row in assessment["rotation"]}
        self.assertEqual(rows["latched"]["pending_corner"], "hanjuku-hero")
        self.assertEqual(rows["latched"]["pending_phase"], "dispatched")
        self.assertEqual(rows["latched"]["pending_age_sec"], 1200)
        self.assertEqual(rows["latched"]["pending_owner"], "none")
        body = health.render_rotation_body(assessment, repo="azumag/docich")
        self.assertIn("recovery_required", body)
        self.assertIn("hanjuku-hero", body)

    def test_invalid_rotation_state_is_reported(self):
        running_without_owner = health.assess(base_document(rotation={
            "status": "running",
            "pending": False,
            "manual_pending": False,
        }))
        self.assertEqual(
            [row["code"] for row in running_without_owner["rotation"]], ["invalid_state"]
        )

        malformed_status = health.assess(base_document(rotation={
            "status": ["not-a-string"],
        }))
        self.assertIn(
            "invalid_state", [row["code"] for row in malformed_status["rotation"]]
        )

        both_reservations = health.assess(base_document(rotation={
            "status": "waiting",
            "pending": True,
            "manual_pending": True,
            "pending_corner": "mystery",
        }))
        self.assertIn(
            "invalid_state", [row["code"] for row in both_reservations["rotation"]]
        )

    def test_waiting_overdue_is_reported_only_without_a_reservation(self):
        assessment = health.assess(base_document(
            rotation={
                "status": "waiting",
                "reason": "other-corner-needs-finish-or-recovery",
                "waiting_overdue": True,
                "overdue_sec": 3600,
                "reason_age_sec": 4000,
            },
            states={
                "retro_corner": {
                    "readable": True,
                    "status": "restoring",
                    "game": "PRIVATE-GAME",
                    "started_at": NOW - 120,
                },
            },
        ))
        codes = [row["code"] for row in assessment["rotation"]]
        self.assertIn("waiting_overdue", codes)
        row = next(row for row in assessment["rotation"] if row["code"] == "waiting_overdue")
        self.assertEqual(row["rotation_reason"], "other-corner-needs-finish-or-recovery")
        self.assertEqual(row["busy_states"], "retro_corner:restoring/120s")
        self.assertNotIn("PRIVATE-GAME", json.dumps(assessment))
        self.assertEqual(assessment["snapshot"]["rotation_reason"], "other-corner-needs-finish-or-recovery")
        self.assertEqual(assessment["snapshot"]["busy_states"], "retro_corner:restoring/120s")
        body = health.render_rotation_body(assessment, repo="azumag/docich")
        self.assertIn("待機理由: `other-corner-needs-finish-or-recovery`", body)
        self.assertIn("busy状態: retro_corner:restoring/120s", body)

        assessment = health.assess(base_document(rotation={
            "status": "waiting",
            "waiting_overdue": True,
            "overdue_sec": 3600,
            "reason_age_sec": 4000,
            "reason": "other-corner-needs-finish-or-recovery",
        }, states={
            "retro_corner": {
                "readable": True,
                "status": "active",
                "game": "hanjuku-speedrun",
                "started_at": NOW - 120,
            },
        }))
        row = next(row for row in assessment["rotation"] if row["code"] == "waiting_overdue")
        self.assertEqual(row["busy_states"], "retro_corner(hanjuku-speedrun):active/120s")
        self.assertEqual(assessment["snapshot"]["busy_states"], "retro_corner(hanjuku-speedrun):active/120s")
        self.assertNotIn("PRIVATE-GAME", body)

        assessment = health.assess(base_document(rotation={
            "status": "waiting",
            "waiting_overdue": True,
            "overdue_sec": 3600,
            "reason_age_sec": 4000,
            "pending": True,
            "pending_owner": "retro_corner",
            "pending_age_sec": 3600,
        }))
        codes = [row["code"] for row in assessment["rotation"]]
        self.assertNotIn("waiting_overdue", codes)

    def test_released_owner_unretired_reports_safe_corner_ids_only(self):
        assessment = health.assess(base_document(rotation={
            "excluded": {
                "mystery": "released-owner-unretired",
                "weather": "disabled-or-paused",
                "DO NOT PUBLISH": "released-owner-unretired",
            },
        }))
        rows = {row["code"]: row for row in assessment["rotation"]}
        self.assertEqual(rows["released_owner_unretired"]["corners"], ["mystery"])
        self.assertNotIn("DO NOT PUBLISH", json.dumps(assessment))

    def test_timer_inactive_needs_enabled_and_stale(self):
        assessment = health.assess(base_document(
            timer={"active": False, "enabled": True},
            rotation={"last_seen_at": NOW - health.TIMER_INACTIVE_GRACE_SECONDS - 60},
        ))
        self.assertIn("timer_inactive", [row["code"] for row in assessment["rotation"]])

        fresh = health.assess(base_document(
            timer={"active": False, "enabled": True},
            rotation={"last_seen_at": NOW - 60},
        ))
        self.assertNotIn("timer_inactive", [row["code"] for row in fresh["rotation"]])

        disabled = health.assess(base_document(
            timer={"active": False, "enabled": False},
            rotation={"last_seen_at": NOW - 86400},
        ))
        self.assertNotIn("timer_inactive", [row["code"] for row in disabled["rotation"]])

    def test_duplicate_rotation_owner_is_reported(self):
        assessment = health.assess(base_document(timer={
            "active": True,
            "enabled": True,
            "duplicate_owner": True,
            "system_legacy": {
                "service_active": True,
                "service_enabled": True,
                "timer_active": False,
                "timer_enabled": True,
            },
        }))
        rows = {row["code"]: row for row in assessment["rotation"]}
        self.assertIn("rotation_owner_duplicate", rows)
        self.assertIs(rows["rotation_owner_duplicate"]["legacy_service_active"], True)
        self.assertIs(rows["rotation_owner_duplicate"]["legacy_timer_active"], False)
        self.assertIs(rows["rotation_owner_duplicate"]["canonical_timer_active"], True)
        self.assertNotIn("docich", json.dumps(assessment))

    def test_stalled_tick_is_reported_for_a_free_slot(self):
        assessment = health.assess(base_document(rotation={
            "status": "ready",
            "last_seen_at": NOW - health.STALE_TICK_SECONDS - 60,
        }))
        self.assertIn("stalled", [row["code"] for row in assessment["rotation"]])

    def test_pending_without_an_owner_is_reported_after_the_threshold(self):
        assessment = health.assess(base_document(rotation={
            "pending": True,
            "pending_corner": "mystery",
            "pending_phase": "selected",
            "pending_age_sec": health.PENDING_UNOWNED_SECONDS,
            "pending_owner": "absent",
        }))
        rows = {row["code"]: row for row in assessment["rotation"]}
        self.assertEqual(rows["pending_unowned"]["pending_corner"], "mystery")
        self.assertEqual(rows["pending_unowned"]["pending_owner"], "absent")

        owned = health.assess(base_document(rotation={
            "pending": True,
            "pending_corner": "mystery",
            "pending_phase": "dispatched",
            "pending_age_sec": 86400,
            "pending_owner": "mystery_corner",
        }))
        self.assertNotIn("pending_unowned", [row["code"] for row in owned["rotation"]])

        trpg_owned = health.assess(base_document(rotation={
            "pending": True,
            "pending_corner": "trpg-corner",
            "pending_phase": "dispatched",
            "pending_age_sec": 86400,
            "pending_owner": "trpg_corner",
        }))
        self.assertNotIn("pending_unowned", [row["code"] for row in trpg_owned["rotation"]])

    def test_unknown_pending_age_minus_one_never_looks_fresh_or_old(self):
        assessment = health.assess(base_document(rotation={
            "pending": True,
            "pending_corner": "mystery",
            "pending_phase": "selected",
            "pending_age_sec": -1,
            "pending_owner": "absent",
        }))
        self.assertNotIn("pending_unowned", [row["code"] for row in assessment["rotation"]])

    def test_iso_timestamp_is_accepted_for_corner_state_age(self):
        now = 1_767_227_400.0  # 2026-01-01T00:30:00Z
        assessment = health.assess(
            base_document(states={
                "weather_corner": {
                    "readable": True,
                    "status": "failed",
                    "completed_at": "2026-01-01T00:00:00Z",
                },
            }),
            now=now,
        )
        row = assessment["abnormal"][0]
        self.assertEqual(row["corner"], "weather_corner")
        self.assertIsNotNone(row["age_sec"])

    def test_manual_pending_without_an_owner_is_reported_after_the_threshold(self):
        assessment = health.assess(base_document(rotation={
            "manual_pending": True,
            "manual_pending_corner": "hanjuku-hero",
            "manual_pending_age_sec": health.MANUAL_PENDING_UNOWNED_SECONDS,
            "manual_pending_owner": "none",
        }))
        rows = {row["code"]: row for row in assessment["rotation"]}
        self.assertEqual(
            rows["manual_pending_unowned"]["manual_pending_corner"], "hanjuku-hero"
        )

    def test_body_contains_no_raw_state_text(self):
        document = base_document(
            rotation={
                "status": "recovery_required",
                "reason": "DO-NOT-PUBLISH-REASON",
                "seed": "DO-NOT-PUBLISH-SEED",
                "error_kind": "DO-NOT-PUBLISH-KIND",
                "pending": True,
                "pending_corner": "mystery",
                "pending_phase": "dispatched",
                "pending_age_sec": 1200,
                "pending_owner": "none",
                "failed_corners": [{
                    "corner": "mystery",
                    "at": NOW - 600,
                    "resolution": "released-unverified",
                    "reason_code": "DO-NOT-PUBLISH-CODE",
                    "error_kind": "DO-NOT-PUBLISH-KIND",
                }],
            },
            states={"mystery_corner": {
                "readable": True,
                "status": "failed",
                "completed_at": NOW - 900,
                "last_error": "DO-NOT-PUBLISH-ERROR",
                "prompt": "DO-NOT-PUBLISH-PROMPT",
            }},
        )
        assessment = health.assess(document)
        body = "\n".join((
            health.render_abnormal_body(assessment, repo="azumag/docich"),
            health.render_rotation_body(assessment, repo="azumag/docich"),
        ))
        self.assertNotIn("DO-NOT-PUBLISH", body)
        self.assertIn("unknown", body)


class SyncTests(unittest.TestCase):
    def test_issue_lookup_uses_an_exact_title_search(self):
        gh = FakeGh(issues=[{"number": 12, "title": health.ABNORMAL_TITLE}])
        issues = health._open_issues(gh, "azumag/docich", health.ABNORMAL_TITLE)
        self.assertEqual([item["number"] for item in issues], [12])
        call = gh.calls[0]
        self.assertEqual(call[call.index("--repo") + 1], "azumag/docich")
        self.assertIn("--search", call)
        self.assertIn(f'"{health.ABNORMAL_TITLE}" in:title', call)
        self.assertLess(call.index("--search"), call.index("--limit"))

    def test_creates_one_fixed_title_without_duplicating(self):
        assessment = health.assess(base_document(states={
            "weather_corner": {
                "readable": True,
                "status": "failed",
                "completed_at": NOW - 900,
            },
        }))
        gh = FakeGh()
        result = health.sync_issues(gh, repo="azumag/docich", assessment=assessment)
        self.assertEqual(result["actions"], [
            {"key": "abnormal", "action": "create", "title": health.ABNORMAL_TITLE},
        ])

        gh = FakeGh(issues=[{"number": 12, "title": health.ABNORMAL_TITLE}])
        health.sync_issues(gh, repo="azumag/docich", assessment=assessment)
        self.assertEqual(
            [call[:2] for call in gh.mutations()], [["issue", "edit"]]
        )
        self.assertIn("--body",
                      gh.mutations()[0])
        self.assertFalse(any(call[:2] == ["issue", "create"] for call in gh.calls))

    def test_up_to_date_issue_is_not_edited(self):
        assessment = health.assess(base_document(states={
            "weather_corner": {
                "readable": True,
                "status": "failed",
                "completed_at": NOW - 900,
            },
        }))
        body = health.render_abnormal_body(assessment, repo="azumag/docich")
        gh = FakeGh(issues=[{
            "number": 12,
            "title": health.ABNORMAL_TITLE,
            "body": body,
        }])
        result = health.sync_issues(gh, repo="azumag/docich", assessment=assessment)
        self.assertEqual(result["actions"], [])
        self.assertEqual(gh.mutations(), [])

    def test_recovery_closes_all_matching_open_issues(self):
        gh = FakeGh(issues=[
            {"number": 12, "title": health.ABNORMAL_TITLE},
            {"number": 13, "title": health.ABNORMAL_TITLE},
            {"number": 14, "title": health.ROTATION_TITLE},
        ])
        result = health.sync_issues(
            gh, repo="azumag/docich", assessment=health.assess(base_document())
        )
        closed = sorted(
            action["number"] for action in result["actions"] if action["action"] == "close"
        )
        self.assertEqual(closed, [12, 13, 14])
        self.assertFalse(any(call[:2] == ["issue", "create"] for call in gh.calls))

    def test_rotation_issue_uses_its_own_title(self):
        assessment = health.assess(base_document(rotation={
            "status": "recovery_required",
            "error_kind": "execution-unverified",
        }))
        gh = FakeGh()
        result = health.sync_issues(gh, repo="azumag/docich", assessment=assessment)
        self.assertEqual(result["actions"], [
            {"key": "rotation", "action": "create", "title": health.ROTATION_TITLE},
        ])

    def test_dry_run_does_not_mutate(self):
        assessment = health.assess(base_document(states={
            "weather_corner": {
                "readable": True,
                "status": "failed",
                "completed_at": NOW - 900,
            },
        }))
        gh = FakeGh(issues=[{"number": 12, "title": health.ABNORMAL_TITLE}])
        health.sync_issues(
            gh, repo="azumag/docich", assessment=assessment, dry_run=True
        )
        self.assertEqual(gh.mutations(), [])

    def test_unavailable_assessment_never_mutates(self):
        gh = FakeGh(issues=[{"number": 12, "title": health.ABNORMAL_TITLE}])
        with self.assertRaises(health.QueryError):
            health.sync_issues(
                gh, repo="azumag/docich", assessment=health.assess({})
            )
        self.assertEqual(gh.calls, [])


class RunTests(unittest.TestCase):
    def _write(self, document):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "diagnostics.json"
        path.write_text(json.dumps(document), encoding="utf-8")
        return path

    def test_healthy_run_is_ok(self):
        path = self._write(base_document())
        gh = FakeGh()
        logs = []
        self.assertEqual(
            health.run(gh, repo="azumag/docich", diagnostics_path=path, log=logs.append),
            health.EXIT_OK,
        )
        self.assertEqual(gh.mutations(), [])
        snapshot = next(line for line in logs if line.startswith("corner health snapshot: "))
        self.assertIn("last_result=none/unknown", snapshot)
        self.assertIn("rotation_excluded=none", snapshot)
        self.assertIn("toire_go_eligible=unknown", snapshot)
        self.assertIn("trpg_last=none/none", snapshot)
        self.assertIn("trpg_ledger=unknown/unknown/-1", snapshot)
        self.assertIn("trpg_state=absent/none", snapshot)
        self.assertIn("new_corner_end_reason=none", snapshot)
        self.assertIn("new_corner_start_failure=none", snapshot)

    def test_deadline_incident_is_printed_as_sanitized_json_line(self):
        path = self._write(deadline_incident_document())
        logs = []
        self.assertEqual(
            health.run(FakeGh(), repo="azumag/docich", diagnostics_path=path, log=logs.append),
            health.EXIT_OK,
        )
        line = next(line for line in logs if line.startswith("soren deadline incident: "))
        incident = decode_deadline_incident(line.removeprefix("soren deadline incident: "))
        self.assertEqual(incident["incident_id"], "soren-deadline-69d90dc41dd10d885616")
        self.assertEqual(incident["curr_pieces"][1], [1, 11, -3.0, 2.43, 0.982])
        self.assertEqual(incident["decision_risk_top_y_after_drop"], 3.61)
        self.assertEqual(incident["decision_pocket_divergence"], 1.4567)
        self.assertEqual(incident["decision_merge_contact_overlap"], 0.034)
        self.assertEqual(incident["decision_wall_hang_top_y"], 3.52)
        self.assertEqual(incident["decision_covers_nextnext_open_target"], True)
        self.assertEqual(incident["rescue_merge_lane_count"], 2)
        self.assertEqual(incident["rescue_merge_direct_count"], 1)
        self.assertEqual(incident["rescue_merge_best_x"], -0.25)
        self.assertEqual(incident["rescue_merge_best_top_y"], 2.875)
        self.assertEqual(incident["settle_fast_drop"], True)
        self.assertEqual(incident["settle_awake"], 3)
        self.assertEqual(incident["merge_opportunity_outcome"], "selected")

    def test_snapshot_log_includes_fixed_prepare_stage(self):
        path = self._write(base_document(states={
            "new_corner_prepare": {
                "present": True,
                "readable": True,
                "status": "invalid_output",
                "stage": "draft",
                "reason": "json_parse_error",
                "game": "geography-world-view",
                "age_sec": 42,
            },
        }))
        logs = []
        self.assertEqual(
            health.run(FakeGh(), repo="azumag/docich", diagnostics_path=path, log=logs.append),
            health.EXIT_OK,
        )
        snapshot = next(line for line in logs if line.startswith("corner health snapshot: "))
        self.assertIn(
            "prepare=geography-world-view:invalid_output/draft/json_parse_error/42s",
            snapshot,
        )

    def test_snapshot_log_includes_fixed_timetable_skip_summary(self):
        path = self._write(base_document(rotation={
            "timetable_skips": [
                {"corner": "kenbun", "reason": "not-eligible", "at": NOW - 42},
                {"corner": "research-paper", "reason": "reserved-manual", "at": NOW - 7},
            ],
        }))
        logs = []
        self.assertEqual(
            health.run(FakeGh(), repo="azumag/docich", diagnostics_path=path, log=logs.append),
            health.EXIT_OK,
        )
        snapshot = next(line for line in logs if line.startswith("corner health snapshot: "))
        self.assertIn(
            "timetable_skips=kenbun:not-eligible/42s,research-paper:reserved-manual/7s",
            snapshot,
        )

    def test_snapshot_log_includes_pressure_compacted_timetable_skip_count(self):
        path = self._write(base_document(rotation={
            "timetable_skips": [
                {"corner": "kenbun", "reason": "not-eligible", "at": NOW - 42},
            ],
            "timetable_skips_omitted": 3,
        }))
        logs = []
        self.assertEqual(
            health.run(FakeGh(), repo="azumag/docich", diagnostics_path=path, log=logs.append),
            health.EXIT_OK,
        )
        snapshot = next(line for line in logs if line.startswith("corner health snapshot: "))
        self.assertIn("timetable_skips_omitted=3", snapshot)

    def test_snapshot_log_includes_soren_encoder_and_tsuitate_health(self):
        document = base_document(states={
            "soren_game": {"state": "MOVE", "age_sec": 5400, "runner_alive": True},
            "tsuitate_corner": {
                "readable": True,
                "status": "interrupted",
                "switch_error_code": "source_fence_lost",
                "settle_refused_reason": None,
            },
        })
        document["diagnostics"]["encoder"] = {
            "state": "stopped", "progress_age_sec": 4000, "fps": 29.97,
        }
        document["diagnostics"]["soren_bridge_log"] = {
            "anomaly": "move_frozen_bridge_alive",
        }
        document["diagnostics"]["soren_landing_residuals"] = {
            "status": "ok",
            "history_age_sec": 12,
            "overall": {
                "center": {"n": 10, "median": 0.02, "p90": 0.04},
                "collider": {"n": 10, "median": 0.12, "p90": 0.34, "max": 0.56},
                "bbox": {"median": 0.22},
                "risk_collider": {"median": 0.11},
            },
            "by_type": {
                "14": {"center": {"n": 20, "median": -0.31, "p90": 0.21}, "collider": {"n": 20, "median": -0.578}},
                "1": {"center": {"n": 30, "median": 0.11, "p90": 0.42}, "collider": {"n": 30, "median": 0.161}},
            },
            "by_fast_drop": {
                "true": {"center": {"n": 4, "median": -0.2}},
                "false": {"center": {"n": 6, "median": 0.03}},
            },
            "by_crowding": {
                "sparse": {"center": {"n": 2, "median": 0.01, "p90": 0.03}},
                "crowded": {"center": {"n": 8, "median": -0.2, "p90": 0.5}},
            },
            "by_lane": {
                "edge": {"center": {"n": 5, "median": -0.1}},
                "center": {"center": {"n": 5, "median": 0.02}},
            },
            "samples": ["PRIVATE-SAMPLE"],
            "sample_status": "ok",
            "sample_rows_total": 1,
            "sample_rows_invalid": 0,
            "sample_window_count": 1,
            "sample_window_index": 0,
            "sample_row_start": 0,
            "sample_row_count": 1,
            "sample_rows_encoded": "nAAGFnACDBBBABCCpACFGpABDFAACH",
        }
        path = self._write(document)
        logs = []
        self.assertEqual(
            health.run(FakeGh(), repo="azumag/docich", diagnostics_path=path, log=logs.append),
            health.EXIT_OK,
        )
        snapshot = next(line for line in logs if line.startswith("corner health snapshot: "))
        self.assertIn("soren=MOVE/5400s runner_alive=yes", snapshot)
        self.assertIn("encoder=stopped progress_age_sec=4000 fps=29.97", snapshot)
        self.assertIn("bridge_anomaly=move_frozen_bridge_alive", snapshot)
        self.assertIn(
            "tsuitate=interrupted switch_error=source_fence_lost settle_refusal=none",
            snapshot,
        )
        self.assertIn(
            "soren_resid=ok resid_n=10 resid_med=0.12 resid_p90=0.34 "
            "resid_max=0.56 resid_bmed=0.22 resid_rmed=0.11 resid_age=12s",
            snapshot,
        )
        breakdown = next(line for line in logs if line.startswith("soren residual breakdown: "))
        plain_breakdown = (
            "center=10/0.02 "
            "types_collider=1:30/0.161,14:20/-0.578 "
            "types_center=1:30/0.11/0.42,14:20/-0.31/0.21 "
            "fast_center=true:4/-0.2,false:6/0.03 "
            "crowd_center=sparse:2/0.01,crowded:8/-0.2 "
            "crowd_center_p90=sparse:0.03,crowded:0.5 "
            "lane_center=edge:5/-0.1,center:5/0.02"
        )
        self.assertEqual(breakdown, f"soren residual breakdown: {plain_breakdown}")
        encoded = next(line for line in logs if line.startswith("soren residual breakdown encoded: "))
        self.assertEqual(
            encoded,
            "soren residual breakdown encoded: "
            + health.RESIDUAL_ENCODED_PREFIX
            + plain_breakdown.translate(health.DEADLINE_DIGIT_ENCODE),
        )
        self.assertNotRegex(encoded, r"[0-9]")
        sample_line = next(line for line in logs if line.startswith("soren residual samples encoded: "))
        self.assertEqual(
            sample_line,
            "soren residual samples encoded: srs1 1/1 start=0 rows=1 total=1 invalid=0 "
            "data=nAAGFnACDBBBABCCpACFGpABDFAACH",
        )
        self.assertNotIn("PRIVATE-SAMPLE", snapshot)
        self.assertNotIn("PRIVATE-SAMPLE", breakdown)
        self.assertNotIn("PRIVATE-SAMPLE", sample_line)



    def test_soren_residual_sample_chunks_survive_gateway_string_cap(self):
        document = base_document()
        row = "nAAGFnACDBBBABCCpACFGpABDFAACH"
        encoded = row * 17
        document["diagnostics"]["soren_landing_residuals"] = {
            "status": "ok",
            "overall": {"collider": {"n": 17, "median": 0.1}},
            "sample_status": "ok",
            "sample_rows_total": 17,
            "sample_rows_invalid": 0,
            "sample_window_count": 1,
            "sample_window_index": 0,
            "sample_row_start": 0,
            "sample_row_count": 17,
            "sample_rows_encoded_chunks": [encoded[:480], encoded[480:]],
        }
        path = self._write(document)
        logs = []
        self.assertEqual(
            health.run(FakeGh(), repo="azumag/docich", diagnostics_path=path, log=logs.append),
            health.EXIT_OK,
        )
        line = next(line for line in logs if line.startswith("soren residual samples encoded: "))
        self.assertIn("rows=17 total=17 invalid=0", line)
        self.assertTrue(line.endswith("data=" + encoded))

    def test_soren_residual_sample_status_log_uses_fixed_vocabulary(self):
        document = base_document()
        document["diagnostics"]["soren_landing_residuals"] = {
            "status": "ok",
            "overall": {"collider": {"n": 1, "median": 0.1}},
            "sample_status": "schema_mismatch",
            "sample_rows_total": 0,
            "sample_rows_invalid": 0,
            "sample_window_count": 1,
            "sample_window_index": 0,
            "sample_row_start": 0,
            "sample_row_count": 0,
            "sample_rows_encoded": "",
        }
        path = self._write(document)
        logs = []
        self.assertEqual(
            health.run(FakeGh(), repo="azumag/docich", diagnostics_path=path, log=logs.append),
            health.EXIT_OK,
        )
        self.assertIn(
            "soren residual samples encoded: srs1 status=schema_mismatch",
            logs,
        )

    def test_host_metrics_sampler_log_uses_only_fixed_runtime_fields(self):
        document = base_document()
        document["diagnostics"]["host_metrics"] = {
            "status": "ok",
            "newest_age_sec": 61,
            "points_available": 8,
            "runtime": {
                "timer_state": "active",
                "service_state": "inactive",
                "service_result": "success",
                "journal": {"signature": "finished", "refused_record_bytes": None},
            },
        }
        path = self._write(document)
        logs = []
        self.assertEqual(
            health.run(FakeGh(), repo="azumag/docich", diagnostics_path=path, log=logs.append),
            health.EXIT_OK,
        )
        line = next(line for line in logs if line.startswith("host metrics sampler: "))
        self.assertEqual(
            line,
            "host metrics sampler: status=ok newest=61s points=8 timer=active "
            "service=inactive result=success journal=finished refused=-",
        )

    def test_stream_history_log_uses_only_fixed_numeric_ring_samples(self):
        document = base_document()
        document["diagnostics"]["host_metrics"] = {
            "samples": [
                {
                    "age_sec": 120,
                    "stream": ["o", 20.0, 3600.0, 15, 13, 1.0, "o", 7000, 0],
                },
                {
                    "age_sec": 60,
                    "stream": ["o", 20.0, 3644.5, 16, 14, 1.0, "o", 8414, 0],
                },
            ],
        }
        path = self._write(document)
        logs = []
        self.assertEqual(
            health.run(FakeGh(), repo="azumag/docich", diagnostics_path=path, log=logs.append),
            health.EXIT_OK,
        )
        line = next(line for line in logs if line.startswith("stream history snapshot: "))
        self.assertEqual(
            line,
            "stream history snapshot: 60s/eo/ro/br3644.5/fps20/sp1/dup16/drop14/txq8414/retr0,"
            "120s/eo/ro/br3600/fps20/sp1/dup15/drop13/txq7000/retr0",
        )

    def test_stream_history_renders_the_reviewed_quarter_hour_window(self):
        document = base_document()
        document["diagnostics"]["host_metrics"] = {
            "stream_recent": [
                [(20 - index) * 60, "o", 20.0, 3600.0, 15, 13, 1.0, "o", 7000, 0]
                for index in range(20)
            ],
            "samples": [],
        }
        path = self._write(document)
        logs = []
        self.assertEqual(
            health.run(FakeGh(), repo="azumag/docich", diagnostics_path=path, log=logs.append),
            health.EXIT_OK,
        )
        line = next(line for line in logs if line.startswith("stream history snapshot: "))
        parts = line.removeprefix("stream history snapshot: ").split(",")
        self.assertEqual(len(parts), health.STREAM_HISTORY_LIMIT)
        self.assertTrue(parts[0].startswith("60s/"))
        self.assertTrue(parts[-1].startswith("900s/"))

    def test_stream_history_limit_matches_the_diagnostics_projection(self):
        source = (ROOT / "ops/vm_actions/collect_diagnostics.py").read_text(encoding="utf-8")
        self.assertIn("HOST_METRICS_STREAM_RECENT_MAX = 15", source)
        self.assertEqual(health.STREAM_HISTORY_LIMIT, 15)

    def test_stream_history_prefers_hard_ceiling_resilient_recent_rows(self):
        document = base_document()
        document["diagnostics"]["host_metrics"] = {
            "stream_recent": [
                [120, "o", 20.0, 3600.0, 15, 13, 1.0, "o", 7000, 0],
                [60, "o", 20.0, 3644.5, 16, 14, 1.0, "o", 8414, 0],
            ],
            "samples": [],
        }
        path = self._write(document)
        logs = []
        self.assertEqual(
            health.run(FakeGh(), repo="azumag/docich", diagnostics_path=path, log=logs.append),
            health.EXIT_OK,
        )
        line = next(line for line in logs if line.startswith("stream history snapshot: "))
        self.assertEqual(
            line,
            "stream history snapshot: 60s/eo/ro/br3644.5/fps20/sp1/dup16/drop14/txq8414/retr0,"
            "120s/eo/ro/br3600/fps20/sp1/dup15/drop13/txq7000/retr0",
        )

    def test_malformed_diagnostics_leaves_state_untouched(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "diagnostics.json"
        path.write_text("{ not json", encoding="utf-8")
        gh = FakeGh(issues=[{"number": 12, "title": health.ABNORMAL_TITLE}])
        self.assertEqual(
            health.run(gh, repo="azumag/docich", diagnostics_path=path),
            health.EXIT_UNAVAILABLE,
        )
        self.assertEqual(gh.calls, [])

    def test_query_failure_leaves_state_untouched(self):
        path = self._write(base_document(states={
            "weather_corner": {
                "readable": True,
                "status": "failed",
                "completed_at": NOW - 900,
            },
        }))
        gh = FakeGh(fail_query=True)
        self.assertEqual(
            health.run(gh, repo="azumag/docich", diagnostics_path=path),
            health.EXIT_UNAVAILABLE,
        )
        self.assertEqual(gh.mutations(), [])

    def test_publish_failure_is_reported(self):
        path = self._write(base_document(states={
            "weather_corner": {
                "readable": True,
                "status": "failed",
                "completed_at": NOW - 900,
            },
        }))
        gh = FakeGh(fail_publish=True)
        self.assertEqual(
            health.run(gh, repo="azumag/docich", diagnostics_path=path),
            health.EXIT_PUBLISH_FAILED,
        )


    def test_snapshot_log_includes_material_cache_fallback_provenance(self):
        path = self._write(base_document(states={
            "new_corner_prepare": {
                "present": True,
                "readable": True,
                "status": "ok",
                "stage": "production",
                "game": "engineering-view",
                "age_sec": 12,
                "material_cache": "hit",
                "material_cache_reason": "search_rate_limited",
                "material_cache_fallback_count": 1,
            },
        }))
        logs = []
        self.assertEqual(
            health.run(FakeGh(), repo="azumag/docich", diagnostics_path=path, log=logs.append),
            health.EXIT_OK,
        )
        snapshot = next(line for line in logs if line.startswith("corner health snapshot: "))
        self.assertIn(
            "prepare=engineering-view:ok/production/-/12s/cache1:search_rate_limited",
            snapshot,
        )


    def test_snapshot_log_includes_kenbun_paused_topics(self):
        path = self._write(base_document(rotation={
            "kenbun_paused_topics": {
                "configured": 10,
                "paused_count": 2,
                "paused": ["international-politics-view", "english-view"],
            },
        }))
        logs = []
        self.assertEqual(
            health.run(FakeGh(), repo="azumag/docich", diagnostics_path=path, log=logs.append),
            health.EXIT_OK,
        )
        snapshot = next(line for line in logs if line.startswith("corner health snapshot: "))
        self.assertIn(
            "kenbun_paused=2/10:international-politics-view,english-view",
            snapshot,
        )

    def test_snapshot_log_reads_compacted_empty_kenbun_pause_shape(self):
        path = self._write(base_document(rotation={
            "kenbun_paused_topics": {"configured": 10, "paused_count": 0},
        }))
        logs = []
        self.assertEqual(
            health.run(FakeGh(), repo="azumag/docich", diagnostics_path=path, log=logs.append),
            health.EXIT_OK,
        )
        snapshot = next(line for line in logs if line.startswith("corner health snapshot: "))
        self.assertIn("kenbun_paused=0/10", snapshot)

    def test_snapshot_log_bounds_corrupt_kenbun_pause_shape(self):
        path = self._write(base_document(rotation={
            "kenbun_paused_topics": {
                "configured": 10,
                "paused_count": 1,
                "paused": ["../../DO-NOT-PUBLISH"],
            },
        }))
        logs = []
        self.assertEqual(
            health.run(FakeGh(), repo="azumag/docich", diagnostics_path=path, log=logs.append),
            health.EXIT_OK,
        )
        snapshot = next(line for line in logs if line.startswith("corner health snapshot: "))
        self.assertIn("kenbun_paused=unknown", snapshot)
        self.assertNotIn("DO-NOT-PUBLISH", snapshot)


class WorkflowContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW.read_text(encoding="utf-8")

    def test_runs_periodically_on_protected_main(self):
        self.assertIn("cron: '*/10 * * * *'", self.text)
        self.assertIn("branches: [main]", self.text)
        self.assertIn("github.event_name == 'push'", self.text)
        self.assertIn("github.ref_protected == true", self.text)
        self.assertIn("environment: vm-operations", self.text)
        self.assertIn("issues: write", self.text)

    def test_successful_production_deploy_triggers_a_post_deploy_probe(self):
        self.assertIn('workflows: ["VM operations"]', self.text)
        self.assertIn("types: [completed]", self.text)
        self.assertIn("github.event_name == 'workflow_run'", self.text)
        self.assertIn("github.event.workflow_run.conclusion == 'success'", self.text)
        self.assertIn("github.event.workflow_run.event == 'push'", self.text)
        self.assertIn("github.event.workflow_run.head_branch == 'main'", self.text)
        self.assertIn("github.event.workflow_run.head_repository.full_name == github.repository", self.text)
        self.assertIn("github.event.workflow_run.actor.id == 9018513", self.text)
        self.assertIn("github.event.workflow_run.actor.id == 158243242", self.text)

    def test_owner_dispatch_gate_cannot_cover_workflow_run_implicitly(self):
        self.assertIn("github.event_name == 'workflow_dispatch' &&\n            github.actor_id == 9018513", self.text)

    def test_uses_read_only_diagnostics_and_the_health_module(self):
        self.assertIn("diagnostics docich production", self.text)
        self.assertIn("ops/vm_actions/corner_health.py", self.text)
        self.assertNotIn("exec docich production", self.text)
        self.assertNotIn("restart", self.text.lower())
        self.assertNotIn("gh issue", self.text)

    def test_raw_diagnostics_and_stderr_are_not_published(self):
        self.assertIn('2>"$err"', self.text)
        self.assertNotIn('cat "$RUNNER_TEMP/corner-diagnostics.json"', self.text)
        self.assertIn("Raw diagnostics, stderr, paths, credentials", self.text)

    def test_workflow_has_its_own_concurrency_lane(self):
        self.assertIn("group: vm-corner-monitor-${{ github.repository }}", self.text)
        self.assertIn("cancel-in-progress: false", self.text)


if __name__ == "__main__":
    unittest.main()
