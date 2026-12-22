"""第12話: ボス攻略中も、奪われた城の奪還と守備1名の城への増援を先に出す。

オーナー 2026-12-22: 「問題はボス出撃ではなく、他の城をすぐ取り返されること。
取り返しに時間がかかること」。g1742 では奪還1件の後ろに最大15件のボス波が並び、
g1754 ではハブに22名、他の4城は1名ずつだった。
"""
import pytest

from docich import hanjuku_chart as chart
from docich import hanjuku_chart_adjust as chart_adjust
from docich.hanjuku.strategy import replan

HOME = chart.home_castle(12)
HUB = chart.hero_hub(12)
HERO = chart.HERO
NORMAL = [c for c in chart.castles(12) if not chart.is_boss_castle(c)]
LOST = ['ブラックランド', 'アファニア']     # どちらもハブから直接届く


@pytest.fixture(autouse=True)
def _mechanical_plan(monkeypatch):
    monkeypatch.delenv('DOCICH_HANJUKU_SPEEDRUN_CHART', raising=False)


def state(hub=20, lost=(), **kw):
    owned = [c for c in NORMAL if c not in lost]
    garrison = {c: [f'守り{c}'] for c in owned}
    garrison[HUB] = [HERO] + [f'h{i}' for i in range(hub)]
    mem = {'chapter': 12, 'month': '50-8', 'tick': 1000, 'captured': owned,
           'lost': list(lost), 'orders': {}, 'garrison': garrison,
           'world': {'sorties': {}, 'garrison': garrison, 'launched_orders': {}},
           'launched_orders': {}, '_records': [], 'house_eggs': {},
           'general_location_unknown': [], 'general_statuses': {'statuses': {}},
           'hero_post': {'castle': HUB, 'tick': 900},
           # 一度ボス城が開いたあとの落城でもボス波は続く (#6698)。
           'boss_spawned': 12}
    mem.update(kw)
    return mem


def plan(mem):
    return list(replan.interim_candidates(mem).values())


def is_boss(order):
    return chart.is_boss_castle(order.get('target'))


def marching_wave():
    return {'w1': {'general': '先発', 'source': HUB, 'target': 'ボス',
                   'status': 'en_route', 'tick': 990, 'step': 'w1'}}


def ready(**kw):
    mem = state(boss_staging={'chapter': 12, 'phase': 'ready', 'since': 0, 'started': 0,
                              'reverts': 0, 'hero_at': HUB}, **kw)
    assert replan.routes.staging_phase(mem) == 'ready'
    return mem


def test_one_boss_wave_leads_the_reinforcements_when_none_is_marching():
    # g1754 2026-12-22: 45分に発進7件。補充と確認の後ろのボス波は1件も出なかった。
    mem = ready(roster_read_due={'ブラックランド': 900})
    # アファニア・ファンゴルの3人目までは例外でボス波より先（別のテスト）。
    for castle in replan.CH12_FRONT_CASTLES:
        mem['world']['garrison'][castle] = [f'{castle}{i}' for i in range(3)]
    # アファニア・ファンゴルの3人目までは例外でボス波より先（別のテスト）。
    for castle in replan.CH12_FRONT_CASTLES:
        mem['world']['garrison'][castle] = [f'{castle}{i}' for i in range(3)]
    orders = plan(mem)
    boss = [i for i, o in enumerate(orders)
            if is_boss(o) and o.get('source_probe') is not True]
    thin = [i for i, o in enumerate(orders) if o.get('thin_garrison') is True]
    due = [i for i, o in enumerate(orders) if '到着確認' in o.get('note', '')]
    assert len(boss) >= 2 and thin and due, orders
    assert boss[0] < due[0] < min(thin) < boss[1], orders


def test_reads_and_reinforcements_go_first_again_while_a_wave_marches():
    mem = ready(roster_read_due={'アファニア': 900})
    mem['world']['sorties'] = marching_wave()
    orders = plan(mem)
    due = next(i for i, o in enumerate(orders) if '到着確認' in o.get('note', ''))
    assert due < min(i for i, o in enumerate(orders)
                     if is_boss(o) and o.get('source_probe') is not True), orders


