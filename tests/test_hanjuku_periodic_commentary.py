"""Periodic Hanjuku commentary is corner-owned, grounded and non-repetitive."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from docich import hanjuku_narration, hanjuku_periodic as periodic
from docich import hanjuku_periodic_worker as worker
from docich.game_switch import atomic_write_json
from docich.hanjuku_reference import ALL_CARD_IDS



LONG_A = ('前線は攻めと守りが入れ替わる落ち着かない時間で、大きな攻勢は見送られ、'
          '判断は守り寄りに傾いています。'
          'おかざき城を失った直後でも、ボットは立て直しを優先し、兵士を99人補充して'
          '次の備えを整えています。'
          '守りを固めずに攻めへ出れば拠点を続けて失うと判断し、まず足場を固める道を選んだのでしょう、'
          'ここは無理をしない方針です。'
          '同志、次は前線の立て直しと補給の回復が焦点です。')

LONG_B = ('押し込まれ気味の展開が続き、おかざき城を失う痛手があり、'
          '前線の将軍は苦しい戦いを強いられました。'
          'それでもボットは攻勢を続けず、兵士を99人補充して守備の立て直しを優先し、'
          '無理な反撃は避けています。'
          '拠点を空にすれば反撃の機会まで失うと見て、耐えながら糸口を探る判断でしょう。'
          '次は守りの厚みが戻るかを見守ります、同志、ここはじっとこらえどころです。')

# Same grounding and style, but the focus castle is not named in the first two
# sentences.  The worker should fall back to the persona tier instead of
# dropping the line.
BURIED_FOCUS = ('前線は攻めと守りが入れ替わる時間で、大きな攻勢は見送られ、'
                   '判断は守り寄りに傾いています。'
                   'ボットは兵士を99人補充し、守りを固めて次の機会を待っています。'
                   '拠点を空にすれば反撃の機会まで失うと見て、耐えながら糸口を探る判断でしょう。'
                   '次は守りの厚みが戻るか、前線の立て直しが進むかを見守ります、'
                   '立て直しの速度も注目です。')


IDENTITY = {'game': 'hanjuku-hero', 'runtime_id': 'g7-abc123',
            'generation': 7, 'lease_id': 'lease-periodic'}
RUN = {**IDENTITY, 'playing': True, 'phase': 'field', 'terminal_reason': None,
       'terminal_candidate': False}


def _runtime(tmp_path):
    runtime = tmp_path / 'runtimes' / IDENTITY['runtime_id']
    runtime.mkdir(parents=True)
    return runtime


def _write(path, value):
    atomic_write_json(path, value)


def _game(**extra):
    settings = {'enabled': True, 'interval_s': 900, 'retry_s': 300,
                'generation_timeout_s': 15, 'max_attempts': 2, **extra}
    return SimpleNamespace(raw={'hanjuku': {'periodic_commentary': settings}})


def _bot(identity=IDENTITY, **policy):
    return {'decision_trace': dict(identity),
            'policy': {'chapter': 8, 'month': '14-2', 'chart_edition': 'steady',
                       'gold': 732, 'captured': ['ながはま'], 'lost': ['おかざき'],
                       'stats': {'wins': 670, 'losses': 145},
                       'tally': {'battles_started': 825},
                       'battle': {'ally': 'トレビス', 'enemy': 'ブラッキー',
                                  'ally_hp': 66, 'enemy_hp': 55,
                                  'castle': 'いちじょうだに'},
                       'goals': [{'kind': 'retake', 'target': 'おかざき'}],
                       **policy}}


def _decision(path, *records):
    with path.open('w', encoding='utf-8') as stream:
        for record in records:
            stream.write(json.dumps({'event': 'decision', **record},
                                    ensure_ascii=False) + '\n')


@pytest.fixture
def live(tmp_path):
    runtime = _runtime(tmp_path)
    _write(runtime / 'hanjuku_run.json', RUN)
    _write(runtime / 'hanjuku_progress.json',
           {**IDENTITY, 'schema': 1, 'cleared': 7, 'ambiguous': False,
            'frame_sha256': 'a' * 64})
    _write(runtime / 'hanjuku_bot.json', _bot())
    now = time.time()
    _decision(runtime / 'hanjuku_decisions.jsonl',
              {'decision': 'battle_result', 'outcome': 'win', 'ally': 'エピィ',
               'enemy': 'ミュスカデ', 'ally_hp': 57, 'enemy_hp': 0,
               'at': now - 500, 'step': 1},
              {'decision': 'soldier_refill_receipt', 'resulting_event': 'paid',
               'observed_metric': {'qty': 99, 'soldiers_after': 99},
               'at': now - 300, 'step': 2},
              {'decision': 'castle_lost_observed', 'castle': 'おかざき',
               'at': now - 200, 'step': 3},
              {'decision': 'action_plan', 'at': now - 50})
    return SimpleNamespace(runtime=runtime, root=tmp_path, now=now, game=_game())


def _state(live):
    state = periodic._state(live.runtime, IDENTITY)
    state['run_started_at'] = live.now - 900
    return state


def test_config_is_opt_in_and_bounded():
    assert periodic.settings({})['enabled'] is False
    # owner 2026-11-29: 実況は15分ではなく30分ごと。
    assert periodic.settings({'enabled': True})['interval_s'] == 1800.0
    with pytest.raises(ValueError):
        periodic.settings({'enabled': 'yes'})
    with pytest.raises(ValueError):
        periodic.settings({'interval_s': 60})
    with pytest.raises(ValueError):
        periodic.settings({'max_attempts': True})
    assert periodic.settings({'agents': 'opencode-go:deepseek-v4.1-flash'})['agents'] == \
        'opencode-go:deepseek-v4.1-flash'
    with pytest.raises(ValueError):
        periodic.settings({'agents': 'model; rm -rf /'})
    assert periodic.settings({})['persona'] == periodic.DEFAULT_PERSONA
    with pytest.raises(ValueError):
        periodic.settings({'persona': 'bad\x00persona'})


def test_scene_generate_helper_honors_the_periodic_agent_override():
    helper = (ROOT / 'scripts/hanjuku_scene_generate.sh').read_text(encoding='utf-8')
    assert 'HANJUKU_PERIODIC_AGENTS' in helper
    assert 'scene_agents="$HANJUKU_PERIODIC_AGENTS"' in helper


def test_live_game_config_is_read_from_the_game_file(tmp_path):
    path = tmp_path / 'hanjuku-hero.toml'
    path.write_text('[hanjuku.periodic_commentary]\n'
                    'enabled = true\ninterval_s = 600\n', encoding='utf-8')
    game = SimpleNamespace(raw={'hanjuku': {'periodic_commentary': {'enabled': False}}})
    assert periodic.config(game)['enabled'] is False
    assert periodic.config(game, path) == {
        'enabled': True, 'interval_s': 600.0, 'retry_s': 300.0,
        'generation_timeout_s': 90.0, 'max_attempts': 2, 'agents': '',
        'persona': periodic.DEFAULT_PERSONA}


def test_current_falls_back_to_observed_country_counts_without_shop():
    policy = {'chapter': 8, 'month': '14-2',
              'country_soldier_count': {'count': 12, 'scope': [8, '14-2']},
              'country_general_count': {'count': 3, 'scope': [8, '14-2']}}
    current = periodic._current(policy)
    assert current['economy']['soldiers'] == 12
    assert current['economy']['generals'] == 3


def test_event_fact_reads_battle_hp_from_the_observed_metric():
    fact = periodic._event_fact({
        'decision': 'battle_result', 'outcome': 'win', 'ally': 'エピィ',
        'enemy': 'ミュスカデ',
        'observed_metric': {'ally_hp': 57, 'enemy_hp': 0}})
    assert fact == {'kind': 'battle_result', 'outcome': 'win', 'ally': 'エピィ',
                    'enemy': 'ミュスカデ', 'ally_hp': 57, 'enemy_hp': 0}
    assert periodic._event_fact({
        'decision': 'order_start', 'general': 'コリアンダー', 'target': 'ながはま',
        'roster_probe': True}) is None


def test_focus_fact_recognizes_strategic_decisions():
    card = periodic._focus_fact({
        'decision': 'battle_card', 'card': 'クースカン', 'enemy': 'ミュスカデ',
        'observed_metric': {'card_damage_gate': {
            'allowed': True, 'role': 'egg_drop_candidate_not_a_kill',
            'target_kind': 'general', 'lethal': False}}})
    assert card['category'] == 'card' and card['feature'] == '切り札の使用判断'
    assert card['allowed'] is True and card['role'] == 'egg_drop_candidate_not_a_kill'
    assert '撃破の実績ではない' in card['meaning']
    order = periodic._focus_fact({
        'decision': 'order_start', 'general': 'コリアンダー', 'source': 'あるまむーん',
        'target': 'ながはま', 'cards': ['フットバース']})
    assert order['category'] == 'sortie' and order['target'] == 'ながはま'
    assert periodic._focus_fact({
        'decision': 'order_start', 'general': 'コリアンダー', 'target': 'ながはま',
        'roster_probe': True}) is None
    defense = periodic._focus_fact({
        'decision': 'castle_lost_observed', 'castle': 'おかざき',
        'observed_metric': {'enemy': 'ブレッツェル', 'cause': 'defense_loss',
                            'garrison': ['ブラマンジェ']}})
    assert defense['category'] == 'defense' and defense['enemy'] == 'ブレッツェル'
    chart = periodic._focus_fact({
        'decision': 'chart_adjust_applied',
        'order_digest': [{'general': 'ポワソン', 'target': 'しまばら'}]})
    assert chart['category'] == 'chart' and chart['orders'] == [['ポワソン', 'しまばら']]
    economy = periodic._focus_fact({
        'decision': 'month_plan', 'month': '14-2', 'gold': 732,
        'plan': {'cards': [['クースカン', 2]], 'soldiers': 99}})
    assert economy['category'] == 'economy' and economy['gold'] == 732
    assert economy['cards'] == ['クースカン']


def test_focus_rotation_prefers_the_least_recent_category():
    candidates = [(1.0, {'category': 'defense', 'feature': '城の防衛'}),
                  (2.0, {'category': 'economy', 'feature': '兵士補充'}),
                  (3.0, {'category': 'card', 'feature': '切り札の使用判断'})]
    assert periodic._choose_focus(candidates, [])['category'] == 'card'
    assert periodic._choose_focus(candidates, ['card', 'economy'])['category'] == 'defense'
    assert periodic._choose_focus(candidates, ['card'])['category'] == 'economy'
    assert periodic._choose_focus([], ['card']) is None


def test_situation_is_whitelisted_and_counts_the_window(live):
    value = periodic.situation(live.runtime, RUN, _state(live), live.now)
    assert value['progress'] == {'cleared': 7, 'chapter': 8, 'year': 14,
                                 'month': 2, 'edition': 'steady'}
    assert value['window']['wins'] == 1 and value['window']['losses'] == 0
    assert value['window']['castle_losses'] == 1
    assert {event['kind'] for event in value['events']} == {
        'battle_result', 'castle_lost_observed', 'soldier_refill_receipt'}
    # The focus is the castle loss, and the current strategic context stays visible.
    assert value['current']['battle']['ally'] == 'トレビス'
    assert value['current']['order']['target'] == 'おかざき'
    assert value['current']['economy']['gold'] == 732
    assert 'totals' not in value['current']
    assert value['focus']['category'] == 'defense'
    assert value['focus']['castle'] == 'おかざき'
    text = json.dumps(value, ensure_ascii=False)
    for forbidden in ('decision_id', 'runtime_id', 'lease_id', 'reason',
                      'battle_card', 'action_plan', 'snapshot'):
        assert forbidden not in text


def _complete_card_stock(**counts):
    stock = {name: 0 for name in ALL_CARD_IDS}
    stock.update(counts)
    return stock


def test_situation_keeps_macro_for_a_battle_focus(live):
    stock = _complete_card_stock(ファバード=20, エンジェリン=5)
    _write(live.runtime / 'hanjuku_bot.json', _bot(
        country_general_count={'count': 4, 'scope': [8, '14-2']},
        card_stock=stock))
    now = live.now
    _decision(live.runtime / 'hanjuku_decisions.jsonl',
              {'decision': 'battle_result', 'outcome': 'win', 'ally': 'エピィ',
               'enemy': 'ミュスカデ', 'ally_hp': 57, 'enemy_hp': 0,
               'at': now - 500, 'step': 1},
              {'decision': 'battle_survival', 'ally': 'トレビス', 'enemy': 'ブラッキー',
               'at': now - 40, 'step': 2})
    value = periodic.situation(live.runtime, RUN, _state(live), now)
    assert value['focus']['category'] == 'battle'
    macro = value['macro']
    assert macro['owned_castles'] == 2
    assert macro['total_castles'] == 11
    assert macro['captures'] == 0 and macro['castle_losses'] == 0
    assert macro['castle_trend'] == 'stalled'
    assert macro['gold'] == 732
    assert macro['generals'] == 4
    assert macro['cards_total'] == 25
    assert macro['major_cards'] == ['ファバード', 'エンジェリン']
    assert value['macro_angles']


def test_macro_collects_window_story_castles_hotspot_top_general_and_hero(live):
    now = live.now
    policy = _bot(world={'garrison': {'ながはま': ['どうし', 'エピィ']}})
    _write(live.runtime / 'hanjuku_bot.json', policy)
    _decision(live.runtime / 'hanjuku_decisions.jsonl',
              {'decision': 'castle_owned_observed', 'castle': 'ながはま',
               'at': now - 800, 'step': 1},
              {'decision': 'castle_owned_observed', 'castle': 'しまばら',
               'at': now - 700, 'step': 2},
              {'decision': 'castle_lost_observed', 'castle': 'おかざき',
               'at': now - 600, 'step': 3},
              {'decision': 'battle_result', 'outcome': 'win', 'ally': 'エピィ',
               'enemy': 'ミュスカデ', 'castle': 'ながはま',
               'at': now - 500, 'step': 4},
              {'decision': 'battle_result', 'outcome': 'win', 'ally': 'エピィ',
               'enemy': 'ブラッキー', 'castle': 'ながはま',
               'at': now - 400, 'step': 5},
              {'decision': 'battle_result', 'outcome': 'loss', 'ally': 'エピィ',
               'enemy': 'ヘーゼル', 'castle': 'ながはま',
               'at': now - 300, 'step': 6},
              {'decision': 'battle_result', 'outcome': 'win', 'ally': 'ココット',
               'enemy': 'プラリネ', 'castle': 'しまばら',
               'at': now - 200, 'step': 7})
    value = periodic.situation(live.runtime, RUN, _state(live), now)
    macro = value['macro']
    assert macro['chapter'] == 8 and macro['month'] == '14-2'
    assert macro['remaining_enemy_castles'] == 9
    assert macro['captured_castles'] == ['ながはま', 'しまばら']
    assert macro['lost_castles'] == ['おかざき']
    assert macro['hotspot_castle'] == 'ながはま'
    assert macro['hotspot_battles'] == 3
    assert macro['top_general'] == 'エピィ'
    assert macro['top_general_wins'] == 2
    assert macro['hero_castle'] == 'ながはま'


def test_macro_uses_valid_hero_post_but_rejects_unknown_or_superseded_location():
    base = {'chapter': 8, 'month': '14-2', 'tick': 10,
            'captured': ['ながはま'],
            'hero_post': {'castle': 'ながはま', 'tick': 10}}
    macro = periodic._macro(base, {'minutes': 30}, {'last_macro': {}})
    assert macro['hero_castle'] == 'ながはま'

    unknown = {'chapter': 8, 'month': '14-2', 'tick': 10,
               'captured': ['ながはま'],
               'hero_post': {'castle': 'ながはま', 'tick': 10},
               'world': {'general_location_unknown': ['どうし']}}
    assert 'hero_castle' not in periodic._macro(unknown, {'minutes': 30}, {'last_macro': {}})

    superseded = {'chapter': 8, 'month': '14-2', 'tick': 10,
                  'captured': ['ながはま'],
                  'hero_post': {'castle': 'ながはま', 'tick': 10},
                  'world': {'garrison': {'ながはま': ['エピィ']}},
                  'garrison_tick': {'ながはま': 10}}
    assert 'hero_castle' not in periodic._macro(superseded, {'minutes': 30}, {'last_macro': {}})

    unowned = {'chapter': 8, 'month': '14-2', 'tick': 10,
               'hero_post': {'castle': 'ながはま', 'tick': 10}}
    assert 'hero_castle' not in periodic._macro(unowned, {'minutes': 30}, {'last_macro': {}})

    stale = {'chapter': 8, 'month': '14-2', 'tick': 8000,
             'captured': ['ながはま'],
             'hero_post': {'castle': 'ながはま', 'tick': 10}}
    assert 'hero_castle' not in periodic._macro(stale, {'minutes': 30}, {'last_macro': {}})

    en_route = {'chapter': 8, 'month': '14-2', 'tick': 20,
                'captured': ['ながはま'],
                'hero_post': {'castle': 'ながはま', 'tick': 10},
                'world': {'sorties': {'s1': {'general': 'どうし', 'status': 'en_route',
                                             'tick': 15}}}}
    assert 'hero_castle' not in periodic._macro(en_route, {'minutes': 30}, {'last_macro': {}})


def test_macro_includes_active_boss_staging_phase():
    policy = {'chapter': 12, 'month': '1-1',
              'boss_staging': {'chapter': 12, 'phase': 'gathering'}}
    macro = periodic._macro(policy, {'minutes': 30}, {'last_macro': {}})
    assert macro['boss_staging'] == 'gathering'
    assert macro['boss_staging_castle'] == 'ヘリオポリス'
    policy['boss_staging']['phase'] = 'idle'
    assert 'boss_staging' not in periodic._macro(policy, {'minutes': 30}, {'last_macro': {}})


@pytest.mark.parametrize('enemy,castle', [
    ('ノブナーガ', 'ボス'),
    ('ハードロボ', 'ハードホール'),
])
def test_focus_uses_a_boss_battle_result_as_a_turning_point(tmp_path, enemy, castle):
    runtime = _runtime(tmp_path)
    _decision(runtime / 'hanjuku_decisions.jsonl',
              {'decision': 'buy', 'card': 'イッテツーン', 'qty': 1, 'price': 1,
               'at': 100, 'step': 1},
              {'decision': 'battle_result', 'outcome': 'win', 'ally': 'エピィ',
               'enemy': enemy, 'castle': castle, 'side': 'attack',
               'at': 200, 'step': 2})
    found = periodic._focus_candidates(runtime, 0, 300)
    focus = periodic._choose_focus(found, [])
    assert focus['category'] == 'battle'
    assert focus['feature'] == 'ボス戦'
    assert focus['outcome']['outcome'] == 'win'
    assert focus['not_result'] is False


def test_focus_prioritizes_castle_turning_point_over_minor_economy():
    found = [(1.0, {'category': 'economy', 'feature': '切り札の購入',
                    'not_result': False,
                    'outcome': {'kind': 'battle_result', 'outcome': 'win'}}),
             (2.0, {'category': 'sortie', 'feature': '城の占領',
                    'castle': 'ながはま', 'not_result': False})]
    assert periodic._choose_focus(found, [])['feature'] == '城の占領'


def test_valid_text_grounds_macro_story_names_and_numbers(live):
    now = live.now
    policy = _bot(world={'garrison': {'ながはま': ['どうし', 'エピィ']}})
    _write(live.runtime / 'hanjuku_bot.json', policy)
    _decision(live.runtime / 'hanjuku_decisions.jsonl',
              {'decision': 'castle_owned_observed', 'castle': 'ながはま',
               'at': now - 800, 'step': 1},
              {'decision': 'castle_owned_observed', 'castle': 'しまばら',
               'at': now - 700, 'step': 2},
              {'decision': 'castle_lost_observed', 'castle': 'おかざき',
               'at': now - 600, 'step': 3},
              {'decision': 'battle_result', 'outcome': 'win', 'ally': 'エピィ',
               'enemy': 'ミュスカデ', 'castle': 'ながはま',
               'at': now - 500, 'step': 4},
              {'decision': 'battle_result', 'outcome': 'win', 'ally': 'エピィ',
               'enemy': 'ブラッキー', 'castle': 'ながはま',
               'at': now - 400, 'step': 5},
              {'decision': 'battle_result', 'outcome': 'loss', 'ally': 'エピィ',
               'enemy': 'ヘーゼル', 'castle': 'ながはま',
               'at': now - 300, 'step': 6},
              {'decision': 'battle_result', 'outcome': 'win', 'ally': 'ココット',
               'enemy': 'プラリネ', 'castle': 'しまばら',
               'at': now - 200, 'step': 7})
    facts = periodic.flatten(periodic.situation(live.runtime, RUN, _state(live), now))
    assert periodic.valid_text(
        'ながはま城としまばら城を確保し、おかざき城を失いました。'
        'エピィ将軍は2勝、ながはま城では3戦、残り9城です。'
        'どうしはながはま城にいます。', facts) is True
    assert periodic.valid_text('しらかわ城を確保し、残り8城です。', facts) is False
    assert periodic.valid_text('エピィ将軍は4勝、ながはま城では5戦です。', facts) is False
    assert periodic.valid_text('この期間は8勝でした。', facts) is False


def test_macro_deltas_and_first_delivery_without_a_previous_snapshot():
    stock = _complete_card_stock(ファバード=20, エンジェリン=5)
    policy = {'chapter': 8, 'month': '14-2', 'gold': 800, 'captured': ['ながはま'],
              'country_general_count': {'count': 4, 'scope': [8, '14-2']},
              'card_stock': stock}
    window = {'minutes': 30, 'battles': 1, 'orders': 0, 'captures': 2, 'castle_losses': 1}
    state = {'last_macro': {'owned_castles': 1, 'total_castles': 11, 'gold': 700,
                            'generals': 5, 'cards_total': 20, 'cards_kinds': 1}}
    macro = periodic._macro(policy, window, state)
    assert macro['castle_window_delta'] == 1 and macro['castle_trend'] == 'gained'
    assert macro['owned_castles_delta'] == 1 and macro['owned_castles_trend'] == 'up'
    assert macro['gold_delta'] == 100 and macro['gold_trend'] == 'up'
    assert macro['generals_delta'] == -1 and macro['generals_trend'] == 'down'
    assert macro['cards_delta'] == 5 and macro['cards_trend'] == 'up'

    first = periodic._macro(policy, window, {'last_macro': {}})
    for key in ('owned_castles_delta', 'gold_delta', 'generals_delta', 'cards_delta'):
        assert key not in first

    partial = periodic._macro({**policy, 'card_stock': {'ファバード': 2}}, window, {'last_macro': {}})
    assert 'cards_total' not in partial and 'cards_kinds' not in partial
    assert partial['major_cards'] == ['ファバード']
    assert partial['major_card_counts'] == {'ファバード': 2}


def test_macro_angle_rotation_avoids_repeating_the_last_axis():
    macro = {'castle_trend': 'lost', 'castle_window_delta': -1,
             'owned_castles': 2, 'total_castles': 11,
             'gold': 800, 'gold_delta': 100,
             'generals': 4, 'generals_delta': 1,
             'cards_total': 25, 'cards_delta': 5}
    assert periodic._macro_angles(macro, [])[0] == 'castles'
    rotated = periodic._macro_angles(macro, [{'at': 1.0, 'angles': ['castles']}])
    assert rotated[0] != 'castles'
    assert len(rotated) <= 2


def test_valid_text_grounds_macro_numbers_and_rejects_invented_or_period_counts():
    facts = [{'kind': 'macro', 'total_castles': 11, 'owned_castles': 5,
              'cards_total': 30, 'cards_kinds': 4, 'generals': 4,
              'gold': 732, 'gold_delta': 100, 'generals_delta': 1,
              'cards_delta': 3, 'owned_castles_delta': 1,
              'major_cards': ['ファバード'], 'major_card_counts': {'ファバード': 2}}]
    assert periodic.valid_text(
        '全11城中5城を占領し、切り札は30枚、将軍は4人です。'
        '所持金は100ゴールド増えました。', facts) is True
    assert periodic.valid_text(
        '占領城は5城で、ファバード札は2枚あります。', facts) is True
    assert periodic.valid_text('11城中5城を保持しています。', facts) is True
    assert periodic.valid_text(
        '全12城中5城を占領し、切り札は31枚あります。', facts) is False
    assert periodic.valid_text(
        'この30分、全11城中5城を占領しています。', facts) is False
    assert periodic.valid_text('所持金は増え、将軍も増えました。', facts) is True
    assert periodic.valid_text('所持金は減りました。', facts) is False
    assert periodic.valid_text('切り札は3枚減りました。', facts) is False
    assert periodic.valid_text('城は停滞しています。', facts) is False


def test_apply_success_persists_the_macro_snapshot_and_angle_history(live):
    state = periodic._state(live.runtime, IDENTITY)
    result = {'status': 'enqueued', 'text': 'x' * periodic.MIN_TEXT,
              'at': live.now, 'seq': 1,
              'macro': {'owned_castles': 2, 'total_castles': 11, 'gold': 732,
                        'generals': 4, 'cards_total': 25, 'cards_kinds': 2},
              'macro_angles': ['gold', 'castles', 'bogus']}
    periodic._apply(live.runtime, state, result, periodic.config(live.game), live.now)
    assert state['last_macro'] == {'owned_castles': 2, 'total_castles': 11, 'gold': 732,
                                   'generals': 4, 'cards_total': 25, 'cards_kinds': 2}
    assert state['macro_history'] == [{'at': live.now, 'angles': ['gold', 'castles']}]


def test_prompt_contains_situation_and_avoid_list(live):
    value = periodic.situation(live.runtime, RUN, _state(live), live.now)
    prompt = periodic.build_prompt(value, ['前回の実況です。'], ['直前の候補です。'])
    assert '直近の実況' in prompt
    assert '前回の実況です。' in prompt and '直前の候補です。' in prompt
    assert '同じ書き出し' in prompt
    assert '3〜4文' in prompt and '180〜280' in prompt
    assert 'story.headline' in prompt and 'story.plan' in prompt
    assert '意図を作らない' in prompt
    assert 'focus' in prompt and 'current.order' in prompt
    assert '乾いた' in prompt and '同志' in prompt and '五カ年計画' in prompt
    assert '例1（城の奪い合い）' in prompt
    assert '例2（ボスへの挑戦）' in prompt
    assert '一般的なカタカナ語' in prompt
    assert '「〜であります」「〜でありました」「〜でありましょう」' in prompt
    assert '史実' not in prompt and 'ソ連史' not in prompt
    assert value['focus']['feature'] in prompt
    assert 'macro_angles' in prompt and '全項目ではなくこの1〜2点' in prompt
    assert '"story_facts"' not in prompt
    assert periodic.DEFAULT_PERSONA in prompt
    assert '"texts"' in prompt


def test_prompt_few_shot_examples_are_compact_and_four_sentences(live):
    value = periodic.situation(live.runtime, RUN, _state(live), live.now)
    lines = periodic.build_prompt(value).splitlines()
    for label in ('例1（城の奪い合い）:', '例2（ボスへの挑戦）:'):
        example = lines[lines.index(label) + 1]
        assert periodic.MIN_TEXT <= len(example) <= 240
        assert example.count('。') == 4
        assert periodic.style_ok(example) and periodic.persona_ok(example)
    assert '同志' in lines[lines.index('例1（城の奪い合い）:') + 1]
    assert '五カ年計画' in lines[lines.index('例2（ボスへの挑戦）:') + 1]


def test_purchase_noun_does_not_require_a_completed_receipt(live):
    facts = _facts(live)
    assert periodic.valid_text('月次の購入と補充の判断でした。', facts) is True
    assert periodic.valid_text('クースカンを購入しました。', facts) is False


def test_style_rejects_report_formula():
    report = ('評価したいのは粘りです。課題は守備です。見どころは次です。'
              '楽しみにしています。')
    assert periodic.style_ok(report) is False
    hedging = ('切り分けられません。急いで結びつけない慎重さが必要です。'
               '宿題です。次の観測で答え合わせをしましょう。')
    assert periodic.style_ok(hedging) is False
    purple = ('長い戦いの中で現場は静かに区切りをつけ、深い余韻が穏やかに長く残った。'
              '帳面は落ち着き、土台と足元を整えて時を待つ。')
    assert periodic.style_ok(purple) is False
    # A single readable sentence up to 120 characters is allowed; the total
    # length cap is enforced separately.
    assert periodic.style_ok('あ' * 81 + '。') is True
    assert periodic.style_ok('あ' * 121 + '。') is False
    assert periodic.style_ok(LONG_A) is True


def test_military_polite_is_rejected_without_false_positives():
    assert '「〜であります」という言い回しは使わない' in periodic.DEFAULT_PERSONA
    for text in ('前線は守り寄りであります。',
                 '前線は守り寄りでありました。',
                 '前線は守り寄りでありますな。'):
        assert periodic.style_ok(text) is False
        assert periodic.valid_text(text, []) is False
    for text in ('前線は厳しい状態ではありません。',
                 '補給の余裕があります。',
                 '反撃の余力もあります。'):
        assert periodic.style_ok(text) is True
        assert periodic.valid_text(text, []) is True


def test_focus_prefers_a_confirmed_outcome_over_a_plan():
    found = [(3.0, {'category': 'card', 'not_result': True,
                    'outcome': {'kind': 'battle_result', 'outcome': 'win'}}),
             (2.0, {'category': 'battle', 'not_result': False,
                    'outcome': {'kind': 'battle_result', 'outcome': 'win'}})]
    assert periodic._choose_focus(found, [])['category'] == 'battle'


def test_unattributed_card_does_not_take_another_battles_result(tmp_path):
    runtime = tmp_path / 'runtimes' / IDENTITY['runtime_id']
    runtime.mkdir(parents=True)
    _decision(runtime / 'hanjuku_decisions.jsonl',
              {'decision': 'battle_card', 'card': 'イッテツーン',
               'enemy': 'プラリネ', 'at': 100, 'step': 1},
              {'decision': 'battle_result', 'outcome': 'win', 'ally': 'グリッシーニ',
               'enemy': 'プラリネ', 'at': 200, 'step': 2})
    found = periodic._focus_candidates(runtime, 0, 300)
    card = next(fact for _at, fact in found if fact['category'] == 'card')
    assert 'outcome' not in card


def test_recent_events_keeps_six_and_prioritizes_castles_and_month_plan(tmp_path):
    runtime = _runtime(tmp_path)
    now = time.time()
    rows = []
    for index, card in enumerate(('イッテツーン', 'クースカン', 'ゼンマイン'), 1):
        rows.append({'decision': 'buy', 'card': card, 'qty': 1, 'price': 10,
                     'at': now - 900 + index, 'step': index})
    rows.extend([
        {'decision': 'battle_result', 'outcome': 'win', 'ally': 'エピィ',
         'enemy': 'ミュスカデ', 'at': now - 800, 'step': 4},
        {'decision': 'battle_result', 'outcome': 'win', 'ally': 'ココット',
         'enemy': 'ブラッキー', 'at': now - 700, 'step': 5},
        {'decision': 'castle_owned_observed', 'castle': 'ながはま',
         'at': now - 600, 'step': 6},
        {'decision': 'castle_owned_observed', 'castle': 'しまばら',
         'at': now - 550, 'step': 7},
        {'decision': 'castle_lost_observed', 'castle': 'おかざき',
         'at': now - 525, 'step': 8},
        {'decision': 'month_plan', 'month': '14-2',
         'at': now - 500, 'step': 9},
    ])
    _decision(runtime / 'hanjuku_decisions.jsonl', *rows)
    events = periodic._recent_events(runtime, now - 1000, now)
    assert periodic.MAX_EVENTS == 6
    assert len(events) == 6
    kinds = [event['kind'] for event in events]
    assert 'castle_owned_observed' in kinds and 'month_plan' in kinds
    assert 'castle_lost_observed' in kinds
    assert 'buy' not in kinds


def test_recent_events_prefers_costlier_purchases_within_the_buy_cap(tmp_path):
    runtime = _runtime(tmp_path)
    now = time.time()
    _decision(runtime / 'hanjuku_decisions.jsonl',
              {'decision': 'buy', 'card': 'イッテツーン', 'qty': 1, 'price': 1,
               'at': now - 300, 'step': 1},
              {'decision': 'buy', 'card': 'ゼンマイン', 'qty': 3, 'price': 32,
               'at': now - 200, 'step': 2},
              {'decision': 'buy', 'card': 'ダンスライン', 'qty': 1, 'price': 5,
               'at': now - 100, 'step': 3})
    events = periodic._recent_events(runtime, now - 400, now)
    assert [event['card'] for event in events] == ['ゼンマイン', 'ダンスライン']


def test_focus_candidates_attach_a_later_battle_outcome(tmp_path):
    runtime = tmp_path / 'runtimes' / IDENTITY['runtime_id']
    runtime.mkdir(parents=True)
    _decision(runtime / 'hanjuku_decisions.jsonl',
              {'decision': 'order_start', 'general': 'コリアンダー',
               'source': 'あるまむーん', 'target': 'ながはま',
               'cards': ['フットバース'], 'at': 100, 'step': 1},
              {'decision': 'battle_result', 'outcome': 'win', 'ally': 'コリアンダー',
               'enemy': 'ヘーゼル', 'at': 200, 'step': 2})
    found = periodic._focus_candidates(runtime, 0, 300)
    order = next(fact for _at, fact in found if fact['category'] == 'sortie')
    assert order['outcome']['kind'] == 'battle_result'
    assert order['outcome']['outcome'] == 'win'
    assert order['not_result'] is False


def test_castle_capture_focus_does_not_take_an_unrelated_battle_result(tmp_path):
    runtime = _runtime(tmp_path)
    _decision(runtime / 'hanjuku_decisions.jsonl',
              {'decision': 'castle_owned_observed', 'castle': 'ながはま',
               'at': 100, 'step': 1},
              {'decision': 'battle_result', 'outcome': 'win', 'ally': 'エピィ',
               'enemy': 'ヘーゼル', 'castle': 'しまばら', 'side': 'attack',
               'at': 200, 'step': 2})
    found = periodic._focus_candidates(runtime, 0, 300)
    capture = next(fact for _at, fact in found if fact['feature'] == '城の占領')
    assert 'outcome' not in capture
    assert capture['not_result'] is False


def test_focus_candidates_attach_a_defense_result_by_castle(tmp_path):
    runtime = _runtime(tmp_path)
    _decision(runtime / 'hanjuku_decisions.jsonl',
              {'decision': 'defense_observed', 'castle': 'おかざき',
               'at': 100, 'step': 1},
              {'decision': 'battle_result', 'outcome': 'win', 'ally': 'エピィ',
               'enemy': 'ヘーゼル', 'castle': 'おかざき', 'side': 'defense',
               'at': 200, 'step': 2})
    found = periodic._focus_candidates(runtime, 0, 300)
    defense = next(fact for _at, fact in found if fact['category'] == 'defense')
    assert defense['outcome']['outcome'] == 'win'
    assert defense['outcome']['side'] == 'defense'
    assert defense['not_result'] is False


def test_narrative_requires_sentences_but_not_a_keyword_arc():
    # The strategy content is prompted.  Validation only enforces the shape:
    # a few sentences and no bullet list, so natural strategy lines are kept.
    assert periodic.narrative_ok('一文だけです。') is False
    assert periodic.narrative_ok('・一つ目です。\n・二つ目です。\n・三つ目です。') is False
    assert periodic.narrative_ok('守りを選びました。出撃は見送りました。次は補給です。') is True
    assert periodic.narrative_ok(LONG_A) is True
    assert periodic.narrative_ok(LONG_B) is True


def test_history_allows_framed_facts_but_rejects_game_attribution_and_mockery():
    assert periodic.history_ok('史実では、ソ連の大粛清で多くの人が犠牲になった。') is True
    assert periodic.history_ok('史実では、ソ連で飢餓が起きた。') is True
    assert periodic.history_ok('1942年の命令227号は退却を禁じた。') is True
    assert periodic.history_ok('将軍が粛清されました。') is False
    assert periodic.history_ok('史実ではソ連の大粛清を笑え。') is False
    assert periodic.history_ok('ソ連の大粛清はなかったという主張は誤りだ。') is False


def test_persona_keeps_soviet_riffs_light_and_optional():
    assert periodic.persona_ok('今回の焦点は同志の出撃判断です。') is True
    # The dry joke is optional; a plain strategic line is not rejected.
    assert periodic.persona_ok('今回の焦点は出撃判断です。') is True
    assert periodic.persona_ok('同志、人民、赤旗、五カ年計画、政治局、集団農場、ペレストロイカ。') is False
    assert periodic.persona_ok('同志、人民、五カ年計画、赤旗、冬将軍。') is False


def test_focus_clarity_rejects_buried_focus_and_too_many_names():
    facts = [{'kind': 'battle_result', 'ally': 'マスカット', 'enemy': 'ヘーゼル'},
             {'kind': 'current_battle', 'ally': 'マスカット', 'enemy': 'ヘーゼル'},
             {'kind': 'focus', 'category': 'battle', 'ally': 'マスカット',
              'enemy': 'ヘーゼル'},
             {'kind': 'current_order', 'general': 'ゼウス', 'target': 'ひめじ'},
             {'kind': 'order', 'general': 'キッシュ', 'target': 'おだわら'},
             {'kind': 'order', 'general': 'ショコラ', 'target': 'しまばら'},
             {'kind': 'order', 'general': 'コンポート', 'target': 'えど'},
             {'kind': 'order', 'general': 'ヴィーナス', 'target': 'いちじょうだに'},
             {'kind': 'order', 'general': 'ポワソン', 'target': 'まつやま'}]
    focus = {'category': 'battle', 'ally': 'マスカット', 'enemy': 'ヘーゼル'}
    good = '今回の焦点はマスカットとヘーゼルの戦いです。開戦時体力は27対33でした。'
    assert periodic.focus_clear(good, focus, facts) is True
    buried = 'まず遠征の話です。札の話も少し。今回の焦点はマスカットとヘーゼルの戦いです。'
    assert periodic.focus_clear(buried, focus, facts) is False
    many = ('今回の焦点はマスカットとヘーゼルの戦いです。'
            'ゼウス、キッシュ、ショコラ、コンポート、ヴィーナス、ポワソンも動きました。')
    assert periodic.focus_clear(many, focus, facts) is False


def test_parse_candidates_keeps_valid_review_lines_and_skips_short_ones():
    output = json.dumps({'texts': [LONG_A, LONG_A]}, ensure_ascii=False)
    assert periodic.parse_candidates(output) == [LONG_A]
    with pytest.raises(periodic.PeriodicError):
        periodic.parse_candidates(json.dumps({'texts': ['短い。']}, ensure_ascii=False))


def test_parse_candidates_uses_the_150_to_320_length_range():
    assert (periodic.MIN_TEXT, periodic.MAX_TEXT) == (150, 320)

    def shaped(*lengths):
        return ''.join(char * length + '。' for char, length in zip('あいう', lengths))

    assert periodic.parse_candidates(
        json.dumps({'texts': [shaped(48, 48, 51)]}, ensure_ascii=False))
    assert periodic.parse_candidates(
        json.dumps({'texts': [shaped(105, 106, 106)]}, ensure_ascii=False))
    for lengths in ((47, 47, 50), (105, 107, 106)):
        with pytest.raises(periodic.PeriodicError):
            periodic.parse_candidates(
                json.dumps({'texts': [shaped(*lengths)]}, ensure_ascii=False))


def _facts(live):
    return periodic.flatten(
        periodic.situation(live.runtime, RUN, _state(live), live.now))


@pytest.mark.parametrize('text,expected', [
    ('第8章の14年2月、おかざき城の奪還を狙います。', True),
    ('エピィ将軍がミュスカデに勝ちました。', True),
    ('この15分で1勝0敗、兵士を99人補充しました。', False),
    ('この30分で1勝0敗でした。', False),
    ('7章をクリアしました。', True),
    ('8章をクリアしました。', False),
    ('トレビス将軍のHPは66、ブラッキー将軍のHPは55です。', True),
    ('トレビス将軍とブラッキー将軍、体力は66対55です。', True),
    ('第9章に進みました。', False),
    ('兵士を500人補充しました。', False),
    ('クーモンを倒しました。', False),
    ('おかざき城を占領しました。', False),
    ('ゲームオーバーになりました。', False),
    ('コリアンダー将軍が出撃しました。', False),
    ('次はえど城へ向かいます。', False),
])
def test_valid_text_grounds_names_numbers_and_claims(live, text, expected):
    facts = _facts(live)
    if 'HP' in text or '体力' in text:
        facts.append({'kind': 'current_battle', 'ally': 'トレビス', 'enemy': 'ブラッキー',
                      'ally_hp': 66, 'enemy_hp': 55, 'castle': 'いちじょうだに'})
    assert periodic.valid_text(text, facts) is expected


def test_valid_text_accepts_macro_castle_lists_as_ownership_evidence():
    facts = [{'kind': 'macro', 'captured_castles': ['ながはま'],
              'lost_castles': ['おかざき']}]
    assert periodic.valid_text('ながはま城を占領しました。', facts) is True
    assert periodic.valid_text('おかざき城を失いました。', facts) is True
    assert periodic.valid_text('しらかわ城を占領しました。', facts) is False
    assert periodic.valid_text('ひめじ城を失いました。', facts) is False


def test_valid_text_allows_general_katakana_but_grounds_proper_nouns(live):
    facts = _facts(live)
    assert periodic.valid_text(
        'ボットはペースを守り、ラインを維持してピンチをしのぎました。', facts) is True
    assert periodic.valid_text('クーモン将軍が前線に出ました。', facts) is False


def test_novelty_rejects_same_opening_and_template_lines():
    recent = ['第8章の14年2月、おかざき城の奪還を狙います。']
    assert periodic.similarity(recent[0], recent[0]) >= 1.0
    assert periodic.similarity('第8章の14年2月、所持金は732ゴールドです。',
                               '第8章の14年2月、兵士を99人補充しました。') >= 1.0
    assert periodic.similarity('この15分、エピィ将軍がミュスカデに勝ちました。',
                               'おかざき城を失いましたが、兵士を99人補充しました。') < 1.0
    assert periodic.choose_novel(
        ['第8章の14年2月、おかざき城の奪還を狙います。',
         'この15分、エピィ将軍がミュスカデに勝ちました。'], recent) == \
        'この15分、エピィ将軍がミュスカデに勝ちました。'
    assert periodic.choose_novel(
        ['第8章の14年2月、おかざき城の奪還を狙います。'], recent) is None


def test_scheduler_waits_interval_then_starts_one_worker(live, monkeypatch):
    spawned = []
    monkeypatch.setattr(periodic, '_spawn', lambda repo, runtime, fd, config: spawned.append(runtime))
    g = SimpleNamespace(repo_root=live.root, config_path=live.root / 'config.toml')
    assert periodic.tick(g, live.game, live.runtime, RUN, IDENTITY, now=live.now) is None
    assert spawned == []
    request = periodic.tick(g, live.game, live.runtime, RUN, IDENTITY,
                            now=live.now + 900)
    assert request is not None and spawned == [live.runtime]
    assert json.loads((live.runtime / periodic.REQUEST).read_text())['seq'] == 1
    state = json.loads((live.runtime / periodic.STATE).read_text())
    assert state['pending_seq'] == 1
    assert periodic.tick(g, live.game, live.runtime, RUN, IDENTITY,
                         now=live.now + 930) is None
    assert len(spawned) == 1
    atomic_write_json(live.runtime / periodic.RESULT, {
        'schema': 1, **IDENTITY, 'seq': 1, 'at': live.now + 920,
        'status': 'enqueued', 'text': LONG_A,
        'attempts': 1})
    periodic.tick(g, live.game, live.runtime, RUN, IDENTITY, now=live.now + 940)
    state = json.loads((live.runtime / periodic.STATE).read_text())
    assert state['pending_seq'] is None
    assert state['last_result_seq'] == 1
    assert state['recent_texts'] == [LONG_A]
    assert state['next_at'] >= live.now + 900


def test_scheduler_honors_a_live_enable_without_in_memory_config(live, monkeypatch):
    config_dir = live.root / 'config' / 'games'
    config_dir.mkdir(parents=True)
    (config_dir / 'hanjuku-hero.toml').write_text(
        '[hanjuku.periodic_commentary]\nenabled = true\ninterval_s = 600\n',
        encoding='utf-8')
    spawned = []
    monkeypatch.setattr(periodic, '_spawn', lambda repo, runtime, fd, config: spawned.append(runtime))
    g = SimpleNamespace(repo_root=live.root, config_path=live.root / 'config.toml',
                        games_dir=config_dir)
    stale_game = _game(enabled=False)
    assert periodic.tick(g, stale_game, live.runtime, RUN, IDENTITY, now=live.now) is None
    state = json.loads((live.runtime / periodic.STATE).read_text())
    assert state['next_at'] == live.now + 600
    assert periodic.tick(g, stale_game, live.runtime, RUN, IDENTITY,
                         now=live.now + 600) is not None
    assert spawned == [live.runtime]


def test_scheduler_defers_during_battle_but_not_forever(live, monkeypatch):
    spawned = []
    monkeypatch.setattr(periodic, '_spawn', lambda repo, runtime, fd, config: spawned.append(runtime))
    g = SimpleNamespace(repo_root=live.root, config_path=live.root / 'config.toml')
    battle = {**RUN, 'phase': 'battle'}
    assert periodic.tick(g, live.game, live.runtime, battle, IDENTITY,
                         now=live.now) is None
    assert periodic.tick(g, live.game, live.runtime, battle, IDENTITY,
                         now=live.now + 900) is None
    state = json.loads((live.runtime / periodic.STATE).read_text())
    assert state['defer_since'] == live.now + 900
    assert spawned == []
    request = periodic.tick(g, live.game, live.runtime, battle, IDENTITY,
                            now=live.now + 900 + periodic.DEFER_MAX_S + 1)
    assert request is not None and spawned == [live.runtime]


def test_scheduler_waits_for_a_minimum_window_after_a_recent_delivery(live, monkeypatch):
    spawned = []
    monkeypatch.setattr(periodic, '_spawn', lambda repo, runtime, fd, config: spawned.append(runtime))
    g = SimpleNamespace(repo_root=live.root, config_path=live.root / 'config.toml')
    state = _state(live)
    state['last_delivered_at'] = live.now - 300
    state['next_at'] = live.now - 1
    periodic._save_state(live.runtime, state)
    assert periodic.tick(g, live.game, live.runtime, RUN, IDENTITY, now=live.now) is None
    assert spawned == []
    state = json.loads((live.runtime / periodic.STATE).read_text())
    assert state['next_at'] == live.now + 300


def test_scheduler_does_nothing_when_disabled_or_terminal(live, monkeypatch):
    monkeypatch.setattr(periodic, '_spawn', lambda *args: pytest.fail('must not spawn'))
    g = SimpleNamespace(repo_root=live.root, config_path=live.root / 'config.toml')
    disabled = _game(enabled=False)
    assert periodic.tick(g, disabled, live.runtime, RUN, IDENTITY, now=live.now + 900) is None
    terminal = {**RUN, 'terminal_reason': 'game_over'}
    assert periodic.tick(g, live.game, live.runtime, terminal, IDENTITY,
                         now=live.now + 900) is None
    assert not (live.runtime / periodic.REQUEST).exists()


REFLECTION_TEXT = ('第1章を1勝0敗で終えました。ながはま城を確保した流れを支えに、'
                   '司令部は兵力と資金を温存しながら前線を整えました。'
                   '攻め急がず拠点を作った判断が、この章の大きな収穫です。'
                   '苦しい場面でも守りを崩さず、次につなぐ形を作れました。'
                   '城を増やす判断と戦線を保つ判断がそろった、十分な章でした。'
                   '人民の戦いはまだ続きますが、第1章は堅実な立ち上がりだったと感じます。')


def _chapter_one_transition(live, *, transition_age=10, include_chapter_rows=True):
    _write(live.runtime / 'hanjuku_progress.json',
           {**IDENTITY, 'schema': 1, 'cleared': 1, 'ambiguous': False,
            'frame_sha256': 'a' * 64})
    _write(live.runtime / 'hanjuku_bot.json', _bot(chapter=2))
    rows = []
    if include_chapter_rows:
        rows.extend([
            {'decision': 'battle_result', 'outcome': 'win', 'ally': 'エピィ',
             'enemy': 'ミュスカデ', 'chapter': 1, 'at': live.now - 500, 'step': 1},
            {'decision': 'castle_owned_observed', 'castle': 'ながはま',
             'chapter': 1, 'at': live.now - 400, 'step': 2},
            {'decision': 'order_launched', 'general': 'エピィ', 'target': 'ながはま',
             'chapter': 1, 'at': live.now - 350, 'step': 3},
            {'decision': 'battle_result', 'outcome': 'loss', 'ally': 'エピィ',
             'enemy': '別章の敵', 'chapter': 2, 'at': live.now - 20, 'step': 4},
        ])
    rows.append({'decision': 'chapter_seen', 'chapter': 2, **IDENTITY,
                 'observed_metric': {'chapter': 2}, 'previous_stage': 1,
                 'at': live.now - transition_age, 'step': 5})
    _decision(live.runtime / 'hanjuku_decisions.jsonl', *rows)


def test_same_chapter_resume_evidence_is_not_a_clear_transition(live):
    _write(live.runtime / 'hanjuku_progress.json',
           {**IDENTITY, 'schema': 1, 'cleared': 1, 'ambiguous': False,
            'frame_sha256': 'a' * 64})
    _decision(live.runtime / 'hanjuku_decisions.jsonl',
              {'decision': 'chapter_seen', 'chapter': 2, **IDENTITY,
               'observed_metric': {'chapter': 2}, 'previous_stage': 2,
               'at': live.now - 10, 'step': 1})
    assert periodic._chapter_transition(live.runtime, RUN) is None


def test_reflection_validation_rejects_periodic_or_forward_looking_frames():
    facts = [{'kind': 'chapter_reflection', 'chapter': 1}]
    assert periodic.reflection_ok(REFLECTION_TEXT, facts) is True
    assert periodic.reflection_ok(REFLECTION_TEXT + '次は第2章を狙います。', facts) is False
    assert periodic.reflection_ok(REFLECTION_TEXT.replace('第1章', '第2章'), facts) is False
    assert periodic.reflection_ok('第1章では拠点の確保を狙い、攻め急がずに進んだ判断でした。', facts) is True
    assert periodic.reflection_ok('第１章を１勝０敗で終えました。', facts) is True
    assert periodic.reflection_ok('第1章を終えました。今後は補給線の立て直しを目指しましょう。', facts) is False
    assert periodic.reflection_ok('第1章では補給線の立て直しを目指そうと考えた判断でした。', facts) is True
    assert periodic.reflection_ok('第1章では拠点確保を狙う判断が効きました。', facts) is True
    assert periodic.reflection_ok('第1章では拠点の確保を狙うため、兵力を温存しました。', facts) is True
    assert periodic.reflection_ok('第1章は堅実な立ち上がりと言えます。', facts) is True
    assert periodic.reflection_ok('第1章では次の章へ進める形を作れました。', facts) is True
    assert periodic.reflection_ok('第1章で目指すべきだったのは堅実な拠点確保でした。', facts) is True
    assert periodic.reflection_ok('この30分は第1章を振り返ります。', facts) is False
    assert periodic.reflection_ok('章の感想だけを述べます。', facts) is False
    assert periodic.reflection_ok('この章の感想だけを述べます。', facts) is False
    assert periodic.reflection_ok('次は第2章を狙います。', []) is True


def test_chapter_clear_reflection_preempts_the_regular_interval(live, monkeypatch):
    _chapter_one_transition(live)
    spawned = []
    monkeypatch.setattr(periodic, '_spawn', lambda repo, runtime, fd, config: spawned.append(runtime))
    g = SimpleNamespace(repo_root=live.root, config_path=live.root / 'config.toml')
    state = _state(live)
    state['run_started_at'] = live.now
    state['next_at'] = live.now + 1800
    periodic._save_state(live.runtime, state)

    request = periodic.tick(g, live.game, live.runtime, RUN, IDENTITY, now=live.now)

    assert request is not None and spawned == [live.runtime]
    assert json.loads((live.runtime / periodic.STATE).read_text())['chapter_reflection_pending_seq'] == request['seq']
    value = request['situation']
    assert value['reflection'] == {'kind': 'chapter_clear', 'chapter': 1}
    assert value['window']['wins'] == 1 and value['window']['losses'] == 0
    assert value['window']['captures'] == 1 and value['window']['orders'] == 1
    assert value['window']['battles'] == 1
    assert '別章の敵' not in json.dumps(value, ensure_ascii=False)
    assert '第1章クリア直後の振り返り' in periodic.build_prompt(value)


def test_stale_chapter_transition_only_sets_the_rollout_baseline(live, monkeypatch):
    _chapter_one_transition(live, transition_age=1000)
    monkeypatch.setattr(periodic, '_spawn', lambda *args: pytest.fail('must not spawn'))
    g = SimpleNamespace(repo_root=live.root, config_path=live.root / 'config.toml')
    state = _state(live)
    state['run_started_at'] = live.now
    state['next_at'] = live.now + 1800
    periodic._save_state(live.runtime, state)

    assert periodic.tick(g, live.game, live.runtime, RUN, IDENTITY, now=live.now) is None
    saved = json.loads((live.runtime / periodic.STATE).read_text())
    assert saved['last_chapter_reflection'] == 1
    assert saved['chapter_reflection_target'] is None


def test_chapter_reflection_result_is_marked_exactly_once(live, monkeypatch):
    _chapter_one_transition(live)
    value = periodic.situation(live.runtime, RUN, _state(live), live.now,
                             reflection_chapter=1)
    request = {'schema': 1, 'version': periodic.VERSION, **IDENTITY, 'seq': 1,
               'at': live.now, 'expires_at': live.now + periodic.REQUEST_TTL_S,
               'recent_texts': [], 'situation': value}
    _write(live.runtime / periodic.REQUEST, request)
    monkeypatch.setattr(worker, 'load_game', lambda *args: live.game)
    monkeypatch.setattr(worker, 'current', lambda *args, **kwargs: RUN)

    status, text, _attempts, _role = worker.consume(
        SimpleNamespace(repo_root=live.root, state_dir=live.root), live.runtime,
        now=live.now,
        generate_fn=lambda *args: (json.dumps({'texts': [REFLECTION_TEXT]},
                                              ensure_ascii=False), 'RADIO_AGENTS'),
        deliver_fn=lambda *args, **kwargs: 'enqueued')

    assert status == 'enqueued' and text == REFLECTION_TEXT
    result = json.loads((live.runtime / periodic.RESULT).read_text())
    assert result['reflection_chapter'] == 1
    state = periodic._state(live.runtime, IDENTITY)
    state['chapter_reflection_target'] = 1
    periodic._apply(live.runtime, state, result, periodic.config(live.game), live.now + 1)
    assert state['last_chapter_reflection'] == 1
    assert state['chapter_reflection_target'] is None


def test_chapter_reflection_failure_is_quiet_after_the_retry_limit(live):
    state = periodic._state(live.runtime, IDENTITY)
    state['chapter_reflection_target'] = 1
    state['chapter_reflection_failures'] = periodic.RETRY_LIMIT
    result = {'schema': 1, **IDENTITY, 'seq': 1, 'at': live.now,
              'status': 'generation_failed', 'attempts': 2, 'reflection_chapter': 1}

    periodic._apply(live.runtime, state, result, periodic.config(live.game), live.now)

    assert state['last_chapter_reflection'] == 1
    assert state['chapter_reflection_target'] is None


def test_lost_reflection_worker_uses_the_reflection_retry_budget(live, monkeypatch):
    monkeypatch.setattr(periodic, '_spawn', lambda *args: pytest.fail('must not respawn yet'))
    g = SimpleNamespace(repo_root=live.root, config_path=live.root / 'config.toml')
    state = _state(live)
    state['run_started_at'] = live.now - 1000
    state['chapter_reflection_target'] = 1
    state['chapter_reflection_pending_seq'] = 1
    state['pending_seq'] = 1
    state['seq'] = 1
    state['last_attempt_at'] = live.now - periodic.PENDING_TIMEOUT_S - 1
    periodic._save_state(live.runtime, state)

    assert periodic.tick(g, live.game, live.runtime, RUN, IDENTITY, now=live.now) is None
    saved = json.loads((live.runtime / periodic.STATE).read_text())
    assert saved['pending_seq'] is None
    assert saved['chapter_reflection_pending_seq'] is None
    assert saved['chapter_reflection_failures'] == 1
    assert saved['failures'] == 0
    assert saved['chapter_reflection_target'] == 1
    assert saved['chapter_reflection_next_at'] == live.now + 300


def test_periodic_failures_do_not_consume_reflection_retries(live):
    state = periodic._state(live.runtime, IDENTITY)
    state['chapter_reflection_target'] = 1
    state['failures'] = periodic.RETRY_LIMIT
    result = {'schema': 1, **IDENTITY, 'seq': 1, 'at': live.now,
              'status': 'generation_failed', 'attempts': 1, 'reflection_chapter': 1}

    periodic._apply(live.runtime, state, result, periodic.config(live.game), live.now)

    assert state['chapter_reflection_failures'] == 1
    assert state['chapter_reflection_target'] == 1
    assert state['last_chapter_reflection'] == 0


def test_chapter_reflection_without_chapter_rows_stays_quiet(live, monkeypatch):
    _chapter_one_transition(live, include_chapter_rows=False)
    monkeypatch.setattr(periodic, '_spawn', lambda *args: pytest.fail('must not spawn'))
    g = SimpleNamespace(repo_root=live.root, config_path=live.root / 'config.toml')
    state = _state(live)
    state['run_started_at'] = live.now
    state['next_at'] = live.now + 1800
    periodic._save_state(live.runtime, state)

    assert periodic.tick(g, live.game, live.runtime, RUN, IDENTITY, now=live.now) is None
    saved = json.loads((live.runtime / periodic.STATE).read_text())
    assert saved['last_chapter_reflection'] == 1
    assert saved['chapter_reflection_target'] is None


def _request(live, recent=()):
    value = periodic.situation(live.runtime, RUN, _state(live), live.now)
    return {'schema': 1, 'version': periodic.VERSION, **IDENTITY, 'seq': 1,
            'at': live.now, 'expires_at': live.now + periodic.REQUEST_TTL_S,
            'recent_texts': list(recent), 'situation': value}


def _worker(live, monkeypatch, output, delivered, recent=()):
    _write(live.runtime / periodic.REQUEST, _request(live, recent))
    monkeypatch.setattr(worker, 'load_game', lambda *args: live.game)
    monkeypatch.setattr(worker, 'current', lambda *args, **kwargs: RUN)
    return worker.consume(
        SimpleNamespace(repo_root=live.root, state_dir=live.root), live.runtime, now=live.now,
        generate_fn=lambda *args: (output, 'RADIO_AGENTS'),
        deliver_fn=lambda *args, **kwargs: delivered.append((args, kwargs)) or 'enqueued')


def test_worker_sets_the_periodic_agent_override(live, monkeypatch):
    seen = []
    live.game.raw['hanjuku']['periodic_commentary']['agents'] = (
        'opencode-go:deepseek-v4.1-flash,opencode-go:deepseek-v4-flash')
    _write(live.runtime / periodic.REQUEST, _request(live))
    monkeypatch.setattr(worker, 'load_game', lambda *args: live.game)
    monkeypatch.setattr(worker, 'current', lambda *args, **kwargs: RUN)
    worker.consume(
        SimpleNamespace(repo_root=live.root, state_dir=live.root), live.runtime,
        now=live.now,
        generate_fn=lambda *args: seen.append(os.environ.get('HANJUKU_PERIODIC_AGENTS'))
        or (json.dumps({'texts': [LONG_A]},
                       ensure_ascii=False), 'RADIO_AGENTS'),
        deliver_fn=lambda *args, **kwargs: 'enqueued')
    assert seen == ['opencode-go:deepseek-v4.1-flash,opencode-go:deepseek-v4-flash']


def test_worker_falls_back_to_a_grounded_line_when_focus_is_buried(live, monkeypatch):
    delivered = []
    _write(live.runtime / periodic.REQUEST, _request(live))
    monkeypatch.setattr(worker, 'load_game', lambda *args: live.game)
    monkeypatch.setattr(worker, 'current', lambda *args, **kwargs: RUN)
    status, text, attempts, role = worker.consume(
        SimpleNamespace(repo_root=live.root, state_dir=live.root), live.runtime,
        now=live.now,
        generate_fn=lambda *args: (json.dumps({'texts': [BURIED_FOCUS]},
                                              ensure_ascii=False), 'RADIO_AGENTS'),
        deliver_fn=lambda *args, **kwargs: delivered.append(args) or 'enqueued')
    assert status == 'enqueued' and text == BURIED_FOCUS
    log = (live.runtime / (periodic.LOG + '.jsonl')).read_text(encoding='utf-8')
    assert 'validation_fallback' in log


def test_worker_delivers_the_least_repetitive_grounded_candidate(live, monkeypatch):
    delivered = []
    output = json.dumps({'texts': [LONG_A, LONG_B]}, ensure_ascii=False)
    status, text, attempts, role = _worker(
        live, monkeypatch, output, delivered, recent=[LONG_A])
    assert (status, text, attempts, role) == ('enqueued', LONG_B, 1, 'RADIO_AGENTS')
    assert len(delivered) == 1
    assert delivered[0][0][4] == text
    result = json.loads((live.runtime / periodic.RESULT).read_text())
    assert result['status'] == 'enqueued' and result['text'] == text


def test_worker_result_records_the_focus_and_state_rotates_it(live, monkeypatch):
    delivered = []
    request = _request(live)
    focus = request['situation']['focus']['category']
    _write(live.runtime / periodic.REQUEST, request)
    monkeypatch.setattr(worker, 'load_game', lambda *args: live.game)
    monkeypatch.setattr(worker, 'current', lambda *args, **kwargs: RUN)
    status, text, attempts, role = worker.consume(
        SimpleNamespace(repo_root=live.root, state_dir=live.root), live.runtime, now=live.now,
        generate_fn=lambda *args: (json.dumps({'texts': [LONG_A]}, ensure_ascii=False),
                                   'RADIO_AGENTS'),
        deliver_fn=lambda *args, **kwargs: delivered.append(args) or 'enqueued')
    assert status == 'enqueued'
    result = json.loads((live.runtime / periodic.RESULT).read_text())
    assert result['focus'] == focus
    state = periodic._state(live.runtime, IDENTITY)
    periodic._apply(live.runtime, state, result, periodic.config(live.game), live.now)
    assert state['focus_history'] == [focus]
    assert state['last_macro']['gold'] == 732
    assert state['macro_history'][-1]['angles'] == request['situation']['macro_angles']


def test_worker_is_silent_when_every_candidate_repeats(live, monkeypatch):
    delivered = []
    repeated = LONG_A
    _write(live.runtime / periodic.REQUEST, _request(live, [repeated]))
    monkeypatch.setattr(worker, 'load_game', lambda *args: live.game)
    monkeypatch.setattr(worker, 'current', lambda *args, **kwargs: RUN)
    status, text, attempts, role = worker.consume(
        SimpleNamespace(repo_root=live.root, state_dir=live.root), live.runtime, now=live.now,
        generate_fn=lambda *args: (json.dumps({'texts': [repeated]}, ensure_ascii=False),
                                   'RADIO_AGENTS'),
        deliver_fn=lambda *args, **kwargs: delivered.append(args) or 'enqueued')
    assert status == 'duplicate' and text is None and delivered == []
    result = json.loads((live.runtime / periodic.RESULT).read_text())
    assert result['status'] == 'duplicate'


def test_worker_retries_an_invalid_answer_then_delivers(live, monkeypatch):
    delivered = []
    delivered_kwargs = []
    _write(live.runtime / periodic.REQUEST, _request(live))
    monkeypatch.setattr(worker, 'load_game', lambda *args: live.game)
    monkeypatch.setattr(worker, 'current', lambda *args, **kwargs: RUN)
    answers = iter([
        json.dumps({'texts': ['第9章に進みました。']}, ensure_ascii=False),
        json.dumps({'texts': [LONG_A]}, ensure_ascii=False)])
    def deliver(*args, **kwargs):
        delivered.append(args)
        delivered_kwargs.append(kwargs)
        return 'enqueued'
    status, text, attempts, role = worker.consume(
        SimpleNamespace(repo_root=live.root, state_dir=live.root), live.runtime, now=live.now,
        generate_fn=lambda *args: worker.GenerationOutput(
            next(answers), 'RADIO_AGENTS', 'amd-api:DeepSeek-V4.1-Flash'),
        deliver_fn=deliver)
    assert status == 'enqueued' and attempts == 2
    assert text == LONG_A
    assert delivered_kwargs[-1]['generation_model'] == 'amd-api:DeepSeek-V4.1-Flash'


def test_periodic_delivery_keeps_the_soren_fence_within_120_seconds(live, monkeypatch):
    queued = []
    monkeypatch.setattr('docich.agent.fence.read_canonical',
                        lambda _: {'phase': 'ready', 'active': IDENTITY})
    monkeypatch.setattr('docich.agent.fence.shared_section', lambda _path, fn, **kw: fn())
    monkeypatch.setattr('docich.trading.soren_output.enqueue_audio_text',
                        lambda *args, **kwargs: queued.append((args, kwargs)))
    _write(live.runtime / 'hanjuku_bot.json', {'decision_trace': dict(IDENTITY)})
    status = hanjuku_narration.deliver_periodic(
        SimpleNamespace(state_dir=live.root, repo_root=live.root), live.game,
        live.runtime, IDENTITY, '第8章の14年2月、所持金は732ゴールドです。',
        at=live.now - 200, max_age=240, seq=4)
    assert status == 'enqueued' and len(queued) == 1
    fence = queued[0][1]['runtime_fence']
    now = time.time()
    assert now <= fence['expires_at'] <= now + 120.0


def test_delivery_uses_the_fenced_audio_queue_and_posts_no_chat(live, monkeypatch):
    queued = []
    monkeypatch.setattr('docich.agent.fence.read_canonical',
                        lambda _: {'phase': 'ready', 'active': IDENTITY})
    monkeypatch.setattr('docich.agent.fence.shared_section', lambda _path, fn, **kw: fn())
    monkeypatch.setattr('docich.trading.soren_output.enqueue_audio_text',
                        lambda *args, **kwargs: queued.append((args, kwargs)))
    _write(live.runtime / 'hanjuku_bot.json', {'decision_trace': dict(IDENTITY)})
    status = hanjuku_narration.deliver_periodic(
        SimpleNamespace(state_dir=live.root, repo_root=live.root), live.game,
        live.runtime, IDENTITY, '第8章の14年2月、所持金は732ゴールドです。',
        at=live.now, max_age=60, seq=3, generation_model='amd-api:DeepSeek-V4.1-Flash')
    assert status == 'enqueued' and len(queued) == 1
    args, kwargs = queued[0]
    assert args[1] == '第8章の14年2月、所持金は732ゴールドです。'
    assert kwargs['context'] == 'hanjuku_commentary'
    assert kwargs['runtime_fence'] == {**IDENTITY, 'expires_at': live.now + 60}
    assert kwargs['generation_model'] == 'amd-api:DeepSeek-V4.1-Flash'
    assert json.loads((live.runtime / 'hanjuku_narration.jsonl').read_text())['status'] == 'enqueued'

def test_prompt_requires_desumasu_tone(live):
    # owner 2026-11-27: 15分実況は「です・ます」調にする（だ・である調は不可）。
    value = periodic.situation(live.runtime, RUN, _state(live), live.now)
    prompt = periodic.build_prompt(value)
    assert 'です・ます' in prompt
    assert '常体は使わない' not in prompt
    assert '同じ文末を連続させない' in prompt
    # 「〜でしょう」は丁寧な語尾として許可する（禁止と許可の同居を解消）。
    assert 'でしょう' in prompt
    assert '「〜でしょう」' not in prompt


def test_prompt_allows_key_numbers_without_a_detail_dump(live):
    # 細かい数値の羅列は避けるが、主要数字1〜2個とHPの時点表記は許可する。
    value = periodic.situation(live.runtime, RUN, _state(live), live.now)
    prompt = periodic.build_prompt(value)
    assert '細かい数値（HP・ダメージ・残金など）を並べない' in prompt
    assert '必要に応じて1〜2個に絞る' in prompt
    assert '「開戦時」「終了時」を明記する' in prompt
    assert '出来事のつながりを物語として語る' in prompt
    assert '留保や' in prompt and '分析口調は書かない' in prompt



def test_prompt_bans_the_order_dispatch_metaphor(live):
    # owner 2026-11-29: 「指示を配ってから動きを…」のような定型句を入れない。
    value = periodic.situation(live.runtime, RUN, _state(live), live.now)
    prompt = periodic.build_prompt(value)
    assert '「指示を配ってから」' in prompt
    assert '手順を説明する抽象的な前置きは' in prompt


def test_prompt_bans_delegating_the_card_decision(live):
    # owner 2026-11-29: 「札のきり時は現場に預けています」は事実に反する。
    value = periodic.situation(live.runtime, RUN, _state(live), live.now)
    prompt = periodic.build_prompt(value)
    assert '現場」「担当」へ預ける言い方は' in prompt
    assert '同じ締め方を繰り返さない' in prompt


def test_style_rejects_delegation_phrasing():
    text = '札のきり時は現場に預けています。この月は守りを固めました。次は補給です。'
    assert periodic.style_ok(text) is False


def test_style_accepts_a_plain_statement_of_the_choice():
    text = 'この月は守りを固めました。将軍は城に残しました。次は補給です。'
    assert periodic.style_ok(text) is True


DIRECT_DEFAULT = ('amd-api:DeepSeek-V4.1-Flash,'
                  'opencode-go-api:beam-contributor,'
                  'opencode-go-api:muse-ember-1.1,'
                  'cloudflare-api:meta/muse-ember-1.1,'
                  'opencode-go-api:deepseek-v4.1-flash')
CHAIN_DOC = {'llm': {'chains': {'direct_default': DIRECT_DEFAULT}}}


def test_periodic_settings_resolve_direct_default_from_parent_toml():
    cfg = periodic.settings({'enabled': True, 'agents': '@direct_default'}, chain_doc=CHAIN_DOC)

    assert cfg['enabled'] is True
    assert cfg['agents'] == DIRECT_DEFAULT


def test_periodic_unknown_preset_is_fail_closed_not_legacy_fallback():
    cfg = periodic.settings({'enabled': True, 'agents': '@missing_chain'}, chain_doc=CHAIN_DOC)

    assert cfg['enabled'] is False
    assert cfg['agents'] == ''


def test_periodic_hanjuku_hero_config_resolves_through_parent_config(tmp_path):
    root = Path(__file__).resolve().parents[1]
    game = _game(agents='@unused')

    cfg = periodic.config(game, root / 'config/games/hanjuku-hero.toml',
                          root / 'config/docich.soren-live.toml')

    assert cfg['agents'] == DIRECT_DEFAULT
    assert cfg['agents'].split(',')[0] == 'amd-api:DeepSeek-V4.1-Flash'


def test_hanjuku_presets_resolve_in_the_default_quickstart_profile():
    root = Path(__file__).resolve().parents[1]
    game = _game(agents='@unused')

    cfg = periodic.config(game, root / 'config/games/hanjuku-hero.toml',
                          root / 'config/docich.toml')

    from docich import hanjuku_chart_adjust as chart_adjust
    import tomllib
    with (root / 'config/games/hanjuku-hero.toml').open('rb') as stream:
        raw_game = tomllib.load(stream)
    with (root / 'config/docich.toml').open('rb') as stream:
        chain_doc = tomllib.load(stream)
    chart = chart_adjust.settings(raw_game['hanjuku']['chart_adjust'],
                                  chain_doc=chain_doc)

    assert cfg['agents'] == DIRECT_DEFAULT
    assert chart['agents'] == DIRECT_DEFAULT


def test_periodic_candidate_output_validator_requires_grounded_candidate():
    text = '戦況は守り寄りで、補給の回復が焦点です。' * 10
    output = json.dumps({'texts': [text]}, ensure_ascii=False)

    assert worker.valid_periodic_candidate_output(output, []) is True
    assert worker.valid_periodic_candidate_output('not json', []) is False
    assert worker.valid_periodic_candidate_output(json.dumps({'texts': ['short']}), []) is False


def test_periodic_direct_chain_uses_native_dispatch_contract(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from docich import ai_generate
    import docich.trading.soren_output as soren_output
    seen = {}
    queue_calls = []
    validator = lambda text: True
    root = tmp_path / 'soren'
    root.mkdir()
    (root / 'eloop_lib.sh').write_text('# test fixture\n')

    def fake_run_prompt(g, **kwargs):
        seen.update(kwargs)
        return SimpleNamespace(returncode=0, output='{"texts": ["本文"]}',
                               last_agent='amd-api:DeepSeek-V4.1-Flash', failure_kind=None)

    def fake_subprocess_run(cmd, **kwargs):
        queue_calls.append((cmd, kwargs))
        if '_ai_generation_queue_enter' in cmd[2]:
            return SimpleNamespace(returncode=0, stdout='queue-token\n', stderr='')
        return SimpleNamespace(returncode=0, stdout='', stderr='')

    monkeypatch.setenv('HANJUKU_PERIODIC_AGENTS', DIRECT_DEFAULT)
    monkeypatch.setattr(ai_generate, 'run_prompt', fake_run_prompt)
    monkeypatch.setattr(soren_output, 'resolve_soren_root', lambda g: root)
    monkeypatch.setattr(worker.subprocess, 'run', fake_subprocess_run)

    generated = worker.generate_periodic_prompt(
        object(), tmp_path, 'prompt', 300, validator=validator)
    output, role = generated

    assert output == '{"texts": ["本文"]}' and role == 'RADIO_AGENTS'
    assert generated.agent == 'amd-api:DeepSeek-V4.1-Flash'
    assert seen['label'] == 'RADIO:hanjuku-commentary'
    assert seen['agents'] == DIRECT_DEFAULT
    assert 119 <= seen['timeout'] <= 120
    assert 119.0 < seen['timeout_sec'] <= 120.0
    assert seen['validator'] is validator
    assert seen['env']['DOCICH_ALLOW_REAL_AI'] == '1'
    assert len(queue_calls) == 2
    acquire_cmd, acquire_kwargs = queue_calls[0]
    assert '_ai_generation_queue_enter' in acquire_cmd[2]
    assert 'tmp/state/radio_worker.paused' in acquire_cmd[2]
    assert 'tmp/state/audio_worker.paused' in acquire_cmd[2]
    assert acquire_kwargs['env']['AI_GENERATION_QUEUE_OWNER_PID'] == str(os.getpid())
    assert acquire_cmd[-1] == '120'
    assert 'AI_GENERATION_QUEUE_MAX_WAIT_SEC' not in acquire_kwargs['env']
    assert 'AI_GENERATION_QUEUE_MAX_WAIT_SEC="$queue_wait"' in acquire_cmd[2]
    release_cmd, _release_kwargs = queue_calls[1]
    assert '_ai_generation_queue_leave' in release_cmd[2]
    assert release_cmd[-1] == 'queue-token'


def test_periodic_radio_queue_preserves_short_wait_and_rechecks_stop(monkeypatch, tmp_path):
    import docich.trading.soren_output as soren_output
    root = tmp_path / 'soren'
    root.mkdir()
    (root / 'eloop_lib.sh').write_text(
        '_ai_generation_queue_max_wait_sec() { printf \'7\\n\'; }\n'
        '_ai_generation_queue_enter() {\n'
        '  printf \'%s\\n\' "$AI_GENERATION_QUEUE_MAX_WAIT_SEC" > wait.out\n'
        '  mkdir -p tmp; touch tmp/stop\n'
        '  AI_GENERATION_QUEUE_LAST_TOKEN=\'fake-token\'; return 0\n'
        '}\n'
        '_ai_generation_queue_leave() { printf \'%s|%s\\n\' "$1" "$2" > leave.out; return 0; }\n')
    monkeypatch.setattr(soren_output, 'resolve_soren_root', lambda g: root)

    with pytest.raises(worker.SceneError) as excinfo:
        worker._acquire_radio_generation_slot(object(), 30)

    assert excinfo.value.reason == 'disabled'
    assert (root / 'wait.out').read_text().strip() == '7'
    assert (root / 'leave.out').read_text().strip() == 'fake-token|RADIO:hanjuku-commentary'


@pytest.mark.parametrize('rc,reason', [(3, 'disabled'), (92, 'queue_giveup')])
def test_periodic_direct_gate_or_queue_failure_happens_before_billing(
        monkeypatch, tmp_path, rc, reason):
    from docich import ai_generate
    import docich.trading.soren_output as soren_output
    root = tmp_path / 'soren'
    root.mkdir()
    (root / 'eloop_lib.sh').write_text('# test fixture\n')
    called = []

    monkeypatch.setenv('HANJUKU_PERIODIC_AGENTS', DIRECT_DEFAULT)
    monkeypatch.setattr(soren_output, 'resolve_soren_root', lambda g: root)
    monkeypatch.setattr(worker.subprocess, 'run',
                        lambda *args, **kwargs: SimpleNamespace(
                            returncode=rc, stdout='', stderr=''))
    monkeypatch.setattr(ai_generate, 'run_prompt',
                        lambda *args, **kwargs: called.append(args) or None)

    with pytest.raises(worker.SceneError) as excinfo:
        worker.generate_periodic_prompt(object(), tmp_path, 'prompt', 30)
    assert excinfo.value.reason == reason
    assert called == []


def test_periodic_legacy_chain_still_uses_existing_shell_path(monkeypatch, tmp_path):
    called = []
    monkeypatch.setenv('HANJUKU_PERIODIC_AGENTS', 'opencode-go:deepseek-v4.1-flash')
    monkeypatch.setattr(worker, 'generate_prompt',
                        lambda *args: called.append(args) or ('legacy', 'RADIO_AGENTS'))

    assert worker.generate_periodic_prompt(object(), tmp_path, 'prompt', 30) == ('legacy', 'RADIO_AGENTS')
    assert len(called) == 1
