"""boss_entry_hold で携行札文脈が消える回帰の修正 (U1〜U5/D1/D2, v1953)。

保留中のボス突入が seed を作らず、召喚獣敗北後に切り札を使わず攻撃する
事象への上流 (実測台帳からの回復) と下流安全網 (台帳回復・有界実画面プローブ)。
"""
from docich import hanjuku_chart as chart, hanjuku_policy as policy
from docich.hanjuku.flows import battle as battle_flow
from docich.hanjuku.flows import battle_menus as menus
from docich.hanjuku.os_layer.screen import Battle, EggRow, Screen
from docich.hanjuku.state.regions import plan as _plan_region
from docich.hanjuku_font import TextLine

MESSAGE = 'ゼウスしょうぐんがボスじょうにせめこんだ!!'
BOSS1 = 'けっかい'


def launched_mem(snaps, *, chapter=1, tick=100, **extra):
    mem = {'chapter': chapter, 'tick': tick,
           'world': {'launched_orders': dict(snaps)}}
    mem.update(extra)
    return mem


def snap(step, general='ゼウス', target=BOSS1, cards=(), tick=90, **extra):
    row = {'step': step, 'general': general, 'target': target,
           'cards': list(cards), 'confirmation_tick': tick}
    row.update(extra)
    return row


def seed_record(**extra):
    row = {
        'enemy': None, 'enemy_expected': 'クイーン', 'ally': 'ゼウス',
        'start_enemy_hp': None, 'start_ally_hp': None, 'enemy_hp': None, 'ally_hp': None,
        'cards_used': [], 'plan': None, 'cards_selected': [], 'cards_missing': [],
        'cards_unclassified': [], 'card_consumption_complete': True,
        'card_evidence_version': 1, 'card_hp_unread': True,
        'panel': 'boss_entry_seed', 'precombat': True, 'summon_scene': True,
        'castle': BOSS1, 'side': 'attack', 'step': '1-B1',
        'entry_evidence': 'measured_boss_entry',
    }
    row.update(extra)
    return row


# --- U1: _measured_boss_kit -------------------------------------------------

def test_measured_boss_kit_picks_newest_launch_and_deducts_kit_spent():
    mem = launched_mem({
        'X-B1': snap('X-B1', cards=['イッテツーン'], tick=50),
        'X-B2': snap('X-B2', cards=['イッテツーン', 'イッテツーン', 'バルムンク'], tick=90),
    }, kit_spent={'X-B2': ['イッテツーン']})
    assert policy._measured_boss_kit(mem, 'ゼウス', BOSS1) == (
        'X-B2', ['イッテツーン', 'バルムンク'])
    assert policy._measured_boss_kit(mem, 'ヘラ', BOSS1) == (None, None)


def test_measured_boss_kit_distinguishes_confirmed_empty_from_unknown():
    mem = launched_mem(
        {'X-B1': snap('X-B1', cards=['バルムンク'])},
        kit_spent={'X-B1': ['バルムンク']})
    assert policy._measured_boss_kit(mem, 'ゼウス', BOSS1) == ('X-B1', [])
    # departure_binding 付きで検証を通らない候補は fail-closed で不明。
    bad = snap('X-B1', cards=['バルムンク'],
               departure_binding={'confirm_tick': 90})
    mem2 = launched_mem({'X-B1': bad})
    assert policy._measured_boss_kit(mem2, 'ゼウス', BOSS1) == (None, None)


def test_measured_boss_kit_time_windows_site_moving_and_ordinary():
    # その他ボス: LONG_MARCH_TICKS を超えた出撃は不明。
    old = launched_mem({'X-B1': snap('X-B1', cards=['バルムンク'], tick=0)},
                       tick=100000)
    assert policy._measured_boss_kit(old, 'ゼウス', BOSS1) == (None, None)
    # 第9話: MOVING_BOSS_LATE_ENTRY_TICKS の窓では古くても拾う。
    ch9 = launched_mem(
        {'9-B1': snap('9-B1', target=chart.boss_castle(9),
                      cards=['バルムンク'], tick=10000)},
        chapter=9, tick=20000)
    assert policy._measured_boss_kit(
        ch9, 'ゼウス', chart.boss_castle(9)) == ('9-B1', ['バルムンク'])
    # 四季王サイト: SITE_LATE_ENTRY_TICKS の窓 (LONG より長い) で拾う。
    site = chart.boss_sites(4)[0]
    ch4 = launched_mem(
        {'4-B1': snap('4-B1', target=site, cards=['バルムンク'], tick=7000)},
        chapter=4, tick=10000)
    assert policy._measured_boss_kit(ch4, 'ゼウス', site) == (
        '4-B1', ['バルムンク'])


