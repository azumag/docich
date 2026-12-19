from docich.hanjuku.state.regions import flow as _state_flow
"""Demand, complete global scans and cash/payroll constraints for recruitment."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from docich import hanjuku_policy as p, hanjuku_house as house, hanjuku_roster as r
from docich.hanjuku_screen import Screen
from docich.hanjuku.os_layer.commands import MENU_NAV_RELEASE_MS
import pytest
from docich.hanjuku.state.regions import world as _world, plan as _plan_region, flow as _flow, journal as _journal

NAMES = ['どうし', 'ゼウス', 'ヴィーナス', 'ココット', 'バジル', 'ミント',
         'クミン', 'チコリ', 'ビーツ', 'ヘーゼル', 'ラズベリー', 'カシュー',
         'ピスタチオ', 'クランベリー', 'タピオカ']


def memory(names=None, complete=True, castles=1, income=100):
    names = NAMES[:2] if names is None else names
    captured = ['キカンドン', 'ジョンリギ', 'ゴーメン', 'スペンソニア', 'カストーラ'][:castles-1]
    owned = ['アルマムーン', *captured]
    return {'chapter': 1, 'month': '1-7', 'tick': 100, '_records': [],
            'garrison': {'アルマムーン': NAMES[:2]}, 'captured': captured,
            'recruit_roster': {'chapter': 1, 'month': '1-7', 'tick': 95,
                               'names': list(names), 'complete': complete,
                               'wages': {n:r.fixed_wage(n) for n in names}},
            'castle_income': {c:{'chapter':1, 'month':'1-7', 'tick':95, 'income':income} for c in owned}}


def shop():
    return {'key':'1-7', 'recruit':'check', 'recruit_priority':True,
            'recruit_reserve':50, 'reserve':50, 'hero_repair_reserve':50,
            'items':[], 'soldiers':99, 'soldiers_done':False}


def test_six_castles_need_fifteen_and_a_six_member_page_is_not_a_cap():
    mem=memory(NAMES[:6], False, 6)
    assert p._recruit_target(mem)==15
    assert not p._recruit_sufficient(mem) and p._recruit_shortage(mem) is None
    s=shop(); p._prioritise_recruit(mem,s,500)
    assert s['recruit']=='deferred_roster' and s['recruit_reserve']==50
    assert s['reserve']==50 and s['hero_repair_reserve']==50
    assert mem['recruit_roster_recheck']
    mem['recruit_roster']['complete']=True
    assert p._recruit_shortage(mem)['total_roster']==6


def test_partial_lower_bound_at_demand_proves_no_recruit_even_without_wages():
    mem=memory(NAMES, False, 6); mem['recruit_roster'].pop('wages')
    s=shop();p._prioritise_recruit(mem,s,500)
    assert s['recruit']=='not_needed' and s['recruit_reserve']==0
    assert not s['recruit_priority']


@pytest.mark.parametrize('field,value', [('tick',-1000),('tick',101),('tick',True),
                                         ('chapter',2),('month','1-8'),('names',['ゼウス','ゼウス'])])
def test_stale_other_scope_or_duplicate_receipt_is_not_a_shortage(field,value):
    mem=memory();mem['recruit_roster'][field]=value
    assert not p._recruit_sufficient(mem) and p._recruit_shortage(mem) is None
    s=shop();p._prioritise_recruit(mem,s,500)
    assert s['recruit']=='deferred_roster'
    p._prioritise_recruit(mem,s,500)
    assert len(mem['_records'])==1


def test_old_house_cache_paid_headcount_and_garrisons_are_not_global_membership():
    mem=memory(); mem.pop('recruit_roster')
    mem['house_eggs']={n:{} for n in NAMES}
    mem['recruit_roster_floor']={'chapter':1,'tick':100,'count':32}
    mem['recruited']=20
    assert not p._recruit_sufficient(mem) and p._recruit_shortage(mem) is None


def test_started_and_paid_conversation_keeps_reserves_and_finishes():
    for status in ['opened','done','unverified']:
        s={'recruit':status,'recruit_reserve':50}
        p._prioritise_recruit(memory(),s,500)
        assert s=={'recruit':status,'recruit_reserve':50}


def test_roles_can_be_overridden_by_chapter_and_adopted_chart(monkeypatch):
    mem=memory(castles=6)
    monkeypatch.setitem(p.chart.RECRUITMENT_BY_CHAPTER,1,{'per_castle':1,'attack':2})
    assert p._recruit_target(mem)==8
    _plan_region(mem)['chart_plan']={'recruitment':{'per_castle':2,'attack':4}}
    assert p._recruit_target(mem)==16
    _plan_region(mem)['chart_plan']['recruitment']={'per_castle':True,'attack':3}
    assert p._recruit_target(mem) is None
    mem['captured'].append('unknown castle')
    assert p._recruit_target(mem) is None


def test_cash_spare_counts_every_field_castle_not_only_owned():
    # Owner 2026-11-04: 1000G以上なら所有城ではなく章の全城（ボス城を除く）で数える。
    mem = memory(NAMES[:6], complete=True, castles=2)
    assert p._recruit_target(mem) == 2 * 2 + 3       # 所持金未観測は従来どおり所有城
    mem['gold'] = 999
    assert p._recruit_target(mem) == 2 * 2 + 3
    mem['gold'] = 1000
    # 第1話はボスのけっかいを含む8城。フィールド上の守備対象は7城。
    assert p._recruit_target(mem) == 2 * 7 + 3
    mem['gold'] = None
    assert p._recruit_target(mem) == 7


def test_cash_spare_respects_chart_roles_and_the_general_cap(monkeypatch):
    mem = memory(NAMES, complete=True, castles=1)
    mem['gold'] = 1000
    monkeypatch.setitem(p.chart.RECRUITMENT_BY_CHAPTER, 1, {'per_castle': 4, 'attack': 8})
    assert p._recruit_target(mem) == 32                # 4*7+8=36 を上限32で切る


def test_cash_spare_makes_a_previously_sufficient_roster_short_again():
    mem = memory(NAMES[:6], complete=True, castles=2)
    mem['gold'] = 999
    assert p._recruit_shortage(mem)['target'] == 7
    mem['gold'] = 1000
    shortage = p._recruit_shortage(mem)
    assert shortage['target'] == 17
    assert shortage['count_lower_bound'] == 6


def test_receipt_union_requires_one_scan_and_wrap_not_repeated_page():
    mem=memory();state={'chapter':1,'phase':'roster','seen':[]}
    _state_flow(mem)['house']=state;r.begin(mem,state)
    r.page(mem,NAMES[:6]);r.page(mem,NAMES[:6]);r.page(mem,NAMES[6:])
    assert mem['recruit_roster']['names']==NAMES
    state['seen']=NAMES[:6]
    assert not r.complete(mem,state)
    state.update(seen=NAMES,roster_wrapped=True)
    assert r.complete(mem,state)
    assert mem['recruit_roster']['complete']
    # A separate one-page visit never inherits the earlier complete union.
    _state_flow(mem).pop('house');r.page(mem,NAMES[:2])
    assert mem['recruit_roster']['names']==NAMES[:2]
    assert not mem['recruit_roster']['complete']


def test_partial_duplicate_page_and_month_join_or_defeat_invalidate():
    mem=memory();state={'chapter':1,'phase':'roster','seen':[]};_state_flow(mem)['house']=state;r.begin(mem,state)
    r.page(mem,['ゼウス','ゼウス']);r.page(mem,None)
    assert mem['recruit_roster']['names']==[]
    mem['month']='1-8';r.page(mem,NAMES)
    assert mem['recruit_roster']['names']==[]
    r.invalidate(mem)
    assert r.fresh(mem) is None and state['roster_invalidated']


@pytest.mark.parametrize('income', [18, 19, 100])
def test_income_and_wages_do_not_gate_recruitment(income):
    # Issue #2367: income/payroll alone never holds a necessary recruitment.
    mem=memory(income=income) # hero0 + Zeus4 + candidate max15
    assert r.economics(mem,{'アルマムーン'})['wages']==4
    assert p._stop_uneconomic_recruit(mem,shop()) is False


def test_unknown_member_or_unobserved_castle_income_does_not_hold_recruitment():
    for mutate in [lambda m:m['recruit_roster']['wages'].update({'ゼウス':None}),
                   lambda m:m['castle_income'].clear(),
                   lambda m:m['castle_income']['アルマムーン'].update(month='1-6')]:
        mem=memory();mutate(mem);s=shop()
        assert p._stop_uneconomic_recruit(mem,s) is False
        assert s['recruit']=='check' and s['recruit_reserve']==50
        assert 'recruit_hold' not in mem
    assert r.fixed_wage('ゼウ') is None and r.fixed_wage('unknown') is None


def test_pending_employed_generals_after_chapter_change_prevent_understated_payroll():
    mem=memory(NAMES[:6]);p._enter_chapter(mem,2,reason='observed next chapter')
    assert mem['recruit_payroll_pending']==NAMES[:6]
    mem.update(month='1-8',recruit_roster={'chapter':2,'month':'1-8','tick':100,
        'names':['どうし','ゼウス'],'wages':{'どうし':0,'ゼウス':9},'complete':True})
    assert r.economics(mem,{'アルマムーン'}) is None
    s=shop();s['key']='1-8'
    assert p._stop_uneconomic_recruit(mem,s) is False
    assert mem['recruit_payroll_pending']==NAMES[:6]
    assert 'recruit_hold' not in mem
    state={'chapter':2,'phase':'roster','seen':NAMES[:6]};_state_flow(mem)['house']=state;r.begin(mem,state)
    r.page(mem,NAMES[:6]);state['roster_wrapped']=True
    assert r.complete(mem,state) and not mem.get('recruit_payroll_pending')


def test_global_scan_counts_field_generals_without_inventing_castle_placements():
    mem=memory();state={'chapter':1,'phase':'status','selected':'バジル','seen':[]}
    _state_flow(mem)['house']=state;r.begin(mem,state);r.page(mem,['どうし','バジル'])
    r.wage(mem,{'general':'バジル','wage':7,'location':'field'})
    assert mem['recruit_roster']['wages']=={'バジル':7}
    assert 'バジル' not in _world(mem)['garrison']['アルマムーン']


def test_fixed_wages_match_pinned_sfc_data_and_maximum_when_submodule_present():
    import csv
    path=Path(__file__).resolve().parents[1]/'games/hanjuku-sfc-speedrun/data/char.csv'
    if not path.is_file():
        pytest.skip('pinned knowledge submodule not expanded locally')
    rows=[row for row in csv.DictReader(path.open()) if row['ID'].isdigit() and 0<=int(row['ID'])<=127]
    assert len(rows)==128
    assert r.GENERAL_WAGES=={row['名前']:int(row['賃金']) for row in rows}
    assert max(r.GENERAL_WAGES.values())==r.MAX_RECRUIT_WAGE==15


def test_measured_global_roster_scrolls_across_pages_then_wraps_to_first():
    from test_hanjuku_house import memory as house_memory, roster, status, feed
    from docich.hanjuku_screen import parse
    names=NAMES[:8]
    mem=house_memory('roster')
    r.begin(mem,_state_flow(mem)['house'])
    for index,name in enumerate(names):
        page=names[:6] if index<6 else names[6:]
        offset=index if index<6 else index-6
        if index==0:assert feed(mem,roster(page,offset))==[p.pad('a')]
        assert feed(mem,status(name,egg='エラベルエッグ4'))==[p.pad('b')]
        assert feed(mem,roster(page,offset))==[p.pad('down')]
        next_index=(index+1)%len(names)
        next_page=names[:6] if next_index<6 else names[6:]
        next_offset=next_index if next_index<6 else next_index-6
        # Issue #3194: the moved cursor is acted on in the same observation,
        # so the next row's A (or the wrapped list's B) comes straight away.
        want=[p.pad('a')] if next_index else [p.pad('b')]
        assert feed(mem,roster(next_page,next_offset))==want
    assert feed(mem,roster(names[:6],0))==[p.pad('b')]
    assert house.step(Screen([],None,'',kind='map'),mem,None)==[]
    got=r.fresh(mem)
    assert got['complete'] and got['names']==names
    assert got['wages']=={n:r.fixed_wage(n) for n in names}


def test_unchanged_page_cursor_does_not_turn_partial_scan_into_total():
    from test_hanjuku_house import memory as house_memory, roster, feed
    mem=house_memory('roster_advance', selected='どうし',seen=['どうし'])
    r.begin(mem,_state_flow(mem)['house']);r.page(mem,NAMES[:6])
    for _ in range(9):feed(mem,roster(NAMES[:6],0))
    assert not _state_flow(mem)['house']['roster_wrapped']
    assert house.step(Screen([],None,'',kind='map'),mem,None)==[]
    assert not mem['recruit_roster']['complete']
    assert mem['recruit_roster_recheck']


def test_failed_scan_retries_once_then_releases_and_next_month_can_retry():
    map_screen=Screen([],None,'',kind='map')
    mem={'chapter':1,'month':'1-7','tick':500}
    assert house.step(map_screen,mem,None)==[p.pad('x')]
    for _ in range(25):house.step(Screen([],None,'unreadable',kind='text'),mem,None)
    assert _state_flow(mem)['house']['phase']=='close'
    assert mem['recruit_hold']['status']=='observation_failed'
    house.step(map_screen,mem,None)
    mem['tick']+=200
    assert house.step(map_screen,mem,None)==[p.pad('x')]
    house._finish(mem);mem['tick']+=200
    assert house.step(map_screen,mem,None) is None
    assert mem['recruit_field_scan_attempts']['count']==2
    mem['month']='1-8'
    assert house.step(map_screen,mem,None)==[p.pad('x')]
    assert mem['recruit_field_scan_attempts']['count']==1


def test_real_castle_status_records_income_without_guessing_level(monkeypatch):
    from test_hanjuku_castle_panel import status
    mem=memory();mem['castle_income'].clear()
    p.observe_events(status('アルマムーン'),mem)
    assert mem['castle_income']['アルマムーン']['income']==22
    assert r.economics(mem,{'アルマムーン'})['income']==22
    p.observe_events(status('スペンソニア'),mem) # not owned; cannot add its income
    assert set(mem['castle_income'])=={'アルマムーン'}


def test_missing_income_survey_only_reads_status_and_returns_without_sortie(monkeypatch):
    from test_hanjuku_castle_panel import status
    mem=memory();mem['castle_income'].clear()
    _state_flow(mem)['house']={'phase':'income_next','chapter':1,'age':0,'total':0,
                  'income_castles':['アルマムーン'],'income_failures':[], 'pending':[]}
    map_screen=Screen([],None,'',kind='map')
    assert house.step(map_screen,mem,None)==[p.pad('y')]
    assert _state_flow(mem)['house']['phase']=='income_view'
    # Existing measured view/roof servos have their own pixel regressions.
    monkeypatch.setattr(house,'_view_move',lambda screen,mem,frame,target,next_phase,tolerance:
                        (house._phase(_state_flow(mem)['house'],next_phase) or [p.pad('a')]))
    assert house.step(Screen([],None,'',kind='world_map'),mem,None)==[p.pad('a')]
    monkeypatch.setattr(p,'_align_on_roof',lambda *args:'on')
    assert house.step(map_screen,mem,None)==[p.pad('a')]
    observed=status('アルマムーン');p.observe_events(observed,mem)
    assert house.step(observed,mem,None)==[p.pad('b')]
    assert house.step(map_screen,mem,None)==[]
    assert house.step(map_screen,mem,None)==[]
    assert r.economics(mem,{'アルマムーン'})['income']==22
    assert not mem.get('sorties') and not _flow(mem).get('month_sub')


def test_income_survey_is_aborted_at_month_boundary_without_spending():
    mem=memory();_state_flow(mem)['house']={'phase':'income_view','chapter':1,'age':0,'total':0,
                              'roster_month':'1-6','source':'アルマムーン'}
    assert house.step(Screen([],None,'',kind='world_map'),mem,None)==[]
    assert _state_flow(mem)['house']['phase']=='close'
    assert mem['recruit_hold']['status']=='observation_failed'
    assert not _flow(mem).get('month_sub')


def test_partial_ocr_global_page_is_not_added_to_scan():
    from test_hanjuku_house import roster
    from docich.hanjuku_screen import parse
    from docich.hanjuku_font import TextLine, UNKNOWN
    mem=memory();_state_flow(mem)['house']={'chapter':1,'phase':'roster','seen':[]};r.begin(mem,_state_flow(mem)['house'])
    screen=parse(roster(NAMES[:3]))
    row=next(l for l in screen.lines if l.y==55)
    screen.lines[screen.lines.index(row)]=TextLine(row.y,tuple((x,UNKNOWN if x==176 else c) for x,c in row.cells))
    assert house.roster(screen) is None
    r.page(mem,house.roster(screen))
    assert mem['recruit_roster']['names']==[] and r.fresh(mem) is None


def test_adopted_chart_role_spec_is_validated_and_preserved():
    from test_hanjuku_chart_adjust import adjusted_doc
    from docich import hanjuku_chart_adjust as adjust
    doc=adjust.validate(adjusted_doc('0000000000000000',recruitment={'per_castle':1,'attack':4}))
    mem=memory(castles=6)
    p._adopt_plan(mem,doc,doc['request_id'])
    assert p._recruit_target(mem)==10
    for invalid in [{}, {'per_castle':True,'attack':3}, {'per_castle':2,'attack':0},
                    {'per_castle':2,'attack':3,'fixed_cap':6}]:
        with pytest.raises(ValueError):adjust.validate(adjusted_doc('0000000000000000',recruitment=invalid))


def test_paid_receipt_invalidates_membership_without_adding_a_general():
    from test_hanjuku_chart_bot import month_canvas
    from docich.hanjuku_screen import parse
    mem=memory();_flow(mem)['month_sub']={'kind':'recruit','gold_before':100,
                                  'recruit_paid_gold':50,'left_menu':True,'key':'1-7'}
    s=shop();s['recruit']='opened'
    assert p._finish_month_sub(parse(month_canvas(50)),mem,s)
    assert r.fresh(mem) is None and s['recruit']=='done'
    assert mem['recruit_roster_recheck']
    assert {n for gs in _world(mem)['garrison'].values() for n in gs} <= set(NAMES[:2])


def test_hp_defeat_invalidates_scan_without_inferring_death():
    mem=memory();mem['battle']={'ally':'ゼウス','enemy':'ミント','ally_hp':0,
        'enemy_hp':1,'start_ally_hp':85,'start_enemy_hp':32,'side':'attack',
        'cards_used':[],'card_evidence_version':1,'castle':'キカンドン'}
    p.battle_end(mem,'map');p.battle_end(mem,'map')
    assert r.fresh(mem) is None
    result=next(x for x in mem['_records'] if x['decision']=='battle_result')
    assert result['observed_metric']['general_loss']=='unclassified'


def _survey_main(month):
    from test_hanjuku_house import Canvas
    c=Canvas();c.text(56,7,f'1わ1ねん{month}のつき250G')
    c.text(48,47,'しょうぐん');c.text(48,63,'ステータス');c.text(144,63,'システム');c.hand(26,41)
    return c.frame()


def _survey_header(frame, month):
    from test_hanjuku_house import Canvas
    c=Canvas();c.rgb=bytearray(frame.rgb)
    for y in range(7,15):
        for x in range(256):c.put(x,y,(16,72,57))
    c.text(56,7,f'1わ1ねん{month}のつき250G')
    return c.frame()


def _drive_survey(state, names, month):
    """Native pixels through decide, no hand-edited phases or receipts."""
    from docich.hanjuku_bot import decide
    from test_hanjuku_house import roster,status
    actions,state=decide(_survey_main(month),state)
    assert actions==[p.pad('a')]
    for i,name in enumerate(names):
        frame=_survey_header(roster(names,i),month)
        if i==0 or len(names)==1:
            actions,state=decide(frame,state);assert actions==[p.pad('a')]
        actions,state=decide(_survey_header(status(name,'エラベルエッグ4'),month),state)
        assert actions==[p.pad('b')]
        actions,state=decide(frame,state);assert actions==[p.pad('down')]
        if len(names)>1:
            actions,state=decide(_survey_header(roster(names,(i+1)%len(names)),month),state)
            # Issue #3194: acts on the moved cursor in the same observation.
            assert actions==([p.pad('a')] if i+1<len(names) else [p.pad('b')])
        else:
            for _ in range(6):actions,state=decide(frame,state)
            assert actions==[p.pad('b')]
    if len(names)>1:
        actions,state=decide(_survey_header(roster(names,0),month),state)
        assert actions==[p.pad('b')]
    actions,state=decide(_survey_main(month),state)
    assert actions==[p.pad('b')]
    return state


@pytest.mark.parametrize('names',[['どうし'],['どうし','ゼウス']])
def test_field_scan_then_month_boundary_rescans_with_count_only(names):
    from docich.hanjuku_bot import decide
    from test_hanjuku_chart_bot import month_canvas
    def field(x,y):
        from test_hanjuku_house import Canvas
        c=Canvas((16,120,57))
        for dy in (1,14):
            for dx in (2,3,4,11,12,13):c.put(x+dx,y+dy,(255,255,255))
        for dy in (2,3,4):c.put(x+1,y+dy,(255,255,255))
        return c.frame()
    mem=memory(names=names,income=22);mem.update(month='1-6',tick=500)
    p._apply_world_flags(mem,{'アルマムーン':'own'})
    mem['recruit_roster']['month']='1-6'
    mem['castle_income']['アルマムーン'].update(month='1-6',tick=10)
    state={'policy':mem}
    actions,state=decide(field(100,100),state);assert actions==[p.pad('x')]
    state=_drive_survey(state,names,6)
    actions,state=decide(field(100,100),state);assert actions==[]
    # The field scan is complete in the old month, not silently re-dated.
    assert r.fresh(state['policy'])['complete']
    # Finish the free field survey before the next monthly menu.
    actions,state=decide(field(100,100),state)
    actions,state=decide(field(100,100),state)
    old_tick=state['policy']['recruit_roster']['tick']
    actions,state=decide(month_canvas(250,on='メインメニュー',month=7),state)
    assert actions==[p.pad('a')]
    assert _state_flow(state['policy'])['house']['month_scan']
    assert state['policy']['recruit_roster']['tick']==old_tick
    mem = state['policy']
    mem['month']='1-7'
    # This month only the country status is visited; no names are enumerated.
    from docich.hanjuku_screen import parse
    from test_hanjuku_level_scan import _main_on, _country_page1, _country_page2
    main_frame=_main_on('しょうぐん')
    assert house.step(parse(main_frame),mem,main_frame)==[p.pad('down'), {'type': 'wait', 'ms': MENU_NAV_RELEASE_MS}, p.pad('a')]
    status_frame=_main_on('ステータス')
    assert house.step(parse(status_frame),mem,status_frame)==[]
    page1=_country_page1()
    assert house.step(parse(page1),mem,page1)==[]
    assert house.step(parse(page1),mem,page1)==[p.pad('a')]
    page2=_country_page2()
    assert house.step(parse(page2),mem,page2)==[p.pad('b')]
    assert house.step(parse(status_frame),mem,status_frame)==[]
    assert house.step(parse(status_frame),mem,status_frame)==[p.pad('b')]
    month_frame=month_canvas(250,on='メインメニュー',month=7)
    assert house.step(parse(month_frame),mem,month_frame)==[]
    assert not _state_flow(mem).get('house')
    assert mem['country_general_count']['count']==10
    assert r.fresh(mem) is None  # previous month's roster was not misdated
    assert state['policy']['castle_income']['アルマムーン']['tick']==10


def test_single_readable_name_with_nonblank_unknown_slot_is_never_complete():
    from test_hanjuku_house import Canvas,roster,feed,status
    from docich.hanjuku_screen import parse
    frame=roster(['どうし']);c=Canvas();c.rgb=bytearray(frame.rgb)
    c.tile(168,55,0x0123456789ABCDEF)
    assert not house._singleton_page(parse(c.frame()),c.frame())
    mem=memory();_state_flow(mem)['house']={'chapter':1,'phase':'open_roster','age':0,'total':0,'seen':[], 'pending':[]}
    r.begin(mem,_state_flow(mem)['house']);feed(mem,_survey_main(7))
    feed(mem,c.frame());feed(mem,status('どうし','エラベルエッグ4'));feed(mem,c.frame())
    for _ in range(9):feed(mem,c.frame())
    assert not _state_flow(mem)['house'].get('roster_wrapped')


def test_month_information_open_failure_is_bounded_and_ordinary_month_policy_resumes():
    from docich.hanjuku_bot import decide
    from test_hanjuku_chart_bot import month_canvas
    state={'policy':memory()};state['policy'].pop('recruit_roster')
    frame=month_canvas(250,on='メインメニュー')
    actions,state=decide(frame,state);assert actions==[p.pad('a')]
    for _ in range(house.STEP_LIMIT):actions,state=decide(frame,state)
    assert _state_flow(state['policy'])['house']['phase']=='close'
    actions,state=decide(frame,state);assert not _state_flow(state['policy']).get('house')
    actions,state=decide(frame,state);assert actions==[p.pad('a')]
    for _ in range(house.STEP_LIMIT+1):actions,state=decide(frame,state)
    actions,state=decide(frame,state)
    assert not _state_flow(state['policy']).get('house')
    assert state['policy']['recruit_month_scan_attempts']['count']==2
    assert state['policy']['recruit_hold']['status']=='deferred_roster'



def test_known_castle_property_reuses_original_receipt_only_with_fresh_current_owner():
    mem=memory(income=22);mem['tick']=500;mem['recruit_roster']['tick']=500
    row=mem['castle_income']['アルマムーン'];row.update(month='1-1',tick=10)
    original=dict(row)
    assert r.economics(mem,{'アルマムーン'}) is None
    p._apply_world_flags(mem,{'アルマムーン':'own'})
    assert r.economics(mem,{'アルマムーン'})['income']==22
    assert row==original
    for proof in ({'chapter':1,'tick':100,'owner':'own'},
                  {'chapter':2,'tick':499,'owner':'own'},
                  {'chapter':1,'tick':501,'owner':'own'},
                  {'chapter':1,'tick':True,'owner':'own'},
                  {'chapter':1,'tick':499,'owner':'enemy'}):
        mem['castle_ownership']['アルマムーン']=proof
        assert r.economics(mem,{'アルマムーン'}) is None
    r.owner(mem,'アルマムーン','own')
    row['income']=100  # mismatch with stage's fixed base is not a static property
    assert r.economics(mem,{'アルマムーン'}) is None
    row.update(income=22,chapter=2)
    assert r.economics(mem,{'アルマムーン'}) is None


def test_static_income_never_supplies_an_unobserved_or_future_receipt():
    mem=memory(income=22);r.owner(mem,'アルマムーン','own')
    mem['castle_income'].clear()
    assert r.economics(mem,{'アルマムーン'}) is None
    for tick in (True,101,-1):
        mem['castle_income']['アルマムーン']={'chapter':1,'month':'1-1','tick':tick,'income':22}
        assert r.economics(mem,{'アルマムーン'}) is None


def test_actual_ownership_updates_do_not_change_base_income_on_unchanged_flags():
    mem=memory(income=22);old=dict(mem['castle_income']['アルマムーン'])
    p._apply_world_flags(mem,{'アルマムーン':'own'})
    assert r.owned_fresh(mem,'アルマムーン')
    assert mem['castle_income']['アルマムーン']==old
    p._apply_world_flags(mem,{'アルマムーン':'enemy'})
    assert not r.owned_fresh(mem,'アルマムーン')
    assert 'アルマムーン' not in p._owned(mem)


def _survey_field():
    from test_hanjuku_house import Canvas
    c=Canvas((16,120,57))
    for dy in (1,14):
        for dx in (2,3,4,11,12,13):c.put(100+dx,100+dy,(255,255,255))
    for dy in (2,3,4):c.put(101,100+dy,(255,255,255))
    return c.frame()


def _month_roster(state, visited=None):
    """Drive the monthly status-only count, without opening しょうぐん."""
    from docich.hanjuku_screen import parse
    from test_hanjuku_chart_bot import month_canvas
    from test_hanjuku_level_scan import _main_on, _country_page1, _country_page2
    mem = state['policy']
    month_frame = month_canvas(250, on='メインメニュー', month=7)
    assert house.step(parse(month_frame), mem, month_frame) == [p.pad('a')]
    main_frame = _main_on('しょうぐん')
    assert house.step(parse(main_frame), mem, main_frame) == [p.pad('down'), {'type': 'wait', 'ms': MENU_NAV_RELEASE_MS}, p.pad('a')]
    status_frame = _main_on('ステータス')
    assert house.step(parse(status_frame), mem, status_frame) == []
    if visited is None:
        page1 = _country_page1(soldiers=70)
    else:
        from test_hanjuku_house import Canvas
        c = Canvas()
        c.text(56, 7, '1わ1ねん7のつき250G')
        c.text(24, 39, 'わがくにの じょうたい')
        c.text(24, 71, 'しゅうにゅう 300G')
        page1 = c.frame()  # no readable headcount; not zero
    if visited is None:
        assert house.step(parse(page1), mem, page1) == []
    assert house.step(parse(page1), mem, page1) == [p.pad('a')]
    page2 = _country_page2()
    assert house.step(parse(page2), mem, page2) == [p.pad('b')]
    assert house.step(parse(status_frame), mem, status_frame) == []
    if visited is not None:
        # The count page never yielded a headcount: the visit re-opens
        # ステータス once for the same month's count before leaving.
        assert house.step(parse(status_frame), mem, status_frame) == [p.pad('a')]
        assert house.step(parse(page1), mem, page1) == [p.pad('a')]
        assert house.step(parse(page2), mem, page2) == [p.pad('b')]
        assert house.step(parse(status_frame), mem, status_frame) == []
    assert house.step(parse(status_frame), mem, status_frame) == [p.pad('b')]
    assert house.step(parse(month_frame), mem, month_frame) == []
    assert not _state_flow(mem).get('house')
    assert ('country_general_count' in mem) is (visited is None)
    return state


def _failed_month_roster(state):
    state = _month_roster(state, visited=1)
    # The failed roster observation leaves the month's spending plan pending;
    # these tests isolate the next roster attempt, so settle that plan first.
    state['policy']['shop'] = {'key': state['policy']['month'], 'items': [],
        'merchant_done': True, 'soldiers': 0, 'soldiers_done': True, 'egg': 'done',
        'recruit': 'skipped', 'chikujou': 'done', 'reserve': 0,
        'recruit_reserve': 0, 'closed': True}
    return state


def test_two_failed_month_scans_release_field_repair_scan_in_native_flow():
    from docich.hanjuku_bot import decide
    from test_hanjuku_chart_bot import month_canvas
    from test_hanjuku_house import roster,status
    mem=memory(complete=False);mem['tick']=500;mem.pop('recruit_roster')
    state=_failed_month_roster({'policy':mem})
    state=_failed_month_roster(state)
    mem=state['policy']
    assert mem['recruit_month_scan_attempts']['count']==2
    assert mem['recruit_field_scan_attempts']['count']==0
    assert 'house_scan_month' not in mem and 'house_scan_tick' not in mem
    # Ordinary monthly policy resumes; it cannot start a third free scan.
    actions,state=decide(month_canvas(250,on='メインメニュー',month=7),state)
    assert not _state_flow(state['policy']).get('house')
    # Returning to the measured field opens the independent repair survey.
    actions,state=decide(_survey_field(),state);assert actions==[p.pad('x')]
    assert not _state_flow(state['policy'])['house']['month_scan']
    assert state['policy']['recruit_field_scan_attempts']['count']==1
    actions,state=decide(_survey_main(7),state);assert actions==[p.pad('a')]
    actions,state=decide(_survey_header(roster(['どうし','ゼウス'],1),7),state)
    assert actions==[p.pad('a')]
    actions,state=decide(_survey_header(status('ゼウス','こわれている'),7),state)
    assert actions==[p.pad('b')]
    assert _state_flow(state['policy'])['house']['pending']==['ゼウス']
    assert state['policy']['house_eggs']['ゼウス']['broken'] is True
    assert state['policy']['recruit_month_scan_attempts']['count']==2


def test_completed_month_scan_is_not_repeated_after_its_receipt_expires():
    from docich.hanjuku_bot import decide
    from test_hanjuku_chart_bot import month_canvas
    mem=memory(complete=False);mem.pop('recruit_roster')
    state=_month_roster({'policy':mem})
    mem=state['policy']
    assert mem['country_general_count']['count'] == 10
    assert mem['recruit_month_scan_attempts']['count']==1
    assert not r.surveyed(mem)  # national count is not a named survey
    # The short-lived receipt goes stale; the completed month does not.
    mem['tick']+=r.FRESH_TICKS
    actions,state=decide(month_canvas(250,on='メインメニュー',month=7),state)
    assert not _state_flow(state['policy']).get('house')
    assert mem['recruit_month_scan_attempts']['count']==1


def test_completed_month_count_does_not_claim_statuses_so_field_walk_opens():
    from docich.hanjuku_bot import decide
    mem=memory(complete=False);mem['tick']=300;mem.pop('recruit_roster')
    for row in mem['castle_income'].values():row['tick']=250
    state=_month_roster({'policy':mem})
    mem=state['policy']
    assert mem['country_general_count']['count'] == 10
    # The monthly status count read no HP/egg/location, so it is not a
    # status survey. The bounded field walk still observes those when needed.
    assert r.completed_survey(mem) is None
    actions,state=decide(_survey_field(),state)
    assert actions==[p.pad('x')]
    assert _state_flow(state['policy'])['house']['month_scan'] is False
    assert mem['recruit_field_scan_attempts']['count']==1


def test_field_walk_still_dispatches_a_repair_found_by_the_month_scan():
    from docich.hanjuku_bot import decide
    mem=memory(complete=False);mem['tick']=300;mem.pop('recruit_roster')
    for row in mem['castle_income'].values():row['tick']=250
    state=_month_roster({'policy':mem})
    mem=state['policy']
    # The egg breaks after the free monthly read recorded it; only the field
    # walk leaves the monthly menu and dispatches the repair.
    mem.setdefault('house_eggs',{}).setdefault('ゼウス',{}).update(
        broken=True,month=mem['month'])
    actions,state=decide(_survey_field(),state)
    assert actions==[p.pad('x')]
    assert not _state_flow(state['policy'])['house']['month_scan']
    assert mem['recruit_field_scan_attempts']['count']==1


@pytest.mark.parametrize('legacy_field_count',[0,1,2])
def test_hotload_migrates_matching_v121_shared_budget_without_resetting_field_cap(legacy_field_count):
    # Same poisoned chapter/month/count flags reported for g514 4-8 / 4-9.
    # Hypothetical prior field work is parameterized rather than inferred.
    mem={'chapter':2,'month':'4-9','tick':19659,'house_scan_month':'4-9',
         'house_scan_tick':19627,'recruit_roster_recheck':True,
         'recruit_month_scan_attempts':{'scope':[2,'4-9'],'count':2},
         'recruit_roster_attempts':{'scope':[2,'4-9'],'count':2+legacy_field_count}}
    got=house.step(Screen([],None,'',kind='map'),mem,None)
    if legacy_field_count==2:
        assert got is None and not _state_flow(mem).get('house')
    else:
        assert got==[p.pad('x')]
        assert mem['recruit_field_scan_attempts']['count']==legacy_field_count+1
        assert mem['recruit_month_scan_attempts']['count']==2


def test_field_and_month_retry_caps_remain_independent_and_finite():
    from docich.hanjuku_bot import decide
    from test_hanjuku_chart_bot import month_canvas
    from docich.hanjuku_screen import parse
    mem=memory(complete=False);mem.update(tick=500);mem.pop('recruit_roster')
    state=_failed_month_roster({'policy':mem});state=_failed_month_roster(state)
    mem=state['policy'];field=parse(_survey_field());unknown=Screen([],None,'unreadable',kind='text')
    for attempt in (1,2):
        assert house.step(field,mem,None)==[p.pad('x')]
        for _ in range(house.STEP_LIMIT+1):house.step(unknown,mem,None)
        assert _state_flow(mem)['house']['phase']=='close'
        assert house.step(field,mem,None)==[] and not _state_flow(mem).get('house')
        assert mem['recruit_field_scan_attempts']['count']==attempt
        mem['tick']+=house.SCAN_INTERVAL
    assert house.step(field,mem,None) is None
    assert house.step(parse(month_canvas(250,on='メインメニュー',month=7)),mem,None) is None
    assert mem['recruit_month_scan_attempts']['count']==2
    mem['month']='1-8'
    assert house.step(field,mem,None)==[p.pad('x')]
    assert mem['recruit_field_scan_attempts']=={'scope':[1,'1-8'],'count':1}


def test_month_finish_never_overwrites_an_existing_field_completion_marker():
    mem={'chapter':1,'month':'1-7','tick':900,'house_scan_month':'1-7',
         'house_scan_tick':500,'house_field_scan':{'scope':[1,'1-7'],'tick':500},
         'house':{'chapter':1,'month_scan':True,'phase':'close'}}
    house._finish(mem)
    assert mem['house_scan_tick']==500 and mem['house_scan_month']=='1-7'
    assert mem['house_field_scan']=={'scope':[1,'1-7'],'tick':500}


def test_hotload_freezes_legacy_field_exhaustion_before_two_new_month_scans():
    from docich.hanjuku_bot import decide
    mem=memory(complete=False);mem['tick']=500;mem.pop('recruit_roster')
    mem.update(recruit_roster_recheck=True,house_scan_tick=200,house_scan_month='1-7',
               recruit_roster_attempts={'scope':[1,'1-7'],'count':2},
               recruit_month_scan_attempts={'scope':[1,'1-7'],'count':0})
    state=_failed_month_roster({'policy':mem})
    assert state['policy']['recruit_field_scan_attempts']['count']==2
    state=_failed_month_roster(state)
    assert state['policy']['recruit_month_scan_attempts']['count']==2
    assert state['policy']['recruit_field_scan_attempts']['count']==2
    actions,state=decide(_survey_field(),state)
    assert not _state_flow(state['policy']).get('house')
    assert state['policy']['recruit_field_scan_attempts']['count']==2


@pytest.mark.parametrize('egg', ['unverified', 'pending', 'check'])
def test_monthly_counts_precede_unopened_egg_recovery(egg):
    # g684 1-12 / 2-1: recovery paid (309->259) but 'unverified'; the month
    # roster scan never ran and recruitment stayed deferred_roster.
    from test_hanjuku_chart_bot import month_canvas
    from docich.hanjuku_screen import parse
    mem=memory(names=['どうし','ゼウス'],income=22);mem.update(month='1-7',tick=500)
    p._apply_world_flags(mem,{'アルマムーン':'own'})
    mem['egg_uses']={'ゼウス':3}
    mem['shop']={'key':'1-7','egg':egg,'recruit':'deferred_roster'}
    actions=house.step(parse(month_canvas(250,on='メインメニュー',month=7)),mem,None)
    assert actions == [p.pad('a')]
    assert _state_flow(mem)['house']['level_only'] is True


@pytest.mark.parametrize('income', [40, 5])
def test_an_unread_castle_never_holds_recruitment_now(income):
    # g684 2-2: ゴーメン (owned, never read) made economics None and every
    # month's recruitment was 'deferred_economy' although 74G covered 25+15.
    mem = memory(castles=3, income=income)
    mem['castle_income'].pop('ジョンリギ')
    owned = {p.STATUS_NAMES.get(c, c) for c in p._owned(mem)}
    assert r.economics(mem, owned) is None
    bound = r.economics(mem, owned, lower_bound=True)
    assert bound['castles_read'] == 2 and bound['income'] == 2 * income
    s = {'key': '1-7', 'recruit': 'pending'}
    assert p._stop_uneconomic_recruit(mem, s) is False
    assert s['recruit'] == 'pending'


@pytest.mark.parametrize('gold,repair,reserved', [(200, 50, 50), (60, 50, 10), (50, 50, 0)])
def test_completed_current_shortage_resumes_cached_membership_hold(gold, repair, reserved):
    mem = memory()
    mem['recruit_payroll_pending'] = ['ココット']
    mem['recruit_hold'] = {'reason': 'pending_employees', 'status': 'deferred_economy'}
    current = shop()
    current.update(recruit='deferred_economy', recruit_priority=False,
                   reserve=0, hero_repair_reserve=repair, recruit_budget_version=2)
    p._prioritise_recruit(mem, current, gold)
    assert current['recruit'] == 'check'
    assert current['recruit_priority'] is True
    assert current['recruit_reserve'] == reserved
    assert current['hero_repair_reserve'] == repair
    assert mem['recruit_payroll_pending'] == ['ココット']
    assert 'recruit_hold' not in mem
    assert not mem.get('lost') and not mem.get('recruited')
    assert r.economics(mem, {'アルマムーン'}) is None


@pytest.mark.parametrize('change', ['partial', 'old_month', 'stale', 'enough'])
def test_retained_members_do_not_make_unknown_or_sufficient_rosters_a_shortage(change):
    mem = memory()
    mem['recruit_payroll_pending'] = ['ココット']
    if change == 'partial':
        mem['recruit_roster']['complete'] = False
    elif change == 'old_month':
        mem['recruit_roster']['month'] = '1-6'
    elif change == 'stale':
        mem['recruit_roster']['tick'] = -1000
    else:
        mem['recruit_roster']['names'] = NAMES
    current = shop()
    current['recruit'] = 'deferred_economy'
    p._prioritise_recruit(mem, current, 500)
    assert current['recruit'] == ('not_needed' if change == 'enough' else 'deferred_roster')
    assert not current['recruit_priority']
    assert mem['recruit_payroll_pending'] == ['ココット']


@pytest.mark.parametrize('side', ['current', 'receipt'])
@pytest.mark.parametrize('field,value', [('chapter', True), ('chapter', 1.0),
                                        ('month', '1-07'), ('month', '1-13'),
                                        ('month', None)])
def test_invalid_scope_cannot_release_retained_members(side, field, value):
    mem = memory()
    mem['recruit_payroll_pending'] = ['ココット']
    (mem if side == 'current' else mem['recruit_roster'])[field] = value
    current = shop()
    current['key'] = mem.get('month')
    p._prioritise_recruit(mem, current, 500)
    assert current['recruit'] == 'deferred_roster'
    assert mem['recruit_payroll_pending'] == ['ココット']


@pytest.mark.parametrize('location', ['current', 'receipt', 'scope', 'status'])
@pytest.mark.parametrize('value', [True, 2.0])
def test_invalid_completed_survey_chapter_cannot_release_members(location, value):
    from test_hanjuku_current_roster_budget import memory as surveyed_memory
    mem = surveyed_memory()
    mem['recruit_payroll_pending'] = ['ココット']
    mem.pop('recruit_roster', None)
    survey = mem['roster_survey']
    if location == 'current':
        mem['chapter'] = value
    elif location == 'receipt':
        survey['receipt']['chapter'] = value
    elif location == 'scope':
        survey['scope'][0] = value
    else:
        next(iter(survey['statuses'].values()))['observed_chapter'] = value
    assert r.completed_survey(mem) is None
    assert r.fresh(mem) is None
    current = shop(); current['key'] = mem['month']
    p._prioritise_recruit(mem, current, 500)
    assert current['recruit'] == 'deferred_roster'
    assert mem['recruit_payroll_pending'] == ['ココット']


IDENTITY = {'game': 'hanjuku-hero', 'runtime_id': 'g1-abcdef12', 'generation': 1,
            'lease_id': 'lease'}


def test_completed_roster_is_kept_for_the_status_card_across_a_partial_page():
    mem = memory(NAMES[:3])
    mem['_run_identity'] = dict(IDENTITY)
    receipt = dict(mem['recruit_roster'], complete=True)
    r._remember_complete(mem, receipt)
    kept = mem[r.LAST_COMPLETE_KEY]
    assert kept['names'] == NAMES[:3] and (kept['chapter'], kept['month']) == (1, '1-7')
    assert kept['identity'] == IDENTITY
    # A single roster page outside a scan replaces the receipt, never the copy.
    r.page(mem, NAMES[3:5])
    assert mem['recruit_roster']['complete'] is False
    assert mem[r.LAST_COMPLETE_KEY] == kept
    # Invalidating the receipts keeps the count basis: the card still shows
    # the last complete list plus confirmed joins until the next full walk.
    r.invalidate(mem)
    assert mem[r.LAST_COMPLETE_KEY] == kept


def test_failed_or_untrusted_roster_does_not_replace_the_kept_count():
    mem = memory(NAMES[:3])
    mem['_run_identity'] = dict(IDENTITY)
    r._remember_complete(mem, dict(mem['recruit_roster'], complete=True))
    kept = mem[r.LAST_COMPLETE_KEY]
    for broken in (dict(mem['recruit_roster'], complete=False),
                   dict(mem['recruit_roster'], complete=True, month='1-13'),
                   dict(mem['recruit_roster'], complete=True, names=['どうし', 'どうし']),
                   dict(mem['recruit_roster'], complete=True, names=[]),
                   dict(mem['recruit_roster'], complete=True, tick=True)):
        r._remember_complete(mem, broken)
        assert mem[r.LAST_COMPLETE_KEY] == kept
    mem.pop('_run_identity')
    r._remember_complete(mem, dict(mem['recruit_roster'], complete=True))
    assert mem[r.LAST_COMPLETE_KEY] == kept


def test_forget_defeated_removes_the_general_from_the_kept_count():
    mem = memory(NAMES[:3])
    mem['_run_identity'] = dict(IDENTITY)
    receipt = dict(mem['recruit_roster'], complete=True, wages={}, identity=dict(IDENTITY))
    mem['recruit_roster'] = dict(receipt)
    mem['roster_survey'] = {
        'schema': 1, 'identity': dict(IDENTITY), 'scope': [1, '1-7'], 'receipt': dict(receipt),
        'statuses': {name: {'general': name, 'month': '1-7', 'observed_chapter': 1,
                            'observed_tick': 95, 'broken': False} for name in NAMES[:3]},
        'dirty': {}, 'defeated': [NAMES[1]]}
    r._remember_complete(mem, receipt)
    _world(mem)['general_location_unknown'] = [NAMES[0], NAMES[1]]
    assert r.forget_defeated(mem, NAMES[1]) is True
    assert mem[r.LAST_COMPLETE_KEY]['names'] == [NAMES[0], NAMES[2]]
    assert mem[r.LAST_COMPLETE_KEY]['tick'] == receipt['tick']
    assert _world(mem)['general_location_unknown'] == [NAMES[0]]


def test_month_status_headcount_does_not_invent_a_complete_named_roster():
    mem = memory(NAMES[:3])
    mem['_run_identity'] = dict(IDENTITY)
    before = dict(mem['recruit_roster'])
    _month_roster({'policy': mem})
    assert mem['country_general_count']['count'] == 10
    assert mem['country_general_count']['identity'] == IDENTITY
    assert mem['recruit_roster'] == before
    assert r.LAST_COMPLETE_KEY not in mem


def test_unread_month_status_count_leaves_named_roster_unchanged():
    mem = memory(NAMES[:3])
    mem['_run_identity'] = dict(IDENTITY)
    before = dict(mem['recruit_roster'])
    _failed_month_roster({'policy': mem})
    assert 'country_general_count' not in mem
    assert mem['recruit_roster'] == before
    assert r.LAST_COMPLETE_KEY not in mem


def test_confirmed_joins_add_to_the_kept_count_and_departures_subtract():
    mem = memory(NAMES[:3])
    mem['_run_identity'] = dict(IDENTITY)
    r._remember_complete(mem, dict(mem['recruit_roster'], complete=True))
    assert r.record_join(mem, 'ココット') is True
    assert r.record_join(mem, 'ココット') is False  # duplicate announcement
    assert r.record_join(mem, 'どうし') is False  # already on the list
    assert r.record_join(mem, '') is False
    assert mem[r.PENDING_JOINS_KEY] == ['ココット']
    # A confirmed departure removes a joined name first, then a listed one.
    assert r.record_departure(mem, 'ココット') is True
    assert mem[r.PENDING_JOINS_KEY] == []
    assert r.record_departure(mem, NAMES[1]) is True
    assert mem[r.LAST_COMPLETE_KEY]['names'] == [NAMES[0], NAMES[2]]
    assert r.record_departure(mem, 'だれか') is False
    # A new complete list clears the pending joins (it already contains them).
    r.record_join(mem, 'ココット')
    r._remember_complete(mem, dict(mem['recruit_roster'], complete=True))
    assert r.PENDING_JOINS_KEY not in mem


def test_observed_member_records_a_join_and_invalidate_keeps_the_count():
    mem = memory(NAMES[:3])
    mem['_run_identity'] = dict(IDENTITY)
    receipt = dict(mem['recruit_roster'], complete=True, identity=dict(IDENTITY))
    mem['recruit_roster'] = dict(receipt)
    mem['roster_survey'] = {
        'schema': 1, 'identity': dict(IDENTITY), 'scope': [1, '1-7'], 'receipt': dict(receipt),
        'statuses': {name: {'general': name, 'month': '1-7', 'observed_chapter': 1,
                            'observed_tick': 95, 'broken': False} for name in NAMES[:3]},
        'dirty': {}, 'defeated': []}
    r._remember_complete(mem, receipt)
    r.observed_member(mem, ['ココット'])
    assert mem[r.PENDING_JOINS_KEY] == ['ココット']
    assert mem[r.LAST_COMPLETE_KEY]['names'] == NAMES[:3]
    assert r.completed_survey(mem) is None  # the old survey no longer applies
    assert mem[r.LAST_COMPLETE_KEY]['names'] == NAMES[:3]


@pytest.mark.parametrize('held_payroll', [False, True])
def test_new_roster_names_update_kept_count_without_current_status_survey(held_payroll):
    # g1147: the previous complete roster had four names, while the current
    # page visibly contained six. A month change left no reusable survey.
    mem = memory(NAMES[:4])
    mem['_run_identity'] = dict(IDENTITY)
    r._remember_complete(mem, dict(mem['recruit_roster'], identity=dict(IDENTITY)))
    mem.update(month='1-8', tick=110)
    mem.pop('recruit_roster')
    if held_payroll:
        # Even an existing bill containing the new names must not suppress
        # the independent count update on a later roster observation.
        mem['payroll_membership_hold'] = {
            'schema': 1, 'identity': dict(IDENTITY), 'scope': [1, '1-8'],
            'wages': {name: r.fixed_wage(name) for name in NAMES[:6]},
            'saturated': False}
    r.page(mem, NAMES[:6])
    r.page(mem, NAMES[:6])
    assert mem[r.PENDING_JOINS_KEY] == NAMES[4:6]
    assert mem[r.LAST_COMPLETE_KEY]['names'] == NAMES[:4]
    assert len(mem[r.LAST_COMPLETE_KEY]['names']) + len(mem[r.PENDING_JOINS_KEY]) == 6
    # Seeing a page updates membership additions, not full-list/status proof.
    assert r.fresh(mem)['names'] == NAMES[:6]
    assert r.fresh(mem)['complete'] is False
    assert r.completed_survey(mem) is None
    assert 'country_general_count' not in mem
    assert ('payroll_membership_hold' in mem) is held_payroll


def test_confirmed_departure_keeps_a_number_and_refreshes_the_kept_list():
    mem = memory(NAMES[:3])
    mem['_run_identity'] = dict(IDENTITY)
    receipt = dict(mem['recruit_roster'], complete=True, identity=dict(IDENTITY))
    mem['recruit_roster'] = dict(receipt)
    mem['roster_survey'] = {
        'schema': 1, 'identity': dict(IDENTITY), 'scope': [1, '1-7'], 'receipt': dict(receipt),
        'statuses': {name: {'general': name, 'month': '1-7', 'observed_chapter': 1,
                            'observed_tick': 95, 'broken': False} for name in NAMES[:3]},
        'dirty': {}, 'defeated': [NAMES[1]]}
    r._remember_complete(mem, receipt)
    assert r.forget_defeated(mem, NAMES[1]) is True
    assert mem[r.LAST_COMPLETE_KEY]['names'] == [NAMES[0], NAMES[2]]
    assert r.LAST_COMPLETE_KEY in mem  # the card subtracts instead of showing 不明


def test_month_country_status_count_is_retained_for_this_month_only():
    mem = memory(NAMES[:3])
    mem['_run_identity'] = dict(IDENTITY)
    _month_roster({'policy': mem})
    marker = mem['country_general_count']
    assert marker['scope'] == [mem['chapter'], mem['month']]
    assert marker['count'] == 10
    assert not mem.get('month_roster_scan')
    # A second monthly-menu visit must not trigger a names scan.
    mem['shop'] = {'key': mem['month'], 'items': [], 'merchant_done': True,
                   'soldiers': 0, 'soldiers_done': True, 'egg': 'done',
                   'recruit': 'skipped', 'chikujou': 'done', 'reserve': 0,
                   'recruit_reserve': 0, 'closed': True}
    from test_hanjuku_chart_bot import month_canvas
    from docich.hanjuku_screen import parse
    before = len([row for row in mem.get('_records') or []
                  if row.get('decision') == 'house_scan_started'])
    frame = month_canvas(250, on='メインメニュー', month=7)
    assert house.step(parse(frame), mem, frame) is None
    after = len([row for row in mem.get('_records') or []
                 if row.get('decision') == 'house_scan_started'])
    assert after == before


def test_a_full_country_at_the_cap_needs_no_recruit_even_with_blank_garrisons(monkeypatch):
    """g1163 2026-11-14 00:0x: country 32 = MAX, month still logged roster_unknown."""
    from docich.hanjuku.os_layer.roster import MAX_GENERALS, run_identity
    # The production month could not derive the target at all; the cap alone
    # makes a recruit pointless.
    monkeypatch.setattr(p, '_recruit_target', lambda mem: None)
    mem = memory(NAMES[:2], False, 1)
    identity = {'game': 'hanjuku-hero', 'runtime_id': 'r', 'generation': 1, 'lease_id': 'x'}
    mem['_run_identity'] = identity
    mem['country_general_count'] = {'count': MAX_GENERALS, 'scope': [1, '1-7'],
                                    'identity': run_identity(identity)}
    assert p._recruit_sufficient(mem)
