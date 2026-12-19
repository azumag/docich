"""Everything the Soren game loop loads must stay on the A/B-protected side.

Needs the pinned games/soviet_now checkout and fails (never skips) without it:
a skipped closure check would let a new game dependency become projectable
while an A/B experiment is running.
"""
from __future__ import annotations

import ast
import importlib.util
import posixpath
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SOREN = ROOT / 'games/soviet_now'

spec = importlib.util.spec_from_file_location('gateway_closure_under_test',
                                              ROOT / 'ops/vm_actions/gateway.py')
gw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gw)

# source "$ELOOP_LIB_DIR/x" / source ./x, also after &&, ||, ; or "if !".
SHELL_SOURCE = re.compile(
    r'(?:^|&&|\|\||;|\bthen\b|\bif\b\s*!?)\s*(?:source|\.)\s+"?'
    r'(?:\$\{?ELOOP_LIB_DIR\}?/|\./)([^"\s;)]+)')
SHELL_SOURCE_LINE = re.compile(r'\bsource\s+["$./]')
JS_IMPORT = re.compile(r'''(?:\bfrom|\bimport)\s*\(?\s*['"](\.{1,2}/[^'"]+)['"]''')
PATH_JOIN = re.compile(r'''path\.join\(\s*__dirname\s*((?:\s*,\s*['"][^'"]+['"])+)\s*\)''')
PATH_JOIN_PART = re.compile(r'''['"]([^'"]+)['"]''')
CODE_EXTS = ('.sh', '.py', '.mjs', '.js', '.pl')
# $ELOOP_LIB_DIR/x and ${ELOOP_LIB_DIR:-.}/x.
ELOOP_REF = re.compile(r'\$\{?ELOOP_LIB_DIR(?::-\.)?\}?/([A-Za-z0-9_./-]+)')


class ProtectedClosureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (SOREN / 'eloop_lib.sh').is_file():
            raise AssertionError(
                'games/soviet_now is not checked out; run '
                'git submodule update --init games/soviet_now')
        cls.tracked = set(subprocess.check_output(
            ['git', '-C', str(SOREN), 'ls-files', '-z'], text=True).split('\0'))

    def read(self, rel):
        return (SOREN / rel).read_text(encoding='utf-8')

    def assert_protected(self, paths):
        def declared(rel):
            return (rel in gw.AB_PROTECTED_EXACT_PATHS
                    or rel.startswith(gw.AB_PROTECTED_PATH_PREFIXES)
                    or gw._matches_top_level(rel, gw.AB_PROTECTED_GLOBS))
        self.assertEqual(sorted(p for p in paths if not declared(p)), [])
        self.assertEqual(sorted(p for p in paths if not gw._is_ab_protected_path(p)), [])

    def test_sourced_shell_files(self):
        sourced = set()
        for name in ('eloop_lib.sh', 'soren_loop.sh'):
            for line in self.read(name).splitlines():
                if line.lstrip().startswith('#'):
                    continue
                found = SHELL_SOURCE.findall(line)
                if SHELL_SOURCE_LINE.search(line):
                    self.assertTrue(found, f'unparsed source line in {name}: {line}')
                sourced.update(found)
        sourced &= self.tracked
        for known in ('core/config.sh', 'broadcast/radio_state.sh', 'eloop.sh',
                      'lib/poll_wait.sh', 'soren91_control.sh', 'lib/bridge_recovery.sh',
                      'infra/cleanup.sh'):
            self.assertIn(known, sourced)
        self.assertTrue(gw._is_ab_protected_path('lib/bridge_recovery.sh'))
        self.assert_protected(sourced - gw.AB_INDEPENDENT_EVAL_SOURCED)
        # No stale entry, and no entry that another rule overrides.
        self.assertEqual(sorted(gw.AB_INDEPENDENT_EVAL_SOURCED - sourced), [])
        self.assertEqual(sorted(p for p in gw.AB_INDEPENDENT_EVAL_SOURCED
                                if gw._is_ab_protected_path(p)), [])

    def test_python_imports_of_the_judgement_path(self):
        def resolve(importer, module, level):
            folder = posixpath.dirname(importer)
            parts = module.replace('.', '/') if module else ''
            bases = [folder] if level else ['', folder]
            found = set()
            for base in bases:
                stem = posixpath.join(base, parts) if parts else base
                found.update(c for c in (f'{stem}.py', posixpath.join(stem, '__init__.py'))
                             if c in self.tracked)
            return found

        queue = ['strategy_runner.py', 'strategy.py', 'analyze_board.py', 'extract_decide_hash.py']
        seen = set()
        while queue:
            rel = queue.pop()
            if rel in seen:
                continue
            seen.add(rel)
            for node in ast.walk(ast.parse(self.read(rel))):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        queue.extend(resolve(rel, alias.name, 0))
                elif isinstance(node, ast.ImportFrom):
                    module = node.module or ''
                    queue.extend(resolve(rel, module, node.level))
                    for alias in node.names:
                        queue.extend(resolve(rel, f'{module}.{alias.name}'.strip('.'), node.level))
        for known in ('lib/jev_runner.py', 'lib/jev_player.py', 'strategy_helpers/reason_tags.py'):
            self.assertIn(known, seen)
        self.assert_protected(seen)

    def test_browser_imports_of_the_game(self):
        queue = ['soviet_local.mjs']
        seen = set()
        while queue:
            rel = queue.pop()
            if rel in seen:
                continue
            seen.add(rel)
            for target in JS_IMPORT.findall(self.read(rel)):
                path = posixpath.normpath(posixpath.join(posixpath.dirname(rel), target))
                self.assertIn(path, self.tracked, f'{rel} imports an untracked file')
                queue.append(path)
        for known in ('lib/direct_overlay.mjs', 'lib/twica_legacy_owner.mjs',
                      'lib/chrome_launch_lock.mjs'):
            self.assertIn(known, seen)
        self.assert_protected(seen)

    def test_browser_exec_file_helpers(self):
        helpers = set()
        for match in PATH_JOIN.finditer(self.read('soviet_local.mjs')):
            rel = posixpath.join(*PATH_JOIN_PART.findall(match.group(1)))
            if rel.startswith('lib/') and rel in self.tracked and rel.endswith(('.py', '.sh', '.mjs')):
                helpers.add(rel)
        for known in ('lib/game_lifecycle.py', 'lib/mute_flag.py'):
            self.assertIn(known, helpers)
        self.assert_protected(helpers)

    def test_helpers_of_the_shared_ai_dispatch(self):
        # lib/ai_generate*.sh is shared with the improve loop, and so is
        # whatever it sources or executes.
        queue = ['lib/ai_generate.sh', 'lib/ai_generate_policy.sh',
                 'lib/ai_prepass_budget.sh', 'lib/ai_queue_observability.sh']
        reference = re.compile(r'(?:lib|\$\{?_ai_generate_dir\}?)/([A-Za-z0-9_]+\.(?:sh|py))')
        seen = set()
        while queue:
            rel = queue.pop()
            if rel in seen:
                continue
            seen.add(rel)
            if rel.endswith('.sh'):
                code = '\n'.join(line for line in self.read(rel).splitlines()
                                 if not line.lstrip().startswith('#'))
                queue.extend(f'lib/{name}' for name in reference.findall(code)
                             if f'lib/{name}' in self.tracked)
        for known in ('lib/opencode_db_retention.sh', 'lib/opencode_rate_limit_guard.py',
                      'lib/model_output_guard.py'):
            self.assertIn(known, seen)
        self.assert_protected(seen)

    def test_references_of_protected_shell_files(self):
        # A file a protected shell script reaches through $ELOOP_LIB_DIR is a
        # runtime dependency even when it is executed instead of sourced.
        # Broadcast helpers are exempt through AB_INDEPENDENT_EVAL_SOURCED.
        # Other reference spellings (bare ./x, ${dir}/x) cannot be resolved
        # statically here; the projection diff and PR review cover them.
        refs = set()
        for name in sorted(self.tracked):
            if not name.endswith('.sh') or not gw._is_ab_protected_path(name):
                continue
            for line in self.read(name).splitlines():
                if line.lstrip().startswith('#'):
                    continue
                refs.update(m.rstrip('.,:;"\'') for m in ELOOP_REF.findall(line))
        # Only executable references: a data or prompt file has no code contract.
        refs &= {p for p in self.tracked if p.endswith(CODE_EXTS)}
        for known in ('infra/history_retention.py', 'lib/corner_boundary.py',
                      'lib/corner_notice_state.py', 'screenshot_bridge.mjs'):
            self.assertIn(known, refs)
        self.assert_protected(refs - gw.AB_INDEPENDENT_EVAL_SOURCED)

    def test_independent_allowlists_are_retired(self):
        for name in ('AB_INDEPENDENT_EXACT_PATHS', 'AB_INDEPENDENT_PATH_PREFIXES',
                     'AB_INDEPENDENT_GLOBS'):
            with self.subTest(name=name):
                self.assertFalse(hasattr(gw, name), name)
        self.assertTrue(hasattr(gw, 'AB_INDEPENDENT_EVAL_SOURCED'))


if __name__ == '__main__':
    unittest.main()
