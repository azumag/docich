"""Owner 2026-12-15: 野営からの帰還はYマップで最寄りの自城（崖や障害物が挟まっている場合は除く）。

Live g1639 2026-12-15 02:46 UTC (chapter 12): ビーツ camped beside the central
enclosure, near world [544, 556]. No two unclipped roofs were in view, so
neither ``origin`` nor ``camp_world`` bound, and the monthly recall jumped to
アルマムーン (the hero's castle), the fifth nearest: ヘリオポリス is about
127 px from the camp, アルマムーン about 277 px.

いどう starts the destination marker on the camp, and the whole-map view
opens on that marker. The first cursor reading of the recall's first jump is
therefore the camp's own world cell. The jump is re-aimed from that cell
before its first move.
"""
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich import hanjuku_chart as chart
from docich.hanjuku.flows import map as map_flow
from docich.hanjuku.flows import recall as recall_flow
from docich.hanjuku.os_layer import navigation as nav
from docich.hanjuku.os_layer.commands import pad
from docich.hanjuku.state.regions import flow as _flow
from docich.hanjuku.strategy import orders
from docich.hanjuku_screen import Screen


WORLD = Screen([], None, '', kind='world_map')
CAMP = (544, 556)                 # g1639 2026-12-15, chapter 12
CAMP_SCREEN = [132, 115]          # the SELECT-centred tent of that recall
CH12_OWNED = ['ヘリオポリス', 'ブラックランド', 'アファニア', 'ワフェルダ', 'ラグナグ']


class Frame:
    """A distinct picture per observation; the readers are stubbed."""

    def __init__(self, serial=0):
        self.serial = serial

    def digest(self):
        return f'frame-{self.serial}'

    def png_bytes(self):
        return b''


def view_at(monkeypatch, cell, chapter=12):
    """Put the whole-map view's cursor on a world cell (None: still fading in)."""
    ox, oy = nav.Y_JUMP_OFFSET[chapter]
    cursor = None if cell is None else (cell[0] / 8 + ox, cell[1] / 8 + oy)
    monkeypatch.setattr(nav, 'world_cursor', lambda *_a, **_k: cursor)
    monkeypatch.setattr(nav, 'world_flags', lambda *_a, **_k: {})
    return cursor


def ch12_memory(captured=CH12_OWNED, **recall):
    """The g1639 shape: hero in アルマムーン, a monthly task recall, nothing measured."""
    mem = {'chapter': 12, 'tick': 244698, '_records': [], 'captured': list(captured),
           'garrison': {'アルマムーン': [chart.HERO]}}
    _flow(mem)['recall'] = {'stage': 'dest', 'steps': 1, 'target': list(CAMP_SCREEN),
                            'general': 'ビーツ', 'task_recall': True, **recall}
    return mem


def open_recall_jump(mem, goal):
    """The DEST picker's jump after いどう (first view of this picker)."""
    (mem.get('y_jumps') or {}).pop('RECALL:target', None)
    nav._start_y_jump(mem, {'step': 'RECALL'}, goal, 'target')
    _flow(mem)['recall']['goal'] = goal


def decisions(mem, name):
    return [r for r in mem['_records'] if r['decision'] == name]


def buttons(actions):
    return {button for action in actions for button in action.get('buttons', ())}


def test_the_live_camp_without_a_measured_cell_jumps_to_the_nearest_castle(monkeypatch):
    mem = ch12_memory()
    monkeypatch.setattr(recall_flow, 'castle_roofs', lambda *_a, **_k: [])
    # The bug: with nothing measured, the picker's jump opens on the hero's castle.
    picker = Screen([], None, '', kind='map_target', marker=tuple(CAMP_SCREEN))
    assert recall_flow._camp_recall_step(picker, mem, None) == [pad('y')]
    assert mem['y_jump']['goal'] == 'アルマムーン'
    assert mem['y_jumps']['RECALL:target'] == 1

    view_at(monkeypatch, CAMP)
    actions = map_flow.world_map_step(WORLD, mem, Frame(1))

    state = _flow(mem)['recall']
    assert state['camp_world'] == list(CAMP)
    assert state['camp_world_source'] == 'y_view'
    assert mem['y_jump']['goal'] == 'ヘリオポリス'
    assert state['goal'] == state['picker_goal'] == 'ヘリオポリス'
    # ヘリオポリス lies up and to the right of the camp; アルマムーン lies down.
    assert {'right', 'up'} <= buttons(actions)
    assert not {'down', 'left'} & buttons(actions)
    record = decisions(mem, 'camp_recall_goal_from_view')[-1]['observed_metric']
    assert record['from'] == 'アルマムーン' and record['goal'] == 'ヘリオポリス'
    assert record['camp_world'] == list(CAMP) and record['changed'] is True

    # The jump lands and confirms the new castle; the camp is not re-read.
    view_at(monkeypatch, chart.castles(12)['ヘリオポリス'])
    assert map_flow.world_map_step(WORLD, mem, Frame(2)) == [pad('a')]
    assert mem['y_jumped']['RECALL'] == 'ヘリオポリス'
    assert len(decisions(mem, 'camp_recall_goal_from_view')) == 1


