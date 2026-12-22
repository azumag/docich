"""docich#5452 — a battle during destination steering kills the いどう mode.

A defense battle that interrupts the recall's destination picker ('dest',
'y_route', 'relay', 'hero_focus', 'hero_open') destroys the いどう move
mode along with the foreground, but the old resume logic treated the first
post-battle 'map' as the live いどう field cursor. The Y route then opened
the whole map in *view* mode, where an A on an own castle opens castle_menu
instead of naming the destination — the confirm A landed in that menu, the
return never launched, and the unconfirmed terminal was counted as a
(camp, castle) refusal (camp_recall_goal_failed).

The fix: MOVE_MODE_STAGES take the battle_return marker; a post-battle 'map'
or menu/panel screen restarts the recall from scratch
(_recall_move_mode_lost, a short interrupted-dispatch hold) instead of
resuming the Y route; a surviving 'map_target' picker gets its stale jump
receipts dropped like observe_sortie_transition does; and the dispatch
terminal records the screens it saw so a mode-loss ending (castle_menu et
al.) is never counted as a destination refusal.
"""
import pytest
from types import SimpleNamespace

from docich.hanjuku.flows import recall as recall_flow
from docich.hanjuku.flows import map as map_flow
from docich.hanjuku.os_layer.screen import Screen
from docich.hanjuku.state.regions import flow as _flow


BATTLE = Screen([], None, '', kind='battle')
MAP = Screen([], None, '', kind='map', cursor=(80, 90))


def memory(stage='dest', tick=100, **recall):
    mem = {'chapter': 1, 'tick': tick, '_records': [],
           'captured': ['キカンドン', 'ジョンリギ', 'ゴーメン']}
    _flow(mem)['recall'] = {'stage': stage, 'steps': 1, 'target': [139, 113],
                            **recall}
    return mem


@pytest.mark.parametrize('stage', recall_flow.MOVE_MODE_STAGES)
def test_a_battle_during_destination_steering_marks_battle_return(stage):
    mem = memory(stage=stage)
    assert recall_flow.camp_recall_step(BATTLE, mem, None) is None
    assert _flow(mem)['recall']['battle_return'] is True


def test_the_orchestrator_marks_battle_return_while_combat_owns_the_screen(monkeypatch):
    """Regression: combat frames are not routed to camp_recall_step, so the
    marker must be stamped by the orchestrator before ownership is chosen."""
    from docich.hanjuku import orchestrator
    from docich.hanjuku.os_layer import screen as screen_module

    mem = memory(stage='y_route', goal='キカンドン')
    monkeypatch.setattr(orchestrator, 'classify', lambda _frame: 'battle')
    monkeypatch.setattr(screen_module, 'parse', lambda _frame, phase=None: BATTLE)

    class DummyFrame:
        def digest(self):
            return 'battle-frame'

    _actions, state = orchestrator.decide(DummyFrame(), {'phase': 'field', 'step': 0, 'policy': mem})

    assert _flow(state['policy'])['recall']['battle_return'] is True


@pytest.mark.parametrize('stage', recall_flow.MOVE_MODE_STAGES)
def test_a_post_battle_map_never_resumes_the_move_mode(stage):
    """The incident: dest resumed Y on a plain post-battle field, opened a
    view-mode world map and sent its confirm A into castle_menu. The first
    post-battle 'map' must instead restart the recall — no Y, no A."""
    mem = memory(stage=stage, goal='キカンドン')
    recall_flow.camp_recall_step(BATTLE, mem, None)
    actions = recall_flow.camp_recall_step(MAP, mem, None)
    assert actions == []
    assert not _flow(mem).get('recall')
    assert 'y_jump' not in mem
    assert mem['uncertain'] is True
    interrupted = [r for r in mem['_records']
                   if r['decision'] == 'camp_recall_interrupted']
    assert interrupted and interrupted[0]['resulting_event'] == 'move_mode_lost'
    assert interrupted[0]['observed_metric']['stage'] == stage
    assert _flow(mem)['recall_skip_ticks'] == recall_flow.FORT_RETRY_TICKS
    assert not any(r['decision'] == 'camp_recall_y_route' for r in mem['_records'])


