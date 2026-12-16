"""v352: camps are left idle no longer, whichever way the game draws them.

g1097 2026-11-01 (chapter 4): キッシュ, ヴィーナス, ソーピニヨン, エピィ and ゼウス sat
camped for hours at full HP while a dome stayed in view of an idle bot. Live
frames, and the isolated probe of that run's start state ("probe" fixtures):

- g1097-status-holds-camp.png       19:36:01 キッシュ, キャンプしています
- g1097-status-inside-fort.png      19:35:55 ゼウス, キャンプのなかにいます
- g1097-fort-menu-over-dome.png     19:33:04 the stray 砦 menu, 101 frozen observations
- g1097-dome-beside-house.png       19:24:50 the dome that grew out of the lost tent
- g1097-probe-dome-under-cursor.png the cursor on a 砦, door (123, 89, 0)
- g1097-probe-fort-list.png         A on しゅつげき: ヴィーナス / エピィ
- g1097-probe-fort-status.png       A on a name: the status panel
- g1097-probe-status-marching.png   after the sortie: しんぐんちゅうです
"""
from pathlib import Path

import pytest

from docich import hanjuku_policy as p
from docich.hanjuku import orchestrator
from docich.hanjuku.flows import camp_recheck, house, recall
from docich.hanjuku.os_layer import phase, readers
from docich.hanjuku.os_layer.font import TextLine
from docich.hanjuku.os_layer.pixels import read_png
from docich.hanjuku.os_layer.readers import fort_list_open, is_camp_menu, is_fort_menu
from docich.hanjuku.os_layer.screen import own_camps, parse
from docich.hanjuku_screen import Screen
from docich.hanjuku.state.regions import flow as _flow, journal as _journal

FIXTURES = Path(__file__).resolve().parents[1] / 'tests' / 'fixtures' / 'hanjuku'
IDENTITY = {'game': 'hanjuku-hero', 'generation': 1097, 'runtime_id': 'g1097-4ddae5c8',
            'lease_id': 'lease'}
MAP = Screen([], None, '', kind='map', cursor=(132, 109))
TARGET = Screen([], None, '', kind='map_target', marker=(132, 109))
DOME = {'target': (131, 110), 'clipped': False, 'kind': 'dome'}

def _recall_owner(mem):
    return camp_recheck.active_owner_state(mem)




def load(name):
    return read_png(FIXTURES / name).resized()  # live screenshots are 299 wide; the bot reads 256


def screen(name):
    frame = load(name)
    return parse(frame, phase=phase.classify(frame))


def status_panel(general):
    name = tuple((16 + 8 * i, ch) for i, ch in enumerate(general))
    role = tuple((80 + 8 * i, ch) for i, ch in enumerate('しょうぐん'))
    hp = tuple((56 + 8 * i, ch) for i, ch in enumerate('82/82'))
    egg = tuple((16 + 8 * i, ch) for i, ch in enumerate('たまごなし'))
    return Screen([TextLine(31, name + role), TextLine(47, hp), TextLine(111, egg)],
                  None, 'しろのなかにいます', kind='text')


def memory(**extra):
    return {'chapter': 4, 'tick': 1000, '_records': [], '_run_identity': dict(IDENTITY), **extra}


def decisions(mem, name):
    return [r for r in mem['_records'] if r['decision'] == name]


@pytest.mark.parametrize('name,general', [('g1097-status-holds-camp.png', 'キッシュ'),
                                          ('g1097-status-inside-fort.png', 'ゼウス')])
def test_the_real_status_panel_reads_a_camp_beside_the_roster_column(name, general):
    # The roster's リースリング shares the location row, so the old whole-row
    # comparison could never match on a real frame.
    info = house.general_status(screen(name))
    assert (info['general'], info['camp_observed'], info['location_observed']) == (general, True, True)
    assert info['location'] == 'field'


def test_a_marching_general_has_an_observed_location_but_is_not_camped():
    info = house.general_status(screen('g1097-probe-status-marching.png'))
    assert info['general'] == 'ヴィーナス'
    assert info['location_observed'] is True and 'camp_observed' not in info


@pytest.mark.parametrize('name,general', [('g1097-status-holds-camp.png', 'キッシュ'),
                                          ('g1097-status-inside-fort.png', 'ゼウス')])
def test_the_monthly_status_read_queues_an_offscreen_camp(name, general):
    mem = memory()
    camp_recheck.observe_camp_status(screen(name), mem)
    assert _flow(mem)['retreat_rechecks'][general]['status'] == 'needs_observation'
    assert decisions(mem, 'camp_status_recall_pending')


def test_the_fort_menu_is_neither_a_castle_menu_nor_a_tent_menu():
    menu = screen('g1097-fort-menu-over-dome.png')
    assert is_fort_menu(menu) and not fort_list_open(menu) and not is_camp_menu(menu)
    assert fort_list_open(screen('g1097-probe-fort-list.png'))
    castle = Screen([], None, 'しゅつげきステータス', kind='castle_menu')
    assert not is_fort_menu(castle)
    tent = Screen([], None, 'いどうステータスキャンプきかん', kind='text')
    assert not is_fort_menu(tent)


