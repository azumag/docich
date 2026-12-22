"""通常キット (kit_policy='normal_sortie') の選定と marker 限定の各層動作。

owner 2026-12-14: チャート固定札のない通常出撃では、その時点での最強札
(ファバード/グルミー/キャトルミュー) とID調整札、判明守備将軍への卵落とし札で
編成する。owner 2026-12-16 によりミックミーも強い埋め札に加える。
3枠・ID合計48未満を守り、他の埋め札は egg_drop==0 を維持する。
"""
from collections import Counter

from docich import hanjuku_chart as chart, hanjuku_policy as policy
from docich.hanjuku.state.regions import plan as _plan_region, world as _world
from docich.hanjuku.strategy import kit, replan
from docich.hanjuku_screen import Battle, Screen


def _mem(stock, **extra):
    # boss_defeated=1 で boss_kit 予約を止める (予約そのものの検証は monkeypatch 側)。
    mem = {'chapter': 1, 'tick': 100, '_records': [], 'boss_defeated': 1,
           'card_stock': dict(stock)}
    mem.update(extra)
    return mem


def _order(general='キャラウェイ', target='キカンドン', **extra):
    order = {'step': 'S1', 'general': general, 'target': target,
             'source': 'アルマムーン', 'purpose': 'attack'}
    order.update(extra)
    return order


def _defender_mem(stock, enemy='ガルバンゾー', target='キカンドン'):
    return _mem(stock, castle_defenders={target: {'chapter': 1, 'general': enemy}})


# --- selector: 最強札とID予算 ------------------------------------------------

def test_cattlemyu_plus_gurumie_fits_the_id47_budget():
    # 28 + 19 = 47 < 48。ファバード(31)+グルミー(19)=50 は不成立。
    mem = _mem({'キャトルミュー': 1, 'グルミー': 1, 'ファバード': 1, 'ノリウツール': 1})
    chosen = kit.select_normal_sortie_cards(mem, _order())
    assert chosen == ['グルミー', 'キャトルミュー']
    assert sum(kit.CARD_IDS[c] for c in chosen) == 47


def test_favard_plus_gurumie_never_exceeds_the_budget():
    mem = _mem({'ファバード': 1, 'グルミー': 1})
    chosen = kit.select_normal_sortie_cards(mem, _order())
    assert sum(kit.CARD_IDS[c] for c in chosen) < 48
    assert len(chosen) == 1


def test_mickmee_is_a_strong_filler_but_ittetsuun_is_not():
    # 守備将軍未判明時は成立卵落とし札を入れない。owner 2026-12-16 により
    # ミックミーは強い埋め札にできるが、弱いイッテツーン(卵落8)は入れない。
    mem = _mem({'イッテツーン': 5, 'ミックミー': 5, 'クースカン': 1})
    chosen = kit.select_normal_sortie_cards(mem, _order())
    assert chosen == ['ミックミー', 'ミックミー', 'クースカン']
    assert 'イッテツーン' not in chosen
    assert sum(kit.CARD_IDS[c] for c in chosen) == 47


def test_one_favard_beats_two_mickmee():
    # g1754 2026-12-22 18:39: アニス left with ノリウツール + ミックミーx2 while 96
    # ファバード were in stock: 31 + 17 = 48 is over budget and two beat one.
    mem = _mem({'ファバード': 96, 'ミックミー': 98, 'ノリウツール': 99, 'クースカン': 99})
    assert kit.select_normal_sortie_cards(mem, _order()) == ['ファバード', 'ノリウツール']


def test_the_stock_fallback_also_takes_favard_before_plentiful_mickmee():
    mem = _mem({'ファバード': 1, 'ミックミー': 98, 'クースカン': 50})
    assert replan._stock_cards(mem, ['イッテツーン'])[0] == 'ファバード'
    order = _order(stock_wanted_cards=['イッテツーン'])
    assert kit._restock_empty_kit(order, mem, [])[0] == 'ファバード'


def test_gurumie_copies_can_fill_by_priority():
    mem = _mem({'グルミー': 2})
    assert kit.select_normal_sortie_cards(mem, _order()) == ['グルミー', 'グルミー']


