"""Chapters 1-3 may commit a singleton; chapter 9 keeps cursor shortcuts."""
import pytest

from docich import hanjuku_policy as p
from docich import hanjuku_chart as chart
from docich.hanjuku.flows import deploy as deploy_flow
from docich.hanjuku.strategy import replan
from docich.hanjuku_font import TextLine
from docich.hanjuku_screen import Screen
from docich.hanjuku.state.regions import plan as _plan_region, world as _world

TARGET = {1: 'ジョンリギ', 2: 'ドミノーラ', 3: 'グリン', 4: 'ミヒラギアン'}
OTHER_OWNED = {1: 'カストーラ', 2: 'アウスパジア', 3: 'コラダイン', 4: 'アルカ'}


def memory(chapter, purpose='attack'):
    step = f'I:early{chapter}:1'
    order = {'step': step, 'general': 'ゼウス', 'source': 'アルマムーン',
             'target': TARGET[chapter] if purpose != 'move' else OTHER_OWNED[chapter],
             'purpose': purpose, 'cards': [], 'after': None, 'note': 'early guard-free regression'}
    return {'chapter': chapter, 'tick': 100, 'captured': [OTHER_OWNED[chapter]],
            'lost': [], 'active': step, 'picked': [], '_records': [],
            'garrison': {'アルマムーン': ['ゼウス'], OTHER_OWNED[chapter]: ['ココット']},
            'orders': {}, 'chart_plan': {'orders': [order]},
            'launched_orders': {step: order}}


def generals(names):
    lines = [TextLine(39 + 16 * i, tuple((144 + 8 * j, c) for j, c in enumerate(name)))
             for i, name in enumerate(names)]
    return Screen(lines=lines, hand=(122, 33, 139, 45),
                  text=''.join(names) if names else 'おりません', kind='general_list')


@pytest.mark.parametrize('chapter', [1, 2, 3])
def test_early_chapter_sender_floor_and_source_keep_are_guard_free(chapter):
    mem = memory(chapter)
    assert chart.GUARD_FREE_CHAPTERS == frozenset({1, 2, 3, 9})
    assert chart.guard_free(chapter)
    assert chart.sender_min(chapter) == 1
    assert p.routes.source_keep(mem, 'アルマムーン') == 0


@pytest.mark.parametrize('chapter', [4, 5, 6, 7, 8, 10, 11, 12])
def test_later_non_corridor_chapters_still_keep_a_defender(chapter):
    mem = {'chapter': chapter}
    assert not chart.guard_free(chapter)
    assert chart.sender_min(chapter) == 2
    assert p.routes.source_keep(mem, 'アルカ') == 1


@pytest.mark.parametrize('chapter', [1, 2, 3])
def test_early_chapter_singleton_sortie_is_not_held_for_source_defender(chapter):
    mem = memory(chapter)
    order = p._order(mem)
    assert not p._reserve_source_guard(order, mem)
    assert not p._source_spare_missing(order, mem)
    assert p.deploy_step(generals(['ゼウス']), mem) == [p.pad('a')]
    assert not [r for r in mem['_records'] if r.get('decision') == 'sortie_held_source_defender']


def test_chapter_four_singleton_sortie_still_needs_a_defender():
    mem = memory(4)
    order = p._order(mem)
    assert p._reserve_source_guard(order, mem)
    assert p._source_spare_missing(order, mem)
    assert p.deploy_step(generals(['ゼウス']), mem) == [p.pad('b'), p.pad('b')]
    assert mem['_records'][-1]['decision'] == 'sortie_held_source_defender'


def test_chapter_three_solo_hero_attack_is_not_issued():
    mem = memory(3)
    order = p._order(mem)
    order['general'] = chart.HERO
    assert not p.hero_attack_sortie_allowed(order, mem)
    assert p.deploy_step(generals([chart.HERO]), mem) == [p.pad('b'), p.pad('b')]
    assert mem['_records'][-1]['decision'] == 'hero_sortie_forbidden'


@pytest.mark.parametrize('chapter', [1, 2, 3])
def test_early_chapter_singleton_move_is_allowed(chapter):
    mem = memory(chapter, purpose='move')
    assert p.deploy_step(generals(['ゼウス']), mem) == [p.pad('a')]
    assert not [r for r in mem['_records'] if r.get('decision') == 'sortie_held_source_defender']




@pytest.mark.parametrize('chapter', [1, 2, 3])
def test_early_guard_free_does_not_make_a_solo_hero_move(chapter):
    mem = memory(chapter, purpose='move')
    order = p._order(mem)
    order['general'] = chart.HERO
    assert p.deploy_step(generals([chart.HERO]), mem) == [p.pad('b'), p.pad('b')]


