"""フィールドの「きりふだ」一覧の読み取りと、全所持の読み直し手順 (S3, v1352).

The field list (X → きりふだ) is the only screen that proves the whole field
inventory: eight rows per page in card-ID order, one row per ↓, ▲/▼ drawn
only while rows are hidden above/below.  A full read overwrites ``card_stock``
so every catalogue kind absent from the list becomes a proven 0, and every
metered purchase/carry difference is logged as ``ledger_drift`` (basis
``full``) before the read wins.
"""
from pathlib import Path

import pytest

from docich.hanjuku import orchestrator as O
from docich.hanjuku.flows import card_census as census_flow
from docich.hanjuku.flows.shop import _holding_limit_step
from docich.hanjuku.os_layer import screen as screen_module
from docich.hanjuku.os_layer.commands import MENU_NAV_RELEASE_MS, pad
from docich.hanjuku.os_layer.font import TextLine
from docich.hanjuku.os_layer.pixels import Frame, read_png
from docich.hanjuku.os_layer.readers import _measured_field_card_list
from docich.hanjuku.os_layer.screen import FIELD_CARD_LIST_ROWS, Screen, parse
from docich.hanjuku.strategy import card_census as booking
from docich.hanjuku.strategy.campaign import _enter_chapter
from docich.hanjuku.strategy.kit import (CARD_IDS, CARD_STOCK_LIMIT, _observe_card_stock,
                                         observe_full_card_inventory)
from docich.hanjuku_bot import decide
from docich.hanjuku.state.regions import flow as _flow

FIXTURES = Path(__file__).parent / 'fixtures/hanjuku'
ORDER = sorted(CARD_IDS, key=lambda name: CARD_IDS[name])
MENU = (('ステータス', 39), ('しょうぐん', 55), ('しろ', 71), ('きりふだ', 87),
        ('システム', 103), ('けんのけいこ', 119), ('セーブ', 135))
IDENTITY = {'game': 'hanjuku-hero', 'runtime_id': 'g1288-abcdef',
            'generation': 1288, 'lease_id': 'unit-test'}


# ---------------------------------------------------------------- fixtures
def arrow_frame(above=False, below=False):
    """A 256x224 frame whose only lit pixels are the list's ▲/▼."""
    rgb = bytearray(256 * 224 * 3)

    def paint(x0, y0, x1, y1):
        for y in range(y0, y1):
            for x in range(x0, x1):
                i = (y * 256 + x) * 3
                rgb[i:i + 3] = b'\xf8\xfc\xf8'

    if above:
        paint(72, 25, 79, 29)
    if below:
        paint(72, 161, 79, 163)
    return Frame(256, 224, bytes(rgb))


def stock_rows(ids, *, base=3):
    """(card, stock) for catalogue IDs, so stocks follow the page order."""
    return [(ORDER[index], (index + 1) * base) for index in ids]


def list_screen(rows, above, below):
    lines = []
    for y, (card, stock) in zip(FIELD_CARD_LIST_ROWS, rows):
        text = str(stock)
        cells = tuple((40 + 8 * i, ch) for i, ch in enumerate(card))
        cells += tuple((112 - 8 * (len(text) - 1 - i), ch) for i, ch in enumerate(text))
        lines.append(TextLine(y, cells))
    for word, y in MENU:
        lines.append(TextLine(y, tuple((168 + 8 * i, ch) for i, ch in enumerate(word))))
    lines.append(TextLine(183, tuple((24 + 8 * i, ch)
                                     for i, ch in enumerate('AボタンかBボタンをおすと'))))
    text = ' '.join(word for word, _ in MENU) + ' コマンドせんたくに もどりますぞ!'
    return Screen(lines=lines, hand=None, text=text, kind='field_card_list')


def menu_screen(selected='きりふだ', extra=''):
    lines = [TextLine(y, tuple((168 + 8 * i, ch) for i, ch in enumerate(word)))
             for word, y in MENU]
    y = dict(MENU)[selected]
    hand = (160, y - 2, 176, y + 6)
    text = ' '.join(word for word, _ in MENU) + (f' {extra}' if extra else '')
    return Screen(lines=lines, hand=hand, text=text, kind='main_menu')


def map_screen():
    return Screen(lines=[], hand=None, text='', kind='map')


def started(month='9-2', **extra):
    """A booked reservation on the first free map after the month's actions."""
    mem = {'chapter': 9, 'month': month, 'tick': 100,
           'shop': {'key': '9-1', 'closed': True}, **extra}
    booking.book(mem, 'chapter_start', month='9-1')
    assert census_flow.start_step(map_screen(), mem) == [pad('x')]
    assert census_flow.resume_step(menu_screen(), mem) == [pad('a')]
    return mem


def inventory(rows, *, more_above=None, more_below=None):
    return {'rows': [{'card': card, 'stock': stock} for card, stock in rows],
            'more_above': more_above, 'more_below': more_below}


# ---------------------------------------------------------------- reader
@pytest.mark.parametrize('name,rows,above,below', [
    ('field-card-list-top.png',
     [('イッテツーン', 99), ('ブラッキー', 99), ('フットバース', 99), ('ダンスライン', 99),
      ('グリンボー', 99), ('カルゲンジー', 99), ('ピッグローラー', 99), ('ラピニアール', 99)],
     False, True),
    ('field-card-list-mid.png',
     [('ダンスライン', 99), ('グリンボー', 99), ('カルゲンジー', 99), ('ピッグローラー', 99),
      ('ラピニアール', 99), ('ノリウツール', 99), ('クースカン', 99), ('ゼンマイン', 99)],
     True, True),
    ('field-card-list-end.png',
     [('バルムンク', 2), ('ミックミー', 99), ('ブラックホール', 99), ('ころぼぐんだん', 99),
      ('バグストーム', 99), ('リューキーシ', 77), ('キャトルミュー', 6), ('ビッグウェイブ', 92)],
     True, False),
    # The measured 7-kind one-page list (local emulator 2026-11-22, ch1
    # 9年1月): fewer than eight rows means neither arrow is drawn.
    ('field-card-list-short.png',
     [('ダイチスイム', 2), ('ブラッキー', 2), ('フットバース', 2), ('ノリウツール', 33),
      ('バルムンク', 4), ('バグストーム', 20), ('キャトルミュー', 1)],
     False, False),
])
def test_reader_reports_the_measured_rows_and_arrows(name, rows, above, below):
    frame = read_png(FIXTURES / name)
    screen = parse(frame)
    assert screen.kind == 'field_card_list'
    result = _measured_field_card_list(screen, frame)
    assert [(row['card'], row['stock']) for row in result['rows']] == rows
    assert result['more_above'] is above
    assert result['more_below'] is below


