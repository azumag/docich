import copy
import fcntl
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from datetime import datetime, timezone
from unittest import mock
import unittest
from lib.stream_title_sync import (EVENT_DIR, EVENT_FILE, EVENT_MAX_BYTES, KICK_RESULTS, SKIP_REASONS, YOUTUBE_RESULTS, _append_title_event, _source_root, main, youtube_title, kick_title, normalize_title)

class FakeYouTube:
    def __init__(self):
        self.rows=[{'id':'abcdefghijk','status':{'lifeCycleStatus':'live'},'contentDetails':{'boundStreamId':'ours'}}]
        self.snippet={'title':'old','categoryId':'20','description':'keep description','tags':['game'],'defaultLanguage':'ja','channelId':'owner','thumbnails':{'default':{'url':'public'}}}
        self.writes=[]
    def broadcasts(self):return self.rows
    def _api(self,path,*,params,method='GET',payload=None):
        assert path=='videos' and params['part']=='snippet'
        if method=='PUT':
            self.writes.append(copy.deepcopy(payload));self.snippet=payload['snippet']
        return {'items':[{'id':'abcdefghijk','snippet':self.snippet}]}

class SyncTests(unittest.TestCase):
    def test_youtube_preserves_mutable_fields_and_readback(self):
        api=FakeYouTube();self.assertEqual(youtube_title(api,'new','ours'),'updated')
        p=api.writes[0];self.assertEqual(p['snippet']['description'],'keep description')
        self.assertEqual(p['snippet']['tags'],['game']);self.assertEqual(p['snippet']['categoryId'],'20')
        self.assertNotIn('channelId',p['snippet']);self.assertNotIn('status',p)
        self.assertEqual(youtube_title(api,'new','ours'),'unchanged');self.assertEqual(len(api.writes),1)
    def test_wrong_stream_or_multiple_broadcasts_never_write(self):
        api=FakeYouTube();self.assertEqual(youtube_title(api,'new','other'),'no_unique_live_broadcast')
        api.rows*=2;self.assertEqual(youtube_title(api,'new','ours'),'no_unique_live_broadcast');self.assertEqual(api.writes,[])
    def test_missing_expected_stream_never_queries_or_writes(self):
        api=FakeYouTube();self.assertEqual(youtube_title(api,'new'),'stream_not_configured');self.assertFalse(api.writes)
    def test_ended_broadcast_never_updated(self):
        api=FakeYouTube();api.rows[0]['status']['lifeCycleStatus']='complete'
        self.assertEqual(youtube_title(api,'new','ours'),'no_unique_live_broadcast');self.assertEqual(api.writes,[])
    def test_missing_category_never_writes(self):
        api=FakeYouTube();del api.snippet['categoryId'];self.assertEqual(youtube_title(api,'new','ours'),'invalid_video_snippet');self.assertFalse(api.writes)
    def test_kick_checks_principal_live_and_only_changes_title(self):
        row={'broadcaster_user_id':123,'stream_title':'old','stream':{'is_live':True,'key':'must-not-log'}};writes=[]
        def request(method,payload=None):
            if method=='PATCH':writes.append(payload);row['stream_title']=payload['stream_title']
            return {'data':[row]}
        self.assertEqual(kick_title(request,'new','999'),'wrong_broadcaster');self.assertFalse(writes)
        self.assertEqual(kick_title(request,'new','123'),'updated');self.assertEqual(writes,[{'stream_title':'new'}])
        self.assertEqual(kick_title(request,'new','123'),'unchanged');row['stream']['is_live']=False
        self.assertEqual(kick_title(request,'next','123'),'not_live')
    def test_title_limit_and_markup_rejected(self):
        self.assertEqual(len(normalize_title('あ'*150)),100)
        for text in ('',' ','<unsafe>'):
            with self.assertRaises(ValueError):normalize_title(text)


class SourceRootTests(unittest.TestCase):
    def test_runtime_root_env_selects_journal_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            expected = Path(tmp).resolve()
            with mock.patch.dict(os.environ, {"STREAM_TITLE_SYNC_ROOT": str(expected)}):
                self.assertEqual(_source_root(), expected)

    def test_empty_runtime_root_env_uses_helper_repository_root(self):
        with mock.patch.dict(os.environ, {"STREAM_TITLE_SYNC_ROOT": " "}):
            self.assertEqual(_source_root(), Path(__file__).resolve().parents[1])


