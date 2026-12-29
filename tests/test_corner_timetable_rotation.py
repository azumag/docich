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
from docich import corner_notice, corner_timetable, corner_tuning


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


def _manager(tmp_path, *, mode="interval", interval_minutes=60):
    path = tmp_path / "config.toml"
    lines = [
        "[corner_rotation]",
        "enabled=true",
        f'schedule_mode="{mode}"',
    ]
    if interval_minutes is not None:
        lines.append(f"interval_minutes={interval_minutes}")
    lines.extend([
        "cooldown_hours=3",
        "[paths]",
        'state_dir="run"',
    ])
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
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
    assert "!rotation" in sent[-1][0]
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


def test_schedule_post_failure_is_not_retried_after_the_durable_claim(tmp_path):
    _g, _clock, _executor, sent, _spoken, make = _manager(tmp_path)
    calls = [0]

    def fail_second_part(text, delivery_key):
        calls[0] += 1
        if calls[0] == 2:
            raise OSError("chat queue unavailable")
        sent.append((text, delivery_key))

    manager = make(timetable_sender=fail_second_part)
    assert manager.tick()["status"] == "ready"
    assert calls[0] == 2
    assert len(sent) == 1

    restarted = make(timetable_sender=fail_second_part)
    restarted.tick()
    assert calls[0] == 2
    assert len(sent) == 1


def test_production_chat_sender_uses_corner_source_and_delivery_key(tmp_path, monkeypatch):
    _g, _clock, _executor, _sent, _spoken, make = _manager(tmp_path)
    from docich.trading import soren_output

    calls = []
    monkeypatch.delenv("DOCICH_DISABLE_TIMETABLE_CHAT", raising=False)
    monkeypatch.setattr(
        soren_output, "enqueue_chat",
        lambda g, text, **kwargs: calls.append((g, text, kwargs)),
    )
    manager = make(timetable_sender=None)
    manager._send_timetable_chat("予定本文", "corner-timetable:key:1")

    assert len(calls) == 1
    assert calls[0][1] == "予定本文"
    assert calls[0][2] == {
        "source": "corner-timetable",
        "delivery_key": "corner-timetable:key:1",
    }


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
    skip_rows = _ledger(manager)["timetable_skips"]
    assert skip_rows[-1]["corner"] == skipped
    assert skip_rows[-1]["reason"] == "not-eligible"
    assert type(skip_rows[-1]["at"]) in (int, float)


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


def test_planned_notice_is_reanchored_to_the_completion_anchor(tmp_path):
    g, clock, _executor, _sent, _spoken, make = _manager(tmp_path)
    manager = make()
    now = clock[0]
    # A completion after the original announcement re-anchors the next
    # automatic slot: the promised corner survives, but the viewer-facing
    # clock must follow the dispatcher's completion-plus-gap anchor rather
    # than the stale published time.
    state = {
        "seed": "test-seed",
        "slot": 1,
        "history": [],
        "last_result": {"corner": "paper", "request_id": "req-1",
                        "status": "completed", "at": now - 600},
        "last_slot_at": now - 3600,
        "next_due_at": now + 3600,
        "interval_seconds": 3600.0,
    }
    corner_notice.publish(g, corner="retro", due_at=now + 3600, source="auto", now=now)

    decision = manager._next_corner_notice(state, now, ["retro", "paper"])

    assert decision is not None
    assert decision[0] == "retro"
    assert decision[1] == now - 600 + 3600


def test_queue_mode_does_not_generate_a_fixed_round(tmp_path):
    g, _clock, executor, sent, _spoken, make = _manager(tmp_path, mode="queue")
    manager = make()
    assert manager.tick()["status"] == "ready"
    assert "timetable" not in _ledger(manager)
    assert corner_timetable.read_projection(g.state_dir) is None
    assert sent == []


