"""Survival actions must open a real menu and select only observed resources."""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest
from docich import hanjuku_policy as p
from docich.hanjuku_screen import Battle, Screen, parse
from docich.hanjuku_font import TextLine
from docich.hanjuku_bot import decide
from test_hanjuku_chart_bot import Canvas
from docich.hanjuku.state.regions import plan as _plan_region


def memory(hp=30, enemy=50):
    return {'chapter': 1, 'battle': {
        'enemy': 'ミント', 'ally': 'どうし', 'start_enemy_hp': 60, 'start_ally_hp': 90,
        'enemy_hp': enemy, 'ally_hp': hp, 'step': None, 'cards_used': [],
        'card_evidence_version': 1}}


def battle(mem):
    cur = mem['battle']
    return Screen([], None, '', kind='battle', battle=Battle(
        cur['enemy'], cur['enemy_hp'], cur['ally'], cur['ally_hp']))


def menu(labels=('たまごをつかう', 'きりふだ', 'たいきゃく'), selected=0, kind='battle_menu'):
    lines = [TextLine(175 + 16*i, tuple((160+8*j, ch) for j, ch in enumerate(label)))
             for i, label in enumerate(labels)]
    hand = None if selected is None else (138, 169+16*selected, 156, 181+16*selected)
    return Screen(lines, hand, ''.join(labels), kind=kind)


def grey_menu_label(screen, label):
    """Move one synthetic command row to the disabled grey row set."""
    compact = label.replace(' ', '')
    grey = [line for line in screen.lines
            if line.text.replace(' ', '').startswith(compact)]
    if not grey:
        return screen
    screen.lines = [line for line in screen.lines if line not in grey]
    screen.menu_rows = [line for line in (screen.menu_rows or ()) if line not in grey]
    screen.grey_menu_rows = list(getattr(screen, 'grey_menu_rows', None) or ()) + grey
    screen.text = (screen.text or '').replace(label, '')
    return screen


def test_danger_opens_menu_then_selects_visible_heal_before_damage():
    mem = memory()
    assert p.battle_step(battle(mem), mem) == [p.pad('b')]
    assert p.battle_menu_step(menu(), mem) == [p.pad('down')]
    assert p.battle_menu_step(menu(selected=1), mem) == [p.pad('a')]
    cards = ('デッドガン', 'グリンボー', 'エンジェリン')
    assert p.card_list_step(menu(cards, kind='text'), mem) == [p.pad('down')]
    assert p.card_list_step(menu(cards, selected=1, kind='text'), mem) == [p.pad('down')]
    assert p.card_list_step(menu(cards, selected=2, kind='text'), mem) == [p.pad('a')]
    assert mem['battle']['cards_selected'] == ['エンジェリン']
    assert mem['battle']['cards_used'] == []
    assert mem['battle']['card_consumption_complete'] is False
    # Selection is not a receipt; two clear melee readings retain that distinction.
    p.battle_step(battle(mem), mem)
    p.battle_step(battle(mem), mem)
    assert mem['battle']['cards_unclassified'] == ['エンジェリン']
    assert not mem['battle']['card_flow']


@pytest.mark.parametrize('cards', [('デッドガン', 'ブレイコウ'), ()])
def test_no_safe_card_returns_to_parent_menu_and_uses_egg(cards):
    mem = memory()
    p.battle_step(battle(mem), mem)
    p.battle_menu_step(menu(selected=1), mem)
    for _ in range(4 if not cards else 1):
        actions = p.card_list_step(menu(cards, kind='text'), mem)
    assert actions == [p.pad('b')]
    assert mem['battle']['card_flow'] is None
    assert p.battle_menu_step(menu(selected=1), mem) == [p.pad('up')]
    assert p.battle_menu_step(menu(), mem) == [p.pad('a')]
    assert mem['battle']['survival']['egg_attempted']
    # Allow the menu to fade after selection; one failed summon gets the
    # bounded second selection before the menu is treated as spent.
    for _ in range(3):
        assert p.battle_menu_step(menu(), mem) == []
    assert p.battle_menu_step(menu(), mem) == [p.pad('a')]
    assert mem['battle']['survival']['egg_attempts'] == 2
    for _ in range(3):
        assert p.battle_menu_step(menu(), mem) == []
    assert p.battle_menu_step(menu(), mem) == [p.pad('b')]


def test_white_egg_menu_stays_with_survival_before_okunote():
    mem = memory(27, 29)
    mem['battle']['survival'] = {
        'opens': 1, 'menu_ticks': 0, 'cards_checked': 0,
        'cards_attempted': [], 'egg_attempted': False, 'egg_priority': True}
    screen = menu()
    screen.hidden_battle_commands = True
    assert p.battle_menu_step(screen, mem) == [p.pad('a')]
    assert mem['battle']['egg_selected'] == 1
    assert mem['battle']['survival']['egg_attempted']
    assert not any(r.get('decision') == 'battle_okunote_risk_declined'
                   for r in mem.get('_records', []))


def test_blank_survival_menu_is_unread_not_unavailable():
    mem = memory(6, 50)
    mem['egg_uses'] = {'どうし': 1}
    assert p.battle_step(battle(mem), mem) == [p.pad('b')]
    blank = Screen([], None, '', kind='battle_menu', menu_cursor=176)
    assert p.battle_menu_step(blank, mem) == []
    assert p.battle_menu_step(blank, mem) == []
    assert p.battle_menu_step(blank, mem) == [p.pad('b')]
    rescue = mem['battle']['survival']
    assert not rescue.get('exhausted')
    assert mem['battle']['egg_menu_unread_seen'] is True
    assert any(r['decision'] == 'battle_survival_menu_unread' for r in mem['_records'])
    assert not any(r['decision'] == 'battle_survival_unavailable' for r in mem['_records'])
    assert p.battle_step(battle(mem), mem) == [p.pad('b')]


def test_rescue_prefers_a_card_that_drops_the_enemy_egg():
    # gcgx: 卵落 > (敵+味方 max HP) mod 16, with the fixed char.csv HP
    # (クミン27 + ココット24 = 51 -> 余り3): グリンボー(4) drops, ブラッキー(3)
    # does not. A wounded start reading must not change this.
    cur = memory()['battle']
    cur.update(enemy='クミン', ally='ココット', start_enemy_hp=12, start_ally_hp=9,
               enemy_hp=12, ally_hp=9)
    assert p._rescue_card({}, ['ブラッキー', 'グリンボー'], cur) == 'グリンボー'


def test_rescue_keeps_the_heal_and_fixed_order_when_nothing_drops():
    cur = memory()['battle']
    cur.update(enemy='ブリー', ally='ココット')       # 29+24 = 53 -> 余り5
    # グリンボー(4) is not greater than 5, so the fixed order stands.
    assert p._rescue_card({}, ['ブラッキー', 'グリンボー'], cur) == 'ブラッキー'
    assert p._rescue_card({}, ['エンジェリン', 'ブラッキー'], cur) == 'エンジェリン'
    # An eggless enemy never spends a card on a drop.
    assert p._rescue_card({}, ['ブラッキー', 'グリンボー'], {**cur, 'enemy': 'バジル'}) == 'ブラッキー'
    # An unknown general's max HP fails closed to the fixed order.
    assert p._rescue_card({}, ['グリンボー', 'ブラッキー'],
                          {**cur, 'enemy': 'アルベルト'}) == 'グリンボー'
    assert p._rescue_card({}, ['グリンボー', 'ブラッキー'],
                          {**cur, 'ally': 'だれか'}) == 'グリンボー'


def test_critical_menu_opens_an_egg_drop_card_before_the_egg():
    # Owner 2026-12-18: 卵落とし札があるときは卵より先にその札を使う。
    # クミン27+ココット24=51（余り3）なのでグリンボー(卵落4)は成立する。
    mem = memory(10, 50)
    mem['battle'].update(enemy='クミン', ally='ココット', planned_cards=['グリンボー'])

    assert p.battle_menu_step(menu(), mem) == [p.pad('down')]
    assert p.battle_menu_step(menu(selected=1), mem) == [p.pad('a')]
    rescue = mem['battle']['survival']
    assert rescue['cards_checked'] == 1
    assert not rescue.get('egg_attempted')
    rec = [r for r in mem['_records'] if r.get('decision') == 'battle_survival_select'][-1]
    assert rec['observed_metric']['label'] == 'きりふだ'
    assert rec['observed_metric']['egg_drop_card_priority'] is True


def test_egg_before_retreat_does_not_preempt_an_active_egg_drop_card_path():
    # 卵優先の開放判断が既に進行中の卵落とし札フローを中断すると、
    # 「札より卵」になり直す。進行中の使用経路は先に終わらせる。
    mem = memory(10, 50)
    mem['egg_uses'] = {'ココット': 1}
    mem['battle'].update(enemy='クミン', ally='ココット', planned_cards=['グリンボー'],
                         cards_selected=['グリンボー'],
                         card_flow={'card': 'グリンボー', 'stage': 'announce',
                                    'selection_planned': True})
    flow = dict(mem['battle']['card_flow'])

    p.battle_step(battle(mem), mem)

    assert mem['battle']['card_flow']['card'] == flow['card']
    assert mem['battle']['card_flow']['stage'] == flow['stage']
    assert not any(r.get('decision') == 'battle_egg_before_retreat' for r in mem.get('_records', []))


def test_critical_menu_keeps_the_egg_first_when_the_card_cannot_drop_the_egg():
    # 同じ組み合わせではブラッキー(卵落3)は余り3を超えないため、
    # 瀕死の卵救済を遅らせない。
    mem = memory(10, 50)
    mem['battle'].update(enemy='クミン', ally='ココット', planned_cards=['ブラッキー'])

    assert p.battle_menu_step(menu(), mem) == [p.pad('a')]
    assert mem['battle']['survival']['egg_attempted'] is True
    rec = [r for r in mem['_records'] if r.get('decision') == 'battle_survival_select'][-1]
    assert rec['observed_metric']['label'] == 'たまごをつかう'
    assert rec['observed_metric']['egg_drop_card_priority'] is False


