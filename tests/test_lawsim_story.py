"""Story-line narration contract for the communist law simulator.

The same deterministic one-liner feeds both the audio narration
(``lawsim_narration``) and the on-screen telop (``lawsim_view``), so these
tests pin: determinism, the 140-char cap, Japanese-only output, and coverage
of warning / terminal patterns across the whole session bank.
"""
import json

from docich.communist_law_simulator import (
    LAWS,
    METRICS,
    progress_frames,
    render_overlay,
    status_text,
)
from docich.lawsim_sessions import SESSION_BANK, session_for_index
from docich.lawsim_story import MAX_LINE, frame_story
from docich.lawsim_view import RULES_TEXT, load_payload


def _payload(data):
    """Same shape both consumers build (narration payload / view payload)."""
    overlay = render_overlay(data)
    frames = progress_frames(data)
    return {
        "title": overlay["title"],
        "republic": overlay["republic"],
        "finalStatus": overlay["finalStatus"],
        "finalStatusText": status_text(overlay["finalStatus"]),
        "initialMetrics": overlay["initialMetrics"],
        "finalMetrics": overlay["finalMetrics"],
        "rules": dict(RULES_TEXT),
        "frames": [
            {"index": f.get("index"), "kind": f.get("kind"),
             "text": f.get("text"), "heading": f.get("heading")}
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


def _bank_payloads():
    return [_payload(session_for_index(i)) for i in range(len(SESSION_BANK))]


def test_story_lines_are_deterministic():
    for payload in _bank_payloads():
        for i in range(len(payload["frames"])):
            assert frame_story(payload, i) == frame_story(payload, i)


def test_story_lines_bounded_and_japanese_only():
    for payload in _bank_payloads():
        for i, frame in enumerate(payload["frames"]):
            line = frame_story(payload, i)
            assert line.strip(), f"empty story for frame {i} ({frame.get('kind')})"
            assert len(line) <= MAX_LINE, (len(line), line)
            for key in METRICS:
                assert key not in line, (key, line)


def test_story_covers_warning_and_terminal_patterns():
    lines = []
    endings = []
    for payload in _bank_payloads():
        for i in range(len(payload["frames"])):
            line = frame_story(payload, i)
            lines.append(line)
            if payload["frames"][i].get("kind") == "end":
                endings.append(line)
    # At least one bank session trips a warning-style line.
    assert any(
        marker in line
        for line in lines
        for marker in ("闇市", "闇市場", "警告", "危険水域", "不満", "逼迫", "揺ら")
    )
    # Every session's closing line reflects its terminal pattern.
    assert len(endings) == len(SESSION_BANK)
    joined = "\n".join(endings)
    assert "達成" in joined
    assert "崩壊" in joined
    assert "未達" in joined


def test_view_payload_exposes_telop_for_every_frame(tmp_path):
    from docich.communist_law_simulator import CORNER_ID

    body = {"corner": CORNER_ID, "session_index": 0,
            "session": session_for_index(0)["session"]}
    path = tmp_path / "lawsim_session.json"
    path.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    payload = load_payload(path)
    assert len(payload["frames"]) == len(payload["turns"]) + 2
    for frame in payload["frames"]:
        assert isinstance(frame.get("telop"), str) and frame["telop"].strip()
        assert len(frame["telop"]) <= MAX_LINE
    # The telop must match the narration story line exactly.
    narration_payload = _payload(session_for_index(0))
    for i, frame in enumerate(payload["frames"]):
        assert frame["telop"] == frame_story(narration_payload, i)


def test_view_html_renders_telop_bar():
    from docich.lawsim_view import HTML

    assert 'id="telop"' in HTML
    assert "frame.telop" in HTML
