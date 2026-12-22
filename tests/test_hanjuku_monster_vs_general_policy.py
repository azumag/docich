"""召喚獣 対将軍戦では状態異常（対将0）の技を選ばない回帰テスト。

設計書 design_monster_vs_general.md §4 の6本。`general_attack_lock` が
立ったときは、劣勢フォールバック・経験学習の探索・停滞切替のいずれも
方針の決定（正のスコアの行）から逃げないことを固定する。
"""
from types import SimpleNamespace

import pytest

from docich import hanjuku_experience as experience
from docich import hanjuku_reference as reference
from docich.hanjuku.flows import battle_menus as menus
from docich.hanjuku.flows.battle_menus import MONSTER_STALL_RETURN_TURNS, MONSTER_STALL_TURNS
from docich.hanjuku.judgment.events import (_MONSTER_INSTANT_DEATH, _fold_skill,
                                            _monster_attack_policy_default)


def raw_units(enemy_name, soldiers):
    if soldiers is None:
        return None
    return soldiers + (0 if enemy_name in reference.MONSTER_SKILLS else 1)


def view(ally_name, enemy_name, skills, *, ally_hp=60, enemy_hp=100, soldiers=None):
    ally = SimpleNamespace(name=ally_name, hp=ally_hp, side='ally')
    enemy = SimpleNamespace(name=enemy_name, hp=enemy_hp, side='enemy')
    return SimpleNamespace(
        menu_rows=[SimpleNamespace(known=s, y=160 + 16 * i)
                   for i, s in enumerate([*skills, 'たまごにもどれ'])],
        egg_rows=[ally, enemy], menu_cursor=160,
        field_soldiers=(None, raw_units(enemy_name, soldiers)) if soldiers is not None else None,
    )


def step_once(sc, mem):
    mem['tick'] = int(mem.get('tick') or 0) + 20
    mem.pop('monster_menu_choice', None)
    mem['_records'] = []
    menus.monster_menu_step(sc, mem)
    record = next(r for r in mem['_records'] if r.get('decision') == 'monster_menu_choice')
    return mem['monster_menu_choice'], record['observed_metric']['monster_attack_policy']


@pytest.fixture(autouse=True)
def no_return_risk(monkeypatch):
    monkeypatch.setattr(menus, '_summoner_return_risk', lambda *args: {})


def test_behind_against_a_general_keeps_the_damaging_skill_not_the_status_skill():
    # 穴①: カメレオンマン (たべちゃうぞー 対将8 / とけこむぞー 対将0) が
    # 劣勢でも状態異常の skill2 へ逃げない。
    skills = ('たべちゃうぞー', 'とけこむぞー')
    sc = view('カメレオンマン', 'ラズベリー', skills, soldiers=0)
    mem = {'chapter': 3, 'tick': 1}
    choice, evidence = step_once(sc, mem)
    assert choice == 'skill1'
    assert evidence['general_attack_lock'] is True
    assert evidence['general_zero_slots'] == ['skill2']
    assert evidence['use_policy_while_behind'] is True

    # 同じ盤面を敵召喚獣にすると従来どおり劣勢フォールバックが効く。
    sc = view('カメレオンマン', 'ダークエルフ', skills)
    mem = {'chapter': 3, 'tick': 1}
    choice, evidence = step_once(sc, mem)
    assert choice == 'skill2'
    assert evidence['general_attack_lock'] is False
    assert evidence['general_zero_slots'] == []


def test_behind_against_a_general_keeps_the_stronger_damaging_skill():
    # 穴①: セクシーボンバー (ダイナマイト 対将6 / ミサイルくん 対将4) が
    # 劣勢で弱いほうのダメージ技へ落ちない。
    sc = view('セクシーボンバー', 'ラズベリー', ('ダイナマイト', 'ミサイルくん'), soldiers=0)
    mem = {'chapter': 3, 'tick': 1}
    choice, evidence = step_once(sc, mem)
    assert choice == 'skill1'
    assert evidence['general_attack_lock'] is True
    assert evidence['general_zero_slots'] == []


