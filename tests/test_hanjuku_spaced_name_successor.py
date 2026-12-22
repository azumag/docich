"""g1639 2026-12-15 11:40: キッシュ lost without his egg or cards (chapter 12).

Production (bot v1987): キッシュ (HP 26) beat ファンゴル's first defender
ハバティー with his egg. The second defender's panel read ラ ターシュ as 'ラ':
the space in the name split it, so the attack-defender successor (#3028) found
no roster name. The finished-record fallback (#3009) then booked
captured:ファンゴル, credited the carried cards back to stock, and still
waited for two more matching readings before opening the new fight. Soldiers
flying over the panel read the name as 'ターシ' / 'ラ' / 'ターシュ', each a
"different battle", and the bot sent nothing while キッシュ fell 26 -> 16 ->
6 -> 0. At 11:43 the false capture made レモン's attack on the same castle a
"defense"; after he beat ラ ターシュ, the third defender カイン came out with
レモン's name read as 'モン' under a sprite, and he lost with his cards unused.

The frames are the production decision snapshots. The battle records are
reconstructed from the measured panels (g1639-ch12-habatii-zero.png reads
ハバティー 0 / キッシュ 26). レモン's record is reconstructed as an attack:
after the false capture, production had booked that fight as side=defense.
The replays are open loop: the frames never saw the inputs chosen here.
"""
from pathlib import Path

import pytest

from docich import hanjuku_policy as policy
from docich.hanjuku.orchestrator import decide
from docich.hanjuku.os_layer.phase import classify
from docich.hanjuku.os_layer.pixels import read_png
from docich.hanjuku.os_layer.screen import Battle, Screen, panel_name_reads_as, parse

FIXTURES = Path(__file__).resolve().parents[1] / 'tests' / 'fixtures' / 'hanjuku'
ZERO = FIXTURES / 'g1639-ch12-habatii-zero.png'
PANEL = FIXTURES / 'g1639-ch12-latarsh-panel.png'
COVERED = [FIXTURES / f'g1639-ch12-latarsh-covered-{n}.png' for n in (1, 2, 3)]
EGG_ROWS = FIXTURES / 'g1639-ch12-latarsh-egg-rows.png'
KAIN = FIXTURES / 'g1639-ch12-kain-lemon-covered.png'
CASTLE = 'ファンゴル'
IDENTITY = {'game': 'hanjuku-hero', 'generation': 900,
            'runtime_id': 'g900-synthetic', 'lease_id': 'test-spaced-name-successor'}


def screen(path):
    frame = read_png(path)
    return parse(frame, phase=classify(frame))


def attack_state(enemy, ally, ally_hp, start_enemy_hp):
    """A finished attack on ファンゴル: the defender at 0, the attacker standing."""
    battle = {'enemy': enemy, 'ally': ally, 'enemy_hp': 0, 'ally_hp': ally_hp,
              'start_enemy_hp': start_enemy_hp, 'start_ally_hp': ally_hp,
              'side': 'attack', 'castle': CASTLE, 'step': None, 'cards_used': [],
              'planned_cards': ['ファバード', 'ノリウツール']}
    plan = {'attack': {'general': ally, 'side': 'attack', 'castle': CASTLE, 'step': None}}
    return {'policy': {'chapter': 12, 'tick': 100, 'battle': battle, 'plan': plan,
                       '_run_identity': IDENTITY}}


def step(state, path):
    actions, state = decide(read_png(path), state, run_identity=IDENTITY)
    return state, actions, state.get('_records') or []


def decisions(records, name):
    return [r for r in records if r['decision'] == name]


def buttons(actions):
    return [action.get('buttons') for action in actions]


def test_the_beaten_first_defender_panel_matches_the_reconstructed_record():
    battle = screen(ZERO).battle
    assert (battle.enemy, battle.enemy_hp, battle.ally, battle.ally_hp) == (
        'ハバティー', 0, 'キッシュ', 26)


def test_the_spaced_defender_name_reads_as_the_roster_spelling():
    battle = screen(PANEL).battle
    assert (battle.enemy, battle.enemy_hp, battle.ally, battle.ally_hp) == (
        'ラ ターシュ', 69, 'キッシュ', 26)
    assert not battle.enemy_occluded and not battle.ally_occluded


def test_summon_egg_rows_read_the_spaced_name():
    # v1987 read this row as 'ラターシュ', which matched no roster entry.
    rows = [(row.name, row.hp, row.side) for row in screen(EGG_ROWS).egg_rows]
    assert ('ラ ターシュ', 69, 'enemy') in rows


