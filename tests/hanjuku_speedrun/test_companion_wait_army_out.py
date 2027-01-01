"""Chapter 9: no companion wait runs while the army is out at the boss (v2562).

g2025 2027-01-01 08:56:54-09:00:48: everybody was on the way to the moving boss
or fighting him, and the wait for a companion at イデ！ ran out.
"""
import pytest

from docich.hanjuku_speedrun import hanjuku_policy as _policy  # noqa: F401  (installs the guards)
from docich.hanjuku_speedrun.hanjuku.strategy import orders

ORDER = {'step': '9-B1', 'target': 'ボス'}
BOUND = orders.BOSS_COMPANION_SOURCE_WAIT_TICKS


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _mem(chapter=9, status='en_route', target='ボス'):
    return {'chapter': chapter, 'tick': 0, '_records': [], 'captured': ['イソ', 'イデ！'],
            'world': {'sorties': {'a': {'general': 'セミヨン', 'source': 'イデ！', 'target': target,
                                        'status': status, 'tick': 0}}}}


def _expires_at(mem, limit=3 * BOUND):
    for tick in range(0, limit, 5):
        mem['tick'] = tick
        if orders._boss_companion_source_wait_expired(mem, ORDER):
            return tick


def test_the_wait_does_not_start_while_somebody_marches_on_the_boss():
    mem = _mem()
    assert _expires_at(mem) is None
    assert not mem['boss_companion_source_wait'] and not mem['_records']


def test_it_counts_in_full_once_every_march_has_ended():
    mem = _mem()
    assert _expires_at(mem, BOUND) is None
    mem['world']['sorties']['a']['status'] = 'overdue'
    started = mem['tick']
    for tick in range(started, started + 2 * BOUND, 5):
        mem['tick'] = tick
        if orders._boss_companion_source_wait_expired(mem, ORDER):
            break
    assert tick == started + BOUND


@pytest.mark.parametrize('mem', [_mem(chapter=2), _mem(status='overdue'), _mem(target='イデ！')])
def test_other_chapters_and_other_marches_wait_as_before(mem):
    assert _expires_at(mem) == BOUND
