"""House flow phase vocabulary and ownership predicates.

The persisted value remains the plain string value of ``HousePhase``; the
``str, Enum`` mixin keeps the legacy JSON representation while giving every
transition a statically enumerable name.
"""
from __future__ import annotations

from enum import Enum

from .regions import flow as _flow, peek_owned_value


class HousePhase(str, Enum):
    # Monthly roster/country-status scan.
    MONTH_OPEN = 'month_open'
    OPEN_ROSTER = 'open_roster'
    ROSTER = 'roster'
    STATUS = 'status'
    ROSTER_NEXT = 'roster_next'
    ROSTER_ADVANCE = 'roster_advance'
    LEAVE_ROSTER = 'leave_roster'
    LEVEL_STATUS = 'level_status'
    LEAVE_STATUS = 'leave_status'

    # Income confirmation.
    INCOME_NEXT = 'income_next'
    INCOME_VIEW = 'income_view'
    INCOME_OPEN = 'income_open'
    INCOME_VERIFY = 'income_verify'
    INCOME_CLOSE = 'income_close'

    # Castle check.
    CASTLE_CHECK_NEXT = 'castle_check_next'
    CASTLE_CHECK_OPEN = 'castle_check_open'
    CASTLE_CHECK_PICK = 'castle_check_pick'
    CASTLE_CHECK_FOCUS = 'castle_check_focus'
    CASTLE_CHECK_MENU = 'castle_check_menu'
    CASTLE_CHECK_READ = 'castle_check_read'
    CASTLE_CHECK_CLOSE = 'castle_check_close'

    # Repair/sortie preparation at the source castle.
    FIND_CASTLE = 'find_castle'
    CASTLE_VIEW = 'castle_view'
    CASTLE_OPEN = 'castle_open'
    CASTLE_VERIFY = 'castle_verify'
    CASTLE_SORTIE = 'castle_sortie'
    CASTLE_PICK = 'castle_pick'
    CASTLE_KIT = 'castle_kit'
    CASTLE_CONFIRM = 'castle_confirm'
    REPAIR_RECHECK = 'repair_recheck'

    # Field travel, house entry, purchase, verification and field status.
    OUT_TARGET = 'out_target'
    HOUSE_VIEW = 'house_view'
    HOUSE_CONFIRM = 'house_confirm'
    TRAVEL = 'travel'
    BUY = 'buy'
    RECEIPT = 'receipt'
    DECLINE = 'decline'
    DECLINE_DONE = 'decline_done'
    VERIFY_OPEN = 'verify_open'
    VERIFY_PICK = 'verify_pick'
    VERIFY_STATUS = 'verify_status'
    FIND_FIELD = 'find_field'
    FIELD_ROSTER_OPEN = 'field_roster_open'
    FIELD_PICK = 'field_pick'
    FIELD_OPEN = 'field_open'
    FIELD_STATUS = 'field_status'
    FIELD_READ = 'field_read'
    UNIT_MOVE = 'unit_move'

    # Return leg and shared terminal close.
    RETURN_CLOSE = 'return_close'
    RETURN_DONE = 'return_done'
    RETURN_VIEW = 'return_view'
    RETURN_CONFIRM = 'return_confirm'
    CLOSE = 'close'


