#!/usr/bin/env python3
"""半熟英雄（通常プレイ）の戦略を保存版として固定する／固定を外す。

    python3 tools/hanjuku_freeze.py freeze     # 現在の戦略コードを保存版にする
    python3 tools/hanjuku_freeze.py unfreeze   # 改善を再開する
    python3 tools/hanjuku_freeze.py check

固定中は、対象ファイルを変える PR が CI（tests/test_hanjuku_freeze.py）で失敗する。
Issue発行・配信・実況・起動停止など、戦略でないコードは対象に含めない。
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = 'config/hanjuku_freeze.json'
#: What decides how the bot plays: reading, judging, planning and pressing.
PATTERNS = ('src/docich/hanjuku/**/*.py', 'brains/hanjuku/*.py',
            *(f'src/docich/hanjuku_{name}.py' for name in (
                'bot', 'camp_recheck', 'chart', 'chart_adjust', 'chart_worker', 'clash_gauge',
                'defense_read_model', 'egg_reference', 'egg_stock', 'execution', 'font',
                'glyphs', 'house', 'interim', 'pixels', 'policy', 'reference', 'roster',
                'screen', 'starter')))
#: Issue filing lives beside the strategy but is operations.
EXCLUDED = frozenset({'src/docich/hanjuku/month_audit.py', 'src/docich/hanjuku/fault_issue.py'})


def files(root=ROOT):
    found = {path.relative_to(root).as_posix() for pattern in PATTERNS
             for path in Path(root).glob(pattern)}
    return sorted(found - EXCLUDED)


def digest(root=ROOT):
    total = hashlib.sha256()
    for name in files(root):
        total.update(name.encode() + b'\0'
                     + hashlib.sha256((Path(root) / name).read_bytes()).digest())
    return total.hexdigest()


def problem(root=ROOT):
    """Why the tree breaks the freeze, or None."""
    config = json.loads((Path(root) / CONFIG).read_text(encoding='utf-8'))
    if config.get('frozen') is not True or config.get('sha256') == digest(root):
        return None
    return (f"半熟英雄（通常プレイ）は保存版 {config.get('version')} で固定中です。戦略コードは変更できません。"
            '改善を再開する場合はオーナーの指示を受けて tools/hanjuku_freeze.py unfreeze を実行してください')


def main(argv):
    action = argv[1] if len(argv) == 2 else None
    if action in ('freeze', 'unfreeze'):
        frozen = action == 'freeze'
        scope = {}
        exec((ROOT / 'src/docich/hanjuku/version.py').read_text(encoding='utf-8'), scope)
        (ROOT / CONFIG).write_text(json.dumps({
            'frozen': frozen, 'version': scope['BOT_VERSION'] if frozen else None,
            'sha256': digest() if frozen else None}, indent=2) + '\n', encoding='utf-8')
    elif action != 'check':
        print(__doc__, file=sys.stderr)
        return 2
    found = problem()
    print(found or (ROOT / CONFIG).read_text(encoding='utf-8').strip())
    return 1 if found else 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv))
