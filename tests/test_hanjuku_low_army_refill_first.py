"""Twenty or fewer measured soldiers are refilled before eggs, recruits and cards."""
from copy import deepcopy
import json

import pytest

from docich import hanjuku_policy as p
from docich.hanjuku.flows import month as monthly
from docich.hanjuku.strategy import economy
from docich.hanjuku_font import TextLine
from test_hanjuku_army_count_check import memory as army_memory, observe_count, screen
from test_hanjuku_soldier_receipts import quantity
from docich.hanjuku.state.regions import flow as _flow


def memory(count=16, gold=120):
    # Owner report (#2366): 16 soldiers, yet recruits and building came first.
    # The saved plan holds an egg recovery, a hiring fee and chart cards and
    # leaves the troops nothing, as the egg-first rule did.
    mem = army_memory(gold)
    mem['chapter'] = 3  # these regression cases pin the chapter-3+ 50/20 contract
    mem.update(soldiers_seen=count, soldiers_seen_key='1-8', egg_uses={'ココット': 0})
    mem['soldiers_seen_scope'] = deepcopy(economy._soldier_count_scope(mem, screen(gold).header))
    mem['shop'].update(items=[['ブラッキー', 10]], merchant_done=False,
                       soldiers=0, soldiers_target=0, soldiers_done=True,
                       egg='pending', egg_priority=True, egg_cost=50, reserve=50,
                       recruit='check', recruit_priority=True, recruit_reserve=42)
    return mem


def editor(value, gold=120):
    s = quantity(gold)
    tens, ones = divmod(value, 10)
    s.lines = [TextLine(199, tuple((24 + i * 8, ch) for i, ch in enumerate('かわりますぞ'))
                        + ((216, str(tens)), (224, str(ones))))]
    return s


def test_sixteen_soldiers_open_the_refill_before_cards_egg_and_recruit():
    mem = memory()
    # The cursor rests on the merchant; the refill is reached first instead.
    assert p.month_step(screen(120, on='しょうにん'), mem) == [p.pad('down')]
    shop = mem['shop']
    assert economy.low_army_first(shop)
    assert shop['soldiers'] == 34 and shop['soldiers_done'] is False  # 16 -> 50
    assert shop['merchant_done'] is False and shop['items'] == [['ブラッキー', 10]]
    assert shop['egg'] == 'pending' and shop['reserve'] == 50  # waits, not skipped
    assert shop['recruit'] == 'deferred_army' and shop['recruit_reserve'] == 0
    assert not shop['recruit_priority']
    assert p.month_step(screen(120, on='へいしほじゅう'), mem) == [p.pad('a')]
    assert not shop.get('soldier_receipt') and not _flow(mem).get('month_sub')
    record = next(r for r in mem['_records'] if r['decision'] == 'low_army_refill_plan')
    assert record['observed_metric']['soldiers'] == 16
    assert record['observed_metric']['refill'] == 34
    assert '修理費だけを残した資金' in record['reason']
    assert '賃金予備' not in record['reason']
    assert record['observed_metric']['cards_after'] == ['ブラッキー']


@pytest.mark.parametrize('label', ['たまごのかいふく', 'しょうぐんぼしゅう'])
def test_egg_and_recruit_menus_are_not_opened_ahead_of_the_refill(label):
    mem = memory()
    assert p.month_step(screen(120, on=label), mem) != [p.pad('a')]
    assert not _flow(mem).get('month_sub')
    assert mem['shop']['egg'] == 'pending' and mem['shop']['recruit'] == 'deferred_army'


@pytest.mark.parametrize('count,first', [(0, True), (20, True), (21, False), (49, False)])
def test_threshold_is_twenty_soldiers(count, first):
    mem = memory(count)
    actions = p.month_step(screen(120, on='しょうにん'), mem)
    assert economy.low_army_first(mem['shop']) is first
    if first:
        assert actions == [p.pad('down')]
        assert mem['shop']['soldiers'] == 50 - count
    else:
        # 21+ soldiers need no low-army refill; the pending egg recovery is a
        # necessary payment and therefore still precedes the merchant/cards.
        assert actions == [p.pad('down')]
        assert mem['shop']['soldiers_done'] is True
        assert mem['shop']['egg'] == 'pending'


