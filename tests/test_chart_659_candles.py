"""docich#5228: the chart view carries real OHLC and an opt-in candle render."""
import json

from docich import chart_view
from docich.corner_659 import SCHEMA_VERSION


def _stored(candles):
    return {
        "schema_version": SCHEMA_VERSION,
        "symbol": "USD/JPY",
        "generated_at": 1.0,
        "audio": {"title": "t", "lines": []},
        "commentary": [],
        "signals": [],
        "animation_frames": [{"frame_index": 0, "scheduled_at": 1.0,
                               "symbol": "USD/JPY", "price": 100.0,
                               "commentary": ""}],
        "candles": candles,
    }


def _candles():
    rows = []
    for index in range(5):
        base = 100.0 + index
        rows.append({"timestamp": 60.0 * index, "open": base, "high": base + 1,
                     "low": base - 1, "close": base + 0.5, "volume": 10.0})
    # One missing interval: 4th bar starts two intervals after the 3rd.
    rows[3]["timestamp"] = 60.0 * 4
    rows[4]["timestamp"] = 60.0 * 5
    return rows


def test_candles_carry_open_high_low_close_and_volume():
    payload = chart_view.build_view_payload(_stored(_candles()))
    rows = payload["candles"]
    assert len(rows) == 5
    assert rows[0]["open"] == 100.0 and rows[0]["close"] == 100.5
    assert rows[0]["high"] == 101.0 and rows[0]["low"] == 99.0
    assert rows[0]["volume"] == 10.0


def test_open_falls_back_to_close_when_the_source_has_only_a_close():
    payload = chart_view.build_view_payload(_stored([
        {"timestamp": 0.0, "high": 1.0, "low": 0.0, "close": 0.5},
    ]))
    assert payload["candles"][0]["open"] == 0.5


def test_explicit_null_open_and_volume_fall_back_instead_of_erroring():
    payload = chart_view.build_view_payload(_stored([
        {"timestamp": 0.0, "open": None, "high": 1.0, "low": 0.0,
         "close": 0.5, "volume": None},
    ]))
    row = payload["candles"][0]
    assert row["open"] == 0.5
    assert row["volume"] == 0.0


def _candle_at(timestamp):
    return {"timestamp": timestamp, "open": 1.0, "high": 2.0,
            "low": 0.5, "close": 1.5, "volume": 1.0}


def test_gap_detection_uses_the_lower_median_for_an_even_step_count():
    # docich#6128: steps [60, 120] must use 60 as the base interval, not 120.
    payload = chart_view.build_view_payload(_stored([
        _candle_at(0.0), _candle_at(60.0), _candle_at(180.0),
    ]))
    rows = payload["candles"]
    assert rows[2]["gap_before"] is True
    assert not rows[1]["gap_before"]


def test_gap_detection_marks_every_gap_when_half_the_steps_are_missing():
    # docich#6128: steps [60, 120, 60, 120] -> base interval 60, two gaps.
    payload = chart_view.build_view_payload(_stored([
        _candle_at(0.0), _candle_at(60.0), _candle_at(180.0),
        _candle_at(240.0), _candle_at(360.0),
    ]))
    rows = payload["candles"]
    assert rows[2]["gap_before"] is True
    assert rows[4]["gap_before"] is True
    assert not rows[1]["gap_before"] and not rows[3]["gap_before"]


def test_the_line_renderer_breaks_the_line_at_gap_before_bars():
    # docich#6128: the default line mode must not bridge missing intervals.
    assert "c.gap_before" in chart_view.HTML
    assert "(i&&!c.gap_before)?CTX.lineTo" in chart_view.HTML


def test_the_newest_bar_is_forming_and_missing_intervals_are_marked():
    payload = chart_view.build_view_payload(_stored(_candles()))
    rows = payload["candles"]
    assert rows[-1]["closed"] is False
    assert all(row["closed"] for row in rows[:-1])
    assert rows[3]["gap_before"] is True
    assert not rows[0]["gap_before"]


def test_candles_are_opt_in_and_the_line_stays_the_default(monkeypatch):
    monkeypatch.delenv("DOCICH_CHART_CANDLES", raising=False)
    assert chart_view.build_view_payload(_stored(_candles()))["render"] == "line"
    monkeypatch.setenv("DOCICH_CHART_CANDLES", "1")
    assert chart_view.build_view_payload(_stored(_candles()))["render"] == "candles"
    monkeypatch.setenv("DOCICH_CHART_CANDLES", "0")
    assert chart_view.build_view_payload(_stored(_candles()))["render"] == "line"


def test_the_saved_corner_payload_includes_the_fetched_candles(tmp_path):
    from types import SimpleNamespace

    from docich.corner_659 import ChartCornerManager, chart_fixture

    class _Fetcher:
        def fetch(self, symbol):
            return chart_fixture(symbol=symbol)

    manager = ChartCornerManager(SimpleNamespace(state_dir=tmp_path), fetcher=_Fetcher())
    manager.run("req-candles")
    stored = json.loads((tmp_path / "chart_corner_659.json").read_text())
    assert stored["candles"], "generated payload must carry OHLC"
    first = stored["candles"][0]
    assert {"timestamp", "open", "high", "low", "close", "volume"} <= set(first)
