"""Shared coordinator/output integration, fixed JST windows, read-only dashboard."""
from __future__ import annotations

import json
import math
import re
import time
from collections import Counter
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from .core import TITLES, report_window
from .lab import write_json
from .__main__ import guard

VIEW_MARKETS = {"stock-paper-view": "stocks", "fx-paper-view": "fx"}
PORTS = {"stocks": 8801, "fx": 8802}
WARMUP_REASONS = frozenset({"warming_up", "preopen_empty_ranking"})
STOCK_WARMUP_S = 180


class _DependencyUnavailable(RuntimeError):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _normalize_readiness_result(result):
    """Accept only ``(bool, reason)`` or ``bool``; anything else is unready (fail-closed)."""
    if isinstance(result, bool):
        return result, ("ok" if result else "provider_unavailable")
    if (isinstance(result, tuple) and len(result) == 2
            and isinstance(result[0], bool) and isinstance(result[1], str) and result[1]):
        return result
    return False, "invalid_readiness_result"


def provider_readiness(provider, now, state=None):
    """Ask an injected market-data provider; any error or missing contract is unready."""
    readiness = getattr(provider, "readiness", None)
    if not callable(readiness):
        return False, "provider_readiness_missing"
    try:
        result = readiness(now, state)
    except Exception:
        return False, "provider_readiness_error"
    return _normalize_readiness_result(result)


def make_market_view_adapter(g, spec, *, settings_path=None):
    from ...adapters.program import ProgramViewAdapter, paper_view_game_config
    market = VIEW_MARKETS[spec.game]

    class MarketViewAdapter(ProgramViewAdapter):
        def __init__(self):
            game = replace(paper_view_game_config(), name=spec.game, title=TITLES[market])
            super().__init__(g, game, spec)
            self.dashboard_kind = "html"
            self.dashboard_port = PORTS[market]

        def _game_command(self):
            return [str(g.repo_root / "bin/docich-market-paper"), "--config", str(g.config_path),
                    "--markets-config", str(settings_path or g.repo_root / "config/market-paper.toml"),
                    "--market", market, "dashboard"]

    return MarketViewAdapter()


EXIT_REASON_LABELS = {
    "session_end": "時間切れ",
    "risk_stop": "損失限度",
    "stop_loss": "損切り",
    "trailing_stop": "トレーリングストップ",
    "take_profit": "利確",
    "max_hold": "保有時間の上限",
    "signal_reverse": "逆方向シグナル",
}
FEED_STATUS_LABELS = {
    "ok": "価格入力は健全です",
    "market_closed": "市場は閉場です",
    "price_feed_unavailable": "価格入力を確認できません",
    "selector_unavailable": "銘柄選定入力を確認できません",
    "no_candidates": "選定候補がありません",
    "no_tradeable_quotes": "取引可能な気配がありません",
}
SYMBOL_RE = re.compile(r"[A-Z0-9_]{3,20}\Z")


