"""Boss-entry pre-combat seed, explicit measured handoff, and narrow draw wait."""
import json
from types import SimpleNamespace

from docich import hanjuku_policy as policy
from docich.hanjuku.flows import battle as battle_flow
from docich.hanjuku.flows import battle_menus
from docich.hanjuku.os_layer.font import TextLine
from docich.hanjuku.os_layer.screen import Battle, EggRow, Screen, _partial_egg_battle_menu, classify_text
from docich.hanjuku.state.regions import plan as _plan_region, world as _world

MESSAGE = 'ゼウスしょうぐんがボスじょうにせめこんだ!!'


def entry(text=MESSAGE):
    screen = Screen(lines=[], hand=None, text=text, kind='boss_attack_started')
    return screen


def seed_record(**extra):
    row = {
        'enemy': None, 'enemy_expected': 'クイーン', 'ally': 'ゼウス',
        'start_enemy_hp': None, 'start_ally_hp': None, 'enemy_hp': None, 'ally_hp': None,
        'cards_used': [], 'plan': None, 'cards_selected': [], 'cards_missing': [],
        'cards_unclassified': [], 'card_consumption_complete': True,
        'card_evidence_version': 1, 'card_hp_unread': True,
        'panel': 'boss_entry_seed', 'precombat': True, 'summon_scene': True,
        'castle': 'けっかい', 'side': 'attack', 'step': '1-B1',
        'entry_evidence': 'measured_boss_entry',
    }
    row.update(extra)
    return row


def test_measured_entry_opens_a_precombat_seed_without_start_hp_or_battle_start():
    mem = {'chapter': 1, 'launched': {'けっかい': {'general': 'ゼウス', 'step': '1-B1'}}}
    assert policy.message_step(entry(), mem) == [policy.hold_a(policy.BATTLE_TEXT_HOLD_A_FRAMES)]
    cur = mem['battle']
    assert cur['panel'] == 'boss_entry_seed' and cur['precombat'] is True
    assert cur['enemy'] is None and cur['enemy_expected'] == 'クイーン'
    assert cur['start_enemy_hp'] is None and cur['start_ally_hp'] is None
    assert cur['summon_scene'] is True and cur['card_hp_unread'] is True
    assert cur['entry_evidence'] == 'measured_boss_entry'
    assert not any(r['decision'] == 'battle_start' for r in mem['_records'])
    assert 'battles_started' not in mem.get('tally', {})


def test_complete_panel_replaces_the_seed_by_explicit_handoff_once():
    mem = {'chapter': 1, 'launched': {'けっかい': {'general': 'ゼウス', 'step': '1-B1'}}}
    assert policy.message_step(entry(), mem) == [policy.hold_a(policy.BATTLE_TEXT_HOLD_A_FRAMES)]
    panel = Screen([], None, '', battle=Battle('クイーン', 70, 'ゼウス', 74), kind='battle')
    assert policy.battle_step(panel, mem) == []
    assert mem['battle']['panel'] == 'boss_entry_seed'
    assert mem['battle']['precombat'] is True
    assert mem['battle_seen'] == ['クイーン', 'ゼウス']
    assert policy.battle_step(panel, mem) is not None
    cur = mem['battle']
    assert cur['panel'] == 'boss_entry_measured' and cur['precombat'] is False
    assert cur['enemy'] == 'クイーン' and cur['enemy_expected'] == 'クイーン'
    assert cur['start_enemy_hp'] == 70 and cur['start_ally_hp'] == 74
    assert cur['summon_scene'] is True
    assert sum(1 for r in mem['_records'] if r['decision'] == 'battle_start') == 1
    assert mem['tally']['battles_started'] == 1
    assert sum(1 for r in mem['_records'] if r['decision'] == 'boss_battle_seed_handoff') == 1


