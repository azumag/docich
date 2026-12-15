"""docich#6006: a source row that a full scroll never lists is not retried."""
from docich import hanjuku_chart_adjust as chart_adjust
from docich.hanjuku.flows import map as M
from docich.hanjuku.strategy import replan
from docich.hanjuku_screen import Screen

STEP = 'A:12345678:M26a4bb'
LOCAL_STEP = 'M26a4bb'


def _mem(scrolls):
    return {
        'tick': 100,
        'castle_jump': {'step': STEP, 'source': 'ボス', 'mode': 'source',
                        'scrolls': scrolls},
        'plan': {'active': STEP, 'orders': {}},
        '_records': [],
    }


def test_an_unlisted_source_abandons_the_order():
    mem = _mem(M.CASTLE_JUMP_SCROLL_LIMIT)
    screen = Screen([], None, '', kind='map')
    assert M._end_castle_jump(screen, mem, 'castle_missing') == []
    assert mem['plan']['orders'][STEP] == 'failed'
    assert mem['plan']['active'] is None
    assert mem['castle_jump_skip']['step'] == STEP
    assert mem['castle_unlisted_sources'] == {'ボス': 100}
    decisions = [r['decision'] for r in mem['_records']]
    assert 'castle_jump_unlisted' in decisions


def test_an_unlisted_source_failure_enters_the_retry_suppression_window():
    """docich#7021: direct retirement must not be re-armed on the next rebuild."""
    mem = _mem(M.CASTLE_JUMP_SCROLL_LIMIT)
    screen = Screen([], None, '', kind='map')
    assert M._end_castle_jump(screen, mem, 'castle_missing') == []
    assert mem['failed_local_step'] == {LOCAL_STEP: 100}

    rid = '12345678abcdef'
    assert chart_adjust.execution_step(rid, LOCAL_STEP) == STEP
    replan._release_stale_failures(
        mem, [{'step': LOCAL_STEP, 'target': 'アファニア'}], rid)

    assert mem['plan']['orders'][STEP] == 'failed'
    assert 'plan_step_rearmed' not in [r['decision'] for r in mem['_records']]


def test_an_unlisted_source_invalidates_the_plan_that_reuses_it():
    mem = _mem(M.CASTLE_JUMP_SCROLL_LIMIT)
    mem['plan']['chart_plan'] = {'orders': [
        {'step': STEP, 'source': 'ボス', 'target': '敵城', 'purpose': 'attack'},
        {'step': 'A:y', 'source': 'ボス', 'target': '敵城2', 'purpose': 'attack'},
        {'step': 'A:z', 'source': '別城', 'target': '敵城', 'purpose': 'attack'},
    ]}
    mem['chart_plan_tick'] = 90
    screen = Screen([], None, '', kind='map')
    assert M._end_castle_jump(screen, mem, 'castle_missing') == []
    assert mem['plan']['chart_plan'] is None
    assert 'chart_plan_tick' not in mem
    invalidated = [r for r in mem['_records'] if r['decision'] == 'chart_plan_invalidated']
    assert len(invalidated) == 1
    assert invalidated[0]['observed_metric']['source'] == 'ボス'
    assert invalidated[0]['observed_metric']['affected_count'] == 2


def test_a_short_scroll_keeps_the_order():
    mem = _mem(1)
    screen = Screen([], None, '', kind='map')
    assert M._end_castle_jump(screen, mem, 'castle_missing') == []
    assert mem['plan']['orders'] == {}
    assert mem['plan']['active'] == STEP
    assert 'castle_jump_unlisted' not in [r['decision'] for r in mem['_records']]


def test_another_failure_reason_does_not_abandon():
    mem = _mem(M.CASTLE_JUMP_SCROLL_LIMIT)
    screen = Screen([], None, '', kind='map')
    assert M._end_castle_jump(screen, mem, 'list_unreadable') == []
    assert mem['plan']['orders'] == {}
