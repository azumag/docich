"""Chapter-start cash boost for the first monthly recruit visit."""
from copy import deepcopy

import pytest

from docich import hanjuku_policy as policy
from docich.hanjuku.os_layer.roster import MAX_GENERALS
from docich.hanjuku.strategy import campaign, economy
from docich.hanjuku.state.regions import flow as _flow
from docich.hanjuku_screen import parse
from test_hanjuku_chart_bot import month_canvas
from test_hanjuku_recruit_roster import NAMES, memory


IDENTITY = {'game': 'hanjuku-hero', 'generation': 7,
            'runtime_id': 'g7-chapter-start-recruit', 'lease_id': 'chapter-start-recruit'}


def chapter_start_mem(gold=500, *, roster='partial'):
    mem = memory(NAMES[:6], complete=False, castles=1)
    mem.update(chapter=2, month='1-7', gold=gold,
               chapter_start_recruit_pending=True,
               recruit_payroll_pending=['前章将軍'],
               _run_identity=deepcopy(IDENTITY))
    if roster == 'partial':
        mem['recruit_roster'].update(chapter=2, identity=deepcopy(IDENTITY))
    elif roster == 'unmeasured':
        mem['recruit_roster'] = None
        mem.pop('garrison', None)
    else:
        raise AssertionError(roster)
    mem.update(soldiers_seen=32, soldiers_seen_key='1-7',
               soldiers_seen_scope=[deepcopy(IDENTITY), 2, '1-7'])
    return mem


def chapter_start_shop():
    return {'key': '1-7', 'recruit': 'check', 'merchant_done': True, 'items': [],
            'soldiers': 0, 'soldiers_done': True, 'reserve': 0,
            'hero_repair_reserve': 0}


def planned_chapter_start(gold=500, *, roster='partial'):
    mem = chapter_start_mem(gold, roster=roster)
    shop = economy._plan(mem, {'year': 1, 'month': 7, 'gold': gold})
    return mem, shop


def paid_round(mem, shop, before, after):
    shop['recruit'] = 'opened'
    _flow(mem)['month_sub'] = {'kind': 'recruit', 'gold_before': before, 'presses': 0,
                               'key': '1-7', 'left_menu': True,
                               'generals_before': NAMES[:6]}
    assert policy._finish_month_sub(parse(month_canvas(after, on='しょうぐんぼしゅう')), mem, shop)


def test_entering_a_later_chapter_arms_only_the_first_monthly_boost():
    mem = {'chapter': 1, 'month': '1-7', 'tick': 10, '_records': []}
    campaign._enter_chapter(mem, 2, reason='test chapter transition')
    assert mem['chapter_start_recruit_pending'] is True
    economy._track_chapter_start_recruit_month(mem, '1-8')
    assert mem['chapter_start_recruit_month'] == '1-8'
    economy._track_chapter_start_recruit_month(mem, '1-9')
    assert 'chapter_start_recruit_pending' not in mem
    assert 'chapter_start_recruit_month' not in mem


@pytest.mark.parametrize('roster,count', [('partial', 6), ('unmeasured', 6)])
def test_chapter_start_500g_pending_payroll_plans_a_multi_hire_batch(roster, count):
    mem, shop = planned_chapter_start(500, roster=roster)
    assert economy._is_chapter_start_recruit_boost(mem, 500) is True
    assert mem['chapter_start_recruit_month'] == '1-7'
    assert economy._recruit_target(mem) == 19  # chapter 2's eight field castles: 2*8+3
    batch = shop['recruit_batch']
    assert batch['chapter_start_boost'] is True
    assert batch['left'] == 10  # 500G of post-necessity cash / 50G, capped by need
    assert shop['recruit'] == 'check' and shop['recruit_priority'] is True
    plan = [r for r in mem['_records'] if r['decision'] == 'recruit_batch_planned']
    assert plan and plan[0]['observed_metric']['count_lower_bound'] == count
    assert plan[0]['observed_metric']['wage_hires'] == 0  # unread payroll is not a veto


def test_chapter_start_batch_continues_on_verified_fees_without_wage_measurements():
    mem, shop = planned_chapter_start(500)
    for before, after, left in ((500, 450, 9), (450, 400, 8)):
        paid_round(mem, shop, before, after)
        assert shop['recruit_batch']['left'] == left
        assert shop['recruit'] == 'pending'
        assert shop['recruit_reserve'] == 50 * left
    events = [r['decision'] for r in mem['_records']]
    assert events.count('recruit_batch_continue') == 2


def test_chapter_start_batch_stops_below_the_minimum_gold_floor():
    mem, shop = planned_chapter_start(500)
    paid_round(mem, shop, 109, 59)
    assert shop['recruit_batch']['left'] == 0
    assert shop['recruit'] == 'done'
    end = [r for r in mem['_records'] if r['decision'] == 'recruit_batch_end']
    assert end and end[0]['observed_metric']['gold'] == 59


def test_chapter_start_batch_stops_before_necessary_reservations():
    mem, shop = planned_chapter_start(500)
    shop['hero_repair_reserve'] = 410
    paid_round(mem, shop, 500, 450)  # 450 < 50 fee + 410 reserve
    assert shop['recruit_batch']['left'] == 0
    assert shop['recruit'] == 'done'
    assert not any(r['decision'] == 'recruit_batch_continue' for r in mem['_records'])


def test_below_500g_or_the_second_month_keeps_the_existing_rules():
    mem, shop = planned_chapter_start(499)
    assert economy._is_chapter_start_recruit_boost(mem, 499) is False
    assert 'recruit_batch' not in shop

    mem = chapter_start_mem(500)
    mem['chapter_start_recruit_month'] = '1-7'
    mem['month'] = '1-8'
    shop = economy._plan(mem, {'year': 1, 'month': 8, 'gold': 500})
    assert 'chapter_start_recruit_pending' not in mem
    assert not (shop.get('recruit_batch') or {}).get('chapter_start_boost')


def test_observed_max_roster_disables_the_boost():
    mem = chapter_start_mem(500)
    mem['recruit_roster'].update(names=NAMES + [f'extra{i}' for i in range(32 - len(NAMES))],
                                 complete=True)
    mem['recruit_roster']['names'] = mem['recruit_roster']['names'][:MAX_GENERALS]
    assert economy._is_chapter_start_recruit_boost(mem, 500) is False
