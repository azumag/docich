"""No-input settle bounds for unowned text frames (kept out of the gate corpus).

The performance gate compares test counts in
``tests/test_hanjuku_no_input_gate.py`` (docich: hanjuku-no-input-performance),
so new settle coverage lives here instead of changing that corpus.
"""
from types import SimpleNamespace

from docich.hanjuku.orchestrator import (
    FIELD_TEXT_HOLD_MAX, MAP_NO_INPUT_HOLD_MAX, NO_INPUT_HOLD_MAX, _no_input_hold_max)


def test_unowned_text_in_a_menu_uses_the_short_settle():
    # g1288 2026-11-20 11:00-11:02: an unowned field_menu text frame waited
    # 101 frozen observations (~150 s) for the generic backstop, which then
    # pressed the same B the short settle would have pressed. The menu phase
    # joins the field on the short bound; event/concert text keeps its own
    # pacing, and guarded frames keep the long bound.
    readable = SimpleNamespace(text='つづけますか？')
    assert _no_input_hold_max('text', 'field_menu', readable, False) == FIELD_TEXT_HOLD_MAX
    assert _no_input_hold_max('text', 'field', readable, False) == FIELD_TEXT_HOLD_MAX
    assert _no_input_hold_max('text', 'event', readable, False) == NO_INPUT_HOLD_MAX
    assert _no_input_hold_max('text', 'field_menu', SimpleNamespace(text=None), False) == NO_INPUT_HOLD_MAX
    assert _no_input_hold_max('text', 'field_menu', readable, True) == NO_INPUT_HOLD_MAX
    assert _no_input_hold_max('map', 'field', readable, False) == MAP_NO_INPUT_HOLD_MAX


def test_expired_menu_grace_shortens_only_unreadable_field_holds():
    # After a castle-open A the menu-open grace has already been waited
    # out; a frozen unknown/textless field frame inside the bounded
    # post-expiry window gets the grace bound instead of the generic 100.
    from docich.hanjuku.flows.map import MENU_OPEN_GRACE_READS
    unreadable = SimpleNamespace(text=None)
    assert _no_input_hold_max('unknown', 'field', unreadable, False, True) == MENU_OPEN_GRACE_READS
    assert _no_input_hold_max('text', 'field_menu', unreadable, False, True) == MENU_OPEN_GRACE_READS
    assert _no_input_hold_max('unknown', 'field', unreadable, False) == NO_INPUT_HOLD_MAX
    assert _no_input_hold_max('unknown', 'field', unreadable, False, False) == NO_INPUT_HOLD_MAX
    assert _no_input_hold_max('unknown', 'field', unreadable, True, True) == NO_INPUT_HOLD_MAX
    assert _no_input_hold_max('unknown', 'event', unreadable, False, True) == NO_INPUT_HOLD_MAX
    # A readable text frame keeps its own shorter settle (checked first).
    readable = SimpleNamespace(text='つづけますか？')
    assert _no_input_hold_max('text', 'field', readable, False, True) == FIELD_TEXT_HOLD_MAX


