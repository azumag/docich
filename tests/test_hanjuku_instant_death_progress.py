"""v2044: 即死候補(0.5)が純0の状態異常を上回る統合契約。

オーナー報告「とうめいにんげんが『いないいないばあ』しか使わず
『いたずら書き(=イタズラがき)』を使わないため進まない」への修正。
即死+状態異常の4体 (とうめいにんげん/ダークエルフ/マミー/クーモン) は
対将軍(兵士あり/未読)でも対モンスターでも即死行を先に選び、相方が
純0のときは経験学習にも上書きされない。正ダメージ相方を持つ7体は
従来どおり正ダメージ技が先で、即死行は停滞切替で届く。

合成メニュー駆動。シナリオDはキャッシュ維持の実駆動 (drive_to_send)
で確認した期待値を固定する (Neon必須M1): HP不変ではキャッシュが
効くため skill1 が2回送信され、no_damage の再決定で skill2 が
1回だけ届き (そのA送信でラッチ)、以後 skill1 に戻る。
"""
import json
from types import SimpleNamespace

import pytest

from docich import hanjuku_experience as experience
from docich import hanjuku_reference as reference
from docich.hanjuku.flows import battle_menus as menus
from docich.hanjuku.flows.battle_menus import (
    MONSTER_MENU_TOTAL_CHOICES, MONSTER_STALL_TURNS)
from docich.hanjuku.judgment.events import (
    INSTANT_DEATH_CANDIDATE_SCORE, _MONSTER_INSTANT_DEATH, _fold_skill,
    _monster_attack_policy_default, _monster_menu_attackless,
    _monster_status_repeat_slots)
from docich.hanjuku.os_layer.commands import pad

TOUMEI = ('イタズラがき', 'イナイイナイバア')     # skill1=即死 / skill2=状態異常
FOUR = {   # ally: (skills, instant_slot, status_slot)
    'とうめいにんげん': (TOUMEI, 'skill1', 'skill2'),
    'ダークエルフ': (('ひとだまくん', 'ダークフォース'), 'skill1', 'skill2'),
    'マミー': (('ファラオのさばき', 'ほうたいのまい'), 'skill1', 'skill2'),
    'クーモン': (('ちょうみりょう', 'くうもん！'), 'skill2', 'skill1'),
}
SEVEN = {  # ally: (skills, instant_slot, damaging_slot) — 正ダメージ相方
    'デス': (('しにがみのカマ', 'タマシイヌキ'), 'skill2', 'skill1'),
    'モーグリ': (('トライデント', 'とっしん'), 'skill2', 'skill1'),
    'エッグベビー': (('バブーチョップ', 'オギャービーム'), 'skill2', 'skill1'),
    'クレクレ': (('ムシャムシャくう', 'しょうかえき'), 'skill1', 'skill2'),
    'バッティングマン': (('ホームラン', 'せんぼんノック'), 'skill1', 'skill2'),
    'エクスカリバー': (('エクスカリバる', 'マサムネる'), 'skill1', 'skill2'),
    'ユニコーン': (('つのでつく', 'うしろあしキック'), 'skill1', 'skill2'),
}


def raw_units(enemy_name, soldiers):
    if soldiers is None:
        return None
    return soldiers + (0 if enemy_name in reference.MONSTER_SKILLS else 1)


def view(ally_name, enemy_name, skills, *, ally_hp=44, enemy_hp=85, soldiers=None):
    ally = SimpleNamespace(name=ally_name, hp=ally_hp, side='ally')
    enemy = SimpleNamespace(name=enemy_name, hp=enemy_hp, side='enemy')
    sc = SimpleNamespace(
        menu_rows=[SimpleNamespace(known=s, y=160 + 16 * i)
                   for i, s in enumerate([*skills, 'たまごにもどれ'])],
        egg_rows=[ally, enemy], menu_cursor=160,
        field_soldiers=(None, raw_units(enemy_name, soldiers)) if soldiers is not None else None)
    return sc, ally, enemy


@pytest.fixture(autouse=True)
def no_return_risk(monkeypatch):
    monkeypatch.setattr(menus, '_summoner_return_risk', lambda *args: {})


