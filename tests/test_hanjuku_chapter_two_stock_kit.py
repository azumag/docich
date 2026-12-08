"""Use the measured chapter-two event-card kit only from current stock."""
from copy import deepcopy
from pathlib import Path
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from docich import hanjuku_chart as chart
from docich import hanjuku_policy as p
from docich.hanjuku_pixels import read_png
from docich.hanjuku_screen import parse, Screen, Battle
from docich.hanjuku.state.regions import world as _world, plan as _plan_region

F = Path(__file__).parent / 'fixtures' / 'hanjuku'
KIT = ['バルムンク', 'バルムンク', 'イッテツーン']


def order():
    return next(o for o in chart.orders(2) if o['step'] == '2-B1')


def memory():
    return {'chapter': 2, 'active': '2-B1', 'tick': 5000,
            'captured': list(set(chart.CASTLE_NAMES[2]) - {'アルマムーン', 'ボス'}),
            'sortie_general': {'2-B1': 'ゼウス'}, 'picked': [],
            'garrison': {'スペランザ': [p.NAME]}}


def inventory():
    screen = parse(read_png(F / 'g700-balmung-stock-panel.png'))
    return p._measured_card_select(screen)


def test_native_stock_freezes_the_tested_kit_without_selection_or_spending():
    mem = memory()
    assert p._chapter_two_balmung_inventory(mem, order(), inventory()) == []
    assert p._deploy_cards(order(), mem) == KIT
    assert mem['picked'] == [] and not mem.get('kit_spent')
    record = mem['_records'][-1]
    assert record['observed_metric']['id_sum'] == 32 < p.ENEMY_EGG_CARD_ID_SUM
    assert record['observed_metric']['stocks']['バルムンク'] == 2
    assert record['strategy_variant'] == 'rare_balmung_boss'
    assert 'キャトルミュー' not in record['deviation_reason']


@pytest.mark.parametrize('remaining', [0])
def test_full_selected_panel_never_changes_kit(remaining):
    mem = memory(); inv = inventory(); inv['remaining'] = remaining
    assert p._chapter_two_balmung_inventory(mem, order(), inv) is None
    assert not mem.get('rare_card_kit')


def test_zero_current_balmung_stock_cannot_borrow_a_positive_old_cache():
    mem = memory(); mem['card_stock'] = {'バルムンク': 99, 'イッテツーン': 99}
    inv = inventory()
    for row in inv['rows']:
        if row['card'] == 'バルムンク': row['stock'] = 0
    assert p._chapter_two_balmung_inventory(mem, order(), inv) is None
    assert not mem.get('rare_card_kit')


@pytest.mark.parametrize('card,stock,expected_first', [
    ('バルムンク', 1, ['バルムンク']),
    ('イッテツーン', 0, ['バルムンク', 'バルムンク']),
])
def test_current_priority_stock_is_used_without_the_legacy_exact_kit(card, stock, expected_first):
    mem = memory(); mem['card_stock'] = {'バルムンク': 99, 'イッテツーン': 99}
    inv = inventory()
    for row in inv['rows']:
        if row['card'] == card: row['stock'] = stock
    assert p._chapter_two_balmung_inventory(mem, order(), inv) == []
    kit = mem['rare_card_kit']['2-B1']
    assert kit[:len(expected_first)] == expected_first
    if card == 'イッテツーン':
        assert 'イッテツーン' not in kit


@pytest.mark.parametrize('state', ['picked', 'spent', 'dropped', 'existing', 'launched', 'unconfirmed'])
def test_existing_or_committed_attempts_are_not_rekitted(state):
    mem = memory()
    if state == 'picked': mem['picked'] = ['イッテツーン']
    elif state == 'spent': mem['kit_spent'] = {'2-B1': ['バルムンク']}
    elif state == 'dropped': mem['card_drop'] = {'2-B1': ['イッテツーン']}
    elif state == 'existing': mem['rare_card_kit'] = {'2-B1': ['キャトルミュー']}
    else: _plan_region(mem)['orders'] = {'2-B1': 'launched' if state == 'launched' else 'launched_unconfirmed'}
    _plan_region(mem)  # P2: snapshot in region form; the inventory read migrates flat keys.
    before = deepcopy(mem)
    assert p._chapter_two_balmung_inventory(mem, order(), inventory()) is None
    assert mem == before


