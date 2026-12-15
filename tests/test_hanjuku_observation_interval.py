"""Active-operation observation cadence contracts for the Hanjuku brain."""
import importlib.util
from pathlib import Path

import pytest

from docich.hanjuku.os_layer.commands import pad

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('hanjuku_observation_interval_entry', ROOT / 'brains/hanjuku/bot.py')
entry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(entry)


def interval(screen_kind, *, policy=None, actions=None):
    return entry.observation_interval_ms(
        {'screen_kind': screen_kind, 'policy': policy or {}}, actions or [])


@pytest.mark.parametrize('kind', [
    'monster_menu', 'egg_battle_menu', 'egg_choice_menu', 'okunote_menu',
])
def test_summon_and_egg_menus_observe_at_two_fifty_ms(kind):
    assert interval(kind) == 250


@pytest.mark.parametrize('kind', ['battle', 'battle_menu', 'text'])
def test_live_egg_battle_input_screens_observe_at_two_fifty_ms(kind):
    assert interval(kind, policy={'egg_battle': True}) == 250


@pytest.mark.parametrize('kind', [
    'month_menu', 'yes_no', 'castle_menu', 'general_list', 'card_select',
    'sortie_confirm', 'map_target', 'name_entry', 'starter_list',
])
def test_month_confirmation_and_transition_screens_observe_at_two_fifty_ms(kind):
    assert interval(kind) == 250


@pytest.mark.parametrize('kind,button', [
    ('month_menu', 'a'), ('month_menu', 'b'), ('yes_no', 'a'), ('yes_no', 'b'),
    ('text', 'a'), ('battle', 'a'), ('unknown', 'b'),
])
def test_active_input_followup_observes_at_two_fifty_ms(kind, button):
    assert interval(kind, actions=[pad(button)]) == 250


def test_departure_request_does_not_wait_for_the_idle_cycle():
    policy = {'flow': {'departure_request': {'step': '1-A1', 'status': 'requested'}}}
    assert interval('map_target', policy=policy) == 250
    assert interval('unknown', policy=policy) == 250


def test_completely_idle_map_keeps_the_slow_cycle():
    assert interval('map') == 1500