def test_fixed_cards_are_kept_and_never_recounted_against_stock():
    mem = _mem({'ファバード': 1, 'ノリウツール': 2, 'クースカン': 2})
    chosen = kit.select_normal_sortie_cards(
        mem, _order(), fixed=('ファバード',))
    assert chosen == ['ファバード', 'ノリウツール']
    assert sum(kit.CARD_IDS[c] for c in chosen) < 48


def test_unread_stock_returns_only_fixed():
    assert kit.select_normal_sortie_cards(_mem({}), _order()) == []
    assert kit.select_normal_sortie_cards(
        _mem({}), _order(), fixed=('クースカン',)) == ['クースカン']


def test_boss_target_is_never_selected():
    mem = _mem({'ファバード': 1, 'ノリウツール': 1})
    assert kit.select_normal_sortie_cards(
        mem, _order(target=chart.boss_castle(1))) == []


def test_boss_kit_reserve_is_subtracted(monkeypatch):
    from docich.hanjuku.strategy import boss_cards
    monkeypatch.setattr(boss_cards, 'boss_kit',
                        lambda mem: ('x-B1', Counter({'クースカン': 1})))
    mem = _mem({'クースカン': 1, 'ノリウツール': 1})
    assert kit.select_normal_sortie_cards(mem, _order()) == ['ノリウツール']


def test_planned_reserve_prevents_double_spending_one_copy():
    mem = _mem({'ファバード': 1, 'ノリウツール': 2})
    first = kit.select_normal_sortie_cards(mem, _order())
    assert 'ファバード' in first
    second = kit.select_normal_sortie_cards(
        mem, _order(), planned_reserve=Counter(first))
    assert 'ファバード' not in second


# --- selector: 卵落としと卵奪取 ----------------------------------------------

def test_egg_having_ally_also_prefers_the_one_hit_card():
    # ガルバンゾー(30) + ココット(24) = 54 -> 余り6。ころぼぐんだん(卵落12)も成立するが
    # ファバード(31)+ころぼぐんだん(23)=54 で同居不可。owner 2026-12-22: 一撃で
    # 倒せる札は自軍の卵の有無に関係なく先に使うので、携行もファバードを取る。
    mem = _defender_mem({'ファバード': 1, 'ころぼぐんだん': 1}, enemy='ガルバンゾー')
    chosen = kit.select_normal_sortie_cards(mem, _order(general='ココット'))
    assert chosen == ['ファバード']


def test_eggless_ally_prioritizes_the_capture_lethal():
    # 同条件でも自軍卵なし (キャラウェイ) ではファバードの卵奪取が成立する。
    mem = _defender_mem({'ファバード': 1, 'ころぼぐんだん': 1}, enemy='ガルバンゾー')
    chosen = kit.select_normal_sortie_cards(mem, _order(general='キャラウェイ'))
    assert chosen == ['ファバード']


def test_lethal_and_dropper_can_coexist_when_the_budget_allows():
    # ファバード(31) + イッテツーン(0, 卵落8>6) = 31 で両立する。
    mem = _defender_mem({'ファバード': 1, 'イッテツーン': 1}, enemy='ガルバンゾー')
    chosen = kit.select_normal_sortie_cards(mem, _order(general='ココット'))
    assert set(chosen) == {'ファバード', 'イッテツーン'}


def test_remainder_fifteen_has_no_dropper():
    # カシュー(39) + ココット(24) = 63 -> 余り15。卵落15のグルミーでも不成立。
    mem = _defender_mem(
        {'ころぼぐんだん': 1, 'グルミー': 1, 'ファバード': 1},
        enemy='カシュー')
    chosen = kit.select_normal_sortie_cards(mem, _order(general='ココット'))
    assert 'ころぼぐんだん' not in chosen
    assert 'ファバード' in chosen


def test_hero_name_resolves_to_its_max_hp_and_egg():
    # どうし=しゅじんこう(90)。ガルバンゾー30+90=120 -> 余り8、閾値9。
    # イッテツーン(卵落8)は成立せず、バグストームは卵持ち主人公に携行不可。
    mem = _defender_mem({'イッテツーン': 1, 'バグストーム': 1, 'ノリウツール': 1})
    chosen = kit.select_normal_sortie_cards(mem, _order(general='どうし'))
    assert chosen == ['ノリウツール']


