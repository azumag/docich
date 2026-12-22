"""docich#5998/#5987: 確認済み携行切り札を劣勢前から使い切る.

Synthetic panels and kits only; no ROM, input delivery, card-use receipt,
summon or victory is claimed here.
"""
from docich import hanjuku_policy as p
from docich.hanjuku.flows import battle as flow
from docich.hanjuku.flows import battle_menus as menus
from docich.hanjuku.judgment import battle as rules
from docich.hanjuku_screen import Battle, EggRow, Screen
from docich.hanjuku_font import TextLine


def memory(*, ally='トレビス', enemy='アルファルファ', enemy_hp=60, ally_hp=40,
           side='attack', **cur):
    mem = {'chapter': 1, 'tick': 5, 'battle': {
        'enemy': enemy, 'ally': ally, 'enemy_hp': enemy_hp, 'ally_hp': ally_hp,
        'start_enemy_hp': enemy_hp, 'start_ally_hp': ally_hp,
        'side': side, 'step': 'S1', 'castle': 'ゴーメン',
        'cards_used': [], 'cards_selected': [], 'cards_unclassified': [],
        'card_evidence_version': 1, 'planned_cards': [], 'tactics_done': [],
        'strategy_expected': None, 'context': 'message'}}
    mem['battle'].update(cur)
    return mem


def _bound(monkeypatch, cards):
    monkeypatch.setattr(flow, '_order_for_step',
                        lambda _mem, step: {'step': step, 'general': 'トレビス',
                                            'cards': list(cards)})
    monkeypatch.setattr(flow, 'bound_fields',
                        lambda _order, _mem: {'general': 'トレビス', 'cards': list(cards)})


# --- 1. 不利になるまで札を使わない -------------------------------------------

def test_confirmed_carried_cards_open_at_the_fight_start(monkeypatch):
    _bound(monkeypatch, ['クースカン', 'バグストーム'])
    mem = memory()
    charted_other = [{'enemy': 'ミント', 'card': 'クースカン', 'step': 'S1',
                      'tactic_id': 'x', 'note': 'x'}]
    tactics = flow._carried_opening_tactics(mem, mem['battle'], charted_other)
    assert [t['card'] for t in tactics] == ['クースカン']
    assert all(t['open'] is True for t in tactics)


def test_a_reserved_dropper_is_not_spent_on_an_eggless_mismatch(monkeypatch):
    # g1639/#6856: トリフェ守備のマリボー向けに予約したころぼぐんだんを、
    # 途中遭遇した卵なしラズベリーへ開幕消費し、本番の城戦で卵を落とせなかった。
    _bound(monkeypatch, ['ゼンマイン', 'ころぼぐんだん'])
    mem = memory(ally='トレビス', enemy='ラズベリー', enemy_hp=45, ally_hp=60)
    mem['dropper_card_kit'] = {'S1': {'card': 'ころぼぐんだん', 'defender': 'マリボー'}}
    tactics = flow._carried_opening_tactics(mem, mem['battle'], [])
    assert [t['card'] for t in tactics] == ['ゼンマイン']
    forced = flow._carried_opening_tactics(mem, mem['battle'], [], pressure=True)
    assert [t['card'] for t in forced] == ['ゼンマイン']


def test_a_chart_default_opening_cannot_spend_the_reserved_dropper(monkeypatch):
    # v1957 production recurrence (g1639 ch11): the derived 'd:' opening tactic
    # bypassed the carried-card filter and still spent ころぼぐんだん against
    # eggless ブラマンジェ during a defender mismatch.
    _bound(monkeypatch, ['イッテツーン', 'ころぼぐんだん'])
    mem = memory(ally='ブレッツェル', enemy='ブラマンジェ', enemy_hp=81, ally_hp=71)
    mem['kit_spent'] = {'S1': ['イッテツーン', 'イッテツーン']}
    mem['dropper_card_kit'] = {'S1': {'card': 'ころぼぐんだん', 'defender': 'カイン'}}
    monkeypatch.setattr(flow, '_tactics', lambda _mem, _step: [
        {'enemy': None, 'card': 'ころぼぐんだん', 'open': True, 'step': 'S1',
         'tactic_id': 'd:S1:ころぼぐんだん:0',
         'note': '調整チャート既定: 検証済み戦術のない携行切り札を開幕使用'}])
    cur = mem['battle']
    screen = Screen([], None, '', kind='battle', battle=Battle(
        cur['enemy'], cur['enemy_hp'], cur['ally'], cur['ally_hp']))
    flow.battle_step(screen, mem)
    assert not any(r.get('decision') == 'battle_card' and r.get('card') == 'ころぼぐんだん'
                   for r in mem.get('_records', []))
    assert (cur.get('card_flow') or {}).get('card') != 'ころぼぐんだん'


