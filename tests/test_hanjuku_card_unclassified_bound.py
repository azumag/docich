"""docich#5981: an uncalibrated card flow must not idle for the rest of the month."""
from docich.hanjuku.flows import battle_menus as B


def test_the_idle_bound_is_counted_and_fires_once():
    flow = {}
    for _ in range(B.CARD_UNCLASSIFIED_LIMIT - 1):
        assert B._card_unclassified_stalled(flow) is False
    assert flow['unclassified_ticks'] == B.CARD_UNCLASSIFIED_LIMIT - 1
    assert B._card_unclassified_stalled(flow) is True
    assert B._card_unclassified_stalled(flow) is True


def test_the_bound_is_bounded_and_keeps_the_counter():
    flow = {'unclassified_ticks': B.CARD_UNCLASSIFIED_LIMIT}
    assert B._card_unclassified_stalled(flow) is True
    assert flow['unclassified_ticks'] == B.CARD_UNCLASSIFIED_LIMIT + 1
