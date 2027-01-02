"""Camps left beside a finished 四季王 are fetched (owner 2026-12-24)."""
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku.flows import map as map_flow
from docich.hanjuku_speedrun.hanjuku.flows import recall, site_camps
from docich.hanjuku_speedrun.hanjuku.os_layer import navigation, readers
from docich.hanjuku_speedrun.hanjuku.os_layer.commands import pad
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Screen
from docich.hanjuku_speedrun.hanjuku.state.regions import flow as _flow
from docich.hanjuku_speedrun.hanjuku.strategy import orders

SITE = '四季王城(南東)'
MAP = SimpleNamespace(kind='map')
FRAME = object()


@pytest.fixture
def field(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    seen = {'camps': [], 'goals': [], 'move': [{'type': 'pad', 'buttons': ['right']}]}
    monkeypatch.setattr(readers, 'own_camps', lambda frame: seen['camps'])

    def nav(screen, mem, frame, goal):
        seen['goals'].append(goal)
        return seen['move']

    def start(screen, mem, frame):
        _flow(mem)['recall'] = {'stage': 'to_camp'}
        return [{'type': 'pad', 'buttons': ['a']}]

    monkeypatch.setattr(orders, 'order_dispatch_starved', lambda mem: False)
    monkeypatch.setattr(navigation, 'nav_step', nav)
    monkeypatch.setattr(recall, 'camp_recall_step', start)
    return seen


def memory(**row):
    return {'chapter': 4, 'tick': 1000, 'season_sites': {
        SITE: {'state': 'closed', 'camp': 18, 'chapter': 4, 'last_read_tick': 990, **row}}}


def test_the_cursor_walks_to_the_camp_and_the_recall_takes_over_for_both(field):
    mem = memory()
    assert site_camps.step(MAP, mem, FRAME) == field['move']
    assert field['goals'] == [list(chart.castles(4)[SITE])]
    field['camps'] = [{'target': (100, 100)}]
    assert site_camps.step(MAP, mem, FRAME)[0]['buttons'] == ['a']
    assert site_camps.step(MAP, mem, FRAME) is None          # the recall owns the field
    _flow(mem).pop('recall')
    field['camps'] = []
    assert site_camps.step(MAP, mem, FRAME) is None          # the reading is older than the recall
    mem['tick'] += 30
    mem['season_sites'][SITE]['last_read_tick'] = mem['tick']
    assert site_camps.step(MAP, mem, FRAME) == field['move']  # the second tent
    field['move'] = 'arrived'
    assert site_camps.step(MAP, mem, FRAME) is None
    assert site_camps.step(MAP, mem, FRAME) is None          # nobody left: no new trip
    mem['tick'] += site_camps.RETRY_TICKS
    assert 'trip' not in mem[site_camps.KEY]
    field['move'] = [{'type': 'pad', 'buttons': ['right']}]
    assert site_camps.step(MAP, mem, FRAME) is None          # same old whole-map reading
    mem['season_sites'][SITE]['last_read_tick'] = mem['tick']
    assert site_camps.step(MAP, mem, FRAME) == field['move']


def test_no_trip_without_a_camp_or_while_the_field_is_busy(field, monkeypatch):
    assert site_camps.step(MAP, memory(camp=0), FRAME) is None
    assert site_camps.step(MAP, memory(state='open'), FRAME) is None
    assert site_camps.step(MAP, {**memory(), 'castle_jump': {'step': 'x'}}, FRAME) is None
    assert site_camps.step(MAP, {**memory(), 'chapter': 5}, FRAME) is None
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    assert site_camps.step(MAP, memory(), FRAME) is None


def test_a_trip_with_no_known_position_gives_the_map_back(field):
    # g2059 2027-01-02 08:51:37: a defense cleared the cursor and the trip held the map.
    mem = memory()
    assert site_camps.step(MAP, mem, FRAME) == field['move']
    walk, field['move'] = field['move'], None
    assert site_camps.step(MAP, mem, FRAME) is None
    assert site_camps.on_trip(mem)
    field['move'] = walk                                     # the map step found the place again
    assert site_camps.step(MAP, mem, FRAME) == walk


def test_a_trip_that_never_arrives_is_bounded(field):
    mem = memory()
    for _ in range(site_camps.READ_LIMIT):
        assert site_camps.step(MAP, mem, FRAME) == field['move']
    assert site_camps.step(MAP, mem, FRAME) is None
    assert mem[site_camps.KEY]['done'][SITE]['recalled'] is False


def beaten(tick, **row):
    """The king's defeat was read in battle; the whole map has not closed the site yet."""
    return {**memory(**{'state': 'open', **row}),
            'boss_victories': {'スプリミリョーネ': {'site': SITE, 'chapter': 4, 'tick': tick}}}


def test_the_first_reading_after_the_measured_defeat_is_enough(field):
    # g2059 2027-01-02: beaten 08:34:26, tent read 08:34:48, closed only 08:42:49.
    assert site_camps.step(MAP, beaten(tick=980), FRAME) == field['move']


def test_a_tent_read_before_the_defeat_or_another_kings_defeat_is_not_enough(field):
    assert site_camps.step(MAP, beaten(tick=995), FRAME) is None
    other = beaten(tick=980)
    other['boss_victories']['スプリミリョーネ']['site'] = '四季王城(北西)'
    assert site_camps.step(MAP, other, FRAME) is None
    assert site_camps.step(MAP, beaten(tick=980, camp=0), FRAME) is None


@pytest.mark.parametrize('blocker,moves', [('boss_sites_wave_wait', True), (None, False)])
def test_a_starved_dispatch_takes_the_map_only_when_an_order_can_start(
        field, monkeypatch, blocker, moves):
    monkeypatch.setattr(orders, 'order_dispatch_starved', lambda mem: True)
    monkeypatch.setattr(orders, '_pending_dispatch_orders', lambda mem: [{'step': '4-B1'}])
    monkeypatch.setattr(orders, 'order_start_blocker', lambda order, mem, **kw: blocker)
    assert site_camps.step(MAP, memory(), FRAME) == (field['move'] if moves else None)


@pytest.mark.parametrize('extra', [
    {'world': {'garrison': {'ビクトリア': ['どうし', 'クランベリー', 'エピィ']}}},
    {'recruit_verification': {'placement': 'unclassified'}},
])
def test_generals_who_can_march_leave_before_the_trip_but_only_for_a_while(field, extra):
    mem = {**memory(), **extra}
    assert site_camps.step(MAP, mem, FRAME) is None
    mem['tick'] += site_camps.SPARE_WAIT_TICKS - 1
    assert site_camps.step(MAP, mem, FRAME) is None
    mem['tick'] += 1
    assert site_camps.step(MAP, mem, FRAME) == field['move']


def test_recruits_who_join_during_a_trip_leave_first(field):
    # g2059 2027-01-02 08:48:43: a trip begun before the month kept the field.
    mem = memory()
    assert site_camps.step(MAP, mem, FRAME) == field['move']
    mem['recruit_verification'] = {'placement': 'unclassified'}
    assert site_camps.step(MAP, mem, FRAME) is None
    assert not site_camps.on_trip(mem)
    mem['tick'] += site_camps.SPARE_WAIT_TICKS
    assert site_camps.step(MAP, mem, FRAME) == field['move']
    assert site_camps.step(MAP, mem, FRAME) == field['move']     # waited once, not again


RECRUITS = {'month': '4-5', 'recruit_verification': {'placement': 'unclassified', 'candidates': []},
            'country_general_count': {'count': 15, 'scope': [4, '4-5'], 'joined': ['フェットチーネ', 'フェデリーニ']},
            'general_rejoined_at': {'フェットチーネ': 700, 'フェデリーニ': 720}}


@pytest.mark.parametrize('stations,garrison,moves', [
    # g2059 2027-01-02 09:34: both had marched to a king, the record stayed open.
    ({'フェットチーネ': {'castle': None, 'tick': 900}, 'フェデリーニ': {'castle': None, 'tick': 950}}, {}, True),
    ({'フェットチーネ': {'castle': None, 'tick': 900}}, {'ビクトリア': ['どうし', 'フェデリーニ']}, True),
    ({'フェットチーネ': {'castle': None, 'tick': 900}}, {}, False),        # one is still unplaced
    ({'フェットチーネ': {'castle': None, 'tick': 900}, 'フェデリーニ': {'castle': None, 'tick': 710}},
     {}, False),                                                           # he left before he rejoined
])
def test_recruits_who_marched_or_were_listed_no_longer_hold_the_trip(field, stations, garrison, moves):
    mem = {**memory(), **RECRUITS, 'general_station': stations, 'world': {'garrison': garrison}}
    assert site_camps.step(MAP, mem, FRAME) == (field['move'] if moves else None)


def test_last_months_recruit_names_prove_nothing_about_this_months(field):
    mem = {**memory(), **RECRUITS, 'month': '4-6', 'general_station': {
        name: {'castle': None, 'tick': 900} for name in ('フェットチーネ', 'フェデリーニ')}}
    assert site_camps.step(MAP, mem, FRAME) is None


def test_the_estimated_month_end_does_not_hold_the_trip(field):
    # g2059 2027-01-02 09:33: L+R for the rest of the month beside an unfetched winner.
    mem = {**memory(), 'month_start_tick': 200, 'month_durations': [427, 344, 832]}
    assert recall._month_end_soon(mem)
    assert site_camps.step(MAP, mem, FRAME) == field['move']


def test_the_hero_and_one_guard_do_not_hold_the_trip(field):
    mem = {**memory(), 'world': {'garrison': {'ビクトリア': ['どうし', 'エピィ'], 'アルカ': ['ココット']}}}
    assert site_camps.step(MAP, mem, FRAME) == field['move']


@pytest.mark.parametrize('trip,blocker,starved,month_end,starts', [
    (True, 'boss_sites_wave_wait', True, False, True),     # nothing can start: fetch the tent in view
    (True, None, True, False, False),                      # an order can start: it takes the map first
    (False, 'boss_sites_wave_wait', True, False, False),   # an ordinary recall still yields (docich#5077)
    (True, 'boss_sites_wave_wait', True, True, True),      # the estimated month end does not stop a trip
    (False, 'boss_sites_wave_wait', False, True, False),   # it does stop an ordinary recall
    (False, 'boss_sites_wave_wait', False, False, True),
])
def test_the_recall_begins_at_the_tent_while_no_order_can_start(
        monkeypatch, trip, blocker, starved, month_end, starts):
    monkeypatch.setattr(orders, '_pending_dispatch_orders', lambda mem: [{'step': '4-B1'}])
    monkeypatch.setattr(orders, 'order_start_blocker', lambda order, mem, **kw: blocker)
    for module in (orders, recall):
        monkeypatch.setattr(module, 'order_dispatch_starved', lambda mem: starved)
    monkeypatch.setattr(recall, '_month_end_soon', lambda mem: month_end)

    class Reached(Exception):
        pass

    def camps_read(mem, camps):
        raise Reached
    monkeypatch.setattr(recall, '_filter_recall_skip', camps_read)
    mem = {'chapter': 4, 'tick': 1000}
    if trip:
        mem[site_camps.KEY] = {'chapter': 4, 'done': {}, 'trip': {'site': SITE, 'reads': 1}}
    screen = SimpleNamespace(kind='map', marker=None)
    if starts:
        with pytest.raises(Reached):
            recall._camp_recall_step(screen, mem, FRAME, observed_camps=[{'target': (1, 1)}])
    else:
        assert recall._camp_recall_step(
            screen, mem, FRAME, observed_camps=[{'target': (1, 1)}]) is None


def test_a_recall_begun_by_another_flow_ends_the_trip(field):
    # g2059 2027-01-02 08:48:54: the recall took the tent on the way, and the
    # cursor kept walking back to the corner after it.
    mem = memory()
    assert site_camps.step(MAP, mem, FRAME) == field['move']
    site_camps.note_recall(mem)
    assert site_camps.step(MAP, mem, FRAME) is None
    assert mem[site_camps.KEY]['done'][SITE]['recalled'] is True
    assert not site_camps.on_trip(mem)
    site_camps.note_recall(mem)                               # outside a trip: nothing to mark
    assert 'trip' not in mem[site_camps.KEY]


OWNED = ['アルカ', 'アルマムーン', 'ネクスドリア', 'ビクトリア', 'フヌイヌム']
PICKER = Screen([], None, '', kind='map_target', marker=(118, 100))
VIEW = Screen([], None, '', kind='world_map')


class Picture:
    """A distinct frame per observation; the readers are stubbed."""

    def __init__(self, serial=0):
        self.serial = serial

    def digest(self):
        return f'frame-{self.serial}'


@pytest.fixture
def at_tent(monkeypatch):
    """いどう was chosen at a tent with no roof in view and nothing measured."""
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    monkeypatch.setattr(recall, 'castle_roofs', lambda *_a, **_k: [])
    monkeypatch.setattr(recall, '_cliff_detour_step', lambda *_a: None)

    def build(chapter=4, owned=OWNED, **state):
        mem = {'chapter': chapter, 'tick': 100, '_records': [], 'captured': list(owned)}
        _flow(mem)['recall'] = {'stage': 'dest', 'steps': 1, 'target': [124, 96], **state}
        return mem
    return build


def view_at(monkeypatch, cell):
    ox, oy = navigation.Y_JUMP_OFFSET[4]
    monkeypatch.setattr(navigation, 'world_cursor',
                        lambda *_a, **_k: cell and (cell[0] / 8 + ox, cell[1] / 8 + oy))
    monkeypatch.setattr(navigation, 'world_flags', lambda *_a, **_k: {})


def test_a_tent_with_nothing_measured_goes_to_the_castle_nearest_to_it(monkeypatch, at_tent):
    # g2059 2027-01-02 08:48:59: A was pressed on the tent and nobody moved.
    mem = at_tent()
    assert orders._recall_goal(mem) is None
    assert recall._camp_recall_step(PICKER, mem, None) == [pad('y')]
    assert mem['y_jump']['goal'] == 'アルマムーン'            # only opens the view
    view_at(monkeypatch, (880, 168))                          # the tent below 四季王城(北東)
    map_flow.world_map_step(VIEW, mem, Picture(1))
    assert mem['y_jump']['goal'] == _flow(mem)['recall']['goal'] == 'フヌイヌム'
    view_at(monkeypatch, chart.castles(4)['フヌイヌム'])
    assert map_flow.world_map_step(VIEW, mem, Picture(2)) == [pad('a')]
    assert recall._camp_recall_step(PICKER, mem, None) == [pad('a')]
    done = _flow(mem)['recall']
    assert done['stage'] == 'await_dispatch' and done['goal'] == 'フヌイヌム'


def test_a_view_that_closes_unread_is_opened_once_more_and_names_no_castle(at_tent):
    mem = at_tent()
    for _ in range(recall.PROVISIONAL_VIEW_LIMIT):
        assert recall._camp_recall_step(PICKER, mem, None) == [pad('y')]
        assert mem['y_jumps']['RECALL:target'] == 1           # the next view is read like the first
        mem.pop('y_jump')                                     # closed before the cursor was read
    assert recall._camp_recall_step(PICKER, mem, None) == [pad('a')]
    done = _flow(mem)['recall']
    assert done['stage'] == 'await_dispatch' and done['goal'] is None
    assert not mem.get('roster_read_due')


@pytest.mark.parametrize('chapter,owned,state', [
    (11, ['アルマムーン', 'ジャンセニア'], {}),               # a cliff splits the chapter
    *[(4, OWNED, {key: True}) for key in ('picker_resumed', 'cliff_detour', 'hero')],
])
def test_recalls_the_view_cannot_aim_get_no_provisional_castle(at_tent, chapter, owned, state):
    mem = at_tent(chapter, owned, **state)
    assert recall._provisional_goal(mem, _flow(mem)['recall']) is None
    assert _flow(mem)['recall'].get('goal') is None
