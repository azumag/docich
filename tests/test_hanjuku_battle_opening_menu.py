"""#5959: a wounded egg/card holder gets a bounded menu attempt at battle start.

Owner 2026-11-30: 戦闘は必ずHP>0で始まる。開始直後、敵へダメージを与える前に
メニューを開く試みが起き、低HPかつ卵・切り札を所持する将軍がいれば実メニュー
での使用判断へつなげる。実例: 味方HP13・卵所持の将軍がベーグル戦でメニューを
一度も開かず敗北した。
"""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import hanjuku_policy as p
from docich.hanjuku_screen import Battle, Screen
from docich.hanjuku_font import TextLine


def memory(hp=13, enemy_hp=10, ally='ココット', enemy='ミント', egg_uses=1,
           planned_cards=(), **cur_extra):
    cur = {'enemy': enemy, 'ally': ally,
           'start_enemy_hp': enemy_hp, 'start_ally_hp': hp,
           'enemy_hp': enemy_hp, 'ally_hp': hp,
           'step': None, 'cards_used': [], 'planned_cards': list(planned_cards),
           'card_evidence_version': 1}
    cur.update(cur_extra)
    mem = {'chapter': 1, 'battle': cur}
    if egg_uses is not None:
        mem['egg_uses'] = {ally: egg_uses}
    return mem


def battle(mem):
    cur = mem['battle']
    return Screen([], None, '', kind='battle', battle=Battle(
        cur['enemy'], cur['enemy_hp'], cur['ally'], cur['ally_hp']))


def menu(labels=('たまごをつかう', 'たいきゃく'), selected=0, kind='battle_menu'):
    lines = [TextLine(175 + 16*i, tuple((160+8*j, ch) for j, ch in enumerate(label)))
             for i, label in enumerate(labels)]
    hand = None if selected is None else (138, 169+16*selected, 156, 181+16*selected)
    return Screen(lines, hand, ''.join(labels), kind=kind)


def decisions(mem):
    return [r.get('decision') for r in mem.get('_records', [])]


def test_wounded_egg_holder_gets_a_menu_attempt_before_any_damage():
    # ココット 13/24 (<=70% of max) entering a ミント fight at its opening HP
    # with one observed egg use left: the old gates stay silent, so the new
    # opening inspection is the only path that can offer the menu.
    mem = memory()
    assert p._survival_needed(mem['battle']) is False
    assert p.battle_step(battle(mem), mem) == [p.pad('b')]
    cur = mem['battle']
    assert cur['command_open_pending']['owner'] == 'survival'
    assert cur['opening_resource_menu'] == {'opens': 1}
    assert cur['survival']['opens'] == 1
    assert cur['survival']['pending_opens'] == 1
    assert 'battle_opening_resource_menu' in decisions(mem)
    assert 'battle_command_open_requested' in decisions(mem)


def test_thought_zero_enemy_does_not_open_an_egg_only_opening_menu_before_critical_hp():
    mem = memory(hp=13, enemy_hp=60, enemy='シフォン', egg_uses=1)
    assert p._opening_resource_menu(mem, mem['battle']) is None

    with_cards = memory(hp=13, enemy_hp=60, enemy='シフォン', egg_uses=1,
                        planned_cards=('フットバース',))
    window = p._opening_resource_menu(with_cards, with_cards['battle'])
    assert window is not None and window['held'] == 'cards'


def test_opening_menu_reaches_egg_use_for_the_wounded_holder():
    mem = memory()
    p.battle_step(battle(mem), mem)
    # No きりふだ row: this general carries no cards, so the survival menu
    # goes straight to the observed egg row already under the cursor.
    assert p.battle_menu_step(menu(), mem) == [p.pad('a')]
    rescue = mem['battle']['survival']
    assert rescue['egg_attempted'] is True
    assert rescue['egg_attempts'] == 1
    rec = mem['_records'][-1]
    assert rec['decision'] == 'battle_survival_select'
    assert rec['observed_metric']['label'] == 'たまごをつかう'


