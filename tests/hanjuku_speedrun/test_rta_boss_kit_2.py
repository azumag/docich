"""にせヒーロー is beaten with cards also after the chapter's plan stood down (g1874 2026-12-26, v2351)."""
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle, deploy, rta_battle
from docich.hanjuku_speedrun.hanjuku.strategy import boss_cards, kit, replan, rta_chart

STOCK = {'クースカン': 3, 'ゼンマイン': 2, 'イッテツーン': 24, 'フットバース': 2, 'ノリウツール': 0}


@pytest.fixture(autouse=True)
def chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    monkeypatch.setattr(rta_chart, 'stood_down', lambda mem: True)


def memory(**stock):
    return {'chapter': 2, 'captured': [], 'card_stock': dict(stock or STOCK), '_records': []}


@pytest.mark.parametrize('general', ['アルテミス', 'ヴィーナス', 'ココット'])
def test_a_castle_sortie_leaves_the_boss_cards_at_home(general):
    order = {'step': 'J1', 'general': general, 'source': 'アルマムーン', 'target': 'フーリック', 'purpose': 'attack',
             'cards': [], 'kit_policy': kit.NORMAL_SORTIE_KIT_POLICY}
    cards = kit.select_normal_sortie_cards(memory(), order)
    assert cards and not {'クースカン', 'ゼンマイン'} & set(cards)


def test_the_reserve_ends_with_the_boss():
    assert rta_chart.boss_need({**memory(), 'boss_defeated': 2}) == {}


@pytest.mark.parametrize('stock,cards', [
    (STOCK, ['クースカン', 'イッテツーン', 'ゼンマイン']),
    ({'クースカン': 1, 'グリンボー': 1, 'ノリウツール': 1}, ['クースカン', 'グリンボー', 'ノリウツール']),
    ({'ダイチスイム': 2, 'ノリウツール': 2, 'イッテツーン': 5}, ['ダイチスイム', 'ノリウツール', 'ノリウツール']),
])
def test_the_boss_army_carries_the_measured_kit(stock, cards):
    assert replan._boss_stock_cards(memory(**stock), None, general='ヴィーナス') == cards


def test_without_a_whole_kit_the_usual_order_stays():
    assert replan._boss_stock_cards(memory(**{'イッテツーン': 3}), None, general='ヴィーナス') == ['イッテツーン'] * 3


@pytest.mark.parametrize('stock,rows', [
    ({'クースカン': 1, 'グリンボー': 0, 'イッテツーン': 0, 'ノリウツール': 0}, {'グリンボー': 1, 'ノリウツール': 1}),
    ({'クースカン': 2, 'イッテツーン': 3, 'ゼンマイン': 1, 'ノリウツール': 0}, {'ノリウツール': 1}),
    ({'クースカン': 2, 'イッテツーン': 3, 'ゼンマイン': 2, 'ノリウツール': 0}, {}),
    ({'クースカン': 0, 'ダイチスイム': 2, 'ノリウツール': 0}, {'ノリウツール': 4}),
])
def test_the_month_buys_what_the_kit_lacks(monkeypatch, stock, rows):
    monkeypatch.setattr(boss_cards, '_merchant_spendable', lambda mem, shop, header: 200)
    shop = {'key': '1-10', 'items': [], 'gold_start': 200, 'soldiers': 0, 'soldiers_done': True}
    boss_cards.plan_boss_card_rebuy(memory(**stock), shop)
    assert {card: count for card, count in shop['items']} == rows


def fight(monkeypatch, carried, **over):
    monkeypatch.setattr(rta_battle, '_confirmed_carried_kit', lambda mem, cur: list(carried))
    cur = {'ally': 'ヴィーナス', 'enemy': 'にせヒーロー', 'side': 'attack', 'ally_hp': 82, 'enemy_hp': 90,
           'start_ally_hp': 82, 'start_enemy_hp': 90, **over}
    return memory(), cur


def test_the_whole_kit_is_played_in_order(monkeypatch):
    carried = ['ダイチスイム', 'ノリウツール', 'ノリウツール']
    mem, cur = fight(monkeypatch, carried)
    for n, card in enumerate(carried):
        row = rta_battle.entry(mem, cur)
        assert row and rta_battle._next_card(mem, cur, row) == card
        cur['cards_selected'] = carried[:n + 1]
        monkeypatch.setattr(rta_battle, '_confirmed_carried_kit', lambda mem, cur, n=n: carried[n + 1:])
    assert rta_battle._next_card(mem, cur, rta_battle.entry(mem, cur)) is None


def test_a_copy_that_never_fired_does_not_cost_the_second_one(monkeypatch):
    mem, cur = fight(monkeypatch, ['ノリウツール'], rta_chain=['ダイチスイム', 'ノリウツール', 'ノリウツール'],
                     cards_selected=['ダイチスイム', 'ノリウツール', 'ノリウツール'], cards_retry_selected=['ノリウツール'])
    assert rta_battle._next_card(mem, cur, rta_battle.entry(mem, cur)) == 'ノリウツール'


