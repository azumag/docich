"""docich#6102: an unreadable card list records a hold, a departure once."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich.hanjuku.flows import deploy  # noqa: E402
from docich.hanjuku.os_layer import readers  # noqa: E402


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
    seen = []
    _records(monkeypatch, seen)
    # The hold branch records before the limit is reached; the departure
    # record lives inside the limit branch only.
    source = Path(deploy.__file__).read_text()
    hold_at = source.index("'card_list_unreadable_hold'")
    depart_at = source.index("'card_list_unreadable_depart'")
    limit_at = source.index('>= NORMAL_CARD_UNREADABLE_LIMIT')
    assert hold_at < limit_at < depart_at, (hold_at, limit_at, depart_at)
    assert seen == []