@pytest.mark.parametrize('gold,repair,expected', [(120, 0, 34), (70, 20, 34), (60, 0, 34),
                                                  (50, 20, 30), (30, 0, 30)])
def test_only_house_repair_stays_in_hand_no_wage_hold(gold, repair, expected):
    mem = memory(gold=gold)
    shop = mem['shop']
    shop['hero_repair_reserve'] = repair
    economy._low_army_refill(mem, shop, screen(gold).header)
    if expected:
        assert economy.low_army_first(shop)
        assert shop['soldiers'] == expected and shop['soldiers_done'] is False
        assert gold - shop['soldiers'] >= repair
    else:
        # Nothing beyond wages/repair: the existing plan stays, nothing is held back.
        assert not economy.low_army_first(shop)
        assert shop['soldiers'] == 0 and shop['soldiers_done'] is True
    assert shop['hero_repair_reserve'] == repair and shop['reserve'] == 50


def test_editor_pays_the_full_low_army_refill_despite_rearmed_egg_hold_and_cards():
    mem = memory(gold=70)
    mem['shop']['hero_repair_reserve'] = 20
    assert p.month_step(screen(70, on='へいしほじゅう'), mem) == [p.pad('a')]
    assert mem['shop']['soldiers'] == 34  # 70G - 20G repair, capped 16 -> 50
    mem = json.loads(json.dumps(mem))  # hotloaded between the menu and the editor
    assert economy.low_army_first(mem['shop'])
    assert p.quantity_step(editor(34, 70), mem, soldiers=True) == [p.pad('a')]
    receipt = mem['shop']['soldier_receipt']
    assert receipt['qty'] == 34 and receipt['status'] == 'pending'
    assert receipt['soldiers_before'] == 16
    assert mem['shop']['reserve'] == 50  # the egg hold is kept for afterwards


def test_paid_refill_hands_the_menu_back_to_egg_before_cards():
    mem = memory()
    p.month_step(screen(120, on='へいしほじゅう'), mem)
    assert p.quantity_step(editor(34), mem, soldiers=True) == [p.pad('a')]
    for _ in range(2):
        p.observe_events(screen(86), mem)
    assert mem['shop']['soldier_receipt']['status'] == 'paid'
    assert mem['soldiers_seen'] == 50
    # Settled: the egg recovery (a necessary payment) comes before the merchant.
    assert p.month_step(screen(86, on='しょうにん'), mem) == [p.pad('down')]
    assert not mem.get('month_merchant_confirm')
    assert not economy.low_army_first(mem['shop'])
    assert mem['shop']['reserve'] == 50 and mem['shop']['egg'] == 'pending'
    assert sum(r['decision'] == 'soldier_refill_receipt' for r in mem['_records']) == 1


def test_partial_refill_does_not_rearm_once_its_receipt_exists():
    mem = memory(gold=60)
    p.month_step(screen(60, on='へいしほじゅう'), mem)
    assert p.quantity_step(editor(34, 60), mem, soldiers=True) == [p.pad('a')]
    for _ in range(2):
        p.observe_events(screen(26), mem)
    assert mem['soldiers_seen'] == 50
    shop = mem['shop']
    for _ in range(3):
        economy._low_army_refill(mem, shop, screen(30).header)
    assert not economy.low_army_first(shop) and shop['soldiers_done'] is True
    assert shop['soldier_receipt']['status'] == 'paid'


@pytest.mark.parametrize('block', ['pending', 'paid', 'unverified', 'ritual', 'recruit_opened',
                                   'recruit_unverified', 'failed_check'])
