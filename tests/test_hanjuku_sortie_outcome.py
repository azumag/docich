"""Owner 2026-11-05: track each sortie's win/loss/retreat by diff.

The record used to stay 'en_route' after a defeat, so the left status chart
kept showing a march that was already over and the ledger never closed it.
"""
from docich.hanjuku.flows import battle
from docich.hanjuku.state.regions import flow as _flow, world as _world


def memory(ally_hp, enemy_hp, castle='ボス', target='ボス', side='attack', retreat=False):
    cur = {'ally': 'ペコリーノ', 'enemy': 'ハードロボ', 'castle': castle,
           'side': side, 'step': 'A:x:M1', 'ally_hp': ally_hp, 'enemy_hp': enemy_hp,
           'away': 1, 'card_consumption_complete': True,
           'cards_used': [], 'cards_selected': []}
    if retreat:
        cur['hero_retreat'] = {'selected': True}
    return {
        'chapter': 6, 'tick': 1000, '_records': [], 'orders': {'A:x:M1': 'launched'},
        'garrison': {'アルマムーン': ['ペコリーノ']},
        'world': {'sorties': {'A:x:M1': {'general': 'ペコリーノ', 'source': 'アルマムーン',
                               'target': target, 'status': 'en_route', 'tick': 900}}},
        'battle': cur,
    }


def outcomes(mem):
    return [r for r in mem.get('_records', []) if r['decision'] == 'sortie_outcome']


def test_a_loss_at_the_target_closes_the_sortie():
    mem = memory(0, 500)
    battle.battle_end(mem, 'field')
    assert 'A:x:M1' not in (_world(mem).get('sorties') or {})
    assert mem['sortie_history'][-1]['outcome'] == 'lost'
    assert outcomes(mem)


def test_a_loss_at_the_target_clears_launch_priority_artifacts():
    mem = memory(0, 500)
    step = 'A:x:M1'
    mem['sortie_launch_pending'] = step
    _flow(mem)['launch_probe'] = {step: {'general': 'ペコリーノ', 'source': 'アルマムーン',
                                         'target': 'ボス', 'reads': 1}}
    _flow(mem)['sortie_attempt'] = {'step': step, 'target_seen': True,
                                    'confirmation_tick': 900, 'interrupted': True}
    battle.battle_end(mem, 'field')
    assert 'sortie_launch_pending' not in mem
    assert step not in (_flow(mem).get('launch_probe') or {})
    assert 'sortie_attempt' not in _flow(mem)


def test_a_retreat_is_tracked_as_retreated():
    mem = memory(20, 500, retreat=True)
    battle.battle_end(mem, 'field')
    assert 'A:x:M1' not in (_world(mem).get('sorties') or {})
    assert mem['sortie_history'][-1]['outcome'] == 'retreated'


def test_a_win_at_the_target_closes_the_sortie_as_won():
    mem = memory(30, 0)
    battle.battle_end(mem, 'field')
    assert 'A:x:M1' not in (_world(mem).get('sorties') or {})
    assert mem['sortie_history'][-1]['outcome'] == 'won'


def test_a_win_returns_only_the_unused_launched_cards_to_field_stock():
    mem = memory(30, 0)
    step = 'A:x:M1'
    mem['card_stock'] = {'ファバード': 94, 'ゼンマイン': 83, 'イッテツーン': 97}
    mem['kit_spent'] = {step: ['ゼンマイン', 'イッテツーン']}
    mem['world']['launched_orders'] = {
        step: {'general': 'ペコリーノ', 'cards': ['ファバード', 'ゼンマイン', 'イッテツーン'], 'departure_binding': {'cards': ['ファバード', 'ゼンマイン', 'イッテツーン']}}}
    mem['battle']['cards_used'] = ['ゼンマイン', 'イッテツーン']
    mem['battle']['cards_selected'] = ['ゼンマイン', 'イッテツーン']
    battle.battle_end(mem, 'field')
    assert mem['card_stock'] == {'ファバード': 95, 'ゼンマイン': 83, 'イッテツーン': 97}
    metric = outcomes(mem)[-1]['observed_metric']
    assert metric['cards_returned'] == ['ファバード']
    assert metric['card_stock_credit'] == {'ファバード': 1}
    assert metric['card_stock_after'] == {'ファバード': 95}


def test_a_win_returns_duplicate_unused_copies_as_a_multiset():
    mem = memory(30, 0)
    step = 'A:x:M1'
    mem['card_stock'] = {'ファバード': 97}
    mem['kit_spent'] = {step: ['ファバード']}
    mem['world']['launched_orders'] = {
        step: {'general': 'ペコリーノ', 'cards': ['ファバード', 'ファバード', 'ゼンマイン'], 'departure_binding': {'cards': ['ファバード', 'ファバード', 'ゼンマイン']}}}
    battle.battle_end(mem, 'field')
    assert mem['card_stock']['ファバード'] == 98
    assert 'ゼンマイン' not in mem['card_stock']
    assert outcomes(mem)[-1]['observed_metric']['cards_returned'] == ['ファバード', 'ゼンマイン']


def test_a_loss_does_not_book_unmeasured_card_returns():
    mem = memory(0, 500)
    step = 'A:x:M1'
    mem['card_stock'] = {'ファバード': 94}
    mem['world']['launched_orders'] = {
        step: {'general': 'ペコリーノ', 'cards': ['ファバード'], 'departure_binding': {'cards': ['ファバード']}}}
    battle.battle_end(mem, 'field')
    assert mem['card_stock'] == {'ファバード': 94}
    assert 'cards_returned' not in outcomes(mem)[-1]['observed_metric']


def test_a_win_without_a_departure_receipt_does_not_credit_planned_cards():
    mem = memory(30, 0)
    step = 'A:x:M1'
    mem['card_stock'] = {'ファバード': 94}
    mem['world']['launched_orders'] = {
        step: {'general': 'ペコリーノ', 'cards': ['ファバード']}}
    battle.battle_end(mem, 'field')
    assert mem['card_stock'] == {'ファバード': 94}
    assert 'cards_returned' not in outcomes(mem)[-1]['observed_metric']


def test_a_road_battle_leaves_the_march_running():
    # A field encounter at another castle is not the end of the sortie.
    mem = memory(0, 500, castle='トウトウ')
    battle.battle_end(mem, 'field')
    assert 'A:x:M1' in (_world(mem).get('sorties') or {})
