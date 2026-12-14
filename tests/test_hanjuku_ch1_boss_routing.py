"""第1話の直接行軍不可 leg とボス前線の防衛逆流の回帰テスト。"""
import pytest

from docich import hanjuku_chart as chart
from docich.hanjuku.flows import deploy as deploy_flow
from docich.hanjuku.strategy import orders, replan, routes
from docich.hanjuku.state.regions import plan as _plan_region
from docich.hanjuku_font import TextLine
from docich.hanjuku_screen import Screen, classify_text, joined

HOME = 'アルマムーン'
BOSS = 'けっかい'
BLOCKED = ('アルマムーン', 'ナキューメラ', 'ジョンリギ')
NORMAL1 = [c for c in chart.castles(1)
           if c != HOME and not chart.is_boss_castle(c)]
OWNED1 = {HOME, *NORMAL1}


@pytest.fixture(autouse=True)
def _mechanical_plan(monkeypatch):
    monkeypatch.delenv('DOCICH_HANJUKU_SPEEDRUN_CHART', raising=False)


def mem_ch1(garrison, captured=None, **extra):
    mem = {'chapter': 1, 'month': '20-1', 'tick': 100,
           'captured': list(NORMAL1) if captured is None else captured,
           'lost': [], 'orders': {}, '_records': [],
           'world': {'garrison': garrison, 'sorties': {}},
           'house_eggs': {}, 'general_location_unknown': []}
    mem.update(extra)
    return mem


def full_garrison1(rows):
    return {c: list(rows.get(c, ())) for c in OWNED1}


def test_boss_frontier_never_donates_back_to_home_ch1():
    garrison = full_garrison1({
        HOME: ['どうし', 'セルリアク'],
        'スペンソニア': ['ゼウス', 'ポセイドン'],
        'キカンドン': ['K'], 'ナキューメラ': ['N'], 'ジョンリギ': ['J'],
        'ゴーメン': ['G'], 'カストーラ': ['C']})
    mem = mem_ch1(garrison)
    moves = replan._defense_rebalance(mem, set(OWNED1), set(), set())
    assert not any(o['target'] == HOME and o['source'] == 'スペンソニア'
                   for o in moves)
    assert not any(o['target'] == HOME for o in moves)


def test_boss_frontier_never_donates_back_to_home_in_another_chapter():
    chapter = 2
    normal = [c for c in chart.castles(chapter)
              if c != HOME and not chart.is_boss_castle(c)]
    garrison = {c: [f'守り{c}'] for c in normal}
    garrison[HOME] = ['どうし', 'セルリアク']
    garrison['スペランザ'] = ['ゼウス', 'ポセイドン']   # boss nearest and chart boss source
    mem = {'chapter': chapter, 'month': '20-1', 'tick': 100,
           'captured': list(normal), 'lost': [], 'orders': {}, '_records': [],
           'world': {'garrison': garrison, 'sorties': {}},
           'house_eggs': {}, 'general_location_unknown': []}
    moves = replan._defense_rebalance(mem, {HOME, *normal}, set(), set())
    assert not any(o['target'] == HOME and o['source'] == 'スペランザ'
                   for o in moves)
    assert not any(o['target'] == HOME for o in moves)


def test_defense_rebalance_is_behind_every_boss_wave():
    garrison = full_garrison1({
        HOME: ['どうし', 'セルリアク'],
        'スペンソニア': ['ソーピニヨン', 'シナモン', 'チコリ'],
        'キカンドン': ['ゼウス', 'ポセイドン'],
        'ナキューメラ': ['N'], 'ジョンリギ': ['J'],
        'ゴーメン': ['G'], 'カストーラ': ['C']})
    # キカンドン の2将軍は卵使用回数ゼロ実測済みなのでボス波には使われず、
    # 防衛リバランスのドナーとしてだけ残る。
    mem = mem_ch1(garrison, general_statuses={'statuses': {
        'ゼウス': {'hp': 85, 'egg': 'ワンダーエッグ', 'uses': 0},
        'ポセイドン': {'hp': 85, 'egg': 'ベビーエッグ', 'uses': 0}}})
    candidates = list(replan.interim_candidates(mem).values())
    boss_indices = [i for i, o in enumerate(candidates)
                    if o.get('target') == BOSS and o.get('purpose') == 'attack']
    defense_indices = [i for i, o in enumerate(candidates)
                       if o.get('defense_rebalance') is True]
    assert len(boss_indices) >= 2, candidates
    assert defense_indices, candidates
    assert max(boss_indices) < defense_indices[0]


