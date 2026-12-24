"""Owner 2026-12-24: B is dropped while a general speaks (v2246)."""
import time
from pathlib import Path

import pytest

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