def step_once(sc, mem):
    """キャッシュを空にして1回再決定させ、choice と policy 証拠を返す。"""
    mem['tick'] = int(mem.get('tick') or 0) + 20
    mem.pop('monster_menu_choice', None)
    mem['_records'] = []
    menus.monster_menu_step(sc, mem)
    record = next((r for r in mem['_records']
                   if r.get('decision') == 'monster_menu_choice'), None)
    evidence = None
    if record is not None:
        evidence = record['observed_metric'].get('monster_attack_policy')
    return mem.get('monster_menu_choice'), evidence, record


def drive_to_send(sc, mem):
    """同ターン観測を繰り返し、選択行へカーソルを移して送信まで進める。"""
    mem['tick'] = int(mem.get('tick') or 0) + 20
    mem['_records'] = []
    for _ in range(10):
        acts = menus.monster_menu_step(sc, mem)
        if acts == [pad('a')]:
            return acts
        choice = mem.get('monster_menu_choice')
        if choice == 'skill2':
            sc.menu_cursor = sc.menu_rows[1].y
        elif choice == 'skill1':
            sc.menu_cursor = sc.menu_rows[0].y
        elif choice == 'retreat':
            sc.menu_cursor = sc.menu_rows[-1].y
        else:
            raise AssertionError(f'no choice to send: {acts!r}')
    raise AssertionError('never sent')


# --- シナリオ A/B/C: 対将軍とうめいにんげん ---

def test_scenario_a_general_soldiers_fixed_instant_once_then_attackless_return():
    # A: 対将軍・兵士5固定・味方HP 44→31→21 → skill1, retreat, retreat。
    sc, ally, _enemy = view('とうめいにんげん', 'ラズベリー', TOUMEI,
                            ally_hp=44, enemy_hp=85, soldiers=5)
    mem = {'chapter': 3, 'tick': 1}
    outcomes = []
    for hp in (44, 31, 21):
        ally.hp = hp
        choice, evidence, _record = step_once(sc, mem)
        outcomes.append(choice)
        assert evidence['score1'] == INSTANT_DEATH_CANDIDATE_SCORE
        assert evidence['score2'] == 0
        assert evidence['general_attack_lock'] is True
        assert evidence['instant_death_over_zero'] is True
        assert evidence['general_zero_slots'] == ['skill2']
    assert outcomes == ['skill1', 'retreat', 'retreat']
    assert mem['monster_stall'].get('returned') is True


def test_scenario_b_general_soldiers_drain_recreates_stall_each_turn():
    # B: 対将軍・兵士10→9→8→7→6・味方HP減少 → skill1 ×5。
    # 兵士数の変化で stall が作り直されるため attackless 帰還には至らない。
    sc, ally, _enemy = view('とうめいにんげん', 'ラズベリー', TOUMEI,
                            ally_hp=44, enemy_hp=85, soldiers=10)
    mem = {'chapter': 3, 'tick': 1}
    outcomes = []
    for soldiers in (10, 9, 8, 7, 6):
        sc.field_soldiers = (None, raw_units(_enemy.name, soldiers))
        ally.hp -= 3
        choice, evidence, _record = step_once(sc, mem)
        outcomes.append(choice)
        assert evidence['enemy_soldiers'] == soldiers
        assert evidence['instant_death_over_zero'] is True
    assert outcomes == ['skill1'] * 5
    assert not mem['monster_stall'].get('returned')


def test_scenario_c_general_both_hp_fixed_keeps_instant_and_never_status():
    # C: 対将軍・兵士5固定・味方HP44固定 → skill1 継続、skill2 は一度も選ばれない。
    sc, _ally, _enemy = view('とうめいにんげん', 'ラズベリー', TOUMEI,
                             ally_hp=44, enemy_hp=85, soldiers=5)
    mem = {'chapter': 3, 'tick': 1}
    outcomes = []
    for _ in range(5):
        choice, evidence, _record = step_once(sc, mem)
        outcomes.append(choice)
        assert evidence['general_zero_slots'] == ['skill2']
    assert outcomes == ['skill1'] * 5
    assert mem['monster_stall'].get('zero_blocked') is True
    assert mem['monster_stall'].get('not_behind_keep') is True