def test_a_stray_fort_menu_is_closed_at_once():
    frame = load('g1097-fort-menu-over-dome.png')
    actions, state = orchestrator.decide(frame, {'policy': {'chapter': 4, 'tick': 10}},
                                         run_identity=dict(IDENTITY))
    assert actions == [{'type': 'pad', 'buttons': ['b'], 'hold_ms': 100}]
    assert [r for r in state['_records'] if r['decision'] == 'close_panel']


@pytest.mark.parametrize('name,target,cursor', [
    ('g1097-dome-beside-house.png', (142, 117), None),
    ('g1097-fort-menu-over-dome.png', (126, 117), None),
    ('g1097-probe-dome-under-cursor.png', (131, 110), (132, 109))])
def test_a_dome_is_found_in_every_palette_and_under_the_cursor(name, target, cursor):
    frame = load(name)
    assert own_camps(frame) == [{'target': target, 'clipped': False, 'kind': 'dome'}]
    if cursor:
        assert parse(frame, phase=phase.classify(frame)).cursor == cursor


def fort_recall(**extra):
    return {'stage': 'menu', 'steps': 0, 'target': [131, 110], 'camp_kind': 'dome', **extra}


def test_a_general_leaves_the_fort_by_sortie_and_reaches_the_destination_picker(monkeypatch):
    monkeypatch.setattr(recall, '_recall_goal', lambda _mem: 'アルマムーン')
    mem = memory(recall=fort_recall())
    frame = object()
    assert p.camp_recall_step(screen('g1097-fort-menu-over-dome.png'), mem, frame) == [p.pad('a')]
    assert _recall_owner(mem)['stage'] == 'fort_list'
    assert p.camp_recall_step(screen('g1097-probe-fort-list.png'), mem, frame) == [p.pad('a')]
    assert _recall_owner(mem)['stage'] == 'fort_status' and _recall_owner(mem)['general'] == 'ヴィーナス'
    status = status_panel('ヴィーナス')
    assert p.camp_recall_step(status, mem, frame) == [p.pad('a')]
    # One press per settled panel: a repeated A on the picker would cancel the sortie.
    assert p.camp_recall_step(status, mem, frame) == []
    assert decisions(mem, 'camp_fort_sortie')[-1]['observed_metric']['members'] == ['ヴィーナス', 'エピィ']


def test_a_fort_status_for_another_general_does_not_confirm_the_sortie():
    mem = memory(recall=fort_recall(stage='fort_status', general='ヴィーナス'))
    assert p.camp_recall_step(status_panel('エピィ'), mem, object()) == []
    state = _recall_owner(mem)
    assert state['stage'] == 'fort_status'
    assert state.get('fort_status_reads') is None


def test_a_fort_list_reappearing_instead_of_status_rewinds_and_reselects():
    mem = memory(recall=fort_recall(stage='fort_status', general='ヴィーナス', task_recall=True))
    frame = object()
    assert p.camp_recall_step(screen('g1097-probe-fort-list.png'), mem, frame) == []
    assert p.camp_recall_step(screen('g1097-probe-fort-list.png'), mem, frame) == []
    assert p.camp_recall_step(screen('g1097-probe-fort-list.png'), mem, frame) == [p.pad('a')]
    recovery = decisions(mem, 'camp_fort_status_menu_return')[-1]
    assert recovery['observed_metric']['returned_to'] == 'fort_list'
    assert recovery['observed_metric']['observations'] == recall.FORT_STATUS_MENU_RECOVER_OBSERVATIONS
    assert recovery['observed_metric']['recoveries'] == 1


def test_transition_frames_do_not_count_toward_fort_status_menu_recovery():
    mem = memory(recall=fort_recall(stage='fort_status', general='ヴィーナス', task_recall=True))
    frame = object()
    unknown = Screen([], None, '', kind='unknown')
    fort_list = screen('g1097-probe-fort-list.png')
    assert p.camp_recall_step(unknown, mem, frame) == []
    assert p.camp_recall_step(unknown, mem, frame) == []
    assert p.camp_recall_step(fort_list, mem, frame) == []
    assert p.camp_recall_step(unknown, mem, frame) == []
    assert p.camp_recall_step(fort_list, mem, frame) == []
    assert p.camp_recall_step(fort_list, mem, frame) == []
    assert not decisions(mem, 'camp_fort_status_menu_return')
    assert p.camp_recall_step(fort_list, mem, frame) == [p.pad('a')]
    recovery = decisions(mem, 'camp_fort_status_menu_return')[-1]
    assert recovery['observed_metric']['observations'] == recall.FORT_STATUS_MENU_RECOVER_OBSERVATIONS


def test_a_fort_menu_reappearing_instead_of_status_rewinds_to_the_menu():
    mem = memory(recall=fort_recall(stage='fort_status', general='ヴィーナス', task_recall=True))
    frame = object()
    for _ in range(recall.FORT_STATUS_MENU_RECOVER_OBSERVATIONS - 1):
        assert p.camp_recall_step(screen('g1097-fort-menu-over-dome.png'), mem, frame) == []
    assert p.camp_recall_step(screen('g1097-fort-menu-over-dome.png'), mem, frame) == [p.pad('a')]
    recovery = decisions(mem, 'camp_fort_status_menu_return')[-1]
    assert recovery['observed_metric']['returned_to'] == 'fort_menu'


