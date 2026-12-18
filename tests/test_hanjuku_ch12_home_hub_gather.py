"""第12話: 主人公がハブに居る間は、本城の将軍を動的 source_keep（この局面では1名）だけ残して全員ハブへ集める（v2007、本城経由の中継は v2010）。

オーナー 2026-12-15: 主人公がハブのヘリオポリスへ移った後も、本城アルマムーン
からの出撃計画がほとんど立たず、将軍が本城に滞留していた。本城の将軍は
主人公ハブ在城後の source_keep（1名）を残して全員ハブへ移動させることを最優先にし、各城への
出撃・分散はその後ハブから行う。

本ファイルは次を固定する。
- 主人公がハブに居て本城に余剰があるなら、本城→ハブの移動（余剰全員）が
  計画の先頭に立つ。奪還・攻撃・ボス波より前。
- その間、本城の将軍は他の注文（攻撃・ボス波・中継）に使わない。
- 本城が動的keep以下、主人公が本城に居る、主人公の居場所が分からない、他章では
  何も変えない。
- 集結の各移動は実行ゲート（動的な本城keep残し）を通る。
- ハブから直接送れない自城（ワフェルダ）が空なら、本城の余剰から1名だけ
  そこへ送る。集結中は本城へ入る移動を出さない（ハブへ戻され往復になる）。

本番はメカニカル計画（DOCICH_HANJUKU_SPEEDRUN_CHART 未設定）なので、
各テストで env を外して本番と同じ経路を検証する。
"""
import pytest

from docich import hanjuku_chart as chart
from docich.hanjuku.strategy import orders, replan, routes

HOME = chart.home_castle(12)
HUB = chart.hero_hub(12)
HERO = chart.HERO
CAP6 = ['ワフェルダ', 'ブラックランド', 'アファニア', 'ヘリオポリス',
        'ユーフォニア', 'アトランテ']
ALL_NORMAL = [c for c in chart.castles(12) if not chart.is_boss_castle(c)]


@pytest.fixture(autouse=True)
def _mechanical_plan(monkeypatch):
    monkeypatch.delenv('DOCICH_HANJUKU_SPEEDRUN_CHART', raising=False)


def state(garrison, captured=CAP6, **kw):
    world = {'sorties': {}, 'garrison': dict(garrison), 'launched_orders': {}}
    mem = {'chapter': 12, 'month': '50-8', 'tick': 1000,
           'captured': list(captured), 'lost': [], 'orders': {},
           'garrison': dict(garrison), 'world': world, 'launched_orders': {},
           '_records': [], 'house_eggs': {}, 'general_location_unknown': [],
           'general_statuses': {'statuses': {}}}
    mem.update(kw)
    return mem


def hub_state(home, captured=CAP6, hub=None, **kw):
    """主人公はハブ（一覧と月次ステータスの両方）。前線の各城に守備1名。"""
    garrison = {c: [f'守り{c}'] for c in captured}
    garrison[HUB] = list(hub) if hub is not None else [HERO, f'守り{HUB}']
    garrison[HOME] = list(home)
    kw.setdefault('hero_post', {'castle': HUB, 'tick': 900})
    return state(garrison, captured, **kw)


def candidates(mem):
    return list(replan.interim_candidates(mem).values())


def gather_of(cands):
    return [o for o in cands if o.get('ch12_hub_gather') is True]


def test_hub_is_heliopolis_and_the_leg_from_home_is_open():
    assert (HOME, HUB) == ('アルマムーン', 'ヘリオポリス')
    assert routes.transfer_allowed({'chapter': 12}, HOME, HUB) is True


def test_every_home_spare_moves_to_the_hub_at_the_head_of_the_plan():
    home = [f'h{i}' for i in range(17)]
    mem = hub_state(home)
    assert orders._hero_station(mem, replan._owned(mem)) == HUB
    cands = candidates(mem)
    gather = gather_of(cands)
    # 主人公がハブに居る局面の本城 keep は1名。17名から1名を残して16名。
    assert len(gather) == 17 - routes.source_keep(mem, HOME), cands
    assert all((o['source'], o['target'], o['purpose']) == (HOME, HUB, 'move')
               for o in gather), gather
    assert len({o['general'] for o in gather}) == len(gather), gather
    # 先頭（読み取り専用プローブを除く）から集結が続き、攻撃・奪還より前に並ぶ。
    real = [o for o in cands if o.get('roster_probe') is not True]
    assert real[:len(gather)] == gather, cands
    # 本城の将軍は他の注文に使わない（中継・攻撃・ボス波・プローブを含めて）。
    assert not any(o.get('source') == HOME for o in cands
                   if o.get('ch12_hub_gather') is not True), cands