def test_rescue_selection_records_the_egg_drop_evidence():
    mem = memory()
    mem['battle'].update(enemy='クミン', ally='ココット', start_enemy_hp=27,
                         start_ally_hp=24, enemy_hp=24, ally_hp=22)
    p.battle_step(battle(mem), mem)
    p.battle_menu_step(menu(selected=1), mem)
    cards = ('ブラッキー', 'グリンボー')
    assert p.card_list_step(menu(cards, kind='text'), mem) == [p.pad('down')]
    assert p.card_list_step(menu(cards, selected=1, kind='text'), mem) == [p.pad('a')]
    rec = mem['_records'][-1]
    assert rec['card'] == 'グリンボー'
    assert rec['observed_metric']['egg_drop'] == {
        'value': 4, 'threshold': 4, 'max_hp_sum': 51, 'drops': True}


def test_empty_battle_card_list_on_a_text_screen_backs_out_instead_of_mashing_a():
    # g452 07:14: ヴィーナス had spent both carried イッテツーン; the next battle
    # re-planned them, opened an empty きりふだ list (no card name readable)
    # and the legacy fallback pressed A until the run stalled.
    mem = memory()
    mem['battle'].update(step='I:x:1', card_flow={'card': 'イッテツーン', 'stage': 'list'})
    state = {'policy': mem}
    c = Canvas((20, 20, 20))
    c.text(176, 176, 'きりふだは')
    c.text(176, 192, 'ありません')
    actions, state = decide(c.frame(), state)
    assert actions == [p.pad('b'), p.pad('b')]
    assert not state['policy']['battle'].get('card_flow')
    assert state['policy']['battle']['cards_empty_observed'] is True
    assert not state['policy']['battle'].get('cards_missing')
    assert state['_records'][-1]['decision'] == 'battle_card_missing'


def test_no_card_row_uses_readable_egg_despite_learned_pass():
    mem = memory()
    mem['indep_menu_action'] = 'pass'
    p.battle_step(battle(mem), mem)
    assert p.battle_menu_step(menu(('たまごをつかう',)), mem) == [p.pad('a')]


def test_live_white_egg_row_outranks_a_zero_count():
    # g1635 ch12 24-6 ガスパチョ: 卵0の台帳側だけを見て白行のメニューを
    # 閉じると、危険HPの再確認Bが敗北へ間に合わない。実画面の白行を選ぶ。
    mem = memory()
    mem['egg_uses'] = {'どうし': 0}
    p.battle_step(battle(mem), mem)
    assert p.battle_menu_step(menu(('たまごをつかう',)), mem) == [p.pad('a')]
    assert mem['battle']['survival']['egg_attempted'] is True


def test_greyed_egg_and_unsafe_cards_are_not_selected():
    mem = memory()
    p.battle_step(battle(mem), mem)
    p.battle_menu_step(menu(('きりふだ',)), mem)
    assert p.card_list_step(menu(('ブレイコウ',), kind='text'), mem) == [p.pad('b')]
    assert p.battle_menu_step(menu(('きりふだ',)), mem) == [p.pad('b')]
    assert mem['battle']['survival']['exhausted']
    assert p.battle_step(battle(mem), mem)[0] == p.pad('a', 3)


@pytest.mark.parametrize('hp,enemy,needed', [(36,50,True),(37,50,True),(13,10,True),
                                         (12,10,True),(0,50,False),(30,0,False),
                                         (None,50,False),(90,90,False)])
def test_thresholds(hp, enemy, needed):
    assert p._survival_needed(memory(hp, enemy)['battle']) is needed


def test_tutorial_does_not_attempt_unavailable_menu():
    mem = memory(1, 8)
    mem['battle'].update(enemy='だいじん', start_enemy_hp=90)
    assert not p._survival_needed(mem['battle'])
    assert p.battle_step(battle(mem), mem)[0] == p.pad('a', 3)


def test_unreadable_cursor_and_missing_menu_are_bounded():
    mem = memory()
    # The hero's losing-trade recheck is covered separately; this contract is
    # the generic unreadable/missing-menu bound.
    mem['battle']['ally'] = 'クミン'
    for opening in range(3):
        if opening == 0:
            assert p.battle_step(battle(mem), mem) == [p.pad('b')]
        for _ in range(p.COMMAND_OPEN_RETRIES):
            mem['battle']['command_open_pending']['issued_at'] -= p.COMMAND_OPEN_CONFIRM_SECONDS
            assert p.battle_step(battle(mem), mem) == [p.pad('b')]
        mem['battle']['command_open_pending']['issued_at'] -= p.COMMAND_OPEN_CONFIRM_SECONDS
        action = p.battle_step(battle(mem), mem)
        if opening < 2:
            assert action == [p.pad('b')]   # expired transport retries fall through to the next bounded opening
        else:
            assert action[0] == p.pad('a', 3)
    for _ in range(12):
        assert p.battle_menu_step(menu(selected=None), mem) == []
    assert p.battle_menu_step(menu(selected=None), mem) == [p.pad('b')]


def test_missing_retreat_menu_still_exhausts_its_original_three_openings():
    mem = memory(9, 26)
    mem['battle'].update(ally=p.NAME, enemy='キャンディー', start_ally_hp=23,
                        start_enemy_hp=26, side='attack', planned_cards=[])
    # HP9 is critical, but even that menu-open B is a toggle: a dropped press
    # gets only the bounded transport retries, then falls through to the next
    # original opening. Age only the synthetic receipt after the hold.
    for opening in range(3):
        if opening == 0:
            assert p.battle_step(battle(mem), mem) == [p.pad('b')]
        assert mem['battle']['hero_retreat']['opens'] == opening + 1
        for retry in range(1, p.COMMAND_OPEN_RETRIES + 1):
            mem['battle']['command_open_pending']['issued_at'] -= p.COMMAND_OPEN_CONFIRM_SECONDS
            assert p.battle_step(battle(mem), mem) == [p.pad('b')]
            assert mem['battle']['command_open_pending']['open_retries'] == retry
            assert mem['battle']['hero_retreat']['opens'] == opening + 1
        mem['battle']['command_open_pending']['issued_at'] -= p.COMMAND_OPEN_CONFIRM_SECONDS
        action = p.battle_step(battle(mem), mem)
        if opening < 2:
            assert action == [p.pad('b')]
    for _ in range(40):
        p.battle_step(battle(mem), mem)
        pending = mem['battle'].get('command_open_pending')
        if not pending:
            break
        pending['issued_at'] -= p.COMMAND_OPEN_CONFIRM_SECONDS
    assert mem['battle']['hero_retreat']['opens'] == 3
    assert not mem['battle'].get('command_open_pending')
    assert not mem['battle']['hero_retreat'].get('selected')


@pytest.mark.parametrize('hp,enemy', [(0, 26), (23, 0)])
def test_zero_hp_panel_never_waits_for_an_old_opening(hp, enemy):
    mem = memory(23, 26)
    p._human_menu_open(mem['battle'], 'survival')
    mem['battle'].update(ally_hp=hp, enemy_hp=enemy)
    assert p.battle_step(battle(mem), mem) == []


def test_opening_fade_with_high_no_input_streak_never_blindly_confirms():
    mem = memory(23, 26)
    p._human_menu_open(mem['battle'], 'survival')
    frame = Canvas().frame()
    state = {'policy': mem, 'no_input_streak': 999}
    for _ in range(p.COMMAND_OPEN_WAITS):
        actions, state = decide(frame, state)
        assert actions == [{'type': 'wait', 'ms': 50}]
    assert p.command_open_pending_step(parse(frame), state['policy']) == [{'type': 'wait', 'ms': 50}]
    assert state['policy']['battle'].get('command_open_pending')


def test_pending_command_open_outranks_castle_jump_unknown_fade():
    # docich#6857 (g1639 ch11 16-9): ジェラートの後続守備戦で救済Bが
    # 描画途中に落ちたが、出撃元確認の castle jump が unknown frame を
    # 先に抱え込み、致死戦の開放再送時計が一度も進まなかった。
    mem = memory(8, 60)
    cur = mem['battle']
    p._human_menu_open(cur, 'survival', mem)
    cur['command_open_pending']['issued_at'] -= p.COMMAND_OPEN_CONFIRM_SECONDS
    mem['castle_jump'] = {'step': 'order-step', 'source': 'ネペンテ',
                          'phase': 'menu', 'mode': 'reanchor', 'total': 0, 'age': 0}
    actions, state = decide(Canvas().frame(), {'policy': mem})
    assert actions == [p.pad('b')]
    assert state['policy']['battle']['command_open_pending']['open_retries'] == 1


@pytest.mark.parametrize('kind', ['map', 'egg_choice_menu', 'monster_menu'])
def test_another_foreground_clears_the_old_opening(kind):
    mem = memory()
    p._human_menu_open(mem['battle'], 'survival')
    assert p.command_open_pending_step(Screen([], None, '', kind=kind), mem) is None
    assert 'command_open_pending' not in mem['battle']


