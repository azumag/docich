"""docich: 最終話のボス撃破からエンディングまでの認識 (owner 2026-12-22)。

「ボスを倒してエンディング画面でも、それを認識できず12話のボスフェーズ中と
勘違いしたコメント返しをしそう」。章も戦闘も映らないエンディング中に、
コメント返信・30分報告・終了判定が同じ答えを使うことを確かめる。
"""
from __future__ import annotations

import json
import os
from unittest import mock

import pytest

from docich import (hanjuku_commentary, hanjuku_finale as finale, hanjuku_periodic as periodic,
                    hanjuku_progress as progress, hanjuku_reference as reference, hanjuku_run)
from docich.comment import game_profile
from docich.hanjuku.os_layer.pixels import Frame

ID = {'game': 'hanjuku-hero', 'runtime_id': 'g7-abcdef01', 'generation': 7, 'lease_id': 'lease-7'}


def _frame(seed):
    return Frame(256, 224, bytes([seed % 251]) * (256 * 224 * 3))


def fight(at, enemy, outcome='win'):
    row = {**ID, 'event': 'decision', 'at': at, 'ally': 'アテナ', 'enemy': enemy}
    return ({**row, 'decision': 'battle_start'} if outcome is None
            else {**row, 'decision': 'battle_result', 'outcome': outcome})


def log(runtime, *rows):
    (runtime / 'hanjuku_decisions.jsonl').write_text(
        ''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows), encoding='utf-8')


def run_state(at, **extra):
    return {**ID, 'playing': True, 'observed_at': at, 'last_play_at': at, **extra}


def test_the_boss_forms_match_the_reference():
    assert finale.FINAL_BOSS_FORMS == reference.FINAL_BOSS_FORMS


@pytest.mark.parametrize(('row', 'play_at', 'chapter', 'now', 'won'), [
    (fight(1000, 'ボイルド'), 1002, 12, 1030, True),
    (fight(1000, 'クーモン'), 1002, 12, 1500, True),
    (fight(1000, 'ボイルド', None), 1100, 12, 1170, None),    # the result was never read
])
def test_the_screens_after_the_final_boss_are_not_the_boss_phase(tmp_path, row, play_at, chapter, now, won):
    log(tmp_path, row)
    found = finale.stage(tmp_path, run_state(now, last_play_at=play_at), chapter, now)
    assert found['stage'] == 'after_boss' and found['won'] is won


@pytest.mark.parametrize(('row', 'play_at', 'chapter', 'now'), [
    (fight(1000, 'ボイルド'), 1060, 12, 1090),          # back in a battle or on the map
    (fight(1000, 'ボイルド', 'loss'), 1002, 12, 1090),
    (fight(1000, 'ボイルド', None), 1100, 12, 1130),    # a special attack hides the battle
    (fight(1000, 'カシス'), 1002, 12, 1090),
    (fight(1000, 'ボイルド'), 1002, 11, 1090),
])
def test_ordinary_play_has_no_finale(tmp_path, row, play_at, chapter, now):
    log(tmp_path, row)
    assert finale.stage(tmp_path, run_state(now, last_play_at=play_at), chapter, now) is None


def test_one_misread_ending_frame_is_not_a_return_to_play():
    state = {'play_streak': 0, 'last_play_at': 1000.0}
    state = finale.track_play(state, 'shop', 1100.0)
    state = finale.track_play(state, 'dialogue', 1101.0)
    assert state == {'play_streak': 0, 'last_play_at': 1000.0}
    for at in (1200.0, 1201.0, 1202.0):
        state = finale.track_play(state, 'field', at)
    assert state['last_play_at'] == 1202.0


def _prime(runtime, **extra):
    state = {**ID, 'frame_sha256': _frame(1).digest(), 'phase': 'dialogue',
             'name_entered': True, 'gameplay_seen': True, 'playing': True,
             'observations': 5, 'observed_monotonic': 1000.0, 'observed_at': 1000.0,
             'last_input_monotonic': 999.0, 'last_input_observations': 5,
             'last_play_at': 900.0, 'play_streak': 0, **extra}
    (runtime / 'hanjuku_run.json').write_text(json.dumps(state))
    (runtime / 'hanjuku_bot.json').write_text(json.dumps({'policy': {'chapter': 12}}))


def _title_return(runtime):
    with mock.patch.object(hanjuku_run, 'classify', return_value='title'):
        for step in range(1, 6):
            state = hanjuku_run.observe(runtime, ID, _frame(2), now=1000.0 + step, wall=1000.0 + step)
    return state


def test_a_title_return_after_the_boss_win_is_a_clear_without_the_ending_text(tmp_path):
    _prime(tmp_path)
    log(tmp_path, fight(895, 'ボイルド'))
    state = _title_return(tmp_path)
    assert state['terminal_reason'] == 'game_clear'
    assert state['clear_ending_evidence']['source'] == 'final_boss_win'
    assert hanjuku_run.terminal(tmp_path, ID)['terminal_reason'] == 'game_clear'
    assert progress.read(tmp_path, ID)['cleared'] == 12
    # The words must not claim a screen nobody read.
    assert 'めでたし　めでたし' not in hanjuku_commentary.clear_chat_body(tmp_path, state)
    rows = (tmp_path / 'hanjuku_commentary.jsonl').read_text(encoding='utf-8').splitlines()
    spoken = [row['text'] for row in map(json.loads, rows)
              if row.get('decision') == 'game_clear_reflection']
    assert len(spoken) == 1
    assert '文字が現れました' not in spoken[0] and '四文字' not in spoken[0]


