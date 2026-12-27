#!/usr/bin/env python3
"""docich#33 crash probe: exit non-zero so the runner reports the failure."""
import sys

print("crash probe diagnostic output that must not be forwarded", file=sys.stderr)
sys.exit(7)
