"""owner 2026-11-28: 第4話のボス（四季王城 x4）はアルマムーンから直接行けない。"""
from docich.hanjuku.strategy import routes


def _mem(chapter=4):
    return {'chapter': chapter, 'world': {'garrison': {}}, 'captured': ['アルマムーン', 'アルカ']}


def test_armamoon_cannot_reach_any_chapter_four_boss_directly():
    for boss in ('四季王城(北西)', '四季王城(北東)', '四季王城(南西)', '四季王城(南東)'):
        assert routes.allowed(_mem(), 'アルマムーン', boss) is False, boss


def test_another_castle_can_reach_the_chapter_four_boss():
    assert routes.allowed(_mem(), 'アルカ', '四季王城(北西)') is True
    assert routes.allowed(_mem(), 'ネクスドリア', '四季王城(南東)') is True


def test_non_boss_legs_stay_allowed():
    assert routes.allowed(_mem(), 'アルマムーン', 'ビクトリア') is True




def test_maracobia_victoria_is_blocked_in_both_directions_for_attack_and_move():
    mem = _mem()
    mem['captured'] = ['アルマムーン', 'ビクトリア', 'マラコビア']
    for source, target in (('マラコビア', 'ビクトリア'), ('ビクトリア', 'マラコビア')):
        assert routes.allowed(mem, source, target) is False, (source, target)
        assert routes.transfer_allowed(mem, source, target) is False, (source, target)
        assert routes.order_allowed(mem, {'purpose': 'attack', 'target': target}, source) is False
        assert routes.order_allowed(mem, {'purpose': 'move', 'target': target}, source) is False


def test_maracobia_victoria_transfer_relays_through_armamoon():
    mem = _mem()
    mem['captured'] = ['アルマムーン', 'ビクトリア', 'マラコビア']
    owned = set(mem['captured'])
    assert routes.transfer_hop(mem, 'ビクトリア', 'マラコビア', owned) == 'アルマムーン'
    assert routes.transfer_hop(mem, 'マラコビア', 'ビクトリア', owned) == 'アルマムーン'


def test_armamoon_to_each_hub_candidate_stays_allowed():
    mem = _mem()
    assert routes.allowed(mem, 'アルマムーン', 'ビクトリア') is True
    assert routes.allowed(mem, 'アルマムーン', 'マラコビア') is True
    assert routes.transfer_allowed(mem, 'アルマムーン', 'ビクトリア') is True
    assert routes.transfer_allowed(mem, 'アルマムーン', 'マラコビア') is True


def test_chapter_one_rule_is_unchanged():
    mem = _mem(1)
    assert routes.allowed(mem, 'アルマムーン', 'スペンソニア') is False
    assert routes.allowed(mem, 'アルマムーン', 'けっかい') is False

from docich import hanjuku_chart as chart
from docich.hanjuku.flows import deploy
from docich.hanjuku.strategy import orders, replan
from docich.hanjuku.state.regions import plan as _plan_region
from docich.hanjuku_font import TextLine
from docich.hanjuku_screen import Screen, classify_text, joined

BOSSES = ('四季王城(北西)', '四季王城(北東)', '四季王城(南西)', '四季王城(南東)')
DIAGONAL_BLOCKS = {
    ('アルカ', '四季王城(南東)'),
    ('ネクスドリア', '四季王城(北西)'),
    ('ミヒラギアン', '四季王城(北東)'),
    ('フヌイヌム', '四季王城(南西)'),
}
CANONICAL_SOURCES = {'ミヒラギアン', 'ネクスドリア', 'フヌイヌム', 'アルカ'}


def _attack(target):
    return {'purpose': 'attack', 'target': target, 'step': 'test', 'general': 'ゼウス'}


def test_diagonal_boss_legs_are_blocked_in_allowed_and_order_allowed():
    for source, target in sorted(DIAGONAL_BLOCKS):
        mem = _mem()
        mem['captured'] = [source]
        assert routes.allowed(mem, source, target) is False, (source, target)
        assert routes.order_allowed(mem, _attack(target), source) is False, (source, target)


def test_armamoon_order_allowed_is_blocked_for_every_boss():
    for boss in BOSSES:
        assert routes.order_allowed(_mem(), _attack(boss), 'アルマムーン') is False, boss


def test_non_diagonal_boss_legs_and_home_castle_moves_stay_allowed():
    mem = _mem()
    assert routes.allowed(mem, 'アルカ', '四季王城(北西)') is True
    assert routes.allowed(mem, 'ネクスドリア', '四季王城(南東)') is True
    assert routes.allowed(mem, 'ビクトリア', '四季王城(南西)') is True
    assert routes.order_allowed(mem, {'purpose': 'move', 'target': 'ミヒラギアン'}, 'アルマムーン') is True


def _season_memory(garrison):
    ordinary = [c for c in chart.CASTLE_NAMES[4] if c not in ('アルマムーン', 'ボス')]
    return {'chapter': 4, 'tick': 100, 'month': '46-1', 'captured': ordinary,
            'lost': [], 'orders': {}, '_records': [], 'garrison': garrison}


def _site_order(target):
    return next(o for o in chart.orders(4) if o['target'] == target)


def test_boss_companion_source_never_falls_back_to_home_or_a_diagonal_castle():
    mem = _season_memory({
        'アルマムーン': [chart.HERO, 'ゼウス', 'ココット'],
        'フヌイヌム': ['ミュスカデ', 'カペリーニ'],
    })
    assert orders._boss_companion_source(_site_order('四季王城(南西)'), mem) is None

    mem = _season_memory({
        'アルマムーン': [chart.HERO, 'ゼウス', 'ココット'],
        'ネクスドリア': ['アポロン', 'ブカティーニ'],
    })
    assert orders._boss_companion_source(_site_order('四季王城(北西)'), mem) is None


