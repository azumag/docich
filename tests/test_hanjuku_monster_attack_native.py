"""Native-frame integration regressions for issue #2835 summon attack policy."""
from dataclasses import replace
import json
from pathlib import Path
import time

import pytest

from docich import hanjuku_reference as reference
from docich.hanjuku.flows.battle_menus import _monster_enemy_soldiers, monster_menu_step
from docich.hanjuku.os_layer.commands import pad
from docich.hanjuku_pixels import read_png
from docich.hanjuku_screen import parse

ROOT = Path(__file__).parent / 'fixtures/hanjuku'
EVIDENCE = json.loads((ROOT / 'g749-naruto-evidence.json').read_text())


def native(uid=8549):
    row = next(r for r in EVIDENCE['evidence']
               if r['decision']['decision_id'].endswith(':' + str(uid)))
    frame = read_png(ROOT / f'g749-naruto-{uid}.png')
    assert frame.digest() == row['rgb_sha256'] == row['decision']['frame_sha256']
    return parse(frame)


def policy_case(ally, enemy, skills, *, enemy_hp=100, enemy_soldiers=0):
    """Reuse a verified native menu geometry while counterfactually replaying labels/panel."""
    screen = native()
    skill_indexes = [i for i, line in enumerate(screen.menu_rows)
                     if 'もどれ' not in ''.join(line.known.split())]
    assert len(skill_indexes) == 2
    for index, skill in zip(skill_indexes, skills):
        # TextLine.known is derived from cells rather than a dataclass field.
        # Preserve the native row anchor while replacing only the counterfactual label.
        row = screen.menu_rows[index]
        start_x = min(x for x, _ in row.cells)
        screen.menu_rows[index] = replace(
            row, cells=tuple((start_x + 8 * i, ch) for i, ch in enumerate(skill)))
    screen.egg_rows = [
        replace(row, name=ally, hp=100) if row.side == 'ally'
        else replace(row, name=enemy, hp=enemy_hp) if row.side == 'enemy'
        else row
        for row in screen.egg_rows
    ]
    # The reused native crop is menu geometry, not a soldier-field measurement.
    # Keep the counterfactual battle state's soldier count authoritative.  The
    # parser's raw enemy-only count includes a small untransformed general,
    # while this helper parameter is the logical soldier count.
    raw_enemy_units = enemy_soldiers + (0 if enemy in reference.MONSTER_SKILLS else 1)
    screen.field_soldiers = (None, raw_enemy_units)
    mem = {
        'chapter': 1,
        '_run_identity': EVIDENCE['active'],
        'battle': {
            'ally': ally,
            'enemy': enemy,
            'ally_hp': 100,
            'enemy_hp': enemy_hp,
            'enemy_soldiers': enemy_soldiers,
            'side': 'attack',
        },
    }
    return screen, mem


def test_native_menu_button_changes_between_monster_and_general_opponents():
    skills = ('９９かいパンチ', '９９かいキック')
    monster_screen, monster_mem = policy_case('ワラワラ', 'エッグスライム', skills)
    general_screen, general_mem = policy_case('ワラワラ', 'あたし', skills)

    assert monster_menu_step(monster_screen, monster_mem) == [pad('down')]
    assert monster_mem['monster_menu_choice'] == 'skill2'
    assert monster_menu_step(general_screen, general_mem) == [pad('a')]
    assert general_mem['monster_menu_choice'] == 'skill1'


def test_native_menu_low_hp_finisher_follows_the_damage_rank():
    screen, mem = policy_case(
        'ワラワラ', 'エッグスライム', ('９９かいパンチ', '９９かいキック'), enemy_hp=10)

    assert monster_menu_step(screen, mem) == [pad('down')]
    assert mem['monster_menu_choice'] == 'skill2'


def test_native_menu_frost_baby_prefers_ogyaa_in_monster_duels():
    skills = ('バブー', 'オギャー')
    screen, mem = policy_case('フロストベビー', 'エッグスライム', skills, enemy_soldiers=3)

    assert monster_menu_step(screen, mem) == [pad('down')]
    assert mem['monster_menu_choice'] == 'skill2'
    record = mem['_records'][-1]
    evidence = record['observed_metric']['monster_attack_policy']
    assert evidence['rule'] == 'frost_baby_ogyaa'

    low_screen, low_mem = policy_case('フロストベビー', 'エッグスライム', skills, enemy_hp=10)
    assert monster_menu_step(low_screen, low_mem) == [pad('a')]
    assert low_mem['monster_menu_choice'] == 'skill1'


