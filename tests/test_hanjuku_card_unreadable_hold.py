"""docich#6102: an unreadable card list records a hold, a departure once."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich.hanjuku.flows import deploy  # noqa: E402
from docich.hanjuku.os_layer import readers  # noqa: E402
from docich.hanjuku.strategy.kit import NORMAL_CARD_UNREADABLE_LIMIT  # noqa: E402
from test_hanjuku_sortie_evidence import menu  # noqa: E402


class _Line:
    def __init__(self, y, cells, text=""):
        self.y = y
        self.cells = list(cells)
        self.text = text


class _Screen:
    def __init__(self, kind, lines=(), text=""):
        self.kind = kind
        self.lines = list(lines)
        self.text = text


def _records(monkeypatch, seen):
    def record(mem, event, **kwargs):
        seen.append((event, kwargs))
    monkeypatch.setattr(deploy, '_record', record)


def test_partial_select_is_deterministic_and_diagnostic_only():
    names = sorted(readers.ALL_CARD_NAMES)[:2]
    screen = _Screen('card_select', text=f"{names[0]} 3 {names[1]} 1")
    first = readers._partial_card_select(screen)
    second = readers._partial_card_select(screen)
    assert first == second
    assert first['visible_cards'] == names
    assert first['visible_cards'] == sorted(first['visible_cards'])


def test_partial_select_returns_none_for_other_screens():
    assert readers._partial_card_select(_Screen('field_card_list')) is None


def test_a_hold_is_not_recorded_as_a_departure(monkeypatch):
    # docich#6152: exercise deploy_step itself. The first
    # NORMAL_CARD_UNREADABLE_LIMIT - 1 unreadable readings record only
    # card_list_unreadable_hold; the limit-reaching reading records only
    # card_list_unreadable_depart, never both on the same tick.
    seen = []
    _records(monkeypatch, seen)
    mem = {'chapter': 1, 'active': '1-A2', 'variant': 'chart',
           'orders': {'1-A2': 'pending'}, 'picked': [], '_records': []}
    screen = menu('card_select', ['クースカン1'], True)

    def events():
        return [event for event, _ in seen
                if event in {'card_list_unreadable_hold', 'card_list_unreadable_depart'}]

    for _ in range(NORMAL_CARD_UNREADABLE_LIMIT - 1):
        deploy.deploy_step(screen, mem)
    assert events() == ['card_list_unreadable_hold'] * (NORMAL_CARD_UNREADABLE_LIMIT - 1)

    deploy.deploy_step(screen, mem)
    assert events() == (['card_list_unreadable_hold'] * (NORMAL_CARD_UNREADABLE_LIMIT - 1)
                        + ['card_list_unreadable_depart'])
    depart = [kwargs for event, kwargs in seen if event == 'card_list_unreadable_depart']
    assert len(depart) == 1
    assert depart[0]['observed_metric']['readings'] == NORMAL_CARD_UNREADABLE_LIMIT