def test_clipped_command_menu_closes_on_the_opening_deadline_without_a_retry():
    """A clipped command box owns its open receipt separately from transport retries.

    docich#6974's lethal post-egg open had no retry/incomplete record before
    the HP0 terminal cancel. At the ordinary ~1.5s observation cadence the
    frame-counted incomplete-menu budget alone can consume the whole lethal
    window. Once the clipped box has outlived the command-open wall-clock
    deadline, close it so the survival owner can reopen a readable menu.
    """
    mem = memory(20, 25)
    cur = mem['battle']
    p._human_menu_open(cur, 'survival', mem)
    cur['command_open_pending']['issued_at'] -= p.COMMAND_OPEN_CONFIRM_SECONDS
    assert p.battle_menu_pending_step(mem) == [p.pad('b')]
    assert 'command_open_pending' not in cur
    assert not [r for r in mem['_records'] if r['decision'] == 'battle_command_open_retry']
    incomplete = [r for r in mem['_records'] if r['decision'] == 'battle_command_incomplete']
    assert incomplete[-1]['observed_metric']['evidence'] == 'clipped_command_open_expired'
    assert incomplete[-1]['observed_metric']['owner'] == 'survival'


def test_clipped_command_menu_waits_inside_the_opening_deadline():
    mem = memory(20, 25)
    cur = mem['battle']
    p._human_menu_open(cur, 'survival', mem)
    assert p.battle_menu_pending_step(mem) == []
    assert cur.get('command_open_pending')
    assert not [r for r in mem['_records'] if r['decision'] == 'battle_command_incomplete']


def test_clipped_command_menu_uses_the_short_dying_egg_deadline():
    mem = memory(20, 25)
    cur = mem['battle']
    cur['ally'] = 'ガルバンゾー'
    mem['egg_uses'] = {'ガルバンゾー': 1}
    cur['survival'] = {'opens': 1, 'pending_opens': 1, 'menu_ticks': 0}
    p._human_menu_open(cur, 'survival', mem)
    cur['command_open_pending']['issued_at'] -= p.COMMAND_OPEN_CRITICAL_RETRY_SECONDS
    assert p.battle_menu_pending_step(mem) == [p.pad('b')]
    incomplete = [r for r in mem['_records'] if r['decision'] == 'battle_command_incomplete']
    assert incomplete[-1]['observed_metric']['deadline_s'] == p.COMMAND_OPEN_CRITICAL_RETRY_SECONDS


def test_orchestrator_routes_an_expired_clipped_command_to_the_close_owner():
    mem = memory(20, 25)
    cur = mem['battle']
    p._human_menu_open(cur, 'survival', mem)
    cur['command_open_pending']['issued_at'] -= p.COMMAND_OPEN_CONFIRM_SECONDS
    c = Canvas((0, 0, 0))
    c.text(176, 192, 'たまごをつかう')
    actions, state = decide(c.frame(), {'policy': mem})
    assert actions == [p.pad('b')]
    assert 'command_open_pending' not in state['policy']['battle']
    assert any(r['decision'] == 'battle_command_incomplete'
               and (r.get('observed_metric') or {}).get('evidence') == 'clipped_command_open_expired'
               for r in state['_records'])


def test_clipped_command_close_lets_the_survival_owner_reopen_on_the_battle_panel():
    mem = memory(20, 25)
    cur = mem['battle']
    cur.update(ally='ガルバンゾー', start_ally_hp=30, start_enemy_hp=60)
    mem['egg_uses'] = {'ガルバンゾー': 1}
    cur['survival'] = {'opens': 1, 'pending_opens': 1, 'menu_ticks': 0}
    p._human_menu_open(cur, 'survival', mem)
    cur['command_open_pending']['issued_at'] -= p.COMMAND_OPEN_CRITICAL_RETRY_SECONDS
    assert p.battle_menu_pending_step(mem) == [p.pad('b')]

    assert p.battle_step(battle(mem), mem) == [p.pad('b')]
    assert cur['survival']['opens'] == 2
    assert cur['command_open_pending']['owner'] == 'survival'


def test_hp1_conservation_does_not_starve_an_open_already_in_flight():
    mem = memory(30, 1)
    cur = mem['battle']
    p._human_menu_open(cur, 'survival', mem)
    assert p.battle_step(battle(mem), mem) == [{'type': 'wait', 'ms': 50}]
    assert cur['command_open_pending']['waits'] == 1
    assert any(r['decision'] == 'battle_command_open_wait' for r in mem['_records'])
    assert not any(r['decision'] == 'battle_hp1_resource_hold' for r in mem['_records'])


def test_one_hit_finish_does_not_starve_an_open_already_in_flight():
    mem = memory(30, 3)
    cur = mem['battle']
    cur['enemy_soldiers'] = 0
    p._human_menu_open(cur, 'survival', mem)
    assert p.battle_step(battle(mem), mem) == [{'type': 'wait', 'ms': 50}]
    assert cur['command_open_pending']['waits'] == 1
    assert any(r['decision'] == 'battle_command_open_wait' for r in mem['_records'])
    assert not any(r['decision'] == 'battle_one_hit_finish' for r in mem['_records'])


def test_exhausted_opening_owner_cancels_its_wait_without_another_b():
    mem = memory()
    p._human_menu_open(mem['battle'], 'survival')
    mem['battle']['survival'] = {'exhausted': True}
    assert p._command_open_wait(mem, mem['battle']) is None
    assert 'command_open_pending' not in mem['battle']


def test_card_cursor_is_required_and_navigation_bounded():
    mem = memory()
    p.battle_step(battle(mem), mem)
    p.battle_menu_step(menu(selected=1), mem)
    for _ in range(10):
        assert p.card_list_step(menu(('グリンボー',), selected=None, kind='text'), mem) == []
    assert p.card_list_step(menu(('グリンボー',), selected=None, kind='text'), mem) == [p.pad('b')]
    assert not mem['battle'].get('cards_selected')


def test_empty_list_is_routed_without_blind_a_and_eventually_falls_back():
    mem = memory()
    p.battle_step(battle(mem), mem)
    p.battle_menu_step(menu(selected=1), mem)
    state = {'policy': mem}
    c = Canvas((20,20,20))
    c.text(160,175,'きりふだなし')
    actions, state = decide(c.frame(), state)
    assert actions == [p.pad('b')]
    assert state['policy']['battle']['survival']['cards_exhausted']
    assert state['policy']['battle']['cards_empty_observed'] is True


def test_chart_tactic_still_has_priority_and_healed_battle_resumes_melee(monkeypatch):
    monkeypatch.setattr(p, '_tactics', lambda *args: [
        {'enemy': 'ミント', 'card': 'グリンボー', 'open': True, 'note': '開幕'}])
    mem = memory()
    assert p.battle_step(battle(mem), mem) == [p.pad('b')]
    assert mem['battle']['card_flow']['card'] == 'グリンボー'
    assert 'survival' not in mem['battle']
    mem['battle']['card_flow'] = None
    mem['battle']['ally_hp'] = 90
    assert p.battle_step(battle(mem), mem)[0] == p.pad('a', 3)


def command_frame(enabled=(0,1,2), cursor=0):
    c = Canvas((20,20,20))
    for index in enabled:
        c.text(176,176+16*index,p.BATTLE_MENU[index])
    for y in range(168+16*cursor,180+16*cursor):
        for x in range(152,164):
            c.put(x,y,(230,105,74))
    return c.frame()


def disabled_box_frame(rows, knight_at=None):
    """The two-row box drawn with disabled (grey) rows, optionally with its knight."""
    c = Canvas()
    for y, label in rows:
        c.text(176, y, label, color=(106, 105, 106))
    if knight_at is not None:
        for y in range(knight_at - 8, knight_at + 8):
            for x in range(152, 166):
                c.put(x, y, (230, 105, 74))
    return c.frame()


DEFENSE_BOX = ((192, 'たまごをつかう'), (208, 'きりふだ'))


def test_mixed_defense_box_over_summon_menu_reads_disabled_cursor_without_selecting_card():
    c = Canvas()
    c.text(176, 176, 'もうこうげき')  # retained background
    c.text(176, 192, 'たまごをつかう')
    c.text(176, 208, 'きりふだ', color=(106, 105, 106))
    for y in range(200, 216):
        for x in range(152, 166):
            c.put(x, y, (230, 105, 74))
    screen = parse(c.frame())
    assert screen.kind == 'battle_menu' and screen.mixed_item_box
    assert screen.menu_cursor == 208
    assert 'きりふだ' not in screen.text
    assert p._battle_menu_to(screen, 'たまごをつかう') == p.pad('up')


def test_mixed_box_requires_a_knight_and_accepts_either_foreground_row():
    c = Canvas()
    c.text(176, 176, 'もうこうげき')
    c.text(176, 192, 'たまごをつかう')
    c.text(176, 208, 'きりふだ', color=(106, 105, 106))
    assert not parse(c.frame()).mixed_item_box
    for y in range(184, 200):
        for x in range(152, 166):
            c.put(x, y, (230, 105, 74))
    screen = parse(c.frame())
    assert screen.mixed_item_box and screen.menu_cursor == 192
    assert p._battle_menu_to(screen, 'たまごをつかう') == 'here'


def test_all_disabled_commands_scroll_to_hidden_okunote_without_selecting_grey_rows():
    from docich.hanjuku_screen import parse
    c = Canvas()
    for i,label in enumerate(p.BATTLE_MENU):
        c.text(176,176+16*i,label,color=(106,105,106))
    assert parse(c.frame()).kind != 'battle_menu'  # no knight: do not infer a menu
    for y in range(168,180):
        for x in range(152,164): c.put(x,y,(230,105,74))
    actions,state=decide(c.frame(),{'policy':memory(90,100)})
    assert state['screen_kind']=='battle_menu' and actions==[p.pad('down')]
    assert parse(c.frame()).text==''  # disabled rows are never selectable labels
    c=Canvas()
    c.text(176,176,'きりふだ',color=(106,105,106))
    c.text(176,192,'たいきゃく',color=(106,105,106))
    c.text(176,208,'おくのて')
    for y in range(200,212):
        for x in range(152,164): c.put(x,y,(230,105,74))
    actions,state=decide(c.frame(),state)
    assert actions==[p.pad('a')]
    assert any(r['decision']=='battle_okunote_select' for r in state['_records'])


