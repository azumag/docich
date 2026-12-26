"""An empty castle falls without a battle (g1874 2026-12-26 13:36, スペランザ, v2345)."""

from docich.hanjuku_speedrun.hanjuku.flows import battle, map as M
from docich.hanjuku_speedrun.hanjuku.orchestrator import decide
from docich.hanjuku_speedrun.hanjuku.os_layer import world
from docich.hanjuku_speedrun.hanjuku.state.regions import plan as _plan_region
from docich.hanjuku_speedrun.hanjuku_screen import Screen
from .test_hanjuku_chart_bot import Canvas

OWNERS = {'スペランザ': 'own', 'グロン': 'own'}


def _memory(**extra):
    return {'chapter': 2, 'tick': 4037, '_records': [], 'captured': list(OWNERS),
            'world_map_flags': dict(OWNERS), **extra}


def _entry(mem, side='defense'):
    _plan_region(mem)['attack'] = {'general': None, 'castle': 'スペランザ', 'side': side, 'step': None}
    battle.observe_entry_return(Screen([], None, '', kind='castle_menu'), mem)


def test_one_enemy_flag_confirms_a_castle_entered_without_a_fight():
    mem = _memory()
    _entry(mem)
    world._apply_world_flags(mem, {**OWNERS, 'スペランザ': 'enemy'})
    assert mem['captured'] == ['グロン'] and mem['lost'] == ['スペランザ']
    assert not mem['world_map_pending'] and not mem['defense_unfought']
    assert any(r['decision'] == 'castle_lost_observed' for r in mem['_records'])


def test_a_lone_enemy_flag_still_waits_for_a_second_reading():
    for mem in (_memory(), _memory(defense_unfought={'スペランザ': 4037 - world.WORLD_FLAG_TRUST})):
        world._apply_world_flags(mem, {**OWNERS, 'スペランザ': 'enemy'})
        assert 'スペランザ' in mem['captured'] and mem['world_map_pending'] == {'スペランザ': 'enemy'}


def test_our_own_attack_that_never_fought_is_no_loss():
    mem = _memory()
    _entry(mem, side='attack')
    assert not mem.get('defense_unfought')


def test_a_pending_owner_brings_the_next_survey_forward():
    mem = _memory(world_map_tick=4037 - M.PENDING_SURVEY_TICKS)
    assert not M._world_map_wanted(mem)
    mem['world_map_pending'] = {'スペランザ': 'enemy'}
    assert M._world_map_wanted(mem)


def test_a_battle_message_ends_the_wait_for_the_castle_menu():
    canvas = Canvas()
    canvas.text(16, 175, 'スペランザじょうにせめこまれました!!')
    _, updated = decide(canvas.frame(), {'phase': 'field', 'policy': {
        **_memory(), 'expect_menu': True, 'expect_menu_reads': 1, 'menu_miss': 1}})
    assert updated['screen_kind'] == 'defense_started'
    assert 'expect_menu' not in updated['policy'] and updated['policy'].get('menu_miss') == 1


def test_a_castle_that_was_fought_for_or_reads_ours_needs_two_readings_again():
    mem = _memory()
    _entry(mem)
    world._apply_world_flags(mem, dict(OWNERS))                  # still ours
    assert not mem['defense_unfought']
    _entry(mem)
    mem['battle'] = {'castle': 'スペランザ', 'side': 'defense', 'enemy': 'カシュー', 'enemy_hp': 0,
                     'ally': 'フーリック', 'ally_hp': 20, 'away': 1}
    battle.battle_end(mem, 'map')
    assert not mem['defense_unfought']
    _plan_region(mem)['attack'] = {'castle': 'スペランザ', 'side': 'defense', 'fought': True}
    battle.observe_entry_return(Screen([], None, '', kind='castle_menu'), mem)
    assert not mem['defense_unfought']                           # the next defender's turn


def test_a_flag_the_early_surveys_cannot_settle_returns_to_the_ordinary_pace():
    mem = _memory(world_map_tick=4037 - M.PENDING_SURVEY_TICKS, pending_surveys=M.PENDING_SURVEY_LIMIT,
                  world_map_pending={'スペランザ': 'enemy'})
    assert not M._world_map_wanted(mem)
    world._apply_world_flags(mem, dict(OWNERS))
    assert 'pending_surveys' not in mem
