#!/usr/bin/env python3
"""docich#33 timeout probe: hang forever so the runner's time limit must kill it."""
import time

while True:
    time.sleep(3600)
