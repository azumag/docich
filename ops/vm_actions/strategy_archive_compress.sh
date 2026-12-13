#!/usr/bin/env bash
set -euo pipefail

# Bounded lossless compressor for the reviewed strategy permanent archive.
# Dry-run by default. APPLY=1 is supplied only by the owner-only control plane.

apply="${APPLY:-0}"
root="/home/ubuntu/soren"
min_age_days=7
max_files=512
phase_a_epoch=1793491200
skip_process_gate=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --root) root="$2"; shift 2 ;;
    --min-age-days) min_age_days="$2"; shift 2 ;;
    --max-files) max_files="$2"; shift 2 ;;
    --phase-a-epoch) phase_a_epoch="$2"; shift 2 ;;
    --skip-process-gate) skip_process_gate=1; shift ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

[[ "$apply" == 0 || "$apply" == 1 ]] || { echo "invalid APPLY" >&2; exit 2; }
[[ "$min_age_days" =~ ^[0-9]+$ && "$max_files" =~ ^[0-9]+$ && "$phase_a_epoch" =~ ^[0-9]+$ ]] || { echo "invalid numeric option" >&2; exit 2; }
(( max_files > 0 )) || { echo "invalid max-files" >&2; exit 2; }

archive="$root/strategy_versions_archive/by_hash"
now="$(date +%s)"

say() { printf '%s\n' "$*"; }

bytes_of() {
  local kb
  kb="$(du -skx "$1" 2>/dev/null | awk 'NR==1{print $1}')"
  [[ "$kb" =~ ^[0-9]+$ ]] || { printf '0\n'; return 0; }
  printf '%s\n' "$(( kb * 1024 ))"
}

mtime_of() {
  stat -c %Y "$1" 2>/dev/null
}

sig_of() {
  stat -c '%d:%i:%s:%Y' "$1" 2>/dev/null
}

gz_matches() {
  local plain="$1" gz="$2"
  [[ -f "$plain" && -f "$gz" && ! -L "$gz" ]] || return 1
  gzip -t -- "$gz" 2>/dev/null || return 1
  cmp -s <(gzip -dc -- "$gz" 2>/dev/null) "$plain"
}

reader_gate() {
  [[ -f "$root/lib/strategy_archive.sh" ]] || return 1
  [[ -f "$root/eloop.sh" ]] || return 1
  [[ -f "$root/strategy/regression.sh" ]] || return 1
  [[ -f "$root/extract_decide_hash.py" ]] || return 1
  grep -q 'strategy_archive_resolve_plaintext' "$root/lib/strategy_archive.sh" || return 1
  grep -q 'strategy_archive_resolve_plaintext' "$root/eloop.sh" || return 1
  grep -q 'strategy_archive_candidates' "$root/strategy/regression.sh" || return 1
  grep -q 'strategy_archive_copy' "$root/strategy/regression.sh" || return 1
  grep -q 'import gzip' "$root/extract_decide_hash.py" || return 1
  grep -q 'endswith(".gz")' "$root/extract_decide_hash.py" || return 1
  [[ "$skip_process_gate" == 0 ]] || return 0

  local ps_out pid etimes args start
  ps_out="$(ps -eo pid=,etimes=,args= 2>/dev/null)" || return 1
  while IFS= read -r pid etimes args; do
    [[ -n "${pid:-}" ]] || continue
    case "$args" in
      *soren_loop.sh*)
        start=$(( now - etimes ))
        (( start >= phase_a_epoch )) || return 1
        ;;
    esac
  done <<< "$ps_out"
  return 0
}

one_mode=""
one_plain_bytes=0
one_reclaimed_bytes=0

