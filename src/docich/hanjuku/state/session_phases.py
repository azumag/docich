"""Session-state vocabularies for the complex Hanjuku procedure flows.

The stored representation remains the plain string value through the
``str, Enum`` mixin, keeping existing JSON policy files compatible while
making the complete state space enumerable.
"""
from __future__ import annotations

from enum import Enum


class PostMonthStage(str, Enum):
    MANIFEST = 'manifest'
    MANIFEST_LIST = 'manifest_list'
    MANIFEST_CLOSE = 'manifest_close'
    AWAIT_MAP = 'await_map'
    OPEN_MENU = 'open_menu'
    ROSTER = 'roster'
    STATUS = 'status'
    ROSTER_NEXT = 'roster_next'
    PROCESS = 'process'
    TASK_MENU = 'task_menu'
    TASK_SELECT = 'task_select'
    TASK_JUMP = 'task_jump'
    LOCATE_OPEN = 'locate_open'
    LOCATE_INFO = 'locate_info'
    LOCATE_RESET = 'locate_reset'
    WAIT_REPAIR = 'wait_repair'
    WAIT_RECALL = 'wait_recall'
    TO_CAMP = 'to_camp'
    BLOCKED = 'blocked'


class CardCensusStage(str, Enum):
    MENU = 'menu'
    OPEN_LIST = 'open_list'
    CLOSE = 'close'
    ABORT_CLOSE = 'abort_close'


class CardCensusMode(str, Enum):
    TOP = 'top'
    RECOVER = 'recover'


class CardCensusAwait(str, Enum):
    UP = 'up'
    SCROLL = 'scroll'


class ArmyCheckStage(str, Enum):
    OPENING = 'opening'
    REQUESTED = 'requested'
    QUANTITY_REQUESTED = 'quantity_requested'
    CLOSING = 'closing'
    MEASURED = 'measured'
    UNVERIFIED = 'unverified'


class MonthSubStage(str, Enum):
    CHOOSING = 'choosing'
    RECOVERING = 'recovering'


class BossPursuitPhase(str, Enum):
    OPEN = 'open'
    ROSTER = 'roster'
    PICK = 'pick'
    FIELD_OPEN = 'field_open'
    UNIT_MOVE = 'unit_move'
    DEST = 'dest'
    CLOSE = 'close'


class ArrivalProbePhase(str, Enum):
    BACKOUT = 'backout'
    MENU = 'menu'
    LIST = 'list'
    STATUS = 'status'
    CLOSE = 'close'


def _coerce(enum_type, value, label):
    if isinstance(value, enum_type):
        return value
    try:
        return enum_type(value)
    except ValueError as exc:
        raise ValueError(f'unknown {label}: {value!r}') from exc


def coerce_post_month_stage(value) -> PostMonthStage:
    return _coerce(PostMonthStage, value, 'post-month stage')


def coerce_card_census_stage(value) -> CardCensusStage:
    return _coerce(CardCensusStage, value, 'card-census stage')


def coerce_card_census_mode(value):
    if value is None:
        return None
    return _coerce(CardCensusMode, value, 'card-census mode')


def coerce_card_census_await(value):
    if value is None:
        return None
    return _coerce(CardCensusAwait, value, 'card-census await')


def coerce_army_check_stage(value) -> ArmyCheckStage:
    return _coerce(ArmyCheckStage, value, 'army-check stage')


def coerce_month_sub_stage(value):
    if value is None:
        return None
    return _coerce(MonthSubStage, value, 'month-sub stage')


def coerce_boss_pursuit_phase(value) -> BossPursuitPhase:
    return _coerce(BossPursuitPhase, value, 'boss-pursuit phase')


def coerce_arrival_probe_phase(value) -> ArrivalProbePhase:
    return _coerce(ArrivalProbePhase, value, 'arrival-probe phase')