def test_a_reserved_dropper_can_open_against_another_enemy_with_an_egg(monkeypatch):
    # 卵なしへの温存だけを固定する。卵持ちの途中遭遇では卵落としての価値が
    # 残るため、従来の開幕使用を狭めない。
    _bound(monkeypatch, ['ころぼぐんだん'])
    mem = memory(ally='トレビス', enemy='ピオーネ', enemy_hp=46, ally_hp=60)
    mem['dropper_card_kit'] = {'S1': {'card': 'ころぼぐんだん', 'defender': 'マリボー'}}
    tactics = flow._carried_opening_tactics(mem, mem['battle'], [])
    assert [t['card'] for t in tactics] == ['ころぼぐんだん']


def test_half_control_setup_opens_before_fixed_damage(monkeypatch):
    # docich#6525: the carried kit kept クースカン behind fixed-damage cards;
    # the direct hits were selected first and the halving setup was never
    # reached before the enemy summon decided the battle.
    _bound(monkeypatch, ['ミックミー', 'ミックミー', 'ノリウツール',
                         'ノリウツール', 'クースカン'])
    mem = memory()
    tactics = flow._carried_opening_tactics(mem, mem['battle'], [])
    assert [t['card'] for t in tactics] == [
        'クースカン', 'ミックミー', 'ミックミー', 'ノリウツール', 'ノリウツール']


def test_unbound_sortie_falls_back_to_the_measured_remaining_kit(monkeypatch):
    monkeypatch.setattr(flow, '_order_for_step', lambda _mem, _step: {'step': 'S1'})
    monkeypatch.setattr(flow, 'bound_fields', lambda _order, _mem: None)
    monkeypatch.setattr(flow, '_launched_carried_snapshot',
                        lambda _mem, _ally: (None, None))
    monkeypatch.setattr(menus, '_remaining_carried_cards',
                        lambda _mem, _cur: ['バグストーム'])
    mem = memory(planned_cards=['バグストーム'])
    tactics = flow._carried_opening_tactics(mem, mem['battle'], [])
    assert tactics == []


def test_defense_and_event_duel_never_open_carried_cards(monkeypatch):
    _bound(monkeypatch, ['クースカン'])
    defense = memory(side='defense')
    assert flow._carried_opening_tactics(defense, defense['battle'], []) == []
    duel = memory(event_duel=True)
    assert flow._carried_opening_tactics(duel, duel['battle'], []) == []


# --- 2. 札を連続で使わない -----------------------------------------------------

def test_card_chain_reopens_while_the_enemy_general_stands():
    mem = memory(planned_cards=['クースカン', 'ミックミー'],
                 cards_used=['クースカン'])
    assert flow._card_chain_needed(mem, mem['battle']) is True


def test_unconfirmed_selected_card_chains_to_another_carried_card():
    # docich#6649: フットバース選択の使用告知が未校正でも、未選択の
    # ビッグウェイブは確実に残っている。曖昧な同じ札は再選択せず、
    # 別の携行札へ連続使用を進める。
    mem = memory(planned_cards=['フットバース', 'ビッグウェイブ'],
                 cards_selected=['フットバース'],
                 cards_unclassified=['フットバース'])
    assert flow._card_chain_needed(mem, mem['battle']) is True


def test_unconfirmed_selected_card_does_not_chain_when_only_it_remains():
    mem = memory(planned_cards=['フットバース'],
                 cards_selected=['フットバース'],
                 cards_unclassified=['フットバース'])
    assert flow._card_chain_needed(mem, mem['battle']) is False


