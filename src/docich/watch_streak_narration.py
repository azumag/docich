"""Bounded 連続視聴ランキング announcement for the shared audio queue.

The corner manager owns *when* this runs; this module only formats the already
recorded ranking and hands it to the reviewed shared audio sink
(``soren_output.enqueue_audio_text``). No local backlog, retry or direct
playback.

The overlay stays off because the ranking view already shows the same ranking
on air. Speech is best-effort: a failure is reported as a fixed status and
never fails the corner or the game switch.

Only the public board projection (``watch_streak_view.board``) is read here;
raw ledger rows, tokens and unvalidated data never reach the announcement text.
"""
from __future__ import annotations

from pathlib import Path
import time

from .overlay_queue import OVERLAY_BODY_LIMIT, OVERLAY_TITLE_LIMIT, append_event
from .trading.soren_output import enqueue_audio_text, resolve_soren_root
from .watch_streak_view import board as read_board

#: 2026-12-23 オーナー依頼: 読み上げを有効化する（毎回のコーナーで1回）。
#: overlay は出さない: ranking view が同じ内容を画面に出しており、重複するため。
SPEECH_ENABLED = True
OVERLAY_ENABLED = False

TITLE = "連続視聴ランキング"
CONTEXT = "watch-streak:ranking"
MAX_SPEECH = 300
SPEECH_ROWS = 3
OVERLAY_ROWS = 5
SOURCE_PREFIX = "watch-streak"

SPEECH_HEAD = "連続視聴ランキングの発表です。"
FOOTER_TEXT = "Twitchの視聴記録から集計しています。"
EMPTY_TEXT = "連続視聴ランキングの発表です。まだ記録された視聴者がいません。"


def _rows(board, limit: int) -> list[dict]:
    rows = board.get("ranking") if isinstance(board, dict) else None
    rows = rows if isinstance(rows, list) else []
    return [row for row in rows[:limit] if isinstance(row, dict)]


def _speech_row(row: dict) -> str:
    rank = row.get("rank")
    name = row.get("user_name")
    streak = row.get("streak")
    return f"第{rank}位、同志{name}、{streak}連続視聴。"


def narration_text(board, *, limit=SPEECH_ROWS) -> str:
    """One bounded utterance for the top rows (or the empty notice)."""
    rows = _rows(board, limit)
    if not rows:
        return EMPTY_TEXT
    rows_per_page = limit
    while True:
        parts = [SPEECH_HEAD]
        parts.extend(_speech_row(row) for row in rows[:rows_per_page])
        parts.append(FOOTER_TEXT)
        text = "".join(parts)
        if len(text) <= MAX_SPEECH or rows_per_page <= 1:
            break
        rows_per_page -= 1
    return text[:MAX_SPEECH]


def overlay_body(board, *, limit=OVERLAY_ROWS) -> str:
    """A compact ranking table for the shared overlay queue (bounded)."""
    rows = _rows(board, limit)
    counts = board if isinstance(board, dict) else {}
    lines = [f"記録済み {counts.get('viewers') or 0} 名"]
    if not rows:
        lines.append("記録された視聴者がまだいません")
    for row in rows:
        lines.append(f"{row.get('rank')}位 同志{row.get('user_name')} {row.get('streak')}連続視聴")
    return "\n".join(lines)[:OVERLAY_BODY_LIMIT]


def announce(g, board, *, request_id, audio_enabled=False, overlay=None,
             speech=None, now=time.time, speaker="") -> dict:
    """Publish one speech item (opt-in). Never raises."""
    overlay = append_event if overlay is None else overlay
    speech = enqueue_audio_text if speech is None else speech
    result = {"overlay": "skipped", "speech": "skipped"}
    if OVERLAY_ENABLED:
        event = {
            "ts": int(now()),
            "category": "prediction",
            "level": "info",
            "title": TITLE[:OVERLAY_TITLE_LIMIT],
            "body": overlay_body(board),
        }
        if isinstance(request_id, str) and request_id:
            event["source_id"] = f"{SOURCE_PREFIX}:{request_id}"
        try:
            overlay(resolve_soren_root(g), event)
            result["overlay"] = "sent"
        except Exception:
            # Never surface sink errors: they can contain private queue payloads.
            result["overlay"] = "failed"
    if audio_enabled and SPEECH_ENABLED:
        try:
            speech(g, narration_text(board), context=CONTEXT, speaker=speaker)
            result["speech"] = "sent"
        except Exception:
            result["speech"] = "failed"
    return result


def announcement(g, *, audio_enabled=False, **kwargs) -> dict:
    """Read the current board from ``g.state_dir`` and announce it."""
    try:
        board = read_board(g.state_dir)
    except Exception:
        return {"overlay": "skipped", "speech": "failed"}
    return announce(g, board, audio_enabled=audio_enabled, **kwargs)
