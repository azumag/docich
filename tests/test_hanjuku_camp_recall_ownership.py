"""A camp recall and a castle jump must never answer the same menu (v2140).

g1754 2026-12-22 12:23:53-12:24:40, chapter 12: three jumps in a row landed at
アファニア, a recall started on each landing frame, and the live jump then
swallowed the recall's X menu twice and its camp menu once. No general came
home and the sortie lost 47 seconds.
"""
from docich import hanjuku_policy as p
from docich import hanjuku_screen
from docich.hanjuku.flows import camp_recheck, map as M, recall as recall_flow
from docich.hanjuku.state.regions import flow as _flow, plan as _plan
from docich.hanjuku_bot import decide
from test_hanjuku_chart_bot import camp_menu
from test_hanjuku_house import roster, status
from test_hanjuku_retreat_recheck import FRAME, ID, MAP, main_menu, memory

ORDER = {'step': 'A:1', 'source': 'アルマムーン', 'target': 'ナキューメラ', 'cards': [],
         'note': 'test', 'after': (), 'purpose': 'attack'}


def _live_jump(mem):
    """The state the production run was in: a committed sortie, jump landing."""
    _plan(mem)['active'] = ORDER['step']
    _plan(mem)['chart_plan'] = {'orders': [dict(ORDER)]}
    _plan(mem)['orders'] = {ORDER['step']: 'pending'}
    mem['sortie_launch_pending'] = ORDER['step']
    mem['castle_jump'] = {'step': ORDER['step'], 'source': ORDER['source'],
                          'phase': 'confirm', 'age': 0, 'total': 8}


def _decide(monkeypatch, mem, screen):
    monkeypatch.setattr(hanjuku_screen, 'parse', lambda *_a, **_k: screen)
    actions, state = decide(FRAME, {'policy': mem}, run_identity=ID)
    return actions, state['policy'], [r['decision'] for r in state.get('_records') or ()]


def test_a_live_jump_does_not_take_the_named_rechecks_x_menu(monkeypatch):
    mem = memory()
    assert p.camp_recall_step(MAP, mem, FRAME) == [p.pad('x')]
    _live_jump(mem)
    actions, mem, decisions = _decide(monkeypatch, mem, main_menu())
    assert actions == [p.pad('a')]          # しょうぐん, not the jump's しろ
    assert camp_recheck.camp_state(mem)['stage'] == 'recheck_pick'
    assert 'castle_jump_menu_return' not in decisions


def test_a_live_jump_does_not_silence_the_opened_camp_menu(monkeypatch):
    mem = memory()
    assert p.camp_recall_step(MAP, mem, FRAME) == [p.pad('x')]
    assert p.camp_recall_step(main_menu(), mem, FRAME) == [p.pad('a')]
    assert p.camp_recall_step(hanjuku_screen.parse(roster(selected=1)),
                              mem, FRAME) == [p.pad('select')]
    assert p.camp_recall_step(MAP, mem, FRAME) == [p.pad('a')]
    assert camp_recheck.camp_state(mem)['stage'] == 'recheck_status'
    status_screen = hanjuku_screen.parse(status('ゼウス', main=False, castle=False, hp=6))
    _live_jump(mem)
    actions, mem, decisions = _decide(monkeypatch, mem, camp_menu(1))
    assert actions == [p.pad('a')]          # ステータス; production sent [] and then B
    assert camp_recheck.camp_state(mem)['stage'] == 'recheck_read'
    actions, mem, decisions = _decide(monkeypatch, mem, status_screen)
    assert actions == [p.pad('b')]
    assert camp_recheck.camp_state(mem)['stage'] == 'recheck_close'
    # The same frame that proves the status closed also steers to いどう; it is
    # never handed to the stray-menu B.
    actions, mem, decisions = _decide(monkeypatch, mem, camp_menu(1))
    assert actions and p.pad('b') not in actions
    assert 'close_panel' not in decisions
    actions, mem, decisions = _decide(monkeypatch, mem, camp_menu(0))
    assert camp_recheck.active_owner_state(mem)['stage'] == 'dest'


def _jump_memory():
    return {'chapter': 1, 'tick': 10, '_records': [], 'active': ORDER['step'],
            'orders': {ORDER['step']: 'pending'},
            'chart_plan': {'orders': [dict(ORDER)]}, 'cursor': [400, 400]}


def test_the_recall_runs_before_the_trip_and_only_once_per_order(monkeypatch):
    mem = _jump_memory()
    mem['sortie_launch_pending'] = ORDER['step']
    monkeypatch.setattr(recall_flow, 'camp_recall_step', lambda s, m, f: [M.pad('x')])
    monkeypatch.setattr(camp_recheck, '_recheck_due', lambda _mem: False)
    assert M._yield_jump_to_recall(MAP, mem, FRAME, ORDER['step']) is None   # a stray tent waits
    monkeypatch.setattr(camp_recheck, '_recheck_due', lambda _mem: True)
    assert M._yield_jump_to_recall(MAP, mem, FRAME, ORDER['step']) == [M.pad('x')]
    assert 'castle_jump' not in mem and mem['uncertain'] is True
    assert mem['_records'][-1]['observed_metric']['landed'] is False
    assert recall_flow.dispatch_owner_signals(mem) == []   # the recall's A can be proven
    M._start_castle_jump(mem, _plan(mem)['chart_plan']['orders'][0], ORDER['source'])
    assert recall_flow.dispatch_owner_signals(mem) == ['launch_priority']
    mem.pop('castle_jump')
    # A recall that keeps failing cannot hold the same sortie back again.
    assert M._yield_jump_to_recall(MAP, mem, FRAME, ORDER['step']) is None
    assert M._yield_jump_to_recall(MAP, mem, FRAME, 'A:2') == [M.pad('x')]


def test_a_recall_in_flight_is_not_restarted_by_the_jump(monkeypatch):
    mem = _jump_memory()
    _flow(mem)['recall'] = {'stage': 'await_dispatch', 'steps': 1}

    def unexpected(*_args):
        raise AssertionError('the in-flight recall owns its own frames')
    monkeypatch.setattr(recall_flow, 'camp_recall_step', unexpected)
    assert M._yield_jump_to_recall(MAP, mem, FRAME, ORDER['step']) is None
    assert 'castle_jump_recall_step' not in mem


def test_no_due_recall_leaves_the_jump_untouched(monkeypatch):
    mem = _jump_memory()
    monkeypatch.setattr(recall_flow, 'camp_recall_step', lambda s, m, f: [])
    monkeypatch.setattr(camp_recheck, '_recheck_due', lambda _mem: True)
    assert M._yield_jump_to_recall(MAP, mem, FRAME, ORDER['step']) is None
    assert 'castle_jump_recall_step' not in mem and 'uncertain' not in mem
