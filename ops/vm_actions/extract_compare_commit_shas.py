#!/usr/bin/env python3
"""Print bounded, verified commit SHAs from a GitHub comparison JSON."""
import json
import re
import sys
from pathlib import Path

SHA_RE = re.compile(r'[0-9a-f]{40}\Z')


def main(argv):
    if len(argv) != 2:
        return 2
    try:
        path = Path(argv[1])
        if path.stat().st_size > 8 * 1024 * 1024:
            return 2
        data = json.loads(path.read_text(encoding='utf-8'))
        commits = data.get('commits') if isinstance(data, dict) else None
        total = data.get('total_commits') if isinstance(data, dict) else None
        if (not isinstance(commits, list) or len(commits) > 50
                or not isinstance(total, int) or isinstance(total, bool)
                or total != len(commits)):
            return 2
        shas = []
        for item in commits:
            sha = item.get('sha') if isinstance(item, dict) else ''
            if not isinstance(sha, str) or not SHA_RE.fullmatch(sha):
                return 2
            shas.append(sha)
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return 2
    for sha in shas:
        print(sha)
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv))
