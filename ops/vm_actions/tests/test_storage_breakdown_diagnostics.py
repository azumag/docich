import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
COLLECTOR = ROOT / "ops" / "vm_actions" / "collect_diagnostics.py"
SUMMARIZER = ROOT / "ops" / "vm_actions" / "summarize_storage.py"
ARTIFACT_SCANNER = ROOT / "ops" / "vm_actions" / "scan_sys_tmp_test_artifacts.py"


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


collector = load_module("storage_breakdown_tested", COLLECTOR)
summary = load_module("summarize_storage_tested", SUMMARIZER)
artifact_scanner = load_module("sys_tmp_artifact_scanner_tested", ARTIFACT_SCANNER)



class OpenCodeSessionAttributionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / "opencode.db"
        self.now = 1_800_000_000
        con = sqlite3.connect(self.db)
        con.executescript(
            """
            create table session(
                id text primary key,
                title text not null,
                time_created integer not null
            );
            create table message(
                id text primary key,
                session_id text not null,
                data text not null
            );
            create table part(
                id text primary key,
                session_id text not null,
                data text not null
            );
            create table event(
                id text primary key,
                aggregate_id text not null,
                data text not null
            );
            """
        )
        fresh = int((self.now - 60) * 1000)
        old = int((self.now - 2 * 86400) * 1000)
        rows = (
            ("s-radio", "docich:radio_prepass", fresh),
            ("s-comment", "docich:comment", fresh),
            ("s-soren91", "docich:soren91", fresh),
            ("s-secret", "SECRET_DYNAMIC_TITLE", fresh),
            ("s-old", "docich:radio_main", old),
        )
        con.executemany("insert into session values (?,?,?)", rows)
        con.executemany(
            "insert into message values (?,?,?)",
            (
                ("m1", "s-radio", "x" * 11),
                ("m2", "s-radio", "y" * 13),
                ("m3", "s-comment", "z" * 7),
                ("m4", "s-soren91", "s" * 19),
                ("m-secret", "s-secret", "SECRET" * 100),
                ("m-old", "s-old", "o" * 999),
            ),
        )
        con.executemany(
            "insert into part values (?,?,?)",
            (
                ("p1", "s-radio", "p" * 5),
                ("p2", "s-comment", "q" * 3),
            ),
        )
        con.executemany(
            "insert into event values (?,?,?)",
            (
                ("e1", "s-radio", "e" * 101),
                ("e2", "s-radio", "f" * 103),
                ("e3", "s-comment", "g" * 17),
            ),
        )
        con.commit()
        con.close()

    def test_collects_fixed_bucket_metadata_only(self):
        result = collector._collect_opencode_session_attribution(self.db, self.now)
        self.assertTrue(result["scan_complete"])
        self.assertTrue(result["schema_supported"])
        radio = result["buckets"]["radio_prepass"]
        self.assertEqual(radio["sessions"], 1)
        self.assertEqual(radio["messages"], 2)
        self.assertEqual(radio["message_data_chars"], 24)
        self.assertEqual(radio["message_max_chars"], 13)
        self.assertEqual(radio["parts"], 1)
        self.assertEqual(radio["part_data_chars"], 5)
        self.assertEqual(radio["events"], 2)
        self.assertEqual(radio["event_data_chars"], 204)
        self.assertEqual(radio["event_max_chars"], 103)

        comment = result["buckets"]["comment"]
        self.assertEqual(comment["sessions"], 1)
        self.assertEqual(comment["message_data_chars"], 7)
        self.assertEqual(comment["event_data_chars"], 17)
        self.assertEqual(result["buckets"]["soren91"]["sessions"], 1)
        self.assertEqual(result["buckets"]["soren91"]["message_data_chars"], 19)
        self.assertEqual(result["buckets"]["radio_main"]["sessions"], 0)

        coverage = result["coverage"]
        self.assertTrue(coverage["scan_complete"])
        self.assertEqual(coverage["all_sessions"], 4)
        self.assertEqual(coverage["attributed_sessions"], 3)
        self.assertEqual(coverage["unattributed_sessions"], 1)
        self.assertEqual(coverage["unattributed_15m_sessions"], 1)
        self.assertEqual(coverage["unattributed_1h_sessions"], 1)
        self.assertEqual(coverage["unattributed_2h_sessions"], 1)
        self.assertEqual(coverage["unattributed_6h_sessions"], 1)
        self.assertEqual(coverage["unattributed_latest_age_sec"], 60)

        encoded = json.dumps(result)
        self.assertNotIn("SECRET_DYNAMIC_TITLE", encoded)
        self.assertNotIn("SECRETSECRET", encoded)

    def test_schema_mismatch_fails_closed(self):
        broken = Path(self.tmp.name) / "broken.db"
        con = sqlite3.connect(broken)
        con.execute("create table session(id text primary key)")
        con.commit()
        con.close()
        result = collector._collect_opencode_session_attribution(broken, self.now)
        self.assertFalse(result["scan_complete"])
        self.assertFalse(result["schema_supported"])
        self.assertEqual(
            sum(item["sessions"] for item in result["buckets"].values()),
            0,
        )

    def test_caller_buckets_match_between_collector_and_summarizer(self):
        self.assertEqual(
            collector.OPENCODE_CALLER_BUCKETS,
            summary.OPENCODE_CALLER_BUCKETS,
        )
        self.assertEqual(
            collector.OPENCODE_CALLER_BUCKETS,
            (
                "radio_prepass",
                "radio_main",
                "corner",
                "comment",
                "improvement",
                "soren91",
                "probe",
                "other",
            ),
        )

    def test_docich_corner_session_is_attributed_to_corner_bucket(self):
        # Independent DB so the existing fixture counts stay untouched: a
        # fresh docich:corner session must land in buckets["corner"] and
        # count as attributed, never as unattributed.
        corner_db = Path(self.tmp.name) / "corner.db"
        con = sqlite3.connect(corner_db)
        con.executescript(
            """
            create table session(
                id text primary key,
                title text not null,
                time_created integer not null
            );
            create table message(
                id text primary key,
                session_id text not null,
                data text not null
            );
            create table part(
                id text primary key,
                session_id text not null,
                data text not null
            );
            create table event(
                id text primary key,
                aggregate_id text not null,
                data text not null
            );
            """
        )
        fresh = int((self.now - 60) * 1000)
        con.execute(
            "insert into session values (?,?,?)",
            ("s-corner", "docich:corner", fresh),
        )
        con.execute(
            "insert into message values (?,?,?)",
            ("m-corner", "s-corner", "c" * 11),
        )
        con.execute(
            "insert into part values (?,?,?)",
            ("p-corner", "s-corner", "p" * 7),
        )
        con.execute(
            "insert into event values (?,?,?)",
            ("e-corner", "s-corner", "e" * 13),
        )
        con.commit()
        con.close()

        result = collector._collect_opencode_session_attribution(corner_db, self.now)

        self.assertTrue(result["scan_complete"])
        self.assertTrue(result["schema_supported"])
        corner = result["buckets"]["corner"]
        self.assertEqual(corner["sessions"], 1)
        self.assertEqual(corner["messages"], 1)
        self.assertEqual(corner["message_data_chars"], 11)
        self.assertEqual(corner["parts"], 1)
        self.assertEqual(corner["part_data_chars"], 7)
        self.assertEqual(corner["events"], 1)
        self.assertEqual(corner["event_data_chars"], 13)

        coverage = result["coverage"]
        self.assertTrue(coverage["scan_complete"])
        self.assertEqual(coverage["all_sessions"], 1)
        self.assertEqual(coverage["attributed_sessions"], 1)
        self.assertEqual(coverage["unattributed_sessions"], 0)


class StorageBreakdownTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.home = self.base / "home"
        self.soren = self.home / "soren"
        self.prod = self.home / "docich"
        self.voicevox = self.base / "voicevox"
        for path in (self.soren, self.prod, self.voicevox):
            path.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, path, size):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
        return path

    def collect(self, max_entries=1000):
        return collector._collect_storage_breakdown(
            self.soren,
            self.prod,
            home_root=self.home,
            voicevox_root=self.voicevox,
            sys_tmp=self.base / "tmp",
            var_log=self.base / "varlog",
            swap_file=self.base / "swapfile",
            max_entries=max_entries,
        )

    def test_collects_fixed_db_wal_shm_and_tree_categories(self):
        default = self.home / ".local/share/opencode/opencode.db"
        worker = self.soren / "tmp/state/xdg_data/opencode/opencode.db"
        self.write(default, 5000)
        self.write(Path(str(default) + "-wal"), 9000)
        self.write(worker, 7000)
        self.write(self.soren / "logs/soren_loop.log", 6000)
        self.write(self.soren / "strategy_versions_archive/by_hash/a.py", 8000)
        self.write(self.voicevox / "voicevox.7z.001", 10000)
        (self.prod / ".git").mkdir()

        result = self.collect()

        self.assertEqual(result["version"], 2)
        self.assertTrue(result["categories_overlap"])
        self.assertEqual(result["opencode_default"]["present_count"], 2)
        self.assertTrue(result["opencode_default"]["db"]["present"])
        self.assertTrue(result["opencode_default"]["wal"]["present"])
        self.assertFalse(result["opencode_default"]["shm"]["present"])
        self.assertGreater(result["opencode_default"]["allocated_bytes"], 0)
        self.assertEqual(result["opencode_worker"]["present_count"], 1)
        self.assertTrue(result["soren_logs"]["scan_complete"])
        self.assertGreater(result["soren_logs"]["allocated_bytes"], 0)
        self.assertTrue(result["strategy_archive"]["present"])
        self.assertTrue(result["voicevox_archive"]["present"])

        encoded = json.dumps(result)
        self.assertNotIn(str(self.base), encoded)
        self.assertNotIn("soren_loop.log", encoded)


    def test_tsuitate_reclaim_gate_explains_fixed_rejections_without_identities(self):
        sys_tmp = self.base / "tmp"
        sys_tmp.mkdir()
        idle = sys_tmp / "tsuitate-idle-gate"
        not_idle = sys_tmp / "tsuitate-not-idle-gate"
        checkout = sys_tmp / "tsuitate-checkout-gate"
        for directory in (idle, not_idle, checkout):
            directory.mkdir()
            (directory / "result.json").write_bytes(b"x" * 100)
        (checkout / ".git").write_text("gitdir: elsewhere")
        old = collector.time.time() - 4 * 86400
        for directory in (idle, not_idle, checkout):
            for child in directory.iterdir():
                os.utime(child, (old, old))
            os.utime(directory, (old, old))
        os.utime(not_idle / "result.json", None)

        result = self.collect()

        gate = result["sys_tmp_tsuitate_reclaim_gate"]
        self.assertTrue(gate["scan_complete"])
        self.assertEqual(gate["reference_gate"], "required")
        self.assertEqual(gate["idle_seconds"], artifact_scanner.TSUITATE_WORK_IDLE_SECONDS)
        self.assertEqual(gate["seen_count"], 3)
        self.assertEqual(gate["pre_reference_candidate_count"], 1)
        self.assertEqual(gate["reject_not_idle_count"], 1)
        self.assertEqual(gate["reject_not_idle_descendant_count"], 1)
        self.assertEqual(gate["first_not_idle_probe_age_lt1h_count"], 1)
        self.assertEqual(gate["reject_git_present_count"], 1)
        self.assertNotIn("reject_owner_count", gate)
        encoded = json.dumps(result)
        for identity in (str(sys_tmp), idle.name, not_idle.name, checkout.name, "result.json"):
            self.assertNotIn(identity, encoded)

    def test_symlink_root_is_not_followed_and_fails_closed(self):
        outside = self.base / "outside"
        outside.mkdir()
        self.write(outside / "large.bin", 1024 * 1024)
        profile = self.soren / "tmp/soviet_local_chromium_profile"
        profile.parent.mkdir(parents=True)
        profile.symlink_to(outside, target_is_directory=True)

        result = self.collect()
        item = result["browser_profile"]

        self.assertTrue(item["present"])
        self.assertFalse(item["scan_complete"])
        self.assertEqual(item["symlink_entries"], 1)
        self.assertLess(item["allocated_bytes"], 1024 * 1024)
        self.assertNotIn(str(outside), json.dumps(result))

    def test_entry_bound_marks_scan_incomplete_instead_of_complete_partial(self):
        logs = self.soren / "logs"
        logs.mkdir()
        for i in range(10):
            self.write(logs / f"{i}.log", 100)

        result = self.collect(max_entries=3)
        item = result["soren_logs"]

        self.assertFalse(item["scan_complete"])
        self.assertLessEqual(item["count"], 3)

    def test_hardlinks_are_not_double_charged(self):
        logs = self.soren / "logs"
        logs.mkdir()
        first = self.write(logs / "a.log", 8192)
        os.link(first, logs / "b.log")

        result = self.collect()
        item = result["soren_logs"]

        self.assertTrue(item["scan_complete"])
        self.assertEqual(item["hardlink_duplicates"], 1)

    def test_sys_tmp_fixed_shapes_are_recursive_ranked_and_identity_free(self):
        sys_tmp = self.base / "tmp"
        self.write(sys_tmp / "devin-overflows-a/child/content.txt", 128 * 1024)
        self.write(sys_tmp / "tsuitate-exp/out.json", 64 * 1024)
        self.write(sys_tmp / "exp-loose.pkl.gz", 32 * 1024)
        repo = sys_tmp / "clone-a"
        (repo / ".git").mkdir(parents=True)
        self.write(repo / "data.bin", 16 * 1024)
        self.write(sys_tmp / "plain/data.bin", 8 * 1024)
        self.write(sys_tmp / "capture.png", 4 * 1024)
        self.write(sys_tmp / "tsuitate-eval-candidates12-deadbeef.json", 6 * 1024)
        self.write(sys_tmp / "tsuitate-records-6306.json", 1024)
        self.write(sys_tmp / "issue6994-comment.md", 1024)
        self.write(sys_tmp / "pr_newcorner_batch_body.md", 1024)
        self.write(sys_tmp / "scan-cross.out", 1024)
        self.write(sys_tmp / "remote.log.1-2-3", 2048)
        self.write(sys_tmp / "docich-cpu-profile-latest.json", 512)
        self.write(sys_tmp / "feat72_cache.pkl", 1024)
        self.write(sys_tmp / "ohlcv43_cache.pkl", 1024)
        self.write(sys_tmp / "pursuit-1.png", 1024)
        self.write(sys_tmp / "pursuit12-3.png", 1024)
        self.write(sys_tmp / "decisions-6306.jsonl", 1024)
        self.write(sys_tmp / "decisions-6306-full.jsonl", 1024)
        self.write(sys_tmp / "ev42_hanjuku_decisions.jsonl", 1024)
        self.write(sys_tmp / "devin-eval-sweep1.json", 1024)
        self.write(sys_tmp / "dsh-ab-v29.json", 1024)
        self.write(sys_tmp / "eval-v25-final.json", 1024)
        self.write(sys_tmp / "devin-eval-old.json.gz", 1024)
        self.write(sys_tmp / "audit-6296.jsonl", 1024)
        self.write(sys_tmp / "decisions-6272.json", 1024)
        self.write(sys_tmp / ".bun-1001-deadbeef.so", 1024)
        self.write(sys_tmp / "bitbank_jpy_5m_3d.json", 1024)
        self.write(sys_tmp / "i5871.json", 1024)
        self.write(sys_tmp / "devin-export-20261212.json", 1024)
        self.write(sys_tmp / "gen3.diff", 1024)
        self.write(sys_tmp / "vmops-49194256045.log", 1024)
        self.write(sys_tmp / "ci-watch-47991679282.log", 1024)
        self.write(sys_tmp / "pr7052.diff", 1024)
        self.write(sys_tmp / "docich-issue-6851.json", 1024)
        self.write(sys_tmp / "gh-cli-cache/cache.bin", 1024)
        self.write(sys_tmp / "node-compile-cache/cache.bin", 1024)
        self.write(sys_tmp / "hanjuku-decision-sheets/sheet.bin", 1024)
        self.write(sys_tmp / "docich-exp-code/work.bin", 1024)
        self.write(sys_tmp / "issue-round-395/work.bin", 1024)
        self.write(sys_tmp / "probe5754/data.bin", 1024)
        self.write(sys_tmp / "vmops-48786228072/log.bin", 1024)
        self.write(sys_tmp / "job148721470445/out.bin", 1024)
        self.write(sys_tmp / "tsuitate-candidates/candidate.js", 1024)
        self.write(sys_tmp / "pr6416-junit/result.xml", 1024)
        self.write(sys_tmp / "docich-tts-abc123_x/data.bin", 1024)
        self.write(sys_tmp / "eloop_radio_parse_a1B2c3D4/result.txt", 1024)
        self.write(sys_tmp / "docich-chat-ABC123_x/data.bin", 1024)

        result = self.collect()
        item = result["sys_tmp"]
        top = result["sys_tmp_top_level"]
        shapes = top["fixed_shapes"]

        self.assertTrue(item["scan_complete"])
        self.assertTrue(top["scan_complete"])
        self.assertEqual(shapes["devin_overflow"]["count"], 3)
        self.assertEqual(shapes["evaluation_artifact"]["count"], 10)
        self.assertGreater(shapes["devin_overflow"]["allocated_bytes"],
                           shapes["evaluation_artifact"]["allocated_bytes"])
        self.assertGreater(shapes["git_worktree"]["allocated_bytes"], 0)
        self.assertEqual(top["fixed_shape_order"][:2],
                         ["devin_overflow", "evaluation_artifact"])
        self.assertEqual(shapes["agent_ops_file"]["count"], 8)
        self.assertEqual(shapes["agent_log_file"]["count"], 3)
        self.assertEqual(shapes["runtime_probe_file"]["count"], 1)
        self.assertEqual(shapes["cache_file"]["count"], 4)
        self.assertEqual(shapes["visual_eval_evidence"]["count"], 2)
        self.assertEqual(shapes["runtime_evidence_file"]["count"], 5)
        self.assertEqual(shapes["cache_dir"]["count"], 4)
        self.assertEqual(shapes["runtime_evidence_dir"]["count"], 2)
        self.assertEqual(shapes["runtime_probe_dir"]["count"], 2)
        self.assertEqual(shapes["agent_ops_dir"]["count"], 6)
        self.assertEqual(shapes["agent_workspace_dir"]["count"], 4)
        self.assertEqual(shapes["runtime_scratch_dir"]["count"], 4)
        self.assertEqual(shapes["other_dir"]["count"], 4)
        self.assertEqual(shapes["other_file"]["count"], 2)
        self.assertEqual(top["by_extension"]["png"]["count"], 3)
        self.assertEqual(top["git_worktree"]["count"], 1)
        encoded = json.dumps(result)
        for identity in ("devin-overflows-a", "clone-a", "content.txt", "data.bin",
                         "issue6994-comment.md", "remote.log.1-2-3",
                         "feat72_cache.pkl", "pursuit12-3.png",
                         "decisions-6306.jsonl", "devin-eval-sweep1.json",
                         "audit-6296.jsonl", ".bun-1001-deadbeef.so",
                         "i5871.json", "vmops-49194256045.log",
                         "gh-cli-cache", "docich-exp-code", "probe5754",
                         "docich-tts-abc123_x", "eloop_radio_parse_a1B2c3D4",
                         "vmops-48786228072", "issue-round-395",
                         "tsuitate-candidates", "pr6416-junit"):
            self.assertNotIn(identity, encoded)

    def test_sys_tmp_runtime_helper_dirs_are_fixed_shapes(self):
        sys_tmp = self.base / "tmp"
        for name in (
            "soren-repair-model-abc123_x",
            "vm-repair-broker-z9y8x7w6",
            "soren91-launcher-qwe123_x",
            "docich-comment-canary-abc123_x",
            "docich-web-material-z9y8x7w6",
            "docich-web-batch-abc123_x",
            "docich-bot-weights-z9y8x7w6",
            "docich-paper-primary-abc123_x",
            "docich-ninvaders-cand-z9y8x7w6",
            "docich-web-direct-z9y8x7w6",
            "docich-research-abc123_x",
            "docich-paper-ai-canary-z9y8x7w6",
            "hanjuku-preview-abc123_x",
            "hanjuku-recipient-z9y8x7w6",
            "n04b-repro-abc123_x",
            "docich-say-text-abc123_x",
        ):
            (sys_tmp / name).mkdir(parents=True)

        result = self.collect()
        shapes = result["sys_tmp_top_level"]["fixed_shapes"]

        self.assertEqual(shapes["runtime_scratch_dir"]["count"], 16)
        self.assertEqual(shapes["other_dir"]["count"], 0)
        encoded = json.dumps(result)
        for identity in ("soren-repair-model-abc123_x", "docich-web-batch-abc123_x"):
            self.assertNotIn(identity, encoded)

    def test_sys_tmp_generic_temp_and_runtime_file_shapes_are_fixed_and_identity_free(self):
        sys_tmp = self.base / "tmp"
        self.write(sys_tmp / "tmpabc12345/data.bin", 1024)
        self.write(sys_tmp / "tmp.Ab12cd34Ef/data.bin", 1024)
        self.write(sys_tmp / "tmpABC12345/data.bin", 1024)
        self.write(sys_tmp / "tmpabcdefgh", 1024)
        self.write(sys_tmp / "voicevox_12345.wav", 1024)
        self.write(sys_tmp / "coeiroink_test.wav", 1024)
        self.write(sys_tmp / "gtts_chunk_123_4.mp3", 1024)
        self.write(sys_tmp / "gtts_concat_123.txt", 1024)
        self.write(sys_tmp / "google_tts_123_1700000000.mp3", 1024)
        self.write(sys_tmp / "sing_wav_1700000000_123.wav", 1024)
        self.write(sys_tmp / "tts.mp3", 1024)
        self.write(sys_tmp / "eloop_radio_prompt_a1B2c3D4", 1024)
        self.write(sys_tmp / "eloop_comment_prompt_batch_a1B2c3D4", 1024)
        self.write(sys_tmp / "eloop_comment_speech_a1B2c3D4.json", 1024)
        self.write(sys_tmp / "soren_comment_ja_a1B2c3D4", 1024)
        self.write(sys_tmp / "soren_comment_bilingual_a1B2c3D4", 1024)
        self.write(sys_tmp / "eloop_comment_screen_text_a1B2c3D4", 1024)
        self.write(sys_tmp / "eloop_comment_profile_abc123_x", 1024)
        self.write(sys_tmp / "sing_score_1700000000_123.json", 1024)
        self.write(sys_tmp / "news_spam_prompt_Abc123XY", 1024)
        self.write(sys_tmp / "docich_direct_validator_Abc123XY", 1024)
        self.write(sys_tmp / "eloop_radio_prompt_secret", 1024)
        self.write(sys_tmp / "soren_comment_ja_short", 1024)
        self.write(sys_tmp / "sing_score_1700000000_123.json.extra", 1024)

        result = self.collect()
        shapes = result["sys_tmp_top_level"]["fixed_shapes"]

        self.assertTrue(result["sys_tmp_top_level"]["scan_complete"])
        self.assertEqual(shapes["generic_temp_dir"]["count"], 4)
        self.assertEqual(shapes["other_dir"]["count"], 2)
        self.assertEqual(shapes["generic_temp_file"]["count"], 1)
        self.assertEqual(shapes["runtime_audio_file"]["count"], 7)
        self.assertEqual(shapes["runtime_scratch_file"]["count"], 10)
        self.assertEqual(shapes["other_file"]["count"], 3)
        encoded = json.dumps(result)
        for identity in ("tmpabc12345", "tmp.Ab12cd34Ef", "voicevox_12345.wav",
                         "eloop_radio_prompt_a1B2c3D4", "news_spam_prompt_Abc123XY"):
            self.assertNotIn(identity, encoded)

    def test_sys_tmp_root_census_uses_fixed_features_without_identity(self):
        sys_tmp = self.base / "tmp"
        for name in (
            "123e4567-e89b-42d3-a456-426614174000",
            "a" * 32,
            "abcdef",
            "abcdefghi",
            "alpha-beta-Ab12cd",
            "foo_bar_Abc123",
            "org.chromium.Ab12cd",
            ".hiddendir",
        ):
            self.write(sys_tmp / name / "payload.bin", 128)
        for name in (
            "plainnotes", "event.json", "worker.out", "screen.png",
            "notes.txt", "pack.gz", "run.sh", "odd.weird", ".hiddenfile",
        ):
            self.write(sys_tmp / name, 128)

        result = self.collect()
        census = result["sys_tmp_top_level"]["root_census"]

        self.assertTrue(census["scan_complete"])
        self.assertEqual(census["total_count"], 17)
        self.assertEqual(census["shapes"]["other_dir"], 8)
        self.assertEqual(census["shapes"]["other_file"], 9)
        self.assertEqual(census["other_dir_features"], {
            "uuid_like": 1,
            "hex_32": 1,
            "alnum_6_8": 1,
            "alnum_9_16": 1,
            "kebab_alnum_tail": 1,
            "snake_alnum_tail": 1,
            "dotted_alnum_tail": 1,
            "hidden": 1,
        })
        self.assertEqual(census["other_file_features"], {
            "no_extension": 1,
            "json_like": 1,
            "log_like": 1,
            "media": 1,
            "text_like": 1,
            "archive": 1,
            "script": 1,
            "other_extension": 1,
            "hidden": 1,
        })
        self.assertEqual(census["other_dir_mtime_age_buckets"], {"lt_1h": 8})
        self.assertEqual(census["other_file_age_buckets"], {"lt_1h": 9})
        self.assertEqual(census["other_dir_entry_buckets"], {"one": 8})
        self.assertEqual(census["other_dir_tree_allocated_buckets"], {"lt_64k": 8})
        self.assertEqual(
            set(census["other_dir_feature_tree_bytes"]),
            set(census["other_dir_features"]),
        )
        self.assertTrue(all(total > 0 for total in census["other_dir_feature_tree_bytes"].values()))
        self.assertEqual(census["other_dir_feature_tree_incomplete"], {})
        self.assertEqual(census["other_dir_tree_crosstab_distinct"], 8)
        self.assertEqual(len(census["other_dir_tree_crosstab"]), 8)
        for key, item in census["other_dir_tree_crosstab"].items():
            feature, size_bucket, age_bucket = key.split("|")
            self.assertIn(feature, census["other_dir_features"])
            self.assertEqual(size_bucket, "lt_64k")
            self.assertEqual(age_bucket, "lt_1h")
            self.assertEqual(item["count"], 1)
            self.assertGreater(item["allocated_bytes"], 0)
        self.assertEqual(census["other_dir_tree_content_crosstab_distinct"], 8)
        self.assertEqual(len(census["other_dir_tree_content_crosstab"]), 8)
        for key, item in census["other_dir_tree_content_crosstab"].items():
            feature, category = key.split("|")
            self.assertIn(feature, census["other_dir_features"])
            self.assertEqual(category, "other_extension")
            self.assertEqual(item["files"], 1)
            self.assertEqual(item["trees"], 1)
            self.assertEqual(item["incomplete_trees"], 0)
            self.assertGreater(item["allocated_bytes"], 0)
        detailed = [key for key, item in census["other_dir_tree_content_crosstab"].items()
                    if "size_buckets" in item or "json_extensions" in item]
        self.assertEqual(len(detailed), 3)
        self.assertEqual(census["tree_scan_entries"], 16)
        self.assertEqual(sum(census["other_file_allocated_buckets"].values()), 9)
        encoded = json.dumps(result)
        for identity in ("alpha-beta-Ab12cd", "org.chromium.Ab12cd",
                         "plainnotes", "worker.out", "odd.weird"):
            self.assertNotIn(identity, encoded)

    def test_sys_tmp_root_crosstab_aggregates_same_feature_size_and_age(self):
        sys_tmp = self.base / "tmp"
        names = ("alpha-one-Ab12cd", "beta-two-Zy98xw")
        aged = 1700000000 - 10 * 86400
        for name in names:
            directory = sys_tmp / name
            self.write(directory / "payload.bin", 128)
            for path in (directory / "payload.bin", directory):
                os.utime(path, (aged, aged))

        with patch.object(collector.time, "time", return_value=1700000000):
            census = collector._scan_sys_tmp_root_census(sys_tmp)

        key = "kebab_alnum_tail|lt_64k|7d_30d"
        self.assertEqual(census["other_dir_tree_crosstab_distinct"], 1)
        self.assertEqual(census["other_dir_tree_crosstab"][key]["count"], 2)
        self.assertEqual(
            census["other_dir_tree_crosstab"][key]["allocated_bytes"],
            census["other_dir_feature_tree_bytes"]["kebab_alnum_tail"],
        )
        encoded = json.dumps(census)
        for identity in names:
            self.assertNotIn(identity, encoded)

    def test_sys_tmp_tree_crosstab_splits_one_to_seven_day_age_by_day(self):
        sys_tmp = self.base / "tmp"
        now = 1700000000
        cases = (
            ("alpha-one-Ab12cd", 1 * 86400, "1d_2d"),
            ("beta-two-Zy98xw", 3 * 86400, "3d_4d"),
            ("gamma-three-Qw12er", 6 * 86400, "6d_7d"),
        )
        for name, age, _bucket in cases:
            directory = sys_tmp / name
            self.write(directory / "payload.bin", 128)
            stamp = now - age
            for path in (directory / "payload.bin", directory):
                os.utime(path, (stamp, stamp))

        with patch.object(collector.time, "time", return_value=now):
            census = collector._scan_sys_tmp_root_census(sys_tmp)

        keys = set(census["other_dir_tree_crosstab"])
        self.assertEqual(
            keys,
            {f"kebab_alnum_tail|lt_64k|{bucket}" for _name, _age, bucket in cases})

    def test_sys_tmp_tree_content_categories_dedupe_hardlinks_without_identity(self):
        sys_tmp = self.base / "tmp"
        first = sys_tmp / "alpha-one-Ab12cd"
        second = sys_tmp / "beta-two-Zy98xw"
        media = self.write(first / "movie.mp4", 128)
        os.link(media, first / "copy.mp4")
        self.write(first / "data.json", 128)
        self.write(first / "notes", 128)
        self.write(second / "other.webm", 128)

        census = collector._scan_sys_tmp_root_census(sys_tmp)
        rows = census["other_dir_tree_content_crosstab"]

        self.assertEqual(rows["kebab_alnum_tail|media"]["files"], 2)
        self.assertEqual(rows["kebab_alnum_tail|media"]["trees"], 2)
        self.assertEqual(rows["kebab_alnum_tail|json_like"]["files"], 1)
        json_row = rows["kebab_alnum_tail|json_like"]
        self.assertEqual(json_row["json_extensions"]["json"]["files"], 1)
        self.assertEqual(json_row["size_buckets"]["4k_1m"]["files"], 1)
        self.assertEqual(sum(item["files"] for item in json_row["size_buckets"].values()), json_row["files"])
        self.assertEqual(sum(item["allocated_bytes"] for item in json_row["size_buckets"].values()),
                         json_row["allocated_bytes"])
        self.assertEqual(sum(item["files"] for item in json_row["json_extensions"].values()), json_row["files"])
        self.assertNotIn("json_extensions", rows["kebab_alnum_tail|media"])
        self.assertEqual(rows["kebab_alnum_tail|no_extension"]["files"], 1)
        self.assertEqual(rows["kebab_alnum_tail|media"]["incomplete_trees"], 0)
        self.assertGreaterEqual(
            rows["kebab_alnum_tail|media"]["allocated_bytes"],
            rows["kebab_alnum_tail|json_like"]["allocated_bytes"] * 2,
        )
        encoded = json.dumps(census)
        for identity in ("movie.mp4", "copy.mp4", "data.json", "other.webm"):
            self.assertNotIn(identity, encoded)

    def test_sys_tmp_tail_features_aggregate_generator_shapes_without_identity(self):
        sys_tmp = self.base / "tmp"
        for name in ("node-one-Ab12cd", "node-two-Zy98xw"):
            self.write(sys_tmp / name / "data.json", 128)
        self.write(sys_tmp / "python-one-abc12345" / "data.json", 256)
        self.write(sys_tmp / "python-one-abc12345" / "child/depth-one.json", 256)
        self.write(sys_tmp / "python-one-abc12345" / "child/grand/depth-two.json", 256)
        self.write(sys_tmp / "python-one-abc12345" / "ignored.jsonl", 256)
        self.write(sys_tmp / "other-one-Abc1234" / "data.json", 512)
        self.write(sys_tmp / "snake_one_Ab12cd" / "data.json", 2048)
        self.write(sys_tmp / "plainname" / "data.json", 1024)

        census = collector._scan_sys_tmp_root_census(sys_tmp)
        rows = census["other_dir_tail_features"]

        self.assertEqual(rows["node_mkdtemp_6"]["trees"], 3)
        self.assertEqual(rows["node_mkdtemp_6"]["json_files"], 3)
        self.assertEqual(rows["node_mkdtemp_6"]["age_buckets"]["lt_1h"]["trees"], 3)
        self.assertEqual(rows["python_tempfile_8"]["trees"], 1)
        self.assertEqual(rows["python_tempfile_8"]["age_buckets"]["lt_1h"]["trees"], 1)
        self.assertEqual(rows["python_tempfile_8"]["json_files"], 4)
        self.assertEqual(rows["python_tempfile_8"]["exact_json_root_files"], 1)
        self.assertEqual(rows["python_tempfile_8"]["exact_json_depth1_files"], 1)
        self.assertEqual(rows["python_tempfile_8"]["exact_json_deeper_files"], 1)
        self.assertEqual(rows["node_mkdtemp_6"]["exact_json_root_files"], 3)
        self.assertNotIn("exact_json_depth1_files", rows["node_mkdtemp_6"])
        self.assertEqual(rows["other_tail"]["trees"], 1)
        self.assertEqual(rows["no_random_tail"]["trees"], 1)
        self.assertGreater(rows["node_mkdtemp_6"]["allocated_bytes"], 0)
        self.assertGreater(rows["python_tempfile_8"]["json_allocated_bytes"], 0)
        self.assertEqual(rows["node_mkdtemp_6"]["incomplete_trees"], 0)
        encoded = json.dumps(census)
        for identity in ("node-one-Ab12cd", "python-one-abc12345", "other-one-Abc1234"):
            self.assertNotIn(identity, encoded)
        self.assertEqual(collector._sys_tmp_random_tail_feature("static-alpha-report"), "other_tail")

    def test_sys_tmp_tail_references_count_process_references_without_identity(self):
        sys_tmp = self.base / "tmp"
        referenced_root = sys_tmp / "probe-one-abc12345"
        unreferenced_root = sys_tmp / "probe-two-def45678"
        self.write(referenced_root / "data.json", 256)
        self.write(unreferenced_root / "data.json", 512)
        proc = self.base / "proc"
        process = proc / "1234"
        process.mkdir(parents=True)
        (process / "cmdline").write_bytes(
            b"python\0" + os.fsencode(referenced_root) + b"\0")

        census = collector._scan_sys_tmp_root_census(sys_tmp, proc_root=proc)
        rows = census["other_dir_tail_references"]
        row = rows["python_tempfile_8"]

        self.assertEqual(row["trees"], 2)
        self.assertEqual(row["referenced_trees"], 1)
        self.assertEqual(row["process_scope"], "same_user")
        self.assertTrue(row["scan_complete"])
        self.assertEqual(row["scan_processes"], 1)
        self.assertEqual(row["scan_same_user_processes"], 1)
        self.assertEqual(row["scan_foreign_processes"], 0)
        self.assertEqual(row["scan_cmdline_errors"], 0)
        self.assertEqual(row["scan_fd_cap_exceeded"], 0)
        feature = census["other_dir_tail_features"]["python_tempfile_8"]
        self.assertEqual(feature["same_user_trees"], 2)
        self.assertEqual(feature["same_user_allocated_bytes"], feature["allocated_bytes"])
        self.assertGreater(row["referenced_allocated_bytes"], 0)
        self.assertLess(row["referenced_allocated_bytes"], row["allocated_bytes"])
        encoded = json.dumps(census)
        for identity in ("probe-one-abc12345", "probe-two-def45678", "1234"):
            self.assertNotIn(identity, encoded)

    def test_sys_tmp_tail_references_missing_proc_is_explicitly_incomplete(self):
        sys_tmp = self.base / "tmp"
        self.write(sys_tmp / "probe-one-abc12345" / "data.json", 256)

        census = collector._scan_sys_tmp_root_census(
            sys_tmp, proc_root=self.base / "missing-proc")
        row = census["other_dir_tail_references"]["python_tempfile_8"]

        self.assertFalse(row["scan_complete"])
        self.assertEqual(row["trees"], 1)
        self.assertEqual(row["referenced_trees"], 0)

    def test_same_user_reference_scope_skips_foreign_processes_without_incomplete(self):
        sys_tmp = self.base / "tmp"
        root = sys_tmp / "probe-one-abc12345"
        self.write(root / "data.json", 256)
        proc = self.base / "proc"
        process = proc / "1234"
        process.mkdir(parents=True)
        (process / "cmdline").write_bytes(b"python\0" + os.fsencode(root) + b"\0")
        root_bytes = os.fsencode(root)

        foreign_stats = {}
        foreign_refs, foreign_complete = collector._sys_tmp_reference_scan(
            [root_bytes], proc_root=proc, max_proc_fds=100,
            own_pid=os.getpid(), euid=os.geteuid() + 1,
            same_user_only=True, stats=foreign_stats)
        same_refs, same_complete = collector._sys_tmp_reference_scan(
            [root_bytes], proc_root=proc, max_proc_fds=100,
            own_pid=os.getpid(), euid=os.geteuid(),
            same_user_only=True)

        self.assertEqual((foreign_refs, foreign_complete), (set(), True))
        self.assertEqual((same_refs, same_complete), ({root_bytes}, True))
        self.assertEqual(foreign_stats["processes_seen"], 1)
        self.assertEqual(foreign_stats["foreign_processes"], 1)
        self.assertEqual(foreign_stats["same_user_processes"], 0)

    def test_reference_scan_fd_cap_is_counted_as_fixed_incomplete_reason(self):
        sys_tmp = self.base / "tmp"
        root = sys_tmp / "probe-one-abc12345"
        self.write(root / "data.json", 256)
        proc = self.base / "proc"
        process = proc / "1234"
        fd_dir = process / "fd"
        fd_dir.mkdir(parents=True)
        (process / "cmdline").write_bytes(b"python\0")
        for fd in range(4):
            os.symlink("/dev/null", fd_dir / str(fd))
        stats = {}

        refs, complete = collector._sys_tmp_reference_scan(
            [os.fsencode(root)], proc_root=proc, max_proc_fds=2,
            own_pid=os.getpid(), euid=os.geteuid(),
            same_user_only=True, stats=stats)

        self.assertEqual(refs, set())
        self.assertFalse(complete)
        self.assertEqual(stats["fd_cap_exceeded"], 1)
        self.assertEqual(stats["fds_seen"], 3)
        self.assertEqual(stats["same_user_processes"], 1)

    def test_sys_tmp_root_json_name_features_are_fixed_shapes_without_identity(self):
        sys_tmp = self.base / "tmp"
        root = sys_tmp / "probe-json-abc12345"
        names = (
            "550e8400-e29b-41d4-a716-446655440000.json",
            "tsuitate-v44-eval-20261224.json",
            "checkpoint-n9-2.json",
            "session-output.json",
            "match-seed-1.json",
            "egg-card-result.json",
            "2026-12-24-result.json",
            "12345678.json",
            "abcdef0123456789.json",
            "misc-ab12cd.json",
            "runtime_result.json",
            "runtime-result.json",
            "misc.json",
            "odd.name-part.json",
            "sp ace.json",
            "child/nested_result.json",
        )
        for name in names:
            self.write(root / name, 128)

        self.assertEqual(summary.SYS_TMP_ROOT_JSON_NAME_FEATURES,
                         collector.SYS_TMP_ROOT_JSON_NAME_FEATURES)
        census = collector._scan_sys_tmp_root_census(sys_tmp)
        rows = census["other_dir_root_json_name_crosstab"]

        direct_expected = {
            "550e8400-e29b-41d4-a716-446655440000.json": "uuid_like",
            "tsuitate-v44-eval-20261224.json": "token_tsuitate",
            "checkpoint-n9-2.json": "token_checkpoint",
            "session-output.json": "token_session",
            "match-seed-1.json": "token_match",
            "egg-card-result.json": "token_egg",
            "2026-12-24-result.json": "timestamped",
            "12345678.json": "decimal",
            "abcdef0123456789.json": "hex",
            "misc-ab12cd.json": "random_tail",
            "runtime_result.json": "snake_words",
            "runtime-result.json": "kebab_words",
            "misc.json": "single_token",
            "odd.name-part.json": "separated_mixed",
            "sp ace.json": "other",
        }
        for filename, shape in direct_expected.items():
            self.assertEqual(collector._sys_tmp_root_json_name_feature(filename), shape)
        for shape in ("token_checkpoint", "token_match", "token_egg"):
            key = f"python_tempfile_8|{shape}"
            self.assertEqual(rows[key]["files"], 1)
            self.assertEqual(rows[key]["trees"], 1)
        self.assertNotIn("python_tempfile_8|nested_result", rows)
        encoded = json.dumps(census)
        for identity in names:
            self.assertNotIn(identity, encoded)

    def test_sys_tmp_root_prefix_features_are_fixed_shapes_without_identity(self):
        sys_tmp = self.base / "tmp"
        roots = (
            ("docich-unknown-abc12345", "token_docich", 4096),
            ("tsuitate-v44-def45678", "token_tsuitate", 16384),
            ("misc-foo-ghi90123", "kebab_words", 8192),
            ("plain", "single_token", 128),
        )
        for name, _shape, size in roots:
            self.write(sys_tmp / name / "payload.bin", size)

        self.assertEqual(summary.SYS_TMP_ROOT_PREFIX_FEATURES,
                         collector.SYS_TMP_ROOT_PREFIX_FEATURES)
        self.assertEqual(summary.SYS_TMP_RANDOM_TAIL_FEATURE_ORDER,
                         collector.SYS_TMP_RANDOM_TAIL_FEATURES)
        for name, shape, _size in roots:
            self.assertEqual(collector._sys_tmp_root_dir_prefix_feature(name), shape)
        census = collector._scan_sys_tmp_root_census(sys_tmp)
        rows = census["other_dir_root_prefix_crosstab"]

        # Only the leading two rows per fixed tail family are retained. The
        # third python-tempfile prefix remains counted in the distinct total
        # without pushing lower-volume families out of the bounded projection.
        for shape in ("token_tsuitate", "kebab_words"):
            key = f"python_tempfile_8|{shape}"
            self.assertEqual(rows[key]["trees"], 1)
            self.assertEqual(rows[key]["incomplete_trees"], 0)
            self.assertGreater(rows[key]["allocated_bytes"], 0)
        self.assertNotIn("python_tempfile_8|token_docich", rows)
        self.assertEqual(census["other_dir_root_prefix_crosstab_distinct"], 4)
        self.assertEqual(rows["no_random_tail|single_token"]["trees"], 1)
        python_tail = census["other_dir_tail_features"]["python_tempfile_8"]
        self.assertEqual(python_tail["root_prefix_feature"], "token_tsuitate")
        self.assertGreaterEqual(python_tail["root_prefix_allocated_bytes"], 16384)
        encoded = json.dumps(census)
        for name, _shape, _size in roots:
            self.assertNotIn(name, encoded)

    def test_sys_tmp_opencode_session_diff_fingerprint_without_identity_or_symlink_escape(self):
        sys_tmp = self.base / "tmp"
        home_layout = sys_tmp / "probe-one-abc12345"
        self.write(home_layout / ".local/share/opencode/storage/session_diff/session-one.json", 128)
        self.write(home_layout / ".local/share/opencode/storage/session_diff/blob.bin", 256)
        xdg_layout = sys_tmp / "probe-two-def45678"
        self.write(xdg_layout / "opencode/storage/session_diff/session-two.json", 512)
        nested_layout = sys_tmp / "probe-three-jkl23456"
        self.write(nested_layout / "home/.local/share/opencode/storage/session_diff/session-three.json", 768)
        nested_xdg_layout = sys_tmp / "probe-four-mno34567"
        self.write(nested_xdg_layout / "home/opencode/storage/session_diff/session-four.json", 896)
        outside = self.base / "outside-opencode"
        self.write(outside / "secret.json", 1024)
        symlink_layout = sys_tmp / "probe-five-ghi90123"
        symlink_layout.mkdir(parents=True)
        (symlink_layout / ".local").symlink_to(outside, target_is_directory=True)

        census = collector._scan_sys_tmp_root_census(sys_tmp)
        rows = census["other_dir_opencode_session_diff"]

        self.assertEqual(rows["home_xdg"]["trees"], 1)
        self.assertEqual(rows["home_xdg"]["json_files"], 1)
        self.assertGreater(rows["home_xdg"]["allocated_bytes"], rows["home_xdg"]["json_allocated_bytes"])
        self.assertEqual(rows["xdg_root"]["trees"], 1)
        self.assertEqual(rows["xdg_root"]["json_files"], 1)
        self.assertEqual(rows["nested_home_xdg"]["trees"], 1)
        self.assertEqual(rows["nested_home_xdg"]["json_files"], 1)
        self.assertEqual(rows["nested_xdg_root"]["trees"], 1)
        self.assertEqual(rows["nested_xdg_root"]["json_files"], 1)
        self.assertEqual(rows["home_xdg"]["incomplete_trees"], 0)
        self.assertNotIn("probe-five-ghi90123", json.dumps(census))
        encoded = json.dumps(census)
        for identity in ("session-one.json", "session-two.json", "session-three.json",
                         "session-four.json", "secret.json"):
            self.assertNotIn(identity, encoded)

    def test_sys_tmp_tree_signatures_are_fixed_and_do_not_follow_symlinked_children(self):
        sys_tmp = self.base / "tmp"
        docich = sys_tmp / "probe-doc-abc12345"
        self.write(docich / "src/package.json", 128)
        (docich / "ops").mkdir(parents=True)
        (docich / "scripts").mkdir(parents=True)
        (docich / "tests").mkdir()
        soviet = sys_tmp / "probe-sov-def45678"
        self.write(soviet / "strategy.py", 64)
        self.write(soviet / "eloop_lib.sh", 64)
        (soviet / "game_history").mkdir(parents=True)
        browser = sys_tmp / "probe-web-ghi90123"
        self.write(browser / "Default/preferences.json", 256)
        self.write(browser / "Local State", 64)
        nested = sys_tmp / "probe-home-mno45678"
        self.write(nested / "home/state.json", 128)
        home_root = sys_tmp / "probe-xdg-pqr90123"
        self.write(home_root / ".local/share/state.json", 128)
        symlinked = sys_tmp / "probe-link-jkl23456"
        symlinked.mkdir(parents=True)
        (symlinked / "ops").symlink_to(docich / "ops", target_is_directory=True)
        (symlinked / "src").symlink_to(docich / "src", target_is_directory=True)
        (symlinked / "scripts").symlink_to(docich / "scripts", target_is_directory=True)
        (symlinked / "tests").symlink_to(docich / "tests", target_is_directory=True)

        census = collector._scan_sys_tmp_root_census(sys_tmp)
        rows = census["other_dir_tree_signatures"]

        self.assertEqual(rows["docich_export"]["trees"], 1)
        self.assertEqual(rows["soviet_tree"]["trees"], 1)
        self.assertEqual(rows["browser_profile"]["trees"], 1)
        self.assertEqual(rows["nested_home"]["trees"], 1)
        self.assertEqual(rows["home_root"]["trees"], 1)
        self.assertGreater(rows["docich_export"]["json_allocated_bytes"], 0)
        encoded = json.dumps(census)
        for identity in ("probe-doc-abc12345", "preferences.json", "Local State"):
            self.assertNotIn(identity, encoded)

    def test_sys_tmp_tree_content_from_an_incomplete_tree_is_a_lower_bound(self):
        sys_tmp = self.base / "tmp"
        (sys_tmp / "unknown-deep").mkdir(parents=True)

        def partial_scan(_path, *, max_entries, remaining_entries, content=None, opencode=None, signatures=None, json_depths=None, root_json_names=None):
            if content is not None:
                content["media"] = {"files": 1, "allocated_bytes": 123}
            return 4096, False, 3

        with patch.object(collector, "_scan_sys_tmp_dir_tree_bounded", partial_scan):
            census = collector._scan_sys_tmp_root_census(sys_tmp)

        row = census["other_dir_tree_content_crosstab"]["separated_simple|media"]
        self.assertEqual(row, {"files": 1, "allocated_bytes": 123, "trees": 1, "incomplete_trees": 1})
        self.assertEqual(census["other_dir_feature_tree_incomplete"], {"separated_simple": 1})

    def test_sys_tmp_root_bucket_helpers_cover_fixed_boundaries(self):
        now = 1700000000
        self.assertEqual(collector._sys_tmp_root_age_bucket(now + 1, now), "future")
        self.assertEqual(collector._sys_tmp_root_age_bucket(now - 3599, now), "lt_1h")
        self.assertEqual(collector._sys_tmp_root_age_bucket(now - 3600, now), "1h_1d")
        self.assertEqual(collector._sys_tmp_root_age_bucket(now - 86399, now), "1h_1d")
        self.assertEqual(collector._sys_tmp_root_age_bucket(now - 86400, now), "1d_7d")
        self.assertEqual(collector._sys_tmp_root_age_bucket(now - 7 * 86400, now), "7d_30d")
        self.assertEqual(collector._sys_tmp_root_age_bucket(now - 30 * 86400, now), "gte_30d")

        self.assertEqual(collector._sys_tmp_root_tree_age_bucket(now + 1, now), "future")
        self.assertEqual(collector._sys_tmp_root_tree_age_bucket(now - 3599, now), "lt_1h")
        self.assertEqual(collector._sys_tmp_root_tree_age_bucket(now - 3600, now), "1h_1d")
        for day in range(1, 7):
            self.assertEqual(
                collector._sys_tmp_root_tree_age_bucket(now - day * 86400, now),
                f"{day}d_{day + 1}d")
            self.assertEqual(
                collector._sys_tmp_root_tree_age_bucket(now - ((day + 1) * 86400 - 1), now),
                f"{day}d_{day + 1}d")
        self.assertEqual(collector._sys_tmp_root_tree_age_bucket(now - 7 * 86400, now), "7d_30d")
        self.assertEqual(collector._sys_tmp_root_tree_age_bucket(now - 30 * 86400, now), "gte_30d")

        self.assertEqual(collector._sys_tmp_root_file_allocated_bucket(0), "zero")
        self.assertEqual(collector._sys_tmp_root_file_allocated_bucket(4095), "lt_4k")
        self.assertEqual(collector._sys_tmp_root_file_allocated_bucket(4096), "4k_1m")
        self.assertEqual(collector._sys_tmp_root_file_allocated_bucket(1024 * 1024), "1m_16m")
        self.assertEqual(collector._sys_tmp_root_file_allocated_bucket(16 * 1024 * 1024), "gte_16m")

        root = self.base / "entry-buckets"
        cases = {"empty": 0, "one": 1, "few": 2, "some": 11, "many": 100, "over": 101}
        for name, count in cases.items():
            directory = root / name
            directory.mkdir(parents=True)
            for index in range(count):
                (directory / f"child{index}").write_text("x")
        self.assertEqual(collector._sys_tmp_root_dir_entry_bucket(root / "empty"), "empty")
        self.assertEqual(collector._sys_tmp_root_dir_entry_bucket(root / "one"), "one")
        self.assertEqual(collector._sys_tmp_root_dir_entry_bucket(root / "few"), "2_10")
        self.assertEqual(collector._sys_tmp_root_dir_entry_bucket(root / "some"), "11_100")
        self.assertEqual(collector._sys_tmp_root_dir_entry_bucket(root / "many"), "11_100")
        self.assertEqual(collector._sys_tmp_root_dir_entry_bucket(root / "over"), "gt_100")
        self.assertEqual(collector._sys_tmp_root_dir_entry_bucket(root / "missing"), "unknown")

        self.assertEqual(collector._sys_tmp_root_dir_tree_allocated_bucket(0), "zero")
        self.assertEqual(collector._sys_tmp_root_dir_tree_allocated_bucket(64 * 1024 - 1), "lt_64k")
        self.assertEqual(collector._sys_tmp_root_dir_tree_allocated_bucket(64 * 1024), "64k_1m")
        self.assertEqual(collector._sys_tmp_root_dir_tree_allocated_bucket(1024 * 1024), "1m_16m")
        self.assertEqual(collector._sys_tmp_root_dir_tree_allocated_bucket(16 * 1024 * 1024), "16m_256m")
        self.assertEqual(collector._sys_tmp_root_dir_tree_allocated_bucket(256 * 1024 * 1024), "gte_256m")

    def test_sys_tmp_dir_tree_scan_is_bounded_and_does_not_follow_symlinks(self):
        root = self.base / "tree-scan"
        self.write(root / "nested" / "payload.bin", 128)
        outside = self.write(self.base / "outside.bin", 1024 * 1024)
        os.symlink(outside, root / "outside-link")

        allocated, complete, entries = collector._scan_sys_tmp_dir_tree_bounded(
            root, max_entries=20, remaining_entries=20)

        self.assertTrue(complete)
        self.assertEqual(entries, 4)
        self.assertLess(allocated, 128 * 1024)

        _allocated, complete, entries = collector._scan_sys_tmp_dir_tree_bounded(
            root, max_entries=1, remaining_entries=20)
        self.assertFalse(complete)
        self.assertEqual(entries, 1)

        _allocated, complete, entries = collector._scan_sys_tmp_dir_tree_bounded(
            root, max_entries=20, remaining_entries=1)
        self.assertFalse(complete)
        self.assertEqual(entries, 1)

    def test_sys_tmp_root_census_marks_capped_tree_scan_incomplete(self):
        sys_tmp = self.base / "tmp"
        self.write(sys_tmp / "unknown-deep" / "child" / "payload.bin", 4096)

        with patch.object(collector, "SYS_TMP_ROOT_DIR_TREE_SCAN_PER_DIR_ENTRIES", 1):
            census = collector._scan_sys_tmp_root_census(sys_tmp)

        self.assertTrue(census["scan_complete"])
        self.assertEqual(census["other_dir_tree_allocated_buckets"], {"incomplete": 1})
        key = next(iter(census["other_dir_tree_crosstab"]))
        self.assertEqual(key.split("|")[1], "incomplete")
        self.assertEqual(census["other_dir_tree_crosstab"][key]["count"], 1)
        self.assertEqual(census["other_dir_feature_tree_incomplete"], {"separated_simple": 1})
        self.assertGreater(census["other_dir_feature_tree_bytes"]["separated_simple"], 0)
        self.assertEqual(census["tree_scan_entries"], 1)

    def test_sys_tmp_root_census_stays_complete_when_recursive_scan_caps(self):
        sys_tmp = self.base / "tmp"
        self.write(sys_tmp / "unknown-deep" / "child" / "payload.bin", 4096)
        self.write(sys_tmp / "other-unknown" / "payload.bin", 4096)
        self.write(sys_tmp / "loose.out", 4096)

        usage, top = collector._scan_sys_tmp_usage_and_top_level(sys_tmp, max_entries=2)
        census = top["root_census"]

        self.assertFalse(usage["scan_complete"])
        self.assertFalse(top["scan_complete"])
        self.assertTrue(census["scan_complete"])
        self.assertEqual(census["total_count"], 3)
        self.assertEqual(census["shapes"]["other_dir"], 2)
        self.assertEqual(census["shapes"]["other_file"], 1)

    def test_sys_tmp_shape_scan_uses_the_same_entry_bound_as_the_total(self):
        sys_tmp = self.base / "tmp"
        sys_tmp.mkdir()
        for index in range(4):
            self.write(sys_tmp / f"exp-{index}.json", 1024)

        usage, top = collector._scan_sys_tmp_usage_and_top_level(sys_tmp, max_entries=2)

        self.assertFalse(usage["scan_complete"])
        self.assertFalse(top["scan_complete"])
        self.assertLessEqual(usage["count"], 2)

    def test_sys_tmp_shape_classification_covers_top_level_before_deep_cap(self):
        sys_tmp = self.base / "tmp"
        self.write(sys_tmp / "devin-overflows-a/child/content.txt", 4096)
        self.write(sys_tmp / "tsuitate-exp/out.json", 4096)
        self.write(sys_tmp / "exp-loose.pkl.gz", 4096)

        usage, top = collector._scan_sys_tmp_usage_and_top_level(sys_tmp, max_entries=4)

        self.assertFalse(usage["scan_complete"])
        self.assertFalse(top["scan_complete"])
        self.assertGreaterEqual(top["fixed_shapes"]["devin_overflow"]["count"], 1)
        self.assertGreaterEqual(top["fixed_shapes"]["evaluation_artifact"]["count"], 2)
        self.assertIn("devin_overflow", top["fixed_shape_order"])
        self.assertIn("evaluation_artifact", top["fixed_shape_order"])

    # ---- new: strategy permanent archive format split ------------------

    def archive_dir(self):
        path = self.soren / "strategy_versions_archive" / "by_hash"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def test_strategy_archive_formats_split_counts_plain_and_compressed(self):
        archive = self.archive_dir()
        self.write(archive / "a1b2c3.py", 8000)
        self.write(archive / "d4e5f6.py.gz", 1000)
        # A suffix outside the fixed vocabulary must never be attributed.
        self.write(archive / "notes.txt", 4096)

        result = self.collect()
        item = result["strategy_archive_formats"]

        self.assertTrue(item["present"])
        self.assertTrue(item["scan_complete"])
        self.assertEqual(item["formats"]["plain"]["count"], 1)
        self.assertEqual(item["formats"]["compressed"]["count"], 1)
        self.assertGreater(item["formats"]["plain"]["allocated_bytes"], 0)
        self.assertGreater(item["formats"]["compressed"]["allocated_bytes"], 0)
        encoded = json.dumps(result)
        self.assertNotIn("a1b2c3", encoded)
        self.assertNotIn("d4e5f6", encoded)
        self.assertNotIn("notes.txt", encoded)

    def test_strategy_archive_formats_marks_scan_incomplete_on_entry_bound(self):
        archive = self.archive_dir()
        for index in range(4):
            self.write(archive / f"{index:064x}.py", 100)

        result = self.collect(max_entries=1)
        item = result["strategy_archive_formats"]

        self.assertFalse(item["scan_complete"])
        self.assertLessEqual(
            item["formats"]["plain"]["count"] + item["formats"]["compressed"]["count"], 1
        )

    def test_strategy_archive_formats_symlink_root_is_not_followed(self):
        outside = self.base / "outside"
        outside.mkdir()
        self.write(outside / "leak.py", 4096)
        (self.soren / "strategy_versions_archive").mkdir(parents=True)
        (self.soren / "strategy_versions_archive" / "by_hash").symlink_to(
            outside, target_is_directory=True
        )

        result = self.collect()
        item = result["strategy_archive_formats"]

        self.assertTrue(item["present"])
        self.assertFalse(item["scan_complete"])
        self.assertEqual(item["formats"]["plain"]["count"], 0)
        self.assertEqual(item["formats"]["compressed"]["count"], 0)
        self.assertNotIn(str(outside), json.dumps(result))


