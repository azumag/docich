"""A camped general on chapter 9 is re-sent at the moving boss, never recalled
home (owner 2026-11-09). The tent menu's いどう route is unmeasured in the real
game; these tests pin the flow's behaviour on synthetic screens only.
"""
import pytest

from docich import hanjuku_chart as chart
from docich.hanjuku.flows import map as flow_map
from docich.hanjuku.flows import post_month_status as pms
from docich.hanjuku.flows import recall
from docich.hanjuku.os_layer import navigation
from docich.hanjuku.os_layer.commands import pad
from docich.hanjuku.os_layer.screen import Frame, Screen
from docich.hanjuku.state.regions import flow as _flow
from test_hanjuku_chart_bot import camp_menu

BOSS = chart.boss_castle(9)
BOSS_CELL = (500, 300)
FRAME = Frame(256, 224, b'\x00' * (256 * 224 * 3))


@pytest.fixture(autouse=True)
def boss_cell():
    chart.set_boss_cell(9, BOSS_CELL)
    yield
    chart.set_boss_cell(9, None)


ROAD = chart.corridor(9)


def mem9(owned=len(ROAD), **extra):
    """Chapter 9 with the first ``owned`` road castles ours (default: all, the boss phase)."""
    return {'chapter': 9, 'tick': 100, '_records': [],
            'captured': list(ROAD[1:owned]), **extra}


def field(cursor=(60, 60)):
    return Screen(lines=[], hand=None, text='', kind='map', cursor=cursor)


def events(mem):
    return [r['decision'] for r in mem['_records']]


def test_the_goal_exists_only_with_a_fresh_skull_cell_on_chapter_nine():
    assert recall.boss_redirect_goal(mem9()) == BOSS
    chart.set_boss_cell(9, None)
    assert recall.boss_redirect_goal(mem9()) is None
    chart.set_boss_cell(9, BOSS_CELL)
    assert recall.boss_redirect_goal({'chapter': 5}) is None


def test_before_the_boss_phase_a_camp_is_recalled_home_as_usual():
    # Five road castles ours: a camp is a straggler (a lost battle's retreat), not
    # an army that missed the boss. Even a skull cell must not turn it into one.
    for cell in (None, BOSS_CELL):
        chart.set_boss_cell(9, cell)
        mem = mem9(owned=5)
        assert recall.boss_redirect_goal(mem) is None and not recall.camp_stays(mem)
        recall._camp_recall_step(field(), mem, FRAME, observed_camps=[{'target': [60, 60]}])
        state = _flow(mem)['recall']
        assert not state.get('boss') and 'goal' not in state and state['stage'] in ('to_camp', 'menu')
    assert pms._tasks({'ヘラ': {'location': 'camp'}}, ['ヘラ'],
                      camp_stays=pms._camp_stays(mem9(owned=5))) == [{'kind': 'recall', 'name': 'ヘラ'}]


def test_a_camp_returns_to_a_nearby_own_castle_not_the_boss():
    # Owner verification 2026-11-16: a direct camp-to-イデ！ いどう never moved
    # the unit (the camp reappeared every month). The field camp returns to a
    # nearby own castle; the castle-to-castle forward moves gather the army.
    mem = mem9()
    camps = [{'target': [60, 60]}]
    recall._camp_recall_step(field(), mem, FRAME, observed_camps=camps)
    state = _flow(mem)['recall']
    assert 'gather' not in state and not state.get('boss')
    record = next(r for r in mem['_records'] if r['decision'] == 'camp_found')
    assert 'gather_castle' not in (record.get('observed_metric') or {})


def test_a_camp_recall_does_not_require_a_boss_cell():
    chart.set_boss_cell(9, None)
    mem = mem9()
    recall._camp_recall_step(field(), mem, FRAME, observed_camps=[{'target': [60, 60]}])
    state = _flow(mem)['recall']
    assert state is not None and 'gather' not in state


def test_other_chapters_still_recall_camps_home():
    mem = {'chapter': 5, 'tick': 100, '_records': []}
    recall._camp_recall_step(field(), mem, FRAME, observed_camps=[{'target': [60, 60]}])
    state = _flow(mem)['recall']
    assert not state.get('boss') and 'goal' not in state


def confirm_ups(count):
    actions = []
    for _ in range(count):
        actions += [pad('up'), {'type': 'wait', 'ms': 40}]
    return actions + [pad('a')]


def test_the_tent_menu_cursor_goes_to_idou_not_kikan():
    mem = mem9(recall={'stage': 'menu', 'steps': 0, 'boss': True, 'goal': BOSS})
    assert recall._camp_recall_step(camp_menu(3), mem, None) == confirm_ups(3)
    assert _flow(mem)['recall']['stage'] == 'dest'
    mem = mem9(recall={'stage': 'menu', 'steps': 0, 'boss': True, 'goal': BOSS})
    assert recall._camp_recall_step(camp_menu(0), mem, None) == [pad('a')]
    assert _flow(mem)['recall']['stage'] == 'dest'