def test_measured_egg_selection_clears_the_unconfirmed_menu_open():
    # docich#7292: a degraded/incomplete menu path can select the egg without
    # the full battle-menu receipt that normally pops command_open_pending.
    # Reaching the egg row still proves the B opened the menu; keeping the
    # stale pending blocks the post-egg card decision until HP0.
    mem = memory()
    mem['battle']['command_open_pending'] = {'owner': 'survival', 'waits': 2}
    p._note_egg_selected(mem)
    assert 'command_open_pending' not in mem['battle']
    assert mem['battle']['egg_selected'] == 1
    rec = [r for r in mem['_records']
           if r['decision'] == 'battle_command_open_receipt_inferred'][-1]
    assert rec['observed_metric']['owner'] == 'survival'
    assert rec['observed_metric']['egg_selected'] == 1


def test_opening_menu_b_is_not_repressed_while_the_box_may_be_sliding_in():
    # docich#6648/g1635 グレイ vs ゼウス: the full HP panel stayed
    # visible while the command box was sliding in. Two early retry B presses
    # went out before the first readable menu. v1980 intentionally resumes
    # melee once cumulative damage since the open press reaches 8, so this
    # no-double-B regression keeps the chip damage below that latch.
    mem = memory(hp=24, enemy_hp=49, egg_uses=4)
    screen = battle(mem)
    assert p.battle_step(screen, mem) == [p.pad('b')]
    for hp in (24, 22, 20, 18):
        screen.battle.ally_hp = hp
        assert p.battle_step(screen, mem) == [{'type': 'wait', 'ms': 50}]
    assert mem['battle']['command_open_pending']['owner'] == 'survival'
    assert sum(r.get('decision') == 'battle_command_open_requested'
               for r in mem.get('_records', ())) == 1


def test_opening_menu_mashes_after_a_single_lethal_hit_during_the_slide():
    # docich#6773/g1639 デュオニソス vs マスカット: the first open press was
    # followed by a fresh 44->35-class hit. Waiting inputless for the whole
    # measured 5.5 s slide consumed the remaining HP. Before the p90 open
    # latency, the egg-priority open keeps its no-double-B guard and resumes
    # melee instead of retrying early.
    mem = memory(hp=24, enemy_hp=49, egg_uses=4)
    screen = battle(mem)
    assert p.battle_step(screen, mem) == [p.pad('b')]
    mem['battle']['command_open_pending']['issued_at'] -= 2.5
    screen.battle.ally_hp = 15
    actions = p.battle_step(screen, mem)
    assert actions[0]['buttons'] == ['a']
    assert all(action.get('buttons') != ['b'] for action in actions)
    assert mem['battle']['command_open_pending']['critical_hp_drop'] == 9
    assert 'open_retries' not in mem['battle']['command_open_pending']
    assert any(r.get('decision') == 'battle_command_open_critical_melee'
               for r in mem.get('_records', []))
    assert not any(r.get('decision') == 'battle_command_open_retry'
                   for r in mem.get('_records', []))
    # If the original B was in fact accepted, the readable menu still owns
    # the egg selection after the intervening melee burst.
    assert p.battle_menu_step(menu(), mem) == [p.pad('a')]
    assert mem['battle']['survival']['egg_attempted'] is True


def test_opening_menu_retries_b_once_after_p90_during_a_lethal_burst():
    # docich#6794/g1639 キッシュ vs カペリーニ: the lethal burst reached the
    # open wait at 17->8 and the battle ended inside the full 5.5 s budget.
    # Past the measured p90 latency, one bounded B re-send is the remaining
    # chance to reach the egg row; later retries keep the full latency guard.
    mem = memory(hp=24, enemy_hp=49, egg_uses=4)
    screen = battle(mem)
    assert p.battle_step(screen, mem) == [p.pad('b')]
    mem['battle']['command_open_pending']['issued_at'] -= p.COMMAND_OPEN_CRITICAL_RETRY_SECONDS + 0.1
    screen.battle.ally_hp = 15
    assert p.battle_step(screen, mem) == [p.pad('b')]
    pending = mem['battle']['command_open_pending']
    assert pending['open_retries'] == 1
    assert pending['critical_open_retry_used'] is True
    retry = [r for r in mem.get('_records', [])
             if r.get('decision') == 'battle_command_open_retry'][-1]
    assert retry['observed_metric']['evidence'] == 'critical_open_unconfirmed'