@pytest.mark.parametrize('path,fragment,ally_hp', [
    (COVERED[0], 'ターシ', 26), (COVERED[1], 'ラ', 16), (COVERED[2], 'ターシュ', 6)])
def test_covered_fragments_are_flagged_and_fit_only_the_open_name(path, fragment, ally_hp):
    battle = screen(path).battle
    assert (battle.enemy, battle.ally, battle.ally_hp) == (fragment, 'キッシュ', ally_hp)
    assert battle.enemy_occluded and not battle.ally_occluded
    assert panel_name_reads_as(battle.enemy_field, 'ラ ターシュ', 'enemy')
    assert not panel_name_reads_as(battle.enemy_field, 'ハバティー', 'enemy')
    assert not panel_name_reads_as(battle.enemy_field, 'カイン', 'enemy')


def test_a_covered_ally_name_fits_only_the_open_ally():
    battle = screen(KAIN).battle
    assert (battle.enemy, battle.enemy_hp, battle.ally, battle.ally_hp) == ('カイン', 74, 'モン', 27)
    assert battle.ally_occluded and not battle.enemy_occluded
    assert panel_name_reads_as(battle.ally_field, 'レモン', 'ally')
    assert not panel_name_reads_as(battle.ally_field, 'キッシュ', 'ally')


def test_a_spaced_name_requires_the_blank_cell_to_match():
    field = ((24, 'ラ'), (40, 'タ'), (48, 'ー'), (56, 'シ'), (64, 'ュ'))
    assert panel_name_reads_as(field, 'ラ ターシュ', 'enemy')
    assert not panel_name_reads_as(field, 'ラターシュ', 'enemy')
    assert not panel_name_reads_as(field, 'ラ  ターシュ', 'enemy')
    assert not panel_name_reads_as((*field, (32, 'X')), 'ラ ターシュ', 'enemy')
    assert not panel_name_reads_as((*field, (32, '\ufffd')), 'ラ ターシュ', 'enemy')
    assert panel_name_reads_as((*field, (72, '\ufffd')), 'ラ ターシュ', 'enemy')


def test_a_faded_voicing_mark_matches_but_a_gained_mark_does_not():
    faded = tuple((24 + 8 * i, ch) for i, ch in enumerate('カルバンゾー'))
    assert panel_name_reads_as(faded, 'ガルバンゾー', 'enemy')
    gained = tuple((24 + 8 * i, ch) for i, ch in enumerate('ガイン'))
    assert not panel_name_reads_as(gained, 'カイン', 'enemy')
    assert not panel_name_reads_as(((24, 'ハ'), (32, 'ハ')), 'ババ', 'enemy')


def test_the_attack_plan_general_can_resolve_a_faded_voicing_mark():
    ally_field = tuple((152 + 8 * i, ch) for i, ch in enumerate('カルバンゾー'))
    observed = Screen([], None, '', kind='battle',
                      battle=Battle('カイン', 74, 'カルバンゾー', 27, ally_field=ally_field))
    mem = {'chapter': 12, 'tick': 100,
           'plan': {'attack': {'general': 'ガルバンゾー', 'side': 'attack', 'castle': CASTLE}}}
    assert policy.battle_step(observed, mem) == [policy.pad('b')]
    assert mem['battle_seen'] == ['カイン', 'ガルバンゾー'] and 'battle' not in mem
    [readthrough] = decisions(mem.get('_records') or [], 'battle_occlusion_readthrough')
    assert (readthrough['side'], readthrough['fragment'], readthrough['adopted_name'],
            readthrough['match_source']) == ('ally', 'カルバンゾー', 'ガルバンゾー', 'attack_plan')
    assert readthrough['observed_metric']['evidence'] == 'voiced_mark_fade'
    policy.battle_step(observed, mem)
    assert (mem['battle']['enemy'], mem['battle']['ally']) == ('カイン', 'ガルバンゾー')


