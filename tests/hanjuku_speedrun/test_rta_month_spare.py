"""A chart month spends its spare cash on worn eggs and then on generals.

g1906 chapter 2 (2026-12-28) closed 1-8 with 682G and 1-9 with 692G while two
eggs were worn and five generals served. Synthetic month-menu frames only.
"""
import pytest

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku.flows import month as month_flow
from docich.hanjuku_speedrun.hanjuku.state.regions import flow as _flow
from docich.hanjuku_speedrun.hanjuku.strategy import economy, rta_chart
from docich.hanjuku_speedrun.hanjuku_screen import parse
from .test_hanjuku_chart_bot import month_canvas

IDENTITY = {'game': 'hanjuku-speedrun', 'generation': 1906,
            'runtime_id': 'g1906-spare', 'lease_id': 'spare-lease'}
KIT_CHAPTER_1 = {'ブラッキー': 2, 'クースカン': 3, 'ゼンマイン': 2, 'イッテツーン': 24}
KIT_CHAPTER_2 = {'ノリウツール': 1, 'グリンボー': 11, 'ミックミー': 2}
FULL_EGGS = {'どうし': 4, 'ココット': 4, 'ゼウス': 4, 'ヴィーナス': 4}
WORN_EGGS = {**FULL_EGGS, 'ゼウス': 3, 'ヴィーナス': 3}
GENERALS = ['どうし', 'ゼウス', 'ヴィーナス', 'ココット']


def visit(*, chapter=2, month='1-8', gold=682, generals=5, eggs=FULL_EGGS, stock=KIT_CHAPTER_2, soldiers=65, **shop):
    """The menu as the merchant's list leaves it: bought out, not yet marked done."""
    scope = [chapter, month]
    mem = {'chapter': chapter, 'month': month, 'gold': gold, 'tick': 100, 'lost': [], '_records': [],
           '_run_identity': dict(IDENTITY),
           'captured': [c for c in chart.castles(chapter) if not chart.is_boss_castle(c)],
           'world': {'garrison': {chart.home_castle(chapter): list(GENERALS)}},
           'egg_uses': dict(eggs), 'card_stock': dict(stock),
           'soldiers_seen': soldiers, 'soldiers_seen_key': month,
           'soldiers_seen_scope': [dict(IDENTITY), *scope],
           'country_general_count': {'identity': dict(IDENTITY), 'scope': scope, 'tick': 100, 'count': generals},
           'country_income': {'income': 204, 'scope': scope, 'tick': 100},
           'country_wages': {'wages': 14, 'scope': scope, 'tick': 100}}
    year, number = map(int, month.split('-'))
    plan = economy._plan(mem, {'year': year, 'month': number, 'gold': gold})
    assert plan['rta']
    plan.update({'items': [], 'soldiers_done': True, 'merchant_done': False,
                 'soldier_receipt': {'status': 'paid', 'qty': 60}, **shop})
    return mem, plan


def step(mem, gold, on, month=8):
    return month_flow.month_step(parse(month_canvas(gold, on=on, month=month)), mem)


def decisions(mem):
    return [row['decision'] for row in mem['_records']]


def test_worn_eggs_are_recovered_before_the_month_closes():
    mem, shop = visit(eggs=WORN_EGGS)
    assert step(mem, 682, 'たまごのかいふく') == [month_flow.pad('a')]
    assert _flow(mem)['month_sub']['kind'] == 'egg'
    assert 'month_done' not in decisions(mem) and shop['rta_spare'] == 'egg'


def test_the_rest_hires_generals_up_to_the_size_that_still_waits_for_the_kit():
    mem, shop = visit()
    assert step(mem, 682, 'しょうぐんぼしゅう') == [month_flow.pad('a')]
    assert _flow(mem)['month_sub']['kind'] == 'recruit'
    assert shop['recruit_batch']['initial'] == rta_chart.WAVE_ARMY - 1 - 5
    assert 'month_done' not in decisions(mem)


def test_generals_wait_for_the_eggs_and_follow_once_they_are_paid():
    mem, shop = visit(eggs=WORN_EGGS)
    economy.plan_rta_spare(mem, shop, 682)
    assert (shop['egg'], shop['recruit']) == ('check', None)
    shop['egg'] = 'done'
    economy.plan_rta_spare(mem, shop, 582)
    assert shop['recruit'] == 'check' and shop['rta_spare'] == 'recruit'


@pytest.mark.parametrize('status', ['skipped', 'unverified', 'opened'])
def test_an_unsettled_egg_hires_nobody(status):
    mem, shop = visit(eggs=WORN_EGGS)
    economy.plan_rta_spare(mem, shop, 682)
    shop['egg'] = status
    economy.plan_rta_spare(mem, shop, 682)
    assert shop['recruit'] is None


def test_seven_generals_are_enough():
    mem, shop = visit(generals=rta_chart.WAVE_ARMY - 1)
    economy.plan_rta_spare(mem, shop, 682)
    assert shop['recruit'] == 'not_needed' and 'recruit_batch' not in shop


def test_a_short_army_that_hired_first_goes_on_with_what_is_left():
    mem, shop = visit(generals=3, gold=700)
    assert shop['rta_recruit'] and shop['recruit'] == 'check'
    economy.plan_rta_spare(mem, shop, 700)
    assert shop.get('rta_spare') is None            # the planned hire comes first
    shop['recruit'] = 'done'
    mem['country_general_count']['count'] = 4       # his joining was announced
    economy.plan_rta_spare(mem, shop, 500)
    assert shop['recruit'] == 'check' and shop['rta_recruit'] is False
    assert shop['recruit_batch']['initial'] == 3


def test_unbought_cards_come_before_eggs_and_generals():
    mem, shop = visit(eggs=WORN_EGGS, items=[['ノリウツール', 1]])
    assert step(mem, 682, 'しょうにん') == [month_flow.pad('a')]
    assert mem['month_merchant_confirm'] and not _flow(mem).get('month_sub')
    assert shop.get('rta_spare') is None


def test_chapter_one_keeps_the_next_chapters_kit_money():
    # 1-6 ended with 135G; 1-7 opened with 150G for a kit of 164G.
    mem, shop = visit(chapter=1, month='1-6', gold=135, generals=4, stock=KIT_CHAPTER_1,
                      eggs={**FULL_EGGS, 'ヴィーナス': 3})
    assert rta_chart.next_kit_cost(mem) == 18 + 11 * 6 + 2 * 40
    economy.plan_rta_spare(mem, shop, 135)
    assert (shop['egg'], shop['recruit']) == ('skipped', None)


def test_an_egg_about_to_run_out_does_not_wait_for_the_kit():
    mem, shop = visit(chapter=1, month='1-6', gold=135, generals=4, stock=KIT_CHAPTER_1,
                      eggs={**FULL_EGGS, 'ヴィーナス': 1})
    economy.plan_rta_spare(mem, shop, 135)
    assert shop['egg'] == 'check'


def test_a_hire_that_would_touch_the_kit_money_is_not_opened():
    mem, shop = visit(chapter=1, month='1-6', gold=220, generals=4, stock=KIT_CHAPTER_1)
    economy.plan_rta_spare(mem, shop, 220)
    assert shop['egg'] == 'not_needed' and shop['recruit'] is None
    assert decisions(mem)[-1] == 'rta_spare_recruit_skip'
    assert economy._month_held_reserve(shop) == 164     # a batch stops at the same line


def test_a_closed_month_is_not_opened_again():
    mem, shop = visit(month_done_recorded=True)
    economy.plan_rta_spare(mem, shop, 682)
    assert shop.get('rta_spare') is None and shop['recruit'] is None
