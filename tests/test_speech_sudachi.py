"""Tests for Sudachi-based misreading patch (speech_sudachi + speech hook)."""
import io
import json
import sys
import tempfile
import types
import unittest
import urllib.parse
import wave
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import speech, speech_sudachi  # noqa: E402


def _wav_bytes(frames: int = 160) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\x00\x00" * frames)
    return buf.getvalue()


class _FakeToken:
    """Minimal stand-in for a Sudachi Morpheme."""

    def __init__(self, surface, reading, pos, begin, end):
        self._surface = surface
        self._reading = reading
        self._pos = pos
        self._begin = begin
        self._end = end

    def surface(self):
        return self._surface

    def reading_form(self):
        return self._reading

    def part_of_speech(self):
        return (self._pos,)

    def begin(self):
        return self._begin

    def end(self):
        return self._end


def _tokens_for_arakoudaka():
    # 乱高下が激しい相場です (SplitMode.C equivalent)
    return [
        _FakeToken("乱高下", "ランコウゲ", "名詞", 0, 3),
        _FakeToken("が", "ガ", "助詞", 3, 4),
        _FakeToken("激しい", "ハゲシイ", "形容詞", 4, 7),
        _FakeToken("相場", "ソウバ", "名詞", 7, 9),
        _FakeToken("です", "デス", "助動詞", 9, 11),
    ]


