#!/usr/bin/env python3
"""jiji速報アーカイブJSONLの回帰テスト。"""
import datetime as dt
import json
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import jiji_breaking_archive as archive_mod  # noqa: E402


class JijiBreakingArchiveTest(unittest.TestCase):
    def _append(self, path, **kwargs):
        defaults = {
            "headline": "テスト速報",
            "summary": "要約",
            "grounding_context": "背景 https://example.com/a https://example.com/a",
            "source_mode": "headline",
            "now": dt.datetime(2026, 12, 10, 3, 0, tzinfo=dt.timezone.utc),
        }
        defaults.update(kwargs)
        return archive_mod.append_record(path, **defaults)

    def test_appends_valid_json_record_with_expected_fields(self):
        with tempfile.TemporaryDirectory() as td:
            path = pathlib.Path(td) / "jiji_breaking_archive.jsonl"
            record = self._append(path)
            rows = path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(rows), 1)
            parsed = json.loads(rows[0])
            self.assertEqual(parsed["id"], record["id"])
            self.assertEqual(len(parsed["id"]), 16)
            self.assertEqual(parsed["ts"], "2026-12-10T03:00:00Z")
            self.assertEqual(parsed["headline"], "テスト速報")
            self.assertEqual(parsed["summary"], "要約")
            self.assertEqual(parsed["urls"], ["https://example.com/a"])
            self.assertEqual(parsed["source_mode"], "headline")

    def test_rotates_to_latest_100_records(self):
        with tempfile.TemporaryDirectory() as td:
            path = pathlib.Path(td) / "jiji_breaking_archive.jsonl"
            for i in range(105):
                self._append(
                    path,
                    headline=f"見出し{i}",
                    now=dt.datetime(2026, 12, 10, 3, i // 60, i % 60, tzinfo=dt.timezone.utc),
                )
            rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(rows), 100)
            self.assertEqual(rows[0]["headline"], "見出し5")
            self.assertEqual(rows[-1]["headline"], "見出し104")

    def test_quotes_newlines_and_urls_are_escaped_or_normalized(self):
        with tempfile.TemporaryDirectory() as td:
            path = pathlib.Path(td) / "jiji_breaking_archive.jsonl"
            context = '第一報 "quoted"\r\n詳細は https://example.com/x?q=1&x="quote", です。\rhttps://example.com/y'
            record = self._append(
                path,
                headline='見出し "A"\n改行あり',
                summary='要約 "B"\n次行',
                grounding_context=context,
                source_mode="self_search",
            )
            line = path.read_text(encoding="utf-8").strip()
            parsed = json.loads(line)
            self.assertEqual(parsed, record)
            self.assertEqual(parsed["headline"], '見出し "A" 改行あり')
            self.assertEqual(parsed["summary"], '要約 "B" 次行')
            self.assertIn("\n", parsed["grounding_excerpt"])
            self.assertNotIn("\r", parsed["grounding_excerpt"])
            self.assertEqual(parsed["source_mode"], "self_search")
            self.assertLessEqual(len(parsed["urls"]), 5)

    def test_grounding_excerpt_is_bounded_and_invalid_source_mode_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            path = pathlib.Path(td) / "jiji_breaking_archive.jsonl"
            record = self._append(path, grounding_context="あ" * 1300)
            self.assertEqual(len(record["grounding_excerpt"]), 1200)
            with self.assertRaises(ValueError):
                self._append(path, source_mode="invalid")

    def test_body_is_stored_only_when_present_and_old_shape_is_kept(self):
        with tempfile.TemporaryDirectory() as td:
            path = pathlib.Path(td) / "jiji_breaking_archive.jsonl"
            without = self._append(path)
            self.assertNotIn("body", without)
            with_body = self._append(path, body="政府は新しい制度を発表しました。\r\n対象は全国です。")
            self.assertEqual(with_body["body"], "政府は新しい制度を発表しました。\n対象は全国です。")
            rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
            self.assertNotIn("body", rows[0])
            self.assertEqual(rows[1]["body"], with_body["body"])

    def test_body_is_bounded_at_a_sentence_boundary(self):
        with tempfile.TemporaryDirectory() as td:
            path = pathlib.Path(td) / "jiji_breaking_archive.jsonl"
            sentence = "あ" * 99 + "。"
            record = self._append(path, body=sentence * 40)
            self.assertLessEqual(len(record["body"]), archive_mod.MAX_BODY_CHARS)
            self.assertTrue(record["body"].endswith("。"))
            self.assertEqual(len(record["body"]) % 100, 0)

    def test_cli_reads_body_file_and_stays_compatible_without_it(self):
        with tempfile.TemporaryDirectory() as td:
            base = pathlib.Path(td)
            archive = base / "jiji_breaking_archive.jsonl"
            body_file = base / "body.txt"
            body_file.write_text("本文の一文目です。二文目です。\n", encoding="utf-8")
            common = ["--archive", str(archive), "--headline", "見出し", "--source-mode", "headline"]
            self.assertEqual(archive_mod.main([*common, "--body-file", str(body_file)]), 0)
            self.assertEqual(archive_mod.main(common), 0)
            rows = [json.loads(line) for line in archive.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(rows[0]["body"], "本文の一文目です。二文目です。")
            self.assertNotIn("body", rows[1])


if __name__ == "__main__":
    unittest.main()