def test_generation_waits_until_sorengame_is_on_air(tmp_path):
    g, clock, _executor, sent, _spoken, make = _manager(tmp_path)
    switch = Path(g.state_dir) / "game_switch.json"
    switch.parent.mkdir(parents=True, exist_ok=True)
    switch.write_text(
        json.dumps({"phase": "ready", "active": {"game": "hanjuku-hero"}}),
        encoding="utf-8",
    )
    manager = make()
    manager.tick()

    assert sent == []
    assert "timetable" not in _ledger(manager)

    switch.write_text(
        json.dumps({"phase": "ready", "active": {"game": "sorengame"}}),
        encoding="utf-8",
    )
    clock[0] += 3600
    manager.tick()
    assert sent
    assert "timetable" in _ledger(manager)


def test_retired_corner_is_pruned_from_a_loaded_fixed_round(tmp_path):
    _g, _clock, _executor, _sent, _spoken, make = _manager(tmp_path)
    manager = make()
    manager.tick()
    ledger = _ledger(manager)
    entries = list(ledger["timetable"]["entries"])
    retired = "chart-659"
    old_head = entries[0]
    entries[0] = retired
    markers = ledger["timetable"]["history_markers"]
    markers[retired] = markers.pop(old_head)
    ledger["timetable"]["entries"] = entries
    manager.path.write_text(json.dumps(ledger), encoding="utf-8")

    loaded = manager.load(1_000_000.0)

    assert retired not in loaded["timetable"]["entries"]
    assert set(loaded["timetable"]["history_markers"]) == set(loaded["timetable"]["entries"])
    assert corner_timetable.validate_ledger(loaded["timetable"])


def test_unhashable_timetable_entry_fails_closed_as_state_corruption(tmp_path):
    _g, _clock, _executor, _sent, _spoken, make = _manager(tmp_path)
    manager = make()
    manager.tick()
    ledger = _ledger(manager)
    ledger["timetable"] = {
        "schema": 1,
        "entries": [[]],
        "generated_at": 999_500.0,
        "announcement_key": "abcdef123456",
        "history_markers": {},
    }
    manager.path.write_text(json.dumps(ledger), encoding="utf-8")

    with pytest.raises(RotationError):
        manager.load(1_000_000.0)


def test_active_round_keeps_the_interval_captured_at_generation(tmp_path):
    _g, clock, _executor, _sent, _spoken, make = _manager(
        tmp_path, interval_minutes=None,
    )
    initial = make(catalog=CATALOG[:3])
    initial.tick()
    generated_interval = 24 * 3600 / 3
    assert _ledger(initial)["interval_seconds"] == generated_interval

    expanded = make()
    clock[0] += 1
    expanded.tick()

    assert _ledger(initial)["interval_seconds"] == generated_interval


def test_queue_mode_discards_a_stale_fixed_round_instead_of_reusing_it(tmp_path):
    g, clock, _executor, sent, _spoken, make = _manager(tmp_path)
    manager = make()
    manager.tick()
    assert "timetable" in _ledger(manager)

    queue_manager = make()
    queue_manager.schedule_mode = "queue"
    clock[0] += 1
    queue_manager.tick()

    assert "timetable" not in _ledger(manager)
    assert corner_timetable.read_projection(g.state_dir) is None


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
    markers = {corner: 980_000.0 for corner in entries}
    history = [{"corner": corner, "at": 980_000.0} for corner in entries]
    state = _frozen_state(entries, markers, history)

    chosen = manager._consume_timetable_choice(
        state, ["retro", "paper", "meriken", "weather"], None, 1_000_000.0,
    )

    assert chosen == "retro"
    assert state["timetable"]["entries"] == ["paper", "meriken"]
    assert corner_timetable.validate_ledger(state["timetable"])


