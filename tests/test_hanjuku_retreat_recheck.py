from docich.hanjuku.state.regions import flow as _state_flow
"""Retreat selection queues a bounded, named observation, never an arrival."""
from copy import deepcopy

import pytest

from docich import hanjuku_policy as p
from docich.hanjuku_bot import decide
from docich.hanjuku.flows import camp_recheck, recall as recall_flow
from docich.hanjuku.os_layer import commands
from docich.hanjuku_screen import Screen, parse
from test_hanjuku_chart_bot import Canvas, _camp_frame, camp_menu
from test_hanjuku_house import roster, status
from docich.hanjuku.state.regions import world as _world, flow as _flow, journal as _journal

ID = {'game': 'hanjuku-hero', 'runtime_id': 'recheck-test', 'generation': 1, 'lease_id': 'lease-test'}
MAP = Screen([], None, '', kind='map', cursor=(26, 66))
FRAME = _camp_frame()


@pytest.fixture(autouse=True)
def _movement_only_menu_batches(monkeypatch):
    """Keep recheck tests focused on receipt logic; strict confirm batches are covered elsewhere."""
    monkeypatch.setattr(commands, 'menu_confirm_batch', lambda *args, **kwargs: None)

    def movement_only(screen, label, mem, *, exact=True, move=None, release_ms=None):
        if move is None:
            move = recall_flow.menu_to(screen, label, exact=exact)
        if move is None:
            return None
        return [commands.pad('a')] if move == 'here' else [move]

    monkeypatch.setattr(recall_flow, 'menu_confirm_actions', movement_only)

def _recall_owner(mem):
    return camp_recheck.active_owner_state(mem)




def memory(name='ゼウス'):
    mem = {'chapter': 1, 'tick': 100, '_run_identity': dict(ID), '_records': [],
           'world': {'sorties': {'old': {'general': name, 'status': 'arrived', 'target': 'キカンドン', 'tick': 80}}},
           'battle': {'ally': name, 'enemy': 'タピオカ', 'ally_hp': 6, 'enemy_hp': 35,
                      'start_ally_hp': 24, 'side': 'attack', 'castle': 'キカンドン',
                      'away': 1, 'cards_used': [], 'hero_retreat': {'selected': 1}}}
    p.battle_end(mem, 'map')
    return mem


def test_chapter9_boss_wave_generals_are_not_rechecked():
    # The boss pursuit keeps these generals in boss_wave_generals; a recall
    # recheck would send them home and drop them from the wave.
    mem = memory()
    mem['chapter'] = 9
    _flow(mem)['retreat_rechecks']['ゼウス']['chapter'] = 9
    mem['boss_wave_generals'] = {'ゼウス': {'step': 'A', 'launched': 1}}
    assert 'ゼウス' not in camp_recheck._scope(mem)
    other = memory()
    other['chapter'] = 9
    _flow(other)['retreat_rechecks']['ゼウス']['chapter'] = 9
    other['boss_wave_generals'] = {}
    assert 'ゼウス' in camp_recheck._scope(other)


def test_chapter9_defers_the_whole_recheck_queue_while_boss_waves_are_in_flight():
    mem = memory()
    mem['chapter'] = 9
    _flow(mem)['retreat_rechecks']['ゼウス']['chapter'] = 9
    mem['boss_wave_generals'] = {'カシス': {'step': 'A', 'launched': 1}}
    assert camp_recheck._scope(mem) == {}
    # deferred, not discarded: the queue is still there for after the waves
    assert 'ゼウス' in (_flow(mem).get('retreat_rechecks') or {})
    mem['boss_wave_generals'] = {}
    assert 'ゼウス' in camp_recheck._scope(mem)


def main_menu():
    c = Canvas(); c.text(48, 47, 'しょうぐん'); c.hand(26, 41)
    screen = parse(c.frame()); screen.kind = 'main_menu'
    return screen


def focus(mem):
    assert p.camp_recall_step(MAP, mem, FRAME) == [p.pad('x')]
    assert p.camp_recall_step(main_menu(), mem, FRAME) == [p.pad('a')]
    assert p.camp_recall_step(parse(roster(selected=1)), mem, FRAME) == [p.pad('select')]
    assert p.camp_recall_step(MAP, mem, FRAME) == [p.pad('a')]
    assert p.camp_recall_step(camp_menu(1), mem, FRAME) == [p.pad('a')]


def test_actual_selection_surviving_actor_only_queues_unknown_location():
    mem = memory()
    row = _flow(mem)['retreat_rechecks']['ゼウス']
    assert row['identity'] == ID and row['chapter'] == 1
    assert row['status'] == 'needs_observation'
    assert row['attempts'] == 0
    assert not (_recall_owner(mem) or None)
    assert _world(mem)['sorties']['old']['status'] == 'arrived'
    assert not _world(mem).get('garrison')


@pytest.mark.parametrize('change', [ {'hero_retreat': {}}, {'ally_hp': 0}, {'ally_hp': None}, {'side': 'defense'} ])
def test_unselected_dead_unknown_or_defending_actor_does_not_queue(change):
    mem = memory(); _flow(mem).pop('retreat_rechecks', None)
    mem['battle'] = {'ally': 'ゼウス', 'enemy': 'タピオカ', 'ally_hp': 6, 'enemy_hp': 35,
                     'away': 1, 'side': 'attack', 'cards_used': [], 'hero_retreat': {'selected': 1}, **change}
    p.battle_end(mem, 'map')
    assert not _flow(mem).get('retreat_rechecks')


def test_named_focus_requires_current_tent_and_matching_status_before_return():
    mem = memory(); before_sorties = deepcopy(_world(mem)['sorties'])
    focus(mem)
    screen = parse(status('ゼウス', main=False, castle=False, hp=6))
    assert p.camp_recall_step(screen, mem, FRAME) == [p.pad('b')]
    assert _recall_owner(mem)['named_status']['hp'] == 6
    assert _recall_owner(mem)['general'] == 'ゼウス'
    # Owner 2026-11-19: the camp menu now targets いどう, so the confirming
    # input may be the cursor move toward that row instead of A on きかん.
    assert p.camp_recall_step(camp_menu(3), mem, FRAME) in ([p.pad('a')], [p.pad('up')])
    # The confirming A lands on いどう (row 0) to reach the destination stage.
    if _recall_owner(mem)['stage'] != 'dest':
        assert p.camp_recall_step(camp_menu(0), mem, FRAME) == [p.pad('a')]
    assert _recall_owner(mem)['stage'] == 'dest'
    assert _world(mem)['sorties'] == before_sorties
    assert not mem.get('house_eggs') and not _world(mem).get('garrison')


@pytest.mark.parametrize('name,hp,castle', [('ヴィーナス', 6, False), ('ゼウス', 0, False), ('ゼウス', None, False), ('ゼウス', 6, True)])
def test_wrong_dead_unknown_or_castle_status_never_authorizes_return(name, hp, castle):
    mem = memory(); focus(mem)
    screen = parse(status(name, main=False, castle=castle, hp=6 if hp is None else hp))
    if hp is None: screen.lines = [r for r in screen.lines if r.y != 47]
    if castle: screen.text += 'しろのなかにいます'
    if hp is None:                       # still drawing: bounded re-reads first
        for _ in range(camp_recheck.READ_LIMIT - 1):
            assert p.camp_recall_step(screen, mem, FRAME) == []
    assert p.camp_recall_step(screen, mem, FRAME) == [p.pad('b')]
    assert not (_recall_owner(mem) or None)
    if name == 'ゼウス' and hp == 0:
        assert 'ゼウス' not in (_flow(mem).get('retreat_rechecks') or {})
    else:
        assert _flow(mem)['retreat_rechecks']['ゼウス']['status'] == 'needs_observation'
    assert not _flow(mem).get('recall_skip')


def _closing_status(hp=6):
    mem = memory(); focus(mem)
    assert p.camp_recall_step(parse(status('ゼウス', main=False, castle=False, hp=hp)), mem, FRAME) == [p.pad('b')]
    assert _recall_owner(mem)['stage'] == 'recheck_close'
    return mem


def test_a_frame_between_the_status_and_the_camp_menu_keeps_the_named_proof():
    """g1754 2026-12-22 13:02:22: one unreadable frame dropped フリオニール's return."""
    mem = _closing_status()
    fading = Screen([], None, 'ス', kind='text')
    assert p.camp_recall_step(fading, mem, FRAME) == []
    assert p.camp_recall_step(camp_menu(0), mem, FRAME) == [p.pad('a')]
    assert _recall_owner(mem)['stage'] == 'dest'


def test_a_status_that_never_closes_is_released_finitely():
    mem = _closing_status()
    fading = Screen([], None, 'ス', kind='text')
    for _ in range(camp_recheck.STATUS_CLOSE_READ_LIMIT - 1):
        assert p.camp_recall_step(fading, mem, FRAME) == []
    assert p.camp_recall_step(fading, mem, FRAME) is None
    assert not (_recall_owner(mem) or None)


def test_an_hp_row_drawn_one_frame_late_still_proves_the_general():
    mem = memory(); focus(mem)
    late = parse(status('ゼウス', main=False, castle=False, hp=6))
    late.lines = [row for row in late.lines if row.y != 47]
    assert p.camp_recall_step(late, mem, FRAME) == []
    assert p.camp_recall_step(parse(status('ゼウス', main=False, castle=False, hp=6)), mem, FRAME) == [p.pad('b')]
    assert _recall_owner(mem)['named_status']['hp'] == 6


@pytest.mark.parametrize('spent', [0, camp_recheck.ATTEMPT_LIMIT - 1])
def test_a_late_hp_row_spends_one_anonymous_attempt(spent):
    mem = memory()
    row = _flow(mem)['retreat_rechecks']['ゼウス']
    row['attempts'] = camp_recheck.ATTEMPT_LIMIT     # no named search: the visible tent opens
    assert p.camp_recall_step(MAP, mem, FRAME) == [p.pad('a')]
    assert p.camp_recall_step(camp_menu(1), mem, FRAME) == [p.pad('a')]
    assert _recall_owner(mem).get('anonymous_recheck')
    _flow(mem)['retreat_rechecks']['ゼウス']['attempts'] = spent
    whole = parse(status('ゼウス', main=False, castle=False, hp=6))
    late = parse(status('ゼウス', main=False, castle=False, hp=6))
    late.lines = [r for r in late.lines if r.y != 47]
    assert p.camp_recall_step(late, mem, FRAME) == []
    assert _flow(mem)['retreat_rechecks']['ゼウス']['attempts'] == spent
    assert p.camp_recall_step(whole, mem, FRAME) == [p.pad('b')]
    assert _flow(mem)['retreat_rechecks']['ゼウス']['attempts'] == spent + 1
    assert _recall_owner(mem)['stage'] == 'recheck_close'