def _finite_float(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _signed_yen(value, *, missing="集計待ち"):
    number = _finite_float(value)
    return missing if number is None else f"{number:+,.0f}円"


def _quantity(value):
    number = _finite_float(value)
    if number is None:
        return "数量不明"
    if number == int(number):
        return f"{int(number):,}"
    return f"{number:,.2f}"


def _safe_symbols(values, *, limit=3):
    if not isinstance(values, (list, tuple)):
        return []
    result = []
    for value in values:
        if isinstance(value, str) and SYMBOL_RE.fullmatch(value) and value not in result:
            result.append(value)
        if len(result) >= limit:
            break
    return result


def exit_reason_label(reason) -> str:
    return EXIT_REASON_LABELS.get(reason, "不明な条件")


def positions_brief(positions, market: str) -> str:
    """One truthful, bounded speech summary of open PAPER positions."""
    if not isinstance(positions, dict) or not positions:
        return "保有はありません"
    unit = "株" if market == "stocks" else "通貨"
    parts = []
    for symbol in sorted(positions)[:3]:
        pos = positions.get(symbol)
        if not isinstance(pos, dict):
            continue
        side = {1: "買い", -1: "売り"}.get(pos.get("side"), "方向不明")
        item = f"{symbol}の{side}{_quantity(pos.get('qty'))}{unit}"
        requested = (pos.get("exit_state") or {}).get("requested_reason")
        if requested:
            item += f"（{exit_reason_label(requested)}待ち）"
        parts.append(item)
    if not parts:
        return f"保有は{len(positions)}件です"
    more = f"ほか{len(positions) - 3}件、" if len(positions) > 3 else ""
    return "保有は" + more + "、".join(parts) + "です"


def selector_brief(selector, market: str) -> str:
    if market != "stocks":
        return ""
    if not isinstance(selector, dict) or not selector:
        return "銘柄選定の状態は未確認です"
    if selector.get("enabled") is not True:
        symbols = _safe_symbols(selector.get("symbols", []))
        if symbols:
            return "固定銘柄は" + "、".join(symbols) + "です"
        return "銘柄は固定リストです"
    status = selector.get("status")
    if status == "unknown":
        return "銘柄選定の状態は未確認です"
    if status in ("unavailable", "subscription_write_failed"):
        return "銘柄選定の更新を確認できないため、新規選択は止めています"
    focused = _safe_symbols(selector.get("focused_symbols") or selector.get("symbols", []))
    held = _safe_symbols(selector.get("held_symbols", []))
    if not focused:
        return "銘柄選定は準備中です" if selector.get("ready") is not True else "注目銘柄はありません"
    text = "注目銘柄は" + "、".join(focused) + "です"
    if held:
        text += "。うち保有は" + "、".join(held) + "です"
    return text


def data_quality_brief(snapshot, health, *, now=None) -> str:
    if not isinstance(snapshot, dict):
        snapshot = {}
    if not isinstance(health, dict) or not health:
        return "workerの価格入力状態は未確認です"
    as_of = _finite_float(health.get("as_of"))
    current = _finite_float(now)
    if current is not None and as_of is not None and current >= as_of and current - as_of > 20:
        return "workerの更新を確認できません"
    if snapshot.get("stale"):
        return "価格更新を確認できないため、新しい売買は見送っています"
    if snapshot.get("risk_stopped") or health.get("risk_stopped"):
        return "日次損失限度に達したため、新しい売買は停止しています"
    if snapshot.get("pending_liquidation") or health.get("pending_liquidation"):
        return "未決済ポジションの決済待ちです"
    status = health.get("status")
    if status != "ok":
        return FEED_STATUS_LABELS.get(status, "価格入力の状態を確認できません")
    details = []
    market_as_of = _finite_float(health.get("market_as_of"))
    if as_of is not None and market_as_of is not None and market_as_of > 0:
        details.append(f"最新価格は約{max(0, int(as_of - market_as_of))}秒前")
    accepted = health.get("accepted_quotes")
    if isinstance(accepted, int) and not isinstance(accepted, bool) and accepted >= 0:
        details.append(f"直近の判定は{accepted}件受理")
    rejected = health.get("rejected_quotes")
    if isinstance(rejected, list) and rejected:
        details.append(f"{len(rejected)}件除外")
    if len(details) == 1:
        return details[0] + "です"
    if details:
        return details[0] + "で、" + "、".join(details[1:]) + "です"
    return "価格入力は健全です"


def _sentence(text: str) -> str:
    return text if text.endswith("。") else text + "。"


def slot_text(snapshot, health, selector, market: str, *, now=None) -> str:
    """Deterministic periodic narration grounded in worker/ledger facts."""
    if not isinstance(snapshot, dict):
        snapshot = {}
    sentences = [
        f"確定分は{_signed_yen(snapshot.get('realized_jpy'))}、含み損益は{_signed_yen(snapshot.get('unrealized_jpy'))}です",
        positions_brief(snapshot.get("positions", {}), market),
    ]
    selection = selector_brief(selector, market)
    if selection:
        sentences.append(selection)
    sentences.append(data_quality_brief(snapshot, health, now=now))
    return "".join(_sentence(sentence) for sentence in sentences)


def close_fill_text(fill) -> str:
    symbol = fill.get("symbol") if isinstance(fill, dict) else None
    symbol = symbol if isinstance(symbol, str) else "不明な銘柄"
    reason = exit_reason_label(fill.get("reason") if isinstance(fill, dict) else None)
    text = f"{symbol}を決済しました。理由は{reason}です。費用込み損益は{_signed_yen(fill.get('net_pnl_jpy') if isinstance(fill, dict) else None)}です。"
    if isinstance(fill, dict) and fill.get("mfe_tracking_from_entry") is True:
        giveback = _finite_float(fill.get("peak_to_exit_giveback_jpy"))
        if giveback is not None and giveback >= 1:
            text += f"費用込みのピークからの取りこぼしは{giveback:,.0f}円です。"
    return text


def opening_text(market: str, config) -> str:
    feed = config.get("feed", "file") if isinstance(config, dict) else "file"
    source = {
        "file": "承認済みの価格ファイル",
        "market-bridge": "Windows市場データbridge",
        "oanda": "OANDA practice pricing",
        "kabu": "kabuステーション",
    }.get(feed, "承認済みの価格入力")
    return (TITLES[market] + "です。実資金を使わず、" + source +
            "を使うBOTの判断、選択銘柄、決済理由、損益を見ていきます。")


def read_json_object(path) -> dict:
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError, TypeError):
        return {}
    return raw if isinstance(raw, dict) else {}


