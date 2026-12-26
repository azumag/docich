"""The fade after the owned-card list must not take the generic A (g1874 2026-12-26 17:33:11, v2377)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.orchestrator import decide
from docich.hanjuku_speedrun.hanjuku.state.regions import flow
from docich.hanjuku_speedrun.hanjuku_pixels import read_png
from .test_hanjuku_season_king_panel import FIXTURES


def _look(name, stage, **census):
    policy = {'chapter': 4, 'tick': 100, 'month': '3-1',
              'card_census': {'stage': stage, 'observations': 3, 'close': 1, 'pages': [], 'rows': [], **census}}
    actions, state = decide(read_png(FIXTURES / f'{name}.png'), {'policy': policy, 'phase': 'field'})
    pressed = [a['buttons'][0] for a in actions if a.get('type') == 'pad']
    return pressed, state['policy'], [r['decision'] for r in state.get('_records', [])]


@pytest.mark.parametrize('stage', ['close', 'menu'])
def test_the_fade_is_watched_without_a_press(monkeypatch, stage):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    pressed, mem, _ = _look('g1874-menu-close-fade', stage)
    assert pressed == [] and flow(mem)['card_census']['yields'] == 1


def test_the_fade_hold_is_bounded_and_off_without_the_chart(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    assert _look('g1874-menu-close-fade', 'close', yields=2)[0] == ['a']
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    assert _look('g1874-menu-close-fade', 'close')[0] == ['a']


@pytest.mark.parametrize('name, yields', [('g1874-king-castle-help', 0), ('g1874-menu-close-fade', 3)])
def test_a_finished_read_is_never_an_abort(monkeypatch, name, yields):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    _, mem, decisions = _look(name, 'close', yields=yields)
    assert 'card_census' not in flow(mem) and 'card_census_abort' not in flow(mem)
    assert 'card_census_abort' not in decisions
