"""g684: a refuted home must not hide the unread Jonrigi garrison."""
from copy import deepcopy

import pytest

from docich import hanjuku_chart as chart
from docich import hanjuku_policy as p
from test_hanjuku_retake_guard import generals
from docich.hanjuku.state.regions import world as _world, plan as _plan_region


@pytest.fixture(autouse=True)
def ordinary_defender_rule(monkeypatch):
    """These legacy chapter-1/2 scenarios exercise the non-free defender rule.

    Chapters 1/2 are guard-free in production; the same rule remains live in
    chapters 3-8 and 10-12, so pin the policy constant for these regression
    fixtures while test_hanjuku_early_guard_free covers the production floor.
    """
    monkeypatch.setattr(chart, 'GUARD_FREE_CHAPTERS', frozenset({9}))


def stalled():
    mem = {'chapter': 1, 'month': '4-2', 'tick': 17900, '_records': [],
           'captured': ['ジョンリギ', 'ナキューメラ', 'ゴーメン', 'キカンドン'],
           'lost': ['カストーラ', 'スペンソニア'],
           'garrison': {'アルマムーン': ['マカデミア'], 'キカンドン': ['アンディーブ'],
                        'ゴーメン': ['ヴィーナス'], 'ナキューメラ': ['アマンディーヌ']},
           'house_eggs': {g: {'location': 'castle', 'month': '4-2'}
                          for g in ('どうし', 'ゼウス', 'クミン', 'タルタル')}}
    mem['unplaced_refuted'] = {'castle': 'アルマムーン', 'month': '4-2',
                               'names': p._unplaced_castle_generals(mem)}
    return mem


def test_refuted_home_rotates_to_unread_owned_castle_without_inventing_placement():
    mem = stalled(); before = deepcopy(_world(mem)['garrison'])
    candidates = p.interim_candidates(mem)
    assert candidates
    castora = next(o for o in candidates.values() if o['target'] == 'カストーラ')
    assert castora['source'] == 'ジョンリギ'
    assert castora['source_probe'] is True
    assert _world(mem)['garrison'] == before
    assert not mem.get('sorties')


def activate(mem):
    order = dict(next(iter(p.interim_candidates(mem).values())), step='I:unread:1')
    mem.update(active=order['step'], orders={}, launched_orders={order['step']: order})
    return order


@pytest.mark.parametrize('names', [[], ['どうし'], ['どうし', 'どうし']])
def test_real_list_cannot_send_the_unread_castles_last_defender(names):
    mem = stalled(); activate(mem)
    assert p.deploy_step(generals(names), mem) == [p.pad('b'), p.pad('b')]
    assert _world(mem)['garrison']['ジョンリギ'] == names
    assert all(o['source'] != 'ジョンリギ' for o in p.interim_candidates(mem).values())
    assert not mem.get('sorties')


def test_two_observed_generals_choose_spare_and_keep_hero_at_castle():
    mem = stalled()
    order = dict(next(o for o in p.interim_candidates(mem).values() if o.get('source_probe')),
                 step='I:probe-actor:1')
    mem.update(active=order['step'], orders={}, launched_orders={order['step']: order})
    screen = generals(['ゼウス', 'どうし', 'クミン', 'タルタル'])
    # A four-name list is walked to its end first (#3077); this one already was.
    mem['general_list_scan'] = {'step': order['step'], 'castle': 'ジョンリギ', 'end': 'wrapped',
                                'names': ['ゼウス', 'どうし', 'クミン', 'タルタル'], 'tick': mem.get('tick') or 0}
    assert p.deploy_step(screen, mem) == [p.pad('a')]
    assert _world(mem)['garrison']['ジョンリギ'] == ['ゼウス', 'どうし', 'クミン', 'タルタル']
    assert _plan_region(mem)['general_override'][order['step']] == 'ゼウス'
    assert _plan_region(mem)['sortie_general'][order['step']] == 'ゼウス'
    assert not mem.get('sorties')  # selecting is not a dispatch/arrival receipt
    p._garrison_move(mem, 'ゼウス', source='ジョンリギ')
    assert _world(mem)['garrison']['ジョンリギ'] == ['どうし', 'クミン', 'タルタル']


