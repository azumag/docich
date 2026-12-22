"""Chapter 12: the boss waves leave from a castle near the boss, hero first.

Owner 2026-11-24: アルマムーン から直接ボスを目指すと障害物に当たってキャンプに
なる。まずボス近くの城へ主人公を移動し、他の将軍も追従させてから出撃する。
Owner 2026-12-11: 全城獲得後の拠点は ディランダ ではなく ヘリオポリス。
Owner 2026-12-11: 主人公は本城から直行 (ブラックランド を経由しない)。
The staging castle is the chart's boss order source (12-B1) and the path is
``STAGING_PATHS`` (home -> staging castle, one hop); the state machine lives in
``strategy/routes`` and is bounded (lost castle / repeated reverts / no
progress -> abandoned and the old behaviour returns).
"""
import json

import pytest

from docich import hanjuku_chart as chart
from docich.hanjuku.flows import post_month_status
from docich.hanjuku.state.regions import world as _world
from docich.hanjuku.strategy import orders, replan, routes

HERO = chart.HERO
NORMAL = [c for c in chart.castles(12) if not chart.is_boss_castle(c)]
HOME = chart.home_castle(12)
STAGE = 'ヘリオポリス'
PATH = (HOME, STAGE)


def memory(**garrison):
    roster = {c: [f'g{i}'] for i, c in enumerate(NORMAL)}
    roster.update({HOME: [HERO, 'A', 'B', 'C', 'D'], 'ブラックランド': ['チコリ'],
                   STAGE: ['ペコリーノ'], 'ディランダ': ['D1']})
    roster.update(garrison)
    mem = {'chapter': 12, 'tick': 1000, 'month': '50-11', 'gold': 500, '_records': [],
           'orders': {}, 'world': {'sorties': {}}, 'captured': list(NORMAL),
           'garrison': roster, 'hero_post': {'castle': HOME, 'tick': 900}}
    return json.loads(json.dumps(mem))


def plan(mem):
    return replan.interim_candidates(mem, allow_sole=False)


def boss_attacks(mem):
    return [c for c in plan(mem).values()
            if chart.is_boss_castle(c.get('target')) and c.get('purpose') == 'attack']


def decisions(mem):
    return [r['decision'] for r in mem['_records']]


def test_the_staging_is_derived_from_the_chart_and_only_for_chapter_12():
    spec = chart.boss_staging(12)
    assert spec == {'castle': STAGE, 'path': PATH}
    assert spec['path'][0] == HOME
    assert 'ディランダ' not in spec['path']        # owner 2026-12-11
    assert 'ブラックランド' not in spec['path']    # owner 2026-12-11: 本城から直行
    boss = next(o for o in chart.measured_orders(12) if o['step'] == '12-B1')
    assert spec['path'][-1] == boss['source']
    assert chart.boss_staging(9) is None
    assert chart.boss_staging(11) is None


def test_the_mechanical_boss_order_leaves_from_the_staging_castle():
    # The staging and the mechanical boss plan both read 12-B1. If they named
    # different castles, a ready staging would block that boss order forever.
    mem = {'chapter': 12, 'captured': [c for c in NORMAL if c != HOME], 'tick': 1000,
           '_records': [], 'plan': {'orders': {}},
           'world': {'garrison': {}, 'garrison_tick': {}, 'sorties': {}}}
    assert replan._mechanical_boss_plan(mem, 'rid') is True
    boss = [o for o in mem['plan']['chart_plan']['orders'] if chart.is_boss_castle(o['target'])]
    assert boss and {o['source'] for o in boss} == {chart.boss_staging(12)['castle']}


def test_the_hero_leads_the_march_to_the_staging_castle_and_no_boss_wave_leaves():
    mem = plan_mem = memory()
    candidates = plan(plan_mem)
    assert routes.staging_phase(mem) == 'gathering'
    assert boss_attacks(mem) == []
    hero = [c for c in candidates.values() if c.get('general') == HERO]
    assert len(hero) == 1
    assert (hero[0]['source'], hero[0]['target']) == (HOME, 'ヘリオポリス')
    assert hero[0]['purpose'] == 'move' and hero[0]['hero_hub_move'] is True
    assert hero[0]['stage_first'] is True
    followers = [c for c in candidates.values()
                 if c.get('purpose') == 'move' and c.get('general') != HERO
                 and (c['source'], c['target']) == (HOME, 'ヘリオポリス')]
    assert followers            # the other generals follow along the same way
    assert 'boss_staging_started' in decisions(mem)


