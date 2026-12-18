"""第12話: 本城の在城名簿を1ページ読みで縮めず、募集でも消さない（v1991）。

2026-12-15 本番 g1639（第12話 20-1）: 主人公はハブのヘリオポリスへ移ったのに、
本城アルマムーンに18名が滞留していた。出撃と補強は、ヘリオポリスと前線の
城から抜かれていた。計画層と実行ゲートが本城を3名（当時の CH12_HOME_KEEP）と見て、
本城発の注文を全て止めていたため。原因は2つあった。
- 一覧を最後まで読んで18〜20名を記録した直後、名指しの将軍で止まった
  1ページ読み（4名）が「新しい読み」として完全読みを置き換えた。その将軍が
  出発すると3名になった。
- 月初の募集のたびに、主人公の居ない本城の完全読みまで消していた。

本ファイルは次を固定する。
- 1ページ読みは在城の下限。完全読みより新しくても置き換えず、足し合わせる。
- 本城からの送出は、主人公ハブ在城後の動的 keep（1名）になったところで止まる。
- 主人公が別の城に居ると分かっていれば、募集は本城の名簿を消さない。

本番はメカニカル計画（DOCICH_HANJUKU_SPEEDRUN_CHART 未設定）なので、
各テストで env を外して本番と同じ経路を検証する。
"""
import pytest

from docich import hanjuku_chart as chart
from docich import hanjuku_policy as policy
from docich.hanjuku.state.regions import flow as _flow, world as _world
from docich.hanjuku.strategy import orders, replan, routes
from docich.hanjuku_screen import parse
from test_hanjuku_chart_bot import month_canvas

HOME = chart.home_castle(12)
HUB = chart.hero_hub(12)
HERO = chart.HERO
CAP6 = ['ワフェルダ', 'ブラックランド', 'アファニア', 'ヘリオポリス',
        'ユーフォニア', 'アトランテ']
BLOCKED_FROM_HOME = {t for s, t in routes.DIRECT_BLOCKED_LEGS[12] if s == HOME}


@pytest.fixture(autouse=True)
def _mechanical_plan(monkeypatch):
    monkeypatch.delenv('DOCICH_HANJUKU_SPEEDRUN_CHART', raising=False)


def _mem(garrison, *, ticks=None, page=None, page_tick=None, **kw):
    world = {'garrison': {c: list(names) for c, names in garrison.items()},
             'garrison_tick': dict(ticks or {}), 'sorties': {}, 'launched_orders': {}}
    if page is not None:
        world['garrison_partial'] = {HOME: list(page)}
        world['garrison_partial_tick'] = {HOME: page_tick}
    mem = {'chapter': 12, 'month': '20-1', 'tick': 1000,
           'captured': list(CAP6), 'lost': [], 'orders': {'12-X1': 'pending'},
           'world': world, '_records': [], 'house_eggs': {},
           'general_location_unknown': [], 'general_statuses': {'statuses': {}}}
    mem.update(kw)
    return mem


def _guards(**extra):
    """前線の各城に守備1名、主人公はハブ（ヘリオポリス）。"""
    garrison = {c: [f'守り{c}'] for c in CAP6}
    garrison[HUB] = [HERO, f'守り{HUB}']
    garrison.update(extra)
    return garrison


def _home_move(general, target='ワフェルダ'):
    return {'step': '12-X1', 'purpose': 'move', 'source': HOME, 'target': target,
            'general': general, 'cards': [], 'after': None}


def _home_sends(mem):
    return [o for o in replan.interim_candidates(mem).values()
            if o.get('source') == HOME and o.get('roster_probe') is not True
            and isinstance(o.get('general'), str)
            and o['general'] != replan.MOVE_ANY_GENERAL]


def _recruit(mem):
    _flow(mem)['month_sub'] = {'kind': 'recruit', 'gold_before': 100, 'key': '20-1',
                               'candidate_names': ['新顔'], 'generals_before': []}
    policy._finish_month_sub(parse(month_canvas(50)), mem, {'recruit': 'opened'})


def test_newer_named_page_adds_to_the_complete_home_roster():
    # 本番の形: 完全読み18名（tick 100）の後、名指しで止まった4名のページ（tick 900）。
    full = [f'h{i}' for i in range(18)]
    mem = _mem(_guards(**{HOME: full}), ticks={HOME: 100}, page=full[:4], page_tick=900)
    orders._garrison_move(mem, full[0], source=HOME)
    assert _world(mem)['garrison_partial'][HOME] == full[1:4]
    roster = routes.sender_roster(mem, HOME)
    assert sorted(roster) == sorted(full[1:])
    # 計画層と実行ゲートは同じ名簿で判定する。
    assert replan._sender_residents(mem, _world(mem)['garrison'], HOME) == roster
    # 旧挙動: ページ3名で ch12_home_keep_three により保留されていた。
    assert orders._ready(_home_move(full[5]), mem) is True
    assert 'ch12_home_keep_three' not in mem


