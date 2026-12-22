from docich.hanjuku.state.regions import flow as _state_flow
"""Broken-egg repair contracts using measured layouts and synthetic pixels."""
from pathlib import Path
from unittest.mock import patch

import pytest

from test_hanjuku_chart_bot import Canvas as BaseCanvas, MARK
from docich import hanjuku_house as house, hanjuku_policy as p
from docich.hanjuku_screen import Screen, parse
from docich.hanjuku_bot import classify, decide

ORDINARY_A = {'type': 'pad', 'buttons': ['a'], 'hold_ms': 100}
from docich.hanjuku_pixels import Frame, read_png
from docich.hanjuku.state.regions import flow as _flow, journal as _journal, world as _world
from docich.hanjuku.state import egg_memory


class Canvas(BaseCanvas):
    def text(self, x, y, text, color=(255, 255, 255)):
        for i, ch in enumerate(text):
            super().text(x + i * 8, y, 'ウ' if ch == 'ヴ' else ch, color)
            if ch == 'ヴ':
                self.tile(x + i * 8, y - 8, MARK['゛'], color)


def status(name='ゼウス', egg='こわれている', *, main=True, castle=True, gold=250, hp=85, max_hp=85):
    c = Canvas()
    x, y = (24, 39) if main else (16, 31)
    c.text(x, y, name)
    c.text(x + 64, y, 'しょうぐん')
    c.text(x, y + 16, 'HP')
    c.text(x + 40, y + 16, f'{hp}/ {max_hp} P')
    c.text(x, y + 80, 'たまご')
    c.text(x + 32, y + 80, egg)
    if main:
        c.text(56, 7, f'1わ1ねん6のつき{gold}G')
        c.text(24, 151, 'しろのなかにいます' if castle else 'いどうしています')
    return c.frame()


def roster(names=('どうし', 'ゼウス', 'ヴィーナス'), selected=0):
    c = Canvas()
    c.text(56, 7, '1わ1ねん6のつき250G')
    for i, name in enumerate(names):
        c.text(168, 39 + i * 16, name)
    c.text(24, 183, 'Aボタンでステータスひょうじ')
    c.text(24, 199, 'コマンドにもどりますじゃ!')
    c.hand(146, 33 + selected * 16)
    return c.frame()


def castle_status_panel(names, castle='アルマムーン'):
    c = Canvas()
    c.text(24, 31, 'しゅつげき')
    c.text(24, 47, 'ステータス')
    c.text(120, 31, castle)
    c.text(120 + 8 * len(castle), 31, 'じょう')
    c.text(120, 47, 'しゅうにゅう')
    c.text(176, 47, '22')
    c.text(200, 47, 'G')
    c.text(120, 63, 'レベル')
    c.text(176, 63, '1')
    c.text(120, 79, 'しょうぐん')
    c.text(176, 79, str(len(names)))
    c.text(200, 79, 'めい')
    for i, name in enumerate(names[:4]):
        c.text(144, 95 + i * 16, name)
    return c.frame()


def gifts(gold=250, selected=0, price=50):
    c = Canvas()
    c.text(72, 15, f'2ねん6のつき{gold}G')
    for i, (name, cost) in enumerate((('ピアス', price), ('みずぎ', 100), ('スカーフ', 200))):
        c.text(168, 167 + i * 16, name)
        c.text(232 - 8 * len(f'{cost}G'), 167 + i * 16, f'{cost}G')
    c.hand(146, 161 + selected * 16)
    return c.frame()


def memory(phase, general='ゼウス', **extra):
    return {'chapter': 1, 'month': '2-6', 'gold': 250, 'tick': 500,
            'house': {'phase': phase, 'chapter': 1, 'age': 0, 'total': 0,
                      'general': general, 'pending': [], 'seen': [], 'inspected': [], **extra}}


def feed(mem, frame):
    screen = parse(frame)
    if screen.header:
        mem['gold'] = screen.header['gold']
    return house.step(screen, mem, frame)


@pytest.mark.parametrize('name', ['どうし', 'ゼウス', 'ヴィーナス', 'エシャロット'])
@pytest.mark.parametrize('main', [True, False])
def test_broken_status_is_bound_to_each_named_general(name, main):
    got = house.general_status(parse(status(name, main=main)))
    assert got['general'] == name and got['broken'] is True
    assert got['uses'] is None


@pytest.mark.parametrize('egg,broken,uses', [('こわれている', True, None),
                                          ('エラベルエッグ0', False, 0),
                                          ('エラベルエッグ4', False, 4), ('なし', False, None)])
def test_zero_uses_and_eggless_are_not_broken(egg, broken, uses):
    got = house.general_status(parse(status(egg=egg)))
    assert (got['broken'], got['uses']) == (broken, uses)


def test_unknown_glyph_cannot_turn_a_partial_egg_row_into_evidence():
    from docich.hanjuku_font import TextLine, UNKNOWN
    screen = parse(status())
    egg = next(row for row in screen.lines if row.y == 119)
    screen.lines[screen.lines.index(egg)] = TextLine(119, tuple(
        (x, UNKNOWN if x == 72 else ch) for x, ch in egg.cells))
    assert house.general_status(screen) is None


@pytest.mark.parametrize('gold,want', [(None, None), (79, None), (80, ('ピアス', 50)),
                                     (129, ('ピアス', 50)), (130, ('みずぎ', 100)),
                                     (229, ('みずぎ', 100)), (230, ('スカーフ', 200))])
def test_gift_budget_can_still_apply_an_explicit_optional_reserve(gold, want):
    # The broken-egg repair path passes no wage reserve; this only checks the
    # reusable helper with an explicitly supplied optional reserve.
    assert house.affordable_gift(gold, p.WAGE_RESERVE) == want


def test_nonhero_is_included_in_roster_scan_and_healthy_hero_is_skipped():
    mem = memory('roster')
    assert feed(mem, roster()) == [p.pad('a')]
    assert feed(mem, status('どうし', 'エラベルエッグ4')) == [p.pad('b')]
    assert feed(mem, roster()) == [p.pad('down')]
    # Issue #3194: the moved cursor is acted on in the same observation.
    assert feed(mem, roster(selected=1)) == [p.pad('a')]
    assert feed(mem, status('ゼウス')) == [p.pad('b')]
    assert _state_flow(mem)['house']['seen'] == ['どうし', 'ゼウス']
    assert _state_flow(mem)['house']['pending'] == ['ゼウス']