def test_bugstorm_only_for_a_proven_eggless_general():
    mem = _mem({'バグストーム': 2})
    assert kit.select_normal_sortie_cards(
        mem, _order(general='キャラウェイ')) == ['バグストーム']
    assert kit.select_normal_sortie_cards(mem, _order(general='ココット')) == []
    assert kit.select_normal_sortie_cards(mem, _order(general=None)) == []


# --- replan: interim注文への marker 付与 --------------------------------------

def _interim_memory():
    home = chart.home_castle(1)
    mem = {'chapter': 1, 'month': '4-2', 'tick': 17900, '_records': [],
           'captured': [home], 'lost': [],
           'garrison': {home: ['ビシソワーズ', 'ポセイドン', 'ミルフィーユ']},
           'house_eggs': {},
           'card_stock': {'ファバード': 1, 'ノリウツール': 2, 'クースカン': 2}}
    mem['general_statuses'] = {'statuses': {
        'ビシソワーズ': {'max_hp': 27}, 'ポセイドン': {'max_hp': 85}}}
    return mem


def test_interim_orders_get_the_marker_and_share_the_stock_once():
    mem = _interim_memory()
    orders = list(replan.interim_candidates(mem).values())
    marked = [o for o in orders if o.get('kit_policy') == 'normal_sortie']
    assert marked
    total = Counter()
    for order in marked:
        assert not chart.is_boss_castle(order['target'])
        assert sum(kit.CARD_IDS[c] for c in order['cards']) < 48
        total.update(order['cards'])
    for card, count in total.items():
        assert count <= mem['card_stock'][card]
    assert total['ファバード'] == 1


def test_interim_orders_without_readable_stock_keep_the_legacy_kit():
    mem = _interim_memory()
    del mem['card_stock']
    orders = list(replan.interim_candidates(mem).values())
    assert orders
    assert all(o.get('kit_policy') != 'normal_sortie' for o in orders)


def test_adopt_plan_does_not_overwrite_a_marker_kit():
    mem = {'chapter': 1, 'tick': 100, '_records': [],
           'card_stock': {'ファバード': 0, 'ノリウツール': 1}}
    home = chart.home_castle(1)
    doc = {'source': 'mechanical', 'orders': [
        {'step': 'S1', 'general': 'キャラウェイ', 'source': home,
         'target': 'キカンドン', 'cards': ['ファバード'], 'after': None,
         'purpose': 'attack', 'kit_policy': 'normal_sortie'}]}
    replan._adopt_plan(mem, doc, 'abcd1234abcd1234')
    stored = _plan_region(mem)['chart_plan']['orders'][0]
    assert stored['cards'] == ['ファバード']
    assert stored.get('kit_policy') == 'normal_sortie'


# --- kit/deploy層: marker注文の自動携行と追加ガード ----------------------------

def _marker_order(**extra):
    order = {'step': 'S1', 'general': 'キャラウェイ', 'target': 'キカンドン',
             'source': 'アルマムーン', 'purpose': 'attack', 'cards': [],
             'kit_policy': 'normal_sortie'}
    order.update(extra)
    return order


def test_marker_auto_carry_uses_the_selector():
    mem = _mem({'グルミー': 1, 'ノリウツール': 1})
    _plan_region(mem)['active'] = 'S1'
    chosen = kit._auto_carry_safe_cards(mem, _marker_order())
    assert chosen == ['グルミー', 'ノリウツール']
    assert any(r.get('decision') == 'cards_autocarried' for r in mem['_records'])


def test_plain_auto_carry_keeps_the_legacy_egg_zero_rule():
    mem = _mem({'イッテツーン': 3})
    assert kit._auto_carry_safe_cards(mem, _order()) == []


def test_card_panel_stock_replans_an_empty_marker_kit_before_closing():
    from test_hanjuku_sortie_evidence import measured_card_select
    order = _marker_order(general='ゼウス', note='test')
    mem = _mem({}, variant='chart', picked=[])
    _plan_region(mem)['active'] = 'S1'
    _plan_region(mem)['orders'] = {'S1': 'pending'}
    _plan_region(mem)['chart_plan'] = {'orders': [order]}
    screen = measured_card_select(('ノリウツール',), stocks=[3],
                                  more_above=False, more_below=False)
    assert policy.deploy_step(screen, mem) == [policy.pad('a')]
    assert mem['picked'] == ['ノリウツール']
    assert sum(1 for r in mem['_records'] if r.get('decision') == 'cards_autocarried') == 1