def test_hp1_survival_open_uses_the_critical_retry_deadline_after_egg_is_spent():
    # docich#7292: HP1で開いた救済Bは、卵を使い切った後でも致死帯にある。
    # 5.5秒の通常描画期限まで再送しないと、次の被弾でHP0へ終わる。
    mem = memory(hp=1, enemy_hp=71, egg_uses=0)
    screen = battle(mem)
    assert p.battle_step(screen, mem) == [p.pad('b')]
    mem['battle']['command_open_pending']['issued_at'] -= p.COMMAND_OPEN_CRITICAL_RETRY_SECONDS + 0.1
    assert p.battle_step(screen, mem) == [p.pad('b')]
    pending = mem['battle']['command_open_pending']
    assert pending['open_retries'] == 1
    assert pending['critical_open_retry_used'] is True
    retry = [r for r in mem.get('_records', [])
             if r.get('decision') == 'battle_command_open_retry'][-1]
    assert retry['observed_metric']['evidence'] == 'critical_open_unconfirmed'


def test_hp1_survival_open_retries_from_an_unknown_transition_frame():
    mem = memory(hp=1, enemy_hp=71, egg_uses=0)
    assert p.battle_step(battle(mem), mem) == [p.pad('b')]
    mem['battle']['command_open_pending']['issued_at'] -= p.COMMAND_OPEN_CRITICAL_RETRY_SECONDS + 0.1
    transition = Screen([], None, '', kind='unknown')
    assert p.command_open_pending_step(transition, mem) == [p.pad('b')]
    assert mem['battle']['command_open_pending']['open_retries'] == 1


def test_survival_open_above_the_loss_floor_keeps_the_full_draw_deadline():
    mem = memory(hp=5, enemy_hp=71, egg_uses=0)
    screen = battle(mem)
    assert p.battle_step(screen, mem) == [p.pad('b')]
    mem['battle']['command_open_pending']['issued_at'] -= p.COMMAND_OPEN_CRITICAL_RETRY_SECONDS + 0.1
    assert p.battle_step(screen, mem) == [{'type': 'wait', 'ms': 50}]
    assert 'open_retries' not in mem['battle']['command_open_pending']


def test_opening_menu_still_offers_cards_first_when_held():
    mem = memory(hp=13, egg_uses=0, planned_cards=['エンジェリン'])
    assert p.battle_step(battle(mem), mem) == [p.pad('b')]
    # docich#5998: a confirmed carried card opens proactively at battle start,
    # so the carried tactic owns the menu open instead of the bounded
    # survival inspection that only ran when no card path was due.
    cur = mem['battle']
    assert cur['card_flow']['card'] == 'エンジェリン'
    assert cur['tactics_done'] == [cur['card_flow']['tactic_id']]
    # The real menu still owns the choice: with a きりふだ row present the
    # card route checks cards before the egg, exactly as in a crisis.
    assert p.battle_menu_step(menu(('たまごをつかう', 'きりふだ', 'たいきゃく'), selected=0), mem) == [p.pad('down')]


def test_measured_empty_cards_do_not_open_the_resource_menu():
    mem = memory(hp=13, egg_uses=0, planned_cards=['エンジェリン'],
                 cards_empty_observed=True)
    actions = p.battle_step(battle(mem), mem)
    assert actions != [p.pad('b')]
    assert not mem['battle'].get('card_flow')
    assert 'battle_opening_resource_menu' not in decisions(mem)


def test_dying_egg_holder_suppresses_the_opening_card_flow():
    # ココット 24/24 vs 敵HP49・卵4個・開幕イッテツーン: 低HPの卵所持者が
    # 開幕切り札を消費している間に倒れないよう、卵優先の救済メニューを開く。
    mem = memory(hp=24, enemy_hp=49, planned_cards=['イッテツーン'], egg_uses=4)
    assert p.battle_step(battle(mem), mem) == [p.pad('b')]
    cur = mem['battle']
    assert not cur.get('card_flow')
    assert cur['command_open_pending']['owner'] == 'survival'
    # The speedrun fork already owns the same dying-egg menu through its
    # intentional egg-before-retreat divergence; both receipts prove that the
    # opening card flow did not win the first command menu.
    assert any(d in decisions(mem) for d in ('battle_egg_opening_preempt', 'battle_egg_before_retreat'))
    assert 'battle_survival' in decisions(mem)
    assert not any(r.get('decision') == 'battle_card' for r in mem.get('_records', []))


def test_no_opening_menu_once_the_enemy_shows_our_damage():
    mem = memory()
    mem['battle']['enemy_hp'] = 9  # start_enemy_hp stays 10: melee already landed
    actions = p.battle_step(battle(mem), mem)
    assert actions != [p.pad('b')]
    assert 'battle_opening_resource_menu' not in decisions(mem)
    assert mem['battle'].get('command_open_pending') is None


