"""威力0 does not mean "no effect" (owner 2026-12-22), and skull soldiers count.

Sources: wikiwiki hjksfc エッグモンスター/攻撃データ and
https://triplequotation.web.fc2.com/Analyze/SFC_EggHero/EggHero.html .
Live figures come from g1742/g1754 decision logs; the two PNGs are native
g1754 frames of chapter 12.
"""
from pathlib import Path
from types import SimpleNamespace

import pytest

from docich import hanjuku_reference as reference
from docich.comment import hanjuku_glossary
from docich.hanjuku.flows.battle_menus import _monster_enemy_soldiers
from docich.hanjuku.judgment import events
from docich.hanjuku_pixels import read_png
from docich.hanjuku_screen import parse

ROOT = Path(__file__).parent / 'fixtures/hanjuku'


def choose(ally, ally_hp, enemy, enemy_hp, soldiers=None):
    first, second = reference.MONSTER_SKILLS[ally]
    evidence = {}
    slot = events._monster_attack_policy_default(
        'ally', SimpleNamespace(name=ally, hp=ally_hp), SimpleNamespace(name=enemy, hp=enemy_hp),
        [first, second], first, second, ally_hp, enemy_hp,
        {'battle': {} if soldiers is None else {'enemy_soldiers': soldiers}}, evidence=evidence)
    return {'skill1': first, 'skill2': second}.get(slot), evidence


def chikyu(ally_hp, enemy, enemy_hp):
    return events._monster_chikyu_choice(
        'ally', SimpleNamespace(name='ちきゅうちゃん', hp=ally_hp),
        SimpleNamespace(name=enemy, hp=enemy_hp), reference.MONSTER_SKILLS['ちきゅうちゃん'])


def test_every_classified_technique_is_a_zero_power_row():
    zero = {row[0] for data in reference.MONSTER_ATTACK_DATA.values()
            for row in data.values() if row[1] == 0 and row[2] == 0}
    classified = (reference.MONSTER_HALVE_SKILLS | reference.MONSTER_SELF_DESTRUCT_SKILLS
                  | reference.MONSTER_DRAIN_SKILLS | set(reference.MONSTER_STATUS_ONLY_SKILLS))
    assert classified <= zero
    assert set(reference.MONSTER_STATUS_ONLY_SKILLS.values()) <= set(reference.STATUS_DURATION)
    assert {row[0] for data in reference.MONSTER_ATTACK_DATA.values() for row in data.values()
            if row[5]} == reference.MONSTER_SELF_DESTRUCT_SKILLS


@pytest.mark.parametrize('ally,ally_hp,enemy,enemy_hp,soldiers,want', [
    ('ウイナッツォ', 398, 'メデューサ', 277, None, 'こたつでねむれ'),   # live: あついおでん took 103
    ('ウイナッツォ', 398, 'メデューサ', 100, None, 'あついおでん'),
    ('バブリー', 999, 'クーモン', 1600, None, 'シルキーミスト'),        # 1/8 beats a hardened boss
    ('ボルシチ', 100, 'クーモン', 900, None, 'げきからカレー'),
    ('てつじん８ごう', 481, 'ハイパーボイルド', 200, 0, 'サイシュウヘイキ'),  # a final form is a boss, not a general
    ('ボルシチ', 270, 'クーモン', 900, None, 'ちゃんこ'),              # nothing to drain back
    ('スモーキーガスト', 602, 'ジン', 97, 0, 'ちっそくスモーク'),
    ('スモーキーガスト', 602, 'ジン', 97, 5, 'けむにまく'),            # the soldiers first
    ('スモーキーガスト', 602, 'ジン', 97, None, 'けむにまく'),
    ('バリゾーゴン', 40, 'ジン', 97, 0, 'ばらす'),
])
def test_sure_hit_hp_loss_is_compared_with_damage(ally, ally_hp, enemy, enemy_hp, soldiers, want):
    skill, evidence = choose(ally, ally_hp, enemy, enemy_hp, soldiers)
    assert skill == want, evidence


