"""g2025 chapter 6, 2027-01-01 01:26: a castle taken without a fight, then a fight on the road."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle
from docich.hanjuku_speedrun.hanjuku.judgment.battle import _battle_context, okunote_place_possible
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import parse
from docich.hanjuku_speedrun.hanjuku.os_layer.world import _confirmed_flags
from .test_rta_chart import memory

FRAMES = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku'


@pytest.fixture(autouse=True)
def chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _screen(name):
    return parse(read_png(FRAMES / f'g2025-{name}.png').resized())


def _mem():
    march = {'general': 'マンゴスチン', 'source': 'アルマムーン', 'target': 'アルブラーカ',
             'purpose': 'retake', 'status': 'en_route'}
    return memory(chapter=6, tick=500, captured=['セレーネ', 'イカリア'],
                  world_map_flags={'セレーネ': 'own'},
                  world={'sorties': {'m': march}, 'garrison': {'セレーネ': []}})


def _decisions(mem):
    return [r['decision'] for r in mem['_records']]


def test_the_road_fight_is_not_the_defence_of_the_castle_that_fell():
    mem = _mem()
    walk_in, encounter = _screen('walk-in-selene'), _screen('encounter-mangosteen')
    assert (walk_in.kind, encounter.kind) == ('defense_started', 'field_encounter_started')
    battle.message_step(walk_in, mem)
    assert _battle_context(mem, 'マンゴスチン')['side'] == 'defense'
    battle.message_step(encounter, mem)
    context = _battle_context(mem, 'マンゴスチン')
    assert (context['castle'], context['side'], context['step']) == (None, None, 'm')
    assert not okunote_place_possible(mem, {**context, 'ally': 'マンゴスチン'})
    assert _decisions(mem).count('defense_entry_replaced') == 1
    # The same message stays on screen for another look.
    battle.message_step(encounter, mem)
    assert _decisions(mem).count('defense_entry_replaced') == 1


def test_the_next_enemy_flag_confirms_the_loss():
    mem = _mem()
    assert _confirmed_flags(_mem(), {'セレーネ': 'enemy'}) == {}
    battle.message_step(_screen('walk-in-selene'), mem)
    battle.message_step(_screen('encounter-mangosteen'), mem)
    assert mem['defense_unfought'] == {'セレーネ': 500}
    assert _confirmed_flags(mem, {'セレーネ': 'enemy'}) == {'セレーネ': 'enemy'}


def test_a_defence_still_being_fought_keeps_its_entry():
    mem = _mem()
    battle.message_step(_screen('walk-in-selene'), mem)
    mem['battle'] = {'ally': 'シェーブル', 'castle': 'セレーネ', 'side': 'defense'}
    battle.message_step(_screen('encounter-mangosteen'), mem)
    assert 'defense_entry_replaced' not in _decisions(mem)