class TitleSyncJournalTests(unittest.TestCase):
    def test_result_record_is_private_bounded_and_contains_no_title(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tmp" / "state").mkdir(parents=True)
            stamp = datetime(2026, 10, 2, 12, 0, tzinfo=timezone.utc)
            self.assertTrue(_append_title_event(
                "result", skip_reason="none", youtube="updated", kick="unchanged",
                root=root, source_sha="a" * 40, now=stamp,
            ))
            path = root / EVENT_FILE
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            record = json.loads(path.read_text())
            self.assertEqual(record["occurred_at"], "2026-10-02T12:00:00Z")
            self.assertEqual(record["execution_head"], "a" * 40)
            self.assertEqual(record["call_condition"], "unknown")
            self.assertRegex(record["stream_title_sync_sha256"], r"^[0-9a-f]{64}$")
            self.assertEqual(record["youtube"], "updated")
            self.assertEqual(record["kick"], "unchanged")
            self.assertNotIn("title", record)
            self.assertNotIn("secret-title", path.read_text())
            self.assertLessEqual(path.stat().st_size, EVENT_MAX_BYTES)

    def test_writer_accepts_only_fixed_statuses_and_skip_reasons(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            now = datetime(2026, 10, 2, tzinfo=timezone.utc)
            self.assertFalse(_append_title_event(
                "result", skip_reason="none", youtube="private API response",
                kick="updated", root=root, source_sha="b" * 40, now=now,
            ))
            self.assertFalse(_append_title_event(
                "skipped", skip_reason="private title text", youtube="not_run",
                kick="not_run", root=root, source_sha="b" * 40, now=now,
            ))
            self.assertFalse(_append_title_event(
                "result", skip_reason="none", youtube="updated", kick="updated",
                root=root, source_sha="not-a-sha", now=now,
            ))
            self.assertTrue(YOUTUBE_RESULTS.isdisjoint({"private API response"}))
            self.assertTrue(KICK_RESULTS.isdisjoint({"private API response"}))
            self.assertIn("category_only", SKIP_REASONS)

    def test_skip_cli_records_fixed_reason_without_reading_input_or_emitting_output(self):
        with mock.patch("lib.stream_title_sync._append_title_event", return_value=True) as append:
            output = []
            with mock.patch("sys.stdout.write", side_effect=lambda value: output.append(value)):
                self.assertEqual(main(["--record-skip", "category_only"]), 0)
            self.assertEqual(output, [])
            append.assert_called_once_with(
                "skipped", skip_reason="category_only", youtube="not_run", kick="not_run",
                call_condition="unknown",
            )

    def test_journal_stays_bounded_after_repeated_updates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tmp" / "state").mkdir(parents=True)
            stamp = datetime(2026, 10, 2, tzinfo=timezone.utc)
            for _ in range(250):
                self.assertTrue(_append_title_event(
                    "result", skip_reason="none", youtube="unchanged", kick="not_live",
                    root=root, source_sha="e" * 40, now=stamp,
                ))
            path = root / EVENT_FILE
            self.assertLessEqual(path.stat().st_size, EVENT_MAX_BYTES)
            self.assertTrue(path.read_bytes().endswith(b"\n"))
            self.assertEqual(json.loads(path.read_text().splitlines()[-1])["kick"], "not_live")

    def test_contended_writer_does_not_wait_for_the_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lock_path = root / "tmp/state/stream_title_sync/lock"
            lock_path.parent.mkdir(parents=True, mode=0o700)
            held = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
            fcntl.flock(held, fcntl.LOCK_EX)
            try:
                started = time.monotonic()
                self.assertFalse(_append_title_event(
                    "result", skip_reason="none", youtube="updated", kick="updated",
                    root=root, source_sha="f" * 40,
                    now=datetime(2026, 10, 2, tzinfo=timezone.utc),
                ))
                self.assertLess(time.monotonic() - started, 0.5)
                self.assertFalse((root / EVENT_FILE).exists())
            finally:
                fcntl.flock(held, fcntl.LOCK_UN)
                os.close(held)

    def test_writer_does_not_create_shared_runtime_parents(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertFalse(_append_title_event(
                "result", skip_reason="none", youtube="updated", kick="updated",
                root=root, source_sha="2" * 40,
                now=datetime(2026, 10, 2, tzinfo=timezone.utc),
            ))
            self.assertFalse((root / "tmp").exists())

    def test_existing_runtime_parent_directory_modes_are_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tmp_dir = root / "tmp"
            state_dir = tmp_dir / "state"
            state_dir.mkdir(parents=True)
            os.chmod(tmp_dir, 0o750)
            os.chmod(state_dir, 0o710)
            before = (tmp_dir.stat().st_mode & 0o777, state_dir.stat().st_mode & 0o777)
            self.assertTrue(_append_title_event(
                "result", skip_reason="none", youtube="updated", kick="updated",
                root=root, source_sha="1" * 40,
                now=datetime(2026, 10, 2, tzinfo=timezone.utc),
            ))
            after = (tmp_dir.stat().st_mode & 0o777, state_dir.stat().st_mode & 0o777)
            self.assertEqual(after, before)
            self.assertEqual((root / EVENT_DIR).stat().st_mode & 0o777, 0o700)

    def test_writer_refuses_symlink_state_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root / "outside"
            outside.mkdir()
            (root / "tmp").symlink_to(outside, target_is_directory=True)
            self.assertFalse(_append_title_event(
                "skipped", skip_reason="category_only", youtube="not_run",
                kick="not_run", root=root, source_sha="c" * 40,
                now=datetime(2026, 10, 2, tzinfo=timezone.utc),
            ))
            self.assertFalse(list(outside.iterdir()))

    def test_invocation_cli_records_only_fixed_condition_without_output(self):
        with mock.patch("lib.stream_title_sync._append_title_event", return_value=True) as append:
            output = []
            with mock.patch("sys.stdout.write", side_effect=lambda value: output.append(value)):
                self.assertEqual(main(["--record-invocation", "category_only"]), 0)
            self.assertEqual(output, [])
            append.assert_called_once_with(
                "invoked", skip_reason="none", youtube="not_run", kick="not_run",
                call_condition="category_only",
            )

    def test_record_projects_execution_head_and_code_hashes_without_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tmp" / "state").mkdir(parents=True)
            updater = root / "update_stream_game.sh"
            updater.write_text("# fixed test source\n", encoding="utf-8")
            self.assertTrue(_append_title_event(
                "invoked", skip_reason="none", youtube="not_run", kick="not_run",
                root=root, source_sha="d" * 40, call_condition="category_only",
                now=datetime(2026, 10, 2, tzinfo=timezone.utc),
            ))
            path = root / EVENT_FILE
            record = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(record["execution_head"], "d" * 40)
            self.assertEqual(record["call_condition"], "category_only")
            self.assertRegex(record["update_stream_game_sha256"], r"^[0-9a-f]{64}$")
            self.assertRegex(record["stream_title_sync_sha256"], r"^[0-9a-f]{64}$")
            self.assertNotIn("source", json.dumps(record))
            self.assertNotIn("title", record)
            self.assertNotIn("token", json.dumps(record).lower())
            self.assertLessEqual(path.stat().st_size, EVENT_MAX_BYTES)

    def test_call_condition_is_allowlisted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tmp" / "state").mkdir(parents=True)
            self.assertFalse(_append_title_event(
                "invoked", skip_reason="none", youtube="not_run", kick="not_run",
                root=root, source_sha="e" * 40, call_condition="private condition",
                now=datetime(2026, 10, 2, tzinfo=timezone.utc),
            ))

    def test_id_presence_comes_from_helper_environment_without_values(self):
        import subprocess
        helper = Path(__file__).resolve().parents[1] / "lib/stream_title_sync.py"
        for env_ids, expected in (
            ({}, (False, False)),
            ({"YOUTUBE_BROADCAST_STREAM_ID": "", "KICK_BROADCASTER_USER_ID": ""}, (False, False)),
            ({"YOUTUBE_BROADCAST_STREAM_ID": "SYNTHETIC-YOUTUBE-ID", "KICK_BROADCASTER_USER_ID": "SYNTHETIC-KICK-ID"}, (True, True)),
            ({"YOUTUBE_BROADCAST_STREAM_ID": " "}, (True, False)),
        ):
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                (root / "tmp/state").mkdir(parents=True)
                # Parent IDs intentionally disagree with the helper's isolated env.
                with mock.patch.dict(os.environ, {"YOUTUBE_BROADCAST_STREAM_ID": "PARENT-ID", "KICK_BROADCASTER_USER_ID": "PARENT-ID"}):
                    code = "import sys;sys.path.insert(0,sys.argv[1]);import stream_title_sync as m;m._source_root=lambda:__import__('pathlib').Path(sys.argv[2]);m.main(['--call-condition','normal'])"
                    proc = subprocess.run([sys.executable, "-c", code, str(helper.parent), str(root)], env=env_ids, input="Synthetic game title", capture_output=True, text=True, check=True)
                self.assertEqual(json.loads(proc.stdout), {"youtube": "not_configured", "kick": "not_configured"})
                self.assertEqual(proc.stderr, "")
                text = (root / EVENT_FILE).read_text()
                rows = [json.loads(line) for line in text.splitlines()]
                self.assertEqual([row["event"] for row in rows], ["started", "result"])
                for row in rows:
                    self.assertIs(row["youtube_stream_id_present"], expected[0])
                    self.assertIs(row["kick_broadcaster_id_present"], expected[1])
                for value in ("SYNTHETIC-YOUTUBE-ID", "SYNTHETIC-KICK-ID", "PARENT-ID"):
                    self.assertNotIn(value, text + proc.stdout + proc.stderr)

    def test_all_allowed_record_shapes_fit_existing_line_budget(self):
        import lib.stream_title_sync as module
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tmp/state").mkdir(parents=True)
            with mock.patch.object(module, "_source_file_sha256", return_value="f" * 64), mock.patch.dict(os.environ, {}, clear=True):
                cases = [("result", "none", y, k) for y in YOUTUBE_RESULTS for k in KICK_RESULTS]
                cases += [(e, "none", "not_run", "not_run") for e in ("invoked", "started")]
                cases += [("skipped", r, "not_run", "not_run") for r in SKIP_REASONS]
                for condition in module.CALL_CONDITIONS:
                    for event, reason, youtube, kick in cases:
                        self.assertTrue(_append_title_event(event, skip_reason=reason, youtube=youtube, kick=kick, root=root, source_sha="a" * 40, call_condition=condition))
                        line = (root / EVENT_FILE).read_bytes().splitlines(keepends=True)[-1]
                        self.assertLessEqual(len(line), module.EVENT_MAX_LINE_BYTES)
