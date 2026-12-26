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


def test_a_read_only_roster_probe_survives_where_a_sortie_does_not():
    order = {'general': 'グレイ', 'source': 'タタール', 'target': 'ボイルド', 'cards': [],
             'after': None, 'purpose': 'attack'}
    probe = {**order, 'general': replan.MOVE_ANY_GENERAL, 'source_probe': True, 'roster_probe': True}
    mem = memory(['シフォン', 'グレイ'])
    plan = rta_chart.arrange(mem, {'sortie': order, 'probe_stuck_1': probe},
                             {'owned': mem['captured'], 'garrison': world(mem)['garrison']})
    assert [o for o in plan.values() if o.get('roster_probe') is True]
    assert not [o for o in plan.values() if o.get('source') == 'タタール' and o.get('roster_probe') is not True]


def test_the_last_other_general_does_not_leave_a_kept_one_alone():
    """Chapter 8 empties its castles, but おかざき must not be left to ショコラ."""
    mem = {'chapter': 8, 'captured': ['おかざき'], 'gold': 5000, '_records': []}
    world(mem)['garrison'] = {'おかざき': ['ショコラ', 'ゼウス', 'ココット']}
    first, second = [{**o, 'step': f'I:{n}'} for n, o in replan.interim_candidates(mem).items()
                     if o['source'] == 'おかざき']
    # Both are planned: one that has to wait does not take the other's turn.
    assert orders._ready(first, mem) and orders._ready(second, mem)
    world(mem)['garrison']['おかざき'].remove(first['general'])
    assert not orders._ready(second, mem)
    assert not rta_chart.last_beside_kept(mem, {**second, 'roster_probe': True})
    assert not rta_chart.last_beside_kept(mem, {**second, 'general': p.NAME, 'purpose': 'move'})
    world(mem)['garrison']['おかざき'].remove('ショコラ')
    assert not rta_chart.last_beside_kept(mem, second)          # nobody kept: it may be emptied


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


def test_the_boss_wave_names_everybody_who_may_leave():
    """g1841 2026-12-25 17:26: タタール had seven to spare and the plan named one of them."""
    from docich.hanjuku_speedrun import hanjuku_chart as chart
    army = ['グリッシーニ', 'セミヨン', 'ローズマリー', 'デーメーテール', 'ラクレット', 'ギー', 'マサラ', 'ショコラ']
    mem = memory([chart.HERO, *army])
    world(mem)['garrison']['アルマムーン'] = []
    mem['captured'] = [c for c in chart.castles(11) if not chart.is_boss_castle(c)]
    mem['rta_boss_open'] = 11
    sent = [o['general'] for o in replan.interim_candidates(mem).values()
            if o['source'] == 'タタール' and o['target'] == chart.boss_castle(11) and o['general'] in army]
    assert len(set(sent)) == len(sent) == 5 and 'ショコラ' not in sent      # two guards and the kept egg stay