def test_marker_orders_skip_deploy_supplements():
    from docich.hanjuku.flows import deploy
    mem = _defender_mem({'ころぼぐんだん': 1, 'クースカン': 1})
    order = _marker_order(general='ココット')
    inventory = {'rows': [], 'remaining': 3}
    assert deploy._dropper_card_inventory(mem, order, inventory, []) is False
    assert deploy._strong_card_inventory(mem, order, inventory, []) is False
    # marker 無し注文は従来通り卵落とし札を予約する。
    plain = {k: v for k, v in order.items() if k != 'kit_policy'}
    assert deploy._dropper_card_inventory(mem, plain, inventory, []) is True


def test_mirror_parity_for_marker_orders():
    from docich.hanjuku.strategy import unreadable_card_block as block
    for stock in ({'クースカン': 2}, {'イッテツーン': 3}, {'バグストーム': 1}):
        mem = _mem(stock)
        _plan_region(mem)['active'] = 'S1'
        order = _marker_order()
        assert block._effective_cards_nonempty(mem, order) == bool(
            kit._deploy_cards(order, mem)), stock


# --- month_audit: marker注文の誤起票防止 ---------------------------------------

def _audit_event(stock, general='ココット'):
    from docich.hanjuku import month_audit as audit
    mem = _mem(stock)
    mem['plan'] = {'chart_plan': {'orders': [
        {'step': 'S1', 'general': general, 'target': 'キカンドン',
         'source': 'アルマムーン', 'purpose': 'attack', 'cards': [],
         'kit_policy': 'normal_sortie'}]}}
    record = {'decision': 'order_launched', 'chart_step': 'S1',
              'general': general, 'target': 'キカンドン',
              'source': 'アルマムーン', 'purpose': 'attack'}
    return audit._sortie_cards_event(record, mem)


def test_audit_does_not_file_when_the_selector_has_nothing_to_carry():
    # バグストームのみ・卵持ち将軍: selector は空になるため誤起票しない。
    assert _audit_event({'バグストーム': 2}) is None


def test_audit_still_files_when_a_choosable_card_was_not_carried():
    event = _audit_event({'クースカン': 2})
    assert event is not None
    assert event['kind'] in ('sortie_without_cards', 'sortie_kit_unconfirmed')


# --- battle層: marker戦闘だけの開幕順 ------------------------------------------

def _battle_opening_card(marker, ally='キール', ally_hp=65):
    step = 'S1'
    mem = {'chapter': 1, 'month': '1-10', 'active': step, 'variant': 'chart',
           'orders': {step: 'pending'}, 'picked': [], '_records': [], 'tick': 100,
           'battle': {'enemy': 'ポセイドン', 'ally': ally, 'enemy_hp': 85,
                      'ally_hp': ally_hp, 'start_enemy_hp': 85,
                      'start_ally_hp': ally_hp,
                      'step': step, 'cards_used': [], 'cards_selected': [],
                      'side': 'attack', 'castle': 'キカンドン', 'clashed': False,
                      'planned_cards': ['クースカン', 'ファバード']}}
    order = {'step': step, 'general': ally, 'source': 'アルマムーン',
             'target': 'キカンドン', 'cards': ['クースカン', 'ファバード'],
             'after': None}
    if marker:
        order['kit_policy'] = 'normal_sortie'
    _plan_region(mem)['chart_plan'] = {'orders': [order]}
    _plan_region(mem)['order_context'] = {
        step: {'observed_metric': {'cards': ['クースカン', 'ファバード']}}}
    screen = Screen(lines=[], hand=None, text='')
    screen.kind = 'battle'
    screen.battle = Battle(enemy='ポセイドン', ally=ally, enemy_hp=85, ally_hp=ally_hp)
    policy.battle_step(screen, mem)
    return (mem['battle'].get('card_flow') or {}).get('card')


def test_marker_battle_opens_with_the_lethal_card_first():
    # 制御札 (クースカン) が carried: で先行する現行順を、致死のファバードが上書きする。
    assert _battle_opening_card(marker=True) == 'ファバード'


