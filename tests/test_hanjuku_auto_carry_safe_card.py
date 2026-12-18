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
    # docich#7351: 在庫正で空を返した場合は診断レコード（評価入力と除外理由）が
    # 1 step 1 回残る。egg_drop が理由として記録されること。
    record = next(r for r in mem['_records'] if r.get('decision') == 'cards_autocarry_empty')
    assert record['observed_metric']['skip_reasons'] == {'ブラッキー': 'egg_drop'}
    assert record['observed_metric']['stock'] == {'ブラッキー': 3}


def test_autocarry_empty_is_recorded_once_per_step():
    mem = _mem({'ブラッキー': 3})
    kit._auto_carry_safe_cards(mem, {'step': 's1'})
    kit._auto_carry_safe_cards(mem, {'step': 's1'})
    assert sum(1 for r in mem['_records'] if r.get('decision') == 'cards_autocarry_empty') == 1
    kit._auto_carry_safe_cards(mem, {'step': 's2'})
    assert sum(1 for r in mem['_records'] if r.get('decision') == 'cards_autocarry_empty') == 2


def test_autocarry_empty_records_spent_and_dropped_reasons():
    mem = _mem({'クースカン': 1, 'ノリウツール': 2},
               kit_spent={'s1': ['クースカン']}, card_drop={'s1': ['ノリウツール']})
    assert kit._auto_carry_safe_cards(mem, {'step': 's1'}) == []
    record = next(r for r in mem['_records'] if r.get('decision') == 'cards_autocarry_empty')
    assert record['observed_metric']['skip_reasons'] == {
        'クースカン': 'spent', 'ノリウツール': 'dropped'}


def test_autocarry_empty_is_not_recorded_without_positive_stock():
    mem = _mem({'ブラッキー': 0})
    assert kit._auto_carry_safe_cards(mem, {'step': 's1'}) == []
    assert not any(r.get('decision') == 'cards_autocarry_empty' for r in mem['_records'])


def test_autocarry_empty_is_not_recorded_when_a_card_is_chosen():
    mem = _mem({'ノリウツール': 2})
    assert kit._auto_carry_safe_cards(mem, {'step': 's1'}) == ['ノリウツール']
    assert not any(r.get('decision') == 'cards_autocarry_empty' for r in mem['_records'])


def test_marker_selector_empty_is_recorded_with_inputs():
    mem = _mem({'ブラッキー': 2}, plan={'orders': {}}, world={'launched_orders': {}})
    order = {'step': 's1', 'kit_policy': kit.NORMAL_SORTIE_KIT_POLICY,
             'purpose': 'attack', 'general': 'アテナ', 'target': 'x', 'cards': []}
    result = kit._auto_carry_safe_cards(mem, order)
    if not result:
        record = next(r for r in mem['_records'] if r.get('decision') == 'cards_autocarry_empty')
        assert record['observed_metric']['path'] == 'normal_sortie_selector'
        assert record['observed_metric']['stock'] == {'ブラッキー': 2}


def test_spent_or_dropped_cards_are_not_chosen():
    mem = _mem({'クースカン': 1}, kit_spent={'s1': ['クースカン']})
    assert kit._auto_carry_safe_cards(mem, {'step': 's1'}) == []
    mem2 = _mem({'クースカン': 1}, card_drop={'s1': ['クースカン']})
    assert kit._auto_carry_safe_cards(mem2, {'step': 's1'}) == []


def test_unusable_zero_drop_cards_are_never_auto_carried():
    stock = {card: 1 for card in (
        'デッドガン', 'ブレイコウ', 'ブラックホール',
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
