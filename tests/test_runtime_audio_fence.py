import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from docich import runtime_audio_fence as fence

ROOT = Path(__file__).resolve().parents[1]
FENCE_PATH = ROOT / "src" / "docich" / "runtime_audio_fence.py"


class RuntimeAudioFenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="docich-audio-fence-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.state = self.root / "state"
        (self.state / "locks").mkdir(parents=True)
        (self.state / "locks" / "game-switch.lock").touch()
        self.identity = {
            "game": "hanjuku-hero",
            "runtime_id": "g3-abcdef",
            "generation": 3,
            "lease_id": "lease-3",
            "expires_at": time.time() + 30,
        }
        self.canonical = self.state / "game_switch.json"
        self.run = self.state / "runtimes" / "g3-abcdef" / "hanjuku_run.json"
        self.run.parent.mkdir(parents=True)
        self.set_state()
        self.target = self.root / "comment_announce_1_hanjuku_commentary.txt"
        self.target.write_text("戦況を確認しています。", encoding="utf-8")
        fence.sidecar(self.target).write_text(json.dumps(self.identity), encoding="utf-8")

    def set_state(self, *, lease=None, terminal=None, phase="ready"):
        active = {key: self.identity[key] for key in fence.KEYS}
        if lease:
            active["lease_id"] = lease
        self.canonical.write_text(json.dumps({"phase": phase, "active": active}), encoding="utf-8")
        self.run.write_text(json.dumps({**active, "playing": True, "terminal_reason": terminal}), encoding="utf-8")

    def test_contract_constants_are_preserved(self):
        self.assertEqual(fence.KEYS, ("game", "runtime_id", "generation", "lease_id"))
        self.assertEqual(fence.MAX_LIFETIME_S, 120)
        self.assertIn("hanjuku-hero", fence.GAMES)
        self.assertIn("trpg-view", fence.GAMES)
        self.assertIn("geography-world-view", fence.GAMES)

    def test_new_corner_fence_registry_matches_the_runtime_specs(self):
        from docich.new_corner_runtime import CORNER_SPECS

        self.assertEqual(tuple(sorted(fence.NEW_CORNER_IDS)), tuple(sorted(CORNER_SPECS)))
        for corner_id in CORNER_SPECS:
            with self.subTest(corner_id=corner_id):
                self.assertIn(f"{corner_id}-view", fence.GAMES)

    def test_non_geography_new_corner_fence_accepts_its_live_runtime(self):
        self.identity["game"] = "english-view"
        fence.sidecar(self.target).write_text(json.dumps(self.identity), encoding="utf-8")
        active = {key: self.identity[key] for key in fence.KEYS}
        self.canonical.write_text(json.dumps({"phase": "ready", "active": active}), encoding="utf-8")
        self.run = self.state / "runtimes" / "g3-abcdef" / "new_corner_runtime.json"
        self.run.write_text(json.dumps({**active, "corner": "english", "status": "active"}), encoding="utf-8")

        fence.check(self.canonical, self.target)

        self.run.write_text(json.dumps({**active, "corner": "english", "status": "completed"}), encoding="utf-8")
        with self.assertRaises(ValueError):
            fence.check(self.canonical, self.target)

    def test_expiry_boundary_matches_max_lifetime(self):
        now = 1_800_000_000.0
        with patch.object(fence.time, "time", return_value=now):
            for ttl in (5, 119.9, 120):
                with self.subTest(ttl=ttl):
                    value = dict(self.identity, expires_at=now + ttl)
                    self.assertEqual(fence.validate(value), value)
            for ttl in (0, 120.1):
                with self.subTest(ttl=ttl):
                    with self.assertRaises(ValueError):
                        fence.validate(dict(self.identity, expires_at=now + ttl))

    def test_active_accepts_live_identity_and_ordinary_files_do_not_require_fence(self):
        fence.check(self.canonical, self.target)
        fence.check(self.root / "missing", self.root / "ordinary.txt")

    def test_identity_terminal_and_expiry_fail_closed(self):
        changes = (
            {"lease_id": "other"},
            {"runtime_id": "g4-aaaaaa"},
            {"generation": 4},
            {"generation": True},
            {"runtime_id": "../../elsewhere"},
            {"expires_at": time.time() - 1},
            {"expires_at": float("nan")},
        )
        for change in changes:
            with self.subTest(change=change):
                fence.sidecar(self.target).write_text(json.dumps(dict(self.identity, **change)), encoding="utf-8")
                with self.assertRaises((ValueError, OSError)):
                    fence.check(self.canonical, self.target)
        fence.sidecar(self.target).write_text(json.dumps(self.identity), encoding="utf-8")
        self.set_state(terminal="game_over")
        with self.assertRaises(ValueError):
            fence.check(self.canonical, self.target)
        self.set_state(phase="draining")
        with self.assertRaises(ValueError):
            fence.check(self.canonical, self.target)

    def test_encode_cli_round_trips_and_rejects_invalid_input_fail_closed(self):
        encoded = subprocess.run(
            [sys.executable, str(FENCE_PATH), "encode", json.dumps(self.identity)],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(encoded.returncode, 0, encoded.stderr)
        self.assertEqual(json.loads(encoded.stdout), self.identity)
        rejected = subprocess.run(
            [sys.executable, str(FENCE_PATH), "encode", json.dumps(dict(self.identity, game="unknown"))],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(rejected.returncode, 75)
        self.assertEqual(rejected.stdout, "")

    def test_check_cli_accepts_live_item_and_rejects_superseded_lease(self):
        base = [sys.executable, str(FENCE_PATH), "check", str(self.canonical), str(self.target)]
        result = subprocess.run(base, text=True, capture_output=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.set_state(lease="replacement")
        result = subprocess.run(base, text=True, capture_output=True, check=False)
        self.assertEqual(result.returncode, 75)

    def test_play_launches_child_and_kills_it_when_fence_is_lost(self):
        child_code = "import time; time.sleep(30)"
        command = [
            sys.executable,
            str(FENCE_PATH),
            "play",
            str(self.canonical),
            str(self.target),
            "--",
            sys.executable,
            "-c",
            child_code,
        ]
        proc = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            time.sleep(0.4)
            self.assertIsNone(proc.poll())
            self.set_state(lease="replacement")
            stdout, stderr = proc.communicate(timeout=4)
            self.assertEqual(proc.returncode, 75, stderr.decode())
            self.assertEqual(stdout, b"")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

    def test_geography_world_new_corner_fence_accepts_exact_runtime_and_fails_closed(self):
        identity = {
            "game": "geography-world-view",
            "runtime_id": "g8-abcdef12",
            "generation": 8,
            "lease_id": "lease-8",
            "expires_at": time.time() + 30,
        }
        active = {key: identity[key] for key in fence.KEYS}
        self.canonical.write_text(json.dumps({"phase": "ready", "active": active}), encoding="utf-8")
        run = self.state / "runtimes" / "g8-abcdef12" / "new_corner_runtime.json"
        run.parent.mkdir(parents=True)
        run.write_text(json.dumps({
            **active,
            "corner": "geography-world",
            "status": "active",
        }), encoding="utf-8")
        target = self.root / "comment_announce_1_new-corner:geography-world-view.txt"
        target.write_text("地図を見ています。", encoding="utf-8")
        fence.sidecar(target).write_text(json.dumps(identity), encoding="utf-8")

        fence.check(self.canonical, target)

        original = run.read_text(encoding="utf-8")
        for change in ({"corner": "international-politics"}, {"status": "completed"}, {"generation": 9}):
            with self.subTest(change=change):
                run.write_text(json.dumps({**json.loads(original), **change}), encoding="utf-8")
                with self.assertRaises((ValueError, OSError)):
                    fence.check(self.canonical, target)
                run.write_text(original, encoding="utf-8")

    def test_chart_fence_accepts_exact_live_runtime_and_rejects_terminal_record(self):
        identity = {
            "game": "chart-659",
            "runtime_id": "g6-abcdef12",
            "generation": 6,
            "lease_id": "lease-6",
            "expires_at": time.time() + 30,
        }
        active = {key: identity[key] for key in fence.KEYS}
        self.canonical.write_text(json.dumps({"phase": "ready", "active": active}), encoding="utf-8")
        run = self.state / "runtimes" / "g6-abcdef12" / "chart_view_runtime.json"
        run.parent.mkdir(parents=True)
        run.write_text(json.dumps({**active, "status": "active", "pid": os.getpid()}), encoding="utf-8")
        target = self.root / "comment_announce_1_chart:chart-659.txt"
        target.write_text("チャートを解説します。", encoding="utf-8")
        fence.sidecar(target).write_text(json.dumps(identity), encoding="utf-8")

        fence.check(self.canonical, target)

        for change in ({"status": "completed"}, {"pid": 0}, {"generation": 7}):
            with self.subTest(change=change):
                original = json.loads(run.read_text(encoding="utf-8"))
                run.write_text(json.dumps({**original, **change}), encoding="utf-8")
                with self.assertRaises((ValueError, OSError)):
                    fence.check(self.canonical, target)
                run.write_text(json.dumps(original), encoding="utf-8")

    def test_a_chart_source_requires_its_sidecar_even_when_missing(self):
        target = self.root / "comment_announce_1_chart:chart-659.playing"
        target.write_text("チャートを解説します。", encoding="utf-8")
        fence.sidecar(target).unlink(missing_ok=True)
        self.assertTrue(fence.required(target))
        with self.assertRaises((ValueError, OSError)):
            fence.check(self.canonical, target)

    def test_a_new_corner_source_requires_its_sidecar_even_when_missing(self):
        target = self.root / "comment_announce_1_new-corner:geography-world-view.playing"
        target.write_text("地図を見ています。", encoding="utf-8")
        fence.sidecar(target).unlink(missing_ok=True)
        self.assertTrue(fence.required(target))
        with self.assertRaises((ValueError, OSError)):
            fence.check(self.canonical, target)


if __name__ == "__main__":
    unittest.main()
