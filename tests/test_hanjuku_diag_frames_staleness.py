"""docich#6043: incidents must not carry another episode's diag frames."""
import os
from pathlib import Path

from docich.hanjuku import month_audit as A


def _frame(directory, epoch_ms, kind='text', buttons='a'):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f'{epoch_ms:013d}-{kind}-{buttons}.png'
    path.write_bytes(b'png')
    return path


def test_frames_older_than_the_window_are_dropped(tmp_path):
    runtime = Path(tmp_path)
    source = runtime / A.DIAG_FRAME_DIR
    _frame(source, 1_000_000_000_000)      # hours before the incident
    _frame(source, 1_000_000_500_000)

    diag = A._preserve_diag_frames(runtime, 'inc1', now=1_000_100_000.0)

    assert diag is None
    assert not (runtime / A.DIAG_PRESERVE_DIR / 'inc1').exists()


def test_recent_frames_are_still_kept(tmp_path):
    runtime = Path(tmp_path)
    source = runtime / A.DIAG_FRAME_DIR
    now = 1_000_100_000.0
    _frame(source, int(now * 1000) - 30_000)
    _frame(source, int(now * 1000) - 10_000)

    diag = A._preserve_diag_frames(runtime, 'inc2', now=now)

    assert diag['count'] == 2
    assert diag['last'].endswith('-text-a.png')


def test_without_now_the_old_behaviour_is_kept(tmp_path):
    runtime = Path(tmp_path)
    source = runtime / A.DIAG_FRAME_DIR
    _frame(source, 1_000_000_000_000)

    diag = A._preserve_diag_frames(runtime, 'inc3')

    assert diag['count'] == 1
