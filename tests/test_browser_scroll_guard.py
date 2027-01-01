"""Static contract for the loopback DevTools browser scroll guard."""

import glob
import os
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "browser" / "prevent_game_key_scroll.mjs"


def _node():
    node = shutil.which("node")
    if node:
        return node
    candidates = sorted(glob.glob(os.path.expanduser("~/.nvm/versions/node/*/bin/node")))
    return candidates[-1] if candidates else None


def test_scroll_guard_script_syntax_and_usage_are_bounded():
    node = _node()
    if node is None:
        pytest.skip("node runtime unavailable")
    check = subprocess.run(
        [node, "--check", str(SCRIPT)], capture_output=True, text=True, timeout=5,
    )
    assert check.returncode == 0
    usage = subprocess.run(
        [node, str(SCRIPT)], capture_output=True, text=True, timeout=5,
    )
    assert usage.returncode == 2
    assert usage.stdout == ""
    assert usage.stderr == ""


def test_scroll_guard_optional_arguments_default_to_disabled():
    node = _node()
    if node is None:
        pytest.skip("node runtime unavailable")
    # Port 1 is normally closed.  The assertion is not about the probe result
    # (always failure here); it proves the two-argument legacy shape passes
    # argument validation instead of exiting 2 through Number(undefined)=NaN.
    probe = subprocess.run(
        [node, str(SCRIPT), "1", "docich-test.invalid"],
        capture_output=True, text=True, timeout=5,
    )
    assert probe.returncode == 1
    assert probe.stdout == ""
    assert probe.stderr == ""


def test_scroll_reset_follows_prevent_game_key_scroll_opt_in():
    text = SCRIPT.read_text()
    assert '  if (PREVENT_GAME_KEY_SCROLL) {\n    window.addEventListener("load", () => window.scrollTo(0, 0), { once: true });' in text
    assert text.count('window.addEventListener("load", () => window.scrollTo(0, 0), { once: true });') == 1
