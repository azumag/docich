"""Event-only stock, bounded discovery and carried rare-card battle behavior."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from docich import hanjuku_policy as policy, hanjuku_chart as chart, hanjuku_chart_adjust as adjust
from docich.hanjuku_font import TextLine, UNKNOWN
from docich.hanjuku_screen import Screen, Battle
from docich.hanjuku.state.regions import plan as _plan_region

RARE = 'キャトルミュー'


def inventory(names, selected=55, remaining=3):
    return {'rows': [{'card': name, 'stock': stock, 'y': 55 + 16*i}
                     for i, (name, stock) in enumerate(names)],
            'selected_y': selected, 'remaining': remaining}


def memory(boss=False, confirmed=True):
    step = '1-B1' if boss else '1-A1'
    order = next(o for o in chart.orders(1) if o['step'] == step)
    mem = {'chapter': 1, 'month': '1-10', 'active': step, 'picked': [],
           'rare_card_kit': {step: [RARE]}, 'order_context': {step: {
               'observed_metric': {'cards': [RARE] if confirmed else []}}}, '_records': []}
    return order, mem


def test_measured_inventory_accepts_five_event_cards():
    def line(y, x, text):
        return TextLine(y, tuple((x + i*8, ch) for i, ch in enumerate(text)))
    screen = Screen(lines=[line(31,136,'きりふだセレクト'),line(31,208,'あと3こ'),
                           line(55,160,RARE),line(55,232,'5'),
                           line(127,136,'バトルようのきりふだです')],
                    hand=(138,49,156,62), text='')
    screen.kind = 'card_select'
    assert policy._measured_card_select(screen)['rows'] == [{'y':55,'card':RARE,'stock':5}]
    assert RARE in policy.CARD_NAMES and RARE in adjust.CARD_NAMES


def test_measured_inventory_accepts_unknown_in_static_footer():
    def line(y, x, text):
        return TextLine(y, tuple((x + i*8, ch) for i, ch in enumerate(text)))
    screen = Screen(lines=[line(31,136,'きりふだセレクト'),line(31,208,'あと3こ'),
                           line(55,160,RARE),line(55,232,'5'),
                           line(127,136,'バトルよ' + UNKNOWN + 'のきりふだです')],
                    hand=(138,49,156,62), text='')
    screen.kind = 'card_select'
    inventory = policy._measured_card_select(screen)
    assert inventory is not None
    assert inventory['rows'] == [{'y':55,'card':RARE,'stock':5}]


@pytest.mark.parametrize('month', ['1-10', None])
def test_boss_cattlemyu_joins_by_unified_priority_not_the_rare_override(month):
    order, mem = memory(boss=True)
    mem.pop('rare_card_kit');mem['month']=month
    scan_key = month or 'chapter-1:unknown'
    mem['rare_scan_month'] = scan_key
    mem['card_stock'] = {RARE: 5, 'クースカン': 1, 'ノリウツール': 1}
    # Boss orders no longer let rank-10 キャトルミュー replace the whole kit as
    # a rare override. It is still a boss-carry candidate at its priority rank.
    assert policy._rare_card_inventory(None,mem,order,inventory([(RARE,5)])) is None
    assert 'rare_card_kit' not in mem
    wanted = policy._deploy_cards(order, mem)
    # 28 + 11 + 13 = 52 は敵卵ルールのID上限を越える。厳格チャート札を外してまで
    # キャトルミューを入れず、レア上書きもしない。
    assert policy._strong_card_inventory(mem, order, inventory([(RARE,5)]), wanted) is False
    assert 'strong_card_kit' not in mem
    cards = policy._deploy_cards(order,mem)
    assert cards == ['クースカン', 'ノリウツール']
    assert sum(policy.CARD_IDS[c] for c in cards) < 48 and len(cards) <= 3


@pytest.mark.parametrize('picked,stock,remaining', [(['イッテツーン'],5,2),([],0,3),([],5,0)])
def test_no_kit_change_after_pick_or_without_measured_available_stock(picked,stock,remaining):
    order, mem = memory()
    mem.pop('rare_card_kit');mem['picked'] = picked
    policy._rare_card_inventory(None,mem,order,inventory([(RARE,stock)],remaining=remaining))
    assert not mem.get('rare_card_kit')


def _down_presses(actions):
    """Rows a sweep observation moves: up to four downs (v601)."""
    assert isinstance(actions, list) and actions
    assert all(a == policy.pad('down') for a in actions), actions
    assert 1 <= len(actions) <= 4
    return len(actions)


def test_four_row_inventory_is_scanned_boundedly_and_rewound():
    order,mem=memory();mem.pop('rare_card_kit')
    rows=inventory([('イッテツーン',3),('ブラッキー',2),('ノリウツール',1),('クースカン',1)])
    presses=0
    while presses < policy.RARE_SCAN_LIMIT:
        out=policy._rare_card_inventory(None,mem,order,rows)
        if not out:
            break
        presses+=_down_presses(out)
    for _ in range(policy.RARE_SCAN_LIMIT):
        out=policy._rare_card_inventory(None,mem,order,rows)
        if not out:
            break
        assert all(a == policy.pad('up') for a in out) and 1 <= len(out) <= 4
    assert policy._rare_card_inventory(None,mem,order,rows) is None
    assert policy._deploy_cards(order,mem) == list(order['cards'])


@pytest.mark.parametrize('month', ['1-10', None])
def test_hidden_rare_row_becomes_usable_during_inventory_sweep(month):
    order,mem=memory();mem.pop('rare_card_kit');mem['month']=month
    assert _down_presses(policy._rare_card_inventory(None,mem,order,inventory([
        ('イッテツーン',3),('ブラッキー',2),('ノリウツール',1),('クースカン',1)]))) >= 1
    assert policy._rare_card_inventory(None,mem,order,inventory([(RARE,5)])) == []
    assert mem['rare_card_kit'][order['step']] == [RARE]


def test_no_rare_tactic_without_actual_carry_or_after_selected_use():
    order,mem=memory(confirmed=False)
    assert not any(t['card']==RARE for t in policy._tactics(mem,order['step']))
    _plan_region(mem)['order_context'][order['step']]['observed_metric']['cards']=[RARE]
    assert policy._tactics(mem,order['step'])[0]['card']==RARE
    mem['kit_spent']={order['step']:[RARE]}
    assert not any(t['card']==RARE for t in policy._tactics(mem,order['step']))


def test_normal_general_uses_carried_rare_before_clash():
    order,mem=memory()
    mem['battle']={'enemy':'ミント','ally':chart.HERO,'enemy_hp':70,'ally_hp':80,
        'start_enemy_hp':70,'start_ally_hp':80,'step':order['step'],'cards_used':[],
        'side':'attack','castle':'キカンドン','clashed':False,'planned_cards':[RARE]}
    _plan_region(mem)['card_override']={order['step']:['イッテツーン']}
    screen=Screen(lines=[],hand=None,text='');screen.kind='battle'
    screen.battle=Battle(enemy='ミント',ally=chart.HERO,enemy_hp=70,ally_hp=80)
    assert policy.battle_step(screen,mem)==[policy.pad('b')]
    assert mem['battle']['card_flow']['card']==RARE
    assert not mem['battle']['clashed']


def test_boss_kit_rare_stays_reserved_until_measured_boss_entry():
    order,mem=memory(boss=True)
    cur={'step':order['step'],'enemy':'ソーピニヨン'}
    assert policy._available_rare_tactic(mem,cur) is None
    cur.update(enemy='クイーン',castle='けっかい',side='attack',entry_evidence='measured_boss_entry')
    assert policy._available_rare_tactic(mem,cur)['card']==RARE


@pytest.mark.parametrize('move', ['here', policy.pad('down'), policy.pad('up')])
def test_egg_menu_returns_once_to_use_rare_instead_of_summoning(monkeypatch, move):
    order,mem=memory();mem['battle']={'step':order['step'],'enemy':'ミント',
        'ally':chart.HERO,'enemy_hp':80,'ally_hp':80,'cards_used':[], 'cards_selected':[],
        'side':'attack'}
    screen=Screen(lines=[],hand=None,text='こうげきもうこうげきたまごをつかう');screen.kind='egg_battle_menu'
    assert policy.egg_battle_step(screen,mem)==[policy.pad('b')]
    assert mem['battle']['rare_egg_command_return'] is True
    screen.kind='battle_menu';screen.text='たまごをつかうきりふだたいきゃく'
    monkeypatch.setattr(policy,'_battle_menu_to',lambda s,label:move)
    assert policy.battle_menu_step(screen,mem)==([policy.pad('a')] if move == 'here' else [move])
    assert mem['battle']['card_flow']['card']==RARE
    if move != 'here':
        assert policy.battle_menu_step(screen,mem)==[move]  # not yet on the observed card row
        monkeypatch.setattr(policy,'_battle_menu_to',lambda s,label:'here')
        assert policy.battle_menu_step(screen,mem)==[policy.pad('a')]
    assert mem['battle']['card_flow']['stage']=='list'


def test_survival_prefers_visible_rare_and_event_card_cannot_be_purchased():
    assert policy._rescue_card(['ミックミー',RARE],{'enemy':'ミント'})==RARE
    with pytest.raises(ValueError,match='invalid purchase card'):
        adjust._purchases({'month':[1,10],'cards':[[RARE,5]]})


def test_deploy_discovers_hidden_rare_then_plans_only_measured_selection():
    from test_hanjuku_sortie_evidence import memory, measured_card_select
    mem=memory();mem.pop('rare_scan_month')
    # Rare override remains a non-boss behavior; boss orders use the unified
    # boss-carry priority instead (docich#6462).
    mem['active']='1-A1';mem['orders']={'1-A1':'pending'};mem['sortie_general']={'1-A1':'ゼウス'}
    assert _down_presses(policy.deploy_step(measured_card_select(),mem)) >= 1
    assert mem['_records'][-1]['decision']=='sortie_input'
    assert mem['picked']==[]
    screen=measured_card_select((RARE,),stock='5')
    assert policy.deploy_step(screen,mem)==[]
    assert mem['picked']==[]
    assert policy.deploy_step(screen,mem)==[policy.pad('a')]
    assert mem['picked']==[RARE]
    assert mem['_records'][-1]['observed_metric']['stock']==5


def test_zero_slots_never_trigger_discovery_input():
    order,mem=memory();mem.pop('rare_card_kit')
    assert policy._rare_card_inventory(None,mem,order,inventory([
        ('イッテツーン',3),('ブラッキー',2),('ノリウツール',1),('クースカン',1)],remaining=0)) is None
    assert not mem.get('rare_scan')


def test_second_sortie_in_same_month_reuses_measured_cattlemyu_card_stock():
    """#4877: measured positive card_stock carries キャトルミュー even after rare_scan_month is set."""
    order, mem = memory(boss=False)
    mem.pop('rare_card_kit')
    mem['rare_scan_month'] = mem['month']
    mem['card_stock'] = {RARE: 36, 'イッテツーン': 99}
    top_four = inventory([('イッテツーン', 99), ('ブラッキー', 99), ('フットバース', 99), ('ダンスライン', 99)])
    assert policy._rare_card_inventory(None, mem, order, top_four) == []
    kit = mem['rare_card_kit'][order['step']]
    assert kit[0] == RARE
    assert sum(policy.CARD_IDS[c] for c in kit) < 48
    assert mem['_records'][-1]['observed_metric']['stock_source'] == 'card_stock'


