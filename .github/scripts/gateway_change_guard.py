#!/usr/bin/env python3
"""Require an explicit label for pull requests touching installed VM gateway files."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

REQUIRED_LABEL = "gateway-install-required"
# Keep in sync with install_vm_gateway.sh and the fixed integrity checks in
# hanjuku_evidence_gateway.py / tsuitate_status_gateway.py. Every file here is
# copied into the root-owned libexec installation; changing one without the
# explicit label almost always means an unrelated PR accidentally drifted the VM.
TARGETS = frozenset({
    "ops/vm_actions/ab_gate_preflight.py",
    "ops/vm_actions/gateway.py",
    "ops/vm_actions/gateway_entry.py",
    "ops/vm_actions/hanjuku_evidence.py",
    "ops/vm_actions/hanjuku_evidence_gateway.py",
    "ops/vm_actions/install_vm_gateway.sh",
    "ops/vm_actions/ops_brief.py",
    "ops/vm_actions/projection_io.py",
    "ops/vm_actions/stage_repair.py",
    "ops/vm_actions/tsuitate_status_gateway.py",
})

FAIL_MESSAGE = (
    "特権シム（gateway.py）の変更には意図の確認が必要です。無関係な変更なら差分を戻し、"
    "意図した変更なら gateway-install-required ラベルを付与してください。契約変更を伴う場合のみ "
    "GATEWAY_CONTRACT_VERSION を上げてください。対象ファイルを変更すると VM 側で管理者経路の "
    "ops/vm_actions/install_vm_gateway.sh 再実行が必要になる場合があります。"
)


def evaluate(changed_files, labels):
    changed = set(changed_files)
    hits = sorted(changed & TARGETS)
    if not hits:
        return 0, "no installed gateway files changed"
    if REQUIRED_LABEL in set(labels):
        return 0, "gateway install label present: " + ",".join(hits)
    return 1, hits


def changed_files(base: str, head: str):
    result = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", f"{base}...{head}"],
        check=True, capture_output=True, text=True,
    )
    return result.stdout.splitlines()


def event_labels(event_path: str):
    event = json.loads(Path(event_path).read_text(encoding="utf-8"))
    pull_request = event.get("pull_request")
    if not isinstance(pull_request, dict):
        raise ValueError("pull_request payload missing")
    labels = pull_request.get("labels", [])
    if not isinstance(labels, list):
        raise ValueError("pull_request labels invalid")
    return {
        item.get("name")
        for item in labels
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--head", required=True)
    parser.add_argument("--event-path", required=True)
    args = parser.parse_args(argv)
    try:
        changed = changed_files(args.base, args.head)
        labels = event_labels(args.event_path)
    except (OSError, ValueError, json.JSONDecodeError, subprocess.SubprocessError) as exc:
        print(f"::error::gateway change guard could not inspect the pull request: {type(exc).__name__}")
        return 2
    code, detail = evaluate(changed, labels)
    if code == 0:
        print(detail)
        return 0
    print(f"::error::{FAIL_MESSAGE}")
    print("changed installed gateway files:")
    for path in detail:
        print(f"- {path}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