def test_the_keep_left_at_home_is_not_planned_elsewhere():
    home = ['a', 'b', 'c', 'd', 'e']
    mem = hub_state(home)
    cands = candidates(mem)
    gather = gather_of(cands)
    assert len(gather) == len(home) - routes.source_keep(mem, HOME)
    kept = set(home) - {o['general'] for o in gather}
    assert len(kept) == routes.source_keep(mem, HOME)
    assert not any(o.get('general') in kept for o in cands), cands


def test_gather_stops_at_the_dynamic_home_keep():
    four = hub_state(['a', 'b', 'c', 'd'])
    assert len(gather_of(candidates(four))) == 4 - routes.source_keep(four, HOME)
    one = hub_state(['a'])
    assert gather_of(candidates(one)) == []


def test_the_hero_at_home_keeps_the_old_plan():
    garrison = {c: [f'守り{c}'] for c in CAP6}
    garrison[HOME] = [HERO] + [f'h{i}' for i in range(14)]
    mem = state(garrison)
    assert orders._hero_station(mem, replan._owned(mem)) == HOME
    assert gather_of(candidates(mem)) == []


def test_unknown_hero_location_keeps_the_old_plan():
    garrison = {c: [f'守り{c}'] for c in CAP6}
    garrison[HOME] = [f'h{i}' for i in range(14)]
    mem = state(garrison)
    # 証拠が無いと _hero_station は本城を返す: 集結しない。
    assert orders._hero_station(mem, replan._owned(mem)) == HOME
    assert gather_of(candidates(mem)) == []


def test_boss_phase_home_boss_waves_become_moves_to_the_hub():
    # ボス戦でも、本城からボスへ直接は出さず、まずハブへ集める
    # （オーナー 2026-11-24: 本城からボスへの直行は道中で吸収される）。
    home = [f'h{i}' for i in range(6)]
    mem = hub_state(home, captured=ALL_NORMAL, hub=[HERO, 's1', 's2'])
    cands = candidates(mem)
    gather = gather_of(cands)
    assert len(gather) == 6 - routes.source_keep(mem, HOME), cands
    real = [o for o in cands if o.get('roster_probe') is not True]
    assert real[:len(gather)] == gather, cands
    assert not any(o.get('source') == HOME and chart.is_boss_castle(o.get('target'))
                   for o in cands), cands


def test_each_gather_move_passes_the_home_keep_gate():
    home = [f'h{i}' for i in range(6)]
    mem = hub_state(home)
    gather = gather_of(candidates(mem))
    assert len(gather) == 6 - routes.source_keep(mem, HOME)
    mem['orders'] = {'12-X1': 'pending'}
    sent = []
    for move in gather:
        order = dict(move, step='12-X1')
        assert orders._ready(order, mem) is True, (move, sent)
        orders._garrison_move(mem, move['general'], source=HOME)
        sent.append(move['general'])
    # keep まで減った本城からはもう出さない（計画もゲートも同じ数え方）。
    assert len(routes.sender_roster(mem, HOME)) == routes.source_keep(mem, HOME)
    assert gather_of(candidates(mem)) == []


def test_a_move_leg_that_failed_this_month_is_not_replanned():
    mem = hub_state([f'h{i}' for i in range(8)],
                    move_leg_failed={f'{HOME}>{HUB}': {'month': '50-8', 'tick': 900}})
    assert gather_of(candidates(mem)) == []


def test_other_chapters_are_untouched():
    mem = {'chapter': 11, 'tick': 100, 'captured': [], 'world': {'garrison': {}}}
    assert replan._ch12_home_hub_gather(mem, set(), set()) == ([], set())


