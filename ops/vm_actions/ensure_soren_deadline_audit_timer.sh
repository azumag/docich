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
# The scan command itself is fail-open; only a systemd-level refusal to run the
# reviewed unit should fail this install hook.
systemctl --user start "$service" || exit 3
