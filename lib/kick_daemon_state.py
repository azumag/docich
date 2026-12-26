#!/usr/bin/env python3
"""kick_chat_daemon.mjs の daemon_state.json を監視用に1行TSVへ変換する。"""

import argparse
import json
import math
import time
from datetime import datetime
from pathlib import Path


def parse_ts(value):
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)) and math.isfinite(value):
        return float(value)
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except Exception:
        return None


def clean(value):
    if value is None:
        return ""
    return str(value).replace("|", " ").replace("\r", " ").replace("\n", " ")


def summarize(path: Path, degraded_after_sec: int, now=None):
    now = time.time() if now is None else now
    data = {}
    state = "missing"
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            state = str(data.get("state") or "unknown")
        except Exception:
            data = {}
            state = "unreadable"

    state_ts = parse_ts(data.get("state_since")) or parse_ts(data.get("updated_at"))
    if state_ts is None and path.exists():
        try:
            state_ts = path.stat().st_mtime
        except OSError:
            state_ts = None
    age = max(0, int(now - state_ts)) if state_ts is not None else 0

    degraded_states = {"reconnecting", "resolve-failed", "connect-failed", "negotiation-failed"}
    if state in degraded_states and age >= degraded_after_sec:
        health = "DEGRADED"
    elif state in degraded_states:
        health = "CONNECTING"
    elif state in {"connected", "subscribed"}:
        health = "CONNECTED"
    elif state == "starting":
        health = "STARTING"
    else:
        health = "UNKNOWN"

    fields = [
        state,
        str(age),
        clean(data.get("provider")),
        clean(data.get("last_error_code")),
        health,
        clean(data.get("last_connected_at")),
        clean(data.get("last_subscribed_at")),
        clean(data.get("last_message_at")),
        clean(data.get("consecutive_connect_failures")),
        clean(data.get("pid")),
    ]
    return "|".join(fields)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--file", required=True)
    parser.add_argument("--degraded-after", type=int, default=180)
    args = parser.parse_args()
    print(summarize(Path(args.file), max(1, args.degraded_after)))


if __name__ == "__main__":
    main()