def test_the_attack_plan_general_can_resolve_a_first_covered_ally_name():
    mem = {'chapter': 12, 'tick': 100,
           'plan': {'attack': {'general': 'レモン', 'side': 'attack', 'castle': CASTLE}}}
    assert policy.battle_step(screen(KAIN), mem) == [policy.pad('b')]
    assert mem['battle_seen'] == ['カイン', 'レモン'] and 'battle' not in mem
    [readthrough] = decisions(mem.get('_records') or [], 'battle_occlusion_readthrough')
    assert (readthrough['side'], readthrough['fragment'], readthrough['adopted_name'],
            readthrough['match_source']) == ('ally', 'モン', 'レモン', 'attack_plan')
    policy.battle_step(screen(KAIN), mem)
    assert (mem['battle']['enemy'], mem['battle']['ally']) == ('カイン', 'レモン')
    assert len(decisions(mem.get('_records') or [], 'battle_occlusion_readthrough')) == 1


def test_the_defense_garrison_can_resolve_a_first_covered_ally_name():
    mem = {'chapter': 12, 'tick': 100,
           'plan': {'attack': {'general': None, 'side': 'defense', 'castle': CASTLE}},
           'world': {'garrison': {CASTLE: ['グレイ', 'レモン']}}}
    assert policy.battle_step(screen(KAIN), mem) == [policy.pad('b')]
    assert mem['battle_seen'] == ['カイン', 'レモン'] and 'battle' not in mem
    [readthrough] = decisions(mem.get('_records') or [], 'battle_occlusion_readthrough')
    assert (readthrough['side'], readthrough['fragment'], readthrough['adopted_name'],
            readthrough['match_source']) == ('ally', 'モン', 'レモン', 'garrison')


def test_the_attack_garrison_can_resolve_a_first_covered_enemy_name():
    # ラ ターシュ's sprite-covered panel is exactly the g1639 shape: attacking
    # ファンゴル, the defender name hidden behind flying soldiers. The target
    # castle's garrison is the battle-context roster for the enemy side.
    mem = {'chapter': 12, 'tick': 100,
           'plan': {'attack': {'general': 'キッシュ', 'side': 'attack', 'castle': CASTLE}},
           'world': {'garrison': {CASTLE: ['ハバティー', 'ラ ターシュ']}}}
    assert policy.battle_step(screen(COVERED[0]), mem) == [policy.pad('b')]
    assert mem['battle_seen'] is not None and mem['battle_seen'][0] == 'ラ ターシュ'
    assert 'battle' not in mem
    [readthrough] = decisions(mem.get('_records') or [], 'battle_occlusion_readthrough')
    assert (readthrough['side'], readthrough['adopted_name'],
            readthrough['match_source']) == ('enemy', 'ラ ターシュ', 'garrison')


def test_the_attack_garrison_does_not_resolve_a_covered_enemy_name_outside_the_roster():
    mem = {'chapter': 12, 'tick': 100,
           'plan': {'attack': {'general': 'キッシュ', 'side': 'attack', 'castle': CASTLE}},
           'world': {'garrison': {CASTLE: ['ハバティー', 'カイン']}}}
    assert policy.battle_step(screen(COVERED[0]), mem) == []
    assert mem['battle_seen'] is None and 'battle' not in mem
    assert decisions(mem.get('_records') or [], 'battle_occlusion_readthrough') == []


def test_ambiguous_context_candidates_stay_unresolved():
    mem = {'chapter': 12, 'tick': 100,
           'plan': {'attack': {'general': None, 'side': 'defense', 'castle': CASTLE}},
           'world': {'garrison': {CASTLE: ['レモン', 'ギモン']}}}
    assert policy.battle_step(screen(KAIN), mem) == []
    assert mem['battle_seen'] is None and 'battle' not in mem
    assert decisions(mem.get('_records') or [], 'battle_occlusion_readthrough') == []


def kishuu_handoff():
    state = attack_state('ハバティー', 'キッシュ', 26, start_enemy_hp=54)
    state, actions, records = step(state, PANEL)
    assert actions == [] and not decisions(records, 'battle_result')
    return step(state, PANEL)


def test_the_next_defender_continues_the_attack_on_the_closing_frame():
    state, actions, records = kishuu_handoff()
    [result] = decisions(records, 'battle_result')
    assert (result['enemy'], result['outcome'], result['resulting_event']) == (
        'ハバティー', 'win', f'attack_continues:{CASTLE}')
    [handoff] = decisions(records, 'attack_defender_successor')
    assert (handoff['previous_enemy'], handoff['enemy']) == ('ハバティー', 'ラ ターシュ')
    [start] = decisions(records, 'battle_start')
    assert (start['enemy'], start['ally']) == ('ラ ターシュ', 'キッシュ')
    cur = state['policy']['battle']
    assert (cur['enemy'], cur['side'], cur['castle']) == ('ラ ターシュ', 'attack', CASTLE)
    assert CASTLE not in (state['policy'].get('captured') or [])
    # The same frame opens the command menu (egg / cards / retreat); v1987
    # sent nothing here and キッシュ fought the whole battle in melee.
    assert buttons(actions) == [['b']]


