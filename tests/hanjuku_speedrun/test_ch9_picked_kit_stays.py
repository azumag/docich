"""The chapter 9 kit keeps the cards already taken, and an approval ends the wait.

g2025 2027-01-01 06:01:38-06:01:51: リーキ took フットバース, the only ゼンマイン and
the only リューキーシ. The order is minted from the stock on every observation, so
both single cards left the plan as they were taken. The confirmation waited for
the mismatch, approved, and the held count cancelled the sortie on the castle
menu that shows for a moment after the approval.
"""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun import hanjuku_policy as policy, hanjuku_reference as reference
from docich.hanjuku_speedrun.hanjuku.flows import deploy
from docich.hanjuku_speedrun.hanjuku.os_layer.phase import classify
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Screen, parse
from docich.hanjuku_speedrun.hanjuku.state.regions import flow as _flow, plan as _plan
from docich.hanjuku_speedrun.hanjuku.strategy import corridor, replan

FIXTURE = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku/g2025-confirm-ch9-changed-kit.png'
TAKEN = ['フットバース', 'ゼンマイン', 'リューキーシ']
STOCK = {'イッテツーン': 19, 'ブラッキー': 20, 'フットバース': 25, 'グリンボー': 20, 'ゼンマイン': 0,
         'ミックミー': 5, 'ころぼぐんだん': 20, 'バグストーム': 14, 'リューキーシ': 0, 'ノリウツール': 12}


def memory(picked=()):
    mem = {'chapter': 9, 'tick': 5000, 'month': '5-12', 'captured': ['ハヤク'],
           'card_stock': dict(STOCK), 'picked': list(picked), 'world': {'garrison': {}, 'sorties': {}},
           'plan': {'orders': {}}}
    _plan(mem)['active'] = order(mem)['step']
    return mem


def order(mem):
    return corridor._order(mem, 'ハヤク', 'タオ', 'タオ', 'attack')


def test_the_kit_keeps_what_this_sortie_took():
    assert sorted(order(memory(TAKEN))['cards']) == sorted(TAKEN)


def test_the_open_slots_are_filled_under_the_id_cap():
    cards = order(memory(['ゼンマイン']))['cards']
    assert 'ゼンマイン' in cards and len(cards) == 3
    assert sum(reference.ALL_CARD_IDS[card] for card in cards) < reference.ENEMY_EGG_CARD_ID_SUM


def test_another_order_does_not_inherit_the_picks():
    mem = memory(TAKEN)
    _plan(mem)['active'] = 'I:other'
    assert 'ゼンマイン' not in order(mem)['cards'] and 'リューキーシ' not in order(mem)['cards']


@pytest.mark.parametrize('stock', [
    {'クースカン': 10, 'ミックミー': 10, 'イッテツーン': 99}, {'ミックミー': 1, 'ノリウツール': 1}, STOCK])
def test_a_kit_with_nothing_taken_is_unchanged(stock):
    kit = replan._strong_stock_kit({'chapter': 9}, stock)
    assert kit == replan._strong_stock_kit({'chapter': 9}, stock, taken=[])
    assert all(kit.count(card) <= stock[card] for card in kit)


@pytest.fixture
def confirm_screen():
    frame = read_png(FIXTURE)
    screen = parse(frame, phase=classify(frame))
    assert screen.kind == 'sortie_confirm'
    return screen


def test_the_shown_panel_is_approved_at_once_and_the_castle_menu_does_not_cancel(confirm_screen, monkeypatch):
    mem = memory(TAKEN)
    live = order(mem)
    monkeypatch.setattr(deploy, '_order', lambda _mem: live)
    _plan(mem)['order_context'] = {live['step']: {'actual_general': 'リーキ'}}
    _plan(mem)['sortie_general'] = {live['step']: 'リーキ'}
    _plan(mem)['source_override'] = {live['step']: 'ハヤク'}
    _flow(mem)['deploy_holds'] = {live['step']: 7}
    actions = policy.deploy_step(confirm_screen, mem)
    assert actions and actions[0] == policy.pad('a')
    assert mem['_records'][-1]['decision'] == 'sortie_confirm'
    assert not any(r['decision'] == 'sortie_kit_mismatch' for r in mem['_records'])
    assert live['step'] not in _flow(mem)['deploy_holds']
    deploy._hold_deploy(Screen([], None, '', kind='castle_menu'), mem, live, '描画途中')
    assert not any(r['decision'] == 'sortie_hold_abandoned' for r in mem['_records'])