def test_fort_status_menu_recovery_is_bounded():
    state = fort_recall(stage='fort_status', general='ヴィーナス', task_recall=True,
                        fort_status_recoveries=recall.FORT_STATUS_RESELECT_MAX)
    mem = memory(recall=state)
    for _ in range(recall.FORT_STATUS_MENU_RECOVER_OBSERVATIONS):
        assert p.camp_recall_step(screen('g1097-probe-fort-list.png'), mem, object()) == []
    assert not decisions(mem, 'camp_fort_status_menu_return')
    assert _recall_owner(mem)['stage'] == 'fort_status'


def test_fort_status_stage_limit_does_not_preempt_menu_return_recovery():
    """docich#6868: list frames counted as status observations reached 13
    and the stage-limit abort fired on the very tick whose menu observation
    would have completed the bounded re-selection recovery."""
    state = fort_recall(stage='fort_status', general='ヴィーナス', task_recall=True,
                        fort_status_observations=recall.FORT_STAGE_OBSERVATION_LIMIT)
    mem = memory(recall=state)
    frame = object()
    assert p.camp_recall_step(screen('g1097-probe-fort-list.png'), mem, frame) == []
    assert p.camp_recall_step(screen('g1097-probe-fort-list.png'), mem, frame) == []
    assert p.camp_recall_step(screen('g1097-probe-fort-list.png'), mem, frame) == [p.pad('a')]
    assert not decisions(mem, 'camp_recall_aborted')
    recovery = decisions(mem, 'camp_fort_status_menu_return')[-1]
    assert recovery['observed_metric']['returned_to'] == 'fort_list'
    assert recovery['observed_metric']['recoveries'] == 1


def test_fort_status_stage_limit_aborts_once_menu_return_budget_is_spent():
    state = fort_recall(stage='fort_status', general='ヴィーナス', task_recall=True,
                        fort_status_recoveries=recall.FORT_STATUS_RESELECT_MAX,
                        fort_status_observations=recall.FORT_STAGE_OBSERVATION_LIMIT)
    mem = memory(recall=state)
    assert p.camp_recall_step(screen('g1097-probe-fort-list.png'), mem, object()) == [p.pad('b')]
    assert decisions(mem, 'camp_recall_aborted')
    assert not decisions(mem, 'camp_fort_status_menu_return')
    assert 'recall' not in _flow(mem)


@pytest.mark.parametrize('stage,observed,counter', [
    ('fort_menu', lambda: screen('g1097-fort-menu-over-dome.png'), 'fort_menu_observations'),
    ('fort_list', lambda: screen('g1097-probe-fort-list.png'), 'fort_list_observations'),
    ('fort_status', lambda: status_panel('エピィ'), 'fort_status_observations'),
])
def test_fort_recall_limit_records_bounded_stage_and_screen_evidence(stage, observed, counter):
    current = observed()
    mem = memory(recall=fort_recall(stage=stage, fort=True, general='ヴィーナス',
                                    steps=recall.RECALL_LIMIT))
    recall._camp_recall_step(current, mem, object())
    metric = decisions(mem, 'camp_recall_aborted')[-1]['observed_metric']
    assert metric['stage'] == stage
    assert metric['steps'] == recall.RECALL_LIMIT + 1
    assert metric[counter] == 1
    assert metric['screen_kind'] == current.kind
    if stage == 'fort_status':
        assert metric['general'] == 'ヴィーナス'
        assert metric['observed_general'] == 'エピィ'
        assert metric['fort_status_reads'] == 0
        assert metric['screen_text'] == 'しろのなかにいます'


def test_fort_observation_counter_and_screen_text_are_bounded():
    state = fort_recall(stage='fort_list')
    state['fort_list_observations'] = recall.RECALL_LIMIT + 1
    text = '  しろのなかにいます\n' * 20
    frame = type('Frame', (), {'kind': 'text', 'text': text})()
    recall._observe_fort_frame(frame, state)
    assert state['fort_list_observations'] == recall.RECALL_LIMIT + 1
    assert len(state['fort_last_screen_text']) <= 120
    assert '\n' not in state['fort_last_screen_text']
    assert state['fort_last_screen_text'].startswith('しろのなかにいます')


def test_the_named_general_is_the_one_who_leaves():
    mem = memory(recall=fort_recall(stage='fort_list', fort_actor='エピィ'))
    assert p.camp_recall_step(screen('g1097-probe-fort-list.png'), mem, object()) == [p.pad('down')]
    assert _recall_owner(mem)['stage'] == 'fort_list'


def test_a_monthly_task_recall_without_fort_actor_still_selects_its_named_general():
    mem = memory(recall=fort_recall(stage='fort_list', task_recall=True, general='エピィ'))
    assert p.camp_recall_step(screen('g1097-probe-fort-list.png'), mem, object()) == [p.pad('down')]
    state = _recall_owner(mem)
    assert state['stage'] == 'fort_list' and state['general'] == 'エピィ'


def test_a_non_task_recall_does_not_use_general_as_the_fort_selection_fallback():
    mem = memory(recall=fort_recall(stage='fort_list', general='エピィ'))
    assert p.camp_recall_step(screen('g1097-probe-fort-list.png'), mem, object()) == [p.pad('a')]
    state = _recall_owner(mem)
    assert state['stage'] == 'fort_status' and state['general'] == 'ヴィーナス'


