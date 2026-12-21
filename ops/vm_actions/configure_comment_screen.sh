#!/usr/bin/env bash
# Fixed owner-only operation (piped to the VM gateway's exec forced command).
# No caller input reaches this script; only fixed reviewed settings are written.
set -euo pipefail
cd /home/ubuntu/docich
action="${COMMENT_SCREEN_ACTION:-enable}"
image_agent="${COMMENT_SCREEN_IMAGE_AGENT:-opencode-go-api:muse-ember-1.1}"
if [ "$action" = "disable" ]; then
	exec python3 ops/vm_actions/configure_comment_screen.py --disable
fi
exec python3 ops/vm_actions/configure_comment_screen.py --image-agent "$image_agent"
