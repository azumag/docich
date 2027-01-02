"""Marches of the speedrun chart that stop on the way, and the road of chapter 9."""
import pytest

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku.strategy import replan, routes, rta_chart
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


def test_a_boss_wave_names_the_same_weak_general_the_list_will_send():
    """a0004-g1906 ch6 103min: the plan named strong generals the list then replaced."""
    mem = memory(chapter=6)
    names = ['アルファルファ', 'キッシュ', 'ヴィーナス', 'デュオニソス']
    planned = []
    used = set()
    for _ in names:
        general = rta_chart._pick(mem, rta_chart.ANY, names, used, 'ボス')
        planned.append(general)
        used.add(general)
    assert planned == ['キッシュ', 'アルファルファ', 'デュオニソス', 'ヴィーナス']

    castle = 'トウトウ'
    assert rta_chart._pick(mem, rta_chart.ANY, names, set(), castle) == 'ヴィーナス'


def test_a_chapter_five_urgent_arrival_receipt_precedes_the_chart_boss_wave(monkeypatch):
    """g1906 2026-12-28: chart boss sends hid the move's only arrival receipt."""
    monkeypatch.setattr(rta_chart.chart_adjust, 'startable', lambda order, request: None)
    owned = ['アルマムーン', 'オトラント', 'クロチェット', 'カルーン', 'ジュメルズ', 'テラビル',
             'ヒュペルボレア', 'ボッサール', 'アイアイエー', 'バスカビル', 'プトレマイス']
    captured = [c for c in owned if c != 'アルマムーン']
    step = 'M:1'

    def arrange_at(move_tick):
        garrison = {c: [] for c in owned}
        garrison['バスカビル'] = ['ビーツ', 'ミルフィーユ', 'ラビオリ']
        garrison['ジュメルズ'] = ['グレナデン', 'ピオーネ']
        move = {'general': 'ビシソワーズ', 'source': 'ジュメルズ', 'target': 'バスカビル',
                'purpose': 'move', 'status': 'en_route', 'tick': move_tick}
        mem = memory(chapter=5, tick=5000, captured=captured, rta_boss_open=5,
                     card_stock={'マグネガキン': 2, 'ファバード': 1},
                     world={'sorties': {step: move}, 'launched_orders': {step: dict(move)},
                            'garrison': garrison},
                     plan={'orders': {step: 'launched'}})
        probe = {'general': rta_chart.chart_adjust.PROBE_GENERAL, 'source': 'バスカビル', 'target': 'ボス',
                 'cards': [], 'after': None, 'purpose': 'attack', 'source_probe': True,
                 'roster_probe': True, 'arrival_receipt': True,
                 'note': '暫定: バスカビルの将軍一覧を読んで到着を確認する'}
        ask = request(garrison, chapter=5, owned=owned)
        return list(rta_chart.arrange(mem, {'receipt': probe}, ask).values())

    # ジュメルズ→バスカビル is limited at 1056 ticks: at age 700 fewer than
    # one busy window remains, while age 500 is due but not yet urgent.
    urgent = arrange_at(4300)
    assert urgent[0].get('arrival_receipt') is True
    assert urgent[1]['target'] == 'ボス' and urgent[1].get('arrival_receipt') is not True
    ordinary = arrange_at(4500)
    assert ordinary[0]['target'] == 'ボス' and ordinary[0].get('arrival_receipt') is not True
    assert ordinary[1].get('arrival_receipt') is True


def test_the_ninth_boss_is_marched_on_once_its_skull_shows():
    mem = memory(chapter=9, boss_skull_seen=9)
    assert not any(rule['id'].startswith('9-boss') for rule in rta_chart.matched(mem))
    rta_chart.observe(mem, [])
    assert rta_chart.param(mem, 'boss_only') is True


