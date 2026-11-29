"""Unknown army totals are inspected without paying; actual zero gets a refill."""
from copy import deepcopy
import json

import pytest

from docich import hanjuku_policy as p
from docich.hanjuku.flows import month as monthly
from docich.hanjuku.strategy import economy
from docich.hanjuku_screen import parse
from test_hanjuku_chart_bot import month_canvas
from test_hanjuku_soldier_receipts import quantity

IDENTITY = {'game':'hanjuku-hero','runtime_id':'g745-18f84db7',
            'generation':745,'lease_id':'4abd000e-9826-4033-984b-ac6432655332'}


def memory(gold=72):
    return {'chapter':2,'month':'1-8','gold':gold,'_run_identity':deepcopy(IDENTITY),
            'shop':{'key':'1-8','items':[],'merchant_done':True,'gold_start':gold,
                    'soldiers':0,'soldiers_target':0,'soldiers_done':True,
                    'soldiers_from_gold':True,'egg':'done','reserve':0,
                    'recruit':'check','recruit_priority':True,'recruit_reserve':42,
                    'chikujou':'skipped'}}


def screen(gold=72, on='へいしほじゅう'):
    return parse(month_canvas(gold, month=8, on=on))


def chapterless_quantity():
    s = quantity(gold=72)
    s.text += 'のさゆうでケタがじょうげですうちがかわりますぞ'
    return s


def chapterless_memory():
    mem = memory()
    mem.update(chapter=None, resume_chapter_pending=True)
    mem['shop'].update(soldiers=21, soldiers_done=False, recruit='deferred_roster')
    return mem


def test_chapterless_resume_cancels_refill_without_payment_and_does_not_reopen():
    mem = chapterless_memory()
    for _ in range(3):
        assert p.month_step(chapterless_quantity(), mem) == [p.pad('b')]
        mem = json.loads(json.dumps(mem))
    assert p.month_step(chapterless_quantity(), mem) == []
    assert mem['shop']['soldiers_done'] is True
    assert mem['shop']['refill_outcome'] == 'unverified'
    assert not mem['shop'].get('soldier_receipt')
    assert mem.get('soldiers_seen') is None and mem['chapter'] is None
    assert p.month_step(screen(), mem) != [p.pad('a')]
    assert mem['shop']['soldiers_done'] is True


@pytest.mark.parametrize('block', ['header', 'wrong_month', 'identity', 'not_resume',
                                  'receipt', 'sub', 'prompt', 'changed_run'])
def test_chapterless_cancel_requires_current_unambiguous_unpaid_editor(block):
    mem = chapterless_memory()
    s = chapterless_quantity()
    if block == 'header': s.header = None
    elif block == 'wrong_month': mem['month'] = '1-7'
    elif block == 'identity': mem['_run_identity']['lease_id'] = ''
    elif block == 'not_resume': mem.pop('resume_chapter_pending')
    elif block == 'receipt': mem['shop']['soldier_receipt'] = {'status': 'pending'}
    elif block == 'sub': _flow(mem)['month_sub'] = {'kind': 'egg'}
    elif block == 'prompt': s.text = 'じゅうじキー'
    elif block == 'changed_run':
        mem['shop']['chapterless_refill_cancel'] = {
            'identity': dict(IDENTITY, lease_id='different'), 'key': '1-8', 'presses': 0}
    assert p.quantity_step(s, mem, soldiers=True) == []
    assert not mem['shop'].get('refill_outcome')
    if block != 'changed_run':
        assert 'chapterless_refill_cancel' not in mem['shop']


def observe_count(mem, count, gold=72):
    s=quantity(gold=gold);s.text+='へいしすうは'+str(count)+'めいです'
    p.observe_events(s,mem)
    return s


