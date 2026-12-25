"""Chapter 12's door camp, and the turn lost on the boss's entrance page (2026-12-25)."""
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun.hanjuku.flows import battle_menus as menus
from docich.hanjuku_speedrun.hanjuku.flows import story
from docich.hanjuku_speedrun.hanjuku.os_layer import navigation

DOOR_CAMP_Y = 280
A = [{'type': 'pad', 'buttons': ['a'], 'hold_ms': 1000}]


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def test_an_accepted_low_landing_still_clears_the_door_camp():
    # 6 px above the camp entered, 4 px did not.
    y = chart.castles(12)['ボス'][1]
    assert y + 8 * navigation.Y_JUMP_TOL <= DOOR_CAMP_Y - 6
    assert y + 8 <= DOOR_CAMP_Y - 6          # the 1 px residual production accepted
    assert y - 8 >= 256                      # and a high one stays in the entry block


@pytest.mark.parametrize('text', ['ボスモンスター スー', 'ボスモンスター クーモン しゅつげん!'])
def test_the_entrance_page_gets_no_held_press(text):
    screen = SimpleNamespace(kind='text', text=text)
    assert menus._summon_fast_forward_text(screen, 'text:ボスモンスター', f'text:{text}') is False


def test_the_first_armys_burst_stops_on_the_entrance_page():
    mem = {'chapter': 12}
    speech = SimpleNamespace(hand=None, text='よくきたな')
    story.step(speech, mem, 'event', 'boss_attack_started', A)
    assert story.step(speech, mem, 'dialogue', 'text', A)
    page = SimpleNamespace(hand=None, text='ボスモンスター クーモン しゅつげん!')
    assert story.step(page, mem, 'dialogue', 'text', A) is None


@pytest.mark.parametrize('monster, cards, egg_waits', [
    ('クーモン', ['ファバード'] * 3, True),
    ('クーモン', [], False),
    ('スーモン', ['ファバード'] * 3, False),
])
def test_cards_go_before_an_egg_only_against_the_eater(monkeypatch, monster, cards, egg_waits):
    monkeypatch.setattr(menus, '_boss_battle', lambda cur: True)
    monkeypatch.setattr(menus, '_card_usable_here', lambda cur: True)
    monkeypatch.setattr(menus, '_carried_cards_with_reconcile', lambda mem, cur: list(cards))
    monkeypatch.setattr(menus, '_own_egg_empty', lambda mem, cur: False)
    mem = {'chapter': 12}
    cur = {'castle': 'ボス', 'boss_monster': monster, 'egg_white_seen': True}
    assert menus._boss_egg_priority_pending(mem, cur) is not egg_waits
    cur['ally_egg_summoned'] = True
    assert menus._boss_egg_priority_pending(mem, cur) is True
