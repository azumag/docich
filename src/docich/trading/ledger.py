"""Private SQLite ledger for deterministic paper trading."""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
import json
import math
import os
from pathlib import Path
import sqlite3
from typing import Mapping

from .models import AllocationDecision, PaperFill
from .settlement import MultiLegSettlement, SettlementLeg


_SCHEMA = """
CREATE TABLE IF NOT EXISTS paper_orders (
    opportunity_id TEXT PRIMARY KEY,
    strategy_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    quote TEXT NOT NULL,
    amount TEXT NOT NULL,
    price TEXT NOT NULL,
    quote_notional TEXT NOT NULL,
    reference_notional TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS paper_fills (
    fill_id TEXT PRIMARY KEY,
    opportunity_id TEXT NOT NULL UNIQUE,
    strategy_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    quote TEXT NOT NULL,
    amount TEXT NOT NULL,
    price TEXT NOT NULL,
    quote_notional TEXT NOT NULL,
    reference_notional TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    filled_at REAL NOT NULL,
    signal_context TEXT,
    cost_context TEXT
);
CREATE TABLE IF NOT EXISTS paper_nav_history (
    snapshot_id TEXT PRIMARY KEY,
    recorded_at REAL NOT NULL,
    cash TEXT,
    positions_value TEXT,
    nav TEXT,
    fee_model_version TEXT NOT NULL,
    quote_currency TEXT NOT NULL,
    complete INTEGER NOT NULL,
    reason_code TEXT
);
CREATE TABLE IF NOT EXISTS paper_cashflows (
    cashflow_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN('deposit','withdrawal','adjustment')),
    currency TEXT NOT NULL,
    amount TEXT NOT NULL,
    occurred_at REAL NOT NULL,
    source TEXT NOT NULL CHECK(source IN('owner_manual','exchange_history','test_fixture')),
    recorded_at REAL NOT NULL,
    note TEXT
);
CREATE TABLE IF NOT EXISTS paper_multileg_settlements (
    settlement_id TEXT PRIMARY KEY,
    route_id TEXT NOT NULL,
    start_asset TEXT NOT NULL,
    start_amount TEXT NOT NULL,
    final_amount TEXT,
    net_edge_bps TEXT,
    complete INTEGER NOT NULL,
    failed_leg_symbol TEXT,
    failure_reason TEXT,
    observed_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS paper_multileg_legs (
    settlement_id TEXT NOT NULL,
    leg_index INTEGER NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    input_amount TEXT NOT NULL,
    order_base_amount TEXT NOT NULL,
    consumed_input TEXT NOT NULL,
    residual_input TEXT NOT NULL,
    output_amount TEXT NOT NULL,
    levels_used INTEGER NOT NULL,
    fee_paid_base TEXT NOT NULL,
    fee_paid_quote TEXT NOT NULL,
    PRIMARY KEY (settlement_id, leg_index)
);
CREATE TABLE IF NOT EXISTS paper_multileg_residuals (
    settlement_id TEXT NOT NULL,
    asset TEXT NOT NULL,
    amount TEXT NOT NULL,
    PRIMARY KEY (settlement_id, asset)
);
CREATE TABLE IF NOT EXISTS paper_resting_orders (
    order_id TEXT PRIMARY KEY,
    opportunity_id TEXT NOT NULL UNIQUE,
    strategy_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    side TEXT NOT NULL,
    quote TEXT NOT NULL,
    amount TEXT NOT NULL,
    limit_price TEXT NOT NULL,
    quote_notional TEXT NOT NULL,
    reference_notional TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    experiment_key TEXT NOT NULL,
    signal_context TEXT,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    placed_bar_start REAL,
    status TEXT NOT NULL CHECK(status IN ('open', 'filled', 'expired', 'cancelled')),
    closed_at REAL,
    close_reason TEXT
);
"""


@dataclass(frozen=True)
class RestingOrder:
    """A PAPER maker order waiting at its limit (design 2026-12-03 M1)."""

    order_id: str
    decision: AllocationDecision   # price = the limit, amounts as placed
    experiment_key: str
    signal_context: dict[str, object] | None
    created_at: float
    expires_at: float
    placed_bar_start: float | None = None


@dataclass(frozen=True)
class RecordedMultiLegSettlement:
    settlement_id: str
    route_id: str
    start_asset: str
    start_amount: Decimal
    final_amount: Decimal | None
    net_edge_bps: Decimal | None
    complete: bool
    failed_leg_symbol: str | None
    failure_reason: str | None
    observed_at: float
    residuals: dict[str, Decimal]
    legs: tuple[SettlementLeg, ...]


