"""第12話: 本城アルマムーンへの滞留（10〜15名）を前線へ押し出す。

Owner 2026-12-14: アルマムーンに将軍が滞留しすぎ、多すぎて効率が悪い。
もっと前線への押し出し、出撃を多くしないと効率が悪い。

旧挙動（実測）: 本城15名でも候補は移動5件（うち同一将軍の二重予約で実質4名）
で攻撃ゼロ件、ボス集結局面では3件のみだった。本ファイルは次を固定する。
- 中継押し出しは同一将軍を二重予約しない。実測在城が確認できる宛先に限り
  見込み人数（実測+未確認転送+今計画予約）が上限未満なら複数名押し出せる。
- 本城の残留3名（routes.source_keep / ch12_home_keep_three）は計画層と
  実行ゲートで一致する。未読/空の宛先への送り込みは従来どおり禁止（#3037）。
- ボス集結の追従は6名まで。ready後はボス波と同一計画で補充を発射する。
- 波状攻撃は複数目標へ回り、目標ごとの同時行軍は上限以内に収まる。

本番はメカニカル計画（DOCICH_HANJUKU_SPEEDRUN_CHART 未設定）なので、
各テストで env を外して本番と同じ経路を検証する。
"""
import pytest

from docich import hanjuku_chart as chart
from docich.hanjuku.state.regions import world as _world
from docich.hanjuku.strategy import orders, replan, routes

HOME = chart.home_castle(12)
HERO = chart.HERO
CAP6 = ['ワフェルダ', 'ブラックランド', 'アファニア', 'ヘリオポリス',
        'ユーフォニア', 'アトランテ']
ALL_NORMAL = CAP6 + ['ファンゴル', 'ディランダ', 'バラタリア', 'ラグナグ']


@pytest.fixture(autouse=True)
def _mechanical_plan(monkeypatch):
    monkeypatch.delenv('DOCICH_HANJUKU_SPEEDRUN_CHART', raising=False)


def state(garrison, captured, *, lost=(), sorties=None, world_extra=None, **kw):
    world = {'sorties': dict(sorties or {}), 'garrison': dict(garrison),
             'launched_orders': {}}
    world.update(world_extra or {})
    mem = {'chapter': 12, 'month': '50-8', 'tick': 1000,
           'captured': list(captured), 'lost': list(lost), 'orders': {},
           'garrison': dict(garrison), 'world': world, 'launched_orders': {},
           '_records': [], 'house_eggs': {}, 'general_location_unknown': [],
           'general_statuses': {'statuses': {}}}
    mem.update(kw)
    return mem


def candidates(mem):
    return list(replan.interim_candidates(mem).values())


def named(cands):
    return [o['general'] for o in cands
            if isinstance(o.get('general'), str)
            and o['general'] != replan.MOVE_ANY_GENERAL]


def test_home15_relays_many_unique_generals_and_keeps_three():
    garrison = {HOME: [HERO] + [f'h{i}' for i in range(14)],
                **{c: [f'守り{c}'] for c in CAP6}}
    cands = candidates(state(garrison, CAP6))
    from_home = [o for o in cands if o.get('source') == HOME
                 and o.get('purpose') == 'move']
    assert len(from_home) >= 6, cands
    assert len(named(cands)) == len(set(named(cands))), cands
    # 本城からは直行禁止4城へ直接は送らない。
    assert not any(o['target'] in ('バラタリア', 'ラグナグ', 'ファンゴル', 'ディランダ')
                   for o in from_home), from_home
    # ワフェルダとブラックランドの両方へ複数名押し出す。
    targets = [o['target'] for o in from_home]
    assert targets.count('ワフェルダ') >= 2 and targets.count('ブラックランド') >= 2, targets
    # 通常の押し出しはシーケンス核（護衛2・主人公1・待機1）を侵さない。
    # 護衛と主人公自体も同じ計画に乗るため、最終的に確実に残るのは待機1名以上。
    sent = {o['general'] for o in from_home if o['general'] != replan.MOVE_ANY_GENERAL}
    assert 15 - len(sent) >= 1
    ordinary = {o['general'] for o in from_home
                if o.get('hero_escort_move') is not True
                and o.get('hero_hub_move') is not True
                and o['general'] != replan.MOVE_ANY_GENERAL}
    assert len(ordinary) <= 15 - routes.HERO_SORTIE_MIN


