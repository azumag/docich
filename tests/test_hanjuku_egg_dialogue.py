"""台詞集の固定卵イベント検知."""
from types import SimpleNamespace

from docich.hanjuku.flows import battle as battle_flow
from docich.hanjuku.state import egg_memory


def _memory(ally='ラズベリー', enemy='クミン', **battle_changes):
    battle = {
        'ally': ally, 'enemy': enemy, 'castle': '城', 'side': 'attack',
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


def test_fixed_dialogue_confirms_the_enemy_egg_drop():
    mem = _memory()
    screen = SimpleNamespace(
        text='“しまったっ!!････” ･･････どうやら クミン は タマゴを\n'
             'おとしてしまったようだ!! ラッキー!!')

    assert battle_flow.note_battle_egg_dialogue(screen, mem) is True

    cur = mem['battle']
    assert cur['enemy_egg_drop_expected'] is True
    assert cur['enemy_egg_drop_confirmed'] is True
    assert any(row['decision'] == 'battle_egg_drop_confirmed' for row in mem['_records'])


def test_enemy_drop_dialogue_is_fail_closed_when_the_name_does_not_match():
    mem = _memory(enemy='クミン')
    screen = SimpleNamespace(text='どうやら キャンディー は タマゴを おとしてしまったようだ!!')

    assert battle_flow.note_battle_egg_dialogue(screen, mem) is False
    assert 'enemy_egg_drop_expected' not in mem['battle']


def test_announced_egg_transformation_is_applied_after_the_battle_receipt():
    mem = _memory()
    mem['egg_types'] = {'ラズベリー': 'いっぱつエッグ'}
    mem['egg_uses'] = {'ラズベリー': 1}
    mem['egg_pickup_owners'] = ['ラズベリー']
    screen = SimpleNamespace(text='たまごは スーパーエッグ にへんかした!!')

    assert battle_flow.note_battle_egg_dialogue(screen, mem) is True
    assert mem['egg_uses']['ラズベリー'] == 1       # 戦闘中の証跡を変えない

    _close_battle(mem)

    assert mem['egg_types']['ラズベリー'] == 'スーパーエッグ'
    assert mem['egg_uses']['ラズベリー'] == 4
    assert 'ラズベリー' not in mem['egg_pickup_owners']
    rec = egg_memory.record(mem, 'ラズベリー')
    assert (rec['egg'], rec['uses'], rec['present'], rec['broken'], rec['source']) == (
        'スーパーエッグ', 4, True, False, egg_memory.BATTLE_TRANSFORM)
    decisions = [row['decision'] for row in mem['_records']]
    assert decisions.index('battle_result') < decisions.index('egg_transform_applied')


def test_rotten_egg_dialogue_applies_the_four_use_zombie_type():
    mem = _memory()
    mem['egg_types'] = {'ラズベリー': 'カボチャエッグ'}
    mem['egg_uses'] = {'ラズベリー': 4}
    screen = SimpleNamespace(text='たまごは くさってしまった････')

    assert battle_flow.note_battle_egg_dialogue(screen, mem) is True
    _close_battle(mem)

    assert mem['egg_types']['ラズベリー'] == egg_memory.ROTTEN
    assert mem['egg_uses']['ラズベリー'] == 4
    rec = egg_memory.record(mem, 'ラズベリー')
    assert rec['egg'] == egg_memory.ROTTEN
    assert rec['uses'] == 4
    assert rec['present'] is True
    assert egg_memory.holds_egg(mem, 'ラズベリー') is True


def test_named_pumpkin_egg_breakage_is_applied_to_that_general():
    mem = _memory()
    screen = SimpleNamespace(text='ラ ターシュの たまごは われてしまった!!')

    assert battle_flow.note_battle_egg_dialogue(screen, mem) is True
    assert mem.get('egg_types') is None

    _close_battle(mem)

    rec = egg_memory.record(mem, 'ラ ターシュ')
    assert rec['egg'] is None
    assert rec['uses'] is None
    assert rec['present'] is False
    assert rec['broken'] is True
    assert rec['source'] == egg_memory.BATTLE_BROKEN


def test_named_breakage_is_found_after_other_screen_text():
    mem = _memory()
    screen = SimpleNamespace(text='戦闘の結果が表示されるラ ターシュの たまごは われてしまった!!')

    assert battle_flow.note_battle_egg_dialogue(screen, mem) is True
    assert mem['battle']['egg_broken_dialogue']['general'] == 'ラ ターシュ'


def test_named_breakage_leaves_an_initially_eggless_general_with_no_egg():
    mem = _memory()
    screen = SimpleNamespace(text='ラズベリーの たまごは われてしまった!!')

    assert battle_flow.note_battle_egg_dialogue(screen, mem) is True
    _close_battle(mem)

    rec = egg_memory.record(mem, 'ラズベリー')
    assert rec['egg'] is None
    assert rec['present'] is False
    assert rec['broken'] is False


def test_starved_text_close_still_applies_a_measured_transformation():
    mem = _memory()
    screen = SimpleNamespace(text='たまごは エラベルエッグ にへんかした!!')
    assert battle_flow.note_battle_egg_dialogue(screen, mem) is True
    mem['battle']['text_stale_n'] = battle_flow.BATTLE_TEXT_STALE_MAX

    assert battle_flow.close_stale_text_battle(mem, 'text') is True

    assert mem['egg_types']['ラズベリー'] == 'エラベルエッグ'
    assert mem['egg_uses']['ラズベリー'] == 4


def test_unnamed_egg_dialogue_needs_a_live_battle_record():
    mem = _memory()
    mem.pop('battle')
    screen = SimpleNamespace(text='たまごは スーパーエッグ にへんかした!!')

    assert battle_flow.note_battle_egg_dialogue(screen, mem) is False
    assert mem.get('egg_types') is None