def test_delayed_roster_cursor_is_not_mistaken_for_full_roster_wrap():
    mem = memory('roster_next', selected='どうし', seen=['どうし'])
    feed(mem, roster())
    feed(mem, roster())
    assert _state_flow(mem)['house']['phase'] == 'roster_advance'
    feed(mem, roster(selected=1))
    # Cursor moved: the input-free roster_advance->roster hop continues to the
    # A press on the same frame (Issue #3194), so the phase is already status.
    assert _state_flow(mem)['house']['phase'] == 'status'


def test_only_exact_house_gifts_route_to_purchase():
    assert house.gift_prices(parse(gifts())) == dict(house.GIFTS)
    assert house.gift_prices(parse(gifts(price=55))) is None
    mem = memory('travel')
    feed(mem, gifts())
    assert _state_flow(mem)['house']['phase'] == 'buy'
    assert _state_flow(mem)['house']['purchase']['item'] == 'スカーフ'


def test_purchase_is_sent_once_and_needs_money_plus_named_status_to_verify():
    mem = memory('travel')
    feed(mem, gifts())
    assert feed(mem, gifts(selected=2)) == [p.pad('a')]
    assert feed(mem, gifts(selected=2)) == []
    assert not any(r['decision'] == 'house_repair_verified' for r in mem['_records'])
    _state_flow(mem)['house']['phase'] = 'verify_status'
    feed(mem, status(egg='ワンダーエッグ4', gold=50))
    assert _state_flow(mem)['house']['purchased'] is True
    assert mem['egg_uses']['ゼウス'] == 4
    result = next(r for r in mem['_records'] if r['decision'] == 'house_repair_verified')
    assert result['observed_metric']['gold_after'] == 50


@pytest.mark.parametrize('egg,gold', [('こわれている', 50), ('ワンダーエッグ4', 250)])
def test_no_success_on_deduction_alone_or_unpaid_recovery(egg, gold):
    mem = memory('verify_status', purchase={'item': 'スカーフ', 'cost': 200,
                                           'gold_before': 250, 'month': '2-6'})
    feed(mem, status(egg=egg, gold=gold))
    assert not _state_flow(mem)['house']['purchased']
    assert mem['_records'][-1]['decision'] == 'house_repair_unconfirmed'


def test_wrong_general_status_does_not_confirm_repair():
    mem = memory('verify_status', purchase={'cost': 200, 'gold_before': 250, 'month': '2-6'})
    assert feed(mem, status('ヴィーナス', 'カラフルエッグ4', gold=50)) == []
    assert _state_flow(mem)['house']['phase'] == 'verify_status'


def test_castle_repair_will_not_empty_the_last_owned_castle():
    mem = memory('castle_pick', source='アルマムーン')
    c = Canvas()
    c.text(64, 31, 'しゅつげき')
    c.text(64, 47, 'ステータス')
    c.text(144, 39, 'ゼウス')
    c.hand(122, 33)
    feed(mem, c.frame())
    assert _state_flow(mem)['house']['phase'] == 'close'
    assert mem['_records'][-1]['decision'] == 'house_deferred'


def test_house_navigation_does_not_confirm_unread_or_far_cursor():
    mem = memory('house_view')
    screen = Screen([], None, '', kind='world_map')
    with patch.object(p, 'world_cursor', return_value=None):
        assert house.step(screen, mem, None) == []
    with patch.object(p, 'world_cursor', return_value=(80, 100)):
        actions = house.step(screen, mem, None)
    assert actions[0]['buttons'] == ['right', 'down']
    assert _state_flow(mem)['house']['phase'] == 'house_view'


@pytest.mark.parametrize('kind', ['battle', 'battle_menu', 'monster_menu', 'month_menu', 'defense_started'])
def test_battle_and_month_inputs_keep_their_original_handler(kind):
    mem = memory('travel')
    assert house.step(Screen([], None, '', kind=kind), mem, None) is None
    assert _state_flow(mem)['house']['phase'] == 'travel'


@pytest.mark.parametrize('interrupt', ['battle', 'defense', 'month_sub'])
def test_long_owned_interrupt_does_not_spend_budget_before_travel_arrival(interrupt):
    mem = memory('travel', total=house.SESSION_LIMIT - 1, age=house.TRAVEL_LIMIT - 1)
    if interrupt == 'battle':
        mem['battle'] = {'status': 'active'}
        screen = Screen([], None, '', kind='map')
    elif interrupt == 'defense':
        screen = Screen([], None, '', kind='defense_started')
    else:
        _flow(mem)['month_sub'] = {'kind': 'recruit'}
        screen = Screen([], None, '', kind='unknown')

    for _ in range(house.SESSION_LIMIT + 20):
        house.step(screen, mem, None)

    assert _state_flow(mem)['house']['phase'] == 'travel'
    assert _state_flow(mem)['house']['total'] == house.SESSION_LIMIT - 1
    assert _state_flow(mem)['house']['age'] == house.TRAVEL_LIMIT - 1
    mem.pop('battle', None)
    _flow(mem).pop('month_sub', None)
    feed(mem, gifts())  # visible gift list is arrival evidence, not repair success
    assert _state_flow(mem)['house']['phase'] == 'buy'
    assert any(r['decision'] == 'house_arrival_seen' for r in mem.get('_records', []))
    assert not any(r['decision'] == 'house_repair_verified' for r in mem.get('_records', []))


def test_unowned_unknown_travel_still_hits_named_phase_limit():
    mem = memory('travel', age=house.TRAVEL_LIMIT)
    house.step(Screen([], None, '', kind='unknown'), mem, None)
    assert _state_flow(mem)['house']['phase'] == 'close'
    result = mem['_records'][-1]
    assert result['decision'] == 'house_deferred'
    assert result['observed_metric'] == {
        'phase': 'travel', 'age': house.TRAVEL_LIMIT + 1, 'total': 1, 'limit': 'travel'}


def test_session_limit_deferred_records_phase_counters_and_limit_name():
    mem = memory('travel', total=house.SESSION_LIMIT)
    house.step(Screen([], None, '', kind='unknown'), mem, None)
    assert _state_flow(mem)['house']['phase'] == 'close'
    result = mem['_records'][-1]
    assert result['decision'] == 'house_deferred'
    assert result['observed_metric'] == {
        'phase': 'travel', 'age': 1, 'total': house.SESSION_LIMIT + 1, 'limit': 'session'}