def test_the_fading_camp_menu_does_not_drop_the_destination_stage():
    mem = memory(); named_menu(mem)
    assert _recall_owner(mem)['stage'] == 'dest'
    fading = Screen([], None, 'い', kind='text')
    for _ in range(camp_recheck.TEXT_GAP_LIMIT - 1):
        assert p.camp_recall_step(fading, mem, FRAME) == []
    assert _recall_owner(mem)['stage'] == 'dest'
    assert p.camp_recall_step(fading, mem, FRAME) is None     # a real message is released
    assert not (_recall_owner(mem) or None)


def test_missing_camp_after_named_select_never_uses_saved_cell(monkeypatch):
    mem = memory()
    p.camp_recall_step(MAP, mem, FRAME); p.camp_recall_step(main_menu(), mem, FRAME)
    p.camp_recall_step(parse(roster(selected=1)), mem, FRAME)
    monkeypatch.setattr(p, 'own_camps', lambda _frame: [])
    for _ in range(2): assert p.camp_recall_step(MAP, mem, FRAME) == []
    # One bounded A probe: the cursor may be covering the tent it was focused
    # onto. A non-camp answer still never trusts a saved cell.
    assert p.camp_recall_step(MAP, mem, FRAME) == [p.pad('a')]
    # A non-camp answer still never trusts a saved cell: one bounded
    # menu-render wait, then defer. The flow is idle again (None = ordinary
    # map steering).
    assert p.camp_recall_step(MAP, mem, FRAME) == []
    assert p.camp_recall_step(MAP, mem, FRAME) == []
    for _ in range(2): assert p.camp_recall_step(MAP, mem, FRAME) is None
    assert not (_recall_owner(mem) or None) and not _flow(mem).get('recall_skip')
    assert _flow(mem)['retreat_rechecks']['ゼウス']['status'] == 'needs_observation'


@pytest.mark.parametrize('kind', ['battle', 'battle_menu', 'defense_started', 'month_menu', 'yes_no'])
def test_interrupt_discards_ui_permission_but_keeps_named_recheck(kind):
    mem = memory(); focus(mem)
    assert p.camp_recall_step(Screen([], None, '', kind=kind), mem, FRAME) is None
    assert not (_recall_owner(mem) or None)
    assert _flow(mem)['retreat_rechecks']['ゼウス']['status'] == 'needs_observation'


@pytest.mark.parametrize('change', [ {'chapter': 2}, {'_run_identity': {**ID, 'lease_id': 'other'}}, {'_run_identity': None} ])
def test_other_chapter_or_run_does_not_reuse_named_ui_permission(change):
    mem = memory(); focus(mem); mem.update(change)
    actions = p.camp_recall_step(camp_menu(3), mem, FRAME)
    assert actions != [p.pad('a')]
    assert not _flow(mem).get('retreat_rechecks') and not (_recall_owner(mem) or None)


def test_unknown_cursor_and_repeated_missing_actor_stop_finitely():
    mem = memory(); p.camp_recall_step(MAP, mem, FRAME)
    screen = main_menu(); screen.hand = None
    for _ in range(3): assert p.camp_recall_step(screen, mem, FRAME) in ([], [p.pad('b')])
    assert not (_recall_owner(mem) or None)
    mem['tick'] += 30; p.camp_recall_step(MAP, mem, FRAME); p.camp_recall_step(main_menu(), mem, FRAME)
    for _ in range(32): assert p.camp_recall_step(parse(roster(names=('どうし',))), mem, FRAME) == [p.pad('down')]
    assert p.camp_recall_step(parse(roster(names=('どうし',))), mem, FRAME) == [p.pad('b')]
    assert not (_recall_owner(mem) or None)


def test_missing_dispatch_receipt_does_not_suppress_other_camps(monkeypatch):
    mem = memory(); focus(mem)
    p.camp_recall_step(parse(status('ゼウス', main=False, hp=6)), mem, FRAME)
    _recall_owner(mem).update(stage='await_dispatch', steps=5, a_inputs=2, request_trace={'decision_id': 'new'})
    assert p.camp_recall_step(MAP, mem, FRAME) == []
    # docich#5665: the six-observation window demotes to a stale wait instead
    # of terminating; drive through its 12-step bound to reach the terminal.
    for _ in range(12):
        assert p.camp_recall_step(MAP, mem, FRAME) == []
    assert _flow(mem)['recall_verification']['status'] == 'dispatch_unconfirmed'
    assert not _flow(mem).get('recall_skip')
    assert _flow(mem)['retreat_rechecks']['ゼウス']['retry_after'] == mem['tick'] + 30
    # Cooldown applies to the named observation, while any other fresh camp is allowed.
    monkeypatch.setattr(p, 'own_camps', lambda _frame: [{'target': (80, 80), 'clipped': False}])
    actions = p.camp_recall_step(MAP, mem, FRAME)
    assert actions[0]['buttons'] == ['right', 'down']
    assert any(action['buttons'] == ['right'] for action in actions[1:])
    assert not _recall_owner(mem).get('retreat_recheck')


def test_matching_inputs_do_not_mark_camp_or_arrival_complete():
    mem = memory(); focus(mem)
    p.camp_recall_step(parse(status('ゼウス', main=False, hp=6)), mem, FRAME)
    trace = {'decision_id': 'new'}
    _recall_owner(mem).update(stage='await_dispatch', a_inputs=2, request_trace=trace)
    _journal(mem)['_recall_inputs'] = {'request_trace': trace, 'a_inputs': 2}
    assert p.camp_recall_step(MAP, mem, FRAME) == []
    # docich#4978: an accepted dispatch leaves the row due for the arrival read
    # (needs_observation), not parked as a failure.
    assert _flow(mem)['retreat_rechecks']['ゼウス']['status'] == 'needs_observation'
    assert _flow(mem)['recall_verification']['status'] == 'dispatched'
    assert _world(mem)['sorties']['old']['status'] == 'arrived'
    assert not _world(mem).get('garrison')


def test_named_flow_routes_main_menu_in_decide(monkeypatch):
    from docich import hanjuku_screen
    mem = memory(); p.camp_recall_step(MAP, mem, FRAME)
    monkeypatch.setattr(hanjuku_screen, 'parse', lambda *_a, **_k: main_menu())
    actions, updated = decide(FRAME, {'policy': mem}, run_identity=ID)
    assert actions in ([p.pad('a')], [p.pad('up')])
    assert _recall_owner(updated['policy'])['stage'] == 'recheck_pick'


def named_menu(mem):
    focus(mem)
    assert p.camp_recall_step(parse(status('ゼウス', main=False, hp=6)), mem, FRAME) == [p.pad('b')]
    # Owner 2026-11-19: the camp menu now targets いどう, so the confirming
    # input may be the cursor move toward that row instead of A on きかん.
    assert p.camp_recall_step(camp_menu(3), mem, FRAME) in ([p.pad('a')], [p.pad('up')])
    if _recall_owner(mem)['stage'] != 'dest':
        assert p.camp_recall_step(camp_menu(0), mem, FRAME) == [p.pad('a')]


FIGHT = Screen([], None, '', kind='battle')
PICKER = Screen([], None, '', kind='map_target', marker=(26, 66))


def _fight(mem, ally, ticks=3):
    mem['battle'] = {'ally': ally, 'enemy': 'タピオカ'}
    for _ in range(ticks):
        mem['tick'] += 1
        p.camp_recall_step(FIGHT, mem, FRAME)


def test_a_named_return_survives_another_generals_fight(monkeypatch):
    """g1754 2026-12-22 20:46, 20:58, 22:33: dropped at the first battle frame.
    The fight must not age the proof of who stands in the tent either."""
    monkeypatch.setattr(recall_flow, 'castle_roofs', lambda *_a, **_k: [])
    mem = memory(); named_menu(mem)
    _fight(mem, 'アニス', ticks=recall_flow.RECALL_LIMIT * 2)
    assert _recall_owner(mem)['stage'] == 'dest'
    mem['tick'] += 1
    assert p.camp_recall_step(PICKER, mem, FRAME) == []    # the record outlives the fight
    mem.pop('battle'); mem['tick'] += 1
    assert p.camp_recall_step(PICKER, mem, FRAME) == [p.pad('y')]
    assert _recall_owner(mem)['stage'] == 'dest'
    assert any(r['decision'] == 'camp_recall_picker_resumed' for r in mem['_records'])


def test_a_named_return_ends_when_the_general_himself_fights():
    mem = memory(); named_menu(mem)
    _fight(mem, 'ゼウス', ticks=1)
    assert not (_recall_owner(mem) or None)
    assert _flow(mem)['retreat_rechecks']['ゼウス']['status'] == 'needs_observation'


def test_a_named_return_restarts_when_only_the_field_comes_back():
    mem = memory(); named_menu(mem)
    _fight(mem, 'アニス')
    mem.pop('battle'); mem['tick'] += 1
    p.camp_recall_step(MAP, mem, FRAME)
    assert not (_recall_owner(mem) or None)
    assert _flow(mem)['retreat_rechecks']['ゼウス']['status'] == 'needs_observation'


def test_a_named_return_waits_out_the_fade_of_its_own_y(monkeypatch):
    monkeypatch.setattr(recall_flow, 'castle_roofs', lambda *_a, **_k: [])
    mem = memory(); named_menu(mem)
    _fight(mem, 'アニス')
    mem.pop('battle'); mem['tick'] += 1
    assert p.camp_recall_step(Screen([], None, '', kind='world_map'), mem, FRAME) == [p.pad('y')]
    for _ in range(recall_flow.VIEW_CLOSE_WAIT_TICKS):
        mem['tick'] += 1
        assert p.camp_recall_step(Screen([], None, '', kind='unknown'), mem, FRAME) == []
    mem['tick'] += 1
    assert p.camp_recall_step(PICKER, mem, FRAME) == [p.pad('y')]
    assert any(r['decision'] == 'camp_recall_picker_resumed' for r in mem['_records'])


