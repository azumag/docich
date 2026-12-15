"""An adopted plan with no startable order must not stop the fallback sortie.

g1107 (2026-11-03 07:24-07:33Z, chapter 5, month 44-6..44-7): a worker plan was
adopted under request id `d2bca0d0`. None of its four pending orders could
start, so `next_order` answered None and `map_step` idled on the field. The
mechanical fallback never ran: `_mechanical_chart` returned as soon as the
stored plan's request id matched the current situation, even though
`_plan_pending` had just reported that no order of that plan can run. Nine
generals stayed in the home castle, two castles stayed lost and the month
advanced without a single sortie.

When the adopted plan has no startable orders, the mechanical path (the
production default) must generate and adopt a complete replacement plan from
the current situation. An interim hold is only valid when no safe candidates
can be constructed.

The conftest enables the speedrun chart for the whole suite, so these tests
disable it explicitly: the defect is in the mechanical path production uses.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich import hanjuku_chart as chart
from docich import hanjuku_chart_adjust as chart_adjust
from docich.hanjuku.strategy import replan
from docich.hanjuku.state.regions import world as _world, plan as _plan_region


HOME = 'アルマムーン'
IDLE = ['ゼウス', 'ココット', 'ヴィーナス', 'どうし']


@pytest.fixture(autouse=True)
def mechanical_path(monkeypatch):
    """Run the path production uses: no speedrun chart (conftest enables it)."""
    monkeypatch.delenv('DOCICH_HANJUKU_SPEEDRUN_CHART', raising=False)
    assert not chart_adjust.chart.speedrun_enabled(1)


@pytest.fixture(autouse=True)
def ordinary_defender_rule(monkeypatch):
    """Pin these legacy chapter-1/2 fixtures to the non-free defender rule.

    Chapters 1/2 are guard-free in production; the same defender-floor logic
    remains live in chapters 3-8 and 10-12, so these historical regression
    fixtures pin the non-free policy while test_hanjuku_early_guard_free covers
    the production early-chapter floor.
    """
    monkeypatch.setattr(chart, 'GUARD_FREE_CHAPTERS', frozenset({9}))


def memory(**overrides):
    mem = {
        'chapter': 1, 'tick': 1000, 'month': '1-5', '_records': [],
        'captured': ['キカンドン', 'ナキューメラ', 'カストーラ'],
        'lost': ['ジョンリギ'],
        'garrison': {HOME: list(IDLE)},
        'orders': {},
        'card_stock': {'イッテツーン': 3},
    }
    mem.update(overrides)
    return mem


def adopt(mem, *, after, source=HOME, general='ゼウス', target='ゴーメン'):
    """Adopt one plan order for exactly this situation, as a worker answer."""
    rid = chart_adjust.request_id(mem)
    step = chart_adjust.execution_step(rid, 'Mblocked')
    _plan_region(mem)['chart_plan'] = {
        'request_id': rid, 'source': 'jev',
        'orders': [{'step': step, 'general': general, 'source': source, 'target': target,
                    'cards': [], 'after': after, 'note': 'adopted'}],
    }
    _plan_region(mem).setdefault('orders', {})[step] = 'pending'
    return step


def interim(mem):
    return (mem.get('chart_adjust') or {}).get('interim_order')


def test_a_blocked_adopted_plan_is_replaced_by_full_mechanical_chart():
    mem = memory()
    step = adopt(mem, after=['captured', 'ゴーメン'])      # ゴーメン is not ours
    assert replan._plan_pending(mem) is False
    expected = replan.interim_candidates(mem)
    assert len(expected) > 1, 'must test full-plan generation, not a single fallback'

    replan._off_chart(mem)

    plan = _plan_region(mem)['chart_plan']
    assert plan['source'] == 'mechanical', plan
    assert len(plan['orders']) == len(expected), plan
    assert step not in [o['step'] for o in plan['orders']]
    assert any(o['purpose'] == 'retake' and o['target'] == 'ジョンリギ'
               and o['source'] == HOME for o in plan['orders']), plan
    assert interim(mem) is None
    assert [r for r in mem['_records'] if r['decision'] == 'chart_adjust_applied'
            and r.get('source') == 'mechanical']


def test_an_exhausted_adopted_plan_regenerates_only_after_it_becomes_unstartable():
    mem = memory()
    step = adopt(mem, after=None)
    assert replan._plan_pending(mem) is True
    replan._off_chart(mem)
    assert _plan_region(mem)['chart_plan']['source'] == 'jev'
    assert interim(mem) is None

    # The source castle was vacated, while the army is available elsewhere.
    # A stale actor name alone is not enough to invalidate _plan_pending.
    _world(mem)['garrison'][HOME] = []
    _world(mem)['garrison']['カストーラ'] = list(IDLE)
    assert replan._plan_pending(mem) is False
    replan._off_chart(mem)
    assert _plan_region(mem)['chart_plan']['source'] == 'mechanical'
    assert step not in [o['step'] for o in _plan_region(mem)['chart_plan']['orders']]
    assert interim(mem) is None


def test_a_chart_with_no_safe_candidates_records_hold_instead_of_fake_orders():
    # Every owned castle has a measured empty roster. Leaving the other
    # castles absent from garrison means "unread", not "empty", and correctly
    # creates source-probe candidates instead of a hold.
    mem = memory(garrison={c: [] for c in
                          (HOME, 'キカンドン', 'ナキューメラ', 'カストーラ')})
    adopt(mem, after=['captured', 'ゴーメン'])
    assert not replan.interim_candidates(mem)

    replan._off_chart(mem)

    assert _plan_region(mem)['chart_plan']['source'] == 'jev'  # no replacement to adopt yet
    assert interim(mem) is None
    assert any(r['decision'] == 'chart_interim_hold' for r in mem['_records'])


def test_a_startable_adopted_plan_still_suppresses_the_interim_sortie():
    mem = memory()
    step = adopt(mem, after=None)
    assert replan._plan_pending(mem) is True
    replan._off_chart(mem)
    assert interim(mem) is None
    assert _plan_region(mem)['orders'][step] == 'pending'


def test_spare_generals_form_a_wave_on_the_first_target():
    """Owner 2026-11-04: 人数に余裕があれば一つの城へ波状攻撃.

    Four generals in the home castle and no other target: the first attack
    keeps one defender and the remaining spares join the same castle in
    successive sorties instead of one general per castle.
    """
    from docich import hanjuku_chart as chart
    castles = list(chart.castles(1))
    home = chart.home_castle(1)
    target = next(c for c in castles if c != home and not chart.is_boss_castle(c))
    # Owner 2026-11-17: the hero alone satisfies the guard, so the home
    # castle's spare joins the wave too (four spares -> four sorties).
    other = next(c for c in castles if c not in (home, target))
    mem = memory(captured=[c for c in castles if c != target], lost=[],
                 garrison={home: ['ゼウス', 'どうし'],
                           other: ['ココット', 'ヴィーナス', 'トレビス', 'ビーツ']})
    candidates = replan.interim_candidates(mem)
    attacks = [o for o in candidates.values() if o['target'] == target]
    assert len(attacks) == 4, candidates
    assert len({o['general'] for o in attacks}) == 4
    assert {o['general'] for o in attacks} <= (
        set(_world(mem)['garrison'][other]) | set(_world(mem)['garrison'][home]) - {'どうし'})
    assert {o['purpose'] for o in attacks} == {'attack'}


def test_two_generals_leave_a_defender_and_the_home_spare_joins():
    from docich import hanjuku_chart as chart
    castles = list(chart.castles(1))
    home = chart.home_castle(1)
    target = next(c for c in castles if c != home and not chart.is_boss_castle(c))
    other = next(c for c in castles if c not in (home, target))
    mem = memory(captured=[c for c in castles if c != target], lost=[],
                 garrison={home: ['ゼウス', 'どうし'],
                           other: ['ココット', 'ヴィーナス']})
    candidates = replan.interim_candidates(mem)
    attacks = [o for o in candidates.values() if o['target'] == target]
    # One spare from `other` (defender kept) plus ゼウス leaving the hero alone
    # at home (Owner 2026-11-17: the hero alone satisfies the guard).
    assert len(attacks) == 2, candidates


def test_an_exhausted_mechanical_plan_is_rebuilt_with_new_sorties():
    """Owner 2026-11-04: 計画が尽きたら月の終わりを待たず新計画を作る."""
    mem = memory()
    rid = chart_adjust.request_id(mem)
    step = 'Mdeadbeef'
    _plan_region(mem)['chart_plan'] = {
        'schema': chart_adjust.SCHEMA, 'chapter': 1, 'request_id': rid,
        'source': 'mechanical',
        'orders': [{'step': step, 'general': 'ゼウス', 'source': HOME,
                    'target': 'ゴーメン', 'cards': [], 'after': None, 'note': ''}],
    }
    _plan_region(mem)['orders'] = {step: 'launched'}
    mem['sorties'] = {step: {'source': HOME, 'target': 'ゴーメン', 'general': 'ゼウス',
                             'status': 'en_route', 'tick': mem['tick'] - 10}}
    replan._off_chart(mem)
    plan = _plan_region(mem).get('chart_plan') or {}
    assert plan.get('source') == 'mechanical', plan
    targets = [o['target'] for o in plan.get('orders') or []]
    assert targets, plan
    # The in-flight target stays offered while fewer than the wave cap are
    # marching (owner 2026-11-28: 波状出撃), alongside the remaining work.
    assert 'ジョンリギ' in targets, plan
    assert 'ゴーメン' in targets, plan


def test_a_settled_interim_step_is_skipped_for_the_next_candidate():
    """g1190 ch1v4: the top interim candidate's step stayed 'failed' and
    ``chart_interim_order`` re-issued it on every rebuild while the month saw
    no departure. The slot must advance to the next live candidate instead of
    re-issuing a settled step forever."""
    mem = memory()
    state = mem.setdefault('chart_adjust', {})
    rid = chart_adjust.request_id(mem)

    replan._mechanical_interim(mem, state, rid, 'digest-a')
    first = interim(mem)
    assert first is not None
    first_step = first['step']

    # The issued sortie settled as failed (cancel, lost battle, dead general).
    _plan_region(mem).setdefault('orders', {})[first_step] = 'failed'

    replan._mechanical_interim(mem, state, rid, 'digest-a')
    second = interim(mem)
    assert second is not None
    assert second['step'] != first_step
    assert _plan_region(mem)['orders'][first_step] == 'failed'


def test_all_settled_interim_steps_hold_once_without_reissue():
    mem = memory(garrison={HOME: ['ゼウス']})
    state = mem.setdefault('chart_adjust', {})
    rid = chart_adjust.request_id(mem)

    # Settle every candidate the slot can pick: each call issues the next
    # live step and we fail it until nothing live remains.
    candidates = replan.interim_candidates(mem)
    assert candidates
    for _ in range(len(candidates) + 1):
        current = interim(mem)
        if current is not None:
            _plan_region(mem).setdefault('orders', {})[current['step']] = 'failed'
        replan._mechanical_interim(mem, state, rid, 'digest-a')

    # Every issued step is settled and the hold is recorded once per digest.
    issued = [r for r in mem['_records'] if r['decision'] == 'chart_interim_order']
    assert len(issued) <= len(candidates)
    assert all(_plan_region(mem)['orders'].get(r['chart_step']) == 'failed'
               for r in issued)
    holds = [r for r in mem['_records'] if r['decision'] == 'chart_interim_hold'
             and r.get('jev_status') == 'all_settled']
    assert len(holds) == 1
    replan._mechanical_interim(mem, state, rid, 'digest-a')
    holds = [r for r in mem['_records'] if r['decision'] == 'chart_interim_hold'
             and r.get('jev_status') == 'all_settled']
    assert len(holds) == 1


def test_a_multi_defender_castle_gets_more_than_four_wave_sorties():
    """しまばら kept producing successor defenders (g1163 2026-11-10 08-10).

    ながはま held eight spares; four wave sorties were not enough to clear a
    castle that answers each defeat with the next defender.
    """
    from docich.hanjuku.strategy import replan

    assert replan.INTERIM_WAVE_LIMIT >= 6


def attack_order(mem):
    candidates = replan.interim_candidates(mem)
    return list(dict.fromkeys(o['target'] for o in candidates.values()
                              if o.get('purpose') == 'attack'))


def mostly_captured_memory(chapter, remaining):
    from docich import hanjuku_chart as chart
    castles = list(chart.castles(chapter))
    home = chart.home_castle(chapter)
    captured = [c for c in castles if c not in remaining and c != home
                and not chart.is_boss_castle(c)]
    generals = [f'g{i:02d}' for i in range(30)]
    return memory(chapter=chapter, captured=captured, lost=[],
                  garrison={home: generals}, soldiers_seen=50)


def test_chapter_one_interim_puts_initial_weak_castles_before_spensonia():
    remaining = {'キカンドン', 'ナキューメラ', 'ジョンリギ', 'スペンソニア'}
    mem = mostly_captured_memory(1, remaining)

    targets = attack_order(mem)

    strong = targets.index('スペンソニア')
    assert strong >= 0
    assert max(targets.index(c) for c in
               ('キカンドン', 'ナキューメラ', 'ジョンリギ')) < strong


def test_chapter_two_interim_puts_initial_weak_castles_before_auspasia():
    remaining = {'フーリック', 'ハドリバーグ', 'アウスパジア'}
    mem = mostly_captured_memory(2, remaining)

    targets = attack_order(mem)

    strong = targets.index('アウスパジア')
    assert strong >= 0
    assert max(targets.index(c) for c in ('フーリック', 'ハドリバーグ')) < strong