def test_month_menu_without_owned_month_sub_still_counts_toward_session_budget():
    mem = memory('travel', total=7)
    assert house.step(Screen([], None, '', kind='month_menu'), mem, None) is None
    assert _state_flow(mem)['house']['total'] == 8
    assert _state_flow(mem)['house']['age'] == 0


def test_interruption_during_general_selection_cannot_buy_or_send_another_general():
    mem = memory('castle_pick')
    house.step(Screen([], None, '', kind='defense_started'), mem, None)
    assert feed(mem, gifts()) == []
    assert _state_flow(mem)['house']['phase'] == 'close'


def test_bound_aborts_instead_of_spinning_and_chapter_drops_route():
    mem = memory('house_view', age=house.STEP_LIMIT)
    house.step(Screen([], None, '', kind='unknown'), mem, None)
    assert _state_flow(mem)['house']['phase'] == 'close'
    mem['chapter'] = 2
    assert house.step(Screen([], None, '', kind='map'), mem, None) is None
    assert 'house' not in mem


def test_new_game_and_unmeasured_chapter_cannot_start_house_route():
    mem = {'chapter': 3, 'tick': 999}
    assert house.step(Screen([], None, '', kind='map'), mem, None) is None
    mem = {'chapter': 1, 'tick': 1}
    assert house.step(Screen([], None, '', kind='map'), mem, None) is None


def test_real_bot_routes_house_shop_before_ordinary_merchant():
    mem = memory('travel')
    actions, updated = decide(gifts(), {'policy': mem})
    assert actions == []
    assert _state_flow(updated['policy'])['house']['phase'] == 'buy'


def test_roster_border_is_ignored_but_unknown_name_is_not():
    c = Canvas()
    c.text(168, 39, 'ゼウス')
    c.text(24, 183, 'Aボタンでステータスひょうじ')
    c.hand(146, 33)
    c.tile(240, 39, 0x0123456789ABCDEF)
    assert house.roster(parse(c.frame())) == ['ゼウス']
    c.tile(192, 39, 0x0123456789ABCDEF)
    assert house.roster(parse(c.frame())) is None


def test_actual_gift_layout_accepts_joined_scarf_price_and_border():
    screen = parse(gifts(selected=2))
    assert p.menu_to(screen, 'スカーフ', exact=False) == 'here'
    assert house.gift_prices(screen) == dict(house.GIFTS)


def test_insufficient_funds_uses_unaffordable_option_in_forced_house_list():
    mem = memory('travel')
    feed(mem, gifts(gold=30))
    assert _state_flow(mem)['house']['phase'] == 'decline'
    assert feed(mem, gifts(gold=30, selected=2)) == [p.pad('a')]
    assert _state_flow(mem)['house']['phase'] == 'decline_done'
    assert 'purchase' not in _state_flow(mem)['house']


def test_castle_path_selects_the_named_nonhero_without_substitution():
    mem = memory('castle_pick', source='アルマムーン')
    c = Canvas()
    c.text(64, 31, 'しゅつげき')
    c.text(64, 47, 'ステータス')
    c.text(144, 39, 'どうし')
    c.text(144, 55, 'ゼウス')
    c.hand(122, 49)
    assert feed(mem, c.frame()) == [p.pad('a')]
    assert _state_flow(mem)['house']['phase'] == 'castle_kit'
    screen = parse(status('ゼウス', main=False))
    screen.kind = 'card_select'
    assert house.step(screen, mem, None) == [p.pad('b')]
    assert _state_flow(mem)['house']['phase'] == 'castle_confirm'


def test_wrong_general_cannot_leave_castle_even_if_their_egg_is_broken():
    mem = memory('castle_kit')
    screen = parse(status('どうし', main=False))
    screen.kind = 'card_select'
    assert house.step(screen, mem, None) == []
    assert _state_flow(mem)['house']['phase'] == 'close'


def test_return_picker_accepts_only_an_own_flag_under_its_ring():
    mem = memory('return_view')
    screen = Screen([], None, '', kind='world_map')
    home = p.chart.home_castle(1)
    x, y = p.chart.castles(1)[home]
    ox, oy = p.WORLD_MAP_OFFSET[1]
    with patch.object(p, 'world_cursor', return_value=(x / 8 + ox, y / 8 + oy)), \
            patch.object(p, 'world_flags', return_value={home: 'own'}):
        assert house.step(screen, mem, None) == [p.pad('a')]
        assert _state_flow(mem)['house']['phase'] == 'return_confirm'
        assert house.step(screen, mem, None) == [p.pad('a')]
        assert _state_flow(mem)['house']['phase'] == 'return_done'
    assert mem['_records'][-1]['decision'] == 'house_return_requested'


def test_returning_house_yields_frame_077_text_to_concert_fallback(monkeypatch):
    frame = read_png(Path(__file__).parent / 'fixtures/hanjuku/g514-frame-077-retainer-offer.png')
    assert frame.digest() == '8378607bff6fe0f2e596855af19b8c37001182561a6561bb9114e74a2bf4355d'
    assert classify(frame) == 'concert'
    screen = parse(frame, phase='concert')
    assert screen.kind == 'text' and screen.header['gold'] == 30
    assert 'どうしさまのぶかにしていただきたくはせさんじました' in screen.text

    # house.step itself yields an event text it cannot consume: only the
    # ordinary handler advances it, while the bounded budget still ticks.
    legacy = memory('find_field', age=17, total=41)
    _state_flow(legacy)['house']['returning'] = True
    for age, total in ((18, 42), (19, 43)):
        assert house.step(screen, legacy, frame) is None
        assert (_state_flow(legacy)['house']['phase'], _state_flow(legacy)['house']['age'], _state_flow(legacy)['house']['total']) == (
            'find_field', age, total)

    # The concert fallback now owns this frame for outbound scans as well:
    # holding []/B on it starved the repair dispatch until STEP_LIMIT
    # (g530 2026-10-01 07:01/07:44/07:52 field stalls, 07:53:43 abort).
    for returning in (False, True):
        mem = memory('find_field', age=17, total=41)
        _state_flow(mem)['house']['returning'] = returning
        actions, state = decide(frame, {'step': 76, 'policy': mem})
        assert actions == [ORDINARY_A]
        house_state = _state_flow(state['policy'])['house']
        assert (house_state['phase'], house_state['age'], house_state['total']) == ('find_field', 17, 41)
        assert bool(house_state.get('returning')) is returning

    # Once the event has ended and the map is visible again, the same house
    # route resumes and consumes exactly its next observation.
    monkeypatch.setattr('docich.hanjuku_screen.parse',
                        lambda *_args, **_kwargs: Screen([], None, '', kind='map'))
    actions, state = decide(frame, state)
    house_state = _state_flow(state['policy'])['house']
    assert actions == [p.pad('x')]
    assert (house_state['phase'], house_state['age'], house_state['total']) == (
        'field_roster_open', 0, 42)


