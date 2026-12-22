"""卵なしの将軍が卵持ちの敵をファバードで一撃で倒し、卵を拾う (v1942).

卵を落とさせると拾えないので、成立中は卵落札より先にファバードを開く。
合成パネルと合成携行のみで、実使用・撃破・卵の獲得はここでは主張しない。
"""
import pytest

from docich import hanjuku_policy as p
from docich.hanjuku.flows import battle as flow, battle_menus
from docich.hanjuku.judgment import battle as rules
from docich.hanjuku_screen import Battle, Screen
from docich.hanjuku.state.regions import plan as _plan_region
from test_hanjuku_survival import menu


CARD = 'ファバード'


def memory(*, ally='ココット', enemy='キッシュ', enemy_hp=26, ally_hp=24, egg=0, **cur):
    mem = {'chapter': 1, 'tick': 5, 'battle': {
        'enemy': enemy, 'ally': ally, 'enemy_hp': enemy_hp, 'ally_hp': ally_hp,
        'start_enemy_hp': enemy_hp, 'start_ally_hp': ally_hp,
        'side': 'attack', 'step': None, 'castle': None,
        'cards_used': [], 'cards_selected': [], 'cards_unclassified': [],
        'card_evidence_version': 1, 'planned_cards': [], 'tactics_done': [],
        'strategy_expected': None, 'context': 'message'}, '_records': []}
    if egg is not None:
        mem['egg_uses'] = {ally: egg}
    mem['battle'].update(cur)
    return mem


def conditions(mem):
    return rules._egg_capture_conditions(mem, mem['battle'])


def records(mem, decision):
    return [r for r in mem.get('_records', []) if r['decision'] == decision]


def kit(monkeypatch, *cards):
    monkeypatch.setattr(rules, '_carried_kit', lambda _mem, _cur: list(cards))


# ---- 判定 ---------------------------------------------------------------

def test_an_eggless_side_against_an_egg_holder_can_capture():
    found = conditions(memory(ally_hp=30))
    assert found['has_egg'] is True and found['own_egg'] == 'observed_zero'
    assert found['lethal'] is True and found['enemy_max_hp'] >= 26


def test_an_egg_holder_that_never_uses_its_egg_is_still_a_capture_target():
    mem = memory(enemy='ミモザ')
    assert rules._egg_race_pressure(mem, mem['battle']) is False
    assert conditions(mem) is not None


def test_an_unread_own_egg_count_never_captures():
    assert conditions(memory(egg=None)) is None


def test_a_general_without_an_initial_egg_needs_no_observed_zero():
    assert conditions(memory(ally='トレビス', egg=None))['own_egg'] == 'eggless_general'


@pytest.mark.parametrize('extra', [
    {'egg': 2}, {'own_egg_positive_observed': True}, {'egg_white_seen': True},
    {'egg_available_unused': True}, {'ally_panel_egg_seen': True},
])
def test_any_evidence_of_a_usable_own_egg_blocks_the_capture(extra):
    assert conditions(memory(**extra)) is None


def test_a_pending_egg_recheck_blocks_the_capture():
    mem = memory()
    mem['egg_recheck'] = ['ココット']
    assert conditions(mem) is None


def test_the_enemy_needs_an_egg_and_an_unread_panel_icon_does_not_exclude():
    assert conditions(memory(enemy='キャラウェイ')) is None
    assert conditions(memory(enemy_panel_egg_seen=False)) is not None


@pytest.mark.parametrize('extra', [
    {'enemy': 'クイーン'}, {'entry_evidence': 'measured_boss_entry'},
    {'side': 'defense'}, {'event_duel': True}, {'cards_empty_observed': True},
    {'card_context_unclassified': True}, {'card_combatants_changed': True},
    {'enemy_hp': 0}, {'card_summon_observed': True}, {'enemy_summon_observed': True},
    {'enemy_transform_observed': True}, {'enemy_egg_drop_expected': True},
    {'egg_battle': True}, {'enemy': 'みしらぬしょうぐん'},
])
def test_boss_defense_summon_and_unknown_fights_are_left_alone(extra):
    assert conditions(memory(**extra)) is None