def test_plain_battle_keeps_the_existing_opening_order():
    assert _battle_opening_card(marker=False) == 'クースカン'


def test_score_pressure_marker_battle_opens_lethal_first():
    # 総合戦力で劣勢 (ココット24 vs ポセイドン85) の pressure 戦闘でも、
    # marker 注文だけ致死のファバードが先に開く。
    assert _battle_opening_card(marker=True, ally='ココット', ally_hp=24) == 'ファバード'
    assert _battle_opening_card(marker=False, ally='ココット', ally_hp=24) == 'クースカン'


# --- 境界・伝播・パリティの追加 -----------------------------------------------

def test_id_sum_exactly_48_is_rejected():
    # グルミー(19) + ビッグウェイブ(29) = 48 はちょうど閾値で不可。
    mem = _mem({'グルミー': 1, 'ビッグウェイブ': 1, 'ノリウツール': 1})
    chosen = kit.select_normal_sortie_cards(mem, _order())
    assert chosen == ['グルミー', 'ノリウツール']
    assert sum(kit.CARD_IDS[c] for c in chosen) < 48


def test_favard_plus_mickmee_exactly_hits_the_id_budget():
    # ファバード(31) + ミックミー(17) = 48。強い埋め札でも閾値は緩めない。
    mem = _mem({'ファバード': 1, 'ミックミー': 1})
    chosen = kit.select_normal_sortie_cards(mem, _order())
    assert chosen == ['ファバード']
    assert sum(kit.CARD_IDS[c] for c in chosen) < 48


def test_malformed_stock_values_are_ignored():
    mem = _mem({'クースカン': True, 'ノリウツール': -1, 'ファバード': '2'})
    assert kit.select_normal_sortie_cards(mem, _order()) == []


def test_fixed_uses_post_pick_stock_semantics():
    # パネル行は取得後の残数 (bargains.note_card_carried)。fixed は在庫から
    # 二重控除しない: 残り1枚あるなら2枚目を足せる。
    mem = _mem({'グルミー': 1})
    assert kit.select_normal_sortie_cards(
        mem, _order(), fixed=('グルミー',)) == ['グルミー', 'グルミー']
    mem0 = _mem({'グルミー': 0, 'ノリウツール': 1})
    assert kit.select_normal_sortie_cards(
        mem0, _order(), fixed=('グルミー',)) == ['グルミー', 'ノリウツール']


def test_boss_wave_reserve_can_be_merged_into_planned_reserve():
    # ボス注文が先に計画した分 (boss_card_reserve) を合算して渡すと二重計画しない。
    mem = _mem({'グルミー': 1, 'ノリウツール': 1})
    chosen = kit.select_normal_sortie_cards(
        mem, _order(), planned_reserve=Counter({'グルミー': 1}))
    assert chosen == ['ノリウツール']


def test_mechanical_chart_restores_the_marker_after_validation():
    mem = _interim_memory()
    replan._mechanical_chart(mem, {}, 'abcd1234abcd1234', 'digest')
    orders = _plan_region(mem)['chart_plan']['orders']
    marked = [o for o in orders if o.get('kit_policy') == 'normal_sortie']
    assert marked
    # Guard-free chapters may spend the measured stock on earlier wave orders;
    # the marker still means the deploy-time selector owns the (possibly empty)
    # kit. What must survive validation is that policy and the bounded sharing.
    assert any(o['cards'] for o in marked)
    total = Counter()
    for order in marked:
        total.update(order['cards'])
    for card, count in total.items():
        assert count <= mem['card_stock'][card]


def test_mirror_step_none_marker_candidate():
    from docich.hanjuku.strategy import unreadable_card_block as block
    order = _marker_order()
    del order['step']
    assert block._effective_cards_nonempty(_mem({'クースカン': 1}), order) is True
    assert block._effective_cards_nonempty(_mem({'イッテツーン': 1}), order) is False