def test_total_choice_cap_bounds_scenario_c_with_a_retreat():
    # 総上限40: C を TOTAL+2 回まわすと最後は total_cap の retreat で有界に終わる。
    sc, _ally, _enemy = view('とうめいにんげん', 'ラズベリー', TOUMEI,
                             ally_hp=44, enemy_hp=85, soldiers=5)
    mem = {'chapter': 3, 'tick': 1}
    outcomes, last_record = [], None
    for _ in range(MONSTER_MENU_TOTAL_CHOICES + 2):
        choice, _evidence, last_record = step_once(sc, mem)
        outcomes.append(choice)
    assert outcomes[-1] == 'retreat'
    assert 'skill2' not in outcomes
    assert outcomes.count('skill1') == MONSTER_MENU_TOTAL_CHOICES + 1
    assert f'上限{MONSTER_MENU_TOTAL_CHOICES}' in (last_record['reason'] or '')


# --- シナリオ D/D': 対モンスターとうめいにんげん ---

@pytest.mark.parametrize('with_battle', [False, True])
def test_scenario_d_monster_both_hp_fixed_status_sent_exactly_once_then_instant(
        with_battle):
    # D: 対モンスター・両HP固定・キャッシュ維持 (drive_to_send でA送信まで)。
    # 実駆動の期待値: skill1, skill1 (キャッシュ), skill2 (no_damage 再決定で
    # 停滞切替が1回だけ届き、そのA送信で status_tried ラッチ), 以後 skill1。
    # ラッチ保存先は mem に battle があるかどうかで切り替わる:
    #   battle なし -> mem['monster_status_tried_menu'] (battle キー自体なし)
    #   battle あり -> mem['battle']['monster_status_tried'] (menu キーなし)
    sc, _ally, _enemy = view('とうめいにんげん', 'コマイヌ', TOUMEI,
                             ally_hp=44, enemy_hp=85)
    mem = {'chapter': 3, 'tick': 1}
    if with_battle:
        mem['battle'] = {}
    outcomes = []
    for _ in range(6):
        drive_to_send(sc, mem)
        outcomes.append(mem['monster_menu_choice'])
    assert outcomes == ['skill1', 'skill1', 'skill2',
                        'skill1', 'skill1', 'skill1']
    assert outcomes.count('skill2') == 1
    if with_battle:
        assert mem['battle']['monster_status_tried']['tried'] == {
            'skill2': 'イナイイナイバア'}
        assert 'monster_status_tried_menu' not in mem
    else:
        assert mem['monster_status_tried_menu']['tried'] == {
            'skill2': 'イナイイナイバア'}
        assert 'battle' not in mem
    assert _monster_status_repeat_slots(
        'ally', SimpleNamespace(name='とうめいにんげん', hp=44),
        SimpleNamespace(name='コマイヌ', hp=85), list(TOUMEI)) == ('skill2',)

    # JSON往復後も同じラッチで skill1 を維持し、skill2 は再送されない。
    restored = json.loads(json.dumps(mem))
    drive_to_send(sc, restored)
    assert restored['monster_menu_choice'] == 'skill1'
    if with_battle:
        assert restored['battle']['monster_status_tried']['tried'] == {
            'skill2': 'イナイイナイバア'}
        assert 'monster_status_tried_menu' not in restored
    else:
        assert restored['monster_status_tried_menu']['tried'] == {
            'skill2': 'イナイイナイバア'}
        assert 'battle' not in restored


def test_scenario_d_prime_monster_ally_hp_falling():
    # D': 対モンスター・味方HP 44→31→21 → skill1, skill2, retreat。
    sc, ally, _enemy = view('とうめいにんげん', 'コマイヌ', TOUMEI,
                            ally_hp=44, enemy_hp=85)
    mem = {'chapter': 3, 'tick': 1}
    outcomes = []
    for hp in (44, 31, 21):
        ally.hp = hp
        choice, evidence, _record = step_once(sc, mem)
        outcomes.append(choice)
        assert evidence['opponent_kind'] == 'monster'
        assert evidence['instant_death_over_zero'] is True
        assert evidence['general_attack_lock'] is False
    assert outcomes == ['skill1', 'skill2', 'retreat']


# --- クーモン実駆動 (即死=skill2 / 状態異常=skill1 の逆配置4体) ---