def test_returning_house_still_closes_the_concert_music_picker():
    rgb = bytearray(bytes((160, 110, 60)) * (256 * 224))
    for y in range(150, 208):
        for x in range(18, 236):
            i = (y * 256 + x) * 3
            rgb[i:i + 3] = bytes((16, 72, 57))
    for y in range(128):
        for x in (*range(32), *range(224, 256)):
            i = (y * 256 + x) * 3
            rgb[i:i + 3] = bytes((200, 0, 0))
    for x in range(200, 240):
        i = (184 * 256 + x) * 3
        rgb[i:i + 3] = bytes((197, 141, 74))
    frame = Frame(256, 224, bytes(rgb))
    assert classify(frame) == 'concert'
    assert parse(frame, phase='concert').kind == 'unknown'

    mem = memory('find_field', age=17, total=41)
    _state_flow(mem)['house']['returning'] = True
    actions, state = decide(frame, {'step': 76, 'policy': mem})
    assert actions == [p.pad('b')]
    assert (_state_flow(state['policy'])['house']['phase'], _state_flow(state['policy'])['house']['age'],
            _state_flow(state['policy'])['house']['total']) == ('find_field', 18, 42)


def test_decide_keeps_purchase_and_verified_receipt_owned_by_house():
    buying = memory('buy', purchase={'item': 'ピアス', 'cost': 50,
                                     'gold_before': 80, 'month': '2-6'})
    actions, state = decide(gifts(gold=80, selected=0, price=50),
                            {'step': 90, 'policy': buying})
    assert actions == [p.pad('a')]
    assert _state_flow(state['policy'])['house']['phase'] == 'receipt'
    assert state['_records'][-1]['decision'] == 'house_purchase_requested'

    verifying = memory('verify_status', purchase={'item': 'ピアス', 'cost': 50,
                                                  'gold_before': 80, 'month': '1-6'})
    verifying['month'] = '1-6'
    actions, state = decide(status('ゼウス', 'エラベルエッグ0', gold=30),
                            {'step': 91, 'policy': verifying})
    assert actions == [p.pad('b')]
    assert _state_flow(state['policy'])['house']['phase'] == 'return_close'
    assert _state_flow(state['policy'])['house']['purchased'] is True
    assert state['_records'][-1]['decision'] == 'house_repair_verified'
    assert state['_records'][-1]['observed_metric']['gold_after'] == 30


def test_return_does_not_confirm_enemy_castle():
    mem = memory('return_view')
    screen = Screen([], None, '', kind='world_map')
    with patch.object(p, 'world_cursor', return_value=(127, 150)), \
            patch.object(p, 'world_flags', return_value={'アルマムーン': 'enemy'}):
        assert house.step(screen, mem, None) == [p.pad('right')]


def test_first_postbattle_map_cannot_start_a_chart_sortie_during_house_trip():
    mem = memory('travel')
    mem['battle'] = {'away': 1}
    assert house.step(Screen([], None, '', kind='map'), mem, None) == []


def test_emergency_recall_cancels_repair_instead_of_resuming_old_route():
    mem = memory('travel')
    _flow(mem)['recall'] = {'stage': 'hero_focus', 'hero': True}
    assert house.step(Screen([], None, '', kind='map'), mem, None) is None
    assert 'house' not in mem and _flow(mem)['recall']['hero']


def travelling(recall):
    mem = memory('travel')
    name = _flow(mem)['house']['general']
    _world(mem).setdefault('sorties', {})['HOUSE_OUT:1'] = {
        'general': name, 'source': None, 'target': None, 'status': 'en_route', 'purpose': 'house', 'tick': 1}
    _flow(mem)['house']['target_observation'] = {'entry': [-4, -4]}
    _flow(mem)['recall'] = {**recall, **({'general': name} if recall.get('general') == 'self' else {})}
    return mem, name


def test_another_generals_recall_does_not_drop_a_house_trip():
    # 2026-12-22 18:30: チコリ's monthly recall ended アクアビット's trip as a miss
    mem, name = travelling({'stage': 'to_camp', 'fort_actor': 'チコリ'})
    assert house.step(Screen([], None, '', kind='map'), mem, None) is None
    assert _flow(mem)['house']['phase'] == 'travel' and _flow(mem)['recall']
    assert not mem.get('house_entry_failures') and not mem.get('house_entry_miss')
    arrival = Screen([], None, f'{name}しょうぐんがあたしのいえをたずねてきた', kind='text')
    # the orchestrator settles the recall first, then asks for the input
    assert house.step(arrival, mem, None) is None
    assert 'recall_interrupted' in _flow(mem)
    assert house.step(arrival, mem, None) == [p.pad('a')]
    assert 'recall' not in _flow(mem) and _flow(mem)['house']['phase'] == 'travel'


def test_a_return_already_sent_is_not_ordered_again_after_the_arrival():
    mem, name = travelling({'stage': 'await_dispatch', 'general': 'チコリ', 'input_sent': True,
                            'requested_tick': 1})
    arrival = Screen([], None, f'{name}しょうぐんがあたしのいえをたずねてきた', kind='text')
    assert house.step(arrival, mem, None) is None
    from docich.hanjuku.flows import post_month_status as post
    assert 'recall' not in _flow(mem) and 'recall_interrupted' not in _flow(mem)
    assert post._recall_was_dispatched(mem, 'チコリ', since=1)


@pytest.mark.parametrize('recall,misses', [
    ({'stage': 'hero_focus', 'hero': True}, None),
    ({'stage': 'to_camp'}, None),                      # whose camp is unknown
    ({'stage': 'to_camp', 'general': 'self'}, 1)])      # it camped beside the house
def test_only_the_travellers_own_camp_counts_as_a_missed_cell(recall, misses):
    mem, _ = travelling(recall)
    assert house.step(Screen([], None, '', kind='map'), mem, None) is None
    assert 'house' not in _flow(mem)
    assert next(iter((mem.get('house_entry_miss') or {}).values()), None) == misses


