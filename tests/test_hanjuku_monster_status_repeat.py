"""v1948: モンスター対モンスターで0ダメージ状態異常技を連打しない回帰テスト。

v2044 で即死候補(0.5)が純0の状態異常を上回るようになり、即死+状態異常の
4体 (とうめいにんげん/ダークエルフ/マミー/クーモン) も状態異常側が
1回試行でラッチされる。純粋な両技0 (バリゾーゴン等) は従来どおり
attackless の「各1回試行→帰還」で、ラッチは立たない。
対モンスターで0ダメージ・効果付きの技を1回送信したら attempt latch が
立ち、その戦闘内の同じ敵モンスターには再試行せずダメージ技へ切り替える。
初回の試行は従来どおり許可する（ラッチが空の間は従来動作）。
"""
import json
from types import SimpleNamespace

import pytest

from docich import hanjuku_experience as experience
from docich import hanjuku_reference as reference
from docich.hanjuku.flows import battle_menus as menus
from docich.hanjuku.flows.battle_menus import MONSTER_STATUS_SKILL_TRIES, MONSTER_STALL_TURNS
from docich.hanjuku.judgment.events import _monster_status_repeat_slots
from docich.hanjuku.os_layer.commands import pad

KAMELEON = ('たべちゃうぞー', 'とけこむぞー')   # 対モ 11 / 対モ0・効果付き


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


@pytest.fixture(autouse=True)
def no_return_risk(monkeypatch):
    monkeypatch.setattr(menus, '_summoner_return_risk', lambda *args: {})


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


def step_once(sc, mem):
    """キャッシュを空にして1回だけ再決定させ、choice と record を返す。"""
    mem['tick'] = int(mem.get('tick') or 0) + 20
    mem.pop('monster_menu_choice', None)
    mem['_records'] = []
    menus.monster_menu_step(sc, mem)
    record = next(r for r in mem['_records'] if r.get('decision') == 'monster_menu_choice')
    return mem['monster_menu_choice'], record


def latched_enemy_mem():
    """カメレオンマン vs ダークエルフでとけこむぞーを1回送信済みの mem。"""
    sc = view('カメレオンマン', 'ダークエルフ', KAMELEON)
    mem = {'chapter': 3, 'tick': 1}
    drive_to_send(sc, mem)
    assert mem['monster_menu_choice'] == 'skill2'
    return sc, mem


def test_status_skill_is_tried_once_then_the_damage_skill_takes_over():
    # ケース1（中核）: chart_bot:2146 の盤面の継続。初回は劣勢フォールバックで
    # skill2 を送信しラッチを記録。次ターン同一盤面（両HP不変＝キャッシュが
    # 効く盤面）ではキャッシュ再決定条件により skill1 へ切り替える。
    assert MONSTER_STATUS_SKILL_TRIES == 1
    sc, mem = latched_enemy_mem()
    state = mem['monster_status_tried_menu']
    assert state['scope'] == ['カメレオンマン', 'ダークエルフ']
    assert state['tried'] == {'skill2': 'とけこむぞー'}

    drive_to_send(sc, mem)
    assert mem['monster_menu_choice'] == 'skill1'
    record = next(r for r in mem['_records']
                  if r.get('decision') == 'monster_menu_choice')
    metric = record['observed_metric']
    assert metric['monster_status_tried'] == {'skill2': 'とけこむぞー'}
    assert metric['monster_status_repeat_blocked'] == ['skill2']
    assert '状態異常技はこの敵モンスターに1回試行済み' in record['reason'] \
        or metric['action'] == 'skill1'


def test_experience_cannot_restore_a_latched_status_skill(monkeypatch):
    # ケース2: ラッチ記録後に経験学習が skill2 を指しても最終ガードで skill1。
    sc, mem = latched_enemy_mem()
    monkeypatch.setattr(menus.experience, 'preferred',
                        lambda *args, **kwargs: 'skill2')
    choice, record = step_once(sc, mem)
    assert choice == 'skill1'
    assert record['observed_metric']['monster_status_repeat_blocked'] == ['skill2']
    assert '状態異常技はこの敵モンスターに1回試行済み' in record['reason']


