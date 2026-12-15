"""docich#4681: a starving army must not attack.

ch2 famine 2026-11-19: soldiers 2, gold 0, three early sorties and then only
アルマムーン plus one castle. An attack spends the army that keeps castles.
"""
from docich.hanjuku.strategy import replan


def test_a_thin_army_is_below_the_floor():
    assert replan._army_below_floor({'soldiers_seen': 2})
    assert replan._army_below_floor({'soldiers_seen': replan.ARMY_FLOOR - 1})


def test_a_healthy_army_or_an_unread_count_is_not():
    assert not replan._army_below_floor({'soldiers_seen': replan.ARMY_FLOOR})
    assert not replan._army_below_floor({'soldiers_seen': 124})
    assert not replan._army_below_floor({})


def test_opening_chapters_keep_attacking_above_the_lower_floor():
    for chapter in (1, 2):
        assert not replan._army_below_floor({'chapter': chapter, 'soldiers_seen': 15})
        assert replan._army_below_floor({'chapter': chapter, 'soldiers_seen': 10})
        assert replan.army_floor({'chapter': chapter}) == replan.EARLY_ARMY_FLOOR


def test_chapter_three_keeps_the_original_floor():
    assert replan._army_below_floor({'chapter': 3, 'soldiers_seen': 15})
    assert not replan._army_below_floor({'chapter': 3, 'soldiers_seen': 20})
    assert replan.army_floor({'chapter': 3}) == replan.ARMY_FLOOR