def test_nonhero_uses_selected_roster_jump_then_requires_named_unit_status():
    mem = memory('find_field')
    assert house.step(Screen([], None, '', kind='map'), mem, None) == [p.pad('x')]
    _state_flow(mem)['house'].update(phase='field_pick', scrolls=0)
    assert feed(mem, roster(selected=1)) == [p.pad('select')]
    assert _state_flow(mem)['house']['phase'] == 'field_open'
    _state_flow(mem)['house']['phase'] = 'field_read'
    assert feed(mem, status('ヴィーナス', main=False)) == []
    assert _state_flow(mem)['house']['phase'] == 'close'


def test_castle_view_tolerates_measured_ring_jitter_before_roof_and_name_checks():
    mem = memory('castle_view', source='アルマムーン')
    x, y = house._castle_view(mem, 'アルマムーン')
    with patch.object(p, 'world_cursor', return_value=(x, y + 0.9)), patch.object(p, 'world_flags', return_value={}):
        assert house.step(Screen([], None, '', kind='world_map'), mem, None) == [p.pad('a')]
    assert _state_flow(mem)['house']['phase'] == 'castle_open'


def test_old_house_state_cannot_consume_a_new_game_name_screen():
    mem = memory('travel')
    assert house.step(Screen([], None, '', kind='name_entry'), mem, None) is None
    assert 'house' not in mem


@pytest.mark.parametrize('hp', [0, 18, 84])
def test_injured_broken_egg_general_returns_instead_of_unarmed_repair_trip(hp):
    mem = memory('field_read', general='ゼウス')
    assert feed(mem, status('ゼウス', main=False, castle=False, hp=hp)) == [p.pad('b')]
    assert _state_flow(mem)['house']['returning'] is True
    assert _state_flow(mem)['house']['phase'] == 'unit_move'
    assert any(r['decision'] == 'house_recall_needed' for r in mem['_records'])


def test_injured_castle_general_is_not_dispatched_to_repair():
    mem = memory('castle_kit', general='ゼウス')
    screen = parse(status('ゼウス', main=False, hp=18))
    screen.kind = 'card_select'
    assert house.step(screen, mem, None) == []
    assert _state_flow(mem)['house']['phase'] == 'close'


def test_unknown_hp_does_not_authorize_a_repair_trip():
    mem = memory('field_read', general='ゼウス')
    screen = parse(status('ゼウス', main=False, castle=False))
    screen.lines = [r for r in screen.lines if r.y != 47]
    assert house.step(screen, mem, None) == [p.pad('b')]
    assert _state_flow(mem)['house']['returning'] is True


@pytest.mark.parametrize('gold', [0, 78])
def test_low_funds_still_open_free_general_status_scan(gold):
    c = Canvas(); c.text(48, 47, 'しょうぐん'); c.hand(26, 41)
    screen = parse(c.frame()); screen.kind = 'main_menu'; screen.header = {'gold': gold}
    mem = memory('open_roster'); mem['gold'] = gold
    assert house.step(screen, mem, c.frame()) == [p.pad('a')]
    assert _state_flow(mem)['house']['phase'] == 'roster'


def test_broken_hero_is_recorded_but_not_queued_for_house_repair():
    mem = memory('status', selected='どうし', general='どうし')
    mem['gold'] = 0
    assert feed(mem, status('どうし', gold=0, hp=90, max_hp=90)) == [p.pad('b')]
    assert p._hero_egg_broken(mem)
    assert _state_flow(mem)['house']['pending'] == []
    house._next_general(mem)
    assert _state_flow(mem)['house']['phase'] == 'close'
    assert not any(r['decision']=='house_dispatch_requested' for r in mem['_records'])


def test_chapter9_broken_strong_egg_is_not_queued_for_house_repair():
    from docich import hanjuku_chart as chart
    mem = memory('status', selected='ゼウス', general='ゼウス')
    mem['chapter'] = 9
    mem['house']['chapter'] = 9
    mem['captured'] = list(chart.corridor(9)[1:])  # boss phase: not the mechanical-march skip
    assert feed(mem, status('ゼウス', hp=85, max_hp=85)) == [p.pad('b')]
    assert _state_flow(mem)['house']['pending'] == []


def test_in_progress_chapter9_repair_is_cancelled_fail_closed():
    from docich import hanjuku_chart as chart
    mem = memory('travel', general='ゼウス')
    mem['chapter'] = 9
    mem['house']['chapter'] = 9
    mem['captured'] = list(chart.corridor(9)[1:])  # boss phase: not the mechanical-march skip
    assert house.step(Screen([], None, '', kind='map'), mem, None) == []
    assert _state_flow(mem)['house']['phase'] == 'close'


def test_chapter9_reused_survey_does_not_reopen_for_repair(monkeypatch):
    from docich.hanjuku.strategy import economy
    monkeypatch.setattr(economy, '_recruit_shortage', lambda _mem: None)
    identity = {'game': 'hanjuku-hero', 'runtime_id': 'runtime', 'generation': 1, 'lease_id': 'lease'}
    mem = {'chapter': 9, 'month': '2-6', 'tick': 100, 'gold': 250, '_records': [],
           '_run_identity': identity}
    receipt = {'complete': False, 'names': ['ゼウス'], 'identity': identity,
               'chapter': 9, 'month': '2-6', 'tick': 90}
    row = {'general': 'ゼウス', 'broken': True, 'location': 'castle',
           'location_observed': True, 'month': '2-6', 'observed_chapter': 9,
           'observed_tick': 95, 'hp': 85, 'max_hp': 85}
    mem['roster_status_walk'] = {'schema': 1, 'identity': identity, 'scope': [9, '2-6'],
                                 'receipt': receipt, 'statuses': {'ゼウス': row}, 'dirty': {}}
    reused, actions = house._resume_completed_survey(
        Screen([], None, '', kind='map'), mem, None, [9, '2-6'], 0, 0)
    assert (reused, actions) == (True, None)
    assert 'house' not in _flow(mem)


def test_roster_open_retry_is_bounded_and_only_on_known_map():
    mem = memory('open_roster'); screen = Screen([], None, '', kind='map')
    actions = [house.step(screen, mem, Canvas().frame()) for _ in range(24)]
    assert actions.count([p.pad('x')]) == 2
    assert house.step(screen, mem, Canvas().frame()) == []
    assert _state_flow(mem)['house']['phase'] == 'close'
    assert sum(r['decision']=='house_roster_open_retry' for r in mem['_records']) == 2