def test_dome_menu_text_still_belongs_to_the_dome_screen_wait():
    mem = memory(recall=fort_recall(stage='menu', steps=0))
    text = Screen([], None, 'ドームの中の案内文', kind='text')
    assert p.camp_recall_step(text, mem, object()) == []
    state = _recall_owner(mem)
    assert state['steps'] == 1 and state['menu_other'] == 1


def test_dome_dest_text_is_held_without_spending_the_recall_budget():
    mem = memory(recall=fort_recall(stage='dest', fort=True, general='エピィ',
                                    steps=recall.RECALL_LIMIT))
    text = Screen([], None, '戦闘後の長い案内文', kind='text')
    assert p.camp_recall_step(text, mem, object()) is None
    state = _recall_owner(mem)
    assert state['steps'] == recall.RECALL_LIMIT
    assert state['hold_since'] == mem['tick']
    assert not decisions(mem, 'camp_recall_aborted')


def test_dest_abort_projects_camp_goal_and_the_selected_fort_member():
    mem = memory(recall=fort_recall(stage='dest', fort=True, general='エピィ',
                                    goal='アルマムーン', target_cell=[12, 34],
                                    steps=recall.RECALL_LIMIT))
    assert p.camp_recall_step(MAP, mem, object()) == []
    metric = decisions(mem, 'camp_recall_aborted')[-1]['observed_metric']
    assert metric['camp'] == [131, 110]
    assert metric['target_cell'] == [12, 34]
    assert metric['castle'] == 'アルマムーン'
    assert metric['general'] == 'エピィ'


def test_the_picker_opens_the_y_jump_because_a_fort_has_no_castle_in_view(monkeypatch):
    monkeypatch.setattr(recall, '_recall_goal', lambda _mem: 'アルマムーン')
    monkeypatch.setattr(recall, 'castle_roofs', lambda _frame: [])
    mem = memory(recall=fort_recall(stage='fort_status', general='ヴィーナス',
                                    fort_picker_requested=True))
    assert p.camp_recall_step(TARGET, mem, object()) == [p.pad('y')]
    assert _recall_owner(mem)['stage'] == 'dest' and _recall_owner(mem)['fort'] is True
    assert mem['y_jump']['goal'] == 'アルマムーン' and mem['y_jump']['mode'] == 'target'


@pytest.mark.parametrize('stage,counter', [
    ('fort_menu', 'fort_menu_observations'),
    ('fort_list', 'fort_list_observations'),
    ('fort_status', 'fort_status_observations'),
])
def test_fort_stages_release_after_their_own_nonprogress_bound(stage, counter):
    state = fort_recall(stage=stage, fort=True, steps=0, goal='アルマムーン',
                        target_cell=[12, 34])
    state[counter] = recall.FORT_STAGE_OBSERVATION_LIMIT
    mem = memory(recall=state)
    frame = Screen([], None, '', kind='unknown')

    assert p.camp_recall_step(frame, mem, object()) == [p.pad('b')]
    assert 'recall' not in _flow(mem)
    metric = decisions(mem, 'camp_recall_aborted')[-1]['observed_metric']
    assert metric['stage'] == stage
    assert metric[counter] == recall.FORT_STAGE_OBSERVATION_LIMIT + 1
    assert metric['camp'] == [131, 110]
    assert metric['castle'] == 'アルマムーン'
    assert metric['target_cell'] == [12, 34]


def test_a_fort_status_sends_only_one_picker_request_until_it_opens():
    mem = memory(recall=fort_recall(stage='fort_status', general='ヴィーナス'))
    status = status_panel('ヴィーナス')
    assert p.camp_recall_step(status, mem, object()) == [p.pad('a')]
    assert _recall_owner(mem)['fort_picker_requested'] is True
    assert p.camp_recall_step(status, mem, object()) == []
    assert _recall_owner(mem)['fort_status_reads'] == 2


def test_a_map_target_without_a_pending_fort_request_is_not_adopted():
    mem = memory(recall=fort_recall(stage='fort_status', general='ヴィーナス'))
    assert p.camp_recall_step(TARGET, mem, object()) is None
    assert _recall_owner(mem)['stage'] == 'fort_status'


def test_a_pending_fort_picker_precedes_both_recall_bounds(monkeypatch):
    monkeypatch.setattr(recall, '_recall_goal', lambda _mem: 'アルマムーン')
    monkeypatch.setattr(recall, 'castle_roofs', lambda _frame: [])
    state = fort_recall(stage='fort_status', general='ヴィーナス',
                        fort_picker_requested=True, steps=recall.RECALL_LIMIT,
                        fort_status_observations=recall.FORT_STAGE_OBSERVATION_LIMIT)
    mem = memory(recall=state)
    assert p.camp_recall_step(TARGET, mem, object()) == [p.pad('y')]
    assert _recall_owner(mem)['stage'] == 'dest'
    assert not decisions(mem, 'camp_recall_aborted')


