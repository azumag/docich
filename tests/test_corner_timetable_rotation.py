"""Rotation integration contracts for the fixed automatic-corner timetable."""
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from docich.config import load_global
from docich.corner_catalog import Corner
from docich.corner_rotation import CornerRotationManager, RotationError
from docich import corner_notice, corner_timetable


class Adapter:
    def __init__(self, g, corner):
        self.corner = corner
        self.available = True
        self.states = []

    def eligible(self):
        return self.available

    def observations(self):
        return self.states


class Executor:
    def __init__(self):
        self.calls = []
        self.result = "completed"

    def execute(self, adapter, request):
        self.calls.append(dict(request))
        return self.result


CATALOG = [
    Corner("retro", "game", "nsnake"),
    Corner("paper", "paper", "paper-view"),
    Corner("meriken", "meriken", "soren91"),
    Corner("weather", "weather", "weather-view"),
]


def _manager(tmp_path, *, mode="interval"):
    path = tmp_path / "config.toml"
    path.write_text(
        "[corner_rotation]\n"
        "enabled=true\n"
        f'schedule_mode="{mode}"\n'
        "interval_minutes=60\n"
        "cooldown_hours=3\n"
        "[paths]\n"
        'state_dir="run"\n',
        encoding="utf-8",
    )
    g = load_global(tmp_path, path)
    clock = [1_000_000.0]
    executor = Executor()
    sent = []
    spoken = []

    def send(text, delivery_key):
        sent.append((text, delivery_key))

    def make(**extra):
        options = dict(
            clock=lambda: clock[0], seed="test-seed", catalog=CATALOG,
            adapter_factory=Adapter, executor=executor, speech=spoken.append,
            timetable_sender=send,
        )
        options.update(extra)
        return CornerRotationManager(g, **options)

    return g, clock, executor, sent, spoken, make


def _ledger(manager):
    return json.loads(manager.path.read_text())


def test_round_is_generated_before_notice_and_announced_once(tmp_path):
    g, clock, executor, sent, spoken, make = _manager(tmp_path)
    manager = make()
    assert manager.tick()["status"] == "ready"

    ledger = _ledger(manager)
    entries = ledger["timetable"]["entries"]
    assert len(entries) == len(CATALOG) - 1  # dispatch consumed the first entry
    assert executor.calls[0]["corner"] not in entries
    assert sent
    assert all(len(text.encode("utf-8")) <= corner_timetable.CHAT_CHUNK_BYTES
               for text, _key in sent)
    assert "!timetable" in sent[-1][0]
    assert len({key for _text, key in sent}) == len(sent)

    post_count = len(sent)
    manager.tick()
    assert len(sent) == post_count
    record = corner_notice.read(g)
    assert record is not None
    assert record["corner"] == entries[0]
    assert corner_timetable.read_projection(g.state_dir)["corners"] == entries

    # A new manager reading the durable ledger does not acquire a new claim.
    restarted = make()
    restarted.tick()
    assert len(sent) == post_count


def test_invalid_head_is_skipped_only_at_dispatch_and_tail_order_is_kept(tmp_path):
    g, clock, executor, sent, _spoken, make = _manager(tmp_path)
    manager = make()
    manager.tick()
    ledger = _ledger(manager)
    skipped, chosen, remaining = ledger["timetable"]["entries"]
    manager.adapters[skipped].available = False

    clock[0] += 3600
    result = manager.tick()

    assert result["corner"] == chosen
    assert executor.calls[-1]["corner"] == chosen
    tail = _ledger(manager)["timetable"]["entries"]
    assert tail == [remaining]
    assert skipped not in tail
    assert corner_timetable.read_projection(g.state_dir)["corners"] == tail


