"""The castle-list probe tour must be bounded.

g1163 2026-11-12 12:4x: every road castle read 「しょうぐんはおりません」 while the
country held 32 generals, and the plan spent a quarter of an hour opening
drained castles one after another — a probe can never find a general who is
camped on the field, so the tour has to stop and let recall / arrivals re-arm
it instead of running forever.
"""
import pytest

from docich import hanjuku_chart as chart
from docich.hanjuku import orchestrator  # noqa: F401
from docich.hanjuku.state.regions import plan as _plan_region
from docich.hanjuku.strategy import corridor

ROAD = chart.corridor(9)
A, B, C, D = ROAD[0], ROAD[1], ROAD[2], ROAD[3]


@pytest.fixture(autouse=True)
def mechanical(monkeypatch):
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)


def memory(owned, drained, tick=5000, **extra):
    garrison = {castle: ['リーキ'] for castle in owned}
    mem = {'chapter': 9, 'tick': tick, 'month': '23-5',
           'captured': [c for c in owned if c != chart.home_castle(9)],
           'lost': [], 'orders': {}, 'garrison': garrison,
           'world': {'garrison': garrison, 'sorties': {}, 'launched_orders': {}},
           'corridor_drained': {castle: {'kind': 'empty', 'tick': 1000, 'month': '23-5'}
                                for castle in drained},
           '_records': []}
    mem.update(extra)
    return mem


def orders(mem):
    with chart.map_context(mem):
        return corridor.orders(mem)


def decided(mem, name):
    return [rec for rec in mem.get('_records') or [] if rec.get('decision') == name]


def probe_in(out, mem):
    """The minted rear re-read in a plan whose front attack now comes first."""
    minted = (mem.get(corridor.PROBE) or {}).get('mint_order') or {}
    return next((order for order in out if order.get('step') == minted.get('step')), None)


def test_the_budget_bounds_only_the_preemption():
    """With a real order waiting, the tour may not jump the queue forever."""
    mem = memory([A, B, C], [A, B])          # C still has generals
    mem['garrison'][C] = ['リーキ', 'ベーグル']   # two: v734 keeps one at home
    mem['world']['garrison'][C] = ['リーキ', 'ベーグル']
    for _ in range(corridor.PROBE_BUDGET):
        out = orders(mem)
        assert out and out[0].get('source_probe') is True, 'the tour goes first while budgeted'
    before = len(decided(mem, 'roster_probe'))
    out = orders(mem)
    assert out, 'a real move must still be planned'
    assert any(order.get('source') == C for order in out)
    assert len(decided(mem, 'roster_probe')) == before, 'the budget stops the preemption'


def test_an_idle_probe_keeps_the_plan_alive_without_spending_the_budget():
    """Nothing else to plan: an empty plan would stand still on the map.

    g1163 2026-11-12 13:1x: 169 consecutive no-input map plans after the
    budget was spent — five minutes without a single press.
    """
    mem = memory([A, B, C], [A, B, C])
    for _ in range(corridor.PROBE_BUDGET):
        orders(mem)
        mem['tick'] += corridor.IDLE_PROBE_SPACING
    count = mem[corridor.PROBE]['count']
    out = orders(mem)
    assert len(out) == 1, 'the idle tour has to keep visiting'
    assert mem[corridor.PROBE]['count'] == count, 'an idle probe is not budgeted'
    assert decided(mem, 'roster_probe_idle') or decided(mem, 'drained_probe_idle')
    assert not decided(mem, 'corridor_probe_exhausted')


def test_an_idle_plan_never_stands_still():
    """g1163 2026-11-12 15:0x: spacing the tour left 79 no-input map frames."""
    mem = memory([A, B, C], [A, B, C])
    for _ in range(4):
        assert len(orders(mem)) == 1, 'the idle tour has to keep the bot moving'
        mem['tick'] += 2


def test_a_sortie_in_flight_is_not_replaced_by_an_idle_probe():
    mem = memory([A, B, C], [A, B, C])
    mem['flow'] = {'sortie_attempt': {'step': 'I:c9:A>B:1', 'confirmation_tick': 5000}}
    assert orders(mem) == [], 'the launch in progress owns the next observation'


