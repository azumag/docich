"""docich#4632: bounded answers for held scripted-scene and yes/no screens.

g1190's chapter-1 fresh run held a readable concert yes/no (うむッ!/いかんッ!)
for 107 observations -- the choice labels read but the hand never did -- and
held the animated throne chant for 57 observations because an owner kept
answering [] while the frame digest flickered. The fixes under test:

(1) a readable prompt whose hand stays unreadable past YES_NO_UNREAD_BOUND is
    answered with the measured default anyway (accept stays on the upper row;
    a decline choice walks to the lower row once, then confirms);
(2) an unreadable scripted-scene frame an owner keeps held gets a bounded A
    once the unchanged frame is confirmed by the two-digest blink rule;
(3) a concert/event hold past SCENE_HOLD_FORCE_MAX forces a response; a
    pending guarded choice (trade/beauty) stays fail-closed and is never
    answered blindly.
"""
from docich.hanjuku import orchestrator as O
from docich.hanjuku.flows import prompts as P
from docich.hanjuku.os_layer.font import TextLine
from docich.hanjuku.os_layer.screen import Screen


def _line(y, x, word):
    return TextLine(y, tuple((x + 8 * i, ch) for i, ch in enumerate(word)))


def _prompt(text, hand=None):
    return Screen([], hand, text, kind='yes_no')


UNCLASSIFIED = 'たまごを つかいますか?\nうむッ!\nいかんッ!'
TRADE = 'しょうぐんどうしのトレードだ!\nうむッ!\nいかんッ!'


def test_a_readable_prompt_with_an_unreadable_hand_is_held_then_answered():
    """The Sugiyama concert invite case: labels read, the hand never does."""
    screen = _prompt(UNCLASSIFIED)
    mem = {}
    for _ in range(P.YES_NO_ACCEPT_SETTLE):
        assert P.yes_no_step(screen, mem) == []
    assert P.yes_no_step(screen, mem) == [P.pad('a')]
    rec = mem['_records'][-1]
    assert rec['decision'] == 'yes_no_forced_answer'
    assert rec['choice'] == 'うむッ!'
    assert rec['strategy_variant'] == 'unclassified_prompt'
    assert sum(1 for r in mem['_records'] if r['decision'] == 'situation_held') \
        == P.YES_NO_ACCEPT_SETTLE


def test_the_accept_settle_is_shorter_than_the_reviewed_decline_bound():
    """Reviewed choices keep the long bound: only the default accept hurries."""
    assert P.YES_NO_ACCEPT_SETTLE < P.YES_NO_UNREAD_BOUND
    decline = _prompt(TRADE)
    mem = {}
    for _ in range(P.YES_NO_UNREAD_BOUND):
        assert P.yes_no_step(decline, mem) == []
    assert P.yes_no_step(decline, mem) == [P.pad('down')]


def test_a_decline_choice_moves_to_the_lower_row_once_then_confirms():
    screen = _prompt(TRADE)
    mem = {}
    for _ in range(P.YES_NO_UNREAD_BOUND):
        assert P.yes_no_step(screen, mem) == []
    assert P.yes_no_step(screen, mem) == [P.pad('down')]
    assert mem['_records'][-1]['decision'] == 'yes_no_forced_move'
    assert mem['_records'][-1]['choice'] == 'いかんッ!'
    assert P.yes_no_step(screen, mem) == [P.pad('a')]
    rec = mem['_records'][-1]
    assert rec['decision'] == 'yes_no_forced_answer'
    assert rec['choice'] == 'いかんッ!'
    # The one down press already reached the decline row: no second move.
    assert P.yes_no_step(screen, mem) == [P.pad('a')]


def test_forced_presses_are_capped_per_prompt_episode():
    screen = _prompt(UNCLASSIFIED)
    mem = {}
    pressed = 0
    for _ in range(P.YES_NO_UNREAD_BOUND + P.YES_NO_FORCED_MAX + 5):
        if P.yes_no_step(screen, mem):
            pressed += 1
    assert pressed == P.YES_NO_FORCED_MAX
    assert P.yes_no_step(screen, mem) == []