def test_measured_boss_kit_fallback_only_when_launched_orders_empty():
    evidence = {'actual_general': 'ゼウス',
                'observed_metric': {'cards': ['バルムンク']}}
    mem = {'chapter': 1, 'tick': 100,
           'world': {'sorties': {'X-B1': {'general': 'ゼウス', 'target': BOSS1,
                                          'evidence': evidence}}}}
    assert policy._measured_boss_kit(mem, 'ゼウス', BOSS1) == (
        'X-B1', ['バルムンク'])
    # 一意でなければ不明。
    mem['world']['sorties']['X-B2'] = {
        'general': 'ゼウス', 'target': BOSS1,
        'evidence': {'actual_general': 'ゼウス',
                     'observed_metric': {'cards': ['イッテツーン']}}}
    assert policy._measured_boss_kit(mem, 'ゼウス', BOSS1) == (None, None)
    # launched_orders が空でなければ fallback しない。
    mem2 = launched_mem(
        {'X-B9': snap('X-B9', general='ヘラ', cards=['バルムンク'])})
    mem2['world']['sorties'] = {'X-B1': {'general': 'ゼウス', 'target': BOSS1,
                                         'evidence': evidence}}
    assert policy._measured_boss_kit(mem2, 'ゼウス', BOSS1) == (None, None)


def test_measured_boss_kit_fallback_rejects_non_boss_target():
    evidence = {'actual_general': 'ゼウス',
                'observed_metric': {'cards': ['バルムンク']}}
    for row in ({'general': 'ゼウス', 'target': 'ゴーメン', 'tick': 90,
                 'evidence': evidence},
                {'general': 'ゼウス', 'planned_target': 'ゴーメン',
                 'evidence': evidence},
                {'general': 'ゼウス', 'evidence': evidence}):
        mem = {'chapter': 1, 'tick': 100,
               'world': {'sorties': {'X-B1': row}}}
        assert policy._measured_boss_kit(mem, 'ゼウス', BOSS1) == (None, None)
    # retired_sorties の非ボス行も採用しない。
    mem = {'chapter': 1, 'tick': 100,
           'world': {'retired_sorties': {'X-B1': [
               {'general': 'ゼウス', 'target': 'ゴーメン', 'tick': 90,
                'evidence': evidence}]}}}
    assert policy._measured_boss_kit(mem, 'ゼウス', BOSS1) == (None, None)


def test_measured_boss_kit_fallback_rejects_out_of_window_tick():
    evidence = {'actual_general': 'ゼウス',
                'observed_metric': {'cards': ['バルムンク']}}
    # tick 付きで窓外 (LONG_MARCH_TICKS 超過) のボス対象証拠は除外する。
    mem = {'chapter': 1, 'tick': 100000,
           'world': {'sorties': {'X-B1': {'general': 'ゼウス', 'target': BOSS1,
                                           'tick': 0, 'evidence': evidence}}}}
    assert policy._measured_boss_kit(mem, 'ゼウス', BOSS1) == (None, None)
    # 窓内の tick 付きボス行は採用する。
    mem['tick'] = 100
    assert policy._measured_boss_kit(mem, 'ゼウス', BOSS1) == (
        'X-B1', ['バルムンク'])
    # planned_target がボス城なら (target 無しでも) 採用する。
    mem2 = {'chapter': 1, 'tick': 100,
            'world': {'sorties': {'X-B1': {'general': 'ゼウス',
                                            'planned_target': BOSS1,
                                            'evidence': evidence}}}}
    assert policy._measured_boss_kit(mem2, 'ゼウス', BOSS1) == (
        'X-B1', ['バルムンク'])


# --- U2/U3: 保留中の先行 seed ----------------------------------------------

