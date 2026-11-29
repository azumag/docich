"""The castle general-list selection is bounded across a logical sortie.

A boss/attack order whose general row kept refusing A, or whose cursor bounced
between two rows, had no counter: ``general_list_hold`` only counted unreadable
or absent lists, so ``move=='here'`` + A reset nothing and the flow kept
pressing. The budget is keyed by the logical sortie, carried across an A:/I:
step re-issue, and backs the menu out with B,B (then the retry guard suppresses
the equivalent step until the world state changes).
"""
from docich import hanjuku_policy as policy
from docich.hanjuku.flows import sortie_retry_guard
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
    # One cursor row per observation: the walk itself, not a selection loop.
    for index in range(len(HOME_ROSTER)):
        mem['tick'] += 1
        actions = policy.deploy_step(
            general_list(HOME_ROSTER[index:index + 4], row=0), mem)
        assert not backout(actions)
    mem['tick'] += 1
    assert not backout(policy.deploy_step(general_list(HOME_ROSTER[0:4], row=0), mem))
    watch = mem['general_select_watch']['4-B2']
    assert watch['state'] == 'watching'
    assert watch['obs'] >= 16
    assert watch['obs'] <= watch['limit']
    assert not [r for r in mem['_records']
                if r['decision'] == 'general_select_exhausted']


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
    # Same world, same logical sortie: the existing ledger carries the cancel.
    new.update({k: v for k, v in mem.items()
                if k in ('captured', 'lost', 'card_stock', 'world',
                         'equivalent_sortie_cancels', '_records')})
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