def test_reader_without_a_frame_keeps_the_arrows_unknown():
    """No pixels is unreadable, never "nothing is scrolled off"."""
    screen = parse(read_png(FIXTURES / 'field-card-list-top.png'))
    result = _measured_field_card_list(screen)
    assert result is not None
    assert result['more_above'] is None and result['more_below'] is None


def test_a_page_whose_rows_are_out_of_id_order_is_unreadable():
    screen = list_screen([(ORDER[2], 1), (ORDER[1], 2)], False, False)
    assert _measured_field_card_list(screen, arrow_frame()) is None


def test_a_partially_read_row_rejects_the_page():
    screen = list_screen([(ORDER[0], 1), (ORDER[1], 2)], False, False)
    broken = [line for line in screen.lines if line.y == FIELD_CARD_LIST_ROWS[1]][0]
    cells = tuple(sorted(broken.cells + ((120, '9'),)))
    screen.lines = [TextLine(broken.y, cells) if line.y == broken.y else line
                    for line in screen.lines]
    assert _measured_field_card_list(screen, arrow_frame()) is None


def test_a_non_catalogue_name_is_not_an_inventory_row():
    """CARD_IDS only: event cards outside the priced table never fill a row."""
    screen = list_screen([('ゲンゴナイト', 1)], False, False)
    assert _measured_field_card_list(screen, arrow_frame()) is None


# ---------------------------------------------------------------- cleanup
def test_field_card_list_without_a_census_is_closed_with_b():
    frame = read_png(FIXTURES / 'field-card-list-top.png')
    screen = parse(frame)
    mem = {'chapter': 9, 'month': '9-1'}
    actions, out = decide(frame, {'step': 0, 'phase': 'field', 'policy': mem,
                                 'hanjuku': IDENTITY}, run_identity=IDENTITY)
    assert actions == [pad('b')]
    assert out['screen_kind'] == 'field_card_list'
    assert any(record['decision'] == 'close_panel' for record in out['_records'])
    # The flow's own entry point does the same when called directly.
    assert census_flow.field_card_list_step(screen, {'chapter': 9}, None) == [pad('b')]


def test_an_abandoned_census_list_is_still_closed_with_b():
    screen = parse(read_png(FIXTURES / 'field-card-list-top.png'))
    mem = {'chapter': 9, 'card_census_abort': {'chapter': 9, 'month': '9-1',
                                               'reason': 'same_page'}}
    assert census_flow.field_card_list_step(screen, mem, None) == [pad('b')]


# ------------------------------------------------------ differential booking
def full_stock():
    return {card: 1 for card in CARD_IDS}


def test_a_complete_exact_ledger_does_not_book_a_new_census():
    mem = {'chapter': 9, 'month': '9-2', 'tick': 100, 'card_stock': full_stock()}

    assert booking.ledger_satisfied(mem) is True
    assert booking.demand(mem, 'unknown_priority_stock') is None
    assert booking.due(mem) is None


def test_missing_or_unverified_stock_still_books_a_census():
    missing = {'chapter': 9, 'month': '9-2', 'tick': 100, 'card_stock': full_stock()}
    missing['card_stock'].pop(next(iter(CARD_IDS)))
    assert booking.ledger_satisfied(missing) is False
    assert booking.demand(missing, 'unknown_priority_stock') is not None

    inferred = {'chapter': 9, 'month': '9-2', 'tick': 100,
                'card_stock': full_stock(), 'card_stock_inferred_full': {'ノリウツール': True}}
    assert booking.ledger_satisfied(inferred) is False
    assert booking.demand(inferred, 'unknown_priority_stock') is not None

    unseen = {'chapter': 9, 'month': '9-2', 'tick': 100,
              'card_stock': full_stock(), 'card_bought_unseen': {'ノリウツール': 1}}
    assert booking.ledger_satisfied(unseen) is False
    assert booking.demand(unseen, 'unknown_priority_stock') is not None


def test_a_filled_unknown_stock_withdraws_its_stale_full_read_reservation():
    mem = {'chapter': 9, 'month': '9-2', 'tick': 100,
           'shop': {'key': '9-2', 'closed': True},
           'card_stock': full_stock(), '_records': []}
    booking.book(mem, 'unknown_priority_stock', month='9-2')

    assert census_flow.start_step(map_screen(), mem) is None
    assert booking.due(mem) is None
    assert any(r['decision'] == 'card_census_skipped' for r in mem['_records'])


def test_an_inconsistency_reservation_is_not_withdrawn_by_complete_keys():
    mem = {'chapter': 9, 'month': '9-2', 'tick': 100,
           'shop': {'key': '9-2', 'closed': True},
           'card_stock': full_stock()}
    booking.book(mem, 'ledger_drift', month='9-2')

    assert census_flow.start_step(map_screen(), mem) == [pad('x')]
    assert booking.due(mem) is not None