@pytest.mark.parametrize('names', [['ゼウス', 'どうし'], ['ゼウス', 'どうし', 'クミン']])
def test_probe_may_leave_the_hero_alone(names):
    """Owner 2026-11-17: 主人公一人を残して出撃できる -- the probe picks a
    non-hero general even when the hero is left alone."""
    mem = stalled()
    order = dict(next(o for o in p.interim_candidates(mem).values() if o.get('source_probe')),
                 step='I:probe-hero:1')
    mem.update(active=order['step'], orders={}, launched_orders={order['step']: order})
    actions = p.deploy_step(generals(names), mem)
    assert actions != [p.pad('b'), p.pad('b')]
    assert _world(mem)['garrison']['ジョンリギ'] == names
    assert not [r for r in mem['_records'] if r['decision'] == 'sortie_held_hero_guard']


def test_a_lost_or_known_empty_castle_is_never_a_probe_source():
    mem = stalled(); mem['captured'].remove('ジョンリギ')
    assert all(o['source'] != 'ジョンリギ' for o in p.interim_candidates(mem).values())
    mem['captured'].append('ジョンリギ'); _world(mem)['garrison']['ジョンリギ'] = []
    assert all(o['source'] != 'ジョンリギ' for o in p.interim_candidates(mem).values())


def test_nearest_unread_castle_is_chosen_deterministically():
    mem = stalled(); _world(mem)['garrison'].pop('キカンドン')
    mem['house_eggs'] = {}
    source, _ = p._interim_source(mem, 'カストーラ', None, p._owned(mem), set())
    assert source == 'ジョンリギ'


def test_old_monthly_status_does_not_prevent_actual_unread_list_inspection():
    mem = stalled()
    for info in mem['house_eggs'].values(): info['month'] = '4-1'
    assert p._unplaced_castle_generals(mem) == []
    assert p.interim_candidates(mem)['retake_1']['source'] == 'ジョンリギ'


def test_negative_list_from_another_castle_does_not_erase_home_refutation():
    import json
    mem = stalled(); activate(mem)
    assert p.deploy_step(generals([]), mem) == [p.pad('b'), p.pad('b')]
    mem = json.loads(json.dumps(mem))
    assert p._arrival_castle(mem, p._owned(mem)) is None
    assert all(o['source'] not in {'ジョンリギ', 'アルマムーン'}
               for o in p.interim_candidates(mem).values())
    mem['month'] = '4-3'
    for info in mem['house_eggs'].values(): info['month'] = '4-3'
    assert p._arrival_castle(mem, p._owned(mem)) == 'アルマムーン'
    p._enter_chapter(mem, 2, reason='test')
    assert 'unplaced_refuted_castles' not in mem and 'unplaced_refuted' not in mem


def test_defender_derived_single_name_needs_a_second_measured_actor():
    mem = stalled()
    p._garrison_move(mem, 'クミン', target='ジョンリギ')
    # A defender derived from an event does not prove that the castle is
    # full, but it is not permission to plan a sortie that would leave zero.
    mem['unplaced_refuted']['names'] = p._unplaced_castle_generals(mem)
    assert not [o for o in p.interim_candidates(mem).values()
                if o['source'] == 'ジョンリギ' and o['target'] == 'カストーラ']
    p._garrison_move(mem, 'タルタル', target='ジョンリギ')
    assert any(o['source'] == 'ジョンリギ' and o['target'] == 'カストーラ'
               for o in p.interim_candidates(mem).values())


