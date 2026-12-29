#!/usr/bin/env bash
set -euo pipefail

# Canonical deploy hook for the rolling-corner timer. This is intentionally
# separate from the shared display/Soren/audio services and never starts a
# game directly; the first bounded tick is scheduled by systemd itself.
#
# Stage 1 keeps the legacy unit names (docich-retro-corner.*) active in
# production. The reviewed rename to docich-corner-rotation.* is gated by
# ops/vm_actions/corner_rotation_timer_migration_epoch: while that file is
# absent this hook only reconciles the legacy units. Once a later reviewed
# change adds the epoch, the hook runs the fixed migration helper first and
# then maintains the canonical units. A production that is already migrated
# is always maintained as canonical, so a deploy never flips it back.
#
# Unit files are rendered to a temporary file and renamed into place, so a
# placement is atomic and a symlink (e.g. the legacy alias after migration)
# is never written through. No unit name or command is accepted as input and
# no shared Soren/display/audio/stream service is restarted.

export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
DOCICH_PROD_ROOT="${DOCICH_PROD_ROOT:-/home/ubuntu/docich}"
unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
template_dir="$DOCICH_PROD_ROOT/scripts/systemd"
migration_epoch="$DOCICH_PROD_ROOT/ops/vm_actions/corner_rotation_timer_migration_epoch"
migration_helper="$DOCICH_PROD_ROOT/ops/vm_actions/migrate_corner_rotation_timer.sh"

legacy_service="docich-retro-corner.service"
legacy_timer="docich-retro-corner.timer"
canonical_service="docich-corner-rotation.service"
canonical_timer="docich-corner-rotation.timer"

TEMP_PATH=""
cleanup() {
  if [[ -n "$TEMP_PATH" ]]; then rm -f "$TEMP_PATH"; fi
}
trap cleanup EXIT

fail() {
  printf '%s\n' "$1" >&2
  exit "${2:-1}"
}

render_to_temp() {
  local name="$1"
  [[ -f "$template_dir/$name" ]] || fail "missing corner rotation unit template: $template_dir/$name" 21
  TEMP_PATH="$(mktemp "$unit_dir/.corner-rotation.XXXXXX")" || fail "cannot create a temporary unit file" 40
  sed "s#__DOCICH_ROOT__#$DOCICH_PROD_ROOT#g" "$template_dir/$name" > "$TEMP_PATH"
  printf '%s' "$TEMP_PATH"
}

install_regular_unit() {
  local name="$1" dest="$unit_dir/$1" tmp
  [[ -L "$dest" ]] && fail "refusing to write a unit through a symlink: $dest" 22
  tmp="$(render_to_temp "$name")"
  chmod 0644 "$tmp"
  mv -f "$tmp" "$dest"
  TEMP_PATH=""
}

# Place one managed PAPER drop-in atomically. A byte-identical file is left
# untouched (inode and mtime preserved); any other content is a local change we
# refuse to overwrite.
place_managed_paper_dropin() {
  local dropin_dir="$1" dest="$2" prefix="$3"
  shift 3
  TEMP_PATH="$(mktemp "$dropin_dir/.${prefix}.XXXXXX")" || \
    fail "cannot create a temporary PAPER drop-in" 40
  printf '%s\n' "$@" > "$TEMP_PATH"
  if [[ -f "$dest" ]]; then
    cmp -s "$TEMP_PATH" "$dest" || \
      fail "unexpected local changes in the managed PAPER drop-in" 42
    rm -f "$TEMP_PATH"
  else
    chmod 0644 "$TEMP_PATH"
    mv -f -- "$TEMP_PATH" "$dest"
  fi
  TEMP_PATH=""
}

# Older installations can still dispatch PAPER through its dedicated timer, and
# that service runs the same rolling-rotation tick (paper-corner tick ->
# CornerRotationManager.tick) as docich-corner-rotation.service. Whichever timer
# wins the per-minute lock dispatches the corner, so both processes must see the
# same gate environment. Without DOCICH_NEW_CORNER_ENABLED a dedicated-timer
# tick treats kenbun as ineligible and silently drops it from the frozen round.
# Add only the optional capability-file setting, that gate, and the reviewed
# web-search chain; do not replace the hand-placed service, install/enable a
# second timer, unmask it, or restart an in-flight tick. The existing
# daemon-reload below loads these drop-ins for the next invocation. The files
# are separate so each content check stays valid on installations that already
# carry an earlier managed drop-in.
reconcile_paper_corner_environment() {
  local service="$unit_dir/docich-paper-corner.service"
  local dropin_dir="${service}.d" dest rotation_dest chain_dest
  dest="$dropin_dir/50-docich-paper-ai.conf"
  rotation_dest="$dropin_dir/55-docich-rotation-env.conf"
  chain_dest="$dropin_dir/56-docich-web-search-chain.conf"

  if [[ -L "$service" ]]; then
    [[ "$(readlink "$service")" == "/dev/null" ]] && return 0
    fail "unexpected dedicated PAPER service symlink; refusing to reconcile" 42
  fi
  [[ -e "$service" ]] || return 0
  [[ -f "$service" ]] || fail "dedicated PAPER service is not a regular file" 42
  [[ ! -L "$dropin_dir" && ! -L "$dest" && ! -L "$rotation_dest" && ! -L "$chain_dest" ]] || \
    fail "unexpected PAPER drop-in symlink; refusing to reconcile" 42
  [[ ! -e "$dropin_dir" || -d "$dropin_dir" ]] || \
    fail "PAPER drop-in directory is not a directory" 42
  [[ ! -e "$dest" || -f "$dest" ]] || \
    fail "PAPER drop-in is not a regular file" 42
  [[ ! -e "$rotation_dest" || -f "$rotation_dest" ]] || \
    fail "PAPER drop-in is not a regular file" 42
  [[ ! -e "$chain_dest" || -f "$chain_dest" ]] || \
    fail "PAPER drop-in is not a regular file" 42

  mkdir -p "$dropin_dir"
  place_managed_paper_dropin "$dropin_dir" "$dest" paper-ai \
    '[Service]' 'EnvironmentFile=-%h/.config/docich/paper-ai.env'
  place_managed_paper_dropin "$dropin_dir" "$rotation_dest" paper-rotation-env \
    '[Service]' 'Environment=DOCICH_NEW_CORNER_ENABLED=1'
  place_managed_paper_dropin "$dropin_dir" "$chain_dest" paper-search-chain \
    '[Service]' 'Environment=DOCICH_REPLY_WEB_SEARCH_BACKENDS=primary,arxiv,wikipedia'
}