def test_a_measured_spawned_boss_keeps_parallel_waves_after_a_side_castle_loss(monkeypatch):
    """docich#6698: the boss castle does not close again when a side castle is retaken.

    g1635 ch12 26-7 measured the boss skull, then lost アファニア while the
    staging army was still gathering. The mechanical planner dropped every
    boss wave and spent the next hour on retakes/followers. Once the spawn
    condition was reached, the retake must run in parallel with the boss wave,
    not switch the objective back off.
    """
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    mem = memory()
    plan(mem)                       # the all-captured spawn condition is latched
    mem = json.loads(json.dumps(mem))
    _world(mem)['garrison'][HOME] = ['A', 'B', 'C', 'D']
    _world(mem)['garrison'][STAGE] = [HERO, 'ペコリーノ', 'E', 'F', 'G']
    _world(mem).setdefault('garrison_tick', {})[STAGE] = 1150
    mem['hero_post'] = {'castle': STAGE, 'tick': 1100}
    mem['tick'] = 1200
    assert boss_attacks(mem)        # ready before the loss

    mem['captured'] = [c for c in mem['captured'] if c != 'アファニア']
    mem['lost'] = ['アファニア']
    candidates = plan(mem)
    attacks = [c for c in candidates.values()
               if chart.is_boss_castle(c.get('target')) and c.get('purpose') == 'attack']
    assert attacks and {a['source'] for a in attacks} == {STAGE}
    assert any(c.get('target') == 'アファニア' and c.get('purpose') == 'retake'
               for c in candidates.values())


def test_a_hotloaded_measured_boss_cell_restores_the_spawn_latch_after_a_loss(monkeypatch):
    """A pre-fix policy may only carry the measured skull, not the new latch."""
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    mem = memory()
    mem['captured'] = [c for c in mem['captured'] if c != 'アファニア']
    mem['lost'] = ['アファニア']
    mem['boss_cell'] = {'chapter': 12, 'cell': [498, 253], 'tick': 900}
    _world(mem)['garrison'][HOME] = ['A', 'B', 'C', 'D']
    _world(mem)['garrison'][STAGE] = [HERO, 'ペコリーノ', 'E', 'F']
    _world(mem).setdefault('garrison_tick', {})[STAGE] = 1150
    mem['hero_post'] = {'castle': STAGE, 'tick': 1100}
    mem['tick'] = 1200

    assert orders._spawned_boss_open(mem) is True
    assert boss_attacks(mem)


def test_the_spawn_latch_does_not_open_before_every_normal_castle_is_taken(monkeypatch):
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    mem = memory()
    missing = 'アファニア'
    mem['captured'] = [c for c in mem['captured'] if c != missing]
    mem.pop('boss_cell', None)

    assert orders._spawned_boss_open(mem) is False
    assert boss_attacks(mem) == []


def test_the_candidate_gap_during_staging_is_preparation_not_a_filter_failure(monkeypatch):
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    mem = memory()
    candidates = plan(mem)

    replan._note_boss_candidate_gap(mem, candidates)

    gaps = [r for r in mem['_records'] if r['decision'] == 'boss_candidate_gap']
    assert gaps
    assert gaps[-1]['observed_metric']['kind'] == 'staging_gathering'


def test_missing_boss_orders_do_not_force_a_replan_while_staging_is_gathering(monkeypatch):
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)
    mem = memory()
    plan(mem)                       # arms the gathering phase

    assert routes.staging_phase(mem) == 'gathering'
    assert orders.boss_only_phase(mem) is not None
    assert replan._boss_no_start_replan_due(mem) is False
    assert 'boss_no_start_replan' not in decisions(mem)

    orders._record_boss_order_no_start(mem, {})
    rows = [r for r in mem['_records'] if r['decision'] == 'boss_order_no_start']
    assert rows
    assert rows[-1]['observed_metric']['kind'] == 'staging_gathering'
    assert '候補生成失敗' not in rows[-1]['reason']


