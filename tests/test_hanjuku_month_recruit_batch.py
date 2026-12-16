from docich.hanjuku.state.regions import flow as _state_flow
"""Owner 2026-11-02: with 1000G or more, a general shortage is filled in one
monthly visit. Owner 2026-12-16: below 1000G, as many as the spare cash and
the measured wage headroom carry. Synthetic month-menu frames only; no live
input is claimed."""
import pytest

from docich import hanjuku_policy as policy
from docich.hanjuku_screen import parse
from test_hanjuku_chart_bot import month_canvas, _short_recruit_memory
from docich.hanjuku.state.regions import flow as _flow


def planned(gold, income=None, wages=None, soldiers=None):
    mem = _short_recruit_memory()
    # Monthly totals were checked before this batch was planned. Paid rounds
    # invalidate the named roster, not the country's current-month counts.
    for key, count in (('country_general_count', len(mem['recruit_roster']['names'])),
                       ('country_soldier_count', 70)):
        mem[key] = {'scope': [1, '1-7'], 'identity': None,
                    'tick': mem['tick'], 'count': count}
    if income is not None:
        # The same national status page carries the measured income, payroll
        # and this run's army total (the spare-cash batch needs all three).
        identity = {'game': 'hanjuku-hero', 'generation': 7,
                    'runtime_id': 'g7-recruit-batch', 'lease_id': 'recruit-batch-lease'}
        mem['_run_identity'] = dict(identity)
        for key in ('country_general_count', 'country_soldier_count'):
            mem[key]['identity'] = dict(identity)
        mem['recruit_roster']['identity'] = dict(identity)
        mem['country_income'] = {'income': income, 'scope': [1, '1-7'], 'tick': mem['tick']}
        mem['country_wages'] = {'wages': wages, 'scope': [1, '1-7'], 'tick': mem['tick']}
        if soldiers is not None:
            mem.update(soldiers_seen=soldiers, soldiers_seen_key='1-7',
                       soldiers_seen_scope=[dict(identity), 1, '1-7'])
    shop = policy._plan(mem, {'year': 1, 'month': 7, 'gold': gold})
    shop['egg'] = 'not_needed'  # egg recovery is its own gate and is settled here
    return mem, shop


def paid_round(mem, shop, before, after, *, fee_seen=False):
    """One recruit conversation that cost the 50G fee and returned to the menu.

    fee_seen: the dialogue showed the 50G debit and the menu then read lower
    (g1659 2026-12-16: 320 -> 270 in the dialogue, 263 on the menu).
    """
    shop['recruit'] = 'opened'
    _flow(mem)['month_sub'] = {'kind': 'recruit', 'gold_before': before, 'presses': 0, 'key': '1-7',
                        'left_menu': True, 'generals_before': ['どうし', 'ゼウス']}
    if fee_seen:
        _flow(mem)['month_sub']['recruit_paid_gold'] = before - 50
    assert policy._finish_month_sub(parse(month_canvas(after, on='しょうぐんぼしゅう')), mem, shop)


def test_one_visit_recruits_the_whole_shortage_when_cash_is_1000g_or_more():
    mem, shop = planned(1200)
    assert shop['recruit_batch']['left'] == 3 and shop['recruit_reserve'] == 150
    assert 'spare_cash' not in shop['recruit_batch']  # the 1000G rule is unchanged
    gold = 1200
    for remaining in (2, 1, 0):
        paid_round(mem, shop, gold, gold - 50)
        gold -= 50
        assert shop['recruit_batch']['left'] == remaining
        if remaining:
            # Roster evidence was invalidated by the payment, yet the next
            # round is scheduled from the shortage proven before the first.
            assert shop['recruit'] == 'pending' and shop['recruit_reserve'] == 50 * remaining
            assert mem.get('recruit_roster') is None
        else:
            assert shop['recruit'] == 'done' and shop['recruit_reserve'] == 0
    events = [r['decision'] for r in mem['_records']]
    assert events.count('recruit_batch_continue') == 2 and events.count('recruit_batch_end') == 1


def test_next_round_opens_the_recruit_menu_again_in_the_same_visit():
    mem, shop = planned(1200)
    paid_round(mem, shop, 1200, 1150)
    assert shop['recruit'] == 'pending'
    screen = parse(month_canvas(1150, on='しょうぐんぼしゅう'))
    assert policy._month_extra(screen, mem, shop, recruit_only=True) == [policy.pad('a')]
    assert _flow(mem)['month_sub']['kind'] == 'recruit' and shop['recruit'] == 'opened'


