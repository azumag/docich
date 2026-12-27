#!/usr/bin/env bash
# fetch_news.sh - Public RSS news fetch wrapper
#
# Runtime cwd and news/history state belong to the caller's game runtime.
# Delegation shims export SOREN_ROOT so those effects do not move into this
# canonical checkout.

set -euo pipefail

SCRIPT_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd -P)" || {
	echo "fetch_news: canonical script path unavailable" >&2
	exit 78
}
RUNTIME_ROOT_RAW="${SOREN_ROOT:-$SCRIPT_DIR}"
RUNTIME_ROOT="$(cd "$RUNTIME_ROOT_RAW" 2>/dev/null && pwd -P)" || {
	echo "fetch_news: SOREN_ROOT unavailable" >&2
	exit 78
}
cd "$RUNTIME_ROOT" || {
	echo "fetch_news: SOREN_ROOT unavailable" >&2
	exit 78
}
# Python helpers resolve runtime state from SOREN_ROOT. Export the resolved
# physical runtime root even when the caller did not set it, so direct canonical
# invocation cannot accidentally write state into this checkout.
export SOREN_ROOT="$RUNTIME_ROOT"

HELPER_FILE="$SCRIPT_DIR/lib/fetch_news.py"
[ -r "$HELPER_FILE" ] || {
	echo "fetch_news: news fetch helper unavailable" >&2
	exit 78
}

exec python3 "$HELPER_FILE" "$@"
