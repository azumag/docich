import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPT = ROOT / "ops" / "vm_actions" / "summarize_worker_state.py"


def load_module():
    spec = importlib.util.spec_from_file_location("summarize_worker_state", str(SCRIPT))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class WorkerStateSummaryTests(unittest.TestCase):
    def setUp(self):
        self.mod = load_module()

    def test_registered_workers_are_collapsed_to_fixed_categories(self):
        data = {
            "workers": {
                "required_down": ["radio_worker", "audio_worker"],
                "details": {
                    "radio_worker": {"paused": True, "stale_pid_file": False},
                    "audio_worker": {"paused": False, "stale_pid_file": True},
                    "youtube_worker": {"paused": True, "stale_pid_file": True},
                },
                "unregistered": [],
            }
        }
        summary = self.mod.summarize_worker_state(data)
        self.assertIn("required_down_radio=1", summary)
        self.assertIn("required_down_audio=1", summary)
        self.assertIn("required_down_chat=0", summary)
        self.assertIn("paused_radio=1", summary)
        self.assertIn("paused_chat=1", summary)
        self.assertIn("stale_pid_audio=1", summary)
        self.assertIn("stale_pid_chat=1", summary)
        self.assertNotIn("radio_worker", summary)
        self.assertNotIn("youtube_worker", summary)

    def test_required_down_categories_survive_workers_section_omission(self):
        data = {
            "workers": {"status": "output_omitted", "reason": "hard_ceiling"},
            "worker_severity_summary": {
                "required_down_categories": {"radio": 1, "stream": 2},
                "required_stale_categories": {"radio": 1},
            },
        }
        summary = self.mod.summarize_worker_state(data)
        self.assertIn("required_down_radio=1", summary)
        self.assertIn("required_down_stream=2", summary)
        self.assertIn("required_down_chat=0", summary)
        self.assertNotIn("radio_worker", summary)

    def test_unregistered_fixed_counts_survive_workers_section_omission(self):
        data = {
            "workers": {"status": "output_omitted", "reason": "hard_ceiling"},
            "worker_severity_summary": {
                "unregistered_flags": {"alive": 1, "stale": 0, "paused": 1},
                "unregistered_health": {"alive": 1, "paused": 1, "stale_only": 0, "unknown": 0},
            },
        }
        summary = self.mod.summarize_worker_state(data)
        self.assertIn("unregistered_alive=1", summary)
        self.assertIn("unregistered_paused=1", summary)
        self.assertIn("unregistered_stale=0", summary)
        self.assertIn("unregistered_stale_only=0", summary)
        self.assertIn("unregistered_unknown=0", summary)
        self.assertIn("unregistered_alive_category_other=1", summary)
        self.assertIn("unregistered_paused_category_other=1", summary)

    def test_required_down_ignores_optional_and_unknown_names(self):
        data = {
            "workers": {
                "required_down": ["youtube_worker", "SECRET_DYNAMIC", 123],
                "details": {},
                "unregistered": [],
            }
        }
        summary = self.mod.summarize_worker_state(data)
        self.assertIn("required_down_chat=0", summary)
        self.assertIn("required_down_other=0", summary)
        self.assertNotIn("youtube_worker", summary)
        self.assertNotIn("SECRET_DYNAMIC", summary)

    def test_unregistered_workers_emit_only_fixed_state_counts(self):
        data = {
            "workers": {
                "unregistered": ["SECRET_DYNAMIC_ONE", "SECRET_DYNAMIC_TWO"],
                "details": {
                    "SECRET_DYNAMIC_ONE": {
                        "alive": True,
                        "stale_pid_file": False,
                        "paused": False,
                    },
                    "SECRET_DYNAMIC_TWO": {
                        "alive": False,
                        "stale_pid_file": True,
                        "paused": True,
                    },
                },
            }
        }
        summary = self.mod.summarize_worker_state(data)
        self.assertIn("unregistered_alive=1", summary)
        self.assertIn("unregistered_stale=1", summary)
        self.assertIn("unregistered_paused=1", summary)
        self.assertIn("unregistered_alive_category_other=1", summary)
        self.assertIn("unregistered_stale_category_other=1", summary)
        self.assertIn("unregistered_paused_category_other=1", summary)
        self.assertNotIn("SECRET_DYNAMIC_ONE", summary)
        self.assertNotIn("SECRET_DYNAMIC_TWO", summary)

    def test_known_auxiliaries_emit_fixed_categories_without_names(self):
        data = {
            "workers": {
                "unregistered": ["soren_loop.manual", "explore", "explore_bridge", "main_audio_route_watchdog"],
                "details": {
                    "soren_loop.manual": {
                        "alive": False,
                        "stale_pid_file": True,
                        "paused": False,
                    },
                    "explore": {
                        "alive": True,
                        "stale_pid_file": False,
                        "paused": False,
                    },
                    "explore_bridge": {
                        "alive": True,
                        "stale_pid_file": False,
                        "paused": False,
                    },
                    "main_audio_route_watchdog": {
                        "alive": True,
                        "stale_pid_file": False,
                        "paused": False,
                    },
                },
            }
        }
        summary = self.mod.summarize_worker_state(data)
        self.assertIn("unregistered_stale_category_manual_loop=1", summary)
        self.assertIn("unregistered_alive_category_exploration=1", summary)
        self.assertIn("unregistered_alive_category_exploration_bridge=1", summary)
        self.assertIn("unregistered_alive_category_audio_route=1", summary)
        self.assertIn("unregistered_alive_category_other=0", summary)
        self.assertNotIn("soren_loop.manual", summary)
        self.assertNotIn("explore_bridge", summary)
        self.assertNotIn("main_audio_route_watchdog", summary)

    def test_paper_trading_worker_projects_fixed_liveness_keys(self):
        data = {
            "paper_trading_worker": {
                "status_present": True,
                "status_readable": True,
                "worker_fresh": True,
                "worker_state": "paper_worker_idle",
                "heartbeat_age_sec": 12,
                "window_count": 2,
                "secret": "SECRET_DYNAMIC",
            }
        }
        summary = self.mod.summarize_worker_state(data)
        self.assertIn("paper_trading_status_present=1", summary)
        self.assertIn("paper_trading_status_readable=1", summary)
        self.assertIn("paper_trading_worker_fresh=1", summary)
        self.assertIn("paper_trading_worker_idle=1", summary)
        self.assertIn("paper_trading_worker_degraded=0", summary)
        self.assertIn("paper_trading_heartbeat_age_sec=12", summary)
        self.assertIn("paper_trading_window_count=2", summary)
        self.assertIn("paper_trading_duplicate_windows=1", summary)
        self.assertNotIn("SECRET_DYNAMIC", summary)

    def test_paper_trading_worker_malformed_values_fail_closed(self):
        data = {
            "paper_trading_worker": {
                "status_present": 1,
                "worker_state": "paper_worker_DEFINITELY_alive",
                "heartbeat_age_sec": "fresh",
                "window_count": True,
            }
        }
        summary = self.mod.summarize_worker_state(data)
        self.assertIn("paper_trading_status_present=0", summary)
        self.assertIn("paper_trading_worker_idle=0", summary)
        self.assertIn("paper_trading_worker_degraded=0", summary)
        self.assertIn("paper_trading_worker_running=0", summary)
        self.assertIn("paper_trading_heartbeat_age_sec=-1", summary)
        self.assertIn("paper_trading_window_count=-1", summary)
        self.assertIn("paper_trading_duplicate_windows=-1", summary)

    def test_market_paper_workers_project_fixed_health_keys(self):
        data = {
            "market_paper": {
                "stocks": {
                    "enabled": True,
                    "unit_active": True,
                    "unit_enabled": True,
                    "health_present": True,
                    "health_readable": True,
                    "worker_stale": False,
                    "health_age_sec": 8,
                    "feed_unavailable": False,
                    "secret": "SECRET_DYNAMIC",
                },
                "fx": {
                    "enabled": False,
                    "unit_active": False,
                    "unit_enabled": None,
                    "worker_stale": True,
                    "health_age_sec": 400,
                    "feed_unavailable": True,
                },
            }
        }
        summary = self.mod.summarize_worker_state(data)
        self.assertIn("market_paper_stocks_config_enabled=1", summary)
        self.assertIn("market_paper_stocks_unit_active=1", summary)
        self.assertIn("market_paper_stocks_unit_enabled=1", summary)
        self.assertIn("market_paper_stocks_health_present=1", summary)
        self.assertIn("market_paper_stocks_health_readable=1", summary)
        self.assertIn("market_paper_stocks_worker_stale=0", summary)
        self.assertIn("market_paper_stocks_health_age_sec=8", summary)
        self.assertIn("market_paper_stocks_feed_unavailable=0", summary)
        self.assertIn("market_paper_fx_config_enabled=0", summary)
        self.assertIn("market_paper_fx_unit_active=0", summary)
        self.assertIn("market_paper_fx_unit_enabled=-1", summary)
        self.assertIn("market_paper_fx_health_present=-1", summary)
        self.assertIn("market_paper_fx_health_readable=-1", summary)
        self.assertIn("market_paper_fx_worker_stale=1", summary)
        self.assertIn("market_paper_fx_health_age_sec=400", summary)
        self.assertIn("market_paper_fx_feed_unavailable=1", summary)
        self.assertNotIn("SECRET_DYNAMIC", summary)

    def test_market_paper_workers_malformed_values_fail_closed(self):
        data = {
            "market_paper": {
                "stocks": {
                    "unit_active": 1,
                    "worker_stale": "no",
                    "health_age_sec": "fresh",
                }
            }
        }
        summary = self.mod.summarize_worker_state(data)
        self.assertIn("market_paper_stocks_config_enabled=-1", summary)
        self.assertIn("market_paper_stocks_unit_active=-1", summary)
        self.assertIn("market_paper_stocks_unit_enabled=-1", summary)
        self.assertIn("market_paper_stocks_health_present=-1", summary)
        self.assertIn("market_paper_stocks_health_readable=-1", summary)
        self.assertIn("market_paper_stocks_worker_stale=-1", summary)
        self.assertIn("market_paper_stocks_health_age_sec=-1", summary)
        self.assertIn("market_paper_fx_unit_active=-1", summary)

    def test_malformed_dynamic_values_fail_closed_to_zero(self):
        data = {
            "workers": {
                "required_down": "radio_worker",
                "unregistered": "SECRET_DYNAMIC",
                "details": {
                    "radio_worker": {"paused": "true", "stale_pid_file": 1},
                },
            }
        }
        summary = self.mod.summarize_worker_state(data)
        self.assertIn("required_down_radio=0", summary)
        self.assertIn("paused_radio=0", summary)
        self.assertIn("stale_pid_radio=0", summary)
        self.assertIn("unregistered_alive=0", summary)
        self.assertIn("unregistered_stale=0", summary)
        self.assertIn("unregistered_paused=0", summary)
        self.assertIn("unregistered_alive_category_other=0", summary)
        self.assertNotIn("SECRET_DYNAMIC", summary)


if __name__ == "__main__":
    unittest.main()
