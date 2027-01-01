"""The picture that answers a short press is read without starting ffmpeg."""
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from docich import x11_capture
from docich.actions import Action
from docich.adapters import retroarch
from docich.hanjuku_speedrun.hanjuku_pixels import read_png

NATIVE = {'display': ':7', 'window': '42', 'width': 2, 'height': 2}
BGRX = bytes([3, 2, 1, 0, 6, 5, 4, 255, 9, 8, 7, 0, 12, 11, 10, 9])


def _adapter(monkeypatch, game='hanjuku-speedrun', answer=True):
    adapter = object.__new__(retroarch.RetroArchAdapter)
    log, clock = [], [100.0]

    def sleep(seconds):
        log.append(('sleep', round(seconds, 3)))
        clock[0] += seconds

    keys = SimpleNamespace(
        tap=lambda *_: None, tap_seq=lambda *_: None,
        hold_in_background=lambda *_: SimpleNamespace(cancel=lambda *, release: None))
    adapter.ctx = SimpleNamespace(xkit=keys, game=SimpleNamespace(name=game))
    monkeypatch.setattr(adapter, '_ensure_focus', lambda: None)
    monkeypatch.setattr(adapter, '_resolved_buttons', lambda: {b: (b, b) for b in 'ablr'})
    monkeypatch.setattr(retroarch, 'time', SimpleNamespace(sleep=sleep, monotonic=lambda: clock[0]))
    monkeypatch.setattr(retroarch, 'capture_window', lambda *args: log.append(args) or answer)
    return adapter, log, clock


@pytest.mark.parametrize('press', [
    Action(type='pad', buttons=['a'], hold_ms=67),
    Action(type='tap_seq', buttons=['a'], hold_ms=50, gap_ms=50, count=4),
])
def test_a_short_press_is_answered_once_after_the_screen_settled(monkeypatch, tmp_path, press):
    adapter, log, clock = _adapter(monkeypatch)
    adapter._act(press)
    clock[0] += 0.05
    assert adapter._captured_after_press(NATIVE, tmp_path / 'latest.png')
    assert log == [('sleep', 0.1), (':7', '42', 2, 2, tmp_path / 'latest.png')]
    # The next reading waits for something: it keeps the ordinary pace.
    assert not adapter._captured_after_press(NATIVE, tmp_path / 'latest.png')
    assert len(log) == 2


def test_no_extra_wait_once_the_settle_time_has_passed(monkeypatch, tmp_path):
    adapter, log, clock = _adapter(monkeypatch)
    adapter._act(Action(type='pad', buttons=['a'], hold_ms=67))
    clock[0] += 1
    adapter._captured_after_press(NATIVE, tmp_path / 'latest.png')
    assert log[0] == ('sleep', 0.0)


@pytest.mark.parametrize('game, press', [
    ('hanjuku-hero', Action(type='pad', buttons=['a'], hold_ms=67)),
    ('hanjuku-speedrun', Action(type='pad', buttons=['a'], hold_ms=1000)),
    ('hanjuku-speedrun', Action(type='pad', buttons=['b'], hold_ms=1000)),
    ('hanjuku-speedrun', Action(type='pad', buttons=['l', 'r'], hold_ms=2000)),
])
def test_everything_else_keeps_ffmpeg(monkeypatch, tmp_path, game, press):
    adapter, log, _clock = _adapter(monkeypatch, game)
    adapter._act(press)
    log.clear()
    assert not adapter._captured_after_press(NATIVE, tmp_path / 'latest.png')
    assert log == []


def test_a_long_hold_after_a_press_cancels_the_direct_reading(monkeypatch, tmp_path):
    adapter, _log, _clock = _adapter(monkeypatch)
    adapter._act(Action(type='pad', buttons=['a'], hold_ms=67))
    adapter._act(Action(type='pad', buttons=['a'], hold_ms=1000))
    assert not adapter._captured_after_press(NATIVE, tmp_path / 'latest.png')


def test_a_failed_write_falls_back(monkeypatch, tmp_path):
    adapter, _log, _clock = _adapter(monkeypatch)

    def broken(*_):
        raise OSError('disk')

    monkeypatch.setattr(retroarch, 'capture_window', broken)
    adapter._act(Action(type='pad', buttons=['a'], hold_ms=67))
    assert not adapter._captured_after_press(NATIVE, tmp_path / 'latest.png')


