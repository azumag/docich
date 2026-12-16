"""A base boss card the readable panel proves out of stock is left behind."""
import pytest

from docich import hanjuku_policy as policy
from docich.hanjuku.flows.deploy import _card_proven_absent, _card_scroll_frames
from docich.hanjuku.strategy.kit import _deploy_cards
from test_hanjuku_sortie_evidence import actor_panel, measured_card_select, menu
from docich.hanjuku.state.regions import plan as _plan_region

# g825 2-9 (2026-10-17 09:3x): 1-B1 wanted クースカン(13) after ノリウツール was
# picked; the panel showed these rows and the strict boss kit held for good.
G825 = ('ブラッキー', 'フットバース', 'ノリウツール', 'バルムンク')


def memory(picked=('ノリウツール',)):
    return {'rare_scan_month': 'chapter-1:unknown', 'chapter': 1, 'active': '1-B1',
            'captured': list(set(policy.chart.CASTLE_NAMES[1]) - {'アルマムーン', 'けっかい'}),
            'variant': 'chart', 'orders': {'1-B1': 'pending'}, 'picked': list(picked),
            'sortie_general': {'1-B1': 'アンディーブ'}}


def panel(names=G825, stocks=None, remaining='2', selected=3, **arrows):
    screen = measured_card_select(names, stocks=stocks or [1] * len(names),
                                  remaining=remaining, selected=selected,
                                  more_above=arrows.get('more_above'),
                                  more_below=arrows.get('more_below'))
    return actor_panel(screen, 'アンディーブ')


def test_g825_missing_boss_card_is_dropped_and_the_sortie_continues():
    mem = memory()
    for _ in range(policy.CARD_MISS_LIMIT - 1):
        assert policy.deploy_step(panel(), mem) == []  # bounded readings, no scroll
    assert not mem.get('card_scroll')
    assert policy.deploy_step(panel(), mem) == []
    assert mem['card_drop'] == {'1-B1': ['クースカン']}
    dropped = mem['_records'][-1]
    assert dropped['decision'] == 'card_dropped' and dropped['card'] == 'クースカン'
    assert _deploy_cards({'step': '1-B1', 'target': 'けっかい', 'general': 'どうし',
                          'cards': ('クースカン', 'ノリウツール')}, mem) == ['ノリウツール', 'バルムンク']
    assert policy.deploy_step(panel(), mem) == [policy.pad('a')]
    # クースカンを落とした残り枠は次の観測で埋まる。
    assert mem['strong_card_kit']['1-B1'] == ['バルムンク', 'フットバース']
    assert mem['picked'] == ['ノリウツール', 'バルムンク']
    assert policy.deploy_step(panel(), mem) == [policy.pad('up')]
    assert _plan_region(mem)['orders']['1-B1'] == 'pending' and _plan_region(mem)['active'] == '1-B1'


def test_exhausted_scroll_budget_from_the_live_stall_also_drops():
    mem = memory()
    mem['card_scroll'] = {'1-B1': policy.CARD_SCROLL_LIMIT}
    for _ in range(policy.CARD_MISS_LIMIT):
        policy.deploy_step(panel(), mem)
    assert mem['card_drop'] == {'1-B1': ['クースカン']}


@pytest.mark.parametrize('names,stocks,remaining,expected,arrows', [
    (G825, None, '2', True, {}),                                          # 11 < 13 < 16
    (('ブラッキー', 'ノリウツール'), None, '2', True,
     {'more_above': False, 'more_below': False}),                         # whole short list
    (('ブラッキー', 'ノリウツール', 'クースカン'), [1, 1, 0], '2', True, {}),   # shown at zero
    (('イッテツーン', 'ブラッキー', 'フットバース', 'ノリウツール'), None, '2', False, {}),  # may be below
    (('クースカン', 'ノリウツール'), None, '2', False, {}),                  # in stock
    (G825, None, '0', False, {}),                                         # no carry slot left
    (('ノリウツール', 'ブラッキー', 'フットバース', 'バルムンク'), None, '2', False, {}),   # not ID order
])
def test_absence_needs_a_readable_id_ordered_proof(names, stocks, remaining, expected, arrows):
    inventory = policy._measured_card_select(panel(names, stocks, remaining, selected=0, **arrows))
    assert _card_proven_absent('クースカン', inventory) is expected