def test_a_named_return_is_not_held_for_an_endless_fight(monkeypatch):
    monkeypatch.setattr(recall_flow, 'RECALL_HOLD_TICK_LIMIT', 5)
    mem = memory(); named_menu(mem)
    _fight(mem, 'アニス', ticks=6)
    assert not (_recall_owner(mem) or None)


@pytest.mark.parametrize('owner,button', [('own', 'a'), ('enemy', 'right'), (None, 'right')])
def test_real_owned_destination_remains_required_after_named_status(monkeypatch, owner, button):
    mem = memory(); named_menu(mem)
    x, y = p.chart.castles(1)['アルマムーン']; ox, oy = p.WORLD_MAP_OFFSET[1]
    monkeypatch.setattr(p, 'world_cursor', lambda *_: (x / 8 + ox, y / 8 + oy))
    monkeypatch.setattr(p, 'world_flags', lambda _frame, _chapter: {'アルマムーン': owner} if owner else {})
    # Owner 2026-11-19: いどう経路の dest はピッカーを開かず、余計な
    # world_map はBで閉じるだけに留める。
    actions = p.camp_recall_step(Screen([], None, '', kind='world_map'), mem, FRAME)
    assert actions in ([p.pad('b')], [p.pad('right')], [p.pad('a'), {'type': 'wait', 'ms': 700}, p.pad('a')])
    assert _recall_owner(mem)['stage'] in ('dest', 'await_dispatch')
    assert _flow(mem)['retreat_rechecks']['ゼウス']['status'] == 'needs_observation'


def test_nameless_local_picker_does_not_borrow_an_owned_roof(monkeypatch):
    mem = memory(); named_menu(mem)
    monkeypatch.setattr(p, 'castle_roofs', lambda _frame: [{'kind': 'own', 'target': (26, 66), 'clipped': False}])
    # Owner 2026-11-21: 名前なしでも goal が解決できれば先にYジャンプ(RECALL)
    # で測定済みの自城へ戻り、目の前の屋根を借りて確定しない。
    assert p.camp_recall_step(Screen([], None, '', kind='map_target', marker=(26, 66)), mem, FRAME) == [
        p.pad('y')]
    assert (mem.get('y_jump') or {}).get('step') == 'RECALL'
    assert _flow(mem)['retreat_rechecks']['ゼウス']['status'] == 'needs_observation'


def test_lost_status_proof_never_reaches_destination_confirmation():
    mem = memory(); named_menu(mem); (_recall_owner(mem)).pop('named_status')
    assert p.camp_recall_step(camp_menu(3), mem, FRAME) == [p.pad('b')]
    assert not (_recall_owner(mem) or None)


def test_queue_is_bounded_deduplicated_and_retries_have_a_finite_budget():
    from docich import hanjuku_camp_recheck as recheck, hanjuku_roster
    mem = memory()
    for n in range(hanjuku_roster.MAX_GENERALS + 4):
        recheck.capture(mem, {'ally': f'テスト{n}', 'ally_hp': 6, 'side': 'attack', 'hero_retreat': {'selected': 1}})
    assert len(_flow(mem)['retreat_rechecks']) == hanjuku_roster.MAX_GENERALS
    _flow(mem)['retreat_rechecks'] = {'ゼウス': _flow(mem)['retreat_rechecks']['ゼウス']}
    for n in range(recheck.ATTEMPT_LIMIT):
        mem['tick'] = 100 + 30 * n
        assert p.camp_recall_step(MAP, mem, FRAME) == [p.pad('x')]
        screen = main_menu(); screen.hand = None
        for _ in range(3): p.camp_recall_step(screen, mem, FRAME)
    assert _flow(mem)['retreat_rechecks']['ゼウス']['attempts'] == recheck.ATTEMPT_LIMIT
    assert _flow(mem)['retreat_rechecks']['ゼウス']['status'] == 'needs_observation'
    mem['tick'] += 30
    assert p.camp_recall_step(MAP, mem, Canvas().frame()) is None
    assert not (_recall_owner(mem) or None)


def test_changed_chapter_removes_the_queue():
    mem = memory()
    p._enter_chapter(mem, 2, reason='test', evidence='フーリック')
    assert not _flow(mem).get('retreat_rechecks')


def test_actual_picker_uses_the_existing_receipt_path():
    from test_hanjuku_camp_receipts import picker
    mem = memory(); mem['chapter'] = 2
    # Capture anew after the chapter change so the pending record belongs to it.
    from docich import hanjuku_camp_recheck as recheck
    recheck.capture(mem, {'ally': 'ゼウス', 'ally_hp': 6, 'side': 'attack', 'hero_retreat': {'selected': 1}})
    named_menu(mem)
    frame = picker(); screen = parse(frame, phase='field')
    assert p.camp_recall_step(screen, mem, frame) == [p.pad('a'), {'type': 'wait', 'ms': 700}, p.pad('a')]
    assert _recall_owner(mem)['stage'] == 'await_dispatch' and _recall_owner(mem)['goal'] == 'アルマムーン'
    assert p.camp_recall_step(screen, mem, frame) == []


def test_same_failed_camp_cannot_fall_immediately_into_anonymous_recall(monkeypatch):
    monkeypatch.setattr(camp_recheck, 'CAMP_HP_PROBE_ENABLED', False)  # retreat-flow test: probe is pinned off
    mem = memory(); named_menu(mem)
    _recall_owner(mem).update(stage='await_dispatch', steps=5, a_inputs=2)
    p.camp_recall_step(MAP, mem, FRAME)
    # docich#5665: the six-observation window demotes to a stale wait instead
    # of terminating; drive through its 12-step bound to reach the terminal.
    for _ in range(12):
        assert p.camp_recall_step(MAP, mem, FRAME) == []
    assert p.camp_recall_step(MAP, mem, FRAME) is None
    assert not (_recall_owner(mem) or None) and not _flow(mem).get('recall_skip')
    mem['tick'] += 30
    assert p.camp_recall_step(MAP, mem, FRAME) == [p.pad('x')]
    assert _recall_owner(mem)['retreat_recheck']
    assert not _recall_owner(mem).get('named_status')


def test_two_roofs_keep_the_same_failed_camp_backoff_when_map_animates(monkeypatch):
    monkeypatch.setattr(camp_recheck, 'CAMP_HP_PROBE_ENABLED', False)  # retreat-flow test: probe is pinned off
    mem = memory()
    monkeypatch.setattr(p, 'castle_roofs', lambda _frame: [
        {'kind': 'own', 'target': (90, 90)}, {'kind': 'enemy', 'target': (180, 90)}])
    named_menu(mem); _recall_owner(mem).update(stage='await_dispatch', steps=5, a_inputs=2)
    p.camp_recall_step(MAP, mem, FRAME)
    # docich#5665: the six-observation window demotes to a stale wait instead
    # of terminating; drive through its 12-step bound to reach the terminal.
    for _ in range(12):
        assert p.camp_recall_step(MAP, mem, FRAME) == []
    rgb = bytearray(FRAME.rgb); rgb[0:3] = b'\x00\x00\x00'
    from docich.hanjuku_pixels import Frame
    changed = Frame(FRAME.width, FRAME.height, bytes(rgb))
    assert p.camp_recall_step(MAP, mem, changed) is None
    assert not (_recall_owner(mem) or None)


def test_a_fight_over_the_picker_keeps_the_return_but_not_the_input(monkeypatch):
    """Combat still gets its own input; the kept return never steers a field."""
    from docich import hanjuku_screen
    mem = memory(); named_menu(mem)
    monkeypatch.setattr(hanjuku_screen, 'parse', lambda *_a, **_k: Screen([], None, '', kind='battle'))
    monkeypatch.setattr(p, 'defender_egg_pending_step', lambda *_a: [p.pad('b')])
    actions, updated = decide(FRAME, {'policy': mem}, run_identity=ID)
    assert actions == [p.pad('b')]
    policy = updated['policy']
    assert policy['flow']['recall']['stage'] == 'dest' and policy['flow']['recall']['battle_return']
    policy['tick'] += 1
    assert p.camp_recall_step(MAP, policy, FRAME) == []
    assert not _recall_owner(policy)
    assert policy['flow']['retreat_rechecks']['ゼウス']['status'] == 'needs_observation'


def test_foreground_preemption_invalidates_status_before_other_policy_input(monkeypatch):
    from docich import hanjuku_screen
    mem = memory(); focus(mem)
    p.camp_recall_step(parse(status('ゼウス', main=False, hp=6)), mem, FRAME)
    assert _recall_owner(mem)['stage'] != 'dest'
    monkeypatch.setattr(hanjuku_screen, 'parse', lambda *_a, **_k: Screen([], None, '', kind='battle'))
    monkeypatch.setattr(p, 'defender_egg_pending_step', lambda *_a: [p.pad('b')])
    actions, updated = decide(FRAME, {'policy': mem}, run_identity=ID)
    assert actions == [p.pad('b')]
    assert not (updated['policy'].get('flow') or {}).get('recall')
    assert not (updated['policy'].get('flow') or {}).get('camp_recheck')
    assert updated['policy']['flow']['retreat_rechecks']['ゼウス']['status'] == 'needs_observation'
    updated['policy']['tick'] += 30
    assert p.camp_recall_step(MAP, updated['policy'], FRAME) == [p.pad('x')]
    assert not (updated['policy'].get('flow') or {}).get('recall', {}).get('named_status')
    assert not (updated['policy'].get('flow') or {}).get('camp_recheck', {}).get('named_status')


def test_a_new_pending_record_cannot_reauthorize_an_old_ui_episode():
    from docich import hanjuku_camp_recheck as recheck
    mem = memory(); named_menu(mem)
    mem['tick'] += 1
    recheck.capture(mem, {'ally': 'ゼウス', 'ally_hp': 6, 'side': 'attack', 'hero_retreat': {'selected': 1}})
    assert p.camp_recall_step(camp_menu(3), mem, FRAME) == [p.pad('b')]
    assert not (_recall_owner(mem) or None)
    assert _flow(mem)['retreat_rechecks']['ゼウス']['attempts'] == 0


