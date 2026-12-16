#!/usr/bin/env python3
"""Classify whether a Soren comparison can activate chat/comment workers.

The workflow executes the reviewed restart helper; this module only inspects
verified GitHub comparison JSON and fixed path classes.  It never publishes
file names or API payloads.
"""
import fnmatch
import json
import re
import sys
from pathlib import Path

SHA_RE = re.compile(r'[0-9a-f]{40}\Z')

# Runtime files whose replacement is not active in the resident Twitch/Kick
# workers until those workers are replaced.  Tests and docs are deliberately
# absent: restarting on them would only add broadcast noise.
CHAT_RUNTIME_EXACT = frozenset({
    'core/config.sh', 'eloop_lib.sh',
    'workers/chat_worker.sh', 'workers/kick_worker.sh',
    'twitch_chat.sh', 'twitch_chat_daemon.sh',
    'kick_chat.sh', 'kick_chat_daemon.mjs',
    'broadcast/comment.sh', 'broadcast/comment_lib.sh',
    'broadcast/comment_runtime_policy.sh', 'broadcast/comment_quality.sh',
    'broadcast/comment_screen_context.sh',
    'lib/outbound_queue.sh', 'lib/chat_clip_queue.sh', 'lib/poll_wait.sh',
})
CHAT_RUNTIME_PREFIXES = (
    'lib/comment_', 'prompts/comment_', 'lib/twitch_', 'lib/kick_',
    'lib/ai_generate', 'lib/ai_common', 'lib/outbound_queue_',
)
CHAT_RUNTIME_TOP_LEVEL_GLOBS = ('twitch_chat*', 'kick_chat*')


def _top_level(path: str) -> bool:
    return '/' not in path


def is_chat_runtime_path(path) -> bool:
    if not isinstance(path, str) or not path or path.startswith('/') or '\\' in path or '\0' in path:
        return False
    if path in CHAT_RUNTIME_EXACT or path.startswith(CHAT_RUNTIME_PREFIXES):
        return True
    return _top_level(path) and any(fnmatch.fnmatchcase(path, pat) for pat in CHAT_RUNTIME_TOP_LEVEL_GLOBS)


def _valid_sha(value) -> bool:
    return isinstance(value, str) and bool(SHA_RE.fullmatch(value))


def verify_comparison(data, before, after):
    """Return (files, commits) after proving the comparison endpoints.

    Raises ValueError when the response cannot be trusted to describe exactly
    before..after.  The validation mirrors the existing radio restart helper,
    but keeps the verified file and commit identifiers for this narrower use.
    """
    if not all(_valid_sha(sha) for sha in (before, after)):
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
        merge_base = data.get('merge_base_commit')
        if (ahead_by != 0 or behind_by <= 0 or commits
                or not isinstance(merge_base, dict) or merge_base.get('sha') != after):
            raise ValueError('comparison head is unverified')
    elif not commits or not isinstance(commits[-1], dict) or commits[-1].get('sha') != after:
        raise ValueError('comparison head is unverified')
    files = data.get('files')
    if not isinstance(files, list) or not files or not all(isinstance(item, dict) for item in files):
        raise ValueError('comparison file list unavailable')
    commit_shas = []
    for item in commits:
        if not isinstance(item, dict) or not _valid_sha(item.get('sha')):
            raise ValueError('comparison commit is malformed')
        commit_shas.append(item['sha'])
    total_commits = data.get('total_commits')
    if (not isinstance(total_commits, int) or isinstance(total_commits, bool)
            or total_commits != len(commit_shas)):
        raise ValueError('comparison commit list is incomplete')
    return files, commit_shas, status


def comparison_has_chat_runtime_change(data, before, after):
    files, _commits, _status = verify_comparison(data, before, after)
    # The comparison file array is capped at 300. At the cap an absent chat
    # path may merely be truncated away, so this is not proof of "no change".
    if len(files) >= 300:
        raise ValueError('comparison file list is truncated')
    return any(is_chat_runtime_path(item.get('filename')) or is_chat_runtime_path(item.get('previous_filename'))
               for item in files)


