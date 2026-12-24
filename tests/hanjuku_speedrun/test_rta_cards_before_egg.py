"""An unhurt attacker spends his cards before the egg (owner 2026-12-25, v2267)."""
import pytest

from docich.hanjuku_speedrun import hanjuku_policy as p
from docich.hanjuku_speedrun.hanjuku.judgment import battle as rules
from .test_hanjuku_dying_egg_priority import _mem, _rescue
from .test_hanjuku_survival import menu

LABELS = ('たまごをつかう', 'きりふだ', 'たいきゃく')


def fight(monkeypatch, kit=('ゼンマイン', 'ハリケーン'), flag='1', **extra):
    """g1841 02:05: ココット 24 stormed おかざき against シュガー 49."""
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', flag)
    mem = _mem(ally='ココット', enemy='シュガー', ally_hp=24, enemy_hp=49,
               egg_uses={'ココット': 4}, castle='おかざき', **extra)
    mem['chapter'] = 8
    monkeypatch.setattr(rules, '_confirmed_carried_kit', lambda _mem, _cur: list(kit))
    _rescue(mem['battle'])
    return mem, mem['battle']


def choice(mem, cur):
    for row in (0, 1):
        p._survival_menu(menu(LABELS, selected=row), mem, cur)
    return [r['observed_metric']['label'] for r in mem['_records'] if r['decision'] == 'battle_survival_select']


def test_the_cards_come_before_the_egg_until_he_is_hurt(monkeypatch):
    mem, cur = fight(monkeypatch)
    assert not rules._dying_with_egg(mem, cur) and not rules._egg_before_retreat(mem, cur)
    assert choice(mem, cur) == ['きりふだ']
    cur['ally_hp'] = 20
    assert rules._dying_with_egg(mem, cur) and rules._egg_before_retreat(mem, cur)


@pytest.mark.parametrize('extra', [
    {'cards_selected': ['ゼンマイン', 'ハリケーン']}, {'cards_empty_observed': True},
    {'side': 'defense'}, {'kit': ()}, {'flag': '0'}])
def test_the_egg_comes_first_without_a_card_to_spend(monkeypatch, extra):
    mem, cur = fight(monkeypatch, **extra)
    assert rules._dying_with_egg(mem, cur)


def test_a_card_gate_that_asks_about_the_egg_does_not_recurse(monkeypatch):
    # _card_damage_gate -> _score_pressure -> _dying_with_egg -> here again.
    mem, cur = fight(monkeypatch)
    asked = []
    monkeypatch.setattr(rules, '_card_damage_gate', lambda m, c, card, **_: (
        asked.append(rules._dying_with_egg(m, c)), {'allowed': True})[1])
    assert not rules._dying_with_egg(mem, cur)
    assert asked == [True]              # the inner answer leaves the exception out
    assert not rules._WEIGHING_UNHURT


def test_the_guard_is_released_when_the_gate_fails(monkeypatch):
    mem, cur = fight(monkeypatch)
    monkeypatch.setattr(rules, '_card_damage_gate', lambda *a, **k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        rules._unhurt_with_cards(mem, cur)
    assert not rules._WEIGHING_UNHURT
