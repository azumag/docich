#!/usr/bin/env python3
"""Classify a verified GitHub comparison without executing candidate code."""
import json
import re
import sys
from pathlib import Path

BGM_ONLY = frozenset({'bgm_worker.sh', 'tests/test_bgm_worker.py'})


def classify(data, before, after):
    if not all(re.fullmatch(r'[0-9a-f]{40}', sha) for sha in (before, after)):
        raise ValueError('invalid revisions')
    if not isinstance(data, dict):
        raise ValueError('comparison body is not an object')
    base_commit = data.get('base_commit')
    if not isinstance(base_commit, dict) or base_commit.get('sha') != before:
        raise ValueError('comparison base is unverified')
    status = data.get('status')
    behind_by = data.get('behind_by')
    ahead_by = data.get('ahead_by')
    if status not in ('ahead', 'diverged', 'behind'):
        raise ValueError('comparison status is unknown')
    if not isinstance(behind_by, int) or isinstance(behind_by, bool) or behind_by < 0:
        raise ValueError('comparison behind_by is invalid')
    if not isinstance(ahead_by, int) or isinstance(ahead_by, bool) or ahead_by < 0:
        raise ValueError('comparison ahead_by is invalid')
    if status == 'ahead' and ahead_by == 0:
        raise ValueError('comparison ahead_by is invalid')
    commits = data.get('commits')
    if not isinstance(commits, list):
        raise ValueError('comparison commits are unavailable')
    if status == 'behind':
        # A rollback carries no commits of its own. The merge base is the
        # rolled-back head, so it must match ``after`` before the answer is
        # trusted.
        merge_base = data.get('merge_base_commit')
        if (ahead_by != 0 or behind_by <= 0 or commits
                or not isinstance(merge_base, dict) or merge_base.get('sha') != after):
            raise ValueError('comparison head is unverified')
        return 'other'
    # docich#6106: verify the head BEFORE deciding the scope. A diverged or
    # truncated answer must still point at the commit we are deploying;
    # otherwise the file list belongs to some other comparison.
    if not commits or not isinstance(commits[-1], dict) or commits[-1].get('sha') != after:
        raise ValueError('comparison head is unverified')
    if status == 'diverged' or behind_by != 0:
        # docich#6099: the previous gitlink can point at a commit that main
        # no longer contains (a PR-branch commit recorded instead of the
        # squashed main commit), so the jump reads as diverged. That says
        # nothing about the file scope, so the conservative answer is a
        # restart, never a skip.
        return 'other'
    files = data.get('files')
    if not isinstance(files, list) or not files:
        raise ValueError('comparison file list unavailable')
    if not all(isinstance(item, dict) for item in files):
        raise ValueError('comparison file list is malformed')
    # GitHub caps this list at 300. Only a nonempty list of at most two exact
    # paths can opt out, so a truncated list can never suppress a restart.
    if len(files) <= len(BGM_ONLY) and all(
        item.get('filename') in BGM_ONLY
        and item.get('status') == 'modified'
        and 'previous_filename' not in item for item in files
    ):
        return 'bgm-only'
    return 'other'

def main(args):
    try:
        if len(args) != 4:
            return 2
        path = Path(args[1])
        if path.stat().st_size > 8 * 1024 * 1024:
            return 2
        print(classify(json.loads(path.read_text()), args[2], args[3]))
        return 0
    except (OSError, ValueError, TypeError, AttributeError):
        return 2  # No API response/error bodies are published.


if __name__ == '__main__':
    raise SystemExit(main(sys.argv))
