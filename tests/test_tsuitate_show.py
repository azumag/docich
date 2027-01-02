"""The 衝立将棋 感想戦 show: kifu payload, pacing and the view projection."""
from __future__ import annotations

import json
from pathlib import Path
import sys
from types import SimpleNamespace
import uuid

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich import shogi_board as sb  # noqa: E402
from docich import tsuitate_show as show  # noqa: E402
from docich import tsuitate_view as view  # noqa: E402

SEQUENCE = [
    {"usi": "7g7f", "by": "sente", "ms": 120},
    {"usi": "3c3d", "by": "gote", "ms": 300},
    {"usi": "8h2b+", "by": "sente", "ms": 900},
    {"usi": "3a2b", "by": "gote", "ms": 1500},
    {"usi": "B*5b", "by": "sente", "ms": 4200},
]


def _kifu():
    annotated = sb.annotate(SEQUENCE)
    assert len(annotated) == 5
    return annotated


def _payload(**overrides):
    payload = show.build_show(
        _kifu(), color="sente", opponent="kakuren_bot",
        result={"outcome": "win", "reason": "checkmate", "moveNumber": 5},
        request_id="req-1", runtime_id="g4-a1b2c3d4", generation=4)
    payload.update(overrides)
    return payload


def test_chunk_ranges_cover_every_move_with_a_bounded_count():
    assert show.chunk_ranges(0) == []
    assert show.chunk_ranges(3) == [(1, 3)]
    assert show.chunk_ranges(12) == [(1, 6), (7, 12)]
    ranges = show.chunk_ranges(94)
    assert ranges[0][0] == 1 and ranges[-1][1] == 94
    assert len(ranges) <= show.MAX_CHUNKS + 1  # bounded, and no gaps
    for (_, end), (start, _) in zip(ranges, ranges[1:]):
        assert start == end + 1
    with pytest.raises(show.ShowError):
        show.chunk_ranges(-1)


def test_fallback_chunk_text_explains_a_turning_point_and_a_comparison():
    text = show.fallback_chunk_text(_kifu(), 1, 5)

    assert "3手目▲2二角成" in text
    assert "焦点は" not in text
    assert "後で打つ選択肢を得ています" not in text
    assert "4手目△同銀で取り返され" in text
    assert "交換の代償" in text and "比較候補" in text
    assert "最善手は判定していません" in text
    assert "▲7六歩、△3四歩" not in text
    assert len(text) <= show.MAX_CHUNK_SPEECH
    assert show.fallback_chunk_text(_kifu(), 9, 12) == ""


def test_chunk_facts_are_the_models_only_input():
    facts = show.chunk_facts(_kifu(), 1, 5)

    assert "対象: 1手目から5手目まで" in facts
    assert '"focus": 3' in facts
    assert "比較候補" in facts and "交換の代償" in facts
    assert "当時の見え方や最善手は判定していません" in facts
    assert "board" not in facts and "finalSfen" not in facts


def test_build_show_is_bounded_and_carries_the_board_per_move():
    payload = _payload()

    assert payload["move_count"] == 5 and payload["index"] == 0
    assert payload["done"] is False
    assert payload["moves"][2]["notation"] == "▲2二角成"
    assert all(len(move["board"]) == 162 for move in payload["moves"])
    assert payload["moves"][2]["hands"] == {"sente": {"B": 1}, "gote": {}}
    assert payload["moves"][3]["hands"] == {"sente": {"B": 1}, "gote": {"B": 1}}
    assert payload["moves"][4]["hands"] == {"sente": {}, "gote": {"B": 1}}
    assert payload["runtime_id"] == "g4-a1b2c3d4" and payload["generation"] == 4
    assert payload["result"]["outcome"] == "win"
    with pytest.raises(show.ShowError):
        show.build_show([], color="sente")
    with pytest.raises(show.ShowError):
        show.build_show(_kifu() * (show.MAX_SHOW_MOVES + 1), color="sente")


def test_build_show_bounds_each_hand_snapshot():
    moves = _kifu()
    moves[0]["hands"] = {
        "sente": {"B": 2, "X": 9, "P": 19, "S": -1, "G": True},
        "gote": {"R": "2"},
        "white": {"B": 99},
    }

    payload = show.build_show(moves, color="sente")

    assert payload["moves"][0]["hands"] == {"sente": {"B": 2}, "gote": {}}


def test_write_and_read_show_are_bounded_and_runtime_pinned(tmp_path):
    payload = _payload()
    show.write_show(tmp_path, payload, index=3)

    read = show.read_show(tmp_path, runtime_id="g4-a1b2c3d4", generation=4)
    assert read is not None and read["index"] == 3
    # Another generation, another request or a missing file is never rendered.
    assert show.read_show(tmp_path, runtime_id="g4-other", generation=4) is None
    assert show.read_show(tmp_path, runtime_id="g4-a1b2c3d4", generation=5) is None
    assert show.read_show(tmp_path, runtime_id="g4-a1b2c3d4", generation=4,
                          request_id="req-2") is None
    assert show.read_show(tmp_path / "missing") is None

    # Corrupt, oversized and drifted payloads fail closed.
    path = tmp_path / show.SHOW_FILENAME
    path.write_bytes(b"{not json")
    assert show.read_show(tmp_path) is None
    path.write_bytes(b"x" * (show.MAX_SHOW_BYTES + 1))
    assert show.read_show(tmp_path) is None
    path.write_text(json.dumps({"schema": show.SHOW_SCHEMA, "kind": "other"}), encoding="utf-8")
    assert show.read_show(tmp_path) is None


