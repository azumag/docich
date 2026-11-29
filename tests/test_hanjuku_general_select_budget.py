"""The castle general-list selection is bounded across a logical sortie.

A boss/attack order whose general row kept refusing A, or whose cursor bounced
between two rows, had no counter: ``general_list_hold`` only counted unreadable
or absent lists, so ``move=='here'`` + A reset nothing and the flow kept
pressing. The budget is keyed by the logical sortie, carried across an A:/I:
step re-issue, and backs the menu out with B,B (then the retry guard suppresses
the equivalent step until the world state changes).
"""
import pytest

from docich import hanjuku_policy as policy
from docich import hanjuku_reference as reference
from docich.hanjuku.flows import deploy, sortie_retry_guard
from docich.hanjuku.state.regions import plan as _plan_region, world as _world
from docich.hanjuku.strategy import orders as orders_module
from test_hanjuku_general_list_recovery import boss_site_memory, general_list

HOME_ROSTER = ['アルファルファ', 'ゼウス', 'ラズベリー', 'キャンディー',
               'ココット', 'リースリング', 'どうし', 'ピスタチオ',
               'キッシュ', 'クランベリー', 'アポロン', 'ヘスティア',
               'マスカット', 'シナモン', 'タルタル', 'アニス']


def chapter1_memory():
    return {'chapter': 1, 'tick': 500, 'active': '1-C1',
            'orders': {'1-C1': 'pending'},
            'card_stock': {'グリンボー': 59}}


def backout(actions):
    return (isinstance(actions, list) and len(actions) == 2
            and all(isinstance(a, dict) and a.get('buttons') == ['b']
                    for a in actions))


class Window:
    """A scrolling general list the cursor walks through, wrapping like the game.

    A real list longer than its window scrolls under a cursor pinned to the
    bottom row: the cursor's y does not change while the names do. This model
    reproduces that and the release-separated press runs the flow sends.
    """

    def __init__(self, names, rows=4):
        self.names = list(names)
        self.rows = rows
        self.cursor = 0

    def screen(self):
        top = max(0, min(self.cursor, len(self.names) - self.rows))
        return general_list(self.names[top:top + self.rows], row=self.cursor - top)

    def apply(self, actions, lose_at=None):
        pressed = 0
        for action in actions or ():
            if not isinstance(action, dict) or action.get('type') != 'pad':
                continue
            for button in action.get('buttons') or ():
                if button == 'down':
                    if lose_at is not None and pressed == lose_at:
                        pressed += 1
                        continue
                    self.cursor = (self.cursor + 1) % len(self.names)
                elif button == 'up':
                    if lose_at is not None and pressed == lose_at:
                        pressed += 1
                        continue
                    self.cursor = (self.cursor - 1) % len(self.names)
                pressed += 1


def select_through(mem, game, *, limit=40, lose_on_batch=False):
    """Drive observations like the bot until A or a backout; return the outcome."""
    lost = False
    for _ in range(limit):
        mem['tick'] += 1
        actions = policy.deploy_step(game.screen(), mem)
        if backout(actions):
            return 'backout', lost
        if actions == [policy.pad('a')]:
            return 'a', lost
        lose_at = None
        if lose_on_batch and not lost and isinstance(actions, list) and len(actions) > 1:
            lose_at, lost = 0, True
        game.apply(actions, lose_at=lose_at)
    return 'limit', lost


def test_a_repeating_confirm_backs_out_within_the_bound():
    mem = chapter1_memory()
    # 1-C1 sends ココット; the cursor is on him, so every observation is A.
    screen = general_list(['アルファルファ', 'ココット', 'ゼウス', 'ラズベリー'], row=1)
    actions = []
    for _ in range(40):
        mem['tick'] += 1
        actions = policy.deploy_step(screen, mem)
        if backout(actions):
            break
    watch = mem['general_select_watch']['1-C1']
    assert backout(actions)
    assert watch['confirm_miss'] == policy.GENERAL_SELECT_CONFIRM_MISS_LIMIT
    assert watch['state'] == 'exhausted'
    assert [r for r in mem['_records'] if r['decision'] == 'general_select_exhausted']


