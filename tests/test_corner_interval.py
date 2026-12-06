import sqlite3
import sys
from decimal import Decimal
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))


def _create_db(path: Path, rows) -> Path:
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE paper_fills("
        "fill_id TEXT PRIMARY KEY, symbol TEXT, side TEXT, amount TEXT, price TEXT, filled_at TEXT, reason_code TEXT)"
    )
    con.executemany("INSERT INTO paper_fills VALUES(?,?,?,?,?,?,?)", rows)
    con.commit()
    con.close()
    return path


def _make_db(path: Path) -> Path:
    return _create_db(path, [
        ("b1", "X", "buy", "100", "10", "1000", ""),
        ("s1", "X", "sell", "100", "12", "1200", ""),
        ("b2", "Y", "buy", "50", "20", "1400", ""),
        ("s2", "Y", "sell", "50", "18", "1600", "stop_loss"),
        ("b3", "Z", "buy", "100", "30", "1600", ""),
        ("s3", "Z", "sell", "100", "15", "1800", "risk_rejected"),
    ])


@pytest.fixture()
def db(tmp_path):
    return _make_db(tmp_path / "paper.sqlite3")


def test_first_cursor(db):
    from docich.trading import corner_interval as ci

    cursor = ci.first_cursor(db)
    assert cursor is not None
    assert cursor[0] == 1000.0


def test_first_run_interval_includes_the_first_fill(db):
    from docich.trading import corner_interval as ci

    fills = ci.fills_in_interval(db, None, now=5000.0)
    assert [f["fill_id"] for f in fills] == ["b1", "s1", "b2", "s2", "b3", "s3"]
    assert ci.interval_realized(db, None, now=5000.0) == Decimal("-1400")


def test_cursor_roundtrip(db):
    from docich.trading import corner_interval as ci

    ci.set_cursor(db, "paper", 1200.0, "s1", 9999.0)
    ci.set_cursor(db, "paper", 1000.0, "b1", 10000.0)
    assert ci.get_cursor(db, "paper") == (1200.0, "s1")


def test_get_cursor_is_read_only_when_database_or_state_table_is_missing(tmp_path):
    from docich.trading import corner_interval as ci

    missing = tmp_path / "missing.sqlite3"
    assert ci.get_cursor(missing) is None
    assert not missing.exists()

    empty = tmp_path / "empty.sqlite3"
    sqlite3.connect(empty).close()
    assert ci.get_cursor(empty) is None
    with sqlite3.connect(empty) as con:
        tables = con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    assert tables == []


def test_fills_in_interval_excludes_cursor_and_before(db):
    from docich.trading import corner_interval as ci

    cursor = (1000.0, "b1")
    fills = ci.fills_in_interval(db, cursor, now=5000.0)
    ids = [f["fill_id"] for f in fills]
    assert ids == ["s1", "b2", "s2", "b3", "s3"]


def test_interval_realized(db):
    from docich.trading import corner_interval as ci

    cursor = (1200.0, "s1")
    assert ci.interval_realized(db, cursor, now=5000.0) == Decimal("-1600")


def test_same_second_cursor_carries_pre_cursor_fifo_basis(tmp_path):
    from docich.trading import corner_interval as ci
    from docich.trading.performance import build_performance

    db = _create_db(tmp_path / "same-second.sqlite3", [
        # Same timestamp: buy is recorded before sell in ledger rowid order,
        # and the cursor sits on the buy so only the sell falls in the interval.
        ("a_buy", "X", "buy", "10", "10", "1000", ""),
        ("b_sell", "X", "sell", "10", "12", "1000", ""),
    ])
    cursor = (1000.0, "a_buy")
    fills = ci.fills_in_interval(db, cursor, now=1000.0)
    assert [row["fill_id"] for row in fills] == ["b_sell"]
    assert ci.interval_realized(db, cursor, now=1000.0) == Decimal("20")

    performance = build_performance(
        db,
        capital_reference="1000",
        positions={},
        prices={},
        now=1000.0,
        interval_start=cursor,
    )
    assert performance["interval_realized_pnl_jpy"] == "20"
    assert performance["theoretical_benchmark"]["reason"] == "history_not_configured"


def test_interval_realized_replays_same_timestamp_buy_then_sell_by_rowid(tmp_path):
    from docich.trading import corner_interval as ci

    db = _create_db(tmp_path / "same-second-lab.sqlite3", [
        # "paper:lab-exit:..." sorts lexically before "paper:lab:..." ('-' < ':'),
        # so FIFO replay must follow ledger rowid order rather than fill_id order.
        ("paper:lab:avax:entry-1", "AVAX/JPY", "buy", "10", "100", "1000", ""),
        ("paper:lab-exit:avax:exit-1", "AVAX/JPY", "sell", "10", "110", "1000", ""),
    ])
    assert ci.interval_realized(db, cursor=None, now=1000.0) == Decimal("100")