@pytest.mark.parametrize('source', BLOCKED)
def test_ch1_blocked_sources_cannot_march_directly_to_the_boss(source):
    mem = mem_ch1({})
    attack = {'purpose': 'attack', 'target': BOSS}
    assert routes.allowed(mem, source, BOSS) is False
    assert routes.transfer_allowed(mem, source, BOSS) is False
    assert routes.order_allowed(mem, attack, source) is False
    probe = {'purpose': 'attack', 'target': BOSS, 'roster_probe': True}
    assert routes.order_allowed(mem, probe, source) is True
    assert routes.allowed(mem, 'スペンソニア', BOSS) is True
    assert routes.order_allowed(mem, attack, 'スペンソニア') is True


def test_boss_waves_and_probes_never_use_the_blocked_sources():
    garrison = full_garrison1({
        HOME: ['どうし', 'ゼウス', 'ポセイドン', 'アテナ'],
        'ナキューメラ': ['ヴィーナス', 'ココット', 'クミン'],
        'ジョンリギ': ['ソーピニヨン', 'シナモン', 'チコリ'],
        'キカンドン': [], 'ゴーメン': [], 'スペンソニア': [], 'カストーラ': []})
    candidates = list(replan.interim_candidates(mem_ch1(garrison)).values())
    assert not [o for o in candidates if o.get('target') == BOSS]


def test_companion_and_ready_reject_blocked_boss_sources():
    garrison = full_garrison1({
        HOME: ['どうし', 'ゼウス', 'ポセイドン'],
        'ナキューメラ': ['ヴィーナス', 'アテナ'],
        'ジョンリギ': ['ヴィーナス', 'アテナ'],
        'スペンソニア': ['ヴィーナス', 'アテナ']})
    mem = mem_ch1(garrison)
    base = {'step': '1-B1-test', 'general': 'どうし', 'source': HOME,
            'target': BOSS, 'purpose': 'attack', 'cards': [], 'after': None}
    assert orders._boss_companion_source(base, mem) == 'スペンソニア'
    for source in BLOCKED:
        assert orders._ready(dict(base, source=source), mem) is False
    assert orders._ready(dict(base, source='スペンソニア'), mem) is True


def _empty_general_list_screen():
    def line(y, x, word):
        return TextLine(y, tuple((x + 8 * i, ch) for i, ch in enumerate(word)))
    lines = [line(31, 64, 'しゅつげき'), line(39, 136, 'しょうぐんは'),
             line(47, 64, 'ステータス'), line(79, 152, 'おりません……')]
    screen = Screen(lines=lines, hand=None, text=joined(lines), kind='unknown')
    screen.kind = classify_text(screen)
    return screen


def test_deploy_source_fallback_does_not_create_the_blocked_home_leg():
    step = 'T:spensonia'
    order = {'step': step, 'general': 'ココット', 'source': 'ジョンリギ',
             'target': 'スペンソニア', 'purpose': 'attack', 'cards': [], 'after': None}
    captured = [c for c in NORMAL1 if c != 'スペンソニア']
    mem = mem_ch1({}, captured=captured,
                  active=step, chart_plan={'orders': [order]})
    _plan_region(mem)['orders'] = {step: 'pending'}
    actions = deploy_flow.deploy_step(_empty_general_list_screen(), mem)
    assert actions == [deploy_flow.pad('b')]
    assert step not in (_plan_region(mem).get('source_override') or {})
    assert _plan_region(mem)['orders'][step] == 'failed'
    assert not [r for r in mem['_records'] if r.get('decision') == 'order_source_changed']


def test_alma_to_spensonia_is_rejected_and_the_jonrigi_relay_is_planned():
    captured = [c for c in NORMAL1 if c != 'スペンソニア']
    garrison = full_garrison1({
        HOME: ['どうし', 'ゼウス', 'ポセイドン', 'アテナ'],
        'キカンドン': ['K'], 'ナキューメラ': ['N'],
        'ジョンリギ': ['ココット', 'シナモン'],
        'ゴーメン': ['G'], 'カストーラ': ['C']})
    mem = mem_ch1(garrison, captured=captured)
    attack = {'purpose': 'attack', 'target': 'スペンソニア'}
    move = {'purpose': 'move', 'target': 'スペンソニア'}
    assert routes.allowed(mem, HOME, 'スペンソニア') is False
    assert routes.transfer_allowed(mem, HOME, 'スペンソニア') is False
    assert routes.order_allowed(mem, attack, HOME) is False
    assert routes.order_allowed(mem, move, HOME) is False

    candidates = list(replan.interim_candidates(mem).values())
    assert not [o for o in candidates
                if o.get('source') == HOME and o.get('target') == 'スペンソニア']
    assert any(o.get('purpose') == 'move'
               and (o.get('source'), o.get('target')) == (HOME, 'ジョンリギ')
               for o in candidates)
    assert any(o.get('purpose') == 'attack'
               and (o.get('source'), o.get('target')) == ('ジョンリギ', 'スペンソニア')
               for o in candidates)


