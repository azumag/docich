"""Owner 2026-12-25: a strong attacker leaves a summon he cannot beat (v2307).

The five command pages are the frames measured in g1190 (アテナ vs クーモン).
"""
import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle_menus
from .test_hanjuku_battle_menu_scrolled import observe, stale_policy

PAGES = ['top', 'up3', 'up2', 'up1', 'bottom']


@pytest.fixture(autouse=True)
def _chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    # The recorded summon is a boss form; here it stands for an ordinary one.
    reference = battle_menus.reference
    boss = reference.is_boss_target
    monkeypatch.setitem(battle_menus.chart.BOSSES, 12, 'ボイルド')
    monkeypatch.setattr(reference, 'is_boss_target', lambda name: name != 'クーモン' and boss(name))
    monkeypatch.setitem(reference.MONSTER_SKILLS, 'クーモン', reference.MONSTER_SKILLS['キングエッグマン'])


def _state(chapter=12, **now):
    policy = stale_policy(guard_downs=0)
    policy['chapter'] = chapter
    policy.pop('final_boss_form')
    battle = policy['battle']
    battle.pop('okunote_summon_preempt')
    battle.update(ally='アテナ', enemy='マルガリータ', ally_hp=37, start_ally_hp=37,
                  castle='ワフェルダ', side='attack', step='A:x', **now)
    policy['plan'] = {'attack': {'side': 'attack', 'castle': 'ワフェルダ', 'general': 'アテナ', 'step': 'A:x'}}
    return {'policy': policy}


def _walk(state):
    page, pressed, records = 0, [], []
    for _ in range(12):
        actions, state = observe(PAGES[page], state, records)[:2]
        for action in actions:
            for key in action:
                pressed.append(key)
                if key == 'a':
                    return PAGES[page], pressed, records
                page = min(4, page + 1) if key == 'down' else max(0, page - 1) if key == 'up' else page
    return None, pressed, records


@pytest.mark.parametrize('chapter', [11, 12])
def test_an_approved_general_walks_down_to_the_retreat_row(monkeypatch, chapter):
    monkeypatch.setattr(battle_menus, 'retreat_allowed_general', lambda name: name == 'アテナ')
    page, pressed, records = _walk(_state(chapter))
    assert (page, pressed) == ('bottom', ['down'] * 4 + ['a'])
    assert any(r.get('decision') == 'battle_hero_retreat_select' for r in records)
    assert not any(r.get('decision') == 'battle_boss_kit_probe_scroll' for r in records)


def test_others_and_defences_keep_attacking(monkeypatch):
    assert _walk(_state())[0] in ('top', 'up3')                 # an attack row: アテナ is not on the list
    monkeypatch.setattr(battle_menus, 'retreat_allowed_general', lambda name: True)
    defence = _state()
    defence['policy']['battle']['side'] = 'defense'
    assert _walk(defence)[0] != 'bottom'
