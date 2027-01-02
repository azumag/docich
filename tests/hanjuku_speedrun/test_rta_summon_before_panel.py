"""The enemy summons before any battle panel was read (g1841 2026-12-25 23:51)."""
from pathlib import Path

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle_menus as B
from docich.hanjuku_speedrun.hanjuku.flows import battle as battle_flow
from docich.hanjuku_speedrun.hanjuku.orchestrator import decide
from docich.hanjuku_speedrun.hanjuku.os_layer.pixels import read_png
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Battle, EggRow, Screen


def meet(monkeypatch, chart='1', ally=('ブリオッシュ', 60), text='こうげきもうこうげきたまごをつかう'):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', chart)
    order = {'step': 'A:1', 'general': 'ブリオッシュ', 'source': 'ヘリオポリス', 'target': 'ボス',
             'purpose': 'attack', 'cards': ['ファバード'] * 3}
    mem = {'chapter': 12, 'tick': 100, 'captured': ['ヘリオポリス'], '_records': [],
           'plan': {'card_override': {'A:1': ['ファバード'] * 3}},
           'world': {'launched_orders': {'A:1': {**order, 'confirmation_tick': 60}},
                     'sorties': {'A:1': {'general': 'ブリオッシュ', 'source': 'ヘリオポリス', 'target': 'ボス',
                                         'status': 'en_route', 'purpose': 'attack', 'tick': 60}}}}
    screen = Screen([], None, text, kind='egg_battle_menu')
    screen.egg_rows = [EggRow(*ally, 'ally', 191), EggRow('ラビットサタン', 513, 'enemy', 207)]
    return mem, B.egg_battle_step(screen, mem)


def test_the_menu_opens_the_record_and_the_carried_cards_come_first(monkeypatch):
    mem, actions = meet(monkeypatch)
    battle = mem['battle']
    assert (battle['ally'], battle['ally_hp'], battle['enemy']) == ('ブリオッシュ', 60, None)
    assert battle['step'] == 'A:1'
    decisions = [r['decision'] for r in mem['_records']]
    assert 'battle_summon_menu_adopted' in decisions and 'battle_summon_card_scroll' in decisions
    assert [a['buttons'] for a in actions if a['type'] == 'pad'][0] == ['down']


@pytest.mark.parametrize('kwargs', [{'chart': '0'}, {'ally': ('ブリオッシュ', 600)}, {'ally': ('あけまつ', 81)}])
def test_nothing_is_opened_on_a_monster_or_a_misread(monkeypatch, kwargs):
    mem, _ = meet(monkeypatch, **kwargs)
    assert not mem.get('battle')


FIXTURES = Path(__file__).resolve().parents[1] / 'fixtures/hanjuku'


def road_battle(monkeypatch, *names):
    """g2025 2027-01-01 13:34:11-13:34:42: フェデリーニ met ジェラート on the road
    to the boss; the egg came out before any panel was read."""
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')
    cards = ['マグネガキン', 'ファバード', 'ファバード']
    order = {'step': 'A:1', 'general': 'フェデリーニ', 'source': 'タタール', 'target': 'ボス',
             'purpose': 'attack', 'cards': cards}
    state = {'policy': {
        'chapter': 11, 'month': '8-9', 'tick': 100, '_records': [],
        'plan': {'card_override': {'A:1': cards}},
        'world': {'launched_orders': {'A:1': {**order, 'confirmation_tick': 60}},
                  'sorties': {'A:1': {'general': 'フェデリーニ', 'source': 'タタール', 'target': 'ボス',
                                      'status': 'en_route', 'purpose': 'attack', 'tick': 60}}}}}
    records = []
    for name in names:
        _, state = decide(read_png(FIXTURES / f'g2025-{name}.png'), state)
        records += state['policy'].pop('_records', None) or []
    return state['policy'], records


def test_the_panel_after_the_summon_names_the_enemy_and_his_hp(monkeypatch):
    mem, _ = road_battle(monkeypatch, 'adopted-summon-menu', 'adopted-enemy-panel')
    assert mem['battle']['enemy'] is None          # one reading is not enough
    mem, _ = road_battle(monkeypatch, 'adopted-summon-menu', 'adopted-enemy-panel', 'adopted-enemy-panel')
    battle = mem['battle']
    assert (battle['enemy'], battle['enemy_hp'], battle['ally_hp']) == ('ジェラート', 49, 4)
    assert battle['start_enemy_hp'] == 49
    assert battle['step'] == 'A:1'


def test_the_general_who_fell_after_the_summon_leaves_the_march(monkeypatch):
    mem, _ = road_battle(monkeypatch, 'adopted-summon-menu', 'adopted-enemy-panel', 'adopted-enemy-defeat',
                         'adopted-enemy-defeat', 'ch11-first-map', 'ch11-first-map')
    assert not mem.get('battle')
    sortie = mem['world']['sorties'].get('A:1') or {}
    assert sortie.get('status') != 'en_route'
    assert sortie.get('fell') is True and sortie.get('road_defeat')
    assert not sortie.get('road_stalemates')


def adopt(mem, *panels):
    return [battle_flow._adopted_enemy_panel(mem, mem['battle'], Battle(*p)) for p in panels]


