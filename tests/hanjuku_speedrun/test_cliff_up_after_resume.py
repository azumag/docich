"""オシロガ's cliff UP is pressed again after the marker is placed again (v2558).

g2025 2027-01-01 06:32:31-06:34:23: a battle took ヘラ's picker right after the
UP and the A. The game gave the picker back, a Y jump aimed at オシロガ again,
and the A went out without the UP. She never reached the castle.
"""

from docich.hanjuku_speedrun import hanjuku_policy as p
from docich.hanjuku_speedrun.hanjuku.flows import map as M
from docich.hanjuku_speedrun.hanjuku.os_layer import navigation as nav
from docich.hanjuku_speedrun.hanjuku_screen import Screen

STEP = 'I:c9:サヌト>オシロガ:6'
OTHER = 'I:c9:サヌト>オシロガ:7'
UP_A = [M.pad('up'), M.pad('a')]


def _order(step=STEP):
    return {'step': step, 'general': 'ヘラ', 'source': 'サヌト', 'target': 'オシロガ',
            'purpose': 'move', 'cards': [], 'after': None}


def test_picker_given_back_after_a_battle_needs_the_up_again(monkeypatch):
    monkeypatch.setattr(M, '_order', lambda mem: _order())
    monkeypatch.setattr(M, '_order_for_step', lambda mem, step: _order(step))
    mem = {'chapter': 9, 'month': '6-2', 'active': STEP, 'orders': {STEP: 'pending'},
           'garrison': {'サヌト': ['どうし', 'ヘラ']}, 'captured': ['サヌト', 'オシロガ'],
           'order_context': {STEP: {'actual_general': 'ヘラ'}},
           'sortie_attempt': {'step': STEP, 'target_seen': True}}
    assert M._target_confirm_actions(mem, _order()) == UP_A
    assert M._target_confirm_actions(mem, _order()) == [M.pad('a')]     # a resend adds no UP

    p.observe_sortie_transition(Screen(kind='field_encounter_started', text='', lines=[], hand=None),
                                mem, 'map_target')
    p.observe_sortie_transition(Screen(kind='map_target', text='', lines=[], hand=(122, 41, 139, 53)),
                                mem, 'unknown')

    assert any(r['decision'] == 'sortie_target_resumed' for r in mem['_records'])
    assert M._target_confirm_actions(mem, _order()) == UP_A


def test_a_new_y_jump_onto_the_target_needs_the_up_again(monkeypatch):
    goal = (280, 176)
    ox, oy = nav.Y_JUMP_OFFSET[9]
    monkeypatch.setattr(nav, '_jump_goal_cell', lambda mem, jump, chapter: goal)
    monkeypatch.setattr(nav, 'world_cursor',
                        lambda frame, chapter=None: (goal[0] / 8 + ox, goal[1] / 8 + oy))
    monkeypatch.setattr(nav, 'world_flags', lambda *a, **k: {})

    class Frame:
        def digest(self):
            return 'frame'

    mem = {'chapter': 9, 'tick': 100, '_records': []}
    for step in (STEP, OTHER):
        assert M._target_confirm_actions(mem, _order(step)) == UP_A
    mem['y_jump'] = {'goal': 'オシロガ', 'mode': 'target', 'step': STEP, 'wait': 0, 'moves': 0}

    assert nav._y_jump_step(mem, Frame()) == [nav.pad('a')]
    assert mem['_records'][-1]['decision'] == 'y_jump_confirm'

    assert M._target_confirm_actions(mem, _order()) == UP_A
    assert M._target_confirm_actions(mem, _order(OTHER)) == [M.pad('a')]


def test_forgetting_every_placement_forgets_every_up():
    mem = {'chapter': 9, '_records': []}
    M._target_confirm_actions(mem, _order())
    nav.forget_target_placement(mem)
    assert M._target_confirm_actions(mem, _order()) == UP_A