KUMON = ('ちょうみりょう', 'くうもん！')   # skill1=状態異常 / skill2=即死


def test_kumon_against_general_driven_never_sends_status_and_locks_experience():
    # 対将軍・兵士5固定 (drive_to_send でA送信まで): skill2 (くうもん！) を
    # 固定選択し、skill1 (ちょうみりょう) は一度も送られない。
    sc, _ally, _enemy = view('クーモン', 'ラズベリー', KUMON,
                             ally_hp=44, enemy_hp=85, soldiers=5)
    mem = {'chapter': 3, 'tick': 1}
    outcomes = []
    for _ in range(6):
        drive_to_send(sc, mem)
        outcomes.append(mem['monster_menu_choice'])
    assert outcomes == ['skill2'] * 6
    assert 'skill1' not in outcomes

    # JSON往復後も skill2 維持。
    restored = json.loads(json.dumps(mem))
    drive_to_send(sc, restored)
    assert restored['monster_menu_choice'] == 'skill2'

    # 経験学習が skill1 を推しても (skill2 敗北5回を学習) policy_lock で
    # skill2 を維持し、証拠は general_zero_slots == ['skill1'] のまま。
    sc, _ally, _enemy = view('クーモン', 'ラズベリー', KUMON,
                             ally_hp=44, enemy_hp=85, soldiers=5)
    mem = {'chapter': 3, 'tick': 1}
    default, evidence, _record = step_once(sc, mem)
    assert default == 'skill2'
    assert evidence['general_attack_lock'] is True
    assert evidence['general_zero_slots'] == ['skill1']
    assert evidence['instant_death_over_zero'] is True
    key = mem['monster_menu_choice_key']
    exp = {'schema': 1, 'situations': {key: {
        'kind': 'monster_menu',
        'actions': {'skill2': {'wins': 0, 'losses': 5}}}}}
    mem['_experience'] = exp
    assert experience.preferred(exp, key, default=default,
                                kind='monster_menu') == 'skill1'
    mem.pop('monster_stall', None)
    mem.pop('monster_no_damage', None)
    choice, evidence, _record = step_once(sc, mem)
    assert choice == 'skill2'
    assert evidence['general_zero_slots'] == ['skill1']
    assert evidence['instant_death_over_zero'] is True


def test_kumon_against_monster_driven_status_sent_once_then_instant_restored():
    # 対モンスター・両HP固定キャッシュ維持 (drive_to_send): skill2 (即死) が
    # 既定で、skill1 (ちょうみりょう) は厳密に1回だけ送信され status_tried
    # に記録される。次ターン以降 skill2 へ復帰・維持する (実駆動の期待列)。
    sc, _ally, _enemy = view('クーモン', 'コマイヌ', KUMON,
                             ally_hp=44, enemy_hp=85)
    mem = {'chapter': 3, 'tick': 1}
    outcomes = []
    for _ in range(6):
        drive_to_send(sc, mem)
        outcomes.append(mem['monster_menu_choice'])
    assert outcomes == ['skill2', 'skill1', 'skill2',
                        'skill2', 'skill2', 'skill2']
    assert outcomes.count('skill1') == 1
    assert mem['monster_status_tried_menu']['tried'] == {
        'skill1': 'ちょうみりょう'}

    # JSON往復後も同じラッチで skill2 を維持し、skill1 は再送されない。
    restored = json.loads(json.dumps(mem))
    drive_to_send(sc, restored)
    assert restored['monster_menu_choice'] == 'skill2'
    assert restored['monster_status_tried_menu']['tried'] == {
        'skill1': 'ちょうみりょう'}


# --- 兵士数の未読→実測遷移 (とうめいにんげん対将軍) ---