def test_orchestrator_routes_only_the_requested_fort_picker_to_recall():
    owned = {'stage': 'fort_status', 'fort_picker_requested': True}
    assert orchestrator._fort_picker_owns_map_target(owned, 'map_target', 'field')
    assert not orchestrator._fort_picker_owns_map_target(
        {'stage': 'fort_status'}, 'map_target', 'field')
    assert not orchestrator._fort_picker_owns_map_target(
        {'stage': 'dest', 'fort_picker_requested': True}, 'map_target', 'field')
    assert not orchestrator._fort_picker_owns_map_target(owned, 'map_target', 'concert')
    assert not orchestrator._fort_picker_owns_map_target(owned, 'map', 'field')


def test_the_next_general_follows_soon_after_a_fort_sortie():
    mem = memory(recall=fort_recall(stage='await_dispatch', fort=True, general='ヴィーナス', steps=6,
                                    camp_kind='dome'))
    assert p.camp_recall_step(MAP, mem, object()) == []
    # docich#5665: the six-observation window demotes to a stale wait instead
    # of terminating; drive through its 12-step bound to reach the terminal.
    for _ in range(12):
        assert p.camp_recall_step(MAP, mem, object()) == []
    assert 'recall' not in _flow(mem)
    assert _flow(mem)['recall_skip_ticks'] == recall.FORT_RETRY_TICKS
    assert decisions(mem, 'camp_recall_unconfirmed')[-1]['observed_metric']['general'] == 'ヴィーナス'


def test_a_failing_fort_backs_off_to_the_full_hold():
    mem = memory()
    state = fort_recall(fort=True)
    seen = []
    for _ in range(7):
        recall._arm_recall_skip(mem, state, recall.FORT_RETRY_TICKS)
        seen.append(_flow(mem)['recall_skip_ticks'])
    assert seen == [20, 40, 80, 160, 320, 400, 400]


def test_a_tent_lost_for_a_moment_is_retried_within_a_minute_or_two(monkeypatch):
    camps = []
    monkeypatch.setattr(p, 'own_camps', lambda _frame: camps)
    mem = memory(recall={'stage': 'to_camp', 'steps': 0, 'target': [150, 120]})
    for _ in range(3):
        assert p.camp_recall_step(MAP, mem, object()) == []
    assert _flow(mem)['recall_skip_ticks'] == recall.LOST_CAMP_RETRY_TICKS
    camps.append({'target': (150, 120), 'clipped': False})
    mem['tick'] += recall.LOST_CAMP_RETRY_TICKS - 1
    assert p.camp_recall_step(MAP, mem, object()) is None
    mem['tick'] += 1
    assert p.camp_recall_step(MAP, mem, object())
    assert 'recall_skip_ticks' not in _flow(mem)


def test_losing_the_same_tent_again_doubles_the_wait(monkeypatch):
    monkeypatch.setattr(p, 'own_camps', lambda _frame: [])
    mem = memory()
    waits = []
    for _ in range(5):
        _flow(mem)['recall'] = {'stage': 'to_camp', 'steps': 0, 'target': [150, 120]}
        for _ in range(3):
            p.camp_recall_step(MAP, mem, object())
        waits.append(_flow(mem)['recall_skip_ticks'])
    assert waits == [60, 120, 240, 400, 400]


def test_an_old_hold_without_a_window_keeps_the_full_hold(monkeypatch):
    monkeypatch.setattr(p, 'own_camps', lambda _frame: [{'target': (120, 100)}])
    mem = {'chapter': 1, 'tick': 100 + recall.RECALL_SKIP_TICKS - 1, 'recall_skip': {'tick': 100},
           'recall_skip_target': {'chapter': 1, 'target': [120, 100]}}
    assert p.camp_recall_step(MAP, mem, object()) is None


def test_a_dome_is_not_held_back_by_the_tent_it_grew_from(monkeypatch):
    # g1097 19:24:00 lost the tent at (150, 120) as ゼウス walked in; the dome at
    # (142, 117) then stayed on screen under the tent's hold.
    monkeypatch.setattr(p, 'own_camps', lambda _frame: [{'target': (142, 117), 'clipped': False,
                                                         'kind': 'dome'}])
    mem = memory(recall_skip={'tick': 999}, recall_skip_target={'chapter': 4, 'target': [150, 120]})
    assert p.camp_recall_step(Screen([], None, '', kind='map', cursor=(142, 117)), mem, object()) == [p.pad('a')]
    assert _recall_owner(mem)['camp_kind'] == 'dome'


def test_a_visible_camp_no_longer_preempts_a_new_survey(monkeypatch):
    # Monthly roster-first processing schedules named returns; a visible tent
    # must not hijack the separate house/status survey.
    monkeypatch.setattr(camp_recheck, 'recall_ready', lambda _mem, _frame: True)
    assert house._camp_recall_first(memory(), object()) is False


def test_recall_ready_stops_once_the_camp_is_on_hold():
    frame = load('g1097-dome-beside-house.png')
    mem = memory()
    assert camp_recheck.recall_ready(mem, frame) is True
    mem.update(recall_skip={'tick': 999}, recall_skip_target={'chapter': 4, 'target': [142, 117],
                                                              'kind': 'dome'})
    assert camp_recheck.recall_ready(mem, frame) is False
    assert camp_recheck.recall_ready({**mem, 'recall': {'stage': 'to_camp'}}, frame) is False


