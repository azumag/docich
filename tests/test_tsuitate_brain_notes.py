"""Viewer-facing Tsuitate brain changelog contracts."""
from __future__ import annotations

import json
import re
from pathlib import Path

from docich.tsuitate_brain_notes import brain_change_text, load_summaries

ROOT = Path(__file__).resolve().parents[1]
CHANGELOG = ROOT / "src" / "docich" / "tsuitate_brain_changelog.json"
BRAIN_JS = ROOT / "workers" / "tsuitate-bot" / "src" / "brain" / "index.js"


def test_current_worker_brain_version_has_a_contiguous_public_summary_chain():
    match = re.search(r'BRAIN_VERSION\s*=\s*"([^"]+)"', BRAIN_JS.read_text(encoding="utf-8"))
    assert match is not None
    summaries = load_summaries(CHANGELOG)
    assert match.group(1) in summaries
    current = int(match.group(1).rsplit("-v", 1)[1])
    numbers = sorted(int(version.rsplit("-v", 1)[1]) for version in summaries)
    assert numbers == list(range(numbers[0], current + 1))


def test_single_version_jump_is_spoken_as_a_plain_opening_note():
    text = brain_change_text(
        "tsuitate-brain-v36", "tsuitate-brain-v37", summaries=load_summaries(CHANGELOG)
    )

    assert text is not None
    assert text.startswith("前回はbrain v36、今回はv37です。")
    assert "新しい捕獲証拠" in text
    assert "敵玉を王手仮説から外し" in text
    assert "安全な玉逃げ" in text
    assert text.endswith("いずれも合法と断定せず、候補の順序を変える調整です。")


def test_version_skip_requires_and_combines_the_complete_contiguous_range():
    text = brain_change_text(
        "tsuitate-brain-v35", "tsuitate-brain-v37", summaries=load_summaries(CHANGELOG)
    )

    assert text is not None
    assert "間の更新も含めて紹介します" in text
    assert "v36では" in text and "v37では" in text

    incomplete = {
        "tsuitate-brain-v37": load_summaries(CHANGELOG)["tsuitate-brain-v37"],
    }
    assert brain_change_text(
        "tsuitate-brain-v35", "tsuitate-brain-v37", summaries=incomplete
    ) is None


def test_same_rollback_unknown_or_custom_versions_have_no_invented_note():
    summaries = load_summaries(CHANGELOG)
    for previous, current in (
        ("tsuitate-brain-v37", "tsuitate-brain-v37"),
        ("tsuitate-brain-v37", "tsuitate-brain-v36"),
        (None, "tsuitate-brain-v37"),
        ("tsuitate-brain-v12-risk-candidate1", "tsuitate-brain-v37"),
    ):
        assert brain_change_text(previous, current, summaries=summaries) is None


def test_changelog_schema_is_bounded_and_public():
    raw = json.loads(CHANGELOG.read_text(encoding="utf-8"))
    assert raw["schemaVersion"] == 1
    assert CHANGELOG.stat().st_size <= 64 * 1024
    for version, item in raw["versions"].items():
        assert re.fullmatch(r"tsuitate-brain-v[1-9][0-9]{0,3}", version)
        assert set(item) == {"summary"}
        assert 20 <= len(item["summary"]) <= 120
        assert "http" not in item["summary"].lower()


def test_non_object_or_invalid_changelog_json_loads_as_no_notes(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("[]", encoding="utf-8")
    assert load_summaries(bad) == {}
    bad.write_text('{"schemaVersion":1,"versions":{"bad":{"summary":"x"}}}', encoding="utf-8")
    assert load_summaries(bad) == {}
