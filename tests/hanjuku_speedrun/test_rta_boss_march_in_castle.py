"""A boss march the game stopped inside our own castle goes on from there (v2595)."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import map as map_flow
from docich.hanjuku_speedrun.hanjuku.flows import recall as recall_flow
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import parse
from docich.hanjuku_speedrun.hanjuku_screen import Screen

FIXTURES = Path(__file__).parent.parent / 'fixtures' / 'hanjuku'
MENU = 'g706-resume-castle-menu.png'                 # しゅつげき／ステータス
PANEL = 'g1059-snow-castle-status-menu.png'          # アルマムーン, 14 residents, four rows shown
SMALL = 'g706-resume-castle-status.png'              # スペランザ: どうし and シェーブル, both shown


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def march(general, **more):
    return {'general': general, 'source': 'アルブラーカ', 'target': 'ボス', 'purpose': 'attack',
            'status': 'en_route', 'tick': 200, **more}


def memory(chapter=6, captured=('アルブラーカ',), **sorties):
    return {'chapter': chapter, 'tick': 1000, '_records': [], 'captured': list(captured),
            'world': {'sorties': sorties}, 'plan': {'orders': {step: 'launched' for step in sorties}}}


def looked_up(mem, general):
    """The state right after the roster's SELECT and the A on his position."""
    field = Screen([], None, '', kind='map')
    field.cursor = field.marker = (140, 120)
    assert [a['buttons'] for a in map_flow._enter_boss_from_camp(field, mem, general)] == [['a']]


def see(mem, name):
    frame = read_png(FIXTURES / name)
    mem['tick'] += 1
    return recall_flow.camp_recall_step(parse(frame), mem, frame)


def pressed(actions):
    return [a['buttons'][0] for a in actions if a.get('type') == 'pad']


def decisions(mem, name):
    return [row for row in mem['_records'] if row.get('decision') == name]


def test_the_castle_he_stopped_in_is_read_and_he_leaves_from_it():
    """g2059 2027-01-02 12:44:55 (ビーツ), 12:46:39 (デュオニソス): closed unread, idle till 12:53."""
    mem = memory(a=march('アルテミス'), b=march('エピィ'), c=march('ゼウス'))
    looked_up(mem, 'アルテミス')
    assert pressed(see(mem, MENU)) == ['down', 'a']
    assert pressed(see(mem, MENU)) == []                # the panel is still being drawn
    assert pressed(see(mem, PANEL)) == ['b', 'b']
    assert not recall_flow.recall_state(mem)
    assert decisions(mem, 'camp_group_screen') == []
    sorties, plan = mem['world']['sorties'], mem['plan']
    # Everyone on the page is sent on, not only the one who was looked up.
    for step in ('a', 'b'):
        assert sorties[step]['status'] == 'arrived' and sorties[step]['transit_to'] == 'ボス'
        assert plan['source_override'][step] == 'アルマムーン' and plan['orders'][step] == 'pending'
    assert sorties['c']['status'] == 'en_route' and plan['orders']['c'] == 'launched'


def test_a_long_list_does_not_hide_the_general_the_cursor_stood_on():
    mem = memory(c=march('ゼウス'))
    looked_up(mem, 'ゼウス')
    see(mem, MENU)
    see(mem, PANEL)                                     # 14 residents, ゼウス below the four rows
    assert mem['plan']['source_override'] == {'c': 'アルマムーン'}


def test_a_march_already_given_up_leaves_from_there_too():
    mem = memory(a=march('アルテミス', status='overdue'), b=march('エピィ', status='overdue'))
    mem['plan']['orders'] = {'a': 'pending', 'b': 'pending'}    # re-issued from the old source
    looked_up(mem, 'アルテミス')
    see(mem, MENU)
    see(mem, PANEL)
    assert mem['world']['sorties']['a']['status'] == 'arrived'
    assert mem['plan']['source_override'] == {'a': 'アルマムーン'}    # only the one looked up


@pytest.mark.parametrize('order, more', [
    ('done', {}), ('failed', {}), ('pending', {'fell': True}), ('pending', {'target': 'アブダレ'})])
