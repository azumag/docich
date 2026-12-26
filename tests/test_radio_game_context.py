#!/usr/bin/env python3

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lib.radio_game_context import active_game, ground  # noqa: E402


class RadioGameContextTests(unittest.TestCase):
    def write_state(self, directory: Path, value) -> Path:
        path = directory / "game_switch.json"
        if isinstance(value, str):
            path.write_text(value, encoding="utf-8")
        else:
            path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def test_active_game_accepts_ready_valid_game(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write_state(Path(tmp), {
                "phase": "ready",
                "active": {"game": "hanjuku-hero"},
            })
            self.assertEqual(active_game(path), "hanjuku-hero")

    def test_active_game_rejects_unusable_states(self) -> None:
        cases = [
            {"phase": "switching", "active": {"game": "hanjuku-hero"}},
            {"phase": "ready", "active": {"game": "bad game"}},
            {"phase": "ready", "active": {"game": 12}},
            {"phase": "ready", "active": "hanjuku-hero"},
            {"phase": "ready"},
            {},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for index, state in enumerate(cases):
                with self.subTest(index=index):
                    path = self.write_state(Path(tmp), state)
                    self.assertEqual(active_game(path), "unknown")

    def test_active_game_rejects_missing_malformed_and_oversized_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(active_game(root / "missing.json"), "unknown")
            self.assertEqual(active_game(self.write_state(root, "not-json")), "unknown")
            oversized = self.write_state(root, {"phase": "ready", "active": {"game": "sorengame"}, "pad": "x" * 70000})
            self.assertEqual(active_game(oversized), "unknown")

    def test_ground_leaves_sorengame_prompt_unchanged(self) -> None:
        prompt = "【状況】現在のメイン画面: ソ連ゲーム。\n自分自身がソ連ゲームをプレイしているプレイヤーでもあります。"
        self.assertEqual(ground(prompt, "sorengame"), prompt)

    def test_ground_replaces_legacy_context_for_other_game(self) -> None:
        prompt = (
            "自分自身がソ連ゲームをプレイしているプレイヤーでもあります。\n"
            "【状況】現在のメイン画面: ソ連ゲーム。\n"
            "試合数: 10\n"
            "【話題】今日の出来事\n"
        )
        out = ground(prompt, "hanjuku-hero")
        self.assertIn("ゲームの担当は現在のメイン画面に従います。", out)
        self.assertIn("【状況】現在のメイン画面: 半熟英雄。", out)
        self.assertNotIn("試合数: 10", out)
        self.assertIn("ソ連ゲームの試合数・前回スコア・盤面・ピースは現在のゲーム状況ではありません。", out)
        self.assertTrue(out.endswith("今回の雑談テーマを話してください。\n"))

    def test_ground_unknown_game_uses_fixed_uncertain_name(self) -> None:
        out = ground("【状況】旧\n【話題】x", "unknown")
        self.assertIn("現在のメイン画面: 確認できていません。", out)

    def test_cli_rewrites_prompt_and_prints_only_game_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = self.write_state(root, {"phase": "ready", "active": {"game": "robots"}})
            prompt = root / "prompt.txt"
            original = "【状況】現在のメイン画面: ソ連ゲーム。\n【話題】公開の雑談\n"
            prompt.write_text(original, encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(ROOT / "lib" / "radio_game_context.py"), str(prompt), str(state)],
                text=True,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "robots")
            self.assertEqual(result.stderr, "")
            rewritten = prompt.read_text(encoding="utf-8")
            self.assertIn("現在のメイン画面: Robots。", rewritten)
            self.assertNotEqual(rewritten, original)
            self.assertNotIn(rewritten, result.stdout)


if __name__ == "__main__":
    unittest.main()