def test_card_that_may_be_scrolled_off_is_dropped_without_cancelling_the_boss_kit():
    """Owner 2026-11-02 (切り札不足でも延期しない): a strict card that cannot
    be selected is left behind — the assault keeps running, never cancelled."""
    mem = memory()
    names = ('イッテツーン', 'ブラッキー', 'フットバース', 'ノリウツール')
    mem['card_scroll'] = {'1-B1': policy.CARD_SCROLL_LIMIT}
    for _ in range(policy.CARD_MISS_LIMIT + 2):
        actions = policy.deploy_step(panel(names), mem)
        assert actions in ([], [policy.pad('up')], [policy.pad('b')])
    assert mem.get('card_drop', {}).get('1-B1')
    assert _plan_region(mem)['active'] == '1-B1' and _plan_region(mem)['orders']['1-B1'] == 'pending'
    assert not mem.get('boss_stock_cancelled')


def test_unreadable_boss_panel_cancels_without_dropping_any_card():
    mem = memory()
    _plan_region(mem)['sortie_general']['1-B1'] = 'ゼウス'  # the actor menu() draws
    screen = menu('card_select', ['クースカン1'], True)
    for _ in range(policy.CARD_UNREADABLE_LIMIT - 1):
        assert policy.deploy_step(screen, mem) == []
    assert policy.deploy_step(screen, mem) == [policy.pad('b'), policy.pad('b')]
    assert not mem.get('card_drop') and _plan_region(mem)['orders']['1-B1'] == 'pending'


def test_top_boundary_requires_two_delivered_ups_and_unchanged_panel():
    mem = memory()
    mem['_run_identity'] = {'game': 'hanjuku-hero', 'runtime_id': 'synthetic',
                            'generation': 1, 'lease_id': 'synthetic-lease'}
    screen = panel(('ゼンマイン', 'バルムンク', 'ミックミー', 'グルミー'), selected=0)
    assert policy.deploy_step(screen, mem) == [policy.pad('up')]
    state = mem['card_upper_boundary']
    trace = {'decision_id': 'synthetic-1'}
    state['request_trace'] = trace
    mem['_card_scroll_input'] = {'request_trace': trace, 'up_inputs': 1}
    assert policy.deploy_step(screen, mem) == [policy.pad('up')]
    assert state['confirmed'] == 1 and not mem.get('card_drop')
    trace = {'decision_id': 'synthetic-2'}
    state['request_trace'] = trace
    mem['_card_scroll_input'] = {'request_trace': trace, 'up_inputs': 1}
    for _ in range(policy.CARD_MISS_LIMIT):
        assert policy.deploy_step(screen, mem) == []
    assert mem['card_drop'] == {'1-B1': ['クースカン']}


def test_top_boundary_probe_stays_one_up_when_stock_would_batch_the_jump():
    mem = memory()
    mem['_run_identity'] = {'game': 'hanjuku-hero', 'runtime_id': 'synthetic',
                            'generation': 1, 'lease_id': 'synthetic-lease'}
    mem['card_stock'] = {'クースカン': 1, 'ブンシーン': 1}
    screen = panel(('ゼンマイン', 'バルムンク', 'ミックミー', 'グルミー'), selected=0)
    inventory = policy._measured_card_select(screen)
    assert inventory is not None
    assert _card_scroll_frames(mem, 'クースカン', inventory) == 2
    assert policy.deploy_step(screen, mem) == [policy.pad('up')]


def test_an_unselectable_required_card_is_dropped_not_cancelled():
    """Owner 2026-11-02 (切り札不足でも延期しない): a strict card that stays
    unselectable is left behind — the assault continues, never cancelled."""
    mem = memory()
    mem['_run_identity'] = {'game': 'hanjuku-hero', 'runtime_id': 'synthetic',
                            'generation': 1, 'lease_id': 'synthetic-lease'}
    screen = panel(('ゼンマイン', 'バルムンク', 'ミックミー', 'グルミー'), selected=0)
    for _ in range(policy.CARD_SCROLL_LIMIT + policy.CARD_UNREADABLE_LIMIT):
        policy.deploy_step(screen, mem)
    assert mem.get('card_drop', {}).get('1-B1')
    assert _plan_region(mem)['active'] == '1-B1' and not mem.get('boss_stock_cancelled')