def test_a_due_named_camp_also_goes_before_a_survey():
    identity = dict(IDENTITY)
    mem = memory(retreat_rechecks={'エピィ': {'identity': identity, 'chapter': 4, 'tick': 900, 'attempts': 0,
                                              'retry_after': 900, 'status': 'needs_observation'}})
    assert camp_recheck.recall_ready(mem, load('g1097-probe-fort-status.png')) is True


def test_a_named_camp_the_recall_would_not_start_does_not_hold_a_survey_back():
    identity = dict(IDENTITY)
    row = {'identity': identity, 'chapter': 4, 'tick': 900, 'attempts': 0, 'retry_after': 900,
           'status': 'needs_observation'}
    frame = load('g1097-probe-fort-status.png')
    waiting = memory(retreat_rechecks={'エピィ': {**row, 'retry_after': 2000}})
    assert camp_recheck.recall_ready(waiting, frame) is False
    spent = memory(retreat_rechecks={'エピィ': {**row, 'attempts': camp_recheck.ATTEMPT_LIMIT}})
    assert camp_recheck.recall_ready(spent, frame) is False
    busy = memory(attack={'target': 'アルカ'}, retreat_rechecks={'エピィ': dict(row)})
    assert camp_recheck.recall_ready(busy, frame) is False


def test_the_named_recheck_hands_a_fort_to_the_sortie_route():
    identity = dict(IDENTITY)
    mem = memory(retreat_rechecks={'エピィ': {'identity': identity, 'chapter': 4, 'tick': 900, 'attempts': 1,
                                              'retry_after': 900, 'status': 'needs_observation'}})
    state = {'stage': 'recheck_status', 'steps': 0, 'reads': 0, 'general': 'エピィ', 'target': [131, 110]}
    _flow(mem)['recall'] = state
    actions = camp_recheck._hand_over_to_fort(screen('g1097-fort-menu-over-dome.png'), mem, state,
                                              object(), recall.enter_fort)
    assert actions == [p.pad('a')]
    assert _recall_owner(mem)['stage'] == 'fort_list' and _recall_owner(mem)['fort_actor'] == 'エピィ'
    assert 'エピィ' not in (_flow(mem).get('retreat_rechecks') or {})
    assert decisions(mem, 'retreat_recheck_fort')


def test_a_fort_picker_with_only_an_enemy_castle_holds_the_fort_back(monkeypatch):
    monkeypatch.setattr(recall, '_recall_goal', lambda _mem: 'アルマムーン')
    monkeypatch.setattr(recall, 'castle_roofs', lambda _frame: [
        {'kind': 'enemy', 'target': (132, 109), 'clipped': False}])
    mem = memory(recall=fort_recall(stage='dest', fort=True), y_jumped={'RECALL': 'アルマムーン'},
                 y_jumps={'RECALL:target': 2})
    assert p.camp_recall_step(TARGET, mem, object()) == [p.pad('b')]
    assert 'recall' not in _flow(mem) and _flow(mem)['recall_skip_ticks'] == recall.FORT_RETRY_TICKS
    assert decisions(mem, 'camp_recall_skipped')


def test_a_fort_picker_closed_to_the_map_holds_the_fort_back():
    mem = memory(recall=fort_recall(stage='dest', fort=True))
    assert p.camp_recall_step(MAP, mem, object()) == []
    assert 'recall' not in _flow(mem) and _flow(mem)['recall_skip_ticks'] == recall.FORT_RETRY_TICKS


def test_a_tent_return_uses_y_route_when_the_field_map_is_visible(monkeypatch):
    monkeypatch.setattr(recall, '_recall_goal', lambda _mem: 'アルマムーン')
    mem = memory(recall={'stage': 'dest', 'steps': 0, 'target': [150, 120]})
    assert p.camp_recall_step(MAP, mem, object()) == [p.pad('y')]
    assert _recall_owner(mem)['stage'] == 'y_route'
    assert mem['y_jump']['goal'] == 'アルマムーン'
    assert 'recall_skip' not in _flow(mem)


def test_the_heros_return_uses_y_without_arming_a_camp_wide_hold(monkeypatch):
    monkeypatch.setattr(recall, '_recall_goal', lambda _mem: 'アルマムーン')
    mem = memory(recall={'stage': 'dest', 'steps': 0, 'hero': True})
    assert p.camp_recall_step(MAP, mem, object()) == [p.pad('y')]
    assert mem['y_jump']['goal'] == 'アルマムーン'
    assert 'recall_skip' not in _flow(mem)


@pytest.mark.parametrize('stage', ['fort_menu', 'fort_list', 'fort_status', 'dest'])
def test_an_unknown_frame_gets_no_default_a_inside_a_fort_route(stage):
    frame = load('g1097-dome-beside-house.png')
    assert parse(frame, phase=phase.classify(frame)).kind == 'unknown'
    policy = {'chapter': 4, 'tick': 10, 'recall': fort_recall(stage=stage, fort=True)}
    actions, _ = orchestrator.decide(frame, {'policy': policy}, run_identity=dict(IDENTITY))
    assert actions == []