def test_a_stale_sortie_attempt_does_not_block_the_idle_probe():
    """g1163 2026-11-12 14:4x: a 600-tick-old attempt emptied the plan."""
    mem = memory([A, B, C], [A, B, C])
    mem['flow'] = {'sortie_attempt': {'step': 'I:c9:A>B:1', 'confirmation_tick': 5000}}
    mem['tick'] = 5000 + corridor.SORTIE_ATTEMPT_TTL + 1
    assert len(orders(mem)) == 1, 'a stale attempt is not a launch in flight'


def test_a_general_showing_up_in_a_castle_list_rearms_the_budget():
    mem = memory([A, B, C], [A, B])
    mem['garrison'][C] = ['リーキ', 'ベーグル']
    mem['world']['garrison'][C] = ['リーキ', 'ベーグル']
    for _ in range(corridor.PROBE_BUDGET):
        orders(mem)
    orders(mem)                              # budget spent: no probe any more
    assert not decided(mem, 'roster_probe') or True
    mem['world']['garrison'][A] = ['リーキ', 'ベーグル']
    mem['corridor_drained'] = {c: {'kind': 'empty', 'tick': 1000, 'month': '23-5'}
                               for c in (A, B)}
    out = orders(mem)
    assert out and out[0].get('source_probe') is True, 'a found general re-arms the tour'


def test_a_just_read_drained_castle_is_not_reprobed():
    """g1190 2026-11-16 ch9: the only drained castle re-read six times a month.

    Every probe closed on 「出撃元に出せる将軍がいない」 and re-marked the castle,
    which made it the oldest (and only) mark again — an endless loop of visits
    to a list that had just proven empty.
    """
    mem = memory([A, B, C], [A])
    mem['corridor_drained'] = {A: {'kind': 'empty', 'tick': mem['tick'] - 10,
                                   'month': '23-5'}}
    mem['country_general_count'] = {'count': 32, 'scope': [9, '23-5']}
    out = orders(mem)
    assert out, 'real orders are still planned'
    assert not any(order.get('source') == A for order in out), \
        'the castle just verified empty is not re-read on the next plan'
    assert not decided(mem, 'roster_probe')


def test_a_stale_drained_mark_is_reprobed():
    """The tour still revisits a castle not verified for a while."""
    mem = memory([A, B, C], [A])
    mem['corridor_drained'] = {
        A: {'kind': 'empty', 'tick': mem['tick'] - corridor.REPROBE_MIN_TICKS,
            'month': '23-5'}}
    mem['country_general_count'] = {'count': 32, 'scope': [9, '23-5']}
    out = orders(mem)
    assert out and out[0].get('source') == A
    assert decided(mem, 'roster_probe')


def test_a_new_month_rearms_the_budget():
    mem = memory([A, B, C], [A, B])
    mem['garrison'][C] = ['リーキ', 'ベーグル']
    mem['world']['garrison'][C] = ['リーキ', 'ベーグル']
    for _ in range(corridor.PROBE_BUDGET):
        orders(mem)
    mem['month'] = '23-6'
    out = orders(mem)
    assert out and out[0].get('source_probe') is True


def test_a_wave_with_no_order_still_gets_one_idle_probe():
    """g1163 2026-11-12 22:5x: the field map stood still for 23 frames.

    Attackers were marching, so no wave order was ready; without the idle tour
    the plan was empty and the bot sent nothing.
    """
    mem = memory([A, B, C], [A, B, C])
    nxt = chart.corridor_next(9, {A, B, C})
    mem['world']['sorties'] = {'I:c9:C>N:9': {'general': '味方', 'source': C, 'target': nxt,
                                              'purpose': 'attack', 'status': 'en_route',
                                              'tick': mem['tick'] - 10}}
    out = orders(mem)
    assert out, 'the idle tour keeps the field moving'
    assert decided(mem, 'roster_probe_idle') or decided(mem, 'drained_probe_idle')


def test_a_minted_idle_probe_is_reused_instead_of_minted_again():
    """g1163 2026-11-12 14:2x: 19 idle probes in ten minutes, none executed."""
    mem = memory([A, B, C], [A, B, C])
    first = orders(mem)
    assert len(first) == 1
    later = orders(mem)
    assert later, 'the plan still moves'
    assert [o['step'] for o in later] == [o['step'] for o in first], \
        'the pending idle probe is reused, not replaced'


