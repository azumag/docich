"""Owner 2026-12-27: kept special-egg generals may escort the hero to the hub
and move there after him, while every other sortie stays closed to them."""
import pytest

from docich.hanjuku_speedrun import hanjuku_chart as chart, hanjuku_policy as p
from docich.hanjuku_speedrun.hanjuku_screen import Screen, TextLine
from docich.hanjuku_speedrun.hanjuku.state.regions import plan as _plan_region, world as _world
from docich.hanjuku_speedrun.hanjuku.strategy import orders, replan, rta_chart


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


HOME8 = chart.home_castle(8)
HUB8 = chart.hero_hub(8)


def memory8(garrison, *, captured=None, month='5-4', tick=1000):
    mem = {'chapter': 8, 'month': month, 'tick': tick, '_records': [], 'lost': [],
           'captured': list(captured if captured is not None else
                            ('おだわら', 'ながはま', 'おかざき', 'いちじょうだに')),
           'egg_types': {}, 'egg_uses': {}, 'house_eggs': {}, 'orders': {},
           'card_stock': {}, 'card_bought_unseen': {}, 'general_location_unknown': []}
    _world(mem)['garrison'] = {k: list(v) for k, v in garrison.items()}
    _world(mem)['sorties'] = {}
    return mem


def general_list(names):
    lines = [TextLine(39 + 16 * i, tuple((144 + 8 * j, ch) for j, ch in enumerate(name)))
             for i, name in enumerate(names)]
    return Screen(lines=lines, hand=(122, 33, 139, 45), text=''.join(names),
                  kind='general_list')


def deploy_memory(order, garrison, *, captured=None):
    mem = {'chapter': 8, 'month': '5-5', 'tick': 1000, '_records': [], 'lost': [],
           'captured': list(captured if captured is not None else
                            (HOME8, HUB8, 'おだわら', 'ながはま', 'いちじょうだに')),
           'active': order['step'], 'orders': {order['step']: 'pending'}, 'picked': [],
           'chart_plan': {'orders': [order]}, 'egg_types': {}, 'egg_uses': {},
           'house_eggs': {}, 'general_location_unknown': []}
    _world(mem)['garrison'] = {k: list(v) for k, v in garrison.items()}
    _world(mem)['sorties'] = {}
    return mem


def test_a_kept_general_escorts_the_hero_to_the_hub():
    mem = memory8({HOME8: ['どうし', 'バゲット', 'ショコラ', 'ゼウス'],
                   HUB8: ['バタール'], 'おだわら': ['ヴィーナス'],
                   'ながはま': ['アルテミス']})
    cands = list(replan.interim_candidates(mem).values())
    escorts = [o for o in cands if o.get('hero_escort_move') is True]
    kept_escort = next(o for o in escorts if rta_chart.kept(o['general']))
    hero = next(o for o in cands if o.get('hero_hub_move') is True)
    assert kept_escort['target'] == HUB8
    assert rta_chart.kept(kept_escort['general'])
    assert rta_chart.kept_hub_transfer(mem, kept_escort)
    # the hero order stands before it in the list, but is not ready while the
    # kept escort is still unlaunched.
    _plan_region(mem)['chart_plan'] = {'orders': [
        {**hero, 'step': 'A:x:Mhero'},
        {**kept_escort, 'step': 'A:x:Mesc'}]}
    assert not orders._ready({**hero, 'step': 'A:x:Mhero'}, mem)
    assert orders._ready({**kept_escort, 'step': 'A:x:Mesc'}, mem)


def test_a_kept_escort_plan_row_keeps_its_permission_and_deploy_selects_him():
    order = {'step': 'A:x:Mesc', 'local_step': 'Mesc', 'general': 'ショコラ',
             'source': HOME8, 'target': HUB8, 'cards': [], 'after': None,
             'purpose': 'move', 'hero_escort_move': True,
             'note': '暫定: 主人公を追ってショコラを移動'}
    mem = deploy_memory(order, {HOME8: ['ショコラ', 'バゲット', 'マフィン'],
                                HUB8: ['どうし', 'バタール']})
    assert rta_chart.kept_hub_transfer(mem, order)
    assert orders._ready(order, mem)
    actions = p.deploy_step(general_list(['ショコラ', 'バゲット', 'マフィン']), mem)
    assert actions == [p.pad('a')]
    assert not [r for r in mem['_records']
                if r.get('decision') == 'kept_egg_general_hold']


