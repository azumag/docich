"""Chapter 11's two halves are joined only by the central hub タタール.

Owner 2026-11-17: from the front castles (アルマムーン/チリベット/タプロベイン/
ジャンセニア/ゴンダル/マランマ) the back castles (クラボニア/トリフェ/
アエンタール/ネペンテ) cannot be reached; every back-half sortie has to start
from タタール. g1190 kept sending ゴンダル/マランマ/アルマムーン armies at
トリフェ/ネペンテ, so each one marched out and came back.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich import hanjuku_chart as chart
from docich.hanjuku.strategy.replan import interim_candidates

FRONT = ['チリベット', 'マランマ', 'ゴンダル', 'ジャンセニア', 'タプロベイン']
BACK = ['クラボニア', 'トリフェ', 'アエンタール', 'ネペンテ']


def memory(captured, garrison=None):
    garrison = garrison or {'アルマムーン': ['アテナ', 'セルリアク', 'レモン', 'ピオーネ']}
    for castle in captured:
        garrison.setdefault(castle, ['ミュスカデ', 'リースリング'])
    return {'chapter': 11, 'month': '61-2', 'tick': 100,
            'captured': list(captured), 'garrison': garrison, 'lost': [],
            'egg_types': {}, 'egg_uses': {}, 'house_eggs': {}}


def targets(mem):
    return sorted({order.get('target') for order in interim_candidates(mem).values()
                   if isinstance(order, dict)})


def attack_targets(mem):
    return sorted({order.get('target') for order in interim_candidates(mem).values()
                   if isinstance(order, dict)
                   and order.get('purpose') in ('attack', 'retake')})


def test_the_gateway_table_only_describes_chapter_11():
    gate = chart.gateway(11)
    assert gate['hub'] == 'タタール'
    assert set(gate['front']) == set(FRONT) | {'アルマムーン'}
    assert set(gate['back']) == set(BACK)
    assert chart.gateway(9) is None
    assert chart.gateway(12) is None


def test_back_half_is_not_targeted_while_the_hub_is_the_enemys():
    got = targets(memory(FRONT))
    # The hub retake leads; a staging move may name a front castle, but never
    # the far half.
    assert 'タタール' in got
    assert not set(got) & set(BACK)


def test_the_back_half_opens_once_the_hub_is_ours():
    mem = memory([*FRONT, 'タタール'])
    assert set(attack_targets(mem)) & set(BACK)
    # The hub is no longer an attack target; it is the gathering point (move).
    assert 'タタール' not in attack_targets(mem)


def test_a_hub_that_was_lost_keeps_the_back_half_closed():
    """``captured`` drops a castle the Y map showed taken; ``lost`` remembers it."""
    mem = memory(FRONT)
    mem['lost'] = ['タタール']
    got = targets(mem)
    assert 'タタール' in got          # it is the retake target again
    assert not set(got) & set(BACK)


def test_back_half_attacks_only_launch_from_the_hub():
    """A front-castle army cannot reach a back castle, so it must not be the source."""
    garrison = {'アルマムーン': ['アテナ', 'セルリアク'], 'タタール': ['ミュスカデ', 'リースリング'],
                'ジャンセニア': ['レモン', 'ピオーネ'], 'チリベット': ['バゲット', 'バター'],
                'ゴンダル': ['ソルト', 'ハーブ'], 'マランマ': ['ペッパー', 'ミント'],
                'タプロベイン': ['ローズ', 'ローズマリー']}
    orders = [o for o in interim_candidates(memory([*FRONT, 'タタール'], garrison)).values()
              if isinstance(o, dict) and o.get('target') in BACK]
    assert orders, 'the back half must still be attacked once the hub is ours'
    for order in orders:
        assert order['source'] in ('タタール', *BACK), order


def test_spares_gather_at_the_hub_for_the_back_half():
    garrison = {'アルマムーン': ['アテナ', 'セルリアク'], 'タタール': ['ミュスカデ'],
                'ジャンセニア': ['レモン', 'ピオーネ'], 'チリベット': ['バゲット', 'バター'],
                'ゴンダル': ['ソルト', 'ハーブ'], 'マランマ': ['ペッパー', 'ミント'],
                'タプロベイン': ['ローズ', 'ローズマリー']}
    orders = [o for o in interim_candidates(memory([*FRONT, 'タタール'], garrison)).values()
              if isinstance(o, dict)]
    gather = [o for o in orders if o.get('target') == 'タタール' and o.get('purpose') == 'move']
    assert gather, 'a spare should move into the hub so the back-half waves have depth'
    assert gather[0]['source'] in FRONT


def test_no_gather_before_the_hub_is_ours():
    orders = [o for o in interim_candidates(memory(FRONT)).values() if isinstance(o, dict)]
    assert not [o for o in orders if o.get('target') == 'タタール' and o.get('purpose') == 'move']


def test_the_hub_gathers_two_moves_and_the_deepest_stack_first():
    """g1190 2026-11-17 20:1x: 18 generals idled at home while the hub held one."""
    garrison = {'アルマムーン': ['アテナ', 'セルリアク', 'レモン', 'ピオーネ', 'バター', 'ソルト'],
                'タタール': ['ミュスカデ'],
                'ジャンセニア': ['リースリング', 'バゲット'], 'チリベット': ['バター'],
                'ゴンダル': ['ソルト'], 'マランマ': ['ペッパー'], 'タプロベイン': ['ローズ']}
    orders = [o for o in interim_candidates(memory([*FRONT, 'タタール'], garrison)).values()
              if isinstance(o, dict) and o.get('target') == 'タタール' and o.get('purpose') == 'move']
    # Owner 2026-11-18: the whole army gathers at the hub, not two spares.
    assert len(orders) >= 4
    assert orders[0]['source'] == 'アルマムーン'      # deepest stack moves first
    assert 'アルマムーン' in {o['source'] for o in orders}
    # Each source keeps a defender and every mover is a named general.
    assert all(o['general'] not in ('—',) for o in orders)
    assert len({o['general'] for o in orders}) == len(orders)


def test_a_general_below_the_hp_floor_is_not_sent_to_attack():
    """g1190 2026-11-17: battles opened at ally HP 4/13/5 against 87/45/87."""
    from docich.hanjuku.strategy import replan
    mem = memory([*FRONT, 'タタール'],
                 {'アルマムーン': ['アテナ'], 'タタール': ['ミュスカデ', 'リースリング']})
    mem['general_statuses'] = {'statuses': {
        'ミュスカデ': {'general': 'ミュスカデ', 'hp': 2, 'max_hp': 40},
        'リースリング': {'general': 'リースリング', 'hp': 1, 'max_hp': 30}}}
    mem['_records'] = []
    orders = [o for o in replan.interim_candidates(mem).values()
              if isinstance(o, dict) and o.get('target') in BACK]
    assert orders == []
    assert any(r.get('decision') == 'interim_attack_deferred_low_hp' for r in mem['_records'])


def test_a_healthy_general_still_attacks():
    from docich.hanjuku.strategy import replan
    mem = memory([*FRONT, 'タタール'],
                 {'アルマムーン': ['アテナ'], 'タタール': ['ミュスカデ', 'リースリング']})
    mem['general_statuses'] = {'statuses': {
        'ミュスカデ': {'general': 'ミュスカデ', 'hp': 38, 'max_hp': 40}}}
    orders = [o for o in replan.interim_candidates(mem).values()
              if isinstance(o, dict) and o.get('target') in BACK]
    assert orders, 'a healthy hub must still push into the back half'


def test_a_back_half_camp_does_not_target_a_front_castle():
    """Owner 2026-11-17: a retreated back-half general camped on the cliff edge.

    He was sent at the nearest own castle across the chasm, so the march never
    ended. The destination must stay in the half he can walk in.
    """
    from docich.hanjuku.strategy.orders import _recall_owned
    owned = sorted([*FRONT, 'タタール', 'クラボニア'])
    cells = chart.castles(11)
    # A camp right next to クラボニア (back half).
    origin = [cells['クラボニア'][0] - 12, cells['クラボニア'][1] + 8]
    got = _recall_owned({}, 11, owned, origin=origin)
    assert 'クラボニア' in got
    assert not set(got) & set(FRONT), got


def test_a_front_half_camp_still_targets_the_front():
    from docich.hanjuku.strategy.orders import _recall_owned
    owned = sorted([*FRONT, 'タタール', 'クラボニア'])
    cells = chart.castles(11)
    origin = [cells['マランマ'][0] + 10, cells['マランマ'][1] - 6]
    got = _recall_owned({}, 11, owned, origin=origin)
    assert set(got) & set(FRONT)
    assert 'クラボニア' not in got


def test_an_unmeasured_camp_keeps_every_castle():
    from docich.hanjuku.strategy.orders import _recall_owned
    owned = sorted([*FRONT, 'タタール', 'クラボニア'])
    assert _recall_owned({}, 11, owned, origin=None) == owned


def test_hub_adjacent_back_camp_does_not_switch_to_front_after_hub_failure():
    """Devin review: a shared hub must not make the two sides tie."""
    from docich.hanjuku.strategy.orders import _recall_owned
    owned = sorted([*FRONT, 'タタール', 'クラボニア'])
    got = _recall_owned({}, 11, owned, origin=[440, 452])
    assert 'クラボニア' in got
    assert 'タタール' in got
    assert not set(got) & set(FRONT), got


def test_only_hub_owned_keeps_hub_as_recall_target():
    from docich.hanjuku.strategy.orders import _recall_owned
    assert _recall_owned({}, 11, ['タタール'], origin=[440, 452]) == ['タタール']


def test_the_side_is_judged_without_the_y_map_flags():
    """g1190 2026-11-17 21:1x: タタール/ネペンテ owned but unflagged in this frame.

    The flags-filtered list held only front castles, so a back-half camper was
    sent to ジャンセニア across the chasm. Ownership must come from the run's
    own captures.
    """
    from docich.hanjuku.strategy.orders import _recall_owned
    captured = [*FRONT, 'タタール', 'クラボニア']
    mem = {'chapter': 11, 'captured': captured, 'home_lost': False}
    cells = chart.castles(11)
    origin = [cells['クラボニア'][0] - 12, cells['クラボニア'][1] + 8]
    # Only front castles survive this frame's flag filter.
    flags_owned = list(FRONT)
    got = _recall_owned(mem, 11, flags_owned, origin=origin)
    assert 'クラボニア' in got or 'タタール' in got, got
    assert not set(got) & set(FRONT), got




def test_without_the_hub_the_nearest_castle_is_used_again():
    from docich.hanjuku.state.regions import flow as _flow
    mem = memory([*FRONT, 'クラボニア'])
    _flow(mem)['recall'] = {'target': [134, 120], 'stage': 'dest'}
    from docich.hanjuku.strategy.orders import _recall_goal
    assert _recall_goal(mem) != 'タタール'


def test_a_lost_hub_is_retaken_first_and_the_order_is_stable(monkeypatch):
    """g1190 2026-11-17: タタール fell and the retake list put it last.

    While the hub is the enemy's the far half cannot be held, so its retake
    leads the list. The same input must also produce the same order every run.
    """
    from docich.hanjuku.strategy.replan import interim_candidates
    # Production runs the mechanical conquest (no legacy speedrun chart);
    # conftest enables the legacy chart for the chart machinery tests.
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)

    def memory():
        return {'chapter': 11, 'month': '71-12', 'tick': 100,
                'captured': ['マランマ', 'ゴンダル'],
                'lost': ['ネペンテ', 'タタール', 'ジャンセニア', 'タプロベイン', 'チリベット'],
                'garrison': {'アルマムーン': ['エシャロット', 'フェデリーニ', 'アルテミス'],
                             'ゴンダル': ['ゼウス'], 'マランマ': ['ヘスティア', 'ユイートル']},
                'egg_types': {}, 'egg_uses': {}, 'house_eggs': {}}

    def order():
        return [(o.get('purpose'), o.get('target'))
                for o in interim_candidates(memory()).values() if isinstance(o, dict)]

    first, second = order(), order()
    assert first == second, (first, second)
    targets = [target for purpose, target in first if purpose in ('retake', 'attack')]
    assert targets and targets[0] == 'タタール', targets


def test_a_back_half_sortie_source_keeps_the_recall_in_the_back_half():
    """The picker's ▲ is ambiguous; the departure castle still says the side.

    Owner 2026-11-17: a general who retreated from a back-half castle stands in
    a hollow under the hub, so a front-half destination walks into the cliff.
    """
    from docich.hanjuku.state.regions import flow as _flow
    from docich.hanjuku.strategy.orders import _recall_owned
    mem = memory([*FRONT, 'タタール', 'クラボニア'])
    mem['sorties'] = {'S1': {'source': 'クラボニア', 'target': 'タタール'}}
    _flow(mem)['recall'] = {'target': [134, 120], 'sorties': ['S1']}
    got = _recall_owned(mem, 11, sorted([*FRONT, 'タタール', 'クラボニア']), origin=None)
    assert 'クラボニア' in got
    assert not set(got) & set(FRONT), got


def test_a_front_half_sortie_source_does_not_restrict_the_recall():
    from docich.hanjuku.state.regions import flow as _flow
    from docich.hanjuku.strategy.orders import _recall_owned
    mem = memory([*FRONT, 'タタール', 'クラボニア'])
    mem['sorties'] = {'S1': {'source': 'ゴンダル', 'target': 'クラボニア'}}
    _flow(mem)['recall'] = {'target': [134, 120], 'sorties': ['S1']}
    owned = sorted([*FRONT, 'タタール', 'クラボニア'])
    assert _recall_owned(mem, 11, owned, origin=None) == owned


def test_a_camp_that_every_castle_refused_is_skipped():
    """g1190 2026-11-17: camp (134,120) sent 117 recalls at アルマムーン, never arrived.

    With no own castle in the back half there is nothing to arrive at, so the
    recall stops spending the month until the situation changes.
    """
    from docich.hanjuku.flows import map as hanjuku_map
    mem = memory(['アルマムーン', 'マランマ', 'ゴンダル'])
    mem['flow'] = {'recall_goal_failures': {'134,120': {
        'アルマムーン': 9, 'マランマ': 5, 'ゴンダル': 4}}}
    recall = {'target': [134, 120], 'origin': [640, 340]}
    assert hanjuku_map._recall_exhausted(mem, recall) is True


def test_a_partly_failed_camp_still_returns():
    from docich.hanjuku.flows import map as hanjuku_map
    mem = memory(['アルマムーン', 'マランマ', 'ゴンダル'])
    mem['flow'] = {'recall_goal_failures': {'134,120': {'アルマムーン': 9}}}
    recall = {'target': [134, 120], 'origin': [640, 340]}
    assert hanjuku_map._recall_exhausted(mem, recall) is False


def test_a_plan_that_names_a_lost_source_is_invalidated():
    """g1190 2026-11-17: タタール fell while the plan still sortied from it.

    The plan stayed adopted for 8,400 ticks and no order could launch.
    """
    from docich.hanjuku.strategy.replan import _plan_has_foreign_source
    mem = memory(['マランマ', 'ゴンダル'])
    stored = {'orders': [
        {'purpose': 'retake', 'source': 'タタール', 'target': 'ネペンテ'},
        {'purpose': 'move', 'source': 'アルマムーン', 'target': 'タタール'},
    ]}
    assert _plan_has_foreign_source(mem, stored) is True


def test_a_plan_whose_sources_are_owned_stays():
    from docich.hanjuku.strategy.replan import _plan_has_foreign_source
    mem = memory(['マランマ', 'ゴンダル'])
    stored = {'orders': [{'purpose': 'retake', 'source': 'アルマムーン', 'target': 'タタール'}]}
    assert _plan_has_foreign_source(mem, stored) is False


def _hub_mem(garrison, lost=('ジャンセニア', 'クラボニア')):
    mem = {'chapter': 11, 'month': '76-6', 'tick': 100,
           'captured': ['アルマムーン', 'マランマ', 'ゴンダル', 'タタール'],
           'lost': list(lost), 'egg_types': {}, 'egg_uses': {}, 'house_eggs': {}}
    from docich.hanjuku.state.regions import world as _world
    _world(mem)['garrison'] = dict(garrison)
    return mem


def test_a_thin_hub_does_not_send_at_a_front_target():
    """g1190 2026-11-17: タタール fell four times right after a sortie from it."""
    from docich.hanjuku.strategy.replan import _interim_source
    mem = _hub_mem({'タタール': ['アテナ', 'レモン'],
                    'マランマ': ['ミュスカデ', 'リースリング', 'バゲット']})
    owned = {'アルマムーン', 'マランマ', 'ゴンダル', 'タタール'}
    picked = _interim_source(mem, 'ジャンセニア', None, owned, set())
    assert picked and picked[0] != 'タタール', picked


def test_the_thin_hub_still_sends_into_the_back_half():
    """It is the only castle that can reach the far half, so it is exempt."""
    from docich.hanjuku.strategy.replan import _interim_source
    mem = _hub_mem({'タタール': ['アテナ', 'レモン'],
                    'マランマ': ['ミュスカデ', 'リースリング', 'バゲット']})
    owned = {'アルマムーン', 'マランマ', 'ゴンダル', 'タタール'}
    picked = _interim_source(mem, 'クラボニア', None, owned, set())
    assert picked and picked[0] == 'タタール', picked


def _attrition_mem(hub_owned=False):
    from docich.hanjuku.state.regions import world as _world
    captured = ['マランマ', 'ゴンダル', 'チリベット'] + (['タタール'] if hub_owned else [])
    mem = {'chapter': 11, 'month': '77-3', 'tick': 100, 'captured': captured,
           'lost': ['ネペンテ', 'ジャンセニア', 'タプロベイン'] + ([] if hub_owned else ['タタール']),
           'egg_types': {}, 'egg_uses': {}, 'house_eggs': {}}
    _world(mem)['garrison'] = {
        'アルマムーン': ['どうし', 'アテナ', 'レモン', 'ピオーネ', 'バゲット', 'バター', 'ゼウス', 'ヘラ'],
        'ゴンダル': ['カシュー'], 'チリベット': ['ヘパイストス'], 'マランマ': ['ヘスティア', 'カイン']}
    if hub_owned:
        _world(mem)['garrison']['タタール'] = ['ミュスカデ']
    return mem


def test_a_lost_hub_stages_the_army_forward_first():
    """#4495: 17 generals at home while every front castle held one.

    The plan must start with a move of a spare into the own front castle
    nearest the hub, so the next wave starts near the hub.
    """
    from docich.hanjuku.strategy.replan import interim_candidates
    orders = [o for o in interim_candidates(_attrition_mem()).values() if isinstance(o, dict)]
    first = orders[0]
    assert first.get('purpose') == 'move', first
    assert first.get('source') == 'アルマムーン'
    assert first.get('target') in {'マランマ', 'ゴンダル', 'チリベット'}, first


def test_a_lost_hub_moves_several_spares_in_one_plan():
    """19 generals sat at home while staging sent one per plan (#4495)."""
    from docich.hanjuku.strategy.replan import interim_candidates
    from docich.hanjuku.state.regions import world as _world
    mem = {'chapter': 11, 'month': '77-10', 'tick': 100,
           'captured': ['マランマ', 'ゴンダル', 'チリベット'],
           'lost': ['ネペンテ', 'タタール', 'ジャンセニア', 'タプロベイン'],
           'egg_types': {}, 'egg_uses': {}, 'house_eggs': {}}
    _world(mem)['garrison'] = {
        'アルマムーン': ['どうし', 'アテナ', 'レモン', 'ピオーネ', 'バゲット', 'バター',
                         'ゼウス', 'ヘラ', 'カシュー', 'カイン'],
        'ゴンダル': ['バゲット2'], 'チリベット': ['ヘパイストス'], 'マランマ': ['ヘスティア']}
    orders = [o for o in interim_candidates(mem).values() if isinstance(o, dict)]
    moves = [o for o in orders if o.get('purpose') == 'move']
    generals = {o.get('general') for o in moves}
    assert len(moves) >= 3, orders
    assert len(generals) == len(moves), moves


def test_an_owned_hub_keeps_the_ordinary_gather():
    from docich.hanjuku.strategy.replan import interim_candidates
    orders = [o for o in interim_candidates(_attrition_mem(hub_owned=True)).values() if isinstance(o, dict)]
    assert orders and orders[0].get('purpose') != 'move' or orders[0].get('target') == 'タタール', orders[:3]


def test_a_retreating_general_returns_near_where_he_fought():
    """g1190 2026-11-18: marched from home to the front, retreated, sent home.

    The departure castle alone located him at アルマムーン, so every retreat
    crossed the island and staging had to push him out again. The castle he
    fought at locates him at the front.
    """
    from docich.hanjuku.state.regions import flow as _flow
    from docich.hanjuku.strategy.orders import _recall_goal
    mem = memory(['アルマムーン', 'タタール'])
    mem['sorties'] = {'S1': {'source': 'アルマムーン', 'target': 'クラボニア',
                             'status': 'en_route'}}
    _flow(mem)['recall'] = {'target': [134, 120], 'sorties': ['S1']}
    assert _recall_goal(mem) == 'タタール'


def test_without_a_target_the_departure_still_locates_him():
    # No hub owned, so the departure castle answers again.
    from docich.hanjuku.state.regions import flow as _flow
    from docich.hanjuku.strategy.orders import _recall_goal
    mem = memory(['アルマムーン'])
    mem['sorties'] = {'S1': {'source': 'アルマムーン', 'target': None, 'status': 'en_route'}}
    _flow(mem)['recall'] = {'target': [134, 120], 'sorties': ['S1']}
    assert _recall_goal(mem) == 'アルマムーン'


def test_opposite_move_legs_are_not_both_planned():
    """g1190 2026-11-18 79-9: move ジャンセニア→タプロベイン and the reverse.

    Both legs cancel out and spend two sortie slots, so the plan keeps one
    direction only.
    """
    from docich.hanjuku.strategy.replan import interim_candidates
    from docich.hanjuku.state.regions import world as _world
    mem = {'chapter': 11, 'month': '79-9', 'tick': 100,
           'captured': ['マランマ', 'ゴンダル', 'チリベット', 'タプロベイン', 'ジャンセニア'],
           'lost': ['ネペンテ', 'タタール'], 'egg_types': {}, 'egg_uses': {}, 'house_eggs': {}}
    _world(mem)['garrison'] = {
        'タプロベイン': ['どうし'] + [f'g{i}' for i in range(17)],
        'ジャンセニア': ['シャルドネ', 'バゲット'],
        'アルマムーン': ['ゼウス'], 'ゴンダル': ['カシュー'], 'チリベット': ['ヘパイストス'],
        'マランマ': ['ヘスティア']}
    orders = [o for o in interim_candidates(mem).values() if isinstance(o, dict)]
    legs = {(o.get('source'), o.get('target')) for o in orders if o.get('purpose') == 'move'}
    for source, target in legs:
        assert (target, source) not in legs, legs


def test_a_general_who_sortied_into_the_back_half_returns_to_the_hub():
    """Owner 2026-11-18 02:3x: back-half veterans always come back through タタール.

    With no back-half castle owned, every other answer sends him to the front
    (the chasm side), so only the explicit hub rule names タタール.
    """
    from docich.hanjuku.state.regions import flow as _flow
    from docich.hanjuku.strategy.orders import _recall_goal
    mem = memory([*FRONT, 'タタール'])
    mem['sorties'] = {'S1': {'source': 'マランマ', 'target': 'クラボニア', 'status': 'en_route'}}
    _flow(mem)['recall'] = {'target': [134, 120], 'sorties': ['S1']}
    assert _recall_goal(mem) == 'タタール'


def test_without_the_hub_the_recall_uses_the_nearest_castle():
    from docich.hanjuku.state.regions import flow as _flow
    from docich.hanjuku.strategy.orders import _recall_goal
    mem = memory([*FRONT, 'クラボニア'])
    _flow(mem)['recall'] = {'target': [134, 120], 'stage': 'dest'}
    assert _recall_goal(mem) != 'タタール'


def test_an_owned_hub_gathers_the_whole_army():
    """Owner 2026-11-18 02:4x: gather everyone at the hub (recruiting there)."""
    from docich.hanjuku.strategy.replan import interim_candidates
    from docich.hanjuku.state.regions import world as _world
    mem = {'chapter': 11, 'month': '81-10', 'tick': 100,
           'captured': ['マランマ', 'ゴンダル', 'チリベット', 'タプロベイン', 'ジャンセニア', 'タタール'],
           'lost': ['ネペンテ'], 'egg_types': {}, 'egg_uses': {}, 'house_eggs': {}}
    _world(mem)['garrison'] = {
        'アルマムーン': ['どうし', 'g1', 'g2', 'g3', 'g4', 'g5', 'g6'],
        'タプロベイン': ['t1', 't2', 't3'], 'タタール': ['h1'], 'マランマ': ['m1', 'm2'],
        'ゴンダル': ['k1'], 'チリベット': ['c1'], 'ジャンセニア': ['j1']}
    orders = [o for o in interim_candidates(mem).values() if isinstance(o, dict)]
    to_hub = [o for o in orders if o.get('target') == 'タタール' and o.get('purpose') == 'move']
    assert len(to_hub) >= 6, [o for o in orders][:8]


def test_the_hero_moves_to_the_hub_to_recruit_there():
    """Owner 2026-11-18 02:4x: move どうし to タタール and recruit there."""
    from docich.hanjuku.strategy.replan import interim_candidates
    from docich.hanjuku.state.regions import world as _world
    mem = {'chapter': 11, 'month': '81-10', 'tick': 100,
           'captured': ['マランマ', 'ゴンダル', 'チリベット', 'タプロベイン', 'ジャンセニア', 'タタール'],
           'lost': ['ネペンテ'],
           'egg_types': {'g1': 'まねっこ'}, 'egg_uses': {'g1': 4}, 'house_eggs': {}}
    _world(mem)['garrison'] = {'アルマムーン': ['どうし', 'g1', 'g2', 'g3'], 'タタール': ['h1'],
                               'マランマ': ['m1'], 'ゴンダル': ['k1'], 'チリベット': ['c1'],
                               'タプロベイン': ['t1'], 'ジャンセニア': ['j1']}
    orders = [o for o in interim_candidates(mem).values() if isinstance(o, dict)]
    first, second, third = orders[:3]
    # 第11話の本城→ハブは護衛2名の発進を確認してから主人公を出す。
    assert first.get('hero_escort_move') is True and first.get('target') == 'タタール', first
    assert second.get('hero_escort_move') is True and second.get('target') == 'タタール', second
    assert third.get('general') == 'どうし' and third.get('target') == 'タタール', third
    assert third.get('purpose') == 'move' and third.get('hero_hub_move') is True


def test_the_hero_hub_move_is_startable_but_a_hero_sortie_is_not():
    from docich import hanjuku_chart_adjust as chart_adjust
    from docich.hanjuku.strategy import replan
    from docich.hanjuku.state.regions import world as _world
    mem = {'chapter': 11, 'month': '81-10', 'tick': 100,
           'captured': ['マランマ', 'タタール'],
           'lost': ['ネペンテ'], 'egg_types': {}, 'egg_uses': {}, 'house_eggs': {}}
    _world(mem)['garrison'] = {'アルマムーン': ['どうし', 'g1'], 'タタール': ['h1']}
    sit = replan._adjust_situation(mem)
    move = {'general': 'どうし', 'target': 'タタール', 'cards': [], 'source': 'アルマムーン',
            'after': None, 'purpose': 'move', 'hero_hub_move': True, 'note': 'x'}
    attack = {'general': 'どうし', 'target': 'ネペンテ', 'cards': [], 'source': 'アルマムーン',
              'after': None, 'purpose': 'attack', 'note': 'x'}
    assert chart_adjust.startable(move, sit) is None
    assert chart_adjust.startable(attack, sit) == 'hero_not_dispatchable'


def test_the_hero_hub_move_keeps_its_permission_through_the_plan_build():
    """g1190 2026-11-18: the hero stayed home while the plan named only attacks.

    The plan rebuild copies known fields into each order; dropping the
    hero_hub_move flag made startable() reject the move again.
    """
    import inspect
    from docich.hanjuku.strategy import replan
    src = inspect.getsource(replan._mechanical_chart)
    assert "'hero_hub_move': True" in src


def test_the_hero_hub_move_keeps_a_defender_at_home():
    """The hub move is held while moving the hero would empty his source castle."""
    from docich.hanjuku.strategy.replan import interim_candidates
    from docich.hanjuku.state.regions import world as _world
    mem = {'chapter': 11, 'month': '85-7', 'tick': 100, '_records': [],
           'captured': ['マランマ', 'ゴンダル', 'チリベット', 'タプロベイン', 'ジャンセニア',
                        'タタール', 'ネペンテ', 'トリフェ'],
           'lost': ['アエンタール', 'クラボニア'], 'egg_types': {}, 'egg_uses': {}, 'house_eggs': {}}
    _world(mem)['garrison'] = {'アルマムーン': ['どうし'], 'タタール': ['h1', 'h2', 'h3'],
                               'マランマ': ['m1'], 'ゴンダル': ['k1'], 'チリベット': ['c1'],
                               'タプロベイン': ['t1'], 'ジャンセニア': ['j1'],
                               'ネペンテ': ['n1'], 'トリフェ': ['r1']}
    orders = [o for o in interim_candidates(mem).values() if isinstance(o, dict)]
    assert not [o for o in orders if o.get('hero_hub_move') is True]
    skipped = [r for r in mem['_records'] if r['decision'] == 'hero_hub_move_skipped']
    assert skipped and skipped[-1]['skip_reason'] == '守備不足'


def test_the_recall_picker_holds_proportionally_to_the_distance():
    """Owner 2026-11-18: 帰還のカーソル移動が遅すぎて進行を阻害している.

    One 100 ms tap per observation moved the ring a pixel at a time; far
    castles took many observations and the month scene cut the recall.
    """
    from docich.hanjuku.flows.map import _picker_hold_frames
    assert _picker_hold_frames(2) <= 2
    assert _picker_hold_frames(8) == 8
    assert _picker_hold_frames(60) == 56
    assert _picker_hold_frames(120) == 56


def _thin_hub_mem(hub_defenders=1):
    """Hub retaken but thinly held: front castles staffed, home stacked far away."""
    from docich.hanjuku.state.regions import world as _world
    mem = {'chapter': 11, 'month': '85-7', 'tick': 100,
           'captured': ['タタール', 'マランマ', 'タプロベイン'],
           'lost': ['ネペンテ', 'ジャンセニア'],
           'egg_types': {}, 'egg_uses': {}, 'house_eggs': {}}
    # No hero in the base fixture: tests that need him add どうし explicitly.
    _world(mem)['garrison'] = {
        'アルマムーン': ['アテナ', 'レモン', 'ピオーネ', 'バゲット', 'バター', 'ミュスカデ2'],
        'マランマ': ['ヘスティア', 'カイン'],
        'タプロベイン': ['ヘパイストス', 'ミュスカデ'],
        'タタール': ['ゼウス', 'ヘラ', 'ココット'][:hub_defenders]}
    return mem


def test_the_thin_hub_pulls_reinforcement_from_the_nearest_castle_first():
    """#4547 (1): the distant home stack goes first today and arrives too late.

    With the hub at one defender the gather must rank by march distance, so
    タプロベイン (the front castle nearest タタール) sends before アルマムーン,
    whose six-general stack sits twice as far.
    """
    from docich.hanjuku.strategy.replan import interim_candidates
    orders = [o for o in interim_candidates(_thin_hub_mem()).values() if isinstance(o, dict)]
    hub_moves = [o for o in orders if o.get('purpose') == 'move' and o.get('target') == 'タタール']
    assert hub_moves, orders
    assert hub_moves[0].get('source') == 'タプロベイン', hub_moves[:3]


def test_the_thin_hub_promotes_reinforcement_over_the_front_attacks():
    """#4547 (2) / #4495 (2): garrison 1-2 → one reinforcement leads the plan.

    Without the promotion the first candidate is a retake of ネペンテ or
    ジャンセニア and the hub falls again before its move runs.
    """
    from docich.hanjuku.strategy.replan import interim_candidates
    orders = [o for o in interim_candidates(_thin_hub_mem()).values() if isinstance(o, dict)]
    first = orders[0]
    assert first.get('purpose') == 'move', first
    assert first.get('target') == 'タタール', first
    assert first.get('hub_first') is True, first


def test_the_thin_hub_promotes_only_once_a_month():
    """#4547 (2): 月次で1回 — the month's promotion is spent by issuance."""
    from docich.hanjuku.strategy import replan
    mem = _thin_hub_mem()
    replan._note_hub_reinforce(mem)
    orders = [o for o in replan.interim_candidates(mem).values() if isinstance(o, dict)]
    assert not any(o.get('hub_first') is True for o in orders)


def test_a_staffed_hub_keeps_the_deepest_stack_gather():
    """The distance ordering applies only while the hub is undermanned."""
    from docich.hanjuku.strategy.replan import interim_candidates
    orders = [o for o in interim_candidates(_thin_hub_mem(hub_defenders=3)).values()
              if isinstance(o, dict)]
    hub_moves = [o for o in orders if o.get('purpose') == 'move' and o.get('target') == 'タタール']
    assert hub_moves and hub_moves[0].get('source') == 'アルマムーン', hub_moves[:3]
    assert not any(o.get('hub_first') is True for o in orders)


def test_a_stored_plan_with_a_lost_source_is_dropped_at_dispatch():
    """g1190 2026-11-18 05:1x: the plan kept タタール→クラボニア after タタール fell.

    Replanning drops it, but a battle/menu loop can defer the rebuild for hours,
    so the dispatcher must also drop a plan that names a lost source.
    """
    from docich.hanjuku.state.regions import plan as _plan
    from docich.hanjuku.strategy.orders import next_order
    mem = memory(['マランマ', 'ゴンダル', 'チリベット'])
    _plan(mem)['chart_plan'] = {'source': 'mechanical', 'orders': [
        {'step': 'A:x:M1', 'purpose': 'attack', 'source': 'タタール',
         'target': 'クラボニア', 'general': 'g', 'cards': [], 'after': None}]}
    mem['_records'] = []
    next_order(mem)
    assert _plan(mem).get('chart_plan') is None
    assert any(r.get('decision') == 'chart_plan_dropped_foreign_source' for r in mem['_records'])


def _boss_phase_mem(garrison):
    """Every ordinary ch11 castle is ours; only エッグママ's castle remains."""
    return memory(['アルマムーン', *FRONT, 'タタール', *BACK], garrison)


def _boss_phase_garrison(hub_roster):
    return {
        'アルマムーン': ['どうし', 'アテナ', 'セルリアク', 'レモン'],
        'チリベット': ['チリ甲', 'チリ乙'],
        'マランマ': ['マラ甲', 'マラ乙'],
        'ゴンダル': ['ゴン甲', 'ゴン乙'],
        'ジャンセニア': ['ジャ甲', 'ジャ乙'],
        'タプロベイン': ['タプ甲', 'タプ乙'],
        'タタール': list(hub_roster),
        'クラボニア': ['ク守'],
        'トリフェ': ['ト守'],
        'アエンタール': ['ア守'],
        'ネペンテ': ['ネ守'],
    }


def test_boss_waves_never_mint_from_the_front_half_when_hub_and_back_are_thin():
    """#5342: a front-castle wave cannot cross ch11's central divide."""
    mem = _boss_phase_mem(_boss_phase_garrison(['ミュスカデ']))
    orders = [o for o in interim_candidates(mem).values()
              if isinstance(o, dict) and o.get('target') == 'ボス']
    assert not [o for o in orders if o.get('source') in {'アルマムーン', *FRONT}], orders


def test_boss_phase_gathers_front_spares_at_the_hub_when_hub_and_back_are_thin():
    """The reachable side is reinforced instead of sending unreachable waves."""
    mem = _boss_phase_mem(_boss_phase_garrison(['ミュスカデ']))
    orders = [o for o in interim_candidates(mem).values() if isinstance(o, dict)]
    gathers = [o for o in orders if o.get('purpose') == 'move' and o.get('target') == 'タタール']
    assert gathers, orders
    assert any(o.get('source') in {'アルマムーン', *FRONT} and o.get('general') != 'どうし'
               for o in gathers)


def test_staffed_gateway_sources_send_boss_waves_but_front_castles_never_do():
    mem = _boss_phase_mem(_boss_phase_garrison(['ミュスカデ', 'リースリング', 'ココット']))
    orders = [o for o in interim_candidates(mem).values()
              if isinstance(o, dict) and o.get('target') == 'ボス'
              and not o.get('source_probe')]
    assert orders, 'a staffed hub must still send boss waves'
    assert any(o.get('source') == 'タタール' for o in orders), orders
    assert all(o.get('source') in {'タタール', *BACK} for o in orders), orders


def test_an_unread_front_castle_is_not_probed_as_a_boss_wave_source():
    """A probe is still a departure source here, so it obeys the gateway too."""
    garrison = _boss_phase_garrison(['ミュスカデ'])
    for castle in FRONT:
        garrison[castle] = None
    mem = _boss_phase_mem(garrison)
    orders = [o for o in interim_candidates(mem).values()
              if isinstance(o, dict) and o.get('target') == 'ボス']
    assert not [o for o in orders if o.get('source') in {'アルマムーン', *FRONT}], orders


def test_a_staffed_back_castle_is_a_valid_boss_wave_source():
    garrison = _boss_phase_garrison(['ミュスカデ'])
    garrison['ネペンテ'] = ['ネペ甲', 'ネペ乙']
    mem = _boss_phase_mem(garrison)
    orders = [o for o in interim_candidates(mem).values()
              if isinstance(o, dict) and o.get('target') == 'ボス'
              and not o.get('source_probe')]
    assert any(o.get('source') == 'ネペンテ' for o in orders), orders
    assert all(o.get('source') in {'タタール', *BACK} for o in orders), orders


def test_hub_first_move_owns_the_launch_priority_window_until_launch():
    """#4547: a promoted hub reinforcement is not interrupted by housekeeping."""
    from docich.hanjuku.strategy.orders import (active_sortie_launch_priority,
                                                arm_sortie_launch_priority)
    from docich.hanjuku.state.regions import plan as _plan_region
    step = '11-85-7:M1'
    order = {'step': step, 'purpose': 'move', 'hub_first': True,
             'general': 'ミュスカデ', 'source': 'タプロベイン', 'target': 'タタール',
             'cards': [], 'note': '増援'}
    mem = {'chapter': 11, 'month': '85-7'}
    _plan_region(mem)['chart_plan'] = {'orders': [order]}
    _plan_region(mem)['orders'] = {step: 'pending'}
    arm_sortie_launch_priority(mem, order)
    _plan_region(mem)['active'] = step
    assert active_sortie_launch_priority(mem) == step

    _plan_region(mem)['orders'][step] = 'launched'
    assert active_sortie_launch_priority(mem) is None
    assert 'sortie_launch_pending' not in mem


def test_hero_hub_move_does_not_take_the_near_reinforcement_promotion():
    """#4547: the hero's own monthly move is separate from hub_first."""
    from docich.hanjuku.strategy import replan
    mem = _thin_hub_mem()
    mem['world']['garrison']['アルマムーン'].insert(0, 'どうし')
    orders = [o for o in replan.interim_candidates(mem).values() if isinstance(o, dict)]
    first = orders[0]
    assert first.get('purpose') == 'move' and first.get('target') == 'タタール', first
    assert first.get('source') == 'タプロベイン', first
    assert first.get('general') != 'どうし', first
    assert first.get('hub_first') is True, first
    assert any(o.get('hero_hub_move') is True for o in orders), orders[:4]
    replan._note_hero_hub_move(mem)
    assert replan._hub_reinforce_available(mem) is True


def test_hub_waves_precede_garrison_rotation(monkeypatch):
    """Chapter 11 keeps its same-castle waves ahead of rear-castle rotation.

    The plan accepts at most 16 rows. While the hub is the next enemy castle,
    staging and rotation easily fill that budget; if rotation is enumerated
    first, every ``波状攻撃`` row is trimmed even though measured spares exist.
    """
    from docich import hanjuku_reference as reference
    from docich.hanjuku.strategy import replan

    names = list(reference.GENERAL_STATS)[1:]
    garrison = {}
    index = 0
    for castle in ('アルマムーン', *FRONT):
        count = 5 if castle == 'タプロベイン' else 3
        garrison[castle] = names[index:index + count]
        index += count

    def rotation_fixture(*_args, **_kwargs):
        return [{'general': garrison['アルマムーン'][0], 'source': 'アルマムーン',
                 'target': 'マランマ', 'cards': [], 'after': None, 'purpose': 'move',
                 'garrison_rotate': True, 'note': 'rotation fixture'}]

    monkeypatch.setattr(replan, '_garrison_rotation', rotation_fixture)
    mem = memory(FRONT, garrison)
    rows = list(replan.interim_candidates(mem).values())
    first_wave = next((i for i, order in enumerate(rows)
                      if '波状攻撃' in (order.get('note') or '')), None)
    first_rotation = next((i for i, order in enumerate(rows)
                           if order.get('note') == 'rotation fixture'), None)
    assert first_wave is not None, rows
    assert first_rotation is not None, rows
    assert first_wave < first_rotation


def test_chapter11_attacks_survive_the_mechanical_plan_trim(monkeypatch):
    """A crowded chapter-11 plan keeps its late attack rows instead of filling
    all sixteen slots with rear-castle movement."""
    from docich.hanjuku.strategy import replan
    from docich.hanjuku.state.regions import plan as plan_region

    castles = ['マランマ', 'ゴンダル', 'チリベット', 'ジャンセニア', 'タプロベイン']
    candidates = {}
    for index in range(15):
        target = castles[index % len(castles)]
        candidates[f'move{index}'] = {
            'general': f'mv{index}', 'source': 'アルマムーン', 'target': target,
            'cards': [], 'after': None, 'purpose': 'move', 'note': 'rear movement'}
    for index in range(5):
        candidates[f'wave{index}'] = {
            'general': f'wv{index}', 'source': 'タプロベイン', 'target': 'タタール',
            'cards': [], 'after': None, 'purpose': 'attack', 'note': '波状攻撃'}

    monkeypatch.setattr(replan, 'interim_candidates', lambda *_args, **_kwargs: candidates)
    mem = {'chapter': 11, '_records': [], 'chart_adjust': {}}
    replan._mechanical_chart(mem, mem['chart_adjust'], 'a' * 16, 'b' * 64)
    orders = (plan_region(mem).get('chart_plan') or {}).get('orders') or []
    assert len(orders) == 16
    assert len([o for o in orders if o.get('purpose') == 'attack']) == 5
    assert any(o.get('purpose') == 'move' for o in orders)
