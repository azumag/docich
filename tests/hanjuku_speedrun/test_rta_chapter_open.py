"""A new chapter's first sortie starts without needless menus or a walk (g2059 2027-01-02, v2588)."""
import pytest

from docich.hanjuku_speedrun import hanjuku_policy as _policy  # noqa: F401  (installs the guards)
from docich.hanjuku_speedrun.hanjuku.flows import map as M
from docich.hanjuku_speedrun.hanjuku.flows import starter
from docich.hanjuku_speedrun.hanjuku.strategy import campaign
from docich.hanjuku_speedrun.hanjuku_screen import Screen

HOME = 'アルマムーン'


@pytest.fixture(autouse=True)
def chart(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


@pytest.mark.parametrize('episode, reads', [({'entered': True}, None), ({}, campaign.CHAPTER_NUMBER_READS)])
def test_the_number_is_read_only_when_the_save_did_not_prove_it(episode, reads):
    mem = {'chapter': 4, 'tick': 100, 'starter_party': {'chapter': 4, 'confirm_sent': True,
                                                       'selected': ['アルテミス'], **episode}}
    starter.step(Screen(lines=[], text='', kind='text', hand=None), mem, None)
    assert mem['chapter_transition_pending'] is True
    assert mem.get('chapter_number_unread') == reads


def test_the_party_remembers_that_the_save_advanced_the_chapter(monkeypatch):
    monkeypatch.setattr(starter, '_chapter_boss_finished', lambda *_a: True)
    mem = {'chapter': 3, 'tick': 100, 'chapter_end_save': {'chapter': 3, 'tick': 99}}
    assert starter._enter_next_chapter_after_save(mem) is True
    assert mem['chapter'] == 4
    assert starter._enter_next_chapter_after_save(mem) is False      # one save, one chapter


@pytest.mark.parametrize('saved, chapter, reads', [(True, 4, None), (False, 3, campaign.CHAPTER_NUMBER_READS)])
def test_from_the_save_through_the_party_to_the_first_map(monkeypatch, saved, chapter, reads):
    blank = Screen(lines=[], text='', kind='text', hand=None)
    mem = {'chapter': 3, 'tick': 100, **({'chapter_end_save': {'chapter': 3, 'tick': 99}} if saved else {})}
    with monkeypatch.context() as picker:
        picker.setattr(starter, '_chapter_boss_finished', lambda *_a: True)
        picker.setattr(starter, 'kind', lambda _screen: 'picker')
        picker.setattr(starter, 'rows', lambda *_a, **_k: None)
        starter.step(blank, mem, None)
    mem['starter_party'].update(confirm_sent=True, selected=['アルテミス'])
    starter.step(blank, mem, None)
    assert (mem['chapter'], mem.get('chapter_number_unread')) == (chapter, reads)


def _order():
    return {'step': 'A:1:M1', 'source': HOME, 'target': 'ビクトリア', 'cards': [], 'note': '', 'after': ()}


def _near(monkeypatch, *, cursor, hero=HOME, **extra):
    monkeypatch.setattr(M, '_hero_castle', lambda _mem: hero)
    order = _order()
    mem = {'chapter': 4, 'tick': 10, '_records': [], 'active': order['step'], 'cursor': cursor,
           'orders': {order['step']: 'pending'}, 'chart_plan': {'orders': [order]}, **extra}
    return mem, order, M._want_castle_jump(mem, order, HOME, M.chart.castles(4)[HOME])


def test_the_hero_castle_is_reached_by_select_from_beside_it(monkeypatch):
    mem, order, wanted = _near(monkeypatch, cursor=[502, 548])       # 07:05:02, read on the Y view
    assert wanted
    assert M._start_castle_jump(mem, order, HOME) == [M.pad('select')]


@pytest.mark.parametrize('case', [
    {'cursor': list(M.chart.castles(4)[HOME])},                      # already on it: A opens it
    {'cursor': [502, 548], 'hero': 'アルカ'},                         # SELECT would fly elsewhere
    {'cursor': [502, 548], 'hero_select_miss': {'A:1:M1': 9}},       # SELECT failed for this order
])
def test_otherwise_a_near_castle_is_walked_to(monkeypatch, case):
    assert not _near(monkeypatch, **case)[2]