def test_the_ordinary_recall_uses_idou_without_a_visible_target():
    # docich#5105 (owner 2026-11-19: きかん禁止・いどう→Y): an ordinary recall
    # with no move_visible confirms いどう like every other route — the dest
    # stage hands the field cursor to the whole-map Y route instead of the
    # retired きかん picker.
    mem = {'chapter': 2, 'tick': 100, '_records': [], 'recall': {'stage': 'menu', 'steps': 0}}
    assert recall._camp_recall_step(camp_menu(0), mem, None) == [pad('a')]
    assert _flow(mem)['recall']['stage'] == 'dest'


def target_screen(marker=(70, 70)):
    s = Screen(lines=[], hand=None, text='', kind='map_target', cursor=marker)
    s.marker = marker
    return s


def dest_mem(**extra):
    return mem9(recall={'stage': 'dest', 'steps': 0, 'boss': True, 'goal': BOSS, 'target': [60, 60]}, **extra)


def test_the_marker_is_aimed_at_the_boss_by_a_y_jump():
    mem = dest_mem()
    actions = recall._camp_recall_step(target_screen(), mem, FRAME)
    assert actions == [pad('y')]
    assert mem['y_jump']['goal'] == BOSS and mem['y_jump']['step'] == 'RECALL'


def test_an_active_jump_is_not_reopened_while_the_picker_is_still_visible():
    mem = dest_mem()
    assert recall._camp_recall_step(target_screen(), mem, FRAME) == [pad('y')]
    assert mem['y_jumps']['RECALL:target'] == 1
    for tick in (101, 102, 103):
        mem['tick'] = tick
        assert recall._camp_recall_step(target_screen(), mem, FRAME) == []
        assert mem['y_jumps']['RECALL:target'] == 1
        assert mem['y_jump']['goal'] == BOSS
    opens = [r for r in mem['_records'] if r['decision'] == 'y_jump_open']
    assert len(opens) == 1
    assert 'camp_boss_redirect_aborted' not in events(mem)


def test_a_jump_that_never_opens_is_closed_once_before_one_retry():
    mem = dest_mem()
    assert recall._camp_recall_step(target_screen(), mem, FRAME) == [pad('y')]
    mem['tick'] = 100 + navigation.Y_JUMP_OPEN_GRACE
    assert recall._camp_recall_step(target_screen(), mem, FRAME) == []
    assert 'y_jump' not in mem
    assert mem['y_jumps']['RECALL:target'] == 1
    closed = mem['_records'][-1]
    assert closed['decision'] == 'y_jump_failed'
    assert closed['resulting_event'] == 'view_closed'
    assert 'camp_boss_redirect_aborted' not in events(mem)
    mem['tick'] += 1
    assert recall._camp_recall_step(target_screen(), mem, FRAME) == [pad('y')]
    assert mem['y_jumps']['RECALL:target'] == 2
    assert len([r for r in mem['_records'] if r['decision'] == 'y_jump_open']) == 2


def test_a_long_interrupted_opening_is_dropped_without_a_completed_failure():
    mem = dest_mem()
    assert recall._camp_recall_step(target_screen(), mem, FRAME) == [pad('y')]
    mem['tick'] = 100 + navigation.Y_JUMP_INTERRUPTED_TICKS
    assert recall._camp_recall_step(target_screen(), mem, FRAME) == []
    assert 'y_jump' not in mem
    assert mem['y_jumps']['RECALL:target'] == 1
    assert mem['_records'][-1]['decision'] == 'y_jump_interrupted'
    assert 'y_jump_failed' not in events(mem)
    assert 'camp_boss_redirect_aborted' not in events(mem)


def test_after_the_jump_the_boss_target_is_confirmed_and_never_an_own_roof():
    mem = dest_mem(y_jumped={'RECALL': BOSS})
    actions = recall._camp_recall_step(target_screen(), mem, FRAME)
    assert actions == [pad('a')]
    state = _flow(mem)['recall']
    assert state['stage'] == 'await_dispatch' and state['goal'] == BOSS