def test_no_opening_menu_once_we_take_a_hit():
    # ally_hp 59 != start_ally_hp 60: the enemy's first hit already landed.
    # アテナ 59/66 is above the 70%-of-max wear window, so the opening
    # inspection stays closed (a still-worn general keeps it — see the
    # carry-over wear tests).
    mem = memory(hp=60, ally='アテナ')
    mem['battle']['ally_hp'] = 59
    actions = p.battle_step(battle(mem), mem)
    assert 'battle_opening_resource_menu' not in decisions(mem)
    assert mem['battle'].get('command_open_pending') is None


def test_no_opening_menu_for_a_healthy_general():
    # 20/24 is above the 70%-of-max opening window, so melee proceeds at once.
    mem = memory(hp=20)
    actions = p.battle_step(battle(mem), mem)
    assert actions != [p.pad('b')]
    assert 'battle_opening_resource_menu' not in decisions(mem)
    assert mem['battle'].get('command_open_pending') is None


def test_opening_menu_attempts_are_bounded():
    mem = memory()
    mem['battle']['opening_resource_menu'] = {'opens': 2, 'exhausted': True}
    actions = p.battle_step(battle(mem), mem)
    assert actions != [p.pad('b')]
    assert 'battle_opening_resource_menu' not in decisions(mem)


def test_defense_battle_gets_the_same_opening_window():
    # 防衛戦も同じ窓を使う。敵に卵脅威がなく防衛キット読みも不要な戦闘では、
    # 開幕の低HP資源所持は救済メニューの開示対象になる。
    mem = memory()
    mem['battle']['side'] = 'defense'
    assert p.battle_step(battle(mem), mem) == [p.pad('b')]
    cur = mem['battle']
    assert cur['command_open_pending']['owner'] == 'survival'
    opening = [r for r in mem['_records'] if r.get('decision') == 'battle_opening_resource_menu']
    assert opening and opening[-1]['side'] == 'defense'


def test_worn_egg_holder_with_unread_ledger_gets_opening_menu():
    # アテナ 40/66 (<=70% of max, carry-over wear) vs ミント, egg_uses ledger
    # unread: the opening inspection opens the real menu instead of melee.
    mem = memory(hp=40, ally='アテナ', egg_uses=None)
    assert 'egg_uses' not in mem
    actions = p.battle_step(battle(mem), mem)
    assert actions == [p.pad('b')]
    assert 'battle_opening_resource_menu' in decisions(mem)


def test_worn_general_after_first_hit_still_gets_rescue_menu():
    # start 25 -> hp 21 on a 66-max general: below the 70% wear band the
    # rescue menu opens without waiting for GENERAL_CRITICAL_RETREAT_HP.
    mem = memory(hp=25, ally='アテナ', egg_uses=None)
    mem['battle']['ally_hp'] = 21
    actions = p.battle_step(battle(mem), mem)
    assert actions == [p.pad('b')]
    cur = mem['battle']
    assert cur['command_open_pending']['owner'] == 'survival'


def test_worn_general_at_half_max_gets_rescue_before_melee():
    # 25/66 is at/below half of max HP: the carry-over wear clause fires the
    # survival rescue even though start_ally_hp shows no further loss yet.
    mem = memory(hp=25, ally='アテナ', egg_uses=None)
    actions = p.battle_step(battle(mem), mem)
    assert actions == [p.pad('b')]
    assert mem['battle']['command_open_pending']['owner'] == 'survival'


def test_eggless_and_cardless_worn_general_does_not_open():
    # アテナ 25/66 worn, but the egg ledger confirms zero uses and no cards
    # are planned or confirmed: neither the opening inspection nor the wear
    # clause should open a menu.
    mem = memory(hp=25, ally='アテナ', egg_uses=0, enemy_hp=20)
    mem['battle']['own_egg_zero_observed'] = True
    actions = p.battle_step(battle(mem), mem)
    assert actions != [p.pad('b')]
    assert 'battle_opening_resource_menu' not in decisions(mem)


def test_event_duel_worn_general_still_skips_resource_menu():
    mem = memory(hp=25, ally='アテナ', egg_uses=None)
    mem['battle']['event_duel'] = True
    actions = p.battle_step(battle(mem), mem)
    assert actions != [p.pad('b')]
    assert 'battle_opening_resource_menu' not in decisions(mem)