class StorageArchiveFormatContractTests(unittest.TestCase):
    """Format accounting contracts with exclusively virtual filesystem input."""

    ROOT = "/virtual-archive"

    @staticmethod
    def metadata(mode, inode, blocks=0):
        return SimpleNamespace(
            st_mode=mode, st_dev=1, st_ino=inode, st_blocks=blocks, st_size=0
        )

    def entry(self, name, mode, inode, blocks=0, parent=None):
        metadata = self.metadata(mode, inode, blocks)

        def entry_stat(*, follow_symlinks):
            self.assertFalse(follow_symlinks)
            return metadata

        return SimpleNamespace(
            name=name, path=f"{parent or self.ROOT}/{name}", stat=entry_stat
        )

    def collect_virtual(self, directories, *, max_entries=100):
        visited = []

        @contextmanager
        def scandir(path):
            visited.append(path)
            entries = directories[path]
            if isinstance(entries, OSError):
                raise entries
            yield iter(entries)

        virtual_os = SimpleNamespace(
            lstat=lambda path: self.metadata(0o040000, 1), scandir=scandir
        )
        with patch.object(collector, "os", virtual_os), patch.object(
            collector, "Path", lambda path: path
        ):
            result = collector._storage_suffix_usage(
                self.ROOT, collector.STRATEGY_ARCHIVE_FORMATS, max_entries=max_entries
            )
        self.assertNotIn(self.ROOT, json.dumps(result))
        return result, visited

    def test_nested_formats_are_counted(self):
        child = f"{self.ROOT}/shard"
        directories = {
            self.ROOT: [self.entry("shard", 0o040000, 2)],
            child: [
                self.entry("alpha.py", 0o100000, 3, 16, child),
                self.entry("beta.py.gz", 0o100000, 4, 8, child),
                self.entry("notes.txt", 0o100000, 5, 8, child),
            ],
        }
        result, visited = self.collect_virtual(directories)
        self.assertTrue(result["scan_complete"])
        self.assertEqual(visited, [self.ROOT, child])
        self.assertEqual(result["formats"]["plain"], {"count": 1, "allocated_bytes": 8192})
        self.assertEqual(result["formats"]["compressed"], {"count": 1, "allocated_bytes": 4096})

    def test_unknown_suffix_hardlink_never_consumes_matched_inode(self):
        entries = [
            self.entry("notes.txt", 0o100000, 3, 16),
            self.entry("alpha.py", 0o100000, 3, 16),
        ]
        for order in (entries, list(reversed(entries))):
            with self.subTest(first=order[0].name):
                result, _visited = self.collect_virtual({self.ROOT: order})
                self.assertTrue(result["scan_complete"])
                self.assertEqual(result["formats"]["plain"], {"count": 1, "allocated_bytes": 8192})
                self.assertEqual(result["formats"]["compressed"], {"count": 0, "allocated_bytes": 0})

    def test_nested_bound_marks_partial_scan_incomplete(self):
        child = f"{self.ROOT}/shard"
        result, _visited = self.collect_virtual({
            self.ROOT: [self.entry("shard", 0o040000, 2)],
            child: [self.entry("alpha.py", 0o100000, 3, 16, child)],
        }, max_entries=1)
        self.assertFalse(result["scan_complete"])
        self.assertEqual(result["formats"]["plain"], {"count": 0, "allocated_bytes": 0})

    def test_child_symlink_directory_is_not_followed(self):
        result, visited = self.collect_virtual({
            self.ROOT: [self.entry("outside", 0o120000, 2)],
        })
        self.assertTrue(result["scan_complete"])
        self.assertEqual(visited, [self.ROOT])
        self.assertEqual(result["formats"]["plain"], {"count": 0, "allocated_bytes": 0})

    def test_nested_scandir_failure_is_incomplete(self):
        child = f"{self.ROOT}/shard"
        result, _visited = self.collect_virtual({
            self.ROOT: [self.entry("shard", 0o040000, 2)],
            child: PermissionError("virtual scan denied"),
        })
        self.assertFalse(result["scan_complete"])