def test_a_post_battle_map_drops_the_recalls_own_in_flight_jump():
    mem = memory(stage='y_route', goal='キカンドン')
    mem['y_jump'] = {'step': 'RECALL', 'goal': 'キカンドン', 'target': 'target'}
    mem['y_jumped'] = {'RECALL': 'キカンドン'}
    recall_flow.camp_recall_step(BATTLE, mem, None)
    assert recall_flow.camp_recall_step(MAP, mem, None) == []
    assert 'y_jump' not in mem
    assert 'RECALL' not in mem['y_jumped']
    assert not _flow(mem).get('recall')


def test_a_surviving_picker_after_battle_re_drives_from_cleared_receipts(monkeypatch):
    """If the picker itself survived (map_target), a fresh jump re-places the
    marker — the stale receipt must not blind-confirm (sortie's mechanism)."""
    monkeypatch.setattr(recall_flow, 'castle_roofs', lambda *_a, **_k: [])
    mem = memory(stage='dest', goal='キカンドン', picker_confirmed=True)
    mem['y_jumped'] = {'RECALL': 'キカンドン'}
    mem['y_jumps'] = {'RECALL:target': 2}
    recall_flow.camp_recall_step(BATTLE, mem, None)
    screen = Screen([], None, '', kind='map_target', marker=(90, 80))
    from docich.hanjuku.os_layer.commands import pad
    assert recall_flow.camp_recall_step(screen, mem, None) == [pad('y')]
    state = _flow(mem)['recall']
    assert state is not None and state['stage'] == 'dest'
    assert 'battle_return' not in state
    assert mem['y_jump']['step'] == 'RECALL'
    assert mem['y_jumps']['RECALL:target'] == 1     # a fresh count, not 2


def test_a_castle_menu_during_destination_steering_is_mode_loss():
    """Only a mis-fired own input can open castle_menu while the recall steers
    a destination — never steer inside it; close it and restart."""
    mem = memory(stage='dest', goal='キカンドン')
    screen = Screen([], None, '', kind='castle_menu')
    from docich.hanjuku.os_layer.commands import pad
    assert recall_flow._camp_recall_step(screen, mem, None) == [pad('b')]
    assert not _flow(mem).get('recall')
    assert any(r['decision'] == 'camp_recall_interrupted'
               and r['resulting_event'] == 'move_mode_lost'
               for r in mem['_records'])


def test_the_confirm_a_never_lands_inside_castle_menu():
    mem = {'chapter': 1, 'tick': 100, '_records': [],
           'flow': {'recall': {'stage': 'y_route', 'steps': 0,
                               'goal': 'キカンドン', 'target': [139, 113]}},
           'y_jumped': {'RECALL': 'キカンドン'}}
    state = _flow(mem)['recall']
    screen = Screen([], None, '', kind='castle_menu')
    from docich.hanjuku.os_layer.commands import pad
    assert recall_flow._y_route_step(screen, mem, state) == [pad('b')]
    assert not _flow(mem).get('recall')
    assert 'RECALL' not in mem['y_jumped']
    assert not any(r['decision'] == 'camp_recall_requested' for r in mem['_records'])


def test_the_confirm_a_holds_on_a_non_picker_screen():
    """A fade/transition screen is no place for the confirm A either — hold."""
    mem = {'chapter': 1, 'tick': 100, '_records': [],
           'flow': {'recall': {'stage': 'y_route', 'steps': 0, 'goal': 'キカンドン'}},
           'y_jumped': {'RECALL': 'キカンドン'}}
    state = _flow(mem)['recall']
    screen = Screen([], None, '', kind='unknown')
    assert recall_flow._y_route_step(screen, mem, state) == []
    assert _flow(mem).get('recall')
    assert not any(r['decision'] == 'camp_recall_requested' for r in mem['_records'])


