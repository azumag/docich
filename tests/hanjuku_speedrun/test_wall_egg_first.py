"""Owner 2026-12-26: our egg goes before his check at the wall (v2367).

g1874 16:31 ミヒラギアン: ヴィーナス 82 against アテナ 66, thought 1.
"""
from types import SimpleNamespace

import pytest

from docich.hanjuku_speedrun.hanjuku.flows import battle as flow
from docich.hanjuku_speedrun.hanjuku.flows import battle_menus
from docich.hanjuku_speedrun.hanjuku.judgment import battle
from docich.hanjuku_speedrun.hanjuku.os_layer.screen import Battle, Screen


@pytest.fixture(autouse=True)
def _chart_on(monkeypatch):
    monkeypatch.setenv('DOCICH_HANJUKU_RTA_CHART', '1')


def _mem(**now):
    return {'chapter': 4, 'tick': 1, 'egg_uses': {'ヴィーナス': 3}, **now}


def _fight(**now):
    return {'ally': 'ヴィーナス', 'enemy': 'アテナ', 'side': 'defense', 'castle': 'ミヒラギアン',
            'start_ally_hp': 82, 'start_enemy_hp': 66, 'ally_hp': 82, 'enemy_hp': 26,
            'ally_soldiers': 1, 'enemy_soldiers': 0, 'card_soldiers_current': True,
            'enemy_panel_egg_seen': True, 'ally_panel_egg_seen': True, 'melee_fronts': (30, 145), **now}


@pytest.mark.parametrize('hp, due', [(46, False), (36, False), (26, True), (16, True), (20, False), (10, False)])
def test_two_exchanges_ahead_of_his_check(hp, due):
    assert battle._wall_egg_due(_mem(), _fight(enemy_hp=hp)) is due


@pytest.mark.parametrize('now', [
    {'side': 'attack'}, {'enemy_soldiers': 2}, {'enemy_soldiers': None}, {'enemy_panel_egg_seen': False},
    {'melee_fronts': (100, 220)}, {'melee_fronts': None}, {'event_duel': True}, {'enemy_summon_observed': True}])
def test_otherwise_the_melee_goes_on(now):
    assert not battle._wall_egg_due(_mem(), _fight(**now))


def test_without_our_egg_there_is_nothing_to_open():
    assert not battle._wall_egg_due(_mem(egg_uses={'ヴィーナス': 0}), _fight())


def _alfalfa_clash(**now):
    """g1990 06:41:54-57: passive exchanges kept the clash risk alive."""
    base = {'ally': 'ビシソワーズ', 'enemy': 'アルファルファ', 'castle': 'アルカ',
            'start_ally_hp': 27, 'start_enemy_hp': 38, 'ally_hp': 27, 'enemy_hp': 30,
            'ally_soldiers': None, 'enemy_soldiers': None,
            'card_soldiers_current': False, 'melee_fronts': (30, 110)}
    base.update(now)
    return _fight(**base)


def _alfalfa_screen(fronts=(30, 110)):
    return Screen([], None, '', kind='battle', melee_fronts=fronts, field_soldiers=(None, None),
                  battle=Battle('アルファルファ', 30, 'ビシソワーズ', 27, enemy_egg=True, ally_egg=True))


def _live_alfalfa_mem():
    return _mem(egg_uses={'ビシソワーズ': 1}, battle=_alfalfa_clash(),
                plan={'attack': {'side': 'defense', 'castle': 'アルカ'}})


def _pressed_b(actions):
    return 'b' in str([a.get('button') or a.get('buttons') for a in actions])


@pytest.mark.parametrize('holds, due', [(0, False), (1, False), (2, True), (3, True)])
def test_a_persistent_clash_zone_is_preempted_even_with_unread_soldiers(holds, due):
    mem = _mem(egg_uses={'ビシソワーズ': 1})
    assert battle._wall_egg_due(mem, _alfalfa_clash(clash_zone_holds=holds)) is due


def test_total_zone_holds_alone_do_not_preempt_a_single_clash():
    mem = _mem(egg_uses={'ビシソワーズ': 1})
    cur = _alfalfa_clash(egg_zone_holds=3, clash_zone_holds=0)
    assert not battle._wall_egg_due(mem, cur)


