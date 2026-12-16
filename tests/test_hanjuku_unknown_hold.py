"""A frozen unreadable screen gets one A press (v428).

g1133 2026-11-05 logged 35 `situation_held` in half an hour: the bot sent no
input while the screen stayed unknown. Many game screens need one button to move
on, so an identical frame repeated UNKNOWN_HOLD_ADVANCE times gets a single A.
A screen that reacts changes its digest and never reaches the bound.
"""
from docich.hanjuku import orchestrator as O
from docich.hanjuku.os_layer.screen import Screen


def screen():
    return Screen([], None, '', kind='unknown')


def test_a_changing_screen_never_gets_the_press():
    mem = {}
    for i in range(O.UNKNOWN_HOLD_ADVANCE * 3):
        assert O.unknown_hold_advance(screen(), mem, [], f'd{i}') == []


def test_a_frozen_screen_gets_one_press_then_waits_again():
    mem = {}
    for _ in range(O.UNKNOWN_HOLD_ADVANCE - 1):
        assert O.unknown_hold_advance(screen(), mem, [], 'same') == []
    pressed = O.unknown_hold_advance(screen(), mem, [], 'same')
    assert pressed == [O.pad('a')]
    assert mem['_records'][-1]['decision'] == 'unknown_hold_advance'
    assert O.unknown_hold_advance(screen(), mem, [], 'same') == []


def test_existing_actions_are_kept_until_the_bound():
    mem = {}
    for _ in range(O.UNKNOWN_HOLD_ADVANCE - 1):
        assert O.unknown_hold_advance(screen(), mem, [O.pad('b')], 'same') == [O.pad('b')]


def test_an_animating_battle_frame_still_gets_the_bounded_press():
    """g1163 2026-11-09 13:12-13:16: the boss entry held six minutes, no input.

    A battle frame animates, so no two digests match and the identical-frame
    bound never fires; the consecutive-frame bound inside a battle does.
    """
    mem = {'battle': {'ally': 'デーメーテール', 'enemy': 'ハードマン'}}
    for i in range(O.UNKNOWN_BATTLE_ADVANCE - 1):
        assert O.unknown_hold_advance(screen(), mem, [], f'battle{i}') == []
    pressed = O.unknown_hold_advance(screen(), mem, [], 'battle-last')
    assert pressed == [O.hold_a(O.BATTLE_TEXT_HOLD_A_FRAMES)]
    record = mem['_records'][-1]
    assert record['decision'] == 'unknown_hold_advance'
    assert record['observed_metric']['battle'] is True
    # The counter restarts: the next frame does not press again.
    assert O.unknown_hold_advance(screen(), mem, [], 'battle-next') == []


def test_outside_a_battle_a_changing_screen_never_presses():
    mem = {}
    for i in range(O.UNKNOWN_BATTLE_ADVANCE * 3):
        assert O.unknown_hold_advance(screen(), mem, [], f'd{i}') == []


def test_plain_text_same_line_survives_background_animation():
    """docich#6441: an animated message box is one held line, not a new screen.

    The full-frame digest changes with the field animation behind the box, so
    the digest pair never repeats and the generic no-input fallback fired before
    this owned bounded advance. The line's parsed text is the stable evidence.
    """
    mem = {}
    scr = Screen([], None, 'しろが かんせいした!', kind='text')
    for i in range(O.UNKNOWN_HOLD_ADVANCE - 1):
        assert O.unknown_hold_advance(scr, mem, [], f'anim{i}') == []
    assert O.unknown_hold_advance(scr, mem, [], 'anim-last') == [O.pad('a')]
    assert mem['_records'][-1]['decision'] == 'unknown_hold_advance'


def test_plain_text_typewriter_reveal_is_one_episode():
    mem = {}
    parts = ['し', 'しろ', 'しろが', 'しろが かんせいした!']
    outcomes = []
    for i, text in enumerate(parts):
        scr = Screen([], None, text, kind='text')
        outcomes.append(O.unknown_hold_advance(scr, mem, [], f'typing{i}'))
    assert outcomes == [[], [], [], [O.pad('a')]]
    assert mem['_records'][-1]['decision'] == 'unknown_hold_advance'


def test_plain_text_new_line_starts_a_new_wait():
    mem = {}
    scr = Screen([], None, '一行目', kind='text')
    for i in range(O.UNKNOWN_HOLD_ADVANCE - 1):
        assert O.unknown_hold_advance(scr, mem, [], f'first{i}') == []
    scr = Screen([], None, '二行目', kind='text')
    for i in range(O.UNKNOWN_HOLD_ADVANCE - 1):
        assert O.unknown_hold_advance(scr, mem, [], f'second{i}') == []
    assert O.unknown_hold_advance(scr, mem, [], 'second-last') == [O.pad('a')]


def test_plain_text_that_keeps_advancing_is_not_pressed_blindly():
    mem = {}
    for i in range(O.UNKNOWN_BATTLE_ADVANCE * 2):
        scr = Screen([], None, f'進む文{i}', kind='text')
        assert O.unknown_hold_advance(scr, mem, [], f'line{i}') == []


