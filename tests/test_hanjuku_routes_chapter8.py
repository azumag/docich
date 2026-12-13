"""#owner 2026-11-30: 第8話 あるまむーん から えど/しまばら/ひめじ への直行禁止。"""
from docich.hanjuku.strategy import orders, replan, routes

BLOCKED = (('あるまむーん', 'えど'),
           ('あるまむーん', 'しまばら'),
           ('あるまむーん', 'ひめじ'))
ALLOWED = (('あるまむーん', 'しらかわ'),
           ('あるまむーん', 'いちじょうだに'),
           ('あるまむーん', 'おかざき'),
           ('あるまむーん', 'ながはま'),
           ('しらかわ', 'えど'),
           ('いちじょうだに', 'しまばら'),
           ('おだわら', 'ひめじ'))


def _mem(**extra):
    mem = {'chapter': 8, 'month': '1-1', 'tick': 100,
           'captured': ['しらかわ', 'いちじょうだに', 'おだわら']}
    mem.update(extra)
    return mem


def test_the_three_direct_legs_are_refused():
    for source, target in BLOCKED:
        assert routes.allowed(_mem(), source, target) is False
        assert routes.transfer_allowed(_mem(), source, target) is False
        order = {'purpose': 'attack', 'target': target}
        assert routes.order_allowed(_mem(), order, source) is False
        move = {'purpose': 'move', 'target': target}
        assert routes.order_allowed(_mem(), move, source) is False


def test_the_relay_legs_stay_open():
    for source, target in ALLOWED:
        assert routes.allowed(_mem(), source, target) is True, (source, target)
    for source, target in ALLOWED[4:]:
        assert routes.transfer_allowed(_mem(), source, target) is True, (source, target)


def test_other_chapters_are_untouched():
    mem = {'chapter': 7, 'captured': ['あるまむーん', 'しらかわ']}
    assert routes.allowed(mem, 'あるまむーん', 'えど') is True
    assert routes.transfer_allowed(mem, 'あるまむーん', 'えど') is True


def test_the_order_readiness_gate_rejects_a_blocked_leg():
    mem = _mem(orders={'8-A1': 'pending'})
    order = {'step': '8-A1', 'purpose': 'attack', 'source': 'あるまむーん',
             'target': 'えど', 'general': 'ココット', 'cards': [], 'after': None}
    assert orders._ready(order, mem) is False
    order['target'] = 'おかざき'
    assert orders._ready(dict(order), _mem(orders={'8-A1': 'pending'})) is True


def test_legs_constrained_covers_chapter_eight_only():
    assert routes.legs_constrained(8) is True
    assert routes.legs_constrained(9) is True
    assert routes.legs_constrained(7) is False