def test_cached_cattlemyu_is_not_used_when_panel_short_or_dropped_or_boss():
    top_four = inventory([('イッテツーン', 99), ('ブラッキー', 99), ('フットバース', 99), ('ダンスライン', 99)])
    # Short panel (<4 rows) without キャトルミュー proves it absent.
    order, mem = memory(boss=False)
    mem.pop('rare_card_kit')
    mem['rare_scan_month'] = mem['month']
    mem['card_stock'] = {RARE: 5}
    assert policy._rare_card_inventory(None, mem, order, inventory([('イッテツーン', 99), ('ブラッキー', 99)])) is None
    assert not mem.get('rare_card_kit')
    # Dropped in this sortie: do not re-add.
    mem['card_drop'] = {order['step']: [RARE]}
    assert policy._rare_card_inventory(None, mem, order, top_four) is None
    assert not mem.get('rare_card_kit')
    # Boss order keeps Balmung/strict boss priority when キャトルミュー is off-screen.
    border, bmem = memory(boss=True)
    bmem.pop('rare_card_kit')
    bmem['rare_scan_month'] = bmem['month']
    bmem['card_stock'] = {RARE: 36}
    assert policy._rare_card_inventory(None, bmem, border, top_four) is None
    assert not bmem.get('rare_card_kit')