def test_critical_egg_opening_still_waits_for_the_seed_handoff_second_panel():
    mem = {'chapter': 1, 'battle': seed_record(), 'egg_uses': {'ゼウス': 4}}
    panel = Screen([], None, '', battle=Battle('クイーン', 70, 'ゼウス', 9), kind='battle')
    assert policy.battle_step(panel, mem) == []
    assert mem['battle']['panel'] == 'boss_entry_seed'
    assert mem['battle_seen'] == ['クイーン', 'ゼウス']
    assert policy.battle_step(panel, mem) is not None
    assert mem['battle']['panel'] == 'boss_entry_measured'
    assert not mem['battle'].get('critical_opening_single_panel')


def test_a_reading_latch_from_before_the_seed_does_not_open_the_first_panel():
    mem = {'chapter': 1, 'battle': seed_record(),
           'battle_seen': ['クイーン', 'ゼウス'], 'melee_opening_candidate': ['run', 'ゼウス', 'クイーン']}
    panel = Screen([], None, '', battle=Battle('クイーン', 70, 'ゼウス', 74), kind='battle')
    assert policy.battle_step(panel, mem) == []
    assert mem['battle']['panel'] == 'boss_entry_seed'
    assert mem['battle_seen'] == ['クイーン', 'ゼウス']
    assert policy.battle_step(panel, mem) is not None
    assert mem['battle']['panel'] == 'boss_entry_measured'


def test_seed_survives_until_the_second_handoff_reading_while_the_latch_advances():
    seed = seed_record(planned_cards=['イッテツーン'])
    mem = {'chapter': 1, 'battle': seed}
    panel = Screen([], None, '', battle=Battle('クイーン', 70, 'ゼウス', 74), kind='battle')
    assert policy.battle_step(panel, mem) == []
    assert mem['battle'] is seed
    assert mem['battle']['summon_scene'] is True
    assert mem['battle']['planned_cards'] == ['イッテツーン']
    assert mem['battle_seen'] == ['クイーン', 'ゼウス']
    assert isinstance(mem.get('boss_seed_handoff'), dict)
    assert policy.battle_step(panel, mem) is not None
    assert mem['battle'] is not seed
    assert mem['battle']['panel'] == 'boss_entry_measured'
    assert mem['battle']['summon_scene'] is True
    assert 'boss_seed_handoff' not in mem


def test_a_consecutive_entry_replacement_closes_the_old_seed_once():
    mem = {'chapter': 1, 'launched': {'けっかい': {'general': 'ゼウス', 'step': '1-B1'}}}
    assert policy.message_step(entry(), mem) == [policy.hold_a(policy.BATTLE_TEXT_HOLD_A_FRAMES)]
    assert mem['battle']['ally'] == 'ゼウス'
    second_text = 'ヘラしょうぐんがボスじょうにせめこんだ!!'
    mem['boss_entry_hold'] = {'text': second_text, 'n': battle_flow.BOSS_ENTRY_HOLD_LIMIT - 1}
    assert policy.message_step(entry(second_text), mem) == [policy.hold_a(policy.BATTLE_TEXT_HOLD_A_FRAMES)]
    assert mem['battle']['ally'] == 'ヘラ' and mem['battle']['panel'] == 'boss_entry_seed'
    assert _plan_region(mem)['attack']['general'] == 'ヘラ'
    closed = [r for r in mem['_records'] if r['decision'] == 'boss_battle_seed_closed']
    assert len(closed) == 1
    assert closed[0]['ally'] == 'ゼウス'
    assert closed[0]['screen_kind'] == 'boss_attack_started'


def test_remembered_entry_binds_a_standard_panel_after_the_shared_attack_slot_is_gone():
    entry = {'general': 'ゼウス', 'castle': 'けっかい', 'side': 'attack', 'step': '1-B1',
             'entry_evidence': 'measured_boss_entry'}
    mem = {'chapter': 1, 'world': {'boss_entry_last': {'ゼウス': dict(entry)}}}
    panel = Screen([], None, '', battle=Battle('クイーン', 70, 'ゼウス', 74), kind='battle')
    assert policy.battle_step(panel, mem) == []
    policy.battle_step(panel, mem)
    cur = mem['battle']
    assert (cur['castle'], cur['side'], cur['step'], cur['entry_evidence']) == (
        'けっかい', 'attack', '1-B1', 'measured_boss_entry')