def test_a_new_prompt_restarts_the_episode():
    mem = {}
    screen = _prompt(UNCLASSIFIED)
    for _ in range(P.YES_NO_ACCEPT_SETTLE + 1):
        P.yes_no_step(screen, mem)
    other = _prompt('べつの しつもん ですか?\nうむッ!\nいかんッ!')
    assert P.yes_no_step(other, mem) == []
    assert mem['yes_no_unread']['held'] == 1


def test_a_move_already_sent_marks_the_cursor_off_default():
    """A readable move toward the decline row counts as 'moved': if the hand
    then blinks out, the forced answer confirms without walking down again
    (a second down could wrap back to the accept row)."""
    screen = Screen([_line(167, 24, 'しょうぐんどうしのトレードだ!'),
                     _line(183, 184, 'うむッ!'), _line(201, 184, 'いかんッ!')],
                    (162, 177, 180, 190), TRADE, kind='yes_no')
    mem = {}
    assert P.yes_no_step(screen, mem) == [P.pad('down')]
    unreadable = _prompt(TRADE)
    for _ in range(P.YES_NO_UNREAD_BOUND):
        assert P.yes_no_step(unreadable, mem) == []
    assert P.yes_no_step(unreadable, mem) == [P.pad('a')]
    assert not any(r['decision'] == 'yes_no_forced_move' for r in mem['_records'])


def test_a_visible_hand_still_answers_without_touching_the_hold_state():
    screen = Screen([_line(167, 24, 'ごあいて ねがえぬか?'),
                     _line(183, 184, 'うむッ!'), _line(199, 184, 'いかんッ!')],
                    (162, 177, 180, 190), 'ごあいて ねがえぬか?\nうむッ!\nいかんッ!',
                    kind='yes_no')
    mem = {}
    assert P.yes_no_step(screen, mem) == [P.pad('a')]
    assert mem['_records'][-1]['strategy_variant'] == 'accept_duel'
    assert 'yes_no_unread' not in mem


# --------------------------------------------------------- scene_hold_advance


def test_a_frozen_held_scene_gets_a_bounded_a():
    mem = {}
    for _ in range(O.SCENE_UNKNOWN_ADVANCE - 1):
        assert O.scene_hold_advance(mem, 'concert', 'unknown', 'frozen', [], False) is None
    assert O.scene_hold_advance(mem, 'concert', 'unknown', 'frozen', [], False) == [O.pad('a')]
    assert mem['_records'][-1]['decision'] == 'scene_hold_advance'


def test_a_changing_scene_never_advances():
    mem = {}
    for i in range(O.SCENE_UNKNOWN_ADVANCE * 3):
        assert O.scene_hold_advance(mem, 'event', 'unknown', f'd{i}', [], False) is None


def test_a_two_frame_blink_counts_as_one_unchanged_scene():
    mem = {}
    presses = [O.scene_hold_advance(mem, 'event', 'unknown', d, [], False)
               for d in ['blink-a', 'blink-b'] * O.SCENE_UNKNOWN_ADVANCE]
    assert [O.pad('a')] in presses


def test_scene_advance_stops_after_the_burst():
    mem = {}
    pressed = sum(bool(O.scene_hold_advance(mem, 'concert', 'unknown', 'frozen', [], False))
                  for _ in range(O.SCENE_UNKNOWN_ADVANCE * 6))
    assert pressed == O.SCENE_UNKNOWN_ADVANCE_MAX


def test_guarded_claimed_and_other_screens_are_not_nudged():
    for guarded, phase, kind, actions in (
            (True, 'concert', 'unknown', []),      # a pending guarded choice
            (False, 'concert', 'unknown', [O.pad('b')]),  # input already planned
            (False, 'field', 'unknown', []),        # outside scripted phases
            (False, 'concert', 'text', [])):        # event_text_advance's domain
        mem = {}
        for _ in range(O.SCENE_UNKNOWN_ADVANCE * 2):
            assert O.scene_hold_advance(mem, phase, kind, 'frozen', actions,
                                        guarded) is None
        assert 'scene_hold_watch' not in mem