def test_two_alternating_cursor_rows_stop_on_the_switch_or_flip_bound():
    mem = chapter1_memory()
    names = ['ココット', 'ピスタチオ', 'キッシュ', 'クランベリー']
    actions = []
    for index in range(40):
        mem['tick'] += 1
        screen = general_list(names, row=index % 2)
        actions = policy.deploy_step(screen, mem)
        if backout(actions):
            break
    watch = mem['general_select_watch']['1-C1']
    assert backout(actions)
    assert (watch['target_switches'] >= policy.GENERAL_SELECT_TARGET_SWITCH_LIMIT
            or watch['direction_flips'] >= policy.GENERAL_SELECT_DIRECTION_FLIP_LIMIT)
    assert watch['state'] == 'exhausted'


def test_a_normal_sixteen_row_walk_does_not_trigger_the_budget():
    mem = boss_site_memory()
    mem.pop('general_list_scan', None)
    outcome, _ = select_through(mem, Window(HOME_ROSTER), limit=30)
    assert outcome == 'a'
    watch = mem['general_select_watch']['4-B2']
    assert watch['state'] == 'watching'
    assert watch['obs'] >= 16
    assert watch['obs'] <= watch['limit']
    assert watch['target_switches'] == 0
    assert not [r for r in mem['_records']
                if r['decision'] == 'general_select_exhausted']


@pytest.mark.parametrize('rows', [4, 8])
def test_a_target_at_the_end_survives_one_lost_input_on_the_move_batch(rows):
    """M2: a scroll or a lost press is not a reversal.

    The list has 17 names in a four- or eight-row window and the plan's
    general is last.
    One press of the release-separated move batch is dropped, so the cursor
    stops short; the old y-only check counted that as "moved back" and the
    scan's cursor name as an extra target switch (3 switches for one normal
    selection). The walk must still reach A without the budget firing.
    """
    names = [g for g in reference.GENERAL_STATS if g != 'しゅじんこう'][:17]
    mem, order = _off_chart_memory('A:x:Mabc')
    order['general'] = names[-1]
    outcome, lost = select_through(mem, Window(names, rows=rows), limit=30,
                                   lose_on_batch=True)
    assert lost is True
    assert outcome == 'a'
    watch = mem['general_select_watch']['6|オケアナ|セレーネ|attack']
    assert watch['state'] == 'watching'
    assert watch['target_switches'] == 0
    assert watch['direction_flips'] == 0
    assert watch['obs'] < watch['limit']
    assert not [r for r in mem['_records']
                if r['decision'] == 'general_select_exhausted']


def test_the_production_alternating_list_still_backs_out_within_nine_observations():
    """The same simulated game, with the real failure shape: no transition.

    Eight consecutive general-list observations alternate two names under the
    cursor and no A ever reaches the cards. The list must still be cut off.
    """
    mem = chapter1_memory()
    game = Window(['ココット', 'ピスタチオ', 'キッシュ', 'クランベリー'])
    for index in range(9):
        game.cursor = index % 2
        mem['tick'] += 1
        actions = policy.deploy_step(game.screen(), mem)
        if backout(actions):
            break
    else:
        raise AssertionError('the selection budget did not back out')
    watch = mem['general_select_watch']['1-C1']
    assert watch['state'] == 'exhausted'
    assert watch['target_switches'] >= policy.GENERAL_SELECT_TARGET_SWITCH_LIMIT
    assert [r for r in mem['_records']
            if r['decision'] == 'general_select_exhausted']


def test_the_first_unchanged_observation_after_a_is_the_transition_fade():
    """Optional 1: the implementation now matches the documented grace."""
    mem, _order = _off_chart_memory('A:x:Mabc')
    screen = general_list(['アルファルファ', 'ピスタチオ', 'ゼウス', 'ラズベリー'], row=1)
    assert policy.deploy_step(screen, mem) == [policy.pad('a')]
    key = '6|オケアナ|セレーネ|attack'
    watch = mem['general_select_watch'][key]
    for expected in (0, 1, 2):
        mem['tick'] += 1
        policy.deploy_step(screen, mem)
        assert watch['confirm_miss'] == expected
    mem['tick'] += 1
    assert backout(policy.deploy_step(screen, mem))
    assert watch['confirm_miss'] == policy.GENERAL_SELECT_CONFIRM_MISS_LIMIT


def _off_chart_memory(step):
    order = {'step': step, 'source': 'オケアナ', 'target': 'セレーネ',
             'purpose': 'attack', 'general': 'ピスタチオ', 'after': []}
    mem = {'chapter': 6, 'tick': 140000,
           'captured': ['オケアナ', 'カバルッサ', 'バビラリー', 'ダーラント'],
           'lost': [], 'card_stock': {'クースカン': 3, 'グリンボー': 40}}
    _plan_region(mem)['chart_plan'] = {'orders': [order]}
    _plan_region(mem)['active'] = step
    _plan_region(mem)['orders'] = {step: 'pending'}
    return mem, order


