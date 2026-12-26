"""A page still being typed may be the last one before the command box (g1874 17:43:31, v2380)."""
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle_menus as b


@pytest.mark.parametrize('switch, matters, old, new, press', [
    ('1', False, '9ポイ', '9ポイントのダメ', False),
    ('0', False, '9ポイ', '9ポイントのダメ', True),
    ('1', True, 'ヘヘイ', 'ヘヘイヘイ', False),
    ('1', False, 'ヘヘイ', 'ヘヘイヘイ', True),
    ('1', True, 'もう', 'もういっちょ!', True)])        # damage always follows this one
def test_only_a_page_with_a_sure_successor_is_hurried(monkeypatch, switch, matters, old, new, press):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', switch)
    screen = SimpleNamespace(kind='text', text=new, lines=[])
    assert b._summon_fast_forward_text(screen, f'text:{old}', f'text:{new}', box_matters=matters) is press


@pytest.mark.parametrize('planned, pressed', [(['グリンボー'], False), ([], True)])
def test_a_card_in_hand_keeps_the_box_for_the_card(monkeypatch, planned, pressed):
    from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Screen
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    from .test_boss_box_one_look import _policy
    mem = _policy('ラビオリ', planned_cards=planned, ally_hp=87)
    mem['summon_dialogue'] = {'key': 'text:ヘヘイ', 'looks': 1}
    screen = Screen(lines=[], hand=None, text='ヘヘイヘイ', kind='text')
    actions = b.summon_dialogue_pace(screen, mem, 'dialogue', 'text', [b.pad('a')], 'd')
    assert bool(actions) is pressed