def result_text(report: dict) -> str:
    total = report.get("period_pnl_jpy")
    pnl = _signed_yen(total)
    incomplete = "集計対象のデータが不足しているため暫定値です。" if not report.get("complete") else ""
    remaining = len((report.get("last") or {}).get("positions", {}))
    tail = (f"未決済は{remaining}件です。" if remaining else "")
    closed = report.get("closed_trades", 0)
    closed = closed if isinstance(closed, int) and not isinstance(closed, bool) and closed >= 0 else 0
    if closed:
        wins = report.get("wins", 0)
        wins = wins if isinstance(wins, int) and not isinstance(wins, bool) and 0 <= wins <= closed else 0
        reasons = Counter()
        for fill in report.get("fills") or []:
            if isinstance(fill, dict) and fill.get("kind") == "close":
                reasons[exit_reason_label(fill.get("reason"))] += 1
        common = "、".join(f"{label}{count}件" for label, count in sorted(reasons.items(), key=lambda item: (-item[1], item[0]))[:2])
        reason_text = f"主な決済理由は{common}です。" if common else ""
        close_text = (f"決済は{closed}回で、勝ちは{wins}回です。決済取引の費用控除後損益は"
                      f"{_signed_yen(report.get('closed_net_pnl_jpy'))}です。{reason_text}")
    else:
        close_text = "決済はありませんでした。"
    return f'{report["title"]}の結果です。期間損益は{pnl}です。{close_text}{tail}{incomplete}'