@pytest.mark.parametrize('row,marching', [
    ({}, True),
    ({'status': 'launched_unconfirmed', 'target': None, 'planned_target': 'ボス'}, True),
    ({'tick': None}, False),
    ({'tick': 9000}, False),
    ({'tick': 1000 - replan.SORTIE_BUSY_TICKS}, False),
    ({'status': 'arrived'}, False),
    ({'target': 'アファニア'}, False)])
def test_only_a_wave_inside_its_march_window_counts(row, marching):
    mem = ready()
    mem['world']['sorties'] = {'w1': {**marching_wave()['w1'], **row}}
    assert replan._boss_wave_marching(mem) is marching


def test_a_wave_the_plan_would_drop_is_not_the_one_promoted(monkeypatch):
    def fronts_held():
        mem = ready()
        full(mem)
        return mem
    names = [o['general'] for o in plan(fronts_held()) if is_boss(o)]
    monkeypatch.setattr(replan.unreadable_card_block, 'order_blocked',
                        lambda mem, o: o.get('general') == names[0])
    orders = plan(fronts_held())
    assert is_boss(orders[0]) and orders[0]['general'] == names[1], orders


def test_an_army_under_the_floor_keeps_the_old_order(monkeypatch):
    monkeypatch.setattr(replan, '_army_below_floor', lambda mem: True)
    orders = plan(ready(roster_read_due={'アファニア': 900}))
    assert '到着確認' in orders[0]['note'], orders


def test_retakes_still_lead_the_boss_wave(monkeypatch):
    monkeypatch.setattr(replan, '_spawned_boss_open', lambda mem: True)
    orders = plan(ready(lost=LOST))
    first_boss = min(i for i, o in enumerate(orders) if is_boss(o))
    assert {o['target'] for o in orders[:first_boss]
            if o.get('purpose') == 'retake'} == set(LOST), orders


@pytest.mark.parametrize('row', [
    {'status': 'en_route', 'target': LOST[0]},
    {'status': 'launched_unconfirmed', 'target': None, 'planned_target': LOST[0]}])
def test_two_retakes_of_a_castle_go_first_and_the_third_waits(monkeypatch, row):
    # オーナー 2026-12-22: 続けて出ないので、取り返した城の守りが足りない。
    # 16:19-16:28 はファンゴルへ3人続き、ボス波が出なかったので2人まで。
    monkeypatch.setattr(replan, '_spawned_boss_open', lambda mem: True)
    mem = ready(lost=LOST)
    mem['world']['sorties'] = {'r1': {'general': '先発', 'source': HUB, 'tick': 950,
                                      'purpose': 'retake', 'step': 'r1', **row}}
    for expected in (set(LOST), {LOST[1]}):
        orders = plan(mem)
        first_boss = min(i for i, o in enumerate(orders) if is_boss(o))
        assert {o['target'] for o in orders[:first_boss]
                if o.get('purpose') == 'retake'} == expected, orders
        mem['world']['sorties']['r2'] = {**mem['world']['sorties']['r1'],
                                         'general': '二番手', 'step': 'r2'}


def test_a_reinforcement_that_opens_a_retake_leads_the_boss_wave(monkeypatch):
    monkeypatch.setattr(replan, '_spawned_boss_open', lambda mem: True)
    mem = ready(lost=['ユーフォニア'])
    blocker = replan._march_blocker(12, HUB, 'ユーフォニア', replan._owned(mem))
    orders = plan(mem)
    first_boss = min(i for i, o in enumerate(orders) if is_boss(o))
    thin = [i for i, o in enumerate(orders) if o.get('thin_garrison') is True]
    assert orders[thin[0]]['target'] == blocker and thin[0] < first_boss, orders


def test_single_defender_castles_are_reinforced_while_a_boss_wave_marches():
    mem = ready()
    mem['world']['sorties'] = marching_wave()
    orders = plan(mem)
    thin = [i for i, o in enumerate(orders) if o.get('thin_garrison') is True]
    boss = [i for i, o in enumerate(orders) if is_boss(o)]
    assert len(thin) == replan.CONTESTED_LIMIT, orders
    assert boss and max(thin) < min(boss), orders
    assert all(orders[i]['source'] == HUB and orders[i]['purpose'] == 'move' for i in thin)
    names = [o['general'] for o in orders if o['general'] != replan.MOVE_ANY_GENERAL]
    assert len(names) == len(set(names)), orders


