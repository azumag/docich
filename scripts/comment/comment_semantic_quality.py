#!/usr/bin/env python3
"""Deterministic low-quality reply floor for comment generation."""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

# The auxiliary-block stripping rules are owned by src/docich/comment/guard.py;
# this helper reuses them instead of keeping a divergent copy (docich#7714).
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from docich.comment.auxiliary_blocks import strip_auxiliary_blocks  # noqa: E402

JP_WORD_RE = re.compile(r"[ぁ-ゞァ-ヿ一-鿿]{2,}")
ASCII_WORD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{2,}")
WH_RE = re.compile(r"何|なに|なん|いつ|どこ|どなた|誰|だれ|どの|どれ|どうして|なぜ|なんで")
QUESTION_RE = re.compile(r"[?？]|ますか|でしょうか|ですか|しませんか|ませんか|できる|できます|のかな|かな")
FOLLOWUP_RE = re.compile(r"さっき|前の質問|前の返答|さっきの返答|何の話|どういう意味|それは違う|やめて")
OPINION_RE = re.compile(r"どう思|感想|思う\?|思います\?")
STATUS_QUESTION_RE = re.compile(r"調子|順調|進捗|状況|具合")
STATUS_ANSWER_RE = re.compile(r"順調|問題ありません|大丈夫|進んでいます")
GAME_HINT_RE = re.compile(
    r"ゲーム|盤面|駒|ソ連|ロシア|建国|スコア|順位|何位|戦略|ターン|国|右|左|上|下|落ち|落と|積|連鎖"
)
NUMERIC_QUESTION_RE = re.compile(r"何位|何回|何個|何人|いくつ|何時|いつ")
UNCERTAINTY_RE = re.compile(
    r"分かりません|わかりません|分からない|わからない|確認できません|断定できません|"
    r"把握できません|知りません|不明です|検索できません"
)
POLAR_ANSWER_RE = re.compile(
    r"(?:^|[\n。、\s])(?:はい|いいえ|うん|いえ|いや|できます|できません|可能です|無理です|"
    r"あります|ありません|います|いません|そうです|違います)"
)
GENERIC_NONANSWER_RE = re.compile(
    r"頑張|応援|ありがとう|感謝|嬉しい|楽しんで|盛り上げ|進めていき|やっていき|計画経済|配信へようこそ|"
    r"配信は順調|ゲームは順調|順調です|これからも|っていき"
)
GAME_PIVOT_RE = re.compile(
    GAME_HINT_RE.pattern + r"|順調|見ながら|目指|プレイ|進行中"
)
PARTICLE_ONLY = set("はがをにへでもやのねよかなとって")
STOP_NGRAMS = {
    "です", "ます", "ない", "いる", "ある", "する", "した", "して", "いい", "よい",
    "こと", "これ", "それ", "あれ", "どう", "なに", "何", "なん", "いま", "今日",
    "配信", "コメ", "メント", "質問", "教え", "えて", "くだ", "ださ", "さい", "かな",
    "のか", "なの", "って", "とい", "いう", "ため", "もの", "たい", "でき", "しょ", "うか",
    "あり", "がと", "とう", "願い", "思い", "思う", "分か", "わか", "なる", "くれ", "もら",
    "っと", "さん", "てる", "てい", "お願", "検索", "回答", "返答", "返信", "お答", "答え",
}
POLITE_NOISE_RE = re.compile(
    r"教えて(?:ください)?(?:ほしい)?|おしえて(?:ください)?|ください|ですか|ますか|でしょうか|"
    r"かな[ぁー]?|かしら|のかな|お願いします|おねがいします"
)


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    return re.sub(r"\s+", " ", text).strip()


def strip_author(line: str) -> str:
    line = line.strip()
    match = re.match(r"^[@]?([^\s:：]{1,64})[:：]\s*(.+)$", line)
    if match:
        return match.group(2).strip()
    return line


def extract_current_comments(prompt: str) -> list[str]:
    lines = prompt.splitlines()
    headings = {
        "【返信対象コメント（今回）】",
        "【Comments to Reply To (this round)】",
    }
    comments: list[str] = []
    capture = False
    for raw in lines:
        line = raw.strip()
        if line in headings:
            capture = True
            continue
        if capture and line.startswith("【"):
            break
        if capture and line:
            comments.append(strip_author(line))
    return comments


