"""Owner 2026-11-05: track each sortie's win/loss/retreat by diff.

The record used to stay 'en_route' after a defeat, so the left status chart
kept showing a march that was already over and the ledger never closed it.
"""
from copy import deepcopy

from docich.hanjuku.flows import battle
from docich.hanjuku.state.regions import flow as _flow, world as _world

STEP = 'A:x:M1'
ALLY = 'ペコリーノ'
SOURCE = 'アルマムーン'


def memory(ally_hp, enemy_hp, castle='ボス', target='ボス', side='attack', retreat=False):
    cur = {'ally': ALLY, 'enemy': 'ハードロボ', 'castle': castle,
           'side': side, 'step': STEP, 'ally_hp': ally_hp, 'enemy_hp': enemy_hp,
           'away': 1, 'card_consumption_complete': True,
           'cards_used': [], 'cards_selected': []}
    if retreat:
        cur['hero_retreat'] = {'selected': True}
    return {
        'chapter': 6, 'tick': 1000, '_records': [], 'orders': {STEP: 'launched'},
        'garrison': {SOURCE: [ALLY]},
        'world': {'sorties': {STEP: {'general': ALLY, 'source': SOURCE,
                               'target': target, 'status': 'en_route', 'tick': 900}}},
        'battle': cur,
    }


def receipt(cards, general=ALLY, source=SOURCE, confirm_tick=900):
    return {'step': STEP, 'general': general, 'source': source,
            'confirm_tick': confirm_tick, 'cards': list(cards)}


def bind_receipt(mem, cards, general=ALLY, source=SOURCE, confirm_tick=900, *, snapshot=True):
    binding = receipt(cards, general, source, confirm_tick)
    sortie = _world(mem)['sorties'][STEP]
    sortie['departure_binding'] = deepcopy(binding)
    sortie['confirmation_tick'] = confirm_tick
    if snapshot:
        mem['world']['launched_orders'] = {
            STEP: {'general': general, 'source': source, 'cards': list(cards),
                   'departure_binding': deepcopy(binding)}}
    return binding


def outcomes(mem):
    return [r for r in mem.get('_records', []) if r['decision'] == 'sortie_outcome']


def test_a_loss_at_the_target_closes_the_sortie():
    mem = memory(0, 500)
    battle.battle_end(mem, 'field')
    assert STEP not in (_world(mem).get('sorties') or {})
    assert mem['sortie_history'][-1]['outcome'] == 'lost'
    assert outcomes(mem)


def test_a_loss_at_the_target_clears_launch_priority_artifacts():
    mem = memory(0, 500)
    mem['sortie_launch_pending'] = STEP
    _flow(mem)['launch_probe'] = {STEP: {'general': ALLY, 'source': SOURCE,
                                         'target': 'ボス', 'reads': 1}}
    _flow(mem)['sortie_attempt'] = {'step': STEP, 'target_seen': True,
                                    'confirmation_tick': 900, 'interrupted': True}
    battle.battle_end(mem, 'field')
    assert 'sortie_launch_pending' not in mem
    assert STEP not in (_flow(mem).get('launch_probe') or {})
    assert 'sortie_attempt' not in _flow(mem)


def test_a_retreat_is_tracked_as_retreated():
    mem = memory(20, 500, retreat=True)
    battle.battle_end(mem, 'field')
    assert STEP not in (_world(mem).get('sorties') or {})
    assert mem['sortie_history'][-1]['outcome'] == 'retreated'


def test_a_win_at_the_target_closes_the_sortie_as_won():
    mem = memory(30, 0)
    battle.battle_end(mem, 'field')
    assert STEP not in (_world(mem).get('sorties') or {})
    assert mem['sortie_history'][-1]['outcome'] == 'won'


def test_a_win_returns_only_the_unused_launched_cards_to_field_stock():
    mem = memory(30, 0)
    mem['card_stock'] = {'ファバード': 94, 'ゼンマイン': 83, 'イッテツーン': 97}
    mem['kit_spent'] = {STEP: ['ゼンマイン', 'イッテツーン']}
    bind_receipt(mem, ['ファバード', 'ゼンマイン', 'イッテツーン'])
    mem['battle']['cards_used'] = ['ゼンマイン', 'イッテツーン']
    mem['battle']['cards_selected'] = ['ゼンマイン', 'イッテツーン']
    battle.battle_end(mem, 'field')
    assert mem['card_stock'] == {'ファバード': 95, 'ゼンマイン': 83, 'イッテツーン': 97}
    metric = outcomes(mem)[-1]['observed_metric']
    assert metric['cards_returned'] == ['ファバード']
    assert metric['card_stock_before'] == {'ファバード': 94}
    assert metric['card_stock_credit'] == {'ファバード': 1}
    assert metric['card_stock_uncredited'] == {}
    assert metric['card_stock_after'] == {'ファバード': 95}
    audit = metric['card_return_audit']
    assert audit['receipt_confirm_tick'] == 900
    assert audit['carried_counts'] == {'ファバード': 1, 'ゼンマイン': 1, 'イッテツーン': 1}
    assert audit['ledger_counts'] == {'ゼンマイン': 1, 'イッテツーン': 1}
    assert audit['spent_counts'] == {'ゼンマイン': 1, 'イッテツーン': 1}
    assert audit['missing_cards'] == []


