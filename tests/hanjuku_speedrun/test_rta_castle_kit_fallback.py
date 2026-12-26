"""A charted castle kit must not go empty when only partial stock is known."""
import pytest

from docich.hanjuku_speedrun.hanjuku.state.regions import world as _world
from docich.hanjuku_speedrun.hanjuku.strategy import replan, rta_chart


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def partial_memory():
    mem = {
        'chapter': 8, 'tick': 33856, 'month': '5-4',
        'captured': ['おだわら', 'ながはま', 'おかざき', 'いちじょうだに'],
        'lost': [], '_records': [],
        'card_stock': {'ビッグウェイブ': 5, 'ハリケーン': 1,
                       'ノリウツール': 13, 'フットバース': 21},
        'card_bought_unseen': {}, 'house_eggs': {}, 'egg_types': {}, 'egg_uses': {},
        'general_location_unknown': [],
    }
    _world(mem)['garrison'] = {
        'あるまむーん': ['どうし', 'バゲット', 'ショコラ'],
        'おかざき': ['バタール'], 'おだわら': ['ヴィーナス'],
        'ながはま': ['アルテミス', '守り'],
    }
    _world(mem)['sorties'] = {}
    return mem


def test_partial_stock_without_fillers_carries_other_safe_cards():
    mem = partial_memory()
    cards = rta_chart._castle_kit(
        mem, ('ブラッキー', 'クースカン', 'ファバード'), 'アルテミス', 'しまばら')
    assert cards == ['ノリウツール', 'ビッグウェイブ']


def test_partial_filler_kit_fills_remaining_slots_from_safe_stock():
    # g1874 2026-12-27 ch8: シュガー carried only ミックミー, spent it on the
    # road, and met ブリオッシュ with no card while ノリウツール stayed home.
    mem = partial_memory()
    mem['card_stock'] = {
        'ミックミー': 1, 'ノリウツール': 10, 'ハリケーン': 10,
        'ビッグウェイブ': 3, 'ころぼぐんだん': 20,
        'フットバース': 21, 'ダイチスイム': 1,
    }
    cards = rta_chart._castle_kit(
        mem, ('ブラッキー', 'クースカン', 'ファバード'), 'シュガー', 'いちじょうだに')
    assert cards == ['ミックミー', 'ノリウツール']


def test_chapter_eight_shimabara_order_carries_cards_from_partial_stock():
    mem = partial_memory()
    orders = replan.interim_candidates(mem)
    order = next(o for o in orders.values() if o.get('target') == 'しまばら')
    assert order['general'] == 'アルテミス'
    assert order['cards'] == ['ノリウツール', 'ビッグウェイブ']


def test_kept_plan_refreshes_pending_empty_cards():
    mem = {'_records': [], 'plan': {'orders': {'A:x:M1': 'pending'}}}
    stored = {'orders': [{
        'step': 'A:x:M1', 'local_step': 'M1', 'general': 'アルテミス',
        'source': 'ながはま', 'target': 'しまばら', 'purpose': 'attack', 'cards': []}]}
    fresh = [{
        'step': 'M1', 'local_step': 'M1', 'general': 'アルテミス',
        'source': 'ながはま', 'target': 'しまばら', 'purpose': 'attack',
        'cards': ['ノリウツール', 'ビッグウェイブ']}]
    assert replan._refresh_stored_order_cards(mem, stored, fresh)
    assert stored['orders'][0]['cards'] == ['ノリウツール', 'ビッグウェイブ']


def test_kept_plan_does_not_rewrite_a_launched_cards_evidence():
    mem = {'_records': [], 'plan': {'orders': {'A:x:M1': 'launched'}}}
    stored = {'orders': [{
        'step': 'A:x:M1', 'local_step': 'M1', 'general': 'アルテミス',
        'source': 'ながはま', 'target': 'しまばら', 'purpose': 'attack', 'cards': []}]}
    fresh = [{
        'step': 'M1', 'local_step': 'M1', 'general': 'アルテミス',
        'source': 'ながはま', 'target': 'しまばら', 'purpose': 'attack',
        'cards': ['ノリウツール']}]
    assert not replan._refresh_stored_order_cards(mem, stored, fresh)
    assert stored['orders'][0]['cards'] == []