# ---------------------------------------------------------------- flow
def test_three_pages_fill_the_ledger_and_log_full_drift():
    mem = started(card_stock={'イッテツーン': 50})
    actions = census_flow.resume_step(
        list_screen(stock_rows(range(0, 8)), False, True), mem, arrow_frame(False, True))
    assert actions == [pad('down')] * 7
    actions = census_flow.resume_step(
        list_screen(stock_rows(range(7, 15)), True, True), mem, arrow_frame(True, True))
    assert actions == [pad('down')] * 7
    actions = census_flow.resume_step(
        list_screen(stock_rows(range(14, 22)), True, False), mem, arrow_frame(True, False))
    assert actions == [pad('b')]                     # the end closes the list
    stock = mem['card_stock']
    assert stock['イッテツーン'] == 3                # the read replaced the stale 50
    assert stock[ORDER[21]] == 66
    # Every catalogue kind is either written or reported as dropped by the
    # unchanged CARD_STOCK_LIMIT: no kind silently becomes "no key".
    record = [r for r in mem['_records'] if r['decision'] == 'card_census'][0]
    dropped = record['observed_metric']['dropped']
    for card in CARD_IDS:
        assert card in stock or card in dropped, card
    assert record['observed_metric']['kinds'] == 22
    assert record['observed_metric']['total'] == sum((i + 1) * 3 for i in range(22))
    assert record['observed_metric']['pages'] == 3
    assert record['observed_metric']['observations'] == 4
    drift = [r for r in mem['_records'] if r['decision'] == 'ledger_drift']
    assert drift and all(r['observed_metric']['basis'] == 'full' for r in drift)
    assert booking.due(mem) is None                  # the reservation is consumed
    assert mem['card_stock']['エンジェリン'] == 0     # absent from the whole list
    assert mem.get('card_bought_unseen') in (None, {})
    # B (list) -> B (menu) -> map, then the census state is gone.
    assert census_flow.resume_step(
        list_screen(stock_rows(range(14, 22)), True, False), mem, arrow_frame(True, False)) == [pad('b')]
    assert census_flow.resume_step(menu_screen(), mem) == [pad('b')]
    assert census_flow.resume_step(map_screen(), mem) is None
    assert _flow(mem).get('card_census') is None


def test_a_page_without_overlap_goes_back_up_then_single_steps():
    mem = started()
    census_flow.resume_step(
        list_screen(stock_rows(range(0, 8)), False, True), mem, arrow_frame(False, True))
    # The batch ran past the next page: the new page starts nine rows down.
    assert census_flow.resume_step(
        list_screen(stock_rows(range(9, 17)), True, True), mem,
        arrow_frame(True, True)) == [pad('up')]
    assert _flow(mem)['card_census']['mode'] == 'recover'
    assert any(r['decision'] == 'card_census_overlap_miss' for r in mem['_records'])
    # Still no overlap -> one more row up ...
    assert census_flow.resume_step(
        list_screen(stock_rows(range(8, 16)), True, True), mem,
        arrow_frame(True, True)) == [pad('up')]
    # ... and the page now overlaps the previous window: single-step from here.
    assert census_flow.resume_step(
        list_screen(stock_rows(range(7, 15)), True, True), mem,
        arrow_frame(True, True)) == [pad('down')]
    assert _flow(mem)['card_census']['mode'] is None
    assert len(_flow(mem)['card_census']['rows']) == 15


def test_the_same_page_twice_aborts_without_touching_the_ledger():
    mem = started(card_stock={'イッテツーン': 50})
    page = list_screen(stock_rows(range(0, 8)), False, True)
    census_flow.resume_step(page, mem, arrow_frame(False, True))
    actions = census_flow.resume_step(page, mem, arrow_frame(False, True))
    assert actions == [pad('b')]
    assert mem['card_stock'] == {'イッテツーン': 50}
    assert _flow(mem)['card_census']['stage'] == 'abort_close'
    abort = [r for r in mem['_records'] if r['decision'] == 'card_census_abort'][0]
    assert abort['observed_metric']['reason'] == 'same_page'
    assert abort['observed_metric']['pages']
    assert _flow(mem)['card_census_abort']['month'] == '9-2'
    assert booking.due(mem) is not None              # not consumed by an abort
    # The abort frame is closed with B, never left without input.
    assert census_flow.resume_step(page, mem, arrow_frame(False, True)) == [pad('b')]
    assert census_flow.resume_step(menu_screen(), mem) == [pad('b')]
    assert census_flow.resume_step(map_screen(), mem) is None


def test_the_forty_observation_limit_aborts():
    mem = started()
    _flow(mem)['card_census']['observations'] = census_flow.OBSERVATION_LIMIT
    actions = census_flow.resume_step(menu_screen(), mem)
    assert actions == [pad('b')]
    abort = [r for r in mem['_records'] if r['decision'] == 'card_census_abort'][0]
    assert abort['observed_metric']['reason'] == 'observation_limit'


def test_a_map_that_never_opens_the_menu_aborts():
    mem = {'chapter': 9, 'month': '9-2', 'tick': 100,
           'shop': {'key': '9-1', 'closed': True}}
    booking.book(mem, 'chapter_start', month='9-1')
    assert census_flow.start_step(map_screen(), mem) == [pad('x')]
    for _ in range(census_flow.MENU_OPEN_LIMIT):
        assert census_flow.resume_step(map_screen(), mem) == [pad('x')]
    assert census_flow.resume_step(map_screen(), mem) is None
    assert _flow(mem).get('card_census') is None
    assert _flow(mem)['card_census_abort']['reason'] == 'menu_not_opened'


def test_three_unreadable_screens_abort():
    mem = started()
    unreadable = list_screen([], False, False)       # no rows at all
    assert census_flow.resume_step(unreadable, mem, arrow_frame(False, False)) == []
    assert census_flow.resume_step(unreadable, mem, arrow_frame(False, False)) == []
    assert census_flow.resume_step(unreadable, mem, arrow_frame(False, False)) == [pad('b')]
    assert _flow(mem)['card_census_abort']['reason'] == 'unreadable'


def test_an_in_flight_procedure_keeps_the_read_for_the_next_free_map():
    mem = {'chapter': 9, 'month': '9-2', 'tick': 100,
           'shop': {'key': '9-1', 'closed': True},
           'post_month_status': {'stage': 'roster', 'scope': [9, '9-2']}}
    booking.book(mem, 'chapter_start', month='9-1')
    assert census_flow.start_step(map_screen(), mem) is None
    census_flow.wait_step(map_screen(), mem)
    waits = [r for r in mem['_records'] if r['decision'] == 'card_census_wait']
    assert waits and waits[0]['observed_metric']['blockers'] == ['post_month_status']
    # The same wait is not logged again on every observation.
    census_flow.wait_step(map_screen(), mem)
    assert len([r for r in mem['_records'] if r['decision'] == 'card_census_wait']) == 1


def test_the_current_months_closed_menu_is_the_read_frame():
    """The game opens the next month's menu itself: the header advances there.

    Live g1163 2026-11-21: ``month_seen`` is always on ``month_menu`` and the
    map after ``も〜おしまい`` is still the same month, with ``month_done``'s
    closed shop key equal to ``mem['month']``. The read starts there, never
    during an open menu.
    """
    mem = {'chapter': 9, 'month': '9-1', 'shop': {'key': '9-1', 'closed': False}}
    booking.book(mem, 'ledger_migration', month='9-1')
    assert census_flow.start_step(map_screen(), mem) is None   # menu still open
    mem['shop']['closed'] = True
    assert census_flow.start_step(map_screen(), mem) == [pad('x')]


