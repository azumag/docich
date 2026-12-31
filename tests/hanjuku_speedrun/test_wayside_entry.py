"""g2025 chapter 6, 2027-01-01 01:35:13: an army sent past an enemy castle walks into it."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle
from docich.hanjuku_speedrun.hanjuku.judgment.battle import _battle_context
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import parse
from .test_rta_chart import memory

FRAME = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku/g2025-wayside-entry-toutou.png'
KIT = ['ミックミー'] * 3


@pytest.fixture(autouse=True)
def chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _march(**over):
    return {'general': 'シェーブル', 'source': 'オケアナ', 'target': 'アブダレ', 'purpose': 'attack',
            'status': 'en_route', 'tick': 300, 'departure_binding': {'cards': KIT}, **over}


def _enter(*marches, **over):
    sorties = {f'm{i}': row for i, row in enumerate(marches)}
    mem = memory(chapter=6, tick=640, captured=['オケアナ', 'イカリア'], world={'sorties': sorties}, **over)
    screen = parse(read_png(FRAME).resized())
    assert screen.kind == 'attack_started'
    battle.message_step(screen, mem)
    return mem


def _decisions(mem):
    return [r['decision'] for r in mem['_records']]


def test_the_kit_of_the_march_serves_the_castle_on_its_way():
    mem = _enter(_march(tick=20, status='arrived', target='オケアナ'), _march())
    assert _battle_context(mem, 'シェーブル') == {
        'castle': 'トウトウ', 'side': 'attack', 'step': 'm1', 'entry_evidence': None}
    row = mem['world']['sorties']['m1']
    assert (row['status'], row['target']) == ('arrived', 'トウトウ')
    # The message stays for another look: nothing is bound twice.
    battle.message_step(parse(read_png(FRAME).resized()), mem)
    assert _decisions(mem).count('sortie_entered_on_the_way') == 1
    assert _battle_context(mem, 'シェーブル')['step'] == 'm1'


def test_a_boss_wave_keeps_its_own_record():
    mem = _enter(_march(target='ボス'))
    assert _battle_context(mem, 'シェーブル')['step'] == 'm0'
    row = mem['world']['sorties']['m0']
    assert (row['status'], row['target']) == ('en_route', 'ボス')


@pytest.mark.parametrize('march', [
    _march(status='arrived'), _march(status='cancelled'), _march(purpose='move', target='イカリア'),
    _march(general='アテナ'), _march(tick=None)])
def test_a_march_that_cannot_be_his_is_not_guessed(march):
    mem = _enter(march)
    assert 'sortie_entered_on_the_way' not in _decisions(mem)


def test_the_newest_march_decides():
    mem = _enter(_march(), _march(tick=500, status='cancelled'))
    assert 'sortie_entered_on_the_way' not in _decisions(mem)


def test_the_march_sent_there_is_matched_as_before():
    mem = _enter(_march(target='トウトウ'))
    assert 'sortie_entered_on_the_way' not in _decisions(mem)
    assert mem['plan']['attack']['step'] == 'm0'
