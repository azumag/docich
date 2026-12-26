"""The list that proves a card spent also serves the next one (g1874 2026-12-26 17:11, v2373)."""
import pytest

from docich.hanjuku_speedrun import hanjuku_policy as p
from docich.hanjuku_speedrun.hanjuku.flows import battle_menus
from .test_hanjuku_card_interrupted_release import _interrupted_memory, cards


@pytest.mark.parametrize('boss, enabled, egg_first, stays', [
    (True, '1', False, True), (False, '1', False, False), (True, '0', False, False),
    (True, '1', True, False)])      # エンジェリン gave the egg back: it goes before the next card
def test_the_next_card_is_picked_without_closing_the_list(monkeypatch, boss, enabled, egg_first, stays):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', enabled)
    monkeypatch.setattr(battle_menus, '_boss_battle', lambda cur: boss)
    monkeypatch.setattr(battle_menus, '_boss_egg_priority_pending', lambda mem, cur: egg_first)
    monkeypatch.setattr(battle_menus, '_carried_cards_with_reconcile', lambda mem, cur: ['グリンボー'])
    monkeypatch.setattr(battle_menus, '_card_damage_gate', lambda *a, **k: {'allowed': True, 'role': 'boss'})
    mem = _interrupted_memory()
    cur = mem['battle']
    cur['card_flow'].update(stage='list', selection_planned=False, announce_retried=True, summon_reconcile=True)
    for _ in range(5):
        last = p.card_list_step(cards(['グリンボー']), mem)
        if last:
            break
    assert cur['cards_used'] == ['ゼンマイン']
    if stays:
        assert not any(a.get('buttons') == ['b'] for a in last)
        assert cur['card_flow']['card'] == 'グリンボー' and 'グリンボー' in cur['cards_selected']
    else:
        assert last == [p.pad('b'), p.pad('b')] and cur['card_flow'] is None
