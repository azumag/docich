"""城が満員なら、その月の募集を終える（g1841 2026-12-25 22:05:25）。"""
from pathlib import Path
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun import hanjuku_policy as policy
from docich.hanjuku_speedrun.hanjuku.flows import month
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.readers import MONTH_MENU_HELP
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import parse
from docich.hanjuku_speedrun.hanjuku.strategy import economy

FIXTURES = Path(__file__).parents[1] / 'fixtures' / 'hanjuku'


def test_the_refusal_ends_the_month_recruitment_and_is_closed(monkeypatch):
    screen = parse(read_png(FIXTURES / 'g1841-ch12-recruit-castle-full.png').resized())
    shop = {'key': '14-7', 'recruit': 'pending', 'recruit_priority': True,
            'recruit_batch': {'left': 3, 'done': 1}}
    monkeypatch.setattr(month, '_plan', lambda _mem, _header: shop)
    mem = {'chapter': 12, 'month': '14-7', '_records': [],
           'month_sub': {'kind': 'recruit', 'key': '14-7'}, 'month_nav': {'stuck': True}}
    assert policy.month_step(screen, mem) == [policy.pad('b')]
    assert shop['recruit'] == 'done' and shop['recruit_batch']['left'] == 0
    assert 'month_sub' not in mem and 'month_nav' not in mem
    # 閉じ損ねても、同じ記録を重ねずに閉じ直す。
    assert policy.month_step(screen, mem) == [policy.pad('b')]
    assert [r['decision'] for r in mem['_records']].count('recruit_full') == 1


def test_the_help_line_of_the_row_is_not_a_leftover_message(monkeypatch):
    text = MONTH_MENU_HELP['しょうぐんぼしゅう']
    screen = SimpleNamespace(kind='month_menu', selected='しょうぐんぼしゅう', has=lambda _word: False,
                             lines=[SimpleNamespace(y=183, known=text, cells=[], span=lambda *_a: text)])
    assert month._month_text_advance(screen, {'month': '14-7'}, 'へいしほじゅう') is None


@pytest.mark.parametrize('country, target', [(31, 29), (32, 28), (20, 32)])
def test_generals_not_located_count_toward_the_country_limit(monkeypatch, country, target):
    monkeypatch.setattr(economy, '_uncapped_recruit_target', lambda _mem: 32)
    monkeypatch.setattr(economy, '_speedrun_general_cap', lambda _mem: None)
    monkeypatch.setattr(economy, '_recruit_headcount', lambda _mem: (country, True, []))
    monkeypatch.setattr(economy, '_serving_headcount', lambda _mem: (min(country, 28), True, []))
    assert economy._recruit_target({'chapter': 12}) == target