def test_soldiers_switch_all_and_single_target_choice_even_while_behind():
    # 兵士ありは全体、兵士なしは単体（即死は兵士なしの現行例外を維持）。
    cases = [
        # (ally, skills, soldiers, expected)
        ('クレクレ', ('ムシャムシャくう', 'しょうかえき'), 6, 'skill2'),   # 全体
        ('クレクレ', ('ムシャムシャくう', 'しょうかえき'), 0, 'skill1'),   # 即死
        ('バール', ('もうどく', 'マリオネット'), 6, 'skill1'),            # もうどく（全体）
        ('バール', ('もうどく', 'マリオネット'), 0, 'skill2'),            # マリオネット
    ]
    for ally, skills, soldiers, expected in cases:
        sc = view(ally, 'ラズベリー', skills, soldiers=soldiers)
        mem = {'chapter': 3, 'tick': 1}
        choice, evidence = step_once(sc, mem)
        assert choice == expected, ally
        assert evidence['general_attack_lock'] is True, ally
        assert evidence['multiple'] is (soldiers > 0), ally


def learned_choice(sc, mem):
    """同じ盤面で「方針の技は敗北、代替は未試行」と学習させた後の選択。"""
    default, _ = step_once(sc, mem)
    key = mem['monster_menu_choice_key']
    alternative = 'skill2' if default == 'skill1' else 'skill1'
    exp = {'schema': 1, 'situations': {key: {
        'kind': 'monster_menu',
        'actions': {default: {'wins': 0, 'losses': 5}}}}}
    mem['_experience'] = exp
    # 学習だけでは探索が起きる前提（代替が未試行で rate<0.5）。
    assert experience.preferred(exp, key, default=default, kind='monster_menu') == alternative
    mem.pop('monster_stall', None)
    mem.pop('monster_no_damage', None)
    choice, evidence = step_once(sc, mem)
    assert mem['monster_menu_choice_key'] == key
    return default, alternative, choice, evidence


def test_experience_exploration_does_not_override_the_locked_general_choice():
    # 穴②: 対将軍では経験学習に上書きされない。対召喚獣では従来どおり探索する。
    skills = ('たべちゃうぞー', 'とけこむぞー')
    sc = view('カメレオンマン', 'ラズベリー', skills, ally_hp=100, enemy_hp=60, soldiers=0)
    mem = {'chapter': 3, 'tick': 1}
    default, alternative, choice, evidence = learned_choice(sc, mem)
    assert (default, alternative) == ('skill1', 'skill2')
    assert choice == default
    assert evidence['general_attack_lock'] is True

    sc = view('カメレオンマン', 'ダークエルフ', skills, ally_hp=100, enemy_hp=60)
    mem = {'chapter': 3, 'tick': 1}
    default, alternative, choice, evidence = learned_choice(sc, mem)
    assert (default, alternative) == ('skill1', 'skill2')
    assert choice == alternative
    assert evidence['general_attack_lock'] is False


def test_stall_never_switches_into_the_zero_damage_skill_against_a_general():
    # 穴③ end-to-end: なると対ラズベリーでは skill1 を続け、ブロック記録は1回だけ。
    sc = view('なると', 'ラズベリー', ('ぎざぎざ', 'うずまき'), ally_hp=300, enemy_hp=45)
    mem = {'chapter': 3, 'tick': 1}
    actions, blocked = [], []
    for _ in range(2 * MONSTER_STALL_TURNS + 1):
        choice, _ = step_once(sc, mem)
        actions.append(choice)
        blocked += [r for r in mem['_records']
                    if r.get('strategy_variant') == 'monster_stall_general_zero_blocked']
    assert actions == ['skill1'] * (2 * MONSTER_STALL_TURNS + 1)
    assert len(blocked) == 1
    assert mem['monster_stall'].get('zero_blocked') is True

    # 直接呼び出し: blocked のとき停滞しても skill1 のまま。合計上限と
    # 劣勢＋HP減少中では従来どおり retreat になる。
    mem = {'tick': 0}
    ally = SimpleNamespace(name='なると', hp=55)
    enemy = SimpleNamespace(name='ラズベリー', hp=60)
    actions = []
    for i in range(MONSTER_STALL_RETURN_TURNS + 1):
        ally.hp = 55 - 5 * i
        mem['tick'] += 20
        actions.append(menus._monster_stall_switch(
            mem, 'ally', ally, enemy, 'skill1', 2, blocked=('skill2',)))
    assert actions[:-1] == ['skill1'] * MONSTER_STALL_RETURN_TURNS
    assert actions[-1] == 'retreat'
    blocked_direct = [r for r in mem['_records']
                      if r.get('strategy_variant') == 'monster_stall_general_zero_blocked']
    assert len(blocked_direct) == 1

    # blocked の既定値では従来どおりもう一方の技へ切り替わる。
    mem = {'tick': 0}
    ally = SimpleNamespace(name='なると', hp=300)
    enemy = SimpleNamespace(name='ラズベリー', hp=45)
    for _ in range(MONSTER_STALL_TURNS):
        mem['tick'] += 20
        assert menus._monster_stall_switch(mem, 'ally', ally, enemy, 'skill1', 2) == 'skill1'
    mem['tick'] += 20
    assert menus._monster_stall_switch(mem, 'ally', ally, enemy, 'skill1', 2) == 'skill2'


