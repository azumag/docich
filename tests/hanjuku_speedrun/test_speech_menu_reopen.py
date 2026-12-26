"""Owner 2026-12-24: B is dropped while a general speaks (v2246)."""
import time
from pathlib import Path

import pytest

from docich.hanjuku_speedrun import hanjuku_policy as p
from docich.hanjuku_speedrun.hanjuku.flows import battle as flow
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku_screen import parse

FIX = Path(__file__).resolve().parents[1] / 'fixtures' / 'hanjuku'
SPEECH = parse(read_png(FIX / 'g1841-battle-opening-speech.png'))
QUIET = parse(read_png(FIX / 'g1841-battle-after-speech.png'))


@pytest.fixture(autouse=True)
def _chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _cur(owner, age):
    at = time.monotonic() - age
    opening = ({'card_flow': {'stage': 'menu', 'card': 'ブラッキー', 'menu_open_issued_at': at}} if owner == 'card'
               else {'command_open_pending': {'owner': 'survival', 'issued_at': at}})
    return {'ally': 'ビシソワーズ', 'enemy': 'チキータ', 'ally_hp': 27, 'enemy_hp': 74, **opening}


def test_the_bubble_is_seen():
    assert SPEECH.battle and SPEECH.battle_speech
    assert QUIET.battle and not QUIET.battle_speech


@pytest.mark.parametrize('owner', ['card', 'survival'])
def test_b_is_sent_again_once_the_speech_is_gone(owner):
    cur, mem = _cur(owner, 2.5), {}
    assert not flow._speech_swallowed_open(mem, cur, SPEECH)
    assert flow._speech_swallowed_open(mem, cur, QUIET)
    assert not flow._speech_swallowed_open(mem, cur, QUIET)       # once
    assert mem['_records'][-1]['decision'] == 'battle_speech_menu_reopen'


def test_a_box_that_may_still_be_drawing_is_left_alone():
    cur = _cur('card', 2.5)
    assert not flow._speech_swallowed_open({}, cur, QUIET)         # no speech after our B
    cur = _cur('card', 1.0)
    flow._speech_swallowed_open({}, cur, SPEECH)
    assert not flow._speech_swallowed_open({}, cur, QUIET)


def test_opening_preempt_b_during_speech_is_reopened_after_the_bubble(monkeypatch):
    # g1874 2026-12-27 00:52: Hermes vs Artemis. The opening preempt B was
    # decided on a speech-bubble frame, the game dropped it, and the speech
    # was gone before the first flow frame. The menu-open clock then waited
    # its full 8-frame draw window (~11 s) while Artemis summoned her egg.
    monkeypatch.setattr(flow, '_resolve_opening_kit', lambda mem, cur: (['ブラッキー'], 'x'))
    mem = {'chapter': 9, 'tick': 100, '_records': []}
    assert flow.battle_step(SPEECH, mem) == [p.pad('b')]
    assert mem['opening_menu_b_sent']['battle_speech'] is True
    assert mem['_records'][-1]['observed_metric']['battle_speech'] is True

    mem['tick'] = 101
    assert flow.battle_step(QUIET, mem) == []
    pending = mem['battle']['command_open_pending']
    assert pending['speech_after_b'] is True
    pending['issued_at'] -= 2.5
    mem['tick'] = 102
    assert flow.battle_step(QUIET, mem) == [p.pad('b')]
    assert mem['_records'][-1]['decision'] == 'battle_speech_menu_reopen'


def test_opening_preempt_b_during_speech_is_reopened_for_a_card_flow():
    mem = {'chapter': 9, 'tick': 200, '_records': []}
    cur = {'ally': 'デーメーテール', 'enemy': 'ゼウス', 'ally_hp': 20, 'enemy_hp': 85,
           'opening_menu_b_issued_at': time.monotonic() - 2.5,
           'opening_menu_b_tick': 200, 'opening_menu_b_speech': True}
    flow._begin_card_flow(mem, cur, {'card': 'イッテツーン', 'stage': 'menu'},
                          source='chart_tactic')
    assert cur['card_flow']['opening_b_reused'] is True
    assert cur['card_flow']['speech_after_b'] is True
    assert flow._speech_swallowed_open(mem, cur, QUIET)
    assert mem['_records'][-1]['decision'] == 'battle_speech_menu_reopen'
