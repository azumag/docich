#!/usr/bin/env bash
# Reviewed, staged general storage maintenance helper (docich#2769).
# Each stage runs independently: one failure does not stop the others.
# Fixed enums only: stage=..., result=ok|failed, reason=...
# Dry-run by default (APPLY=1 to apply). Never removes protected paths.
set +e
set -uo pipefail

apply="${APPLY:-0}"
snap_cache_root="/var/lib/snapd/cache"
snap_cache_explicit=0
stage_filter="all"
sys_tmp="/tmp"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --stage|--only) stage_filter="$2"; shift 2 ;;
    --snap-cache-root) snap_cache_root="$2"; snap_cache_explicit=1; shift 2 ;;
    --sys-tmp) sys_tmp="$2"; shift 2 ;;
    --root|--home-root) shift 2 ;;
    *)
      if [[ "$stage_filter" == "all" && "$1" =~ ^(journal_vacuum|apt_clean|snap_disabled|snapd_cache|docker_prune|logrotate_install|logrotate_run|sys_tmp_test_artifacts)$ ]]; then
        stage_filter="$1"; shift
      else
        echo "unknown option: $1" >&2; exit 2
      fi
      ;;
  esac
done

[[ "$apply" == 0 || "$apply" == 1 ]] || { echo "invalid APPLY" >&2; exit 2; }

# Fail-closed snap cache root boundary (docich#2769 DSH review): in APPLY mode the
# helper may only delete under the reviewed production snapd cache path unless an
# explicit test-only gate permits a temp root.
if [[ "$apply" == 1 && "$snap_cache_root" != "/var/lib/snapd/cache" ]]; then
  if [[ "${STORAGE_RECLAIM_TEST_ALLOW_CUSTOM_SNAP_CACHE_ROOT:-0}" != "1" ]]; then
    echo "refusing non-default snap cache root in APPLY mode: $snap_cache_root" >&2
    exit 2
  fi
fi

if [[ "$apply" == 1 && "$sys_tmp" != "/tmp" ]]; then
  if [[ "${STORAGE_RECLAIM_TEST_ALLOW_CUSTOM_SYS_TMP:-0}" != "1" ]]; then
    echo "refusing non-default sys-tmp root in APPLY mode: $sys_tmp" >&2
    exit 2
  fi
fi

case "$stage_filter" in
  all|journal_vacuum|apt_clean|snap_disabled|snapd_cache|docker_prune|logrotate_install|logrotate_run|sys_tmp_test_artifacts) ;;
  *) echo "invalid stage: $stage_filter" >&2; exit 2 ;;
esac

canonical_sys_tmp="$(readlink -f "$sys_tmp" 2>/dev/null || true)"
[[ -n "$canonical_sys_tmp" ]] && sys_tmp="$canonical_sys_tmp"

say() { printf '%s\n' "$*"; }
stage_records=""
record_evidence() {
  [[ "${STORAGE_RECLAIM_RECORD:-0}" == "1" ]] || return 0
  local writer="${STORAGE_RECLAIM_EVIDENCE_WRITER:-ops/vm_actions/record_storage_stage_evidence.py}"
  printf '%s' "$stage_records" | python3 "$writer" "$apply" "${STORAGE_RECLAIM_STAGE_STATE:-}" "${STORAGE_RECLAIM_RUN:-}" >/dev/null 2>&1 || true
}
stage_line() {
  printf 'stage=%s result=%s reason=%s\n' "$1" "$2" "$3"
  printf -v stage_records '%s%s %s %s\n' "$stage_records" "$1" "$2" "$3"
  record_evidence
}

mtime_of() {
  local m
  if m="$(stat -c %Y "$1" 2>/dev/null)" && [[ "$m" =~ ^[0-9]+$ ]]; then printf '%s\n' "$m"; return 0; fi
  if m="$(stat -f %m "$1" 2>/dev/null)" && [[ "$m" =~ ^[0-9]+$ ]]; then printf '%s\n' "$m"; return 0; fi
  if m="$(sudo -n stat -c %Y "$1" 2>/dev/null)" && [[ "$m" =~ ^[0-9]+$ ]]; then printf '%s\n' "$m"; return 0; fi
  return 1
}

is_older_than() {
  local path="$1" days="$2" mtime now
  now="$(date +%s)"
  mtime="$(mtime_of "$path")" || return 1
  (( now - mtime > days * 86400 ))
}

