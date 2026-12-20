"""Step 2 fake market-data provider: readiness contract, fail-closed normalization, skip/cancel persistence."""

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from docich.trading.markets.core import report_window
from docich.trading.markets.fake_provider import FakeMarketDataProvider
from docich.trading.markets.program import MarketCorner, provider_readiness


def moment(text="2026-09-16T03:10:00+09:00"):
    return datetime.fromisoformat(text).timestamp()


class ProviderContractTests(unittest.TestCase):
    def test_fake_fail_and_recover(self):
        p = FakeMarketDataProvider()
        self.assertEqual(p.readiness(1.0, None), (True, "ok"))
        p.fail("down")
        self.assertEqual(p.readiness(1.0, None), (False, "down"))
        p.recover()
        self.assertEqual(p.readiness(1.0, None), (True, "ok"))

    def test_bool_and_valid_tuple_are_accepted(self):
        class Ready:
            def readiness(self, now, state):
                return True

        class Tuple:
            def readiness(self, now, state):
                return False, "maintenance"

        self.assertEqual(provider_readiness(Ready(), 1.0), (True, "ok"))
        self.assertEqual(provider_readiness(Tuple(), 1.0), (False, "maintenance"))

    def test_unknown_shapes_are_fail_closed(self):
        class Shape:
            def __init__(self, value):
                self.value = value

            def readiness(self, now, state):
                return self.value

        for value in (None, (), (True,), ("yes", "ok"), (1, "ok"), (True, ""), {"ready": True}, [True, "ok"], object()):
            with self.subTest(value=value):
                self.assertEqual(provider_readiness(Shape(value), 1.0), (False, "invalid_readiness_result"))

    def test_exception_is_fail_closed(self):
        class Broken:
            def readiness(self, now, state):
                raise RuntimeError("socket gone")

        self.assertEqual(provider_readiness(Broken(), 1.0), (False, "provider_readiness_error"))

    def test_missing_readiness_is_fail_closed(self):
        self.assertEqual(provider_readiness(object(), 1.0), (False, "provider_readiness_missing"))


class FakeProviderCornerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.g_state = self.root / "state"
        self.g_state.mkdir()
        (self.root / "soren" / "tmp" / "state").mkdir(parents=True, exist_ok=True)
        self.g = SimpleNamespace(state_dir=self.g_state, repo_root=self.root,
                                 webui=SimpleNamespace(soren_root=str(self.root / "soren")),
                                 config_path=self.root / "docich.toml")

    def tearDown(self):
        self.tmp.cleanup()

    def _runtime(self, market="fx"):
        return SimpleNamespace(market=market, config={"enabled": True}, g=self.g,
                               corner_path=self.g_state / f"market-{market}-corner.json",
                               data_root=self.g_state / "market-data",
                               settings_path=self.root / "market.toml",
                               book=SimpleNamespace(
                                   report=lambda c: {"title": "FX", "period_pnl_jpy": 0, "complete": True,
                                                     "closed_trades": 0, "closed_net_pnl_jpy": 0,
                                                     "last": {"positions": {}}},
                                   snapshot=lambda now: {}))

    def _write_jpx_calendar(self):
        data_root = self.g_state / "market-data"
        data_root.mkdir(parents=True, exist_ok=True)
        (data_root / "jpx-calendar.json").write_text(json.dumps({
            "valid_from": "2026-09-01", "valid_through": "2026-09-30",
            "sessions": ["2026-09-16"],
        }))

    def _stock_corner(self, provider, now_box, *, clock_step=120, on_sleep=None):
        current = ["sorengame"]
        calls = []

        def switch(game):
            calls.append(("switch", game))
            current[0] = game
            return SimpleNamespace(status="succeeded")

        def start(game):
            calls.append(("start", game))
            current[0] = game
            return SimpleNamespace(status="succeeded")

        def stop():
            calls.append(("stop",))
            current[0] = None
            return SimpleNamespace(status="succeeded")

        def sleep(seconds):
            if on_sleep is not None:
                on_sleep()
            now_box[0] += max(seconds, clock_step)

        coordinator = SimpleNamespace(switch=switch, start=start, stop=stop)
        corner = MarketCorner(self._runtime("stocks"), clock=lambda: now_box[0], sleep=sleep,
                              coordinator=coordinator, overlay=lambda *a, **k: None,
                              speech=lambda *a, **k: None, provider=provider)
        corner.current = lambda: current[0]
        return corner, calls, current

    def _corner(self, provider, now):
        coordinator = SimpleNamespace(switch=lambda game: SimpleNamespace(status="succeeded"),
                                      start=lambda game: SimpleNamespace(status="succeeded"))
        corner = MarketCorner(self._runtime(), clock=lambda: now, sleep=lambda s: None,
                              coordinator=coordinator, provider=provider)
        return corner

    def test_prestart_skip_persists(self):
        fake = FakeMarketDataProvider().fail("down")
        now = moment()
        corner = self._corner(fake, now)
        corner.current = lambda: None
        self.assertEqual(corner.tick(), "skipped_unavailable")
        state = json.loads(corner.path.read_text())
        self.assertEqual(state["status"], "skipped_unavailable")
        self.assertEqual(state["unavailable_reason"], "down")
        self.assertEqual(corner.tick(), "not_due")

    def test_unknown_readiness_prestart_skips(self):
        class Unknown:
            def readiness(self, now, state):
                return None

        now = moment()
        corner = self._corner(Unknown(), now)
        corner.current = lambda: None
        self.assertEqual(corner.tick(), "skipped_unavailable")
        state = json.loads(corner.path.read_text())
        self.assertEqual(state["unavailable_reason"], "invalid_readiness_result")

    def test_active_cancel_persists(self):
        fake = FakeMarketDataProvider().fail("down")
        now = moment()
        begin, end = report_window("fx", now)
        initial = {"status": "active", "requested_at": now - 600, "ends_at": end,
                   "started_at": now - 600, "heartbeat": now - 1,
                   "previous_game": "sorengame", "deliveries": {}}
        corner = self._corner(fake, now)
        corner.current = lambda: "fx-paper-view"
        corner.path.write_text(json.dumps(initial))
        self.assertEqual(corner.tick(), "cancelled_unavailable")
        state = json.loads(corner.path.read_text())
        self.assertEqual(state["status"], "cancelled_unavailable")
        self.assertEqual(state["outcome"], "cancelled_unavailable")
        self.assertEqual(corner.tick(), "not_due")

    def test_recovery_clears_readiness(self):
        fake = FakeMarketDataProvider().fail("down")
        corner = self._corner(fake, moment("2026-09-16T03:05:00+09:00"))
        self.assertEqual(corner._availability_check(1.0, {}), (False, "down"))
        fake.recover()
        self.assertEqual(corner._availability_check(1.0, {}), (True, "ok"))

    def test_no_provider_stays_available(self):
        corner = self._corner(None, moment())
        self.assertEqual(corner._availability_check(1.0, {}), (True, "ok"))


    def test_stock_warming_waits_without_slot_then_starts_when_ready(self):
        self._write_jpx_calendar()
        fake = FakeMarketDataProvider().fail("preopen_empty_ranking")
        now = [moment("2026-09-16T09:00:10+09:00")]
        corner, calls, current = self._stock_corner(fake, now)

        self.assertEqual(corner.tick(), "warming_up")
        state = json.loads(corner.path.read_text())
        self.assertEqual(state["status"], "warming_up")
        self.assertEqual(state["unavailable_reason"], "preopen_empty_ranking")
        begin, _ = report_window("stocks", now[0])
        self.assertEqual(state["warmup_deadline"], begin + 180)
        self.assertEqual(calls, [])
        self.assertEqual(current[0], "sorengame")
        queue_file = (self.root / "soren" / "tmp" / "state" / "docich_program_queue"
                      / "market-stocks-corner.json")
        self.assertFalse(queue_file.exists(), "warming must not occupy the shared program slot")

        fake.recover()
        now[0] += 60
        self.assertEqual(corner.tick(), "completed")
        self.assertIn(("switch", "stock-paper-view"), calls)
        state = json.loads(corner.path.read_text())
        self.assertEqual(state["status"], "completed")
        self.assertEqual(state["outcome"], "completed")

    def test_stock_warming_hard_failure_skips_before_deadline(self):
        self._write_jpx_calendar()
        fake = FakeMarketDataProvider().fail("warming_up")
        now = [moment("2026-09-16T09:00:10+09:00")]
        corner, calls, current = self._stock_corner(fake, now)

        self.assertEqual(corner.tick(), "warming_up")
        fake.fail("bridge_unreachable")
        now[0] += 30
        self.assertEqual(corner.tick(), "skipped_unavailable")
        state = json.loads(corner.path.read_text())
        self.assertEqual(state["unavailable_reason"], "bridge_unreachable")
        self.assertEqual(calls, [])
        self.assertEqual(current[0], "sorengame")

    def test_stock_warming_deadline_skips_without_switching(self):
        self._write_jpx_calendar()
        fake = FakeMarketDataProvider().fail("preopen_empty_ranking")
        now = [moment("2026-09-16T09:03:00+09:00")]
        corner, calls, current = self._stock_corner(fake, now)

        self.assertEqual(corner.tick(), "skipped_unavailable")
        state = json.loads(corner.path.read_text())
        self.assertEqual(state["status"], "skipped_unavailable")
        self.assertEqual(state["unavailable_reason"], "preopen_empty_ranking")
        self.assertEqual(calls, [])
        self.assertEqual(current[0], "sorengame")
        self.assertEqual(corner.tick(), "not_due")

    def test_fx_does_not_treat_preopen_ranking_as_warmup(self):
        fake = FakeMarketDataProvider().fail("preopen_empty_ranking")
        now = moment()
        corner = self._corner(fake, now)
        corner.current = lambda: None
        self.assertEqual(corner.tick(), "skipped_unavailable")

    def test_ready_then_rewarming_during_boundary_wait_skips_before_switch(self):
        self._write_jpx_calendar()
        fake = FakeMarketDataProvider()
        now = [moment("2026-09-16T09:00:10+09:00")]
        queue = self.root / "soren" / "tmp" / ".comment_queue"
        queue.mkdir(parents=True)
        (queue / "comment_announce_1_2_3_chat.txt").write_text("x")
        slept = []

        def on_sleep():
            slept.append(len(slept) + 1)
            if len(slept) == 1:
                fake.fail("preopen_empty_ranking")

        corner, calls, current = self._stock_corner(fake, now, on_sleep=on_sleep)
        self.assertEqual(corner.tick(), "skipped_unavailable")
        state = json.loads(corner.path.read_text())
        self.assertEqual(state["status"], "skipped_unavailable")
        self.assertEqual(state["unavailable_reason"], "preopen_empty_ranking")
        self.assertEqual(calls, [])
        self.assertEqual(current[0], "sorengame")
        self.assertTrue(slept)


if __name__ == "__main__":
    unittest.main()
