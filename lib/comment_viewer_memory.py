#!/usr/bin/env python3
"""Compatibility executable for the canonical per-viewer comment memory CLI."""
from __future__ import annotations

import os
from pathlib import Path
import sys

TARGET = Path(__file__).resolve().parents[1] / "src" / "docich" / "comment" / "viewer_memory.py"

if __name__ == "__main__":
    os.execv(sys.executable, [sys.executable, str(TARGET), *sys.argv[1:]])