@pytest.mark.parametrize('stock,cards', [
    ({'ダイチスイム': 2, 'ノリウツール': 2, 'イッテツーン': 3}, ['ダイチスイム', 'ノリウツール', 'ノリウツール']),
    ({'クースカン': 1, 'グリンボー': 1, 'ノリウツール': 1, 'イッテツーン': 0}, ['クースカン', 'グリンボー', 'ノリウツール']),
])
def test_the_departure_takes_the_kit_the_order_was_planned_without(monkeypatch, stock, cards):
    monkeypatch.setattr(deploy, '_boss_priority_stock', lambda mem, inventory: dict(stock))
    order = {'step': 'J9', 'general': 'ヴィーナス', 'source': 'アルマムーン', 'target': 'ボス', 'purpose': 'attack',
             'cards': ['イッテツーン'] * 3}
    mem = memory(**stock)
    deploy._boss_balmung_kit(mem, order, {'remaining': 3, 'more_above': False, 'more_below': False})
    assert mem['rare_card_kit']['J9'] == cards


@pytest.mark.parametrize('carried,over', [
    (['ダイチスイム', 'イッテツーン', 'ゼンマイン'], {}),
    (['イッテツーン'] * 3, {}), (['クースカン', 'イッテツーン'], {}),
    (['クースカン', 'イッテツーン', 'ゼンマイン'], {'enemy': 'ビーツ'}),
    (['クースカン', 'イッテツーン', 'ゼンマイン'], {'egg_battle': True}),
])
def test_other_fights_keep_the_usual_flow_without_the_plan(monkeypatch, carried, over):
    assert rta_battle.entry(*fight(monkeypatch, carried, **over)) is None


def test_a_boss_order_keeps_its_kit_out_of_a_road_fight(monkeypatch):
    monkeypatch.setattr(rta_chart, 'stood_down', lambda mem: False)
    boss_order = {'step': '2-B1', 'general': 'ヴィーナス', 'source': 'スペランザ', 'target': 'ボス',
                  'purpose': 'attack', 'cards': ['クースカン', 'イッテツーン', 'ゼンマイン']}
    mem = memory()
    mem['world'] = {'launched_orders': {'2-B1': boss_order}}
    road = {'ally': 'ヴィーナス', 'enemy': 'ビシソワーズ', 'side': 'attack', 'step': '2-B1',
            'ally_hp': 82, 'enemy_hp': 27, 'start_ally_hp': 82, 'start_enemy_hp': 27}

    assert rta_battle.entry(mem, road) is None
    assert rta_battle.entry(mem, {**road, 'enemy': 'にせヒーロー', 'enemy_hp': 90, 'start_enemy_hp': 90})['enemy'] == 'にせヒーロー'

    side_order = {**boss_order, 'step': 'side', 'target': 'フーリック'}
    mem['world']['launched_orders']['side'] = side_order
    assert rta_battle.entry(mem, {**road, 'step': 'side'})['enemy'] == '*'

    monkeypatch.setattr(rta_battle, '_battle_context',
                        lambda mem, ally: {'side': 'attack', 'step': '2-B1', 'castle': None})
    panel = SimpleNamespace(ally='ヴィーナス', enemy='ビシソワーズ', ally_hp=82, enemy_hp=27)
    assert rta_battle.opening(mem, panel) is None
    panel.enemy, panel.enemy_hp = 'にせヒーロー', 90
    assert rta_battle.opening(mem, panel)['enemy'] == 'にせヒーロー'


def test_a_boss_order_road_fight_does_not_preopen_the_card_menu(monkeypatch):
    boss_order = {'step': '2-B1', 'general': 'ヴィーナス', 'source': 'スペランザ', 'target': 'ボス',
                  'purpose': 'attack', 'cards': ['クースカン', 'イッテツーン', 'ゼンマイン']}
    mem = memory()
    mem['world'] = {'launched_orders': {'2-B1': boss_order}}
    monkeypatch.setattr(battle, '_battle_context',
                        lambda mem, ally: {'side': 'attack', 'step': '2-B1', 'castle': None})
    monkeypatch.setattr(battle, '_resolve_opening_kit', lambda mem, probe: (['イッテツーン'], '2-B1'))
    panel = SimpleNamespace(ally='ヴィーナス', enemy='ビシソワーズ', ally_hp=82, enemy_hp=27)

    assert not battle._opening_card_waits(mem, panel, 82)
    assert not battle._opening_b_preempt_wanted(mem, panel)

    panel.enemy, panel.enemy_hp = 'にせヒーロー', 90
    assert battle._opening_card_waits(mem, panel, 82)


def test_a_filler_never_comes_out_of_a_reserve_that_is_not_full():
    assert rta_chart._castle_kit(memory(**{'クースカン': 1, 'グリンボー': 0}), ('グリンボー',), 'アテナ') == []
