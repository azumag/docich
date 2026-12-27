"""TRPG comment support: ballots are not small talk, and replies know the corner."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from docich import trpg_corner as core, trpg_session
from docich.comment import game_profile, trpg_corner_profile as trpg

ROOT = Path(__file__).resolve().parents[1]
IDENTITY = {"game": "trpg-view", "runtime_id": "g7-aabbccdd", "generation": 7,
            "lease_id": "11111111-1111-4111-8111-111111111111"}
STORY = {"id": "case", "title": "山荘の壊れた無線", "genre": "both",
         "scenes": [{"id": "s1", "text": "無線が壊れた。", "choices": ["電池を見る", "人を探す"]}],
         "climax": {"suspects": ["管理人", "登山家"], "answer": "登山家", "trick": "交換記録"}}


@pytest.fixture
def corner(tmp_path):
    """Write one corner at ``phase``; ``ended`` puts the Soviet game back on screen."""
    def write(phase, *, ended=None, ballot_ids=(), active="trpg-view"):
        state = core.new_state()
        core.start(state, STORY)
        if phase != "SCENE":
            core.open_choice(state)
        if phase in {"CLIMAX", "END"}:
            core.close_choice(state)
            core.advance_scene(state)
        if phase == "END":
            core.close_climax(state)
            core.finish(state)
        runtime = tmp_path / "runtimes" / IDENTITY["runtime_id"]
        runtime.mkdir(parents=True, exist_ok=True)
        (runtime / trpg_session.SESSION_FILE).write_text(json.dumps({
            "schema": 1, **IDENTITY, "view_identity": IDENTITY, "owners": [IDENTITY],
            "state": state, "scenario": state["scenario"], "phase_at": 1000, "polls": {},
            "ballot_ids": list(ballot_ids)}))
        (tmp_path / trpg.STATE_FILE).write_text(json.dumps({
            "status": "completed" if ended else "active", "completed_at": ended,
            "trpg_program_runtime_identity": IDENTITY}))
        (tmp_path / "game_switch.json").write_text(json.dumps(
            {"active": {"game": "sorengame" if ended else active}}))
        return tmp_path
    return write


def batch(tmp_path, *rows):
    lines, meta = tmp_path / "batch.txt", tmp_path / "meta.jsonl"
    lines.write_text("".join(f"{text}\n" for _, text in rows))
    meta.write_text("".join(json.dumps({"message_id": ident, "line": text, "line_index": i}) + "\n"
                            for i, (ident, text) in enumerate(rows)))
    return lines, meta


def test_profile_explains_numbers_and_hides_the_culprit_until_reveal(corner):
    profile = game_profile.build("trpg-view", state_dir=corner("CLIMAX"), now=1001)
    for slot in (profile["game_state"], profile["ui_memo"]):
        assert "1番=管理人、2番=登山家" in slot
        assert "枚数や注文の意味ではない" in slot and "番号か名前" in slot
        assert "正解は登山家" not in slot and "交換記録" not in slot
    assert "正解は登山家" in game_profile.build("trpg-view", state_dir=corner("END"), now=1001)["ui_memo"]
    texts = [profile["game_state"], profile["ui_memo"], profile["game_rules"],
             profile["game_rules_ja"], *profile["ops_lines"]]
    assert all(len(t) <= 1500 and not set(t) & set("$`\\<>\x7f") for t in texts)


def test_choices_are_not_offered_before_the_ballot_opens(corner):
    memo = game_profile.build("trpg-view", state_dir=corner("SCENE"), now=1001)["ui_memo"]
    assert "このあと投票を受け付ける" in memo and "1番=" not in memo
    memo = game_profile.build("trpg-view", state_dir=corner("CHOICE"), now=1001)["ui_memo"]
    assert "1番=電池を見る、2番=人を探す" in memo


def test_profile_without_a_session_still_says_a_number_is_a_ballot(tmp_path):
    profile = game_profile.build("trpg-view", state_dir=tmp_path)
    assert "進行状況は未取得" in profile["ui_memo"] and "投票" in profile["ui_memo"]


def test_recent_memo_covers_only_the_minutes_after_the_corner(corner):
    state_dir = corner("END", ended=2000)
    memo = trpg.recent_memo(state_dir, now=2060)
    assert "山荘の壊れた無線" in memo and "正解は登山家" in memo and "枚数や注文" in memo
    assert trpg.recent_memo(state_dir, now=2000 + trpg.RECENT_SECONDS + 1) == ""
    assert trpg.recent_memo(corner("CLIMAX"), now=2060) == ""
    assert trpg.recent_memo(state_dir.parent / "missing", now=2060) == ""


def test_counted_and_open_window_ballots_are_not_answered(corner, tmp_path):
    rows = [("m1", "zoumotu3: !2"), ("m2", "zoumotu3: え、、、入力で選ぶんじゃないの"),
            ("m3", "あずまぐ: 登山家"), ("", "x: 今日は寒い")]
    lines, meta = batch(tmp_path, *rows)
    assert trpg.drop_ballots(corner("CLIMAX"), lines, meta) == 2
    assert lines.read_text().splitlines() == [rows[1][1], rows[3][1]]
    assert [json.loads(r)["line_index"] for r in meta.read_text().splitlines()] == [0, 1]


def test_failed_batch_replace_restores_metadata_and_leaves_batch_aligned(corner, tmp_path, monkeypatch):
    rows = [("m1", "a: !2"), ("m2", "a: こんばんは")]
    lines, meta = batch(tmp_path, *rows)
    before_lines = lines.read_bytes()
    before_meta = meta.read_bytes()
    original_replace = trpg.os.replace
    calls = 0

    def fail_second_replace(source, target):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("simulated replace failure")
        return original_replace(source, target)

    monkeypatch.setattr(trpg.os, "replace", fail_second_replace)
    with pytest.raises(OSError):
        trpg.drop_ballots(corner("CLIMAX"), lines, meta)
    assert lines.read_bytes() == before_lines
    assert meta.read_bytes() == before_meta


def test_after_the_corner_only_counted_ballots_are_dropped(corner, tmp_path):
    lines, meta = batch(tmp_path, ("m1", "a: !2"), ("m9", "b: !2"))
    assert trpg.drop_ballots(corner("END", ended=2000, ballot_ids=["m1"]), lines, meta) == 1
    assert lines.read_text() == "b: !2\n"


def test_worker_helper_runs_the_launcher_and_is_silent_without_a_corner(corner, tmp_path):
    source = (ROOT / "scripts/comment/comment.sh").read_text()
    helper = source[source.index("_comment_trpg() {"):]
    helper = helper[:helper.index("\n}\n") + 3]
    state_dir = corner("CLIMAX")
    lines, meta = batch(tmp_path, ("m1", "a: !2"), ("m2", "a: こんばんは"))
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "DOCICH_STATE_DIR"}}
    env.update(_COMMENT_DOCICH_ROOT=str(ROOT), B=str(lines), M=str(meta),
               DOCICH_GAME_SWITCH_CANONICAL_FILE=str(state_dir / "game_switch.json"))
    script = helper + '\n_comment_trpg drop-ballots --batch "$B" --metadata "$M"'
    run = lambda: subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, timeout=30)
    assert run().stdout == "1\n"
    assert lines.read_text() == "a: こんばんは\n"
    (state_dir / trpg.STATE_FILE).unlink()
    done = run()
    assert (done.returncode, done.stdout) == (0, "")


def test_reply_flow_uses_the_filter_before_building_the_prompt():
    source = (ROOT / "scripts/comment/comment.sh").read_text()
    drop = source.index("_comment_trpg drop-ballots --batch")
    assert drop < source.index('twitch_comments_for_prompt=$(printf \'%s\' "$comment_reply_lines"')
    assert "_comment_trpg recent-memo" in source
