"""Which pull requests may skip the full suite, and what they run instead."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.github/scripts'))
_spec = importlib.util.spec_from_file_location('ci_test_scope', ROOT / '.github/scripts/ci_test_scope.py')
scope = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(scope)

STRATEGY = 'src/docich/hanjuku/strategy/goals.py'


@pytest.fixture(scope='module')
def seams():
    return scope.seam_modules()


@pytest.mark.parametrize('changed', [
    [STRATEGY],
    [STRATEGY, 'tests/test_hanjuku_goals.py'],
    [STRATEGY, 'tests/fixtures/hanjuku/g1097-map-sortie-starved.png', 'docs/hanjuku_script_bot.md'],
    [STRATEGY, 'ops/vm_actions/collect_diagnostics.py', 'ops/vm_actions/tests/test_collect_diagnostics.py'],
    ['brains/hanjuku/bot.py', 'config/games/hanjuku-hero.toml'],
    ['tests/test_hanjuku_goals.py'],
    # The shared family test itself runs both target sets through the Hanjuku job.
    ['tests/test_hanjuku_family.py'],
])
def test_hanjuku_only_changes_get_the_hanjuku_suite(changed, seams):
    assert scope.choose_suite(changed, seams)[0] == 'hanjuku'


@pytest.mark.parametrize('changed', [
    ['src/docich/hanjuku_speedrun/hanjuku_run.py'],
    ['brains/hanjuku_speedrun/bot.py', 'config/games/hanjuku-speedrun.toml'],
    ['tools/hanjuku_speedrun_fork.py', 'tests/test_hanjuku_speedrun_fork.py'],
    ['tools/hanjuku_speedrun_fork.py'],
    ['tests/hanjuku_speedrun/test_hanjuku_goals.py'],
    # PR2 split-timer recordings (Hanjuku suite name outside the package).
    ['tests/test_speedrun_rta_store.py'],
    ['tests/test_webui_hanjuku_speedrun.py'],
    ['tests/test_comment_game_profile_speedrun.py'],
    ['tests/test_game_switch_speedrun_retiring.py'],
])
def test_speedrun_only_changes_get_the_speedrun_suite(changed, seams):
    plan = scope.choose_plan(changed, seams)
    assert plan['suite'] == 'hanjuku_speedrun'
    assert plan['speedrun'] is True


def test_shared_hanjuku_family_test_changes_run_normal_and_speedrun_targets(seams):
    plan = scope.choose_plan(['tests/test_hanjuku_family.py'], seams)
    assert plan['suite'] == 'hanjuku'
    assert plan['speedrun'] is True


@pytest.mark.parametrize('changed', [
    # docich#7755: shipped JSON data contracts are read by pytest directly.
    # #7736 changed only tsuitate_brain_changelog.json plus workers/ JavaScript,
    # matched no test-relevant path, ran zero pytest, and turned main red when
    # the v44 summary exceeded the 120 character reader limit.
    ['src/docich/tsuitate_brain_changelog.json'],
    ['src/docich/webui_resources/manifest.json'],
    ['src/docich/webui_resources/defaults.json'],
])
def test_shipped_json_data_changes_never_skip_the_suite(changed, seams):
    plan = scope.choose_plan(changed, seams)
    assert plan['suite'] == 'full'



@pytest.mark.parametrize('outside', [
    'src/docich/retro_corner.py',
    'src/docich/adapters/retroarch.py',
    'tests/test_retro_corner.py',
    'tests/conftest.py',
    'conftest.py',
    'requirements-test.txt',
    '.node-version',
    '.github/workflows/ci.yml',
    '.github/scripts/ci_test_scope.py',
    'ops/vm_actions/gateway.py',
    'games/soviet_now',
    'tests/fixtures/other.png',
    'src/docich/hanjukuish/module.py',
    # The generated speedrun rta package is imported from outside Hanjuku
    # (src/docich/comment/game_profile.py), so a change there is a seam and
    # must keep the full suite.
    'src/docich/hanjuku_speedrun/rta/timer.py',
    'src/docich/hanjuku_speedrun/rta/store.py',
])
def test_any_change_outside_hanjuku_gets_the_full_suite(outside, seams):
    assert scope.choose_suite([STRATEGY, outside], seams)[0] == 'full'


@pytest.mark.parametrize('seam', [
    'src/docich/hanjuku_hotload.py',            # lazy import inside a function
    'src/docich/hanjuku_log_retention.py',      # module-level import
    'src/docich/hanjuku_pixels.py',             # compatibility alias
    'src/docich/hanjuku/os_layer/pixels.py',    # the module behind that alias
    'src/docich/hanjuku_policy.py',             # facade over every layer
    'src/docich/hanjuku_family.py',             # runtime package dispatcher
    'src/docich/hanjuku_manual_cancel.py',      # shared cancel seam
])
def test_a_module_imported_from_outside_hanjuku_gets_the_full_suite(seam, seams):
    suite, reason = scope.choose_suite([STRATEGY, seam], seams)
    assert suite == 'full'
    assert seam in reason


def test_the_policy_facade_does_not_turn_all_of_hanjuku_into_seams(seams):
    assert STRATEGY not in seams
    # hanjuku_reference is also a seam because comment prompts import its static
    # monster/card catalog, and hanjuku_finale because they must know a cleared
    # game, and stalemate_poll because the corner loop owns the viewer poll;
    # keep the guard bounded without hiding those dependencies.
    assert len(seams) < 33


@pytest.mark.parametrize('changed', [
    ['docs/hanjuku_script_bot.md'],
    ['README.md', 'docs/operations/ops-brief.md'],
    ['ops/vm_actions/gateway.py'],
    ['.github/workflows/vm-operations.yml'],
    ['tests/fixtures/hanjuku/g1097-map-sortie-starved.png'],
    ['games/soviet_now'],
])
def test_a_change_no_test_can_see_runs_no_tests(changed, seams):
    assert scope.choose_suite(changed, seams)[0] == 'none'


@pytest.mark.parametrize('changed', [
    ['config/docich.toml'],
    ['config/market-paper.toml'],
    ['bin/docich'],
    ['scripts/systemd/docich-webui.service'],
    ['scripts/hanjuku_scene_generate.sh'],
    ['tools/rotation_airtime.py'],
])
def test_a_shipped_file_the_tests_read_gets_the_full_suite(changed, seams):
    assert scope.choose_suite(changed, seams)[0] == 'full'


@pytest.mark.parametrize('relevant', [
    'src/docich/cli.py', 'tests/test_cli.py', 'conftest.py', 'requirements-test.txt', '.node-version',
    'brains/bastet/bot.py', 'config/games/bastet.toml',
    '.github/workflows/ci.yml', '.github/scripts/ci_test_scope.py', '.github/scripts/ci_trigger_paths.py',
    '.github/scripts/ci_shard.py', '.github/ci_shard_weights.tsv',
])
def test_one_relevant_file_runs_tests_even_beside_documentation(relevant, seams):
    assert scope.choose_suite(['docs/a.md', relevant], seams)[0] == 'full'


@pytest.mark.parametrize('relevant', [
    'scripts/audio/say_enqueue.sh',
    'scripts/radio/radio_worker.sh',
    'scripts/radio/radio_state.sh',
    'lib/closed_captions.sh',
])
def test_audio_migration_files_run_full_suite_even_beside_documentation(relevant, seams):
    assert scope.choose_suite(['docs/a.md', relevant], seams)[0] == 'full'


@pytest.mark.parametrize('relevant', [
    'scripts/comment/chat_worker.sh',
    'scripts/comment/comment.sh',
    'scripts/comment/comment_lib.sh',
    'scripts/comment/comment_semantic_quality.py',
])
def test_comment_migration_files_get_comment_suite_even_beside_documentation(relevant, seams):
    assert scope.choose_suite(['docs/a.md', relevant], seams)[0] == 'comment'


@pytest.mark.parametrize('changed', [
    ['src/docich/comment/guard.py'],
    ['src/docich/comment/screen_cli.py', 'scripts/comment/comment.sh'],
    ['tests/test_comment_guard.py', 'tests/fixtures/comment_guard_golden.json'],
    ['scripts/radio/direct_generate.sh'],
])
def test_comment_only_changes_get_the_comment_suite(changed, seams):
    assert scope.choose_suite(changed, seams)[0] == 'comment'


def test_no_change_list_gets_the_full_suite(seams):
    assert scope.choose_suite([], seams)[0] == 'full'


@pytest.mark.parametrize('base,head', [('', ''), ('', 'abc'), ('abc', '')])
def test_a_run_without_pull_request_shas_is_the_full_suite(base, head):
    assert scope.decide(base, head)[0] == 'full'


def test_an_unknown_commit_is_the_full_suite():
    assert scope.decide('0' * 40, '1' * 40)[0] == 'full'


def test_a_broken_seam_scan_is_the_full_suite(monkeypatch):
    monkeypatch.setattr(scope, 'changed_files', lambda *args: [STRATEGY])
    def broken(*args):
        raise SyntaxError('unparsable module')
    monkeypatch.setattr(scope, 'seam_modules', broken)
    suite, reason = scope.decide('a', 'b')
    assert (suite, 'could not decide' in reason) == ('full', True)


def _git(root, *args):
    subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', *args],
                   cwd=root, check=True, capture_output=True)


def test_changed_files_reports_both_sides_of_a_move_into_hanjuku(tmp_path):
    _git(tmp_path, 'init', '-q')
    module = tmp_path / 'src/docich/shared.py'
    module.parent.mkdir(parents=True)
    module.write_text('value = 1\n' * 20)
    _git(tmp_path, 'add', '.')
    _git(tmp_path, 'commit', '-qm', 'base')
    _git(tmp_path, 'branch', 'base')
    (tmp_path / 'src/docich/hanjuku').mkdir()
    _git(tmp_path, 'mv', 'src/docich/shared.py', 'src/docich/hanjuku/shared.py')
    _git(tmp_path, 'commit', '-qm', 'move')
    changed = scope.changed_files('base', 'HEAD', tmp_path)
    assert sorted(changed) == ['src/docich/hanjuku/shared.py', 'src/docich/shared.py']
    assert scope.choose_suite(changed, set())[0] == 'full'


def test_decide_writes_only_github_output_lines_on_stdout():
    result = subprocess.run([sys.executable, str(ROOT / '.github/scripts/ci_test_scope.py'), 'decide',
                             '--base', '', '--head', ''],
                            capture_output=True, text=True, check=True)
    assert result.stdout == 'suite=full\njob_name=full-suite\nspeedrun=false\nnode=true\n'
    assert 'not a pull request' in result.stderr


def test_speedrun_timer_changes_are_the_only_hanjuku_changes_needing_node(seams):
    assert scope.choose_plan(['tests/test_speedrun_timer_state.mjs'], seams)['node'] is True
    assert scope.choose_plan(['tests/test_speedrun_timer_view.mjs'], seams)['node'] is True
    assert scope.choose_plan(['tests/test_speedrun_timer_state_ownership.py'], seams)['node'] is True
    assert scope.choose_plan(['src/docich/hanjuku_speedrun/hanjuku_run.py'], seams)['node'] is False
    assert scope.choose_plan([STRATEGY], seams)['node'] is False


def test_hanjuku_suite_is_ast_scoped_and_excludes_non_hanjuku_product_suites():
    targets = scope.hanjuku_targets()
    assert targets == sorted(set(targets))
    assert 'tests/test_hanjuku_goals.py' in targets
    assert 'tests/test_webui_hanjuku_resume.py' in targets
    assert 'tests/test_pr2540_independent_dynamic.py' in targets
    assert 'tests/test_nethack_policy.py' not in targets
    assert scope.SERIAL_TEST not in targets
    assert not any(path.startswith('tests/hanjuku_speedrun/') for path in targets)
    # These files mention or incidentally import Hanjuku, but their primary
    # coverage belongs to seam-triggered full runs and nightly coverage.
    assert {'tests/test_retro_corner.py', 'tests/test_webui.py', 'tests/test_corner_rotation.py',
            'tests/test_soren91_adapter.py', 'tests/test_coordinator.py'}.isdisjoint(targets)


def test_ast_imports_classify_normal_and_speedrun_tests(tmp_path):
    tests = tmp_path / 'tests'
    tests.mkdir()
    (tests / 'test_custom_normal.py').write_text('import docich.hanjuku_policy\n', encoding='utf-8')
    (tests / 'test_custom_speedrun.py').write_text('import docich.hanjuku_speedrun.rta\n', encoding='utf-8')
    (tests / 'test_webui.py').write_text('import docich.hanjuku_resume\n', encoding='utf-8')
    assert scope.hanjuku_targets(tmp_path) == ['tests/test_custom_normal.py']
    assert scope.speedrun_targets(tmp_path) == ['tests/test_custom_speedrun.py']


def test_speedrun_package_is_opt_in_and_can_be_union_with_normal_targets(tmp_path):
    package = tmp_path / 'tests/hanjuku_speedrun'
    package.mkdir(parents=True)
    (package / 'test_timer.py').write_text('def test_timer():\n    assert True\n', encoding='utf-8')
    (tmp_path / 'tests/test_hanjuku_goals.py').write_text('def test_goal():\n    assert True\n',
                                                          encoding='utf-8')
    assert scope.hanjuku_targets(tmp_path) == ['tests/test_hanjuku_goals.py']
    assert scope.speedrun_targets(tmp_path) == ['tests/hanjuku_speedrun/test_timer.py']
    assert scope.hanjuku_targets(tmp_path, include_speedrun=True) == [
        'tests/hanjuku_speedrun/test_timer.py', 'tests/test_hanjuku_goals.py']


def test_targets_command_prints_pytest_arguments():
    def run(*args):
        return subprocess.run(
            [sys.executable, str(ROOT / '.github/scripts/ci_test_scope.py'), 'targets', *args],
            capture_output=True, text=True, check=True).stdout.split()
    assert run('full') == ['tests/']
    assert run('hanjuku') == scope.hanjuku_targets()
    assert run('hanjuku', '--include-speedrun') == scope.hanjuku_targets(include_speedrun=True)
    assert run('hanjuku_speedrun') == scope.speedrun_targets()
    assert run('comment') == scope.comment_targets()


def test_comment_suite_covers_comment_paths_without_unrelated_games():
    targets = scope.comment_targets()
    assert 'tests/test_comment_guard.py' in targets
    assert 'tests/test_pr15_comment_migration.py' in targets
    assert 'tests/test_direct_shell_migration.py' in targets
    assert 'tests/test_pokete_auto.py' not in targets
    assert 'tests/test_hanjuku_goals.py' not in targets