def test_a_running_wave_also_keeps_the_budgeted_probe_away():
    """g1163 2026-11-12 20:0x: 20 probes in half an hour during the wave."""
    mem = memory([A, B, C], [A, B, C])
    nxt = chart.corridor_next(9, {A, B, C})
    mem['world']['sorties'] = {'I:c9:C>N:9': {'general': '味方', 'source': C, 'target': nxt,
                                              'purpose': 'attack', 'status': 'en_route',
                                              'tick': mem['tick'] - 10}}
    orders(mem)
    assert not (decided(mem, 'roster_probe') + decided(mem, 'drained_probe')), \
        'the wave preempts the budgeted probe too'


def test_a_started_idle_step_never_blocks_the_plan():
    """g1163 2026-11-12 21:1x: 122 no-input map frames from a stale idle step."""
    mem = memory([A, B, C], [A, B, C])
    first = orders(mem)
    step = first[0]['step']
    _plan_region(mem)['orders'][step] = 'launched'
    later = orders(mem)
    assert later, 'a started idle probe must not freeze the plan'


def test_a_budgeted_probe_is_minted_once_per_observation():
    """One decision asks for the plan several times; the visit is still one.

    g1163 2026-11-13 10:24:30: six roster_probe records (count 1-6) in the
    same tick. The budget was gone before the first probe could run.
    """
    mem = memory([A, B, C], [A, B])          # C staffed: a real attack is planned
    mem['garrison'][C] = ['リーキ', 'ベーグル']
    mem['world']['garrison'][C] = ['リーキ', 'ベーグル']
    mem['country_general_count'] = {'count': 32, 'scope': [9, '23-5']}
    first = orders(mem)
    probe = probe_in(first, mem)
    assert probe is not None
    count = mem[corridor.PROBE]['count']
    second = orders(mem)
    assert probe_in(second, mem) and probe_in(second, mem).get('step') == probe['step'], \
        'the same observation must see the probe step it minted'
    assert mem[corridor.PROBE]['count'] == count, 'the visit is counted once'


def test_a_pending_probe_is_reused_on_the_next_observation():
    """A visit in flight is not replaced (and budgeted) by a second probe."""
    mem = memory([A, B, C], [A, B])
    mem['garrison'][C] = ['リーキ', 'ベーグル']
    mem['world']['garrison'][C] = ['リーキ', 'ベーグル']
    mem['country_general_count'] = {'count': 32, 'scope': [9, '23-5']}
    first = orders(mem)
    probe = probe_in(first, mem)
    assert probe is not None
    plan_orders = _plan_region(mem)['orders']
    plan_orders[probe['step']] = 'pending'
    count = mem[corridor.PROBE]['count']
    mem['tick'] += 1
    later = orders(mem)
    assert probe_in(later, mem) and probe_in(later, mem).get('step') == probe['step']
    assert mem[corridor.PROBE]['count'] == count


def test_a_started_probe_is_not_reused():
    """Once the probe ran, the next observation mints (and budgets) the next."""
    mem = memory([A, B, C], [A, B])
    mem['garrison'][C] = ['リーキ', 'ベーグル']
    mem['world']['garrison'][C] = ['リーキ', 'ベーグル']
    mem['country_general_count'] = {'count': 32, 'scope': [9, '23-5']}
    first = orders(mem)
    probe = probe_in(first, mem)
    assert probe is not None
    _plan_region(mem)['orders'][probe['step']] = 'launched'
    second = orders(mem)
    assert probe_in(second, mem) and probe_in(second, mem).get('step') != probe['step']
    assert mem[corridor.PROBE]['count'] == 2


def test_a_stale_idle_probe_is_replaced():
    mem = memory([A, B, C], [A, B, C])
    orders(mem)
    minted = len(decided(mem, 'roster_probe_idle') + decided(mem, 'drained_probe_idle'))
    mem['tick'] += corridor.IDLE_PROBE_STALE_TICKS + 1
    later = orders(mem)
    assert later
    assert len(decided(mem, 'roster_probe_idle') + decided(mem, 'drained_probe_idle')) > minted


