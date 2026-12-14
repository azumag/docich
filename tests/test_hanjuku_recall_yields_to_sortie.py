"""One map owner at a time: a sortie in flight keeps the field from the recall.

g1190 2026-11-17 20:27: `y_jump_open/confirm` (sortie steering) and
`camp_recall_picker_step` alternated every observation — the ring was moved at
two different castles and looked aimless in the live view.  docich#5860 makes
that ownership predicate shared with the dispatch proof window.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich.hanjuku import orchestrator
from docich.hanjuku.flows import recall as recall_flow
from docich.hanjuku.os_layer.screen import Screen


def memory(tick, attempt=None):
    mem = {'chapter': 11, 'month': '63-11', 'tick': tick, 'garrison': {}}
    if attempt is not None:
        mem['flow'] = {'sortie_attempt': attempt}
    return mem


def dialog_wanted(mem, recall=None, kind='map'):
    return orchestrator._recall_dialog_wanted(
        recall or {'stage': 'dest'}, Screen([], None, '', kind=kind), 'field', mem)


def test_a_sortie_in_flight_keeps_the_recall_picker_away():
    mem = memory(500, {'step': 'A:x:My', 'target_seen': True, 'confirmation_tick': 480})
    assert orchestrator._sortie_owns_the_field(mem) is True
    assert dialog_wanted(mem) is False


def test_an_old_sortie_attempt_no_longer_blocks_the_recall():
    mem = memory(900, {'step': 'A:x:My', 'target_seen': False, 'confirmation_tick': 100})
    assert orchestrator._sortie_owns_the_field(mem) is False
    assert dialog_wanted(mem) is True


def test_without_a_sortie_the_recall_still_owns_its_screen():
    mem = memory(500)
    assert dialog_wanted(mem) is True


def test_a_foreign_target_y_jump_owns_the_field():
    mem = memory(500)
    mem['y_jump'] = {'mode': 'target', 'step': 'A:x:My', 'goal': 'カバルッサ'}
    assert orchestrator._sortie_owns_the_field(mem) is True
    assert dialog_wanted(mem, {'stage': 'await_dispatch'}) is False


def test_the_recalls_own_y_jump_is_not_foreign():
    mem = memory(500)
    mem['y_jump'] = {'mode': 'target', 'step': 'RECALL', 'goal': 'アルマムーン'}
    assert orchestrator._sortie_owns_the_field(mem) is False
    assert dialog_wanted(mem, {'stage': 'await_dispatch'}) is True


def test_the_sortie_launch_priority_lane_owns_the_field(monkeypatch):
    mem = memory(500)
    monkeypatch.setattr(recall_flow, 'active_sortie_launch_priority', lambda _mem: 'A:x:My')
    assert orchestrator._sortie_owns_the_field(mem) is True
    assert dialog_wanted(mem, {'stage': 'await_dispatch'}) is False


def test_the_router_admits_only_the_bounded_coverage_timeout():
    mem = memory(500)
    mem['flow'] = {'departure_request': {'step': 'A:x:My'}}
    recall = {'stage': 'await_dispatch'}
    assert dialog_wanted(mem, recall) is False
    assert recall['dispatch_owner_blocked_since'] == 500

    mem['tick'] = 500 + recall_flow.RECALL_HOLD_TICK_LIMIT - 1
    assert dialog_wanted(mem, recall) is False
    mem['tick'] = 500 + recall_flow.RECALL_HOLD_TICK_LIMIT
    assert dialog_wanted(mem, recall) is True


def test_await_dispatch_world_map_is_a_recall_window_kind():
    mem = memory(500)
    assert dialog_wanted(mem, {'stage': 'await_dispatch'}, kind='world_map') is True


def test_a_castle_menu_during_camp_menu_entry_is_a_recall_window_kind():
    mem = memory(500)
    assert dialog_wanted(mem, {'stage': 'menu'}, kind='castle_menu') is True
    assert dialog_wanted(mem, {'stage': 'menu'}, kind='unknown') is True
    assert dialog_wanted(mem, {'stage': 'to_camp'}, kind='castle_menu') is False
    assert dialog_wanted(mem, {'stage': 'to_camp'}, kind='unknown') is False