def test_a_small_hub_keeps_its_generals():
    mem = state(hub=replan.THIN_GARRISON_SPARES)
    assert not any(o.get('thin_garrison') for o in plan(mem))


def full(mem):
    for castle in NORMAL:
        if castle not in (HUB, HOME):
            mem['world']['garrison'][castle] = [
                f'守り{castle}{i}' for i in range(replan._garrison_want(mem, castle))]


def test_chapter_12_holds_three_and_two_far_from_the_boss():
    # オーナー 2026-12-22: 守備3人は最低必要、遠い城は2人でよい。
    mem = state()
    assert {c: replan._garrison_want(mem, c) for c in NORMAL} == {
        c: 2 if c in replan.CH12_REAR_CASTLES else 3 for c in NORMAL}
    assert set(replan.CH12_REAR_CASTLES + replan.CH12_FRONT_CASTLES) <= set(NORMAL)


def test_the_two_front_castles_are_filled_to_three_first():
    mem = ready()
    moves = replan._thin_garrison_moves(mem, replan._owned(mem), set())
    assert sorted(o['target'] for o in moves) == sorted(replan.CH12_FRONT_CASTLES * 2)
    assert all(o.get('contested') is True for o in moves)


def test_a_reinforced_castle_does_not_send_its_defenders_back():
    mem = ready()
    full(mem)
    mem['world']['garrison'][HUB] = [HERO]
    owned = replan._owned(mem)
    assert not [o for o in plan(mem) if o.get('staging_follower') is True
                and o['source'] != HOME], owned


def test_a_castle_with_enough_defenders_or_a_marching_transfer_is_left_alone():
    mem = state()
    full(mem)
    assert replan._thin_garrison_moves(mem, replan._owned(mem), set()) == []
    mem = state()
    first = replan._thin_garrison_moves(mem, replan._owned(mem), set())[0]['target']
    again = replan._thin_garrison_moves(mem, replan._owned(mem), set(), {first})
    counts = [sum(o['target'] == first for o in moves)
              for moves in (replan._thin_garrison_moves(mem, replan._owned(mem), set()), again)]
    assert counts == [2, 1]


def test_every_lost_castle_gets_a_retake_before_the_boss_waves(monkeypatch):
    monkeypatch.setattr(replan, '_spawned_boss_open', lambda mem: True)
    orders = plan(state(lost=LOST))
    boss = [i for i, o in enumerate(orders) if is_boss(o)]
    first = {}
    for index, order in enumerate(orders):
        if order.get('purpose') == 'retake':
            first.setdefault(order['target'], index)
    assert set(first) == set(LOST), orders
    assert boss and max(first.values()) < min(boss), orders


def test_the_castle_on_the_way_to_a_lost_one_is_reinforced_first(monkeypatch):
    # ハブからユーフォニアへの道は自城が塞ぎ、守備1名のその城からは出せない。
    monkeypatch.setattr(replan, '_spawned_boss_open', lambda mem: True)
    mem = state(lost=['ユーフォニア'])
    owned = replan._owned(mem)
    blocker = replan._march_blocker(12, HUB, 'ユーフォニア', owned)
    assert blocker in owned
    orders = plan(mem)
    thin = [o['target'] for o in orders if o.get('thin_garrison') is True]
    assert thin and thin[0] == blocker, orders
    # 2人目が着けば、その城から奪還が出る。
    mem = state(lost=['ユーフォニア'])
    mem['world']['garrison'][blocker].append('増援')
    retakes = [o for o in plan(mem) if o.get('purpose') == 'retake']
    assert retakes and retakes[0]['source'] == blocker, retakes


def test_a_retake_that_keeps_failing_stays_behind_the_boss(monkeypatch):
    monkeypatch.setattr(replan, '_spawned_boss_open', lambda mem: True)
    monkeypatch.setattr(replan, '_failed_retakes',
                        lambda mem, record=False: {LOST[1]: ['a', 'b', 'c']})
    orders = plan(state(lost=LOST))
    boss = min(i for i, o in enumerate(orders) if is_boss(o))
    stalled = [i for i, o in enumerate(orders)
               if o.get('purpose') == 'retake' and o['target'] == LOST[1]]
    assert all(i > boss or i == 0 for i in stalled), orders