def test_scenario_b6_sends_three_then_front_attacks_after_arrival():
    garrison = {HOME: [HERO, 'a', 'b', 'c', 'd', 'e'],
                **{c: [f'守り{c}'] for c in CAP6}}
    first = candidates(state(garrison, CAP6))
    sent = [o for o in first if o.get('source') == HOME and o.get('purpose') == 'move']
    # ヘリオポリスはハブ移動としてボス開放前に発火する（主人公1件を含む）。
    # 第12話の本城→ハブは護衛2名を先に確保し、核4名を超える余剰2名が中継へ出る。
    assert any(o.get('hero_hub_move') is True and o['general'] == HERO for o in sent), sent
    escort_sent = [o for o in sent if o.get('hero_escort_move') is True]
    relay_sent = [o for o in sent if o['general'] != HERO
                  and o.get('hero_escort_move') is not True]
    assert len(escort_sent) == 2, first
    assert len(relay_sent) == 2, first          # 本城6名 - シーケンス核4名
    assert len({o['general'] for o in (*escort_sent, *relay_sent)}) == 4
    # 到着後の世界状態で組み直すと前線から攻撃が出る。
    arrived = {c: list(names) for c, names in garrison.items()}
    for order in sent:
        arrived[HOME].remove(order['general'])
        arrived.setdefault(order['target'], []).append(order['general'])
    second = candidates(state(arrived, CAP6))
    attacks = [o for o in second if o.get('purpose') in ('attack', 'retake')]
    assert attacks, second
    assert any(o['source'] == 'ワフェルダ' for o in attacks), attacks
    assert any(o['source'] == 'ブラックランド' for o in attacks), attacks
    assert len(named(second)) == len(set(named(second))), second


def _en_route_move(general, source, target, tick=900, status='en_route'):
    return {'general': general, 'source': source, 'target': target,
            'purpose': 'move', 'status': status, 'tick': tick, 'cards': []}


def test_relay_bursts_into_measured_castle_despite_heading_but_stops_at_cap():
    # ワフェルダ: 実測1名 + 行軍中1名。heading 中でも見込み2 < cap5 なら追加で送れる。
    garrison = {HOME: [HERO, 'a', 'b', 'c', 'd', 'e', 'f'],
                **{c: [f'守り{c}'] for c in CAP6}}
    sorties = {'I:x:1': _en_route_move('z1', HOME, 'ワフェルダ')}
    cands = candidates(state(garrison, CAP6, sorties=sorties))
    assert any(o.get('source') == HOME and o.get('target') == 'ワフェルダ'
               and o.get('purpose') == 'move' for o in cands), cands

    # 実測2名 + 未確認3名 = 見込み5で上限到達。ワフェルダへはもう送らない。
    garrison['ワフェルダ'] = ['守りワフェルダ', '増援ワフェルダ']
    sorties = {f'I:x:{i}': _en_route_move(f'z{i}', HOME, 'ワフェルダ')
               for i in range(3)}
    cands = candidates(state(garrison, CAP6, sorties=sorties))
    assert not any(o.get('target') == 'ワフェルダ' and o.get('purpose') == 'move'
                   and o.get('source') == HOME for o in cands), cands
    assert any(o.get('target') == 'ブラックランド' for o in cands), cands


