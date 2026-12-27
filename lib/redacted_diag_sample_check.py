#!/usr/bin/env python3
"""docich#33 positive-path sample diagnostic: scan a log tail for errors.

Reads the broker-fetched evidence copies from DIAG_INPUT_DIR (the only input
the sandbox contract allows) and emits the schema-valid findings array on
stdout: exactly {finding, evidence_ref, confidence, recommended_action}
objects, with evidence_ref pointing only at evidence actually fetched.
Stdlib only.
"""
import json
import os
import sys
from pathlib import Path


def main() -> int:
    input_dir = Path(os.environ.get("DIAG_INPUT_DIR", ""))
    findings = []
    for evidence in sorted(input_dir.glob("*.json")):
        try:
            data = json.loads(evidence.read_text(encoding="utf-8"))
        except Exception:
            continue
        ref = data.get("evidence_ref", evidence.stem)
        content = data.get("content")
        lines = content if isinstance(content, list) else []
        errors = [str(line) for line in lines if "ERROR" in str(line)]
        if errors:
            findings.append({
                "finding": f"{len(errors)} error line(s) in {ref}: {errors[0][:120]}",
                "evidence_ref": ref,
                "confidence": "medium",
                "recommended_action": "inspect the worker log around the error lines",
            })
        else:
            findings.append({
                "finding": f"no error lines in {ref}",
                "evidence_ref": ref,
                "confidence": "low",
                "recommended_action": "no action needed",
            })
    if not findings:
        # The schema requires at least one finding; no evidence means there is
        # nothing schema-valid to say, which is a script-level failure.
        print("no evidence files found in input dir", file=sys.stderr)
        return 1
    print(json.dumps(findings))
    return 0


if __name__ == "__main__":
    sys.exit(main())
