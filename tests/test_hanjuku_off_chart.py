"""Off-chart sorties: retake, attack with idle generals, staff empty castles.

Regressions from g401 (2026-09-27): after the chart ran out the bot pressed A
900 times 11 px below キカンドン (no menu), never noticed that the undefended
ジョンリギ had turned enemy, and only ever re-sent the chart's general (who was
already marching elsewhere) while ゼウス idled in the home castle.
Synthetic roofs and screens only; no ROM images.
"""
import pytest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from docich import hanjuku_chart as chart
from docich import hanjuku_commentary, hanjuku_interim
from docich import hanjuku_policy as policy
from docich.hanjuku_pixels import Frame
from docich.hanjuku_screen import Screen
from docich.hanjuku.state.regions import world as _world, plan as _plan_region, sorties as _sorties, flow as _flow, journal as _journal

FRAME = Frame(256, 224, bytes(256 * 224 * 3))
CASTLES = chart.castles(1)


@pytest.fixture(autouse=True)
def ordinary_defender_rule(monkeypatch):
    """These legacy chapter-1/2 scenarios exercise the non-free defender rule.

    Chapters 1/2 are guard-free in production; the same rule remains live in
    chapters 3-8 and 10-12, so pin the policy constant for these regression
    fixtures while test_hanjuku_early_guard_free covers the production floor.
    """
    monkeypatch.setattr(chart, 'GUARD_FREE_CHAPTERS', frozenset({9}))


def map_screen(x, y):
    # docich#4658: a real field frame carries the month/gold HUD; the
    # castle jump only opens on such a readable field.
    return Screen(lines=[], hand=None, text='', kind='map', cursor=(x, y),
                  header={'chapter': 1, 'year': 1, 'month': 2, 'gold': 100})


def decisions(mem, kind):
    return [r for r in mem['_records'] if r['decision'] == kind]


def g401_roofs():
    """Roofs of the g401 20:22 frame: ジョンリギ blue, キカンドン red, a village."""
    return [{'kind': 'enemy', 'target': (175, 45), 'clipped': False},
            {'kind': 'own', 'target': (62, 105), 'clipped': False},
            {'kind': 'own', 'target': (195, 189), 'clipped': False}]


def g401_memory():
    """Policy memory of g401 at 20:07: every first-wave order launched."""
    return {'chapter': 1, 'variant': 'chart', 'picked': [], '_records': [],
            'captured': ['キカンドン', 'ナキューメラ', 'ジョンリギ', 'カストーラ'],
            'orders': {'1-A1': 'launched', '1-A2': 'launched', '1-C1': 'launched',
                       '1-C2': 'launched', '1-V1': 'launched', '1-V2': 'launched'},
            'sorties': {'1-A2': {'general': 'どうし', 'target': 'ゴーメン', 'status': 'en_route'},
                        '1-C2': {'general': 'ココット', 'target': 'スペンソニア',
                                 'status': 'en_route'}},
            'garrison': {'アルマムーン': ['ゼウス'], 'キカンドン': [], 'ジョンリギ': [],
                         'カストーラ': ['ヴィーナス']}}


def test_goal_roof_corrects_a_cursor_one_cell_below_the_source(monkeypatch):
    monkeypatch.setattr(policy, 'castle_roofs', lambda *_a, **_k: g401_roofs())
    order = {'step': 'I:19d3c3:1', 'general': 'どうし', 'source': 'キカンドン',
             'target': 'ゴーメン', 'cards': [], 'after': None, 'note': 'test'}
    mem = {**g401_memory(), 'active': order['step'],
           'chart_adjust': {'request_id': '19d3c3', 'interim_order': order},
           'garrison': {}, 'cursor': [566, 729], 'uncertain': False}
    # The camera voted from ジョンリギ said "arrived" (566,729 vs 567,725) and
    # A opened nothing. The キカンドン roof puts the cursor 11 px too low.
    actions = policy.map_step(map_screen(190, 200), mem, FRAME)
    assert mem['anchor'] == 'キカンドン'
    assert mem['cursor'] == [CASTLES['キカンドン'][0] - 5, CASTLES['キカンドン'][1] + 11]
    # 5 px left and 11 px low of the roof's cell: step right and up, no A.
    assert [a['buttons'][0] for a in actions] == ['right', 'up']
    assert mem.get('expect_menu') is None
    # Standing on the roof's cell, the source is confirmed with A.
    mem['_records'] = []
    actions = policy.map_step(map_screen(195, 189), mem, FRAME)
    assert actions == [policy.pad('a')] and mem['expect_menu'] is True


def test_goal_anchor_ignores_ambiguous_or_absent_goal_roofs():
    roofs = g401_roofs()
    cam = (376, 529)
    assert policy._goal_anchor(roofs, CASTLES, cam, 'ジョンリギ', None) == (cam, 'ジョンリギ')
    assert policy._goal_anchor(roofs, CASTLES, cam, 'ジョンリギ', 'ゴーメン') == (cam, 'ジョンリギ')
    twins = [*roofs, {'kind': 'own', 'target': (197, 190), 'clipped': False}]
    assert policy._goal_anchor(twins, CASTLES, cam, 'ジョンリギ', 'キカンドン') == (cam, 'ジョンリギ')


def test_a_source_that_never_opens_its_menu_falls_back_home_then_fails(monkeypatch):
    monkeypatch.setattr(policy, 'MENU_OPEN_GRACE_READS', 1)  # fast-forward the bounded open wait
    monkeypatch.setattr(policy, 'Y_JUMP_OFFSET', {})     # exercises roof navigation, not Y jumps
    def arrived(_screen, mem, *_a, **_k):
        mem['anchor'], mem['uncertain'], mem['cursor'] = 'キカンドン', False, [567, 725]
        return 'arrived'
    monkeypatch.setattr(policy, 'nav_step', arrived)
    # A roof sits under the cursor, yet the menu never opens.
    monkeypatch.setattr(policy, 'castle_roofs',
                        lambda *_a, **_k: [{'kind': 'own', 'target': (190, 200), 'clipped': False}])
    order = {'step': 'I:abc:1', 'general': 'どうし', 'source': 'キカンドン',
             'target': 'ゴーメン', 'cards': [], 'after': None, 'note': 'test'}
    mem = {**g401_memory(), 'active': order['step'],
           'chart_adjust': {'request_id': 'abc', 'interim_order': order}}
    presses = 0
    for _ in range(policy.SOURCE_MISS_LIMIT):
        presses += policy.map_step(map_screen(190, 200), mem, FRAME) == [policy.pad('a')]
    assert presses == policy.SOURCE_MISS_LIMIT
    policy.map_step(map_screen(190, 200), mem, FRAME)      # third miss: give the source up
    # The fallback is counted, not recorded: the caller keeps the override out
    # of the persisted state, so a record repeated on every observation.
    assert decisions(mem, 'order_source_changed') == []
    assert mem['tally']['source_fallback'] == 1
    assert _plan_region(mem)['source_override'][order['step']] == 'アルマムーン'
    assert _plan_region(mem)['active'] == order['step']
    for _ in range(policy.SOURCE_MISS_LIMIT + 1):
        policy.map_step(map_screen(190, 200), mem, FRAME)
    [failed] = decisions(mem, 'order_failed')
    assert failed['chart_step'] == order['step']
    assert _plan_region(mem)['orders'][order['step']] == 'failed'
    assert _plan_region(mem)['active'] != order['step']


def test_castle_menu_clears_the_source_miss_count():
    order = {'step': '1-A2', 'general': 'どうし', 'source': 'キカンドン', 'target': 'ゴーメン',
             'cards': ['フットバース'], 'after': ['captured', 'キカンドン'], 'note': 'test'}
    mem = {'chapter': 1, 'active': '1-A2', 'orders': {'1-A2': 'pending'},
           'captured': ['キカンドン'], 'source_miss': {'1-A2': 2}, '_records': []}
    assert policy._order(mem) == {**order, 'cards': ('フットバース',), 'after': ('captured', 'キカンドン'),
                                  'note': policy._order(mem)['note']}
    screen = Screen(lines=[], hand=None, text='', kind='castle_menu')
    policy.deploy_step(screen, mem)
    assert '1-A2' not in mem['source_miss']


def test_roof_colours_revoke_an_undefended_castle_and_put_its_retake_first(monkeypatch):
    monkeypatch.setattr(policy, 'castle_roofs', lambda *_a, **_k: g401_roofs())
    mem = {**g401_memory(), 'cursor': [566, 729], 'uncertain': False}
    _world(mem)['garrison']['カストーラ'].append('アルテミス')  # keep a defender
    policy.update_world(map_screen(190, 200), mem, FRAME)
    assert 'ジョンリギ' in mem['captured']               # one reading is not enough
    policy.update_world(map_screen(190, 200), mem, FRAME)
    assert 'ジョンリギ' not in mem['captured'] and mem['lost'] == ['ジョンリギ']
    [lost] = decisions(mem, 'castle_lost_observed')
    assert lost['castle'] == 'ジョンリギ' and lost['observed_metric'] == {'roof': 'enemy', 'readings': 2}
    assert 'ジョンリギ' not in _world(mem)['garrison']
    first_label, first = next(iter(policy.interim_candidates(mem).items()))
    assert first_label == 'retake_1' and first['target'] == 'ジョンリギ'
    assert first['purpose'] == 'retake'
    assert 'castle_lost_observed' in hanjuku_commentary.SPOKEN


def test_roof_readings_never_touch_home_or_boss_and_need_two_roofs(monkeypatch):
    home = CASTLES['アルマムーン']
    cam = (home[0] - 100, home[1] - 100)
    lone = [{'kind': 'enemy', 'target': (100, 100), 'clipped': False}]
    mem = {'chapter': 1, 'captured': [], '_records': []}
    for _ in range(3):
        policy.observe_owners(mem, lone, cam)
    assert mem['captured'] == [] and not decisions(mem, 'castle_lost_observed')
    kikan = CASTLES['キカンドン']
    pair = [*lone, {'kind': 'own', 'target': (kikan[0] - cam[0], kikan[1] - cam[1]),
                    'clipped': False}]
    for _ in range(2):
        policy.observe_owners(mem, pair, cam)
    assert mem['captured'] == ['キカンドン']                 # home stays implicit
    assert [r['decision'] for r in mem['_records']] == ['castle_owned_observed']


def test_off_chart_uses_measured_idle_generals_not_the_marching_chart_general():
    mem = {**g401_memory(), 'captured': ['キカンドン', 'ナキューメラ', 'カストーラ'],
           'lost': ['ジョンリギ']}
    candidates = policy.interim_candidates(mem)
    assert all(c['general'] != 'どうし' for c in candidates.values())
    assert all(c['source'] != 'キカンドン' for c in candidates.values())   # measured empty
    # Single defenders stay in their castles. Unread sources can only be
    # inspected; the live list guard must verify a spare before selection.
    assert not any(c['purpose'] in {'retake', 'attack'}
                   and c['source'] in {'アルマムーン', 'カストーラ'} for c in candidates.values())
    _world(mem)['garrison']['カストーラ'].append('アルテミス')
    candidates = policy.interim_candidates(mem)
    first = candidates['retake_1']
    assert first['source'] == 'カストーラ' and first['general'] != 'どうし'
    # Recent expeditions reserve their targets only at the wave cap
    # (owner 2026-11-28): one in flight still offers the next wave.
    mem['tick'] = 10
    for sortie in _sorties(mem).values():
        sortie['tick'] = 5
    targets = {c['target'] for c in policy.interim_candidates(mem).values()}
    assert 'ジョンリギ' in targets
    assert 'ゴーメン' in targets      # one in flight still offers the next wave
    # At RETAKE_WAVE_CONCURRENT_LIMIT in flight the target is held again.
    for i in range(2):
        _world(mem)['sorties'][f'1-A2w{i}'] = {'general': f'W{i}', 'target': 'ゴーメン',
                                               'status': 'en_route', 'tick': 5}
    targets = {c['target'] for c in policy.interim_candidates(mem).values()}
    assert 'ゴーメン' not in targets


def test_interim_without_garrison_reading_keeps_the_source_but_probes_the_actor():
    mem = {'chapter': 1, 'captured': ['キカンドン'], 'orders': {}, '_records': []}
    candidates = policy.interim_candidates(mem)
    gomen = next(c for c in candidates.values() if c['target'] == 'ゴーメン')
    assert (gomen['general'], gomen['source'], gomen['purpose']) == (
        policy.MOVE_ANY_GENERAL, 'キカンドン', 'attack')
    assert gomen['source_probe'] is True


def test_a_hold_with_no_candidates_is_recorded_once_per_revision():
    """g530 (2026-10-01): the sortie stopped for ~35 minutes with zero
    evidence in decisions or diagnostics. When no candidate can be built,
    the silent hold must become a recorded, once-per-revision event."""
    mem = {'chapter': 1, 'variant': 'chart', '_records': [], 'tick': 10,
           'captured': ['キカンドン', 'ナキューメラ', 'ゴーメン', 'カストーラ'],
           'orders': {o['step']: 'launched' for o in chart.orders(1) if o['step'] != '1-B1'},
           'garrison': {'アルマムーン': ['どうし'], 'キカンドン': [], 'ナキューメラ': [],
                        'ゴーメン': [], 'カストーラ': []},
           'sorties': {'I:s:1': {'general': 'どうし', 'target': 'スペンソニア',
                                 'status': 'en_route', 'tick': 5}}}
    assert policy.map_step(Screen(lines=[], hand=None, text='', kind='map'), mem, FRAME) == []
    assert decisions(mem, 'chart_adjust_request')
    assert policy.map_step(Screen(lines=[], hand=None, text='', kind='map'), mem, FRAME) == []
    [hold] = decisions(mem, 'chart_interim_hold')
    assert hold['deviation_reason'] == 'interim_no_candidates'
    assert hold['jev_status'] == 'no_candidates'
    # The same situation does not spam the hold.
    assert policy.map_step(Screen(lines=[], hand=None, text='', kind='map'), mem, FRAME) == []
    assert len(decisions(mem, 'chart_interim_hold')) == 1


def test_the_surplus_joins_the_boss_waves_instead_of_a_staging_move():
    targets = set(CASTLES) - {'アルマムーン', 'けっかい'}
    mem = {'chapter': 1, 'captured': sorted(targets), 'orders': {}, '_records': [],
           'garrison': {'アルマムーン': ['どうし', 'ゼウス', 'アルテミス', 'クミン', 'ポセイドン'], 'キカンドン': [],
                        'ゴーメン': ['ココット']}}
    candidates = policy.interim_candidates(mem)
    # Owner 2026-11-05: the empty-castle staging move (#3203) reads on stream
    # as a pointless sortie while the boss is the only target, so it is gone.
    assert not [c for c in candidates.values() if '空の' in (c.get('note') or '')]
    assert any(c['target'] == 'けっかい' for c in candidates.values())
    # owner 2026-12-06: 第1話の本城はボスへ直接行軍できないので、余剰は空城
    # 埋めではなくボス方面への中継移動（アルマムーン→ジョンリギ）として出る。
    _world(mem)['garrison']['アルマムーン'] = ['どうし', 'ゼウス', 'アルテミス']
    candidates = list(policy.interim_candidates(mem).values())
    moves = [c for c in candidates if c['purpose'] == 'move']
    assert not [c for c in moves if '空の' in (c.get('note') or '')]
    relay = [c for c in moves if c.get('interim_relay') is True
             and c['source'] == 'アルマムーン']
    assert relay and all(c['target'] != 'アルマムーン' for c in moves)


def test_boss_waves_carry_stock_cards_but_never_invent_empty_stock():
    targets = set(CASTLES) - {'アルマムーン', 'けっかい'}
    stock = {
        'ころぼぐんだん': 45, 'グリンボー': 45, 'ピッグローラー': 33,
        'フットバース': 30, 'ミックミー': 57,
    }

    def memory(card_stock):
        # owner 2026-12-06: 第1話のボス波はブロック元（アルマムーン等）からは
        # 出せない。波のカード積み込みを見るこのテストは、実測 leg を持つ
        # スペンソニアに波の要員を配置する。
        return {
            'chapter': 1, 'captured': sorted(targets), 'orders': {}, '_records': [],
            'card_stock': dict(card_stock),
            'garrison': {
                'アルマムーン': ['どうし'],
                'スペンソニア': ['ゼウス', 'アルテミス', 'クミン', 'ポセイドン'],
                'キカンドン': [], 'ゴーメン': ['ココット'],
            },
        }

    candidates = policy.interim_candidates(memory(stock))
    boss_orders = [c for c in candidates.values()
                   if c.get('target') == 'けっかい' and not c.get('source_probe')]
    assert len(boss_orders) >= 2  # the initial order and a later wave
    assert all(c['cards'] for c in boss_orders)
    assert all(card in stock for c in boss_orders for card in c['cards'])

    empty_stock = {name: 0 for name in stock}
    empty = policy.interim_candidates(memory(empty_stock))
    empty_boss_orders = [c for c in empty.values()
                         if c.get('target') == 'けっかい' and not c.get('source_probe')]
    assert empty_boss_orders
    assert all(c['cards'] == [] for c in empty_boss_orders)