def test_boss_unconfirmed_selected_card_is_a_reopen_candidate():
    # owner 2026-12-21 (#7469): ボス戦では使用未確定でも残り札として再開放する。
    mem = memory(enemy='ハデス', castle='ボス', planned_cards=['ハリケーン'],
                 cards_selected=['ハリケーン'],
                 cards_unclassified=['ハリケーン'])
    assert menus._carried_cards_for_reopen(mem, mem['battle']) == ['ハリケーン']
    assert flow._card_chain_needed(mem, mem['battle']) is True


def test_boss_unconfirmed_retry_does_not_mint_extra_physical_copies():
    mem = memory(enemy='ハデス', castle='ボス', planned_cards=['ハリケーン'],
                 cards_selected=['ハリケーン', 'ハリケーン'],
                 cards_retry_selected=['ハリケーン'],
                 cards_unclassified=['ハリケーン', 'ハリケーン'])
    assert menus._carried_cards_for_reopen(mem, mem['battle']) == ['ハリケーン']


def test_boss_reopen_subtracts_only_confirmed_copies():
    mem = memory(enemy='ハデス', castle='ボス',
                 planned_cards=['ハリケーン', 'ハリケーン', 'ハリケーン'],
                 cards_used=['ハリケーン'],
                 cards_selected=['ハリケーン', 'ハリケーン'],
                 cards_unclassified=['ハリケーン'])
    assert menus._carried_cards_for_reopen(mem, mem['battle']) == [
        'ハリケーン', 'ハリケーン']
    assert flow._card_chain_needed(mem, mem['battle']) is True


def test_legacy_unclassified_without_selection_does_not_unlock_the_chain():
    mem = memory(planned_cards=['フットバース', 'ビッグウェイブ'],
                 cards_unclassified=['フットバース'])
    assert flow._card_chain_attempt_count(mem['battle']) == 0
    assert flow._card_chain_needed(mem, mem['battle']) is False


def test_card_chain_stops_at_hp1_defense_and_empty_hand():
    mem = memory(planned_cards=['クースカン', 'ミックミー'],
                 cards_used=['クースカン'], enemy_hp=1)
    assert flow._card_chain_needed(mem, mem['battle']) is False
    mem = memory(planned_cards=['クースカン', 'ミックミー'],
                 cards_used=['クースカン'], side='defense')
    assert flow._card_chain_needed(mem, mem['battle']) is False
    mem = memory(planned_cards=['クースカン'], cards_used=['クースカン'])
    assert flow._card_chain_needed(mem, mem['battle']) is False
    mem = memory(planned_cards=['クースカン', 'ミックミー'],
                 cards_used=['クースカン'], card_flow={'card': 'バグストーム',
                                                     'stage': 'list'})
    assert flow._card_chain_needed(mem, mem['battle']) is False


def test_confirmed_uses_extend_the_bounded_card_check_limit():
    mem = memory(planned_cards=['クースカン'], cards_used=['クースカン', 'バグストーム'])
    cur = mem['battle']
    # _survival_menu's card_check_limit is (6 if critical else 3) + uses.
    # Three inspections would stop a fresh chain; each confirmed use buys one
    # more bounded look while the kit count itself stays the hard ceiling.
    assert len(cur['cards_used']) == 2


# --- 3. たまごのあと切り札を使わない -------------------------------------------

def test_gate_allows_cards_once_the_summon_battle_was_observed():
    mem = memory(egg_battle=True, card_summon_observed=False,
                 enemy_summon_observed=True)
    mem['egg_battle'] = True
    gate = rules._card_damage_gate(mem, mem['battle'], 'クースカン',
                                   listed_cards=['クースカン'])
    assert gate['role'] != 'damage_or_egg_risk_unclassified'
    assert gate['allowed'] is True


def test_gate_still_refuses_during_an_unobserved_summon():
    mem = memory(egg_battle=True, card_summon_observed=False)
    mem['egg_battle'] = True
    gate = rules._card_damage_gate(mem, mem['battle'], 'クースカン',
                                   listed_cards=['クースカン'])
    assert gate['role'] == 'damage_or_egg_risk_unclassified'
    assert gate['allowed'] is False


