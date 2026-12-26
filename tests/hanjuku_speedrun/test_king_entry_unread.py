"""A king's panel opens the fight although its entry message was never read (g1874 2026-12-26 16:43, v2368)."""
from dataclasses import replace

import pytest

from docich.hanjuku_speedrun import hanjuku_policy as policy
from docich.hanjuku_speedrun.hanjuku.flows import battle
from docich.hanjuku_speedrun.hanjuku.state.regions import world as _world
from .test_hanjuku_season_king_panel import NW, Screen, boss_entry_message, decisions, feed, native


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _state(*targets):
    state = {'chapter': 4, 'tick': 100}
    _world(state)['sorties'] = {
        f'A:1:M{n}': {'general': 'ヴィーナス', 'target': target, 'status': 'en_route', 'purpose': 'attack',
                      'source': 'アルカ', 'tick': 60} for n, target in enumerate(targets)}
    _world(state)['launched_orders'] = {
        f'A:1:M{n}': {'step': f'A:1:M{n}', 'general': 'ヴィーナス', 'source': 'アルカ', 'target': target,
                      'purpose': 'attack', 'cards': ['グリンボー', 'グリンボー']} for n, target in enumerate(targets)}
    return {'policy': state}


def test_the_one_march_on_a_king_is_his_entry():
    st = feed(_state('四季王城(北西)'), NW[0], NW[0])
    cur = st['policy']['battle']
    assert (cur['enemy'], cur['castle'], cur['step'], cur['side']) == ('スプリミョーネ', '四季王城(北西)', 'A:1:M0', 'attack')
    assert cur['planned_cards'] == ['グリンボー', 'グリンボー']
    assert decisions(st, 'king_entry_from_panel')


@pytest.mark.parametrize('targets', [(), ('アルカ',), ('四季王城(北西)', '四季王城(北東)')])
def test_without_one_clear_march_no_entry_is_guessed(targets):
    st = feed(_state(*targets), NW[0], NW[0])
    assert not decisions(st, 'king_entry_from_panel') and not decisions(st, 'battle_start')


def test_a_king_already_beaten_opens_nothing():
    st = _state('四季王城(北西)')
    st['policy']['boss_victories'] = {'スプリミョーネ': {'castle': '四季王城(南東)'}}
    assert not decisions(feed(st, NW[0], NW[0]), 'king_entry_from_panel')


@pytest.mark.parametrize('row', [0, 1])
def test_the_panel_a_finished_fight_leaves_opens_nothing(monkeypatch, row):
    rows = battle._season_king_rows

    def ended(screen):
        found = rows(screen)
        return found and tuple(replace(r, hp=0) if n == row else r for n, r in enumerate(found))
    monkeypatch.setattr(battle, '_season_king_rows', ended)
    assert not decisions(feed(_state('四季王城(北西)'), NW[0], NW[0]), 'king_entry_from_panel')


def test_after_the_entry_message_one_panel_and_the_defeat_line_are_a_win():
    """g1874 2026-12-26 16:59: リースリング ended a king of 1 HP with one attack."""
    st = _state('四季王城(北西)')
    mem = st['policy']
    policy.message_step(boss_entry_message('ヴィーナス'), mem)
    battle.observe_season_king_panel(native(NW[0]), mem)
    assert mem['battle']['panel'] == 'season_king_stack'
    line = Screen(lines=[], hand=None, text='しきおう スプリミョーネを たおした!')
    line.kind = 'text'
    battle.observe_season_king_panel(line, mem)
    battle.battle_end(mem, 'map')
    battle.battle_end(mem, 'map')
    assert mem['boss_victories']['スプリミョーネ']['site'] == '四季王城(北西)'