def test_post_freeze_use_invalidates_only_that_entry(tmp_path):
    _g, _clock, _executor, _sent, _spoken, make = _manager(tmp_path)
    manager = make()
    entries = ["retro", "paper", "meriken"]
    markers = {corner: 980_000.0 for corner in entries}
    history = [
        {"corner": "retro", "at": 980_000.0},
        {"corner": "paper", "at": 980_000.0},
        {"corner": "meriken", "at": 980_000.0},
        {"corner": "retro", "at": 999_800.0},  # manual/out-of-band after the freeze
    ]
    state = _frozen_state(entries, markers, history)

    chosen = manager._consume_timetable_choice(
        state, ["retro", "paper", "meriken"], None, 1_000_000.0,
    )

    assert chosen == "paper"
    assert state["timetable"]["entries"] == ["meriken"]
    assert corner_timetable.validate_ledger(state["timetable"])
    assert state["timetable_skips"] == [
        {"corner": "retro", "reason": "reused-after-freeze", "at": 1_000_000.0}
    ]


def test_reserved_manual_skip_is_recorded_without_using_cooldown_history(tmp_path):
    _g, _clock, _executor, _sent, _spoken, make = _manager(tmp_path)
    manager = make()
    entries = ["retro", "paper", "meriken"]
    markers = {corner: 980_000.0 for corner in entries}
    history = [{"corner": corner, "at": 980_000.0} for corner in entries]
    state = _frozen_state(entries, markers, history)

    chosen = manager._consume_timetable_choice(
        state, entries, "retro", 1_000_000.0,
    )

    assert chosen == "paper"
    assert state["timetable_skips"] == [
        {"corner": "retro", "reason": "reserved-manual", "at": 1_000_000.0}
    ]
    assert all(row["corner"] != "retro" or row["at"] < 1_000_000.0 for row in state["history"])


def test_timetable_skip_ledger_is_bounded_and_observability_never_latches(tmp_path):
    _g, _clock, _executor, _sent, _spoken, make = _manager(tmp_path)
    manager = make()
    state = {"timetable_skips": "corrupt"}

    manager._record_timetable_skip(state, "retro", "not-a-fixed-reason", 1_000_000.0)
    assert state["timetable_skips"] == "corrupt"

    state = {}
    for index in range(40):
        manager._record_timetable_skip(state, f"corner-{index}", "not-eligible", 1_000_000.0 + index)
    assert len(state["timetable_skips"]) == 32
    assert state["timetable_skips"][0]["corner"] == "corner-8"
    assert state["timetable_skips"][-1]["corner"] == "corner-39"


def test_notice_skips_a_post_freeze_use_without_consuming_the_entry(tmp_path):
    _g, _clock, _executor, _sent, _spoken, make = _manager(tmp_path)
    manager = make()
    entries = ["retro", "paper", "meriken"]
    markers = {corner: 980_000.0 for corner in entries}
    history = [
        {"corner": "retro", "at": 980_000.0},
        {"corner": "paper", "at": 980_000.0},
        {"corner": "meriken", "at": 980_000.0},
        {"corner": "retro", "at": 999_800.0},
    ]
    state = _frozen_state(entries, markers, history)
    state.update(
        next_due_at=1_000_000.0,
        last_slot_at=980_000.0,
        interval_seconds=3600.0,
    )

    decision = manager._next_corner_notice(state, 1_000_000.0, entries)

    assert decision is not None
    assert decision[0] == "paper"
    assert state["timetable"]["entries"] == entries


def test_all_invalid_fixed_entries_fall_back_without_shrinking_the_round_interval(tmp_path):
    _g, _clock, _executor, _sent, _spoken, make = _manager(
        tmp_path, interval_minutes=None,
    )
    manager = make()
    entries = ["retro", "paper"]
    markers = {corner: 980_000.0 for corner in entries}
    history = [
        {"corner": "retro", "at": 999_800.0},
        {"corner": "paper", "at": 999_800.0},
    ]
    state = _frozen_state(entries, markers, history)
    captured = 24 * 3600 / 3
    state.update(
        seed="test-seed",
        slot=1,
        next_due_at=1_000_000.0,
        last_slot_at=980_000.0,
        interval_seconds=captured,
    )
    eligible = ["retro", "paper", "meriken", "weather"]

    decision = manager._next_corner_notice(state, 1_000_000.0, eligible)

    assert decision is not None
    assert decision[1] == 980_000.0 + captured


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


