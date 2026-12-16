from docich.hanjuku.state.regions import flow as _state_flow
"""A status-close request is not proof that the unit menu is visible yet.

Native-glyph synthetic frames exercise public decide(); no live incident
frame or game input is claimed by these delayed-observation regressions.
"""
import json

import pytest

from docich import hanjuku_policy as p
from docich.hanjuku_bot import decide
from docich.hanjuku.flows import camp_recheck, recall as recall_flow
from docich.hanjuku_screen import Screen, parse
from test_hanjuku_chart_bot import Canvas
from test_hanjuku_camp_proof_binding import opened
from test_hanjuku_house import status
from test_hanjuku_retreat_recheck import ID, MAP, FRAME, focus, memory, panel_over_map
from docich.hanjuku.state.regions import world as _world, flow as _flow, journal as _journal


@pytest.fixture(autouse=True)
def _movement_only_recall_confirms(monkeypatch):
    """Keep status-close tests on their pre-tempo input granularity."""
    def movement_only(screen, label, mem, *, exact=True, move=None, release_ms=None):
        if move is None:
            move = recall_flow.menu_to(screen, label, exact=exact)
        if move is None:
            return None
        return [recall_flow.pad('a')] if move == 'here' else [move]
    monkeypatch.setattr(recall_flow, 'menu_confirm_actions', movement_only)


def field_status(actor='ゼウス', hp=6):
    c = Canvas(); c.rgb = bytearray(panel_over_map().rgb)
    panel = status(actor, main=False, hp=hp)
    for y in range(16, 136):
        for x in range(8, 128):
            c.put(x, y, panel.pixel(x, y))
    return c.frame()


def closing(mode):
    actor = 'ゼウス' if mode == 'named' else 'ヴィーナス'
    mem = opened(mode, actor)
    mem['survey_run_identity'] = dict(ID)
    actions, state = decide(field_status(actor), {'policy': mem}, run_identity=ID)
    assert actions == [p.pad('b')]
    return actor, state


@pytest.mark.parametrize('mode', ['named', 'anonymous'])
def test_decide_delayed_status_close_keeps_owner_and_returns_without_reopening_status(mode):
    actor, state = closing(mode)
    queue = json.loads(json.dumps(state['policy']['flow']['retreat_rechecks']))
    proof = json.loads(json.dumps(camp_recheck.active_owner_state(state['policy'])['named_status']))
    actions, state = decide(field_status(actor), state, run_identity=ID)
    assert actions == []
    assert camp_recheck.active_owner_state(state['policy']), 'one delayed B must not abandon the named UI'
    state = json.loads(json.dumps(state))
    # docich#5105: the menu target is always いどう (row 0; owner 2026-11-19
    # 「きかん禁止・いどう→Y」), so the cursor walks up from きかん's old row
    # instead of down.
    for selected, expected in [(3, 'up'), (2, 'up'), (1, 'up'), (0, 'a')]:
        actions, state = decide(panel_over_map(selected=selected), state, run_identity=ID)
        assert actions == [p.pad(expected)]
    assert state['policy']['flow']['recall']['stage'] == 'dest'
    assert state['policy']['flow']['recall']['general'] == actor
    assert state['policy']['flow']['retreat_rechecks'] == queue
    assert camp_recheck.active_owner_state(state['policy'])['named_status'] == proof
    assert not state['policy'].get('garrison')


@pytest.mark.parametrize('mode', ['named', 'anonymous'])
def test_decide_ignored_first_b_has_one_bounded_retry_then_accepts_actual_menu(mode):
    actor, state = closing(mode)
    for expected in ([], [p.pad('b')], []):
        actions, state = decide(field_status(actor), json.loads(json.dumps(state)), run_identity=ID)
        assert actions == expected
        assert camp_recheck.active_owner_state(state['policy'])
    # docich#5105: いどう is row 0, so the confirming A lands when the cursor
    # sits on row 0 (きかん's old row 3 is never the target).
    actions, state = decide(panel_over_map(selected=0), state, run_identity=ID)
    assert actions == [p.pad('a')]
    assert state['policy']['flow']['recall']['stage'] == 'dest'


@pytest.mark.parametrize('mode', ['named', 'anonymous'])
@pytest.mark.parametrize('kind', ['text', 'unknown'])
def test_close_wait_has_a_shared_finite_budget_across_json_and_fades(mode, kind):
    actor, state = closing(mode)
    mem = state['policy']; before = json.loads(json.dumps(_flow(mem)['retreat_rechecks']))
    panel = parse(field_status(actor))
    for i in range(4):
        mem = json.loads(json.dumps(mem)); mem['tick'] += 1
        screen = Screen([], None, '', kind='unknown') if kind == 'unknown' and i % 2 else panel
        actions = p.camp_recall_step(screen, mem, FRAME)
        assert actions != [p.pad('a')]
        assert bool(camp_recheck.active_owner_state(mem)) is (i < 3)
    for name, row in before.items():
        assert _flow(mem)['retreat_rechecks'][name]['attempts'] == row['attempts']
        assert _flow(mem)['retreat_rechecks'][name]['tick'] == row['tick']
    assert not _world(mem).get('garrison')


