"""Generals stockpiling where the hero stands must reach the front.

Recruits join the hero's castle every month. The roster read after a join was
always booked on the home castle, the rotation stopped once the front held its
target size, and the relay generator skipped a crowded castle whose list had
only been read one page deep.
"""
from docich import hanjuku_chart as chart
from docich.hanjuku.flows import month
from docich.hanjuku.state.regions import world as _world
from docich.hanjuku.strategy import orders, replan, routes

HERO = 'どうし'
CH1_OWNED = ['アルマムーン', 'キカンドン', 'ナキューメラ', 'ゴーメン', 'カストーラ']


def memory(garrison, **kw):
    return {'chapter': 1, 'month': '5-1', 'tick': 100, 'lost': [],
            'captured': list(CH1_OWNED), 'garrison': garrison,
            'egg_types': {}, 'egg_uses': {}, 'house_eggs': {}, **kw}


def full_front(**overrides):
    garrison = {'キカンドン': ['アテナ', 'アポロン', 'ポセイドン'],
                'カストーラ': ['レモン', 'ピオーネ'],
                'ナキューメラ': ['ソーピニヨン'],
                'ゴーメン': ['デュオニソス'],
                'アルマムーン': [HERO, 'ゼウス']}
    garrison.update(overrides)
    return garrison


def rotation(mem, **kw):
    return replan._garrison_rotation(mem, set(CH1_OWNED), set(), set(), **kw)


def test_recruit_roster_read_follows_the_hero():
    mem = memory(full_front(アルマムーン=['ゼウス'], ゴーメン=[HERO, 'デュオニソス']))
    month._schedule_recruit_roster_read(mem)
    assert list(mem['roster_read_due']) == ['ゴーメン']


def test_recruit_roster_read_uses_a_newer_hero_post_over_a_stale_list():
    mem = memory(full_front(), hero_post={'castle': 'ゴーメン', 'tick': 90})
    _world(mem)['garrison_tick'] = {'アルマムーン': 20}
    month._schedule_recruit_roster_read(mem)
    assert list(mem['roster_read_due']) == ['ゴーメン']


def test_a_hero_post_refuted_by_a_later_list_is_ignored():
    mem = memory(full_front(), hero_post={'castle': 'ゴーメン', 'tick': 50})
    _world(mem)['garrison_tick'] = {'アルマムーン': 40, 'ゴーメン': 80}
    assert orders._hero_station(mem, set(CH1_OWNED)) == 'アルマムーン'


def test_a_stockpile_at_the_hero_castle_moves_forward_past_a_full_front():
    stock = [HERO, 'ゼウス', 'アルテミス', 'ヘラ', 'アレス', 'ヘルメス']
    mem = memory(full_front(アルマムーン=stock))
    moves = rotation(mem)
    assert [(o['source'], o['target']) for o in moves] == [('アルマムーン', 'キカンドン')], moves
    assert moves[0]['general'] != HERO and moves[0]['garrison_rotate'] is True
    assert rotation(mem, surplus_push=False) == []


def test_a_stockpile_away_from_home_moves_forward_too():
    mem = memory(full_front(ゴーメン=[HERO, 'ゼウス', 'アルテミス', 'ヘラ', 'アレス']))
    assert [(o['source'], o['target']) for o in rotation(mem)] == [('ゴーメン', 'キカンドン')]


def test_the_surplus_push_waits_for_an_unread_arrival():
    mem = memory(full_front(アルマムーン=[HERO, 'ゼウス', 'アルテミス', 'ヘラ', 'アレス']),
                 sorties={'I:x:1': {'purpose': 'move', 'source': 'カストーラ',
                                    'target': 'キカンドン', 'general': 'レモン',
                                    'status': 'en_route', 'tick': 50}},
                 route_probe_read_tick={'キカンドン': 10})
    assert rotation(mem) == []


def test_the_hero_castle_keeps_three():
    mem = memory(full_front(アルマムーン=[HERO, 'ゼウス', 'アルテミス']))
    assert rotation(mem) == []