def test_write_show_is_atomic_and_never_leaves_a_temp_file(tmp_path):
    payload = _payload()
    show.write_show(tmp_path, payload, index=1)
    show.write_show(tmp_path, payload, index=2)

    assert [path.name for path in tmp_path.iterdir()] == [show.SHOW_FILENAME]
    assert show.read_show(tmp_path)["index"] == 2
    with pytest.raises(show.ShowError):
        show.write_show(tmp_path / "missing", payload)


def test_build_show_carries_a_bounded_verified_status_strip():
    status = {"rating": "1005→1003", "clock": "同志AI計9秒 / 相手計66秒",
              "fouls": "同志AI10回 / 相手0回", "shapes": "成り8回 / 打ち13回",
              "junk": "x" * 200}
    payload = show.build_show(_kifu(), color="sente", status=status)

    # Unknown keys and over-long values never reach the bounded payload.
    assert payload["status"] == {"rating": "1005→1003", "clock": "同志AI計9秒 / 相手計66秒",
                                 "fouls": "同志AI10回 / 相手0回", "shapes": "成り8回 / 打ち13回"}
    assert show.build_show(_kifu(), color="sente")["status"] is None
    for broken in (None, "同志AIの勝ち", {"rating": 1005}, {"rating": "x" * (show.STATUS_VALUE_LIMIT + 1)}):
        assert show.build_show(_kifu(), color="sente", status=broken)["status"] is None


def test_show_view_projects_the_status_for_the_review_screen():
    payload = _payload(status={"rating": "1005→1003", "junk": "drop me"})
    projection = show.show_view(payload)

    assert projection["status"] == {"rating": "1005→1003"}
    # A drifted payload can never smuggle an unbounded status through.
    assert show.show_view(_payload(status="x"))["status"] is None


def test_show_view_projects_only_bounded_fields():
    payload = _payload(commentary={"1": "立ち上がりです。", "7": "x" * 500})
    payload["index"] = 4
    projection = show.show_view(payload)

    assert projection["active"] is True and projection["index"] == 4
    assert projection["move_count"] == 5
    assert projection["opponent"] == "kakuren_bot"
    assert projection["result"]["outcome"] == "win"
    assert "moves" not in projection  # the kifu itself is served separately
    assert show.show_view(None) is None
    assert show.show_view({"index": "x"})["index"] == 0


def test_step_plan_paces_each_chunk_and_falls_back_for_missing_text():
    payload = _payload(commentary={"1": "立ち上がりです。"})
    plan = show.step_plan(payload, step_seconds=2.0)

    assert plan[0]["start"] == 1 and plan[0]["end"] == 5
    assert plan[0]["text"] == "立ち上がりです。"
    assert plan[0]["at"] == 0.0
    assert show.step_plan({"moves": []}) == []


# --- view projection -------------------------------------------------------

def test_status_projection_serves_the_review_for_this_runtime(tmp_path, monkeypatch):
    payload = _payload()
    show.write_show(tmp_path, payload, index=2)
    monkeypatch.setattr(view, "call_beta_control", lambda *_: {
        "state": "finished", "runId": "req-1", "gameId": "fixtureGame01",
        "brainVersion": "v", "completedGames": 1, "reservedGames": 1,
        "stopRequested": False, "readyForNextRun": True,
        "playerView": None, "gameResult": None,
    })

    projected = view.status_projection("g4-a1b2c3d4", 4, "lease", state_dir=tmp_path)
    assert projected["review"]["active"] is True
    assert projected["review"]["index"] == 2

    # Another runtime never sees this show, and no state dir means no review.
    other = view.status_projection("g9-other", 4, "lease", state_dir=tmp_path)
    assert other["review"] is None
    assert view.status_projection("g4-a1b2c3d4", 4, "lease")["review"] is None


def test_view_page_renders_the_board_and_the_kifu():
    html = view.HTML

    assert 'id="kifu"' in html
    assert 'fetch("/api/tsuitate/kifu"' in html
    assert "class=\"board\"" in html and "class=\"moves\"" in html
    assert "renderKifu" in html and "currentComment" in html
    # The kifu only appears when the corner published one for this runtime.
    assert 'show&&show.active' in html
    # The live board is still never sent to the browser outside the show.
    assert "yourPieces" not in html and "yourHand" not in html