def test_native_menu_frost_baby_keeps_ogyaa_when_enemy_soldiers_are_gone():
    """Owner 2026-12-20: モンスター戦では兵士数 zero でもオギャーでよい。

    バブーは任意なので、敵召喚獣との戦いでは兵士列がなくなっても
    単体技へ切り替えない。将軍戦の兵士数評価とは分ける。
    """
    skills = ('バブー', 'オギャー')
    screen, mem = policy_case('フロストベビー', 'エッグスライム', skills,
                              enemy_hp=100, enemy_soldiers=3)
    assert monster_menu_step(screen, mem) == [pad('down')]
    assert mem['monster_menu_choice'] == 'skill2'
    assert mem['monster_menu_choice_enemy_soldiers'] == 3

    mem['tick'] = int(mem.get('tick') or 0) + 20
    screen.field_soldiers = (None, 0)
    assert monster_menu_step(screen, mem) == [pad('down')]
    assert mem['monster_menu_choice'] == 'skill2'
    assert mem['monster_menu_choice_enemy_soldiers'] == 0
    evidence = mem['_records'][-1]['observed_metric']['monster_attack_policy']
    assert evidence['enemy_soldiers'] == 0
    assert evidence['frost_lone_general'] is True
    assert evidence['rule'] == 'frost_baby_ogyaa'


def test_native_lone_human_general_field_unit_is_zero_soldiers():
    """g1075 リースリング単騎: raw の敵ユニット1は将軍自身。

    将軍を兵士1人と誤数えると、フロストベビーは兵士0でもオギャーへ
    固定される。モンスターメニュー判断では zero へ補正する。
    """
    screen = parse(read_png(ROOT / 'g1075-omedetori-menu-riesling.png'))
    assert screen.kind == 'monster_menu'
    assert screen.field_soldiers == (None, 1)
    enemy = next(row for row in screen.egg_rows if row.side == 'enemy')
    mem = {'battle': {}}
    assert _monster_enemy_soldiers(screen, mem, enemy) == 0
    assert mem['battle']['enemy_soldiers'] == 0
    assert mem['battle']['enemy_soldiers_field'] == [None, 1]


def test_native_zero_raw_units_does_not_certify_a_lone_human_general():
    screen, _mem = policy_case('フロストベビー', 'キャンディー', ('バブー', 'オギャー'),
                               enemy_soldiers=0)
    screen.field_soldiers = (None, 0)
    enemy = next(row for row in screen.egg_rows if row.side == 'enemy')
    mem = {'battle': {}}
    assert _monster_enemy_soldiers(screen, mem, enemy) is None
    assert 'enemy_soldiers' not in mem['battle']


def test_native_human_general_plus_one_soldier_is_one_soldier():
    """g747 カシュー+兵士1: raw の敵ユニット2から将軍1を除く。"""
    screen = parse(read_png(ROOT / 'g747-enemy-command-17507.png'))
    assert screen.kind == 'monster_menu'
    assert screen.field_soldiers == (None, 2)
    enemy = next(row for row in screen.egg_rows if row.side == 'enemy')
    mem = {'battle': {}}
    assert _monster_enemy_soldiers(screen, mem, enemy) == 1
    assert mem['battle']['enemy_soldiers'] == 1
    assert mem['battle']['enemy_soldiers_field'] == [None, 2]


def test_native_menu_frost_baby_lone_human_general_unit_uses_babuu():
    skills = ('バブー', 'オギャー')
    screen, mem = policy_case('フロストベビー', 'キャンディー', skills,
                              enemy_hp=100, enemy_soldiers=0)
    assert monster_menu_step(screen, mem) == [pad('a')]
    assert mem['monster_menu_choice'] == 'skill1'
    assert mem['monster_menu_choice_enemy_soldiers'] == 0
    evidence = mem['_records'][-1]['observed_metric']['monster_attack_policy']
    assert evidence['enemy_soldiers'] == 0
    assert evidence['frost_lone_general'] is True


