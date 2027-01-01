"""A boss met only on the summon menu leaves a fight record (g1841 2026-12-26)."""
import json

import pytest

from docich.hanjuku_speedrun import hanjuku_commentary as commentary
from docich.hanjuku_speedrun.hanjuku.flows import battle
from docich.hanjuku_speedrun.hanjuku.os_layer.phase import arena_struck_red, classify
from docich.hanjuku_speedrun.hanjuku.orchestrator import decide
from docich.hanjuku_speedrun.hanjuku.flows import map as map_flow
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import parse
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import EggRow, Screen
from docich.hanjuku_speedrun.hanjuku.state.regions import sorties as _sorties
from pathlib import Path


@pytest.fixture(autouse=True)
def chart(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def seeded(chapter=12):
    mem = {'chapter': chapter, 'tick': 5, '_records': []}
    battle._boss_entry_seed(mem, 'ラクレット', 'ボス', 'A:1')
    return mem


def see(mem, foe, hp, ally=('ラクレット', 36)):
    screen = Screen([], None, '', kind='egg_battle_menu')
    screen.egg_rows = [EggRow(*ally, 'ally', 191), EggRow(foe, hp, 'enemy', 207)]
    battle.observe_boss_monster(screen, mem)


def rows(mem):
    return [(r['decision'], r['enemy'], r.get('outcome'), r['observed_metric']['enemy_hp'])
            for r in mem['_records'] if r['decision'] in ('battle_start', 'battle_result')]


def test_the_entry_seed_marks_the_persistent_boss_no_start_stage():
    mem = seeded()
    assert mem['boss_no_start_stage'] == 'post_entry'


def test_one_start_and_the_last_hp_at_the_end():
    mem = seeded()
    see(mem, 'ボイルド', 793)
    see(mem, 'ボイルド', 411, ally=('あけまつ', 478))      # our monster is out
    see(mem, 'ボイルド', 29, ally=('ラクレット', 18))
    assert mem['battle']['enemy'] is None                  # no decision input changed
    battle._close_boss_entry_seed(mem, mem['battle'], 'text', 'test')
    assert rows(mem) == [('battle_start', 'ボイルド', None, 793),
                         ('battle_result', 'ボイルド', 'unclassified', 29)]
    assert mem['boss_no_start_stage'] == 'post_entry_unmeasured'


def test_the_next_form_proves_the_one_before_fell():
    mem = seeded()
    see(mem, 'クーモン', 90)
    see(mem, 'スーモン', 1585)
    assert rows(mem) == [('battle_start', 'クーモン', None, 90), ('battle_result', 'クーモン', 'win', 0),
                         ('battle_start', 'スーモン', None, 1585)]


def test_an_earlier_final_boss_form_does_not_rewrite_a_later_one():
    mem = seeded()
    see(mem, 'ボイルド', 30)
    see(mem, 'スーモン', 100)
    assert rows(mem) == [('battle_start', 'ボイルド', None, 30)]
    assert mem['battle']['boss_fight']['enemy'] == 'ボイルド'


def test_an_ordinary_summon_is_not_the_boss():
    mem = seeded()
    see(mem, 'キングエッグマン', 999)
    assert not rows(mem)


def test_the_boss_defeat_stage_closes_the_fight_before_the_stale_text_bound():
    """g1874 2026-12-26 19:57:13: アルテミス beat だいまおう (last panel HP 62);
    the defeat stage then played だいまおう「おのれ…… on the red curtain.
    Holding the record through the narration hit the 80-frame stale bound at
    19:58:20 (boss_battle_seed_closed with the limit reason)."""
    frame = read_png(Path(__file__).resolve().parents[1] / 'fixtures/hanjuku/g1874-ch5-boss-defeat-stage.png')
    screen = parse(frame, phase=classify(frame))
    assert screen.kind == 'text' and screen.text.startswith('だいまおう「')
    mem = {'chapter': 5, 'tick': 5, '_records': [],
           'sorties': {'5-B1': {'general': 'アルテミス', 'target': 'ボス', 'status': 'arrived'}}}
    battle._boss_entry_seed(mem, 'アルテミス', 'ボス', 'A:1')
    see(mem, 'だいまおう', 486, ally=('アルテミス', 49))
    see(mem, 'だいまおう', 62, ally=('アルテミス', 49))
    assert mem['battle']['boss_fight']['enemy_hp'] == 62
    battle.observe_boss_monster(screen, mem, phase=classify(frame))
    assert not mem.get('battle')
    assert rows(mem) == [('battle_start', 'だいまおう', None, 486),
                         ('battle_result', 'だいまおう', 'win', 0)]
    closed = [r for r in mem['_records'] if r['decision'] == 'boss_battle_seed_closed']
    assert closed and '上限' not in closed[-1]['reason']
    assert _sorties(mem)['5-B1']['entry_closed_tick'] == 5
    assert mem['boss_no_start_stage'] == 'post_entry'


def test_a_measured_boss_fight_closed_on_the_map_marks_the_entry_for_fast_relaunch():
    mem = seeded()
    mem['tick'] = 1234
    mem['sorties'] = {'12-B1': {'general': 'ラクレット', 'target': 'ボス', 'status': 'arrived'}}
    see(mem, 'ボイルド', 793)
    battle._close_boss_entry_seed(mem, mem['battle'], 'map', 'test')
    assert _sorties(mem)['12-B1']['entry_closed_tick'] == 1234
    closed = [r for r in mem['_records'] if r['decision'] == 'boss_battle_seed_closed']
    assert closed[-1]['observed_metric']['fight_closed'] is True
    assert mem['boss_no_start_stage'] == 'post_entry_unmeasured'


def test_a_precombat_seed_closed_on_the_map_does_not_mark_the_entry():
    mem = seeded()
    mem['tick'] = 1234
    mem['sorties'] = {'12-B1': {'general': 'ラクレット', 'target': 'ボス', 'status': 'arrived'}}
    battle._close_boss_entry_seed(mem, mem['battle'], 'map', 'test')
    assert 'entry_closed_tick' not in _sorties(mem)['12-B1']
    closed = [r for r in mem['_records'] if r['decision'] == 'boss_battle_seed_closed']
    assert closed[-1]['observed_metric']['fight_closed'] is False
    assert mem['boss_no_start_stage'] == 'post_entry_unmeasured'


def test_a_live_boss_menu_resets_nonconsecutive_map_evidence():
    mem = seeded()
    mem['tick'] = 1234
    mem['sorties'] = {'12-B1': {'general': 'ラクレット', 'target': 'ボス', 'status': 'arrived'}}
    see(mem, 'ボイルド', 793)
    battle.battle_end(mem, 'map')
    assert mem['battle']['away'] == 1
    see(mem, 'ボイルド', 411)
    assert mem['battle']['away'] == 0
    battle.battle_end(mem, 'map')
    assert mem.get('battle')
    assert mem['battle']['away'] == 1
    assert 'entry_closed_tick' not in _sorties(mem)['12-B1']


def test_an_intermediate_final_boss_defeat_stage_keeps_the_seed_for_the_next_form():
    mem = seeded()
    mem['tick'] = 1234
    mem['sorties'] = {'12-B1': {'general': 'ラクレット', 'target': 'ボス', 'status': 'arrived'}}
    see(mem, 'スーモン', 28)
    battle.observe_boss_monster(Screen([], None, 'スーモン「ぐふぅ', kind='text'), mem)
    assert mem['battle']['boss_fight']['enemy'] == 'スーモン'
    assert 'entry_closed_tick' not in _sorties(mem)['12-B1']
    assert not [r for r in mem['_records'] if r['decision'] == 'battle_result']
    see(mem, 'サナギボイルド', 217)
    assert rows(mem) == [('battle_start', 'スーモン', None, 28),
                         ('battle_result', 'スーモン', 'win', 0),
                         ('battle_start', 'サナギボイルド', None, 217)]


def test_the_terminal_final_boss_defeat_stage_is_a_measured_win():
    """a0006-g1990 2026-12-31 05:28: サムソー's ボイルド fight closed on
    the concert stage with the boss at 15 HP. The last blow never draws 0,
    but the defeat stage is the final boss's win receipt."""
    mem = seeded()
    mem['tick'] = 1234
    mem['sorties'] = {'12-B1': {'general': 'ラクレット', 'target': 'ボス', 'status': 'arrived'}}
    see(mem, 'ボイルド', 15, ally=('ラクレット', 13))
    battle.observe_boss_monster(Screen([], None, '', kind='text'), mem, phase='concert')
    assert rows(mem) == [('battle_start', 'ボイルド', None, 15),
                         ('battle_result', 'ボイルド', 'win', 0)]
    assert _sorties(mem)['12-B1']['entry_closed_tick'] == 1234


def test_the_terminal_final_boss_defeat_stage_with_the_attacker_at_zero_is_a_loss():
    mem = seeded()
    mem['tick'] = 1234
    mem['sorties'] = {'12-B1': {'general': 'ラクレット', 'target': 'ボス', 'status': 'arrived'}}
    see(mem, 'ボイルド', 100, ally=('ラクレット', 13))
    see(mem, 'ボイルド', 15, ally=('ラクレット', 0))
    battle.observe_boss_monster(Screen([], None, '', kind='text'), mem, phase='concert')
    assert rows(mem) == [('battle_start', 'ボイルド', None, 100),
                         ('battle_result', 'ボイルド', 'loss', 15)]


STRUCK = ('g2025-eggmama-attack-line-red.png', 'g2025-eggmama-first-seen-red.png')


def saved(name):
    return read_png(Path(__file__).resolve().parents[1] / 'fixtures/hanjuku' / name)


def look(mem, name):
    frame = saved(name)
    phase = classify(frame)
    battle.observe_boss_monster(parse(frame, phase=phase), mem, phase=phase, struck_red=arena_struck_red(frame))


def struck(name=STRUCK[1]):
    """g2025 2027-01-01 13:33:05 and 13:47:22: エッグママ strikes our general down."""
    mem = seeded(chapter=11)
    mem['tick'] = 1234
    mem['sorties'] = {'11-B1': {'general': 'ラクレット', 'target': 'ボス', 'status': 'arrived'}}
    see(mem, 'エッグママ', 2145, ally=('ラクレット', 39))
    see(mem, 'エッグママ', 1945, ally=('ラクレット', 1))
    look(mem, name)
    return mem


@pytest.mark.parametrize('name', STRUCK)
def test_the_whole_arena_red_is_our_general_falling_not_the_boss(name):
    assert classify(saved(name)) == 'concert' and arena_struck_red(saved(name))
    mem = struck(name)
    assert rows(mem) == [('battle_start', 'エッグママ', None, 2145)]
    battle.battle_end(mem, 'map')
    battle.battle_end(mem, 'map')
    assert not mem.get('battle')
    assert rows(mem)[-1] == ('battle_result', 'エッグママ', 'loss', 1945)
    assert _sorties(mem)['11-B1']['entry_closed_tick'] == 1234
    assert mem['boss_no_start_stage'] == 'post_entry'


@pytest.mark.parametrize('closing', ['map', 'main_menu'])
def test_the_red_arena_of_the_last_castle_is_a_loss_as_well(closing):
    """g2025 2027-01-01 16:15:50-16:16:07: read as 'dialogue', closed under the field menu."""
    frame = saved('g2025-coomon-struck-red.png')
    assert classify(frame) == 'dialogue' and arena_struck_red(frame)
    mem = seeded()
    mem['tick'] = 1234
    mem['sorties'] = {'12-B1': {'general': 'ラクレット', 'target': 'ボス', 'status': 'arrived'}}
    see(mem, 'クーモン', 1600, ally=('ラクレット', 5))
    see(mem, 'クーモン', 1500, ally=('ラクレット', 1))
    _, state = decide(frame, {'policy': mem})
    mem = state['policy']
    assert mem['battle']['boss_fight']['struck_red'] is True
    battle._close_boss_entry_seed(mem, mem['battle'], closing, 'test')
    last = [r for r in mem['_records'] if r['decision'] == 'battle_result'][-1]
    assert (last['enemy'], last['outcome']) == ('クーモン', 'loss')
    assert mem['boss_no_start_stage'] == 'post_entry'
    # He is off the list: nobody looks for his camp once the march is overdue.
    sortie = _sorties(mem)['12-B1']
    assert sortie['fell'] is True
    sortie['status'] = 'overdue'
    assert map_flow.general_jump_candidate(mem) is None


def test_a_general_whose_boss_fight_ended_unread_is_still_looked_for():
    mem = seeded()
    mem['tick'] = 1234
    mem['sorties'] = {'12-B1': {'general': 'ラクレット', 'target': 'ボス', 'status': 'arrived'}}
    see(mem, 'クーモン', 1600, ally=('ラクレット', 27))
    battle._close_boss_entry_seed(mem, mem['battle'], 'map', 'test')
    sortie = _sorties(mem)['12-B1']
    assert 'fell' not in sortie
    sortie['status'] = 'overdue'
    assert map_flow.general_jump_candidate(mem) == ('12-B1', 'ラクレット')


def test_the_bot_hands_the_red_arena_to_the_boss_record(monkeypatch):
    state = {'policy': struck()}
    state['policy']['battle']['boss_fight'].pop('struck_red')
    _, state = decide(saved(STRUCK[1]), state)
    assert state['policy']['battle']['boss_fight']['struck_red'] is True


@pytest.mark.parametrize('name', ['g1874-ch5-boss-defeat-stage.png', 'g2025-queen-defeat-stage-4.png',
                                  'g1874-king-stage-last-page.png', 'g478-merchant.png'])
def test_a_stage_between_red_curtains_is_not_a_struck_arena(name):
    assert classify(saved(name)) == 'concert' and not arena_struck_red(saved(name))


def test_the_defeat_stage_still_wins_after_a_red_arena():
    mem = struck()
    battle.observe_boss_monster(Screen([], None, '', kind='text'), mem, phase='concert')
    assert rows(mem)[-1] == ('battle_result', 'エッグママ', 'win', 0)


def test_a_fight_that_goes_on_after_the_red_arena_forgets_it():
    mem = struck()
    see(mem, 'エッグママ', 40, ally=('ラクレット', 1))
    battle._close_boss_entry_seed(mem, mem['battle'], 'map', 'test')
    assert rows(mem)[-1] == ('battle_result', 'エッグママ', 'unclassified', 40)


def test_a_red_arena_closed_without_the_map_stays_undecided():
    mem = struck()
    battle._close_boss_entry_seed(mem, mem['battle'], 'text', 'test')
    assert rows(mem)[-1] == ('battle_result', 'エッグママ', 'unclassified', 1945)


def test_the_dated_month_stage_is_not_the_boss_defeat_stage():
    mem = seeded()
    see(mem, 'ボイルド', 15, ally=('ラクレット', 13))
    screen = Screen([], None, '3ねん10のつき12G「おまたせしました!', kind='text',
                    header={'chapter': None, 'year': 3, 'month': 10, 'gold': 12})
    battle.observe_boss_monster(screen, mem, phase='concert')
    assert mem.get('battle')
    assert rows(mem) == [('battle_start', 'ボイルド', None, 15)]


def test_a_terminal_final_boss_form_text_close_marks_the_entry():
    mem = seeded()
    mem['tick'] = 1234
    mem['sorties'] = {'12-B1': {'general': 'ラクレット', 'target': 'ボス', 'status': 'arrived'}}
    see(mem, 'ボイルド', 77)
    battle._close_boss_entry_seed(mem, mem['battle'], 'text', 'test')
    assert _sorties(mem)['12-B1']['entry_closed_tick'] == 1234


def test_an_unclassified_continuation_battle_end_marks_the_original_boss_entry():
    mem = {'chapter': 12, 'tick': 1234, '_records': [],
           'sorties': {'12-B1': {'general': 'ラクレット', 'target': 'ボス', 'status': 'arrived'}},
           'battle': {'ally': 'ラクレット', 'enemy': None, 'castle': 'ボス', 'side': 'attack',
                      'step': '12-B1', 'ally_hp': 9, 'enemy_hp': None,
                      'cards_used': [], 'cards_selected': [], 'cards_missing': [],
                      'cards_unclassified': [], 'card_consumption_complete': True}}
    battle.battle_end(mem, 'boss_attack_started')
    battle.battle_end(mem, 'boss_attack_started')
    assert _sorties(mem)['12-B1']['entry_closed_tick'] == 1234


def test_a_stale_intermediate_form_seed_still_closes_the_entry_after_the_text_bound():
    mem = seeded()
    mem['tick'] = 1234
    mem['sorties'] = {'12-B1': {'general': 'ラクレット', 'target': 'ボス', 'status': 'arrived'}}
    see(mem, 'スーモン', 28)
    mem['battle']['text_stale_n'] = battle.BATTLE_TEXT_STALE_MAX
    assert battle.close_stale_text_battle(mem, 'text') is True
    assert not mem.get('battle')
    assert _sorties(mem)['12-B1']['entry_closed_tick'] == 1234


def test_a_measured_boss_fight_closed_on_the_targeting_map_marks_the_entry():
    mem = seeded()
    mem['tick'] = 1234
    mem['sorties'] = {'12-B1': {'general': 'ラクレット', 'target': 'ボス', 'status': 'arrived'}}
    see(mem, 'ボイルド', 793)
    battle._close_boss_entry_seed(mem, mem['battle'], 'map_target', 'test')
    assert _sorties(mem)['12-B1']['entry_closed_tick'] == 1234


def test_a_continuation_battle_end_on_a_prompt_does_not_mark_the_entry():
    mem = {'chapter': 12, 'tick': 1234, '_records': [],
           'sorties': {'12-B1': {'general': 'ラクレット', 'target': 'ボス', 'status': 'arrived'}},
           'battle': {'ally': 'ラクレット', 'enemy': None, 'castle': 'ボス', 'side': 'attack',
                      'step': '12-B1', 'ally_hp': 9, 'enemy_hp': None,
                      'cards_used': [], 'cards_selected': [], 'cards_missing': [],
                      'cards_unclassified': [], 'card_consumption_complete': True}}
    battle.battle_end(mem, 'yes_no')
    battle.battle_end(mem, 'yes_no')
    assert 'entry_closed_tick' not in _sorties(mem)['12-B1']


def test_a_continuation_battle_end_marks_only_its_own_step_as_unmeasured():
    mem = {'chapter': 4, 'tick': 1234, '_records': [],
           'sorties': {'4-B1': {'general': 'ラクレット', 'target': '四季王城(南西)', 'status': 'arrived'},
                       '4-B4': {'general': 'ラクレット', 'target': '四季王城(北西)', 'status': 'arrived'}},
           'battle': {'ally': 'ラクレット', 'enemy': None, 'castle': '四季王城(南西)', 'side': 'attack',
                      'step': '4-B1', 'ally_hp': 9, 'enemy_hp': None,
                      'cards_used': [], 'cards_selected': [], 'cards_missing': [],
                      'cards_unclassified': [], 'card_consumption_complete': True}}
    battle.battle_end(mem, 'map')
    battle.battle_end(mem, 'map')
    assert _sorties(mem)['4-B1']['entry_closed_tick'] == 1234
    assert _sorties(mem)['4-B1']['entry_closed_fight'] is False
    assert mem['boss_no_start_stage'] == 'post_entry_unmeasured'
    assert 'entry_closed_tick' not in _sorties(mem)['4-B4']


def test_the_clear_reflection_names_the_last_boss(tmp_path):
    log = [{'decision': 'boss_battle_seeded', 'chapter': 12, 'ally': 'ラクレット', 'castle': 'ボス'},
           {'decision': 'battle_result', 'chapter': 12, 'outcome': 'win', 'side': 'defense',
            'ally': 'ピオーネ', 'enemy': 'ソーピニヨン'}]
    (tmp_path / 'hanjuku_decisions.jsonl').write_text(
        ''.join(json.dumps({'event': 'decision', **row}, ensure_ascii=False) + '\n' for row in log))
    (tmp_path / 'hanjuku_bot.json').write_text(json.dumps(
        {'policy': {'chapter': 12, 'final_boss_form': {'form': 'ボイルド', 'hp': 29}}}))
    text = commentary.clear_reflection_body(tmp_path)
    assert 'ラクレット将軍がボイルドを打ち破っています' in text


def _batoura_beats_coomon():
    """g2025 2027-01-01 16:45:16-16:45:27: the last blow, then the defeat stage."""
    frame = saved('g2025-coomon-defeat-stage.png')
    assert classify(frame) == 'concert' and not arena_struck_red(frame)
    mem = seeded()
    mem['tick'] = 1234
    mem['sorties'] = {'12-B1': {'general': 'ラクレット', 'target': 'ボス', 'status': 'arrived'}}
    see(mem, 'クーモン', 300, ally=('ラクレット', 55))
    see(mem, 'クーモン', 1, ally=('ラクレット', 1))
    _, state = decide(frame, {'policy': mem})
    return state['policy']


def test_a_form_that_fell_is_a_win_though_the_next_one_never_showed_its_menu():
    mem = _batoura_beats_coomon()
    assert mem['battle']['boss_fight']['enemy'] == 'クーモン'      # the entry goes on
    battle._close_boss_entry_seed(mem, mem['battle'], 'map_target', 'test')
    last = [r for r in mem['_records'] if r['decision'] == 'battle_result'][-1]
    assert (last['enemy'], last['outcome']) == ('クーモン', 'win')
    sortie = _sorties(mem)['12-B1']
    assert sortie['entry_closed_tick'] == mem['tick'] and 'fell' not in sortie


def test_the_next_form_striking_him_down_keeps_the_win_and_the_fall():
    mem = _batoura_beats_coomon()
    battle.observe_boss_monster(Screen([], None, '', kind='unknown'), mem, struck_red=True)
    battle._close_boss_entry_seed(mem, mem['battle'], 'map', 'test')
    last = [r for r in mem['_records'] if r['decision'] == 'battle_result'][-1]
    assert (last['enemy'], last['outcome']) == ('クーモン', 'win')
    assert _sorties(mem)['12-B1']['fell'] is True


def test_the_same_form_back_on_the_menu_had_not_fallen():
    mem = _batoura_beats_coomon()
    see(mem, 'クーモン', 1, ally=('ラクレット', 1))
    battle._close_boss_entry_seed(mem, mem['battle'], 'map', 'test')
    last = [r for r in mem['_records'] if r['decision'] == 'battle_result'][-1]
    assert last['outcome'] == 'unclassified'


@pytest.mark.parametrize('name', ['g2025-soumon-cape-call.png', 'g2025-soumon-cape-swallowed.png'])
def test_the_cape_of_soumon_ends_the_general_without_a_red_arena(name):
    """g2025 2027-01-01 16:51:41-16:51:54: マンゴスチン, HP 85 on his last menu."""
    frame = saved(name)
    assert not arena_struck_red(frame)
    mem = seeded()
    mem['tick'] = 1234
    mem['sorties'] = {'12-B1': {'general': 'ラクレット', 'target': 'ボス', 'status': 'arrived'}}
    see(mem, 'スーモン', 1210, ally=('ラクレット', 85))
    _, state = decide(frame, {'policy': mem})
    mem = state['policy']
    battle._close_boss_entry_seed(mem, mem['battle'], 'map', 'test')
    last = [r for r in mem['_records'] if r['decision'] == 'battle_result'][-1]
    assert (last['enemy'], last['outcome']) == ('スーモン', 'loss')
    assert _sorties(mem)['12-B1']['fell'] is True


def test_the_cape_after_coomon_fell_keeps_the_win():
    mem = _batoura_beats_coomon()
    _, state = decide(saved('g2025-soumon-cape-call.png'), {'policy': mem})
    mem = state['policy']
    battle._close_boss_entry_seed(mem, mem['battle'], 'map_target', 'test')
    last = [r for r in mem['_records'] if r['decision'] == 'battle_result'][-1]
    assert (last['enemy'], last['outcome']) == ('クーモン', 'win')
    assert _sorties(mem)['12-B1']['fell'] is True


def test_a_later_stage_page_does_not_clear_the_next_forms_blow():
    mem = _batoura_beats_coomon()
    _, state = decide(saved('g2025-soumon-cape-call.png'), {'policy': mem})
    mem = state['policy']
    battle.observe_boss_monster(Screen([], None, '「……', kind='text'), mem, phase='concert')
    battle._close_boss_entry_seed(mem, mem['battle'], 'map', 'test')
    assert _sorties(mem)['12-B1']['fell'] is True


def test_the_cape_line_is_never_the_defeat_stage():
    mem = seeded()
    mem['sorties'] = {'12-B1': {'general': 'ラクレット', 'target': 'ボス', 'status': 'arrived'}}
    see(mem, 'スーモン', 1210, ally=('ラクレット', 85))
    line = Screen([], None, 'きたれよ わが げんわくの くうかんへ!', kind='text')
    battle.observe_boss_monster(line, mem, phase='concert')
    battle._close_boss_entry_seed(mem, mem['battle'], 'map', 'test')
    assert [r for r in mem['_records'] if r['decision'] == 'battle_result'][-1]['outcome'] == 'loss'


def test_boiled_striking_down_a_general_is_not_a_win_over_him():
    """g2025 2027-01-01 17:01:46-17:01:55: アクアビット HP 9, ボイルド HP 1999."""
    frame = saved('g2025-boiled-struck-red.png')
    assert classify(frame) == 'concert' and arena_struck_red(frame)
    mem = seeded()
    mem['tick'] = 1234
    mem['sorties'] = {'12-B1': {'general': 'ラクレット', 'target': 'ボス', 'status': 'arrived'}}
    see(mem, 'ボイルド', 1999, ally=('ラクレット', 9))
    _, state = decide(frame, {'policy': mem})
    mem = state['policy']
    assert mem['battle']['boss_fight']['struck_red'] is True
    assert not [r for r in state.get('_records') or () if r['decision'] == 'battle_result']
    battle._close_boss_entry_seed(mem, mem['battle'], 'map', 'test')
    last = [r for r in mem['_records'] if r['decision'] == 'battle_result'][-1]
    assert (last['enemy'], last['outcome']) == ('ボイルド', 'loss')


@pytest.mark.parametrize('name', ['g684-artemis-dark-elf.png', 'g719-unicorn-5268.png',
                                  'g2025-opening-eyecatch-red.png', 'g700-fake-hero-defeated-cue.png'])
def test_a_red_carpet_or_eyecatch_is_not_a_struck_arena(name):
    assert not arena_struck_red(saved(name))