def test_measured_enemy_soldiers_do_not_cancel_the_persistent_clash_preempt():
    mem = _mem(egg_uses={'ビシソワーズ': 1})
    cur = _alfalfa_clash(clash_zone_holds=2, ally_soldiers=6, enemy_soldiers=6,
                         card_soldiers_current=True)
    assert battle._wall_egg_due(mem, cur)


def test_the_live_clash_zone_opens_the_menu_in_time():
    mem = _mem(egg_uses={'ビシソワーズ': 1},
               battle=_alfalfa_clash(clash_zone_holds=2),
               plan={'attack': {'side': 'defense', 'castle': 'アルカ'}})
    screen = Screen([], None, '', kind='battle', melee_fronts=(30, 110), field_soldiers=(None, None),
                    battle=Battle('アルファルファ', 30, 'ビシソワーズ', 27, enemy_egg=True, ally_egg=True))
    actions = flow.battle_step(screen, mem)
    assert 'b' in str([a.get('button') or a.get('buttons') for a in actions]), actions


def test_the_live_clash_zone_counts_two_holds_before_opening():
    mem = _live_alfalfa_mem()
    cur = mem['battle']
    first = flow.battle_step(_alfalfa_screen(), mem)
    assert not _pressed_b(first), first
    assert cur.get('clash_zone_holds') == 1
    second = flow.battle_step(_alfalfa_screen(), mem)
    assert not _pressed_b(second), second
    assert cur.get('clash_zone_holds') == 2
    third = flow.battle_step(_alfalfa_screen(), mem)
    assert _pressed_b(third), third
    assert cur.get('wall_egg_due') is True


def test_a_safe_frame_restarts_the_live_clash_zone_count():
    mem = _live_alfalfa_mem()
    cur = mem['battle']
    flow.battle_step(_alfalfa_screen(), mem)
    assert cur.get('clash_zone_holds') == 1
    flow.battle_step(_alfalfa_screen((48, 200)), mem)
    assert not cur.get('clash_zone_holds')
    first = flow.battle_step(_alfalfa_screen(), mem)
    assert not _pressed_b(first), first
    assert cur.get('clash_zone_holds') == 1
    second = flow.battle_step(_alfalfa_screen(), mem)
    assert not _pressed_b(second), second
    assert cur.get('clash_zone_holds') == 2
    third = flow.battle_step(_alfalfa_screen(), mem)
    assert _pressed_b(third), third


def test_the_menu_is_opened_and_our_egg_chosen():
    cur = _fight()
    assert not battle._survival_needed(dict(cur))
    assert battle._hold_melee_egg(_mem(), dict(cur), {'たまごをつかう'})
    cur['wall_egg_due'] = True
    assert battle._survival_needed(cur)
    assert not battle._hold_melee_egg(_mem(), cur, {'たまごをつかう'})


def test_the_panel_sets_and_clears_it(monkeypatch):
    mem, cur = _mem(), _fight(enemy_hp=36)
    seen = []
    monkeypatch.setattr(flow, '_record', lambda mem, name, **kw: seen.append(name))

    def look(hp):
        panel = SimpleNamespace(enemy='アテナ', ally='ヴィーナス', enemy_hp=hp, ally_hp=82, enemy_egg=True, ally_egg=True)
        screen = SimpleNamespace(kind='battle', battle=panel, melee_fronts=(30, 145), field_soldiers=(1, 0))
        flow._card_battle_reading(screen, cur, mem)
        return cur.get('wall_egg_due', False)
    assert [look(36), look(26), look(16)] == [False, True, True]
    assert seen.count('battle_wall_egg_first') == 1


@pytest.mark.parametrize('hp, opens', [(36, False), (26, True)])
def test_the_live_fight_opens_the_menu_in_time(hp, opens):
    mem = _mem(battle=_fight(enemy_hp=hp + 10), plan={'attack': {'side': 'defense', 'castle': 'ミヒラギアン'}})
    screen = Screen([], None, '', kind='battle', melee_fronts=(30, 145), field_soldiers=(1, 0),
                    battle=Battle('アテナ', hp, 'ヴィーナス', 82, enemy_egg=True, ally_egg=True))
    actions = flow.battle_step(screen, mem)
    assert ('b' in str([a.get('button') or a.get('buttons') for a in actions])) is opens, actions


