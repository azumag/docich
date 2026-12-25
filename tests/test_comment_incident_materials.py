"""Repair material attached to auto-filed Issues.  Offline: git/gh are fakes."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess

import pytest

from docich.comment_classifier import incident_issue as ii
from docich.comment_classifier import incident_materials as im

ROOT = Path(__file__).resolve().parents[1]
SHA = "0123456789abcdef0123456789abcdef01234567"


def fake_git(args):
    return SHA if args[0] == "rev-parse" else "abc1234 2026-12-26T00:00:00+09:00 fix: x (#1)"


def document(**extra):
    return {
        "corners": {"corner_rotation": {"present": True, "status": "waiting"},
                    "game_switch": {"active_game": "hanjuku-speedrun", "phase": "ready"}},
        "workers": {"running": 8, "expected": 9, "required_down": ["audio_worker", "bad name\n#"],
                    "paused": []},
        "ai": {"attempts_15m": 5, "failures_15m": 2, "all_failed_15m": 1, "rate_limits_15m": 0},
        **extra,
    }


def test_symptom_paths_exist_and_cover_every_symptom():
    assert set(im.SYMPTOM_PATHS) == set(ii.SYMPTOM_LABELS)
    for path in {p for paths in im.SYMPTOM_PATHS.values() for p in paths}:
        assert (ROOT / path).exists(), path


@pytest.mark.parametrize("game", [
    "hanjuku-hero", "hanjuku-speedrun", "sorengame", "nethack", "mystery-view",
    "yosou-view", "tsuitate-view", "ai-civilization-observer-view"])
def test_known_games_resolve_to_source_paths(game):
    paths = im.game_paths(game)
    assert any(p.startswith(("src/docich/", "games/")) for p in paths)
    assert len(paths) <= im.MAX_PATHS


def test_brief_names_game_commit_code_and_completion():
    text = "\n".join(im.brief_lines(("video",), "hanjuku-speedrun", git=fake_git))
    assert "`hanjuku-speedrun`" in text
    assert f"/commit/{SHA}" in text
    assert "`src/docich/hanjuku_speedrun`" in text
    assert "`src/docich/stream_supervisor.py`" in text
    assert "fix: x (#1)" in text.split("```text")[1].split("```")[0]
    assert "完了条件" in text


def test_brief_can_omit_commit_subjects_for_safe_fallbacks():
    text = "\n".join(im.brief_lines(("video",), "hanjuku-speedrun", git=fake_git,
                                    include_commit_log=False))
    assert "修正の手がかり" in text
    assert "`src/docich/hanjuku_speedrun`" in text
    assert "関連コードの直近の変更" not in text
    assert "fix: x (#1)" not in text


def test_brief_says_what_could_not_be_read():
    text = "\n".join(im.brief_lines(("other",), "../../etc", git=lambda _args: ""))
    assert "etc" not in text
    assert text.count("取得できず") == 2


def test_active_game_reads_only_a_valid_id(tmp_path):
    path = tmp_path / "game_switch.json"
    path.write_text(json.dumps({"active": {"game": "nethack"}}), encoding="utf-8")
    assert im.active_game(str(path)) == "nethack"
    path.write_text(json.dumps({"active": {"game": "x\n## injected"}}), encoding="utf-8")
    assert im.active_game(str(path)) is None
    path.write_text("[]", encoding="utf-8")
    assert im.active_game(str(path)) is None
    assert im.active_game(str(tmp_path / "missing")) is None


def test_material_is_in_the_issue_and_survives_the_real_scan(tmp_path):
    report = ii.reports([{"category": ii.CATEGORY, "comment": "画面が固まった", "user": "v"}],
                        source="twitch", now=1_800_000_000, game="nethack")[0]
    assert "修正の手がかり" in report.body and "修正の手がかり" in report.safe_body
    path = tmp_path / "body.md"
    path.write_text(report.body, encoding="utf-8")
    assert ii._scan_clean(str(path)) is True
    path.write_text(report.safe_body, encoding="utf-8")
    assert ii._scan_clean(str(path)) is True


def test_diagnostics_body_publishes_only_fixed_values():
    body = im.diagnostics_body(document(
        secret_section={"raw": "do-not-publish"},
        hanjuku_tactical={"status": "ok", "chapter": 5, "age_sec": 3, "policy": {
            "recent_decisions": [{"decision": "order_start"}, {"decision": "Bad Text"}]}},
    ), captured="2026-12-26T00:00:00Z")
    assert "active_game: hanjuku-speedrun" in body
    assert "稼働 8 / 9" in body and "audio_worker" in body
    assert "bad name" not in body and "do-not-publish" not in body
    assert "失敗 2" in body
    assert "chapter=5" in body
    assert "recent_decisions: order_start\n" in body
    assert body.count("```") % 2 == 0


def test_unusable_diagnostics_are_not_presented_as_state():
    assert im.diagnostics_body({"corners": {}}, captured="now") is None


def test_main_reports_a_failed_collection(monkeypatch):
    sent = {}
    monkeypatch.setattr(im, "collect", lambda _root: None)
    monkeypatch.setattr(im, "append_comment",
                        lambda repo, issues, body: sent.update(issues=issues, body=body) or len(issues))
    assert im.main(["--repo", "azumag/docich", "--issues", "12,x,13",
                    "--soren-root", "/nowhere"]) == 0
    assert sent["issues"] == ["12", "13"]
    assert "取得できませんでした" in sent["body"]


def test_comment_scan_rejection_posts_a_fixed_omission_notice():
    calls = []

    def run(args, **_kwargs):
        body = Path(args[-1]).read_text(encoding="utf-8")
        calls.append((args, body))
        return subprocess.CompletedProcess(args, 0)

    secret = "ghp_" + "A1b2C3d4E5f6" * 3
    assert im.append_comment("azumag/docich", ["1"], secret, run=run) == 1
    assert len(calls) == 1
    assert secret not in calls[0][1]
    assert calls[0][1] == im.SCAN_REJECTION_BODY
    assert "投稿前スキャン" in calls[0][1]

    calls.clear()
    assert im.append_comment("azumag/docich", ["1", "2"], "clean", run=run) == 2
    assert [call[0][3] for call in calls] == ["1", "2"]
    assert all(call[1] == "clean" for call in calls)


def test_fixed_scan_rejection_notice_survives_the_real_scan(tmp_path):
    path = tmp_path / "body.md"
    path.write_text(im.SCAN_REJECTION_BODY, encoding="utf-8")
    assert ii._scan_clean(str(path)) is True


def test_fixed_scan_rejection_notice_can_be_posted_when_scanner_is_unavailable(monkeypatch):
    def unavailable(_name):
        raise OSError("missing")

    calls = []
    monkeypatch.setattr(im, "_load", unavailable)

    def run(args, **_kwargs):
        calls.append(Path(args[-1]).read_text(encoding="utf-8"))
        return subprocess.CompletedProcess(args, 0)

    assert im.append_comment("azumag/docich", ["1"], "anything", run=run) == 1
    assert calls == [im.SCAN_REJECTION_BODY]


def test_spawn_is_detached_and_needs_an_issue_and_a_root(tmp_path):
    calls = []

    def popen(args, **kwargs):
        calls.append((args, kwargs))

    assert im.spawn("azumag/docich", [None], str(tmp_path), popen=popen) is False
    assert im.spawn("azumag/docich", [5], str(tmp_path / "none"), popen=popen) is False
    assert im.spawn("azumag/docich", [5, 6], str(tmp_path), popen=popen) is True
    args, kwargs = calls[0]
    assert args[-1] == "5,6"
    assert kwargs["start_new_session"] is True
