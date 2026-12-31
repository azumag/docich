"""「しょうぐんはおりません……」 ends a source probe at once (g2025 2026-12-31 19:29:59)."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun import hanjuku_policy as policy
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.state.regions import plan as _plan_region
from docich.hanjuku_speedrun.hanjuku_screen import parse

FRAME = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku/g2025-empty-general-list.png'
CLOSE = [policy.pad('b'), policy.pad('b')]


@pytest.fixture(autouse=True)
def chart(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _screen():
    screen = parse(read_png(FRAME).resized())
    assert screen.kind == 'general_list'
    assert 'おりません' in screen.text
    return screen


def _memory(**order):
    row = {'step': 'Mprobe', 'general': '—', 'source': 'コラダイン', 'target': 'イーピヨル',
           'cards': [], 'after': None, 'purpose': 'retake', 'note': 'probe', **order}
    mem = {'chapter': 3, 'tick': 4340, 'captured': ['コラダイン', 'グリン'],
           'garrison': {'アルマムーン': ['どうし', 'トレビス']}}
    plan = _plan_region(mem)
    plan['chart_plan'] = {'orders': [row]}
    plan['active'] = row['step']
    plan['orders'] = {row['step']: 'pending'}
    return mem


def _decisions(mem):
    return [r['decision'] for r in mem.get('_records') or []]


def test_a_source_probe_closes_on_the_first_empty_list():
    mem = _memory(source_probe=True)
    assert policy.deploy_step(_screen(), mem) == CLOSE
    assert _plan_region(mem)['orders']['Mprobe'] == 'done'
    assert 'source_probe_no_sendable_actor' in _decisions(mem)
    # The read counts as this castle's check, so it is not reopened at once.
    assert mem['arrival_probe_tick']['コラダイン'] == 4340


def test_the_empty_list_never_reaches_the_hold_limit():
    mem = _memory(source_probe=True)
    for _ in range(8):
        mem['tick'] += 1
        policy.deploy_step(_screen(), mem)
    assert 'situation_held' not in _decisions(mem)
    assert 'sortie_hold_abandoned' not in _decisions(mem)


def test_a_hero_order_leaves_an_empty_source_at_once_and_stays_pending():
    mem = _memory(general='どうし', source='アルマムーン', target='ジョンリギ', purpose='attack')
    mem.update(chapter=1, captured=[], garrison={})
    assert policy.deploy_step(_screen(), mem) == CLOSE
    assert 'sortie_source_empty' in _decisions(mem)
    assert 'situation_held' not in _decisions(mem)
    assert _plan_region(mem)['orders']['Mprobe'] == 'pending'
