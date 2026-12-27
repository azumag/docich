"""Offline lifecycle checks for the participatory AI探偵ミステリー corner (#684).

The manager runs one deterministic case per slot with injected fake Twitch
clients: the truth stays engine-owned, the reveal always lands, and a
prediction is always settled or refunded.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
import random
import sys
import threading
import time
from types import SimpleNamespace
import uuid

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from docich.config import load_global
from docich.corner_adapters import CornerExecutionError, MysteryCornerAdapter
from docich.corner_catalog import Corner, CornerCatalogError, load_catalog
from docich.corner_rotation import STOP_REQUEST_DIR
from docich.game_switch import GameSwitchCoordinator, GameSwitchStore, ReadinessTimeoutError, StepTimeouts
from docich import mystery_case
from docich import mystery_narration
from docich.mystery_corner import (
    DEFAULT_DURATION_MINUTES,
    INVESTIGATE_ROUNDS,
    MAX_DURATION_MINUTES,
    MIN_REVEAL_PART_SECONDS,
    MysteryCornerError,
    MysteryCornerManager,
    PROGRAM_FLAG_NAME,
    PROGRAM_FLAG_TTL_S,
    REVEAL_PARTS,
    VOICE_DRAIN_TIMEOUT_S,
    _noop_status_overlay_control,
)
from docich.mystery_participation import load_ledger
from docich.mystery_view import PAYLOAD_FILENAME, VIEW_NAME, read_payload


class FakeRuntimeAdapter:
    agent_enabled = False

    def __init__(self, spec, *, boundary=False):
        self.spec = spec
        self.name = "program" if spec.game == VIEW_NAME else "cli"
        self.requires_round_boundary = boundary
        self.round_boundary_timeout_s = None
        self.live = False
        self.events = []
        self.boundary_entered = threading.Event()
        self.boundary_release = threading.Event()
        if not boundary:
            self.request_round_boundary = None

    def preflight(self, deadline, cancel):
        self.events.append("preflight")

    def materialize_runtime(self, deadline, cancel):
        self.live = True
        self.events.append("materialize")

    def readiness(self, deadline, cancel):
        self.events.append("readiness")

    def alive(self, deadline, cancel):
        return self.live

    def cleanup_runtime(self, deadline, cancel):
        self.events.append("cleanup")
        self.live = False

    def start_agent(self, deadline, cancel):
        return None

    def stop_agent(self, deadline, cancel):
        self.events.append("stop_agent")

    def request_round_boundary(self, request_id, deadline, cancel):
        self.events.append("boundary_wait")
        self.boundary_entered.set()
        while not self.boundary_release.wait(0.01):
            if cancel.is_set() or time.monotonic() >= deadline:
                raise ReadinessTimeoutError("synthetic boundary timeout")
        self.events.append("boundary_ack")

    def cancel_round_boundary(self, request_id, deadline, cancel):
        self.boundary_release.set()
        return True


class FakeFactory:
    def __init__(self):
        self.adapters = {}

    def __call__(self, spec):
        if spec.runtime_id not in self.adapters:
            self.adapters[spec.runtime_id] = FakeRuntimeAdapter(spec)
        return self.adapters[spec.runtime_id]


class FakePollClient:
    """A poll row that is already terminal at create time."""

    def __init__(self, votes=None, status="COMPLETED"):
        self.votes = votes
        self.status = status
        self.created = []
        self.row = None

    def create(self, title, choices, duration):
        self.created.append((title, tuple(choices), duration))
        self.row = {
            "id": f"poll{len(self.created)}", "status": self.status, "title": title,
            "choices": [{"id": f"c{i}", "title": label,
                         "votes": (self.votes[i] if self.votes and i < len(self.votes) else 0)}
                        for i, label in enumerate(choices)],
        }
        return [self.row]

    def list(self, poll_id=None):
        row = self.row
        if poll_id and row and row.get("id") == poll_id:
            return [row]
        return [row] if row else []


class ActiveThenCompletedPoll(FakePollClient):
    """Helix-shaped poll fake: create → ACTIVE, the 2nd list() closes it."""

    def __init__(self, votes):
        super().__init__(votes=votes, status="ACTIVE")
        self._listed = 0

    def list(self, poll_id=None):
        row = self.row
        if poll_id and row and row.get("id") == poll_id:
            self._listed += 1
            if self._listed > 1:
                row["status"] = "COMPLETED"
        return super().list(poll_id)


class FakePredictionClient:
    """Create → ACTIVE; end("LOCKED") simulates the crowd's bets landing."""

    def __init__(self, *, bets=(("o0", 100), ("o1", 500)), lock_bets=True):
        self.bets = dict(bets)
        self.lock_bets = lock_bets
        self.rows = {}
        self.calls = []

    def create(self, title, outcomes, window):
        self.calls.append(("create", title, tuple(outcomes), window))
        row = {"id": "pred1", "status": "ACTIVE", "title": title,
               "outcomes": [{"id": f"o{i}", "title": label, "users": 0, "channel_points": 0}
                            for i, label in enumerate(outcomes)]}
        self.rows["pred1"] = row
        return [row]

    def list(self, prediction_id=None):
        row = self.rows.get(prediction_id or "pred1")
        return [row] if row else []

    def end(self, prediction_id, status, outcome_id=None):
        self.calls.append(("end", prediction_id, status, outcome_id))
        row = self.rows[prediction_id]
        if status == "LOCKED":
            row["status"] = "LOCKED"
            if self.lock_bets:
                for index, outcome in enumerate(row["outcomes"]):
                    points = self.bets.get(outcome["id"], 0)
                    outcome["channel_points"] = points
                    outcome["users"] = 1 if points else 0
                    # Twitch exposes only the top predictors per outcome.
                    outcome["top_predictors"] = (
                        [{"user_login": f"viewer{index}", "channel_points": points}]
                        if points else [])
        else:
            row["status"] = status
            # Real Twitch keeps outcomes[].channel_points as the amounts bet;
            # the resolution only records the winning outcome id.
            if status == "RESOLVED":
                row["winning_outcome_id"] = outcome_id
        return [row]


def _setup(tmp_path, *, clock=None, duration=1):
    state = tmp_path / "run"
    config = tmp_path / "config.toml"
    config.write_text(
        f'[paths]\nstate_dir="{state}"\n'
        '[corner_rotation]\nenabled=true\nschedule_mode="queue"\n'
        f'corners=[{{id="mystery",adapter="mystery",game="mystery-view",'
        f'enabled=true,duration_minutes={duration},audio_enabled=true}}]\n'
    )
    g = load_global(tmp_path, config)
    now = [time.time() if clock is None else clock]
    factory = FakeFactory()
    store = GameSwitchStore(g.state_dir)
    switch = GameSwitchCoordinator(
        store,
        factory,
        default_timeout_s=4.0,
        quiesce_verify_timeout_s=0.3,
        poll_interval_s=0.01,
        round_reacquire_timeout_s=0.3,
        step_timeouts=StepTimeouts(
            preflight_s=1.0,
            round_boundary_s=3.0,
            stop_agent_s=1.0,
            start_s=1.0,
            agent_start_s=1.0,
            cleanup_s=1.0,
            probe_s=0.3,
        ),
    )
    assert switch.start("robots").status == "succeeded"
    return g, now, factory, store, switch


def _corner(duration=1, **overrides):
    return Corner("mystery", "mystery", VIEW_NAME, duration_minutes=duration, **overrides)


def _adapter(g, corner, switch, now, sleep, *, poll_factory=None, prediction_factory=None,
             overlay_control=None):
    adapter = MysteryCornerAdapter(g, corner)
    manager = adapter.manager
    manager.coordinator = switch
    manager.clock = lambda: now[0]
    manager.sleep = sleep
    manager.poll_s = 1.0
    manager.poll_wait_poll_s = 1.0
    # Offline tests never drive OBS: the status-rail control stays inert
    # unless a test injects a recording fake (#2494).
    manager.status_overlay_control = (
        overlay_control if overlay_control is not None
        else _noop_status_overlay_control)
    if poll_factory is not None:
        manager.poll_client_factory = lambda _g: (poll_factory, None)
    else:
        manager.poll_client_factory = lambda _g: (None, "disabled")
    if prediction_factory is not None:
        manager.prediction_client_factory = lambda _g: (prediction_factory, None)
    else:
        manager.prediction_client_factory = lambda _g: (None, "disabled")
    return adapter


@pytest.fixture()
def quiet_narration(monkeypatch):
    calls = []

    def fake_publish(g, *, kind, title, overlay_body, speech_text, request_id,
                     audio_enabled, **_kwargs):
        calls.append({"kind": kind, "speech": speech_text, "overlay": overlay_body})
        return {"overlay": {"sent": 1, "failed": 0, "skipped": 0},
                "speech": {"sent": 0, "failed": 0, "skipped": 1}}

    monkeypatch.setattr(mystery_narration, "publish", fake_publish)
    return calls