@pytest.mark.parametrize('ally_hp', [1, 2, None])
def test_favard_is_allowed_at_hp1_and_unread(ally_hp):
    assert conditions(memory(ally_hp=ally_hp)) is not None


def test_unread_current_hp_still_captures_from_the_maximum_hp():
    assert conditions(memory(enemy_hp=None, card_hp_unread=True)) is not None


def test_the_boss_road_still_allows_egg_capture(monkeypatch):
    monkeypatch.setattr(rules, '_is_boss_order', lambda order, mem: True)
    assert conditions(memory()) is not None


# ---- _egg_plan -----------------------------------------------------------

def test_the_plan_prefers_the_capture_over_an_egg_drop_and_records_it_once(monkeypatch):
    kit(monkeypatch, 'ブラッキー', CARD)
    mem = memory()
    plan = rules._egg_plan(mem, mem['battle'])
    rules._egg_plan(mem, mem['battle'])
    assert plan['capture'] == CARD and plan['verdict'] == 'capturable'
    assert plan['dropper'] is None and plan['droppers'] == ['ブラッキー']
    traces = records(mem, 'battle_egg_drop_trace')
    assert [(t['stage'], t['card']) for t in traces] == [('preempted_by_capture', 'ブラッキー')]


@pytest.mark.parametrize('extra', [{'cards_selected': [CARD]}, {'cards_missing': [CARD]}])
def test_the_egg_drop_returns_once_the_capture_card_is_gone(monkeypatch, extra):
    kit(monkeypatch, 'ブラッキー', CARD)
    mem = memory(**extra)
    plan = rules._egg_plan(mem, mem['battle'])
    assert plan['capture'] is None and plan['dropper'] == 'ブラッキー'


# ---- 開幕フロー (本番経路) ----------------------------------------------

def state(*, egg=0, override=()):
    step = '1-C2'
    mem = {'chapter': 1, 'month': '1-10', 'active': step, 'variant': 'chart',
           'orders': {step: 'pending'}, 'picked': [], '_records': [],
           'egg_uses': {'ココット': egg},
           'attack': {'general': 'ココット', 'castle': 'キカンドン', 'side': 'attack', 'step': step}}
    if override:
        mem['card_override'] = {step: list(override)}
    return mem


def view(enemy_hp=26, ally_hp=24, soldiers=None):
    extra = {} if soldiers is None else {'field_soldiers': soldiers}
    return Screen(lines=[], hand=None, text='', kind='battle',
                  battle=Battle('キッシュ', enemy_hp, 'ココット', ally_hp), **extra)


def opening(mem, screen):
    assert p.battle_step(screen, mem) == []             # 1回目の読みは安定待ち
    actions = p.battle_step(screen, mem)
    assert mem['battle']['step'] == _plan_region(mem).get('active')
    return actions


def assert_capture_opened(mem, actions):
    assert actions == [p.pad('b')]
    flow_state = mem['battle']['card_flow']
    assert flow_state['card'] == CARD and flow_state['egg_capture'] is True
    assert flow_state['tactic_id'].startswith('eggcapture:')


def test_the_opening_uses_the_capture_card(monkeypatch):
    kit(monkeypatch, 'ブラッキー', CARD)
    mem = state()
    assert_capture_opened(mem, opening(mem, view()))
    record = records(mem, 'battle_card')[-1]
    assert record['egg_capture']['has_egg'] is True


@pytest.mark.parametrize('cards,egg', [(('ブラッキー',), 0), (('ブラッキー',), 2)])
def test_without_a_killing_card_the_egg_drop_still_opens(monkeypatch, cards, egg):
    kit(monkeypatch, *cards)
    mem = state(egg=egg)
    opening(mem, view())
    assert mem['battle']['card_flow']['tactic_id'].startswith('eggdrop:')


def test_the_capture_opens_before_a_charted_later_copy(monkeypatch):
    kit(monkeypatch, 'クースカン', CARD)
    monkeypatch.setattr(flow, '_tactics', lambda _mem, _step: (
        {'enemy': 'キッシュ', 'card': 'クースカン', 'open': True, 'step': '1-C2',
         'tactic_id': 'test:first', 'note': 'テスト札'},
        {'enemy': 'キッシュ', 'card': CARD, 'after_card': 'クースカン', 'step': '1-C2',
         'tactic_id': 'test:later', 'note': 'テスト札'}))
    mem = state()
    assert_capture_opened(mem, opening(mem, view()))


