"""docich: めでたし検出の実画面検証とフォールバック (2026-12-16)。

owner 2026-12-16: 「めでたしの検出が本当に動くか確認してほしいのと、フォールバック手段もほしい」。

実ROMの新規ゲーム起動を上限付きで走らせて全フレームを実パーサで読むと、
「めでたし」が読めたのはエンディングではなく、名前入力前のオープニング
（だいじん「めでたし めでたしと……」, phase concert）だった。文字だけでは
クリアの証拠にならないので、この run でゲームプレイを観測した後、かつ
bot の記憶が第12話のときだけクリアの印を付ける。

フォールバック: クリアの印の後、エンディング側の画面（タイトル・暗転・
イベント・会話など）で入力停滞・画面停滞になったら、そのまま停滞扱いに
せずクリアとして終える。停滞の証拠は terminal() で検証し直す。
"""
from __future__ import annotations

import json
from pathlib import Path
from unittest import mock

import pytest

from docich import hanjuku_run
from docich.adapters.base import AdapterError
from docich.hanjuku.os_layer.pixels import Frame
from docich.hanjuku_pixels import read_png
from docich.hanjuku_screen import parse

OPENING = Path(__file__).parent / 'fixtures' / 'hanjuku' / 'new-game-opening-medetashi.png'
IDENTITY = {'game': 'hanjuku-hero', 'runtime_id': 'g999-abcdef01',
            'generation': 999, 'lease_id': 'lease-clear'}


def _frame(seed: int) -> Frame:
    return Frame(256, 224, bytes([seed % 251]) * (256 * 224 * 3))


def _bot(runtime: Path, chapter) -> None:
    (runtime / 'hanjuku_bot.json').write_text(
        json.dumps({'policy': {'chapter': chapter}}), encoding='utf-8')


def _prime(runtime: Path, **extra) -> dict:
    state = {**IDENTITY, 'frame_sha256': _frame(1).digest(), 'phase': 'dialogue',
             'name_entered': True, 'gameplay_seen': True, 'playing': True,
             'observations': 5, 'observed_monotonic': 1000.0, 'observed_at': 1000.0,
             'last_input_monotonic': 999.0, 'last_input_observations': 5}
    state.update(extra)
    (runtime / 'hanjuku_run.json').write_text(json.dumps(state))
    return state


def _accepted(runtime: Path, **extra) -> dict:
    """A run whose ending read was already accepted (final chapter, after play)."""
    return _prime(runtime, clear_ending_seen=True,
                  clear_ending_evidence={'at': 990.0, 'phase': 'event', 'chapter': 12,
                                         'frame_sha256': _frame(9).digest(),
                                         'text': 'めでたし　めでたし', 'frame': None},
                  **extra)


def _input_idle(**extra) -> dict:
    # 701 s and 200 observations without an input: input_stalled is due.
    return {'last_input_monotonic': 300.0, 'last_input_observations': 0,
            'observations': 200, **extra}


def test_the_real_opening_frame_reads_medetashi_in_a_scanned_phase():
    frame = read_png(OPENING)
    assert 'めでたし' in (parse(frame).text or '')
    assert hanjuku_run.classify(frame) in hanjuku_run.CLEAR_SCAN_PHASES


def test_the_new_game_opening_never_arms_the_clear(tmp_path):
    # Fresh boot: no gameplay yet in this run (the opening precedes name entry).
    state = hanjuku_run.observe(tmp_path, IDENTITY, read_png(OPENING),
                                now=1000.0, wall=1000.0)
    assert state['clear_ending_seen'] is False
    assert state['clear_ending_evidence'] is None
    assert state['clear_text_ignored']['reason'] == 'before_gameplay'
    assert not (tmp_path / 'hanjuku_frames' / hanjuku_run.CLEAR_FRAME).exists()


def test_a_read_outside_the_final_chapter_is_ignored(tmp_path):
    _prime(tmp_path)
    _bot(tmp_path, 11)
    state = hanjuku_run.observe(tmp_path, IDENTITY, read_png(OPENING),
                                now=1001.0, wall=1001.0)
    assert state['clear_ending_seen'] is False
    assert state['clear_text_ignored']['reason'] == 'not_final_chapter'
    assert state['clear_text_ignored']['chapter'] == 11


def test_an_unknown_chapter_does_not_arm_the_clear(tmp_path):
    _prime(tmp_path)
    state = hanjuku_run.observe(tmp_path, IDENTITY, read_png(OPENING),
                                now=1001.0, wall=1001.0)
    assert state['clear_ending_seen'] is False
    assert state['clear_text_ignored']['chapter'] is None