def test_disabled_two_row_item_box_reads_as_a_battle_menu():
    # Measured g534 07:51 castle defense: with no たいきゃく row the box is
    # the two-row one, one row lower, and every row is disabled grey. It used
    # to read 'unknown', so the bot answered an open rescue menu with a blind
    # A and never recorded that no rescue exists. Over that 3.8 s episode
    # どうし fell 40 -> 22 while ロックフォール only went 57 -> 49.
    screen = parse(disabled_box_frame(DEFENSE_BOX, knight_at=192))
    assert screen.kind == 'battle_menu'
    assert screen.disabled_item_box and screen.menu_cursor == 192
    assert not screen.hidden_battle_commands   # no たいきゃく: never okunote scroll
    assert screen.text == ''                   # disabled rows are not selectable labels


def test_disabled_item_box_still_needs_its_knight_cursor():
    # Same contract as the three-row box: grey rows alone are not a menu.
    screen = parse(disabled_box_frame(DEFENSE_BOX))
    assert not screen.disabled_item_box
    assert screen.kind == 'unknown'


def test_three_row_disabled_box_keeps_the_okunote_scroll():
    screen = parse(disabled_box_frame(((176, 'たまごをつかう'), (192, 'きりふだ'),
                                       (208, 'たいきゃく')), knight_at=176))
    assert screen.hidden_battle_commands
    assert not screen.disabled_item_box
    assert screen.kind == 'battle_menu'


def test_disabled_defense_box_closes_the_survival_menu_in_one_observation():
    mem = memory(39, 57)
    mem['battle'].update(side='defense')
    assert p.battle_step(battle(mem), mem) == [p.pad('b')]
    actions, state = decide(disabled_box_frame(DEFENSE_BOX, knight_at=192), {'policy': mem})
    assert state['screen_kind'] == 'battle_menu'
    # One observation closes the exhausted menu: no blind re-open, and no
    # down-scroll toward an okunote row this box does not have.
    assert actions == [p.pad('b')]
    assert mem['battle']['survival']['exhausted']
    assert any(r['decision'] == 'battle_survival_unavailable' for r in state['_records'])
    # Exhausted rescue: the next complete panel goes straight back to melee.
    assert p.battle_step(battle(mem), mem)[0] == p.pad('a', 3)


@pytest.mark.parametrize('labels,winner', [
    (('ヤケクソ','せっとく','ウェイブもどき'),'ウェイブもどき'),
    (('あやまる','うそなき','しんだフリ'),'うそなき'),
    (('だいじんアタック','ファバードもどき','いあつする'),'だいじんアタック'),
])
def test_okunote_chooses_the_best_visible_candidate(labels,winner):
    c=Canvas()
    for i,label in enumerate(labels): c.text(176,176+16*i,label)
    target=labels.index(winner)
    for y in range(168+16*target,180+16*target):
        for x in range(152,164): c.put(x,y,(230,105,74))
    actions,state=decide(c.frame(),{'policy':memory(6,30)})
    assert state['screen_kind']=='okunote_menu' and actions==[p.pad('a')]
    assert any(r.get('choice')==winner for r in state['_records'])


def test_okunote_scroll_is_bounded_and_a_new_melee_reading_resets_the_attempt():
    screen=Screen([],None,'',kind='battle_menu',menu_cursor=176,hidden_battle_commands=True)
    mem=memory(90,100)
    for _ in range(16): assert p.okunote_step(screen,mem)==[p.pad('down')]
    assert p.okunote_step(screen,mem)==[p.pad('b')]
    p.battle_step(battle(mem),mem)
    assert 'okunote_flow' not in mem['battle']


def test_defense_egg_only_command_box_is_not_dialogue():
    mem = memory()
    p.battle_step(battle(mem), mem)
    actions, state = decide(command_frame(enabled=(0,)), {'policy': mem})
    assert state['screen_kind'] == 'battle_menu'
    assert actions == [p.pad('a')]
    assert state['policy']['battle']['survival']['egg_attempted']


def test_knight_on_disabled_top_row_moves_to_readable_cards():
    mem = memory()
    p.battle_step(battle(mem), mem)
    actions, state = decide(command_frame(enabled=(1,2)), {'policy': mem})
    assert state['screen_kind'] == 'battle_menu'
    assert actions == [p.pad('down')]
    actions, state = decide(command_frame(enabled=(1,2),cursor=1), state)
    assert actions == [p.pad('a')]
    assert state['policy']['battle']['card_flow']['stage'] == 'list'


def test_actual_card_row_geometry_uses_knight_cursor_and_bounds_receipt_wait():
    mem = memory()
    p.battle_step(battle(mem), mem)
    p.battle_menu_step(menu(selected=1), mem)
    state = {'policy': mem}
    def cards_frame(cursor):
        c = Canvas((20,20,20))
        for i, card in enumerate(('デッドガン','グリンボー')):
            c.text(176,176+16*i,card)
        for y in range(168+16*cursor,180+16*cursor):
            for x in range(152,164): c.put(x,y,(230,105,74))
        return c.frame()
    actions, state = decide(cards_frame(0), state)
    assert actions == [p.pad('down')]
    actions, state = decide(cards_frame(1), state)
    assert actions == [p.pad('a')]
    assert state['policy']['battle']['cards_selected'] == ['グリンボー']
    for _ in range(6):
        actions, state = decide(cards_frame(1), state)
        assert actions == []
    # First timeout re-enters the list once for the same card (owner 2026-11-02:
    # a timed-out announce never proves the carry actually fired); here the
    # damage gate refuses it on re-entry and the flow exits boundedly.
    actions, state = decide(cards_frame(1), state)
    assert actions == []
    actions, state = decide(cards_frame(1), state)
    assert actions == [p.pad('b')]
    assert state['policy']['battle']['card_flow'] is None
    assert state['policy']['battle']['cards_used'] == []


def test_observed_menu_resets_open_retries_for_following_resource():
    mem = memory()
    for _ in range(3): p.battle_step(battle(mem), mem)
    p.battle_menu_step(menu(selected=1), mem)
    p.card_list_step(menu(('グリンボー',),kind='text'), mem)
    p.battle_step(battle(mem), mem)
    p.battle_step(battle(mem), mem)
    assert p.battle_step(battle(mem), mem) == [p.pad('b')]


@pytest.mark.parametrize('hp,enemy,expected', [(12,3,True),(13,10,False),(22,50,True),
    (23,50,False),(22,20,False),(0,40,False),(12,0,False),(None,50,False)])
def test_hero_emergency_retreat_threshold_is_stricter_than_resource_rescue(hp,enemy,expected):
    assert p._hero_retreat_needed(memory(hp,enemy)['battle']) is expected


def test_a_summoned_monster_raises_the_retreat_threshold():
    cur = {'ally': 'ヴィーナス', 'enemy': 'カメレオンマン', 'ally_hp': 54, 'enemy_hp': 200,
           'start_ally_hp': 82}
    # #4606: a record opened on a monster panel never had a winnable melee
    # plan, so any observed deficit retreats even without the egg_battle latch.
    assert p._hero_retreat_needed(cur)
    assert p._hero_retreat_needed({**cur, 'egg_battle': True})
    # A winnable summon keeps fighting.
    assert not p._hero_retreat_needed({**cur, 'egg_battle': True, 'ally_hp': 82, 'enemy_hp': 60})


def egg_menu_screen():
    from docich.hanjuku_font import TextLine
    lines = [TextLine(176, tuple((176 + 8 * i, ch) for i, ch in enumerate('こうげき'))),
             TextLine(192, tuple((176 + 8 * i, ch) for i, ch in enumerate('もうこうげき')))]
    return Screen(lines=lines, hand=(150, 170, 172, 186),
                  text='こうげきもうこうげき', kind='egg_battle_menu')


def test_a_defense_battle_never_opens_the_hero_retreat():
    # Owner 2026-09-29: a castle defense cannot retreat (no たいきゃく row).
    mem = memory(6, 50)
    mem['battle']['side'] = 'defense'
    assert p._hero_retreat_needed(mem['battle'])
    p.battle_step(battle(mem), mem)
    assert 'hero_retreat' not in mem['battle']
    assert p._hero_retreat_menu(menu(), mem, mem['battle']) is None


def test_hero_disabled_retreat_falls_back_to_an_egg_and_other_generals_keep_fighting():
    mem=memory(12,50)
    mem['battle']['side']='defense'
    p.battle_step(battle(mem),mem)
    assert 'hero_retreat' not in mem['battle']
    actions,state=decide(command_frame(enabled=(0,)),{'policy':mem})
    assert actions==[p.pad('a')]
    # A defense never probes the retreat row at all: straight to the egg.
    assert 'hero_retreat' not in state['policy']['battle']
    assert state['policy']['battle']['survival']['egg_attempted']
    # A low non-hero general never opens the retreat menu in any chapter.
    mem=memory(6,50);mem['battle']['ally']='ココット'
    assert p._hero_retreat_needed(mem['battle'])
    p.battle_step(battle(mem),mem)
    assert 'hero_retreat' not in mem['battle']
    # Above the threshold she keeps fighting and the survival menu opens.
    mem=memory(30,50);mem['battle']['ally']='ココット'
    assert not p._hero_retreat_needed(mem['battle'])
    p.battle_step(battle(mem),mem)
    assert p.battle_menu_step(menu(),mem)==[p.pad('down')]  # card, not retreat


