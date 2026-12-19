"""Estimate sorengame airtime vs corner occupancy from copied evidence.

soviet_now#1073: the rotation compresses sorengame into the gaps between
corners, so the founding-rate decline cannot be separated from the airtime
decline without measuring both. This tool reads *copies* of production
evidence and never touches live state.

Supported inputs:

- a copied ``corner_rotation.json`` ledger (legacy pairing of reservation /
  completion history rows; rows compacted out of that ledger remain unknown)
- a copied ``corner_occupancy.jsonl`` or ``corner_occupancy.jsonl.1``
  append-only measurement log
- copied adapter state JSON files carrying ``started_at`` and
  ``completed_at`` / ``ended_at`` (usually with ``rotation_request_id``)
- a directory containing such copies. Directory input reads the occupancy
  JSONL generations first and then top-level adapter-state-looking ``*.json``
  files. ``corner_rotation.json`` is skipped in directory mode because its
  compacted history is redundant and would inflate unknowns; pass it
  explicitly as a file when ledger analysis is intended.

Corner names in adapter states are resolved through the production catalog
(``config/docich.soren-live.toml`` by default), including nested text-game
and kenbun subgames. Fixed state-file names are a fallback for legacy rows
that predate a persisted game/corner identity. The report prints only
aggregates: no request ids, payloads, or file contents.

Limitations of the estimate, printed with the report:

- history and adapter state files are bounded; rows that rolled out of the
  window truncate or remove pairs
- legacy ledger failures close a pair but are not timed; terminal adapter /
  JSONL rows with a valid start and end are timed even when their outcome is
  interrupted/expired because the shared slot was occupied
- wall-clock timestamps come from the evidence itself and are trusted as-is
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import sys
import tomllib

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CATALOG = ROOT / "config" / "docich.soren-live.toml"
TERMINAL_OUTCOMES = frozenset({"completed", "interrupted", "expired"})
OCCUPANCY_NAMES = ("corner_occupancy.jsonl", "corner_occupancy.jsonl.1")
STATE_FILE_CORNERS = {
    "nethack_corner.json": "nethack",
    "nethack_corner_manual.json": "nethack",
    "soren91_corner.json": "meriken",
    "soren91_corner_manual.json": "meriken",
    "paper_corner.json": "paper",
    "paper_corner_manual.json": "paper",
    "weather_corner.json": "weather",
    "weather_corner_manual.json": "weather",
    "tsuitate_corner.json": "tsuitate",
    "tsuitate_corner_manual.json": "tsuitate",
    "yoso_corner.json": "yosou-oh",
    "yoso_corner_manual.json": "yosou-oh",
    "doushi_corner.json": "doushi-card",
    "doushi_corner_manual.json": "doushi-card",
    "puyo_program.json": "puyo-corner",
    "puyo_program_manual.json": "puyo-corner",
    "trpg_corner_state.json": "trpg-corner",
    "trpg_corner_state_manual.json": "trpg-corner",
    "mystery_corner.json": "mystery",
    "mystery_corner_manual.json": "mystery",
    "lawsim_corner.json": "communist-law-simulator",
    "lawsim_corner_manual.json": "communist-law-simulator",
    "jiji_news_corner.json": "jiji-news",
    "jiji_news_corner_manual.json": "jiji-news",
}


def _day(epoch: float, offset_hours: float) -> str:
    shifted = datetime.fromtimestamp(epoch + offset_hours * 3600, tz=timezone.utc)
    return shifted.strftime("%Y-%m-%d")


def _timestamp(value):
    """Parse epoch seconds or a timezone-aware ISO timestamp; invalid is None."""
    if type(value) in (int, float) and not isinstance(value, bool):
        result = float(value)
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return None
        result = parsed.timestamp()
    else:
        return None
    if not math.isfinite(result) or result < 0:
        return None
    return result


def _unknowns() -> dict:
    return {
        "unclosed_starts": 0,
        "unmatched_completions": 0,
        "failures": 0,
        "invalid_rows": 0,
        "duplicate_rows": 0,
        "unpaired_terminal_states": 0,
        "unmapped_states": 0,
    }


def _merge_unknowns(target: dict, source: dict) -> None:
    for key, value in source.items():
        target[key] = target.get(key, 0) + value


def _pair_occupancy(history: list[dict]) -> dict:
    """Pair reservation/completion rows per corner in order.

    Rows arrive in ledger order. A reservation starts an open pair; the next
    completion for the same corner closes it. Unclosed opens and unmatched
    completions are counted as unknowns rather than guessed.
    """
    starts = {"reservation", "manual-reservation"}
    open_pairs: dict[str, list[float]] = defaultdict(list)
    segments: list[dict] = []
    unknowns = _unknowns()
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
                    segments.append({
                        "corner": corner,
                        "start": start,
                        "end": float(at),
                        "outcome": "completed",
                        "request_id": None,
                        "evidence": "corner_rotation",
                    })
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


def _catalog_maps(path: Path | None) -> tuple[dict[str, str], set[str]]:
    if path is None or not path.exists():
        return {}, set()
    raw = tomllib.loads(path.read_text(encoding="utf-8")).get("corner_rotation", {})
    rows = raw.get("corners", [])
    if not isinstance(rows, list):
        return {}, set()
    game_to_corner: dict[str, str] = {}
    corner_ids: set[str] = set()
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("id"), str):
            continue
        corner = row["id"]
        corner_ids.add(corner)
        game = row.get("game")
        if isinstance(game, str):
            game_to_corner.setdefault(game, corner)
        games = row.get("games")
        if isinstance(games, list):
            for subgame in games:
                if isinstance(subgame, str):
                    game_to_corner.setdefault(subgame, corner)
    return game_to_corner, corner_ids


def _segment_key(segment: dict):
    return (segment["corner"], segment["start"], segment["end"])


def _add_segment(segments: list[dict], seen: set, unknowns: dict, segment: dict) -> bool:
    if segment["end"] < segment["start"]:
        unknowns["invalid_rows"] += 1
        return False
    key = _segment_key(segment)
    if key in seen:
        unknowns["duplicate_rows"] += 1
        return False
    seen.add(key)
    segments.append(segment)
    return True


def _corner_for_state(raw: dict, path: Path, game_to_corner: dict[str, str], corner_ids: set[str]):
    game = raw.get("game")
    if isinstance(game, str) and game in game_to_corner:
        return game_to_corner[game]
    corner = raw.get("corner")
    if isinstance(corner, str) and corner in corner_ids:
        return corner
    return STATE_FILE_CORNERS.get(path.name)


def _looks_like_adapter_state(raw) -> bool:
    return (
        isinstance(raw, dict)
        and isinstance(raw.get("status"), str)
        and any(key in raw for key in ("started_at", "completed_at", "ended_at"))
    )


def _parse_adapter_state(raw: dict, path: Path, game_to_corner, corner_ids, unknowns):
    if raw.get("status") not in TERMINAL_OUTCOMES:
        return None
    corner = _corner_for_state(raw, path, game_to_corner, corner_ids)
    if corner is None:
        unknowns["unmapped_states"] += 1
        return None
    start = _timestamp(raw.get("started_at"))
    end = _timestamp(raw.get("ended_at"))
    if end is None:
        end = _timestamp(raw.get("completed_at"))
    if start is None or end is None or end < start:
        unknowns["unpaired_terminal_states"] += 1
        return None
    request_id = raw.get("rotation_request_id") or raw.get("request_id")
    return {
        "corner": corner,
        "start": start,
        "end": end,
        "outcome": raw.get("status"),
        "request_id": request_id if isinstance(request_id, str) else None,
        "evidence": "adapter-state",
    }


def _parse_occupancy_jsonl(text: str, unknowns) -> list[dict]:
    found = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            unknowns["invalid_rows"] += 1
            continue
        if not isinstance(row, dict) or not isinstance(row.get("corner"), str):
            unknowns["invalid_rows"] += 1
            continue
        start = _timestamp(row.get("started_at"))
        if start is None:
            start = _timestamp(row.get("start"))
        end = _timestamp(row.get("ended_at"))
        if end is None:
            end = _timestamp(row.get("end"))
        if end is None:
            end = _timestamp(row.get("completed_at"))
        if start is None or end is None or end < start:
            unknowns["invalid_rows"] += 1
            continue
        outcome = row.get("outcome") or row.get("status")
        request_id = row.get("request_id") or row.get("rotation_request_id")
        found.append({
            "corner": row["corner"],
            "start": start,
            "end": end,
            "outcome": outcome if isinstance(outcome, str) else "unknown",
            "request_id": request_id if isinstance(request_id, str) else None,
            "evidence": "corner_occupancy",
        })
    return found


def _parse_json_text(path: Path, text: str, game_to_corner, corner_ids, unknowns, *, strict: bool) -> tuple[list[dict], str | None]:
    if path.name in OCCUPANCY_NAMES or path.suffix == ".jsonl":
        return _parse_occupancy_jsonl(text, unknowns), "corner_occupancy"
    try:
        raw = json.loads(text)
    except ValueError:
        rows = _parse_occupancy_jsonl(text, unknowns)
        if rows:
            return rows, "corner_occupancy"
        if strict:
            raise ValueError("input is not JSON")
        return [], None

    if isinstance(raw, dict) and isinstance(raw.get("history"), list):
        paired = _pair_occupancy(raw["history"])
        _merge_unknowns(unknowns, paired["unknowns"])
        return paired["segments"], "corner_rotation"
    if _looks_like_adapter_state(raw):
        segment = _parse_adapter_state(raw, path, game_to_corner, corner_ids, unknowns)
        return ([segment] if segment is not None else []), "adapter-state"
    if strict:
        raise ValueError("input is neither a rotation ledger, occupancy JSONL, nor adapter state")
    return [], None


def _candidate_files(path: Path) -> list[Path]:
    if not path.is_dir():
        return [path]
    files = []
    for name in OCCUPANCY_NAMES:
        candidate = path / name
        if candidate.is_file():
            files.append(candidate)
    occupancy = set(files)
    files.extend(sorted(
        p for p in path.iterdir()
        if p.is_file() and p.suffix == ".jsonl" and p not in occupancy
    ))
    files.extend(sorted(
        p for p in path.iterdir()
        if p.is_file() and p.suffix == ".json" and p.name != "corner_rotation.json"
    ))
    return files


def load_inputs(paths: list[Path], catalog_path: Path | None) -> dict:
    game_to_corner, corner_ids = _catalog_maps(catalog_path)
    segments: list[dict] = []
    seen = set()
    unknowns = _unknowns()
    evidence_counts: Counter[str] = Counter()
    files_read = 0
    for input_path in paths:
        files = _candidate_files(input_path)
        if input_path.is_dir() and not files:
            raise ValueError("input directory has no occupancy or adapter state copies")
        for path in files:
            text = path.read_text(encoding="utf-8")
            strict = not input_path.is_dir()
            rows, kind = _parse_json_text(
                path, text, game_to_corner, corner_ids, unknowns, strict=strict,
            )
            if kind is None:
                continue
            files_read += 1
            added = 0
            for row in rows:
                if _add_segment(segments, seen, unknowns, row):
                    added += 1
            if added:
                evidence_counts[kind] += added
    return {
        "segments": segments,
        "unknowns": unknowns,
        "files_read": files_read,
        "evidence_counts": dict(sorted(evidence_counts.items())),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", type=Path,
                        help="copied evidence file(s) or a directory of copies")
    parser.add_argument(
        "--catalog", type=Path, default=DEFAULT_CATALOG,
        help="corner catalog for game/view to corner mapping "
             "(default: config/docich.soren-live.toml next to this repository)",
    )
    parser.add_argument(
        "--offset-hours", type=float, default=9.0,
        help="day-boundary offset from UTC (default +9 for JST)",
    )
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args()

    try:
        loaded = load_inputs(args.inputs, args.catalog)
    except (OSError, UnicodeError, ValueError, tomllib.TOMLDecodeError):
        print("evidence unreadable or unsupported", file=sys.stderr)
        return 1

    segments = loaded["segments"]
    unknowns = loaded["unknowns"]
    if not segments:
        print("no measurable occupancy segments found in evidence", file=sys.stderr)
        return 1

    span_start = min(s["start"] for s in segments)
    span_end = max(s["end"] for s in segments)
    daily = _daily_minutes(segments, args.offset_hours)

    report = {
        "window": {
            "first_segment_start": span_start,
            "last_segment_end": span_end,
            "days_covered": round((span_end - span_start) / 86400.0, 2),
            "segment_count": len(segments),
        },
        "input": {
            "files_read": loaded["files_read"],
            "segments_by_evidence": loaded["evidence_counts"],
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
          f"({len(segments)} corner occupancy segments)")
    print(f"unknowns: {unknowns}")
    print(f"input: {report['input']['files_read']} files, "
          f"segments by evidence {report['input']['segments_by_evidence']}")
    for row in report["days"]:
        print(f"{row['day']}: corners {row['corner_minutes']}min, "
              f"sorengame upper bound {row['sorengame_minutes_upper_bound']}min")
        for corner, minutes in list(row["by_corner"].items())[:5]:
            print(f"  {corner}: {minutes}min")
    print("\nnotes: legacy ledger failures are counted but not timed; terminal "
          "adapter/JSONL rows with start/end are timed regardless of outcome. "
          "Unclosed/unmatched/invalid rows are unknown, not zero. sorengame "
          "minutes are an upper bound because switchover gaps and failed-start "
          "occupancy without end evidence are not subtracted.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
