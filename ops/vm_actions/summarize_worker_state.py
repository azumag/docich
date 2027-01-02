#!/usr/bin/env python3
"""Render fixed-category worker state from sanitized VM diagnostics.

This runs on the GitHub Actions runner after the owner-only VM diagnostics
collector. Dynamic worker names never enter stdout: registered workers are
collapsed to the fixed categories in runtime_registry, and unregistered
entries are reduced to liveness/stale/pause counts plus a tiny allowlisted set
of fixed auxiliary categories used for production diagnosis.
"""
import importlib.util
import json
import sys
from pathlib import Path


def _load_registry():
    path = Path(__file__).with_name("runtime_registry.py")
    spec = importlib.util.spec_from_file_location("vm_runtime_registry", str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


WORKERS = _load_registry().WORKERS

WORKER_CATEGORIES = (
    "loop",
    "improvement",
    "chat",
    "audio",
    "monitor",
    "radio",
    "prediction",
    "overlay",
    "stream",
    "other",
)

# Exact unregistered pid-file stems that are already part of reviewed Soren
# runtime contracts. They are projected only to fixed public enums that do not
# reproduce the private/raw pid-file stems; arbitrary names always collapse to
# "other" and are never printed.
UNREGISTERED_CATEGORY_BY_NAME = {
    "soren_loop.manual": "manual_loop",
    "explore": "exploration",
    "explore_bridge": "exploration_bridge",
    "main_audio_route_watchdog": "audio_route",
}
UNREGISTERED_CATEGORIES = ("manual_loop", "exploration", "exploration_bridge", "audio_route", "other")

CATEGORY_BY_NAME = {name: category for name, _required, category, _pid, _kind in WORKERS}
REQUIRED_CATEGORY_BY_NAME = {
    name: category for name, required, category, _pid, _kind in WORKERS if required
}


def _flag(record, name):
    return isinstance(record, dict) and record.get(name) is True


def _count(mapping, name):
    if not isinstance(mapping, dict):
        return 0
    value = mapping.get(name)
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _integer_or_minus1(mapping, name):
    if not isinstance(mapping, dict):
        return -1
    value = mapping.get(name)
    if isinstance(value, bool) or not isinstance(value, int):
        return -1
    return value if -1 <= value <= 10 ** 9 else -1


def _tristate(mapping, name):
    """1/0/-1 for a tri-state boolean in sanitized diagnostics."""
    if not isinstance(mapping, dict):
        return -1
    value = mapping.get(name)
    if value is True:
        return 1
    if value is False:
        return 0
    return -1


PAPER_TRADING_WORKER_STATES = frozenset({
    "paper_worker_idle", "paper_worker_degraded", "paper_worker_running",
})


def summarize_worker_state(data):
    workers = data.get("workers") if isinstance(data, dict) else None
    workers = workers if isinstance(workers, dict) else {}
    severity_summary = data.get("worker_severity_summary") if isinstance(data, dict) else None
    severity_summary = severity_summary if isinstance(severity_summary, dict) else {}
    paper_trading = data.get("paper_trading_worker") if isinstance(data, dict) else None
    paper_trading = paper_trading if isinstance(paper_trading, dict) else {}
    market_paper = data.get("market_paper") if isinstance(data, dict) else None
    market_paper = market_paper if isinstance(market_paper, dict) else {}
    paper_state = paper_trading.get("worker_state")
    if paper_state not in PAPER_TRADING_WORKER_STATES:
        paper_state = None
    paper_window_count = _integer_or_minus1(paper_trading, "window_count")
    paper_duplicate_windows = -1 if paper_window_count < 0 else int(paper_window_count > 1)
    details = workers.get("details")
    details = details if isinstance(details, dict) else {}

    required_down = {category: 0 for category in WORKER_CATEGORIES}
    required_down_names = workers.get("required_down")
    if not isinstance(required_down_names, list):
        required_down_names = []
    for worker_name in required_down_names:
        if not isinstance(worker_name, str):
            continue
        category = REQUIRED_CATEGORY_BY_NAME.get(worker_name)
        if category is None:
            continue
        bucket = category if category in required_down else "other"
        required_down[bucket] += 1

    # ``workers`` can be hard-ceiling dropped while severity triggers are
    # deliberately preserved. The collector duplicates this tiny fixed-category
    # aggregate outside that section, so the public alert can still name which
    # worker family was down instead of showing a trigger next to zeroes.
    required_down_categories = severity_summary.get("required_down_categories")
    if isinstance(required_down_categories, dict):
        values = {category: _count(required_down_categories, category)
                  for category in WORKER_CATEGORIES}
        required_down.update(values)

    paused = {category: 0 for category in WORKER_CATEGORIES}
    stale = {category: 0 for category in WORKER_CATEGORIES}
    for worker_name, category in CATEGORY_BY_NAME.items():
        record = details.get(worker_name)
        bucket = category if category in paused else "other"
        if _flag(record, "paused"):
            paused[bucket] += 1
        if _flag(record, "stale_pid_file"):
            stale[bucket] += 1

    # ``workers.details`` is large optional evidence and can be omitted by the
    # diagnostics byte budget.  The collector's tiny fixed aggregate keeps the
    # same category attribution visible in exactly that incident shape.
    for aggregate_key, target, names_key in (
        ("paused_categories", paused, "paused"),
        ("stale_categories", stale, "stale_pid_files"),
    ):
        aggregate = workers.get(aggregate_key)
        names = workers.get(names_key)
        if not isinstance(aggregate, dict) or not isinstance(names, list):
            continue
        values = {category: _count(aggregate, category) for category in WORKER_CATEGORIES}
        if sum(values.values()) == len(names):
            target.update(values)

    unregistered_names = workers.get("unregistered")
    if not isinstance(unregistered_names, list):
        unregistered_names = []
    unregistered_alive = 0
    unregistered_stale = 0
    unregistered_paused = 0
    unregistered_by_category = {
        state: {category: 0 for category in UNREGISTERED_CATEGORIES}
        for state in ("alive", "stale", "paused")
    }
    for name in unregistered_names:
        if not isinstance(name, str):
            continue
        record = details.get(name)
        category = UNREGISTERED_CATEGORY_BY_NAME.get(name, "other")
        if _flag(record, "alive"):
            unregistered_alive += 1
            unregistered_by_category["alive"][category] += 1
        if _flag(record, "stale_pid_file"):
            unregistered_stale += 1
            unregistered_by_category["stale"][category] += 1
        if _flag(record, "paused"):
            unregistered_paused += 1
            unregistered_by_category["paused"][category] += 1

    # The gateway redacts sensitive-looking dynamic detail keys. Preserve the
    # collector's aggregate flags so a redacted unregistered pid-file cannot
    # disappear from public stale/alive/paused totals. Older collectors lack
    # this map, so keep the detail-derived values as the fallback.
    unregistered_counts = {
        "alive": unregistered_alive,
        "stale": unregistered_stale,
        "paused": unregistered_paused,
    }
    unregistered_flags = workers.get("unregistered_flags")
    if isinstance(unregistered_flags, dict):
        for state in ("alive", "stale", "paused"):
            aggregate = unregistered_flags.get(state)
            if (
                isinstance(aggregate, int)
                and not isinstance(aggregate, bool)
                and aggregate >= unregistered_counts[state]
            ):
                missing = aggregate - unregistered_counts[state]
                unregistered_counts[state] = aggregate
                unregistered_by_category[state]["other"] += missing

    # When the byte budget drops the whole workers section, the dynamic names
    # are gone but the collector's hard-kept fixed projection still explains
    # why severity_trigger_unregistered_workers_actionable fired (#8624).
    summary_flags = severity_summary.get("unregistered_flags")
    if not isinstance(workers.get("unregistered"), list) and isinstance(summary_flags, dict):
        for state in ("alive", "stale", "paused"):
            aggregate = summary_flags.get(state)
            if isinstance(aggregate, int) and not isinstance(aggregate, bool) and aggregate >= 0:
                unregistered_counts[state] = aggregate
                unregistered_by_category[state]["other"] = aggregate

    pause_ownership = workers.get("pause_ownership")
    unregistered_health = workers.get("unregistered_health")
    if not isinstance(workers.get("unregistered"), list) and not isinstance(unregistered_health, dict):
        unregistered_health = severity_summary.get("unregistered_health")

    parts = []
    parts.extend(
        f"required_down_{category}={required_down[category]}" for category in WORKER_CATEGORIES
    )
    parts.extend(f"paused_{category}={paused[category]}" for category in WORKER_CATEGORIES)
    parts.extend(f"stale_pid_{category}={stale[category]}" for category in WORKER_CATEGORIES)
    parts.extend(
        [
            f"pause_owner_lifecycle={_count(pause_ownership, 'lifecycle_owned')}",
            f"pause_owner_operator={_count(pause_ownership, 'operator_owned')}",
            f"pause_owner_unknown={_count(pause_ownership, 'unknown')}",
            f"unregistered_alive={unregistered_counts['alive']}",
            f"unregistered_stale={unregistered_counts['stale']}",
            f"unregistered_paused={unregistered_counts['paused']}",
            f"unregistered_stale_only={_count(unregistered_health, 'stale_only')}",
            f"unregistered_unknown={_count(unregistered_health, 'unknown')}",
            f"paper_trading_status_present={int(_flag(paper_trading, 'status_present'))}",
            f"paper_trading_status_readable={int(_flag(paper_trading, 'status_readable'))}",
            f"paper_trading_worker_fresh={int(_flag(paper_trading, 'worker_fresh'))}",
            f"paper_trading_worker_idle={int(paper_state == 'paper_worker_idle')}",
            f"paper_trading_worker_degraded={int(paper_state == 'paper_worker_degraded')}",
            f"paper_trading_worker_running={int(paper_state == 'paper_worker_running')}",
            f"paper_trading_heartbeat_age_sec={_integer_or_minus1(paper_trading, 'heartbeat_age_sec')}",
            f"paper_trading_window_count={paper_window_count}",
            f"paper_trading_duplicate_windows={paper_duplicate_windows}",
        ]
    )
    for market in ("stocks", "fx"):
        market_record = market_paper.get(market)
        market_record = market_record if isinstance(market_record, dict) else {}
        parts.extend([
            f"market_paper_{market}_config_enabled={_tristate(market_record, 'enabled')}",
            f"market_paper_{market}_unit_active={_tristate(market_record, 'unit_active')}",
            f"market_paper_{market}_unit_enabled={_tristate(market_record, 'unit_enabled')}",
            f"market_paper_{market}_health_present={_tristate(market_record, 'health_present')}",
            f"market_paper_{market}_health_readable={_tristate(market_record, 'health_readable')}",
            f"market_paper_{market}_worker_stale={_tristate(market_record, 'worker_stale')}",
            f"market_paper_{market}_health_age_sec={_integer_or_minus1(market_record, 'health_age_sec')}",
            f"market_paper_{market}_feed_unavailable={_tristate(market_record, 'feed_unavailable')}",
        ])
    for state in ("alive", "stale", "paused"):
        parts.extend(
            f"unregistered_{state}_category_{category}={unregistered_by_category[state][category]}"
            for category in UNREGISTERED_CATEGORIES
        )
    return ",".join(parts)


def main(argv):
    if len(argv) != 2:
        print("usage: summarize_worker_state.py <runtime-diagnostics.json>", file=sys.stderr)
        return 2
    with open(argv[1], encoding="utf-8") as handle:
        wrapper = json.load(handle)
    if wrapper.get("status") != "diagnosed" or not isinstance(wrapper.get("diagnostics"), dict):
        raise SystemExit("invalid diagnostics envelope")
    print(f"worker_context={summarize_worker_state(wrapper['diagnostics'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