def test_all_negative_castle_lists_stop_probing_instead_of_alternating_home():
    mem = stalled(); sources = []
    for serial in range(5):
        candidates = p.interim_candidates(mem)
        if not candidates: break
        order = dict(next(iter(candidates.values())), step=f'I:probe:{serial}')
        source = order['source']; sources.append(source)
        mem.update(active=order['step'], orders={}, launched_orders={order['step']: order})
        names = _world(mem)['garrison'].get(source) or ['クミン']
        assert p.deploy_step(generals(names), mem) == [p.pad('b'), p.pad('b')]
    assert len(sources) == len(set(sources))
    # Only starved probes stop here; the garrison rotation the same plan emits
    # (owner 2026-11-04) moves generals between our own castles and is no probe.
    assert not [o for o in p.interim_candidates(mem).values() if o.get('source_probe')]


def test_probe_does_not_select_an_unrecognized_actor_from_a_partial_read():
    mem = stalled()
    order = next(o for o in p.interim_candidates(mem).values() if o.get('source_probe'))
    order = dict(order, step='I:unknown-actor:1')
    mem.update(active=order['step'], orders={}, launched_orders={order['step']: order})
    actions = p.deploy_step(generals(['ゼウス', '未知の将軍']), mem)
    assert not any('a' in a.get('buttons', []) for a in actions)
    assert not _plan_region(mem).get('sortie_general') and not mem.get('sorties')


@pytest.mark.parametrize('kind', ['card_select', 'sortie_confirm'])
def test_probe_selection_must_match_the_actual_departure_panel(kind):
    from test_hanjuku_sortie_evidence import actor_panel, measured_card_select, measured_loaded_sortie
    mem = stalled()
    order = dict(next(o for o in p.interim_candidates(mem).values() if o.get('source_probe')),
                 step='I:probe-actor:1')
    mem.update(active=order['step'], orders={}, launched_orders={order['step']: order})
    assert p.deploy_step(generals(['ゼウス', 'クミン']), mem) == [p.pad('a')]
    screen = (measured_card_select() if kind == 'card_select'
              else measured_loaded_sortie(('クースカン', 'ノリウツール')))
    assert p.deploy_step(actor_panel(screen, 'どうし'), mem) == [p.pad('b'), p.pad('b')]
    assert _plan_region(mem)['active'] is None and not mem.get('sorties')
    assert mem['_records'][-1]['decision'] == 'sortie_actor_unconfirmed'


@pytest.mark.parametrize('kind', ['card_select', 'sortie_confirm'])
@pytest.mark.parametrize('actor', ['どうし', 'ゼウス'])
def test_partial_list_reobservation_invalidates_probe_actor_evidence(kind, actor):
    import json
    from docich.hanjuku_font import UNKNOWN
    from test_hanjuku_sortie_evidence import actor_panel, measured_card_select, measured_loaded_sortie
    mem = stalled()
    order = dict(next(o for o in p.interim_candidates(mem).values() if o.get('source_probe')),
                 step='I:probe-reobserved:1')
    mem.update(active=order['step'], orders={}, launched_orders={order['step']: order})
    assert p.deploy_step(generals(['ゼウス', 'クミン']), mem) == [p.pad('a')]
    # A later incomplete observation clears the list selection. The stale
    # override remains a plan, even if the next panel happens to match it.
    p.deploy_step(generals(['ゼウス', 'クミン' + UNKNOWN]), mem)
    assert order['step'] not in _plan_region(mem).get('sortie_general', {})
    assert _plan_region(mem)['general_override'][order['step']] == 'ゼウス'
    mem = json.loads(json.dumps(mem))
    screen = (measured_card_select() if kind == 'card_select'
              else measured_loaded_sortie(('クースカン', 'ノリウツール')))
    actions = p.deploy_step(actor_panel(screen, actor), mem)
    assert actions == [p.pad('b'), p.pad('b')]
    assert not mem.get('sorties') and _plan_region(mem)['active'] is None
    assert not _plan_region(mem).get('order_context') and not _plan_region(mem).get('general_override')
    assert mem['_records'][-1]['decision'] == 'sortie_actor_unconfirmed'