def test_named_status_has_a_finite_freshness_budget():
    mem = memory(); named_menu(mem); mem['tick'] += p.RECALL_LIMIT + 1
    assert p.camp_recall_step(camp_menu(3), mem, FRAME) == [p.pad('b')]
    assert not (_recall_owner(mem) or None)


def test_changed_view_cannot_send_an_exhausted_actor_through_anonymous_recall(monkeypatch):
    monkeypatch.setattr(camp_recheck, 'CAMP_HP_PROBE_ENABLED', False)  # retreat-flow test: probe is pinned off
    mem = memory(); _flow(mem)['retreat_rechecks']['ゼウス'].update(attempts=3)
    # A different camera/current tent has no durable identity yet.
    monkeypatch.setattr(p, 'own_camps', lambda _frame: [{'target': (90, 90), 'clipped': False}])
    changed_map = Screen([], None, '', kind='map', cursor=(90, 90))
    assert p.camp_recall_step(changed_map, mem, FRAME) == [p.pad('a')]
    assert not _recall_owner(mem).get('retreat_recheck')
    # It must read the real occupant before choosing いどう.
    assert p.camp_recall_step(camp_menu(1), mem, FRAME) == [p.pad('a')]
    assert p.camp_recall_step(parse(status('ゼウス', main=False, hp=6)), mem, FRAME) == [p.pad('b')]
    assert not (_recall_owner(mem) or None)
    assert _flow(mem)['retreat_rechecks']['ゼウス']['attempts'] == 3
    assert _flow(mem)['retreat_rechecks']['ゼウス']['status'] == 'needs_observation'
    assert p.camp_recall_step(changed_map, mem, FRAME) is None


def test_a_blocked_occupant_holds_only_that_tent_when_the_view_keeps_changing(monkeypatch):
    """g1097 07:28: an animated roofless view defeated the same-view suppression.

    The tent was reopened every 7.5 seconds until the anonymous budget ran out,
    and each pass kept the map away from the sortie orders.
    """
    monkeypatch.setattr(camp_recheck, 'CAMP_HP_PROBE_ENABLED', False)  # retreat-flow test: probe is pinned off
    mem = memory(); _flow(mem)['retreat_rechecks']['ゼウス'].update(attempts=3)
    monkeypatch.setattr(p, 'own_camps', lambda _frame: [{'target': (90, 90), 'clipped': False}])
    changed_map = Screen([], None, '', kind='map', cursor=(90, 90))
    assert p.camp_recall_step(changed_map, mem, FRAME) == [p.pad('a')]
    p.camp_recall_step(camp_menu(1), mem, FRAME)
    p.camp_recall_step(parse(status('ゼウス', main=False, hp=6)), mem, FRAME)

    from docich.hanjuku_pixels import Frame
    rgb = bytearray(FRAME.rgb); rgb[0:3] = b'\x00\x00\x00'
    animated = Frame(FRAME.width, FRAME.height, bytes(rgb))
    assert p.camp_recall_step(changed_map, mem, animated) is None
    assert not (_recall_owner(mem) or None)
    assert _flow(mem)['retreat_anonymous_budget']['reads'] == 1

    monkeypatch.setattr(p, 'own_camps', lambda _frame: [{'target': (200, 90), 'clipped': False}])
    assert p.camp_recall_step(Screen([], None, '', kind='map', cursor=(200, 90)), mem, animated) == [p.pad('a')]


def test_reading_a_waiting_actor_on_its_own_tent_recalls_it_at_once(monkeypatch):
    """g1097 07:28: the wait only exists to retry the tent the read just proved.

    Refusing it pushed ``retry_after`` out on every pass, so グレナデン's named
    retry never came due while the tent reopened beneath it.
    """
    monkeypatch.setattr(camp_recheck, 'CAMP_HP_PROBE_ENABLED', False)  # retreat-flow test: probe is pinned off
    mem = memory()
    _flow(mem)['retreat_rechecks']['ゼウス'].update(attempts=1, retry_after=mem['tick'] + 30)
    monkeypatch.setattr(p, 'own_camps', lambda _frame: [{'target': (90, 90), 'clipped': False}])
    changed_map = Screen([], None, '', kind='map', cursor=(90, 90))
    assert p.camp_recall_step(changed_map, mem, FRAME) == [p.pad('a')]
    assert p.camp_recall_step(camp_menu(1), mem, FRAME) == [p.pad('a')]
    assert p.camp_recall_step(parse(status('ゼウス', main=False, hp=6)), mem, FRAME) == [p.pad('b')]
    assert _recall_owner(mem)['general'] == 'ゼウス' and _recall_owner(mem)['retreat_recheck'] is True
    assert _recall_owner(mem)['named_status']['general'] == 'ゼウス'
    assert _flow(mem)['retreat_rechecks']['ゼウス']['attempts'] == 2


def test_anonymous_actual_other_actor_can_return_without_resetting_blocked_actor(monkeypatch):
    mem = memory(); _flow(mem)['retreat_rechecks']['ゼウス'].update(attempts=3)
    monkeypatch.setattr(p, 'own_camps', lambda _frame: [{'target': (90, 90), 'clipped': False}])
    changed_map = Screen([], None, '', kind='map', cursor=(90, 90))
    assert p.camp_recall_step(changed_map, mem, FRAME) == [p.pad('a')]
    assert p.camp_recall_step(camp_menu(1), mem, FRAME) == [p.pad('a')]
    assert p.camp_recall_step(parse(status('ヴィーナス', main=False, hp=6)), mem, FRAME) == [p.pad('b')]
    assert _recall_owner(mem)['general'] == 'ヴィーナス'
    # Owner 2026-11-19: the camp menu now targets いどう, so the confirming
    # input may be the cursor move toward that row instead of A on きかん.
    assert p.camp_recall_step(camp_menu(3), mem, FRAME) in ([p.pad('a')], [p.pad('up')])
    assert _flow(mem)['retreat_rechecks']['ゼウス']['attempts'] == 3
    assert _flow(mem)['retreat_rechecks']['ゼウス']['status'] == 'needs_observation'


def test_anonymous_checked_other_actor_uses_owned_picker_without_resetting_named_budget(monkeypatch):
    mem = memory(); _flow(mem)['retreat_rechecks']['ゼウス'].update(attempts=3)
    p.camp_recall_step(MAP, mem, FRAME)
    p.camp_recall_step(camp_menu(1), mem, FRAME)
    p.camp_recall_step(parse(status('ヴィーナス', main=False, hp=6)), mem, FRAME)
    p.camp_recall_step(camp_menu(3), mem, FRAME)
    x, y = p.chart.castles(1)['アルマムーン']; ox, oy = p.WORLD_MAP_OFFSET[1]
    monkeypatch.setattr(p, 'world_cursor', lambda *_: (x / 8 + ox, y / 8 + oy))
    monkeypatch.setattr(p, 'world_flags', lambda _frame, _chapter: {'アルマムーン': 'own'})
    assert p.camp_recall_step(Screen([], None, '', kind='world_map'), mem, FRAME) in (None, [p.pad('a'), {'type': 'wait', 'ms': 700}, p.pad('a')])
    assert _flow(mem)['retreat_rechecks']['ゼウス']['attempts'] == 3


def test_roof_view_backoff_survives_state_json_roundtrip(monkeypatch):
    monkeypatch.setattr(camp_recheck, 'CAMP_HP_PROBE_ENABLED', False)  # retreat-flow test: probe is pinned off
    import json
    mem = memory()
    monkeypatch.setattr(p, 'castle_roofs', lambda _frame: [
        {'kind': 'own', 'target': (90, 90)}, {'kind': 'enemy', 'target': (180, 90)}])
    named_menu(mem); _recall_owner(mem).update(stage='await_dispatch', steps=5, a_inputs=2)
    p.camp_recall_step(MAP, mem, FRAME)
    # docich#5665: the six-observation window demotes to a stale wait instead
    # of terminating; drive through its 12-step bound to reach the terminal.
    for _ in range(12):
        assert p.camp_recall_step(MAP, mem, FRAME) == []
    mem = json.loads(json.dumps(mem))
    rgb = bytearray(FRAME.rgb); rgb[0:3] = b'\x00\x00\x00'
    from docich.hanjuku_pixels import Frame
    assert p.camp_recall_step(MAP, mem, Frame(FRAME.width, FRAME.height, bytes(rgb))) is None


def test_anonymous_status_does_not_switch_an_intended_hero_to_another_actor():
    mem = memory(); _flow(mem)['retreat_rechecks']['ゼウス'].update(attempts=3)
    assert p.camp_recall_step(MAP, mem, FRAME) == [p.pad('a')]
    assert p.camp_recall_step(camp_menu(1), mem, FRAME) == [p.pad('a')]
    _recall_owner(mem)['hero'] = True  # a tagged anonymous owner still validates its intended hero
    assert p.camp_recall_step(parse(status('ヴィーナス', main=False, hp=6)), mem, FRAME) == [p.pad('b')]
    assert not (_recall_owner(mem) or None)
    assert _flow(mem)['retreat_rechecks']['ゼウス']['attempts'] == 3


