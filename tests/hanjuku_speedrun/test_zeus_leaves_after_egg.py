"""Owner 2026-12-26: ゼウス retreats as soon as his own egg has lost (v2340)."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun.hanjuku import month_audit
from docich.hanjuku_speedrun.hanjuku.flows import battle_menus
from docich.hanjuku_speedrun.hanjuku.judgment import retreat
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku_bot import decide
from docich.hanjuku_speedrun.hanjuku_policy import pad
from docich.hanjuku_speedrun.hanjuku_screen import parse

FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku'
PAGES = [FIXTURES / f'g1874-zeus-egg-lost-{n}.png' for n in (1, 2, 3, 4)]
BOTTOM = FIXTURES / 'sim-ch11-summon-box-bottom.png'


@pytest.fixture(autouse=True)
def _chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _fight(**now):
    battle = {'ally': 'ゼウス', 'enemy': 'クイーン', 'ally_hp': 85, 'start_ally_hp': 85,
              'enemy_hp': 70, 'start_enemy_hp': 70, 'castle': 'けっかい', 'side': 'attack',
              'step': 'A:x', 'entry_evidence': 'measured_boss_entry', 'started': 1,
              'ally_egg_summoned': True, 'egg_battle': True, 'summon_scene': True,
              'enemy_transform_observed': True, 'planned_cards': ['クースカン', 'ゼンマイン'],
              'carried_cards': ['クースカン', 'ゼンマイン'],
              'card_flow': {'card': 'クースカン', 'stage': 'menu'}, **now}
    return {'policy': {'chapter': 1, 'battle': battle, 'egg_battle': True, 'egg_action': 'use_egg',
                       'plan': {'attack': {'side': 'attack', 'castle': 'けっかい',
                                           'general': 'ゼウス', 'step': 'A:x'}}}}


def _walk(state, pages):
    sent = []
    for page in pages:
        actions, state = decide(read_png(page).resized(), state)[:2]
        sent.append([a.get('buttons') for a in actions if a.get('type') == 'pad'])
    return sent, state


def test_zeus_walks_past_the_grey_egg_row_and_the_cards_to_the_retreat(monkeypatch):
    sent, state = _walk(_fight(), PAGES)
    assert sent == [[['down']]] * 4
    assert retreat.egg_lost_retreat(state['policy']['battle'])
    # The recorded bottom page belongs to キャロット; he stands in for ゼウス here.
    monkeypatch.setattr(retreat, 'LEAVES_AFTER_EGG', frozenset({'キャロット'}))
    monkeypatch.setattr(battle_menus, 'retreat_allowed_general', lambda name: name == 'キャロット')
    state['policy']['battle'].update(ally='キャロット', ally_hp=30, start_ally_hp=30)
    state['policy']['plan']['attack']['general'] = 'キャロット'
    sent, state = _walk(state, [BOTTOM])
    assert sent == [[['a']]]
    assert state['policy']['battle']['hero_retreat']['selected'] == 1


def test_only_zeus_and_only_on_an_attack():
    row = type('Row', (), {'hp': 396})()
    lost = {'ally': 'ゼウス', 'ally_egg_lost': True, 'ally_egg_lost_tick': 7, 'side': 'attack'}
    assert retreat.note_egg_lost_retreat(dict(lost), [row])
    for change in ({'ally': 'ヴィーナス'}, {'side': 'defense'}, {'ally_egg_lost': False}):
        assert not retreat.note_egg_lost_retreat({**lost, **change}, [row])
    row.hp = 9
    assert not retreat.note_egg_lost_retreat(dict(lost), [row])


def test_a_second_egg_starts_a_new_retreat():
    row = type('Row', (), {'hp': 396})()
    cur = {'ally': 'ゼウス', 'ally_egg_lost': True, 'ally_egg_lost_tick': 7, 'side': 'attack'}
    assert retreat.note_egg_lost_retreat(cur, [row])
    cur['hero_retreat'].update(unavailable=True, scrolls=4)
    assert retreat.note_egg_lost_retreat(cur, [row]) and cur['hero_retreat']['unavailable']
    cur['ally_egg_lost'] = False
    assert not retreat.egg_lost_retreat(cur)
    # The second egg falls to a general: no summon was seen, so nothing is latched.
    cur.update(ally_egg_lost=True, ally_egg_lost_tick=20)
    assert not retreat.egg_lost_retreat(cur)
    assert retreat.note_egg_lost_retreat(cur, [row]) and cur['hero_retreat'] == {'egg_tick': 20}


def test_a_flicker_of_the_enemy_panel_keeps_the_walk():
    row, unread, low = (type('Row', (), {'hp': hp})() for hp in (396, None, 9))
    cur = {'ally': 'ゼウス', 'ally_egg_lost': True, 'ally_egg_lost_tick': 7, 'side': 'attack'}
    assert not retreat.note_egg_lost_retreat(cur, [])
    assert retreat.note_egg_lost_retreat(cur, [row])
    cur['hero_retreat'].update(selected=1, wait=2)
    for rows in ([], [row, row], [unread]):
        assert retreat.note_egg_lost_retreat(cur, rows)
    assert not retreat.note_egg_lost_retreat(cur, [low])
    assert retreat.note_egg_lost_retreat(cur, [row])
    assert cur['hero_retreat'] == {'egg_tick': 7, 'selected': 1, 'wait': 2}


def test_a_retreat_already_chosen_is_not_chosen_again():
    row = type('Row', (), {'hp': 396})()
    cur = {'ally': 'ゼウス', 'ally_egg_lost': True, 'ally_egg_lost_tick': 7, 'side': 'attack',
           'hero_retreat': {'selected': 1, 'wait': 0}}
    assert retreat.note_egg_lost_retreat(cur, [row]) and cur['hero_retreat']['selected'] == 1


def test_a_grey_retreat_row_climbs_back_to_the_top_page():
    screen = parse(read_png(BOTTOM).resized())
    grey = SimpleNamespace(**{name: getattr(screen, name) for name in dir(screen) if not name.startswith('__')})
    grey.menu_cursor = None
    grey.lines = [line for line in screen.lines if line.y != 208]
    grey.menu_rows = [line for line in screen.menu_rows if line.y != 208]
    cur = _fight()['policy']['battle']
    cur.update(ally_egg_lost=True, ally_egg_lost_tick=7, egg_lost_retreat=7, card_flow=None,
               hero_retreat={'scrolls': 4, 'menu_ticks': 4, 'scroll_cursor': 208})
    mem = {'chapter': 1, 'battle': cur}
    assert battle_menus._hero_retreat_menu(grey, mem, cur) == [pad('up')] * 4
    assert battle_menus._hero_retreat_menu(grey, mem, cur) is None


def test_the_ordered_retreat_is_not_reported_as_wasted_cards():
    record = {'decision': 'battle_hero_retreat_select', 'choice': 'たいきゃく', 'general': 'ゼウス',
              'observed_metric': {'ally_hp': 85, 'cards_selected': ['クースカン']}}
    assert month_audit._battle_resource_event(record)['resources'] == ['card']
    record['observed_metric']['egg_lost_retreat'] = True
    assert month_audit._battle_resource_event(record) is None


def test_an_unread_cursor_elsewhere_is_not_followed():
    grey = parse(read_png(PAGES[2]).resized())
    assert grey.menu_cursor is None
    assert battle_menus._retreat_hidden_row_move(grey, {'scrolls': 1, 'scroll_cursor': 176}) is None
    assert battle_menus._retreat_hidden_row_move(grey, {'scrolls': 2, 'scroll_cursor': 192}) == pad('down')