def test_roster_open_retry_never_presses_x_on_unknown_screen():
    mem = memory('open_roster'); screen = Screen([], None, '', kind='unknown')
    assert all(house.step(screen, mem, Canvas().frame()) == [] for _ in range(6))
    assert not any(r['decision']=='house_roster_open_retry' for r in mem.get('_records', []))



@pytest.mark.parametrize('gold,dispatched', [(49, False), (50, True), (60, True), (79, True)])
def test_necessary_broken_egg_repair_has_no_wage_hold(gold, dispatched):
    mem = memory('leave_roster', pending=['ゼウス'])
    mem['gold'] = gold
    house._next_general(mem)
    assert (_state_flow(mem)['house']['phase'] != 'close') is dispatched
    deferred = any(r['decision'] == 'house_general_deferred' for r in mem.get('_records', []))
    assert deferred is (not dispatched)


def test_acquired_one_shot_broken_shell_is_not_queued_for_repair():
    mem = memory('leave_roster', pending=['ゼウス'])
    egg_memory.observe(mem, 'ゼウス', egg=None, uses=None, present=False,
                       broken=True, source=egg_memory.BATTLE_USE, unrepairable=True)
    # A later status row rewrites the same broken shell but must not erase the
    # acquired one-shot provenance that makes it unrepairable.
    egg_memory.observe(mem, 'ゼウス', egg=None, uses=None, present=False,
                       broken=True, source=egg_memory.STATUS)

    house._next_general(mem)

    assert _state_flow(mem)['house']['phase'] == 'close'
    assert _state_flow(mem)['house']['pending'] == []

    egg_memory.observe(mem, 'ゼウス', egg='ワンダーエッグ', uses=4, present=True,
                       source=egg_memory.STATUS)
    assert egg_memory.broken_unrepairable_one_shot(mem, 'ゼウス') is False


@pytest.mark.parametrize('name', ['どうし', 'シフォン', 'ポセイドン'])
def test_hero_or_ineligible_general_is_not_dispatched_to_house_repair(name):
    mem = memory('leave_roster', pending=[name])
    mem['gold'] = 250
    mem['_records'] = []
    house._next_general(mem)
    assert _state_flow(mem)['house']['phase'] == 'close'
    assert any(r['decision'] == 'house_repair_skipped_ineligible' for r in mem.get('_records', []))
    assert not any(r['decision'] == 'house_dispatch_requested' for r in mem.get('_records', []))


def test_in_progress_ineligible_repair_is_cancelled_fail_closed():
    mem = memory('travel', general='シフォン')
    assert house.step(Screen([], None, '', kind='map'), mem, None) == []
    assert _state_flow(mem)['house']['phase'] == 'close'


@pytest.mark.parametrize('gold,item', [(49, None), (50, 'ピアス'), (60, 'ピアス'), (79, 'ピアス')])
def test_repair_gift_arrival_uses_the_real_price_without_wages(gold, item):
    mem = memory('travel')
    house.step(parse(gifts(gold=gold)), mem, gifts(gold=gold))
    assert (_state_flow(mem)['house'].get('purchase') or {}).get('item') == item
    if item is None:
        assert _state_flow(mem)['house']['phase'] == 'decline'
        assert any(r['decision'] == 'house_purchase_skipped' for r in mem['_records'])
    else:
        assert _state_flow(mem)['house']['purchase']['cost'] == 50
        assert _state_flow(mem)['house']['phase'] == 'buy'


@pytest.mark.parametrize('gold,selected', [(49, False), (50, True)])
def test_repair_purchase_confirmation_uses_only_the_real_price(gold, selected):
    mem = memory('buy')
    _state_flow(mem)['house']['purchase'] = {'item': 'ピアス', 'cost': 50, 'gold_before': 50,
                                'month': mem.get('month')}
    actions = house.step(parse(gifts(gold=gold, selected=0)), mem, gifts(gold=gold, selected=0))
    assert (actions == [p.pad('a')]) is selected
    if selected:
        assert any(r['decision'] == 'house_purchase_requested' for r in mem['_records'])
    else:
        assert _state_flow(mem)['house']['phase'] == 'close'

def test_marching_general_dispatch_defers_until_arrival():
    mem = memory('leave_roster', pending=['ヴィーナス', 'ゼウス'])
    mem['gold'] = 250
    _world(mem)['sorties'] = {'A:ce:J2': {'general': 'ヴィーナス', 'target': 'ナキューメラ',
                                  'status': 'en_route', 'purpose': 'sortie', 'tick': 9}}
    mem['house_eggs'] = {'ヴィーナス': {'location': 'field'}, 'ゼウス': {'location': 'field'}}
    house._next_general(mem)
    assert any(r['decision'] == 'house_general_deferred' for r in mem['_records'])
    assert (_state_flow(mem)['house']['general'], _state_flow(mem)['house']['phase']) == ('ゼウス', 'find_field')

    # A sole marching candidate closes the trip instead of dispatching:
    # re-aiming an army in march was measured not to reach the house.
    mem = memory('leave_roster', pending=['ヴィーナス'])
    _world(mem)['sorties'] = {'A:ce:J2': {'general': 'ヴィーナス', 'status': 'launched_unconfirmed', 'tick': 9}}
    house._next_general(mem)
    assert _state_flow(mem)['house']['phase'] == 'close'
    assert any(r['decision'] == 'house_general_deferred' for r in mem['_records'])


def test_fresh_named_castle_status_allows_recheck_despite_old_marching_hint():
    mem = memory('leave_roster', pending=['ゼウス'])
    _world(mem)['sorties'] = {'old': {'general': 'ゼウス', 'target': 'キカンドン',
                              'status': 'en_route', 'tick': 100}}
    original = dict(_world(mem)['sorties']['old'])
    house._observe_status(parse(status('ゼウス', castle=True, hp=85, max_hp=85)), mem)
    mem['tick'] += 25
    house._next_general(mem)
    assert _state_flow(mem)['house']['phase'] == 'find_castle'
    assert _state_flow(mem)['house']['general'] == 'ゼウス'
    assert _world(mem)['sorties']['old'] == original  # no inferred destination/arrival
    assert not any(r['decision'] == 'house_dispatch_requested' for r in mem['_records'])


