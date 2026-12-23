#!/usr/bin/env python3
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
MODULE_PATH = ROOT / "ops" / "vm_actions" / "repair_soren_duplicate_game_record.py"
SPEC = importlib.util.spec_from_file_location("repair_soren_duplicate_game_record", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
COLLECTOR_PATH = ROOT / "ops" / "vm_actions" / "collect_diagnostics.py"
COLLECTOR_SPEC = importlib.util.spec_from_file_location("soren_dup_collect_diagnostics", COLLECTOR_PATH)
COLLECTOR = importlib.util.module_from_spec(COLLECTOR_SPEC)
COLLECTOR_SPEC.loader.exec_module(COLLECTOR)


class RepairSorenDuplicateGameRecordTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory(prefix="soren-dup-repair-")
        self.addCleanup(self.tempdir.cleanup)
        self.root = Path(self.tempdir.name) / "soren"
        (self.root / "game_history").mkdir(parents=True)
        (self.root / "tmp" / "state").mkdir(parents=True)
        (self.root / "tmp" / "history").mkdir(parents=True)
        self.report_path = Path(self.tempdir.name) / "report.json"
        self._old_root = MODULE.ROOT
        self._old_report = MODULE.REPORT
        MODULE.ROOT = self.root
        MODULE.REPORT = self.report_path
        self.addCleanup(self._restore_globals)

    def _restore_globals(self):
        MODULE.ROOT = self._old_root
        MODULE.REPORT = self._old_report

    def _build_duplicate_state(self, count=12):
        archive_body = (
            '{"record_kind":"turn","soviet_created":true,'
            '"state_snapshot":{"pieces":[{"type":16}]}}\n'
        ).encode("utf-8")
        archive_names = []
        for i in range(count):
            name = f"20261222_1502{i:02d}_score7469.jsonl"
            archive_names.append(name)
            (self.root / "game_history" / name).write_bytes(archive_body)
        unique_names = [
            f"game_history/20261222_1000{i:02d}_score1000.jsonl" for i in range(39)
        ]
        archives = unique_names + [f"game_history/{name}" for name in archive_names]
        entry = {
            "scores": [1000] * 39 + [33000] * count,
            "games_total": 39 + count,
            "_recent_archives": archives,
            "max_types": [14] * 39 + [16] * count,
            "frontier_hints": ["h"] * 39 + ["T16_peak=1 prev_T15_peak=0"] * count,
            "peak_high_type_counts": ["p"] * 39 + ["T16x1"] * count,
            "deadline_guard_counts": [0] * 39 + [0] * count,
            "deadline_guard_reason_tops": ["none"] * 39 + ["none"] * count,
            "progress": (
                [{"s": 1000, "t": 14, "r": 0, "v": 0}] * 39
                + [{"s": 7469, "t": 16, "r": 1, "v": 1}] * count
            ),
            "russia_count": 3 + count,
            "soviet_count": count,
            "best_max_type": 16,
        }
        (self.root / "tmp" / "state" / "rolling_scores.json").write_text(
            json.dumps({"33b5a07cadaa": entry, "other": {"scores": [1]}}),
            encoding="utf-8",
        )
        score_lines = ["2026-12-22T10:00:00+0900\t1000\n"]
        eval_lines = ["2026-12-22T10:00:00+0900\t10000\n"]
        for i, name in enumerate(archive_names):
            stamp = f"2026-12-22T15:02:{i:02d}+0900"
            score_lines.append(f"{stamp}\t7469\n")
            eval_lines.append(f"{stamp}\t33000\n")
        score_lines.append("2026-12-23T10:00:00+0900\t12000\n")
        eval_lines.append("2026-12-23T10:00:00+0900\t15000\n")
        (self.root / "score_history.txt").write_text("".join(score_lines), encoding="utf-8")
        (self.root / "eval_score_history.txt").write_text("".join(eval_lines), encoding="utf-8")
        (self.root / "tmp" / "state" / "current_strategy_run.json").write_text(
            json.dumps({"hash": "285a32fb7a3c", "scores": [12000]}), encoding="utf-8"
        )
        (self.root / "tmp" / "state" / "accumulated_games.json").write_text(
            json.dumps({"hash": "285a32fb7a3c", "count": 1}), encoding="utf-8"
        )
        # Keep the archive named by the single A/B ledger row.
        preferred = archive_names[min(3, count - 1)]
        (self.root / "tmp" / "state" / "ab_games.jsonl").write_text(
            json.dumps({"hash": "33b5a07cadaa", "score": 7469, "archive": preferred}) + "\n",
            encoding="utf-8",
        )
        (self.root / "tmp" / "history" / "soviet_creation_history.tsv").write_text(
            "2026-12-22T15:02:22+0900\t2026-12-22 15:02 JST\t63308\t7469\t93\n",
            encoding="utf-8",
        )
        (self.root / "game_count.txt").write_text("63320\n", encoding="utf-8")
        return preferred

    def test_dry_run_plan_then_apply_and_idempotent(self):
        preferred = self._build_duplicate_state()
        os.environ.pop("APPLY", None)
        self.assertEqual(MODULE.main([]), 0)
        report = json.loads(self.report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "planned")
        self.assertEqual(report["reason"], "dry_run")
        self.assertEqual(report["duplicate_count"], 12)
        self.assertEqual(report["rolling_games_total_before"], 51)
        self.assertEqual(report["rolling_games_total_after"], 40)
        self.assertEqual(report["rolling_scores_len_after"], 40)
        self.assertEqual(report["rolling_archives_len_after"], 40)
        self.assertEqual(report["rolling_soviet_after"], 1)
        self.assertEqual(report["rolling_russia_after"], 4)
        self.assertEqual(report["score_history_score_count_after"], 1)
        self.assertEqual(report["eval_history_dup_count_after"], 1)
        self.assertEqual(report["archive_files_after"], 1)
        self.assertFalse(report["backup_created"])
        # Dry-run did not modify files.
        rolling = json.loads((self.root / "tmp" / "state" / "rolling_scores.json").read_text())
        self.assertEqual(rolling["33b5a07cadaa"]["soviet_count"], 12)

        os.environ["APPLY"] = "1"
        self.assertEqual(MODULE.main([]), 0)
        report = json.loads(self.report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "applied")
        self.assertTrue(report["backup_created"])
        self.assertEqual(report["files_rewritten"], 3)
        self.assertEqual(report["archives_removed"], 11)
        rolling = json.loads((self.root / "tmp" / "state" / "rolling_scores.json").read_text())
        entry = rolling["33b5a07cadaa"]
        self.assertEqual(entry["games_total"], 40)
        self.assertEqual(entry["soviet_count"], 1)
        self.assertEqual(entry["russia_count"], 4)
        self.assertEqual(len(entry["scores"]), 40)
        self.assertEqual(len(entry["_recent_archives"]), 40)
        self.assertEqual(Path(entry["_recent_archives"][-1]).name, preferred)
        self.assertEqual(len(entry["max_types"]), 40)
        self.assertEqual(len(entry["progress"]), 40)
        score_lines = (self.root / "score_history.txt").read_text().splitlines()
        self.assertEqual(sum(1 for line in score_lines if line.endswith("\t7469")), 1)
        eval_lines = (self.root / "eval_score_history.txt").read_text().splitlines()
        self.assertEqual(sum(1 for line in eval_lines if line.endswith("\t33000")), 1)
        archives = list((self.root / "game_history").glob("*_score7469.jsonl"))
        self.assertEqual([p.name for p in archives], [preferred])
        backups = list((self.root / "tmp" / "state" / "repair_backups").glob("soren_duplicate_*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(len(list((backups[0] / "archives").iterdir())), 11)
        self.assertTrue((backups[0] / "rolling_scores.json").is_file())
        self.assertTrue((backups[0] / "score_history.txt").is_file())
        self.assertTrue((backups[0] / "eval_score_history.txt").is_file())

        # Unrelated eval values repeated 12 times elsewhere must not confuse
        # the already-clean check.
        with (self.root / "eval_score_history.txt").open("a", encoding="utf-8") as fh:
            for i in range(12):
                fh.write(f"2026-12-23T11:00:{i:02d}+0900\t99999\n")

        # A second run is a no-op.
        os.environ["APPLY"] = "1"
        self.assertEqual(MODULE.main([]), 0)
        report = json.loads(self.report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "already_clean")
        self.assertEqual(report["reason"], "already_clean")
        os.environ.pop("APPLY", None)

    def test_unexpected_duplicate_count_is_refused(self):
        self._build_duplicate_state(count=3)
        self.assertEqual(MODULE.main([]), 0)
        report = json.loads(self.report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "refused")
        self.assertEqual(report["reason"], "duplicate_count_unexpected")
        rolling = json.loads((self.root / "tmp" / "state" / "rolling_scores.json").read_text())
        self.assertEqual(rolling["33b5a07cadaa"]["games_total"], 42)

    def test_archive_referenced_elsewhere_is_refused(self):
        preferred = self._build_duplicate_state()
        other = next(
            p.name for p in (self.root / "game_history").glob("*_score7469.jsonl")
            if p.name != preferred
        )
        (self.root / "tmp" / "state" / "current_strategy_run.json").write_text(
            json.dumps({"hash": "285a32fb7a3c", "scores": [1], "_recent_archives": [f"game_history/{other}"]}),
            encoding="utf-8",
        )
        os.environ["APPLY"] = "1"
        self.assertEqual(MODULE.main([]), 0)
        report = json.loads(self.report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "refused")
        self.assertEqual(report["reason"], "archive_referenced_elsewhere")
        os.environ.pop("APPLY", None)

    def test_pruned_archive_files_still_dedupe_rolling_and_history(self):
        preferred = self._build_duplicate_state()
        for path in (self.root / "game_history").glob("*_score7469.jsonl"):
            path.unlink()
        os.environ["APPLY"] = "1"
        self.assertEqual(MODULE.main([]), 0)
        report = json.loads(self.report_path.read_text(encoding="utf-8"))
        self.assertEqual(report["status"], "applied")
        self.assertEqual(report["duplicate_count"], 12)
        self.assertEqual(report["archive_files_before"], 0)
        self.assertEqual(report["archives_removed"], 0)
        rolling = json.loads((self.root / "tmp" / "state" / "rolling_scores.json").read_text())
        entry = rolling["33b5a07cadaa"]
        self.assertEqual(entry["games_total"], 40)
        self.assertEqual(entry["soviet_count"], 1)
        self.assertEqual(entry["russia_count"], 4)
        self.assertEqual(len(entry["scores"]), 40)
        self.assertEqual(len(entry["_recent_archives"]), 40)
        self.assertEqual(Path(entry["_recent_archives"][-1]).name, preferred)
        self.assertEqual(
            sum(1 for line in (self.root / "score_history.txt").read_text().splitlines()
                if line.endswith("\t7469")),
            1,
        )
        os.environ.pop("APPLY", None)


class CollectorProjectionTests(unittest.TestCase):
    def test_wrapper_exports_apply_to_python(self):
        text = (ROOT / "ops" / "vm_actions" / "repair_soren_duplicate_game_record.sh").read_text()
        self.assertIn('export APPLY="${APPLY:-0}"', text)

    def test_projects_only_fixed_fields(self):
        with tempfile.TemporaryDirectory(prefix="soren-dup-report-") as td:
            path = Path(td) / "report.json"
            payload = {
                "schema": 1,
                "operation": "soren_duplicate_repair",
                "apply": False,
                "completed_at": 1700000000,
                "status": "planned",
                "reason": "dry_run",
                "target_hash": "33b5a07cadaa",
                "duplicate_count": 12,
                "unexpected": "must be dropped",
            }
            path.write_text(json.dumps(payload), encoding="utf-8")
            got = COLLECTOR._collect_soren_duplicate_repair(1700000010, path=path)
            self.assertEqual(got["status"], "planned")
            self.assertEqual(got["reason"], "dry_run")
            self.assertEqual(got["duplicate_count"], 12)
            self.assertNotIn("unexpected", got)
            self.assertEqual(got["age_sec"], 10)

    def test_invalid_schema_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix="soren-dup-report-") as td:
            path = Path(td) / "report.json"
            path.write_text(json.dumps({"schema": 1, "operation": "wrong"}), encoding="utf-8")
            got = COLLECTOR._collect_soren_duplicate_repair(1700000010, path=path)
            self.assertEqual(got["status"], "invalid")


if __name__ == "__main__":
    unittest.main()
