"""Our egg stays home once the enemy's is gone and the melee is even (g1841, 2026-12-24)."""
import pytest

from docich.hanjuku_speedrun.hanjuku.judgment import battle as rules


def fight(ally_hp=24, enemy='ヘスティア', enemy_hp=25, **extra):
    return {'ally': 'ココット', 'ally_hp': ally_hp, 'start_ally_hp': 24, 'side': 'attack',
            'enemy': enemy, 'enemy_hp': enemy_hp, 'start_enemy_hp': enemy_hp,
            'enemy_egg_drop_confirmed': True, 'cards_selected': ['グリンボー'], **extra}


def opens_egg(cur):
    return rules._egg_before_retreat({'egg_uses': {'ココット': 3}}, cur)


def test_an_even_fight_after_the_enemy_dropped_his_egg_is_melee_only():
    assert not opens_egg(fight())
    assert not rules._survival_needed(fight())


@pytest.mark.parametrize('cur', [
    fight(enemy_egg_drop_confirmed=False),
    fight(side='defense'),
    fight(enemy='キール', enemy_hp=65),
    fight(enemy='ヘパイストス', enemy_hp=49, ally_soldiers=5, enemy_soldiers=6, card_soldiers_current=True),
    fight(ally_hp=16, enemy_hp=20, start_enemy_hp=25),
], ids=['egg_not_dropped', 'defense', 'stronger_enemy', 'larger_army', 'worn_down'])
def test_the_egg_still_answers_a_dangerous_fight(cur):
    assert opens_egg(cur)
