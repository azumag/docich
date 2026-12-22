"""docich: クリア（めでたし）では達成感たっぷりの長めの感想を読み上げる。

owner 2026-12-15: クリアして「めでたし」になったら、かなり長めに感想を述べる。
それまでは終了時の振り返りはゲームオーバーだけで、クリアでは何も読み上げず、
チャットには「次回は…」と敗戦向けの文面が出るところだった。
"""
from __future__ import annotations

import json
import time
from types import SimpleNamespace

from docich import hanjuku_narration, hanjuku_run
from docich.game_switch import atomic_write_json
from docich.hanjuku_commentary import (
    CLEAR_REFLECTION_LIMIT, clear_reflection_body, recap_body,
    summarize_clear_reflection, summarize_recap)
from docich.hanjuku_narration import TERMINAL_MAX_TEXT
from test_hanjuku_chart_bot import Game, _confirmed_hanjuku_terminal, write_candidates
from test_hanjuku_script import IDENTITY, frame, title_frame

AUDIO_TEXT_LIMIT = 1000


def _decision(**fields):
    return json.dumps({'event': 'decision', **fields}, ensure_ascii=False)


def _write_run(runtime, *, chapter=12, hero='どうし', battles=(), months=('21-12',)):
    policy = {'chapter': chapter, 'gold': 8516,
              'country_general_count': {'count': 14}}
    if hero:
        policy['name'] = {'done': True, 'typed': hero, 'target': hero}
    (runtime / 'hanjuku_bot.json').write_text(
        json.dumps({'policy': policy}, ensure_ascii=False), encoding='utf-8')
    lines = [_decision(decision='month_seen', month=month, chapter=chapter)
             for month in months]
    for ally, enemy, outcome in battles:
        lines.append(_decision(decision='battle_result', ally=ally, enemy=enemy,
                               outcome=outcome, castle='ヘリオポリス', chapter=chapter))
    (runtime / 'hanjuku_decisions.jsonl').write_text('\n'.join(lines) + '\n', encoding='utf-8')


def test_the_clear_reflection_is_long_celebratory_and_grounded(tmp_path):
    _write_run(tmp_path, battles=[
        ('グレイ', 'アテナ', 'win'), ('グレイ', 'ポセイドン', 'win'),
        ('ミモザ', 'コンポート', 'loss'), ('ユイートル', 'ラビオリ', 'win')])

    key, text = summarize_clear_reflection(tmp_path, {'terminal_reason': 'game_clear'})

    assert key == 'game_clear_reflection'
    assert 600 <= len(text) <= CLEAR_REFLECTION_LIMIT < TERMINAL_MAX_TEXT
    assert text.startswith('やりました！')
    assert 'めでたし' in text and '第12話' in text and 'おめでとう' in text
    assert '主人公「どうし」' in text and '21年12月' in text
    assert '3勝1敗' in text and 'グレイ将軍の2勝' in text
    assert 'ユイートル将軍がラビオリを打ち破って' in text
    assert '将軍14人' in text and '資金は8516' in text
    # A clear is never framed as a game over or a plan for "next time".
    assert 'ゲームオーバー' not in text and '次回' not in text
    assert text.endswith('勝利のご報告でした！')


def test_missing_facts_are_left_out_not_guessed(tmp_path):
    text = clear_reflection_body(tmp_path)

    assert 450 <= len(text) <= CLEAR_REFLECTION_LIMIT
    assert '第' not in text and '主人公' not in text
    assert 'をはじめ' not in text and '記録に残る' not in text and '資金' not in text
    assert not any(ch.isdigit() for ch in text)
    assert text.endswith('勝利のご報告でした！')


def test_long_names_and_a_big_log_stay_within_the_audio_limit(tmp_path):
    long = ['ア' * 48, 'イ' * 48, 'ウ' * 48, 'エ' * 48]
    battles = [(long[i % 3], long[3], 'win') for i in range(400)]
    battles += [(long[0], long[3], 'loss')] * 40 + [(long[1], long[3], 'win')]
    _write_run(tmp_path, hero='ながいなまえ', battles=battles,
               months=[f'{y}-{m}' for y in range(1, 22) for m in range(1, 13)])

    text = clear_reflection_body(tmp_path)

    assert len(text) <= CLEAR_REFLECTION_LIMIT
    # The essential celebration and the closing survive the trimming.
    assert text.startswith('やりました！') and 'おめでとう' in text
    assert text.endswith('勝利のご報告でした！')


