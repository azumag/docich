from __future__ import annotations

from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich.trading.free_strategy.contract import Artifact, StrategyError  # noqa: E402
from docich.trading.free_strategy.store import (  # noqa: E402
    LabStore,
    MAX_OBSERVED_EXPERIMENTS,
)

IMAGE = "sha256:" + "a" * 64


def _artifact(number: int) -> Artifact:
    return Artifact.create(
        source=(
            "def decide(context): return "
            f"{{'schema_version':1,'target_positions':[],'state':{{'n':{number}}},'reason':'wait'}}"
        ),
        image=IMAGE,
        name=f"capacity-{number}",
        family="capacity",
        thesis=f"independent observation slot {number}",
        symbols=["BTC/JPY"],
    )


def _register_create(store: LabStore, number: int, *, now: float) -> str:
    artifact = _artifact(number)
    store.register(artifact)
    return store.create(artifact.digest, now=now, capital="10000", days=1)


def test_paused_experiment_still_consumes_observation_capacity(tmp_path):
    store = LabStore(tmp_path / "lab.sqlite3")
    try:
        first = _register_create(store, 1, now=1000.0)
        store.pause(first)
        second = _register_create(store, 2, now=1001.0)
        third = _register_create(store, 3, now=1002.0)
        fourth = _register_create(store, 4, now=1003.0)

        assert MAX_OBSERVED_EXPERIMENTS == 4
        assert store.observed_ids() == [first, second, third, fourth]
        assert store.active_ids() == [second, third, fourth]

        fifth = _artifact(5)
        store.register(fifth)
        with pytest.raises(StrategyError, match="experiment_capacity"):
            store.create(fifth.digest, now=1004.0, capital="10000", days=1)

        # Completing the paused observation frees exactly one research slot.
        with store.transaction():
            store.db.execute("UPDATE experiments SET phase='review_due' WHERE id=?", (first,))
        fifth_id = store.create(fifth.digest, now=1005.0, capital="10000", days=1)
        assert store.observed_ids() == [second, third, fourth, fifth_id]
    finally:
        store.close()