def test_notice_keeps_the_fixed_head_until_dispatch_even_if_temporarily_ineligible(tmp_path):
    g, clock, executor, _sent, _spoken, make = _manager(tmp_path)
    manager = make()
    manager.tick()
    head = _ledger(manager)["timetable"]["entries"][0]
    manager.adapters[head].available = False

    manager.tick()
    record = corner_notice.read(g)
    assert record is not None
    assert record["corner"] == head


def test_queue_mode_does_not_generate_a_fixed_round(tmp_path):
    g, _clock, executor, sent, _spoken, make = _manager(tmp_path, mode="queue")
    manager = make()
    assert manager.tick()["status"] == "ready"
    assert "timetable" not in _ledger(manager)
    assert corner_timetable.read_projection(g.state_dir) is None
    assert sent == []


def test_corrupt_timetable_is_fail_closed(tmp_path):
    _g, _clock, _executor, _sent, _spoken, make = _manager(tmp_path)
    manager = make()
    manager.tick()
    ledger = _ledger(manager)
    ledger["timetable"]["entries"].append(ledger["timetable"]["entries"][0])
    manager.path.write_text(json.dumps(ledger), encoding="utf-8")
    with pytest.raises(RotationError):
        manager.load(1_000_000.0)


def _frozen_state(entries, markers, history):
    return {
        "history": list(history),
        "timetable": corner_timetable.validate_ledger({
            "schema": 1,
            "entries": entries,
            "generated_at": 999_500.0,
            "announcement_key": "abcdef123456",
            "history_markers": markers,
        }),
    }


def test_newly_eligible_corner_outside_the_frozen_roster_does_not_break_the_round(tmp_path):
    _g, _clock, _executor, _sent, _spoken, make = _manager(tmp_path)
    manager = make()
    entries = ["retro", "paper", "meriken"]
    markers = {corner: 999_000.0 for corner in entries}
    history = [{"corner": corner, "at": 999_000.0} for corner in entries]
    state = _frozen_state(entries, markers, history)

    chosen, exhausted, exempt = manager._consume_timetable_choice(
        state, ["retro", "paper", "meriken", "weather"], None, 1_000_000.0,
    )

    assert (chosen, exhausted, exempt) == ("retro", False, True)
    assert state["timetable"]["entries"] == ["paper", "meriken"]
    assert corner_timetable.validate_ledger(state["timetable"])


def test_post_freeze_use_invalidates_only_that_entry(tmp_path):
    _g, _clock, _executor, _sent, _spoken, make = _manager(tmp_path)
    manager = make()
    entries = ["retro", "paper", "meriken"]
    markers = {corner: 999_000.0 for corner in entries}
    history = [
        {"corner": "retro", "at": 999_000.0},
        {"corner": "paper", "at": 999_000.0},
        {"corner": "meriken", "at": 999_000.0},
        {"corner": "retro", "at": 999_800.0},  # manual/out-of-band after the freeze
    ]
    state = _frozen_state(entries, markers, history)

    chosen, exhausted, exempt = manager._consume_timetable_choice(
        state, ["retro", "paper", "meriken"], None, 1_000_000.0,
    )

    assert (chosen, exhausted, exempt) == ("paper", False, True)
    assert state["timetable"]["entries"] == ["meriken"]
    assert corner_timetable.validate_ledger(state["timetable"])


def test_future_manual_corner_is_excluded_from_the_frozen_roster(tmp_path):
    _g, clock, _executor, _sent, _spoken, make = _manager(tmp_path)
    manager = make()
    state = manager.load(clock[0])
    record = manager._maybe_generate_timetable(
        state, clock[0], [corner.id for corner in CATALOG],
        {"corner": "paper", "trigger_at": clock[0] + 3600},
    )
    assert record is not None
    assert "paper" not in record["entries"]
    assert sorted(record["entries"]) == ["meriken", "retro", "weather"]

    state = manager.load(clock[0])
    assert manager._maybe_generate_timetable(
        state, clock[0], [corner.id for corner in CATALOG],
        {"corner": "paper", "trigger_at": clock[0]},
    ) is None