def test_view_script_is_valid_javascript(tmp_path):
    """Regression: the served page must parse, or it never calls refresh().

    A quoting mistake in the view's script left the broadcast stuck on
    「接続確認中…」 because the whole script failed to parse.  The check runs the
    real interpreter when node is available.
    """
    import re
    import shutil
    import subprocess

    script = re.search(r"<script>(.*?)</script>", view.HTML, re.S)
    assert script is not None
    body = script.group(1)
    assert "refresh()" in body and "/api/tsuitate" in body
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not available")
    path = tmp_path / "view.js"
    path.write_text(body, encoding="utf-8")
    check = subprocess.run([node, "--check", str(path)], capture_output=True, text=True)
    assert check.returncode == 0, check.stderr


def test_transient_control_failure_keeps_last_verified_projection_briefly():
    """One loopback/control hiccup must not erase already verified spectator state.

    The view polls every second and labels clocks as sampled at acquisition time;
    keeping that projection for at most five seconds avoids a visible full-frame
    flicker while still failing closed when the control connection is really down.
    """
    import re
    import shutil
    import subprocess

    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not available")
    script = re.search(r"<script>(.*?)</script>", view.HTML, re.S)
    assert script is not None
    runner = ROOT / "tests" / "fixtures" / "tsuitate_view" / "refresh_contract.js"
    result = subprocess.run(
        [node, str(runner)], input=json.dumps({"script": script.group(1)}),
        text=True, capture_output=True, timeout=15,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _foul(**overrides):
    card = {"moveNumber": 3, "side": "sente", "usi": "P*5c", "from_sq": None,
            "to_sq": "5c", "notation": "▲5三歩打", "actor": "同志AI",
            "reason": "occupied_drop", "reason_label": "駒のあるマスへの駒打ち",
            "commentary": "3手目の前、同志AIが▲5三歩打としました。",
            "note": "同志AI ▲5三歩打 — 駒のあるマスへの駒打ち（5三に相手の歩がいた）"}
    card.update(overrides)
    return card


def _ending(**overrides):
    ending = {"active": False, "reason": "checkmate", "label": "詰み",
              "text": "ここで詰みです。", "king_sq": "5a", "attacker_sq": "2b"}
    ending.update(overrides)
    return ending


def test_show_carries_bounded_foul_cards_and_the_ending_state(tmp_path):
    payload = show.build_show(_kifu(), color="sente", fouls=[_foul(), _foul(moveNumber=0), "bad"],
                              ending=_ending())

    assert payload["active_foul"] is None
    assert isinstance(payload["initial_board"], str) and len(payload["initial_board"]) == 162
    assert len(payload["fouls"]) == 1
    assert payload["fouls"][0]["to_sq"] == "5c"
    assert payload["fouls"][0]["note"].startswith("同志AI ▲5三歩打")
    assert payload["ending"]["label"] == "詰み" and payload["ending"]["active"] is False

    show.write_show(tmp_path, payload, index=2, active_foul=payload["fouls"][0])
    loaded = show.read_show(tmp_path)
    assert loaded["active_foul"]["moveNumber"] == 3
    ending = dict(payload["ending"], active=True)
    show.write_show(tmp_path, payload, index=5, ending=ending, done=True)
    loaded = show.read_show(tmp_path)
    assert loaded["ending"]["active"] is True and loaded["ending"]["king_sq"] == "5a"

    projection = show.show_view(loaded)
    assert projection["fouls"][0]["usi"] == "P*5c"
    assert projection["active_foul"]["reason_label"] == "駒のあるマスへの駒打ち"
    assert projection["ending"]["text"] == "ここで詰みです。"


def test_build_show_marks_moves_that_give_check():
    moves = sb.annotate([
        {"usi": "7g7f", "by": "sente"},
        {"usi": "3c3d", "by": "gote"},
        {"usi": "8h3c+", "by": "sente"},
    ])

    payload = show.build_show(moves, color="sente")

    assert [move["check"] for move in payload["moves"]] == [False, False, True]
    assert "foul.note||" in view.HTML
    assert "if(move.check)return" in view.HTML


def test_foul_note_is_optional_and_bounded():
    long_note = _foul(note="x" * (show.MAX_FOUL_NOTE + 1))
    payload = show.build_show(_kifu(), color="sente", fouls=[long_note])
    assert "note" not in payload["fouls"][0]

    no_note = _foul()
    no_note.pop("note", None)
    payload = show.build_show(_kifu(), color="sente", fouls=[no_note])
    assert "note" not in payload["fouls"][0]


def test_foul_and_ending_projection_drop_drifted_fields(tmp_path):
    payload = show.build_show(
        _kifu(), color="sente",
        fouls=[_foul(moveNumber=999, usi="P*5c"), _foul(to_sq="zz", commentary="x" * 300)],
        ending=_ending(text="x" * 300, king_sq="zz"))

    # Too-long commentary drops the whole card; an unknown square alone is nulled.
    assert payload["fouls"] == []
    assert payload["ending"] is None

    valid = _foul(to_sq="zz")
    payload = show.build_show(_kifu(), color="sente", fouls=[valid], ending=_ending(king_sq="zz"))
    assert payload["fouls"][0]["to_sq"] is None
    assert payload["ending"]["king_sq"] is None