class StorageBreakdownV2Tests(unittest.TestCase):
    """Version 2 fixed roots (azumag/docich#2583).

    Each new root must stay bounded, symlink-safe and identity-free, and a
    root that does not exist on the scanned host must report present=false
    with a complete scan instead of pretending zero bytes were verified.
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.home = self.base / "home"
        self.soren = self.home / "soren"
        self.prod = self.home / "docich"
        self.voicevox = self.base / "voicevox"
        self.sys_tmp = self.base / "tmp"
        self.var_log = self.base / "varlog"
        self.swapfile = self.base / "swapfile"
        for path in (self.soren, self.prod, self.voicevox, self.sys_tmp, self.var_log):
            path.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, path, size):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
        return path

    def collect(self, max_entries=1000, run_soren_live=None):
        return collector._collect_storage_breakdown(
            self.soren,
            self.prod,
            home_root=self.home,
            voicevox_root=self.voicevox,
            sys_tmp=self.sys_tmp,
            var_log=self.var_log,
            swap_file=self.swapfile,
            run_soren_live=run_soren_live,
            max_entries=max_entries,
        )

    def test_version_is_2_and_absent_fixed_roots_report_present_false(self):
        # The var_log root always exists on a real host, so it is redirected
        # to a directory that itself stays empty here; only its journal child
        # is asserted absent below.
        result = self.collect()

        self.assertEqual(result["version"], 2)
        # Nothing exists under the fixture home beyond soren/docich/voicevox,
        # so every version 2 root is honestly absent instead of zero-looking.
        for category in (
            "gateway_state",
            "alt_checkout_tmp_sync",
            "alt_checkout_soren_src",
            "system_journal",
            "docich_git_objects",
            "docich_git_objects_pack",
        ):
            item = result[category]
            self.assertFalse(item["present"], category)
            self.assertTrue(item["scan_complete"], category)
            self.assertEqual(item["count"], 0, category)
            self.assertEqual(item["allocated_bytes"], 0, category)
        # The var_log and sys_tmp roots themselves exist (setUp) but stay
        # empty here: present, complete, and only the directory's own blocks.
        # The allocated size of an empty directory is filesystem-specific
        # (ext4 reports 4096, APFS reports 0), so the exact byte total is not
        # asserted; what must hold is that the tree is complete and counted.
        for category in ("system_log", "sys_tmp"):
            item = result[category]
            self.assertTrue(item["present"], category)
            self.assertTrue(item["scan_complete"], category)
            self.assertEqual(item["count"], 1, category)
            self.assertLess(item["allocated_bytes"], 8192, category)
        self.assertFalse(result["swapfile"]["present"])
        self.assertTrue(result["swapfile"]["scan_complete"])

    def test_gateway_state_system_roots_and_swapfile_are_counted(self):
        self.write(self.home / ".local/state/github-vm-ops/bundles/x.bundle", 5000)
        self.write(self.var_log / "journal/abc/system.journal", 3000)
        self.write(self.var_log / "soren-loop.log", 2000)
        self.swapfile.write_bytes(b"s" * 4096)
        self.write(self.sys_tmp / "scratch.bin", 1000)

        result = self.collect()

        gateway = result["gateway_state"]
        self.assertTrue(gateway["present"])
        self.assertTrue(gateway["scan_complete"])
        self.assertGreaterEqual(gateway["allocated_bytes"], 5000)
        journal = result["system_journal"]
        self.assertTrue(journal["present"])
        self.assertGreaterEqual(journal["allocated_bytes"], 3000)
        system_log = result["system_log"]
        self.assertTrue(system_log["present"])
        # system_log contains the journal tree (overlap by design).
        self.assertGreater(system_log["allocated_bytes"], journal["allocated_bytes"])
        self.assertTrue(result["swapfile"]["present"])
        self.assertGreaterEqual(result["swapfile"]["allocated_bytes"], 4096)
        self.assertTrue(result["sys_tmp"]["present"])
        self.assertGreaterEqual(result["sys_tmp"]["allocated_bytes"], 1000)

    def test_alternative_checkouts_are_counted_when_present(self):
        self.write(self.sys_tmp / "opencode/docich-sync/.git/objects/x", 4000)
        self.write(self.home / "soren-src/README.md", 500)

        result = self.collect()

        self.assertTrue(result["alt_checkout_tmp_sync"]["present"])
        self.assertTrue(result["alt_checkout_tmp_sync"]["scan_complete"])
        self.assertGreaterEqual(result["alt_checkout_tmp_sync"]["allocated_bytes"], 4000)
        self.assertTrue(result["alt_checkout_soren_src"]["present"])
        self.assertGreaterEqual(result["alt_checkout_soren_src"]["allocated_bytes"], 500)

    def test_docich_git_subcategories_stay_within_the_git_tree(self):
        git_dir = self.prod / ".git"
        self.write(git_dir / "objects/pack/pack-abc.pack", 6000)
        self.write(git_dir / "objects/loose-xyz", 1000)
        self.write(git_dir / "HEAD", 10)

        result = self.collect()

        objects = result["docich_git_objects"]
        pack = result["docich_git_objects_pack"]
        self.assertTrue(objects["present"])
        self.assertTrue(pack["present"])
        self.assertGreater(objects["allocated_bytes"], pack["allocated_bytes"])
        self.assertGreater(objects["count"], pack["count"])
        git_total = result["docich_git"]
        self.assertGreater(git_total["allocated_bytes"], objects["allocated_bytes"])

    def test_symlink_version_2_root_is_not_followed_and_fails_closed(self):
        outside = self.base / "outside"
        outside.mkdir()
        self.write(outside / "large.bin", 1024 * 1024)
        gateway = self.home / ".local/state/github-vm-ops"
        gateway.parent.mkdir(parents=True)
        gateway.symlink_to(outside, target_is_directory=True)

        result = self.collect()
        item = result["gateway_state"]

        self.assertTrue(item["present"])
        self.assertFalse(item["scan_complete"])
        self.assertEqual(item["symlink_entries"], 1)
        self.assertLess(item["allocated_bytes"], 1024 * 1024)
        self.assertNotIn(str(outside), json.dumps(result))

    def test_serialized_v2_breakdown_stays_bounded(self):
        # The gateway caps the whole diagnostics JSON at 65,536 bytes
        # (#2537); the storage section must stay a small fixed fraction of
        # that even with the version 2 categories added.
        self.write(self.home / ".local/state/github-vm-ops/bundles/x.bundle", 5000)
        self.write(self.var_log / "journal/abc/system.journal", 3000)
        self.swapfile.write_bytes(b"s" * 4096)

        result = self.collect()
        encoded = json.dumps(result)

        self.assertLess(len(encoded.encode()), 8192)
        self.assertNotIn(str(self.base), encoded)


    def test_gateway_subtrees_split_bundles_and_releases(self):
        self.write(self.home / ".local/state/github-vm-ops/bundles/a.bundle", 4000)
        self.write(self.home / ".local/state/github-vm-ops/releases/docich/sha/f.txt", 6000)

        result = self.collect()

        bundles = result["gateway_bundles"]
        releases = result["gateway_releases"]
        self.assertTrue(bundles["scan_complete"])
        self.assertTrue(releases["scan_complete"])
        self.assertGreaterEqual(bundles["allocated_bytes"], 4000)
        self.assertGreaterEqual(releases["allocated_bytes"], 6000)
        self.assertLessEqual(bundles["allocated_bytes"] + releases["allocated_bytes"],
                             result["gateway_state"]["allocated_bytes"])

    def test_opencode_subtrees_split_fixed_subpaths(self):
        # Session-file subtrees of the opencode default data dir
        # (azumag/docich#3140): each fixed sub-path is measured separately so
        # the retention baseline attributes growth per sub-path.
        self.write(self.home / ".local/share/opencode/snapshot/aa/objects/ff", 2000)
        self.write(self.home / ".local/share/opencode/storage/session_diff/s1.json", 3000)
        self.write(self.home / ".local/share/opencode/tool-output/t1", 4000)
        self.write(self.home / ".local/share/opencode/log/opencode.log", 5000)

        result = self.collect()

        for key, minimum in (
            ("opencode_default_snapshot", 2000),
            ("opencode_default_storage", 3000),
            ("opencode_default_tool_output", 4000),
            ("opencode_default_log", 5000),
        ):
            item = result[key]
            self.assertTrue(item["present"])
            self.assertTrue(item["scan_complete"])
            self.assertGreaterEqual(item["allocated_bytes"], minimum)

    def test_opencode_subtrees_absent_report_present_false(self):
        # A subtree that does not exist on the scanned host reports
        # present=false with a complete scan, the same contract as the other
        # absent fixed roots; it must not pretend zero bytes were verified.
        result = self.collect()

        for key in (
            "opencode_default_snapshot",
            "opencode_default_storage",
            "opencode_default_tool_output",
            "opencode_default_log",
            "opencode_default_other",
        ):
            self.assertFalse(result[key]["present"])
            self.assertTrue(result[key]["scan_complete"])

    def test_opencode_other_is_total_minus_known_parts(self):
        # The derived remainder makes a new data-dir sub-path visible before
        # an opencode upgrade silently grows it (docich#3140 DSH review).
        self.write(self.home / ".local/share/opencode/snapshot/aa/obj/ff", 2000)
        self.write(self.home / ".local/share/opencode/storage/session_diff/s1.json", 3000)
        self.write(self.home / ".local/share/opencode/tool-output/t1", 4000)
        self.write(self.home / ".local/share/opencode/log/opencode.log", 5000)
        self.write(self.home / ".local/share/opencode/repos/cache.bin", 7000)
        self.write(self.home / ".local/share/opencode/opencode.db", 1000)

        result = self.collect()
        other = result["opencode_default_other"]
        total = result["opencode_default_total"]
        self.assertTrue(other["present"])
        self.assertTrue(other["scan_complete"])
        self.assertGreaterEqual(other["allocated_bytes"], 7000)
        self.assertGreaterEqual(other["count"], 2)
        known_bytes = result["opencode_default"]["allocated_bytes"]
        for key in ("opencode_default_snapshot", "opencode_default_storage",
                    "opencode_default_tool_output", "opencode_default_log"):
            known_bytes += result[key]["allocated_bytes"]
        self.assertEqual(other["allocated_bytes"], total["allocated_bytes"] - known_bytes)

    def test_run_soren_live_profiles_counts_only_browser_profile_dirs(self):
        # docich#6092: the growth category is the per-generation Chromium
        # user-data dirs only; hanjuku_frames evidence stays out of the count.
        run_live = self.base / "run-soren-live"
        runtimes = run_live / "runtimes"
        gen = runtimes / "g1-aaaaaaaa"
        self.write(gen / "mystery-browser-profile/Cache/deep/data", 100)
        self.write(gen / "browser-profile/Cookies", 50)
        self.write(gen / "hanjuku_frames/frame-1.png", 1024 * 1024)
        self.write(gen / "run.json", 10)
        # A non-generation sibling with the same leaf name is not measured.
        self.write(runtimes / "not-a-generation/mystery-browser-profile/x", 999999)

        result = self.collect(run_soren_live=run_live)
        item = result["docich_run_soren_live_profiles"]

        self.assertTrue(item["present"])
        self.assertTrue(item["scan_complete"])
        # mystery-browser-profile + Cache + deep + data = 4;
        # browser-profile + Cookies = 2.
        self.assertEqual(item["count"], 6)
        self.assertGreater(item["allocated_bytes"], 0)
        self.assertLess(item["allocated_bytes"], 1024 * 1024)
        self.assertNotIn(str(self.base), json.dumps(item))

    def test_run_soren_live_profiles_absent_root_reports_present_false(self):
        result = self.collect(run_soren_live=self.base / "missing")
        item = result["docich_run_soren_live_profiles"]
        self.assertFalse(item["present"])
        self.assertTrue(item["scan_complete"])
        self.assertEqual(item["count"], 0)
        self.assertEqual(item["allocated_bytes"], 0)

    def test_run_soren_live_profiles_symlink_runtimes_root_fails_closed(self):
        outside = self.base / "outside"
        outside.mkdir()
        self.write(outside / "large.bin", 1024 * 1024)
        run_live = self.base / "run-soren-live"
        run_live.mkdir()
        (run_live / "runtimes").symlink_to(outside, target_is_directory=True)

        result = self.collect(run_soren_live=run_live)
        item = result["docich_run_soren_live_profiles"]

        self.assertTrue(item["present"])
        self.assertFalse(item["scan_complete"])
        self.assertEqual(item["symlink_entries"], 1)
        self.assertLess(item["allocated_bytes"], 1024 * 1024)
        self.assertNotIn(str(outside), json.dumps(item))

    def test_run_soren_live_profiles_descendant_symlink_is_not_followed(self):
        outside = self.base / "outside.bin"
        self.write(outside, 1024 * 1024)
        run_live = self.base / "run-soren-live"
        profile = run_live / "runtimes" / "g1-aaaaaaaa" / "mystery-browser-profile"
        profile.mkdir(parents=True)
        self.write(profile / "data", 100)
        (profile / "SingletonLock").symlink_to(outside)

        result = self.collect(run_soren_live=run_live)
        item = result["docich_run_soren_live_profiles"]

        self.assertTrue(item["present"])
        self.assertTrue(item["scan_complete"])
        self.assertEqual(item["symlink_entries"], 1)
        self.assertLess(item["allocated_bytes"], 1024 * 1024)
        self.assertNotIn(str(outside), json.dumps(item))

    def test_run_soren_live_profiles_entry_bound_marks_incomplete(self):
        run_live = self.base / "run-soren-live"
        profile = run_live / "runtimes" / "g1-aaaaaaaa" / "mystery-browser-profile"
        for index in range(5):
            self.write(profile / f"f{index}", 100)

        result = self.collect(run_soren_live=run_live, max_entries=2)
        item = result["docich_run_soren_live_profiles"]

        self.assertFalse(item["scan_complete"])
        self.assertLessEqual(item["count"], 2)


class OpenCodeSessionFileStatusTests(unittest.TestCase):
    """Fixed-field projection of the file-stage status (docich#3140)."""

    NOW = 1_800_000_000

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.soren = Path(self.tmp.name)
        (self.soren / "tmp" / "state").mkdir(parents=True)
        self.path = self.soren / "tmp" / "state" / "opencode_session_file_retention.json"

    def project(self, payload):
        self.path.write_text(json.dumps(payload))
        return collector._collect_opencode_session_file(self.soren, self.NOW)

    def test_projects_only_the_whitelisted_fields(self):
        item = self.project({
            "schema": 1,
            "status": "completed",
            "mode": "dry-run",
            "reason": "ok",
            "completed_at": self.NOW - 60,
            "cutoff_seconds": 86400,
            "entries_planned": 5,
            "entries_confirmed": 5,
            "entries_selected": 2,
            "bytes_planned": 123,
            "bytes_removed": 0,
            "truncated": True,
            "state_written": True,
            "auto_apply": False,
            # Never projected: the helper plan contains paths and content.
            "plan": [{"path": "snapshot/secret"}],
            "path": "/home/ubuntu/.local/share/opencode",
            "note": "secret",
        })
        self.assertTrue(item["present"])
        self.assertTrue(item["readable"])
        self.assertEqual(item["status"], "completed")
        self.assertEqual(item["mode"], "dry-run")
        self.assertEqual(item["reason"], "ok")
        self.assertEqual(item["age_sec"], 60)
        self.assertFalse(item["stale"])
        self.assertEqual(item["entries_planned"], 5)
        self.assertTrue(item["truncated"])
        self.assertTrue(item["state_written"])
        for dropped in ("plan", "path", "note"):
            self.assertNotIn(dropped, item)
        self.assertNotIn("snapshot/", json.dumps(item))

    def test_unknown_enums_and_invalid_numbers_degrade(self):
        item = self.project({
            "schema": 1,
            "status": "SECRET",
            "mode": "x",
            "reason": "../../etc/passwd",
            "entries_planned": -1,
            "bytes_removed": True,
            "auto_apply": "yes",
        })
        self.assertTrue(item["readable"])
        self.assertEqual(item["status"], "unknown")
        self.assertEqual(item["mode"], "unknown")
        self.assertEqual(item["reason"], "unknown")
        self.assertNotIn("entries_planned", item)
        self.assertNotIn("bytes_removed", item)
        self.assertNotIn("auto_apply", item)

    def test_missing_or_foreign_schema_is_not_readable(self):
        absent = collector._collect_opencode_session_file(self.soren, self.NOW)
        self.assertFalse(absent["present"])
        self.assertFalse(absent["readable"])

        item = self.project({"schema": 2, "status": "completed"})
        self.assertTrue(item["present"])
        self.assertFalse(item["readable"])
        self.assertNotIn("status", item)

    def test_old_status_is_flagged_stale(self):
        item = self.project({
            "schema": 1,
            "status": "completed",
            "completed_at": self.NOW - 4 * 3600,
        })
        self.assertTrue(item["stale"])


class StorageReclaimStagedEvidenceTests(unittest.TestCase):
    """Fixed-field projection of the latest staged storage maintenance run."""

    NOW = 1_800_000_000

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "storage-reclaim.json"

    def project(self, payload):
        self.path.write_text(json.dumps(payload), encoding="utf-8")
        return collector._collect_storage_reclaim_staged(self.NOW, path=self.path)

    def valid_payload(self):
        return {
            "schema": 1,
            "operation": "storage_reclaim_staged",
            "apply": False,
            "completed_at": self.NOW - 30,
            "run": "123456789-1",
            "stages": {
                "journal_vacuum": {"result": "ok", "reason": "none"},
                "apt_clean": {"result": "failed", "reason": "sudo_denied"},
            },
            "secret": "not projected",
        }

    def test_projects_only_fixed_stage_enums(self):
        item = self.project(self.valid_payload())
        self.assertEqual(item["status"], "ok")
        self.assertTrue(item["present"])
        self.assertTrue(item["readable"])
        self.assertFalse(item["apply"])
        self.assertEqual(item["age_sec"], 30)
        self.assertEqual(item["run"], "123456789-1")
        self.assertFalse(item["stale"])
        self.assertEqual(item["stages"], {
            "journal_vacuum": {"result": "ok", "reason": "none"},
            "apt_clean": {"result": "failed", "reason": "sudo_denied"},
        })
        self.assertNotIn("secret", item)
        self.assertNotIn("not projected", json.dumps(item))

    def test_unknown_or_injection_values_fail_closed(self):
        for mutate in (
            lambda data: data["stages"].__setitem__("../../etc/passwd", {"result": "ok", "reason": "none"}),
            lambda data: data["stages"]["journal_vacuum"].__setitem__("reason", "/etc/passwd"),
            lambda data: data["stages"]["journal_vacuum"].__setitem__("result", "true"),
            lambda data: data.__setitem__("operation", "other"),
            lambda data: data.__setitem__("run", "not-a-run"),
        ):
            payload = self.valid_payload()
            mutate(payload)
            item = self.project(payload)
            self.assertEqual(item["status"], "invalid")
            self.assertFalse(item["readable"])
            self.assertNotIn("stages", item)

    def test_missing_symlink_and_stale_states_are_bounded(self):
        missing = collector._collect_storage_reclaim_staged(self.NOW, path=self.path)
        self.assertEqual(missing["status"], "missing")
        self.assertFalse(missing["present"])

        target = Path(self.tmp.name) / "target.json"
        target.write_text(json.dumps(self.valid_payload()), encoding="utf-8")
        self.path.symlink_to(target)
        linked = collector._collect_storage_reclaim_staged(self.NOW, path=self.path)
        self.assertEqual(linked["status"], "unreadable")
        self.assertFalse(linked["readable"])

        self.path.unlink()
        payload = self.valid_payload()
        payload["completed_at"] = self.NOW - 25 * 3600
        item = self.project(payload)
        self.assertEqual(item["status"], "ok")
        self.assertTrue(item["stale"])


class StorageSummaryTests(unittest.TestCase):

    def test_renders_fixed_opencode_caller_attribution_only(self):
        buckets = {
            bucket: {
                "sessions": 0,
                "messages": 0,
                "message_data_chars": 0,
                "message_max_chars": 0,
                "parts": 0,
                "part_data_chars": 0,
                "part_max_chars": 0,
                "events": 0,
                "event_data_chars": 0,
                "event_max_chars": 0,
            }
            for bucket in summary.OPENCODE_CALLER_BUCKETS
        }
        buckets["radio_prepass"].update(
            sessions=2,
            messages=3,
            message_data_chars=100,
            message_max_chars=60,
            events=5,
            event_data_chars=900,
            event_max_chars=500,
        )
        buckets["SECRET_DYNAMIC_BUCKET"] = {"sessions": 999}
        leaf = {"present": True, "scan_complete": True, "count": 0, "allocated_bytes": 0}
        family = {
            "scan_complete": True,
            "present_count": 1,
            "allocated_bytes": 0,
            "db": leaf,
            "wal": leaf,
            "shm": leaf,
        }
        data = {
            "storage_breakdown": {
                "version": 1,
                "opencode_default": family,
                "opencode_worker": family,
            },
            "opencode_session_attribution": {
                "version": 1,
                "scan_complete": True,
                "schema_supported": True,
                "window_sec": 86400,
                "buckets": buckets,
                "coverage": {
                    "scan_complete": True,
                    "all_sessions": 5,
                    "attributed_sessions": 2,
                    "unattributed_sessions": 3,
                    "unattributed_latest_age_sec": 45,
                    "unattributed_15m_sessions": 1,
                    "unattributed_1h_sessions": 2,
                    "unattributed_2h_sessions": 3,
                    "unattributed_6h_sessions": 3,
                },
            },
        }
        available, _incomplete, context = summary.render(data)
        self.assertEqual(available, 1)
        self.assertIn("opencode_attr_complete=1", context)
        self.assertIn("opencode_attr_radio_prepass_sessions=2", context)
        self.assertIn("opencode_attr_radio_prepass_event_data_chars=900", context)
        self.assertIn("opencode_attr_coverage_complete=1", context)
        self.assertIn("opencode_attr_all_sessions=5", context)
        self.assertIn("opencode_attr_attributed_sessions=2", context)
        self.assertIn("opencode_attr_unattributed_sessions=3", context)
        self.assertIn("opencode_attr_unattributed_latest_age_sec=45", context)
        self.assertIn("opencode_attr_unattributed_15m_sessions=1", context)
        self.assertIn("opencode_attr_unattributed_2h_sessions=3", context)
        self.assertNotIn("SECRET_DYNAMIC_BUCKET", context)

    def test_corner_attribution_renders_and_old_payload_falls_back_to_zero(self):
        def build_data(buckets):
            leaf = {"present": True, "scan_complete": True, "count": 0, "allocated_bytes": 0}
            family = {
                "scan_complete": True,
                "present_count": 1,
                "allocated_bytes": 0,
                "db": leaf,
                "wal": leaf,
                "shm": leaf,
            }
            return {
                "storage_breakdown": {
                    "version": 1,
                    "opencode_default": family,
                    "opencode_worker": family,
                },
                "opencode_session_attribution": {
                    "version": 1,
                    "scan_complete": True,
                    "schema_supported": True,
                    "window_sec": 86400,
                    "buckets": buckets,
                    "coverage": {
                        "scan_complete": True,
                        "all_sessions": 2,
                        "attributed_sessions": 2,
                        "unattributed_sessions": 0,
                    },
                },
            }

        def empty_bucket():
            return {metric: 0 for metric in summary.OPENCODE_ATTRIBUTION_METRICS}

        # New payload: the corner bucket is rendered like every other fixed
        # bucket, for every attribution metric.
        new_buckets = {
            bucket: empty_bucket() for bucket in summary.OPENCODE_CALLER_BUCKETS
        }
        new_buckets["corner"].update(
            sessions=2,
            messages=3,
            message_data_chars=42,
        )
        available, _incomplete, context = summary.render(build_data(new_buckets))
        self.assertEqual(available, 1)
        self.assertIn("opencode_attr_corner_sessions=2", context)
        self.assertIn("opencode_attr_corner_messages=3", context)
        self.assertIn("opencode_attr_corner_message_data_chars=42", context)
        for metric in summary.OPENCODE_ATTRIBUTION_METRICS:
            self.assertIn(f"opencode_attr_corner_{metric}=", context)

        # Old payload (collector before the corner bucket existed): there is
        # no "corner" key at all, and every corner metric falls back to 0
        # instead of disappearing or erroring.
        old_buckets = {
            bucket: empty_bucket()
            for bucket in summary.OPENCODE_CALLER_BUCKETS
            if bucket != "corner"
        }
        self.assertNotIn("corner", old_buckets)
        available, _incomplete, context = summary.render(build_data(old_buckets))
        self.assertEqual(available, 1)
        self.assertIn("opencode_attr_corner_sessions=0", context)
        for metric in summary.OPENCODE_ATTRIBUTION_METRICS:
            self.assertIn(f"opencode_attr_corner_{metric}=0", context)

    def test_sys_tmp_test_artifact_classification_uses_reclaim_scanner(self):
        self.assertEqual(collector.SYS_TMP_TEST_ARTIFACT_RE.pattern,
                         artifact_scanner.DIRECT_RE.pattern)

        helper = (ROOT / "ops" / "vm_actions" / "storage_reclaim_staged.sh").read_text()
        self.assertIn("classify_candidate", helper)
        pattern = artifact_scanner.DIRECT_RE.pattern
        start = pattern.index("(broadcast-yield-test")
        suffix = "-[a-z0-9_]{8}"
        end = pattern.index(suffix, start) + len(suffix)
        self.assertNotIn(pattern[start:end], helper)

    def test_sys_tmp_shape_vocabulary_matches_between_collector_and_summarizer(self):
        self.assertEqual(frozenset(collector.SYS_TMP_FIXED_SHAPES),
                         summary.SYS_TMP_FIXED_SHAPES)
        self.assertEqual(frozenset(collector.SYS_TMP_ROOT_OTHER_DIR_FEATURES),
                         summary.SYS_TMP_ROOT_OTHER_DIR_FEATURES)
        self.assertEqual(frozenset(collector.SYS_TMP_ROOT_OTHER_FILE_FEATURES),
                         summary.SYS_TMP_ROOT_OTHER_FILE_FEATURES)
        self.assertEqual(frozenset(collector.SYS_TMP_ROOT_AGE_BUCKETS),
                         frozenset(summary.SYS_TMP_ROOT_AGE_BUCKETS))
        self.assertEqual(frozenset(collector.SYS_TMP_ROOT_TREE_AGE_BUCKETS),
                         frozenset(summary.SYS_TMP_ROOT_TREE_AGE_BUCKETS))
        self.assertEqual(frozenset(collector.SYS_TMP_ROOT_FILE_ALLOCATED_BUCKETS),
                         frozenset(summary.SYS_TMP_ROOT_FILE_ALLOCATED_BUCKETS))
        self.assertEqual(frozenset(collector.SYS_TMP_ROOT_DIR_ENTRY_BUCKETS),
                         frozenset(summary.SYS_TMP_ROOT_DIR_ENTRY_BUCKETS))
        self.assertEqual(frozenset(collector.SYS_TMP_ROOT_DIR_TREE_ALLOCATED_BUCKETS),
                         frozenset(summary.SYS_TMP_ROOT_DIR_TREE_ALLOCATED_BUCKETS))

    def test_sys_tmp_compacted_shape_breakdown_is_bounded(self):
        leaf = {"present": True, "scan_complete": True, "count": 1, "allocated_bytes": 10}
        breakdown = {"version": 2, "sys_tmp": leaf}
        breakdown["sys_tmp_top_level"] = {
            "scan_complete": False,
            "fixed_shape_order": [
                "devin_overflow", "evaluation_artifact", "git_worktree",
                "other_dir", "cache_file",
            ],
            "fixed_shapes": {
                "devin_overflow": {"count": 20, "allocated_bytes": 9000},
                "evaluation_artifact": {"count": 10, "allocated_bytes": 8000},
                "git_worktree": {"count": 5, "allocated_bytes": 7000},
                "other_dir": {"count": 4, "allocated_bytes": 6000},
                "cache_file": {"count": 3, "allocated_bytes": 5000},
                "visual_eval_evidence": {"count": 2, "allocated_bytes": 4000},
                "not-a-fixed-shape": {"count": 99, "allocated_bytes": 9999},
                "other_shapes": {
                    "count": 8,
                    "allocated_bytes": 12000,
                    "omitted_shapes": 6,
                    "shape_breakdown": [
                        {"shape": "visual_eval_evidence", "count": 2, "allocated_bytes": 4000},
                        {"shape": "not-a-fixed-shape", "count": 1, "allocated_bytes": 500},
                        {"shape": "runtime_evidence_file", "count": 3, "allocated_bytes": 3500},
                        {"shape": "cache_dir", "count": 1, "allocated_bytes": 2500},
                        {"shape": "test_artifact", "count": 1, "allocated_bytes": 1500},
                    ],
                    "breakdown_omitted_shapes": 2,
                },
            },
        }

        available, incomplete, context = summary.render({"storage_breakdown": breakdown})

        self.assertEqual(available, 1)
        self.assertIn("sys_tmp_shapes_complete=0", context)
        self.assertIn("sys_tmp_shape1=devin_overflow", context)
        self.assertIn("sys_tmp_shape1_bytes=9000", context)
        self.assertIn("sys_tmp_shape2=evaluation_artifact", context)
        self.assertIn("sys_tmp_shape3=git_worktree", context)
        self.assertIn("sys_tmp_shape4=other_dir", context)
        self.assertIn("sys_tmp_shape5=cache_file", context)
        self.assertIn("sys_tmp_shape_ranked=5", context)
        self.assertNotIn("sys_tmp_shape6=", context)
        self.assertIn("sys_tmp_other_shape1=visual_eval_evidence", context)
        self.assertIn("sys_tmp_other_shape1_bytes=4000", context)
        self.assertIn("sys_tmp_other_shape1_count=2", context)
        self.assertIn("sys_tmp_other_shape2=runtime_evidence_file", context)
        self.assertIn("sys_tmp_other_shape2_bytes=3500", context)
        self.assertIn("sys_tmp_other_shape3=cache_dir", context)
        self.assertIn("sys_tmp_other_shape_ranked=3", context)
        self.assertIn("sys_tmp_other_shape_omitted=3", context)
        self.assertNotIn("sys_tmp_other_shape4=", context)
        self.assertNotIn("sys_tmp_other_shape1=not-a-fixed-shape", context)
        self.assertNotIn("sys_tmp_other_shape2=not-a-fixed-shape", context)
        self.assertNotIn("sys_tmp_other_shape3=not-a-fixed-shape", context)

    def test_sys_tmp_other_shapes_are_derived_from_uncompacted_order(self):
        leaf = {"present": True, "scan_complete": True, "count": 1, "allocated_bytes": 10}
        breakdown = {"version": 2, "sys_tmp": leaf}
        breakdown["sys_tmp_top_level"] = {
            "scan_complete": True,
            "fixed_shape_order": [
                "devin_overflow", "evaluation_artifact", "git_worktree",
                "other_dir", "cache_file", "visual_eval_evidence",
                "runtime_evidence_file", "cache_dir", "test_artifact",
            ],
            "fixed_shapes": {
                "devin_overflow": {"count": 20, "allocated_bytes": 9000},
                "evaluation_artifact": {"count": 10, "allocated_bytes": 8000},
                "git_worktree": {"count": 5, "allocated_bytes": 7000},
                "other_dir": {"count": 4, "allocated_bytes": 6000},
                "cache_file": {"count": 3, "allocated_bytes": 5000},
                "visual_eval_evidence": {"count": 2, "allocated_bytes": 4000},
                "runtime_evidence_file": {"count": 3, "allocated_bytes": 3500},
                "cache_dir": {"count": 1, "allocated_bytes": 2500},
                "test_artifact": {"count": 1, "allocated_bytes": 1500},
            },
        }

        _available, _incomplete, context = summary.render({"storage_breakdown": breakdown})

        self.assertIn("sys_tmp_other_shape1=visual_eval_evidence", context)
        self.assertIn("sys_tmp_other_shape2=runtime_evidence_file", context)
        self.assertIn("sys_tmp_other_shape3=cache_dir", context)
        self.assertIn("sys_tmp_other_shape_ranked=3", context)
        self.assertIn("sys_tmp_other_shape_omitted=1", context)
        self.assertNotIn("sys_tmp_other_shape4=", context)

    def test_sys_tmp_root_census_renders_fixed_bounded_features(self):
        breakdown = self._complete_v2_breakdown()
        breakdown["sys_tmp_top_level"] = {
            "scan_complete": True,
            "root_census": {
                "scan_complete": True,
                "total_count": 20,
                "shapes": {"other_dir": 7, "other_file": 9, "runtime_scratch_dir": 2},
                "other_dir_features": {
                    "kebab_alnum_tail": 4,
                    "hidden": 2,
                    "alnum_9_16": 1,
                    "not-a-fixed-feature": 99,
                },
                "other_dir_feature_tree_bytes": {
                    "hidden": 900000,
                    "kebab_alnum_tail": 700000,
                    "alnum_9_16": 100000,
                    "not-a-fixed-feature": 999999999,
                },
                "other_dir_feature_tree_incomplete": {
                    "hidden": 1,
                    "not-a-fixed-feature": 99,
                },
                "other_file_features": {
                    "log_like": 5,
                    "json_like": 3,
                    "no_extension": 1,
                    "negative-invalid": -1,
                },
                "other_dir_mtime_age_buckets": {"gte_30d": 5, "lt_1h": 2, "not-a-fixed-bucket": 99},
                "other_file_age_buckets": {"7d_30d": 4, "future": 1},
                "other_file_allocated_buckets": {"4k_1m": 6, "zero": 2, "gte_16m": 1},
                "other_dir_entry_buckets": {"2_10": 4, "empty": 2, "unknown": 1},
                "other_dir_tree_allocated_buckets": {
                    "lt_64k": 3,
                    "1m_16m": 2,
                    "gte_256m": 1,
                    "incomplete": 1,
                },
                "other_dir_tree_crosstab": {
                    "kebab_alnum_tail|16m_256m|7d_30d": {"count": 2, "allocated_bytes": 500000},
                    "hidden|gte_256m|gte_30d": {"count": 1, "allocated_bytes": 900000},
                    "hidden|1m_16m|lt_1h": {"count": 2, "allocated_bytes": 100000},
                    "not-a-fixed-feature|gte_256m|gte_30d": {"count": 99, "allocated_bytes": 999999999},
                    "kebab_alnum_tail|not-a-size|lt_1h": {"count": 99, "allocated_bytes": 999999999},
                },
                "other_dir_tree_crosstab_distinct": 5,
                "other_dir_tree_content_crosstab": {
                    "kebab_alnum_tail|json_like": {
                        "files": 10, "allocated_bytes": 800000,
                        "trees": 2, "incomplete_trees": 1,
                        "size_buckets": {
                            "4k_1m": {"files": 7, "allocated_bytes": 100000},
                            "1m_16m": {"files": 2, "allocated_bytes": 200000},
                            "gte_16m": {"files": 1, "allocated_bytes": 500000},
                            "not-a-size": {"files": 99, "allocated_bytes": 999999999},
                        },
                        "json_extensions": {
                            "json": {"files": 9, "allocated_bytes": 750000},
                            "ndjson": {"files": 1, "allocated_bytes": 50000},
                            "not-an-extension": {"files": 99, "allocated_bytes": 999999999},
                        },
                    },
                    "hidden|archive": {
                        "files": 3, "allocated_bytes": 400000,
                        "trees": 1, "incomplete_trees": 0,
                    },
                    "kebab_alnum_tail|not-a-content-category": {
                        "files": 99, "allocated_bytes": 999999999,
                        "trees": 99, "incomplete_trees": 99,
                    },
                    "not-a-fixed-feature|media": {
                        "files": 99, "allocated_bytes": 999999999,
                        "trees": 99, "incomplete_trees": 99,
                    },
                },
                "other_dir_tree_content_crosstab_distinct": 4,
                "other_dir_tail_features": {
                    "node_mkdtemp_6": {
                        "trees": 4, "allocated_bytes": 700000,
                        "same_user_trees": 3, "same_user_allocated_bytes": 600000,
                        "incomplete_trees": 1, "json_files": 8,
                        "json_allocated_bytes": 600000,
                        "exact_json_root_files": 6,
                        "exact_json_root_allocated_bytes": 500000,
                        "exact_json_depth1_files": 2,
                        "exact_json_depth1_allocated_bytes": 100000,
                        "exact_json_deeper_files": 0,
                        "exact_json_deeper_allocated_bytes": 0,
                        "root_prefix_feature": "token_eval",
                        "root_prefix_allocated_bytes": 600000,
                        "age_buckets": {
                            "lt_1h": {"trees": 3, "allocated_bytes": 500000},
                            "1d_2d": {"trees": 1, "allocated_bytes": 200000},
                            "not-an-age": {"trees": 99, "allocated_bytes": 999999999},
                        },
                    },
                    "python_tempfile_8": {
                        "trees": 2, "allocated_bytes": 500000,
                        "same_user_trees": 2, "same_user_allocated_bytes": 500000,
                        "incomplete_trees": 0, "json_files": 3,
                        "json_allocated_bytes": 450000,
                        "exact_json_root_files": 1,
                        "exact_json_root_allocated_bytes": 150000,
                        "exact_json_depth1_files": 1,
                        "exact_json_depth1_allocated_bytes": 150000,
                        "exact_json_deeper_files": 1,
                        "exact_json_deeper_allocated_bytes": 150000,
                        "root_prefix_feature": "token_docich",
                        "root_prefix_allocated_bytes": 400000,
                    },
                    "not-a-tail-feature": {
                        "trees": 99, "allocated_bytes": 999999999,
                        "json_files": 99, "json_allocated_bytes": 999999999,
                    },
                },
                "other_dir_tail_references": {
                    "python_tempfile_8": {
                        "trees": 2, "allocated_bytes": 500000,
                        "referenced_trees": 1, "referenced_allocated_bytes": 300000,
                        "scan_complete": False,
                        "process_scope": "same_user",
                        "scan_processes": 10,
                        "scan_same_user_processes": 4,
                        "scan_foreign_processes": 6,
                        "scan_stat_errors": 1,
                        "scan_cmdline_errors": 2,
                        "scan_cwd_errors": 3,
                        "scan_fd_errors": 4,
                        "scan_fds": 123,
                        "scan_fd_cap_exceeded": 1,
                    },
                    "node_mkdtemp_6": {
                        "trees": 99, "allocated_bytes": 999999999,
                        "referenced_trees": 99, "referenced_allocated_bytes": 999999999,
                        "scan_complete": True,
                        "process_scope": "same_user",
                    },
                },
                "other_dir_root_json_name_crosstab": {
                    "python_tempfile_8|snake_words": {
                        "files": 5, "allocated_bytes": 420000,
                        "trees": 2, "incomplete_trees": 0,
                    },
                    "python_tempfile_8|random_tail": {
                        "files": 3, "allocated_bytes": 380000,
                        "trees": 1, "incomplete_trees": 0,
                    },
                    "python_tempfile_8|not-a-shape": {
                        "files": 99, "allocated_bytes": 999999999,
                        "trees": 99, "incomplete_trees": 99,
                    },
                },
                "other_dir_root_json_name_crosstab_distinct": 3,
                "other_dir_root_prefix_crosstab": {
                    "python_tempfile_8|token_docich": {
                        "trees": 3, "allocated_bytes": 450000,
                        "incomplete_trees": 1,
                    },
                    "python_tempfile_8|kebab_words": {
                        "trees": 2, "allocated_bytes": 380000,
                        "incomplete_trees": 0,
                    },
                    "node_mkdtemp_6|kebab_words": {
                        "trees": 2, "allocated_bytes": 300000,
                        "incomplete_trees": 0,
                    },
                    "python_tempfile_8|not-a-prefix": {
                        "trees": 99, "allocated_bytes": 999999999,
                        "incomplete_trees": 99,
                    },
                },
                "other_dir_root_prefix_crosstab_distinct": 4,
                "other_dir_opencode_session_diff": {
                    "home_xdg": {
                        "trees": 5, "allocated_bytes": 700000,
                        "incomplete_trees": 1, "json_files": 9,
                        "json_allocated_bytes": 650000,
                    },
                    "xdg_root": {
                        "trees": 2, "allocated_bytes": 300000,
                        "incomplete_trees": 0, "json_files": 4,
                        "json_allocated_bytes": 280000,
                    },
                    "nested_home_xdg": {
                        "trees": 3, "allocated_bytes": 500000,
                        "incomplete_trees": 0, "json_files": 6,
                        "json_allocated_bytes": 490000,
                    },
                    "not-a-layout": {
                        "trees": 99, "allocated_bytes": 999999999,
                        "json_files": 99, "json_allocated_bytes": 999999999,
                    },
                },
                "other_dir_tree_signatures": {
                    "docich_export": {
                        "trees": 4, "allocated_bytes": 900000,
                        "incomplete_trees": 1, "json_files": 12,
                        "json_allocated_bytes": 850000,
                    },
                    "browser_profile": {
                        "trees": 2, "allocated_bytes": 200000,
                        "incomplete_trees": 0, "json_files": 3,
                        "json_allocated_bytes": 100000,
                    },
                    "not-a-signature": {
                        "trees": 99, "allocated_bytes": 999999999,
                        "json_files": 99, "json_allocated_bytes": 999999999,
                    },
                },
                "tree_scan_entries": 1234,
            },
        }

        available, incomplete, context = summary.render({"storage_breakdown": breakdown})

        self.assertEqual(available, 1)
        self.assertEqual(incomplete, 0)
        self.assertIn("sys_tmp_root_complete=1", context)
        self.assertIn("sys_tmp_root_count=20", context)
        self.assertIn("sys_tmp_root_other_dir_count=7", context)
        self.assertIn("sys_tmp_root_other_file_count=9", context)
        self.assertIn("sys_tmp_root_other_dir_feature1=kebab_alnum_tail", context)
        self.assertIn("sys_tmp_root_other_dir_feature1_count=4", context)
        self.assertIn("sys_tmp_root_other_dir_feature2=hidden", context)
        self.assertIn("sys_tmp_root_other_dir_feature_ranked=3", context)
        self.assertIn("sys_tmp_root_other_dir_feature_omitted=0", context)
        self.assertIn("sys_tmp_root_other_dir_feature_bytes1=hidden", context)
        self.assertIn("sys_tmp_root_other_dir_feature_bytes1_bytes=900000", context)
        self.assertIn("sys_tmp_root_other_dir_feature_bytes1_count=2", context)
        self.assertIn("sys_tmp_root_other_dir_feature_bytes1_incomplete=1", context)
        self.assertIn("sys_tmp_root_other_dir_feature_bytes2=kebab_alnum_tail", context)
        self.assertIn("sys_tmp_root_other_dir_feature_bytes2_bytes=700000", context)
        self.assertIn("sys_tmp_root_other_dir_feature_bytes2_count=4", context)
        self.assertIn("sys_tmp_root_other_dir_feature_bytes2_incomplete=0", context)
        self.assertIn("sys_tmp_root_other_dir_feature_bytes_ranked=3", context)
        self.assertIn("sys_tmp_root_other_dir_feature_bytes_omitted=0", context)
        self.assertIn("sys_tmp_root_other_file_feature1=log_like", context)
        self.assertIn("sys_tmp_root_other_file_feature1_count=5", context)
        self.assertIn("sys_tmp_root_other_file_feature_ranked=3", context)
        self.assertIn("sys_tmp_root_other_dir_mtime_age_gte_30d=5", context)
        self.assertIn("sys_tmp_root_other_dir_mtime_age_lt_1h=2", context)
        self.assertIn("sys_tmp_root_other_file_age_7d_30d=4", context)
        self.assertIn("sys_tmp_root_other_file_age_future=1", context)
        self.assertIn("sys_tmp_root_other_file_alloc_4k_1m=6", context)
        self.assertIn("sys_tmp_root_other_file_alloc_zero=2", context)
        self.assertIn("sys_tmp_root_other_file_alloc_gte_16m=1", context)
        self.assertIn("sys_tmp_root_other_dir_entries_2_10=4", context)
        self.assertIn("sys_tmp_root_other_dir_entries_empty=2", context)
        self.assertIn("sys_tmp_root_other_dir_entries_unknown=1", context)
        self.assertIn("sys_tmp_root_other_dir_tree_alloc_lt_64k=3", context)
        self.assertIn("sys_tmp_root_other_dir_tree_alloc_1m_16m=2", context)
        self.assertIn("sys_tmp_root_other_dir_tree_alloc_gte_256m=1", context)
        self.assertIn("sys_tmp_root_other_dir_tree_alloc_incomplete=1", context)
        self.assertIn("sys_tmp_root_other_dir_tree_tuple_distinct=5", context)
        self.assertIn("sys_tmp_root_other_dir_tree_tuple1=hidden|gte_256m|gte_30d", context)
        self.assertIn("sys_tmp_root_other_dir_tree_tuple1_count=1", context)
        self.assertIn("sys_tmp_root_other_dir_tree_tuple1_bytes=900000", context)
        self.assertIn("sys_tmp_root_other_dir_tree_tuple2=kebab_alnum_tail|16m_256m|7d_30d", context)
        self.assertIn("sys_tmp_root_other_dir_tree_tuple2_count=2", context)
        self.assertIn("sys_tmp_root_other_dir_tree_tuple2_bytes=500000", context)
        self.assertIn("sys_tmp_root_other_dir_tree_tuple3=hidden|1m_16m|lt_1h", context)
        self.assertIn("sys_tmp_root_other_dir_tree_tuple_ranked=3", context)
        self.assertIn("sys_tmp_root_other_dir_tree_tuple_omitted=2", context)
        self.assertIn("sys_tmp_root_other_dir_tree_content_tuple_distinct=4", context)
        self.assertIn("sys_tmp_root_other_dir_tree_content_tuple1=kebab_alnum_tail|json_like", context)
        self.assertIn("sys_tmp_root_other_dir_tree_content_tuple1_files=10", context)
        self.assertIn("sys_tmp_root_other_dir_tree_content_tuple1_bytes=800000", context)
        self.assertIn("sys_tmp_root_other_dir_tree_content_tuple1_trees=2", context)
        self.assertIn("sys_tmp_root_other_dir_tree_content_tuple1_incomplete_trees=1", context)
        self.assertIn("sys_tmp_root_other_dir_tree_content_tuple1_size_zero_files=0", context)
        self.assertIn("sys_tmp_root_other_dir_tree_content_tuple1_size_4k_1m_files=7", context)
        self.assertIn("sys_tmp_root_other_dir_tree_content_tuple1_size_4k_1m_bytes=100000", context)
        self.assertIn("sys_tmp_root_other_dir_tree_content_tuple1_size_1m_16m_files=2", context)
        self.assertIn("sys_tmp_root_other_dir_tree_content_tuple1_size_gte_16m_bytes=500000", context)
        self.assertIn("sys_tmp_root_other_dir_tree_content_tuple1_ext_json_files=9", context)
        self.assertIn("sys_tmp_root_other_dir_tree_content_tuple1_ext_json_bytes=750000", context)
        self.assertIn("sys_tmp_root_other_dir_tree_content_tuple1_ext_jsonl_files=0", context)
        self.assertIn("sys_tmp_root_other_dir_tree_content_tuple1_ext_ndjson_files=1", context)
        self.assertIn("sys_tmp_root_other_dir_tree_content_tuple2=hidden|archive", context)
        self.assertIn("sys_tmp_root_other_dir_tree_content_tuple_ranked=2", context)
        self.assertIn("sys_tmp_root_other_dir_tree_content_tuple_omitted=2", context)
        self.assertIn("sys_tmp_root_other_dir_tree_scan_entries=1234", context)
        self.assertIn("sys_tmp_tail_feature1=node_mkdtemp_6", context)
        self.assertIn("sys_tmp_tail_feature1_trees=4", context)
        self.assertIn("sys_tmp_tail_feature1_bytes=700000", context)
        self.assertIn("sys_tmp_tail_feature1_json_files=8", context)
        self.assertIn("sys_tmp_tail_feature1_json_bytes=600000", context)
        self.assertIn("sys_tmp_tail_feature1_incomplete=1", context)
        self.assertIn("sys_tmp_tail_feature1_same_user_trees=3", context)
        self.assertIn("sys_tmp_tail_feature1_same_user_bytes=600000", context)
        self.assertIn("sys_tmp_tail_feature1_root_prefix=token_eval", context)
        self.assertIn("sys_tmp_tail_feature1_root_prefix_bytes=600000", context)
        self.assertIn("sys_tmp_tail_feature1_exact_json_root_files=6", context)
        self.assertIn("sys_tmp_tail_feature1_exact_json_root_bytes=500000", context)
        self.assertIn("sys_tmp_tail_feature1_exact_json_depth1_files=2", context)
        self.assertIn("sys_tmp_tail_feature1_exact_json_depth1_bytes=100000", context)
        self.assertIn("sys_tmp_tail_feature1_exact_json_deeper_files=0", context)
        self.assertIn("sys_tmp_tail_feature1_exact_json_deeper_bytes=0", context)
        self.assertIn("sys_tmp_tail_feature1_age_lt_1h_trees=3", context)
        self.assertIn("sys_tmp_tail_feature1_age_lt_1h_bytes=500000", context)
        self.assertIn("sys_tmp_tail_feature1_age_1d_2d_trees=1", context)
        self.assertIn("sys_tmp_tail_feature1_age_1d_2d_bytes=200000", context)
        self.assertIn("sys_tmp_tail_feature1_age_gte_30d_trees=0", context)
        self.assertNotIn("sys_tmp_tail_feature1_age_not-an-age", context)
        self.assertNotIn("sys_tmp_tail_feature2_age_lt_1h", context)
        self.assertIn("sys_tmp_tail_feature2=python_tempfile_8", context)
        self.assertIn("sys_tmp_root_json_name1=python_tempfile_8|snake_words", context)
        self.assertIn("sys_tmp_root_json_name1_files=5", context)
        self.assertIn("sys_tmp_root_json_name1_bytes=420000", context)
        self.assertIn("sys_tmp_root_json_name1_trees=2", context)
        self.assertIn("sys_tmp_root_json_name1_incomplete=0", context)
        self.assertIn("sys_tmp_root_json_name2=python_tempfile_8|random_tail", context)
        self.assertNotIn("not-a-shape", context)
        self.assertIn("sys_tmp_root_prefix1=python_tempfile_8|token_docich", context)
        self.assertIn("sys_tmp_root_prefix1_trees=3", context)
        self.assertIn("sys_tmp_root_prefix1_bytes=450000", context)
        self.assertIn("sys_tmp_root_prefix1_incomplete=1", context)
        self.assertIn("sys_tmp_root_prefix2=node_mkdtemp_6|kebab_words", context)
        self.assertNotIn("sys_tmp_root_prefix3=python_tempfile_8|kebab_words", context)
        self.assertIn("sys_tmp_root_prefix_ranked=2", context)
        self.assertIn("sys_tmp_root_prefix_omitted=2", context)
        self.assertNotIn("not-a-prefix", context)
        self.assertIn("sys_tmp_tail_feature2_json_bytes=450000", context)
        self.assertIn("sys_tmp_tail_feature2_root_prefix=token_docich", context)
        self.assertIn("sys_tmp_tail_feature2_root_prefix_bytes=400000", context)
        self.assertIn("sys_tmp_tail_feature_ranked=2", context)
        self.assertIn("sys_tmp_tail_feature_omitted=0", context)
        self.assertIn("sys_tmp_tail_reference1=python_tempfile_8", context)
        self.assertIn("sys_tmp_tail_reference1_scope=same_user", context)
        self.assertIn("sys_tmp_tail_reference1_complete=0", context)
        self.assertIn("sys_tmp_tail_reference1_trees=2", context)
        self.assertIn("sys_tmp_tail_reference1_bytes=500000", context)
        self.assertIn("sys_tmp_tail_reference1_referenced_trees=1", context)
        self.assertIn("sys_tmp_tail_reference1_referenced_bytes=300000", context)
        self.assertIn("sys_tmp_tail_reference1_unreferenced_trees=1", context)
        self.assertIn("sys_tmp_tail_reference1_scan_processes=10", context)
        self.assertIn("sys_tmp_tail_reference1_scan_same_user_processes=4", context)
        self.assertIn("sys_tmp_tail_reference1_scan_foreign_processes=6", context)
        self.assertIn("sys_tmp_tail_reference1_scan_stat_errors=1", context)
        self.assertIn("sys_tmp_tail_reference1_scan_cmdline_errors=2", context)
        self.assertIn("sys_tmp_tail_reference1_scan_cwd_errors=3", context)
        self.assertIn("sys_tmp_tail_reference1_scan_fd_errors=4", context)
        self.assertIn("sys_tmp_tail_reference1_scan_fds=123", context)
        self.assertIn("sys_tmp_tail_reference1_scan_fd_cap_exceeded=1", context)
        self.assertIn("sys_tmp_tail_reference_ranked=1", context)
        self.assertIn("sys_tmp_tail_reference_omitted=0", context)
        reference_context = context.split("sys_tmp_tail_reference", 1)[1].split(
            "sys_tmp_root_json_name", 1)[0]
        self.assertNotIn("node_mkdtemp_6", reference_context)
        self.assertIn("sys_tmp_opencode_layout1=home_xdg", context)
        self.assertIn("sys_tmp_opencode_layout2=nested_home_xdg", context)
        self.assertIn("sys_tmp_opencode_layout3=xdg_root", context)
        self.assertIn("sys_tmp_opencode_layout1_trees=5", context)
        self.assertIn("sys_tmp_opencode_layout1_bytes=700000", context)
        self.assertIn("sys_tmp_opencode_layout1_json_files=9", context)
        self.assertIn("sys_tmp_opencode_layout1_json_bytes=650000", context)
        self.assertIn("sys_tmp_opencode_layout1_incomplete=1", context)
        self.assertIn("sys_tmp_opencode_layout2_json_bytes=490000", context)
        self.assertIn("sys_tmp_opencode_layout3_json_bytes=280000", context)
        self.assertIn("sys_tmp_opencode_layout_ranked=3", context)
        self.assertIn("sys_tmp_opencode_layout_omitted=0", context)
        self.assertIn("sys_tmp_tree_signature1=docich_export", context)
        self.assertIn("sys_tmp_tree_signature1_trees=4", context)
        self.assertIn("sys_tmp_tree_signature1_bytes=900000", context)
        self.assertIn("sys_tmp_tree_signature1_json_files=12", context)
        self.assertIn("sys_tmp_tree_signature1_json_bytes=850000", context)
        self.assertIn("sys_tmp_tree_signature1_incomplete=1", context)
        self.assertIn("sys_tmp_tree_signature2=browser_profile", context)
        self.assertIn("sys_tmp_tree_signature_ranked=2", context)
        self.assertIn("sys_tmp_tree_signature_omitted=0", context)
        self.assertNotIn("not-a-fixed-feature", context)
        self.assertNotIn("not-a-content-category", context)
        self.assertNotIn("not-a-size", context)
        self.assertNotIn("not-an-extension", context)
        self.assertNotIn("negative-invalid", context)

    def test_sys_tmp_root_census_incomplete_flags_storage_incomplete(self):
        breakdown = self._complete_v2_breakdown()
        breakdown["sys_tmp_top_level"] = {
            "scan_complete": True,
            "root_census": {"scan_complete": False, "total_count": 0},
        }

        _available, incomplete, context = summary.render({"storage_breakdown": breakdown})

        self.assertEqual(incomplete, 1)
        self.assertIn("sys_tmp_root_complete=0", context)

    def test_sys_tmp_reclaim_precandidates_render_bounded_family_context(self):
        breakdown = self._complete_v2_breakdown()
        breakdown["sys_tmp_reclaim_precandidates"] = {
            "scan_complete": True,
            "reference_gate": "required",
            "count": 6,
            "allocated_bytes": 6000,
            "delete_count": 2,
            "delete_allocated_bytes": 2000,
            "compress_count": 4,
            "compress_allocated_bytes": 4000,
            "families": {
                "evaluation_artifact": {"count": 3, "allocated_bytes": 3000},
                "reproducible_env": {"count": 2, "allocated_bytes": 2000},
                "agent_log_file": {"count": 1, "allocated_bytes": 1000},
                "not-a-fixed-family": {"count": 99, "allocated_bytes": 9999},
            },
        }

        available, incomplete, context = summary.render({"storage_breakdown": breakdown})

        self.assertEqual(available, 1)
        self.assertEqual(incomplete, 0)
        self.assertIn("sys_tmp_reclaim_pre_complete=1", context)
        self.assertIn("sys_tmp_reclaim_pre_gate=required", context)
        self.assertIn("sys_tmp_reclaim_pre_count=6", context)
        self.assertIn("sys_tmp_reclaim_pre_bytes=6000", context)
        self.assertIn("sys_tmp_reclaim_pre_delete_count=2", context)
        self.assertIn("sys_tmp_reclaim_pre_delete_bytes=2000", context)
        self.assertIn("sys_tmp_reclaim_pre_compress_count=4", context)
        self.assertIn("sys_tmp_reclaim_pre_compress_bytes=4000", context)
        self.assertIn("sys_tmp_reclaim_pre_family1=evaluation_artifact", context)
        self.assertIn("sys_tmp_reclaim_pre_family1_bytes=3000", context)
        self.assertIn("sys_tmp_reclaim_pre_family2=reproducible_env", context)
        self.assertIn("sys_tmp_reclaim_pre_family_ranked=2", context)
        self.assertIn("sys_tmp_reclaim_pre_family_omitted=1", context)
        self.assertNotIn("not-a-fixed-family", context)


    def test_sys_tmp_tsuitate_reclaim_gate_renders_fixed_rejection_counts(self):
        breakdown = self._complete_v2_breakdown()
        breakdown["sys_tmp_tsuitate_reclaim_gate"] = {
            "scan_complete": True,
            "reference_gate": "required",
            "idle_seconds": 259200,
            "seen_count": 7,
            "pre_reference_candidate_count": 1,
            "reject_git_present_count": 2,
            "reject_not_idle_count": 3,
            "reject_not_idle_root_count": 1,
            "reject_not_idle_descendant_count": 2,
            "first_not_idle_probe_age_future_count": 1,
            "first_not_idle_probe_age_lt1h_count": 1,
            "first_not_idle_probe_age_1h_1d_count": 1,
            "first_not_idle_probe_age_1d_3d_count": 0,
            "reject_hardlink_count": 1,
            "unexpected_identity": "tsuitate-secret-name",
        }

        available, incomplete, context = summary.render({"storage_breakdown": breakdown})

        self.assertEqual(available, 1)
        self.assertEqual(incomplete, 0)
        self.assertIn("sys_tmp_tsuitate_gate_complete=1", context)
        self.assertIn("sys_tmp_tsuitate_gate_reference=required", context)
        self.assertIn("sys_tmp_tsuitate_gate_idle_sec=259200", context)
        self.assertIn("sys_tmp_tsuitate_gate_seen_count=7", context)
        self.assertIn("sys_tmp_tsuitate_gate_pre_reference_candidate_count=1", context)
        self.assertIn("sys_tmp_tsuitate_gate_reject_git_present_count=2", context)
        self.assertIn("sys_tmp_tsuitate_gate_reject_not_idle_count=3", context)
        self.assertIn("sys_tmp_tsuitate_gate_reject_not_idle_root_count=1", context)
        self.assertIn("sys_tmp_tsuitate_gate_reject_not_idle_descendant_count=2", context)
        self.assertIn("sys_tmp_tsuitate_gate_first_not_idle_probe_age_future_count=1", context)
        self.assertIn("sys_tmp_tsuitate_gate_first_not_idle_probe_age_lt1h_count=1", context)
        self.assertIn("sys_tmp_tsuitate_gate_first_not_idle_probe_age_1h_1d_count=1", context)
        self.assertIn("sys_tmp_tsuitate_gate_first_not_idle_probe_age_1d_3d_count=0", context)
        self.assertIn("sys_tmp_tsuitate_gate_reject_hardlink_count=1", context)
        self.assertIn("sys_tmp_tsuitate_gate_reject_owner_count=0", context)
        self.assertNotIn("tsuitate-secret-name", context)

    def test_sys_tmp_tsuitate_reclaim_gate_incomplete_flags_storage_incomplete(self):
        breakdown = self._complete_v2_breakdown()
        breakdown["sys_tmp_tsuitate_reclaim_gate"] = {
            "scan_complete": False,
            "reference_gate": "required",
        }

        _available, incomplete, context = summary.render({"storage_breakdown": breakdown})

        self.assertEqual(incomplete, 1)
        self.assertIn("sys_tmp_tsuitate_gate_complete=0", context)

    def test_sys_tmp_reclaim_precandidate_incomplete_flags_storage_incomplete(self):
        breakdown = self._complete_v2_breakdown()
        breakdown["sys_tmp_reclaim_precandidates"] = {
            "scan_complete": False,
            "reference_gate": "required",
            "count": 0,
            "allocated_bytes": 0,
            "delete_count": 0,
            "delete_allocated_bytes": 0,
            "compress_count": 0,
            "compress_allocated_bytes": 0,
            "families": {},
        }

        _available, incomplete, context = summary.render({"storage_breakdown": breakdown})

        self.assertEqual(incomplete, 1)
        self.assertIn("sys_tmp_reclaim_pre_complete=0", context)

    def test_renders_fixed_numeric_context_only(self):
        leaf = {"present": True, "scan_complete": True, "count": 1, "allocated_bytes": 123}
        family = {
            "scan_complete": True,
            "present_count": 3,
            "allocated_bytes": 666,
            "db": {**leaf, "allocated_bytes": 111},
            "wal": {**leaf, "allocated_bytes": 222},
            "shm": {**leaf, "allocated_bytes": 333},
        }
        breakdown = {
            "version": 1,
            "opencode_default": family,
            "opencode_worker": family,
            "soren_logs": leaf,
        }

        available, incomplete, context = summary.render({"storage_breakdown": breakdown})

        self.assertEqual(available, 1)
        self.assertEqual(incomplete, 1)
        self.assertIn("opencode_default_db_bytes=111", context)
        self.assertIn("opencode_default_wal_bytes=222", context)
        self.assertIn("soren_logs_bytes=123", context)
        self.assertNotIn("/", context)
        self.assertNotIn("home", context)

    def test_context_keys_are_unique_across_db_family_and_tree_categories(self):
        # #866: the db/wal/shm family sum and the `<family>_total` tree
        # category are different byte totals, so their flat context keys must
        # not collide (the previous `{family}_total_bytes` did).
        leaf = {"present": True, "scan_complete": True, "count": 1, "allocated_bytes": 10}
        family = {
            "scan_complete": True,
            "present_count": 3,
            "allocated_bytes": 600,
            "db": {**leaf, "allocated_bytes": 100},
            "wal": {**leaf, "allocated_bytes": 200},
            "shm": {**leaf, "allocated_bytes": 300},
        }
        tree = {**leaf, "count": 7, "allocated_bytes": 900}
        breakdown = {
            "version": 1,
            "opencode_default": family,
            "opencode_worker": family,
            "opencode_default_total": tree,
            "opencode_worker_total": tree,
        }

        available, _incomplete, context = summary.render({"storage_breakdown": breakdown})

        self.assertEqual(available, 1)
        keys = [pair.split("=", 1)[0] for pair in context.split(",")]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertIn("opencode_default_family_bytes=600", context)
        self.assertIn("opencode_default_total_bytes=900", context)
        self.assertIn("opencode_worker_family_bytes=600", context)
        self.assertIn("opencode_worker_total_bytes=900", context)

    def test_missing_breakdown_is_explicitly_unavailable(self):
        available, incomplete, context = summary.render({})
        self.assertEqual((available, incomplete), (0, 1))
        self.assertEqual(context, "storage_breakdown_unavailable=1")

    def test_renders_strategy_archive_format_split_as_fixed_numbers(self):
        leaf = {"present": True, "scan_complete": True, "count": 1, "allocated_bytes": 123}
        breakdown = {
            "version": 1,
            "strategy_archive": leaf,
            "strategy_archive_formats": {
                "present": True,
                "scan_complete": True,
                "max_entries": 100000,
                "formats": {
                    "plain": {"count": 4488, "allocated_bytes": 800 * 1024 * 1024},
                    "compressed": {"count": 112, "allocated_bytes": 12 * 1024 * 1024},
                },
            },
        }

        available, incomplete, context = summary.render({"storage_breakdown": breakdown})

        self.assertEqual((available, incomplete), (1, 1))
        self.assertIn("strategy_archive_formats_complete=1", context)
        self.assertIn("strategy_archive_plain_count=4488", context)
        self.assertIn("strategy_archive_compressed_count=112", context)
        self.assertIn("strategy_archive_plain_bytes=838860800", context)
        self.assertIn("strategy_archive_compressed_bytes=12582912", context)
        self.assertIn("strategy_archive_compressed_share_pct=1", context)
        self.assertNotIn("/", context)
        self.assertNotIn("home", context)

    def test_strategy_archive_formats_missing_or_incomplete_reports_zero_and_flags(self):
        leaf = {"present": True, "scan_complete": True, "count": 0, "allocated_bytes": 0}
        for formats in ({}, {"scan_complete": False}):
            available, incomplete, context = summary.render(
                {
                    "storage_breakdown": {
                        "version": 1,
                        "strategy_archive": leaf,
                        "strategy_archive_formats": formats,
                    }
                }
            )
            self.assertEqual(available, 1)
            self.assertEqual(incomplete, 1)
            self.assertIn("strategy_archive_formats_complete=0", context)
            self.assertIn("strategy_archive_plain_count=0", context)
            self.assertIn("strategy_archive_compressed_count=0", context)
            self.assertIn("strategy_archive_compressed_share_pct=0", context)


    def test_v2_renders_new_fixed_root_keys(self):
        # #2583: version 2 payloads project the new fixed roots with the same
        # fixed key shape; no path, filename or identity is ever emitted.
        leaf = {"present": True, "scan_complete": True, "count": 3, "allocated_bytes": 777}
        breakdown = {"version": 2}
        for category in summary.V2_TREE_CATEGORIES:
            breakdown[category] = {**leaf, "allocated_bytes": 900 + len(category)}

        available, _incomplete, context = summary.render({"storage_breakdown": breakdown})

        self.assertEqual(available, 1)
        self.assertIn("gateway_state_complete=1", context)
        self.assertIn("gateway_state_bytes=913", context)
        self.assertIn("gateway_state_count=3", context)
        self.assertIn("system_journal_complete=1", context)
        self.assertIn("swapfile_complete=1", context)
        self.assertIn("sys_tmp_complete=1", context)
        self.assertIn("docich_git_objects_pack_complete=1", context)
        self.assertNotIn("/", context)
        self.assertNotIn("home", context)

    def test_gateway_subtrees_never_change_the_incomplete_flag(self):
        leaf = {"present": True, "scan_complete": True, "count": 1, "allocated_bytes": 10}
        breakdown = {"version": 2}
        for category in summary.TREE_CATEGORIES + summary.V2_TREE_CATEGORIES:
            breakdown[category] = leaf
        _a, base_incomplete, _c = summary.render({"storage_breakdown": breakdown})

        # Absent subtrees (older collector) and an incomplete subtree must both
        # leave the shared flag exactly as it was.
        _a, absent_incomplete, absent_ctx = summary.render({"storage_breakdown": breakdown})
        self.assertEqual(absent_incomplete, base_incomplete)
        self.assertNotIn("gateway_releases_complete", absent_ctx)

        breakdown["gateway_releases"] = {**leaf, "scan_complete": False}
        _a, incomplete, context = summary.render({"storage_breakdown": breakdown})
        self.assertEqual(incomplete, base_incomplete)
        self.assertIn("gateway_releases_complete=0", context)

    def test_opencode_subtrees_optional_and_not_charged_to_incomplete(self):
        leaf = {"present": True, "scan_complete": True, "count": 1, "allocated_bytes": 10}
        breakdown = {"version": 2}
        for category in summary.TREE_CATEGORIES + summary.V2_TREE_CATEGORIES:
            breakdown[category] = leaf
        _a, base_incomplete, base_ctx = summary.render({"storage_breakdown": breakdown})

        # An older collector that never emits the opencode subtrees must not
        # look incomplete and must not invent keys.
        self.assertNotIn("opencode_default_snapshot_complete", base_ctx)

        breakdown["opencode_default_snapshot"] = {**leaf, "allocated_bytes": 2000, "count": 40}
        _a, incomplete, context = summary.render({"storage_breakdown": breakdown})
        self.assertEqual(incomplete, base_incomplete)
        self.assertIn("opencode_default_snapshot_complete=1", context)
        self.assertIn("opencode_default_snapshot_bytes=2000", context)
        self.assertIn("opencode_default_snapshot_count=40", context)

        breakdown["opencode_default_other"] = {**leaf, "allocated_bytes": 3000, "count": 5}
        _a, incomplete, context = summary.render({"storage_breakdown": breakdown})
        self.assertEqual(incomplete, base_incomplete)
        self.assertIn("opencode_default_other_complete=1", context)
        self.assertIn("opencode_default_other_bytes=3000", context)
        self.assertIn("opencode_default_other_count=5", context)

        # A truncated remainder must be rendered as unknown, not as a number:
        # absent bytes/count cannot be misread as growth or reclamation.
        breakdown["opencode_default_other"]["scan_complete"] = False
        _a, incomplete, context = summary.render({"storage_breakdown": breakdown})
        self.assertEqual(incomplete, base_incomplete)
        self.assertIn("opencode_default_other_complete=0", context)
        self.assertNotIn("opencode_default_other_bytes", context)
        self.assertNotIn("opencode_default_other_count", context)

        breakdown["opencode_default_snapshot"]["scan_complete"] = False
        _a, incomplete, context = summary.render({"storage_breakdown": breakdown})
        self.assertEqual(incomplete, base_incomplete)
        self.assertIn("opencode_default_snapshot_complete=0", context)

    def test_opencode_retention_timer_renders_fixed_tri_state(self):
        leaf = {"present": True, "scan_complete": True, "count": 1, "allocated_bytes": 10}
        breakdown = {"version": 2}
        for category in summary.TREE_CATEGORIES + summary.V2_TREE_CATEGORIES:
            breakdown[category] = leaf
        data = {
            "storage_breakdown": breakdown,
            "opencode_retention": {
                "timer": {"active": True, "enabled": False},
            },
        }
        _available, _incomplete, context = summary.render(data)
        self.assertIn("retention_timer_active=active", context)
        self.assertIn("retention_timer_enabled=disabled", context)

        data["opencode_retention"]["timer"] = {"active": False, "enabled": True}
        _a, _i, context = summary.render(data)
        self.assertIn("retention_timer_active=inactive", context)
        self.assertIn("retention_timer_enabled=enabled", context)

        data.pop("opencode_retention")
        _a, _i, context = summary.render(data)
        self.assertIn("retention_timer_active=unknown", context)
        self.assertIn("retention_timer_enabled=unknown", context)

    def test_opencode_retention_files_render_bounded_shape(self):
        leaf = {"present": True, "scan_complete": True, "count": 1, "allocated_bytes": 10}
        breakdown = {"version": 2}
        for category in summary.TREE_CATEGORIES + summary.V2_TREE_CATEGORIES:
            breakdown[category] = leaf
        data = {
            "storage_breakdown": breakdown,
            "opencode_retention": {
                "attempt": {
                    "present": True,
                    "readable": True,
                    "status": "deferred",
                    "reason": "gate_timeout",
                    "age_sec": 123,
                },
                "default": {"present": True, "readable": False},
                "worker": {"present": False, "readable": False},
            },
        }
        _available, _incomplete, context = summary.render(data)
        self.assertIn("retention_attempt=deferred", context)
        self.assertIn("retention_attempt_present=1", context)
        self.assertIn("retention_attempt_readable=1", context)
        self.assertIn("retention_attempt_age_sec=123", context)
        self.assertIn("retention_attempt_reason=gate_timeout", context)
        self.assertIn("retention_default_readable=0", context)
        self.assertIn("retention_worker_present=0", context)
        self.assertIn("retention_worker_reason=unknown", context)

        data.pop("opencode_retention")
        _a, _i, context = summary.render(data)
        self.assertIn("retention_attempt_present=0", context)
        self.assertIn("retention_attempt_readable=0", context)
        self.assertIn("retention_attempt_reason=unknown", context)

    def test_storage_reclaim_renders_fixed_stage_status(self):
        leaf = {"present": True, "scan_complete": True, "count": 1, "allocated_bytes": 10}
        breakdown = {"version": 2}
        for category in summary.TREE_CATEGORIES + summary.V2_TREE_CATEGORIES:
            breakdown[category] = leaf
        data = {
            "storage_breakdown": breakdown,
            "storage_reclaim_staged": {
                "status": "ok",
                "present": True,
                "readable": True,
                "apply": True,
                "age_sec": 123,
                "stale": False,
                "stages": {
                    "journal_vacuum": {"result": "failed", "reason": "sudo_denied"},
                    "sys_tmp_test_artifacts": {"result": "ok", "reason": "none"},
                },
            },
        }
        available, _incomplete, context = summary.render(data)
        self.assertEqual(available, 1)
        self.assertIn("storage_reclaim_status=ok", context)
        self.assertIn("storage_reclaim_present=1", context)
        self.assertIn("storage_reclaim_readable=1", context)
        self.assertIn("storage_reclaim_apply=1", context)
        self.assertIn("storage_reclaim_age_sec=123", context)
        self.assertIn("storage_reclaim_stale=0", context)
        self.assertIn("storage_reclaim_journal_vacuum=failed", context)
        self.assertIn("storage_reclaim_journal_vacuum_reason=sudo_denied", context)
        self.assertIn("storage_reclaim_sys_tmp_test_artifacts=ok", context)
        self.assertIn("storage_reclaim_sys_tmp_test_artifacts_reason=none", context)
        self.assertIn("storage_reclaim_apt_clean=unknown", context)

    def test_storage_reclaim_unknown_values_fail_closed(self):
        leaf = {"present": True, "scan_complete": True, "count": 1, "allocated_bytes": 10}
        breakdown = {"version": 2}
        for category in summary.TREE_CATEGORIES + summary.V2_TREE_CATEGORIES:
            breakdown[category] = leaf
        data = {
            "storage_breakdown": breakdown,
            "storage_reclaim_staged": {
                "status": "ok;rm -rf /",
                "present": True,
                "readable": True,
                "apply": "yes",
                "age_sec": -1,
                "stale": True,
                "stages": {
                    "journal_vacuum": {"result": "ok\nsecret", "reason": "/etc/passwd"},
                },
            },
        }
        _available, _incomplete, context = summary.render(data)
        self.assertIn("storage_reclaim_status=unknown", context)
        self.assertIn("storage_reclaim_apply=unknown", context)
        self.assertIn("storage_reclaim_age_sec=0", context)
        self.assertIn("storage_reclaim_journal_vacuum=unknown", context)
        self.assertIn("storage_reclaim_journal_vacuum_reason=unknown", context)
        self.assertNotIn("secret", context)
        self.assertNotIn("/etc/passwd", context)

        data.pop("storage_reclaim_staged")
        _a, _i, context = summary.render(data)
        self.assertIn("storage_reclaim_status=unknown", context)
        self.assertIn("storage_reclaim_present=0", context)
        self.assertIn("storage_reclaim_journal_vacuum=unknown", context)

    def test_session_file_retention_renders_fixed_fields_only(self):
        leaf = {"present": True, "scan_complete": True, "count": 1, "allocated_bytes": 10}
        breakdown = {"version": 2}
        for category in summary.TREE_CATEGORIES + summary.V2_TREE_CATEGORIES:
            breakdown[category] = leaf
        data = {
            "storage_breakdown": breakdown,
            "opencode_session_file": {
                "present": True,
                "readable": True,
                "status": "gate_timeout",
                "mode": "dry-run",
                "reason": "gate_timeout",
                "age_sec": 120,
                "entries_planned": 7,
                "bytes_removed": 0,
                "plan": [{"path": "snapshot/secret"}],
            },
        }
        available, _incomplete, context = summary.render(data)
        self.assertEqual(available, 1)
        self.assertIn("session_file_retention=gate_timeout", context)
        self.assertIn("session_file_retention_reason=gate_timeout", context)
        self.assertIn("session_file_retention_mode=dry-run", context)
        self.assertIn("session_file_retention_age_sec=120", context)
        self.assertIn("session_file_retention_planned=7", context)
        self.assertIn("session_file_retention_removed_bytes=0", context)
        self.assertNotIn("snapshot/", context)

        # Older collectors do not emit the key at all: unknown, never invented.
        data.pop("opencode_session_file")
        _a, _i, context = summary.render(data)
        self.assertIn("session_file_retention=unknown", context)

    def test_v2_incomplete_root_flags_the_shared_incomplete(self):
        leaf = {"present": True, "scan_complete": True, "count": 1, "allocated_bytes": 10}
        breakdown = {"version": 2}
        for category in summary.V2_TREE_CATEGORIES:
            breakdown[category] = leaf
        breakdown["sys_tmp"] = {**leaf, "scan_complete": False}

        _available, incomplete, context = summary.render({"storage_breakdown": breakdown})

        self.assertEqual(incomplete, 1)
        self.assertIn("sys_tmp_complete=0", context)

    def test_v1_breakdown_does_not_invent_v2_keys(self):
        leaf = {"present": True, "scan_complete": True, "count": 1, "allocated_bytes": 123}
        breakdown = {"version": 1, "soren_logs": leaf}

        available, incomplete, context = summary.render({"storage_breakdown": breakdown})

        self.assertEqual(available, 1)
        self.assertIn("soren_logs_bytes=123", context)
        for category in summary.V2_TREE_CATEGORIES:
            self.assertNotIn(f"{category}_complete", context)
        # Missing v2 keys must not be charged against the shared incomplete
        # flag while the deployed collector is still version 1.
        self.assertNotIn("gateway_state", context)

    def test_v2_context_keys_are_unique(self):
        leaf = {"present": True, "scan_complete": True, "count": 2, "allocated_bytes": 55}
        breakdown = {"version": 2, "soren_logs": leaf}
        for category in summary.V2_TREE_CATEGORIES:
            breakdown[category] = leaf

        available, _incomplete, context = summary.render({"storage_breakdown": breakdown})

        self.assertEqual(available, 1)
        keys = [pair.split("=", 1)[0] for pair in context.split(",")]
        self.assertEqual(len(keys), len(set(keys)))

    @staticmethod
    def _complete_v2_breakdown():
        leaf = {"present": True, "scan_complete": True, "count": 1, "allocated_bytes": 10}
        family = {
            "scan_complete": True,
            "present_count": 1,
            "allocated_bytes": 30,
            "db": dict(leaf),
            "wal": dict(leaf),
            "shm": dict(leaf),
        }
        bucket = {"count": 0, "allocated_bytes": 0}
        breakdown = {
            "version": 2,
            "opencode_default": family,
            "opencode_worker": family,
            "strategy_archive_formats": {
                "scan_complete": True,
                "formats": {"plain": dict(bucket), "compressed": dict(bucket)},
            },
        }
        for category in summary.TREE_CATEGORIES + summary.V2_TREE_CATEGORIES:
            breakdown[category] = dict(leaf)
        return breakdown

    def test_run_soren_live_profiles_renders_and_flags_incomplete(self):
        # docich#6092: the new top-level category must be visible in the WARN
        # context, and a partial profile scan must flag the shared incomplete.
        breakdown = self._complete_v2_breakdown()
        _a, base_incomplete, base_ctx = summary.render({"storage_breakdown": breakdown})
        self.assertEqual(base_incomplete, 0)
        self.assertNotIn("docich_run_soren_live_profiles_complete", base_ctx)

        breakdown["docich_run_soren_live_profiles"] = {
            "present": True,
            "scan_complete": True,
            "count": 673,
            "allocated_bytes": 6500000000,
            "symlink_entries": 0,
            "hardlink_duplicates": 0,
        }
        available, incomplete, context = summary.render({"storage_breakdown": breakdown})
        self.assertEqual(available, 1)
        self.assertEqual(incomplete, 0)
        self.assertIn("docich_run_soren_live_profiles_complete=1", context)
        self.assertIn("docich_run_soren_live_profiles_bytes=6500000000", context)
        self.assertIn("docich_run_soren_live_profiles_count=673", context)

        breakdown["docich_run_soren_live_profiles"]["scan_complete"] = False
        _a, incomplete, context = summary.render({"storage_breakdown": breakdown})
        self.assertEqual(incomplete, 1)
        self.assertIn("docich_run_soren_live_profiles_complete=0", context)

    def test_unsupported_breakdown_version_is_unavailable(self):
        available, incomplete, context = summary.render(
            {"storage_breakdown": {"version": 3, "soren_logs": {}}}
        )
        self.assertEqual((available, incomplete), (0, 1))
        self.assertEqual(context, "storage_breakdown_unavailable=1")


class SysTmpReclaimPrecandidateTests(unittest.TestCase):
    """Aggregate non-git artifact pre-candidates without exposing identities."""

    NOW = 1_800_000_000

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sys_tmp = Path(self.tmp.name) / "tmp"
        self.sys_tmp.mkdir()

    def write(self, rel, size):
        path = self.sys_tmp / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
        return path

    def age_tree(self, path, age=8 * 86400):
        mtime = self.NOW - age
        for root, dirs, files in os.walk(path):
            for name in dirs + files:
                os.utime(Path(root) / name, (mtime, mtime), follow_symlinks=False)
        os.utime(path, (mtime, mtime))

    def scan(self):
        return collector._scan_sys_tmp_reclaim_precandidates(
            self.sys_tmp, now=self.NOW, owner_uid=os.geteuid()
        )

    def make_reviewed_artifacts(self):
        self.write("vmops-gw-abc/data.bin", 1000)
        self.write("broadcast-yield-test-a1B2c3/data.bin", 1000)
        self.write("docich-shared-overlay-Z9y8x7/data.bin", 1000)
        self.write("soren91-session-shots-a1B2c3/data.bin", 1000)
        self.write("legacy-soviet-now-abc123_x/data.bin", 1000)
        self.write("docich-radio-abc123_x/data.bin", 1000)
        self.write("sudachi-venv/data.bin", 1000)
        self.write("pytest-abc-venv/data.bin", 1000)
        self.write("feat1_cache.pkl", 1000)
        self.write("exp-loose.json", 70000)
        self.write("decisions-123r.jsonl", 70000)
        self.write("vmops_watch.log", 70000)
        self.write("devin-overflows-abc/child/content.txt", 1000)
        self.write("tsuitate-exp/foo.json", 70000)
        self.age_tree(self.sys_tmp)

    def test_idle_reviewed_artifacts_are_aggregated_by_fixed_family(self):
        self.make_reviewed_artifacts()

        result = self.scan()

        self.assertTrue(result["scan_complete"])
        self.assertEqual(result["reference_gate"], "required")
        self.assertEqual(result["count"], 14)
        self.assertEqual(result["delete_count"], 11)
        self.assertEqual(result["compress_count"], 3)
        self.assertGreater(result["allocated_bytes"], 0)
        families = result["families"]
        self.assertEqual(families["devin_overflow"]["count"], 1)
        self.assertEqual(families["evaluation_artifact"]["count"], 1)
        self.assertEqual(families["tsuitate_work"]["count"], 1)
        self.assertEqual(families["test_artifact"]["count"], 5)
        self.assertEqual(families["reproducible_env"]["count"], 1)
        self.assertEqual(families["pytest_run"]["count"], 1)
        self.assertEqual(families["cache_file"]["count"], 1)
        self.assertEqual(families["runtime_evidence_file"]["count"], 1)
        self.assertEqual(families["agent_log_file"]["count"], 1)
        self.assertEqual(families["runtime_scratch_dir"]["count"], 1)
        encoded = json.dumps(result)
        for identity in (
            "vmops-gw-abc", "broadcast-yield-test", "docich-shared-overlay",
            "soren91-session-shots", "legacy-soviet-now",
            "docich-radio-abc123_x", "sudachi-venv", "exp-loose.json",
            "decisions-123r.jsonl", "devin-overflows-abc", "content.txt",
            "tsuitate-exp", "foo.json", str(self.sys_tmp),
        ):
            self.assertNotIn(identity, encoded)

    def test_recent_or_unreviewed_entries_are_not_precandidates(self):
        self.write("vmops-gw-recent/data.bin", 1000)
        self.write("plain-workdir/data.bin", 1000)
        self.age_tree(self.sys_tmp, age=60)

        result = self.scan()

        self.assertTrue(result["scan_complete"])
        self.assertEqual(result.get("count", 0), 0)
        self.assertEqual(result.get("allocated_bytes", 0), 0)

    def test_scanner_failure_is_contained_and_incomplete(self):
        with patch.object(collector, "_load_sys_tmp_test_artifact_scanner", return_value=None):
            result = self.scan()

        self.assertFalse(result["scan_complete"])
        self.assertEqual(result.get("count", 0), 0)

    def test_precandidate_family_vocabulary_matches_summarizer(self):
        self.assertEqual(frozenset(collector.SYS_TMP_RECLAIM_PRE_FAMILIES),
                         summary.SYS_TMP_RECLAIM_PRE_FAMILIES)


class SysTmpReclaimCandidateTests(unittest.TestCase):
    """Case A of azumag/docich#2735: identity-free dry-run candidate count.

    Every gate must pass for an entry to count. Git and /proc are faked so the
    tests stay deterministic; the fixture paths and names must never leak.
    """

    NOW = 1_800_000_000
    IDLE = 24 * 3600
    MIN_BYTES = 32 * 1024
    BIG = 128 * 1024

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.sys_tmp = self.base / "tmp"
        self.proc = self.base / "proc"
        self.sys_tmp.mkdir()
        self.proc.mkdir()
        self.git_dirty = set()
        self.git_error = None
        self.git_bare = set()
        self.git_calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def fake_run(self, args, **kwargs):
        self.git_calls.append(args)
        if self.git_error is not None:
            raise self.git_error
        repo = args[args.index("-C") + 1]
        if "rev-parse" in args:
            out = b"false\n" if repo in self.git_bare else b"true\n"
            return subprocess.CompletedProcess(args, 0, stdout=out, stderr=b"")
        out = b" M file.txt\n" if repo in self.git_dirty else b""
        return subprocess.CompletedProcess(args, 0, stdout=out, stderr=b"")

    def sweep(self, **overrides):
        kwargs = dict(
            now=self.NOW,
            proc_root=self.proc,
            min_bytes=self.MIN_BYTES,
            idle_sec=self.IDLE,
            euid=os.geteuid(),
        )
        kwargs.update(overrides)
        with patch.object(collector.subprocess, "run", side_effect=self.fake_run):
            return collector._sweep_sys_tmp_reclaim_candidates(self.sys_tmp, **kwargs)

    def make_repo(self, name, *, git_file=False, size=None, age=2 * 24 * 3600):
        repo = self.sys_tmp / name
        if git_file:
            repo.mkdir(parents=True)
            (repo / ".git").write_text("gitdir: /nowhere\n")
        else:
            (repo / ".git" / "objects").mkdir(parents=True)
        (repo / "data.bin").write_bytes(b"x" * (self.BIG if size is None else size))
        self.age_tree(repo, self.NOW - age)
        return repo

    def age_tree(self, path, mtime):
        for root, dirs, files in os.walk(path):
            for name in dirs + files:
                os.utime(os.path.join(root, name), (mtime, mtime), follow_symlinks=False)
        os.utime(path, (mtime, mtime))

    def make_proc(self, pid, *, cmdline=b"/usr/bin/sleep\0infinity\0", cwd=None, fd=None):
        base = self.proc / str(pid)
        (base / "fd").mkdir(parents=True)
        (base / "cmdline").write_bytes(cmdline)
        if cwd is not None:
            os.symlink(cwd, base / "cwd")
        if fd is not None:
            os.symlink(fd, base / "fd" / "3")

    def test_clean_idle_repo_with_git_dir_is_counted_without_identity(self):
        repo = self.make_repo("clone-a")

        result = self.sweep()

        self.assertEqual(result["count"], 1)
        self.assertTrue(result["scan_complete"])
        self.assertGreaterEqual(result["allocated_bytes"], self.BIG)
        self.assertNotIn("clone-a", json.dumps(result))
        self.assertNotIn(str(repo), json.dumps(result))

    def test_linked_worktree_with_git_file_is_counted(self):
        self.make_repo("wt-b", git_file=True)

        result = self.sweep()

        self.assertEqual(result["count"], 1)
        self.assertTrue(result["scan_complete"])

    def test_directory_without_git_marker_is_excluded(self):
        plain = self.sys_tmp / "plain"
        plain.mkdir()
        (plain / "data.bin").write_bytes(b"x" * self.BIG)
        self.age_tree(plain, self.NOW - 2 * 24 * 3600)

        result = self.sweep()

        self.assertEqual(result["count"], 0)
        self.assertTrue(result["scan_complete"])

    def test_top_level_symlink_is_never_followed(self):
        outside = self.base / "outside-repo"
        (outside / ".git").mkdir(parents=True)
        (outside / "data.bin").write_bytes(b"x" * self.BIG)
        self.age_tree(outside, self.NOW - 2 * 24 * 3600)
        os.symlink(outside, self.sys_tmp / "link")

        result = self.sweep()

        self.assertEqual(result["count"], 0)

    def test_small_repo_below_size_gate_is_excluded(self):
        self.make_repo("small", size=1024)

        result = self.sweep()

        self.assertEqual(result["count"], 0)
        self.assertTrue(result["scan_complete"])

    def test_recent_file_keeps_repo(self):
        repo = self.make_repo("recent")
        os.utime(repo / "data.bin", (self.NOW - 60, self.NOW - 60))

        result = self.sweep()

        self.assertEqual(result["count"], 0)
        self.assertTrue(result["scan_complete"])

    def test_recent_git_dir_keeps_repo_before_git_runs(self):
        repo = self.make_repo("recent-objects")
        os.utime(repo / ".git", (self.NOW - 60, self.NOW - 60))

        with patch.object(collector.subprocess, "run", side_effect=self.fake_run):
            result = collector._sweep_sys_tmp_reclaim_candidates(
                self.sys_tmp, now=self.NOW, proc_root=self.proc,
                min_bytes=self.MIN_BYTES, idle_sec=self.IDLE,
            )

        self.assertEqual(result["count"], 0)
        self.assertEqual(self.git_calls, [])

    def test_dirty_tree_is_excluded(self):
        repo = self.make_repo("dirty")
        self.git_dirty.add(str(repo))

        result = self.sweep()

        self.assertEqual(result["count"], 0)
        self.assertTrue(result["scan_complete"])

    def test_git_timeout_or_missing_git_fails_closed(self):
        self.make_repo("slow")
        for error in (subprocess.TimeoutExpired(cmd="git", timeout=5), OSError("no git")):
            with self.subTest(error=type(error).__name__):
                self.git_error = error
                result = self.sweep()
                self.assertEqual(result["count"], 0)
                self.assertFalse(result["scan_complete"])
        self.git_error = None

    def test_bare_or_non_worktree_repo_is_kept_without_flagging(self):
        repo = self.make_repo("bare")
        self.git_bare.add(str(repo))

        result = self.sweep()

        self.assertEqual(result["count"], 0)
        self.assertTrue(result["scan_complete"])

    def test_foreign_user_process_cwd_is_not_read_but_cmdline_still_keeps(self):
        repo = self.make_repo("foreign")
        other_uid = os.geteuid() + 1
        self.make_proc(910003, cwd=str(repo))

        result = self.sweep(euid=other_uid)
        self.assertEqual(result["count"], 1)
        self.assertTrue(result["scan_complete"])

        for child in self.proc.iterdir():
            shutil.rmtree(child)
        self.make_proc(910004, cmdline=f"tool\0{repo}\0".encode())
        result = self.sweep(euid=other_uid)
        self.assertEqual(result["count"], 0)

    def test_process_cmdline_cwd_and_fd_references_keep_repo(self):
        repo = self.make_repo("referenced")
        cases = {
            "cmdline": {"cmdline": f"tool\0{repo}\0".encode()},
            "cwd": {"cwd": str(repo / "sub")},
            "fd": {"fd": str(repo / "data.bin")},
        }
        for label, kwargs in cases.items():
            with self.subTest(reference=label):
                self.make_proc(910001, **kwargs)
                result = self.sweep()
                self.assertEqual(result["count"], 0)
                self.assertTrue(result["scan_complete"])
                for child in self.proc.iterdir():
                    shutil.rmtree(child)

    def test_unrelated_process_does_not_keep_repo(self):
        self.make_repo("unrelated")
        self.make_proc(910002, cwd="/", fd="/dev/null")

        result = self.sweep()

        self.assertEqual(result["count"], 1)

    def test_missing_proc_root_is_incomplete_and_counts_nothing(self):
        self.make_repo("no-proc")

        result = self.sweep(proc_root=self.base / "absent-proc")

        self.assertEqual(result["count"], 0)
        self.assertFalse(result["scan_complete"])

    def test_entry_bound_marks_scan_incomplete(self):
        self.make_repo("bound-a")
        self.make_repo("bound-b")

        with patch.object(collector.subprocess, "run", side_effect=self.fake_run):
            result = collector._sweep_sys_tmp_reclaim_candidates(
                self.sys_tmp, max_entries=1, now=self.NOW, proc_root=self.proc,
                min_bytes=self.MIN_BYTES, idle_sec=self.IDLE,
            )

        self.assertFalse(result["scan_complete"])

    def test_unexpected_error_is_contained_and_reported_incomplete(self):
        self.make_repo("boom")

        with patch.object(collector, "_storage_tree_usage", side_effect=RuntimeError("boom")):
            result = self.sweep()

        self.assertEqual(result["count"], 0)
        self.assertFalse(result["scan_complete"])

    def test_breakdown_carries_the_new_key_and_stays_identity_free(self):
        self.make_repo("in-breakdown")
        artifact = self.sys_tmp / "vmops-gw-old"
        artifact.mkdir()
        (artifact / "data.bin").write_bytes(b"x" * 1024)
        self.age_tree(artifact, collector.time.time() - 2 * 24 * 3600)
        soren = self.base / "home" / "soren"
        prod = self.base / "home" / "docich"
        soren.mkdir(parents=True)
        prod.mkdir(parents=True)

        with patch.object(collector.subprocess, "run", side_effect=self.fake_run):
            result = collector._collect_storage_breakdown(
                soren, prod, home_root=self.base / "home",
                voicevox_root=self.base / "voicevox",
                sys_tmp=self.sys_tmp, var_log=self.base / "varlog",
                swap_file=self.base / "swapfile",
            )

        self.assertIn("sys_tmp_reclaim_candidates", result)
        self.assertEqual(set(result["sys_tmp_reclaim_candidates"]),
                         {"count", "allocated_bytes", "scan_complete"})
        self.assertIn("sys_tmp_reclaim_precandidates", result)
        self.assertEqual(result["sys_tmp_reclaim_precandidates"]["reference_gate"], "required")
        self.assertNotIn("in-breakdown", json.dumps(result))

    def test_breakdown_omits_a_complete_empty_precandidate_scan(self):
        soren = self.base / "home" / "soren"
        prod = self.base / "home" / "docich"
        soren.mkdir(parents=True)
        prod.mkdir(parents=True)

        result = collector._collect_storage_breakdown(
            soren, prod, home_root=self.base / "home",
            voicevox_root=self.base / "voicevox",
            sys_tmp=self.sys_tmp, var_log=self.base / "varlog",
            swap_file=self.base / "swapfile",
        )

        self.assertNotIn("sys_tmp_reclaim_precandidates", result)


if __name__ == "__main__":
    unittest.main()