def test_live_unverified_or_exhausted_transactions_are_not_rewritten(block):
    mem = memory()
    shop = mem['shop']
    if block in ('pending', 'paid', 'unverified'):
        shop['soldier_receipt'] = {'status': block}
    elif block == 'ritual':
        _flow(mem)['month_sub'] = {'kind': 'egg', 'stage': 'recovering'}
    elif block.startswith('recruit_'):
        shop['recruit'] = block.removeprefix('recruit_')
    elif block == 'failed_check':
        _flow(mem)['army_count_check'] = {'scope': deepcopy(mem['soldiers_seen_scope']), 'stage': 'unverified'}
    before = deepcopy(shop)
    economy._low_army_refill(mem, shop, screen(120).header)
    assert shop == before


@pytest.mark.parametrize('change', ['unread', 'month', 'chapter', 'lease'])
def test_unread_or_old_count_keeps_the_old_order(change):
    mem = memory()
    if change == 'unread':
        mem.pop('soldiers_seen_key')
    elif change == 'month':
        mem['soldiers_seen_key'] = '1-7'
    elif change == 'chapter':
        mem['soldiers_seen_scope'][1] = 1
    else:
        mem['soldiers_seen_scope'][0]['lease_id'] = 'foreign'
    before = deepcopy(mem['shop'])
    economy._low_army_refill(mem, mem['shop'], screen(120).header)
    assert mem['shop'] == before
    assert not economy.low_army_first(mem['shop'])


@pytest.mark.parametrize('value', [None, True, {}, {'version': True, 'active': True},
                                   {'version': 2, 'active': True}])
def test_corrupt_saved_state_is_not_priority(value):
    shop = {economy.LOW_ARMY_KEY: value}
    assert not economy.low_army_first(shop)


def test_stale_priority_is_withdrawn_on_the_next_month_observation():
    mem = memory()
    p.month_step(screen(120, on='へいしほじゅう'), mem)
    assert economy.low_army_first(mem['shop'])
    mem['soldiers_seen_key'] = '1-7'  # the measured total is no longer this month's
    economy._low_army_refill(mem, mem['shop'], screen(120).header)
    assert not economy.low_army_first(mem['shop'])
    assert economy._egg_before_soldiers(mem['shop'])


def test_unanswered_refill_request_is_bounded_and_not_rearmed():
    mem = memory()
    for key in ('soldiers_seen', 'soldiers_seen_key', 'soldiers_seen_scope'):
        mem.pop(key)  # a new month starts unread
    assert p.month_step(screen(120), mem) == [p.pad('a')]  # free count check
    assert not economy.low_army_first(mem['shop'])
    assert p.month_step(observe_count(mem, 16, 120), mem) == [p.pad('b')]
    assert p.month_step(screen(120, on='へいしほじゅう'), mem) == [p.pad('a')]
    assert economy.low_army_first(mem['shop']) and mem['shop']['soldiers'] == 34
    assert _flow(mem)['army_count_check']['refill_requested'] is True
    for _ in range(3):
        assert p.month_step(screen(120, on='へいしほじゅう'), mem) == []
    assert p.month_step(screen(120, on='へいしほじゅう'), mem) == [p.pad('b')]
    for _ in range(3):
        p.month_step(screen(120, on='へいしほじゅう'), mem)
    assert _flow(mem)['army_count_check']['stage'] == 'unverified'
    assert not economy.low_army_first(mem['shop'])
    assert mem['shop']['soldiers_done'] is True
    assert not mem['shop'].get('soldier_receipt')


def test_month_without_a_chart_purchase_still_plans_the_low_army_refill(monkeypatch):
    mem = memory()
    mem.pop('shop')
    shop = economy._plan(mem, screen(120).header)
    assert shop is not None
    economy._low_army_refill(mem, shop, screen(120).header)
    assert shop['soldiers'] == 34 and shop['soldiers_done'] is False


def test_planned_low_army_refill_survives_a_transient_egg_first_frame():
    mem = memory()
    p.month_step(screen(120, on='しょうにん'), mem)
    mem['shop']['recruit'] = 'unverified'  # priority withdrawn, plan already made
    p.month_step(screen(120, on='しょうにん'), mem)
    assert not economy.low_army_first(mem['shop'])
    assert monthly._low_army_planned(mem, mem['shop'], screen(120).header)
    assert mem['shop']['soldiers'] == 34 and mem['shop']['soldiers_done'] is False


