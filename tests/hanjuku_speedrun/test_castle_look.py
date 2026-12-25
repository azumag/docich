"""Owner 2026-12-25: after a launch, A on the target shows who holds the castle."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun import hanjuku_screen
from docich.hanjuku_speedrun.hanjuku.flows import castle_look
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.strategy import castle_roster, kit, rta_chart

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku'


class Screen:
    text = ''
    lines = ()

    def __init__(self, kind):
        self.kind = kind


def panel(name):
    return hanjuku_screen.parse(read_png(FIXTURES / f'g1841-castle-look-{name}.png').resized())


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def buttons(actions):
    return [action['buttons'][0] for action in actions]


def armed(target, **order):
    mem = {'chapter': 12, 'tick': 100, 'month': '13-9'}
    castle_look.arm(mem, {'target': target, 'purpose': 'attack', **order})
    return mem


def test_the_panel_is_opened_read_and_closed():
    mem = armed('ディランダ')
    assert buttons(castle_look.step(Screen('map'), mem)) == ['a']
    assert castle_look.step(Screen('unknown'), mem) == []
    assert buttons(castle_look.step(panel('diranda-3'), mem)) == ['b']
    row = castle_roster.record(mem, 'ディランダ')     # map pixels hide the end of the name
    assert row['names'] == ['バランタイン', 'ラビオリ', 'ヘーゼル'] and row['complete']
    assert row['eggs'] == ['バランタイン', 'ヘーゼル']
    assert castle_look.step(Screen('unknown'), mem) == []
    assert castle_look.step(Screen('map'), mem) is None
    assert castle_look.step(Screen('map'), mem) is None


def test_a_list_longer_than_the_panel_is_scrolled():
    mem = armed('バラタリア')
    castle_look.step(Screen('map'), mem)
    assert buttons(castle_look.step(panel('baratalia-5-top'), mem)) == ['down']
    assert buttons(castle_look.step(panel('baratalia-5-end'), mem)) == ['b']
    row = castle_roster.record(mem, 'バラタリア')
    assert row['names'] == ['レモン', 'カミュ', 'タルタル', 'カシス', 'ブラウニー'] and row['complete']
    assert 'タルタル' not in row['eggs'] and row['eggs'] == ['レモン', 'カミュ', 'カシス']   # ブラウニー's is rotten


def test_the_next_army_is_planned_against_the_list():
    mem = armed('ディランダ')
    castle_look.step(Screen('map'), mem)
    castle_look.step(panel('diranda-3'), mem)
    order = {'target': 'ディランダ', 'purpose': 'attack'}
    assert kit._sortie_defender(mem, order) == 'ヘーゼル'
    assert rta_chart._egg_defender(mem, 'ディランダ') == 'ヘーゼル'
    assert not rta_chart.eggless_castle(mem, 'ディランダ')
    castle_roster.note_fight(mem, 'ディランダ', 'ヘーゼル', 0)
    assert rta_chart._egg_defender(mem, 'ディランダ') == 'バランタイン'
    castle_roster.note_fight(mem, 'ディランダ', 'バランタイン', 0)
    assert rta_chart._egg_defender(mem, 'ディランダ') is None
    assert rta_chart.eggless_castle(mem, 'ディランダ')    # only ラビオリ, without an egg
    mem['captured'] = ['ディランダ']
    assert castle_roster.record(mem, 'ディランダ') is None


def test_moves_the_boss_and_a_fresh_list_need_no_look():
    assert castle_look.step(Screen('map'), armed('ディランダ', purpose='move')) is None
    assert castle_look.step(Screen('map'), armed('ボス')) is None
    mem = {'chapter': 12, 'tick': 100}
    castle_roster.store(mem, 'ディランダ', ['ラビオリ'], [], complete=True)
    castle_look.arm(mem, {'target': 'ディランダ'})
    assert castle_look.step(Screen('map'), mem) is None
    mem['tick'] += castle_look.FRESH_TICKS
    castle_look.arm(mem, {'target': 'ディランダ'})
    assert buttons(castle_look.step(Screen('map'), mem)) == ['a']


def test_a_battle_or_a_silent_map_ends_the_look():
    mem = armed('ディランダ')
    castle_look.step(Screen('map'), mem)
    assert castle_look.step(Screen('defense_started'), mem) is None
    assert 'castle_look' not in (mem.get('flow') or mem)
    mem = armed('ディランダ')
    seen = [castle_look.step(Screen('map'), mem) for _ in range(castle_look.UNREAD_LIMIT + 2)]
    assert buttons(seen[0]) == ['a'] and [] in seen and seen[-1] is None


def test_orders_written_before_the_look_are_planned_again():
    from docich.hanjuku_speedrun.hanjuku.state.regions import plan
    for target, kept in (('ディランダ', False), ('ラグナグ', True)):
        mem = armed('ディランダ')
        plan(mem).update(active='A:1', orders={'A:0': 'launched'}, chart_plan={
            'source': 'mechanical', 'orders': [{'step': 'A:0', 'target': 'ディランダ', 'purpose': 'attack'},
                                               {'step': 'A:1', 'target': target, 'purpose': 'attack'}]})
        castle_look.step(Screen('map'), mem)
        castle_look.step(panel('diranda-3'), mem)
        assert (plan(mem)['chart_plan'] is not None) is kept
        assert (plan(mem)['active'] == 'A:1') is kept


def test_a_dropped_plan_is_rebuilt_while_a_launch_is_unconfirmed(monkeypatch):
    """g1841 18:55-19:10: the unconfirmed launch stood as the order and L+R ran."""
    from docich.hanjuku_speedrun.hanjuku.flows import map as map_flow
    from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Screen as Real
    from docich.hanjuku_speedrun.hanjuku.state.regions import plan, world
    mem = {'chapter': 12, 'tick': 1000, 'month': '13-11', 'select_focus_tick': 999, 'world_map_tick': 999,
           'captured': ['ブラックランド']}
    plan(mem).update(active=None, chart_plan=None, orders={'A:0': 'launched_unconfirmed'})
    world(mem)['sorties'] = {'A:0': {'general': 'ナストリーニ', 'source': 'アルマムーン', 'tick': 900,
                                     'status': 'launched_unconfirmed', 'planned_target': 'アファニア'}}
    world(mem)['launched_orders'] = {'A:0': {'step': 'A:0', 'general': 'ナストリーニ', 'source': 'アルマムーン',
                                             'target': 'アファニア', 'purpose': 'attack', 'cards': [], 'after': None}}
    rebuilt = []
    monkeypatch.setattr(map_flow, '_off_chart', lambda mem: rebuilt.append(1))
    monkeypatch.setattr(map_flow.rta_chart, 'hands_off', lambda mem, order: True)
    monkeypatch.setattr(map_flow, 'next_order', lambda mem: None)
    map_flow.map_step(Real([], None, '', kind='map'), mem, None)
    assert rebuilt


def test_brownie_is_fought_without_cards():
    from docich.hanjuku_speedrun.hanjuku.judgment import battle
    cur = {'ally': 'ローズマリー', 'enemy': 'ブラウニー', 'ally_hp': 49, 'enemy_hp': 5, 'side': 'attack'}
    assert battle._card_advantage_conservation({}, cur, 'ファバード') is not None
    weak = {**cur, 'enemy': 'キャンディー', 'enemy_hp': 26}      # an egg worth stopping, however weak he is
    assert battle._card_advantage_conservation({}, weak, 'イッテツーン') is None


@pytest.mark.parametrize('number, ring', [(1, (112.5, 135.0)), (2, (66.0, 106.5)), (3, (67.0, 110.5))])
def test_the_blinking_lake_is_not_the_chapter_12_cursor(number, ring):
    from docich.hanjuku_speedrun.hanjuku.os_layer.readers import world_cursor
    frame = read_png(FIXTURES / f'g1841-ch12-world-ring-lake-{number}.png').resized()
    assert world_cursor(frame, 12) == ring      # (129, 126) is the lake


def test_a_name_written_with_a_blank_is_still_a_general():
    class Line:
        def __init__(self, y, text):
            self.y, self.text = y, text

        def span(self, left, right):
            return self.text

    page = Screen('castle_info')
    page.lines = [Line(31, 'ファンゴル'), Line(79, 'しょうぐん   2 めい'),
                  Line(95, 'ラ ターシュ  \ufffd \ufffd'), Line(111, 'グレナデン')]
    page.text = 'ファンゴル'
    castle, count, names, eggs = castle_look.read_page(page, {'chapter': 12}, 'ファンゴル')
    assert (castle, count, names, eggs) == ('ファンゴル', 2, ['ラ ターシュ', 'グレナデン'], ['ラ ターシュ'])