def test_the_plan_cut_keeps_retakes_and_reinforcements(monkeypatch):
    monkeypatch.setattr(replan, '_spawned_boss_open', lambda mem: True)
    mem = state(hub=30, lost=LOST)
    replan._mechanical_chart(mem, {}, 'a' * 16, 'd')
    orders = mem['plan']['chart_plan']['orders']
    assert len(orders) <= chart_adjust.MAX_ORDERS
    assert {o['target'] for o in orders if o.get('purpose') == 'retake'} >= set(LOST), orders
    assert any(is_boss(o) for o in orders), orders
    assert any('守備1名' in (o.get('note') or '') for o in orders), orders


def test_the_plan_cut_does_not_promote_a_failing_retake(monkeypatch):
    monkeypatch.setattr(replan, '_spawned_boss_open', lambda mem: True)
    monkeypatch.setattr(replan, '_failed_retakes',
                        lambda mem, record=False: {LOST[1]: ['a', 'b', 'c']})
    mem = state(hub=30, lost=LOST)
    replan._mechanical_chart(mem, {}, 'a' * 16, 'd')
    orders = mem['plan']['chart_plan']['orders']
    boss = min(i for i, o in enumerate(orders) if is_boss(o))
    assert all(i > boss or i == 0 for i, o in enumerate(orders)
               if o.get('purpose') == 'retake' and o['target'] == LOST[1]), orders


def _thin(mem, castle):
    return [o for o in replan._thin_garrison_moves(mem, replan._owned(mem), set())
            if o['target'] == castle]


def test_a_castle_under_attack_is_reinforced_beyond_two_defenders():
    # g1754 2026-12-22 16:36-17:13: シュガーとカインの2名で5回守り、増援0で落ちた。
    mem = state()
    full(mem)
    mem['world']['garrison']['ファンゴル'] = ['シュガー', 'カイン']
    mem['defense_seen'] = {'ファンゴル': 950}
    moves = _thin(mem, 'ファンゴル')
    assert len(moves) == 2 and len({o['general'] for o in moves}) == 2
    assert [o.get('contested') for o in moves] == [True, None]     # the 4th waits for the boss wave
    mem['tick'] = 950 + replan.CONTESTED_TICKS + 1
    assert len(_thin(mem, 'ファンゴル')) == 1               # three are enough again


def test_generals_already_on_the_way_count_as_defenders():
    mem = state()
    mem['defense_seen'] = {'ファンゴル': 950}
    assert len(_thin(mem, 'ファンゴル')) >= 1
    mem['world']['sorties'] = {f's{i}': {
        'general': f'増援{i}', 'source': HUB, 'target': 'ファンゴル', 'purpose': 'move',
        'status': 'en_route', 'tick': 960} for i in range(3)}
    assert _thin(mem, 'ファンゴル') == []


def test_the_reinforcement_of_an_attacked_castle_leads_the_boss_wave():
    mem = ready(defense_seen={'ファンゴル': 950})
    orders = plan(mem)
    first_boss = min(i for i, o in enumerate(orders)
                     if is_boss(o) and o.get('source_probe') is not True)
    assert any(o['target'] == 'ファンゴル' and o.get('thin_garrison') is True
               for o in orders[:first_boss]), orders


def test_a_quiet_castle_with_one_defender_is_not_forgotten():
    mem = state()
    full(mem)
    mem['world']['garrison']['ファンゴル'] = ['a', 'b']
    mem['world']['garrison']['ブラックランド'] = ['c']
    mem['defense_seen'] = {'ファンゴル': 950}
    targets = [o['target'] for o in replan._thin_garrison_moves(mem, replan._owned(mem), set())]
    assert targets[0] == 'ファンゴル' and len(set(targets)) > 1, targets


