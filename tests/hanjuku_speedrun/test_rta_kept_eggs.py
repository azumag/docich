"""v2297: まねっこ・カボチャ・スロット holders stay home, uncounted; an egg holder meets the box first."""
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun import hanjuku_policy as p
from docich.hanjuku_speedrun.hanjuku.flows import battle
from docich.hanjuku_speedrun.hanjuku.state.regions import world
from docich.hanjuku_speedrun.hanjuku.strategy import economy, orders, replan, rta_chart

KEPT = {'シフォン', 'ミモザ', 'ショコラ', 'マリボー', 'ブリー', 'ランプータン', 'バランタイン',
        'エピィ', 'バゲット', 'マフィン'}


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def memory(names):
    mem = {'chapter': 11, 'captured': ['アルマムーン', 'タタール'], 'gold': 5000, '_records': []}
    world(mem)['garrison'] = {'タタール': list(names), 'アルマムーン': [p.NAME]}
    return mem


def test_the_kept_generals_are_the_holders_of_the_three_eggs(monkeypatch):
    from docich.hanjuku_speedrun.hanjuku_reference import GENERAL_STATS
    assert {n for n in GENERAL_STATS if rta_chart.kept(n)} == KEPT
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    assert not rta_chart.kept('シフォン')


def test_no_picker_takes_one():
    names = ['シフォン', 'グレイ', 'ラズベリー']
    mem = memory(names)
    assert replan._spares(names) == ['グレイ', 'ラズベリー']
    assert 'シフォン' not in orders._hero_alternatives(mem, names)
    assert rta_chart._pick(mem, rta_chart.ANY, ['シフォン'], set()) is None


def test_a_plan_leaves_them_and_the_last_other_guard_at_home():
    def senders(names):
        return {o.get('general') for o in replan.interim_candidates(memory(names)).values()}
    assert not {'シフォン', 'グレイ'} & senders(['シフォン', 'グレイ'])
    assert 'シフォン' not in senders(['シフォン', 'グレイ', 'ラズベリー'])


def test_a_read_only_roster_probe_survives_where_a_sortie_does_not():
    order = {'general': 'グレイ', 'source': 'タタール', 'target': 'ボイルド', 'cards': [],
             'after': None, 'purpose': 'attack'}
    probe = {**order, 'general': replan.MOVE_ANY_GENERAL, 'source_probe': True, 'roster_probe': True}
    mem = memory(['シフォン', 'グレイ'])
    plan = rta_chart.arrange(mem, {'sortie': order, 'probe_stuck_1': probe},
                             {'owned': mem['captured'], 'garrison': world(mem)['garrison']})
    assert [o for o in plan.values() if o.get('roster_probe') is True]
    assert not [o for o in plan.values() if o.get('source') == 'タタール' and o.get('roster_probe') is not True]


def test_the_last_other_general_does_not_leave_a_kept_one_alone():
    """Guard-free chapters may empty a castle, but not onto a kept general alone."""
    mem = {'chapter': 10, 'captured': ['マカリア'], 'gold': 5000, '_records': []}
    world(mem)['garrison'] = {'マカリア': ['ショコラ', 'ゼウス', 'ココット']}
    first, = [{**o, 'step': f'I:{n}'} for n, o in replan.interim_candidates(mem).items()
              if o['source'] == 'マカリア']
    second = {**first, 'step': 'I:second', 'general': 'ココット'}
    # Both are planned: one that has to wait does not take the other's turn.
    assert orders._ready(first, mem) and orders._ready(second, mem)
    world(mem)['garrison']['マカリア'].remove(first['general'])
    assert not orders._ready(second, mem)
    assert not rta_chart.last_beside_kept(mem, {**second, 'roster_probe': True})
    assert not rta_chart.last_beside_kept(mem, {**second, 'general': p.NAME, 'purpose': 'move'})
    world(mem)['garrison']['マカリア'].remove('ショコラ')
    assert not rta_chart.last_beside_kept(mem, second)          # nobody kept: it may be emptied


def test_the_hiring_goal_grows_by_their_number(monkeypatch):
    monkeypatch.setattr(economy, '_uncapped_recruit_target', lambda mem: 32)
    assert economy._recruit_target(memory(['グレイ', 'ラズベリー'])) == 20
    assert economy._recruit_target(memory(['グレイ', 'シフォン', 'エピィ'])) == 22