def test_the_home_castle_boss_order_is_not_ready_while_the_hero_is_on_the_way():
    mem = memory()
    plan(mem)
    order = {'step': 'X', 'general': 'A', 'source': HOME, 'target': 'ボス', 'purpose': 'attack'}
    assert routes.staging_blocks(mem, order, HOME) is True
    assert orders._ready(order, mem) is False
    # a march between our castles is never held by the staging
    move = {'step': 'Y', 'general': 'A', 'source': HOME, 'target': STAGE, 'purpose': 'move'}
    assert routes.staging_blocks(mem, move, HOME) is False


def test_the_hero_in_the_staging_roster_opens_the_boss_waves_from_that_castle_only():
    mem = memory()
    plan(mem)
    mem = json.loads(json.dumps(mem))       # the book survives a JSON round trip
    _world(mem)['garrison'][STAGE] = [HERO, 'ペコリーノ', 'E', 'F']
    _world(mem).setdefault('garrison_tick', {})[STAGE] = 1150
    mem['hero_post'] = {'castle': STAGE, 'tick': 1100}
    mem['tick'] = 1200
    attacks = boss_attacks(mem)
    assert routes.staging_phase(mem) == 'ready'
    assert attacks and {a['source'] for a in attacks} == {STAGE}
    assert HERO not in {a['general'] for a in attacks}
    assert 'boss_staging_ready' in decisions(mem)
    order = {'step': 'X', 'general': 'A', 'source': HOME, 'target': 'ボス', 'purpose': 'attack'}
    assert routes.staging_blocks(mem, order, HOME) is True
    assert routes.staging_blocks(mem, order, STAGE) is False


def test_a_lost_staging_castle_abandons_the_staging_and_the_old_behaviour_returns():
    mem = memory()
    plan(mem)
    mem['captured'] = [c for c in mem['captured'] if c != STAGE]
    mem['tick'] = 1300
    assert routes.staging_update(mem) == 'abandoned'
    assert routes.staging_phase(mem) is None
    assert decisions(mem)[-1] == 'boss_staging_abandoned'
    order = {'step': 'X', 'general': 'A', 'source': HOME, 'target': 'ボス', 'purpose': 'attack'}
    assert routes.staging_blocks(mem, order, HOME) is False
    # an abandoned staging never re-arms within the chapter
    mem['captured'] = list(NORMAL)
    assert routes.staging_arm(mem) == 'abandoned'
    assert routes.staging_phase(mem) is None


def test_losing_blackland_leaves_the_staging_gathering():
    # owner 2026-12-11: ブラックランド is not on the hero's way any more
    mem = memory()
    plan(mem)
    mem['captured'] = [c for c in mem['captured'] if c != 'ブラックランド']
    mem['tick'] = 1300
    assert routes.staging_update(mem) == 'gathering'
    assert routes.staging_phase(mem) == 'gathering'
    assert 'boss_staging_abandoned' not in decisions(mem)


def test_a_staging_that_never_progresses_is_abandoned_after_the_bound():
    mem = memory()
    plan(mem)
    mem['tick'] = 1000 + routes.STAGING_MAX_TICKS + 1
    assert routes.staging_update(mem) == 'abandoned'
    assert routes.staging_phase(mem) is None
    assert 'boss_staging_abandoned' in decisions(mem)


def test_the_hero_never_leaves_a_relay_castle_alone():
    mem = memory(**{HOME: [HERO]})
    candidates = plan(mem)
    assert [c for c in candidates.values() if c.get('general') == HERO] == []