@pytest.mark.parametrize('chapter', [1, 2])
def test_early_attack_probe_falls_back_to_the_solo_hero(chapter):
    # docich#7325: the probe prefers companions, but chapters 1-2 may use the
    # hero for a normal attack/retake when the live list has nobody else.
    mem = memory(chapter)
    order = p._order(mem)
    order['general'] = replan.MOVE_ANY_GENERAL
    order['source_probe'] = True
    assert p.deploy_step(generals([chart.HERO]), mem) == [p.pad('a')]
    assert _plan_region(mem)['sortie_general'][order['step']] == chart.HERO
    assert mem['_records'][-1]['decision'] == 'probe_hero_fallback_selected'


def test_early_move_probe_does_not_fall_back_to_the_solo_hero():
    mem = memory(2, purpose='move')
    order = p._order(mem)
    order['general'] = replan.MOVE_ANY_GENERAL
    order['source_probe'] = True
    assert p.deploy_step(generals([chart.HERO]), mem) == [p.pad('b'), p.pad('b')]
    assert order['step'] not in (_plan_region(mem).get('sortie_general') or {})
    assert mem['_records'][-1]['general'] == replan.MOVE_ANY_GENERAL




def test_chapter_three_singleton_castles_can_form_boss_waves():
    chapter = 3
    normal = [c for c in chart.castles(chapter) if not chart.is_boss_castle(c)]
    names = ['ゼウス', 'ヘラ', 'ポセイドン', 'アテナ', 'ヴィーナス',
             'ココット', 'チコリ', 'ミュスカデ', 'キール']
    mem = {'chapter': chapter, 'tick': 1000, 'month': '1-1',
           'captured': normal, 'lost': [],
           'garrison': {c: [names[i]] for i, c in enumerate(normal)},
           'world': {'sorties': {}}, 'orders': {}, '_records': [],
           'house_eggs': {}, 'general_location_unknown': []}

    waves = [o for o in replan.interim_candidates(mem).values()
             if o.get('target') == chart.boss_castle(chapter)]

    assert waves
    assert all(o.get('purpose') == 'attack' and o.get('source_probe') is not True
               for o in waves)
    garrison = _world(mem)['garrison']
    assert all(len(garrison[o['source']]) == 1 for o in waves)


@pytest.mark.parametrize('chapter', [1, 2, 3])
def test_early_empty_castle_refill_is_skipped(chapter):
    other = OTHER_OWNED[chapter]
    mem = {'chapter': chapter, 'tick': 100, 'month': '1-1', 'captured': [other],
           'lost': [], 'garrison': {'アルマムーン': ['g1', 'g2'], other: []},
           'orders': {}, '_records': []}
    candidates = replan.interim_candidates(mem)
    assert not [o for o in candidates.values()
                if o.get('purpose') == 'move' and o.get('target') == other]


def test_chapter_four_still_refills_an_empty_castle():
    other = OTHER_OWNED[4]
    mem = {'chapter': 4, 'tick': 100, 'month': '1-1', 'captured': [other],
           'lost': [], 'garrison': {'アルマムーン': ['g1', 'g2'], other: []},
           'orders': {}, '_records': []}
    candidates = replan.interim_candidates(mem)
    assert any(o.get('purpose') == 'move' and o.get('target') == other
               for o in candidates.values())


@pytest.mark.parametrize('chapter', [1, 2, 3])
def test_cursor_order_shortcuts_do_not_activate_outside_chapter_nine(chapter):
    mem = memory(chapter)
    order = p._order(mem)
    assert not chart.cursor_order_sortie(chapter)
    assert deploy_flow._cursor_order_pick(generals(['ゼウス']), mem, order) is None
    assert not deploy_flow._cursor_order_cards(order, mem)


def test_cursor_order_shortcut_remains_chapter_nine_only():
    assert chart.cursor_order_sortie(9)
    assert not chart.cursor_order_sortie(3)


@pytest.mark.parametrize('chapter,expected', [(1, 0), (2, 0), (3, 0), (9, 1)])
def test_listed_arrival_settlement_is_limited_to_the_corridor(chapter, expected, monkeypatch):
    mem = memory(chapter if chapter != 9 else 1, purpose='move')
    mem['chapter'] = chapter
    if chapter == 9:
        mem['captured'] = ['アルマムーン', 'ハヤク']
    mem['sorties'] = {'walking': {'general': 'ゼウス', 'target': mem.get('target', 'ハヤク'),
                                  'status': 'en_route', 'tick': 99}}
    calls = []
    monkeypatch.setattr(p.routes, 'settle_listed_arrivals',
                        lambda *args, **kwargs: calls.append((args, kwargs)))
    deploy_flow._move_general_pick(generals(['ゼウス']), mem, p._order(mem))
    assert len(calls) == expected
