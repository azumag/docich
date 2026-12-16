"""#3978: an ordinary camp recall with no own roof in view Y-jumps to the goal.

Before this change the ``dest`` picker for a plain camp (not the hero, not a
砦) fell back to ``picker_forced`` — confirming the marker wherever it stood —
or cancelled. The hero/fort route already jumps the marker onto the measured
goal castle; the ordinary camp now shares that route so the recall lands on a
real own castle and finishes in fewer observations (less exposure to the
month-start scene cutting the picker).
"""
import pytest

from docich import hanjuku_policy as p
from docich.hanjuku.flows import recall as recall_flow
from docich.hanjuku.orchestrator import pad
from docich.hanjuku.os_layer.screen import Screen
from docich.hanjuku.state.regions import flow as _flow


def memory(**recall):
    return {'chapter': 1, 'tick': 100, '_records': [],
            'captured': ['キカンドン', 'ジョンリギ', 'ゴーメン'],
            'recall': {'stage': 'dest', 'steps': 1, **recall}}


def no_roofs(monkeypatch):
    monkeypatch.setattr(recall_flow, 'castle_roofs', lambda *_a, **_k: [])


def test_plain_camp_without_own_roof_y_jumps_to_the_goal(monkeypatch):
    mem = memory()
    no_roofs(monkeypatch)
    monkeypatch.setattr(recall_flow, '_recall_goal', lambda _m: 'キカンドン')
    screen = Screen([], None, '', kind='map_target', marker=(90, 80))
    assert recall_flow._camp_recall_step(screen, mem, None) == [{'type': 'pad', 'buttons': ['y'], 'hold_ms': 67}]
    assert mem['y_jump']['goal'] == 'キカンドン'
    assert mem['y_jumps']['RECALL:target'] == 1
    assert _flow(mem)['recall']['goal'] == 'キカンドン'


def test_a_measured_jump_confirms_on_the_hidden_goal(monkeypatch):
    mem = memory(goal='キカンドン')
    no_roofs(monkeypatch)
    mem['y_jumped'] = {'RECALL': 'キカンドン'}
    screen = Screen([], None, '', kind='map_target', marker=(90, 80))
    assert recall_flow._camp_recall_step(screen, mem, None) == [{'type': 'pad', 'buttons': ['a'], 'hold_ms': 67}]
    done = _flow(mem)['recall']
    assert done['stage'] == 'await_dispatch' and done['goal'] == 'キカンドン'
    assert mem['_records'][-1]['decision'] == 'camp_recall_requested'


def test_the_spent_jump_budget_falls_back_to_confirming_anywhere(monkeypatch):
    mem = memory()
    no_roofs(monkeypatch)
    monkeypatch.setattr(recall_flow, '_recall_goal', lambda _m: 'キカンドン')
    mem['y_jumps'] = {'RECALL:target': 2}
    screen = Screen([], None, '', kind='map_target', marker=(90, 80))
    assert recall_flow._camp_recall_step(screen, mem, None) == [{'type': 'pad', 'buttons': ['a'], 'hold_ms': 67}]
    done = _flow(mem)['recall']
    assert done['stage'] == 'await_dispatch' and done['picker_forced'] is True


def test_an_unknown_goal_still_confirms_anywhere(monkeypatch):
    mem = memory()
    no_roofs(monkeypatch)
    monkeypatch.setattr(recall_flow, '_recall_goal', lambda _m: None)
    screen = Screen([], None, '', kind='map_target', marker=(90, 80))
    assert recall_flow._camp_recall_step(screen, mem, None) == [{'type': 'pad', 'buttons': ['a'], 'hold_ms': 67}]
    done = _flow(mem)['recall']
    assert done['stage'] == 'await_dispatch' and done['picker_forced'] is True


def test_a_fresh_recall_starts_a_fresh_jump_receipt(monkeypatch):
    """The last recall's jump receipt must not confirm this picker's marker."""
    from docich.hanjuku_pixels import Frame
    mem = {'chapter': 1, 'tick': 100, '_records': [],
           'captured': ['キカンドン', 'ジョンリギ', 'ゴーメン'],
           'y_jumped': {'RECALL': 'キカンドン'}, 'y_jumps': {'RECALL:target': 2}}
    camp = {'target': (141, 128), 'clipped': False}
    screen = Screen([], None, '', kind='map', cursor=(100, 100))
    frame = Frame(1, 1, b'\x00' * 3)
    monkeypatch.setattr(recall_flow, 'own_camps', lambda _f: [camp])
    monkeypatch.setattr(recall_flow, 'castle_roofs', lambda *_a, **_k: [])
    monkeypatch.setattr(recall_flow, 'boss_redirect_goal', lambda _m: None)
    monkeypatch.setattr(recall_flow, 'camp_stays', lambda _m: False)
    actions = recall_flow._camp_recall_step(screen, mem, frame, observed_camps=[camp])
    assert actions is not None                 # to_camp starts walking
    assert _flow(mem)['recall']['stage'] == 'to_camp'
    assert 'RECALL' not in (mem.get('y_jumped') or {})
    assert 'RECALL:target' not in (mem.get('y_jumps') or {})