def test_hero_retreat_cancels_unselected_cards_and_preempts_critical_pending_card():
    mem=memory(12,50)
    # docich#4999: ゲートが許可する一覧札は退却より先に使うため、閉じるのは
    # 使用できない札 (ボス専用バルムンク) の一覧だけに固定する。
    mem['battle']['card_flow']={'stage':'list','card':'バルムンク'}
    assert p.card_list_step(menu(('バルムンク',),kind='text'),mem)==[p.pad('b')]
    assert mem['battle']['card_flow'] is None
    mem['battle']['card_flow']={'stage':'announce','card':'グリンボー','selection_planned':True}
    # docich#4999: 即死帯 (HP4以下) の上では、選択済み告知は有界な grace で
    # 完走を待ち、使い切ってから preempt へ戻る。
    for _ in range(p.RETREAT_CARD_GRACE_LIMIT):
        assert p._hero_retreat_open(mem,mem['battle']) is None
    assert mem['battle']['card_flow'] is not None
    assert p._hero_retreat_open(mem,mem['battle']) == [p.pad('b')]
    assert mem['battle']['card_flow'] is None
    assert mem['battle']['cards_used'] == []
    assert mem['battle']['cards_unclassified'] == ['グリンボー']
    assert mem['battle']['card_consumption_complete'] is False
    assert any(r['decision'] == 'battle_card_unclassified' for r in mem['_records'])
    assert any(r['decision'] == 'battle_retreat_preempted_card' for r in mem['_records'])


def test_critical_hp_preempts_unconfirmed_card_for_the_hero():
    # docich#4999: HP4以下の即死帯では有界な grace を待たず即座に preempt
    # する (g460: メニュー待ちで主人公を失わない線引き)。
    mem = memory(4, 50)
    mem['battle'].update(ally='どうし', enemy='タピオカ', start_ally_hp=24,
                         side='attack', card_flow={
                             'stage': 'announce', 'card': 'グリンボー',
                             'selection_planned': True})
    assert p.battle_step(battle(mem), mem) == [p.pad('b')]
    assert mem['battle']['cards_used'] == []
    assert mem['battle']['cards_unclassified'] == ['グリンボー']
    record = next(r for r in mem['_records']
                  if r['decision'] == 'battle_retreat_preempted_card')
    assert record['general'] == 'どうし'
    assert record['enemy'] == 'タピオカ'
    assert record['observed_metric'] == {
        'ally_hp': 4, 'enemy_hp': 50, 'card_confirmation': 'unclassified',
        'cards_selected': [], 'cards_used': [],
        'cards_unclassified': ['グリンボー']}


def test_critical_hp_retreat_forbidden_general_does_not_preempt_a_card():
    mem = memory(4, 50)
    mem['battle'].update(ally='ココット', enemy='タピオカ', start_ally_hp=24,
                         side='attack', card_flow={
                             'stage': 'announce', 'card': 'グリンボー',
                             'selection_planned': True})
    p.battle_step(battle(mem), mem)
    assert 'hero_retreat' not in mem['battle']
    assert not any(r['decision'] == 'battle_retreat_preempted_card' for r in mem.get('_records', []))


@pytest.mark.parametrize(('general', 'max_hp'), [('ヴィーナス', 82), ('ゼウス', 85)])
def test_critical_hp_strong_general_preempts_an_unconfirmed_card_for_retreat(general, max_hp):
    mem = memory(4, 50)
    mem['battle'].update(ally=general, enemy='タピオカ', start_ally_hp=max_hp,
                         side='attack', card_flow={
                             'stage': 'announce', 'card': 'グリンボー',
                             'selection_planned': True})
    assert p.battle_step(battle(mem), mem) == [p.pad('b')]
    assert mem['battle']['hero_retreat']['opens'] == 1
    assert mem['battle']['cards_unclassified'] == ['グリンボー']
    assert any(r['decision'] == 'battle_retreat_preempted_card' for r in mem['_records'])
    assert any(r['decision'] == 'battle_hero_retreat_open' for r in mem['_records'])


def test_pending_card_is_preserved_above_critical_general_hp():
    mem = memory(13, 50)
    mem['battle'].update(ally='ココット', enemy='タピオカ', start_ally_hp=24,
                         side='attack', card_flow={
                             'stage': 'announce', 'card': 'グリンボー',
                             'selection_planned': True})
    assert p.battle_step(battle(mem), mem) == []
    assert mem['battle']['card_flow']['stage'] == 'announce'
    assert 'hero_retreat' not in mem['battle']
    assert mem['battle'].get('cards_unclassified', []) == []
    assert not any(r['decision'] == 'battle_retreat_preempted_card'
                   for r in mem.get('_records', []))


def test_exhausted_retreat_flow_does_not_discard_pending_card():
    mem = memory(12, 50)
    mem['battle'].update(ally='ココット', enemy='タピオカ', start_ally_hp=24,
                         side='attack', hero_retreat={'opens': 3}, card_flow={
                             'stage': 'announce', 'card': 'グリンボー',
                             'selection_planned': True})
    assert p.battle_step(battle(mem), mem) == []
    assert mem['battle']['card_flow']['stage'] == 'announce'
    assert mem['battle'].get('cards_unclassified', []) == []
    assert not any(r['decision'] == 'battle_retreat_preempted_card'
                   for r in mem.get('_records', []))


def test_hero_retreat_selection_is_not_counted_as_victory_or_confirmed_escape():
    mem=memory(12,50);mem['battle']['hero_retreat']={'selected':1}
    p.battle_end(mem,'map');p.battle_end(mem,'map')
    result=next(r for r in mem['_records'] if r['decision']=='battle_result')
    assert result['outcome']=='unclassified'
    assert result['observed_metric']['hero_retreat_selected'] is True
    assert mem['stats']['wins']==mem['stats']['losses']==0


def test_egg_opponent_menu_is_not_the_scrollable_human_retreat_menu():
    from docich.hanjuku_screen import parse
    c=Canvas()
    for i,label in enumerate(('こうげき','もうこうげき','たまごをつかう')):
        c.text(176,176+16*i,label)
    for y in range(168,180):
        for x in range(152,164): c.put(x,y,(230,105,74))
    assert parse(c.frame()).kind=='egg_battle_menu'


def test_egg_opponent_menu_with_spent_egg_row_greyed_out_is_still_recognized():
    # A general whose egg is spent draws たまごをつかう greyed out here too
    # (mirrors the きりふだ/たいきゃく battle_menu fallback), so only the
    # first two rows survive OCR. Without a fallback the panel falls to
    # kind 'text' with no cursor and holds the bot forever.
    from docich.hanjuku_screen import parse
    c=Canvas()
    for i,label in enumerate(('こうげき','もうこうげき')):
        c.text(176,176+16*i,label)
    for y in range(168,180):
        for x in range(152,164): c.put(x,y,(230,105,74))
    assert parse(c.frame()).kind=='egg_battle_menu'


def test_a_hero_who_starts_weak_is_judged_against_his_full_strength():
    # g436 23:15-23:17: 90 -> 14 HP in a road battle, then into ゴーメン (enemy 37):
    # 14*4 > 14 (this battle's start) never asked for a retreat, and he died.
    cur = {'ally': p.NAME, 'enemy': 'リースリング', 'ally_hp': 14, 'enemy_hp': 37,
           'start_ally_hp': 14, 'start_enemy_hp': 37}
    assert not p._hero_retreat_needed(cur)
    cur['ref_ally_hp'] = 90
    assert p._hero_retreat_needed(cur)
    # A healthy hero ahead of the enemy keeps fighting.
    assert not p._hero_retreat_needed({**cur, 'ally_hp': 60, 'start_ally_hp': 60})


def test_a_general_behind_from_the_start_opens_the_rescue_before_the_melee():
    # g438 03:31: ココット 22 vs キッシュ 26, melee 22 -> 10 before any card, died.
    cur = {'ally': 'ココット', 'enemy': 'キッシュ', 'ally_hp': 22, 'enemy_hp': 26,
           'start_ally_hp': 22, 'start_enemy_hp': 26, 'planned_cards': []}
    assert p._survival_needed(cur)
    # A charted card plan or a boss fight keeps its own timing.
    assert not p._survival_needed({**cur, 'planned_cards': ['クースカン']})
    boss = next(iter(p.chart.BOSSES.values()))
    assert not p._survival_needed({**cur, 'enemy': boss})
    # Ahead at the start: melee as before.
    assert not p._survival_needed({**cur, 'start_ally_hp': 30, 'ally_hp': 30})


@pytest.mark.parametrize('hp', [34, 6, 88, None])
@pytest.mark.parametrize('hidden', [True, False])
def test_low_hp_does_not_enter_irreversible_self_damage_lottery(hp, hidden):
    mem = memory(34, 59)
    mem['battle']['ally_hp'] = hp
    mem['battle']['side'] = 'defense'
    screen = menu(('ヤケクソ',), kind='battle_menu')
    screen.hidden_battle_commands = hidden
    assert p.okunote_step(screen, mem) == [p.pad('b')]
    assert mem['battle']['survival']['exhausted']
    assert mem['_records'][-1]['decision'] in (
        'battle_okunote_risk_declined', 'battle_okunote_risk_conserved')
    # Repeated observations of the fading parent menu do not duplicate records.
    records = len(mem['_records'])
    assert p.okunote_step(screen, mem) == [p.pad('b')]
    assert len(mem['_records']) == records


@pytest.mark.parametrize('enemy,side,cards', [('チコリ', 'defense', ['イッテツーン']),
                                            ('チコリ', 'attack', ['イッテツーン']),
                                            ('クイーン', 'attack', []),
                                            ('ミント', 'attack', [])])
def test_preclash_rescue_leaves_charted_boss_and_no_egg_battles_unchanged(enemy, side, cards):
    cur = {'enemy': enemy, 'side': side, 'planned_cards': cards}
    assert not p._unarmed_clash_risk(cur)


