"""Compact Soviet reference statistics for non-Soviet comment screens."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.comment import soviet_reference  # noqa: E402


def _write_histories(root: Path) -> tuple[Path, Path, Path]:
    scores = root / "score_history.txt"
    scores.write_text("game1\t100\ngame2\t200\ngame3\tbad\ngame4\t300\n", encoding="utf-8")
    russia = root / "russia.tsv"
    russia.write_text(
        "iso\t2027-01-01 10:00\t11\t150\t40\textra\n"
        "iso\t2027-01-02 11:00\t12\t180\t44\n",
        encoding="utf-8",
    )
    soviet = root / "soviet.tsv"
    soviet.write_text("iso\t2027-01-02 12:00\t12\t260\t70\n", encoding="utf-8")
    return scores, russia, soviet


def test_reference_contains_only_compact_final_score_and_founding_history(tmp_path: Path) -> None:
    text = soviet_reference.build_reference(*_write_histories(tmp_path))

    assert text.startswith("参考統計（現在の画面ではないソ連ゲーム。コメントがソ連ゲームの話題のときだけ使う）:")
    assert "終了スコア: 件数=3, 全体平均=200, 全体最高=300, 直近終了スコア=300" in text
    assert "ロシア建国 total=2, 直近=2027-01-02 11:00, Game#12, score=180, turns=44" in text
    assert "ソ連建国 total=1, 直近=2027-01-02 12:00, Game#12, score=260, turns=70" in text
    assert "建国履歴（各直近1件まで）" in text
    assert len(text.splitlines()) == 4
    assert len(text) <= soviet_reference.MAX_OUTPUT_CHARS
    for forbidden in ("ライブ状態補助", "ライブ盤面補助", "snapshot_score", "next=type", "nextNext"):
        assert forbidden not in text


def test_reference_is_bounded_and_sanitized_for_corrupt_rows(tmp_path: Path) -> None:
    scores, russia, soviet = _write_histories(tmp_path)
    long_ts = "2027-01-02 $<`\\>" + "x" * 100
    russia.write_text(
        f"iso\t{long_ts}\t999999999999999\t180\t44\n",
        encoding="utf-8",
    )
    text = soviet_reference.build_reference(scores, russia, soviet)

    assert len(text) <= soviet_reference.MAX_OUTPUT_CHARS
    assert len(text.splitlines()) == 4
    assert "$" not in text and "`" not in text and "\\" not in text and "<" not in text and ">" not in text
    assert "x" * 40 not in text
    assert "999999999999999" not in text


def test_reference_fails_closed_to_unknown_statistics_when_files_are_missing(tmp_path: Path) -> None:
    text = soviet_reference.build_reference(
        tmp_path / "missing-scores", tmp_path / "missing-russia", tmp_path / "missing-soviet")

    assert "終了スコア: 履歴は未取得" in text
    assert "score_history.txt" not in text
    assert "ロシア建国: 履歴は未取得" in text
    assert "ソ連建国: 履歴は未取得" in text
    assert "total=0" not in text
    assert len(text.splitlines()) == 4


def test_launcher_uses_repo_package_and_prints_same_contract(tmp_path: Path) -> None:
    paths = _write_histories(tmp_path)
    env = os.environ.copy()
    env["PYTHONPATH"] = str(tmp_path / "wrong-pythonpath")
    result = subprocess.run(
        [str(ROOT / "bin" / "docich-soviet-reference"), *map(str, paths)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == soviet_reference.build_reference(*paths)


def test_legacy_shell_reference_helper_uses_same_launcher_contract(tmp_path: Path) -> None:
    # The helper intentionally reads the fixed root-relative score_history.txt,
    # exactly like the legacy full game-state builder.
    scores, russia, soviet = _write_histories(tmp_path)
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONDONTWRITEBYTECODE": "1",
        "DOCICH_SOVIET_REFERENCE": str(ROOT / "bin" / "docich-soviet-reference"),
        "RUSSIA_CREATION_HISTORY_FILE": str(russia),
        "SOVIET_CREATION_HISTORY_FILE": str(soviet),
    }
    result = subprocess.run(
        ["bash", "-c", 'source "$1"; _build_comment_soviet_reference_context', "_",
         str(ROOT / "scripts" / "comment" / "comment.sh")],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == soviet_reference.build_reference(scores, russia, soviet)


def test_legacy_shell_appends_reference_only_inside_profile_branch() -> None:
    text = (ROOT / "scripts" / "comment" / "comment.sh").read_text(encoding="utf-8")
    profile_branch_start = text.index('elif game_state_context=$(_comment_profile_field "$_game_profile_json" game_state)')
    fallback_start = text.index('game_state_context=$(_build_comment_game_context "$GAME_STATE")', profile_branch_start)
    profile_branch = text[profile_branch_start:fallback_start]
    fallback_and_after = text[fallback_start:]

    assert "_build_comment_soviet_reference_context" in profile_branch
    assert "_build_comment_soviet_reference_context" not in fallback_and_after