def test_stall_switch_never_switches_back_into_a_latched_slot():
    # ケース3: ダメージ技で停滞しても停滞切替がラッチ済みスロットへ戻らない。
    sc, mem = latched_enemy_mem()
    blocked = []
    for _ in range(MONSTER_STALL_TURNS + 1):
        choice, _record = step_once(sc, mem)
        assert choice == 'skill1'
        blocked += [r for r in mem['_records']
                    if r.get('strategy_variant') == 'monster_stall_status_repeat_blocked']
    assert len(blocked) == 1
    assert blocked[0]['observed_metric']['blocked'] == 'skill2'
    assert mem['monster_stall'].get('zero_blocked') is True


def test_untried_status_skill_is_still_explorable_by_experience():
    # ケース4: ラッチ無しでは従来どおり経験探索が状態異常技を選べる
    # （test_hanjuku_monster_vs_general_policy.py:126 の期待を固定）。
    sc = view('カメレオンマン', 'ダークエルフ', KAMELEON, ally_hp=100, enemy_hp=60)
    mem = {'chapter': 3, 'tick': 1}
    default, _ = step_once(sc, mem)
    assert default == 'skill1'
    key = mem['monster_menu_choice_key']
    exp = {'schema': 1, 'situations': {key: {
        'kind': 'monster_menu',
        'actions': {'skill1': {'wins': 0, 'losses': 5}}}}}
    mem['_experience'] = exp
    assert experience.preferred(exp, key, default=default,
                                kind='monster_menu') == 'skill2'
    mem.pop('monster_stall', None)
    mem.pop('monster_no_damage', None)
    choice, record = step_once(sc, mem)
    assert choice == 'skill2'
    assert record['observed_metric']['monster_status_tried'] == {}
    assert record['observed_metric']['monster_status_repeat_blocked'] == []
    assert not mem.get('monster_status_tried_menu')


def test_damaging_effect_skill_may_repeat():
    # ケース5: バール（もうどく/マリオネット）は両技とも対モ正のため対象外。
    # 劣勢でマリオネットを送信した次のターンでも再び選べる。
    sc = view('バール', 'ダークエルフ', ('もうどく', 'マリオネット'))
    mem = {'chapter': 3, 'tick': 1}
    drive_to_send(sc, mem)
    assert mem['monster_menu_choice'] == 'skill2'
    assert not mem.get('monster_status_tried_menu')

    mem.pop('monster_menu_choice', None)
    drive_to_send(sc, mem)
    assert mem['monster_menu_choice'] == 'skill2'
    assert not mem.get('monster_status_tried_menu')


def test_halving_menu_keeps_halving_and_is_not_returned_as_attackless():
    # ケース6: バリゾーゴンの「ばらす」は威力0でも必中のHP半減 (オーナー 2026-12-22)。
    # ラッチも attackless の「各1回試行→不利なら帰還」も適用しない。
    # (とうめいにんげんは v2044 で即死+状態異常の4体となり、対モンスターでも
    #  skill1→skill2→retreat の新契約は test_hanjuku_instant_death_progress.py が固定する。)
    ally = SimpleNamespace(name='バリゾーゴン', hp=44, side='ally')
    enemy = SimpleNamespace(name='コマイヌ', hp=85, side='enemy')
    sc = SimpleNamespace(
        menu_rows=[SimpleNamespace(known=s, y=160 + 16 * i)
                   for i, s in enumerate(['ばらす', 'わるぐち', 'たまごにもどれ'])],
        egg_rows=[ally, enemy], menu_cursor=160, field_soldiers=None)
    mem = {'chapter': 3, 'tick': 1}
    outcomes = []
    for hp in (44, 31, 21):
        ally.hp = hp
        choice, _record = step_once(sc, mem)
        outcomes.append(choice)
    assert outcomes[0] == 'skill1' and 'retreat' not in outcomes
    assert not mem['monster_stall'].get('returned')
    assert not mem.get('monster_status_tried_menu')


def test_against_a_general_the_v1947_lock_is_unchanged_and_no_latch_is_written():
    # ケース7: 将軍相手は v1947 のロック（skill1）が維持されラッチも立たない。
    sc = view('カメレオンマン', 'ラズベリー', KAMELEON, soldiers=0)
    mem = {'chapter': 3, 'tick': 1}
    drive_to_send(sc, mem)
    assert mem['monster_menu_choice'] == 'skill1'
    assert not mem.get('monster_status_tried_menu')
    record = next(r for r in mem['_records']
                  if r.get('decision') == 'monster_menu_choice')
    assert record['observed_metric']['general_attack_lock'] is True
    assert record['observed_metric']['monster_status_tried'] == {}
    assert record['observed_metric']['monster_status_repeat_blocked'] == []


