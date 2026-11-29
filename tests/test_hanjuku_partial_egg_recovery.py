"""Individual quotes/payments retain other generals' quantities and zero latches."""
from copy import deepcopy

import pytest
from docich import hanjuku_policy as p
from docich.hanjuku_screen import parse
from docich.hanjuku.state import egg_memory
from docich.hanjuku.strategy import orders, replan
from test_hanjuku_chart_bot import Canvas, MONTH_GRID
from test_hanjuku_recovery_payroll import memory as payroll_memory


def memory(gold=130):
    mem = payroll_memory()
    mem['egg_uses'] = {'どうし': 4, 'ゼウス': 1, 'ヴィーナス': 1, 'ココット': 0}
    _flow(mem)['month_sub'] = {'kind': 'egg', 'gold_before': gold, 'presses': 0, 'key': '1-6', 'left_menu': True}
    mem['shop'] = {'key': '1-6', 'egg': 'opened', 'egg_priority': True, 'reserve': 150,
                   'egg_cost': 150, 'soldiers': 50, 'soldiers_done': False}
    mem['egg_recheck'] = ['ゼウス', 'ココット']
    return mem


def recovery_list(actor='ココット', quantity='0', selected=95):
    c = Canvas()
    c.text(32, 47, 'ぜんかいふく')
    c.text(32, 71, 'ゼウス'); c.text(104, 71, '1')
    c.text(32, 95, actor); c.text(104, 95, quantity)
    c.hand(10, selected - 6)
    return parse(c.frame())


def quote(gold=130, quantity=1, cost=50, month=6):
    c = Canvas()
    c.text(48, 15, f'1ねん {month}のつき {gold}G')
    c.text(24, 183, f'{quantity}こで{cost}Gになりまんな')
    c.text(184, 183, 'うむッ!'); c.text(184, 199, 'いかんッ!')
    c.hand(162, 177)
    return parse(c.frame())


def ready_menu(gold=80):
    c = Canvas(); c.text(48, 15, f'1ねん 6のつき {gold}G')
    for label, (x, y) in MONTH_GRID.items(): c.text(x, y, label)
    x, y = MONTH_GRID['しょうにん']; c.hand(x-22, y-6)
    return parse(c.frame())


def selected_memory(gold=130):
    mem = memory(gold)
    assert p._egg_recovery_step(recovery_list(), mem, _flow(mem)['month_sub']) == [p.pad('a')]
    assert _flow(mem)['month_sub']['individual_actor'] == 'ココット'
    return mem


def test_lowest_actual_quantity_wins_over_earlier_one_use_row():
    mem = memory(); before = deepcopy(mem['egg_uses'])
    assert p._egg_recovery_step(recovery_list(selected=47), mem, _flow(mem)['month_sub']) == [p.pad('down')]
    assert not _flow(mem)['month_sub'].get('individual_selected')
    assert p._egg_recovery_step(recovery_list(), mem, _flow(mem)['month_sub']) == [p.pad('a')]
    assert _flow(mem)['month_sub']['individual_actor'] == 'ココット'
    assert mem['egg_uses'] == before


def test_individual_quote_does_not_release_zero_or_claim_completion():
    mem = selected_memory(); before = deepcopy(mem['egg_uses'])
    assert p._egg_recovery_step(quote(), mem, _flow(mem)['month_sub']) == [p.pad('a')]
    assert _flow(mem)['month_sub']['quoted_cost'] == 50
    assert mem['egg_uses'] == before and p._own_egg_empty(mem, {'ally': 'ココット'})


@pytest.mark.parametrize('change', ['multi', 'wrong_price', 'short', 'month', 'run', 'chapter', 'missing_selection'])
def test_quote_needs_exact_one_egg_price_current_owner_and_reserved_payroll(change):
    mem = selected_memory(); screen = quote()
    if change == 'multi': screen = quote(quantity=2, cost=100)
    elif change == 'wrong_price': screen = quote(cost=49)
    elif change == 'short': screen = quote(gold=49)  # one recovery costs 50, no payroll hold
    elif change == 'month': screen = quote(month=5)
    elif change == 'run': mem['_run_identity']['lease_id'] = 'other'
    elif change == 'chapter': mem['chapter'] = 2
    else: _flow(mem)['month_sub']['individual_selected'] = False
    assert p._egg_recovery_step(screen, mem, _flow(mem)['month_sub']) == [p.pad('b')]
    assert not _flow(mem)['month_sub'].get('quoted_cost')
    assert mem['egg_uses']['ココット'] == 0


