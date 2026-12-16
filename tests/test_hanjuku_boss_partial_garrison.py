"""Tests for boss-wave source picking from partial rosters and move source overrides."""

import pytest

from docich import hanjuku_chart as chart
from docich.hanjuku.state.regions import plan as _plan_region
from docich.hanjuku.strategy import orders, replan


@pytest.fixture(autouse=True)
def ordinary_defender_rule(monkeypatch):
    """Pin these legacy chapter-1/2 fixtures to the non-free defender rule.

    Chapters 1/2 are guard-free in production; the same defender-floor logic
    remains live in chapters 4-8 and 10-12, so these historical regression
    fixtures pin the non-free policy while test_hanjuku_early_guard_free covers
    the production early-chapter floor.
    """
    monkeypatch.setattr(chart, 'GUARD_FREE_CHAPTERS', frozenset({9}))


def _ch1_boss_ready_mem(*, garrison=None, garrison_partial=None):
    owned = [c for c in chart.castles(1) if not chart.is_boss_castle(c)]
    mem = {
        'chapter': 1,
        'month': '16-4',
        'tick': 66000,
        'captured': list(owned),
        'lost': [],
        'orders': {},
        'world': {
            'sorties': {},
            'garrison': garrison if garrison is not None else {
                'カストーラ': ['デュオニソス'],
                'キカンドン': [],
                'ゴーメン': ['ヴィーナス'],
                'ジョンリギ': ['チコリ'],
                'スペンソニア': ['ソーピニヨン'],
                'ナキューメラ': ['ゼウス'],
            },
            'garrison_partial': garrison_partial or {},
        },
        'house_eggs': {},
        'general_location_unknown': [],
        '_records': [],
    }
    return mem


def test_boss_wave_pick_uses_garrison_partial_roster():
    mem = _ch1_boss_ready_mem(
        garrison={
            'アルマムーン': ['どうし'],
            'カストーラ': ['デュオニソス'],
            'キカンドン': [],
            'ゴーメン': ['ヴィーナス'],
            'ジョンリギ': ['チコリ'],
            'ナキューメラ': ['ゼウス'],
        },
        garrison_partial={'スペンソニア': ['ソーピニヨン', 'シナモン']},
    )
    waves = [o for o in replan.interim_candidates(mem).values()
             if o.get('target') == chart.boss_castle(1)]
    assert waves, 'garrison_partial に 2 名以上いる城からボス波が生成されるべき'
    assert waves[0]['source'] == 'スペンソニア'
    assert waves[0]['general'] in {'ソーピニヨン', 'シナモン'}


def test_redirect_blocked_sources_never_falls_back_to_a_blocked_boss_source():
    owned = [c for c in chart.castles(1) if not chart.is_boss_castle(c)]
    step = 'A:live:Mboss1'
    mem = {
        'chapter': 1,
        'month': '21-2',
        'tick': 85709,
        'captured': list(owned),
        'lost': [],
        'orders': {step: 'pending'},
        'chart_plan': {
            'orders': [
                {
                    'step': step,
                    'purpose': 'attack',
                    'general': 'シナモン',
                    'source': 'アルマムーン',
                    'target': chart.boss_castle(1),
                    'cards': [],
                    'after': None,
                },
            ],
        },
        'source_override': {step: 'スペンソニア'},
        'world': {
            'sorties': {},
            'garrison': {
                'カストーラ': ['デュオニソス'],
                'キカンドン': [],
                'ゴーメン': ['ヴィーナス'],
                'ジョンリギ': ['チコリ'],
                'スペンソニア': ['ソーピニヨン'],
                'ナキューメラ': ['ゼウス'],
            },
            'garrison_partial': {'アルマムーン': ['どうし', 'セルリアク', 'シナモン']},
        },
        'house_eggs': {},
        'general_location_unknown': [],
        '_records': [],
    }
    picked = orders.next_order(mem)
    # owner 2026-12-06: the baked source アルマムーン is a measured blocked boss
    # source, so the override must NOT fall back to it even while スペンソニア
    # is understaffed — the order waits for the relay reinforcement instead.
    assert (_plan_region(mem).get('source_override') or {}).get(step) == 'スペンソニア'
    assert picked is None


