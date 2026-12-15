"""docich#6972: faded dakuten marks must not fix the wrong battle name."""

from collections import defaultdict

from docich import hanjuku_policy as policy
from docich.hanjuku.os_layer.screen import (Battle, Screen, DAKUTEN_DROP,
                                            panel_name_reads_as,
                                            panel_name_reads_as_dakuten_drop)
from docich.hanjuku_egg_reference import GENERAL_HP


def unvoiced(name):
    return ''.join(DAKUTEN_DROP.get(ch, ch) for ch in name)


def field_for(name, side):
    x0 = 24 if side == 'enemy' else 152
    return tuple((x0 + 8 * i, ch) for i, ch in enumerate(name) if ch != ' ')


def panel(enemy, enemy_hp, ally, ally_hp):
    return Screen([], None, '', kind='battle', battle=Battle(
        enemy, enemy_hp, ally, ally_hp,
        enemy_field=field_for(enemy, 'enemy'), ally_field=field_for(ally, 'ally')))


def readthroughs(mem):
    return [r for r in mem.get('_records') or [] if r['decision'] == 'battle_occlusion_readthrough']


def test_roster_names_have_no_unvoiced_normalization_collision():
    normalized = defaultdict(set)
    for name in GENERAL_HP:
        normalized[unvoiced(name)].add(name)
    assert [names for names in normalized.values() if len(names) > 1] == []


def test_dakuten_drop_geometry_is_strict_and_positional():
    dropped = unvoiced('ガルバンゾー')
    assert dropped == 'カルハンソー'
    field = field_for(dropped, 'enemy')
    assert panel_name_reads_as_dakuten_drop(field, 'ガルバンゾー', 'enemy')
    assert not panel_name_reads_as(field, 'ガルバンゾー', 'enemy')
    assert not panel_name_reads_as_dakuten_drop(field, 'サムソー', 'enemy')
    assert not panel_name_reads_as_dakuten_drop(field_for('カルハンソ', 'enemy'), 'ガルバンゾー', 'enemy')
    assert not panel_name_reads_as_dakuten_drop((*field, (72, 'X')), 'ガルバンゾー', 'enemy')
    assert not panel_name_reads_as_dakuten_drop(field_for(dropped, 'ally'), 'ガルバンゾー', 'enemy')


def test_an_open_record_recovers_from_dakuten_drop_instead_of_splitting():
    cur = {'enemy': 'ガルバンゾー', 'ally': 'レモン', 'enemy_hp': 30, 'ally_hp': 27,
           'start_enemy_hp': 30, 'start_ally_hp': 27, 'side': 'attack',
           'castle': 'バラタリア', 'cards_used': []}
    mem = {'chapter': 12, 'tick': 100, 'battle': cur}
    policy.battle_step(panel('カルハンソー', 30, 'レモン', 27), mem)
    assert mem['battle'] is cur
    assert (cur['enemy'], cur['ally']) == ('ガルバンゾー', 'レモン')
    [row] = readthroughs(mem)
    assert (row['side'], row['fragment'], row['adopted_name'],
            row['match_source'], row['match_kind']) == (
                'enemy', 'カルハンソー', 'ガルバンゾー', 'record', 'dakuten_drop')


def test_the_attack_plan_candidate_recovers_a_first_faded_ally_name():
    mem = {'chapter': 12, 'tick': 100,
           'plan': {'attack': {'general': 'ガルバンゾー', 'side': 'attack', 'castle': 'バラタリア'}}}
    assert policy.battle_step(panel('サムソー', 98, 'カルハンソー', 30), mem) == []
    assert mem['battle_seen'] == ['サムソー', 'ガルバンゾー']
    [row] = readthroughs(mem)
    assert (row['side'], row['match_source'], row['match_kind']) == (
        'ally', 'attack_plan', 'dakuten_drop')


def test_a_unique_roster_candidate_recovers_a_complete_faded_enemy_name():
    mem = {'chapter': 12, 'tick': 100}
    frame = panel('カルハンソー', 30, 'レモン', 27)
    assert policy.battle_step(frame, mem) == []
    assert mem['battle_seen'] == ['ガルバンゾー', 'レモン']
    policy.battle_step(frame, mem)
    assert (mem['battle']['enemy'], mem['battle']['ally']) == ('ガルバンゾー', 'レモン')
    [row] = readthroughs(mem)
    assert (row['side'], row['fragment'], row['adopted_name'],
            row['match_source'], row['match_kind']) == (
                'enemy', 'カルハンソー', 'ガルバンゾー', 'roster_dakuten_drop', 'dakuten_drop')


def test_the_roster_fallback_respects_the_candidates_hp_maximum():
    mem = {'chapter': 12, 'tick': 100}
    assert policy.battle_step(panel('カルハンソー', 31, 'レモン', 27), mem) == []
    assert mem['battle_seen'] == ['カルハンソー', 'レモン']
    assert readthroughs(mem) == []


def test_an_exact_roster_reading_is_never_rewritten():
    mem = {'chapter': 12, 'tick': 100}
    assert policy.battle_step(panel('サムソー', 98, 'レモン', 27), mem) == []
    assert mem['battle_seen'] == ['サムソー', 'レモン']
    assert readthroughs(mem) == []