# ----------------------------------------------------- scene_hold_forced_step


def _scene(kind='unknown', text=''):
    return Screen([], None, text, kind=kind)


def test_a_long_concert_hold_forces_an_answer():
    mem, screen = {}, _scene()
    for _ in range(O.SCENE_HOLD_FORCE_MAX - 1):
        assert O.scene_hold_forced_step(screen, mem, 'concert', 'unknown', [],
                                        guarded=False, blocked=False) is None
    assert O.scene_hold_forced_step(screen, mem, 'concert', 'unknown', [],
                                    guarded=False, blocked=False) == [O.pad('a')]
    rec = mem['_records'][-1]
    assert rec['decision'] == 'scene_hold_forced'
    assert rec['observed_metric']['sequence'] == 1


def test_the_monitor_survives_the_concert_event_phase_flicker():
    """The reported stall logged alternating concert/event on the same screen."""
    mem, screen = {}, _scene()
    for i in range(O.SCENE_HOLD_FORCE_MAX - 1):
        phase = 'concert' if i % 2 else 'event'
        assert O.scene_hold_forced_step(screen, mem, phase, 'unknown', [],
                                        guarded=False, blocked=False) is None
    assert O.scene_hold_forced_step(screen, mem, 'event', 'unknown', [],
                                    guarded=False, blocked=False) == [O.pad('a')]


def test_a_guarded_hold_is_never_forced():
    """A pending unconfirmed trade/beauty choice keeps its fail-closed
    contract: the monitor must never send a blind key to it."""
    mem, screen = {}, _scene()
    for _ in range(O.SCENE_HOLD_FORCE_MAX * 2):
        assert O.scene_hold_forced_step(screen, mem, 'concert', 'unknown', [],
                                        guarded=True, blocked=False) is None
    assert not any(r['decision'].startswith('scene_hold_forced')
                   for r in mem.get('_records', ()))


def test_an_interleaved_input_or_guard_pause_keeps_the_episode():
    """An observation that planned an input -- or sat under a guard -- keeps
    the episode and its count; it just does not grow the hold count."""
    mem, screen = {}, _scene()
    for _ in range(O.SCENE_HOLD_FORCE_MAX - 2):
        O.scene_hold_forced_step(screen, mem, 'concert', 'unknown', [],
                                 guarded=False, blocked=False)
    # One planned input and one guarded observation interleave.
    assert O.scene_hold_forced_step(screen, mem, 'concert', 'unknown', [O.pad('x')],
                                    guarded=False, blocked=False) is None
    assert O.scene_hold_forced_step(screen, mem, 'concert', 'unknown', [],
                                    guarded=True, blocked=False) is None
    # Two more held observations reach the bound and force the answer.
    assert O.scene_hold_forced_step(screen, mem, 'concert', 'unknown', [],
                                    guarded=False, blocked=False) is None
    assert O.scene_hold_forced_step(screen, mem, 'concert', 'unknown', [],
                                    guarded=False, blocked=False) == [O.pad('a')]


def test_forced_sequences_are_bounded_per_episode():
    mem, screen = {}, _scene()
    pressed = sum(bool(O.scene_hold_forced_step(screen, mem, 'event', 'unknown', [],
                                              guarded=False, blocked=False))
                  for _ in range(O.SCENE_HOLD_FORCE_MAX * 8))
    assert pressed == O.SCENE_HOLD_FORCE_SEQUENCES
    assert any(r['decision'] == 'scene_hold_forced_exhausted' for r in mem['_records'])


