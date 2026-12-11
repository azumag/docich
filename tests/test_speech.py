import io
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import time
import unittest
import urllib.parse
import wave
from contextlib import chdir, redirect_stderr, redirect_stdout
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import cli, speech  # noqa: E402


def _wav_bytes(duration_frames: int = 160) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * duration_frames)
    return buf.getvalue()


class FakeResponse:
    def __init__(self, body: bytes):
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self) -> bytes:
        return self._body


class SpeechBase(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tmpdir.name)
        self.repo_root = self.root
        self.cfg = speech.SpeechConfig(urls=("http://127.0.0.1:50021",))

    def tearDown(self):
        self._tmpdir.cleanup()


class TestChunking(SpeechBase):
    def test_split_by_full_stop_and_newline(self):
        chunks = speech.split_chunks("こんにちは。世界。\n次です。", 200)
        self.assertEqual(chunks, ["こんにちは。世界。次です。"])

    def test_split_merges_short_sentences(self):
        chunks = speech.split_chunks("あ。い。", 10)
        self.assertEqual(len(chunks), 1)
        self.assertLessEqual(len(chunks[0]), 10)

    def test_split_long_sentence_by_comma(self):
        chunks = speech.split_chunks("あ、い、う、え、お。", 3)
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            self.assertLessEqual(len(chunk), 3)


class TestSanitize(SpeechBase):
    def test_removes_hash_chars(self):
        self.assertEqual(speech.sanitize_text("a#b＃c", []), "abc")

    def test_word_replace(self):
        pairs = [("地政学的", "ちせいがくてき")]
        self.assertEqual(speech.sanitize_text("地政学的な話", pairs), "ちせいがくてきな話")

    def test_hanjuku_title_pronunciation_is_speech_only(self):
        source = "半熟英雄 ああ、世界よ半熟なれ…!!。英雄の活躍です。"
        self.assertEqual(speech.sanitize_text(source, []),
                         "半熟ヒーロー ああ、世界よ半熟なれ…!!。英雄の活躍です。")
        self.assertIn("半熟英雄", source)
        self.assertEqual(speech.sanitize_text("半熟ヒーロー", []), "半熟ヒーロー")
        self.assertEqual(speech.sanitize_text("半熟英雄と地政学的", [("地政学的", "ちせいがくてき")]),
                         "半熟ヒーローとちせいがくてき")

    def test_literal_escape_sequences_become_real_line_breaks(self):
        # LLM出力に混入するリテラルの \n / \r\n / \\n / \t を実改行・空白へ戻す
        self.assertEqual(speech.sanitize_text("こんにちは\\nよろしく", []),
                         "こんにちは\nよろしく")
        self.assertEqual(speech.sanitize_text("一行目\\r\\n二行目", []),
                         "一行目\n二行目")
        self.assertEqual(speech.sanitize_text("二重\\\\nテスト", []),
                         "二重\nテスト")
        self.assertEqual(speech.sanitize_text("タブ\\tあり", []), "タブ あり")
        self.assertNotIn("\\n", speech.sanitize_text("a\\nb\\tc", []))

    def test_literal_newline_splits_chunks(self):
        sanitized = speech.sanitize_text("前半です\\n後半です。", [])
        chunks = speech.split_chunks(sanitized, 200)
        self.assertEqual(chunks, ["前半です。後半です。"])
        for chunk in chunks:
            self.assertNotIn("\\n", chunk)

    def test_word_replace_file_loading(self):
        path = self.root / "config" / "voicevox_word_replace.txt"
        path.parent.mkdir(parents=True)
        path.write_text("# comment\n安定性\tあんていせい\n", encoding="utf-8")
        pairs = speech.load_word_replace(path)
        self.assertEqual(pairs, [("安定性", "あんていせい")])


