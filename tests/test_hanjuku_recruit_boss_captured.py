"""g1639 2026-12-15 第12話: a won attack at ボス must not stop recruitment.

ジェラート won a battle at ボス while the boss was still alive, so ボス went
into ``captured``. ``_recruit_target`` required every owned castle to be a
field castle (the boss castle excluded), returned None, and every month
logged recruit_roster_unknown while the roster fell from 32 to 10 with
9929G in hand (income 1600, wages 67).
"""
from test_hanjuku_recruit_roster import NAMES, memory

from docich import hanjuku_policy as p
from docich.hanjuku.os_layer.roster import MAX_GENERALS

CH12_FIELD = ['ブラックランド', 'ディランダ', 'アトランテ', 'ラグナグ',
              'ワフェルダ', 'ユーフォニア', 'ヘリオポリス']


def ch12_mem(captured):
    mem = memory(NAMES[:10], complete=True, castles=1)
    mem['chapter'] = 12
    mem['recruit_roster']['chapter'] = 12
    mem['captured'] = list(captured)
    mem['castle_income'] = {}
    mem['gold'] = 9929
    mem['country_income'] = {'income': 1600}
    mem['country_wages'] = {'wages': 67}
    return mem


def _decisions(mem):
    return [r.get('decision') for r in mem.get('_records') or [] if isinstance(r, dict)]


def test_boss_in_captured_keeps_the_recruit_target():
    with_boss = ch12_mem([*CH12_FIELD, 'ボス'])
    without_boss = ch12_mem(CH12_FIELD)
    assert p._recruit_target(without_boss) == MAX_GENERALS
    assert p._recruit_target(with_boss) == MAX_GENERALS


def test_boss_in_captured_still_recruits_a_short_roster():
    mem = ch12_mem([*CH12_FIELD, 'ボス'])
    shortage = p._recruit_shortage(mem)
    assert shortage is not None
    assert shortage['count_lower_bound'] == 10
    assert shortage['target'] == MAX_GENERALS
    assert p._stop_unneeded_recruit(mem, {'key': mem['month']}) is False
    assert 'recruit_roster_unknown' not in _decisions(mem)


def test_a_castle_from_another_chapter_still_makes_the_target_unknown():
    # The subset guard stays: only the boss castle is dropped.
    mem = ch12_mem([*CH12_FIELD, 'キカンドン'])
    assert p._recruit_target(mem) is None