class TestPatchMisreadKanji(unittest.TestCase):
    def test_misread_kanji_replaced_others_kept(self):
        text = "乱高下が激しい相場です"
        # OpenJTalk misread 乱高下 as ランダカクダリ; the rest is correct.
        kana = "ランダカクダリガハゲシイソウバデス"
        with mock.patch.object(speech_sudachi, "_tokens", return_value=_tokens_for_arakoudaka()):
            patched = speech_sudachi.patch_misread_kanji(text, kana)
        self.assertEqual(patched, "らんこうげが激しい相場です")

    def test_matching_reading_returns_original(self):
        text = "乱高下が激しい相場です"
        kana = "ランコウゲガハゲシイソウバデス"
        with mock.patch.object(speech_sudachi, "_tokens", return_value=_tokens_for_arakoudaka()):
            patched = speech_sudachi.patch_misread_kanji(text, kana)
        self.assertIs(patched, text)

    def test_long_vowel_and_particle_wobble_no_patch(self):
        # Correct readings expressed with ー and ワ-for-は wobble must not
        # trigger a rewrite.
        tokens = [
            _FakeToken("今日", "キョウ", "名詞", 0, 2),
            _FakeToken("は", "ハ", "助詞", 2, 3),
            _FakeToken("いい", "イイ", "形容詞", 3, 5),
            _FakeToken("天気", "テンキ", "名詞", 5, 7),
            _FakeToken("です", "デス", "助動詞", 7, 9),
        ]
        text = "今日はいい天気です"
        # キョー (long mark), ワ for particle は, テー? keep テンキ as is.
        kana = "キョーワイーテンキデス"
        with mock.patch.object(speech_sudachi, "_tokens", return_value=tokens):
            patched = speech_sudachi.patch_misread_kanji(text, kana)
        self.assertIs(patched, text)

    def test_yotsugana_reading_variants_do_not_patch(self):
        # Sudachi often preserves ぢ/づ while OpenJTalk/VOICEVOX emits the
        # modern pronunciation じ/ず.  They are the same reading for this
        # comparison and must not look like a misreading.
        tokens = [
            _FakeToken("続く", "ツヅク", "動詞", 0, 2),
            _FakeToken("縮む", "チヂム", "動詞", 2, 4),
            _FakeToken("。", "", "補助記号", 4, 5),
        ]
        text = "続く縮む。"
        with mock.patch.object(speech_sudachi, "_tokens", return_value=tokens):
            patched = speech_sudachi.patch_misread_kanji(text, "ツズクチジム")
        self.assertIs(patched, text)

    def test_long_vowel_pairs_cover_the_remaining_vowel_rows(self):
        cases = [
            ("アア", "アー"), ("カア", "カー"),
            ("ウウ", "ウー"), ("フウ", "フー"), ("グウ", "グー"),
            ("ズウ", "ズー"), ("ブウ", "ブー"), ("プウ", "プー"),
            ("ムウ", "ムー"), ("ヌウ", "ヌー"), ("ルウ", "ルー"),
            ("キイ", "キー"), ("シイ", "シー"), ("チイ", "チー"),
            ("ニイ", "ニー"), ("ヒイ", "ヒー"), ("ミイ", "ミー"),
            ("リイ", "リー"),
        ]
        for spelled, long_mark in cases:
            with self.subTest(spelled=spelled):
                self.assertEqual(
                    speech_sudachi._normalize_kana(spelled),
                    speech_sudachi._normalize_kana(long_mark),
                )

    def test_digit_expansion_before_kanji_does_not_patch(self):
        tokens = [
            _FakeToken("2026", "2026", "名詞", 0, 4),
            _FakeToken("年", "ネン", "名詞", 4, 5),
            _FakeToken("の", "ノ", "助詞", 5, 6),
            _FakeToken("相場", "ソウバ", "名詞", 6, 8),
            _FakeToken("が", "ガ", "助詞", 8, 9),
            _FakeToken("動く", "ウゴク", "動詞", 9, 11),
        ]
        text = "2026年の相場が動く"
        kana = "ニセンニジュウロクネンノソウバガウゴク"
        with mock.patch.object(speech_sudachi, "_tokens", return_value=tokens):
            patched = speech_sudachi.patch_misread_kanji(text, kana)
        self.assertIs(patched, text)

    def test_ascii_word_expansion_before_kanji_does_not_patch(self):
        tokens = [
            # Reported edge shape: an ASCII-only reading token immediately
            # before kanji while VOICEVOX expands the letters into many kana.
            _FakeToken("Bitcoinの", "Bitcoin", "名詞", 0, 8),
            _FakeToken("価格", "カカク", "名詞", 8, 10),
            _FakeToken("が", "ガ", "助詞", 10, 11),
            _FakeToken("上がる", "アガル", "動詞", 11, 14),
        ]
        text = "Bitcoinの価格が上がる"
        # Unknown Latin tokens can be spelled out letter by letter, well beyond
        # the small six-mora resync window used for ordinary token boundaries.
        kana = "ビーアイティーシーオーアイエヌノカカクガアガル"
        with mock.patch.object(speech_sudachi, "_tokens", return_value=tokens):
            patched = speech_sudachi.patch_misread_kanji(text, kana)
        self.assertIs(patched, text)

    def test_wide_alnum_sync_prefers_candidate_confirmed_by_next_token(self):
        tokens = [
            _FakeToken("Garudamax", "Garudamax", "名詞", 0, 9),
            _FakeToken("が", "ガ", "助詞", 9, 10),
            _FakeToken("上がる", "アガル", "動詞", 10, 13),
        ]
        text = "Garudamaxが上がる"
        kana = "ガルーダマックスガアガル"
        with mock.patch.object(speech_sudachi, "_tokens", return_value=tokens):
            patched = speech_sudachi.patch_misread_kanji(text, kana)
        self.assertIs(patched, text)

    def test_wide_sync_keeps_kanji_when_next_token_is_misread(self):
        # #6219: BTC価格乱高下 — 価格 is read correctly but the following
        # 乱高下 is misread (ランダカクダリ), so next-token confirmation can
        # never succeed.  The correctly-read kanji must not be hiraganized.
        tokens = [
            _FakeToken("BTC", "BTC", "名詞", 0, 3),
            _FakeToken("価格", "カカク", "名詞", 3, 5),
            _FakeToken("乱高下", "ランコウゲ", "名詞", 5, 8),
        ]
        text = "BTC価格乱高下"
        kana = "ビーティーシーカカクランダカクダリ"
        with mock.patch.object(speech_sudachi, "_tokens", return_value=tokens):
            patched = speech_sudachi.patch_misread_kanji(text, kana)
        self.assertEqual(patched, "BTC価格らんこうげ")

    def test_wide_sync_confirms_across_interleaved_alnum(self):
        # #6219: BTC価格12345円 — a second alnum token sits between 価格 and
        # 円, so the next readable token's reading is ~18 mora past the
        # candidate end, beyond the ordinary 6-mora confirmation window.
        tokens = [
            _FakeToken("BTC", "BTC", "名詞", 0, 3),
            _FakeToken("価格", "カカク", "名詞", 3, 5),
            _FakeToken("12345", "12345", "名詞", 5, 10),
            _FakeToken("円", "エン", "名詞", 10, 11),
        ]
        text = "BTC価格12345円"
        kana = "ビーティーシーカカクイチマンニセンサンビャクヨンジューゴエン"
        with mock.patch.object(speech_sudachi, "_tokens", return_value=tokens):
            patched = speech_sudachi.patch_misread_kanji(text, kana)
        self.assertIs(patched, text)

    def test_wide_sync_next_misread_scan_starts_after_candidate(self):
        # #6284: BTC expands to kana containing シ before 価格. That leading
        # expansion must not veto the single correctly-read 価格 candidate when
        # the following 市 is itself misread as イチ.
        tokens = [
            _FakeToken("BTC", "BTC", "名詞", 0, 3),
            _FakeToken("価格", "カカク", "名詞", 3, 5),
            _FakeToken("市", "シ", "名詞", 5, 6),
        ]
        text = "BTC価格市"
        kana = "ビーティーシーカカクイチ"
        with mock.patch.object(speech_sudachi, "_tokens", return_value=tokens):
            patched = speech_sudachi.patch_misread_kanji(text, kana)
        self.assertEqual(patched, "BTC価格し")

    def test_crossed_alnum_resync_reaches_next_token_before_fallback(self):
        # #6284: after a misread, the next-token resync must use the widened
        # alnum window too. Here the correct 円 starts 19 mora into the kana;
        # the narrow 14-mora window misses it and the length fallback then
        # advances beyond it, incorrectly treating the correctly-read 円 as
        # another misread token.
        long_reading = "アイウエオカキクケコサシスセソタチツテト"
        tokens = [
            _FakeToken("一二三四五六七八九十", long_reading, "名詞", 0, 10),
            _FakeToken("12345", "12345", "名詞", 10, 15),
            _FakeToken("円", "エン", "名詞", 15, 16),
        ]
        text = "一二三四五六七八九十12345円"
        kana = "ラ" + "イチマンニセンサンビャクヨンジューゴ" + "エン"
        with mock.patch.object(speech_sudachi, "_tokens", return_value=tokens):
            patched = speech_sudachi.patch_misread_kanji(text, kana)
        self.assertEqual(patched, "あいうえおかきくけこさしすせそたちつてと12345円")

    def test_misread_after_long_ascii_does_not_patch_following_kanji(self):
        tokens = [
            _FakeToken("Bitcoin", "Bitcoin", "名詞", 0, 7),
            _FakeToken("乱高下", "ランコウゲ", "名詞", 7, 10),
            _FakeToken("相場", "ソウバ", "名詞", 10, 12),
        ]
        text = "Bitcoin乱高下相場"
        kana = "ビーアイティーシーオーアイエヌランダカクダリソウバ"
        with mock.patch.object(speech_sudachi, "_tokens", return_value=tokens):
            patched = speech_sudachi.patch_misread_kanji(text, kana)
        self.assertEqual(patched, "Bitcoinらんこうげ相場")

    def test_annotation_reading_does_not_hide_preceding_kanji_misread(self):
        tokens = [
            _FakeToken("ABCD", "ABCD", "名詞", 0, 4),
            _FakeToken("、", "", "補助記号", 4, 5),
            _FakeToken("乱高下", "ランコウゲ", "名詞", 5, 8),
            _FakeToken("（", "", "補助記号", 8, 9),
            _FakeToken("らんこうげ", "ランコウゲ", "名詞", 9, 14),
            _FakeToken("）", "", "補助記号", 14, 15),
            _FakeToken("です", "デス", "助動詞", 15, 17),
            _FakeToken("。", "", "補助記号", 17, 18),
        ]
        text = "ABCD、乱高下（らんこうげ）です。"
        kana = "エービーシーディーランダカクダリランコーゲデス"
        with mock.patch.object(speech_sudachi, "_tokens", return_value=tokens):
            patched = speech_sudachi.patch_misread_kanji(text, kana)
        self.assertEqual(patched, "ABCD、らんこうげ（らんこうげ）です。")

    def test_fallback_position_uses_raw_long_vowel_reading_length(self):
        tokens = [
            _FakeToken("乱高下", "ランコウゲ", "名詞", 0, 3),
            _FakeToken("相場", "ソウバ", "名詞", 3, 5),
            _FakeToken("決定", "ケッテイ", "名詞", 5, 7),
        ]
        text = "乱高下相場決定"
        kana = "ランダカクダリ" + "タ" * 11 + "ケッテイ"
        with mock.patch.object(speech_sudachi, "_tokens", return_value=tokens):
            patched = speech_sudachi.patch_misread_kanji(text, kana)
        self.assertEqual(patched, "らんこうげそうば決定")

    def test_sudachi_unavailable_is_noop(self):
        with mock.patch.object(speech_sudachi, "_tokens", return_value=[]):
            text = "乱高下が激しい相場です"
            self.assertIs(
                speech_sudachi.patch_misread_kanji(text, "ランダカクダリデス"), text
            )

    def test_empty_inputs_are_noop(self):
        self.assertEqual(speech_sudachi.patch_misread_kanji("", "カナ"), "")
        self.assertEqual(speech_sudachi.patch_misread_kanji("文", ""), "文")


