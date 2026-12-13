"""docich#5983: a zero ally HP at battle_start is a failed read, not a wound."""
from docich.hanjuku.flows import battle as B
from docich.hanjuku.state.regions import world as _world


def _mem(known=None):
    mem = {'chapter': 8, 'tick': 100, '_records': []}
    if known is not None:
        _world(mem)['general_hp'] = {'カシュー': known}
    return mem


def test_a_measured_hp_passes_through():
    assert B._battle_start_ally_hp(_mem(), 'カシュー', 27) == (27, False)


def test_a_zero_reading_uses_the_last_measured_hp():
    hp, unread = B._battle_start_ally_hp(_mem({'hp': 24, 'max': 40, 'tick': 90}), 'カシュー', 0)
    assert (hp, unread) == (24, True)


def test_a_zero_reading_without_history_stays_unread():
    assert B._battle_start_ally_hp(_mem(), 'カシュー', 0) == (None, True)


def test_a_negative_reading_is_unread_too():
    assert B._battle_start_ally_hp(_mem(), 'カシュー', -3) == (None, True)


def test_an_unreadable_panel_value_stays_unread():
    assert B._battle_start_ally_hp(_mem(), 'カシュー', None) == (None, False)


def test_a_stale_zero_history_does_not_become_a_reading():
    hp, unread = B._battle_start_ally_hp(_mem({'hp': 0, 'max': 40, 'tick': 90}), 'カシュー', 0)
    assert (hp, unread) == (None, True)
