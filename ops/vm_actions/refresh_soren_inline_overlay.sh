#!/usr/bin/env bash
set -euo pipefail

root="/home/ubuntu/soren"
if [[ "${1:-}" == "--root" ]]; then
  [[ $# -eq 2 ]]
  root="$2"
  shift 2
fi
[[ $# -eq 0 ]]

env_file="$root/.env"
tool="$root/tools/refresh_inline_broadcast_overlay.mjs"

[[ -f "$env_file" ]]
[[ -f "$tool" ]]

set -a
# shellcheck disable=SC1090
. "$env_file"
set +a

bool_enabled() {
  local value="${1:-1}"
  value="${value//[[:space:]]/}"
  value="${value,,}"
  [[ "$value" != "0" && "$value" != "false" && "$value" != "no" && "$value" != "off" ]]
}

# Record which implementation a fresh post-deploy process selects.  Keep the
# output to fixed ownership categories: no paths, module text, or error details.
owner_probe="$(OVERLAY_ROOT="$root" timeout 5 node --input-type=module -e "const {pathToFileURL}=await import('node:url');try{const m=await import(pathToFileURL(process.env.OVERLAY_ROOT+'/lib/direct_overlay.mjs').href);const source=m.DIRECT_OVERLAY_IMPLEMENTATION_SOURCE;if(source==='docich'||source==='soren-fallback')console.log(source)}catch{}" 2>/dev/null || true)"
case "$owner_probe" in
  docich|soren-fallback) ;;
  *) owner_probe="unknown" ;;
esac
echo "direct overlay implementation source: $owner_probe"

# Persist the same closed category for the read-only diagnostics collector.
# The record is schema-validated there; a transient write failure never blocks
# the bounded rail refresh itself.
record="$root/tmp/state/direct_overlay_implementation_source.json"
if mkdir -p "$root/tmp/state" 2>/dev/null; then
  tmp_record="$record.tmp.$$"
  if printf '{"schema_version":1,"source":"%s","recorded_at":%d}\n' "$owner_probe" "$(date +%s)" >"$tmp_record" 2>/dev/null \
    && mv "$tmp_record" "$record" 2>/dev/null; then
    :
  else
    rm -f "$tmp_record" 2>/dev/null || true
  fi
fi

backend="${SOREN_STREAM_BACKEND:-ffmpeg}"
layout="${SOREN_DIRECT_STAGE_LAYOUT:-dashboard}"

# Only the FFmpeg dashboard owns the inline GAME/OPS rails. Other profiles are
# intentionally untouched. The enabled flags use the same truthy/falsey
# vocabulary as the canonical overlay config, whose defaults are enabled.
if [[ "$backend" != "ffmpeg" || "$layout" != "dashboard" ]] \
  || ! bool_enabled "${SOREN_DIRECT_OVERLAY_ENABLED:-1}" \
  || ! bool_enabled "${SOREN_DIRECT_BROADCAST_OVERLAY_ENABLED:-1}"; then
  exit 0
fi

# The reviewed helper attaches to loopback CDP, replaces only an already-owned
# broadcast rail, never navigates or stops the game, and detaches immediately.
timeout 15 node "$tool" >/dev/null
