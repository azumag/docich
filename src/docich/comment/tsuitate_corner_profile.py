"""Comment prompt profile for the AI Tsuitate Shogi corner screen.

While ``tsuitate-view`` owns the main screen, the Soviet game's persona, board
statistics and UI memo are wrong for viewer replies.  This module projects only
facts that the corner has already made safe to publish: coarse progress, the
Doushi AI's colour, and the settled public result.  During a live match the
board, pieces in hand, hidden pieces and moves are deliberately absent.
"""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path

TSUITATE_VIEW = "tsuitate-view"
BLURB = "AIついたて将棋コーナー。相手の駒が見えない将棋を同志AIが1局指す"
FIELD_LIMIT = 1500
STATE_LIMIT = 64 * 1024

GAME_RULES_EN = (
    "【Current Game Rules (Tsuitate Shogi)】\n"
    "Tsuitate Shogi is shogi played without seeing the opponent's pieces. Only the server "
    "can judge whether a move is legal, so a move the player believed was legal may be a foul. "
    "A foul does not pass the turn; ten fouls mean a foul loss. The clock is 300 seconds plus "
    "3 seconds per move.\n"
    "During the match, the board, pieces in hand, the opponent's hidden pieces and the moves "
    "are not public for fairness. Never guess, reconstruct or invent them. After the game, the "
    "published kifu is used for the review.\n"
    "Never explain this corner with the Soviet game's rules (countries, merging, score). If a "
    "viewer asks for details missing from this memo, say that you do not have that information."
)

GAME_RULES_JA = (
    "\t【現在のゲームの基本ルール（AIついたて将棋）】\n"
    "\t- 相手の駒が見えない状態で指す将棋。合法かどうかを判定できるのはサーバーだけなので、合法だと思って指した手が反則になることがある\n"
    "\t- 反則しても手番は変わらない。反則が10回に達すると反則回数上限負け\n"
    "\t- 持ち時間は300秒で、1手ごとに3秒加算\n"
    "\t- 対局中は公平性のため盤面・持ち駒・相手の隠し駒・着手は非公開。推測・再構成・創作をしない\n"
    "\t- 終局後は公開棋譜をもとに感想戦を行う\n"
    "\t- ソ連ゲームの国・併合・得点のルールで説明しない。メモにない詳細は推測せず、分からないと伝えること"
)

OPS_LINES = (
    "- 視聴者が遊ぶ場合: 王様のかくれんぼ（時間限定でマッチングあり） https://beta.tsuitate.info/",
    "- 同志AIといつでも対戦できるビューワー: https://tsuitateviewer.web.app/",
    "- 対局中の盤面・持ち駒・着手は非公開。ソ連ゲームの戦略改善・メリケンAIの話はこのコーナーの話ではない",
)

_PROGRESS = {
    "queued": "対戦相手を待っています",
    "playing": "対局中です",
    "draining": "対局終了後の停止処理中です",
    "finished": "対局は終了しています",
    "stopped": "停止済みです",
    "queue_timeout": "対戦相手が見つからず終了しています",
    "paused": "結果確認待ちです",
}
_OUTCOMES = {"win": "同志AIの勝ち", "loss": "同志AIの負け", "draw": "引き分け"}
_REASONS = {
    "foul_limit": "反則回数上限負け",
    "checkmate": "詰み",
    "resign": "投了",
    "timeout": "時間切れ",
    "disconnect": "切断",
    "stalemate": "ステイルメイト",
    "repetition": "千日手",
    "draw": "引き分け",
    "aborted": "中止",
}
_FAIRNESS = "対局中の盤面・持ち駒・相手の隠し駒・着手内容は非公開です。推測や創作をしないでください。"
_NOT_SOVIET = "ソ連ゲームのスコア・盤面・ピース・建国統計はこのゲームの状況ではありません。"


def _read_state(state_dir: Path | None) -> dict | None:
    """Read the bounded regular corner state without following a final symlink."""
    if state_dir is None:
        return None
    path = Path(state_dir) / "tsuitate_corner.json"
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > STATE_LIMIT:
                return None
            raw = stream.read(STATE_LIMIT + 1)
    except OSError:
        return None
    if len(raw) > STATE_LIMIT:
        return None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError, UnicodeError):
        return None
    if not isinstance(value, dict) or value.get("game") != TSUITATE_VIEW:
        return None
    return value


def _progress(state: dict | None) -> str:
    if not isinstance(state, dict):
        return "コーナー状態は未取得です"
    label = _PROGRESS.get(state.get("beta_state"))
    if label is None:
        return "進行状況は未取得です"
    if isinstance(state.get("review"), dict) or isinstance(state.get("review_request_id"), str):
        label += "。感想戦を表示しています"
    return label


def _color(state: dict | None) -> str:
    if not isinstance(state, dict):
        return ""
    color = state.get("beta_color")
    if color == "sente":
        return "同志AIは先手です"
    if color == "gote":
        return "同志AIは後手です"
    return ""


def _result(state: dict | None) -> str:
    if not isinstance(state, dict):
        return ""
    if state.get("beta_state") != "finished" or state.get("beta_run_matches") is not True:
        return ""
    result = state.get("beta_result")
    if not isinstance(result, dict):
        return ""
    outcome = _OUTCOMES.get(result.get("outcome"))
    reason = _REASONS.get(result.get("reason"), "理由未確定")
    moves = result.get("moveNumber")
    if outcome is None or type(moves) is not int or not 0 <= moves <= 10000:
        return ""
    return f"終局結果は{outcome}、{reason}、{moves}手です"


def _facts(state: dict | None) -> list[str]:
    return [fact for fact in (_progress(state), _color(state), _result(state)) if fact]


def build_game_state(state_dir: Path | None) -> str:
    """Bounded safe facts for templates with a game-state slot."""
    state = _read_state(state_dir)
    parts = [f"現在のメイン画面: {TSUITATE_VIEW} — {BLURB}。"]
    parts.extend(fact + "。" for fact in _facts(state))
    parts.extend((_FAIRNESS, _NOT_SOVIET, "画面に無い対局状況は推測して補わないでください。"))
    return "".join(parts)[:600]


def build_ui_memo(state_dir: Path | None) -> str:
    """Compact safe facts for templates without a game-state slot."""
    facts = "。".join(_facts(_read_state(state_dir)))
    if facts:
        facts += "。"
    return (
        "【いまの画面: AIついたて将棋コーナー】"
        + facts
        + "対局中の盤面・持ち駒・着手は非公開なので推測しないこと。"
        + "ソ連ゲームの状況ではありません。"
    )[:300]


def build(state_dir: Path | None) -> dict[str, object]:
    """The comment profile for ``tsuitate-view``; persona replacement is added upstream."""
    return {
        "schema": 1,
        "game": TSUITATE_VIEW,
        "game_state": build_game_state(state_dir),
        "ui_memo": build_ui_memo(state_dir),
        "game_rules": GAME_RULES_EN,
        "game_rules_ja": GAME_RULES_JA,
        "ops_lines": list(OPS_LINES),
    }


__all__ = [
    "BLURB",
    "FIELD_LIMIT",
    "GAME_RULES_EN",
    "GAME_RULES_JA",
    "OPS_LINES",
    "TSUITATE_VIEW",
    "build",
    "build_game_state",
    "build_ui_memo",
]