def test_a_jump_that_keeps_failing_gives_up_and_leaves_the_camp_alone():
    mem = dest_mem(y_jumps={'RECALL:target': recall.BOSS_JUMP_LIMIT})
    state = _flow(mem)['recall']
    state.update(camp_world=[500, 500], general='アテナ')
    actions = recall._camp_recall_step(target_screen(), mem, FRAME)
    assert actions == [pad('b')]
    assert _flow(mem).get('recall') is None and 'camp_boss_redirect_aborted' in events(mem)
    record = next(r for r in mem['_records'] if r['decision'] == 'camp_boss_redirect_aborted')
    metric = record['observed_metric']
    assert metric['stage'] == 'dest' and metric['steps'] == 1
    assert metric['castle'] == BOSS and metric['goal'] == BOSS
    assert metric['target_cell'] == [70, 70]
    assert metric['camp_world'] == [500, 500]
    assert metric['boss_cell'] == list(BOSS_CELL)
    assert metric['general'] == 'アテナ'
    assert metric['screen_kind'] == 'map_target'
    assert metric['y_jump']['attempt'] == recall.BOSS_JUMP_LIMIT
    assert metric['y_jump']['active'] is False
    assert {'seen', 'moves', 'wait'} <= set(metric['y_jump'])


def test_a_boss_cell_that_ages_out_mid_redirect_is_never_confirmed():
    chart.set_boss_cell(9, None)
    mem = dest_mem(y_jumped={'RECALL': BOSS})
    for _ in range(2):
        assert recall._camp_recall_step(target_screen(), mem, FRAME) == []
    assert recall._camp_recall_step(target_screen(), mem, FRAME) == [pad('b')]
    assert 'camp_boss_redirect_aborted' in events(mem)


def test_a_whole_island_picker_aborts_instead_of_sending_the_unit_home():
    mem = dest_mem()
    actions = flow_map.world_map_step(Screen(lines=[], hand=None, text='', kind='world_map'), mem, FRAME)
    assert actions == [pad('b')]
    assert _flow(mem).get('recall') is None
    record = [r for r in mem['_records'] if r['decision'] == 'camp_boss_redirect_aborted'][0]
    assert record['resulting_event'] == 'boss_picker_is_world_map'


def test_the_memless_monthly_pass_keeps_the_old_conservative_camp_skip():
    statuses = {'ヘラ': {'location': 'camp'}}
    # The mem-less pure fixture keeps the historical conservative shape; the
    # live caller always passes mem and uses the wave-aware cases below.
    assert pms._tasks(statuses, ['ヘラ'], camp_stays=True) == []
    assert pms._tasks(statuses, ['ヘラ']) == [{'kind': 'recall', 'name': 'ヘラ'}]
    assert pms._camp_stays(mem9()) and not pms._camp_stays(mem9(owned=5)) and not pms._camp_stays({'chapter': 3})


def test_the_monthly_pass_recalls_a_camper_when_no_boss_wave_is_live():
    # docich#7281-7286: the live boss-phase month had no wave entry at all, so
    # blanket camp_stays left six usable generals out of the army for months.
    mem = mem9(world={'garrison': {'イデ！': ['ゼウス', 'カシス']}})
    statuses = {'ヘラ': {'location': 'camp', 'hp': 40, 'max_hp': 40, 'broken': False}}
    assert pms._tasks(statuses, ['ヘラ'], camp_stays=True, mem=mem) == [
        {'kind': 'recall', 'name': 'ヘラ'}]


def test_the_monthly_pass_keeps_only_a_fit_live_wave_camper():
    statuses = {'ヘラ': {'location': 'camp', 'hp': 40, 'max_hp': 40, 'broken': False}}
    base = {'boss_wave_generals': {'ヘラ': {'step': 'A', 'launched': 1}},
            'world': {'garrison': {'イデ！': ['ゼウス', 'カシス']}}}
    assert pms._tasks(statuses, ['ヘラ'], camp_stays=True, mem=mem9(**base)) == []

    # Another live wave does not make an unlisted camper part of it.
    mem = mem9(**{**base, 'boss_wave_generals': {'カシス': {'step': 'A', 'launched': 1}}})
    assert pms._tasks(statuses, ['ヘラ'], camp_stays=True, mem=mem) == [
        {'kind': 'recall', 'name': 'ヘラ'}]

    # A broken or half-HP wave camper cannot fight and returns for repair/regrouping.
    for row in ({'broken': True}, {'hp': 20, 'max_hp': 40}):
        hurt = {'ヘラ': {'location': 'camp', 'hp': 40, 'max_hp': 40, 'broken': False, **row}}
        assert pms._tasks(hurt, ['ヘラ'], camp_stays=True, mem=mem9(**base)) == [
            {'kind': 'recall', 'name': 'ヘラ'}]


def test_the_monthly_pass_recalls_a_camper_after_the_wave_is_stale():
    mem = mem9(tick=30000,
               boss_wave_generals={'ヘラ': {'step': 'A', 'launched': 1}},
               world={'garrison': {'イデ！': ['ゼウス', 'カシス']}})
    statuses = {'ヘラ': {'location': 'camp', 'hp': 40, 'max_hp': 40, 'broken': False}}
    assert pms._tasks(statuses, ['ヘラ'], camp_stays=True, mem=mem) == [
        {'kind': 'recall', 'name': 'ヘラ'}]