def test_relay_never_sends_to_unread_castle_with_unread_dispatch():
    # #3037 回帰: 宛先が未読で未確認転送が残る間は1件も送らない。
    garrison = {HOME: [HERO, 'a', 'b', 'c', 'd', 'e', 'f'],
                **{c: [f'守り{c}'] for c in CAP6}}
    del garrison['ワフェルダ']
    sorties = {'I:x:1': _en_route_move('z1', HOME, 'ワフェルダ')}
    cands = candidates(state(garrison, CAP6, sorties=sorties))
    assert not any(o.get('target') == 'ワフェルダ' and o.get('purpose') == 'move'
                   for o in cands), cands


def test_staging_gathering_pushes_hero_plus_five_followers():
    garrison = {HOME: [HERO] + [f'h{i}' for i in range(14)],
                **{c: [f'守り{c}'] for c in ALL_NORMAL}}
    mem = state(garrison, ALL_NORMAL)
    cands = candidates(mem)
    assert routes.staging_phase(mem) == 'gathering'
    assert not any(chart.is_boss_castle(o.get('target')) and o.get('purpose') == 'attack'
                   for o in cands), cands
    hero = [o for o in cands if o.get('general') == HERO]
    followers = [o for o in cands if o.get('staging_follower') is True]
    assert len(hero) == 1 and hero[0]['stage_first'] is True, cands
    # ヘリオポリスの既存守備1名も枠に数えるため追従は5名（計7名で名簿8行未満）。
    assert len(followers) == 5, cands
    assert len(named(cands)) == len(set(named(cands))), cands


def test_staging_ready_hub_gather_leads_then_boss_wave_same_plan():
    # オーナー 2026-12-15: 主人公がハブに居る間は、本城の将軍を動的keepだけ残して全員
    # ハブへ集める移動を最優先にする（v2007）。ボス波はハブからその後に出す。
    # 旧挙動はボス波が先頭で、本城からの追従はその後ろに6名までだった。
    garrison = {HOME: [f'g{i}' for i in range(9)],
                'ヘリオポリス': [HERO, 's1', 's2', 's3'],
                **{c: [f'守り{c}'] for c in ALL_NORMAL if c != 'ヘリオポリス'}}
    mem = state(garrison, ALL_NORMAL,
                hero_post={'castle': 'ヘリオポリス', 'tick': 900},
                boss_staging={'chapter': 12, 'phase': 'ready', 'since': 0,
                              'started': 0, 'reverts': 0, 'hero_at': 'ヘリオポリス'})
    cands = candidates(mem)
    boss = [i for i, o in enumerate(cands)
            if chart.is_boss_castle(o.get('target')) and o.get('purpose') == 'attack']
    gather = [i for i, o in enumerate(cands) if o.get('ch12_hub_gather') is True]
    assert len(gather) == 9 - routes.source_keep(mem, HOME), cands
    assert all((cands[i]['source'], cands[i]['target']) == (HOME, 'ヘリオポリス')
               for i in gather), cands
    assert boss and cands[boss[0]]['general'] == 's1', cands
    assert max(gather) < boss[0], cands
    assert not any(o.get('source') == HOME for o in cands
                   if o.get('ch12_hub_gather') is not True), cands
    assert len(named(cands)) == len(set(named(cands))), cands


def test_staging_inbound_overdue_counts_against_follower_frame():
    garrison = {HOME: [f'g{i}' for i in range(9)],
                'ヘリオポリス': [HERO, 's1'],
                **{c: [f'守り{c}'] for c in ALL_NORMAL if c != 'ヘリオポリス'}}
    sorties = {f'I:od:{i}': _en_route_move(f'v{i}', HOME, 'ヘリオポリス',
                                          tick=100, status='overdue')
               for i in range(5)}
    mem = state(garrison, ALL_NORMAL, sorties=sorties,
                hero_post={'castle': 'ヘリオポリス', 'tick': 900},
                boss_staging={'chapter': 12, 'phase': 'ready', 'since': 0,
                              'started': 0, 'reverts': 0, 'hero_at': 'ヘリオポリス'})
    cands = candidates(mem)
    followers = [o for o in cands if o.get('staging_follower') is True]
    # 未確認5名が枠を圧迫し、追従は1名以下に止まる（拠点の見込み超過を防ぐ）。
    assert len(followers) <= 1, cands