def _empty(mem, castle):
    mem['garrison'][castle] = []
    mem['world']['garrison'][castle] = []
    return mem


def test_an_empty_castle_the_hub_cannot_reach_is_filled_from_home_first():
    # ヘリオポリスからワフェルダへは地形で直接送れない。集結中は本城も予約される
    # ので、空のワフェルダは本城の余剰から1名だけ埋める（ハブからの分散では届かない）。
    assert routes.transfer_allowed({'chapter': 12}, HUB, 'ワフェルダ') is False
    assert routes.transfer_allowed({'chapter': 12}, HOME, 'ワフェルダ') is True
    home = [f'h{i}' for i in range(8)]
    cands = candidates(_empty(hub_state(home), 'ワフェルダ'))
    fill = [o for o in cands if o.get('ch12_hub_gather_fill') is True]
    gather = gather_of(cands)
    assert [(o['source'], o['target']) for o in fill] == [(HOME, 'ワフェルダ')], cands
    # 余剰7名のうち1名がワフェルダ、6名がハブ。本城には1名が残る。
    assert len(gather) == 8 - routes.source_keep(hub_state(home), HOME) - 1, cands
    assert len({o['general'] for o in (*fill, *gather)}) == len(fill) + len(gather)
    real = [o for o in cands if o.get('roster_probe') is not True]
    assert real[:len(fill) + len(gather)] == [*fill, *gather], cands
    assert not any(o.get('source') == HOME for o in cands
                   if o.get('ch12_hub_gather') is not True
                   and o.get('ch12_hub_gather_fill') is not True), cands


def test_an_empty_castle_the_hub_reaches_is_left_to_the_hub():
    # ブラックランドはハブから直接送れるので、本城からは埋めない（全員ハブへ）。
    assert routes.transfer_allowed({'chapter': 12}, HUB, 'ブラックランド') is True
    cands = candidates(_empty(hub_state([f'h{i}' for i in range(8)]), 'ブラックランド'))
    assert not [o for o in cands if o.get('ch12_hub_gather_fill') is True], cands
    assert len(gather_of(cands)) == 8 - routes.source_keep(hub_state([f'h{i}' for i in range(8)]), HOME), cands


@pytest.mark.parametrize('empty', [(), ('ワフェルダ',), ('ワフェルダ', 'ブラックランド')])
def test_nothing_is_moved_into_home_while_gathering(empty):
    # 集結中に本城へ入った将軍は次の計画でハブへ戻されるので、往復になる。
    mem = hub_state([f'h{i}' for i in range(8)], hub=[HERO] + [f'u{i}' for i in range(10)])
    for castle in empty:
        _empty(mem, castle)
    cands = candidates(mem)
    assert gather_of(cands), cands
    assert not [o for o in cands if o.get('target') == HOME
                and o.get('roster_probe') is not True], cands


# オーナー 2026-12-15（選択肢1）: 主人公ハブ在城後の本城がkeep（1名）まで減った後に
# ワフェルダが空になったら、ハブから本城を経由して送る。1手目はハブ→本城、
# 着いて本城が2名になると、本城→ワフェルダの空城補充（ch12_hub_gather_fill）が出る。

def relay_of(cands):
    return [o for o in cands if o.get('ch12_home_relay') is True]


def _relay_state(**kw):
    mem = hub_state(['k1'], hub=[HERO] + [f'u{i}' for i in range(6)], **kw)
    return _empty(mem, 'ワフェルダ')


def test_an_empty_wafelda_is_relayed_from_the_hub_through_home():
    assert routes.transfer_allowed({'chapter': 12}, HUB, HOME) is True
    cands = candidates(_relay_state())
    relay = relay_of(cands)
    assert [(o['source'], o['target'], o['purpose']) for o in relay] == [(HUB, HOME, 'move')], cands
    assert relay[0]['general'] not in (HERO, 'k1'), relay
    # 計画の先頭（読み取り専用プローブを除く）に立つ。
    real = [o for o in cands if o.get('roster_probe') is not True]
    assert real[0] == relay[0], cands
    # 同じ将軍を他の注文に重ねて使わない。
    assert sum(1 for o in cands if o.get('general') == relay[0]['general']) == 1, cands
    # 本城はkeepの1名なので集結・補充は出ない（着いてからの補充は次のテスト）。
    assert not gather_of(cands), cands
    assert not [o for o in cands if o.get('ch12_hub_gather_fill') is True], cands