def test_changing_unanchored_views_cannot_scan_an_exhausted_actor_forever(monkeypatch):
    monkeypatch.setattr(camp_recheck, 'CAMP_HP_PROBE_ENABLED', False)  # retreat-flow test: probe is pinned off
    from docich.hanjuku_pixels import Frame
    from docich import hanjuku_roster
    mem = memory(); _flow(mem)['retreat_rechecks']['ゼウス'].update(attempts=3)
    monkeypatch.setattr(p, 'own_camps', lambda _frame: [{'target': (26, 66), 'clipped': False}])
    def changed(n):
        rgb = bytearray(FRAME.rgb); rgb[0:3] = bytes((n + 1, 0, 0))
        return Frame(FRAME.width, FRAME.height, bytes(rgb))
    for n in range(hanjuku_roster.MAX_GENERALS):
        frame = changed(n)
        assert p.camp_recall_step(MAP, mem, frame) == [p.pad('a')]
        assert p.camp_recall_step(camp_menu(1), mem, frame) == [p.pad('a')]
        assert p.camp_recall_step(parse(status('ゼウス', main=False, hp=6)), mem, frame) == [p.pad('b')]
        _flow(mem).pop('recall_skip', None)  # the budget is the bound once every hold has run out
    assert _flow(mem)['retreat_anonymous_budget']['reads'] == hanjuku_roster.MAX_GENERALS
    for n in range(4):
        assert p.camp_recall_step(MAP, mem, changed(n + hanjuku_roster.MAX_GENERALS)) is None
    assert len(_flow(mem)['retreat_rechecks']) == 1
    assert _flow(mem)['retreat_rechecks']['ゼウス']['attempts'] == 3
    assert _flow(mem)['retreat_rechecks']['ゼウス']['status'] == 'needs_observation'
    assert not (_recall_owner(mem) or None) and not _flow(mem).get('recall_skip')


def test_an_old_anonymous_menu_without_current_tent_cannot_adopt_the_named_queue():
    mem = memory()
    _flow(mem)['recall'] = {'stage': 'menu', 'steps': 0, 'target': [26, 66]}
    assert p.camp_recall_step(camp_menu(1), mem, FRAME) == [p.pad('b')]
    assert p.camp_recall_step(parse(status('ゼウス', main=False, hp=6)), mem, FRAME) is None
    assert not (_recall_owner(mem) or None)
    assert _flow(mem)['retreat_rechecks']['ゼウス']['attempts'] == 0
    assert _flow(mem)['retreat_rechecks']['ゼウス']['status'] == 'needs_observation'
    assert not any(r.get('resulting_event') == 'named_camp_observed' for r in mem['_records'])


@pytest.mark.parametrize('name', ['', 'a' * 33, 'ゼ ウス', 'ゼ\nウス', 'ゼ\ufffdウス', 123])
def test_hotload_rejects_unclean_actor_names(name):
    from docich import hanjuku_camp_recheck as recheck
    mem = memory(); row = deepcopy(_flow(mem)['retreat_rechecks']['ゼウス'])
    _flow(mem)['retreat_rechecks'] = {name: row}
    assert recheck._scope(mem) == {}
    assert not _flow(mem).get('retreat_rechecks')


@pytest.mark.parametrize('change', [{'chapter': True}, {'chapter': '1'}, {'chapter': 2},
    {'tick': True}, {'tick': -1}, {'tick': '100'}, {'tick': 101},
    {'retry_after': False}, {'retry_after': -1}, {'retry_after': '100'}, {'retry_after': 99},
    {'attempts': True}, {'attempts': -1}, {'attempts': '0'}, {'attempts': 4},
    {'status': 'arrived'}, {'status': None}, {'status': []}, {'status': {}}, {'identity': {**ID, 'generation': 2}},
    {'identity': {**ID, 'generation': True}}, {'identity': {**ID, 'generation': 1.0}},
    {'identity': {k: v for k, v in ID.items() if k != 'lease_id'}}])
def test_hotload_rejects_malformed_rows_without_restoring_arrival_or_inventory(change):
    from docich import hanjuku_camp_recheck as recheck
    mem = memory(); _flow(mem)['retreat_rechecks']['ゼウス'].update(change)
    assert recheck._scope(mem) == {}
    assert not _flow(mem).get('retreat_rechecks')
    assert not _world(mem).get('garrison') and not mem.get('house_eggs')
    assert _world(mem)['sorties']['old']['status'] == 'arrived'


@pytest.mark.parametrize('value', [None, [], ['ゼウス'], 'bad', {'ゼウス': None}])
def test_malformed_hotload_queue_stays_unknown(value):
    from docich import hanjuku_camp_recheck as recheck
    mem = memory(); _flow(mem)['retreat_rechecks'] = value
    assert recheck._scope(mem) == {}
    assert not _world(mem).get('garrison')


def test_hotload_oversized_valid_queue_is_bounded_before_any_work():
    from docich import hanjuku_camp_recheck as recheck, hanjuku_roster
    mem = memory(); row = _flow(mem)['retreat_rechecks']['ゼウス']
    _flow(mem)['retreat_rechecks'] = {f'テスト{n}': deepcopy(row) for n in range(64)}
    bounded = recheck._scope(mem)
    assert len(bounded) == hanjuku_roster.MAX_GENERALS
    assert len(_flow(mem)['retreat_rechecks']) == hanjuku_roster.MAX_GENERALS
    assert not (_recall_owner(mem) or None) and not _world(mem).get('garrison')


def test_main_status_fallback_field_does_not_authorize_a_camp_return():
    from docich import hanjuku_house
    mem = memory(); focus(mem)
    screen = parse(status('ゼウス', main=True, castle=False, hp=6))
    screen.text = screen.text.replace('いどうしています', '')
    info = hanjuku_house.general_status(screen)
    assert info['location'] == 'field' and not info['location_observed']
    assert p.camp_recall_step(screen, mem, FRAME) == [p.pad('b')]
    assert not (_recall_owner(mem) or None)
    assert _flow(mem)['retreat_rechecks']['ゼウス']['status'] == 'needs_observation'


def test_actual_field_panel_without_a_location_phrase_is_grounded_in_current_tent():
    from docich import hanjuku_house
    mem = memory(); focus(mem)
    screen = parse(status('ゼウス', main=False, hp=6))
    info = hanjuku_house.general_status(screen)
    assert info['location'] == 'field' and not info['location_observed']
    assert p.camp_recall_step(screen, mem, FRAME) == [p.pad('b')]
    # Owner 2026-11-19: the camp menu now targets いどう, so the confirming
    # input may be the cursor move toward that row instead of A on きかん.
    assert p.camp_recall_step(camp_menu(3), mem, FRAME) in ([p.pad('a')], [p.pad('up')])
    if _recall_owner(mem)['stage'] != 'dest':
        assert p.camp_recall_step(camp_menu(0), mem, FRAME) == [p.pad('a')]
    assert _recall_owner(mem)['stage'] == 'dest'
    assert not _world(mem).get('garrison') and not mem.get('house_eggs')


@pytest.mark.parametrize('start_ui', [False, True])
@pytest.mark.parametrize('kind,text', [('name_entry', ''), ('text', 'ゼウスがはいかにくわわった!'),
                                     ('text', 'ゼウスがはいかにくわわった！')])
def test_new_name_or_join_observation_drops_old_intent_and_ui_immediately(start_ui, kind, text):
    mem = memory()
    if start_ui: named_menu(mem)
    _flow(mem)['retreat_anonymous_budget'] = {'key': {}, 'reads': 31}
    assert p.camp_recall_step(Screen([], None, text, kind=kind), mem, FRAME) is None
    assert not (_recall_owner(mem) or None) and not _flow(mem).get('retreat_rechecks')
    assert not _flow(mem).get('retreat_anonymous_budget') and not _world(mem).get('garrison')
    assert not any(r.get('resulting_event') in ('arrival_confirmed', 'dead') for r in mem['_records'])


def test_later_observed_zero_hp_invalidates_that_actors_old_intent_without_claiming_death():
    mem = memory(); named_menu(mem)
    mem['battle'] = {'ally': 'ゼウス', 'enemy': 'タピオカ', 'ally_hp': 0, 'enemy_hp': 35,
                     'away': 1, 'side': 'attack', 'cards_used': []}
    p.battle_end(mem, 'map')
    assert not (_recall_owner(mem) or None) and not _flow(mem).get('retreat_rechecks')
    assert p.summary(mem)['generals_lost'] is None
    assert not any(r.get('resulting_event') in ('arrival_confirmed', 'dead') for r in mem['_records'])


def test_another_actors_zero_hp_does_not_erase_the_pending_named_actor():
    from docich import hanjuku_camp_recheck as recheck
    mem = memory()
    recheck.capture(mem, {'ally': 'ヴィーナス', 'side': 'attack', 'ally_hp': 0})
    assert _flow(mem)['retreat_rechecks']['ゼウス']['status'] == 'needs_observation'


def test_name_handler_is_not_delayed_by_an_old_recheck(monkeypatch):
    from docich import hanjuku_screen
    mem = memory(); named_menu(mem)
    called = []
    monkeypatch.setattr(hanjuku_screen, 'parse', lambda *_a, **_k: Screen([], None, '', kind='name_entry'))
    def name_step(_screen, observed):
        called.append(observed)
        assert not observed.get('recall') and not observed.get('retreat_rechecks')
        return [p.pad('b')]
    monkeypatch.setattr(p, 'name_step', name_step)
    actions, updated = decide(FRAME, {'policy': mem}, run_identity=ID)
    assert actions == [p.pad('b')] and len(called) == 1
    assert not (updated['policy'].get('flow') or {}).get('retreat_anonymous_budget')


def test_repeated_new_name_observations_do_not_reclaim_an_already_removed_intent():
    from docich import hanjuku_camp_recheck as recheck
    mem = memory()
    recheck.interrupt(Screen([], None, '', kind='name_entry'), mem)
    count = sum(r['decision'] == 'retreat_recheck_invalidated' for r in mem['_records'])
    assert count == 1
    recheck.interrupt(Screen([], None, '', kind='name_entry'), mem)
    assert sum(r['decision'] == 'retreat_recheck_invalidated' for r in mem['_records']) == count


def panel_over_map(*, selected=None, main=False):
    """Synthetic measured panel/cursor pixels; not a captured incident frame."""
    c = Canvas((40, 140, 40))
    panel = status('ゼウス', main=main, hp=6)
    if selected is None:
        for y in range(16, 136):
            for x in range(8, 128 if not main else 144):
                c.put(x, y, panel.pixel(x, y))
    else:
        for i, label in enumerate(('いどう', 'ステータス', 'キャンプ', 'きかん')):
            c.text(80, 39 + 16 * i, label)
        c.hand(58, 33 + 16 * selected)
    # A fully measured white bracket outside the foreground panel remains
    # independently detectable. Its presence must not make this a bare map.
    x, y = 200, 150
    for yy in (y + 1, y + 14):
        for xx in (*range(x + 2, x + 5), *range(x + 11, x + 14)):
            c.put(xx, yy, (255, 255, 255))
    for yy in (y + 2, y + 3, y + 4):
        c.put(x + 1, yy, (255, 255, 255))
    return c.frame()