def test_a_lone_general_is_never_pulled_out_of_the_home_castle():
    # A normal castle still missing keeps the boss closed, so the garrison
    # fill still runs and keeps its donor rule (v305).
    targets = set(CASTLES) - {'アルマムーン', 'けっかい', 'スペンソニア'}
    mem = {'chapter': 1, 'captured': sorted(targets), 'orders': {}, '_records': [],
           'garrison': {'アルマムーン': ['どうし', 'ゼウス'], 'キカンドン': [],
                        'ゴーメン': ['ココット']}}
    moves = [c for c in policy.interim_candidates(mem).values() if c['purpose'] == 'move']
    # Owner 2026-11-17: the hero alone satisfies the guard, so the home castle
    # may donate its spare while the hero stays.
    assert any(c['source'] == 'アルマムーン' and c['general'] == 'ゼウス' for c in moves)
    # A lone general is never pulled out of its castle. An unread list may
    # only be used after a specific probe is due; no named donor is assumed.
    _world(mem)['garrison']['アルマムーン'] = ['ゼウス']
    moves = [c for c in policy.interim_candidates(mem).values() if c['purpose'] == 'move']
    assert not moves  # No castle has a verified extra general to donate.


def test_launch_and_battles_update_the_measured_garrison():
    mem = {'chapter': 1, 'garrison': {'アルマムーン': ['ゼウス', 'アルテミス']}}
    policy._garrison_move(mem, 'ゼウス', source='アルマムーン')
    assert _world(mem)['garrison']['アルマムーン'] == ['アルテミス']
    policy._garrison_move(mem, 'ゼウス', target='ジョンリギ')
    assert _world(mem)['garrison']['ジョンリギ'] == ['ゼウス']
    policy._garrison_move(mem, 'ココット', source='キカンドン')      # unknown list stays unknown
    assert 'キカンドン' not in _world(mem)['garrison']


def test_an_order_from_a_lost_castle_is_neither_picked_nor_blocking():
    stale = {'step': 'I:abc:1', 'general': 'ゼウス', 'source': 'ジョンリギ', 'target': 'ゴーメン',
             'cards': [], 'after': None, 'note': 'test'}
    mem = {**g401_memory(), 'captured': ['キカンドン', 'ナキューメラ', 'カストーラ'],
           'lost': ['ジョンリギ'], 'active': None}
    mem['chart_adjust'] = {'request_id': policy.chart_adjust.request_id(mem),
                           'interim_order': stale, 'interim_count': 2}
    assert policy.next_order(mem) is None
    actions = policy.map_step(Screen(lines=[], hand=None, text='', kind='map'), mem, FRAME)
    order = policy._order(mem)
    assert order is not None and order['source'] != 'ジョンリギ'
    assert actions == [] or all(a['type'] == 'pad' for a in actions)


def test_general_list_reading_is_recorded_only_when_complete():
    mem = {'chapter': 1, 'active': '1-C1', 'orders': {'1-C1': 'pending'}, '_records': []}
    empty = Screen(lines=[], hand=None, text='しゅつげきしょうぐんはステータスおりません……',
                   kind='general_list')
    policy._observe_garrison(empty, mem, policy._order(mem))
    assert _world(mem)['garrison'] == {'アルマムーン': []}
    unreadable = Screen(lines=[], hand=None, text='しゅつげきステータス', kind='general_list')
    policy._observe_garrison(unreadable, mem, policy._order(mem))
    assert _world(mem)['garrison'] == {'アルマムーン': []}
    assert [r['decision'] for r in mem['_records']] == ['garrison_seen']


def test_jev_criteria_and_commentary_name_the_purpose():
    candidates = {
        'retake_1': {'general': 'ゼウス', 'source': 'アルマムーン', 'target': 'ジョンリギ',
                     'purpose': 'retake'},
        'move_2': {'general': 'アルテミス', 'source': 'アルマムーン', 'target': 'キカンドン',
                   'purpose': 'move'}}
    request = hanjuku_interim.build_request({'chapter': 1}, candidates, 'test-model')
    criteria = request['questions']['interim_action']['criteria']
    assert criteria['retake_1'].startswith('Retake our lost castle ジョンリギ')
    assert criteria['move_2'].startswith('Move general アルテミス from アルマムーン')
    base = {'decision': 'chart_interim_order', 'strategy_variant': 'chart_interim_fallback'}
    _, retake = hanjuku_commentary.compose({**base, 'general': 'ゼウス', 'target': 'ジョンリギ',
                                             'purpose': 'retake'})
    assert retake == '調整チャートを待つ間、ゼウスが奪われたジョンリギを白兵で奪い返します。'
    _, move = hanjuku_commentary.compose({**base, 'general': 'アルテミス', 'source': 'アルマムーン',
                                           'target': 'キカンドン', 'purpose': 'move'})
    assert move == '調整チャートを待つ間、アルテミスがアルマムーンから空のキカンドンへ移ります。'
    _, lost = hanjuku_commentary.compose({'decision': 'castle_lost_observed', 'castle': 'ジョンリギ'})
    assert lost == 'ジョンリギが敵の城になっているのを確認しました。'


def test_a_cell_that_pressing_never_moves_falls_back_to_the_inland_search(monkeypatch):
    """g401 21:31: a lone アルマムーン roof voted as ジョンリギ; "down" for 16 minutes."""
    home, jonrigi = CASTLES['アルマムーン'], CASTLES['ジョンリギ']
    lone = [{'kind': 'own', 'target': (51, 13), 'clipped': False}]
    monkeypatch.setattr(policy, 'castle_roofs', lambda *_a, **_k: lone)
    order = {'step': 'X1', 'general': 'ココット', 'source': 'アルマムーン', 'target': 'ゴーメン',
             'cards': [], 'after': None, 'note': 'test'}
    wrong = [jonrigi[0] - 51 + 232, jonrigi[1] - 13 + 200]
    mem = {'chapter': 1, 'captured': [], 'orders': {}, 'picked': [], '_records': [],
           'active': 'X1', 'launched_orders': {'X1': order}, 'cursor': wrong, 'uncertain': False,
           'select_used': True}
    pinned = map_screen(232, 200)                      # map corner: the cursor cannot move
    for _ in range(policy.NAV_STILL_LIMIT):
        assert [a['buttons'][0] for a in policy.map_step(pinned, mem, FRAME)] == ['down']
    assert policy.map_step(pinned, mem, FRAME) == []
    [stuck] = decisions(mem, 'nav_stuck')
    assert stuck['observed_metric']['cursor'] == wrong
    assert mem['uncertain'] is True and mem['nav_search'] is True
    # If the preferred X/しろ jump failed, the legacy SELECT/inland
    # fallback still works without trusting the lone roof.
    mem['castle_jump_skip'] = {'mode': 'reanchor', 'tick': int(mem.get('tick') or 0)}
    assert policy.map_step(pinned, mem, FRAME) == [policy.pad('select')]
    # v1664: the inland search may send both axes as one diagonal press.
    fallback = policy.map_step(pinned, mem, FRAME)
    pressed = {b for a in fallback for b in a.get('buttons') or ()}
    assert pressed == {'left', 'up'}
    assert mem['uncertain'] is True and home != tuple(mem['cursor'])


def test_unanchored_map_frames_keep_integrating_measured_motion(monkeypatch):
    """#2935 g1075: after SELECT seeded the hero castle, the estimate froze at
    [571,282] while the real cursor walked to the west edge; left was pressed
    for 95 minutes. Continuous map frames are measured even while unanchored."""
    monkeypatch.setattr(policy, 'castle_roofs', lambda *_a, **_k: [])
    goal = chart.castles(3)['リグア']
    mem = {'chapter': 3, 'cursor': [571, 282], 'uncertain': True, '_records': [],
           'tick': 101,
           'nav_last': {'screen': [8, 180], 'expected': [-28, 0], 'search': False,
                        'tick': 100, 'kind': 'map'}}
    # The first step consumes the pre-existing fine-hold expectation; the
    # following long holds use the conservative acceleration estimate while
    # the cursor is pinned at the unmeasurable screen edge.
    for expected_x in (543, 473, 403):
        actions = policy.nav_step(map_screen(8, 180), mem, FRAME, goal)
        assert [a['buttons'][0] for a in actions] == ['left']
        assert mem['cursor'] == [expected_x, 282]
        mem['tick'] += 1
    assert not decisions(mem, 'nav_stuck')
    # The same frame after an off-map observation is not a measured step.
    stale = {'chapter': 3, 'cursor': [571, 282], 'uncertain': True, '_records': [],
             'tick': 140,
             'nav_last': {'screen': [8, 180], 'expected': [-28, 0], 'search': False,
                          'tick': 100, 'kind': 'map'}}
    policy.nav_step(map_screen(8, 180), stale, FRAME, goal)
    assert stale['cursor'] == [571, 282]


def test_nav_select_recoveries_are_bounded_per_order_step(monkeypatch):
    """#2935 g1075: SELECT re-placed the estimate every ~6 s and the same hold
    walked the cursor back to the screen edge. Recoveries are bounded per step."""
    monkeypatch.setattr(policy, 'castle_roofs', lambda *_a, **_k: [])
    mem = {'chapter': 1, 'orders': {}, 'picked': [], '_records': [], 'cursor': [500, 500],
           'uncertain': True, 'nav_search': True}
    goal = CASTLES['アルマムーン']
    for _ in range(policy.NAV_RECOVER_LIMIT):
        mem.pop('select_used', None)
        assert policy.nav_step(map_screen(120, 120), mem, FRAME, goal,
                               step='X1') == [policy.pad('select')]
    mem.pop('select_used', None)
    assert policy.nav_step(map_screen(120, 120), mem, FRAME, goal, step='X1') == 'infeasible'
    assert len(decisions(mem, 'select_to_hero')) == policy.NAV_RECOVER_LIMIT
    # Another step keeps its own budget; without a step nothing is counted.
    mem.pop('select_used', None)
    assert policy.nav_step(map_screen(120, 120), mem, FRAME, goal, step='X2') == [policy.pad('select')]
    mem.pop('select_used', None)
    assert policy.nav_step(map_screen(120, 120), mem, FRAME, goal) == [policy.pad('select')]


def test_map_step_abandons_a_step_that_keeps_needing_select(monkeypatch):
    """#2935 g1075: 05:52-07:28 spent 1,967 s in nav_stuck bursts without a sortie.
    Past the bound the step is failed so the picker can choose another one."""
    monkeypatch.setattr(policy, 'castle_roofs', lambda *_a, **_k: [])
    # This test is about the nav-stuck bound, not the source-jump method.
    monkeypatch.setattr(policy, '_want_castle_jump', lambda *_a, **_k: False)
    step = 'I:9bacc4:10'
    order = {'step': step, 'general': 'ココット', 'source': 'アルマムーン', 'target': 'ゴーメン',
             'cards': [], 'after': None, 'note': 'test', 'purpose': 'move'}
    mem = {'chapter': 1, 'captured': [], 'orders': {}, 'picked': [], '_records': [], 'tick': 100,
           'active': step, 'launched_orders': {step: order}, 'cursor': [500, 500],
           'uncertain': True, 'unanchored': policy.SELECT_AFTER, 'select_used': True,
           'garrison': {'アルマムーン': [chart.HERO]},
           # A jump that closed with 0 moves is not reopened: keep Y out of the way.
           'y_jump_last': {'step': step, 'mode': 'map', 'moves': 0, 'why': 'cursor_stationary'}}
    for _ in range(policy.NAV_RECOVER_LIMIT):
        mem['tick'] += policy.SELECT_EVERY + 1
        assert policy.map_step(map_screen(8, 180), mem, FRAME) == [policy.pad('select')]
    mem['tick'] += policy.SELECT_EVERY + 1
    assert policy.map_step(map_screen(8, 180), mem, FRAME) == []
    assert _plan_region(mem)['orders'][step] == 'failed' and _plan_region(mem)['active'] is None
    assert decisions(mem, 'order_failed')
    [record] = decisions(mem, 'nav_infeasible')
    assert record['chart_step'] == step
    assert record['observed_metric']['recoveries'] == policy.NAV_RECOVER_LIMIT


def test_moving_cursor_or_leaving_the_map_never_counts_as_stuck(monkeypatch):
    monkeypatch.setattr(policy, 'castle_roofs', lambda *_a, **_k: [])
    order = {'step': 'X1', 'general': 'ココット', 'source': 'アルマムーン', 'target': 'ゴーメン',
             'cards': [], 'after': None, 'note': 'test'}
    mem = {'chapter': 1, 'captured': [], 'orders': {}, 'picked': [], '_records': [],
           'active': 'X1', 'launched_orders': {'X1': order}, 'cursor': [300, 300],
           'uncertain': False}
    for step in range(6):
        policy.map_step(map_screen(40 + 20 * step, 40 + 20 * step), mem, FRAME)
    assert not decisions(mem, 'nav_stuck')


def test_a_dead_reckoned_arrival_is_not_confirmed_until_roofs_agree(monkeypatch):
    """g403 23:04: edge scrolls drifted ~60 px and ココット was sent north of ジョンリギ."""
    jonrigi = CASTLES['ジョンリギ']
    true_cell = [jonrigi[0] - 7, jonrigi[1] - 62]          # where the cursor really was
    cam = (true_cell[0] - 8, true_cell[1] - 8)
    roofs = [{'kind': 'enemy', 'target': (jonrigi[0] - cam[0], jonrigi[1] - cam[1]), 'clipped': False},
             {'kind': 'own', 'target': (CASTLES['キカンドン'][0] - cam[0],
                                        CASTLES['キカンドン'][1] - cam[1]), 'clipped': False}]
    monkeypatch.setattr(policy, 'castle_roofs', lambda *_a, **_k: roofs)
    mem = {'chapter': 1, 'cursor': [jonrigi[0] + 3, jonrigi[1]], 'uncertain': False, '_records': []}
    screen = Screen(lines=[], hand=None, text='', kind='map_target', marker=(8, 8))
    first = policy.nav_step(screen, mem, FRAME, jonrigi)
    assert first != 'arrived' and mem['uncertain'] is True
    assert decisions(mem, 'arrival_unverified')
    second = policy.nav_step(screen, mem, FRAME, jonrigi)
    assert mem['cursor'] == true_cell and mem['anchor'] == 'ジョンリギ'
    assert {a['buttons'][0] for a in second} == {'right', 'down'}


def test_an_unverifiable_arrival_is_held_at_most_a_few_times(monkeypatch):
    """g403 23:24 (v12): a clipped goal at the screen edge showed no roof; nudged for 70 s."""
    monkeypatch.setattr(policy, 'castle_roofs', lambda *_a, **_k: [])
    goal = CASTLES['スペンソニア']
    mem = {'chapter': 1, 'cursor': list(goal), 'uncertain': False, '_records': []}
    screen = Screen(lines=[], hand=None, text='', kind='map_target', marker=(16, 8))
    # No roof in view: nothing could re-anchor, so the old dead-reckoned arrival stands.
    assert policy.nav_step(screen, mem, FRAME, goal) == 'arrived'
    assert not decisions(mem, 'arrival_unverified')
    # An uncertain cell that roofs never re-anchor is held a bounded number of times.
    mem = {'chapter': 1, 'cursor': list(goal), 'uncertain': True, '_records': []}
    results = [policy.nav_step(screen, mem, FRAME, goal) for _ in range(policy.UNVERIFIED_LIMIT + 1)]
    assert results[-1] == 'arrived' and all(r != 'arrived' for r in results[:-1])
    assert len(decisions(mem, 'arrival_unverified')) == policy.UNVERIFIED_LIMIT