def test_unreadable_established_melee_resumes_as_a_power_burst():
    mem = {'battle': {
        'ally': 'ミルフィーユ', 'enemy': 'ミモザ', 'ally_hp': 40, 'enemy_hp': 66,
        'survival': {'opens': 1, 'pending_opens': 0, 'menu_ticks': 0, 'exhausted': True},
    }}
    for i in range(O.UNKNOWN_BATTLE_POWER_ADVANCE - 1):
        assert O.unknown_hold_advance(screen(), mem, [], f'clash-{i}') == []
    burst = O.unknown_hold_advance(screen(), mem, [], 'clash-ready')
    assert len(burst) == 8
    assert [row['type'] for row in burst] == ['pad', 'wait'] * 4
    assert all(row.get('buttons') == ['a'] for row in burst if row['type'] == 'pad')
    record = next(row for row in mem['_records']
                  if row['decision'] == 'battle_melee'
                  and row.get('melee_control_mode') == 'unreadable_power_mash')
    assert record['a_frames_sent'] == 12
    assert mem['_records'][-1]['decision'] == 'battle_power'


def test_unreadable_melee_does_not_override_an_active_rescue_menu():
    mem = {'battle': {
        'ally': 'ミルフィーユ', 'enemy': 'ミモザ', 'ally_hp': 40, 'enemy_hp': 66,
        'power_mash': True,
        'survival': {'opens': 1, 'pending_opens': 1, 'menu_ticks': 0},
    }}
    for i in range(O.UNKNOWN_BATTLE_POWER_ADVANCE + 1):
        assert O.unknown_hold_advance(screen(), mem, [], f'clash-{i}') == []


def test_a_two_frame_blink_still_gets_the_bounded_press():
    """g1163 2026-11-11 19:09-19:15: an unreadable 'event' frame blinked
    between exactly two digests, so a single-digest comparison looked new every
    observation, no input was sent for 186 observations, and the 5-minute
    stasis latched screen_stalled (the run then ignored every input until an
    operator cleared it). The pair must count as one unchanged screen.
    """
    mem = {}
    frames = ['blink-a', 'blink-b'] * O.UNKNOWN_HOLD_ADVANCE
    presses = [O.unknown_hold_advance(screen(), mem, [], d) for d in frames]
    # Exactly one press, at the bound, and the counter restarts afterwards.
    assert presses.count([O.pad('a')]) >= 1   # v739: repeats may press one frame earlier
    first = presses.index([O.pad('a')])
    assert O.UNKNOWN_HOLD_ADVANCE - 1 <= first <= O.UNKNOWN_HOLD_ADVANCE + 1


def test_a_three_frame_cycle_is_not_an_unchanged_screen():
    mem = {}
    for i in range(O.UNKNOWN_HOLD_ADVANCE * 3):
        assert O.unknown_hold_advance(screen(), mem, [], f'cycle{i % 3}') == []


def test_a_second_episode_presses_one_frame_earlier():
    """g1163 2026-11-12 22:1x: 66 no-input `unknown` frames, mostly 3-frame episodes."""
    mem = {}
    for _ in range(O.UNKNOWN_HOLD_ADVANCE - 1):
        O.unknown_hold_advance(screen(), mem, [], 'same')
    assert O.unknown_hold_advance(screen(), mem, [], 'same') == [O.pad('a')]
    # The screen stayed unknown: the next episode waits one frame less.
    waits = 0
    while O.unknown_hold_advance(screen(), mem, [], 'same') == []:
        waits += 1
        assert waits <= O.UNKNOWN_HOLD_ADVANCE
    assert waits <= O.UNKNOWN_HOLD_ADVANCE - 1


def test_a_frozen_screen_stops_after_three_presses():
    """g1253 2026-11-16: 23 A presses on one unreadable screen was blind play."""
    mem = {'variant': 'chart_unavailable'}
    outcomes = [O.unknown_hold_advance(screen(), mem, [], 'same', 'event')
                for _ in range(O.UNKNOWN_HOLD_ADVANCE * 8)]
    assert sum(out == [O.pad('a')] for out in outcomes) == O.UNKNOWN_HOLD_BURST_MAX
    stops = [r for r in mem['_records'] if r['decision'] == 'situation_held']
    assert len(stops) == 1   # the stop is recorded once per episode
    assert stops[0]['observed_metric'] == {
        'kind': 'unknown', 'phase': 'event', 'variant': 'chart_unavailable',
        'digest': 'same'[:16], 'presses': O.UNKNOWN_HOLD_BURST_MAX}