def test_paid_individual_keeps_other_counts_and_reserved_unpaid_eggs():
    mem = selected_memory()
    assert p._egg_recovery_step(quote(), mem, _flow(mem)['month_sub']) == [p.pad('a')]
    assert p._finish_month_sub(ready_menu(), mem, mem['shop'])
    assert mem['egg_uses'] == {'どうし': 4, 'ゼウス': 1, 'ヴィーナス': 1}
    assert mem['egg_recheck'] == ['ゼウス']
    assert mem['shop']['egg_paid_actors'] == ['ココット']
    assert mem['shop']['egg'] == 'check' and mem['shop']['reserve'] == 100
    assert mem['shop']['soldiers'] == 0
    assert not p._own_egg_empty(mem, {'ally': 'ココット'})  # the paid recovery releases the zero
    mem['egg_uses']['ココット'] = 4
    assert not p._own_egg_empty(mem, {'ally': 'ココット'})


def test_absent_payment_retains_all_counts_and_has_no_paid_actor():
    mem = selected_memory()
    p._egg_recovery_step(quote(), mem, _flow(mem)['month_sub'])
    assert p._finish_month_sub(ready_menu(gold=130), mem, mem['shop'])
    assert mem['egg_uses']['ココット'] == 0
    assert not mem['shop'].get('egg_paid_actors')
    assert mem['shop']['egg'] == 'unverified'


def test_real_full_quote_shortfall_rechecks_once_for_an_individual():
    mem = memory(); sub = _flow(mem)['month_sub']; sub['full_selected'] = True
    assert p._egg_recovery_step(quote(quantity=4, cost=200), mem, sub) == [p.pad('b')]
    assert sub['full_quote_short'] and not sub.get('aborted')
    assert p._egg_recovery_step(recovery_list(), mem, sub) == [p.pad('a')]
    assert sub['individual_actor'] == 'ココット'


def test_full_affordable_keeps_full_recovery():
    mem = memory(200)
    assert p._egg_recovery_step(recovery_list(selected=47), mem, _flow(mem)['month_sub']) == [p.pad('a')]
    assert _flow(mem)['month_sub']['full_selected'] is True
    assert not _flow(mem)['month_sub'].get('individual_actor')


def test_paid_actor_not_reselected_but_other_low_use_actor_remains():
    mem = memory(); mem['shop']['egg_paid_actors'] = ['ココット']
    assert p._egg_recovery_step(recovery_list(selected=71), mem, _flow(mem)['month_sub']) == [p.pad('a')]
    assert _flow(mem)['month_sub']['individual_actor'] == 'ゼウス'


@pytest.mark.parametrize('change', ['unknown_qty', 'unknown_name', 'unbound_run', 'full_one_shot'])
def test_unknown_or_full_rows_are_never_paid_as_partial_recovery(change):
    mem = memory(); screen = recovery_list(quantity='?')
    if change == 'unknown_name': screen = recovery_list(actor='だれか')
    elif change == 'unbound_run': mem.pop('_run_identity')
    elif change == 'full_one_shot':
        screen = recovery_list(quantity='1'); mem.setdefault('egg_types', {})['ココット'] = 'いっぱつエッグ'
    # Zeus remains an eligible one-use alternative except the unbound run.
    if change != 'unbound_run':
        mem['shop']['egg_paid_actors'] = ['ゼウス']
    assert not p._individual_egg_candidate(screen, mem, _flow(mem)['month_sub'])


def one_shot_list():
    c = Canvas()
    c.text(32, 47, 'ぜんかいふく')
    c.text(32, 95, 'ココット'); c.text(104, 95, '1')
    c.hand(10, 89)
    return parse(c.frame())


def test_one_shot_kind_reads_the_dated_record_not_a_stale_flat_mirror():
    # #4439: a quantity-1 row of a one-shot egg is never paid as a partial
    # recovery, but the kind must come from the newest observation. A stale
    # flat いっぱつエッグ must not exclude a general whose newer record says
    # the egg is gone, and a dated one-shot record excludes the row even
    # without the flat mirror.
    mem = memory()
    _flow(mem)['month_sub']['gold_before'] = 80  # full recovery (2 debts) is short
    mem.setdefault('egg_types', {})['ココット'] = 'いっぱつエッグ'
    egg_memory.observe(mem, 'ココット', egg=None, uses=None, present=False,
                       source=egg_memory.STATUS)
    assert egg_memory.egg_type(mem, 'ココット') is None
    assert p._individual_egg_candidate(one_shot_list(), mem, _flow(mem)['month_sub']) == 'ココット'
    mem.get('egg_types', {}).pop('ココット', None)
    egg_memory.observe(mem, 'ココット', egg='いっぱつエッグ', uses=1, present=True,
                       source=egg_memory.CAMP)
    assert p._individual_egg_candidate(one_shot_list(), mem, _flow(mem)['month_sub']) is None