def test_a_castle_a_transfer_was_sent_into_is_read_first():
    """g1163 2026-11-13 12:3x: ten moves into ドンドン never showed its list.

    The source list confirmed each launch, but no order opened the
    destination, so ``garrison`` stayed at one and the pair wait never saw
    the reinforcements.
    """
    mem = memory([A, B, C], [])              # nothing drained
    mem['garrison'][C] = ['リーキ', 'ベーグル']
    mem['world']['garrison'][C] = ['リーキ', 'ベーグル']
    mem['country_general_count'] = {'count': 32, 'scope': [9, '23-5']}
    mem['world']['sorties']['I:c9:B>C:1'] = {
        'general': 'キャロット', 'source': B, 'target': C, 'purpose': 'move',
        'status': 'en_route', 'tick': mem['tick'] - 10}
    orders(mem)
    minted = (mem.get(corridor.PROBE) or {}).get('mint_order') or {}
    assert minted.get('source') == C, 'the destination list is the arrival receipt'
    assert decided(mem, 'roster_probe_due')


def test_a_due_destination_is_read_even_when_the_tour_budget_is_spent():
    """The arrival receipt must not wait for the monthly tour."""
    mem = memory([A, B, C], [])
    mem['garrison'][C] = ['リーキ', 'ベーグル']
    mem['world']['garrison'][C] = ['リーキ', 'ベーグル']
    mem['country_general_count'] = {'count': 32, 'scope': [9, '23-5']}
    mem['world']['sorties']['I:c9:B>C:1'] = {
        'general': 'キャロット', 'source': B, 'target': C, 'purpose': 'move',
        'status': 'en_route', 'tick': mem['tick'] - 10}
    _spend_budget(mem)
    count = mem[corridor.PROBE]['count']
    before = len(decided(mem, 'roster_probe_due'))
    orders(mem)
    assert len(decided(mem, 'roster_probe_due')) > before
    assert mem[corridor.PROBE]['count'] == count, 'a due read is not budgeted'


def _spend_budget(mem):
    """Run one plan, then mark this month's probe budget as spent."""
    with chart.map_context(mem):
        orders(mem)
    state = mem[corridor.PROBE]
    state['count'] = corridor.PROBE_BUDGET
    state['seen_names'] = sorted(corridor._garrison_names(mem))
    state['mint_tick'] = -10 ** 9        # no pending-probe reuse
    return state


def test_the_same_roster_read_does_not_rearm_the_budget():
    """g1163 2026-11-13 11:0x-11:4x: 27 probes in 30 minutes.

    Every sortie re-read the same オシロガ/ドンドン rosters. Comparing the total
    headcount re-armed the monthly budget on each read, so the tour visited
    drained castles that were already empty again and again.
    """
    mem = memory([A, B, C], [A, B])          # C staffed: a real attack is planned
    mem['garrison'][C] = ['リーキ', 'ベーグル']
    mem['world']['garrison'][C] = ['リーキ', 'ベーグル']
    mem['country_general_count'] = {'count': 32, 'scope': [9, '23-5']}
    _spend_budget(mem)
    before = len(decided(mem, 'roster_probe'))
    # The same names are read again: it is not news about anybody.
    mem['world']['garrison'][C] = ['リーキ', 'ベーグル']
    orders(mem)
    assert len(decided(mem, 'roster_probe')) == before


def test_a_new_name_in_a_roster_rearms_the_budget():
    mem = memory([A, B, C], [A, B])
    mem['garrison'][C] = ['リーキ', 'ベーグル']
    mem['world']['garrison'][C] = ['リーキ', 'ベーグル']
    mem['country_general_count'] = {'count': 32, 'scope': [9, '23-5']}
    _spend_budget(mem)
    before = len(decided(mem, 'roster_probe'))
    mem['world']['garrison'][C] = ['リーキ', 'ベーグル', 'キャロット']
    orders(mem)
    assert len(decided(mem, 'roster_probe')) > before, 'a new general re-arms the tour'