def test_no_roof_under_the_cursor_refuses_a_bounded_number_of_source_presses(monkeypatch):
    """g405 00:26: a lone アルマムーン roof voted as キカンドン; A on open sea failed 1-C1."""
    monkeypatch.setattr(policy, 'Y_JUMP_OFFSET', {})     # exercises roof navigation, not Y jumps
    def arrived(_screen, mem, *_a, **_k):
        mem['anchor'], mem['uncertain'] = 'アルマムーン', False
        return 'arrived'
    monkeypatch.setattr(policy, 'nav_step', arrived)
    far = [{'kind': 'own', 'target': (51, 109), 'clipped': False}]
    monkeypatch.setattr(policy, 'castle_roofs', lambda *_a, **_k: far)
    mem = {'chapter': 1, 'orders': {}, 'picked': [], '_records': [], 'active': '1-C1',
           'castle_jump_skip': {'mode': 'reanchor', 'tick': 0}}
    sea = map_screen(215, 189)
    for _ in range(policy.OFF_CASTLE_LIMIT):
        assert policy.map_step(sea, mem, FRAME) == []
    refused = decisions(mem, 'source_not_under_cursor')
    assert len(refused) == policy.OFF_CASTLE_LIMIT and mem['nav_search'] is True
    assert not mem.get('expect_menu')
    # Bounded: afterwards A is pressed and the menu-miss path takes over.
    assert policy.map_step(sea, mem, FRAME) == [policy.pad('a')]


def test_a_roof_under_the_cursor_confirms_the_source(monkeypatch):
    monkeypatch.setattr(policy, 'Y_JUMP_OFFSET', {})     # exercises roof navigation, not Y jumps
    def arrived(_screen, mem, *_a, **_k):
        mem['anchor'], mem['uncertain'] = 'アルマムーン', False
        return 'arrived'
    monkeypatch.setattr(policy, 'nav_step', arrived)
    monkeypatch.setattr(policy, 'castle_roofs',
                        lambda *_a, **_k: [{'kind': 'own', 'target': (35, 109), 'clipped': False}])
    mem = {'chapter': 1, 'orders': {}, 'picked': [], '_records': [], 'active': '1-C1'}
    assert policy.map_step(map_screen(32, 108), mem, FRAME) == [policy.pad('a')]
    assert not decisions(mem, 'source_not_under_cursor')


def test_moves_come_before_attacks_and_staff_an_empty_home_castle():
    """g407 01:40: home empty, キカンドン held どうし+ゼウス; moves were listed last and never ran.

    Owner 2026-11-17: the hero alone satisfies the guard, so キカンドン spares
    every non-hero general here — extra retakes for the lost castle follow.
    """
    mem = {'chapter': 1, 'orders': {}, '_records': [],
           'captured': ['キカンドン', 'ジョンリギ'], 'lost': ['ナキューメラ'],
           'garrison': {'アルマムーン': [], 'キカンドン': ['どうし', 'ゼウス', 'クミン', 'タルタル',
                                                     'ジェラート', 'エピィ', 'ポセイドン'],
                        'ジョンリギ': ['ココット']}}
    candidates = policy.interim_candidates(mem)
    purposes = [c['purpose'] for c in candidates.values()]
    assert purposes[0] == 'retake' and purposes[1] == 'move'
    # 空いている余剰は卵なしのタルタルだけ（卵持ちは全員予約済み）ため、
    # 先行移動は確保できず主人公移動がそのまま来る。
    assert candidates['move_2'].get('hero_hub_move') is True
    assert set(purposes[3:]) == {'attack', 'retake'}
    move = candidates['move_3']
    # #3266: ゼウス is already booked by the first retake; the shared
    # strongest-first combat ordering books the later attack/retake waves.
    assert (move['general'], move['source'], move['target']) == ('クミン', 'キカンドン', 'アルマムーン')
    # With nothing to retake, the hero-hub move leads and the staffing move
    # remains ahead of every attack.
    mem['lost'] = []
    staffing_candidates = policy.interim_candidates(mem)
    first_label, first = next(iter(staffing_candidates.items()))
    assert first_label == 'move_1' and first.get('hero_hub_move') is True
    assert staffing_candidates['move_2']['target'] == 'アルマムーン'


def test_a_move_already_marching_is_not_offered_again():
    mem = {'chapter': 1, 'orders': {}, '_records': [], 'captured': ['キカンドン'], 'tick': 10,
           'garrison': {'アルマムーン': [], 'キカンドン': ['どうし', 'ゼウス', 'ココット']},
           'sorties': {'I:x:1': {'general': 'ゼウス', 'target': 'アルマムーン', 'status': 'en_route',
                                 'tick': 5}}}
    assert not [c for c in policy.interim_candidates(mem).values() if c['purpose'] == 'move']


def _stuck_plan_memory():
    """g407 01:38-02:39: every plan order's general was a stale "marching" unit."""
    plan = [{'step': 'A:p:K1', 'general': 'どうし', 'source': 'アルマムーン', 'target': 'キカンドン',
             'cards': [], 'after': None, 'note': 't'},
            {'step': 'A:p:K3', 'general': 'ココット', 'source': 'ジョンリギ', 'target': 'スペンソニア',
             'cards': [], 'after': None, 'note': 't'},
            {'step': 'A:p:K4', 'general': 'どうし', 'source': 'キカンドン', 'target': 'ゴーメン',
             'cards': [], 'after': ['captured', 'キカンドン'], 'note': 't'}]
    return {'chapter': 1, 'orders': {'1-A2': 'launched_unconfirmed', 'I:b:1': 'launched'},
            '_records': [], 'captured': ['ジョンリギ'], 'lost': ['キカンドン'],
            'chart_plan': {'request_id': 'p', 'orders': plan},
            'garrison': {'アルマムーン': [], 'ジョンリギ': ['ココット', 'ゼウス']},
            'sorties': {'1-A2': {'general': 'どうし', 'target': None, 'status': 'launched_unconfirmed'},
                        'I:b:1': {'general': 'ココット', 'target': 'スペンソニア', 'status': 'en_route'}}}


def test_sorties_without_a_recent_tick_no_longer_block_their_generals():
    mem = _stuck_plan_memory()
    assert policy._en_route(mem) == (set(), set())          # legacy records: no tick
    # K1's source was last read empty; K3 can launch ココット and leave ゼウス defending.
    assert policy.next_order(mem)['step'] == 'A:p:K3'
    mem['tick'] = 50
    _sorties(mem)['I:b:1']['tick'] = 45
    assert policy.next_order(mem) is None                     # ココット marching right now
    # Chapter 1's measured arrival wait is 800 observations, not the obsolete
    # 400-observation display limit. Never free a still-travelling general early.
    mem['tick'] = 45 + policy.SORTIE_BUSY_TICKS
    assert policy.next_order(mem) is None
    mem['tick'] = 45 + 2 * policy.SORTIE_BUSY_TICKS
    # Time alone no longer returns the unverified general to its old castle.
    # The next monthly individual-status pass must locate them first.
    assert policy.next_order(mem) is None
    assert 'ココット' in _world(mem)['general_location_unknown']
    assert any(r['decision'] == 'sortie_location_recheck_queued' for r in mem['_records'])


def test_a_plan_of_orders_that_can_never_run_does_not_block_off_chart_sorties():
    mem = _stuck_plan_memory()
    _plan_region(mem)['orders'].update({'A:p:K1': 'failed', 'A:p:K3': 'failed'})
    # K4 waits on キカンドン, which no marching unit is taking.
    assert policy._plan_pending(mem) is False
    mem['tick'] = 10
    mem['world']['sorties']['X'] = {'general': 'ゼウス', 'target': 'キカンドン', 'status': 'en_route', 'tick': 9}
    assert policy._plan_pending(mem) is True


def test_a_pending_attack_on_an_owned_castle_does_not_keep_the_plan_live():
    """docich#5623: ch5 wave attacks on an already-owned バスカビル stayed
    'pending', kept _plan_pending true and starved the plan rebuild."""
    mem = {'chapter': 1, '_records': [], 'captured': ['ジョンリギ'],
           'chart_plan': {'request_id': 'p', 'orders': [
               {'step': 'A:p:K1', 'general': 'ココット', 'source': 'ジョンリギ',
                'target': 'アルマムーン', 'purpose': 'attack', 'cards': [], 'after': None}]},
           'orders': {},
           'garrison': {'ジョンリギ': ['ココット', 'ゼウス']},
           'sorties': {}}
    assert policy._plan_pending(mem) is False


def test_a_recruit_makes_the_home_garrison_unknown_again():
    mem = {'chapter': 1, '_records': [], 'garrison': {'アルマムーン': [], 'ジョンリギ': ['ココット']},
           'month_sub': {'kind': 'recruit', 'gold_before': 100, 'key': '1-9'}}
    screen = Screen(lines=[], hand=None, text='', kind='month_menu')
    screen.header = {'gold': 100 - policy.RECRUIT_COST}
    policy._finish_month_sub(screen, mem, {'recruit': 'opened'})
    assert 'アルマムーン' not in _world(mem)['garrison'] and _world(mem)['garrison']['ジョンリギ'] == ['ココット']


def _move_list(names):
    from docich.hanjuku_font import TextLine
    lines = [TextLine(47, tuple((64 + 8 * i, ch) for i, ch in enumerate('しゅつげき'))),
             TextLine(63, tuple((64 + 8 * i, ch) for i, ch in enumerate('ステータス')))]
    lines += [TextLine(39 + 16 * n, tuple((144 + 8 * i, ch) for i, ch in enumerate(name)))
              for n, name in enumerate(names)]
    return Screen(lines=lines, hand=(122, 33, 139, 45), kind='general_list',
                  text='しゅつげきステータス' + ''.join(names))


def _move_memory():
    order = {'step': 'I:m:1', 'general': policy.MOVE_ANY_GENERAL, 'source': 'ジョンリギ',
             'target': 'アルマムーン', 'cards': [], 'after': None, 'purpose': 'move', 'note': 't'}
    return {'chapter': 1, 'captured': ['ジョンリギ'], 'orders': {}, 'picked': [], '_records': [],
            'active': 'I:m:1', 'chart_adjust': {'request_id': 'm', 'interim_order': order}}


def test_a_move_from_an_unread_castle_sends_a_non_hero_and_keeps_one_behind():
    mem = _move_memory()
    names = [chart.HERO, 'キャラウェイ', 'ココット', 'クミン']
    # A four-name list is walked to its end first (#3077); this one already was.
    mem['general_list_scan'] = {'step': 'I:m:1', 'castle': 'ジョンリギ', 'end': 'wrapped',
                                'names': names, 'tick': mem.get('tick') or 0}
    actions = policy.deploy_step(_move_list(names), mem)
    assert _plan_region(mem)['general_override']['I:m:1'] == 'キャラウェイ'
    assert _world(mem)['garrison']['ジョンリギ'] == names
    assert decisions(mem, 'move_general_picked')
    assert actions and actions[0]['buttons'] in (['down'], ['a'])


def test_a_move_may_leave_the_hero_alone():
    """Owner 2026-11-17: しゅじんこう一人残して出撃できる -- the hero alone
    satisfies the castle guard, so the move proceeds."""
    mem = _move_memory()
    mem['general_list_scan'] = {'step': 'I:m:1', 'castle': 'ジョンリギ', 'end': 'wrapped',
                                'names': [chart.HERO, 'キャラウェイ', 'ココット'],
                                'tick': mem.get('tick') or 0}
    actions = policy.deploy_step(_move_list([chart.HERO, 'キャラウェイ', 'ココット']), mem)
    assert _plan_region(mem)['general_override']['I:m:1'] == 'キャラウェイ'
    assert actions != [policy.pad('b'), policy.pad('b')]
    assert not decisions(mem, 'sortie_held_hero_guard')


def test_a_move_from_a_castle_with_one_general_is_cancelled_and_remembered():
    """g407: ジョンリギ held only ココット; the move must not empty it."""
    mem = _move_memory()
    assert policy.deploy_step(_move_list(['ココット']), mem) == [policy.pad('b'), policy.pad('b')]
    assert _plan_region(mem)['orders']['I:m:1'] == 'failed' and _world(mem)['garrison']['ジョンリギ'] == ['ココット']
    assert not [c for c in policy.interim_candidates(mem).values()
                if c['purpose'] == 'move' and c['source'] == 'ジョンリギ']


def _move_memory_naming(general):
    mem = _move_memory()
    mem['chart_adjust']['interim_order']['general'] = general
    return mem


def _scanned_move(mem, names):
    # A four-name list is walked to its end first (#3077); this one already was.
    mem['general_list_scan'] = {'step': 'I:m:1', 'castle': 'ジョンリギ', 'end': 'wrapped',
                                'names': names, 'tick': mem.get('tick') or 0}
    return policy.deploy_step(_move_list(names), mem)


def test_a_move_sends_the_general_the_plan_named():
    """g1139 2026-11-06 21:16: the plan named ゼウス (HP 85) for a thickening
    move into ジュメルズ and the list head セルリアク (HP 32) went instead."""
    mem = _move_memory_naming('ゼウス')
    actions = _scanned_move(mem, [chart.HERO, 'セルリアク', 'ゼウス', 'エピィ'])
    assert _plan_region(mem)['general_override']['I:m:1'] == 'ゼウス'
    picked = decisions(mem, 'move_general_picked')
    assert picked and picked[-1]['general'] == 'ゼウス'
    assert '計画' in picked[-1]['reason']
    assert actions and actions[0]['buttons'] in (['down'], ['a'])


def test_a_move_stops_the_scan_when_the_planned_general_is_on_the_page():
    """Owner 2026-11-07: ゼウス was already on the first page while the list
    was pressed down to its 16-press limit before the move was sent."""
    mem = _move_memory_naming('ゼウス')
    actions = policy.deploy_step(_move_list(['ゼウス', chart.HERO, 'キャラウェイ', 'ココット']), mem)
    assert actions == [policy.pad('a')]
    assert _plan_region(mem)['general_override']['I:m:1'] == 'ゼウス'
    scan = mem['general_list_scan']
    assert (scan['end'], scan['general'], scan['presses']) == ('named', 'ゼウス', 0)
    # The page says who is here, not who else is: it is not a garrison.
    assert not _world(mem).get('garrison')


def test_a_named_move_general_who_is_not_here_falls_back_to_the_head():
    mem = _move_memory_naming('ゼウス')
    _scanned_move(mem, [chart.HERO, 'キャラウェイ', 'ココット', 'クミン'])
    assert _plan_region(mem)['general_override']['I:m:1'] == 'キャラウェイ'
    assert decisions(mem, 'move_general_picked')[-1]['general'] == 'キャラウェイ'


def test_a_move_never_sends_the_hero_even_when_the_plan_names_him():
    mem = _move_memory_naming(chart.HERO)
    _scanned_move(mem, [chart.HERO, 'キャラウェイ', 'ココット', 'クミン'])
    assert _plan_region(mem)['general_override']['I:m:1'] == 'キャラウェイ'


def test_a_hero_hub_move_sends_the_hero():
    """Recruiting joins the hero's castle, so the gateway hub only grows when
    he stands there. g1190 2026-11-18 15:12 (#4546): the plan named どうし for
    the hub move, the hero was refused and ラビオリ departed instead."""
    mem = _move_memory_naming(chart.HERO)
    mem['chart_adjust']['interim_order']['hero_hub_move'] = True
    _scanned_move(mem, [chart.HERO, 'キャラウェイ', 'ココット', 'クミン'])
    assert _plan_region(mem)['general_override']['I:m:1'] == chart.HERO
    picked = decisions(mem, 'move_general_picked')
    assert picked and picked[-1]['general'] == chart.HERO


def _world_map_frame(owners):
    """Synthetic Y view: gold frame pixel, open sea, one flag per castle (chapter 1)."""
    from docich import hanjuku_screen
    px = bytearray(256 * 224 * 3)

    def put(x, y, rgb):
        i = (y * 256 + x) * 3
        px[i:i + 3] = bytes(rgb)
    for x in range(256):
        for y in range(224):
            put(x, y, hanjuku_screen.WORLD_SEA)
    put(128, 10, hanjuku_screen.WORLD_BORDER)
    ox, oy = policy.WORLD_MAP_OFFSET[1]
    for name, owner in owners.items():
        wx, wy = CASTLES[name]
        mx, my = round(wx / 8 + ox), round(wy / 8 + oy)
        rgb = policy.WORLD_FLAG_OWN if owner == 'own' else policy.WORLD_FLAG_ENEMY
        for dx in range(4):
            for dy in range(2):
                put(mx + dx, my + dy, rgb)
    return Frame(256, 224, bytes(px))


def test_the_y_whole_map_view_updates_every_castle_owner_and_closes_with_y():
    from docich.hanjuku_screen import parse
    frame = _world_map_frame({'アルマムーン': 'own', 'キカンドン': 'enemy', 'ジョンリギ': 'own'})
    screen = parse(frame)
    assert screen.kind == 'world_map'
    mem = {'chapter': 1, 'captured': ['キカンドン'], '_records': [], 'tick': 7}
    assert policy.world_map_step(screen, mem, frame) == [policy.pad('y')]
    assert mem['captured'] == ['ジョンリギ'] and mem['lost'] == ['キカンドン']
    [owners] = decisions(mem, 'world_map_owners')
    assert owners['observed_metric'] == {'アルマムーン': 'own', 'キカンドン': 'enemy', 'ジョンリギ': 'own'}