def _view_after_battle():
    mem = memory(stage='dest', goal='キカンドン')
    recall_flow.camp_recall_step(BATTLE, mem, None)
    mem['y_jump'] = {'step': 'RECALL', 'goal': 'キカンドン'}
    return mem


VIEW = Screen([], None, '', kind='world_map')
PICKER = Screen([], None, '', kind='map_target', marker=(90, 80))


def test_a_world_map_after_battle_is_closed_with_y_and_never_confirmed():
    """The view's A opens castle_menu; Y returns to whatever is underneath.
    Closing is bounded, and a view that stays open is still mode loss."""
    from docich.hanjuku.os_layer.commands import pad
    mem = _view_after_battle()
    presses = []
    for _ in range(12):
        presses += map_flow.world_map_step(VIEW, mem, None)
        if not _flow(mem).get('recall'):
            break
        mem['tick'] += 1
    assert presses == [pad('y')] * recall_flow.VIEW_CLOSE_LIMIT + [pad('b')]
    assert 'y_jump' not in mem
    assert not _flow(mem).get('recall')
    assert any(r['decision'] == 'camp_recall_interrupted'
               and r['resulting_event'] == 'move_mode_lost'
               for r in mem['_records'])


def test_the_picker_under_an_interrupted_view_resumes_the_recall(monkeypatch):
    from docich.hanjuku.os_layer.commands import pad
    monkeypatch.setattr(recall_flow, 'castle_roofs', lambda *_a, **_k: [])
    mem = _view_after_battle()
    assert map_flow.world_map_step(VIEW, mem, None) == [pad('y')]
    mem['tick'] += 1
    assert recall_flow.view_closing(mem, _flow(mem)['recall'])
    assert recall_flow.camp_recall_step(PICKER, mem, None) == [pad('y')]
    state = _flow(mem)['recall']
    assert state['picker_resumed'] and 'view_closes' not in state
    assert any(r['decision'] == 'camp_recall_picker_resumed' for r in mem['_records'])


def test_a_view_is_not_closed_while_the_battle_record_stands():
    from docich.hanjuku.os_layer.commands import pad
    mem = _view_after_battle()
    mem['battle'] = {'ally': 'アニス', 'enemy': 'ミント'}
    for _ in range(recall_flow.VIEW_CLOSE_WAIT_TICKS):
        assert map_flow.world_map_step(VIEW, mem, None) == []
        mem['tick'] += 1
    # An unfinished record never ends under the view: the hold is bounded.
    assert map_flow.world_map_step(VIEW, mem, None) == [pad('y')]


def test_the_field_under_an_interrupted_view_is_still_mode_loss():
    mem = _view_after_battle()
    map_flow.world_map_step(VIEW, mem, None)
    mem['tick'] += 1
    assert recall_flow.camp_recall_step(MAP, mem, None) == []
    assert not _flow(mem).get('recall')


def test_a_view_of_another_move_mode_stage_is_not_closed_with_y():
    from docich.hanjuku.os_layer.commands import pad
    mem = _view_after_battle()
    _flow(mem)['recall']['stage'] = 'y_route'
    assert map_flow.world_map_step(VIEW, mem, None) == [pad('b')]
    assert not _flow(mem).get('recall')


def test_the_picker_is_held_while_the_battle_record_outlives_the_fight(monkeypatch):
    """g1754 2026-12-22 22:25:49: the restored picker showed one frame before
    the battle record ended; unowned, the sortie code closed it with B."""
    from docich.hanjuku.os_layer.commands import pad
    monkeypatch.setattr(recall_flow, 'castle_roofs', lambda *_a, **_k: [])
    mem = memory(stage='dest', goal='キカンドン')
    mem['battle'] = {'ally': 'アニス', 'enemy': 'ミント'}
    recall_flow.camp_recall_step(BATTLE, mem, None)
    mem['tick'] += 1
    assert recall_flow.camp_recall_step(PICKER, mem, None) == []
    assert _flow(mem)['recall']['stage'] == 'dest'
    mem.pop('battle')
    mem['tick'] += 1
    assert recall_flow.camp_recall_step(PICKER, mem, None) == [pad('y')]
    assert _flow(mem)['recall']['picker_resumed'] is True


