#!/usr/bin/env bash
set -euo pipefail
[[ "$PWD" == "/home/ubuntu/docich" ]]
exec python3 ops/vm_actions/restart_active_hanjuku_agent.py
