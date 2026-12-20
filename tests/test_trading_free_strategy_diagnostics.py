from __future__ import annotations

from decimal import Decimal
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich.trading.depth import DepthBook, DepthLevel  # noqa: E402
from docich.trading.free_strategy.cli import build_parser, run_args  # noqa: E402
from docich.trading.free_strategy.contract import Artifact, StrategyError  # noqa: E402
from docich.trading.free_strategy.sandbox import SandboxError  # noqa: E402
from docich.trading.free_strategy.service import run_cycle  # noqa: E402
from docich.trading.free_strategy.store import LabStore  # noqa: E402
from docich.trading.market_data import MarketFrame  # noqa: E402
from docich.trading.models import MarketInfo  # noqa: E402
from docich.trading.settlement import CircuitBreakStatus  # noqa: E402

D = Decimal
IMAGE = "sha256:" + "a" * 64
NOW = 2000.0


def _artifact() -> Artifact:
    return Artifact.create(
        source="def decide(context): return {'schema_version':1,'target_positions':[],'state':{},'reason':'wait'}",
        image=IMAGE,
        name="diagnostic-test",
        family="diagnostics",
        thesis="failure evidence remains bounded",
        symbols=["BTC/JPY"],
    )


def _market() -> MarketInfo:
    return MarketInfo(
        symbol="BTC/JPY", base="BTC", quote="JPY", spot=True, active=True,
        amount_step=D("0.0001"), min_amount=D("0.0001"), min_cost=D("1"),
        taker_fee_rate_base=D("0"), taker_fee_rate_quote=D("0"),
    )


def _book(price: str = "1000000") -> DepthBook:
    p = D(price)
    return DepthBook(
        "BTC/JPY",
        bids=(DepthLevel(p - D("1000"), D("1")),),
        asks=(DepthLevel(p + D("1000"), D("1")),),
        as_of=NOW,
    )


class Gateway:
    def discover_markets(self):
        return {"BTC/JPY": _market()}

    def fetch_market_frames(self, symbols, *, timeframe, limit, now):
        return {"BTC/JPY": MarketFrame(
            symbol="BTC/JPY", timeframe_seconds=300,
            timestamps=(1200.0, 1500.0), closes=(D("999000"), D("1000000")),
            volumes=(D("1"), D("1")),
        )}

    def fetch_circuit_break_statuses(self, symbols, *, fetched_at=None):
        return {"BTC/JPY": CircuitBreakStatus("BTC/JPY", "NONE", "NORMAL", NOW, fetched_at=NOW)}

    def fetch_depth_books(self, symbols, *, now, limit=20):
        return {"BTC/JPY": _book()}


def _experiment(trading_dir: Path) -> str:
    store = LabStore(trading_dir / "free-strategies" / "lab.sqlite3")
    try:
        artifact = _artifact()
        store.register(artifact)
        return store.create(artifact.digest, now=1000.0, capital="10000", days=1)
    finally:
        store.close()


def _run_with_error(trading_dir: Path, error: SandboxError):
    class Runner:
        def preflight(self):
            return {"runtime": "runsc"}

        def run(self, artifact, context):
            raise error

    return run_cycle(trading_dir, image=IMAGE, gateway=Gateway(), runner=Runner(), now_fn=lambda: NOW)


def test_strategy_failure_is_quarantined_with_bounded_forensic_receipt(tmp_path):
    trading_dir = tmp_path / "trading"
    identity = _experiment(trading_dir)
    detail = {
        "schema_version": 1,
        "classifier": "forensic_replay_v1",
        "error": "strategy_decide_exception",
        "primary": {"code": "strategy_result_export_failed", "stderr_shape": "legacy"},
        "forensic": {
            "code": "strategy_decide_exception", "guest_diagnostic": "strategy_decide_exception",
            "guest_exception": "RuntimeError", "guest_line": 12,
        },
    }
    result = _run_with_error(trading_dir, SandboxError("strategy_decide_exception", diagnostics=detail))
    assert result["error_codes"] == ["strategy_decide_exception"]

    store = LabStore(trading_dir / "free-strategies" / "lab.sqlite3")
    try:
        exp = store.experiment(identity)
        assert exp["phase"] == "quarantined"
        assert exp["last_error"] == "strategy_decide_exception"
        failures = store.execution_failures(identity)
        assert len(failures) == 1
        failure = failures[0]
        assert failure["failed_at"] == NOW
        assert len(failure["run_id"]) == 64
        assert failure["detail"]["forensic"]["code"] == "strategy_decide_exception"
        serialized = json.dumps(failure["detail"], ensure_ascii=False)
        assert failure["detail"]["forensic"]["guest_exception"] == "RuntimeError"
        assert failure["detail"]["forensic"]["guest_line"] == 12
        assert "raw stderr text" not in serialized
        assert "decision failure" not in serialized
    finally:
        store.close()