@pytest.mark.parametrize('with_battle', [False, True])
def test_enemy_change_resets_the_latch_scope(with_battle):
    # ケース8: 同一ペアでラッチ記録後、敵名を変えた盤面では初回試行が再許可。
    # battle dict あり（battle内ラッチ）と なし（mem フラットラッチ）の両経路。
    mem = {'chapter': 3, 'tick': 1}
    if with_battle:
        mem['battle'] = {}
    sc, _mem = None, mem
    sc = view('カメレオンマン', 'ダークエルフ', KAMELEON)
    drive_to_send(sc, mem)
    assert mem['monster_menu_choice'] == 'skill2'
    if with_battle:
        assert mem['battle']['monster_status_tried']['tried'] == {'skill2': 'とけこむぞー'}
        assert not mem.get('monster_status_tried_menu')
    else:
        assert mem['monster_status_tried_menu']['tried'] == {'skill2': 'とけこむぞー'}

    ally = SimpleNamespace(name='カメレオンマン', hp=60, side='ally')
    foe = SimpleNamespace(name='クイーン', hp=100, side='enemy')
    assert menus._monster_status_tried(mem, mem.get('battle'), ally, foe) == {}

    sc2 = view('カメレオンマン', 'クイーン', KAMELEON)
    drive_to_send(sc2, mem)
    assert mem['monster_menu_choice'] == 'skill2'
    assert menus._monster_status_tried(mem, mem.get('battle'), ally, foe) == \
        {'skill2': 'とけこむぞー'}
    assert menus._monster_status_tried(
        mem, mem.get('battle'), ally,
        SimpleNamespace(name='ダークエルフ', hp=100, side='enemy')) == {}


def _ns(name):
    return SimpleNamespace(name=name, hp=100) if name is not None else None


