"""Audio-synchronized slide progression for the 時事ニュースコーナー.

One slide is published first, then its ``speech_text`` is enqueued. The next
slide is released only after the shared player's completion event for that
exact item. Queue capture/removal, timeout and text-length estimates are not
playback completion evidence; an exact item dropped without a terminal
``played`` event is retried instead of silently advancing. Only queued and
not-yet-playing ``jiji-news`` markers are cancelled on interruption; a marker
already owned by the audio worker is left untouched.
"""
from __future__ import annotations

from pathlib import Path
import hashlib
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
VOICE_PLAYBACK_TIMEOUT_S = 180.0
# Backward-compatible name used by the corner state writer.
VOICE_DRAIN_TIMEOUT_S = VOICE_PLAYBACK_TIMEOUT_S
VOICE_DRAIN_POLL_S = 0.25
PLAYED_LOG_RELATIVE_PATH = Path("tmp/.say_queue/played.log")
PLAYBACK_TAIL_SECONDS = 2.5
# VOICEVOX at roughly 1.15x speech is slower in characters/sec than a raw
# mora count once punctuation, numbers and synthesis handoff are included.
ESTIMATED_SPEECH_CHARS_PER_SEC = 7.0
ESTIMATED_SPEECH_MARGIN_S = 3.0
ESTIMATED_SPEECH_MAX_S = 130.0
MUTED_SLIDE_SECONDS = 6.0
ENQUEUE_RETRY_SECONDS = 5.0
PLAYBACK_FAILURE_STATUSES = frozenset({"failed", "skipped_meta_failure", "skipped_hanjuku_fence"})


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


def played_log_path(g) -> Path:
    return resolve_soren_root(g) / PLAYED_LOG_RELATIVE_PATH


def played_log_offset(g) -> int:
    try:
        return int(played_log_path(g).stat().st_size)
    except OSError:
        return 0


def _voice_item_base(path: Path) -> str:
    name = path.name
    for suffix in VOICE_MARKER_SUFFIXES:
        if name.endswith(suffix):
            return name[:-len(suffix)]
    return path.stem


def voice_item_snapshot(g) -> set[str]:
    """Snapshot exact queue item basenames, with both claim states unified."""
    queue = voice_queue_dir(g)
    result = set()
    for suffix in VOICE_MARKER_SUFFIXES:
        try:
            result.update(_voice_item_base(path) for path in queue.glob(f"*_{CONTEXT}{suffix}"))
        except OSError:
            continue
    return result


def find_new_voice_item(g, before: set[str], text: str) -> str | None:
    """Locate the exact item published by one serialized enqueue operation.

    The shell sink chooses a random filename, so the corner identifies its own
    item by the pre/post queue snapshot and falls back to content equality when
    another same-corner orphan is present. A very fast worker can consume the
    item before this scan; in that case no receipt target is available and the
    caller deliberately uses the conservative speech estimate.
    """
    queue = voice_queue_dir(g)
    current = voice_item_snapshot(g)
    new_names = current - set(before or ())
    candidates = []
    for suffix in VOICE_MARKER_SUFFIXES:
        try:
            candidates.extend(queue.glob(f"*_{CONTEXT}{suffix}"))
        except OSError:
            continue
    matching = []
    for path in candidates:
        base = _voice_item_base(path)
        if base not in new_names:
            continue
        matching.append(base)
    if len(set(matching)) == 1:
        return matching[0]
    clean = str(text or "").strip()
    if clean:
        for path in candidates:
            base = _voice_item_base(path)
            if base not in new_names:
                continue
            try:
                if path.read_text(encoding="utf-8").strip() == clean:
                    return base
            except OSError:
                continue
    return None


def speech_dedup_scope(request_id=None) -> str:
    return "jiji-news" if not request_id else f"jiji-news:{request_id}"


def scoped_voice_dedup_keys(scope: str, text: str) -> frozenset[str]:
    """Scoped audio dedup identities used by current and legacy shell sinks."""
    return frozenset({
        hashlib.md5(f"{scope}\n{text}".encode("utf-8")).hexdigest(),
        hashlib.md5(f"{scope}\\n{text}".encode("utf-8")).hexdigest(),
    })