@pytest.mark.parametrize('garrison', [None, ['シュガー', 'カイン']])
def test_an_unread_or_beaten_garrison_counts_as_one_defender(garrison):
    # 17:09 にシュガーが敗れても、一覧には17:13の失陥まで2名のまま残っていた。
    mem = state(defense_seen={'ファンゴル': 950}, general_location_unknown=['シュガー', 'カイン'])
    mem['world']['general_location_unknown'] = ['シュガー', 'カイン']
    mem['world']['garrison']['ファンゴル'] = garrison
    assert sum(o.get('contested') is True for o in _thin(mem, 'ファンゴル')) >= 1


def test_a_castle_read_as_empty_needs_one_more_than_an_unread_one():
    mem = state(defense_seen={'ファンゴル': 950})
    mem['world']['garrison']['ファンゴル'] = []
    mem['world']['garrison'].update({c: ['x', 'y', 'z'] for c in NORMAL
                                     if c not in (HUB, HOME, 'ファンゴル')})
    empty = sum(o.get('contested') is True for o in _thin(mem, 'ファンゴル'))
    mem['world']['garrison']['ファンゴル'] = None
    assert empty == sum(o.get('contested') is True for o in _thin(mem, 'ファンゴル')) + 1


def test_every_kind_of_unread_march_is_counted_once():
    mem = state()
    mem['world']['garrison_tick'] = {'ファンゴル': 940}
    row = {'source': HUB, 'target': 'ファンゴル', 'tick': 960}
    mem['world']['sorties'] = {
        'a': {**row, 'general': 'あ', 'purpose': 'move', 'status': 'overdue'},
        'b': {**row, 'general': 'い', 'purpose': 'move', 'status': 'launched_unconfirmed'},
        'c': {**row, 'general': 'う', 'purpose': 'retake', 'status': 'overdue'},
        'd': {**row, 'general': 'え', 'purpose': 'retake', 'status': 'arrived'}}
    assert replan._inbound_defenders(mem, 'ファンゴル') == (3, 1)
    mem['world']['garrison_tick'] = {'ファンゴル': 970}      # read since: the list decides
    assert replan._inbound_defenders(mem, 'ファンゴル') == (0, 0)
    mem['world']['garrison_tick'] = {'ファンゴル': 940}
    mem['tick'] = 960 + replan.CONTESTED_MARCH_TICKS         # lost on the road
    assert replan._inbound_defenders(mem, 'ファンゴル') == (0, 0)


def test_the_winner_of_a_retake_is_not_counted_twice():
    mem = state(defense_seen={'ファンゴル': 950})
    full(mem)
    mem['world']['garrison']['ファンゴル'] = None
    before = len(_thin(mem, 'ファンゴル'))
    mem['world']['sorties'] = {'r': {'general': 'あ', 'source': HUB, 'target': 'ファンゴル',
                                     'purpose': 'retake', 'status': 'arrived', 'tick': 960}}
    assert len(_thin(mem, 'ファンゴル')) == before == 3


def test_the_boss_wave_gets_its_turn_after_three_other_launches():
    mem = ready(defense_seen={'ファンゴル': 950})
    mem['world']['sorties'] = {f's{i}': {
        'general': f'増援{i}', 'source': HUB, 'target': 'ブラックランド', 'purpose': 'move',
        'status': 'arrived', 'tick': 960 + i} for i in range(replan.WAVE_TURN)}
    orders = plan(mem)
    boss = min(i for i, o in enumerate(orders)
               if is_boss(o) and o.get('source_probe') is not True)
    thin = [i for i, o in enumerate(orders) if o.get('contested') is True]
    assert thin and boss < min(thin), orders
    mem['world']['sorties']['w'] = {'general': '先発', 'source': HUB, 'target': 'ボス',
                                    'status': 'closed', 'tick': 970}
    orders = plan(mem)
    boss = min(i for i, o in enumerate(orders)
               if is_boss(o) and o.get('source_probe') is not True)
    assert min(i for i, o in enumerate(orders) if o.get('contested') is True) < boss, orders


def test_evening_out_never_thins_a_front_castle_below_three():
    mem = ready()
    for castle in replan.CH12_FRONT_CASTLES:
        mem['world']['garrison'][castle] = [f'{castle}{i}' for i in range(3)]
    orders = plan(mem)
    assert not [o for o in orders if o.get('garrison_rotate') is True
                and o['source'] in replan.CH12_FRONT_CASTLES], orders