def test_chart_card_waits_for_drawing_list_then_selects_without_false_missing():
    mem = memory(hp=85, enemy=36)
    mem['battle']['card_flow'] = {'card': 'イッテツーン', 'stage': 'list'}
    assert p.card_list_step(menu(('きりふだは',), kind='text'), mem) == []
    assert not mem['battle'].get('cards_missing')
    assert p.card_list_step(menu(('イッテツーン',), kind='text'), mem) == [p.pad('a')]
    assert mem['battle']['cards_selected'] == ['イッテツーン']
    assert not mem['battle'].get('cards_missing')


def test_unreadable_chart_list_backs_out_boundedly_without_inventing_absence():
    mem = memory(hp=85, enemy=36)
    mem['battle']['card_flow'] = {'card': 'イッテツーン', 'stage': 'list'}
    for _ in range(3):
        assert p.card_list_step(menu(('きりふだは',), kind='text'), mem) == []
    assert p.card_list_step(menu(('きりふだは',), kind='text'), mem) == [p.pad('b'), p.pad('b')]
    assert not mem['battle'].get('cards_missing')
    assert mem['_records'][-1]['decision'] == 'battle_card_list_unclassified'


def test_missing_list_does_not_accumulate_intermittent_partial_names():
    mem = memory(hp=85, enemy=36)
    mem['battle']['card_flow'] = {'card': 'クースカン', 'stage': 'list'}
    for labels in [('ノリウツール',), ('イッテツーン',), ('ノリウツール',)]:
        assert p.card_list_step(menu(labels, kind='text'), mem) == []
    assert not mem['battle'].get('cards_missing')
    assert p.card_list_step(menu(('クースカン',), kind='text'), mem) == [p.pad('a')]


def test_g504_defense_opens_rescue_at_full_hp_before_known_egg_clash():
    mem = memory(hp=90, enemy=26)
    mem['battle'].update(enemy='キャンディー', start_enemy_hp=26, side='defense', planned_cards=[])
    assert p.battle_step(battle(mem), mem) == [p.pad('b')]
    assert mem['battle']['survival']['opens'] == 1
    assert not mem['battle'].get('hero_retreat')
    assert p.battle_menu_step(menu(), mem) == [p.pad('down')]
    assert p.battle_menu_step(menu(selected=1), mem) == [p.pad('a')]


def test_defense_preclash_with_only_hidden_commands_scrolls_to_okunote_not_retreat():
    mem = memory(hp=90, enemy=26)
    mem['battle'].update(enemy='キャンディー', start_enemy_hp=26, side='defense', planned_cards=[])
    p.battle_step(battle(mem), mem)
    screen = Screen([], None, '', kind='battle_menu', menu_cursor=176, hidden_battle_commands=True)
    assert p.battle_menu_step(screen, mem) == [p.pad('down')]
    assert mem['_records'][-1]['decision'] == 'battle_okunote_scroll'
    assert not mem['battle'].get('hero_retreat')


def wounded_egg_screen(hp=30, ally='ヴィーナス', enemy='ダークエルフ', selected=0, enemy_hp=149):
    from docich.hanjuku_screen import EggRow
    sc = egg_menu_screen()
    sc.hand = None
    sc.menu_rows = sc.lines
    sc.menu_cursor = 176 + selected * 16
    sc.egg_rows = [EggRow(ally, hp, 'ally', 80), EggRow(enemy, enemy_hp, 'enemy', 80)]
    return sc


def wounded_egg_memory():
    mem = memory(82, 29)
    mem['battle'].update(ally='ヴィーナス', side='attack', planned_cards=[], egg_retreat_attempts=3)
    return mem


def test_wounded_general_counterattacks_from_actual_hp_and_measured_cursor():
    mem = wounded_egg_memory()
    assert p.egg_battle_step(wounded_egg_screen(), mem) == [p.pad('down')]
    assert mem['battle']['ally_hp'] == 30
    assert mem['battle']['enemy_hp'] == 29  # monster HP is not the enemy general's
    assert p.egg_battle_step(wounded_egg_screen(selected=1), mem) == [p.pad('a')]
    assert mem['battle']['egg_attack_label'] == 'もうこうげき'
    assert p.egg_battle_step(wounded_egg_screen(hp=82, selected=1), mem) == [p.pad('up')]
    assert p.egg_battle_step(wounded_egg_screen(hp=82), mem) == [p.pad('a')]


@pytest.mark.parametrize('ally,hp,enemy', [('エクスカリバー', 30, 'ダークエルフ'),
    ('ココット', 10, 'ダークエルフ'), ('ヴィーナス', 83, 'ダークエルフ'),
    ('ヴィーナス', 0, 'ダークエルフ'), ('ヴィーナス', 30, 'カシュー'),
    ('ヴィーナス', 42, 'ダークエルフ')])
def test_fierce_requires_live_wounded_matching_general_and_actual_monster(ally, hp, enemy):
    mem = wounded_egg_memory()
    assert p.egg_battle_step(wounded_egg_screen(hp, ally, enemy), mem) == [p.pad('a')]
    assert mem['battle']['egg_attack_label'] == 'こうげき'


def test_fierce_never_selected_against_single_digit_enemy_hp():
    mem = wounded_egg_memory()
    # 敵召喚獣HP9: 一桁なのでもうこうげきへは動かず通常攻撃を確定する。
    assert p.egg_battle_step(wounded_egg_screen(enemy_hp=9), mem) == [p.pad('a')]
    assert mem['battle']['egg_attack_label'] == 'こうげき'
    # 敵将軍HP5でも同じ (将軍は召喚獣テーブル外で fierce 対象外)。
    mem = wounded_egg_memory()
    assert p.egg_battle_step(wounded_egg_screen(enemy='カシュー', enemy_hp=5), mem) == [p.pad('a')]
    assert mem['battle']['egg_attack_label'] == 'こうげき'
    # もうこうげき確定済みの途中で敵HPが一桁へ落ちたら通常攻撃へ戻す。
    mem = wounded_egg_memory()
    mem['battle']['egg_attack_label'] = 'もうこうげき'
    assert p.egg_battle_step(wounded_egg_screen(selected=1, enemy_hp=9), mem) == [p.pad('up')]
    assert p.egg_battle_step(wounded_egg_screen(enemy_hp=9), mem) == [p.pad('a')]
    assert mem['battle']['egg_attack_label'] == 'こうげき'
    # HP10以上は従来通りもうこうげきを選ぶ。
    mem = wounded_egg_memory()
    assert p.egg_battle_step(wounded_egg_screen(enemy_hp=10), mem) == [p.pad('down')]
    assert p.egg_battle_step(wounded_egg_screen(selected=1, enemy_hp=10), mem) == [p.pad('a')]
    assert mem['battle']['egg_attack_label'] == 'もうこうげき'


def test_fierce_preserves_available_egg_cards_and_requires_known_cursor():
    mem = wounded_egg_memory();sc = wounded_egg_screen();sc.text += 'たまごをつかう'
    assert p.egg_battle_step(sc, mem) == [p.pad('down')]
    assert 'egg_attack_label' not in mem['battle']
    mem = wounded_egg_memory();mem['battle']['planned_cards'] = ['キャトルミュー']
    # Owner 2026-11-25: 卵行が灰色/OCR欠落で使えず切り札を持っているときは、
    # もうこうげきではなく切り札行を出して札を開く。
    assert p.egg_battle_step(wounded_egg_screen(), mem) == [p.pad('down')]
    assert mem['battle']['summon_card_scroll'] == 1
    assert 'egg_attack_label' not in mem['battle']
    mem = wounded_egg_memory();sc = wounded_egg_screen();sc.menu_cursor = None
    assert p.egg_battle_step(sc, mem) == []
    assert p.egg_battle_step(wounded_egg_screen(), mem) == [p.pad('down')]
    sc = wounded_egg_screen(hp=82);sc.menu_cursor = None
    assert p.egg_battle_step(sc, mem) == []


def test_general_hp_requires_unique_ally_row_and_known_maximum():
    from docich.hanjuku_screen import EggRow
    for invalid in ('unknown_max', 'duplicate', 'wrong_side'):
        mem = wounded_egg_memory();sc = wounded_egg_screen()
        if invalid == 'unknown_max':
            mem['battle']['ally'] = 'どうし';sc.egg_rows[0].name = 'どうし'
        elif invalid == 'duplicate':
            sc.egg_rows.append(EggRow('ヴィーナス', 30, 'ally', 88))
        else:
            sc.egg_rows[0].side = 'enemy'
        assert p.egg_battle_step(sc, mem) == [p.pad('a')]
        assert mem['battle']['ally_hp'] == 82
    mem = wounded_egg_memory();mem.update(hero_max_hp=90)
    mem['battle']['ally'] = 'どうし'
    assert p.egg_battle_step(wounded_egg_screen(30, 'どうし'), mem) == [p.pad('down')]
    assert mem['battle']['ally_hp'] == 30


def g514_hero_egg_memory():
    step = 'A:8a1a091c:K2'
    mem = memory(34, 70)
    mem['hero_max_hp'] = 90
    mem['egg_battle'] = True
    mem['battle'].update(ally=p.NAME, enemy='クイーン', side='attack', castle='けっかい',
                        step=step, away=0, egg_battle=True,
                        planned_cards=['クースカン', 'ノリウツール'], ref_ally_hp=90)
    _plan_region(mem)['attack'] = {'general': p.NAME, 'side': 'attack', 'castle': 'けっかい', 'step': step}
    return mem


def hero_egg_screen(hp=34):
    screen = wounded_egg_screen(hp, ally=p.NAME, enemy='ヒュドラ')
    screen.text += 'たまごをつかう'
    return screen


