"""Chapter 9 takes cards from the top of the list instead of the plan's.

Owner 2026-11-11: 9話限定で切り札も上から順に適当に選ぶようにして良い.
g1163 12:15 scrolled four times for クースカン on every sortie.
"""
from docich import hanjuku_chart as chart
from docich import hanjuku_policy as policy

from test_hanjuku_chapter9_cursor_order_sortie import _memory
from test_hanjuku_sortie_evidence import actor_panel, measured_card_select, measured_empty_sortie
from docich.hanjuku.state.regions import plan as _plan_region
from docich.hanjuku.strategy import unreadable_card_block
from docich.hanjuku.strategy.kit import SORTIE_CONFIRM_LIMIT, _deploy_cards


def _card_memory(chapter=9):
    mem = _memory('attack', chapter=chapter, general='ゼウス')
    mem['chart_adjust']['interim_order']['cards'] = ['クースカン']
    mem.setdefault('sortie_general', {})[mem['_test_step']] = 'ゼウス'
    mem['picked'] = []
    return mem


def _step(mem, screen):
    with chart.map_context(mem):
        return policy.deploy_step(screen, mem)


def test_the_highlighted_card_is_taken_without_scrolling_for_the_plan():
    mem = _card_memory()
    assert _step(mem, measured_card_select(selected=0)) == [policy.pad('a')]
    assert mem['picked'] == ['イッテツーン']
    assert _plan_region(mem)['card_override'][mem['_test_step']] == ['イッテツーン']
    assert not [r for r in mem['_records'] if r.get('decision') == 'card_scroll']


def test_an_empty_row_steps_down_and_a_full_kit_closes_the_list():
    mem = _card_memory()
    screen = measured_card_select(selected=0, stocks=['0', '2', '2', '2'])
    assert _step(mem, screen) == [policy.pad('down')]
    mem = _card_memory()
    mem['picked'] = ['イッテツーン', 'ダイチスイム', 'ブラッキー']
    assert _step(mem, measured_card_select(selected=0, remaining='0')) == [policy.pad('b')]
    assert _plan_region(mem)['card_override'][mem['_test_step']] == ['イッテツーン', 'ダイチスイム', 'ブラッキー']


def test_the_enemy_egg_threshold_still_caps_the_kit():
    mem = _card_memory()
    mem['picked'] = ['クースカン', 'クースカン', 'クースカン']     # 39
    screen = measured_card_select(('グリンボー', 'ブラッキー'), selected=0, remaining='1')
    # 39 + 5 = 44 < 48: taken. Then the cap is checked against the new total.
    assert _step(mem, screen) == [policy.pad('a')]
    mem['picked'] = ['クースカン', 'クースカン', 'クースカン', 'クースカン']  # 52 is already past; nothing more
    assert _step(mem, measured_card_select(('グリンボー',), selected=0, remaining='1')) == [policy.pad('down')]


def test_boss_only_balmung_is_skipped_in_cursor_order():
    mem = _card_memory()
    rows = ('バルムンク', 'フットバース')
    screen = measured_card_select(rows, selected=0, stocks=[2, 2])
    assert _step(mem, screen) == [policy.pad('down')]
    assert mem['picked'] == []

    screen = measured_card_select(rows, selected=1, stocks=[2, 2])
    assert _step(mem, screen) == [policy.pad('a')]
    assert mem['picked'] == ['フットバース']


def test_unusable_zero_drop_cards_are_skipped_in_cursor_order():
    for card in ('デッドガン', 'ブレイコウ', 'ブラックホール', 'シュプレボイス'):
        mem = _card_memory()
        rows = (card, 'フットバース')
        screen = measured_card_select(rows, selected=0, stocks=[2, 2])
        assert _step(mem, screen) == [policy.pad('down')], card
        assert mem['picked'] == []

        screen = measured_card_select(rows, selected=1, stocks=[2, 2])
        assert _step(mem, screen) == [policy.pad('a')], card
        assert mem['picked'] == ['フットバース']


def test_wave_cards_are_usable_in_cursor_order():
    for card in ('ファバード', 'ビッグウェイブ'):
        mem = _card_memory()
        screen = measured_card_select((card,), selected=0, stocks=[2])
        assert _step(mem, screen) == [policy.pad('a')], card
        assert mem['picked'] == [card]


def test_other_chapters_keep_the_planned_cards():
    mem = _card_memory(chapter=8)
    _step(mem, measured_card_select(selected=0))
    assert mem['_test_step'] not in (_plan_region(mem).get('card_override') or {})


def test_a_corridor_move_closes_card_select_without_carrying_a_card():
    """Chapter 9 castle-to-castle moves are explicitly cardless."""
    mem = _memory('move')
    mem.setdefault('sortie_general', {})[mem['_test_step']] = 'ゼウス'
    mem['card_stock'] = {'クースカン': 4}      # a safe card must not be auto-carried
    assert _deploy_cards(mem['chart_adjust']['interim_order'], mem) == []
    screen = measured_card_select(('イッテツーン',), selected=0,
                                  more_above=False, more_below=False)
    assert _step(mem, screen) == [policy.pad('b')]
    assert mem['picked'] == []
    assert mem['_test_step'] not in (_plan_region(mem).get('card_override') or {})
    assert not [r for r in mem['_records']
                if r.get('decision') in ('card_pick', 'cards_autocarried')]


def test_a_missing_corridor_strong_card_falls_back_to_the_cursor_row():
    mem = _card_memory()
    order = mem['chart_adjust']['interim_order']
    order.update(cards=['クースカン', 'ミックミー', 'ミックミー'],
                 corridor_strong_kit=True)
    mem['card_stock'] = {'クースカン': 1, 'ミックミー': 2}
    screen = measured_card_select(('イッテツーン', 'ダイチスイム'), selected=0,
                                  more_above=False, more_below=False)
    assert _step(mem, screen) == [policy.pad('a')]
    assert mem['picked'] == ['イッテツーン']
    assert _plan_region(mem)['card_override'][mem['_test_step']] == ['イッテツーン']
    pick = next(r for r in mem['_records'] if r.get('decision') == 'card_pick')
    assert pick['observed_metric']['cursor_order'] is True


def test_an_empty_corridor_strong_kit_confirmation_still_departs():
    mem = _card_memory()
    order = mem['chart_adjust']['interim_order']
    step = mem['_test_step']
    order.update(cards=['クースカン', 'ミックミー', 'ミックミー'],
                 corridor_strong_kit=True)
    mem['card_stock'] = {'クースカン': 1, 'ミックミー': 2}
    mem['card_skip_departure'] = {step: 1}
    screen = actor_panel(measured_empty_sortie(), 'ゼウス')
    for _ in range(SORTIE_CONFIRM_LIMIT - 1):
        assert _step(mem, screen) == []
    assert _step(mem, screen) == [policy.pad('a')]
    assert any(r.get('decision') == 'sortie_kit_mismatch' for r in mem['_records'])
    assert not any(r.get('decision') == 'sortie_kit_empty_cancel' for r in mem['_records'])
    assert not mem.get('unreadable_card_block')
    assert unreadable_card_block.entry(mem, order['purpose'], order['source'], order['target']) is None
    assert _plan_region(mem)['orders'].get(step) != 'failed'
