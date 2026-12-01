"""docich#6044: a never-readable card panel must stop repeating the same cancel."""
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


def test_three_windows_make_the_wave_cardless():
    mem = _mem('21-12')
    for month in ('21-12', '22-1', '22-2'):
        _cycle(mem, month)
    # The third window's release (seen by the next mark) forces cards off.
    _cycle(mem, '22-3')

    assert mem['plan']['card_override']['A:x'] == []
    assert U._strikes(mem)['ながはま']['count'] >= U.CARDLESS_STRIKE_LIMIT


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
