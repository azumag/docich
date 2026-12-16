#!/usr/bin/env bash
set -euo pipefail

# Fixed owner-only wrapper for the reviewed T3/Devin agent state retention.
# The Python helper only touches the fixed log/scratch/version roots and the
# fixed /root/.debug cache; SQLite state DBs and secrets are never touched.
root="/home/ubuntu/docich"
apply="${APPLY:-0}"
case "${1:-}" in
  --scheduled) apply=1 ;;
  "") ;;
  *) exit 2 ;;
esac
[[ -f "$root/ops/vm_actions/agent_state_reclaim.py" && ! -L "$root/ops/vm_actions/agent_state_reclaim.py" ]] || exit 2
export HOME="/home/ubuntu"
if [[ "$apply" == "1" ]]; then
  exec python3 "$root/ops/vm_actions/agent_state_reclaim.py" --apply
fi
exec python3 "$root/ops/vm_actions/agent_state_reclaim.py"