def test_an_army_at_the_corner_of_chapter_nine_goes_on_before_the_next_order():
    # Four armies stood at (564, 208) for 2100 observations (2026-12-24).
    from docich.hanjuku_speedrun.hanjuku.flows import boss_pursuit
    wave = {'キッシュ': {'step': 'a', 'launched': 100}}
    mem = memory(chapter=9, tick=249, boss_wave_generals=wave)
    assert not boss_pursuit.waits_at_corner(mem)
    assert boss_pursuit.waits_at_corner({**mem, 'tick': 250})
    assert not boss_pursuit.waits_at_corner({**mem, 'tick': 250, 'chapter': 8})
    sent = {'キッシュ': {**wave['キッシュ'], 'pursuit_tick': 510}}
    assert not boss_pursuit.waits_at_corner({**mem, 'tick': 900, 'boss_wave_generals': sent})
    # A probe that lost its screen does not keep the next armies waiting.
    from docich.hanjuku_speedrun.hanjuku.state.regions import flow
    stuck = {**mem, 'tick': 900}
    flow(stuck).update(boss_pursuit={'general': 'オレガノ'}, boss_pursuit_start_tick=300)
    assert boss_pursuit.waits_at_corner(stuck) and 'boss_pursuit' not in flow(stuck)


def test_the_ninth_boss_phase_only_moves_generals_towards_its_gate():
    # Twenty moves back to empty castles came first in the trial of 2026-12-24.
    mem = memory(chapter=9, rta_boss_open=9, rta_shopped=9, captured=['カラ', 'イソ', 'イデ！', 'ハヤク'])
    move = {'general': 'ゼウス', 'source': 'カラ', 'purpose': 'move', 'cards': [], 'after': None, 'note': ''}
    plan = {'a': {**move, 'step': 'a', 'target': 'ハヤク'},
            'b': {**move, 'step': 'b', 'target': 'イデ！', 'general': 'ヴィーナス'}}
    garrison = {'カラ': ['ゼウス', 'ヴィーナス', 'ココット'], 'イデ！': ['ヘラ', 'ブリー']}
    orders = rta_chart.arrange(mem, plan, request(garrison, chapter=9)).values()
    moves = [o for o in orders if o['purpose'] == 'move']
    assert moves and {o['target'] for o in moves} <= {'イソ', 'イデ！'}
    # Seven generals stood at シマウ to the end of another trial: all but one go on.
    garrison = {'シマウ': ['ゼウス', 'ヴィーナス', 'ココット', 'ヘパイストス'], 'カラ': [], 'イデ！': ['ヘラ', 'ブリー']}
    mem = {**mem, 'captured': ['シマウ', 'カラ', 'イソ', 'イデ！']}
    orders = rta_chart.arrange(mem, {}, request(garrison, chapter=9)).values()
    assert len([o for o in orders if (o['source'], o['target']) == ('シマウ', 'カラ')]) == 3


@pytest.mark.parametrize('residents', [[], ['バラクーダ'], ['バラクーダ', 'ライ麦'], None])
def test_a_chapter_nine_arrival_receipt_precedes_relay_moves_in_the_boss_phase(residents):
    """g1874 2026-12-27: アンディーブ's オオキク→ナッテ move hit its limit unread.

    The boss phase always had another relay move ready. Whether ナッテ's cached
    roster is empty, unread, or holds one defender, the real replan producer
    must mint a marked read-only receipt and place it after boss attacks but
    before relay moves.
    """
    road = chart.corridor(9)
    step = 'I:c9:オオキク>ナッテ:12'
    garrison = {castle: [] for castle in road}
    garrison['イデ！'] = ['カシス', 'ヴィーナス', 'ジェラート']
    garrison['オオキク'] = ['フェットチーネ', 'マーマレード']
    garrison['ナッテ'] = residents
    mem = memory(chapter=9, tick=5000, month='7-6', rta_boss_open=9, rta_shopped=9,
                 captured=list(road[1:]),
                 world={'sorties': {step: {
                     'general': 'アンディーブ', 'source': 'オオキク', 'target': 'ナッテ',
                     'purpose': 'move', 'status': 'en_route', 'tick': 4600}},
                     'launched_orders': {step: {
                         'general': 'アンディーブ', 'source': 'オオキク', 'target': 'ナッテ',
                         'purpose': 'move'}},
                     'garrison': garrison},
                 plan={'orders': {step: 'launched'}})
    assert routes.arrival_probe_due(mem, 'ナッテ')
    chart.set_boss_cell(9, (674, 285))
    try:
        with chart.map_context(mem):
            out = list(replan.interim_candidates(mem).values())
    finally:
        chart.set_boss_cell(9, None)
    receipt_at, receipt = next((n, o) for n, o in enumerate(out)
                               if o.get('source') == 'ナッテ' and o.get('roster_probe') is True)
    assert receipt.get('arrival_receipt') is True
    assert receipt.get('source_probe') is True
    assert receipt.get('target') == 'シマウ'
    assert receipt.get('purpose') == 'move'
    boss_at = next(n for n, o in enumerate(out)
                   if o.get('purpose') == 'attack' and chart.is_boss_castle(o.get('target')))
    relay_at = next(n for n, o in enumerate(out)
                    if o.get('purpose') == 'move' and o.get('source') == 'オオキク'
                    and o.get('target') == 'ナッテ' and str(o.get('note') or '').startswith('チャート9-relay'))
    assert boss_at < receipt_at < relay_at