def test_a_cooling_entry_waits_in_the_round_instead_of_starting_early(tmp_path):
    _g, _clock, _executor, _sent, _spoken, make = _manager(tmp_path)
    manager = make()
    now = 1_000_000.0
    last = {"retro": now - 3600, "paper": now - 4 * 3600, "meriken": now - 1800}
    state = _frozen_state(list(last), dict(last), [
        {"corner": corner, "at": at} for corner, at in last.items()])

    assert manager._consume_timetable_choice(state, list(last), None, now) == "paper"
    assert state["timetable"]["entries"] == ["retro", "meriken"]
    # Nothing is ready: the round is kept, not discarded or run early.
    assert manager._consume_timetable_choice(state, list(last), None, now) is None
    assert state["timetable"]["entries"] == ["retro", "meriken"]
    assert "timetable_skips" not in state
    assert manager._consume_timetable_choice(
        state, list(last), None, now + 2 * 3600) == "retro"


def test_no_automatic_start_ever_falls_inside_the_extended_cooldown(tmp_path):
    g, clock, executor, sent, _spoken, make = _manager(tmp_path)
    corner_tuning.apply_popular_result(g, ["weather"], ["paper"], clock[0])
    started = {}
    counts = {}
    for _ in range(600):
        before = len(executor.calls)
        make().tick()
        if len(executor.calls) > before:
            corner = executor.calls[-1]["corner"]
            cooldown = (6 if corner == "paper" else 3) * 3600
            assert clock[0] - started.get(corner, -cooldown) >= cooldown
            started[corner] = clock[0]
            counts[corner] = counts.get(corner, 0) + 1
        clock[0] += 600
    assert sent
    assert set(counts) == {corner.id for corner in CATALOG}
    assert counts["paper"] < min(n for corner, n in counts.items() if corner != "paper")


def test_a_corner_that_clears_mid_round_joins_before_the_cooling_entries(tmp_path):
    _g, _clock, _executor, _sent, _spoken, make = _manager(tmp_path)
    manager = make()
    now = 1_000_000.0
    last = {"retro": now - 4 * 3600, "paper": now - 3600}
    history = [{"corner": c, "at": at} for c, at in last.items()]
    history.append({"corner": "weather", "at": now - 3 * 3600})
    state = _frozen_state(list(last), dict(last), history)
    state.update(seed="test-seed", slot=1)

    manager._add_ready_corners(state, now - 1, list(last) + ["weather"], None)
    assert state["timetable"]["entries"] == ["retro", "paper"]
    manager._add_ready_corners(
        state, now, list(last) + ["weather", "meriken"], {"corner": "meriken"})
    assert state["timetable"]["entries"] == ["retro", "weather", "paper"]
    assert state["timetable"]["added"] == ["weather"]
    assert corner_timetable.validate_ledger(state["timetable"]) == state["timetable"]


def test_projection_always_lists_every_corner_off_cooldown(tmp_path):
    g, clock, executor, sent, _spoken, make = _manager(tmp_path)
    corner_tuning.apply_popular_result(g, ["weather"], ["paper"], clock[0])
    posted_at = []
    for _ in range(400):
        before, posts = len(executor.calls), len(sent)
        manager = make()
        manager.tick()
        if len(sent) > posts:
            posted_at.append(clock[0])
        if len(executor.calls) == before:
            state = _ledger(manager)
            ready = {corner.id for corner in CATALOG
                     if not manager._cooling(state, corner.id, clock[0])}
            projection = corner_timetable.read_projection(g.state_dir)
            assert ready <= set(projection["corners"] if projection else [])
        clock[0] += 600
    # The one-shot post stays per round instead of per joining corner.
    assert len(posted_at) > 3
    assert all(b - a >= 2 * 3600 for a, b in zip(posted_at, posted_at[1:]))
