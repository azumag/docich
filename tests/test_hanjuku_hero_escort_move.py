"""主人公移動の前に追従2名を先行移動させる（``hero_escort_move``）。

主人公（どうし）が別の城へ移る際、奪取直後で駐留が少ない城へ単独先行
しないよう、移動先への他将軍2名の移動指示を主人公より前に並べる。
移動元の残留（主人公 + ``routes.source_keep`` 名）は侵さず、既に行軍中・
計画済みの同宛先移動は不足分に充てる。先行将軍は卵持ち（使える卵を保持）
でなければならず、新規選出は強い順に行う。発進選択でも、先行移動が
未発進の間は主人公移動を先に出さない。
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich import hanjuku_chart as chart
from docich.hanjuku.state.regions import plan as _plan_region, world as _world
from docich.hanjuku.strategy import orders, replan, routes

HERO = chart.HERO
HOME = chart.home_castle(1)          # アルマムーン
HUB = chart.hero_hub(1)              # ジョンリギ
OTHER = 'キカンドン'


@pytest.fixture(autouse=True)
def _mechanical(monkeypatch):
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)


def mem_ch1(garrison, sorties=None, egg_holders=None):
    """卵持ちは既定で在城・行軍中の全員（実名の静的卵判定に依存しないため）。

    ``egg_holders`` を渡した場合はその名前だけを卵持ちとして記録する
    （実名の静的判定で選びたいテスト用に空集合も渡せる）。
    """
    sorties = dict(sorties or {})
    if egg_holders is None:
        holders = {name for names in garrison.values() for name in names}
        holders |= {s.get('general') for s in sorties.values()
                    if isinstance(s, dict)}
        holders.discard(HERO)
        egg_holders = holders
    mem = {'chapter': 1, 'month': '1-1', 'tick': 1000, '_records': [],
           'captured': [HOME, HUB, OTHER], 'lost': [],
           'egg_types': {name: 'まねっこ' for name in egg_holders},
           'egg_uses': {name: 4 for name in egg_holders}, 'house_eggs': {}}
    _world(mem)['garrison'] = dict(garrison)
    _world(mem)['sorties'] = sorties
    return mem


def hero_move(source=HOME, **kw):
    order = {'general': HERO, 'source': source, 'target': HUB, 'cards': [],
             'after': None, 'purpose': 'move', 'hero_hub_move': True, 'note': 'x'}
    order.update(kw)
    return order


def move(general, source, target, **kw):
    order = {'general': general, 'source': source, 'target': target, 'cards': [],
             'after': None, 'purpose': 'move', 'note': 'x'}
    order.update(kw)
    return order


def indices(cands, flag):
    return [i for i, o in enumerate(cands) if o.get(flag) is True]


# --------------------------------------------------------------- helper

def test_two_escorts_from_the_hero_castle_keep_the_resident():
    # 主人公+3名（計4名、source_keep=1）: 先行2名を出しても主人公+残留1名が残る。
    garrison = {HOME: [HERO, 'g1', 'g2', 'g3'], HUB: ['h1'], OTHER: ['k1']}
    mem = mem_ch1(garrison)
    result = replan._prepend_hero_escort_moves(
        mem, {HOME, HUB, OTHER}, garrison, set(), hero_move(), [])
    assert [o['general'] for o in result] == ['g1', 'g2', HERO]
    assert all(o.get('hero_escort_move') is True for o in result[:2])
    assert result[2].get('hero_hub_move') is True
    remaining = set(garrison[HOME]) - {o['general'] for o in result}
    assert remaining == {'g3'}
    assert len(remaining) == replan._hero_move_source_keep(mem, HOME)


def test_escorts_fall_back_to_other_castles_when_the_source_is_thin():
    # 主人公+1名（計2名）しかいない移動元からは送らず、他城の余剰から2名選ぶ。
    garrison = {HOME: [HERO, 'g1'], HUB: ['h1'], OTHER: ['k1', 'k2', 'k3']}
    mem = mem_ch1(garrison)
    result = replan._prepend_hero_escort_moves(
        mem, {HOME, HUB, OTHER}, garrison, set(), hero_move(), [])
    escorts = result[:2]
    assert [o['general'] for o in escorts] == ['k1', 'k2']
    assert all(o['source'] == OTHER and o['target'] == HUB for o in escorts)
    assert result[2]['general'] == HERO and result[2]['source'] == HOME
    assert 'g1' not in {o['general'] for o in result}   # 主人公の出発条件を壊さない


def _en_route(general, source):
    return {'general': general, 'source': source, 'target': HUB,
            'purpose': 'move', 'status': 'en_route', 'tick': 900, 'cards': []}


def test_one_general_already_heading_needs_only_one_more_escort():
    garrison = {HOME: [HERO, 'g1', 'g2', 'g3', 'g4'], HUB: ['h1'], OTHER: ['k1']}
    mem = mem_ch1(garrison, {'I:1': _en_route('x1', HOME)})
    assert routes.unconfirmed_move_count(mem, HUB, exclude_hero=True) == 1
    result = replan._prepend_hero_escort_moves(
        mem, {HOME, HUB, OTHER}, garrison, set(), hero_move(), [])
    assert [o['general'] for o in result] == ['g1', HERO]
    assert result[0].get('hero_escort_move') is True


def test_two_generals_already_heading_need_no_more_escorts():
    garrison = {HOME: [HERO, 'g1', 'g2', 'g3', 'g4'], HUB: ['h1'], OTHER: ['k1']}
    mem = mem_ch1(garrison, {'I:1': _en_route('x1', HOME),
                             'I:2': _en_route('x2', OTHER)})
    assert routes.unconfirmed_move_count(mem, HUB, exclude_hero=True) == 2
    result = replan._prepend_hero_escort_moves(
        mem, {HOME, HUB, OTHER}, garrison, set(), hero_move(), [])
    assert [o['general'] for o in result] == [HERO]


def test_an_existing_same_target_move_fills_the_shortage_once():
    garrison = {HOME: [HERO, 'g1', 'g2', 'g3'], HUB: ['h1'], OTHER: ['k1', 'k2']}
    existing = [move('e1', OTHER, HUB), move('other', HOME, OTHER)]
    mem = mem_ch1(garrison)
    mem['egg_types']['e1'] = 'まねっこ'      # 既存移動の将軍も卵持ち
    mem['egg_uses']['e1'] = 4
    result = replan._prepend_hero_escort_moves(
        mem, {HOME, HUB, OTHER}, garrison, set(), hero_move(), existing)
    generals = [o['general'] for o in result]
    assert generals.count('e1') == 1                       # 重複生成しない
    assert result[0].get('hero_escort_move') is True        # 既存分を先行へ寄せる
    assert result[1].get('hero_escort_move') is True        # 不足1名を追加
    assert result[2].get('hero_hub_move') is True
    assert 'other' in generals[3:]                          # 他の移動は残りの位置に残る


def test_escort_inherits_stage_first_from_the_hero_move():
    garrison = {HOME: [HERO, 'g1', 'g2', 'g3'], HUB: ['h1'], OTHER: ['k1']}
    result = replan._prepend_hero_escort_moves(
        mem_ch1(garrison), {HOME, HUB, OTHER}, garrison, set(),
        hero_move(stage_first=True), [])
    assert len(result) == 3
    assert all(o.get('stage_first') is True for o in result[:2])


def test_escorts_are_egg_holders_picked_strongest_first():
    # ポセイドン（強いが卵なし）は先行させず、卵持ちの中で強い順に選ぶ。
    # ゼウス (85,13) > アテナ (66,11) > クミン (27,2)。静的卵判定を使うため
    # egg_holders は空集合（記録による上書きなし）にする。
    garrison = {HOME: [HERO, 'クミン', 'ポセイドン', 'ゼウス', 'アテナ'],
                HUB: ['h1'], OTHER: ['k1']}
    mem = mem_ch1(garrison, egg_holders=set())
    assert replan._escort_qualified(mem, 'ゼウス') is True
    assert replan._escort_qualified(mem, 'ポセイドン') is False
    result = replan._prepend_hero_escort_moves(
        mem, {HOME, HUB, OTHER}, garrison, set(), hero_move(), [])
    assert [o['general'] for o in result] == ['ゼウス', 'アテナ', HERO]


def test_no_egg_holder_sends_no_escort_but_the_hero_still_moves():
    # 強い卵なし将軍しかいない場合は先行なしで主人公だけが出る（止めない）。
    garrison = {HOME: [HERO, 'ポセイドン', 'シナモン'], HUB: ['h1'],
                OTHER: ['タルタル', 'k2']}
    mem = mem_ch1(garrison, egg_holders=set())
    result = replan._prepend_hero_escort_moves(
        mem, {HOME, HUB, OTHER}, garrison, set(), hero_move(), [])
    assert [o['general'] for o in result] == [HERO]


def test_a_spent_egg_general_is_not_an_escort():
    # 卵を使い切った将軍は卵持ちに数えない。
    garrison = {HOME: [HERO, 'g1', 'g2', 'g3'], HUB: ['h1'], OTHER: ['k1']}
    mem = mem_ch1(garrison)
    mem['egg_uses']['g1'] = 0
    mem['house_eggs'] = {'g1': {'egg': 'まねっこ', 'uses': 0}}
    result = replan._prepend_hero_escort_moves(
        mem, {HOME, HUB, OTHER}, garrison, set(), hero_move(), [])
    assert [o['general'] for o in result] == ['g2', 'g3', HERO]


def _mem_ch12(garrison, captured):
    mem = {'chapter': 12, 'month': '50-1', 'tick': 1000, '_records': [],
           'captured': list(captured), 'lost': [],
           'egg_types': {}, 'egg_uses': {}, 'house_eggs': {}, 'gold': 100}
    _world(mem)['garrison'] = dict(garrison)
    _world(mem)['sorties'] = {}
    return mem


def test_ch12_heliopolis_is_a_hub_and_the_hero_move_needs_no_boss_phase():
    # 第12話: ヘリオポリスはハブ移動の宛先。ボス開放前でも自城になれば
    # _hero_hub_move が発火し、先行2名（卵持ちの強い将軍）が前に並ぶ。
    home12 = chart.home_castle(12)
    stage = chart.boss_staging(12)['castle']
    assert chart.hero_hub(12) == stage == 'ヘリオポリス'
    garrison = {home12: [HERO, 'チキータ', 'ゼウス', 'アテナ', 'エピィ', 'クミン'],
                stage: ['守り']}
    mem = _mem_ch12(garrison, [stage])
    owned = {home12, stage}
    move_order = replan._hero_hub_move(mem, owned, garrison, set(), stage, home12)
    assert move_order is not None and move_order['target'] == stage
    assert move_order.get('hero_hub_move') is True
    result = replan._prepend_hero_escort_moves(
        mem, owned, garrison, set(), move_order, [])
    assert [o['general'] for o in result] == ['チキータ', 'ゼウス', HERO]
    assert all(o.get('hero_escort_move') is True for o in result[:2])


def test_ch12_hero_hub_move_respects_the_home_keep_of_three():
    # 本城に主人公+2名（計3名）では source_keep=3 を残せずハブ移動は保留。
    home12 = chart.home_castle(12)
    stage = chart.boss_staging(12)['castle']
    garrison = {home12: [HERO, 'ゼウス', 'アテナ'], stage: ['守り']}
    mem = _mem_ch12(garrison, [stage])
    assert replan._hero_hub_move(mem, {home12, stage}, garrison, set(),
                                 stage, home12) is None
    skipped = [r for r in mem['_records'] if r['decision'] == 'hero_hub_move_skipped']
    assert skipped and skipped[-1]['skip_reason'] == '守備不足'


def test_ch12_early_hub_move_precedes_relay_pushes_and_the_hero():
    # ボス未開放でもヘリオポリス自城でハブ移動が発火し、先行2名が
    # 中継押し出しの予約から振り替えられて主人公より前に並ぶ。
    home12 = chart.home_castle(12)
    stage = chart.boss_staging(12)['castle']
    caps = ['ワフェルダ', 'ブラックランド', 'アファニア', stage,
            'ユーフォニア', 'アトランテ']
    roster = {c: [f'守り{c}'] for c in caps}
    roster[home12] = [HERO, 'チキータ', 'ゼウス', 'アテナ', 'エピィ',
                      'クミン', 'プリンス', 'カイン']
    mem = _mem_ch12(roster, caps)
    cands = list(replan.interim_candidates(mem).values())
    assert routes.staging_phase(mem) is None     # ボスステージングは未開始
    escort_idx = indices(cands, 'hero_escort_move')
    hero_idx = indices(cands, 'hero_hub_move')
    assert len(escort_idx) == 2 and len(hero_idx) == 1
    assert max(escort_idx) < hero_idx[0]
    assert cands[hero_idx[0]]['target'] == stage
    assert all(replan._escort_qualified(mem, cands[i]['general'])
               for i in escort_idx)
    named = [o['general'] for o in cands
             if isinstance(o.get('general'), str)
             and o['general'] != replan.MOVE_ANY_GENERAL]
    assert len(named) == len(set(named))          # 振り替えで二重予約しない


# ------------------------------------------------------- interim candidates

def test_hero_hub_candidates_put_the_two_escorts_before_the_hero():
    home12 = chart.home_castle(1)
    garrison = {home12: [HERO] + [f'g{i}' for i in range(12)], HUB: ['h1']}
    mem = mem_ch1(garrison)
    mem['captured'] = [HUB]
    cands = list(replan.interim_candidates(mem).values())
    escort_idx = indices(cands, 'hero_escort_move')
    hero_idx = indices(cands, 'hero_hub_move')
    assert len(escort_idx) == replan.HERO_MOVE_ESCORT_COUNT
    assert len(hero_idx) == 1
    assert max(escort_idx) < hero_idx[0]
    assert all(cands[i]['target'] == HUB and cands[i]['general'] != HERO
               for i in escort_idx)
    assert cands[hero_idx[0]].get('hub_first') is True
    first_three = cands[:3]
    assert [o.get('hero_escort_move') is True for o in first_three[:2]] == [True, True]
    assert first_three[2].get('hero_hub_move') is True
    assert first_three[2]['general'] == HERO


def test_ch12_staging_puts_the_two_followers_before_the_hero():
    home12 = chart.home_castle(12)
    stage = chart.boss_staging(12)['castle']
    normal = [c for c in chart.castles(12) if not chart.is_boss_castle(c)]
    roster = {c: [f'g{i}'] for i, c in enumerate(normal)}
    roster.update({home12: [HERO] + [f'h{i}' for i in range(7)],
                   'ブラックランド': ['チコリ'], stage: ['ペコリーノ'],
                   'ディランダ': ['D1']})
    mem = {'chapter': 12, 'tick': 1000, 'month': '50-11', 'gold': 500,
           '_records': [], 'orders': {}, 'world': {'sorties': {}},
           'captured': list(normal), 'garrison': roster,
           'egg_types': {f'h{i}': 'まねっこ' for i in range(7)},
           'egg_uses': {f'h{i}': 4 for i in range(7)}, 'house_eggs': {},
           'hero_post': {'castle': home12, 'tick': 900}}
    mem = json.loads(json.dumps(mem))
    cands = list(replan.interim_candidates(mem).values())
    assert routes.staging_phase(mem) == 'gathering'
    escort_idx = indices(cands, 'hero_escort_move')
    hero_idx = indices(cands, 'hero_hub_move')
    assert len(escort_idx) == 2 and len(hero_idx) == 1
    assert max(escort_idx) < hero_idx[0]
    # stage_first 昇格後も先行2名→主人公の順を保ち、全件 stage_first を持つ。
    assert cands[hero_idx[0]].get('stage_first') is True
    assert all(cands[i].get('stage_first') is True for i in escort_idx)
    assert all(cands[i].get('staging_follower') is True for i in escort_idx)


# ------------------------------------------------------------- orders guard

def _guard_mem():
    hero = move(HERO, HOME, HUB, step='H1', hero_hub_move=True)
    e1 = move('g1', HOME, HUB, step='E1', hero_escort_move=True)
    e2 = move('g2', HOME, HUB, step='E2', hero_escort_move=True)
    mem = mem_ch1({HOME: [HERO, 'g1', 'g2', 'g3'], HUB: ['h1']})
    # 計画順を主人公先頭に意図的に崩しても、発進選択は先行2名を優先する。
    _plan_region(mem)['chart_plan'] = {'orders': [hero, e1, e2]}
    _plan_region(mem)['orders'] = {'H1': 'pending', 'E1': 'pending', 'E2': 'pending'}
    return mem, hero, e1, e2


def test_hero_move_waits_while_an_escort_is_pending():
    mem, hero, _e1, _e2 = _guard_mem()
    assert orders._hero_escort_pending(hero, mem) is True
    assert orders._ready(hero, mem) is False
    assert orders.order_start_blocker(hero, mem) == 'hero_escort_pending'
    picked = orders.next_order(mem)
    assert picked is not None and picked.get('hero_escort_move') is True


def test_hero_move_is_released_once_the_escorts_have_launched():
    mem, hero, _e1, _e2 = _guard_mem()
    _plan_region(mem)['orders'].update({'E1': 'launched', 'E2': 'launched'})
    assert orders._hero_escort_pending(hero, mem) is False
    assert orders._ready(hero, mem) is True


# ------------------------------------------------- plan build: trim + flags

def _adopt_synthetic(monkeypatch, cands, strip_flags=False):
    from docich import hanjuku_chart_adjust as chart_adjust
    monkeypatch.setattr(replan, 'interim_candidates',
                        lambda mem, allow_sole=False: dict(cands))
    monkeypatch.setattr(chart_adjust, 'acceptable_orders',
                        lambda chapter, rows: (list(rows), []))
    if strip_flags:
        def validate(doc):
            return {**doc, 'orders': [
                {k: v for k, v in o.items()
                 if k not in ('hero_escort_move', 'hero_hub_move')}
                for o in doc['orders']]}
        monkeypatch.setattr(chart_adjust, 'validate', validate)
    else:
        monkeypatch.setattr(chart_adjust, 'validate', lambda doc: doc)
    mem = {'chapter': 12, 'tick': 1000, 'month': '50-8', '_records': [],
           'captured': ['ワフェルダ'], 'orders': {},
           'world': {'sorties': {}, 'garrison': {}}, 'plan': {'orders': {}},
           'gold': 100}
    replan._mechanical_chart(mem, {}, 'rid-escort', 'digest-escort')
    return (_plan_region(mem).get('chart_plan') or {}).get('orders') or []


def test_trim_keeps_the_escorts_ahead_of_the_hero(monkeypatch):
    home12 = chart.home_castle(12)
    stage = chart.boss_staging(12)['castle']
    cands = {}
    for i in range(14):
        cands[f'attack_{i}'] = {'general': f'g{i}', 'source': home12,
                                'target': 'ワフェルダ', 'cards': [], 'after': None,
                                'purpose': 'attack'}
    cands['escort_1'] = {'general': 'e1', 'source': home12, 'target': stage,
                         'cards': [], 'after': None, 'purpose': 'move',
                         'hero_escort_move': True, 'stage_first': True}
    cands['escort_2'] = {'general': 'e2', 'source': home12, 'target': stage,
                         'cards': [], 'after': None, 'purpose': 'move',
                         'hero_escort_move': True, 'stage_first': True}
    cands['hero'] = {'general': HERO, 'source': home12, 'target': stage,
                     'cards': [], 'after': None, 'purpose': 'move',
                     'hero_hub_move': True, 'stage_first': True}
    for i in range(2):
        cands[f'move_{i}'] = {'general': f'm{i}', 'source': home12,
                              'target': stage, 'cards': [], 'after': None,
                              'purpose': 'move', 'staging_follower': True}
    adopted = _adopt_synthetic(monkeypatch, cands)
    assert len(adopted) == chart_adjust_max()
    escorts = [o for o in adopted if o.get('hero_escort_move') is True]
    heroes = [o for o in adopted if o.get('hero_hub_move') is True]
    assert [o['general'] for o in escorts] == ['e1', 'e2']   # トリミングで落とさない
    assert len(heroes) == 1
    assert max(adopted.index(o) for o in escorts) < adopted.index(heroes[0])


def chart_adjust_max():
    from docich import hanjuku_chart_adjust as chart_adjust
    return chart_adjust.MAX_ORDERS


def test_escort_flag_survives_validation_on_the_stored_plan(monkeypatch):
    home12 = chart.home_castle(12)
    stage = chart.boss_staging(12)['castle']
    cands = {
        'escort_1': {'general': 'e1', 'source': home12, 'target': stage,
                     'cards': [], 'after': None, 'purpose': 'move',
                     'hero_escort_move': True},
        'hero': {'general': HERO, 'source': home12, 'target': stage,
                 'cards': [], 'after': None, 'purpose': 'move',
                 'hero_hub_move': True},
    }
    adopted = _adopt_synthetic(monkeypatch, cands, strip_flags=True)
    by_general = {o['general']: o for o in adopted}
    assert by_general['e1'].get('hero_escort_move') is True
    assert by_general[HERO].get('hero_hub_move') is True


# --------------------------------------------- chapters 11/12 strict sequence

HOME11 = chart.home_castle(11)
HUB11 = chart.hero_hub(11)


def mem_ch11(garrison, sorties=None, egg_holders=()):
    mem = {'chapter': 11, 'month': '62-9', 'tick': 1000, '_records': [],
           'captured': [HOME11, HUB11], 'lost': [],
           'egg_types': {name: 'まねっこ' for name in egg_holders},
           'egg_uses': {name: 4 for name in egg_holders}, 'house_eggs': {}}
    _world(mem)['garrison'] = dict(garrison)
    _world(mem)['sorties'] = dict(sorties or {})
    return mem


def hero_move11():
    return {'general': HERO, 'source': HOME11, 'target': HUB11, 'cards': [],
            'after': None, 'purpose': 'move', 'hero_hub_move': True, 'note': 'x'}


def test_ch11_sequence_is_not_started_when_two_escorts_cannot_be_composed():
    # 主人公+非主人公2名の3名だけでは、待機1・護衛2・主人公1の4名条件を満たさない。
    garrison = {HOME11: [HERO, 'g1', 'g2'], HUB11: ['h1']}
    mem = mem_ch11(garrison, egg_holders={'g1', 'g2'})
    result = replan._prepend_hero_escort_moves(
        mem, {HOME11, HUB11}, garrison, set(), hero_move11(), [])
    assert not [o for o in result if o.get('hero_hub_move') is True]
    assert not [o for o in result if o.get('hero_escort_move') is True]


def test_ch11_backup_escort_is_used_only_after_egg_holders():
    # 卵持ち1名だけでは2名に満たないので、健全な非卵持ちを2人目に補充する。
    garrison = {HOME11: [HERO, 'egg1', 'plain1', 'stay'], HUB11: ['h1']}
    mem = mem_ch11(garrison, egg_holders={'egg1'})
    result = replan._prepend_hero_escort_moves(
        mem, {HOME11, HUB11}, garrison, set(), hero_move11(), [])
    escorts = [o for o in result if o.get('hero_escort_move') is True]
    assert len(escorts) == 2
    assert escorts[0]['general'] == 'egg1'
    assert escorts[1]['general'] == 'plain1'
    assert all(o['source'] == HOME11 for o in escorts)
    assert [o.get('hero_hub_move') is True for o in result].count(True) == 1


def test_ch11_sequence_escorts_are_not_preempted_by_plain_gather_rows():
    # 本城→ハブの通常集結行が先にあっても、護衛枠は卵持ち優先の正しい候補で組む。
    # 集結行そのものは主人公の後ろへ残る（護衛へ昇格して順序を抜かない）。
    garrison = {HOME11: [HERO, 'egg1', 'egg2', 'stay', 'plain1', 'plain2'],
                HUB11: ['h1']}
    mem = mem_ch11(garrison, egg_holders={'egg1', 'egg2'})
    existing = [move('plain1', HOME11, HUB11), move('plain2', HOME11, HUB11)]
    result = replan._prepend_hero_escort_moves(
        mem, {HOME11, HUB11}, garrison, set(), hero_move11(), existing)
    assert [o['general'] for o in result[:3]] == ['egg1', 'egg2', HERO]
    assert [o.get('hero_escort_move') is True for o in result[:2]] == [True, True]
    assert [o['general'] for o in result[3:]] == ['plain1', 'plain2']


def test_ch11_pending_sequence_escorts_are_reissued_during_a_replan():
    # 未発進護衛だけが残る再計画では、簿記上の人数だけで満たした扱いにせず、
    # 新しい計画側にも同じ護衛2名の移動行を再生成する。
    garrison = {HOME11: [HERO, 'g1', 'g2', 'stay'], HUB11: ['h1']}
    mem = mem_ch11(garrison, egg_holders={'g1', 'g2'})
    rows = [
        {'general': 'g1', 'source': HOME11, 'target': HUB11, 'cards': [],
         'after': None, 'purpose': 'move', 'hero_escort_move': True, 'step': 'E1'},
        {'general': 'g2', 'source': HOME11, 'target': HUB11, 'cards': [],
         'after': None, 'purpose': 'move', 'hero_escort_move': True, 'step': 'E2'},
    ]
    _plan_region(mem)['chart_plan'] = {'orders': rows}
    _plan_region(mem)['orders'] = {'E1': 'pending', 'E2': 'pending'}
    result = replan._prepend_hero_escort_moves(
        mem, {HOME11, HUB11}, garrison, set(), hero_move11(), [])
    assert [o['general'] for o in result[:3]] == ['g1', 'g2', HERO]
    assert [o.get('hero_escort_move') is True for o in result[:2]] == [True, True]


def _sequence_orders(statuses):
    hero = {'general': HERO, 'source': HOME11, 'target': HUB11, 'cards': [],
            'after': None, 'purpose': 'move', 'hero_hub_move': True,
            'step': 'H1', 'note': 'x'}
    escorts = [
        {'general': 'g1', 'source': HOME11, 'target': HUB11, 'cards': [],
         'after': None, 'purpose': 'move', 'hero_escort_move': True,
         'step': 'E1', 'note': 'x'},
        {'general': 'g2', 'source': HOME11, 'target': HUB11, 'cards': [],
         'after': None, 'purpose': 'move', 'hero_escort_move': True,
         'step': 'E2', 'note': 'x'},
    ]
    # 護衛2名は既に本城を離れ、主人公と待機1名だけが残った状態を使う。
    mem = mem_ch11({HOME11: [HERO, 'stay'], HUB11: ['h1']})
    rows = [hero, *escorts]
    _plan_region(mem)['chart_plan'] = {'orders': rows}
    _plan_region(mem)['orders'] = {'H1': 'pending', **statuses}
    return mem, hero, escorts


def test_ch11_hero_waits_for_two_launched_escorts_and_failed_escorts_do_not_release():
    mem, hero, _escorts = _sequence_orders({'E1': 'pending', 'E2': 'pending'})
    assert orders._hero_hub_sequence_gate(hero, mem) is True
    assert orders._ready(hero, mem) is False
    assert orders.order_start_blocker(hero, mem) == 'hero_hub_sequence_gate'

    mem, hero, _escorts = _sequence_orders({'E1': 'launched', 'E2': 'pending'})
    assert orders._hero_hub_sequence_gate(hero, mem) is True

    mem, hero, _escorts = _sequence_orders({'E1': 'launched', 'E2': 'launched'})
    assert orders._hero_hub_sequence_gate(hero, mem) is False
    assert orders._ready(hero, mem) is True

    # 既存の _hero_escort_pending は failed でも主人公を解除するが、11・12話の
    # 本城→ハブでは failed 護衛を発進確認済みに数えず、主人公は解除されない。
    mem, hero, _escorts = _sequence_orders({'E1': 'launched', 'E2': 'failed'})
    assert orders._hero_hub_sequence_gate(hero, mem) is True
    assert orders._ready(hero, mem) is False


def test_ch11_second_escort_is_exempt_from_the_home_keep_only_while_completing_the_pair():
    # 1人目発進後は「本城有効 + 発進確認済み護衛 >= 4」。本城3名でも2人目を出せる。
    mem = mem_ch11({HOME11: [HERO, 'g2', 'stay'], HUB11: ['h1']})
    e1 = {'general': 'g1', 'source': HOME11, 'target': HUB11, 'purpose': 'move',
          'hero_escort_move': True, 'step': 'E1', 'cards': [], 'after': None}
    e2 = {'general': 'g2', 'source': HOME11, 'target': HUB11, 'purpose': 'move',
          'hero_escort_move': True, 'step': 'E2', 'cards': [], 'after': None}
    _plan_region(mem)['chart_plan'] = {'orders': [e1, e2]}
    _plan_region(mem)['orders'] = {'E1': 'launched', 'E2': 'pending'}
    assert orders._ready(e2, mem) is True

    # 発進確認済みが0名なら本城3名を割る通常送出のままで、免除は効かない。
    mem = mem_ch11({HOME11: [HERO, 'g2', 'stay'], HUB11: ['h1']})
    _plan_region(mem)['chart_plan'] = {'orders': [dict(e1), dict(e2)]}
    _plan_region(mem)['orders'] = {'E1': 'pending', 'E2': 'pending'}
    assert orders._ready(dict(e2), mem) is False
