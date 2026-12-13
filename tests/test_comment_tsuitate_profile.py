"""AIついたて将棋 comment profile: safe public state only."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.comment import game_profile  # noqa: E402

LAUNCHER = ROOT / "bin" / "docich-comment-profile"


def _write_state(state_dir: Path, **overrides) -> None:
    state = {
        "schema_version": 1,
        "game": "tsuitate-view",
        "status": "active",
        "rotation_request_id": "11111111-1111-4111-8111-111111111111",
        "beta_state": "playing",
        "beta_color": "sente",
        "beta_run_matches": True,
    }
    state.update(overrides)
    (state_dir / "tsuitate_corner.json").write_text(
        json.dumps(state, ensure_ascii=False), encoding="utf-8")


def _profile(state_dir: Path):
    return game_profile.build("tsuitate-view", state_dir=state_dir)


def test_tsuitate_profile_reports_only_public_playing_facts(tmp_path):
    _write_state(tmp_path)
    profile = _profile(tmp_path)

    assert profile["schema"] == 1 and profile["game"] == "tsuitate-view"
    assert profile["persona_replace"] == [list(pair) for pair in game_profile.PERSONA_REPLACE]
    state = profile["game_state"]
    ui_memo = profile["ui_memo"]
    for text in (state, ui_memo):
        assert "AIついたて将棋" in text
        assert "対局中" in text
        assert "同志AIは先手" in text
        assert "盤面・持ち駒" in text and "非公開" in text
        assert "ソ連ゲーム" in text
        assert "snapshot_score" not in text and "next=type" not in text
        assert "建国統計はこのゲームの状況ではありません" in state
    assert "終局結果" not in state


def test_tsuitate_profile_reports_queue_and_finished_result(tmp_path):
    _write_state(tmp_path, beta_state="queued")
    queued = _profile(tmp_path)["game_state"]
    assert "対戦相手を待っています" in queued
    assert "終局結果" not in queued

    _write_state(
        tmp_path,
        beta_state="finished",
        beta_result={"outcome": "loss", "reason": "foul_limit", "moveNumber": 50},
    )
    finished = _profile(tmp_path)["game_state"]
    assert "対局は終了しています" in finished
    assert "終局結果は同志AIの負け、反則回数上限負け、50手です" in finished

    _write_state(
        tmp_path,
        beta_state="finished",
        beta_run_matches=False,
        beta_result={"outcome": "win", "reason": "checkmate", "moveNumber": 9},
    )
    assert "同志AIの勝ち" not in _profile(tmp_path)["game_state"]


def test_tsuitate_profile_marks_review_when_present(tmp_path):
    _write_state(
        tmp_path,
        beta_state="finished",
        review={"source": "replay", "kind": "fallback"},
        beta_result={"outcome": "win", "reason": "checkmate", "moveNumber": 9},
    )
    state = _profile(tmp_path)["game_state"]
    assert "感想戦を表示しています" in state
    assert "同志AIの勝ち" in state


@pytest.mark.parametrize("content", [None, "{", "[]", '{"game":"other-game"}'])
def test_tsuitate_profile_fails_closed_for_missing_corrupt_or_foreign_state(tmp_path, content):
    if content is not None:
        (tmp_path / "tsuitate_corner.json").write_text(content, encoding="utf-8")
    profile = _profile(tmp_path)

    assert profile is not None
    assert "コーナー状態は未取得です" in profile["game_state"]
    assert "コーナー状態は未取得です" in profile["ui_memo"]
    assert "同志AIは先手" not in profile["game_state"]


def test_tsuitate_profile_rejects_a_symlinked_state_file(tmp_path):
    real = tmp_path / "real.json"
    real.write_text(json.dumps({"game": "tsuitate-view", "beta_state": "playing"}), encoding="utf-8")
    (tmp_path / "tsuitate_corner.json").symlink_to(real)

    assert "コーナー状態は未取得です" in _profile(tmp_path)["game_state"]


def test_tsuitate_profile_slots_stay_within_the_shell_contract(tmp_path):
    _write_state(tmp_path)
    profile = _profile(tmp_path)
    strings = [profile["game_state"], profile["ui_memo"], profile["game_rules"],
               profile["game_rules_ja"], *profile["ops_lines"]]

    assert strings and all(isinstance(text, str) and len(text) <= 1500 for text in strings)
    assert len(profile["game_state"]) <= 600
    assert len(profile["ui_memo"]) <= 300
    for text in strings:
        assert not any(ch in text for ch in "$`\\<>\x7f")
    assert all(line.startswith("\t") for line in profile["game_rules_ja"].split("\n"))
    rules = profile["game_rules"] + profile["game_rules_ja"]
    for needle in ("300 seconds", "3 seconds", "ten fouls", "not public",
                   "300秒", "反則が10回", "非公開", "ソ連ゲームの国・併合・得点"):
        assert needle in rules
    ops = "\n".join(profile["ops_lines"])
    assert "https://beta.tsuitate.info/" in ops
    assert "https://tsuitateviewer.web.app/" in ops


def test_tsuitate_launcher_emits_valid_json(tmp_path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    _write_state(state_dir)
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    env["DOCICH_STATE_DIR"] = str(state_dir)

    result = subprocess.run([str(LAUNCHER), "tsuitate-view"], cwd=tmp_path, env=env,
                            capture_output=True, text=True, timeout=30)

    assert result.returncode == 0, result.stderr
    profile = json.loads(result.stdout)
    assert profile["game"] == "tsuitate-view"
    assert "同志AIは先手" in profile["game_state"]
    assert "https://beta.tsuitate.info/" in "\n".join(profile["ops_lines"])


def test_soren_provider_uses_tsuitate_profile_and_ops_lines(tmp_path):
    from docich.comment.sorengame_context import SorenGameContextProvider

    root = tmp_path
    (root / "canonical.json").write_text(json.dumps({
        "phase": "ready", "active": {"game": "tsuitate-view"}}), encoding="utf-8")
    _write_state(root, beta_state="playing", beta_color="gote")
    provider = SorenGameContextProvider(
        root, {"DOCICH_GAME_SWITCH_CANONICAL_FILE": str(root / "canonical.json")})
    result = provider.build(host_mode="main")

    assert "AIついたて将棋" in result.game_state_context
    assert "同志AIは後手" in result.game_state_context
    assert "snapshot_score" not in result.game_state_context
    assert "https://beta.tsuitate.info/" in result.comment_ops_context
    assert "https://tsuitateviewer.web.app/" in result.comment_ops_context


def test_active_game_hint_accepts_tsuitate_view():
    from docich.comment_classifier import active_game

    assert active_game.hint("tsuitate-view", "board") == {
        "game_active": True,
        "active_game_kind": "tsuitate-view",
        "interaction_kind": "board",
    }
    enabled, kind, interaction = active_game.settings({
        "COMMENT_ACTIVE_GAME_ENABLED": "1",
        "COMMENT_ACTIVE_GAME_KIND": "tsuitate-view",
        "COMMENT_ACTIVE_GAME_INTERACTION": "board",
    })
    assert (enabled, kind, interaction) == (True, "tsuitate-view", "board")
