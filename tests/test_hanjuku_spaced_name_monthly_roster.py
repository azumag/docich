"""v2146: ラ ターシュ ended every monthly roster walk (g1754 2026-12-22).

Her row read as 'ラ', so the highlighted page was not a roster any more, B
closed it, and after four reopens the month was given up. The repair queue was
built only by a finished walk: フリオニール, broken and in a castle at 15:31:57,
was never sent to the house.
"""
import pytest

from docich.hanjuku.flows import house, post_month_status as post
from docich.hanjuku.os_layer.commands import pad
from docich.hanjuku.os_layer.font import TextLine
from docich.hanjuku.os_layer.screen import Screen, _selected
from docich.hanjuku.state.regions import flow as _flow

NAMES = ['どうし', 'エダム', 'ラ ターシュ', 'ギー']


def cells(x, text):
    # The blank inside a name is an absent cell, as the font reader leaves it.
    return tuple((x + 8 * i, ch) for i, ch in enumerate(text) if ch != ' ')


def roster_page(index, names=NAMES):
    y = 39 + 16 * index
    lines = [TextLine(39 + 16 * i, cells(168, name)) for i, name in enumerate(names)]
    lines.append(TextLine(183, cells(24, 'Aボタンでステータスひょうじ')))
    hand = (146, y - 6, 166, y + 7)
    return Screen(lines, hand, 'Aボタンでステータスひょうじ', kind='text',
                  selected=_selected(lines, hand))


@pytest.mark.parametrize('index', range(len(NAMES)))
def test_every_highlighted_row_keeps_the_page_a_roster(index):
    screen = roster_page(index)
    assert screen.selected == NAMES[index]
    assert house.roster(screen) == NAMES


def test_a_misread_name_with_a_digit_is_still_not_a_roster():
    assert house.roster(roster_page(0, ['どうし', 'ギー1'])) is None


def test_her_status_heading_is_readable():
    screen = Screen([TextLine(39, cells(24, 'ラ ターシュ') + cells(88, 'しょうぐん'))],
                    None, '', kind='text')
    assert house.general_status_name(screen) == 'ラ ターシュ'


def broken_walk(name, *, tick=100, broken=True, dirty=()):
    mem = {'chapter': 12, 'tick': 100, 'month': '16-4', '_records': []}
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='roster', roster_reopens=post.MENU_RETRIES, started_tick=90,
                 dirty=list(dirty),
                 names=[name], phase_reads=post.ROSTER_OPEN_GRACE + 1,
                 statuses={name: {'location': 'castle', 'castle': 'ヘリオポリス',
                                  'broken': broken, 'hp': 67, 'max_hp': 67, 'tick': tick}})
    actions = post._reopen_overclosed_roster(mem, state, Screen([], None, '', kind='main_menu'))
    return actions, state


def test_a_walk_that_broke_off_still_repairs_the_strong_generals_it_read():
    actions, state = broken_walk('フリオニール')
    assert actions == [pad('b')]
    assert state['stage'] == 'process' and state['complete'] is False
    assert state['tasks'] == [{'kind': 'repair', 'name': 'フリオニール'}]


@pytest.mark.parametrize('kwargs', [
    {'name': 'コンポート'},                    # not a retreat-class general
    {'name': 'フリオニール', 'broken': False},
    {'name': 'フリオニール', 'tick': 10},      # read before this walk
    {'name': 'フリオニール', 'dirty': ['フリオニール']},  # fought after the read
    {'name': 'どうし'},                        # the hero never leaves for repair
], ids=['ordinary', 'intact', 'stale', 'dirty', 'hero'])
def test_a_walk_that_broke_off_queues_nothing_else(kwargs):
    actions, state = broken_walk(**kwargs)
    assert actions == [pad('b')] and state['stage'] == 'blocked'
