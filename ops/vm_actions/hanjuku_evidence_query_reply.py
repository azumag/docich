#!/usr/bin/env python3
"""Fixed Issue result metadata only; never includes evidence or transport output."""
from __future__ import annotations

import json
import os
import re
import sys

BASE = "https://github.com/azumag/docich"
FIXED_REJECTION_REASONS = {
    "archive_too_large",
    "canonical_unverified",
    "checkout_source_unavailable",
    "ciphertext_too_large",
    "crypto_failed",
    "crypto_unavailable",
    "duplicate_json_key",
    "evidence_source_invalid",
    "evidence_source_unavailable",
    "file_too_large",
    "frame_count_limit",
    "frame_scan_limit",
    "gateway_contract_incompatible",
    "gateway_contract_invalid",
    "gateway_contract_version_invalid",
    "installed_source_mismatch",
    "installed_source_too_large",
    "invalid_command",
    "invalid_configuration",
    "invalid_frame",
    "invalid_identity",
    "invalid_json",
    "invalid_recipient",
    "invalid_record",
    "invalid_request",
    "invalid_runtime_id",
    "invalid_terminal",
    "json_too_deep",
    "line_too_large",
    "nonfinite_json",
    "not_completed",
    "operation_rejected",
    "output_directory_not_private",
    "production_unverified",
    "query_budget_exceeded",
    "query_too_large",
    "record_count_limit",
    "record_identity_mismatch",
    "required_file_missing",
    "runtime_active",
    "runtime_scan_limit",
    "snapshot_budget_exceeded",
    "source_changed",
    "switch_busy",
    "uncalibrated_frame_format",
    "unexpected_png_chunk",
    "unexpected_png_filter",
    "unsafe_file",
    "unsafe_lock",
    "untrusted_installation",
}

def reply(env):
    def checked(key, pattern):
        value = env.get(key, "")
        if not isinstance(value, str) or not re.fullmatch(pattern, value):
            raise ValueError("invalid_reply_metadata")
        return value

    comment = checked("SOURCE_COMMENT_ID", r"[1-9][0-9]{0,19}")
    run = checked("RUN_ID", r"[1-9][0-9]{0,19}")
    attempt = checked("RUN_ATTEMPT", r"[1-9][0-9]{0,3}")
    sha = checked("RUN_SHA", r"[0-9a-f]{40}")
    mode = checked("QUERY_MODE", r"list|export")
    runtime = env.get("RUNTIME_ID", "")
    if mode == "export":
        runtime = checked("RUNTIME_ID", r"g[1-9][0-9]{0,17}-[0-9a-f]{8}")
    elif runtime != "":
        raise ValueError("invalid_reply_metadata")
    outcome = checked("UPLOAD_OUTCOME", r"success|failure|cancelled|skipped")
    rejection = env.get("REJECTION_REASON", "")
    if rejection and rejection not in FIXED_REJECTION_REASONS:
        raise ValueError("invalid_reply_metadata")
    lines = [f"Hanjuku evidence {mode}: {'success' if outcome == 'success' else 'not available'}",
             f"Request: {BASE}/issues/1339#issuecomment-{comment}",
             f"Run: {BASE}/actions/runs/{run}/attempts/{attempt}",
             f"SHA: `{sha}`"]
    if runtime:
        lines.append(f"Runtime: `{runtime}`")
    if outcome == "success":
        artifact = checked("ARTIFACT_ID", r"[1-9][0-9]{0,19}")
        digest = checked("ARTIFACT_DIGEST", r"[0-9a-f]{64}")
        lines += [f"Artifact ID: `{artifact}` (retention: 1 day)",
                  f"Artifact SHA-256: `{digest}`"]
    else:
        # Never turn stderr/source data into a public explanation. The reason
        # is a fixed EvidenceError code selected by the workflow, not stderr.
        lines.append("No result artifact was published. See the run status.")
        if rejection:
            lines.append(f"Fixed rejection reason: `{rejection}`")
    return {"body": "\n\n".join(lines)}


def main():
    try:
        print(json.dumps(reply(os.environ), ensure_ascii=False))
    except ValueError:
        print("Hanjuku result metadata rejected", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