def test_boss_wave_pick_still_falls_back_to_unread_probe_when_partial_has_single_general():
    mem = _ch1_boss_ready_mem(
        garrison={
            'カストーラ': ['デュオニソス'],
            'キカンドン': [],
            'ゴーメン': None,
            'ジョンリギ': ['チコリ'],
            'スペンソニア': ['ソーピニヨン'],
            'ナキューメラ': ['ゼウス'],
        },
        garrison_partial={'アルマムーン': ['どうし']},
    )
    waves = [o for o in replan.interim_candidates(mem).values()
             if o.get('target') == chart.boss_castle(1)]
    probes = [o for o in waves if o.get('source_probe')]
    assert len(probes) == 1
    assert probes[0]['source'] == 'ゴーメン'
    assert probes[0]['general'] == replan.MOVE_ANY_GENERAL


def test_redirect_blocked_sources_skips_move_and_clears_stale_blocker_override():
    owned = [c for c in chart.castles(1) if not chart.is_boss_castle(c)]
    step_move = 'A:testmove:M1'
    step_move_other = 'A:testmove:M2'
    blocker_sp = chart.march_blocker(1, 'アルマムーン', 'スペンソニア', set(owned))
    blocker_go = chart.march_blocker(1, 'アルマムーン', 'ゴーメン', set(owned))
    assert blocker_sp is not None
    assert blocker_go is not None
    mem = {
        'chapter': 1,
        'month': '16-4',
        'tick': 66000,
        'captured': list(owned),
        'lost': [],
        'orders': {step_move: 'pending', step_move_other: 'pending'},
        'chart_plan': {
            'orders': [
                {
                    'step': step_move,
                    'purpose': 'move',
                    'general': 'シナモン',
                    'source': 'アルマムーン',
                    'target': 'スペンソニア',
                    'cards': [],
                    'after': None,
                },
                {
                    'step': step_move_other,
                    'purpose': 'move',
                    'general': 'セルリアク',
                    'source': 'アルマムーン',
                    'target': 'ゴーメン',
                    'cards': [],
                    'after': None,
                },
            ],
        },
        'source_override': {step_move: blocker_sp},
        'world': {
            'sorties': {},
            'garrison': {
                'カストーラ': ['デュオニソス'],
                'キカンドン': [],
                'ゴーメン': ['ヴィーナス'],
                'ジョンリギ': ['チコリ'],
                'スペンソニア': ['ソーピニヨン'],
                'ナキューメラ': ['ゼウス'],
            },
            'garrison_partial': {'アルマムーン': ['どうし', 'セルリアク', 'シナモン']},
        },
        'house_eggs': {},
        'general_location_unknown': [],
        '_records': [],
    }
    picked = orders.next_order(mem)
    overrides = _plan_region(mem).get('source_override') or {}
    assert step_move not in overrides
    assert step_move_other not in overrides
    # owner 2026-12-06: アルマムーン→スペンソニア is a measured impossible leg,
    # so that move order can never become ready; the legal ゴーメン move goes.
    assert picked is not None
    assert picked['step'] == step_move_other


def test_redirect_blocked_sources_still_redirects_non_move_attack():
    mem = {
        'chapter': 5,
        'month': '39-9',
        'tick': 1000,
        'captured': ['アルマムーン', 'オトラント', 'テラビル'],
        'lost': [],
        'orders': {'A:x:Atk1': 'pending'},
        'launched_orders': {
            'A:x:Atk1': {
                'step': 'A:x:Atk1',
                'purpose': 'attack',
                'source': 'アルマムーン',
                'target': 'クロチェット',
                'general': 'エピィ',
                'cards': [],
                'after': None,
            },
        },
        'garrison': {
            'アルマムーン': ['どうし', 'ミュスカデ'],
            'オトラント': ['グレナデン'],
            'テラビル': ['ラビオリ'],
        },
        'sorties': {},
        '_records': [],
        'house_eggs': {},
        'general_location_unknown': [],
    }
    orders.next_order(mem)
    assert _plan_region(mem)['source_override']['A:x:Atk1'] == 'オトラント'


