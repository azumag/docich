"""Chapter 9 rear probes must not starve a ready front attack."""
import copy

import pytest

from docich import hanjuku_chart as chart
from docich import hanjuku_chart_adjust as chart_adjust
from docich.hanjuku import orchestrator  # noqa: F401
from docich.hanjuku.strategy import corridor, routes
from docich.hanjuku.strategy import orders as order_selection

ROAD = chart.corridor(9)
SUPPLY, REAR, FRONT, TARGET = 'ナッテ', 'シマウ', 'カラ', 'イソ'
OWNED = ROAD[:ROAD.index(FRONT) + 1]
HOME = chart.home_castle(9)
MONTH = '23-5'
TICK = 5000


@pytest.fixture(autouse=True)
def mechanical(monkeypatch):
    monkeypatch.delenv(chart.SPEEDRUN_CHART_ENV, raising=False)


def _mem(**extra):
    """The g1502 shape: カラ holds the hero plus four attackers for イソ."""
    full = {castle: [] for castle in OWNED}
    full[FRONT] = [chart.HERO, 'リーキ']
    partial = [chart.HERO, 'リーキ', 'ベーグル', 'シナモン', 'マフィン']
    mem = {
        'chapter': 9,
        'tick': TICK,
        'month': MONTH,
        'captured': [castle for castle in OWNED if castle != HOME],
        'lost': [],
        'orders': {},
        'garrison': full,
        'world': {
            'garrison': full,
            'garrison_tick': {FRONT: TICK - 300},
            'garrison_partial': {FRONT: partial},
            'garrison_partial_tick': {FRONT: TICK - 50},
            'sorties': {},
            'launched_orders': {},
        },
        'defense_seen': {FRONT: TICK - 50},
        'sortie_history': [
            {'target': TARGET, 'outcome': 'lost', 'enemy_hp': 40, 'tick': TICK - 100},
        ],
        corridor.DRAINED: {
            castle: {'kind': 'empty', 'tick': TICK - 4000, 'month': MONTH}
            for castle in OWNED if castle != FRONT
        },
        '_records': [],
    }
    mem.update(extra)
    return mem


def _next_order(mem):
    with chart.map_context(mem):
        return order_selection.next_order(mem)


def _arrival_due(mem):
    step = f'{corridor.PREFIX}{SUPPLY}>{REAR}:90'
    mem['route_probe_read_tick'] = {REAR: TICK - routes.PROBE_INTERVAL - 1}
    mem['world']['sorties'][step] = {
        'general': 'キャロット', 'source': SUPPLY, 'target': REAR,
        'purpose': 'move', 'status': 'en_route', 'tick': TICK - 10,
    }


def _roster_read_due(mem):
    mem['roster_read_due'] = {REAR: TICK}


def _unaccounted_drained(mem):
    mem['country_general_count'] = {'count': 32, 'scope': [9, MONTH]}


def _minted_probe(mem):
    order = {
        'step': f'{corridor.PREFIX}{REAR}>{FRONT}:91',
        'general': chart_adjust.PROBE_GENERAL,
        'source': REAR,
        'target': FRONT,
        'cards': [],
        'after': None,
        'purpose': 'move',
        'source_probe': True,
        'corridor': True,
        'note': f'第9話: {TARGET}の手前{FRONT}へ{REAR}から最大{corridor.SQUAD}人移動',
    }
    mem[corridor.PROBE] = {
        'month': MONTH,
        'mint_tick': TICK,
        'mint_order': copy.deepcopy(order),
    }


PROBE_CASES = {
    'arrival_due': _arrival_due,
    'roster_read_due': _roster_read_due,
    'unaccounted_drained': _unaccounted_drained,
    'minted_probe': _minted_probe,
}


@pytest.mark.parametrize('case', sorted(PROBE_CASES))
def test_ready_front_attack_precedes_rear_probe(case):
    mem = _mem()
    PROBE_CASES[case](mem)

    with chart.map_context(mem):
        plan = corridor.orders(mem)
    assert len(plan) >= 2
    assert (plan[0]['source'], plan[0]['target'], plan[0]['purpose']) == (FRONT, TARGET, 'attack')
    assert any(
        order.get('source_probe') is True and order.get('purpose') == 'move'
        for order in plan[1:]
    ), f'{case} must still schedule a rear probe behind the ready attack'

    picked = _next_order(mem)

    assert picked is not None
    assert (picked['source'], picked['target'], picked['purpose']) == (FRONT, TARGET, 'attack')


def test_probe_still_leads_when_the_front_has_no_attack():
    mem = _mem()
    mem['world']['garrison'][FRONT] = [chart.HERO]
    mem['world']['garrison_tick'][FRONT] = TICK - 50
    mem['world']['garrison_partial'].pop(FRONT, None)
    mem['world']['garrison_partial_tick'].pop(FRONT, None)
    _arrival_due(mem)

    picked = _next_order(mem)

    assert picked is not None
    assert (picked['source'], picked['target'], picked['purpose']) == (REAR, FRONT, 'move')


def test_probe_falls_back_when_the_front_attack_is_not_ready():
    """The pair wait mints no attack candidate; the receipt probe must still run."""
    mem = _mem()
    mem['world']['garrison'][FRONT] = [chart.HERO, 'リーキ', 'ベーグル']
    mem['world']['garrison_tick'][FRONT] = TICK - 50
    mem['world']['garrison_partial'].pop(FRONT, None)
    mem['world']['garrison_partial_tick'].pop(FRONT, None)
    _arrival_due(mem)

    picked = _next_order(mem)

    assert picked is not None
    assert (picked['source'], picked['target'], picked['purpose']) == (REAR, FRONT, 'move')
