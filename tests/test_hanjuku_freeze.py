"""保存版として固定した半熟英雄（通常プレイ）の戦略コードが変わっていないこと。"""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('hanjuku_freeze', ROOT / 'tools/hanjuku_freeze.py')
freeze = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(freeze)


def test_the_repository_keeps_the_frozen_strategy():
    assert freeze.problem() is None, freeze.problem()


def test_the_scope_is_the_strategy_and_not_operations():
    names = freeze.files()
    assert {'src/docich/hanjuku/version.py', 'src/docich/hanjuku/strategy/orders.py',
            'src/docich/hanjuku_chart.py', 'brains/hanjuku/bot.py'} <= set(names)
    assert not {'src/docich/hanjuku/month_audit.py', 'src/docich/hanjuku_run.py',
                'src/docich/corner_issue_setting.py'} & set(names)
    for pattern in freeze.PATTERNS:
        assert list(ROOT.glob(pattern)), pattern


def test_a_changed_strategy_file_breaks_only_an_active_freeze(tmp_path):
    source = tmp_path / 'src/docich/hanjuku/version.py'
    source.parent.mkdir(parents=True)
    source.write_text('A = 1\n')
    config = tmp_path / freeze.CONFIG
    config.parent.mkdir()
    config.write_text(json.dumps({'frozen': True, 'version': 'v1',
                                  'sha256': freeze.digest(tmp_path)}))
    assert freeze.problem(tmp_path) is None
    source.write_text('A = 2\n')
    assert 'v1' in freeze.problem(tmp_path)
    config.write_text(json.dumps({'frozen': False}))
    assert freeze.problem(tmp_path) is None