def test_production_catalog_enables_mystery_for_the_automatic_rotation():
    g = load_global(ROOT, ROOT / "config/docich.soren-live.toml")
    catalog = load_catalog(g)
    row = next(c for c in catalog if c.id == "mystery")
    assert (row.adapter, row.game) == ("mystery", VIEW_NAME)
    # 2026-10-18 オーナー承認 (#684): 30分枠・読み上げあり・自動抽選対象。
    assert row.enabled is True and row.manual_only is False
    assert row.live_eligible is False and row.paused is False
    assert row.duration_minutes == 30 and row.audio_enabled is True
    assert row.fetch_on_start is False and row.target_matches is None


def test_mystery_catalog_row_requires_the_reviewed_identity_and_bounds(tmp_path):
    config = tmp_path / "config.toml"

    def load(row):
        config.write_text(f"[corner_rotation]\ncorners=[{row}]\n")
        return load_catalog(load_global(tmp_path, config))

    row = load('{id="mystery",adapter="mystery",game="mystery-view",enabled=false}')
    assert len(row) == 1 and row[0].duration_minutes is None
    assert row[0].audio_enabled is False
    assert load('{id="mystery",adapter="mystery",game="mystery-view",duration_minutes=30}'
                )[0].duration_minutes == 30
    assert load('{id="mystery",adapter="mystery",game="mystery-view",audio_enabled=true}'
                )[0].audio_enabled is True

    for bad in (
        '{id="mystery-card",adapter="mystery",game="mystery-view"}',
        '{id="mystery",adapter="mystery",game="mystery"}',
    ):
        with pytest.raises(CornerCatalogError, match="mystery"):
            load(bad)
    with pytest.raises(CornerCatalogError, match="fetch_on_start"):
        load('{id="mystery",adapter="mystery",game="mystery-view",fetch_on_start=true}')
    with pytest.raises(CornerCatalogError, match="audio_enabled"):
        load('{id="mystery",adapter="mystery",game="mystery-view",audio_enabled="yes"}')
    for duration in ("0", "46", "true", "1.5"):
        with pytest.raises(CornerCatalogError, match="1-45"):
            load(f'{{id="mystery",adapter="mystery",game="mystery-view",duration_minutes={duration}}}')


def test_mystery_adapter_rejects_an_unreviewed_identity_and_uses_the_catalog_duration(tmp_path):
    g, _now, _factory, _store, switch = _setup(tmp_path, duration=5)

    adapter = MysteryCornerAdapter(g, _corner(duration=5))
    assert adapter.manager.duration_minutes == 5
    assert adapter.manager.eligible() is True
    assert adapter.manager.resources_released() is True
    assert adapter.state_path.name == "mystery_corner.json"

    default = MysteryCornerAdapter(g, _corner(duration=None))
    assert default.manager.duration_minutes == DEFAULT_DURATION_MINUTES

    with pytest.raises(CornerExecutionError, match="identity"):
        MysteryCornerAdapter(g, Corner("mystery", "mystery", "other-view"))
    with pytest.raises(CornerExecutionError, match="identity"):
        MysteryCornerAdapter(g, _corner(live_eligible=True))
    with pytest.raises(MysteryCornerError, match="duration"):
        MysteryCornerManager(g, duration_minutes=MAX_DURATION_MINUTES + 1, coordinator=switch)


def test_mystery_corner_runs_a_solo_case_then_always_reveals_and_restores(tmp_path, quiet_narration):
    g, now, _factory, store, switch = _setup(tmp_path)

    def sleep(seconds):
        now[0] += seconds

    adapter = _adapter(g, _corner(), switch, now, sleep)
    request_id = str(uuid.uuid4())

    assert adapter.manager.run_rotation(request_id) == "completed"

    state = json.loads(adapter.state_path.read_text())
    assert state["status"] == "completed" and state["end_reason"] == "case-completed"
    assert state["previous_runtime_identity"]["game"] == "robots"
    assert state["mystery_runtime_identity"]["game"] == VIEW_NAME
    assert state["ends_at"] - state["started_at"] == 60
    assert state["restored_runtime_identity"]["game"] == "robots"
    canonical, _ = store.canonical.load()
    assert canonical["phase"] == "ready" and canonical["active"]["game"] == "robots"
    assert canonical["active"]["runtime_id"] == state["restored_runtime_identity"]["runtime_id"]

    # The case session ran end to end with zero participation: seeded solo
    # picks, no poll/prediction, and the reveal published with verification.
    session = state["session"]
    case = mystery_case.generate(session["seed"])
    assert session["revealed"] is True
    # #2757 A: the whole dossier (all rooms, all alibis) is public before the
    # prediction, so two live rounds plus the deduction-phase completion cover
    # every room and suspect.
    assert sorted(session["revealed_rooms"]) == sorted(room.id for room in case.rooms)
    assert sorted(session["revealed_suspects"]) == list(range(len(case.suspects)))
    assert session["prediction"]["status"] == "skipped"
    payload = read_payload(Path(g.state_dir) / PAYLOAD_FILENAME)
    assert payload is not None and payload["case"]["reveal"]["seed"] == case.seed
    assert payload["case"]["reveal"]["culprit"]["name"] == case.culprit.name
    kinds = [item["kind"] for item in quiet_narration]
    assert kinds == ["intro", "investigate", "investigate", "interrogate",
                     "interrogate", "deduction", "reveal", "reveal", "reveal",
                     "reveal"]
    assert case.culprit.name in quiet_narration[-1]["overlay"]

    # Zero participation still records one completed run (participants 0).
    ledger = load_ledger(Path(g.state_dir) / "mystery_history.json")
    assert len(ledger["entries"]) == 1
    entry = ledger["entries"][0]
    assert entry["outcome"] == "completed" and entry["participants"] == 0
    assert entry["votes_total"] == 0 and entry["polls"] == 0
    assert entry["prediction"]["status"] == "skipped"


def test_mystery_corner_suppresses_the_soren_radio_only_while_the_board_is_live(
        tmp_path, quiet_narration):
    # 2026-10-20 live run: a deferred radio segment started mid-case and cut
    # the corner narration. The corner advertises the shared program flag for
    # as long as it writes the board and removes its own flag on restore.
    g, now, _factory, _store, switch = _setup(tmp_path)

    def sleep(seconds):
        now[0] += seconds

    adapter = _adapter(g, _corner(audio_enabled=True), switch, now, sleep)
    manager = adapter.manager
    flag = manager._program_flag_path()
    legacy = manager._legacy_program_flag_path()
    observed = []
    original_write = manager._write_view

    def write_view(*args, **kwargs):
        original_write(*args, **kwargs)
        observed.append(json.loads(flag.read_text())
                        if flag.exists() and legacy.exists() else None)

    manager._write_view = write_view
    assert manager.run_rotation(str(uuid.uuid4())) == "completed"

    assert observed and all(isinstance(item, dict) for item in observed)
    assert all(item["kind"] == "mystery" for item in observed)
    assert len({item["owner"] for item in observed}) == 1
    last = observed[-1]
    assert last["ends_at"] == last["progress_at"] + PROGRAM_FLAG_TTL_S
    assert last["owner"] == last["request_id"]
    assert not flag.exists() and not legacy.exists()


def test_mystery_program_flag_never_deletes_another_owners_flag(tmp_path):
    g, _now, _factory, _store, switch = _setup(tmp_path)
    manager = _adapter(g, _corner(audio_enabled=True), switch, [0],
                       lambda _s: None).manager
    flag = manager._program_flag_path()
    legacy = manager._legacy_program_flag_path()

    manager._refresh_program_flag({"rotation_request_id": "owner-a", "started_at": 1})
    assert json.loads(flag.read_text())["owner"] == "owner-a"
    assert json.loads(legacy.read_text())["owner"] == "owner-a"

    # A live foreign flag is never overwritten by a corner that lost its slot.
    manager._refresh_program_flag({"rotation_request_id": "owner-b", "started_at": 2})
    assert json.loads(flag.read_text())["owner"] == "owner-a"
    assert json.loads(legacy.read_text())["owner"] == "owner-a"

    manager._clear_program_flag({"rotation_request_id": "owner-b"})
    assert flag.exists() and legacy.exists()

    manager._clear_program_flag({"rotation_request_id": "owner-a"})
    assert not flag.exists() and not legacy.exists()
    # Clearing twice is harmless.
    manager._clear_program_flag({"rotation_request_id": "owner-a"})


def test_mystery_program_flag_is_not_advertised_without_corner_audio(tmp_path):
    g, _now, _factory, _store, switch = _setup(tmp_path)
    manager = _adapter(g, _corner(audio_enabled=False), switch, [0],
                       lambda _s: None).manager

    manager._refresh_program_flag({"rotation_request_id": "owner-a", "started_at": 1})
    assert not manager._program_flag_path().exists()
    assert not manager._legacy_program_flag_path().exists()


