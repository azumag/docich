"""The destination picker a fight or the month gave back (g2025 ch12 2027-01-01)."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku import orchestrator as O
from docich.hanjuku_speedrun.hanjuku.flows.map import settle_unseen_departures_from_roster
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import Frame, read_png
from docich.hanjuku_speedrun.hanjuku.strategy import routes
from docich.hanjuku_speedrun.hanjuku.strategy.orders import _relaunch_overdue_march, _settle_listed_arrivals, _sortie_reserved_target
from docich.hanjuku_speedrun.hanjuku.strategy.replan import _inbound_defenders

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku'
STEP = 'A:1:M1'


def frame(name):
    return read_png(FIXTURES / f'g2025-{name}.png')


def presses_a(actions):
    return any('a' in (a.get('buttons') or ()) for a in actions)


def visitor_gone(*, picker=True):
    order = {'step': STEP, 'general': 'カイン', 'source': 'アルマムーン', 'target': 'アファニア', 'purpose': 'move', 'cards': []}
    return {'screen_kind': 'text', 'policy': {
        'chapter': 12, 'month': '9-1', 'tick': 100, '_records': [], 'captured': ['アファニア'],
        'bijin_pace': {'accept': True, 'cheap': False, 'tick': 100},     # 美女's page-turning A
        'plan': {'chart_plan': {'orders': [order]}, 'orders': {STEP: 'pending'}, 'active': STEP},
        **({'y_jump': {'mode': 'target', 'step': STEP, 'goal': 'アファニア', 'moves': 2, 'tick': 95},
            'flow': {'sortie_attempt': {'step': STEP, 'target_seen': True}}} if picker else {})}}


def test_no_a_reaches_the_picker_that_fades_back_in(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    state = visitor_gone()
    for name in ('picker-fade-world', 'picker-fade-field'):      # 15:02:09 and 15:02:10
        actions, state = O.decide(frame(name), state)
        assert not presses_a(actions), name


def test_without_a_picker_the_visitor_keeps_her_a(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    actions, _ = O.decide(frame('picker-fade-world'), visitor_gone(picker=False))
    assert presses_a(actions)


A = [{'type': 'pad', 'buttons': ['a'], 'hold_ms': 1000}]
DARK, LIT = Frame(1, 1, bytes((90, 90, 90))), Frame(1, 1, bytes((255, 255, 255)))


def owner(tick=10):
    return {'tick': tick, '_records': [], 'flow': {'sortie_attempt': {'step': STEP, 'target_seen': True}}}


def test_the_wait_covers_the_first_lit_frames_and_ends():
    mem = owner()
    assert O.picker_fade_hold_step(LIT, mem, 'unknown', A) is None        # a fight's own unread frame
    assert O.picker_fade_hold_step(DARK, mem, 'unknown', A) == []
    for tick, held in ((11, []), (12, []), (13, None)):
        mem['tick'] = tick
        assert O.picker_fade_hold_step(LIT, mem, 'unknown', A) == held
    mem = owner()
    answers = []
    for tick in range(O.PICKER_FADE_HOLD_MAX + 1):
        mem['tick'] = tick
        answers.append(O.picker_fade_hold_step(DARK, mem, 'unknown', A))
    assert answers == [[]] * O.PICKER_FADE_HOLD_MAX + [None]


@pytest.mark.parametrize('kind,actions', [('text', A), ('unknown', []), ('unknown', [{'type': 'pad', 'buttons': ['b']}])])
def test_other_screens_and_inputs_are_untouched(kind, actions):
    assert O.picker_fade_hold_step(DARK, owner(), kind, actions) is None


def test_a_picker_that_is_gone_holds_nothing():
    mem = owner()
    mem['flow']['sortie_attempt']['picker_gone'] = True
    assert O.picker_fade_hold_step(DARK, mem, 'unknown', A) is None


HOME, HUB = 'アルマムーン', 'ヘリオポリス'


def waiting_for_the_escort(*, sent=False):
    order = {'step': STEP, 'general': 'シフォン', 'source': HOME, 'target': HUB, 'purpose': 'move',
             'hero_escort_move': True, 'cards': []}
    roster = ['どうし', 'ショコラ', 'コンポート', 'マカデミア']
    return {'chapter': 12, 'month': '9-1', 'tick': 600, '_records': [], 'captured': [HUB],
            'plan': {'orders': {STEP: 'launched_unconfirmed'}, 'active': None},
            'world': {'hero_castle': HOME, 'garrison': {HOME: roster, HUB: ['シュガー']},
                      'garrison_tick': {HOME: 600, HUB: 590},
                      'launched_orders': {STEP: order},
                      'sorties': {STEP: {'general': 'シフォン', 'source': HOME, 'target': None, 'planned_target': HUB,
                                         'status': 'launched_unconfirmed', 'purpose': 'move', 'tick': 100,
                                         'departure_input_sent': sent}}}}, roster


def test_a_general_gone_from_the_whole_list_is_no_longer_waited_for():
    mem, roster = waiting_for_the_escort()
    assert routes.hero_hub_sequence(mem, {HOME, HUB})['pending'] == ['シフォン']
    settle_unseen_departures_from_roster(mem, HOME, roster)
    state = routes.hero_hub_sequence(mem, {HOME, HUB})
    assert (state['pending'], state['confirmed'], state['failed']) == ([], [], ['シフォン'])
    sortie = mem['world']['sorties'][STEP]
    assert (sortie['status'], sortie['planned_target']) == ('en_route', HUB)      # an entry there still finds him
    assert mem['plan']['orders'][STEP] == 'failed'
    assert not routes.unread_dispatches(mem, HUB) and not routes.unconfirmed_move_count(mem, HUB)
    assert _inbound_defenders(mem, HUB) == (0, 0) and _sortie_reserved_target(mem, STEP, sortie) is None
    mem['world']['garrison'][HUB] = ['シュガー', 'シフォン']       # the hub's own list shows him after all
    assert routes.hero_hub_sequence(mem, {HOME, HUB})['confirmed'] == ['シフォン']


def test_his_deadline_asks_where_he_stands():
    mem, roster = waiting_for_the_escort()
    settle_unseen_departures_from_roster(mem, HOME, roster)
    mem['tick'] = 20000
    _relaunch_overdue_march(mem)
    assert mem['world']['sorties'][STEP]['status'] == 'overdue'
    assert 'シフォン' in mem['world']['general_location_unknown']
    decisions = [r['decision'] for r in mem['_records']]
    assert 'sortie_march_withdrawn_settled' in decisions and 'sortie_march_overdue_settled' not in decisions


def test_a_boss_march_keeps_its_own_rules():
    mem, roster = waiting_for_the_escort()
    mem['world']['sorties'][STEP]['planned_target'] = 'ボス'
    settle_unseen_departures_from_roster(mem, HOME, roster)
    assert mem['world']['sorties'][STEP]['status'] == 'launched_unconfirmed'


def test_a_sent_departure_gone_from_the_whole_list_marches_to_its_castle():
    """g2025 2027-01-01 15:21-15:45: セルリアク stood in ブラックランド, recorded as maybe launched."""
    mem, roster = waiting_for_the_escort(sent=True)
    settle_unseen_departures_from_roster(mem, HOME, roster)
    sortie = mem['world']['sorties'][STEP]
    assert (sortie['status'], sortie['target'], sortie['launch_confirmed']) == ('en_route', HUB, True)
    assert not sortie.get('destination_unseen')
    assert mem['plan']['orders'][STEP] == 'launched'
    assert [s for s, _ in routes.unread_dispatches(mem, HUB)] == [STEP]      # the hub's list is asked for him
    mem['tick'] = 700
    _settle_listed_arrivals(mem, HUB, ['シュガー', 'シフォン'])
    assert sortie['status'] == 'arrived' and mem['plan']['orders'][STEP] == 'done'


def test_a_sent_attack_gone_from_the_whole_list_is_launched_once():
    mem, roster = waiting_for_the_escort(sent=True)
    sortie = mem['world']['sorties'][STEP]
    for row in (sortie, mem['world']['launched_orders'][STEP]):
        row['purpose'] = 'attack'
    sortie['planned_target'] = mem['world']['launched_orders'][STEP]['target'] = 'ディランダ'
    for _ in range(2):
        settle_unseen_departures_from_roster(mem, HOME, roster)
    assert (sortie['status'], sortie['target']) == ('en_route', 'ディランダ')
    assert [r['decision'] for r in mem['_records']].count('sortie_launch_confirmed') == 1


@pytest.mark.parametrize('known', ['fallen', 'unknown', 'castle', 'another march'])
def test_a_general_absent_for_another_reason_is_not_put_on_the_road(known):
    mem, roster = waiting_for_the_escort(sent=True)
    if known == 'fallen':
        mem['fallen_defenders'] = [['シフォン', HOME, 590]]
    elif known == 'unknown':
        mem['world']['general_location_unknown'] = ['シフォン']
    elif known == 'castle':
        mem['general_statuses'] = {'statuses': {'シフォン': {
            'location_observed': True, 'location': 'castle', 'tick': 500}}}
    else:
        mem['world']['sorties']['A:2:M2'] = {'general': 'シフォン', 'status': 'en_route', 'tick': 400,
                                             'source': HUB, 'target': HOME}
    settle_unseen_departures_from_roster(mem, HOME, roster)
    assert mem['world']['sorties'][STEP]['status'] == 'launched_unconfirmed'
    assert mem['plan']['orders'][STEP] == 'launched_unconfirmed'


@pytest.mark.parametrize('sent,castle,extra', [(True, HUB, []), (True, HOME, ['シフォン']),
                                               (False, HUB, []), (False, HOME, ['シフォン'])])
def test_another_castle_or_a_general_at_home_changes_nothing(sent, castle, extra):
    mem, roster = waiting_for_the_escort(sent=sent)
    settle_unseen_departures_from_roster(mem, castle, roster + extra)
    assert mem['world']['sorties'][STEP]['status'] == 'launched_unconfirmed'
    assert mem['plan']['orders'][STEP] == 'launched_unconfirmed'


def test_a_draw_in_a_fight_without_the_enemys_name_is_counted(monkeypatch):
    """15:04:16-15:04:26: the draw was not counted, its spent downs stayed, and
    the next おくのて was given up."""
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    identity = {'game': 'hanjuku-speedrun', 'generation': 2025, 'lease_id': 'x', 'runtime_id': 'g2025'}
    state = {'policy': {'chapter': 12, 'month': '9-1', 'tick': 100, '_records': [], 'captured': [HUB],
                        'defense_castle': HUB, 'egg_uses': {'シュガー': 0}, '_run_identity': identity,
                        'world': {'garrison': {HUB: ['シュガー']}}}}
    records = []
    for number in range(1, 7):
        _, state = O.decide(frame(f'unnamed-summon-okunote-{number}'), state, run_identity=identity)
        records += [r['decision'] for r in state.get('_records') or ()]
    battle = state['policy']['battle']
    assert (battle['ally'], battle['enemy'], battle['okunote_summon_draws']) == ('シュガー', None, 1)
    assert 'battle_okunote_summon_open_failed' not in records
