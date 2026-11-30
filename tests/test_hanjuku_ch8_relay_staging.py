"""#5981: 第8話の中継増援 — あるまむーんの余剰を経由城へ送る。

PR #5978 で あるまむーん→えど/しまばら/ひめじ の直行を禁止したが、
``routes.legs(8)`` が空で ``routes.path`` が経路を返せず、中継増援の
分岐も ``is_road``（第3・9話のみ）に限られていたため、経由城
（しらかわ/いちじょうだに/ながはま）に2人目を送る者がおらず停滞した。

本番はメカニカル計画（``DOCICH_HANJUKU_SPEEDRUN_CHART`` 未設定）なので、
各テストで env を外して本番と同じ経路を検証する。
"""
import pytest

from docich import hanjuku_chart as chart
from docich.hanjuku.strategy import routes, replan
from docich.hanjuku.state.regions import world as _world

ENEMIES = ('えど', 'しまばら', 'ひめじ')
RELAY_FIRST_HOP = {'えど': 'しらかわ', 'しまばら': 'いちじょうだに', 'ひめじ': 'ながはま'}


@pytest.fixture(autouse=True)
def _mechanical_plan(monkeypatch):
    monkeypatch.delenv('DOCICH_HANJUKU_SPEEDRUN_CHART', raising=False)


def state(garrison=None):
    mem = {'chapter': 8, 'month': '20-8', 'tick': 100,
           'captured': ['おかざき', 'おだわら', 'しらかわ', 'ながはま',
                        'まつやま', 'いちじょうだに'],
           'lost': [], 'orders': {},
           'garrison': garrison if garrison is not None else {
               'あるまむーん': ['どうし', 'アルファルファ', 'ベータ', 'ガンマ'],
               'おかざき': ['守りおかざき'], 'おだわら': ['守りおだわら'],
               'しらかわ': ['守りしらかわ'], 'ながはま': ['守りながはま'],
               'まつやま': ['守りまつやま'], 'いちじょうだに': ['守りいちじょうだに']},
           'world': {'sorties': {}}, 'launched_orders': {}, '_records': [],
           'house_eggs': {}, 'general_location_unknown': []}
    return mem


def test_chapter8_legs_expose_the_measured_relay_graph():
    assert ('あるまむーん', 'しらかわ') in routes.legs(8)
    assert ('しらかわ', 'えど') in routes.legs(8)
    assert ('あるまむーん', 'えど') not in routes.legs(8)
    owned = {'あるまむーん', 'おかざき', 'おだわら', 'しらかわ',
             'ながはま', 'まつやま', 'いちじょうだに'}
    mem = {'chapter': 8}
    assert routes.path(mem, 'あるまむーん', 'えど', owned) == (
        'あるまむーん', 'しらかわ', 'えど')
    assert routes.path(mem, 'あるまむーん', 'しまばら', owned) == (
        'あるまむーん', 'いちじょうだに', 'しまばら')
    assert routes.path(mem, 'あるまむーん', 'ひめじ', owned) == (
        'あるまむーん', 'ながはま', 'おだわら', 'ひめじ')
    # えど is still the enemy's: まつやま stays unreachable until it falls.
    assert routes.path(mem, 'あるまむーん', 'まつやま', owned) is None


def test_surplus_at_home_relays_to_the_first_hop_castles():
    mem = state()
    candidates = list(replan.interim_candidates(mem).values())
    moves = {(o.get('source'), o.get('target'))
             for o in candidates if o.get('purpose') == 'move'}
    for target, hop in RELAY_FIRST_HOP.items():
        assert ('あるまむーん', hop) in moves, (target, candidates)
    # The three blocked direct legs are never offered as attacks or moves.
    assert not any(o.get('source') == 'あるまむーん'
                   and o.get('target') in ENEMIES for o in candidates)
    for order in candidates:
        if order.get('purpose') == 'move':
            assert routes.order_allowed(mem, order, order.get('source'))


def test_staged_castles_attack_the_enemy_once_manned():
    garrison = {
        'あるまむーん': ['どうし'],
        'おかざき': ['守りおかざき'], 'おだわら': ['守りおだわら'],
        'しらかわ': ['守りしらかわ', '増援しらかわ'],
        'ながはま': ['守りながはま', '増援ながはま'],
        'まつやま': ['守りまつやま'],
        'いちじょうだに': ['守りいちじょうだに', '増援いちじょうだに']}
    mem = state(garrison)
    candidates = list(replan.interim_candidates(mem).values())
    attacks = {(o.get('source'), o.get('target'))
               for o in candidates if o.get('purpose') == 'attack'}
    # Every remaining enemy castle is attacked from a manned owned castle —
    # あるまむーん's blocked direct legs are still never used.
    for enemy in ENEMIES:
        assert any(t == enemy and s != 'あるまむーん'
                   for s, t in attacks), (enemy, candidates)
    assert ('しらかわ', 'えど') in attacks, candidates
    assert not any(o.get('source') == 'あるまむーん'
                   and o.get('target') in ENEMIES for o in candidates)
    for order in candidates:
        if order.get('purpose') == 'attack':
            assert routes.order_allowed(mem, order, order.get('source'))


def test_direct_legs_stay_blocked_after_the_relay_graph_exists():
    mem = state()
    for target in ENEMIES:
        assert routes.allowed(mem, 'あるまむーん', target) is False
        assert routes.transfer_allowed(mem, 'あるまむーん', target) is False
        assert routes.path(mem, 'あるまむーん', target,
                           {'あるまむーん', 'しらかわ', 'いちじょうだに',
                            'ながはま', 'おだわら', 'おかざき', 'まつやま'}) \
            is not None
