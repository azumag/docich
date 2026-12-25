"""Boss marches that stopped at the door are sent in from their camp (v2263)."""
import pytest

from docich.hanjuku_speedrun.hanjuku import orchestrator
from docich.hanjuku_speedrun.hanjuku.flows import map as map_flow
from docich.hanjuku_speedrun.hanjuku.flows import recall as recall_flow
from docich.hanjuku_speedrun.hanjuku.os_layer import navigation as nav
from docich.hanjuku_speedrun.hanjuku.state.recall_phases import RecallStage
from docich.hanjuku_speedrun.hanjuku_screen import Screen


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def march(general, tick, status='en_route'):
    return {'general': general, 'source': 'アルマムーン', 'target': 'ボス',
            'status': status, 'tick': tick}


def memory(tick=1000, **sorties):
    return {'chapter': 6, 'tick': tick, '_records': [], 'world': {'sorties': sorties}}


def test_a_march_overdue_at_the_boss_is_looked_up_oldest_first():
    mem = memory(a=march('ライム', 300), b=march('ピオーネ', 200),
                 c=march('ラビオリ', 900), d=march('ココット', 100, 'arrived'))
    assert map_flow.boss_door_candidate(mem) == ('b', 'ピオーネ')
    assert map_flow.boss_door_candidate(mem) is None                 # one trip at a time
    mem['tick'] += map_flow.BOSS_DOOR_GAP
    assert map_flow.boss_door_candidate(mem) == ('a', 'ライム')
    mem['tick'] += map_flow.BOSS_DOOR_GAP
    assert map_flow.boss_door_candidate(mem) is None                 # both were just tried


def test_the_moving_boss_and_a_busy_plan_keep_their_own_flow():
    mem = memory(b=march('ピオーネ', 200))
    assert map_flow.boss_door_candidate({**mem, 'chapter': 9}) is None
    assert map_flow.boss_door_candidate({**mem, 'plan': {'active': 'x'}}) is None