@pytest.mark.parametrize('gold,opens', [(49, False), (50, True), (80, True)])
def test_entry_can_afford_one_recovery_with_complete_actual_payroll(gold, opens):
    mem = memory(gold); _flow(mem).pop('month_sub'); mem['shop']['egg'] = 'check'
    actions = p._month_extra(ready_menu(gold), mem, mem['shop'], egg_only=True)
    assert bool(actions) is opens
    assert (mem['shop']['egg'] == 'skipped') is (not opens)


def test_second_affordable_actor_can_recover_without_repaying_the_first():
    mem = selected_memory(); p._egg_recovery_step(quote(), mem, _flow(mem)['month_sub'])
    p._finish_month_sub(ready_menu(), mem, mem['shop'])
    _flow(mem)['month_sub'] = {'kind': 'egg', 'gold_before': 80, 'presses': 0, 'key': '1-6', 'left_menu': True}
    mem['shop']['egg'] = 'opened'
    assert p._egg_recovery_step(recovery_list(selected=71), mem, _flow(mem)['month_sub']) == [p.pad('a')]
    assert _flow(mem)['month_sub']['individual_actor'] == 'ゼウス'
    assert p._egg_recovery_step(quote(gold=80), mem, _flow(mem)['month_sub']) == [p.pad('a')]
    assert p._finish_month_sub(ready_menu(gold=30), mem, mem['shop'])
    assert mem['shop']['egg_paid_actors'] == ['ココット', 'ゼウス']
    assert mem['shop']['reserve'] == 50 and mem['egg_uses']['ヴィーナス'] == 1
    assert mem['shop']['soldiers'] == 0
    assert not p._month_extra(ready_menu(30), mem, mem['shop'], egg_only=True)


def test_partial_payment_requires_its_single_quote_even_if_another_debit_matches():
    mem = selected_memory(); sub = _flow(mem)['month_sub']; sub.update(quoted_cost=100, stage='recovering')
    assert p._finish_month_sub(ready_menu(gold=30), mem, mem['shop'])
    assert not mem['shop'].get('egg_paid_actors') and mem['egg_uses']['ココット'] == 0


def test_fading_quote_after_individual_confirm_does_not_resubmit_or_drop_ownership():
    mem = selected_memory(); p._egg_recovery_step(quote(), mem, _flow(mem)['month_sub'])
    sub = _flow(mem)['month_sub']
    for gold in [130, 80]:
        assert p._egg_recovery_step(quote(gold=gold), mem, sub) == []
        assert not sub.get('aborted') and sub['stage'] == 'recovering'
    assert p._finish_month_sub(ready_menu(), mem, mem['shop'])
    assert mem['shop']['egg_paid_actors'] == ['ココット']


def test_actual_zero_list_overrules_stale_positive_and_survives_payment():
    mem = memory(); mem['egg_uses']['ココット'] = 1
    assert p._egg_recovery_step(recovery_list(), mem, _flow(mem)['month_sub']) == [p.pad('a')]
    assert mem['egg_uses']['ココット'] == 0 and p._own_egg_empty(mem, {'ally': 'ココット'})
    p._egg_recovery_step(quote(), mem, _flow(mem)['month_sub'])
    p._finish_month_sub(ready_menu(), mem, mem['shop'])
    assert not p._own_egg_empty(mem, {'ally': 'ココット'})


def test_paid_individual_keeps_the_newer_presence_over_an_old_no_egg_row():
    # #4439: ココット's tick-900 status row read eggless and the recovery list
    # then showed the spent egg (tick 1500). Until the payment the spent egg
    # is correctly eggless for damage, but paying for him invalidates only
    # the count: the record keeps type/presence/tick, so the stale 「卵なし」
    # row must not re-adopt him out of the boss wave after the payment.
    # Dropping the whole record used to.
    mem = memory()
    mem['general_statuses'] = {'statuses': {
        'ココット': {'hp': 60, 'egg': None, 'uses': None, 'broken': False, 'tick': 900}}}
    assert p._egg_recovery_step(recovery_list(), mem, _flow(mem)['month_sub']) == [p.pad('a')]
    assert _flow(mem)['month_sub']['individual_actor'] == 'ココット'
    assert replan._boss_eggless(mem, 'ココット') is True   # the list shows a spent egg
    assert p._egg_recovery_step(quote(), mem, _flow(mem)['month_sub']) == [p.pad('a')]
    assert p._finish_month_sub(ready_menu(), mem, mem['shop'])
    assert replan._boss_eggless(mem, 'ココット') is False
    assert orders._holds_egg(mem, 'ココット') is True
    rec = egg_memory.record(mem, 'ココット')
    assert rec == {'egg': None, 'uses': None, 'present': True, 'broken': False,
                   'observed_tick': 1500, 'source': egg_memory.RECOVERY}
    # Another general's untouched count is not invalidated by this payment.
    assert egg_memory.record(mem, 'ゼウス')['uses'] == 1