def test_a_final_chapter_read_after_gameplay_arms_the_clear_and_keeps_the_frame(tmp_path):
    _prime(tmp_path)
    _bot(tmp_path, 12)
    state = hanjuku_run.observe(tmp_path, IDENTITY, read_png(OPENING),
                                now=1001.0, wall=1001.0)
    assert state['clear_ending_seen'] is True
    evidence = state['clear_ending_evidence']
    assert evidence['chapter'] == 12 and 'めでたし' in evidence['text']
    assert evidence['frame'] == hanjuku_run.CLEAR_FRAME
    assert (tmp_path / 'hanjuku_frames' / hanjuku_run.CLEAR_FRAME).is_file()
    assert state['terminal_reason'] is None
    # Sticky: the evidence survives the next observation.
    with mock.patch.object(hanjuku_run, 'classify', return_value='transition'):
        state = hanjuku_run.observe(tmp_path, IDENTITY, _frame(4), now=1002.0, wall=1002.0)
    assert state['clear_ending_seen'] is True
    assert state['clear_ending_evidence'] == evidence


def test_an_input_stall_on_the_ending_after_the_read_ends_as_a_clear(tmp_path):
    _accepted(tmp_path, **_input_idle())
    _bot(tmp_path, 12)
    with mock.patch.object(hanjuku_run, 'classify', return_value='event'):
        state = hanjuku_run.observe(tmp_path, IDENTITY, _frame(2), now=1001.0, wall=1001.0)
    assert state['terminal_reason'] == 'game_clear'
    assert state['terminal_evidence'] == hanjuku_run.CLEAR_STALL_EVIDENCE
    assert state['clear_stall_reason'] == 'input_stalled'
    assert hanjuku_run.terminal(tmp_path, IDENTITY)['terminal_reason'] == 'game_clear'
    # The long clear reflection is queued, not a game-over recap.
    rows = [json.loads(line) for line in
            (tmp_path / 'hanjuku_commentary.jsonl').read_text(encoding='utf-8').splitlines()]
    assert rows[-1]['decision'] == 'game_clear_reflection'
    assert rows[-1]['terminal_recap'] is True and 'めでたし' in rows[-1]['text']


def test_a_frozen_ending_screen_after_the_read_ends_as_a_clear(tmp_path):
    digest = _frame(3).digest()
    _accepted(tmp_path, frame_sha256=digest, recent_frame_sha256=[digest],
              unchanged_since=600.0, phase='transition')
    with mock.patch.object(hanjuku_run, 'classify', return_value='transition'), \
            mock.patch('docich.hanjuku.fault_issue.note_fault'):
        state = hanjuku_run.observe(tmp_path, IDENTITY, _frame(3), now=1001.0, wall=1001.0)
    assert state['terminal_reason'] == 'game_clear'
    assert state['clear_stall_reason'] == 'screen_stalled'
    assert hanjuku_run.terminal(tmp_path, IDENTITY)['terminal_evidence'] == \
        hanjuku_run.CLEAR_STALL_EVIDENCE


@pytest.mark.parametrize('phase', ['field', 'field_menu', 'battle', 'shop'])
def test_a_stall_on_a_gameplay_screen_stays_a_stall(tmp_path, phase):
    _accepted(tmp_path, **_input_idle())
    with mock.patch.object(hanjuku_run, 'classify', return_value=phase):
        state = hanjuku_run.observe(tmp_path, IDENTITY, _frame(2), now=1001.0, wall=1001.0)
    assert state['terminal_reason'] == 'input_stalled'
    assert state['clear_stall_reason'] is None


def test_a_stall_without_an_accepted_read_stays_a_stall(tmp_path):
    _prime(tmp_path, **_input_idle())
    with mock.patch.object(hanjuku_run, 'classify', return_value='event'), \
            mock.patch('docich.hanjuku_screen.parse', return_value=mock.Mock(text='')):
        state = hanjuku_run.observe(tmp_path, IDENTITY, _frame(2), now=1001.0, wall=1001.0)
    assert state['terminal_reason'] == 'input_stalled'
    assert state['terminal_evidence'] == 'no_input_sent_while_observing'


