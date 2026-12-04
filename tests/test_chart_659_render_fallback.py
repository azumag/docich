"""docich#5228: the candle flag falls back to the line when there is no OHLC."""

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


def test_an_empty_candle_list_keeps_the_line_even_when_the_flag_is_on(monkeypatch):
    monkeypatch.setenv("DOCICH_CHART_CANDLES", "1")
    payload = chart_view.build_view_payload(_stored([]))
    assert payload["candles"] == []
    assert payload["render"] == "line"


def test_candles_render_when_the_flag_is_on_and_ohlc_exists(monkeypatch):
    monkeypatch.setenv("DOCICH_CHART_CANDLES", "1")
    payload = chart_view.build_view_payload(_stored([
        {"timestamp": 0.0, "open": 1.0, "high": 2.0, "low": 0.5, "close": 1.5},
    ]))
    assert payload["render"] == "candles"