def test_a_clear_latch_writes_one_reflection_candidate(tmp_path):
    title = title_frame()
    for now in range(4):
        hanjuku_run.observe(tmp_path, IDENTITY, title, now=now, wall=1000 + now)
    run = hanjuku_run.observe(tmp_path, IDENTITY, frame(), now=4, wall=1004)
    atomic_write_json(tmp_path / hanjuku_run.RUN_FILE,
                      {**run, 'name_entered': True, 'gameplay_seen': True,
                       'clear_ending_seen': True})
    _write_run(tmp_path, battles=[('グレイ', 'アテナ', 'win')])
    for now in (6, 7):
        hanjuku_run.observe(tmp_path, IDENTITY, title, now=now, wall=1000 + now)
    run = hanjuku_run.observe(tmp_path, IDENTITY, title, now=8, wall=1008)

    assert run['terminal_reason'] == 'game_clear'
    lines = [json.loads(x) for x in
             (tmp_path / 'hanjuku_commentary.jsonl').read_text().splitlines()]
    recap = [x for x in lines if x.get('terminal_recap')]
    assert len(recap) == 1
    item = recap[0]
    assert item['key'] == 'game_clear_reflection'
    assert item['decision'] == 'game_clear_reflection'
    assert item['runtime_id'] == IDENTITY['runtime_id']
    assert item['text'] == clear_reflection_body(tmp_path)
    assert len(item['text']) <= AUDIO_TEXT_LIMIT
    # The latch returns the old state: never a second reflection.
    hanjuku_run.observe(tmp_path, IDENTITY, title, now=9, wall=1009)
    assert len((tmp_path / 'hanjuku_commentary.jsonl').read_text().splitlines()) == 1


def test_a_game_over_still_writes_the_game_over_recap(tmp_path):
    title = title_frame()
    for now in range(4):
        hanjuku_run.observe(tmp_path, IDENTITY, title, now=now, wall=1000 + now)
    run = hanjuku_run.observe(tmp_path, IDENTITY, frame(), now=4, wall=1004)
    atomic_write_json(tmp_path / hanjuku_run.RUN_FILE,
                      {**run, 'name_entered': True, 'gameplay_seen': True})
    for now in (6, 7):
        hanjuku_run.observe(tmp_path, IDENTITY, title, now=now, wall=1000 + now)
    run = hanjuku_run.observe(tmp_path, IDENTITY, title, now=8, wall=1008)

    assert run['terminal_reason'] == 'game_over'
    item = json.loads((tmp_path / 'hanjuku_commentary.jsonl').read_text().splitlines()[0])
    assert item['key'] == 'game_over_recap'
    assert item['text'] == summarize_recap(tmp_path, run)[1]


def test_the_clear_reflection_is_delivered_at_the_terminal(tmp_path, monkeypatch):
    identity = {'game': 'hanjuku-hero', 'runtime_id': 'g31-clear',
                'generation': 31, 'lease_id': 'lease-31'}
    runtime_dir = tmp_path / 'runtime'
    runtime_dir.mkdir()
    atomic_write_json(runtime_dir / 'hanjuku_run.json',
                      {**identity, 'terminal_reason': 'game_clear'})
    monkeypatch.setattr('docich.agent.fence.read_canonical', lambda _: {'active': identity})
    text = 'やりました！' + 'めでたし。' * 150
    write_candidates(runtime_dir, [{
        'seq': 1, 'at': time.time(), 'key': 'game_clear_reflection', 'text': text,
        'terminal_recap': True, **identity}])
    sent = []

    hanjuku_narration.consider(SimpleNamespace(state_dir=tmp_path), Game(), runtime_dir,
                               terminal=True, enqueue=lambda *a, **k: sent.append((a, k)))

    assert len(sent) == 1
    assert sent[0][0][1] == text
    assert sent[0][1]['context'] == 'hanjuku_terminal'