ROSTER_PHASES = frozenset({
    HousePhase.MONTH_OPEN, HousePhase.OPEN_ROSTER, HousePhase.ROSTER,
    HousePhase.STATUS, HousePhase.ROSTER_NEXT, HousePhase.ROSTER_ADVANCE,
    HousePhase.LEAVE_ROSTER, HousePhase.LEVEL_STATUS, HousePhase.LEAVE_STATUS,
    HousePhase.CLOSE,
})
INCOME_PHASES = frozenset({
    HousePhase.INCOME_NEXT, HousePhase.INCOME_VIEW, HousePhase.INCOME_OPEN,
    HousePhase.INCOME_VERIFY, HousePhase.INCOME_CLOSE,
})
CASTLE_CHECK_PHASES = frozenset({
    HousePhase.CASTLE_CHECK_NEXT, HousePhase.CASTLE_CHECK_OPEN,
    HousePhase.CASTLE_CHECK_PICK, HousePhase.CASTLE_CHECK_FOCUS,
    HousePhase.CASTLE_CHECK_MENU, HousePhase.CASTLE_CHECK_READ,
    HousePhase.CASTLE_CHECK_CLOSE,
})
PREPARE_SORTIE_PHASES = frozenset({
    HousePhase.FIND_CASTLE, HousePhase.CASTLE_VIEW, HousePhase.CASTLE_OPEN,
    HousePhase.CASTLE_VERIFY, HousePhase.CASTLE_SORTIE, HousePhase.CASTLE_PICK,
    HousePhase.CASTLE_KIT, HousePhase.CASTLE_CONFIRM, HousePhase.REPAIR_RECHECK,
})
FIELD_HOUSE_PHASES = frozenset({
    HousePhase.OUT_TARGET, HousePhase.HOUSE_VIEW, HousePhase.HOUSE_CONFIRM,
    HousePhase.TRAVEL, HousePhase.BUY, HousePhase.RECEIPT, HousePhase.DECLINE,
    HousePhase.DECLINE_DONE, HousePhase.VERIFY_OPEN, HousePhase.VERIFY_PICK,
    HousePhase.VERIFY_STATUS, HousePhase.FIND_FIELD, HousePhase.FIELD_ROSTER_OPEN,
    HousePhase.FIELD_PICK, HousePhase.FIELD_OPEN, HousePhase.FIELD_STATUS,
    HousePhase.FIELD_READ, HousePhase.UNIT_MOVE,
})
RETURN_PHASES = frozenset({
    HousePhase.RETURN_CLOSE, HousePhase.RETURN_DONE, HousePhase.RETURN_VIEW,
    HousePhase.RETURN_CONFIRM,
})

PRE_DISPATCH_PHASES = frozenset({
    HousePhase.FIND_CASTLE, HousePhase.CASTLE_VIEW, HousePhase.CASTLE_OPEN,
    HousePhase.CASTLE_VERIFY, HousePhase.CASTLE_SORTIE, HousePhase.CASTLE_PICK,
    HousePhase.CASTLE_KIT, HousePhase.CASTLE_CONFIRM,
})
HOUSE_IDLE_PHASES = frozenset({
    HousePhase.ROSTER, HousePhase.ROSTER_NEXT, HousePhase.ROSTER_ADVANCE,
    HousePhase.STATUS,
})
HOUSE_BOSS_DEFER_PHASES = frozenset({
    HousePhase.ROSTER, HousePhase.ROSTER_NEXT, HousePhase.ROSTER_ADVANCE,
})
HOUSE_STATUS_PHASES = frozenset({HousePhase.STATUS, HousePhase.VERIFY_STATUS})
HOUSE_MENU_PHASES = frozenset({
    HousePhase.OPEN_ROSTER, HousePhase.FIELD_ROSTER_OPEN, HousePhase.MONTH_OPEN,
})
MONTH_SCAN_RESUME_PHASES = frozenset({
    HousePhase.MONTH_OPEN, HousePhase.OPEN_ROSTER, HousePhase.LEVEL_STATUS,
    HousePhase.LEAVE_STATUS, HousePhase.LEAVE_ROSTER,
})
ROSTER_SCAN_PHASES = frozenset({
    HousePhase.ROSTER, HousePhase.ROSTER_NEXT, HousePhase.ROSTER_ADVANCE,
    HousePhase.STATUS,
})


def coerce(value) -> HousePhase:
    """Return ``value`` as a HousePhase, rejecting unknown phase strings."""
    if isinstance(value, HousePhase):
        return value
    try:
        return HousePhase(value)
    except ValueError as exc:
        raise ValueError(f'unknown house phase: {value!r}') from exc


def house_state(mem):
    state = peek_owned_value(mem, 'house')
    return state if isinstance(state, dict) else None


def set_house_state(mem, state):
    _flow(mem)['house'] = state
    return state


def clear_house_state(mem):
    return _flow(mem).pop('house', None)


def phase_in(mem, phases) -> bool:
    state = house_state(mem)
    if not isinstance(state, dict):
        return False
    try:
        phase = coerce(state.get('phase'))
    except ValueError:
        return False
    return phase in phases


def is_menu_owner(mem) -> bool:
    return phase_in(mem, HOUSE_MENU_PHASES)


def is_status_phase(mem) -> bool:
    return phase_in(mem, HOUSE_STATUS_PHASES)


def is_roster_scan(mem) -> bool:
    return phase_in(mem, ROSTER_SCAN_PHASES)


def is_month_scan_resume(mem) -> bool:
    return phase_in(mem, MONTH_SCAN_RESUME_PHASES)
