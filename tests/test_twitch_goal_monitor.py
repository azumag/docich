#!/usr/bin/env python3
import importlib.util
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
HELPER = ROOT / "lib" / "twitch_goal_monitor.py"
SPEC = importlib.util.spec_from_file_location("twitch_goal_monitor", HELPER)
twitch_goal_monitor = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(twitch_goal_monitor)


def goal(current=9, target=10, goal_id="g1", goal_type="follower"):
    return {
        "data": [
            {
                "id": goal_id,
                "type": goal_type,
                "description": "同志100人",
                "current_amount": current,
                "target_amount": target,
                "created_at": "2026-09-01T00:00:00Z",
            }
        ]
    }


class TwitchGoalMonitorTest(unittest.TestCase):
    def test_first_observation_is_baseline_even_if_complete(self):
        state, events = twitch_goal_monitor.process(goal(current=10), {})
        self.assertEqual([], events)
        self.assertTrue(state["goals"]["g1"]["complete"])

    def test_emits_only_incomplete_to_complete_crossing(self):
        state, events = twitch_goal_monitor.process(goal(current=9), {})
        self.assertEqual([], events)
        state, events = twitch_goal_monitor.process(goal(current=10), state)
        self.assertEqual(1, len(events))
        self.assertEqual("follower", events[0]["type"])
        state, events = twitch_goal_monitor.process(goal(current=11), state)
        self.assertEqual([], events)
        state, events = twitch_goal_monitor.process(goal(current=9), state)
        self.assertEqual([], events)
        state, events = twitch_goal_monitor.process(goal(current=10), state)
        self.assertEqual([], events)

    def test_supports_multiple_goal_types(self):
        baseline = {"version": 1, "goals": {"sub": {"complete": False, "celebrated": False}}}
        _, events = twitch_goal_monitor.process(goal(current=5, target=5, goal_id="sub", goal_type="subscription_count"), baseline)
        self.assertEqual("subscription_count", events[0]["type"])

    def test_cli_persists_state_atomically_and_prints_crossing_json(self):
        with tempfile.TemporaryDirectory() as tmp_raw:
            tmp = pathlib.Path(tmp_raw)
            response = tmp / "response.json"
            state = tmp / "state.json"
            response.write_text(json.dumps(goal(current=9)), encoding="utf-8")
            first = subprocess.run(
                [sys.executable, str(HELPER), str(response), str(state)],
                text=True,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertEqual("", first.stdout)
            self.assertTrue(state.exists())

            response.write_text(json.dumps(goal(current=10)), encoding="utf-8")
            second = subprocess.run(
                [sys.executable, str(HELPER), str(response), str(state)],
                text=True,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(second.returncode, 0, second.stderr)
            rows = [json.loads(line) for line in second.stdout.splitlines()]
            self.assertEqual(1, len(rows))
            self.assertEqual("g1", rows[0]["id"])
            self.assertEqual(10, rows[0]["current_amount"])

    def test_missing_data_array_is_invalid(self):
        with self.assertRaises(ValueError):
            twitch_goal_monitor.process({}, {})


if __name__ == "__main__":
    unittest.main()
