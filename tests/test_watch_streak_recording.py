"""The chat fetch path records watch-streak comment lines into the ledger."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def _run_helper(tmp_path, outfile, source="twitch"):
    state = tmp_path / "run"
    script = (
        'log(){ :; }; '
        f'source {str(ROOT / "scripts/comment/comment.sh")!r}; '
        f'_record_watch_streak_from_comments {source!r} {str(outfile)!r}'
    )
    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        "COMMENT_WATCH_STREAK_STATE_DIR": str(state),
    }
    result = subprocess.run(
        ["bash", "-c", script], cwd=ROOT, env=env,
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return state


def test_watch_streak_helper_records_twitch_lines_and_ignores_other_sources(tmp_path):
    outfile = tmp_path / "twitch_comments.txt"
    outfile.write_text(
        "[視聴記録] nimdavirus: 51連続視聴を達成しました\n"
        "[視聴記録] alice: 120連続視聴を達成しました\n"
        "alice: 通常コメント\n",
        encoding="utf-8",
    )
    state = _run_helper(tmp_path, outfile)
    ledger = json.loads((state / "watch_streak_leaderboard.json").read_text(encoding="utf-8"))
    assert ledger["schema"] == 1
    assert ledger["viewers"]["alice"]["streak"] == 120
    assert ledger["viewers"]["nimdavirus"]["streak"] == 51

    # Non-Twitch sources do not update the Twitch watch-streak ledger.
    other = tmp_path / "other.txt"
    other.write_text("[視聴記録] bob: 9連続視聴を達成しました\n", encoding="utf-8")
    _run_helper(tmp_path, other, source="kick")
    ledger = json.loads((state / "watch_streak_leaderboard.json").read_text(encoding="utf-8"))
    assert "bob" not in ledger["viewers"]


def test_chat_fetch_paths_invoke_the_recorder():
    comment = (ROOT / "scripts/comment/comment.sh").read_text(encoding="utf-8")
    policy = (ROOT / "scripts/comment/comment_runtime_policy.sh").read_text(encoding="utf-8")
    worker = (ROOT / "scripts/comment/chat_worker.sh").read_text(encoding="utf-8")
    assert '_record_watch_streak_from_comments "$viewer_chat_source" "$viewer_chat_outfile"' in comment
    assert "_record_watch_streak_from_comments twitch 'tmp/twitch_comments.txt'" in policy
    assert "_record_watch_streak_from_comments twitch 'tmp/twitch_comments.txt'" in worker
