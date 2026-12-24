"""Marches of the speedrun chart that stop on the way, and the road of chapter 9."""
from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart
from .test_rta_chart import memory, request


def test_the_castle_where_a_march_stopped_is_read_while_others_march():
    # Chapter 5 seed 1 (2026-12-24): twelve armies stopped at our own castles
    # on their way; no list but the one at home was read for 6000 observations.
    owned = ['オトラント', 'テラビル', 'ヒュペルボレア', 'カルーン', 'バスカビル', 'アイアイエー', 'ボッサール']
    home = chart.home_castle(5)
    march = {'general': 'ゼウス', 'source': home, 'target': 'ジュメルズ', 'purpose': 'attack',
             'status': 'en_route', 'tick': 10}
    mem = {**memory(chapter=5, tick=900, captured=owned, world={'sorties': {'a': march}}),
           'rta_marches': {'シェーブル': {'target': 'クロチェット', 'due': 30}}}
    out = rta_chart.arrange(mem, {}, request({c: [] for c in [home, *owned]}, chapter=5)).values()
    probe = next(o for o in out if o.get('roster_probe'))
    assert (probe['source'], probe['general']) == ('カルーン', '—')
    assert probe['target'] not in owned
    assert not rta_chart.hands_off(mem, probe)
    # While he is still due on the road, or just after a read, nothing is asked.
    on_road = {**mem, 'rta_marches': {'ゼウス': {'target': 'ジュメルズ', 'due': 30}}}
    assert rta_chart._arrival_probe(on_road, {home, *owned}) is None
    assert rta_chart._arrival_probe({**mem, 'arrival_probe_tick': {'カルーン': 890}}, {home, *owned}) is None


def test_the_boss_is_marched_on_from_the_gates_and_the_others_move_up_to_them():
    # Of 23 marches from ユージア and 13 from バビラリー on the sixth boss none
    # arrived; all nine from オケアナ did (2026-12-24).
    garrison = {'アルマムーン': ['ゼウス', 'ココット'], 'ユージア': ['マサラ', 'ディアナ'],
                'オケアナ': ['ヘルメス', 'アポロン'], 'カバルッサ': ['シェーブル'], 'セレーネ': ['クレソン']}
    mem = memory(chapter=6, captured=[c for c in garrison if c != 'アルマムーン'], rta_boss_open=6, rta_shopped=6,
                 country_general_count={'count': 14})
    far = {'step': 'm', 'general': 'ディアナ', 'source': 'ユージア', 'target': 'ボス', 'purpose': 'attack',
           'cards': [], 'after': None, 'note': ''}
    orders = list(rta_chart.arrange(mem, {'far': far}, request(garrison, chapter=6)).values())
    assert {o['source'] for o in orders if o['target'] == 'ボス'} == {'オケアナ'}
    moves = {(o['source'], o['target']) for o in orders if o['purpose'] == 'move'}
    assert {('アルマムーン', 'カバルッサ'), ('ユージア', 'セレーネ')} <= moves
    # Every gate lost: the other castles try as before.
    lost = {c: names for c, names in garrison.items() if c not in ('オケアナ', 'セレーネ')}
    mem = {**mem, 'captured': [c for c in lost if c != 'アルマムーン']}
    orders = list(rta_chart.arrange(mem, {'far': far}, request(lost, chapter=6)).values())
    assert {o['source'] for o in orders if o['target'] == 'ボス'} == {'カバルッサ'}
    assert not any(o['purpose'] == 'move' for o in orders)


