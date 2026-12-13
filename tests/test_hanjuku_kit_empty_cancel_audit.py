"""owner 2026-11-29 (#5856): 空携行を避けるための取消は「出撃失敗」ではない。"""
from docich.hanjuku import month_audit as audit


def _record(**over):
    base = {'decision': 'order_failed', 'chart_step': 'A:x:M1',
            'deviation_reason': 'carried_kit_empty', 'reason': '携行札なしの出撃を避ける'}
    base.update(over)
    return base


def test_a_kit_empty_cancel_is_not_a_sortie_failure():
    assert audit._sortie_event(_record()) is None


def test_another_order_failure_still_counts():
    other = _record(deviation_reason='carried_kit_unreadable')
    event = audit._sortie_event(other)
    assert event is not None
    assert event['kind'] == 'sortie_failed'