def test_mystery_corner_polls_drive_the_investigation(tmp_path, quiet_narration):
    g, now, _factory, store, switch = _setup(tmp_path, duration=30)
    poll = FakePollClient(votes=[5, 1, 0, 0])

    def sleep(seconds):
        now[0] += seconds

    adapter = _adapter(g, _corner(duration=30), switch, now, sleep, poll_factory=poll)
    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    state = json.loads(adapter.state_path.read_text())
    session = state["session"]
    case = mystery_case.generate(session["seed"])
    actions = mystery_case.poll_actions(case, "investigate")
    # votes=[5,1,0,0] → first-max index 0 in both live rounds; round 2 cannot
    # pick the room already revealed, and the deduction phase publishes the rest.
    assert session["revealed_rooms"][:2] == [actions[0][0], actions[1][0]]
    assert sorted(session["revealed_rooms"]) == sorted(room.id for room in case.rooms)
    assert poll.created and poll.created[0][2] <= 1800
    assert state["ends_at"] - state["started_at"] == 30 * 60


def test_mystery_corner_zero_votes_falls_back_to_the_seeded_detective(tmp_path, quiet_narration):
    g, now, _factory, store, switch = _setup(tmp_path, duration=30)
    poll = FakePollClient(votes=[0, 0, 0, 0])

    def sleep(seconds):
        now[0] += seconds

    adapter = _adapter(g, _corner(duration=30), switch, now, sleep, poll_factory=poll)
    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    state = json.loads(adapter.state_path.read_text())
    session = state["session"]
    case = mystery_case.generate(session["seed"])
    expected = []
    for round_index in range(INVESTIGATE_ROUNDS):
        rng = random.Random(f"{case.seed}:investigate:{round_index}:solo")
        expected.append(mystery_case.ai_detective_choice(
            case, "investigate", rng, exclude=expected))
    assert session["revealed_rooms"][:len(expected)] == expected
    # 0票のソロ選択は粗い公開のみ（詳細解禁は投票が成立した対象だけ）
    assert session.get("voted_rooms") in (None, [])
    assert session.get("voted_suspects") in (None, [])
    payload = read_payload(Path(g.state_dir) / PAYLOAD_FILENAME)
    for entry in payload["case"]["rooms"]:
        assert "clue_kind" not in entry
    for entry in payload["case"]["suspects"]:
        assert "alibi_time" not in entry


def test_mystery_corner_voted_choices_unlock_their_detail(tmp_path, quiet_narration):
    """投票が成立した対象だけ詳細（証拠分類・記録時刻・証言時刻・裏付け）を
    解禁する。選ばれなかった公開対象は粗いまま — 参加すると自分の選択の
    情報が深くなる投票インセンティブ。
    """
    g, now, _factory, store, switch = _setup(tmp_path, duration=30)
    poll = FakePollClient(votes=[5, 1, 0, 0])

    def sleep(seconds):
        now[0] += seconds

    adapter = _adapter(g, _corner(duration=30), switch, now, sleep, poll_factory=poll)
    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    state = json.loads(adapter.state_path.read_text())
    session = state["session"]
    case = mystery_case.generate(session["seed"])
    # votes=[5,1,0,0] → 全4回とも index 0 が勝者 = 各ラウンドの先頭の未探索対象
    investigate = mystery_case.poll_actions(case, "investigate")
    interrogate = mystery_case.poll_actions(case, "interrogate")
    assert session["voted_rooms"] == [investigate[0][0], investigate[1][0]]
    assert session["voted_suspects"] == [int(interrogate[0][0]),
                                       int(interrogate[1][0])]

    published_corr = {
        i for clue in case.clues
        if clue.kind == "corroboration"
        and clue.room_id in session["revealed_rooms"]
        for i in clue.suspects
    }
    payload = read_payload(Path(g.state_dir) / PAYLOAD_FILENAME)
    for entry in payload["case"]["rooms"]:
        if entry["id"] in session["voted_rooms"]:
            assert entry.get("clue_kind") in mystery_case.CLUE_KIND_LABELS.values()
        else:
            assert "clue_kind" not in entry
            assert "clue_time" not in entry
    for entry in payload["case"]["suspects"]:
        if entry["index"] in session["voted_suspects"]:
            assert entry.get("alibi_time") == case.alibi_time_of(entry["index"])
            if published_corr:
                assert entry["corroborated"] == (entry["index"] in published_corr)
            else:
                assert "corroborated" not in entry
        else:
            assert "alibi_time" not in entry
            assert "corroborated" not in entry
            assert "sighting_names" not in entry

    # ナレーションの overlay にも同じ詳細が載る（ボードだけの差にならない）。
    # interrogate 時点の公開部屋は investigate の2室だけ（dossier 完成は
    # その後）— 裏付け断言はその時点の集合で別途計算する。
    interrogates = [item["overlay"] for item in quiet_narration
                    if item["kind"] == "interrogate"]
    assert len(interrogates) == 2
    assert all("証言時刻:" in text for text in interrogates)
    interrogate_corr = {
        i for clue in case.clues
        if clue.kind == "corroboration"
        and clue.room_id in session["voted_rooms"]
        for i in clue.suspects
    }
    if interrogate_corr:
        assert all("アリバイ裏付け:" in text for text in interrogates)
    else:
        assert all("アリバイ裏付け:" not in text for text in interrogates)


def test_mystery_corner_settles_a_contested_prediction_with_the_engine_answer(
        tmp_path, quiet_narration):
    g, now, _factory, store, switch = _setup(tmp_path, duration=30)
    prediction = FakePredictionClient()

    def sleep(seconds):
        now[0] += seconds

    adapter = _adapter(g, _corner(duration=30), switch, now, sleep,
                       prediction_factory=prediction)
    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    state = json.loads(adapter.state_path.read_text())
    session = state["session"]
    case = mystery_case.generate(session["seed"])
    assert session["prediction"]["resolved"] is True
    # The fake crowd bets o0=100 / o1=500 → the payoff winner (by points) is
    # outcome o1; the user-count tally is a 1-1 tie → lowest index (o0).
    assert session["prediction"]["hit"] is (case.culprit_index == 1)
    assert session["prediction"]["hit_by_users"] is (case.culprit_index == 0)
    end_calls = [call for call in prediction.calls if call[0] == "end"]
    assert ("end", "pred1", "LOCKED", None) in end_calls
    resolved = [call for call in end_calls if call[2] == "RESOLVED"]
    assert len(resolved) == 1
    payload = read_payload(Path(g.state_dir) / PAYLOAD_FILENAME)
    assert payload["case"]["reveal"]["culprit"]["name"] == case.culprit.name

    # The trpg-core run ledger recorded exactly one bounded entry.
    ledger = load_ledger(Path(g.state_dir) / "mystery_history.json")
    assert ledger["schema"] == 1 and len(ledger["entries"]) == 1
    entry = ledger["entries"][0]
    assert entry["outcome"] == "completed" and entry["seed"] == case.seed
    assert entry["participants"] == 2 and entry["votes_total"] == 0 and entry["polls"] == 0
    assert entry["prediction"]["hit_by_users"] is (case.culprit_index == 0)


def test_mystery_corner_refunds_an_uncontested_prediction(tmp_path, quiet_narration):
    g, now, _factory, store, switch = _setup(tmp_path, duration=30)
    prediction = FakePredictionClient(bets=(("o0", 400),))

    def sleep(seconds):
        now[0] += seconds

    adapter = _adapter(g, _corner(duration=30), switch, now, sleep,
                       prediction_factory=prediction)
    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    state = json.loads(adapter.state_path.read_text())
    session = state["session"]
    # One outcome with bets → no contest → CANCELED + refund (2026-10-15 方針).
    assert session["prediction"]["resolved"] is False
    assert ("end", "pred1", "CANCELED", None) in prediction.calls
    assert not any(call[2] == "RESOLVED" for call in prediction.calls)
    # Participation is still recorded for the refunded run (counts only).
    ledger = load_ledger(Path(g.state_dir) / "mystery_history.json")
    assert len(ledger["entries"]) == 1
    assert ledger["entries"][0]["participants"] == 1
    assert ledger["entries"][0]["prediction"]["hit_by_users"] is None


def test_mystery_corner_manual_stop_still_reveals_and_restores(tmp_path, quiet_narration):
    g, now, _factory, store, switch = _setup(tmp_path, duration=30)
    prediction = FakePredictionClient()
    calls = {"sleep": 0}

    def sleep(seconds):
        now[0] += seconds
        calls["sleep"] += 1
        if calls["sleep"] == 3:
            path = Path(g.state_dir) / STOP_REQUEST_DIR / "mystery_corner.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"state_file": "mystery_corner.json", "requested_at": now[0]}))

    adapter = _adapter(g, _corner(duration=30), switch, now, sleep,
                       prediction_factory=prediction)
    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    state = json.loads(adapter.state_path.read_text())
    assert state["status"] == "completed" and state["end_reason"] == "manual"
    assert state["session"]["revealed"] is True
    canonical, _ = store.canonical.load()
    assert canonical["active"]["game"] == "robots"
    assert not (Path(g.state_dir) / STOP_REQUEST_DIR / "mystery_corner.json").exists()