def test_the_capture_opens_before_a_retry_override(monkeypatch):
    kit(monkeypatch, 'クースカン', CARD)
    mem = state(override=['クースカン'])
    assert_capture_opened(mem, opening(mem, view()))


def test_the_capture_opens_instead_of_a_rescue_menu(monkeypatch):
    kit(monkeypatch, CARD)
    for name in ('_general_egg_rescue_recheck', '_egg_before_retreat',
                 '_early_resource_rescue_needed'):
        monkeypatch.setattr(flow, name, lambda *a: True)
    mem = state()
    assert_capture_opened(mem, opening(mem, view()))


def test_a_pending_melee_followup_does_not_close_the_capture_flow(monkeypatch):
    kit(monkeypatch, CARD)
    def pending_followup(_mem, cur):
        if not cur.get('test_followup_seeded'):             # 先に使ったクースカンの監視
            cur['test_followup_seeded'] = True
            cur['card_melee_followup'] = {'bursts': 0}
        return bool(cur.get('card_melee_followup'))

    monkeypatch.setattr(flow, '_card_melee_ready', pending_followup)
    mem = state()
    screen = view()
    assert_capture_opened(mem, opening(mem, screen))
    p.battle_step(screen, mem)                               # メニュー描画待ち
    assert mem['battle']['card_flow']['card'] == CARD
    assert CARD not in mem['battle'].get('cards_unclassified', [])


@pytest.mark.parametrize('enemy_hp', [1, rules.EGG_WALL_DAMAGE])
def test_a_finishing_melee_keeps_the_card(monkeypatch, enemy_hp):
    kit(monkeypatch, CARD)
    mem = state()
    opening(mem, view(enemy_hp=enemy_hp, soldiers=(0, 0)))
    assert mem['battle'].get('card_flow') is None
    assert not records(mem, 'battle_card')


@pytest.mark.parametrize('planned,count', [([CARD], 1), ([], 0)])
def test_an_unknown_kit_uses_only_confirmed_remaining_cards(planned, count):
    mem = memory(planned_cards=planned)
    found = flow._opening_capture_tactics(mem, mem['battle'], 'キッシュ', {'kit_known': False})
    assert len(found) == count
    assert all(t['card'] == CARD and t['egg_capture'] for t in found)


# ---- 実一覧と救済 ------------------------------------------------------

def listing(card, **extra):
    mem = memory(**extra)
    mem['battle'].update(tactics_done=['test-card'], planned_cards=[card],
                         card_flow={'card': card, 'stage': 'list', 'tactic_id': 'test-card'})
    return mem


def cards(names, selected=0):
    return menu(tuple(names), selected=selected, kind='text')


def test_an_unread_hp_list_keeps_the_capture_card():
    mem = listing(CARD, enemy_hp=None, ally_hp=None, card_hp_unread=True)
    names = ['マグネガキン', CARD]
    assert p.card_list_step(cards(names), mem) == [p.pad('down')]
    assert p.card_list_step(cards(names, 1), mem) == [p.pad('a')]
    assert mem['battle']['cards_selected'] == [CARD]
    assert mem['battle']['card_assessment']['reason'] == 'egg_capture_lethal'
    assert not records(mem, 'battle_card_damage_replan')


def test_an_open_egg_drop_flow_is_redirected_before_selection():
    mem = listing('マグネガキン')
    assert p.card_list_step(cards(['マグネガキン', CARD]), mem) == [p.pad('down')]
    assert mem['battle']['card_flow']['card'] == CARD
    assert records(mem, 'battle_card_damage_replan')[0]['card'] == CARD


@pytest.mark.parametrize('battle,flow_extra', [
    ({'cards_selected': ['マグネガキン']}, {}),
    ({}, {'announce_retried': True}),
])
def test_an_already_selected_card_is_not_redirected(battle, flow_extra):
    mem = listing('マグネガキン', **battle)
    mem['battle']['card_flow'].update(flow_extra)
    p.card_list_step(cards(['マグネガキン', CARD]), mem)
    assert (mem['battle'].get('card_flow') or {}).get('card') != CARD
    assert not records(mem, 'battle_card_damage_replan')