def test_below_1000g_without_measured_income_and_wages_recruits_one_general():
    mem, shop = planned(900)
    assert 'recruit_batch' not in shop and shop['recruit_reserve'] == 50
    paid_round(mem, shop, 900, 850)
    assert shop['recruit'] == 'done' and shop.get('recruit_batch') is None


# ---- owner 2026-12-16: 将軍が足りないのに資金があっても1人しか募集しない ----
# g1659 第2話: 3-4 generals against a target of 15-19 with 200-470G, one hire a
# month (the batch needed 1000G), and month 4-6 ended with 215G unused.
# Income 204 / wages 12 / 73 soldiers are that month's measured figures.
def test_spare_cash_below_1000g_recruits_several_generals_in_one_visit():
    mem, shop = planned(370, income=204, wages=12, soldiers=73)
    batch = shop['recruit_batch']
    # 73 soldiers already meet the chapter standard: 370 // (50 fee + 15 wage)
    # = 5, capped by the shortage of 3.
    assert batch['spare_cash'] is True
    assert batch['left'] == 3 and shop['recruit_reserve'] == 150
    plan = [r for r in mem['_records'] if r['decision'] == 'recruit_batch_planned']
    assert plan and plan[0]['observed_metric']['wage_hires'] == 12
    assert plan[0]['observed_metric']['soldier_keep'] == 0
    gold = 370
    for remaining in (2, 1, 0):
        paid_round(mem, shop, gold, gold - 57, fee_seen=True)
        gold -= 57
        assert shop['recruit_batch']['left'] == remaining
        assert shop['recruit'] == ('pending' if remaining else 'done')
    events = [r['decision'] for r in mem['_records']]
    assert events.count('recruit_batch_continue') == 2 and events.count('recruit_batch_end') == 1


def test_spare_cash_batch_reopens_the_recruit_menu_in_the_same_visit():
    mem, shop = planned(370, income=204, wages=12, soldiers=73)
    paid_round(mem, shop, 370, 313, fee_seen=True)
    assert shop['recruit'] == 'pending'
    screen = parse(month_canvas(313, on='しょうぐんぼしゅう'))
    assert policy._month_extra(screen, mem, shop, recruit_only=True) == [policy.pad('a')]
    assert _flow(mem)['month_sub']['kind'] == 'recruit' and shop['recruit'] == 'opened'


def test_spare_cash_batch_keeps_the_chapter_soldier_standard():
    mem, shop = planned(200, income=204, wages=12, soldiers=13)
    # 19 soldiers to the chapter standard (32) stay in hand: (200 - 19) // 65 = 2.
    assert shop['recruit_batch']['left'] == 2 and shop['soldiers'] == 19
    # 80G still passes the old fee/egg/repair gate (60G floor), but the next
    # hire would cut into the 19 soldiers kept for this month: stop here.
    paid_round(mem, shop, 200, 80, fee_seen=True)
    assert shop['recruit_batch']['left'] == 0 and shop['recruit'] == 'done'
    end = [r for r in mem['_records'] if r['decision'] == 'recruit_batch_end']
    assert end and end[0]['observed_metric']['spare'] == 80 - 19
    assert not any(r['decision'] == 'recruit_batch_continue' for r in mem['_records'])


@pytest.mark.parametrize('soldiers', [None, 0, 12])
def test_an_unmeasured_or_low_army_keeps_the_single_priority_recruit(soldiers):
    # A low army takes the month's cash before recruits (owner 2026-10-17); an
    # unmeasured one may be low. No batch reserve may shrink that refill.
    mem, shop = planned(370, income=204, wages=12, soldiers=soldiers)
    assert 'recruit_batch' not in shop and shop['recruit_reserve'] == 50


def test_spare_cash_batch_is_capped_by_the_measured_wage_headroom():
    mem, shop = planned(370, income=204, wages=189, soldiers=73)  # (204 - 189) // 15 = 1
    assert 'recruit_batch' not in shop and shop['recruit_reserve'] == 50


def test_spare_cash_for_only_one_hire_keeps_the_single_priority_recruit():
    mem, shop = planned(120, income=204, wages=12, soldiers=73)  # 120 // 65 = 1
    assert 'recruit_batch' not in shop and shop['recruit_reserve'] == 50


def test_hire_cash_budgets_one_maximal_monthly_wage():
    from docich.hanjuku.os_layer.roster import MAX_RECRUIT_WAGE
    from docich.hanjuku.strategy.economy import RECRUIT_COST, RECRUIT_HIRE_CASH
    assert RECRUIT_HIRE_CASH == RECRUIT_COST + MAX_RECRUIT_WAGE