@pytest.mark.parametrize('changes', [
    {'location': 'field'}, {'general': 'ヴィーナス'}, {'month': 'old'},
    {'observed_chapter': 2}, {'observed_chapter': True},
    {'observed_tick': None}, {'observed_tick': True},
    {'observed_tick': 501}, {'observed_tick': 99}, {'observed_tick': 100},
])
def test_uncertain_or_old_castle_status_cannot_override_marching(changes):
    mem = memory('leave_roster', pending=['ゼウス'])
    _world(mem)['sorties'] = {'old': {'general': 'ゼウス', 'status': 'en_route', 'tick': 100}}
    house._observe_status(parse(status('ゼウス')), mem)
    mem['house_eggs']['ゼウス'].update(changes)
    house._next_general(mem)
    assert _state_flow(mem)['house']['phase'] == 'close'
    assert any(r['decision'] == 'house_general_deferred' for r in mem['_records'])


def test_newer_departure_or_expired_observation_still_blocks_repair():
    for expired in (False, True):
        mem = memory('leave_roster', pending=['ゼウス'])
        _world(mem)['sorties'] = {'old': {'general': 'ゼウス', 'status': 'en_route', 'tick': 100}}
        house._observe_status(parse(status('ゼウス')), mem)
        if expired:
            mem['tick'] += 401
        else:
            _world(mem)['sorties']['new'] = {'general': 'ゼウス', 'status': 'launched_unconfirmed', 'tick': 501}
            mem['tick'] = 502
        house._next_general(mem)
        assert _state_flow(mem)['house']['phase'] == 'close'


def test_fresh_castle_recheck_does_not_allow_a_sole_defender_to_leave():
    mem = memory('castle_pick', general='ゼウス', source='アルマムーン')
    mem['house_eggs'] = {'ゼウス': {'general': 'ゼウス', 'location': 'castle',
                                   'observed_tick': 499, 'observed_chapter': 1, 'month': '2-6'}}
    screen = Screen([], None, '', kind='general_list')
    with patch.object(p, '_present_generals', return_value=['ゼウス']), \
            patch.object(p, '_owned', return_value={'アルマムーン'}):
        actions = house.step(screen, mem, Canvas().frame())
    assert actions == []
    assert _state_flow(mem)['house']['phase'] == 'close'


def test_travel_map_arrival_text_is_dismissed_and_wrong_visitor_exits():
    arrival = Screen([], None, 'ゼウスしょうぐんがあたしのいえをはっけんしました', kind='map')
    mem = memory('travel', general='ゼウス')
    assert house.step(arrival, mem, None) == [p.pad('a')]
    assert _state_flow(mem)['house']['phase'] == 'travel'

    stranger = Screen([], None, 'アレスしょうぐんがあたしのいえをはっけんしました', kind='map')
    other = memory('travel', general='ゼウス')
    assert house.step(stranger, other, None) == []
    assert _state_flow(other)['house']['phase'] == 'close'
    assert any(r['decision'] == 'house_deferred' for r in other['_records'])


def test_house_finish_closes_stale_bookkeeping_sorties():
    mem = memory('close', tick=9)
    _world(mem)['sorties'] = {
        'HOUSE_OUT:9': {'general': 'ゼウス', 'target': None, 'status': 'en_route',
                        'purpose': 'house', 'tick': 9},
        'HOUSE:10': {'general': 'ゼウス', 'target': 'アルマムーン', 'status': 'en_route',
                     'purpose': 'move', 'tick': 10},
        'A:ce:J2': {'general': 'ヴィーナス', 'target': 'ナキューメラ', 'status': 'en_route',
                    'purpose': 'sortie', 'tick': 11},
    }
    assert house.step(Screen([], None, '', kind='map'), mem, None) == []
    # target=None must stop matching every castle arrival (_bind_sortie).
    assert _world(mem)['sorties']['HOUSE_OUT:9']['status'] == 'closed'
    assert _world(mem)['sorties']['HOUSE:10']['status'] == 'en_route'
    assert _world(mem)['sorties']['A:ce:J2']['status'] == 'en_route'
    assert 'house' not in mem
    assert any(r['decision'] == 'house_sortie_closed' for r in mem['_records'])


def test_field_wait_phases_close_menus_but_yield_event_text():
    event = Screen([], None, 'こうかんが終わったようです', kind='text')
    for phase in ('find_field', 'find_castle', 'field_open', 'field_status'):
        mem = memory(phase, general='ゼウス')
        assert house.step(event, mem, None) is None, phase

    for phase in ('field_open', 'field_status'):
        mem = memory(phase, general='ゼウス')
        assert house.step(Screen([], None, '', kind='unknown'), mem, None) == [], phase

    # A roster the SELECT jump left behind is closed, not waited for.
    for phase in ('find_field', 'field_open', 'field_status'):
        mem = memory(phase, general='ゼウス')
        lingering = parse(roster())
        assert lingering.kind == 'text'
        assert house.step(lingering, mem, None) == [p.pad('b')], phase


def test_close_phase_concert_text_falls_back_to_ordinary():
    frame = read_png(Path(__file__).parent / 'fixtures/hanjuku/g514-frame-077-retainer-offer.png')
    mem = memory('close', age=20, total=60)
    actions, state = decide(frame, {'step': 76, 'policy': mem})
    # The close phase's repeated B never cleared the concert (07:53:43 abort);
    # the ordinary fallback advances it while the house budget stays frozen.
    assert actions == [ORDINARY_A]
    house_state = _state_flow(state['policy'])['house']
    assert (house_state['phase'], house_state['age'], house_state['total']) == ('close', 20, 60)


def test_month_scan_releases_a_month_event_instead_of_raising_keyerror():
    """A concert drawn over the monthly menu must not reach the repair fallback.

    Local g2001-ch9 (2026-11-15): the scan state had no actor yet, the screen
    was a concert (kind=text) and every observation raised KeyError('general')
    in _repair_step, so the bot held the event indefinitely.
    """
    frame = read_png(Path(__file__).parent / 'fixtures/hanjuku/g514-frame-077-retainer-offer.png')
    mem = {'chapter': 9, 'month': '16-4', 'gold': 250, 'tick': 500,
           'house': {'phase': 'month_open', 'chapter': 9, 'age': 4, 'total': 0,
                     'month_scan': True, 'level_only': True,
                     'pending': [], 'seen': []}}
    actions = house.step(parse(frame), mem, frame)
    assert actions is None
    assert _state_flow(mem)['house']['phase'] == 'month_open'
    assert _state_flow(mem)['house']['month_open_released'] is True
    assert [r['decision'] for r in mem['_records']][-1] == 'house_month_scan_released'


