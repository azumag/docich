"""#3028: a castle's next defender opens a new battle for the same attacker.

g1075-1d5f65e9 2026-10-29 JST: ココット (24) beat フヌイヌム's リースリング at
18:12:58 and the second defender バーミセリ (89) came out. The bot's own
decision frames at 18:13:14 and 18:13:17 (g1075-attack-successor-1/2.png)
show バーミセリ 89 / ココット 0, but v309 opened no battle, judged the old
panel (24 vs 0), recorded captured:フヌイヌム, and treated the castle as ours
until the 18:16:39 Y map showed the enemy flag.
"""
from pathlib import Path

from docich import hanjuku_policy as policy
from docich.hanjuku.flows import post_month_status as post
from docich.hanjuku.os_layer.phase import classify
from docich.hanjuku.os_layer.pixels import read_png
from docich.hanjuku.os_layer.screen import parse
from docich.hanjuku.state.regions import flow as _flow
from docich.hanjuku_screen import Battle, Screen

ROOT = Path(__file__).resolve().parents[1]
FRAMES = [ROOT / 'tests' / 'fixtures' / 'hanjuku' / f'g1075-attack-successor-{n}.png'
          for n in (1, 2)]
CASTLE = 'フヌイヌム'


def memory():
    return {'chapter': 4, 'tick': 100, 'captured': ['アルマムーン'],
            'attack': {'general': 'ココット', 'side': 'attack', 'castle': CASTLE, 'step': None},
            'battle': {'enemy': 'リースリング', 'ally': 'ココット', 'enemy_hp': 0, 'ally_hp': 24,
                       'start_enemy_hp': 37, 'start_ally_hp': 24, 'castle': CASTLE,
                       'side': 'attack', 'step': None, 'cards_used': [], 'planned_cards': []}}


def screens():
    out = []
    for path in FRAMES:
        frame = read_png(path)
        out.append(parse(frame, phase=classify(frame)))
    return out


def decisions(mem, name):
    return [r for r in mem.get('_records', []) if r['decision'] == name]


def test_native_panels_read_as_the_next_defender():
    assert [(s.kind, s.battle.enemy, s.battle.enemy_hp, s.battle.ally, s.battle.ally_hp)
            for s in screens()] == [('battle', 'バーミセリ', 89, 'ココット', 0)] * 2


def test_the_next_defender_opens_a_battle_and_the_loss_is_not_a_capture():
    mem = memory()
    for screen in screens() * 2:
        policy.battle_step(screen, mem)
        mem['tick'] += 1
    [handoff] = decisions(mem, 'attack_defender_successor')
    assert handoff['previous_enemy'] == 'リースリング' and handoff['enemy'] == 'バーミセリ'
    assert (mem['battle']['enemy'], mem['battle']['side'], mem['battle']['castle']) == (
        'バーミセリ', 'attack', CASTLE)
    for _ in range(2):
        policy.battle_end(mem, 'map')
    results = [(r['outcome'], r['resulting_event']) for r in decisions(mem, 'battle_result')]
    assert results == [('win', f'attack_continues:{CASTLE}'), ('loss', 'loss')]
    assert CASTLE not in mem['captured']


def test_attack_successor_carries_egg_unavailability_into_the_loss_receipt():
    # docich#6757: ココットが前の守備将軍戦で「たまごをつかう」が使えないことを
    # 測定済みでも、次の守備将軍へ記録が切り替わると証拠が落ち、台帳の正数だけで
    # 卵残し敗北に見えていた。同じ攻撃側の連続戦では証拠を引き継ぐ。
    mem = memory()
    mem['battle'].update(egg_battle=True, egg_menu_unavailable_seen=True)
    for screen in screens() * 2:
        policy.battle_step(screen, mem)
        mem['tick'] += 1
    assert decisions(mem, 'attack_defender_successor')
    assert mem['battle'].get('egg_menu_unavailable_seen') is not True
    assert mem['battle']['predecessor_egg_evidence']['egg_menu_unavailable_seen'] is True
    for _ in range(2):
        policy.battle_end(mem, 'map')
    metric = decisions(mem, 'battle_result')[-1]['observed_metric']
    assert metric['egg_battle'] is True
    assert metric['egg_menu_unavailable_seen'] is True


def test_attack_successor_carries_an_already_selected_egg():
    mem = memory()
    mem['battle'].update(egg_selected=1, egg_summon_seen=True)
    for screen in screens() * 2:
        policy.battle_step(screen, mem)
        mem['tick'] += 1
    assert decisions(mem, 'attack_defender_successor')
    assert mem['battle'].get('egg_selected') in (None, 0)
    assert mem['battle']['predecessor_egg_evidence']['egg_selected'] == 1
    assert mem['battle']['predecessor_egg_evidence']['egg_summon_seen'] is True
    for _ in range(2):
        policy.battle_end(mem, 'map')
    metric = decisions(mem, 'battle_result')[-1]['observed_metric']
    assert metric['egg_selected'] == 1
    assert metric['egg_summon_seen'] is True