def test_a_missing_marker_still_cancels(monkeypatch):
    mem = memory()
    no_roofs(monkeypatch)
    monkeypatch.setattr(recall_flow, '_recall_goal', lambda _m: 'キカンドン')
    screen = Screen([], None, '', kind='map_target')
    assert recall_flow._camp_recall_step(screen, mem, None) == [{'type': 'pad', 'buttons': ['b'], 'hold_ms': 67}]
    assert 'recall' not in _flow(mem)


def test_cliff_detour_does_not_fire_after_y_jump_lands_on_goal_castle(monkeypatch):
    """#4886: Yジャンプ(RECALL)で自城へ着地済みの画面で崖離脱を発火させない。"""
    mem = memory()
    mem['y_jumped'] = {'RECALL': 'アルマムーン'}
    _flow(mem)['recall']['goal'] = 'アルマムーン'
    _flow(mem)['recall']['target'] = [136, 114]
    monkeypatch.setattr(recall_flow, '_cliff_escape', lambda _f, _b: ('right', (160, 114)))
    monkeypatch.setattr(recall_flow, 'castle_roofs', lambda *_a, **_k: [])
    screen = Screen([], None, '', kind='map_target', marker=(128, 114))
    actions = recall_flow._camp_recall_step(screen, mem, None)
    assert actions == [{'type': 'pad', 'buttons': ['a'], 'hold_ms': 67}]
    assert not any(r.get('decision') == 'camp_cliff_detour' for r in mem['_records'])


def test_menu_idou_confirm_clears_stale_recall_y_jump_state(monkeypatch):
    """#4890: いどう確定時に前回帰還の RECALL y_jumps/y_jumped を消去し次フレームでYジャンプする。"""
    from docich.hanjuku_font import TextLine
    mem = memory()
    mem['y_jumps'] = {'RECALL:target': 2}
    mem['y_jumped'] = {'RECALL': 'アルマムーン'}
    mem['y_jumped_res'] = {'RECALL': [-0.5, -1.0]}
    _flow(mem)['recall'] = {'stage': 'menu', 'steps': 0, 'target': [139, 115],
                            'goal': 'アルマムーン', 'picker_confirmed': True}
    line = TextLine(31, tuple((72 + i * 8, ch) for i, ch in enumerate('いどう')))
    menu_screen = Screen([line], hand=(56, 31, 68, 43), text='いどう きかん ステータス', kind='text')
    monkeypatch.setattr(recall_flow, 'is_camp_menu', lambda _s: True)
    monkeypatch.setattr(recall_flow, 'menu_to', lambda _s, _label: 'here')
    assert recall_flow._camp_recall_step(menu_screen, mem, None) == [{'type': 'pad', 'buttons': ['a'], 'hold_ms': 67}]
    assert 'RECALL:target' not in mem['y_jumps']
    assert 'RECALL' not in mem['y_jumped']
    assert 'RECALL' not in mem['y_jumped_res']
    assert 'picker_confirmed' not in _flow(mem)['recall']

    # 次フレームで屋根が見えない map_target なら、足元確定ではなく必ず Y ジャンプを開く。
    no_roofs(monkeypatch)
    monkeypatch.setattr(recall_flow, '_recall_goal', lambda _m: 'アルマムーン')
    target_screen = Screen([], None, '', kind='map_target', marker=(139, 115))
    assert recall_flow._camp_recall_step(target_screen, mem, None) == [recall_flow.pad('y')]
    assert (mem.get('y_jump') or {}).get('step') == 'RECALL'

def test_visible_roof_alignment_uses_diagonal_marker_movement(monkeypatch):
    screen = Screen([], None, '', kind='map_target', marker=(100, 100))
    state = {'stage': 'dest', 'steps': 0, 'target': [90, 90],
             'picker_confirmed': True, 'goal': 'アルマムーン'}
    mem = {'chapter': 1, 'tick': 100, '_records': [],
           'recall': state, 'y_jumps': {'RECALL:target': 2}}
    monkeypatch.setattr(recall_flow, 'castle_roofs', lambda _frame: [
        {'kind': 'own', 'target': (106, 106), 'clipped': False}])
    actions = recall_flow._camp_recall_step(screen, mem, object())
    assert len(actions) == 1 and actions[0]['buttons'] == ['right', 'down']


def test_visible_roof_alignment_with_one_axis_stays_single_axis(monkeypatch):
    screen = Screen([], None, '', kind='map_target', marker=(100, 100))
    state = {'stage': 'dest', 'steps': 0, 'target': [90, 90],
             'picker_confirmed': True, 'goal': 'アルマムーン'}
    mem = {'chapter': 1, 'tick': 100, '_records': [],
           'recall': state, 'y_jumps': {'RECALL:target': 2}}
    monkeypatch.setattr(recall_flow, 'castle_roofs', lambda _frame: [
        {'kind': 'own', 'target': (106, 100), 'clipped': False}])
    assert recall_flow._camp_recall_step(screen, mem, object()) == [recall_flow.pad('right', 6)]
