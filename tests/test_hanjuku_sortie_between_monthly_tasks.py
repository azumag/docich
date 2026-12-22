"""v2149: 第12話のボス攻略中は、月次の将軍別処理1件ごとに出撃を1件挟む。

g1754 2026-12-22 16:38-16:52: 当月の出撃が1件出た後は、帰還・修理の8件が防衛戦の
合間のマップを全て使い、奪還もボス波も始まらなかった。
"""
import pytest

from docich import hanjuku_chart as chart
from docich.hanjuku.flows import post_month_status as post
from docich.hanjuku.os_layer.screen import Screen
from docich.hanjuku.state.regions import flow, plan
from docich.hanjuku.strategy import orders

FIELD = Screen([], None, '', kind='map')


@pytest.fixture(autouse=True)
def _startable(monkeypatch):
    monkeypatch.setattr(orders, 'next_order', lambda mem: {'step': 'A:x:M1'})


def after_a_task(phase='ready', launches=1, chapter=12, result='house_flow_finished', **extra):
    mem = {'chapter': chapter, 'month': '16-6', 'tick': 100, '_records': [],
           'month_sorties': {'scope': [chapter, '16-6'], 'launches': launches},
           'boss_staging': {'chapter': 12, 'phase': phase, 'since': 0, 'started': 0,
                            'reverts': 0, 'hero_at': chart.hero_hub(12)}}
    post.arm(mem)
    state = flow(mem)['post_month_status']
    state.update(stage='process', job={'kind': 'recall', 'name': 'アクアビット'},
                 tasks=[{'kind': 'repair', 'name': 'フリオニール'}],
                 statuses={'フリオニール': {
                     'general': 'フリオニール', 'location': 'castle', 'broken': True,
                     'castle': chart.hero_hub(12), 'hp': 67, 'max_hp': 67, 'tick': 90}},
                 **extra)
    post._task_complete(mem, state, result=result)
    return mem, state


def yields(mem, state):
    before = int(state.get('floor_yields') or 0)
    result = post.step(FIELD, mem, None)
    return result is None and int(state.get('floor_yields') or 0) == before + 1


def test_a_finished_task_lets_one_sortie_go_before_the_next_task():
    mem, state = after_a_task()
    assert yields(mem, state)
    mem['month_sorties']['launches'] = 2        # it left: the repair is next
    assert not yields(mem, state)
    assert state['job']['name'] == 'フリオニール' and state['stage'] == 'task_menu'
    assert sum(r['decision'] == 'post_month_sortie_turn' for r in mem['_records']) == 1


def test_an_order_that_never_starts_gives_the_map_back_to_the_tasks():
    mem, state = after_a_task()
    seen = [yields(mem, state) for _ in range(post.SORTIE_FLOOR_IDLE_YIELDS + 1)]
    assert seen == [True] * post.SORTIE_FLOOR_IDLE_YIELDS + [False]


def test_the_monthly_cap_still_bounds_every_turn():
    mem, state = after_a_task()
    state['floor_yields'] = post.SORTIE_FLOOR_YIELDS
    assert not yields(mem, state)


@pytest.mark.parametrize('kwargs', [{'phase': 'gathering'}, {'chapter': 6}])
def test_other_phases_and_chapters_finish_their_tasks_first(kwargs):
    mem, state = after_a_task(**kwargs)
    assert 'sortie_turn_launches' not in state
    assert not yields(mem, state)


def test_a_launch_that_is_never_counted_returns_the_map_after_one_turn(monkeypatch):
    # A transfer or an unconfirmed departure never raises ``launches``.
    monkeypatch.setattr(post, '_sortie_movement_in_flight', lambda mem: True)
    mem, state = after_a_task()
    seen = [yields(mem, state) for _ in range(post.SORTIE_TURN_YIELDS + 1)]
    assert seen == [True] * post.SORTIE_TURN_YIELDS + [False]
    assert state['job']['name'] == 'フリオニール'


def test_every_turn_counts_toward_the_monthly_cap(monkeypatch):
    monkeypatch.setattr(post, '_sortie_movement_in_flight', lambda mem: True)
    mem, state = after_a_task()
    total = 0
    for _ in range(6):
        while yields(mem, state):
            total += 1
        state.update(stage='process', tasks=[{'kind': 'repair', 'name': 'フリオニール'}])
        post._task_complete(mem, state, result='house_flow_finished')
    assert total == post.SORTIE_FLOOR_YIELDS


@pytest.mark.parametrize('result', ['location_unverified', 'repair_disabled',
                                    'repair_source_unconfirmed', 'unknown_task',
                                    'recall_deferred_month_end'])
def test_a_task_dropped_without_input_opens_no_turn(result):
    mem, state = after_a_task(result=result)
    assert not yields(mem, state)
    assert state['job']['name'] == 'フリオニール'


def test_the_early_tasks_before_the_roster_walk_give_the_same_turn():
    mem, state = after_a_task(scan_after_tasks=True)
    assert yields(mem, state)
    mem['month_sorties']['launches'] = 2
    assert not yields(mem, state)
    assert state['job']['name'] == 'フリオニール'


@pytest.mark.parametrize('kind', ['castle_menu', 'general_list', 'card_select',
                                  'sortie_confirm', 'map_target'])
def test_the_sortie_menus_of_a_turn_are_left_to_the_sortie(kind):
    mem, state = after_a_task()
    assert yields(mem, state)
    plan(mem)['active'] = 'A:x:M1'
    assert post.step(Screen([], None, '', kind=kind), mem, None) is None