def test_staging_gathers_only_direct_leg_donors():
    garrison = {HOME: [HERO, 'a', 'b'],
                'ブラックランド': ['b1', 'b2', 'b3'],
                'ワフェルダ': ['w1', 'w2', 'w3'],
                'アファニア': ['p1', 'p2', 'p3'],
                **{c: [f'守り{c}'] for c in ALL_NORMAL
                   if c not in (HOME, 'ブラックランド', 'ワフェルダ', 'アファニア')}}
    mem = state(garrison, ALL_NORMAL)
    cands = candidates(mem)
    assert routes.staging_phase(mem) == 'gathering'
    assert any(o.get('source') == 'ブラックランド' and o.get('target') == 'ヘリオポリス'
               for o in cands), cands
    # ワフェルダからの迂回（本城へ戻る経路）と legs 外の直行は集結に使わない。
    stage_moves = [o for o in cands if o.get('staging_follower') is True]
    assert not any(o['source'] in ('ワフェルダ', 'アファニア') for o in stage_moves), stage_moves


def test_waves_spread_across_targets_within_concurrent_cap():
    captured = [c for c in ALL_NORMAL if c not in ('バラタリア', 'ラグナグ')]
    garrison = {HOME: [HERO, 'lonely'],
                'ワフェルダ': ['w1', 'w2', 'w3', 'w4'],
                'ブラックランド': ['b1', 'b2', 'b3', 'b4'],
                'ユーフォニア': ['e1', 'e2'], 'アトランテ': ['a1', 'a2'],
                **{c: [f'守り{c}'] for c in captured
                   if c not in (HOME, 'ワフェルダ', 'ブラックランド', 'ユーフォニア', 'アトランテ')}}
    cands = candidates(state(garrison, captured))
    attacks = [o for o in cands if o.get('purpose') == 'attack']
    by_target = {}
    for order in attacks:
        by_target.setdefault(order['target'], []).append(order)
    assert len(by_target.get('バラタリア', [])) >= 2, attacks
    assert len(by_target.get('ラグナグ', [])) >= 2, attacks
    for target, rows in by_target.items():
        assert len(rows) <= orders.RETAKE_WAVE_CONCURRENT_LIMIT, (target, rows)
    assert len(named(cands)) == len(set(named(cands))), cands
    # 送り出した城には最低1名残る。
    sent_from = {}
    for order in attacks:
        sent_from[order['source']] = sent_from.get(order['source'], 0) + 1
    for castle, count in sent_from.items():
        assert len(set(garrison[castle])) - count >= 1, (castle, sent_from)


def _ready_mem(garrison_home, *, partial=None, partial_tick=None, tick_home=100):
    world = {'garrison': {HOME: list(garrison_home)}, 'sorties': {},
             'garrison_tick': {HOME: tick_home}}
    if partial is not None:
        world['garrison_partial'] = {HOME: list(partial)}
        world['garrison_partial_tick'] = {HOME: partial_tick}
    return {'chapter': 12, 'month': '1-1', 'tick': 1000,
            'captured': ['ワフェルダ', 'ブラックランド'], 'orders': {'12-X1': 'pending'},
            'garrison': {HOME: list(garrison_home)}, 'world': world, '_records': []}


def _move_order(general='a', **kw):
    order = {'step': '12-X1', 'purpose': 'move', 'source': HOME,
             'target': 'ワフェルダ', 'general': general, 'cards': [], 'after': None}
    order.update(kw)
    return order