def test_native_menu_human_rider_lone_human_general_unit_uses_ningen_attack():
    """Owner 2026-12-17: 単騎ではドラゴンアタックへ固定しない。"""
    skills = ('ドラゴンアタック', 'にんげんアタック')
    screen, mem = policy_case('にんげんライダー', 'キャンディー', skills,
                              enemy_hp=100, enemy_soldiers=0)
    assert monster_menu_step(screen, mem) == [pad('down')]
    assert mem['monster_menu_choice'] == 'skill2'
    assert mem['monster_menu_choice_enemy_soldiers'] == 0
    evidence = mem['_records'][-1]['observed_metric']['monster_attack_policy']
    assert evidence['enemy_soldiers'] == 0
    assert evidence['multiple'] is False


def test_native_menu_frost_baby_expired_positive_soldier_count_redecides_to_babuu():
    """Owner 2026-12-17: 将軍だけになったあとオギャーへ固定されない。

    zero を確定できないフィールドでは正の兵士数が cached のまま残りうる。
    その保持値が鮮度切れになったら int→None 遷移で選択cacheも破棄し、
    単体技バブーへ再決定する。
    """
    from docich.hanjuku.flows.battle_menus import MONSTER_SOLDIER_COUNT_STALE_SECONDS

    skills = ('バブー', 'オギャー')
    screen, mem = policy_case('フロストベビー', 'キャンディー', skills,
                              enemy_hp=100, enemy_soldiers=3)
    assert monster_menu_step(screen, mem) == [pad('down')]
    assert mem['monster_menu_choice'] == 'skill2'
    assert type(mem['battle'].get('enemy_soldiers_measured_at')) is float

    mem['tick'] = int(mem.get('tick') or 0) + 20
    mem['battle']['enemy_soldiers_measured_at'] = (
        time.time() - MONSTER_SOLDIER_COUNT_STALE_SECONDS - 0.1)
    screen.field_soldiers = (None, None)

    assert monster_menu_step(screen, mem) == [pad('a')]
    assert mem['monster_menu_choice'] == 'skill1'
    assert mem['battle']['enemy_soldiers_expired'] is True
    evidence = mem['_records'][-1]['observed_metric']['monster_attack_policy']
    assert evidence['enemy_soldiers'] is None
    assert evidence['enemy_soldiers_expired'] is True


def test_monster_enemy_soldier_zero_does_not_expire():
    """Soldiers never join mid-battle, so a measured zero stays authoritative."""
    screen, mem = policy_case('フロストベビー', 'キャンディー', ('バブー', 'オギャー'),
                              enemy_soldiers=0)
    enemy = screen.egg_rows[1]
    assert _monster_enemy_soldiers(screen, mem, enemy) == 0
    mem['battle']['enemy_soldiers_measured_at'] = time.time() - 3600
    screen.field_soldiers = (None, None)
    assert _monster_enemy_soldiers(screen, mem, enemy) == 0
    assert mem['battle']['enemy_soldiers_source'] == 'cached'
    assert 'enemy_soldiers_expired' not in mem['battle']


def test_native_menu_general_count_switches_single_vs_all_target():
    # Wiki attack-data row: ハードアタック 9/5 x1; ハードバズーカ 2/2 ALL.
    # The production table now carries this row itself.
    skills = ('ハードアタック', 'ハードバズーカ')

    single_screen, single_mem = policy_case('ハードマン', 'あたし', skills, enemy_soldiers=0)
    group_screen, group_mem = policy_case('ハードマン', 'あたし', skills, enemy_soldiers=3)

    assert monster_menu_step(single_screen, single_mem) == [pad('a')]
    assert single_mem['monster_menu_choice'] == 'skill1'
    assert monster_menu_step(group_screen, group_mem) == [pad('down')]
    assert group_mem['monster_menu_choice'] == 'skill2'