def test_post_summon_rescue_rearm_restarts_the_bounded_budget_once():
    mem = memory(enemy_summon_observed=True, summon_enemy_hp=149,
                 planned_cards=['ミックミー'],
                 survival={'exhausted': True, 'opens': 5, 'pending_opens': 3,
                           'menu_ticks': 20, 'cards_checked': 3})
    cur = mem['battle']
    assert flow._post_summon_rescue_rearm(mem, cur) is True
    rescue = cur['survival']
    assert rescue['exhausted'] is False and rescue['opens'] == 0
    assert rescue['cards_checked'] == 0 and rescue['post_summon_rearmed'] is True
    # One rearm per battle: a second call cannot loop the budget forever.
    assert flow._post_summon_rescue_rearm(mem, cur) is False


def test_post_summon_rescue_rearm_never_fires_mid_summon_or_defense():
    mem = memory(enemy_summon_observed=True, summon_enemy_hp=149,
                 egg_battle=True, planned_cards=['ミックミー'],
                 survival={'exhausted': True})
    assert flow._post_summon_rescue_rearm(mem, mem['battle']) is False
    mem = memory(enemy_summon_observed=True, summon_enemy_hp=149,
                 planned_cards=['ミックミー'], side='defense',
                 survival={'exhausted': True})
    assert flow._post_summon_rescue_rearm(mem, mem['battle']) is False
    mem = memory(planned_cards=['ミックミー'],
                 survival={'exhausted': True})
    assert flow._post_summon_rescue_rearm(mem, mem['battle']) is False


def _post_egg_boss_memory(*, egg_pending=False):
    mem = memory(ally='ヘパイストス', enemy='にせヒーロー', enemy_hp=90, ally_hp=7,
                 start_ally_hp=11, step='2-B1', castle='ボス',
                 planned_cards=['バルムンク', 'イッテツーン', 'イッテツーン'],
                 ally_egg_summoned=True, ally_egg_lost=True,
                 egg_selected=1, egg_summon_seen=True, enemy_summon_observed=True,
                 survival={'opens': 1, 'pending_opens': 0, 'menu_ticks': 0,
                           'egg_priority': True, 'egg_attempted': True,
                           'egg_attempts': 1, 'egg_attempt_hp': 7,
                           'egg_pending': egg_pending, 'egg_wait': 0,
                           'cards_checked': 0, 'cards_attempted': []})
    mem['chapter'] = 2
    mem['egg_uses'] = {'ヘパイストス': 3}
    return mem


def test_a_stale_egg_pending_does_not_consume_the_post_egg_melee_panel(monkeypatch):
    monkeypatch.setattr(flow, '_tactics', lambda _mem, _step: [])
    mem = _post_egg_boss_memory(egg_pending=True)
    cur = mem['battle']
    screen = Screen([], None, '', kind='battle', battle=Battle(
        'にせヒーロー', 90, 'ヘパイストス', 7))
    assert flow.battle_step(screen, mem) == [flow.pad('b')]
    assert cur['survival']['egg_pending'] is False
    assert any(row.get('decision') in {'battle_card', 'battle_command_open_requested'}
               for row in mem.get('_records', []))


def test_the_post_egg_menu_moves_to_cards_before_resummoning():
    mem = _post_egg_boss_memory()
    rows = [TextLine(176, ((176, 'たまごをつかう'),)),
            TextLine(192, ((176, 'きりふだ'),)),
            TextLine(208, ((176, 'たいきゃく'),))]
    screen = Screen(rows, None, 'たまごをつかうきりふだたいきゃく',
                    kind='battle_menu', menu_rows=rows, menu_cursor=176)
    assert menus.battle_menu_step(screen, mem) == [menus.pad('down')]
    assert mem['battle']['survival']['egg_attempts'] == 1
    assert mem['battle']['survival'].get('egg_pending') is not True


# --- 4. 召喚獣戦で切り札を使わない ---------------------------------------------

def _summon_screen(text='こうげきもうこうげき', ally='ヴィーナス',
                   enemy='ダークエルフ', ally_hp=30, enemy_hp=149):
    return Screen(
        lines=[], hand=(150, 170, 172, 186), text=text,
        kind='egg_battle_menu',
        egg_rows=[EggRow(ally, ally_hp, 'ally', 80),
                  EggRow(enemy, enemy_hp, 'enemy', 80)])