def test_every_summon_against_a_general_only_locks_a_damaging_or_lone_instant_row():
    # 全数照合: 全召喚獣 × 兵士 {6, 0} × {劣勢, 優勢}。
    # v2044: 兵士6でも即死ロックは、相方が純0の4体
    # (とうめいにんげん/ダークエルフ/マミー/クーモン)だけに限る。
    enemy = SimpleNamespace(name='ラズベリー', hp=100)
    instant_locked_at_six = set()
    for name, data in reference.MONSTER_ATTACK_DATA.items():
        first, second = data['skill1'][0], data['skill2'][0]
        for soldiers in (6, 0):
            for ally_hp, enemy_hp in ((60, 100), (200, 60)):
                foe = SimpleNamespace(name='ラズベリー', hp=enemy_hp)
                evidence = {}
                choice = _monster_attack_policy_default(
                    'ally', SimpleNamespace(name=name, hp=ally_hp), foe,
                    [first, second], first, second, ally_hp, enemy_hp,
                    {'battle': {'enemy_soldiers': soldiers}}, evidence=evidence)
                for slot in ('skill1', 'skill2'):
                    slot_row = data[slot]
                    if len(slot_row) > 5 and slot_row[5] is True:
                        assert slot not in evidence['general_zero_slots'], (name, slot)
                if not evidence.get('general_attack_lock'):
                    continue
                assert choice in ('skill1', 'skill2'), name
                assert choice not in evidence['general_zero_slots'], name
                score = evidence['score1'] if choice == 'skill1' else evidence['score2']
                assert score > 0, name
                row = data[choice]
                skill_name, _vs_monster, vs_general = row[0], row[1], row[2]
                if _fold_skill(skill_name) in _MONSTER_INSTANT_DEATH:
                    other_score = (evidence['score2'] if choice == 'skill1'
                                   else evidence['score1'])
                    # 即死ロックは兵士なし、または相方が純0で即死がそれを
                    # 上回る (instant_death_over_zero) ときだけ。
                    assert soldiers == 0 or (
                        evidence['instant_death_over_zero'] and other_score == 0), (
                        name, soldiers, evidence)
                    if soldiers == 6:
                        instant_locked_at_six.add(name)
                else:
                    assert vs_general > 0, name
                    assert not (len(row) > 5 and row[5] is True), name
    assert instant_locked_at_six == {
        'とうめいにんげん', 'ダークエルフ', 'マミー', 'クーモン'}


def test_woodball_self_destruct_is_not_blocked_by_general_zero_slots_on_stall():
    # 自傷技（ばくはつする、スコア -1）は状態異常（スコア 0）ではないため
    # general_zero_slots に入れず、停滞時は従来どおり切替可能であることを確認。
    # HP100 is above the last third of 233, where the blast is chosen at once.
    sc = view('ウッドボール', 'ラズベリー', ('たいあたり', 'ばくはつする'),
              ally_hp=100, enemy_hp=100, soldiers=0)
    mem = {'chapter': 3, 'tick': 1}
    actions = []
    for _ in range(MONSTER_STALL_TURNS + 1):
        choice, evidence = step_once(sc, mem)
        assert 'skill2' not in evidence['general_zero_slots']
        actions.append(choice)
    assert actions[:MONSTER_STALL_TURNS] == ['skill1'] * MONSTER_STALL_TURNS
    assert actions[-1] == 'skill2'


