"""The boss's curtain scene hides the entry message (g1874 2026-12-26 19:49, ゼウス vs だいまおう)."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku.judgment import retreat
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku_bot import decide

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku'
MENU, EGG_LOST, CARD_ROW = (FIXTURES / f'g1874-daimaou-{n}.png' for n in ('first-menu', 'egg-lost', 'card-row'))
KIT = ['バルムンク', 'ミックミー', 'ミックミー']


@pytest.fixture(autouse=True)
def _chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _march(target='ボス', **policy):
    order = {'step': 'A:1', 'general': 'ゼウス', 'source': 'ジュメルズ', 'target': target,
             'purpose': 'attack', 'cards': list(KIT)}
    return {'policy': {
        'chapter': 5, 'tick': 100, 'captured': ['ジュメルズ'],
        'plan': {'card_override': {'A:1': list(KIT)}},
        'world': {'launched_orders': {'A:1': {**order, 'confirmation_tick': 60}},
                  'sorties': {'A:1': {'general': 'ゼウス', 'source': 'ジュメルズ', 'target': target,
                                      'status': 'en_route', 'purpose': 'attack', 'tick': 60}}}, **policy}}


def _see(state, *pages):
    sent = []
    for page in pages:
        actions, state = decide(read_png(page).resized(), state)[:2]
        sent.append([a.get('buttons') for a in actions if a.get('type') == 'pad'])
    return sent, state['policy']


def test_the_boss_on_the_menu_proves_the_entry_and_keeps_balmung():
    _, mem = _see(_march(), MENU)
    battle = mem['battle']
    assert (battle['side'], battle['castle'], battle['step']) == ('attack', 'ボス', 'A:1')
    assert battle['entry_evidence'] == 'measured_boss_entry'
    # The same record as after an entry message, which also follows the boss's HP and defeat.
    assert battle['panel'] == 'boss_entry_seed'
    assert (battle['boss_fight']['enemy'], battle['boss_fight']['enemy_hp']) == ('だいまおう', 1163)
    assert battle['planned_cards'][0] == 'バルムンク'


def test_zeus_leaves_as_soon_as_his_egg_has_lost():
    _, mem = _see(_march(), MENU)
    mem['battle']['ally_egg_summoned'] = True       # his monster fought and fell
    sent, mem = _see({'policy': mem}, EGG_LOST)
    battle = mem['battle']
    assert battle['ally_egg_lost'] and retreat.egg_lost_retreat(battle)
    assert sent == [[['down']]] and battle['hero_retreat']['scrolls'] == 1
    assert not battle.get('card_flow')


def test_a_general_who_may_not_retreat_plays_balmung_first(monkeypatch):
    monkeypatch.setattr(retreat, 'retreat_allowed_general', lambda name: False)
    _, mem = _see(_march(), MENU)
    mem['battle']['ally_egg_summoned'] = True
    _, mem = _see({'policy': mem}, EGG_LOST, CARD_ROW)
    assert (mem['battle'].get('card_flow') or {}).get('card') == 'バルムンク'


@pytest.mark.parametrize('state', [_march('カルーン'), _march(boss_defeated=5), _march(chapter=6)])
def test_nothing_is_bound_without_a_march_on_this_chapters_boss(state):
    _, mem = _see(state, MENU)
    assert (mem.get('battle') or {}).get('entry_evidence') != 'measured_boss_entry'