def test_boss_entry_hold_precreates_seed_with_measured_kit():
    mem = launched_mem({'X-B1': snap(
        'X-B1', cards=['バルムンク', 'イッテツーン'])})
    screen = Screen(lines=[], hand=None, text=MESSAGE, kind='boss_attack_started')
    assert policy.message_step(screen, mem) == []  # 画面は閉じない
    assert mem['boss_entry_hold'] == {'text': MESSAGE, 'n': 1, 'tick': 100}
    cur = mem['battle']
    assert cur['panel'] == 'boss_entry_seed'
    assert cur['step'] == 'X-B1' and cur['kit_source'] == 'measured_boss_kit'
    assert cur['planned_cards'] == ['バルムンク', 'イッテツーン']
    assert _plan_region(mem).get('attack') is None  # 保留中は立てない
    seeded = [r for r in mem['_records'] if r['decision'] == 'boss_battle_seeded']
    assert seeded and seeded[0]['observed_metric']['kit_step'] == 'X-B1'
    assert seeded[0]['observed_metric']['kit_source'] == 'measured_boss_kit'


def test_close_boss_entry_seed_keeps_seed_while_same_general_hold_alive():
    mem = {'chapter': 1, 'battle': seed_record(away=1),
           'boss_entry_hold': {'text': MESSAGE, 'n': 2, 'tick': 0}}
    policy.battle_end(mem, 'boss_attack_started')
    assert mem.get('battle', {}).get('panel') == 'boss_entry_seed'
    # 本経路: 管理画面戻り (battle_end -> _close_boss_entry_seed の
    # ENTRY_RETURN_KINDS 分岐) で stale な同将軍 hold も破棄する。
    policy.battle_end(mem, 'main_menu')
    assert 'battle' not in mem
    assert 'boss_entry_hold' not in mem


def test_battle_end_main_menu_discards_stale_hold_via_close_seed():
    mem = {'chapter': 1, 'tick': 100, 'battle': seed_record(away=1),
           'boss_entry_hold': {'text': MESSAGE, 'n': 1, 'tick': 100}}
    policy.battle_end(mem, 'main_menu')
    assert 'battle' not in mem
    assert 'boss_entry_hold' not in mem


def test_message_step_same_entry_early_return_pops_residual_hold():
    mem = {'chapter': 1, 'tick': 100,
           'boss_entry_hold': {'text': MESSAGE, 'n': 1, 'tick': 100}}
    _plan_region(mem)['attack'] = {
        'general': 'ゼウス', 'castle': BOSS1, 'side': 'attack', 'step': 'X-B1',
        'entry_evidence': 'measured_boss_entry'}
    screen = Screen(lines=[], hand=None, text=MESSAGE, kind='boss_attack_started')
    assert policy.message_step(screen, mem) == [policy.hold_a(policy.BATTLE_TEXT_HOLD_A_FRAMES)]
    assert 'boss_entry_hold' not in mem


# --- U4/U5: 保留解放と seed ハンドオフ --------------------------------------

def test_consume_hold_releases_on_complete_panel_and_hands_off_kit():
    mem = launched_mem({'X-B1': snap('X-B1', cards=['バルムンク'])},
                       boss_entry_hold={'text': MESSAGE, 'n': 2, 'tick': 95})
    panel = Screen([], None, '', battle=Battle('クイーン', 70, 'ゼウス', 74),
                   kind='battle')
    assert policy.battle_step(panel, mem) == []
    assert mem['battle']['panel'] == 'boss_entry_seed'
    assert 'boss_entry_hold' not in mem
    policy.battle_step(panel, mem)
    cur = mem['battle']
    assert cur['panel'] == 'boss_entry_measured'
    assert cur['step'] == 'X-B1'
    assert cur['planned_cards'] == ['バルムンク']
    assert cur['castle'] == BOSS1 and cur['side'] == 'attack'
    released = [r for r in mem['_records']
                if r['decision'] == 'attack_observed'
                and r.get('deviation_reason') == 'boss_entry_hold_released']
    assert len(released) == 1
    assert released[0]['release_trigger'] == 'battle'
    assert _plan_region(mem)['attack']['step'] == 'X-B1'


