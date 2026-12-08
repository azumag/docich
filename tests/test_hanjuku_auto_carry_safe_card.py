"""owner 2026-11-24 / docich#5914 (owner 2026-12-01):

計画が空でも安全な札（egg_drop 0）を在庫から最大3枚まで自動携行する。
無ければ札なしで出撃する。
"""
from docich.hanjuku.strategy import kit


def _mem(stock, **extra):
    mem = {'chapter': 3, 'tick': 100, '_records': [], 'card_stock': stock}
    mem.update(extra)
    return mem


def test_safe_cards_in_stock_are_chosen_up_to_the_carry_slots():
    mem = _mem({'バグストーム': 1, 'ノリウツール': 2, 'クースカン': 5,
                'エンジェリン': 1, 'デッドガン': 1, 'ブラッキー': 9})
    assert kit._auto_carry_safe_cards(mem, {'step': 's1'}) == [
        'エンジェリン', 'クースカン', 'ノリウツール']
    record = next(r for r in mem['_records'] if r.get('decision') == 'cards_autocarried')
    assert record['observed_metric']['cards'] == ['エンジェリン', 'クースカン', 'ノリウツール']


def test_a_card_with_egg_drop_is_never_auto_carried():
    mem = _mem({'ブラッキー': 3})
    assert kit._auto_carry_safe_cards(mem, {'step': 's1'}) == []
    assert not mem['_records']


def test_spent_or_dropped_cards_are_not_chosen():
    mem = _mem({'クースカン': 1}, kit_spent={'s1': ['クースカン']})
    assert kit._auto_carry_safe_cards(mem, {'step': 's1'}) == []
    mem2 = _mem({'クースカン': 1}, card_drop={'s1': ['クースカン']})
    assert kit._auto_carry_safe_cards(mem2, {'step': 's1'}) == []


def test_unusable_zero_drop_cards_are_never_auto_carried():
    stock = {card: 1 for card in (
        'バグストーム', 'デッドガン', 'ブレイコウ', 'ブラックホール',
        'シュプレボイス', 'ファバード', 'ビッグウェイブ')}
    stock.update({'クースカン': 1, 'ノリウツール': 1, 'エンジェリン': 1,
                  'キャトルミュー': 1, 'ハリケーン': 1})
    mem = _mem(stock)
    assert kit._auto_carry_safe_cards(mem, {'step': 's1'}, limit=5) == [
        'エンジェリン', 'キャトルミュー', 'クースカン', 'ノリウツール', 'ハリケーン']


def test_no_stock_means_no_auto_carry():
    assert kit._auto_carry_safe_cards(_mem({}), {'step': 's1'}) == []
    assert kit._auto_carry_safe_cards({'chapter': 3}, {'step': 's1'}) == []


def test_the_limit_bounds_the_choice():
    mem = _mem({'ノリウツール': 2, 'クースカン': 5})
    assert kit._auto_carry_safe_cards(mem, {'step': 's1'}, limit=2) == [
        'クースカン', 'ノリウツール']
