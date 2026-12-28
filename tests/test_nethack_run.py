import json
import os
import sys
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import config  # noqa: E402
from docich.nethack_run import (  # noqa: E402
    NethackRunError,
    NethackRunStore,
    classify_terminal_record,
    parse_xlog_line,
)
from docich.nethack_source import new_session_context  # noqa: E402


class NethackRunStoreTest(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self.tempdir.name) / "repo"
        self.save_dir = Path(self.tempdir.name) / "playground" / "save"
        self.dump_dir = Path(self.tempdir.name) / "playground" / "dumps"
        self.xlogfile = Path(self.tempdir.name) / "playground" / "xlogfile"
        self.save_dir.mkdir(parents=True)
        self.dump_dir.mkdir(parents=True)
        (self.root / "config" / "games").mkdir(parents=True)
        (self.root / "config" / "docich.toml").write_text(
            '[paths]\nstate_dir = "run"\ngames_dir = "config/games"\n',
            encoding="utf-8",
        )
        (self.root / "config" / "games" / "nethack.toml").write_text(
            '[game]\nname = "nethack"\ntitle = "NetHack"\nadapter = "cli"\n\n'
            '[cli]\ncommand = "nethack"\n\n'
            '[nethack]\npersistent_run = true\nplayer_name = "docich"\n'
            f'save_dir = "{self.save_dir}"\n'
            f'xlogfile = "{self.xlogfile}"\n'
            f'dump_dir = "{self.dump_dir}"\n',
            encoding="utf-8",
        )
        self.g = config.load_global(self.root)
        self.store = NethackRunStore.from_global(self.g)
        assert self.store is not None
        self.now = datetime(2026, 9, 16, 0, 0, tzinfo=timezone.utc)

    def tearDown(self):
        self.tempdir.cleanup()

    def start(self, *, current_is_nethack=False):
        probe = self.store.prepare_start(
            current_is_nethack=current_is_nethack,
            now=self.now,
        )
        return self.store.record_started(probe, now=self.now)

    def append_xlog(self, **overrides):
        fields = {
            "version": "3.6.7",
            "points": "972",
            "deathlev": "4",
            "maxlvl": "5",
            "hp": "0",
            "maxhp": "28",
            "role": "Val",
            "race": "Hum",
            "gender": "Fem",
            "align": "Law",
            "name": "docich",
            "death": "killed by a water elemental",
            "turns": "3711",
            "achieve": "0x0",
            "starttime": "1789500000",
            "endtime": "1789503600",
            "realtime": "3600",
        }
        fields.update({key: str(value) for key, value in overrides.items()})
        line = "\t".join(f"{key}={value}" for key, value in fields.items()) + "\n"
        with self.xlogfile.open("a", encoding="utf-8") as stream:
            stream.write(line)

    def test_new_expedition_resets_broadcast_action_log_but_resume_preserves_it(self):
        log = self.root / "run" / "nethack" / "action_log.txt"
        log.parent.mkdir(parents=True, exist_ok=True)
        log.write_text("previous expedition\n", encoding="utf-8")
        first = self.start()
        self.assertEqual(log.read_text(encoding="utf-8"), "")

        log.write_text("current expedition\n", encoding="utf-8")
        resumed = self.start(current_is_nethack=True)
        self.assertEqual(resumed["run_id"], first["run_id"])
        self.assertEqual(log.read_text(encoding="utf-8"), "current expedition\n")

    def test_recovered_or_adopted_save_registration_preserves_broadcast_action_log(self):
        log = self.root / "run" / "nethack" / "action_log.txt"
        log.parent.mkdir(parents=True, exist_ok=True)
        for case in ("recovered_save", "adopted_active_runtime"):
            with self.subTest(case=case):
                other = NethackRunStoreTest()
                other.setUp()
                try:
                    other_log = other.root / "run" / "nethack" / "action_log.txt"
                    other_log.parent.mkdir(parents=True, exist_ok=True)
                    other_log.write_text("same expedition\n", encoding="utf-8")
                    if case == "recovered_save":
                        (other.save_dir / "1000docich").write_bytes(b"save")
                        run = other.start()
                    else:
                        run = other.start(current_is_nethack=True)
                    self.assertEqual(other_log.read_text(encoding="utf-8"), "same expedition\n")
                    self.assertEqual(run["status"], "active")
                finally:
                    other.tearDown()

    def test_parse_xlog_preserves_value_after_first_equals(self):
        record = parse_xlog_line("name=docich\tdeath=killed by trap=a\tturns=12\n")
        self.assertEqual(record["name"], "docich")
        self.assertEqual(record["death"], "killed by trap=a")
        self.assertEqual(record["turns"], "12")

    def test_confirmed_terminal_is_independent_of_active_runtime(self):
        run = self.start()
        self.append_xlog(starttime=int(self.now.timestamp()),
                         endtime=int(self.now.timestamp()) + 10)
        finished = self.store.record_confirmed_terminal(
            expected_run_id=run["run_id"], now=self.now + timedelta(seconds=10), terminal_observed_at=self.now + timedelta(seconds=10))
        self.assertEqual(finished["status"], "dead")
        self.assertEqual(finished["sessions"][-1]["outcome"], "terminal")
        self.assertIsNone(self.store.current())
        self.assertEqual(self.store.record_confirmed_terminal(
            expected_run_id=run["run_id"], now=self.now + timedelta(seconds=20), terminal_observed_at=self.now + timedelta(seconds=20)), finished)

    def test_character_selection_after_ledger_start_is_a_genuine_terminal(self):
        run = self.start()
        self.append_xlog(starttime=int(self.now.timestamp()) + 5,
                         endtime=int(self.now.timestamp()) + 20)
        finished = self.store.record_confirmed_terminal(
            expected_run_id=run["run_id"], now=self.now + timedelta(seconds=20), terminal_observed_at=self.now + timedelta(seconds=20))
        self.assertIsNotNone(finished)
        self.assertEqual(finished["status"], "dead")

    def test_late_write_time_cannot_admit_a_post_observation_adventure(self):
        run = self.start()
        self.append_xlog(starttime=int(self.now.timestamp()) + 30,
                         endtime=int(self.now.timestamp()) + 40)
        before = self.store.current()
        result = self.store.record_confirmed_terminal(
            expected_run_id=run["run_id"], now=self.now + timedelta(seconds=60),
            terminal_observed_at=self.now + timedelta(seconds=20))
        self.assertIsNone(result)
        self.assertEqual(self.store.current(), before)

    def test_late_genuine_record_uses_original_observation_not_write_time(self):
        run = self.start()
        self.append_xlog(starttime=int(self.now.timestamp()) + 5,
                         endtime=int(self.now.timestamp()) + 20)
        result = self.store.record_confirmed_terminal(
            expected_run_id=run["run_id"], now=self.now + timedelta(seconds=60),
            terminal_observed_at=self.now + timedelta(seconds=20))
        self.assertEqual(result["status"], "dead")

    def test_confirmed_terminal_repairs_interrupted_pointer_clear(self):
        from unittest.mock import patch
        run = self.start()
        self.append_xlog(starttime=int(self.now.timestamp()),
                         endtime=int(self.now.timestamp()) + 10)
        with patch.object(self.store, "_clear_current_unlocked", side_effect=OSError("fixture crash")):
            with self.assertRaises(OSError):
                self.store.record_confirmed_terminal(
                    expected_run_id=run["run_id"], now=self.now + timedelta(seconds=10), terminal_observed_at=self.now + timedelta(seconds=10))
        result = self.store.record_confirmed_terminal(
            expected_run_id=run["run_id"], now=self.now + timedelta(seconds=20), terminal_observed_at=self.now + timedelta(seconds=20))
        self.assertEqual(result["status"], "dead")
        self.assertIsNone(self.store.current())

    def test_terminal_replay_cannot_clear_a_new_expedition(self):
        old = self.start()
        self.append_xlog(starttime=int(self.now.timestamp()),
                         endtime=int(self.now.timestamp()) + 10)
        self.store.record_confirmed_terminal(
            expected_run_id=old["run_id"], now=self.now + timedelta(seconds=10), terminal_observed_at=self.now + timedelta(seconds=10))
        self.now += timedelta(seconds=20)
        new = self.start()
        self.assertIsNone(self.store.record_confirmed_terminal(
            expected_run_id=old["run_id"], now=self.now + timedelta(seconds=10), terminal_observed_at=self.now + timedelta(seconds=10)))
        self.assertEqual(self.store.current()["run_id"], new["run_id"])

    def test_confirmed_terminal_rejects_unproved_or_other_run_evidence(self):
        for case in ("missing", "partial", "old", "new", "future", "ambiguous", "other_player", "other_run"):
            with self.subTest(case=case):
                # A separate synthetic fixture keeps every case independent.
                other = NethackRunStoreTest()
                other.setUp()
                try:
                    run = other.start()
                    epoch = int(other.now.timestamp())
                    if case != "missing":
                        other.append_xlog(
                            starttime=epoch + (21 if case == "new" else -10),
                            endtime=epoch + (-1 if case == "old" else 100 if case == "future" else 22 if case == "new" else 10),
                            name="another-player" if case == "other_player" else "docich")
                    if case == "partial":
                        other.xlogfile.write_bytes(other.xlogfile.read_bytes().rstrip(b"\n"))
                    if case == "ambiguous":
                        other.append_xlog(starttime=epoch, endtime=epoch + 11)
                    before = other.store.current()
                    result = other.store.record_confirmed_terminal(
                        expected_run_id="00000000-0000-4000-8000-000000000000" if case == "other_run" else run["run_id"],
                        now=other.now + timedelta(seconds=20), terminal_observed_at=other.now + timedelta(seconds=20))
                    self.assertIsNone(result)
                    self.assertEqual(other.store.current(), before)
                finally:
                    other.tearDown()

    def test_terminal_classifier_prefers_ascension_bits(self):
        self.assertEqual(
            classify_terminal_record({"achieve": "0x100", "death": "anything"}),
            "ascended",
        )
        self.assertEqual(classify_terminal_record({"death": "quit"}), "ended")
        self.assertEqual(classify_terminal_record({"death": "escaped"}), "ended")
        self.assertEqual(
            classify_terminal_record({"death": "killed by a grid bug"}), "dead"
        )

    def test_new_run_allocates_private_expedition_and_current_pointer(self):
        run = self.start()
        self.assertEqual(run["expedition"], 1)
        self.assertEqual(run["status"], "active")
        self.assertFalse(run["recovered_existing_save"])
        self.assertFalse(run["adopted_active_runtime"])
        current = self.store.current()
        self.assertEqual(current["run_id"], run["run_id"])
        self.assertEqual((self.g.state_dir / "nethack").stat().st_mode & 0o777, 0o700)
        self.assertEqual(
            (self.g.state_dir / "nethack" / ".lock").stat().st_mode & 0o777,
            0o600,
        )

    def test_progress_samples_are_bounded_private_and_run_scoped(self):
        run = self.start()
        sample = {
            "ts": self.now.timestamp() + 1,
            "phase": "sent",
            "turn": 1,
            "depth": 1,
            "hp": 12,
            "hp_max": 12,
            "conditions": [],
            "prompt": "none",
            "player": [3, 4],
            "intent": "explore_step",
            "resolved_intent": "explore_step",
            "key": "l",
            "frame_hash": "a" * 64,
            "map_hash": "b" * 64,
        }
        self.assertTrue(self.store.append_progress_sample(sample))
        trace = self.g.state_dir / "nethack" / "progress" / f"{run['run_id']}.jsonl"
        self.assertEqual(trace.stat().st_mode & 0o777, 0o600)
        record = json.loads(trace.read_text(encoding="utf-8"))
        self.assertEqual(record["phase"], "sent")
        self.assertNotIn("raw_text", record)
        self.assertEqual(
            (self.g.state_dir / "nethack" / "progress").stat().st_mode & 0o777,
            0o700,
        )

    def test_progress_samples_reject_raw_terminal_content(self):
        self.start()
        sample = {
            "ts": self.now.timestamp(),
            "phase": "hold",
            "turn": None,
            "depth": None,
            "hp": None,
            "hp_max": None,
            "conditions": [],
            "prompt": "unknown",
            "player": None,
            "intent": "prompt_decision",
            "resolved_intent": "prompt_decision",
            "key": None,
            "frame_hash": "a" * 64,
            "map_hash": "b" * 64,
            "raw_text": "secret tty",
        }
        with self.assertRaises(NethackRunError):
            self.store.append_progress_sample(sample)

    def test_suspend_and_resume_keep_same_expedition(self):
        first = self.start()
        (self.save_dir / "1000docich").write_bytes(b"save")
        suspended = self.store.record_finished(
            now=self.now + timedelta(minutes=30),
            nethack_still_active=False,
        )
        self.assertEqual(suspended["status"], "suspended")

        probe = self.store.prepare_start(
            current_is_nethack=False,
            now=self.now + timedelta(days=1),
        )
        # NetHack consumes the normal save while restoring it.
        (self.save_dir / "1000docich").unlink()
        resumed = self.store.record_started(probe, now=self.now + timedelta(days=1))
        self.assertEqual(resumed["run_id"], first["run_id"])
        self.assertEqual(resumed["expedition"], 1)
        self.assertEqual(resumed["status"], "active")
        self.assertEqual(len(resumed["sessions"]), 2)

    def test_suspended_run_without_save_fails_closed(self):
        self.start()
        (self.save_dir / "1000docich").write_bytes(b"save")
        self.store.record_finished(
            now=self.now + timedelta(minutes=30),
            nethack_still_active=False,
        )
        (self.save_dir / "1000docich").unlink()
        with self.assertRaises(NethackRunError):
            self.store.prepare_start(
                current_is_nethack=False,
                now=self.now + timedelta(days=1),
            )

    def test_existing_untracked_save_is_adopted_not_deleted(self):
        save = self.save_dir / "1000docich"
        save.write_bytes(b"existing")
        run = self.start()
        self.assertTrue(run["recovered_existing_save"])
        self.assertEqual(run["expedition"], 1)
        self.assertTrue(save.exists())

    def test_other_players_save_is_not_adopted_for_docich(self):
        other = self.save_dir / "1000otherdocich"
        other.write_bytes(b"other-player-save")
        run = self.start()
        self.assertFalse(run["recovered_existing_save"])
        self.assertEqual(run["expedition"], 1)
        self.assertTrue(other.exists())

    def test_existing_active_runtime_is_adopted_when_history_is_empty(self):
        run = self.start(current_is_nethack=True)
        self.assertTrue(run["adopted_active_runtime"])
        self.assertFalse(run["recovered_existing_save"])

    def test_external_safe_suspend_is_reconciled(self):
        run = self.start(current_is_nethack=True)
        (self.save_dir / "1000docich").write_bytes(b"save")
        probe = self.store.prepare_start(
            current_is_nethack=False,
            now=self.now + timedelta(hours=1),
        )
        current = self.store.current()
        self.assertEqual(current["status"], "suspended")
        self.assertEqual(current["run_id"], run["run_id"])
        self.assertEqual(
            current["sessions"][-1]["outcome"], "external_suspend_detected"
        )
        self.assertEqual(probe["kind"], "existing")

    def test_active_history_without_runtime_or_save_fails_closed(self):
        self.start(current_is_nethack=True)
        with self.assertRaises(NethackRunError):
            self.store.prepare_start(
                current_is_nethack=False,
                now=self.now + timedelta(hours=1),
            )

    def test_death_uses_only_new_player_xlog_record(self):
        # This old record is before the run's byte baseline and must be ignored.
        self.append_xlog(death="killed by an old monster", points=1, turns=2)
        run = self.start()
        self.append_xlog(
            death="killed by a water elemental",
            points=972,
            turns=3711,
            maxlvl=5,
        )
        finished = self.store.record_finished(
            now=self.now + timedelta(hours=1),
            nethack_still_active=False,
        )
        self.assertEqual(finished["run_id"], run["run_id"])
        self.assertEqual(finished["status"], "dead")
        self.assertEqual(finished["death_reason"], "killed by a water elemental")
        self.assertEqual(finished["score"], 972)
        self.assertEqual(finished["turns"], 3711)
        self.assertEqual(finished["max_depth"], 5)
        self.assertEqual(finished["role"], "Val")
        self.assertIsNone(self.store.current())

    RUNTIME = {"game": "nethack", "generation": 10, "runtime_id": "g10-0123abcd"}

    def start_with_context(self, origin="scheduled", runtime=None, now=None):
        context = new_session_context(origin, str(uuid.uuid4()))
        now = now or self.now
        probe = self.store.prepare_start(current_is_nethack=False, now=now)
        run = self.store.record_started(
            probe, now=now, corner_context=context, runtime=runtime or self.RUNTIME
        )
        return run, context

    def restoration(self, restored=None):
        return {
            "request_id": str(uuid.uuid4()), "source_runtime": dict(self.RUNTIME),
            "restored_runtime": restored if restored is not None else {
                "game": "robots", "generation": 12, "runtime_id": "g12-abcd0123"},
            "restore_generation": 12, "canonical_revision": 42,
            "completed_at": (self.now + timedelta(hours=1, seconds=1)).isoformat(),
            "cleanup_completed": True, "source_binding_verified": True,
        }

    def test_multiple_new_player_records_keep_terminal_but_unverify_source(self):
        run, context = self.start_with_context()
        self.append_xlog(death="quit", points=123, turns=4)
        self.append_xlog(
            death="killed by a water elemental", points=972, turns=3711, maxlvl=5
        )
        finished = self.store.record_finished(
            now=self.now + timedelta(hours=1), nethack_still_active=False,
        )
        self.assertEqual(finished["run_id"], run["run_id"])
        self.assertEqual(finished["status"], "dead")
        self.assertEqual(finished["score"], 972)
        self.assertEqual(finished["death_reason"], "killed by a water elemental")
        self.assertFalse(finished["terminal"]["identity_verified"])
        sealed = self.store.attach_post_restore_source(
            run_id=run["run_id"], session_id=context["session_id"],
            restoration=self.restoration(), finish_reason="terminal",
        )
        self.assertEqual(sealed["post_restore_source"]["eligibility"], "terminal_unverified")

    def test_unique_new_record_verifies_terminal_identity(self):
        self.start_with_context()
        born = int(self.now.timestamp()) + 30  # character birth after start
        self.append_xlog(starttime=born, endtime=born + 3000)
        finished = self.store.record_finished(
            now=self.now + timedelta(hours=1), nethack_still_active=False,
        )
        self.assertTrue(finished["terminal"]["identity_verified"])

    def test_birth_before_the_trusted_start_is_not_verified(self):
        self.start_with_context()
        born = int(self.now.timestamp()) - 1
        self.append_xlog(starttime=born, endtime=born + 3000)
        finished = self.store.record_finished(
            now=self.now + timedelta(hours=1), nethack_still_active=False,
        )
        self.assertEqual(finished["status"], "dead")
        self.assertFalse(finished["terminal"]["identity_verified"])

    def test_terminal_and_source_are_sealed_without_changing_history(self):
        run, context = self.start_with_context()
        self.append_xlog()
        finished = self.store.record_finished(
            now=self.now + timedelta(hours=1), nethack_still_active=False,
        )
        sealed = self.store.attach_post_restore_source(
            run_id=run["run_id"], session_id=context["session_id"],
            restoration=self.restoration(), finish_reason="terminal",
        )
        source = sealed["post_restore_source"]
        self.assertEqual(source["run_id"], run["run_id"])
        self.assertEqual(source["origin"], "scheduled")
        self.assertEqual(source["authorized_mode"], "off")
        self.assertFalse(source["slot_release_verified"])
        self.assertEqual(sealed["sessions"][-1]["post_restore_source"], source)
        for key in ("status", "terminal", "score", "death_reason"):
            self.assertEqual(sealed[key], finished[key])
        self.assertIsNone(self.store.current())
        # Replays never re-seal or overwrite the first observation.
        again = self.store.attach_post_restore_source(
            run_id=run["run_id"], session_id=context["session_id"],
            restoration=None, finish_reason="operator_stop",
        )
        self.assertEqual(again["post_restore_source"], source)
        self.assertNotIn("post_restore_source_error", again["sessions"][-1])

    def test_bad_source_does_not_undo_terminal_history(self):
        run, context = self.start_with_context("manual")
        self.append_xlog()
        self.store.record_finished(
            now=self.now + timedelta(hours=1), nethack_still_active=False,
        )
        sealed = self.store.attach_post_restore_source(
            run_id=run["run_id"], session_id=context["session_id"],
            restoration={"untrusted": "data"}, finish_reason="terminal",
        )
        self.assertEqual(sealed["status"], "dead")
        self.assertNotIn("post_restore_source", sealed)
        self.assertEqual(
            sealed["sessions"][-1]["post_restore_source_error"], "restore_unverified"
        )
        self.assertIsNone(self.store.current())

    def test_unverified_restore_is_recorded_as_a_fixed_reason(self):
        run, context = self.start_with_context()
        self.append_xlog()
        self.store.record_finished(
            now=self.now + timedelta(hours=1), nethack_still_active=False,
        )
        sealed = self.store.attach_post_restore_source(
            run_id=run["run_id"], session_id=context["session_id"],
            restoration=None, finish_reason="terminal",
        )
        self.assertEqual(
            sealed["sessions"][-1]["post_restore_source_error"], "restore_unverified"
        )
        self.assertNotIn("post_restore_source", sealed)

    def test_saved_expedition_records_observation_without_terminal_source(self):
        run, context = self.start_with_context()
        (self.save_dir / "1000docich").write_bytes(b"save")
        suspended = self.store.record_finished(
            now=self.now + timedelta(hours=1), nethack_still_active=False,
        )
        self.assertEqual(suspended["status"], "suspended")
        sealed = self.store.attach_post_restore_source(
            run_id=run["run_id"], session_id=context["session_id"],
            restoration=self.restoration(restored=None) | {"restored_runtime": None},
            finish_reason="unknown",
        )
        self.assertEqual(
            sealed["sessions"][-1]["post_restore_source"]["eligibility"],
            "expedition_not_terminal",
        )
        self.assertNotIn("post_restore_source", sealed)
        self.assertEqual(self.store.current()["run_id"], suspended["run_id"])

    def test_source_cannot_attach_to_a_resumed_or_open_session(self):
        first, first_context = self.start_with_context()
        (self.save_dir / "1000docich").write_bytes(b"save")
        self.store.record_finished(
            now=self.now + timedelta(hours=1), nethack_still_active=False,
            expected_run_id=first["run_id"],
        )
        second_context = new_session_context("manual", str(uuid.uuid4()))
        probe = self.store.prepare_start(
            current_is_nethack=False, now=self.now + timedelta(hours=2)
        )
        self.store.record_started(
            probe, now=self.now + timedelta(hours=2), corner_context=second_context,
            runtime={**self.RUNTIME, "generation": 12, "runtime_id": "g12-abcd0123"},
        )
        for session_id in (first_context["session_id"], second_context["session_id"]):
            with self.subTest(session_id=session_id), self.assertRaises(NethackRunError):
                self.store.attach_post_restore_source(
                    run_id=first["run_id"], session_id=session_id,
                    restoration=self.restoration(), finish_reason="terminal",
                )
        current = self.store.current()
        self.assertEqual(current["status"], "active")
        self.assertIsNone(current["sessions"][-1]["ended_at"])
        self.assertNotIn("post_restore_source_error", current["sessions"][-1])

    def test_ascension_and_amulet_bits_are_recorded(self):
        self.start()
        self.append_xlog(death="ascended", achieve="0x120", points=123456)
        finished = self.store.record_finished(
            now=self.now + timedelta(hours=2),
            nethack_still_active=False,
        )
        self.assertEqual(finished["status"], "ascended")
        self.assertEqual(finished["achievement_bits"], 0x120)
        self.assertTrue(finished["got_amulet"])

    def test_quit_is_terminal_but_not_mislabeled_as_death(self):
        self.start()
        self.append_xlog(death="quit")
        finished = self.store.record_finished(
            now=self.now + timedelta(minutes=5),
            nethack_still_active=False,
        )
        self.assertEqual(finished["status"], "ended")
        self.assertEqual(finished["death_reason"], "quit")

    def test_missing_or_truncated_xlog_never_invents_death_reason(self):
        self.start()
        finished = self.store.record_finished(
            now=self.now + timedelta(minutes=5),
            nethack_still_active=False,
        )
        self.assertEqual(finished["status"], "ended_unknown")
        self.assertIsNone(finished["death_reason"])
        self.assertEqual(finished["terminal"]["analysis_error"], "xlogfile-missing")

        # New expedition with a nonzero baseline, then destructive truncation.
        self.append_xlog(name="other", death="quit")
        second = self.start()
        self.xlogfile.write_text("", encoding="utf-8")
        truncated = self.store.record_finished(
            now=self.now + timedelta(days=1),
            nethack_still_active=False,
        )
        self.assertEqual(second["expedition"], 2)
        self.assertEqual(truncated["status"], "ended_unknown")
        self.assertEqual(truncated["terminal"]["analysis_error"], "xlogfile-truncated")
        self.assertIsNone(truncated["death_reason"])

    def test_new_dumplog_is_attached_but_old_one_is_ignored(self):
        old = self.dump_dir / "nethack.docich.old.log"
        old.write_text("old", encoding="utf-8")
        old_ns = 1_700_000_000_000_000_000
        os.utime(old, ns=(old_ns, old_ns))
        self.start()
        new = self.dump_dir / "nethack.docich.new.log"
        new.write_text("new", encoding="utf-8")
        new_ns = old_ns + 10_000
        os.utime(new, ns=(new_ns, new_ns))
        self.append_xlog(death="killed by a newt")
        finished = self.store.record_finished(
            now=self.now + timedelta(hours=1),
            nethack_still_active=False,
        )
        self.assertEqual(finished["dump_file"], new.name)

    def test_finish_while_nethack_remains_active_does_not_fake_terminal(self):
        run = self.start(current_is_nethack=True)
        finished = self.store.record_finished(
            now=self.now + timedelta(minutes=10),
            nethack_still_active=True,
        )
        self.assertEqual(finished["run_id"], run["run_id"])
        self.assertEqual(finished["status"], "active")
        self.assertEqual(finished["sessions"][-1]["outcome"], "continued")
        self.assertEqual(self.store.current()["run_id"], run["run_id"])


if __name__ == "__main__":
    unittest.main()
