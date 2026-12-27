import importlib.util
import json
import tarfile
import tempfile
import unittest
from pathlib import Path


MODULE_PATH = Path(__file__).resolve().parents[1] / "soren_replay_corpus_export.py"
AUTH_PATH = Path(__file__).resolve().parents[1] / "authorize_soren_replay_corpus_export.py"
ROOT = Path(__file__).resolve().parents[3]
WORKFLOW_PATH = ROOT / ".github/workflows/soren-replay-corpus-export.yml"
SPEC = importlib.util.spec_from_file_location("soren_replay_corpus_export", MODULE_PATH)
MODULE = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(MODULE)


def _row(turn=1, pieces=3, **overrides):
    row = {
        "turn": turn,
        "score": 100,
        "piece_count": pieces,
        "next_type": 4,
        "next_next_type": 7,
        "decision_x": -1.25,
        "deadline_crossed": False,
        "deadline_y": 3.32,
        "strategy_hash": "6843501dabcd",
        "state_snapshot": {
            "pieces": [
                {"id": i + 1, "type": (i % 12) + 1, "x": -2.0 + i, "y": -4.0 + 0.1 * i, "r": 0.4}
                for i in range(pieces)
            ]
        },
    }
    row.update(overrides)
    return row


class ReplayCorpusProjectionTests(unittest.TestCase):
    def test_valid_row_projects_to_minimal_schema(self):
        projected = MODULE._project_row(_row())
        self.assertIsNotNone(projected)
        self.assertEqual(projected["next_type"], 4)
        self.assertEqual(projected["next_next_type"], 7)
        self.assertEqual(len(projected["state_snapshot"]["pieces"]), 3)
        # 監査フィールドや理由文字列は残らない
        self.assertNotIn("decision_reason", projected)
        self.assertNotIn("merge_opportunity_trace", projected)

    def test_extra_keys_in_row_are_not_copied(self):
        row = _row()
        row["decision_reason"] = "ARBITRARY STRING"
        row["operator_note"] = "anything"
        projected = MODULE._project_row(row)
        self.assertIsNotNone(projected)
        self.assertNotIn("decision_reason", projected)
        self.assertNotIn("operator_note", projected)

    def test_row_without_next_type_is_dropped(self):
        row = _row()
        del row["next_type"]
        self.assertIsNone(MODULE._project_row(row))

    def test_row_without_pieces_is_dropped(self):
        self.assertIsNone(MODULE._project_row({"next_type": 3, "state_snapshot": {"pieces": []}}))
        self.assertIsNone(MODULE._project_row({"next_type": 3}))
        self.assertIsNone(MODULE._project_row({"next_type": 3, "state_snapshot": {"pieces": None}}))

    def test_piece_with_unexpected_key_is_projected_without_it(self):
        # スキーマ漂流耐性: 未知キーは出力にコピーされないが行は落とさない
        row = _row()
        row["state_snapshot"]["pieces"][0]["mystery"] = "x"
        projected = MODULE._project_row(row)
        self.assertIsNotNone(projected)
        self.assertNotIn("mystery", projected["state_snapshot"]["pieces"][0])

    def test_piece_with_string_payload_drops_row(self):
        row = _row()
        row["state_snapshot"]["pieces"][0]["x"] = "not-a-number"
        self.assertIsNone(MODULE._project_row(row))

    def test_non_finite_values_drop_row(self):
        row = _row()
        row["state_snapshot"]["pieces"][1]["y"] = float("inf")
        self.assertIsNone(MODULE._project_row(row))

    def test_optional_piece_keys_survive_when_numeric(self):
        row = _row()
        row["state_snapshot"]["pieces"][0]["rx"] = 0.5
        row["state_snapshot"]["pieces"][0]["angle"] = 12.34
        projected = MODULE._project_row(row)
        self.assertIsNotNone(projected)
        self.assertAlmostEqual(projected["state_snapshot"]["pieces"][0]["rx"], 0.5)
        self.assertAlmostEqual(projected["state_snapshot"]["pieces"][0]["angle"], 12.34)


class ReplayCorpusCollectTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "game_history").mkdir(parents=True)
        (self.root / "soren91/tmp/state").mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def _write_game(self, name, rows):
        path = self.root / "game_history" / name
        path.write_text("".join(json.dumps(r) + "\n" for r in rows))

    def test_collect_reads_archives_newest_first(self):
        self._write_game("20261225_100000_score0100.jsonl", [_row(turn=1), _row(turn=2)])
        self._write_game("20261226_100000_score0200.jsonl", [_row(turn=1)])
        corpus = MODULE.collect_corpus(self.root)
        names = [g["name"] for g in corpus["games"]]
        self.assertEqual(names[0], "20261226_100000_score0200.jsonl")
        self.assertEqual(corpus["meta"]["rows"], 3)
        self.assertEqual(corpus["meta"]["games"], 2)

    def test_collect_renames_live_latest(self):
        self._write_game("latest.jsonl", [_row(turn=9)])
        corpus = MODULE.collect_corpus(self.root)
        self.assertEqual(corpus["games"][0]["name"], "live_current_game.jsonl")

    def test_collect_drops_nonconforming_rows_and_counts(self):
        rows = [_row(turn=1), {"broken": True}, _row(turn=2)]
        self._write_game("20261226_100000_score0200.jsonl", rows)
        corpus = MODULE.collect_corpus(self.root)
        self.assertEqual(corpus["meta"]["rows"], 2)
        self.assertEqual(corpus["meta"]["dropped_rows"], 1)

    def test_collect_ignores_random_files(self):
        (self.root / "game_history" / "notes.txt").write_text("hello")
        (self.root / "game_history" / "random.jsonl").write_text(json.dumps(_row()) + "\n")
        corpus = MODULE.collect_corpus(self.root)
        self.assertEqual(corpus["meta"]["rows"], 0)

    def test_prepare_writes_transport_staging(self):
        self._write_game("20261226_100000_score0200.jsonl", [_row(turn=1), _row(turn=2)])
        meta = MODULE.prepare(self.root, now_ms=1000)
        self.assertEqual(meta["rows"], 2)
        state_path = self.root / "soren91/tmp/state/soren91_manual_evidence_export.json"
        bundle_path = self.root / "soren91/tmp/state/soren91_manual_evidence_export.tar.gz"
        self.assertTrue(state_path.is_file())
        self.assertTrue(bundle_path.is_file())
        state = json.loads(state_path.read_text())
        self.assertEqual(state["version"], 1)
        self.assertEqual(state["chunkCount"], 1)
        self.assertEqual(state["currentChunk"], 0)
        self.assertEqual(state["evidenceMode"], "replay_corpus")
        with tarfile.open(bundle_path, "r:gz") as tf:
            names = tf.getnames()
            self.assertIn("corpus/meta.json", names)
            self.assertIn("corpus/20261226_100000_score0200.jsonl", names)
            rows = [l for l in tf.extractfile("corpus/20261226_100000_score0200.jsonl") if l.strip()]
            self.assertEqual(len(rows), 2)
            first = json.loads(rows[0])
            self.assertEqual(first["next_type"], 4)

    def test_prepare_fails_closed_when_no_archives(self):
        with self.assertRaises(RuntimeError):
            MODULE.prepare(self.root, now_ms=1000)

    def test_live_game_is_collected_before_older_archives(self):
        # docich#8579: latest.jsonl は全行でいちばん新しい。アーカイブの後ろに
        # 置くと行予算の打ち切りで真っ先に落ちるため、先頭に来ることを固定する。
        self._write_game("20261225_100000_score0100.jsonl", [_row(turn=1)])
        self._write_game("latest.jsonl", [_row(turn=9)])
        corpus = MODULE.collect_corpus(self.root)
        self.assertEqual(corpus["games"][0]["name"], "live_current_game.jsonl")

    def test_row_budget_is_not_exceeded_by_whole_game(self):
        # docich#8579: 試合単位アトミック性のもとでも、追加で予算を超える試合は
        # 丸ごと見送る (最新1本は必ず残る)。
        self._write_game("20261225_100000_score0100.jsonl", [_row(turn=t) for t in range(40)])
        self._write_game("20261226_100000_score0200.jsonl", [_row(turn=t) for t in range(40)])
        corpus = MODULE.collect_corpus(self.root, max_rows=50)
        # 最新40行 + 次の40行は予算超過になるため見送り
        self.assertEqual(corpus["meta"]["rows"], 40)
        self.assertEqual(corpus["meta"]["games"], 1)

    def test_row_budget_always_keeps_newest_game(self):
        self._write_game("20261226_100000_score0200.jsonl", [_row(turn=t) for t in range(80)])
        corpus = MODULE.collect_corpus(self.root, max_rows=10)
        self.assertEqual(corpus["meta"]["games"], 1)
        self.assertEqual(corpus["meta"]["rows"], 80)

    def test_prepare_records_trimmed_counts(self):
        import unittest.mock as mock
        # 行ごとにばらつきを入れて gzip 圧縮を効かせない (反復行だと極小に
        # 潰れてトリムが発火しない)
        rows = [_row(turn=t, score=1000 + t * 37, decision_x=-3.0 + (t % 61) * 0.097) for t in range(300)]
        rows2 = [_row(turn=t, score=2000 + t * 53, decision_x=-2.9 + (t % 57) * 0.101) for t in range(300)]
        self._write_game("20261225_100000_score0100.jsonl", rows)
        self._write_game("20261226_100000_score0200.jsonl", rows2)
        # バイト予算を小さくしてトリムを強制する
        with mock.patch.object(MODULE, "MAX_BUNDLE_BYTES", 4096):
            meta = MODULE.prepare(self.root, now_ms=1000)
        self.assertEqual(meta["games"], 1)
        self.assertEqual(meta["trimmed_games"], 1)
        self.assertEqual(meta["trimmed_rows"], 300)
        self.assertEqual(meta["scan_games"], 2)

    def test_prepare_rejects_symlinked_staging_dir(self):
        import unittest.mock as mock
        self._write_game("20261226_100000_score0200.jsonl", [_row(turn=1)])
        state_dir = self.root / "soren91/tmp/state"
        target = self.root / "elsewhere"
        target.mkdir()
        state_dir.rmdir()
        state_dir.symlink_to(target, target_is_directory=True)
        # バンドルサイズをトリム不要なまま、symlink 途中経路で拒否されること
        with self.assertRaises(Exception):
            MODULE.prepare(self.root, now_ms=1000)