def test_a_march_whose_order_is_settled_is_not_brought_back(order, more):
    mem = memory(a=march('アルテミス', **{'status': 'overdue', **more}))
    mem['plan']['orders'] = {'a': order}
    looked_up(mem, 'アルテミス')
    see(mem, MENU)
    see(mem, PANEL)
    assert decisions(mem, 'boss_march_in_castle')[0]['observed_metric']['resumed'] == 0
    assert mem['plan']['orders'] == {'a': order} and not mem['plan'].get('source_override')


def test_an_older_given_up_march_does_not_leave_beside_the_present_one():
    mem = memory(old=march('アルテミス', status='overdue', tick=100), now=march('アルテミス'))
    mem['plan']['orders']['old'] = 'pending'
    looked_up(mem, 'アルテミス')
    see(mem, MENU)
    see(mem, PANEL)
    assert mem['plan']['source_override'] == {'now': 'アルマムーン'}


def test_an_unread_head_count_is_not_taken_for_a_long_list():
    mem = memory(c=march('ゼウス'))
    looked_up(mem, 'ゼウス')
    see(mem, MENU)
    frame, sent = read_png(FIXTURES / PANEL), []
    while recall_flow.recall_state(mem) and len(sent) < 20:
        screen = parse(frame)
        screen.text = screen.text.replace('しょうぐん14めい', 'しょうぐんめい')
        assert 'しょうぐん14' not in screen.text
        mem['tick'] += 1
        sent.append(pressed(recall_flow.camp_recall_step(screen, mem, frame)))
    assert sent[0] == [] and sent[-1] == ['b', 'b'] and len(sent) < 20
    assert not mem['plan'].get('source_override')


def test_a_misread_row_in_a_short_list_is_read_again_and_never_guessed(monkeypatch):
    from docich.hanjuku_speedrun.hanjuku.flows import house
    monkeypatch.setattr(house, '_general_names', lambda names: names[:1])
    mem = memory(2, ('スペランザ',), c=march('ゼウス'))
    looked_up(mem, 'ゼウス')
    see(mem, MENU)
    sent = [pressed(see(mem, SMALL)) for _ in range(20) if recall_flow.recall_state(mem)]
    assert sent[0] == [] and sent[-1] == ['b', 'b'] and len(sent) < 20
    assert not mem['plan'].get('source_override')


def test_the_monthly_boss_move_keeps_its_own_castle_reading(monkeypatch):
    from docich.hanjuku_speedrun.hanjuku.flows import post_month_status
    mem = memory(a=march('アルテミス'))
    looked_up(mem, 'アルテミス')
    state = recall_flow.recall_state(mem)
    state.pop('boss_door')                              # the month's task has no such mark
    state.pop('camp_kind')
    state.pop('tent_seen')
    opened = []
    monkeypatch.setattr(post_month_status, 'recall_opened_castle',
                        lambda _mem, recall: opened.append(recall['general']) or True)
    assert see(mem, MENU) == []
    assert opened == ['アルテミス']


def test_a_castle_whose_whole_list_lacks_him_is_only_the_one_beside_his_camp():
    mem = memory(2, ('スペランザ',), c=march('ゼウス'))
    looked_up(mem, 'ゼウス')
    see(mem, MENU)
    assert pressed(see(mem, SMALL)) == ['b', 'b']
    assert mem['world']['sorties']['c']['status'] == 'en_route'
    assert not mem['plan'].get('source_override')


def test_a_menu_that_never_names_its_castle_is_closed_as_before():
    mem = memory(a=march('アルテミス'))
    looked_up(mem, 'アルテミス')
    sent = [pressed(see(mem, MENU) or []) for _ in range(20) if recall_flow.recall_state(mem)]
    assert sent[-1] == ['b'] and not recall_flow.recall_state(mem)
    assert len(decisions(mem, 'camp_group_screen')) == 1


@pytest.mark.parametrize('door, resets, released', [
    (True, 1, True), (True, 0, False), (False, 1, False)])
def test_a_look_up_cut_by_a_battle_does_not_wait_its_turn_again(door, resets, released):
    """g2059 2027-01-02 12:43:45: ブカティーニ's picker was lost to another's boss battle."""
    mem = memory(a=march('ブカティーニ'))
    assert map_flow.boss_door_candidate(mem) == ('a', 'ブカティーニ')
    recall_flow._release_boss_door_try(mem, {'boss_door': door, 'general': 'ブカティーニ',
                                             'battle_resets': resets})
    again = map_flow.boss_door_candidate(mem)
    assert again == (('a', 'ブカティーニ') if released else None)