def test_g514_hero_with_unused_cards_and_available_egg_reaches_bounded_retreat_probe():
    mem = g514_hero_egg_memory()
    for _ in range(3):
        assert p.egg_battle_step(hero_egg_screen(), mem) == [p.pad('b')]
    assert mem['battle']['hero_retreat']['opens'] == 3
    # B did not establish escape or a normal menu; bound the probe and resume.
    for _ in range(5):
        assert p.egg_battle_step(hero_egg_screen(), mem) != [p.pad('b')]
    assert not mem['battle']['hero_retreat'].get('selected')
    assert mem['battle']['planned_cards'] == ['クースカン', 'ノリウツール']


@pytest.mark.parametrize('change', ['other_general', 'no_current_panel', 'other_attack',
                                    'away', 'no_start', 'bad_start', 'defense', 'healthy', 'dead'])
def test_hero_egg_probe_never_uses_another_general_or_old_unknown_hp(change):
    mem = g514_hero_egg_memory(); screen = hero_egg_screen()
    if change == 'other_general':
        mem['battle']['ally'] = 'ヴィーナス'
    elif change == 'no_current_panel':
        screen.egg_rows = []
    elif change == 'other_attack':
        _plan_region(mem)['attack']['step'] = 'new-battle'
    elif change == 'away':
        mem['battle']['away'] = 1
    elif change == 'no_start':
        mem['battle'].pop('start_ally_hp')
    elif change == 'bad_start':
        mem['battle']['start_ally_hp'] = 100
    elif change == 'defense':
        mem['battle']['side'] = _plan_region(mem)['attack']['side'] = 'defense'
    else:
        screen = hero_egg_screen(90 if change == 'healthy' else 0)
    assert p.egg_battle_step(screen, mem) != [p.pad('b')]
    assert not mem['battle'].get('hero_retreat')


def basil_rescue_memory():
    # g514 I:8577dd:1, 12845: actual carry expectation was two cards;
    # planned_cards was empty. 12851 selected one, usage stayed unclassified.
    mem = memory(40, 27)
    mem['battle'].update(ally='バジル', enemy='ビシソワーズ',
                         start_ally_hp=40, start_enemy_hp=27,
                         side='attack', step='I:8577dd:1', planned_cards=[])
    return mem


def open_rescue_list(mem):
    assert p.battle_menu_step(menu(('きりふだ', 'たいきゃく')), mem) == [p.pad('a')]


def first_basil_card(mem):
    assert p.battle_step(battle(mem), mem) == [p.pad('b')]
    open_rescue_list(mem)
    assert p.card_list_step(menu(('イッテツーン', 'イッテツーン'), kind='text'), mem) == [p.pad('a')]
    p.battle_step(battle(mem), mem)
    p.battle_step(battle(mem), mem)
    assert mem['battle']['cards_used'] == []
    assert mem['battle']['cards_unclassified'] == ['イッテツーン']


def test_g514_live_decreased_duplicate_count_can_select_remaining_copy():
    mem = basil_rescue_memory()
    first_basil_card(mem)
    open_rescue_list(mem)
    one = menu(('イッテツーン',), kind='text')
    assert p.card_list_step(one, mem) == []  # one partial reading is insufficient
    assert p.card_list_step(one, mem) == [p.pad('a')]
    assert mem['battle']['cards_selected'] == ['イッテツーン', 'イッテツーン']
    assert mem['battle']['cards_used'] == []  # count change is not a use receipt
    assert mem['_records'][-1]['observed_metric']['listed_count'] == 1
    assert not mem['battle'].get('hero_retreat')


def test_g514_unchanged_unclassified_card_is_not_retried_or_called_unavailable():
    mem = basil_rescue_memory()
    first_basil_card(mem)
    open_rescue_list(mem)
    two = menu(('イッテツーン', 'イッテツーン'), kind='text')
    assert p.card_list_step(two, mem) == []
    assert p.card_list_step(two, mem) == [p.pad('b')]
    assert mem['battle']['survival']['cards_uncertain']
    assert p.battle_menu_step(menu(('きりふだ', 'たいきゃく')), mem) == [p.pad('b')]
    assert mem['battle']['survival']['exhausted']
    assert not p._hero_retreat_needed(mem['battle'])
    for _ in range(12):
        p.battle_step(battle(mem), mem)
    assert mem['battle']['cards_selected'] == ['イッテツーン']
    assert not mem['battle'].get('hero_retreat')


def test_duplicate_count_requires_two_agreeing_readings_and_real_cursor():
    mem = basil_rescue_memory()
    first_basil_card(mem)
    open_rescue_list(mem)
    assert p.card_list_step(menu(('イッテツーン',), kind='text'), mem) == []
    # The initial count returns; do not treat a single partial row as a copy spent.
    assert p.card_list_step(menu(('イッテツーン', 'イッテツーン'), kind='text'), mem) == []
    assert p.card_list_step(menu(('イッテツーン', 'イッテツーン'), kind='text'), mem) == [p.pad('b')]
    assert mem['battle']['cards_selected'] == ['イッテツーン']
    other = basil_rescue_memory()
    first_basil_card(other)
    open_rescue_list(other)
    no_cursor = menu(('イッテツーン',), selected=None, kind='text')
    for _ in range(3):
        assert p.card_list_step(no_cursor, other) == []
    assert other['battle']['cards_selected'] == ['イッテツーン']


@pytest.mark.parametrize('ally,hp', [('どうし', 12)])
def test_uncertain_copy_does_not_disable_measured_critical_retreat(ally, hp):
    mem = basil_rescue_memory()
    mem['battle'].update(ally=ally, ally_hp=hp,
                         survival={'exhausted': True, 'cards_uncertain': True})
    assert p._hero_retreat_open(mem, mem['battle']) == [p.pad('b')]


def test_legacy_attempt_without_count_does_not_allow_duplicate_reselection():
    mem = basil_rescue_memory()
    cur = mem['battle']
    cur['survival'] = {'cards_attempted': ['イッテツーン'], 'opens': 1,
                       'cards_checked': 1, 'menu_ticks': 0, 'egg_attempted': False}
    cur['card_flow'] = {'survival': True, 'card': None, 'stage': 'list', 'list_ticks': 0}
    one = menu(('イッテツーン',), kind='text')
    assert p.card_list_step(one, mem) == []
    assert p.card_list_step(one, mem) == [p.pad('b')]
    assert not cur.get('cards_selected')
    assert cur['survival']['cards_uncertain']


def test_uncertain_settle_books_the_attempted_card_unclassified():
    # docich#5198: battle_card_remaining_unconfirmed で保留される試行済みの
    # 同名札は「選択済み・消費未確認」の fail-closed と同じなので
    # cards_unclassified に積算する。積まないと敗北時の監査 metric が空のまま
    # になり、消費確定不能の残存として medium 降格できず high で起票される。
    mem = basil_rescue_memory()
    cur = mem['battle']
    cur['survival'] = {'cards_attempted': ['イッテツーン'], 'opens': 1,
                       'cards_checked': 1, 'menu_ticks': 0, 'egg_attempted': False}
    cur['card_flow'] = {'survival': True, 'card': None, 'stage': 'list', 'list_ticks': 0}
    one = menu(('イッテツーン',), kind='text')
    assert p.card_list_step(one, mem) == []
    assert p.card_list_step(one, mem) == [p.pad('b')]
    assert cur['survival']['cards_uncertain']
    assert cur['cards_unclassified'] == ['イッテツーン']
    assert cur['card_consumption_complete'] is False
    assert not cur.get('card_flow')
    settle = [r for r in mem['_records']
              if r['decision'] == 'battle_card_remaining_unconfirmed']
    assert settle
    assert settle[-1]['observed_metric']['cards_unclassified'] == ['イッテツーン']


def test_uncertain_settle_does_not_duplicate_an_unclassified_card():
    # 告知待ちで既に cards_unclassified へ積まれた同名札を、実一覧の未確認
    # settle が重複して帳簿へ積まない。
    mem = basil_rescue_memory()
    first_basil_card(mem)
    open_rescue_list(mem)
    two = menu(('イッテツーン', 'イッテツーン'), kind='text')
    assert p.card_list_step(two, mem) == []
    assert p.card_list_step(two, mem) == [p.pad('b')]
    assert mem['battle']['survival']['cards_uncertain']
    assert mem['battle']['cards_unclassified'] == ['イッテツーン']


def test_visible_copy_with_missing_cursor_times_out_without_false_resource_exhaustion():
    mem = basil_rescue_memory()
    first_basil_card(mem)
    open_rescue_list(mem)
    no_cursor = menu(('イッテツーン',), selected=None, kind='text')
    for _ in range(10):
        assert p.card_list_step(no_cursor, mem) == []
    assert p.card_list_step(no_cursor, mem) == [p.pad('b')]
    assert mem['battle']['survival']['cards_uncertain']
    mem['battle']['survival']['exhausted'] = True
    assert not p._hero_retreat_needed(mem['battle'])
    assert mem['battle']['cards_selected'] == ['イッテツーン']


def test_low_hp_opens_okunote_when_safe_candidate_visible():
    # A non-hero losing defense (owner 2026-11-04) opens the parent menu.
    mem = {'chapter': 1, '_records': [], 'battle': {
        'enemy': 'ミント', 'ally': 'ゼウス', 'side': 'defense',
        'castle': p.chart.home_castle(1), 'start_enemy_hp': 32, 'start_ally_hp': 26,
        'enemy_hp': 32, 'ally_hp': 26, 'step': None, 'cards_used': [],
        'card_evidence_version': 1, 'card_soldiers_current': True,
        'card_hp_unread': False, 'card_context_unclassified': False,
        'ally_soldiers': 2, 'enemy_soldiers': 6}}
    screen = menu(('おどす',), kind='battle_menu')
    assert p.okunote_step(screen, mem) in ([p.pad('a')], [p.pad('down')], [p.pad('up')])
    assert any(r.get('decision') == 'battle_okunote_risk_accepted' for r in mem['_records'])