class TestWordReplaceConfig(SpeechBase):
    def setUp(self):
        super().setUp()
        self.dictionary = self.root / "games/soviet_now/config/voicevox_word_replace.txt"
        self.dictionary.parent.mkdir(parents=True)
        self.dictionary.write_text("地政学的\tちせいがくてき\n", encoding="utf-8")
        self.env = {"VOICEVOX_WORD_REPLACE_FILE": str(self.dictionary)}

    def test_repo_dictionary_has_priority_over_submodule(self):
        local = self.root / "config/voicevox_word_replace.txt"
        local.parent.mkdir()
        local.write_text("地政学的\tローカル\n", encoding="utf-8")
        cfg = speech.SpeechConfig.from_env(repo_root=self.root, env=self.env)
        self.assertEqual(cfg.word_replace_file, local)
        self.assertEqual(speech.load_word_replace(cfg.word_replace_file), [("地政学的", "ローカル")])

    def test_empty_repo_dictionary_does_not_fall_back(self):
        local = self.root / "config/voicevox_word_replace.txt"
        local.parent.mkdir()
        local.write_text("", encoding="utf-8")
        cfg = speech.SpeechConfig.from_env(repo_root=self.root, env=self.env)
        self.assertEqual(cfg.word_replace_file, local)
        self.assertEqual(speech.load_word_replace(cfg.word_replace_file), [])

    def test_missing_repo_dictionary_uses_explicit_submodule_dictionary(self):
        cfg = speech.SpeechConfig.from_env(repo_root=self.root, env=self.env)
        self.assertEqual(cfg.word_replace_file, self.dictionary.resolve())
        self.assertEqual(speech.load_word_replace(cfg.word_replace_file), [("地政学的", "ちせいがくてき")])

    def test_relative_env_path_is_resolved_from_cwd(self):
        with chdir(self.dictionary.parent.parent):
            cfg = speech.SpeechConfig.from_env(
                repo_root=self.root,
                env={"VOICEVOX_WORD_REPLACE_FILE": "config/voicevox_word_replace.txt"},
            )
        self.assertEqual(cfg.word_replace_file, self.dictionary.resolve())

    def test_dictionary_is_not_loaded_without_explicit_env(self):
        cfg = speech.SpeechConfig.from_env(repo_root=self.root, env={})
        self.assertIsNone(cfg.word_replace_file)

    def test_missing_submodule_dictionary_is_optional(self):
        self.dictionary.unlink()
        cfg = speech.SpeechConfig.from_env(repo_root=self.root, env=self.env)
        self.assertIsNone(cfg.word_replace_file)

    def test_directory_cannot_be_used_as_dictionary(self):
        self.dictionary.unlink()
        self.dictionary.mkdir()
        cfg = speech.SpeechConfig.from_env(repo_root=self.root, env=self.env)
        self.assertIsNone(cfg.word_replace_file)

    def test_other_paths_are_not_accepted(self):
        for path in (self.root / "external.txt", self.dictionary.with_name("other.txt")):
            with self.subTest(path=path.name):
                path.write_text("地政学的\t別辞書\n", encoding="utf-8")
                cfg = speech.SpeechConfig.from_env(
                    repo_root=self.root,
                    env={"VOICEVOX_WORD_REPLACE_FILE": str(path)},
                )
                self.assertIsNone(cfg.word_replace_file)

    def test_dictionary_symlink_cannot_escape_submodule(self):
        outside = self.root / "external.txt"
        outside.write_text("地政学的\t別辞書\n", encoding="utf-8")
        self.dictionary.unlink()
        self.dictionary.symlink_to(outside)
        cfg = speech.SpeechConfig.from_env(repo_root=self.root, env=self.env)
        self.assertIsNone(cfg.word_replace_file)

    def test_submodule_directory_symlink_cannot_escape_repo(self):
        outside = self.root / "outside"
        outside.mkdir()
        repo = self.root / "docich"
        (repo / "games").mkdir(parents=True)
        (repo / "games/soviet_now").symlink_to(outside, target_is_directory=True)
        dictionary = outside / "config/voicevox_word_replace.txt"
        dictionary.parent.mkdir()
        dictionary.write_text("地政学的\t別辞書\n", encoding="utf-8")
        cfg = speech.SpeechConfig.from_env(
            repo_root=repo,
            env={"VOICEVOX_WORD_REPLACE_FILE": str(repo / "games/soviet_now/config/voicevox_word_replace.txt")},
        )
        self.assertIsNone(cfg.word_replace_file)

    def test_legacy_env_without_repo_root_is_preserved(self):
        raw = "custom/dictionary.txt"
        cfg = speech.SpeechConfig.from_env(env={"VOICEVOX_WORD_REPLACE_FILE": raw})
        self.assertEqual(cfg.word_replace_file, Path(raw))


class TestTempoDefault(SpeechBase):
    def test_from_env_defaults_tempo_to_1_15_for_missing_or_empty_value(self):
        self.assertAlmostEqual(speech.SpeechConfig.from_env(env={}).tempo, 1.15)
        self.assertAlmostEqual(
            speech.SpeechConfig.from_env(env={"VOICEVOX_TEMPO": ""}).tempo, 1.15
        )
        self.assertAlmostEqual(
            speech.SpeechConfig.from_env(env={"VOICEVOX_TEMPO": "1.3"}).tempo, 1.3
        )

    def test_synthesize_uses_default_speed_scale_1_15(self):
        captured = {}

        def fake_post(url, data, timeout):
            if "/audio_query" in url:
                return json.dumps(
                    {"accent_phrases": [], "pitchScale": 0.0,
                     "speedScale": 1.0, "intonationScale": 1.0}
                ).encode()
            captured["payload"] = json.loads(data)
            return _wav_bytes()

        cfg = speech.SpeechConfig.from_env(env={})
        with mock.patch.object(speech, "_http_post_bytes", side_effect=fake_post), mock.patch.object(
            speech, "_http_get_bytes", return_value=b"[]"
        ):
            out = self.root / "out.wav"
            speech.synthesize("こんにちは。", out, cfg)
        self.assertAlmostEqual(captured["payload"]["speedScale"], 1.15)

    def test_synthesize_prefers_explicit_tempo_env_value(self):
        captured = {}

        def fake_post(url, data, timeout):
            if "/audio_query" in url:
                return json.dumps(
                    {"accent_phrases": [], "pitchScale": 0.0,
                     "speedScale": 1.0, "intonationScale": 1.0}
                ).encode()
            captured["payload"] = json.loads(data)
            return _wav_bytes()

        cfg = speech.SpeechConfig.from_env(env={"VOICEVOX_TEMPO": "1.3"})
        with mock.patch.object(speech, "_http_post_bytes", side_effect=fake_post), mock.patch.object(
            speech, "_http_get_bytes", return_value=b"[]"
        ):
            out = self.root / "out.wav"
            speech.synthesize("こんにちは。", out, cfg)
        self.assertAlmostEqual(captured["payload"]["speedScale"], 1.3)


class TestNYPause(SpeechBase):
    def _query(self):
        return {
            "accent_phrases": [
                {
                    "moras": [
                        {"text": "に", "vowel": "i", "consonant": "n"},
                        {"text": "ゅ", "vowel": "u", "consonant": "ny"},
                    ],
                    "accent": 2,
                    "pause_mora": None,
                    "is_interrogative": False,
                }
            ]
        }

    def test_inserts_pau_before_ny_after_i(self):
        fixed = speech.apply_ny_pause_fix(self._query(), 0.2)
        phrases = fixed["accent_phrases"]
        self.assertEqual(len(phrases), 2)
        self.assertEqual(phrases[0]["pause_mora"]["vowel"], "pau")
        self.assertEqual(phrases[1]["moras"][0]["consonant"], "ny")

    def test_rejects_invalid_pause_len(self):
        with self.assertRaises(speech.SpeechError):
            speech.apply_ny_pause_fix(self._query(), 2.0)