def test_the_hero_arriving_in_the_staging_roster_counts_as_progress():
    mem = memory()
    plan(mem)
    mem['tick'] = 1000 + routes.STAGING_MAX_TICKS - 100
    # The march is booked where the game books it: the destination's list holds
    # him and the home list no longer does. A status post alone is dropped when
    # that castle's list does not show him (e2e 2026-11-25), so the roster moves
    # with the post here.
    roster = _world(mem)['garrison']
    roster[HOME] = ['A', 'B', 'C', 'D']
    roster[STAGE] = ['ペコリーノ', HERO]
    _world(mem).setdefault('garrison_tick', {})[STAGE] = mem['tick']
    mem['hero_post'] = {'castle': STAGE, 'tick': mem['tick']}
    assert routes.staging_update(mem) == 'ready'
    mem['tick'] += routes.STAGING_MAX_TICKS - 100      # still inside the window since the arrival
    assert routes.staging_update(mem) == 'ready'
    mem['tick'] += 200                                  # the hero is there: no window any more
    assert routes.staging_update(mem) == 'ready'
    mem['tick'] += routes.STAGING_MAX_TOTAL
    assert routes.staging_update(mem) == 'ready'


def test_the_staging_has_a_hard_cap_from_its_start():
    mem = memory()
    plan(mem)
    mem['tick'] = 1000 + routes.STAGING_MAX_TOTAL + 1
    mem['hero_post'] = {'castle': 'ヘリオポリス', 'tick': mem['tick']}   # fresh progress claimed
    assert routes.staging_update(mem) == 'abandoned'


def test_a_booked_arrival_beats_a_stale_status_post_and_readies_the_staging():
    # e2e 2026-11-25: the arrival was booked in the destination's list while
    # hero_post still said アルマムーン, so the march was never seen as done.
    mem = memory(**{HOME: ['A', 'B', 'C'], STAGE: ['ペコリーノ', HERO, 'F']})
    mem['world'] = {'sorties': {}, 'garrison_tick': {STAGE: 100}}
    mem['hero_post'] = {'castle': HOME, 'tick': 900}
    mem = json.loads(json.dumps(mem))
    assert routes.hero_castle(mem, PATH) == STAGE
    candidates = plan(mem)
    assert routes.staging_phase(mem) == 'ready'
    assert [c for c in candidates.values() if c.get('general') == HERO] == []


def ready_memory():
    mem = memory(**{HOME: ['A', 'B', 'C'], STAGE: [HERO, 'ペコリーノ', 'E', 'F']})
    _world(mem).setdefault('garrison_tick', {})[STAGE] = 950
    mem['hero_post'] = {'castle': STAGE, 'tick': 950}
    assert boss_attacks(mem)
    assert routes.staging_phase(mem) == 'ready'
    return mem


def test_a_recruiting_month_that_unreads_the_staging_roster_keeps_the_boss_waves():
    # g1754 2026-12-22 15-10: the recruit joined the hero's castle, so
    # flows/month dropped its list; the staging fell back to gathering and all
    # eight planned boss waves disappeared from the next plan.
    mem = ready_memory()
    for month in range(routes.STAGING_MAX_REVERTS + 2):
        roster = _world(mem)['garrison'].pop(STAGE)
        mem['tick'] += 200
        attacks = boss_attacks(mem)
        assert routes.staging_phase(mem) == 'ready', month
        assert attacks and {a['source'] for a in attacks} == {STAGE}
        # the unread castle is opened once to read who can go
        assert attacks[0].get('source_probe') is True
        _world(mem)['garrison'][STAGE] = roster
        mem['tick'] += 200
        assert routes.staging_update(mem) == 'ready'
    assert mem['boss_staging']['reverts'] == 0
    assert 'boss_staging_abandoned' not in decisions(mem)


def test_a_named_boss_wave_stays_ready_while_the_staging_roster_is_unread():
    mem = ready_memory()
    _world(mem)['garrison'].pop(STAGE)
    mem['tick'] += 200
    routes.staging_update(mem)
    order = {'step': 'X', 'general': 'E', 'source': STAGE, 'target': 'ボス', 'purpose': 'attack',
             'cards': [], 'after': None}
    assert orders._ready(order, mem) is True
    assert routes.staging_blocks(mem, order, HOME) is True


