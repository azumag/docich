#!/usr/bin/env python3
"""docich#33 output-limit probe: emit far more stdout than the cap allows."""
import sys

chunk = "x" * 4096 + "\n"
for _ in range(64):
    sys.stdout.write(chunk)
    sys.stdout.flush()
