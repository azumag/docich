#!/usr/bin/env bash
# Staged storage maintenance (#2769). Dry-run unless APPLY=1.
set +e
set -uo pipefail
PATH="$PATH:/usr/sbin:/sbin" # logrotate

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

# APPLY deletes only the reviewed snapd cache unless the test gate is set.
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

rm_batch() {
  [[ $# -eq 0 ]] && return 0
  rm -rf -- "$@" 2>/dev/null
}

gzip_batch() {
  [[ $# -eq 0 ]] && return 0
  bash ops/vm_actions/gzip_batch_preserve_mtime.sh "$@"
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
  su ubuntu ubuntu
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
  batch=(); compress_batch=(); ready=(); ready_compress=()
  scanner="${STORAGE_RECLAIM_SCANNER:-ops/vm_actions/scan_sys_tmp_test_artifacts.py}"
  if [[ ! -f "$scanner" ]]; then
    rc_all=1; reason="command_failed"
  elif scan_out="$(sudo -n python3 "$scanner" --sys-tmp "$sys_tmp" --scan-ready --owner-uid "$(id -u)" 2>/dev/null)"; then
    delete_re='^((vmops-gw|vmops-config|playwright_chromiumdev_profile)-[A-Za-z0-9_.=-]+|(broadcast-yield-test|burial-evidence(-cli)?|docich-((browser|stage)-owner|context|owned-broadcast|shared-overlay|speedrun-timer|visibility)|evaluate-deadline(-(jev|ok))?|game-(lifecycle-node(-(identity|invalid))?|observation)|paper-improve-overlay|s91-(profile|report)|soren-(((no-)?ab|direct)-overlay|broadcast-(improve|nethack|overlay|system-metrics)|docich-state|overlay-selection|vis)|soren91-(audio-admission|bootstrap|calibration|comment-variation|critical-shots(-(fallback|reset|skip|duplicate))?|history-(report|session(-evidence)?)|jev-(follow|queue|rename)|latency|mute|old-anchor|outside|reject-frames|retention(-outside)?|session-shots)|soviet-static-(build|external)|stage-docich|stale-mute-e2e|twica-(legacy|policy|roles|real)|yield-startup)-[A-Za-z0-9]{6}|(legacy-soviet-now|golden-docich-shadow)-[a-z0-9_]{8}|(soren-(english|bilingual)-tts\.[A-Za-z0-9]{6}|eloop_(radio_factcheck|news_self|jiji_result|radio_mixed_repair|radio_candidate|radio_parse)_[A-Za-z0-9]{8}|(docich-(free-strategy-smoke|tts|chat|radio|overlay|comment-canary|web-(material|batch|direct)|bot-weights|paper-(primary|ai-canary)|ninvaders-cand|research|say-text)|soren(91-launcher|-repair-model)|vm-repair-broker|hanjuku-(preview|recipient)|n04b-repro)-[a-z0-9_]{8})|(tsuitate[A-Za-z0-9_.=-]*|sudachi-venv|pytest-[A-Za-z0-9_.=-]*venv[A-Za-z0-9_.=-]*|docich-pr[0-9]+-inspect|(feat[0-9]+_cache|ohlcv[0-9]+_cache)\.pkl|(bitbank_jpy_[0-9]+m_[0-9]+d|free_strategy_[A-Za-z0-9_.=-]*ohlcv_cache)\.json))$'
    compress_re='^((ab|exp|lab|devin-(eval|lab)|dsh-(ab|v[0-9]+-lab|verify-lab)|eval-(v[0-9]+-(final|current)|time-test))[A-Za-z0-9_.=-]*\.(json|pkl)|((decisions|events)(-window)?-[0-9]+r?(-(full|after|cur|previous))?\.jsonl|decisions-[0-9]+r?(-[0-9]+-window|-window|-previous)?\.json|ev[0-9]+_hanjuku_(decisions|events)\.jsonl|(ev|dec)(-(prev|cur))?-[0-9]+\.jsonl|audit-[0-9]+\.jsonl|evidence-[0-9]+-decisions\.jsonl|issue[0-9]+-runtime-evidence\.txt|g[0-9]+-final-timeline\.txt)|(remote\.log\.[A-Za-z0-9_.=-]+|vmops_watch\.log|pytest-extra\.err|(vmops|deploy|diag|run|storage|vmrun)-?[0-9]{5,}([-_a-z0-9]+)?\.log|vmops-diagnostics-[0-9]+\.log|diag-post-[0-9]+\.log|diag(-job)?\.log|deploy-fail\.log|vmops-success-full\.log|watch-main-ci\.log|ci-watch-[0-9]+\.log|vmopsci[0-9]+-watch\.log|(j|op)[0-9]+\.log))$'
    while IFS= read -r path; do
      [[ -n "$path" ]] || continue
      rel=""
      [[ "$path" == "$sys_tmp/"* ]] && rel="${path#$sys_tmp/}"
      valid=0; compress=0
      if [[ -n "$rel" && "$rel" != */* ]]; then
        if [[ "$rel" =~ $delete_re ]]; then valid=1
        elif [[ "$rel" =~ $compress_re ]]; then valid=1; compress=1; fi
      elif [[ "$rel" =~ ^devin-overflows-[A-Za-z0-9_.=-]+/[A-Za-z0-9_.=-]+$ ]]; then
        valid=1
      elif [[ "$rel" =~ ^(tsuitate-exp|tsuitate-variant-labs|tsuitate-independent-eval|tsuitate-ab|tsuitate-eval-[0-9]{8}(-verify)?)/[A-Za-z0-9_.=-]+\.(json|pkl)$ ]]; then
        valid=1; compress=1
      fi
      if [[ $valid -ne 1 ]]; then
        rc_all=1; reason="command_failed"; continue
      fi
      found=1
      if [[ $compress -eq 1 ]]; then ready_compress+=("$path"); else ready+=("$path"); fi
    done <<< "$scan_out"
    if [[ $rc_all -eq 0 ]]; then
      for path in "${ready[@]}"; do
        targeted=$(( targeted + 1 ))
        if [[ "$apply" == 1 ]]; then
          batch+=("$path")
          if [[ ${#batch[@]} -ge 128 ]]; then
            rm_batch "${batch[@]}" || { rc_all=1; reason="command_failed"; }
            batch=()
          fi
        fi
      done
      for path in "${ready_compress[@]}"; do
        targeted=$(( targeted + 1 ))
        if [[ "$apply" == 1 ]]; then
          [[ -O "$path" && -f "$path" && ! -L "$path" && ! -e "$path.gz" ]] || continue
          compress_batch+=("$path")
          if [[ ${#compress_batch[@]} -ge 64 ]]; then
            gzip_batch "${compress_batch[@]}" || { rc_all=1; reason="command_failed"; }
            compress_batch=()
          fi
        fi
      done
    fi
    if [[ "$apply" == 1 && ${#batch[@]} -gt 0 ]]; then
      rm_batch "${batch[@]}" || { rc_all=1; reason="command_failed"; }
    fi
    if [[ "$apply" == 1 && ${#compress_batch[@]} -gt 0 ]]; then
      gzip_batch "${compress_batch[@]}" || { rc_all=1; reason="command_failed"; }
    fi
  else
    rc_all=1; reason="command_failed"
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
