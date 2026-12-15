"""docich: クリア感想の手動フォールバック (owner 2026-12-16)。

自動のクリア判定はエンディングで「めでたし」を読めることが前提で、本物の
エンディング画面での読み取りはまだ実測できていない。読み逃したときに
オーナー操作で同じ感想を読み上げキューへ入れられるようにする。終了判定
（hanjuku_run.json）には触れない。
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from docich import cli
from docich.hanjuku_narration import TERMINAL_MAX_TEXT, _terminal_delivery_key
from test_hanjuku_chart_bot import Game

IDENTITY = {'game': 'hanjuku-hero', 'runtime_id': 'g41-abcdef01',
            'generation': 41, 'lease_id': 'lease-41'}


def _runtime(root, run=None):
    runtime_dir = root / 'runtimes' / IDENTITY['runtime_id']
    runtime_dir.mkdir(parents=True)
    record = {**IDENTITY, 'terminal_reason': 'game_over', 'observations': 9}
    if run is not None:
        record = run
    (runtime_dir / 'hanjuku_run.json').write_text(json.dumps(record))
    policy = {'chapter': 12, 'gold': 4200,
              'name': {'done': True, 'typed': 'どうし', 'target': 'どうし'}}
    (runtime_dir / 'hanjuku_bot.json').write_text(
        json.dumps({'policy': policy}, ensure_ascii=False), encoding='utf-8')
    (root / 'game_switch.json').write_text(json.dumps(
        {'phase': 'ready', 'active': {'runtime_id': IDENTITY['runtime_id']}}))
    return runtime_dir


def test_dry_run_prints_the_reflection_without_queueing(tmp_path, monkeypatch, capsys):
    runtime_dir = _runtime(tmp_path)
    monkeypatch.setattr('docich.trading.soren_output.enqueue_hanjuku_terminal',
                        lambda *a, **k: pytest.fail('dry-run must not queue audio'))

    assert cli.cmd_hanjuku_announce_clear(SimpleNamespace(state_dir=tmp_path),
                                          dry_run=True) == 0

    out = capsys.readouterr().out
    assert out.startswith('やりました！') and 'めでたし' in out and '第12話' in out
    assert not (runtime_dir / 'hanjuku_events.jsonl').exists()


def test_the_reflection_is_queued_once_on_its_own_key_and_the_verdict_is_untouched(
        tmp_path, monkeypatch):
    runtime_dir = _runtime(tmp_path)
    before = (runtime_dir / 'hanjuku_run.json').read_text()
    monkeypatch.setattr('docich.config.load_game', lambda *a: Game(speaker='voice-1'))
    sent = []
    monkeypatch.setattr('docich.trading.soren_output.enqueue_hanjuku_terminal',
                        lambda g, text, **k: sent.append((text, k)) or {'ok': True,
                                                                        'dedup': False})

    assert cli.cmd_hanjuku_announce_clear(SimpleNamespace(state_dir=tmp_path),
                                          runtime=IDENTITY['runtime_id']) == 0

    (text, kwargs), = sent
    assert 'めでたし' in text and len(text) <= TERMINAL_MAX_TEXT
    assert kwargs['speaker'] == 'voice-1'
    key = kwargs['delivery_key']
    assert key.startswith('hanjuku-terminal:')
    # A game-over recap already sent for this run must not swallow the clear.
    assert key != _terminal_delivery_key(IDENTITY)
    assert (runtime_dir / 'hanjuku_run.json').read_text() == before
    event = json.loads((runtime_dir / 'hanjuku_events.jsonl').read_text().splitlines()[-1])
    assert event['event'] == 'clear_announced_by_operator'
    assert event['delivery_key'] == key


def test_a_foreign_runtime_is_refused(tmp_path, monkeypatch):
    _runtime(tmp_path, run={**IDENTITY, 'game': 'nethack'})
    monkeypatch.setattr('docich.trading.soren_output.enqueue_hanjuku_terminal',
                        lambda *a, **k: pytest.fail('a foreign runtime must not be spoken'))

    with pytest.raises(cli.CliError):
        cli.cmd_hanjuku_announce_clear(SimpleNamespace(state_dir=tmp_path))
