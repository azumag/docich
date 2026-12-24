"""One egg takes one card: the panel's egg icon is the receipt (g1841 ラビオリ vs チキータ)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.judgment import battle


@pytest.fixture(autouse=True)
def _chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _mem():
    return {'tick': 5, 'chapter': 5, 'plan': {'attack': {'step': 's', 'general': 'ラビオリ'}},
            'sorties': {}}


def _fight(**now):
    return {'step': 's', 'ally': 'ラビオリ', 'enemy': 'チキータ', 'side': 'attack',
            'ally_hp': 87, 'enemy_hp': 74, 'start_ally_hp': 87, 'start_enemy_hp': 74,
            'ref_ally_hp': 87, 'enemy_panel_egg_seen': True, 'cards_selected': [], **now}


@pytest.fixture
def carried(monkeypatch):
    monkeypatch.setattr(battle, '_carried_kit',
                        lambda mem, cur: ['イッテツーン', 'ミックミー', 'ミックミー'])


def test_the_drop_is_confirmed_by_two_panels_without_the_icon(carried):
    mem, cur = _mem(), _fight()
    battle._observe_egg_drop_candidate(mem, cur)
    assert battle._egg_plan(mem, cur)['dropper'] == 'イッテツーン'
    cur.update(cards_selected=['イッテツーン'], enemy_panel_egg_seen=False)
    battle._observe_egg_drop_candidate(mem, cur)
    assert cur.get('enemy_egg_drop_confirmed') is not True
    assert battle._egg_plan(mem, cur)['dropper'] is None      # already no second card
    battle._observe_egg_drop_candidate(mem, cur)
    assert cur['enemy_egg_drop_confirmed'] is True
    assert battle._egg_plan(mem, cur)['egg_state'] == 'dropped_confirmed'


def test_a_card_that_missed_is_followed_by_the_next_one(carried):
    mem, cur = _mem(), _fight(cards_selected=['イッテツーン'])
    for _ in range(3):
        battle._observe_egg_drop_candidate(mem, cur)
    assert cur.get('enemy_egg_drop_confirmed') is not True
    assert battle._egg_plan(mem, cur)['dropper'] is not None


@pytest.mark.parametrize('now', [
    {'cards_selected': []}, {'enemy_summon_observed': True}, {'enemy_panel_egg_had': False}])
def test_a_missing_icon_alone_is_not_our_drop(carried, now):
    mem, cur = _mem(), _fight(**{'cards_selected': ['イッテツーン'], 'enemy_panel_egg_had': True,
                                 'enemy_panel_egg_seen': False, **now})
    for _ in range(3):
        battle._observe_egg_drop_candidate(mem, cur)
    assert cur.get('enemy_egg_drop_confirmed') is not True
    assert battle._egg_plan(mem, cur)['dropper'] is None


def test_an_egg_spent_before_the_fight_takes_no_card(carried):
    mem, cur = _mem(), _fight(enemy_panel_egg_seen=False)
    assert battle._egg_plan(mem, cur)['dropper'] is None