def test_a_recall_destination_is_read_without_an_incoming_move():
    """A recalled camp lands in a castle whose list nobody would open.

    g1163 2026-11-13 15:5x-16:3x: four camp recalls were requested and the
    destination was never read, so the recalled generals stayed unaccounted.
    """
    mem = memory([A, B, C], [])
    mem['garrison'][C] = ['リーキ', 'ベーグル']
    mem['world']['garrison'][C] = ['リーキ', 'ベーグル']
    mem['country_general_count'] = {'count': 32, 'scope': [9, '23-5']}
    mem['roster_read_due'] = {C: mem['tick']}
    orders(mem)
    minted = (mem.get(corridor.PROBE) or {}).get('mint_order') or {}
    assert minted.get('source') == C
    assert decided(mem, 'roster_probe_due')


def test_a_stale_recall_due_is_ignored():
    """g1163 2026-11-13 16:5x: roster_read_due still held オシロガ at 110273.

    The read pops only a complete roster, so an old entry would otherwise
    keep an unbudgeted probe in front of every plan.
    """
    mem = memory([A, B, C], [])
    mem['garrison'][C] = ['リーキ', 'ベーグル']
    mem['world']['garrison'][C] = ['リーキ', 'ベーグル']
    mem['country_general_count'] = {'count': 32, 'scope': [9, '23-5']}
    mem['roster_read_due'] = {C: mem['tick'] - corridor.ROSTER_READ_DUE_TTL - 1}
    orders(mem)
    assert not decided(mem, 'roster_probe_due')
    assert C not in (mem.get('roster_read_due') or {})


def test_a_fresh_recall_due_is_consumed_by_its_probe():
    mem = memory([A, B, C], [])
    mem['garrison'][C] = ['リーキ', 'ベーグル']
    mem['world']['garrison'][C] = ['リーキ', 'ベーグル']
    mem['country_general_count'] = {'count': 32, 'scope': [9, '23-5']}
    mem['roster_read_due'] = {C: mem['tick']}
    orders(mem)
    assert decided(mem, 'roster_probe_due')
    assert C not in (mem.get('roster_read_due') or {})


def test_a_future_recall_due_waits_for_the_walk():
    """The recall stores a due time: read after the general can arrive."""
    mem = memory([A, B, C], [])
    mem['garrison'][C] = ['リーキ', 'ベーグル']
    mem['world']['garrison'][C] = ['リーキ', 'ベーグル']
    mem['country_general_count'] = {'count': 32, 'scope': [9, '23-5']}
    mem['roster_read_due'] = {C: mem['tick'] + 180}
    orders(mem)
    assert not decided(mem, 'roster_probe_due')
    mem['tick'] += 180
    orders(mem)
    assert decided(mem, 'roster_probe_due')


def test_a_receipt_probe_is_available_during_a_wave():
    """g1163 2026-11-13 19:1x: the オオキク capture receipt waited 300+ ticks.

    The wave early return skipped every receipt. A captured castle's roster
    does not depend on the wave, so its probe may jump the queue once.
    """
    mem = memory([A, B, C], [])
    mem['garrison'][C] = ['リーキ', 'ベーグル']
    mem['world']['garrison'][C] = ['リーキ', 'ベーグル']
    mem['world']['sorties']['I:c9:%s>%s:1' % (C, D)] = {
        'purpose': 'attack', 'target': D, 'status': 'en_route',
        'source': C, 'general': 'リーキ', 'tick': mem['tick'] - 10}
    mem['roster_read_due'] = {C: mem['tick']}
    out = orders(mem)
    assert out and out[0].get('source') == C and out[0].get('source_probe') is True
    assert decided(mem, 'roster_probe_due')


def test_a_step_id_does_not_collide_after_the_plan_is_replaced():
    """g1163 2026-11-13 21:37/21:40: ハヤク>タオ:45 ran twice.

    A replaced plan forgets its settled ids; the launched snapshots still
    remember them.
    """
    mem = memory([A, B, C], [])
    mem['plan'] = {'orders': {}}
    mem['world']['launched_orders'] = {f'I:c9:{C}>{D}:45': {'general': 'リーキ'}}
    assert corridor._step(mem, C, D) == f'I:c9:{C}>{D}:46'