def test_a_seed_closed_back_to_management_expires_the_remembered_entry():
    mem = {'chapter': 1, 'launched': {'けっかい': {'general': 'ゼウス', 'step': '1-B1'}}}
    assert policy.message_step(entry(), mem) == [policy.hold_a(policy.BATTLE_TEXT_HOLD_A_FRAMES)]
    assert _world(mem)['boss_entry_last']['ゼウス']['step'] == '1-B1'
    policy.battle_end(mem, 'main_menu')
    policy.battle_end(mem, 'main_menu')
    assert 'ゼウス' not in (_world(mem).get('boss_entry_last') or {})


def test_an_attack_defender_successor_keeps_the_entry_until_the_chain_ends():
    entry = {'general': 'ゼウス', 'castle': 'けっかい', 'side': 'attack', 'step': '1-B1',
             'entry_evidence': 'measured_boss_entry'}
    mem = {'chapter': 1, 'world': {'boss_entry_last': {'ゼウス': dict(entry)}},
           'battle': seed_record(panel='boss_entry_measured', precombat=False,
                                 enemy='クイーン', enemy_hp=0, ally_hp=12,
                                 start_enemy_hp=70, start_ally_hp=30)}
    battle_flow.battle_end(mem, 'attack_defender_successor', attack_continues=True)
    assert _world(mem)['boss_entry_last']['ゼウス']['step'] == '1-B1'


def test_mismatched_complete_panel_closes_the_seed_instead_of_absorbing_it():
    mem = {'chapter': 1, 'battle': seed_record()}
    panel = Screen([], None, '', battle=Battle('ゴブリン', 12, 'ヘラ', 30), kind='battle')
    assert policy.battle_step(panel, mem) == []
    assert 'battle' not in mem
    assert mem['battle_seen'] == ['ゴブリン', 'ヘラ']
    assert mem['_records'][-1]['decision'] == 'boss_battle_seed_closed'
    # ヘラ enters worn (30/59 max): the carry-over wear clause opens the
    # survival menu before melee instead of idling on the fresh panel.
    assert policy.battle_step(panel, mem) == [policy.pad('b')]
    cur = mem['battle']
    assert cur['enemy'] == 'ゴブリン' and cur['ally'] == 'ヘラ'
    assert 'panel' not in cur


def test_seed_end_emits_no_battle_result_or_card_miss():
    mem = {'chapter': 1, 'battle': seed_record()}
    policy.battle_end(mem, 'main_menu')
    assert mem.get('battle')
    policy.battle_end(mem, 'main_menu')
    assert 'battle' not in mem
    decisions = [r['decision'] for r in mem['_records']]
    assert 'boss_battle_seed_closed' in decisions
    assert 'battle_result' not in decisions
    assert 'battle_boss_card_missed' not in decisions
    assert 'stats' not in mem


def test_chapter_four_season_king_panel_replaces_the_seed(monkeypatch):
    mem = {'chapter': 4, 'battle': seed_record(enemy_expected='サマカンテ', castle='四季王城(南東)')}
    _plan_region(mem)['attack'] = {'general': 'ゼウス', 'castle': '四季王城(南東)', 'side': 'attack',
                                   'step': '4-B1', 'entry_evidence': 'measured_boss_entry'}
    rows = [SimpleNamespace(name='ゼウス', hp=74), SimpleNamespace(name='サマカンテ', hp=614)]
    monkeypatch.setattr(battle_flow, '_season_king_rows', lambda screen: rows)
    screen = Screen([], None, '', kind='text')
    battle_flow.observe_season_king_panel(screen, mem)
    assert mem['battle']['panel'] == 'boss_entry_seed'
    battle_flow.observe_season_king_panel(screen, mem)
    cur = mem['battle']
    assert cur['panel'] == 'season_king_stack' and cur['precombat'] is False
    assert cur['start_enemy_hp'] == 614 and cur['start_ally_hp'] == 74
    assert cur['summon_scene'] is True and cur['enemy_expected'] == 'サマカンテ'
    assert sum(1 for r in mem['_records'] if r['decision'] == 'battle_start') == 1


