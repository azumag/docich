"""Recall and camp-recheck stage vocabulary.

The persisted values remain plain strings through the ``str, Enum`` mixin so
existing JSON state stays compatible while transitions can be validated.
"""
from __future__ import annotations

from enum import Enum


class RecallStage(str, Enum):
    TO_CAMP = 'to_camp'
    HERO_FOCUS = 'hero_focus'
    HERO_OPEN = 'hero_open'
    Y_ROUTE = 'y_route'
    MENU = 'menu'
    DEST = 'dest'
    RELAY = 'relay'
    FORT_MENU = 'fort_menu'
    FORT_LIST = 'fort_list'
    FORT_STATUS = 'fort_status'
    AWAIT_DISPATCH = 'await_dispatch'
    AWAIT_DISPATCH_STALE = 'await_dispatch_stale'


class CampRecheckStage(str, Enum):
    RECHECK_ROSTER_OPEN = 'recheck_roster_open'
    RECHECK_PICK = 'recheck_pick'
    RECHECK_ROSTER_READ = 'recheck_roster_read'
    RECHECK_FOCUS = 'recheck_focus'
    RECHECK_STATUS = 'recheck_status'
    RECHECK_READ = 'recheck_read'
    RECHECK_CLOSE = 'recheck_close'
    # Bounded camp-HP probe stages owned by camp_recheck.py. ``PROBE_MENU`` is
    # deliberately distinct from the recall handoff's operational menu stage.
    PROBE_MENU = 'menu'
    # Bounded camp-HP probe stages owned by camp_recheck.py.  They are part of
    # the same module vocabulary even though they live on camp_hp_probe.
    READ = 'read'
    EXIT_MENU = 'exit_menu'
    EXIT_MAP = 'exit_map'


class RecallVerificationStatus(str, Enum):
    NEEDS_OBSERVATION = 'needs_observation'
    DISPATCHED = 'dispatched'
    DISPATCH_UNCONFIRMED = 'dispatch_unconfirmed'
    DISPATCH_PREEMPTED = 'dispatch_preempted'
    ARRIVAL_UNCONFIRMED = 'arrival_unconfirmed'
    IN_CASTLE_OBSERVED = 'in_castle_observed'
    SUPERSEDED_BY_DEPARTURE = 'superseded_by_departure'
    CAMP_UNOBSERVED = 'camp_unobserved'
    ANONYMOUS_RECHECK_EXHAUSTED = 'anonymous_recheck_exhausted'


RECALL_MOVE_MODE_STAGES = frozenset({
    RecallStage.DEST, RecallStage.Y_ROUTE, RecallStage.RELAY,
    RecallStage.HERO_FOCUS, RecallStage.HERO_OPEN,
})
RECALL_AWAIT_DISPATCH_STAGES = frozenset({
    RecallStage.AWAIT_DISPATCH, RecallStage.AWAIT_DISPATCH_STALE,
})
CAMP_RECHECK_SESSION_STAGES = frozenset({
    CampRecheckStage.RECHECK_ROSTER_OPEN,
    CampRecheckStage.RECHECK_PICK,
    CampRecheckStage.RECHECK_ROSTER_READ,
    CampRecheckStage.RECHECK_FOCUS,
    CampRecheckStage.RECHECK_STATUS,
    CampRecheckStage.RECHECK_READ,
    CampRecheckStage.RECHECK_CLOSE,
})
CAMP_RECHECK_HANDOFF_STAGES = frozenset({
    RecallStage.MENU, RecallStage.DEST,
    RecallStage.AWAIT_DISPATCH, RecallStage.AWAIT_DISPATCH_STALE,
})


def coerce_recall_stage(value) -> RecallStage:
    if isinstance(value, RecallStage):
        return value
    try:
        return RecallStage(value)
    except ValueError as exc:
        raise ValueError(f'unknown recall stage: {value!r}') from exc


def coerce_camp_recheck_stage(value) -> CampRecheckStage:
    if isinstance(value, CampRecheckStage):
        return value
    try:
        return CampRecheckStage(value)
    except ValueError as exc:
        raise ValueError(f'unknown camp recheck stage: {value!r}') from exc


def coerce_recall_verification_status(value) -> RecallVerificationStatus:
    if isinstance(value, RecallVerificationStatus):
        return value
    try:
        return RecallVerificationStatus(value)
    except ValueError as exc:
        raise ValueError(f'unknown recall verification status: {value!r}') from exc
