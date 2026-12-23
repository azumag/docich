#!/usr/bin/env python3
"""Decide how much of tests/ a pull request has to run.

Usage:
    python3 .github/scripts/ci_test_scope.py decide --base SHA --head SHA
    python3 .github/scripts/ci_test_scope.py targets {full|hanjuku|hanjuku_speedrun} [--include-speedrun]

``decide`` prints ``suite`` plus the boolean ``speedrun``/``node`` outputs on
stdout, ready for ``$GITHUB_OUTPUT``, and the reason on stderr. ``targets``
prints one pytest file/directory argument per line.

About four in five pull requests change Hanjuku and nothing else, and the rest of
the suite cannot see most of those changes. A change gets the Hanjuku suite when

* every changed file is in ``HANJUKU_ONLY``, and
* no changed file is a seam module: a Hanjuku module that code outside Hanjuku
  imports directly, because that code then runs the changed module.

A comment-only change gets the smaller comment suite when every changed file is in
``COMMENT_ONLY``.  That suite covers the comment shell/Python/LLM paths and the
tests that exercise them, without running unrelated game or corner suites.

The normal Hanjuku suite is ``tests/test_hanjuku*.py`` plus tests that import
``docich.hanjuku*`` (AST-based, not a substring search). The generated speedrun
copy is a separate target set: normal Hanjuku-only changes do not collect its
767-file mirror, while speedrun/shared changes opt into it. Retro corner
regressions and Hanjuku prediction contracts still start on these pull requests,
and seam changes plus the nightly run cover the whole suite.

A change that touches none of ``TEST_RELEVANT`` runs no tests. CI still starts on
every pull request, because main requires its ``ci-required`` check and a required
check that never starts blocks the pull request forever.

Whatever cannot be decided, including any error in this script, means ``full``.
"""
from __future__ import annotations

