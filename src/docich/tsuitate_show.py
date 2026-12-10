"""The 感想戦 show: the kifu the corner steps through, and the board it shows.

A 感想戦 follows the game record move by move.  This module owns the bounded
payload the broadcast view renders and the pacing the corner drives:

- :func:`build_show` turns one *verified* public replay (see ``tsuitate_review``)
  into the move list with Japanese notation and a board snapshot per move.  The
  board is only included when ``shogi_board.reconstruct`` reproduced the site's
  own final position; otherwise the show carries the move list alone.
- :func:`chunk_ranges` splits the game into at most ``MAX_CHUNKS`` stretches so a
  long game still gets a bounded number of commentary lines.
- :func:`fallback_chunk_text` is the deterministic commentary for one stretch
  (a focal move, its tradeoffs and a checked comparison), used when the model is not
  configured or fails.
- :func:`write_show` / :func:`read_show` are the only file access: one bounded,
  atomic JSON in the corner's state directory, read by the loopback view for the
  same runtime only.

The payload never contains the opponent's hidden information beyond what the
site publishes at ``game:end`` (the replay, the result, the rating change and
the revealed name), and it is dropped with the generation.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

SHOW_FILENAME = "tsuitate_review.json"
SHOW_SCHEMA = 1
MAX_SHOW_BYTES = 262144
MAX_SHOW_MOVES = 512
#: Per-move display step while a stretch is being shown.
STEP_SECONDS = 1.4
#: Hard bound for the whole show; past it the corner jumps to the end.
MAX_SHOW_SECONDS = 420.0
#: Commentary is generated per stretch, so a long game stays bounded.
MAX_CHUNKS = 6
MIN_CHUNK_MOVES = 6
#: Speech of one stretch is bounded like every other corner line.
MAX_CHUNK_SPEECH = 240
#: How long a stretch waits for the shared audio queue to drain before moving on.
CHUNK_AUDIO_WAIT_S = 45.0
#: Real games end at ten fouls by one side; 32 leaves headroom while keeping the
#: bounded show small enough beside the per-move boards.
MAX_SHOW_FOULS = 32
MAX_FOUL_SPEECH = 240
MAX_FOUL_NOTE = 120
MAX_ENDING_SPEECH = 240
FOUL_HOLD_SECONDS = 3.0
ENDING_HOLD_SECONDS = 4.0
_UNSET = object()


class ShowError(RuntimeError):
    """The show payload is invalid or unusable."""


def chunk_ranges(move_count: int, *, max_chunks: int = MAX_CHUNKS) -> list[tuple[int, int]]:
    """``(start, end)`` 1-based inclusive stretches covering every move."""
    if type(move_count) is not int or move_count < 0:
        raise ShowError("invalid move count")
    if move_count == 0:
        return []
    chunks = min(max(1, int(max_chunks)), move_count)
    size = max(MIN_CHUNK_MOVES, -(-move_count // chunks))
    ranges = []
    start = 1
    while start <= move_count:
        end = min(move_count, start + size - 1)
        ranges.append((start, end))
        start = end + 1
    return ranges


def _ms(move) -> int:
    value = move.get("ms")
    return value if type(value) is int and 0 <= value <= 3_600_000 else 0


def _square_text(value):
    return (isinstance(value, str) and len(value) == 2
            and value[0] in "123456789" and value[1] in "abcdefghi")


def _short(value, limit):
    return value if isinstance(value, str) and 0 < len(value) <= limit else None


def _foul_card(raw):
    """One bounded foul overlay/speech card, or ``None`` when shape drifted."""
    if not isinstance(raw, dict):
        return None
    number = raw.get("moveNumber")
    side = raw.get("side")
    usi = raw.get("usi")
    notation = _short(raw.get("notation"), 48)
    label = _short(raw.get("reason_label"), 48)
    commentary = _short(raw.get("commentary"), MAX_FOUL_SPEECH)
    if (type(number) is not int or not 1 <= number <= MAX_SHOW_MOVES + 1
            or side not in {"sente", "gote"}
            or not _short(usi, 6) or notation is None or label is None or commentary is None):
        return None
    from_sq = raw.get("from_sq")
    to_sq = raw.get("to_sq")
    out = {
        "moveNumber": number,
        "side": side,
        "usi": usi,
        "from_sq": from_sq if _square_text(from_sq) else None,
        "to_sq": to_sq if _square_text(to_sq) else None,
        "notation": notation,
        "actor": raw.get("actor") if raw.get("actor") in {"同志AI", "相手"} else None,
        "reason": _short(raw.get("reason"), 32),
        "reason_label": label,
        "commentary": commentary,
    }
    note = _short(raw.get("note"), MAX_FOUL_NOTE)
    if note is not None:
        out["note"] = note
    return out


def _fouls(raw):
    if not isinstance(raw, list):
        return []
    out = []
    for item in raw[:MAX_SHOW_FOULS]:
        card = _foul_card(item)
        if card is not None:
            out.append(card)
    return out


def _ending(raw):
    """The bounded final-board highlight template/state."""
    if not isinstance(raw, dict):
        return None
    reason = _short(raw.get("reason"), 32)
    label = _short(raw.get("label"), 24)
    text = _short(raw.get("text"), MAX_ENDING_SPEECH)
    if reason is None or label is None or text is None:
        return None
    out = {
        "active": bool(raw.get("active")),
        "reason": reason,
        "label": label,
        "text": text,
    }
    for key in ("king_sq", "attacker_sq"):
        value = raw.get(key)
        out[key] = value if _square_text(value) else None
    return out


def _hands(move) -> dict:
    """Bounded per-move hand snapshot: known roles and small counts only."""
    raw = move.get("hands")
    out = {"sente": {}, "gote": {}}
    if not isinstance(raw, dict):
        return out
    for side in ("sente", "gote"):
        held = raw.get(side)
        if not isinstance(held, dict):
            continue
        for role in "RBGSNLP":
            count = held.get(role)
            if type(count) is int and 0 < count <= 18:
                out[side][role] = count
    return out


def fallback_chunk_text(moves, start: int, end: int, *, bot_color=None) -> str:
    """Use the same grounded analysis even when the language model is unavailable."""
    from .tsuitate_analysis import UNAVAILABLE, analysis_cards

    if not any(start <= move["n"] <= end for move in moves):
        return ""
    cards = analysis_cards(moves, start, end, bot_color=bot_color)
    return cards[0]["text"] if cards else UNAVAILABLE


def chunk_facts(moves, start: int, end: int, *, cards=None) -> str:
    """Bounded explanatory choices; no names, raw board or invented variations."""
    from .tsuitate_analysis import analysis_cards

    if cards is None:
        cards = analysis_cards(moves, start, end)
    return (f"対象: {start}手目から{end}手目まで\n"
            + json.dumps(cards, ensure_ascii=False))


#: Bounded verified-fact strip the review screen shows beside the kifu (the
#: values come from :func:`tsuitate_narration.status_facts`, never from the
#: model), keyed like the view's status labels.
STATUS_KEYS = ("rating", "clock", "fouls", "shapes")
STATUS_VALUE_LIMIT = 60


def validated_status(status) -> dict | None:
    """Only short known-key strings survive into the bounded show payload."""
    if not isinstance(status, dict):
        return None
    out = {key: status[key] for key in STATUS_KEYS
           if isinstance(status.get(key), str) and 0 < len(status[key]) <= STATUS_VALUE_LIMIT}
    return out or None


def initial_board():
    """The public standard starting position used before move 1, when available."""
    try:
        from . import shogi_board as sb

        board, _turn, _hands = sb.parse_sfen(sb.STANDARD_START)
        return sb.snapshot(board)
    except Exception:
        return None


def build_show(moves, *, color: str, opponent=None, result=None, status=None,
               fouls=None, ending=None, request_id=None, runtime_id=None,
               generation=None) -> dict:
    """The bounded payload the view renders and the corner steps through."""
    if not isinstance(moves, list) or not 1 <= len(moves) <= MAX_SHOW_MOVES:
        raise ShowError("invalid kifu")
    try:
        from .tsuitate_analysis import move_check_flags

        check_flags = move_check_flags(moves)
    except Exception:
        check_flags = {}
    compact = []
    for move in moves:
        compact.append({
            "n": move["n"],
            "side": move["side"],
            "usi": move["usi"],
            "notation": move["notation"],
            "captured": move.get("captured"),
            "promote": bool(move.get("promote")),
            "drop": bool(move.get("drop")),
            "check": bool(move.get("check")) or check_flags.get(move["n"], False) is True,
            "ms": _ms(move),
            "hands": _hands(move),
            "board": move.get("board"),
        })
    payload = {
        "schema": SHOW_SCHEMA,
        "kind": "tsuitate_review",
        "request_id": request_id if isinstance(request_id, str) else None,
        # The view only serves a payload published for its own generation.
        "runtime_id": runtime_id if isinstance(runtime_id, str) else None,
        "generation": generation if type(generation) is int else None,
        "color": color,
        "opponent": opponent if isinstance(opponent, str) else None,
        "result": result if isinstance(result, dict) else None,
        "status": validated_status(status),
        "fouls": _fouls(fouls),
        "active_foul": None,
        "ending": _ending(ending),
        "move_count": len(compact),
        "initial_board": initial_board(),
        "index": 0,
        "done": False,
        "moves": compact,
        "commentary": {},
    }
    return payload


def encode_show(payload) -> bytes:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(raw) > MAX_SHOW_BYTES:
        raise ShowError("show payload is too large")
    return raw


def write_show(state_dir, payload, *, index=None, done=None,
               active_foul=_UNSET, ending=_UNSET) -> dict:
    """Atomically publish the payload (and optionally transient overlays)."""
    directory = Path(state_dir)
    if not directory.is_dir():
        raise ShowError("state directory is missing")
    if index is not None:
        payload["index"] = max(0, min(int(index), int(payload.get("move_count", 0))))
    if done is not None:
        payload["done"] = bool(done)
    if active_foul is not _UNSET:
        payload["active_foul"] = _foul_card(active_foul) if active_foul is not None else None
    if ending is not _UNSET:
        payload["ending"] = _ending(ending)
    raw = encode_show(payload)
    path = directory / SHOW_FILENAME
    temp = directory / (SHOW_FILENAME + f".tmp.{os.getpid()}")
    try:
        with open(temp, "wb") as handle:
            handle.write(raw)
        os.chmod(temp, 0o600)
        os.replace(temp, path)
    except OSError as exc:
        try:
            temp.unlink()
        except OSError:
            pass
        raise ShowError("show payload could not be written") from exc
    return payload


def read_show(state_dir, *, request_id=None, runtime_id=None, generation=None) -> dict | None:
    """Bounded read of the published payload, or ``None``.

    ``runtime_id`` / ``generation`` pin the payload to the view's own runtime, so
    a show published for a previous corner generation is never rendered.  Every
    failure is ``None``: a broken or absent show must never break the view.
    """
    path = Path(state_dir) / SHOW_FILENAME
    try:
        raw = path.read_bytes()[: MAX_SHOW_BYTES + 1]
    except OSError:
        return None
    if len(raw) > MAX_SHOW_BYTES:
        return None
    try:
        payload = json.loads(raw)
    except ValueError:
        return None
    if (not isinstance(payload, dict) or payload.get("schema") != SHOW_SCHEMA
            or payload.get("kind") != "tsuitate_review"
            or not isinstance(payload.get("moves"), list)
            or len(payload["moves"]) > MAX_SHOW_MOVES):
        return None
    if request_id is not None and payload.get("request_id") != request_id:
        return None
    if runtime_id is not None and payload.get("runtime_id") != runtime_id:
        return None
    if generation is not None and payload.get("generation") != generation:
        return None
    return payload


def show_view(payload) -> dict | None:
    """The bounded projection the broadcast view serves."""
    if not isinstance(payload, dict):
        return None
    index = payload.get("index")
    return {
        "active": True,
        "done": bool(payload.get("done")),
        "index": index if type(index) is int and 0 <= index <= MAX_SHOW_MOVES else 0,
        "move_count": payload.get("move_count") if type(payload.get("move_count")) is int else 0,
        "color": payload.get("color") if payload.get("color") in {"sente", "gote"} else None,
        "opponent": payload.get("opponent") if isinstance(payload.get("opponent"), str) else None,
        "result": payload.get("result") if isinstance(payload.get("result"), dict) else None,
        "status": validated_status(payload.get("status")),
        "fouls": _fouls(payload.get("fouls")),
        "active_foul": _foul_card(payload.get("active_foul")),
        "ending": _ending(payload.get("ending")),
        "commentary": payload.get("commentary") if isinstance(payload.get("commentary"), dict) else {},
    }


def step_plan(payload, *, step_seconds: float = STEP_SECONDS,
              monotonic=time.monotonic) -> list[dict]:
    """When each move of the show is displayed, and what is spoken with it.

    One entry per chunk: ``(start, end, text, at)`` where ``at`` is the wall
    clock offset (seconds) the chunk begins at.  The corner sleeps between
    chunks, so the display advances move by move while the commentary of the
    current stretch is on air.
    """
    moves = payload.get("moves") if isinstance(payload, dict) else None
    if not isinstance(moves, list) or not moves:
        return []
    commentary = payload.get("commentary") if isinstance(payload.get("commentary"), dict) else {}
    plan = []
    at = 0.0
    for start, end in chunk_ranges(len(moves)):
        text = commentary.get(str(start))
        if not isinstance(text, str) or not text:
            text = fallback_chunk_text(moves, start, end, bot_color=payload.get("color"))
        plan.append({"start": start, "end": end, "text": text, "at": at})
        at += (end - start + 1) * float(step_seconds)
    return plan