def test_unaffordable_dispatch_records_the_defer_before_closing():
    mem = memory('leave_roster', pending=['ゼウス'])
    mem['gold'] = 49
    house._next_general(mem)
    # Closing is right (the visit could not buy anything), but it used to end
    # without a trace and the owner just saw "never entered the house".
    assert _state_flow(mem)['house']['phase'] == 'close'
    rec = [r for r in mem['_records'] if r['decision'] == 'house_general_deferred'][-1]
    metric = rec['observed_metric']
    assert (metric['gold'], metric['pending'], metric['need']) == (49, ['ゼウス'], 50)
    assert _state_flow(mem)['house']['pending'] == ['ゼウス']


def test_departure_pending_alone_leaves_garrison_unchanged():
    # W4 reroute: popping departure_pending on the field map only proves
    # the unit started moving — the garrison must not be edited until the
    # arrival observation (#3193, DSH requirement ①).
    mem = memory('travel', departure_pending=True, source='アルマムーン')
    _world(mem)['garrison'] = {'アルマムーン': ['ゼウス', 'どうし']}
    _world(mem)['sorties'] = {'1-A1': {'general': 'ゼウス', 'status': 'en_route'}}
    house.step(Screen([], None, '', kind='map'), mem, None)
    assert _world(mem).get('garrison') == {'アルマムーン': ['ゼウス', 'どうし']}
    assert _world(mem)['sorties']['1-A1']['status'] == 'redirected_house'


def test_prices_observation_moves_general_from_dispatch_source():
    # W4 reroute: the prices panel is the arrival evidence — only here
    # does the garrison update fire (DSH requirement ②).
    mem = memory('travel', departure_pending=True, source='アルマムーン')
    _world(mem)['garrison'] = {'アルマムーン': ['ゼウス', 'どうし']}
    feed(mem, gifts())
    assert _world(mem).get('garrison') == {'アルマムーン': ['どうし']}
    assert any(r['decision'] == 'house_arrival_seen' for r in mem.get('_records', []))


def test_prices_without_dispatch_leaves_garrison_unchanged():
    # W4 reroute recommended check: a prices observation without an
    # outbound dispatch must not move anyone (DSH requirement ③).
    mem = memory('travel')
    _world(mem)['garrison'] = {'アルマムーン': ['ゼウス', 'どうし']}
    feed(mem, gifts())
    assert _world(mem).get('garrison') == {'アルマムーン': ['ゼウス', 'どうし']}


def test_the_boss_phase_defers_the_house_scan_without_a_wave():
    # docich#5170 (owner 2026-11-23): ボス戦の段階（全街道城が自軍）では、
    # ボス波が飛んでいなくても名簿スキャンにフィールドを渡さない。
    from docich import hanjuku_chart as chart
    home = chart.home_castle(9)
    captured = [castle for castle in chart.corridor(9) if castle != home]
    mem = {'chapter': 9, 'tick': 100, '_records': [], 'captured': captured,
           'house': {'phase': 'roster_next', 'roster_month': '77-4'},
           'world': {'garrison': {home: ['ゼウス']}}}
    assert house.step(Screen([], None, '', kind='text'), mem, None) is None
    assert 'house' not in mem
    assert any('deferred_for_boss' in r['decision'] for r in mem['_records'])


def test_a_boss_wave_defers_the_house_scan():
    mem = {'chapter': 9, 'tick': 100, '_records': [],
           'house': {'phase': 'roster_next', 'roster_month': '62-7'},
           'boss_wave_generals': {'カシス': {'step': 'A', 'launched': 1}},
           'world': {'garrison': {'イデ！': ['どうし', 'ゼウス']}},
           'boss_cell': {'chapter': 9, 'cell': [770, 629], 'tick': 100}}
    assert house.step(Screen([], None, '', kind='text'), mem, None) is None
    assert 'house' not in mem
    assert any(r['decision'] == 'house_scan_deferred_for_boss' for r in mem['_records'])


def test_castle_check_confirms_visible_co_residents_and_consumes_their_queue():
    mem = memory('castle_check_read', castle_current='ゼウス',
                 castle_queue=['ヴィーナス', 'アポロン'], castle_targets=['ヘラ'],
                 seen=['ゼウス', 'ヴィーナス', 'アポロン', 'ヘラ'])
    screen = parse(castle_status_panel(['ゼウス', 'ヴィーナス', 'アポロン']))
    assert house._castle_check_step(screen, mem, None) == [p.pad('b')]
    state = _state_flow(mem)['house']
    assert state['castle_checked'] == ['ゼウス', 'ヴィーナス', 'アポロン']
    assert state['castle_queue'] == []
    assert state['castle_targets'] == ['ヘラ']
    assert _world(mem)['garrison']['アルマムーン'] == ['ゼウス', 'ヴィーナス', 'アポロン']
    assert any(r['decision'] == 'house_castle_check_co_residents' for r in mem['_records'])


def test_active_house_releases_a_foreign_yes_no_prompt():
    """docich#7661: a monthly event yes/no is never part of the house transaction."""
    invite = 'すずやまこうじろう たたかいのあいま おんがくで ひとを いやしてみませんか?うむッ!いかんッ!'
    mem = memory('find_field')
    screen = Screen([], None, invite, kind='yes_no')
    assert house.step(screen, mem, None) is None
    state = _state_flow(mem)['house']
    # The transaction survives the release and resumes after the event.
    assert state['phase'] == 'find_field'
    assert mem['_records'][-1]['decision'] == 'house_yes_no_ceded'

    # Holding the same prompt is not re-recorded on every observation.
    before = len(mem['_records'])
    assert house.step(screen, mem, None) is None
    assert len(mem['_records']) == before

    # A different prompt on the same activation is recorded again.
    other = Screen([], None, 'べつのできごとですうむッ!いかんッ!', kind='yes_no')
    assert house.step(other, mem, None) is None
    assert len(mem['_records']) == before + 1


def test_house_yes_no_release_does_not_fire_without_an_active_flow():
    mem = {'chapter': 1, 'month': '2-6', 'gold': 250, 'tick': 500}
    screen = Screen([], None, 'うむッ!いかんッ!', kind='yes_no')
    # No active house state: the step must not create one through the release.
    assert house.step(screen, mem, None) is None
    assert 'phase' not in (_state_flow(mem).get('house') or {})