def test_home_keep_gate_uses_freshest_roster_and_holds_an_unescorted_hero_move():
    from docich.hanjuku.strategy import orders as _orders
    # 古い完全読み3名 + 新しい1ページ読み6名: 偽ブロックしない。
    mem = _ready_mem([HERO, 'a', 'b'], partial=[HERO, 'a', 'b', 'c', 'd', 'e'],
                     partial_tick=900)
    assert _orders._ready(_move_order('c'), mem) is True
    # 本城3名ちょうどでは主人公の集結移動も止まる（出ると残留3名を割るため。
    # 2026-12-14 レビュー必須2で除外を取りやめた）。4名いても、第12話の
    # 本城→ハブ主人公移動は発進確認済み護衛2名がそろうまで通さない。
    mem = _ready_mem([HERO, 'a', 'b'])
    assert _orders._ready(_move_order('a'), mem) is False
    assert _orders._ready(_move_order(HERO, hero_hub_move=True,
                                      target=chart.hero_hub(12)), mem) is False
    mem = _ready_mem([HERO, 'a', 'b', 'c'])
    assert _orders._ready(_move_order(HERO, hero_hub_move=True,
                                      target=chart.hero_hub(12)), mem) is False
    # 主人公の所在が不明なら安全側に本城 keep=3 を維持する。
    mem = _ready_mem(['a', 'b', 'c'])
    assert _orders._ready(_move_order('a'), mem) is False


def test_home_keep_gate_stops_second_consecutive_send_from_four():
    from docich.hanjuku.strategy import orders as _orders
    mem = _ready_mem([HERO, 'a', 'b', 'c'])
    assert _orders._ready(_move_order('a'), mem) is True
    _orders._garrison_move(mem, 'a', source=HOME)
    assert _orders._ready(_move_order('b'), mem) is False


def test_mechanical_step_disambiguates_second_push_while_first_en_route():
    mem = state({}, CAP6, sorties={'I:x:1': _en_route_move('a', HOME, 'ワフェルダ')})
    first = {'source': HOME, 'target': 'ワフェルダ', 'purpose': 'move', 'general': 'b'}
    second = dict(first, general='c')
    assert replan._mechanical_step(first, set(), mem) != replan._mechanical_step(second, set(), mem)
    # 行軍が無ければ従来どおり将軍に依存しない id。
    empty = state({}, CAP6)
    assert (replan._mechanical_step(first, set(), empty)
            == replan._mechanical_step(second, set(), empty))


def _launched_unconfirmed_move(general, source, target, tick=900):
    """本番形式（flows/map.py）: target=None、宛先は launched_orders の snapshot。"""
    return ({'general': general, 'source': source, 'target': None,
             'planned_target': target, 'purpose': 'move',
             'status': 'launched_unconfirmed', 'tick': tick},
            {'general': general, 'source': source, 'target': target,
             'purpose': 'move'})


def test_unconfirmed_count_includes_production_launched_unconfirmed():
    sortie, snapshot = _launched_unconfirmed_move('a', HOME, 'ワフェルダ')
    mem = state({}, CAP6, sorties={'I:x:1': sortie},
                launched_orders={'I:x:1': snapshot})
    assert routes.unconfirmed_move_count(mem, 'ワフェルダ') == 1
    assert routes.unconfirmed_move_count(mem, 'ブラックランド') == 0


def test_en_route_target_none_still_reserves_the_snapshot_destination():
    # docich#7325: once field evidence confirms the launch, production keeps
    # target=None on the sortie row. The destination must stay reserved from
    # the launch snapshot or planners treat the march as absent.
    sortie, snapshot = _launched_unconfirmed_move('a', HOME, 'ワフェルダ')
    sortie['status'] = 'en_route'
    mem = state({}, CAP6, sorties={'I:x:1': sortie},
                launched_orders={'I:x:1': snapshot})
    assert orders._sortie_reserved_target(mem, 'I:x:1', sortie) == 'ワフェルダ'
    assert orders._reserved_target_counts(mem)['ワフェルダ'] == 1


