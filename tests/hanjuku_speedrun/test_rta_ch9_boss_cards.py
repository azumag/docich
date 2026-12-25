"""Chapter 9's boss: five losses in ten minutes with cards in stock (g1841 2026-12-25)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle, boss_pursuit
from docich.hanjuku_speedrun.hanjuku.judgment import battle as judgment
from docich.hanjuku_speedrun.hanjuku.strategy import orders, rta_chart

STOCK = {'ゼンマイン': 20, 'クースカン': 33, 'ミックミー': 49, 'ブラッキー': 96}
STEP = 'A:1:M1'


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def names(mem):
    return [r['decision'] for r in mem.get('_records', [])]


def fight(**changes):
    cur = {'ally': 'ビシソワーズ', 'enemy': 'せいめいたい', 'side': 'attack', 'castle': 'ボス',
           'step': STEP, 'ally_hp': 27, 'start_ally_hp': 27, 'enemy_hp': 33, 'start_enemy_hp': 33,
           'cards_used': [], 'cards_selected': [], 'cards_missing': [], 'card_evidence_version': 1,
           'planned_cards': ['クースカン'] * 3, 'panel': 'boss_entry_measured',
           'own_egg_positive_observed': True, 'entry_evidence': 'measured_boss_entry'}
    cur.update(changes)
    return {'chapter': 9, 'tick': 100, 'battle': cur}


def test_the_boss_kit_is_the_card_that_halves_him_and_his_soldiers():
    assert rta_chart.boss_carry_cards({'chapter': 9}, STOCK, 'エピィ') == ['クースカン'] * 3
    assert rta_chart.boss_carry_cards({'chapter': 9}, {**STOCK, 'クースカン': 1}, 'エピィ') == [
        'クースカン', 'ゼンマイン', 'ゼンマイン']
    assert rta_chart._boss_kit({'chapter': 9, 'card_stock': STOCK}, ('クースカン', 'バルムンク'),
                               'エピィ') == ['クースカン'] * 3


def test_other_chapters_keep_their_order(monkeypatch):
    from docich.hanjuku_speedrun import hanjuku_reference as reference
    assert rta_chart.boss_carry_cards({'chapter': 10}, STOCK, 'エピィ') == (
        reference.boss_carry_priority_cards(STOCK, 'エピィ'))
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '0')
    assert rta_chart.boss_carry_cards({'chapter': 9}, STOCK, 'エピィ') == (
        reference.boss_carry_priority_cards(STOCK, 'エピィ'))


def test_the_halving_cards_come_before_a_dying_generals_egg():
    mem = fight()
    assert judgment.halving_cards_first(mem, mem['battle'])
    assert not judgment._dying_with_egg(mem, mem['battle'])
    mem = fight(cards_selected=['クースカン'] * 3)
    assert not judgment.halving_cards_first(mem, mem['battle'])


def test_another_armys_entry_closes_the_fight_before_it():
    mem = fight(ally='グレナデン', ally_hp=0, enemy_hp=4)
    assert battle._close_replaced_boss_battle(mem, 'アルテミス')
    assert mem.get('battle') is None
    assert 'battle_result' in names(mem)


@pytest.mark.parametrize('general', ['グレナデン', 'よめない'])
def test_the_same_or_an_unknown_name_closes_nothing(general):
    mem = fight(ally='グレナデン')
    assert not battle._close_replaced_boss_battle(mem, general)
    assert mem['battle']['ally'] == 'グレナデン'


def test_a_won_fight_closes_when_its_winner_walks_into_the_boss():
    # セルリアク beat バジル and entered at once (g1841 2026-12-25 16:59:21).
    mem = fight(ally='セルリアク', enemy='バジル', castle=None, enemy_hp=0, ally_hp=32)
    assert battle._close_replaced_boss_battle(mem, 'セルリアク')
    assert mem.get('battle') is None
    assert [r['outcome'] for r in mem['_records'] if r['decision'] == 'battle_result'] == ['win']
    seed = battle._boss_entry_seed(mem, 'セルリアク', 'ボス', STEP)
    assert seed['panel'] == 'boss_entry_seed' and seed['enemy_hp'] is None


def test_the_pursuit_leaves_a_battles_card_list_alone():
    class Screen:
        kind, text = 'text', 'フットバースゼンマインゼンマイン'
    mem = fight()
    mem['flow'] = {}
    boss_pursuit._flow(mem)['boss_pursuit'] = {'general': 'マフィン', 'phase': 'redirect', 'reads': 3}
    assert boss_pursuit.step(Screen(), mem, None) is None
    assert boss_pursuit._flow(mem)['boss_pursuit']['reads'] == 3


def test_the_next_army_of_a_step_gets_a_full_kit():
    mem = {'chapter': 9, 'kit_spent': {STEP: ['クースカン', 'クースカン', 'ゼンマイン']}}
    orders._world(mem)['sorties'] = {STEP: {'general': 'キール'}}
    orders.retire_kit_ledger(mem, STEP)
    assert STEP not in mem['kit_spent']
    assert orders._sorties(mem)[STEP]['kit_spent'] == ['クースカン', 'クースカン', 'ゼンマイン']


@pytest.mark.parametrize('egg, pushes', [(False, True), (True, False)])
def test_a_boss_without_an_egg_is_pushed(egg, pushes):
    mem = fight(ally='グレナデン', ally_hp=81, start_ally_hp=81, enemy_panel_egg_seen=egg, melee_fronts=None)
    actions = battle._melee_step(mem, mem['battle'])
    assert bool(actions) is pushes


@pytest.mark.parametrize('launched, picked', [(50, None), (90, 'ビシソワーズ')])
def test_a_fallen_general_is_not_looked_for(launched, picked):
    mem = {'chapter': 9, 'tick': 1000,
           boss_pursuit.LIST_KEY: {'ビシソワーズ': {'launched': launched, 'step': STEP}},
           'sortie_history': [{'general': 'ビシソワーズ', 'outcome': 'lost', 'ally_hp': 0, 'tick': 80}]}
    pick = boss_pursuit._candidate(mem)
    assert (pick[0] if pick else None) == picked