def scoped_voice_dedup_key(scope: str, text: str) -> str:
    """The newline-separated scoped audio dedup identity."""
    return hashlib.md5(f"{scope}\n{text}".encode("utf-8")).hexdigest()


def find_voice_item_by_dedup_scope(g, scope: str, text: str) -> str | None:
    """Locate a queued/playing item by the sink-owned scoped dedup sidecar.

    Snapshot diffing cannot identify an item whose first enqueue happened just
    before a corner-manager restart. The shell sink persists the scoped dedup
    identity next to the payload, and that sidecar survives the worker's
    ``.txt`` → ``.playing`` rename, so it is a stable cross-restart receipt.
    """
    clean = str(text or "").strip()
    if not isinstance(scope, str) or not scope or not clean:
        return None
    expected = scoped_voice_dedup_keys(scope, clean)
    queue = voice_queue_dir(g)
    candidates = []
    for suffix in VOICE_MARKER_SUFFIXES:
        try:
            candidates.extend(queue.glob(f"*_{CONTEXT}{suffix}"))
        except OSError:
            continue
    for path in candidates:
        try:
            sidecar = path.with_suffix(".dedup_key")
            if sidecar.read_text(encoding="utf-8").strip() not in expected:
                continue
            if path.read_text(encoding="utf-8").strip() != clean:
                continue
            return _voice_item_base(path)
        except OSError:
            continue
    return None


def voice_item_in_flight(g, item_name: str) -> bool:
    if not isinstance(item_name, str) or not item_name:
        return False
    queue = voice_queue_dir(g)
    return any((queue / f"{item_name}{suffix}").exists() for suffix in VOICE_MARKER_SUFFIXES)


def playback_event_status(g, item_name: str, *, offset: int = 0) -> str | None:
    """Return the newest terminal say-queue event for this exact playing file.

    ``say_enqueue`` writes ``played.log`` only after its owned player command
    finishes (or fails). The queue consumer passes the claimed ``.playing``
    path, so basename equality is sufficient across relative/absolute spellings
    while the nanosecond/random queue filename keeps collisions impossible.
    """
    if not isinstance(item_name, str) or not item_name:
        return None
    target = item_name if item_name.endswith(".playing") else f"{item_name}.playing"
    try:
        path = played_log_path(g)
        size = int(path.stat().st_size)
        start = int(offset) if type(offset) is int and 0 <= offset <= size else 0
        with path.open("rb") as stream:
            stream.seek(start)
            lines = stream.read().decode("utf-8", errors="ignore").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        parts = line.strip().split()
        if len(parts) < 4 or parts[1] not in {"played", "failed", "skipped_meta_failure", "skipped_hanjuku_fence"}:
            continue
        if Path(parts[-1]).name == target:
            return parts[1]
    return None


def playback_timeout_seconds(text: str) -> float:
    estimate = estimated_speech_seconds(text)
    return max(VOICE_PLAYBACK_TIMEOUT_S, estimate * 2.0 + 20.0)


def speech(g, text, *, audio_enabled=True, speaker=None, request_id=None,
           generation_model="") -> str:
    if not audio_enabled or not isinstance(text, str) or not text.strip():
        return "skipped"
    if _speech_text_machine_like(text):
        return "skipped"
    text = sanitize_speech_text(text)
    if not text or _speech_text_abnormal(text):
        return "skipped"
    scope = speech_dedup_scope(request_id)
    try:
        enqueue_kwargs = ({"generation_model": generation_model}
                          if isinstance(generation_model, str) and generation_model else {})
        enqueue_audio_text(g, text, context=CONTEXT, speaker=speaker or "", dedup_scope=scope,
                           **enqueue_kwargs)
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


