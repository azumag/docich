"""Audio-synchronized slide progression for the 時事ニュースコーナー.

One slide is published first, then its ``speech_text`` is enqueued once. The next
slide is released only after this corner's shared-queue markers drain (or, when
that queue is unobservable, after the bounded speech estimate). Only queued and
not-yet-playing ``jiji-news`` markers are cancelled on interruption; a marker
already owned by the audio worker is left untouched.
"""
from __future__ import annotations

from pathlib import Path
import time

from .comment_queue import comment_queue_dir
from .game_switch import atomic_write_json
from .jiji_news_briefing import (
    _speech_text_abnormal,
    _speech_text_machine_like,
    sanitize_speech_text,
    validate_briefing_payload,
)
from .trading.soren_output import enqueue_audio_text, resolve_soren_root

TITLE = "時事ニュースコーナー"
CONTEXT = "jiji-news"
PROGRESS_FILENAME = "jiji_news_progress.json"
VOICE_MARKER_SUFFIXES = (".txt", ".playing")
VOICE_DRAIN_TIMEOUT_S = 120.0
VOICE_DRAIN_POLL_S = 0.25
ESTIMATED_SPEECH_CHARS_PER_SEC = 8.0
ESTIMATED_SPEECH_MARGIN_S = 1.2
ESTIMATED_SPEECH_MAX_S = 45.0
MUTED_SLIDE_SECONDS = 6.0


def voice_queue_dir(g) -> Path:
    return comment_queue_dir(resolve_soren_root(g))


def voice_items_in_flight(g) -> int:
    """Count only this corner's queued/playing shared-audio markers."""
    queue = voice_queue_dir(g)
    count = 0
    for suffix in VOICE_MARKER_SUFFIXES:
        try:
            count += sum(1 for _ in queue.glob(f"*_{CONTEXT}{suffix}"))
        except OSError:
            continue
    return count


def speech(g, text, *, audio_enabled=True, speaker=None, request_id=None) -> str:
    if not audio_enabled or not isinstance(text, str) or not text.strip():
        return "skipped"
    if _speech_text_machine_like(text):
        return "skipped"
    text = sanitize_speech_text(text)
    if not text or _speech_text_abnormal(text):
        return "skipped"
    scope = "jiji-news" if not request_id else f"jiji-news:{request_id}"
    try:
        enqueue_audio_text(g, text, context=CONTEXT, speaker=speaker or "", dedup_scope=scope)
        return "sent"
    except Exception:
        return "failed"


def estimated_speech_seconds(text) -> float:
    if not isinstance(text, str) or not text:
        return 0.0
    return min(ESTIMATED_SPEECH_MAX_S,
               len(text) / ESTIMATED_SPEECH_CHARS_PER_SEC + ESTIMATED_SPEECH_MARGIN_S)


def cancel_pending(g, *, queue_dir: Path | None = None) -> int:
    """Remove only not-yet-playing queued markers for this corner.

    ``.playing`` is deliberately never removed: the audio worker owns it and may
    already be using the corresponding sidecar files. Returning a count keeps
    the operation observable without logging filenames or spoken content.
    """
    try:
        queue = Path(queue_dir) if queue_dir is not None else voice_queue_dir(g)
    except Exception:
        return 0
    removed = 0
    try:
        candidates = list(queue.glob(f"*_{CONTEXT}.txt"))
    except OSError:
        return 0
    for path in candidates:
        try:
            path.unlink()
            removed += 1
        except FileNotFoundError:
            continue
        except OSError:
            continue
    return removed


def write_progress(progress_file: Path, slide_index: int, speaking: bool, *, clock=time.time) -> None:
    if type(slide_index) is not int or isinstance(slide_index, bool) or slide_index < 0:
        return
    atomic_write_json(Path(progress_file), {
        "active_slide_index": slide_index,
        "speaking": speaking is True,
        "updated_at": float(clock()),
    })


def _stopped(stop_event) -> bool:
    try:
        return bool(stop_event is not None and stop_event.is_set())
    except Exception:
        return False


def _wait_for_slide(g, text: str, *, started_at: float, audio_enabled: bool,
                    clock, sleep, stop_event) -> bool:
    """Wait for both readable dwell and this corner's queue drain; bounded always."""
    estimate = estimated_speech_seconds(text) if audio_enabled else MUTED_SLIDE_SECONDS
    readable_until = started_at + estimate
    timeout_at = started_at + max(VOICE_DRAIN_TIMEOUT_S, estimate + 5.0)
    try:
        observable = voice_queue_dir(g).is_dir()
    except Exception:
        observable = False
    while clock() < timeout_at:
        if _stopped(stop_event):
            return False
        now = clock()
        queue_done = True
        if audio_enabled and observable:
            try:
                queue_done = voice_items_in_flight(g) == 0
            except Exception:
                queue_done = True
        if now >= readable_until and queue_done:
            return True
        sleep(min(VOICE_DRAIN_POLL_S, max(0.02, timeout_at - now)))
    return True


def run_slide_narration(g, payload: dict, progress_file: Path, *, audio_enabled=True,
                        speaker=None, request_id=None, speech_fn=None,
                        clock=time.time, sleep=time.sleep, stop_event=None) -> dict:
    """Publish and narrate every slide once; safely cancel queued leftovers on stop."""
    try:
        validated = validate_briefing_payload(payload)
    except Exception:
        return {"status": "failed", "reason": "invalid-payload", "slides_completed": 0, "cancelled": 0}
    speak = speech_fn or speech
    completed = 0
    interrupted = False
    cancelled = 0
    try:
        for slide in validated["slides"]:
            if _stopped(stop_event):
                interrupted = True
                break
            index = slide["slide_index"]
            write_progress(progress_file, index, audio_enabled, clock=clock)
            started = float(clock())
            if audio_enabled:
                try:
                    speak(g, slide["speech_text"], audio_enabled=True, speaker=speaker,
                          request_id=(f"{request_id}:{index}" if request_id else f"slide:{index}"))
                except Exception:
                    pass
            if not _wait_for_slide(g, slide["speech_text"], started_at=started,
                                   audio_enabled=audio_enabled, clock=clock,
                                   sleep=sleep, stop_event=stop_event):
                interrupted = True
                break
            write_progress(progress_file, index, False, clock=clock)
            completed += 1
    finally:
        if _stopped(stop_event) or interrupted:
            interrupted = True
        # A terminal timeout can also leave a never-started queued item behind.
        # End-of-corner cleanup removes only those unowned queued markers; the
        # audio worker's active ``.playing`` item remains its own responsibility.
        cancelled = cancel_pending(g)
    return {
        "status": "interrupted" if interrupted else "completed",
        "slides_completed": completed,
        "slide_count": len(validated["slides"]),
        "cancelled": cancelled,
    }
