#!/usr/bin/env python3
"""Print bounded retro-corner evidence from sanitized runtime diagnostics.

The storage monitor already reads the owner-only diagnostics JSON on the
runner.  This projection keeps the useful strategy-improvement facts visible
in public workflow logs without transporting raw state: fixed game keys,
bounded integers, fixed status/reason enums, and finite A/B means only.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

# The first five command-brain games are the daily improvement targets.  The
# names are fixed configuration keys, not runtime strings.
RETRO_GAMES = ("ninvaders", "nsnake", "bastet", "moon-buggy", "pacman4console")
SCORE_CAP = 10**9
AGE_CAP = 31_536_000
RECORD_CAP = 1_000_000
RUN_CAP = 10_000
IMPROVE_STATUSES = frozenset({"promoted", "kept", "rejected", "skipped", "dry-run", "ab-staged"})
IMPROVE_REASONS = frozenset({
    "state-read", "corner-window", "gate-disabled", "llm-call", "llm-rc",
    "llm-empty", "llm-format", "llm-keys", "llm-values", "llm-unexpected",
    "eval", "lane-busy", "policy-promoted", "policy-incomplete", "policy-faults",
    "policy-below-margin", "policy-not-significant", "policy-identical",
    "policy-invalid", "policy-kept", "policy-eval", "ab-pending",
    "ab-incomplete", "ab-adopted", "ab-rejected", "ab-stale", "ab-invalid",
    "ab-eval", "ab-state", "ab-baseline-changed", "unexpected",
})
IMPROVE_PHASES = frozenset({"state", "llm", "eval", "unknown"})
AB_STATUSES = frozenset({"staged", "running", "completed", "promoted", "kept"})
AB_WINNERS = frozenset({"A", "B"})


def _bounded_int(value, maximum: int, default: int = -1) -> int:
    if type(value) is not int or isinstance(value, bool):
        return default
    if 0 <= value <= maximum:
        return value
    return default


def _enum(value, allowed: frozenset[str]) -> str:
    return value if isinstance(value, str) and value in allowed else "unknown"


def _finite_number(value) -> float | None:
    if type(value) not in (int, float) or isinstance(value, bool):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _format_number(value) -> str:
    number = _finite_number(value)
    if number is None:
        return "unknown"
    return f"{number:.3f}".rstrip("0").rstrip(".")


def summarize_retro_evidence(data: dict) -> str:
    diagnostics = data.get("diagnostics") if isinstance(data, dict) else None
    if not isinstance(diagnostics, dict):
        return "retro_evidence_available=0"

    corners = diagnostics.get("corners") if isinstance(diagnostics.get("corners"), dict) else {}

    def section(name):
        top_level = diagnostics.get(name)
        if isinstance(top_level, dict):
            return top_level
        nested = corners.get(name)
        return nested if isinstance(nested, dict) else {}

    scores = section("retro_scores")
    score_games = scores.get("games") if isinstance(scores.get("games"), dict) else {}
    rotation = section("rotation_evidence")
    improvements = rotation.get("improvements") if isinstance(rotation.get("improvements"), dict) else {}
    moon_ab = rotation.get("moon_buggy_ab") if isinstance(rotation.get("moon_buggy_ab"), dict) else {}

    lines = [f"retro_evidence_available={int(bool(scores or rotation))}"]
    for game in RETRO_GAMES:
        key = game.replace("-", "_")
        entry = score_games.get(game) if isinstance(score_games.get(game), dict) else {}
        present = entry.get("present") is True
        readable = entry.get("readable") is True
        records = _bounded_int(entry.get("records"), RECORD_CAP)
        age = _bounded_int(entry.get("age_sec"), AGE_CAP)
        same_run = _bounded_int(entry.get("max_same_score_run"), RUN_CAP)
        last_values = []
        last = entry.get("last")
        if isinstance(last, list):
            for row in last[-5:]:
                score = row.get("score") if isinstance(row, dict) else None
                score = _bounded_int(score, SCORE_CAP)
                if score >= 0:
                    last_values.append(str(score))
        last_text = ",".join(last_values) if last_values else "none"
        lines.append(
            f"retro_score game={key} present={int(present)} readable={int(readable)} "
            f"records={records} age_sec={age} same_run={same_run} last={last_text}"
        )

        improve = improvements.get(game) if isinstance(improvements.get(game), dict) else {}
        status = _enum(improve.get("status"), IMPROVE_STATUSES)
        reason = _enum(improve.get("reason_code"), IMPROVE_REASONS)
        phase = _enum(improve.get("phase"), IMPROVE_PHASES)
        lines.append(
            f"retro_improve game={key} present={int(improve.get('present') is True)} "
            f"readable={int(improve.get('readable') is True)} status={status} "
            f"reason={reason} phase={phase}"
        )

    ab_status = _enum(moon_ab.get("status"), AB_STATUSES)
    winner = _enum(moon_ab.get("winner"), AB_WINNERS)
    matches = _bounded_int(moon_ab.get("matches"), 4)
    lines.append(
        "retro_moon_ab "
        f"present={int(moon_ab.get('present') is True)} readable={int(moon_ab.get('readable') is True)} "
        f"status={ab_status} matches={matches} winner={winner} "
        f"baseline_mean={_format_number(moon_ab.get('baseline_mean'))} "
        f"candidate_mean={_format_number(moon_ab.get('candidate_mean'))}"
    )
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: summarize_retro_evidence.py RUNTIME_DIAGNOSTICS_JSON", file=sys.stderr)
        return 2
    path = Path(argv[1])
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        print("retro_evidence_available=0")
        return 0
    print(summarize_retro_evidence(data))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