import argparse
import ast
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ci_trigger_paths import path_selected  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = 'src/docich'
HANJUKU_MODULES = [
    f'{PACKAGE}/hanjuku*.py',
    f'{PACKAGE}/hanjuku/**',
    f'{PACKAGE}/hanjuku_speedrun/**',
]
TEST_RELEVANT = [
    '.node-version',
    'src/**/*.py',
    # pytest validates shipped JSON data contracts directly (for example
    # tests/test_tsuitate_brain_notes.py reads tsuitate_brain_changelog.json and
    # rejects summaries over 120 characters, and the webui_resources manifest /
    # defaults pair has sync tests).  #7736 changed only such a JSON file plus
    # workers/ JavaScript, matched nothing in this list, ran no pytest at all,
    # and turned main red.  Every shipped JSON is therefore test-relevant.
    'src/**/*.json',
    'tests/**/*.py',
    'tests/**/*.mjs',
    'lib/**',
    'conftest.py',
    'requirements*.txt',
    'brains/**',
    # tests/ reads the shipped configuration, the launchers and the systemd units
    # directly (config/docich.toml alone is used by dozens of test files), so a
    # change to only those files must not skip the suite.
    'config/**',
    'bin/**',
    'scripts/**',
    'tools/**',
    # The shared broadcast HTML/JS is production UI with its own template and
    # browser contracts; an overlay-only change must not skip the suite.
    'overlays/**/*.mjs',
    'overlays/**/*.html',
    'overlays/**/*.json',
    '.github/workflows/ci.yml',
    '.github/scripts/ci_test_scope.py',
    '.github/scripts/ci_trigger_paths.py',
    '.github/scripts/ci_shard.py',
    '.github/scripts/gateway_change_guard.py',
    '.github/ci_shard_weights.tsv',
]
HANJUKU_ONLY = [
    *HANJUKU_MODULES,
    'tests/test_hanjuku*.py',
    'tests/fixtures/hanjuku/**',
    'brains/hanjuku/**',
    'config/games/hanjuku-hero.toml',
    # The speedrun copy is a generated Hanjuku copy, so its own source, brain,
    # generated game config, tests and generator stay on the Hanjuku suite.
    'brains/hanjuku_speedrun/**',
    'config/games/hanjuku-speedrun.toml',
    'tests/hanjuku_speedrun/**',
    'tools/hanjuku_speedrun_fork.py',
    'tests/test_hanjuku_speedrun_fork.py',
    'tests/test_hanjuku_family.py',
    # PR2 split-timer records: the suite name carries the corner, not the
    # generated package, so keep it on the Hanjuku-only path explicitly.
    'tests/test_speedrun*.py',
    'tests/test_speedrun*.mjs',
    'tests/test_webui_hanjuku_speedrun.py',
    'tests/test_comment_game_profile_speedrun.py',
    'tests/test_game_switch_speedrun_retiring.py',
    'docs/**',
    # Hanjuku pull requests add their chart version to this file's allow-list.
    # Its own tests run in vm-operations-ci and hanjuku-predictions-ci.
    'ops/vm_actions/collect_diagnostics.py',
    'ops/vm_actions/tests/test_collect_diagnostics.py',
    'ops/vm_actions/tests/test_hanjuku*.py',
]
COMMENT_ONLY = [
    'src/docich/comment/**',
    'scripts/comment/**',
    'scripts/radio/direct_generate.sh',
    'tests/test_comment*.py',
    'tests/test_pr15_comment_migration.py',
    'tests/test_direct_shell_migration.py',
    'tests/test_direct_generate_cli.py',
    'tests/test_model_output_guard.py',
    'tests/test_viewer_chat_ack_identity.py',
    'tests/test_broadcast_baseline.py',
    'tests/test_ai_generate.py',
    'tests/test_soren_comment_classifier_delegation.py',
    'tests/test_webui_comment_gen_detail.py',
    'tests/fixtures/comment*.json',
    'docs/**',
]
COMMENT_TEST_PATTERNS = [
    'tests/test_comment*.py',
    'tests/test_pr15_comment_migration.py',
    'tests/test_direct_shell_migration.py',
    'tests/test_direct_generate_cli.py',
    'tests/test_model_output_guard.py',
    'tests/test_viewer_chat_ack_identity.py',
    'tests/test_broadcast_baseline.py',
    'tests/test_ai_generate.py',
    'tests/test_soren_comment_classifier_delegation.py',
    'tests/test_webui_comment_gen_detail.py',
]
COMMENT_TEST_TEXT_MARKERS = (
    'docich.comment',
    'scripts/comment',
    'comment_runtime_policy',
    'comment_screen',
    'comment_semantic_quality',
    'direct_generate.sh',
)
# Paths owned by the generated speedrun copy.  Changing only these selects the
# much smaller speedrun target set; touching the shared family/manual-cancel
# modules selects both normal and speedrun tests because both copies use them.
SPEEDRUN_EXCLUSIVE_PATHS = [
    'src/docich/hanjuku_speedrun/**',
    'brains/hanjuku_speedrun/**',
    'config/games/hanjuku-speedrun.toml',
    'tests/hanjuku_speedrun/**',
    'tools/hanjuku_speedrun_fork.py',
    'tests/test_hanjuku_speedrun*.py',
    'tests/test_speedrun*.py',
    'tests/test_speedrun*.mjs',
    'tests/test_webui_hanjuku_speedrun.py',
    'tests/test_comment_game_profile_speedrun.py',
    'tests/test_game_switch_speedrun_retiring.py',
]
SPEEDRUN_SHARED_PATHS = [
    'src/docich/hanjuku_manual_cancel.py',
    'src/docich/hanjuku_family.py',
    'tests/test_hanjuku_family.py',
]
# Root tests that cover the speedrun corner without necessarily importing the
# generated package statically (some load it through importlib or CLI seams).
SPEEDRUN_TEST_PATTERNS = [
    'tests/hanjuku_speedrun/**/test_*.py',
    'tests/test_speedrun*.py',
    'tests/test_hanjuku_speedrun*.py',
    'tests/test_hanjuku_family.py',
    'tests/test_webui_hanjuku_speedrun.py',
    'tests/test_comment_game_profile_speedrun.py',
    'tests/test_game_switch_speedrun_retiring.py',
]
# Large non-Hanjuku product suites may import one small Hanjuku helper or fixture.
# They must not be swept into every Hanjuku-only run; production seam changes still
# select the full suite, and nightly coverage runs them.  Genuinely Hanjuku-scoped
# files (for example test_webui_hanjuku_resume.py) are not matched here.
NON_HANJUKU_SUITE_PATTERNS = [
    'tests/test_webui.py',
    'tests/test_retro_corner*.py',
    'tests/test_corner_rotation*.py',
    'tests/test_soren*.py',
    'tests/test_coordinator*.py',
    'tests/test_mystery*.py',
    'tests/test_news_paper_manager.py',
    'tests/test_record_clips.py',
    'tests/test_trading*.py',
    'tests/test_tsuitate*.py',
    'tests/test_weather*.py',
]