def test_failed_closes_do_not_replenish_named_attempts_on_requeue(monkeypatch):
    monkeypatch.setattr(camp_recheck, 'CAMP_HP_PROBE_ENABLED', False)  # retreat-flow test: probe is pinned off
    mem = memory(); created = _flow(mem)['retreat_rechecks']['ゼウス']['tick']
    for attempt in range(1, 4):
        focus(mem)
        panel = parse(field_status())
        assert p.camp_recall_step(panel, mem, FRAME) == [p.pad('b')]
        for _ in range(4):
            mem = json.loads(json.dumps(mem)); mem['tick'] += 1
            assert p.camp_recall_step(panel, mem, FRAME) != [p.pad('a')]
        assert not camp_recheck.active_owner_state(mem)
        assert _flow(mem)['retreat_rechecks']['ゼウス']['attempts'] == attempt
        assert _flow(mem)['retreat_rechecks']['ゼウス']['tick'] == created
        mem['tick'] += 30
    for _ in range(20):
        assert p.camp_recall_step(MAP, mem, FRAME) is None
        mem = json.loads(json.dumps(mem)); mem['tick'] += 1
    assert _flow(mem)['retreat_rechecks']['ゼウス']['attempts'] == 3


@pytest.mark.parametrize('mode', ['named', 'anonymous'])
def test_another_actor_status_cannot_continue_the_old_close_owner(mode):
    actor, state = closing(mode)
    mem = state['policy']
    other = 'ヴィーナス' if actor == 'ゼウス' else 'ゼウス'
    assert p.camp_recall_step(parse(field_status(other)), mem, FRAME) != [p.pad('a')]
    assert not camp_recheck.active_owner_state(mem)


@pytest.mark.parametrize('kind', ['yes_no', 'month_menu', 'battle_menu', 'card_select'])
def test_another_foreground_during_close_is_not_treated_as_the_unit_menu(kind):
    _, state = closing('named'); mem = state['policy']
    assert p.camp_recall_step(Screen([], None, '', kind=kind), mem, FRAME) is None
    assert not camp_recheck.active_owner_state(mem)


@pytest.mark.parametrize('reads', [True, -1, 5, 1.0, '1', None, 'missing'])
def test_invalid_saved_close_budget_does_not_restore_permission(reads):
    _, state = closing('named'); mem = state['policy']
    camp_recheck.active_owner_state(mem)['reads'] = reads
    if reads == 'missing':
        camp_recheck.active_owner_state(mem).pop('reads')
    assert p.camp_recall_step(parse(field_status()), mem, FRAME) != [p.pad('a')]
    assert not camp_recheck.active_owner_state(mem)


@pytest.mark.parametrize('steps,retained', [(0, True), (2, False)])
def test_old_saved_menu_migrates_only_an_untouched_close_request(steps, retained):
    _, state = closing('named'); mem = state['policy']
    camp_recheck.active_owner_state(mem).update(stage='menu', steps=steps, reads=0)
    attempts = _flow(mem)['retreat_rechecks']['ゼウス']['attempts']
    assert p.camp_recall_step(parse(field_status()), mem, FRAME) != [p.pad('a')]
    assert bool(camp_recheck.active_owner_state(mem)) is retained
    assert _flow(mem)['retreat_rechecks']['ゼウス']['attempts'] == attempts


def test_close_wait_hp_zero_invalidates_only_that_actor_without_arrival_claim():
    from docich.hanjuku.flows import camp_recheck, recall as recall_flow
    _, state = closing('named'); mem = state['policy']
    camp_recheck.capture(mem, {'ally': 'ヴィーナス', 'side': 'attack', 'ally_hp': 6,
                              'hero_retreat': {'selected': 1}})
    assert p.camp_recall_step(parse(field_status(hp=0)), mem, FRAME) == [p.pad('b')]
    assert not camp_recheck.active_owner_state(mem) and 'ゼウス' not in _flow(mem)['retreat_rechecks']
    assert _flow(mem)['retreat_rechecks']['ヴィーナス']['attempts'] == 0
    assert not _world(mem).get('garrison') and not _flow(mem).get('recall_verification')


def test_invalid_proof_never_closes_an_unrelated_text_foreground():
    _, state = closing('named'); mem = state['policy']
    camp_recheck.active_owner_state(mem).pop('named_status')
    assert p.camp_recall_step(Screen([], None, 'べつのイベント', kind='text'), mem, FRAME) is None
    assert not camp_recheck.active_owner_state(mem)


def test_house_return_owner_also_waits_for_the_actual_menu_after_b():
    from test_hanjuku_house import memory as house_memory
    mem = house_memory('field_status', returning=True)
    mem['survey_run_identity'] = dict(ID)
    state = {'policy': mem}
    for frame, expected in [(panel_over_map(selected=1), [p.pad('a')]),
                            (field_status(), [p.pad('b')]), (field_status(), []),
                            (panel_over_map(selected=3), [p.pad('a')])]:
        actions, state = decide(frame, json.loads(json.dumps(state)), run_identity=ID)
        assert actions == expected
    assert _state_flow(state['policy'])['house']['phase'] == 'return_view'
