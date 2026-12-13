"""Normal sorties use the shared strongest-first ordering.

The ordering is not raw HP alone: a usable egg outranks HP x combat, then the
shared key compares HP x combat, HP, combat and finally the SFC general id.
"""
from docich import hanjuku_chart as chart
from docich.hanjuku.strategy import replan as p
from docich.hanjuku.state.regions import world as _world


def statuses(mem, rows):
    mem['general_statuses'] = {'statuses': {g: {'max_hp': hp} for g, hp in rows.items()}}
    return mem


def test_usable_eggs_order_before_raw_hp_then_strongest_inside_each_group():
    mem = statuses({}, {'ポセイドン': 85, 'ビシソワーズ': 27, 'セミヨン': 36})
    assert p._strongest_first(mem, ['ビシソワーズ', 'セミヨン', 'ポセイドン']) == [
        'セミヨン', 'ビシソワーズ', 'ポセイドン']
    # Unknown names remain deterministic in roster order after known generals.
    assert p._strongest_first({'general_statuses': None}, ['b', 'a']) == ['b', 'a']


def memory():
    chapter = 1
    home = chart.home_castle(chapter)
    mem = {'chapter': chapter, 'month': '4-2', 'tick': 17900, '_records': [],
           'captured': [home], 'lost': [],
           'garrison': {home: ['ビシソワーズ', 'ポセイドン', 'ミルフィーユ']},
           'house_eggs': {}}
    return statuses(mem, {'ビシソワーズ': 27, 'ポセイドン': 85})


def test_the_interim_attack_sends_the_strongest_usable_egg_spare():
    mem = memory()
    home = chart.home_castle(1)
    source, general = p._interim_source(mem, 'キカンドン', None, p._owned(mem), set())
    assert source == home
    assert general == 'ビシソワーズ'


def test_the_choice_may_leave_the_hero_alone():
    mem = memory()
    _world(mem)['garrison'][chart.home_castle(1)] = ['どうし', 'ビシソワーズ', 'ポセイドン']
    # Owner 2026-11-17: the hero alone satisfies the guard. Under the shared
    # strong-first key the usable-egg spare precedes the stronger eggless one.
    source, general = p._interim_source(mem, 'キカンドン', None, p._owned(mem), set())
    assert (source, general) == (chart.home_castle(1), 'ビシソワーズ')
    _world(mem)['garrison'][chart.home_castle(1)].append('ミルフィーユ')
    source, general = p._interim_source(mem, 'キカンドン', None, p._owned(mem), set())
    assert general == 'ビシソワーズ'


def test_current_hp_feeds_strength_and_zero_hp_goes_last():
    mem = {'general_statuses': {'statuses': {
        'アルテミス': {'hp': 1, 'max_hp': 49},
        'リーキ': {'hp': 10, 'max_hp': 30},
        'ポセイドン': {'hp': 40, 'max_hp': 85},
        'ゼウス': {'hp': 0, 'max_hp': 99}}}}
    assert p._strongest_first(mem, ['アルテミス', 'ゼウス', 'リーキ', 'ポセイドン']) == [
        'リーキ', 'アルテミス', 'ポセイドン', 'ゼウス']
