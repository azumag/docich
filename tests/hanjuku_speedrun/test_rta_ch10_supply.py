"""v2289: spare generals walk to the last castle's neighbours (g1841 11:49 2026-12-25)."""
import pytest

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku.strategy import orders, replan


@pytest.fixture(autouse=True)
def one_defender(monkeypatch):
    # These are the walks themselves; how many stay behind is test_hanjuku_early_guard_free's.
    monkeypatch.setattr(chart, 'RTA_GUARD_FREE_CHAPTERS', frozenset())


def _state(left):
    castles = [c for c in chart.CASTLE_NAMES[10] if c != 'ボス']
    garrison = {c: [name] for c, name in zip(
        castles, ('どうし', 'シュガー', 'ソーピニヨン', 'ヘーゼル', 'キャラウェイ', 'アポロン', 'ヘスティア', 'マスカット', 'アテナ'))}
    garrison['アルマムーン'] = ['どうし', 'ピオーネ', 'ヘルメス', 'カシュー', 'アンディーブ']
    captured = [c for c in castles if c not in left and c != 'アルマムーン']
    return {'chapter': 10, 'month': '11-12', 'tick': 100, '_records': [],
            'captured': captured, 'lost': [], 'orders': {},
            'garrison': {c: names for c, names in garrison.items() if c not in left},
            'rta_marches': {'セミヨン': {'target': 'ケントルム', 'due': 73}}}


def _moves(mem):
    return {(o['source'], o['target']): o for o in replan.interim_candidates(mem).values()
            if o.get('purpose') == 'move' and str(o.get('note')).startswith('チャート10-supply')}


def test_two_armies_leave_home_while_another_marches(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    mem = _state(('ジュアム',))
    moves = _moves(mem)
    assert set(moves) == {('アルマムーン', 'ファルゲ'), ('アルマムーン', 'トルストリア')}
    assert all(o['general'] != 'どうし' and orders._ready(dict(o, step='x'), mem) for o in moves.values())


def test_no_supply_while_two_castles_stand(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    assert not _moves(_state(('ジュアム', 'ケントルム')))


def test_everybody_spare_gathers_for_the_boss(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    mem = _state(())
    mem['rta_boss_open'] = 10
    mem['garrison'].update({'アルマムーン': ['どうし'], 'ジュアム': ['セミヨン', 'レモン', 'カシュー'],
                            'ファルゲ': ['キャラウェイ', 'アンディーブ']})
    relays = [o for o in replan.interim_candidates(mem).values()
              if str(o.get('note')).startswith('チャート10-relay')]
    assert sorted((o['source'], o['target']) for o in relays) == [
        ('ジュアム', 'ケントルム'), ('ジュアム', 'ケントルム'), ('ファルゲ', 'アルマムーン')]
    assert all(orders._ready(dict(o, step='x'), mem) for o in relays)