def test_the_map_opens_the_y_view_when_idle_and_a_survey_is_due(monkeypatch):
    monkeypatch.delitem(chart.WORLD_MAP_OFFSET, 5)            # an uncalibrated chapter
    mem = {'chapter': 1, 'orders': {}, 'picked': [], '_records': [], 'tick': 10}
    assert policy.map_step(map_screen(100, 100), mem, FRAME) == [policy.pad('y')]
    assert decisions(mem, 'world_map_open') and mem['world_map_tick'] == 10
    mem['_records'] = []
    assert policy._world_map_wanted(mem) is False
    mem['world_map_due'] = True                              # a castle was attacked
    assert policy._world_map_wanted(mem) is True
    mem.pop('world_map_due')
    mem['tick'] = 10 + policy.WORLD_SURVEY_TICKS
    assert policy._world_map_wanted(mem) is True
    assert policy._world_map_wanted({'chapter': 5, 'tick': 0}) is False   # not calibrated


def test_a_lost_search_first_presses_select_to_show_the_hero(monkeypatch):
    monkeypatch.setattr(policy, 'castle_roofs', lambda *_a, **_k: [])
    mem = {'chapter': 1, 'orders': {}, 'picked': [], '_records': [], 'cursor': [500, 500],
           'uncertain': True, 'nav_search': True}
    goal = CASTLES['アルマムーン']
    assert policy.nav_step(map_screen(120, 120), mem, FRAME, goal) == [policy.pad('select')]
    assert decisions(mem, 'select_to_hero') and mem['select_used'] is True
    assert policy.nav_step(map_screen(140, 120), mem, FRAME, goal) != [policy.pad('select')]
    # Never on the sortie target marker.
    mem = {'chapter': 1, '_records': [], 'cursor': [500, 500], 'uncertain': True, 'nav_search': True}
    marker = Screen(lines=[], hand=None, text='', kind='map_target', marker=(120, 120))
    assert policy.nav_step(marker, mem, FRAME, goal) != [policy.pad('select')]


def test_a_home_castle_shown_taken_on_the_y_map_is_retaken_first_and_never_a_fallback():
    frame = _world_map_frame({'アルマムーン': 'enemy', 'ゴーメン': 'own', 'ジョンリギ': 'own'})
    from docich.hanjuku_screen import parse
    mem = {'chapter': 1, 'captured': [], '_records': [], 'tick': 3, 'orders': {},
           'garrison': {'アルマムーン': [], 'ジョンリギ': ['ココット', 'ゼウス']}}
    policy.world_map_step(parse(frame), mem, frame)
    assert mem['home_lost'] is True and mem['lost'][0] == 'アルマムーン'
    assert 'アルマムーン' not in policy._owned(mem)
    first_label, first = next(iter(policy.interim_candidates(mem).items()))
    assert first_label == 'retake_1' and first['target'] == 'アルマムーン'
    assert first['source'] == 'ジョンリギ'
    # Recaptured: back to normal.
    frame = _world_map_frame({'アルマムーン': 'own'})
    policy.world_map_step(parse(frame), mem, frame)
    assert mem['home_lost'] is False and 'アルマムーン' in policy._owned(mem)


def _y_view(cursor_centre, *, gold=False, shift=0):
    """Synthetic Y view with the jump cursor (white ring or gold G corners) at a centre."""
    from docich import hanjuku_screen
    px = bytearray(256 * 224 * 3)

    def put(x, y, rgb):
        i = (y * 256 + x) * 3
        px[i:i + 3] = bytes(rgb)
    for x in range(256):
        for y in range(224):
            put(x, y, hanjuku_screen.WORLD_SEA)
    put(128, 10, hanjuku_screen.WORLD_BORDER)
    cx, cy = cursor_centre
    import math
    if gold:
        # The real G keeps its gold at the four corners of an ~11 px box
        # (readers.world_cursor corner-fill rule), so draw L-shaped corner
        # brackets rather than a ring.
        x0, y0, x1, y1 = round(cx - 5), round(cy - 5), round(cx + 5), round(cy + 5)
        for (ex, ey, sx, sy) in ((x0, y0, 1, 1), (x1, y0, -1, 1), (x0, y1, 1, -1), (x1, y1, -1, -1)):
            for d in range(4):
                put(ex + sx * d, ey, (255, 182 - shift, 0))
                put(ex, ey + sy * d, (255, 182 - shift, 0))
        return Frame(256, 224, bytes(px))
    for a in range(0, 360, 12):
        x, y = round(cx + 5.5 * math.cos(math.radians(a))), round(cy + 5.5 * math.sin(math.radians(a)))
        put(x, y, (255, 255 - shift, 255))
    return Frame(256, 224, bytes(px))


def test_a_far_source_is_reached_through_the_x_castle_list():
    order = {'step': 'X', 'general': 'ゼウス', 'source': 'ジョンリギ', 'target': 'スペンソニア',
             'cards': [], 'after': None, 'note': 't'}
    mem = {'chapter': 1, 'captured': ['ジョンリギ'], 'orders': {}, 'picked': [], '_records': [],
           'active': 'X', 'launched_orders': {'X': order}, 'cursor': list(CASTLES['アルマムーン'])}
    assert policy.map_step(map_screen(140, 120), mem, FRAME) == [policy.pad('x')]
    assert mem['castle_jump']['source'] == 'ジョンリギ'
    assert mem['castle_jump']['phase'] == 'menu'
    assert 'y_jump' not in mem


def test_the_sortie_target_jump_reads_the_gold_g_cursor_and_is_bounded():
    from docich.hanjuku_screen import parse
    order = {'step': 'X', 'general': 'ゼウス', 'source': 'アルマムーン', 'target': 'キカンドン',
             'cards': [], 'after': None, 'note': 't'}
    mem = {'chapter': 1, 'orders': {}, 'picked': [], '_records': [], 'active': 'X',
           'launched_orders': {'X': order}, 'cursor': list(CASTLES['アルマムーン'])}
    marker = Screen(lines=[], hand=None, text='', kind='map_target', marker=(140, 120))
    assert policy.target_step(marker, mem, FRAME) == [policy.pad('y')]
    gx, gy = CASTLES['キカンドン']
    ox, oy = policy.Y_JUMP_OFFSET[1]
    frame = _y_view((gx / 8 + ox, gy / 8 + oy), gold=True)
    assert policy.world_cursor(frame) is not None
    assert policy.world_map_step(parse(frame), mem, frame) == [policy.pad('a')]
    # An unreadable cursor closes Y after a few frames and falls back.
    mem['cursor'] = list(CASTLES['アルマムーン'])
    mem.pop('near_goal', None)                 # a fresh target selection, not the jump's landing
    assert policy.target_step(marker, mem, FRAME) == [policy.pad('y')]
    blank = _world_map_frame({})
    results = [policy.world_map_step(parse(blank), mem, blank) for _ in range(policy.Y_JUMP_WAIT)]
    assert results[-1] == [policy.pad('y')] and decisions(mem, 'y_jump_failed')
    # A jump that closed without ever moving the cursor is not reopened for the
    # same order: Y would only toggle again (g1075 2026-10-28, 69 closes at 0
    # moves left the ring sitting still over the sea for a minute per order).
    mem['cursor'] = list(CASTLES['アルマムーン'])
    assert policy.target_step(marker, mem, FRAME) != [policy.pad('y')]


def test_the_y_cursor_is_found_with_live_capture_colour_shifts():
    """g419 08:23: live frames drew gold 255,181,0 and white 255,254,255, so every jump failed."""
    for gold in (False, True):
        frame = _y_view((150.0, 140.0), gold=gold, shift=1)
        found = policy.world_cursor(frame)
        assert found is not None and abs(found[0] - 150) <= 1 and abs(found[1] - 140) <= 1


def test_stationary_y_cursor_closes_without_confirming_or_retrying_same_order():
    """Synthetic stationary detection models the roof false positive in #2915."""
    order = {'step': 'X'}
    mem = {'chapter': 1, '_records': [], 'cursor': [300, 300], 'uncertain': True}
    policy._start_y_jump(mem, order, 'アルマムーン', 'map')
    frame = _y_view((150.0, 140.0), gold=True)
    actions = [policy._y_jump_step(mem, frame) for _ in range(4)]
    assert all(a['buttons'] != ['a'] for batch in actions for a in batch)
    assert actions[-1] == [policy.pad('y')]
    assert 'y_jump' not in mem and 'near_goal' not in mem
    assert mem['cursor'] == [300, 300] and mem['uncertain'] is True
    assert mem['y_jump_last']['why'] == 'cursor_stationary'
    assert not policy._want_y_jump(mem, order, 'アルマムーン', 'map')
    assert policy._want_y_jump(mem, {'step': 'NEXT'}, 'アルマムーン', 'map')
    assert policy._want_y_jump(mem, order, 'アルマムーン', 'target')
    mem['y_jump_last'] = {'step': 'X', 'mode': 'target', 'moves': 1, 'why': 'view_closed'}
    assert not policy._want_y_jump(mem, order, 'アルマムーン', 'map')


def test_y_cursor_motion_resets_stall_and_can_still_confirm():
    mem = {'chapter': 1, '_records': []}
    policy._start_y_jump(mem, {'step': 'X'}, 'アルマムーン', 'map')
    for point in [(150, 140), (150, 140), (150, 140), (140, 130), (140, 130)]:
        assert policy._y_jump_step(mem, _y_view(point)) != [policy.pad('y')]
    gx, gy = CASTLES['アルマムーン']
    ox, oy = policy.Y_JUMP_OFFSET[1]
    assert policy._y_jump_step(mem, _y_view((gx / 8 + ox, gy / 8 + oy))) == [policy.pad('a')]
    assert decisions(mem, 'y_jump_confirm') and not decisions(mem, 'y_jump_failed')


def test_a_target_is_confirmed_only_on_a_roof_of_the_expected_owner(monkeypatch):
    """g419 08:34/08:44: the hero and ココット were sent to open fields by dead reckoning."""
    def arrived(_screen, mem, *_a, **_k):
        return 'arrived'
    monkeypatch.setattr(policy, 'nav_step', arrived)
    monkeypatch.setattr(policy, 'Y_JUMP_OFFSET', {})
    order = {'step': 'X', 'general': 'どうし', 'source': 'アルマムーン', 'target': 'ゴーメン',
             'cards': [], 'after': None, 'note': 't'}
    mem = {'chapter': 1, 'orders': {}, 'picked': [], '_records': [], 'active': 'X',
           'launched_orders': {'X': order}}
    marker = Screen(lines=[], hand=None, text='', kind='map_target', marker=(8, 55))
    monkeypatch.setattr(policy, 'castle_roofs', lambda *_a, **_k: [])     # open field
    for _ in range(policy.TARGET_MISS_LIMIT - 1):
        assert policy.target_step(marker, mem, FRAME) == []
    assert policy.target_step(marker, mem, FRAME) == [policy.pad('b')]    # cancelled, not sent
    assert _plan_region(mem)['orders']['X'] == 'pending' and not decisions(mem, 'order_launched')
    # On the enemy roof it launches.
    _plan_region(mem)['active'] = 'X'
    monkeypatch.setattr(policy, 'castle_roofs',
                        lambda *_a, **_k: [{'kind': 'enemy', 'target': (10, 57), 'clipped': False}])
    assert policy.target_step(marker, mem, FRAME) == [policy.pad('a')]
    assert decisions(mem, 'sortie_departure_requested')
    # The reservation commits only on the receipt-backed field return.
    trace = {'decision_id': 't', 'frame_sha256': 'e' * 64, 'planned_at': 1.0}
    _flow(mem)['departure_request']['request_trace'] = trace
    _journal(mem)['_departure_input'] = {'request_trace': trace, 'a_inputs': 1}
    policy.observe_sortie_transition(Screen(lines=[], hand=None, text='', kind='map'),
                                     mem, 'map_target')
    assert decisions(mem, 'order_launched')


def test_a_jump_whose_view_closed_early_does_not_block_later_jumps():
    """g419 08:45: an event closed the Y view mid-jump; the stale jump blocked jumps for 10 min."""
    order = {'step': 'X', 'general': 'ゼウス', 'source': 'アルマムーン', 'target': 'キカンドン',
             'cards': [], 'after': None, 'note': 't'}
    mem = {'chapter': 1, 'orders': {}, 'picked': [], '_records': [], 'active': 'X',
           'launched_orders': {'X': order}, 'cursor': [300, 300],
           'y_jump': {'goal': 'アルマムーン', 'mode': 'map', 'step': 'X', 'moves': 8, 'wait': 0,
                      'seen': True}}
    assert policy.map_step(map_screen(140, 120), mem, FRAME) == [policy.pad('x')]
    assert decisions(mem, 'y_jump_failed') and mem['castle_jump']['source'] == 'アルマムーン'


def test_a_jump_confirms_within_one_view_pixel():
    from docich.hanjuku_screen import parse
    gx, gy = CASTLES['アルマムーン']
    ox, oy = policy.Y_JUMP_OFFSET[1]
    mem = {'chapter': 1, '_records': [], 'y_jump': {'goal': 'アルマムーン', 'mode': 'map', 'step': 'X',
                                                    'moves': 0, 'wait': 0}}
    frame = _y_view((gx / 8 + ox, gy / 8 + oy))
    found = policy.world_cursor(frame)
    assert abs(found[0] - (gx / 8 + ox)) <= policy.Y_JUMP_TOL
    assert abs(found[1] - (gy / 8 + oy)) <= policy.Y_JUMP_TOL
    assert policy.world_map_step(parse(frame), mem, frame) == [policy.pad('a')]


def test_the_failed_menu_hold_is_bounded_and_cleared_by_a_y_jump(monkeypatch):
    """g419 09:06: 221 holds after a Y jump left the cell unanchored with menu_miss set."""
    def arrived(_screen, mem, *_a, **_k):
        mem['anchor'], mem['uncertain'] = None, False
        return 'arrived'
    monkeypatch.setattr(policy, 'nav_step', arrived)
    monkeypatch.setattr(policy, 'Y_JUMP_OFFSET', {})
    monkeypatch.setattr(policy, 'castle_roofs',
                        lambda *_a, **_k: [{'kind': 'own', 'target': (140, 120), 'clipped': False}])
    mem = {'chapter': 1, 'orders': {}, 'picked': [], '_records': [], 'active': '1-C1',
           'menu_miss': 1, 'cursor': list(CASTLES['アルマムーン']),
           'castle_jump_skip': {'mode': 'reanchor', 'tick': 0}}
    held = [policy.map_step(map_screen(140, 120), mem, FRAME) for _ in range(policy.MENU_HOLD_LIMIT)]
    assert all(h == [] for h in held)
    assert policy.map_step(map_screen(140, 120), mem, FRAME) == [policy.pad('a')]


def test_the_map_cursor_is_found_next_to_solid_white_snow():
    """g419 09:26: snow matched the bracket pattern everywhere; 220 frames read no cursor."""
    from docich.hanjuku_screen import parse
    px = bytearray(256 * 224 * 3)

    def put(x, y, rgb):
        i = (y * 256 + x) * 3
        px[i:i + 3] = bytes(rgb)
    for x in range(256):
        for y in range(224):
            put(x, y, (240, 240, 240) if x >= 150 else (8, 149, 255))    # snow | sea
    cx, cy = 90, 110                                                    # cursor top-left
    for yy in (cy + 1, cy + 14):
        for xx in (*range(cx + 2, cx + 5), *range(cx + 11, cx + 14)):
            put(xx, yy, (255, 255, 255))
    for d in (2, 3, 4, 10, 11, 12):
        put(cx + 1, cy + d, (255, 255, 255))
        put(cx + 14, cy + d, (255, 255, 255))
    screen = parse(Frame(256, 224, bytes(px)), phase='field')
    assert screen.cursor == (cx, cy)


