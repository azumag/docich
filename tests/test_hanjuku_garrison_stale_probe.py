"""docich#6267/#6272: stale singleton garrisons must be reread inside the month."""

import pytest

from docich import hanjuku_chart as chart
from docich.hanjuku.strategy import replan, routes


@pytest.fixture(autouse=True)
def ordinary_defender_rule(monkeypatch):
    """These legacy chapter-3 scenarios exercise the non-free defender rule.

    Chapter 3 is guard-free in production; the same rule remains live in
    chapters 4-8 and 10-12, so pin the policy constant for these regression
    fixtures while test_hanjuku_early_guard_free covers the production floor.
    """
    monkeypatch.setattr(chart, 'GUARD_FREE_CHAPTERS', frozenset({1, 2, 9}))


def _memory(country_count):
    chapter = 3
    home = chart.home_castle(chapter)
    owned = [home, 'グリン']
    return {
        'chapter': chapter, 'month': '7-11', 'tick': 20000,
        'captured': owned, 'lost': [],
        'country_general_count': {'count': country_count},
        'soldiers_seen': 100, 'house_eggs': {}, 'general_location_unknown': [],
        'boss_victories': {'chapter': chapter},
        '_records': [], 'plan': {'orders': {}}, 'orders': {},
        'world': {
            'garrison': {home: ['home-guard'], 'グリン': ['grin-guard']},
            'garrison_tick': {home: 18000, 'グリン': 19000},
            'sorties': {}, 'launched_orders': {},
            'route_probe_read_tick': {}, 'arrival_probe_tick': {},
        },
    }


def _isolate_with_legal_hero_move(monkeypatch):
    home = chart.home_castle(3)
    monkeypatch.setattr(replan, '_interim_source', lambda *args, **kwargs: None)
    monkeypatch.setattr(replan, '_garrison_rotation', lambda *args, **kwargs: [
        {'general': 'home-guard', 'source': home, 'target': 'グリン',
         'cards': [], 'after': None, 'purpose': 'move', 'hero_hub_move': True},
    ])
    monkeypatch.setattr(replan.chart, 'march_blocked', lambda *args, **kwargs: False)
    monkeypatch.setattr(replan, '_post_conquest_wait', lambda *args, **kwargs: False)


def test_zero_staffed_sources_with_unlocated_general_probes_before_busy_work(monkeypatch):
    mem = _memory(country_count=4)
    _isolate_with_legal_hero_move(monkeypatch)

    candidates = replan.interim_candidates(mem, allow_sole=False)

    assert list(candidates)[0] == 'probe_stuck_1'
    assert any(key.startswith('move_') for key in candidates)
    probe = candidates['probe_stuck_1']
    assert probe['source'] in {chart.home_castle(3), 'グリン'}
    assert probe['source_probe'] is True
    assert probe['roster_probe'] is True


def test_zero_staffed_sources_without_unlocated_general_does_not_probe(monkeypatch):
    mem = _memory(country_count=3)
    # The third general is already marching, so the cached two roster names plus
    # the in-flight general fully account for the country total.
    mem['world']['sorties']['I:flight:1'] = {
        'source': 'グリン', 'target': 'リグア', 'general': 'marching-general',
        'purpose': 'move', 'status': 'en_route', 'tick': mem['tick'] - 10,
    }
    _isolate_with_legal_hero_move(monkeypatch)

    candidates = replan.interim_candidates(mem, allow_sole=False)

    assert 'probe_stuck_1' not in candidates
