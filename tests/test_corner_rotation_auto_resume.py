"""A latched reservation whose corner execution died mid-run resumes (#8848).

The latch itself proves the executing tick already left ``execute()``: a
non-terminal owner row for the same request cannot have a live driver, so
the timer hands the reservation back to the normal tick and the corner's
own crash-resume state machine finishes it. The release is bounded per
request so a corner that deterministically raises cannot loop forever.
"""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from test_corner_rotation_failed_corner import (  # noqa: E402
    CLEAN_CANONICAL, Executor, Store, build, last_failure, ledger, owned_canonical,
)
from docich.corner_rotation import (  # noqa: E402
    AUTO_RESUME_ATTEMPT_LIMIT,
    RotationError,
)


def latched_manager(tmp_path, **kwargs):
    kwargs.setdefault(
        "storages",
        {"a": Store(canonical=owned_canonical("gamea")),
         "b": Store(canonical=owned_canonical("gameb"))})
    kwargs.setdefault("executor", Executor(result="failed"))
    manager, clock, executor, adapters = build(tmp_path, **kwargs)
    with pytest.raises(RotationError):
        manager.tick()
    state = ledger(manager)
    assert state["status"] == "recovery_required"
    return manager, clock, executor, adapters, state["pending"]


def test_unfinished_owner_resumes_through_the_normal_tick(tmp_path):
    manager, _clock, executor, adapters, pending = latched_manager(tmp_path)
    blocked = pending["corner"]
    # The corner execution raised mid-run: its owner row is still live.
    adapters[blocked].states = [{"status": "active", "started_at": 1.0,
                                 "rotation_request_id": pending["request_id"]}]
    executor.result = "completed"

    result = manager.tick()

    assert result["corner"] == blocked
    after = ledger(manager)
    assert after["status"] == "ready"
    assert after["pending"] is None
    assert after["auto_resume"]["attempts"] == 1
    # The failure row belongs to the original raise, not to the resume.
    assert last_failure(after)["resolution"] == "recovery-required"
    # The corner completed through re-execution, so no release was recorded.
    assert after["last_result"]["status"] == "completed"
    assert len(executor.calls) == 2


def test_terminal_owner_never_triggers_a_resume(tmp_path):
    manager, clock, executor, adapters, pending = latched_manager(tmp_path)
    blocked = pending["corner"]
    adapters[blocked].states = [{"status": "completed", "started_at": 1.0,
                                 "completed_at": 2.0,
                                 "rotation_request_id": pending["request_id"]}]
    clock[0] += 120
    executor.result = "completed"

    manager.tick()

    # The finished owner may release the latch through the older slot proofs,
    # but it must never consume the resume budget.
    assert ledger(manager).get("auto_resume") is None


def test_absent_owner_keeps_the_latch_without_a_resume(tmp_path):
    manager, clock, _executor, _adapters, _pending = latched_manager(tmp_path)
    clock[0] += 120

    outcome = manager.tick()

    assert outcome["status"] == "recovery_required"
    assert ledger(manager).get("auto_resume") is None


def test_resume_backoff_spaces_out_repeated_failures(tmp_path):
    manager, clock, executor, adapters, pending = latched_manager(tmp_path)
    blocked = pending["corner"]
    adapters[blocked].states = [{"status": "restoring", "started_at": 1.0,
                                 "rotation_request_id": pending["request_id"]}]

    # First resume release re-executes in the same tick; the corner raises
    # again and the latch returns with one attempt spent.
    with pytest.raises(RotationError):
        manager.tick()
    assert ledger(manager)["auto_resume"]["attempts"] == 1
    calls_after_first = len(executor.calls)

    # Inside the backoff window the latch stays closed and nothing re-runs.
    clock[0] += 60
    outcome = manager.tick()
    assert outcome["status"] == "recovery_required"
    assert len(executor.calls) == calls_after_first

    # Past the backoff the next attempt is released.
    clock[0] += 300
    executor.result = "completed"
    result = manager.tick()
    assert result["corner"] == blocked
    after = ledger(manager)
    assert after["status"] == "ready"
    assert after["auto_resume"]["attempts"] == 2


def test_resume_budget_exhaustion_keeps_the_latch(tmp_path):
    manager, clock, _executor, adapters, pending = latched_manager(tmp_path)
    blocked = pending["corner"]
    adapters[blocked].states = [{"status": "active", "started_at": 1.0,
                                 "rotation_request_id": pending["request_id"]}]

    for attempt in range(AUTO_RESUME_ATTEMPT_LIMIT):
        with pytest.raises(RotationError):
            manager.tick()
        assert ledger(manager)["auto_resume"]["attempts"] == attempt + 1
        clock[0] += 3000

    # The budget is spent: the latch now stays for the operator even far
    # past every backoff, and no further execution is attempted.
    outcome = manager.tick()
    assert outcome["status"] == "recovery_required"
    clock[0] += 3000
    outcome = manager.tick()
    assert outcome["status"] == "recovery_required"
    assert ledger(manager)["auto_resume"]["attempts"] == AUTO_RESUME_ATTEMPT_LIMIT


def test_other_requests_owner_rows_do_not_resume(tmp_path):
    manager, clock, _executor, adapters, pending = latched_manager(tmp_path)
    blocked = pending["corner"]
    adapters[blocked].states = [{"status": "active", "started_at": 1.0,
                                 "rotation_request_id": "some-older-request"}]
    clock[0] += 120

    outcome = manager.tick()

    assert outcome["status"] == "recovery_required"
    assert ledger(manager).get("auto_resume") is None