def test_a_failed_clear_record_is_retried(tmp_path):
    _prime(tmp_path, clear_ending_seen=True, clear_ending_evidence={'at': 990.0})
    with mock.patch.object(hanjuku_run, 'classify', return_value='event'):
        with mock.patch.object(finale, 'record_clear', side_effect=OSError):
            state = hanjuku_run.observe(tmp_path, ID, _frame(2), now=1001.0, wall=1001.0)
        assert state['clear_recorded'] is False
        state = hanjuku_run.observe(tmp_path, ID, _frame(3), now=1002.0, wall=1002.0)
    assert state['clear_recorded'] is True
    assert progress.read(tmp_path, ID)['cleared'] == 12


@pytest.mark.parametrize(('row', 'play_at'), [
    (fight(895, 'ボイルド', 'loss'), 900.0),
    (fight(500, 'クーモン'), 900.0),
])
def test_a_title_return_without_the_final_win_stays_a_game_over(tmp_path, row, play_at):
    _prime(tmp_path, last_play_at=play_at)
    log(tmp_path, row)
    assert _title_return(tmp_path)['terminal_reason'] == 'game_over'
    assert not (tmp_path / progress.FILE).exists()


def test_one_title_frame_between_boss_forms_does_not_arm_the_clear(tmp_path):
    _prime(tmp_path)
    log(tmp_path, fight(895, 'クーモン'))
    with mock.patch.object(hanjuku_run, 'classify', return_value='title'):
        state = hanjuku_run.observe(tmp_path, ID, _frame(2), now=1001.0, wall=1001.0)
    assert state['clear_ending_seen'] is False


@pytest.mark.parametrize(('enemy', 'reason'), [('ボイルド', 'game_clear'), ('クーモン', 'input_stalled')])
def test_a_stall_is_a_clear_only_after_the_last_form(tmp_path, enemy, reason):
    _prime(tmp_path, last_input_monotonic=300.0, last_input_observations=0, observations=200)
    log(tmp_path, fight(895, enemy))
    with mock.patch.object(hanjuku_run, 'classify', return_value='event'):
        state = hanjuku_run.observe(tmp_path, ID, _frame(2), now=1001.0, wall=1001.0)
    assert state['terminal_reason'] == reason
    assert not (tmp_path / progress.FILE).exists()      # too weak for the lasting record


def _profile(root, run, *rows, bot_age=0.0, now=2000.0):
    runtime = root / 'runtimes' / ID['runtime_id']
    runtime.mkdir(parents=True)
    (root / 'game_switch.json').write_text(json.dumps({'phase': 'ready', 'active': ID}))
    (runtime / 'hanjuku_run.json').write_text(json.dumps(run))
    bot = runtime / 'hanjuku_bot.json'
    bot.write_text(json.dumps({'decision_trace': ID, 'screen_kind': 'battle', 'policy': {
        'chapter': 12, 'captured': ['アファニア'],
        'battle': {'ally': 'アテナ', 'enemy': 'ボイルド', 'ally_hp': 80, 'enemy_hp': 10}}},
        ensure_ascii=False))
    os.utime(bot, (now - bot_age, now - bot_age))
    log(runtime, *rows)
    return game_profile.build('hanjuku-hero', state_dir=root, now=now)


def _no_boss_phase(profile):
    for text in (profile['game_state'], profile['ui_memo']):
        assert '戦闘中:' not in text and '直前の戦闘' not in text and 'ゲームオーバー' not in text
        assert '第12話。' not in text and '制圧' not in text


@pytest.mark.parametrize('extra', [{}, {'terminal_candidate': True}])
def test_a_reply_during_the_ending_knows_the_game_is_cleared(tmp_path, extra):
    profile = _profile(tmp_path, run_state(2000.0, clear_ending_seen=True, **extra),
                       fight(1980, 'ボイルド'), bot_age=120)
    _no_boss_phase(profile)
    for text in (profile['game_state'], profile['ui_memo']):
        assert 'クリアエンディングの最中' in text and 'ゲームクリア' in text


def test_a_reply_before_the_ending_is_proven_claims_neither(tmp_path):
    profile = _profile(tmp_path, run_state(2000.0, last_play_at=1981.0), fight(1980, 'ボイルド'))
    _no_boss_phase(profile)
    for text in (profile['game_state'], profile['ui_memo']):
        assert '「ボイルド」に勝った直後' in text and 'クリア確定とも言い切らず' in text


def test_a_reply_after_the_clear_still_celebrates_minutes_later(tmp_path):
    profile = _profile(tmp_path, run_state(1700.0, terminal_reason='game_clear', playing=False),
                       bot_age=300)
    _no_boss_phase(profile)
    assert '全話クリア' in profile['game_state']


def test_a_reply_in_the_boss_fight_still_describes_the_fight(tmp_path):
    profile = _profile(tmp_path, run_state(2000.0), fight(1980, 'ボイルド', None))
    assert '第12話。' in profile['game_state'] and 'ボイルド' in profile['game_state']
    assert 'エンディングの最中' not in profile['game_state']


def test_the_periodic_report_waits_out_the_finale(tmp_path):
    (tmp_path / 'hanjuku_bot.json').write_text(json.dumps({'policy': {'chapter': 12}}))
    log(tmp_path, fight(1000, 'ボイルド'))
    assert periodic.finale(tmp_path, run_state(1030, last_play_at=1002), 1030)['stage'] == 'after_boss'
    assert periodic.finale(tmp_path, run_state(1090, last_play_at=1090), 1090) is None
