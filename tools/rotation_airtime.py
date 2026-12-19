"""Estimate sorengame airtime vs corner occupancy from a rotation ledger copy.

soviet_now#1073: the rotation compresses sorengame into the gaps between
corners, so the founding-rate decline cannot be separated from the airtime
decline without measuring both. This tool reads a *copy* of the production
``corner_rotation.json`` and pairs each corner's ``reservation`` /
``manual-reservation`` history row with its ``completion`` row to estimate
how many minutes per day each corner occupied the shared slot -- and how much
remained for sorengame.

Input is a local file the operator already copied out of production. The tool
never touches live state, never mutates anything, and prints only aggregates
(no corner payloads, no request ids).

Limitations of the estimate, printed with the report:

- history is bounded; rows that rolled out of the window truncate pairs
- a corner that fails before completion counts nothing (its occupancy was
  real but short); failures are tallied separately
- wall-clock timestamps come from the ledger itself and are trusted as-is
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone


def _day(epoch: float, offset_hours: float) -> str:
    shifted = datetime.fromtimestamp(epoch + offset_hours * 3600, tz=timezone.utc)
    return shifted.strftime("%Y-%m-%d")


def _pair_occupancy(history: list[dict]) -> dict:
    """Pair reservation/completion rows per corner in order.

    Rows arrive in ledger order. A reservation starts an open pair; the next
    completion for the same corner closes it. Unclosed opens and unmatched
    completions are counted as unknowns rather than guessed.
    """
    starts = {"reservation", "manual-reservation"}
    open_pairs: dict[str, list[float]] = defaultdict(list)
    segments: list[dict] = []
    unknowns = {"unclosed_starts": 0, "unmatched_completions": 0, "failures": 0}
    for row in history:
        if not isinstance(row, dict):
            continue
        corner = row.get("corner")
        at = row.get("at")
        source = row.get("source")
        if not isinstance(corner, str) or type(at) not in (int, float):
            continue
        if source in starts:
            open_pairs[corner].append(float(at))
        elif source == "completion":
            if open_pairs[corner]:
                start = open_pairs[corner].pop(0)
                if float(at) >= start:
                    segments.append({"corner": corner, "start": start, "end": float(at)})
                else:
                    unknowns["unmatched_completions"] += 1
            else:
                unknowns["unmatched_completions"] += 1
        elif source == "failure":
            unknowns["failures"] += 1
            if open_pairs[corner]:
                open_pairs[corner].pop(0)
    unknowns["unclosed_starts"] = sum(len(v) for v in open_pairs.values())
    return {"segments": segments, "unknowns": unknowns}


def _daily_minutes(segments: list[dict], offset_hours: float) -> dict:
    """Attribute segment minutes to days; a segment crossing midnight splits."""
    corner_daily: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    days: set[str] = set()
    for seg in segments:
        start, end = seg["start"], seg["end"]
        while start < end:
            day = _day(start, offset_hours)
            # midnight boundary in the chosen offset
            next_midnight = (
                datetime.fromtimestamp(start + offset_hours * 3600, tz=timezone.utc)
                .replace(hour=0, minute=0, second=0, microsecond=0)
                .timestamp()
                + 86400
                - offset_hours * 3600
            )
            cut = min(end, next_midnight)
            minutes = (cut - start) / 60.0
            corner_daily[day][seg["corner"]] += minutes
            days.add(day)
            start = cut
    return {"days": sorted(days), "corner_daily": corner_daily}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", help="path to a copy of corner_rotation.json")
    parser.add_argument(
        "--offset-hours", type=float, default=9.0,
        help="day-boundary offset from UTC (default +9 for JST)",
    )
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args()

    try:
        raw = json.loads(open(args.ledger, encoding="utf-8").read())
    except (OSError, ValueError) as exc:
        print(f"ledger unreadable: {type(exc).__name__}", file=sys.stderr)
        return 1
    if not isinstance(raw, dict) or not isinstance(raw.get("history"), list):
        print("ledger has no history list", file=sys.stderr)
        return 1

    paired = _pair_occupancy(raw["history"])
    segments = paired["segments"]
    unknowns = paired["unknowns"]
    if not segments:
        print("no reservable completion pairs found in history", file=sys.stderr)
        return 1

    span_start = min(s["start"] for s in segments)
    span_end = max(s["end"] for s in segments)
    daily = _daily_minutes(segments, args.offset_hours)

    report = {
        "window": {
            "first_segment_start": span_start,
            "last_segment_end": span_end,
            "days_covered": round((span_end - span_start) / 86400.0, 2),
        },
        "unknowns": unknowns,
        "days": [],
    }
    for day in daily["days"]:
        corners = daily["corner_daily"][day]
        corner_minutes = sum(corners.values())
        report["days"].append({
            "day": day,
            "corner_minutes": round(corner_minutes, 1),
            "sorengame_minutes_upper_bound": round(max(0.0, 1440.0 - corner_minutes), 1),
            "by_corner": {k: round(v, 1) for k, v in sorted(
                corners.items(), key=lambda item: -item[1])},
        })

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    print(f"window: {report['window']['days_covered']} days "
          f"({len(segments)} completed corner segments)")
    print(f"unknowns: {unknowns}")
    for row in report["days"]:
        print(f"{row['day']}: corners {row['corner_minutes']}min, "
              f"sorengame upper bound {row['sorengame_minutes_upper_bound']}min")
        for corner, minutes in list(row["by_corner"].items())[:5]:
            print(f"  {corner}: {minutes}min")
    print("\nnotes: failures counted but not timed; unclosed/unmatched pairs are "
          "unknown, not zero. sorengame minutes are an upper bound because "
          "switchover gaps and failed-start occupancy are not subtracted.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