@pytest.mark.parametrize('gold',[0,30,72])
def test_zero_purchase_plan_still_opens_a_free_count_check(gold):
    mem=memory(gold)
    assert p.month_step(screen(gold),mem)==[p.pad('a')]
    assert _flow(mem)['army_count_check']['stage']=='requested'
    assert not mem['shop'].get('soldier_receipt')
    # Same parent still present must never receive a second A confirmation.
    for _ in range(3):assert p.month_step(screen(gold),mem)==[]
    assert p.month_step(screen(gold),mem)==[p.pad('b')]
    assert _flow(mem)['army_count_check']['result']=='unverified'
    assert mem.get('soldiers_seen') is None


def test_read_zero_cancels_inspection_then_replaces_adjusted_zero_with_affordable_army():
    mem=memory()
    p.month_step(screen(),mem)
    s=observe_count(mem,0)
    assert p.month_step(s,mem)==[p.pad('b')]
    assert _flow(mem)['army_count_check']['result']=='measured'
    assert not mem['shop'].get('soldier_receipt')
    assert mem['shop']['soldiers']==50  # 72G, no wage floor
    assert mem['shop']['recruit']=='deferred_army'
    assert mem['shop']['recruit_reserve']==0
    assert p.month_step(screen(),mem)==[p.pad('a')]
    assert mem['soldiers_seen']==0  # a new A is not a purchase receipt


def test_a_positive_total_is_not_replaced_by_zero_or_a_refill():
    mem=memory();p.month_step(screen(),mem)
    assert p.month_step(observe_count(mem,60),mem)==[p.pad('b')]
    assert mem['soldiers_seen']==60 and mem['shop']['soldiers']==0
    assert not mem['shop'].get('soldier_receipt')
    assert economy._soldier_count_current(mem,screen().header)


@pytest.mark.parametrize('count',[None,True,-1])
def test_unread_editor_never_confirms_its_displayed_quantity(count):
    mem=memory();p.month_step(screen(),mem)
    if count is not None:mem['soldiers_seen']=count
    for _ in range(3):assert p.quantity_step(quantity(),mem,soldiers=True)==[]
    mem=json.loads(json.dumps(mem))
    assert p.quantity_step(quantity(),mem,soldiers=True)==[p.pad('b')]
    assert _flow(mem)['army_count_check']['result']=='unverified'
    assert not mem['shop'].get('soldier_receipt')
    assert mem.get('soldiers_seen') is count


@pytest.mark.parametrize('change',['month','chapter','lease','unscoped'])
def test_historical_even_same_month_count_does_not_skip_current_check(change):
    mem=memory();observe_count(mem,60)
    if change=='month':mem['soldiers_seen_key']='1-7'
    elif change=='chapter':mem['soldiers_seen_scope'][1]=1
    elif change=='lease':mem['soldiers_seen_scope'][0]['lease_id']='foreign'
    else:mem.pop('soldiers_seen_scope')
    assert p.month_step(screen(),mem)==[p.pad('a')]
    assert 'soldiers_seen_key' not in mem


def test_no_runtime_identity_or_header_cannot_bind_a_count_inspection():
    mem=memory();mem.pop('_run_identity')
    assert monthly._month_army_count_check(screen(),mem,mem['shop']) is None
    s=screen();s.header=None
    assert monthly._month_army_count_check(s,memory(),{}) is None


@pytest.mark.parametrize('gold,reserve,repair,wages,expected',[(45,15,0,30,45),(100,50,0,30,50),
                                                           (100,50,50,30,50),(70,0,0,62,50),
                                                           (500,50,0,30,99)])
def test_zero_refill_keeps_repair_and_the_shortfall_floor_ahead_of_the_egg(
        monkeypatch,gold,reserve,repair,wages,expected):
    # Owner (2026-10-14): a soldier refill does not reserve the whole measured
    # payroll, only the documented month-end shortfall floor. Owner
    # (2026-10-17): twenty or fewer soldiers are refilled before the egg hold.
    mem=memory(gold);observe_count(mem,0,gold)
    shop=mem['shop'];shop.update(reserve=reserve,hero_repair_reserve=repair)
    monkeypatch.setattr(economy,'_egg_recovery_wage_floor',lambda m:wages)
    economy._low_army_refill(mem,shop,screen(gold).header)
    assert shop['soldiers']==expected
    assert shop['reserve']==reserve  # waits, not released or paid
    assert not shop.get('soldier_receipt')