def line(y, x, text):
    return TextLine(y, tuple((x + i * 8, ch) for i, ch in enumerate(text)))


def test_egg_battle_pending_requires_stacked_hp_rows_and_a_command_fragment(monkeypatch):
    monkeypatch.setattr('docich.hanjuku.os_layer.screen._egg_rows', lambda frame: [])
    row = line(192, 176, 'たまごをつかう')
    base = {'lines': [row], 'menu_rows': [row], 'hand': None, 'text': ''}
    without_hp = Screen(**base)
    assert _partial_egg_battle_menu(None, without_hp) is False
    with_hp = Screen(**base, egg_rows=[EggRow('ゼウス', 74, 'ally', 32), EggRow('クイーン', 70, 'enemy', 48)])
    assert _partial_egg_battle_menu(None, with_hp) is True
    with_hp.egg_battle_menu_drawing = True
    with_hp.kind = classify_text(with_hp)
    assert with_hp.kind == 'egg_battle_menu_pending'


def test_egg_battle_pending_cap_promotes_a_static_partial_box(monkeypatch):
    calls = []

    def settled(screen, mem):
        calls.append((screen.kind, screen.egg_battle_menu_drawing))
        return ['settled']

    monkeypatch.setattr(battle_menus, 'egg_battle_step', settled)
    screen = Screen([], None, '', kind='egg_battle_menu_pending')
    mem = {}
    for _ in range(battle_menus.EGG_BATTLE_MENU_PENDING_MAX):
        assert battle_menus.egg_battle_menu_pending_step(screen, mem) == []
    assert battle_menus.egg_battle_menu_pending_step(screen, mem) == ['settled']
    assert calls == [('egg_battle_menu', False)]
    assert screen.kind == 'egg_battle_menu_pending'
    assert 'egg_battle_menu_pending_ticks' not in mem
    assert mem['_records'][-1]['decision'] == 'egg_battle_menu_incomplete'
    # The same unchanged partial shape does not pay the draw wait again,
    # including after the policy state is round-tripped through JSON.
    mem = json.loads(json.dumps(mem))
    assert battle_menus.egg_battle_menu_pending_step(screen, mem) == ['settled']
    assert calls == [('egg_battle_menu', False), ('egg_battle_menu', False)]


def confused_command_screen(attack_x=176, confused=True):
    message = line(32, 16, 'めをまわしてる！') if confused else line(32, 16, '')
    attack = line(192, attack_x, 'こうげき')
    grey_retreat = line(208, 176, 'たいきゃく')
    rows = [EggRow('ゼウス', 74, 'ally', 32), EggRow('クイーン', 70, 'enemy', 48)]
    screen = Screen(
        lines=[message, attack, grey_retreat], hand=None,
        text=(('めをまわしてる！' if confused else '') + 'こうげきたいきゃく'),
        menu_rows=[attack], menu_cursor=192, egg_rows=rows)
    screen.kind = classify_text(screen)
    return screen


def test_confused_summon_command_is_a_settled_egg_battle_menu():
    screen = confused_command_screen()
    assert screen.kind == 'egg_battle_menu'
    assert _partial_egg_battle_menu(None, screen) is False
    mem = {}
    assert battle_menus.egg_battle_step(screen, mem) == [battle_menus.pad('a')]
    assert mem['_records'][-1]['decision'] == 'egg_battle_confused_attack'


