"""docich-owned comment output guard / validation (#829 PR-3b): parity with the
legacy chain as production loads it, pinned by tests/fixtures/comment_guard_golden.json
(generated on Linux with DOCICH_BIN set, like the VM). No network, no secrets."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from docich.comment import guard  # noqa: E402
from docich.onair_text import sanitize_onair_text  # noqa: E402

GOLDEN = json.loads((ROOT / "tests/fixtures/comment_guard_golden.json").read_text(encoding="utf-8"))
CASES = GOLDEN["cases"]
IDS = [f"{i}:{c['input'][:18]!r}" for i, c in enumerate(CASES)]
ENV = {}  # COMMENT_MIN_JP_RATIO unset, as in the golden run


def test_golden_is_from_a_real_legacy_run():
    assert len(GOLDEN["provenance"]["soviet_now_commit"]) == 40
    assert len(CASES) >= 48


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_text_stages(case):
    text = case["input"]
    assert guard.strip_worknote_head(text) == case["_comment_strip_worknote_head"]
    assert guard.strip_reasoning_tags(text) == case["_comment_strip_reasoning_tags"]
    assert guard.strip_nonjapanese_head(text, ENV) == case["_comment_strip_nonjapanese_head"]
    assert sanitize_onair_text(text) == case["_sanitize_onair_text"]
    assert guard.guard_model_text(text) == case["_comment_guard_model_text"]
    assert guard.guard_japanese_text(text, ENV) == case["_comment_guard_japanese_text"]
    assert guard.clean_comment_talk(text, False) == case["_clean_comment_talk_0"]
    assert guard.clean_comment_talk(text, True) == case["_clean_comment_talk_1"]


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_predicates(case):
    text = case["input"]
    assert guard.contains_provider_error_text(text) == (case["_contains_provider_error_text"] == "0")
    assert guard.is_valid_comment_talk(text) == (case["_is_valid_comment_talk"] == "0")
    assert guard.is_valid_generation_candidate(text, ENV) == (case["_comment_is_valid_generation_candidate"] == "0")


def test_the_pinned_worknote_false_positive_is_kept_not_fixed():
    """ai-guard rejects a plain reply saying "確認しますね" in production; the port
    reproduces it. Fixing it is a separate, reviewed change."""
    case = next(c for c in CASES if "確認しますね" in c["input"] and c["input"].startswith("同志"))
    assert case["_comment_guard_japanese_text"] == ""
    assert guard.guard_japanese_text(case["input"], ENV) == ""
    assert not guard.is_valid_generation_candidate(case["input"], ENV)


def test_min_jp_ratio_is_still_tunable():
    text = "mostly english words here あ\n\n同志ボブ、こんにちは。"
    assert guard.strip_nonjapanese_head(text, {"COMMENT_MIN_JP_RATIO": "0.01"}) == text
    assert guard.strip_nonjapanese_head(text, {}) == "同志ボブ、こんにちは。"


def test_viewer_address_repair_matches_the_shell_policy():
    rows = [
        {"index": 1, "user": "太郎", "comment": "こんにちは"},
        {"index": 2, "user": "azumagbanjo", "comment": "花子が【レア】赤い星を獲得しました"},
    ]
    names = guard.viewer_names_from_rows(rows)
    assert "太郎" in names and "花子" in names
    text = "太郎さん、こんにちは。\n\n花子様、おめでとうございます。\n\n未知さん、変わりません。"
    repaired = guard.repair_viewer_addresses(text, names)
    assert repaired == (
        "同志太郎、こんにちは。\n\n同志花子、おめでとうございます。\n\n未知さん、変わりません。")
    assert guard.is_valid_comment_talk(
        "同志太郎、こんにちは。\n\n同志花子、おめでとうございます。")
    assert not guard.is_valid_comment_talk("未知さん、こんにちは。")


def test_auxiliary_blocks_are_ignored_for_candidate_validation():
    raw = (
        "同志あずまぐ、承知しました。改善課題として記録しておきます。\n\n"
        "===COMMENT_ADVICE===\n"
        "あずまぐ: コメント返しのクオリティを上げて issue 化してほしいとの依頼。\n"
        "===COMMENT_ADVICE===\n\n"
        "===CODEX_ADVICE===\n"
        "あずまぐ・syukuya3: 停止中・復旧時の状態共有を画面上で行う。\n"
        "===CODEX_ADVICE==="
    )
    body = guard.strip_auxiliary_blocks(raw)
    assert body == "同志あずまぐ、承知しました。改善課題として記録しておきます。"
    assert guard.is_valid_comment_talk(body)
    assert not guard.is_valid_comment_talk(raw)
    assert guard.is_valid_generation_candidate(raw)


def test_literal_escape_sequences_normalize_to_real_line_breaks():
    """リテラルの \\n / \\r\\n / \\\\n / \\t が実改行・空白へ正規化される。"""
    assert sanitize_onair_text("こんにちは\\nよろしくお願いします。") == \
        "こんにちは\nよろしくお願いします。"
    assert sanitize_onair_text("一行目\\r\\n二行目です。") == "一行目\n二行目です。"
    assert sanitize_onair_text("二重\\\\nテストです。") == "二重\nテストです。"
    assert sanitize_onair_text("タブ\\t区切りです。") == "タブ 区切りです。"
    assert "\\n" not in sanitize_onair_text("前\\n後\\tです。")

    assert guard.clean_comment_talk("こんにちは\\nよろしくお願いします。") == \
        "こんにちは\nよろしくお願いします。"
    assert guard.clean_comment_talk("一行目\\r\\n二行目です。") == "一行目\n二行目です。"
    assert "\\n" not in guard.clean_comment_talk("前\\n後")


def test_golden_regenerates_identically_on_this_linux_host():
    """CI (Ubuntu, submodule checked out): a fresh run of the legacy at the
    checked-out gitlink must equal the committed golden (provenance commit aside)."""
    sn = ROOT / "games/soviet_now"
    if not (sn / "eloop_lib.sh").is_file() or sys.platform != "linux":
        pytest.skip("needs the soviet_now checkout on Linux (GNU grep, like production)")
    out = Path(subprocess.check_output(["mktemp"], text=True).strip())
    subprocess.run([sys.executable, str(ROOT / "scripts/golden/comment_guard_golden.py"),
                    "--soviet-now", str(sn), "--out", str(out)], check=True, capture_output=True)
    fresh = json.loads(out.read_text(encoding="utf-8"))
    fresh["provenance"].pop("soviet_now_commit")
    pinned = json.loads(json.dumps(GOLDEN))
    pinned["provenance"].pop("soviet_now_commit")
    # Against the *checked-out* gitlink: a legacy change fails here until the port follows.
    assert fresh == pinned


def test_strip_auxiliary_blocks_requires_same_name_close():
    # docich#7714: a different marker inside an open block is malformed input,
    # not a close. Marker-aware pairing keeps the whole malformed region out of
    # the validated text instead of leaking the memo or re-opening mid-block.
    raw = (
        "同志、承知しました。\n"
        "===ADVICE===\n"
        "内部メモ: 戦略を保存する。\n"
        "===COMMENT_ADVICE===\n"
        "内部メモ2: 返答を直す。\n"
        "===ADVICE==="
    )
    assert guard.strip_auxiliary_blocks(raw) == "同志、承知しました。"


def test_strip_auxiliary_blocks_keeps_content_after_properly_closed_blocks():
    raw = (
        "同志、承知しました。\n"
        "===ADVICE===\n"
        "内部メモ。\n"
        "===ADVICE===\n"
        "これは読み上げ本文の続きではないがブロック外の行。\n"
    )
    body = guard.strip_auxiliary_blocks(raw)
    assert "内部メモ" not in body
    assert "ブロック外の行" in body