def test_soldiers_unread_to_measured_to_zero_transition():
    # soldiers=None -> 5 -> 4 -> 0 を monster_menu_step で実駆動する。
    # 実駆動の固定値: 全遷移で skill1 + ロック維持。stall は None->5 では
    # 作り直されず turns が進み (scope の敵兵士だけ 5 へ更新)、5->4 で
    # 作り直されて turns が 1 へ戻り、0 では 1e6 へ昇格しつつ作り直される。
    sc, _ally, _enemy = view('とうめいにんげん', 'ラズベリー', TOUMEI,
                             ally_hp=44, enemy_hp=85, soldiers=None)
    mem = {'chapter': 3, 'tick': 1}
    seen = []
    for soldiers in (None, 5, 4, 0):
        if soldiers is None:
            sc.field_soldiers = None
        else:
            sc.field_soldiers = (None, raw_units(_enemy.name, soldiers))
        choice, evidence, _record = step_once(sc, mem)
        # turns は同一 dict が更新され得るため深い写しでその時点の値を固定する。
        seen.append((choice, evidence,
                     json.loads(json.dumps(mem['monster_stall']))))
    assert [c for c, _e, _s in seen] == ['skill1'] * 4
    assert [e['enemy_soldiers'] for _c, e, _s in seen] == [None, 5, 4, 0]
    assert [e['score1'] for _c, e, _s in seen] == [
        INSTANT_DEATH_CANDIDATE_SCORE, INSTANT_DEATH_CANDIDATE_SCORE,
        INSTANT_DEATH_CANDIDATE_SCORE, 10 ** 6]
    for _c, evidence, _s in seen:
        assert evidence['general_attack_lock'] is True
        assert evidence['general_zero_slots'] == ['skill2']
        assert evidence['instant_death_over_zero'] is True
    # stall: None (turns=1) -> 5 (作り直されず turns=2、scope は 5 へ更新)
    #        -> 4 (作り直しで turns=1) -> 0 (作り直しで turns=1)
    assert [s['enemy_soldiers'] for _c, _e, s in seen] == [None, 5, 4, 0]
    assert [s['turns'] for _c, _e, s in seen] == [
        {'skill1': 1}, {'skill1': 2}, {'skill1': 1}, {'skill1': 1}]


# --- 経験学習ロック ---

@pytest.mark.parametrize('enemy_name,soldiers', [
    ('ラズベリー', 5), ('コマイヌ', None)])
def test_experience_cannot_override_instant_death_over_zero(enemy_name, soldiers):
    # 経験学習が skill1 を敗北5回と学習し skill2 を推しても、
    # 将軍(兵士5)・モンスターとも skill1 を維持する (policy_lock)。
    sc, _ally, _enemy = view('とうめいにんげん', enemy_name, TOUMEI,
                             ally_hp=44, enemy_hp=85, soldiers=soldiers)
    mem = {'chapter': 3, 'tick': 1}
    default, evidence, _record = step_once(sc, mem)
    assert default == 'skill1'
    assert evidence['instant_death_over_zero'] is True
    key = mem['monster_menu_choice_key']
    exp = {'schema': 1, 'situations': {key: {
        'kind': 'monster_menu',
        'actions': {'skill1': {'wins': 0, 'losses': 5}}}}}
    mem['_experience'] = exp
    # 学習だけでは探索が起きる前提 (代替が未試行で rate<0.5)。
    assert experience.preferred(exp, key, default=default,
                                kind='monster_menu') == 'skill2'
    mem.pop('monster_stall', None)
    mem.pop('monster_no_damage', None)
    choice, evidence, _record = step_once(sc, mem)
    assert choice == 'skill1'
    assert evidence['instant_death_over_zero'] is True


# --- 4体の表: 相手×兵士数×劣勢/優勢 (policy) ---