def test_kept_generals_left_behind_move_to_the_hub_after_the_hero_arrives():
    mem = memory8({HOME8: ['バゲット', 'ショコラ', 'マフィン'],
                   HUB8: ['どうし', 'バタール'], 'おだわら': ['ヴィーナス'],
                   'ながはま': ['アルテミス']}, month='5-5', tick=5000)
    cands = list(replan.interim_candidates(mem).values())
    follows = [o for o in cands if o.get('hero_hub_follow') is True]
    assert {o['general'] for o in follows} == {'ショコラ', 'バゲット'}
    assert all(o['source'] == HOME8 and o['target'] == HUB8 and o['purpose'] == 'move'
               for o in follows)
    assert all(rta_chart.kept(o['general']) for o in follows)
    # one resident keeps the castle: マフィン stays
    assert 'マフィン' not in {o['general'] for o in follows}


def test_kept_generals_do_not_follow_before_the_hero_stands_at_the_hub():
    mem = memory8({HOME8: ['どうし', 'バゲット', 'ショコラ', 'ゼウス'],
                   HUB8: ['バタール'], 'おだわら': ['ヴィーナス'],
                   'ながはま': ['アルテミス']})
    cands = list(replan.interim_candidates(mem).values())
    assert not [o for o in cands if o.get('hero_hub_follow') is True]


def test_a_kept_follow_plan_row_keeps_its_permission_and_deploy_selects_him():
    order = {'step': 'A:x:Mfol', 'local_step': 'Mfol', 'general': 'バゲット',
             'source': HOME8, 'target': HUB8, 'cards': [], 'after': None,
             'purpose': 'move', 'hero_hub_follow': True,
             'note': '暫定: 主人公を追ってバゲットを移動'}
    mem = deploy_memory(order, {HOME8: ['バゲット', 'マフィン'],
                                HUB8: ['どうし', 'バタール']})
    assert rta_chart.kept_hub_transfer(mem, order)
    assert orders._ready(order, mem)
    actions = p.deploy_step(general_list(['バゲット', 'マフィン']), mem)
    assert actions == [p.pad('a')]
    assert not [r for r in mem['_records']
                if r.get('decision') == 'kept_egg_general_hold']


def test_a_kept_move_without_the_hero_hub_flag_is_still_held():
    order = {'step': 'A:x:Mbad', 'local_step': 'Mbad', 'general': 'バゲット',
             'source': HOME8, 'target': HUB8, 'cards': [], 'after': None,
             'purpose': 'move', 'note': '通常移動'}
    mem = deploy_memory(order, {HOME8: ['バゲット', 'マフィン'],
                                HUB8: ['どうし', 'バタール']})
    assert not rta_chart.kept_hub_transfer(mem, order)
    actions = p.deploy_step(general_list(['バゲット', 'マフィン']), mem)
    assert actions == [p.pad('b'), p.pad('b')]
    assert [r for r in mem['_records']
            if r.get('decision') == 'kept_egg_general_hold']


def test_the_plan_build_keeps_the_kept_follow_permission():
    mem = memory8({HOME8: ['バゲット', 'ショコラ', 'マフィン'],
                   HUB8: ['どうし', 'バタール'], 'おだわら': ['ヴィーナス'],
                   'ながはま': ['アルテミス']}, month='5-5', tick=5000)
    state = mem.setdefault('chart_adjust', {})
    replan._mechanical_chart(mem, state, 'a' * 16, 'b' * 64)
    plan = _plan_region(mem)['chart_plan']
    rows = [o for o in plan['orders'] if o.get('hero_hub_follow') is True]
    assert len(rows) == 2
    assert all(rta_chart.kept_hub_transfer(mem, o) for o in rows)
    assert all(orders._ready(o, mem) for o in rows)


def test_an_in_flight_march_does_not_hold_kept_hub_transfers():
    order = {'step': 'A:x:Mfol', 'local_step': 'Mfol', 'general': 'バゲット',
             'source': HOME8, 'target': HUB8, 'cards': [], 'after': None,
             'purpose': 'move', 'hero_hub_follow': True, 'note': 'x'}
    mem = memory8({HOME8: ['バゲット', 'マフィン'], HUB8: ['どうし', 'バタール']},
                  month='5-5', tick=5000)
    mem['rta_marches'] = {'ヴィーナス': {'target': 'えど', 'due': 100}}
    assert not rta_chart.hands_off(mem, order)
    assert orders._ready(order, mem)


