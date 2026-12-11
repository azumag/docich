"""owner 2026-12-11: 第12話 アルマムーン から バラタリア/ラグナグ/ファンゴル/ディランダ への直行禁止。

第8話（#5978）と同じく、本城からの直行だけを攻撃・奪還・移動のすべてで塞ぐ。
#5978 は直行禁止だけを入れて ``routes.legs(8)`` が空のままだったため、本城の
余剰を経由城へ送る者がおらず停滞した（#5981）。第12話は禁止と中継グラフを
同時に入れ、本城の余剰が ワフェルダ/ブラックランド 経由で前へ進むことも確かめる。

本番はメカニカル計画（``DOCICH_HANJUKU_SPEEDRUN_CHART`` 未設定）なので、
各テストで env を外して本番と同じ経路を検証する。
"""
import pytest

from docich import hanjuku_chart as chart
from docich.hanjuku.strategy import orders, replan, routes

HOME = chart.home_castle(12)
BLOCKED_TARGETS = ('バラタリア', 'ラグナグ', 'ファンゴル', 'ディランダ')
OPEN_TARGETS = ('ワフェルダ', 'ブラックランド', 'アファニア', 'ヘリオポリス',
                'ユーフォニア', 'アトランテ')
RELAY_FIRST_HOP = {'バラタリア': 'ワフェルダ', 'ラグナグ': 'ブラックランド'}
CAPTURED = ['ワフェルダ', 'ブラックランド', 'アファニア', 'ヘリオポリス',
            'ユーフォニア', 'アトランテ']


@pytest.fixture(autouse=True)
def _mechanical_plan(monkeypatch):
    monkeypatch.delenv('DOCICH_HANJUKU_SPEEDRUN_CHART', raising=False)


def state(garrison, captured=CAPTURED, lost=()):
    return {'chapter': 12, 'month': '50-8', 'tick': 100,
            'captured': list(captured), 'lost': list(lost), 'orders': {},
            'garrison': garrison,
            'world': {'sorties': {}}, 'launched_orders': {}, '_records': [],
            'house_eggs': {}, 'general_location_unknown': []}


def test_home_is_alumamoon():
    assert HOME == 'アルマムーン'


def test_the_four_direct_legs_are_refused_for_attack_retake_and_move():
    mem = state({}, captured=['ワフェルダ', 'ブラックランド'])
    for target in BLOCKED_TARGETS:
        assert routes.allowed(mem, HOME, target) is False, target
        assert routes.transfer_allowed(mem, HOME, target) is False, target
        attack = {'purpose': 'attack', 'target': target}
        assert routes.order_allowed(mem, attack, HOME) is False, target
        move = {'purpose': 'move', 'target': target}
        assert routes.order_allowed(mem, move, HOME) is False, target
    # A retake of a lost blocked castle is refused from home too.
    lost = state({}, captured=['ワフェルダ', 'ブラックランド'], lost=['ラグナグ'])
    retake = {'purpose': 'attack', 'target': 'ラグナグ', 'retake': True}
    assert routes.order_allowed(lost, retake, HOME) is False
    assert routes.order_allowed(lost, retake, 'ブラックランド') is True


def test_every_other_leg_from_home_stays_open():
    mem = state({}, captured=['ワフェルダ'])
    for target in (*OPEN_TARGETS, chart.boss_castle(12)):
        assert routes.allowed(mem, HOME, target) is True, target
        assert routes.transfer_allowed(mem, HOME, target) is True, target
    # The blocked castles stay reachable from the castles between.
    for source, target in (('ワフェルダ', 'バラタリア'), ('ブラックランド', 'ラグナグ'),
                           ('アファニア', 'ファンゴル'), ('ヘリオポリス', 'ディランダ')):
        assert routes.allowed(mem, source, target) is True, (source, target)
        assert routes.transfer_allowed(mem, source, target) is True, (source, target)