@pytest.mark.parametrize('change', ['chapter', 'target'])
def test_other_chapters_orders_and_targets_keep_their_chart_kit(change):
    mem = memory(); o = dict(order())
    if change == 'chapter': mem['chapter'] = 1
    else: o['target'] = 'ウラノポリス'
    assert p._chapter_two_balmung_inventory(mem, o, inventory()) is None
    assert not mem.get('rare_card_kit')


def test_native_hero_kit_is_read_but_cannot_authorize_a_hero_boss_departure():
    mem = memory(); p._chapter_two_balmung_inventory(mem, order(), inventory())
    screen = parse(read_png(F / 'g700-balmung-kit-confirm.png'))
    assert p._sortie_inventory(screen) == ['イッテツーン', 'バルムンク', 'バルムンク']  # legacy fixture visual order
    _plan_region(mem)['sortie_general']['2-B1'] = p.NAME
    assert p.deploy_step(screen, mem) == [p.pad('b'), p.pad('b')]
    assert not _plan_region(mem).get('order_context')
    assert mem['_records'][-1]['decision'] == 'boss_companion_required'


def confirmed():
    mem = memory(); p._chapter_two_balmung_inventory(mem, order(), inventory())
    from test_hanjuku_sortie_evidence import actor_panel
    # Synthetic actor substitution retains the native card-slot calibration.
    p.deploy_step(actor_panel(parse(read_png(F / 'g700-balmung-kit-confirm.png')), 'ゼウス'), mem)
    return mem


def test_boss_tactics_require_actual_carriage_and_keep_each_copy_distinct():
    mem = memory(); p._chapter_two_balmung_inventory(mem, order(), inventory())
    assert not any(t['card'] == 'バルムンク' for t in p._tactics(mem, '2-B1'))
    mem = confirmed()
    tactics = [t for t in p._tactics(mem, '2-B1') if t['card'] == 'バルムンク']
    assert len(tactics) == 2 and len({t['tactic_id'] for t in tactics}) == 2
    assert all(t['enemy'] == 'にせヒーロー' and t['boss_only'] for t in tactics)
    mem['kit_spent'] = {'2-B1': ['バルムンク']}
    remaining = [t for t in p._tactics(mem, '2-B1') if t['card'] == 'バルムンク']
    assert [t['tactic_id'] for t in remaining] == [tactics[1]['tactic_id']]
    mem['kit_spent']['2-B1'].append('バルムンク')
    assert not any(t['card'] == 'バルムンク' for t in p._tactics(mem, '2-B1'))


def test_road_enemy_does_not_receive_the_boss_opening_tactic():
    mem = confirmed()
    _plan_region(mem)['attack'] = {'general': p.NAME, 'castle': None, 'side': 'attack', 'step': '2-B1'}
    screen = Screen([], None, '', kind='battle', battle=Battle('クミン', 27, p.NAME, 90))
    p.battle_step(screen, mem); p.battle_step(screen, mem)
    assert not any(r['decision'] == 'battle_card' and r.get('card') == 'バルムンク'
                   for r in mem['_records'])


def test_native_before_after_and_next_chapter_cue_prove_isolated_boss_defeat():
    before = parse(read_png(F / 'g700-fake-hero-before-balmung.png'))
    after = parse(read_png(F / 'g700-fake-hero-after-balmung.png'))
    assert before.battle.enemy == after.battle.enemy == 'にせヒーロー'
    assert before.battle.enemy_hp == 90 and after.battle.enemy_hp == 0
    assert before.battle.ally_hp == 90 and after.battle.ally_hp == 88
    cue = parse(read_png(F / 'g700-fake-hero-defeated-cue.png'))
    assert 'にせヒーローをたおし' in cue.text


def test_zero_boss_panel_never_spends_the_spare_event_card():
    mem = confirmed()
    _plan_region(mem)['attack'] = {'general': p.NAME, 'castle': 'ボス', 'side': 'attack',
                     'step': '2-B1', 'entry_evidence': 'measured_boss_entry'}
    live = parse(read_png(F / 'g700-fake-hero-before-balmung.png'))
    p.battle_step(live, mem); p.battle_step(live, mem)
    zero = parse(read_png(F / 'g700-fake-hero-after-balmung.png'))
    start = len(mem['_records'])
    assert p.battle_step(zero, mem) == []
    assert not any(r['decision'] == 'battle_card' for r in mem['_records'][start:])


