"""Fixed WebUI -> Worker capability. No browser/Bot/Webhook credential reuse."""
from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

PREFIX = b"beta-control-v1\nPOST\n/beta-control\n"
#: The only environment keys this capability is ever read from.  Single source
#: of truth for the corner adapter's scoped environment and for the broadcast
#: view's own tmux session, so neither can quietly grow a third credential.
CAPABILITY_ENV_KEYS = ("DOCICH_BETA_CONTROL_SECRET", "DOCICH_BETA_CONTROL_URL")
RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z")
STATES = {"stopped", "queued", "playing", "draining", "finished", "queue_timeout", "paused"}
ERRORS = {"token_not_configured", "run_locked", "run_mismatch", "control_not_configured",
          "control_authentication_failed", "control_timeout", "control_unavailable", "terminal_unconfirmed",
          "recovery_not_available", "recovery_checkpoint_invalid", "terminal_result_unavailable", "terminal_storage_failure"}

PLAYER_COLORS = {"sente", "gote"}
# Post-game public facts only, mirroring the Worker's own vocabulary. These are
# what a viewer may learn once the match is over; they are never projected
# while the game is live, and no move list or board position is included.
GAME_OUTCOMES = {"win", "loss", "draw", "unknown"}
GAME_REASONS = {
    "normal", "checkmate", "stalemate", "resign", "timeout", "foul_limit",
    "repetition", "draw", "aborted", "disconnect", "transport_error",
    "protocol_error", "storage_error", "interrupted", "no_move", "unknown",
}
GAME_CONFIDENCE = {"verified", "unknown"}
GAME_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?Z\Z")
MAX_GAME_MOVES = 100000
#: Owner-only finished-run history is bounded in both directions: the Worker
#: returns at most 50 small records, and a drifted or oversized body is dropped.
MAX_RECORDS = 50
MAX_RECORDS_RESPONSE = 16384
GAME_ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")
BRAIN_VERSION = re.compile(r"[A-Za-z0-9_.:+/-]{1,128}\Z")
PLAYER_ROLES = {
    "pawn", "lance", "knight", "silver", "gold", "bishop", "rook", "king",
    "tokin", "promotedlance", "promotedknight", "promotedsilver", "horse", "dragon",
}
PLAYER_HAND_ROLES = {"pawn", "lance", "knight", "silver", "gold", "bishop", "rook"}
PLAYER_SQUARE = re.compile(r"[1-9][a-i]\Z")


class ControlError(Exception):
    def __init__(self, code: str, status: int = 503):
        super().__init__(code)
        self.code, self.status = code, status


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        raise ControlError("control_unavailable")