def test_a_chapter_nine_final_castle_arrival_probe_is_a_prioritized_receipt():
    """g1990 2026-12-30: エストラゴン's イソ→イデ！ move hit its limit unread.

    The boss picker did mint an イデ！ probe, but as an unmarked source probe.
    Chapter 9 relays and their launch-confirmation reads therefore kept starting
    first. A probe whose purpose is an unread transfer receipt must carry the
    read-only roster/arrival markers that put it before those relay moves.
    """
    road = chart.corridor(9)
    step = 'I:c9:イソ>イデ！:12'
    garrison = {castle: [] for castle in road}
    garrison['イソ'] = ['アポロン', 'ブラマンジェ', 'リーキ']
    move = {'general': 'エストラゴン', 'source': 'イソ', 'target': 'イデ！',
            'purpose': 'move', 'status': 'en_route', 'tick': 4500}
    mem = memory(chapter=9, tick=5000, month='7-6', rta_boss_open=9, rta_shopped=9,
                 captured=list(road[1:]),
                 world={'sorties': {step: move},
                        'launched_orders': {step: {
                            'general': 'エストラゴン', 'source': 'イソ', 'target': 'イデ！',
                            'purpose': 'move'}},
                        'garrison': garrison},
                 plan={'orders': {step: 'launched'}})
    assert routes.urgent_arrival_receipt(mem, 'イデ！', cooldown=True)
    chart.set_boss_cell(9, (674, 285))
    try:
        with chart.map_context(mem):
            out = list(replan.interim_candidates(mem).values())
    finally:
        chart.set_boss_cell(9, None)
    receipt_at, receipt = next((n, o) for n, o in enumerate(out)
                               if o.get('source') == 'イデ！'
                               and chart.is_boss_castle(o.get('target')))
    assert receipt.get('source_probe') is True
    assert receipt.get('roster_probe') is True
    assert receipt.get('arrival_receipt') is True
    relay_at = next(n for n, o in enumerate(out)
                    if o.get('purpose') == 'move' and o.get('source') == 'イソ'
                    and o.get('target') == 'イデ！'
                    and str(o.get('note') or '').startswith('チャート9-relay'))
    assert receipt_at < relay_at


def test_a_chapter_nine_arrival_receipt_is_minted_while_a_boss_send_is_planned():
    """g2059 2027-01-02: どうし's イソ→イデ！ move was closed unread.

    イデ！ still had generals the boss chart could send. The chart therefore had
    a boss order in every plan, and the receipt probe behind ``not sends`` was
    never minted. The first list read had also happened after the nominal busy
    window but before the walker arrived, so the routes bookkeeping no longer
    called the transfer unread even though the sortie was still en_route.
    """
    road = chart.corridor(9)
    step = 'I:c9:イソ>イデ！:12'
    garrison = {castle: [] for castle in road}
    garrison['イソ'] = ['アポロン', 'ブラマンジェ', 'リーキ']
    garrison['イデ！'] = ['チキータ', 'グリッシーニ']
    move = {'general': 'どうし', 'source': 'イソ', 'target': 'イデ！',
            'purpose': 'move', 'status': 'en_route', 'tick': 4500}
    mem = memory(chapter=9, tick=5100, month='7-6', rta_boss_open=9, rta_shopped=9,
                 captured=list(road[1:]),
                 route_probe_read_tick={'イデ！': 4900},
                 arrival_probe_tick={'イデ！': 4900},
                 world={'sorties': {step: move},
                        'launched_orders': {step: {
                            'general': 'どうし', 'source': 'イソ', 'target': 'イデ！',
                            'purpose': 'move'}},
                        'garrison': garrison},
                 plan={'orders': {step: 'launched'}})
    assert not routes.unread_dispatches(mem, 'イデ！')
    assert not routes.urgent_arrival_receipt(mem, 'イデ！', cooldown=True)
    chart.set_boss_cell(9, (674, 285))
    try:
        with chart.map_context(mem):
            out = list(replan.interim_candidates(mem).values())
    finally:
        chart.set_boss_cell(9, None)
    attack = next((o for o in out
                   if o.get('source') == 'イデ！' and chart.is_boss_castle(o.get('target'))
                   and o.get('purpose') == 'attack' and o.get('roster_probe') is not True), None)
    assert attack is not None
    receipt_at, receipt = next((n, o) for n, o in enumerate(out)
                               if o.get('source') == 'イデ！'
                               and chart.is_boss_castle(o.get('target'))
                               and o.get('arrival_receipt') is True)
    relay_at = next(n for n, o in enumerate(out)
                    if o.get('purpose') == 'move' and o.get('source') == 'イソ'
                    and o.get('target') == 'イデ！'
                    and str(o.get('note') or '').startswith('チャート9-relay'))
    assert receipt.get('source_probe') is True
    assert receipt.get('roster_probe') is True
    assert receipt.get('purpose') == 'attack'
    assert receipt_at < relay_at


