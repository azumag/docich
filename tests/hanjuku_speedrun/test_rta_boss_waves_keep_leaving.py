"""A cut sortie or a fallen general must not stop the other boss waves (v2327).

g1841 2026-12-25 23:12-23:30: about sixteen generals stood in ヘリオポリス.
"""
import pytest

from docich.hanjuku_speedrun.hanjuku.flows import house
from docich.hanjuku_speedrun.hanjuku.flows import map as map_flow
from docich.hanjuku_speedrun.hanjuku.judgment import battle as judgment
from docich.hanjuku_speedrun.hanjuku_screen import Screen


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def cancelled(general, outcome='cancelled_unsent'):
    mem = {'tick': 100, 'gold': 500, '_records': [],
           'world': {'garrison': {'ヘリオポリス': ['キッシュ', 'ジェラート']}}}
    house._tally_sortie_attempt(mem, 'ボス', 'attack', outcome,
                                house._sortie_state_sig(mem, 'ヘリオポリス', general))
    mem['tick'] = 110
    return mem


def held(mem, general):
    return house._sortie_retry_hold(mem, 'ボス', 'attack',
                                    house._sortie_state_sig(mem, 'ヘリオポリス', general))


def test_a_cancel_holds_only_the_same_general(monkeypatch):
    mem = cancelled('キッシュ')
    assert held(mem, 'キッシュ') and held(mem, 'ジェラート') is None
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    assert held(cancelled('キッシュ'), 'ジェラート')


def test_a_sortie_cut_by_an_attack_is_not_a_cancel():
    assert held(cancelled('キッシュ', 'interrupted_by_battle'), 'キッシュ') is None


def test_the_next_order_leaves_while_the_cancelled_one_waits(monkeypatch):
    mem = cancelled('キッシュ')
    orders = [{'step': s, 'target': 'ボス', 'purpose': 'attack', 'source': 'ヘリオポリス', 'general': g}
              for s, g in (('a', 'キッシュ'), ('b', 'キッシュ'), ('c', 'ジェラート'))]
    monkeypatch.setattr(map_flow, 'next_order', lambda mem, skip=(): next(
        (o for o in orders if o['step'] not in skip), None))
    monkeypatch.setattr(map_flow, '_source', lambda o, mem: o['source'])
    monkeypatch.setattr(map_flow, '_sortie_general', lambda o, mem: o['general'])
    assert map_flow._unheld_order(mem, 'a')['step'] == 'c'
    orders.pop()
    assert map_flow._unheld_order(mem, 'a') is None


def test_one_walk_answers_for_every_fallen_general():
    def march(general):
        return {'general': general, 'target': 'ボス', 'status': 'en_route', 'tick': 100}
    seen = ['カイン', 'キッシュ', 'グリッシーニ', 'サフラン', 'ジェラート',
            'ブリオッシュ', 'ミルフィーユ', 'レオンハルト', 'カミュ']
    mem = {'chapter': 12, 'tick': 2000, '_records': [],
           'world': {'sorties': {'a': march('ミュスカデ'), 'b': march('ラビオリ'), 'c': march('キッシュ')}},
           'general_jump': {'general': 'ミュスカデ', 'phase': 'list', 'seen': seen, 'total': 9,
                            'scrolls': map_flow.GENERAL_JUMP_SCROLL_LIMIT}}
    map_flow._end_general_jump(Screen([], None, '', kind='general_list'), mem, 'general_missing')
    assert map_flow._general_jump_skip_active(mem, 'ミュスカデ', 2300)
    assert map_flow._general_jump_skip_active(mem, 'ラビオリ', 2300)
    assert not map_flow._general_jump_skip_active(mem, 'キッシュ', 2300)


@pytest.mark.parametrize('entry_tick, side, castle', [(1000, 'defense', 'ヘリオポリス'), (4990, 'attack', 'ボス')])
def test_a_defender_is_not_booked_on_his_old_boss_entry(entry_tick, side, castle):
    mem = {'chapter': 12, 'tick': 5004, 'captured': ['ヘリオポリス'], '_records': [],
           'defense_seen': {'ヘリオポリス': 5000},
           'plan': {'attack': {'castle': 'ヘリオポリス', 'side': 'defense', 'general': None}},
           'world': {'boss_entry_last': {'ブラウニー': {
               'general': 'ブラウニー', 'castle': 'ボス', 'side': 'attack', 'step': 'x',
               'entry_evidence': 'measured_boss_entry', 'tick': entry_tick}}}}
    context = judgment._battle_context(mem, 'ブラウニー')
    assert (context['side'], context['castle']) == (side, castle)