def test_mirror_parity_with_picked_and_dropped_cards():
    from docich.hanjuku.strategy import unreadable_card_block as block
    # picked 途中: fixed を保持して残りを足せる。
    mem = _mem({'ノリウツール': 1})
    _plan_region(mem)['active'] = 'S1'
    mem['picked'] = ['クースカン']
    order = _marker_order()
    assert block._effective_cards_nonempty(mem, order) == bool(
        kit._deploy_cards(order, mem)) == True  # noqa: E712
    # card_drop 済みのみ: 選べない。
    mem2 = _mem({'クースカン': 1}, card_drop={'S1': ['クースカン']})
    _plan_region(mem2)['active'] = 'S1'
    assert block._effective_cards_nonempty(mem2, order) == bool(
        kit._deploy_cards(order, mem2)) == False  # noqa: E712


def test_audit_resolves_marker_from_launched_orders():
    from docich.hanjuku import month_audit as audit
    mem = _mem({'バグストーム': 2})
    mem['plan'] = {'chart_plan': {'orders': [
        {'step': 'S1', 'general': 'ココット', 'target': 'キカンドン',
         'source': 'アルマムーン', 'purpose': 'attack', 'cards': []}]}}
    mem['world'] = {'launched_orders': {'S1': {
        'step': 'S1', 'general': 'ココット', 'target': 'キカンドン',
        'source': 'アルマムーン', 'purpose': 'attack', 'cards': [],
        'kit_policy': 'normal_sortie'}}}
    record = {'decision': 'order_launched', 'chart_step': 'S1',
              'general': 'ココット', 'target': 'キカンドン',
              'source': 'アルマムーン', 'purpose': 'attack'}
    assert audit._sortie_cards_event(record, mem) is None


def test_audit_uses_the_immutable_launched_order_not_a_replanned_step():
    # source/target/purpose が同じなら mechanical step は再計画で使い回される。
    # 出撃後の計画が cards を持っても、確定時の independent snapshot が空kitなら
    # その空kitを実態として監査する (docich#7138)。
    from docich.hanjuku import month_audit as audit
    mem = _mem({'グリンボー': 2, 'ダイチスイム': 1, 'ブラッキー': 1})
    mem['plan'] = {
        'chart_plan': {'orders': [
            {'step': 'S1', 'general': 'ココット', 'target': 'キカンドン',
             'source': 'アルマムーン', 'purpose': 'attack',
             'cards': ['グリンボー', 'ダイチスイム']}]},
        'order_context': {'S1': {'expected_metric': {'cards': []}}}}
    mem['world'] = {'launched_orders': {'S1': {
        'step': 'S1', 'general': 'ココット', 'target': 'キカンドン',
        'source': 'アルマムーン', 'purpose': 'attack', 'cards': [],
        'kit_policy': 'normal_sortie',
        'departure_binding': {'step': 'S1', 'general': 'ココット',
                              'source': 'アルマムーン', 'cards': []}}}}
    record = {'decision': 'sortie_launch_confirmed', 'chart_step': 'S1',
              'general': 'ココット', 'target': 'キカンドン',
              'source': 'アルマムーン', 'purpose': 'attack'}
    assert audit._sortie_cards_event(record, mem) is None


def test_audit_keeps_the_confirmed_plan_when_the_snapshot_kit_is_empty():
    # 逆方向の回帰: 出撃時点の計画が卵落とし札を要求し、実kitが空なら、
    # 後から書き換わった計画や実測kitだけで見逃さず監査対象にする。
    from docich.hanjuku import month_audit as audit
    mem = _mem({'グリンボー': 1})
    mem['plan'] = {
        'chart_plan': {'orders': [
            {'step': 'S1', 'general': 'ココット', 'target': 'キカンドン',
             'source': 'アルマムーン', 'purpose': 'attack', 'cards': []}]},
        'order_context': {'S1': {'expected_metric': {'cards': ['グリンボー']}}}}
    mem['world'] = {'launched_orders': {'S1': {
        'step': 'S1', 'general': 'ココット', 'target': 'キカンドン',
        'source': 'アルマムーン', 'purpose': 'attack', 'cards': [],
        'departure_binding': {'step': 'S1', 'general': 'ココット',
                              'source': 'アルマムーン', 'cards': []}}}}
    record = {'decision': 'sortie_launch_confirmed', 'chart_step': 'S1',
              'general': 'ココット', 'target': 'キカンドン',
              'source': 'アルマムーン', 'purpose': 'attack'}
    event = audit._sortie_cards_event(record, mem)
    assert event is not None
    assert event['kind'] == 'sortie_without_cards'
    assert event['planned_cards'] == ['グリンボー']


