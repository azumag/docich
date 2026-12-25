"""v2296: name a lone roof by evidence, finish a 1-HP monster by hand, hold A after egg / 奥の手."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun import hanjuku_chart as chart
from docich.hanjuku_speedrun import hanjuku_policy as p
from docich.hanjuku_speedrun.hanjuku.flows import battle_menus, okunote, recall
from docich.hanjuku_speedrun.hanjuku.os_layer.readers import _cursor
from docich.hanjuku_speedrun.hanjuku.state.regions import flow
from docich.hanjuku_speedrun.hanjuku.strategy.orders import _recall_goal
from docich.hanjuku_speedrun.hanjuku_pixels import read_png
from docich.hanjuku_speedrun.hanjuku_screen import own_camps, parse

FIXTURES = Path(__file__).parent.parent / 'fixtures/hanjuku'
OWN = ['アルマムーン', 'クラボニア', 'タタール', 'ゴンダル', 'ジャンセニア', 'タプロベイン',
       'チリベット', 'マランマ']


@pytest.fixture(autouse=True)
def speedrun(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def landing():
    """g1841 15:52:17: SELECT landed on クラボニア with a camp of ours beside it."""
    frame = read_png(FIXTURES / 'g1841-landing-kurabonia-camp.png')
    camp = own_camps(frame)[0]
    mem = {'chapter': 11, 'captured': list(OWN), '_records': [], 'tick': 100}
    state = flow(mem)['recall'] = {'stage': 'menu', 'steps': 0, 'target': list(camp['target'])}
    return parse(frame), frame, mem, state


def test_a_lone_roof_is_not_given_a_name_without_evidence():
    _, frame, mem, _ = landing()
    assert recall._visible_own_candidates(mem, frame) == []


def test_the_landing_castle_places_the_camp_and_names_its_roof():
    screen, frame, mem, state = landing()
    recall.bind_camp_from_castle(screen, mem, 'クラボニア')
    cell = chart.castles(11)['クラボニア']
    assert max(abs(state['camp_world'][i] - cell[i]) for i in (0, 1)) < 120
    assert [c['castle'] for c in recall._visible_own_candidates(mem, frame)] == ['クラボニア']
    assert _recall_goal(mem) == 'クラボニア'
    assert _cursor(screen)


def chiffon(hp=1, **battle):
    screen = parse(read_png(FIXTURES / 'g1841-chiffon-grandpapa-hp1.png'))
    assert screen.kind == 'egg_battle_menu'
    assert [(r.name, r.hp, r.side) for r in screen.egg_rows] == [
        ('シフォン', 31, 'ally'), ('グランドパパ', 1, 'enemy')]
    screen.egg_rows[1].hp = hp
    mem = {'chapter': 11, 'egg_uses': {'シフォン': 4}, 'battle': {
        'ally': 'シフォン', 'enemy': 'ブリオッシュ', 'ally_hp': 31, 'enemy_hp': 60,
        'start_ally_hp': 62, 'start_enemy_hp': 60, 'side': 'attack', 'castle': 'アエンタール',
        'planned_cards': [], 'cards_used': [], 'card_evidence_version': 1, **battle}}
    return p.egg_battle_step(screen, mem), [r['decision'] for r in mem['_records']]


def test_a_monster_at_one_hp_is_finished_by_hand():
    actions, seen = chiffon()
    assert 'battle_weak_summon_finish' in seen
    assert actions == [p.pad('up')]                       # もうこうげき -> こうげき


def test_a_healthy_monster_still_meets_the_egg():
    _, seen = chiffon(hp=350)
    assert 'battle_weak_summon_finish' not in seen


def test_the_next_card_gets_a_fresh_look_at_the_box():
    _, seen = chiffon(hp=350, planned_cards=['グリンボー', 'ファバード'], ally_egg_summoned=False,
                      cards_selected=['グリンボー'], summon_card_scroll=3,
                      summon_card_flow_stall={'scope': ['グリンボー', 'announce'], 'observations': 2},
                      card_flow={'card': 'グリンボー', 'stage': 'announce', 'selection_planned': True},
                      ally_hp_unread=False, egg_selected=9)
    assert 'battle_summon_card_exhausted' not in seen


@pytest.mark.parametrize('kind', ['battle_menu', 'egg_battle_menu'])
def test_a_chosen_egg_is_followed_by_the_long_hold(kind):
    mem = {'tick': 1, 'battle': {}}
    battle_menus._note_egg_selected(mem)
    got = battle_menus.summon_turn_hold(parse(read_png(FIXTURES / 'g1841-chiffon-grandpapa-hp1.png')),
                                        mem, kind, [p.pad('a')])
    assert got[0] == p.pad('a') and got[-1]['until'] == 'command'


def test_only_an_okunote_item_is_followed_by_a_short_hold():
    mem = {'tick': 1}
    okunote.selected(mem, {}, candidate=False)
    assert battle_menus.summon_turn_hold(None, mem, 'battle_menu', [p.pad('a')]) == [p.pad('a')]
    okunote.selected(mem, {}, candidate=True)
    got = battle_menus.summon_turn_hold(None, mem, 'okunote_menu', [p.pad('a')])
    assert len(got) == 3 and 'until' not in got[-1]