@pytest.mark.parametrize('block',['payment','ritual','unverified_recruit'])
def test_live_or_unverified_transaction_is_never_rewritten(block):
    mem=memory();observe_count(mem,0);shop=mem['shop']
    if block=='payment':shop['soldier_receipt']={'status':'pending'}
    elif block=='ritual':_flow(mem)['month_sub']={'kind':'egg'}
    elif block=='unverified_recruit':shop['recruit']='unverified'
    else:shop.update(merchant_done=False,items=[['未測定',1]])
    before=deepcopy(shop)
    economy._low_army_refill(mem,shop,screen().header)
    assert shop==before


def test_inspection_exit_must_reach_quiet_parent_before_any_refill_confirmation():
    mem=memory();mem['shop'].update(soldiers=24,soldiers_done=False)
    p.month_step(screen(),mem)
    q=observe_count(mem,0)
    assert p.month_step(q,mem)==[p.pad('b')]
    for _ in range(3):assert p.quantity_step(q,mem,soldiers=True)==[p.pad('b')]
    for _ in range(5):assert p.quantity_step(q,mem,soldiers=True)==[]
    assert not mem['shop'].get('soldier_receipt')
    assert p.month_step(screen(),mem)==[p.pad('a')]
    assert _flow(mem)['army_count_check']['stage']=='measured'


@pytest.mark.parametrize('value',[None,True,-1,'bad',10000])
def test_corrupt_saved_read_budget_cannot_refill_or_confirm(value):
    mem=memory();p.month_step(screen(),mem)
    _flow(mem)['army_count_check']['quantity_reads']=value
    assert p.quantity_step(quantity(),mem,soldiers=True)==[p.pad('b')]
    assert _flow(mem)['army_count_check']['result']=='unverified'
    assert not mem['shop'].get('soldier_receipt')


def test_measured_empty_army_gets_a_plan_even_before_a_future_chart_purchase(monkeypatch):
    mem=memory();observe_count(mem,0);mem.pop('shop')
    monkeypatch.setattr(economy,'_charted_purchase_ahead',lambda *a:True)
    monkeypatch.setattr(p.chart,'purchase_for',lambda *a:None)
    shop=economy._plan(mem,screen().header)
    assert shop is not None
    economy._low_army_refill(mem,shop,screen().header)
    assert shop['soldiers']==50 and shop['soldiers_done'] is False


def test_real_policy_snapshot_distinguishes_unread_stock_from_zero_purchase_plan():
    from pathlib import Path
    d=json.loads((Path(__file__).parent/'fixtures/hanjuku/g745-unread-army-plan.json').read_text())
    assert d['soldiers_seen'] is None and d['soldiers_seen_key'] is None
    assert d['shop']['soldiers']==0 and d['shop']['soldiers_done'] is True
    assert d['kind']=='read_only_policy_snapshot_not_an_observed_army_total'


def test_reopened_unread_editor_and_corrupt_stage_cannot_pay_old_plan():
    for stage in ('unverified','unexpected'):
        mem=memory();p.month_step(screen(),mem)
        mem['shop'].update(soldiers=24,soldiers_done=False)
        _flow(mem)['army_count_check']['stage']=stage
        assert p.quantity_step(quantity(),mem,soldiers=True)==[p.pad('b')]
        assert not mem['shop'].get('soldier_receipt')


