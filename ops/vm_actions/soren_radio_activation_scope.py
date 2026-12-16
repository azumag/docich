#!/usr/bin/env python3
"""Classify whether a partial Soren projection can activate radio_worker."""
import sys
from pathlib import Path

import soren_chat_activation_scope as shared

# Paths whose shell functions are sourced into the resident radio worker through
# eloop_lib.sh.  A/B-independent prompts and Python helpers are read or executed
# per generation and do not need a resident-process restart, so they
# intentionally stay outside this activation scope.
RADIO_RUNTIME_EXACT = frozenset({
    'broadcast/scheduler.sh', 'lib/outbound_queue.sh',
})
RADIO_RUNTIME_PREFIXES = (
    'broadcast/radio_',
)


def is_radio_runtime_path(path) -> bool:
    if not isinstance(path, str) or not path or path.startswith('/') or '\\' in path or '\0' in path:
        return False
    return path in RADIO_RUNTIME_EXACT or path.startswith(RADIO_RUNTIME_PREFIXES)


def deferred_radio_runtime_projected(data, details, before, after, policy=None) -> bool:
    return shared.deferred_runtime_projected(
        data, details, before, after, is_radio_runtime_path, policy)


def classify_deferred(data, details, before, after) -> str:
    try:
        return 'restart' if deferred_radio_runtime_projected(data, details, before, after) else 'skip'
    except ValueError:
        return 'unknown'


def main(args):
    try:
        if len(args) != 6 or args[1] != 'deferred':
            return 2
        data = shared._read_json(Path(args[2]))
        detail_dir = Path(args[5])
        details = {}
        for path in detail_dir.iterdir():
            if shared.SHA_RE.fullmatch(path.name):
                details[path.name] = shared._read_json(path)
        print(classify_deferred(data, details, args[3], args[4]))
        return 0
    except (OSError, ValueError, TypeError, AttributeError):
        return 2


if __name__ == '__main__':
    raise SystemExit(main(sys.argv))