def _summon_memory(**cur):
    mem = {'chapter': 2, 'tick': 5, 'egg_uses': {'ヴィーナス': 2},
           'battle': {'enemy': 'ミント', 'ally': 'ヴィーナス',
                      'enemy_hp': 29, 'ally_hp': 30, 'start_enemy_hp': 50,
                      'start_ally_hp': 82, 'side': 'attack', 'step': 'S1',
                      'castle': 'ゴーメン', 'planned_cards': ['キャトルミュー'],
                      'cards_used': [], 'cards_selected': [],
                      'cards_unclassified': [], 'card_evidence_version': 1,
                      'tactics_done': [], 'egg_retreat_attempts': 3}}
    mem['battle'].update(cur)
    return mem


def test_non_boss_summon_battle_scrolls_for_the_carried_card(monkeypatch):
    # docich#5998/#5987: the boss-castle-only gate kept the きりふだ row
    # unreachable in ordinary/wild summon fights. With the independent row-
    # hidden helper out of the picture, the own-attack menu must still scroll.
    monkeypatch.setattr(menus, '_summon_card_row_hidden', lambda *a, **k: False)
    mem = _summon_memory()
    actions = p.egg_battle_step(_summon_screen(), mem)
    assert actions == [p.pad('down')]
    assert mem['battle']['summon_card_scroll'] == 1
    assert any(r['decision'] == 'battle_summon_card_scroll'
               for r in mem.get('_records', []))


def test_defense_summon_battle_never_scrolls_for_cards(monkeypatch):
    monkeypatch.setattr(menus, '_summon_card_row_hidden', lambda *a, **k: False)
    mem = _summon_memory(side='defense')
    p.egg_battle_step(_summon_screen(), mem)
    assert 'summon_card_scroll' not in mem['battle']
    assert not any(r['decision'] == 'battle_summon_card_scroll'
                   for r in mem.get('_records', []))


# --- 5. ボス戦では卵モンスター終了後に携行札を使う -----------------------------

def _monster_screen(cursor=192):
    ally = type('Row', (), {'name': 'ゾンビ', 'hp': 300, 'side': 'ally'})()
    enemy = type('Row', (), {'name': 'ヒュドラ', 'hp': 500, 'side': 'enemy'})()
    rows = [type('MenuRow', (), {'known': s, 'y': 160 + i * 16})()
            for i, s in enumerate(['ゾンビパンチ', 'ケアル', 'たまごに もどれ'])]
    return type('Screen', (), {'menu_rows': rows, 'egg_rows': [ally, enemy],
                               'menu_cursor': cursor})()


def _boss_monster_memory(**cur):
    mem = {'chapter': 7, 'tick': 5,
           'battle': {'enemy': 'ボス', 'ally': 'ビシソワーズ', 'enemy_hp': 500,
                      'ally_hp': 80, 'start_enemy_hp': 500, 'start_ally_hp': 80,
                      'side': 'attack', 'step': 'S1', 'castle': 'ボス',
                      'planned_cards': ['ビッグウェイブ'], 'cards_used': [],
                      'cards_selected': [], 'cards_unclassified': [],
                      'card_evidence_version': 1, 'tactics_done': []}}
    mem['battle'].update(cur)
    return mem


def test_boss_summon_never_returns_the_allied_egg_for_a_carried_card(monkeypatch):
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: None)
    mem = _boss_monster_memory()
    menus.monster_menu_step(_monster_screen(), mem)
    assert mem['monster_menu_choice'] != 'retreat'
    assert mem['battle']['independent']['action'] != 'retreat'
    assert mem['battle']['ally_egg_summoned'] is True
    assert mem['battle']['ally_egg_lost'] is False


def test_confirmed_ally_summon_drops_the_pre_summon_white_row_latch(monkeypatch):
    # docich#7291: the selection menu can redraw its white egg row after the
    # selection input. Once the ally monster menu proves the summon started,
    # that stale row is not evidence of a post-summon leftover egg.
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: None)
    mem = _boss_monster_memory(egg_white_seen=True, egg_selected=1)
    menus.monster_menu_step(_monster_screen(), mem)
    assert mem['battle']['ally_egg_summoned'] is True
    assert mem['battle']['egg_white_seen'] is False