def test_the_normal_chart_does_not_look_them_up(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    assert map_flow.boss_door_candidate(memory(b=march('ピオーネ', 200))) is None


def test_the_camp_under_the_cursor_is_opened_for_a_boss_move():
    mem = memory(b=march('ピオーネ', 200))
    screen = Screen([], None, '', kind='map')
    screen.cursor = screen.marker = (140, 120)
    actions = map_flow._enter_boss_from_camp(screen, mem, 'ピオーネ')
    state = mem['flow']['recall']
    assert [a['buttons'] for a in actions] == [['a']]
    assert state['stage'] == RecallStage.MENU and state['boss_move'] and state['goal'] == 'ボス'


def test_a_hand_left_on_greyed_rows_is_lifted_after_b_and_a_both_fail():
    mem = {'_records': []}
    screen = Screen([], None, '', kind='battle_menu')
    sent = []
    for _ in range(2 * orchestrator.BATTLE_MENU_HOLD_ADVANCE + 2):
        escape = orchestrator.battle_menu_hold_advance(
            screen, mem, [{'type': 'pad', 'buttons': ['b'], 'hold_ms': 67}], 'same')
        if escape:
            sent.append([a['buttons'][0] for a in escape])
    assert sent == [['a'], ['up'] * 4]


def test_a_general_with_an_egg_goes_first():
    mem = memory(a=march('ライム', 200), b=march('ピオーネ', 300))
    assert map_flow.boss_door_candidate(mem) == ('b', 'ピオーネ')


def camp_recall(monkeypatch, cell, status='en_route'):
    mem = memory(b=march('タピオカ', 200, status))
    mem.update(chapter=8, captured=['おかざき'],
               y_jump={'goal': 'おかざき', 'mode': 'target', 'step': 'RECALL', 'moves': 0, 'wait': 0,
                       'tick': 1000}, y_jumps={'RECALL:target': 1})
    mem['flow'] = {'recall': {'stage': 'dest', 'steps': 1, 'target': [112, 100], 'goal': 'おかざき'}}
    ox, oy = nav.Y_JUMP_OFFSET[8]
    monkeypatch.setattr(nav, 'world_cursor', lambda *_a, **_k: (cell[0] / 8 + ox, cell[1] / 8 + oy))
    monkeypatch.setattr(nav, 'world_flags', lambda *_a, **_k: {})
    recall_flow.rebind_recall_goal_from_view(mem, object())
    return mem['y_jump']['goal'], mem['flow']['recall'].get('boss_move')


def test_a_camp_at_the_boss_door_goes_in_instead_of_home(monkeypatch):
    """g1841 2026-12-25 04:04: [612, 552], next to the boss, was sent to おかざき."""
    assert camp_recall(monkeypatch, (612, 552)) == ('ボス', True)
    assert camp_recall(monkeypatch, (392, 600)) == ('おかざき', None)
    assert camp_recall(monkeypatch, (612, 552), 'arrived')[1] is None


def test_the_normal_chart_still_recalls_it(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    assert camp_recall(monkeypatch, (612, 552))[1] is None


def test_the_roster_is_opened_on_the_look_that_starts_the_trip():
    mem = memory(b=march('ピオーネ', 200))
    screen = Screen([], None, '', kind='map')
    looks = []
    for _ in range(3):
        looks.append(map_flow.general_jump_step(screen, mem, None))
        mem['tick'] += 1
    assert looks[0] and looks[0][0]['buttons'] == ['x']
    assert looks[1:] == [[], []]        # a second X would close the menu being drawn


@pytest.mark.parametrize('target, looks_max', [('じい17', 6), ('いない', 9)])
def test_the_roster_walk_reads_a_page_a_look(monkeypatch, target, looks_max):
    names = [f'じい{n}' for n in range(20)]
    monkeypatch.setattr(map_flow, '_global_roster_text', lambda screen: True)
    monkeypatch.setattr(map_flow, 'roster_list_batch', lambda screen, label: None)
    monkeypatch.setattr(map_flow, '_canonical_general', lambda name: name)
    mem = memory()
    mem['general_jump'] = {'general': target, 'phase': 'list', 'age': 0, 'total': 0, 'scrolls': 0}
    at = 0
    for look in range(1, 40):
        top = max(0, at - 7)
        rows = names[top:top + 8]
        monkeypatch.setattr(map_flow, '_options',
                            lambda screen, rows=rows: [(168, 39 + 16 * i, n) for i, n in enumerate(rows)])
        screen = Screen([], (146, 33 + 16 * (at - top), 166, 46), '', kind='general_list')
        screen.selected = names[at]
        if target in rows:
            break
        downs = [a for a in map_flow.general_jump_step(screen, mem, None) if a['type'] == 'pad']
        if 'general_jump' not in mem:
            break
        assert {a['buttons'][0] for a in downs} == {'down'} and len(downs) < 8
        at = min(at + len(downs), len(names) - 1)
    assert look <= looks_max
    if target == 'いない':
        assert mem['general_jump_skip'][target]['absent'] is True


@pytest.mark.parametrize('hand, button', [('レオンハルト', 'up'), ('ビーツ', None)])
def test_a_general_one_row_away_is_not_paged_past(monkeypatch, hand, button):
    """g1841 2026-12-25 23:39:06: ビーツ stood right above the hand."""
    rows = ['ビーツ', 'レオンハルト', 'カイン', 'サフラン']
    monkeypatch.setattr(map_flow, '_global_roster_text', lambda screen: True)
    monkeypatch.setattr(map_flow, '_options',
                        lambda screen: [(168, 55 + 16 * i, n) for i, n in enumerate(rows)])
    mem = memory()
    mem['general_jump'] = {'general': 'ビーツ', 'phase': 'list', 'age': 0, 'total': 0, 'scrolls': 30}
    screen = Screen([], (146, 65, 166, 78), '', kind='general_list')
    screen.selected = hand
    actions = map_flow.general_jump_step(screen, mem, None)
    assert [a['buttons'] for a in actions] == [[button or 'select']]
