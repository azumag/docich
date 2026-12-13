"""Order/sortie lifecycle vocabulary and transition contract.

The persisted values remain plain strings through the ``str, Enum`` mixin.
``orders`` is the plan-side ledger and ``sorties`` the observation-side
ledger; they deliberately have different terminal vocabularies.
"""
from __future__ import annotations

from enum import Enum


class OrderState(str, Enum):
    PENDING = 'pending'
    LAUNCHED = 'launched'
    LAUNCHED_UNCONFIRMED = 'launched_unconfirmed'
    DONE = 'done'
    FAILED = 'failed'
    CLOSED = 'closed'


class SortieStatus(str, Enum):
    LAUNCHED_UNCONFIRMED = 'launched_unconfirmed'
    EN_ROUTE = 'en_route'
    ARRIVED = 'arrived'
    OVERDUE = 'overdue'
    CANCELLED = 'cancelled'
    CLOSED = 'closed'
    ARRIVED_HOUSE = 'arrived_house'
    REDIRECTED_HOUSE = 'redirected_house'
    RECALLED = 'recalled'


LIVE_ORDER_STATES = (
    OrderState.PENDING,
    OrderState.LAUNCHED,
    OrderState.LAUNCHED_UNCONFIRMED,
)
RETIRED_ORDER_STATES = (
    OrderState.FAILED,
    OrderState.DONE,
)
MARCHING_STATUSES = (
    SortieStatus.EN_ROUTE,
    SortieStatus.LAUNCHED_UNCONFIRMED,
    OrderState.LAUNCHED,
    OrderState.PENDING,
)


def coerce_order_state(value) -> OrderState:
    if isinstance(value, OrderState):
        return value
    try:
        return OrderState(value)
    except ValueError as exc:
        raise ValueError(f'unknown order state: {value!r}') from exc


def coerce_sortie_status(value) -> SortieStatus:
    if isinstance(value, SortieStatus):
        return value
    try:
        return SortieStatus(value)
    except ValueError as exc:
        raise ValueError(f'unknown sortie status: {value!r}') from exc


# Kept deliberately small, but it includes the measured legacy transitions.
# In particular a boss-site entry may go ARRIVED -> OVERDUE when the fight did
# not settle the site, and house bookkeeping may close or recall its own rows.
ALLOWED_SORTIE_TRANSITIONS = {
    SortieStatus.LAUNCHED_UNCONFIRMED: frozenset({
        SortieStatus.EN_ROUTE, SortieStatus.ARRIVED, SortieStatus.OVERDUE,
        SortieStatus.CANCELLED, SortieStatus.CLOSED,
        SortieStatus.REDIRECTED_HOUSE, SortieStatus.ARRIVED_HOUSE,
        SortieStatus.RECALLED,
    }),
    SortieStatus.EN_ROUTE: frozenset({
        SortieStatus.ARRIVED, SortieStatus.OVERDUE, SortieStatus.CANCELLED,
        SortieStatus.CLOSED, SortieStatus.REDIRECTED_HOUSE,
        SortieStatus.ARRIVED_HOUSE, SortieStatus.RECALLED,
    }),
    SortieStatus.ARRIVED: frozenset({
        SortieStatus.OVERDUE, SortieStatus.CLOSED, SortieStatus.RECALLED,
    }),
    SortieStatus.OVERDUE: frozenset({
        SortieStatus.ARRIVED, SortieStatus.CLOSED, SortieStatus.RECALLED,
    }),
    SortieStatus.CANCELLED: frozenset({SortieStatus.CLOSED}),
    SortieStatus.REDIRECTED_HOUSE: frozenset({
        SortieStatus.ARRIVED_HOUSE, SortieStatus.RECALLED,
        SortieStatus.CLOSED, SortieStatus.OVERDUE,
    }),
    SortieStatus.ARRIVED_HOUSE: frozenset({
        SortieStatus.RECALLED, SortieStatus.CLOSED,
    }),
    SortieStatus.RECALLED: frozenset({SortieStatus.CLOSED}),
    SortieStatus.CLOSED: frozenset(),
}


def transition_sortie_status(sortie, to_status, *, reason=None, strict=False):
    """Move ``sortie['status']`` through ``ALLOWED_SORTIE_TRANSITIONS``.

    Returns True when the transition was applied. Unknown or disallowed
    transitions are non-destructive by default: they leave the old status in
    place and record bounded diagnostic metadata on the row. ``strict=True``
    raises ``ValueError`` instead; tests and callers validating new writes use
    that mode.
    """
    if not isinstance(sortie, dict):
        raise TypeError('sortie must be a dict')
    target = coerce_sortie_status(to_status)
    current_raw = sortie.get('status')
    try:
        current = coerce_sortie_status(current_raw)
    except (TypeError, ValueError):
        current = None
    if current == target:
        return True
    allowed = (current is None or target in ALLOWED_SORTIE_TRANSITIONS.get(current, frozenset()))
    if allowed:
        sortie['status'] = target
        return True
    if strict:
        raise ValueError(
            f'disallowed sortie transition: {current_raw!r} -> {target.value!r}'
            + (f' ({reason})' if reason else ''))
    sortie['invalid_status_transition'] = {
        'from': current_raw if isinstance(current_raw, str) else repr(current_raw),
        'to': target.value,
        **({'reason': str(reason)[:96]} if reason else {}),
    }
    return False