def test_next_order_clears_stale_companion_override_when_boss_wave_actor_at_partial_source():
    owned = [c for c in chart.castles(1) if not chart.is_boss_castle(c)]
    step = 'A:live:Mda3882'
    mem = {
        'chapter': 1,
        'month': '19-5',
        'tick': 77664,
        'captured': list(owned),
        'lost': [],
        'orders': {step: 'pending'},
        'chart_plan': {
            'orders': [
                {
                    'step': step,
                    'purpose': 'attack',
                    'general': 'シナモン',
                    'source': 'スペンソニア',
                    'target': chart.boss_castle(1),
                    'cards': [],
                    'after': None,
                },
            ],
        },
        'source_override': {step: 'カストーラ'},
        'world': {
            'sorties': {},
            'garrison': {
                'カストーラ': ['デュオニソス'],
                'キカンドン': [],
                'ゴーメン': ['ヴィーナス'],
                'ジョンリギ': ['チコリ'],
                # スペンソニア has only a partial read below: a full read here
                # would replace it and the actor-at-baked-source case is lost.
                'ナキューメラ': ['ゼウス'],
            },
            # owner 2026-12-06: アルマムーン is a blocked boss source in chapter
            # 1, so the actor-at-baked-source case is exercised at スペンソニア,
            # the one castle with a measured boss leg.
            'garrison_partial': {'スペンソニア': ['どうし', 'セルリアク', 'シナモン']},
        },
        'house_eggs': {},
        'general_location_unknown': [],
        '_records': [],
    }
    picked = orders.next_order(mem)
    assert step not in (_plan_region(mem).get('source_override') or {})
    assert not any(r.get('decision') == 'boss_companion_source' for r in mem['_records'])
    assert picked is not None
    assert picked['step'] == step
    assert orders._source(picked, mem) == 'スペンソニア'


def test_boss_companion_source_skips_one_general_castle_and_uses_partial_source():
    boss = next(o for o in chart.all_orders(1) if o['target'] == chart.boss_castle(1))
    owned = [c for c in chart.castles(1) if not chart.is_boss_castle(c)]
    mem = {
        'chapter': 1,
        'month': '19-5',
        'tick': 77664,
        'captured': list(owned),
        'lost': [],
        'orders': {boss['step']: 'pending'},
        # owner 2026-12-06: アルマムーン is a blocked boss source in chapter 1,
        # so the partial-roster companion case lives at ゴーメン instead.
        'source_override': {boss['step']: 'ゴーメン'},
        'world': {
            'sorties': {},
            'garrison': {
                'カストーラ': ['デュオニソス'],
                'キカンドン': [],
                'ゴーメン': ['ヴィーナス'],
                'ジョンリギ': ['チコリ'],
                'スペンソニア': ['ソーピニヨン'],
                'ナキューメラ': ['ゼウス'],
            },
            'garrison_partial': {'ゴーメン': ['どうし', 'セルリアク', 'シナモン']},
        },
        'house_eggs': {},
        'general_location_unknown': [],
        '_records': [],
    }
    assert orders._boss_companion_source(boss, mem) == 'ゴーメン'
    mem['world']['garrison_partial'] = {}
    mem['world']['garrison']['ゴーメン'] = []
    assert orders._boss_companion_source(boss, mem) is None
    # A companion measured only at a blocked source is never used.
    mem['world']['garrison_partial'] = {'アルマムーン': ['どうし', 'セルリアク', 'シナモン']}
    assert orders._boss_companion_source(boss, mem) is None