@pytest.mark.parametrize('name,shop,month', [
    # 商人を飛ばした月 (month_step: month_merchant_skipped -> month_done).
    ('merchant_skipped', {'key': '9-1', 'closed': True, 'merchant_done': True,
                          'items': []}, '9-1'),
    # 商人に入ったが買う物が無い月 (shop.py: nothing_planned sets closed).
    ('nothing_planned', {'key': '9-1', 'closed': True, 'merchant_done': True}, '9-1'),
    # 商人に入って買った月.
    ('merchant_bought', {'key': '9-1', 'closed': True,
                         'bought': [['イッテツーン', 1]]}, '9-1'),
    # 月メニューを開けなかった月: the header moved on with the old closed shop.
    ('menu_not_opened', {'key': '8-12', 'closed': True}, '9-1'),
])
def test_every_month_end_path_leaves_the_read_frame(name, shop, month):
    mem = {'chapter': 9, 'month': month, 'tick': 100, 'shop': shop}
    booking.book(mem, 'ledger_migration', month=month)
    assert census_flow.start_step(map_screen(), mem) == [pad('x')], name


def test_a_chapter_change_without_a_month_menu_waits_for_the_new_one():
    mem = {'chapter': 9, 'month': '9-1', 'shop': {'key': '9-1', 'closed': True}}
    _enter_chapter(mem, 10, reason='unit test')
    assert 'shop' not in mem                       # chapter lifetime
    assert booking.due(mem)['reason'] == 'chapter_start'
    assert census_flow.start_step(map_screen(), mem) is None
    mem['month'] = '9-2'
    mem['shop'] = {'key': '9-2', 'closed': True}   # the new menu's closed plan
    assert census_flow.start_step(map_screen(), mem) == [pad('x')]


def test_an_exit_or_a_month_sub_still_blocks_the_read():
    mem = {'chapter': 9, 'month': '9-1', 'tick': 100,
           'shop': {'key': '9-1', 'closed': True}}
    booking.book(mem, 'ledger_migration', month='9-1')
    for key in ('month_exit', 'month_sub'):
        target = _flow(mem) if key == 'month_sub' else mem
        target[key] = {'kind': 'recruit'} if key == 'month_sub' else True
        assert census_flow.start_step(map_screen(), mem) is None
        target.pop(key)
    assert census_flow.start_step(map_screen(), mem) == [pad('x')]


def test_a_waiting_plan_and_cooldown_guards_do_not_block_the_read():
    """'active' is the sortie plan's idle marker (PLAN, chapter lifetime).
    recall_skip / sortie_retry_guard are cooldown guards, departure_miss is a
    failure count, and recall_verification is terminal evidence: none of them
    is an in-flight procedure that may starve the census into
    card_census_overdue."""
    from docich.hanjuku.state.regions import plan as plan_region
    mem = {'chapter': 9, 'month': '9-1', 'tick': 100,
           'shop': {'key': '9-1', 'closed': True}}
    booking.book(mem, 'ledger_migration', month='9-1')
    plan_region(mem)['active'] = '9-B1'
    _flow(mem)['recall_skip'] = {'general': 'アルテミス'}
    _flow(mem)['departure_miss'] = {'9-B1': 1}
    _flow(mem)['recall_verification'] = {'status': 'arrival_unconfirmed',
                                         'interrupted': True}
    mem['sortie_retry_guard'] = {'9-B1': 1}
    assert census_flow.start_step(map_screen(), mem) == [pad('x')]
    assert _flow(mem)['card_census']['stage'] == 'menu'


def test_a_stale_confirmed_sortie_attempt_does_not_starve_the_read():
    # Live g1639 ch9 (issue #6813): the attempt's order and sortie were already
    # gone, yet every card_census_wait still listed sortie_attempt; the full
    # read stayed overdue from 12-11 into 14-4 and merchant rows remained only
    # inferred-full.  The same freshness bound used by the other launch
    # consumers leaves the map to the census again.
    mem = {'chapter': 9, 'month': '14-4', 'tick': 141,
           'shop': {'key': '14-4', 'closed': True}}
    booking.book(mem, 'holding_limit_refusal', month='12-11')
    _flow(mem)['sortie_attempt'] = {'step': 'A:live:M1', 'target_seen': True,
                                    'confirmation_tick': 20}
    assert census_flow.start_step(map_screen(), mem) == [pad('x')]
    assert _flow(mem)['card_census']['stage'] == 'menu'


def test_a_fresh_confirmed_sortie_attempt_still_blocks_the_read():
    mem = {'chapter': 9, 'month': '14-4', 'tick': 100,
           'shop': {'key': '14-4', 'closed': True}}
    booking.book(mem, 'holding_limit_refusal', month='14-4')
    _flow(mem)['sortie_attempt'] = {'step': 'A:live:M1', 'target_seen': True,
                                    'confirmation_tick': 20}
    assert census_flow.start_step(map_screen(), mem) is None


def test_an_interrupted_sortie_attempt_does_not_own_the_read_frame():
    mem = {'chapter': 9, 'month': '14-4', 'tick': 100,
           'shop': {'key': '14-4', 'closed': True}}
    booking.book(mem, 'holding_limit_refusal', month='14-4')
    _flow(mem)['sortie_attempt'] = {'step': 'A:live:M1', 'target_seen': True,
                                    'interrupted': True}
    assert census_flow.start_step(map_screen(), mem) == [pad('x')]


def test_a_real_in_flight_sortie_still_blocks_the_read():
    mem = {'chapter': 9, 'month': '9-1', 'tick': 100,
           'shop': {'key': '9-1', 'closed': True}}
    booking.book(mem, 'ledger_migration', month='9-1')
    _flow(mem)['sortie_attempt'] = {'general': 'アルテミス'}
    assert census_flow.start_step(map_screen(), mem) is None
    _flow(mem).pop('sortie_attempt')
    assert census_flow.start_step(map_screen(), mem) == [pad('x')]