def test_a_hold_until_the_command_box_keeps_ffmpeg(monkeypatch, tmp_path):
    adapter, _log, _clock = _adapter(monkeypatch)
    monkeypatch.setattr(retroarch, 'hold_until_command', lambda *_: 4000)
    adapter._act(Action(type='pad', buttons=['a'], hold_ms=67))
    adapter._act(Action(type='pad', buttons=['a'], hold_ms=500, until='command'), NATIVE)
    assert not adapter._captured_after_press(NATIVE, tmp_path / 'latest.png')


@pytest.mark.parametrize('answer, direct', [(True, True), (False, False)])
def test_observe_uses_the_direct_picture_or_ffmpeg(monkeypatch, tmp_path, answer, direct):
    adapter, log, _clock = _adapter(monkeypatch, answer=answer)
    retroarch.time.time = lambda: 1.0
    latest, shots, read = tmp_path / 'screenshots' / 'latest.png', [], []
    source = SimpleNamespace(screenshot=lambda *args, **options: shots.append((args, options)) or latest)
    hotload = SimpleNamespace(enabled=lambda _game: True, runtime_identity=lambda _fence: {},
                              observe=lambda *_args, **_options: {'phase': 'field'})
    frame = SimpleNamespace(resized=lambda: 'frame')
    modules = SimpleNamespace(read_png=lambda path: read.append(path) or frame, consider=lambda *_a, **_k: None)
    adapter.ctx.g = SimpleNamespace(display=None)
    adapter.ctx.fence = SimpleNamespace(generation=1)
    adapter.ctx.state = SimpleNamespace(screenshots_dir=tmp_path)
    adapter.ctx.game.title = 'speedrun'
    for name, value in {'_check_fence': lambda: None, '_runtime_dir': lambda: tmp_path,
                        '_honor_autosave': lambda _dir: None, '_source': lambda: (source, NATIVE)}.items():
        monkeypatch.setattr(adapter, name, value)
    monkeypatch.setattr(retroarch, 'hotload', lambda _game: hotload)
    monkeypatch.setattr(retroarch, 'module', lambda _game, _name: modules)
    monkeypatch.setattr(retroarch, 'input_gate', lambda *_: nullcontext())
    monkeypatch.setattr(retroarch, 'send_ra_cmd', lambda *_args, **_options: 'GET_STATUS PLAYING x')
    adapter._act(Action(type='pad', buttons=['a'], hold_ms=67))
    first = adapter.observe()
    assert first.screenshot == str(latest) and read == [latest]
    assert log[-1] == (':7', '42', 2, 2, latest)
    ffmpeg = ((latest, 2, 2), {'window_id': '42', 'low_latency': True})
    assert shots == ([] if direct else [ffmpeg])
    # The next reading answers no press, so it never tries the direct way.
    adapter.observe()
    assert shots[-1] == ffmpeg and sum(isinstance(x[0], str) and x[0] == ':7' for x in log) == 1


def test_the_png_is_what_the_reader_decodes(monkeypatch, tmp_path):
    monkeypatch.setattr(x11_capture, 'read_window', lambda *_: BGRX)
    path = tmp_path / 'screenshots' / 'latest.png'
    assert x11_capture.capture(':7', '42', 2, 2, path)
    frame = read_png(path)
    assert (frame.width, frame.height) == (2, 2)
    assert bytes(frame.rgb) == bytes(range(1, 13))
    assert [p.name for p in path.parent.iterdir()] == ['latest.png']


def test_an_unreadable_window_leaves_the_old_picture(monkeypatch, tmp_path):
    path = tmp_path / 'latest.png'
    path.write_bytes(b'old')
    monkeypatch.setattr(x11_capture, 'read_window', lambda *_: None)
    assert not x11_capture.capture(':7', '42', 2, 2, path)
    assert path.read_bytes() == b'old'


def test_a_missing_library_or_display_is_not_an_error(monkeypatch):
    assert x11_capture.read_window(':98765', 42, 2, 2, 0.1) is None

    def missing():
        raise OSError('libxcb.so.1')

    monkeypatch.setattr(x11_capture, '_libraries', missing)
    assert x11_capture.read_window(':98765', 42, 2, 2, 0.1) is None