def question_comments(comments: list[str]) -> list[str]:
    result = []
    for comment in comments:
        text = normalize(comment)
        if not text or FOLLOWUP_RE.search(text) or OPINION_RE.search(text):
            continue
        if QUESTION_RE.search(text) or WH_RE.search(text):
            result.append(text)
    return result


def topic_ngrams(text: str) -> set[str]:
    text = normalize(text).lower()
    text = re.sub(r"https?://\S+", " ", text)
    text = POLITE_NOISE_RE.sub(" ", text)
    grams: set[str] = set()
    for match in ASCII_WORD_RE.finditer(text):
        token = match.group(0).strip("_-")
        if len(token) >= 3 and token not in {"comment", "question", "please", "tell"}:
            grams.add(token)
    for match in JP_WORD_RE.finditer(text):
        word = match.group(0)
        if len(word) == 2:
            candidates = [word]
        else:
            candidates = [word[i:i + 2] for i in range(len(word) - 1)]
        for gram in candidates:
            if gram in STOP_NGRAMS:
                continue
            if all(char in PARTICLE_ONLY for char in gram):
                continue
            grams.add(gram)
    return grams


def is_polar_question(question: str) -> bool:
    return not WH_RE.search(question) and bool(QUESTION_RE.search(question))


def numeric_answer_acceptable(question: str, response: str) -> bool:
    if not NUMERIC_QUESTION_RE.search(question):
        return False
    if "何位" in question and re.search(r"(?:\d+|[一二三四五六七八九十]+)\s*位", response):
        return True
    return bool(re.search(r"\d+\s*(?:回|個|人|時|分|日|月|年|点|位)", response))


def mostly_boilerplate(spoken: str, pattern: re.Pattern[str]) -> bool:
    sentences = [part for part in re.split(r"[。！？!?\n]+", normalize(spoken)) if part.strip()]
    if not sentences:
        return bool(pattern.search(spoken))
    return all(bool(pattern.search(part)) for part in sentences)


def evaluate_response(response: str, comments: list[str]) -> dict:
    spoken = normalize(strip_auxiliary_blocks(response))
    questions = question_comments(comments)
    if not spoken or not questions:
        return {"accepted": True, "reason": "not_applicable", "questions": len(questions), "missing": 0}

    response_grams = topic_ngrams(spoken)
    missing = []
    for question in questions:
        question_grams = topic_ngrams(question)
        overlap = sorted(question_grams & response_grams)
        if overlap:
            continue
        if UNCERTAINTY_RE.search(spoken):
            continue
        if is_polar_question(question) and POLAR_ANSWER_RE.search(spoken):
            continue
        if numeric_answer_acceptable(question, spoken):
            continue
        if STATUS_QUESTION_RE.search(question) and STATUS_ANSWER_RE.search(spoken):
            continue
        generic = bool(GENERIC_NONANSWER_RE.search(spoken)) and mostly_boilerplate(spoken, GENERIC_NONANSWER_RE)
        off_topic_game_pivot = (
            bool(GAME_PIVOT_RE.search(spoken))
            and not GAME_HINT_RE.search(question)
            and mostly_boilerplate(spoken, GAME_PIVOT_RE)
        )
        if generic or off_topic_game_pivot:
            missing.append({"question_len": len(question), "generic": generic,
                            "off_topic_game_pivot": off_topic_game_pivot})
    return {"accepted": not missing, "reason": "semantic_nonanswer" if missing else "pass",
            "questions": len(questions), "missing": len(missing)}


def accepts_response(response: str, prompt: str) -> bool:
    return bool(evaluate_response(response, extract_current_comments(prompt))["accepted"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--prompt-file", required=True)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        with open(args.prompt_file, encoding="utf-8") as stream:
            prompt = stream.read()
    except OSError:
        return 2
    response = sys.stdin.read()
    try:
        result = evaluate_response(response, extract_current_comments(prompt))
    except Exception:
        return 2
    if args.json:
        print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return 0 if result["accepted"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