def test_the_incident_cluster_shape_recalls_nonwave_camps_injured_first():
    """#7281-7286: one broken HP1 camper and five intact egg-holders."""
    rows = [
        ('アポロン', 1, 74, True), ('ソーピニヨン', 48, 48, False),
        ('どうし', 90, 90, False), ('デュオニソス', 54, 54, False),
        ('ブカティーニ', 42, 42, False), ('キッシュ', 26, 26, False)]
    statuses = {name: {'location': 'camp', 'hp': hp, 'max_hp': maximum,
                       'broken': broken}
                for name, hp, maximum, broken in rows}
    mem = mem9(world={'garrison': {'イデ！': ['ゼウス', 'カシス']}})
    tasks = pms._tasks(statuses, list(statuses), camp_stays=True, mem=mem)
    assert tasks == [{'kind': 'recall', 'name': name} for name, _hp, _max, _broken in rows]


def test_a_second_redirect_cannot_reuse_the_first_redirects_jump_receipt():
    mem = dest_mem(y_jumped={'RECALL': BOSS})
    assert recall._camp_recall_step(target_screen(), mem, FRAME) == [pad('a')]       # first redirect confirmed
    assert 'RECALL' not in (mem.get('y_jumped') or {})
    # The boss moved; a new camp is found and sent again.
    _flow(mem).pop('recall', None)
    recall._camp_recall_step(field(), mem, FRAME, observed_camps=[{'target': [80, 80]}])
    _flow(mem)['recall'].update(stage='dest', steps=0)
    actions = recall._camp_recall_step(target_screen(), mem, FRAME)
    assert actions                                     # it acts again; the old receipt never confirms
    assert 'RECALL' not in (mem.get('y_jumped') or {})


def test_an_aborted_redirect_also_forgets_its_receipt():
    mem = dest_mem(y_jumped={'RECALL': BOSS}, y_jumps={'RECALL:target': recall.BOSS_JUMP_LIMIT})
    chart.set_boss_cell(9, None)
    for _ in range(3):
        recall._camp_recall_step(target_screen(), mem, FRAME)
    assert 'RECALL' not in (mem.get('y_jumped') or {}) and 'RECALL:target' not in (mem.get('y_jumps') or {})


def test_an_existing_home_recall_keeps_its_home_destination():
    # A monthly-task recall that was already at the camp menu keeps the normal
    # home flow (the visible castle or the いどう→Y route); it is no longer
    # converted to a direct イデ！ いどう (which never moved the unit).
    # docich#5105: with no visible castle the menu target is still いどう —
    # the cursor confirms row 0 and 'dest' picks the Y route.
    mem = mem9(recall={'stage': 'menu', 'steps': 0, 'target': [80, 90]})
    assert recall._camp_recall_step(camp_menu(0), mem, FRAME) == [pad('a')]
    state = _flow(mem)['recall']
    assert 'gather' not in state and not state.get('boss')
    assert 'camp_gather_adopted' not in events(mem)


def test_an_existing_home_recall_without_a_boss_cell_keeps_home():
    chart.set_boss_cell(9, None)
    mem = mem9(recall={'stage': 'menu', 'steps': 0, 'target': [80, 90]})
    assert recall._camp_recall_step(camp_menu(0), mem, FRAME) == [pad('a')]
    state = _flow(mem)['recall']
    assert 'gather' not in state


def test_a_known_camp_world_is_revisited_in_the_boss_phase(monkeypatch):
    # g1190 94-xx: all 32 generals camped, no tent on screen, and the hunt only
    # waited. The camp world remembered from the last camp_found must steer the
    # cursor back so the tent can be re-detected.
    from docich.hanjuku.os_layer import navigation
    monkeypatch.setattr(recall, 'own_camps', lambda _frame: [])
    monkeypatch.setattr(navigation, 'nav_step', lambda *a, **k: 'left')
    mem = mem9()
    _flow(mem)['camp_last_world'] = [500, 500]
    assert recall._camp_recall_step(field(cursor=(60, 60)), mem, FRAME) == [pad('left')]
    assert 'camp_revisit' in events(mem)


def test_an_arrived_revisit_stops_steering(monkeypatch):
    from docich.hanjuku.os_layer import navigation
    monkeypatch.setattr(recall, 'own_camps', lambda _frame: [])
    monkeypatch.setattr(navigation, 'nav_step', lambda *a, **k: 'arrived')
    mem = mem9()
    _flow(mem)['camp_last_world'] = [500, 500]
    assert recall._camp_recall_step(field(cursor=(60, 60)), mem, FRAME) == []
    assert 'camp_last_world' not in _flow(mem)
    assert 'camp_revisit_arrived' in events(mem)
