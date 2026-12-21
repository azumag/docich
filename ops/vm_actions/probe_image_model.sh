#!/usr/bin/env bash
# Fixed owner-only probe operation (piped to the VM gateway's exec forced
# command). No caller input reaches this script; it writes only fixed metadata
# to the private state file read by the read-only diagnostics projection.
set -euo pipefail
cd /home/ubuntu/docich
exec python3 ops/vm_actions/probe_image_model.py
