"""A collapsed army's refill may spend the month's balance (#4555).

g1190 2026-11-18 65-3: 9999G on hand yet the refill paid a single soldier
while recruit stayed deferred_army and the 29-general batch never ran. The
plan now records why it stopped at 0/1 (soldier_refill_plan), and a measured
army at or below half its refill target may rebuild from the balance,
keeping back only the house repair money.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich import hanjuku_policy as policy
from docich.hanjuku.flows import month as monthly
from docich.hanjuku.strategy import economy as e
from docich.hanjuku_screen import parse
from test_hanjuku_chart_bot import _short_recruit_memory, month_canvas


def memory(soldiers, **extra):
    mem = {'chapter': 6, 'month': '6-5',
           'soldiers_seen': soldiers, 'soldiers_seen_key': '6-5'}
    mem.update(extra)
    return mem


def shop(**extra):
    state = {'key': '6-5', 'items': [], 'merchant_done': True, 'egg': 'done',
             'soldiers': 80, 'soldiers_target': 80, 'soldiers_done': False,
             'reserve': 0, 'recruit_reserve': 0}
    state.update(extra)
    return state


def header(gold):
    return {'year': 6, 'month': 5, 'gold': gold}


def records(mem, kind):
    return [r for r in mem.get('_records') or [] if r['decision'] == kind]


def test_collapsed_refill_keeps_only_the_house_repair_money():
    mem = memory(20)
    state = shop(soldiers=30, reserve=100, hero_repair_reserve=50)
    e._limit_soldier_refill(mem, state, header(70))
    # 20 <= 50/2, collapsed: the 100G egg hold waits; only the 50G repair
    # money stays, so 70G - 50G refills twenty of the thirty planned.
    assert state['soldiers'] == 20
    assert state['soldiers_done'] is False


def test_the_same_holds_starve_a_non_collapsed_army():
    mem = memory(30)
    state = shop(soldiers=30, reserve=100, hero_repair_reserve=50)
    e._limit_soldier_refill(mem, state, header(70))
    # 30 > 50/2: the egg hold still binds and nothing is left to refill.
    assert state['soldiers'] == 0 and state['soldiers_done'] is True


def test_payment_releases_the_recruit_reserve_and_pending_cards():
    mem = memory(20)
    state = shop(soldiers=30, merchant_done=False,
                 items=[['フットバース', 9]], recruit_reserve=1450)
    e._limit_soldier_refill(mem, state, header(9999), payment=True)
    assert state['soldiers'] == 30 and state['soldiers_done'] is False


def test_payment_still_starves_when_the_army_is_not_collapsed():
    mem = memory(30)
    state = shop(soldiers=30, merchant_done=False,
                 items=[['フットバース', 9]], recruit_reserve=1450)
    e._limit_soldier_refill(mem, state, header(9999), payment=True)
    assert state['soldiers'] == 0 and state['soldiers_done'] is True


def test_the_small_plan_record_names_the_budget_clamp_once():
    mem = memory(48)
    state = shop(soldiers=30, reserve=50, hero_repair_reserve=49)
    e._limit_soldier_refill(mem, state, header(100))
    # 48 > 50/2, not collapsed: 100G - 50G egg - 49G repair leaves one soldier.
    assert state['soldiers'] == 1
    rows = records(mem, 'soldier_refill_plan')
    assert len(rows) == 1
    metric = rows[0]['observed_metric']
    assert metric['clamp'] == 'budget' and metric['cap'] == 1
    assert metric['gold'] == 100 and metric['soldiers'] == 48
    assert metric['need'] == 2 and metric['target'] == 50
    assert metric['egg_reserve'] == 50 and metric['repair_reserve'] == 49
    assert metric['collapsed_army'] is False
    e._limit_soldier_refill(mem, state, header(100))
    assert len(records(mem, 'soldier_refill_plan')) == 1  # signature dedup


def test_the_target_gap_record_shows_a_one_soldier_shortfall():
    mem = memory(49)
    state = shop(soldiers=30, egg='pending', reserve=9900)
    e._limit_soldier_refill(mem, state, header(9999))
    assert state['soldiers'] == 1   # 49 -> 50: one short of the target
    metric = records(mem, 'soldier_refill_plan')[0]['observed_metric']
    assert metric['clamp'] == 'target_gap' and metric['need'] == 1
    assert metric['collapsed_army'] is False


def test_an_enough_army_records_no_budget_reason():
    mem = memory(100)
    state = shop(soldiers=0)
    e._limit_soldier_refill(mem, state, header(9999))
    metric = records(mem, 'soldier_refill_plan')[0]['observed_metric']
    assert metric['clamp'] == 'enough' and metric['cap'] == 0


def test_the_recruit_branch_relaxes_its_soldier_clamp_when_collapsed():
    mem = memory(20)
    state = shop(reserve=100, hero_repair_reserve=50, recruit_reserve=1450)
    budget = monthly._month_soldier_budget(mem, state, header(9999), 9999)
    assert budget == 9999 - 50  # egg and recruit holds wait behind the rebuild


def test_the_recruit_branch_keeps_the_full_holds_when_not_collapsed():
    mem = memory(60)
    state = shop(reserve=100, hero_repair_reserve=50, recruit_reserve=1450)
    budget = monthly._month_soldier_budget(mem, state, header(9999), 9999)
    assert budget == 9999 - 100 - 50 - 1450


def test_a_collapsed_rebuild_never_eats_an_unaffordable_recovery_hold():
    mem = memory(20)
    state = shop(soldiers=30, reserve=45, egg='pending', egg_cost=50,
                 hero_repair_reserve=0)
    e._limit_soldier_refill(mem, state, header(45))
    # 45G cannot pay the 50G recovery this month: the accumulating hold is
    # not troop money even for a collapsed army.
    assert state['soldiers'] == 0 and state['soldiers_done'] is True


def test_a_collapsed_rebuild_may_pass_an_affordable_recovery_hold():
    mem = memory(20)
    state = shop(soldiers=30, reserve=50, egg='pending', egg_cost=50,
                 hero_repair_reserve=50)
    e._limit_soldier_refill(mem, state, header(170))
    # 170G can pay the 50G recovery this month, so the collapse rebuild may
    # use the balance ahead of the egg hold; only the repair money stays.
    assert state['soldiers'] == 30


def test_a_zero_plan_made_with_the_count_known_is_not_second_guessed():
    mem = memory(23)
    state = shop(soldiers=0, soldiers_target=0, soldiers_done=True,
                 variant='soldier_refill_only', reserve=0)
    e._limit_soldier_refill(mem, state, header(58))
    # No replan arming: the zero was sized with the count already known, so
    # it is a deliberate zero (budget or already-settled), not an unmeasured
    # placeholder.
    assert state['soldiers'] == 0 and state['soldiers_done'] is True
    assert not records(mem, 'soldier_refill_replanned')


def test_a_key_only_measurement_does_not_reopen_the_zero_plan():
    mem = memory(23)
    state = shop(soldiers=0, soldiers_target=0, soldiers_done=True,
                 variant='soldier_refill_only', reserve=0,
                 soldier_replan_after_measurement=True)
    e._limit_soldier_refill(mem, state, header(58))
    assert state['soldiers'] == 0 and state['soldiers_done'] is True
    assert not records(mem, 'soldier_refill_replanned')


def test_a_zero_plan_is_recomputed_after_the_months_count_is_measured():
    identity = {'game': 'hanjuku-hero', 'generation': 6,
                'runtime_id': 'collapse-test', 'lease_id': 'collapse-test'}
    mem = memory(23, _run_identity=dict(identity),
                 soldiers_seen_scope=[dict(identity), 6, '6-5'])
    state = shop(soldiers=0, soldiers_target=0, soldiers_done=True,
                 variant='soldier_refill_only', reserve=0,
                 soldier_replan_after_measurement=True)
    e._limit_soldier_refill(mem, state, header(58))
    assert state['soldiers'] == 27
    assert state['soldiers_done'] is False
    rec = records(mem, 'soldier_refill_replanned')[-1]
    assert rec['observed_metric']['before'] == 0
    assert rec['observed_metric']['after'] == 27


def _held_zero_plan(gold, count):
    """A month whose count was read before the plan, zeroed by the egg hold."""
    identity = {'game': 'hanjuku-hero', 'generation': 6,
                'runtime_id': 'release-test', 'lease_id': 'release-test'}
    mem = {'chapter': 3, 'month': '1-7', '_run_identity': dict(identity),
           'egg_uses': {'ゼウス': 1, 'どうし': 1},
           'soldiers_seen': count, 'soldiers_seen_key': '1-7',
           'soldiers_seen_scope': [dict(identity), 3, '1-7']}
    screen = parse(month_canvas(gold, on='たまごのかいふく'))
    state = e._soldier_refill_plan(mem, screen.header, '1-7')
    assert state['soldiers'] == 0 and state['soldiers_done'] is True
    assert state['reserve'] == gold
    assert not state.get('soldier_replan_after_measurement')
    return mem, state


def test_recovery_not_needed_reopens_a_zero_plan_made_with_the_count_known():
    # g1506 2-10: 23 soldiers, 58G, egg hold -> not needed -> closed unbought.
    mem, state = _held_zero_plan(58, 23)
    assert policy.month_step(parse(month_canvas(58, on='たまごのかいふく')), mem) == [policy.pad('a')]
    screen = parse(month_canvas(58, on='たまごのかいふく'))
    screen.text += 'おはらいのひつようなたまごはありませんぞ'
    policy.month_step(screen, mem)
    assert state['egg'] == 'not_needed' and state['reserve'] == 0
    policy.month_step(parse(month_canvas(58, on='へいしほじゅう')), mem)
    assert state['soldiers'] == 27 and state['soldiers_done'] is False
    assert records(mem, 'soldier_refill_replanned')[-1]['observed_metric']['after'] == 27


def test_a_released_hold_replans_once_and_leaves_the_recruit_trim_alone():
    mem, state = _held_zero_plan(58, 23)
    e._release_egg_reserve(state)
    state['egg'] = 'not_needed'
    head = {'year': 1, 'month': 7, 'gold': 58}
    e._limit_soldier_refill(mem, state, head)
    assert state['soldiers'] == 27
    state['soldiers'] = 8  # the recruit fee trims the plan afterwards
    e._limit_soldier_refill(mem, state, head)
    assert state['soldiers'] == 8
    assert len(records(mem, 'soldier_refill_replanned')) == 1


def test_a_release_does_not_reopen_a_finished_or_unrelated_zero():
    for extra in ({'refill_outcome': 'cancelled'}, {'reserve': 0},
                  {'variant': 'chart'}, {'soldier_receipt': {'status': 'paid'}}):
        _, state = _held_zero_plan(58, 23)
        state.update(extra)
        e._release_egg_reserve(state)
        assert state['reserve'] == 0
        assert not state.get('soldier_replan_after_release'), extra


def test_release_after_egg_and_recruit_holds_buys_after_the_recruit():
    # g1506 4-1: 37 soldiers read first, 71G, 50G egg + 21G recruit -> zero;
    # no recovery needed, the recruit takes its 50G (15G left after wages).
    identity = {'game': 'hanjuku-hero', 'generation': 6,
                'runtime_id': 'release-test', 'lease_id': 'release-test'}
    mem = _short_recruit_memory()
    mem.update({'chapter': 3, '_run_identity': dict(identity), 'egg_uses': {'ゼウス': 1},
                'soldiers_seen': 37, 'soldiers_seen_key': '1-7',
                'soldiers_seen_scope': [dict(identity), 3, '1-7'],
                # the national status was read first, as in the real month
                'country_general_count': {'identity': dict(identity), 'count': 2,
                                          'scope': [3, '1-7']}})
    mem['recruit_roster']['chapter'] = 3
    for income in mem['castle_income'].values():
        income['chapter'] = 3
    screen = parse(month_canvas(71, on='たまごのかいふく'))
    state = e._soldier_refill_plan(mem, screen.header, '1-7')
    assert (state['reserve'], state['recruit_reserve'], state['soldiers']) == (50, 21, 0)
    assert policy.month_step(screen, mem) == [policy.pad('a')]
    not_needed = parse(month_canvas(71, on='たまごのかいふく'))
    not_needed.text += 'おはらいのひつようなたまごはありませんぞ'
    policy.month_step(not_needed, mem)
    policy.month_step(parse(month_canvas(71, on='しょうぐんぼしゅう')), mem)
    assert state['soldiers'] == 13 and state['soldiers_done'] is False
    assert e._recruit_spare_after_necessities(mem, state, 71)[0] is True
    assert monthly._flow(mem)['month_sub']['kind'] == 'recruit'
    state.update(recruit='done', recruit_reserve=0)  # as the paid recruit settles
    after = parse(month_canvas(15, on='へいしほじゅう')).header
    assert monthly._month_soldier_budget(mem, state, after, 15) >= 13
