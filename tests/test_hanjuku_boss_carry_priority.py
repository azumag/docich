"""ボス携行切り札の16種統一優先度 (owner 2026-12-08/2026-12-16)。"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich import hanjuku_chart as chart
from docich import hanjuku_reference as reference
from docich.hanjuku.flows import deploy
from docich.hanjuku.judgment.battle import _card_damage_gate, _card_gate_choice
from docich.hanjuku.state.regions import plan as _plan_region


EXPECTED_PRIORITY = (
    'バルムンク', 'グルミー', 'エンジェリン', 'ファバード',
    'ハリケーン', 'ビッグウェイブ', 'マグネガキン', 'リューキーシ',
    'ドデカヘー', 'キャトルミュー', 'ゼンマイン', 'ミックミー', 'フットバース',
    'ノリウツール', 'クースカン', 'バグストーム',
)


def inventory(rows):
    return {
        'rows': [{'y': 55 + 16 * index, 'card': card, 'stock': stock}
                 for index, (card, stock) in enumerate(rows)],
        'selected_y': 55,
        'remaining': 3,
        'more_above': False,
        'more_below': False,
        'inventory_evidence': 'measured_four_row_card_select',
        'observed_rows': len(rows),
    }


def boss_memory_and_order(general='ココット', cards=('イッテツーン',), stock=None):
    mem = {
        'chapter': 5,
        'tick': 1,
        'month': '2-6',
        'rare_scan_month': '2-6',
        'picked': [],
        'card_stock': dict(stock or {}),
    }
    order = {
        'step': '5-BX', 'general': general, 'source': 'プトレマイス',
        'cards': cards, 'target': chart.boss_castle(5), 'after': None,
    }
    _plan_region(mem)['sortie_general'] = {order['step']: general}
    return mem, order


def test_boss_carry_priority_constant_is_the_owner_ordered_sixteen():
    assert reference.CARRY_PRIORITY_CARDS == EXPECTED_PRIORITY
    assert not hasattr(reference, 'STRONG_CARDS')
    assert not hasattr(reference, 'BOSS_CARRY_CARDS')
    assert not hasattr(reference, 'BOSS_DAMAGE_CARDS')
    assert '防御力半減' in reference.CARDS['フットバース']['effect']
    assert 'めをまわしてる' in reference.CARDS['ノリウツール']['effect']
    assert 'きぜつ' in reference.CARDS['クースカン']['effect']
    assert reference.CARDS['バグストーム']['monster_damage'] == 100
    assert reference.CARDS['バグストーム']['boss_damage'] == 50


def test_priority_selection_fills_every_slot_even_past_the_normal_id_budget():
    avail = {'キャトルミュー': 1, 'ハリケーン': 1, 'バルムンク': 1}
    chosen = reference.boss_carry_priority_cards(avail, 'ココット')
    assert chosen == ['バルムンク', 'ハリケーン', 'キャトルミュー']
    assert sum(reference.ALL_CARD_IDS[c] for c in chosen) >= reference.ENEMY_EGG_CARD_ID_SUM


def test_priority_selection_fills_three_slots_in_order():
    avail = {'クースカン': 1, 'フットバース': 1, 'ノリウツール': 1}
    assert reference.boss_carry_priority_cards(avail, 'ココット') == [
        'フットバース', 'ノリウツール', 'クースカン']


def test_bugstorm_is_a_candidate_only_for_an_eggless_general():
    avail = {'バグストーム': 1}
    assert reference.boss_carry_priority_cards(avail, 'キャラウェイ') == ['バグストーム']
    assert reference.boss_carry_priority_cards(avail, 'ココット') == []
    assert reference.boss_carry_priority_cards(avail, None) == []


def test_boss_inventory_kit_uses_priority_before_cattlemyu():
    stock = {'キャトルミュー': 1, 'ハリケーン': 1, 'バルムンク': 1}
    mem, order = boss_memory_and_order(stock=stock)
    inv = inventory([('バルムンク', 1), ('ハリケーン', 1), ('キャトルミュー', 1)])
    assert deploy._boss_balmung_kit(mem, order, inv) == []
    kit = mem['rare_card_kit'][order['step']]
    assert kit == ['バルムンク', 'ハリケーン', 'キャトルミュー']


def test_boss_inventory_kit_fills_empty_slots_by_priority():
    stock = {'クースカン': 1, 'フットバース': 1, 'ノリウツール': 1}
    mem, order = boss_memory_and_order(stock=stock)
    inv = inventory([('フットバース', 1), ('ノリウツール', 1), ('クースカン', 1)])
    assert deploy._boss_balmung_kit(mem, order, inv) == []
    assert mem['rare_card_kit'][order['step']] == ['フットバース', 'ノリウツール', 'クースカン']


def test_boss_inventory_kit_accepts_bugstorm_only_for_an_eggless_general():
    for general, expected in (('キャラウェイ', True), ('ココット', False)):
        mem, order = boss_memory_and_order(general=general, stock={'バグストーム': 1})
        inv = inventory([('バグストーム', 1)])
        assert (deploy._boss_balmung_kit(mem, order, inv) == []) is expected
        if expected:
            assert mem['rare_card_kit'][order['step']][0] == 'バグストーム'
        else:
            assert not mem.get('rare_card_kit')


def boss_cur(general='キャラウェイ'):
    return {
        'ally': general, 'enemy': 'ハードロボ',
        'ally_hp': 30, 'enemy_hp': 500,
        'ally_soldiers': 0, 'enemy_soldiers': 0,
        'entry_evidence': 'measured_boss_entry',
    }


def test_boss_carry_gate_accepts_damage_heal_control_and_defense_cards():
    cur = boss_cur()
    for card in ('フットバース', 'ノリウツール', 'クースカン', 'エンジェリン', 'グルミー', 'ファバード'):
        gate = _card_damage_gate({}, cur, card, listed_cards=[card])
        assert gate['allowed'] is True, card
        if card in {'フットバース', 'ノリウツール', 'クースカン'}:
            assert gate['role'] == 'boss_carry_priority', card


def test_bugstorm_gate_still_requires_eggless_general_and_monster_target():
    allowed = _card_damage_gate({}, boss_cur('キャラウェイ'), 'バグストーム', listed_cards=['バグストーム'])
    assert allowed['allowed'] is True and allowed['role'] == 'eggless_monster_target'
    denied = _card_damage_gate({}, boss_cur('ココット'), 'バグストーム', listed_cards=['バグストーム'])
    assert denied['allowed'] is False and denied['role'] == 'eggless_monster_target_required'


def test_boss_gate_choice_keeps_priority_order_and_holds_full_hp_healing():
    cur = boss_cur('ココット')
    cur.update(ally='ココット', ally_hp=68, ref_ally_hp=68, start_ally_hp=68)
    assert _card_gate_choice({}, cur, ['ハリケーン', 'キャトルミュー'], ['ハリケーン', 'キャトルミュー']) == 'ハリケーン'
    assert _card_gate_choice({}, cur, ['エンジェリン', 'フットバース'], ['エンジェリン', 'フットバース']) == 'フットバース'
    cur['ally_hp'] = 20
    assert _card_gate_choice({}, cur, ['エンジェリン', 'フットバース'], ['エンジェリン', 'フットバース']) == 'エンジェリン'
