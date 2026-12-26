#!/usr/bin/env python3
import importlib.util
import os
import pathlib
import tempfile
import unittest
from unittest.mock import patch


ROOT = pathlib.Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("fetch_market", ROOT / "lib" / "fetch_market.py")
fetch_market = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(fetch_market)


class FetchMarketTest(unittest.TestCase):
    def test_render_includes_available_pairs_in_fixed_order(self):
        self.assertEqual(
            fetch_market.render({"USD/JPY": 150.12, "EUR/JPY": 160.34, "GBP/JPY": 190.56}),
            "【為替レート】\nUSD/JPY: 150.12\nEUR/JPY: 160.34\nGBP/JPY: 190.56\n",
        )

    def test_root_env_override_wins_over_eloop_root(self):
        with patch.dict(
            os.environ,
            {"MARKET_FETCH_ROOT": "/tmp/market-runtime", "ELOOP_LIB_DIR": "/tmp/eloop-runtime"},
            clear=True,
        ):
            self.assertEqual(fetch_market._default_root_dir(), "/tmp/market-runtime")

    def test_eloop_root_is_production_fallback(self):
        with patch.dict(os.environ, {"ELOOP_LIB_DIR": "/tmp/eloop-runtime"}, clear=True):
            self.assertEqual(fetch_market._default_root_dir(), "/tmp/eloop-runtime")

    def test_soren_root_wins_over_eloop_root(self):
        with patch.dict(
            os.environ,
            {"SOREN_ROOT": "/tmp/soren-runtime", "ELOOP_LIB_DIR": "/tmp/eloop-runtime"},
            clear=True,
        ):
            self.assertEqual(fetch_market._default_root_dir(), "/tmp/soren-runtime")

    def test_success_writes_output_and_cache(self):
        attrs = {name: getattr(fetch_market, name) for name in ("TMP_DIR", "TMP_STATE_DIR", "OUTFILE", "LAST_CACHE")}
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = pathlib.Path(tmp)
                state = root / "state"
                fetch_market.TMP_DIR = str(root)
                fetch_market.TMP_STATE_DIR = str(state)
                fetch_market.OUTFILE = str(root / "market.txt")
                fetch_market.LAST_CACHE = str(state / ".market_last_success.txt")
                with patch.object(fetch_market, "fetch_rates", return_value={"USD/JPY": 150.12}):
                    self.assertEqual(fetch_market.main(), 0)
                text = pathlib.Path(fetch_market.OUTFILE).read_text(encoding="utf-8")
                self.assertIn("USD/JPY: 150.12", text)
                self.assertEqual(pathlib.Path(fetch_market.LAST_CACHE).read_text(encoding="utf-8"), text)
        finally:
            for name, value in attrs.items():
                setattr(fetch_market, name, value)

    def test_failure_restores_cache(self):
        attrs = {name: getattr(fetch_market, name) for name in ("TMP_DIR", "TMP_STATE_DIR", "OUTFILE", "LAST_CACHE")}
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = pathlib.Path(tmp)
                state = root / "state"
                state.mkdir()
                fetch_market.TMP_DIR = str(root)
                fetch_market.TMP_STATE_DIR = str(state)
                fetch_market.OUTFILE = str(root / "market.txt")
                fetch_market.LAST_CACHE = str(state / ".market_last_success.txt")
                pathlib.Path(fetch_market.LAST_CACHE).write_text("cached\n", encoding="utf-8")
                with patch.object(fetch_market, "fetch_rates", return_value=None):
                    self.assertEqual(fetch_market.main(), 0)
                self.assertEqual(pathlib.Path(fetch_market.OUTFILE).read_text(encoding="utf-8"), "cached\n")
        finally:
            for name, value in attrs.items():
                setattr(fetch_market, name, value)


if __name__ == "__main__":
    unittest.main()