def test_confused_command_requires_the_right_column_self_command():
    left = confused_command_screen(attack_x=40)
    assert left.kind != 'egg_battle_menu'
    assert _partial_egg_battle_menu(None, left) is False
    mem = {'egg_battle': True}
    assert battle_menus.egg_battle_step(left, mem) == []
    assert mem['_records'][-1]['decision'] == 'egg_battle_confused_enemy_wait'


def test_unconfused_late_attack_fragment_stays_a_sliding_menu():
    screen = confused_command_screen(confused=False)
    assert _partial_egg_battle_menu(None, screen) is True
    screen.egg_battle_menu_drawing = True
    screen.kind = classify_text(screen)
    assert screen.kind == 'egg_battle_menu_pending'


def test_orchestrator_routes_the_confused_menu_to_attack(monkeypatch):
    from docich.hanjuku import orchestrator
    from docich.hanjuku.os_layer import screen as screen_mod
    screen = confused_command_screen()
    monkeypatch.setattr(screen_mod, 'parse', lambda frame, phase=None: screen)
    monkeypatch.setattr(orchestrator, 'classify', lambda frame: 'battle')

    class DummyFrame:
        def digest(self):
            return 'confused-command-frame'

    out, _ = orchestrator.decide(DummyFrame(), {'policy': {}})
    assert out[:1] == [battle_menus.pad('a')]


def _live_confused_frame():
    from pathlib import Path
    from docich.hanjuku_pixels import read_png
    path = Path(__file__).parent / 'fixtures/hanjuku/g1590-confused-red-message.png'
    return read_png(path).resized()


def test_live_red_confusion_message_settles_the_menu_and_attacks():
    # g1590 2026-12-10 04:40: the red めをまわしてる！ row was invisible to the
    # light-text pass, the box read as a sliding partial menu with an unread
    # cursor, and six ups were followed by an indefinite input hold.
    from docich.hanjuku.orchestrator import classify
    from docich.hanjuku.os_layer.screen import parse
    frame = _live_confused_frame()
    screen = parse(frame, phase=classify(frame))
    assert 'めをまわしてる' in screen.text
    assert screen.egg_battle_menu_drawing is False
    assert screen.kind == 'egg_battle_menu'
    mem = {}
    assert battle_menus.egg_battle_step(screen, mem) == [battle_menus.pad('a')]
    assert mem['_records'][-1]['decision'] == 'egg_battle_confused_attack'


def test_live_red_confusion_frame_routes_through_the_orchestrator():
    from docich.hanjuku import orchestrator
    out, _ = orchestrator.decide(_live_confused_frame(), {'policy': {}})
    assert out[:1] == [battle_menus.pad('a')]


def _live_nebaneba_grey_frame():
    """The live ネバネバ frame with both command rows in measured disabled grey.

    g1190-ch9-nebaneba-battle-menu.png has the same red status row, knight and
    stacked HP panel, but its two commands are white.  Recolouring exactly the
    light command pixels reproduces the later lock report without weakening the
    old white-menu regression: dakuten live in the tile row above y192, so the
    recolour starts at y184 and stays below the red y176 status row.
    """
    from pathlib import Path
    from docich.hanjuku.os_layer.pixels import Frame
    from docich.hanjuku_pixels import read_png
    path = Path(__file__).parent / 'fixtures/hanjuku/g1190-ch9-nebaneba-battle-menu.png'
    frame = read_png(path).resized()
    rgb = bytearray(frame.rgb)
    for y in range(184, 216):
        for x in range(176, 256):
            i = (y * frame.width + x) * 3
            if min(rgb[i:i + 3]) > 180:
                rgb[i:i + 3] = bytes((106, 105, 106))
    return Frame(frame.width, frame.height, bytes(rgb))


