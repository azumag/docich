#!/usr/bin/env bash
set -uo pipefail

# Fixed owner-only wrapper for the reviewed agent-state and /tmp artifact
# retention.  The Python helpers only touch fixed reviewed roots; SQLite state
# DBs and secrets are never touched.  A partial failure in either helper must
# not suppress the independent cleanup in the other.
root="/home/ubuntu/docich"
apply="${APPLY:-0}"
case "${1:-}" in
  --scheduled) apply=1 ;;
  "") ;;
  *) exit 2 ;;
esac
helpers=(
  "$root/ops/vm_actions/agent_state_reclaim.py"
  "$root/ops/vm_actions/sys_tmp_artifact_reclaim.py"
)
for helper in "${helpers[@]}"; do
  [[ -f "$helper" && ! -L "$helper" ]] || exit 2
done
export HOME="/home/ubuntu"
rc=0
args=()
if [[ "$apply" == "1" ]]; then
  args=(--apply)
fi
for helper in "${helpers[@]}"; do
  python3 "$helper" "${args[@]}" || rc=1
done
exit "$rc"