def test_legs_expose_the_relay_graph_to_all_four_castles():
    graph = routes.legs(12)
    assert routes.legs_constrained(12) is True
    for leg in (('アルマムーン', 'ワフェルダ'), ('アルマムーン', 'ブラックランド'),
                ('ワフェルダ', 'バラタリア'), ('ブラックランド', 'ラグナグ'),
                ('ブラックランド', 'ヘリオポリス'), ('ヘリオポリス', 'ディランダ'),
                ('ワフェルダ', 'アファニア'), ('アファニア', 'ファンゴル')):
        assert leg in graph, leg
    for target in BLOCKED_TARGETS:
        assert (HOME, target) not in graph
    assert not any(chart.is_boss_castle(b) for _, b in graph)
    mem = {'chapter': 12}
    owned = {HOME, *CAPTURED}
    assert routes.path(mem, HOME, 'バラタリア', owned) == (HOME, 'ワフェルダ', 'バラタリア')
    assert routes.path(mem, HOME, 'ラグナグ', owned) == (HOME, 'ブラックランド', 'ラグナグ')
    assert routes.path(mem, HOME, 'ファンゴル', owned) == (
        HOME, 'ワフェルダ', 'アファニア', 'ファンゴル')
    assert routes.path(mem, HOME, 'ディランダ', owned) == (
        HOME, 'ブラックランド', 'ヘリオポリス', 'ディランダ')
    # An enemy castle on the way closes the relay.
    assert routes.path(mem, HOME, 'ディランダ', {HOME, 'ブラックランド'}) is None


def test_the_boss_staging_relay_is_not_blocked():
    spec = chart.boss_staging(12)
    assert spec['path'] == (HOME, 'ブラックランド', 'ヘリオポリス')   # owner 2026-12-11
    mem = state({}, captured=CAPTURED + ['ディランダ'])
    for source, target in zip(spec['path'], spec['path'][1:]):
        assert routes.transfer_allowed(mem, source, target) is True, (source, target)
        move = {'purpose': 'move', 'target': target}
        assert routes.order_allowed(mem, move, source) is True, (source, target)


def test_surplus_at_home_relays_through_the_first_hop_castles():
    garrison = {HOME: ['どうし', 'アルファ', 'ベータ', 'ガンマ', 'デルタ', 'イプシロン'],
                **{c: [f'守り{c}'] for c in CAPTURED}}
    mem = state(garrison)
    candidates = list(replan.interim_candidates(mem).values())
    moves = {(o.get('source'), o.get('target'))
             for o in candidates if o.get('purpose') == 'move'}
    for target, hop in RELAY_FIRST_HOP.items():
        assert (HOME, hop) in moves, (target, candidates)
    assert not any(o.get('source') == HOME and o.get('target') in BLOCKED_TARGETS
                   for o in candidates), candidates
    for order in candidates:
        assert routes.order_allowed(mem, order, order.get('source')), order


def test_staffed_castles_attack_the_four_castles_but_home_never_does():
    garrison = {HOME: ['どうし', 'アルファ', 'ベータ'],
                **{c: [f'守り{c}', f'増援{c}'] for c in CAPTURED[:4]},
                **{c: [f'守り{c}'] for c in CAPTURED[4:]}}
    mem = state(garrison)
    candidates = list(replan.interim_candidates(mem).values())
    attacks = {(o.get('source'), o.get('target'))
               for o in candidates if o.get('purpose') == 'attack'}
    for enemy in BLOCKED_TARGETS:
        assert any(t == enemy and s != HOME for s, t in attacks), (enemy, candidates)
    assert not any(o.get('source') == HOME and o.get('target') in BLOCKED_TARGETS
                   for o in candidates), candidates
    for order in candidates:
        assert routes.order_allowed(mem, order, order.get('source')), order


def test_the_order_readiness_gate_rejects_a_blocked_leg():
    def mem():
        return {'chapter': 12, 'month': '1-1', 'tick': 100,
                'captured': ['ワフェルダ', 'ブラックランド'], 'orders': {'12-X1': 'pending'}}
    order = {'step': '12-X1', 'purpose': 'attack', 'source': HOME,
             'target': 'ラグナグ', 'general': 'ココット', 'cards': [], 'after': None}
    assert orders._ready(dict(order), mem()) is False
    assert orders._ready({**order, 'target': 'アファニア'}, mem()) is True
    assert orders._ready({**order, 'source': 'ブラックランド'}, mem()) is True


def test_other_chapters_are_untouched():
    mem = {'chapter': 11, 'captured': []}
    assert routes.allowed(mem, HOME, 'ラグナグ') is True
    assert routes.transfer_allowed(mem, HOME, 'ラグナグ') is True
    assert routes.legs_constrained(11) is False
    # Chapter 8's own blocked legs are unchanged.
    ch8 = {'chapter': 8, 'captured': []}
    assert routes.allowed(ch8, 'あるまむーん', 'えど') is False
    assert routes.allowed(ch8, 'あるまむーん', 'しらかわ') is True