def test_never_started_container_is_journaled_without_quarantining_candidate(tmp_path):
    trading_dir = tmp_path / "trading"
    identity = _experiment(trading_dir)
    detail = {"schema_version": 1, "error": "sandbox_container_start_failed", "container_status": "created"}
    result = _run_with_error(trading_dir, SandboxError("sandbox_container_start_failed", diagnostics=detail))
    assert result["error_codes"] == ["sandbox_container_start_failed"]

    store = LabStore(trading_dir / "free-strategies" / "lab.sqlite3")
    try:
        exp = store.experiment(identity)
        assert exp["phase"] in {"research", "paper_validating"}
        assert exp["last_error"] == "sandbox_container_start_failed"
        assert store.execution_failures(identity)[0]["detail"]["container_status"] == "created"
    finally:
        store.close()


def test_unencodable_failure_detail_falls_back_to_fixed_receipt(tmp_path):
    store = LabStore(tmp_path / "lab.sqlite3")
    try:
        artifact = _artifact()
        store.register(artifact)
        identity = store.create(artifact.digest, now=1000.0, capital="10000", days=1)
        store.error(identity, 0, "strategy_execution_unclassified", quarantine=True, failure={
            "run_id": "a" * 64,
            "failed_at": 1100.0,
            "detail": {"bad": float("nan")},
        })
        failure = store.execution_failures(identity)[0]
        assert failure["detail"] == {"detail_unavailable": True, "schema_version": 1}
    finally:
        store.close()


def test_cycle_reconciles_sandbox_orphan_even_without_active_candidates(tmp_path):
    class Runner:
        reconciled = False

        def reconcile_orphan(self):
            self.reconciled = True
            return True

    runner = Runner()
    result = run_cycle(tmp_path / "trading", image=IMAGE, gateway=Gateway(), runner=runner, now_fn=lambda: NOW)
    assert runner.reconciled is True
    assert result["status"] == "idle"
    assert result["error_codes"] == []


def test_orphan_reconcile_failure_is_health_evidence_without_candidate_quarantine(tmp_path):
    class Runner:
        def reconcile_orphan(self):
            raise SandboxError("sandbox_control_failed")

    result = run_cycle(tmp_path / "trading", image=IMAGE, gateway=Gateway(), runner=Runner(), now_fn=lambda: NOW)
    assert result["status"] == "degraded"
    assert result["error_codes"] == ["sandbox_control_failed"]


def test_orphan_reconcile_os_error_does_not_stop_paused_valuation(tmp_path):
    class Runner:
        def reconcile_orphan(self):
            raise PermissionError("receipt unreadable")

    trading_dir = tmp_path / "trading"
    identity = _experiment(trading_dir)
    store = LabStore(trading_dir / "free-strategies" / "lab.sqlite3")
    try:
        store.pause(identity)
    finally:
        store.close()

    result = run_cycle(trading_dir, image=IMAGE, gateway=Gateway(), runner=Runner(), now_fn=lambda: NOW)
    assert result["completed"] == 1
    assert result["error_codes"] == ["sandbox_cleanup_unavailable"]
    store = LabStore(trading_dir / "free-strategies" / "lab.sqlite3")
    try:
        assert store.experiment(identity)["phase"] == "paused"
    finally:
        store.close()


