"""A refused ordinary march holds neither the hero nor an arrival read (v2559).

g2025 2027-01-01 06:55-07:02, chapter 9: オオキク listed only どうし, so an
ordinary march to ナッテ was refused. The refusal also held his own move and the
read of the five generals walking there, and the plan opened ハヤク, whose three
generals never march, 15 times.
"""
import pytest

from docich.hanjuku_speedrun import hanjuku_policy as _policy  # noqa: F401  (installs the guards)
from docich.hanjuku_speedrun.hanjuku.flows import sortie_retry_guard as guard
from docich.hanjuku_speedrun.hanjuku.strategy import corridor

KEPT = ['エピィ', 'ランプータン', 'バゲット']


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _mem(garrison):
    return {'chapter': 9, 'tick': 40344, 'month': '6-4', '_records': [],
            'captured': ['ハヤク', 'タオ', 'サヌト', 'オシロガ', 'ドンドン', 'オオキク', 'ナッテ', 'シマウ'],
            'world': {'garrison': garrison, 'sorties': {}}, 'plan': {'orders': {}}}


def _march(step, **extra):
    return {'step': step, 'general': '—', 'source': 'オオキク', 'target': 'ナッテ',
            'purpose': 'move', 'cards': [], 'after': None, **extra}


def _refused():
    mem = _mem({'オオキク': ['どうし']})
    guard.note_cancel(mem, _march('I:c9:オオキク>ナッテ:4'), 'hero_move_refused')
    return mem


def test_the_refused_march_itself_stays_held():
    assert guard._equivalent_cancel_suppressed(_march('I:c9:オオキク>ナッテ:5'), _refused())


@pytest.mark.parametrize('order', [
    _march('I:c9:オオキク>ナッテ:h0', corridor_hero=True),
    _march('A:61bf792e:M2fe150', general='どうし'),
    _march('A:61bf792e:Mce8fdb', arrival_receipt=True),
])
def test_the_hero_and_the_arrival_read_are_free(order):
    mem = _refused()
    assert not guard._equivalent_cancel_suppressed(order, mem)
    assert guard._equivalent_cancel_suppressed(_march('I:c9:オオキク>ナッテ:5'), mem)


def test_another_refusal_still_holds_the_hero():
    mem = _mem({'オオキク': ['どうし']})
    guard.note_cancel(mem, _march('I:c9:オオキク>ナッテ:4'), 'hero_sortie_forbidden')
    assert guard._equivalent_cancel_suppressed(_march('I:c9:オオキク>ナッテ:h0', corridor_hero=True), mem)


def test_a_castle_of_kept_generals_stays_drained():
    mem = _mem({'ハヤク': KEPT})
    corridor.mark_drained(mem, 'ハヤク', 'empty')
    assert corridor._drained(mem, 'ハヤク', 'move')
    assert corridor._drained(mem, 'ハヤク', 'move')


@pytest.mark.parametrize('movers', [['ヴィーナス'], ['ヴィーナス', 'ブレッツェル']])
def test_a_castle_with_somebody_to_send_is_not_drained(movers):
    mem = _mem({'ハヤク': [*KEPT, *movers]})
    corridor.mark_drained(mem, 'ハヤク', 'empty')
    assert not corridor._drained(mem, 'ハヤク', 'move')


@pytest.mark.parametrize('names, purpose, drained', [
    (['どうし', *KEPT], 'attack', True),
    (['どうし', *KEPT], 'move', False),
    (['どうし', 'ヴィーナス', *KEPT], 'attack', True),     # one alone does not attack
    (['どうし', 'ヴィーナス', *KEPT], 'move', False),
    (['どうし', 'ヴィーナス', 'ブレッツェル', *KEPT], 'attack', False),
])
def test_the_hero_castle_counts_only_generals_who_march(names, purpose, drained):
    mem = _mem({'ハヤク': names})
    corridor.mark_drained(mem, 'ハヤク', 'hero')
    assert corridor._drained(mem, 'ハヤク', purpose) is drained
