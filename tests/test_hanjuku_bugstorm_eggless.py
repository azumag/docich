"""バグストーム: 卵なし将軍だけが携行し、モンスターへだけ使う。"""

from docich import hanjuku_policy as p
from docich import hanjuku_reference as reference
from docich.hanjuku.flows import battle as battle_flow
from docich.hanjuku.flows import battle_menus
from docich.hanjuku.flows.deploy import _cursor_card_step, _strong_card_inventory
from docich.hanjuku.judgment import battle as rules
from docich.hanjuku.state.regions import world as _world
from docich.hanjuku.strategy import kit


def test_eggless_general_helper_is_static_and_fail_closed():
    assert reference.is_eggless_general('キャラウェイ') is True
    assert reference.is_eggless_general('ポセイドン') is True   # 強くても卵なし
    assert reference.is_eggless_general('ココット') is False
    assert reference.is_eggless_general('どうし') is False      # しゅじんこうへ正規化
    assert reference.is_eggless_general('不明な将軍') is False
    assert reference.is_eggless_general(None) is False
    assert reference.MONSTER_ONLY_EGGLESS_CARDS == ('バグストーム',)


def test_auto_carry_permits_bugstorm_only_for_an_eggless_general():
    stock = {'バグストーム': 2, 'クースカン': 2}
    for general, expected in (('キャラウェイ', True), ('ポセイドン', True),
                              ('ココット', False), ('不明な将軍', False), (None, False)):
        mem = {'chapter': 3, 'tick': 1, '_records': [], 'card_stock': stock}
        cards = kit._auto_carry_safe_cards(mem, {'step': 's1', 'general': general})
        assert ('バグストーム' in cards) is expected, general
        assert 'クースカン' in cards


def test_deploy_cards_keeps_explicit_bugstorm_only_for_an_eggless_general():
    for target, chapter in (('ドンダム', 1), ('けっかい', 1)):
        for general, expected in (('キャラウェイ', True), ('ココット', False),
                                  ('不明な将軍', False)):
            order = {'step': f'{chapter}-X', 'general': general, 'source': 'イーピヨル',
                     'target': target, 'cards': ['バグストーム'], 'after': None}
            mem = {'chapter': chapter, 'tick': 1, '_records': []}
            assert ('バグストーム' in kit._deploy_cards(order, mem)) is expected, (target, general)


def test_cursor_card_step_takes_bugstorm_only_for_an_eggless_general():
    def inventory():
        return {'rows': [{'card': 'バグストーム', 'stock': 2, 'y': 55}],
                'selected_y': 55, 'remaining': 1, 'inventory_evidence': {},
                'observed_rows': []}

    mem = {'chapter': 9, 'tick': 1, 'picked': [], '_records': []}
    order = {'step': '9-X', 'general': 'キャラウェイ', 'target': 'アルマムーン', 'cards': ()}
    actions = _cursor_card_step(None, mem, order, inventory(), mem['picked'])
    assert actions == [p.pad('a')]
    assert mem['picked'] == ['バグストーム']

    for general in ('ココット', '不明な将軍', None):
        mem = {'chapter': 9, 'tick': 1, 'picked': [], '_records': []}
        order = {'step': '9-X', 'general': general, 'target': 'アルマムーン', 'cards': ()}
        actions = _cursor_card_step(None, mem, order, inventory(), mem['picked'])
        assert actions == [p.pad('down')], general
        assert mem['picked'] == []


def test_strong_card_inventory_adds_bugstorm_only_for_an_eggless_general():
    def inventory():
        return {'rows': [{'card': 'バグストーム', 'stock': 1, 'y': 55}],
                'selected_y': 55, 'remaining': 3, 'inventory_evidence': {},
                'observed_rows': []}

    for general, expected in (('キャラウェイ', True), ('ココット', False)):
        order = {'step': '1-X', 'general': general, 'source': 'イーピヨル',
                 'target': 'ドンダム', 'cards': (), 'after': None}
        mem = {'chapter': 1, 'tick': 1, 'picked': [], '_records': [],
               'card_stock': {'バグストーム': 1}}
        assert _strong_card_inventory(mem, order, inventory(), []) is expected
        assert ((mem.get('strong_card_kit') or {}).get('1-X') == 'バグストーム') is expected


def _battle_mem(ally='キャラウェイ', enemy='タピオカ', **extra):
    cur = {'enemy': enemy, 'ally': ally, 'enemy_hp': 60, 'ally_hp': 30,
           'start_enemy_hp': 60, 'start_ally_hp': 30, 'side': 'attack',
           'step': 'S1', 'castle': 'ドンダム', 'cards_used': [],
           'cards_selected': [], 'cards_unclassified': []}
    cur.update(extra)
    return {'chapter': 1, 'tick': 1, 'battle': cur}, cur


def _gate(mem, cur):
    return rules._card_damage_gate(mem, cur, 'バグストーム', listed_cards=['バグストーム'])