def test_a_chapter_nine_hero_corridor_move_does_not_wait_for_a_march():
    """g2059 2027-01-02 20:24-20:35: the hero relay waited behind boss marches."""
    mem = memory(chapter=9, rta_boss_open=9, rta_shopped=9)
    rta_chart.note_departure(mem, 'ゼウス', 'イデ！', 'カラ')
    move = {'step': 'h', 'general': chart.HERO, 'purpose': 'move',
            'source': 'イソ', 'target': 'イデ！',
            'note': '暫定: イデ！への中継としてイデ！へ主人公を移動'}
    assert rta_chart.param(mem, 'hold_moves', False) is True
    assert rta_chart.hands_off(mem, move)
    assert not rta_chart.hands_off(mem, {**move, 'corridor_hero': True})


def test_a_chapter_nine_arrival_receipt_is_not_reminted_inside_the_probe_cooldown():
    """A partial/interrupted read must not make every replan mint the same receipt."""
    road = chart.corridor(9)
    step = 'I:c9:オオキク>ナッテ:12'
    garrison = {castle: [] for castle in road}
    garrison['イデ！'] = ['カシス', 'ヴィーナス', 'ジェラート']
    garrison['オオキク'] = ['フェットチーネ', 'マーマレード']
    garrison['ナッテ'] = []
    mem = memory(chapter=9, tick=5000, month='7-6', rta_boss_open=9, rta_shopped=9,
                 captured=list(road[1:]),
                 world={'sorties': {step: {
                     'general': 'アンディーブ', 'source': 'オオキク', 'target': 'ナッテ',
                     'purpose': 'move', 'status': 'en_route', 'tick': 4600}},
                     'launched_orders': {step: {
                         'general': 'アンディーブ', 'source': 'オオキク', 'target': 'ナッテ',
                         'purpose': 'move'}},
                     'garrison': garrison},
                 plan={'orders': {step: 'launched'}},
                 arrival_probe_tick={'ナッテ': 4950})
    assert not routes.arrival_probe_due(mem, 'ナッテ', cooldown=True)
    chart.set_boss_cell(9, (674, 285))
    try:
        with chart.map_context(mem):
            out = list(replan.interim_candidates(mem).values())
    finally:
        chart.set_boss_cell(9, None)
    assert not any(o.get('source') == 'ナッテ' and o.get('roster_probe') is True
                   for o in out)


def test_every_castle_marches_straight_on_the_sixth_boss():
    # Owner 2026-12-28: 他から直接ボスにむかえ. Nobody gathers at another castle.
    garrison = {'アルマムーン': ['どうし', 'ココット'], 'ユージア': ['マサラ', 'ディアナ'], 'アルブラーカ': ['ゼウス'],
                'オケアナ': ['ヘルメス', 'アポロン'], 'カバルッサ': ['シェーブル'], 'セレーネ': ['クレソン']}
    mem = memory(chapter=6, captured=[c for c in garrison if c != 'アルマムーン'], rta_boss_open=6, rta_shopped=6)
    orders = list(rta_chart.arrange(mem, {}, request(garrison, chapter=6)).values())
    assert {o['source'] for o in orders if o['target'] == 'ボス'} == set(garrison)
    assert not any(o['purpose'] == 'move' for o in orders)