@pytest.mark.parametrize('remaining', [1, 2])
def test_partial_original_kit_cancels_without_rewriting_reserved_cards(remaining):
    mem = memory(); mem['picked'] = ['イッテツーン']; inv = inventory(); inv['remaining'] = remaining
    assert p._chapter_two_balmung_inventory(mem, order(), inv) == [p.pad('b'), p.pad('b')]
    assert _plan_region(mem)['active'] == '2-B1' and mem['picked'] == []
    assert mem['boss_stock_restart'] == {'step': '2-B1', 'readings': 0}
    assert _plan_region(mem)['orders']['2-B1'] == 'pending'
    assert not mem.get('rare_card_kit') and not mem.get('kit_spent')
    assert mem['_records'][-1]['decision'] == 'boss_stock_kit_restart'


def test_partial_reservation_is_not_assumed_to_match_cached_selected_name():
    mem = memory(); mem['picked'] = ['ノリウツール']; inv = inventory(); inv['remaining'] = 2
    assert p._chapter_two_balmung_inventory(mem, order(), inv) == [p.pad('b'), p.pad('b')]
    assert not mem.get('rare_card_kit')


def test_restart_backs_out_before_reselecting_and_is_bounded():
    mem = memory(); mem['boss_stock_restart'] = {'step': '2-B1', 'readings': 0}
    screen = parse(read_png(F / 'g700-balmung-kit-confirm.png'))
    for _ in range(11):
        assert p.deploy_step(screen, mem) == [p.pad('b')]
        assert not _plan_region(mem).get('order_context')
    assert p.deploy_step(screen, mem) == [p.pad('b'), p.pad('b')]
    assert _plan_region(mem)['active'] is None and not mem.get('boss_stock_restart')


def test_restart_flag_is_cleared_on_full_backout_and_other_order(monkeypatch):
    mem = memory(); mem['boss_stock_restart'] = {'step': 'other', 'readings': 1}
    from test_hanjuku_sortie_evidence import actor_panel
    p.deploy_step(actor_panel(parse(read_png(F / 'g700-balmung-stock-panel.png')), 'ゼウス'), mem)
    assert not mem.get('boss_stock_restart')
    assert p._deploy_cards(order(), mem) == KIT
    mem = memory(); mem['boss_stock_restart'] = {'step': '2-B1', 'readings': 2}
    monkeypatch.setattr(p, '_check_source_castle', lambda *args: [p.pad('b')])
    p.deploy_step(Screen([], None, '', kind='castle_menu'), mem)
    assert not mem.get('boss_stock_restart') and _plan_region(mem)['active'] == '2-B1'


def test_chapter_two_boss_keeps_comparable_companions_and_accepts_a_weaker_fit_one():
    mem = memory()
    assert p._order_hero_alternatives(order(), mem, ['どうし', 'シェーブル', 'ゼウス']) == ['ゼウス']
    # Owner (2026-10-14): with no comparable general the fit one still attacks.
    assert p._order_hero_alternatives(order(), mem, ['どうし', 'シェーブル']) == ['シェーブル']
    assert p._hero_alternatives(mem, ['どうし', 'シェーブル']) == ['シェーブル']
    road = {**order(), 'step': '2-S1', 'target': 'スペランザ'}
    assert p._order_hero_alternatives(road, mem, ['どうし', 'シェーブル']) == ['シェーブル']


def test_an_injured_companion_is_still_left_to_recover_before_the_boss():
    mem = memory()
    mem['house_eggs'] = {'シェーブル': {'broken': True}}
    assert p._order_hero_alternatives(order(), mem, ['どうし', 'シェーブル']) == []


def test_broken_hero_is_replaced_by_a_fit_companion_and_never_sent():
    """Owner (2026-10-14): the substitute attacks even below the gap.

    The hero's own broken egg still never licenses sending the hero himself.
    """
    mem = memory(); _world(mem)['garrison'] = {'スペランザ': ['どうし', 'シェーブル']}
    mem['house_eggs'] = {'どうし': {'broken': True}}
    mem['captured'] = [n for n in chart.castles(2) if n not in ('アルマムーン', 'ボス')]
    assert p._hero_source_alternative(order(), mem)
    assert p._ready(order(), mem)
    assert p._order_hero_alternatives(order(), mem, ['どうし', 'シェーブル']) == ['シェーブル']