def test_low_hp_conerves_okunote_when_healthy_melee_advantage():
    mem = memory(80, 10)
    cur = mem['battle']
    cur['ally_hp'] = 80
    cur['side'] = 'defense'
    cur['ally'] = 'どうし'
    cur['ally_soldiers'] = 5
    cur['enemy_soldiers'] = 0
    cur['card_soldiers_current'] = True
    cur['start_ally_hp'] = 90
    cur['start_enemy_hp'] = 60
    screen = menu(('おどす',), kind='battle_menu')
    assert p.okunote_step(screen, mem) == [p.pad('b')]
    assert mem['battle']['survival']['exhausted']
    assert any(r.get('decision') == 'battle_okunote_risk_conserved'
               for r in mem['_records'])
    # Repeated observations do not duplicate the record.
    records = len(mem['_records'])
    assert p.okunote_step(screen, mem) == [p.pad('b')]
    assert len(mem['_records']) == records


def test_low_hp_conserves_okunote_when_soldiers_unobserved():
    # Owner 2026-11-04 kept the unread-panel hold: the covered counts stay
    # upper bounds, so this case conserves rather than opening the lottery.
    mem = memory(80, 10)
    cur = mem['battle']
    cur['ally_hp'] = 80
    cur['side'] = 'defense'
    cur['ally'] = 'どうし'
    cur['ally_soldiers'] = 5
    cur['enemy_soldiers'] = 0
    cur['card_soldiers_current'] = False
    cur['start_ally_hp'] = 90
    cur['start_enemy_hp'] = 60
    screen = menu(('おどす',), kind='battle_menu')
    assert p.okunote_step(screen, mem) == [p.pad('b')]
    assert any(r.get('decision') == 'battle_okunote_risk_conserved'
               for r in mem['_records'])
    assert not any(r.get('decision') == 'battle_okunote_risk_accepted'
                   for r in mem['_records'])


def spaced_menu(labels=('たまごをつかう',), cursor=176):
    # The joined decision text removes the wide glyph spacing, while spans()
    # keeps it as a break. This is the compact-text battle-menu shape whose
    # white egg row must remain selectable.
    lines = [TextLine(176 + 16*i, tuple((160 + 16*j, ch) for j, ch in enumerate(label)))
             for i, label in enumerate(labels)]
    return Screen(lines, None, ''.join(labels), kind='battle_menu',
                  menu_rows=lines, menu_cursor=cursor)


def ally_monster_view(cursor=160):
    from types import SimpleNamespace
    rows = [SimpleNamespace(known=s, y=160 + 16*i)
            for i, s in enumerate(['ごあいさつ', 'おもてなし', 'たまごに もどれ'])]
    return SimpleNamespace(
        menu_rows=rows, menu_cursor=cursor,
        egg_rows=[SimpleNamespace(name='あけまつ', hp=256, side='ally'),
                  SimpleNamespace(name='ハデス', hp=500, side='enemy')])


def test_ally_monster_menu_latches_the_summon_episode_and_rearms_survival():
    mem = memory()
    mem['egg_uses'] = {'どうし': 2}
    mem['battle']['survival'] = {'egg_attempted': True, 'egg_attempts': 1,
                                 'egg_pending': True, 'egg_wait': 2,
                                 'exhausted': True, 'menu_ticks': 20}
    p.monster_menu_step(ally_monster_view(), mem)
    cur = mem['battle']
    assert cur['egg_summon_seen'] is True
    assert cur['survival']['egg_pending'] is False
    assert cur['survival']['exhausted'] is False
    assert cur['survival']['menu_ticks'] == 0


def test_white_egg_menu_with_survival_card_flow_keeps_the_flow_owner():
    # docich#6281: a white たまごをつかう row must not preempt an active
    # survival card_flow; the normal `if flow and flow.get('survival')` order
    # owns the frame (bounded menu_returns), not a fresh _survival_menu call.
    # きりふだ is off this page, so the white-egg exclusion from the
    # okunote_step trigger is what keeps the scroll from stealing the frame.
    mem = memory(27, 29)
    mem['battle']['survival'] = {
        'opens': 1, 'menu_ticks': 0, 'cards_checked': 0,
        'cards_attempted': [], 'egg_attempted': False}
    mem['battle']['card_flow'] = {'card': None, 'stage': 'list', 'survival': True,
                                  'list_ticks': 0}
    screen = menu(('たまごをつかう', 'たいきゃく'), selected=0)
    screen.hidden_battle_commands = True
    actions = p.battle_menu_step(screen, mem)
    flow = mem['battle']['card_flow']
    assert actions == []
    assert flow['stage'] == 'list' and flow.get('survival') is True
    assert flow['menu_returns'] == 1
    # The early _survival_menu used to re-run here: it bumped cards_checked,
    # overwrote card_flow with a fresh survival list flow, or selected the egg.
    assert mem['battle']['survival']['cards_checked'] == 0
    assert not mem['battle']['survival']['egg_attempted']


def test_white_egg_menu_with_survival_announce_flow_releases_through_menu_returns():
    mem = memory(27, 29)
    mem['battle']['survival'] = {
        'opens': 1, 'menu_ticks': 0, 'cards_checked': 0,
        'cards_attempted': [], 'egg_attempted': False}
    mem['battle']['card_flow'] = {'card': 'グリンボー', 'stage': 'announce',
                                  'survival': True, 'selection_planned': True}
    screen = menu(selected=1)
    screen.hidden_battle_commands = True
    p.battle_menu_step(screen, mem)
    # stage == 'announce' on the second menu return unclassifies the selected
    # card through the flow owner, not through a blind survival re-open.
    assert mem['battle'].get('deviation_reason') == \
        '実使用告知を確認できないまま戦闘メニューへ復帰'
    assert 'グリンボー' in (mem['battle'].get('cards_unclassified') or [])


def test_white_egg_menu_with_normal_card_flow_keeps_the_flow_owner():
    mem = memory(27, 29)
    mem['battle']['survival'] = {
        'opens': 1, 'menu_ticks': 0, 'cards_checked': 0,
        'cards_attempted': [], 'egg_attempted': False}
    mem['battle']['card_flow'] = {'card': 'グリンボー', 'stage': 'list'}
    screen = menu(selected=1)
    screen.hidden_battle_commands = True
    actions = p.battle_menu_step(screen, mem)
    flow = mem['battle']['card_flow']
    assert actions == [p.pad('a')]
    assert flow['stage'] == 'list' and 'survival' not in flow
    assert 'menu_returns' not in flow
    assert mem['battle']['survival']['cards_checked'] == 0


def test_second_white_egg_row_after_summon_is_selected_despite_wide_spacing():
    mem = memory()
    mem['egg_uses'] = {'どうし': 2}
    p.battle_step(battle(mem), mem)
    assert p.battle_menu_step(menu(('たまごをつかう',)), mem) == [p.pad('a')]
    rescue = mem['battle']['survival']
    assert rescue['egg_attempts'] == 1

    p.monster_menu_step(ally_monster_view(), mem)
    assert mem['battle']['egg_summon_seen'] is True

    assert p.battle_menu_step(spaced_menu(), mem) == [p.pad('a')]
    assert mem['battle']['survival']['egg_attempts'] == 2
    assert not any(r.get('decision') == 'battle_survival_unavailable'
                   for r in mem.get('_records', ()))


def test_confirmed_summons_do_not_consume_the_failed_selection_budget():
    # docich#7096: カシュー had two measured summons, still had a white egg row,
    # and then fell because the two failed-selection retries were treated as if
    # they were two spent eggs. A confirmed summon is a used egg, not a failed
    # menu attempt; the hard per-battle cap remains the outer bound.
    mem = memory()
    mem['egg_uses'] = {'どうし': 4}
    p.battle_step(battle(mem), mem)
    assert p.battle_menu_step(menu(('たまごをつかう',)), mem) == [p.pad('a')]
    rescue = mem['battle']['survival']
    assert rescue['egg_attempts'] == 1

    p.monster_menu_step(ally_monster_view(), mem)
    assert rescue['egg_summon_confirmed'] is True
    assert p.battle_menu_step(spaced_menu(), mem) == [p.pad('a')]
    assert rescue['egg_attempts'] == 2

    p.monster_menu_step(ally_monster_view(), mem)
    assert p.battle_menu_step(spaced_menu(), mem) == [p.pad('a')]
    assert rescue['egg_attempts'] == 3
    assert mem['battle']['egg_selected'] == 3
    assert not any(r.get('decision') == 'battle_survival_unavailable'
                   for r in mem.get('_records', ()))


def test_nonhero_retreat_ban_is_recorded_once_without_opening_the_menu():
    mem = memory(12, 50)
    mem['battle'].update(ally='ココット', enemy='タピオカ', start_ally_hp=24,
                         side='attack', survival={'exhausted': True})
    assert p._hero_retreat_open(mem, mem['battle']) is None
    assert 'hero_retreat' not in mem['battle']
    assert p._hero_retreat_menu(menu(), mem, mem['battle']) is None
    assert mem['battle']['retreat_banned_noted'] is True
    assert p._hero_retreat_open(mem, mem['battle']) is None
    assert 'hero_retreat' not in mem['battle']
    assert not any(r['decision'] == 'battle_hero_retreat_open' for r in mem['_records'])
    assert len([r for r in mem['_records'] if r['decision'] == 'battle_retreat_banned']) == 1