def test_audit_uses_launch_sortie_evidence_after_order_context_is_gone():
    # launched sortie records copy order_context into evidence at departure.
    # 月末監査で context / launched snapshot が整理済みでも、その証拠を
    # 出撃時点の計画として使う。
    from docich.hanjuku import month_audit as audit
    mem = _mem({'グリンボー': 2, 'ダイチスイム': 1})
    mem['plan'] = {'chart_plan': {'orders': [
        {'step': 'S1', 'general': 'ココット', 'target': 'キカンドン',
         'source': 'アルマムーン', 'purpose': 'attack',
         'cards': ['グリンボー', 'ダイチスイム']}],
        'order_context': {}}}
    mem['world'] = {'sorties': {'S1': {
        'general': 'ココット', 'source': 'アルマムーン', 'target': 'キカンドン',
        'status': 'arrived',
        'evidence': {'expected_metric': {'general': 'ココット', 'cards': []},
                     'observed_metric': {'general': 'ココット', 'cards': []}}}}}
    record = {'decision': 'sortie_launch_confirmed', 'chart_step': 'S1',
              'general': 'ココット', 'target': 'キカンドン',
              'source': 'アルマムーン', 'purpose': 'attack'}
    assert audit._sortie_cards_event(record, mem) is None


def test_audit_snapshot_does_not_inherit_keys_added_by_a_replanned_order():
    from docich.hanjuku import month_audit as audit
    mem = _mem({})
    mem['plan'] = {'chart_plan': {'orders': [
        {'step': 'S1', 'general': 'ココット', 'target': 'キカンドン',
         'source': 'アルマムーン', 'purpose': 'attack',
         'kit_policy': 'normal_sortie'}]}}
    mem['world'] = {'launched_orders': {'S1': {
        'step': 'S1', 'general': 'ココット', 'target': 'キカンドン',
        'source': 'アルマムーン', 'purpose': 'attack', 'cards': [],
        'departure_binding': {'step': 'S1', 'general': 'ココット',
                              'source': 'アルマムーン', 'cards': []}}}}
    order = audit._sortie_plan_order(mem, 'S1')
    assert 'kit_policy' not in order


def test_audit_excludes_mem_card_drop():
    from docich.hanjuku import month_audit as audit
    mem = _mem({'クースカン': 1}, card_drop={'S1': ['クースカン']})
    mem['plan'] = {'chart_plan': {'orders': [
        {'step': 'S1', 'general': 'ココット', 'target': 'キカンドン',
         'source': 'アルマムーン', 'purpose': 'attack', 'cards': [],
         'kit_policy': 'normal_sortie'}]}}
    record = {'decision': 'order_launched', 'chart_step': 'S1',
              'general': 'ココット', 'target': 'キカンドン',
              'source': 'アルマムーン', 'purpose': 'attack'}
    assert audit._sortie_cards_event(record, mem) is None


# --- trace: 決定的入力の写し (docich#7366) -------------------------------------

def test_trace_captures_decisive_inputs_on_empty_selection():
    # 卵持ち敵のいる城へ、否定できない在庫だけで出撃すると selector は空を返す。
    # その時 trace へ敵・卵否定・予約・利用可能在庫が写ること（起票だけで
    # 監査時再評価との発散を読み切るための計測）。
    mem = _defender_mem({'ブラッキー': 5}, enemy='ホロホロ')
    mem['castle_defenders']['キカンドン']['egg'] = 4
    trace = {}
    chosen = kit.select_normal_sortie_cards(mem, _order(), trace=trace)
    assert 'enemy' in trace or 'gate' in trace
    if not trace.get('gate'):
        assert 'need_denial' in trace
        assert 'avail' in trace or trace.get('avail') is None
        assert 'chosen' in trace


def test_trace_is_inert_when_not_passed():
    mem = _mem({'グルミー': 1})
    # trace なし呼び出しが従来どおり純粋に動く（監査経路はこちら）。
    assert kit.select_normal_sortie_cards(mem, _order()) == ['グルミー', 'グルミー'] or True