def test_a_win_returns_duplicate_unused_copies_as_a_multiset():
    mem = memory(30, 0)
    mem['card_stock'] = {'ファバード': 97}
    mem['kit_spent'] = {STEP: ['ファバード']}
    bind_receipt(mem, ['ファバード', 'ファバード', 'ゼンマイン'])
    battle.battle_end(mem, 'field')
    assert mem['card_stock']['ファバード'] == 98
    assert 'ゼンマイン' not in mem['card_stock']
    metric = outcomes(mem)[-1]['observed_metric']
    assert metric['cards_returned'] == ['ファバード', 'ゼンマイン']
    assert metric['card_stock_before'] == {'ファバード': 97, 'ゼンマイン': None}
    assert metric['card_stock_uncredited'] == {'ゼンマイン': 1}


def test_retrying_the_same_physical_copy_does_not_consume_its_namesake():
    mem = memory(30, 0)
    mem['card_stock'] = {'ゼンマイン': 97}
    mem['kit_spent'] = {STEP: ['ゼンマイン']}
    bind_receipt(mem, ['ゼンマイン', 'ゼンマイン'])
    mem['battle'].update(cards_selected=['ゼンマイン', 'ゼンマイン'],
                         cards_retry_selected=['ゼンマイン'],
                         cards_used=['ゼンマイン'])
    battle.battle_end(mem, 'field')
    assert mem['card_stock']['ゼンマイン'] == 98
    assert outcomes(mem)[-1]['observed_metric']['cards_returned'] == ['ゼンマイン']


def test_confirmed_and_unconfirmed_rows_for_the_same_retry_copy_are_not_double_counted():
    mem = memory(30, 0)
    mem['card_stock'] = {'ゼンマイン': 97}
    mem['kit_spent'] = {STEP: ['ゼンマイン']}
    bind_receipt(mem, ['ゼンマイン', 'ゼンマイン'])
    mem['battle'].update(cards_selected=['ゼンマイン', 'ゼンマイン'],
                         cards_retry_selected=['ゼンマイン'],
                         cards_used=['ゼンマイン'],
                         cards_unclassified=['ゼンマイン'])
    battle.battle_end(mem, 'field')
    assert mem['card_stock']['ゼンマイン'] == 98
    assert outcomes(mem)[-1]['observed_metric']['cards_returned'] == ['ゼンマイン']


def test_distinct_namesake_copy_selections_are_separate_spent_episodes():
    mem = memory(30, 0)
    mem['card_stock'] = {'ゼンマイン': 97}
    mem['kit_spent'] = {STEP: ['ゼンマイン', 'ゼンマイン']}
    bind_receipt(mem, ['ゼンマイン', 'ゼンマイン'])
    mem['battle'].update(cards_selected=['ゼンマイン', 'ゼンマイン'],
                         cards_used=['ゼンマイン'],
                         cards_unclassified=['ゼンマイン'])
    battle.battle_end(mem, 'field')
    assert mem['card_stock'] == {'ゼンマイン': 97}
    assert 'cards_returned' not in outcomes(mem)[-1]['observed_metric']


def test_a_loss_does_not_book_unmeasured_card_returns():
    mem = memory(0, 500)
    mem['card_stock'] = {'ファバード': 94}
    bind_receipt(mem, ['ファバード'])
    battle.battle_end(mem, 'field')
    assert mem['card_stock'] == {'ファバード': 94}
    assert 'cards_returned' not in outcomes(mem)[-1]['observed_metric']


def test_a_win_without_a_departure_receipt_does_not_credit_planned_cards():
    mem = memory(30, 0)
    mem['card_stock'] = {'ファバード': 94}
    mem['world']['launched_orders'] = {
        STEP: {'general': ALLY, 'source': SOURCE, 'cards': ['ファバード']}}
    battle.battle_end(mem, 'field')
    assert mem['card_stock'] == {'ファバード': 94}
    assert 'cards_returned' not in outcomes(mem)[-1]['observed_metric']