def test_a_failed_fort_handover_lets_the_next_status_read_queue_him_again():
    identity = dict(IDENTITY)
    mem = memory(retreat_rechecks={'キッシュ': {'identity': identity, 'chapter': 4, 'tick': 900, 'attempts': 1,
                                                'retry_after': 900, 'status': 'needs_observation'}},
                 camp_status_seen={'scope': {'identity': identity, 'chapter': 4},
                                   'actors': {'キッシュ': {'signature': [], 'tick': 900}}})
    state = {'stage': 'recheck_status', 'steps': 0, 'reads': 0, 'general': 'キッシュ', 'target': [131, 110]}
    _flow(mem)['recall'] = state
    camp_recheck._hand_over_to_fort(screen('g1097-fort-menu-over-dome.png'), mem, state, object(),
                                    recall.enter_fort)
    _flow(mem).pop('recall')
    camp_recheck.observe_camp_status(screen('g1097-status-holds-camp.png'), mem)
    assert 'キッシュ' in _flow(mem)['retreat_rechecks']


def test_a_changed_roster_lets_a_general_still_camped_queue_again():
    mem = memory()
    camp_recheck.observe_camp_status(screen('g1097-status-holds-camp.png'), mem)
    camp_recheck._invalidate(mem, '加入の実表示で名簿が変わった')
    assert 'retreat_rechecks' not in _flow(mem)
    camp_recheck.observe_camp_status(screen('g1097-status-holds-camp.png'), mem)
    assert 'キッシュ' in _flow(mem)['retreat_rechecks']


# ---- g1097 2026-11-02 17:25-17:33: ヘパイストス could not leave the 砦 ----
def fort_dest_memory(**extra):
    return memory(chapter=5, captured=['カルーン', 'バスカビル', 'オトラント'],
                  recall=fort_recall(stage='dest', fort=True, general='ヘパイストス'), **extra)


def test_a_fort_general_with_no_bound_position_still_gets_a_destination_castle(monkeypatch):
    # No two-roof origin, no recorded recall sorties, several owned castles:
    # _recall_goal returns None. The fort sortie must still start its Y jump.
    monkeypatch.setattr(recall, 'castle_roofs', lambda _frame: [])
    mem = fort_dest_memory(sorties={'5-A1': {'general': 'ヘパイストス', 'source': 'カルーン',
                                             'target': 'ボス', 'tick': 900, 'status': 'en_route'}})
    assert recall._recall_goal(mem) is None
    assert p.camp_recall_step(TARGET, mem, object()) == [p.pad('y')]
    assert mem['y_jump']['goal'] == 'カルーン' and _recall_owner(mem)['goal'] == 'カルーン'
    assert not decisions(mem, 'camp_recall_skipped')


def test_the_fort_goal_follows_the_latest_sortie_source_of_that_general():
    mem = fort_dest_memory(sorties={
        'old': {'general': 'ヘパイストス', 'source': 'アルマムーン', 'tick': 100},
        'new': {'general': 'ヘパイストス', 'source': 'バスカビル', 'tick': 800},
        'other': {'general': 'キール', 'source': 'オトラント', 'tick': 900}})
    assert orders_goal(mem) == 'バスカビル'


def test_a_fort_goal_uses_the_measured_camp_cell_before_the_hero_castle():
    """Owner 2026-11-04: 砦から帰還する時は一番近い自城を選ぶ。"""
    mem = memory(chapter=5, captured=['カルーン', 'バスカビル', 'オトラント'],
                 garrison={'アルマムーン': ['どうし']},
                 recall=fort_recall(stage='dest', fort=True, general='ヘパイストス',
                                    origin=[560, 300]))
    assert orders_goal(mem) == 'カルーン'      # 568,304 is nearest to the camp cell


def test_a_fort_leaves_for_its_nearest_castle_not_the_heros_castle(monkeypatch):
    """The hero's castle stood in for a camp it knew nothing about.

    _recall_goal answers アルマムーン whenever the hero is garrisoned there and
    no position is bound, and the fort path used to ask it first. The fort's
    own departure record is nearer evidence, and only that is consulted now.
    """
    monkeypatch.setattr(recall, 'castle_roofs', lambda _frame: [])
    mem = fort_dest_memory(garrison={'アルマムーン': ['どうし']},
                           sorties={'x': {'general': 'ヘパイストス', 'source': 'カルーン',
                                          'target': 'ボス', 'tick': 900, 'status': 'en_route'}})
    assert recall._recall_goal(mem) == 'アルマムーン'      # the answer we replaced
    assert p.camp_recall_step(TARGET, mem, object()) == [p.pad('y')]
    assert mem['y_jump']['goal'] == 'カルーン'
    assert _recall_owner(mem)['goal'] == 'カルーン'


def test_a_fort_mate_s_departure_locates_a_general_without_one():
    mem = memory(chapter=5, captured=['カルーン', 'バスカビル', 'オトラント'],
                 recall=fort_recall(stage='dest', fort=True, general='エピィ',
                                    fort_members=['エピィ', 'キール']),
                 sorties={'x': {'general': 'キール', 'source': 'バスカビル', 'tick': 900}})
    assert orders_goal(mem) == 'バスカビル'


def test_the_fort_list_remembers_its_members_for_the_destination():
    mem = memory(recall=fort_recall(stage='fort_list'))
    assert p.camp_recall_step(screen('g1097-probe-fort-list.png'), mem, object()) == [p.pad('a')]
    assert _recall_owner(mem)['fort_members'] == ['ヴィーナス', 'エピィ']