def test_the_due_census_runs_before_boss_pursuit_registration_and_house(monkeypatch):
    """S3 ordering: on the post-month map the census starts before the later
    owners, so a due read is not starved behind boss pursuit / house."""
    import docich.hanjuku.flows.boss_pursuit as boss_pursuit
    import docich.hanjuku.flows.map_registration as map_registration
    import docich.hanjuku.flows.house as hanjuku_house
    calls = []
    for module in (boss_pursuit, map_registration, hanjuku_house):
        monkeypatch.setattr(module, 'step',
                            lambda *a, **k: calls.append(module.__name__) or [pad('b')])
    mem = fields()
    actions, out = decided(monkeypatch, map_screen(), mem)
    assert actions == [pad('x')]
    assert calls == []
    assert _flow(out['policy'])['card_census']['stage'] == 'menu'


def test_two_consecutive_aborts_disable_the_chapter():
    mem = {'chapter': 9, 'month': '9-2', 'tick': 100,
           'shop': {'key': '9-1', 'closed': True},
           'card_census_abort_prev': {'chapter': 9, 'streak': 1}}
    booking.book(mem, 'chapter_start', month='9-1')
    census_flow.start_step(map_screen(), mem)
    census_flow.resume_step(menu_screen(), mem)
    page = list_screen(stock_rows(range(0, 8)), False, True)
    census_flow.resume_step(page, mem, arrow_frame(False, True))
    census_flow.resume_step(page, mem, arrow_frame(False, True))
    assert _flow(mem)['card_census_disabled'] == {'chapter': 9, 'reason': 'same_page', 'streak': 2}
    _flow(mem).pop('card_census', None)
    assert census_flow.start_step(map_screen(), mem) is None


def test_the_default_stock_limit_keeps_every_catalogue_kind():
    """Owner 2026-11-26: the ledger keeps all 32 kinds, so no target 0 is lost.

    S2 never buys an unknown kind, so a target's proven 0 that fell out of the
    ledger stayed unbuyable. The old 24-kind cap evicted the oldest entries
    when a panel read added kinds; live g1342 14-2 then lost ミックミー/
    クースカン/ノリウツール from the ledger.
    """
    positives = [card for card in ORDER if card not in ('ファバード', 'エンジェリン')][:20]
    rows = [{'card': card, 'stock': 99 - i} for i, card in enumerate(positives)]
    mem = {'chapter': 9, 'month': '9-3', 'card_stock': {}}
    written, dropped = observe_full_card_inventory(mem, rows)
    assert not dropped, 'every catalogue kind fits in the ledger now'
    assert CARD_STOCK_LIMIT >= len(ORDER)
    assert len(mem['card_stock']) == len(ORDER)
    assert len(written) == len(ORDER)
    assert mem['card_stock'].get('ファバード') == 0
    assert mem['card_stock'].get('エンジェリン') == 0
    assert all(mem['card_stock'][name] == 0
               for name in ORDER if name not in positives)


def test_a_zero_buy_target_survives_a_binding_stock_limit(monkeypatch):
    """If a future limit binds, the purchase-priority zeros are the ones kept.

    S2 never buys an unknown kind, so a usable 0 dropped by the trim would
    never be bought again -- the opposite of the owner's 99-copies policy.
    With the 16-kind 2026-11-25 priority the kept zeros are the kinds the
    merchant plan buys first, not the lowest card IDs.
    """
    from docich.hanjuku.strategy import kit as kit_module
    from docich.hanjuku.strategy.bargains import CARD_PURCHASE_PRIORITY
    monkeypatch.setattr(kit_module, 'CARD_STOCK_LIMIT', 24)
    positives = [card for card in ORDER
                 if card not in ('ファバード', 'エンジェリン')][:20]
    rows = [{'card': card, 'stock': 99 - i} for i, card in enumerate(positives)]
    mem = {'chapter': 9, 'month': '9-3', 'card_stock': {}}
    written, dropped = observe_full_card_inventory(mem, rows)
    assert mem['card_stock'].get('ファバード') == 0
    assert mem['card_stock'].get('エンジェリン') == 0
    assert 'ファバード' not in dropped and 'エンジェリン' not in dropped
    assert 'ファバード' in written and 'エンジェリン' in written
    assert len(mem['card_stock']) == 24
    assert dropped, 'the other proven zeros still overflow the limit'
    kept_zeros = {name for name in mem['card_stock'] if mem['card_stock'][name] == 0}
    assert kept_zeros == set(CARD_PURCHASE_PRIORITY[:4])


def test_a_drifted_full_read_clears_its_own_reservation():
    """1d: the read books ledger_drift mid-write; completion still clears it."""
    mem = {'chapter': 9, 'month': '9-2', 'tick': 100,
           'card_stock': {'ブラッキー': 99, 'イッテツーン': 12},
           'shop': {'key': '9-2', 'closed': True}}
    booking.book(mem, 'ledger_migration', month='9-2')
    assert census_flow.start_step(map_screen(), mem) == [pad('x')]
    page = list_screen(stock_rows(range(0, 8)), False, False)
    assert census_flow.resume_step(page, mem, arrow_frame(False, False)) == [pad('b')]
    assert _flow(mem).get('card_census_due') is None
    drift = [r for r in mem['_records'] if r['decision'] == 'ledger_drift']
    assert drift and all(r['observed_metric']['basis'] == 'full' for r in drift)


# ---------------------------------------------------------------- booking
def test_a_new_chapter_clears_the_ledger_and_books_the_read():
    mem = {'chapter': 1, 'card_stock': {'イッテツーン': 9}}
    _enter_chapter(mem, 2, reason='unit test')
    assert mem['chapter'] == 2
    assert 'card_stock' not in mem
    assert _flow(mem)['card_census_due']['reason'] == 'chapter_start'


def test_a_holding_limit_refusal_marks_the_kind_full_and_books_the_read():
    screen = Screen(lines=[], hand=None, header={'gold': 100}, kind='text',
                    text='う〜ん それいじょうもてないようですな!')
    mem = {'chapter': 9, 'month': '9-1', 'card_stock': {'イッテツーン': 60}}
    shop = {'want': ['イッテツーン', 2, 5], 'items': [['イッテツーン', 2]], 'bought': []}
    _holding_limit_step(screen, mem, shop)
    # 2026-11-29: full until a read says otherwise, so the next visit cannot
    # repeat the same small-lot refusal; the read overwrites it.
    assert mem['card_stock']['イッテツーン'] == 99
    assert _flow(mem)['card_census_due']['reason'] == 'holding_limit_refusal'