def test_boss_companion_source_still_uses_a_reachable_outer_castle():
    mem = _season_memory({'ミヒラギアン': ['アルテミス', 'ブカティーニ']})
    assert orders._boss_companion_source(_site_order('四季王城(南西)'), mem) == 'ミヒラギアン'


def test_follow_general_does_not_write_home_as_a_boss_source_override():
    mem = _season_memory({'アルマムーン': [chart.HERO, 'ゼウス', 'ココット']})
    order = dict(_site_order('四季王城(南西)'))
    orders._follow_general(mem, order, mem['garrison'], set(chart.castles(4)))
    assert _plan_region(mem).get('source_override', {}).get(order['step']) != 'アルマムーン'


def test_deploy_route_gate_cancels_home_or_diagonal_boss_sorties():
    order = dict(_site_order('四季王城(南西)'))
    order['purpose'] = 'attack'
    mem = {'chapter': 4, 'tick': 1, 'captured': ['アルマムーン'], 'orders': {}, '_records': [],
           'plan': {'orders': {}, 'source_override': {order['step']: 'アルマムーン'}}, 'world': {}}
    assert deploy._hold_unrouted_sortie(mem, order) == [deploy.pad('b'), deploy.pad('b')]
    assert _plan_region(mem)['orders'][order['step']] == 'pending'

    diagonal = dict(_site_order('四季王城(南東)'))
    diagonal['purpose'] = 'attack'
    mem = {'chapter': 4, 'tick': 1, 'captured': ['アルカ'], 'orders': {}, '_records': [],
           'plan': {'orders': {}, 'source_override': {diagonal['step']: 'アルカ'}}, 'world': {}}
    assert deploy._hold_unrouted_sortie(mem, diagonal) == [deploy.pad('b'), deploy.pad('b')]


def _staffed_chapter_memory(**extra):
    garrison = {
        'アルマムーン': [chart.HERO, 'ゼウス', 'ココット', 'アテナ'],
        'ミヒラギアン': ['アルテミス'], 'ネクスドリア': ['カペリーニ'],
        'フヌイヌム': ['ミュスカデ'], 'アルカ': ['キール'],
        'マラコビア': ['マラコ守備'], 'ビクトリア': ['ビクトリア守備'],
    }
    mem = _season_memory(garrison)
    mem.update(extra)
    return mem


def test_replan_reinforces_a_reachable_outer_boss_source_instead_of_home_attack():
    mem = _staffed_chapter_memory()
    candidates = list(replan.interim_candidates(mem).values())
    attacks = [o for o in candidates if o.get('purpose') == 'attack'
               and o.get('target') in chart.boss_sites(4)]
    assert not attacks
    reinforcements = [o for o in candidates if o.get('purpose') == 'move'
                      and o.get('source') == 'アルマムーン'
                      and o.get('target') in CANONICAL_SOURCES]
    assert reinforcements
    assert all((o['source'], o['target']) not in DIAGONAL_BLOCKS for o in reinforcements)


def test_reinforcement_prefers_sources_for_undefeated_sites():
    mem = _staffed_chapter_memory(
        boss_victories={'done': {'site': '四季王城(南西)', 'general': 'ゼウス'}},
        egg_types={g: 'かどまつエッグ'
                   for g in ('アルテミス', 'カペリーニ', 'ミュスカデ', 'キール')})
    candidates = list(replan.interim_candidates(mem).values())
    companion_moves = [o for o in candidates if o.get('purpose') == 'move'
                       and 'ボス出撃の同伴者' in (o.get('note') or '')]
    assert companion_moves
    assert all(o.get('target') != 'ミヒラギアン' for o in companion_moves)


def _empty_general_list_screen():
    def line(y, x, word):
        return TextLine(y, tuple((x + 8 * i, ch) for i, ch in enumerate(word)))
    lines = [line(31, 64, 'しゅつげき'), line(39, 136, 'しょうぐんは'),
             line(47, 64, 'ステータス'), line(79, 152, 'おりません……')]
    screen = Screen(lines=lines, hand=None, text=joined(lines), kind='unknown')
    screen.kind = classify_text(screen)
    return screen


def test_deploy_empty_boss_source_list_does_not_fallback_to_home():
    order = dict(_site_order('四季王城(南西)'))
    step = order['step']
    ordinary = [c for c in chart.CASTLE_NAMES[4] if c not in ('アルマムーン', 'ボス')]
    mem = {'chapter': 4, 'active': step, 'variant': 'chart',
           'orders': {step: 'pending'}, 'picked': [], '_records': [],
           'captured': ordinary,
           'plan': {'orders': {step: 'pending'}, 'chart_plan': {'orders': [order]}}}
    actions = deploy.deploy_step(_empty_general_list_screen(), mem)
    assert actions == [deploy.pad('b'), deploy.pad('b')]
    assert step not in (_plan_region(mem).get('source_override') or {})
    assert not [r for r in mem['_records'] if r.get('decision') == 'order_source_changed']


def test_follow_general_repairs_a_stale_home_source_override_to_a_legal_source():
    mem = _season_memory({'ミヒラギアン': ['アルテミス', 'ブカティーニ'],
                          'ネクスドリア': ['カペリーニ']})
    order = dict(_site_order('四季王城(南東)'))
    garrison = mem['garrison']
    _plan_region(mem)['source_override'] = {order['step']: 'アルマムーン'}
    orders._follow_general(mem, order, garrison, set(chart.castles(4)))
    assert _plan_region(mem)['source_override'][order['step']] == 'ミヒラギアン'
