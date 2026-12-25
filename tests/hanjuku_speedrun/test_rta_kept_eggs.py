"""v2297: まねっこ・カボチャ・スロット holders stay home, uncounted; an egg holder meets the box first."""
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun import hanjuku_policy as p
from docich.hanjuku_speedrun.hanjuku.flows import battle
from docich.hanjuku_speedrun.hanjuku.state.regions import world
from docich.hanjuku_speedrun.hanjuku.strategy import economy, orders, replan, rta_chart

KEPT = {'シフォン', 'ミモザ', 'ショコラ', 'マリボー', 'ブリー', 'ランプータン', 'バランタイン',
        'エピィ', 'バゲット', 'マフィン'}


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def memory(names):
    mem = {'chapter': 11, 'captured': ['アルマムーン', 'タタール'], 'gold': 5000, '_records': []}
    world(mem)['garrison'] = {'タタール': list(names), 'アルマムーン': [p.NAME]}
    return mem


def test_the_kept_generals_are_the_holders_of_the_three_eggs(monkeypatch):
    from docich.hanjuku_speedrun.hanjuku_reference import GENERAL_STATS
    assert {n for n in GENERAL_STATS if rta_chart.kept(n)} == KEPT
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    assert not rta_chart.kept('シフォン')


def test_no_picker_takes_one():
    names = ['シフォン', 'グレイ', 'ラズベリー']
    mem = memory(names)
    assert replan._spares(names) == ['グレイ', 'ラズベリー']
    assert 'シフォン' not in orders._hero_alternatives(mem, names)
    assert rta_chart._pick(mem, rta_chart.ANY, ['シフォン'], set()) is None


def test_a_plan_leaves_them_and_the_last_other_guard_at_home():
    def senders(names):
        return {o.get('general') for o in replan.interim_candidates(memory(names)).values()}
    assert not {'シフォン', 'グレイ'} & senders(['シフォン', 'グレイ'])
    assert 'シフォン' not in senders(['シフォン', 'グレイ', 'ラズベリー'])


def test_the_hiring_goal_grows_by_their_number(monkeypatch):
    monkeypatch.setattr(economy, '_uncapped_recruit_target', lambda mem: 32)
    assert economy._recruit_target(memory(['グレイ', 'ラズベリー'])) == 20
    assert economy._recruit_target(memory(['グレイ', 'シフォン', 'エピィ'])) == 22


@pytest.mark.parametrize('enemy,side,kit,early', [
    ('ラクレット', 'attack', ['グリンボー'], True), ('ラクレット', None, ['ファバード'], True),
    ('ラクレット', 'defense', ['グリンボー'], False), ('ラクレット', 'attack', [], False)])
def test_the_box_is_opened_from_the_first_panel_against_an_egg(monkeypatch, enemy, side, kit, early):
    monkeypatch.setattr(battle, '_battle_context', lambda mem, ally: {'side': side, 'step': 'x'})
    monkeypatch.setattr(battle, '_resolve_opening_kit', lambda mem, cur: (kit, 'x'))
    panel = SimpleNamespace(ally='グレイ', enemy=enemy, ally_hp=60, enemy_hp=36)
    assert battle._opening_b_preempt_wanted({'chapter': 11}, panel) is early
