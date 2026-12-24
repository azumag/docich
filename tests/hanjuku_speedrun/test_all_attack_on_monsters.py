"""An ALL technique strikes one monster several times (owner 2026-12-24, g1841 20:01)."""
import pytest

from .test_hanjuku_monster_attack_policy import attack_skills, choose


@pytest.fixture(autouse=True)
def _chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


@pytest.mark.parametrize('enemy', ['だいまおう', 'ハニワゴーレム'])
def test_the_rider_uses_dragon_attack_on_a_boss_or_a_monster(enemy):
    assert choose('にんげんライダー', enemy, *attack_skills('にんげんライダー')) == 'skill1'


@pytest.mark.parametrize('name, choice', [
    ('バール', 'skill2'), ('ムーンマッスル', 'skill2'), ('レッドドラゴン', 'skill2'),
    ('マシンナイト', 'skill1'), ('クレクレ', 'skill2')])
def test_long_combos_and_only_attacks_stay(name, choice):
    assert choose(name, 'だいまおう', *attack_skills(name)) == choice


def test_a_lone_general_still_gets_the_single_strike():
    assert choose('にんげんライダー', 'キャンディー', *attack_skills('にんげんライダー'),
                  battle={'enemy_soldiers': 0}) == 'skill2'
