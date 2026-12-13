"""How the LIVE worker places new buys: taker (walk the asks) or maker (rest at the bid).

Owner switch: ``<live root>/owner/execution.json``::

    {"buy": "maker"}                       # rest new buys at the best bid for 600 s
    {"buy": "taker", "edge_filter": false} # the original behaviour, no cost check

``buy`` defaults to ``"taker"`` (the behaviour before this file existed) and ``edge_filter``
to ``true``.  A missing file gives the defaults.  A file that cannot be read or does not
match this shape also gives the defaults and reports ``invalid=True``: falling back to the
long-running taker path is the safe direction, and the cost check stays on.

Sells are unchanged in every mode: they keep walking the bids with the 45 s TTL, because an
exit that waits can lose more than the fee it saves.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .paths import live_layout
from .sizing import BUY_EXECUTIONS, SizingSettings

FILENAME = "execution.json"
MAX_BYTES = 4096


@dataclass(frozen=True)
class Execution:
    buy: str = "taker"
    edge_filter: bool = True
    invalid: bool = False

    def sizing_settings(self) -> SizingSettings:
        return SizingSettings(buy_execution=self.buy, edge_filter=self.edge_filter)

    def buy_ttl_s(self) -> int | None:
        """The TTL for open buy orders, or None for the common order TTL."""
        return SizingSettings().maker_ttl_s if self.buy == "maker" else None


def parse(data: object) -> Execution | None:
    if not isinstance(data, dict) or set(data) - {"buy", "edge_filter"}:
        return None
    buy = data.get("buy", "taker")
    edge_filter = data.get("edge_filter", True)
    if buy not in BUY_EXECUTIONS or not isinstance(edge_filter, bool):
        return None
    return Execution(buy=buy, edge_filter=edge_filter)


def read_execution(state_dir) -> Execution:
    """The owner's execution choice; never raises."""
    if state_dir is None:
        return Execution()
    try:
        path = live_layout(state_dir).owner_dir / FILENAME
        if not path.exists():
            return Execution()
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
            return Execution(invalid=True)
        parsed = parse(json.loads(Path(path).read_text(encoding="utf-8")))
    except Exception:
        return Execution(invalid=True)
    return parsed if parsed is not None else Execution(invalid=True)
