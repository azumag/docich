"""Shared audio helpers for ``new_corner_runtime`` frame narration.

The manager owns progression; this module only converts one already validated
frame into bounded spoken Japanese, enqueues it through the existing Soren
audio path, and publishes the active-frame handoff consumed by the loopback
view. Queue failures are counters in the caller, never corner failures.
"""
from __future__ import annotations

from pathlib import Path
import re
import time

from .comment_queue import comment_queue_dir, discard_unplayed_item
from .game_switch import atomic_write_json
from .new_corner_runtime import CORNER_SPECS
from .trading.soren_output import enqueue_audio_text, resolve_soren_root

INTERNAL_KEYS = {
    key
    for spec in CORNER_SPECS.values()
    for key in (*spec.required_fields, *(section.key for section in spec.sections))
} | {"fact", "analysis", "forecast", "mapSpec", "searchQueries"}
INTERNAL_KEY_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:" + "|".join(sorted((re.escape(k) for k in INTERNAL_KEYS), key=len, reverse=True)) + r")(?![A-Za-z0-9_])"
)

CONTEXT = "new-corner"
VOICE_MARKER_SUFFIXES = (".txt", ".playing")
ESTIMATED_SPEECH_CHARS_PER_SEC = 6.0
ESTIMATED_SPEECH_MARGIN_S = 1.0
ESTIMATED_SPEECH_MAX_S = 45.0
MAX_FRAME_SPEECH_CHARS = 180
VOICE_DRAIN_TIMEOUT_S = 90.0
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)
_SPACE_RE = re.compile(r"\s+")


def voice_queue_dir(g) -> Path:
    return comment_queue_dir(resolve_soren_root(g))


def _voice_marker_patterns(suffix: str) -> tuple[str, ...]:
    # Runtime-fenced lines carry the view name in the source namespace
    # (``new-corner:<game>-view``); keep the legacy unsuffixed pattern so an
    # older queued marker is still observed/cancelled rather than orphaned.
    return (f"*_{CONTEXT}{suffix}", f"*_{CONTEXT}:*{suffix}")


def voice_items_in_flight(g) -> int:
    """Count only this corner's queued/playing shared-audio markers."""
    queue = voice_queue_dir(g)
    count = 0
    for suffix in VOICE_MARKER_SUFFIXES:
        for pattern in _voice_marker_patterns(suffix):
            try:
                count += sum(1 for _ in queue.glob(pattern))
            except OSError:
                continue
    return count


def _plain_text(value) -> str:
    if isinstance(value, str):
        parts = [value]
    elif isinstance(value, (list, tuple)):
        parts = [str(item) for item in value if isinstance(item, str)]
    else:
        parts = []
    text = "。".join(part.strip("。 \t\r\n") for part in parts if part.strip("。 \t\r\n"))
    text = _URL_RE.sub("", text)
    text = INTERNAL_KEY_RE.sub("", text)
    return _SPACE_RE.sub(" ", text).strip()


def _bounded(text: str, limit: int = MAX_FRAME_SPEECH_CHARS) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    sentence = max(cut.rfind("。"), cut.rfind("！"), cut.rfind("？"))
    if sentence >= limit // 2:
        return cut[:sentence + 1]
    return cut.rstrip("、。!?!? ")


def frame_narration_text(frame: dict) -> str:
    """One natural Japanese utterance; labels/internal keys are never read."""
    if not isinstance(frame, dict):
        return ""
    override = _plain_text(frame.get("narration"))
    if override:
        return _bounded(override)
    heading = _plain_text(frame.get("heading"))
    body = _plain_text(frame.get("text"))
    if heading and body and not body.startswith(heading):
        text = f"{heading}。{body}"
    else:
        text = body or heading
    return _bounded(text)


def estimated_speech_seconds(text) -> float:
    if not isinstance(text, str) or not text:
        return 0.0
    return min(
        ESTIMATED_SPEECH_MAX_S,
        len(text) / ESTIMATED_SPEECH_CHARS_PER_SEC + ESTIMATED_SPEECH_MARGIN_S,
    )


def _audio_context(runtime_fence) -> str:
    game = runtime_fence.get("game") if isinstance(runtime_fence, dict) else None
    if isinstance(game, str) and game:
        return f"{CONTEXT}:{game}"
    return CONTEXT


def speech(g, text, *, audio_enabled=True, speaker=None, request_id=None,
           runtime_fence=None) -> str:
    if not audio_enabled or not isinstance(text, str) or not text.strip():
        return "skipped"
    context = _audio_context(runtime_fence)
    scope = context if not request_id else f"{context}:{request_id}"
    kwargs = {}
    if runtime_fence is not None:
        kwargs["runtime_fence"] = runtime_fence
    try:
        enqueue_audio_text(
            g, text, context=context, speaker=speaker or "",
            dedup_scope=scope, **kwargs,
        )
        return "sent"
    except Exception:
        return "failed"


def write_active_frame(path: Path, frame_index: int, speaking: bool, *, clock=time.time) -> None:
    if type(frame_index) is not int or isinstance(frame_index, bool) or frame_index < 0:
        return
    atomic_write_json(Path(path), {
        "schema_version": 1,
        "active_frame_index": frame_index,
        "speaking": speaking is True,
        "updated_at": float(clock()),
    })


def cancel_pending(g, *, queue_dir: Path | None = None) -> int:
    """Remove only not-yet-playing queued markers for this corner."""
    try:
        queue = Path(queue_dir) if queue_dir is not None else voice_queue_dir(g)
    except Exception:
        return 0
    removed = 0
    candidates = []
    try:
        for pattern in _voice_marker_patterns(".txt"):
            candidates.extend(queue.glob(pattern))
    except OSError:
        return 0
    for path in candidates:
        if discard_unplayed_item(path):
            removed += 1
    return removed