class TestSynthesis(SpeechBase):
    def _patch_http(self, responses: list):
        counter = {"n": 0}

        def fake_get(url, timeout):
            if url.endswith("/speakers"):
                return b"[]"
            if url.endswith("/version"):
                return b'"0.25.2"'
            raise AssertionError(f"unexpected GET {url}")

        def fake_post(url, data, timeout):
            req = json.loads(data) if isinstance(data, bytes) and data else {}
            counter["n"] += 1
            if "/audio_query" in url:
                return json.dumps(
                    {"accent_phrases": [], "pitchScale": 0.0,
                     "speedScale": 1.0, "intonationScale": 1.0}
                ).encode()
            if "/synthesis" in url:
                return responses.pop(0) if responses else _wav_bytes()
            raise AssertionError(f"unexpected POST {url}")

        post_patch = mock.patch.object(speech, "_http_post_bytes", side_effect=fake_post)
        get_patch = mock.patch.object(speech, "_http_get_bytes", side_effect=fake_get)
        return post_patch, get_patch, counter

    def test_synthesize_short_text(self):
        post_patch, get_patch, _ = self._patch_http([])
        with post_patch, get_patch:
            out = self.root / "out.wav"
            speech.synthesize("こんにちは。", out, self.cfg)
        self.assertTrue(out.is_file())
        self.assertGreater(out.stat().st_size, 40)

    def test_synthesize_multichunk_concats(self):
        wavs = [_wav_bytes(160), _wav_bytes(320)]
        post_patch, get_patch, _ = self._patch_http(wavs)
        with post_patch, get_patch:
            out = self.root / "out.wav"
            speech.synthesize("長い。テキスト。", out, speech.SpeechConfig(
                urls=self.cfg.urls, max_chars=2
            ))
        self.assertTrue(out.is_file())

    def test_url_failover(self):
        cfg = speech.SpeechConfig(
            urls=("http://primary.invalid", "http://fallback.invalid")
        )
        calls: list[str] = []

        def fake_post(url, data, timeout):
            calls.append(url)
            if "/audio_query" in url:
                return json.dumps(
                    {"accent_phrases": [], "speedScale": 1.0}
                ).encode()
            if "primary" in url:
                raise speech.SpeechError("fail")
            return _wav_bytes()

        with mock.patch.object(speech, "_http_post_bytes", side_effect=fake_post), mock.patch.object(
            speech, "_http_get_bytes", return_value=b"[]"
        ):
            out = self.root / "out.wav"
            speech.synthesize("こんにちは。", out, cfg)
        self.assertTrue(out.is_file())
        self.assertTrue(any("fallback" in c for c in calls))

    def test_check_server_prefers_first_reachable(self):
        def fake_get(url, timeout):
            if "primary" in url:
                raise speech.SpeechError("down")
            return b"[]"

        with mock.patch.object(speech, "_http_get_bytes", side_effect=fake_get):
            active = speech.check_server(
                speech.SpeechConfig(urls=("http://primary.invalid", "http://ok.invalid"))
            )
        self.assertEqual(active, "http://ok.invalid")

    def test_audio_query_applies_tempo_pitch(self):
        captured = {}

        def fake_post(url, data, timeout):
            if "/audio_query" in url:
                return json.dumps(
                    {"accent_phrases": [], "pitchScale": 0.0,
                     "speedScale": 1.0, "intonationScale": 1.0}
                ).encode()
            captured["payload"] = json.loads(data)
            return _wav_bytes()

        cfg = speech.SpeechConfig(
            urls=self.cfg.urls, pitch=0.2, tempo=1.5, intonation=0.8
        )
        with mock.patch.object(speech, "_http_post_bytes", side_effect=fake_post), mock.patch.object(
            speech, "_http_get_bytes", return_value=b"[]"
        ):
            out = self.root / "out.wav"
            speech.synthesize("こんにちは。", out, cfg)
        self.assertAlmostEqual(captured["payload"]["speedScale"], 1.5)
        self.assertAlmostEqual(captured["payload"]["pitchScale"], 0.2)
        self.assertAlmostEqual(captured["payload"]["intonationScale"], 0.8)