def test_attack_successor_carries_the_measured_empty_card_list():
    mem = memory()
    mem['battle']['cards_empty_observed'] = True
    for screen in screens() * 2:
        policy.battle_step(screen, mem)
        mem['tick'] += 1
    assert decisions(mem, 'attack_defender_successor')
    assert mem['battle']['cards_empty_observed'] is True
    assert 'attack_successor_cards_empty' not in mem
    mem['battle']['planned_cards'] = ['ノリウツール']
    for _ in range(2):
        policy.battle_end(mem, 'map')
    metric = decisions(mem, 'battle_result')[-1]['observed_metric']
    assert metric['cards_left_unused'] == []


def test_attack_defender_successor_keeps_monthly_status_waiting_for_the_live_battle():
    mem = memory()
    mem.update(month='11-2', gold=250, _records=[],
               month_sorties={'scope': [4, '11-2'], 'launches': 1})
    post.arm(mem)
    state = _flow(mem)['post_month_status']
    state.update(stage='status', names=['どうし'], top_confirmed=True)
    for screen in screens() * 2:
        policy.battle_step(screen, mem)
        mem['tick'] += 1
    assert decisions(mem, 'attack_defender_successor')
    assert mem['battle']['enemy'] == 'バーミセリ'
    assert state['stage'] == 'status'
    assert state['names'] == ['どうし']
    assert not decisions(mem, 'post_month_battle_resume')
    for _ in range(2):
        policy.battle_end(mem, 'map')
    assert decisions(mem, 'post_month_battle_resume')


def test_one_panel_of_a_new_name_is_not_enough():
    mem = memory()
    policy.battle_step(screens()[0], mem)
    for _ in range(2):
        policy.battle_end(mem, 'map')
    assert not decisions(mem, 'attack_defender_successor')
    assert CASTLE in mem['captured']


def test_a_beaten_defender_misread_at_zero_is_not_a_new_defender():
    mem = memory()
    blurred = Screen([], None, '', kind='battle', battle=Battle('リ一スリング', 0, 'ココット', 24))
    for _ in range(2):
        policy.battle_step(blurred, mem)
    assert not decisions(mem, 'attack_defender_successor')
    assert mem['battle']['enemy'] == 'リースリング'


def test_an_unresolved_new_name_still_continues_the_attack():
    # g1639 2026-12-15 11:40: the panel read ラ ターシュ as 'ラ'. A name off the
    # roster has no max HP to check, but the old fight's 0 and the new HP
    # above it already tell the two defenders apart. Requiring a roster name
    # handed the panel to the finished-record fallback, which booked a capture.
    mem = memory()
    panel = Screen([], None, '', kind='battle', battle=Battle('ラ', 69, 'ココット', 24))
    assert policy.battle_step(panel, mem) == []
    policy.battle_step(panel, mem)
    [handoff] = decisions(mem, 'attack_defender_successor')
    assert (handoff['previous_enemy'], handoff['enemy']) == ('リースリング', 'ラ')
    assert (mem['battle']['enemy'], mem['battle']['side'], mem['battle']['castle']) == (
        'ラ', 'attack', CASTLE)
    [result] = decisions(mem, 'battle_result')
    assert result['resulting_event'] == f'attack_continues:{CASTLE}'
    assert CASTLE not in mem['captured']


def test_a_known_name_above_its_max_hp_is_not_the_next_defender():
    mem = memory()
    panel = Screen([], None, '', kind='battle', battle=Battle('バーミセリ', 90, 'ココット', 24))
    for _ in range(2):
        policy.battle_step(panel, mem)
    assert not decisions(mem, 'attack_defender_successor')


def test_the_continuous_attack_marker_reaches_the_next_battle_context():
    mem = memory()
    for screen in screens() * 2:
        policy.battle_step(screen, mem)
        mem['tick'] += 1
    assert decisions(mem, 'attack_defender_successor')
    assert mem['battle']['continuous_attack'] is True


def test_chained_attacker_opens_resources_even_when_a_card_remains():
    # docich#6937: リディアはヘリオポリスの連続守備戦へ入り、残り札
    # ノリウツールがあるため通常の開戦劣勢ルールでは救済確認へ進まず、
    # ジン 89 に対して卵・札を残したまま 12 秒程度で倒れた。連戦では回復も
    # 救出の再調整も挟めないので、実メニューの確認だけは開幕で行う。
    cur = {'ally': 'リディア', 'enemy': 'ジン', 'ally_hp': 72, 'enemy_hp': 89,
           'start_ally_hp': 72, 'start_enemy_hp': 89, 'side': 'attack',
           'continuous_attack': True, 'castle': 'ヘリオポリス',
           'planned_cards': ['ノリウツール'], 'cards_used': [],
           'card_evidence_version': 1}
    ordinary = dict(cur)
    ordinary.pop('continuous_attack')
    assert policy._survival_needed(ordinary) is False
    assert policy._continuous_attack_resource_check(cur) is True
    assert policy._survival_needed(cur) is True
    mem = {'egg_uses': {'リディア': 1}, 'egg_spent': {}, 'step': 'A:continuous',
           'chapter': 12, 'sorties': {}, 'captured': []}
    assert policy._egg_before_retreat(mem, dict(cur, step='A:continuous')) is True
    assert policy._egg_before_retreat(mem, dict(ordinary, step='A:continuous')) is False