def test_an_equivalent_step_reissued_under_a_new_prefix_is_suppressed():
    mem, _order = _off_chart_memory('A:x:Mabc')
    screen = general_list(['アルファルファ', 'ピスタチオ', 'ゼウス', 'ラズベリー'], row=1)
    for _ in range(40):
        mem['tick'] += 1
        if backout(policy.deploy_step(screen, mem)):
            break
    assert _plan_region(mem)['orders']['A:x:Mabc'] == 'pending'
    assert [r for r in mem['_records'] if r['decision'] == 'general_select_exhausted']

    new, new_order = _off_chart_memory('A:y:Mabc')
    # Same world, same logical sortie: the existing ledger and the exhausted
    # selection watch carry across the re-issue.
    new.update({k: v for k, v in mem.items()
                if k in ('captured', 'lost', 'card_stock', 'world',
                         'equivalent_sortie_cancels', 'general_select_watch',
                         '_records')})
    _plan_region(new)['chart_plan']['orders'].append(new_order)
    _plan_region(new)['active'] = 'A:y:Mabc'
    _plan_region(new)['orders']['A:y:Mabc'] = 'pending'
    assert orders_module._ready(new_order, new) is False
    assert [r for r in new['_records']
            if r['decision'] == 'sortie_equivalent_suppressed']

    # A changed garrison is a material world change: release the suppression.
    _world(new)['garrison'] = {'オケアナ': ['ピスタチオ', 'ゼウス']}
    assert sortie_retry_guard._equivalent_cancel_suppressed(new_order, new) is False
    assert [r for r in new['_records']
            if r['decision'] == 'sortie_equivalent_released']
    # M4: the released attempt must not inherit the exhausted counters. Its
    # first observation moves or confirms instead of backing out again.
    new['tick'] += 1
    actions = policy.deploy_step(screen, new)
    assert not backout(actions)
    assert actions == [policy.pad('a')]
    assert new['general_select_watch']['6|オケアナ|セレーネ|attack']['state'] == 'watching'


def test_an_exhausted_off_chart_watch_is_rebuilt_when_the_step_returns():
    """M4: reaching deploy again means _ready passed under a changed world.

    The budget must not reuse the exhausted counters for that fresh attempt.
    """
    mem, order = _off_chart_memory('A:x:Mabc')
    screen = general_list(['アルファルファ', 'ピスタチオ', 'ゼウス', 'ラズベリー'], row=1)
    for _ in range(40):
        mem['tick'] += 1
        if backout(policy.deploy_step(screen, mem)):
            break
    key = '6|オケアナ|セレーネ|attack'
    assert mem['general_select_watch'][key]['state'] == 'exhausted'

    new_order = {**order, 'step': 'A:y:Mabc'}
    _plan_region(mem)['chart_plan']['orders'].append(new_order)
    _plan_region(mem)['active'] = 'A:y:Mabc'
    _plan_region(mem)['orders']['A:y:Mabc'] = 'pending'
    mem['tick'] += 3
    actions = policy.deploy_step(screen, mem)
    assert not backout(actions)
    assert actions == [policy.pad('a')]
    watch = mem['general_select_watch'][key]
    assert watch['step'] == 'A:y:Mabc'
    assert watch['state'] == 'watching'
    assert watch['obs'] == 1


def test_an_off_chart_selection_without_readable_endpoints_is_still_bounded():
    """Optional 4: no logical key falls back to the step instead of no budget.

    deploy_step's route gate cancels an order whose source is unreadable before
    the list, so this exercises the budget directly with that shape.
    """
    mem, order = _off_chart_memory('A:x:Mabc')
    order['source'] = ''            # the logical key needs both endpoints
    screen = general_list(['アルファルファ', 'ピスタチオ', 'ゼウス', 'ラズベリー'], row=1)
    for _ in range(45):
        mem['tick'] += 1
        if backout(deploy._general_select_budget(screen, mem, order)):
            break
    assert mem['general_select_watch']['A:x:Mabc']['state'] == 'exhausted'

    # Without a cross-step identity the same step coming back is terminal,
    # exactly like an on-chart step (no infinite backout loop).
    _plan_region(mem)['orders']['A:x:Mabc'] = 'pending'
    _plan_region(mem)['active'] = 'A:x:Mabc'
    mem['tick'] += 3
    assert deploy._general_select_budget(screen, mem, order) == [policy.pad('b'), policy.pad('b')]
    assert _plan_region(mem)['orders']['A:x:Mabc'] == 'failed'