def test_evidence_that_the_hero_left_still_reverts_the_staging():
    def left(change):
        mem = ready_memory()
        mem['tick'] += 200
        change(mem)
        phase = routes.staging_update(mem)
        note = mem['_records'][-1]
        assert note['decision'] == 'boss_staging_reverted'
        return phase, note['observed_metric']['evidence'], mem['boss_staging']['reverts']

    def absent(mem):
        _world(mem)['garrison'][STAGE] = ['ペコリーノ', 'E']
        _world(mem).setdefault('garrison_tick', {})[STAGE] = mem['tick']

    def elsewhere(mem):
        _world(mem)['garrison'].pop(STAGE)
        _world(mem)['garrison'][HOME] = [HERO, 'A']

    def marching(mem):
        _world(mem)['garrison'].pop(STAGE)
        _world(mem)['sorties'] = {'M': {'general': HERO, 'source': STAGE, 'target': HOME,
                                        'status': 'en_route', 'tick': mem['tick'] - 10}}

    def posted(mem):
        _world(mem)['garrison'].pop(STAGE)
        mem['hero_post'] = {'castle': HOME, 'tick': mem['tick']}

    assert left(absent) == ('gathering', 'roster', 1)
    assert left(elsewhere) == ('gathering', 'other_roster', 1)
    assert left(marching) == ('gathering', 'marching', 1)
    assert left(posted) == ('gathering', 'status_post', 1)


def test_a_list_rebuilt_by_the_monthly_status_sweep_does_not_stop_the_boss_waves():
    # g1754 2026-12-22 14:38: the recruit dropped the list, the sweep confirmed
    # one resident, and the one-name list read as the hero having left.
    mem = ready_memory()
    mem['tick'] += 200
    _world(mem)['garrison'][STAGE] = ['E']
    assert routes.staging_update(mem) == 'ready'
    assert 'boss_staging_reverted' not in decisions(mem)


def paged_after_a_false_revert():
    mem = ready_memory()
    world = _world(mem)
    world['garrison'].pop(STAGE)
    world['garrison_partial'] = {STAGE: [HERO, 'E']}
    world['garrison_partial_tick'] = {STAGE: mem['tick'] + 100}
    mem['tick'] += 900
    mem['boss_staging'].update(phase='gathering', since=mem['tick'] - 100, reverts=3)
    return mem


def test_a_page_naming_the_hero_undoes_a_false_revert():
    mem = paged_after_a_false_revert()
    assert routes.staging_update(mem) == 'ready'
    assert mem['boss_staging']['reverts'] == 2


@pytest.mark.parametrize('change', ['marched', 'elsewhere', 'newer_read', 'newer_empty_read', 'newer_read_dropped',
                                    'posted', 'paged_elsewhere', 'unknown'])
def test_an_outdated_page_does_not_ready_the_staging(change):
    mem = paged_after_a_false_revert()
    world = _world(mem)
    if change == 'marched':
        world['sorties'] = {'M': {'general': HERO, 'source': STAGE, 'target': HOME,
                                  'status': 'arrived', 'tick': mem['tick'] - 50}}
    elif change == 'elsewhere':
        world['garrison'][HOME] = [HERO, 'A']
    elif change == 'posted':
        mem['hero_post'] = {'castle': HOME, 'tick': mem['tick'] - 10}
    elif change == 'paged_elsewhere':
        world['garrison_partial'][HOME] = [HERO, 'A']
        world['garrison_partial_tick'][HOME] = mem['tick'] - 10
    elif change == 'unknown':
        world['general_location_unknown'] = [HERO]
    else:
        world['garrison'][STAGE] = [] if change == 'newer_empty_read' else ['E']
        if change == 'newer_read_dropped':
            world['garrison'].pop(STAGE)
        world.setdefault('garrison_tick', {})[STAGE] = mem['tick'] - 10
    assert routes.staging_update(mem) == 'gathering'


def test_only_a_list_only_revert_is_forgiven():
    mem = paged_after_a_false_revert()
    mem['boss_staging']['left_by'] = 'status_post'
    assert routes.staging_update(mem) == 'ready'
    assert mem['boss_staging']['reverts'] == 3


