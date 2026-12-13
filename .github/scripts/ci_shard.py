"""Deterministic file-level CI shards for pytest.

Preferred CI usage is pre-collection splitting, so every runner collects only the
files it will execute:

    python3 .github/scripts/ci_shard.py files --shard 1/6 tests/test_a.py tests/test_b.py

Directory targets expand to their ``test_*.py`` files recursively. Files are packed
largest first onto the lightest shard (longest-processing-time rule), weighted by
file size with measured-cost overrides from ``.github/ci_shard_weights.tsv``;
ties are path-ordered. One file is never split across shards.

The pytest plugin below remains available for manual/local use:

    CI_SHARD=1/2 PYTHONPATH=.github/scripts python3 -m pytest -p ci_shard tests/ ...

Without ``CI_SHARD`` the plugin does nothing. The plugin necessarily deselects after
collection; CI should use the CLI above to avoid that redundant collection cost.
"""
from __future__ import annotations

import argparse
import os
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENV = 'CI_SHARD'


def parse_shard(spec: str) -> tuple[int, int]:
    """Return ``(index, count)`` for ``"index/count"`` with ``1 <= index <= count``."""
    try:
        index_text, count_text = spec.split('/')
        index, count = int(index_text), int(count_text)
    except ValueError:
        raise ValueError(f'{ENV} must look like "1/2", got {spec!r}') from None
    if not 1 <= index <= count:
        raise ValueError(f'{ENV} index must be within 1..{count}, got {spec!r}')
    return index, count


def assign(weights: dict[str, int], count: int) -> dict[str, int]:
    """Map every file to a 1-based shard so that the shard weights are close."""
    load = [0] * count
    owner: dict[str, int] = {}
    for path in sorted(weights, key=lambda name: (-weights[name], name)):
        lightest = min(range(count), key=lambda shard: (load[shard], shard))
        owner[path] = lightest + 1
        load[lightest] += weights[path]
    return owner


def file_of(nodeid: str) -> str:
    return nodeid.split('::', 1)[0]


def expand_targets(targets: list[str], root: Path = ROOT,
                   exclude: set[str] | None = None) -> list[str]:
    """Expand pytest file/directory arguments to a deterministic file list."""
    excluded = exclude or set()
    files: set[str] = set()
    for target in targets:
        path = Path(target)
        if not path.is_absolute():
            path = root / path
        if path.is_dir():
            candidates = sorted(path.rglob('test_*.py'))
        elif path.is_file():
            candidates = [path]
        else:
            raise FileNotFoundError(f'pytest target does not exist: {target}')
        for candidate in candidates:
            try:
                relative = candidate.relative_to(root).as_posix()
            except ValueError:
                relative = candidate.as_posix()
            if relative not in excluded:
                files.add(relative)
    return sorted(files)


def load_weight_overrides(root: Path = ROOT) -> dict[str, int]:
    """Load measured-cost overrides, failing loudly when the table is malformed."""
    table = root / '.github/ci_shard_weights.tsv'
    if not table.is_file():
        return {}
    overrides: dict[str, int] = {}
    for lineno, raw in enumerate(table.read_text().splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith('#') or line == 'path\tweight':
            continue
        parts = line.split('\t')
        if len(parts) != 2:
            raise ValueError(f'{table}:{lineno}: expected "path<TAB>weight"')
        path, weight_text = parts
        if path.startswith('/') or '..' in Path(path).parts:
            raise ValueError(f'{table}:{lineno}: weight path must stay inside the repository: {path}')
        if path in overrides:
            raise ValueError(f'{table}:{lineno}: duplicate weight path: {path}')
        try:
            weight = int(weight_text)
        except ValueError:
            raise ValueError(f'{table}:{lineno}: weight is not an integer: {weight_text}') from None
        if weight <= 0:
            raise ValueError(f'{table}:{lineno}: weight must be positive: {weight}')
        overrides[path] = weight
    return overrides


def weights_by_size(files: list[str], root: Path = ROOT,
                    overrides: dict[str, int] | None = None) -> dict[str, int]:
    """Deterministic file weights, using measured costs for known slow outliers."""
    if overrides is None:
        overrides = load_weight_overrides(root)
    return {
        relative: max(1, (root / relative).stat().st_size, overrides.get(relative, 0))
        for relative in files
    }


def shard_files(targets: list[str], spec: str, root: Path = ROOT,
                exclude: set[str] | None = None) -> list[str]:
    """Files assigned to ``spec`` without collecting any unassigned tests."""
    index, count = parse_shard(spec)
    files = expand_targets(targets, root, exclude)
    owner = assign(weights_by_size(files, root), count)
    return sorted(path for path in files if owner[path] == index)


def pytest_collection_modifyitems(config, items):
    spec = os.environ.get(ENV)
    if not spec:
        return
    index, count = parse_shard(spec)
    owner = assign(dict(Counter(file_of(item.nodeid) for item in items)), count)
    kept = [item for item in items if owner[file_of(item.nodeid)] == index]
    dropped = [item for item in items if owner[file_of(item.nodeid)] != index]
    if dropped:
        config.hook.pytest_deselected(items=dropped)
    items[:] = kept


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest='command', required=True)
    files_parser = commands.add_parser('files')
    files_parser.add_argument('--shard', required=True, help='index/count, for example 1/6')
    files_parser.add_argument('--exclude', action='append', default=[],
                              help='repo-relative test file to leave out of every shard')
    files_parser.add_argument('targets', nargs='+', help='pytest files or directories')
    args = parser.parse_args(argv)
    if args.command == 'files':
        print('\n'.join(shard_files(args.targets, args.shard, exclude=set(args.exclude))))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