def test_a_crowded_castle_read_one_page_deep_still_relays(monkeypatch):
    # 本番はメカニカル計画。スピードラン環境ではボス集結の追従が優先されるため外す。
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    home = chart.home_castle(12)
    cells = [c for c in chart.castles(12) if not chart.is_boss_castle(c)]
    blocked = {t for s, t in routes.DIRECT_BLOCKED_LEGS[12] if s == home}
    owned = [c for c in cells if c not in blocked]
    # 本城の残留3名（2026-12-14、source_keep）は維持する。メカニカル計画では
    # ボス未解放のため集結は始まらず、1ページ読み7名から中継を出しても3名残る。
    mem = {'chapter': 12, 'month': '3-1', 'tick': 1000, 'lost': [], '_records': [],
           'captured': list(owned), 'orders': {}, 'sorties': {},
           'general_statuses': {'statuses': {}}, 'house_eggs': {},
           'egg_types': {}, 'egg_uses': {},
           'world': {'garrison': {c: ['留守'] for c in owned if c != home},
                     'garrison_partial': {home: [HERO, '甲', '乙', '丙', '丁', '戊', '己']},
                     'garrison_partial_tick': {home: 900}}}
    assert home not in _world(mem)['garrison']
    candidates = list(replan.interim_candidates(mem).values())
    relays = [o for o in candidates
              if '中継' in o.get('note', '') and o['source'] == home and o['general'] != HERO]
    assert relays, candidates
    assert all((home, o['target']) not in routes.DIRECT_BLOCKED_LEGS[12] for o in relays)


def test_stale_hero_post_refuted_by_unticked_arrival_list():
    mem = memory(full_front(アルマムーン=['ゼウス', 'アルテミス'],
                            ゴーメン=[HERO, 'デュオニソス']),
                 hero_post={'castle': 'アルマムーン', 'tick': 90})
    _world(mem)['garrison_tick'] = {'アルマムーン': 20}
    assert orders._hero_station(mem, set(CH1_OWNED)) == 'ゴーメン'
    assert orders._arrival_castle(mem, set(CH1_OWNED)) == 'ゴーメン'


def test_hero_station_drops_post_after_newer_departure_or_loss():
    mem = memory(full_front(アルマムーン=['ゼウス'], ゴーメン=['デュオニソス']),
                 hero_post={'castle': 'アルマムーン', 'tick': 50},
                 sorties={'I:m:1': {'purpose': 'move', 'source': 'アルマムーン',
                                    'target': 'ゴーメン', 'general': HERO,
                                    'status': 'arrived', 'tick': 80}})
    assert orders._hero_station(mem, set(CH1_OWNED)) == 'ゴーメン'

    lost_mem = memory(full_front(アルマムーン=['ゼウス'], ゴーメン=['デュオニソス']),
                      hero_post={'castle': 'ゴーメン', 'tick': 90})
    owned_without_gomen = set(CH1_OWNED) - {'ゴーメン'}
    assert orders._hero_station(lost_mem, owned_without_gomen) == 'アルマムーン'


def test_surplus_push_never_sends_to_a_farther_or_equal_hop(monkeypatch):
    mem = memory(full_front(アルマムーン=[HERO, 'ゼウス', 'アルテミス', 'ヘラ', 'アレス']))
    plan = orders._garrison_plan(mem)
    assert plan['ゴーメン'][0] >= plan['ナキューメラ'][0]
    # Force a constrained path whose first hop is not strictly closer to the enemy.
    monkeypatch.setattr(routes, 'allowed', lambda _m, s, t: (s, t) != ('ナキューメラ', 'キカンドン'))
    monkeypatch.setattr(routes, 'legs_constrained', lambda _c: True)
    monkeypatch.setattr(routes, 'path', lambda _m, s, t, _o: ['ナキューメラ', 'ゴーメン', 'キカンドン']
                        if (s, t) == ('ナキューメラ', 'キカンドン') else None)
    mem2 = memory(full_front(ナキューメラ=['ソーピニヨン', '甲', '乙', '丙']))
    moves = rotation(mem2)
    assert not any(o['source'] == 'ナキューメラ' and o['target'] == 'ゴーメン' for o in moves), moves


def test_surplus_push_uses_defense_move_pick(monkeypatch):
    mem = memory(full_front(アルマムーン=[HERO, 'ゼウス', 'アルテミス', 'ヘラ', 'アレス']))
    picked = []

    def fake_pick(_mem, source, target, spares):
        picked.append((source, target, tuple(spares)))
        return spares[-1]

    monkeypatch.setattr(replan, '_defense_move_pick', fake_pick)
    moves = rotation(mem)
    assert len(moves) == 1
    assert picked and picked[0][:2] == ('アルマムーン', 'キカンドン')
    assert moves[0]['general'] == picked[0][2][-1]