@pytest.mark.parametrize('ally_name', sorted(FOUR))
def test_four_monsters_policy_table_against_general_and_monster(ally_name):
    skills, instant_slot, status_slot = FOUR[ally_name]
    for ally_hp, enemy_hp in ((60, 100), (200, 60)):   # 劣勢 / 優勢
        for soldiers, instant_score in ((6, 0.5), (0, 10 ** 6), (None, 0.5)):
            mem = {} if soldiers is None else {
                'battle': {'enemy_soldiers': soldiers}}
            evidence = {}
            choice = _monster_attack_policy_default(
                'ally', SimpleNamespace(name=ally_name, hp=ally_hp),
                SimpleNamespace(name='ラズベリー', hp=enemy_hp),
                list(skills), skills[0], skills[1], ally_hp, enemy_hp, mem,
                evidence=evidence)
            assert choice == instant_slot, (ally_name, soldiers)
            assert evidence['opponent_kind'] == 'general'
            assert evidence['general_attack_lock'] is True
            assert evidence['instant_death_over_zero'] is True
            assert evidence['general_zero_slots'] == [status_slot]
            got = (evidence['score1'] if instant_slot == 'skill1'
                   else evidence['score2'])
            assert got == instant_score, (ally_name, soldiers, evidence)
            status_got = (evidence['score2'] if instant_slot == 'skill1'
                          else evidence['score1'])
            assert status_got == 0, (ally_name, soldiers, evidence)
        # 対モンスター: 即死0.5 > 状態異常0、将軍ロックは立たない。
        evidence = {}
        choice = _monster_attack_policy_default(
            'ally', SimpleNamespace(name=ally_name, hp=ally_hp),
            SimpleNamespace(name='コマイヌ', hp=enemy_hp),
            list(skills), skills[0], skills[1], ally_hp, enemy_hp, {},
            evidence=evidence)
        assert choice == instant_slot, ally_name
        assert evidence['opponent_kind'] == 'monster'
        assert evidence['general_attack_lock'] is False
        assert evidence['instant_death_over_zero'] is True
        assert evidence['general_zero_slots'] == []
        got = (evidence['score1'] if instant_slot == 'skill1'
               else evidence['score2'])
        assert got == INSTANT_DEATH_CANDIDATE_SCORE
        status_got = (evidence['score2'] if instant_slot == 'skill1'
                      else evidence['score1'])
        assert status_got == 0, (ally_name, evidence)


def test_dark_elf_unread_soldiers_locks_instant_and_never_sends_status():
    # ダークエルフ兵士未読 (Opus条件): lock=True, zero_slots=['skill2']。
    sc, _ally, _enemy = view('ダークエルフ', 'ラズベリー',
                             ('ひとだまくん', 'ダークフォース'),
                             ally_hp=60, enemy_hp=100, soldiers=None)
    mem = {'chapter': 3, 'tick': 1}
    for _ in range(3):
        choice, evidence, _record = step_once(sc, mem)
        assert choice == 'skill1'
        assert evidence['general_attack_lock'] is True
        assert evidence['general_zero_slots'] == ['skill2']
        assert evidence['enemy_soldiers'] is None


# --- 正ダメージ相方7体: zero_slots外れ + 停滞切替 ---

@pytest.mark.parametrize('ally_name', sorted(SEVEN))
def test_seven_positive_partner_monsters_stall_switch_reaches_instant(ally_name):
    # 兵士6の将軍戦では即死行が0.5となり general_zero_slots から外れ、
    # 正ダメージ技が2ターン停滞したら停滞切替で即死行へ移れる (Opus必須1)。
    skills, instant_slot, damaging_slot = SEVEN[ally_name]
    data = reference.MONSTER_ATTACK_DATA[ally_name]
    assert _fold_skill(data[instant_slot][0]) in _MONSTER_INSTANT_DEATH
    sc, _ally, _enemy = view(ally_name, 'ラズベリー', skills,
                             ally_hp=60, enemy_hp=100, soldiers=6)
    mem = {'chapter': 3, 'tick': 1}
    outcomes = []
    for _ in range(MONSTER_STALL_TURNS + 1):
        choice, evidence, _record = step_once(sc, mem)
        outcomes.append(choice)
        assert instant_slot not in evidence['general_zero_slots'], ally_name
        assert evidence['general_zero_slots'] == [], ally_name
        got = (evidence['score1'] if instant_slot == 'skill1'
               else evidence['score2'])
        assert got == INSTANT_DEATH_CANDIDATE_SCORE, ally_name
    assert outcomes == [damaging_slot] * MONSTER_STALL_TURNS + [instant_slot]


# --- バリゾーゴン: 「ばらす」は威力0でもHP半減 ---

def test_barizogon_halves_and_is_neither_attackless_nor_latched():
    ally = SimpleNamespace(name='バリゾーゴン', hp=44)
    enemy = SimpleNamespace(name='コマイヌ', hp=85)
    skills = ['ばらす', 'わるぐち']
    assert _monster_status_repeat_slots('ally', ally, enemy, skills) == ()
    assert _monster_menu_attackless('ally', ally, enemy, skills) is False
    evidence = {}
    choice = _monster_attack_policy_default(
        'ally', ally, enemy, skills, skills[0], skills[1], 44, 85, {},
        evidence=evidence)
    assert choice == 'skill1'
    assert (evidence['score1'], evidence['score2']) == (0, 0)
    assert evidence['instant_death_over_zero'] is False