def test_a_resumed_picker_does_not_rebind_the_camp_to_its_marker():
    assert 'picker_resumed' in recall_flow.VIEW_CAMP_EXCLUDED


def _dispatch_state(**extra):
    return {'stage': 'await_dispatch', 'steps': 0, 'goal': 'カルーン',
            'target': [139, 113], 'input_sent': True, **extra}


def test_a_castle_menu_terminal_is_mode_loss_not_a_pair_refusal():
    """The incident's terminal: 6 castle_menu observations, input_sent, no
    picker close. arrival_unconfirmed is kept, but the (camp, castle) pair
    must not be counted as refused."""
    state = _dispatch_state()
    mem = {'chapter': 5, 'tick': 100, '_records': [], 'flow': {'recall': state}}
    screen = SimpleNamespace(kind='castle_menu')
    actions = None
    for _ in range(6):
        actions = recall_flow._recall_dispatch_step(screen, mem, state)
    from docich.hanjuku.os_layer.commands import pad
    assert actions == [pad('b')]
    assert 'recall' not in mem['flow']
    verification = mem['flow']['recall_verification']
    assert verification['status'] == 'arrival_unconfirmed'
    assert verification['interrupted'] is True        # mode loss is interruption-like
    assert not _flow(mem).get('recall_goal_failures')
    assert not any(r['decision'] == 'camp_recall_goal_failed' for r in mem['_records'])
    mode_lost = [r for r in mem['_records'] if r['decision'] == 'camp_recall_mode_lost']
    assert mode_lost and mode_lost[0]['resulting_event'] == 'move_mode_lost'
    unconfirmed = [r for r in mem['_records'] if r['decision'] == 'camp_recall_unconfirmed']
    assert unconfirmed
    assert unconfirmed[0]['observed_metric']['mode_lost'] is True
    assert 'castle_menu' in unconfirmed[0]['observed_metric']['recent_screens']
    assert _flow(mem)['recall_skip_ticks'] == recall_flow.FORT_RETRY_TICKS


def test_an_ordinary_unconfirmed_terminal_still_counts_the_pair():
    """picker screens are not foreign: the old refusal counting stays."""
    state = _dispatch_state(target_cell=[10, 10])
    mem = {'chapter': 5, 'tick': 100, '_records': [], 'flow': {'recall': state}}
    # Identity-clean picker evidence: the marker still proves this recall's
    # target cell, so #5860 does not reclassify the terminal as preemption.
    screen = SimpleNamespace(kind='map_target', marker=(10, 10))
    for _ in range(6):
        recall_flow._recall_dispatch_step(screen, mem, state)
    assert (_flow(mem).get('recall_goal_failures') or {}).get('139,113') == {'カルーン': 1}
    assert any(r['decision'] == 'camp_recall_goal_failed' for r in mem['_records'])
    unconfirmed = [r for r in mem['_records'] if r['decision'] == 'camp_recall_unconfirmed']
    assert unconfirmed and unconfirmed[0]['observed_metric']['mode_lost'] is False


def test_a_to_camp_battle_return_still_restarts_only_the_budget():
    """The field-navigation stages keep their #5134 cursor-budget restart —
    mode loss applies only to destination steering."""
    mem = memory(stage='to_camp')
    state = _flow(mem)['recall']
    state['steps'] = 90
    assert recall_flow.camp_recall_step(BATTLE, mem, None) is None
    assert state['battle_return'] is True
    recall_flow.camp_recall_step(MAP, mem, None)
    assert state['battle_resets'] == 1 and 'battle_return' not in state
    assert state['steps'] == 1                        # restarted, not aborted
    assert _flow(mem).get('recall')