def test_healthy_advantaged_general_stays_on_melee():
    # 50/66 is above the wear window and アテナ out-powers ミント: no rescue.
    mem = memory(hp=50, ally='アテナ', egg_uses=None, enemy_hp=20)
    actions = p.battle_step(battle(mem), mem)
    assert actions != [p.pad('b')]
    assert 'battle_opening_resource_menu' not in decisions(mem)


def test_opening_b_preempt_on_frame1_and_no_double_b_on_frame2():
    from docich.hanjuku.flows import battle as battle_flow

    mem = {'chapter': 9, 'tick': 100, 'egg_uses': {}, '_records': []}
    screen = battle({'battle': {'ally': 'デーメーテール', 'enemy': 'ゼウス',
                                'ally_hp': 20, 'enemy_hp': 85}})
    # Frame 1: battle record is still deferred (2-frame name gate), yet B fires.
    assert battle_flow.battle_step(screen, mem) == [p.pad('b')]
    assert 'battle' not in mem
    assert mem['battle_seen'] == ['ゼウス', 'デーメーテール']
    assert 'opening_menu_b_sent' in mem
    assert 'battle_opening_b_preempt' in decisions(mem)

    # Frame 2: battle_start opens the record and reuses the pre-sent B instead
    # of toggling the command menu closed with a second B.
    mem['tick'] = 101
    actions2 = battle_flow.battle_step(screen, mem)
    assert actions2 == []
    assert mem['battle']['ally'] == 'デーメーテール'
    assert mem['battle']['command_open_pending']['owner'] == 'survival'
    assert 'opening_menu_b_sent' not in mem
    assert 'opening_menu_b_issued_at' not in mem['battle']
    req = [r for r in mem['_records'] if r.get('decision') == 'battle_command_open_requested']
    assert len(req) == 1
    assert req[0]['observed_metric'].get('reused_opening_b') is True


def test_opening_b_preempt_reuses_b_for_card_flow():
    from docich.hanjuku.flows import battle as battle_flow
    from docich.hanjuku.judgment import battle as battle_judgment

    mem = {'chapter': 9, 'tick': 100, '_records': []}
    screen = battle({'battle': {'ally': 'デーメーテール', 'enemy': 'ゼウス',
                                'ally_hp': 20, 'enemy_hp': 85}})
    assert battle_flow.battle_step(screen, mem) == [p.pad('b')]
    pre_ts = mem['opening_menu_b_sent']['issued_at']

    # Simulate frame 2 passing opening_b_issued_at straight into _begin_card_flow.
    cur = {'ally': 'デーメーテール', 'enemy': 'ゼウス',
           'ally_hp': 20, 'enemy_hp': 85,
           'opening_menu_b_issued_at': pre_ts, 'opening_menu_b_tick': 101}
    mem['tick'] = 101
    flow = battle_judgment._begin_card_flow(mem, cur, {'card': 'イッテツーン', 'stage': 'menu'},
                                            source='chart_tactic')
    assert flow['opening_b_reused'] is True
    assert flow['menu_open_issued_at'] == pre_ts
    assert 'opening_menu_b_issued_at' not in cur


def test_opening_b_preempt_skips_duel_and_healthy_advantaged_openings():
    from docich.hanjuku.flows import battle as battle_flow

    duel_mem = {'chapter': 9, 'tick': 100, '_records': [],
                'duel_event': {'tick': 98, 'text': 'はたしあい'}}
    low_screen = battle({'battle': {'ally': 'どうし', 'enemy': 'ポセイドン',
                                    'ally_hp': 10, 'enemy_hp': 85}})
    assert battle_flow.battle_step(low_screen, duel_mem) == []
    assert 'opening_menu_b_sent' not in duel_mem

    healthy_mem = {'chapter': 9, 'tick': 100, '_records': []}
    strong_screen = battle({'battle': {'ally': 'アテナ', 'enemy': 'ミント',
                                       'ally_hp': 60, 'enemy_hp': 20}})
    assert battle_flow.battle_step(strong_screen, healthy_mem) == []
    assert 'opening_menu_b_sent' not in healthy_mem