def test_en_route_target_none_falls_back_to_planned_target_after_snapshot_pop():
    # docich#7342: overdue re-dispatch can remove the launch snapshot before
    # the march is read. The sortie row still carries its measured planned cell.
    sortie, snapshot = _launched_unconfirmed_move('a', HOME, 'ワフェルダ')
    sortie['status'] = 'en_route'
    mem = state({}, CAP6, sorties={'I:x:1': sortie},
                launched_orders={'I:x:1': snapshot})
    _world(mem)['launched_orders'].pop('I:x:1')
    assert orders._sortie_reserved_target(mem, 'I:x:1', sortie) == 'ワフェルダ'
    assert routes._reserved_move_target(mem, 'I:x:1', sortie) == 'ワフェルダ'


def test_mechanical_step_disambiguates_launched_unconfirmed_same_leg():
    sortie, snapshot = _launched_unconfirmed_move('a', HOME, 'ワフェルダ')
    mem = state({}, CAP6, sorties={'I:x:1': sortie},
                launched_orders={'I:x:1': snapshot})
    first = {'source': HOME, 'target': 'ワフェルダ', 'purpose': 'move', 'general': 'b'}
    second = dict(first, general='c')
    assert replan._mechanical_step(first, set(), mem) != replan._mechanical_step(second, set(), mem)
    # プローブ将軍は id を変えない（tick 依存の不安定化を避ける。レビュー必須4）。
    probe = dict(first, general=replan.MOVE_ANY_GENERAL)
    assert (replan._mechanical_step(probe, set(), mem)
            == replan._mechanical_step(probe, set(), state({}, CAP6)))


def _adopt_with_synthetic_candidates(monkeypatch, cands):
    from docich import hanjuku_chart_adjust as chart_adjust
    monkeypatch.setattr(replan, 'interim_candidates',
                        lambda mem, allow_sole=False: dict(cands))
    monkeypatch.setattr(chart_adjust, 'acceptable_orders',
                        lambda chapter, orders: (list(orders), []))
    monkeypatch.setattr(chart_adjust, 'validate', lambda doc: doc)
    mem = {'chapter': 12, 'tick': 1000, 'month': '50-8', '_records': [],
           'captured': ['ワフェルダ'], 'orders': {},
           'world': {'sorties': {}, 'garrison': {}}, 'plan': {'orders': {}},
           'gold': 100}
    replan._mechanical_chart(mem, {}, 'rid-trim', 'digest-trim')
    return (mem.get('plan', {}).get('chart_plan') or {}).get('orders') or []


def test_trim_keeps_all_waves_when_under_protected_cap(monkeypatch):
    cands = {}
    for i in range(10):
        cands[f'attack_{i}'] = {'general': f'g{i}', 'source': HOME,
                                'target': 'ワフェルダ', 'cards': [], 'after': None,
                                'purpose': 'attack'}
    for i in range(8):
        cands[f'move_{i}'] = {'general': f'm{i}', 'source': HOME,
                              'target': 'ヘリオポリス', 'cards': [], 'after': None,
                              'purpose': 'move', 'staging_follower': True}
    adopted = _adopt_with_synthetic_candidates(monkeypatch, cands)
    generals = {o['general'] for o in adopted}
    assert len(adopted) == 16, adopted
    assert {f'g{i}' for i in range(10)} <= generals, adopted   # 波が落ちない


def test_trim_reserves_move_slots_when_protected_exceeds_cap(monkeypatch):
    cands = {}
    for i in range(4):
        cands[f'boss_{i}'] = {'general': f'b{i}', 'source': 'ヘリオポリス',
                              'target': chart.boss_castle(12), 'cards': [],
                              'after': None, 'purpose': 'attack'}
    for i in range(14):
        cands[f'attack_{i}'] = {'general': f'g{i}', 'source': HOME,
                                'target': 'ワフェルダ', 'cards': [], 'after': None,
                                'purpose': 'attack'}
    for i in range(6):
        cands[f'move_{i}'] = {'general': f'm{i}', 'source': HOME,
                              'target': 'ヘリオポリス', 'cards': [], 'after': None,
                              'purpose': 'move', 'staging_follower': True}
    adopted = _adopt_with_synthetic_candidates(monkeypatch, cands)
    moves = [o for o in adopted if o['purpose'] == 'move']
    assert len(adopted) == 16, adopted
    assert len(moves) >= 1, adopted     # 保護対象超過時も移動が残る
    assert sum(1 for o in adopted if chart.is_boss_castle(o['target'])) == 4, adopted