def test_post_conquest_boss_relay_then_boss_attack_has_priority_once_manned():
    base = {
        HOME: ['どうし', 'ゼウス', 'ポセイドン', 'アテナ'],
        'キカンドン': ['K'], 'ナキューメラ': ['N'],
        'ジョンリギ': ['ココット', 'シナモン'],
        'ゴーメン': ['G'], 'カストーラ': ['C']}
    thin = mem_ch1(full_garrison1({**base, 'スペンソニア': ['ソーピニヨン']}))
    thin_candidates = list(replan.interim_candidates(thin).values())
    assert any(o.get('purpose') == 'move'
               and (o.get('source'), o.get('target')) in {
                   ('ジョンリギ', 'スペンソニア'), (HOME, 'ジョンリギ')}
               for o in thin_candidates)
    assert not [o for o in thin_candidates
                if o.get('source') == HOME and o.get('target') == 'スペンソニア']

    manned = mem_ch1(full_garrison1({
        **base, 'スペンソニア': ['ソーピニヨン', 'シナモン']}))
    manned_candidates = list(replan.interim_candidates(manned).values())
    assert manned_candidates
    first = manned_candidates[0]
    # 主人公移動は先行移動の後に並ぶ（先行は卵持ちのゼウスだけ。ポセイドンは卵なし）。
    assert first.get('hero_escort_move') is True
    hero_index = next(i for i, o in enumerate(manned_candidates)
                      if o.get('hero_hub_move') is True)
    assert all(i < hero_index for i, o in enumerate(manned_candidates)
               if o.get('hero_escort_move') is True)
    boss_wave = manned_candidates[hero_index + 1]
    assert (boss_wave.get('source'), boss_wave.get('target'), boss_wave.get('purpose')) == (
        'スペンソニア', BOSS, 'attack')


def test_mechanical_boss_plan_relays_hero_via_jonrigi_instead_of_direct_spensonia():
    from docich.hanjuku.state.regions import plan as _plan_region
    mem = mem_ch1(full_garrison1({
        HOME: ['どうし', 'ゼウス', 'アテナ'],
        'ジョンリギ': ['ココット'],
        'スペンソニア': ['ソーピニヨン'],
    }))
    assert replan._mechanical_boss_plan(mem, 'rid1') is True
    plan_orders = _plan_region(mem)['chart_plan']['orders']
    moves = [(o['source'], o['target']) for o in plan_orders if o.get('purpose') == 'move']
    assert (HOME, 'スペンソニア') not in moves
    assert moves == [(HOME, 'ジョンリギ'), ('ジョンリギ', 'スペンソニア')]
    first_move = plan_orders[0]
    assert routes.order_allowed(mem, first_move, HOME) is True
    assert orders._ready(first_move, mem) is True


def test_give_up_source_fails_instead_of_falling_back_to_blocked_home_in_ch1():
    from docich.hanjuku.state.regions import plan as _plan_region
    boss_order = next(o for o in chart.all_orders(1) if chart.is_boss_castle(o['target']))
    mem = mem_ch1(full_garrison1({
        HOME: ['どうし', 'ゼウス', 'アテナ'],
        'スペンソニア': ['ソーピニヨン', 'シナモン'],
    }))
    _plan_region(mem)['orders'] = {boss_order['step']: 'pending'}
    _plan_region(mem)['active'] = boss_order['step']
    orders._give_up_source(mem, boss_order)
    assert boss_order['step'] not in (_plan_region(mem).get('source_override') or {})
    assert _plan_region(mem)['orders'][boss_order['step']] == 'failed'

    spensonia_attack = {
        'step': '1-C2', 'general': 'ココット', 'source': 'ジョンリギ',
        'target': 'スペンソニア', 'cards': [], 'after': None, 'purpose': 'attack',
    }
    mem2 = mem_ch1(
        {HOME: ['どうし', 'ゼウス', 'アテナ'], 'ジョンリギ': ['ココット', 'シナモン']},
        captured=['キカンドン', 'ナキューメラ', 'ジョンリギ', 'ゴーメン', 'カストーラ'],
    )
    _plan_region(mem2)['orders'] = {spensonia_attack['step']: 'pending'}
    _plan_region(mem2)['active'] = spensonia_attack['step']
    orders._give_up_source(mem2, spensonia_attack)
    assert spensonia_attack['step'] not in (_plan_region(mem2).get('source_override') or {})
    assert _plan_region(mem2)['orders'][spensonia_attack['step']] == 'failed'