def test_unread_soldiers_do_not_promote_instant_death_and_reevaluate_when_measured():
    # 敵兵数が未読 (None) では即死技 (タマシイヌキ、対将0) を正ダメージ技より上にせず、
    # 選ばれた通常攻撃のほうは従来どおりロックする。
    ev = {}
    choice = _monster_attack_policy_default(
        'ally', SimpleNamespace(name='デス', hp=60),
        SimpleNamespace(name='ラズベリー', hp=100),
        ['しにがみのカマ', 'タマシイヌキ'], 'しにがみのカマ', 'タマシイヌキ',
        60, 100, {}, evidence=ev)
    assert choice == 'skill1'
    assert ev['general_attack_lock'] is True
    assert ev['multiple'] is None
    assert ev['score2'] == 0.5     # 未読時は撃破候補だが確定扱いしない

    # 実測で敵兵 0 のときは即死技でロックする。
    ev_zero = {}
    choice_zero = _monster_attack_policy_default(
        'ally', SimpleNamespace(name='デス', hp=60),
        SimpleNamespace(name='ラズベリー', hp=100),
        ['しにがみのカマ', 'タマシイヌキ'], 'しにがみのカマ', 'タマシイヌキ',
        60, 100, {'battle': {'enemy_soldiers': 0}}, evidence=ev_zero)
    assert choice_zero == 'skill2'
    assert ev_zero['general_attack_lock'] is True

    # 最初の観測で敵兵数が未読のままキャッシュされても、確定前に敵兵6体が読めれば再評価される。
    # 未読では単体ダメージ技、実測で兵士がいれば全体攻撃へ変わる行で確認する。
    sc_unread = view('レッドドラゴン', 'ラズベリー', ('ウイング', 'マグマふんしゃ'),
                     ally_hp=200, enemy_hp=100, soldiers=None)
    sc_six = view('レッドドラゴン', 'ラズベリー', ('ウイング', 'マグマふんしゃ'),
                  ally_hp=200, enemy_hp=100, soldiers=6)
    mem = {'chapter': 3, 'tick': 20}
    menus.monster_menu_step(sc_unread, mem)
    assert mem['monster_menu_choice'] == 'skill2'
    mem['tick'] = 21       # 同一ターン保持の窓内でも、確定前の実測で再評価する
    menus.monster_menu_step(sc_six, mem)
    assert mem['monster_menu_choice'] == 'skill1'

    # 劣勢かつ敵兵数が未読のダークエルフ (ひとだまくん=即死 / ダークフォース=状態異常):
    # v2044 では即死0.5が純0の状態異常を上回り (instant_death_over_zero)、
    # 兵士未読でも即死ロックが立ち、状態異常技は一度も選ばれない。
    sc_de = view('ダークエルフ', 'ラズベリー', ('ひとだまくん', 'ダークフォース'),
                 ally_hp=60, enemy_hp=100, soldiers=None)
    mem_de = {'chapter': 3, 'tick': 1}
    choice_de, ev_de = step_once(sc_de, mem_de)
    assert choice_de == 'skill1'
    assert ev_de['general_attack_lock'] is True
    assert ev_de['instant_death_over_zero'] is True
    assert ev_de['general_zero_slots'] == ['skill2']
    assert ev_de['use_policy_while_behind'] is True
    for _ in range(2):
        choice_de, ev_de = step_once(sc_de, mem_de)
        assert choice_de == 'skill1'
        assert ev_de['general_zero_slots'] == ['skill2']


def test_same_turn_stall_latch_does_not_resurrect_a_blocked_zero_skill():
    mem = {'tick': 10}
    ally = SimpleNamespace(name='なると', hp=300)
    enemy = SimpleNamespace(name='ラズベリー', hp=45)
    assert menus._monster_stall_switch(
        mem, 'ally', ally, enemy, 'skill2', 2, enemy_soldiers=6) == 'skill2'

    mem['tick'] = 11
    assert menus._monster_stall_switch(
        mem, 'ally', ally, enemy, 'skill1', 2, enemy_soldiers=6,
        blocked=('skill2',)) == 'skill1'
    assert mem['monster_stall']['turns'] == {'skill2': 1}
