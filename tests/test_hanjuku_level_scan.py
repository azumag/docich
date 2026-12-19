from docich.hanjuku.state.regions import flow as _state_flow
"""Issue #3011: the monthly visit reads the country-status 半熟レベル page."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import hanjuku_policy as p
from docich.hanjuku_pixels import read_png
from docich.hanjuku_screen import parse
from docich.hanjuku.flows import house
from docich.hanjuku.flows import month as month_flow
from test_hanjuku_chart_bot import Canvas, month_canvas


def _main_on(label, month=7):
    """Main menu rows as _survey_main draws them, hand on the named row."""
    c = Canvas()
    c.text(56, 7, f'1わ1ねん{month}のつき250G')
    c.text(48, 47, 'しょうぐん')
    c.text(48, 63, 'ステータス')
    c.text(144, 63, 'システム')
    y = {'しょうぐん': 41, 'ステータス': 57, 'システム': 57}[label]
    x = {'しょうぐん': 26, 'ステータス': 26, 'システム': 122}[label]
    c.hand(x, y)
    return c.frame()


def _country_page1(month=7, soldiers=None, generals=10, income=300):
    c = Canvas()
    c.text(56, 7, f'1わ1ねん{month}のつき250G')
    c.text(24, 39, 'わがくにの じょうたい')
    c.text(24, 71, f'しゅうにゅう {income}G')
    c.text(24, 87, 'そうちんぎん 150G')
    c.text(24, 103, f'しょうぐんにんすう {generals}にん')
    if soldiers is not None:
        c.text(24, 119, f'へいしすう {soldiers}にん')
    return c.frame()


def _country_page2(level=13, value=2350, needed=2800, month=7):
    c = Canvas()
    c.text(56, 7, f'1わ1ねん{month}のつき250G')
    c.text(24, 39, 'わがくにの じょうたい')
    c.text(24, 71, 'たまごのかず 8こ')
    c.text(24, 87, f'はんじゅくレベル {level}')
    c.text(24, 103, f'はんじゅくち {value}')
    c.text(24, 119, f'つぎのレベル {needed}')
    return c.frame()


def _month_memory():
    return {'chapter': 1, 'month': '1-7', 'tick': 500, '_records': []}


def test_country_status_reader_finds_level_value_and_next():
    from docich.hanjuku.flows.house import _country_status_level
    read = _country_status_level(parse(_country_page2()))
    assert read == {'level': 13, 'value': 2350, 'needed': 2800}
    # Page 1 and the あ・た・し♥ wording never pass the level-page marker.
    assert _country_status_level(parse(_country_page1())) is None
    c = Canvas()
    c.text(24, 151, 'はんじゅくちも こころもち すってきに')
    assert _country_status_level(parse(c.frame())) is None


def test_await_level_scan_bounds():
    mem = _month_memory()
    shop = {'key': '1-7'}
    for expected in (1, 2, 3, 4):
        assert month_flow._await_level_scan(mem, shop) is True
        assert shop['level_scan_wait'] == expected
    assert month_flow._await_level_scan(mem, shop) is False
    shop['level_scan_wait'] = 0
    mem['hanjuku_level_seen'] = {'scope': [1, '1-7']}
    assert month_flow._await_level_scan(mem, shop) is False
    mem.pop('hanjuku_level_seen')
    mem['recruit_month_scan_attempts'] = {'scope': [1, '1-7'], 'count': 1}
    assert month_flow._await_level_scan(mem, shop) is True   # budget remains
    mem['recruit_month_scan_attempts']['count'] = 2
    assert month_flow._await_level_scan(mem, shop) is False


def _after_recruit_memory(recruit):
    mem = _month_memory()
    mem.update(shop={'key': '1-7', 'level_scan_wait': 1, 'recruit': recruit},
               month_roster_scan={'scope': [1, '1-7'], 'tick': 400},
               recruit_month_scan_attempts={'scope': [1, '1-7'], 'count': 1},
               recruit_roster={'chapter': 1, 'month': '1-7', 'tick': 400,
                               'names': ['どうし'], 'wages': {}, 'complete': True})
    return mem


def test_finished_recruit_does_not_block_the_country_status_visit():
    # g1133 49-9: the month's roster scan and recruit were done, and the
    # recruit gate held every observation, so 現在収入/総賃金 stayed at 49-6.
    mem = _after_recruit_memory('done')
    menu = month_canvas(250, on='メインメニュー', month=7)
    assert house.step(parse(menu), mem, menu) == [p.pad('a')]
    assert _state_flow(mem)['house']['level_only'] is True
    main = _main_on('ステータス')
    assert house.step(parse(main), mem, main) == [p.pad('a')]
    page1 = _country_page1()
    assert house.step(parse(page1), mem, page1) == []
    assert house.step(parse(page1), mem, page1) == [p.pad('a')]
    assert mem['country_income'] == {'scope': [1, '1-7'], 'tick': 500, 'income': 300}
    assert mem['country_wages'] == {'scope': [1, '1-7'], 'tick': 500, 'wages': 150}


def test_an_open_recruit_still_keeps_the_status_visit_waiting():
    mem = _after_recruit_memory('opened')
    menu = month_canvas(250, on='メインメニュー', month=7)
    assert house.step(parse(menu), mem, menu) is None
    assert _state_flow(mem).get('house') is None


def test_level_trigger_visits_status_and_skips_the_roster():
    mem = _month_memory()
    mem.update(shop={'key': '1-7', 'level_scan_wait': 1},
               roster_survey_scope=[1, '1-7'],
               recruit_roster={'chapter': 1, 'month': '1-7', 'tick': 1,
                               'names': ['どうし'], 'wages': {}, 'complete': True})
    menu = month_canvas(250, on='メインメニュー', month=7)
    assert house.step(parse(menu), mem, menu) == [p.pad('a')]
    assert _state_flow(mem)['house']['month_scan'] is True
    assert _state_flow(mem)['house']['level_only'] is True
    main = _main_on('しょうぐん')
    assert house.step(parse(main), mem, main) == [p.pad('down'), {'type': 'wait', 'ms': 40}, p.pad('a')]
    main = _main_on('ステータス')
    assert house.step(parse(main), mem, main) == []
    assert _state_flow(mem)['house']['phase'] == 'level_status'
    page1 = _country_page1()
    assert house.step(parse(page1), mem, page1) == []
    assert house.step(parse(page1), mem, page1) == [p.pad('a')]
    # Page 1 carries the country's total income and total wages; keep both as
    # the last observations shown as 現在収入 / 総賃金 on the status card.
    assert mem['country_income'] == {'scope': [1, '1-7'], 'tick': 500, 'income': 300}
    assert mem['country_wages'] == {'scope': [1, '1-7'], 'tick': 500, 'wages': 150}
    page2 = _country_page2(level=14, value=2800, needed=3400)
    assert house.step(parse(page2), mem, page2) == [p.pad('b')]
    assert mem['hanjuku_level'] == 14
    assert mem['hanjuku_value'] == 2800
    assert mem['hanjuku_level_seen']['scope'] == [1, '1-7']
    record = mem['_records'][-1]
    assert record['decision'] == 'house_hanjuku_level_observed'
    assert record['observed_metric']['level'] == 14
    main = _main_on('しょうぐん')
    assert house.step(parse(main), mem, main) == []   # leave_status → open_roster
    assert _state_flow(mem)['house']['phase'] == 'open_roster'
    assert house.step(parse(main), mem, main) == [p.pad('b')]
    assert _state_flow(mem)['house']['phase'] == 'leave_roster'
    menu = month_canvas(250, on='メインメニュー', month=7)
    assert house.step(parse(menu), mem, menu) == []
    assert 'house' not in mem
    # The level-only visit never touched the existing roster receipt.
    assert mem['recruit_roster']['names'] == ['どうし']
    assert mem['recruit_roster']['complete'] is True


def test_month_command_reads_headcount_without_opening_general_list():
    mem = _month_memory()
    mem['shop'] = {'key': '1-7'}
    menu = month_canvas(250, on='メインメニュー', month=7)
    assert house.step(parse(menu), mem, menu) == [p.pad('a')]
    assert _state_flow(mem)['house']['level_only'] is True
    main = _main_on('しょうぐん')
    assert house.step(parse(main), mem, main) == [p.pad('down'), {'type': 'wait', 'ms': 40}, p.pad('a')]
    main = _main_on('ステータス')
    assert house.step(parse(main), mem, main) == []
    page1 = _country_page1(soldiers=70)
    assert house.step(parse(page1), mem, page1) == []
    assert house.step(parse(page1), mem, page1) == [p.pad('a')]
    assert mem['country_general_count']['count'] == 10
    assert mem['country_general_count']['scope'] == [1, '1-7']
    assert 'recruit_roster' not in mem
    assert house.step(parse(_country_page2()), mem, _country_page2()) == [p.pad('b')]
    assert house.step(parse(main), mem, main) == []
    assert house.step(parse(main), mem, main) == [p.pad('b')]
    assert house.step(parse(menu), mem, menu) == []
    assert 'house' not in mem
    assert house.step(parse(menu), mem, menu) is None


def test_country_status_count_is_scoped_and_suffices_for_recruitment():
    from docich.hanjuku.strategy.economy import _recruit_shortage, _recruit_sufficient
    mem = _month_memory()
    mem.update(garrison={'アルマムーン': ['どうし']},
               country_general_count={'scope': [1, '1-7'], 'identity': None,
                                      'tick': 500, 'count': 2, 'joined': []})
    shortage = _recruit_shortage(mem)
    assert shortage['count_lower_bound'] == 2
    assert shortage['available_observed'] == []
    assert not _recruit_sufficient(mem)
    mem['country_general_count']['count'] = 10
    assert _recruit_sufficient(mem)
    mem['month'] = '1-8'
    assert not _recruit_sufficient(mem)


def test_unreadable_level_page_gives_up_bounded():
    mem = _month_memory()
    state = {'phase': 'level_status', 'chapter': 1, 'roster_month': '1-7',
             'month_scan': True, 'age': 0, 'total': 0, 'seen': [], 'pending': [],
             'level_only': True, 'level_checked': True}
    _state_flow(mem)['house'] = state
    blank = Canvas().frame()
    for _ in range(house.LEVEL_STATUS_WAIT - 1):
        assert house.step(parse(blank), mem, blank) == []
    assert house.step(parse(blank), mem, blank) == [p.pad('b')]
    assert _state_flow(mem)['house']['phase'] == 'leave_status'
    assert any(r['decision'] == 'house_hanjuku_level_unread' for r in mem['_records'])


FIXTURES = Path(__file__).parent / 'fixtures/hanjuku'


def _level_state():
    return {'phase': 'level_status', 'chapter': 1, 'roster_month': '1-7',
            'month_scan': True, 'age': 0, 'total': 0, 'seen': [], 'pending': [],
            'level_only': True, 'level_checked': True}


def test_country_status_soldier_count_is_observed_not_assumed():
    mem = _month_memory()
    _state_flow(mem)['house'] = _level_state()
    page1 = _country_page1(soldiers=70)
    assert house.step(parse(page1), mem, page1) == []
    assert house.step(parse(page1), mem, page1) == [p.pad('a')]
    assert mem['country_general_count']['count'] == 10
    assert mem['country_soldier_count']['count'] == 70
    # A later unread count does not overwrite the last actual observation
    # and is never treated as zero.
    page1_unread = _country_page1()
    assert house.step(parse(page1_unread), mem, page1_unread) == []
    assert house.step(parse(page1_unread), mem, page1_unread) == [p.pad('a')]
    assert mem['country_soldier_count']['count'] == 70


def test_the_status_row_is_pressed_again_once_its_help_line_shows():
    """g1097 2026-11-02: seven months, seven unread pages, on this real screen."""
    mem = _month_memory()
    _state_flow(mem)['house'] = _level_state()
    intro = read_png(FIXTURES / 'g1097-main-menu-intro.png').resized()
    help_line = read_png(FIXTURES / 'g1097-main-menu-status-help.png').resized()
    for _ in range(house.LEVEL_REPRESS_EVERY - 1):
        assert house.step(parse(help_line), mem, help_line) == []
    assert house.step(parse(intro), mem, intro) == []
    _state_flow(mem)['house'] = _level_state()
    for _ in range(house.LEVEL_REPRESS_EVERY - 1):
        assert house.step(parse(help_line), mem, help_line) == []
    assert house.step(parse(help_line), mem, help_line) == [p.pad('a')]


def test_two_unread_months_stop_the_monthly_visit_for_the_chapter():
    mem = _month_memory()
    blank = Canvas().frame()
    for month in range(house.LEVEL_UNREAD_LIMIT):
        assert house._level_due(mem)
        _state_flow(mem)['house'] = _level_state()
        for _ in range(house.LEVEL_STATUS_WAIT):
            house.step(parse(blank), mem, blank)
    assert mem['hanjuku_level_unread'] == {'chapter': 1, 'count': house.LEVEL_UNREAD_LIMIT}
    assert not house._level_due(mem)
    mem['chapter'] = 2
    assert house._level_due(mem)


def test_a_read_level_clears_the_unread_count():
    mem = _month_memory()
    mem['hanjuku_level_unread'] = {'chapter': 1, 'count': 1}
    _state_flow(mem)['house'] = _level_state()
    page2 = _country_page2(level=14, value=2800, needed=3400)
    assert house.step(parse(page2), mem, page2) == [p.pad('b')]
    assert 'hanjuku_level_unread' not in mem


def test_the_visit_reopens_status_when_the_level_read_left_the_count_unread():
    """The level page read must not leave the month's general count behind.

    A visit that lands on the level page (or whose page-1 count row went
    unread) has 半熟レベル/半熟値 but still no 将軍数. The same bounded
    visit re-opens ステータス once so page 1's headcount is read with it.
    """
    mem = _month_memory()
    _state_flow(mem)['house'] = _level_state()
    page2 = _country_page2(level=14, value=2800, needed=3400)
    assert house.step(parse(page2), mem, page2) == [p.pad('b')]
    assert mem['hanjuku_level'] == 14
    main = _main_on('ステータス')
    assert house.step(parse(main), mem, main) == []   # leave_status → open_roster
    assert _state_flow(mem)['house']['phase'] == 'open_roster'
    # Count still unread → the visit re-opens ステータス instead of leaving.
    general = _main_on('しょうぐん')
    assert house.step(parse(general), mem, general) == [p.pad('down'), {'type': 'wait', 'ms': 40}, p.pad('a')]
    assert _state_flow(mem)['house']['phase'] == 'level_status'
    assert _state_flow(mem)['house']['count_retry'] == 1
    assert house.step(parse(main), mem, main) == []
    page1 = _country_page1(soldiers=70)
    assert house.step(parse(page1), mem, page1) == []
    assert house.step(parse(page1), mem, page1) == [p.pad('a')]
    assert mem['country_general_count']['count'] == 10
    assert house.step(parse(page2), mem, page2) == [p.pad('b')]
    assert house.step(parse(main), mem, main) == []   # leave_status → open_roster
    # Count now current: the visit leaves normally, no third open.
    assert house.step(parse(main), mem, main) == [p.pad('b')]
    assert _state_flow(mem)['house']['phase'] == 'leave_roster'


def _measured_level_baseline(mem):
    _state_flow(mem)['house'] = _level_state()
    page1 = _country_page1()
    assert house.step(parse(page1), mem, page1) == []
    assert house.step(parse(page1), mem, page1) == [p.pad('a')]
    page2 = _country_page2(level=14, value=2800, needed=3400)
    assert house.step(parse(page2), mem, page2) == [p.pad('b')]
    assert mem['hanjuku_level_seen']['baseline']['income'] == 300


def test_an_unchanged_month_reuses_the_level_scan_after_page_one():
    mem = _month_memory()
    _measured_level_baseline(mem)
    mem['month'] = '1-8'
    mem['tick'] += 100
    mem['country_income'] = {'scope': [1, '1-7'], 'tick': 500, 'income': 300}
    _state_flow(mem)['house'] = _level_state()
    page1 = _country_page1(month=8)

    assert house.step(parse(page1), mem, page1) == []
    assert house.step(parse(page1), mem, page1) == [p.pad('b')]
    assert mem['hanjuku_level_seen']['scope'] == [1, '1-8']
    assert mem['hanjuku_level_seen']['reused'] is True
    assert mem['hanjuku_level'] == 14       # unchanged input reuses the measured level
    assert _state_flow(mem)['house']['phase'] == 'leave_status'
    assert any(r['decision'] == 'house_hanjuku_level_scan_reused' for r in mem['_records'])


def test_income_castle_or_construction_change_reopens_level_page_two():
    cases = (
        (lambda mem: None, 301),                                      # 収入変化
        (lambda mem: mem.update(captured=['アルマムーン', 'キカンドン']), 300),  # 城の増減
        (lambda mem: mem.setdefault('world', {}).setdefault('chikujou_verified', []).append('アルマムーン'), 300))
    for mutate, income in cases:
        mem = _month_memory()
        _measured_level_baseline(mem)
        mem['month'] = '1-8'
        mem['tick'] += 100
        mutate(mem)
        _state_flow(mem)['house'] = _level_state()
        page1 = _country_page1(month=8, income=income)

        assert house.step(parse(page1), mem, page1) == []
        assert house.step(parse(page1), mem, page1) == [p.pad('a')]
        assert not mem['hanjuku_level_seen'].get('reused')


def test_the_count_reopen_is_bounded_when_page_one_keeps_missing():
    """A level page that never yields the count does not re-open forever."""
    mem = _month_memory()
    _state_flow(mem)['house'] = _level_state()
    page2 = _country_page2(level=14, value=2800, needed=3400)
    assert house.step(parse(page2), mem, page2) == [p.pad('b')]
    main = _main_on('ステータス')
    assert house.step(parse(main), mem, main) == []
    assert house.step(parse(main), mem, main) == [p.pad('a')]   # one re-open
    # The re-opened visit sees the level page again without the count read;
    # the bounded retry is spent, so this time the visit leaves.
    assert house.step(parse(page2), mem, page2) == [p.pad('b')]
    assert house.step(parse(main), mem, main) == []
    assert house.step(parse(main), mem, main) == [p.pad('b')]
    assert _state_flow(mem)['house']['phase'] == 'leave_roster'



def test_month_rollover_releases_the_previous_month_roster_visit():
    """g1107 46-8->46-9: the old house close step owned the month menu with no
    input until screen_stalled. A month change must return the screen."""
    mem = _month_memory()
    mem['month'] = '1-8'
    _state_flow(mem)['house'] = {'phase': 'close', 'chapter': 1, 'roster_month': '1-7',
                    'month_scan': False, 'age': 0, 'total': 0,
                    'seen': [], 'pending': []}
    menu = month_canvas(250, on='メインメニュー', month=8)
    assert house.step(parse(menu), mem, menu) is None
    assert 'house' not in mem
    assert any(r.get('decision') == 'house_month_changed' for r in mem.get('_records') or [])