def test_live_red_nebaneba_grey_menu_settles_the_menu_and_attacks():
    from docich.hanjuku.orchestrator import classify
    from docich.hanjuku.os_layer.screen import parse
    frame = _live_nebaneba_grey_frame()
    screen = parse(frame, phase=classify(frame))
    assert screen.menu_rows == []
    assert [(row.y, row.spans()) for row in screen.grey_menu_rows
            if row.spans()] == [(192, [(176, 'こうげき')]), (208, [(176, 'たいきゃく')])]
    assert 'ネバネバ' in screen.text
    assert screen.menu_cursor == 192
    assert screen.egg_rows
    assert classify_text(screen) == 'egg_battle_menu'
    assert screen.kind == 'egg_battle_menu'
    assert screen.egg_battle_menu_drawing is False
    mem = {}
    assert battle_menus.egg_battle_step(screen, mem) == [battle_menus.pad('a')]
    assert mem['_records'][-1]['decision'] == 'egg_battle_status_locked_attack'


def test_live_red_nebaneba_grey_frame_routes_through_the_orchestrator():
    from docich.hanjuku import orchestrator
    out, _ = orchestrator.decide(_live_nebaneba_grey_frame(), {'policy': {}})
    assert out[:1] == [battle_menus.pad('a')]


def test_nebaneba_left_column_enemy_command_waits():
    attack = line(192, 40, 'こうげき')
    retreat = line(208, 40, 'たいきゃく')
    rows = [EggRow('ブリオッシュ', 30, 'ally', 176), EggRow('なめくじおとこ', 123, 'enemy', 200)]
    screen = Screen(lines=[attack, retreat], hand=None, text='ネバネバ!!',
                    menu_rows=[], grey_menu_rows=[attack, retreat], menu_cursor=192,
                    egg_rows=rows, red_status_message='ネバネバ!!', kind='egg_battle_menu')
    mem = {'egg_battle': True}
    assert battle_menus.egg_battle_step(screen, mem) == []
    assert mem['_records'][-1]['decision'] == 'egg_battle_status_locked_enemy_wait'


def test_left_column_enemy_status_wait_is_bounded_and_cleared_on_own_menu():
    attack = line(192, 40, 'こうげき')
    retreat = line(208, 40, 'たいきゃく')
    rows = [EggRow('ブリオッシュ', 30, 'ally', 176), EggRow('なめくじおとこ', 123, 'enemy', 200)]
    enemy = Screen(lines=[attack, retreat], hand=None, text='ネバネバ!!',
                   menu_rows=[], grey_menu_rows=[attack, retreat], menu_cursor=192,
                   egg_rows=rows, red_status_message='ネバネバ!!', kind='egg_battle_menu')
    mem = {'egg_battle': True}
    sent = []
    for _ in range(100):
        mem = json.loads(json.dumps(mem))
        actions = battle_menus.egg_battle_step(enemy, mem)
        assert actions in ([], [battle_menus.pad('b')])
        sent.extend(actions)
    assert mem['enemy_status_menu']['observations'] == 31
    assert sent
    assert battle_menus.egg_battle_step(confused_command_screen(), mem) == [battle_menus.pad('a')]
    assert 'enemy_status_menu' not in mem


def test_same_shape_red_status_names_are_not_hardcoded_to_nebaneba():
    attack = line(192, 176, 'こうげき')
    retreat = line(208, 176, 'たいきゃく')
    rows = [EggRow('ブリオッシュ', 30, 'ally', 176), EggRow('なめくじおとこ', 123, 'enemy', 200)]
    screen = Screen(lines=[attack, retreat], hand=None, text='ないている!!',
                    menu_rows=[], grey_menu_rows=[attack, retreat], menu_cursor=192,
                    egg_rows=rows, red_status_message='ないている!!')
    screen.kind = classify_text(screen)
    assert screen.kind == 'egg_battle_menu'
    mem = {}
    assert battle_menus.egg_battle_step(screen, mem) == [battle_menus.pad('a')]
    assert mem['_records'][-1]['decision'] == 'egg_battle_status_locked_attack'