def test_a_launched_order_drops_its_selection_watch():
    mem = chapter1_memory()
    screen = general_list(['アルファルファ', 'ココット', 'ゼウス', 'ラズベリー'], row=1)
    for _ in range(2):
        mem['tick'] += 1
        policy.deploy_step(screen, mem)
    assert mem.get('general_select_watch')
    _plan_region(mem)['orders']['1-C1'] = 'launched'
    mem['tick'] += 1
    policy.deploy_step(screen, mem)
    assert mem.get('general_select_watch') == {}


def test_a_step_reissued_under_a_new_prefix_keeps_the_counters():
    mem, order = _off_chart_memory('A:x:Mabc')
    screen = general_list(['アルファルファ', 'ピスタチオ', 'ゼウス', 'ラズベリー'], row=1)
    for _ in range(2):
        mem['tick'] += 1
        policy.deploy_step(screen, mem)
    key = '6|オケアナ|セレーネ|attack'
    assert mem['general_select_watch'][key]['obs'] == 2

    new = {**order, 'step': 'A:y:Mabc'}
    _plan_region(mem)['chart_plan']['orders'].append(new)
    _plan_region(mem)['active'] = 'A:y:Mabc'
    _plan_region(mem)['orders']['A:y:Mabc'] = 'pending'
    mem['tick'] += 1
    policy.deploy_step(screen, mem)
    watch = mem['general_select_watch'][key]
    assert watch['obs'] == 3
    assert watch['step'] == 'A:y:Mabc'


def test_our_own_backout_opens_a_new_visit_inside_the_tick_gap():
    """O2: B,B is the visit boundary even when re-entry is only 1-2 ticks later."""
    names = ['アルファルファ', 'ココット', 'ゼウス', 'ラズベリー']
    order = {'step': '1-C1', 'target': 'ボス', 'source': 'ホーム',
             'purpose': 'attack'}

    def spent_memory(closed):
        mem = chapter1_memory()
        _plan_region(mem)['orders'] = {'1-C1': 'pending'}
        mem['general_select_watch'] = {'1-C1': {
            'step': '1-C1', 'chapter': 1, 'obs': 40, 'confirm_miss': 0,
            'target_switches': 0, 'direction_flips': 0, 'unconfirmed_visits': 0,
            'a_streak': 0, 'last_action': 'hold', 'last_tick': 500,
            'first_tick': 400, 'state': 'watching', 'visit_closed': closed}}
        mem['tick'] = 501
        return mem

    kept = spent_memory(False)
    assert backout(deploy._general_select_budget(general_list(names, row=1), kept, order))
    assert kept['general_select_watch']['1-C1']['state'] == 'exhausted'

    closed = spent_memory(True)
    assert deploy._general_select_budget(general_list(names, row=1), closed, order) is None
    entry = closed['general_select_watch']['1-C1']
    assert entry['obs'] == 1 and entry['visit_closed'] is False


def test_a_card_screen_clears_the_previous_a_receipt():
    """M3: reaching the cards proves the list's A moved the flow."""
    from test_hanjuku_sortie_evidence import measured_card_select

    mem, order = _off_chart_memory('A:x:Mabc')
    order['cards'] = ()
    screen = general_list(['アルファルファ', 'ピスタチオ', 'ゼウス', 'ラズベリー'], row=1)
    key = '6|オケアナ|セレーネ|attack'
    assert policy.deploy_step(screen, mem) == [policy.pad('a')]
    watch = mem['general_select_watch'][key]
    watch.update(confirm_miss=2, target_switches=2)

    mem['tick'] += 1
    policy.deploy_step(measured_card_select(), mem)
    assert watch['confirm_miss'] == 0
    assert watch['target_switches'] == 0
    assert watch['last_action'] is None

    # The list re-entered after the cards is a fresh selection, not a missed A.
    mem['tick'] += 3
    assert policy.deploy_step(screen, mem) == [policy.pad('a')]
    assert watch['confirm_miss'] == 0
    assert watch['state'] == 'watching'
