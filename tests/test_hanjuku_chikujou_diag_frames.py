"""docich#5990: a month that ends with an untried castle row keeps its frames."""
from pathlib import Path

from docich.hanjuku import month_audit as A


def _runtime(tmp_path):
    runtime = tmp_path / 'run'
    (runtime / A.DIAG_FRAME_DIR).mkdir(parents=True)
    return runtime


def _frame(runtime, name, payload=b'png'):
    (runtime / A.DIAG_FRAME_DIR / name).write_bytes(payload)


def test_the_ended_month_keeps_the_scan_frames(tmp_path):
    runtime = _runtime(tmp_path)
    for offset in range(5):
        _frame(runtime, f'{1796000000000 + offset * 1000}-text-a.png')
    diag = A._preserve_diag_frames(runtime, 'inc-5990', since=1795999999.0,
                                   newest=True, limit=30)
    assert diag is not None
    assert diag['count'] == 5
    kept = list((runtime / A.DIAG_PRESERVE_DIR / 'inc-5990').iterdir())
    assert len(kept) == 5


def test_no_frames_stays_absent(tmp_path):
    runtime = _runtime(tmp_path)
    assert A._preserve_diag_frames(runtime, 'inc-5990', since=1795999999.0) is None
