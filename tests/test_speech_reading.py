"""Unit tests for docich.speech_reading — VOICEVOX reading normalization.

The module rewrites synthesis text only; subtitle/CC text is untouched.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich import speech, speech_reading  # noqa: E402


def norm(text: str, **kwargs) -> str:
    return speech_reading.normalize_for_speech(text, **kwargs)


class TestFudaCompounds(unittest.TestCase):
    """切り札/手札 etc. and card-context verbs -> ふだ."""

    def test_kirifuda_wo_tsukau(self):
        self.assertEqual(norm("切り札を使う。"), "きりふだを使う。")

    def test_fuda_wo_ichi_mai_kau(self):
        self.assertEqual(norm("札を1枚買う。"), "ふだを1枚買う。")

    def test_fuda_ga_tarinnai(self):
        self.assertEqual(norm("札が足りない。"), "ふだが足りない。")

    def test_tefuda_yamafuda_nahuda(self):
        self.assertEqual(
            norm("手札と山札と名札。"),
            "てふだとやまふだとなふだ。",
        )

    def test_hanafuda_tatefuda_nefuda(self):
        self.assertEqual(
            norm("花札、立て札、値札。"),
            "はなふだ、たてふだ、ねふだ。",
        )


class TestSatsuCompounds(unittest.TestCase):
    """Money/bid/gate compounds -> さつ."""

    def test_ichimanen_satsu_wo_dasu(self):
        self.assertEqual(norm("一万円札を出す。"), "一万円さつを出す。")

    def test_nyusatsu_and_rakusatsu(self):
        self.assertEqual(norm("入札する。落札した。"), "にゅうさつする。らくさつした。")

    def test_satsutaba(self):
        self.assertEqual(norm("札束を数える。"), "さつたばを数える。")

    def test_kai_satsu_ken_satsu_hassatsu(self):
        self.assertEqual(
            norm("改札、開札、検札、発札。"),
            "かいさつ、かいさつ、けんさつ、はつさつ。",
        )

    def test_shinsatsu_kyuusatsu_gisatsu_osatsu(self):
        self.assertEqual(
            norm("新札、旧札、偽札、お札。"),
            "しんさつ、きゅうさつ、ぎさつ、おさつ。",
        )

    def test_other_yen_amounts(self):
        self.assertEqual(
            norm("四千円札と十万札。"),
            "四千円さつと十万さつ。",
        )


class TestMixedFudaSatsu(unittest.TestCase):
    def test_both_in_one_sentence(self):
        self.assertEqual(
            norm("一万円札で切り札を買う。"),
            "一万円さつできりふだを買う。",
        )

    def test_counted_fuda_vs_money(self):
        self.assertEqual(
            norm("二十五枚の札と千円札。"),
            "二十五枚のふだと千円さつ。",
        )


class TestContextPatterns(unittest.TestCase):
    def test_satsu_verb_patterns(self):
        self.assertEqual(norm("札を数える。札を崩す。"), "さつを数える。さつを崩す。")

    def test_fuda_verb_patterns(self):
        self.assertEqual(
            norm("札を引く。札を温存する。札が残っている。"),
            "ふだを引く。ふだを温存する。ふだが残っている。",
        )

    def test_sapporo_is_protected(self):
        self.assertEqual(norm("札幌は雪が多い。"), "さっぽろは雪が多い。")


class TestContextLabelDefault(unittest.TestCase):
    """Standalone 札 with no local evidence follows context_label."""

    def test_hanjuku_label_reads_fuda(self):
        self.assertEqual(
            norm("札はあと2枚。", context_label="hanjuku_terminal"),
            "ふだはあと2枚。",
        )

    def test_trading_label_reads_satsu(self):
        self.assertEqual(
            norm("札はあと2枚。", context_label="crypto_paper"),
            "さつはあと2枚。",
        )

    def test_no_label_leaves_kanji(self):
        self.assertEqual(norm("札はあと2枚。"), "札はあと2枚。")

    def test_unrelated_label_leaves_kanji(self):
        self.assertEqual(
            norm("札はあと2枚。", context_label="comment"),
            "札はあと2枚。",
        )

    def test_label_does_not_override_local_evidence(self):
        # Even in a card context, 円札 stays さつ.
        self.assertEqual(
            norm("千円札を出す。", context_label="hanjuku_terminal"),
            "千円さつを出す。",
        )


class TestHomophonePhrases(unittest.TestCase):
    def test_unambiguous_phrases(self):
        self.assertEqual(
            norm("一日中と一日も。人間と時間。"),
            "いちにちじゅうといちにちも。にんげんとじかん。",
        )

    def test_umaiku_and_umaku(self):
        self.assertEqual(norm("上手い。上手くいく。"), "うまい。うまくいく。")

    def test_shitaute_exemption(self):
        self.assertEqual(norm("下手なプレイ。"), "へたなプレイ。")
        self.assertEqual(norm("下手人は誰だ。"), "下手人は誰だ。")

    def test_ichi_nichi_juu_is_the_standard_reading(self):
        # docich#6103: the standard reading is いちにちじゅう (連濁).
        self.assertEqual(norm("一日中遊んだ。"), "いちにちじゅう遊んだ。")

    def test_kara_and_kuu_idioms_are_not_sora(self):
        # docich#6103: 空になる/空にする/空を切る are から/くう.
        self.assertEqual(norm("城が空になる。"), "城が空になる。")
        self.assertEqual(norm("手持ちを空にする。"), "手持ちを空にする。")
        self.assertEqual(norm("空を切る。"), "空を切る。")
        self.assertEqual(norm("空を見上げる。"), "そらを見上げる。")
        self.assertEqual(norm("夜空を見上げる。"), "夜空を見上げる。")

    def test_o_tonage_nai_is_not_dai_ninki(self):
        # docich#6103: 大人気ない/なく is おとなげない.
        self.assertEqual(norm("大人気ない。"), "大人気ない。")
        self.assertEqual(norm("大人気なく。"), "大人気なく。")
        self.assertEqual(norm("大人気の店。"), "だいにんきの店。")

    def test_shitate_and_shimote_are_not_heta(self):
        # docich#6103: したて/しもて readings keep their kanji.
        self.assertEqual(norm("下手に出る。"), "下手に出る。")
        self.assertEqual(norm("下手に回る。"), "下手に回る。")
        self.assertEqual(norm("下手投げ。"), "下手投げ。")
        self.assertEqual(norm("川の下手。"), "川の下手。")
        self.assertEqual(norm("下手くそ。"), "へたくそ。")
    def test_o_tonage_nai_inflections_are_not_dai_ninki(self):
        # docich#6129: the negative inflections stay おとなげない.
        for source in ("大人気なかった。", "大人気なければ。", "大人気なかろう。", "大人気なさ。"):
            self.assertEqual(norm(source), source)
        self.assertEqual(norm("大人気の店。"), "だいにんきの店。")

    def test_shimote_place_noun_keeps_its_reading(self):
        # docich#6129: 川の下手で / 舞台の下手だ・です is the place noun.
        for source in ("川の下手で釣る。", "舞台の下手です。", "舞台の下手だ。"):
            self.assertEqual(norm(source), source)
        self.assertEqual(norm("料理の下手な人。"), "料理のへたな人。")

    def test_getemono_and_shitate_compounds_keep_their_reading(self):
        # docich#6129: 下手物 (げてもの) / 下手出し・下手ひねり / 下手寄り.
        for source in ("下手物を買う。", "下手出し投げ。", "下手ひねり。", "下手寄り。"):
            self.assertEqual(norm(source), source)

    def test_kara_ni_passive_and_potential_are_not_sora(self):
        # docich#6129: 空にされる / 空にできる / 空にせよ are から.
        for source in ("城が空にされた。", "空にできる。", "空にせよ。"):
            self.assertEqual(norm(source), source)
        self.assertEqual(norm("空に浮かぶ。"), "そらに浮かぶ。")
    def test_soba_kawase(self):
        self.assertEqual(norm("為替と相場。"), "かわせとそうば。")

    def test_ambiguous_bare_forms_untouched(self):
        # Bare 一日/人気/辛い/市場/空/間/角 are left for VOICEVOX.
        self.assertEqual(
            norm("一日、人気、辛い、空、角。"),
            "一日、人気、辛い、空、角。",
        )


class TestDictionaryMerge(unittest.TestCase):
    def test_builtin_beat_nothing_and_files_override_builtins(self):
        pairs = [("切り札", "きりフダ")]
        self.assertEqual(
            norm("切り札と手札。", replacements=pairs),
            "きりフダとてふだ。",
        )

    def test_merge_replacement_pairs_first_wins_and_sorts(self):
        merged = speech_reading.merge_replacement_pairs(
            [("地政学的", "A"), ("地政学", "B")],
            [("地政学的", "C")],
        )
        self.assertEqual(merged[0], ("地政学的", "A"))
        self.assertEqual(dict(merged)["地政学"], "B")
        # Longer key must come first.
        self.assertLess(merged.index(("地政学的", "A")), merged.index(("地政学", "B")))

    def test_load_replacement_pairs_tab_format(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "dict.txt"
            path.write_text(
                "# comment\n安定性\tあんていせい\n\n半熟英雄\t半熟ヒーロー\n",
                encoding="utf-8",
            )
            self.assertEqual(
                speech_reading.load_replacement_pairs(path),
                [("安定性", "あんていせい"), ("半熟英雄", "半熟ヒーロー")],
            )
            self.assertEqual(speech_reading.load_replacement_pairs(None), [])


class TestResolverHook(unittest.TestCase):
    def test_resolver_only_called_for_unresolved(self):
        calls = []

        def resolver(window: str, label):
            calls.append(window)
            return "ふだ"

        out = norm("札を出す。札は不明。", context_label=None, resolver=resolver)
        # 札を出す resolves locally; only 札は不明 reaches the resolver.
        self.assertEqual(out, "ふだを出す。ふだは不明。")
        self.assertEqual(len(calls), 1)

    def test_resolver_none_leaves_unresolved(self):
        self.assertEqual(norm("札は不明。"), "札は不明。")


class TestSpeechIntegration(unittest.TestCase):
    def test_sanitize_text_applies_normalization(self):
        self.assertEqual(
            speech.sanitize_text("切り札を使う。", [], context_label="hanjuku"),
            "きりふだを使う。",
        )

    def test_sanitize_text_keeps_hanjuku_title_rule(self):
        self.assertEqual(
            speech.sanitize_text("半熟英雄の話。", []),
            "半熟ヒーローの話。",
        )
        self.assertIn("半熟英雄", "半熟英雄の話。")

    def test_soviet_dictionary_still_applies(self):
        pairs = [("地政学的", "ちせいがくてき")]
        self.assertEqual(
            speech.sanitize_text("地政学的な話。", pairs),
            "ちせいがくてきな話。",
        )

    def test_context_label_from_env(self):
        cfg = speech.SpeechConfig.from_env(env={"SAY_CONTEXT_LABEL": "hanjuku_terminal"})
        self.assertEqual(cfg.context_label, "hanjuku_terminal")
        cfg2 = speech.SpeechConfig.from_env(env={})
        self.assertEqual(cfg2.context_label, "")

    def test_both_dictionaries_merge_with_local_priority(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sub = root / "games/soviet_now/config/voicevox_word_replace.txt"
            sub.parent.mkdir(parents=True)
            sub.write_text("地政学的\tちせいがくてき\n共通語\tそりゃく\n", encoding="utf-8")
            local = root / "config/voicevox_word_replace.txt"
            local.parent.mkdir(parents=True)
            local.write_text("地政学的\tローカル\n", encoding="utf-8")
            cfg = speech.SpeechConfig.from_env(
                repo_root=root,
                env={"VOICEVOX_WORD_REPLACE_FILE": str(sub)},
            )
            self.assertEqual(cfg.word_replace_file, local)
            self.assertEqual(cfg.word_replace_fallback_file, sub.resolve())
            text = "地政学的と共通語。"
            self.assertEqual(
                speech.normalized_speech_text(text, cfg),
                "ローカルとそりゃく。",
            )

    def test_docich_dictionary_file_exists_and_is_valid(self):
        path = ROOT / "config" / "voicevox_word_replace.txt"
        self.assertTrue(path.is_file())
        pairs = speech_reading.load_replacement_pairs(path)
        self.assertIn(("半熟英雄", "半熟ヒーロー"), pairs)


class TestShowNormalizedCli(unittest.TestCase):
    def test_show_normalized_prints_text_without_synthesizing(self):
        from docich import cli
        import io
        from contextlib import redirect_stdout

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            toml = root / "docich.toml"
            toml.write_text("", encoding="utf-8")
            text = root / "in.txt"
            text.write_text("切り札を使う。", encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                rc = cli.main([
                    "--config", str(toml), "voicevox", "synth",
                    "-f", str(text), "--show-normalized",
                ])
            self.assertEqual(rc, 0)
            self.assertIn("きりふだを使う。", out.getvalue())



class TestReadingRulesKeepExistingInputs(unittest.TestCase):
    """Fixed inputs of the older tests read the same with the new layers on."""

    INPUTS = (
        "切り札を使う。", "札を1枚買う。", "札が足りない。", "手札と山札と名札。",
        "花札、立て札、値札。", "一万円札を出す。", "入札する。落札した。", "札束を数える。",
        "改札、開札、検札、発札。", "新札、旧札、偽札、お札。", "四千円札と十万札。",
        "一万円札で切り札を買う。", "二十五枚の札と千円札。", "札を数える。札を崩す。",
        "札はあと2枚。", "一日中と一日も。人間と時間。", "上手い。上手くいく。",
        "下手なプレイ。", "為替と相場。", "一日、人気、辛い、空、角。", "切り札と手札。",
        "地政学的な話です。", "こんにちは。世界。\n次です。", "あ、い、う、え、お。",
        "半熟ヒーロー ああ、世界よ半熟なれ…!!。英雄の活躍です。", "続く縮む", "テストです",
        "長い。テキスト。",
    )

    def test_same_output_with_and_without_rules(self):
        for source in self.INPUTS:
            for label in (None, "hanjuku_terminal", "crypto_paper"):
                with self.subTest(source=source, label=label):
                    self.assertEqual(
                        norm(source, context_label=label),
                        norm(source, context_label=label, reading_rules=False),
                    )


class TestAsciiCasefold(unittest.TestCase):
    PAIRS = [("NetHack", "ネットハック"), ("AI", "エーアイ")]

    def test_any_case_matches(self):
        self.assertEqual(
            norm("nethackとNETHACKとNetHack。", replacements=self.PAIRS),
            "ネットハックとネットハックとネットハック。",
        )

    def test_needs_word_boundaries(self):
        self.assertEqual(norm("mailとaiと。", replacements=self.PAIRS), "mailとエーアイと。")

    def test_exact_case_substring_replacement_is_unchanged(self):
        # Layer (a) still replaces inside words, as before; (a') never does.
        self.assertEqual(norm("zzAIzz", replacements=self.PAIRS), "zzエーアイzz")
        self.assertEqual(norm("Mail", replacements=self.PAIRS), "Mail")

    def test_backslash_in_reading_is_literal(self):
        self.assertEqual(norm("abc", replacements=[("ABC", "\\1")]), "\\1")


class TestSymbolRules(unittest.TestCase):
    def check(self, cases):
        for source, expected in cases:
            with self.subTest(source=source):
                self.assertEqual(norm(source), expected)

    def test_quotes_and_ellipses_become_pauses(self):
        self.check((
            ("彼は「はい」と言った。", "彼は、はい、と言った。"),
            ("「はい」。", "はい。"),
            ("そうか……", "そうか"),
            ("「そうか……」", "そうか"),
            ("えっと...それは", "えっと、それは"),
            ("あ、、い", "あ、い"),
            ("【速報】です。", "速報、です。"),
            ("『本』\n「次」", "本\n次"),
        ))

    def test_ellipsis_before_exclamation_is_kept(self):
        self.check((("なれ…!!。", "なれ…!!。"), ("えっ……？", "えっ……？")))

    def test_math_symbols(self):
        self.check((
            ("1＋2＝3", "1たす2イコール3"),
            ("5−3", "5ひく3"),
            ("2×3", "2かける3"),
            ("6÷2", "6わる2"),
            ("1 = 1", "1イコール1"),
            ("1+です", "1プラスです"),
        ))

    def test_non_math_use_is_untouched(self):
        for source in ("key=value", "C++", "C#", "10-12", "×印"):
            with self.subTest(source=source):
                self.assertEqual(norm(source), source)


class TestNumberRules(unittest.TestCase):
    def test_every_table_row(self):
        for _pattern, _builder, source, expected in speech_reading._NUMBER_RULES:
            with self.subTest(source=source):
                self.assertEqual(norm(source), expected)

    def test_more_readings(self):
        for source, expected in (
            ("1回転", "いっかいてん"),
            ("600回転", "ろっぴゃっかいてん"),
            ("１２センチ", "じゅうにセンチ"),
            ("1センチ", "いっセンチ"),
            ("10センチ", "じゅっセンチ"),
            ("6センチ", "ろくセンチ"),
            ("6.5倍", "ろくてんごばい"),
            ("100.5倍", "ひゃくてんごばい"),
            ("約3分の1です", "約さんぶんのいちです"),
        ):
            with self.subTest(source=source):
                self.assertEqual(norm(source), expected)

    def test_unlisted_or_ambiguous_numbers_are_untouched(self):
        for source in (
            "90度", "2枚", "1枚", "3年2組", "1,000回転", "10000回転", "12.5センチ",
            "-3センチ", "平均0.5", "平均10", "v1.2.3", "1.5.2倍", "12:30",
            "2026/12/11", "3/4", "https://x.y/100回転", "HTTPS://x.y/100回転",
        ):
            with self.subTest(source=source):
                self.assertEqual(norm(source), source)

    def test_int_to_kana_boundaries(self):
        for number, expected in (
            (0, "ゼロ"), (10, "じゅう"), (100, "ひゃく"), (300, "さんびゃく"),
            (600, "ろっぴゃく"), (800, "はっぴゃく"), (1000, "せん"), (3000, "さんぜん"),
            (8000, "はっせん"), (9999, "きゅうせんきゅうひゃくきゅうじゅうきゅう"),
            (10000, None),
        ):
            with self.subTest(number=number):
                self.assertEqual(speech_reading._int_to_kana(number), expected)


class TestSingleLetterRule(unittest.TestCase):
    def test_lone_letters_are_spelled(self):
        for source, expected in (
            ("Dレンジ", "ディーレンジ"),
            ("dレンジ", "ディーレンジ"),
            ("Ｄレンジ", "ディーレンジ"),
            ("Tシャツ", "ティーシャツ"),
            ("ギアをRに", "ギアをアールに"),
        ):
            with self.subTest(source=source):
                self.assertEqual(norm(source), expected)

    def test_english_words_and_ids_are_untouched(self):
        for source in (
            "this is a pen", "lsd", "3x3", "I'm", "I’m", "e1e0bc8b52", "~/a/b.txt",
            "user@example.com", "www.example.com/a",
        ):
            with self.subTest(source=source):
                self.assertEqual(norm(source), source)

    def test_laughing_w_is_not_spelled_out(self):
        for source in ("草w", "それなｗ。", "草w！", "それw そうだね", "草W"):
            with self.subTest(source=source):
                self.assertEqual(norm(source), source)
        self.assertEqual(norm("W杯"), "ダブリュー杯")

    def test_private_use_input_is_left_alone(self):
        source = "\ue000Dレンジ「」"
        self.assertEqual(speech_reading.apply_reading_rules(source), source)


class TestReadingRulesSwitch(unittest.TestCase):
    SOURCE = "「nethack」を毎分90回転でDレンジ……"

    def test_off_disables_both_new_layers(self):
        pairs = [("NetHack", "ネットハック")]
        self.assertEqual(
            norm(self.SOURCE, replacements=pairs, reading_rules=False), self.SOURCE
        )
        self.assertEqual(
            norm(self.SOURCE, replacements=pairs),
            "ネットハック、をまいふんきゅうじゅっかいてんでディーレンジ",
        )

    def test_env_switch_reaches_the_synthesis_text(self):
        self.assertTrue(speech.SpeechConfig.from_env(env={}).reading_rules)
        cfg = speech.SpeechConfig.from_env(env={"VOICEVOX_READING_RULES": "0"})
        self.assertFalse(cfg.reading_rules)
        self.assertEqual(speech.normalized_speech_text(self.SOURCE, cfg), self.SOURCE)

if __name__ == "__main__":
    unittest.main()