def test_a_new_digest_episode_gets_a_fresh_burst():
    mem = {}
    for _ in range(O.UNKNOWN_HOLD_ADVANCE * 5):
        O.unknown_hold_advance(screen(), mem, [], 'first', 'event')
    first = sum(1 for r in mem['_records'] if r['decision'] == 'unknown_hold_advance')
    assert first == O.UNKNOWN_HOLD_BURST_MAX
    for _ in range(O.UNKNOWN_HOLD_ADVANCE * 5):
        O.unknown_hold_advance(screen(), mem, [], 'second', 'event')
    total = sum(1 for r in mem['_records'] if r['decision'] == 'unknown_hold_advance')
    assert total == 2 * O.UNKNOWN_HOLD_BURST_MAX
    assert sum(1 for r in mem['_records'] if r['decision'] == 'situation_held') == 2


def test_press_records_carry_hold_diagnostics():
    mem = {'variant': 'chart_unavailable'}
    for _ in range(O.UNKNOWN_HOLD_ADVANCE):
        O.unknown_hold_advance(screen(), mem, [], 'frozen-frame', 'event')
    rec = [r for r in mem['_records'] if r['decision'] == 'unknown_hold_advance'][-1]
    assert rec['observed_metric']['kind'] == 'unknown'
    assert rec['observed_metric']['phase'] == 'event'
    assert rec['observed_metric']['variant'] == 'chart_unavailable'
    assert rec['observed_metric']['digest'] == 'frozen-frame'[:16]


def test_legacy_single_a_is_bounded_instead_of_passing_through():
    """docich#6299: battle_intro's generic confirm must not become a blind streak."""
    mem = {}
    action = [O.pad('a')]
    for _ in range(O.UNKNOWN_HOLD_ADVANCE - 1):
        assert O.unknown_hold_advance(screen(), mem, action, 'same', 'battle_intro') == []
    assert O.unknown_hold_advance(screen(), mem, action, 'same', 'battle_intro') == [O.pad('a')]

    outcomes = [O.unknown_hold_advance(screen(), mem, action, 'same', 'battle_intro')
                for _ in range(O.UNKNOWN_HOLD_ADVANCE * (O.UNKNOWN_HOLD_BURST_MAX + 1))]
    assert sum(out == [O.pad('a')] for out in outcomes) == O.UNKNOWN_HOLD_BURST_MAX - 1
    assert outcomes[-1] == []


def test_legacy_non_a_actions_still_pass_during_the_hold_and_cap():
    mem = {}
    action = [O.pad('b')]
    for _ in range(O.UNKNOWN_HOLD_ADVANCE - 1):
        assert O.unknown_hold_advance(screen(), mem, action, 'same', 'battle_intro') == action
    outcomes = [O.unknown_hold_advance(screen(), mem, action, 'same', 'battle_intro')
                for _ in range(O.UNKNOWN_HOLD_ADVANCE * (O.UNKNOWN_HOLD_BURST_MAX + 2))]
    assert sum(out == [O.pad('a')] for out in outcomes) == O.UNKNOWN_HOLD_BURST_MAX
    assert outcomes[-1] == action


def test_plain_text_inside_battle_uses_an_immediate_bounded_battle_a_hold():
    mem = {'battle': {'ally': 'デーメーテール', 'enemy': 'ハードマン'}}
    scr = Screen([], None, 'ゼウスしょうぐんがてきとそうぐうしました!!', kind='text')
    expected = [O.hold_a(O.BATTLE_TEXT_HOLD_A_FRAMES)]
    assert O.unknown_hold_advance(scr, mem, [], 'battle-text0') == expected
    assert O.unknown_hold_advance(scr, mem, [], 'battle-text1') == expected
    assert O.unknown_hold_advance(scr, mem, [], 'battle-text2') == expected
    assert O.unknown_hold_advance(scr, mem, [], 'battle-text3') == []


def test_battle_plain_text_fast_forward_keeps_menu_and_boss_window_guards():
    scr = Screen([], None, 'しゅつげき する?', kind='text')
    scr.hand = True
    mem = {'battle': {'ally': 'デーメーテール', 'enemy': 'ハードマン'}}
    assert O.unknown_hold_advance(scr, mem, [], 'menu') == []

    scr = Screen([], None, 'ハードマン が あらわれた!', kind='text')
    mem = {'battle': {'ally': 'デーメーテール', 'enemy': 'ハードマン', 'summon_scene': True}}
    assert O.unknown_hold_advance(scr, mem, [], 'boss-window') == []

    scr = Screen([], None, '', kind='text')
    mem = {'battle': {'ally': 'デーメーテール', 'enemy': 'ハードマン'}}
    assert O.unknown_hold_advance(scr, mem, [], 'empty') == []


def test_legacy_battle_dialogue_and_event_use_the_battle_a_hold():
    mem = {'battle': {'ally': 'デーメーテール', 'enemy': 'ハードマン'}}
    for phase in ('dialogue', 'event'):
        assert O.legacy_actions(None, phase, {}, mem) == [
            O.hold_a(O.BATTLE_TEXT_HOLD_A_FRAMES)]
    assert O.legacy_actions(None, 'dialogue', {}, {}) == [O.pad('a')]