@pytest.mark.parametrize('gold,repair,expected', [(81, 0, 50), (30, 0, 30),
                                                (31, 20, 11), (20, 20, 0)])
def test_pending_chapter_payroll_does_not_starve_measured_low_army(gold, repair, expected):
    mem = memory(count=0, gold=gold); shop = mem['shop']
    shop['hero_repair_reserve'] = repair
    mem['recruit_payroll_pending'] = ['ココット']
    before = list(mem['recruit_payroll_pending'])
    economy._low_army_refill(mem, shop, screen(gold).header)
    assert shop['soldiers'] == expected
    assert shop['soldiers_done'] is (expected == 0)
    assert economy.low_army_first(shop) is (expected > 0)
    assert mem['recruit_payroll_pending'] == before
    assert not shop.get('soldier_receipt')  # plan, not input/payment evidence


def test_affordable_repair_reserve_is_hero_first_bounded_and_nonmutating():
    shop = {'hero_repair_reserve': 50, 'general_repair_reserve': 50}
    before = dict(shop)
    assert economy._affordable_repair_reserve(shop, 40) == 0
    assert economy._affordable_repair_reserve(shop, 70) == 50
    assert economy._affordable_repair_reserve(shop, 100) == 100
    assert economy._affordable_repair_reserve(
        {'hero_repair_reserve': 0, 'general_repair_reserve': 50}, 40) == 0
    assert economy._affordable_repair_reserve(
        {'hero_repair_reserve': 0, 'general_repair_reserve': 50}, 70) == 50
    assert shop == before


@pytest.mark.parametrize('field', ['hero_repair_reserve', 'general_repair_reserve'])
@pytest.mark.parametrize('bad', [-1, '50', True])
def test_malformed_repair_reserve_fields_fail_closed(field, bad):
    shop = {'hero_repair_reserve': 0, 'general_repair_reserve': 0, field: bad}
    assert economy._affordable_repair_reserve(shop, 40) is None


@pytest.mark.parametrize('bad_gold', [-1, '40', True])
def test_malformed_gold_fails_affordable_repair_closed(bad_gold):
    shop = {'hero_repair_reserve': 50, 'general_repair_reserve': 50}
    assert economy._affordable_repair_reserve(shop, bad_gold) is None


@pytest.mark.parametrize('hero,general', [(50, 0), (0, 50), (50, 50)])
def test_unaffordable_repair_reserve_does_not_starve_low_army(monkeypatch, hero, general):
    monkeypatch.setattr(economy, '_general_repair_targets', lambda mem: ['将軍'] if general else [])
    mem = memory(count=1, gold=40)
    shop = mem['shop']
    shop['hero_repair_reserve'] = hero
    shop['general_repair_reserve'] = general
    assert p.month_step(screen(40, on='しょうにん'), mem) == [p.pad('down')]
    assert economy.low_army_first(shop)
    assert shop['soldiers'] == 40 and shop['soldiers_done'] is False
    assert shop['hero_repair_reserve'] == hero and shop['general_repair_reserve'] == general
    assert p.month_step(screen(40, on='へいしほじゅう'), mem) == [p.pad('a')]
    mem = json.loads(json.dumps(mem))
    assert p.quantity_step(editor(40, 40), mem, soldiers=True) == [p.pad('a')]
    assert mem['shop']['soldier_receipt']['qty'] == 40
    assert mem['shop']['soldier_receipt']['soldiers_before'] == 1
    assert mem['shop']['hero_repair_reserve'] == hero
    assert mem['shop']['general_repair_reserve'] == general


def test_only_the_affordable_hero_repair_is_kept_from_low_army(monkeypatch):
    monkeypatch.setattr(economy, '_general_repair_targets', lambda mem: ['将軍'])
    mem = memory(count=1, gold=70)
    shop = mem['shop']
    shop['hero_repair_reserve'] = 50
    shop['general_repair_reserve'] = 50
    assert p.month_step(screen(70, on='しょうにん'), mem) == [p.pad('down')]
    assert economy.low_army_first(shop)
    assert shop['soldiers'] == 20 and shop['soldiers_done'] is False
    assert shop['hero_repair_reserve'] == 50 and shop['general_repair_reserve'] == 50
    assert p.quantity_step(editor(20, 70), mem, soldiers=True) == [p.pad('a')]
    assert mem['shop']['soldier_receipt']['qty'] == 20


