"""Speedrun: one visit to ちくじょう, with batched cursor steps and A (v2243)."""
import pytest
from docich.hanjuku_speedrun import hanjuku_policy as p
from docich.hanjuku_speedrun.hanjuku.flows import month as m
from docich.hanjuku_speedrun.hanjuku.state.regions import flow as _flow
from .test_hanjuku_continuous_chikujou import castle_list, memory, open_build, ID
from .test_hanjuku_multi_chikujou import HOME, OTHER, quote


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def buttons(actions):
    return [a['buttons'][0] for a in actions if a['type'] == 'pad']


def opened(gold=150):
    mem = memory(); mem.update(month='1-7', _run_identity=dict(ID))
    open_build(mem, gold)
    return mem


def test_a_castle_takes_two_looks_and_the_next_is_picked_from_the_same_list():
    mem = opened()
    assert buttons(p.month_sub_step(castle_list(150), mem)) == ['a']
    assert buttons(p.month_sub_step(quote(HOME, 150, 5), mem)) == ['a', 'a']
    # The result line was already closed: the debit is the receipt.
    assert buttons(p.month_sub_step(castle_list(145), mem)) == ['down', 'a']
    assert mem['shop']['chikujou_upgrades'][0]['castle'] == HOME
    assert _flow(mem)['month_sub']['chosen'] == OTHER


def test_an_unpaid_list_is_not_a_receipt():
    mem = opened()
    p.month_sub_step(castle_list(150), mem)
    p.month_sub_step(quote(HOME, 150, 5), mem)
    assert buttons(p.month_sub_step(castle_list(150), mem)) == ['b']
    assert not mem['shop'].get('chikujou_upgrades')


def test_a_neighbours_quote_is_accepted_as_that_castle():
    mem = opened()
    p.month_sub_step(castle_list(150), mem)
    assert buttons(p.month_sub_step(quote(OTHER, 150, 9), mem)) == ['a', 'a']
    assert _flow(mem)['month_sub']['chosen'] == OTHER


def test_a_level_lost_since_last_month_is_read_again():
    mem = opened()
    m._note_chikujou_max(mem, [HOME, OTHER])
    assert m._chikujou_known_max(mem) == [HOME, OTHER]
    mem['month'] = '1-8'            # an earthquake or a lost defence came between
    assert m._chikujou_known_max(mem) == []
    mem['chikujou_maxed'] = {'chapter': mem.get('chapter'), 'castles': [HOME]}   # v2243 state
    assert m._chikujou_known_max(mem) == []


def test_last_months_refusal_does_not_skip_this_months_list(monkeypatch):
    screen = castle_list(150)

    def skipped():
        mem = memory(); mem.update(month='1-8', _run_identity=dict(ID))
        shop = {'chikujou': 'check'}
        mem['chikujou_refused'] = {'castles': sorted(m._chikujou_candidates(mem)), 'skips': 0}
        m._month_chikujou(screen, mem, shop)
        return shop['chikujou'] == 'skipped' and mem['chikujou_refused']['skips'] == 1

    assert not skipped()
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    assert skipped()


def test_maxed_castles_are_remembered_only_while_held():
    mem = opened()
    m._note_chikujou_max(mem, [HOME, 'よその城'])
    assert m._chikujou_known_max(mem) == [HOME]
    mem['chapter'] = 2
    assert m._chikujou_known_max(mem) == []


def test_the_scroll_goes_straight_to_the_nearest_remaining_castle(monkeypatch):
    names = ['A', 'B', 'C', 'D', 'E', 'F', 'G']
    monkeypatch.setattr(m, '_chikujou_list_members', lambda mem: names)
    labels = {n: n for n in names}
    rows = [(168, 39 + 16 * i, n) for i, n in enumerate('ABCD')]
    count = m._chikujou_scroll_count
    assert count({}, labels, rows, rows[0], ['F', 'G'], 'down') == 5
    assert count({}, labels, rows, rows[3], ['E'], 'down') == 1
    assert buttons(m._chikujou_keys('down', 3)) == ['down'] * 3