class MarketCorner:
    def __init__(self, runtime, *, clock=time.time, sleep=time.sleep, coordinator=None, overlay=None, speech=None,
                 provider=None):
        self.r, self.clock, self.sleep = runtime, clock, sleep
        self.g, self.path = runtime.g, runtime.corner_path
        self.view = next(k for k, v in VIEW_MARKETS.items() if v == runtime.market)
        from ...game_switch import GameSwitchCoordinator, GameSwitchStore
        from ...adapters import make_coordinator_adapter
        from ...stream_category import commit_hook
        from ..soren_output import send_overlay, enqueue_speech
        self.store = GameSwitchStore(self.g.state_dir)
        def factory(spec):
            if spec.game in VIEW_MARKETS:
                return make_market_view_adapter(self.g, spec, settings_path=runtime.settings_path)
            if spec.game == "paper-view":
                # Crypto views belong to an explicit corner factory, not the game catalog.
                from ...adapters.program import make_program_view_adapter
                return make_program_view_adapter(self.g, spec)
            return make_coordinator_adapter(self.g, spec)
        self.coordinator = coordinator or GameSwitchCoordinator(
            self.store, factory, post_commit=commit_hook(self.g)
        )
        self.overlay, self.speech = overlay or send_overlay, speech or enqueue_speech
        # Injected market-data readiness provider (fake in Step 2). None keeps the corner available.
        self.provider = provider

    def current(self):
        state, _ = self.store.canonical.load()
        return (state.get("active") or {}).get("game") if state.get("phase") == "ready" else None

    def save(self, state):
        write_json(self.path, state)

    def announce(self, state, key, text):
        delivery = state.setdefault("deliveries", {}).setdefault(key, {"text": text, "overlay": False, "speech": False})
        event = f'market-{self.r.market}:{int(state["ends_at"])}:{key}'
        self.save(state)
        if not delivery["overlay"]:
            self.overlay(self.g, {"ts": int(self.clock()), "category": "system", "level": "info",
                                  "title": TITLES[self.r.market], "body": delivery["text"], "source_id": event})
            delivery["overlay"] = True
            self.save(state)
        if not delivery["speech"]:
            self.speech(self.g, delivery["text"], event_id=event)
            delivery["speech"] = True
            self.save(state)

    @staticmethod
    def require(result):
        if result.status != "succeeded":
            raise RuntimeError("market program switch not completed")

    def _corner_outcome(self, state):
        explicit = state.get("outcome")
        normalized = str(explicit).strip().lower() if isinstance(explicit, str) else ""
        if normalized in ("completed", "skipped_unavailable", "cancelled_unavailable", "cancelled"):
            return "cancelled_unavailable" if normalized in ("cancelled_unavailable", "cancelled") else normalized
        previous_status = str(state.get("status") or "").strip().lower()
        if previous_status.startswith("cancel") or "unavailable" in previous_status:
            return "cancelled_unavailable"
        if previous_status == "skipped_unavailable":
            return "skipped_unavailable"
        if previous_status == "failed":
            return "failed"
        return "completed"

    def restore(self, state):
        state.update(status="restoring", restore_phase="in_progress", heartbeat=0)
        self.save(state)
        current, previous = self.current(), state.get("previous_game")
        try:
            if current == self.view or current is None:
                if previous and previous != self.view:
                    self.require(self.coordinator.switch(previous))
                else:
                    self.require(self.coordinator.stop())
        except BaseException:
            state.update(status="restoring", restore_phase="failed", heartbeat=0)
            if self._corner_outcome(state) != "completed":
                state["outcome"] = self._corner_outcome(state)
            self.save(state)
            raise
        # If the operator chose another game, never pull it back.
        outcome = self._corner_outcome(state)
        if outcome == "completed" and state.get("outcome") in ("cancelled_unavailable", "skipped_unavailable", "failed"):
            outcome = state["outcome"]
        terminal_status = "completed" if outcome == "failed" else outcome
        state.update(status=terminal_status, outcome=outcome, restore_phase="completed", completed_at=self.clock())
        self.save(state)
        return outcome

    def _availability_check(self, now, state=None):
        # Windows/MT5 bridge is not wired yet; without an injected provider the
        # corner stays available (existing behaviour).
        if self.provider is None:
            return True, "ok"
        return provider_readiness(self.provider, now, state)

    def _market_inputs(self):
        """Read worker-published health/selector facts; missing files stay unknown."""
        root = getattr(self.r, "root", None)
        health = read_json_object(root / "health.json") if root is not None else {}
        selector = read_json_object(root / "selector-state.json") if root is not None else {}
        if self.r.market == "stocks" and not selector:
            selector_config = self.r.config.get("selector", {})
            enabled = isinstance(selector_config, dict) and selector_config.get("enabled", False)
            selector = {"enabled": enabled is True, "status": "unknown",
                        "symbols": self.r.config.get("symbols", [])}
        return health, selector

    def _mark_skipped(self, state, reason):
        if "previous_game" not in state:
            state["previous_game"] = self.current()
        state.update(status="skipped_unavailable", outcome="skipped_unavailable",
                     unavailable_reason=reason, heartbeat=self.clock())
        self.save(state)
        return "skipped_unavailable"

    def _prestart_availability(self, state, begin, end):
        """One bounded pre-start check; warming resumes on a later timer tick."""
        now = self.clock()
        available, reason = self._availability_check(now, state)
        if available:
            ready_at = state.get("warmup_ready_at")
            if not isinstance(ready_at, (int, float)) or ready_at <= 0 or ready_at > now:
                ready_at = now
            state.pop("unavailable_reason", None)
            state.update(status="waiting", warmup_ready_at=ready_at, heartbeat=now)
            self.save(state)
            return "ready", "ok"
        deadline = min(end, begin + STOCK_WARMUP_S)
        # docich#7602: 一度 ready を見ても deadline 前の一時的な warmup 逆戻りで
        # skip しない（寄り付き直後のランキングはフラップしうる）。warmup_ready_at
        # は telemetry 用途に留め、猶予の恒久解除には使わない。
        if (self.r.market == "stocks" and reason in WARMUP_REASONS
                and now < deadline):
            state.update(status="warming_up", warmup_deadline=deadline,
                         unavailable_reason=reason, heartbeat=now)
            self.save(state)
            return "warming_up", reason
        return "unavailable", reason

    def _dependency_probe(self, state):
        # docich#7602: slot 待機中の probe でも prestart と同じ warmup 猶予を使う。
        # 寄り付き直後の一時的な warming_up / preopen_empty_ranking で待機を
        # 打ち切らない。
        now = self.clock()
        available, reason = self._availability_check(now, state)
        if not available:
            begin, end = report_window(self.r.market, now)
            deadline = min(end, begin + STOCK_WARMUP_S)
            if (self.r.market == "stocks" and reason in WARMUP_REASONS and now < deadline):
                return
            raise _DependencyUnavailable(reason)

    def tick(self):
        from ...corner_boundary import CornerWaitExpired, program_slot
        with guard(self.g.state_dir / "locks" / f"market-{self.r.market}-corner.lock"):
            state = json.loads(self.path.read_text()) if self.path.exists() else {}
            now = self.clock()
            begin, end = report_window(self.r.market, now)
            recovery = state.get("status") in ("starting", "active", "failed", "restoring")
            pending = (state.get("status") in ("waiting", "warming_up")
                       and state.get("ends_at") == end)
            if not recovery and not pending:
                if not self.r.config.get("enabled", False):
                    return "disabled"
                if not begin <= now < end or state.get("ends_at") == end:
                    return "not_due"
                if self.r.market == "stocks":
                    from .feeds import jpx_open
                    if not jpx_open(self.r.data_root / self.r.config.get("calendar_file", "jpx-calendar.json"), now):
                        return "market_closed_or_calendar_missing"
                state = {"status": "waiting", "requested_at": now, "ends_at": end, "started_at": None}
                self.save(state)
                pending = True
            try:
                if pending:
                    if self.clock() >= state["ends_at"]:
                        state["status"] = "expired"
                        self.save(state)
                        return "expired"
                    availability, availability_reason = self._prestart_availability(state, begin, end)
                    if availability == "warming_up":
                        return "warming_up"
                    if availability != "ready":
                        return self._mark_skipped(state, availability_reason)

                def wait_probe():
                    self._dependency_probe(state)

                with program_slot(self.g, self.path, requested_at=state.get("requested_at", now),
                                  wait_deadline_ts=max(state["ends_at"], now + 60) if recovery else end,
                                  wait_boundary=not recovery, sleep=self.sleep, now=self.clock,
                                  wait_probe=None if recovery else wait_probe):
                    if recovery and (self.clock() >= state["ends_at"] or state["status"] in ("restoring", "failed")):
                        if self.clock() >= state["ends_at"] and state.get("started_at"):
                            cutoff = state["ends_at"] if self.r.market == "stocks" else state["ends_at"] - 1800
                            self.announce(state, "result", result_text(self.r.book.report(cutoff)))
                        return self.restore(state)
                    if self.clock() >= state["ends_at"]:
                        state["status"] = "expired"
                        self.save(state)
                        return "expired"
                    if state["status"] != "active":
                        if recovery:
                            # Crash recovery inside the start window: the state
                            # was saved as "starting" and the process died before
                            # "active" was reached.  The first switch may have
                            # completed, partially run, or never started, and the
                            # previous game may already be stopped — so a pre-start
                            # outcome ("skipped_unavailable") no longer exists and
                            # must never be written: finalizing as skipped without
                            # restoring left the market view on screen and the
                            # original game dead.  Decide from the canonical state:
                            # already-active view is adopted, otherwise the switch
                            # is finished now (coordinator transactions resume).
                            current = self.current()
                            if current != self.view:
                                previous = state.get("previous_game")
                                if current is not None and current != previous:
                                    # The operator (or another corner) chose a
                                    # different game while we were down.  Never
                                    # pull it back; finalize through the restore
                                    # path, which leaves other games untouched.
                                    state.update(status="cancelling", outcome="cancelled_unavailable",
                                                 unavailable_reason="operator_override", heartbeat=self.clock())
                                    self.save(state)
                                    return self.restore(state)
                                result = self.coordinator.switch(self.view) if previous else self.coordinator.start(self.view)
                                self.require(result)
                                if self.current() != self.view:
                                    raise RuntimeError("market view is not canonical")
                            state.update(status="active", started_at=self.clock(), heartbeat=self.clock())
                            self.save(state)
                            self.announce(state, "opening", opening_text(self.r.market, self.r.config))
                        else:
                            # docich#7602: slot 取得直後のチェックでも同じ warmup 判定を
                            # 使い、窓内の一時逆戻りは skip せず warming_up で再試行する。
                            availability, availability_reason = self._prestart_availability(state, begin, end)
                            if availability == "warming_up":
                                return "warming_up"
                            if availability != "ready":
                                return self._mark_skipped(state, availability_reason)
                            state.update(status="starting")
                            if "previous_game" not in state:
                                state["previous_game"] = self.current()
                            self.save(state)
                            result = self.coordinator.switch(self.view) if state["previous_game"] else self.coordinator.start(self.view)
                            self.require(result)
                            if self.current() != self.view:
                                raise RuntimeError("market view is not canonical")
                            state.update(status="active", started_at=self.clock(), heartbeat=self.clock())
                            self.save(state)
                            self.announce(state, "opening", opening_text(self.r.market, self.r.config))
                    frozen = self.r.book.report(begin) if self.r.market == "fx" else None
                    while self.clock() < state["ends_at"]:
                        available, availability_reason = self._availability_check(self.clock(), state)
                        if not available:
                            state.update(status="cancelling", outcome="cancelled_unavailable",
                                        unavailable_reason=availability_reason, heartbeat=self.clock())
                            self.save(state)
                            return self.restore(state)
                        if self.current() != self.view:
                            return self.restore(state)
                        state["heartbeat"] = self.clock()
                        self.save(state)
                        slot = int((self.clock() - state["started_at"]) // 120)
                        observed_at = self.clock()
                        snapshot = self.r.book.snapshot(now=observed_at)
                        health, selector = self._market_inputs()
                        if frozen:
                            text = result_text(frozen) + _sentence(data_quality_brief(snapshot, health, now=observed_at))
                        else:
                            text = slot_text(snapshot, health, selector, self.r.market, now=observed_at)
                        self.announce(state, f"slot-{slot}", text)
                        for fill in snapshot.get("recent_fills", []):
                            if fill["kind"] == "close" and fill["ts"] >= state["started_at"]:
                                self.announce(state, f'close-{fill["ts"]}-{fill["symbol"]}', close_fill_text(fill))
                        self.sleep(min(5, max(0, state["ends_at"] - self.clock())))
                    report = frozen or self.r.book.report(state["ends_at"])
                    self.announce(state, "result", result_text(report))
                    return self.restore(state)
            except _DependencyUnavailable as exc:
                return self._mark_skipped(state, exc.reason)
            except CornerWaitExpired:
                if recovery:
                    # The slot is contended (operator or another corner).  Do
                    # NOT finalize as expired: the market view may already be
                    # canonical from the pre-crash switch, and a terminal
                    # expired state would abandon it on screen with the
                    # original game dead.  Keep the recoverable status so the
                    # next tick retries; once the slot frees, the in-slot
                    # recovery branch restores and reports past ends_at.
                    state["heartbeat"] = self.clock()
                    self.save(state)
                    return "recovery_wait_expired"
                state.update(status="expired", heartbeat=0)
                self.save(state)
                return "expired"
            except BaseException:
                if "outcome" not in state:
                    state["outcome"] = "failed"
                state.update(status="failed", restore_phase="failed", heartbeat=0)
                self.save(state)
                raise


HTML = '''<!doctype html>
<html lang="ja" translate="no">
<head>
<meta charset="utf-8">
<meta name="google" content="notranslate">
<title>docich market</title>
<style>
:root{color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;width:960px;height:540px;overflow:hidden;padding:10px;background:#0b1724;color:#edf4f8;font:14px/1.35 "Hiragino Sans","Yu Gothic","Noto Sans CJK JP",sans-serif}
header{height:48px;display:flex;align-items:flex-start;justify-content:space-between;border-bottom:1px solid #29465c}
h1{font-size:24px;line-height:30px;margin:0}.sub{font-size:11px;color:#9eb4c4}
.badges{display:flex;gap:6px}.badge{border:1px solid #47677d;border-radius:4px;padding:3px 7px;font-size:12px;background:#13283a}
.badge.ok{color:#67dfb2;border-color:#2f8066}.badge.warn,.warn{color:#ffd166}.badge.warn{border-color:#9b7732}
main{display:grid;grid-template-columns:590px 1fr;gap:10px;height:468px;padding-top:8px}
.left,aside{display:flex;flex-direction:column;gap:8px;min-height:0}
.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:6px}.card{background:#13283a;border:1px solid #29465c;border-radius:5px;padding:5px 7px;min-height:52px}
.k{font-size:10px;color:#9eb4c4}.v{font-size:18px;font-weight:700;margin-top:2px}.pos{color:#67dfb2}.neg{color:#ff7d92}.muted{color:#9eb4c4}.tiny{font-size:10px;color:#9eb4c4}
canvas{width:590px;height:138px;background:#08111c;border:1px solid #29465c;border-radius:5px}
.panel{background:#101f2e;border:1px solid #29465c;border-radius:5px;padding:7px;min-height:0;overflow:hidden}
.panel h2{font-size:12px;color:#9eb4c4;margin:0 0 5px;font-weight:600;letter-spacing:.04em}
#positions-panel{flex:1}#feed-panel{height:200px}#fills-panel{flex:1}
.line,.posrow,.fillrow{display:flex;align-items:center;justify-content:space-between;gap:8px;border-top:1px solid #20394d;padding:4px 0;font-size:12px}
.line:first-child,.posrow:first-child,.fillrow:first-child{border-top:0}.sym{font-weight:700}.empty{color:#9eb4c4;padding:8px 0}
</style>
</head>
<body>
<header>
  <div><h1 id="title">取引データ確認中</h1><div class="sub">実資金を使わないシミュレーション / 費用・スリッページ込み / read-only市場データ</div></div>
  <div class="badges"><span class="badge">PAPER</span><span class="badge warn" id="data-badge">確認中</span></div>
</header>
<main>
  <section class="left">
    <div class="cards">
      <div class="card"><div class="k">確定損益</div><div class="v" id="realized">-</div></div>
      <div class="card"><div class="k">含み損益</div><div class="v" id="unrealized">-</div></div>
      <div class="card"><div class="k">保有</div><div class="v" id="positions-count">-</div></div>
      <div class="card"><div class="k">直近発表</div><div class="v" id="report-pnl">-</div><div class="tiny" id="report-note">集計待ち</div></div>
    </div>
    <canvas id="chart" width="590" height="138"></canvas>
    <div class="panel" id="positions-panel"><h2>保有ポジション / 出口条件</h2><div id="positions"><div class="empty">確認中</div></div></div>
  </section>
  <aside>
    <div class="panel" id="feed-panel"><h2>データ入力 / 銘柄選定</h2><div id="feed"></div><div id="selector"></div></div>
    <div class="panel" id="fills-panel"><h2>直近の約定と理由</h2><div id="fills"><div class="empty">確認中</div></div></div>
  </aside>
</main>
<script>
(() => {
"use strict";
const el=(id)=>document.getElementById(id);
const esc=(value)=>String(value ?? "").replace(/[&<>"']/g,(ch)=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[ch]));
const finite=(value)=>{const n=Number(value);return Number.isFinite(n)?n:null};
const yen=(value,signed=true)=>{
  const n=finite(value);if(n===null)return "確認待ち";
  const body=Math.abs(n).toLocaleString("ja-JP",{maximumFractionDigits:0});
  return (signed?(n>0?"+":n<0?"-":""):"")+body+"円";
};
const price=(value)=>{
  const n=finite(value);if(n===null)return "-";
  return n.toLocaleString("ja-JP",{maximumFractionDigits:3});
};
const qty=(value)=>{
  const n=finite(value);if(n===null)return "数量不明";
  return n.toLocaleString("ja-JP",{maximumFractionDigits:2});
};
const reasonLabel=(reason)=>({
  session_end:"時間切れ",risk_stop:"損失限度",stop_loss:"損切り",trailing_stop:"トレーリングストップ",
  take_profit:"利確",max_hold:"保有時間上限",signal_reverse:"逆方向シグナル"
}[reason]||"条件不明");
const statusLabel=(status)=>({
  ok:"健全",stale:"更新停滞",market_closed:"閉場",price_feed_unavailable:"価格入力不可",
  selector_unavailable:"selector入力不可",no_candidates:"候補なし",no_tradeable_quotes:"取引可能気配なし",
  unavailable:"利用不可",disabled:"固定リスト",unknown:"確認中"
}[status]||"確認中");
const feedLabel=(feed)=>({
  file:"承認済みファイル", "market-bridge":"Windows bridge", oanda:"OANDA practice", kabu:"kabu"
}[feed]||"入力源未確認");
const line=(label,value,cls="muted")=>'<div class="line"><span>'+esc(label)+'</span><span class="'+cls+'">'+esc(value)+'</span></div>';
const listText=(values,limit)=>{
  if(!Array.isArray(values))return "";
  return values.filter((value)=>typeof value==="string").slice(0,limit).join(" / ");
};
function renderPositions(positions,market){
  const entries=Object.entries(positions||{});
  if(!entries.length){el("positions").innerHTML='<div class="empty">保有なし</div>';return}
  const unit=market==="stocks"?"株":"通貨";
  el("positions").innerHTML=entries.slice(0,5).map(([symbol,raw])=>{
    const pos=raw||{};
    const side=Number(pos.side)===1?"買い":Number(pos.side)===-1?"売り":"方向不明";
    const exit=pos.exit_state||{};
    const requested=exit.requested_reason;
    const cls=requested?"warn":"muted";
    const stop=finite(exit.stop_price)!==null?'stop '+price(exit.stop_price):'監視中';
    return '<div class="posrow"><span class="sym">'+esc(symbol)+' '+esc(side)+' '+esc(qty(pos.qty))+unit+'</span>'+
      '<span>'+esc(price(pos.entry))+' → '+esc(price(pos.mark))+'</span>'+
      '<span class="'+cls+'">'+esc(requested?reasonLabel(requested)+"待ち":stop)+'</span></div>';
  }).join("")+(entries.length>5?'<div class="line"><span class="muted">ほか</span><span>'+(entries.length-5)+'件</span></div>':"");
}
function renderFeed(d){
  const health=d.health||{};
  const asOf=finite(health.as_of ?? d.as_of),marketAsOf=finite(health.market_as_of ?? d.market_as_of);
  const heartbeatAge=asOf!==null?Math.max(0,Date.now()/1000-asOf):null;
  const workerStale=heartbeatAge!==null&&heartbeatAge>20;
  const workerStatus=workerStale?"stale":(health.status||(d.stale?"stale":"unknown"));
  const lines=[line("feed",feedLabel(d.feed)),line("worker",statusLabel(workerStatus),workerStatus==="ok"&&!d.stale?"ok":"warn")];
  const age=(asOf!==null&&marketAsOf!==null&&marketAsOf>0)?Math.max(0,asOf-marketAsOf):null;
  lines.push(line("最新価格",age===null?"確認待ち":"約"+Math.round(age)+"秒前",age!==null&&age<=20?"ok":"warn"));
  lines.push(line("entry",health.allow_entries===true?"許可":health.allow_entries===false?"停止":"未確認",health.allow_entries===true?"ok":"warn"));
  const accepted=Number.isInteger(health.accepted_quotes)?health.accepted_quotes:null;
  const rejected=Array.isArray(health.rejected_quotes)?health.rejected_quotes.length:0;
  lines.push(line("quote",accepted===null?"確認待ち":"受理"+accepted+" / 除外"+rejected,rejected?"warn":"muted"));
  if(health.risk_stopped||d.risk_stopped)lines.push(line("risk","日次損失限度で停止","warn"));
  if(health.pending_liquidation||d.pending_liquidation)lines.push(line("exit","決済待ちあり","warn"));
  el("feed").innerHTML=lines.join("");
  const bad=d.stale||workerStale||workerStatus!=="ok";
  el("data-badge").textContent=bad?"データ要確認":"データ入力中";
  el("data-badge").className="badge "+(bad?"warn":"ok");
}
function renderSelector(d){
  const health=d.health||{};
  if(d.market!=="stocks"){
    const fixed=listText(d.configured_symbols,4);
    el("selector").innerHTML=line("銘柄",fixed?"固定 "+fixed:"固定リスト");
    return;
  }
  const raw=(d.selector&&Object.keys(d.selector).length)?d.selector:(health.selector||{});
  if(raw.enabled!==true){
    const fixed=listText(raw.symbols,4)||listText(d.configured_symbols,4);
    el("selector").innerHTML=line("selector","固定リスト")+line("銘柄",fixed||"確認待ち");
    return;
  }
  const focused=listText(raw.focused_symbols||raw.symbols,4);
  const held=listText(raw.held_symbols,3);
  const lines=[line("selector",statusLabel(raw.status||"unknown"),raw.status==="ok"?"ok":"warn"),
    line("注目",focused||(raw.ready===false?"準備中":"候補なし"),focused?"ok":"muted")];
  if(held)lines.push(line("保有pin",held,"muted"));
  el("selector").innerHTML=lines.join("");
}
function renderFills(fills){
  const rows=(Array.isArray(fills)?fills:[]).slice(0,7);
  if(!rows.length){el("fills").innerHTML='<div class="empty">約定なし</div>';return}
  el("fills").innerHTML=rows.map((fill)=>{
    const row=fill||{};
    const close=row.kind==="close";
    const side=Number(row.side)===1?"買い":Number(row.side)===-1?"売り":"";
    const main=close?"決済 "+yen(row.net_pnl_jpy):"新規 "+side+" "+qty(row.qty);
    const n=finite(row.net_pnl_jpy);
    const cls=close?(n===null?"muted":n<0?"neg":"pos"):"muted";
    const detail=close?reasonLabel(row.reason):price(row.price);
    return '<div class="fillrow"><span><b>'+esc(row.symbol||"不明")+'</b> '+esc(main)+'</span><span class="'+cls+'">'+esc(detail)+'</span></div>';
  }).join("");
}
function drawChart(values){
  const canvas=el("chart"),ctx=canvas.getContext("2d");
  const xs=(Array.isArray(values)?values:[]).map(Number).filter(Number.isFinite);
  ctx.clearRect(0,0,canvas.width,canvas.height);
  if(xs.length<2)return;
  const lo=Math.min(...xs),hi=Math.max(...xs),span=(hi-lo)||1;
  if(lo<0&&hi>0){
    const zero=canvas.height-10-((0-lo)/span)*(canvas.height-22);
    ctx.strokeStyle="#365066";ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(0,zero);ctx.lineTo(canvas.width,zero);ctx.stroke();
  }
  ctx.strokeStyle="#61d4b3";ctx.lineWidth=2;ctx.beginPath();
  xs.forEach((value,index)=>{
    const x=6+index*(canvas.width-12)/(xs.length-1);
    const y=canvas.height-10-((value-lo)/span)*(canvas.height-22);
    if(index)ctx.lineTo(x,y);else ctx.moveTo(x,y);
  });
  ctx.stroke();
}
async function refresh(){
  try{
    const response=await fetch('/api/trading/dashboard',{cache:'no-store'});
    if(!response.ok)throw Error("dashboard unavailable");
    const d=await response.json();
    el("title").textContent=d.title||"取引データ確認中";
    el("realized").textContent=yen(d.realized_jpy);
    el("realized").className="v "+((finite(d.realized_jpy)||0)<0?"neg":"pos");
    el("unrealized").textContent=yen(d.unrealized_jpy);
    el("unrealized").className="v "+((finite(d.unrealized_jpy)||0)<0?"neg":"pos");
    el("positions-count").textContent=Object.keys(d.positions||{}).length+"件";
    const report=d.report;
    el("report-pnl").textContent=report?yen(report.period_pnl_jpy):"発表待ち";
    el("report-note").textContent=report?(report.complete?"確定":"暫定"):"集計待ち";
    renderPositions(d.positions,d.market);
    renderFeed(d);
    renderSelector(d);
    renderFills(d.recent_fills);
    drawChart(d.chart);
  }catch(error){
    el("feed").innerHTML='<div class="line"><span>dashboard</span><span class="warn">データを確認できません</span></div>';
    el("data-badge").textContent="データ未確認";el("data-badge").className="badge warn";
  }
}
refresh();setInterval(refresh,3000);
})();
</script>
</body>
</html>'''


def serve(runtime):
    # HTTPServer is single-threaded: its SQLite connection stays on this thread.
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/":
                body, kind = HTML.encode(), "text/html; charset=utf-8"
            elif self.path == "/api/trading/dashboard":
                body, kind = json.dumps(runtime.status(), ensure_ascii=False).encode(), "application/json"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            self.send_error(405)

        def log_message(self, *args):
            pass
    HTTPServer(("127.0.0.1", PORTS[runtime.market]), Handler).serve_forever()