def test_seed_handoff_inherits_step_and_planned_cards():
    mem = {'chapter': 1, 'battle': seed_record(
        step='X-B1', planned_cards=['バルムンク'])}
    _plan_region(mem)['attack'] = {
        'general': 'ゼウス', 'castle': BOSS1, 'side': 'attack', 'step': None,
        'entry_evidence': 'measured_boss_entry'}
    panel = Screen([], None, '', battle=Battle('クイーン', 70, 'ゼウス', 74),
                   kind='battle')
    policy.battle_step(panel, mem)
    policy.battle_step(panel, mem)
    cur = mem['battle']
    assert cur['panel'] == 'boss_entry_measured'
    assert cur['step'] == 'X-B1'
    assert cur['planned_cards'] == ['バルムンク']


def test_consume_hold_expired_window_discards_without_seed():
    mem = {'chapter': 1, 'tick': 100000,
           'boss_entry_hold': {'text': MESSAGE, 'n': 3, 'tick': 0}}
    screen = Screen([], None, '', battle=Battle('クイーン', 70, 'ゼウス', 74),
                    kind='battle')
    assert policy.consume_boss_entry_hold(mem, screen) is False
    assert 'boss_entry_hold' not in mem
    assert 'battle' not in mem
    assert any(r['decision'] == 'situation_held' for r in mem['_records'])
    assert not any(r['decision'] == 'attack_observed' for r in mem['_records'])


def test_consume_hold_management_return_discards_hold():
    mem = {'chapter': 1, 'tick': 100,
           'boss_entry_hold': {'text': MESSAGE, 'n': 1, 'tick': 100}}
    screen = Screen([], None, '', kind='main_menu')
    assert policy.consume_boss_entry_hold(mem, screen) is False
    assert 'boss_entry_hold' not in mem
    assert 'battle' not in mem


def test_consume_hold_mismatch_or_other_real_battle_keeps_hold():
    hold = {'text': MESSAGE, 'n': 1, 'tick': 95}
    mem = {'chapter': 1, 'tick': 100, 'boss_entry_hold': dict(hold)}
    screen = Screen([], None, '', battle=Battle('クイーン', 70, 'ヘラ', 59),
                    kind='battle')
    assert policy.consume_boss_entry_hold(mem, screen) is False
    assert mem['boss_entry_hold'] == hold
    # 別将軍の実戦闘が生きている間も解放しない。
    mem2 = {'chapter': 1, 'tick': 100, 'boss_entry_hold': dict(hold),
            'battle': {'ally': 'ヘラ', 'enemy': 'クイーン', 'panel': 'battle'}}
    screen2 = Screen([], None, '', battle=Battle('クイーン', 70, 'ゼウス', 74),
                     kind='battle')
    assert policy.consume_boss_entry_hold(mem2, screen2) is False
    assert mem2['boss_entry_hold'] == hold


def test_consume_hold_keeps_hold_during_same_general_defense_battle():
    hold = {'text': MESSAGE, 'n': 1, 'tick': 95}
    existing_attack = {'general': 'ゼウス', 'castle': 'ゴーメン',
                       'side': 'defense', 'step': None}
    mem = {'chapter': 1, 'tick': 100, 'boss_entry_hold': dict(hold),
           'battle': {'ally': 'ゼウス', 'enemy': 'クイーン', 'panel': 'battle',
                      'side': 'defense', 'castle': BOSS1}}
    _plan_region(mem)['attack'] = dict(existing_attack)
    screen = Screen([], None, '', battle=Battle('クイーン', 70, 'ゼウス', 74),
                    kind='battle')
    assert policy.consume_boss_entry_hold(mem, screen) is False
    assert mem['boss_entry_hold'] == hold
    assert _plan_region(mem)['attack'] == existing_attack
    assert mem['battle']['side'] == 'defense'
    assert not any(r['decision'] == 'attack_observed'
                   and r.get('deviation_reason') == 'boss_entry_hold_released'
                   for r in mem.get('_records', []))
    # 別城への攻撃の実戦闘中も hold を保持し plan.attack を上書きしない。
    mem2 = {'chapter': 1, 'tick': 100, 'boss_entry_hold': dict(hold),
            'battle': {'ally': 'ゼウス', 'enemy': 'クイーン', 'panel': 'battle',
                       'side': 'attack', 'castle': 'ゴーメン'}}
    _plan_region(mem2)['attack'] = dict(existing_attack)
    assert policy.consume_boss_entry_hold(mem2, screen) is False
    assert mem2['boss_entry_hold'] == hold
    assert _plan_region(mem2)['attack'] == existing_attack