# The pytest wrapper around the node-based timer view/state tests needs node.
# Other Hanjuku shards do not spend setup time installing it.
SPEEDRUN_NODE_PATTERNS = [
    'tests/test_speedrun_timer*.mjs',
    'tests/test_speedrun_timer_state_ownership.py',
]

# Runs in its own serial step: the file needs a process with exactly one thread.
SERIAL_TEST = 'tests/test_hanjuku_scene_process.py'


def changed_files(base: str, head: str, root: Path = ROOT) -> list[str]:
    # --no-renames reports both sides, so moving a file into Hanjuku is not "Hanjuku only".
    output = subprocess.run(
        ['git', 'diff', '--name-only', '--no-renames', f'{base}...{head}'],
        cwd=root, check=True, capture_output=True, text=True).stdout
    return output.splitlines()


def _module_file(root: Path, dotted: str) -> str | None:
    relative = dotted.replace('.', '/')
    for candidate in (f'src/{relative}.py', f'src/{relative}/__init__.py'):
        if (root / candidate).is_file():
            return candidate
    return None


def _imported_modules(path: Path, package: str) -> set[str]:
    """Dotted names ``path`` imports, at any depth, including lazy function-level imports."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ''
            if node.level:
                parts = package.split('.')
                parts = parts[:len(parts) - (node.level - 1)]
                base = '.'.join(parts + ([node.module] if node.module else []))
            names.add(base)
            names.update(f'{base}.{alias.name}' for alias in node.names)
        elif isinstance(node, ast.Call):
            names.update(_dispatched_modules(node))
    return names


def _dispatched_modules(call: ast.Call) -> set[str]:
    """Modules named through ``hanjuku_family`` dispatch (``module(game, 'name')``, ``hotload(game)``).

    The dispatcher picks the package at run time, so the original package's module is the
    one a static check can name; the copy is covered by the same Hanjuku-only rules.
    """
    func = call.func
    name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ''
    if name == 'hotload':
        return {'docich.hanjuku_hotload'}
    if (name == 'module' and len(call.args) >= 2
            and isinstance(call.args[1], ast.Constant) and isinstance(call.args[1].value, str)):
        return {f'docich.{call.args[1].value}'}
    return set()


def _package_of(root: Path, path: Path) -> str:
    parent = path.relative_to(root / 'src').parent
    return '.'.join(parent.parts)


def _is_alias_module(path: Path) -> bool:
    """A compatibility shim that only replaces itself with the module that moved.

    ``hanjuku_policy.py`` also assigns ``sys.modules[__name__]``, but it is a facade
    over every layer. Following it would make all of Hanjuku a seam, so a module
    counts as an alias only when it does nothing else.
    """
    source = path.read_text(encoding='utf-8')
    statements = [node for node in ast.parse(source).body
                  if not (isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant))]
    return 'sys.modules[__name__]' in source and len(statements) <= 3


def seam_modules(root: Path = ROOT) -> set[str]:
    """Hanjuku module files that code outside Hanjuku imports directly."""
    seams: set[str] = set()
    pending: list[str] = []
    for path in sorted((root / PACKAGE).rglob('*.py')):
        relative = path.relative_to(root).as_posix()
        if path_selected(HANJUKU_MODULES, relative):
            continue
        for name in _imported_modules(path, _package_of(root, path)):
            target = _module_file(root, name)
            if target and path_selected(HANJUKU_MODULES, target):
                pending.append(target)
    while pending:
        target = pending.pop()
        if target in seams:
            continue
        seams.add(target)
        path = root / target
        if _is_alias_module(path):
            for name in _imported_modules(path, _package_of(root, path)):
                moved = _module_file(root, name)
                if moved and path_selected(HANJUKU_MODULES, moved):
                    pending.append(moved)
    return seams


def choose_plan(changed: list[str], seams: set[str]) -> dict[str, object]:
    """Suite plus target/setup flags for a pull-request change list."""
    if not changed:
        return {'suite': 'full', 'reason': 'no changed files reported',
                'speedrun': False, 'node': True}
    if not any(path_selected(TEST_RELEVANT, path) for path in changed):
        return {'suite': 'none', 'reason': f'{len(changed)} changed files, none relevant to tests/',
                'speedrun': False, 'node': False}
    outside = [path for path in changed if not path_selected(HANJUKU_ONLY, path)]
    if outside:
        comment_outside = [path for path in changed if not path_selected(COMMENT_ONLY, path)]
        if not comment_outside:
            return {'suite': 'comment',
                    'reason': f'{len(changed)} changed files, all comment-only',
                    'speedrun': False, 'node': False}
        return {'suite': 'full', 'reason': f'changes outside Hanjuku: {outside[:5]}',
                'speedrun': False, 'node': True}
    touched = sorted(seams.intersection(changed))
    if touched:
        return {'suite': 'full', 'reason': f'changes a module non-Hanjuku code imports: {touched[:5]}',
                'speedrun': False, 'node': True}

    exclusive = [path for path in changed if path_selected(SPEEDRUN_EXCLUSIVE_PATHS, path)]
    shared = [path for path in changed if path_selected(SPEEDRUN_SHARED_PATHS, path)]
    speedrun_needed = bool(exclusive or shared)
    normal_needed = bool(shared or any(path not in exclusive for path in changed))
    suite = 'hanjuku_speedrun' if speedrun_needed and not normal_needed else 'hanjuku'
    target = {'hanjuku_speedrun': 'speedrun-only',
              'hanjuku': 'normal+speedrun' if speedrun_needed else 'normal-only'}[suite]
    node = any(path_selected(SPEEDRUN_NODE_PATTERNS, path) for path in changed)
    return {'suite': suite,
            'reason': f'{len(changed)} changed files, all Hanjuku-only ({target} targets)',
            'speedrun': speedrun_needed, 'node': node}


def choose_suite(changed: list[str], seams: set[str]) -> tuple[str, str]:
    plan = choose_plan(changed, seams)
    return str(plan['suite']), str(plan['reason'])


def decide_plan(base: str, head: str, root: Path = ROOT) -> dict[str, object]:
    if not base or not head:
        return {'suite': 'full', 'reason': 'not a pull request', 'speedrun': False, 'node': True}
    try:
        return choose_plan(changed_files(base, head, root), seam_modules(root))
    except Exception as error:  # fail open to the full suite, never to fewer tests
        return {'suite': 'full', 'reason': f'could not decide: {error!r}',
                'speedrun': False, 'node': True}


def decide(base: str, head: str, root: Path = ROOT) -> tuple[str, str]:
    plan = decide_plan(base, head, root)
    return str(plan['suite']), str(plan['reason'])


def _test_imported_modules(path: Path) -> set[str]:
    """Top-level and lazy imports in a test file, without evaluating it."""
    try:
        tree = ast.parse(path.read_text(encoding='utf-8'))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
            names.update(f'{node.module}.{alias.name}' for alias in node.names)
    return names


def _speedrun_module(name: str) -> bool:
    return name == 'docich.hanjuku_speedrun' or name.startswith('docich.hanjuku_speedrun.')


def _normal_hanjuku_module(name: str) -> bool:
    if _speedrun_module(name):
        return False
    return (name == 'docich.hanjuku' or name.startswith('docich.hanjuku.')
            or name.startswith('docich.hanjuku_'))


def _is_speedrun_test(root: Path, path: Path) -> bool:
    relative = path.relative_to(root).as_posix()
    return (path_selected(SPEEDRUN_TEST_PATTERNS, relative)
            or any(_speedrun_module(name) for name in _test_imported_modules(path)))


def speedrun_targets(root: Path = ROOT) -> list[str]:
    """Pytest files for the generated speedrun copy and its root-level feature tests."""
    candidates = list((root / 'tests').glob('test_*.py'))
    package = root / 'tests/hanjuku_speedrun'
    if package.is_dir():
        candidates.extend(package.rglob('test_*.py'))
    return sorted({path.relative_to(root).as_posix()
                   for path in candidates if _is_speedrun_test(root, path)})


def hanjuku_targets(root: Path = ROOT, *, include_speedrun: bool = False) -> list[str]:
    """Normal Hanjuku pytest files, optionally unioned with the speedrun targets.

    The import scan deliberately does not use a bare ``'hanjuku' in file`` match:
    shared WebUI/corner/coordinator suites often mention the corner in one small
    test and belong to seam/full coverage, not every Hanjuku-only pull request.
    """
    targets = []
    for path in sorted((root / 'tests').glob('test_*.py')):
        relative = path.relative_to(root).as_posix()
        if (relative == SERIAL_TEST or path.name.startswith('test_hanjuku_speedrun')
                or path_selected(NON_HANJUKU_SUITE_PATTERNS, relative)):
            continue
        if (path.name.startswith('test_hanjuku')
                or any(_normal_hanjuku_module(name) for name in _test_imported_modules(path))):
            targets.append(relative)
    if include_speedrun:
        targets.extend(speedrun_targets(root))
    return sorted(set(targets))


def comment_targets(root: Path = ROOT) -> list[str]:
    """Pytest files that exercise the comment shell/Python/LLM paths."""
    targets = []
    for path in sorted((root / 'tests').glob('test_*.py')):
        relative = path.relative_to(root).as_posix()
        if path.name.startswith('test_ci_'):
            continue
        if path_selected(COMMENT_TEST_PATTERNS, relative):
            targets.append(relative)
            continue
        try:
            text = path.read_text(encoding='utf-8', errors='ignore')
        except OSError:
            continue
        if any(marker in text for marker in COMMENT_TEST_TEXT_MARKERS):
            targets.append(relative)
    return sorted(set(targets))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest='command', required=True)
    decide_parser = commands.add_parser('decide')
    decide_parser.add_argument('--base', default='')
    decide_parser.add_argument('--head', default='')
    targets_parser = commands.add_parser('targets')
    targets_parser.add_argument('suite', choices=('full', 'hanjuku', 'hanjuku_speedrun', 'comment'))
    targets_parser.add_argument('--include-speedrun', action='store_true')
    args = parser.parse_args(argv)
    if args.command == 'decide':
        plan = decide_plan(args.base, args.head)
        print(f"{plan['suite']} suite: {plan['reason']}", file=sys.stderr)
        job_name = {'full': 'full-suite', 'hanjuku': 'hanjuku-suite',
                    'hanjuku_speedrun': 'hanjuku-speedrun-suite', 'comment': 'comment-suite',
                    'none': 'test-suite'}[str(plan['suite'])]
        print(f"suite={plan['suite']}")
        print(f"job_name={job_name}")
        print(f"speedrun={str(plan['speedrun']).lower()}")
        print(f"node={str(plan['node']).lower()}")
    elif args.suite == 'full':
        print('tests/')
    elif args.suite == 'hanjuku_speedrun':
        print('\n'.join(speedrun_targets()))
    elif args.suite == 'comment':
        print('\n'.join(comment_targets()))
    else:
        print('\n'.join(hanjuku_targets(include_speedrun=args.include_speedrun)))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
