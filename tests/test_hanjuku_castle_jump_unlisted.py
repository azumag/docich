"""docich#6006: a source row that a full scroll never lists is not retried."""
from docich.hanjuku.flows import map as M
from docich.hanjuku_screen import Screen


def _mem(scrolls):
    return {
        'tick': 100,
        'castle_jump': {'step': 'A:x', 'source': 'いちじょうだに', 'mode': 'source',
                        'scrolls': scrolls},
        'plan': {'active': 'A:x', 'orders': {}},
        '_records': [],
    }


def test_an_unlisted_source_abandons_the_order():
    mem = _mem(M.CASTLE_JUMP_SCROLL_LIMIT)
    screen = Screen([], None, '', kind='map')
    assert M._end_castle_jump(screen, mem, 'castle_missing') == []
    assert mem['plan']['orders']['A:x'] == 'failed'
    assert mem['plan']['active'] is None
    assert mem['castle_jump_skip']['step'] == 'A:x'
    decisions = [r['decision'] for r in mem['_records']]
    assert 'castle_jump_unlisted' in decisions


def test_a_short_scroll_keeps_the_order():
    mem = _mem(1)
    screen = Screen([], None, '', kind='map')
    assert M._end_castle_jump(screen, mem, 'castle_missing') == []
    assert mem['plan']['orders'] == {}
    assert mem['plan']['active'] == 'A:x'
    assert 'castle_jump_unlisted' not in [r['decision'] for r in mem['_records']]


def test_another_failure_reason_does_not_abandon():
    mem = _mem(M.CASTLE_JUMP_SCROLL_LIMIT)
    screen = Screen([], None, '', kind='map')
    assert M._end_castle_jump(screen, mem, 'list_unreadable') == []
    assert mem['plan']['orders'] == {}