@pytest.mark.parametrize('selected,main', [(1, False), (None, False), (None, True)])
def test_measured_recall_panels_outrank_a_visible_background_map_cursor(selected, main):
    from docich.hanjuku_bot import classify
    frame = panel_over_map(selected=selected, main=main)
    screen = parse(frame, phase=classify(frame))
    assert screen.cursor == (200, 150)
    assert screen.kind == 'text'


@pytest.mark.parametrize('owner', ['named', 'anonymous', 'house'])
def test_decide_reads_status_then_returns_to_kikan_with_a_background_map_cursor(owner):
    from test_hanjuku_house import memory as house_memory
    if owner == 'house':
        mem = house_memory('field_status', returning=True)
    else:
        mem = memory('ヴィーナス' if owner == 'anonymous' else 'ゼウス')
        if owner == 'anonymous':
            _flow(mem)['retreat_rechecks']['ヴィーナス']['attempts'] = 3
        else:
            assert p.camp_recall_step(MAP, mem, FRAME) == [p.pad('x')]
            assert p.camp_recall_step(main_menu(), mem, FRAME) == [p.pad('a')]
            assert p.camp_recall_step(parse(roster(selected=1)), mem, FRAME) == [p.pad('select')]
        assert p.camp_recall_step(MAP, mem, FRAME) == [p.pad('a')]
    mem['survey_run_identity'] = dict(ID)
    state = {'policy': mem}

    actions, state = decide(panel_over_map(selected=1), state, run_identity=ID)
    assert actions in ([p.pad('a')], [p.pad('up')])
    actions, state = decide(panel_over_map(), state, run_identity=ID)
    assert actions == [p.pad('b')]
    if owner == 'house':
        assert _state_flow(state['policy'])['house']['phase'] == 'unit_move'
    else:
        assert _recall_owner(state['policy'])['stage'] == 'recheck_close'
        assert _recall_owner(state['policy'])['general'] == 'ゼウス'

    actions, state = decide(panel_over_map(selected=1), state, run_identity=ID)
    assert actions in ([p.pad('down')], [p.pad('up')],
                       [p.pad('down'), {'type': 'wait', 'ms': 40}, p.pad('down')],
                       [p.pad('up'), {'type': 'wait', 'ms': 40}, p.pad('up')])
    actions, state = decide(panel_over_map(selected=2), state, run_identity=ID)
    assert actions in ([p.pad('down')], [p.pad('up')],
                       [p.pad('down'), {'type': 'wait', 'ms': 40}, p.pad('down')],
                       [p.pad('up'), {'type': 'wait', 'ms': 40}, p.pad('up')])
    actions, state = decide(panel_over_map(selected=3), state, run_identity=ID)
    assert actions in ([p.pad('a')], [p.pad('up')])
    if owner == 'house':
        assert _state_flow(state['policy'])['house']['phase'] == 'return_view'
    else:
        assert _recall_owner(state['policy'])['stage'] in ('dest', 'menu')
        if owner == 'anonymous':
            assert state['policy']['flow']['retreat_rechecks']['ヴィーナス']['attempts'] == 3
    assert not state['policy'].get('garrison')


def test_decide_unread_status_over_map_closes_within_the_existing_read_budget():
    from docich.hanjuku_font import UNKNOWN
    from docich.hanjuku_bot import classify
    mem = memory(); focus(mem)
    mem.update(survey_run_identity=dict(ID), egg_uses={'ゼウス': 2})
    frame = panel_over_map()
    c = Canvas(); c.rgb = bytearray(frame.rgb)
    for y in range(111, 119):
        for x in range(48, 56):
            c.put(x, y, (16, 72, 57))
    c.tile(48, 111, 0x0123456789ABCDEF)
    unread = c.frame()
    screen = parse(unread, phase=classify(unread))
    assert screen.kind == 'text'
    assert UNKNOWN in next(row for row in screen.lines if row.y == 111).text
    state = {'policy': mem}
    for expected in ([], [], [p.pad('b')]):
        actions, state = decide(unread, state, run_identity=ID)
        assert actions == expected
    assert not (state['policy'].get('flow') or {}).get('recall')
    assert not (state['policy'].get('flow') or {}).get('camp_recheck')
    assert state['policy']['flow']['retreat_rechecks']['ゼウス']['attempts'] == 1
    assert state['policy']['egg_uses']['ゼウス'] == 2
    assert not state['policy'].get('garrison')


@pytest.mark.parametrize('cue,kind', [
    ('きりふだセレクト', 'card_select'),
    ('しゅつげきしますか', 'sortie_confirm'),
    ('たまごをつかうたいきゃく', 'battle_menu'),
    ('こうげきもうこうげきたまごをつかう', 'egg_battle_menu'),
    ('よろしいでっか', 'shop_quantity'),
])
def test_specific_foregrounds_still_outrank_a_background_status_panel(cue, kind):
    from docich.hanjuku_bot import classify
    c = Canvas(); c.rgb = bytearray(panel_over_map().rgb)
    c.text(16, 183, cue)
    frame = c.frame()
    assert parse(frame, phase=classify(frame)).kind == kind


@pytest.mark.parametrize('label', ['ステータス', 'しょうぐん', 'HP'])
def test_isolated_status_words_do_not_turn_the_map_into_a_status_panel(label):
    from docich.hanjuku_bot import classify
    frame = panel_over_map()
    c = Canvas((40, 140, 40))
    c.text(16, 31, label)
    # Preserve the synthetic map bracket, with no complete foreground panel.
    for y in range(150, 166):
        for x in range(200, 216):
            c.put(x, y, frame.pixel(x, y))
    frame = c.frame()
    assert parse(frame, phase=classify(frame)).kind == 'map'


def camp_status_frame(name='ゼウス', phrase='キャンプしています', hp=6):
    from test_hanjuku_house import Canvas as StatusCanvas
    c = StatusCanvas(); c.rgb = bytearray(status(name, main=True, castle=False, hp=hp).rgb)
    for y in range(151, 159):
        for x in range(24, 232): c.put(x, y, (16, 72, 57))
    c.text(24, 151, phrase)
    return c.frame()


def camp_memory():
    return {'chapter': 1, 'tick': 100, '_run_identity': deepcopy(ID),
            'survey_run_identity': deepcopy(ID), '_records': []}


def test_decide_current_camp_status_enqueues_offscreen_actor_without_a_retreat_selection():
    mem = camp_memory()
    _, updated = decide(camp_status_frame(), {'policy': mem}, run_identity=ID)
    row = updated['policy']['flow']['retreat_rechecks']['ゼウス']
    assert row['trigger'] == 'observed_camp_status' and row['attempts'] == 0
    assert not row.get('camp_observation') and not row.get('target')
    assert not updated['policy'].get('garrison')


def test_offscreen_camp_discovery_named_status_return_and_current_castle_observation(monkeypatch):
    from docich import hanjuku_camp_recheck as c
    mem = camp_memory(); c.observe_camp_status(parse(camp_status_frame()), mem)
    empty = Canvas().frame()
    assert p.own_camps(empty) == []
    assert p.camp_recall_step(MAP, mem, empty) == [p.pad('x')]
    assert p.camp_recall_step(main_menu(), mem, empty) == [p.pad('a')]
    assert p.camp_recall_step(parse(roster(selected=1)), mem, empty) == [p.pad('select')]
    assert p.camp_recall_step(MAP, mem, empty) == []  # camera transition, no blind A
    shifted = Canvas()
    for y in range(64, 84):
        for x in range(24, 44): shifted.put(x + 64, y + 24, FRAME.pixel(x, y))
    frame = shifted.frame(); focused = Screen([], None, '', kind='map', cursor=(90, 90))
    assert p.camp_recall_step(focused, mem, frame) == [p.pad('a')]
    assert _recall_owner(mem)['target'] == [90, 90]
    assert p.camp_recall_step(camp_menu(1), mem, frame) == [p.pad('a')]
    assert p.camp_recall_step(parse(status('ゼウス', main=False, hp=6)), mem, frame) == [p.pad('b')]
    # Owner 2026-11-19: the camp menu target is いどう (row 0); from きかん's
    # old row the confirming input is a cursor move, then A on row 0.
    assert p.camp_recall_step(camp_menu(3), mem, frame) in ([p.pad('a')], [p.pad('up')])
    if _recall_owner(mem)['stage'] != 'dest':
        assert p.camp_recall_step(camp_menu(0), mem, frame) == [p.pad('a')]
    x, y = p.chart.castles(1)['アルマムーン']; ox, oy = p.WORLD_MAP_OFFSET[1]
    monkeypatch.setattr(p, 'world_cursor', lambda *_: (x / 8 + ox, y / 8 + oy))
    monkeypatch.setattr(p, 'world_flags', lambda *_: {'アルマムーン': 'own'})
    assert p.camp_recall_step(Screen([], None, '', kind='world_map'), mem, frame) in (
        [p.pad('a'), {'type': 'wait', 'ms': 700}, p.pad('a')], [p.pad('b')])
    trace = {**ID, 'decision_id': f"{ID['runtime_id']}:{ID['generation']}:1", 'frame_sha256': 'a' * 64}
    _recall_owner(mem)['request_trace'] = trace
    _journal(mem)['_recall_inputs'] = {'request_trace': trace, 'a_inputs': 2}
    assert p.camp_recall_step(MAP, mem, empty) == []
    # docich#4978: accepted dispatch; the arrival read below still starts.
    assert _flow(mem)['recall_verification']['status'] == 'dispatched'
    mem['tick'] += c.RETRY_TICKS
    assert p.camp_recall_step(MAP, mem, empty) == [p.pad('x')]
    assert _recall_owner(mem)['arrival_check_only'] is True
    assert p.camp_recall_step(main_menu(), mem, empty) == [p.pad('a')]
    assert p.camp_recall_step(parse(roster(selected=1)), mem, empty) == [p.pad('a')]
    assert p.camp_recall_step(parse(status('ゼウス', main=True, castle=True, hp=6)), mem, empty) == [p.pad('b')]
    assert _flow(mem)['recall_verification']['status'] == 'in_castle_observed'
    assert not _flow(mem).get('retreat_rechecks') and not _world(mem).get('garrison')
    c.observe_camp_status(parse(camp_status_frame()), mem)
    assert not _flow(mem).get('retreat_rechecks')  # replayed old page cannot restart the return


