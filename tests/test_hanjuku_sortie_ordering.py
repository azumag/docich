"""Shared strongest/weakest sortie ordering and boss companion eligibility."""
from docich import hanjuku_chart as chart
from docich.hanjuku.os_layer.world import NAME
from docich.hanjuku.strategy.orders import _order_hero_alternatives, _sortie_ordered
from docich.hanjuku_reference import general_id, general_sortie_key


def mem_for(chapter=2):
    return {'chapter': chapter, 'tick': 100, 'house_eggs': {},
            'egg_types': {}, 'egg_uses': {},
            'general_statuses': {'statuses': {}}}


def boss_order(chapter=2):
    return next(o for o in chart.orders(chapter)
                if o['target'] == chart.boss_castle(chapter))


def normal_order(chapter=2):
    return next(o for o in chart.orders(chapter)
                if not chart.is_boss_castle(o['target'])
                and o['target'] not in chart.boss_sites(chapter))


def test_general_id_uses_sfc_table_order_and_hero_alias():
    assert general_id('しゅじんこう') == 0
    assert general_id(NAME) == 0
    assert general_id('キャラウェイ') == 1
    assert general_id('ゼウス') == 127
    assert general_id('未登録') is None


def test_normal_sortie_orders_usable_eggs_before_strength_then_weakest_group():
    mem = mem_for()
    names = ['ポセイドン', 'キャラウェイ', 'クミン', 'ゼウス']
    # クミン/ゼウス have usable static eggs; ポセイドン/キャラウェイ do not.
    # Egg usability outranks raw HP x combat inside the normal strong-first key.
    assert _order_hero_alternatives(normal_order(), mem, names) == [
        'ゼウス', 'クミン', 'ポセイドン', 'キャラウェイ']


def test_boss_sortie_orders_eggless_strength_before_egg_carrying_weakness():
    mem = mem_for()
    names = ['クミン', 'ゼウス', 'ポセイドン']
    # ポセイドン is much stronger but eggless, so the boss weak-first key sends
    # him before weaker egg carriers; within egg carriers the weaker クミン leads.
    assert _order_hero_alternatives(boss_order(), mem, names) == [
        'ポセイドン', 'クミン', 'ゼウス']


def test_exact_tie_uses_general_id_descending_normally_and_ascending_for_boss():
    names = ['シェーブル', 'ランプータン']  # both 27 HP / combat 4 / egg holder
    strong = sorted(names, key=lambda n: general_sortie_key(n, weakest_first=False))
    weak = sorted(names, key=lambda n: general_sortie_key(n, weakest_first=True))
    assert strong == ['ランプータン', 'シェーブル']  # ids 67, 20
    assert weak == ['シェーブル', 'ランプータン']


def test_measured_zero_hp_goes_last_even_in_boss_weak_first_order():
    mem = mem_for()
    mem['general_statuses']['statuses']['ポセイドン'] = {'hp': 0, 'max_hp': 85}
    assert _sortie_ordered(mem, ['ポセイドン', 'キャラウェイ'], weakest_first=True) == [
        'キャラウェイ', 'ポセイドン']


def test_boss_guard_allows_eggless_and_ranks_it_before_egg_holder():
    mem = mem_for()
    result = _order_hero_alternatives(boss_order(), mem, [NAME, 'クミン', 'キャラウェイ'])
    assert result[0] == 'キャラウェイ'
    assert NAME not in result


def test_boss_guard_allows_broken_egg_as_has_egg_false():
    mem = mem_for()
    mem['house_eggs'] = {'ゼウス': {'broken': True}}
    result = _order_hero_alternatives(boss_order(), mem, [NAME, 'クミン', 'ゼウス'])
    assert 'ゼウス' in result
    assert result[0] == 'ゼウス'  # broken egg is evaluated as no usable egg
    assert NAME not in result


def test_boss_guard_excludes_only_zero_remaining_uses():
    mem = mem_for()
    mem['house_eggs'] = {'ゼウス': {'uses': 0}}
    result = _order_hero_alternatives(boss_order(), mem, [NAME, 'クミン', 'ゼウス'])
    assert 'ゼウス' not in result
    assert result == ['クミン']


def test_boss_guard_does_not_exclude_low_hp_or_the_old_injury_concept():
    mem = mem_for()
    mem['house_eggs'] = {'ゼウス': {'hp': 25, 'max_hp': 85}}  # about 30 percent
    result = _order_hero_alternatives(boss_order(), mem, [NAME, 'クミン', 'ゼウス'])
    assert 'ゼウス' in result
    assert NAME not in result