def test_a_cell_measured_on_the_field_keeps_its_goal(monkeypatch):
    mem = ch12_memory(camp_world=[520, 820])
    open_recall_jump(mem, orders._recall_goal(mem))
    assert mem['y_jump']['goal'] == 'アルマムーン'
    view_at(monkeypatch, CAMP)

    actions = map_flow.world_map_step(WORLD, mem, Frame(1))

    assert mem['y_jump']['goal'] == 'アルマムーン'
    assert _flow(mem)['recall']['camp_world'] == [520, 820]
    assert 'camp_world_source' not in _flow(mem)['recall']
    assert not decisions(mem, 'camp_recall_goal_from_view')
    assert 'down' in buttons(actions)


def test_a_bound_origin_keeps_its_goal(monkeypatch):
    mem = ch12_memory(origin=[520, 820])
    open_recall_jump(mem, 'アルマムーン')
    view_at(monkeypatch, CAMP)

    assert recall_flow.rebind_recall_goal_from_view(mem, Frame(1)) is None
    assert mem['y_jump']['goal'] == 'アルマムーン'
    assert 'camp_world' not in _flow(mem)['recall']


def test_a_later_view_is_never_read_as_the_camp(monkeypatch):
    """A second view opens where the first jump stopped, not on the camp."""
    mem = ch12_memory()
    nav._start_y_jump(mem, {'step': 'RECALL'}, 'アルマムーン', 'target')
    nav._start_y_jump(mem, {'step': 'RECALL'}, 'アルマムーン', 'target')
    assert mem['y_jumps']['RECALL:target'] == 2
    view_at(monkeypatch, CAMP)

    map_flow.world_map_step(WORLD, mem, Frame(1))

    assert mem['y_jump']['goal'] == 'アルマムーン'
    assert 'camp_world' not in _flow(mem)['recall']
    assert not decisions(mem, 'camp_recall_goal_from_view')


def test_a_jump_that_already_moved_is_not_re_read(monkeypatch):
    mem = ch12_memory()
    open_recall_jump(mem, 'アルマムーン')
    mem['y_jump']['moves'] = 1
    view_at(monkeypatch, CAMP)

    assert recall_flow.rebind_recall_goal_from_view(mem, Frame(1)) is None
    assert mem['y_jump']['goal'] == 'アルマムーン'
    assert 'camp_world' not in _flow(mem)['recall']


@pytest.mark.parametrize('flag, value', [
    ('hero', True), ('gather', 'アルマムーン'), ('relay', {'cell': [508, 264]}),
    ('move_visible', True), ('cliff_detour', 'left'),
])
def test_routes_with_their_own_destination_are_left_alone(monkeypatch, flag, value):
    mem = ch12_memory(**{flag: value})
    open_recall_jump(mem, 'アルマムーン')
    view_at(monkeypatch, CAMP)

    assert recall_flow.rebind_recall_goal_from_view(mem, Frame(1)) is None
    assert mem['y_jump']['goal'] == 'アルマムーン'
    assert 'camp_world' not in _flow(mem)['recall']
    assert not decisions(mem, 'camp_recall_goal_from_view')


@pytest.mark.parametrize('flag', ['boss', 'boss_move'])
def test_a_boss_jump_is_never_turned_into_a_castle_return(monkeypatch, flag):
    mem = ch12_memory(**{flag: True})
    open_recall_jump(mem, chart.boss_castle(12))
    view_at(monkeypatch, CAMP)

    assert recall_flow.rebind_recall_goal_from_view(mem, Frame(1)) is None
    assert mem['y_jump']['goal'] == chart.boss_castle(12)

    # Even a boss goal whose recall lost its flag keeps the boss.
    _flow(mem)['recall'].pop(flag)
    assert recall_flow.rebind_recall_goal_from_view(mem, Frame(2)) is None
    assert mem['y_jump']['goal'] == chart.boss_castle(12)


