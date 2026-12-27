#!/usr/bin/env bash
# fetch_market.sh - Exchange rate fetch wrapper
#
# Runtime cwd and market state belong to the caller's game runtime.
# Delegation shims export SOREN_ROOT so those effects do not move into this
# canonical checkout.

set -euo pipefail

SCRIPT_DIR="$(cd -P "$(dirname "${BASH_SOURCE[0]}")" 2>/dev/null && pwd -P)" || {
	echo "fetch_market: canonical script path unavailable" >&2
	exit 78
}
RUNTIME_ROOT_RAW="${SOREN_ROOT:-$SCRIPT_DIR}"
RUNTIME_ROOT="$(cd "$RUNTIME_ROOT_RAW" 2>/dev/null && pwd -P)" || {
	echo "fetch_market: SOREN_ROOT unavailable" >&2
	exit 78
}
cd "$RUNTIME_ROOT" || {
	echo "fetch_market: SOREN_ROOT unavailable" >&2
	exit 78
}
# Python helpers resolve runtime state from SOREN_ROOT. Export the resolved
# physical runtime root even when the caller did not set it, so direct canonical
# invocation cannot accidentally write state into this checkout.
export SOREN_ROOT="$RUNTIME_ROOT"

HELPER_FILE="$SCRIPT_DIR/lib/fetch_market.py"
[ -r "$HELPER_FILE" ] || {
	echo "fetch_market: market fetch helper unavailable" >&2
	exit 78
}

exec python3 "$HELPER_FILE" "$@"
