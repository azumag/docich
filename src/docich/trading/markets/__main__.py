"""Market worker, show runner and improvement entry points (all paper-only)."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import json
import math
import os
from pathlib import Path
import time
import tomllib

from .core import JST, Limits, PaperBook, TITLES, dt, report_window
from .feeds import FeedUnavailable, fx_week_open, jpx_open, read_news, read_quotes
from .lab import active_policy, advance_challenger, promotion_assessment, propose, write_json
from .selector import active_selector_policy, read_file_candidates, select_universe
from .selector_lab import (advance_selector_challenger, finalize_selector_challenger,
                           propose_selector)

# Hard-close backstop for stocks paper positions: positions still open at
# end - 30s (09:59:30) are force-flattened regardless of exit policy, so the
# 10:00 report is normally flat.  Exit fills stay all-or-none liquidity-gated;
# the intent latches and retries each tick while quotes flow.
SESSION_FLAT_BACKSTOP_S = 30.0


@contextmanager
def guard(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


class Runtime:
    def __init__(self, g, market: str, settings: Path):
        self.g, self.market = g, market
        self.settings_path = settings
        self.settings = tomllib.loads(settings.read_text())
        self.config = self.settings[market]
        if self.config.get("mode", "paper") != "paper":
            raise ValueError("only paper mode is available")
        if type(self.config.get("enabled", False)) is not bool:
            raise ValueError("enabled must be a boolean")
        self.limits = Limits(**{**{"lot": 100 if market == "stocks" else 1000}, **self.config.get("limits", {})})
        self.root = g.state_dir / "market-paper" / market
        self.data_root = g.state_dir / "market-data"
        self.corner_path = g.state_dir / f"market-{market}-corner.json"
        self.book = PaperBook(self.root / "paper.sqlite3", market, self.limits)

    def _improvement_agents(self) -> str:
        """Select legacy or direct-only AI chain without mixing fallbacks."""
        raw = self.settings.get("ai", {})
        if not isinstance(raw, dict):
            return ""
        flag = os.environ.get("DOCICH_MARKET_PAPER_DIRECT_ENABLED", "0")
        if flag == "1":
            value = raw.get("direct_agents", "")
            agents = value.strip() if isinstance(value, str) else ""
            if not agents:
                return ""
            from ...llm.policy import direct_chain

            try:
                direct_chain(agents, os.environ, max_agents=8)
            except (TypeError, ValueError):
                return ""
            return agents
        if flag != "0":
            return ""
        value = raw.get("agents", "")
        if isinstance(value, str) and value.strip():
            return value.strip()
        profile = tomllib.loads(self.g.config_path.read_text())
        fallback = profile.get("paper_corner", {}).get("improve_agents", "")
        if not isinstance(fallback, str):
            return ""
        from ...llm.policy import resolve_toml_chain
        try:
            return resolve_toml_chain(profile, fallback)
        except ValueError:
            return ""

    def _selector_state(self) -> dict:
        path = self.root / "selector-state.json"
        try:
            raw = json.loads(path.read_text())
            return raw if isinstance(raw, dict) else {}
        except (OSError, ValueError, TypeError):
            return {}

    def _stock_quote_config(self, *, now: float, begin: float) -> tuple[dict, dict, list]:
        selector_config = self.config.get("selector", {})
        selector_enabled = isinstance(selector_config, dict) and selector_config.get("enabled", False)
        held = sorted(self.book.state().get("positions", {}).keys())
        forward_symbols = []
        if not selector_enabled:
            selection = {"enabled": False, "ready": True, "status": "disabled",
                         "symbols": self.config.get("symbols", [])}
            candidates = []
        else:
            previous = self._selector_state()
            candidates = []
            try:
                selector_feed = selector_config.get("feed", "file")
                policy = active_selector_policy(self.root)
                if selector_feed == "file":
                    candidates = read_file_candidates(selector_config, self.data_root, now, policy)
                elif selector_feed == "market-bridge":
                    from .selector_features import read_market_bridge_candidates
                    previous_focused = previous.get("focused_symbols", [])
                    if not isinstance(previous_focused, list):
                        previous_focused = []
                    tracked_symbols = tuple(dict.fromkeys(held + previous_focused))
                    candidates, _feature_diagnostics = read_market_bridge_candidates(
                        selector_config, self.data_root, self.root, now, policy,
                        envelope_file=self.config.get("envelope_file"),
                        tracked_symbols=tracked_symbols)
                else:
                    raise FeedUnavailable("dynamic stock selector provider is not configured")
                last_replaced = float(previous.get("last_replaced_at", 0) or 0)
                if not math.isfinite(last_replaced) or last_replaced < 0 or last_replaced > now:
                    last_replaced = 0
                selection = select_universe(
                    candidates, policy, now=now,
                    current_symbols=previous.get("focused_symbols", []),
                    held_symbols=held,
                    last_replaced_at=last_replaced,
                    session_start=begin,
                )
                selection.update(enabled=True, status="ok")
                try:
                    assessment = advance_selector_challenger(
                        self.root, candidates, now=now, session_start=begin,
                    )
                    forward_symbols = assessment.pop("forward_symbols", [])
                    if not isinstance(forward_symbols, list):
                        forward_symbols = []
                    write_json(self.root / "selector-experiment-status.json", {**assessment, "as_of": now})
                except (OSError, ValueError, RuntimeError, KeyError, TypeError, ArithmeticError) as exc:
                    # Experimental selector evaluation cannot stop the primary selector.
                    write_json(self.root / "selector-experiment-status.json",
                               {"status": "failed", "error": type(exc).__name__, "as_of": now})
            except (FeedUnavailable, OSError, ValueError, KeyError, TypeError, ArithmeticError):
                # Scanner failure must never open new positions, but a held position
                # remains pinned so its exit quote can still be refreshed.
                selection = {
                    "enabled": True, "ready": False, "status": "unavailable",
                    "symbols": held, "focused_symbols": [], "held_symbols": held,
                    "ranking": [], "changed": False,
                    "last_replaced_at": previous.get("last_replaced_at", 0),
                    "policy": previous.get("policy", "unavailable"), "as_of": now,
                }

        if self.config.get("feed") == "market-bridge":
            try:
                # Holdings stay ahead of exploration even when the dynamic
                # selector is disabled, so exit-only monitoring can continue.
                selection["symbols"] = list(dict.fromkeys(held + list(selection.get("symbols", []))))
                subscription_symbols = list(dict.fromkeys(
                    list(selection.get("symbols", [])) + list(forward_symbols)))[:20]
                from .market_bridge import subscriptions_path, write_desired_subscriptions
                write_desired_subscriptions(
                    subscriptions_path(self.data_root, "stocks"), "stocks",
                    subscription_symbols, updated_at=now)
            except (OSError, ValueError, KeyError, TypeError, ImportError):
                # If the desired quote set cannot reach the single publisher,
                # new entries must stop. Existing envelope quotes may still be
                # read below, but no missing price is fabricated.
                selection["ready"] = False
                selection["status"] = "subscription_write_failed"
        if selector_enabled:
            write_json(self.root / "selector-state.json", selection)
        quote_config = dict(self.config)
        quote_symbols = list(selection["symbols"])
        if (selector_enabled and self.config.get("feed") == "market-bridge"
                and isinstance(selector_config, dict)
                and selector_config.get("feed") == "market-bridge"):
            by_symbol = {candidate.symbol: candidate for candidate in candidates}
            quote_symbols = [
                symbol for symbol in quote_symbols
                if symbol in held or getattr(by_symbol.get(symbol), "tradeable", None) is True
            ]
        quote_config["symbols"] = quote_symbols
        return quote_config, selection, candidates

    def tick(self, *, clock=time.time) -> dict:
        if not self.config.get("enabled", False):
            return {"status": "disabled", "mode": "paper"}
        with guard(self.root / "worker.lock"):
            now = clock()
            begin, end = report_window(self.market, now)
            policy = active_policy(self.root)
            open_market = (fx_week_open(now) if self.market == "fx" else
                           jpx_open(self.data_root / self.config.get("calendar_file", "jpx-calendar.json"), now))
            reason, quotes = "market_closed", []
            selector = {"enabled": False, "ready": True, "status": "disabled",
                        "symbols": self.config.get("symbols", [])}
            quote_config = self.config
            if open_market:
                try:
                    if self.market == "stocks":
                        quote_config, selector, _ = self._stock_quote_config(now=now, begin=begin)
                    if quote_config.get("symbols"):
                        quotes = read_quotes(quote_config, self.market, self.data_root, now)
                        if self.market == "stocks" and selector.get("status") == "unavailable":
                            reason = "selector_unavailable"
                        else:
                            reason = "ok" if quotes else "no_tradeable_quotes"
                    else:
                        if self.market == "stocks" and selector.get("status") == "unavailable":
                            reason = "selector_unavailable"
                        else:
                            reason = "no_candidates" if selector.get("enabled") else "price_feed_unavailable"
                except (FeedUnavailable, OSError, ValueError, KeyError, TypeError):
                    reason = "price_feed_unavailable"
                    if self.market == "stocks":
                        selector["ready"] = False
            now = clock()
            begin, end = report_window(self.market, now)
            allow_entries = open_market
            force_flat = False
            entry_cutoff = end
            selector_policy_version = selector.get("policy", "disabled")
            if self.market == "stocks":
                try:
                    lease = json.loads(self.corner_path.read_text())
                except (OSError, ValueError):
                    lease = {}
                try:
                    selector_policy = active_selector_policy(self.root)
                    selector_policy_version = selector_policy.version
                    entry_cutoff = max(begin, end - policy.max_hold_s - selector_policy.exit_buffer_s)
                except (OSError, ValueError, KeyError, TypeError, ArithmeticError):
                    # Invalid explicit selector policy is a hard no-entry state.
                    entry_cutoff = begin
                    selector["ready"] = False
                    selector_policy_version = "invalid"
                allow_entries = (open_market and selector.get("ready", True) and begin <= now < entry_cutoff
                                 and lease.get("status") == "active" and lease.get("ends_at") == end
                                 and 0 <= now - lease.get("heartbeat", 0) <= 20)
                # Entries are denied for many transient reasons that are NOT a
                # reason to liquidate holdings: selector warm-up, a lease
                # heartbeat gap, the entry cutoff (09:44-ish) or a cancelled
                # corner.  Flattening everything at the first denied tick
                # killed positions hours before the session end with a false
                # 'session_end' reason.  Holdings keep their normal exit
                # policy (stop/take/max_hold/trailing) and are only force-
                # flattened at the hard close backstop, end - 30s == 09:59:30,
                # so the 10:00 report still sees flat books in the normal case.
                force_flat = now >= end - SESSION_FLAT_BACKSTOP_S
            result = self.book.process(quotes, policy, now=now, allow_entries=allow_entries, force_flat=force_flat)
            try:
                advance_challenger(self.book, self.root, quotes, now=now, allow_entries=allow_entries, force_flat=force_flat)
            except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
                write_json(self.root / "experiment-status.json", {"status": "failed", "error": type(exc).__name__, "as_of": now})
            cutoff = end if self.market == "stocks" else begin
            if now >= cutoff and (self.market == "fx" or lease.get("ends_at") == cutoff):
                self.book.report(cutoff)
            result.update(status=reason, market=self.market, mode="paper", allow_entries=allow_entries)
            # docich#7602: 欠損銘柄を観測可能にする。quote のある銘柄の exit は
            # 阻害せず、欠損銘柄の保有分は quote 不在＝ fail-closed 据え置き。
            wanted_symbols = {q for q in (quote_config.get("symbols") or []) if isinstance(q, str)}
            got_symbols = {q.symbol for q in quotes}
            missing_symbols = sorted(wanted_symbols - got_symbols)
            if missing_symbols:
                result["missing_symbols"] = missing_symbols
            if self.market == "stocks":
                result["selector"] = {
                    "enabled": bool(selector.get("enabled")),
                    "ready": bool(selector.get("ready", True)),
                    "status": selector.get("status", "unknown"),
                    "focused_count": len(selector.get("focused_symbols", selector.get("symbols", []))),
                    "held_count": len(selector.get("held_symbols", [])),
                    "policy": selector_policy_version,
                    "entry_cutoff_at": entry_cutoff,
                }
            write_json(self.root / "health.json", result)
            return result

    def improve(self, *, now: float) -> dict:
        if not self.config.get("enabled", False):
            return {"status": "disabled"}
        with guard(self.root / "improve.lock"):
            news = read_news(self.settings.get("news", {}).get("rss_urls", []), now)
            write_json(self.root / "news.json", {"as_of": now, "items": news, "status": "ok" if news else "unavailable"})
            agents = self._improvement_agents()
            result = propose(self.book, self.root, self.g, agents=agents, news=news, now=now)
            write_json(self.root / "improvement-status.json", {**result, "as_of": now})
            if self.market == "stocks":
                selector_result = finalize_selector_challenger(
                    self.root, now=now, has_positions=bool(self.book.state().get("positions")),
                )
                # Start/replay a proposal only when there is no challenger still
                # collecting or waiting for the main PAPER account to flatten.
                if selector_result.get("status") not in {"collecting", "awaiting_flat"}:
                    row = self.book.db.execute(
                        "SELECT id,body FROM reports ORDER BY rowid DESC LIMIT 1"
                    ).fetchone()
                    if row:
                        selector_result = propose_selector(
                            self.root, self.g, agents=agents, report_id=row[0],
                            report=json.loads(row[1]), now=now,
                        )
                result = {**result, "selector_improvement": selector_result}
                write_json(self.root / "improvement-status.json", {**result, "as_of": now})
            return result

    def status(self) -> dict:
        now = time.time()
        result = self.book.snapshot(now=now)
        for key, filename in (("health", "health.json"), ("news", "news.json"),
                              ("experiment", "experiment-status.json"),
                              ("selector", "selector-state.json"),
                              ("selector_features", "selector-feature-diagnostics.json"),
                              ("selector_improvement", "selector-improvement-status.json"),
                              ("selector_experiment", "selector-experiment-status.json")):
            path = self.root / filename
            try:
                result[key] = json.loads(path.read_text())
            except (OSError, ValueError):
                result[key] = {}
        feed = self.config.get("feed", "file")
        result["feed"] = feed if isinstance(feed, str) else "unknown"
        configured = self.config.get("symbols", [])
        result["configured_symbols"] = ([symbol for symbol in configured if isinstance(symbol, str)][:20]
                                        if isinstance(configured, list) else [])
        row = self.book.db.execute("SELECT body FROM reports ORDER BY rowid DESC LIMIT 1").fetchone()
        result["report"] = json.loads(row[0]) if row else None
        result["chart"] = [json.loads(r[0])["equity_jpy"] for r in reversed(list(self.book.db.execute("SELECT body FROM metrics ORDER BY ts DESC LIMIT 120")))]
        result["promotion"] = promotion_assessment(self.book, active_policy(self.root))
        return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="docich stocks/FX paper-only programs")
    parser.add_argument("--config", type=Path)
    parser.add_argument("--markets-config", type=Path)
    parser.add_argument("--market", required=True, choices=tuple(TITLES))
    parser.add_argument("command", choices=("worker", "tick", "corner", "improve", "status", "dashboard"))
    args = parser.parse_args(argv)
    from ...config import load_global
    root = Path(__file__).resolve().parents[4]
    g = load_global(root, args.config)
    runtime = Runtime(g, args.market, args.markets_config or root / "config/market-paper.toml")
    try:
        if args.command == "worker":
            while True:
                try:
                    runtime.tick()
                except (OSError, ValueError, RuntimeError) as exc:
                    write_json(runtime.root / "health.json", {"status": "failed", "error": type(exc).__name__, "as_of": time.time(), "mode": "paper"})
                time.sleep(5)
        elif args.command == "tick":
            print(json.dumps(runtime.tick(), ensure_ascii=False))
        elif args.command == "improve":
            print(json.dumps(runtime.improve(now=time.time()), ensure_ascii=False))
        elif args.command == "corner":
            from .program import MarketCorner
            provider = None
            if runtime.config.get("feed") == "market-bridge":
                from .market_bridge import reader_for_runtime
                provider = reader_for_runtime(runtime)
            print(MarketCorner(runtime, provider=provider).tick())
        elif args.command == "dashboard":
            from .program import serve
            serve(runtime)
        else:
            print(json.dumps(runtime.status(), ensure_ascii=False))
    except BlockingIOError:
        print("already-running")
    finally:
        runtime.book.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