def test_bugstorm_gate_allows_only_eggless_ally_against_monsters():
    mem, cur = _battle_mem(card_summon_observed=True)
    gate = _gate(mem, cur)
    assert cur and gate['allowed'] is True
    assert gate['role'] == 'eggless_monster_target'
    assert gate['estimate']['target_kind'] == 'egg_monster'

    mem, cur = _battle_mem(enemy='ハードロボ')
    gate = _gate(mem, cur)
    assert gate['allowed'] is True
    assert gate['estimate']['target_kind'] == 'boss_monster'


def test_bugstorm_gate_rejects_generals_unknown_targets_and_egged_allies():
    for kwargs in ({}, {'enemy': 'クイーン'}, {'card_context_unclassified': True}):
        mem, cur = _battle_mem(enemy_hp=60, ally_hp=6, **kwargs)
        gate = _gate(mem, cur)
        assert gate['allowed'] is False
        assert gate['role'] == 'eggless_monster_target_required'

    for ally in ('ココット', 'どうし', '不明な将軍'):
        mem, cur = _battle_mem(ally=ally, card_summon_observed=True)
        gate = _gate(mem, cur)
        assert gate['allowed'] is False
        assert gate['role'] == 'eggless_monster_target_required'


def test_critical_card_spend_never_overrides_the_bugstorm_target_rule():
    # 危機的な通常将軍戦（critical_card_spend が他札を許可する条件）でも、
    # バグストームの対将軍使用は許可しない。
    mem, cur = _battle_mem(enemy='クミン', enemy_hp=60, ally_hp=6)
    gate = _gate(mem, cur)
    assert rules._ordinary_general_losing_battle(cur) is True
    assert gate['allowed'] is False
    assert gate['role'] == 'eggless_monster_target_required'


def test_card_usability_tracks_the_live_target():
    mem, cur = _battle_mem()
    assert battle_menus._card_usable_in_battle(mem, cur, 'バグストーム') is False
    cur['card_summon_observed'] = True
    assert battle_menus._card_usable_in_battle(mem, cur, 'バグストーム') is True
    mem, cur = _battle_mem(enemy='ハードロボ')
    assert battle_menus._card_usable_in_battle(mem, cur, 'バグストーム') is True
    mem, cur = _battle_mem(ally='ココット', card_summon_observed=True)
    assert battle_menus._card_usable_in_battle(mem, cur, 'バグストーム') is False


def _planned_mem(general):
    step = 'I:x:bugstorm'
    order = {'step': step, 'general': general, 'source': 'イーピヨル',
             'target': 'ドンダム', 'cards': ['バグストーム', 'ミックミー'], 'after': None}
    mem = {'chapter': 3, 'tick': 1, 'orders': {step: 'launched'}, '_records': []}
    _world(mem)['launched_orders'] = {step: order}
    return mem, step


def test_planned_battle_cards_filter_bugstorm_until_a_monster_target_exists():
    mem, step = _planned_mem('キャラウェイ')
    cur = {'step': step, 'ally': 'キャラウェイ', 'enemy': 'タピオカ',
           'enemy_hp': 40, 'ally_hp': 20, 'side': 'attack'}
    assert battle_flow._planned_battle_cards(mem, cur, 'タピオカ') == ['ミックミー']

    cur['card_summon_observed'] = True
    assert battle_flow._planned_battle_cards(mem, cur, 'タピオカ') == ['バグストーム', 'ミックミー']

    mem, step = _planned_mem('キャラウェイ')
    cur = {'step': step, 'ally': 'キャラウェイ', 'enemy': 'ハードロボ',
           'enemy_hp': 500, 'ally_hp': 20, 'side': 'attack'}
    assert battle_flow._planned_battle_cards(mem, cur, 'ハードロボ') == ['バグストーム', 'ミックミー']


def test_carried_opening_tactics_wait_for_a_monster_target(monkeypatch):
    cards = ['バグストーム']
    monkeypatch.setattr(battle_flow, '_order_for_step',
                        lambda _mem, step: {'step': step, 'general': 'キャラウェイ',
                                            'cards': list(cards)})
    monkeypatch.setattr(battle_flow, 'bound_fields',
                        lambda _order, _mem: {'general': 'キャラウェイ', 'cards': list(cards)})

    mem, cur = _battle_mem()
    assert [t['card'] for t in battle_flow._carried_opening_tactics(mem, cur, [])] == []
    cur['card_summon_observed'] = True
    assert [t['card'] for t in battle_flow._carried_opening_tactics(mem, cur, [])] == ['バグストーム']

    mem, cur = _battle_mem(enemy='ハードロボ')
    assert [t['card'] for t in battle_flow._carried_opening_tactics(mem, cur, [])] == ['バグストーム']


def test_remaining_cards_rejoin_bugstorm_from_the_confirmed_kit_after_a_summon(monkeypatch):
    monkeypatch.setattr(battle_menus, '_confirmed_carried_kit',
                        lambda _mem, _cur: ['クースカン', 'バグストーム'])
    mem, cur = _battle_mem()
    cur['planned_cards'] = ['クースカン']
    assert battle_menus._remaining_carried_cards(mem, cur) == ['クースカン']
    cur['card_summon_observed'] = True
    assert battle_menus._remaining_carried_cards(mem, cur) == ['クースカン', 'バグストーム']
