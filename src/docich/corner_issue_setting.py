"""半熟英雄の運用設定: ゲームごとの自動Issue発行の入/切。

スピードランの複製（docich.hanjuku_speedrun）もこのモジュールをそのまま使う。
ゲーム名が書き換わらないよう、hanjuku_ で始まる名前（複製の対象）にしない。

設定は state ディレクトリ直下の ``hanjuku_maintenance.json`` に置き、次の観測から
効く（再起動不要）。設定が無いゲームは発行する。通常プレイの第12話クリアを記録した
とき、通常プレイの設定がまだ無ければ自動で「切」を書く。運用者が選んだ値は上書き
しない。スピードランの設定には触れない。

    python3 -m docich.corner_issue_setting --state-dir run-soren-live issues status
    python3 -m docich.corner_issue_setting --state-dir run-soren-live issues off
    python3 -m docich.corner_issue_setting --state-dir run-soren-live issues on --game hanjuku-speedrun

止めるのは GitHub への発行だけで、不具合の記録（hanjuku_month_audit.jsonl）は残る。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .hanjuku_family import ORIGINAL as NORMAL, SPEEDRUN

FILE = 'hanjuku_maintenance.json'


def _issues(state_dir) -> dict:
    path = Path(state_dir) / FILE
    if path.is_symlink() or not path.is_file():
        return {}
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    issues = value.get('issues') if isinstance(value, dict) else None
    return {game: on for game, on in issues.items()
            if type(on) is bool} if isinstance(issues, dict) else {}


def issues_enabled(state_dir, game=NORMAL) -> bool:
    return _issues(state_dir).get(game, True)


def set_issues(state_dir, enabled: bool, game=NORMAL):
    from .game_switch import atomic_write_json

    atomic_write_json(Path(state_dir) / FILE, {
        'schema': 1, 'issues': {**_issues(state_dir), game: bool(enabled)}})


def runtime_issues_enabled(runtime, game) -> bool:
    """The setting for ``<state>/runtimes/<runtime id>``; other directories
    (the Soren audit shares the filer) are never held back by it."""
    parent = Path(runtime).absolute().parent
    return parent.name != 'runtimes' or issues_enabled(parent.parent, game)


def issue_title_for(game, title):
    """Both games file through the same code; the speedrun's titles say so."""
    return (title.replace('[半熟英雄]', '[半熟英雄スピードラン]', 1)
            if game == SPEEDRUN else title)


def after_clear(runtime, game):
    """Stop the normal game's filing at its clear unless the operator already chose."""
    parent = Path(runtime).absolute().parent
    if (game == NORMAL and parent.name == 'runtimes'
            and NORMAL not in _issues(parent.parent)):
        set_issues(parent.parent, False)


def main(argv=None):
    parser = argparse.ArgumentParser(prog='python3 -m docich.corner_issue_setting')
    parser.add_argument('--state-dir', required=True)
    parser.add_argument('setting', choices=('issues',))
    parser.add_argument('action', choices=('status', 'on', 'off'))
    parser.add_argument('--game', choices=(NORMAL, SPEEDRUN), default=NORMAL)
    args = parser.parse_args(argv)
    if not Path(args.state_dir).is_dir():
        parser.error('--state-dir が見つかりません')
    if args.action != 'status':
        set_issues(args.state_dir, args.action == 'on', args.game)
    print(json.dumps({'issues_enabled': {game: issues_enabled(args.state_dir, game)
                                         for game in (NORMAL, SPEEDRUN)}}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