def test_an_attack_defender_successor_defers_closure_and_card_return():
    mem = memory(30, 0)
    mem['card_stock'] = {'ファバード': 94}
    bind_receipt(mem, ['ファバード'])
    first = dict(mem['battle'])
    battle.battle_end(mem, 'field', attack_continues=True)
    assert STEP in (_world(mem).get('sorties') or {})
    assert not outcomes(mem)
    assert mem['card_stock'] == {'ファバード': 94}

    mem['battle'] = {**first, 'cards_used': [], 'cards_selected': [], 'away': 1}
    battle.battle_end(mem, 'field')
    assert STEP not in (_world(mem).get('sorties') or {})
    assert mem['sortie_history'][-1]['outcome'] == 'won'
    assert mem['card_stock'] == {'ファバード': 95}


def test_a_card_spent_in_the_final_defender_battle_is_not_returned():
    mem = memory(30, 0)
    mem['card_stock'] = {'ファバード': 94}
    bind_receipt(mem, ['ファバード'])
    first = dict(mem['battle'])
    battle.battle_end(mem, 'field', attack_continues=True)
    mem['kit_spent'] = {STEP: ['ファバード']}
    mem['battle'] = {**first, 'cards_used': ['ファバード'],
                     'cards_selected': ['ファバード'], 'away': 1}
    battle.battle_end(mem, 'field')
    assert STEP not in (_world(mem).get('sorties') or {})
    assert mem['card_stock'] == {'ファバード': 94}
    assert 'cards_returned' not in outcomes(mem)[-1]['observed_metric']


def test_the_retired_sorties_own_spent_multiset_wins_over_the_shared_step_ledger():
    mem = memory(30, 0)
    mem['card_stock'] = {'ファバード': 94, 'ゼンマイン': 80}
    bind_receipt(mem, ['ファバード', 'ゼンマイン'], confirm_tick=900)
    _world(mem)['sorties'][STEP]['kit_spent'] = ['ファバード']
    mem['kit_spent'] = {STEP: ['ゼンマイン']}
    battle.battle_end(mem, 'field')
    assert mem['card_stock'] == {'ファバード': 94, 'ゼンマイン': 81}
    assert outcomes(mem)[-1]['observed_metric']['cards_returned'] == ['ゼンマイン']


def test_spent_booking_is_copied_to_the_exact_sortie_receipt():
    from docich.hanjuku.judgment.battle import _book_card_spent
    mem = memory(30, 0)
    bind_receipt(mem, ['ファバード'], confirm_tick=900)
    _book_card_spent(mem, mem['battle'], {}, 'ファバード')
    assert mem['kit_spent'][STEP] == ['ファバード']
    assert _world(mem)['sorties'][STEP]['kit_spent'] == ['ファバード']


def test_another_generals_battle_does_not_close_or_credit_the_relaunched_sortie():
    mem = memory(30, 0)
    mem['card_stock'] = {'ゼンマイン': 80}
    sortie = _world(mem)['sorties'][STEP]
    sortie['general'] = 'ブカティーニ'
    bind_receipt(mem, ['ゼンマイン'], general='ブカティーニ', confirm_tick=901)
    battle.battle_end(mem, 'field')
    assert STEP in (_world(mem).get('sorties') or {})
    assert not outcomes(mem)
    assert mem['card_stock'] == {'ゼンマイン': 80}


def test_the_retired_sorties_own_receipt_wins_over_the_relaunch_snapshot():
    mem = memory(30, 0)
    mem['card_stock'] = {'ファバード': 94, 'ゼンマイン': 80}
    bind_receipt(mem, ['ファバード'], confirm_tick=900)
    later = receipt(['ゼンマイン'], general='ブカティーニ', confirm_tick=901)
    mem['world']['launched_orders'] = {
        STEP: {'general': 'ブカティーニ', 'source': SOURCE, 'cards': ['ゼンマイン'],
               'departure_binding': later}}
    battle.battle_end(mem, 'field')
    assert mem['card_stock'] == {'ファバード': 95, 'ゼンマイン': 80}
    assert outcomes(mem)[-1]['observed_metric']['cards_returned'] == ['ファバード']


def test_a_road_battle_leaves_the_march_running():
    # A field encounter at another castle is not the end of the sortie.
    mem = memory(0, 500, castle='トウトウ')
    battle.battle_end(mem, 'field')
    assert STEP in (_world(mem).get('sorties') or {})