def test_the_sweep_leaves_a_dropped_staging_list_unread_so_the_waves_read_it():
    mem = ready_memory()
    world = _world(mem)
    world['garrison'].pop(STAGE)
    mem['tick'] += 200
    assert post_month_status._assign(mem, 'E', STAGE, evidence='test') is True
    assert STAGE not in world['garrison']
    attacks = boss_attacks(mem)
    assert routes.staging_phase(mem) == 'ready'
    assert attacks and attacks[0].get('source_probe') is True
    # a list that is there, and any other castle, still takes the name at once
    world['garrison'][STAGE] = [HERO]
    world['garrison'].pop(HOME)
    assert post_month_status._assign(mem, 'E', STAGE, evidence='test') is True
    assert post_month_status._assign(mem, 'A', HOME, evidence='test') is True
    assert (world['garrison'][STAGE], world['garrison'][HOME]) == ([HERO, 'E'], ['A'])


def test_a_short_page_of_the_unread_staging_castle_is_read_not_trusted():
    mem = ready_memory()
    world = _world(mem)
    world['garrison'].pop(STAGE)
    world['garrison_partial'] = {STAGE: [HERO, 'E', 'F']}
    world['garrison_partial_tick'] = {STAGE: mem['tick']}
    mem['tick'] += 200
    probes = [o for o in plan(mem).values() if o['source'] == STAGE and o.get('roster_probe')]
    assert routes.staging_phase(mem) == 'ready'
    assert probes and orders._ready({**probes[0], 'step': 'X'}, mem) is True


def _hero_status(mem, castle, tick, chapter=12, dirty=(), **row):
    mem['general_statuses'] = {
        'complete': False, 'scope': [chapter, mem['month']], 'identity': None,
        'dirty': {name: ['location'] for name in dirty},
        'statuses': {HERO: {'location': 'castle', 'castle': castle, 'tick': tick, **row}}}


@pytest.mark.parametrize('kwargs', [
    {'chapter': 11}, {'dirty': [HERO]}, {'castle_pending': True}, {'location': 'camp'},
    {'castle_evidence': 'previous_named_roster'}])
def test_an_unsettled_status_row_is_no_sighting(kwargs):
    mem = ready_memory()
    _hero_status(mem, STAGE, 990, **kwargs)
    assert routes._hero_status_tick(mem, STAGE) is None


def test_a_newer_reading_elsewhere_replaces_the_older_book():
    from docich.hanjuku.state.regions import flow
    mem = ready_memory()
    _hero_status(mem, STAGE, 950)
    assert routes._hero_status_tick(mem, STAGE) == 950
    flow(mem)['post_month_status'] = {
        'scope': [12, mem['month']], 'identity': None, 'dirty': [],
        'statuses': {HERO: {'location': 'camp', 'tick': 990}}}
    assert routes._hero_status_tick(mem, STAGE) is None


@pytest.mark.parametrize('elsewhere', ['other_roster', 'unknown'])
def test_an_abandoned_staging_does_not_flap_on_a_stale_list(elsewhere):
    mem = ready_memory()
    mem['boss_staging'].update(phase='abandoned', reverts=4)
    if elsewhere == 'other_roster':
        _world(mem)['garrison'][HOME] = [HERO, 'A']
    else:
        _world(mem)['general_location_unknown'] = [HERO]
    before = len(mem['_records'])
    for _ in range(3):
        assert routes.staging_arm(mem) == 'abandoned'
        routes.staging_update(mem)
    assert mem['boss_staging']['reverts'] == 4 and len(mem['_records']) == before


def test_a_list_rebuilt_from_one_general_does_not_send_the_hero_away():
    # g1754 2026-12-22 17:05:56: the recruiting month had dropped the list, a
    # cancelled sortie booked マカデミア alone, and the 4th revert abandoned the
    # staging two seconds after the hero's own status named this castle.
    mem = ready_memory()
    _world(mem)['garrison'][STAGE] = ['E']
    _world(mem)['garrison_tick'][STAGE] = 1500
    mem['tick'] = 1800
    _hero_status(mem, STAGE, 1700)
    assert routes.staging_update(mem) == 'ready'
    assert STAGE not in _world(mem)['garrison']          # pieced together: read it again
    _world(mem)['garrison'][STAGE] = ['E']
    _world(mem)['garrison_tick'][STAGE] = 1750           # a newer whole read omits him
    assert routes.staging_update(mem) == 'gathering'