class TestCliVoicevox(SpeechBase):
    def _tmp_config(self):
        games = self.root / "config" / "games"
        games.mkdir(parents=True)
        toml = self.root / "docich.toml"
        toml.write_text(
            "[paths]\n"
            f'state_dir = "{self.root / "run"}"\n'
            f'games_dir = "{games}"\n'
            f'roms_dir = "{self.root / "roms"}"\n',
            encoding="utf-8",
        )
        return toml

    def _synthesized_query_text(self, env):
        toml = self._tmp_config()
        source = "地政学的な話です。"
        text = self.root / "in.txt"
        text.write_text(source, encoding="utf-8")
        output = self.root / "out.wav"
        query_texts = []

        def fake_post(url, data, timeout):
            if "/audio_query?" in url:
                query_texts.extend(urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["text"])
                return json.dumps({"accent_phrases": []}).encode()
            if "/synthesis?" in url:
                return _wav_bytes()
            raise AssertionError(f"unexpected POST {url}")

        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(cli, "_repo_root", return_value=self.root),
            mock.patch.object(speech, "_http_get_bytes", return_value=b'"test"'),
            mock.patch.object(speech, "_http_post_bytes", side_effect=fake_post),
            mock.patch.object(speech.urllib.request, "urlopen", side_effect=AssertionError("real HTTP forbidden")),
            redirect_stdout(io.StringIO()),
        ):
            rc = cli.main([
                "--config", str(toml), "voicevox", "synth",
                "-f", str(text), "-o", str(output),
            ])
        self.assertEqual(rc, 0)
        self.assertEqual(text.read_text(encoding="utf-8"), source)
        with wave.open(str(output), "rb") as wav:
            self.assertEqual(wav.getnframes(), 160)
        return query_texts

    def test_synth_applies_submodule_dictionary_before_audio_query(self):
        dictionary = self.root / "games/soviet_now/config/voicevox_word_replace.txt"
        dictionary.parent.mkdir(parents=True)
        dictionary.write_text("地政学的\tちせいがくてき\n", encoding="utf-8")
        self.assertEqual(
            self._synthesized_query_text({"VOICEVOX_WORD_REPLACE_FILE": str(dictionary)}),
            ["ちせいがくてきな話です。"],
        )

    def test_synth_keeps_repo_dictionary_priority(self):
        local = self.root / "config/voicevox_word_replace.txt"
        local.parent.mkdir()
        local.write_text("地政学的\tローカル\n", encoding="utf-8")
        dictionary = self.root / "games/soviet_now/config/voicevox_word_replace.txt"
        dictionary.parent.mkdir(parents=True)
        dictionary.write_text("地政学的\tちせいがくてき\n", encoding="utf-8")
        self.assertEqual(
            self._synthesized_query_text({"VOICEVOX_WORD_REPLACE_FILE": str(dictionary)}),
            ["ローカルな話です。"],
        )

    def test_synth_works_when_no_dictionary_is_available(self):
        self.assertEqual(self._synthesized_query_text({}), ["地政学的な話です。"])

    def test_voicevox_synth_dry_run(self):
        toml = self._tmp_config()
        text = self.root / "in.txt"
        text.write_text("こんにちは。", encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = cli.main([
                "--config", str(toml), "voicevox", "synth",
                "-f", str(text), "-o", str(self.root / "out.wav"), "--dry-run",
            ])
        self.assertEqual(rc, 0, err.getvalue())
        self.assertIn("voicevox dry-run:", out.getvalue())

    def test_voicevox_requires_subcommand(self):
        toml = self._tmp_config()
        with self.assertRaises(SystemExit):
            cli.main(["--config", str(toml), "voicevox"])

    def test_voicevox_parse_speakers(self):
        args = cli.build_parser().parse_args(["voicevox", "speakers"])
        self.assertEqual(args.voicevox_command, "speakers")


if __name__ == "__main__":
    unittest.main()


class TestEndpointChain(SpeechBase):
    """VOICEVOX_URLS chain + persisted multiplicative backoff (docich, 2026-08-27)."""

    def _cfg(self, urls, **kw):
        kw.setdefault("state_file", self.root / "tmp/state/voicevox_endpoints.json")
        kw.setdefault("backoff_base_sec", 30.0)
        kw.setdefault("backoff_mult", 2.0)
        kw.setdefault("backoff_max_sec", 900.0)
        return speech.SpeechConfig(urls=tuple(urls), **kw)

    def test_parse_url_chain(self):
        self.assertEqual(
            speech.parse_url_chain("http://a:50021, http://b:50021/ http://a:50021\nhttp://c:1"),
            ["http://a:50021", "http://b:50021", "http://c:1"],
        )
        self.assertEqual(speech.parse_url_chain(""), [])

    def test_from_env_urls_chain_and_state_file(self):
        env = {
            "VOICEVOX_URLS": "http://mac:50021,http://desktop:50021,http://127.0.0.1:50021",
            "VOICEVOX_BACKOFF_BASE_SEC": "10",
            "VOICEVOX_BACKOFF_MULT": "3",
            "VOICEVOX_BACKOFF_MAX_SEC": "100",
        }
        cfg = speech.SpeechConfig.from_env(env=env, soren_root=self.root / "soren")
        self.assertEqual(cfg.urls, ("http://mac:50021", "http://desktop:50021", "http://127.0.0.1:50021"))
        self.assertEqual(cfg.state_file, self.root / "soren/tmp/state" / speech.STATE_FILE_NAME)
        self.assertEqual((cfg.backoff_base_sec, cfg.backoff_mult, cfg.backoff_max_sec), (10.0, 3.0, 100.0))

    def test_from_env_legacy_keys_still_build_chain(self):
        env = {"VOICEVOX_URL_PRIMARY": "http://remote:50021", "VOICEVOX_URL_FALLBACK": "http://127.0.0.1:50021"}
        cfg = speech.SpeechConfig.from_env(env=env)
        self.assertEqual(cfg.urls[0], "http://remote:50021")
        self.assertIn("http://127.0.0.1:50021", cfg.urls)

    def test_backoff_is_multiplicative_and_capped(self):
        cfg = self._cfg(["http://a"], backoff_base_sec=30, backoff_mult=2, backoff_max_sec=900)
        self.assertEqual([speech.backoff_delay(n, cfg) for n in (1, 2, 3, 4, 5, 6, 7)],
                         [30.0, 60.0, 120.0, 240.0, 480.0, 900.0, 900.0])
        self.assertEqual(speech.backoff_delay(0, cfg), 0.0)

    def test_failure_persists_backoff_and_reorders_plan(self):
        cfg = self._cfg(["http://a", "http://b"])
        self.assertEqual([i["url"] for i in speech.plan_endpoints(cfg)], ["http://a", "http://b"])
        d1 = speech.record_failure(cfg, "http://a", "boom")
        d2 = speech.record_failure(cfg, "http://a", "boom again")
        self.assertEqual((d1, d2), (30.0, 60.0))
        state = speech.load_endpoint_state(cfg.state_file)
        self.assertEqual(state["endpoints"]["http://a"]["failures"], 2)
        self.assertEqual(state["endpoints"]["http://a"]["fail_count"], 2)
        plan = speech.plan_endpoints(cfg)
        self.assertEqual([(i["url"], i["status"]) for i in plan], [("http://b", "ready"), ("http://a", "backoff")])
        self.assertGreater(plan[1]["retry_in_sec"], 50)
        # backoff expiry restores chain order
        later = speech.load_endpoint_state(cfg.state_file)
        plan2 = speech.plan_endpoints(cfg, later, now=later["endpoints"]["http://a"]["next_retry_at"] + 1)
        self.assertEqual([i["url"] for i in plan2], ["http://a", "http://b"])
        # success resets counters and records the active endpoint
        speech.record_success(cfg, "http://a", 1234.0)
        state = speech.load_endpoint_state(cfg.state_file)
        self.assertEqual(state["endpoints"]["http://a"]["failures"], 0)
        self.assertNotIn("next_retry_at", state["endpoints"]["http://a"])
        self.assertEqual(state["active_url"], "http://a")
        self.assertEqual(state["events"][-1]["event"], "recover")

    def test_all_in_backoff_still_tries_in_chain_order(self):
        cfg = self._cfg(["http://a", "http://b"])
        speech.record_failure(cfg, "http://a", "x")
        speech.record_failure(cfg, "http://b", "y")
        plan = speech.plan_endpoints(cfg)
        self.assertEqual([i["url"] for i in plan], ["http://a", "http://b"])
        self.assertTrue(all(i["status"] == "backoff" for i in plan))

    def test_disabled_endpoint_is_skipped_unless_nothing_else(self):
        cfg = self._cfg(["http://a", "http://b"])
        speech.set_endpoint_disabled(cfg, "http://a", True)
        self.assertEqual([i["url"] for i in speech.plan_endpoints(cfg)], ["http://b"])
        speech.set_endpoint_disabled(cfg, "http://b", True)
        self.assertEqual([i["status"] for i in speech.plan_endpoints(cfg)], ["disabled", "disabled"])
        speech.set_endpoint_disabled(cfg, "http://a", False)
        self.assertEqual([i["url"] for i in speech.plan_endpoints(cfg)], ["http://a"])

    def _chain_http(self, down: set, synth_fail: set = frozenset()):
        gets: list[str] = []
        posts: list[str] = []

        def fake_get(url, timeout):
            gets.append(url)
            if any(url.startswith(d) for d in down):
                raise speech.SpeechError(f"VOICEVOX 接続失敗: {url}")
            return b'"0.25.2"' if url.endswith("/version") else b"[]"

        def fake_post(url, data, timeout):
            posts.append(url)
            if "/audio_query" in url:
                return json.dumps({"accent_phrases": [], "speedScale": 1.0}).encode()
            if any(url.startswith(d) for d in synth_fail):
                raise speech.SpeechError("HTTP 500")
            return _wav_bytes()

        return (
            mock.patch.object(speech, "_http_get_bytes", side_effect=fake_get),
            mock.patch.object(speech, "_http_post_bytes", side_effect=fake_post),
            gets,
            posts,
        )

    def test_active_ready_endpoint_is_tried_first(self):
        cfg = self._cfg(["http://a:50021", "http://b:50021"])
        plan = [
            {"url": "http://a:50021", "status": "ready", "position": 1},
            {"url": "http://b:50021", "status": "ready", "position": 2},
        ]
        calls = []
        with mock.patch.dict(os.environ, {"VOICEVOX_ACTIVE_URL": "http://b:50021"}), \
             mock.patch.object(speech, "plan_endpoints", return_value=plan), \
             mock.patch.object(speech, "probe_endpoint", side_effect=lambda url, _cfg: calls.append(url)), \
             mock.patch.object(speech, "_synthesize_chunks_at_url"), \
             mock.patch.object(speech, "record_success"), \
             mock.patch.object(speech, "_chain_log"):
            served = speech.synthesize_chunks(["hello"], self.root / "active.wav", cfg)
        self.assertEqual(served, "http://b:50021")
        self.assertEqual(calls, ["http://b:50021"])

    def test_active_backoff_endpoint_does_not_jump_a_ready_endpoint(self):
        cfg = self._cfg(["http://a:50021", "http://b:50021"])
        plan = [
            {"url": "http://a:50021", "status": "ready", "position": 1},
            {"url": "http://b:50021", "status": "backoff", "position": 2},
        ]
        calls = []
        with mock.patch.dict(os.environ, {"VOICEVOX_ACTIVE_URL": "http://b:50021"}), \
             mock.patch.object(speech, "plan_endpoints", return_value=plan), \
             mock.patch.object(speech, "probe_endpoint", side_effect=lambda url, _cfg: calls.append(url)), \
             mock.patch.object(speech, "_synthesize_chunks_at_url"), \
             mock.patch.object(speech, "record_success"), \
             mock.patch.object(speech, "_chain_log"):
            served = speech.synthesize_chunks(["hello"], self.root / "active-backoff.wav", cfg)
        self.assertEqual(served, "http://a:50021")
        self.assertEqual(calls, ["http://a:50021"])

    def test_synthesize_falls_through_and_records_state(self):
        cfg = self._cfg(["http://down:50021", "http://ok:50021"])
        get_p, post_p, gets, posts = self._chain_http(down={"http://down"})
        out = self.root / "out.wav"
        with get_p, post_p:
            speech.synthesize("こんにちは。", out, cfg)
        self.assertTrue(out.is_file())
        # the unreachable endpoint is only probed, never posted to
        self.assertFalse(any(p.startswith("http://down") for p in posts))
        self.assertTrue(any(g == "http://down:50021/version" for g in gets))
        state = speech.load_endpoint_state(cfg.state_file)
        self.assertEqual(state["endpoints"]["http://down:50021"]["failures"], 1)
        self.assertEqual(state["active_url"], "http://ok:50021")
        # second call: the failed endpoint is in backoff -> not even probed
        gets.clear(); posts.clear()
        with get_p, post_p:
            speech.synthesize("また。", out, cfg)
        self.assertEqual(gets, ["http://ok:50021/version"])
        self.assertTrue(all(p.startswith("http://ok") for p in posts))
        self.assertEqual(state["endpoints"]["http://down:50021"]["fail_count"], 1)

    def test_synthesis_error_mid_chunk_moves_to_next_endpoint(self):
        cfg = self._cfg(["http://flaky:50021", "http://ok:50021"], max_chars=2)
        get_p, post_p, gets, posts = self._chain_http(down=set(), synth_fail={"http://flaky"})
        out = self.root / "out.wav"
        with get_p, post_p:
            speech.synthesize("あ。い。", out, cfg)
        self.assertTrue(out.is_file())
        state = speech.load_endpoint_state(cfg.state_file)
        self.assertEqual(state["endpoints"]["http://flaky:50021"]["failures"], 1)
        self.assertEqual(state["endpoints"]["http://ok:50021"]["ok_count"], 1)
        self.assertFalse(list(out.parent.glob(".voicevox_chunk_*")))

    def test_all_endpoints_down_raises_with_details(self):
        cfg = self._cfg(["http://a:1", "http://b:1"])
        get_p, post_p, _, _ = self._chain_http(down={"http://a", "http://b"})
        with get_p, post_p, self.assertRaises(speech.SpeechError) as ctx:
            speech.synthesize("x。", self.root / "o.wav", cfg)
        self.assertIn("http://a:1", str(ctx.exception))
        self.assertIn("http://b:1", str(ctx.exception))

    def test_endpoint_report_probe_records_and_heals(self):
        cfg = self._cfg(["http://a:1", "http://b:1"])
        speech.record_failure(cfg, "http://b:1", "earlier")
        get_p, post_p, _, _ = self._chain_http(down={"http://a"})
        with get_p, post_p:
            report = speech.endpoint_report(cfg, probe=True)
        rows = {r["url"]: r for r in report["endpoints"]}
        self.assertFalse(rows["http://a:1"]["probe"]["ok"])
        self.assertEqual(rows["http://a:1"]["status"], "backoff")
        self.assertTrue(rows["http://b:1"]["probe"]["ok"])
        self.assertEqual(rows["http://b:1"]["status"], "ready")
        self.assertEqual(rows["http://b:1"]["failures"], 0)
        self.assertIn("base_sec", report["backoff"])

    def test_reset_clears_backoff(self):
        cfg = self._cfg(["http://a", "http://b"])
        speech.record_failure(cfg, "http://a", "x")
        speech.record_failure(cfg, "http://b", "y")
        speech.reset_endpoint(cfg, "http://a")
        self.assertEqual([i["status"] for i in speech.plan_endpoints(cfg)], ["ready", "backoff"])
        speech.reset_endpoint(cfg)
        self.assertEqual([i["status"] for i in speech.plan_endpoints(cfg)], ["ready", "ready"])
        self.assertTrue((self.root / "tmp/state" / speech.CHAIN_LOG_NAME).is_file())

    def test_cli_endpoints_json(self):
        state = self.root / "state.json"
        env = {"VOICEVOX_URLS": "http://x:1,http://y:1", "VOICEVOX_STATE_FILE": str(state)}
        buf = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=False), redirect_stdout(buf):
            rc = cli.main(["voicevox", "endpoints", "--json"])
        self.assertEqual(rc, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual([r["url"] for r in data["endpoints"]], ["http://x:1", "http://y:1"])
        buf = io.StringIO()
        with mock.patch.dict(os.environ, env, clear=False), redirect_stdout(buf):
            rc = cli.main(["voicevox", "endpoints", "--disable", "--url", "http://x:1"])
        self.assertEqual(rc, 0)
        self.assertIn("disabled", buf.getvalue())
        self.assertTrue(json.loads(state.read_text())["endpoints"]["http://x:1"]["disabled"])

    def test_backoff_delay_huge_failures_is_capped_without_overflow(self):
        cfg = self._cfg(["http://a"])
        self.assertEqual(speech.backoff_delay(1025, cfg), 900.0)
        self.assertEqual(speech.backoff_delay(10**9, cfg), 900.0)
        mult_one = self._cfg(["http://a"], backoff_mult=1.0)
        self.assertEqual(speech.backoff_delay(1025, mult_one), 30.0)
        self.assertEqual(speech.backoff_delay(10**9, mult_one), 30.0)
        int_mult = self._cfg(["http://a"], backoff_mult=2)
        self.assertEqual(speech.backoff_delay(10**9, int_mult), 900.0)
        zero_base = self._cfg(["http://a"], backoff_base_sec=0.0)
        self.assertEqual(speech.backoff_delay(1025, zero_base), 0.0)

    def test_record_failure_from_1024_writes_capped_finite_backoff(self):
        cfg = self._cfg(["http://a"])
        cfg.state_file.parent.mkdir(parents=True, exist_ok=True)
        before = time.time()
        cfg.state_file.write_text(json.dumps({
            "endpoints": {"http://a": {"failures": 1024, "next_retry_at": before - 1}},
            "events": [],
        }), encoding="utf-8")
        self.assertEqual(speech.record_failure(cfg, "http://a", "boom"), 900.0)
        state = speech.load_endpoint_state(cfg.state_file)
        ep = state["endpoints"]["http://a"]
        self.assertEqual(ep["failures"], 1025)
        self.assertEqual(ep["backoff_sec"], 900.0)
        self.assertGreater(ep["next_retry_at"], time.time())

    def test_failure_at_1024_still_falls_back_to_second_endpoint(self):
        cfg = self._cfg(["http://primary:50021", "http://fallback:50021"])
        cfg.state_file.parent.mkdir(parents=True, exist_ok=True)
        cfg.state_file.write_text(json.dumps({
            "endpoints": {"http://primary:50021": {"failures": 1024, "next_retry_at": time.time() - 1}},
            "events": [],
        }), encoding="utf-8")
        get_p, post_p, gets, posts = self._chain_http(down={"http://primary"})
        out = self.root / "fallback-after-1024.wav"
        with get_p, post_p:
            speech.synthesize("こんにちは。", out, cfg)
        self.assertTrue(out.is_file())
        self.assertTrue(any(p.startswith("http://fallback") for p in posts))
        state = speech.load_endpoint_state(cfg.state_file)
        self.assertEqual(state["endpoints"]["http://primary:50021"]["failures"], 1025)
        self.assertEqual(state["endpoints"]["http://primary:50021"]["backoff_sec"], 900.0)
        self.assertEqual(state["active_url"], "http://fallback:50021")

    def test_state_bookkeeping_errors_do_not_stop_fallback_or_success_result(self):
        cfg = self._cfg(["http://primary:50021", "http://fallback:50021"])
        get_p, post_p, _, posts = self._chain_http(down={"http://primary"})
        out = self.root / "state-error-fallback.wav"
        with get_p, post_p, mock.patch.object(
            speech, "_update_endpoint_state", side_effect=RuntimeError("state write exploded")
        ):
            served = speech.synthesize_chunks(["こんにちは。"], out, cfg)
        self.assertEqual(served, "http://fallback:50021")
        self.assertTrue(out.is_file())
        self.assertTrue(any(p.startswith("http://fallback") for p in posts))

    def test_record_failure_calculation_error_leaves_state_file_unchanged(self):
        cfg = self._cfg(["http://a"])
        cfg.state_file.parent.mkdir(parents=True, exist_ok=True)
        original = json.dumps({
            "endpoints": {"http://a": {"failures": 3, "next_retry_at": 123.0}},
            "events": [],
        })
        cfg.state_file.write_text(original, encoding="utf-8")
        with mock.patch.object(speech, "backoff_delay", side_effect=ArithmeticError("boom")):
            with self.assertRaises(ArithmeticError):
                speech.record_failure(cfg, "http://a", "failure")
        self.assertEqual(cfg.state_file.read_text(encoding="utf-8"), original)


class TestSentenceSplitting(SpeechBase):
    """？！ stay as written (no 「？。」) so questions keep their intonation."""

    def test_question_is_not_followed_by_full_stop(self):
        self.assertEqual(speech.split_chunks("本当？うん。", 200), ["本当？うん。"])
        self.assertEqual(speech.split_chunks("本当?", 200), ["本当?"])

    def test_repeated_marks_are_kept(self):
        self.assertEqual(speech.split_chunks("すごい！！本当？", 200), ["すごい！！本当？"])

    def test_unterminated_line_gets_full_stop(self):
        self.assertEqual(speech.split_chunks("終わり", 200), ["終わり。"])

    def test_bare_marks_are_dropped(self):
        self.assertEqual(speech.split_chunks("。。\n！\nあ。", 200), ["あ。"])


class TestIntonation(SpeechBase):
    def test_sentence_intonation(self):
        self.assertEqual(speech.sentence_intonation("元気？", 1.0), 1.12)
        self.assertEqual(speech.sentence_intonation("すごい!", 1.0), 1.12)
        self.assertEqual(speech.sentence_intonation("あ" * 39 + "。", 1.0), 0.92)
        self.assertEqual(speech.sentence_intonation("あ" * 38 + "。", 1.0), 1.0)
        self.assertEqual(speech.sentence_intonation("「元気？」", 1.0), 1.12)
        self.assertEqual(speech.sentence_intonation("元気？", 1.3), 1.456)

    def test_groups_split_only_where_the_value_changes(self):
        self.assertEqual(
            speech.intonation_groups("こんにちは。元気？", 1.0, True),
            [("こんにちは。", 1.0), ("元気？", 1.12)],
        )
        self.assertEqual(
            speech.intonation_groups("今日は。明日は。", 1.0, True),
            [("今日は。明日は。", 1.0)],
        )

    def test_groups_off(self):
        chunk = "こんにちは。元気？"
        self.assertEqual(speech.intonation_groups(chunk, 1.0, False), [(chunk, None)])
        self.assertEqual(speech.intonation_groups(chunk, 0.0, True), [(chunk, None)])

    def test_env_switch(self):
        self.assertTrue(speech.SpeechConfig.from_env(env={}).intonation_vary)
        self.assertFalse(
            speech.SpeechConfig.from_env(env={"VOICEVOX_INTONATION_VARY": "0"}).intonation_vary
        )

    def _synth(self, cfg):
        queries, scales = [], []

        def fake_post(url, data, timeout):
            if "/audio_query" in url:
                queries.append(
                    urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["text"][0]
                )
                return json.dumps({"accent_phrases": [], "intonationScale": 1.0}).encode()
            scales.append(json.loads(data)["intonationScale"])
            return _wav_bytes()

        out = self.root / "out.wav"
        with mock.patch.object(speech, "_http_post_bytes", side_effect=fake_post), mock.patch.object(
            speech, "_http_get_bytes", return_value=b"[]"
        ):
            speech.synthesize("こんにちは。元気？", out, cfg)
        self.assertTrue(out.is_file())
        self.assertFalse(list(self.root.glob(".voicevox_chunk_*")))
        with wave.open(str(out), "rb") as wav:
            frames = wav.getnframes()
        return queries, scales, frames

    def test_synthesis_varies_intonation_per_group(self):
        queries, scales, frames = self._synth(self.cfg)
        self.assertEqual(queries, ["こんにちは。", "元気？"])
        self.assertEqual(scales, [1.0, 1.12])
        self.assertEqual(frames, 320)

    def test_synthesis_with_variation_off_is_one_request(self):
        cfg = speech.SpeechConfig(urls=self.cfg.urls, intonation_vary=False, intonation=0.9)
        queries, scales, frames = self._synth(cfg)
        self.assertEqual(queries, ["こんにちは。元気？"])
        self.assertEqual(scales, [0.9])
        self.assertEqual(frames, 160)


class TestCliKana(SpeechBase):
    def setUp(self):
        super().setUp()
        self.toml = self.root / "docich.toml"
        self.toml.write_text("", encoding="utf-8")
        self.state = self.root / "state" / "voicevox_endpoints.json"
        self.env = {
            "VOICEVOX_URLS": "http://voicevox.invalid",
            "VOICEVOX_STATE_FILE": str(self.state),
        }

    def _run(self, argv, *, post=None, get=None):
        def default_post(url, data, timeout):
            self.assertIn("/audio_query", url)  # kana never calls /synthesis
            text = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["text"][0]
            return json.dumps({"kana": f"カナ<{text}>", "accent_phrases": []}).encode()

        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.dict(os.environ, self.env, clear=True),
            mock.patch.object(cli, "_repo_root", return_value=self.root),
            mock.patch.object(speech, "_http_post_bytes", side_effect=post or default_post),
            mock.patch.object(speech, "_http_get_bytes", side_effect=get or (lambda u, t: b'"1"')),
            mock.patch.object(
                speech.urllib.request, "urlopen", side_effect=AssertionError("real HTTP forbidden")
            ),
            mock.patch.object(
                speech.speech_sudachi, "status",
                return_value={"state": "ok", "reason": "", "version": "sudachipy=1 dict=2"},
            ),
            mock.patch.object(
                speech.speech_sudachi, "patch_misread_kanji",
                side_effect=lambda text, kana: text.replace("乱高下", "らんこうげ"),
            ),
            mock.patch.object(speech, "record_failure") as failed,
            mock.patch.object(speech, "record_success") as succeeded,
            redirect_stdout(out),
            redirect_stderr(err),
        ):
            rc = cli.main(["--config", str(self.toml), "voicevox", "kana", *argv])
        failed.assert_not_called()
        succeeded.assert_not_called()
        # kana is read-only: no endpoint state, no logs
        self.assertFalse(self.state.parent.exists())
        return rc, out.getvalue(), err.getvalue()

    def test_online_shows_groups_and_kana(self):
        rc, out, err = self._run(["こんにちは。元気？"])
        self.assertEqual(rc, 0, out + err)
        self.assertIn("sudachi: ok (sudachipy 1 / dict 2)", out)
        self.assertIn("endpoint: http://voicevox.invalid (ok ", out)
        self.assertIn("g1 x1.000 kana: カナ<こんにちは。>", out)
        self.assertIn("g2 x1.120 kana: カナ<元気？>", out)

    def test_sudachi_patch_shows_both_kana_and_exits_zero(self):
        rc, out, _ = self._run(["乱高下です。"])
        self.assertEqual(rc, 0, out)
        self.assertIn("SUDACHI_PATCHED カナ<乱高下です。> → カナ<らんこうげです。>", out)

    def test_leftover_letters_and_symbols_exit_one(self):
        rc, out, _ = self._run(["lsdと%です。"])
        self.assertEqual(rc, 1)
        self.assertIn('READ?:ALPHA "lsd" @0', out)
        self.assertIn('READ?:SYMBOL "%"', out)

    def test_url_is_reported_as_protected_alpha(self):
        rc, out, _ = self._run(["--offline", "詳しくは https://example.com/a"])
        self.assertEqual(rc, 1)
        self.assertIn("(URL・パス等)", out)

    def test_digits_alone_are_only_a_note(self):
        rc, out, _ = self._run(["--offline", "札は2枚です。"])
        self.assertEqual(rc, 0, out)
        self.assertIn("READ?:DIGIT", out)

    def test_offline_never_connects(self):
        boom = mock.Mock(side_effect=AssertionError("no HTTP when offline"))
        rc, out, _ = self._run(["--offline", "こんにちは。"], post=boom, get=boom)
        self.assertEqual(rc, 0, out)
        self.assertIn("endpoint: offline", out)
        self.assertIn("kana: -", out)
        boom.assert_not_called()

    def test_unreachable_prints_report_then_exits_three(self):
        def down(url, timeout):
            raise speech.SpeechError("down")

        rc, out, err = self._run(["毎分90回転です。"], get=down)
        self.assertEqual(rc, 3)
        self.assertIn("まいふんきゅうじゅっかいてんです。", out)
        self.assertIn("接続できません", err)

    def test_query_failure_is_reported(self):
        def fail(url, data, timeout):
            raise speech.SpeechError("HTTP 500")

        rc, out, _ = self._run(["こんにちは。"], post=fail)
        self.assertEqual(rc, 1)
        self.assertIn("QUERY_FAILED HTTP 500", out)

    def test_input_errors_exit_two(self):
        text = self.root / "in.txt"
        text.write_text("こんにちは。", encoding="utf-8")
        broken = self.root / "broken.json"
        broken.write_text("{", encoding="utf-8")
        for argv in (
            [],
            ["こんにちは", "-f", str(text)],
            ["-f", str(self.root / "missing.txt")],
            ["--json-script", str(broken)],
        ):
            with self.subTest(argv=argv):
                rc, _, err = self._run(["--offline", *argv])
                self.assertEqual(rc, 2, err)
                self.assertIn("docich: エラー", err)

    def test_file_input_is_one_entry_per_nonblank_line(self):
        text = self.root / "in.txt"
        text.write_text("一行目。\n\n二行目。\n", encoding="utf-8")
        rc, out, _ = self._run(["--offline", "--json", "-f", str(text)])
        self.assertEqual(rc, 0, out)
        data = json.loads(out)
        self.assertEqual([line["text"] for line in data["lines"]], ["一行目。", "二行目。"])
        self.assertEqual(data["summary"], {"lines": 2, "warnings": 0, "errors": 0})
        self.assertIsNone(data["endpoint"])
        self.assertTrue(data["offline"])

    def test_json_script_flags_mismatched_tts(self):
        script = self.root / "script.json"
        script.write_text(
            json.dumps({"lines": [{"text": "一つ。二つ。", "tts_text": "ひとつ。"}]}),
            encoding="utf-8",
        )
        rc, out, _ = self._run(["--offline", "--json", "--json-script", str(script)])
        self.assertEqual(rc, 1)
        line = json.loads(out)["lines"][0]
        self.assertEqual(line["normalized"], "一つ。二つ。")
        self.assertEqual(line["warnings"][0]["code"], "TTS_MISMATCH")
        self.assertEqual(line["warnings"][0]["detail"], "count_mismatch")