def test_affordable_repair_reserve_still_stays_in_hand():
    mem = memory(count=1, gold=50)
    shop = mem['shop']
    shop['hero_repair_reserve'] = 50
    economy._low_army_refill(mem, shop, screen(50).header)
    assert not economy.low_army_first(shop)
    assert shop['soldiers'] == 0 and shop['soldiers_done'] is True
    assert economy._soldier_spendable(mem, shop, screen(50).header, low_army=True) == 0
    assert shop['hero_repair_reserve'] == 50


@pytest.mark.parametrize('count', [21, 25])
def test_normal_army_still_keeps_the_whole_repair_reserve(count):
    mem = memory(count=count, gold=40)
    shop = mem['shop']
    shop.update(hero_repair_reserve=50, items=[], merchant_done=True,
                egg='done', reserve=0, recruit='done', recruit_reserve=0)
    economy._low_army_refill(mem, shop, screen(40).header)
    assert not economy.low_army_first(shop)
    assert shop['soldiers'] == 0 and shop['soldiers_done'] is True
    assert economy._soldier_spendable(mem, shop, screen(40).header) == 0
    shop.update(soldiers=40, soldiers_done=False)
    economy._limit_soldier_refill(mem, shop, screen(40).header)
    assert shop['soldiers'] == 0 and shop['soldiers_done'] is True
    assert shop['hero_repair_reserve'] == 50


@pytest.mark.parametrize('bad', [-1, '50', True])
def test_malformed_repair_reserve_never_funds_low_army(bad):
    mem = memory(count=1, gold=40)
    shop = mem['shop']
    shop['hero_repair_reserve'] = bad
    economy._low_army_refill(mem, shop, screen(40).header)
    assert not economy.low_army_first(shop)
    assert shop['soldiers'] == 0 and shop['soldiers_done'] is True
    assert economy._affordable_repair_reserve(shop, 40) is None
    assert economy._soldier_spendable(mem, shop, screen(40).header, low_army=True) is None
    shop.update(soldiers=40, soldiers_done=False)
    assert p.month_step(screen(40, on='へいしほじゅう'), mem) != [p.pad('a')]
    assert shop['soldiers'] == 0 and shop['soldiers_done'] is True
    assert not shop.get('soldier_receipt')
    assert shop['hero_repair_reserve'] == bad


@pytest.mark.parametrize('chapter,expected_enough,expected_low', [(1, 32, 12), (2, 32, 12), (3, 50, 20)])
def test_soldier_targets_are_chapter_aware(chapter, expected_enough, expected_low):
    mem = army_memory(120)
    mem['chapter'] = chapter
    assert economy.soldier_enough(mem) == expected_enough
    assert economy.low_army_threshold(mem) == expected_low
    assert 30 <= economy.EARLY_SOLDIER_ENOUGH <= 35


def _early_memory(count, gold=120):
    mem = memory(count, gold)
    mem['chapter'] = 2
    mem['soldiers_seen_scope'] = deepcopy(economy._soldier_count_scope(mem, screen(gold).header))
    return mem


def test_early_chapter_low_army_refill_starts_at_twelve_and_stops_at_32():
    mem = _early_memory(12)
    economy._low_army_refill(mem, mem['shop'], screen(120).header)
    assert economy.low_army_first(mem['shop'])
    assert mem['shop']['soldiers'] == 20  # 12 -> 32
    assert mem['shop']['soldier_total_target'] == 32


def test_early_chapter_thirteen_soldiers_is_not_the_low_army_emergency():
    mem = _early_memory(13)
    economy._low_army_refill(mem, mem['shop'], screen(120).header)
    assert not economy.low_army_first(mem['shop'])
