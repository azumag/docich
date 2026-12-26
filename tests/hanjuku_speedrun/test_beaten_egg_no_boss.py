"""Owner 2026-12-26: a general worth retreating stays away from the boss once his egg broke (v2362)."""
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle_menus
from docich.hanjuku_speedrun.hanjuku.flows import map as map_flow
from docich.hanjuku_speedrun.hanjuku.flows import recall
from docich.hanjuku_speedrun.hanjuku.flows.post_month_status import _tasks
from docich.hanjuku_speedrun.hanjuku.strategy.rta_chart import kept_from_boss
from docich.hanjuku_speedrun.hanjuku.state import egg_memory, regions
from docich.hanjuku_speedrun.hanjuku.strategy import orders, rta_chart
from docich.hanjuku_speedrun.hanjuku_policy import pad


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def memory(chapter=4, **extra):
    return {'chapter': chapter, 'tick': 1000, 'captured': [], 'lost': [], '_records': [], **extra}


def beaten(*names, **extra):
    mem = memory(**extra)
    for name in names:
        egg_memory.note_beaten(mem, name)
    return mem


def test_the_menu_that_returns_beside_a_living_enemy_marks_the_egg():
    # 16:09:48: ローラーキラー stood at 69 and ゼウス commanded again.
    mem = memory()
    battle = {'ally': 'ゼウス', 'enemy': 'シェーブル', 'side': 'defense', 'ally_egg_summoned': True}
    screen = SimpleNamespace(egg_rows=[SimpleNamespace(side='ally', name='ゼウス', hp=72),
                                       SimpleNamespace(side='enemy', name='ローラーキラー', hp=69)])
    battle_menus._note_ally_egg_end(screen, mem, battle, [])
    assert battle['ally_egg_lost'] and kept_from_boss(mem, 'ゼウス')


def test_only_a_general_worth_retreating_is_kept_away():
    mem = beaten('ゼウス', 'リースリング', 'どうし')
    assert kept_from_boss(mem, 'ゼウス')
    assert not kept_from_boss(mem, 'リースリング') and not kept_from_boss(mem, 'どうし')
    assert not kept_from_boss(mem, 'ヴィーナス')


def test_a_usable_egg_read_later_or_a_new_chapter_takes_it_back():
    mem = beaten('ゼウス')
    egg_memory.invalidate_uses(mem)                                     # a payment mends nothing
    egg_memory.observe(mem, 'ゼウス', egg='ワンダーエッグ', uses=0, source=egg_memory.STATUS)
    egg_memory.observe(mem, 'ゼウス', egg='ワンダーエッグ', uses=3, source=egg_memory.RECOVERY)
    egg_memory.observe(mem, 'ゼウス', egg='ワンダーエッグ', source=egg_memory.SCREEN)
    assert kept_from_boss(mem, 'ゼウス')
    egg_memory.observe(mem, 'ゼウス', egg='ワンダーエッグ', uses=4, source=egg_memory.SORTIE)
    assert not kept_from_boss(mem, 'ゼウス')
    egg_memory.observe(mem, 'ゼウス', broken=True, source=egg_memory.STATUS)
    assert kept_from_boss(mem, 'ゼウス')
    assert egg_memory.BEATEN in regions.chapter_scoped_keys()


def test_the_boss_wave_leaves_him_out_and_a_plain_castle_does_not():
    mem = beaten('ゼウス')
    names = ['ゼウス', 'ヴィーナス', 'アルテミス', 'リースリング']
    boss = {'general': 'ゼウス', 'source': 'ビクトリア', 'target': '四季王城(北西)', 'purpose': 'attack'}
    assert 'ゼウス' not in orders._order_hero_alternatives(boss, mem, names)
    assert 'ゼウス' in orders._order_hero_alternatives({**boss, 'target': 'マラコビア'}, mem, names)
    assert rta_chart.hands_off(mem, boss)
    assert not rta_chart.hands_off(mem, {**boss, 'target': 'マラコビア'})
    assert not rta_chart.hands_off(mem, {**boss, 'general': 'ヴィーナス'})


def test_his_camp_at_the_door_is_not_sent_in_again():
    march = {'general': 'ゼウス', 'source': 'アバロン', 'target': 'ボス', 'status': 'overdue', 'tick': 100}
    assert map_flow.boss_door_candidate(memory(3, world={'sorties': {'a': march}})) == ('a', 'ゼウス')
    assert map_flow.boss_door_candidate(beaten('ゼウス', chapter=3, world={'sorties': {'a': march}})) is None


def test_the_monthly_walk_brings_his_camp_home():
    info = {'location': 'camp', 'marker': {'castle_candidate': 'ボス'}, 'hp': 85, 'max_hp': 85, 'broken': False}
    kinds = [_tasks({'ゼウス': info}, ['ゼウス'], chapter=3, mem=mem)[0]['kind']
             for mem in (memory(3), beaten('ゼウス', chapter=3))]
    assert kinds == ['boss_move', 'recall']


@pytest.mark.parametrize('rows', [[('ally', 'ゼウス', 72)], [('ally', '読めない名前', 200), ('enemy', 'ローラーキラー', 69)]])
def test_no_enemy_left_or_an_unread_monster_is_no_proof(rows):
    mem = memory()
    battle = {'ally': 'ゼウス', 'enemy': 'シェーブル', 'ally_egg_summoned': True}
    screen = SimpleNamespace(egg_rows=[SimpleNamespace(side=s, name=n, hp=h) for s, n, h in rows])
    battle_menus._note_ally_egg_end(screen, mem, battle, [])
    assert not kept_from_boss(mem, 'ゼウス')


@pytest.mark.parametrize('step', [recall._boss_move_dest_step, recall._boss_redirect_dest_step])
def test_a_camp_order_at_the_boss_is_dropped_before_it_is_confirmed(monkeypatch, step):
    monkeypatch.setattr(recall, 'recall_y_jump_transition_step', lambda screen, mem: None)
    state = {'general': 'ゼウス', 'target': [10, 10], 'goal': 'ボス', 'boss_move': True}
    mem = beaten('ゼウス', chapter=3, flow={'recall': state})
    assert step(SimpleNamespace(kind='map'), mem, None, state, None) == [pad('b')]
    assert 'recall' not in mem['flow']