artifact_refs() {
  local ps_out line proc_out path
  if ! ps_out="$(ps -eww -o args= 2>/dev/null)"; then
    return 1
  fi
  while IFS= read -r line; do
    [[ "$line" == *storage_reclaim_staged* ]] && continue
    for path in "$@"; do
      if [[ "$line" == *"$path"* ]]; then printf '%s\n' "$path"; fi
    done
  done <<< "$ps_out"
  if [[ -d /proc ]]; then
    if ! proc_out="$(sudo -n python3 -c 'import os
for pid in os.listdir("/proc"):
    if not pid.isdigit():
        continue
    proc = "/proc/" + pid
    try:
        print(os.readlink(proc + "/cwd"))
    except FileNotFoundError:
        pass
    try:
        fds = os.listdir(proc + "/fd")
    except FileNotFoundError:
        continue
    for fd in fds:
        try:
            print(os.readlink(proc + "/fd/" + fd))
        except FileNotFoundError:
            pass' 2>/dev/null)"; then
      return 1
    fi
    while IFS= read -r line; do
      [[ -n "$line" ]] || continue
      for path in "$@"; do
        if [[ "$line" == "$path" || "$line" == "$path"/* ]]; then printf '%s\n' "$path"; fi
      done
    done <<< "$proc_out"
  fi
}

ref_listed() {
  local needle="$1" refs="$2" line
  while IFS= read -r line; do
    [[ "$line" == "$needle" ]] && return 0
  done <<< "$refs"
  return 1
}

sys_tmp_candidate_idle() {
  local path="$1" recent
  [[ -d "$path" && ! -L "$path" && -O "$path" ]] || return 1
  is_older_than "$path" 1 || return 1
  if ! recent="$(find "$path" -mindepth 1 -mtime -1 -print -quit 2>/dev/null)"; then
    return 2
  fi
  [[ -z "$recent" ]]
}

should_run() {
  [[ "$stage_filter" == "all" || "$stage_filter" == "$1" ]] || return 1
  record_evidence
}

if should_run journal_vacuum; then
  if ! command -v journalctl >/dev/null 2>&1; then
    stage_line journal_vacuum failed not_present
  elif [[ "$apply" == 0 ]]; then
    say "CMD sudo -n journalctl --rotate --vacuum-size=200M"
    stage_line journal_vacuum ok none
  else
    err="$(sudo -n journalctl --rotate --vacuum-size=200M 2>&1 >/dev/null)"; rc=$?
    if [[ $rc -eq 0 ]]; then stage_line journal_vacuum ok none
    elif [[ "$err" == *"password is required"* || "$err" == *"a password is required"* || "$err" == *"sudo:"* ]]; then stage_line journal_vacuum failed sudo_denied
    else stage_line journal_vacuum failed command_failed; fi
  fi
fi

if should_run apt_clean; then
  if ! command -v apt-get >/dev/null 2>&1; then
    stage_line apt_clean failed not_present
  elif [[ "$apply" == 0 ]]; then
    say "CMD sudo -n apt-get clean"
    stage_line apt_clean ok none
  else
    err="$(sudo -n apt-get clean 2>&1 >/dev/null)"; rc=$?
    if [[ $rc -eq 0 ]]; then stage_line apt_clean ok none
    elif [[ "$err" == *"password is required"* || "$err" == *"a password is required"* || "$err" == *"sudo:"* ]]; then stage_line apt_clean failed sudo_denied
    else stage_line apt_clean failed command_failed; fi
  fi
fi

if should_run snap_disabled; then
  if ! command -v snap >/dev/null 2>&1; then
    stage_line snap_disabled failed not_present
  else
    rc_all=0
    reason="none"
    found=0
    if [[ "$apply" == 0 ]]; then
      while IFS= read -r line; do
        [[ "$line" == *disabled* ]] || continue
        name="$(awk '{print $1}' <<<"$line")"
        rev="$(awk '{print $3}' <<<"$line")"
        [[ "$name" =~ ^[a-z0-9][a-z0-9-]*$ && "$rev" =~ ^[0-9]+$ ]] || continue
        found=1
        say "CMD sudo -n snap remove $name --revision=$rev"
      done < <(snap list --all 2>/dev/null | tail -n +2 || true)
      stage_line snap_disabled ok none
    else
      while IFS= read -r line; do
        [[ "$line" == *disabled* ]] || continue
        name="$(awk '{print $1}' <<<"$line")"
        rev="$(awk '{print $3}' <<<"$line")"
        [[ "$name" =~ ^[a-z0-9][a-z0-9-]*$ && "$rev" =~ ^[0-9]+$ ]] || continue
        found=1
        err="$(sudo -n snap remove "$name" --revision="$rev" 2>&1 >/dev/null)"; rc=$?
        if [[ $rc -ne 0 ]]; then
          rc_all=1
          if [[ "$err" == *"password is required"* || "$err" == *"a password is required"* || "$err" == *"sudo:"* ]]; then
            reason="sudo_denied"
          else
            [[ "$reason" == "none" ]] && reason="command_failed"
          fi
        fi
      done < <(snap list --all 2>/dev/null | tail -n +2 || true)
      if [[ $found -eq 0 ]]; then
        stage_line snap_disabled ok skipped
      elif [[ $rc_all -eq 0 ]]; then
        stage_line snap_disabled ok none
      else
        stage_line snap_disabled failed "$reason"
      fi
    fi
  fi
fi

if should_run snapd_cache; then
  if [[ ! -d "$snap_cache_root" ]]; then
    stage_line snapd_cache ok not_present
  else
    rc_all=0
    reason="none"
    found=0
    snap_list=""
    if [[ -r "$snap_cache_root" && -x "$snap_cache_root" ]]; then
      for blob in "$snap_cache_root"/* "$snap_cache_root"/.[!.]* "$snap_cache_root"/..?*; do
        [[ -e "$blob" ]] || continue
        snap_list+="$blob"$'\n'
      done
    else
      if ! snap_list="$(sudo -n find "$snap_cache_root" -maxdepth 1 -type f -print 2>/dev/null)"; then
        snap_list=""
        reason="sudo_denied"
        rc_all=1
      fi
    fi
    while IFS= read -r blob; do
      [[ -n "$blob" ]] || continue
      found=1
      if is_older_than "$blob" 7; then
        if [[ "$apply" == 1 ]]; then
          if [[ -w "$(dirname "$blob")" ]]; then
            if ! rm -rf -- "$blob" 2>/dev/null; then rc_all=1; [[ "$reason" == "none" ]] && reason="command_failed"; fi
          else
            err="$(sudo -n rm -rf -- "$blob" 2>&1 >/dev/null)"; rc=$?
            if [[ $rc -ne 0 ]]; then
              rc_all=1
              if [[ "$err" == *"password is required"* || "$err" == *"a password is required"* || "$err" == *"sudo:"* ]]; then reason="sudo_denied"
              else [[ "$reason" == "none" ]] && reason="command_failed"; fi
            fi
          fi
        fi
      fi
    done <<< "$snap_list"
    if [[ $rc_all -ne 0 ]]; then
      stage_line snapd_cache failed "$reason"
    elif [[ $found -eq 0 ]]; then
      stage_line snapd_cache ok skipped
    else
      stage_line snapd_cache ok none
    fi
  fi
fi

if should_run docker_prune; then
  if ! command -v docker >/dev/null 2>&1; then
    stage_line docker_prune failed not_present
  else
    if [[ "$apply" == 0 ]]; then
      say "CMD sudo -n docker image prune -f --filter until=168h"
      say "CMD sudo -n docker builder prune -f --filter until=168h"
      stage_line docker_prune ok none
    else
      err="$(sudo -n docker info 2>&1 >/dev/null)"; rc=$?
      if [[ $rc -ne 0 ]]; then
        if [[ "$err" == *"password is required"* || "$err" == *"a password is required"* || "$err" == *"sudo:"* ]]; then
          stage_line docker_prune failed sudo_denied
        else
          stage_line docker_prune ok skipped
        fi
      else
        rc_all=0; reason="none"
        err="$(sudo -n docker image prune -f --filter until=168h 2>&1 >/dev/null)"; rc=$?
        if [[ $rc -ne 0 ]]; then rc_all=1
          if [[ "$err" == *"password is required"* || "$err" == *"a password is required"* || "$err" == *"sudo:"* ]]; then reason="sudo_denied"; else reason="command_failed"; fi
        fi
        err="$(sudo -n docker builder prune -f --filter until=168h 2>&1 >/dev/null)"; rc=$?
        if [[ $rc -ne 0 ]]; then rc_all=1
          if [[ "$err" == *"password is required"* || "$err" == *"a password is required"* || "$err" == *"sudo:"* ]]; then
            [[ "$reason" == "none" ]] && reason="sudo_denied"
          else
            [[ "$reason" == "none" ]] && reason="command_failed"
          fi
        fi
        if [[ $rc_all -eq 0 ]]; then stage_line docker_prune ok none
        else stage_line docker_prune failed "$reason"; fi
      fi
    fi
  fi
fi

if should_run logrotate_install; then
  logrotate_conf="/etc/logrotate.d/soren"
  read -r -d '' conf <<'CONF' || true
/home/ubuntu/soren/logs/*.log {
  su root root
  weekly
  rotate 4
  size 100M
  missingok
  notifempty
  compress
  delaycompress
  copytruncate
}
/home/ubuntu/.local/share/opencode/log/opencode.log {
  rotate 3
  size 50M
  missingok
  notifempty
  compress
  delaycompress
  copytruncate
}
CONF
  if [[ "$apply" == 0 ]]; then
    say "CONF would install $logrotate_conf"
    stage_line logrotate_install ok none
  else
    err="$(printf '%s\n' "$conf" | sudo -n tee "$logrotate_conf" 2>&1 >/dev/null)"; rc=$?
    if [[ $rc -eq 0 ]]; then stage_line logrotate_install ok none
    elif [[ "$err" == *"password is required"* || "$err" == *"a password is required"* || "$err" == *"sudo:"* ]]; then stage_line logrotate_install failed sudo_denied
    else stage_line logrotate_install failed command_failed; fi
  fi
fi

if should_run logrotate_run; then
  logrotate_conf="/etc/logrotate.d/soren"
  if ! command -v logrotate >/dev/null 2>&1; then
    stage_line logrotate_run failed not_present
  elif [[ "$apply" == 0 ]]; then
    say "CMD sudo -n logrotate -f $logrotate_conf"
    stage_line logrotate_run ok none
  else
    err="$(sudo -n logrotate -f "$logrotate_conf" 2>&1 >/dev/null)"; rc=$?
    if [[ $rc -eq 0 ]]; then stage_line logrotate_run ok none
    elif [[ "$err" == *"password is required"* || "$err" == *"a password is required"* || "$err" == *"sudo:"* ]]; then stage_line logrotate_run failed sudo_denied
    else stage_line logrotate_run failed command_failed; fi
  fi
fi

if should_run sys_tmp_test_artifacts; then
  rc_all=0; reason="none"; found=0; targeted=0
  candidates=()
  possible=("$sys_tmp"/vmops-gw-* "$sys_tmp"/vmops-config-* "$sys_tmp"/playwright_chromiumdev_profile-*)
  for artifact in "$sys_tmp"/devin-overflows-*/*/content.txt; do
    [[ -f "$artifact" && ! -L "$artifact" ]] || continue
    child="$(dirname "$artifact")"
    overflow_root="$(dirname "$child")"
    [[ -d "$overflow_root" && ! -L "$overflow_root" && -O "$overflow_root" ]] || continue
    size="$(stat -c %s "$artifact" 2>/dev/null || printf '0')"
    [[ "$size" =~ ^[0-9]+$ ]] || size=0
    (( size >= 65536 )) || continue
    possible+=("$child")
  done
  for path in "${possible[@]}"; do
    [[ -e "$path" || -L "$path" ]] || continue
    found=1
    base="$(basename "$path")"
    parent="$(basename "$(dirname "$path")")"
    if [[ "$parent" =~ ^devin-overflows-[A-Za-z0-9_.=-]+$ ]]; then
      [[ "$base" =~ ^[A-Za-z0-9_.=-]+$ && "$path" == "$sys_tmp/$parent/$base" ]] || continue
      canonical_path="$(readlink -f "$path" 2>/dev/null || true)"
      [[ "$canonical_path" == "$path" ]] || continue
    else
      [[ "$base" =~ ^(vmops-gw|vmops-config|playwright_chromiumdev_profile)-[A-Za-z0-9_.=-]+$ ]] || continue
    fi
    if sys_tmp_candidate_idle "$path"; then idle_rc=0; else idle_rc=$?; fi
    if [[ $idle_rc -eq 0 ]]; then
      candidates+=("$path")
    elif [[ $idle_rc -eq 2 ]]; then
      rc_all=1; reason="command_failed"
    fi
  done
  if [[ ${#candidates[@]} -gt 0 && $rc_all -eq 0 ]]; then
    if ! refs="$(artifact_refs "${candidates[@]}")"; then
      rc_all=1; reason="command_failed"
    else
      for path in "${candidates[@]}"; do
        ref_listed "$path" "$refs" && continue
        if sys_tmp_candidate_idle "$path"; then idle_rc=0; else idle_rc=$?; fi
        if [[ $idle_rc -eq 2 ]]; then
          rc_all=1; reason="command_failed"; continue
        fi
        [[ $idle_rc -eq 0 ]] || continue
        targeted=$(( targeted + 1 ))
        if [[ "$apply" == 1 ]] && ! rm -rf -- "$path" 2>/dev/null; then
          rc_all=1; reason="command_failed"
        fi
      done
    fi
  fi
  if [[ $rc_all -ne 0 ]]; then
    stage_line sys_tmp_test_artifacts failed "$reason"
  elif [[ $found -eq 0 || $targeted -eq 0 ]]; then
    stage_line sys_tmp_test_artifacts ok skipped
  else
    stage_line sys_tmp_test_artifacts ok none
  fi
fi

exit 0