def test_unknown_digit_cannot_collapse_to_a_fresh_zero_count():
    from docich.hanjuku_font import TextLine, UNKNOWN
    mem=memory();s=quantity()
    text='へいしすうは0'+UNKNOWN+'めいです'
    s.lines.append(TextLine(135,tuple((24+i*8,c) for i,c in enumerate(text))))
    s.text+='へいしすうは0めいです'  # known-only text hides the unread digit
    p.observe_events(s,mem)
    assert mem.get('soldiers_seen') is None
    assert not economy._soldier_count_current(mem,s.header)
    assert mem['soldiers_seen_basis']=='unread_total'


def test_conflicting_total_rows_invalidate_freshness_without_claiming_zero():
    mem=memory();observe_count(mem,60)
    s=quantity();s.text+='へいしすうは0めいですへいしすうは60めいです'
    p.observe_events(s,mem)
    assert mem['soldiers_seen']==60  # history only
    assert not economy._soldier_count_current(mem,s.header)


@pytest.mark.parametrize('invalid',['unknown','multiple'])
@pytest.mark.parametrize('persist',[False,True])
def test_reentered_quantity_cannot_pay_after_measured_total_is_invalidated(invalid,persist):
    from docich.hanjuku_font import TextLine, UNKNOWN
    mem=memory();p.month_step(screen(),mem)
    assert p.month_step(observe_count(mem,0),mem)==[p.pad('b')]
    assert p.month_step(screen(),mem)==[p.pad('a')]
    state=deepcopy(_flow(mem)['army_count_check'])
    q=quantity(gold=72)
    q.lines[0]=TextLine(199,tuple((24+i*8,ch) for i,ch in enumerate('かわりますぞ'))
                        +((216,'4'),(224,'2')))
    text=('へいしすうは0'+UNKNOWN+'めいです' if invalid=='unknown' else
          'へいしすうは0めいですへいしすうは60めいです')
    q.lines.append(TextLine(135,tuple((24+i*8,ch) for i,ch in enumerate(text))))
    q.text+='へいしすうは0めいです' if invalid=='unknown' else text
    p.observe_events(q,mem)
    assert not economy._soldier_count_current(mem,q.header)
    if persist:mem=json.loads(json.dumps(mem))
    assert p.quantity_step(q,mem,soldiers=True)==[p.pad('b')]
    assert _flow(mem)['army_count_check']['result']=='unverified'
    assert _flow(mem)['army_count_check']['observations']==state['observations']
    assert not mem['shop'].get('soldier_receipt')
    for _ in range(7):
        assert p.quantity_step(q,mem,soldiers=True) in ([],[p.pad('b')])
    p.month_step(screen(),mem)
    assert _flow(mem)['army_count_check']['stage']=='unverified'
    assert mem['shop']['soldiers_done'] is True
    assert not mem['shop'].get('soldier_receipt')


def test_invalidated_total_at_quiet_parent_does_not_reopen_a_paid_refill():
    mem=memory();p.month_step(screen(),mem)
    p.month_step(observe_count(mem,0),mem)
    p.month_step(screen(),mem)
    mem.pop('soldiers_seen_key');mem.pop('soldiers_seen_scope')
    p.month_step(screen(),mem)
    assert _flow(mem)['army_count_check']['stage']=='unverified'
    assert mem['shop']['soldiers_done'] is True
    assert not mem['shop'].get('soldier_receipt')


def test_measured_refill_request_cannot_repeat_a_on_the_delayed_parent():
    mem=memory();p.month_step(screen(),mem)
    p.month_step(observe_count(mem,0),mem)
    assert p.month_step(screen(),mem)==[p.pad('a')]
    assert monthly.army_count_owned(mem)
    for _ in range(3):assert p.month_step(screen(),mem)==[]
    assert p.month_step(screen(),mem)==[p.pad('b')]
    assert not mem['shop'].get('soldier_receipt')