@pytest.mark.parametrize('egg,expected', [(0, CARD), (2, 'エンジェリン')])
def test_the_capture_comes_before_healing_in_the_gate_choice(egg, expected):
    mem = memory(egg=egg, ally_hp=5, start_ally_hp=40)
    names = ['エンジェリン', 'マグネガキン', CARD]
    assert rules._card_gate_choice(mem, mem['battle'], names, names) == expected


@pytest.mark.parametrize('egg,expected', [(0, CARD), (2, 'ブラッキー')])
def test_the_rescue_card_prefers_the_capture_over_an_egg_drop(egg, expected):
    mem = memory(egg=egg)
    assert rules._rescue_card(mem, ['ブラッキー', CARD], mem['battle']) == expected


def test_critical_safe_card_defers_retreat_for_egg_capture_lethal():
    mem = memory(egg=0, ally_hp=3, start_ally_hp=40)
    assert rules._critical_safe_card(
        mem, mem['battle'], {'listed_cards': [CARD]}, for_retreat=True) is True


def test_hp_unread_unclassified_keeps_egg_capture_over_egg_drop():
    mem = listing(CARD, card_hp_unread=True, card_context_unclassified=True,
                  card_combatants_changed=False)
    assert p.card_list_step(cards(['ブラッキー', CARD]), mem) == [p.pad('down')]
    assert mem['battle']['card_flow']['card'] == CARD
    assert not records(mem, 'battle_card_damage_replan')


def test_missing_planned_card_redirects_to_visible_favard_before_closing():
    mem = listing('イッテツーン')
    assert p.card_list_step(cards([CARD]), mem) == [p.pad('a')]
    assert mem['battle']['card_flow']['card'] == CARD
    assert records(mem, 'battle_card_damage_replan')[0]['card'] == CARD
    assert not records(mem, 'battle_card_missing')


def test_cattlemu_captures_even_at_hp1_and_beats_favard(monkeypatch):
    mem = memory(ally_hp=1)
    assert rules._egg_capture_conditions(mem, mem['battle'], card='キャトルミュー') is not None
    assert rules._egg_capture_conditions(mem, mem['battle'], card=CARD) is not None
    assert rules._egg_capture_card(mem, mem['battle'], carried=[CARD, 'キャトルミュー']) == 'キャトルミュー'

    mem2 = memory(ally_hp=24)
    kit(monkeypatch, 'ブラッキー', CARD, 'キャトルミュー')
    plan = rules._egg_plan(mem2, mem2['battle'])
    assert plan['capture'] == 'キャトルミュー' and plan['dropper'] is None
    assert plan['verdict'] == 'capturable'


def test_cattlemu_redirects_in_card_list():
    mem = listing('イッテツーン')
    assert p.card_list_step(cards(['キャトルミュー']), mem) == [p.pad('a')]
    assert mem['battle']['card_flow']['card'] == 'キャトルミュー'
    assert records(mem, 'battle_card_damage_replan')[0]['card'] == 'キャトルミュー'


def test_missing_cattlemu_redirects_to_visible_favard_in_card_list():
    mem = listing('キャトルミュー')
    assert p.card_list_step(cards([CARD]), mem) == [p.pad('a')]
    assert mem['battle']['card_flow']['card'] == CARD
    assert records(mem, 'battle_card_damage_replan')[0]['card'] == CARD
    assert not records(mem, 'battle_card_missing')


# ---- 自軍卵あり時の開幕一撃封じ (卵落とし札なし) ------------------------------

def denial(mem, card=CARD):
    return rules._egg_denial_lethal_conditions(mem, mem['battle'], card=card)