def test_ch12_sequence_can_pick_a_kept_general_as_escort():
    chapter = 12
    home, hub = chart.home_castle(chapter), chart.hero_hub(chapter)
    normal = [c for c in chart.castles(chapter) if not chart.is_boss_castle(c)]
    garrison = {c: [f'守り{c}'] for c in normal if c != home}
    garrison[home] = ['どうし', 'g1', 'g2', 'g3', 'ショコラ']
    garrison[hub] = ['h1']
    mem = {'chapter': chapter, 'month': '50-8', 'tick': 1000, '_records': [],
           'captured': list(normal), 'lost': [], 'egg_types': {}, 'egg_uses': {},
           'house_eggs': {}, 'orders': {}}
    _world(mem)['garrison'] = garrison
    _world(mem)['sorties'] = {}
    cands = list(replan.interim_candidates(mem).values())
    escorts = [o for o in cands if o.get('hero_escort_move') is True]
    assert any(o['general'] == 'ショコラ' and rta_chart.kept(o['general']) for o in escorts)
    hero = next(o for o in cands if o.get('hero_hub_move') is True)
    assert max(cands.index(o) for o in escorts) < cands.index(hero)


def test_chapter_9_never_moves_a_kept_general():
    """Owner 2026-12-27: chapter 9 is the exception; kept stay put there."""
    chapter = 9
    road = list(chart.corridor(chapter) or ())
    captured = road[:3]
    garrison = {c: [f'g{i}'] for i, c in enumerate(captured)}
    garrison[road[0]] = ['どうし', 'バゲット', 'ショコラ', 'ゼウス', 'ヴィーナス']
    garrison[road[1]] = ['バゲット', 'タオ守']
    mem = {'chapter': chapter, 'month': '9-1', 'tick': 1000, '_records': [],
           'captured': captured, 'lost': [], 'egg_types': {}, 'egg_uses': {},
           'house_eggs': {}, 'orders': {}, 'general_location_unknown': []}
    _world(mem)['garrison'] = garrison
    _world(mem)['sorties'] = {}
    cands = list(replan.interim_candidates(mem).values())
    assert cands
    assert not [o for o in cands if rta_chart.kept(o.get('general'))]
    from docich.hanjuku_speedrun.hanjuku.flows import deploy as deploy_flow
    order = {'step': 'A:x:Mch9', 'general': replan.MOVE_ANY_GENERAL, 'source': road[1],
             'target': road[2], 'cards': [], 'after': None, 'purpose': 'move',
             'source_probe': True, 'corridor': True, 'note': 'x'}
    mem.update(active=order['step'], orders={order['step']: 'pending'}, picked=[],
               chart_plan={'orders': [order]})
    kept_actions = deploy_flow._cursor_order_pick(
        general_list(['バゲット', 'ゼウス', 'どうし']), mem, order)
    # The cursor stands on the kept バゲット: one row down, then A on ゼウス
    # (v2445 sends the weakest who may leave in the same input).
    assert [a['buttons'] for a in kept_actions if a.get('type') == 'pad'] == [['down'], ['a']]
    assert _plan_region(mem)['general_override'] == {order['step']: 'ゼウス'}
    assert _plan_region(mem)['sortie_general'] == {order['step']: 'ゼウス'}
    assert deploy_flow._cursor_take(
        general_list(['バゲット', 'ゼウス', 'どうし']), mem, order, 'バゲット',
        ['バゲット', 'ゼウス', 'どうし']) is None
    # Only the hero and kept generals: the cursor pick offers nobody.
    mem2 = dict(mem)
    mem2['_records'] = []
    mem2['cursor_pick_downs'] = {}
    assert deploy_flow._cursor_order_pick(
        general_list(['バゲット', 'どうし']), mem2, order) is None
    for flag in ('hero_escort_move', 'hero_hub_follow'):
        flagged = {'general': 'バゲット', 'source': road[1], 'target': road[2],
                   'cards': [], 'purpose': 'move', flag: True, 'note': 'x'}
        assert not rta_chart.kept_hub_transfer(mem, flagged)
        assert not replan._kept_hub_escort_allowed(mem, 'バゲット')
