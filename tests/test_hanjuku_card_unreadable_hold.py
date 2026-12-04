"""docich#6102: an unreadable card list records a hold, a departure once."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich.hanjuku.flows import deploy  # noqa: E402
from docich.hanjuku.os_layer import readers  # noqa: E402
from docich.hanjuku.strategy.kit import NORMAL_CARD_UNREADABLE_LIMIT  # noqa: E402


class _Line:
    def __init__(self, y, cells, text=""):
        self.y = y
        self.cells = list(cells)
        self.text = text


class _Screen:
    def __init__(self, kind, lines=(), text="", hand=None):
        self.kind = kind
        self.lines = list(lines)
        self.text = text
        self.hand = hand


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


def _unreadable_card_select_memory():
    """The ch8 mechanical-order shape deploy_step needs to reach card_select."""
    step = 'A:rid12345:Mabcdef'
    order = {'step': step, 'purpose': 'attack', 'source': 'ながはま',
             'target': 'しまばら', 'general': 'ゼウス',
             'cards': ['イッテツーン', 'イッテツーン'], 'after': None,
             'note': '暫定: ゼウスでしまばらを攻撃'}
    return {'chapter': 8, 'month': '8-3', 'tick': 100, 'active': step,
            'variant': 'chart', '_records': [],
            'chart_plan': {'request_id': 'rid12345', 'source': 'mechanical',
                           'orders': [order]},
            'orders': {step: 'pending'}, 'picked': [],
            'captured': ['ながはま', 'しらかわ', 'まつやま'],
            'garrison': {'ながはま': ['どうし', 'ゼウス', 'キール']},
            'sorties': {}, 'launched_orders': {}}


def test_a_hold_is_not_recorded_as_a_departure(monkeypatch):
    """docich#6126: sub-limit readings record only the hold; the
    limit-reaching tick records only the departure (and reports the limit
    that actually fired, not the boss-kit CARD_UNREADABLE_LIMIT)."""
    seen = []
    _records(monkeypatch, seen)
    mem = _unreadable_card_select_memory()
    screen = _Screen('card_select')
    for _ in range(NORMAL_CARD_UNREADABLE_LIMIT - 1):
        deploy.deploy_step(screen, mem)
    events = [event for event, _ in seen]
    assert events.count('card_list_unreadable_hold') == NORMAL_CARD_UNREADABLE_LIMIT - 1
    assert 'card_list_unreadable_depart' not in events
    deploy.deploy_step(screen, mem)
    events = [event for event, _ in seen]
    assert events.count('card_list_unreadable_hold') == NORMAL_CARD_UNREADABLE_LIMIT - 1
    assert events.count('card_list_unreadable_depart') == 1
    depart = next(kwargs for event, kwargs in seen
                  if event == 'card_list_unreadable_depart')
    assert depart['observed_metric']['readings'] == NORMAL_CARD_UNREADABLE_LIMIT