def test_denial_lethal_allows_positive_own_egg_and_initial_eggless_override():
    found = denial(memory(egg=2))
    assert found['has_egg'] is True and found['own_egg'] == 'observed_positive'
    assert found['mode'] == 'opening_lethal' and found['lethal'] is True
    # 卵なしの奪取としては成立しない (拾えないため別経路のまま)
    assert conditions(memory(egg=2)) is None
    # 初期データで卵なしの将軍も、正数観測があれば卵ありとして成立する
    assert denial(memory(ally='トレビス', egg=1)) is not None


@pytest.mark.parametrize('extra', [
    {'own_egg_positive_observed': True}, {'egg_white_seen': True},
    {'egg_available_unused': True}, {'ally_panel_egg_seen': True},
])
def test_denial_lethal_allows_live_egg_flags_with_unread_count(extra):
    assert denial(memory(egg=None, **extra)) is not None


def test_denial_lethal_does_not_need_a_reading_of_our_own_egg():
    # owner 2026-12-22: 一撃で倒せるなら、自軍の卵の残数が未読でも使う
    assert denial(memory(egg=None))['own_egg'] == 'unread'
    mem = memory(egg=2)
    mem['egg_recheck'] = ['ココット']
    assert denial(mem)['own_egg'] == 'unread'
    assert denial(memory(egg=0)) is None                       # 卵なし (奪取側)


def test_present_and_absent_egg_are_exclusive_for_initially_eggless_general():
    # 初期卵なし将軍でも白行が見えたら「卵なし」にはならない (両立させない)
    mem = memory(ally='トレビス', egg=None, egg_white_seen=True)
    assert rules._own_egg_present(mem, mem['battle']) is True
    assert rules._own_egg_absent_for_race(mem, mem['battle']) is False
    assert rules._egg_race_pressure(mem, mem['battle']) is False
    assert denial(mem) is not None
    assert conditions(mem) is None


@pytest.mark.parametrize('extra', [
    {'enemy': 'キャラウェイ'}, {'enemy': 'クイーン'}, {'side': 'defense'},
    {'event_duel': True}, {'enemy_summon_observed': True}, {'egg_battle': True},
])
def test_denial_lethal_excludes_eggless_enemy_boss_defense_and_summoned(extra):
    assert denial(memory(egg=2, **extra)) is None


def test_denial_card_is_allowed_at_an_unread_hp_gate():
    mem = memory(egg=2, enemy_hp=None, ally_hp=None, card_hp_unread=True)
    gate = rules._card_damage_gate(mem, mem['battle'], CARD)
    assert gate['allowed'] is True and gate['role'] == 'single_card_lethal'
    assert gate['egg_denial_lethal']['own_egg'] == 'observed_positive'
    assert denial(mem) is not None


def test_denial_card_is_refused_at_a_non_hp_unclassified_gate():
    # HP由来でない文脈未分類では開幕封じで迂回しない
    mem = memory(egg=2, card_context_unclassified=True)
    gate = rules._card_damage_gate(mem, mem['battle'], CARD)
    assert gate['allowed'] is False
    assert gate['role'] == 'damage_or_egg_risk_unclassified'


# ---- _egg_plan (卵落とし札との排他) ------------------------------------------

def test_plan_sets_opening_lethal_with_own_egg_when_no_dropper_carried(monkeypatch):
    kit(monkeypatch, 'クースカン', CARD)
    mem = memory(egg=2)
    plan = rules._egg_plan(mem, mem['battle'])
    assert plan['opening_lethal'] == CARD and plan['capture'] is None
    assert plan['dropper'] is None and plan['verdict'] != 'capturable'
    assert plan['opening_lethal_evidence']['own_egg'] == 'observed_positive'


def test_plan_prefers_the_killing_card_over_a_dropper(monkeypatch):
    kit(monkeypatch, 'ブラッキー', CARD)
    mem = memory(egg=2)
    plan = rules._egg_plan(mem, mem['battle'])
    assert plan['opening_lethal'] == CARD and plan['dropper'] is None
    assert plan['capture'] is None
    assert not records(mem, 'battle_egg_drop_trace')


def test_plan_does_not_double_fire_opening_lethal_after_dropper_attempted(monkeypatch):
    kit(monkeypatch, 'ブラッキー', CARD)
    for extra in ({'cards_selected': ['ブラッキー']}, {'cards_used': ['ブラッキー']},
                  {'egg_drop_watch': {'card': 'ブラッキー'}}):
        mem = memory(egg=2, **extra)
        assert rules._egg_plan(mem, mem['battle'])['opening_lethal'] is None


