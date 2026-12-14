"""半熟英雄が卵を持ったまま使わず敗北する事例への回帰 (v1974).

合成観測のみ (ROM/live input 不可)。検証レベル:
- ケース1/2 は predicate と battle_step の両方 (ケース2 は HP を 3 ずつ
  落とすチップ被弾系列で、カードフローが先行する途中フレームを経て
  HP33 で battle_egg_before_retreat が発火することを battle_step 経由で
  確認した)。
- ケース3/4 は predicate レベル (卵残数0 / 開放予算枯渇で述語が False)。
- ケース5〜8 は test_hanjuku_hero_losing_melee の系列を流用し、
  battle_hero_survival_recheck の発火/不発火を battle_step 経由で確認する。
"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from docich import hanjuku_policy as p
from test_hanjuku_hero_losing_melee import (MASH, failed_open_budget, memory,
                                            panel, record_names, start_battle)
from test_hanjuku_survival import battle as screen_of

ENEMY = 'アテナ'
ENEMY_HP = 66
HERO = 'どうし'


def charted_mem(hp, egg_uses=2, survival=None):
    """主人公・チャート札あり・敵66固定の局面 (test_charted_hero_fights_keep_their_chart と同局面)。"""
    mem = {'chapter': 2, 'egg_uses': {HERO: egg_uses},
           'attack': {'side': 'attack', 'general': HERO, 'castle': None, 'step': '2-V1'},
           'battle': {'ally': HERO, 'enemy': ENEMY, 'ally_hp': hp, 'enemy_hp': ENEMY_HP,
                      'start_ally_hp': 90, 'start_enemy_hp': ENEMY_HP, 'side': 'attack',
                      'step': '2-V1', 'planned_cards': ['クースカン'], 'cards_used': [],
                      'card_evidence_version': 1}}
    if survival is not None:
        mem['battle']['survival'] = survival
    return mem


def test_charted_hero_at_54_vs_66_opens_neither_egg_rescue_nor_hero_recheck():
    # ケース1: チャート戦ガード。HP54 vs 66 では dying にならず、
    # 卵救済も主人公再チェックも発火しない。
    mem = charted_mem(54)
    assert p._dying_with_egg(mem, mem['battle']) is False
    assert not p._egg_before_retreat(mem, mem['battle'])
    for _ in range(6):
        p.battle_step(screen_of(mem), mem)
    assert 'battle_egg_before_retreat' not in record_names(mem)
    assert 'battle_hero_survival_recheck' not in record_names(mem)


def test_dying_with_egg_fires_egg_rescue_in_battle_step_at_hp33():
    # ケース2 (B1): 同条件で HP が 90 から 3 ずつ落ちて 33 になると
    # (敵66の半分以下 = dying_with_egg)、battle_step 経由で
    # battle_egg_before_retreat が発火する。途中はチャート札の
    # カードフローが先行するが、発火時に中断・解放される。
    mem = charted_mem(90)
    first_predicate_hp = None
    fired = None
    for hp in range(90, 32, -3):
        # 発火まではチャート札が未消化のまま残っているはず (消費されると
        # not planned_cards 経由で HP33 より前に発火してしまう)。
        assert mem['battle']['planned_cards'] == ['クースカン']
        mem['battle']['ally_hp'] = hp
        if first_predicate_hp is None and p._egg_before_retreat(mem, mem['battle']):
            first_predicate_hp = hp
        actions = p.battle_step(screen_of(mem), mem)
        recs = [r for r in mem.get('_records', [])
                if r.get('decision') == 'battle_egg_before_retreat']
        if recs:
            fired = (hp, actions, recs[-1])
            break
    assert fired is not None
    hp, actions, rec = fired
    assert first_predicate_hp == 33 == hp
    assert hp == 33 and hp > 12  # 致死帯 (HP12以下) より前に発火する
    assert actions == [p.pad('b')]
    assert mem['battle']['command_open_pending']['owner'] == 'survival'
    assert not mem['battle'].get('card_flow')
    assert rec['observed_metric']['dying_with_egg'] is True
    assert rec['observed_metric']['ally_hp'] == 33


def test_zero_egg_uses_blocks_egg_before_retreat_at_dying_hp():
    # ケース3: 卵残数0 では、dying な HP33 でも卵救済は発火しない。
    mem = charted_mem(33, egg_uses=0)
    assert p._dying_with_egg(mem, mem['battle']) is False
    assert not p._egg_before_retreat(mem, mem['battle'])


def test_exhausted_open_budget_blocks_egg_before_retreat():
    # ケース4: survival opens=12 (予算枯渇) では発火しない。
    mem = charted_mem(33, survival={'opens': 12})
    assert p._dying_with_egg(mem, mem['battle']) is True
    assert not p._egg_before_retreat(mem, mem['battle'])


def losing_hero_after_failed_open(survival_updates):
    """押し負け系列: 開幕B失敗の予算状態に survival 更新を重ね、HP81 で押し込み、HP54 を返す。"""
    mem = memory()
    start_battle(mem)
    failed_open_budget(mem)
    mem['battle']['survival'].update(survival_updates)
    assert p.battle_step(panel(ally_hp=81), mem) == MASH
    actions = p.battle_step(panel(ally_hp=54), mem)
    return mem, actions


def rechecks(mem):
    return [r for r in mem.get('_records', [])
            if r.get('decision') == 'battle_hero_survival_recheck']


def test_hero_recheck_reopens_after_one_failed_egg_selection():
    # ケース5 (A(b)): 卵を選択したが召喚が成立しなかった試行
    # (egg_attempted=True, egg_attempts=1, egg_attempt_hp=81 > 現在HP54) は
    # #5143/#5144 の試行予算で未消費であり、主人公再チェックが発火する。
    mem, actions = losing_hero_after_failed_open(
        {'egg_attempted': True, 'egg_attempts': 1, 'egg_attempt_hp': 81})
    assert actions == [p.pad('b')]
    assert len(rechecks(mem)) == 1
    assert rechecks(mem)[0]['observed_metric']['egg_attempts'] == 1
    assert rechecks(mem)[0]['observed_metric']['episode'] == 1


def test_hero_recheck_blocked_at_egg_attempt_hard_limit():
    # ケース6: egg_attempts=4 (硬上限) では主人公再チェックは発火しない。
    mem, actions = losing_hero_after_failed_open(
        {'egg_attempted': True, 'egg_attempts': 4, 'egg_attempt_hp': 81})
    assert p._egg_attempt_spent(mem['battle']['survival'], 54) is True
    assert actions == MASH
    assert rechecks(mem) == []


def test_hero_recheck_blocked_while_egg_pending():
    # ケース7: egg_attempts=1 で試行予算は残っていても egg_pending 中は発火しない。
    mem, actions = losing_hero_after_failed_open(
        {'egg_attempted': True, 'egg_attempts': 1, 'egg_attempt_hp': 81,
         'egg_pending': True})
    assert p._egg_attempt_spent(mem['battle']['survival'], 54) is False
    assert actions == MASH
    assert rechecks(mem) == []


def test_hero_recheck_blocked_for_legacy_egg_attempted_without_counter():
    # ケース8: egg_attempted=True のみ (egg_attempts 無し) の旧形式では
    # _egg_attempt_spent のレガシー扱いで消費済みとなり、発火しない。
    mem, actions = losing_hero_after_failed_open({'egg_attempted': True})
    assert 'egg_attempts' not in mem['battle']['survival']
    assert p._egg_attempt_spent(mem['battle']['survival'], 54) is True
    assert actions == MASH
    assert rechecks(mem) == []
