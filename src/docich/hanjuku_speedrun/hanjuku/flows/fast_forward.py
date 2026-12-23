"""Hold L and R while the free map only waits: the field runs twice as fast.

Measured on the real ROM (2026-12-24) from one chapter-2 state: the next castle
attack was announced after 538 frames without input, 272 with L+R held, 366
with L alone and 386 with R alone. Owner's request, 2026-12-24.
"""
from __future__ import annotations

from docich.hanjuku_speedrun.hanjuku.strategy.rta_chart import QUIET_OBSERVATIONS, waiting  # noqa: F401

HOLD_MS = 1000


def step(mem, kind, previous_kind, actions):
    """The hold for an idle free map, else the planned input."""
    if actions or kind != 'map' or previous_kind != 'map' or mem.get('battle') or not waiting(mem):
        return actions
    return [{'type': 'pad', 'buttons': ['l', 'r'], 'hold_ms': HOLD_MS}]