def playback_wait_status(g, pending: dict, *, clock=time.time) -> str:
    """Return ``pending``, ``finished`` or ``failed`` for one slide's narration.

    Exact queue receipts require the player's durable terminal event. Queue
    capture, queue removal, timeout and the text-length estimate are never
    playback-completion evidence: if the exact item disappears without a
    ``played`` event, the slide is treated as unspoken so the caller can retry
    it instead of silently advancing. Legacy ``queue``/``estimate`` states keep
    their conservative fallback so pre-upgrade state files cannot deadlock.
    """
    now = clock()
    timeout_at = pending.get("timeout_at")
    timed_out = type(timeout_at) in (int, float) and now >= timeout_at
    fallback_until = pending.get("fallback_until")
    fallback_done = type(fallback_until) not in (int, float) or now >= fallback_until
    item_name = pending.get("queue_name")
    if pending.get("wait") == "playback" and isinstance(item_name, str) and item_name:
        try:
            status = playback_event_status(
                g, item_name, offset=pending.get("played_log_offset", 0))
        except Exception:
            status = None
        if status == "played":
            return "finished"
        if status in PLAYBACK_FAILURE_STATUSES:
            return "failed"
        try:
            in_flight = voice_item_in_flight(g, item_name)
        except Exception:
            in_flight = False
        if in_flight:
            return "pending"
        # The worker removes a finished item only after say_enqueue has written
        # its terminal event. Therefore disappearance without that event means
        # the item was dropped before playback or the player failed before it
        # could report; neither proves that the slide was read aloud.
        return "failed"
    if pending.get("wait") == "queue":
        # Compatibility with state files written before exact receipts existed:
        # queue drain alone is not enough; it is only the second half of the
        # conservative fallback.
        try:
            queue_done = voice_items_in_flight(g) == 0
        except Exception:
            queue_done = True
        return "finished" if (fallback_done or timed_out) and queue_done else "pending"
    return "finished" if fallback_done or timed_out else "pending"


def playback_wait_finished(g, pending: dict, *, clock=time.time) -> bool:
    """Whether one slide may advance without treating queue capture as playback."""
    return playback_wait_status(g, pending, clock=clock) == "finished"


def _wait_for_slide(g, text: str, *, started_at: float, audio_enabled: bool,
                    clock, sleep, stop_event, queue_name=None, played_log_offset=0) -> bool:
    """Wait for exact playback evidence or the bounded conservative fallback."""
    estimate = estimated_speech_seconds(text) if audio_enabled else MUTED_SLIDE_SECONDS
    timeout_at = started_at + (playback_timeout_seconds(text) if audio_enabled else estimate + 5.0)
    pending = {
        "wait": "playback" if audio_enabled and queue_name else "estimate",
        "queue_name": queue_name,
        "played_log_offset": played_log_offset,
        "fallback_until": started_at + estimate,
        "timeout_at": timeout_at,
    }
    while clock() < timeout_at:
        if _stopped(stop_event):
            return False
        status = playback_wait_status(g, pending, clock=clock)
        if status == "finished":
            return True
        if status == "failed" and pending.get("wait") == "playback":
            return False
        sleep(min(VOICE_DRAIN_POLL_S, max(0.02, timeout_at - clock())))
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
            queue_name = None
            log_offset = 0
            if audio_enabled:
                try:
                    before_items = voice_item_snapshot(g)
                    log_offset = played_log_offset(g)
                    speak_kwargs = ({"generation_model": validated.get("generation_model", "")}
                                    if speech_fn is None else {})
                    speak(g, slide["speech_text"], audio_enabled=True, speaker=speaker,
                          request_id=(f"{request_id}:{index}" if request_id else f"slide:{index}"),
                          **speak_kwargs)
                    queue_name = find_new_voice_item(g, before_items, sanitize_speech_text(slide["speech_text"]))
                except Exception:
                    pass
            if not _wait_for_slide(g, slide["speech_text"], started_at=started,
                                   audio_enabled=audio_enabled, clock=clock,
                                   sleep=sleep, stop_event=stop_event,
                                   queue_name=queue_name, played_log_offset=log_offset):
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
    if not interrupted and audio_enabled and completed == len(validated["slides"]):
        sleep(PLAYBACK_TAIL_SECONDS)
    return {
        "status": "interrupted" if interrupted else "completed",
        "slides_completed": completed,
        "slide_count": len(validated["slides"]),
        "cancelled": cancelled,
        "playback_tail_seconds": PLAYBACK_TAIL_SECONDS if audio_enabled else 0.0,
    }