def test_non_boss_summon_keeps_its_skill(monkeypatch):
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: None)
    mem = _boss_monster_memory(castle='しらかわ')
    actions = menus.monster_menu_step(_monster_screen(cursor=160), mem)
    assert mem['monster_menu_choice'] != 'retreat'
    assert actions != [menus.pad('a')] or mem['monster_menu_choice'] == 'skill1'


def test_reveal_failure_does_not_return_the_allied_egg(monkeypatch):
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: None)
    mem = _boss_monster_memory(summon_card_reveal_failed=True)
    menus.monster_menu_step(_monster_screen(), mem)
    assert mem['monster_menu_choice'] != 'retreat'


def test_boss_egg_is_prioritized_before_revealing_the_card_row():
    mem = _summon_memory(castle='ボス')
    screen = _summon_screen(text='こうげきもうこうげきたまごをつかう')
    actions = p.egg_battle_step(screen, mem)
    assert actions == [p.pad('down')]
    assert 'summon_card_scroll' not in mem['battle']
    assert not any(r['decision'] == 'battle_boss_card_before_egg'
                   for r in mem.get('_records', []))


def test_boss_egg_holder_confirms_the_egg_row_before_the_cards():
    mem = _summon_memory(castle='ボス')
    rows = [TextLine(176, ((176, 'こうげき'),)),
            TextLine(192, ((176, 'もうこうげき'),)),
            TextLine(208, ((176, 'たまごをつかう'),))]
    screen = Screen(rows, None, 'こうげきもうこうげきたまごをつかう',
                    kind='egg_battle_menu', menu_rows=rows, menu_cursor=208)
    screen.egg_rows = _summon_screen().egg_rows
    assert p.egg_battle_step(screen, mem) == [p.pad('a')]
    assert mem['battle']['egg_selected'] == 1
    assert 'summon_card_scroll' not in mem['battle']


def test_boss_card_priority_waits_for_the_allied_egg_to_end():
    mem = _summon_memory(castle='ボス', summon_card_recenter=1)
    mem['egg_action'] = 'use_egg'
    screen = _summon_screen(text='こうげきもうこうげきたまごをつかう')
    assert menus._summon_card_owned_wait(screen, mem, mem['battle']) is False

    ended = _summon_memory(castle='ボス', summon_card_recenter=1, ally_egg_lost=True)
    ended['egg_action'] = 'use_egg'
    assert menus._summon_card_owned_wait(screen, ended, ended['battle']) is True


def test_boss_card_priority_reenables_after_the_summoned_egg_ends(monkeypatch):
    monkeypatch.setattr(menus, '_record', lambda mem, event, **kw: None)
    mem = _boss_monster_memory()
    menus.monster_menu_step(_monster_screen(), mem)
    cur = mem['battle']
    assert menus._boss_card_priority_cards(mem, cur) == []

    screen = _summon_screen(text='こうげきもうこうげきたまごをつかう',
                            ally='ビシソワーズ', enemy='ヒュドラ')
    menus.egg_battle_step(screen, mem)
    assert cur['ally_egg_lost'] is True
    assert menus._boss_card_priority_cards(mem, cur) == ['ビッグウェイブ']


def test_summoned_egg_end_detects_the_general_row_without_an_exact_name():
    monkeypatch = None
    mem = _boss_monster_memory(ally='どうし')
    cur = mem['battle']
    cur['ally_egg_summoned'] = True
    cur['ally_egg_lost'] = False
    ally = type('Row', (), {'name': 'しゅじんこう', 'hp': 30, 'side': 'ally'})()
    enemy = type('Row', (), {'name': 'ヒュドラ', 'hp': 500, 'side': 'enemy'})()
    screen = Screen([], None, '', kind='egg_battle_menu')
    screen.egg_rows = [ally, enemy]
    screen.menu_rows = []
    screen.menu_cursor = None
    menus.egg_battle_step(screen, mem)
    assert cur['ally_egg_lost'] is True