# --- fail-closed: 部分読み・行順違い・敵側・未知・自傷/回復相方 ---

def test_new_rule_fails_closed_on_unverified_menus():
    ally = SimpleNamespace(name='とうめいにんげん', hp=60)
    foe_monster = SimpleNamespace(name='コマイヌ', hp=100)
    foe_general = SimpleNamespace(name='ラズベリー', hp=100)
    # 部分読み / 行順違い: policy もラッチ対象列挙も立たない。
    for skills in (['イタズラがき', 'イナイバ'], ['イナイイナイバア', 'イタズラがき']):
        evidence = {}
        assert _monster_attack_policy_default(
            'ally', ally, foe_general, skills, skills[0], skills[1],
            60, 100, {'battle': {'enemy_soldiers': 5}},
            evidence=evidence) is None
        assert _monster_status_repeat_slots(
            'ally', ally, foe_monster, skills) == ()
        assert _monster_menu_attackless(
            'ally', ally, foe_general, skills) is False
    # 敵側メニュー: owner が ally でなければ新規則は発火しない。
    evidence = {}
    assert _monster_attack_policy_default(
        'enemy', ally, foe_general, list(TOUMEI), TOUMEI[0], TOUMEI[1],
        60, 100, {}, evidence=evidence) is None
    assert evidence == {}
    assert _monster_status_repeat_slots(
        'enemy', ally, foe_monster, list(TOUMEI)) == ()
    # 未知の召喚獣 + 未知の技名: policy は None、ラッチ/attackless も対象外。
    evidence = {}
    assert _monster_attack_policy_default(
        'ally', SimpleNamespace(name='なぞの獣', hp=60), foe_general,
        ['よめない技', 'べつの技'], 'よめない技', 'べつの技', 60, 100, {},
        evidence=evidence) is None
    assert _monster_status_repeat_slots(
        'ally', SimpleNamespace(name='なぞの獣', hp=60),
        foe_monster, list(TOUMEI)) == ()
    assert _monster_menu_attackless(
        'ally', SimpleNamespace(name='なぞの獣', hp=60),
        foe_general, list(TOUMEI)) is False


def test_new_rule_does_not_misfire_with_self_damage_or_heal_partners():
    # 即死行が自傷行ならスコア -1 のまま (0.5 候補に化けない)。
    from docich.hanjuku.judgment.events import _score_monster_attack
    row = ('ひとだまくん', 0, 0, 1, False, True)
    for opponent_kind in ('general', 'monster'):
        for multiple in (False, True, None):
            assert _score_monster_attack(row, opponent_kind, multiple) == -1
    # 自傷/回復相方を持つ既存モンスターはラッチ列挙の対象外のまま。
    foe = SimpleNamespace(name='ダークエルフ', hp=100)
    cases = [
        ('ウッドボール', ['たいあたり', 'ばくはつする']),           # 自傷相方
        ('しろまどうし', ['ケアル', 'ソーリー']),                    # 回復行
        ('ゾンビ', ['ゾンビパンチ', 'ケアル']),                      # 回復相方・両技0
        ('ちきゅうちゃん', ['だいじしん', 'ハルマゲドン']),          # 相方が自傷
    ]
    for ally_name, skills in cases:
        assert _monster_status_repeat_slots(
            'ally', SimpleNamespace(name=ally_name, hp=100), foe,
            skills) == (), ally_name


def test_partial_read_menu_step_does_not_gain_the_new_lock():
    # メニュー駆動でも部分読みでは policy 証拠 (instant_death_over_zero) が立たない。
    sc, _ally, _enemy = view('とうめいにんげん', 'ラズベリー',
                             ('イタズラがき', 'イナイバ'),
                             ally_hp=44, enemy_hp=85, soldiers=5)
    mem = {'chapter': 3, 'tick': 1}
    _choice, evidence, _record = step_once(sc, mem)
    assert evidence is None or not evidence.get('instant_death_over_zero')