def test_without_a_sortie_record_the_fort_goal_is_the_home_castle_then_any_owned():
    assert orders_goal(fort_dest_memory()) == 'アルマムーン'
    mem = fort_dest_memory(home_lost=True)
    assert orders_goal(mem) == 'オトラント'   # sorted first owned castle
    assert orders_goal(memory(chapter=5, recall=fort_recall(stage='dest', fort=True))) == 'アルマムーン'


def test_an_unowned_chapter_start_has_no_fort_goal():
    mem = memory(chapter=5, home_lost=True, recall=fort_recall(stage='dest', fort=True))
    assert orders_goal(mem) is None


def orders_goal(mem):
    from docich.hanjuku.strategy.orders import _fort_recall_goal
    return _fort_recall_goal(mem, _recall_owner(mem))


def test_an_occluded_dome_still_hands_its_fort_menu_to_the_sortie(monkeypatch):
    """g1133 2026-11-04 15:20:55-15:21:04: the cursor covered the dome, A opened
    しゅつげき/こうかん, and the pending retreat recheck answered B with
    "現在tent receipt を確認できず" because the camp image — and with it the
    receipt — was gone. The 砦 menu is its own proof of what was opened.

    Live tail: camp_found kind=dome → camp_enter {occluded: true} →
    retreat_recheck_unconfirmed (needs_observation) → B, and the dome stayed.
    """
    identity = dict(IDENTITY)
    mem = memory(retreat_rechecks={'エピィ': {'identity': identity, 'chapter': 4, 'tick': 900,
                                              'attempts': 0, 'retry_after': 900,
                                              'status': 'needs_observation'}},
                 recall={'stage': 'to_camp', 'steps': 0, 'target': [131, 110],
                         'last_seen': [131, 110], 'camp_kind': 'dome'})
    hidden = load('g1097-probe-dome-under-cursor.png')
    fort = load('g1097-fort-menu-over-dome.png')
    monkeypatch.setattr(recall, 'own_camps', lambda _frame: [])
    monkeypatch.setattr(readers, 'own_camps', lambda _frame: [])
    assert recall.camp_recall_step(MAP, mem, hidden) == [p.pad('a')]
    assert _recall_owner(mem)['stage'] == 'menu'
    assert _recall_owner(mem).get('camp_observation') is None
    assert recall.camp_recall_step(screen('g1097-fort-menu-over-dome.png'), mem, fort) == [p.pad('a')]
    assert _recall_owner(mem)['stage'] == 'fort_list'
    assert not decisions(mem, 'retreat_recheck_unconfirmed')


def test_a_fort_menu_seen_mid_recheck_is_handed_over_before_the_receipt_check():
    """A replayed or hot-loaded state can already sit at recheck_status when the
    砦 menu appears; the sortie route reads the real members from it."""
    identity = dict(IDENTITY)
    mem = memory(retreat_rechecks={'エピィ': {'identity': identity, 'chapter': 4, 'tick': 900,
                                              'attempts': 1, 'retry_after': 900,
                                              'status': 'needs_observation'}})
    _flow(mem)['recall'] = {'stage': 'recheck_status', 'steps': 0, 'reads': 0, 'general': 'エピィ',
                            'target': [131, 110], 'retreat_recheck': True, 'identity': identity,
                            'chapter': 4, 'recheck_tick': 900}
    fort = load('g1097-fort-menu-over-dome.png')
    assert recall.camp_recall_step(screen('g1097-fort-menu-over-dome.png'), mem, fort) == [p.pad('a')]
    assert _recall_owner(mem)['stage'] == 'fort_list'
    assert decisions(mem, 'retreat_recheck_fort')



@pytest.mark.parametrize('stage,observed', [
    ('fort_menu', lambda: screen('g1097-fort-menu-over-dome.png')),
    ('fort_list', lambda: screen('g1097-probe-fort-list.png')),
    ('fort_status', lambda: status_panel('ヴィーナス')),
])
def test_a_new_fort_sortie_is_deferred_inside_the_month_end_margin(stage, observed):
    state = fort_recall(stage=stage, fort=True, general='ヴィーナス')
    mem = memory(month_start_tick=0, month_durations=[300], tick=150, recall=state)
    assert recall._month_end_soon(mem) is True
    actions = recall._camp_recall_step(observed(), mem, object())
    assert actions == [p.pad('b')]
    assert 'recall' not in _flow(mem)
    assert not decisions(mem, 'camp_fort_sortie')
    deferred = decisions(mem, 'camp_group_screen')[-1]
    assert deferred['resulting_event'] == 'fort_route_left'
    assert '月末' in deferred['reason']


def test_a_fort_picker_already_requested_is_not_cancelled_by_the_month_end_gate(monkeypatch):
    monkeypatch.setattr(recall, '_recall_goal', lambda _mem: 'アルマムーン')
    monkeypatch.setattr(recall, 'castle_roofs', lambda _frame: [])
    state = fort_recall(stage='fort_status', fort=True, general='ヴィーナス',
                        fort_picker_requested=True)
    mem = memory(month_start_tick=0, month_durations=[300], tick=150, recall=state)
    assert recall._month_end_soon(mem) is True
    assert p.camp_recall_step(TARGET, mem, object()) == [p.pad('y')]
    assert _recall_owner(mem)['stage'] == 'dest'
    assert not decisions(mem, 'camp_recall_aborted')