def test_the_reflection_is_spoken_while_the_fixed_narration_is_off(tmp_path, monkeypatch):
    # 2026-12-23 v2187: production keeps [hanjuku.narration] enabled = false, and
    # the title tick before the clear had already recorded 'disabled'.
    identity = {'game': 'hanjuku-hero', 'runtime_id': 'g31-clear',
                'generation': 31, 'lease_id': 'lease-31'}
    runtime_dir = tmp_path / identity['runtime_id']
    runtime_dir.mkdir()
    run = runtime_dir / 'hanjuku_run.json'
    atomic_write_json(run, {**identity, 'terminal_reason': None, 'terminal_candidate': True})
    monkeypatch.setattr('docich.agent.fence.read_canonical', lambda _: {'active': identity})
    sent = []

    def consider():
        hanjuku_narration.consider(SimpleNamespace(state_dir=tmp_path), Game(enabled=False),
                                   runtime_dir, terminal=True,
                                   enqueue=lambda *a, **k: sent.append(a[1]))

    consider()
    atomic_write_json(run, {**identity, 'terminal_reason': 'game_clear'})
    write_candidates(runtime_dir, [{
        'seq': 1, 'at': time.time(), 'key': 'game_clear_reflection', 'text': 'やりました！',
        'terminal_recap': True, **identity}])
    consider()
    consider()
    assert sent == ['やりました！']


def test_the_game_over_recap_stays_off_with_the_fixed_narration(tmp_path, monkeypatch):
    identity = {'game': 'hanjuku-hero', 'runtime_id': 'g31-over',
                'generation': 31, 'lease_id': 'lease-31'}
    runtime_dir = tmp_path / identity['runtime_id']
    runtime_dir.mkdir()
    atomic_write_json(runtime_dir / 'hanjuku_run.json',
                      {**identity, 'terminal_reason': 'game_over'})
    monkeypatch.setattr('docich.agent.fence.read_canonical', lambda _: {'active': identity})
    write_candidates(runtime_dir, [{
        'seq': 1, 'at': time.time(), 'key': 'game_over_recap', 'text': '振り返りです。',
        'terminal_recap': True, **identity}])
    sent = []
    hanjuku_narration.consider(SimpleNamespace(state_dir=tmp_path), Game(enabled=False),
                               runtime_dir, terminal=True, enqueue=lambda *a, **k: sent.append(a))
    assert sent == []


def test_a_pending_clear_reflection_is_retried_after_the_corner_moves_on(tmp_path, monkeypatch):
    monkeypatch.setattr('docich.config.load_game', lambda *a: Game())
    identity = {'game': 'hanjuku-hero', 'runtime_id': 'g32-clear',
                'generation': 32, 'lease_id': 'lease-32'}
    state_dir = tmp_path / 'state'
    runtime_dir = state_dir / 'runtimes' / identity['runtime_id']
    soren_root = tmp_path / 'soren'
    runtime_dir.mkdir(parents=True)
    soren_root.mkdir()
    atomic_write_json(runtime_dir / 'hanjuku_run.json',
                      {**_confirmed_hanjuku_terminal(identity), 'terminal_reason': 'game_clear'})
    write_candidates(runtime_dir, [{
        'seq': 1, 'at': time.time(), 'key': 'game_clear_reflection',
        'text': 'クリアの感想です。めでたし、めでたし！', 'terminal_recap': True, **identity}])
    monkeypatch.setattr('docich.trading.soren_output.resolve_soren_root', lambda _g: soren_root)
    spoken = []
    monkeypatch.setattr('docich.webui._enqueue_audio_text',
                        lambda _root, text, _source, speaker='', *, delivery_key='':
                        spoken.append(text) or {'ok': True, 'dedup': False})
    g = SimpleNamespace(state_dir=state_dir, repo_root=tmp_path,
                        webui=SimpleNamespace(soren_root=str(soren_root)))

    assert hanjuku_narration.retry_pending_terminal_deliveries(g)

    assert spoken == ['クリアの感想です。めでたし、めでたし！']
    assert not hanjuku_narration.terminal_delivery_pending(runtime_dir, identity)


def test_the_end_of_corner_chat_line_celebrates_a_clear(tmp_path):
    _write_run(tmp_path, battles=[('グレイ', 'アテナ', 'win')])

    body = recap_body(tmp_path, {'terminal_reason': 'game_clear'})

    assert body.startswith('半熟英雄、第12話まで勝ち抜き')
    assert 'めでたし' in body and 'ありがとうございました' in body
    assert '次回' not in body and 'ゲームオーバー' not in body
    # One Twitch chat message, even with the corner's closing sentence.
    assert len((body + '今回の挑戦はここまでです。').encode('utf-8')) <= 430