class PaperLedger:
    """Small durable ledger that never stores exchange credentials or payloads."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(self.path.parent, 0o700)
        except OSError:
            pass
        self._conn = sqlite3.connect(self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        self._conn.executescript(_SCHEMA)
        self._ensure_columns()
        self._conn.commit()

    def _ensure_columns(self) -> None:
        """Non-destructive, idempotent column migration for older ledgers."""
        existing = {
            str(row[1])
            for row in self._conn.execute("PRAGMA table_info(paper_fills)").fetchall()
        }
        if "signal_context" not in existing:
            self._conn.execute("ALTER TABLE paper_fills ADD COLUMN signal_context TEXT")
        if "cost_context" not in existing:
            self._conn.execute("ALTER TABLE paper_fills ADD COLUMN cost_context TEXT")
        resting = {
            str(row[1])
            for row in self._conn.execute("PRAGMA table_info(paper_resting_orders)").fetchall()
        }
        if "placed_bar_start" not in resting:
            self._conn.execute("ALTER TABLE paper_resting_orders ADD COLUMN placed_bar_start REAL")

    @staticmethod
    def _dump_signal_context(value: Mapping[str, object] | None) -> str | None:
        if value is None:
            return None
        try:
            text = json.dumps(dict(value), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        except (TypeError, ValueError):
            return None
        return text[:4000]

    @staticmethod
    def _load_signal_context(value: object) -> dict[str, object] | None:
        if value is None:
            return None
        try:
            data = json.loads(str(value))
        except (TypeError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def close(self) -> None:
        self._conn.close()

    def record_cashflow(
        self,
        cashflow_id: str,
        *,
        kind: str,
        currency: str,
        amount: Decimal | str,
        occurred_at: float,
        source: str = "owner_manual",
        note: str | None = None,
        recorded_at: float | None = None,
    ) -> None:
        """Record an external cash movement once; it is never trading P/L."""
        if kind not in {"deposit", "withdrawal", "adjustment"}:
            raise ValueError("unsupported cashflow kind")
        if source not in {"owner_manual", "exchange_history", "test_fixture"}:
            raise ValueError("unsupported cashflow source")
        if not str(cashflow_id).strip() or not str(currency).strip():
            raise ValueError("cashflow id and currency are required")
        try:
            value = amount if isinstance(amount, Decimal) else Decimal(str(amount))
            occurred = float(occurred_at)
            recorded = float(occurred_at if recorded_at is None else recorded_at)
        except (TypeError, ValueError, ArithmeticError) as exc:
            raise ValueError("invalid cashflow amount or timestamp") from exc
        if not value.is_finite() or not math.isfinite(occurred) or not math.isfinite(recorded):
            raise ValueError("invalid cashflow amount or timestamp")
        if value < 0 and kind != "adjustment":
            raise ValueError("deposit/withdrawal amounts must be non-negative")
        with self._conn:
            self._conn.execute(
                """INSERT OR IGNORE INTO paper_cashflows
                   (cashflow_id, kind, currency, amount, occurred_at, source, recorded_at, note)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (str(cashflow_id), kind, str(currency).upper(), str(value), occurred,
                 source, recorded, None if note is None else str(note)[:500]),
            )

    def cashflow_effect(self, *, currency: str = "JPY") -> Decimal:
        """Signed cash effect of external flows in one currency (not P/L)."""
        rows = self._conn.execute(
            "SELECT kind, amount FROM paper_cashflows WHERE currency = ?",
            (str(currency).upper(),),
        ).fetchall()
        total = Decimal("0")
        for kind, amount_text in rows:
            amount = Decimal(amount_text)
            if kind == "deposit":
                total += amount
            elif kind == "withdrawal":
                total -= amount
            else:
                total += amount
        return total

    def record_nav_snapshot(
        self,
        snapshot_id: str,
        *,
        recorded_at: float,
        cash: Decimal | str | None,
        positions_value: Decimal | str | None,
        nav: Decimal | str | None,
        fee_model_version: str,
        quote_currency: str = "JPY",
        complete: bool,
        reason_code: str | None = None,
    ) -> None:
        """Append the immutable NAV observation for one public snapshot identity."""
        if not str(snapshot_id).startswith("paper:"):
            raise ValueError("invalid paper snapshot id")
        def text(value: Decimal | str | None) -> str | None:
            if value is None:
                return None
            number = value if isinstance(value, Decimal) else Decimal(str(value))
            if not number.is_finite():
                raise ValueError("non-finite NAV value")
            return str(number)
        stamp = float(recorded_at)
        if not math.isfinite(stamp) or stamp < 0:
            raise ValueError("invalid NAV timestamp")
        with self._conn:
            self._conn.execute(
                """INSERT OR IGNORE INTO paper_nav_history
                   (snapshot_id, recorded_at, cash, positions_value, nav,
                    fee_model_version, quote_currency, complete, reason_code)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (str(snapshot_id), stamp, text(cash), text(positions_value), text(nav),
                 str(fee_model_version)[:80], str(quote_currency).upper()[:12],
                 int(bool(complete)), None if reason_code is None else str(reason_code)[:80]),
            )

    def nav_history(self, *, limit: int = 20) -> list[dict[str, object]]:
        rows = self._conn.execute(
            """SELECT snapshot_id, recorded_at, cash, positions_value, nav,
                      fee_model_version, quote_currency, complete, reason_code
                 FROM paper_nav_history ORDER BY recorded_at DESC, snapshot_id DESC LIMIT ?""",
            (max(0, int(limit)),),
        ).fetchall()
        return [
            {
                "snapshot_id": row[0], "recorded_at": float(row[1]), "cash": row[2],
                "positions_value": row[3], "nav": row[4], "fee_model_version": row[5],
                "quote_currency": row[6], "complete": bool(row[7]), "reason_code": row[8],
            }
            for row in rows
        ]

    @staticmethod
    def _row_to_fill(row: sqlite3.Row | tuple) -> PaperFill:
        return PaperFill(
            fill_id=row[0],
            opportunity_id=row[1],
            strategy_id=row[2],
            symbol=row[3],
            side=row[4],
            quote=row[5],
            amount=Decimal(row[6]),
            price=Decimal(row[7]),
            quote_notional=Decimal(row[8]),
            reference_notional=Decimal(row[9]),
            reason_code=row[10],
            filled_at=float(row[11]),
            signal_context=PaperLedger._load_signal_context(row[12] if len(row) > 12 else None),
            cost_context=PaperLedger._load_signal_context(row[13] if len(row) > 13 else None),
        )

    _FILL_COLUMNS = (
        "fill_id, opportunity_id, strategy_id, symbol, side, quote, amount, price, "
        "quote_notional, reference_notional, reason_code, filled_at, signal_context, cost_context"
    )

    def get_fill_for_opportunity(self, opportunity_id: str) -> PaperFill | None:
        row = self._conn.execute(
            f"SELECT {self._FILL_COLUMNS} FROM paper_fills WHERE opportunity_id = ?",
            (opportunity_id,),
        ).fetchone()
        return None if row is None else self._row_to_fill(row)

    def record_fill(
        self,
        decision: AllocationDecision,
        *,
        timestamp: float,
        signal_context: Mapping[str, object] | None = None,
        cost_context: Mapping[str, object] | None = None,
    ) -> PaperFill:
        existing = self.get_fill_for_opportunity(decision.opportunity_id)
        if existing is not None:
            return existing
        fill_id = f"paper:{decision.opportunity_id}"
        values = (
            decision.opportunity_id,
            decision.strategy_id,
            decision.symbol,
            decision.side,
            decision.quote,
            str(decision.amount),
            str(decision.price),
            str(decision.quote_notional),
            str(decision.reference_notional),
            decision.reason_code,
            float(timestamp),
        )
        with self._conn:
            self._conn.execute(
                """INSERT OR IGNORE INTO paper_orders
                   (opportunity_id, strategy_id, symbol, side, quote, amount, price,
                    quote_notional, reference_notional, reason_code, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                values,
            )
            self._conn.execute(
                """INSERT OR IGNORE INTO paper_fills
                   (fill_id, opportunity_id, strategy_id, symbol, side, quote, amount, price,
                    quote_notional, reference_notional, reason_code, filled_at, signal_context,
                    cost_context)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (fill_id, *values, self._dump_signal_context(signal_context),
                 self._dump_signal_context(cost_context)),
            )
        recorded = self.get_fill_for_opportunity(decision.opportunity_id)
        if recorded is None:
            raise RuntimeError("paper fill was not persisted")
        return recorded

    # -- resting maker orders (design 2026-12-03 M1) ------------------------------
    def place_resting_order(
        self,
        decision: AllocationDecision,
        *,
        experiment_key: str,
        signal_context: Mapping[str, object] | None,
        now: float,
        expires_at: float,
        placed_bar_start: float | None = None,
    ) -> RestingOrder | None:
        """Persist one open maker order; ``decision.price`` is its limit.

        Returns None when the opportunity is already recorded — a resting
        order in any status or a fill — so a repeated 5m-bar opportunity is
        never placed (or counted) twice.
        """
        if self.get_fill_for_opportunity(decision.opportunity_id) is not None:
            return None
        order_id = f"rest:{decision.opportunity_id}"
        with self._conn:
            cursor = self._conn.execute(
                """INSERT OR IGNORE INTO paper_resting_orders
                   (order_id, opportunity_id, strategy_id, symbol, side, quote, amount,
                    limit_price, quote_notional, reference_notional, reason_code,
                    experiment_key, signal_context, created_at, expires_at, placed_bar_start,
                    status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open')""",
                (order_id, decision.opportunity_id, decision.strategy_id, decision.symbol,
                 decision.side, decision.quote, str(decision.amount), str(decision.price),
                 str(decision.quote_notional), str(decision.reference_notional),
                 decision.reason_code, str(experiment_key),
                 self._dump_signal_context(signal_context), float(now), float(expires_at),
                 None if placed_bar_start is None else float(placed_bar_start)),
            )
        if cursor.rowcount != 1:
            return None
        return RestingOrder(order_id, decision, str(experiment_key),
                            None if signal_context is None else dict(signal_context),
                            float(now), float(expires_at),
                            None if placed_bar_start is None else float(placed_bar_start))

    def open_resting_orders(self) -> list[RestingOrder]:
        rows = self._conn.execute(
            """SELECT order_id, opportunity_id, strategy_id, symbol, side, quote, amount,
                      limit_price, quote_notional, reference_notional, reason_code,
                      experiment_key, signal_context, created_at, expires_at, placed_bar_start
               FROM paper_resting_orders WHERE status='open' ORDER BY created_at, order_id"""
        ).fetchall()
        orders = []
        for row in rows:
            decision = AllocationDecision(
                opportunity_id=row[1], strategy_id=row[2], symbol=row[3], side=row[4],
                quote=row[5], amount=Decimal(row[6]), price=Decimal(row[7]),
                quote_notional=Decimal(row[8]), reference_notional=Decimal(row[9]),
                reason_code=row[10])
            placed_bar = row[15]
            orders.append(RestingOrder(row[0], decision, row[11],
                                       self._load_signal_context(row[12]),
                                       float(row[13]), float(row[14]),
                                       None if placed_bar is None else float(placed_bar)))
        return orders

    def fill_resting_order(
        self,
        order_id: str,
        decision: AllocationDecision,
        *,
        timestamp: float,
        close_reason: str,
        signal_context: Mapping[str, object] | None = None,
        cost_context: Mapping[str, object] | None = None,
    ) -> PaperFill | None:
        """Close an open resting order as filled and record its fill atomically.

        The status update and the paper_orders/paper_fills inserts share one
        transaction: a failure leaves the order open instead of recording a
        fill-less ``filled`` status.  Returns None when the order was not open.
        """
        fill_id = f"paper:{decision.opportunity_id}"
        values = (
            decision.opportunity_id,
            decision.strategy_id,
            decision.symbol,
            decision.side,
            decision.quote,
            str(decision.amount),
            str(decision.price),
            str(decision.quote_notional),
            str(decision.reference_notional),
            decision.reason_code,
            float(timestamp),
        )
        with self._conn:
            cursor = self._conn.execute(
                """UPDATE paper_resting_orders SET status='filled', close_reason=?, closed_at=?
                   WHERE order_id=? AND status='open'""",
                (str(close_reason)[:80], float(timestamp), order_id),
            )
            if cursor.rowcount != 1:
                return None
            self._conn.execute(
                """INSERT OR IGNORE INTO paper_orders
                   (opportunity_id, strategy_id, symbol, side, quote, amount, price,
                    quote_notional, reference_notional, reason_code, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                values,
            )
            self._conn.execute(
                """INSERT OR IGNORE INTO paper_fills
                   (fill_id, opportunity_id, strategy_id, symbol, side, quote, amount, price,
                    quote_notional, reference_notional, reason_code, filled_at, signal_context,
                    cost_context)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (fill_id, *values, self._dump_signal_context(signal_context),
                 self._dump_signal_context(cost_context)),
            )
        recorded = self.get_fill_for_opportunity(decision.opportunity_id)
        if recorded is None:
            raise RuntimeError("paper fill was not persisted")
        return recorded

    def close_resting_order(self, order_id: str, *, status: str, reason: str, now: float) -> bool:
        """Close an open order once; returns False when it was not open."""
        if status not in {"filled", "expired", "cancelled"}:
            raise ValueError("invalid resting order status")
        with self._conn:
            cursor = self._conn.execute(
                """UPDATE paper_resting_orders SET status=?, close_reason=?, closed_at=?
                   WHERE order_id=? AND status='open'""",
                (status, str(reason)[:80], float(now), order_id),
            )
        return cursor.rowcount == 1

    def resting_buy_reserved(self) -> Decimal:
        """Reference notional held by open resting BUY orders (counts as deployed)."""
        total = Decimal("0")
        for (value,) in self._conn.execute(
                "SELECT reference_notional FROM paper_resting_orders WHERE status='open' AND side='buy'"):
            total += Decimal(value)
        return total

    def recent_fills(self, *, limit: int = 20) -> list[PaperFill]:
        if limit <= 0:
            return []
        rows = self._conn.execute(
            f"""SELECT {self._FILL_COLUMNS} FROM paper_fills
                 ORDER BY filled_at DESC, rowid DESC
                 LIMIT ?""",
            (int(limit),),
        ).fetchall()
        return [self._row_to_fill(row) for row in rows]

    def deployed_reference(self) -> Decimal:
        total = Decimal("0")
        rows = self._conn.execute(
            "SELECT side, reference_notional FROM paper_fills ORDER BY filled_at, rowid"
        ).fetchall()
        for side, value_text in rows:
            value = Decimal(value_text)
            total += value if side == "buy" else -value
        return max(Decimal("0"), total)

    def positions(self) -> dict[str, Decimal]:
        positions: dict[str, Decimal] = {}
        rows = self._conn.execute(
            "SELECT symbol, side, amount FROM paper_fills ORDER BY filled_at, rowid"
        ).fetchall()
        for symbol, side, amount_text in rows:
            amount = Decimal(amount_text)
            signed = amount if side == "buy" else -amount
            positions[symbol] = positions.get(symbol, Decimal("0")) + signed
        return {symbol: amount for symbol, amount in positions.items() if amount != 0}

    def position_cost_basis(self) -> dict[str, tuple[Decimal, Decimal, float]]:
        """Net amount, average buy price and first open time per symbol.

        Average-cost basis from the fill history; sells reduce the basis at the
        running average price. Symbols without a remaining amount are omitted.
        """
        lots: dict[str, list] = {}
        rows = self._conn.execute(
            """SELECT symbol, side, amount, price, filled_at
                 FROM paper_fills ORDER BY filled_at, rowid"""
        ).fetchall()
        for symbol, side, amount_text, price_text, filled_at in rows:
            amount = Decimal(amount_text)
            price = Decimal(price_text)
            state = lots.setdefault(str(symbol), [Decimal("0"), Decimal("0"), float(filled_at)])
            held, cost = state[0], state[1]
            if side == "buy":
                if held == 0:
                    state[2] = float(filled_at)
                state[0] = held + amount
                state[1] = cost + amount * price
            elif held > 0:
                average = cost / held
                sold = min(amount, held)
                state[0] = held - sold
                state[1] = cost - sold * average
        result: dict[str, tuple[Decimal, Decimal, float]] = {}
        for symbol, (held, cost, opened_at) in lots.items():
            if held > 0:
                result[symbol] = (held, cost / held, opened_at)
        return result

    @staticmethod
    def _row_to_settlement_header(row: sqlite3.Row | tuple) -> tuple:
        return (
            row[0], row[1], row[2], Decimal(row[3]),
            None if row[4] is None else Decimal(row[4]),
            None if row[5] is None else Decimal(row[5]),
            bool(row[6]), row[7], row[8], float(row[9]),
        )

    def get_multileg_settlement(self, settlement_id: str) -> RecordedMultiLegSettlement | None:
        row = self._conn.execute(
            """SELECT settlement_id, route_id, start_asset, start_amount, final_amount,
                      net_edge_bps, complete, failed_leg_symbol, failure_reason, observed_at
                 FROM paper_multileg_settlements WHERE settlement_id = ?""",
            (settlement_id,),
        ).fetchone()
        if row is None:
            return None
        header = self._row_to_settlement_header(row)
        leg_rows = self._conn.execute(
            """SELECT symbol, side, input_amount, order_base_amount, consumed_input,
                      residual_input, output_amount, levels_used, fee_paid_base, fee_paid_quote
                 FROM paper_multileg_legs
                WHERE settlement_id = ? ORDER BY leg_index""",
            (settlement_id,),
        ).fetchall()
        legs = tuple(
            SettlementLeg(
                symbol=leg[0], side=leg[1], input_amount=Decimal(leg[2]),
                order_base_amount=Decimal(leg[3]), consumed_input=Decimal(leg[4]),
                residual_input=Decimal(leg[5]), output_amount=Decimal(leg[6]),
                levels_used=int(leg[7]), fee_paid_base=Decimal(leg[8]),
                fee_paid_quote=Decimal(leg[9]),
            )
            for leg in leg_rows
        )
        residual_rows = self._conn.execute(
            "SELECT asset, amount FROM paper_multileg_residuals WHERE settlement_id = ? ORDER BY asset",
            (settlement_id,),
        ).fetchall()
        residuals = {asset: Decimal(amount) for asset, amount in residual_rows}
        return RecordedMultiLegSettlement(*header, residuals=residuals, legs=legs)

    def record_multileg_settlement(
        self, settlement_id: str, settlement: MultiLegSettlement, *, observed_at: float
    ) -> RecordedMultiLegSettlement:
        settlement_id = str(settlement_id).strip()
        if not settlement_id:
            raise ValueError("settlement_id must not be empty")
        observed_at = float(observed_at)
        if not math.isfinite(observed_at):
            raise ValueError("observed_at must be finite")
        existing = self.get_multileg_settlement(settlement_id)
        if existing is not None:
            return existing
        with self._conn:
            self._conn.execute(
                """INSERT OR IGNORE INTO paper_multileg_settlements
                   (settlement_id, route_id, start_asset, start_amount, final_amount, net_edge_bps,
                    complete, failed_leg_symbol, failure_reason, observed_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    settlement_id, settlement.route_id, settlement.start_asset, str(settlement.start_amount),
                    None if settlement.final_amount is None else str(settlement.final_amount),
                    None if settlement.net_edge_bps is None else str(settlement.net_edge_bps),
                    1 if settlement.complete else 0, settlement.failed_leg_symbol,
                    settlement.failure_reason, float(observed_at),
                ),
            )
            persisted = self._conn.execute(
                "SELECT observed_at FROM paper_multileg_settlements WHERE settlement_id = ?",
                (settlement_id,),
            ).fetchone()
            if persisted is not None and float(persisted[0]) == float(observed_at):
                for index, leg in enumerate(settlement.legs):
                    self._conn.execute(
                        """INSERT OR IGNORE INTO paper_multileg_legs
                           (settlement_id, leg_index, symbol, side, input_amount, order_base_amount,
                            consumed_input, residual_input, output_amount, levels_used,
                            fee_paid_base, fee_paid_quote)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            settlement_id, index, leg.symbol, leg.side, str(leg.input_amount),
                            str(leg.order_base_amount), str(leg.consumed_input),
                            str(leg.residual_input), str(leg.output_amount), int(leg.levels_used),
                            str(leg.fee_paid_base), str(leg.fee_paid_quote),
                        ),
                    )
                for asset, amount in settlement.residuals.items():
                    self._conn.execute(
                        """INSERT OR IGNORE INTO paper_multileg_residuals
                           (settlement_id, asset, amount) VALUES (?, ?, ?)""",
                        (settlement_id, str(asset), str(amount)),
                    )
        recorded = self.get_multileg_settlement(settlement_id)
        if recorded is None:
            raise RuntimeError("multi-leg paper settlement was not persisted")
        return recorded

    def recent_multileg_settlements(self, *, limit: int = 20) -> list[RecordedMultiLegSettlement]:
        if limit <= 0:
            return []
        rows = self._conn.execute(
            """SELECT settlement_id FROM paper_multileg_settlements
                ORDER BY observed_at DESC, rowid DESC LIMIT ?""",
            (int(limit),),
        ).fetchall()
        result: list[RecordedMultiLegSettlement] = []
        for (settlement_id,) in rows:
            item = self.get_multileg_settlement(settlement_id)
            if item is not None:
                result.append(item)
        return result