def test_a_just_opened_jump_waits_for_the_view_instead_of_being_dropped():
    """g419 09:52: the target screen still showed right after Y, and the jump was dropped at 0 moves."""
    order = {'step': 'X', 'general': 'ゼウス', 'source': 'アルマムーン', 'target': 'ゴーメン',
             'cards': [], 'after': None, 'note': 't'}
    mem = {'chapter': 1, 'orders': {}, 'picked': [], '_records': [], 'active': 'X', 'tick': 10,
           'launched_orders': {'X': order}, 'cursor': list(CASTLES['アルマムーン'])}
    marker = Screen(lines=[], hand=None, text='', kind='map_target', marker=(140, 120))
    assert policy.target_step(marker, mem, FRAME) == [policy.pad('y')]
    mem['tick'] = 11
    assert policy.target_step(marker, mem, FRAME) == []                 # still opening
    assert mem['y_jump'] and not decisions(mem, 'y_jump_failed')
    mem['tick'] = 10 + policy.Y_JUMP_OPEN_GRACE
    policy.target_step(marker, mem, FRAME)
    assert decisions(mem, 'y_jump_failed')                              # bounded
    assert not policy._want_y_jump(mem, order, 'ゴーメン', 'target')     # closed at 0 moves


def test_gold_edge_arrows_are_not_a_cursor_and_a_far_jump_is_never_confirmed():
    """g419 10:49: two gold edge arrows read as one cursor; the jump confirmed 50 px off."""
    from docich.hanjuku_screen import parse
    f2 = _world_map_frame({})

    def with_gold(points):
        buf = bytearray(256 * 224 * 3)
        for x in range(256):
            for y in range(224):
                buf[(y * 256 + x) * 3:(y * 256 + x) * 3 + 3] = bytes(f2.pixel(x, y))
        for x, y in points:
            buf[(y * 256 + x) * 3:(y * 256 + x) * 3 + 3] = bytes((255, 181, 0))
        return Frame(256, 224, bytes(buf))
    far = [(x, 55) for x in range(118, 125)] + [(x, 150) for x in range(60, 67)]
    assert policy.world_cursor(with_gold(far)) is None
    mem = {'chapter': 1, '_records': [], 'y_jump': {'goal': 'ゴーメン', 'mode': 'map', 'step': 'X',
                                                    'moves': policy.Y_JUMP_MOVES, 'wait': 0}}
    view = _y_view((150.0, 140.0))                # far from ゴーメン
    assert policy.world_map_step(parse(view), mem, view) == [policy.pad('y')]
    assert decisions(mem, 'y_jump_failed') and 'y_jump' not in mem


def test_the_boss_sortie_accepts_the_hero_row_despite_the_hand_and_icon_tiles():
    """g421 11:48: どうし read cleanly with the hand and an icon on its row; held 80+ minutes."""
    from docich.hanjuku_font import TextLine, UNKNOWN
    clean = TextLine(39, ((120, UNKNOWN), (128, UNKNOWN), (144, 'ど'), (152, 'う'), (160, 'し'),
                          (208, UNKNOWN)))
    assert policy._name_read_cleanly(clean, 'どうし')
    assert not policy._name_read_cleanly(
        TextLine(39, ((136, UNKNOWN), (144, 'ど'), (152, 'う'), (160, 'し'))), 'どうし')
    assert not policy._name_read_cleanly(
        TextLine(39, ((144, 'ど'), (152, UNKNOWN), (160, 'し'))), 'どうし')


def test_the_boss_tower_target_needs_a_y_jump_and_a_cancel_resets_the_jumps(monkeypatch):
    """g421 13:48: the tower has no own/enemy roof; the jump limit carried over a cancel."""
    monkeypatch.setattr(policy, 'castle_roofs', lambda *_a, **_k: [])
    order = {'step': 'F1', 'general': 'どうし', 'source': 'スペンソニア', 'target': 'けっかい',
             'cards': [], 'after': None, 'note': 't'}
    mem = {'chapter': 1, 'orders': {}, 'picked': [], '_records': [], 'active': 'F1',
           'launched_orders': {'F1': order}, 'y_jumps': {'F1:target': 2, 'F1:map': 1, 'G:map': 1}}
    marker = Screen(lines=[], hand=None, text='', kind='map_target', marker=(8, 8))
    assert not policy._target_roof_under_marker(marker, mem, FRAME, order)
    mem['y_jumped'] = {'F1': 'けっかい'}
    assert policy._target_roof_under_marker(marker, mem, FRAME, order)
    mem.pop('y_jumped')
    mem['target_miss'] = {'F1': policy.TARGET_MISS_LIMIT - 1}
    assert policy._unverified_target(marker, mem, order) == [policy.pad('b')]
    assert mem['y_jumps'] == {'G:map': 1}                     # the retry may jump again


def test_a_boss_sortie_without_its_general_continues_with_the_listed_substitute():
    """g421 14:08: ココット was not at スペンソニア while リーキ was on the list.

    Owner (2026-10-14): the listed fit substitute attacks instead of the boss
    backup holding for 12 minutes, and the hero is still never the actor.
    """
    from docich.hanjuku_font import TextLine
    order = {'step': 'F2', 'general': 'ココット', 'source': 'スペンソニア', 'target': 'けっかい',
             'cards': [], 'after': None, 'note': 't'}
    hero = {'step': 'F1', 'general': 'どうし', 'source': 'スペンソニア', 'target': 'けっかい',
            'cards': [], 'after': None, 'note': 't'}
    mem = {'chapter': 1, 'orders': {'F1': 'failed'}, 'picked': [], '_records': [], 'active': 'F2',
           'launched_orders': {'F2': order}, 'target_cancel': {'F1': 2},
           'captured': list(set(chart.CASTLE_NAMES[1]) - {'アルマムーン', 'けっかい'}),
           'chart_plan': {'request_id': 'x', 'orders': [hero, order]}}
    rows = [TextLine(47, tuple((64 + 8 * i, ch) for i, ch in enumerate('しゅつげき'))),
            TextLine(39, tuple((144 + 8 * i, ch) for i, ch in enumerate('どうし'))),
            TextLine(55, tuple((144 + 8 * i, ch) for i, ch in enumerate('リーキ')))]
    screen = Screen(lines=rows, hand=(122, 33, 139, 45), kind='general_list',
                    text='しゅつげきどうしリーキステータス')
    assert policy.deploy_step(screen, mem) != [policy.pad('b'), policy.pad('b')]
    assert _plan_region(mem)['general_override']['F2'] == 'リーキ'
    assert policy.NAME not in _plan_region(mem)['general_override'].values()
    assert policy._order_hero_alternatives(order, mem, [policy.NAME]) == []


def test_an_absent_boss_general_retries_with_the_listed_fit_substitute():
    """A target-cancel retry must not loop on the general who is not there.

    Owner (2026-10-14): it attacks with the fit general the list actually
    shows, and never with the hero.
    """
    from docich.hanjuku_font import TextLine
    order = {'step': 'F1', 'general': 'ココット', 'source': 'スペンソニア', 'target': 'けっかい',
             'cards': [], 'after': None, 'note': 't'}
    mem = {'chapter': 1, 'orders': {'F1': 'failed'}, 'picked': [], '_records': [], 'active': 'F1',
           'target_cancel': {'F1': 2},
           'captured': list(set(chart.CASTLE_NAMES[1]) - {'アルマムーン', 'けっかい'}),
           'garrison': {'スペンソニア': ['リーキ']},
           'chart_plan': {'request_id': 'x', 'orders': [order]}}
    rows = [TextLine(47, tuple((64 + 8 * i, ch) for i, ch in enumerate('しゅつげき'))),
            TextLine(39, tuple((144 + 8 * i, ch) for i, ch in enumerate('リーキ')))]
    screen = Screen(lines=rows, hand=(122, 33, 139, 45), kind='general_list',
                    text='しゅつげきリーキステータス')
    following = policy.next_order(mem)
    assert following is not None and following['step'] == 'F1'
    assert policy.deploy_step(screen, mem) == [policy.pad('a')]
    # The absent ココット is replaced, never re-tried, and the hero is not sent.
    assert _plan_region(mem)['general_override']['F1'] == 'リーキ'
    assert policy.NAME not in _plan_region(mem)['general_override'].values()
    assert policy._order_hero_alternatives(order, mem, [policy.NAME]) == []


def test_after_a_y_jump_the_cursor_is_walked_onto_the_nearest_roof_then_selects(monkeypatch):
    """g421 14:45: a jump landed a few px off スペンソニア and fell into a 20-minute search."""
    order = {'step': 'J3', 'general': 'どうし', 'source': 'スペンソニア', 'target': 'けっかい',
             'cards': [], 'after': None, 'note': 't'}
    mem = {'chapter': 1, 'orders': {}, 'picked': [], '_records': [], 'active': 'J3',
           'captured': list(set(chart.CASTLE_NAMES[1]) - {'アルマムーン', 'けっかい'}),
           'launched_orders': {'J3': order},
           'cursor': list(CASTLES['スペンソニア']),
           'near_goal': {'step': 'J3', 'goal': 'スペンソニア', 'mode': 'map'}}
    roofs = [{'kind': 'own', 'target': (150, 110), 'clipped': False}]
    monkeypatch.setattr(policy, 'castle_roofs', lambda *_a, **_k: roofs)
    moves = policy.map_step(map_screen(140, 120), mem, FRAME)
    assert len(moves) == 1 and sorted(moves[0]['buttons']) == ['right', 'up']
    assert policy.map_step(map_screen(149, 111), mem, FRAME) == [policy.pad('a')]
    assert mem['expect_menu'] is True and 'near_goal' not in mem
    # No roof near the landing (only a far one): re-open Y instead of searching.
    mem.update(near_goal={'step': 'J3', 'goal': 'スペンソニア', 'mode': 'map'}, expect_menu=False)
    monkeypatch.setattr(policy, 'castle_roofs',
                        lambda *_a, **_k: [{'kind': 'own', 'target': (20, 20), 'clipped': False}])
    assert policy.map_step(map_screen(140, 120), mem, FRAME) == [policy.pad('x')]
    assert mem['castle_jump']['source'] == 'スペンソニア'
    assert decisions(mem, 'align_failed') and not mem.get('nav_search')


def test_select_re_places_a_lost_cursor_on_the_heros_castle(monkeypatch):
    """Owner hint: use SELECT when the position is lost (g421 wandered 11 min in 2 h)."""
    monkeypatch.setattr(policy, 'castle_roofs', lambda *_a, **_k: [])
    mem = {'chapter': 1, '_records': [], 'cursor': [500, 500], 'uncertain': True,
           'captured': ['スペンソニア'], 'garrison': {'スペンソニア': ['どうし', 'リーキ']}}
    goal = CASTLES['ゴーメン']
    first = policy.nav_step(map_screen(120, 120), mem, FRAME, goal)
    assert first != [policy.pad('select')]                            # one unanchored frame
    assert policy.nav_step(map_screen(120, 120), mem, FRAME, goal) == [policy.pad('select')]
    assert mem['cursor'] == list(CASTLES['スペンソニア']) and decisions(mem, 'select_to_hero')
    # Hero marching: his castle is unknown, so no re-placement.
    mem = {'chapter': 1, '_records': [], 'cursor': [500, 500], 'uncertain': True, 'tick': 5,
           'captured': ['スペンソニア'], 'garrison': {'スペンソニア': ['どうし']},
           'sorties': {'X': {'general': 'どうし', 'target': 'ゴーメン', 'status': 'en_route', 'tick': 4}}}
    assert policy._hero_castle(mem) is None


def test_a_general_far_behind_opens_the_rescue_menu_before_the_melee_decides():
    """g421 15:09/15:13: 26 vs 48 and 27 vs 38 died with an unused egg."""
    far = {'ally_hp': 26, 'enemy_hp': 48, 'start_ally_hp': 26, 'enemy': 'ソーピニヨン', 'ally': 'キャンディー'}
    assert policy._survival_needed(far)
    close = {'ally_hp': 27, 'enemy_hp': 38, 'start_ally_hp': 27, 'enemy': 'コリアンダー', 'ally': 'ビシソワーズ'}
    # HP alone is just above 70%, but combat 3 vs 7 now opens rescue.
    assert policy._survival_needed(close)
    # タピオカ 36/50 stays above the 70%-of-max wear window: keep the HP boundary.
    balanced = {**close, 'ally': 'タピオカ', 'ally_hp': 36, 'start_ally_hp': 36}
    assert not policy._survival_needed(balanced)
    close['ally_hp'] = 26                                  # after one clash: 26 <= 70% of 38
    assert policy._survival_needed(close)
    ahead = {'ally_hp': 82, 'enemy_hp': 39, 'start_ally_hp': 82, 'enemy': 'カシュー', 'ally': 'ヴィーナス'}
    assert policy._survival_needed(ahead)  # HP lead cannot answer an egg clash without a kit
    ahead['side'] = 'defense'
    assert policy._survival_needed(ahead)  # defense also needs resources before an egg clash
    ahead['planned_cards'] = ['フットバース']
    assert not policy._survival_needed(ahead)  # keep the charted kit's path


def _message(text):
    return Screen(lines=[], hand=None, text=text, kind='text')


def test_a_castle_only_the_next_chapter_has_advances_the_chapter_and_drops_chapter_1_routes():
    # g421: the header reads 「2ねん5のつき」 (no chapter), so after クイーン fell
    # at 14:41 the bot fought at アルマムーン yet steered by chapter 1 cells.
    mem = {**g401_memory(), 'cursor': [265, 270], 'y_jumps': {'I:1:map': 3}, 'lost': ['ゴーメン']}
    # The home castle is アルマムーン in every chapter: never evidence (g436 21:33).
    assert policy.message_step(_message('アルマムーンじょうがてきにせめこまれました!'), mem) == [policy.pad('a')]
    assert mem['chapter'] == 1 and not decisions(mem, 'chapter_seen')
    assert decisions(mem, 'defense_observed')[0]['castle'] == 'アルマムーン'   # chapter 1 label
    assert policy.message_step(_message('フーリックじょうがてきにせめこまれました!'), mem) == [policy.pad('a')]
    assert mem['chapter'] == 2 and mem['chapter_evidence'] == 'フーリック'
    assert mem['variant'] == 'chart'                      # chapter 2 cells were measured
    for key in ('cursor', 'orders', 'sorties', 'garrison', 'captured', 'lost', 'y_jumps'):
        assert key not in mem
    assert decisions(mem, 'chapter_seen')[0]['observed_metric'] == {'chapter': 2, 'evidence': 'フーリック'}
    assert decisions(mem, 'defense_observed')[-1]['castle'] == 'フーリック'


def test_a_defense_message_marks_the_castle_for_the_corridor():
    """A measured せめこまれました keeps two residents home (v765)."""
    mem = {**g401_memory(), 'tick': 500}
    assert policy.message_step(_message('アルマムーンじょうがてきにせめこまれました!'), mem) == [policy.pad('a')]
    assert mem['defense_seen']['アルマムーン'] == 500


def test_a_chapter_2_memory_without_evidence_returns_to_chapter_1_once():
    # g436: the v44-v60 check had switched a chapter 1 game to chapter 2 on アルマムーン.
    mem = {'chapter': 2, 'variant': 'chart', '_records': [], 'orders': {'2-Z1': 'pending'}, 'cursor': [522, 847]}
    policy._repair_home_name_chapter(mem)
    assert mem['chapter'] == 2                            # no chapter 1 history: untouched
    mem['home_alias_repaired'] = True                     # v60 ran while it was chapter 1
    policy._repair_home_name_chapter(mem)
    assert mem['chapter'] == 1 and mem['chapter_evidence'] == 'reverted_home_name'
    assert 'orders' not in mem and 'cursor' not in mem
    assert decisions(mem, 'chapter_seen')[0]['resulting_stage'] == 1
    mem['chapter'] = 2
    policy._repair_home_name_chapter(mem)                 # a chapter entered with evidence stays
    assert mem['chapter'] == 2


def test_an_unmeasured_chapter_never_walks_another_chapters_cells(monkeypatch):
    monkeypatch.setitem(chart.CASTLES, 3, {})
    monkeypatch.delitem(chart.WORLD_MAP_OFFSET, 3)
    monkeypatch.delitem(chart.Y_JUMP_OFFSET, 3)
    mem = {'chapter': 2, 'variant': 'chart', '_records': [], 'name': {'done': True}}
    policy.observe_chapter_castle(mem, 'グリン')             # only chapter 3 has グリン
    assert mem['chapter'] == 3 and mem['variant'] == 'chart_unavailable'
    assert policy.map_step(map_screen(140, 120), mem, FRAME) in ([], None)


def test_chapter_2_cells_put_every_measured_flag_on_the_y_view_grid():
    # Isolated probe (g421 chapter 2 state): the Y flags' top-left pixels.
    flags = {'アウスパジア': (101, 81), 'ドミノーラ': (125, 107), 'ハドリバーグ': (157, 137)}
    ox, oy = policy.WORLD_MAP_OFFSET[2]
    for name, (fx, fy) in flags.items():
        x, y = chart.castles(2)[name]
        assert abs(x / 8 + ox - fx) <= 1 and abs(y / 8 + oy - fy) <= 1
    assert [o['step'] for o in chart.orders(2)] == ['2-Z1', '2-C1', '2-V1', '2-S1', '2-Z2', '2-V2', '2-Z3', '2-B1']


