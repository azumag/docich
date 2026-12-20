#!/usr/bin/env bash
set -euo pipefail

# Reviewed, fixed-shape installer for the broadcast audio path cgroup v2 CPU
# weights (2026-12-21). No caller-controlled paths or values: every weight is
# fixed below, and every write is verified by readback.
#
# Background: nice values only order tasks within one leaf cgroup. Cross-cgroup
# CPU distribution is governed solely by the hierarchy of cpu.weight. The
# production VM showed RetroArch starved to half its CPU demand under full
# saturation despite nice -10; raising its tmux scope weight to 1000 restored
# full demand satisfaction in a controlled experiment.
#
# What this installs:
#   1. systemd drop-ins (root-owned):
#      - soren-runtime.service   CPUWeight=20   (AI burst source: yield to everything)
#      - docich-stream.service   CPUWeight=1000 (broadcast encoder ffmpeg)
#      - user@<uid>.service      CPUWeight=1000 (user manager wins over SSH sessions)
#   2. the audio_priority keeper (priority.py + unit) updated to also raise the
#      RetroArch tmux-spawn scope cpu.weight, following scope regeneration.
#
# Revert: systemctl disable --now docich-audio-priority.service and remove the
# three drop-in files, then systemctl daemon-reload.

if [[ ${EUID:-$(id -u)} -ne 0 ]]; then
  echo "run with sudo/root" >&2
  exit 1
fi
if [[ $# -ne 0 ]]; then
  echo "usage: $0" >&2
  exit 2
fi

root=/home/ubuntu/docich
user=ubuntu

[[ -d "$root/.git" || -f "$root/.git" ]]
[[ "$(git -C "$root" rev-parse --is-inside-work-tree 2>/dev/null)" == true ]]
id "$user" >/dev/null 2>&1
command -v systemctl >/dev/null

uid="$(id -u "$user")"
group="$(id -gn "$user")"

[[ -f "$root/ops/audio_priority/priority.py" ]]
[[ -f "$root/ops/audio_priority/docich-audio-priority.service" ]]

# --- 1. systemd drop-ins with fixed weights (inline, no parameters) ---

install -d -o root -g root -m 0755 /etc/systemd/system/soren-runtime.service.d
tmp="$(mktemp)"
printf '[Service]\nCPUWeight=20\n' >"$tmp"
install -o root -g root -m 0644 "$tmp" /etc/systemd/system/soren-runtime.service.d/cpu-weight.conf
rm -f "$tmp"
grep -Fxq "CPUWeight=20" /etc/systemd/system/soren-runtime.service.d/cpu-weight.conf

install -d -o root -g root -m 0755 /etc/systemd/system/docich-stream.service.d
tmp="$(mktemp)"
printf '[Service]\nCPUWeight=1000\n' >"$tmp"
install -o root -g root -m 0644 "$tmp" /etc/systemd/system/docich-stream.service.d/cpu-weight.conf
rm -f "$tmp"
grep -Fxq "CPUWeight=1000" /etc/systemd/system/docich-stream.service.d/cpu-weight.conf

install -d -o root -g root -m 0755 "/etc/systemd/system/user@${uid}.service.d"
tmp="$(mktemp)"
printf '[Service]\nCPUWeight=1000\n' >"$tmp"
install -o root -g root -m 0644 "$tmp" "/etc/systemd/system/user@${uid}.service.d/cpu-weight.conf"
rm -f "$tmp"
grep -Fxq "CPUWeight=1000" "/etc/systemd/system/user@${uid}.service.d/cpu-weight.conf"

# --- 2. audio_priority keeper (root-owned copy) ---

install -d -m 0755 -o root -g root /usr/local/libexec/azumag-vm-ops /usr/local/libexec/azumag-vm-ops/audio_priority
install -m 0755 -o root -g root "$root/ops/audio_priority/priority.py" /usr/local/libexec/azumag-vm-ops/audio_priority/priority.py
install -m 0644 -o root -g root "$root/ops/audio_priority/docich-audio-priority.service" /etc/systemd/system/docich-audio-priority.service

systemctl daemon-reload
systemctl enable --now docich-audio-priority.service >/dev/null 2>&1 || true
systemctl restart docich-audio-priority.service

# --- verification (readback only; any mismatch aborts) ---

[[ "$(systemctl show soren-runtime.service -p CPUWeight --value 2>/dev/null)" == "20" ]]
[[ "$(systemctl show docich-stream.service -p CPUWeight --value 2>/dev/null)" == "1000" ]]
[[ "$(systemctl show user@${uid}.service -p CPUWeight --value 2>/dev/null)" == "1000" ]]

systemctl is-active --quiet docich-audio-priority.service

props="$(systemctl show docich-audio-priority.service -p FragmentPath -p User)"
grep -Fxq 'FragmentPath=/etc/systemd/system/docich-audio-priority.service' <<<"$props"
grep -Fxq "User=$user" <<<"$props"

# The keeper must not be blocked from the delegated cgroup writes it exists for.
if systemctl show docich-audio-priority.service -p ProtectControlGroups --value 2>/dev/null | grep -Fxq yes; then
  echo "docich-audio-priority still has ProtectControlGroups=yes; cgroup weight writes would fail" >&2
  exit 1
fi

# Dry-run must exercise without warnings-as-errors (exit 0) on the live system.
sudo -u "$user" /usr/bin/python3 /usr/local/libexec/azumag-vm-ops/audio_priority/priority.py --once --dry-run >/dev/null

echo "audio cpu.weight drop-ins and keeper installed: soren-runtime=20 docich-stream=1000 user@${uid}=1000, keeper active."