@pytest.mark.parametrize('owner,ally_name,enemy_name,skills,expected', [
    # 陽性: 完全一致した0ダメージ効果技（相手はダメージ正）
    ('ally', 'カメレオンマン', 'ダークエルフ', ['たべちゃうぞー', 'とけこむぞー'], ('skill2',)),
    # OCRで濁点が落ちた表記も _fold_skill 経由で完全一致する
    ('ally', 'カメレオンマン', 'ダークエルフ', ['たべちゃうぞー', 'とけこむそー'], ('skill2',)),
    # skill1 側が対象のモンスター
    ('ally', 'さすらいマンボー', 'ダークエルフ', ['あのひのおもい', 'さすらいのうた'], ()),     # HP半減は必中
    # なるとは damage_first 規則が優先するが、ヘルパーは対象を列挙する
    ('ally', 'なると', 'ダークエルフ', ['ぎざぎざ', 'うずまき'], ('skill2',)),
    # v2044 陽性: 即死候補(0.5)+状態異常(0)の4体は状態異常側をラッチする
    ('ally', 'とうめいにんげん', 'ダークエルフ', ['イタズラがき', 'イナイイナイバア'], ('skill2',)),
    ('ally', 'ダークエルフ', 'コマイヌ', ['ひとだまくん', 'ダークフォース'], ('skill2',)),
    ('ally', 'マミー', 'ダークエルフ', ['ファラオのさばき', 'ほうたいのまい'], ('skill2',)),
    ('ally', 'クーモン', 'ダークエルフ', ['ちょうみりょう', 'くうもん！'], ('skill1',)),
    # v2044 維持: 正ダメージ相方を持つ即死行の既存ラッチは外れない
    ('ally', 'デス', 'ダークエルフ', ['しにがみのカマ', 'タマシイヌキ'], ('skill2',)),
    ('ally', 'エッグベビー', 'ダークエルフ', ['バブーチョップ', 'オギャービーム'], ('skill2',)),
    # fail-closed 表
    ('enemy', 'カメレオンマン', 'ダークエルフ', ['たべちゃうぞー', 'とけこむぞー'], ()),
    (None, 'カメレオンマン', 'ダークエルフ', ['たべちゃうぞー', 'とけこむぞー'], ()),
    ('ally', None, 'ダークエルフ', ['たべちゃうぞー', 'とけこむぞー'], ()),
    ('ally', 'カメレオンマン', None, ['たべちゃうぞー', 'とけこむぞー'], ()),
    ('ally', 'カメレオンマン', 'ラズベリー', ['たべちゃうぞー', 'とけこむぞー'], ()),   # 将軍
    ('ally', 'カメレオンマン', '不明な敵', ['たべちゃうぞー', 'とけこむぞー'], ()),     # 未知の敵
    ('ally', 'カメレオンマン', 'ダークエルフ', ['たべちゃうぞー'], ()),               # 片技のみ
    ('ally', 'カメレオンマン', 'ダークエルフ', ['たべちゃうぞー', 'とけこむぞー', 'ふくらむ'], ()),
    ('ally', 'カメレオンマン', 'ダークエルフ', ['とけこむぞー', 'たべちゃうぞー'], ()),  # 行順違い
    ('ally', 'カメレオンマン', 'ダークエルフ', ['たべちゃうぞー', 'とけこむぞ'], ()),    # 部分読み
    ('ally', 'バール', 'ダークエルフ', ['たべちゃうぞー', 'とけこむぞー'], ()),        # 別モンスター名
    ('ally', 'バール', 'ダークエルフ', ['もうどく', 'マリオネット'], ()),              # ダメージ付き効果技
    ('ally', 'ウッドボール', 'ダークエルフ', ['たいあたり', 'ばくはつする'], ()),      # 自損行
    ('ally', 'おめでとり', 'ダークエルフ', ['ミカンをおす', 'あたためる'], ()),         # 自爆行
    ('ally', 'ちきゅうちゃん', 'ダークエルフ', ['だいじしん', 'ハルマゲドン'], ()),    # 相方が自損で正でない
    ('ally', 'しろまどうし', 'ダークエルフ', ['ケアル', 'ソーリー'], ()),              # 回復行
    ('ally', 'ゾンビ', 'ダークエルフ', ['ゾンビパンチ', 'ケアル'], ()),                # 回復行・両技0
    ('ally', 'バリゾーゴン', 'ダークエルフ', ['ばらす', 'わるぐち'], ()),              # 純粋な両技0・非即死
    ('ally', 'なぞの獣', 'ダークエルフ', ['イタズラがき', 'イナイイナイバア'], ()),      # 未知の召喚獣
    ('ally', 'ランプキン', 'ダークエルフ', ['へんなおどり', 'かぼちゃ'], ()),          # 両技0・専用周期
])
def test_monster_status_repeat_slots_fail_closed(owner, ally_name, enemy_name, skills, expected):
    # ケース9: 判定ヘルパーの単体（条件1-6 + v2044 の即死候補ラッチ）。
    assert _monster_status_repeat_slots(
        owner, _ns(ally_name), _ns(enemy_name), skills) == expected


@pytest.mark.parametrize('with_battle', [False, True])
def test_latch_dict_survives_a_json_round_trip(with_battle):
    # ケース10: プロセス再起動相当。JSON往復でも scope/tried が保たれる。
    mem = {'chapter': 3, 'tick': 1}
    if with_battle:
        mem['battle'] = {}
    sc = view('カメレオンマン', 'ダークエルフ', KAMELEON)
    drive_to_send(sc, mem)
    store = mem['battle'] if with_battle else mem
    key = 'monster_status_tried' if with_battle else 'monster_status_tried_menu'
    restored_state = json.loads(json.dumps(store[key]))
    assert restored_state['scope'] == ['カメレオンマン', 'ダークエルフ']
    assert restored_state['tried'] == {'skill2': 'とけこむぞー'}
    restored = {'monster_status_tried_menu': restored_state} if not with_battle \
        else {'battle': {'monster_status_tried': restored_state}}
    ally = SimpleNamespace(name='カメレオンマン', hp=60)
    enemy = SimpleNamespace(name='ダークエルフ', hp=100)
    assert menus._monster_status_tried(
        restored, restored.get('battle'), ally, enemy) == {'skill2': 'とけこむぞー'}
