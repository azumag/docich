"""バグストーム never opens the menu against a general (g2059 2027-01-02 06:15:43, v2586)."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle as flow
from docich.hanjuku_speedrun.hanjuku.judgment import battle as rules
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import parse

FRAME = Path(__file__).resolve().parent.parent / 'fixtures' / 'hanjuku' / 'g2059-bugstorm-general-melee.png'
CARD = 'バグストーム'


def _tactic(card):
    return {'enemy': None, 'card': card, 'open': True, 'step': 'S1', 'tactic_id': f'd:S1:{card}:0',
            'note': '調整チャート既定: 検証済み戦術のない携行切り札を開幕使用'}


def _memory(**cur):
    return {'chapter': 3, 'tick': 5, '_records': [], 'battle': {
        'enemy': 'エシャロット', 'ally': 'タピオカ', 'enemy_hp': 46, 'ally_hp': 50, 'start_enemy_hp': 46,
        'start_ally_hp': 50, 'side': 'attack', 'step': 'S1', 'castle': 'アバロン', 'cards_used': [],
        'cards_selected': [], 'cards_unclassified': [], 'card_evidence_version': 1, 'planned_cards': [],
        'tactics_done': [], 'strategy_expected': None, 'context': 'message', **cur}}


def _opened(mem):
    return [r['card'] for r in mem['_records'] if r['decision'] == 'battle_card']


@pytest.mark.parametrize('card, opened', [(CARD, []), ('グリンボー', ['グリンボー'])])
def test_a_general_is_not_answered_with_the_monster_card(monkeypatch, card, opened):
    monkeypatch.setattr(flow, '_tactics', lambda _mem, _step: [_tactic(card)])
    mem = _memory()
    flow.battle_step(parse(read_png(FRAME)), mem)
    assert _opened(mem) == opened
    assert (mem['battle'].get('card_flow') or {}).get('card') == (opened or [None])[0]


def _refused(cards, **cur):
    """The list was refused with six soldiers left; two are left now."""
    mem = _memory(card_damage_rescue_needed=True, card_soldiers_current=True, ally_soldiers=6, enemy_soldiers=6)
    battle = mem['battle']
    battle['card_damage_list_blocked'] = {'key': rules._card_damage_key(mem, battle), 'cards': cards}
    rules._survival_state(mem, battle).update(exhausted=True, cards_exhausted=True)
    battle.update(ally_soldiers=2, enemy_soldiers=5, **cur)
    return mem


@pytest.mark.parametrize('cards, cur, looked', [
    ([CARD], {}, False),
    ([CARD, 'クースカン'], {}, True),                                 # the other card may fit now
    ([CARD], {'egg_battle': True, 'card_summon_observed': True}, True),   # his monster is out: it is for this
])
def test_fewer_soldiers_do_not_reopen_the_list_for_it(cards, cur, looked):
    mem = _refused(cards, **cur)
    rules._card_damage_recheck_resources(mem, mem['battle'])
    assert mem['battle']['survival']['exhausted'] is not looked
    assert any(r['decision'] == 'battle_card_damage_recheck' for r in mem['_records']) is looked


@pytest.mark.parametrize('kit, held', [([CARD], False), ([CARD, 'グリンボー'], True), ([], False)])
def test_a_wounded_opening_does_not_look_for_it_either(monkeypatch, kit, held):
    monkeypatch.setattr(rules, '_confirmed_carried_kit', lambda _mem, _cur: list(kit))
    monkeypatch.setattr(rules, '_carried_kit', lambda _mem, _cur: None)
    mem = _memory(ally_hp=30, start_ally_hp=30)
    assert rules._opening_cards_held(mem, mem['battle']) is held