def test_terminal_rejects_a_clear_stall_whose_stall_proof_does_not_hold(tmp_path):
    _accepted(tmp_path, **_input_idle())
    with mock.patch.object(hanjuku_run, 'classify', return_value='event'):
        hanjuku_run.observe(tmp_path, IDENTITY, _frame(2), now=1001.0, wall=1001.0)
    record = json.loads((tmp_path / 'hanjuku_run.json').read_text())
    record['last_input_monotonic'] = 990.0   # an input 11 s ago: no stall
    (tmp_path / 'hanjuku_run.json').write_text(json.dumps(record))
    with pytest.raises(AdapterError):
        hanjuku_run.terminal(tmp_path, IDENTITY)


def test_terminal_rejects_a_clear_without_the_ending_read(tmp_path):
    _accepted(tmp_path, **_input_idle())
    with mock.patch.object(hanjuku_run, 'classify', return_value='event'):
        hanjuku_run.observe(tmp_path, IDENTITY, _frame(2), now=1001.0, wall=1001.0)
    record = json.loads((tmp_path / 'hanjuku_run.json').read_text())
    record['clear_ending_seen'] = False
    (tmp_path / 'hanjuku_run.json').write_text(json.dumps(record))
    with pytest.raises(AdapterError):
        hanjuku_run.terminal(tmp_path, IDENTITY)



def _watch(runtime, phase, wall, count=1, header=None):
    screen = mock.Mock(text='', header=header and dict(zip(('year', 'month'), header)))
    for index in range(count):
        with mock.patch.object(hanjuku_run, 'classify', return_value=phase), \
                mock.patch('docich.hanjuku_screen.parse', return_value=screen):
            state = hanjuku_run.observe(runtime, IDENTITY, _frame(20 + index),
                                        now=wall + index, wall=wall + index)
    return state


def _ended(runtime, month='18-4'):
    _accepted(runtime)
    record = json.loads((runtime / 'hanjuku_run.json').read_text())
    record['clear_ending_evidence']['month'] = month
    (runtime / 'hanjuku_run.json').write_text(json.dumps(record))
    _bot(runtime, 12)


def test_the_accepted_read_keeps_the_month_of_the_ending(tmp_path):
    _prime(tmp_path)
    (tmp_path / 'hanjuku_bot.json').write_text(
        json.dumps({'policy': {'chapter': 12, 'month': '18-4'}}), encoding='utf-8')
    state = hanjuku_run.observe(tmp_path, IDENTITY, read_png(OPENING), now=1001.0, wall=1001.0)
    assert state['clear_ending_evidence']['month'] == '18-4'


def test_the_chapter_starting_over_after_the_ending_ends_as_a_clear(tmp_path):
    """実ROM 3回のクリア (2026-12-23): タイトルへ戻らず13年1月の先発隊選びから始まり直す。"""
    _ended(tmp_path)
    assert _watch(tmp_path, 'shop', 1010.0, 2, (13, 1))['terminal_reason'] is None
    state = _watch(tmp_path, 'shop', 1012.0, 1, (13, 1))
    assert state['terminal_reason'] == 'game_clear'
    assert state['terminal_evidence'] == hanjuku_run.CLEAR_RESTART_EVIDENCE
    assert state['clear_recorded'] is True
    assert hanjuku_run.terminal(tmp_path, IDENTITY)['terminal_reason'] == 'game_clear'

    record = json.loads((tmp_path / 'hanjuku_run.json').read_text())
    for bad in ({'clear_ending_seen': False}, {'clear_ending_evidence': None},
                {'clear_restart_streak': 2}, {'clear_restart_streak': None},
                {'clear_restart_streak': '3'}, {'phase': 'event'}):
        (tmp_path / 'hanjuku_run.json').write_text(json.dumps({**record, **bad}))
        with pytest.raises(AdapterError):
            hanjuku_run.terminal(tmp_path, IDENTITY)


@pytest.mark.parametrize('month,header', [
    ('18-4', (18, 4)), ('18-4', (18, 5)), ('18-4', (19, 1)), ('18-4', None), (None, (13, 1))])
def test_play_going_on_after_a_stray_read_never_ends_the_run(tmp_path, month, header):
    _ended(tmp_path, month)
    assert _watch(tmp_path, 'shop', 1010.0, 5, header)['terminal_reason'] is None


def test_an_earlier_month_without_an_ending_read_never_ends_the_run(tmp_path):
    _prime(tmp_path)
    _bot(tmp_path, 12)
    assert _watch(tmp_path, 'shop', 1010.0, 5, (13, 1))['terminal_reason'] is None