def test_measured_refill_request_owns_unread_frames_before_payment():
    from docich.hanjuku_bot import decide
    from test_hanjuku_chart_bot import Canvas
    mem=memory();p.month_step(screen(),mem)
    p.month_step(observe_count(mem,0),mem);p.month_step(screen(),mem)
    frame=Canvas((0,0,0)).frame()
    state={'policy':mem,'phase':'transition','no_input_streak':1000,
           'no_input_frames':[frame.digest()]}
    actions,out=decide(frame,state,run_identity=IDENTITY)
    assert actions==[]
    assert not any(r['decision']=='no_input_fallback' for r in out['_records'])
    assert not out['policy']['shop'].get('soldier_receipt')


@pytest.mark.parametrize('kind',['unknown','battle'])
def test_unread_refill_request_ends_without_reopening_on_quiet_return(kind):
    from docich.hanjuku_screen import Screen
    mem=memory();p.month_step(screen(),mem)
    p.month_step(observe_count(mem,0),mem);p.month_step(screen(),mem)
    unknown=Screen(kind=kind,lines=[],text='',hand=None)
    if kind=='unknown':
        for _ in range(3):assert monthly.army_count_pending_step(unknown,mem)==[]
        assert monthly.army_count_pending_step(unknown,mem)==[p.pad('b')]
    else:
        assert monthly.army_count_pending_step(unknown,mem) is None
    assert mem['shop']['soldiers_done'] is True
    p.month_step(screen(),mem)
    assert _flow(mem)['army_count_check']['stage']=='unverified'
    assert mem['shop']['soldiers_done'] is True
    assert not mem['shop'].get('soldier_receipt')


@pytest.mark.parametrize('old_state',[None,True,{'scope':['foreign'],'stage':'measured'}])
def test_hotload_inside_an_unknown_editor_starts_an_inspection_without_payment(old_state):
    mem=memory();mem['shop'].update(soldiers=24,soldiers_done=False)
    _flow(mem)['army_count_check']=old_state
    for _ in range(3):assert p.quantity_step(quantity(),mem,soldiers=True)==[]
    assert p.quantity_step(quantity(),mem,soldiers=True)==[p.pad('b')]
    assert not mem['shop'].get('soldier_receipt')


def test_corrupt_closing_result_cannot_become_a_measured_total():
    mem=memory();p.month_step(screen(),mem)
    _flow(mem)['army_count_check'].update(stage='closing');_flow(mem)['army_count_check'].pop('result',None)
    monthly._month_army_count_check(screen(),mem,mem['shop'])
    assert _flow(mem)['army_count_check']['stage']=='unverified'
    assert mem.get('soldiers_seen') is None


def test_native_count_intro_a_only_opens_editor_then_inspection_uses_b():
    from pathlib import Path
    from docich.hanjuku_pixels import read_png
    root=Path(__file__).parent/'fixtures/hanjuku'
    d=json.loads((root/'g741-army-count-evidence.json').read_text())
    frames={}
    for e in d['evidence']:
        frame=read_png(root/e['fixture'])
        assert frame.digest()==e['rgb_sha256']==e['decision']['frame_sha256']
        uid=int(e['decision']['decision_id'].rsplit(':',1)[1]);frames[uid]=parse(frame)
    # Original A at the count question did not pay; editor still shows131G.
    e=next(e for e in d['evidence'] if e['decision']['decision_id'].endswith(':7458'))
    assert any(r['buttons']==['a'] and r['decision_id']==e['decision']['decision_id']
               and r['decision_frame_sha256']==r['frame_sha256']==e['rgb_sha256']
               for r in e['input_receipts'])
    assert frames[7458].header['gold']==frames[7460].header['gold']==131
    mem=memory(131);mem.update(month='2-2',_run_identity={k:e['decision'][k]
                             for k in ('game','runtime_id','generation','lease_id')})
    mem['shop']['key']='2-2'
    p.observe_events(frames[7458],mem)
    assert mem['soldiers_seen']==0
    assert monthly._month_army_count_check(frames[7458],mem,mem['shop'])==[p.pad('a')]
    for _ in range(3):assert monthly._month_army_count_check(frames[7458],mem,mem['shop'])==[]
    assert p.quantity_step(frames[7460],mem,soldiers=True)==[p.pad('b')]
    assert not mem['shop'].get('soldier_receipt')
    assert _flow(mem)['army_count_check']['result']=='measured'
    # Original7460 used A and paid1G; the new B above is counterfactual,
    # not a naturally accepted cancellation or purchase receipt.