def test_the_island_picker_confirms_the_observed_owned_castle_with_a_twice(monkeypatch):
    # Isolated probe 2026-09-29: きかん opens a whole-island picker with the R
    # ring on the home castle; A, A sends the general home (B, A cancels).
    mem = {'chapter': 2, 'tick': 50, '_records': [],
           'recall': {'stage': 'dest', 'target': [141, 122], 'steps': 5}}
    view = Screen(lines=[], hand=None, text='', kind='world_map')
    def owned_cursor(frame, *_):
        x, y = chart.castles(mem['chapter'])[chart.home_castle(mem['chapter'])]
        ox, oy = policy.WORLD_MAP_OFFSET[mem['chapter']]
        return x / 8 + ox, y / 8 + oy
    monkeypatch.setattr(policy, 'world_cursor', owned_cursor)
    monkeypatch.setattr(policy, 'world_flags', lambda frame, chapter: {chart.home_castle(chapter): 'own'})
    assert policy.world_map_step(view, mem, FRAME) == [policy.pad('a'), {'type': 'wait', 'ms': 700},
                                                        policy.pad('a')]
    assert _flow(mem)['recall']['stage'] == 'await_dispatch'
    assert decisions(mem, 'camp_recall_requested')[0]['observed_metric']['castle'] == 'アルマムーン'
    # The weak hero's recall ends the same way and cancels his attack march.
    mem = {'chapter': 1, 'tick': 50, '_records': [],
           'sorties': {'1-A2': {'general': policy.NAME, 'target': 'ゴーメン', 'status': 'en_route', 'tick': 40}},
           'recall': {'stage': 'dest', 'hero': True, 'steps': 1, 'sorties': ['1-A2']}}
    assert policy.world_map_step(view, mem, FRAME) == [policy.pad('a'), {'type': 'wait', 'ms': 700},
                                                        policy.pad('a')]
    assert _flow(mem)['recall']['stage'] == 'await_dispatch'
    assert _sorties(mem)['1-A2']['status'] == 'en_route'
    assert decisions(mem, 'camp_recall_requested')[0]['observed_metric']['castle'] == 'アルマムーン'


def test_the_g_cursor_is_read_beside_another_gold_icon():
    pixels = bytearray(256 * 224 * 3)

    def put(x, y, colour):
        pixels[(y * 256 + x) * 3:(y * 256 + x) * 3 + 3] = bytes(colour)
    for dx in range(0, 15):                                 # G corners, 15 px box
        for x, y in ((120 + dx, 146), (120 + dx, 160)):
            if dx < 4 or dx > 10:
                put(x, y, (255, 182, 0))
    for dy in range(0, 15):
        for x, y in ((120, 146 + dy), (134, 146 + dy)):
            if dy < 4 or dy > 10:
                put(x, y, (255, 182, 0))
    for x in range(98, 104):                                # a gold camp triangle 25 px away
        put(x, 124, (255, 182, 0)); put(x, 125, (255, 182, 0))
    frame = Frame(256, 224, bytes(pixels))
    assert policy.world_cursor(frame) == (127.0, 153.0)


def test_chapter_1_castle_names_never_advance_the_chapter():
    for text in ('ジョンリギじょうがてきにせめこまれました!', 'アルマムーンじょうがてきにせめこまれました!',
                 'ゼウスしょうぐんがゴーメンじょうにのりこんだ!'):
        mem = g401_memory()
        policy.message_step(_message(text), mem)
        assert mem['chapter'] == 1 and not decisions(mem, 'chapter_seen')


def test_the_year_month_header_is_not_a_chapter():
    from docich.hanjuku_screen import HEADER
    year, month = HEADER.search('2ねん5のつき35Gしょうにん').groups()[1:3]
    assert HEADER.search('2ねん5のつき35G').group(1) is None and (year, month) == ('2', '5')


TRIANGLE = [(0, 0), (1, 0), (0, 1), (1, 1), (2, 1), (0, 2), (1, 2), (2, 2), (3, 2),
            (0, 3), (1, 3), (2, 3), (3, 3), (4, 3),
            (0, 4), (1, 4), (2, 4), (3, 4), (4, 4), (5, 4),
            (0, 5), (1, 5), (2, 5), (3, 5), (4, 5), (5, 5), (6, 5)]


def _y_view_with_marker():
    from docich import hanjuku_screen
    px = bytearray(256 * 224 * 3)

    def put(x, y, rgb):
        i = (y * 256 + x) * 3
        px[i:i + 3] = bytes(rgb)
    for x in range(256):
        for y in range(224):
            put(x, y, hanjuku_screen.WORLD_SEA)
    put(128, 10, hanjuku_screen.WORLD_BORDER)
    for dx, dy in TRIANGLE:
        put(120 + dx, 120 + dy, policy.WORLD_MARKER)
    ox, oy = policy.WORLD_MAP_OFFSET[1]
    for name, owner in (('アルマムーン', 'own'), ('キカンドン', 'enemy')):
        wx, wy = CASTLES[name]
        mx, my = round(wx / 8 + ox), round(wy / 8 + oy)
        rgb = policy.WORLD_FLAG_OWN if owner == 'own' else policy.WORLD_FLAG_ENEMY
        for dx in range(4):
            for dy in range(2):
                put(mx + dx, my + dy, rgb)
    return Frame(256, 224, bytes(px))


def test_world_markers_reads_a_triangle_and_skips_castle_flags():
    assert policy.world_markers(_y_view_with_marker()) == [(120, 120, 126, 125)]


def test_the_y_view_records_army_markers_on_the_survey():
    from docich.hanjuku_screen import parse
    frame = _y_view_with_marker()
    screen = parse(frame)
    assert screen.kind == 'world_map'
    mem = {'chapter': 1, 'captured': [], '_records': [], 'tick': 7}
    assert policy.world_map_step(screen, mem, frame) == [policy.pad('y')]
    [units] = decisions(mem, 'world_map_units')
    assert units['observed_metric'] == {'count': 1, 'boxes': [[120, 120, 126, 125]]}
    assert '▲' in units['reason']


def test_the_y_view_silent_without_markers():
    from docich.hanjuku_screen import parse
    frame = _world_map_frame({'アルマムーン': 'own'})
    mem = {'chapter': 1, 'captured': [], '_records': [], 'tick': 7}
    policy.world_map_step(parse(frame), mem, frame)
    assert not decisions(mem, 'world_map_units')


def test_a_winter_map_without_readable_roofs_trusts_the_confirmed_jump(monkeypatch):
    # g421 18:13: winter repainted the map, the G stood on フーリック's castle,
    # no roof was read and the jump was reopened six times.
    monkeypatch.setattr(policy, 'castle_roofs', lambda *_a, **_k: [])
    order = {'step': '2-Z1', 'general': 'ゼウス', 'source': 'アルマムーン', 'target': 'フーリック',
             'cards': (), 'after': None, 'note': 'test'}
    marker = Screen(lines=[], hand=None, text='', kind='map_target', marker=(140, 120))
    mem = {'chapter': 2, '_records': [], 'y_jumped': {'2-Z1': 'フーリック'}}
    assert policy._align_on_roof(marker, mem, FRAME, ('enemy',), '2-Z1:target') == 'on'
    assert policy._target_roof_under_marker(marker, mem, FRAME, order) is True
    # Without a jump to that castle there is still no confirmation by guesswork.
    assert policy._target_roof_under_marker(marker, {'chapter': 2, '_records': []}, FRAME, order) is False


def test_a_resumed_target_gets_fresh_jumps_and_an_unplaced_marker_never_idles(monkeypatch):
    # g421 18:24: six target jumps were spent before a defense battle; after it
    # the marker came back with no known place and the bot pressed nothing.
    monkeypatch.setattr(policy, 'castle_roofs', lambda *_a, **_k: [])
    order = {'step': '2-Z1', 'general': 'ゼウス', 'source': 'アルマムーン', 'target': 'フーリック',
             'cards': [], 'after': None, 'note': 't'}
    marker = Screen(lines=[], hand=None, text='', kind='map_target', marker=(140, 120))
    mem = {'chapter': 2, 'orders': {'2-Z1': 'pending'}, 'picked': [], '_records': [], 'active': '2-Z1',
           'launched_orders': {'2-Z1': order}, 'y_jumps': {'2-Z1:target': policy.Y_JUMP_LIMIT}}
    results = [policy.target_step(marker, mem, FRAME) for _ in range(policy.TARGET_MISS_LIMIT)]
    assert results[-1] != [] and decisions(mem, 'target_not_under_marker')
    # Resuming after an interruption restores the target jumps.
    mem = {'chapter': 2, 'orders': {'2-Z1': 'launched_unconfirmed'}, '_records': [],
           'sortie_attempt': {'step': '2-Z1', 'target_seen': True},
           'y_jumps': {'2-Z1:target': policy.Y_JUMP_LIMIT, '2-Z1:map': 1}, 'y_jumped': {'2-Z1': 'フーリック'}}
    policy.observe_sortie_transition(marker, mem, 'battle')
    assert decisions(mem, 'sortie_target_resumed')
    assert mem['y_jumps'] == {'2-Z1:map': 1} and '2-Z1' not in mem['y_jumped']


def test_the_source_castle_name_is_read_before_anyone_is_sent():
    # g421 18:13: A opened フーリック's menu (the hero's castle) while the bot
    # believed it was at アルマムーン, and the hero was "sent" to his own castle.
    order = {'step': '2-Z1', 'general': 'ゼウス', 'source': 'アルマムーン', 'target': 'フーリック',
             'cards': [], 'after': None, 'note': 't'}
    mem = {'chapter': 2, 'orders': {'2-Z1': 'pending'}, 'picked': [], '_records': [], 'active': '2-Z1',
           'launched_orders': {'2-Z1': order}, 'cursor': list(chart.castles(2)['アルマムーン'])}

    status = Screen(lines=[], hand=None, text='しゅつげきフーリックじょうステータスしゅうにゅう22Gレベル2しょうぐん1めいどうし',
                    kind='castle_menu')
    assert policy._check_source_castle(status, mem, order) == [policy.pad('b'), {'type': 'wait', 'ms': 500},
                                                                policy.pad('b')]
    assert mem['cursor'] == list(chart.castles(2)['フーリック']) and mem['source_miss']['2-Z1'] == 1
    assert decisions(mem, 'source_castle_mismatch')[0]['observed_metric']['castle'] == 'フーリック'
    right = Screen(lines=[], hand=None, text='しゅつげきアルマムーンじょうステータスしゅうにゅう30Gレベル1しょうぐん3めいゼウス',
                   kind='castle_menu')
    assert policy._check_source_castle(right, mem, order) == [policy.pad('b')]
    assert mem['castle_verified'] == '2-Z1'
    assert policy._check_source_castle(right, mem, order) == [policy.pad('b')]  # still open: close first


def test_the_last_general_never_leaves_our_last_castle(monkeypatch):
    # g421 18:55: アルマムーン was our only castle and どうし its only general;
    # he was sent to ドミノーラ, the empty castle fell at 18:57 and the game ended.
    order = {'step': '2-C1', 'general': 'ココット', 'source': 'アルマムーン', 'target': 'ドミノーラ',
             'cards': [], 'after': None, 'note': 't'}
    mem = {'chapter': 2, 'tick': 100, 'orders': {'2-C1': 'pending'}, 'picked': [], '_records': [],
           'active': '2-C1', 'launched_orders': {'2-C1': order}, 'captured': [], 'lost': ['フーリック'],
           'castle_verified': '2-C1'}
    alone = Screen(lines=[], hand=(150, 40), text='しゅつげきステータスどうし', kind='general_list')
    monkeypatch.setattr(policy, '_present_generals', lambda _screen: ['どうし'])
    assert policy.deploy_step(alone, mem) == [policy.pad('b'), {'type': 'wait', 'ms': 300}, policy.pad('b')]
    assert _plan_region(mem)['orders']['2-C1'] == 'pending' and _plan_region(mem)['active'] is None
    assert decisions(mem, 'sortie_held_last_castle')
    assert policy._last_castle_held(mem, order)
    mem['tick'] = 100 + policy.LAST_CASTLE_HOLD_TICKS
    assert not policy._last_castle_held(mem, order)                   # bounded: read the list again
    # A second castle only helps when somebody is known to stand in it.
    mem['captured'] = ['フーリック']
    assert policy._keep_last_castle(alone, mem, order) is not None           # フーリック never read
    _world(mem)['garrison'] = {'フーリック': ['ゼウス']}
    assert policy._keep_last_castle(alone, mem, order) is None
    # ... and is not marching away (isolated probe: both castles emptied at once).
    mem['sorties'] = {'2-Z2': {'general': 'ゼウス', 'target': 'ウラノポリス', 'status': 'en_route',
                               'tick': mem['tick']}}
    assert policy._keep_last_castle(alone, mem, order) is not None


def test_a_held_order_is_skipped_for_one_from_a_staffed_castle(monkeypatch):
    held = {'step': 'A', 'general': 'ゼウス', 'source': 'フーリック', 'target': 'ウラノポリス',
            'cards': [], 'after': None, 'note': 't'}
    other = {'step': 'B', 'general': 'ヴィーナス', 'source': 'アルマムーン', 'target': 'ハドリバーグ',
             'cards': [], 'after': None, 'note': 't'}
    monkeypatch.setattr(policy, '_orders', lambda _mem: (held, other))
    mem = {'chapter': 2, 'tick': 10, 'orders': {}, 'captured': ['フーリック'], '_records': [],
           'garrison': {'フーリック': ['ゼウス']}, 'last_castle_hold': {'castle': 'フーリック', 'tick': 5}}
    assert policy.next_order(mem) is other
    _world(mem)['garrison']['アルマムーン'] = ['ヴィーナス', 'どうし']
    # Another castle having a defender does not let フーリック send its last.
    assert policy.next_order(mem) is other
    _world(mem)['garrison']['フーリック'].append('リーキ')
    assert policy.next_order(mem) is held


def test_chapter_1_home_is_verified_by_its_real_name_and_wrongly_failed_orders_return():
    # g436 21:19: ステータス shows 「アルマムーンじょう」 but the chart said ほんじょう,
    # so every home sortie was refused and 1-A1/1-V1 failed before leaving. The
    # labels now match, and the check still has to accept the screen's own name.
    order = next(o for o in chart.orders(1) if o['step'] == '1-A1')
    mem = {'chapter': 1, 'orders': {'1-A1': 'pending'}, 'picked': [], '_records': [], 'active': '1-A1'}
    status = Screen(lines=[], hand=None, kind='castle_menu',
                    text='しゅつげきアルマムーンじょうステータスしゅうにゅう30Gレベル1しょうぐん4めいどうし')
    assert policy._check_source_castle(status, mem, order) == [policy.pad('b')]
    assert mem['castle_verified'] == '1-A1' and not decisions(mem, 'source_castle_mismatch')
    # Orders failed by the old check come back once; launched ones stay.
    mem = {'chapter': 1, '_records': [], 'orders': {'1-A1': 'failed', '1-V1': 'failed', '1-C1': 'launched'},
           'launched_orders': {'1-C1': {}}, 'source_miss': {'1-V1': 2}}
    policy._repair_home_alias_failures(mem)
    assert _plan_region(mem)['orders'] == {'1-C1': 'launched'} and mem['source_miss'] == {}
    assert decisions(mem, 'orders_restored')[0]['observed_metric'] == ['1-A1', '1-V1']
    _plan_region(mem)['orders']['1-A1'] = 'failed'
    policy._repair_home_alias_failures(mem)                 # once only
    assert _plan_region(mem)['orders']['1-A1'] == 'failed'


def test_a_stray_camp_menu_is_recognized_for_closing():
    # g436 22:04: the camp menu opened by a stray A stayed open for an hour.
    menu = Screen(lines=[], hand=(50, 25), text='いどうステータスキャンプきかん', kind='text')
    assert policy.is_camp_menu(menu)
    assert not policy.is_camp_menu(Screen(lines=[], hand=None, text='しゅつげきステータス', kind='castle_menu'))