def test_owned_and_other_phase_screens_are_left_alone():
    for phase, kind, actions, blocked, watch in (
            ('concert', 'unknown', [], True, False),          # a bounded transaction owns it
            ('concert', 'unknown', [O.pad('a')], False, True),  # input already planned
            ('field', 'unknown', [], False, False),           # outside scripted phases
            ('concert', 'month_menu', [], False, False)):     # a menu kind owns itself
        mem = {}
        for _ in range(O.SCENE_HOLD_FORCE_MAX * 2):
            assert O.scene_hold_forced_step(_scene(kind), mem, phase, kind, actions,
                                          guarded=False, blocked=blocked) is None
        assert not any(r['decision'].startswith('scene_hold_forced')
                       for r in mem.get('_records', ()))
        # A planned-input observation keeps an empty watch; the others pop it.
        assert ('scene_hold_forced' in mem) is watch
        if watch:
            assert mem['scene_hold_forced']['n'] == 0


def test_a_changed_text_starts_a_new_episode():
    mem = {}
    for _ in range(O.SCENE_HOLD_FORCE_MAX - 1):
        O.scene_hold_forced_step(_scene('text', 'こんにちは'), mem, 'event', 'text',
                                 [], guarded=False, blocked=False)
    # A new narration line means the scene moved on: the count restarts.
    for _ in range(O.SCENE_HOLD_FORCE_MAX - 1):
        assert O.scene_hold_forced_step(_scene('text', 'さようなら'), mem, 'event',
                                      'text', [], guarded=False,
                                      blocked=False) is None


def test_a_live_summon_battle_does_not_inherit_the_sortie_or_house_block():
    mem = {'battle': {'summon_scene': True},
           'sortie_attempt': {'step': 'launched'}, 'house': {'step': 'probe'}}
    assert O.scene_forced_blocked(mem, 'unknown') is False
    assert O.scene_forced_blocked(mem, 'text') is False
    assert O.scene_forced_blocked(mem, 'yes_no') is True
    mem['_map_registration_hold'] = True
    assert O.scene_forced_blocked(mem, 'unknown') is True
    mem.pop('_map_registration_hold')
    mem['recall'] = {'step': 'probe'}
    assert O.scene_forced_blocked(mem, 'unknown') is True
    assert O.scene_forced_blocked({'battle': {}, 'house': {'step': 'probe'}},
                                  'unknown') is True
    assert O.scene_forced_blocked({}, 'unknown') is False


def test_a_live_summon_battle_scene_gets_the_long_forced_answer():
    mem = {'battle': {'summon_scene': True},
           'sortie_attempt': {'step': 'launched'}, 'house': {'step': 'probe'}}
    blocked = O.scene_forced_blocked(mem, 'unknown')
    for _ in range(O.SCENE_HOLD_FORCE_MAX - 1):
        assert O.scene_hold_forced_step(_scene(), mem, 'event', 'unknown', [],
                                        guarded=False, blocked=blocked) is None
    assert O.scene_hold_forced_step(_scene(), mem, 'event', 'unknown', [],
                                    guarded=False, blocked=blocked) == [O.pad('a')]
    assert mem['_records'][-1]['decision'] == 'scene_hold_forced'

def test_a_field_event_map_gets_a_bounded_a():
    # Owner 2026-11-22: the field map was visible but a held event message
    # never got A because scene_hold_advance only accepted 'unknown'.
    mem = {}
    for _ in range(O.SCENE_UNKNOWN_ADVANCE - 1):
        assert O.scene_hold_advance(mem, 'event', 'map', 'frozen', [], False) is None
    assert O.scene_hold_advance(mem, 'event', 'map', 'frozen', [], False) == [O.pad('a')]
    assert mem['_records'][-1]['decision'] == 'scene_hold_advance'

def test_a_held_world_map_gets_a_bounded_y():
    mem = {}
    for _ in range(O.SCENE_UNKNOWN_ADVANCE - 1):
        assert O.scene_hold_advance(mem, 'event', 'world_map', 'frozen', [], False) is None
    assert O.scene_hold_advance(mem, 'event', 'world_map', 'frozen', [], False) == [O.pad('y')]
    assert mem['_records'][-1]['decision'] == 'scene_hold_advance'