def test_consume_hold_without_integer_tick_is_discarded_fail_closed():
    screen = Screen([], None, '', battle=Battle('クイーン', 70, 'ゼウス', 74),
                    kind='battle')
    for held in ({'text': MESSAGE, 'n': 1},
                 {'text': MESSAGE, 'n': 1, 'tick': None},
                 {'text': MESSAGE, 'n': 1, 'tick': '95'}):
        mem = {'chapter': 1, 'tick': 100, 'boss_entry_hold': dict(held)}
        assert policy.consume_boss_entry_hold(mem, screen) is False
        assert 'boss_entry_hold' not in mem
        assert 'battle' not in mem
        assert _plan_region(mem).get('attack') is None
        assert any(r['decision'] == 'situation_held' for r in mem['_records'])
        assert not any(r['decision'] == 'attack_observed'
                       and r.get('deviation_reason') == 'boss_entry_hold_released'
                       for r in mem['_records'])
    # 保留中 seed が生きていても、tick 無し hold の破棄で seed も閉じる。
    mem = {'chapter': 1, 'tick': 100, 'battle': seed_record(),
           'boss_entry_hold': {'text': MESSAGE, 'n': 1}}
    assert policy.consume_boss_entry_hold(mem, screen) is False
    assert 'boss_entry_hold' not in mem
    assert 'battle' not in mem


# --- D1/D2: 召喚戦メニュー側の安全網 -----------------------------------------

def egg_menu(text='こうげきもうこうげき', cursor=176):
    rows = [TextLine(176, ((176, 'こうげき'),)),
            TextLine(192, ((176, 'もうこうげき'),))]
    screen = Screen(rows, None, text, kind='egg_battle_menu',
                    menu_rows=rows, menu_cursor=cursor)
    screen.egg_rows = [EggRow('ゼウス', 74, 'ally', 32),
                       EggRow('クイーン', 70, 'enemy', 48)]
    return screen


def boss_battle_dict(**extra):
    row = {'ally': 'ゼウス', 'enemy': 'クイーン', 'ally_hp': 74, 'enemy_hp': 70,
           'start_ally_hp': 74, 'start_enemy_hp': 70, 'castle': BOSS1,
           'side': 'attack', 'planned_cards': [], 'cards_used': [],
           'card_evidence_version': 1}
    row.update(extra)
    return row


def test_boss_kit_recovered_from_ledger_in_egg_battle():
    mem = launched_mem(
        {'1-B1': snap('1-B1', cards=['バルムンク'])},
        battle=boss_battle_dict())
    menus.egg_battle_step(egg_menu(), mem)
    cur = mem['battle']
    assert cur['step'] == '1-B1'
    assert cur['planned_cards'] == ['バルムンク']
    assert 'entry_evidence' not in cur  # 捏造しない
    assert any(r['decision'] == 'battle_boss_kit_recovered'
               for r in mem['_records'])


def test_boss_kit_probe_scroll_bound_then_failed():
    mem = {'chapter': 1, 'tick': 100, 'battle': boss_battle_dict()}
    for _ in range(menus.SUMMON_CARD_SCROLL_LIMIT):
        assert menus.egg_battle_step(egg_menu(), mem) == [menus.pad('down')]
    probe = mem['battle']['boss_kit_probe']
    assert probe['scope'] == ['ゼウス', 'クイーン'] and probe['opens'] == 0
    # 上限後はプローブ失敗として記録し攻撃へ戻る。
    actions = menus.egg_battle_step(egg_menu(), mem)
    assert actions == [menus.pad('a')]
    assert mem['battle']['boss_kit_probe']['done'] is True
    assert mem['battle']['summon_card_reveal_failed'] is True
    assert any(r['decision'] == 'battle_boss_kit_probe_failed'
               for r in mem['_records'])