def test_invalid_cleanup_receipt_is_not_candidate_quarantine_and_repair_recovers(tmp_path):
    class Runner:
        def __init__(self):
            self.repaired = False
            self.ran = False

        def reconcile_orphan(self):
            if not self.repaired:
                raise SandboxError("invalid_cleanup_receipt")
            return False

        def preflight(self):
            return {"runtime": "runsc"}

        def run(self, artifact, context):
            if not self.repaired:
                raise SandboxError("invalid_cleanup_receipt")
            self.ran = True
            return {"schema_version": 1, "target_positions": [], "state": {"ok": True}, "reason": "wait"}

    trading_dir = tmp_path / "trading"
    identity = _experiment(trading_dir)
    runner = Runner()
    first = run_cycle(trading_dir, image=IMAGE, gateway=Gateway(), runner=runner, now_fn=lambda: NOW)
    assert first["error_codes"] == ["invalid_cleanup_receipt"]
    store = LabStore(trading_dir / "free-strategies" / "lab.sqlite3")
    try:
        exp = store.experiment(identity)
        assert exp["phase"] == "research"
        assert exp["last_error"] == "invalid_cleanup_receipt"
    finally:
        store.close()

    runner.repaired = True
    second = run_cycle(trading_dir, image=IMAGE, gateway=Gateway(), runner=runner, now_fn=lambda: NOW)
    assert runner.ran is True
    assert second["error_codes"] == []
    store = LabStore(trading_dir / "free-strategies" / "lab.sqlite3")
    try:
        exp = store.experiment(identity)
        assert exp["phase"] == "paper_validating"
        assert exp["last_error"] is None
        assert exp["strategy_state"] == {"ok": True}
    finally:
        store.close()


def test_failures_cli_is_read_only_and_returns_bounded_details(tmp_path):
    trading_dir = tmp_path / "trading"
    missing = run_args(
        build_parser().parse_args(["--trading-dir", str(trading_dir), "failures", "0" * 32]),
        now_fn=lambda: NOW,
    )
    assert missing == {"mode": "PAPER", "experiment": "0" * 32, "failures": []}
    assert not (trading_dir / "free-strategies" / "lab.sqlite3").exists()

    identity = _experiment(trading_dir)
    store = LabStore(trading_dir / "free-strategies" / "lab.sqlite3")
    try:
        store.error(identity, 0, "strategy_missing_decide", quarantine=True, failure={
            "run_id": "b" * 64,
            "failed_at": 1100.0,
            "detail": {"schema_version": 1, "error": "strategy_missing_decide"},
        })
    finally:
        store.close()
    result = run_args(
        build_parser().parse_args(["--trading-dir", str(trading_dir), "failures", identity]),
        now_fn=lambda: NOW,
    )
    assert result["experiment"] == identity
    assert result["artifact"] == _artifact().digest
    assert result["failures"][0]["code"] == "strategy_missing_decide"
    assert result["failures"][0]["detail"]["error"] == "strategy_missing_decide"
    assert "source" not in json.dumps(result)


def test_failure_journal_is_bounded_per_experiment(tmp_path):
    store = LabStore(tmp_path / "lab.sqlite3")
    try:
        artifact = _artifact()
        store.register(artifact)
        identity = store.create(artifact.digest, now=1000.0, capital="10000", days=1)
        for number in range(25):
            revision = store.experiment(identity)["revision"]
            store.error(identity, revision, "sandbox_container_start_failed", failure={
                "run_id": f"{number:064x}",
                "failed_at": 1100.0 + number,
                "detail": {"schema_version": 1, "error": "sandbox_container_start_failed"},
            })
        failures = store.execution_failures(identity, limit=20)
        assert len(failures) == 20
        assert failures[0]["run_id"] == f"{24:064x}"
        assert failures[-1]["run_id"] == f"{5:064x}"
    finally:
        store.close()


def test_failures_cli_rejects_unbounded_identifiers_and_limits(tmp_path):
    trading_dir = tmp_path / "trading"
    with pytest.raises(StrategyError, match="invalid_failure_limit"):
        run_args(build_parser().parse_args(
            ["--trading-dir", str(trading_dir), "failures", "0" * 32, "--limit", "0"]
        ))
    with pytest.raises(StrategyError, match="invalid_experiment"):
        run_args(build_parser().parse_args(
            ["--trading-dir", str(trading_dir), "failures", "x" * 1000]
        ))