def test_covered_panels_stay_on_the_open_fight():
    state, _, _ = kishuu_handoff()
    for index, (path, ally_hp) in enumerate(zip(COVERED, (26, 16, 6))):
        state, actions, records = step(state, path)
        cur = state['policy']['battle']
        assert (cur['enemy'], cur['ally'], cur['ally_hp']) == ('ラ ターシュ', 'キッシュ', ally_hp)
        assert not decisions(records, 'battle_start') and not decisions(records, 'battle_result')
        readthroughs = decisions(records, 'battle_occlusion_readthrough')
        if index == 0:
            [readthrough] = readthroughs
            assert (readthrough['side'], readthrough['fragment'], readthrough['adopted_name'],
                    readthrough['match_source']) == ('enemy', 'ターシ', 'ラ ターシュ', 'record')
        else:
            assert readthroughs == []  # at most one observability row per battle
        assert actions  # v1987 sent nothing on these frames


def test_a_covered_attacker_name_still_hands_off_to_the_third_defender():
    # Real frames, reconstructed record (see the module docstring).
    state = attack_state('ラ ターシュ', 'レモン', 27, start_enemy_hp=69)
    state, actions, records = step(state, KAIN)
    assert actions == [] and not decisions(records, 'battle_result')
    state, actions, records = step(state, KAIN)
    [result] = decisions(records, 'battle_result')
    assert (result['enemy'], result['resulting_event']) == (
        'ラ ターシュ', f'attack_continues:{CASTLE}')
    [start] = decisions(records, 'battle_start')
    assert (start['enemy'], start['ally']) == ('カイン', 'レモン')
    assert CASTLE not in (state['policy'].get('captured') or [])
    assert buttons(actions) == [['b']]


def test_a_covered_name_that_fits_nothing_opens_no_fight():
    # Two identical 'モン' readings must not bind a fight to a general who
    # does not exist.
    state = {'policy': {'chapter': 12, 'tick': 100, '_run_identity': IDENTITY}}
    for _ in range(3):
        state, actions, records = step(state, KAIN)
        assert actions == [] and not decisions(records, 'battle_start')
        assert 'battle' not in state['policy']


def test_a_covered_name_does_not_close_another_generals_finished_fight():
    state = attack_state('ハバティー', 'キッシュ', 26, start_enemy_hp=54)
    for _ in range(3):
        state, _, records = step(state, KAIN)
        assert not decisions(records, 'battle_result') and not decisions(records, 'battle_start')
    cur = state['policy']['battle']
    assert (cur['enemy'], cur['ally'], cur['enemy_hp']) == ('ハバティー', 'キッシュ', 0)


def test_a_covered_name_confirms_the_pending_opening_instead_of_restarting_it():
    mem = {'chapter': 12, 'tick': 100}
    clean = Screen([], None, '', kind='battle', battle=Battle('カイン', 74, 'レモン', 27))
    assert policy.battle_step(clean, mem) == [policy.pad('b')]
    assert mem['battle_seen'] == ['カイン', 'レモン'] and 'battle' not in mem
    policy.battle_step(screen(KAIN), mem)
    assert (mem['battle']['enemy'], mem['battle']['ally']) == ('カイン', 'レモン')
    readthroughs = decisions(mem.get('_records') or [], 'battle_occlusion_readthrough')
    [readthrough] = readthroughs
    assert (readthrough['side'], readthrough['fragment'], readthrough['adopted_name'],
            readthrough['match_source']) == ('ally', 'モン', 'レモン', 'pending')
    policy.battle_step(screen(KAIN), mem)
    assert len(decisions(mem.get('_records') or [], 'battle_occlusion_readthrough')) == 1


def test_a_covered_name_that_fits_no_pending_reading_restarts_the_gate():
    mem = {'chapter': 12, 'tick': 100}
    clean = Screen([], None, '', kind='battle', battle=Battle('カイン', 74, 'キッシュ', 27))
    policy.battle_step(clean, mem)
    assert policy.battle_step(screen(KAIN), mem) == []
    assert mem['battle_seen'] is None and 'battle' not in mem