def test_boss_kit_probe_reads_real_list_twice():
    rows = [TextLine(176, ((176, 'こうげき'),)),
            TextLine(192, ((176, 'きりふだ'),)),
            TextLine(208, ((176, 'たいきゃく'),))]
    screen = Screen(rows, None, 'こうげききりふだたいきゃく',
                    kind='egg_battle_menu', menu_rows=rows, menu_cursor=192)
    screen.egg_rows = [EggRow('ゼウス', 74, 'ally', 32),
                       EggRow('クイーン', 70, 'enemy', 48)]
    mem = {'chapter': 1, 'tick': 100, 'battle': boss_battle_dict()}
    assert menus.egg_battle_step(screen, mem) == [menus.pad('a')]
    flow = mem['battle']['card_flow']
    assert flow['card'] is None and flow['read_kit'] is True
    assert flow['boss_kit_probe'] is True
    assert mem['battle']['boss_kit_probe']['opens'] == 1
    list_rows = [TextLine(176, ((176, 'バルムンク'),))]
    for expected in ([], [menus.pad('b'), menus.pad('b')]):
        list_screen = Screen(list_rows, None, 'バルムンク', kind='card_list',
                             menu_rows=list_rows, menu_cursor=176)
        list_screen.egg_rows = [EggRow('ゼウス', 74, 'ally', 32),
                                EggRow('クイーン', 70, 'enemy', 48)]
        assert menus.card_list_step(list_screen, mem) == expected
    assert mem['battle']['planned_cards'] == ['バルムンク']
    assert mem['battle']['card_flow'] is None


def kirifuda_egg_menu(cursor=176):
    rows = [TextLine(176, ((176, 'こうげき'),)),
            TextLine(192, ((176, 'きりふだ'),)),
            TextLine(208, ((176, 'たいきゃく'),))]
    screen = Screen(rows, None, 'こうげききりふだたいきゃく',
                    kind='egg_battle_menu', menu_rows=rows, menu_cursor=cursor)
    screen.egg_rows = [EggRow('ゼウス', 74, 'ally', 32),
                       EggRow('クイーン', 70, 'enemy', 48)]
    return screen


def test_boss_kit_probe_move_budget_fails_closed_when_cursor_stuck():
    mem = {'chapter': 1, 'tick': 100, 'battle': boss_battle_dict()}
    for spent in range(1, menus.DEFENSE_MENU_READ_LIMIT + 1):
        assert menus.egg_battle_step(kirifuda_egg_menu(), mem) == [menus.pad('down')]
        probe = mem['battle']['boss_kit_probe']
        assert probe['move_ticks'] == spent
        assert probe['done'] is False
    # カーソル不動の画面を繰り返しても上限でプローブ失敗し、攻撃へ抜ける。
    actions = menus.egg_battle_step(kirifuda_egg_menu(), mem)
    assert actions == [menus.pad('a')]
    assert mem['battle']['boss_kit_probe']['done'] is True
    assert mem['battle']['summon_card_reveal_failed'] is True
    assert any(r['decision'] == 'battle_boss_kit_probe_failed'
               for r in mem['_records'])


def test_boss_kit_probe_empty_list_marks_cards_empty():
    mem = {'chapter': 1, 'tick': 100}
    cur = boss_battle_dict(boss_kit_probe={'scope': ['ゼウス', 'クイーン'],
                                           'opens': 1, 'done': False})
    flow = {'card': None, 'stage': 'list', 'read_kit': True, 'boss_kit_probe': True}
    cur['card_flow'] = flow
    screen = Screen([], None, 'きりふだなし', kind='card_list')
    assert menus._boss_kit_read(screen, mem, cur, flow, []) == [
        menus.pad('b'), menus.pad('b')]
    assert cur['cards_empty_observed'] is True
    assert cur['boss_kit_probe']['done'] is True


def test_boss_kit_read_keeps_duplicate_card_copies():
    mem = {'chapter': 1, 'tick': 100}
    cur = boss_battle_dict(boss_kit_probe={'scope': ['ゼウス', 'クイーン'],
                                           'opens': 1, 'done': False})
    flow = {'card': None, 'stage': 'list', 'read_kit': True, 'boss_kit_probe': True}
    cur['card_flow'] = flow
    screen = Screen([], None, 'ファバードファバードファバード', kind='card_list')
    names = ['ファバード', 'ファバード', 'ファバード']
    assert menus._boss_kit_read(screen, mem, cur, flow, list(names)) == []
    assert menus._boss_kit_read(screen, mem, cur, flow, list(names)) == [
        menus.pad('b'), menus.pad('b')]
    assert cur['planned_cards'] == ['ファバード', 'ファバード', 'ファバード']
    assert cur['boss_kit_probe']['done'] is True