def test_the_relay_passes_the_execution_gate():
    mem = _relay_state()
    relay = relay_of(candidates(mem))
    assert len(relay) == 1
    mem['orders'] = {'12-R1': 'pending'}
    assert orders._ready(dict(relay[0], step='12-R1'), mem) is True


def test_on_arrival_home_has_two_and_fills_wafelda():
    # 中継の将軍が着いて本城2名: 本城→ワフェルダの補充が1件出て、本城は1名に戻る。
    mem = hub_state(['k1', 'r1'], hub=[HERO] + [f'u{i}' for i in range(5)])
    cands = candidates(_empty(mem, 'ワフェルダ'))
    fill = [o for o in cands if o.get('ch12_hub_gather_fill') is True]
    assert [(o['source'], o['target']) for o in fill] == [(HOME, 'ワフェルダ')], cands
    assert not gather_of(cands) and not relay_of(cands), cands


def test_no_second_relay_while_one_is_on_the_way_to_home():
    mem = _relay_state()
    mem['world']['sorties'] = {'I:relay': {'general': 'u9', 'source': HUB, 'target': HOME,
                                           'purpose': 'move', 'status': 'en_route',
                                           'tick': 990, 'cards': []}}
    assert relay_of(candidates(mem)) == []


@pytest.mark.parametrize('case', ['wafelda_staffed', 'boss_only', 'hero_at_home', 'hub_alone'])
def test_no_relay_outside_its_case(case):
    if case == 'wafelda_staffed':
        mem = hub_state(['k1'], hub=[HERO] + [f'u{i}' for i in range(6)])
    elif case == 'boss_only':
        # ボスだけが残った局面は空城移動をしない（オーナー 2026-11-05）。
        mem = _empty(hub_state(['k1'], captured=ALL_NORMAL,
                               hub=[HERO] + [f'u{i}' for i in range(6)]), 'ワフェルダ')
    elif case == 'hero_at_home':
        garrison = {c: [f'守り{c}'] for c in CAP6}
        garrison[HOME] = [HERO, 'k1', 'k2']
        garrison[HUB] = [f'u{i}' for i in range(6)]
        mem = _empty(state(garrison), 'ワフェルダ')
    else:
        # ハブに主人公しか居なければ送れる将軍が居ない。
        mem = _empty(hub_state(['k1'], hub=[HERO]), 'ワフェルダ')
    assert relay_of(candidates(mem)) == []


def test_a_measured_unlisted_boss_source_is_not_replanned():
    # docich#7021: ボス発の読み取り専用probeは城一覧にボス行が無いため失敗し、
    # PLAN_STALE_TICKS ごとに同じ出撃元へ戻っていた。一覧不在の実測がある章内は
    # ボスを出撃元に使わず、通常城からの奪還・移送へ進む。
    captured = ['ワフェルダ', 'ブラックランド', 'アファニア', 'ヘリオポリス',
                'ユーフォニア', 'アトランテ', 'ディランダ', 'ラグナグ', 'ボス']
    lost = ['ファンゴル', 'バラタリア']
    baseline = state({HOME: ['k1', 'k2']}, captured=captured, lost=lost)
    assert any(o.get('source') == 'ボス' and o.get('source_probe') is True
               for o in candidates(baseline)), candidates(baseline)

    mem = state({HOME: ['k1', 'k2']}, captured=captured, lost=lost,
                castle_unlisted_sources={'ボス': 900})
    cands = candidates(mem)
    assert not any(o.get('source') == 'ボス' for o in cands), cands
    assert any(o.get('source') == 'ユーフォニア' and o.get('target') == 'バラタリア'
               for o in cands), cands


def test_an_unlisted_transfer_destination_is_not_replanned():
    mem = _relay_state()
    assert relay_of(candidates(mem)), candidates(mem)
    mem = _relay_state(castle_unlisted_sources={HOME: 900})
    assert relay_of(candidates(mem)) == []