def test_an_unverified_payment_ends_the_batch_without_another_round():
    mem, shop = planned(1200)
    shop['recruit'] = 'opened'
    _flow(mem)['month_sub'] = {'kind': 'recruit', 'gold_before': 1200, 'presses': 0, 'key': '1-7',
                        'left_menu': True, 'generals_before': ['どうし', 'ゼウス']}
    # The balance did not drop by the fee: nothing was paid, so do not go on.
    assert policy._finish_month_sub(parse(month_canvas(1200, on='しょうぐんぼしゅう')), mem, shop)
    assert shop['recruit_batch']['left'] == 0 and shop['recruit'] != 'pending'
    assert any(r['decision'] == 'recruit_batch_stopped' for r in mem['_records'])


def test_batch_stops_when_the_remaining_cash_cannot_cover_another_fee_and_reserves():
    mem, shop = planned(1200)
    shop['hero_repair_reserve'] = 1110  # reservations now exceed what is left
    paid_round(mem, shop, 1200, 1150)
    assert shop['recruit_batch']['left'] == 0 and shop['recruit'] == 'done'
    assert any(r['decision'] == 'recruit_batch_end' for r in mem['_records'])


def test_batch_stops_below_the_owner_minimum_recruit_gold_floor():
    mem, shop = planned(1200)
    paid_round(mem, shop, 109, 59)
    assert shop['recruit_batch']['left'] == 0 and shop['recruit'] == 'done'
    end = [r for r in mem['_records'] if r['decision'] == 'recruit_batch_end']
    assert end and end[0]['observed_metric']['gold'] == 59
    assert not any(r['decision'] == 'recruit_batch_continue' for r in mem['_records'])


def test_recruit_cash_floor_is_60g_unless_necessary_reserves_are_higher():
    assert policy._recruit_cash_floor({'reserve': 0, 'recruit_priority': False}) == 60
    assert policy._recruit_cash_floor({'reserve': 0, 'hero_repair_reserve': 20,
                                       'recruit_priority': False}) == 70


def test_single_missing_general_does_not_create_a_batch():
    mem = _short_recruit_memory()
    mem['recruit_roster'].update(names=['どうし', 'ゼウス', 'ヴィーナス', 'ヘルメス'],
                                 wages={'どうし': 0, 'ゼウス': 4, 'ヴィーナス': 4, 'ヘルメス': 4})
    shop = policy._plan(mem, {'year': 1, 'month': 7, 'gold': 1200})
    assert shop.get('recruit_batch') is None and shop['recruit_reserve'] == 50



# ---- owner 2026-11-02: 募集1人ごとにステータス確認するのは冗長 ----
# g1097 19:01:09: right after the first general of a batch joined, the monthly
# roster scan (~40 s) ran, although the next round needed no new roster.
def scan_after_payment(recruit_status):
    from docich import hanjuku_house as house
    mem, shop = planned(1200)
    mem['shop'] = shop
    paid_round(mem, shop, 1200, 1150)               # roster evidence invalidated, as in play
    if recruit_status is not None:
        shop['recruit'] = recruit_status
    screen = parse(month_canvas(1150, on='しょうぐんぼしゅう'))
    return house.step(screen, mem, None), mem


def test_no_roster_scan_between_the_rounds_of_an_active_batch():
    actions, mem = scan_after_payment(None)          # next round is 'pending', batch left > 0
    assert actions is None and not _state_flow(mem).get('house')
    assert not mem.get('recruit_month_scan_attempts')


def test_a_stalled_batch_does_not_block_the_roster_scan_for_the_month():
    # A round skipped for cash leaves batch['left'] > 0; the month must still get
    # its roster count rather than none at all.
    actions, mem = scan_after_payment('skipped')
    assert _state_flow(mem).get('house') and actions is not None
    assert mem['recruit_month_scan_attempts']['count'] == 1


def test_after_the_last_round_the_existing_recruit_transaction_gate_still_applies():
    mem, shop = planned(1200)
    mem['shop'] = shop
    for before, after in ((1200, 1150), (1150, 1100), (1100, 1050)):
        paid_round(mem, shop, before, after)
    assert shop['recruit'] == 'done' and shop['recruit_batch']['left'] == 0
    from docich import hanjuku_house as house
    assert house.step(parse(month_canvas(1050, on='しょうぐんぼしゅう')), mem, None) is None
