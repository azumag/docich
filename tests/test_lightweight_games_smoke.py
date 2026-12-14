"""Smoke coverage for all issue #15 lightweight free games (CLI/TUI + SDL/X11)."""
from __future__ import annotations

import sys
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import config  # noqa: E402
from docich.adapters import make_adapter, make_coordinator_adapter  # noqa: E402
from docich.game_switch import RuntimeSpec  # noqa: E402
from docich.naming import runtime_names  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[1]

ISSUE_15_GAMES = {
    "robots": ("cli", "bsdgames"),
    "nsnake": ("cli", "nsnake"),
    "ninvaders": ("cli", "ninvaders"),
    "pacman4console": ("cli", "pacman4console"),
    "moon-buggy": ("cli", "moon-buggy"),
    "bastet": ("cli", "bastet"),
    "freedroid": ("native", "freedroid"),
}


class TestLightweightFreeGamesSmoke(unittest.TestCase):
    def setUp(self):
        self.g = config.load_global(REPO_ROOT)

    def test_all_issue_15_games_are_listed_and_resolve_adapters(self):
        listed = {game.name: game for game in config.list_games(self.g)}
        for idx, (game_name, (expected_adapter, _pkg)) in enumerate(ISSUE_15_GAMES.items(), start=1):
            with self.subTest(game=game_name):
                self.assertIn(game_name, listed)
                game = config.load_game(self.g, game_name)
                self.assertEqual(game.adapter, expected_adapter)

                adapter = make_adapter(self.g, game)
                self.assertEqual(adapter.name, expected_adapter)

                names = runtime_names(idx)
                spec = RuntimeSpec(
                    game=game_name,
                    adapter=expected_adapter,
                    generation=idx,
                    runtime_id=f"g{idx}-smoke1",
                    lease_id=str(uuid.uuid4()),
                    runtime_dir=self.g.state_dir / "runtimes" / f"g{idx}-smoke1",
                    game_window=names.game_window,
                    agent_window=names.agent_window,
                    adapter_session=names.adapter_session,
                )
                coord = make_coordinator_adapter(self.g, spec)
                self.assertEqual(coord.name, expected_adapter)

    def test_setup_script_includes_all_issue_15_packages(self):
        setup_text = (REPO_ROOT / "scripts" / "setup_ubuntu_arm.sh").read_text(encoding="utf-8")
        self.assertIn("--no-upgrade", setup_text)
        for game_name, (_adapter, pkg) in ISSUE_15_GAMES.items():
            with self.subTest(game=game_name, pkg=pkg):
                self.assertIn(pkg, setup_text)

    def test_freedroid_defaults_are_safe_for_existing_production(self):
        game = config.load_game(self.g, "freedroid")
        self.assertFalse(game.agent.enabled)
        self.assertFalse(game.lifecycle.require_round_boundary)
        self.assertEqual(game.raw["native"]["command"], ["freedroid", "-w"])
        self.assertEqual(game.raw["native"]["env"]["SDL_VIDEODRIVER"], "x11")


if __name__ == "__main__":
    unittest.main()