def test_plan_attempted_dropper_blocks_opening_lethal_even_when_not_in_kit(monkeypatch):
    # 携行から卵落とし札が抜けた後 (kit_spent等) や不一致でmissingになっても、
    # 今戦で試行した卵落とし札を「無かったこと」にして重ね撃ちしない。
    kit(monkeypatch, CARD)
    for extra in ({'cards_selected': ['ブラッキー']}, {'cards_used': ['ブラッキー']},
                  {'cards_unclassified': ['ブラッキー']}):
        mem = memory(egg=2, **extra)
        assert rules._egg_plan(mem, mem['battle'])['opening_lethal'] is None
    kit(monkeypatch, 'ブラッキー', CARD)
    mem = memory(egg=2, cards_missing=['ブラッキー'], cards_selected=['ブラッキー'])
    assert rules._egg_plan(mem, mem['battle'])['opening_lethal'] is None


def test_plan_opening_lethal_fires_when_carried_dropper_does_not_drop_here(monkeypatch):
    # 卵落とし得る札でも余り条件で落ちない相手には「卵落とし札なし」として扱う
    kit(monkeypatch, 'ダイチスイム', CARD)   # 卵落1 <= 余り2 (24+26=50)
    mem = memory(egg=2)
    plan = rules._egg_plan(mem, mem['battle'])
    assert plan['droppers'] == [] and plan['dropper'] is None
    assert plan['opening_lethal'] == CARD


def test_plan_falls_back_to_opening_lethal_when_dropper_missing(monkeypatch):
    kit(monkeypatch, 'ブラッキー', CARD)
    mem = memory(egg=2, cards_missing=['ブラッキー'])
    plan = rules._egg_plan(mem, mem['battle'])
    assert plan['opening_lethal'] == CARD and plan['capture'] is None
    assert plan['dropper'] is None


def test_plan_opening_lethal_fails_closed_without_a_known_kit(monkeypatch):
    monkeypatch.setattr(rules, '_carried_kit', lambda _mem, _cur: None)
    mem = memory(egg=2)
    assert rules._egg_plan(mem, mem['battle'])['opening_lethal'] is None


def test_plan_opening_lethal_does_not_need_our_own_max_hp(monkeypatch):
    kit(monkeypatch, 'ブラッキー', CARD)
    mem = memory(ally='みしらぬしょうぐん', egg=2)
    assert rules._egg_plan(mem, mem['battle'])['opening_lethal'] == CARD


def test_plan_opening_lethal_prefers_cattlemu_over_favard(monkeypatch):
    kit(monkeypatch, CARD, 'キャトルミュー')
    mem = memory(egg=2)
    assert rules._egg_plan(mem, mem['battle'])['opening_lethal'] == 'キャトルミュー'


# ---- 開幕フロー (卵あり・卵落とし札なし) --------------------------------------

def test_the_opening_uses_the_denial_card_with_own_egg_and_records_evidence(monkeypatch):
    kit(monkeypatch, CARD)
    mem = state(egg=2)
    assert opening(mem, view()) == [p.pad('b')]
    flow_state = mem['battle']['card_flow']
    assert flow_state['card'] == CARD and flow_state['egg_denial_lethal'] is True
    assert flow_state['tactic_id'].startswith('eggdenial:')
    assert not flow_state.get('egg_capture')
    record = records(mem, 'battle_card')[-1]
    assert record['egg_denial_lethal']['own_egg'] == 'observed_positive'
    assert 'egg_capture' not in record


def test_the_opening_denial_opens_before_a_charted_later_copy(monkeypatch):
    kit(monkeypatch, 'クースカン', CARD)
    monkeypatch.setattr(flow, '_tactics', lambda _mem, _step: (
        {'enemy': 'キッシュ', 'card': 'クースカン', 'open': True, 'step': '1-C2',
         'tactic_id': 'test:first', 'note': 'テスト札'},
        {'enemy': 'キッシュ', 'card': CARD, 'after_card': 'クースカン', 'step': '1-C2',
         'tactic_id': 'test:later', 'note': 'テスト札'}))
    mem = state(egg=2)
    assert opening(mem, view()) == [p.pad('b')]
    flow_state = mem['battle']['card_flow']
    assert flow_state['card'] == CARD and flow_state['egg_denial_lethal'] is True
    assert flow_state['tactic_id'].startswith('eggdenial:')


