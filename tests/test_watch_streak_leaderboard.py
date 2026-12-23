"""Offline contract tests for the watch-streak leaderboard ledger."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich import watch_streak_leaderboard as lb  # noqa: E402


def test_initial_value_is_nimdavirus_fifty():
    ledger = lb.new_ledger()
    assert lb.ranking(ledger) == [
        {"rank": 1, "user_name": "nimdavirus", "streak": 50},
    ]


def test_parse_line_accepts_watch_streak_and_ignores_other_lines():
    assert lb.parse_line("[視聴記録] nimdavirus: 50連続視聴を達成しました") == ("nimdavirus", 50)
    # NFKC normalization handles fullwidth digits/colon from chat normalization.
    assert lb.parse_line("[視聴記録] Ａｌｉｃｅ：５０連続視聴を達成しました") == ("Alice", 50)
    # Pending envelopes keep metadata before a tab; only the final field is parsed.
    assert lb.parse_line("id=\tuser-id=\tlogin=\tdisplay=\tflags=\t[視聴記録] bob: 7連続視聴を達成しました") == ("bob", 7)
    # Generic milestones without a number and ordinary chat are not guessed.
    assert lb.parse_line("[視聴記録] bob: 連続視聴記録を達成しました") is None
    assert lb.parse_line("alice: こんにちは") is None
    assert lb.parse_line("[視聴記録] bob: 0連続視聴を達成しました") is None
    assert lb.parse_line("[視聴記録] : 5連続視聴を達成しました") is None


def test_record_lines_updates_ranking_and_keeps_latest_value(tmp_path):
    state = tmp_path / "run"
    lines = [
        "[視聴記録] nimdavirus: 51連続視聴を達成しました",
        "[視聴記録] Alice: 120連続視聴を達成しました",
        "[視聴記録] bob: 80連続視聴を達成しました",
        "[視聴記録] Alice: 10連続視聴を達成しました",  # reset: latest value wins
        "ordinary chat line",
    ]
    assert lb.record_lines(state, lines, now=1000) == 4
    data = lb.board(state, clock=lambda: 2000.0)
    assert data["ok"] is True and data["updated_at"] == 2000
    assert data["viewers"] == 3
    assert data["ranking"] == [
        {"rank": 1, "user_name": "bob", "streak": 80},
        {"rank": 2, "user_name": "nimdavirus", "streak": 51},
        {"rank": 3, "user_name": "Alice", "streak": 10},
    ]
    # Replaying the same lines is idempotent and does not rewrite the file.
    path = state / lb.FILE
    before = path.read_bytes()
    assert lb.record_lines(state, lines, now=2000) == 4
    assert path.read_bytes() == before


def test_ranking_bounds_ties_and_corrupt_ledger_fails_closed(tmp_path):
    state = tmp_path / "run"
    assert lb.record_lines(state, [
        "[視聴記録] bob: 50連続視聴を達成しました",
        "[視聴記録] carol: 50連続視聴を達成しました",
    ], now=1) == 2
    rows = lb.board(state, limit=2)["ranking"]
    assert [row["user_name"] for row in rows] == ["bob", "carol"]
    with pytest.raises(lb.WatchStreakError):
        lb.board(state, limit=0)
    with pytest.raises(lb.WatchStreakError):
        lb.board(state, limit=lb.MAX_LIMIT + 1)

    (state / lb.FILE).write_text("{broken", encoding="utf-8")
    with pytest.raises(lb.WatchStreakError):
        lb.board(state)
    with pytest.raises(lb.WatchStreakError):
        lb.record_lines(state, ["[視聴記録] alice: 5連続視聴を達成しました"])


def test_cli_record_lines_and_show(tmp_path):
    state = tmp_path / "run"
    batch = tmp_path / "twitch_comments.txt"
    batch.write_text(
        "[視聴記録] nimdavirus: 60連続視聴を達成しました\n"
        "[視聴記録] alice: 75連続視聴を達成しました\n",
        encoding="utf-8",
    )
    assert lb.main(["record-lines", "--state-dir", str(state), "--file", str(batch)]) == 0
    ledger = lb.load(state / lb.FILE)
    assert lb.ranking(ledger)[0] == {"rank": 1, "user_name": "alice", "streak": 75}
    assert lb.ranking(ledger)[1]["streak"] == 60
    # A malformed ledger makes the CLI fail closed without overwriting it.
    (state / lb.FILE).write_text("not-json", encoding="utf-8")
    assert lb.main(["record-lines", "--state-dir", str(state), "--file", str(batch)]) == 1
    assert (state / lb.FILE).read_text(encoding="utf-8") == "not-json"