@pytest.mark.parametrize('enemy,side,kit,early', [
    ('ラクレット', 'attack', ['グリンボー'], True), ('ラクレット', None, ['ファバード'], True),
    ('ラクレット', 'defense', ['グリンボー'], False), ('ラクレット', 'attack', [], False)])
def test_the_box_is_opened_from_the_first_panel_against_an_egg(monkeypatch, enemy, side, kit, early):
    monkeypatch.setattr(battle, '_battle_context', lambda mem, ally: {'side': side, 'step': 'x'})
    monkeypatch.setattr(battle, '_resolve_opening_kit', lambda mem, cur: (kit, 'x'))
    panel = SimpleNamespace(ally='グレイ', enemy=enemy, ally_hp=60, enemy_hp=36)
    assert battle._opening_b_preempt_wanted({'chapter': 11}, panel) is early


def test_the_boss_wave_names_everybody_who_may_leave():
    """g1841 2026-12-25 17:26: タタール had seven to spare and the plan named one of them."""
    from docich.hanjuku_speedrun import hanjuku_chart as chart
    army = ['グリッシーニ', 'セミヨン', 'ローズマリー', 'デーメーテール', 'ラクレット', 'ギー', 'マサラ', 'ショコラ']
    mem = memory([chart.HERO, *army])
    world(mem)['garrison']['アルマムーン'] = []
    mem['captured'] = [c for c in chart.castles(11) if not chart.is_boss_castle(c)]
    mem['rta_boss_open'] = 11
    sent = [o['general'] for o in replan.interim_candidates(mem).values()
            if o['source'] == 'タタール' and o['target'] == chart.boss_castle(11) and o['general'] in army]
    assert len(set(sent)) == len(sent) == 5 and 'ショコラ' not in sent      # two guards and the kept egg stay


def test_boss_alternatives_never_name_a_kept_general():
    """A boss roster read must not put ランプータン back into the candidate list."""
    from docich.hanjuku_speedrun import hanjuku_chart as chart
    mem = memory(['ランプータン', 'ショコラ'])
    boss = {'target': chart.boss_castle(11), 'source': 'タタール', 'purpose': 'attack'}
    assert orders._order_hero_alternatives(boss, mem, ['ランプータン', 'ショコラ']) == []
    assert orders._order_hero_alternatives(boss, mem, ['ランプータン', 'ヴィーナス']) == ['ヴィーナス']
    assert orders._boss_companion_source(boss, mem) is None


def test_a_boss_roster_probe_never_selects_a_kept_general():
    """The read-only boss probe's list can show only a kept general; hold, do not send."""
    from docich.hanjuku_speedrun import hanjuku_chart as chart
    from docich.hanjuku_speedrun.hanjuku_font import TextLine
    from docich.hanjuku_speedrun.hanjuku_screen import Screen
    from docich.hanjuku_speedrun.hanjuku.state.regions import plan as _plan_region
    names = ['ランプータン', 'どうし']
    order = {'step': 'I:boss-probe:1', 'general': replan.MOVE_ANY_GENERAL,
             'source': 'タタール', 'target': chart.boss_castle(11),
             'purpose': 'attack', 'cards': [], 'after': None,
             'source_probe': True, 'note': 'test'}
    mem = memory(names)
    mem.update(active=order['step'], orders={}, launched_orders={order['step']: order},
               tick=100, house_eggs={}, general_location_unknown=[])
    screen = Screen(lines=[TextLine(39 + 16 * i, tuple((144 + 8 * j, c) for j, c in enumerate(name)))
                           for i, name in enumerate(names)],
                    hand=(122, 33, 139, 45), text=''.join(names), kind='general_list')
    assert p.deploy_step(screen, mem) == [p.pad('b'), p.pad('b')]
    assert not (_plan_region(mem).get('sortie_general') or {})
    assert mem['_records'][-1]['decision'] == 'boss_companion_required'