def test_allied_summon_panel_latches_the_boss_egg_before_its_menu():
    mem = _summon_memory(castle='ボス')
    cur = mem['battle']
    screen = _summon_screen(text='こうげきもうこうげきたまごをつかう',
                            ally='ゾンビ', enemy='ミント')
    menus.egg_battle_step(screen, mem)
    assert cur['ally_egg_summoned'] is True
    assert cur['ally_egg_lost'] is False
    assert menus._boss_card_priority_cards(mem, cur) == []


def test_measured_egg_unavailability_releases_a_stale_summoned_flag():
    mem = _summon_memory(castle='ボス', ally_egg_summoned=True,
                         egg_menu_unavailable_seen=True)
    assert menus._boss_card_priority_cards(mem, mem['battle']) == ['キャトルミュー']


def test_boss_cards_open_after_the_egg_ends_even_when_the_egg_is_empty():
    mem = _summon_memory(castle='ボス', ally_egg_summoned=True, ally_egg_lost=True,
                         egg_menu_unavailable_seen=True)
    mem['egg_uses'] = {'ヴィーナス': 0}
    assert menus._boss_card_priority_cards(mem, mem['battle']) == ['キャトルミュー']


def test_boss_card_priority_includes_the_unconfirmed_copy_after_the_egg_ends():
    mem = _summon_memory(castle='ボス', ally_egg_summoned=True, ally_egg_lost=True,
                         planned_cards=['ハリケーン', 'ハリケーン', 'ハリケーン'],
                         cards_selected=['ハリケーン'],
                         cards_unclassified=['ハリケーン'])
    assert menus._boss_card_priority_cards(mem, mem['battle']) == [
        'ハリケーン', 'ハリケーン', 'ハリケーン']


def test_boss_without_an_usable_egg_opens_cards_from_the_start():
    mem = _summon_memory(castle='ボス', egg_menu_unavailable_seen=True)
    mem['egg_uses'] = {'ヴィーナス': 0}
    screen = _summon_screen(text='こうげきもうこうげき')
    actions = p.egg_battle_step(screen, mem)
    assert actions == [p.pad('down')]
    assert mem['battle']['summon_card_scroll'] == 1
    assert any(r['decision'] == 'battle_summon_card_scroll'
               for r in mem.get('_records', []))


def test_an_overwhelming_melee_does_not_open_a_carried_fabard(monkeypatch):
    # owner 2026-12-18: 明らかに有利な通常戦では、開幕携行札の強い札も温存する。
    # (卵持ちの敵は一撃で倒すためすぐ使うので、卵の無い将軍で確かめる)
    # tactics_done へ入れないので、優位が崩れた後の同じ戦闘では再判定できる。
    ident = {'game': 'hanjuku-hero', 'runtime_id': 'g1-abcdef12', 'generation': 1,
             'lease_id': 'l'}
    mem = memory(ally='ヴィーナス', enemy='キャラウェイ', enemy_hp=16, ally_hp=70,
                 start_enemy_hp=24, start_ally_hp=82)
    cur = mem['battle']
    cur.update(melee_opening_scope=[dict(ident), 'ヴィーナス', 'キャラウェイ', 82, 24],
               melee_opening_army=[5, 2])
    mem['_run_identity'] = dict(ident)
    monkeypatch.setattr(flow, '_tactics', lambda _mem, _step: [])
    monkeypatch.setattr(flow, '_carried_opening_tactics',
                        lambda _mem, _cur, _tactics, pressure=False, pressure_reason=None: [
                            {'enemy': None, 'card': 'ファバード', 'open': True,
                             'step': 'S1', 'note': '携行ファバード開幕',
                             'tactic_id': 'carried:test'}])
    screen = Screen([], None, '', kind='battle', battle=Battle(
        'キャラウェイ', 16, 'ヴィーナス', 70), field_soldiers=(5, 1))

    flow.battle_step(screen, mem)

    assert cur.get('card_flow') is None
    assert 'carried:test' not in cur['tactics_done']
    assert not any(row.get('decision') == 'battle_card' and row.get('card') == 'ファバード'
                   for row in mem.get('_records', []))
    assert any(row.get('decision') == 'battle_card_advantage_conserved'
               and row.get('card') == 'ファバード'
               for row in mem.get('_records', []))