def test_native_menu_general_prefers_multi_hit_skill_and_logs_the_scores():
    # ラビットサタン: デスのカマ 11x1 vs ラビットキック 6x4. g1153 repeated
    # デスのカマ against a general because the general branch ignored 回数.
    screen, mem = policy_case(
        'ラビットサタン', 'キャンディー', ('デスのカマ', 'ラビットキック'), enemy_hp=26)

    assert monster_menu_step(screen, mem) == [pad('down')]
    assert mem['monster_menu_choice'] == 'skill2'
    record = mem['_records'][-1]
    assert record['decision'] == 'monster_menu_choice'
    evidence = record['observed_metric']['monster_attack_policy']
    assert evidence['opponent_kind'] == 'general'
    assert (evidence['score1'], evidence['score2']) == (101011, 104024)
    assert evidence['choice'] == 'skill2'
    assert evidence['rule'] == 'damage_rank'


def test_monster_menu_choice_records_the_measured_battle_step_not_active_order():
    screen, mem = policy_case(
        'ラビットサタン', 'キャンディー', ('デスのカマ', 'ラビットキック'), enemy_hp=26)
    mem['plan'] = {'active': 'A:next-order'}
    mem['battle']['step'] = 'A:boss-entry'
    assert monster_menu_step(screen, mem) == [pad('down')]
    record = next(r for r in mem['_records'] if r['decision'] == 'monster_menu_choice')
    assert record['chart_step'] == 'A:boss-entry'


def test_native_menu_all_attack_holder_uses_policy_while_behind_and_at_low_enemy_hp():
    skills = ('ウイング', 'マグマふんしゃ')
    screen, mem = policy_case('レッドドラゴン', 'キャンディー', skills,
                              enemy_hp=100, enemy_soldiers=0)
    screen.egg_rows[0].hp = 20       # behind: the effect-skill fallback must not bypass policy

    assert monster_menu_step(screen, mem) == [pad('down')]
    assert mem['monster_menu_choice'] == 'skill2'

    screen, mem = policy_case('レッドドラゴン', 'キャンディー', skills,
                              enemy_hp=10, enemy_soldiers=0)
    assert monster_menu_step(screen, mem) == [pad('down')]
    assert mem['monster_menu_choice'] == 'skill2'


def test_native_menu_switches_from_all_to_single_target_when_soldiers_are_gone():
    skills = ('ウイング', 'マグマふんしゃ')
    screen, mem = policy_case('レッドドラゴン', 'キャンディー', skills,
                              enemy_hp=100, enemy_soldiers=6)
    assert monster_menu_step(screen, mem) == [pad('a')]
    assert mem['monster_menu_choice'] == 'skill1'
    source = mem['_records'][-1]['observed_metric']['monster_attack_policy']['enemy_soldiers_source']
    assert source == 'frame'

    # 兵士3人まで減ると総威力で単体技（60）が全体技（40 = 10×(1+3)）を
    # 上回り、全体攻撃の繰り返しから単体技へ切り替わる（owner 2026-12-14）。
    mem['tick'] = int(mem.get('tick') or 0) + 20
    screen.field_soldiers = (None, 3)
    assert monster_menu_step(screen, mem) == [pad('down')]
    assert mem['monster_menu_choice'] == 'skill2'

    mem['tick'] = int(mem.get('tick') or 0) + 20
    screen.field_soldiers = (None, 0)
    assert monster_menu_step(screen, mem) == [pad('down')]
    assert mem['monster_menu_choice'] == 'skill2'

    # 未読フレームでは保持値（0）で cached と記録され、選択は変わらない。
    # 再決定させるため敵HPも動かす（不変ならキャッシュされた選択が再利用される）。
    mem['tick'] = int(mem.get('tick') or 0) + 20
    mem.pop('monster_stall', None)
    screen.egg_rows[1].hp = 90
    screen.field_soldiers = (None, None)
    assert monster_menu_step(screen, mem) == [pad('down')]
    assert mem['monster_menu_choice'] == 'skill2'
    source = mem['_records'][-1]['observed_metric']['monster_attack_policy']['enemy_soldiers_source']
    assert source == 'cached'


def test_native_menu_multi_hit_policy_is_not_hidden_by_the_behind_fallback():
    skills = ('フラフラアタック', 'バタバタアタック')
    screen, mem = policy_case('フラフラ', 'キャンディー', skills,
                              enemy_hp=100, enemy_soldiers=0)
    screen.egg_rows[0].hp = 20       # behind: multi-hit scoring must still decide

    assert monster_menu_step(screen, mem) == [pad('down')]
    assert mem['monster_menu_choice'] == 'skill2'