def test_an_abandoned_staging_resumes_when_the_hero_is_seen_there():
    mem = ready_memory()
    mem['boss_staging'].update(phase='abandoned', reverts=4, left_by='roster')
    _world(mem)['garrison'][STAGE] = ['E']
    _world(mem)['garrison_tick'][STAGE] = 1500
    mem['tick'] = 1800
    assert routes.staging_arm(mem) == 'abandoned'        # no sighting yet
    _hero_status(mem, STAGE, 1700)
    assert routes.staging_arm(mem) == 'ready'
    assert mem['boss_staging']['reverts'] == 0
    assert decisions(mem)[-1] == 'boss_staging_resumed'
    attacks = boss_attacks(mem)
    assert attacks and {a['source'] for a in attacks} == {STAGE}
    assert attacks[0].get('source_probe') is True        # the false one-name list is gone


def test_an_abandoned_staging_stays_abandoned_for_a_hero_elsewhere():
    mem = memory()
    plan(mem)
    mem['boss_staging']['phase'] = 'abandoned'
    _hero_status(mem, HOME, 900)
    assert routes.staging_arm(mem) == 'abandoned'


def test_a_cancelled_sortie_does_not_rebuild_the_unread_staging_list():
    mem = ready_memory()
    mem['tick'] = 1800
    for source, expected in ((STAGE, None), ('ディランダ', ['E'])):
        _world(mem)['garrison'].pop(source)
        _world(mem)['sorties'] = {'X': {
            'general': 'E', 'source': source, 'target': 'ボス', 'purpose': 'attack',
            'status': 'launched_unconfirmed', 'tick': 1500}}
        mem['general_statuses'] = {'statuses': {'E': {
            'general': 'E', 'location': 'castle', 'location_observed': True,
            'castle': source, 'tick': 1700}}}
        orders._expire_spent_sorties(mem)
        assert 'sortie_record_observed_ended' in decisions(mem)
        assert _world(mem)['garrison'].get(source) == expected
        mem['_records'].clear()


def test_an_old_list_does_not_resume_the_staging_against_a_newer_reading():
    mem = ready_memory()
    mem['boss_staging'].update(phase='abandoned', reverts=4)
    mem['tick'] = 1800
    _world(mem)['garrison_tick'][STAGE] = 1500           # an older whole read names him
    mem['hero_post'] = {'castle': 'ディランダ', 'tick': 1700}
    mem['boss_staging']['since'] = 1750
    assert routes.staging_arm(mem) == 'abandoned'
    mem['hero_post'] = {'castle': STAGE, 'tick': 1700}
    assert routes.staging_arm(mem) == 'ready'


def test_only_an_unsettled_location_voids_the_heros_own_status():
    mem = ready_memory()
    mem['tick'] = 1800
    _hero_status(mem, STAGE, 1700)
    mem['general_statuses']['dirty'] = {HERO: ['egg', 'hp']}
    assert routes._hero_status_tick(mem, STAGE) == 1700
    mem['general_statuses']['dirty'] = {HERO: ['location']}
    assert routes._hero_status_tick(mem, STAGE) is None


def test_a_battle_during_the_walk_voids_the_walks_older_reading():
    from docich.hanjuku.os_layer import roster
    from docich.hanjuku.state.regions import flow
    mem = ready_memory()
    _hero_status(mem, STAGE, 1000)
    mem['general_statuses']['partial'] = True
    walk = {'scope': [12, mem['month']], 'identity': None, 'dirty': [],
            'statuses': {HERO: {'location': 'castle', 'castle': STAGE, 'tick': 1150}}}
    flow(mem)['post_month_status'] = walk
    mem['tick'] = 1200
    roster._dirty_persistent(mem, [HERO], fields=('location',))
    assert routes._hero_status_tick(mem, STAGE) is None
    walk['statuses'][HERO]['tick'] = 1250                # read again after the battle
    assert routes._hero_status_tick(mem, STAGE) == 1250
