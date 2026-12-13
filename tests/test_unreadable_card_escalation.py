"""Repeated unreadable-card windows stay diagnostic and never force a cardless wave."""
from docich.hanjuku.strategy import unreadable_card_block as U


def _mem(month):
    return {'chapter': 8, 'month': month, 'tick': 100,
            'plan': {'orders': {}, 'active': None},
            'card_stock': {'バルムンク': 1}}


def _mark(mem, source='ながはま', step='A:x'):
    order = {'step': step, 'purpose': 'retake', 'source': source,
             'target': 'まつやま', 'cards': ['バルムンク']}
    U.mark(mem, order, source=source, cards=['バルムンク'], step=step)
    return order


def _cycle(mem, month):
    mem['month'] = month
    _mark(mem)
    return U.expire(mem)


def test_repeated_windows_never_make_the_wave_cardless():
    mem = _mem('21-12')
    for month in ('21-12', '22-1', '22-2', '22-3'):
        _cycle(mem, month)

    # docich#6789: repetition is diagnostic evidence only. Forcing the wave
    # cardless recreates the very inventory-positive cardless sortie that the
    # guard exists to prevent, so no automatic empty override is written.
    assert 'card_override' not in mem['plan']
    assert U._strikes(mem)['ながはま']['count'] >= 3


def test_two_windows_keep_the_planned_kit():
    mem = _mem('21-12')
    for month in ('21-12', '22-1'):
        _cycle(mem, month)

    assert 'card_override' not in mem['plan']


def test_a_new_chapter_resets_the_strikes():
    mem = _mem('21-12')
    for month in ('21-12', '22-1', '22-2', '22-3'):
        _cycle(mem, month)
    mem['chapter'] = 9
    _cycle(mem, '1-1')
    assert U._strikes(mem)['ながはま']['count'] == 1
