from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SERVICE = ROOT / "scripts" / "systemd" / "docich-ohlcv-daily.service"
TIMER = ROOT / "scripts" / "systemd" / "docich-ohlcv-daily.timer"


def test_ohlcv_daily_service_is_bounded_public_data_oneshot():
    text = SERVICE.read_text(encoding="utf-8")
    assert "Type=oneshot" in text
    assert "After=network-online.target" in text
    assert "Wants=network-online.target" in text
    assert "WorkingDirectory=__DOCICH_ROOT__" in text
    assert "Environment=PYTHONPATH=__DOCICH_ROOT__/src" in text
    assert (
        "ExecStart=__DOCICH_ROOT__/.venv-trading/bin/python3 -m docich.trading.ohlcv_daily "
        "--config __DOCICH_ROOT__/config/docich.soren-live.toml"
    ) in text
    assert "UMask=0077" in text
    assert "TimeoutStartSec=3600" in text
    assert "NoNewPrivileges=true" in text
    assert "PrivateTmp=true" in text
    assert "Restart=" not in text
    for forbidden in ("API_KEY=", "TOKEN=", "SECRET=", "PASSWORD=", "privateGet"):
        assert forbidden not in text


def test_ohlcv_daily_timer_runs_at_0915_jst_after_previous_utc_day_close():
    text = TIMER.read_text(encoding="utf-8")
    assert "OnCalendar=*-*-* 09:15:00 Asia/Tokyo" in text
    assert "00:15 UTC" in text
    assert "Persistent=true" in text
    assert "AccuracySec=1min" in text
    assert "Unit=docich-ohlcv-daily.service" in text
    assert "WantedBy=timers.target" in text


def test_systemd_readme_documents_the_ohlcv_units_without_a_gate():
    text = (ROOT / "scripts" / "systemd" / "README.md").read_text(encoding="utf-8")
    assert "docich-ohlcv-daily.service" in text
    assert "docich-ohlcv-daily.timer" in text
    assert "09:15 JST" in text
    assert "365日" in text
    assert "ゲート" in text
    assert "systemctl --user enable --now docich-ohlcv-daily.timer" in text
