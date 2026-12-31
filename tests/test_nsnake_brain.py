import json
import subprocess
import sys
import unittest
from pathlib import Path

BRAIN = Path(__file__).resolve().parents[1] / "brains" / "nsnake" / "brain.py"


def _pane(rows: list[str], extra: str = "") -> str:
    lines = ["lnsnake 3.0.0qqqqqqqqqqqqArcade Modek"]
    lines.append("x" + "a" * 78 + "x")
    for r in rows:
        lines.append("x" + "a" + r.ljust(76) + "a" + "x" + extra)
    lines.append("x" + "a" * 78 + "x")
    lines.append("xHi-Score 0                Score 0                   Speed 1                   x")
    return "\n".join(lines)


def _walled_rows(open_cells: dict[int, dict[int, str]], height: int = 9) -> list[str]:
    rows = []
    for y in range(height):
        chars = ["a"] * 76
        for x, ch in open_cells.get(y, {}).items():
            chars[x] = ch
        rows.append("".join(chars))
    return rows


def _decide(text: str) -> tuple[int, list]:
    obs = {"game": "nsnake", "text": text}
    proc = subprocess.run(
        [sys.executable, str(BRAIN)],
        input=json.dumps(obs),
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    return proc.returncode, json.loads(proc.stdout)["actions"]


class NsnakeBrainTest(unittest.TestCase):
    def test_moves_toward_food(self):
        rows = ["", "  oo@  ", "", "", "", "", "                                   $"]
        _, actions = _decide(_pane(rows))
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["keys"], ["Down"])

    def test_never_reverses_into_neck(self):
        # head facing right with neck on the left is fine, but a food setup
        # that would require moving back into the neck must pick another way
        rows = ["", "  o@o  ", "                                   $"]
        _, actions = _decide(_pane(rows))
        self.assertEqual(len(actions), 1)
        self.assertNotEqual(actions[0]["keys"], ["Left"])

    def test_post_move_space_avoids_one_cell_food_trap(self):
        rows = _walled_rows({
            1: {1: "o", 2: "@", 3: "$"},
            2: {1: " ", 2: " "},
            3: {1: " ", 2: " "},
            4: {1: " ", 2: " "},
            5: {1: " ", 2: " "},
            6: {1: " ", 2: " "},
        })
        _, actions = _decide(_pane(rows))
        self.assertEqual(actions[0]["keys"], ["Down"])

    def test_food_move_does_not_treat_current_tail_as_escape(self):
        # head=(3,1), food=(4,1), tail=(4,2).  The upward branch has exactly
        # eight free cells and is safe.  The food cell is a one-cell trap after
        # eating because growth keeps the current tail occupied; only the
        # incorrect ordinary-move tail rule can route through it to the larger
        # lower-right region.
        rows = _walled_rows({
            0: {1: " ", 2: " ", 3: " "},
            1: {1: " ", 2: "o", 3: "@", 4: "$"},
            2: {1: " ", 2: "o", 3: "o", 4: "o", 5: " ", 6: " ", 7: " ", 8: " ", 9: " ", 10: " "},
            3: {1: " ", 2: " ", 3: " ", 5: " ", 6: " ", 7: " ", 8: " ", 9: " ", 10: " "},
        })
        _, actions = _decide(_pane(rows))
        self.assertEqual(actions[0]["keys"], ["Up"])

    def test_all_small_pockets_fall_back_to_the_largest_space(self):
        rows = _walled_rows({
            1: {1: "o", 2: "@", 3: "$"},
            2: {1: " ", 2: " "},
            3: {1: " ", 2: " "},
        })
        _, actions = _decide(_pane(rows))
        self.assertEqual(actions[0]["keys"], ["Down"])

    def test_game_over_and_menu_are_silent(self):
        rows = ["", "  oo@  ", "                                   $"]
        _, actions = _decide(_pane(rows, extra="lGame Overqqqqqqqk"))
        self.assertEqual(actions, [])
        _, actions = _decide("Main Menu\nArcade Mode\nQuit")
        self.assertEqual(actions, [])

    def test_unparseable_pane_is_silent(self):
        _, actions = _decide("ffmpeg log\nnative=1204x724\n")
        self.assertEqual(actions, [])

    def test_bad_input_is_json_error(self):
        proc = subprocess.run(
            [sys.executable, str(BRAIN)],
            input="not json",
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()