def _control_number(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ControlError("control_unavailable")
    return value


def project_player_view(raw) -> dict | None:
    """Rebuild only the Bot-visible PlayerView fields from an authenticated response."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ControlError("control_unavailable")
    your_color = raw.get("yourColor")
    turn = raw.get("turn")
    status = raw.get("status")
    move_number = raw.get("moveNumber")
    if (not isinstance(your_color, str) or your_color not in PLAYER_COLORS
            or not isinstance(turn, str) or turn not in PLAYER_COLORS
            or not isinstance(status, str) or status not in {"playing", "ended"}
            or type(move_number) is not int or move_number < 1):
        raise ControlError("control_unavailable")

    pieces_raw = raw.get("yourPieces")
    if not isinstance(pieces_raw, list) or len(pieces_raw) > 40:
        raise ControlError("control_unavailable")
    pieces = []
    seen = set()
    for piece in pieces_raw:
        if not isinstance(piece, dict):
            raise ControlError("control_unavailable")
        square, role = piece.get("square"), piece.get("role")
        if (not isinstance(square, str) or not PLAYER_SQUARE.fullmatch(square)
                or not isinstance(role, str) or role not in PLAYER_ROLES or square in seen):
            raise ControlError("control_unavailable")
        seen.add(square)
        pieces.append({"square": square, "role": role})

    hand_raw = raw.get("yourHand")
    if (not isinstance(hand_raw, dict)
            or any(not isinstance(key, str) or key not in PLAYER_HAND_ROLES for key in hand_raw)):
        raise ControlError("control_unavailable")
    hand = {}
    total = len(pieces)
    for role, count in hand_raw.items():
        if type(count) is not int or not 0 <= count <= 40:
            raise ControlError("control_unavailable")
        if count:
            hand[role] = count
        total += count
    if total > 40:
        raise ControlError("control_unavailable")

    clocks_raw = raw.get("clocks")
    if not isinstance(clocks_raw, dict):
        raise ControlError("control_unavailable")
    running = clocks_raw.get("running")
    if running is not None and (not isinstance(running, str) or running not in PLAYER_COLORS):
        raise ControlError("control_unavailable")
    if ((status == "playing" and running != turn)
            or (status == "ended" and running is not None)):
        raise ControlError("control_unavailable")
    clocks = {
        "senteMs": _control_number(clocks_raw.get("senteMs")),
        "goteMs": _control_number(clocks_raw.get("goteMs")),
        "running": running,
        "serverTime": _control_number(clocks_raw.get("serverTime")),
    }

    fouls_raw = raw.get("fouls")
    if not isinstance(fouls_raw, dict):
        raise ControlError("control_unavailable")
    fouls = {}
    for key in ("you", "opponent"):
        value = fouls_raw.get(key)
        if type(value) is not int or not 0 <= value <= 10:
            raise ControlError("control_unavailable")
        fouls[key] = value

    you_in_check = raw.get("youInCheck")
    opponent_in_check = raw.get("opponentInCheck")
    if type(you_in_check) is not bool or type(opponent_in_check) is not bool:
        raise ControlError("control_unavailable")

    return {
        "yourColor": your_color,
        "yourPieces": pieces,
        "yourHand": hand,
        "turn": turn,
        "moveNumber": move_number,
        "clocks": clocks,
        "fouls": fouls,
        "youInCheck": you_in_check,
        "opponentInCheck": opponent_in_check,
        "status": status,
    }


def project_game_result(raw) -> dict | None:
    """Rebuild the settled post-game summary, or ``None`` when absent.

    Only the reviewed public fields survive. Any unknown key, wrong type or
    out-of-range number drops the whole projection instead of being forwarded,
    and a caller's lifecycle status never depends on this succeeding.
    """
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ControlError("control_unavailable")
    outcome = raw.get("outcome")
    reason = raw.get("reason")
    ended_at = raw.get("endedAt")
    move_number = raw.get("moveNumber")
    confidence = raw.get("resultConfidence")
    if (
        outcome not in GAME_OUTCOMES
        or reason not in GAME_REASONS
        or not isinstance(ended_at, str)
        or not GAME_TIME.fullmatch(ended_at)
        or type(move_number) is not int
        or not 0 <= move_number <= MAX_GAME_MOVES
        or confidence not in GAME_CONFIDENCE
    ):
        raise ControlError("control_unavailable")
    return {
        "outcome": outcome,
        "reason": reason,
        "endedAt": ended_at,
        "moveNumber": move_number,
        "resultConfidence": confidence,
    }


def signed_request(url: str, secret: str, action: str, run_id: str | None = None,
                   now: int | None = None) -> urllib.request.Request:
    """Only an allowlisted operation, fixed path and method enter the MAC."""
    if (not isinstance(action, str)
            or action not in {"status", "records", "start", "stop", "reconcile", "abandon"}
            or (action not in {"status", "records"}
                and (not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id)))):
        raise ControlError("invalid_beta_operation", 400)
    payload = {"action": action}
    if action not in {"status", "records"}:
        payload["runId"] = run_id
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    timestamp = str(int(time.time()) if now is None else now)
    signature = hmac.new(secret.encode("utf-8"), PREFIX + timestamp.encode("ascii") + b"." + raw, hashlib.sha256).hexdigest()
    return urllib.request.Request(url + "/beta-control", data=raw, method="POST", headers={
        "Content-Type": "application/json", "X-Beta-Control-Timestamp": timestamp,
        "X-Beta-Control-Signature": "sha256=" + signature,
        "User-Agent": "docich-beta-control/1.0",
    })


def _control_endpoint(forbidden_secrets: tuple[str, ...]) -> tuple[str, str]:
    """Validate the fixed capability and origin; return (secret, base URL)."""
    secret = os.environ.get("DOCICH_BETA_CONTROL_SECRET", "")
    if not 32 <= len(secret.encode("utf-8")) <= 4096 or any(secret == value for value in forbidden_secrets if value):
        raise ControlError("control_not_configured")
    url = os.environ.get("DOCICH_BETA_CONTROL_URL", "")
    try:
        parsed = urllib.parse.urlsplit(url)
        port = parsed.port
    except ValueError:
        raise ControlError("control_not_configured") from None
    if (parsed.scheme != "https" or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path not in {"", "/"} or port not in {None, 443}
            or not re.fullmatch(r"docich-tsuitate-bot\.[a-z0-9-]+\.workers\.dev", parsed.hostname or "")):
        raise ControlError("control_not_configured")
    return secret, url.rstrip("/")


def _read_control_json(request: urllib.request.Request, limit: int):
    """POST through the pinned opener; fixed error codes, never raw bodies."""
    try:
        # No redirects and no ambient proxy: never send this capability elsewhere.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
        with opener.open(request, timeout=5) as response:
            raw = response.read(limit + 1)
        if len(raw) > limit:
            raise ControlError("control_unavailable")
        return json.loads(raw)
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read(limit + 1)
            error = json.loads(raw).get("error") if len(raw) <= limit else None
        except Exception:
            error = None
        finally:
            exc.close()
        raise ControlError(error if isinstance(error, str) and error in ERRORS else "control_unavailable",
                           409 if exc.code == 409 else 503) from None
    except ControlError:
        raise
    except Exception:
        raise ControlError("control_unavailable") from None


def call_beta_control(action: str, run_id: str | None = None, *, forbidden_secrets: tuple[str, ...] = ()) -> dict:
    secret, base = _control_endpoint(forbidden_secrets)
    request = signed_request(base, secret, action, run_id)
    try:
        data = _read_control_json(request, 8192)
        if not isinstance(data, dict) or data.get("state") not in STATES:
            raise ControlError("control_unavailable")
        # Project fixed status fields only. Unexpected remote data never reaches
        # the browser, logs or a new command. Do not proxy raw exception bodies.
        result = {"state": data["state"]}
        for field in ("runId", "gameId", "brainVersion"):
            value = data.get(field)
            if value is not None and (not isinstance(value, str) or len(value) > 128 or not re.fullmatch(r"[A-Za-z0-9_.:+/-]+", value)):
                raise ControlError("control_unavailable")
            result[field] = value
        for field in ("completedGames", "reservedGames"):
            value = data.get(field)
            if type(value) is not int or value not in {0, 1}:
                raise ControlError("control_unavailable")
            result[field] = value
        for field in ("stopRequested", "readyForNextRun"):
            if type(data.get(field)) is not bool:
                raise ControlError("control_unavailable")
            result[field] = data[field]
        if action == "status":
            try:
                result["playerView"] = project_player_view(data.get("playerView"))
            except ControlError:
                # PlayerView is display-only. A malformed optional projection
                # must never block lifecycle status, stop, or explicit recovery.
                result["playerView"] = None
            try:
                result["gameResult"] = project_game_result(data.get("terminalResult"))
            except ControlError:
                # Same rule as PlayerView: an unusable result is display-only and
                # must not stop, reconcile or the terminal state transition.
                result["gameResult"] = None
        result.update(maxGames=1, queueWaitSeconds=60,
                      errorCode=data.get("errorCode") if data.get("errorCode") in ERRORS else None)
        return result
    except ControlError:
        raise
    except Exception:
        raise ControlError("control_unavailable") from None


def project_records(raw) -> dict:
    """Validate the bounded finished-run listing; reject any shape drift."""
    if not isinstance(raw, dict) or set(raw) != {"schema", "records", "truncated"} or raw.get("schema") != 1:
        raise ControlError("control_unavailable")
    records, truncated = raw.get("records"), raw.get("truncated")
    if not isinstance(records, list) or len(records) > MAX_RECORDS or type(truncated) is not bool:
        raise ControlError("control_unavailable")
    seen = set()
    projected = []
    for item in records:
        if not isinstance(item, dict) or set(item) != {"runId", "gameId", "brainVersion"}:
            raise ControlError("control_unavailable")
        run_id, game_id, brain = item["runId"], item["gameId"], item["brainVersion"]
        if (not isinstance(run_id, str) or not RUN_ID.fullmatch(run_id) or run_id in seen
                or not isinstance(game_id, str) or not GAME_ID.fullmatch(game_id)
                or not isinstance(brain, str) or not BRAIN_VERSION.fullmatch(brain)):
            raise ControlError("control_unavailable")
        seen.add(run_id)
        projected.append({"runId": run_id, "gameId": game_id, "brainVersion": brain})
    return {"schema": 1, "records": projected, "truncated": truncated}


def call_beta_records(*, forbidden_secrets: tuple[str, ...] = ()) -> dict:
    """Owner-only, read-only list of finished runs stored in Cloudflare.

    Only the public identity of a completed game is returned (game id, brain
    version, opaque run id). The public replay is still the source of moves,
    result and fouls; live PlayerView and observations never enter this path.
    """
    secret, base = _control_endpoint(forbidden_secrets)
    request = signed_request(base, secret, "records")
    data = _read_control_json(request, MAX_RECORDS_RESPONSE)
    return project_records(data)