def test_finished_recruitment_receipt_is_kept_while_remaining_cash_refills_zero_army():
    mem=memory(100);observe_count(mem,0,100);shop=mem['shop']
    shop.update(recruit='done',recruit_receipt={'payment_verified':True,'cost':50})
    economy._low_army_refill(mem,shop,screen(100).header)
    assert shop['soldiers']==50 and shop['soldiers_done'] is False
    assert shop['recruit']=='done' and shop['recruit_receipt']=={'payment_verified':True,'cost':50}
    assert not shop.get('soldier_receipt')


def test_unread_header_cannot_confirm_a_runtime_editor_even_with_old_digits():
    mem=memory();mem['shop'].update(soldiers=24,soldiers_done=False)
    q=quantity();q.header=None
    assert p.quantity_step(q,mem,soldiers=True)==[]
    assert not mem['shop'].get('soldier_receipt')


def test_unread_pending_check_owns_input_and_cannot_become_a_blind_purchase():
    from docich.hanjuku_screen import Screen
    mem=memory();p.month_step(screen(),mem)
    unknown=Screen([],None,'',kind='unknown')
    for _ in range(3):assert monthly.army_count_pending_step(unknown,mem)==[]
    for _ in range(3):assert monthly.army_count_pending_step(unknown,mem)==[p.pad('b')]
    for _ in range(5):assert monthly.army_count_pending_step(unknown,mem)==[]
    assert monthly.army_count_owned(mem)
    assert not mem['shop'].get('soldier_receipt')


def test_orchestrator_does_not_fallback_to_a_on_a_frozen_unread_count_check():
    from docich.hanjuku_bot import decide
    from test_hanjuku_chart_bot import Canvas
    frame=Canvas((0,0,0)).frame()
    mem=memory();p.month_step(screen(),mem)
    _flow(mem)['army_count_check'].update(stage='closing',result='unverified',exit_presses=4)
    state={'policy':mem,'phase':'transition','no_input_streak':1000,
           'no_input_frames':[frame.digest()]}
    actions,out=decide(frame,state,run_identity=IDENTITY)
    assert actions==[]
    assert not any(r['decision']=='no_input_fallback' for r in out['_records'])


def test_skipped_egg_priority_does_not_cancel_the_measured_zero_army_refill():
    # g747 2-4 (#2116): a skipped recovery must not zero/rearm the refill
    # every frame and loop through month exit. Owner (2026-10-15): once
    # recovery is skipped, its hold may fund necessary troops, not only the
    # spare cash left after holding recovery money that cannot be spent.
    mem=memory()
    p.month_step(screen(),mem)
    s=observe_count(mem,0)
    p.month_step(s,mem)
    mem['shop'].update(egg_priority=True, egg='skipped', reserve=20)
    assert p.month_step(screen(),mem)==[p.pad('a')]
    assert mem['shop']['soldiers']==50 and mem['shop']['soldiers_done'] is False
    assert not mem.get('month_exit')
    assert mem['shop']['reserve']==0
    assert mem['shop']['egg']=='skipped' and mem['soldiers_seen']==0
    assert not mem['shop'].get('soldier_receipt')


