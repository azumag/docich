"""Bounded LawSim narration for the shared overlay and audio queues.

The corner manager owns *when* this runs; this module only formats facts that
the deterministic engine already verified (frames / turns / metrics / events)
and hands them to the reviewed shared sinks (overlay append_event and
enqueue_audio_text when the catalog row has audio_enabled = true).

Convention chosen (per #2812 review criteria): narration-module style (a), the
same shape as yoso / puyo / trpg / doushi / tsuitate / mystery: overlay event
injection plus a shared audio worker enqueue (catalog audio_enabled opt-in).
VM-side playback with view status sync remains the default route for the view;
this module supplies the bounded utterance text for that route.

Both sinks are best-effort: failures are fixed counters and never fail the
corner or the game switch.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from .communist_law_simulator import (
    LAWS,
    METRIC_LABELS,
    render_overlay,
    progress_frames,
    status_text,
)
from .lawsim_view import PAGE_SECONDS as FRAME_INTERVAL_SECONDS
from .overlay_queue import OVERLAY_BODY_LIMIT, OVERLAY_TITLE_LIMIT, append_event
from .trading.soren_output import enqueue_audio_text, resolve_soren_root

TITLE = "共産主義法律シミュレーター"
CONTEXT = "lawsim:session"
MAX_SPEECH = 280
#: Soren rejects a fence lifetime above 120 seconds (same bound as trpg).
FENCE_LIFETIME_S = 120


def _delta_bits(deltas):
    """Japanese-labeled, sign-prefixed metric deltas for speech/overlay."""
    bits = []
    if not isinstance(deltas, dict):
        return bits
    for key, value in deltas.items():
        try:
            if value:
                label = METRIC_LABELS.get(key, key)
                if isinstance(value, int) and not isinstance(value, bool):
                    bits.append(f"{label}{value:+d}")
                else:
                    bits.append(f"{label}{value}")
        except (TypeError, ValueError):
            continue
    return bits


def _top_delta_bits(deltas, *, limit=3):
    """Top ``limit`` non-zero metric deltas by absolute magnitude."""
    if not isinstance(deltas, dict):
        return []
    scored = []
    for key, value in deltas.items():
        try:
            magnitude = abs(float(value)) if value else 0.0
        except (TypeError, ValueError):
            continue
        scored.append((magnitude, key, value))
    scored.sort(key=lambda item: item[0], reverse=True)
    bits = []
    for _, key, value in scored[:limit]:
        if not value:
            continue
        label = METRIC_LABELS.get(key, key)
        if isinstance(value, int) and not isinstance(value, bool):
            bits.append(f"{label}{value:+d}")
        else:
            bits.append(f"{label}{value}")
    return bits


def _session_text(data, *, frame_index=None):
    if not isinstance(data, dict):
        return ""
    title = data.get("title") or "共産主義法律シミュレーター"
    republic = data.get("republic") or ""
    final_status = data.get("finalStatusText") or data.get("finalStatus") or ""
    frames = data.get("frames") if isinstance(data.get("frames"), list) else []
    turns = data.get("turns") if isinstance(data.get("turns"), list) else []
    if frame_index is not None:
        if (type(frame_index) is not int or isinstance(frame_index, bool)
                or not frames or frame_index < 0 or frame_index >= len(frames)):
            return ""
        frame = frames[frame_index]
        if not isinstance(frame, dict):
            return ""
        kind = frame.get("kind")
        if kind == "start":
            bits = [f"{title}。"]
            if republic:
                bits.append(f"{republic}。")
            text = frame.get("text") or frame.get("heading") or ""
            if text:
                bits.append(str(text))
            return " ".join(" ".join(bits).split())
        if kind == "end":
            return " ".join(str(final_status or frame.get("text") or "").split())
        turn = None
        frame_index_value = frame.get("index")
        if (type(frame_index_value) is int and not isinstance(frame_index_value, bool)):
            idx = frame_index_value - 1
            if 0 <= idx < len(turns) and isinstance(turns[idx], dict):
                turn = turns[idx]
        if turn is None:
            pos = frame_index - 1
            if 0 <= pos < len(turns) and isinstance(turns[pos], dict):
                turn = turns[pos]
        if not isinstance(turn, dict):
            return ""
        name = turn.get("lawName") or turn.get("heading")
        delta_bits = _top_delta_bits(turn.get("deltas"))
        plan_gain = turn.get("planGain")
        if isinstance(plan_gain, int) and not isinstance(plan_gain, bool) and plan_gain:
            delta_bits.append(f"計画前倒し{plan_gain:+d}")
        events = turn.get("events")
        event_bits = []
        if isinstance(events, list):
            for ev in events[:1]:
                text = ev.get("text") if isinstance(ev, dict) else str(ev)
                if text:
                    event_bits.append(f"警告: {text}。")
        parts = []
        if name:
            parts.append(f"第{turn.get('turn', frame_index)}回会議。「{name}」を可決。")
        summary = turn.get("summary")
        if isinstance(summary, str) and summary.strip():
            parts.append(f"{summary.strip()}。")
        if delta_bits:
            parts.append("効果は、" + "、".join(delta_bits) + "。")
        if event_bits:
            parts.append(" ".join(event_bits))
        return " ".join(" ".join(parts).split())
    parts = [f"{title}。{republic}。" if republic else f"{title}。"]
    if frames and isinstance(frames[0], dict):
        parts.append(str(frames[0].get("text") or frames[0].get("heading") or ""))
    for turn in turns:
        if not isinstance(turn, dict):
            continue
        name = turn.get("lawName") or turn.get("heading")
        delta_bits = _delta_bits(turn.get("deltas"))
        if name:
            parts.append(f"法案「{name}」。" + ("、".join(delta_bits) if delta_bits else ""))
        events = turn.get("events")
        if isinstance(events, list):
            for ev in events:
                text = ev.get("text") if isinstance(ev, dict) else str(ev)
                if text:
                    parts.append(f"警告: {text}。")
    if final_status:
        parts.append(str(final_status) + "。")
    text = " ".join(" ".join(parts).split())
    if len(text) > MAX_SPEECH:
        text = text[:MAX_SPEECH]
    return text


def narration_text(data, *, limit=MAX_SPEECH, frame_index=None):
    if isinstance(data, (list, tuple)):
        data = {"frames": list(data)}
    text = _session_text(data if isinstance(data, dict) else {}, frame_index=frame_index)
    if len(text) > limit:
        text = text[:limit]
    return text


def frame_narration_text(data, frame_index, *, limit=MAX_SPEECH):
    return narration_text(data, limit=limit, frame_index=frame_index)


def speech(g, text, *, context=CONTEXT, speaker=None, audio_enabled=True,
           request_id=None, runtime_fence=None):
    if not audio_enabled or not text:
        return "skipped"
    dedup_scope = CONTEXT if not request_id else f"lawsim:{request_id}"
    kwargs = {}
    if runtime_fence is not None:
        kwargs["runtime_fence"] = runtime_fence
    try:
        enqueue_audio_text(
            g,
            text,
            context=context,
            speaker=speaker or "",
            dedup_scope=dedup_scope,
            **kwargs,
        )
        return "sent"
    except Exception:
        return "failed"


def announce(g, payload, *, request_id=None, audio_enabled=False, overlay=None,
            frame_index=None, runtime_fence=None, **kwargs):
    result = {"overlay": "skipped", "speech": "skipped", "frame_index": frame_index}
    text = narration_text(payload, frame_index=frame_index)
    if overlay is not None:
        try:
            event = {
                "ts": int(time.time()),
                "category": "game",
                "level": "info",
                "title": TITLE[:OVERLAY_TITLE_LIMIT],
                "body": text[:OVERLAY_BODY_LIMIT],
            }
            if isinstance(request_id, str) and request_id:
                event["source_id"] = f"lawsim:{request_id}"
            overlay(resolve_soren_root(g), event)
            result["overlay"] = "sent"
        except Exception:
            result["overlay"] = "failed"
    if audio_enabled and text:
        result["speech"] = speech(g, text, context=CONTEXT, audio_enabled=True,
                                  request_id=request_id,
                                  runtime_fence=runtime_fence)
    return result


def announcement(g, *, request_id=None, audio_enabled=False, frame_index=None, **kwargs):
    try:
        from .lawsim_corner import (
            STATE_FILENAME, RUNTIME_IDENTITY_KEY, RUNTIME_IDENTITY_KEYS)
        from .naming import runtime_directory
        state = json.loads(
            (Path(g.state_dir) / STATE_FILENAME).read_text(encoding="utf-8")
        )
        identity = state.get(RUNTIME_IDENTITY_KEY)
        runtime_id = identity.get("runtime_id") if isinstance(identity, dict) else None
        if not isinstance(runtime_id, str) or not runtime_id:
            return {"overlay": "skipped", "speech": "skipped",
                    "frame_index": frame_index, "frame_count": 0}
        request_id = request_id or state.get("rotation_request_id")
        if not isinstance(request_id, str):
            request_id = None
        fence = None
        if isinstance(identity, dict):
            fence = {key: identity.get(key) for key in RUNTIME_IDENTITY_KEYS}
            fence["expires_at"] = time.time() + FENCE_LIFETIME_S
        kwargs.setdefault("runtime_fence", fence)
        kwargs.setdefault("overlay", append_event)
        for name in ("lawsim_session.json", "session.json"):
            path = runtime_directory(Path(g.state_dir), runtime_id) / name
            if path.exists():
                stored = json.loads(path.read_text(encoding="utf-8"))
                session_data = stored
                if isinstance(stored, dict) and isinstance(stored.get("session"), dict):
                    session_data = stored
                try:
                    overlay = render_overlay(session_data)
                    frames = progress_frames(session_data)
                    payload = {
                        "title": overlay["title"],
                        "republic": overlay["republic"],
                        "finalStatus": overlay["finalStatus"],
                        "finalStatusText": status_text(overlay["finalStatus"]),
                        "frames": [
                            {
                                "index": f.get("index"),
                                "kind": f.get("kind"),
                                "text": f.get("text"),
                                "heading": f.get("heading"),
                            }
                            for f in frames
                        ],
                        "turns": [
                            {
                                **turn,
                                "summary": LAWS[turn["lawId"]].summary
                                if turn.get("lawId") in LAWS else "",
                            }
                            for turn in overlay["turns"]
                        ],
                    }
                except Exception:
                    payload = stored.get("payload", stored) if isinstance(stored, dict) else stored
                frame_count = len(payload.get("frames", [])) if isinstance(payload, dict) else 0
                result = announce(
                    g, payload, request_id=request_id,
                    audio_enabled=audio_enabled, frame_index=frame_index, **kwargs,
                )
                if isinstance(result, dict):
                    result.setdefault("frame_index", frame_index)
                    result["frame_count"] = frame_count
                return result
    except Exception:
        pass
    return {"overlay": "skipped", "speech": "skipped",
            "frame_index": frame_index, "frame_count": 0}