def test_planner_keeps_sending_from_home_after_a_named_page_read():
    full = [f'h{i}' for i in range(15)]
    mem = _mem(_guards(**{HOME: full}), ticks={HOME: 100}, page=full[:4], page_tick=900,
               hero_post={'castle': HUB, 'tick': 950}, orders={})
    orders._garrison_move(mem, full[0], source=HOME)
    sends = _home_sends(mem)
    assert len(sends) >= 4, sends
    named = [o['general'] for o in sends]
    assert len(named) == len(set(named)), sends
    assert not any(o['target'] in BLOCKED_FROM_HOME for o in sends), sends
    # 本城には主人公ハブ在城後の source_keep 以上残る。
    assert len(full) - 1 - len(named) >= routes.source_keep(mem, HOME), sends


def test_home_sends_stop_when_the_true_count_reaches_the_keep():
    full = ['a', 'b', 'c', 'd', 'e', 'f']
    mem = _mem(_guards(**{HOME: full}), ticks={HOME: 100}, page=full[:4], page_tick=900)
    sent = []
    for general in reversed(full):
        order = _home_move(general)
        if not orders._ready(order, mem) or orders._source_spare_missing(order, mem):
            break
        orders._garrison_move(mem, general, source=HOME)
        sent.append(general)
    assert sent == ['f', 'e', 'd', 'c', 'b']
    assert routes.sender_roster(mem, HOME) == ['a']
    # keep=1 は英雄シーケンス用の keep>=3 ゲートではなく、全城共通の
    # 最後の守備将軍ゲートが止める。
    assert 'ch12_home_keep_three' not in mem
    assert orders._source_spare_missing(_home_move('a'), mem) is True


def test_complete_read_newer_than_the_page_is_the_roster():
    mem = _mem({HOME: ['a', 'b', 'c']}, ticks={HOME: 900},
               page=['a', 'b', 'c', 'd', 'e'], page_tick=100)
    assert routes.sender_roster(mem, HOME) == ['a', 'b', 'c']
    assert orders._ready(_home_move('a'), mem) is False


def test_newer_page_adds_arrivals_missing_from_the_older_complete_read():
    mem = _mem({HOME: ['a', 'b', 'c']}, ticks={HOME: 100},
               page=['a', 'b', 'c', 'd'], page_tick=900)
    assert routes.sender_roster(mem, HOME) == ['a', 'b', 'c', 'd']
    assert orders._ready(_home_move('a'), mem) is True


def test_page_alone_is_a_lower_bound_without_names_read_elsewhere():
    mem = _mem({'ワフェルダ': ['c']}, page=['a', 'b', 'c'], page_tick=900)
    assert routes.sender_roster(mem, HOME) == ['a', 'b']
    mem = _mem({})
    assert routes.sender_roster(mem, HOME) is None


def test_complete_roster_name_read_later_in_another_castle_is_not_counted():
    mem = _mem({HOME: ['a', 'b', 'c', 'd'], 'ワフェルダ': ['d']},
               ticks={HOME: 100, 'ワフェルダ': 500})
    assert routes.sender_roster(mem, HOME) == ['a', 'b', 'c']
    assert orders._ready(_home_move('a'), mem) is False
    # 他城の読みの方が古ければ、本城の完全読みを優先する。
    _world(mem)['garrison_tick']['ワフェルダ'] = 50
    assert routes.sender_roster(mem, HOME) == ['a', 'b', 'c', 'd']
    assert orders._ready(_home_move('a'), mem) is True


def test_recruit_keeps_the_home_roster_while_the_hero_stands_at_the_hub():
    full = [f'h{i}' for i in range(15)]
    mem = _mem(_guards(**{HOME: full}), ticks={HOME: 100, HUB: 900},
               hero_post={'castle': HUB, 'tick': 950}, orders={})
    assert orders._hero_station(mem, replan._owned(mem)) == HUB
    _recruit(mem)
    garrison = _world(mem)['garrison']
    # 新顔はハブ（主人公の城）に加わるので、ハブの名簿だけを読み直し対象にする。
    assert HUB not in garrison
    assert garrison[HOME] == full
    # 本城の余剰は月が替わっても計画に使える（旧挙動: 名簿が消えて送出0件）。
    sends = _home_sends(mem)
    assert len(sends) >= 4, sends
    assert len(full) - len(sends) >= routes.source_keep(mem, HOME), sends


def test_recruit_still_rereads_home_when_the_hero_stands_there():
    mem = _mem({HOME: [HERO, 'a', 'b', 'c'], **{c: [f'守り{c}'] for c in CAP6}},
               ticks={HOME: 100})
    _recruit(mem)
    assert HOME not in _world(mem)['garrison']


def test_recruit_without_evidence_of_the_hero_still_rereads_home():
    mem = _mem({HOME: ['a', 'b', 'c', 'd'], HUB: ['e']}, ticks={HOME: 100, HUB: 100})
    assert orders._hero_station(mem, replan._owned(mem)) == HOME
    _recruit(mem)
    garrison = _world(mem)['garrison']
    assert HOME not in garrison
    assert garrison[HUB] == ['e']