def test_a_view_still_fading_in_is_read_on_the_next_frame(monkeypatch):
    mem = ch12_memory()
    open_recall_jump(mem, 'アルマムーン')
    view_at(monkeypatch, None)

    assert map_flow.world_map_step(WORLD, mem, Frame(1)) == []
    assert 'view_camp' not in mem['y_jump']
    assert mem['y_jump']['goal'] == 'アルマムーン'

    view_at(monkeypatch, CAMP)
    map_flow.world_map_step(WORLD, mem, Frame(2))
    assert mem['y_jump']['goal'] == 'ヘリオポリス'


def test_an_off_map_reading_is_not_taken_as_the_camp(monkeypatch):
    mem = ch12_memory()
    open_recall_jump(mem, 'アルマムーン')
    view_at(monkeypatch, (1600, 556))

    assert recall_flow.rebind_recall_goal_from_view(mem, Frame(1)) is None
    assert mem['y_jump']['goal'] == 'アルマムーン'
    assert 'camp_world' not in _flow(mem)['recall']


def test_a_castle_that_already_failed_this_camp_is_skipped_from_the_camp():
    """The replacement is nearest the camp, not nearest the failed castle."""
    mem = ch12_memory(captured=['アファニア', 'ワフェルダ', 'バラタリア'])
    _flow(mem)['recall_goal_failures'] = {'132,115': {'アファニア': 1}}
    recall = {'target': list(CAMP_SCREEN), 'camp_world': [420, 560]}
    # From the camp: ワフェルダ 131 px, バラタリア 156 px. From the failed
    # アファニア the old rule ranked バラタリア (160 px) before ワフェルダ (224 px).
    assert map_flow._goal_after_failures(mem, None, recall, 'アファニア') == 'ワフェルダ'


def test_the_view_reading_respects_the_failure_ledger(monkeypatch):
    mem = ch12_memory(captured=['アファニア', 'ワフェルダ', 'バラタリア'])
    _flow(mem)['recall_goal_failures'] = {'132,115': {'アファニア': 1}}
    open_recall_jump(mem, 'アルマムーン')
    view_at(monkeypatch, (420, 560))

    assert recall_flow.rebind_recall_goal_from_view(mem, Frame(1)) == 'ワフェルダ'
    assert mem['y_jump']['goal'] == 'ワフェルダ'


def test_a_fort_returns_to_the_castle_nearest_the_fort(monkeypatch):
    mem = ch12_memory(fort=True, fort_actor='ビーツ', camp_kind='dome')
    _flow(mem)['recall'].pop('task_recall')
    open_recall_jump(mem, orders._fort_recall_goal(mem, _flow(mem)['recall']))
    assert mem['y_jump']['goal'] == 'アルマムーン'      # no position: the home castle
    view_at(monkeypatch, CAMP)

    assert recall_flow.rebind_recall_goal_from_view(mem, Frame(1)) == 'ヘリオポリス'
    record = decisions(mem, 'camp_recall_goal_from_view')[-1]['observed_metric']
    assert record['fort'] is True


def test_chapter9_cliff_west_camp_never_returns_across_the_cliff(monkeypatch):
    """イデ！ is nearest but behind the cliff wall; ドンドン is the nearest reachable."""
    road = chart.corridor(9)
    mem = {'chapter': 9, 'tick': 127000, '_records': [], 'captured': list(road[1:]),
           'world': {'garrison': {c: [] for c in road}, 'sorties': {}}}
    _flow(mem)['recall'] = {'stage': 'dest', 'steps': 1, 'target': [60, 60]}
    open_recall_jump(mem, 'アルマムーン')
    view_at(monkeypatch, (460, 420), chapter=9)

    assert recall_flow.rebind_recall_goal_from_view(mem, Frame(1)) == 'ドンドン'
    assert mem['y_jump']['goal'] == 'ドンドン'


def test_chapter9_cliff_filter_also_judges_from_camp_world_alone():
    road = chart.corridor(9)
    mem = {'chapter': 9, 'tick': 127000, '_records': [], 'captured': list(road[1:]),
           'world': {'garrison': {c: [] for c in road}, 'sorties': {}}}
    _flow(mem)['recall'] = {'stage': 'dest', 'camp_world': [460, 420], 'target': [60, 60]}
    assert orders._recall_goal(mem) == 'ドンドン'


