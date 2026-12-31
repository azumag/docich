"""A departure a battle broke off, whose castle became ours meanwhile (g2025 2026-12-31 23:38:52)."""
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku.flows import deploy
from docich.hanjuku_speedrun.hanjuku.strategy import rta_chart
from .test_rta_chart import memory, request

OWNED = ['オトラント', 'ヒュペルボレア', 'カルーン', 'テラビル', 'ジュメルズ', 'クロチェット', 'ボッサール', 'アイアイエー']


@pytest.fixture(autouse=True)
def chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _mem(**sortie):
    row = {'general': 'ガスパチョ', 'source': 'クロチェット', 'target': None, 'planned_target': 'アイアイエー',
           'purpose': 'attack', 'status': 'launched_unconfirmed', 'settled_target_owned': True, 'tick': 697, **sortie}
    return memory(chapter=5, tick=1000, captured=OWNED, plan={'orders': {'s': 'failed'}},
                  world={'sorties': {'s': row}, 'garrison': {'クロチェット': ['ガスパチョ', 'タルタル']},
                         'garrison_inbound': {'アイアイエー': {'ガスパチョ': [900, 2900]}}})


def _probe(mem):
    return rta_chart._arrival_probe(mem, {chart.home_castle(5), *OWNED})


def _read(monkeypatch, mem, names):
    monkeypatch.setattr(deploy, '_listed_generals', lambda *a: list(names))
    monkeypatch.setattr(deploy, '_present_generals', lambda *a: list(names))
    order = {'step': 'I:probe', 'source': 'クロチェット', 'target': 'プトレマイス', 'general': '—', 'purpose': 'attack'}
    deploy._observe_garrison(SimpleNamespace(text='', lines=[], hand=None), mem, order)
    return [r for r in mem['_records'] if r['decision'] == 'withdrawn_launch_settled']


def test_the_castle_he_was_to_leave_is_read_once_the_target_is_ours():
    probe = _probe(_mem())
    assert (probe['source'], probe['roster_probe']) == ('クロチェット', True)
    assert probe['target'] not in OWNED
    planned = rta_chart.arrange(_mem(), {}, request({c: [] for c in [chart.home_castle(5), *OWNED]}, chapter=5))
    assert any(o.get('roster_probe') and o['source'] == 'クロチェット' for o in planned.values())


@pytest.mark.parametrize('sortie', [{'settled_target_owned': None}, {'status': 'overdue'}])
def test_a_departure_that_is_still_ordered_or_already_aged_out_asks_nothing(sortie):
    assert _probe(_mem(**sortie)) is None


def test_the_read_waits_its_interval():
    assert _probe({**_mem(), 'arrival_probe_tick': {'クロチェット': 990}}) is None


def test_still_listed_he_is_free_again(monkeypatch):
    mem = _mem()
    [settled] = _read(monkeypatch, mem, ['ガスパチョ', 'タルタル'])
    assert settled['observed_metric']['home'] is True
    assert mem['world']['sorties'] == {} and not mem['world'].get('garrison_inbound')
    assert mem['plan']['orders']['s'] == 'failed'          # the castle is ours: nobody is sent again
    assert _probe(mem) is None


def test_gone_from_the_list_he_is_walking_to_his_castle(monkeypatch):
    mem = _mem()
    [settled] = _read(monkeypatch, mem, ['タルタル'])
    assert settled['observed_metric']['home'] is False
    sortie = mem['world']['sorties']['s']
    assert (sortie['status'], sortie['target']) == ('en_route', 'アイアイエー')
    assert _probe(mem)['source'] == 'アイアイエー'


def test_another_departure_keeps_its_record(monkeypatch):
    mem = _mem(settled_target_owned=None)
    assert _read(monkeypatch, mem, ['ガスパチョ', 'タルタル']) == []
    assert mem['world']['sorties']['s']['status'] == 'launched_unconfirmed'
