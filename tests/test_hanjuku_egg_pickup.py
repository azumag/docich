"""戦闘終了時の いっぱつエッグ拾得検知."""
from types import SimpleNamespace

from docich.hanjuku import orchestrator
from docich.hanjuku.flows import battle as battle_flow
from docich.hanjuku.judgment import battle as judgment_battle
from docich.hanjuku.state import egg_memory


def _memory(ally='ラズベリー', **battle_changes):
    battle = {
        'ally': ally, 'enemy': 'クミン', 'castle': '城', 'side': 'attack',
        'step': '1-A1', 'ally_hp': 20, 'enemy_hp': 0,
        'planned_cards': [], 'cards_used': [], 'card_evidence_version': 1,
    }
    battle.update(battle_changes)
    return {
        'chapter': 1, 'month': '1-7', 'tick': 100, 'hanjuku_level': 3,
        '_records': [], 'captured': [], 'lost': [],
        'world': {'garrison': {}, 'sorties': {}, 'launched_orders': {}, 'gold': 10},
        'battle': battle,
        'stats': {'wins': 0, 'losses': 0, 'unclassified': 0, 'cards_used': 0,
                  'generals_lost': None, 'cards_confirmed': 0,
                  'card_evidence_version': 1},
    }


def _close_battle(mem):
    battle_flow.battle_end(mem, 'map')
    battle_flow.battle_end(mem, 'map')


def test_battle_end_pickup_message_is_recorded_only_after_the_battle_receipt():
    assert 'egg_pickup_owners' in orchestrator.IDENTITY_RESET_KEYS
    mem = _memory()
    screen = SimpleNamespace(text='なんと いっぱつエッグを ひろった!!')

    assert battle_flow.note_ippatsu_egg_pickup(screen, mem) is True
    assert mem.get('egg_uses') is None
    assert mem.get('egg_types') is None
    assert egg_memory.record(mem, 'ラズベリー') is None

    _close_battle(mem)

    assert mem['egg_types']['ラズベリー'] == 'いっぱつエッグ'
    assert mem['egg_uses']['ラズベリー'] == 1
    assert 'ラズベリー' in mem['egg_pickup_owners']
    rec = egg_memory.record(mem, 'ラズベリー')
    assert rec['egg'] == 'いっぱつエッグ'
    assert rec['uses'] == 1
    assert rec['present'] is True
    assert rec['source'] == egg_memory.BATTLE_PICKUP

    decisions = [row['decision'] for row in mem['_records']]
    assert decisions.index('battle_result') < decisions.index('egg_pickup_applied')
    result = next(row for row in mem['_records'] if row['decision'] == 'battle_result')
    assert result['observed_metric']['egg_uses'] is None
    assert result['observed_metric']['egg_available_unused'] is not True


def test_initial_one_shot_general_uses_the_random_projection_without_observation():
    mem = _memory(ally='チキータ')
    mem.pop('battle')

    table = judgment_battle._battle_egg_table(mem, 'チキータ', 'ally')

    assert table['egg_type'] == 'いっぱつエッグ'
    assert table['egg_kind'] == 'ippatsu_random'
    assert table['remaining_uses'] is None
    assert table['unknown_reason'] == 'remaining_uses_unknown'
    assert table['expected_monster'] is None
    assert len(table['expected_candidates']) == 4


def test_picked_one_shot_changes_the_next_battle_projection():
    mem = _memory()
    screen = SimpleNamespace(text='なんと いっぱつエッグを ひろった!!')
    assert battle_flow.note_ippatsu_egg_pickup(screen, mem) is True
    _close_battle(mem)

    table = judgment_battle._battle_egg_table(mem, 'ラズベリー', 'ally')
    assert table['egg_type'] == 'いっぱつエッグ'
    assert table['egg_kind'] == 'ippatsu_random'
    assert table['remaining_uses'] == 1
    assert table['expected_monster'] is None
    assert len(table['expected_candidates']) == 4


def test_pickup_message_needs_an_active_battle_and_the_full_evidence():
    mem = _memory()
    screen = SimpleNamespace(text='なんと いっぱつエッグを ひろった!!')
    mem.pop('battle')
    assert battle_flow.note_ippatsu_egg_pickup(screen, mem) is False
    assert mem.get('egg_uses') is None

    mem = _memory()
    partial = SimpleNamespace(text='なんと たまごを ひろった!!')
    assert battle_flow.note_ippatsu_egg_pickup(partial, mem) is False
    assert mem.get('egg_uses') is None
    assert egg_memory.record(mem, 'ラズベリー') is None


def test_starved_text_close_still_applies_a_measured_pickup():
    mem = _memory()
    screen = SimpleNamespace(text='なんと いっぱつエッグを ひろった!!')
    assert battle_flow.note_ippatsu_egg_pickup(screen, mem) is True
    mem['battle']['text_stale_n'] = battle_flow.BATTLE_TEXT_STALE_MAX

    assert battle_flow.close_stale_text_battle(mem, 'text') is True

    assert mem['egg_types']['ラズベリー'] == 'いっぱつエッグ'
    assert mem['egg_uses']['ラズベリー'] == 1


