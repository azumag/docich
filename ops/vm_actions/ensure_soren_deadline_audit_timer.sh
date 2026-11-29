#!/usr/bin/env bash
set -euo pipefail
# Canonical deploy hook for docich#5725. It installs only the audit scanner's
# user units; the scan itself is fail-open and never touches game or stream
# processes.
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
root="${DOCICH_PROD_ROOT:-/home/ubuntu/docich}"
service="docich-soren-deadline-audit.service"
timer="docich-soren-deadline-audit.timer"
unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$unit_dir"
tmp=""
trap 'if [[ -n "$tmp" ]]; then rm -f "$tmp"; fi' EXIT
for unit in "$service" "$timer"; do
  source="$root/scripts/systemd/$unit"
  target="$unit_dir/$unit"
  [[ -f "$source" && ! -L "$source" && ! -L "$target" ]] || exit 2
  tmp="$(mktemp "$unit_dir/.soren-deadline-audit.XXXXXX")"
  sed "s#__DOCICH_ROOT__#$root#g" "$source" > "$tmp"
  chmod 0644 "$tmp"
  mv -f "$tmp" "$target"
  tmp=""
done
systemctl --user daemon-reload
systemctl --user enable --now "$timer"
systemctl --user is-enabled --quiet "$timer"
systemctl --user is-active --quiet "$timer"
# Connect the scanner immediately instead of waiting for the first timer tick.
# This is evidence collection, not a game or stream dependency: a failed first
# run must not fail the deploy (the 5-minute timer retries it). docich#5725.
if ! systemctl --user start "$service"; then
  echo "deadline audit service did not start; the timer will retry" >&2
fi