def test_a_ledger_drift_books_the_read():
    mem = {'chapter': 9, 'month': '9-1', 'card_stock': {'ブラッキー': 99}}
    _observe_card_stock(mem, inventory([('ブラッキー', 5)], more_above=None, more_below=None))
    assert mem['card_stock']['ブラッキー'] == 5
    assert _flow(mem)['card_census_due']['reason'] == 'ledger_drift'


def test_the_reservation_records_its_first_month_and_survives_rebooking():
    mem = {'month': '9-1'}
    booking.book(mem, 'chapter_start', month='9-1')
    booking.book(mem, 'ledger_drift', month='9-4')
    due = _flow(mem)['card_census_due']
    assert due['month'] == '9-1'
    assert due['reason'] == 'ledger_drift'
    assert due['reasons'] == ['chapter_start', 'ledger_drift']


def test_a_hotload_of_the_same_runtime_keeps_the_ledger():
    """With the marker, a hotload neither clears the ledger nor re-books."""
    frame = read_png(FIXTURES / 'g1075-ch4-snow-field.png')
    mem = {'chapter': 9, 'month': '9-1', 'tick': 100,
           'survey_run_identity': IDENTITY, 'card_stock': {'イッテツーン': 42},
           'card_ledger_v': booking.CARD_LEDGER_VERSION}
    state = {'step': 0, 'phase': 'field', 'policy': mem, 'hanjuku': IDENTITY}
    actions, out = decide(frame, state, run_identity=IDENTITY)
    assert out['policy']['card_stock'] == {'イッテツーン': 42}
    assert 'card_census_due' not in _flow(out['policy'])


def test_the_first_observation_books_one_ledger_migration_and_keeps_the_stock():
    """S3b: an old policy's stock is re-read once, not dropped at hotload."""
    frame = read_png(FIXTURES / 'g1075-ch4-snow-field.png')
    mem = {'chapter': 9, 'month': '9-1', 'tick': 100,
           'survey_run_identity': IDENTITY,
           'card_stock': {'イッテツーン': 42, 'エンジェリン': 0}}
    state = {'step': 0, 'phase': 'field', 'policy': mem, 'hanjuku': IDENTITY}
    _, out = decide(frame, state, run_identity=IDENTITY)
    due = _flow(out['policy'])['card_census_due']
    assert due['reason'] == 'ledger_migration'
    assert due['reasons'] == ['ledger_migration']
    assert out['policy']['card_ledger_v'] == booking.CARD_LEDGER_VERSION
    assert out['policy']['card_stock'] == {'イッテツーン': 42, 'エンジェリン': 0}
    # Reloading the policy as-is (a hotload of the same runtime) has the
    # marker: the reservation is neither replaced nor booked again.
    state2 = {'step': 1, 'phase': 'field', 'policy': out['policy'],
              'hanjuku': IDENTITY}
    _, out2 = decide(frame, state2, run_identity=IDENTITY)
    again = _flow(out2['policy'])['card_census_due']
    assert again['reasons'] == ['ledger_migration']
    assert again['tick'] == due['tick']


def test_a_changed_runtime_generation_clears_the_ledger_and_books():
    frame = read_png(FIXTURES / 'g1075-ch4-snow-field.png')
    mem = {'chapter': 9, 'month': '9-1', 'tick': 100,
           'survey_run_identity': {**IDENTITY, 'runtime_id': 'g1287-abcdef', 'generation': 1287},
           'card_stock': {'イッテツーン': 42}}
    state = {'step': 0, 'phase': 'field', 'policy': mem, 'hanjuku': IDENTITY}
    actions, out = decide(frame, state, run_identity=IDENTITY)
    assert 'card_stock' not in out['policy']
    assert _flow(out['policy'])['card_census_due']['reason'] == 'runtime_generation'


def test_the_title_return_after_gameplay_clears_the_ledger():
    """The game-over signature: the title comes back over a played run."""
    frame = read_png(FIXTURES / 'g1190-title-after-chapter.png')
    mem = {'chapter': 9, 'month': '9-1', 'tick': 100,
           'survey_run_identity': IDENTITY, 'card_stock': {'イッテツーン': 42}}
    state = {'step': 0, 'phase': 'field', 'policy': mem, 'hanjuku': IDENTITY}
    actions, out = decide(frame, state, run_identity=IDENTITY)
    assert 'card_stock' not in out['policy']
    assert _flow(out['policy'])['card_census_due']['reason'] == 'game_over'


def test_a_missing_or_overdue_reservation_does_not_start_an_old_month():
    mem = {'chapter': 9, 'month': '9-4',
           'shop': {'key': '9-3', 'closed': True}}
    assert census_flow.start_step(map_screen(), mem) is None
    booking.book(mem, 'chapter_start', month='9-1')
    census_flow.wait_step(map_screen(), mem)
    overdue = [r for r in mem['_records'] if r['decision'] == 'card_census_overdue']
    assert overdue and overdue[0]['observed_metric']['booked_month'] == '9-1'


# ------------------------------------------------ production entry (decide)
# #4988: these regressions are in orchestrator._decide_impl's early returns,
# so every case below goes through the real entry (``decide``) instead of the
# flow functions. A synthetic Screen + classify keeps the frame cheap while
# the branch order stays production's.
GENERALS_HELP = 'わがくにのすべてのしょうぐんをみることができますぞ!'


def fields(**extra):
    """A policy in the production shape: chapter, month, closed shop, stock."""
    mem = {'chapter': 9, 'month': '9-2', 'tick': 100,
           'shop': {'key': '9-1', 'closed': True},
           'survey_run_identity': IDENTITY,
           'card_ledger_v': booking.CARD_LEDGER_VERSION,
           'card_stock': {'イッテツーン': 42}, **extra}
    booking.book(mem, 'chapter_start', month='9-1')
    return mem


def decided(monkeypatch, screen, mem, *, phase='field', previous='field', step=1):
    """Call decide (the production entry) on one parsed screen and phase."""
    monkeypatch.setattr(O, 'classify', lambda frame: phase)
    monkeypatch.setattr(screen_module, 'parse', lambda frame, phase=None: screen)
    frame = Frame(256, 224, bytes(256 * 224 * 3))
    state = {'step': step, 'phase': previous, 'policy': mem, 'hanjuku': IDENTITY}
    return decide(frame, state, run_identity=IDENTITY)


