"""On-demand Hanjuku reference facts for viewer-comment prompts."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.comment import hanjuku_glossary as glossary  # noqa: E402


def test_ugokazaru_memo_carries_the_owner_confirmed_powerless_melee_facts():
    memo = glossary.build_memo("viewer: ウゴカザルって何？")
    assert memo.startswith(glossary.HEADING)
    for needle in ("HP120", "なぐれっ！", "かきむしれ！", "威力0", "効果なし", "無力枠",
                   "たまごにもどれ", "卵を温存して白兵で対処"):
        assert needle in memo, needle
    assert len(memo) <= glossary.MAX_CHARS


def test_reference_defined_monsters_and_cards_are_generated_without_invented_effects():
    memo = glossary.build_memo(
        "viewer: ゾンビ あけまつ しろまどうし エッグマン ダークエルフ バルーンフィンチ バルムンク")
    assert len(memo) <= glossary.MAX_CHARS
    # The overall cap intentionally keeps only the first facts.  The prompt
    # fields are single-line shell substitutions, so facts are concatenated
    # without raw newlines and the memo itself stays bounded.
    assert "\n" not in memo
    assert memo.endswith("。")

    dark_elf = glossary.fact_memo("ダークエルフ", "monster")
    assert "HP240" in dark_elf and "ひとだまくん" in dark_elf and "即死" in dark_elf
    balloon = glossary.fact_memo("バルーンフィンチ", "monster")
    assert "ふくらむ" in balloon and "HP回復" in balloon
    assert "シャウト" in balloon and "HP半減" not in balloon  # not structured in the reference tables
    card = glossary.fact_memo("バルムンク", "card")
    assert "将軍16" in card and "エッグモンスター255" in card and "ボス250" in card
    assert "エッグモンスター即死" in card


def test_short_or_everyday_names_are_not_extracted_as_game_terms():
    assert glossary.build_memo("viewer: 今日のご飯はボルシチ") == ""
    assert glossary.build_memo("viewer: デスノート見た") == ""
    assert glossary.build_memo("viewer: ハリケーン怖い") == ""
    # ゾンビ is the owner-requested exception despite being a familiar creature word.
    assert "ゾンビ" in glossary.build_memo("viewer: ゾンビって何？")


def test_live_panel_names_are_part_of_the_extraction_input():
    memo = glossary.build_memo("viewer: これ何？",
                               state_names=["バルーンフィンチ", "ヒュドラ"])
    assert "バルーンフィンチ" in memo
    assert len(memo) <= glossary.MAX_CHARS


def test_nested_eggman_names_do_not_double_count_the_short_inner_name():
    mentions = glossary.extract_mentions("しんエッグマンとキングエッグマン")
    assert mentions == [("しんエッグマン", "monster"), ("キングエッグマン", "monster")]
