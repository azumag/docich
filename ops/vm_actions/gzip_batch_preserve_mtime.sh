#!/usr/bin/env bash
# Compress files without letting the compression itself refresh their parent
# directories. gzip preserves each file's mtime, but creating the .gz entry and
# removing the input entry both update the parent directory mtime. Evaluation
# artifacts are often direct children of tsuitate work directories; without
# restoration, routine compression repeatedly resets the three-day idle gate
# and the tree can never become a reclaim candidate. The pre-compression parent
# mtime is restored after the batch. Existing newer children are still caught
# by the scanner's recursive idle probe, so this does not hide live output.
set -uo pipefail

[[ $# -gt 0 ]] || exit 0

mtime_of() {
  local m
  if m="$(stat -c %Y "$1" 2>/dev/null)" && [[ "$m" =~ ^[0-9]+$ ]]; then
    printf '%s\n' "$m"
    return 0
  fi
  if m="$(stat -f %m "$1" 2>/dev/null)" && [[ "$m" =~ ^[0-9]+$ ]]; then
    printf '%s\n' "$m"
    return 0
  fi
  return 1
}

parents=()
mtimes=()
for path in "$@"; do
  dir="${path%/*}"
  mtime="$(mtime_of "$dir")" || continue
  duplicate=0
  for index in "${!parents[@]}"; do
    if [[ "${parents[$index]}" == "$dir" ]]; then
      duplicate=1
      break
    fi
  done
  if [[ "$duplicate" -eq 0 ]]; then
    parents+=("$dir")
    mtimes+=("$mtime")
  fi
done

nice -n 19 gzip -q -- "$@" 2>/dev/null
gzip_rc=$?

for index in "${!parents[@]}"; do
  [[ -d "${parents[$index]}" && ! -L "${parents[$index]}" ]] || continue
  touch -d "@${mtimes[$index]}" -- "${parents[$index]}" 2>/dev/null || true
done

exit "$gzip_rc"
