#!/usr/bin/env bash
set -euo pipefail
# Canonical deploy hook for the docich#5112 shared overlay memory guard.
# It installs only its own user units and enables the timer. It deliberately
# never starts the service: a deploy must not reload the overlay by itself, so
# the first check happens at the timer's first tick.
export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
root="${DOCICH_PROD_ROOT:-/home/ubuntu/docich}"
service="docich-shared-overlay-memory-guard.service"
timer="docich-shared-overlay-memory-guard.timer"

# The gateway exec channel may scrub or replace HOME, so the unit tree is
# resolved from the passwd entry. ``$HOME`` is never consulted.
command -v getent >/dev/null 2>&1 || exit 2
home="$(getent passwd "$(id -u)" | cut -d: -f6)" || exit 2
[[ "$home" == "${DOCICH_PROD_HOME:-/home/ubuntu}" ]] || exit 2
unit_dir="${XDG_CONFIG_HOME:-$home/.config}/systemd/user"
[[ "$unit_dir" == "$home"/* ]] || exit 2
mkdir -p "$unit_dir"
tmp=""
trap 'if [[ -n "$tmp" ]]; then rm -f "$tmp"; fi' EXIT
for unit in "$service" "$timer"; do
  source="$root/scripts/systemd/$unit"
  target="$unit_dir/$unit"
  [[ -f "$source" && ! -L "$source" && ! -L "$target" ]] || exit 2
  tmp="$(mktemp "$unit_dir/.overlay-memory-guard.XXXXXX")"
  sed "s#__DOCICH_ROOT__#$root#g" "$source" > "$tmp"
  chmod 0644 "$tmp"
  mv -f "$tmp" "$target"
  tmp=""
done
systemctl --user daemon-reload || exit 2
systemctl --user enable --now "$timer" || exit 2
systemctl --user is-enabled --quiet "$timer" || exit 2
systemctl --user is-active --quiet "$timer" || exit 2