def test_mystery_corner_stop_before_start_needs_no_game_switch(tmp_path, quiet_narration):
    g, now, _factory, store, switch = _setup(tmp_path)

    def sleep(seconds):
        now[0] += seconds

    adapter = _adapter(g, _corner(), switch, now, sleep)
    path = Path(g.state_dir) / STOP_REQUEST_DIR / "mystery_corner.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"state_file": "mystery_corner.json", "requested_at": now[0]}))

    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    state = json.loads(adapter.state_path.read_text())
    assert state["status"] == "interrupted"


def test_mystery_corner_never_restores_over_an_operator_moved_runtime(tmp_path, quiet_narration):
    g, now, _factory, store, switch = _setup(tmp_path)

    def sleep(seconds):
        now[0] += seconds

    adapter = _adapter(g, _corner(), switch, now, sleep)
    request_id = str(uuid.uuid4())
    state = adapter.manager._new_state(request_id)
    adapter.manager._save(state)
    assert adapter.manager._dispatch_start(state) is None
    view_identity = state["mystery_runtime_identity"]

    # An operator moves the shared slot away from the view while it is active.
    moved = switch.switch("nsnake", payload={"expected_source": view_identity})
    assert moved.status == "succeeded"

    assert adapter.manager.run_rotation(request_id) == "completed"

    saved = json.loads(adapter.state_path.read_text())
    assert saved["status"] == "interrupted"
    assert saved["end_reason"] == "operator-moved-during-mystery"
    final, _ = store.canonical.load()
    assert final["active"]["game"] == "nsnake"


def test_mystery_session_persists_only_the_seed_and_publishes_a_verified_reveal(
        tmp_path, quiet_narration):
    g, now, _factory, store, switch = _setup(tmp_path, duration=30)

    def sleep(seconds):
        now[0] += seconds

    adapter = _adapter(g, _corner(duration=30), switch, now, sleep)
    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    state = json.loads(adapter.state_path.read_text())
    session = state["session"]
    case = mystery_case.generate(session["seed"])
    # The state holds only the seed and progress; the broadcast payload is the
    # commitment-bearing public board, and the final reveal carries its seed
    # so anyone can recompute the case with the public engine.
    assert session.get("seed") == case.seed
    reveal_payload = read_payload(Path(g.state_dir) / PAYLOAD_FILENAME)
    assert mystery_case.verify_reveal(reveal_payload["case"]["reveal"], case)


# --- #2494: mystery-only status-rail scope + poll display path ---------------


class RecordingOverlayControl:
    """Offline stand-in for the per-source OBS rail control (records calls)."""

    def __init__(self, fail=None):
        self.calls = []
        self.fail = set(fail or ())

    def __call__(self, action, source):
        self.calls.append((action, source))
        return (action, source) not in self.fail


def test_mystery_corner_hides_the_status_rails_only_while_the_board_is_live(
        tmp_path, quiet_narration):
    g, now, _factory, store, switch = _setup(tmp_path)
    control = RecordingOverlayControl()

    def sleep(seconds):
        now[0] += seconds

    adapter = _adapter(g, _corner(), switch, now, sleep, overlay_control=control)
    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    # One hide per rail when the session takes the slot, one show per rail
    # when the restore finishes; the durable obligation is cleared again.
    assert control.calls == [("hide", "statsOverlay"), ("hide", "opsOverlay"),
                             ("show", "statsOverlay"), ("show", "opsOverlay")]
    state = json.loads(adapter.state_path.read_text())
    assert state["status"] == "completed"
    assert "status_overlay_hidden_sources" not in state


def test_mystery_corner_never_hides_the_rails_when_the_slot_was_already_moved(
        tmp_path, quiet_narration):
    g, now, _factory, store, switch = _setup(tmp_path)
    control = RecordingOverlayControl()

    def sleep(seconds):
        now[0] += seconds

    adapter = _adapter(g, _corner(), switch, now, sleep, overlay_control=control)
    request_id = str(uuid.uuid4())
    state = adapter.manager._new_state(request_id)
    adapter.manager._save(state)
    assert adapter.manager._dispatch_start(state) is None
    view_identity = state["mystery_runtime_identity"]

    # An operator moves the shared slot away before the session re-enters.
    moved = switch.switch("nsnake", payload={"expected_source": view_identity})
    assert moved.status == "succeeded"

    assert adapter.manager.run_rotation(request_id) == "completed"
    saved = json.loads(adapter.state_path.read_text())
    assert saved["status"] == "interrupted"
    assert saved["end_reason"] == "operator-moved-during-mystery"
    # Review P2-2: mystery no longer owns the display, so the next corner's
    # rails are never hidden and no restore obligation is created.
    assert control.calls == []
    assert "status_overlay_hidden_sources" not in saved


def test_mystery_corner_restores_the_rails_when_the_operator_moves_mid_session(
        tmp_path, quiet_narration):
    g, now, _factory, store, switch = _setup(tmp_path)
    control = RecordingOverlayControl()
    adapter = _adapter(g, _corner(), switch, now, lambda seconds: None,
                       overlay_control=control)
    request_id = str(uuid.uuid4())
    state = adapter.manager._new_state(request_id)
    adapter.manager._save(state)
    assert adapter.manager._dispatch_start(state) is None
    view_identity = state["mystery_runtime_identity"]

    # The move lands while mystery still owns the display (between phases).
    moves = {"done": False}

    def sleep(seconds):
        now[0] += seconds
        if not moves["done"]:
            moves["done"] = True
            moved = switch.switch("nsnake", payload={"expected_source": view_identity})
            assert moved.status == "succeeded"

    adapter.manager.sleep = sleep
    assert adapter.manager.run_rotation(request_id) == "completed"
    saved = json.loads(adapter.state_path.read_text())
    assert saved["status"] == "interrupted"
    assert saved["end_reason"] == "operator-moved-during-mystery"
    # The rails hidden while mystery owned the display are handed back.
    assert control.calls == [("hide", "statsOverlay"), ("hide", "opsOverlay"),
                             ("show", "statsOverlay"), ("show", "opsOverlay")]
    assert "status_overlay_hidden_sources" not in saved


def test_mystery_corner_keeps_the_pending_sources_while_the_show_fails(
        tmp_path, quiet_narration):
    g, now, _factory, store, switch = _setup(tmp_path)
    control = RecordingOverlayControl(fail={("show", "statsOverlay"),
                                            ("show", "opsOverlay")})

    def sleep(seconds):
        now[0] += seconds

    adapter = _adapter(g, _corner(), switch, now, sleep, overlay_control=control)
    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    # A failed re-show keeps the durable per-source obligation for a retry.
    state = json.loads(adapter.state_path.read_text())
    assert state["status"] == "completed"
    assert state["status_overlay_hidden_sources"] == ["statsOverlay", "opsOverlay"]


def test_mystery_corner_retries_the_pending_restore_on_re_entry(
        tmp_path, quiet_narration):
    g, now, _factory, store, switch = _setup(tmp_path)
    control = RecordingOverlayControl(fail={("show", "statsOverlay"),
                                            ("show", "opsOverlay")})

    def sleep(seconds):
        now[0] += seconds

    adapter = _adapter(g, _corner(), switch, now, sleep, overlay_control=control)
    request_id = str(uuid.uuid4())
    assert adapter.manager.run_rotation(request_id) == "completed"
    state = json.loads(adapter.state_path.read_text())
    assert state["status_overlay_hidden_sources"] == ["statsOverlay", "opsOverlay"]

    # The same request re-enters (rotation retry / recovery): the pending
    # restore is retried and cleared on success (review P2-1)...
    control.fail.clear()
    assert adapter.manager.run_rotation(request_id) == "completed"
    state = json.loads(adapter.state_path.read_text())
    assert "status_overlay_hidden_sources" not in state
    shows = [call for call in control.calls if call[0] == "show"]
    assert len(shows) == 4      # two failed + two retried

    # ...and once cleared, a later entry calls nothing again.
    assert adapter.manager.run_rotation(request_id) == "completed"
    shows = [call for call in control.calls if call[0] == "show"]
    assert len(shows) == 4


def test_mystery_corner_carries_the_pending_restore_across_requests(
        tmp_path, quiet_narration):
    g, now, _factory, store, switch = _setup(tmp_path)
    control = RecordingOverlayControl(fail={("show", "statsOverlay"),
                                            ("show", "opsOverlay")})

    def sleep(seconds):
        now[0] += seconds

    adapter = _adapter(g, _corner(), switch, now, sleep, overlay_control=control)
    first = str(uuid.uuid4())
    assert adapter.manager.run_rotation(first) == "completed"
    state = json.loads(adapter.state_path.read_text())
    assert state["status_overlay_hidden_sources"] == ["statsOverlay", "opsOverlay"]

    # A new request starts while OBS is still down: the state replacement must
    # not wipe the old restore obligation (review P2), and the rails already
    # hidden for this corner are not hidden a second time.
    second = str(uuid.uuid4())
    assert adapter.manager.run_rotation(second) == "completed"
    state = json.loads(adapter.state_path.read_text())
    assert state["rotation_request_id"] == second
    assert state["status_overlay_hidden_sources"] == ["statsOverlay", "opsOverlay"]
    hides = [call for call in control.calls if call[0] == "hide"]
    assert hides == [("hide", "statsOverlay"), ("hide", "opsOverlay")]
    shows = [call for call in control.calls if call[0] == "show"]
    assert len(shows) == 6      # failed re-shows: run 1 exit, run 2 entry + exit

    # OBS recovers: the next entry restores each rail exactly once.
    control.fail.clear()
    assert adapter.manager.run_rotation(second) == "completed"
    state = json.loads(adapter.state_path.read_text())
    assert "status_overlay_hidden_sources" not in state
    shows = [call for call in control.calls if call[0] == "show"]
    assert len(shows) == 8

    # ...and a further entry does not restore anything again.
    assert adapter.manager.run_rotation(second) == "completed"
    shows = [call for call in control.calls if call[0] == "show"]
    assert len(shows) == 8