class ReplayCorpusWorkflowTests(unittest.TestCase):
    def test_workflow_pins_owner_and_transport_contract(self):
        text = WORKFLOW_PATH.read_text(encoding="utf-8")
        self.assertIn("github.actor_id == 9018513", text)
        self.assertIn("github.triggering_actor == 'azumag'", text)
        self.assertIn("inputs.confirm == 'production'", text)
        self.assertIn("github.event.comment.body == '/soren-replay-corpus-export'", text)
        self.assertIn("environment: vm-operations", text)
        self.assertIn("soren_replay_corpus_export.py prepare", text)
        # 共有ステージングの chunk 選択と掃除は既存の transport コマンドを使う
        self.assertIn("soren91_evidence_export.py select $index", text)
        self.assertIn("soren91_evidence_export.py clear", text)
        self.assertIn("group: soren91-evidence-export-", text)
        self.assertIn("retention-days: 1", text)
        # 本文への任意出力を埋め込まない ( artifact のみ )
        self.assertNotIn("GITHUB_STEP_SUMMARY", text)

    def test_authorize_script_contract(self):
        text = AUTH_PATH.read_text(encoding="utf-8")
        self.assertIn('WORKFLOW = ".github/workflows/soren-replay-corpus-export.yml"', text)
        self.assertIn('COMMENT_COMMAND = "/soren-replay-corpus-export"', text)
        self.assertIn('ISSUE_NUMBER = "414"', text)
        self.assertIn('OWNER_ID = "9018513"', text)


if __name__ == "__main__":
    unittest.main()