def test_measured_one_shot_summon_spends_the_egg_for_the_next_projection():
    mem = _memory(ally_egg_summoned=True)
    mem['egg_types'] = {'ラズベリー': 'いっぱつエッグ'}
    mem['egg_uses'] = {'ラズベリー': 1}
    egg_memory.observe(mem, 'ラズベリー', egg='いっぱつエッグ', uses=1,
                       present=True, source=egg_memory.BATTLE_PICKUP)

    live_table = judgment_battle._battle_egg_table(mem, 'ラズベリー', 'ally')
    assert live_table['egg_type'] == '－'
    assert live_table['egg_kind'] == 'none'
    assert live_table['remaining_uses'] is None

    _close_battle(mem)

    assert 'ラズベリー' not in mem['egg_uses']
    assert 'ラズベリー' not in mem['egg_types']
    assert 'ラズベリー' not in mem.get('egg_zero_owners', [])
    rec = egg_memory.record(mem, 'ラズベリー')
    assert (rec['egg'], rec['uses'], rec['present'], rec['broken'], rec['source']) == (
        None, None, False, False, egg_memory.BATTLE_USE)
    table = judgment_battle._battle_egg_table(mem, 'ラズベリー', 'ally')
    assert table['egg_type'] == '－'
    assert table['egg_kind'] == 'none'
    assert table['table'] == []


def test_pickup_owner_receipt_survives_an_unread_type_for_use_detection():
    mem = _memory(ally_egg_summoned=True)
    mem['egg_pickup_owners'] = ['ラズベリー']

    _close_battle(mem)

    assert 'ラズベリー' not in mem.get('egg_types', {})
    assert 'ラズベリー' not in mem.get('egg_uses', {})
    rec = egg_memory.record(mem, 'ラズベリー')
    assert rec['present'] is False
    assert rec['broken'] is False              # 初期卵なし将軍は「なし」になる


def test_count_only_observation_of_an_initial_one_shot_egg_still_settles_after_use():
    mem = _memory(ally='チキータ', ally_egg_summoned=True)
    egg_memory.observe(mem, 'チキータ', egg=None, uses=1, present=True,
                       source=egg_memory.STATUS)

    _close_battle(mem)

    rec = egg_memory.record(mem, 'チキータ')
    assert rec['source'] == egg_memory.BATTLE_USE
    assert rec['present'] is False
    assert rec['broken'] is True


def test_a_broken_shell_counts_as_an_empty_egg_for_the_next_battle():
    mem = _memory(ally='チキータ', ally_egg_summoned=True)

    _close_battle(mem)

    assert judgment_battle._own_egg_empty(mem, {'ally': 'チキータ'}) is True


def test_initial_king_egg_also_becomes_a_repairable_broken_shell_after_use():
    mem = _memory(ally='ハバティー', ally_egg_summoned=True)

    _close_battle(mem)

    rec = egg_memory.record(mem, 'ハバティー')
    assert rec['present'] is False
    assert rec['broken'] is True
    assert rec.get('unrepairable') is not True


def test_acquired_one_shot_broken_shell_keeps_unrepairable_provenance():
    mem = _memory(ally='ゼウス', ally_egg_summoned=True)
    mem['egg_pickup_owners'] = ['ゼウス']

    _close_battle(mem)

    rec = egg_memory.record(mem, 'ゼウス')
    assert rec['broken'] is True
    assert rec['unrepairable'] is True
    assert egg_memory.broken_unrepairable_one_shot(mem, 'ゼウス') is True


def test_initial_one_shot_general_also_spends_the_static_type():
    mem = _memory(ally='チキータ', ally_egg_summoned=True)

    _close_battle(mem)

    assert 'チキータ' not in mem.get('egg_uses', {})
    assert 'チキータ' not in mem.get('egg_types', {})
    rec = egg_memory.record(mem, 'チキータ')
    assert rec['uses'] is None
    assert rec['present'] is False
    assert rec['broken'] is True               # 初期所持の使い切り卵は「こわれている」になる


def test_acquired_one_shot_is_not_a_repair_target_unlike_initial_one_shot():
    mem = {'egg_types': {'ラズベリー': 'いっぱつエッグ', 'チキータ': 'いっぱつエッグ'},
           'egg_uses': {'ラズベリー': 0, 'チキータ': 0}}

    depleted = egg_memory.depleted_egg_names(mem)

    assert 'ラズベリー' not in depleted   # 初期卵なし: 拾った一発卵は修理不可
    assert 'チキータ' in depleted         # 初期所持の一発卵は修理可能

    mem['egg_pickup_owners'] = ['チキータ']
    assert 'チキータ' not in egg_memory.depleted_egg_names(mem)  # 後で拾った卵なら初期持ちでも修理不可