def test_repeated_camp_status_cannot_reset_exhausted_search_or_anonymous_budget():
    import json
    from docich import hanjuku_camp_recheck as c
    mem = camp_memory(); screen = parse(camp_status_frame())
    c.observe_camp_status(screen, mem); created = _flow(mem)['retreat_rechecks']['ゼウス']['tick']
    empty = Canvas().frame()
    for n in range(c.ATTEMPT_LIMIT):
        assert p.camp_recall_step(MAP, mem, empty) == [p.pad('x')]
        assert p.camp_recall_step(main_menu(), mem, empty) == [p.pad('a')]
        assert p.camp_recall_step(parse(roster(selected=1)), mem, empty) == [p.pad('select')]
        for _ in range(c.READ_LIMIT - 1): assert p.camp_recall_step(MAP, mem, empty) == []
        assert p.camp_recall_step(MAP, mem, empty) == [p.pad('a')]   # bounded occluded-tent probe
        assert p.camp_recall_step(MAP, mem, empty) == []             # menu-render wait (bounded)
        assert p.camp_recall_step(MAP, mem, empty) == []             # non-camp answer defers finitely
        _flow(mem)['retreat_anonymous_budget'] = {'key': 'preserved', 'reads': 17}
        for _ in range(10):
            mem = json.loads(json.dumps(mem)); mem['tick'] += 1
            c.observe_camp_status(screen, mem)
        assert _flow(mem)['retreat_rechecks']['ゼウス']['attempts'] == n + 1
        assert _flow(mem)['retreat_rechecks']['ゼウス']['tick'] == created
        assert _flow(mem)['retreat_anonymous_budget'] == {'key': 'preserved', 'reads': 17}
        mem['tick'] += c.RETRY_TICKS
    assert p.camp_recall_step(MAP, mem, empty) is None
    assert not (_recall_owner(mem) or None)
    assert len([r for r in mem['_records'] if r['decision'] == 'camp_status_recall_pending']) == 1


@pytest.mark.parametrize('phrase', ['いどうしています', 'しろのなかにいます', 'キャンプしていま', 'キャンプしていません'])
def test_only_explicit_current_camp_phrase_can_start_discovery(phrase):
    from docich import hanjuku_camp_recheck as c
    mem = camp_memory(); c.observe_camp_status(parse(camp_status_frame(phrase=phrase)), mem)
    assert not _flow(mem).get('retreat_rechecks')


@pytest.mark.parametrize('change', ['dead', 'unread_name', 'unknown_hp', 'foreign_owner', 'chapter_unknown', 'run_unknown', 'other_foreground'])
def test_unconfirmed_camp_status_never_creates_an_actor_or_position(change):
    from docich import hanjuku_camp_recheck as c
    from docich.hanjuku_font import UNKNOWN, TextLine
    mem = camp_memory(); screen = parse(camp_status_frame(hp=0 if change == 'dead' else 6))
    if change == 'unread_name':
        row = next(r for r in screen.lines if r.y == 39)
        screen.lines[screen.lines.index(row)] = TextLine(39, tuple((x, UNKNOWN if x == 24 else ch) for x, ch in row.cells))
    elif change == 'unknown_hp': screen.lines = [r for r in screen.lines if r.y != 55]
    elif change == 'foreign_owner': _flow(mem)['recall'] = {'general': 'ヴィーナス'}
    elif change == 'chapter_unknown': mem['chapter'] = None
    elif change == 'run_unknown': mem['_run_identity'] = None
    elif change == 'other_foreground': screen.kind = 'shop_quantity'
    c.observe_camp_status(screen, mem)
    assert not _flow(mem).get('retreat_rechecks') and not _world(mem).get('garrison')


def test_cached_camp_information_without_a_current_panel_does_not_create_work():
    from docich import hanjuku_camp_recheck as c
    mem = camp_memory(); mem['house_eggs'] = {'ゼウス': {'camp_observed': True, 'observed_chapter': 1}}
    c.observe_camp_status(MAP, mem)
    assert not _flow(mem).get('retreat_rechecks')


@pytest.mark.parametrize('header', [None, {'chapter': 2}, {'chapter': True}])
def test_unknown_or_foreign_status_chapter_cannot_create_a_camp_intent(header):
    from docich import hanjuku_camp_recheck as c
    mem = camp_memory(); screen = parse(camp_status_frame()); screen.header = header
    c.observe_camp_status(screen, mem)
    assert not _flow(mem).get('retreat_rechecks')


def test_camp_status_preserves_the_existing_dispatch_and_arrival_budgets():
    from docich import hanjuku_camp_recheck as c
    mem = memory()
    row = _flow(mem)['retreat_rechecks']['ゼウス']
    row.update(attempts=3, arrival_reads=2, status='arrival_unconfirmed', retry_after=220)
    _flow(mem)['recall_verification'] = {**ID, 'identity': deepcopy(ID), 'chapter': 1,
                                 'general': 'ゼウス', 'input_sent': True, 'status': 'arrival_unconfirmed'}
    before = deepcopy(row); verification = deepcopy(_flow(mem)['recall_verification'])
    for _ in range(5): c.observe_camp_status(parse(camp_status_frame()), mem)
    assert _flow(mem)['retreat_rechecks']['ゼウス'] == before
    assert _flow(mem)['recall_verification'] == verification


def test_new_game_discards_old_camp_status_suppression_and_intent():
    from docich import hanjuku_camp_recheck as c
    mem = camp_memory(); c.observe_camp_status(parse(camp_status_frame()), mem)
    assert mem.get('camp_status_seen')
    c.interrupt(Screen([], None, '', kind='name_entry'), mem)
    assert not mem.get('camp_status_seen') and not _flow(mem).get('retreat_rechecks')


@pytest.mark.parametrize('hp', [6, 85])
def test_new_observed_departure_rearms_same_camp_status_once_after_castle(hp):
    import json
    from docich import hanjuku_camp_recheck as c
    mem = camp_memory()
    _, state = decide(camp_status_frame(hp=hp), {'policy': mem}, run_identity=ID)
    mem = state['policy']; first = _flow(mem)['retreat_rechecks']['ゼウス']['tick']
    # Complete the first named arrival check through the existing status route.
    _flow(mem)['recall'] = {'stage': 'recheck_roster_read', 'steps': 0, 'general': 'ゼウス',
                     'retreat_recheck': True, 'arrival_check_only': True,
                     'identity': deepcopy(ID), 'chapter': 1, 'recheck_tick': first,
                     'camp_episode': c._new_episode(mem)}
    _flow(mem)['recall_verification'] = {'general': 'ゼウス', 'identity': deepcopy(ID), 'chapter': 1,
                                  'input_sent': True, 'status': 'arrival_unconfirmed'}
    _, state = decide(status('ゼウス', main=True, castle=True, hp=hp), state, run_identity=ID)
    mem = state['policy']
    assert not _flow(mem).get('retreat_rechecks')
    assert _flow(mem)['recall_verification']['status'] == 'in_castle_observed'
    _, state = decide(camp_status_frame(hp=hp), state, run_identity=ID)
    assert not (state['policy'].get('flow') or {}).get('retreat_rechecks')  # old camp page alone
    # A plan / A-side en_route cache is insufficient. Observe this actor moving.
    mem = state['policy']; mem['tick'] = 200
    _world(mem)['sorties'] = {'new': {'general': 'ゼウス', 'status': 'en_route', 'tick': 200}}
    _, state = decide(camp_status_frame(hp=hp), state, run_identity=ID)
    assert not (state['policy'].get('flow') or {}).get('retreat_rechecks')
    _, state = decide(status('ゼウス', main=True, castle=False, hp=hp), state, run_identity=ID)
    _, state = decide(camp_status_frame(hp=hp), json.loads(json.dumps(state)), run_identity=ID)
    mem = state['policy']; row = _flow(mem)['retreat_rechecks']['ゼウス']
    assert row['tick'] > first and row['attempts'] == 0
    row.update(attempts=3, status='needs_observation')
    before = deepcopy(row)
    for _ in range(4):
        state = json.loads(json.dumps(state))
        _, state = decide(camp_status_frame(hp=hp), state, run_identity=ID)
    assert state['policy']['flow']['retreat_rechecks']['ゼウス'] == before


def test_source_absence_observation_rearms_only_the_new_departing_actor():
    from docich import hanjuku_camp_recheck as c
    from docich.hanjuku.flows.deploy import _verify_sortie_source
    from test_hanjuku_sortie_interruption import screen
    mem = camp_memory(); c.observe_camp_status(parse(camp_status_frame(hp=85)), mem)
    _flow(mem).pop('retreat_rechecks'); mem['tick'] = 200
    _world(mem)['sorties'] = {'new': {'general': 'ゼウス', 'source': 'アルマムーン',
                             'status': 'launched_unconfirmed', 'tick': 150}}
    assert _verify_sortie_source(screen('general_list', ['しょうぐんはおりません']), mem,
                                {'step': 'new'}) == [p.pad('b'), p.pad('b')]
    c.observe_camp_status(parse(camp_status_frame(hp=85)), mem)
    assert _flow(mem)['retreat_rechecks']['ゼウス']['tick'] == 200


@pytest.mark.parametrize('case', ['planned', 'cancelled', 'old', 'future', 'foreign', 'other_actor'])
def test_no_departure_receipt_can_rearm_camp_status(case):
    from docich import hanjuku_camp_recheck as c
    from docich.hanjuku.flows.deploy import _verify_sortie_source
    from test_hanjuku_sortie_interruption import screen
    mem = camp_memory(); c.observe_camp_status(parse(camp_status_frame(hp=85)), mem)
    _flow(mem).pop('retreat_rechecks'); mem['tick'] = 200
    _world(mem)['sorties'] = {'new': {'general': 'ヴィーナス' if case == 'other_actor' else 'ゼウス',
                             'source': 'アルマムーン', 'status': 'launched_unconfirmed',
                             'tick': 50 if case == 'old' else 201 if case == 'future' else 150}}
    if case == 'foreign': mem['_run_identity'] = {**ID, 'generation': 2}
    if case != 'planned':
        _verify_sortie_source(screen('general_list', ['ゼウス', 'どうし'] if case == 'cancelled'
                                    else ['しょうぐんはおりません']), mem, {'step': 'new'})
    if case == 'foreign': mem['_run_identity'] = deepcopy(ID)
    c.observe_camp_status(parse(camp_status_frame(hp=85)), mem)
    assert not _flow(mem).get('retreat_rechecks')