def test_mystery_corner_carries_only_the_owed_rail_and_hides_the_other(
        tmp_path, quiet_narration):
    g, now, _factory, store, switch = _setup(tmp_path)
    control = RecordingOverlayControl(fail={("hide", "opsOverlay"),
                                            ("show", "statsOverlay")})

    def sleep(seconds):
        now[0] += seconds

    adapter = _adapter(g, _corner(), switch, now, sleep, overlay_control=control)
    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"
    state = json.loads(adapter.state_path.read_text())
    # statsOverlay hid but its re-show failed; opsOverlay never hid.
    assert state["status_overlay_hidden_sources"] == ["statsOverlay"]

    # The next request keeps the unpaid statsOverlay restore and still hides
    # the rail it does not owe (opsOverlay).
    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"
    hides = [call for call in control.calls if call[0] == "hide"]
    assert hides == [("hide", "statsOverlay"), ("hide", "opsOverlay"),
                     ("hide", "opsOverlay")]

    # Once OBS recovers, only the owed rail is restored — exactly once.
    control.fail.clear()
    request_id = json.loads(adapter.state_path.read_text())["rotation_request_id"]
    assert adapter.manager.run_rotation(request_id) == "completed"
    state = json.loads(adapter.state_path.read_text())
    assert "status_overlay_hidden_sources" not in state
    shows = [call for call in control.calls if call[0] == "show"]
    assert shows == [("show", "statsOverlay")] * 4


def test_mystery_corner_never_shows_rails_it_did_not_hide(
        tmp_path, quiet_narration):
    g, now, _factory, store, switch = _setup(tmp_path)
    control = RecordingOverlayControl(fail={("hide", "statsOverlay"),
                                            ("hide", "opsOverlay")})

    def sleep(seconds):
        now[0] += seconds

    adapter = _adapter(g, _corner(), switch, now, sleep, overlay_control=control)
    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    # Both hide attempts failed, so the obligation is dropped and no exit
    # path shows rails this corner never hid.
    assert control.calls == [("hide", "statsOverlay"), ("hide", "opsOverlay")]
    state = json.loads(adapter.state_path.read_text())
    assert "status_overlay_hidden_sources" not in state


def test_mystery_corner_keeps_partial_hide_obligation_per_source(
        tmp_path, quiet_narration):
    g, now, _factory, store, switch = _setup(tmp_path)
    control = RecordingOverlayControl(fail={("hide", "opsOverlay")})

    def sleep(seconds):
        now[0] += seconds

    adapter = _adapter(g, _corner(), switch, now, sleep, overlay_control=control)
    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    # statsOverlay hid, opsOverlay failed: the exit restores exactly the
    # source this corner actually changed (review P2-3) — the failed one is
    # not assumed hidden, the successful one is not abandoned.
    assert control.calls == [("hide", "statsOverlay"), ("hide", "opsOverlay"),
                             ("show", "statsOverlay")]
    state = json.loads(adapter.state_path.read_text())
    assert "status_overlay_hidden_sources" not in state


def test_mystery_corner_never_touches_the_status_rails_before_the_board_is_live(
        tmp_path, quiet_narration):
    g, now, _factory, store, switch = _setup(tmp_path)
    control = RecordingOverlayControl()

    def sleep(seconds):
        now[0] += seconds

    adapter = _adapter(g, _corner(), switch, now, sleep, overlay_control=control)
    path = Path(g.state_dir) / STOP_REQUEST_DIR / "mystery_corner.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"state_file": "mystery_corner.json", "requested_at": now[0]}))

    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    # A stop before the board ever went live never touches the rails.
    assert control.calls == []
    state = json.loads(adapter.state_path.read_text())
    assert state["status"] == "interrupted"


def test_mystery_adapter_wires_the_real_status_rail_control(tmp_path):
    g, _now, _factory, _store, _switch = _setup(tmp_path)
    adapter = MysteryCornerAdapter(g, _corner(duration=5))
    # The production adapter binds the obs_control-backed control; the no-op
    # default only applies to direct manager construction (offline runs).
    assert adapter.manager.status_overlay_control is not _noop_status_overlay_control


def test_mystery_corner_displays_the_live_poll_and_its_winner_to_viewers(
        tmp_path, quiet_narration):
    g, now, _factory, store, switch = _setup(tmp_path, duration=30)
    poll = ActiveThenCompletedPoll(votes=[5, 1, 0, 0])
    payloads = []

    def sleep(seconds):
        payload = read_payload(Path(g.state_dir) / PAYLOAD_FILENAME)
        if payload is not None:
            payloads.append(payload)
        now[0] += seconds

    adapter = _adapter(g, _corner(duration=30), switch, now, sleep,
                       poll_factory=poll)
    adapter.manager.poll_wait_poll_s = 30.0
    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    polls = [p["poll"] for p in payloads if p.get("poll")]
    # While the vote is open the board shows the live poll (the viewers'
    # participation line); after it closes the carried choice is marked.
    assert any(p["status"] == "ACTIVE" and all(c["active"] for c in p["choices"])
               for p in polls)
    closed = [p for p in polls if p["status"] == "COMPLETED"]
    assert closed
    final = closed[-1]
    assert final["choices"][0]["winner"] is True and final["choices"][0]["votes"] == 5
    assert not any(choice["winner"] for choice in final["choices"][1:])
    # The participation counters reach the run ledger (counts only).
    ledger = load_ledger(Path(g.state_dir) / "mystery_history.json")
    entry = ledger["entries"][0]
    assert entry["polls"] == 4 and entry["votes_total"] == 24


def test_mystery_corner_flags_off_shows_the_designed_solo_poll_state(
        tmp_path, quiet_narration):
    g, now, _factory, store, switch = _setup(tmp_path)
    payloads = []

    def sleep(seconds):
        payload = read_payload(Path(g.state_dir) / PAYLOAD_FILENAME)
        if payload is not None:
            payloads.append(payload)
        now[0] += seconds

    # poll/prediction factories stay disabled, the production-observed state.
    adapter = _adapter(g, _corner(), switch, now, sleep)
    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    polls = [p["poll"] for p in payloads if p.get("poll")]
    # The "アンケートも予想も出ていない" run is the designed degradation: the
    # board shows the solo state and keeps no poll identity in the session.
    assert polls and all(p["status"] == "solo" for p in polls)
    session = json.loads(adapter.state_path.read_text())["session"]
    assert "investigate_poll_id" not in session
    assert "interrogate_poll_id" not in session


# --- v6 presentation handoff: public facts without hidden-truth leakage -----


def _presentation_manager(g, switch, now):
    manager = _adapter(g, _corner(duration=30), switch, now,
                       lambda _seconds: None).manager
    manager._slot_interrupted = lambda _state: None
    manager.agents_fn = lambda _g: "opencode:test"
    return manager


def _presentation_state(now):
    return {
        "rotation_request_id": str(uuid.uuid4()),
        "ends_at": now[0] + 1800,
        "mystery_runtime_identity": {"game": VIEW_NAME, "runtime_id": "r1",
                                     "generation": 1, "lease_id": "l1"},
    }


def _presentation_session(case):
    return {"seed": case.seed, "case_version": mystery_case.VERSION,
            "phase": "intro", "announced": {}, "revealed_rooms": [],
            "revealed_suspects": [], "revealed": False}


def _capture_fact_prompts(monkeypatch):
    seen = []

    def capture(_g, _agents, facts, fallback):
        seen.append(facts)
        return fallback, "ai"

    monkeypatch.setattr(mystery_narration, "generate_text", capture)
    return seen


def _case_for_pattern(pattern):
    for seed in range(500):
        case = mystery_case.generate(seed)
        if case.pattern == pattern:
            return case
    raise AssertionError(f"pattern not found: {pattern}")