def test_the_opening_denial_opens_before_a_retry_override(monkeypatch):
    kit(monkeypatch, 'クースカン', CARD)
    mem = state(egg=2, override=['クースカン'])
    assert opening(mem, view()) == [p.pad('b')]
    flow_state = mem['battle']['card_flow']
    assert flow_state['card'] == CARD and flow_state['egg_denial_lethal'] is True
    assert flow_state['tactic_id'].startswith('eggdenial:')


def test_a_dying_egg_holder_kills_first_when_it_can(monkeypatch):
    # owner 2026-12-22: 倒れかけでも、卵持ちを一撃で倒せる札が自軍の卵より先
    kit(monkeypatch, CARD)
    mem = state(egg=2)
    for _ in range(2):
        out = p.battle_step(view(ally_hp=10, enemy_hp=26), mem)
    assert out == [p.pad('b')] or mem['battle'].get('card_flow')
    assert records(mem, 'battle_card')[-1]['egg_denial_lethal']


def test_a_dying_egg_holder_without_a_killing_card_uses_its_egg(monkeypatch):
    kit(monkeypatch, 'クースカン')
    mem = state(egg=2)
    # 倒れかけの卵持ちでは2回読みを待たず、最初の完全パネルから卵救済を開く。
    assert p.battle_step(view(ally_hp=10, enemy_hp=26), mem) == [p.pad('b')]
    flow_state = mem['battle'].get('card_flow') or {}
    assert not flow_state.get('egg_denial_lethal')
    assert not [r for r in records(mem, 'battle_card') if r.get('egg_denial_lethal')]
    # 開幕封じを止めただけでなく、実際に卵優先の救済へ譲っていること
    assert records(mem, 'battle_egg_before_retreat')
    assert (mem['battle'].get('survival') or {}).get('egg_priority') is True


@pytest.mark.parametrize('enemy_hp', [1, rules.EGG_WALL_DAMAGE])
def test_a_finishing_melee_keeps_the_denial_card(monkeypatch, enemy_hp):
    kit(monkeypatch, CARD)
    mem = state(egg=2)
    opening(mem, view(enemy_hp=enemy_hp, soldiers=(0, 0)))
    assert mem['battle'].get('card_flow') is None
    assert not records(mem, 'battle_card')


def test_an_open_egg_drop_flow_is_not_redirected_to_denial_card():
    mem = listing('ブラッキー', egg=2)
    assert p.card_list_step(cards(['ブラッキー', CARD]), mem) == [p.pad('a')]
    assert mem['battle']['card_flow']['card'] == 'ブラッキー'
    assert mem['battle']['cards_selected'] == ['ブラッキー']
    assert not records(mem, 'battle_card_damage_replan')


def test_an_unread_hp_list_keeps_the_denial_card():
    mem = listing(CARD, egg=2, enemy_hp=None, ally_hp=None, card_hp_unread=True)
    names = ['マグネガキン', CARD]
    assert p.card_list_step(cards(names), mem) == [p.pad('down')]
    assert p.card_list_step(cards(names, 1), mem) == [p.pad('a')]
    assert mem['battle']['cards_selected'] == [CARD]
    assert not records(mem, 'battle_card_damage_replan')


# ---- 救済メニュー: 一撃札は卵より先 (owner 2026-12-22) -------------------------

def rescue_memory(**cur):
    return memory(egg=2, ally_hp=10, survival={
        'opens': 1, 'menu_ticks': 0, 'cards_checked': 0, 'cards_attempted': [],
        'egg_attempted': False, 'egg_priority': True}, **cur)


def test_an_unknown_kit_is_looked_at_once_before_our_egg():
    mem = rescue_memory()
    rescue = mem['battle']['survival']
    assert battle_menus._lethal_card_look_due(mem, mem['battle'], rescue)
    rescue['lethal_looked'] = True
    assert not battle_menus._lethal_card_look_due(mem, mem['battle'], rescue)