def test_cached_cattlemyu_does_not_close_rare_scan_month_and_scroll_captures_balmung(monkeypatch):
    """#4882: キャッシュ採用では rare_scan_month を早閉じせず、スクロール通過時のバルムンク在庫も記録する。"""
    from types import SimpleNamespace
    from docich.hanjuku.flows import deploy
    order, mem = memory(boss=False)
    mem.pop('rare_card_kit')
    mem['month'] = '41-9'
    mem['card_stock'] = {RARE: 18}
    top_four = inventory([('イッテツーン', 99), ('ブラッキー', 99), ('フットバース', 99), ('ダンスライン', 99)])
    assert policy._rare_card_inventory(None, mem, order, top_four) == []
    assert mem['rare_card_kit'][order['step']][0] == RARE
    assert mem.get('rare_scan_month') != '41-9'

    # rare_card_kit 確定後の card_scroll 中に バルムンク が映ったら balmung_held を更新する。
    mid_rows = inventory([('ゼンマイン', 99), ('バルムンク', 40), ('ミックミー', 99), ('グルミー', 9)])
    monkeypatch.setattr(deploy, '_order', lambda _m: order)
    monkeypatch.setattr(deploy, '_measured_card_select', lambda _s: mid_rows)
    screen = SimpleNamespace(kind='card_select', text='', lines=(), cursor=None, hand=None, selected=None)
    deploy.deploy_step(screen, mem)
    assert mem.get('balmung_held') == {'month': '41-9', 'stock': 40}


def test_move_order_does_not_spend_cattlemyu():
    """#4891: 自軍城への移動注文(purpose=='move')ではキャトルミューを携行・消費しない。"""
    order, mem = memory(boss=False)
    move_order = {**order, 'purpose': 'move', 'cards': ()}
    mem.pop('rare_card_kit')
    mem['card_stock'] = {RARE: 18}
    top_four = inventory([('イッテツーン', 99), ('ブラッキー', 99), ('フットバース', 99), ('ダンスライン', 99)])
    assert policy._rare_card_inventory(None, mem, move_order, top_four) is None
    assert policy._rare_card_inventory(None, mem, move_order, inventory([(RARE, 18)])) is None
    assert not mem.get('rare_card_kit')