def test_interrogate_overlay_and_llm_facts_carry_v6_additional_statements(
        tmp_path, monkeypatch, quiet_narration):
    g, now, _factory, _store, switch = _setup(tmp_path, duration=30)
    manager = _presentation_manager(g, switch, now)
    facts_seen = _capture_fact_prompts(monkeypatch)
    case = _case_for_pattern("slip_of_tongue")
    state = _presentation_state(now)
    session = _presentation_session(case)

    manager._phase_poll(state, case, session, "interrogate", 0)

    index = session["revealed_suspects"][-1]
    sighting = case.sighting_of(index)
    assert sighting is not None
    assert facts_seen and "追加証言: " + sighting.text in facts_seen[-1]
    assert "追加証言では" in quiet_narration[-1]["speech"]
    assert "追加証言：" + sighting.text in quiet_narration[-1]["overlay"]
    # Public interrogation facts never carry the hidden method/motive labels.
    assert case.method not in facts_seen[-1]
    assert case.motive not in facts_seen[-1]


def test_deduction_overlay_and_llm_facts_carry_archetype_anomaly_and_public_dossier(
        tmp_path, monkeypatch, quiet_narration):
    for pattern in mystery_case.PATTERNS:
        subdir = tmp_path / pattern
        subdir.mkdir()
        g, now, _factory, _store, switch = _setup(subdir, duration=30)
        manager = _presentation_manager(g, switch, now)
        facts_seen = _capture_fact_prompts(monkeypatch)
        case = _case_for_pattern(pattern)
        state = _presentation_state(now)
        session = _presentation_session(case)
        before = len(quiet_narration)

        manager._phase_deduction(state, case, session)

        assert facts_seen
        facts = facts_seen[-1]
        assert "推理アーキタイプ: " + mystery_case.PATTERN_LABELS[pattern] in facts
        assert "冒頭の異変: " + case.intro[2] in facts
        assert "推理の切り口: " in facts
        assert "手がかり" in facts and "アリバイ" in facts
        # The LLM facts are the public dossier only: hidden solution fields
        # are absent even though public clues may mention a suspect by name.
        assert case.method not in facts
        assert case.motive not in facts
        assert case.method_how not in facts
        overlay = quiet_narration[before]["overlay"]
        speech = quiet_narration[before]["speech"]
        assert mystery_case.PATTERN_LABELS[pattern] in speech
        assert "犯人は" not in speech and "犯人は" not in overlay
        if pattern == "slip_of_tongue":
            assert "追加証言" in facts


def test_case_version_gate_accepts_v6_and_rejects_mid_session_version_change(tmp_path):
    from docich.mystery_corner import CASE_VERSION

    assert CASE_VERSION == mystery_case.VERSION == 6
    g, now, _factory, _store, switch = _setup(tmp_path, duration=30)
    manager = _adapter(g, _corner(duration=30), switch, now, lambda _s: None).manager
    case = mystery_case.generate(77)
    session = _presentation_session(case)
    assert manager._case(session).seed == case.seed
    session["case_version"] = 5
    with pytest.raises(MysteryCornerError, match="version changed"):
        manager._case(session)


# --- #2757: deducible material before the prediction, explained reveal -------


def _derive_culprit_from_board(board):
    """Solve the published v6 dossier through the trick's public evidence."""
    suspects = board["suspects"]
    clues = [room.get("clue") or "" for room in board["rooms"]]
    names = {suspect["index"]: suspect["name"] for suspect in suspects}

    def named(text):
        return {index for index, name in names.items() if name and name in text}

    if board.get("pattern_id") == "time_shift":
        truth = next((text for text in clues
                      if "ずれていた" in text and text.count(":") >= 2), "")
        times = re.findall(r"\d{1,2}:\d{2}", truth)
        true_time = next((time for time in times if time != board.get("time")), "")
        covered = set()
        for text in clues:
            if true_time and true_time in text:
                covered.update(named(text))
        return [suspect["index"] for suspect in suspects
                if suspect["index"] not in covered]

    if board.get("pattern_id") == "slip_of_tongue":
        scene = next((text for text in clues if "公開前の細部" in text), "")
        detail = scene.split("は公開前の細部", 1)[0].rsplit("。", 1)[-1].strip(" 「」")
        return [suspect["index"] for suspect in suspects
                if detail and detail in (suspect.get("sighting") or "")]

    if board.get("pattern_id") == "frame_swap":
        scene = next((text for text in clues if "倒れていた" in text), "")
        decoys = [suspect for suspect in suspects
                  if suspect.get("trait") and suspect["trait"] in scene]
        link = next((text for text in clues if "を借りた" in text), "")
        linked = named(link)
        if len(decoys) != 1 or not linked:
            return []
        decoy = decoys[0]["index"]
        return sorted(index for index in linked if index != decoy)

    if board.get("pattern_id") == "two_factor":
        factor_a_text = next((text for text in clues if "条件A" in text), "")
        factor_b_text = next((text for text in clues if "条件B" in text), "")
        return sorted(named(factor_a_text) & named(factor_b_text))

    return []


def test_prediction_opens_on_a_complete_and_uniquely_deducible_dossier(
        tmp_path, quiet_narration):
    """#2757 A: by the time viewers can bet, the published board alone solves it."""
    g, now, _factory, store, switch = _setup(tmp_path, duration=30)
    payloads = []

    def sleep(seconds):
        payload = read_payload(Path(g.state_dir) / PAYLOAD_FILENAME)
        if payload is not None:
            payloads.append(payload)
        now[0] += seconds

    adapter = _adapter(g, _corner(duration=30), switch, now, sleep,
                       prediction_factory=FakePredictionClient())
    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    session = json.loads(adapter.state_path.read_text())["session"]
    case = mystery_case.generate(session["seed"])

    phases = [payload["phase"] for payload in payloads]
    assert "deduction" in phases and "prediction" in phases
    assert phases.index("deduction") < phases.index("prediction")

    first_prediction = next(p for p in payloads if p["phase"] == "prediction")
    board = first_prediction["case"]
    assert "reveal" not in board
    # Nothing is left for later: every room's clue and every alibi is public.
    assert all(room["searched"] and room.get("clue") for room in board["rooms"])
    assert all(suspect.get("alibi") and suspect.get("alibi_room")
               for suspect in board["suspects"])

    contradicted = _derive_culprit_from_board(board)
    assert contradicted == [case.culprit_index]
    assert mystery_case.solve(case) == case.culprit_index


def test_reveal_board_and_speech_explain_the_case(tmp_path, quiet_narration):
    """#2757 B: board and voice both carry the story, motive and reasoning."""
    g, now, _factory, store, switch = _setup(tmp_path, duration=30)
    payloads = []

    def sleep(seconds):
        payload = read_payload(Path(g.state_dir) / PAYLOAD_FILENAME)
        if payload is not None:
            payloads.append(payload)
        now[0] += seconds

    adapter = _adapter(g, _corner(duration=30), switch, now, sleep,
                       prediction_factory=FakePredictionClient())
    assert adapter.manager.run_rotation(str(uuid.uuid4())) == "completed"

    session = json.loads(adapter.state_path.read_text())["session"]
    case = mystery_case.generate(session["seed"])

    reveal_steps = [payload.get("reveal_step") for payload in payloads
                    if payload["phase"] == "reveal"]
    # The chunked reveal waits re-read the same board every poll tick, so
    # collapse consecutive duplicates before checking the part order.
    collapsed = [step for i, step in enumerate(reveal_steps)
                 if i == 0 or step != reveal_steps[i - 1]]
    assert collapsed[:len(REVEAL_PARTS)] == list(
        range(1, len(REVEAL_PARTS) + 1))

    final_board = next(p for p in reversed(payloads) if p["phase"] == "reveal")["case"]
    published = final_board["reveal"]
    assert mystery_case.verify_reveal(published, case)
    assert published["timeline"] and published["contradiction"]
    assert published["method_how"] and published["method_evidence"]
    assert published["motive_reason"] and published["motive_evidence"]
    assert len(published["exclusions"]) == len(case.suspects) - 1

    spoken = [item for item in quiet_narration if item["kind"] == "reveal"]
    assert len(spoken) == len(REVEAL_PARTS)
    speech_blob = "".join(item["speech"] for item in spoken)
    overlay_blob = "".join(item["overlay"] for item in spoken)
    for blob in (speech_blob, overlay_blob):
        assert case.culprit.name in blob
        assert case.method_evidence in blob
        assert case.motive in blob
        assert "両立しない" in blob
    # The verification facts ride along with the verdict (board + voice).
    assert case.commitment[:16] in overlay_blob
    assert str(case.seed) in overlay_blob
    assert "種" in speech_blob
    assert mystery_case.PATTERN_LABELS[case.pattern] in overlay_blob
    assert case.intro[2] in speech_blob
    for line in published["exclusions"]:
        assert line in overlay_blob