@pytest.mark.parametrize('extra', [
    {'side': 'defense'}, {'enemy': 'キャラウェイ'}, {'enemy_summon_observed': True},
    {'cards_empty_observed': True}, {'cards_used': ['ブラッキー']}])
def test_no_look_where_no_card_can_kill_an_egg_holder(extra):
    mem = rescue_memory(**extra)
    assert not battle_menus._lethal_card_look_due(mem, mem['battle'], mem['battle']['survival'])


def test_the_look_picks_the_killing_card_and_else_returns_to_the_egg():
    look = {'card': None, 'stage': 'list', 'survival': True, 'list_ticks': 0, 'lethal_only': True}
    mem = rescue_memory(card_flow=dict(look))
    mem['battle']['survival']['cards_checked'] = 1
    assert p.card_list_step(cards([CARD, 'クースカン']), mem) == [p.pad('a')]
    assert mem['battle']['cards_selected'] == [CARD]
    mem = rescue_memory(card_flow=dict(look))
    mem['battle']['survival']['cards_checked'] = 1
    assert p.card_list_step(cards(['クースカン']), mem) == [p.pad('b')]
    assert mem['battle']['card_flow'] is None and not mem['battle']['cards_selected']
    assert not mem['battle']['survival'].get('cards_exhausted')


def gurumi_memory(**cur):
    return rescue_memory(enemy_soldiers=0, ally_soldiers=0, card_soldiers_current=True, **cur)


def test_gurumi_needs_the_measured_soldiers():
    assert rules._egg_lethal_card(memory(), memory()['battle'], ['グルミー']) is None
    mem = gurumi_memory()
    assert rules._egg_lethal_card(mem, mem['battle'], ['グルミー', CARD]) == 'グルミー'


@pytest.mark.parametrize('names', [['グルミー'], ['クースカン', 'グルミー']])
def test_the_rescue_list_offers_gurumi_when_it_kills(names):
    mem = gurumi_memory(card_flow={'card': None, 'stage': 'list', 'survival': True,
                                   'list_ticks': 0, 'lethal_only': True})
    mem['battle']['survival']['cards_checked'] = 1
    out = p.card_list_step(cards(names, names.index('グルミー')), mem)
    assert out == [p.pad('a')] and mem['battle']['cards_selected'] == ['グルミー']


def test_a_slow_menu_does_not_hand_the_killing_card_to_our_egg(monkeypatch):
    kit(monkeypatch, CARD)
    mem = state(egg=2)
    for _ in range(4):
        p.battle_step(view(ally_hp=10, enemy_hp=26), mem)
    assert mem['battle']['card_flow']['egg_denial_lethal'] is True
    assert not records(mem, 'battle_egg_before_retreat')


@pytest.mark.parametrize('flags', [
    {'egg_denial_lethal': True, 'card': CARD, 'stage': 'menu'},
    {'lethal_only': True, 'survival': True, 'card': None, 'stage': 'list', 'list_ticks': 0}])
def test_the_open_menu_keeps_the_killing_card_before_our_egg(flags):
    mem = rescue_memory(card_flow=dict(flags))
    out = p.battle_menu_step(menu(['こうげき', 'たまごをつかう', 'きりふだ'], 1), mem)
    assert mem['battle']['card_flow'] and not records(mem, 'battle_egg_card_preempt')
    assert out != [p.pad('a')]          # the cursor is on the egg row


def test_a_chosen_card_without_a_receipt_gives_way_to_the_egg():
    cur = {'card_flow': {'egg_denial_lethal': True, 'stage': 'announce', 'selection_planned': True}}
    assert not rules._egg_lethal_flow(cur)


def test_gurumi_kills_an_egg_holder_when_our_egg_is_gone():
    mem = gurumi_memory()
    mem['egg_uses'] = {'ココット': 0}
    cur = mem['battle']
    assert rules._egg_capture_conditions(mem, cur, card='グルミー') is None
    assert rules._egg_denial_lethal_conditions(mem, cur, card='グルミー') is not None