def test_duplicate_named_quantities_cannot_bind_an_individual_selection():
    from docich.hanjuku_font import TextLine
    mem = memory(); screen = recovery_list()
    screen.lines.append(TextLine(119, tuple((32+8*i, ch) for i, ch in enumerate('ココット')) + ((104, '0'),)))
    assert p._egg_recovery_step(screen, mem, _flow(mem)['month_sub']) == []
    assert not _flow(mem)['month_sub'].get('individual_selected')


def hero_list():
    from docich.hanjuku_font import TextLine
    screen = recovery_list(selected=119)
    screen.lines.append(TextLine(119, tuple((32+8*i, ch) for i, ch in enumerate(p.NAME)) + ((104, '0'),)))
    return screen


def hero_memory(gold=130):
    mem = memory(gold); mem['egg_uses'].update({'どうし': 0, 'ヴィーナス': 4})
    return mem


def test_hero_payment_keeps_other_zero_and_leaves_budget_for_next_actor():
    mem = hero_memory()
    assert p._egg_recovery_step(hero_list(), mem, _flow(mem)['month_sub']) == [p.pad('a')]
    assert _flow(mem)['month_sub']['hero_selected'] is True
    p._egg_recovery_step(quote(), mem, _flow(mem)['month_sub'])
    assert p._finish_month_sub(ready_menu(), mem, mem['shop'])
    assert mem['shop']['egg_paid_actors'] == ['どうし']
    assert mem['egg_uses'] == {'ゼウス': 1, 'ヴィーナス': 4, 'ココット': 0}
    assert mem['shop']['egg'] == 'check' and mem['shop']['reserve'] == 100
    assert mem['shop']['soldiers'] == 0 and not p._own_egg_empty(mem, {'ally': 'どうし'})
    _flow(mem)['month_sub'] = {'kind': 'egg', 'gold_before': 80, 'presses': 0, 'key': '1-6', 'left_menu': True}
    assert p._egg_recovery_step(recovery_list(), mem, _flow(mem)['month_sub']) == [p.pad('a')]
    assert _flow(mem)['month_sub']['individual_actor'] == 'ココット'


@pytest.mark.parametrize('gold,allowed', [(49, False), (50, True), (94, True)])
def test_hero_single_quote_ignores_the_known_payroll(gold, allowed):
    mem = hero_memory(gold)
    mem['recruit_roster']['wages'] = {n: 0 if n == p.NAME else 15 for n in mem['recruit_roster']['names']}
    assert p._hero_egg_wage_floor(mem) == 45
    _flow(mem)['month_sub']['hero_selected'] = True
    assert p._egg_recovery_step(quote(gold), mem, _flow(mem)['month_sub']) == [p.pad('a' if allowed else 'b')]
    assert bool(_flow(mem)['month_sub'].get('quoted_cost')) is allowed


def test_large_known_payroll_keeps_hero_priority_when_full_quote_is_short():
    mem = hero_memory(149)  # full150 is short, but one 50G recovery fits
    mem['recruit_roster']['wages'] = {n: 0 if n == p.NAME else 15 for n in mem['recruit_roster']['names']}
    assert p._egg_recovery_step(hero_list(), mem, _flow(mem)['month_sub']) == [p.pad('a')]
    assert _flow(mem)['month_sub']['hero_selected'] is True
    assert not _flow(mem)['month_sub'].get('individual_actor')


def test_hero_selected_flag_cannot_verify_a_two_egg_debit():
    mem = hero_memory(); _flow(mem)['month_sub'].update(hero_selected=True, full_selected=False, quoted_cost=100, stage='recovering')
    assert p._finish_month_sub(ready_menu(30), mem, mem['shop'])
    assert mem['shop']['egg'] == 'unverified' and not mem['shop'].get('egg_paid_actors')
    assert mem['egg_uses']['どうし'] == 0 and mem['egg_uses']['ココット'] == 0


