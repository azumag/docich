"""The free monthly audition has an input owner even inside the boss-entry window."""

import pytest

import docich.hanjuku_speedrun.hanjuku.orchestrator as orchestrator
import docich.hanjuku_speedrun.hanjuku.os_layer.screen as screen_module
from docich.hanjuku_speedrun.hanjuku.flows import month
from docich.hanjuku_speedrun.hanjuku.orchestrator import decide
from docich.hanjuku_speedrun.hanjuku.os_layer.commands import FAST_FORWARD_HOLD_A_FRAMES, pad
from docich.hanjuku_speedrun.hanjuku.os_layer.font import TextLine
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import Frame
from docich.hanjuku_speedrun.hanjuku.state.regions import flow as _flow
from docich.hanjuku_speedrun.hanjuku_screen import Screen


@pytest.fixture(autouse=True)
def _chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def screen_for(text, *, kind='text', hand=None):
    return Screen([], hand, text, kind=kind,
                  header={'year': 3, 'month': 6, 'gold': 283})


def text_line(text, y=151):
    return TextLine(y, tuple((24 + i * 8, ch) for i, ch in enumerate(text)))


def solid():
    return Frame(256, 224, bytes((255, 255, 255)) * (256 * 224))


def test_the_spoken_introduction_is_mashed_before_the_music():
    mem = {'chapter': 5, 'month': '3-6', 'tick': 100, '_records': []}
    actions = month.event_audition_step(
        screen_for('「おめにかかれて こうえいです。このたび'), mem, 'concert')
    assert actions and actions[0]['type'] == 'tap_seq'
    assert actions[0]['count'] == 6
    assert any(r['decision'] == 'event_audition_seen' for r in mem['_records'])


def test_the_music_performance_uses_one_owned_fast_forward_not_a_multi_tap():
    mem = {'chapter': 5, 'month': '3-6', 'tick': 100, '_records': []}
    actions = month.event_audition_step(
        screen_for('3ねん6のつき283Gミュージックスタートッ!!'), mem, 'concert')
    assert len(actions) == 1
    assert actions[0]['type'] == 'pad'
    assert actions[0]['buttons'] == ['a']
    assert actions[0]['hold_ms'] == round(FAST_FORWARD_HOLD_A_FRAMES * 1000 / 60)
    assert _flow(mem)['event_audition']['recruit_dance'] is True
    advances = [r for r in mem['_records'] if r['decision'] == 'event_audition_advance']
    assert advances and advances[-1]['observed_metric']['stage'] == 'performance'


def test_the_choice_selects_the_default_first_candidate():
    mem = {'chapter': 5, 'month': '3-6', 'tick': 100, '_records': []}
    month.event_audition_step(screen_for('ミュージックスタートッ!!'), mem, 'concert')
    actions = month.event_audition_step(screen_for('「さ! だれか ひとり'), mem, 'concert')
    assert actions == [pad('a')]
    state = _flow(mem)['event_audition']
    assert state['audition_pick_sent'] is True
    assert state['recruit_picked'] is True
    assert any(r['decision'] == 'event_audition_pick' for r in mem['_records'])


def test_the_join_notice_records_the_recruit_and_schedules_the_roster_receipt():
    mem = {'chapter': 5, 'month': '3-6', 'tick': 100, '_records': [],
           'egg_beaten': {'キッシュ': 90}, 'generals_lost': ['キッシュ']}
    month.event_audition_step(screen_for('ミュージックスタートッ!!'), mem, 'concert')
    joined = 'キッシュがはいかにくわわった!'
    screen = Screen([text_line(joined)], None, joined, kind='text',
                    header={'year': 3, 'month': 6, 'gold': 283})
    actions = month.event_audition_step(screen, mem, 'concert')
    assert actions == [pad('a')]
    assert 'キッシュ' in _flow(mem)['event_audition']['joined_names']
    assert 'キッシュ' not in mem['egg_beaten']
    assert 'キッシュ' not in mem['generals_lost']
    assert mem.get('roster_read_due')
    assert any(r['decision'] == 'event_audition_join' and r.get('general') == 'キッシュ'
               for r in mem['_records'])