def test_status_technique_only_when_losing_and_never_against_a_boss():
    assert choose('メデューサ', 497, 'てんりゅう', 1216)[0] == 'せきぞうにおなり'
    skill, evidence = choose('サマカンテ', 614, 'クーモン', 1600)
    assert (skill, evidence['rule']) == ('ホットないちげき', 'boss_resists_status')
    assert evidence['use_policy_while_behind'] is True
    assert choose('メデューサ', 497, 'ニンフ', 100)[0] == 'おうふくビンタ'


def test_self_destruct_by_opponent_kind():
    # A general and his soldiers are wiped out: spend a summon about to fall.
    assert choose('ウッドボール', 233, 'ジン', 97, 3)[0] == 'たいあたり'
    assert choose('ウッドボール', 70, 'ジン', 97, 3)[0] == 'ばくはつする'
    # A monster loses the user's remaining HP, so the blast must really kill it.
    assert choose('ウッドボール', 200, 'てんりゅう', 90)[0] == 'ばくはつする'
    assert choose('ウッドボール', 100, 'てんりゅう', 90)[0] == 'たいあたり'
    # A boss loses 1/8 of its maximum (2345 // 8 = 293).
    assert choose('てつじん８ごう', 481, 'エッグママ', 270)[0] == 'サイシュウヘイキ'
    assert choose('てつじん８ごう', 9999, 'エッグママ', 1000)[0] == 'コダイミサイル'


@pytest.mark.parametrize('ally_hp,enemy,enemy_hp,want', [
    (343, 'エッグママ', 261, 'skill2'),      # live 12-18 09:48: だいじしん lost the summon
    (9999, 'エッグママ', 951, 'skill1'),
    (9654, 'てんりゅう', 1216, 'skill1'),
    (819, 'てんりゅう', 152, 'skill2'),      # live 12-22 20:24: だいじしん lost the summon
    (134, 'てんりゅう', 130, 'skill1'),      # the blast would leave it alive
])
def test_chikyu_blast_finishes_a_monster_or_boss(ally_hp, enemy, enemy_hp, want):
    assert chikyu(ally_hp, enemy, enemy_hp) == want


def test_halving_menu_is_not_attackless_and_is_not_latched_after_one_use():
    kiss = list(reference.MONSTER_SKILLS['くちびるナイト'])
    ally, enemy = SimpleNamespace(name='くちびるナイト', hp=100), SimpleNamespace(name='コマイヌ', hp=200)
    assert not events._monster_menu_attackless('ally', ally, enemy, kiss)
    ally = SimpleNamespace(name='ウイナッツォ', hp=398)
    skills = list(reference.MONSTER_SKILLS['ウイナッツォ'])
    assert events._monster_status_repeat_slots('ally', ally, enemy, skills) == ()


def test_native_skull_army_is_counted():
    screen = parse(read_png(ROOT / 'g1754-ch12-skull-army-monster-menu.png'))
    assert screen.kind == 'monster_menu' and screen.enemy_skull_army is True
    assert screen.field_soldiers == (None, 6)
    mem = {'battle': {}}
    assert _monster_enemy_soldiers(screen, mem, SimpleNamespace(name='ジン')) == 6
    assert parse(read_png(ROOT / 'g1754-ch12-skull-army-two-left.png')).field_soldiers[1] == 2


def test_scenery_with_skull_inks_is_not_a_skull_army():
    screen = parse(read_png(ROOT / 'g1133-ch6-oceana-target-marker.png'))
    assert screen.enemy_skull_army is False


def test_comment_memo_states_what_the_technique_does():
    memo = hanjuku_glossary._monster_memo('ちきゅうちゃん')
    assert '最大HPの1/8' in memo and '全滅' in memo and '残りHP分' in memo and '現在HPの1/8' in memo
    assert '石化' in hanjuku_glossary._monster_memo('メデューサ')
    assert '効果なし' in hanjuku_glossary._monster_memo('ウゴカザル')