def test_ch8_relay_books_no_duplicate_general():
    mem = {'chapter': 8, 'month': '20-8', 'tick': 100,
           'captured': ['おかざき', 'おだわら', 'しらかわ', 'ながはま',
                        'まつやま', 'いちじょうだに'],
           'lost': [], 'orders': {},
           'garrison': {'あるまむーん': ['どうし', 'アルファルファ', 'ベータ', 'ガンマ'],
                        'おかざき': ['守りおかざき'], 'おだわら': ['守りおだわら'],
                        'しらかわ': ['守りしらかわ'], 'ながはま': ['守りながはま'],
                        'まつやま': ['守りまつやま'], 'いちじょうだに': ['守りいちじょうだに']},
           'world': {'sorties': {}}, 'launched_orders': {}, '_records': [],
           'house_eggs': {}, 'general_location_unknown': []}
    cands = list(replan.interim_candidates(mem).values())
    names = [o['general'] for o in cands
             if isinstance(o.get('general'), str)
             and o['general'] != replan.MOVE_ANY_GENERAL]
    assert len(names) == len(set(names)), cands


def test_ch12_arrival_probe_is_not_advanced_to_200_ticks():
    # 第12話のホップは200tickでは着かない。全面繰り上げは未読転送を既読扱いにし、
    # プローブ自体を消してしまうため、従来どおり busy 窗内では出ない。
    mem = state({}, CAP6, sorties={'I:x:1': _en_route_move('a', HOME, 'ワフェルダ', tick=700)})
    assert routes.arrival_probe_due(mem, 'ワフェルダ') is False
    assert routes.unread_dispatches(mem, 'ワフェルダ')


def test_hub_gather_survives_retakes_stalled(monkeypatch):
    # レビュー必須1回帰の後継: retakes_stalled でも本城→ハブの移動は消えない。
    # オーナー 2026-12-15（v2007）: 主人公がハブに居る間は、ボス集結の追従ではなく
    # ハブ集結（主人公ハブ在城後の本城keepは1名）が本城の将軍を運び、計画の先頭に立つ。
    monkeypatch.setattr(replan, '_retakes_stalled', lambda mem, blocking: True)
    garrison = {HOME: [f'g{i}' for i in range(9)], 'ヘリオポリス': ['s1'],
                **{c: [f'守り{c}'] for c in ALL_NORMAL if c != 'ヘリオポリス'}}
    sorties = {'I:hero': {'general': HERO, 'source': HOME, 'target': 'ヘリオポリス',
                          'purpose': 'move', 'status': 'arrived', 'tick': 800}}
    mem = state(garrison, ALL_NORMAL, sorties=sorties,
                hero_post={'castle': 'ヘリオポリス', 'tick': 900},
                boss_staging={'chapter': 12, 'phase': 'gathering', 'since': 0,
                              'started': 0, 'reverts': 0})
    cands = candidates(mem)
    gather = [o for o in cands if o.get('ch12_hub_gather') is True]
    assert len(gather) == 9 - routes.source_keep(mem, HOME), cands
    first = next(o for o in cands if o.get('roster_probe') is not True)
    assert first.get('ch12_hub_gather') is True, cands
    assert not any(o.get('staging_follower') is True and o.get('source') == HOME
                   for o in cands), cands


def test_planner_uses_freshest_roster_for_crowded_home():
    # 古い完全読み3名 + 新しい1ページ読み8名: 計画層も最新読みで本城から押し出す。
    garrison = {c: [f'守り{c}'] for c in CAP6}
    garrison[HOME] = [HERO, 'a', 'b']
    world_extra = {'garrison_partial': {HOME: [HERO] + [f'p{i}' for i in range(7)]},
                   'garrison_partial_tick': {HOME: 900},
                   'garrison_tick': {HOME: 100}}
    mem = state(garrison, CAP6, world_extra=world_extra)
    cands = candidates(mem)
    from_home = [o for o in cands if o.get('source') == HOME
                 and o.get('purpose') == 'move']
    assert from_home, cands


