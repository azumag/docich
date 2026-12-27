"""A castle nobody left, reached or fought in is not read again (owner 2026-12-28, g1906 chapter 4)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.strategy import orders, replan, routes, rta_chart
from .test_rta_chart import _chapter_four

HERO = 'どうし'
# g1906 2026-12-28 03:30: twelve generals in the country, five of them in our lists.
G1906 = {'アルカ': ['アルテミス'], 'アルマムーン': [], 'ネクスドリア': [], 'ビクトリア': [HERO],
         'フヌイヌム': ['ゼウス'], 'マラコビア': [], 'ミヒラギアン': ['ソーピニヨン']}
READ = 10000


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    monkeypatch.setattr(orders, '_hero_station', lambda mem, owned: 'ビクトリア')
    monkeypatch.setattr(routes, 'hero_station', lambda mem, owned=None: 'ビクトリア')


def _read(mem, castle, names):
    """A whole list read, as ``_observe_garrison`` books it."""
    world = mem['world']
    world['garrison'][castle], world['garrison_tick'][castle] = list(names), mem['tick']
    routes.note_roster_fresh(mem, castle, list(names))


def _mem():
    mem = _chapter_four({}, 12)
    mem['world'].update(garrison={}, garrison_tick={}, garrison_partial={})
    mem['tick'] = READ - 700
    for castle, names in G1906.items():
        _read(mem, castle, names)
    mem['rta_month_done_tick'] = READ - 100
    mem['tick'] = READ
    for castle, names in G1906.items():
        _read(mem, castle, names)
    mem['tick'] = READ + 500
    return mem


def _probe(mem):
    return replan._stale_boss_roster_probe(mem, 4, rta_chart.chart.castles(4), replan._owned(mem), set())


def _changed(mem):
    return {castle for castle in G1906 if routes.roster_may_have_changed(mem, castle)}


def test_untouched_castles_are_not_read_again():
    mem = _mem()
    assert _changed(mem) == set()
    assert _probe(mem) is None
    # The age of the list used to be the whole condition.
    mem['world']['garrison_fresh'] = {}
    assert _probe(mem) is not None


def test_the_heros_castle_is_not_read_every_month_without_a_joiner():
    mem = _mem()
    mem['rta_month_done_tick'] = READ + 400
    assert rta_chart.hidden_army(mem) is None
    orders._garrison_move(mem, 'ゼウス', source='フヌイヌム', target='ビクトリア')
    assert rta_chart.hidden_army(mem) == 'ビクトリア'


def test_a_joiner_opens_the_heros_list():
    mem = _mem()
    mem['world']['garrison'].pop('ビクトリア')
    routes.invalidate_roster_freshness(mem, 'ビクトリア')
    assert rta_chart.hidden_army(mem) == 'ビクトリア'


def test_the_last_chapters_army_is_read_until_a_month_brings_nobody():
    mem = _mem()
    home = 'ビクトリア'
    for month, names, wanted in ((1, ['A', 'B'], True), (2, ['A', 'B', 'C'], True), (3, ['A', 'B', 'C'], False)):
        mem['rta_month_done_tick'] = READ + 1000 * month
        mem['tick'] = READ + 1000 * month + 20
        _read(mem, home, [HERO, *names])
        mem['tick'] += 400                      # no month's end since: nobody new
        assert not routes.roster_may_have_changed(mem, home)
        mem['rta_month_done_tick'] = mem['tick'] - 10
        assert routes.roster_may_have_changed(mem, home) is wanted


def test_a_departure_and_a_defence_open_the_list():
    mem = _mem()
    orders._garrison_move(mem, 'アルテミス', source='アルカ')
    rta_chart.observe(mem, [{'decision': 'battle_result', 'side': 'defense', 'outcome': 'loss',
                             'ally': 'ソーピニヨン', 'enemy': 'キッシュ', 'castle': 'ミヒラギアン'}])
    assert _changed(mem) == {'アルカ', 'ミヒラギアン'}


def test_an_army_sent_to_attack_our_castle_is_looked_for():
    # 02:45-02:53: ココット and エシャロット, sent to フヌイヌム to attack, stood in its list.
    mem = _mem()
    routes.note_inbound(mem, 'ココット', 'ビクトリア', 'フヌイヌム')
    opens, until = mem['world']['garrison_inbound']['フヌイヌム']['ココット']
    mem['tick'] += 60
    _read(mem, 'フヌイヌム', ['ゼウス'])          # read before he can be there
    mem['world']['sorties'] = {}                  # and his row was retired
    assert 'フヌイヌム' not in _changed(mem)
    mem['tick'] = opens
    assert 'フヌイヌム' in _changed(mem) and _probe(mem)['source'] == 'フヌイヌム'
    _read(mem, 'フヌイヌム', ['ゼウス', 'ココット'])
    assert 'フヌイヌム' not in _changed(mem) and not mem['world']['garrison_inbound']
    routes.note_inbound(mem, 'ピオーネ', 'ビクトリア', 'フヌイヌム')
    until = mem['world']['garrison_inbound']['フヌイヌム']['ピオーネ'][1]
    mem['tick'] = until                           # never arrived: one read after the limit settles it
    assert 'フヌイヌム' in _changed(mem)
    _read(mem, 'フヌイヌム', ['ゼウス', 'ココット'])
    assert 'フヌイヌム' not in _changed(mem)


def test_a_march_on_a_king_leaves_nothing_at_the_king():
    mem = _mem()
    routes.note_inbound(mem, 'ゼウス', 'フヌイヌム', '四季王城(北東)')
    assert not any(rta_chart.chart.is_boss_castle(c) for c in mem['world']['garrison_inbound'])


def test_a_read_request_that_ran_out_still_allows_one_read():
    mem = _mem()
    mem['roster_read_due'] = {'マラコビア': mem['tick'] - routes.ROSTER_READ_DUE_TTL - 1}
    routes.roster_read_due(mem)                   # dropped unread
    assert _changed(mem) == {'マラコビア'}
    assert not mem['roster_read_due']


def test_a_list_read_by_the_old_version_is_read_once_more():
    mem = _mem()
    mem['world']['garrison_fresh']['アルカ'].pop('dry')
    assert _changed(mem) == {'アルカ'}


def test_the_live_list_keeps_the_names_it_had_before(monkeypatch):
    from docich.hanjuku_speedrun.hanjuku.flows import deploy
    from docich.hanjuku_speedrun.hanjuku_screen import Screen
    mem = _mem()
    mem['_records'] = []
    mem['rta_month_done_tick'] = mem['tick'] - 10
    order = {'step': 'P1', 'source': 'ビクトリア', 'target': '四季王城(北西)', 'general': '—', 'roster_probe': True}
    for names, dry in (([HERO, 'バジル'], False), ([HERO, 'バジル'], True)):
        monkeypatch.setattr(deploy, '_listed_generals', lambda *_: list(names))
        deploy._observe_garrison(Screen([], None, '', kind='general_list'), mem, order)
        assert mem['world']['garrison_fresh']['ビクトリア']['dry'] is dry
        mem['tick'] += 100
        mem['rta_month_done_tick'] = mem['tick'] - 10


def test_a_newcomer_first_seen_on_a_status_screen_still_counts_as_new():
    mem = _mem()
    row = mem['world']['garrison_fresh']['ビクトリア']
    row['dry'] = False
    mem['rta_month_done_tick'] = mem['tick'] - 10
    mem['world']['garrison']['ビクトリア'] = [HERO, 'A']         # the monthly status walk booked him
    _read(mem, 'ビクトリア', [HERO, 'A'])
    assert mem['world']['garrison_fresh']['ビクトリア']['dry'] is False


def test_an_army_lost_elsewhere_leaves_the_other_lists_alone():
    mem = _mem()
    for castle in G1906:
        orders._garrison_move(mem, 'アルテミス', source=castle, searched=True)
    assert _changed(mem) == {'アルカ'}


def test_a_march_nobody_made_is_forgotten():
    mem = _mem()
    routes.note_inbound(mem, 'ココット', 'ビクトリア', 'フヌイヌム')
    routes.forget_inbound(mem, 'ココット')
    mem['tick'] += 5000
    assert _changed(mem) == set()


def test_marches_from_before_the_record_are_taken_over():
    mem = _mem()
    mem['world'].pop('garrison_inbound')
    mem['world']['sorties'] = {'A:1': {'general': 'ココット', 'source': 'ビクトリア', 'target': 'フヌイヌム',
                                       'status': 'en_route', 'purpose': 'attack', 'tick': mem['tick'] - 100}}
    _read(mem, 'フヌイヌム', ['ゼウス'])
    mem['tick'] += 300
    assert 'フヌイヌム' in _changed(mem)


def _road():
    castles = list(rta_chart.chart.corridor(9))
    mem = {'chapter': 9, 'tick': 1000, 'captured': castles, 'lost': [],
           'world': {'garrison': {}, 'garrison_tick': {}, 'sorties': {}}}
    for castle in castles:
        _read(mem, castle, [])
    return mem, castles


def test_a_road_march_may_stop_in_every_castle_on_the_road():
    mem, castles = _road()
    routes.note_inbound(mem, 'ギー', castles[0], castles[3])
    assert set(mem['world']['garrison_inbound']) == set(castles[1:4])
    routes.note_inbound(mem, 'ギー', castles[-3], rta_chart.chart.boss_castle(9))
    assert set(mem['world']['garrison_inbound']) == set(castles[-2:])


def test_a_request_in_the_screens_spelling_reaches_the_castle():
    mem, _ = _road()
    front = 'イデ！'
    assert not routes.roster_may_have_changed(mem, front)
    mem['roster_read_due'] = {'イデ!': mem['tick']}
    assert routes.roster_may_have_changed(mem, front)
    mem['roster_read_due'] = {'イデ!': mem['tick'] - routes.ROSTER_READ_DUE_TTL - 1}
    assert routes.roster_may_have_changed(mem, front) and not mem['roster_read_due']


def test_the_records_survive_the_state_file():
    import json
    mem = _mem()
    routes.note_inbound(mem, 'ココット', 'ビクトリア', 'フヌイヌム')
    mem = json.loads(json.dumps(mem))
    mem['tick'] += 600
    assert _changed(mem) == {'フヌイヌム'}


def test_the_boss_wave_rereads_an_old_front_list_only_after_a_march_there(monkeypatch):
    from docich.hanjuku_speedrun import hanjuku_chart as chart
    from .test_hanjuku_boss_stale_front_roster import CH9, FRONT, _boss_orders, _mem as stale
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')          # the mechanical plan alone
    chart.set_boss_cell(9, (914, 437))
    try:
        mem = stale(front_read_tick=25938)
        now, mem['tick'] = mem['tick'], 25938
        routes.note_roster_fresh(mem, FRONT, ['どうし'])
        mem['tick'] = now
        assert not [o for o in _boss_orders(mem) if o['source'] == FRONT]
        routes.note_inbound(mem, 'ギー', CH9[-2], FRONT, sent=26000)
        assert [o for o in _boss_orders(mem) if o['source'] == FRONT and o.get('roster_probe') is True]
    finally:
        chart.DYNAMIC_BOSS_CELLS.pop(9, None)


@pytest.mark.parametrize('row', [
    {'status': 'en_route', 'target': None, 'planned_target': 'フヌイヌム'},
    {'status': 'en_route', 'target': None},
    {'status': 'overdue', 'target': 'フヌイヌム'},
])
def test_an_older_march_is_taken_over_wherever_its_target_is_kept(row):
    mem = _mem()
    mem['world'].pop('garrison_inbound')
    mem['world']['launched_orders'] = {'A:1': {'general': 'ココット', 'target': 'フヌイヌム'}}
    mem['world']['sorties'] = {'A:1': {'general': 'ココット', 'source': 'ビクトリア', 'purpose': 'attack',
                                       'tick': mem['tick'] - 100, **row}}
    _read(mem, 'アルカ', G1906['アルカ'])
    assert 'ココット' in mem['world']['garrison_inbound']['フヌイヌム']


def test_a_chapter_three_boss_march_may_stop_at_the_castle_on_the_line():
    chart = rta_chart.chart
    castles = [c for c in chart.castles(3) if not chart.is_boss_castle(c)]
    mem = {'chapter': 3, 'tick': 1000, 'captured': castles, 'lost': [], 'world': {'garrison': {}, 'sorties': {}}}
    boss = chart.boss_castle(3)
    blocked = {c: chart.march_blocker(3, c, boss, set(castles)) for c in castles}
    source = next(c for c, stop in blocked.items() if stop)
    routes.note_inbound(mem, 'ギー', source, boss)
    assert set(mem['world']['garrison_inbound']) == {blocked[source]}


def test_a_way_back_cut_by_the_enemy_is_watched_on_the_near_side():
    mem, castles = _road()
    mem['captured'].remove(castles[2])
    mem['lost'] = [castles[2]]
    routes.note_inbound(mem, 'ギー', castles[4], castles[1])
    assert castles[3] in mem['world']['garrison_inbound'] and castles[5] not in mem['world']['garrison_inbound']


def test_a_traitor_is_not_waited_for():
    mem = _mem()
    routes.note_inbound(mem, 'ミント', 'ビクトリア', 'フヌイヌム')
    rta_chart._traitor_gone(mem, {'enemy': 'ミント', 'ally': HERO, 'side': 'defense', 'castle': 'ビクトリア'})
    assert not mem['world']['garrison_inbound']
