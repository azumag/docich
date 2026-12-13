"""docich#6072: a paid refill must settle once the pending window is spent."""
from docich.hanjuku.flows import shop
from docich.hanjuku.strategy import economy


def _receipt(**over):
    receipt = {'status': 'pending', 'key': '1-7', 'qty': 3,
               'gold_before': 100, 'pending_observations': 0}
    receipt.update(over)
    return receipt


class _Screen:
    def __init__(self, header, kind='text'):
        self.header = header
        self.kind = kind
        self.text = ''
        self.hand = None
        self.selected = None


def test_a_paid_refill_settles_when_the_menu_never_becomes_ready(monkeypatch):
    monkeypatch.setattr(shop, 'month_menu_ready', lambda screen: False)
    mem = {'month': '1-7', 'shop': {'soldier_receipt': _receipt()},
           'chapter': 1, 'tick': 5}
    # gold_before - gold == qty -> paid, but the menu is never ready.
    screen = _Screen({'gold': 97, 'year': 1, 'month': 7})

    for _ in range(economy.SOLDIER_RECEIPT_PENDING_LIMIT - 1):
        shop._observe_soldier_receipt(screen, mem)
        assert mem['shop']['soldier_receipt']['status'] == 'pending'

    shop._observe_soldier_receipt(screen, mem)
    assert mem['shop']['soldier_receipt']['status'] == 'paid'


def test_an_unpaid_refill_still_settles_as_unverified(monkeypatch):
    monkeypatch.setattr(shop, 'month_menu_ready', lambda screen: False)
    mem = {'month': '1-7', 'shop': {'soldier_receipt': _receipt()},
           'chapter': 1, 'tick': 5}
    screen = _Screen({'gold': 100, 'year': 1, 'month': 7})

    for _ in range(economy.SOLDIER_RECEIPT_PENDING_LIMIT):
        shop._observe_soldier_receipt(screen, mem)
    assert mem['shop']['soldier_receipt']['status'] == 'unverified'
