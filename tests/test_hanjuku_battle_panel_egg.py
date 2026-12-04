"""通常戦闘パネルの卵アイコンを使用可否の直接証拠にする回帰テスト。"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich.hanjuku.flows.battle import battle_step
from docich.hanjuku.os_layer.commands import pad
from docich.hanjuku.os_layer.screen import _battle
from docich.hanjuku_pixels import read_png
from docich.hanjuku_screen import parse

ROOT = Path(__file__).resolve().parent / "fixtures" / "hanjuku"


def test_panel_parser_reads_colored_eggs_and_rejects_gray_spent_shells():
    both = _battle(read_png(ROOT / "g713-venus-cashew-healthy.png"))
    assert (both.enemy_egg, both.ally_egg) == (True, True)

    enemy_only = _battle(read_png(ROOT / "g684-trevis-alfalfa-panel.png"))
    assert (enemy_only.enemy_egg, enemy_only.ally_egg) == (True, False)

    spent = _battle(read_png(ROOT / "g1075-retreat-panel-zeus-18-53.png"))
    assert (spent.enemy_egg, spent.ally_egg) == (False, False)


def test_panel_icon_supplies_missing_positive_evidence_but_not_a_zero_count():
    screen = parse(read_png(ROOT / "g713-venus-cashew-healthy.png"))

    mem = {'chapter': 1}
    assert battle_step(screen, mem) == []
    assert battle_step(screen, mem) == [pad('b')]
    cur = mem['battle']
    assert cur['ally_panel_egg_seen'] is True
    assert cur['own_egg_positive_observed'] is True
    assert cur['own_egg_zero_observed'] is False
    assert 'battle_egg_before_retreat' in [r['decision'] for r in mem['_records']]

    mem = {'chapter': 1,
           'egg_uses': {'ヴィーナス': 0},
           'egg_zero_owners': ['ヴィーナス']}
    assert battle_step(screen, mem) == []
    assert battle_step(screen, mem) == [pad('b')]
    cur = mem['battle']
    assert cur['ally_panel_egg_seen'] is True
    assert cur['own_egg_positive_observed'] is False
    assert cur['own_egg_zero_observed'] is True
    assert 'battle_egg_before_retreat' not in [r['decision'] for r in mem['_records']]