def test_everybody_spare_moves_up_and_a_dropped_home_list_is_read_again():
    # g1841 2026-12-24 23:21: eleven generals at home, one order to move up.
    home = 'アルマムーン'
    garrison = {home: ['どうし', 'ゼウス', 'ココット', 'マサラ', 'ディアナ'], 'カバルッサ': ['シェーブル'],
                'オケアナ': ['ヘルメス']}
    mem = memory(chapter=6, captured=['カバルッサ', 'オケアナ'], rta_boss_open=6, rta_shopped=6,
                 country_general_count={'count': 7})
    orders = rta_chart.arrange(mem, {}, request(garrison, chapter=6)).values()
    moved = [o['general'] for o in orders if (o['source'], o['target']) == (home, 'カバルッサ')]
    assert sorted(moved) == sorted(['ゼウス', 'ココット', 'マサラ', 'ディアナ'])
    known = {**mem, 'tick': 5000, 'country_general_count': {'count': 14}, 'rta_month_done_tick': 4000}
    world = {'garrison': dict(garrison), 'garrison_tick': {home: 4900}}
    assert rta_chart.hidden_army({**known, 'world': world}) is None
    world = {**world, 'garrison': {c: g for c, g in garrison.items() if c != home}}
    assert rta_chart.hidden_army({**known, 'world': world}) == home


def test_an_order_for_a_castle_already_ours_waits_for_nothing():
    from docich.hanjuku_speedrun.hanjuku.strategy import orders
    stale = {'step': 'A:1:Ma', 'general': 'ゼウス', 'source': 'オケアナ', 'target': 'ユージア',
             'purpose': 'attack', 'cards': []}
    def waiting(captured):
        mem = memory(chapter=6, captured=captured, world={'launched_orders': {'A:1:Ma': stale}})
        mem.setdefault('plan', {}).setdefault('orders', {})['A:1:Ma'] = 'pending'
        return 'A:1:Ma' in orders._dispatch_pending(mem)
    assert waiting(['オケアナ'])
    assert not waiting(['オケアナ', 'ユージア'])


def test_a_month_transaction_is_not_left_for_a_sortie(monkeypatch):
    # The building list was left on its first frame six times in 40 s.
    from docich.hanjuku_speedrun.hanjuku.flows import month
    from docich.hanjuku_speedrun.hanjuku_screen import Screen
    from .test_hanjuku_boss_dispatch_recovery import _yield_mem
    for flag, yielded in (('1', False), ('0', True)):
        monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', flag)
        mem = _yield_mem()
        month.month_sub_step(Screen([], None, '', kind='month_menu'), mem, boss_dispatch=True)
        assert any(r['decision'] == 'month_sub_yielded_to_dispatch' for r in mem['_records']) is yielded


def test_every_castle_leads_to_a_gate():
    from docich.hanjuku_speedrun.hanjuku.strategy import rta_charts
    for number, (gates, relays) in rta_charts.BOSS_GATES.items():
        way, castles = dict(relays), {c for c in chart.castles(number) if not chart.is_boss_castle(c)}
        assert set(gates) | set(way) == castles and not set(gates) & set(way)
        for castle in way:
            for _ in range(len(castles)):
                castle = way.get(castle, castle)
            assert castle in gates


def test_generals_walk_to_the_gates_while_the_last_castles_fall():
    held = [c for c in chart.castles(6) if not chart.is_boss_castle(c) and c != 'アルマムーン']
    garrison = {'カバルッサ': ['シェーブル', 'クレソン'], 'オケアナ': ['ヘルメス']}
    def moves(captured):
        mem = memory(chapter=6, captured=captured, country_general_count={'count': 14})
        orders = rta_chart.arrange(mem, {}, request(garrison, chapter=6)).values()
        return {(o['source'], o['target']) for o in orders if o['purpose'] == 'move'}
    assert ('カバルッサ', 'オケアナ') in moves([c for c in held if c not in ('トウトウ', 'アブダレ')])
    assert not moves([c for c in held if c not in ('トウトウ', 'アブダレ', 'セレーネ')])


def test_three_armies_go_to_one_castle_in_chapter_eight():
    home = chart.home_castle(8)
    names = ['ゼウス', 'ココット', 'マサラ', 'ディアナ', 'ヘルメス', 'アポロン', 'シェーブル', 'クレソン']
    everywhere = [c for c in chart.castles(8) if not chart.is_boss_castle(c) and c != home]
    left = 'ながはま'
    mem = memory(chapter=8, captured=[c for c in everywhere if c != left], country_general_count={'count': 14})
    orders = rta_chart.arrange(mem, {}, request({home: names}, chapter=8)).values()
    assert len([o for o in orders if o['target'] == left]) == 3