def test_a_hero_weakened_by_a_road_battle_is_recalled_before_his_next_fight(monkeypatch):
    # g436 23:15-23:18: won a road battle 90 -> 14 HP while marching on ゴーメン,
    # marched on and died there (game over).
    mem = {'chapter': 1, 'tick': 100, '_records': [], 'hero_max_hp': 90, 'captured': ['キカンドン'],
           'sorties': {'1-A2': {'general': policy.NAME, 'target': 'ゴーメン', 'source': 'キカンドン',
                                'status': 'en_route', 'tick': 90}}}
    policy._maybe_recall_weak_hero(mem, {'ally': policy.NAME}, 'win', 14)
    assert _flow(mem)['recall']['stage'] == 'hero_focus' and decisions(mem, 'hero_recall_start')
    # A healthy win, or a hero not marching, leaves him alone.
    calm = {**mem, 'recall': None, '_records': []}
    calm.pop('recall')
    policy._maybe_recall_weak_hero(calm, {'ally': policy.NAME}, 'win', 70)
    assert 'recall' not in calm
    # Owner 2026-11-19: the recall leaves through いどう → whole-map Y at once,
    # so the first input is Y rather than the SELECT/きかん menu walk.
    assert policy.camp_recall_step(map_screen(140, 120), mem, FRAME) == [policy.pad('y')]
    assert _flow(mem)['recall']['stage'] == 'y_route'
    assert mem['y_jump']['goal'] == 'キカンドン' and mem['y_jump']['mode'] == 'target'
    mem.pop('y_jump')
    mem.setdefault('y_jumped', {})['RECALL'] = 'キカンドン'          # the jump confirmed there
    marker = Screen(lines=[], hand=None, text='', kind='map_target', marker=(140, 120))
    assert policy.camp_recall_step(marker, mem, FRAME) == [policy.pad('a')]
    assert _flow(mem)['recall']['stage'] == 'await_dispatch' and _sorties(mem)['1-A2']['status'] == 'en_route'
    assert decisions(mem, 'camp_recall_requested')[0]['observed_metric']['castle'] == 'キカンドン'


def test_a_hero_inside_a_castle_is_not_recalled():
    mem = {'chapter': 1, 'tick': 100, '_records': [], 'recall': {'stage': 'menu', 'hero': True, 'steps': 0}}
    castle_menu = Screen(lines=[], hand=(42, 25), text='しゅつげきステータス', kind='castle_menu')
    assert policy.camp_recall_step(castle_menu, mem, FRAME) == [policy.pad('b')]
    assert 'recall' not in _flow(mem) and decisions(mem, 'hero_recall_skipped')


def test_carried_cards_stay_below_the_enemy_egg_threshold():
    # gcgx ai.html: the enemy uses its egg when the cards total 48+ card IDs.
    assert policy._cap_card_ids(['クースカン', 'ミックミー', 'ミックミー']) == ['クースカン', 'ミックミー', 'ミックミー']  # 47
    assert policy._cap_card_ids(['エンジェリン', 'エンジェリン', 'イッテツーン']) == ['エンジェリン', 'エンジェリン', 'イッテツーン']  # 44
    # Chapter 2's エンジェリン+マグネガキン+ファバード (80) keeps what fits in plan order.
    assert policy._cap_card_ids(['エンジェリン', 'マグネガキン', 'ファバード']) == ['エンジェリン']
    order = {'step': '2-X', 'general': 'ゼウス', 'source': 'アルマムーン', 'target': 'グロン',
             'cards': ('エンジェリン', 'マグネガキン', 'イッテツーン'), 'after': None, 'note': 't'}
    mem = {'chapter': 2, '_records': []}
    assert policy._deploy_cards(order, mem) == ['エンジェリン', 'イッテツーン']
    assert decisions(mem, 'cards_capped')[0]['observed_metric']['id_sum'] == 22
    policy._deploy_cards(order, mem)
    assert len(decisions(mem, 'cards_capped')) == 1          # recorded once per plan


def test_monthly_chikujou_raises_a_castle_only_with_money_to_spare(monkeypatch):
    # Owner (2026-09-29): ちくじょう when there is money to spare. Flow measured
    # in the isolated probe (chapter 2 month menu).
    from docich.hanjuku_screen import Screen as S
    original = policy.menu_to
    monkeypatch.setattr(policy, 'menu_to',
                        lambda screen, label: 'here' if label in ('うむッ!', 'いかんッ!', 'アルマムーン')
                        else original(screen, label))
    mem = {'chapter': 2, '_records': [], 'month_sub': {'kind': 'chikujou', 'gold_before': 96, 'presses': 0}}
    sub = _flow(mem)['month_sub']
    ask = S(lines=[], hand=None, kind='text', text='アルマムーン1どのしろをぞうちくなさいますか?',
            header={'chapter': None, 'year': 2, 'month': 6, 'gold': 96})
    assert policy._chikujou_step(ask, mem, sub) == [policy.pad('a')]
    from test_hanjuku_multi_chikujou import line
    confirm = S(lines=[line(32, 199, '5Gかかりますが')], hand=None, kind='yes_no',
                text='アルマムーンじょうですなうむッ!5Gかかりますがよろしいですかないかんッ!',
                header={'chapter': None, 'year': 2, 'month': 6, 'gold': 96})
    assert policy._chikujou_step(confirm, mem, sub) == [policy.pad('a')]
    assert sub['quoted_cost'] == 5
    done = S(lines=[], hand=None, kind='text', text='アルマムーンじょうのレベルが2になりましたぞ', header=None)
    assert policy._chikujou_step(done, mem, sub) == [policy.pad('a')]
    again = S(lines=[], hand=None, kind='text', text='これいじょうのぞうちくはできませんぞ!!どのしろをぞうちくなさいますか?',
              header=None)
    assert policy._chikujou_step(again, mem, sub) == [policy.pad('b')]
    # Too little left after the wage reserve: decline.
    poor = {'chapter': 2, '_records': [], 'month_sub': {'kind': 'chikujou', 'gold_before': 40, 'presses': 0}}
    pricey = S(lines=[line(24, 199, '15Gかかりますが')], hand=None, kind='yes_no', text='うむッ!15Gかかりますがよろしいですかないかんッ!',
               header={'chapter': None, 'year': 2, 'month': 6, 'gold': 40})
    assert policy._chikujou_step(pricey, poor, _flow(poor)['month_sub']) == [policy.pad('a')]   # on いかんッ!
    assert _flow(poor)['month_sub'].get('declined') and decisions(poor, 'chikujou_declined')


def test_a_chikujou_sub_stays_tracked_until_the_flow_leaves_the_month_menu():
    # g462 18:06:02-18:11:15: the month menu was still on screen when ちくじょう
    # opened, so the sub ended before the game reacted. The castle list and its
    # confirm then ran through the generic paths, the upgrade finished, and the
    # 「これいじょうのぞうちく」 exit screen repeated A for 300 s until the run
    # watchdog ended the corner.
    from docich.hanjuku_screen import Screen as S
    menu = S(lines=[], hand=None, kind='month_menu', text='', header={'gold': 80})
    mem = {'chapter': 1, '_records': [],
           'month_sub': {'kind': 'chikujou', 'gold_before': 80, 'presses': 0, 'left_menu': False}}
    for _ in range(policy.MONTH_SUB_MENU_WAIT - 1):
        assert policy._finish_month_sub(menu, mem, {'chikujou': 'opened'}) is False
        assert _flow(mem)['month_sub'] and not decisions(mem, 'chikujou')
    ask = S(lines=[], hand=None, kind='text', text='アルマムーン1どのしろをぞうちくなさいますか?',
            header={'gold': 80})
    policy.month_sub_step(ask, mem)                       # a non-menu frame: the flow left
    assert _flow(mem)['month_sub'].get('left_menu') is True
    _flow(mem)['month_sub']['quoted_cost'] = 5
    paid = S(lines=[], hand=None, kind='month_menu', text='', header={'gold': 75})
    assert policy._finish_month_sub(paid, mem, {'chikujou': 'opened'}) is True
    assert 'month_sub' not in _flow(mem)
    assert decisions(mem, 'chikujou')[0]['observed_metric']['gold_after'] == 75
    assert decisions(mem, 'chikujou')[0]['observed_metric']['payment_verified'] is True
    assert decisions(mem, 'chikujou')[0]['observed_metric']['upgrade_verified'] is False
    assert decisions(mem, 'chikujou')[0]['deviation_reason'] == 'result_not_observed'
    # A menu the game never leaves cannot hold the month forever.
    stalled = {'chapter': 1, '_records': [],
               'month_sub': {'kind': 'chikujou', 'gold_before': 80, 'presses': 0, 'left_menu': False}}
    for _ in range(policy.MONTH_SUB_MENU_WAIT - 1):
        assert policy._finish_month_sub(menu, stalled, {'chikujou': 'opened'}) is False
    assert policy._finish_month_sub(menu, stalled, {'chikujou': 'opened'}) is True
    assert 'month_sub' not in _flow(stalled)


def test_an_untracked_chikujou_screen_is_closed_with_b():
    from docich.hanjuku_screen import Screen as S
    mem = {'chapter': 1, '_records': []}
    stuck = S(lines=[], hand=None, kind='text',
              text='アルマムーン3これいじょうのぞうちくはできませんぞ!!どのしろをぞうちくなさいますか?',
              header=None)
    assert policy.chikujou_leftover(stuck, mem) is True
    assert decisions(mem, 'chikujou_leftover')[0]['deviation_reason'] == 'chikujou_state_lost'
    assert policy.chikujou_leftover(stuck, mem) is True
    assert len(decisions(mem, 'chikujou_leftover')) == 1    # recorded once, B keeps going
    _flow(mem)['month_sub'] = {'kind': 'chikujou', 'gold_before': 80, 'presses': 0}
    assert policy.chikujou_leftover(stuck, mem) is False     # the tracked flow owns the screen
    _flow(mem).pop('month_sub')
    talk = S(lines=[], hand=None, kind='text', text='てきにんしゃはゼウスしょうぐんですな', header=None)
    assert policy.chikujou_leftover(talk, mem) is False


def test_the_castle_guard_only_holds_while_few_castles_remain(monkeypatch):
    # Owner (2026-09-29): with six castles the guard cancelled the hero's charted
    # sortie to スペンソニア; only one or two castles risk a total loss.
    monkeypatch.setattr(policy, '_present_generals', lambda _screen: [policy.NAME])
    order = {'step': '1-A3', 'general': policy.NAME, 'source': 'ゴーメン', 'target': 'スペンソニア',
             'cards': [], 'after': None, 'note': 't'}
    screen = Screen(lines=[], hand=(150, 40), text='', kind='general_list')
    mem = {'chapter': 1, 'tick': 10, '_records': [], 'orders': {'1-A3': 'pending'},
           'captured': ['キカンドン', 'ナキューメラ', 'ジョンリギ', 'カストーラ', 'ゴーメン']}
    assert policy._keep_last_castle(screen, mem, order) is None
    mem['captured'] = ['ゴーメン']                    # home + ゴーメン: two castles
    assert policy._keep_last_castle(screen, mem, order) is not None


@pytest.mark.parametrize('companion', [True, False])
def test_unusable_plan_falls_back_to_boss_companion_before_following_hero(companion):
    # g438 03:48: the adopted plan's only order sent the dead ココット from an
    # empty ジョンリギ; every castle but the boss's was ours and the bot idled.
    mem = {'chapter': 1, 'tick': 1800, '_records': [], 'orders': {'A:x:J1': 'pending'},
           'captured': ['カストーラ', 'キカンドン', 'ゴーメン', 'ジョンリギ', 'スペンソニア', 'ナキューメラ'],
           'garrison': {'アルマムーン': [], 'ジョンリギ': [], 'ゴーメン': [policy.NAME], 'スペンソニア': ['ヴィーナス', 'ゼウス'] if companion else []},
           'chart_plan': {'request_id': 'x', 'orders': [
               {'step': 'A:x:J1', 'general': 'ココット', 'source': 'ジョンリギ', 'target': 'スペンソニア',
                'cards': [], 'after': None, 'note': 't', 'local_step': 'J1'}]}}
    assert not policy._plan_pending(mem)
    order = policy.next_order(mem)
    if companion:
        assert order['target'] == policy.chart.boss_castle(1) and order['general'] == policy.NAME
        assert policy._source(order, mem) == 'スペンソニア'
        assert not _plan_region(mem).get('source_override')
    else:
        assert order is None  # No hero fallback: wait for adequate companion.
        assert not _plan_region(mem).get('source_override')


def test_an_adjusted_boss_order_leaves_an_unowned_card_behind_but_the_base_boss_order_does_not():
    # g438 04:03: the plan's J1 (けっかい) wanted ミックミー that nobody owned and
    # card_select held for good. The base 1-B1 keeps its charted cards except
    # one the readable panel proved out of stock (g825, only then recorded).
    boss = policy.chart.boss_castle(1)
    plan_order = {'step': 'A:x:J1', 'general': 'ヴィーナス', 'source': 'スペンソニア', 'target': boss,
                  'cards': ('クースカン', 'ミックミー', 'ミックミー'), 'after': ('all_captured',), 'note': 't'}
    mem = {'chapter': 1, '_records': [], 'card_drop': {'A:x:J1': ['ミックミー', 'ミックミー']}}
    assert not policy._strict_boss_cards(plan_order, mem)
    assert policy._deploy_cards(plan_order, mem) == ['クースカン']
    base = next(o for o in policy.chart.orders(1) if o['target'] == boss)
    assert policy._strict_boss_cards(base, mem)
    assert policy._deploy_cards(base, {**mem, 'card_drop': {base['step']: ['クースカン']}}) == ['ノリウツール']
    assert policy._deploy_cards(base, {**mem, 'card_drop': {}}) == list(base['cards'])


def test_recall_picker_never_confirms_enemy_or_unread_flag(monkeypatch):
    mem = {'chapter': 1, '_records': [], 'recall': {'stage': 'dest'}}
    x, y = chart.castles(1)['キカンドン'];ox, oy = policy.WORLD_MAP_OFFSET[1]
    monkeypatch.setattr(policy, 'world_cursor', lambda frame, *_: (x / 8 + ox, y / 8 + oy))
    monkeypatch.setattr(policy, 'world_flags', lambda frame, chapter: {'キカンドン': 'enemy'})
    screen = Screen([], None, '', kind='world_map')
    assert policy.world_map_step(screen, mem, FRAME) == [policy.pad('right')]
    assert _flow(mem).get('recall')
    assert not decisions(mem, 'camp_recall')
    _flow(mem)['recall']['picker_observations'] = policy.RECALL_LIMIT - 1
    assert policy.world_map_step(screen, mem, FRAME) == [policy.pad('b')]
    assert not _flow(mem).get('recall')
    assert decisions(mem, 'camp_recall_aborted')


def test_chikujou_refused_home_tries_staffed_castle_without_false_payment(monkeypatch):
    from docich.hanjuku_screen import Screen as S
    mem = {'chapter': 1, '_records': [], 'captured': ['ジョンリギ'],
           'garrison': {'ジョンリギ': ['ココット'], 'ゴーメン': []}}
    sub = {'kind': 'chikujou', 'chosen': 'アルマムーン', 'gold_before': 96}
    labels = []
    def menu(screen, label):
        labels.append(label)
        return 'here' if label == 'ジョンリギ' else None
    monkeypatch.setattr(policy, 'menu_to', menu)
    frame = S(lines=[], hand=None, kind='text', header=None,
              text='アルマムーン5これいじょうのぞうちくはできませんぞ!!どのしろをぞうちくなさいますか?')
    assert policy._chikujou_step(frame, mem, sub) == [policy.pad('a')]
    assert labels == ['ジョンリギ']
    assert sub['rows_tried'] == ['アルマムーン']
    assert sub['chosen'] == 'ジョンリギ' and 'quoted_cost' not in sub
    assert not sub.get('upgraded') and not sub.get('declined')
    # The old dialogue may remain after A: never reject the new castle from it.
    for _ in range(5):
        assert policy._chikujou_step(frame, mem, sub) == []
    assert sub['rows_tried'] == ['アルマムーン']
    assert policy._chikujou_step(frame, mem, sub) == [policy.pad('b')]
    assert sub['declined']