def test_unselected_actual_low_row_keeps_its_unpaid_reserve_after_partial_payment():
    mem = memory(80)
    mem['egg_uses'] = {'どうし': 4, 'ゼウス': 4, 'ヴィーナス': 4, 'ココット': 0}
    mem['egg_recheck'] = []
    mem['shop'].update(reserve=50, egg_cost=50)
    # First inspect the list and actual full quote, then return to its low rows.
    assert p._egg_recovery_step(recovery_list(selected=47), mem, _flow(mem)['month_sub']) == [p.pad('down')]
    # A hotloaded transaction may already have selected full recovery.
    _flow(mem)['month_sub']['full_selected'] = True
    assert p._egg_recovery_step(quote(80, 2, 100), mem, _flow(mem)['month_sub']) == [p.pad('b')]
    assert p._egg_recovery_step(recovery_list(), mem, _flow(mem)['month_sub']) == [p.pad('a')]
    assert p._egg_recovery_step(quote(80), mem, _flow(mem)['month_sub']) == [p.pad('a')]
    assert p._finish_month_sub(ready_menu(30), mem, mem['shop'])
    assert mem['egg_uses']['ゼウス'] == 1
    assert p._egg_recovery_targets(mem) == ['ゼウス']
    assert mem['shop']['egg'] == 'check' and mem['shop']['reserve'] == 50
    assert mem['shop']['soldiers'] == 0


def large_payroll_memory():
    from docich import hanjuku_roster as r
    mem = memory(112)
    names = ['どうし', 'ココット', 'ゼウス', 'カシス', 'マスカット', 'カイン', 'サフラン']
    mem['recruit_roster'].update(names=names, wages={n: r.fixed_wage(n) for n in names})
    mem['egg_uses'] = {n: 4 for n in names}; mem['egg_uses']['ココット'] = 0
    mem['egg_recheck'] = []; mem['shop'].update(reserve=50, egg_cost=50)
    assert p._egg_recovery_wage_floor(mem) == 62
    return mem


def test_partial_payment_keeps_all_62g_payroll_before_a_soldier_confirmation():
    from docich.hanjuku_font import TextLine
    from test_hanjuku_soldier_receipts import quantity
    mem = large_payroll_memory()
    screen = recovery_list()
    screen.lines = [TextLine(l.y, tuple((x, '4' if x == 104 else ch) for x, ch in l.cells))
                    if l.y == 71 else l for l in screen.lines]
    _flow(mem)['month_sub']['full_selected'] = True
    assert p._egg_recovery_step(quote(112, 3, 150), mem, _flow(mem)['month_sub']) == [p.pad('b')]
    assert p._egg_recovery_step(screen, mem, _flow(mem)['month_sub']) == [p.pad('a')]
    assert p._egg_recovery_step(quote(112), mem, _flow(mem)['month_sub']) == [p.pad('a')]
    assert p._finish_month_sub(ready_menu(62), mem, mem['shop'])
    assert mem['shop']['egg'] == 'done' and mem['shop']['soldiers'] == 50
    q = quantity(62); q.header['month'] = 6
    assert p.quantity_step(q, mem, soldiers=True) == []
    assert not mem['shop'].get('soldier_receipt')


def test_hotloaded_old_soldier_plan_is_recapped_to_the_shortfall_floor():
    from docich.hanjuku.strategy import economy
    from test_hanjuku_soldier_receipts import quantity
    mem = large_payroll_memory(); _flow(mem).pop('month_sub')
    mem['egg_uses']['ココット'] = 4
    mem['shop'].update(egg='done', reserve=0, soldiers=99, soldier_tens=9,
                       soldiers_done=False)
    q = quantity(62); q.header['month'] = 6
    p.quantity_step(q, mem, soldiers=True)
    # Owner (2026-10-14): the known 62G payroll is not reserved in full, but
    # the documented shortfall floor is, and the receipt is still required.
    assert mem['shop']['soldiers'] == 50
    assert not mem['shop'].get('soldier_receipt')

def test_a_white_egg_row_overrides_a_stale_zero():
    # Owner 2026-11-22: after a paid recovery the state kept 卵0; the white
    # 「たまごをつかう」 command row is live availability evidence.
    from docich.hanjuku.flows import battle_menus as B
    from docich.hanjuku_screen import Screen
    mem = {'battle': {'ally': 'アルファルファ'},
           'egg_zero_owners': ['アルファルファ'],
           'egg_uses': {},
           '_records': []}
    screen = Screen([], None, 'たまごをつかう', kind='battle_menu')
    B.battle_menu_step(screen, mem)
    assert mem['egg_zero_owners'] == []
    assert not p._own_egg_empty(mem, mem['battle'])

from docich.hanjuku.state.regions import flow as _flow