@pytest.mark.parametrize('return_kind,want', [('map', True), ('unknown', True),
                                           ('map_target', False), ('yes_no', False), ('battle', False)])
def test_new_target_request_needs_field_return_before_rearming_camp(monkeypatch, return_kind, want):
    import json
    from docich import hanjuku_camp_recheck as c
    from test_hanjuku_execution_binding import memory as execution_memory, confirm
    mem = execution_memory(); mem['tick'] = 100
    c.observe_camp_status(parse(camp_status_frame(hp=85)), mem)
    _flow(mem).pop('retreat_rechecks'); mem['tick'] = 200
    confirm(mem)
    _flow(mem)['sortie_attempt']['confirmation_tick'] = 200
    monkeypatch.setattr(p, 'nav_step', lambda *args, **kwargs: 'arrived')
    monkeypatch.setattr(p, '_target_roof_under_marker', lambda *args: True)
    monkeypatch.setattr(p, '_want_y_jump', lambda *args: False)
    assert p.target_step(Screen([], None, '', kind='map_target'), mem, None) == [p.pad('a')]
    c.observe_camp_status(parse(camp_status_frame(hp=85)), mem)
    assert not _flow(mem).get('retreat_rechecks')  # A alone
    trace = {'decision_id': 't', 'frame_sha256': 'e' * 64, 'planned_at': 1.0}
    _flow(mem)['departure_request']['request_trace'] = trace
    _journal(mem)['_departure_input'] = {'request_trace': trace, 'a_inputs': 1}
    mem = json.loads(json.dumps(mem)); mem['tick'] = 201
    p.observe_sortie_transition(Screen([], None, '', kind=return_kind), mem, 'map_target')
    if return_kind == 'unknown':
        p.observe_sortie_transition(MAP, mem, 'unknown')
    c.observe_camp_status(parse(camp_status_frame(hp=85)), mem)
    assert bool(_flow(mem).get('retreat_rechecks')) is want


def test_occluded_tent_under_focus_cursor_gets_one_bounded_probe(monkeypatch):
    """g1190: the SELECT focus lands the cursor on the named camp and its
    sprite covers the tent, so every named recheck failed 'tent != cursor'.
    Probe once with A: the camp menu then proves the spot itself."""
    from docich.hanjuku.os_layer import readers
    mem = memory()
    assert p.camp_recall_step(MAP, mem, FRAME) == [p.pad('x')]
    assert p.camp_recall_step(main_menu(), mem, FRAME) == [p.pad('a')]
    assert p.camp_recall_step(parse(roster(selected=1)), mem, FRAME) == [p.pad('select')]
    monkeypatch.setattr(readers, 'own_camps', lambda _frame: [])
    assert p.camp_recall_step(MAP, mem, FRAME) == []              # reads 1
    assert p.camp_recall_step(MAP, mem, FRAME) == []              # reads 2
    assert p.camp_recall_step(MAP, mem, FRAME) == [p.pad('a')]    # bounded probe
    record = next(r for r in mem['_records'] if r['decision'] == 'camp_focus_occluded_probe')
    assert record['observed_metric']['cursor'] == [26, 66]
    assert p.camp_recall_step(camp_menu(1), mem, FRAME) is not None
    state = (_recall_owner(mem) or None) or {}
    assert (state.get('camp_observation') or {}).get('origin') == 'named_focus_occluded'
    assert (state.get('camp_observation') or {}).get('target') == [26, 66]
    assert state.get('stage') == 'recheck_status'


def test_an_occluded_anonymous_opening_still_reads_the_occupant(monkeypatch):
    """g1754 2026-12-22 19:20, 20:48: the cursor covered the tent it had reached,
    so no receipt was bound and the opened menu was closed at once."""
    monkeypatch.setattr(camp_recheck, 'CAMP_HP_PROBE_ENABLED', False)
    mem = memory(); _flow(mem)['retreat_rechecks']['ゼウス'].update(attempts=1, retry_after=mem['tick'] + 30)
    monkeypatch.setattr(p, 'own_camps', lambda _frame: [])
    _flow(mem)['recall'] = {'stage': 'to_camp', 'steps': 0, 'target': [90, 90], 'last_seen': [90, 90]}
    assert p.camp_recall_step(Screen([], None, '', kind='map', cursor=(90, 90)), mem, FRAME) == [p.pad('a')]
    assert _recall_owner(mem)['occluded_enter'] is True
    assert p.camp_recall_step(camp_menu(1), mem, FRAME) == [p.pad('a')]
    assert _recall_owner(mem)['camp_observation']['origin'] == 'anonymous_occluded'
    assert p.camp_recall_step(parse(status('ゼウス', main=False, hp=6)), mem, FRAME) == [p.pad('b')]
    assert _recall_owner(mem)['named_status']['general'] == 'ゼウス'


def test_occluded_probe_on_a_non_camp_cell_defers_finitely(monkeypatch):
    from docich.hanjuku.os_layer import readers
    mem = memory()
    assert p.camp_recall_step(MAP, mem, FRAME) == [p.pad('x')]
    assert p.camp_recall_step(main_menu(), mem, FRAME) == [p.pad('a')]
    assert p.camp_recall_step(parse(roster(selected=1)), mem, FRAME) == [p.pad('select')]
    monkeypatch.setattr(readers, 'own_camps', lambda _frame: [])
    for _ in range(2): p.camp_recall_step(MAP, mem, FRAME)
    assert p.camp_recall_step(MAP, mem, FRAME) == [p.pad('a')]
    # Nothing camp-like under the cursor: one bounded menu-render wait,
    # then defer. No second probe.
    assert p.camp_recall_step(MAP, mem, FRAME) == []              # probe_reads 1
    assert p.camp_recall_step(MAP, mem, FRAME) == []              # bounded defer
    assert not (_recall_owner(mem) or None)
    assert _flow(mem)['retreat_rechecks']['ゼウス']['status'] == 'needs_observation'


def test_occluded_probe_on_a_fort_hands_over(monkeypatch):
    """g1190 93-1: every occluded probe opened a 砦 menu and deferred — a fort
    under the focus is the same location proof recheck_status accepts."""
    from docich.hanjuku.os_layer import readers
    from docich.hanjuku.flows import camp_recheck as cr
    mem = memory()
    assert p.camp_recall_step(MAP, mem, FRAME) == [p.pad('x')]
    assert p.camp_recall_step(main_menu(), mem, FRAME) == [p.pad('a')]
    assert p.camp_recall_step(parse(roster(selected=1)), mem, FRAME) == [p.pad('select')]
    monkeypatch.setattr(readers, 'own_camps', lambda _frame: [])
    for _ in range(2): p.camp_recall_step(MAP, mem, FRAME)
    assert p.camp_recall_step(MAP, mem, FRAME) == [p.pad('a')]    # bounded probe
    handed = {}
    def _fake_handover(screen, m, state, frame, enter):
        handed['ok'] = True
        return [p.pad('b')]
    monkeypatch.setattr(cr, '_hand_over_to_fort', _fake_handover)
    monkeypatch.setattr(readers, 'is_fort_menu', lambda _screen: True)
    assert p.camp_recall_step(parse(camp_status_frame(hp=85)), mem, FRAME) == [p.pad('b')]
    assert handed.get('ok')


def test_a_gather_goal_may_confirm_the_local_picker(monkeypatch):
    # Owner 2026-11-15: in the boss phase every camp gathers at the last
    # castle through the いどう field marker. The recheck used to defer every
    # deliver-stale map_target; a deliberate gather goal must reach the
    # recall's own marker confirmation instead.
    mem = memory(); named_menu(mem)
    _recall_owner(mem)['gather'] = 'アルマムーン'
    _recall_owner(mem)['goal'] = 'アルマムーン'
    monkeypatch.setattr(p, 'castle_roofs', lambda _frame: [{'kind': 'own', 'target': (26, 66), 'clipped': False}])
    actions = p.camp_recall_step(Screen([], None, '', kind='map_target', marker=(26, 66)), mem, FRAME)
    assert actions != [p.pad('b')]
    assert _recall_owner(mem).get('stage') in ('dest', 'await_dispatch')


def test_named_idou_dest_confirms_own_roof_and_starts_y_jump_when_offscreen(monkeypatch):
    """#4881: 名前付きキャンプ帰還のいどうdest(map_target)を旧RピッカーガードでBキャンセルしない。"""
    mem = memory()
    named_menu(mem)
    monkeypatch.setattr(p, 'castle_roofs', lambda _frame: [{'kind': 'own', 'target': (26, 66), 'clipped': False}])
    # Owner 2026-11-21: 屋根が見えていても先にYジャンプ(RECALL)で自城へ戻る。
    actions = p.camp_recall_step(Screen([], None, '', kind='map_target', marker=(26, 66)), mem, FRAME)
    assert actions == [p.pad('y')]
    assert (mem.get('y_jump') or {}).get('step') == 'RECALL'
    assert not any(r.get('decision') == 'retreat_recheck_unconfirmed' for r in mem['_records'])

    # 自軍城の屋根が画面外なら Y ジャンプ(RECALL) を開いて自城へ帰還する。
    mem2 = memory()
    named_menu(mem2)
    monkeypatch.setattr(p, 'castle_roofs', lambda _frame: [])
    actions2 = p.camp_recall_step(Screen([], None, '', kind='map_target', marker=(90, 80)), mem2, FRAME)
    assert actions2 == [p.pad('y')]
    assert (mem2.get('y_jump') or {}).get('step') == 'RECALL'
    assert not any(r.get('decision') == 'retreat_recheck_unconfirmed' for r in mem2['_records'])
