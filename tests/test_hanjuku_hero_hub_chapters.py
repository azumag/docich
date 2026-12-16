"""Chapter-specific recruiting hubs for the hero (chapters 1/2/4/5/8)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich import hanjuku_chart as chart
from docich.hanjuku.flows import deploy
from docich.hanjuku.strategy import orders as order_strategy
from docich.hanjuku.strategy import replan, routes
from docich.hanjuku.state.regions import plan as _plan_region, world as _world
from test_hanjuku_off_chart import _move_list

TARGET_HUBS = {
    1: 'ジョンリギ',
    2: 'ドミノーラ',
    4: 'ミヒラギアン',
    5: 'カルーン',
    8: 'おかざき',
}


@pytest.fixture(autouse=True)
def normal_chart(monkeypatch):
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)


def memory(chapter, captured=(), garrison=None):
    mem = {'chapter': chapter, 'month': '1-1', 'tick': 100, '_records': [],
           'captured': list(captured), 'lost': [],
           'egg_types': {}, 'egg_uses': {}, 'house_eggs': {}}
    _world(mem)['garrison'] = dict(garrison or {})
    return mem


def crowded_home_memory(chapter, hub, captured=None):
    home = chart.home_castle(chapter)
    return memory(chapter, (hub,) if captured is None else captured, {
        home: ['どうし'] + [f'g{i}' for i in range(12)],
        hub: ['h1'],
    })


def hero_moves(mem):
    return [o for o in replan.interim_candidates(mem).values()
            if isinstance(o, dict) and o.get('hero_hub_move') is True]


@pytest.mark.parametrize(('chapter', 'hub'), sorted(TARGET_HUBS.items()))
def test_the_owned_chapter_hub_receives_the_hero(chapter, hub):
    mem = crowded_home_memory(chapter, hub)
    [move] = hero_moves(mem)
    assert (move['general'], move['source'], move['target'], move['purpose']) == (
        'どうし', chart.home_castle(chapter), hub, 'move')
    assert move['hero_hub_move'] is True


@pytest.mark.parametrize(('chapter', 'hub'), sorted(TARGET_HUBS.items()))
def test_an_enemy_chapter_hub_does_not_receive_the_hero(chapter, hub):
    home = chart.home_castle(chapter)
    mem = memory(chapter, (), {home: ['どうし', 'g1', 'g2']})
    assert not hero_moves(mem)


@pytest.mark.parametrize(('chapter', 'hub'), sorted(TARGET_HUBS.items()))
def test_the_hero_already_at_the_chapter_hub_is_not_replanned(chapter, hub):
    home = chart.home_castle(chapter)
    mem = memory(chapter, (hub,), {
        home: ['g1', 'g2'],
        hub: ['どうし', 'h1'],
    })
    assert not hero_moves(mem)


@pytest.mark.parametrize(('chapter', 'hub', 'source'), [
    (1, 'ジョンリギ', 'キカンドン'),
    (2, 'ドミノーラ', 'スペランザ'),
])
def test_the_hero_can_move_from_another_owned_castle(chapter, hub, source):
    home = chart.home_castle(chapter)
    mem = memory(chapter, (hub, source), {
        home: [f'hg{i}' for i in range(8)],
        source: ['どうし'] + [f'sg{i}' for i in range(5)],
        hub: ['h1'],
    })
    [move] = hero_moves(mem)
    assert (move['general'], move['source'], move['target']) == ('どうし', source, hub)


@pytest.mark.parametrize(('chapter', 'hub'), sorted(TARGET_HUBS.items()))
def test_target_chapters_have_no_chapter11_gateway_or_gather_rules(chapter, hub):
    assert chart.gateway(chapter) is None
    assert chart.hero_hub(chapter) == hub
    mem = crowded_home_memory(chapter, hub)
    orders = list(replan.interim_candidates(mem).values())
    hero = next(o for o in orders if o.get('hero_hub_move') is True)
    assert hero.get('hub_first') is True
    assert not any(o.get('stage_first') for o in orders)
    assert all(o.get('hero_hub_move') is True for o in orders if o.get('hub_first'))


@pytest.mark.parametrize(('chapter', 'hub'), sorted(TARGET_HUBS.items()))
def test_stale_order_permissions_are_restored_for_chapter_hubs(chapter, hub):
    home = chart.home_castle(chapter)
    mem = memory(chapter, (hub,), {hub: ['h1'], home: ['どうし', 'g1']})
    row = {'step': 'S1', 'local_step': 'M1', 'general': 'どうし', 'source': home,
           'target': hub, 'purpose': 'move', 'cards': []}

    resolved = order_strategy._with_hero_hub_permission(mem, dict(row))
    assert resolved['hero_hub_move'] is True

    stored = {'source': 'mechanical', 'orders': [dict(row)]}
    assert replan._grant_stored_hero_permission(mem, stored) is True
    assert stored['orders'][0]['hero_hub_move'] is True


@pytest.mark.parametrize(('chapter', 'hub'), sorted(TARGET_HUBS.items()))
def test_the_deploy_move_pick_keeps_the_hero_for_a_chapter_hub_move(chapter, hub):
    home = chart.home_castle(chapter)
    order = {'step': 'S1', 'general': 'どうし', 'source': home, 'target': hub,
             'purpose': 'move', 'cards': [], 'hero_hub_move': True}
    mem = memory(chapter, (hub,), {})
    mem['chart_adjust'] = {'interim_order': order}
    names = ['どうし', 'キャラウェイ', 'ココット']
    actions = deploy._move_general_pick(_move_list(names), mem, order)
    assert _plan_region(mem)['general_override']['S1'] == 'どうし'
    picked = [r for r in mem['_records'] if r['decision'] == 'move_general_picked']
    assert picked and picked[-1]['general'] == 'どうし'
    assert actions


def test_a_directly_unreachable_hub_move_uses_the_first_route_hop(monkeypatch):
    chapter, hub, home = 1, 'ジョンリギ', chart.home_castle(1)
    owned = {home, hub, 'キカンドン'}
    garrison = {home: ['どうし', 'g1', 'g2'], hub: ['h1']}
    mem = memory(chapter, (hub, 'キカンドン'), garrison)
    real_transfer_allowed = routes.transfer_allowed

    def no_direct(mem, source, target):
        if (source, target) == (home, hub):
            return False
        return real_transfer_allowed(mem, source, target)

    monkeypatch.setattr(routes, 'transfer_allowed', no_direct)
    monkeypatch.setattr(routes, 'path',
                        lambda mem, source, target, owned_: (home, 'キカンドン', hub))
    move = replan._hero_hub_move(mem, owned, garrison, set(), hub, home)
    assert move['target'] == 'キカンドン'
    assert move['hero_hub_move'] is True


def test_ch1_unread_hub_roster_after_capture_does_not_block_the_hero_move():
    chapter, hub, home = 1, 'ジョンリギ', chart.home_castle(1)
    mem = memory(chapter, (hub,), {
        home: ['どうし', 'g1', 'g2'],
        hub: None,
    })
    [move] = hero_moves(mem)
    assert (move['general'], move['source'], move['target']) == ('どうし', home, hub)
    assert move['hub_first'] is True
    assert not [r for r in mem['_records']
                if r['decision'] == 'hero_hub_move_skipped' and r.get('skip_reason') == 'partial 名簿']


def test_ch4_unread_hub_roster_can_use_a_planned_qualified_escort():
    chapter, hub, home = 4, 'ミヒラギアン', chart.home_castle(4)
    mem = memory(chapter, (hub,), {
        home: ['どうし', 'g1', 'g2'],
        hub: None,
    })
    mem['egg_types']['e1'] = 'まねっこ'
    mem['egg_uses']['e1'] = 4
    escort = {'general': 'e1', 'source': home, 'target': hub, 'purpose': 'move'}
    move = replan._hero_hub_move(mem, {home, hub}, _world(mem)['garrison'], set(),
                                 hub, home, existing_moves=[escort])
    assert move is not None and move['target'] == hub


def test_ch4_empty_confirmed_hub_roster_still_holds_without_escort_cover():
    chapter, hub, home = 4, 'ミヒラギアン', chart.home_castle(4)
    mem = memory(chapter, (hub,), {
        home: ['どうし', 'g1', 'g2'],
        hub: [],
    })
    assert replan._hero_hub_move(mem, {home, hub}, _world(mem)['garrison'], set(),
                                 hub, home) is None
    skipped = [r for r in mem['_records'] if r['decision'] == 'hero_hub_move_skipped']
    assert skipped and skipped[-1]['skip_reason'] == 'partial 名簿'


def test_stale_permissions_are_restored_for_a_first_route_hop(monkeypatch):
    chapter, hub, home = 1, 'ジョンリギ', chart.home_castle(1)
    mem = memory(chapter, (hub, 'キカンドン'), {hub: ['h1'], home: ['どうし', 'g1']})
    real_transfer_allowed = routes.transfer_allowed

    def no_direct(mem_, source, target):
        if (source, target) == (home, hub):
            return False
        return real_transfer_allowed(mem_, source, target)

    monkeypatch.setattr(routes, 'transfer_allowed', no_direct)
    monkeypatch.setattr(routes, 'path',
                        lambda mem_, source, target, owned_: (home, 'キカンドン', hub))
    row = {'step': 'S1', 'local_step': 'M1', 'general': 'どうし', 'source': home,
           'target': 'キカンドン', 'purpose': 'move', 'cards': []}
    assert order_strategy._with_hero_hub_permission(mem, dict(row))['hero_hub_move'] is True
    stored = {'source': 'mechanical', 'orders': [dict(row)]}
    assert replan._grant_stored_hero_permission(mem, stored) is True
    assert stored['orders'][0]['hero_hub_move'] is True


def test_the_hero_hub_move_never_empties_its_source():
    chapter, hub, home = 1, 'ジョンリギ', chart.home_castle(1)
    owned = {home, hub}
    garrison = {home: ['どうし'], hub: ['h1']}
    mem = memory(chapter, (hub,), garrison)
    assert replan._hero_hub_move(mem, owned, garrison, set(), hub, home) is None
    skipped = [r for r in mem['_records'] if r['decision'] == 'hero_hub_move_skipped']
    assert skipped and skipped[-1]['skip_reason'] == '守備不足'


def test_a_busy_companion_does_not_count_as_the_source_defender():
    chapter, hub, home = 1, 'ジョンリギ', chart.home_castle(1)
    owned = {home, hub}
    garrison = {home: ['どうし', 'g1'], hub: ['h1']}
    mem = memory(chapter, (hub,), garrison)
    assert replan._hero_hub_move(mem, owned, garrison, {'g1'}, hub, home) is None
    skipped = [r for r in mem['_records'] if r['decision'] == 'hero_hub_move_skipped']
    assert skipped and skipped[-1]['skip_reason'] == '守備不足'