def _load_gateway_policy():
    """Load only sibling trusted policy constants from the control checkout."""
    import importlib.util
    path = Path(__file__).with_name('gateway.py')
    spec = importlib.util.spec_from_file_location('vmops_chat_activation_gateway', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _valid_detail(detail, sha):
    if not isinstance(detail, dict) or detail.get('sha') != sha:
        raise ValueError('commit detail is unverified')
    files = detail.get('files')
    if not isinstance(files, list) or not files or not all(isinstance(item, dict) for item in files):
        raise ValueError('commit detail file list unavailable')
    # GitHub caps this array at 300.  At the cap truncation is indistinguishable
    # from an exact 300-file commit, so the co-change proof is unavailable.
    if len(files) >= 300:
        raise ValueError('commit detail file list is truncated')
    return files


def deferred_runtime_projected(data, details, before, after, is_runtime_path, policy=None) -> bool:
    """Whether a deferred/partial projection provably included a runtime file.

    This mirrors the gateway's co-change hold using one verified commit-detail
    response per compared commit.  It is deliberately strict: malformed,
    truncated, diverged or rollback-shaped input is not proof of projection.
    """
    _files, commit_shas, status = verify_comparison(data, before, after)
    if status != 'ahead' or len(commit_shas) > 50:
        return False
    if policy is None:
        policy = _load_gateway_policy()
    if not isinstance(details, dict) or set(details) != set(commit_shas):
        raise ValueError('commit detail set is incomplete')

    detail_files = {sha: _valid_detail(details[sha], sha) for sha in commit_shas}
    holds = set()
    for files in detail_files.values():
        if any(policy._is_ab_protected_path(item.get('filename')) for item in files):
            holds.update(
                item.get('filename')
                for item in files
                if not policy._is_ab_protected_path(item.get('filename'))
                and (item.get('filename') not in policy.AB_INDEPENDENT_EVAL_SOURCED
                     or item.get('status') == 'removed')
            )

    for files in detail_files.values():
        for item in files:
            path = item.get('filename')
            if (is_runtime_path(path)
                    and not policy._is_ab_protected_path(path)
                    and path not in holds):
                return True
    return False


def deferred_chat_runtime_projected(data, details, before, after, policy=None) -> bool:
    """Whether a deferred/partial projection provably included a chat runtime file."""
    return deferred_runtime_projected(data, details, before, after, is_chat_runtime_path, policy)


def classify_applied(data, before, after) -> str:
    try:
        if comparison_has_chat_runtime_change(data, before, after):
            return 'restart'
        return 'skip'
    except ValueError:
        # A full projection definitely replaced whatever the comparison meant
        # to describe.  Restarting the two bounded workers is the conservative
        # activation choice; the helper itself never exposes the bad payload.
        return 'restart'


def classify_deferred(data, details, before, after) -> str:
    try:
        return 'restart' if deferred_chat_runtime_projected(data, details, before, after) else 'skip'
    except ValueError:
        return 'unknown'


def _read_json(path: Path):
    if path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError('json too large')
    return json.loads(path.read_text(encoding='utf-8'))


def main(args):
    try:
        if len(args) not in (5, 6):
            return 2
        mode = args[1]
        data = _read_json(Path(args[2]))
        before, after = args[3], args[4]
        if mode == 'applied' and len(args) == 5:
            print(classify_applied(data, before, after))
            return 0
        if mode == 'deferred' and len(args) == 6:
            detail_dir = Path(args[5])
            details = {}
            for path in detail_dir.iterdir():
                if SHA_RE.fullmatch(path.name):
                    details[path.name] = _read_json(path)
            print(classify_deferred(data, details, before, after))
            return 0
        return 2
    except (OSError, ValueError, TypeError, AttributeError, json.JSONDecodeError):
        return 2


if __name__ == '__main__':
    raise SystemExit(main(sys.argv))