def test_opening_b_preempt_is_not_reused_on_later_ticks():
    from docich.hanjuku.os_layer import commands

    cur = {'ally': 'アテナ', 'enemy': 'ミント', 'ally_hp': 20, 'enemy_hp': 85,
           'opening_menu_b_issued_at': 1.0, 'opening_menu_b_tick': 100}
    mem = {'tick': 101, '_records': []}
    # Stale tick: must send a fresh B instead of pretending frame 1's B is live.
    assert commands._human_menu_open(cur, 'survival', mem) == [p.pad('b')]
    assert 'opening_menu_b_issued_at' not in cur


def test_opening_b_preempt_fires_on_zero_misread_when_fallback_hp_is_critical():
    # docich#7522: ヘスティア beat マフィン at 5 HP and the エッジ successor
    # opening frame read ally_hp=0.  The raw zero failed the `ally_hp > 0`
    # guard, the preempt never fired, and she died in 22 seconds with every
    # card held.  The opening HP of a battle is never truly 0 (#5983), so the
    # last measured HP must stand in for the evaluation.
    from docich.hanjuku.flows import battle as battle_flow
    from docich.hanjuku.state.regions import world

    mem = {'chapter': 11, 'tick': 100, 'egg_uses': {}, '_records': []}
    world(mem)['general_hp'] = {'ヘスティア': {'hp': 5, 'max': 100, 'tick': 99}}
    screen = battle({'battle': {'ally': 'ヘスティア', 'enemy': 'エッジ',
                                'ally_hp': 0, 'enemy_hp': 99}})
    assert battle_flow.battle_step(screen, mem) == [p.pad('b')]
    assert 'opening_menu_b_sent' in mem
    rec = [r for r in mem['_records'] if r.get('decision') == 'battle_opening_b_preempt'][-1]
    assert rec['observed_metric']['ally_hp'] == 0
    assert rec['observed_metric']['ally_hp_evaluated'] == 5


def test_opening_b_preempt_stays_silent_on_zero_misread_with_healthy_fallback():
    from docich.hanjuku.flows import battle as battle_flow
    from docich.hanjuku.state.regions import world

    mem = {'chapter': 11, 'tick': 100, 'egg_uses': {}, '_records': []}
    world(mem)['general_hp'] = {'ヘスティア': {'hp': 80, 'max': 100, 'tick': 99}}
    screen = battle({'battle': {'ally': 'ヘスティア', 'enemy': 'エッジ',
                                'ally_hp': 0, 'enemy_hp': 99}})
    assert battle_flow.battle_step(screen, mem) == []
    assert 'opening_menu_b_sent' not in mem

    # No fallback measurement at all: the zero stays unread, no preempt.
    unknown_mem = {'chapter': 11, 'tick': 100, 'egg_uses': {}, '_records': []}
    assert battle_flow.battle_step(screen, unknown_mem) == []
    assert 'opening_menu_b_sent' not in unknown_mem


def test_battle_end_refreshes_general_hp_with_the_closing_measurement():
    # Without the refresh, general_hp only carries the HP a general *entered*
    # her last fight with, and the zero-read correction restores a stale
    # healthy value after a grind (docich#7522).
    from docich.hanjuku.flows import battle as battle_flow
    from docich.hanjuku.state.regions import world

    mem = {'chapter': 11, 'tick': 100, '_records': [],
           'battle': {'ally': 'ヘスティア', 'enemy': 'マフィン',
                      'ally_hp': 5, 'enemy_hp': 0, 'away': 1,
                      'side': 'attack', 'castle': 'ジャンセニア'}}
    world(mem)['general_hp'] = {'ヘスティア': {'hp': 80, 'max': 100, 'tick': 90}}
    battle_flow.battle_end(mem, 'battle')
    row = world(mem)['general_hp']['ヘスティア']
    assert row['hp'] == 5
    assert row['max'] == 100
    assert row['tick'] == 100


def test_battle_end_does_not_write_zero_hp_into_general_hp():
    from docich.hanjuku.flows import battle as battle_flow
    from docich.hanjuku.state.regions import world

    mem = {'chapter': 11, 'tick': 100, '_records': [],
           'battle': {'ally': 'ヘスティア', 'enemy': 'エッジ',
                      'ally_hp': 0, 'enemy_hp': 99, 'away': 1,
                      'side': 'attack', 'castle': 'ジャンセニア',
                      'ally_hp_positive_seen': True}}
    world(mem)['general_hp'] = {'ヘスティア': {'hp': 5, 'max': 100, 'tick': 90}}
    battle_flow.battle_end(mem, 'battle')
    assert world(mem)['general_hp']['ヘスティア']['hp'] == 5