def test_home_keep_gate_excludes_generals_confirmed_elsewhere():
    from docich.hanjuku.strategy import orders as _orders
    mem = _ready_mem([HERO, 'a', 'b'], partial=[HERO, 'a', 'b', 'c', 'd'],
                     partial_tick=900)
    mem['world']['garrison']['ワフェルダ'] = ['c', 'd']
    mem['garrison']['ワフェルダ'] = ['c', 'd']
    # 実態は3名（c,d は他城在籍）なので通常の送出は止まる。
    assert _orders._ready(_move_order('a'), mem) is False


def test_empty_castle_fill_keeps_three_at_home():
    garrison = {HOME: [HERO, 'a', 'b'], 'ワフェルダ': [],
                **{c: [f'守り{c}'] for c in CAP6 if c != 'ワフェルダ'}}
    cands = candidates(state(garrison, CAP6))
    assert not any(o.get('source') == HOME and o.get('target') == 'ワフェルダ'
                   for o in cands), cands


def test_trim_reserves_four_move_slots_at_protected_15(monkeypatch):
    cands = {}
    for i in range(15):
        cands[f'attack_{i}'] = {'general': f'g{i}', 'source': HOME,
                                'target': 'ワフェルダ', 'cards': [], 'after': None,
                                'purpose': 'attack'}
    for i in range(6):
        cands[f'move_{i}'] = {'general': f'm{i}', 'source': HOME,
                              'target': 'ヘリオポリス', 'cards': [], 'after': None,
                              'purpose': 'move', 'staging_follower': True}
    adopted = _adopt_with_synthetic_candidates(monkeypatch, cands)
    moves = [o for o in adopted if o['purpose'] == 'move']
    assert len(adopted) == 16, adopted
    assert len(moves) >= 4, adopted


def test_burst_probe_at_most_one_per_donor():
    # 1名城の到着プローブは1計画に1県まで（重複プローブで枠を使わない）。
    garrison = {HOME: [HERO], **{c: [f'守り{c}'] for c in CAP6}}
    sorties = {'I:x:1': _en_route_move('z1', 'ワフェルダ', HOME, tick=100)}
    cands = candidates(state(garrison, CAP6, sorties=sorties))
    probes = [o for o in cands if o.get('source') == HOME
              and o.get('general') == replan.MOVE_ANY_GENERAL
              and '中継' in o.get('note', '')]
    assert len(probes) <= 1, cands


def test_waves_respect_inflight_cap_per_target():
    captured = [c for c in ALL_NORMAL if c not in ('バラタリア', 'ラグナグ')]
    garrison = {HOME: [HERO, 'lonely'],
                'ワフェルダ': ['w1', 'w2', 'w3', 'w4'],
                'ブラックランド': ['b1', 'b2', 'b3', 'b4'],
                **{c: [f'守り{c}'] for c in captured
                   if c not in (HOME, 'ワフェルダ', 'ブラックランド')}}
    sorties = {'I:inf:1': {'general': 'x1', 'source': 'ワフェルダ', 'target': 'バラタリア',
                           'purpose': 'attack', 'status': 'en_route', 'tick': 900},
               'I:inf:2': {'general': 'x2', 'source': 'ブラックランド', 'target': 'バラタリア',
                           'purpose': 'attack', 'status': 'en_route', 'tick': 900}}
    cands = candidates(state(garrison, captured, sorties=sorties))
    barataria = [o for o in cands if o.get('target') == 'バラタリア'
                 and o.get('purpose') == 'attack']
    # 行軍中2件 + 計画分は同時上限3以下。
    assert len(barataria) <= 1, barataria
