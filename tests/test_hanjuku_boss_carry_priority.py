"""docich#6462: boss carry cards use the owner's unified 15-card priority."""

from docich import hanjuku_chart as chart
from docich import hanjuku_reference as reference
from docich.hanjuku.flows.deploy import _strong_card_inventory, _strong_card_names
from docich.hanjuku.judgment import battle as rules
from docich.hanjuku.strategy import kit


def boss_order(general='ココット', cards=()):
    return {'step': '5-BX', 'general': general, 'source': 'イーピヨル',
            'target': chart.boss_castle(5), 'cards': tuple(cards), 'after': None}


def memory(order, stock):
    return {'chapter': 5, 'month': '5-1', 'picked': [], '_records': [],
            'card_stock': dict(stock)}


def inventory(remaining=3):
    return {'rows': [], 'selected_y': 55, 'remaining': remaining,
            'inventory_evidence': {}, 'observed_rows': []}


def test_reference_defines_the_exact_owner_priority():
    assert reference.BOSS_CARRY_CARDS == (
        'バルムンク', 'グルミー', 'エンジェリン', 'ファバード',
        'ハリケーン', 'ビッグウェイブ', 'マグネガキン', 'リューキーシ',
        'ドデカヘー', 'キャトルミュー', 'ゼンマイン', 'フットバース',
        'ノリウツール', 'クースカン', 'バグストーム')


def test_bugstorm_is_last_and_only_for_an_eggless_general():
    order = boss_order('ココット')
    names = _strong_card_names(memory(order, {}), order)
    assert 'バグストーム' not in names
    order = boss_order('キャラウェイ')
    names = _strong_card_names(memory(order, {}), order)
    assert names[-1] == 'バグストーム'
    assert len(names) == 15


def test_empty_boss_kit_is_filled_in_priority_order_under_the_id_budget():
    order = boss_order()
    stock = {'キャトルミュー': 1, 'ゼンマイン': 1, 'フットバース': 1, 'ノリウツール': 1}
    mem = memory(order, stock)
    assert _strong_card_inventory(mem, order, inventory(), []) is True
    assert mem['strong_card_kit']['5-BX'] == ['キャトルミュー', 'ゼンマイン', 'フットバース']
    assert kit._deploy_cards(order, mem) == ['キャトルミュー', 'ゼンマイン', 'フットバース']
    assert sum(kit.CARD_IDS[c] for c in kit._deploy_cards(order, mem)) < kit.ENEMY_EGG_CARD_ID_SUM


def test_cattlemyu_does_not_displace_higher_priority_cards():
    order = boss_order()
    stock = {'エンジェリン': 1, 'キャトルミュー': 1, 'フットバース': 1}
    mem = memory(order, stock)
    assert _strong_card_inventory(mem, order, inventory(), []) is True
    # エンジェリン22 + キャトルミュー28 crosses the enemy-egg ID budget, so
    # rank-10 キャトルミュー waits; it never pushes rank-3 エンジェリン out.
    assert kit._deploy_cards(order, mem) == ['エンジェリン', 'フットバース']


def test_id_budget_keeps_chart_cards_instead_of_displacing_them():
    order = boss_order(cards=('クースカン', 'ノリウツール'))
    stock = {'キャトルミュー': 1, 'クースカン': 1, 'ノリウツール': 1}
    mem = memory(order, stock)
    wanted = kit._deploy_cards(order, mem)
    assert _strong_card_inventory(mem, order, inventory(), wanted) is False
    assert 'strong_card_kit' not in mem
    assert kit._deploy_cards(order, mem) == ['クースカン', 'ノリウツール']


def test_bugstorm_can_fill_a_slot_only_for_an_eggless_general():
    for general, expected in (('キャラウェイ', True), ('ココット', False)):
        order = boss_order(general)
        mem = memory(order, {'バグストーム': 1})
        assert _strong_card_inventory(mem, order, inventory(), []) is expected
        assert ('バグストーム' in (mem.get('strong_card_kit', {}).get('5-BX') or ())) is expected


def battle_mem(card, *, ally='ココット'):
    cur = {'enemy': 'だいまおう', 'ally': ally, 'enemy_hp': 500, 'ally_hp': 80,
           'start_enemy_hp': 500, 'start_ally_hp': 80, 'side': 'attack', 'step': '5-BX',
           'castle': 'ボス', 'cards_used': [], 'cards_selected': [], 'cards_unclassified': [],
           'ally_soldiers': 20, 'enemy_soldiers': 0, 'entry_evidence': 'measured_boss_entry'}
    return {'chapter': 5, 'tick': 1, 'battle': cur}, cur


def test_all_priority_cards_pass_the_measured_boss_gate():
    for card in reference.BOSS_CARRY_CARDS:
        ally = 'キャラウェイ' if card == 'バグストーム' else 'ココット'
        mem, cur = battle_mem(card, ally=ally)
        gate = rules._card_damage_gate(mem, cur, card, listed_cards=[card])
        assert gate['allowed'] is True, (card, gate['role'], gate['estimate'])


def test_angelin_is_carried_by_priority_but_not_an_opening_strong_card():
    from docich.hanjuku.judgment.battle import _strong_card_tactics
    from docich.hanjuku.state.regions import plan as _plan_region

    step = '5-BX'
    mem = {'chapter': 5, 'strong_card_kit': {step: ['エンジェリン', 'ファバード']},
           'kit_spent': {}, '_records': []}
    _plan_region(mem)['order_context'] = {step: {'observed_metric': {
        'cards': ['エンジェリン', 'ファバード']}}}
    cur = {'step': step, 'ally': 'ココット', 'enemy': 'だいまおう'}
    cards = [t['card'] for t in _strong_card_tactics(mem, cur, 'だいまおう')]
    assert cards == ['ファバード']