verify_timer_enabled_active() {
  local timer="$1"
  systemctl --user is-enabled --quiet "$timer" || fail "corner rotation timer is not enabled: $timer" 25
  systemctl --user is-active --quiet "$timer" || fail "corner rotation timer is not active: $timer" 25
}

verify_alias_resolution() {
  local name="$1" expected="$2" info id names
  info="$(systemctl --user show -p Id -p Names "$name" 2>/dev/null)" || \
    fail "could not query the legacy unit: $name" 38
  id="$(printf '%s\n' "$info" | sed -n 's/^Id=//p')"
  names="$(printf '%s\n' "$info" | sed -n 's/^Names=//p')"
  if [[ "$id" != "$expected" && " $names " != *" $expected "* ]]; then
    fail "legacy name did not resolve to the canonical unit: $name -> ${id:-unknown}" 38
  fi
}

mkdir -p "$unit_dir"
reconcile_paper_corner_environment

legacy_aliases=0
if [[ -L "$unit_dir/$legacy_service" || -L "$unit_dir/$legacy_timer" ]]; then
  [[ -L "$unit_dir/$legacy_service" && -L "$unit_dir/$legacy_timer" ]] || \
    fail "inconsistent legacy alias state; refusing to reconcile" 23
  legacy_aliases=1
fi

if (( legacy_aliases )); then
  [[ "$(readlink "$unit_dir/$legacy_service")" == "$canonical_service" ]] || \
    fail "unexpected legacy service alias target" 23
  [[ "$(readlink "$unit_dir/$legacy_timer")" == "$canonical_timer" ]] || \
    fail "unexpected legacy timer alias target" 23
  install_regular_unit "$canonical_service"
  install_regular_unit "$canonical_timer"
  systemctl --user daemon-reload
  [[ ! -e "$unit_dir/timers.target.wants/$legacy_timer" && ! -L "$unit_dir/timers.target.wants/$legacy_timer" ]] || \
    fail "legacy timer is independently enabled" 37
  systemctl --user enable --now "$canonical_timer"
  verify_timer_enabled_active "$canonical_timer"
  verify_alias_resolution "$legacy_timer" "$canonical_timer"
  verify_alias_resolution "$legacy_service" "$canonical_service"
  printf 'enabled canonical corner rotation timer: %s\n' "$canonical_timer"
  exit 0
fi

if [[ -e "$migration_epoch" || -L "$migration_epoch" ]]; then
  [[ -f "$migration_epoch" && ! -L "$migration_epoch" ]] || \
    fail "migration epoch must be a reviewed regular file: $migration_epoch" 41
  [[ -f "$migration_helper" && ! -L "$migration_helper" ]] || \
    fail "migration helper must be a reviewed regular file: $migration_helper" 41
  bash "$migration_helper"
  install_regular_unit "$canonical_service"
  install_regular_unit "$canonical_timer"
  systemctl --user daemon-reload
  [[ ! -e "$unit_dir/timers.target.wants/$legacy_timer" && ! -L "$unit_dir/timers.target.wants/$legacy_timer" ]] || \
    fail "legacy timer is independently enabled" 37
  systemctl --user enable --now "$canonical_timer"
  verify_timer_enabled_active "$canonical_timer"
  verify_alias_resolution "$legacy_timer" "$canonical_timer"
  verify_alias_resolution "$legacy_service" "$canonical_service"
  printf 'enabled canonical corner rotation timer: %s\n' "$canonical_timer"
  exit 0
fi

# Stage 1: reconcile only the legacy regular units (current production state).
for name in "$legacy_service" "$legacy_timer"; do
  install_regular_unit "$name"
done
systemctl --user daemon-reload
systemctl --user enable --now "$legacy_timer"
verify_timer_enabled_active "$legacy_timer"
printf 'enabled legacy corner rotation timer: %s\n' "$legacy_timer"