def outside_screen():
    """A non-foreground frame: the census yields but never holds input."""
    return Screen(lines=[], hand=None, text='', kind='unknown')


def census_started(monkeypatch, mem=None):
    mem = fields() if mem is None else mem
    actions, out = decided(monkeypatch, map_screen(), mem)
    assert actions == [pad('x')]
    assert _flow(out['policy'])['card_census']['stage'] == 'menu'
    return out['policy']


def interrupted(monkeypatch, policy, *, step=10):
    """Four non-foreground observations reach YIELD_LIMIT and abort."""
    out = None
    for i in range(4):
        _, out = decided(monkeypatch, outside_screen(), policy,
                         phase='event', previous='event', step=step + i)
    return out


def test_the_census_menu_owns_the_generals_help_line(monkeypatch):
    """The しょうぐん help line is the census's きりふだ step, not a stray B."""
    policy = census_started(monkeypatch)
    screen = menu_screen(selected='しょうぐん', extra=GENERALS_HELP)
    actions, out = decided(monkeypatch, screen, policy)
    # しょうぐん -> きりふだ is two rows: menu_move batches the walk into one
    # observation instead of one press per poll.
    assert actions == [pad('down'), {'type': 'wait', 'ms': MENU_NAV_RELEASE_MS},
                       pad('down')]
    assert not any(r.get('decision') == 'close_panel' for r in out['_records'])
    assert _flow(out['policy'])['card_census']['menu'] == 1


def test_the_generals_help_line_without_a_census_is_still_closed_with_b(monkeypatch):
    policy = fields()
    screen = menu_screen(selected='しょうぐん', extra=GENERALS_HELP)
    actions, out = decided(monkeypatch, screen, policy)
    assert actions == [O.pad('b')]
    assert any(r.get('decision') == 'close_panel' for r in out['_records'])


def test_a_parked_boss_escape_does_not_close_the_census_menu(monkeypatch):
    """The other pre-census B on main_menu: boss_stall_escape_step (#4988)."""
    import copy
    from docich.hanjuku.state.regions import plan as plan_region, world as world_region

    policy = census_started(monkeypatch)
    policy['tick'] = 10000
    world_region(policy)['sorties'] = {
        '4-B1': {'general': 'アルテミス', 'source': 'ミヒラギアン',
                 'status': 'overdue', 'target': '四季王城(南西)', 'tick': 0}}
    plan_region(policy)['orders'] = {'4-B1': 'launched'}
    plan_region(policy)['active'] = None
    policy['boss_relaunch'] = {'4-B1': 2}
    policy['captured'] = ['アルカ']
    policy['lost'] = []
    assert O.map_flow.parked_boss_steps(policy) == ['4-B1']

    # しろ has no all-generals help line, so this frame isolates the escape.
    screen = menu_screen(selected='しろ')
    control = copy.deepcopy(policy)
    _flow(control).pop('card_census', None)
    control_actions, control_out = decided(monkeypatch, screen, control)
    assert control_actions == [pad('b')]
    assert control_out['policy']['world_map_due'] is True

    actions, out = decided(monkeypatch, screen, policy)
    assert actions == [pad('down')]
    assert 'boss_stall_escape_tick' not in out['policy']


def test_two_pre_list_interrupted_aborts_do_not_disable_the_chapter(monkeypatch):
    policy = census_started(monkeypatch)
    out = interrupted(monkeypatch, policy)
    policy = out['policy']
    assert _flow(policy)['card_census_abort']['reason'] == 'interrupted'
    assert 'card_census' not in _flow(policy)
    assert 'card_census_abort_prev' not in _flow(policy)
    assert 'card_census_disabled' not in _flow(policy)

    # The same-month no-retry stands; the next month tries again once.
    policy['month'] = '9-3'
    policy['tick'] += 50
    actions, out = decided(monkeypatch, map_screen(), policy, step=20)
    assert actions == [pad('x')]
    out = interrupted(monkeypatch, out['policy'], step=30)
    assert 'card_census_abort_prev' not in _flow(out['policy'])
    assert 'card_census_disabled' not in _flow(out['policy'])


def test_two_aborts_after_entering_the_list_still_disable_the_chapter(monkeypatch):
    policy = census_started(monkeypatch)
    actions, out = decided(monkeypatch, menu_screen(), policy, step=2)
    assert actions == [pad('a')]
    assert _flow(out['policy'])['card_census']['stage'] == 'open_list'
    out = interrupted(monkeypatch, out['policy'], step=10)
    assert _flow(out['policy'])['card_census_abort_prev']['streak'] == 1

    policy = out['policy']
    policy['month'] = '9-3'
    policy['tick'] += 50
    actions, out = decided(monkeypatch, map_screen(), policy, step=20)
    assert actions == [pad('x')]
    actions, out = decided(monkeypatch, menu_screen(), out['policy'], step=21)
    assert actions == [pad('a')]
    out = interrupted(monkeypatch, out['policy'], step=30)
    assert _flow(out['policy'])['card_census_disabled']['chapter'] == 9


def test_a_version_2_policy_clears_the_broken_disable_once():
    """v3: the chapter disabled by the pre-list strike gets one retry."""
    frame = read_png(FIXTURES / 'g1075-ch4-snow-field.png')
    mem = {'chapter': 9, 'month': '9-2', 'tick': 100,
           'survey_run_identity': IDENTITY,
           'card_stock': {'イッテツーン': 42},
           'card_ledger_v': 2,
           'card_census_abort': {'month': '9-2', 'chapter': 9, 'reason': 'interrupted'},
           'card_census_abort_prev': {'chapter': 9, 'streak': 2, 'reason': 'interrupted'},
           'card_census_disabled': {'chapter': 9, 'reason': 'interrupted', 'streak': 2}}
    state = {'step': 0, 'phase': 'field', 'policy': mem, 'hanjuku': IDENTITY}
    _, out = decide(frame, state, run_identity=IDENTITY)
    policy = out['policy']
    assert policy['card_ledger_v'] == booking.CARD_LEDGER_VERSION == 3
    assert 'card_census_disabled' not in _flow(policy)
    assert 'card_census_abort_prev' not in _flow(policy)
    assert policy['card_stock'] == {'イッテツーン': 42}
    # Only the broken counters migrate: the same-month no-retry stays.
    assert _flow(policy)['card_census_abort']['month'] == '9-2'
    due = _flow(policy)['card_census_due']
    assert due['reason'] == 'ledger_migration'
    assert due['reasons'] == ['ledger_migration']

    state2 = {'step': 1, 'phase': 'field', 'policy': policy, 'hanjuku': IDENTITY}
    _, out2 = decide(frame, state2, run_identity=IDENTITY)
    assert _flow(out2['policy'])['card_census_due']['tick'] == due['tick']
    assert 'card_census_disabled' not in _flow(out2['policy'])


