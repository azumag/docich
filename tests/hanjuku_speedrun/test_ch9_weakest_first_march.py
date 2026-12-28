"""Chapter 9 marches and storms weakest general first (owner 2026-12-28).

「9わの行軍は、弱い順に将軍を送ると結果的に速いかもしれない」「全部弱い順にして」.
Until then the list order decided, and a wounded cursor general was swapped for
the healthiest one.
"""
from dataclasses import replace

import pytest

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun import hanjuku_policy as policy
from docich.hanjuku_speedrun import hanjuku_reference as reference
from docich.hanjuku_speedrun.hanjuku.state.regions import plan as _plan_region, world as _world
from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart

from .test_hanjuku_off_chart import _move_list
from .test_hanjuku_chapter9_cursor_order_sortie import _memory, _step, picks

NAMES = ['ゼウス', 'ミント', 'ジェラート']     # short of a full window: nothing to walk


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    monkeypatch.delenv(rta_chart.WEAKEST_MARCH_ENV, raising=False)


def weakest(names):
    return min(names, key=lambda name: reference.general_sortie_key(name, weakest_first=True))


def sent(mem):
    return (_plan_region(mem).get('general_override') or {}).get(mem['_test_step'])


def chosen(mem):
    """Who leaves, and the picks that led there: the cursor may need one look."""
    rows = [r for r in mem['_records'] if r.get('decision') == 'weakest_march_pick']
    return rows[-1]['general'] if rows else sent(mem)


@pytest.mark.parametrize('purpose', ['move', 'attack'])
def test_the_weakest_general_on_screen_goes_first(purpose):
    mem = _memory(purpose)
    names = sorted(NAMES, key=lambda n: n == weakest(NAMES))        # weakest last
    actions = _step(mem, names)
    assert chosen(mem) == weakest(NAMES)
    assert actions[0] == policy.pad('down')