def _tier_db(path: Path) -> Path:
    return _create_db(path, [
        ("a_v", "V", "buy", "1", "10", "1000", ""),
        ("a_w", "W", "buy", "8", "10", "1000", ""),
        ("a_x", "X", "buy", "1", "10", "1000", ""),
        ("a_y", "Y", "buy", "5", "10", "1000", ""),
        ("a_z", "Z", "buy", "6", "10", "1000", ""),
        ("s1", "X", "sell", "1", "20", "1100", ""),
        ("s2", "Y", "sell", "2", "8", "1200", ""),
        ("s3", "Z", "sell", "3", "12", "1300", ""),
        ("s4", "W", "sell", "4", "9", "1400", ""),
        ("s5", "V", "sell", "1", "9", "1500", "stop_loss"),
    ])


def test_select_picks_skip_empty_state_change_tier_and_use_cost_risk_when_present(tmp_path):
    from docich.trading import corner_interval as ci

    db = _tier_db(tmp_path / "tiers.sqlite3")
    interval = ci.fills_in_interval(db, (1000.0, "a_z"), now=5000.0)
    picks = ci.select_picks(db, interval, max_picks=4)
    assert [row["fill_id"] for row in picks] == ["s1", "s4", "s5"]

    # With no cost/risk candidate either, empty tiers must not fill the
    # remaining slots with arbitrary score-zero sells.
    picks_without_risk = ci.select_picks(db, interval[:-1], max_picks=4)
    assert [row["fill_id"] for row in picks_without_risk] == ["s1", "s4"]


def test_select_picks_pick_main_and_state_cursor(db):
    from docich.trading import corner_interval as ci

    # First run has no saved cursor: include the entire ledger, including b1.
    fills = ci.fills_in_interval(db, None, now=5000.0)
    picks = ci.select_picks(db, fills, max_picks=2)
    picked_ids = [p["fill_id"] for p in picks]
    # Realized abs max: s3 (-1500), then amount max: earliest 100-unit fill b1.
    assert picked_ids == ["s3", "b1"]




def test_same_second_reverse_lexical_cursor_keeps_later_rowid_fill(tmp_path):
    from docich.trading import corner_interval as ci

    db = _create_db(tmp_path / "same-second-cursor.sqlite3", [
        ("paper:lab:avax:entry-1", "AVAX/JPY", "buy", "10", "100", "1000", ""),
        ("paper:lab-exit:avax:exit-1", "AVAX/JPY", "sell", "10", "110", "1000", ""),
    ])
    cursor = (1000.0, "paper:lab:avax:entry-1")
    fills = ci.fills_in_interval(db, cursor, now=1000.0)
    assert [row["fill_id"] for row in fills] == ["paper:lab-exit:avax:exit-1"]
    assert ci.interval_realized(db, cursor, now=1000.0) == Decimal("100")


def test_state_change_replay_uses_rowid_order_for_reverse_lexical_same_second_fills(tmp_path):
    from docich.trading import corner_interval as ci

    target_buy = "paper:lab:avax:entry-1"
    target_sell = "paper:lab-exit:avax:exit-1"
    decoy_buy = "paper:lab:btc:entry-1"
    decoy_sell = "paper:lab-exit:btc:exit-1"
    db = _create_db(tmp_path / "same-second-picks.sqlite3", [
        (target_buy, "AVAX/JPY", "buy", "10", "100", "1000", ""),
        (target_sell, "AVAX/JPY", "sell", "10", "101", "1000", ""),
        (decoy_buy, "BTC/JPY", "buy", "1", "10", "1100", ""),
        (decoy_sell, "BTC/JPY", "sell", "1", "30", "1200", ""),
    ])
    fills = ci.fills_in_interval(db, None, now=5000.0)
    state_changes = ci._state_change_ids(fills)
    assert target_buy in state_changes
    assert target_sell in state_changes


def test_select_picks_scores_realized_in_one_ledger_pass(db, monkeypatch):
    """Regression: realized scoring must not rescan the ledger per fill.

    realized_pnl_for_fill re-reads and re-parses every row per call, so
    scoring an interval of N fills was O(n^2) — on a ~14k-fill cursor-less
    ledger this stalled narration and paper improve for tens of minutes.
    """
    from docich.trading import corner_interval as ci
    from docich.trading import performance

    calls = []
    real_map = performance.realized_pnl_map

    def counting(path):
        calls.append(path)
        return real_map(path)

    monkeypatch.setattr(performance, "realized_pnl_map", counting)

    fills = ci.fills_in_interval(db, None, now=5000.0)
    picks = ci.select_picks(db, fills, max_picks=4)
    assert len(calls) == 1
    # Same picks the per-fill implementation produced.
    assert [p["fill_id"] for p in picks] == ["s3", "b1", "s1", "s2"]
