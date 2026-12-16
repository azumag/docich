"""切り札携行の統一優先順と、エンジェリン温存/使用判定の回帰テスト。"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich import hanjuku_chart as chart
from docich import hanjuku_reference as reference
from docich.hanjuku.flows import deploy
from docich.hanjuku.flows import battle as battle_flow
from docich.hanjuku.judgment import battle as rules
from docich.hanjuku.state.regions import plan as _plan_region
from docich.hanjuku.strategy import kit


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


def sortie(target='キカンドン', general='ココット', cards=(), stock=None, chapter=5, step='x'):
    mem = {'chapter': chapter, 'tick': 1, 'month': '2-6', 'picked': [],
           'card_stock': dict(stock or {}), '_records': []}
    order = {'step': step, 'general': general, 'source': 'プトレマイス',
             'cards': tuple(cards), 'target': target, 'after': None}
    _plan_region(mem)['sortie_general'] = {order['step']: general}
    return mem, order


def light_battle(**extra):
    cur = {'ally': 'ココット', 'enemy': 'クミン', 'ally_hp': 22, 'enemy_hp': 20,
           'ally_soldiers': 0, 'enemy_soldiers': 0,
           'start_ally_hp': 24, 'ref_ally_hp': 24, 'side': 'attack', 'step': 'x'}
    cur.update(extra)
    return cur


def test_wave_cards_join_normal_auto_carry_and_additional_carry():
    mem = {'chapter': 3, 'tick': 100, '_records': [],
           'card_stock': {'ファバード': 1, 'ビッグウェイブ': 1}}
    assert kit._auto_carry_safe_cards(mem, {'step': 's1', 'target': 'キカンドン'}) == [
        'ビッグウェイブ', 'ファバード']

    mem, order = sortie(stock={'ファバード': 2, 'ビッグウェイブ': 1})
    inv = inventory([('ビッグウェイブ', 1), ('ファバード', 1)])
    assert deploy._strong_card_inventory(mem, order, inv, []) is True
    assert mem['strong_card_kit']['x'] == 'ファバード'  # priority order beats list order


def test_wave_cards_are_selectable_in_normal_battle_use():
    for card in ('ファバード', 'ビッグウェイブ'):
        cur = light_battle(ally_hp=24, enemy_hp=60 if card == 'ビッグウェイブ' else 20)
        assert rules._card_gate_choice({}, cur, [card], [card]) == card


def test_boss_kit_may_exceed_the_egg_id_budget_but_normal_kit_may_not():
    cards = ('エンジェリン', 'ファバード', 'ハリケーン')  # 22+31+30 = 83
    mem, boss_order = sortie(target=chart.boss_castle(5), cards=cards)
    assert kit._deploy_cards(boss_order, mem) == list(cards)
    assert sum(kit.CARD_IDS[c] for c in cards) >= kit.ENEMY_EGG_CARD_ID_SUM

    mem, normal_order = sortie(target='キカンドン', cards=cards)
    normal = kit._deploy_cards(normal_order, mem)
    assert normal == ['エンジェリン']
    assert sum(kit.CARD_IDS[c] for c in normal) < kit.ENEMY_EGG_CARD_ID_SUM


def test_boss_additional_carry_bypasses_the_id_budget_but_normal_carry_keeps_it():
    inv = inventory([('ハリケーン', 1)])
    mem, boss_order = sortie(target=chart.boss_castle(5), stock={'ハリケーン': 1})
    assert deploy._strong_card_inventory(mem, boss_order, inv, ['ファバード', 'エンジェリン']) is True
    assert mem['strong_card_kit']['x'] == 'ハリケーン'

    mem, normal_order = sortie(target='キカンドン', stock={'ハリケーン': 1})
    assert deploy._strong_card_inventory(mem, normal_order, inv, ['ファバード', 'エンジェリン']) is False
    assert 'strong_card_kit' not in mem


def test_normal_additional_carry_priority_excludes_balmung_and_gates_bugstorm():
    mem, order = sortie(target='キカンドン', general='ココット')
    assert deploy._strong_card_names(mem, order) == (
        'グルミー', 'エンジェリン', 'ファバード', 'ハリケーン', 'ビッグウェイブ',
        'マグネガキン', 'リューキーシ', 'ドデカヘー', 'キャトルミュー', 'ゼンマイン',
        'ミックミー', 'フットバース', 'ノリウツール', 'クースカン')

    mem, eggless_order = sortie(target='キカンドン', general='キャラウェイ')
    eggless = deploy._strong_card_names(mem, eggless_order)
    assert eggless[-2:] == ('クースカン', 'バグストーム')
    mem, boss_order = sortie(target=chart.boss_castle(5), general='ココット')
    boss = deploy._strong_card_names(mem, boss_order)
    assert boss[:2] == ('バルムンク', 'グルミー')
    assert 'バグストーム' not in boss


def test_strong_cards_fill_free_slots_in_priority_order():
    mem, order = sortie(cards=('フットバース',), stock={'ゼンマイン': 2, 'ノリウツール': 2})
    inv = inventory([('ゼンマイン', 2), ('ノリウツール', 2)])
    assert deploy._strong_card_inventory(mem, order, inv, ['フットバース']) is True
    assert mem['strong_card_kit']['x'] == ['ゼンマイン', 'ノリウツール']
    assert deploy._deploy_cards(order, mem) == ['フットバース', 'ゼンマイン', 'ノリウツール']
    rec = next(r for r in mem['_records'] if r['decision'] == 'strong_card_kit')
    assert rec['observed_metric']['chosen'] == ['ゼンマイン', 'ノリウツール']
    assert rec['observed_metric']['id_sum'] == 29


def test_multiple_strong_cards_each_get_strong_only_battle_tactics():
    mem = {'strong_card_kit': {'x': ['ゼンマイン', 'ノリウツール']}}
    _plan_region(mem)['order_context'] = {
        'x': {'observed_metric': {'cards': ['フットバース', 'ゼンマイン', 'ノリウツール']}}}
    cur = light_battle()
    assert rules._strong_cards_carried(mem, cur) == ['ゼンマイン', 'ノリウツール']
    tactics = rules._strong_card_tactics(mem, cur, 'クミン')
    assert [t['card'] for t in tactics] == ['ゼンマイン', 'ノリウツール']
    assert all(t['strong_only'] is True for t in tactics)


def test_a_newly_freed_slot_extends_an_existing_strong_card_kit():
    mem, order = sortie(cards=('ブラッキー',), stock={'フットバース': 1, 'ノリウツール': 1})
    mem['picked'] = ['ブラッキー']
    mem['strong_card_kit'] = {'x': 'フットバース'}
    inv = inventory([('フットバース', 1), ('ノリウツール', 1)])
    inv['remaining'] = 2
    assert deploy._strong_card_inventory(mem, order, inv, ['フットバース']) is True
    assert mem['strong_card_kit']['x'] == ['フットバース', 'ノリウツール']
    assert deploy._deploy_cards(order, mem) == ['ブラッキー', 'フットバース', 'ノリウツール']
    rec = next(r for r in mem['_records'] if r['decision'] == 'strong_card_kit')
    assert rec['observed_metric']['chosen'] == ['ノリウツール']


def test_mickmee_joins_zeus_when_favard_leaves_a_charted_slot_free():
    mem, order = sortie(target='アルカ', general='ゼウス', cards=('グリンボー', 'グリンボー', 'ファバード'),
                        stock={'ミックミー': 2}, chapter=4, step='4-C1')
    mem['card_drop'] = {'4-C1': ['ファバード']}
    mem['picked'] = ['グリンボー', 'グリンボー']
    inv = inventory([('ミックミー', 2)])
    inv['remaining'] = 1
    assert deploy._strong_card_inventory(mem, order, inv, []) is True
    assert mem['strong_card_kit']['4-C1'] == 'ミックミー'
    assert deploy._deploy_cards(order, mem) == ['グリンボー', 'グリンボー', 'ミックミー']
    rec = next(r for r in mem['_records'] if r['decision'] == 'strong_card_kit')
    assert rec['observed_metric']['id_sum'] == 27


def test_reserved_strong_card_fallback_does_not_crash_when_boss_kit_is_none(monkeypatch):
    mem, order = sortie(target='キカンドン', stock={'グルミー': 1, 'ファバード': 1})
    inv = inventory([('グルミー', 1), ('ファバード', 1)])
    monkeypatch.setattr(deploy, 'boss_card_reserved',
                        lambda mem, order, card: card == 'グルミー')
    monkeypatch.setattr(deploy, 'boss_kit', lambda mem: None)
    assert deploy._strong_card_inventory(mem, order, inv, []) is True
    assert mem['strong_card_kit']['x'] == 'ファバード'


def test_angel_is_conserved_with_an_egg_and_light_or_soldier_only_damage():
    mem = {'egg_uses': {'ココット': 1}}
    for hp in (20, 22, 23):  # ココット最大HP24の80〜95%付近
        assert rules._card_healing_needed(mem, light_battle(ally_hp=hp)) is False
    soldier_only = light_battle(ally_hp=24, ally_soldiers=3)
    assert rules._card_healing_needed(mem, soldier_only) is False


def test_angel_is_conserved_at_full_hp_even_after_the_egg_is_spent():
    mem = {'egg_uses': {'ココット': 0}}
    assert rules._card_healing_needed(mem, light_battle(ally_hp=24)) is False


def test_angel_is_used_at_critical_or_half_hp_or_after_egg_loss():
    for hp in (12, 11, 1):
        assert rules._card_healing_needed({}, light_battle(ally_hp=hp)) is True
    assert rules._card_healing_needed({'egg_uses': {'ココット': 0}}, light_battle(ally_hp=20)) is True
    assert rules._card_healing_needed({}, light_battle(ally_hp=20, ally_egg_lost=True)) is True
    assert rules._card_healing_needed({}, light_battle(ally_hp=20, own_egg_zero_observed=True)) is True


def test_angel_is_fail_closed_when_hp_is_unread_or_dead():
    cur = light_battle(ally_hp=None)
    assert rules._card_healing_needed({}, cur) is False
    assert rules._card_gate_choice({}, cur, ['エンジェリン'], ['エンジェリン']) is None
    cur['ally_hp'] = 0
    assert rules._card_healing_needed({}, cur) is False


def test_normal_gate_excludes_an_unneeded_angel_and_never_evaluates_none(monkeypatch):
    calls = []
    original = rules._card_damage_gate
    def spy(mem, cur, card, *, listed_cards=None):
        calls.append(card)
        return original(mem, cur, card, listed_cards=listed_cards)
    monkeypatch.setattr(rules, '_card_damage_gate', spy)
    cur = light_battle(ally_hp=22)
    assert rules._card_gate_choice({}, cur, ['エンジェリン'], ['エンジェリン']) is None
    assert None not in calls


def test_boss_gate_uses_another_priority_card_while_conserving_angel():
    cur = light_battle(ally_hp=22, enemy='ハードロボ', enemy_hp=500,
                       entry_evidence='measured_boss_entry')
    assert rules._card_gate_choice({}, cur, ['エンジェリン', 'ファバード'],
                                   ['エンジェリン', 'ファバード']) == 'ファバード'
    assert rules._card_gate_choice({}, cur, ['エンジェリン'], ['エンジェリン']) is None
    cur['ally_hp'] = 12
    assert rules._card_gate_choice({}, cur, ['エンジェリン', 'ファバード'],
                                   ['エンジェリン', 'ファバード']) == 'エンジェリン'


def opening_cards(mem, cur, order, carried, monkeypatch):
    monkeypatch.setattr(battle_flow, '_order_for_step', lambda mem, step: order)
    monkeypatch.setattr(battle_flow, 'bound_fields',
                        lambda order, mem: {'general': cur['ally'], 'cards': list(carried)})
    return [tactic['card'] for tactic in battle_flow._carried_opening_tactics(mem, cur, [])]


def test_opening_carry_conserves_unneeded_angel_in_normal_and_boss_battles(monkeypatch):
    normal_order = {'step': 'x', 'target': 'キカンドン', 'cards': (), 'general': 'ココット'}
    cur = light_battle(ally_hp=22)
    mem = {'chapter': 5, 'tick': 1, '_records': []}
    assert opening_cards(mem, cur, normal_order, ['エンジェリン', 'ゼンマイン'], monkeypatch) == ['ゼンマイン']
    assert opening_cards(mem, cur, normal_order, ['エンジェリン'], monkeypatch) == []

    boss_order = {'step': 'x', 'target': chart.boss_castle(5), 'cards': (), 'general': 'ココット'}
    boss_cur = light_battle(ally_hp=22, enemy='ハードロボ', enemy_hp=500,
                            entry_evidence='measured_boss_entry')
    assert opening_cards(mem, boss_cur, boss_order, ['エンジェリン', 'ゼンマイン'], monkeypatch) == ['ゼンマイン']


def test_opening_carry_uses_angel_first_when_healing_is_needed(monkeypatch):
    order = {'step': 'x', 'target': 'キカンドン', 'cards': (), 'general': 'ココット'}
    cur = light_battle(ally_hp=12)
    mem = {'chapter': 5, 'tick': 1, '_records': []}
    assert opening_cards(mem, cur, order, ['エンジェリン', 'ゼンマイン'], monkeypatch) == [
        'エンジェリン', 'ゼンマイン']
