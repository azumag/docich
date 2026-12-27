"""Run the node-side TwiCa legacy-owner contract when Node is available."""

from pathlib import Path
import os
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_twica_legacy_owner_node_contract():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    result = subprocess.run(
        [node, "--test", "tests/test_twica_legacy_owner_node.cjs"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
        env={key: value for key, value in os.environ.items() if key not in {"TMPDIR", "TEMP", "TMP"}},
    )
    assert result.returncode == 0, result.stdout + result.stderr
