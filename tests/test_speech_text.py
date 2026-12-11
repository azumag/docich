"""Tests for docich.speech_text — display text vs. speech text (no real HTTP)."""

import io
import json
import os
import sys
import tempfile
import unittest
import urllib.parse
import wave
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import cli, speech, speech_text  # noqa: E402
from docich.speech_text import SpeechLine, pair_lines  # noqa: E402


def _wav_bytes() -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * 160)
    return buf.getvalue()


class TestSplit(unittest.TestCase):
    def test_splits_on_marks_and_newlines_keeping_marks(self):
        self.assertEqual(
            speech_text.split_terminal_sentences("一。二？三！四?五!\n六\n\n"),
            ["一。", "二？", "三！", "四?", "五!", "六"],
        )

    def test_closing_bracket_stays_with_its_sentence(self):
        self.assertEqual(
            speech_text.split_terminal_sentences("「行こう。」と言った。"),
            ["「行こう。」", "と言った。"],
        )

    def test_empty_and_bare_marks_are_dropped(self):
        self.assertEqual(speech_text.split_terminal_sentences("。\n  \n！"), [])


class TestPairLines(unittest.TestCase):
    def test_aligned(self):
        result = pair_lines(SpeechLine("今日は晴れ。行く？", "きょうは晴れ。いく？"))
        self.assertEqual(result.pairs, [("今日は晴れ。", "きょうは晴れ。"), ("行く？", "いく？")])
        self.assertTrue(result.aligned)
        self.assertEqual(result.reason, "")

    def test_no_tts(self):
        for tts in (None, "", "  "):
            with self.subTest(tts=tts):
                result = pair_lines(SpeechLine("一。二。", tts))
                self.assertEqual(result.pairs, [("一。", "一。"), ("二。", "二。")])
                self.assertTrue(result.aligned)
                self.assertEqual(result.reason, "no_tts")

    def test_mismatch_reads_the_display_text(self):
        cases = (
            ("一つ。二つ。", "ひとつ。", "count_mismatch"),
            ("本当？", "ほんとう。", "terminal_mismatch"),
            ("今日はとても良い天気ですね。", "ね。", "length_ratio"),
            ("木。", "これは全く別の長い長い内容です。", "length_ratio"),
        )
        for text, tts, reason in cases:
            with self.subTest(reason=reason, text=text):
                result = pair_lines(SpeechLine(text, tts))
                self.assertFalse(result.aligned)
                self.assertEqual(result.reason, reason)
                self.assertEqual(
                    result.pairs,
                    [(s, s) for s in speech_text.split_terminal_sentences(text)],
                )

    def test_align_returns_none_on_count_difference(self):
        self.assertIsNone(speech_text.align_display_to_speech("一。二。", "一。"))


class TmpCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.queries: list[str] = []
        self.fail_on: str | None = None

        def fake_post(url, data, timeout):
            if "/audio_query" in url:
                text = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["text"][0]
                if self.fail_on and self.fail_on in text:
                    raise speech.SpeechError("boom")
                self.queries.append(text)
                return json.dumps({"accent_phrases": []}).encode()
            return _wav_bytes()

        for patcher in (
            mock.patch.object(speech, "_http_post_bytes", side_effect=fake_post),
            mock.patch.object(speech, "_http_get_bytes", return_value=b'"1"'),
            mock.patch.object(
                speech.urllib.request, "urlopen",
                side_effect=AssertionError("real HTTP forbidden"),
            ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)


class TestRenderLinePlaylist(TmpCase):
    def setUp(self):
        super().setUp()
        self.cfg = speech.SpeechConfig(urls=("http://voicevox.invalid",), sudachi_fix=False)
        self.out = self.root / "out"

    def test_playlist_and_captions_line_up(self):
        lines = [
            SpeechLine("乱高下だ。本当？", "らんこうげだ。ほんとう？"),
            SpeechLine("次の\\n行です。"),
        ]
        playlist, captions, results = speech_text.render_line_playlist(lines, self.out, self.cfg)
        wavs = playlist.read_text(encoding="utf-8").splitlines()
        shown = captions.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(wavs), len(shown))
        self.assertTrue(all(Path(w).is_file() for w in wavs))
        # captions keep the display spelling; VOICEVOX gets the speech spelling
        self.assertEqual(shown, ["乱高下だ。", "本当？", "次の", "行です。"])
        self.assertEqual(self.queries, ["らんこうげだ。", "ほんとう？", "次の。", "行です。"])
        self.assertTrue(all(r.aligned for r in results))

    def test_captions_are_not_reading_normalized(self):
        _, captions, _ = speech_text.render_line_playlist(
            [SpeechLine("「Dレンジ」です。")], self.out, self.cfg
        )
        self.assertEqual(captions.read_text(encoding="utf-8"), "「Dレンジ」です。\n")
        self.assertEqual(self.queries, ["ディーレンジ、です。"])

    def test_mismatch_is_logged_and_display_text_is_spoken(self):
        cfg = speech.SpeechConfig(
            urls=self.cfg.urls, sudachi_fix=False,
            state_file=self.root / "state" / "voicevox_endpoints.json",
        )
        _, _, results = speech_text.render_line_playlist(
            [SpeechLine("一つ。二つ。", "ひとつ。")], self.out, cfg
        )
        self.assertFalse(results[0].aligned)
        self.assertEqual(self.queries, ["一つ。", "二つ。"])
        log = (self.root / "state" / speech_text.TEXT_LOG_NAME).read_text(encoding="utf-8")
        self.assertIn("TTS-MISMATCH count_mismatch line=1", log)

    def test_failure_leaves_no_partial_output(self):
        self.fail_on = "二つ"
        with self.assertRaises(speech.SpeechError):
            speech_text.render_line_playlist([SpeechLine("一つ。二つ。")], self.out, self.cfg)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_empty_input_raises(self):
        with self.assertRaises(speech.SpeechError):
            speech_text.render_line_playlist([SpeechLine("。")], self.out, self.cfg)