def test_a_stale_boss_order_naming_a_kept_general_is_held():
    from docich.hanjuku_speedrun import hanjuku_chart as chart
    from docich.hanjuku_speedrun.hanjuku_font import TextLine
    from docich.hanjuku_speedrun.hanjuku_screen import Screen
    from docich.hanjuku_speedrun.hanjuku.state.regions import plan as _plan_region
    names = ['ランプータン', 'どうし']
    order = {'step': 'I:boss-stale:1', 'general': 'ランプータン',
             'source': 'タタール', 'target': chart.boss_castle(11),
             'purpose': 'attack', 'cards': [], 'after': None, 'note': 'test'}
    mem = memory(names)
    mem.update(active=order['step'], orders={}, launched_orders={order['step']: order},
               tick=100, house_eggs={}, general_location_unknown=[])
    screen = Screen(lines=[TextLine(39 + 16 * i, tuple((144 + 8 * j, c) for j, c in enumerate(name)))
                           for i, name in enumerate(names)],
                    hand=(122, 33, 139, 45), text=''.join(names), kind='general_list')
    assert p.deploy_step(screen, mem) == [p.pad('b'), p.pad('b')]
    assert not (_plan_region(mem).get('sortie_general') or {})
    assert mem['_records'][-1]['decision'] == 'kept_egg_general_hold'


# g2025 ch4, 2026-12-31 22:15-22:30: an adjusted chart named エピィ for a king.
# Deploy backed out of the castle menu nine times, and because the order still
# read as startable nothing replaced it: no sortie left for twenty minutes.
KING = '四季王城(北西)'
NAMED = {'step': 'A:ed67654f:J6', 'local_step': 'J6', 'general': 'エピィ', 'source': 'ビクトリア',
         'target': KING, 'cards': ['クースカン'], 'after': None}


def king_memory():
    from docich.hanjuku_speedrun import hanjuku_chart as chart
    castles = list(chart.castles(4))
    mem = {'chapter': 4, 'captured': castles, 'gold': 600, 'tick': 14000, '_records': [],
           'season_sites': {s: {'state': 'open', 'chapter': 4} for s in chart.boss_sites(4)}}
    world(mem)['garrison'] = {c: [] for c in castles}
    world(mem)['garrison']['ビクトリア'] = [p.NAME, 'エピィ', 'ココット', 'ガルバンゾー']
    mem['plan'] = {'chart_plan': {'request_id': 'ed67654ff24d13ac', 'source': 'llm:test',
                                  'orders': [dict(NAMED)]},
                   'orders': {NAMED['step']: 'pending'}}
    return mem


def test_an_order_deploy_would_refuse_is_not_startable():
    mem = king_memory()
    assert orders.order_start_blocker(NAMED, mem) == 'kept_egg_general'
    assert not orders._ready(NAMED, mem)
    other = {**NAMED, 'step': 'A:x:J1', 'general': 'ココット'}
    assert orders.order_start_blocker(other, mem) != 'kept_egg_general'
    mem['plan']['general_override'] = {'A:x:J1': 'エピィ'}
    assert orders.order_start_blocker(other, mem) == 'kept_egg_general'
    mem['plan']['orders'][NAMED['step']] = 'launched'       # already walking: reconciliation owns it
    assert orders._ready_gate(NAMED, mem) != 'kept_egg_general'


def test_a_stored_plan_that_names_one_no_longer_blocks_the_next_sortie():
    mem = king_memory()
    replan._off_chart(mem)
    order = orders.next_order(mem)
    assert order and order['target'].startswith('四季王城')
    assert order['general'] not in KEPT


def test_an_adjusted_chart_is_refused_before_it_is_adopted():
    from docich.hanjuku_speedrun import hanjuku_chart_adjust as adjust
    request = {'chapter': 4, 'garrison': {'ビクトリア': [p.NAME, 'エピィ', 'ココット']}}
    assert adjust.startable(NAMED, request) == 'special_egg_general_kept'
    assert adjust.startable({**NAMED, 'general': 'ココット'}, request) is None
    hub = {**NAMED, 'purpose': 'move', 'target': 'アルカ'}
    assert adjust.startable(hub, request) == 'special_egg_general_kept'
    assert adjust.startable({**hub, 'hero_escort_move': True}, request) != 'special_egg_general_kept'