@pytest.mark.parametrize('purpose', ['move', 'attack'])
def test_a_wounded_weakest_general_is_sent_and_not_swapped(purpose):
    """The healthier swap would send the cursor back up and never settle."""
    mem = _memory(purpose)
    low = weakest(NAMES)
    full = reference.general_strength(low)[0]
    _world(mem)['general_hp'] = {
        low: {'hp': max(1, full * 4 // 10), 'max': full, 'tick': 1},
        **{n: {'hp': reference.general_strength(n)[0], 'max': reference.general_strength(n)[0], 'tick': 1}
           for n in NAMES if n != low}}
    actions = _step(mem, [low, *[n for n in NAMES if n != low]])
    assert actions == [policy.pad('a')]
    assert sent(mem) == low
    assert not [r for r in mem['_records'] if r.get('decision') in ('full_hp_leader', 'healthy_mover_pick')]


def test_a_spent_general_attacks_last():
    mem = _memory('attack')
    low = weakest(NAMES)
    _world(mem)['general_hp'] = {low: {'hp': 1, 'max': 99, 'tick': 1}}
    _step(mem, [low, *[n for n in NAMES if n != low]])
    assert chosen(mem) == weakest([n for n in NAMES if n != low])


def test_a_strong_general_worn_down_in_battle_counts_as_weak():
    """The battle reading is newer than the status panel."""
    from docich.hanjuku_speedrun.hanjuku.strategy.orders import _latest_hp
    mem = _memory('move')
    mem['general_statuses'] = {'statuses': {'ゼウス': {'hp': 90, 'observed_tick': 5}}}
    _world(mem)['general_hp'] = {'ゼウス': {'hp': 3, 'max': 99, 'tick': 9}}
    assert _latest_hp(mem, 'ゼウス') == 3
    mem['general_statuses']['statuses']['ゼウス']['observed_tick'] = 12
    assert _latest_hp(mem, 'ゼウス') == 90
    assert _latest_hp(mem, 'ミント') is None


def test_the_hero_under_the_cursor_is_passed_over():
    mem = _memory('move')
    actions = _step(mem, [chart.HERO, *NAMES[1:]])
    assert actions[0] == policy.pad('down')
    assert chosen(mem) == weakest(NAMES[1:])
    assert sent(mem) != chart.HERO


def test_the_hero_alone_is_still_never_sent():
    mem = _memory('move', general=chart.HERO)
    _step(mem, [chart.HERO])
    assert sent(mem) != chart.HERO


def test_the_chart_names_the_weakest_too():
    mem = _memory('move')
    assert rta_chart._pick(mem, rta_chart.ANY, NAMES, set()) == weakest(NAMES)
    boss = chart.boss_castle(9)
    assert rta_chart._pick(mem, rta_chart.ANY, NAMES, set(), boss) != weakest(NAMES)
    mem['chapter'] = 8
    assert rta_chart._pick(mem, rta_chart.ANY, NAMES, set()) != weakest(NAMES)


def test_the_switch_puts_the_list_order_back(monkeypatch):
    monkeypatch.setenv(rta_chart.WEAKEST_MARCH_ENV, 'list')
    mem = _memory('attack')
    names = sorted(NAMES, key=lambda n: n == weakest(NAMES))
    assert _step(mem, names) == [policy.pad('a')]
    assert sent(mem) == names[0]
    assert picks(mem)


def test_other_chapters_keep_their_order():
    assert not rta_chart.weakest_march({'chapter': 8})
    assert rta_chart.weakest_march({'chapter': 9})


class List:
    """A list screen of four rows that scrolls and stops at its last row."""

    def __init__(self, names):
        self.names, self.at, self.top = names, 0, 0

    def screen(self):
        y = 33 + 16 * (self.at - self.top)
        return replace(_move_list(self.names[self.top:self.top + 4]), hand=(122, y, 139, y + 12))

    def press(self, actions):
        """The name an A confirmed, if any."""
        for action in actions:
            for button in action.get('buttons') or ():
                if button == 'a':
                    return self.names[self.at]
                assert button in ('up', 'down'), actions
                self.at = min(max(self.at + (1 if button == 'down' else -1), 0), len(self.names) - 1)
                self.top = min(max(self.top, self.at - 3), self.at)
        return None


LONG = ['ゼウス', 'ミント', 'ジェラート', 'シナモン', 'マフィン', 'アルテミス', 'ポセイドン', 'カシュー', 'ヘルメス']


@pytest.mark.parametrize('purpose', ['move', 'attack'])
@pytest.mark.parametrize('where', [0, 4, 8])
def test_the_whole_list_is_compared_not_the_window(purpose, where):
    low = weakest(LONG)
    names = [n for n in LONG if n != low]
    names.insert(where, low)
    mem, view = _memory(purpose), List(names)
    for tick in range(20):
        mem['tick'] = tick + 1
        with chart.map_context(mem):
            gone = view.press(policy.deploy_step(view.screen(), mem))
        if gone:
            break
    assert gone == low == sent(mem)
    assert tick <= 7        # a walk down and back, one look less at the end
    assert mem['general_list_scan']['names'] == names


@pytest.mark.parametrize('lost', [0, 1, 2, 3])
def test_a_lost_batch_does_not_end_the_walk(lost):
    """A whole batch of presses without effect is no end when nothing ran short."""
    low = weakest(LONG)
    names = [*[n for n in LONG if n != low], low]
    mem, view = _memory('move'), List(names)
    for tick in range(20):
        mem['tick'] = tick + 1
        with chart.map_context(mem):
            actions = policy.deploy_step(view.screen(), mem)
        if tick == lost:
            continue                       # this batch never reached the game
        gone = view.press(actions)
        if gone:
            break
    assert gone == low


@pytest.mark.parametrize('start', [0, 1, 2])
def test_presses_lost_in_part_and_then_whole_do_not_end_the_walk(start):
    """A batch that ran short in the middle looks like the end of the list."""
    low = weakest(LONG)
    names = [*[n for n in LONG if n != low], low]
    mem, view = _memory('move'), List(names)
    for tick in range(24):
        mem['tick'] = tick + 1
        with chart.map_context(mem):
            actions = policy.deploy_step(view.screen(), mem)
        if tick == start:
            actions = actions[:-1]         # the last press never reached the game
        elif tick == start + 1:
            continue                       # nor did the next batch
        gone = view.press(actions)
        if gone:
            break
    assert gone == low


def test_a_front_recheck_keeps_reading_for_the_weakest():
    """The recheck takes over the second frame of the same walk."""
    low = weakest(LONG)
    names = [*[n for n in LONG if n != low], low]
    from . import test_hanjuku_chapter9_roster_recheck as recheck
    mem, view = recheck._memory(), List(names)
    begun = mem['tick']
    for tick in range(24):
        mem['tick'] = begun + tick
        with chart.map_context(mem):
            actions = policy.deploy_step(view.screen(), mem)
        if tick == 0:
            continue                       # the first batch never reached the game
        gone = view.press(actions)
        if gone:
            break
    assert gone == low


def test_a_front_recheck_that_begins_the_walk_reads_past_the_window():
    """Three residents and the hero fill the window of a front that needs four.

    The recheck itself starts this walk. When the game loses the first batch, the
    four unmoved rows were taken for the whole castle and the sortie was called off.
    """
    low = weakest(LONG)
    names = [chart.HERO, *[n for n in LONG if n != low], low]
    from . import test_hanjuku_chapter9_roster_recheck as recheck
    mem, view = recheck._memory(defended=True), List(names)
    begun, gone = mem['tick'], None
    for tick in range(24):
        mem['tick'] = begun + tick
        with chart.map_context(mem):
            actions = policy.deploy_step(view.screen(), mem)
        if tick == 0:
            continue                       # the first batch never reached the game
        gone = view.press(actions)
        if gone:
            break
    assert gone == low
    assert mem['general_list_scan']['names'] == names