class TestLoadSpeechLines(TmpCase):
    def _write(self, data) -> Path:
        path = self.root / "script.json"
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def test_three_shapes(self):
        line = {"text": "一。", "tts_text": "いち。"}
        for data in ([line], {"lines": [line]}, {"scenes": [{"lines": [line]}]}):
            with self.subTest(data=data):
                self.assertEqual(
                    speech_text.load_speech_lines(self._write(data)),
                    [SpeechLine("一。", "いち。")],
                )

    def test_invalid_scripts_raise(self):
        for data in ({}, [], ["text"], [{"tts_text": "x"}], [{"text": "a", "tts_text": 1}],
                     {"scenes": [{}]}):
            with self.subTest(data=data), self.assertRaises(speech.SpeechError):
                speech_text.load_speech_lines(self._write(data))
        broken = self.root / "broken.json"
        broken.write_text("{", encoding="utf-8")
        with self.assertRaises(speech.SpeechError):
            speech_text.load_speech_lines(broken)


class TestSynthLinesJsonCli(TmpCase):
    def _run(self, argv):
        toml = self.root / "docich.toml"
        toml.write_text("", encoding="utf-8")
        env = {
            "VOICEVOX_URLS": "http://voicevox.invalid",
            "VOICEVOX_STATE_FILE": str(self.root / "state" / "voicevox_endpoints.json"),
            "VOICEVOX_SUDACHI_FIX": "0",
        }
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env, clear=True), \
             mock.patch.object(cli, "_repo_root", return_value=self.root), \
             redirect_stdout(out), redirect_stderr(err):
            rc = cli.main(["--config", str(toml), "voicevox", "synth", *argv])
        return rc, out.getvalue(), err.getvalue()

    def test_writes_playlist_and_captions(self):
        script = self.root / "script.json"
        script.write_text(json.dumps([{"text": "一。二。"}]), encoding="utf-8")
        target = self.root / "playlist"
        rc, _, err = self._run(["--lines-json", str(script), "--playlist-dir", str(target)])
        self.assertEqual(rc, 0, err)
        self.assertEqual(
            len((target / "playlist.txt").read_text(encoding="utf-8").splitlines()), 2
        )
        self.assertEqual((target / "captions.txt").read_text(encoding="utf-8"), "一。\n二。\n")

    def test_argument_errors_exit_two(self):
        for argv in (
            [],
            ["--lines-json", "x.json"],
            ["--lines-json", "x.json", "--playlist-dir", "d", "-o", "a.wav"],
            ["--playlist-dir", "d"],
        ):
            with self.subTest(argv=argv):
                rc, _, err = self._run(argv)
                self.assertEqual(rc, 2)
                self.assertIn("docich: エラー", err)


if __name__ == "__main__":
    unittest.main()
