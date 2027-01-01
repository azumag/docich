"""B is down as a card's effect ends, so the next card comes before the armies meet.

g2025 2027-01-01 11:26:51: ブレッツェル (14 of 71) hurried クースカン with A alone
and was at 0 on the next look. Owner 2027-01-01: the cards one after another,
the egg when they are gone and the enemy still stands.
"""
from pathlib import Path
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle, battle_menus, rta_battle
from docich.hanjuku_speedrun.hanjuku.judgment import battle as rules
from docich.hanjuku_speedrun.hanjuku.orchestrator import decide
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png

FRAMES = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku'
HELD = {'type': 'pad', 'buttons': ['a', 'b'], 'hold_ms': 5000, 'until': 'command'}


@pytest.fixture(autouse=True)
def chart(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def state(monkeypatch, kit, selected, *, ally='ブレッツェル', enemy='マフィン', hp=14, foe=15, chapter=11, **over):
    for module in (battle, battle_menus, rta_battle, rules):
        if hasattr(module, '_confirmed_carried_kit'):
            monkeypatch.setattr(module, '_confirmed_carried_kit', lambda mem, cur: list(kit))
    return {'chapter': chapter, 'tick': 100, 'egg_uses': {ally: 3}, 'battle': {
        'ally': ally, 'enemy': enemy, 'castle': 'タプロベイン', 'side': 'attack', 'step': 'A:x:M1',
        'ally_hp': hp, 'enemy_hp': foe, 'start_ally_hp': hp, 'start_enemy_hp': foe,
        'cards_selected': list(selected), 'cards_used': [], 'card_evidence_version': 1,
        'ally_panel_egg_seen': True, 'enemy_panel_egg_seen': True,
        'card_flow': {'card': selected[-1], 'stage': 'announce', 'selection_planned': True,
                      'announce_ticks': 1, 'note': '', 'tactic_id': 'c0:x'}, **over}}


def look(mem, name):
    actions, after = decide(read_png(FRAMES / f'g2025-card-{name}.png').resized(), {'policy': mem})
    return actions, after['policy']['battle'], [r['decision'] for r in after.get('_records') or ()]


@pytest.mark.parametrize('frame', ['effect-name', 'effect-wave'])
@pytest.mark.parametrize('selected', [['ブラッキー'], ['ブラッキー', 'クースカン']])
def test_b_is_down_while_the_effect_plays(monkeypatch, frame, selected):
    mem = state(monkeypatch, ['ブラッキー', 'クースカン'], selected)
    assert look(mem, frame)[0] == [HELD]


@pytest.mark.parametrize('hp,foe', [(14, 15), (70, 60)])
def test_the_open_box_goes_to_the_next_card_at_any_hp(monkeypatch, hp, foe):
    mem = state(monkeypatch, ['ブラッキー', 'クースカン'], ['ブラッキー'], hp=hp, foe=foe)
    actions, cur, seen = look(mem, 'box-open')
    assert cur['cards_used'] == ['ブラッキー'] and cur['card_flow']['card'] == 'クースカン'
    assert [a['buttons'] for a in actions if a['type'] == 'pad'] == [['down'], ['a']]
    assert 'battle_card_effect_confirmed' in seen


def test_the_egg_follows_the_last_card(monkeypatch):
    mem = state(monkeypatch, ['ブラッキー', 'クースカン'], ['ブラッキー', 'クースカン'])
    actions, cur, seen = look(mem, 'box-open')
    assert cur['cards_used'] == ['クースカン'] and not cur.get('card_flow')
    assert actions[0]['buttons'] == ['a'] and cur['egg_selected']      # the cursor is on たまごをつかう
    assert 'battle_survival_select' in seen


def test_a_strong_general_without_another_card_keeps_the_plain_hurry(monkeypatch):
    mem = state(monkeypatch, ['ブラッキー'], ['ブラッキー'], hp=70, foe=20)
    assert look(mem, 'effect-name')[0] == [{'type': 'pad', 'buttons': ['a'], 'hold_ms': 1000}]


@pytest.mark.parametrize('over', [{'side': 'defense'}, {'event_duel': True}, {'egg_battle': True}])
def test_only_an_attackers_melee_holds_b(monkeypatch, over):
    mem = state(monkeypatch, ['ブラッキー', 'クースカン'], ['ブラッキー'])
    assert rta_battle.cards_go_on(mem, mem['battle'])
    mem['battle'].update(over)
    assert not rta_battle.cards_go_on(mem, mem['battle'])


def test_the_page_of_a_dropped_egg_is_closed_with_b_down(monkeypatch):
    """g2025 2026-12-31 23:12:31: ゼウス (19 of 85) was at 0 right after this page."""
    mem = state(monkeypatch, ['グリンボー', 'グリンボー'], ['グリンボー'],
                ally='ゼウス', enemy='マスカット', hp=19, foe=27, chapter=5)
    assert look(mem, 'effect-name')[0] == [{'type': 'pad', 'buttons': ['a'], 'hold_ms': 1000}]
    page = SimpleNamespace(kind='text', text='どうやらマスカットは\nタマゴを おとしてしまったようだ!!')
    actions = rta_battle.effect_frame_input(page, mem, 'dialogue')
    assert [a.get('buttons') for a in actions] == [['a'], None, ['b']] and actions[-1]['until'] == 'command'
    assert rta_battle.effect_frame_input(SimpleNamespace(kind='text', text='しまった'), mem, 'dialogue') is None