@pytest.mark.parametrize('chapter, handed', ((6, False), (7, True)))
def test_a_sixth_boss_order_stays_with_the_castle_of_its_general(monkeypatch, chapter, handed):
    # The line from アルブラーカ passes アルマムーン, where he is not on the list.
    from docich.hanjuku_speedrun.hanjuku.strategy import orders
    order = {'step': 'A:1:Ma', 'general': 'ゼウス', 'source': 'アルブラーカ', 'target': 'ボス',
             'purpose': 'attack', 'cards': []}
    monkeypatch.setattr(chart, 'march_blocker', lambda *a: 'アルマムーン')
    monkeypatch.setattr(orders, '_orders', lambda mem: [order])
    mem = memory(chapter=chapter, plan={'orders': {'A:1:Ma': 'pending'}},
                 world={'garrison': {'アルマムーン': ['どうし', 'ココット'], 'アルブラーカ': ['ゼウス']}})
    orders._redirect_blocked_sources(mem)
    assert ('A:1:Ma' in mem['plan']['source_override']) is handed


@pytest.mark.parametrize('names, lost, kept', (
    (['どうし'], False, False), (['どうし', 'ゼウス'], False, True), (['どうし', 'ゼウス'], True, False)))
def test_a_sixth_boss_order_goes_on_from_the_castle_its_general_reached(monkeypatch, names, lost, kept):
    # アルブラーカ -> ボス rests at アルマムーン; the arrival read moved the order there.
    from docich.hanjuku_speedrun.hanjuku.strategy import orders
    order = {'step': 'A:1:Ma', 'general': 'ゼウス', 'source': 'アルブラーカ', 'target': 'ボス',
             'purpose': 'attack', 'cards': []}
    monkeypatch.setattr(orders, '_orders', lambda mem: [order])
    mem = memory(chapter=6, home_lost=lost, plan={'orders': {'A:1:Ma': 'pending'}, 'source_override': {'A:1:Ma': 'アルマムーン'}},
                 world={'garrison': {'アルマムーン': names}})
    orders._redirect_blocked_sources(mem)
    assert ('A:1:Ma' in mem['plan']['source_override']) is kept


@pytest.mark.parametrize('count', (18, 7))
def test_the_sixth_boss_is_marched_on_straight_from_home(count):
    # g1906 2026-12-28 07:08: デュオニソス, キール, マカデミア and バジル were walked
    # from home to カバルッサ and on to オケアナ with the boss castle open.
    home = 'アルマムーン'
    names = ['デュオニソス', 'キール', 'マカデミア', 'バジル']
    garrison = {c: [] for c in chart.castles(6) if not chart.is_boss_castle(c)}
    garrison[home] = ['どうし', *names]
    identity = {'game': 'hanjuku-speedrun', 'generation': 1906, 'lease_id': 'x', 'runtime_id': 'g1906'}
    mem = memory(chapter=6, month='4-2', _run_identity=identity, captured=[c for c in garrison if c != home],
                 rta_boss_open=6, rta_shopped=6,
                 country_general_count={'count': count, 'identity': identity, 'scope': [6, '4-2']})
    assert rta_chart.known_generals(mem) == count
    with chart.map_context(mem):
        left, sent = list(names), []
        while left:     # the plan is made again after every departure
            orders = [o for o in rta_chart.arrange(
                mem, {}, request({**garrison, home: ['どうし', *left]}, chapter=6)).values()
                      if o['source'] == home and o.get('roster_probe') is not True]     # a list read sends nobody
            assert orders and {(o['target'], o['purpose']) for o in orders} == {('ボス', 'attack')}
            if count >= rta_chart.WAVE_ARMY:
                assert len(orders) == len(left)
            sent.append(orders[0]['general'])
            left.remove(orders[0]['general'])
    assert sorted(sent) == sorted(names)


def test_everybody_spare_moves_up():
    home = 'アルマムーン'
    names = ['ゼウス', 'ココット', 'マサラ', 'ディアナ']
    garrison = {home: ['どうし', *names], 'カルーン': ['ヘルメス']}
    mem = memory(chapter=5, captured=['カルーン'], rta_boss_open=5, rta_shopped=5,
                 country_general_count={'count': 7})
    orders = rta_chart.arrange(mem, {}, request(garrison, chapter=5)).values()
    assert sorted(o['general'] for o in orders if (o['source'], o['target']) == (home, 'カルーン')) == sorted(names)