def test_chapter11_back_half_camp_without_a_back_castle_keeps_the_relay_route(monkeypatch):
    """Every own castle is across the chasm: this view cannot walk the relay leg."""
    mem = {'chapter': 11, 'tick': 100, '_records': [], 'captured': ['タタール', 'タプロベイン'],
           'garrison': {'アルマムーン': [chart.HERO]}}
    _flow(mem)['recall'] = {'stage': 'dest', 'steps': 1, 'target': [134, 120],
                            'task_recall': True}
    open_recall_jump(mem, 'アルマムーン')
    view_at(monkeypatch, (250, 300), chapter=11)

    assert recall_flow.rebind_recall_goal_from_view(mem, Frame(1)) is None
    assert mem['y_jump']['goal'] == 'アルマムーン'
    record = decisions(mem, 'camp_recall_goal_from_view')[-1]['observed_metric']
    assert record['changed'] is False and record['relay'] == [508, 264]
    assert _flow(mem)['recall']['camp_world'] == [250, 300]


def test_the_already_open_y_route_view_is_re_aimed_too(monkeypatch):
    """docich#5105: いどう's field cursor opened the view blind (map_y_route)."""
    mem = ch12_memory(stage='y_route', goal='アルマムーン')
    view_at(monkeypatch, CAMP)

    actions = recall_flow._y_route_step(WORLD, mem, _flow(mem)['recall'], Frame(1))

    assert mem['y_jumps']['RECALL:target'] == 1
    assert mem['y_jump']['goal'] == 'ヘリオポリス'
    assert _flow(mem)['recall']['goal'] == 'ヘリオポリス'
    assert {'right', 'up'} <= buttons(actions)


def test_recall_position_reads_camp_world_then_origin():
    # camp_world is the tent itself; origin is only the cursor cell at bind
    # time, which at fresh detection can still sit at the hero's castle.
    assert orders._recall_position({'origin': [10, 20], 'camp_world': [30, 40]}) == [30, 40]
    assert orders._recall_position({'camp_world': [30.4, 39.6]}) == [30, 40]
    assert orders._recall_position({'origin': None, 'camp_world': (5, 6)}) == [5, 6]
    assert orders._recall_position({'origin': [10, 20]}) == [10, 20]
    for bad in ({}, None, {'camp_world': [True, 1]}, {'camp_world': [math.nan, 1]},
                {'camp_world': [math.inf, 1]}, {'camp_world': ['1', 2]},
                {'camp_world': [1, 2, 3]}):
        assert orders._recall_position(bad) is None


def _ch3_memory(recall, sorties=None):
    mem = {'chapter': 3, 'tick': 100, '_records': [],
           'captured': ['イーピヨル', 'コラダイン'],
           'world': {'garrison': {'アルマムーン': [chart.HERO]},
                     'sorties': sorties or {}}}
    _flow(mem)['recall'] = recall
    return mem


def test_camp_world_outranks_a_cursor_origin_left_at_the_hero_castle():
    """Detection-time origin can be the cursor at アルマムーン; the tent is camp_world."""
    alm = chart.castles(3)['アルマムーン']
    mem = _ch3_memory({'stage': 'dest', 'general': 'ゼウス',
                       'origin': list(alm), 'camp_world': [770, 640]})
    assert orders._recall_goal(mem) == 'イーピヨル'


def test_a_named_recall_without_a_measured_cell_uses_his_sortie_as_position():
    """The sortie-position proxy (#2907 direction b) fires for named recalls.

    Monthly task recalls carry no step list, so the proxy used to be dead and
    every position-less recall fell back to the hero's castle (アルマムーン).
    """
    mem = _ch3_memory(
        {'stage': 'dest', 'task_recall': True, 'general': 'ゼウス'},
        {'S1': {'general': 'ゼウス', 'source': 'アルマムーン',
                'target': 'イーピヨル', 'status': 'en_route'}})
    assert orders._recall_goal(mem) == 'イーピヨル'


def test_an_anonymous_recall_without_a_position_still_falls_back_to_the_hero_castle():
    mem = _ch3_memory(
        {'stage': 'dest', 'task_recall': True},
        {'S1': {'general': 'ゼウス', 'source': 'アルマムーン',
                'target': 'イーピヨル', 'status': 'en_route'}})
    assert orders._recall_goal(mem) == 'アルマムーン'