def test_the_open_menu_picks_our_egg():
    from .test_hanjuku_survival import menu
    cur = _fight(wall_egg_due=True)
    actions = battle_menus._survival_menu(menu(('たまごをつかう',)), _mem(battle=cur), cur)
    assert actions == [flow.pad('a')]


def test_an_unread_panel_forgets_it():
    mem, cur = _mem(), _fight(wall_egg_due=True, clash_zone_holds=2)
    flow._card_battle_reading(Screen([], None, '', kind='battle'), cur, mem)
    assert 'wall_egg_due' not in cur
    assert not cur.get('clash_zone_holds')


def test_a_menu_frame_without_the_panel_restarts_the_clash_count():
    mem, cur = _mem(), _fight(clash_zone_holds=2)
    screen = Screen([], None, '', kind='battle_menu', field_soldiers=(None, None))
    flow._card_battle_reading(screen, cur, mem)
    assert not cur.get('clash_zone_holds')


def test_a_menu_frame_with_the_panel_still_restarts_the_clash_count():
    mem = _mem(egg_uses={'ビシソワーズ': 1})
    cur = _alfalfa_clash(clash_zone_holds=2)
    screen = Screen([], None, '', kind='battle_menu', melee_fronts=(30, 110), field_soldiers=(None, None),
                    battle=Battle('アルファルファ', 30, 'ビシソワーズ', 27, enemy_egg=True, ally_egg=True))
    flow._card_battle_reading(screen, cur, mem)
    assert not cur.get('clash_zone_holds')
    assert 'wall_egg_due' not in cur


def test_the_menu_handoff_keeps_the_armed_preempt():
    from .test_hanjuku_survival import menu
    mem = _live_alfalfa_mem()
    cur = mem['battle']
    flow.battle_step(_alfalfa_screen(), mem)
    flow.battle_step(_alfalfa_screen(), mem)
    third = flow.battle_step(_alfalfa_screen(), mem)
    assert _pressed_b(third), third
    assert cur.get('wall_egg_due') is True
    screen = menu()
    screen.battle = Battle('アルファルファ', 30, 'ビシソワーズ', 27,
                           enemy_egg=True, ally_egg=True)
    screen.melee_fronts = (30, 110)
    screen.field_soldiers = (None, None)
    actions = battle_menus.battle_menu_step(screen, mem)
    assert cur.get('wall_egg_due') is True
    assert actions == [flow.pad('a')], actions


def test_an_unread_ally_hp_restarts_the_clash_count():
    mem = _mem(egg_uses={'ビシソワーズ': 1})
    cur = _alfalfa_clash(clash_zone_holds=2, ally_hp=0, ally_hp_unread=True)
    cur.pop('ally_hp_positive_seen', None)
    screen = Screen([], None, '', kind='battle', melee_fronts=(30, 110), field_soldiers=(None, None),
                    battle=Battle('アルファルファ', 30, 'ビシソワーズ', 0, enemy_egg=True, ally_egg=True))
    flow._card_battle_reading(screen, cur, mem)
    assert cur.get('card_hp_unread') is True
    assert not cur.get('clash_zone_holds')


def test_wall_or_unknown_push_risk_restarts_the_clash_count(monkeypatch):
    mem = _mem(egg_uses={'ビシソワーズ': 1})
    cur = _alfalfa_clash(clash_zone_holds=2)
    monkeypatch.setattr(flow, '_egg_push_risk', lambda mem, cur, triggers: {'risk': 'wall'})
    flow._refresh_clash_zone_holds(mem, cur)
    assert not cur.get('clash_zone_holds')
    cur['clash_zone_holds'] = 2
    monkeypatch.setattr(flow, '_egg_push_risk', lambda mem, cur, triggers: None)
    flow._refresh_clash_zone_holds(mem, cur)
    assert not cur.get('clash_zone_holds')