def test_the_name_is_recorded_once_and_the_start_hp_is_the_first_reading(monkeypatch):
    mem, _ = meet(monkeypatch)
    assert adopt(mem, ('ジェラート', 49, 'ブリオッシュ', 20), ('ジェラート', 0, 'ブリオッシュ', 20),
                 ('ジェラート', 0, 'ブリオッシュ', 20)) == [False, True, None]
    assert (mem['battle']['start_enemy_hp'], mem['battle']['enemy_hp']) == (49, 0)
    assert [r['decision'] for r in mem['_records']].count('battle_summon_enemy_named') == 1


@pytest.mark.parametrize('panel', [('ジェラート', 49, 'カシュー', 20), ('ジェラート', 0, 'ブリオッシュ', 0),
                                   ('ジェラート', 999, 'ブリオッシュ', 20), ('ブリオッシュ', 20, 'ブリオッシュ', 20),
                                   ('ラビットサタン', 49, 'ブリオッシュ', 20),
                                   ('せいめいたい', 400, 'ブリオッシュ', 20), ('クイーン', 60, 'ブリオッシュ', 20)])
def test_another_general_or_a_misread_is_not_taken_for_this_fight(monkeypatch, panel):
    mem, _ = meet(monkeypatch)
    assert adopt(mem, panel, panel, panel) == [None] * 3
    assert mem['battle']['enemy'] is None and mem['battle']['ally'] == 'ブリオッシュ'


def test_the_two_readings_must_follow_each_other(monkeypatch):
    mem, _ = meet(monkeypatch)
    good, other = ('ジェラート', 49, 'ブリオッシュ', 20), ('ジェラート', 49, 'カシュー', 20)
    assert adopt(mem, good, other, good) == [False, None, False]
    battle_flow.battle_step(Screen([], None, '', kind='battle'), mem)
    assert adopt(mem, good) == [False]


def test_the_cards_planned_against_this_enemy_are_taken_up(monkeypatch):
    mem, _ = meet(monkeypatch)
    monkeypatch.setattr(battle_flow, '_planned_battle_cards',
                        lambda mem, cur, enemy: ['ファバード'] if enemy == 'ジェラート' else [])
    mem['battle']['planned_cards'] = []
    adopt(mem, *[('ジェラート', 49, 'ブリオッシュ', 20)] * 2)
    assert mem['battle']['planned_cards'] == ['ファバード']


def test_a_win_by_the_monster_is_a_win_and_its_end_is_hurried(monkeypatch):
    """g2059 2027-01-02 14:39:36-14:39:45: デュオニソス's first panel read エシャロット 0."""
    mem, _ = meet(monkeypatch, ally=('デュオニソス', 54))
    mem['world']['sorties']['A:1']['general'] = mem['world']['launched_orders']['A:1']['general'] = 'デュオニソス'
    state, sent, records = {'policy': mem}, [], []
    for name in ['panel'] * 3 + ['map'] * 2:
        actions, state = decide(read_png(FIXTURES / f'g2059-summon-win-{name}.png'), state)
        sent.append(any('a' in (a.get('buttons') or ()) for a in actions))
        records += state.pop('_records', None) or []
    result = next(r for r in records if r['decision'] == 'battle_result')
    assert sent[1:3] == [True, True]
    assert (result['outcome'], result['enemy']) == ('win', 'エシャロット')
    assert not [r for r in records if r['decision'] == 'sortie_road_stalemate']


def test_a_castle_won_by_the_monster_is_taken(monkeypatch):
    mem, _ = meet(monkeypatch)
    mem['battle'].update(side='attack', castle='タプロベイン')
    adopt(mem, *[('ジェラート', 0, 'ブリオッシュ', 20)] * 2)
    assert (mem['battle']['start_enemy_hp'], mem['battle']['enemy_hp']) == (49, 0)
    battle_flow.battle_end(mem, 'map', panel_changed=True)
    assert 'タプロベイン' in mem['captured']


def test_the_castles_next_defender_follows_the_one_the_monster_beat(monkeypatch):
    mem, _ = meet(monkeypatch)
    mem['battle'].update(side='attack', castle='タプロベイン')
    for panel in [('ジェラート', 0, 'ブリオッシュ', 20)] * 2 + [('アテナ', 66, 'ブリオッシュ', 20)] * 2:
        battle_flow.battle_step(Screen([], None, '', kind='battle', battle=Battle(*panel)), mem)
    assert (mem['battle']['enemy'], mem['battle']['castle']) == ('アテナ', 'タプロベイン')
    assert 'タプロベイン' not in mem['captured']


@pytest.mark.parametrize('second,found', [((0, 0), None), ((30, 20), (30, 30))])
def test_a_half_drawn_or_misread_zero_is_not_the_end(monkeypatch, second, found):
    mem, _ = meet(monkeypatch)
    adopt(mem, ('ジェラート', 0, 'ブリオッシュ', 20), ('ジェラート', second[0], 'ブリオッシュ', second[1]))
    battle = mem['battle']
    assert (battle['enemy'] and (battle['start_enemy_hp'], battle['enemy_hp'])) == found