class TestSpeechSudachiHook(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cfg = speech.SpeechConfig(urls=("http://voicevox.invalid",))

    def _run_synth(
        self, cfg, audio_query_responses, patch_result=None, text="テストです"
    ):
        calls = {"audio_query": 0, "synthesis": 0, "query_texts": []}

        def fake_post(url, data, timeout):
            if "/audio_query" in url:
                calls["audio_query"] += 1
                calls["query_texts"].append(
                    urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["text"][0]
                )
                item = audio_query_responses.pop(0)
                if isinstance(item, Exception):
                    raise item
                return json.dumps(item).encode()
            if "/synthesis" in url:
                calls["synthesis"] += 1
                return _wav_bytes()
            raise AssertionError(f"unexpected POST {url}")

        patches = [
            mock.patch.object(speech, "_http_post_bytes", side_effect=fake_post),
            mock.patch.object(speech, "_http_get_bytes", return_value=b"[]"),
        ]
        if patch_result is not None:
            patches.append(
                mock.patch.object(
                    speech.speech_sudachi,
                    "patch_misread_kanji",
                    return_value=patch_result,
                )
            )
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        out = self.root / "out.wav"
        speech.synthesize(text, out, cfg)
        self.assertTrue(out.is_file())
        return calls

    def test_no_kana_field_single_query(self):
        # Existing servers without a kana field must not re-query.
        calls = self._run_synth(
            self.cfg,
            [{"accent_phrases": [], "speedScale": 1.0}],
            patch_result="テストです",
        )
        self.assertEqual(calls["audio_query"], 1)

    def test_misread_triggers_single_requery_with_patched_text(self):
        q1 = {"kana": "テストデス", "accent_phrases": [], "speedScale": 1.0}
        q2 = {"kana": "テストデス", "accent_phrases": [], "speedScale": 1.0}
        calls = self._run_synth(
            self.cfg, [q1, q2], patch_result="てすとです"
        )
        self.assertEqual(calls["audio_query"], 2)
        self.assertEqual(calls["query_texts"], ["テストです。", "てすとです"])
        self.assertEqual(calls["synthesis"], 1)

    def test_yotsugana_matching_readings_do_not_requery(self):
        q1 = {"kana": "ツズクチジム", "accent_phrases": [], "speedScale": 1.0}
        tokens = [
            _FakeToken("続く", "ツヅク", "動詞", 0, 2),
            _FakeToken("縮む", "チヂム", "動詞", 2, 4),
            _FakeToken("。", "", "補助記号", 4, 5),
        ]
        with mock.patch.object(speech_sudachi, "_tokens", return_value=tokens):
            calls = self._run_synth(self.cfg, [q1], text="続く縮む")
        self.assertEqual(calls["audio_query"], 1)
        self.assertEqual(calls["query_texts"], ["続く縮む。"])

    def test_requery_failure_falls_back_to_first_query(self):
        q1 = {"kana": "テストデス", "accent_phrases": [], "speedScale": 1.0}
        calls = self._run_synth(
            self.cfg,
            [q1, speech.SpeechError("boom")],
            patch_result="てすとです",
        )
        self.assertEqual(calls["audio_query"], 2)
        self.assertEqual(calls["synthesis"], 1)

    def test_sudachi_fix_disabled_no_requery(self):
        cfg = speech.SpeechConfig(urls=self.cfg.urls, sudachi_fix=False)
        q1 = {"kana": "テストデス", "accent_phrases": [], "speedScale": 1.0}
        calls = self._run_synth(cfg, [q1], patch_result="てすとです")
        self.assertEqual(calls["audio_query"], 1)

    def test_env_flag_parsing(self):
        env = {"VOICEVOX_URLS": "http://x.invalid"}
        self.assertTrue(speech.SpeechConfig.from_env(env=env).sudachi_fix)
        env["VOICEVOX_SUDACHI_FIX"] = "0"
        self.assertFalse(speech.SpeechConfig.from_env(env=env).sudachi_fix)



class TestSudachiStatus(unittest.TestCase):
    def setUp(self):
        for name, value in (
            ("_tokenizer", None), ("_tokenizer_failed", False), ("_tokenizer_error", ""),
        ):
            patcher = mock.patch.object(speech_sudachi, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_not_loaded(self):
        self.assertEqual(speech_sudachi.status(load=False)["state"], "not_loaded")

    def test_ok(self):
        speech_sudachi._tokenizer = object()
        self.assertEqual(speech_sudachi.status()["state"], "ok")

    def test_missing_package(self):
        with mock.patch.dict(sys.modules, {"sudachipy": None}):
            result = speech_sudachi.status()
        self.assertEqual(result["state"], "missing")
        self.assertIn("Error", result["reason"])

    def test_init_failure(self):
        fake = types.ModuleType("sudachipy")

        def broken():
            raise RuntimeError("dictionary is corrupt")

        fake.Dictionary = broken
        fake.SplitMode = object()
        with mock.patch.dict(sys.modules, {"sudachipy": fake}):
            result = speech_sudachi.status()
        self.assertEqual(result["state"], "init_failed")
        self.assertEqual(result["reason"], "RuntimeError: dictionary is corrupt")


class TestSudachiLogs(unittest.TestCase):
    OK = {"state": "ok", "reason": "", "version": "sudachipy=1 dict=2"}
    MISSING = {"state": "missing", "reason": "ModuleNotFoundError: x", "version": ""}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.cfg = speech.SpeechConfig(
            urls=("http://voicevox.invalid",),
            state_file=self.root / "voicevox_endpoints.json",
        )
        self.chain = self.root / speech.CHAIN_LOG_NAME
        self.patches = self.root / speech.SUDACHI_LOG_NAME
        noted = mock.patch.object(speech, "_sudachi_status_noted", False)
        noted.start()
        self.addCleanup(noted.stop)

    def _note(self, status, now, cfg=None):
        speech._sudachi_status_noted = False  # every utterance is a new process
        with mock.patch.object(speech_sudachi, "status", return_value=status), \
             mock.patch.object(speech, "_now", return_value=now):
            speech._note_sudachi_status(cfg or self.cfg)

    def _chain_lines(self):
        if not self.chain.exists():
            return []
        return [
            line.split("] ", 1)[1]
            for line in self.chain.read_text(encoding="utf-8").splitlines()
        ]

    def test_logs_once_until_the_state_changes(self):
        self._note(self.OK, 1000.0)
        self._note(self.OK, 1000.0 + 7 * 3600)
        self.assertEqual(self._chain_lines(), ["SUDACHI ok sudachipy=1 dict=2"])
        self._note(self.MISSING, 40000.0)
        self.assertEqual(self._chain_lines()[-1], "SUDACHI missing ModuleNotFoundError: x")
        self.assertEqual(len(self._chain_lines()), 2)

    def test_broken_state_is_repeated_after_six_hours(self):
        self._note(self.MISSING, 1000.0)
        self._note(self.MISSING, 1000.0 + speech.SUDACHI_STATUS_RELOG_SEC - 1)
        self.assertEqual(len(self._chain_lines()), 1)
        self._note(self.MISSING, 1000.0 + speech.SUDACHI_STATUS_RELOG_SEC + 1)
        self.assertEqual(
            self._chain_lines()[-1], "SUDACHI still missing ModuleNotFoundError: x"
        )

    def test_corrupt_state_file_is_ignored(self):
        (self.root / speech.SUDACHI_STATE_NAME).write_text("[not json", encoding="utf-8")
        self._note(self.OK, 1000.0)
        self.assertEqual(len(self._chain_lines()), 1)

    def test_status_error_does_not_raise(self):
        with mock.patch.object(speech_sudachi, "status", side_effect=RuntimeError("x")), \
             redirect_stderr(io.StringIO()):
            self.assertEqual(speech._note_sudachi_status(self.cfg), {})

    def _synth(self, cfg, responses):
        def fake_post(url, data, timeout):
            if "/audio_query" in url:
                item = responses.pop(0)
                if isinstance(item, Exception):
                    raise item
                return json.dumps(item).encode()
            return _wav_bytes()

        with mock.patch.object(speech, "_http_post_bytes", side_effect=fake_post), \
             mock.patch.object(speech, "_http_get_bytes", return_value=b"[]"), \
             mock.patch.object(speech_sudachi, "status", return_value=self.OK), \
             mock.patch.object(
                 speech_sudachi, "patch_misread_kanji",
                 return_value="らんこうげが激しい。"):
            speech.synthesize("乱高下が激しい。", self.root / "out.wav", cfg)

    QUERY = {"kana": "ランダカクダリ", "accent_phrases": []}

    def test_applied_patch_goes_to_its_own_log(self):
        self._synth(self.cfg, [dict(self.QUERY), dict(self.QUERY)])
        log = self.patches.read_text(encoding="utf-8")
        self.assertIn("SUDACHI-PATCH requeried 乱高下→らんこうげ | 乱高下が激しい。", log)
        self.assertNotIn("SUDACHI-PATCH", self.chain.read_text(encoding="utf-8"))

    def test_failed_requery_is_logged(self):
        self._synth(self.cfg, [dict(self.QUERY), speech.SpeechError("boom")])
        self.assertIn("SUDACHI-PATCH requery_failed", self.patches.read_text(encoding="utf-8"))

    def test_switch_off_writes_nothing(self):
        self.assertFalse(
            speech.SpeechConfig.from_env(env={"VOICEVOX_SUDACHI_LOG": "0"}).sudachi_log
        )
        cfg = speech.SpeechConfig(
            urls=self.cfg.urls, state_file=self.cfg.state_file, sudachi_log=False
        )
        self._synth(cfg, [dict(self.QUERY), dict(self.QUERY)])
        self.assertFalse(self.patches.exists())
        self.assertFalse((self.root / speech.SUDACHI_STATE_NAME).exists())
        self.assertNotIn("SUDACHI", "".join(self._chain_lines()))

if __name__ == "__main__":
    unittest.main()