def test_chikujou_refused_home_can_confirm_fresh_alternative(monkeypatch):
    from docich.hanjuku_screen import Screen as S
    mem = {'chapter': 1, '_records': [], 'captured': ['ジョンリギ'],
           'garrison': {'ジョンリギ': ['ココット']}}
    sub = {'kind': 'chikujou', 'chosen': 'アルマムーン', 'gold_before': 96}
    monkeypatch.setattr(policy, 'menu_to', lambda screen, label: 'here')
    refused = S(lines=[], hand=None, kind='text', header=None,
                text='これいじょうのぞうちくはできませんぞ!!どのしろをぞうちくなさいますか?')
    assert policy._chikujou_step(refused, mem, sub) == [policy.pad('a')]
    from test_hanjuku_multi_chikujou import line
    confirm = S(lines=[line(32, 199, '5Gかかりますが')], hand=None, kind='yes_no', header={'gold': 96},
                text='ジョンリギじょうですなうむッ!5Gかかりますがよろしいですかないかんッ!')
    assert policy._chikujou_step(confirm, mem, sub) == [policy.pad('a')]
    assert sub['quoted_cost'] == 5
    done = S(lines=[], hand=None, kind='text', header=None, text='ジョンリギじょうのレベルが2になりましたぞ')
    assert policy._chikujou_step(done, mem, sub) == [policy.pad('a')]
    assert sub['upgraded']
    assert policy._chikujou_step(refused, mem, sub) == [policy.pad('b')]


def test_chikujou_refusal_without_alternative_or_selection_exits(monkeypatch):
    from docich.hanjuku_screen import Screen as S
    monkeypatch.setattr(policy, 'menu_to', lambda screen, label: None)
    refused = S(lines=[], hand=None, kind='text', header=None,
                text='これいじょうのぞうちくはできませんぞ!!どのしろをぞうちくなさいますか?')
    for chosen in ('アルマムーン', None):
        mem = {'chapter': 1, '_records': [], 'garrison': {'ジョンリギ': []}}
        sub = {'kind': 'chikujou', 'chosen': chosen}
        assert policy._chikujou_step(refused, mem, sub) == [policy.pad('b')]
        assert sub['declined']



@pytest.mark.parametrize('flag_age,captured', [(50, False), (policy.WORLD_FLAG_TRUST + 1, True)])
def test_a_recent_world_map_enemy_flag_vetoes_a_roof_capture(flag_age, captured):
    # g684 2-8 15:12:45: roof reads said スペンソニア was ours while the world
    # map (Y) flew its enemy flag; all_captured sent the hero to the boss.
    home = CASTLES['アルマムーン']
    cam = (home[0] - 100, home[1] - 100)
    sp = CASTLES['スペンソニア']
    pair = [{'kind': 'enemy', 'target': (100, 100), 'clipped': False},
            {'kind': 'own', 'target': (sp[0] - cam[0], sp[1] - cam[1]), 'clipped': False}]
    mem = {'chapter': 1, 'captured': [], '_records': [], 'tick': 100}
    policy._apply_world_flags(mem, {'スペンソニア': 'enemy'})
    mem['tick'] = 100 + flag_age
    for _ in range(4):
        policy.observe_owners(mem, pair, cam)
    assert ('スペンソニア' in mem['captured']) is captured
    vetoes = decisions(mem, 'castle_owned_vetoed')
    assert (len(vetoes) == 1) is (not captured)


def test_an_unverified_target_walks_onto_the_enemy_roof_beside_the_marker(monkeypatch):
    # g1067 09:49-10:19: dead reckoning stopped the marker at x=232 with
    # Grin's roof 10 px left; the up/down nudges never fixed x and every
    # retake was cancelled twice instead of stepping left onto the roof.
    from docich.hanjuku.flows import map as flow_map
    from docich.hanjuku.os_layer import navigation
    roofs = [{'target': (222, 157), 'kind': 'enemy', 'clipped': False}]
    monkeypatch.setattr(flow_map, 'castle_roofs', lambda *_a, **_k: roofs)
    monkeypatch.setattr(navigation, 'castle_roofs', lambda *_a, **_k: roofs)
    monkeypatch.setattr(flow_map, '_measured_goal', lambda *_a: (223, 190))
    monkeypatch.setattr(flow_map, 'nav_step', lambda *_a, **_k: 'arrived')
    monkeypatch.setattr(flow_map, '_want_y_jump', lambda *_a: False)
    order = {'step': 'I:1', 'general': 'ソーピニヨン', 'source': 'アルマムーン', 'target': 'グリン',
             'cards': [], 'after': None, 'note': 't', 'purpose': 'retake'}
    mem = {'chapter': 3, 'orders': {'I:1': 'pending'}, 'picked': [], '_records': [], 'active': 'I:1',
           'launched_orders': {'I:1': order}, 'cursor': [223, 190], 'lost': ['グリン']}
    monkeypatch.setattr(flow_map, '_order', lambda _m: order)
    off = Screen(lines=[], hand=None, text='', kind='map_target', marker=(232, 161))
    actions = flow_map.target_step(off, mem, FRAME)
    assert [a['buttons'] for a in actions] == [['left', 'up'], ['left']]
    assert decisions(mem, 'target_roof_align') and not decisions(mem, 'target_not_under_marker')
    on = Screen(lines=[], hand=None, text='', kind='map_target', marker=(222, 157))
    monkeypatch.setattr(flow_map, 'departure_snapshot', lambda *_a: {'source': 'アルマムーン'})
    monkeypatch.setattr(flow_map, '_deploy_context',
                        lambda *_a, **_k: {'general': 'ソーピニヨン'})
    monkeypatch.setattr(flow_map, '_finish_order', lambda *_a, **_k: None)
    assert flow_map.target_step(on, mem, FRAME) == [policy.pad('a')]
    # The request is only a reservation until the journaled send plus the
    # closed picker prove the departure (docich#3193 A).
    trace = {'decision_id': 't', 'frame_sha256': 'e' * 64, 'planned_at': 1.0}
    _flow(mem)['departure_request']['request_trace'] = trace
    _journal(mem)['_departure_input'] = {'request_trace': trace, 'a_inputs': 1}
    flow_map.observe_sortie_transition(Screen(lines=[], hand=None, text='', kind='map'),
                                       mem, 'map_target')
    assert _sorties(mem)['I:1']['target'] == 'グリン'


def test_an_unverified_target_without_a_nearby_roof_still_cancels(monkeypatch):
    from docich.hanjuku.flows import map as flow_map
    from docich.hanjuku.os_layer import navigation
    roofs = [{'target': (100, 60), 'kind': 'enemy', 'clipped': False}]
    monkeypatch.setattr(flow_map, 'castle_roofs', lambda *_a, **_k: roofs)
    monkeypatch.setattr(navigation, 'castle_roofs', lambda *_a, **_k: roofs)
    monkeypatch.setattr(flow_map, '_measured_goal', lambda *_a: (223, 190))
    monkeypatch.setattr(flow_map, 'nav_step', lambda *_a, **_k: 'arrived')
    monkeypatch.setattr(flow_map, '_want_y_jump', lambda *_a: False)
    order = {'step': 'I:1', 'general': 'ソーピニヨン', 'source': 'アルマムーン', 'target': 'グリン',
             'cards': [], 'after': None, 'note': 't', 'purpose': 'retake'}
    mem = {'chapter': 3, 'orders': {'I:1': 'pending'}, 'picked': [], '_records': [], 'active': 'I:1',
           'launched_orders': {'I:1': order}, 'cursor': [223, 190], 'lost': ['グリン']}
    monkeypatch.setattr(flow_map, '_order', lambda _m: order)
    off = Screen(lines=[], hand=None, text='', kind='map_target', marker=(232, 200))
    assert flow_map.target_step(off, mem, FRAME) == []
    assert decisions(mem, 'target_not_under_marker') and not decisions(mem, 'target_roof_align')


def test_a_single_empty_read_does_not_make_a_staffed_castle_empty(monkeypatch):
    """g1163 2026-11-09 08:31:26: {} was recorded for アルマムーン (どうし+3 there)."""
    mem = {'chapter': 1, 'active': '1-C1', 'orders': {'1-C1': 'pending'}, '_records': []}
    order = policy._order(mem)
    frame = Screen(lines=[], hand=None, text='しゅつげきステータス', kind='general_list')
    monkeypatch.setattr(policy, '_present_generals', lambda _screen: [])
    policy._observe_garrison(frame, mem, order)
    assert not (_world(mem).get('garrison') or {}).get('アルマムーン')
    policy._observe_garrison(frame, mem, order)               # repeats: an empty castle
    assert _world(mem)['garrison']['アルマムーン'] == []
    # The game's own "no generals" line is evidence on its own.
    mem2 = {'chapter': 1, 'active': '1-C1', 'orders': {'1-C1': 'pending'}, '_records': []}
    policy._observe_garrison(Screen(lines=[], hand=None,
                                    text='しゅつげきしょうぐんはステータスおりません……',
                                    kind='general_list'), mem2, policy._order(mem2))
    assert _world(mem2)['garrison']['アルマムーン'] == []
    # A readable name replaces it at once and clears the empty streak.
    monkeypatch.setattr(policy, '_present_generals', lambda _screen: ['どうし'])
    policy._observe_garrison(Screen(lines=[], hand=None, text='しゅつげきどうしステータス',
                                    kind='general_list'), mem, order)
    assert _world(mem)['garrison']['アルマムーン'] == ['どうし']
    assert not mem.get('garrison_empty_streak', {}).get('アルマムーン')


def test_a_probe_order_note_does_not_read_as_a_general_named_shogun():
    """しょうぐん is the "pick the spare on the list" sentinel, not a general.

    The hero is どうし and never sorties; an order note that printed the
    sentinel read as if a しょうぐん were attacking (owner report 2026-11-09).
    """
    from docich.hanjuku.strategy import replan
    assert replan._general_label(replan.MOVE_ANY_GENERAL) == replan.GENERAL_LABEL
    assert replan._general_label('ゼウス') == 'ゼウス'
    assert replan._general_label(None) is None


def test_a_probe_order_names_a_readable_actor_not_shogun():
    """The broadcast shows an order's general verbatim (owner 2026-11-09).

    New plans carry 余剰将軍; the older しょうぐん token stays accepted on input
    so a stored plan or an older model answer still validates.
    """
    from docich import hanjuku_chart_adjust as ca
    from docich.hanjuku.strategy import replan
    assert replan.MOVE_ANY_GENERAL == ca.PROBE_GENERAL == '—'
    for legacy in ('しょうぐん', '余剰将軍', ''):
        assert ca._probe_actor(legacy) is True
    assert ca._probe_actor('ゼウス') is False


def test_a_map_that_plans_nothing_resumes_within_a_minute():
    # g1288 2026-11-20 04:24:18-04:26:57: a map with no planned input sat for
    # 101 frozen observations (~159 s) before the generic 100-observation
    # backstop pressed a key, so the month's first sortie lost the whole idle.
    # The map bound is the shorter one, and the fallback's key ends the streak.
    from docich.hanjuku_bot import (MAP_HOLD_KINDS, MAP_NO_INPUT_HOLD_MAX,
                                    NO_INPUT_HOLD_MAX, WORLD_MAP_NO_INPUT_CLOSE, pad)
    from docich import hanjuku_bot as bot, hanjuku_screen as screen
    from hanjuku_frame_read_cache import reuse_frame_reads
    from test_hanjuku_no_input_gate import hold
    frame = _world_map_frame({'アルマムーン': 'own'})
    with reuse_frame_reads(bot, screen):
        actions, state = hold(frame, MAP_NO_INPUT_HOLD_MAX + 1)
    assert state['screen_kind'] in MAP_HOLD_KINDS
    assert MAP_NO_INPUT_HOLD_MAX < NO_INPUT_HOLD_MAX
    # 全体マップは旗の点滅で生ダイジェストが毎観測変わり汎用streakが蓄積しない
    # ため、kind単位の無入力エピソードが WORLD_MAP_NO_INPUT_CLOSE でBを押す。
    # 1分の契約より早い脱出であり、以降はYと交互に閉じを試みる。
    assert not any(actions[:WORLD_MAP_NO_INPUT_CLOSE - 1])
    assert actions[WORLD_MAP_NO_INPUT_CLOSE - 1] == [pad('b')]
    assert actions[-1] in ([pad('b')], [pad('y')])
    assert state['no_input_streak'] == 0


from docich.hanjuku.strategy import replan


def test_ch10_juam_targets_only_the_measured_approaches():
    # Owner 2026-11-25: ジュアム is reachable only from ケントルム/カロナック
    # (the north-west cliffs stop every other march; アルマムーン→ジュアム
    # walked into the obstacles every month).
    mem = {'chapter': 10, 'tick': 100, 'picked': [], '_records': [],
           'world': {'garrison': {'アルマムーン': ['どうし', 'A', 'B'],
                                  'ケントルム': ['C', 'D'],
                                  'カロナック': ['E', 'F']}}}
    source, _ = replan._interim_source(
        mem, 'ジュアム', None, {'アルマムーン', 'ケントルム', 'カロナック'}, set())
    assert source in ('ケントルム', 'カロナック')


def test_ch10_boss_is_not_planned_from_juam():
    mem = {'chapter': 10, 'tick': 100, 'picked': [], '_records': [],
           'world': {'garrison': {'ジュアム': ['どうし', 'A', 'B']}}}
    assert replan._interim_source(mem, 'ボス', None, {'ジュアム'}, set()) is None


def test_ch10_chart_captures_juam_from_kentorum():
    order = next(o for o in chart.all_orders(10) if o.get('target') == 'ジュアム')
    assert order['source'] == 'ケントルム'
    assert order['after'] == ('captured', 'ケントルム')


def test_select_to_hero_voids_an_earlier_source_verification(monkeypatch):
    """g1546 2026-12-09 9話18-3: the しろ-list jump verified サヌト, a camp detour
    lost the position, SELECT put the cursor on the hero's イデ！ and A opened
    イデ！'s menu with the stale mark: its generals were sent off as サヌト's."""
    monkeypatch.setattr(policy, 'castle_roofs', lambda *_a, **_k: [])
    mem = {'chapter': 1, 'orders': {}, 'picked': [], '_records': [], 'cursor': [500, 500],
           'uncertain': True, 'nav_search': True, 'castle_verified': 'A:x:M1'}
    assert policy.nav_step(map_screen(120, 120), mem, FRAME,
                           CASTLES['アルマムーン']) == [policy.pad('select')]
    assert 'castle_verified' not in mem
    mem = {'chapter': 1, '_records': [], 'cursor': [500, 500], 'uncertain': True,
           'captured': ['スペンソニア'], 'garrison': {'スペンソニア': ['どうし', 'リーキ']},
           'castle_verified': 'A:x:M1'}
    policy.nav_step(map_screen(120, 120), mem, FRAME, CASTLES['ゴーメン'])
    assert policy.nav_step(map_screen(120, 120), mem, FRAME,
                           CASTLES['ゴーメン']) == [policy.pad('select')]
    assert 'castle_verified' not in mem


def test_a_missed_castle_menu_voids_the_source_verification(monkeypatch):
    """A lost position means the next castle menu may be another castle's."""
    monkeypatch.setattr(policy, 'MENU_OPEN_GRACE_READS', 1)  # fast-forward the bounded open wait
    mem = {'chapter': 1, 'variant': 'chart', 'active': '1-A1',
           'orders': {'1-A1': 'pending'}, 'picked': [],
           'cursor': list(CASTLES['アルマムーン']), 'castle_verified': '1-A1',
           'expect_menu': True, '_records': [], 'select_used': True}
    screen = Screen(lines=[], hand=None, text='', kind='map', cursor=(200, 160))
    # A verified named-row jump gets one settled-map retry; only the second
    # miss voids the position estimate.
    assert policy.map_step(screen, mem, FRAME) == [policy.pad('a')]
    assert decisions(mem, 'castle_menu_open_retry') and mem.get('castle_verified') == '1-A1'
    policy.map_step(screen, mem, FRAME)
    assert decisions(mem, 'localize') and 'castle_verified' not in mem


def test_a_roof_aligned_source_a_never_inherits_the_list_name_check(monkeypatch):
    """Only the しろ-list SELECT reads the castle name; an A by estimate re-checks it."""
    order = {'step': 'J3', 'general': 'どうし', 'source': 'スペンソニア', 'target': 'けっかい',
             'cards': [], 'after': None, 'note': 't'}
    mem = {'chapter': 1, 'orders': {}, 'picked': [], '_records': [], 'active': 'J3',
           'captured': list(set(chart.CASTLE_NAMES[1]) - {'アルマムーン', 'けっかい'}),
           'launched_orders': {'J3': order},
           'cursor': list(CASTLES['スペンソニア']), 'castle_verified': 'J3',
           'near_goal': {'step': 'J3', 'goal': 'スペンソニア', 'mode': 'map'}}
    roofs = [{'kind': 'own', 'target': (150, 110), 'clipped': False}]
    monkeypatch.setattr(policy, 'castle_roofs', lambda *_a, **_k: roofs)
    policy.map_step(map_screen(140, 120), mem, FRAME)
    assert policy.map_step(map_screen(149, 111), mem, FRAME) == [policy.pad('a')]
    assert 'castle_verified' not in mem