compress_one() {
  local plain="$1" gz="$1.gz" tmp="" sig_before="" sig_after="" gz_bytes=0
  one_mode="skip"
  one_plain_bytes=0
  one_reclaimed_bytes=0
  [[ -f "$plain" && ! -L "$plain" ]] || return 1
  one_plain_bytes="$(bytes_of "$plain")"

  if [[ -e "$gz" || -L "$gz" ]]; then
    gz_matches "$plain" "$gz" || return 1
    if [[ "$apply" == 1 ]]; then
      rm -f -- "$plain" || return 1
      one_mode="deduplicated"
      one_reclaimed_bytes="$one_plain_bytes"
    else
      one_mode="candidate"
    fi
    return 0
  fi

  if [[ "$apply" != 1 ]]; then
    one_mode="candidate"
    return 0
  fi

  tmp="$(mktemp "$archive/.strategy-archive.XXXXXX")" || return 1
  sig_before="$(sig_of "$plain")" || { rm -f -- "$tmp"; return 1; }
  if ! nice -n 19 gzip -n -6 -c -- "$plain" >"$tmp"; then
    rm -f -- "$tmp"
    return 1
  fi
  if ! gzip -t -- "$tmp" 2>/dev/null || ! cmp -s <(gzip -dc -- "$tmp" 2>/dev/null) "$plain"; then
    rm -f -- "$tmp"
    return 1
  fi
  chmod 644 "$tmp" 2>/dev/null || { rm -f -- "$tmp"; return 1; }
  sig_after="$(sig_of "$plain")" || { rm -f -- "$tmp"; return 1; }
  if [[ "$sig_before" != "$sig_after" ]]; then
    rm -f -- "$tmp"
    return 1
  fi

  if ! ln -- "$tmp" "$gz" 2>/dev/null; then
    rm -f -- "$tmp"
    gz_matches "$plain" "$gz" || return 1
  else
    rm -f -- "$tmp"
  fi
  gz_matches "$plain" "$gz" || return 1
  rm -f -- "$plain" || return 1
  gz_bytes="$(bytes_of "$gz")"
  one_mode="compressed"
  if (( one_plain_bytes > gz_bytes )); then
    one_reclaimed_bytes=$(( one_plain_bytes - gz_bytes ))
  fi
  return 0
}

mode="dry-run"
[[ "$apply" == 1 ]] && mode="apply"
say "=== strategy_archive_compress mode=$mode max_files=$max_files min_age_days=$min_age_days ==="

if ! reader_gate; then
  say "reader_gate=fail compressed=0 skipped=0 errors=0"
  exit 3
fi
say "reader_gate=ok"

if [[ ! -d "$archive" || -L "$archive" ]]; then
  say "archive=present_no compressed=0 deduplicated=0 candidates=0 errors=0 plain_bytes=0 reclaimed_bytes=0"
  exit 0
fi

processed=0 compressed=0 deduplicated=0 candidates=0 errors=0 plain_total=0 reclaimed_total=0
while IFS= read -r line; do
  [[ -n "$line" ]] || continue
  path="${line#* }"
  (( processed >= max_files )) && break
  mtime="$(mtime_of "$path")" || continue
  [[ "$mtime" =~ ^[0-9]+$ ]] || continue
  (( now - mtime > min_age_days * 86400 )) || continue
  processed=$(( processed + 1 ))
  if compress_one "$path"; then
    plain_total=$(( plain_total + one_plain_bytes ))
    reclaimed_total=$(( reclaimed_total + one_reclaimed_bytes ))
    case "$one_mode" in
      compressed) compressed=$(( compressed + 1 )) ;;
      deduplicated) deduplicated=$(( deduplicated + 1 )) ;;
      candidate) candidates=$(( candidates + 1 )) ;;
    esac
  else
    errors=$(( errors + 1 ))
  fi
done < <(find "$archive" -maxdepth 1 -type f -name '*.py' -printf '%T@ %p\n' 2>/dev/null | sort -n)

say "archive=present_yes compressed=$compressed deduplicated=$deduplicated candidates=$candidates errors=$errors plain_bytes=$plain_total reclaimed_bytes=$reclaimed_total"