def test_reveal_overlay_and_facts_argument_carry_v6_trick_context(tmp_path, quiet_narration):
    for pattern in mystery_case.PATTERNS:
        subdir = tmp_path / ("reveal_" + pattern)
        subdir.mkdir()
        g, now, _factory, _store, switch = _setup(subdir, duration=30)
        manager = _reveal_manager(g, switch, now,
                                  lambda seconds: now.__setitem__(0, now[0] + seconds))
        case = _case_for_pattern(pattern)
        state = _reveal_state(now)
        session = _fresh_reveal_session(case)
        speak_calls = []
        original = manager._speak

        def spy(*args, **kwargs):
            speak_calls.append(kwargs)
            return original(*args, **kwargs)

        manager._speak = spy
        before = len(quiet_narration)
        manager._phase_reveal(state, case, session)

        assert len(speak_calls) == len(REVEAL_PARTS)
        facts = speak_calls[0].get("facts") or ""
        assert "トリック: " + mystery_case.PATTERN_LABELS[pattern] in facts
        assert "冒頭の異変: " + case.intro[2] in facts
        overlays = "".join(item["overlay"] for item in quiet_narration[before:])
        assert mystery_case.PATTERN_LABELS[pattern] in overlays
        assert case.method_how in overlays


def test_reveal_resumes_only_the_missing_parts(tmp_path, quiet_narration):
    """#2757 B: the four reveal parts are individually at-most-once.

    A crash between parts must not repeat what already played, and a re-entry
    must still speak the rest (the reason ``_phase_reveal`` is resumable).
    """
    g, now, _factory, _store, switch = _setup(tmp_path, duration=30)
    manager = _adapter(g, _corner(duration=30), switch, now,
                       lambda seconds: now.__setitem__(0, now[0] + seconds)).manager
    # These checks exercise the at-most-once narration markers, not slot
    # ownership: pin the slot as still ours (#6073 — a real "moved" now
    # stops the reveal loop before the remaining parts are announced).
    manager._slot_interrupted = lambda _state: None
    case = mystery_case.generate(4321)
    state = {
        "rotation_request_id": str(uuid.uuid4()),
        "ends_at": now[0] + 1800,
        "mystery_runtime_identity": {"game": VIEW_NAME, "runtime_id": "r1",
                                     "generation": 1, "lease_id": "l1"},
    }

    def fresh_session(announced=None, done=False):
        return {"seed": case.seed, "case_version": mystery_case.VERSION,
                "phase": "prediction", "announced": dict(announced or {}),
                "revealed_rooms": [], "revealed_suspects": [],
                "revealed": True, "reveal_done": done}

    session = fresh_session()
    manager._phase_reveal(state, case, session)
    assert session["reveal_done"] is True
    assert [item["kind"] for item in quiet_narration] == ["reveal"] * len(REVEAL_PARTS)

    # Re-entering a finished reveal speaks nothing again.
    before = len(quiet_narration)
    manager._phase_reveal(state, case, session)
    assert len(quiet_narration) == before

    # A run that died after the first two parts speaks exactly the rest.
    resumed = fresh_session({"reveal:verdict": True, "reveal:story": True})
    before = len(quiet_narration)
    manager._phase_reveal(state, case, resumed)
    assert len(quiet_narration) - before == len(REVEAL_PARTS) - 2
    assert resumed["reveal_done"] is True


def test_mystery_settle_released_failure_retires_the_failed_owner(tmp_path):
    """#3682: the hook terminalizes a released failed owner on a proven slot."""
    g, now, _factory, _store, switch = _setup(tmp_path)
    manager = _adapter(g, _corner(), switch, now, lambda _s: None).manager
    request_id = str(uuid.uuid4())
    manager._save({
        "schema_version": 1, "game": VIEW_NAME, "status": "failed",
        "rotation_request_id": request_id, "start_request_id": request_id,
        "switch_request_id": request_id, "completed_at": now[0] - 10,
    })

    assert manager.settle_released_failure(request_id) is True

    state = json.loads(manager.state_path.read_text())
    assert state["status"] == "interrupted"
    assert state["end_reason"] == "released-failure-before-retry"


def test_a_round_boundary_timeout_does_not_wedge_later_mystery_rotations(tmp_path, quiet_narration):
    """#3682 end to end: the failure chain that stalled the rotation for ~15 hours.

    Production (2026-10-31 -> 11-07): the switch ``sorengame -> mystery-view`` timed
    out waiting for the current game's round boundary and rolled back, leaving the
    mystery state file ``failed``. Every later start then died with "another mystery
    execution owns the state" before a switch was even requested, so each attempt
    consumed a rotation slot until the release evidence was evicted from the bounded
    audit. The unit tests cover the settle hook alone; this one covers the chain.
    """
    g, now, factory, _store, switch = _setup(tmp_path)

    def sleep(seconds):
        now[0] += seconds

    manager = _adapter(g, _corner(), switch, now, sleep).manager

    # The game that is on air never reaches its round boundary in time.
    source = next(a for a in factory.adapters.values() if a.spec.game == "robots")
    source.requires_round_boundary = True
    del source.request_round_boundary          # expose the blocking class method
    source.round_boundary_timeout_s = 0.2

    first = str(uuid.uuid4())
    with pytest.raises(MysteryCornerError, match="did not succeed"):
        manager.run_rotation(first)
    state = json.loads(manager.state_path.read_text())
    assert state["status"] == "failed"
    assert state["rotation_request_id"] == first
    assert "boundary_wait" in source.events and "boundary_ack" not in source.events

    # Before the fix this refusal was permanent: no later request could start.
    second = str(uuid.uuid4())
    with pytest.raises(MysteryCornerError, match="another mystery execution owns the state"):
        manager.run_rotation(second)

    # The rotation settles the released owner (it proved the shared slot is free).
    assert manager.settle_released_failure(first) is True
    retired = json.loads(manager.state_path.read_text())
    assert retired["status"] == "interrupted"
    assert retired["end_reason"] == "released-failure-before-retry"

    # The round boundary is reachable again: the next rotation really starts and finishes.
    source.boundary_release.set()
    assert manager.run_rotation(second) == "completed"
    final = json.loads(manager.state_path.read_text())
    assert final["status"] == "completed" and final["rotation_request_id"] == second
    assert final["mystery_runtime_identity"]["game"] == VIEW_NAME


def test_mystery_settle_released_failure_refuses_live_or_foreign_owners(tmp_path):
    g, now, _factory, _store, switch = _setup(tmp_path)
    manager = _adapter(g, _corner(), switch, now, lambda _s: None).manager
    request_id = str(uuid.uuid4())
    manager._save({"schema_version": 1, "game": VIEW_NAME, "status": "failed",
                   "rotation_request_id": request_id})

    # A different request id is never permission to retire this owner.
    assert manager.settle_released_failure(str(uuid.uuid4())) is False
    # A still-busy owner is untouched.
    manager._save({"schema_version": 1, "game": VIEW_NAME, "status": "active",
                   "rotation_request_id": request_id})
    assert manager.settle_released_failure(request_id) is False


def _reveal_state(now, *, past_ends=False):
    return {
        "rotation_request_id": str(uuid.uuid4()),
        "ends_at": now[0] - 5 if past_ends else now[0] + 1800,
        "mystery_runtime_identity": {"game": VIEW_NAME, "runtime_id": "r1",
                                     "generation": 1, "lease_id": "l1"},
    }


def _fresh_reveal_session(case):
    return {"seed": case.seed, "case_version": mystery_case.VERSION,
            "phase": "reveal", "announced": {}, "revealed_rooms": [],
            "revealed_suspects": [], "revealed": True, "reveal_done": False}


def _reveal_manager(g, switch, now, sleep, *, audio=True):
    manager = _adapter(g, _corner(duration=30, audio_enabled=audio), switch, now,
                       sleep).manager
    # The reveal waits observe slot ownership; these unit checks exercise the
    # waits themselves, so pin the slot as still ours.
    manager._slot_interrupted = lambda _state: None
    return manager


def test_reveal_parts_never_zero_skip_past_the_end_time(tmp_path, quiet_narration):
    """``ends_at`` caps the earlier phases only: the committed reveal still
    gives every part its minimum dwell and waits out the narration estimate
    instead of collapsing to ``_grace_display``'s 0-second skip."""
    g, now, _factory, _store, switch = _setup(tmp_path, duration=30)
    manager = _reveal_manager(g, switch, now,
                              lambda s: now.__setitem__(0, now[0] + s))
    case = mystery_case.generate(4321)
    state = _reveal_state(now, past_ends=True)
    session = _fresh_reveal_session(case)

    start = now[0]
    manager._phase_reveal(state, case, session)

    assert session["reveal_done"] is True
    # 4 parts x minimum dwell, plus the estimated-speech fallback for each
    # (the offline queue directory is not observable in tests).
    assert now[0] - start >= len(REVEAL_PARTS) * MIN_REVEAL_PART_SECONDS
    assert [item["kind"] for item in quiet_narration] == ["reveal"] * len(REVEAL_PARTS)


