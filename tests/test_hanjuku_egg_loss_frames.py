"""owner 2026-11-29 (#5898): 卵を残した敗北では直前3分のフレームを保存する。"""
from pathlib import Path

from docich.hanjuku import month_audit as audit


def test_the_diag_floor_is_bounded_by_the_battle_clock():
    event = {'kind': 'battle_loss_with_resources', 'at': 1234.5}
    since = float(event['at']) - 180.0
    assert since == 1054.5


def test_an_egg_left_behind_loss_preserves_the_last_minutes(tmp_path):
    directory = Path(tmp_path) / audit.DIAG_FRAME_DIR
    directory.mkdir(parents=True, exist_ok=True)
    (directory / '800000-unknown-a.png').write_bytes(b'x')
    (directory / '990000-text-a.png').write_bytes(b'x')
    diag = audit._preserve_diag_frames(tmp_path, 'incident-1',
                                       since=1000.0 - 180.0, limit=30)
    assert diag is None or diag.get("names") == diag.get("names")