def test_a_disabled_policy_without_a_ledger_also_gets_the_one_retry():
    """The bug's title_or_intro clears left disabled without a card_stock."""
    frame = read_png(FIXTURES / 'g1075-ch4-snow-field.png')
    mem = {'chapter': 9, 'month': '9-2', 'tick': 100,
           'survey_run_identity': IDENTITY,
           'card_ledger_v': 2,
           'card_census_disabled': {'chapter': 9, 'reason': 'interrupted', 'streak': 2}}
    state = {'step': 0, 'phase': 'field', 'policy': mem, 'hanjuku': IDENTITY}
    _, out = decide(frame, state, run_identity=IDENTITY)
    policy = out['policy']
    assert 'card_census_disabled' not in _flow(policy)
    assert 'card_stock' not in policy
    assert _flow(policy)['card_census_due']['reason'] == 'ledger_migration'


def test_title_or_intro_darkness_leaves_the_ledger_alone(monkeypatch):
    """title_or_intro is dark > .55 (battle fades, Y jumps); not a game over."""
    mem = fields()
    clear = Screen(lines=[], hand=None, text='', kind='unknown')
    _, out = decided(monkeypatch, clear, mem, phase='title_or_intro', previous='field')
    assert out['policy']['card_stock'] == {'イッテツーン': 42}
    assert _flow(out['policy'])['card_census_due']['reason'] == 'chapter_start'
    assert out['policy']['title_episode'] is True


def test_a_strict_title_after_a_dark_fade_clears_and_books_game_over(monkeypatch):
    mem = fields()
    clear = Screen(lines=[], hand=None, text='', kind='unknown')
    _, out = decided(monkeypatch, clear, mem, phase='title_or_intro', previous='field')
    assert out['policy']['card_stock'] == {'イッテツーン': 42}
    _, out2 = decided(monkeypatch, clear, out['policy'],
                      phase='title', previous='title_or_intro')
    assert 'card_stock' not in out2['policy']
    assert _flow(out2['policy'])['card_census_due']['reason'] == 'game_over'
    assert out2['policy']['title_episode'] is True


def test_a_save_load_is_the_second_game_over_signal():
    """resume_from_save: clear the ledger where that decision is recorded."""
    frame = read_png(FIXTURES / 'g1190-load-screen.png')
    mem = {'chapter': 9, 'month': '9-1', 'tick': 100,
           'survey_run_identity': IDENTITY,
           'card_stock': {'イッテツーン': 42},
           'card_ledger_v': booking.CARD_LEDGER_VERSION,
           'title_episode': True,
           'card_census': {'stage': 'menu', 'observations': 1, 'pages': [], 'rows': [],
                           'yields': 0}}
    state = {'step': 1, 'phase': 'field', 'policy': mem, 'hanjuku': IDENTITY}
    actions, out = decide(frame, state, run_identity=IDENTITY)
    assert actions == [O.pad('a')]
    decisions = [r.get('decision') for r in out['_records']]
    assert 'load_screen_confirm' in decisions
    assert 'resume_from_save' in decisions
    assert 'card_stock' not in out['policy']
    assert 'card_census' not in _flow(out['policy'])
    assert _flow(out['policy'])['card_census_due']['reason'] == 'game_over'


def test_an_unknown_priority_kind_books_the_full_read():
    from docich.hanjuku.strategy import bargains
    mem = {'chapter': 9, 'month': '9-2', 'card_stock': {'ノリウツール': 5}}
    bargains._rearm_observation(mem, ['エンジェリン'])
    assert booking.due(mem)['reason'] == 'unknown_priority_stock'


def test_a_chapter_disabled_read_is_rearmed_once_per_month():
    """Unknown priority stock must not disable the read for the whole chapter."""
    mem = {'chapter': 9, 'month': '9-2',
           'card_census_disabled': {'chapter': 9, 'reason': 'observation_limit',
                                    'streak': 2}}
    booking.demand(mem, 'unknown_priority_stock')
    assert 'card_census_disabled' not in _flow(mem)
    assert _flow(mem)['card_census_rearm'] == '9-2'
    assert booking.due(mem)['reason'] == 'unknown_priority_stock'
    rearm = [r for r in mem['_records'] if r['decision'] == 'card_census_rearmed']
    assert len(rearm) == 1 and rearm[0]['observed_metric']['reason'] == 'unknown_priority_stock'
    # The same month still refuses a second re-arm (the read's own bounds and
    # the same-month no-retry stay in charge).
    _flow(mem)['card_census_disabled'] = {'chapter': 9, 'reason': 'observation_limit', 'streak': 2}
    booking.demand(mem, 'unknown_priority_stock')
    assert _flow(mem)['card_census_disabled']['reason'] == 'observation_limit'
    assert len([r for r in mem['_records']
                if r['decision'] == 'card_census_rearmed']) == 1
    # The next measured month may re-arm once again.
    mem['month'] = '9-3'
    booking.demand(mem, 'unknown_priority_stock')
    assert 'card_census_disabled' not in _flow(mem)
    assert _flow(mem)['card_census_rearm'] == '9-3'


def test_a_cancelled_sortie_books_a_read_for_its_priority_cards():
    from docich.hanjuku.strategy import bargains
    mem = {'chapter': 9, 'month': '9-2', 'card_stock': {'イッテツーン': 40},
           'picked': ['イッテツーン', 'イッテツーン']}
    assert bargains.forget_picked(mem) == 1
    assert 'イッテツーン' not in mem['card_stock']
    assert booking.due(mem)['reason'] == 'forget_picked'