def test_skipped_egg_priority_refills_a_measured_positive_but_insufficient_army():
    # The latest owner rule applies to ten soldiers too, not only zero.
    mem=memory()
    p.month_step(screen(),mem)
    s=observe_count(mem,10)
    p.month_step(s,mem)
    mem['shop'].update(soldiers=30, soldiers_done=False, soldiers_recalculated=True,
                       egg_priority=True, egg='skipped', reserve=20)
    assert p.month_step(screen(),mem)==[p.pad('a')]
    assert mem['shop']['soldiers']==40 and mem['shop']['soldiers_done'] is False
    assert mem['shop']['reserve']==0 and mem['shop']['egg']=='skipped'
    assert mem['soldiers_seen']==10 and not mem['shop'].get('soldier_receipt')


def test_closing_stage_advances_leftover_plain_text_with_a():
    # g1097 43-3: the closing stage pressed its bounded Bs against a leftover
    # plain-text message over the month menu, then held [] forever. A is the
    # only key that dismisses such a message; choices/unread stay guarded.
    from test_hanjuku_month_text_advance import menu as text_menu
    mem = memory()
    mem['month'] = '1-11'
    s = text_menu(on='へいしほじゅう')
    assert s.kind == 'month_menu' and monthly._month_dialog_body(s)
    scope = economy._soldier_count_scope(mem, s.header)
    _flow(mem)['army_count_check'] = {'scope': scope, 'stage': 'closing',
                               'result': 'unverified', 'exit_presses': 4}
    for _ in range(3):
        assert monthly._month_army_count_check(s, mem, mem['shop']) == [p.pad('a')]
    assert any(r['decision'] == 'month_text_advance' for r in mem['_records'])
    # A real choice is never confirmed by this recovery path.
    mem2 = memory()
    mem2['month'] = '1-11'
    s2 = text_menu(on='へいしほじゅう', choices=True)
    scope2 = economy._soldier_count_scope(mem2, s2.header)
    _flow(mem2)['army_count_check'] = {'scope': scope2, 'stage': 'closing',
                                'result': 'unverified', 'exit_presses': 4}
    assert monthly._month_army_count_check(s2, mem2, mem2['shop']) == []


def test_closing_stage_releases_an_unclosable_screen():
    # g1105 43-5: a foreground screen the check can neither close nor advance
    # stayed owned forever; army_count_owned then suppressed the no-input
    # escape and the menu froze until screen_stalled. The tick still holds,
    # but the check releases the screen afterwards.
    from test_hanjuku_month_text_advance import menu as text_menu
    mem = memory()
    mem['month'] = '1-11'
    s = text_menu(on='へいしほじゅう', choices=True)
    scope = economy._soldier_count_scope(mem, s.header)
    _flow(mem)['army_count_check'] = {'scope': scope, 'stage': 'closing',
                               'result': 'unverified', 'exit_presses': 4}
    assert monthly._month_army_count_check(s, mem, mem['shop']) == []
    assert _flow(mem)['army_count_check']['stage'] == 'unverified'
    assert monthly._month_army_count_check(s, mem, mem['shop']) is None


def test_stalled_month_menu_releases_the_army_check_with_b():
    """g1107 46-9: army_count_owned suppressed the no-input escape for 300 s
    and the run ended screen_stalled. The month menu must close with B."""
    from docich.hanjuku_bot import decide
    mem = memory()
    p.month_step(screen(), mem)
    p.month_step(observe_count(mem, 0), mem)
    assert p.month_step(screen(), mem) == [p.pad('a')]
    assert monthly.army_count_owned(mem)
    frame = month_canvas(72, month=8, on='へいしほじゅう')
    state = {'policy': mem, 'phase': 'month_menu', 'no_input_streak': 1000,
             'no_input_frames': [frame.digest()]}
    actions, out = decide(frame, state, run_identity=IDENTITY)
    assert actions == [p.pad('b')]
    assert 'army_count_check' not in _flow(out)['policy']
    assert out['policy']['shop']['soldiers_done'] is True
    assert not out['policy']['shop'].get('soldier_receipt')
    assert any(r['decision'] == 'month_menu_stall_release' for r in out['_records'])

from docich.hanjuku.state.regions import flow as _flow