def test_reveal_drains_queued_narration_before_advancing(
        tmp_path, monkeypatch, quiet_narration):
    """With an observable queue the part waits until its ``mystery:*`` marker
    leaves the queue — and releases as soon as it does, not at the timeout."""
    g, now, _factory, _store, switch = _setup(tmp_path, duration=30)
    queue = tmp_path / "soren_queue"
    queue.mkdir()
    monkeypatch.setenv("COMMENT_QUEUE_DIR", str(queue))
    marker = queue / "comment_announce_1_1_1_mystery:reveal.txt"
    marker.write_text("queued")
    t0 = now[0]

    def sleep(seconds):
        now[0] += seconds
        # The audio worker finishes the marker partway through part one.
        if now[0] - t0 > 50:
            marker.unlink(missing_ok=True)

    manager = _reveal_manager(g, switch, now, sleep)
    case = mystery_case.generate(4321)
    state = _reveal_state(now)
    session = _fresh_reveal_session(case)

    manager._phase_reveal(state, case, session)

    elapsed = now[0] - t0
    # Past the pure 200s dwell (the drain waited for the marker) but nowhere
    # near the per-part timeout (the drain released early).
    assert sum(seconds for _n, seconds in REVEAL_PARTS) < elapsed
    assert elapsed < sum(seconds for _n, seconds in REVEAL_PARTS) + VOICE_DRAIN_TIMEOUT_S
    assert session["reveal_done"] is True


def test_reveal_audio_drain_is_bounded_when_the_queue_never_drains(
        tmp_path, monkeypatch, quiet_narration):
    """A stuck audio worker can never hang the corner: every part's drain is
    capped at ``VOICE_DRAIN_TIMEOUT_S`` and the reveal still completes."""
    g, now, _factory, _store, switch = _setup(tmp_path, duration=30)
    queue = tmp_path / "soren_queue"
    queue.mkdir()
    monkeypatch.setenv("COMMENT_QUEUE_DIR", str(queue))
    (queue / "comment_announce_1_1_1_mystery:reveal.txt").write_text("stuck")

    manager = _reveal_manager(g, switch, now,
                              lambda s: now.__setitem__(0, now[0] + s))
    case = mystery_case.generate(4321)
    state = _reveal_state(now)
    session = _fresh_reveal_session(case)

    start = now[0]
    manager._phase_reveal(state, case, session)

    elapsed = now[0] - start
    dwell = sum(seconds for _n, seconds in REVEAL_PARTS)
    assert session["reveal_done"] is True
    # Each part spent its full bounded drain budget on the stuck marker.
    assert elapsed >= dwell + len(REVEAL_PARTS) * VOICE_DRAIN_TIMEOUT_S - 1.0
    assert elapsed <= dwell + len(REVEAL_PARTS) * VOICE_DRAIN_TIMEOUT_S + 1.0


def test_reveal_wait_aborts_on_slot_loss_and_manual_stop(
        tmp_path, quiet_narration):
    """``"moved"`` (slot taken by another owner) or a manual stop ends every
    reveal wait on the first tick.

    #6073 policy split: on ``"moved"`` the reveal loop also stops before
    the next part, so nothing more is written or queued for the corner
    that now owns the slot. A manual stop keeps the committed ending —
    the remaining parts are still announced while their waits abort —
    because this corner still owns the slot."""
    g, now, _factory, _store, switch = _setup(tmp_path, duration=30)
    case = mystery_case.generate(4321)

    # Slot loss: the real ``_slot_interrupted`` sees the canonical robots
    # owner instead of this corner's identity, so the loop breaks before
    # even the first part is announced.
    manager = _adapter(g, _corner(duration=30, audio_enabled=True), switch, now,
                       lambda s: now.__setitem__(0, now[0] + s)).manager
    state = _reveal_state(now)
    session = _fresh_reveal_session(case)
    start = now[0]
    manager._phase_reveal(state, case, session)
    assert now[0] - start < MIN_REVEAL_PART_SECONDS
    assert session["reveal_done"] is True
    assert quiet_narration == []

    # Manual stop with the slot still ours: every part is still announced
    # (the committed ending), each wait aborting on the first tick.
    manager2 = _reveal_manager(g, switch, now,
                               lambda s: now.__setitem__(0, now[0] + s))
    manager2._stop_requested = lambda: True
    state2 = _reveal_state(now)
    session2 = _fresh_reveal_session(case)
    before = len(quiet_narration)
    start = now[0]
    manager2._phase_reveal(state2, case, session2)
    assert now[0] - start < MIN_REVEAL_PART_SECONDS
    assert len(quiet_narration) - before == len(REVEAL_PARTS)


def test_reveal_loop_stops_enqueueing_parts_once_the_slot_moves(
        tmp_path, quiet_narration):
    """#6073: a slot loss *during* the reveal must stop the remaining parts
    — their ``_write_view``/``_speak`` would otherwise land on the shared
    board and audio queue while another corner owns the slot."""
    g, now, _factory, _store, switch = _setup(tmp_path, duration=30)
    manager = _reveal_manager(g, switch, now,
                              lambda s: now.__setitem__(0, now[0] + s))
    case = mystery_case.generate(4321)
    state = _reveal_state(now)
    session = _fresh_reveal_session(case)
    # The slot is ours for the pre-publish guard (#6104) and for part one's
    # own check, then moves away during that dwell — every later
    # ``_slot_interrupted`` reports ``"moved"``.
    calls = {"n": 0}

    def interrupted(_state):
        calls["n"] += 1
        return None if calls["n"] <= 2 else "moved"

    manager._slot_interrupted = interrupted
    manager._phase_reveal(state, case, session)

    assert session["reveal_done"] is True
    # Only the in-flight first part was announced; parts 2-4 never reached
    # ``_speak`` and their narration was never queued.
    assert [item["kind"] for item in quiet_narration] == ["reveal"]


def test_reveal_skips_the_first_publish_when_the_slot_already_moved(
        tmp_path, quiet_narration, monkeypatch):
    """docich#6104: the step-1 board write happens before the loop guard, so
    a reveal that starts with the slot already moved still wrote the board and
    refreshed the next owner's radio flag. Nothing may be written at all."""
    g, now, _factory, _store, switch = _setup(tmp_path, duration=30)
    manager = _reveal_manager(g, switch, now,
                              lambda s: now.__setitem__(0, now[0] + s))
    case = mystery_case.generate(4321)
    state = _reveal_state(now)
    session = _fresh_reveal_session(case)

    writes = []
    flags = []

    def record_view(*args, **kwargs):
        writes.append(kwargs)

    def record_flag(*args, **kwargs):
        flags.append(args)

    manager._slot_interrupted = lambda _state: "moved"
    monkeypatch.setattr(manager, '_write_view', record_view)
    monkeypatch.setattr(manager, '_refresh_program_flag', record_flag)

    manager._phase_reveal(state, case, session)

    assert writes == []
    assert flags == []
    assert quiet_narration == []
    assert session["reveal_done"] is True

def test_reveal_part_wait_does_not_double_count_the_speech_estimate(
        tmp_path, quiet_narration):
    """#6073: with no observable audio queue the part waited the full dwell
    *and then* the whole speech estimate, though the narration had already
    been playing during the dwell. The budget is ``max(dwell, estimate)``
    measured from the enqueue."""
    g, now, _factory, _store, switch = _setup(tmp_path, duration=30)
    manager = _reveal_manager(g, switch, now,
                              lambda s: now.__setitem__(0, now[0] + s))
    state = _reveal_state(now)

    # Estimate (≈10.5s for 3 chars) < dwell (45s): wait exactly the dwell.
    start = now[0]
    manager._reveal_part_wait(state, seconds=45, spoken="短い")
    assert now[0] - start == pytest.approx(45.0)

    # Estimate (60s for 300 chars) > dwell (30s): wait the estimate, not
    # dwell + estimate (the old behaviour waited ~90s here).
    start = now[0]
    manager._reveal_part_wait(state, seconds=30, spoken="あ" * 300)
    assert now[0] - start == pytest.approx(60.0)


def test_wait_audio_bounds_and_aborts(tmp_path, monkeypatch, quiet_narration):
    """The pre-restore drain: releases when the queue empties, caps at the
    timeout when it does not, and returns at once for a manual stop."""
    g, now, _factory, _store, switch = _setup(tmp_path, duration=30)
    queue = tmp_path / "soren_queue"
    queue.mkdir()
    monkeypatch.setenv("COMMENT_QUEUE_DIR", str(queue))
    marker = queue / "comment_announce_9_9_9_mystery:intro.txt"
    marker.write_text("queued")
    manager = _reveal_manager(g, switch, now,
                              lambda s: now.__setitem__(0, now[0] + s))
    state = _reveal_state(now)

    # Drains early once the worker removes the marker.
    def sleep(seconds):
        now[0] += seconds
        if now[0] - start > 5:
            marker.unlink(missing_ok=True)

    manager.sleep = sleep
    start = now[0]
    manager._wait_audio(state)
    assert 0 < now[0] - start < VOICE_DRAIN_TIMEOUT_S

    # A stuck marker costs exactly the bounded timeout, never a hang.
    (queue / "comment_announce_8_8_8_mystery:intro.txt").write_text("stuck")
    manager.sleep = lambda s: now.__setitem__(0, now[0] + s)
    start = now[0]
    manager._wait_audio(state)
    assert now[0] - start == pytest.approx(VOICE_DRAIN_TIMEOUT_S)

    # Manual stop aborts on the first tick even with items in flight.
    manager._stop_requested = lambda: True
    start = now[0]
    manager._wait_audio(state)
    assert now[0] - start == 0