def test_continuous_attack_resource_check_stays_off_a_clear_melee_finish():
    cur = {'ally': 'リディア', 'enemy': 'ジン', 'ally_hp': 72, 'enemy_hp': 20,
           'start_ally_hp': 72, 'start_enemy_hp': 89, 'side': 'attack',
           'continuous_attack': True, 'castle': 'ヘリオポリス',
           'planned_cards': ['ノリウツール'], 'cards_used': [],
           'card_evidence_version': 1}
    assert policy._melee_balance(cur)['ally_melee_score'] > policy._melee_balance(cur)['enemy_melee_score']
    assert policy._continuous_attack_resource_check(cur) is False


def test_continuous_attack_resource_check_excludes_non_castle_and_proven_empty_cases():
    base = {'ally': 'リディア', 'enemy': 'ジン', 'ally_hp': 72, 'enemy_hp': 89,
            'start_ally_hp': 72, 'start_enemy_hp': 89, 'side': 'attack',
            'continuous_attack': True, 'castle': 'ヘリオポリス',
            'planned_cards': ['ノリウツール'], 'cards_used': [],
            'card_evidence_version': 1}
    for patch in ({'side': 'defense'}, {'event_duel': True}, {'egg_battle': True},
                  {'card_summon_observed': True}, {'enemy_summon_observed': True},
                  {'enemy': 'クーモン'}):
        assert policy._continuous_attack_resource_check(dict(base, **patch)) is False
    empty = dict(base, start_ally_hp=90, planned_cards=[], own_egg_zero_observed=True)
    assert policy._worn_resource_possible(empty) is False
    assert policy._survival_needed(empty) is False


def _run_attack_successor(mem):
    for screen in screens() * 2:
        policy.battle_step(screen, mem)
        mem['tick'] += 1
    assert decisions(mem, 'attack_defender_successor')


def test_world_map_own_flag_after_successor_is_correlated_as_capture_evidence():
    mem = memory()
    mem['world_map_flags'] = {CASTLE: 'enemy'}
    _run_attack_successor(mem)
    watch = dict(mem['attack_successor_capture_watch'])
    assert (watch['castle'], watch['ally'], watch['enemy'], watch['previous_enemy']) == (
        CASTLE, 'ココット', 'バーミセリ', 'リースリング')

    mem['tick'] += 4
    policy._apply_world_flags(mem, {CASTLE: 'own'})
    assert not decisions(mem, 'attack_successor_capture_evidence')
    assert CASTLE not in mem['captured']   # the first contradicting flag stays pending
    mem['tick'] += 1
    policy._apply_world_flags(mem, {CASTLE: 'own'})

    [evidence] = decisions(mem, 'attack_successor_capture_evidence')
    assert (evidence['castle'], evidence['ally'], evidence['enemy'], evidence['previous_enemy']) == (
        CASTLE, 'ココット', 'バーミセリ', 'リースリング')
    assert evidence['observed_metric'] == {
        'elapsed_ticks': mem['tick'] - watch['tick'],
        'capture_source': 'world_map',
        'successor_tick': watch['tick'],
        'capture_reading': 'own'}
    assert 'attack_successor_capture_watch' not in mem
    assert CASTLE in mem['captured']
    assert decisions(mem, 'castle_owned_observed')


def test_a_normally_booked_successor_capture_clears_the_watch():
    mem = memory()
    _run_attack_successor(mem)
    mem['battle'].update(enemy_hp=0, ally_hp=24)
    for _ in range(2):
        policy.battle_end(mem, 'map')
    assert CASTLE in mem['captured']
    assert 'attack_successor_capture_watch' not in mem
    assert not decisions(mem, 'attack_successor_capture_evidence')


def test_expired_or_foreign_capture_watch_is_not_correlated():
    mem = memory()
    mem['world_map_flags'] = {CASTLE: 'enemy'}
    _run_attack_successor(mem)
    mem['tick'] = mem['attack_successor_capture_watch']['tick'] + 241
    for _ in range(2):
        policy._apply_world_flags(mem, {CASTLE: 'own'})
    assert not decisions(mem, 'attack_successor_capture_evidence')
    assert 'attack_successor_capture_watch' not in mem
    assert CASTLE in mem['captured']

    mem = memory()
    _run_attack_successor(mem)
    watch = dict(mem['attack_successor_capture_watch'])
    policy._apply_world_flags(mem, {'ゴーメン': 'own'})
    assert not decisions(mem, 'attack_successor_capture_evidence')
    assert mem['attack_successor_capture_watch'] == watch