def test_a_dropped_home_list_is_read_again():
    # g1841 2026-12-24 23:21: eleven generals at home, one order to move up.
    home = 'アルマムーン'
    garrison = {home: ['どうし', 'ゼウス', 'ココット', 'マサラ', 'ディアナ'], 'カバルッサ': ['シェーブル'],
                'オケアナ': ['ヘルメス']}
    known = memory(chapter=6, captured=['カバルッサ', 'オケアナ'], rta_boss_open=6, rta_shopped=6, tick=5000,
                   country_general_count={'count': 14}, rta_month_done_tick=4000)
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
    home = chart.home_castle(8)
    held = [c for c in chart.castles(8) if not chart.is_boss_castle(c) and c != home]
    def moves(chapter, captured, garrison):
        mem = memory(chapter=chapter, captured=captured, country_general_count={'count': 14})
        orders = rta_chart.arrange(mem, {}, request(garrison, chapter=chapter)).values()
        return {(o['source'], o['target']) for o in orders if o['purpose'] == 'move'}
    spare = {'しらかわ': ['シェーブル', 'クレソン'], 'おだわら': ['ヘルメス']}
    assert ('しらかわ', 'おだわら') in moves(8, [c for c in held if c not in ('いちじょうだに', 'ながはま')], spare)
    assert not moves(8, [c for c in held if c not in ('いちじょうだに', 'ながはま', 'しまばら')], spare)

    # Chapter 5 had only プトレマイス and バスカビル left for the last 21 minutes
    # of a0006-g1990, but the relay began only after the boss opened.
    def chapter_five_moves(left):
        home5 = chart.home_castle(5)
        normal5 = [c for c in chart.castles(5) if not chart.is_boss_castle(c) and c != home5]
        captured5 = [c for c in normal5 if c not in left]
        garrison5 = {c: [] for c in (home5, *captured5)}
        # 先発攻撃が2件出たあとも、5-stage があれば少なくとも1件は出せる人数にする。
        garrison5['オトラント'] = ['リースリング', 'デュオニソス', 'クミン', 'カシス']
        mem = memory(chapter=5, captured=captured5, country_general_count={'count': 14})
        orders = rta_chart.arrange(mem, {}, request(garrison5, chapter=5)).values()
        return {(o['source'], o['target']) for o in orders
                if o['purpose'] == 'move' and str(o.get('note') or '').startswith('チャート5-stage:')}
    assert ('オトラント', 'カルーン') in chapter_five_moves({'バスカビル', 'プトレマイス'})
    assert ('オトラント', 'カルーン') not in chapter_five_moves({'ジュメルズ', 'バスカビル', 'プトレマイス'})

    # Chapter 6 marches straight on its boss, so nobody walks ahead.
    held = [c for c in chart.castles(6) if not chart.is_boss_castle(c) and c != 'アルマムーン']
    assert not moves(6, [c for c in held if c not in ('トウトウ', 'アブダレ')],
                     {'カバルッサ': ['シェーブル', 'クレソン'], 'オケアナ': ['ヘルメス']})


def test_three_armies_go_to_one_castle_in_chapter_eight():
    home = chart.home_castle(8)
    names = ['ゼウス', 'ココット', 'マサラ', 'ディアナ', 'ヘルメス', 'アポロン', 'シェーブル', 'クレソン']
    everywhere = [c for c in chart.castles(8) if not chart.is_boss_castle(c) and c != home]
    left = 'ながはま'
    mem = memory(chapter=8, captured=[c for c in everywhere if c != left], country_general_count={'count': 14})
    orders = rta_chart.arrange(mem, {}, request({home: names}, chapter=8)).values()
    assert len([o for o in orders if o['target'] == left]) == 3


def test_three_armies_go_to_one_castle_in_chapter_seven():
    """a0004-g1906 ch7 100min: long two-army marches serialised the conquest."""
    home = chart.home_castle(7)
    names = ['ゼウス', 'ココット', 'ミモザ', 'ディアナ', 'ヘルメス', 'アポロン', 'シェーブル', 'クレソン']
    everywhere = [c for c in chart.castles(7) if not chart.is_boss_castle(c) and c != home]
    left = 'ハシオクラム'
    mem = memory(chapter=7, captured=[c for c in everywhere if c != left], country_general_count={'count': 14})
    orders = rta_chart.arrange(mem, {}, request({home: names}, chapter=7)).values()
    assert len([o for o in orders if o['target'] == left]) == 3