def test_the_month_menu_releases_the_session_with_a_receipt():
    mem = {'chapter': 5, 'month': '3-6', 'tick': 100, '_records': []}
    month.event_audition_step(screen_for('ミュージックスタートッ!!'), mem, 'concert')
    assert month.event_audition_step(screen_for('', kind='month_menu'), mem, 'month_menu') is None
    assert 'event_audition' not in _flow(mem)
    done = [r for r in mem['_records'] if r['decision'] == 'event_audition_done']
    assert done and done[-1]['observed_metric']['outcome'] == 'closed'


def test_a_battle_or_field_phase_releases_the_session_instead_of_owning_it():
    mem = {'chapter': 5, 'month': '3-6', 'tick': 100, '_records': []}
    month.event_audition_step(screen_for('ミュージックスタートッ!!'), mem, 'concert')
    assert month.event_audition_step(screen_for('敵の攻撃'), mem, 'battle') is None
    assert 'event_audition' not in _flow(mem)
    done = [r for r in mem['_records'] if r['decision'] == 'event_audition_done']
    assert done and done[-1]['observed_metric']['outcome'] == 'closed'


def test_a_foreign_pending_menu_releases_the_session():
    mem = {'chapter': 5, 'month': '3-6', 'tick': 100, '_records': []}
    month.event_audition_step(screen_for('ミュージックスタートッ!!'), mem, 'concert')
    assert month.event_audition_step(screen_for('', kind='battle_menu_pending'), mem, 'battle') is None
    assert 'event_audition' not in _flow(mem)


def test_the_spoken_introduction_rapid_press_is_recorded_as_owned_input():
    mem = {'chapter': 5, 'month': '3-6', 'tick': 100, '_records': []}
    month.event_audition_step(screen_for('「おめにかかれて こうえいです。このたび'), mem, 'concert')
    actions = month.event_audition_step(screen_for('「おめにかかれて こうえいです。このたび'), mem, 'concert')
    assert actions and actions[0]['type'] == 'tap_seq'
    advances = [r for r in mem['_records'] if r['decision'] == 'event_audition_advance']
    assert advances and advances[-1]['observed_metric']['stage'] == 'spoken_introduction'


def test_an_unrelated_concert_text_does_not_start_the_owner():
    mem = {'chapter': 5, 'month': '3-6', 'tick': 100, '_records': []}
    assert month.event_audition_step(screen_for('すぎやまこういちです'), mem, 'concert') is None
    assert 'event_audition' not in _flow(mem)


def test_the_owned_music_frame_never_reaches_the_boss_window_blind_hold(monkeypatch):
    text = '3ねん6のつき283Gミュージックスタートッ!!'
    monkeypatch.setattr(screen_module, 'parse',
                        lambda frame, phase=None: screen_for(text))
    monkeypatch.setattr(orchestrator, 'classify', lambda frame: 'concert')
    mem = {'chapter': 5, 'month': '3-6', 'tick': 100, '_records': [],
           'boss_entry_last': {'ビーツ': {
               'general': 'ビーツ', 'castle': 'ボス', 'side': 'attack',
               'entry_evidence': 'measured_boss_entry', 'tick': 100}}}
    actions, state = decide(solid(), {'policy': mem})
    assert len(actions) == 1 and actions[0]['type'] == 'pad' and actions[0]['buttons'] == ['a']
    records = state.get('_records') or []
    assert any(r['decision'] == 'event_audition_advance' for r in records)
    assert not any(r['decision'] in ('unknown_hold_advance', 'stuck_text_advance') for r in records)
    assert 'unknown_hold_watch' not in state['policy']
