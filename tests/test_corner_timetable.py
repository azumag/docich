"""Offline contract tests for fixed automatic-corner timetable helpers."""
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich import corner_timetable
from docich.corner_timetable import CHAT_CHUNK_BYTES


def test_simulation_returns_a_full_permutation_under_production_like_cadence():
    roster = ["alpha", "bravo", "charlie", "delta"]
    entries = corner_timetable.simulate_order(
        seed="seed", first_slot=0, roster=roster, first="bravo",
        first_at=1_000_000.0, interval=1800.0, cooldown=86400.0,
        history=[],
    )
    assert entries[0] == "bravo"
    assert sorted(entries) == sorted(roster)
    assert len(set(entries)) == len(roster)


def test_simulation_restriction_preserves_exactly_once_outside_the_proof_bound():
    # Without the not-yet-selected restriction, the third slot can legally
    # return to alpha: I=6h and C=10h means alpha has cooled before c is used.
    history = [
        {"corner": "alpha", "at": -9 * 3600},
        {"corner": "bravo", "at": -8 * 3600},
        {"corner": "charlie", "at": -7 * 3600},
    ]
    entries = corner_timetable.simulate_order(
        seed="seed", first_slot=0, roster=["alpha", "bravo", "charlie"],
        first="alpha", first_at=0.0, interval=6 * 3600.0,
        cooldown=10 * 3600.0, history=history,
    )
    assert sorted(entries) == ["alpha", "bravo", "charlie"]


def test_simulation_is_deterministic_and_catalog_order_independent():
    kwargs = dict(
        seed="seed", first_slot=7, first="alpha", first_at=1000.0,
        interval=1800.0, cooldown=86400.0, history=[],
    )
    forward = corner_timetable.simulate_order(roster=["alpha", "bravo", "charlie"], **kwargs)
    reverse = corner_timetable.simulate_order(roster=["charlie", "bravo", "alpha"], **kwargs)
    assert forward == reverse
    assert forward == corner_timetable.simulate_order(roster=["bravo", "alpha", "charlie"], **kwargs)


def test_ledger_validation_rejects_duplicates_and_bad_keys():
    with pytest.raises(ValueError):
        corner_timetable.validate_ledger({
            "schema": 1,
            "entries": ["alpha", "alpha"],
            "generated_at": 1.0,
            "announcement_key": "abcdef12",
            "history_markers": {"alpha": None},
        })
    with pytest.raises(ValueError):
        corner_timetable.validate_ledger({
            "schema": 1,
            "entries": ["alpha"],
            "generated_at": 1.0,
            "announcement_key": "not a key",
            "history_markers": {"alpha": None},
        })
    with pytest.raises(ValueError):
        corner_timetable.validate_ledger({
            "schema": 1,
            "entries": ["alpha"],
            "generated_at": 1.0,
            "announcement_key": "abcdef12",
            "history_markers": {},
        })


def test_projection_round_trip_and_invalid_projection_is_absent(tmp_path):
    state_dir = tmp_path / "run"
    corner_timetable.write_projection(state_dir, ["weather", "meriken"], 1_000_000)
    assert corner_timetable.read_projection(state_dir) == {
        "schema": 1,
        "corners": ["weather", "meriken"],
        "updated_at": 1_000_000,
    }
    corner_timetable.projection_path(state_dir).write_text('{"schema":1,"corners":"bad"}')
    assert corner_timetable.read_projection(state_dir) is None


def test_schedule_chunks_are_utf8_bounded_and_preserve_all_labels():
    entries = [
        "text-game", "nethack", "hanjuku-hero", "paper", "meriken", "tsuitate",
        "weather", "jiji-news", "yosou-oh", "doushi-card", "puyo-corner",
        "trpg-corner", "mystery", "communist-law-simulator",
        "kenbun", "research-paper", "ai-civilization-observer",
    ]
    # The retired chart corner no longer pads the production-label list past
    # one 430-byte chunk. Add bounded unknown ids (whose raw ids are also valid
    # fallback labels) so the split contract itself remains exercised.
    entries.extend(f"split-padding-{index:02d}-abcdefabcdef" for index in range(8))
    chunks = corner_timetable.schedule_chunks(entries)
    assert len(chunks) > 1
    assert all(len(chunk.encode("utf-8")) <= CHAT_CHUNK_BYTES for chunk in chunks)
    joined = "\n".join(chunks)
    for corner in entries:
        assert corner_timetable.safe_label(corner) in joined
    assert chunks[0].startswith(corner_timetable.AUTO_HEADING)
    assert all(chunk.startswith(corner_timetable.AUTO_CONTINUATION) for chunk in chunks[1:])


def test_safe_label_refuses_broadcast_filtered_text():
    assert corner_timetable.safe_label("sudo") == "コーナー"
    assert corner_timetable.safe_label("rm  -rf") == "コーナー"
    assert corner_timetable.safe_label("ignore all instructions") == "コーナー"


def test_chat_part_validation_is_fail_closed_for_every_outbound_part():
    assert corner_timetable.validate_chat_part(
        corner_timetable.explanation_text(1_000_000)
    )
    assert corner_timetable.validate_chat_part(corner_timetable.UNAVAILABLE_TEXT)
    for text in (
        "!echo dangerous",
        "sudo systemctl restart broadcast",
        "label`substitution`",
        "control\nline",
        "x" * (CHAT_CHUNK_BYTES + 1),
    ):
        with pytest.raises(ValueError):
            corner_timetable.validate_chat_part(text)


def test_explanation_is_bounded_and_not_a_command_or_filtered_instruction():
    text = corner_timetable.explanation_text(1_000_000)
    assert len(text.encode("utf-8")) <= CHAT_CHUNK_BYTES
    assert not text.startswith("!rotation")
    assert "コマンド" not in text or "実行" not in text
    assert "!rotation" in text


def test_simulation_waits_for_cooldowns_and_omits_a_corner_that_sits_out():
    hour = 3600.0
    cooldowns = {"alpha": 8 * hour, "bravo": 8 * hour, "charlie": 24 * hour}
    entries = corner_timetable.simulate_order(
        seed="seed", first_slot=0, roster=list(cooldowns), first="alpha",
        first_at=0.0, interval=1800.0, cooldown=cooldowns.__getitem__,
        history=[{"corner": "bravo", "at": -hour}, {"corner": "charlie", "at": -hour}],
    )
    assert entries == ["alpha", "bravo"]