def test_the_hero_is_not_left_alone_at_home_in_the_last_chapters():
    # Chapter 10 (2026-12-24): all four others left at once; a テュポーン met the
    # hero alone 260 observations later and the game was over.
    from docich.hanjuku_speedrun.hanjuku.os_layer.world import NAME
    home = {'アルマムーン': [NAME, 'チキータ', 'サフラン', 'ローズマリー', 'ビーツ']}
    orders = rta_chart.arrange(memory(chapter=10), {}, request(home, chapter=10)).values()
    assert len([o for o in orders if o['source'] == 'アルマムーン' and o.get('roster_probe') is not True]) == 2


def test_chapter_eleven_fills_the_hub_and_sends_several_armies_from_it():
    home = {'アルマムーン': ['どうし', 'ドリアン', 'ブラウニー', 'バジル', 'リースリング', 'カペリーニ'],
            'タタール': ['ヘラ', 'シナモン', 'マスカット', 'チコリ', 'カシュー', 'キッシュ']}
    mem = memory(chapter=11, captured=['タタール', 'タプロベイン', 'チリベット', 'ゴンダル', 'マランマ', 'ジャンセニア'])
    hub = {'step': 'h', 'general': 'どうし', 'source': 'アルマムーン', 'target': 'タタール', 'purpose': 'move',
           'hero_hub_move': True, 'cards': [], 'after': None, 'note': ''}
    orders = list(rta_chart.arrange(mem, {'h': hub}, request(home, chapter=11)).values())
    assert not any(o.get('hero_hub_move') for o in orders)
    assert ('アルマムーン', 'タタール') in {(o['source'], o['target']) for o in orders if o['purpose'] == 'move'}
    back = [o for o in orders if o['source'] == 'タタール' and o['purpose'] != 'move']
    assert not any(o['source'] == 'アルマムーン' and o['target'] in chart.gateway(11)['back'] for o in orders)
    assert len(back) >= 3 and {o['target'] for o in back} <= {'クラボニア', 'トリフェ', 'アエンタール', 'ネペンテ'}


def test_the_back_of_chapter_eleven_falls_one_castle_at_a_time():
    # Three castles attacked at once got one general each, and each of them fell
    # after two or three wins (trial 2026-12-24).
    front = ['タタール', 'タプロベイン', 'チリベット', 'ゴンダル', 'マランマ', 'ジャンセニア']
    garrison = {'タタール': ['ゼウス', 'ココット', 'マサラ', 'ディアナ', 'ヘルメス', 'アポロン', 'クレソン']}
    stray = {'step': 'm', 'general': 'クレソン', 'source': 'タタール', 'target': 'トリフェ', 'purpose': 'attack',
             'cards': [], 'after': None, 'note': ''}
    def targets(captured):
        mem = memory(chapter=11, captured=captured, country_general_count={'count': 14})
        orders = rta_chart.arrange(mem, {'m': stray}, request({**{c: [] for c in captured}, **garrison}, chapter=11)).values()
        return [o['target'] for o in orders if o['target'] in chart.gateway(11)['back']
                and not o.get('source_probe')]
    first = targets(front)
    assert set(first) == {'クラボニア'} and len(first) >= 4
    assert set(targets([*front, 'クラボニア'])) == {'アエンタール'}
    assert set(targets([*front, 'アエンタール'])) == {'クラボニア'}


def test_one_general_at_the_gate_of_chapter_nine_marches_on_the_boss(monkeypatch):
    # He stood there for 1000 observations while the others walked up ten castles
    # (trial 2026-12-24); from the same save he left at once and got through.
    from docich.hanjuku_speedrun.hanjuku.strategy import orders
    monkeypatch.setattr(orders, '_boss_target_unlocked', lambda order, mem: True)
    monkeypatch.setattr(orders, '_boss_companion_source_wait_expired', lambda mem, order: True)
    owned = [c for c in chart.castles(9) if not chart.is_boss_castle(c)]
    mem = memory(chapter=9, captured=owned, rta_boss_open=9, world={'garrison': {'イデ！': ['バタール']}})
    order = {'step': 'b', 'general': 'バタール', 'source': 'イデ！', 'target': 'ボス', 'purpose': 'attack',
             'cards': [], 'after': None, 'note': 'チャート9-boss: '}
    assert orders._ready(order, mem)
    monkeypatch.setattr(rta_chart, 'active', lambda mem: False)
    assert not orders._ready(order, mem)
