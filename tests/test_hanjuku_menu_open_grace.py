"""Bounded castle-menu-open waits own their text/unknown transition frames."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich.hanjuku_bot import decide, pad

from test_hanjuku_no_input_gate import FIELD, field_text


IDENTITY = {'game': 'hanjuku-hero', 'runtime_id': 'g-test', 'generation': 1,
            'lease_id': 'menu-open-grace-test'}


def test_castle_menu_open_transition_is_not_advanced_by_generic_fallbacks():
    from docich.hanjuku.orchestrator import FIELD_TEXT_HOLD_MAX
    state = {'policy': {'chapter': 1, 'expect_menu': True}}
    for expected_reads in range(1, FIELD_TEXT_HOLD_MAX + 4):
        actions, state = decide(field_text(), state, run_identity=IDENTITY)
        assert actions == []
        assert state['policy']['expect_menu_reads'] == expected_reads
    decisions = [r['decision'] for r in state['_records']]
    assert 'menu_open_wait' in decisions
    assert 'unknown_hold_advance' not in decisions
    assert 'no_input_fallback' not in decisions


def test_castle_menu_open_grace_does_not_event_advance_plain_dialogue():
    """The short menu-open transaction keeps even readable dialogue prose on
    its bounded wait; after expiry the ordinary recovery can answer it."""
    from test_hanjuku_bijin_guard import prose_pixels
    state = {'policy': {'chapter': 1, 'expect_menu': True}}
    for _ in range(3):
        actions, state = decide(prose_pixels(), state, run_identity=IDENTITY)
        assert actions == []
    assert not any(r['decision'] == 'event_text_advance' for r in state['_records'])


def test_castle_menu_open_transition_protection_expires_bounded():
    from docich.hanjuku.flows.map import MENU_OPEN_GRACE_READS
    state = {'policy': {'chapter': 1, 'expect_menu': True}}
    for expected_reads in range(1, MENU_OPEN_GRACE_READS):
        actions, state = decide(field_text(), state, run_identity=IDENTITY)
        assert actions == []
        assert state['policy']['expect_menu_reads'] == expected_reads
    actions, state = decide(field_text(), state, run_identity=IDENTITY)
    assert state['policy']['expect_menu_reads'] == MENU_OPEN_GRACE_READS
    assert actions == [pad('a')]
    assert any(r['decision'] == 'no_input_fallback' for r in state['_records'])
    expired = [r for r in state['_records'] if r['decision'] == 'castle_menu_open_expired']
    assert len(expired) == 1
    assert expired[0]['observed_metric']['text'].startswith('いばらが')


def test_expired_grace_unreadable_frame_falls_back_at_the_grace_bound():
    # kind='unknown' (bare field grass) has no text settle, so without the
    # expired-grace bound it would wait out NO_INPUT_HOLD_MAX (100). Inside
    # the post-expiry window (reads 12..32) the fallback fires just past
    # MENU_OPEN_GRACE_READS, and expect_menu is NOT popped: the next map
    # frame must still run map_step's expiry handling.
    from docich.hanjuku.flows.map import MENU_OPEN_GRACE_READS
    from docich.hanjuku.orchestrator import NO_INPUT_HOLD_MAX
    state = {'policy': {'chapter': 1, 'expect_menu': True}}
    fired_at = None
    for reads in range(1, NO_INPUT_HOLD_MAX + 1):
        actions, state = decide(FIELD, state, run_identity=IDENTITY)
        if any(r['decision'] == 'no_input_fallback' for r in state['_records']):
            fired_at = reads
            break
    assert fired_at is not None
    assert fired_at <= MENU_OPEN_GRACE_READS + 20
    assert fired_at < NO_INPUT_HOLD_MAX
    assert state['policy']['expect_menu'] is True


def test_reads_beyond_the_expired_window_keep_the_long_bound():
    # reads > MENU_OPEN_GRACE_READS + 20: the shortened bound no longer
    # applies, so no fallback fires within the same frozen span.
    from docich.hanjuku.flows.map import MENU_OPEN_GRACE_READS
    state = {'policy': {'chapter': 1, 'expect_menu': True,
                        'expect_menu_reads': MENU_OPEN_GRACE_READS + 21}}
    for _ in range(MENU_OPEN_GRACE_READS + 20):
        actions, state = decide(FIELD, state, run_identity=IDENTITY)
    assert state['policy']['expect_menu_reads'] > MENU_OPEN_GRACE_READS + 20
    assert not any(r['decision'] == 'no_input_fallback' for r in state['_records'])
    assert state['policy']['expect_menu'] is True
