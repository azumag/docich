"""Bounded castle-menu-open waits own their text/unknown transition frames."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich.hanjuku_bot import decide, pad

from test_hanjuku_no_input_gate import field_text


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
